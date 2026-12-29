"""Measured model health, not assumed model health.

:mod:`openjarvis.orchestration.capabilities` answers *what a model can do* from
engine/catalog evidence. It deliberately cannot answer *is this model working
right now* - that is only knowable by calling it, and pretending otherwise is
how a router sends a request to a dead endpoint and calls the resulting failure
a model limitation.

This module keeps that second kind of evidence. It is small and boring on
purpose:

* an observation is only created by a real call result (``observe``), with the
  measured wall-clock latency and whether the call succeeded;
* availability is **tri-state**: ``True`` (worked since the last failure),
  ``False`` (failed recently and has not worked since), ``None`` (no evidence, or
  the cooldown has elapsed and the model deserves another try);
* a failure never disables a model forever. After ``cooldown_seconds`` it is
  eligible again, so one timeout does not poison the only local model;
* if filtering would leave *no* candidate at all, the registry returns the
  original list and says it forced them through. "No model available" is only
  reported when it is true, not because a filter was too eager.

Nothing here performs network I/O, downloads a model, or invents a sample.

Durability
----------
``jarvis health --json`` runs in a different process from the assistant, so
in-memory counters alone always read as "no model observations recorded".
The default registry therefore mirrors its observations into a small
per-process snapshot under ``<OPENJARVIS_HOME>/model_health/<pid>.json``
(atomic replace, bounded retention) and merges readable snapshots from other
processes on every read. Nothing is fabricated: a snapshot only ever contains
outcomes this module was actually given through ``observe`` / ``observe_outcomes``.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

DEFAULT_COOLDOWN_SECONDS = 120.0
#: Keep the registry bounded: a long-lived process should not grow it forever.
MAX_TRACKED_MODELS = 64
#: Weight of the newest latency sample in the moving average. Low enough to
#: survive one cold-start outlier, high enough to follow a real slowdown.
LATENCY_EWMA_ALPHA = 0.3

#: Snapshot bookkeeping (mirrors ``core.verifier_health``).
_SNAPSHOT_VERSION = 1
_SNAPSHOT_RETENTION_SECONDS = 7 * 24 * 60 * 60
_MAX_SNAPSHOT_FILES = 64
_SNAPSHOT_DIR_NAME = "model_health"
_NUMERIC_FIELDS = (
    "last_ok_at",
    "last_failure_at",
    "last_latency_ms",
    "avg_latency_ms",
    "last_load_ms",
    "avg_load_ms",
    "last_decode_ms_per_token",
    "avg_decode_ms_per_token",
)
_COUNT_FIELDS = ("successes", "failures")


def _key(model_id: str, engine_key: str) -> Tuple[str, str]:
    return (str(model_id or ""), str(engine_key or ""))


def _safe_error(error: Any) -> str:
    """Bound and credential-redact an error string before storing/persisting it."""
    if not error:
        return ""
    text = str(error)
    try:
        from openjarvis.observability.redaction import redact_text

        return redact_text(text, max_length=300)
    except Exception:  # pragma: no cover - redaction must not break health
        return text[:300]


@dataclass
class ModelHealth:
    """What this process has observed about one model."""

    model_id: str
    engine_key: str = ""
    successes: int = 0
    failures: int = 0
    last_ok_at: float = 0.0
    last_failure_at: float = 0.0
    last_error: str = ""
    last_latency_ms: float = 0.0
    avg_latency_ms: float = 0.0
    #: Ollama's own ``load_duration`` for the last call. A warm call reports
    #: milliseconds; a reload reports tens of seconds. Recorded separately from
    #: the end-to-end latency because routing needs to price a *reload*, which
    #: is the dominant cost of switching models on a small GPU.
    last_load_ms: float = 0.0
    avg_load_ms: float = 0.0
    #: Decode rate in milliseconds per generated token, from ``eval_duration``
    #: and ``eval_count``. This is the model's real throughput, independent of
    #: how long the prompt was.
    last_decode_ms_per_token: float = 0.0
    avg_decode_ms_per_token: float = 0.0

    @property
    def samples(self) -> int:
        return self.successes + self.failures

    def availability(self, *, now: float, cooldown: float) -> Optional[bool]:
        """``True`` / ``False`` / ``None`` - never a guess beyond the evidence."""
        if self.last_ok_at and self.last_ok_at >= self.last_failure_at:
            return True
        if self.last_failure_at:
            if now - self.last_failure_at < cooldown:
                return False
            return None
        return None

    def to_dict(
        self,
        *,
        now: Optional[float] = None,
        cooldown: float = DEFAULT_COOLDOWN_SECONDS,
    ) -> Dict[str, Any]:
        stamp = time.time() if now is None else now
        state = self.availability(now=stamp, cooldown=cooldown)
        return {
            "model": self.model_id,
            "engine": self.engine_key,
            "available": state,
            "samples": self.samples,
            "successes": self.successes,
            "failures": self.failures,
            "last_latency_ms": round(self.last_latency_ms, 3),
            "avg_latency_ms": round(self.avg_latency_ms, 3),
            "last_load_ms": round(self.last_load_ms, 3),
            "avg_load_ms": round(self.avg_load_ms, 3),
            "last_decode_ms_per_token": round(self.last_decode_ms_per_token, 4),
            "avg_decode_ms_per_token": round(self.avg_decode_ms_per_token, 4),
            "last_error": self.last_error,
        }

    def to_record(self) -> Dict[str, Any]:
        """Raw counters/timestamps for the per-process snapshot file."""
        return {
            "model_id": self.model_id,
            "engine_key": self.engine_key,
            "successes": self.successes,
            "failures": self.failures,
            "last_ok_at": self.last_ok_at,
            "last_failure_at": self.last_failure_at,
            "last_error": self.last_error,
            "last_latency_ms": self.last_latency_ms,
            "avg_latency_ms": self.avg_latency_ms,
            "last_load_ms": self.last_load_ms,
            "avg_load_ms": self.avg_load_ms,
            "last_decode_ms_per_token": self.last_decode_ms_per_token,
            "avg_decode_ms_per_token": self.avg_decode_ms_per_token,
        }


@dataclass
class HealthFilterResult:
    """The candidate list after health filtering, with the decision recorded."""

    candidates: List[Any]
    dropped: List[Dict[str, Any]] = field(default_factory=list)
    forced_through: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dropped_unavailable": list(self.dropped),
            "forced_through_when_all_unavailable": self.forced_through,
        }


def _snapshot_dir() -> Path:
    # Imported lazily: ``OPENJARVIS_HOME`` may change between tests, and
    # ``core.paths`` must be asked at call time, not bound at import time.
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / _SNAPSHOT_DIR_NAME


def _prune_snapshots(directory: Path) -> None:
    """Bound the snapshot directory. Best effort; never raises."""
    try:
        candidates = [
            path for path in directory.glob("*.json") if path.stem.isdigit()
        ]
    except OSError:
        return
    cutoff = time.time() - _SNAPSHOT_RETENTION_SECONDS
    alive: List[Tuple[float, Path]] = []
    for path in candidates:
        try:
            modified = path.stat().st_mtime
        except OSError:
            continue
        if modified < cutoff:
            try:
                path.unlink()
            except OSError:
                pass
            continue
        alive.append((modified, path))
    if len(alive) > _MAX_SNAPSHOT_FILES:
        alive.sort()
        for _modified, path in alive[: len(alive) - _MAX_SNAPSHOT_FILES]:
            try:
                path.unlink()
            except OSError:
                pass


def _clean_entry(raw: Any, *, now: float) -> Optional[ModelHealth]:
    """Validate one persisted record; malformed records are dropped."""
    if not isinstance(raw, Mapping):
        return None
    model_id = raw.get("model_id")
    if not isinstance(model_id, str) or not model_id.strip():
        return None
    engine_key = raw.get("engine_key", "")
    if not isinstance(engine_key, str):
        engine_key = ""
    values: Dict[str, float] = {}
    for name in _NUMERIC_FIELDS:
        value = raw.get(name, 0.0)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            value = 0.0
        values[name] = max(0.0, float(value))
    # A future timestamp is not evidence; it is a broken or forged file.
    if (
        values["last_ok_at"] > now + 300
        or values["last_failure_at"] > now + 300
    ):
        return None
    counts: Dict[str, int] = {}
    for name in _COUNT_FIELDS:
        value = raw.get(name, 0)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            value = 0
        counts[name] = max(0, int(value))
    error = raw.get("last_error", "")
    if not isinstance(error, str):
        error = ""
    error = _safe_error(error)
    return ModelHealth(
        model_id=model_id,
        engine_key=engine_key,
        successes=counts["successes"],
        failures=counts["failures"],
        last_ok_at=values["last_ok_at"],
        last_failure_at=values["last_failure_at"],
        last_error=error,
        last_latency_ms=values["last_latency_ms"],
        avg_latency_ms=values["avg_latency_ms"],
        last_load_ms=values["last_load_ms"],
        avg_load_ms=values["avg_load_ms"],
        last_decode_ms_per_token=values["last_decode_ms_per_token"],
        avg_decode_ms_per_token=values["avg_decode_ms_per_token"],
    )


def _read_snapshot_entries(*, exclude_pid: Optional[int] = None) -> List[ModelHealth]:
    """Read every readable snapshot except this process's own file.

    This process's in-memory registry is authoritative for its own
    observations, so skipping its file avoids counting them twice.
    """
    entries: List[ModelHealth] = []
    try:
        directory = _snapshot_dir()
    except Exception:  # pragma: no cover - a bad home must not break health
        return entries
    if not directory.is_dir():
        return entries
    now = time.time()
    limit = _MAX_SNAPSHOT_FILES * MAX_TRACKED_MODELS
    for path in sorted(directory.glob("*.json")):
        if not path.stem.isdigit():
            continue
        if exclude_pid is not None and int(path.stem) == exclude_pid:
            continue
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (
            not isinstance(document, dict)
            or document.get("version") != _SNAPSHOT_VERSION
        ):
            continue
        raw_models = document.get("models")
        if not isinstance(raw_models, list):
            continue
        for raw in raw_models[: MAX_TRACKED_MODELS * 4]:
            entry = _clean_entry(raw, now=now)
            if entry is not None:
                entries.append(entry)
        if len(entries) >= limit:
            break
    return entries[:limit]


def _merge_group(entries: Sequence[ModelHealth]) -> ModelHealth:
    """Combine observations for one (model, engine) key from several processes."""
    first = entries[0]
    merged = ModelHealth(model_id=first.model_id, engine_key=first.engine_key)
    merged.successes = sum(entry.successes for entry in entries)
    merged.failures = sum(entry.failures for entry in entries)
    merged.last_ok_at = max(entry.last_ok_at for entry in entries)
    merged.last_failure_at = max(entry.last_failure_at for entry in entries)
    latest = max(
        entries, key=lambda entry: max(entry.last_ok_at, entry.last_failure_at)
    )
    merged.last_latency_ms = latest.last_latency_ms
    merged.last_load_ms = latest.last_load_ms
    merged.last_decode_ms_per_token = latest.last_decode_ms_per_token
    success_weight = sum(entry.successes for entry in entries)
    if success_weight > 0:
        successful = [entry for entry in entries if entry.successes > 0]
        merged.avg_latency_ms = (
            sum(entry.avg_latency_ms * entry.successes for entry in successful)
            / success_weight
        )
        load_weight = sum(entry.successes for entry in successful)
        merged.avg_load_ms = (
            sum(entry.avg_load_ms * entry.successes for entry in successful)
            / load_weight
        )
        merged.avg_decode_ms_per_token = (
            sum(
                entry.avg_decode_ms_per_token * entry.successes
                for entry in successful
            )
            / load_weight
        )
    else:
        merged.avg_latency_ms = latest.avg_latency_ms
        merged.avg_load_ms = latest.avg_load_ms
        merged.avg_decode_ms_per_token = latest.avg_decode_ms_per_token
    if merged.last_ok_at >= merged.last_failure_at:
        merged.last_error = ""
    else:
        failed = max(entries, key=lambda entry: entry.last_failure_at)
        merged.last_error = failed.last_error
    return merged


def _merge_entries(
    local: Mapping[Tuple[str, str], ModelHealth],
    remote: Sequence[ModelHealth],
) -> Dict[Tuple[str, str], ModelHealth]:
    if not remote:
        return dict(local)
    grouped: Dict[Tuple[str, str], List[ModelHealth]] = {}
    for entry in list(local.values()) + list(remote):
        grouped.setdefault(_key(entry.model_id, entry.engine_key), []).append(entry)
    merged: Dict[Tuple[str, str], ModelHealth] = {}
    for key, group in grouped.items():
        merged[key] = group[0] if len(group) == 1 else _merge_group(group)
    return merged


class ModelHealthRegistry:
    """Thread-safe, bounded store of real model observations."""

    def __init__(
        self,
        *,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        clock: Any = None,
        persist: bool = False,
    ) -> None:
        self._cooldown = max(1.0, float(cooldown_seconds))
        self._clock = clock or time.time
        #: ``True`` mirrors observations into this process's snapshot file and
        #: reads other processes' snapshots on every read. Explicitly injected
        #: registries stay in-memory (pure) unless the caller opts in.
        self._persist = bool(persist)
        self._lock = threading.Lock()
        self._models: Dict[Tuple[str, str], ModelHealth] = {}

    # -- persistence -------------------------------------------------------

    def _records_locked(self) -> List[Dict[str, Any]]:
        return [entry.to_record() for entry in self._models.values()]

    def _write_snapshot(self, payload: List[Dict[str, Any]]) -> None:
        try:
            target = _snapshot_dir() / f"{os.getpid()}.json"
            if not payload:
                target.unlink(missing_ok=True)
                return
            directory = target.parent
            directory.mkdir(parents=True, exist_ok=True)
            temporary = directory / f".{os.getpid()}.tmp"
            document = {
                "version": _SNAPSHOT_VERSION,
                "pid": os.getpid(),
                "written_at": time.time(),
                "models": payload,
            }
            temporary.write_text(
                json.dumps(document, sort_keys=True), encoding="utf-8"
            )
            os.replace(temporary, target)
            _prune_snapshots(directory)
        except Exception:  # pragma: no cover - a read-only home must stay usable
            logger.debug("Model health snapshot write failed", exc_info=True)

    def remove_snapshot(self) -> None:
        """Delete this process's snapshot file (best effort)."""
        try:
            (_snapshot_dir() / f"{os.getpid()}.json").unlink(missing_ok=True)
        except Exception:  # pragma: no cover - best effort
            logger.debug("Could not remove model health snapshot", exc_info=True)

    def _view(self) -> Dict[Tuple[str, str], ModelHealth]:
        with self._lock:
            local = {key: replace(entry) for key, entry in self._models.items()}
        if not self._persist:
            return local
        remote = _read_snapshot_entries(exclude_pid=os.getpid())
        return _merge_entries(local, remote)

    # -- writes ------------------------------------------------------------

    def observe(
        self,
        model_id: str,
        *,
        engine_key: str = "",
        latency_ms: float = 0.0,
        ok: bool = True,
        error: str = "",
        load_ms: Optional[float] = None,
        decode_ms_per_token: Optional[float] = None,
    ) -> Optional[ModelHealth]:
        """Record one real call outcome. Empty model ids are ignored.

        ``load_ms`` and ``decode_ms_per_token`` are optional so existing callers
        keep working. When supplied they are the engine's own counters, which is
        what lets routing price a reload instead of guessing.
        """
        if not str(model_id or "").strip():
            return None
        stamp = self._clock()
        try:
            latency = max(0.0, float(latency_ms))
        except (TypeError, ValueError):
            latency = 0.0
        try:
            load = None if load_ms is None else max(0.0, float(load_ms))
        except (TypeError, ValueError):
            load = None
        try:
            decode = (
                None
                if decode_ms_per_token is None
                else max(0.0, float(decode_ms_per_token))
            )
        except (TypeError, ValueError):
            decode = None
        key = _key(model_id, engine_key)
        with self._lock:
            entry = self._models.get(key)
            if entry is None:
                if len(self._models) >= MAX_TRACKED_MODELS:
                    # Drop the least-recently-seen entry, never the one being
                    # updated: bounded memory must not lose the newest fact.
                    oldest = min(
                        self._models.items(),
                        key=lambda item: max(
                            item[1].last_ok_at, item[1].last_failure_at
                        ),
                    )
                    self._models.pop(oldest[0], None)
                entry = ModelHealth(model_id=str(model_id), engine_key=str(engine_key))
                self._models[key] = entry
            entry.last_latency_ms = latency
            if load is not None:
                entry.last_load_ms = load
                if entry.avg_load_ms <= 0.0:
                    entry.avg_load_ms = load
                else:
                    entry.avg_load_ms = (
                        LATENCY_EWMA_ALPHA * load
                        + (1.0 - LATENCY_EWMA_ALPHA) * entry.avg_load_ms
                    )
            if decode is not None and decode > 0.0:
                entry.last_decode_ms_per_token = decode
                if entry.avg_decode_ms_per_token <= 0.0:
                    entry.avg_decode_ms_per_token = decode
                else:
                    entry.avg_decode_ms_per_token = (
                        LATENCY_EWMA_ALPHA * decode
                        + (1.0 - LATENCY_EWMA_ALPHA) * entry.avg_decode_ms_per_token
                    )
            if ok:
                entry.successes += 1
                entry.last_ok_at = stamp
                if entry.avg_latency_ms <= 0.0:
                    entry.avg_latency_ms = latency
                else:
                    entry.avg_latency_ms = (
                        LATENCY_EWMA_ALPHA * latency
                        + (1.0 - LATENCY_EWMA_ALPHA) * entry.avg_latency_ms
                    )
                entry.last_error = ""
            else:
                entry.failures += 1
                entry.last_failure_at = stamp
                entry.last_error = _safe_error(error)
            if self._persist:
                # Written under the lock so concurrent observations cannot
                # land in the snapshot file out of order.
                self._write_snapshot(self._records_locked())
        return entry

    def clear(self, model_id: str = "", engine_key: str = "") -> None:
        with self._lock:
            if not model_id:
                self._models.clear()
            else:
                self._models.pop(_key(model_id, engine_key), None)
            if self._persist:
                self._write_snapshot(self._records_locked())

    # -- reads -------------------------------------------------------------

    def health(self, model_id: str, engine_key: str = "") -> Optional[ModelHealth]:
        view = self._view()
        entry = view.get(_key(model_id, engine_key))
        if entry is None and engine_key:
            # An observation made without an engine key (a caller that only
            # knows the model id) still applies to that model on any engine.
            entry = view.get(_key(model_id, ""))
        return entry

    def status(self, model_id: str, engine_key: str = "") -> Optional[bool]:
        entry = self.health(model_id, engine_key)
        if entry is None:
            return None
        return entry.availability(now=self._clock(), cooldown=self._cooldown)

    def latencies(self) -> Dict[Tuple[str, str], float]:
        """Measured average latency per model, for speed-aware routing."""
        return {
            key: entry.avg_latency_ms
            for key, entry in self._view().items()
            if entry.avg_latency_ms > 0.0
        }

    def snapshot(self) -> Dict[str, Any]:
        now = self._clock()
        view = self._view()
        entries = [
            entry.to_dict(now=now, cooldown=self._cooldown)
            for entry in view.values()
        ]
        return {
            "cooldown_seconds": self._cooldown,
            "models": sorted(entries, key=lambda item: item["model"]),
        }

    def filter(self, candidates: Sequence[Any]) -> HealthFilterResult:
        """Drop only models *positively measured* unavailable.

        A model with no observation, or whose cooldown elapsed, stays a
        candidate: absence of evidence is not evidence of failure.
        """
        now = self._clock()
        view = self._view()
        kept: List[Any] = []
        dropped: List[Dict[str, Any]] = []
        for model in candidates:
            model_id = str(getattr(model, "model_id", "") or "")
            engine_key = str(getattr(model, "engine_key", "") or "")
            entry = view.get(_key(model_id, engine_key))
            if entry is None and engine_key:
                entry = view.get(_key(model_id, ""))
            if (
                entry is not None
                and entry.availability(now=now, cooldown=self._cooldown) is False
            ):
                dropped.append(
                    {
                        "model": model_id,
                        "reason": entry.last_error or "recent failure",
                        "age_seconds": round(now - entry.last_failure_at, 1),
                    }
                )
                continue
            kept.append(model)
        forced = False
        if not kept and candidates:
            # Failing closed with zero candidates would turn one transient error
            # into "JARVIS has no model" for the whole cooldown. Retry the model
            # instead, and record that the filter was overruled.
            forced = True
            return HealthFilterResult(
                candidates=list(candidates),
                dropped=dropped,
                forced_through=forced,
            )
        return HealthFilterResult(
            candidates=kept, dropped=dropped, forced_through=forced
        )

    def observe_outcomes(
        self,
        outcomes: Iterable[Any],
        *,
        engine_key: str = "",
        success: Any = None,
        metrics: Any = None,
    ) -> int:
        """Record per-step outcomes produced by the coordinator.

        ``success`` is a callable taking one outcome; the default accepts an
        outcome whose model produced a usable result. Steps that never ran (no
        ``model_id``) are skipped. ``metrics`` optionally returns
        ``{"load_ms": ..., "decode_ms_per_token": ...}`` for one outcome, so the
        engine's own counters reach the registry that routing reads.
        """
        recorded = 0
        judge = success or (lambda outcome: bool(getattr(outcome, "ok", False)))
        for outcome in outcomes:
            model_id = str(getattr(outcome, "model_id", "") or "")
            if not model_id:
                continue
            latency = getattr(outcome, "duration_ms", 0.0) or 0.0
            extra = {}
            if callable(metrics):
                got = metrics(outcome)
                if isinstance(got, Mapping):
                    extra = dict(got)
            self.observe(
                model_id,
                engine_key=engine_key,
                latency_ms=latency,
                ok=bool(judge(outcome)),
                error=str(
                    getattr(outcome, "error", "")
                    or getattr(outcome, "tool_error", "")
                    or ""
                ),
                load_ms=extra.get("load_ms"),
                decode_ms_per_token=extra.get("decode_ms_per_token"),
            )
            recorded += 1
        return recorded


_DEFAULT: Optional[ModelHealthRegistry] = None
_DEFAULT_LOCK = threading.Lock()


def get_default_registry() -> ModelHealthRegistry:
    """The process-wide registry used when a caller does not inject one."""
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            _DEFAULT = ModelHealthRegistry(persist=True)
        return _DEFAULT


def reset_default_registry(*, remove_snapshots: bool = False) -> None:
    """Clear observations (tests and explicit operator resets).

    ``remove_snapshots`` also deletes this process's snapshot file. It never
    touches another process's snapshot; tests run against a throwaway
    ``OPENJARVIS_HOME`` so this process's file is the only one.
    """
    registry = get_default_registry()
    registry.clear()
    if remove_snapshots:
        registry.remove_snapshot()


__all__ = [
    "DEFAULT_COOLDOWN_SECONDS",
    "HealthFilterResult",
    "ModelHealth",
    "ModelHealthRegistry",
    "get_default_registry",
    "reset_default_registry",
]
