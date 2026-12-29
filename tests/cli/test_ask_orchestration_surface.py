"""What ``jarvis ask`` shows and what it returns for orchestrated runs.

The exit code is a contract: a script must be able to tell "the work finished"
from "something was left unresolved" without parsing prose. These tests pin
that contract at the CLI boundary, where a user actually sees it.
"""

from __future__ import annotations

import importlib
import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.core.registry import AgentRegistry

_ask_mod = importlib.import_module("openjarvis.cli.ask")


def _step(index, **overrides):
    step = {
        "step": {"step": index, "goal": f"goal {index}", "agent": "stub_agent"},
        "agent": "stub_agent",
        "model": "test-model",
        "verified_tools": 0,
        "failed_tools": 0,
        "unverified_tools": 0,
    }
    step.update(overrides)
    return step


def _metadata(*steps, verified=True, needs_attention=(), degraded=False):
    block = {
        "plan": {
            "source": "model",
            "steps": [{"step": i + 1, "goal": f"goal {i + 1}", "agent": "stub_agent"} for i in range(len(steps))],
        },
        "steps": list(steps),
        "verified": verified,
        "needs_attention": list(needs_attention),
        "conflicts": [],
        "parallel_groups": [],
        "unavailable_agents": {},
    }
    if degraded:
        block["degraded"] = True
    return {"orchestration": block}


class _ScriptedAgent(BaseAgent):
    """Returns whatever metadata the test wants, with one receipt or none."""

    agent_id = "stub_agent"
    metadata = _metadata(_step(1, verified_tools=1))

    def run(self, input, context=None, **kwargs):
        return AgentResult(content="answer text", turns=1, metadata=self.metadata)


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def setup():
    from openjarvis.agents.simple import SimpleAgent

    engine = _mock_engine()
    config = JarvisConfig()
    config.intelligence.default_model = "test-model"
    config.traces.enabled = False
    # Telemetry is disabled outright: the previous ``db_path = ""`` did not
    # disable it, it resolved to the current directory and rewrote its DACL.
    config.telemetry.enabled = False

    for name, cls in (("stub_agent", _ScriptedAgent), ("simple", SimpleAgent)):
        if not AgentRegistry.contains(name):
            AgentRegistry.register_value(name, cls)

    with (
        patch.object(_ask_mod, "load_config", return_value=config),
        patch.object(_ask_mod, "resolve_engine", return_value=("mock", engine)),
        patch.object(_ask_mod, "discover_engines", return_value=[("mock", engine)]),
        patch.object(_ask_mod, "discover_models", return_value={"mock": ["test-model"]}),
        patch.object(_ask_mod, "register_builtin_models"),
        patch.object(_ask_mod, "merge_discovered_models"),
    ):
        yield config


def _mock_engine():
    from unittest.mock import MagicMock

    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    engine.generate.return_value = {"content": "unused", "model": "test-model"}
    return engine


def _run(runner, *args):
    return runner.invoke(cli, ["ask", "--agent", "stub_agent", *args, "do it"])


def test_verified_run_reports_the_plan_and_receipts(setup, runner):
    _ScriptedAgent.metadata = _metadata(_step(1, verified_tools=2))
    result = _run(runner, "--no-stream")

    assert result.exit_code == 0, result.output
    assert "Execution plan (1 step, model)" in result.output
    assert "1. stub_agent @ test-model" in result.output
    assert "2 verified" in result.output
    assert "Evidence: tool calls verified (2 independent receipt(s))" in result.output
    # The grade is about tool calls, not the synthesised sentence.
    assert "final wording is the model's synthesis" in result.output


def test_tool_free_answer_is_graded_none_not_verified(setup, runner):
    _ScriptedAgent.metadata = _metadata(_step(1))
    result = _run(runner, "--no-stream")

    assert result.exit_code == 0, result.output
    assert "Evidence: none" in result.output
    assert "verified (0" not in result.output


def test_blocked_step_fails_the_command_and_is_called_blocked(setup, runner):
    _ScriptedAgent.metadata = _metadata(
        _step(2, blocked=True, error="step 1 did not succeed"),
        verified=False,
    )
    result = _run(runner, "--no-stream")

    assert result.exit_code == 1, result.output
    assert "blocked: step 1 did not succeed" in result.output
    assert "Unresolved: step 2 blocked: step 1 did not succeed" in result.stderr
    assert "failed" not in result.output.lower()


def test_cancelled_step_fails_the_command_and_is_called_cancelled(setup, runner):
    _ScriptedAgent.metadata = _metadata(
        _step(1, verified_tools=1),
        _step(2, agent="", cancelled=True, error="run cancelled"),
        verified=False,
    )
    result = _run(runner, "--no-stream")

    assert result.exit_code == 1, result.output
    assert "cancelled: run cancelled" in result.output
    assert "Unresolved: step 2 cancelled: run cancelled" in result.stderr
    assert "1 cancelled" in result.output
    assert "blocked" not in result.output.lower()
    assert "failed" not in result.output.lower()


def test_failed_tool_call_fails_the_command(setup, runner):
    _ScriptedAgent.metadata = _metadata(_step(1, failed_tools=1), verified=False)
    result = _run(runner, "--no-stream")

    assert result.exit_code == 1, result.output
    assert "Evidence: FAILED" in result.output
    assert "Unresolved: step 1 had 1 failed tool call(s)" in result.stderr


def test_unverified_only_work_still_exits_zero(setup, runner):
    # Completed work that simply lacks an independent check must not look like
    # a failed command, or the exit code becomes noise.
    _ScriptedAgent.metadata = _metadata(
        _step(1, unverified_tools=1),
        needs_attention=["step 1 ran 1 tool call(s) with no independent verification"],
    )
    result = _run(runner, "--no-stream")

    assert result.exit_code == 0, result.output
    assert "Evidence: unverified" in result.output
    assert "Needs attention:" in result.output
    assert "Unresolved:" not in result.stderr


def test_json_output_carries_the_same_orchestration_block(setup, runner):
    _ScriptedAgent.metadata = _metadata(_step(1, verified_tools=1))
    result = _run(runner, "--json", "--no-stream")

    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["content"] == "answer text"
    assert data["orchestration"]["tool_evidence"] == "verified"
    assert data["orchestration"]["steps"][0]["agent"] == "stub_agent"


def test_json_reports_the_model_that_actually_ran(setup, runner):
    _ScriptedAgent.metadata = _metadata(_step(1))
    result = _run(runner, "-m", "requested-only:1b", "--json", "--no-stream")

    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["model"] == "test-model"
    assert data["requested_model"] == "requested-only:1b"
    assert data["actual_models"] == ["test-model"]


def test_degraded_orchestration_is_unresolved(setup, runner):
    _ScriptedAgent.metadata = {"orchestration": {"degraded": True, "error": "boom"}}
    result = _run(runner, "--no-stream")

    assert result.exit_code == 1, result.output
    assert "planning degraded to a direct answer" in result.output
    assert "Unresolved: orchestration degraded to a direct answer" in result.stderr


def test_step_that_dropped_its_tool_fails_and_says_why(setup, runner):
    # Measured live: file_read was denied, the retry answered in prose, and the
    # run exited 0. The requested work did not happen, so it must not look like
    # success; the reason shown is the original tool failure.
    _ScriptedAgent.metadata = _metadata(
        _step(
            1,
            abandoned_tool=True,
            prior_failure="file_read: Access denied: no allowed directories are configured.",
        ),
        needs_attention=["step 1 recovered without using a tool"],
    )
    result = _run(runner, "--no-stream")

    assert result.exit_code == 1, result.output
    assert "recovered WITHOUT the tool" in result.output
    assert "1 step(s) dropped their tool" in result.output
    assert "Unresolved: step 1 abandoned its tool" in result.stderr


def test_dependent_plan_shows_what_each_step_waited_for(setup, runner):
    _ScriptedAgent.metadata = {
        "orchestration": {
            "verified": True,
            "needs_attention": [],
            "plan": {
                "source": "model",
                "steps": [
                    {"step": 1, "goal": "compute", "agent": "stub_agent", "depends_on": []},
                    {"step": 2, "goal": "use it", "agent": "stub_agent", "depends_on": [1]},
                ],
            },
            "steps": [_step(1, verified_tools=1), _step(2, verified_tools=1)],
        }
    }
    result = _run(runner, "--no-stream")

    assert result.exit_code == 0, result.output
    assert "2. stub_agent @ test-model (after step 1)" in result.output


def test_a_withheld_synthesis_is_reported_and_names_both_values(setup, runner):
    metadata = _metadata(_step(1, verified_tools=2))
    metadata["orchestration"]["synthesis"] = {
        "checked": True,
        "consistent": False,
        "conflicts": ["14,208"],
        "verified_values": ["1776", "3552"],
        "withheld": True,
    }
    _ScriptedAgent.metadata = metadata
    result = _run(runner, "--no-stream")

    # The delivered answer is built from verified values, so the command
    # resolves; the model's rejected sentence is still named.
    assert result.exit_code == 0, result.output
    assert "Synthesis: model text withheld" in result.output
    assert "14,208" in result.output
    assert "1776, 3552" in result.output


def test_an_unwithheld_synthesis_conflict_fails_the_command(setup, runner):
    metadata = _metadata(_step(1, verified_tools=2))
    metadata["orchestration"]["synthesis"] = {
        "checked": True,
        "consistent": False,
        "conflicts": ["14,208"],
        "verified_values": ["1776", "3552"],
    }
    _ScriptedAgent.metadata = metadata
    result = _run(runner, "--no-stream")

    assert result.exit_code == 1, result.output
    assert "Synthesis: CONFLICT" in result.output
    assert "Unresolved: the final answer states 14,208" in result.stderr


def test_a_consistent_synthesis_is_reported_as_checked(setup, runner):
    metadata = _metadata(_step(1, verified_tools=2))
    metadata["orchestration"]["synthesis"] = {
        "checked": True,
        "consistent": True,
        "conflicts": [],
        "verified_values": ["3552"],
    }
    _ScriptedAgent.metadata = metadata
    result = _run(runner, "--no-stream")

    assert result.exit_code == 0, result.output
    assert "Synthesis: the answer's numbers match the verified tool results" in result.output
