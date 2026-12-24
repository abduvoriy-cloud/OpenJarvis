"""Direct-chat fast path: a simple conversational turn skips planning."""

from __future__ import annotations

import importlib
import json

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.intelligence import pipeline as pipeline_module
from openjarvis.intelligence.model_health import get_default_registry
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities

CANDIDATE = ModelCapabilities(
    model_id="qwen3.5:2b",
    engine_key="ollama",
    local=True,
    parameter_count_b=2.0,
    context_length=131072,
    supports_tools=True,
    source="test",
)


class ScriptedEngine:
    engine_id = "ollama"

    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = 0
        self.models = []
        self.messages = []

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        self.calls += 1
        self.models.append(model)
        self.messages.append(list(messages))
        return {"content": self.contents.pop(0) if self.contents else "ok"}


@pytest.fixture(autouse=True)
def _fixed_candidates(monkeypatch):
    candidates = [CANDIDATE]
    monkeypatch.setattr(
        coordinator_module, "available_models", lambda engine, engine_key="": candidates
    )
    monkeypatch.setattr(
        pipeline_module, "available_models", lambda engine, engine_key="": candidates
    )
    get_default_registry().clear()
    yield
    get_default_registry().clear()


def _register_simple():
    from openjarvis.agents import simple as simple_module

    importlib.reload(simple_module)
    assert AgentRegistry.contains("simple")


def _register_specialist(name: str = "fast_path_specialist"):
    @AgentRegistry.register(name)
    class _Specialist(BaseAgent):
        agent_id = name

        def run(self, input, context=None, **kwargs):
            return AgentResult(content="specialist output")

    return name


def test_simple_chat_bypasses_planner_and_uses_one_direct_model_call():
    from openjarvis.agents.jarvis import JarvisAgent

    _register_simple()
    engine = ScriptedEngine(["Hello, I am here."])
    result = JarvisAgent(engine, "qwen3.5:2b", tools=[]).run("Hi Jarvis")

    assert result.content == "Hello, I am here."
    assert engine.calls == 1
    assert engine.models == ["qwen3.5:2b"]
    orchestration = result.metadata["orchestration"]
    assert orchestration["plan"]["source"] == "heuristic"
    assert "direct chat fast-path" in orchestration["plan"]["notes"]
    assert orchestration["steps"][0]["agent"] == "simple"
    assert orchestration["verified"] is True
    evidence = result.metadata["intelligence"]
    assert evidence["provenance"]["plan"] == "heuristic"
    assert evidence["understanding"]["intent"] == "chat"


def test_work_request_still_uses_the_model_planner():
    from openjarvis.agents.jarvis import JarvisAgent

    _register_simple()
    specialist = _register_specialist()
    plan = json.dumps(
        {"steps": [{"goal": "open the browser", "agent": specialist, "kind": "general"}]}
    )
    engine = ScriptedEngine([plan])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("Open the browser and search for documentation")

    assert result.content == "specialist output"
    assert engine.calls == 1
    assert result.metadata["orchestration"]["plan"]["source"] == "model"
    assert result.metadata["orchestration"]["steps"][0]["agent"] == specialist


def test_device_question_is_not_treated_as_simple_chat():
    from openjarvis.agents.jarvis import JarvisAgent

    _register_simple()
    specialist = _register_specialist()
    plan = json.dumps(
        {"steps": [{"goal": "describe the screen", "agent": specialist}]}
    )
    engine = ScriptedEngine([plan])
    result = JarvisAgent(engine, "qwen3.5:2b", tools=[]).run(
        "What is currently on my screen?"
    )

    assert result.content == "specialist output"
    assert result.metadata["orchestration"]["plan"]["source"] == "model"
    assert engine.calls == 1


def test_multi_step_phrase_is_not_treated_as_simple_chat():
    from openjarvis.agents.jarvis import JarvisAgent

    _register_simple()
    specialist = _register_specialist()
    plan = json.dumps(
        {
            "steps": [
                {"goal": "say hello", "agent": specialist},
                {"goal": "say goodbye", "agent": specialist, "depends_on": [1]},
            ]
        }
    )
    engine = ScriptedEngine([plan, "hello", "goodbye", "hello, then goodbye"])
    result = JarvisAgent(engine, "qwen3.5:2b", tools=[]).run(
        "First say hello, then say goodbye"
    )

    assert result.metadata["orchestration"]["plan"]["source"] == "model"
    assert len(result.metadata["orchestration"]["plan"]["steps"]) == 2


def test_explicit_tools_keep_the_model_planner():
    from openjarvis.agents.jarvis import JarvisAgent

    _register_simple()
    specialist = _register_specialist()
    plan = json.dumps(
        {"steps": [{"goal": "answer", "agent": specialist, "kind": "general"}]}
    )
    engine = ScriptedEngine([plan, "specialist output"])
    result = JarvisAgent(
        engine, "qwen3.5:2b", tools=[], explicit_tools=True
    ).run("Buy now and tell me what happens.")

    assert result.metadata["orchestration"]["plan"]["source"] == "model"
    assert result.metadata["orchestration"]["steps"][0]["agent"] == specialist
    assert engine.calls == 1


def test_fast_path_falls_back_to_planner_when_simple_agent_is_absent():
    from openjarvis.agents.jarvis import JarvisAgent

    assert not AgentRegistry.contains("simple")
    specialist = _register_specialist()
    plan = json.dumps(
        {"steps": [{"goal": "answer", "agent": specialist, "kind": "general"}]}
    )
    engine = ScriptedEngine([plan])
    result = JarvisAgent(engine, "qwen3.5:2b", tools=[]).run("Hi Jarvis")

    assert result.content == "specialist output"
    assert engine.calls == 1
    assert result.metadata["orchestration"]["plan"]["source"] == "model"
