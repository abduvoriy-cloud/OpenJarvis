"""JarvisAgent integration tests: the unified single interface."""

from __future__ import annotations

import json

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import Message, Role
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities


class ScriptedEngine:
    engine_id = "ollama"

    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = 0
        self.messages = []

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        self.calls += 1
        self.messages.append(list(messages))
        return {"content": self.contents.pop(0) if self.contents else "ok"}


@pytest.fixture(autouse=True)
def _fixed_candidates(monkeypatch):
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(
                model_id="qwen3.5:2b",
                engine_key="ollama",
                local=True,
                parameter_count_b=2.0,
                context_length=131072,
                supports_tools=True,
                source="test",
            )
        ],
    )


def test_jarvis_agent_is_registered():
    import importlib

    import openjarvis.agents  # noqa: F401
    import openjarvis.agents.jarvis as jarvis_module

    # tests/conftest.py clears AgentRegistry before every test, so re-execute
    # the registration the production import path performs.
    importlib.reload(jarvis_module)

    assert AgentRegistry.contains("jarvis")
    assert AgentRegistry.get("jarvis").__name__ == "JarvisAgent"


def test_jarvis_agent_plans_and_dispatches_to_a_specialist():
    @AgentRegistry.register("jarvis_test_specialist")
    class _Specialist(BaseAgent):
        agent_id = "jarvis_test_specialist"

        def run(self, input, context=None, **kwargs):
            return AgentResult(content="specialist output")

    from openjarvis.agents.jarvis import JarvisAgent

    plan = json.dumps(
        {"steps": [{"goal": "do the thing", "agent": "jarvis_test_specialist", "kind": "general"}]}
    )
    engine = ScriptedEngine([plan, "single-step answer"])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("do the thing")
    assert result.content == "specialist output"
    metadata = result.metadata["orchestration"]
    assert metadata["plan"]["source"] == "model"
    assert metadata["steps"][0]["agent"] == "jarvis_test_specialist"
    assert metadata["verified"] is True


def test_jarvis_agent_degrades_to_a_direct_answer_instead_of_failing(monkeypatch):
    from openjarvis.agents.jarvis import JarvisAgent

    def explode(self, goal, *, history=(), **kwargs):
        raise RuntimeError("planner stack down")

    monkeypatch.setattr(
        "openjarvis.orchestration.coordinator.OrchestrationCoordinator.run", explode
    )
    engine = ScriptedEngine(["direct answer"])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("hello")
    assert result.content == "direct answer"
    assert result.metadata["orchestration"]["degraded"] is True
    assert "planner stack down" in result.metadata["orchestration"]["error"]


def test_jarvis_agent_reports_needs_attention_in_metadata():
    @AgentRegistry.register("jarvis_test_failing")
    class _Failing(BaseAgent):
        agent_id = "jarvis_test_failing"

        def run(self, input, context=None, **kwargs):
            raise RuntimeError("cannot comply")

    from openjarvis.agents.jarvis import JarvisAgent

    plan = json.dumps({"steps": [{"goal": "fail", "agent": "jarvis_test_failing"}]})
    engine = ScriptedEngine([plan, "done"])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("fail please")
    metadata = result.metadata["orchestration"]
    assert metadata["verified"] is False
    assert metadata["needs_attention"]


def test_jarvis_agent_no_context_skips_all_memory_providers(monkeypatch):
    from types import SimpleNamespace

    from openjarvis.agents._stubs import AgentContext
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.orchestration.memory_context import StepMemoryProvider

    @AgentRegistry.register("jarvis_no_context_specialist")
    class _Specialist(BaseAgent):
        agent_id = "jarvis_no_context_specialist"

        def run(self, input, context=None, **kwargs):
            return AgentResult(content="answer without memory")

    def forbidden(*args, **kwargs):
        raise AssertionError("--no-context must not create a memory provider")

    monkeypatch.setattr(StepMemoryProvider, "from_config", forbidden)
    engine = ScriptedEngine(
        [
            json.dumps(
                {
                    "steps": [
                        {
                            "goal": "answer",
                            "agent": "jarvis_no_context_specialist",
                        }
                    ]
                }
            )
        ]
    )
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[], config=SimpleNamespace())
    context = AgentContext(
        memory_results=["PRIVATE_MEMORY_SENTINEL"],
        request_memory=SimpleNamespace(
            project="private-project",
            message=Message(
                role=Role.SYSTEM,
                content="PRIVATE_MEMORY_SENTINEL",
                metadata={"memory_context": True},
            ),
        ),
        memory_context_enabled=False,
    )
    context.conversation.add(
        Message(
            role=Role.SYSTEM,
            content="ATTACHED_MEMORY_SENTINEL",
            metadata={"memory_context": True},
        )
    )

    result = agent.run("hello", context=context)

    assert result.content == "answer without memory"
    assert result.metadata["orchestration"]["steps"][0]["memory"] == {}
    assert "PRIVATE_MEMORY_SENTINEL" not in json.dumps(result.metadata)
    assert all(
        "ATTACHED_MEMORY_SENTINEL" not in message.content
        for messages in engine.messages
        for message in messages
    )
