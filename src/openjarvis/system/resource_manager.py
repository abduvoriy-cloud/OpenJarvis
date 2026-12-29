"""Unified, bounded resource manager for OpenJarvis.

This module is the single aggregation point for the host resources that
matter to a local-first assistant:

* CPU utilisation and logical core count (psutil),
* RAM headroom measured against the blueprint targets (target >= 2 GB free,
  hard floor >= 1 GB free),
* GPU VRAM usage via the existing read-only residency probe,
* bounded concurrency admission with a process-wide slot count.

It is deliberately best-effort and read-only at the probe layer: a failed
probe becomes ``unknown`` and never raises, and admission only rejects when a
measured RAM headroom falls below the hard floor.  Env overrides let the
owner tune policy without editing code or the live config file:

* ``OPENJARVIS_RESOURCE_MAX_PARALLEL`` (default 2, clamped 1-16)
* ``OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB`` (default 1024)
* ``OPENJARVIS_RESOURCE_TARGET_FREE_RAM_MB`` (default 2048)
"""

from __future__ import annotations

import contextlib
import math
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping, Optional

__all__ = [
    "Admission",
    "DEFAULT_MAX_PARALLEL",
    "DEFAULT_MIN_FREE_RAM_MB",
    "DEFAULT_TARGET_FREE_RAM_MB",
    "ResourceBusy",
    "ResourceExhausted",
    "ResourceManager",
    "ResourcePolicy",
    "get_resource_manager",
    "reset_resource_manager",
]

SCHEMA_VERSION = 1
_MIB = 1024.0 * 1024.0
DEFAULT_MAX_PARALLEL = 2
MAX_PARALLEL_CAP = 16
DEFAULT_MIN_FREE_RAM_MB = 1024
DEFAULT_TARGET_FREE_RAM_MB = 2048
DEFAULT_MAX_VRAM_USED_FRACTION = 0.90
DEFAULT_MODERATE_VRAM_USED_FRACTION = 0.70
DEFAULT_SNAPSHOT_TTL_S = 1.0


class ResourceExhausted(RuntimeError):
    """Raised when a measured hard resource floor forbids admission."""


class ResourceBusy(ResourceExhausted):
    """Raised when no concurrency slot becomes available within the timeout."""


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(low, min(parsed, high))


def _safe_float(value: Any) -> Optional[float]:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def _env_int(environ: Mapping[str, str], name: str, default: int) -> int:
    raw = str(environ.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True, slots=True)
class ResourcePolicy:
    """Bounded resource policy for the unified manager."""

    max_parallel: int = DEFAULT_MAX_PARALLEL
    min_free_ram_mb: int = DEFAULT_MIN_FREE_RAM_MB
    target_free_ram_mb: int = DEFAULT_TARGET_FREE_RAM_MB
    max_vram_used_fraction: float = DEFAULT_MAX_VRAM_USED_FRACTION
    moderate_vram_used_fraction: float = DEFAULT_MODERATE_VRAM_USED_FRACTION

    def __post_init__(self) -> None:
        parallel = _clamp_int(self.max_parallel, DEFAULT_MAX_PARALLEL, 1, MAX_PARALLEL_CAP)
        minimum = max(0, _clamp_int(self.min_free_ram_mb, DEFAULT_MIN_FREE_RAM_MB, 0, 1_000_000))
        target = max(minimum, _clamp_int(self.target_free_ram_mb, DEFAULT_TARGET_FREE_RAM_MB, minimum, 1_000_000))
        hard = _safe_float(self.max_vram_used_fraction)
        if hard is None or hard <= 0.0 or hard > 1.0:
            hard = DEFAULT_MAX_VRAM_USED_FRACTION
        moderate = _safe_float(self.moderate_vram_used_fraction)
        if moderate is None or moderate <= 0.0 or moderate > hard:
            moderate = min(DEFAULT_MODERATE_VRAM_USED_FRACTION, hard)
        object.__setattr__(self, "max_parallel", parallel)
        object.__setattr__(self, "min_free_ram_mb", minimum)
        object.__setattr__(self, "target_free_ram_mb", target)
        object.__setattr__(self, "max_vram_used_fraction", hard)
        object.__setattr__(self, "moderate_vram_used_fraction", moderate)

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_parallel": self.max_parallel,
            "min_free_ram_mb": self.min_free_ram_mb,
            "target_free_ram_mb": self.target_free_ram_mb,
            "max_vram_used_fraction": self.max_vram_used_fraction,
            "moderate_vram_used_fraction": self.moderate_vram_used_fraction,
        }

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None) -> "ResourcePolicy":
        env = os.environ if environ is None else environ
        return cls(
            max_parallel=_env_int(
                env, "OPENJARVIS_RESOURCE_MAX_PARALLEL", DEFAULT_MAX_PARALLEL
            ),
            min_free_ram_mb=_env_int(
                env, "OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB", DEFAULT_MIN_FREE_RAM_MB
            ),
            target_free_ram_mb=_env_int(
                env,
                "OPENJARVIS_RESOURCE_TARGET_FREE_RAM_MB",
                DEFAULT_TARGET_FREE_RAM_MB,
            ),
        )


@dataclass(frozen=True, slots=True)
class Admission:
    """Handle yielded by :meth:`ResourceManager.admit`."""

    active_slots: int
    max_parallel: int
    memory_headroom: str


def _default_cpu_probe() -> Mapping[str, Any]:
    import psutil

    return {
        "percent": float(psutil.cpu_percent(interval=None)),
        "count": int(psutil.cpu_count(logical=True) or 0),
    }


def _default_memory_probe() -> Mapping[str, Any]:
    import psutil

    vm = psutil.virtual_memory()
    return {
        "total_mb": round(float(vm.total) / _MIB, 1),
        "available_mb": round(float(vm.available) / _MIB, 1),
        "used_mb": round(float(vm.used) / _MIB, 1),
        "percent": round(float(vm.percent), 1),
    }


def _default_vram_probe() -> Mapping[str, Any]:
    from openjarvis.orchestration.residency import read_vram

    return read_vram().to_dict()


class ResourceManager:
    """Aggregate CPU/RAM/VRAM state and bound concurrent admissions."""

    def __init__(
        self,
        policy: Optional[ResourcePolicy] = None,
        *,
        cpu_probe: Optional[Callable[[], Mapping[str, Any]]] = None,
        memory_probe: Optional[Callable[[], Mapping[str, Any]]] = None,
        vram_probe: Optional[Callable[[], Mapping[str, Any]]] = None,
        clock: Optional[Callable[[], float]] = None,
        snapshot_ttl_s: float = DEFAULT_SNAPSHOT_TTL_S,
    ) -> None:
        self._policy = policy or ResourcePolicy()
        self._cpu_probe = cpu_probe or _default_cpu_probe
        self._memory_probe = memory_probe or _default_memory_probe
        self._vram_probe = vram_probe or _default_vram_probe
        self._clock = clock or time.monotonic
        self._snapshot_ttl = max(0.0, float(snapshot_ttl_s))
        self._snapshot_lock = threading.Lock()
        self._snapshot_at: Optional[float] = None
        self._snapshot_cache: Optional[dict[str, Any]] = None
        self._cond = threading.Condition()
        self._active = 0
        self._waiting = 0
        self._peak = 0

    @property
    def policy(self) -> ResourcePolicy:
        return self._policy

    def _probe(self, probe: Callable[[], Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
        try:
            raw = probe()
        except Exception:  # noqa: BLE001 - probes must never break callers
            return None
        return raw if isinstance(raw, Mapping) else None

    def _cpu_section(self, raw: Optional[Mapping[str, Any]]) -> dict[str, Any]:
        if raw is None:
            return {"percent": None, "count": None, "source": "unavailable"}
        count_raw = raw.get("count")
        try:
            count = int(count_raw) if count_raw is not None else None
        except (TypeError, ValueError):
            count = None
        return {
            "percent": _safe_float(raw.get("percent")),
            "count": count if count is None or count > 0 else None,
            "source": "psutil",
        }

    def _memory_section(self, raw: Optional[Mapping[str, Any]]) -> dict[str, Any]:
        if raw is None:
            return {
                "total_mb": None,
                "available_mb": None,
                "used_mb": None,
                "percent": None,
                "headroom": "unknown",
                "source": "unavailable",
            }
        available = _safe_float(raw.get("available_mb"))
        total = _safe_float(raw.get("total_mb"))
        used = _safe_float(raw.get("used_mb"))
        percent = _safe_float(raw.get("percent"))
        headroom = self._classify_headroom(available)
        return {
            "total_mb": round(total, 1) if total is not None else None,
            "available_mb": round(available, 1) if available is not None else None,
            "used_mb": round(used, 1) if used is not None else None,
            "percent": round(percent, 1) if percent is not None else None,
            "headroom": headroom,
            "source": "psutil",
        }

    def _vram_section(self, raw: Optional[Mapping[str, Any]]) -> dict[str, Any]:
        if raw is None:
            return {
                "total_mb": None,
                "used_mb": None,
                "free_mb": None,
                "used_fraction": None,
                "pressure": "unknown",
                "source": "unavailable",
            }
        total = _safe_float(raw.get("total_mb"))
        used = _safe_float(raw.get("used_mb"))
        free = _safe_float(raw.get("free_mb"))
        source = str(raw.get("source") or "unknown")
        fraction = None
        pressure = "unknown"
        if total is not None and total > 0 and used is not None and used >= 0:
            fraction = max(0.0, min(1.0, used / total))
            if fraction >= self._policy.max_vram_used_fraction:
                pressure = "high"
            elif fraction >= self._policy.moderate_vram_used_fraction:
                pressure = "moderate"
            else:
                pressure = "low"
        return {
            "total_mb": round(total, 1) if total is not None else None,
            "used_mb": round(used, 1) if used is not None else None,
            "free_mb": round(free, 1) if free is not None else None,
            "used_fraction": round(fraction, 3) if fraction is not None else None,
            "pressure": pressure,
            "source": source,
        }

    def _classify_headroom(self, available_mb: Optional[float]) -> str:
        if available_mb is None:
            return "unknown"
        if available_mb >= self._policy.target_free_ram_mb:
            return "ok"
        if available_mb >= self._policy.min_free_ram_mb:
            return "warn"
        return "low"

    def _memory_headroom_now(self) -> str:
        raw = self._probe(self._memory_probe)
        if raw is None:
            return "unknown"
        return self._classify_headroom(_safe_float(raw.get("available_mb")))

    def _overall_pressure(self, headroom: str, vram_pressure: str) -> str:
        if headroom == "low" or vram_pressure == "high":
            return "high"
        if headroom == "warn" or vram_pressure == "moderate":
            return "moderate"
        if headroom == "unknown" and vram_pressure == "unknown":
            return "unknown"
        return "low"

    def _concurrency_section(self) -> dict[str, Any]:
        with self._cond:
            return {
                "active": self._active,
                "waiting": self._waiting,
                "limit": self._policy.max_parallel,
                "peak": self._peak,
            }

    def snapshot(self, *, force: bool = False) -> dict[str, Any]:
        """Return a bounded unified resource snapshot (never raises)."""
        now = self._clock()
        if not force and self._snapshot_ttl > 0.0:
            with self._snapshot_lock:
                if (
                    self._snapshot_cache is not None
                    and self._snapshot_at is not None
                    and (now - self._snapshot_at) < self._snapshot_ttl
                ):
                    cached = dict(self._snapshot_cache)
                    cached["concurrency"] = self._concurrency_section()
                    return cached

        cpu = self._cpu_section(self._probe(self._cpu_probe))
        memory = self._memory_section(self._probe(self._memory_probe))
        vram = self._vram_section(self._probe(self._vram_probe))
        pressure = self._overall_pressure(memory["headroom"], vram["pressure"])
        snapshot = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": time.time(),
            "pressure": pressure,
            "cpu": cpu,
            "memory": memory,
            "vram": vram,
            "concurrency": self._concurrency_section(),
            "policy": self._policy.to_dict(),
        }
        with self._snapshot_lock:
            self._snapshot_at = now
            self._snapshot_cache = {
                key: value for key, value in snapshot.items() if key != "concurrency"
            }
        return snapshot

    @contextlib.contextmanager
    def admit(self, *, timeout: Optional[float] = None) -> Iterator[Admission]:
        """Acquire one bounded concurrency slot.

        Raises :class:`ResourceExhausted` immediately when measured RAM
        headroom is below the hard floor, and :class:`ResourceBusy` when a
        slot does not become free before ``timeout`` seconds.  An unknown
        RAM probe never blocks admission.
        """
        headroom = self._memory_headroom_now()
        if headroom == "low":
            raise ResourceExhausted(
                "RAM headroom is below the configured minimum "
                f"({self._policy.min_free_ram_mb} MB free required)"
            )
        deadline: Optional[float] = None
        if timeout is not None:
            try:
                timeout_s = max(0.0, float(timeout))
            except (TypeError, ValueError):
                timeout_s = 0.0
            deadline = time.monotonic() + timeout_s
        acquired = False
        with self._cond:
            self._waiting += 1
            try:
                while self._active >= self._policy.max_parallel:
                    if deadline is None:
                        self._cond.wait()
                    else:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise ResourceBusy(
                                "no resource concurrency slot available before timeout"
                            )
                        self._cond.wait(remaining)
                headroom = self._memory_headroom_now()
                if headroom == "low":
                    raise ResourceExhausted(
                        "RAM headroom fell below the configured minimum while waiting"
                    )
                self._active += 1
                self._peak = max(self._peak, self._active)
                acquired = True
                active = self._active
            finally:
                self._waiting -= 1
                if not acquired:
                    self._cond.notify_all()
        try:
            yield Admission(
                active_slots=active,
                max_parallel=self._policy.max_parallel,
                memory_headroom=headroom,
            )
        finally:
            with self._cond:
                self._active = max(0, self._active - 1)
                self._cond.notify()


_DEFAULT_MANAGER: Optional[ResourceManager] = None
_DEFAULT_MANAGER_LOCK = threading.Lock()


def get_resource_manager(
    policy: Optional[ResourcePolicy] = None,
) -> ResourceManager:
    """Return the process-wide manager, or a fresh one when a policy is given."""
    global _DEFAULT_MANAGER
    if policy is not None:
        return ResourceManager(policy)
    with _DEFAULT_MANAGER_LOCK:
        if _DEFAULT_MANAGER is None:
            _DEFAULT_MANAGER = ResourceManager(ResourcePolicy.from_env())
        return _DEFAULT_MANAGER


def reset_resource_manager() -> None:
    """Drop the process-wide manager (used by tests and policy reloads)."""
    global _DEFAULT_MANAGER
    with _DEFAULT_MANAGER_LOCK:
        _DEFAULT_MANAGER = None
