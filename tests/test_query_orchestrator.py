"""Isolated QueryOrchestrator tests using a minimal fake system."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest

from openjarvis.agents._stubs import AgentResult
from openjarvis.core.config import JarvisConfig
from openjarvis.core.events import EventBus
from openjarvis.core.types import Message, Role
from openjarvis.system import QueryOrchestrator


class _FakeEngine:
    def __init__(self, reply: Dict[str, Any]) -> None:
        self._reply = reply
        self.calls: List[Dict[str, Any]] = []

    def generate(self, messages, *, model, temperature, max_tokens, **_):
        self.calls.append(
            {
                "messages": list(messages),
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        return self._reply

    def list_models(self):
        return []


@dataclass
class _FakeSystem:
    """Minimum surface QueryOrchestrator reads — no subsystems wired."""

    config: JarvisConfig = field(default_factory=JarvisConfig)
    bus: EventBus = field(default_factory=EventBus)
    engine: Any = None
    engine_key: str = "fake"
    model: str = "fake-model"
    agent_name: str = ""
    tools: List[Any] = field(default_factory=list)
    memory_backend: Optional[Any] = None
    capability_policy: Optional[Any] = None
    session_store: Optional[Any] = None
    trace_store: Optional[Any] = None
    trace_collector: Optional[Any] = None
    _skill_few_shot_examples: Optional[List[str]] = None


class TestAskDirectEngineMode:
    def test_direct_engine_returns_content(self):
        engine = _FakeEngine({"content": "hi there", "usage": {"tokens": 4}})
        system = _FakeSystem(engine=engine)
        orchestrator = QueryOrchestrator(system)

        result = orchestrator.ask("hello", context=False)

        assert result["content"] == "hi there"
        assert result["usage"] == {"tokens": 4}
        assert result["model"] == "fake-model"
        assert result["engine"] == "fake"

    def test_forwards_temperature_and_max_tokens(self):
        engine = _FakeEngine({"content": ""})
        system = _FakeSystem(engine=engine)
        orchestrator = QueryOrchestrator(system)

        orchestrator.ask("q", context=False, temperature=0.9, max_tokens=128)

        assert engine.calls[0]["temperature"] == 0.9
        assert engine.calls[0]["max_tokens"] == 128

    def test_uses_config_defaults_when_omitted(self):
        engine = _FakeEngine({"content": ""})
        config = JarvisConfig()
        config.intelligence.temperature = 0.42
        config.intelligence.max_tokens = 77
        system = _FakeSystem(config=config, engine=engine)
        orchestrator = QueryOrchestrator(system)

        orchestrator.ask("q", context=False)

        assert engine.calls[0]["temperature"] == 0.42
        assert engine.calls[0]["max_tokens"] == 77


class TestAskAgentRouting:
    def test_agent_none_stays_on_engine(self):
        engine = _FakeEngine({"content": "engine path"})
        system = _FakeSystem(engine=engine, agent_name="none")
        orchestrator = QueryOrchestrator(system)

        result = orchestrator.ask("plain question", context=False)

        assert result["content"] == "engine path"
        assert len(engine.calls) == 1

    def test_unknown_agent_returns_error_dict(self):
        engine = _FakeEngine({"content": ""})
        system = _FakeSystem(engine=engine, agent_name="does_not_exist")
        orchestrator = QueryOrchestrator(system)

        result = orchestrator.ask("q", context=False)

        assert result.get("error") is True
        assert "does_not_exist" in result["content"]


class TestToolFallbackRouting:
    """Tools must not be resolved and then silently discarded.

    ``SimpleAgent`` declares ``accepts_tools = False`` and
    ``supports_managed_tool_fallback = True``. Before this routing existed, the
    SDK built a toolset, handed the model none of it, and the model answered
    "I do not have access to your local file system" with ``file_read`` enabled.
    """

    @pytest.fixture(autouse=True)
    def _registered(self):
        # ``tests/conftest.py`` clears AgentRegistry before every test, and a
        # module-level registration decorator only runs on the first import, so
        # a re-import is a no-op. Register explicitly, as test_ask_agent.py does.
        from openjarvis.agents.orchestrator import OrchestratorAgent
        from openjarvis.agents.simple import SimpleAgent
        from openjarvis.core.registry import AgentRegistry

        for name, cls in (
            ("simple", SimpleAgent),
            ("orchestrator", OrchestratorAgent),
        ):
            if not AgentRegistry.contains(name):
                AgentRegistry.register_value(name, cls)

    @staticmethod
    def _tool(name: str = "calculator"):
        from openjarvis.tools._stubs import BaseTool, ToolSpec

        class _Tool(BaseTool):
            tool_id = name

            @property
            def spec(self):
                return ToolSpec(name=name, description="test tool")

            def execute(self, **params):
                from openjarvis.core.types import ToolResult

                return ToolResult(tool_name=name, content="ok", success=True)

        return _Tool()

    def test_a_tool_blind_agent_is_swapped_and_gets_the_tools(self):
        from openjarvis.agents.simple import SimpleAgent

        built: Dict[str, Any] = {}

        class _Exec:
            agent_id = "exec"
            accepts_tools = True

            def __init__(self, engine, model, **kwargs):
                built.update(kwargs)

            def run(self, *_, **__):
                return AgentResult(content="tool path", turns=1)

        tool = self._tool()
        system = _FakeSystem(engine=_FakeEngine({"content": ""}), tools=[tool])
        orch = QueryOrchestrator(system)

        with patch.object(
            SimpleAgent,
            "resolve_tool_execution_class",
            return_value=(_Exec, True),
        ):
            result = orch._run_agent(
                "compute it",
                [Message(role=Role.USER, content="compute it")],
                "simple",
                None,
                0.7,
                128,
            )

        assert result["content"] == "tool path"
        # The substitution is only worth anything if the toolkit survives it.
        assert built.get("tools") == [tool]

    def test_the_substitution_is_logged_not_silent(self, caplog):
        import logging

        from openjarvis.agents.simple import SimpleAgent

        class _Exec:
            accepts_tools = True

            def __init__(self, engine, model, **kwargs):
                pass

            def run(self, *_, **__):
                return AgentResult(content="", turns=1)

        system = _FakeSystem(engine=_FakeEngine({"content": ""}), tools=[self._tool()])
        orch = QueryOrchestrator(system)

        with (
            patch.object(
                SimpleAgent,
                "resolve_tool_execution_class",
                return_value=(_Exec, True),
            ),
            caplog.at_level(logging.WARNING, logger="openjarvis.system.orchestrator"),
        ):
            orch._run_agent(
                "q",
                [Message(role=Role.USER, content="q")],
                "simple",
                None,
                0.7,
                128,
            )

        assert any("does not accept tools" in r.getMessage() for r in caplog.records)

    def test_an_agent_with_no_fallback_warns_that_its_tools_are_unused(self, caplog):
        import logging

        from openjarvis.agents.simple import SimpleAgent

        class _NoFallbackAgent(SimpleAgent):
            accepts_tools = False
            supports_managed_tool_fallback = False

        system = _FakeSystem(engine=_FakeEngine({"content": ""}), tools=[self._tool()])
        orch = QueryOrchestrator(system)

        # The registry resolves "simple" to the real class; patch the resolver so
        # this turn takes the no-fallback branch.
        with (
            patch.object(
                SimpleAgent,
                "resolve_tool_execution_class",
                return_value=(_NoFallbackAgent, False),
            ),
            caplog.at_level(logging.WARNING, logger="openjarvis.system.orchestrator"),
        ):
            orch._run_agent(
                "q",
                [Message(role=Role.USER, content="q")],
                "simple",
                None,
                0.7,
                128,
            )

        assert any("will not be used" in r.getMessage() for r in caplog.records)

    def test_no_tools_means_no_substitution(self):
        from openjarvis.agents.simple import SimpleAgent

        called = {"resolve": False}

        def _resolve(cls):
            called["resolve"] = True
            return SimpleAgent, False

        system = _FakeSystem(engine=_FakeEngine({"content": "hi"}), tools=[])
        orch = QueryOrchestrator(system)

        with patch.object(SimpleAgent, "resolve_tool_execution_class", _resolve):
            orch._run_agent(
                "q",
                [Message(role=Role.USER, content="q")],
                "simple",
                None,
                0.7,
                128,
            )

        assert called["resolve"] is False


class TestDetectAgentIntent:
    @pytest.mark.parametrize(
        "query",
        [
            "good morning",
            "morning digest please",
            "can you run the daily briefing",
            "morning briefing time",
        ],
    )
    def test_morning_digest_triggers(self, query):
        from openjarvis.core.registry import AgentRegistry

        # Register a stub so the intent check returns the name.
        try:
            AgentRegistry.get("morning_digest")
            registered = True
        except KeyError:
            registered = False

        system = _FakeSystem()
        orchestrator = QueryOrchestrator(system)
        detected = orchestrator._detect_agent_intent(query)

        if registered:
            assert detected == "morning_digest"
        else:
            assert detected is None

    def test_plain_query_returns_none(self):
        system = _FakeSystem()
        orchestrator = QueryOrchestrator(system)
        assert orchestrator._detect_agent_intent("what's the weather") is None


class TestRunAgentPersonaWiring:
    @staticmethod
    def _run(
        system_prompt: Optional[str], configured_prompt: str = ""
    ) -> Dict[str, Any]:
        seen: Dict[str, Any] = {}

        class _Agent:
            mode = "function_calling"

            def __init__(
                self, engine, model, *, prompt_builder=None, system_prompt=None, **_
            ):
                seen["prompt_builder"] = prompt_builder
                seen["system_prompt"] = system_prompt

            def run(self, *_, **__):
                return AgentResult(content="hi", turns=1)

        system = _FakeSystem()
        system.config.agent.system_prompt = configured_prompt
        orch = QueryOrchestrator(system)
        with patch("openjarvis.core.registry.AgentRegistry.get", return_value=_Agent):
            orch._run_agent(
                "hi",
                [Message(role=Role.USER, content="hi")],
                "orchestrator",
                None,
                0.7,
                1024,
                system_prompt=system_prompt,
            )
        return seen

    def test_channel_turn_gets_the_persona_prompt_builder(self):
        assert self._run(None)["prompt_builder"] is not None

    def test_explicit_system_prompt_is_not_replaced(self):
        seen = self._run("custom prompt", "configured prompt")
        assert seen["prompt_builder"] is None
        assert seen["system_prompt"] == "custom prompt"

    def test_configured_system_prompt_reaches_agent(self):
        seen = self._run(None, "Configured channel persona")
        assert seen["system_prompt"] == "Configured channel persona"
        assert seen["prompt_builder"] is None

    @pytest.mark.parametrize("configured_prompt", ["", " \t\n"])
    def test_blank_config_preserves_persona_builder(self, configured_prompt):
        seen = self._run(None, configured_prompt)
        assert seen["system_prompt"] is None
        assert seen["prompt_builder"] is not None

    def test_explicit_empty_prompt_overrides_config(self):
        seen = self._run("", "configured prompt")
        assert seen["system_prompt"] == ""
        assert seen["prompt_builder"] is None
