"""Mission 9.4 — computer experience & operational intelligence presentation.

Covers: the nine required lifecycle states, UNKNOWN explanations, redaction of
OCR/external text and credentials, receipt presentation, capability/permission
visibility, read-only computer CLI commands, and ``jarvis tool inspect``.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.observability.computer_experience import (
    REQUIRED_TASK_STATES,
    TASK_STATE_EXPLANATIONS,
    explain_failure,
    explain_task_state,
    format_task_summary,
    summarize_receipt,
    summarize_task,
)

REQUIRED = [
    "PLANNED",
    "AUTHORIZATION_REQUIRED",
    "AUTHORIZED",
    "RUNNING",
    "VERIFYING",
    "VERIFIED",
    "BLOCKED",
    "FAILED",
    "UNKNOWN",
]


def _task_payload(**overrides):
    payload = {
        "task_id": "task-1",
        "goal": "Open the Q3 report",
        "state": "VERIFIED",
        "transitions": [
            {"state": "PLANNED", "reason": "planned", "timestamp": 1.0},
            {"state": "AUTHORIZED", "reason": "approved", "timestamp": 2.0},
            {"state": "VERIFIED", "reason": "all steps verified", "timestamp": 3.0},
        ],
        "steps": [
            {
                "step_id": "step-1",
                "index": 1,
                "capability": "document.open",
                "tool": "workspace_read",
                "state": "VERIFIED",
                "execution_status": "succeeded",
                "verification_status": "verified",
                "verifier": "workspace_read",
                "content_preview": "TOP-SECRET-OCR-TEXT",
                "untrusted_output": True,
                "error": "",
                "evidence": {"verified": True},
                "confirmation": {
                    "confirmation_id": "abcdef1234567890",
                    "status": "approved",
                    "arguments": {"token": "secret"},
                },
                "stale_observation": False,
                "receipt": {"operation_id": "op-1"},
            }
        ],
        "receipts": [
            {
                "operation_id": "op-12345678",
                "parent_task_id": "task-1",
                "operation_type": "workspace_read",
                "requested_action": "workspace_read report_q3.md",
                "execution_status": "succeeded",
                "verification_status": "verified",
                "verification_receipt_id": "v-1",
                "confirmation_id": "abcdef1234567890",
                "failure_category": "",
                "error": "",
            }
        ],
        "observations": [{"kind": "desktop_observation"}],
        "completion": {
            "state": "VERIFIED",
            "summary": "Completed 1 verified step(s).",
            "steps_total": 1,
            "steps_completed": 1,
            "steps_verified": 1,
            "steps_blocked": 0,
            "steps_failed": 0,
            "steps_unknown": 0,
            "verified": True,
            "blocked_reason": "",
            "verification_summary": "verified",
            "untrusted_content_used_for_control": False,
        },
        "duration_seconds": 1.5,
    }
    payload.update(overrides)
    return payload


def test_required_nine_states_match_orchestration_enum():
    from openjarvis.orchestration.computer_tasks import ComputerTaskState

    assert list(REQUIRED_TASK_STATES) == REQUIRED
    assert {state.value for state in ComputerTaskState} == set(REQUIRED)
    assert set(TASK_STATE_EXPLANATIONS) == set(REQUIRED)


@pytest.mark.parametrize("state", REQUIRED)
def test_each_state_has_nonempty_explanation(state):
    explanation = explain_task_state(state)
    assert explanation
    assert explanation == TASK_STATE_EXPLANATIONS[state]


def test_unrecognized_or_missing_state_is_unknown_never_verified():
    assert "UNKNOWN" in explain_task_state("completed-ish").upper() or (
        explain_task_state("completed-ish") == TASK_STATE_EXPLANATIONS["UNKNOWN"]
    )
    assert explain_task_state("verified") == TASK_STATE_EXPLANATIONS["UNKNOWN"]
    assert explain_task_state(None) == TASK_STATE_EXPLANATIONS["UNKNOWN"]

    missing = summarize_task({"task_id": "t", "goal": "g"})
    assert missing["state"] == "UNKNOWN"
    assert missing["verified"] is False
    assert any("no lifecycle state" in r for r in missing["unknown_reasons"])

    bogus = summarize_task({"task_id": "t", "state": "DONE", "completion": {"verified": True}})
    assert bogus["state"] == "UNKNOWN"
    assert bogus["verified"] is False
    assert any("not one of the nine" in r for r in bogus["unknown_reasons"])


def test_verified_requires_completion_verified_and_matching_state():
    payload = _task_payload()
    summary = summarize_task(payload)
    assert summary["state"] == "VERIFIED"
    assert summary["verified"] is True

    mismatch = _task_payload(state="RUNNING")
    checked = summarize_task(mismatch)
    assert checked["state"] == "RUNNING"
    assert checked["verified"] is False
    assert any("claims verified" in r for r in checked["unknown_reasons"])

    unproven = _task_payload(completion={**_task_payload()["completion"], "verified": False})
    checked2 = summarize_task(unproven)
    assert checked2["state"] == "VERIFIED"
    assert checked2["verified"] is False
    assert any("does not mark it verified" in r for r in checked2["unknown_reasons"])


def test_task_presentation_withholds_external_content_and_redacts_secrets():
    payload = _task_payload()
    payload["steps"][0]["error"] = "failed with api_key=sk-1234567890abcdefghijklmnop"
    summary = summarize_task(payload)
    text = format_task_summary(summary)
    blob = json.dumps(summary) + text

    assert "TOP-SECRET-OCR-TEXT" not in blob
    assert "sk-1234567890abcdefghijklmnop" not in blob
    assert summary["steps"][0]["external_output_withheld"] is True
    assert summary["steps"][0]["external_output_chars"] == len("TOP-SECRET-OCR-TEXT")
    assert summary["external_content_withheld"] is True
    # Confirmation shares the short id, never the full record/arguments.
    assert summary["steps"][0]["confirmation"]["confirmation_id"] == "abcdef123456"
    assert "arguments" not in summary["steps"][0]["confirmation"]
    assert "secret" not in blob
    assert "Observations recorded: 1 (content withheld)" in text
    assert "State: VERIFIED" in text


def test_unknown_task_and_step_explanations_are_visible():
    payload = _task_payload(
        state="UNKNOWN",
        steps=[
            {
                "step_id": "step-2",
                "index": 2,
                "capability": "screen.observe",
                "tool": "desktop_capture",
                "state": "UNKNOWN",
                "execution_status": "succeeded",
                "verification_status": "not_verified",
                "error": "read-back could not be confirmed",
                "stale_observation": True,
            }
        ],
        completion={
            "state": "UNKNOWN",
            "summary": "Task outcome is unknown: a step's effect could not be independently verified.",
            "steps_total": 1,
            "steps_completed": 1,
            "steps_verified": 0,
            "steps_blocked": 0,
            "steps_failed": 0,
            "steps_unknown": 1,
            "verified": False,
            "blocked_reason": "",
            "verification_summary": "",
            "untrusted_content_used_for_control": False,
        },
    )
    summary = summarize_task(payload)
    text = format_task_summary(summary)
    assert summary["state"] == "UNKNOWN"
    assert summary["verified"] is False
    assert "Jarvis does not auto-resume an UNKNOWN task." in summary["state_explanation"]
    joined = "\n".join(summary["unknown_reasons"])
    assert "could not be independently verified" in joined
    assert "Step 2 outcome is UNKNOWN" in joined
    assert "stale observation" in joined
    assert "State: UNKNOWN" in text
    assert "UNKNOWN / unresolved explanations:" in text


def test_unknown_state_explains_receipt_presentation_states():
    verified = summarize_receipt(
        {
            "operation_id": "op-1",
            "requested_action": "write file",
            "execution_status": "succeeded",
            "verification_status": "verified",
        }
    )
    assert verified["presentation_state"] == "verified"

    executed = summarize_receipt(
        {"execution_status": "succeeded", "verification_status": "not_verified"}
    )
    assert executed["presentation_state"] == "executed_not_verified"

    mismatch = summarize_receipt(
        {
            "execution_status": "succeeded",
            "verification_status": "verification_failed",
            "failure_category": "verification_mismatch",
            "error": "expected 1 got 2",
        }
    )
    assert mismatch["presentation_state"] == "verification_failed"
    assert "did not match" in mismatch["failure_explanation"]

    blocked = summarize_receipt(
        {
            "execution_status": "blocked",
            "verification_status": "not_verified",
            "failure_category": "permission_denied",
        }
    )
    assert blocked["presentation_state"] == "blocked"
    assert "refused" in blocked["failure_explanation"]

    unknown = summarize_receipt({"execution_status": "", "verification_status": ""})
    assert unknown["presentation_state"] == "unknown"
    assert unknown["failure_explanation"]

    weird = summarize_receipt(
        {"execution_status": "succeeded", "verification_status": "guess"}
    )
    assert weird["presentation_state"] == "unknown"
    assert weird["verification_status"] == "unknown"

    assert "timeout" in explain_failure("timeout").lower()
    assert "No reliable classification" in explain_failure("mystery")


def test_receipt_provenance_and_confirmation_are_filtered_and_redacted():
    summary = summarize_receipt(
        {
            "operation_id": "op-9",
            "requested_action": "browser_navigate https://example.test/?token=sk-abcdefghijklmnop1234",
            "execution_status": "succeeded",
            "verification_status": "verified",
            "confirmation_id": "1234567890abcdef",
            "source_provenance": [
                {
                    "url": "https://example.test/page",
                    "retrieved": True,
                    "content": "PRIVATE PAGE TEXT",
                }
            ],
        }
    )
    blob = json.dumps(summary)
    assert "sk-abcdefghijklmnop1234" not in blob
    assert "PRIVATE PAGE TEXT" not in blob
    assert summary["confirmation_id"] == "1234567890ab"
    assert summary["provenance"] == [{"url": "https://example.test/page"}]


def _register_status_tools() -> None:
    """Re-register the two status tools after the per-test registry clear."""
    import openjarvis.tools  # noqa: F401
    from openjarvis.core.registry import ToolRegistry
    from openjarvis.tools.browser_intelligence import BrowserStatusTool
    from openjarvis.tools.desktop import DesktopStatusTool

    if not ToolRegistry.contains("browser_status"):
        ToolRegistry.register_value("browser_status", BrowserStatusTool)
    if not ToolRegistry.contains("desktop_status"):
        ToolRegistry.register_value("desktop_status", DesktopStatusTool)


def test_cli_computer_status_json_and_human(monkeypatch):
    import openjarvis.cli.computer_cmd as computer_cmd
    from openjarvis.tools import browser as browser_mod
    from openjarvis.tools import desktop as desktop_mod

    _register_status_tools()

    config = JarvisConfig()
    config.tools.desktop.enabled = False
    config.tools.browser.enabled = True
    config.security.enforce_tool_confirmation = True

    class _Backend:
        def capability(self):
            return {
                "backend": "fixture-backend",
                "available": True,
                "ocr_available": False,
                "simulated": True,
                "platform": "win32",
                "reason": "",
            }

    monkeypatch.setattr(computer_cmd, "load_config", lambda **_kwargs: config)
    monkeypatch.setattr(desktop_mod, "get_desktop_backend", lambda: _Backend())
    monkeypatch.setattr(
        browser_mod,
        "browser_capability",
        lambda: {
            "backend": "playwright",
            "available": True,
            "initialized": False,
            "simulated": False,
            "reason": "",
        },
    )

    runner = CliRunner()
    result = runner.invoke(cli, ["computer", "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["readonly"] is True
    assert payload["desktop"]["config"]["enabled"] is False
    assert payload["desktop"]["backend"]["simulated"] is True
    assert "simulated fixture" in payload["desktop"]["backend"]["mode"]
    assert payload["browser"]["config"]["enabled"] is True
    assert payload["browser"]["backend"]["available"] is True
    assert payload["confirmation"]["enforced"] is True
    assert payload["confirmation"]["prompt_default"] == "deny"
    assert payload["task_states"] == REQUIRED
    assert payload["status_transport"]["implemented"] is False
    assert "no status file" in payload["status_transport"]["detail"]

    tools = {row["name"]: row for row in payload["tools"]}
    assert tools, "computer tools should be registered"
    assert "desktop_status" in tools
    assert "browser_status" in tools
    assert "system:admin" in tools["desktop_status"]["required_capabilities"]
    assert "network:fetch" in tools["browser_status"]["required_capabilities"]
    assert tools["desktop_status"]["config_gate"]["allowed"] is False
    assert tools["browser_status"]["config_gate"]["allowed"] is True

    human = runner.invoke(cli, ["computer", "status"])
    assert human.exit_code == 0, human.output
    out = human.output
    assert "read-only" in out.lower()
    assert "Desktop access: disabled" in out
    assert "Browser access: enabled" in out
    assert "simulated fixture" in out
    assert "implemented=no" in out
    assert "PLANNED, AUTHORIZATION_REQUIRED, AUTHORIZED, RUNNING, VERIFYING" in out
    assert "browser_status [browser]" in out


def test_cli_computer_status_unknown_backend_never_healthy(monkeypatch):
    import openjarvis.cli.computer_cmd as computer_cmd
    from openjarvis.tools import browser as browser_mod
    from openjarvis.tools import desktop as desktop_mod

    config = JarvisConfig()

    def _boom():
        raise RuntimeError("probe failed password=hunter2")

    monkeypatch.setattr(computer_cmd, "load_config", lambda **_kwargs: config)
    monkeypatch.setattr(desktop_mod, "get_desktop_backend", _boom)
    monkeypatch.setattr(browser_mod, "browser_capability", _boom)

    result = CliRunner().invoke(cli, ["computer", "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["desktop"]["backend"]["status"] == "unknown"
    assert payload["desktop"]["backend"]["available"] is False
    assert payload["browser"]["backend"]["status"] == "unknown"
    assert payload["browser"]["backend"]["available"] is False
    assert "hunter2" not in result.output


def test_cli_computer_task_renders_lifecycle_and_hides_secrets(tmp_path):
    payload = _task_payload()
    file = tmp_path / "task.json"
    file.write_text(json.dumps(payload), encoding="utf-8")
    runner = CliRunner()

    human = runner.invoke(cli, ["computer", "task", str(file)])
    assert human.exit_code == 0, human.output
    assert "State: VERIFIED" in human.output
    assert "TOP-SECRET-OCR-TEXT" not in human.output
    assert "external content withheld" in human.output
    assert "Operation receipts:" in human.output
    assert "Op op-12345 [verified]" in human.output
    assert "abcdef123456" in human.output
    assert "abcdef1234567890" not in human.output

    as_json = runner.invoke(cli, ["computer", "task", str(file), "--json"])
    assert as_json.exit_code == 0, as_json.output
    parsed = json.loads(as_json.output)
    assert parsed["state"] == "VERIFIED"
    assert parsed["verified"] is True
    assert parsed["steps"][0]["external_output_chars"] == len("TOP-SECRET-OCR-TEXT")
    assert "TOP-SECRET-OCR-TEXT" not in as_json.output


def test_cli_computer_task_invalid_input_is_a_clean_error(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    result = CliRunner().invoke(cli, ["computer", "task", str(bad)])
    assert result.exit_code != 0
    assert "Could not read task result JSON" in result.output

    array = tmp_path / "array.json"
    array.write_text("[]", encoding="utf-8")
    result2 = CliRunner().invoke(cli, ["computer", "task", str(array)])
    assert result2.exit_code != 0
    assert "must be an object" in result2.output


def _snapshot(directory: Path) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    if not directory.exists():
        return out
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            out[str(path.relative_to(directory))] = (
                path.stat().st_size,
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
    return out


def _make_history_db(path: Path) -> None:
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
        conn.execute(
            """
            INSERT INTO operation_receipts (
                operation_id, parent_task_id, project, operation_type, responsible,
                tool_call_id, execution_status, verification_status,
                verification_receipt_id, requested_action, error, failure_category,
                timestamp, recorded_at, payload, schema_version
            ) VALUES (?, 'task-9', 'proj', 'workspace_read', 'agent', 'call-1',
                      'failed', 'not_verified', '', ?, ?, 'permission_denied',
                      100.0, 100.0, '{}', 1)
            """,
            (
                "op-fail-1",
                "workspace_read report.md --token secret-command",
                "api_key=sk-1234567890abcdefghijklmnop",
            ),
        )
        conn.execute(
            """
            INSERT INTO operation_receipts (
                operation_id, parent_task_id, project, operation_type, responsible,
                tool_call_id, execution_status, verification_status,
                verification_receipt_id, requested_action, error, failure_category,
                timestamp, recorded_at, payload, schema_version
            ) VALUES (?, 'task-9', 'proj', 'workspace_read', 'agent', 'call-2',
                      'succeeded', 'verified', 'v-9', ?, '', '',
                      101.0, 101.0, '{}', 1)
            """,
            ("op-ok-2", "workspace_read report.md"),
        )
        conn.commit()
    finally:
        conn.close()


def test_cli_computer_receipts_readonly_redacted(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    _make_history_db(home / "history.db")
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    runner = CliRunner()
    before = _snapshot(home)

    human = runner.invoke(cli, ["computer", "receipts"])
    assert human.exit_code == 0, human.output
    out = human.output
    assert "read-only" in out.lower()
    assert "Op op-ok-2 [verified]" in out
    assert "Op op-fail- [failed]" in out
    assert "permission_denied" not in out  # category is explained, not raw
    assert "A permission, capability or safety policy refused the action." in out
    assert "sk-1234567890abcdefghijklmnop" not in out
    assert "secret-command" not in out

    as_json = runner.invoke(cli, ["computer", "receipts", "--json"])
    assert as_json.exit_code == 0, as_json.output
    payload = json.loads(as_json.output)
    assert payload["readonly"] is True
    assert payload["status"] == "ok"
    states = {r["operation_id"]: r["presentation_state"] for r in payload["receipts"]}
    assert states == {"op-ok-2": "verified", "op-fail-1": "failed"}
    assert "sk-1234567890abcdefghijklmnop" not in as_json.output

    assert _snapshot(home) == before


def test_cli_computer_receipts_missing_db_creates_nothing(tmp_path, monkeypatch):
    home = tmp_path / "fresh-home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    result = CliRunner().invoke(cli, ["computer", "receipts"])
    assert result.exit_code == 0, result.output
    assert "No operation receipts recorded yet." in result.output
    assert not home.exists()


def test_tool_inspect_shows_capabilities_permissions_and_gate():
    _register_status_tools()
    runner = CliRunner()
    result = runner.invoke(cli, ["tool", "inspect", "browser_status"])
    assert result.exit_code == 0, result.output
    out = result.output
    assert "Required capabilities:" in out
    assert "network:fetch" in out
    assert "Confirmation:" in out
    assert "Configuration gate:" in out
    assert "[tools.browser].enabled" in out

    desktop = runner.invoke(cli, ["tool", "inspect", "desktop_status"])
    assert desktop.exit_code == 0, desktop.output
    assert "system:admin" in desktop.output
    assert "[tools.desktop].enabled" in desktop.output


def test_computer_command_registered_and_help():
    runner = CliRunner()
    root = runner.invoke(cli, ["--help"])
    assert root.exit_code == 0
    assert "computer" in root.output
    for args in (
        ["computer", "--help"],
        ["computer", "status", "--help"],
        ["computer", "task", "--help"],
        ["computer", "receipts", "--help"],
    ):
        result = runner.invoke(cli, args)
        assert result.exit_code == 0, result.output
