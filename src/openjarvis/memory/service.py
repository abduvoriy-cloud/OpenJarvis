"""Persistent memory service: async fact extraction integrated into core.

``MemoryService`` runs fact extraction on a dedicated background thread so it
never blocks ``jarvis serve`` request handling or the ``jarvis chat`` REPL.
Callers hand off an exchange via :meth:`submit`, which enqueues the work and
returns immediately — the slow model call and disk write happen out of band.
The worker swallows every per-job error (including ``BrokenPipeError`` when a
client disconnects mid-extraction), so a flaky extraction model can never take
down the host process.

The service is started and stopped as part of the OpenJarvis lifecycle (see
``cli/serve.py`` and ``cli/chat_cmd.py``) and is configured through the
``[memory]`` section of ``config.toml``.
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Any, List, Optional

from openjarvis.core.events import Event, EventBus, EventType
from openjarvis.memory.extractor import FactExtractor
from openjarvis.memory.store import (
    TRUST_AUTO,
    TRUST_UNTRUSTED,
    Fact,
    FactStore,
    create_fact_store,
)

logger = logging.getLogger(__name__)

# Only these severities suppress a whole exchange; see _blocks_exchange().
_BLOCKING_THREAT_LEVELS = frozenset({"high", "critical"})
_THREAT_LEVELS = frozenset({"low", "medium", "high", "critical"})

# Sentinel pushed onto the queue to wake the worker for shutdown.
_STOP = object()

#: Source recorded for background-extracted facts. Distinct from ``"user"`` on
#: purpose: it is a weaker channel, so an extraction can never overwrite a fact
#: the user stated (see ``memory/conflicts.py``).
AUTO_SOURCE = "auto"


class MemoryService:
    """Background long-term-memory extraction and persistence service."""

    def __init__(
        self,
        store: FactStore,
        extractor: FactExtractor,
        *,
        event_bus: EventBus | None = None,
        scanner: Any = None,
        max_queue: int = 256,
        ttl_seconds: float = 0.0,
    ) -> None:
        self._store = store
        self._extractor = extractor
        self._event_bus = event_bus
        self._scanner = scanner
        self._subscribed = False
        self._ttl_seconds = max(0.0, float(ttl_seconds or 0.0))
        self._ttl_unavailable_logged = False
        self._queue: "queue.Queue[Any]" = queue.Queue(maxsize=max(1, max_queue))
        self._thread: Optional[threading.Thread] = None
        self._running = threading.Event()
        self._lifecycle_lock = threading.Lock()

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Start the background worker thread (idempotent)."""
        with self._lifecycle_lock:
            if self._running.is_set():
                return
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError(
                    "Memory service cannot restart before its worker has stopped"
                )
            self._thread = None
            self._running.set()
            try:
                self._subscribe_events()
                thread = threading.Thread(
                    target=self._loop,
                    name="memory-service",
                    daemon=True,
                )
                self._thread = thread
                thread.start()
            except BaseException:
                self._running.clear()
                self._thread = None
                self._unsubscribe_events()
                raise
        # Sweep once on startup so a quiet install still ages out facts;
        # `_process` then sweeps on every background pass.  Deliberately outside
        # the lifecycle lock so slow disk I/O cannot delay `stop()`; and
        # `_enforce_ttl` never raises.
        self._enforce_ttl()
        logger.debug("Memory service started")

    def stop(self, timeout: float = 2.0) -> None:
        """Signal the worker to drain and stop, then join it (idempotent)."""
        with self._lifecycle_lock:
            if self._running.is_set():
                self._running.clear()
                try:
                    self._queue.put_nowait(_STOP)
                except queue.Full:
                    pass  # worker will notice the cleared flag on its next loop
                self._unsubscribe_events()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            with self._lifecycle_lock:
                if self._thread is thread and not thread.is_alive():
                    self._thread = None
            if thread.is_alive():
                logger.warning("Memory service worker is still stopping")
                return
        logger.debug("Memory service stopped")

    @property
    def is_running(self) -> bool:
        return self._running.is_set()

    # -- submission ---------------------------------------------------------

    def submit(
        self,
        user_text: str,
        assistant_text: str = "",
        *,
        user_id: str = "",
        project: str = "",
    ) -> bool:
        """Queue an exchange for extraction. Non-blocking; never raises.

        Returns True if the job was enqueued, False if the service is not
        running or the queue is full (in which case the exchange is dropped
        rather than blocking the caller — extraction is best-effort).
        """
        with self._lifecycle_lock:
            if not self._running.is_set():
                return False
            if not user_text or not user_text.strip():
                return False
            try:
                self._queue.put_nowait(
                    (
                        user_text,
                        assistant_text,
                        (user_id or "").strip(),
                        (project or "").strip(),
                    )
                )
                return True
            except queue.Full:
                logger.debug("Memory service queue full; dropping exchange")
                return False

    def _subscribe_events(self) -> None:
        """Subscribe to lifecycle events that feed automatic memory."""
        if self._event_bus is None or self._subscribed:
            return
        self._event_bus.subscribe(
            EventType.CHAT_EXCHANGE_COMPLETED,
            self._on_completed_exchange,
        )
        self._subscribed = True

    def _unsubscribe_events(self) -> None:
        """Unsubscribe from lifecycle events (idempotent)."""
        if self._event_bus is None or not self._subscribed:
            return
        self._event_bus.unsubscribe(
            EventType.CHAT_EXCHANGE_COMPLETED,
            self._on_completed_exchange,
        )
        self._subscribed = False

    def _on_completed_exchange(self, event: Event) -> None:
        """Queue a completed chat exchange published on the event bus."""
        data = event.data or {}
        self.submit(
            str(data.get("user_text", "") or ""),
            str(data.get("assistant_text", "") or ""),
            user_id=str(data.get("user_id", "") or ""),
            project=str(data.get("project", "") or ""),
        )

    # -- worker -------------------------------------------------------------

    def _loop(self) -> None:
        while True:
            try:
                job = self._queue.get(timeout=0.5)
            except queue.Empty:
                if not self._running.is_set():
                    break
                continue
            if job is _STOP:
                self._queue.task_done()
                break
            try:
                self._process(job)
            except Exception:  # noqa: BLE001 — a bad job must not kill the worker
                logger.debug("Memory extraction job failed", exc_info=True)
            finally:
                self._queue.task_done()
            if not self._running.is_set() and self._queue.empty():
                break

    def _scan(self, text: str) -> Optional[Any]:
        """Run the injection scanner, or return ``None`` when it is absent or
        errors. Facts derived without a successful scan are quarantined."""
        if self._scanner is None:
            return None
        try:
            result = self._scanner.scan(text)
            if not self._valid_scan_result(result):
                logger.warning(
                    "Injection scanner returned an invalid result; "
                    "derived memory facts will be quarantined"
                )
                return None
            return result
        except BaseException as exc:  # noqa: BLE001 — scanning is best-effort
            # PyO3 deliberately exposes a Rust panic as ``PanicException``, a
            # direct BaseException subclass. Keep the memory worker alive if a
            # native scanner ever panics, while preserving Python's control-
            # flow exceptions instead of swallowing shutdown/interrupts.
            rust_panic = (
                exc.__class__.__module__ == "pyo3_runtime"
                and exc.__class__.__name__ == "PanicException"
            )
            if not isinstance(exc, Exception) and not rust_panic:
                raise
            logger.warning(
                "Injection scan failed; derived memory facts will be quarantined",
                exc_info=True,
            )
            return None

    @staticmethod
    def _valid_scan_result(result: Any) -> bool:
        """Check the scanner result contract before using it for trust."""
        if result is None:
            return False
        is_clean = getattr(result, "is_clean", None)
        findings = getattr(result, "findings", None)
        threat_level = getattr(result, "threat_level", None)
        threat_name = getattr(threat_level, "value", threat_level)
        if (
            type(is_clean) is not bool
            or not isinstance(findings, list)
            or not isinstance(threat_name, str)
            or threat_name.strip().lower() not in _THREAT_LEVELS
        ):
            return False
        if is_clean:
            return not findings and threat_name.strip().lower() == "low"
        return bool(findings)

    @classmethod
    def _flagged(cls, result: Any) -> bool:
        """True if *result* carries any finding at all."""
        return not cls._valid_scan_result(result) or not result.is_clean

    @classmethod
    def _blocks_exchange(cls, result: Any) -> bool:
        """True only for a *severe* finding.

        Dropping an exchange is destructive and unrecoverable, so it is
        reserved for HIGH/CRITICAL hits. Lower-severity patterns (a pasted
        shell one-liner, a role-delimiter fence quoted in a code discussion)
        are ordinary developer traffic; those exchanges are still extracted,
        and anything suspicious is caught per-fact by the quarantine tier.
        """
        if not cls._flagged(result):
            return False
        level = getattr(result, "threat_level", "")
        name = str(getattr(level, "value", level) or "").strip().lower()
        return name in _BLOCKING_THREAT_LEVELS

    def _process(self, job: Any) -> None:
        if isinstance(job, (tuple, list)):
            if len(job) >= 4:
                user_text, assistant_text, user_id, project = job[:4]
            elif len(job) == 2:
                user_text, assistant_text = job
                user_id, project = "", ""
            elif len(job) == 3:
                user_text, assistant_text, user_id = job
                project = ""
            else:
                return
        else:
            return
        user_id = str(user_id or "").strip()
        project = str(project or "").strip()
        # Run the TTL sweep before the early returns below: an exchange that is
        # dropped or yields no facts must not stop ageing.  Fresh facts added
        # later in this pass are stamped "now" and cannot be older than the TTL.
        self._enforce_ttl()
        # Assistant output is not sent to the extractor and must not affect
        # whether user-authored memory is captured.
        exchange_scan = self._scan(user_text)
        scanner_unavailable = exchange_scan is None
        if scanner_unavailable and self._scanner is None:
            logger.warning(
                "Injection scanner unavailable; memory facts will be quarantined"
            )
        if self._blocks_exchange(exchange_scan):
            # info, not debug: a silently-dropped exchange must be distinguishable
            # from "nothing to extract" in the logs.
            logger.info("Memory extraction skipped: injection detected in exchange")
            return
        facts = self._extractor.extract(user_text, assistant_text)
        if not facts:
            return
        # Provenance is per fact, not per exchange: a fact whose own text trips
        # the scanner is quarantined (stored for audit, filtered out of every
        # model-facing path), while clean facts stay recallable — otherwise
        # tagging everything "untrusted" would make automatic memory write-only.
        clean: List[str] = []
        quarantined: List[str] = []
        for fact in facts:
            fact_scan = None if scanner_unavailable else self._scan(fact)
            target = (
                quarantined
                if fact_scan is None or self._flagged(fact_scan)
                else clean
            )
            target.append(fact)
        stored = self._store_many(
            clean,
            trust=TRUST_AUTO,
            user_id=user_id,
            project=project,
        )
        if quarantined:
            stored += self._store_many(
                quarantined,
                trust=TRUST_UNTRUSTED,
                user_id=user_id,
                project=project,
            )
            logger.info(
                "Memory: quarantined %d extracted fact(s) as untrusted",
                len(quarantined),
            )
        if stored:
            logger.debug("Memory service stored %d new fact(s)", stored)

    def _store_many(
        self,
        facts: List[str],
        *,
        trust: str,
        user_id: str = "",
        project: str = "",
    ) -> int:
        """Persist extracted facts, routing them through conflict detection.

        The store's ``add`` path appends blindly, which is how two contradictory
        values ended up both recallable: a background extraction of the *user's
        own words* could contradict a fact the user stated explicitly, and both
        were then injected into later prompts. Automatic extraction is a
        different channel from an explicit statement, so a contradiction is a
        conflict, not a correction: the new fact is stored as ``conflicted`` and
        withheld until the user decides (``jarvis memory conflicts``).

        A store without the richer API keeps the legacy behaviour, because the
        integration must keep working with third-party backends.
        """
        recorder = getattr(self._store, "record", None)
        if not callable(recorder):
            return self._store.add_many_with_trust(
                facts, source=AUTO_SOURCE, trust=trust
            )
        from openjarvis.memory.intelligence import MemoryIntelligence

        intelligence = MemoryIntelligence(self._store)
        stored = 0
        for text in facts:
            try:
                outcome = intelligence.remember(
                    text,
                    source=AUTO_SOURCE,
                    trust=trust,
                    user_id=user_id,
                    project=project,
                    # Pass trust explicitly: the text was already scanned per
                    # fact above, and re-scanning would give a second, possibly
                    # different verdict for the same string.
                )
            except Exception:  # noqa: BLE001 - one bad fact must not lose the others
                logger.debug("Memory: could not store extracted fact", exc_info=True)
                continue
            if outcome.written:
                stored += 1
            if outcome.needs_decision:
                logger.info(
                    "Memory: extracted fact contradicts an existing one; "
                    "withheld pending a decision"
                )
        return stored

    def _enforce_ttl(self) -> None:
        """Expire ``auto`` facts past ``ttl_days``, if TTL is enabled.

        Called once on startup and once per background pass.  Expiry is
        best-effort: a store that does not implement ``expire`` (a third-party
        backend) must not break extraction, so ``NotImplementedError`` is logged
        once and then ignored.  Any other failure is logged and swallowed for the
        same reason — losing an extraction is worse than skipping one expiry
        pass.
        """
        if self._ttl_seconds <= 0:
            return
        try:
            expired = self._store.expire(ttl_seconds=self._ttl_seconds)
        except NotImplementedError:
            if not self._ttl_unavailable_logged:
                logger.info(
                    "Memory TTL is configured but this fact store cannot expire facts"
                )
                self._ttl_unavailable_logged = True
            return
        except Exception:  # noqa: BLE001 — expiry must never break extraction
            logger.warning("Memory TTL expiry failed", exc_info=True)
            return
        if expired:
            logger.info("Memory: expired %d fact(s) past TTL", len(expired))

    # -- store passthroughs -------------------------------------------------

    def list_facts(self) -> List[Fact]:
        return self._store.list()

    def clear_facts(self) -> int:
        return self._store.clear()

    def fact_count(self) -> int:
        return self._store.count()


def build_memory_service(
    config: Any,
    engine: Any,
    default_model: str = "",
    *,
    event_bus: EventBus | None = None,
) -> Optional[MemoryService]:
    """Build a :class:`MemoryService` from config, or ``None`` if disabled.

    Reads the ``[memory]`` section (``config.memory`` / ``config.tools.storage``)
    for ``enabled``, ``backend``, ``extraction_model``, ``max_facts`` and
    ``facts_path``.  Returns ``None`` when memory is disabled or no engine /
    extraction model is available, so callers can simply do::

        svc = build_memory_service(config, engine, model)
        if svc is not None:
            svc.start()
    """
    mem = getattr(config, "memory", None)
    if mem is None or not getattr(mem, "enabled", False):
        return None
    if engine is None:
        return None

    model = getattr(mem, "extraction_model", "") or default_model
    if not model:
        logger.debug("Memory service disabled: no extraction model available")
        return None

    store = create_fact_store(
        getattr(mem, "backend", "local"),
        path=getattr(mem, "facts_path", None),
        max_facts=getattr(mem, "max_facts", 1000),
    )
    extractor = FactExtractor(engine, model)
    ttl_days = float(getattr(mem, "ttl_days", 0.0) or 0.0)
    return MemoryService(
        store,
        extractor,
        event_bus=event_bus,
        scanner=_build_scanner(),
        ttl_seconds=ttl_days * 86400.0,
    )


def _build_scanner() -> Any:
    """Construct an injection scanner, or ``None`` if unavailable. Never raises —
    memory must work even if the security module can't load."""
    try:
        from openjarvis.security.injection_scanner import InjectionScanner

        return InjectionScanner()
    except Exception:  # noqa: BLE001 — scanner is an optional defence layer
        logger.warning(
            "Injection scanner unavailable; extracted memory facts will be quarantined",
            exc_info=True,
        )
        return None


def publish_completed_exchange(
    bus: EventBus | None,
    user_text: str,
    assistant_text: str = "",
    *,
    source: str = "",
    user_id: str = "",
    project: str = "",
) -> bool:
    """Publish a completed chat exchange for lifecycle subscribers."""
    if bus is None or not user_text or not user_text.strip():
        return False
    data: dict[str, str] = {
        "user_text": user_text,
        "assistant_text": assistant_text or "",
        "source": source,
    }
    if (user_id or "").strip():
        data["user_id"] = user_id.strip()
    if (project or "").strip():
        data["project"] = project.strip()
    bus.publish(EventType.CHAT_EXCHANGE_COMPLETED, data)
    return True


__all__ = ["MemoryService", "build_memory_service", "publish_completed_exchange"]
