"""Unified, strictly read-only health snapshot.

This module aggregates *existing* signals instead of creating competing
registries:

* supervisor / recovery state: optional read-only providers supplied by the
  caller.  When no provider exists the state is ``unknown`` (never "healthy");
* execution receipts: existing ``history.db`` read with ``mode=ro``;
* pending approvals: existing ``approvals.db`` read with ``mode=ro``;
* security events: existing ``audit.db`` read with ``mode=ro``;
* model availability: existing ``ModelHealthRegistry`` snapshot (tri-state);
* performance / resource pressure: existing telemetry DB via a bounded read;
* recent diagnostic errors: an optional :class:`DiagnosticEventLog`.

No database, directory, WAL file or schema is created or modified.  Any probe
failure becomes an ``unknown``/``error`` status; it never becomes a green
status.  Identifiers are copied only when present.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from openjarvis.core.execution import (
    EXECUTION_BLOCKED,
    EXECUTION_FAILED,
    EXECUTION_SUCCEEDED,
    VERIFICATION_FAILED,
    VERIFICATION_VERIFIED,
)
from openjarvis.core.paths import get_config_dir
from openjarvis.observability.performance import (
    PerformanceSummary,
    _model_availability_status,
    build_performance_summary,
)
from openjarvis.observability.readonly import (
    READONLY_STATUS_ERROR,
    READONLY_STATUS_OK,
    readonly_query,
)
from openjarvis.observability.redaction import json_safe, redact_text, redact_value

SCHEMA_VERSION = 1

COMPONENT_OPERATIONAL = "operational"
COMPONENT_DEGRADED = "degraded"
COMPONENT_FAILED = "failed"
COMPONENT_STOPPED = "stopped"
COMPONENT_UNKNOWN = "unknown"
COMPONENT_UNVERIFIED = "unverified"

_TERMINAL_EXECUTION = frozenset(
    {EXECUTION_SUCCEEDED, EXECUTION_FAILED, EXECUTION_BLOCKED}
)


def _normalize_status(value: Any) -> str:
    if isinstance(value, bool):
        return COMPONENT_OPERATIONAL if value else COMPONENT_FAILED
    if value is None:
        return COMPONENT_UNKNOWN
    text = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if not text:
        return COMPONENT_UNKNOWN
    if "unverified" in text:
        return COMPONENT_UNVERIFIED
    if any(
        marker in text
        for marker in ("fail", "error", "crash", "unhealthy", "unavailable", "down")
    ):
        return COMPONENT_FAILED
    if any(
        marker in text
        for marker in ("degrad", "warn", "recover", "restart", "partial", "starting")
    ):
        return COMPONENT_DEGRADED
    if any(
        marker in text
        for marker in ("stop", "offline", "not_running", "shutdown", "disabled")
    ):
        return COMPONENT_STOPPED
    if text in {
        "operational",
        "healthy",
        "ok",
        "running",
        "active",
        "ready",
        "up",
        "idle",
        "available",
        "connected",
        "yes",
    }:
        return COMPONENT_OPERATIONAL
    if any(
        marker in text
        for marker in ("operational", "healthy", "running", "active", "ready")
    ):
        return COMPONENT_OPERATIONAL
    if text in {"unknown", "none", "n/a", "unavailable?"}:
        return COMPONENT_UNKNOWN
    return COMPONENT_UNKNOWN


@dataclass(frozen=True, slots=True)
class ComponentStatus:
    """Health of one component, with redacted details."""

    component_id: str
    status: str = COMPONENT_UNKNOWN
    detail: str = ""
    source: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "component_id",
            redact_text(self.component_id, max_length=120) or "unnamed_component",
        )
        object.__setattr__(self, "status", _normalize_status(self.status))
        object.__setattr__(self, "detail", redact_text(self.detail, max_length=300))
        object.__setattr__(self, "source", redact_text(self.source, max_length=120))
        safe_details = redact_value(dict(self.details or {}), max_items=30)
        if not isinstance(safe_details, dict):
            safe_details = {"value": safe_details}
        object.__setattr__(self, "details", safe_details)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "component_id": self.component_id,
            "status": self.status,
            "detail": self.detail,
            "source": self.source,
        }
        if self.details:
            out["details"] = redact_value(dict(self.details))
        return out


@dataclass(frozen=True, slots=True)
class HealthSnapshot:
    """Unified read-only health snapshot."""

    timestamp: float
    overall_status: str
    jarvis_running: str
    supervisor: ComponentStatus
    recovery: ComponentStatus
    components: tuple[ComponentStatus, ...] = field(default_factory=tuple)
    active_components: tuple[str, ...] = field(default_factory=tuple)
    failed_components: tuple[str, ...] = field(default_factory=tuple)
    degraded_components: tuple[str, ...] = field(default_factory=tuple)
    active_tasks: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    pending_approvals: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    unknown_outcomes: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    orphan_operations: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    recent_errors: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    model_availability: Mapping[str, Any] = field(default_factory=dict)
    resource_availability: Mapping[str, Any] = field(default_factory=dict)
    sources: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    performance: Mapping[str, Any] = field(default_factory=dict)
    intervention_needed: bool = False
    intervention_reasons: tuple[str, ...] = field(default_factory=tuple)
    readonly: bool = True
    schema_version: int = SCHEMA_VERSION

    @property
    def pending_approval_count(self) -> int:
        return len(self.pending_approvals)

    @property
    def unknown_outcome_count(self) -> int:
        return len(self.unknown_outcomes)

    @property
    def orphan_operation_count(self) -> int:
        return len(self.orphan_operations)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "readonly": True,
            "timestamp": self.timestamp,
            "overall_status": self.overall_status,
            "jarvis_running": self.jarvis_running,
            "supervisor": self.supervisor.to_dict(),
            "recovery": self.recovery.to_dict(),
            "components": [component.to_dict() for component in self.components],
            "active_components": list(self.active_components),
            "failed_components": list(self.failed_components),
            "degraded_components": list(self.degraded_components),
            "active_tasks": [dict(item) for item in self.active_tasks],
            "pending_approvals": [dict(item) for item in self.pending_approvals],
            "pending_approval_count": self.pending_approval_count,
            "unknown_outcomes": [dict(item) for item in self.unknown_outcomes],
            "unknown_outcome_count": self.unknown_outcome_count,
            "orphan_operations": [dict(item) for item in self.orphan_operations],
            "orphan_operation_count": self.orphan_operation_count,
            "recent_errors": [dict(item) for item in self.recent_errors],
            "model_availability": dict(self.model_availability),
            "resource_availability": dict(self.resource_availability),
            "sources": [dict(item) for item in self.sources],
            "performance": dict(self.performance),
            "intervention_needed": self.intervention_needed,
            "intervention_reasons": list(self.intervention_reasons),
        }
        return json_safe(out)


def _call_provider(provider: Any) -> tuple[Any, Optional[str]]:
    if provider is None:
        return None, None
    if callable(provider):
        try:
            return provider(), None
        except Exception as exc:  # noqa: BLE001 - probes must never break snapshot
            return (
                None,
                f"{type(exc).__name__}: {redact_text(str(exc), max_length=160)}",
            )
    return provider, None


def _component_from_value(
    component_id: str,
    value: Any,
    *,
    source: str,
    default_detail: str = "",
) -> ComponentStatus:
    if isinstance(value, ComponentStatus):
        return value
    if value is None:
        return ComponentStatus(
            component_id=component_id,
            status=COMPONENT_UNKNOWN,
            detail=default_detail or "no status provider",
            source=source,
        )

    mapping: Optional[Mapping[str, Any]] = None
    if isinstance(value, Mapping):
        mapping = value
    else:
        to_dict = getattr(value, "to_dict", None)
        if callable(to_dict):
            try:
                candidate = to_dict()
                if isinstance(candidate, Mapping):
                    mapping = candidate
            except Exception:  # noqa: BLE001
                mapping = None

    if mapping is not None:
        raw_status: Any = None
        for key in (
            "status",
            "state",
            "health",
            "availability",
            "running",
            "is_running",
            "ok",
        ):
            if key in mapping and mapping.get(key) is not None:
                raw_status = mapping.get(key)
                break
        if raw_status is None and mapping.get("error"):
            raw_status = "failed"
        raw_detail = ""
        for key in ("detail", "message", "error", "reason"):
            candidate = mapping.get(key)
            if isinstance(candidate, str) and candidate.strip():
                raw_detail = candidate.strip()
                break
        nested_details = mapping.get("details")
        details: dict[str, Any] = {}
        if isinstance(nested_details, Mapping):
            details.update(dict(nested_details))
        excluded = {
            "component_id",
            "id",
            "name",
            "component",
            "status",
            "state",
            "health",
            "availability",
            "running",
            "is_running",
            "ok",
            "detail",
            "message",
            "error",
            "reason",
            "details",
            "source",
        }
        for key, item in mapping.items():
            if key not in excluded:
                details.setdefault(str(key), item)
        return ComponentStatus(
            component_id=component_id,
            status=_normalize_status(raw_status),
            detail=raw_detail or default_detail,
            source=str(mapping.get("source", source) or source),
            details=details,
        )

    # Plain objects: read common status attributes explicitly.
    raw_status = None
    for attr in (
        "status",
        "state",
        "health",
        "availability",
        "running",
        "is_running",
        "ok",
    ):
        try:
            candidate = getattr(value, attr, None)
        except Exception:  # noqa: BLE001
            candidate = None
        if candidate is not None:
            raw_status = candidate
            break
    if raw_status is None and isinstance(value, (str, bool)):
        raw_status = value
    raw_detail = ""
    for attr in ("detail", "message", "error", "reason"):
        try:
            candidate = getattr(value, attr, None)
        except Exception:  # noqa: BLE001
            candidate = None
        if isinstance(candidate, str) and candidate.strip():
            raw_detail = candidate.strip()
            break
    details = {}
    try:
        nested = getattr(value, "details", None)
        if isinstance(nested, Mapping):
            details.update(dict(nested))
    except Exception:  # noqa: BLE001
        pass
    for attr in (
        "attempted",
        "attempts",
        "attempt_count",
        "succeeded",
        "successes",
        "success_count",
        "last_attempt_at",
        "last_outcome",
    ):
        try:
            candidate = getattr(value, attr, None)
        except Exception:  # noqa: BLE001
            candidate = None
        if candidate is not None:
            details.setdefault(attr, candidate)
    return ComponentStatus(
        component_id=component_id,
        status=_normalize_status(raw_status),
        detail=raw_detail or default_detail,
        source=source,
        details=details,
    )


def _safe_items(raw: Any, *, limit: int = 50) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, Mapping):
        nested = raw.get("items")
        if isinstance(nested, (list, tuple)):
            items: list[Any] = list(nested)
        else:
            items = [raw]
    elif isinstance(raw, (list, tuple, set, frozenset)):
        items = list(raw)
    elif isinstance(raw, str):
        return [{"value": redact_text(raw)}]
    else:
        to_dict = getattr(raw, "to_dict", None)
        if callable(to_dict):
            try:
                candidate = to_dict()
                items = [candidate] if isinstance(candidate, Mapping) else []
            except Exception:  # noqa: BLE001
                items = []
        else:
            items = [raw]

    out: list[dict[str, Any]] = []
    for item in items[: max(1, limit)]:
        to_dict = getattr(item, "to_dict", None)
        if callable(to_dict) and not isinstance(item, Mapping):
            try:
                candidate = to_dict()
            except Exception:  # noqa: BLE001
                continue
            if isinstance(candidate, Mapping):
                safe = redact_value(dict(candidate), max_items=40)
                out.append(safe if isinstance(safe, dict) else {"value": safe})
            continue
        if isinstance(item, Mapping):
            safe = redact_value(dict(item), max_items=40)
            out.append(safe if isinstance(safe, dict) else {"value": safe})
            continue
        safe_scalar = redact_value(item)
        out.append({"value": safe_scalar})
    return out


def _dedupe(items: list[dict[str, Any]], keys: Sequence[str]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        ident = None
        for key in keys:
            value = item.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                ident = str(value)
                break
        if ident is not None:
            if ident in seen:
                continue
            seen.add(ident)
        out.append(item)
    return out


def _sort_recent(items: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    def sort_key(item: Mapping[str, Any]) -> float:
        raw = item.get("timestamp")
        if isinstance(raw, (int, float)) and math.isfinite(float(raw)):
            return float(raw)
        return 0.0

    ordered = sorted(items, key=sort_key, reverse=True)
    return ordered[: max(0, limit)]


class HealthSnapshotBuilder:
    """Build :class:`HealthSnapshot` values from optional probes and existing DBs."""

    def __init__(
        self,
        *,
        config_dir: str | Path | None = None,
        telemetry_db: str | Path | None = None,
        history_db: str | Path | None = None,
        approvals_db: str | Path | None = None,
        audit_db: str | Path | None = None,
        supervisor_status: Any = None,
        recovery_status: Any = None,
        components: Any = None,
        active_tasks: Any = None,
        unknown_outcomes: Any = None,
        orphan_operations: Any = None,
        recent_errors: Any = None,
        resource_probe: Any = None,
        model_health_registry: Any = None,
        event_log: Any = None,
        use_runtime_status: bool = False,
        runtime_status_root: str | Path | None = None,
        orphan_age_seconds: float = 300.0,
        history_limit: int = 50,
        approval_limit: int = 50,
        audit_limit: int = 20,
        telemetry_sample_limit: int = 200,
        include_performance: bool = True,
    ) -> None:
        root = Path(config_dir) if config_dir is not None else get_config_dir()
        self._telemetry_db = (
            Path(telemetry_db) if telemetry_db is not None else root / "telemetry.db"
        )
        self._history_db = (
            Path(history_db) if history_db is not None else root / "history.db"
        )
        self._approvals_db = (
            Path(approvals_db) if approvals_db is not None else root / "approvals.db"
        )
        self._audit_db = Path(audit_db) if audit_db is not None else root / "audit.db"
        self._supervisor_status = supervisor_status
        self._recovery_status = recovery_status
        self._components = components
        self._active_tasks = active_tasks
        self._unknown_outcomes = unknown_outcomes
        self._orphan_operations = orphan_operations
        self._recent_errors = recent_errors
        self._resource_probe = resource_probe
        self._model_health_registry = model_health_registry
        self._event_log = event_log
        self._use_runtime_status = bool(use_runtime_status)
        self._runtime_status_root = runtime_status_root
        self._orphan_age_seconds = max(1.0, float(orphan_age_seconds))
        self._history_limit = max(1, min(int(history_limit), 500))
        self._approval_limit = max(1, min(int(approval_limit), 200))
        self._audit_limit = max(1, min(int(audit_limit), 100))
        self._telemetry_sample_limit = max(1, min(int(telemetry_sample_limit), 1000))
        self._include_performance = bool(include_performance)

    # -- individual probes -------------------------------------------------

    def _component_probe(
        self,
        component_id: str,
        provider: Any,
        *,
        default_detail: str,
        sources: list[dict[str, Any]],
    ) -> ComponentStatus:
        raw, error = _call_provider(provider)
        if provider is None:
            sources.append(
                {
                    "name": f"{component_id}_probe",
                    "status": "not_configured",
                    "detail": default_detail,
                }
            )
            return ComponentStatus(
                component_id=component_id,
                status=COMPONENT_UNKNOWN,
                detail=default_detail,
                source="unavailable",
            )
        if error is not None:
            sources.append(
                {
                    "name": f"{component_id}_probe",
                    "status": "error",
                    "detail": error,
                }
            )
            return ComponentStatus(
                component_id=component_id,
                status=COMPONENT_UNKNOWN,
                detail=f"status probe failed: {error}",
                source="probe_error",
            )
        sources.append({"name": f"{component_id}_probe", "status": "ok", "detail": ""})
        return _component_from_value(
            component_id,
            raw,
            source=f"{component_id}_probe",
            default_detail=default_detail,
        )

    def _extra_components(self, sources: list[dict[str, Any]]) -> list[ComponentStatus]:
        raw, error = _call_provider(self._components)
        if error is not None:
            sources.append(
                {
                    "name": "components_probe",
                    "status": "error",
                    "detail": error,
                }
            )
            return []
        if raw is None:
            return []
        if isinstance(raw, ComponentStatus):
            items: list[Any] = [raw]
        elif isinstance(raw, Mapping):
            nested = raw.get("components")
            items = list(nested) if isinstance(nested, (list, tuple)) else [raw]
        elif isinstance(raw, (list, tuple)):
            items = list(raw)
        else:
            items = [raw]
        out: list[ComponentStatus] = []
        for index, item in enumerate(items[:50]):
            if isinstance(item, ComponentStatus):
                out.append(item)
                continue
            if isinstance(item, Mapping):
                ident = (
                    item.get("component_id")
                    or item.get("id")
                    or item.get("name")
                    or f"unnamed_component_{index + 1}"
                )
            else:
                ident = (
                    getattr(item, "component_id", None)
                    or getattr(item, "id", None)
                    or getattr(item, "name", None)
                    or f"unnamed_component_{index + 1}"
                )
            out.append(
                _component_from_value(
                    str(ident),
                    item,
                    source="components_probe",
                )
            )
        sources.append(
            {
                "name": "components_probe",
                "status": "ok",
                "detail": f"{len(out)} component(s) reported",
            }
        )
        return out

    def _probe_items(
        self,
        name: str,
        provider: Any,
        sources: list[dict[str, Any]],
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        raw, error = _call_provider(provider)
        if provider is None:
            return []
        if error is not None:
            sources.append({"name": name, "status": "error", "detail": error})
            return []
        items = _safe_items(raw, limit=limit)
        sources.append(
            {
                "name": name,
                "status": "ok",
                "detail": f"{len(items)} item(s) reported",
            }
        )
        return items

    def _history_data(
        self,
        now: float,
    ) -> tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        dict[str, Any],
    ]:
        rows, status, detail = readonly_query(
            self._history_db,
            """
            SELECT operation_id, parent_task_id, project, operation_type,
                   responsible, execution_status, verification_status,
                   verification_receipt_id, error, failure_category, timestamp
            FROM operation_receipts
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            (self._history_limit,),
            limit=self._history_limit,
        )
        source = {"name": "history", "status": status, "detail": detail}
        if status != READONLY_STATUS_OK:
            return [], [], [], [], source

        active_by_task: dict[str, dict[str, Any]] = {}
        unknown: list[dict[str, Any]] = []
        orphans: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        for row in rows:
            operation_id = str(row.get("operation_id", "") or "").strip()
            task_id = str(row.get("parent_task_id", "") or "").strip()
            operation_type = redact_text(
                str(row.get("operation_type", "") or ""), max_length=120
            )
            execution_status = str(row.get("execution_status", "") or "").strip()
            verification_status = str(row.get("verification_status", "") or "").strip()
            raw_ts = row.get("timestamp")
            timestamp = float(raw_ts) if isinstance(raw_ts, (int, float)) else 0.0

            base: dict[str, Any] = {
                "operation_id": operation_id,
                "task_id": task_id,
                "operation_type": operation_type,
                "execution_status": execution_status,
                "verification_status": verification_status,
                "timestamp": timestamp,
                "source": "history",
            }
            if not operation_id:
                base.pop("operation_id")
            if not task_id:
                base.pop("task_id")

            if execution_status not in _TERMINAL_EXECUTION:
                age = max(0.0, now - timestamp) if timestamp > 0 else 0.0
                if age > self._orphan_age_seconds:
                    orphan = dict(base)
                    orphan["age_seconds"] = round(age, 1)
                    orphans.append(orphan)
                else:
                    key = task_id or operation_id or f"row-{len(active_by_task)}"
                    if key not in active_by_task:
                        active_by_task[key] = dict(base)
                continue

            if execution_status == EXECUTION_SUCCEEDED and verification_status not in {
                VERIFICATION_VERIFIED,
                VERIFICATION_FAILED,
            }:
                unknown.append(dict(base))
                continue

            if (
                execution_status == EXECUTION_FAILED
                or verification_status == VERIFICATION_FAILED
            ):
                error_entry = dict(base)
                failure_category = str(row.get("failure_category", "") or "").strip()
                if failure_category:
                    error_entry["failure_category"] = redact_text(
                        failure_category, max_length=120
                    )
                raw_error = row.get("error")
                if isinstance(raw_error, str) and raw_error.strip():
                    error_entry["error"] = redact_text(raw_error, max_length=200)
                verification_receipt_id = str(
                    row.get("verification_receipt_id", "") or ""
                ).strip()
                if verification_receipt_id:
                    error_entry["verification_receipt_id"] = verification_receipt_id
                errors.append(error_entry)

        return (
            list(active_by_task.values()),
            unknown,
            orphans,
            errors,
            source,
        )

    def _approvals_data(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        now_iso = datetime.now(timezone.utc).isoformat()
        rows, status, detail = readonly_query(
            self._approvals_db,
            """
            SELECT id, action_type, tier, status, created_at, expires_at
            FROM pending_actions
            WHERE status = ? AND expires_at > ?
            ORDER BY created_at
            LIMIT ?
            """,
            ("pending", now_iso, self._approval_limit),
            limit=self._approval_limit,
        )
        source = {"name": "approvals", "status": status, "detail": detail}
        if status != READONLY_STATUS_OK:
            return [], source
        items: list[dict[str, Any]] = []
        for row in rows[: self._approval_limit]:
            item: dict[str, Any] = {}
            for key in (
                "id",
                "action_type",
                "tier",
                "status",
                "created_at",
                "expires_at",
            ):
                value = row.get(key)
                if value is not None and str(value) != "":
                    item[key] = redact_text(str(value), max_length=160)
            items.append(item)
        return items, source

    def _audit_data(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        rows, status, detail = readonly_query(
            self._audit_db,
            """
            SELECT timestamp, event_type, action_taken
            FROM security_events
            ORDER BY timestamp DESC, id DESC
            LIMIT ?
            """,
            (self._audit_limit,),
            limit=self._audit_limit,
        )
        source = {"name": "audit", "status": status, "detail": detail}
        if status != READONLY_STATUS_OK:
            return [], source
        errors: list[dict[str, Any]] = []
        markers = ("block", "alert", "threat", "violation", "denied", "fail")
        for row in rows:
            event_type = str(row.get("event_type", "") or "")
            action = str(row.get("action_taken", "") or "")
            text = f"{event_type} {action}".lower()
            if not any(marker in text for marker in markers):
                continue
            raw_ts = row.get("timestamp")
            entry: dict[str, Any] = {
                "source": "audit",
                "event_type": redact_text(event_type, max_length=120),
                "action_taken": redact_text(action, max_length=160),
                "timestamp": float(raw_ts) if isinstance(raw_ts, (int, float)) else 0.0,
            }
            errors.append(entry)
        return errors, source

    def _resolve_model_registry(self) -> tuple[Any, Optional[str]]:
        if self._model_health_registry is not None:
            return self._model_health_registry, None
        try:
            from openjarvis.intelligence.model_health import get_default_registry

            return get_default_registry(), None
        except Exception as exc:  # noqa: BLE001
            return None, f"{type(exc).__name__}"

    def _model_data(
        self, registry: Any, registry_error: Optional[str] = None
    ) -> tuple[dict[str, Any], ComponentStatus, dict[str, Any]]:
        if registry is None and registry_error is not None:
            detail = f"model health unavailable: {registry_error}"
            return (
                {"status": "unknown", "detail": detail, "models": [], "count": 0},
                ComponentStatus(
                    component_id="model_runtime",
                    status=COMPONENT_UNKNOWN,
                    detail=detail,
                    source="model_health",
                ),
                {"name": "model_health", "status": "error", "detail": detail},
            )
        status, models, detail = _model_availability_status(registry)
        safe_models = []
        for item in models:
            entry = dict(item)
            last_error = entry.pop("last_error", None)
            if last_error:
                entry["last_error"] = redact_text(str(last_error), max_length=160)
            safe_models.append(entry)
        model_availability = {
            "status": status,
            "detail": detail,
            "models": safe_models,
            "count": len(safe_models),
        }
        mapped = {
            "available": COMPONENT_OPERATIONAL,
            "degraded": COMPONENT_DEGRADED,
            "unavailable": COMPONENT_FAILED,
            "unknown": COMPONENT_UNVERIFIED,
        }.get(status, COMPONENT_UNKNOWN)
        component = ComponentStatus(
            component_id="model_runtime",
            status=mapped,
            detail=detail,
            source="model_health",
        )
        return (
            model_availability,
            component,
            {"name": "model_health", "status": "ok", "detail": ""},
        )

    # -- snapshot ----------------------------------------------------------

    def snapshot(self, *, now: Optional[float] = None) -> HealthSnapshot:
        timestamp = float(now) if now is not None else time.time()
        sources: list[dict[str, Any]] = []

        supervisor_provider = self._supervisor_status
        recovery_provider = self._recovery_status
        if self._use_runtime_status:
            from openjarvis.observability.runtime_status import (
                runtime_status_provider,
            )

            if supervisor_provider is None:
                supervisor_provider = lambda: runtime_status_provider(  # noqa: E731
                    "supervisor",
                    root=self._runtime_status_root,
                    now=timestamp,
                )
            if recovery_provider is None:
                recovery_provider = lambda: runtime_status_provider(  # noqa: E731
                    "recovery",
                    root=self._runtime_status_root,
                    now=timestamp,
                )

        supervisor = self._component_probe(
            "supervisor",
            supervisor_provider,
            default_detail="no supervisor status provider (status not verified)",
            sources=sources,
        )
        recovery = self._component_probe(
            "recovery",
            recovery_provider,
            default_detail="no recovery status provider (status not verified)",
            sources=sources,
        )
        extra_components = self._extra_components(sources)

        registry, registry_error = self._resolve_model_registry()
        model_availability, model_component, model_source = self._model_data(
            registry, registry_error
        )
        if self._use_runtime_status:
            from openjarvis.observability.runtime_status import (
                COMPONENT_MODEL_RUNTIME,
                read_component_status,
            )

            runtime_model = read_component_status(
                COMPONENT_MODEL_RUNTIME,
                root=self._runtime_status_root,
                now=timestamp,
            )
            if runtime_model.available:
                availability_status = {
                    COMPONENT_OPERATIONAL: "available",
                    COMPONENT_DEGRADED: "degraded",
                    COMPONENT_FAILED: "unavailable",
                    COMPONENT_STOPPED: "unavailable",
                    COMPONENT_UNVERIFIED: "unknown",
                    COMPONENT_UNKNOWN: "unknown",
                }.get(runtime_model.status, "unknown")
                models = list(runtime_model.details.get("models", []))
                model_availability = {
                    "status": availability_status,
                    "detail": runtime_model.detail,
                    "models": models,
                    "count": len(models),
                }
                model_component = ComponentStatus(
                    component_id="model_runtime",
                    status=runtime_model.status,
                    detail=runtime_model.detail,
                    source="runtime_status",
                    details=dict(runtime_model.details),
                )
                model_source = {
                    "name": "runtime_status_model_runtime",
                    "status": "ok",
                    "detail": runtime_model.detail,
                }
        sources.append(model_source)

        # Performance / resource pressure is read once, bounded, read-only.
        if self._include_performance:
            performance: PerformanceSummary = build_performance_summary(
                self._telemetry_db,
                sample_limit=self._telemetry_sample_limit,
                model_health_registry=registry,
                resource_probe=self._resource_probe,
                now=timestamp,
            )
            performance_dict = performance.to_dict()
            resource_availability = dict(performance.resource_pressure)
            sources.append(
                {
                    "name": "telemetry",
                    "status": performance.source_status,
                    "detail": performance.detail,
                }
            )
        else:
            performance_dict = {}
            resource_availability = {
                "status": "unknown",
                "detail": "performance collection disabled",
            }
            sources.append(
                {
                    "name": "telemetry",
                    "status": "not_configured",
                    "detail": "performance collection disabled",
                }
            )

        (
            history_tasks,
            history_unknown,
            history_orphans,
            history_errors,
            history_source,
        ) = self._history_data(timestamp)
        sources.append(history_source)

        approvals, approvals_source = self._approvals_data()
        sources.append(approvals_source)

        audit_errors, audit_source = self._audit_data()
        sources.append(audit_source)

        active_tasks = _dedupe(
            history_tasks
            + self._probe_items(
                "active_tasks_probe", self._active_tasks, sources, limit=20
            ),
            ("task_id", "operation_id", "id"),
        )[:20]
        unknown_outcomes = _dedupe(
            history_unknown
            + self._probe_items(
                "unknown_outcomes_probe", self._unknown_outcomes, sources, limit=50
            ),
            ("operation_id", "action_id", "id"),
        )[:50]
        orphan_operations = _dedupe(
            history_orphans
            + self._probe_items(
                "orphan_operations_probe", self._orphan_operations, sources, limit=50
            ),
            ("operation_id", "action_id", "id"),
        )[:50]

        recent_errors: list[dict[str, Any]] = []
        recent_errors.extend(history_errors)
        recent_errors.extend(audit_errors)
        recent_errors.extend(
            self._probe_items(
                "recent_errors_probe", self._recent_errors, sources, limit=20
            )
        )
        if self._event_log is not None:
            try:
                for event in self._event_log.errors(limit=10):
                    entry = event.to_dict()
                    entry.setdefault("source", "diagnostic_log")
                    recent_errors.append(entry)
            except Exception as exc:  # noqa: BLE001
                sources.append(
                    {
                        "name": "diagnostic_log",
                        "status": "error",
                        "detail": type(exc).__name__,
                    }
                )
        recent_errors = _sort_recent(recent_errors, 20)

        components: list[ComponentStatus] = [supervisor, recovery, model_component]
        known_ids = {component.component_id for component in components}
        for component in extra_components:
            if component.component_id in known_ids:
                continue
            components.append(component)
            known_ids.add(component.component_id)

        active_components = tuple(
            c.component_id for c in components if c.status == COMPONENT_OPERATIONAL
        )
        failed_components = tuple(
            c.component_id for c in components if c.status == COMPONENT_FAILED
        )
        degraded_components = tuple(
            c.component_id
            for c in components
            if c.status in {COMPONENT_DEGRADED, COMPONENT_STOPPED}
        )

        if supervisor.status in {COMPONENT_FAILED, COMPONENT_STOPPED}:
            overall = "failed"
        elif any(c.status == COMPONENT_FAILED for c in components):
            overall = "degraded"
        elif any(
            c.status in {COMPONENT_DEGRADED, COMPONENT_STOPPED} for c in components
        ):
            overall = "degraded"
        elif any(source.get("status") == READONLY_STATUS_ERROR for source in sources):
            overall = "degraded"
        elif (
            supervisor.status == COMPONENT_OPERATIONAL
            and recovery.status == COMPONENT_OPERATIONAL
            and not any(
                c.status in {COMPONENT_UNKNOWN, COMPONENT_UNVERIFIED}
                for c in components
            )
        ):
            overall = "healthy"
        elif any(
            c.status in {COMPONENT_UNKNOWN, COMPONENT_UNVERIFIED} for c in components
        ):
            overall = "unverified"
        else:
            overall = "unknown"

        if supervisor.status in {COMPONENT_OPERATIONAL, COMPONENT_DEGRADED}:
            jarvis_running = "yes"
        elif supervisor.status in {COMPONENT_FAILED, COMPONENT_STOPPED}:
            jarvis_running = "no"
        else:
            jarvis_running = "unknown"

        reasons: list[str] = []
        if approvals:
            reasons.append(f"{len(approvals)} pending approval(s) need a decision")
        if unknown_outcomes:
            reasons.append(
                f"{len(unknown_outcomes)} action outcome(s) are unknown/unverified"
            )
        if orphan_operations:
            reasons.append(f"{len(orphan_operations)} orphan operation(s) detected")
        if supervisor.status in {COMPONENT_FAILED, COMPONENT_STOPPED}:
            reasons.append(f"supervisor is {supervisor.status}")
        if recovery.status == COMPONENT_FAILED:
            reasons.append("recovery engine is failed")
        for component in components:
            if component.status == COMPONENT_FAILED and component.component_id not in {
                "supervisor",
                "recovery",
            }:
                reasons.append(f"component '{component.component_id}' is failed")

        return HealthSnapshot(
            timestamp=timestamp,
            overall_status=overall,
            jarvis_running=jarvis_running,
            supervisor=supervisor,
            recovery=recovery,
            components=tuple(components),
            active_components=active_components,
            failed_components=failed_components,
            degraded_components=degraded_components,
            active_tasks=tuple(active_tasks),
            pending_approvals=tuple(approvals),
            unknown_outcomes=tuple(unknown_outcomes),
            orphan_operations=tuple(orphan_operations),
            recent_errors=tuple(recent_errors),
            model_availability=model_availability,
            resource_availability=resource_availability,
            sources=tuple(sources),
            performance=performance_dict,
            intervention_needed=bool(reasons),
            intervention_reasons=tuple(reasons),
            readonly=True,
        )


def collect_health_snapshot(**kwargs: Any) -> HealthSnapshot:
    """Convenience wrapper around :class:`HealthSnapshotBuilder`."""
    now = kwargs.pop("now", None)
    return HealthSnapshotBuilder(**kwargs).snapshot(now=now)


__all__ = [
    "COMPONENT_DEGRADED",
    "COMPONENT_FAILED",
    "COMPONENT_OPERATIONAL",
    "COMPONENT_STOPPED",
    "COMPONENT_UNKNOWN",
    "COMPONENT_UNVERIFIED",
    "ComponentStatus",
    "HealthSnapshot",
    "HealthSnapshotBuilder",
    "SCHEMA_VERSION",
    "collect_health_snapshot",
]
