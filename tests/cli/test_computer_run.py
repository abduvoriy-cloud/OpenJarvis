"""``jarvis computer run`` -- production entry point for bounded computer tasks.

All tests are offline and isolated: a temporary OPENJARVIS_HOME is provided by
the suite conftest, and audit/history databases are redirected to ``tmp_path``.
Workspace tools run against ``tmp_path``; desktop confirmation tests use a
fake tool and never touch the real desktop.
"""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

FIND_REPORT = "Jarvis, find the report I was working on."


def _config_for(tmp_path, **overrides) -> JarvisConfig:
    config = JarvisConfig()
    config.security.audit_log_path = str(tmp_path / "audit.db")
    config.security.allowed_dirs = []
    config.security.rate_limit_enabled = False
    config.history.db_path = str(tmp_path / "history.db")
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


def test_computer_run_help_has_no_auto_approve_flag():
    result = CliRunner().invoke(cli, ["computer", "run", "--help"])
    assert result.exit_code == 0, result.output
    text = result.output.lower()
    assert "--plan-only" in text
    assert "--non-interactive" in text
    assert "--yes" not in text
    assert "--auto-approve" not in text


def test_plan_only_for_workspace_goal_does_not_execute(tmp_path, monkeypatch):
    import openjarvis.cli.computer_cmd as computer_cmd

    config = _config_for(tmp_path)
    config.security.allowed_dirs = [str(tmp_path)]
    monkeypatch.setattr(computer_cmd, "load_config", lambda **_k: config)

    result = CliRunner().invoke(
        cli, ["computer", "run", FIND_REPORT, "--plan-only", "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert [step["capability"] for step in payload["steps"]] == [
        "workspace.search",
        "workspace.read",
    ]
    assert "workspace.search" in payload["available_capabilities"]
    assert not (tmp_path / "history.db").exists()


def test_workspace_task_runs_end_to_end_and_verifies(tmp_path, monkeypatch):
    import openjarvis.cli.computer_cmd as computer_cmd

    (tmp_path / "report_q3.md").write_text("Q3 revenue summary.\n", encoding="utf-8")
    config = _config_for(tmp_path)
    config.security.allowed_dirs = [str(tmp_path)]
    monkeypatch.setattr(computer_cmd, "load_config", lambda **_k: config)

    result = CliRunner().invoke(cli, ["computer", "run", FIND_REPORT, "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["state"] == "VERIFIED"
    assert payload["verified"] is True
    assert [step["capability"] for step in payload["steps"]] == [
        "workspace.search",
        "workspace.read",
    ]
    assert (tmp_path / "history.db").exists(), "receipts must persist to history.db"

    # The persisted receipts are visible through the read-only receipts surface.
    monkeypatch.setattr(computer_cmd, "get_config_dir", lambda: tmp_path)
    receipts_result = CliRunner().invoke(cli, ["computer", "receipts", "--json"])
    assert receipts_result.exit_code == 0, receipts_result.output
    receipts_payload = json.loads(receipts_result.stdout)
    assert receipts_payload["readonly"] is True
    assert receipts_payload["receipts"], "history.db must expose the run's receipts"


def test_workspace_task_without_allowed_dirs_fails_closed(tmp_path, monkeypatch):
    import openjarvis.cli.computer_cmd as computer_cmd

    (tmp_path / "report_q3.md").write_text("Q3 revenue summary.\n", encoding="utf-8")
    config = _config_for(tmp_path)  # allowed_dirs stays empty: deny all reads
    monkeypatch.setattr(computer_cmd, "load_config", lambda **_k: config)

    result = CliRunner().invoke(cli, ["computer", "run", FIND_REPORT, "--json"])
    assert result.exit_code == 1, result.output
    payload = json.loads(result.stdout)
    assert payload["state"] != "VERIFIED"
    assert payload["verified"] is False


def test_disabled_desktop_family_is_blocked_before_execution(tmp_path, monkeypatch):
    import openjarvis.cli.computer_cmd as computer_cmd

    config = _config_for(tmp_path)
    config.tools.desktop.enabled = False
    monkeypatch.setattr(computer_cmd, "load_config", lambda **_k: config)

    result = CliRunner().invoke(
        cli, ["computer", "run", "click the Submit button", "--json"]
    )
    assert result.exit_code == 1, result.output
    payload = json.loads(result.stdout)
    assert payload["state"] == "BLOCKED"
    assert payload["verified"] is False
    step = payload["steps"][0]
    assert step["state"] == "BLOCKED"
    assert "not available in this task's toolkit" in step["error"]


class _ConfirmingDesktopTool(BaseTool):
    tool_id = "desktop_click"

    def __init__(self) -> None:
        self.calls: list[dict] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="desktop_click",
            description="Confirmation-gated test tool.",
            parameters={"type": "object", "properties": {}},
            requires_confirmation=True,
        )

    def execute(self, **params):
        self.calls.append(dict(params))
        return ToolResult(
            tool_name="desktop_click",
            content="clicked",
            success=True,
        )


def test_confirmation_gated_step_is_denied_non_interactively(
    tmp_path, monkeypatch
):
    import openjarvis.cli.computer_cmd as computer_cmd

    fake = _ConfirmingDesktopTool()
    config = _config_for(tmp_path)
    config.tools.desktop.enabled = True
    monkeypatch.setattr(computer_cmd, "load_config", lambda **_k: config)
    monkeypatch.setattr(computer_cmd, "_build_computer_tools", lambda _cfg: [fake])

    result = CliRunner().invoke(
        cli,
        [
            "computer",
            "run",
            "click the Submit button",
            "--non-interactive",
            "--json",
        ],
    )
    assert result.exit_code == 1, result.output
    payload = json.loads(result.stdout)
    assert payload["state"] != "VERIFIED"
    assert fake.calls == [], "a denied confirmation must never execute the tool"


def test_confirmation_gated_step_runs_only_after_explicit_yes(
    tmp_path, monkeypatch
):
    import openjarvis.cli.computer_cmd as computer_cmd

    fake = _ConfirmingDesktopTool()
    config = _config_for(tmp_path)
    config.tools.desktop.enabled = True
    monkeypatch.setattr(computer_cmd, "load_config", lambda **_k: config)
    monkeypatch.setattr(computer_cmd, "_build_computer_tools", lambda _cfg: [fake])

    denied = CliRunner().invoke(
        cli,
        ["computer", "run", "click the Submit button", "--json"],
        input="n\n",
    )
    assert denied.exit_code == 1, denied.output
    assert fake.calls == []

    approved = CliRunner().invoke(
        cli,
        ["computer", "run", "click the Submit button", "--json"],
        input="y\n",
    )
    # The fake tool returns success without a trusted verifier, so the task
    # must not claim VERIFIED -- but the approved step body did run once.
    assert len(fake.calls) == 1
    payload = json.loads(approved.stdout)
    assert payload["verified"] is False


def test_build_tools_binds_browser_search_template(tmp_path):
    from openjarvis.agents.tool_resolver import ensure_registries_populated
    from openjarvis.cli.ask import _build_tools

    ensure_registries_populated()
    config = _config_for(tmp_path)
    config.tools.browser.enabled = True
    config.tools.browser.search_url_template = "https://search.example/?q={query}"
    tools = _build_tools(["browser_search"], config, None, "")
    assert len(tools) == 1
    assert tools[0].spec.name == "browser_search"
    assert (
        getattr(tools[0], "_search_url_template", "")
        == "https://search.example/?q={query}"
    )
