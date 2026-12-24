"""Mission 15 CLI tests (``jarvis computer ...``) with isolated home + fixture.

Every test redirects ``OPENJARVIS_HOME`` to ``tmp_path``, patches the CLI's
``load_config`` to an in-memory ``JarvisConfig`` and installs the deterministic
``FixtureDesktopBackend``.  No real desktop, config or memory is touched.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.tools import desktop as desktop_module
from tests.computer._helpers import activate_state_change
from tests.tools.desktop_fixtures import FixtureDesktopBackend


@pytest.fixture
def env(tmp_path, monkeypatch):
    import openjarvis.cli.computer_cmd as computer_cmd

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    config = JarvisConfig()
    config.tools.desktop.enabled = True
    config.history.db_path = str(tmp_path / "history.db")
    config.security.allowed_dirs = [str(tmp_path)]
    config.security.audit_log_path = str(tmp_path / "audit.db")
    config.security.rate_limit_enabled = False
    monkeypatch.setattr(computer_cmd, "load_config", lambda *a, **k: config)
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    desktop_module.set_desktop_backend(backend)
    yield SimpleNamespace(
        home=home,
        computer=home / "computer",
        backend=backend,
        config=config,
        tmp_path=tmp_path,
    )
    desktop_module.reset_desktop_backend()


def _invoke(args: list[str]):
    return CliRunner().invoke(cli, args)


def _json(result):
    return json.loads(result.stdout)


# -- help surface -------------------------------------------------------------


def test_computer_help_lists_mission15_commands():
    result = _invoke(["computer", "--help"])
    assert result.exit_code == 0, result.output
    for command in (
        "approve",
        "cancel",
        "history",
        "inspect",
        "observe",
        "plan",
        "receipt",
        "receipts",
        "run",
        "status",
        "task",
        "windows",
    ):
        assert command in result.output


def test_run_help_preserves_mission9_flags_and_has_no_auto_approve():
    result = _invoke(["computer", "run", "--help"])
    assert result.exit_code == 0, result.output
    text = result.output.lower()
    for flag in (
        "--plan-only",
        "--non-interactive",
        "--json",
        "--plan-id",
        "--plan-file",
    ):
        assert flag in text
    for forbidden in ("--yes", "--auto-approve", "--approve", "--force"):
        assert forbidden not in text


def test_plan_help_and_approve_help():
    plan_help = _invoke(["computer", "plan", "--help"])
    assert plan_help.exit_code == 0
    assert "--plan-file" in plan_help.output
    assert "--plan-id" in plan_help.output
    approve_help = _invoke(["computer", "approve", "--help"])
    assert approve_help.exit_code == 0
    assert "--reject" in approve_help.output
    assert "--yes" not in approve_help.output.lower()


# -- read-only commands do not create state -----------------------------------


def test_read_only_commands_do_not_create_home_or_store(env, tmp_path, monkeypatch):

    empty_home = tmp_path / "untouched-home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(empty_home))

    assert _invoke(["computer", "history", "--json"]).exit_code == 0
    assert _invoke(["computer", "history"]).exit_code == 0
    history = _invoke(["computer", "history", "--json"])
    assert _json(history) == {"plans": [], "receipts": []}
    assert _invoke(["computer", "receipt"]).exit_code == 1
    assert _invoke(["computer", "receipt", "missing"]).exit_code == 1
    observe = _invoke(["computer", "observe", "--json"])
    assert observe.exit_code == 0, observe.output
    # History/receipts/observe are read-only: the home dir must not be created.
    assert not empty_home.exists()

    status = _invoke(["computer", "status", "--json"])
    assert status.exit_code == 0, status.output
    assert json.loads(status.stdout)["readonly"] is True
    assert not empty_home.exists()


# -- observation commands -----------------------------------------------------


def test_observe_windows_inspect_commands(env):
    observed = _invoke(["computer", "observe", "--ocr", "--json"])
    assert observed.exit_code == 0, observed.output
    payload = _json(observed)
    assert payload["simulated"] is True
    assert len(payload["observed"]["windows"]) == 3
    assert payload["observed"]["ocr"]["lines"]

    text_observed = _invoke(["computer", "observe"])
    assert text_observed.exit_code == 0
    assert "Settings" in text_observed.output

    windows = _invoke(["computer", "windows", "--json"])
    assert windows.exit_code == 0, windows.output
    assert _json(windows)["observed"]["count"] == 3

    inspected = _invoke(["computer", "inspect", "Calculator", "--json"])
    assert inspected.exit_code == 0, inspected.output
    assert _json(inspected)["observed"]["window"]["window_id"] == "hwnd:202"

    by_id = _invoke(["computer", "inspect", "--window-id", "hwnd:101", "--json"])
    assert by_id.exit_code == 0, by_id.output

    text_inspect = _invoke(["computer", "inspect", "Calculator"])
    assert text_inspect.exit_code == 0
    assert "Calculator" in text_inspect.output

    missing = _invoke(["computer", "inspect", "No Such Window", "--json"])
    assert missing.exit_code == 1
    assert "WindowNotFoundError" in missing.output

    no_target = _invoke(["computer", "inspect"])
    assert no_target.exit_code == 1


def test_desktop_disabled_commands_fail_closed(env):
    env.config.tools.desktop.enabled = False
    for args in (
        ["computer", "observe", "--json"],
        ["computer", "windows", "--json"],
        ["computer", "inspect", "Calculator", "--json"],
    ):
        result = _invoke(args)
        assert result.exit_code == 1, result.output
        assert "ComputerAccessDisabled" in result.output

    plan = _invoke(
        ["computer", "plan", "open notepad", "--plan-id", "p_disabled", "--json"]
    )
    assert plan.exit_code == 0, plan.output
    run = _invoke(["computer", "run", "--plan-id", "p_disabled", "--json"])
    assert run.exit_code == 1, run.output
    assert "ComputerAccessDisabled" in run.output
    assert env.backend.opened_apps == []


# -- plan / approve / run / receipt / history / cancel ------------------------


def test_plan_approve_run_receipt_flow(env):
    planned = _invoke(
        [
            "computer",
            "plan",
            "open notepad, click Save",
            "--plan-id",
            "cli_flow",
            "--json",
        ]
    )
    assert planned.exit_code == 0, planned.output
    plan_payload = _json(planned)
    assert plan_payload["plan_id"] == "cli_flow"
    assert plan_payload["status"] == "AWAITING_APPROVAL"
    assert (env.computer / "plans" / "cli_flow.json").exists()

    # Running before explicit approval is refused; nothing is executed.
    unapproved = _invoke(["computer", "run", "--plan-id", "cli_flow", "--json"])
    assert unapproved.exit_code == 1, unapproved.output
    assert "AWAITING_APPROVAL" in unapproved.output
    assert env.backend.opened_apps == []
    assert env.backend.actions == []

    approved = _invoke(
        ["computer", "approve", "cli_flow", "--reason", "reviewed", "--json"]
    )
    assert approved.exit_code == 0, approved.output
    approved_payload = _json(approved)
    assert approved_payload["status"] == "APPROVED"
    assert approved_payload["approval"]["reason"] == "reviewed"
    assert approved_payload["approval"]["approver"] == "local_user"

    # --plan-only shows the plan again without executing it.
    only = _invoke(
        ["computer", "run", "--plan-id", "cli_flow", "--plan-only", "--json"]
    )
    assert only.exit_code == 0, only.output
    assert _json(only)["plan_id"] == "cli_flow"
    assert env.backend.opened_apps == []

    ran = _invoke(["computer", "run", "--plan-id", "cli_flow", "--json"])
    assert ran.exit_code == 0, ran.output
    receipt_payload = _json(ran)
    assert receipt_payload["status"] == "VERIFIED"
    assert receipt_payload["plan_id"] == "cli_flow"
    assert [a["status"] for a in receipt_payload["actions"]] == ["VERIFIED", "VERIFIED"]
    assert env.backend.opened_apps == ["notepad"]
    receipt_id = receipt_payload["receipt_id"]

    # Positional stored plan id also resolves to the Mission 15 path; the
    # terminal plan refuses a second run.
    again = _invoke(["computer", "run", "cli_flow", "--json"])
    assert again.exit_code == 1, again.output
    assert env.backend.opened_apps == ["notepad"]

    history = _invoke(["computer", "history", "--json"])
    assert history.exit_code == 0, history.output
    history_payload = _json(history)
    assert [p["plan_id"] for p in history_payload["plans"]] == ["cli_flow"]
    assert history_payload["plans"][0]["status"] == "VERIFIED"
    assert history_payload["receipts"][0]["receipt_id"] == receipt_id

    shown = _invoke(["computer", "receipt", receipt_id, "--json"])
    assert shown.exit_code == 0, shown.output
    assert _json(shown)["receipt_id"] == receipt_id
    latest = _invoke(["computer", "receipt", "--json"])
    assert latest.exit_code == 0, latest.output
    assert _json(latest)["receipt_id"] == receipt_id
    by_plan = _invoke(["computer", "receipt", "cli_flow", "--json"])
    assert by_plan.exit_code == 0, by_plan.output
    assert _json(by_plan)["receipt_id"] == receipt_id
    text_receipt = _invoke(["computer", "receipt", receipt_id])
    assert text_receipt.exit_code == 0
    assert receipt_id in text_receipt.output

    text_history = _invoke(["computer", "history"])
    assert text_history.exit_code == 0
    assert "cli_flow" in text_history.output


def test_plan_from_json_file_redacts_typed_text_everywhere_public(env):
    secret = "ordinary private phrase"
    plan_file = env.tmp_path / "plan.json"
    plan_file.write_text(
        json.dumps(
            {
                "goal": f"type '{secret}' into Name",
                "steps": [
                    {"type": "type_text", "target": "Name", "text": secret},
                    {"type": "observe"},
                ],
            }
        ),
        encoding="utf-8",
    )
    env.backend.active_field = "nameField"

    planned = _invoke(
        [
            "computer",
            "plan",
            "--plan-file",
            str(plan_file),
            "--plan-id",
            "cli_type",
            "--json",
        ]
    )
    assert planned.exit_code == 0, planned.output
    assert secret not in planned.stdout
    assert secret not in planned.output
    assert _json(planned)["status"] == "PLANNED"

    # Stored executable plan retains the ordinary input text internally.
    raw_plan = json.loads(
        (env.computer / "plans" / "cli_type.json").read_text(encoding="utf-8")
    )
    assert raw_plan["steps"][0]["params"]["text"] == secret

    ran = _invoke(["computer", "run", "--plan-id", "cli_type", "--json"])
    assert ran.exit_code == 0, ran.output
    assert secret not in ran.stdout
    receipt = _json(ran)
    assert receipt["status"] == "VERIFIED"
    assert env.backend.typed == [secret]

    history = _invoke(["computer", "history", "--json"])
    assert history.exit_code == 0, history.output
    assert secret not in history.stdout
    assert "[redacted-text]" in history.stdout

    text_plan = _invoke(
        [
            "computer",
            "plan",
            "--plan-file",
            str(plan_file),
            "--plan-id",
            "cli_type_text",
        ]
    )
    assert text_plan.exit_code == 0, text_plan.output
    assert secret not in text_plan.output

    # An inline JSON payload also works.
    inline = _invoke(
        [
            "computer",
            "plan",
            "--plan-file",
            json.dumps({"goal": "list windows", "steps": [{"type": "windows"}]}),
            "--plan-id",
            "cli_inline",
            "--json",
        ]
    )
    assert inline.exit_code == 0, inline.output
    assert _json(inline)["plan_id"] == "cli_inline"


def test_plan_file_missing_or_invalid_reports_error(env):
    missing = _invoke(["computer", "plan", "--plan-file", "{not json"])
    assert missing.exit_code == 1
    empty = _invoke(["computer", "plan"])
    assert empty.exit_code == 1


def test_run_plan_file_requires_approval_when_consequential(env):
    plan_file = env.tmp_path / "save.json"
    plan_file.write_text(
        json.dumps(
            {
                "goal": "click Save",
                "steps": [{"type": "click", "target": "Save"}],
            }
        ),
        encoding="utf-8",
    )
    refused = _invoke(
        [
            "computer",
            "run",
            "--plan-file",
            str(plan_file),
            "--plan-id",
            "cli_file_save",
            "--json",
        ]
    )
    assert refused.exit_code == 1, refused.output
    assert "AWAITING_APPROVAL" in refused.output
    assert env.backend.actions == []

    approved = _invoke(["computer", "approve", "cli_file_save", "--json"])
    assert approved.exit_code == 0, approved.output
    ran = _invoke(["computer", "run", "--plan-id", "cli_file_save", "--json"])
    assert ran.exit_code == 0, ran.output
    assert _json(ran)["status"] == "VERIFIED"


def test_run_plan_file_low_risk_runs_directly_and_plan_only_does_not(env):
    plan_file = env.tmp_path / "open.json"
    plan_file.write_text(
        json.dumps(
            {
                "goal": "open notepad",
                "steps": [{"type": "open_app", "target": "notepad"}],
            }
        ),
        encoding="utf-8",
    )
    only = _invoke(
        ["computer", "run", "--plan-file", str(plan_file), "--plan-only", "--json"]
    )
    assert only.exit_code == 0, only.output
    assert _json(only)["status"] == "PLANNED"
    assert env.backend.opened_apps == []

    ran = _invoke(["computer", "run", "--plan-file", str(plan_file), "--json"])
    assert ran.exit_code == 0, ran.output
    assert _json(ran)["status"] == "VERIFIED"
    assert env.backend.opened_apps == ["notepad"]


def test_non_verified_run_exits_nonzero(env):
    # Remove the state-change hook so the click cannot be verified.
    env.backend.on_click = None
    planned = _invoke(
        ["computer", "plan", "click Save", "--plan-id", "cli_unver", "--json"]
    )
    assert planned.exit_code == 0, planned.output
    assert _invoke(["computer", "approve", "cli_unver", "--json"]).exit_code == 0
    ran = _invoke(["computer", "run", "--plan-id", "cli_unver", "--json"])
    assert ran.exit_code == 1, ran.output
    payload = _json(ran)
    assert payload["status"] == "UNVERIFIED"
    assert payload["actions"][0]["status"] == "UNVERIFIED"
    text_ran = _invoke(["computer", "run", "cli_missing_plan"])
    assert text_ran.exit_code == 1


def test_blocked_plan_approve_and_run_refused(env):
    planned = _invoke(
        ["computer", "plan", "open cmd", "--plan-id", "cli_blocked", "--json"]
    )
    assert planned.exit_code == 0, planned.output
    payload = _json(planned)
    assert payload["status"] == "BLOCKED"
    assert payload["blocked_reasons"]

    approve = _invoke(["computer", "approve", "cli_blocked", "--json"])
    assert approve.exit_code == 1, approve.output
    assert "ComputerStateError" in approve.output
    run = _invoke(["computer", "run", "--plan-id", "cli_blocked", "--json"])
    assert run.exit_code == 1, run.output
    assert env.backend.actions == []


def test_approve_reject_and_cancel(env):
    _invoke(["computer", "plan", "click Save", "--plan-id", "cli_reject", "--json"])
    rejected = _invoke(
        ["computer", "approve", "cli_reject", "--reject", "--reason", "no", "--json"]
    )
    assert rejected.exit_code == 0, rejected.output
    payload = _json(rejected)
    assert payload["status"] == "CANCELLED"
    assert payload["approval"] is None
    assert "rejected" in payload["failure_reason"]
    run = _invoke(["computer", "run", "--plan-id", "cli_reject", "--json"])
    assert run.exit_code == 1
    assert env.backend.actions == []

    _invoke(["computer", "plan", "open notepad", "--plan-id", "cli_cancel", "--json"])
    cancelled = _invoke(
        ["computer", "cancel", "cli_cancel", "--reason", "operator stop", "--json"]
    )
    assert cancelled.exit_code == 0, cancelled.output
    assert _json(cancelled)["status"] == "CANCELLED"
    run_cancelled = _invoke(["computer", "run", "--plan-id", "cli_cancel", "--json"])
    assert run_cancelled.exit_code == 1
    assert env.backend.opened_apps == []

    missing = _invoke(["computer", "approve", "no_such_plan", "--json"])
    assert missing.exit_code == 1
    missing_cancel = _invoke(["computer", "cancel", "no_such_plan", "--json"])
    assert missing_cancel.exit_code == 1


def test_mission9_goal_run_path_is_unaffected(env):
    (env.tmp_path / "report.md").write_text("report body\n", encoding="utf-8")
    result = _invoke(
        [
            "computer",
            "run",
            "Jarvis, find the report I was working on.",
            "--plan-only",
            "--json",
        ]
    )
    assert result.exit_code == 0, result.output
    payload = _json(result)
    assert payload["steps"][0]["capability"] == "workspace.search"
    assert not (env.computer / "plans").exists()


def test_mission9_plan_only_flag_does_not_trigger_mission15_path_for_goal(env):
    result = _invoke(
        ["computer", "run", "Jarvis, find the report I was working on.", "--plan-only"]
    )
    assert result.exit_code == 0, result.output
    assert "workspace.search" in result.output
