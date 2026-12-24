"""Bounded, read-only performance telemetry summary.

Reuses the existing telemetry SQLite database (no new schema, no writes) and
optional runtime metadata keys for phases that the base schema does not store
(execution, verification, recovery and queue wait durations).  Missing values
are reported as unavailable instead of guessed.

The read is a single bounded query (``ORDER BY timestamp DESC LIMIT ?``); there
is no polling thread, no instrumentation installed on request paths and no
expensive aggregation.  Callers choose how often to build a summary.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

from openjarvis.core.paths import get_config_dir
from openjarvis.observability.readonly import (
    READONLY_STATUS_OK,
    readonly_query,
)
from openjarvis.observability.redaction import json_safe, redact_text, redact_value

SCHEMA_VERSION = 1

#: Optional metadata keys checked in the existing ``telemetry.metadata`` JSON.
#: Explicitly allowlisted: no other metadata is copied into diagnostics.
_METADATA_DURATION_KEYS: dict[str, tuple[str, ...]] = {
    "execution_duration_ms": (
        "execution_duration_ms",
        "execution_ms",
        "execution_duration_seconds",
    ),
    "verification_duration_ms": (
        "verification_duration_ms",
        "verification_ms",
        "verification_duration_seconds",
    ),
    "recovery_duration_ms": (
        "recovery_duration_ms",
        "recovery_ms",
        "recovery_duration_seconds",
    ),
    "queue_wait_ms": (
        "queue_wait_ms",
        "queue_wait_time_ms",
        "queue_wait_seconds",
    ),
}

_SECONDS_KEYS = frozenset(
    {
        "execution_duration_seconds",
        "verification_duration_seconds",
        "recovery_duration_seconds",
        "queue_wait_seconds",
    }
)


def _stats(values: list[float]) -> Optional[dict[str, float]]:
    if not values:
        return None
    ordered = sorted(values)

    def percentile(pct: float) -> float:
        if len(ordered) == 1:
            return ordered[0]
        rank = (len(ordered) - 1) * pct
        lower = int(math.floor(rank))
        upper = int(math.ceil(rank))
        if lower == upper:
            return ordered[lower]
        fraction = rank - lower
        return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction

    return {
        "avg": round(sum(ordered) / len(ordered), 3),
        "min": round(ordered[0], 3),
        "p50": round(percentile(0.50), 3),
        "p95": round(percentile(0.95), 3),
        "max": round(ordered[-1], 3),
        "samples": len(ordered),
    }


def _positive_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0.0:
        return None
    return number


def _metadata_number(
    metadata: Mapping[str, Any], keys: tuple[str, ...]
) -> Optional[float]:
    for key in keys:
        raw = metadata.get(key)
        number = _positive_float(raw)
        if number is None:
            continue
        if key in _SECONDS_KEYS:
            return number * 1000.0
        return number
    return None


def _parse_metadata(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _model_availability_status(registry: Any) -> tuple[str, list[dict[str, Any]], str]:
    """Return (status, models, detail) from a ModelHealthRegistry-like object."""
    if registry is None:
        return "unknown", [], "no model health registry provided"
    try:
        snapshot = registry.snapshot()
    except Exception as exc:  # noqa: BLE001 - probe failure must not raise
        return "unknown", [], f"model health probe failed: {type(exc).__name__}"
    if not isinstance(snapshot, Mapping):
        return "unknown", [], "model health snapshot unavailable"
    raw_models = snapshot.get("models")
    if not isinstance(raw_models, list):
        return "unknown", [], "model health snapshot had no model list"

    models: list[dict[str, Any]] = []
    available_values: list[Optional[bool]] = []
    for entry in raw_models[:50]:
        if not isinstance(entry, Mapping):
            continue
        availability = entry.get("available")
        if availability is not None and not isinstance(availability, bool):
            availability = None
        available_values.append(availability)
        models.append(
            {
                "model_id": redact_text(
                    str(entry.get("model", entry.get("model_id", "")) or ""),
                    max_length=160,
                ),
                "engine": redact_text(
                    str(entry.get("engine", entry.get("engine_key", "")) or ""),
                    max_length=80,
                ),
                "available": availability,
                "successes": int(entry.get("successes", 0) or 0),
                "failures": int(entry.get("failures", 0) or 0),
                "last_latency_ms": round(
                    float(entry.get("last_latency_ms", 0.0) or 0.0), 3
                ),
                "avg_latency_ms": round(
                    float(entry.get("avg_latency_ms", 0.0) or 0.0), 3
                ),
            }
        )

    if not available_values:
        return "unknown", models, "no model observations recorded"
    if any(value is False for value in available_values):
        if all(value is False for value in available_values):
            return "unavailable", models, "every observed model recently failed"
        return "degraded", models, "at least one observed model recently failed"
    if all(value is True for value in available_values):
        return (
            "available",
            models,
            f"{len(available_values)} observed model(s) available",
        )
    return "unknown", models, "model availability has not been observed yet"


def _resource_pressure_from_rows(
    rows: list[Mapping[str, Any]],
    *,
    probe: Any = None,
) -> dict[str, Any]:
    if probe is not None:
        try:
            raw = probe() if callable(probe) else probe
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "unknown",
                "detail": f"resource probe failed: {type(exc).__name__}",
            }
        if isinstance(raw, Mapping):
            safe = redact_value(dict(raw), max_items=20)
            out = dict(safe) if isinstance(safe, dict) else {}
            status = str(out.get("status", "unknown") or "unknown").lower()
            if status not in {"low", "moderate", "high", "unknown"}:
                status = "unknown"
            out["status"] = status
            if not out.get("detail"):
                out["detail"] = "reported by resource probe"
            return out
        return {"status": "unknown", "detail": "resource probe returned no data"}

    util = [_positive_float(row.get("gpu_utilization_pct")) for row in rows]
    mem = [_positive_float(row.get("gpu_memory_used_gb")) for row in rows]
    temp = [_positive_float(row.get("gpu_temperature_c")) for row in rows]
    util_values = [value for value in util if value is not None]
    mem_values = [value for value in mem if value is not None]
    temp_values = [value for value in temp if value is not None]
    if not util_values and not temp_values:
        return {
            "status": "unknown",
            "gpu_utilization_pct": None,
            "gpu_memory_used_gb": None,
            "gpu_temperature_c": None,
            "detail": "no GPU/resource readings in recent telemetry",
        }
    peak_util = max(util_values) if util_values else None
    peak_temp = max(temp_values) if temp_values else None
    if (peak_util is not None and peak_util >= 90.0) or (
        peak_temp is not None and peak_temp >= 85.0
    ):
        status = "high"
    elif (peak_util is not None and peak_util >= 60.0) or (
        peak_temp is not None and peak_temp >= 70.0
    ):
        status = "moderate"
    else:
        status = "low"
    return {
        "status": status,
        "gpu_utilization_pct": round(max(util_values), 2) if util_values else None,
        "gpu_memory_used_gb": round(max(mem_values), 3) if mem_values else None,
        "gpu_temperature_c": round(max(temp_values), 2) if temp_values else None,
        "detail": "derived from recent telemetry resource columns (peak values)",
    }


@dataclass(frozen=True, slots=True)
class PerformanceSummary:
    """Bounded read-only performance snapshot."""

    timestamp: float
    source_status: str
    detail: str = ""
    samples: int = 0
    request_latency_ms: Optional[dict[str, float]] = None
    time_to_first_response_ms: Optional[dict[str, float]] = None
    execution_duration_ms: Optional[dict[str, float]] = None
    verification_duration_ms: Optional[dict[str, float]] = None
    recovery_duration_ms: Optional[dict[str, float]] = None
    queue_wait_ms: Optional[dict[str, float]] = None
    model_availability: str = "unknown"
    model_availability_detail: str = ""
    models: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    resource_pressure: Mapping[str, Any] = field(default_factory=dict)
    streaming_samples: int = 0
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "timestamp": self.timestamp,
            "source_status": self.source_status,
            "detail": self.detail,
            "samples": self.samples,
            "request_latency_ms": self.request_latency_ms,
            "time_to_first_response_ms": self.time_to_first_response_ms,
            "execution_duration_ms": self.execution_duration_ms,
            "verification_duration_ms": self.verification_duration_ms,
            "recovery_duration_ms": self.recovery_duration_ms,
            "queue_wait_ms": self.queue_wait_ms,
            "model_availability": self.model_availability,
            "model_availability_detail": self.model_availability_detail,
            "models": [dict(item) for item in self.models],
            "resource_pressure": dict(self.resource_pressure),
            "streaming_samples": self.streaming_samples,
        }
        return json_safe(out)


def build_performance_summary(
    telemetry_db: str | Path | None = None,
    *,
    sample_limit: int = 200,
    window_seconds: Optional[float] = None,
    model_health_registry: Any = None,
    resource_probe: Any = None,
    now: Optional[float] = None,
) -> PerformanceSummary:
    """Read at most *sample_limit* recent telemetry rows and summarize them."""
    timestamp = float(now) if now is not None else time.time()
    bound = max(1, min(int(sample_limit), 1000))
    db_path = (
        telemetry_db if telemetry_db is not None else get_config_dir() / "telemetry.db"
    )

    rows, status, detail = readonly_query(
        db_path,
        "SELECT * FROM telemetry ORDER BY timestamp DESC LIMIT ?",
        (bound,),
        limit=bound,
    )
    model_status, models, model_detail = _model_availability_status(
        model_health_registry
    )

    if status != READONLY_STATUS_OK:
        return PerformanceSummary(
            timestamp=timestamp,
            source_status=status,
            detail=detail,
            model_availability=model_status,
            model_availability_detail=model_detail,
            models=tuple(models),
            resource_pressure=_resource_pressure_from_rows([], probe=resource_probe),
        )

    filtered: list[Mapping[str, Any]] = []
    for row in rows:
        if window_seconds is not None:
            raw_ts = row.get("timestamp")
            if isinstance(raw_ts, (int, float)) and math.isfinite(float(raw_ts)):
                if timestamp - float(raw_ts) > float(window_seconds):
                    continue
        if int(row.get("is_warmup", 0) or 0) == 1:
            continue
        filtered.append(row)

    latencies: list[float] = []
    first_response: list[float] = []
    execution: list[float] = []
    verification: list[float] = []
    recovery: list[float] = []
    queue_wait: list[float] = []
    streaming = 0

    for row in filtered:
        latency = _positive_float(row.get("latency_seconds"))
        if latency is not None:
            latencies.append(latency * 1000.0)
        ttft = _positive_float(row.get("ttft"))
        if ttft is not None:
            first_response.append(ttft * 1000.0)
        if int(row.get("is_streaming", 0) or 0) == 1:
            streaming += 1
        metadata = _parse_metadata(row.get("metadata"))
        for bucket, keys in _METADATA_DURATION_KEYS.items():
            number = _metadata_number(metadata, keys)
            if number is None:
                continue
            if bucket == "execution_duration_ms":
                execution.append(number)
            elif bucket == "verification_duration_ms":
                verification.append(number)
            elif bucket == "recovery_duration_ms":
                recovery.append(number)
            elif bucket == "queue_wait_ms":
                queue_wait.append(number)

    return PerformanceSummary(
        timestamp=timestamp,
        source_status=READONLY_STATUS_OK,
        detail="",
        samples=len(filtered),
        request_latency_ms=_stats(latencies),
        time_to_first_response_ms=_stats(first_response),
        execution_duration_ms=_stats(execution),
        verification_duration_ms=_stats(verification),
        recovery_duration_ms=_stats(recovery),
        queue_wait_ms=_stats(queue_wait),
        model_availability=model_status,
        model_availability_detail=model_detail,
        models=tuple(models),
        resource_pressure=_resource_pressure_from_rows(filtered, probe=resource_probe),
        streaming_samples=streaming,
    )


__all__ = [
    "PerformanceSummary",
    "SCHEMA_VERSION",
    "build_performance_summary",
]
