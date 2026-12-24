"""Read-only observability and diagnostics layer for OpenJarvis.

Public entry points:

* :class:`DiagnosticEvent`, :class:`DiagnosticEventLog`,
  :class:`EventBusDiagnosticAdapter` - structured, redacted diagnostic events
  and a subscription-only adapter over the existing ``EventBus``.
* :class:`HealthSnapshotBuilder`, :class:`HealthSnapshot` - unified read-only
  health snapshot over existing stores and optional Supervisor/Recovery status
  providers.
* :func:`build_performance_summary` - bounded summary over existing telemetry.
* :func:`format_health_snapshot`, :func:`format_diagnostic_event` -
  user-visible plain-language diagnostics.
* :func:`redact_text`, :func:`redact_value`, :func:`json_safe` - structured
  redaction and JSON-safe conversion.
"""

from openjarvis.observability.diagnostics import (
    answer_active_task,
    answer_intervention,
    answer_is_jarvis_running,
    answer_operational_components,
    answer_recovery,
    answer_unknown_outcomes,
    answer_what_failed,
    format_diagnostic_event,
    format_health_snapshot,
    performance_lines,
)
from openjarvis.observability.events import (
    CORRELATION_FIELDS,
    DEFAULT_EVENT_MAP,
    DiagnosticEvent,
    DiagnosticEventLog,
    DiagnosticEventType,
    DiagnosticSeverity,
    EventBusDiagnosticAdapter,
)
from openjarvis.observability.performance import (
    PerformanceSummary,
    build_performance_summary,
)
from openjarvis.observability.redaction import (
    REDACTED,
    json_safe,
    redact_text,
    redact_value,
)
from openjarvis.observability.snapshot import (
    ComponentStatus,
    HealthSnapshot,
    HealthSnapshotBuilder,
    collect_health_snapshot,
)

__all__ = [
    "CORRELATION_FIELDS",
    "DEFAULT_EVENT_MAP",
    "REDACTED",
    "ComponentStatus",
    "DiagnosticEvent",
    "DiagnosticEventLog",
    "DiagnosticEventType",
    "DiagnosticSeverity",
    "EventBusDiagnosticAdapter",
    "HealthSnapshot",
    "HealthSnapshotBuilder",
    "PerformanceSummary",
    "answer_active_task",
    "answer_intervention",
    "answer_is_jarvis_running",
    "answer_operational_components",
    "answer_recovery",
    "answer_unknown_outcomes",
    "answer_what_failed",
    "build_performance_summary",
    "collect_health_snapshot",
    "format_diagnostic_event",
    "format_health_snapshot",
    "json_safe",
    "performance_lines",
    "redact_text",
    "redact_value",
]
