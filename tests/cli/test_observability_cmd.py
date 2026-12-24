"""Dedicated CLI tests for observability commands.

Covers: module import, command registration, human/JSON output,
missing database handling, unknown/unverified states, secret redaction,
and read-only behavior.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.paths import get_config_dir


def _snapshot(directory: Path) -> dict[str, tuple[int, int, str]]:
    out: dict[str, tuple[int, int, str]] = {}
    if not directory.exists():
        return out
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            stat = path.stat()
            out[str(path.relative_to(directory))] = (
                stat.st_size,
                stat.st_mtime_ns,
                hashlib.sha256(data).hexdigest(),
            )
    return out


def _make_history_db(path: Path) -> None:
    """Create an operation_receipts table (same schema as snapshot uses)."""
    conn = sqlite3.connect(path)
    try:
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
    finally:
        conn.close()


def _insert_receipt(
    path: Path,
    *,
    operation_id: str,
    execution_status: str,
    verification_status: str,
    timestamp: float,
    task_id: str = "",
    operation_type: str = "computation",
    error: str = "",
    failure_category: str = "",
) -> None:
    conn = sqlite3.connect(path)
    try:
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
                "computation --token secret-command",
                error,
                failure_category,
                timestamp,
                timestamp,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def test_cli_observability_module_imports():
    """The CLI module imports successfully."""
    from openjarvis.cli import observability_cmd  # noqa: F401
    assert observability_cmd.register_observability_cli is not None


def test_observability_commands_are_registered():
    """health, diagnostics, reliability-status, reliability-history are registered."""
    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    for name in ("health", "diagnostics", "reliability-status", "reliability-history"):
        assert name in result.output
    for args in (
        ["health", "--help"],
        ["diagnostics", "--help"],
        ["reliability-status", "--help"],
        ["reliability-history", "--help"],
    ):
        result = runner.invoke(cli, args)
        assert result.exit_code == 0, result.output


def test_health_and_diagnostics_readonly_and_no_secret_leak(
    tmp_path, monkeypatch
):
    """Health/diagnostics are read-only and do not leak secrets."""
    home = tmp_path / "home"
    home.mkdir()
    _make_history_db(home / "history.db")
    _insert_receipt(
        home / "history.db",
        operation_id="op-1",
        execution_status="failed",
        verification_status="verification_failed",
        timestamp=100.0,
        error="api_key=sk-1234567890abcdefghijklmnop password=hunter2",
    )
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    runner = CliRunner()
    before = _snapshot(home)

    result = runner.invoke(cli, ["health", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["readonly"] is True
    assert "sk-1234567890abcdefghijklmnop" not in result.output
    assert "hunter2" not in result.output

    human = runner.invoke(cli, ["health"])
    assert human.exit_code == 0
    assert "read-only" in human.output.lower()
    assert "hunter2" not in human.output

    diagnostics_json = runner.invoke(cli, ["diagnostics", "--json"])
    assert diagnostics_json.exit_code == 0
    assert "sk-1234567890abcdefghijklmnop" not in diagnostics_json.output

    # Strictly read-only: DB unchanged
    assert _snapshot(home) == before


def test_reliability_status_and_history_do_not_classify_operation_receipts_as_recovery(
    tmp_path, monkeypatch
):
    """Operation receipts (e.g. calculator calls) are NEVER classified as
    recovery attempts. The src repository has no recovery-specific durable
    history source (no read_recovery_history, no recovery_attempts table),
    so both commands report NOT_PRESENT regardless of operation_receipts
    content.
    """
    home = tmp_path / "home"
    home.mkdir()
    _make_history_db(home / "history.db")
    # Insert ordinary calculator operation receipts - these are NOT recovery
    # attempts and must never be counted as such.
    _insert_receipt(
        home / "history.db",
        operation_id="op-calc-1",
        execution_status="succeeded",
        verification_status="verified",
        timestamp=100.0,
        operation_type="computation",
    )
    _insert_receipt(
        home / "history.db",
        operation_id="op-calc-2",
        execution_status="failed",
        verification_status="",
        timestamp=101.0,
        error="boom",
        operation_type="computation",
    )
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    runner = CliRunner()

    # reliability-status must report NOT_PRESENT, not count operation receipts
    status_json = runner.invoke(cli, ["reliability-status", "--json"])
    assert status_json.exit_code == 1, status_json.output
    status = json.loads(status_json.output)
    assert status["status"] == "not_present"
    assert status["detail"] == "no recovery-specific history source is available"
    assert status["attempt_count"] is None, (
        "attempt_count must be null, not a fabricated zero"
    )
    assert status["readonly"] is True
    assert "calculator" not in status_json.output

    # Human output must not mention operation receipts as recovery attempts
    status_human = runner.invoke(cli, ["reliability-status"])
    assert status_human.exit_code == 1
    assert "not available" in status_human.output
    assert "Read-only:" in status_human.output

    # reliability-history must also report NOT_PRESENT
    history_json = runner.invoke(cli, ["reliability-history", "--json"])
    assert history_json.exit_code == 1, history_json.output
    history = json.loads(history_json.output)
    assert history["status"] == "not_present"
    assert history["detail"] == "no recovery-specific history source is available"
    assert history["attempt_count"] is None, (
        "attempt_count must be null, not a fabricated zero"
    )
    assert history["readonly"] is True

    history_human = runner.invoke(cli, ["reliability-history"])
    assert history_human.exit_code == 1
    assert "not available" in history_human.output
    assert "Read-only:" in history_human.output


def test_missing_database_exit_codes_and_no_creation(tmp_path, monkeypatch):
    """Missing databases are handled safely and no files are created."""
    home = tmp_path / "fresh-home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    runner = CliRunner()

    health = runner.invoke(cli, ["health", "--json"])
    assert health.exit_code == 0, health.output
    payload = json.loads(health.output)
    assert payload["readonly"] is True
    # Unknown/unverified states are never reported as healthy
    assert payload.get("overall_status") != "HEALTHY"

    diagnostics = runner.invoke(cli, ["diagnostics"])
    assert diagnostics.exit_code == 0

    status = runner.invoke(cli, ["reliability-status"])
    assert status.exit_code == 1
    assert "not available" in status.output

    history = runner.invoke(cli, ["reliability-history", "--json"])
    assert history.exit_code == 1
    assert json.loads(history.output)["status"] == "not_present"

    assert not home.exists(), "read-only commands must not create OPENJARVIS_HOME"

    explicit_missing = tmp_path / "explicit-missing.db"
    status = runner.invoke(
        cli, ["reliability-status", "--db", str(explicit_missing)]
    )
    assert status.exit_code == 1
    assert not explicit_missing.exists()


def test_unknown_states_never_reported_as_healthy(tmp_path, monkeypatch):
    """Unknown/unverified states are never represented as healthy."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    runner = CliRunner()

    result = runner.invoke(cli, ["health", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    overall = payload.get("overall_status", "")
    assert overall not in ("HEALTHY", "healthy", "OK", "ok"), (
        f"Unknown state reported as healthy: {overall}"
    )

    diagnostics = runner.invoke(cli, ["diagnostics", "--json"])
    assert diagnostics.exit_code == 0
    diag = json.loads(diagnostics.output)
    overall = diag.get("overall_status", "")
    assert overall not in ("HEALTHY", "healthy", "OK", "ok")
