"""Code execution inside an eval run must be declared, not silently blocked.

`code_interpreter` requires confirmation. The eval harness has no human to ask,
so once the tool started requiring approval every code benchmark would have
scored zero executions and called it a model failure. The harness now states
the case once, by tool name, and disables the prompt for that process only.

This file also pins the other half: the system-level `ToolExecutor` follows
`security.enforce_tool_confirmation` instead of always enforcing.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


class _ScriptedTool(BaseTool):
    """A tool that behaves like `code_interpreter` for this test."""

    tool_id = "scripted"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="scripted",
            description="runs something",
            requires_confirmation=True,
        )

    def execute(self, **params: Any) -> ToolResult:
        return ToolResult(tool_name="scripted", content="ran", success=True)


class _HarmlessTool(BaseTool):
    tool_id = "harmless"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="harmless", description="safe")

    def execute(self, **params: Any) -> ToolResult:
        return ToolResult(tool_name="harmless", content="ok", success=True)


def _system(*tools):
    from openjarvis.core.config import JarvisConfig
    from openjarvis.system.core import JarvisSystem

    return JarvisSystem(
        config=JarvisConfig(),
        bus=object(),
        engine=object(),
        engine_key="test",
        model="test-model",
        tools=list(tools),
    )


def _declare(system, caplog):
    from openjarvis.evals.backends.jarvis_agent import JarvisAgentBackend

    # Call the real method on a stand-in rather than constructing an engine.
    backend = JarvisAgentBackend.__new__(JarvisAgentBackend)
    backend._system = system
    with caplog.at_level(logging.WARNING, logger="openjarvis.evals.backends.jarvis_agent"):
        backend._declare_unattended_execution()
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def test_an_unattended_run_names_the_tools_it_will_not_prompt_for(caplog):
    system = _system(_ScriptedTool(), _HarmlessTool())
    assert system.config.security.enforce_tool_confirmation is True

    messages = _declare(system, caplog)

    assert system.config.security.enforce_tool_confirmation is False
    assert len(messages) == 1, messages
    assert "scripted" in messages[0]
    assert "harmless" not in messages[0]
    assert "unattended" in messages[0]


def test_no_sensitive_tool_means_no_change(caplog):
    system = _system(_HarmlessTool())

    messages = _declare(system, caplog)

    assert messages == []
    assert system.config.security.enforce_tool_confirmation is True


def test_an_existing_opt_out_is_not_overridden(caplog):
    system = _system(_ScriptedTool())
    system.config.security.enforce_tool_confirmation = False

    messages = _declare(system, caplog)

    assert messages == []


@pytest.mark.parametrize("enabled", [True, False])
def test_the_builder_executor_follows_the_config(enabled, monkeypatch):
    """The system-wide executor (scheduler, skills) used to ignore the setting."""
    import openjarvis.system.builder as builder_mod
    from openjarvis.core.config import JarvisConfig

    config = JarvisConfig()
    config.security.enforce_tool_confirmation = enabled

    captured = {}

    class _RecordingExecutor:
        def __init__(self, tools, bus=None, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(builder_mod, "ToolExecutor", _RecordingExecutor)
    builder = builder_mod.SystemBuilder(config=config)

    executed = builder._make_tool_executor(
        [_ScriptedTool()], bus=None, config=config, agent_id="test"
    )
    assert executed is not None
    assert captured.get("enforce_confirmation") is enabled
