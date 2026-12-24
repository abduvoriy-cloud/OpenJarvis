"""End-to-end skill CLI execution and security regressions."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.core.events import EventBus, EventType
from openjarvis.core.types import (
    SkillStepOutcome,
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.skills.executor import SkillResult


def write_skill(root: Path, name: str, steps: list[dict]) -> None:
    folder = root / name
    folder.mkdir()
    lines = [f'[skill]\nname = "{name}"\nversion = "1.0.0"\n']
    for step in steps:
        lines.append("[[skill.steps]]")
        lines.extend(f"{key} = {json.dumps(value)}" for key, value in step.items())
    (folder / "skill.toml").write_text("\n".join(lines))


@pytest.fixture
def skill_cli(tmp_path):
    from openjarvis.core.registry import ToolRegistry
    from openjarvis.tools.calculator import CalculatorTool
    from openjarvis.tools.shell_exec import ShellExecTool

    ToolRegistry.register_value("calculator", CalculatorTool)
    ToolRegistry.register_value("shell_exec", ShellExecTool)
    cfg = JarvisConfig()
    cfg.security.audit_log_path = str(tmp_path / "audit.db")
    cfg.security.capabilities.enabled = True
    cfg.security.capabilities.default_deny = True
    cfg.security.rate_limit_enabled = False
    cfg.learning.skills.overlay_dir = str(tmp_path / "overlays")
    bus = EventBus(record_history=True)
    with (
        patch("openjarvis.cli.skill_cmd._get_skill_paths", return_value=[tmp_path]),
        patch("openjarvis.cli.skill_cmd.load_config", return_value=cfg),
        patch("openjarvis.core.config.load_config", return_value=cfg),
        patch("openjarvis.cli.skill_cmd.EventBus", return_value=bus),
    ):
        yield tmp_path, cfg, bus


def test_executes_real_registered_tool_and_nested_skill(skill_cli):
    root, _, bus = skill_cli
    write_skill(
        root,
        "child",
        [
            {
                "tool_name": "calculator",
                "arguments_template": '{"expression": "{value} + 2"}',
                "output_key": "answer",
            }
        ],
    )
    write_skill(
        root,
        "parent",
        [{"skill_name": "child", "arguments_template": '{"value": "{value}"}'}],
    )
    result = CliRunner().invoke(cli, ["skill", "run", "parent", "-a", "value=3"])
    assert result.exit_code == 0, result.output
    assert "Skill execution: Success" in result.output
    # The skill as a whole still makes no claim: a skill is a sequence, and
    # nothing verifies the *composition*. The tool inside it is now genuinely
    # checked, which is the important part.
    assert "Skill verification: not_verified" in result.output
    assert (
        "Step 1 (child): execution=success; verification=not_verified"
        in result.output
    )
    assert (
        "Step 1 (calculator): execution=success; verification=verified"
        in result.output
    )
    assert "\n5\n" not in result.output
    calls = [
        event for event in bus.history if event.event_type == EventType.TOOL_CALL_START
    ]
    assert len(calls) == 1
    assert calls[0].data["agent"] == "skill:cli"


@pytest.mark.parametrize("nested", [False, True])
def test_prose_skill_is_not_reported_as_success(skill_cli, nested):
    root, _, _ = skill_cli
    folder = root / "prose"
    folder.mkdir()
    (folder / "SKILL.md").write_text(
        "---\nname: prose\ndescription: Instructions\n---\nRead this."
    )
    name = "prose"
    if nested:
        write_skill(root, "parent", [{"skill_name": "prose"}])
        name = "parent"
    result = CliRunner().invoke(cli, ["skill", "run", name])
    assert result.exit_code != 0
    assert "no executable steps" in result.output
    assert "Success" not in result.output


def test_respects_configured_tool_selection(skill_cli):
    root, cfg, _ = skill_cli
    cfg.tools.enabled = "think"
    write_skill(
        root,
        "calc",
        [{"tool_name": "calculator", "arguments_template": '{"expression": "2+2"}'}],
    )
    result = CliRunner().invoke(cli, ["skill", "run", "calc"])
    assert result.exit_code != 0
    assert "disabled tools: calculator" in result.output


def test_default_deny_blocks_real_shell_before_dispatch(skill_cli):
    root, cfg, bus = skill_cli
    write_skill(
        root,
        "shell",
        [
            {
                "tool_name": "shell_exec",
                "arguments_template": '{"command": "echo blocked"}',
            }
        ],
    )
    with patch("openjarvis.tools.shell_exec.ShellExecTool.execute") as execute:
        result = CliRunner().invoke(cli, ["skill", "run", "shell"], input="y\n")
    assert result.exit_code != 0
    assert "Skill execution: Failed" in result.output
    assert "Step 1 (shell_exec): execution=failed" in result.output
    execute.assert_not_called()
    denied = [
        event
        for event in bus.history
        if event.event_type == EventType.CAPABILITY_DENIED
    ]
    assert denied[0].data["agent_id"] == "skill:cli"
    with sqlite3.connect(cfg.security.audit_log_path) as db:
        previews = db.execute("SELECT content_preview FROM security_events").fetchall()
    assert any("agent=skill:cli" in row[0] for row in previews)


@pytest.mark.parametrize("answer, expected_calls", [("y", 1), ("n", 0)])
def test_granted_shell_still_requires_user_confirmation(
    skill_cli, answer, expected_calls
):
    root, cfg, _ = skill_cli
    policy = root / "policy.json"
    policy.write_text(
        json.dumps(
            {
                "agents": [
                    {
                        "agent_id": "skill:cli",
                        "grants": [{"capability": "code:execute"}],
                    }
                ]
            }
        )
    )
    cfg.security.capabilities.policy_path = str(policy)
    write_skill(
        root,
        "shell",
        [
            {
                "tool_name": "shell_exec",
                "arguments_template": '{"command": "echo allowed"}',
            }
        ],
    )
    with patch(
        "openjarvis.tools.shell_exec.ShellExecTool.execute",
        return_value=ToolResult(
            tool_name="shell_exec",
            content="STEP_RAN",
            success=True,
        ),
    ) as execute:
        result = CliRunner().invoke(cli, ["skill", "run", "shell"], input=answer + "\n")
    assert execute.call_count == expected_calls
    assert "Allow execution" in result.output
    assert (result.exit_code == 0) is bool(expected_calls), result.output
    assert "STEP_RAN" not in result.output


@pytest.mark.parametrize(
    ("verification_status", "evidence"),
    [
        (
            VerificationStatus.VERIFIED,
            {"content_read_back_matched": True},
        ),
        (
            VerificationStatus.NOT_VERIFIED,
            {"completed": True},
        ),
        (
            VerificationStatus.VERIFICATION_FAILED,
            {"content_read_back_matched": False},
        ),
    ],
)
def test_skill_run_reports_step_verification_separately(
    skill_cli,
    verification_status,
    evidence,
):
    """An unprovenanced step cannot report *success*, but may report failure.

    ``verification_status`` above is what the (forged) result *claims*. The
    receipt resolver ignores affirmative claims, so ``verified`` must print
    ``not_verified``. A negative claim is a downgrade, not an escalation, and
    is preserved — hiding it would conceal a real failure. Raw verifier ids and
    evidence must never reach the output either way. A genuine executor-minted
    receipt is exercised by ``test_skill_run_reports_receipt_backed_verification``
    below.
    """
    root, _, _ = skill_cli
    write_skill(
        root,
        "report",
        [
            {
                "tool_name": "calculator",
                "arguments_template": '{"expression": "1+1"}',
            }
        ],
    )
    step_result = ToolResult(
        tool_name="calculator",
        content="PRIVATE_STEP_CONTENT",
        success=True,
        verification=VerificationResult(
            status=verification_status,
            verifier="private verifier",
            evidence=evidence,
        ),
    )
    skill_result = SkillResult(
        skill_name="report",
        success=True,
        step_results=[step_result],
    )
    with patch(
        "openjarvis.skills.manager.SkillManager.execute",
        return_value=skill_result,
    ):
        result = CliRunner().invoke(cli, ["skill", "run", "report"])

    expected = (
        "verification_failed"
        if verification_status is VerificationStatus.VERIFICATION_FAILED
        else "not_verified"
    )
    assert result.exit_code == 0, result.output
    assert "Skill execution: Success" in result.output
    assert "Skill verification: not_verified" in result.output
    assert (
        f"Step 1 (calculator): execution=success; verification={expected}"
    ) in result.output
    assert "PRIVATE_STEP_CONTENT" not in result.output
    assert "private verifier" not in result.output
    assert "completed" not in result.output


def test_skill_run_execution_failure_is_not_reported_verified(skill_cli):
    root, _, _ = skill_cli
    write_skill(
        root,
        "report_failure",
        [
            {
                "tool_name": "calculator",
                "arguments_template": '{"expression": "1+1"}',
            }
        ],
    )
    skill_result = SkillResult(
        skill_name="report_failure",
        success=False,
        step_results=[
            ToolResult(
                tool_name="calculator",
                content="PRIVATE_FAILURE_CONTENT",
                success=False,
                verification=VerificationResult(
                    status=VerificationStatus.VERIFIED,
                    verifier="private verifier",
                    evidence={"completed": True},
                ),
            )
        ],
    )
    with patch(
        "openjarvis.skills.manager.SkillManager.execute",
        return_value=skill_result,
    ):
        result = CliRunner().invoke(cli, ["skill", "run", "report_failure"])

    assert result.exit_code != 0
    assert "Skill execution: Failed" in result.output
    assert "Skill verification: not_verified" in result.output
    assert (
        "Step 1 (calculator): execution=failed; verification=not_verified"
        in result.output
    )
    assert "PRIVATE_FAILURE_CONTENT" not in result.output


def test_skill_run_malformed_verification_fails_closed(skill_cli):
    root, _, _ = skill_cli
    write_skill(
        root,
        "malformed",
        [
            {
                "tool_name": "calculator",
                "arguments_template": '{"expression": "1+1"}',
            }
        ],
    )
    skill_result = SkillResult(
        skill_name="malformed",
        success=True,
        step_results=[
            ToolResult(
                tool_name="calculator",
                content="PRIVATE_CONTENT",
                success=True,
                verification=VerificationResult(
                    status="verified",
                    verifier=object(),
                    evidence={"secret": 123},
                ),
            )
        ],
    )
    with patch(
        "openjarvis.skills.manager.SkillManager.execute",
        return_value=skill_result,
    ):
        result = CliRunner().invoke(cli, ["skill", "run", "malformed"])

    assert result.exit_code == 0, result.output
    assert (
        "Step 1 (calculator): execution=success; verification=not_verified"
        in result.output
    )
    assert "PRIVATE_CONTENT" not in result.output


@pytest.mark.parametrize(
    "evidence",
    [
        {"content_read_back_matched": True},
        {"completed": True},
    ],
)
def test_skill_run_reports_nested_outcomes_without_raw_content(
    skill_cli,
    evidence,
):
    root, _, _ = skill_cli
    write_skill(
        root,
        "nested",
        [
            {
                "tool_name": "calculator",
                "arguments_template": '{"expression": "1+1"}',
            }
        ],
    )
    skill_result = SkillResult(
        skill_name="nested",
        success=True,
        step_results=[
            ToolResult(
                tool_name="nested-skill",
                content="PRIVATE_PARENT_CONTENT",
                success=True,
                skill_outcomes=[
                    SkillStepOutcome(
                        tool_name="calculator",
                        success=True,
                        verification_status=VerificationStatus.VERIFIED,
                        verifier="private verifier",
                        evidence=evidence,
                    )
                ],
            )
        ],
    )
    with patch(
        "openjarvis.skills.manager.SkillManager.execute",
        return_value=skill_result,
    ):
        result = CliRunner().invoke(cli, ["skill", "run", "nested"])

    assert result.exit_code == 0, result.output
    assert (
        "Step 1 (nested-skill): execution=success; verification=not_verified"
        in result.output
    )
    assert (
        "  Step 1 (calculator): execution=success; verification=not_verified"
        in result.output
    )
    assert "PRIVATE_PARENT_CONTENT" not in result.output
    assert "private verifier" not in result.output


def test_skill_run_prints_rich_markup_in_tool_name_literally(skill_cli):
    root, _, _ = skill_cli
    write_skill(
        root,
        "markup_name",
        [
            {
                "tool_name": "calculator",
                "arguments_template": '{"expression": "1+1"}',
            }
        ],
    )
    skill_result = SkillResult(
        skill_name="markup_name",
        success=True,
        step_results=[
            ToolResult(
                tool_name="[red]untrusted[/red]",
                content="PRIVATE_CONTENT",
                success=True,
            )
        ],
    )
    with patch(
        "openjarvis.skills.manager.SkillManager.execute",
        return_value=skill_result,
    ):
        result = CliRunner().invoke(cli, ["skill", "run", "markup_name"])

    assert result.exit_code == 0, result.output
    assert (
        "Step 1 ([red]untrusted[/red]): execution=success; "
        "verification=not_verified"
    ) in result.output
    assert "Step 1 (untrusted):" not in result.output


def test_rate_limit_applies_across_skill_steps(skill_cli):
    root, cfg, bus = skill_cli
    cfg.security.rate_limit_enabled = True
    cfg.security.rate_limit_rpm = 1
    cfg.security.rate_limit_burst = 1
    write_skill(
        root,
        "twice",
        [{"tool_name": "calculator", "arguments_template": '{"expression": "2+2"}'}]
        * 2,
    )
    result = CliRunner().invoke(cli, ["skill", "run", "twice"])
    assert result.exit_code != 0
    assert "Skill execution: Failed" in result.output
    assert "Step 2 (calculator): execution=failed" in result.output
    limited = [
        event for event in bus.history if event.event_type == EventType.RATE_LIMITED
    ]
    assert limited[0].data["agent_id"] == "skill:cli"


def test_policy_startup_failure_never_dispatches(skill_cli):
    root, cfg, _ = skill_cli
    cfg.security.capabilities.policy_path = str(root / "missing-policy.json")
    write_skill(
        root,
        "shell",
        [
            {
                "tool_name": "shell_exec",
                "arguments_template": '{"command": "echo blocked"}',
            }
        ],
    )
    with patch("openjarvis.tools.shell_exec.ShellExecTool.execute") as execute:
        result = CliRunner().invoke(cli, ["skill", "run", "shell"])
    assert result.exit_code != 0
    execute.assert_not_called()


@pytest.mark.parametrize("command", [["sync"], ["sources"], ["search", "x"]])
def test_no_sources_message_keeps_literal_toml_section(skill_cli, command):
    result = CliRunner().invoke(cli, ["skill", *command])
    assert "[skills.sources]" in result.output
