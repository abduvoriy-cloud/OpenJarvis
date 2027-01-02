"""Always-ready lifecycle on top of the existing wake/voice loop.

``jarvis wake assist`` already owns the continuous cycle: wake word, spoken
answer, follow-up turns, return to wake standby, and a single process-local TTS
backend. This module adds the product-level lifecycle the always-ready mission
requires without creating another daemon:

* one long-lived runtime per process, with a single-start guard;
* one-time warm-up awaited before the startup greeting;
* truthful states (``INITIALIZING``, ``READY``, ``STANDBY``, ``LISTENING``,
  ``TRANSCRIBING``, ``THINKING``, ``SPEAKING``, ``ERROR``, ``SHUTTING DOWN``);
* measurements of startup, warm-up stages, response latency and standby
  reactivation.

The class is import-safe: it imports no audio, ML or CLI library and opens no
device. The wrapped loop is supplied by a factory (normally
:func:`openjarvis.speech._assistant_loop.build_assistant_loop`) or constructed
directly by tests.
"""

from __future__ import annotations

import threading
import time
from enum import Enum
from typing import Any, Callable, Optional

#: Spoken once when the runtime reaches READY, before wake standby. Kept short
#: so the greeting itself does not add seconds of synthesis on this CPU backend.
DEFAULT_STARTUP_GREETING = "Hello. Jarvis is ready. Say Hey Jarvis when you need me."


class RuntimeState(str, Enum):
    """Truthful user-visible states of the persistent voice runtime."""

    INITIALIZING = "INITIALIZING"
    READY = "READY"
    LISTENING_READY = "LISTENING_READY"
    MODEL_READY = "MODEL_READY"
    STANDBY = "STANDBY"
    LISTENING = "LISTENING"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    ERROR = "ERROR"
    SHUTTING_DOWN = "SHUTTING_DOWN"


class RuntimeAlreadyStarted(RuntimeError):
    """``start()`` was called twice on one runtime instance."""


class AlwaysReadyRuntime:
    """Lifecycle controller around one built AssistantLoop.

    ``factory`` is called at most once. Startup fails closed: an exception in
    the factory is recorded as ``ERROR`` and re-raised so the CLI can release
    its session lock and exit non-zero. A greeting or warm-up failure is not
    fatal -- the runtime reports the measured state and continues to standby.
    """

    def __init__(
        self,
        *,
        factory: Callable[[], Any],
        on_state: Optional[Callable[[RuntimeState, str], None]] = None,
        greeting: str = DEFAULT_STARTUP_GREETING,
        warmup_timeout: float = 150.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._factory = factory
        self._on_state = on_state
        self._greeting = str(greeting or "")
        self._warmup_timeout = max(0.0, float(warmup_timeout))
        self._clock = clock
        self._lock = threading.RLock()
        # Serializes state transitions with their observers so a slower
        # callback for an older state cannot overwrite a newer one in the
        # persisted status (e.g. LISTENING_READY after MODEL_READY).
        self._notify_lock = threading.RLock()
        self._state = RuntimeState.INITIALIZING
        self._detail = ""
        self._started = False
        self._shutdown = False
        self._loop: Any = None
        self._greeting_active = False
        self._standby_at: Optional[float] = None
        self._turn_started_at: Optional[float] = None
        self._started_at: Optional[float] = None
        self._deferred = False
        self._warmup_stop = threading.Event()
        self._warmup_thread: Optional[threading.Thread] = None
        self._response_latencies_ms: list[float] = []
        self._reactivation_latencies_ms: list[float] = []
        self._metrics: dict[str, Any] = {
            "init_ms": None,
            "warmup_ms": None,
            "tts_init_ms": None,
            "stt_init_ms": None,
            "model_init_ms": None,
            "startup_ms": None,
            "greeting_spoken": None,
            "first_response_ms": None,
            "subsequent_response_ms": None,
            "response_count": 0,
            "standby_reactivation_ms": None,
            "warmup_completed": None,
            # Mission 10: truthful split for the non-blocking startup path.
            "wake_detector_ready_ms": None,
            "microphone_ready_ms": None,
            "listening_ready_ms": None,
            "model_ready_ms": None,
            "usable_wake_ms": None,
        }

    # -- inspection --------------------------------------------------------

    @property
    def state(self) -> RuntimeState:
        with self._lock:
            return self._state

    @property
    def detail(self) -> str:
        with self._lock:
            return self._detail

    @property
    def loop(self) -> Any:
        with self._lock:
            return self._loop

    @property
    def started(self) -> bool:
        with self._lock:
            return self._started

    @property
    def shutdown_requested(self) -> bool:
        with self._lock:
            return self._shutdown

    @property
    def metrics(self) -> dict[str, Any]:
        with self._lock:
            snapshot = dict(self._metrics)
            snapshot["response_latencies_ms"] = list(self._response_latencies_ms)
            snapshot["reactivation_latencies_ms"] = list(
                self._reactivation_latencies_ms
            )
            return snapshot

    def _notify_state(self, state: RuntimeState, detail: str = "") -> None:
        with self._notify_lock:
            with self._lock:
                self._state = state
                self._detail = str(detail or "")
                callback = self._on_state
            if callback is None:
                return
            try:
                callback(state, str(detail or ""))
            except Exception:  # noqa: BLE001 - status reporting never breaks runtime
                pass

    def _to_standby(self, detail: str = "") -> None:
        now = self._clock()
        with self._lock:
            if self._state is not RuntimeState.STANDBY or self._standby_at is None:
                self._standby_at = now
        self._notify_state(RuntimeState.STANDBY, detail)

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> Any:
        """Build components once, await warm-up, greet, enter standby."""
        with self._lock:
            if self._started:
                raise RuntimeAlreadyStarted(
                    "always-ready runtime has already been started"
                )
            self._started = True
            self._shutdown = False

        started_at = self._clock()
        with self._lock:
            self._started_at = started_at
        self._notify_state(RuntimeState.INITIALIZING, "building components")
        init_started = self._clock()
        try:
            loop = self._factory()
        except BaseException as exc:
            with self._lock:
                self._metrics["init_ms"] = round(
                    (self._clock() - init_started) * 1000.0, 1
                )
                self._metrics["startup_ms"] = round(
                    (self._clock() - started_at) * 1000.0, 1
                )
            self._notify_state(RuntimeState.ERROR, type(exc).__name__)
            raise

        with self._lock:
            self._loop = loop
            self._metrics["init_ms"] = round(
                (self._clock() - init_started) * 1000.0, 1
            )

        # The real wake-assist loop opts into the fast path: return as soon as
        # components are built, open the microphone/wake listener immediately,
        # and let the one-time model warm-up finish in the background. Other
        # loops (including test doubles) keep the historical synchronous path.
        if bool(getattr(loop, "deferred_startup", False)):
            self._deferred = True
            with self._lock:
                self._metrics["greeting_spoken"] = False
                self._metrics["startup_ms"] = round(
                    max(0.0, (self._clock() - started_at) * 1000.0), 1
                )
            self._start_deferred_warmup(loop)
            return loop

        # One-time startup warm-up. Hosts that construct a loop directly (or
        # tests with a fake loop) have no tracker; that is treated as ready.
        warm_started = self._clock()
        wait = getattr(loop, "wait_for_warmup", None)
        if callable(wait):
            try:
                wait(timeout=self._warmup_timeout)
            except Exception:  # noqa: BLE001 - timeout/failure is not fatal
                pass
        snapshot: dict[str, Any] = {}
        snapshot_fn = getattr(loop, "warmup_snapshot", None)
        if callable(snapshot_fn):
            try:
                value = snapshot_fn()
                if isinstance(value, dict):
                    snapshot = value
            except Exception:  # noqa: BLE001 - best-effort measurement
                snapshot = {}
        stages = snapshot.get("stages")
        stages = stages if isinstance(stages, dict) else {}

        def _stage_ms(name: str) -> Optional[float]:
            entry = stages.get(name)
            if not isinstance(entry, dict):
                return None
            try:
                return round(max(0.0, float(entry.get("elapsed_ms"))), 1)
            except (TypeError, ValueError):
                return None

        with self._lock:
            self._metrics["warmup_ms"] = round(
                max(0.0, (self._clock() - warm_started) * 1000.0), 1
            )
            self._metrics["tts_init_ms"] = _stage_ms("tts")
            self._metrics["stt_init_ms"] = _stage_ms("stt")
            self._metrics["model_init_ms"] = _stage_ms("llm")
            self._metrics["warmup_completed"] = bool(snapshot.get("done", True))

        self._notify_state(RuntimeState.READY, "warm-up complete")

        greet = getattr(loop, "greet", None)
        if self._greeting and callable(greet):
            self._greeting_active = True
            try:
                spoken = bool(greet(self._greeting))
            except Exception:  # noqa: BLE001 - greeting is not fatal
                spoken = False
            finally:
                self._greeting_active = False
            with self._lock:
                self._metrics["greeting_spoken"] = spoken
        else:
            with self._lock:
                self._metrics["greeting_spoken"] = False

        self._to_standby("waiting for wake word")
        with self._lock:
            self._metrics["startup_ms"] = round(
                max(0.0, (self._clock() - started_at) * 1000.0), 1
            )
        return loop

    def _start_deferred_warmup(self, loop: Any) -> None:
        """Watch the background warm-up without blocking listening startup."""
        stop = self._warmup_stop
        timeout = self._warmup_timeout

        def _watch() -> None:
            wait = getattr(loop, "wait_for_warmup", None)
            if callable(wait):
                deadline = time.monotonic() + timeout
                while not stop.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        done = bool(wait(timeout=min(0.1, remaining)))
                    except Exception:  # noqa: BLE001 - timeout/failure is not fatal
                        done = True
                    if done:
                        break
            snapshot: dict[str, Any] = {}
            snapshot_fn = getattr(loop, "warmup_snapshot", None)
            if callable(snapshot_fn):
                try:
                    value = snapshot_fn()
                    if isinstance(value, dict):
                        snapshot = value
                except Exception:  # noqa: BLE001 - best-effort measurement
                    snapshot = {}
            stages = snapshot.get("stages")
            stages = stages if isinstance(stages, dict) else {}

            def _stage_ms(name: str) -> Optional[float]:
                entry = stages.get(name)
                if not isinstance(entry, dict):
                    return None
                try:
                    return round(max(0.0, float(entry.get("elapsed_ms"))), 1)
                except (TypeError, ValueError):
                    return None

            done = bool(snapshot.get("done", False))
            now = self._clock()
            with self._lock:
                if stop.is_set():
                    return
                try:
                    total_ms = float(snapshot.get("total_ms", 0.0) or 0.0)
                except (TypeError, ValueError):
                    total_ms = 0.0
                self._metrics["warmup_ms"] = round(max(0.0, total_ms), 1)
                self._metrics["tts_init_ms"] = _stage_ms("tts")
                self._metrics["stt_init_ms"] = _stage_ms("stt")
                self._metrics["model_init_ms"] = _stage_ms("llm")
                self._metrics["warmup_completed"] = done
                if done and self._started_at is not None:
                    self._metrics["model_ready_ms"] = round(
                        max(0.0, (now - self._started_at) * 1000.0), 1
                    )
                state = self._state
                warm_done = done
            if warm_done and not stop.is_set() and state in (
                RuntimeState.LISTENING_READY,
                RuntimeState.STANDBY,
            ):
                self._notify_state(RuntimeState.MODEL_READY, "warm-up complete")

        thread = threading.Thread(
            target=_watch,
            name="runtime-warmup-watch",
            daemon=True,
        )
        self._warmup_thread = thread
        thread.start()

    def arm(self) -> Any:
        """Explicitly arm the underlying session (after ``start()``)."""
        loop = self.loop
        if loop is None:
            raise RuntimeError("runtime has not been started")
        return loop.arm()

    def run(self) -> Any:
        """Run the wake/answer loop until the user stops it."""
        if not self.started:
            self.start()
        loop = self.loop
        if loop is None:
            raise RuntimeError("runtime has not been started")
        try:
            return loop.run()
        except Exception as exc:
            self._notify_state(RuntimeState.ERROR, type(exc).__name__)
            raise

    def disarm(self, *, reason: str = "user") -> None:
        loop = self.loop
        if loop is None:
            return
        disarm = getattr(loop, "disarm", None)
        if callable(disarm):
            try:
                disarm(reason=reason)
            except TypeError:
                disarm()

    def shutdown(self, *, reason: str = "") -> bool:
        """Gracefully enter SHUTTING_DOWN and disarm; idempotent."""
        with self._lock:
            if self._shutdown:
                return False
            self._shutdown = True
        self._warmup_stop.set()
        self._notify_state(RuntimeState.SHUTTING_DOWN, reason or "shutdown")
        self.disarm(reason="user")
        watcher = self._warmup_thread
        if watcher is not None and watcher is not threading.current_thread():
            watcher.join(timeout=0.5)
        return True

    # -- event / measurement bridge ---------------------------------------

    def observe_event(self, kind: str, message: str = "") -> None:
        """Translate one AssistantLoop/session event into real runtime state.

        Called from the CLI's single event observer; never raises. The message
        is inspected only for fixed protocol tokens (``microphone open``,
        ``returning to wake standby``), never stored as content.
        """
        try:
            self._observe_event(kind, str(message or ""))
        except Exception:  # noqa: BLE001 - reporting must never break a turn
            pass

    def _observe_event(self, kind: str, message: str) -> None:
        now = self._clock()
        if kind == "greeting":
            self._notify_state(RuntimeState.SPEAKING, "startup greeting")
            return
        if kind == "detector_ready":
            if self._deferred:
                with self._lock:
                    if self._started_at is not None:
                        self._metrics["wake_detector_ready_ms"] = round(
                            max(0.0, (now - self._started_at) * 1000.0), 1
                        )
            return
        if kind == "listening_ready":
            if self._deferred:
                with self._lock:
                    elapsed = (
                        round(max(0.0, (now - self._started_at) * 1000.0), 1)
                        if self._started_at is not None
                        else 0.0
                    )
                    self._metrics["microphone_ready_ms"] = elapsed
                    self._metrics["listening_ready_ms"] = elapsed
                    self._metrics["usable_wake_ms"] = elapsed
                    self._standby_at = now
                    warm_done = self._metrics.get("warmup_completed") is True
                self._notify_state(
                    RuntimeState.LISTENING_READY,
                    "microphone open; listening for wake word",
                )
                if warm_done and not self._shutdown:
                    self._notify_state(
                        RuntimeState.MODEL_READY, "warm-up complete"
                    )
            else:
                self._to_standby("microphone open")
            return
        if kind == "wake":
            with self._lock:
                standby_at = self._standby_at
                if standby_at is not None:
                    elapsed = round(
                        max(0.0, (now - standby_at) * 1000.0), 1
                    )
                    self._reactivation_latencies_ms.append(elapsed)
                    self._metrics["standby_reactivation_ms"] = elapsed
                    self._standby_at = None
            self._notify_state(RuntimeState.LISTENING, "wake")
            return
        if kind == "mic_closed":
            self._notify_state(RuntimeState.LISTENING, "wake")
            return
        if kind in ("audio", "speech", "stt"):
            self._notify_state(RuntimeState.TRANSCRIBING, kind)
            return
        if kind in ("heard", "llm"):
            if kind == "heard":
                with self._lock:
                    self._turn_started_at = now
            self._notify_state(RuntimeState.THINKING, kind)
            return
        if kind in ("response", "reply", "tts"):
            self._notify_state(RuntimeState.SPEAKING, kind)
            return
        if kind == "playback":
            if (
                message in ("completed", "interrupted", "failed")
                and not self._greeting_active
            ):
                with self._lock:
                    started = self._turn_started_at
                    self._turn_started_at = None
                    if started is not None:
                        elapsed = round(max(0.0, (now - started) * 1000.0), 1)
                        self._response_latencies_ms.append(elapsed)
                        count = int(self._metrics.get("response_count") or 0) + 1
                        self._metrics["response_count"] = count
                        if count == 1:
                            self._metrics["first_response_ms"] = elapsed
                        else:
                            self._metrics["subsequent_response_ms"] = elapsed
            self._notify_state(RuntimeState.SPEAKING, kind)
            return
        if kind == "listening":
            if "microphone open" in message:
                self._notify_state(RuntimeState.LISTENING, kind)
            else:
                self._to_standby(kind)
            return
        if kind in ("conversation", "conversation_open"):
            self._notify_state(RuntimeState.LISTENING, kind)
            return
        if kind == "standby":
            self._to_standby(message or kind)
            return
        if kind == "exit":
            self._to_standby(kind)
            return
        if kind == "stop":
            if "returning to wake standby" in message:
                self._to_standby(kind)
            else:
                self._notify_state(RuntimeState.SHUTTING_DOWN, kind)
            return
        if kind in ("paused", "resumed"):
            self._to_standby(kind)
            return
        if kind in ("failed", "disarmed"):
            self._notify_state(RuntimeState.ERROR, kind)
            return
        if kind == "stopped":
            self._notify_state(RuntimeState.SHUTTING_DOWN, kind)


__all__ = [
    "AlwaysReadyRuntime",
    "DEFAULT_STARTUP_GREETING",
    "RuntimeAlreadyStarted",
    "RuntimeState",
]
