"""What is resident on this machine right now, and what a model switch costs.

Routing used to compare models on capability alone, which is the right question
only when inference is free. On a 4 GB GPU it is not: measured on the reference
MSI Thin 15 (RTX 2050, 4 GB), ``qwen3.5:9b`` (6.7 GB) cannot fit — 1.6 GB of it
reaches VRAM — so it decodes at 6.4 tok/s against 32.9 tok/s for the resident
2B, and each switch between them costs a 13-21 s reload. A router that ignores
that picks the slowest option for exactly the steps that use it most.

This module supplies the measurements: the GPU's VRAM, Ollama's own list of
loaded models, and a prediction of how long a call to a given model will take.
It never raises and never guesses: an unavailable probe returns "unknown", and
every caller treats unknown as "no cost evidence", not as zero cost.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)

#: How long a snapshot may be reused. ``nvidia-smi`` costs ~150-400 ms, which is
#: far too much to pay inside a per-step routing decision.
DEFAULT_TTL_S = 5.0

#: A model that does not fit in VRAM is not merely slower per token: the parts
#: that spill to system RAM are read over PCIe. Measured 32.9 -> 6.4 tok/s for a
#: 6.7 GB model on 4 GB of VRAM, which is worse than the spill ratio alone. No
#: correction factor is applied for it here - the recorded decode rate already
#: includes the spill - so ``fit_ratio`` is kept only to explain a decision.

_MIB = 1024 * 1024


@dataclass(frozen=True, slots=True)
class VramState:
    """GPU memory as the driver reports it."""

    total_bytes: Optional[int] = None
    used_bytes: Optional[int] = None
    source: str = "unknown"

    @property
    def known(self) -> bool:
        return self.total_bytes is not None and self.total_bytes > 0

    @property
    def free_bytes(self) -> Optional[int]:
        if self.total_bytes is None or self.used_bytes is None:
            return None
        return max(0, self.total_bytes - self.used_bytes)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_mb": (
                round(self.total_bytes / _MIB, 1) if self.total_bytes else None
            ),
            "used_mb": round(self.used_bytes / _MIB, 1) if self.used_bytes else None,
            "free_mb": round(self.free_bytes / _MIB, 1) if self.free_bytes else None,
            "source": self.source,
        }


@dataclass(frozen=True, slots=True)
class ResidentModel:
    """One model Ollama reports as loaded."""

    model_id: str
    size_bytes: int = 0
    vram_bytes: int = 0
    context_length: Optional[int] = None

    @property
    def fit_ratio(self) -> float:
        """Fraction of the model that reached VRAM. 0 when size is unknown."""
        if self.size_bytes <= 0:
            return 0.0
        return min(1.0, self.vram_bytes / self.size_bytes)

    @property
    def spills(self) -> bool:
        return self.size_bytes > 0 and self.vram_bytes < self.size_bytes

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model": self.model_id,
            "size_mb": round(self.size_bytes / _MIB, 1) if self.size_bytes else None,
            "vram_mb": round(self.vram_bytes / _MIB, 1) if self.vram_bytes else None,
            "fit_ratio": round(self.fit_ratio, 3),
            "spills": self.spills,
            "context_length": self.context_length,
        }


@dataclass(frozen=True, slots=True)
class ResidencySnapshot:
    """The machine's model state at one instant."""

    models: Mapping[str, ResidentModel] = field(default_factory=dict)
    vram: VramState = field(default_factory=VramState)
    source: str = "unknown"

    @property
    def known(self) -> bool:
        return self.source != "unknown"

    @property
    def resident_ids(self) -> Tuple[str, ...]:
        return tuple(sorted(self.models))

    def get(self, model_id: str) -> Optional[ResidentModel]:
        wanted = _normalise_tag(model_id)
        for key, value in self.models.items():
            if key == model_id or _normalise_tag(key) == wanted:
                return value
        return None

    def is_resident(self, model_id: str) -> bool:
        return self.get(model_id) is not None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "resident": [model.to_dict() for model in self.models.values()],
            "vram": self.vram.to_dict(),
            "source": self.source,
        }


def _normalise_tag(model_id: str) -> str:
    """Resolve an Ollama id the way the server does: no tag means ``:latest``.

    ``qwen3.5:2b`` and ``qwen3.5:9b`` are different files and must not be
    treated as the same resident model - mistaking one for the other would
    price a call as warm when it would actually pay a reload.
    """
    text = str(model_id or "").strip().lower()
    return text if ":" in text else f"{text}:latest"


def read_vram() -> VramState:
    """Read GPU memory from ``nvidia-smi``, or report unknown.

    Best effort by design: a machine without an NVIDIA driver, a sandboxed
    process, or a permission error must not break routing.
    """
    if os.environ.get("OPENJARVIS_DISABLE_GPU_PROBE"):
        return VramState(source="disabled")
    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.total,memory.used",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception as exc:  # noqa: BLE001 - a probe must never break a run
        logger.debug("nvidia-smi unavailable: %s", exc)
        return VramState(source="unavailable")
    if completed.returncode != 0:
        return VramState(source="unavailable")
    line = (completed.stdout or "").strip().splitlines()
    if not line:
        return VramState(source="unavailable")
    parts = [piece.strip() for piece in line[0].split(",")]
    if len(parts) < 2:
        return VramState(source="unavailable")
    try:
        total = int(float(parts[0])) * _MIB
        used = int(float(parts[1])) * _MIB
    except ValueError:
        return VramState(source="unavailable")
    return VramState(total_bytes=total, used_bytes=used, source="nvidia-smi")


class ResidencyProbe:
    """Cached view of Ollama's loaded models plus the GPU's VRAM.

    ``snapshot`` is cheap enough to call per request: the cache means at most one
    ``/api/ps`` and one ``nvidia-smi`` per ``ttl`` seconds, and a failed read is
    cached as unknown for the same window so a down server is not retried in a
    loop.
    """

    def __init__(
        self,
        base_url: str = "",
        *,
        ttl: float = DEFAULT_TTL_S,
        clock: Any = None,
    ) -> None:
        self._base = str(base_url or "").rstrip("/")
        self._ttl = max(0.0, float(ttl))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._at = 0.0
        self._cached: Optional[ResidencySnapshot] = None

    def snapshot(self, *, fresh: bool = False) -> ResidencySnapshot:
        now = self._clock()
        with self._lock:
            if (
                not fresh
                and self._cached is not None
                and (now - self._at) < self._ttl
            ):
                return self._cached
        models, source = self._read_loaded()
        snapshot = ResidencySnapshot(
            models=models, vram=read_vram(), source=source
        )
        with self._lock:
            self._cached = snapshot
            self._at = now
        return snapshot

    def _read_loaded(self) -> Tuple[Dict[str, ResidentModel], str]:
        if not self._base:
            return {}, "unknown"
        try:
            import httpx
        except Exception as exc:  # pragma: no cover - httpx is a dependency
            logger.debug("httpx unavailable for residency probe: %s", exc)
            return {}, "unknown"
        try:
            with httpx.Client(base_url=self._base, timeout=3.0) as client:
                response = client.get("/api/ps")
            if response.status_code != 200:
                return {}, "unknown"
            payload = response.json()
        except Exception as exc:  # noqa: BLE001 - probe is best effort
            logger.debug("Ollama /api/ps unavailable: %s", exc)
            return {}, "unknown"
        models: Dict[str, ResidentModel] = {}
        rows = payload.get("models") if isinstance(payload, Mapping) else None
        for row in rows or ():
            if not isinstance(row, Mapping):
                continue
            name = str(row.get("name") or row.get("model") or "")
            if not name:
                continue
            models[name] = ResidentModel(
                model_id=name,
                size_bytes=int(row.get("size") or 0),
                vram_bytes=int(row.get("size_vram") or 0),
                context_length=(
                    int(row["context_length"])
                    if isinstance(row.get("context_length"), int)
                    else None
                ),
            )
        return models, "ollama:/api/ps"


@dataclass(frozen=True, slots=True)
class InferenceCost:
    """Predicted cost of serving one step with a model, from measurement."""

    model_id: str
    load_ms: float = 0.0
    decode_ms_per_token: float = 0.0
    resident: bool = False
    fit_ratio: float = 1.0
    source: str = "unknown"

    @property
    def known(self) -> bool:
        return self.source != "unknown"

    def predict_seconds(self, output_tokens: int) -> float:
        """Wall seconds for one call, including a reload when not resident."""
        load = 0.0 if self.resident else max(0.0, self.load_ms) / 1000.0
        decode = max(0.0, self.decode_ms_per_token) * max(0, output_tokens) / 1000.0
        return round(load + decode, 4)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model": self.model_id,
            "load_ms": round(self.load_ms, 1),
            "decode_ms_per_token": round(self.decode_ms_per_token, 3),
            "resident": self.resident,
            "fit_ratio": round(self.fit_ratio, 3),
            "source": self.source,
        }


def costs_from(
    models: Iterable[str],
    *,
    health: Any = None,
    residency: Optional[ResidencySnapshot] = None,
    engine_key: str = "",
) -> Dict[str, InferenceCost]:
    """Build one :class:`InferenceCost` per model, or nothing when unmeasured.

    ``health`` is a ``ModelHealthRegistry``. A model with no observation gets no
    cost entry at all: an unmeasured model must not be scored as if it were
    instant, because that is exactly how a slow model wins a benchmark.
    """
    snapshot = residency
    out: Dict[str, InferenceCost] = {}
    for model_id in models:
        if not model_id:
            continue
        entry = None
        load_ms = 0.0
        decode_ms = 0.0
        measured = False
        if health is not None:
            entry = _health_entry(health, model_id, engine_key)
            if entry is not None:
                load_ms = float(getattr(entry, "avg_load_ms", 0.0) or 0.0)
                decode_ms = float(
                    getattr(entry, "avg_decode_ms_per_token", 0.0) or 0.0
                )
                measured = load_ms > 0.0 or decode_ms > 0.0
        resident_model = snapshot.get(model_id) if snapshot is not None else None
        resident = resident_model is not None
        # A resident model that spills is measurably slower per token than one
        # that fits, but the recorded decode rate already includes the spill, so
        # no extra factor is applied here. The fit ratio is kept for the reason
        # text so a cost-driven decision can explain itself.
        fit_ratio = resident_model.fit_ratio if resident_model is not None else 1.0
        if not measured and not resident:
            continue
        out[model_id] = InferenceCost(
            model_id=model_id,
            load_ms=load_ms,
            decode_ms_per_token=decode_ms,
            resident=resident,
            fit_ratio=fit_ratio,
            source="measured+residency" if measured else "residency",
        )
    return out


def _health_entry(health: Any, model_id: str, engine_key: str) -> Any:
    getter = getattr(health, "health", None)
    if not callable(getter):
        return None
    try:
        return getter(model_id, engine_key)
    except TypeError:
        try:
            return getter(model_id)
        except Exception:  # noqa: BLE001 - a broken health probe is "no data"
            return None
    except Exception:  # noqa: BLE001
        return None


__all__ = [
    "DEFAULT_TTL_S",
    "InferenceCost",
    "ResidencyProbe",
    "ResidencySnapshot",
    "ResidentModel",
    "VramState",
    "costs_from",
    "read_vram",
]
