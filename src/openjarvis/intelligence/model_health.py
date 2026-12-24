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
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

DEFAULT_COOLDOWN_SECONDS = 120.0
#: Keep the registry bounded: a long-lived process should not grow it forever.
MAX_TRACKED_MODELS = 64
#: Weight of the newest latency sample in the moving average. Low enough to
#: survive one cold-start outlier, high enough to follow a real slowdown.
LATENCY_EWMA_ALPHA = 0.3


def _key(model_id: str, engine_key: str) -> Tuple[str, str]:
    return (str(model_id or ""), str(engine_key or ""))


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


class ModelHealthRegistry:
    """Thread-safe, bounded store of real model observations."""

    def __init__(
        self,
        *,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        clock: Any = None,
    ) -> None:
        self._cooldown = max(1.0, float(cooldown_seconds))
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._models: Dict[Tuple[str, str], ModelHealth] = {}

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
                entry.last_error = str(error or "")[:300]
            return entry

    def clear(self, model_id: str = "", engine_key: str = "") -> None:
        with self._lock:
            if not model_id:
                self._models.clear()
                return
            self._models.pop(_key(model_id, engine_key), None)

    # -- reads -------------------------------------------------------------

    def health(self, model_id: str, engine_key: str = "") -> Optional[ModelHealth]:
        with self._lock:
            entry = self._models.get(_key(model_id, engine_key))
            if entry is None and engine_key:
                # An observation made without an engine key (a caller that only
                # knows the model id) still applies to that model on any engine.
                entry = self._models.get(_key(model_id, ""))
            return entry

    def status(self, model_id: str, engine_key: str = "") -> Optional[bool]:
        entry = self.health(model_id, engine_key)
        if entry is None:
            return None
        return entry.availability(now=self._clock(), cooldown=self._cooldown)

    def latencies(self) -> Dict[Tuple[str, str], float]:
        """Measured average latency per model, for speed-aware routing."""
        with self._lock:
            return {
                key: entry.avg_latency_ms
                for key, entry in self._models.items()
                if entry.avg_latency_ms > 0.0
            }

    def snapshot(self) -> Dict[str, Any]:
        now = self._clock()
        with self._lock:
            entries = [
                entry.to_dict(now=now, cooldown=self._cooldown)
                for entry in self._models.values()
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
        kept: List[Any] = []
        dropped: List[Dict[str, Any]] = []
        for model in candidates:
            model_id = str(getattr(model, "model_id", "") or "")
            engine_key = str(getattr(model, "engine_key", "") or "")
            entry = self.health(model_id, engine_key)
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
            _DEFAULT = ModelHealthRegistry()
        return _DEFAULT


def reset_default_registry() -> None:
    """Clear observations (tests and explicit operator resets)."""
    get_default_registry().clear()


__all__ = [
    "DEFAULT_COOLDOWN_SECONDS",
    "HealthFilterResult",
    "ModelHealth",
    "ModelHealthRegistry",
    "get_default_registry",
    "reset_default_registry",
]
