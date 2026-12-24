"""Read-only health snapshot tests over existing-style SQLite stores."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from openjarvis.observability.events import DiagnosticEventLog, DiagnosticEventType
from openjarvis.observability.snapshot import (
    COMPONENT_FAILED,
    COMPONENT_OPERATIONAL,
    COMPONENT_UNKNOWN,
    HealthSnapshotBuilder,
    collect_health_snapshot,
)


def _make_history_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE operation_receipts (
            operation_id TEXT PRIMARY KEY,
            parent_task_id TEXT NOT NULL DEFAULT '',
            project TEXT NOT NULL DEFAULT '',
            operation_type TEXT NOT NULL DEFAULT '',
            responsible TEXT NOT NULL DEFAULT '',
            tool_call_id TEXT NOT NULL DEFAULT '',
            execution_status TEXT NOT NULL DEFAULT '',
            verification_status TEXT NOT NULL DEFAULT '',
            verification_receipt_id TEXT NOT NULL DEFAULT '',
            requested_action TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            failure_category TEXT NOT NULL DEFAULT '',
            timestamp REAL NOT NULL,
            recorded_at REAL NOT NULL,
            payload TEXT NOT NULL,
            schema_version INTEGER NOT NULL DEFAULT 1
        );
        """
    )
    conn.commit()
    conn.close()


def _insert_receipt(
    path: Path,
    *,
    operation_id: str,
    execution_status: str,
    verification_status: str,
    timestamp: float,
    task_id: str = "",
    operation_type: str = "shell_exec",
    error: str = "",
    failure_category: str = "",
) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        """
        INSERT INTO operation_receipts (
            operation_id, parent_task_id, project, operation_type, responsible,
            tool_call_id, execution_status, verification_status,
            verification_receipt_id, requested_action, error, failure_category,
            timestamp, recorded_at, payload, schema_version
        ) VALUES (?, ?, 'proj', ?, 'agent', 'call-1', ?, ?, 'v-1', ?, ?, ?,
                  ?, ?, '{}', 1)
        """,
        (
            operation_id,
            task_id,
            operation_type,
            execution_status,
            verification_status,
            "shell_exec --token secret-command",
            error,
            failure_category,
            timestamp,
            timestamp,
        ),
    )
    conn.commit()
    conn.close()


def _make_approvals_db(path: Path, *, pending_count: int = 1) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE pending_actions (
            id TEXT PRIMARY KEY,
            action_type TEXT NOT NULL,
            description TEXT NOT NULL,
            payload TEXT NOT NULL,
            permission_key TEXT NOT NULL,
            tier TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            notification_sent INTEGER NOT NULL DEFAULT 0,
            decision_at TEXT
        );
        CREATE TABLE permission_memory (
            permission_key TEXT PRIMARY KEY,
            decision TEXT NOT NULL,
            times_approved INTEGER NOT NULL DEFAULT 0,
            times_denied INTEGER NOT NULL DEFAULT 0,
            last_updated TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT ''
        );
        """
    )
    now = datetime.now(timezone.utc)
    for index in range(pending_count):
        conn.execute(
            """
            INSERT INTO pending_actions
                (id, action_type, description, payload, permission_key, tier,
                 status, created_at, expires_at, notification_sent, decision_at)
            VALUES (?, 'email_send', 'private email body', ?, 'secret-contact',
                    'confirm', 'pending', ?, ?, 0, NULL)
            """,
            (
                f"approval-{index}",
                json.dumps({"body": "sensitive payload"}),
                now.isoformat(),
                (now + timedelta(hours=2)).isoformat(),
            ),
        )
    conn.commit()
    conn.close()


def _make_audit_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE security_events (
            id INTEGER PRIMARY KEY,
            timestamp REAL,
            event_type TEXT,
            findings_json TEXT,
            content_preview TEXT,
            action_taken TEXT,
            row_hash TEXT DEFAULT '',
            prev_hash TEXT DEFAULT ''
        );
        """
    )
    conn.execute(
        """
        INSERT INTO security_events (timestamp, event_type, findings_json,
                                     content_preview, action_taken)
        VALUES (?, 'threat_detected', '[]', 'secret preview', 'blocked')
        """,
        (time.time(),),
    )
    conn.commit()
    conn.close()


def _make_telemetry_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            model_id TEXT NOT NULL DEFAULT 'm',
            latency_seconds REAL NOT NULL DEFAULT 0.0,
            ttft REAL NOT NULL DEFAULT 0.0,
            is_warmup INTEGER NOT NULL DEFAULT 0,
            is_streaming INTEGER NOT NULL DEFAULT 0,
            gpu_utilization_pct REAL NOT NULL DEFAULT 0.0,
            gpu_memory_used_gb REAL NOT NULL DEFAULT 0.0,
            gpu_temperature_c REAL NOT NULL DEFAULT 0.0,
            metadata TEXT NOT NULL DEFAULT '{}'
        );
        """
    )
    conn.commit()
    conn.close()


class _FakeRegistry:
    def __init__(self, models):
        self._models = models

    def snapshot(self):
        return {"cooldown_seconds": 120.0, "models": list(self._models)}


def test_default_snapshot_is_unverified_never_misleading_green(tmp_path):
    cfg = tmp_path / "config"
    snapshot = collect_health_snapshot(config_dir=cfg)
    assert snapshot.supervisor.status == COMPONENT_UNKNOWN
    assert snapshot.recovery.status == COMPONENT_UNKNOWN
    assert snapshot.jarvis_running == "unknown"
    assert snapshot.overall_status == "unverified"
    assert snapshot.active_components == ()
    # Missing files/directories are never created by a snapshot.
    assert not cfg.exists()
    data = snapshot.to_dict()
    assert data["readonly"] is True
    assert data["overall_status"] == "unverified"
    assert data["supervisor"]["status"] == "unknown"
    assert data["recovery"]["status"] == "unknown"


def test_snapshot_aggregates_history_approvals_audit_telemetry(tmp_path):
    cfg = tmp_path
    history = cfg / "history.db"
    approvals = cfg / "approvals.db"
    audit = cfg / "audit.db"
    telemetry = cfg / "telemetry.db"
    _make_history_db(history)
    _make_approvals_db(approvals, pending_count=2)
    _make_audit_db(audit)
    _make_telemetry_db(telemetry)

    now = time.time()
    # Active operation (recent, non-terminal) -> active task.
    _insert_receipt(
        history,
        operation_id="op-active",
        task_id="task-active",
        execution_status="running",
        verification_status="not_verified",
        timestamp=now - 5,
    )
    # Old non-terminal operation -> orphan.
    _insert_receipt(
        history,
        operation_id="op-orphan",
        task_id="task-old",
        execution_status="started",
        verification_status="not_verified",
        timestamp=now - 1000,
    )
    # Execution succeeded but verification not performed -> unknown outcome.
    _insert_receipt(
        history,
        operation_id="op-unknown",
        task_id="task-unknown",
        execution_status="succeeded",
        verification_status="not_verified",
        timestamp=now - 10,
    )
    # Failed operation -> recent error; error text has a secret.
    _insert_receipt(
        history,
        operation_id="op-failed",
        task_id="task-failed",
        execution_status="failed",
        verification_status="not_verified",
        timestamp=now - 20,
        error="tool failed api_key=sk-abcdefghijklmnopqrstuvwxyz",
        failure_category="tool_error",
    )

    log = DiagnosticEventLog()
    log.emit(
        DiagnosticEventType.RUNTIME_ERROR,
        severity="error",
        message="runtime failed password=hunter2",
        action_id="op-log-error",
        timestamp=now - 1,
    )

    snapshot = HealthSnapshotBuilder(
        config_dir=cfg,
        supervisor_status={"status": "running"},
        recovery_status={"status": "operational", "attempted": 2, "succeeded": 1},
        model_health_registry=_FakeRegistry(
            [
                {
                    "model": "m1",
                    "engine": "ollama",
                    "available": True,
                    "successes": 3,
                    "failures": 0,
                }
            ]
        ),
        event_log=log,
    ).snapshot(now=now)

    assert snapshot.jarvis_running == "yes"
    assert snapshot.supervisor.status == COMPONENT_OPERATIONAL
    assert snapshot.recovery.status == COMPONENT_OPERATIONAL
    assert "supervisor" in snapshot.active_components
    assert "recovery" in snapshot.active_components
    assert [item["operation_id"] for item in snapshot.active_tasks] == ["op-active"]
    assert [item["operation_id"] for item in snapshot.orphan_operations] == [
        "op-orphan"
    ]
    assert [item["operation_id"] for item in snapshot.unknown_outcomes] == [
        "op-unknown"
    ]
    assert [item["id"] for item in snapshot.pending_approvals] == [
        "approval-0",
        "approval-1",
    ]
    error_ids = {
        item.get("operation_id") or item.get("action_id")
        for item in snapshot.recent_errors
    }
    assert "op-failed" in error_ids
    assert "op-log-error" in error_ids
    assert any(item.get("source") == "audit" for item in snapshot.recent_errors)
    assert snapshot.intervention_needed is True
    assert any("pending approval" in reason for reason in snapshot.intervention_reasons)
    assert any(
        "unknown/unverified" in reason for reason in snapshot.intervention_reasons
    )
    assert any("orphan" in reason for reason in snapshot.intervention_reasons)

    dumped = json.dumps(snapshot.to_dict(), allow_nan=False)
    for secret in (
        "sk-abcdefghijklmnopqrstuvwxyz",
        "hunter2",
        "secret-command",
        "private email body",
        "sensitive payload",
        "secret preview",
        "secret-contact",
    ):
        assert secret not in dumped

    data = snapshot.to_dict()
    assert data["pending_approval_count"] == 2
    assert data["unknown_outcome_count"] == 1
    assert data["orphan_operation_count"] == 1
    assert data["model_availability"]["status"] == "available"
    assert data["performance"]["source_status"] == "ok"
    assert data["sources"]


def test_failure_and_recovery_event_visibility(tmp_path):
    cfg = tmp_path
    history = cfg / "history.db"
    _make_history_db(history)
    now = time.time()
    _insert_receipt(
        history,
        operation_id="op-fail",
        execution_status="failed",
        verification_status="not_verified",
        timestamp=now,
        error="boom",
        failure_category="runtime",
    )

    snapshot = collect_health_snapshot(
        config_dir=cfg,
        supervisor_status={"status": "operational"},
        recovery_status={
            "status": "operational",
            "attempts": 3,
            "succeeded": 2,
        },
        model_health_registry=_FakeRegistry(
            [{"model": "m", "available": True, "successes": 1, "failures": 0}]
        ),
        now=now,
    )
    assert snapshot.overall_status == "healthy"
    assert snapshot.failed_components == ()
    assert [item["operation_id"] for item in snapshot.recent_errors] == ["op-fail"]
    assert snapshot.recovery.details["attempts"] == 3
    assert snapshot.recovery.details["succeeded"] == 2


def test_failed_component_and_unknown_outcome_prevent_healthy(tmp_path):
    cfg = tmp_path
    snapshot = collect_health_snapshot(
        config_dir=cfg,
        supervisor_status={"status": "running"},
        recovery_status={"status": "operational"},
        components=[
            {"component_id": "worker", "status": "failed", "detail": "crashed"}
        ],
        unknown_outcomes=[
            {"operation_id": "op-x", "verification_status": "not_verified"}
        ],
        model_health_registry=_FakeRegistry(
            [
                {"model": "a", "available": True, "successes": 1, "failures": 0},
                {"model": "b", "available": False, "successes": 0, "failures": 2},
            ]
        ),
        include_performance=False,
        now=time.time(),
    )
    assert snapshot.overall_status == "degraded"
    assert "worker" in snapshot.failed_components
    assert snapshot.supervisor.status == COMPONENT_OPERATIONAL
    assert any(
        c.component_id == "worker" and c.status == COMPONENT_FAILED
        for c in snapshot.components
    )
    assert snapshot.unknown_outcome_count == 1
    assert snapshot.intervention_needed is True


def test_probe_errors_become_unknown_and_error_sources_not_green(tmp_path):
    def broken():
        raise RuntimeError("probe exploded with token=supersecret")

    snapshot = collect_health_snapshot(
        config_dir=tmp_path,
        supervisor_status=broken,
        recovery_status=None,
        model_health_registry=_FakeRegistry([]),
        include_performance=False,
        now=time.time(),
    )
    assert snapshot.supervisor.status == COMPONENT_UNKNOWN
    assert snapshot.jarvis_running == "unknown"
    assert snapshot.overall_status in {"unverified", "degraded"}
    dumped = json.dumps(snapshot.to_dict(), allow_nan=False)
    assert "supersecret" not in dumped
    errors = [s for s in snapshot.sources if s.get("status") == "error"]
    assert errors


def test_snapshot_is_read_only_and_does_not_create_or_modify_files(tmp_path):
    cfg = tmp_path / "nonexistent-config"
    before = list(tmp_path.iterdir())
    collect_health_snapshot(config_dir=cfg, include_performance=True)
    assert not cfg.exists()
    assert list(tmp_path.iterdir()) == before

    # Existing databases are not modified (bytes, mtimes, no sidecar files).
    db_dir = tmp_path / "existing"
    db_dir.mkdir()
    history = db_dir / "history.db"
    _make_history_db(history)
    _insert_receipt(
        history,
        operation_id="op-1",
        execution_status="succeeded",
        verification_status="not_verified",
        timestamp=time.time(),
    )
    files_before = sorted(p.name for p in db_dir.iterdir())
    bytes_before = {p.name: p.read_bytes() for p in db_dir.iterdir()}
    mtimes_before = {p.name: p.stat().st_mtime_ns for p in db_dir.iterdir()}
    snapshot = collect_health_snapshot(config_dir=db_dir)
    assert len(snapshot.unknown_outcomes) == 1
    assert sorted(p.name for p in db_dir.iterdir()) == files_before
    assert {p.name: p.read_bytes() for p in db_dir.iterdir()} == bytes_before
    assert {p.name: p.stat().st_mtime_ns for p in db_dir.iterdir()} == mtimes_before


def test_snapshot_query_limits_bound_work(tmp_path):
    cfg = tmp_path
    history = cfg / "history.db"
    _make_history_db(history)
    now = time.time()
    for index in range(100):
        _insert_receipt(
            history,
            operation_id=f"op-{index}",
            execution_status="succeeded",
            verification_status="not_verified",
            timestamp=now - index,
        )
    snapshot = HealthSnapshotBuilder(
        config_dir=cfg,
        history_limit=5,
        telemetry_sample_limit=5,
        include_performance=True,
    ).snapshot(now=now)
    # Only the bounded history window is classified.
    assert len(snapshot.unknown_outcomes) <= 5


def test_snapshot_serialization_is_safe_with_probe_objects(tmp_path):
    class ProbeValue:
        def __repr__(self) -> str:
            return "SECRET_REPR"

    snapshot = collect_health_snapshot(
        config_dir=tmp_path,
        supervisor_status={"status": "running", "weird": ProbeValue()},
        active_tasks=[
            {"task_id": "t-1", "command": "secret command", "extra": ProbeValue()}
        ],
        include_performance=False,
        now=time.time(),
    )
    payload = json.dumps(snapshot.to_dict(), allow_nan=False)
    assert "SECRET_REPR" not in payload
    assert "secret command" not in payload
    assert "[REDACTED]" in payload
