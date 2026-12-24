"""``security.enforce_tool_confirmation`` used to be read by nothing.

The setting is documented as controlling whether a tool that declares
``requires_confirmation`` has to be approved. Before this, it was declared,
serialised and asserted in a config test, but no code path consulted it: the
executor always demanded a callback. Now ``ToolExecutor`` takes it explicitly,
``BaseAgent`` resolves it from config, and turning it off runs the tool while
leaving a log line behind.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec


class _DangerousTool(BaseTool):
    tool_id = "dangerous"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="dangerous",
            description="A dangerous tool.",
            requires_confirmation=True,
        )

    def execute(self, **params: Any) -> ToolResult:
        return ToolResult(tool_name="dangerous", content="executed!", success=True)


def _call() -> ToolCall:
    return ToolCall(id="1", name="dangerous", arguments="{}")


def test_the_default_still_demands_confirmation():
    result = ToolExecutor([_DangerousTool()]).execute(_call())

    assert result.success is False
    assert "requires confirmation" in result.content


def test_disabling_enforcement_runs_the_tool_without_a_callback():
    executor = ToolExecutor([_DangerousTool()], enforce_confirmation=False)

    result = executor.execute(_call())

    assert result.success is True
    assert result.content == "executed!"


def test_disabling_enforcement_is_logged_once(caplog):
    executor = ToolExecutor([_DangerousTool()], enforce_confirmation=False)

    with caplog.at_level(logging.WARNING, logger="openjarvis.tools._stubs"):
        executor.execute(_call())
        executor.execute(_call())
        executor.execute(_call())

    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING and "confirmation is disabled" in record.getMessage()
    ]
    assert len(warnings) == 1, warnings
    assert "dangerous" in warnings[0]


def test_a_callback_is_not_consulted_when_enforcement_is_off():
    asked: list[str] = []

    executor = ToolExecutor(
        [_DangerousTool()],
        interactive=True,
        confirm_callback=lambda prompt: asked.append(prompt) or False,
        enforce_confirmation=False,
    )

    result = executor.execute(_call())

    assert result.success is True
    assert asked == []


def test_enforcement_still_works_when_explicitly_enabled():
    executor = ToolExecutor(
        [_DangerousTool()],
        interactive=True,
        confirm_callback=lambda _prompt: False,
        enforce_confirmation=True,
    )

    result = executor.execute(_call())

    assert result.success is False
    assert "denied by user" in result.content


@pytest.fixture
def _registered_agent():
    import openjarvis.agents  # noqa: F401
    from openjarvis.agents.native_react import NativeReActAgent
    from openjarvis.core.registry import AgentRegistry

    for name, cls in (("simple", None), ("react", NativeReActAgent)):
        if cls is not None and not AgentRegistry.contains(name):
            AgentRegistry.register_value(name, cls)
    yield


def test_base_agent_takes_the_setting_from_config(monkeypatch, _registered_agent):
    """No constructor change was needed in the eight agent subclasses."""
    from openjarvis.agents.native_react import NativeReActAgent
    from openjarvis.core.config import JarvisConfig

    config = JarvisConfig()
    config.security.enforce_tool_confirmation = False
    monkeypatch.setattr("openjarvis.core.config.load_config", lambda: config)

    agent = NativeReActAgent(engine=object(), model="m", tools=[_DangerousTool()])

    assert agent._executor._enforce_confirmation is False
    # And the switch reaches the executor's actual decision, not just the flag.
    result = agent._executor.execute(_call())
    assert result.success is True


def test_base_agent_defaults_to_enforcing(monkeypatch, _registered_agent):
    from openjarvis.agents.native_react import NativeReActAgent
    from openjarvis.core.config import JarvisConfig

    config = JarvisConfig()
    monkeypatch.setattr("openjarvis.core.config.load_config", lambda: config)

    agent = NativeReActAgent(engine=object(), model="m", tools=[_DangerousTool()])

    assert agent._executor._enforce_confirmation is True


def test_a_broken_config_does_not_disable_enforcement(monkeypatch, _registered_agent):
    """Fail closed: if config cannot be read, keep asking for confirmation."""
    from openjarvis.agents.native_react import NativeReActAgent

    def _boom():
        raise RuntimeError("config unreadable")

    monkeypatch.setattr("openjarvis.core.config.load_config", _boom)

    agent = NativeReActAgent(engine=object(), model="m", tools=[_DangerousTool()])

    assert agent._executor._enforce_confirmation is True
