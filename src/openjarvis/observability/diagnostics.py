"""Plain-language, user-visible diagnostics.

Every renderer is pure: it formats an already-built snapshot/event and never
queries, executes, or writes.  Unknown/unverified states are shown as
``UNVERIFIED`` or ``UNKNOWN``; they are never presented as healthy/running.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from openjarvis.observability.events import DiagnosticEvent
from openjarvis.observability.snapshot import (
    COMPONENT_OPERATIONAL,
    COMPONENT_UNKNOWN,
    COMPONENT_UNVERIFIED,
    HealthSnapshot,
)


def _utc(timestamp: float) -> str:
    try:
        return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    except (OverflowError, OSError, ValueError):
        return "unknown-time"


def _identifier(item: Mapping[str, Any], *keys: str) -> Optional[str]:
    for key in keys:
        value = item.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip()
    return None


def answer_is_jarvis_running(snapshot: HealthSnapshot) -> str:
    if snapshot.jarvis_running == "yes":
        if snapshot.supervisor.status == COMPONENT_OPERATIONAL:
            return (
                "YES - supervisor reports operational; other components are "
                "listed separately below."
            )
        return (
            f"YES - supervisor reports {snapshot.supervisor.status}; "
            "check degraded/failed components below."
        )
    if snapshot.jarvis_running == "no":
        return f"NO - supervisor reports {snapshot.supervisor.status}."
    return (
        "UNVERIFIED - Supervisor Core status is unknown/unverified "
        f"({snapshot.supervisor.status}); Jarvis cannot be confirmed running."
    )


def answer_operational_components(snapshot: HealthSnapshot) -> list[str]:
    lines: list[str] = []
    for component in snapshot.components:
        label = component.status.upper()
        if component.status in {COMPONENT_UNKNOWN, COMPONENT_UNVERIFIED}:
            label = f"{component.status.upper()} (not verified)"
        suffix = f" - {component.detail}" if component.detail else ""
        lines.append(f"{component.component_id}: {label}{suffix}")
    if not snapshot.active_components:
        lines.append(
            "No component is confirmed operational; unlisted components were "
            "not checked and are not assumed healthy."
        )
    else:
        lines.append("Operational: " + ", ".join(snapshot.active_components) + ".")
    return lines


def answer_active_task(snapshot: HealthSnapshot) -> list[str]:
    if not snapshot.active_tasks:
        return ["No active task reported by the available sources."]
    lines: list[str] = []
    for task in snapshot.active_tasks:
        task_id = _identifier(task, "task_id", "id")
        operation_id = _identifier(task, "operation_id")
        if task_id:
            label = f"task {task_id}"
        elif operation_id:
            label = f"unidentified task (operation {operation_id})"
        else:
            label = "unidentified task"
        state = (
            task.get("state")
            or task.get("execution_status")
            or task.get("status")
            or "state not reported"
        )
        kind = task.get("operation_type") or task.get("kind") or task.get("name")
        extra = f" ({kind})" if kind else ""
        lines.append(f"{label}: {state}{extra}")
    return lines


def answer_what_failed(snapshot: HealthSnapshot) -> list[str]:
    lines: list[str] = []
    if snapshot.failed_components:
        lines.append(
            "Failed components: " + ", ".join(snapshot.failed_components) + "."
        )
    if snapshot.degraded_components:
        lines.append(
            "Degraded/stopped components: "
            + ", ".join(snapshot.degraded_components)
            + "."
        )
    for error in snapshot.recent_errors:
        source = error.get("source") or "unknown-source"
        timestamp = error.get("timestamp")
        when = (
            _utc(float(timestamp))
            if isinstance(timestamp, (int, float))
            else "time not reported"
        )
        op_id = _identifier(error, "operation_id", "action_id")
        if op_id:
            subject = f"operation {op_id}"
        else:
            event_type = error.get("event_type")
            subject = f"event {event_type}" if event_type else "unidentified error"
        status_bits = [
            str(error.get(key))
            for key in ("execution_status", "verification_status", "failure_category")
            if error.get(key)
        ]
        detail = error.get("error") or error.get("message") or error.get("action_taken")
        parts = [f"{subject} [{source}] at {when}"]
        if status_bits:
            parts.append("status=" + "/".join(status_bits))
        if detail:
            parts.append(str(detail))
        lines.append("; ".join(parts))
    if not lines:
        return ["No failures reported by the available sources."]
    lines.append(
        "Note: failures not reported by a source above are unverified, not cleared."
    )
    return lines


def answer_recovery(snapshot: HealthSnapshot) -> str:
    recovery = snapshot.recovery
    details = recovery.details if isinstance(recovery.details, Mapping) else {}
    attempted = details.get(
        "attempted", details.get("attempts", details.get("attempt_count"))
    )
    succeeded = details.get(
        "succeeded", details.get("successes", details.get("success_count"))
    )
    if attempted is None and succeeded is None:
        if recovery.status in {COMPONENT_UNKNOWN, COMPONENT_UNVERIFIED}:
            return (
                f"UNVERIFIED - recovery status is {recovery.status.upper()}; "
                "attempts and successes are not reported."
            )
        return (
            f"Status {recovery.status.upper()}; recovery attempts/successes "
            "were not reported by the provider."
        )
    attempted_text = "unknown" if attempted is None else str(attempted)
    succeeded_text = "unknown" if succeeded is None else str(succeeded)
    return (
        f"Status {recovery.status.upper()}; attempted: {attempted_text}; "
        f"succeeded: {succeeded_text}."
    )


def answer_unknown_outcomes(snapshot: HealthSnapshot) -> list[str]:
    if not snapshot.unknown_outcomes:
        return ["No unknown outcomes reported by the available sources."]
    lines = [
        f"YES - {len(snapshot.unknown_outcomes)} action outcome(s) are not "
        "independently verified (action may still be uncertain):"
    ]
    for item in snapshot.unknown_outcomes:
        operation_id = _identifier(item, "operation_id", "action_id", "id")
        label = (
            f"operation {operation_id}" if operation_id else "unidentified operation"
        )
        execution = item.get("execution_status") or "not reported"
        verification = item.get("verification_status") or "not reported"
        task_id = _identifier(item, "task_id")
        task_text = f" (task {task_id})" if task_id else ""
        lines.append(
            f"- {label}{task_text}: execution={execution}, verification={verification}"
        )
    return lines


def answer_intervention(snapshot: HealthSnapshot) -> str:
    if snapshot.intervention_needed:
        return "YES - " + "; ".join(snapshot.intervention_reasons) + "."
    if snapshot.overall_status in {"unverified", "unknown"}:
        return (
            "UNVERIFIED - no confirmed blocker was reported, but status is "
            f"{snapshot.overall_status.upper()}; cannot rule out intervention need."
        )
    return "NO confirmed intervention needed based on the reported signals."


def _format_metric(label: str, stats: Optional[Mapping[str, Any]], unit: str) -> str:
    if not stats:
        return f"- {label}: unavailable (no samples)"
    return (
        f"- {label}: avg {stats.get('avg')} {unit}, p95 {stats.get('p95')} {unit}, "
        f"max {stats.get('max')} {unit} (n={stats.get('samples')})"
    )


def performance_lines(performance: Optional[Mapping[str, Any]]) -> list[str]:
    if not performance:
        return ["Performance: unavailable (no performance summary supplied)."]
    lines = [
        f"Performance source: {performance.get('source_status', 'unknown')}"
        + (f" ({performance.get('detail')})" if performance.get("detail") else "")
        + f"; samples={performance.get('samples', 0)}"
    ]
    lines.append(
        _format_metric("Request latency", performance.get("request_latency_ms"), "ms")
    )
    lines.append(
        _format_metric(
            "Time to first response",
            performance.get("time_to_first_response_ms"),
            "ms",
        )
    )
    lines.append(
        _format_metric(
            "Execution duration", performance.get("execution_duration_ms"), "ms"
        )
    )
    lines.append(
        _format_metric(
            "Verification duration", performance.get("verification_duration_ms"), "ms"
        )
    )
    lines.append(
        _format_metric(
            "Recovery duration", performance.get("recovery_duration_ms"), "ms"
        )
    )
    lines.append(_format_metric("Queue wait", performance.get("queue_wait_ms"), "ms"))
    pressure = performance.get("resource_pressure") or {}
    lines.append(
        "Resource pressure: "
        + str(pressure.get("status", "unknown")).upper()
        + (f" ({pressure.get('detail')})" if pressure.get("detail") else "")
    )
    lines.append(
        "Model availability: "
        + str(performance.get("model_availability", "unknown")).upper()
        + (
            f" ({performance.get('model_availability_detail')})"
            if performance.get("model_availability_detail")
            else ""
        )
    )
    return lines


def format_health_snapshot(
    snapshot: HealthSnapshot,
    *,
    performance: Optional[Mapping[str, Any]] = None,
) -> str:
    """Render the seven user-visible diagnostic questions plus signals."""
    lines: list[str] = [
        f"OpenJarvis diagnostics (read-only snapshot at {_utc(snapshot.timestamp)})",
        f"Overall status: {snapshot.overall_status.upper()}",
        "",
        "1. Is Jarvis running? " + answer_is_jarvis_running(snapshot),
        "",
        "2. Which components are operational?",
    ]
    lines.extend(f"   {line}" for line in answer_operational_components(snapshot))
    lines.extend(["", "3. Which task is active?"])
    lines.extend(f"   {line}" for line in answer_active_task(snapshot))
    lines.extend(["", "4. What failed?"])
    lines.extend(f"   {line}" for line in answer_what_failed(snapshot))
    lines.extend(
        ["", "5. Was recovery attempted/succeeded? " + answer_recovery(snapshot)]
    )
    lines.extend(["", "6. Is an action still uncertain?"])
    lines.extend(f"   {line}" for line in answer_unknown_outcomes(snapshot))
    lines.extend(["", "7. Is intervention needed? " + answer_intervention(snapshot)])

    pending = snapshot.pending_approvals
    lines.append(
        f"Pending approvals: {len(pending)}"
        + (
            " - "
            + ", ".join(
                _identifier(item, "id", "action_id") or "unidentified approval"
                for item in pending
            )
            if pending
            else ""
        )
    )
    if snapshot.orphan_operations:
        lines.append(f"Orphan operations: {len(snapshot.orphan_operations)}")
        for item in snapshot.orphan_operations:
            operation_id = _identifier(item, "operation_id", "action_id")
            label = operation_id or "unidentified operation"
            age = item.get("age_seconds")
            state = (
                item.get("execution_status")
                or item.get("state")
                or "state not reported"
            )
            lines.append(
                f"   - {label}: {state}" + (f", age {age}s" if age is not None else "")
            )
    else:
        lines.append("Orphan operations: none reported.")

    model_availability = snapshot.model_availability or {}
    lines.append(
        "Model availability: "
        + str(model_availability.get("status", "unknown")).upper()
        + (
            f" ({model_availability.get('detail')})"
            if model_availability.get("detail")
            else ""
        )
    )
    resource_availability = snapshot.resource_availability or {}
    lines.append(
        "Resource availability: "
        + str(resource_availability.get("status", "unknown")).upper()
        + (
            f" ({resource_availability.get('detail')})"
            if resource_availability.get("detail")
            else ""
        )
    )
    lines.append("")
    lines.extend(
        performance_lines(
            performance if performance is not None else snapshot.performance
        )
    )

    errors = [source for source in snapshot.sources if source.get("status") == "error"]
    if errors:
        lines.append("")
        lines.append("Diagnostic source errors:")
        for source in errors:
            lines.append(
                f"- {source.get('name', 'unknown')}: {source.get('detail', '')}"
            )
    return "\n".join(lines)


def format_diagnostic_event(event: DiagnosticEvent) -> str:
    """One-line rendering of a diagnostic event (already redacted)."""
    parts = [
        _utc(event.timestamp),
        event.severity.value.upper(),
        event.event_type.value,
    ]
    for name in ("session_id", "turn_id", "action_id", "event_id", "component_id"):
        value = getattr(event, name)
        if value:
            parts.append(f"{name}={value}")
    if event.message:
        parts.append(event.message)
    return " | ".join(parts)


__all__ = [
    "answer_active_task",
    "answer_intervention",
    "answer_is_jarvis_running",
    "answer_operational_components",
    "answer_recovery",
    "answer_unknown_outcomes",
    "answer_what_failed",
    "format_diagnostic_event",
    "format_health_snapshot",
    "performance_lines",
]
