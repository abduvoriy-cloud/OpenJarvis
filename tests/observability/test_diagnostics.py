"""User-visible diagnostics formatting tests."""

from __future__ import annotations

import time

from openjarvis.observability.diagnostics import (
    answer_intervention,
    answer_is_jarvis_running,
    answer_recovery,
    format_diagnostic_event,
    format_health_snapshot,
)
from openjarvis.observability.events import (
    DiagnosticEvent,
    DiagnosticEventType,
    DiagnosticSeverity,
)
from openjarvis.observability.snapshot import HealthSnapshotBuilder


class _FakeRegistry:
    def __init__(self, models):
        self._models = models

    def snapshot(self):
        return {"models": list(self._models)}


def test_unverified_snapshot_is_not_reported_as_green(tmp_path):
    snapshot = HealthSnapshotBuilder(config_dir=tmp_path).snapshot()
    text = format_health_snapshot(snapshot)
    assert "UNVERIFIED" in text
    assert "UNKNOWN" in text
    assert "not verified" in text
    assert "1. Is Jarvis running?" in text
    assert "2. Which components are operational?" in text
    assert "3. Which task is active?" in text
    assert "4. What failed?" in text
    assert "5. Was recovery attempted/succeeded?" in text
    assert "6. Is an action still uncertain?" in text
    assert "7. Is intervention needed?" in text
    assert "YES - supervisor reports operational" not in text
    assert "Overall status: HEALTHY" not in text


def test_running_and_healthy_requires_verified_supervisor_and_recovery(tmp_path):
    snapshot = HealthSnapshotBuilder(
        config_dir=tmp_path,
        supervisor_status={"status": "running"},
        recovery_status={"status": "operational"},
        model_health_registry=_FakeRegistry(
            [{"model": "m", "available": True, "successes": 1, "failures": 0}]
        ),
        include_performance=False,
    ).snapshot(now=time.time())
    assert snapshot.overall_status == "healthy"
    assert snapshot.jarvis_running == "yes"
    text = format_health_snapshot(snapshot)
    assert "YES - supervisor reports operational" in text
    assert "Recovery" not in text or "operational" in text
    assert "Overall status: HEALTHY" in text


def test_failure_unknown_and_recovery_details_are_user_visible(tmp_path):
    snapshot = HealthSnapshotBuilder(
        config_dir=tmp_path,
        supervisor_status={"status": "degraded"},
        recovery_status={"status": "operational", "attempted": 2, "succeeded": 1},
        components=[{"component_id": "worker", "status": "failed", "detail": "crash"}],
        active_tasks=[{"task_id": "task-1", "execution_status": "running"}],
        unknown_outcomes=[
            {
                "operation_id": "op-9",
                "execution_status": "succeeded",
                "verification_status": "not_verified",
            }
        ],
        recent_errors=[
            {
                "operation_id": "op-bad",
                "source": "history",
                "execution_status": "failed",
                "verification_status": "not_verified",
                "error": "tool crashed",
                "timestamp": time.time(),
            }
        ],
        include_performance=False,
    ).snapshot(now=time.time())
    assert answer_is_jarvis_running(snapshot).startswith(
        "YES - supervisor reports degraded"
    )
    assert "attempted: 2; succeeded: 1" in answer_recovery(snapshot)
    assert answer_intervention(snapshot).startswith("YES -")
    text = format_health_snapshot(snapshot)
    assert "task-1" in text
    assert "worker: FAILED - crash" in text
    assert "op-bad" in text
    assert "tool crashed" in text
    assert "op-9" in text
    assert "not independently verified" in text
    assert "attempted: 2; succeeded: 1" in text


def test_unknown_outcomes_answer_none_reported_when_empty(tmp_path):
    snapshot = HealthSnapshotBuilder(
        config_dir=tmp_path,
        supervisor_status={"status": "running"},
        recovery_status={"status": "operational"},
        model_health_registry=_FakeRegistry(
            [{"model": "m", "available": True, "successes": 1, "failures": 0}]
        ),
        include_performance=False,
    ).snapshot(now=time.time())
    text = format_health_snapshot(snapshot)
    assert "No unknown outcomes reported" in text
    assert "No active task reported" in text
    assert "No failures reported" in text


def test_diagnostic_event_line_is_redacted_and_omits_missing_ids():
    event = DiagnosticEvent(
        event_type=DiagnosticEventType.RECOVERY_ATTEMPT,
        timestamp=100.0,
        severity=DiagnosticSeverity.WARNING,
        message="restart failed api_key=sk-abcdefghijklmnopqrstuvwxyz",
        action_id="act-1",
    )
    line = format_diagnostic_event(event)
    assert "recovery_attempt" in line
    assert "action_id=act-1" in line
    assert "session_id" not in line
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in line
