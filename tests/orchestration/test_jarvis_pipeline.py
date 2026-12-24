"""JarvisAgent integration: the pipeline is the entry, the contract is unchanged."""

from __future__ import annotations

import json

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import Message, Role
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
        self.report_model = True

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        self.calls += 1
        self.models.append(model)
        response = {
            "content": self.contents.pop(0) if self.contents else "ok",
        }
        if self.report_model:
            response["model"] = f"{model}-actual"
        return response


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


def test_a_successful_run_carries_the_intelligence_evidence():
    from openjarvis.agents.jarvis import JarvisAgent

    @AgentRegistry.register("pipe_specialist")
    class _Specialist(BaseAgent):
        agent_id = "pipe_specialist"

        def run(self, input, context=None, **kwargs):
            return AgentResult(content="specialist output")

    plan = json.dumps(
        {
            "steps": [
                {"goal": "add the helper", "agent": "pipe_specialist", "kind": "code"}
            ]
        }
    )
    engine = ScriptedEngine([plan, "done"])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("add a helper function to src/app.py")

    assert result.content == "specialist output"
    # The old contract is intact.
    assert result.metadata["orchestration"]["plan"]["source"] == "model"
    # And the new evidence record is attached.
    evidence = result.metadata["intelligence"]
    assert evidence["contract"] == "openjarvis.intelligence.v1"
    assert evidence["understanding"]["intent"] == "coding"
    assert evidence["provenance"]["plan"] == "model"
    assert evidence["stages"]["total_ms"] >= evidence["stages"]["execute_ms"]
    assert evidence["routing"]["decision"]["model"] == "qwen3.5:2b"


def test_request_route_reaches_the_coordinator_and_actual_inference(monkeypatch):
    from openjarvis.agents.jarvis import JarvisAgent

    capable = ModelCapabilities(
        model_id="qwen3.5:4b",
        engine_key="ollama",
        local=True,
        parameter_count_b=4.0,
        context_length=131072,
        supports_tools=True,
        source="test",
    )
    candidates = [CANDIDATE, capable]
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )
    monkeypatch.setattr(
        pipeline_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )

    @AgentRegistry.register("route_probe")
    class _Specialist(BaseAgent):
        agent_id = "route_probe"

        def run(self, input, context=None, **kwargs):
            response = self._generate([Message(role=Role.USER, content=input)])
            return AgentResult(content=response["content"])

    plan = json.dumps(
        {"steps": [{"goal": "write the code", "agent": "route_probe", "kind": "code"}]}
    )
    engine = ScriptedEngine([plan])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("implement a Python function in src/app.py")

    assert engine.models == ["qwen3.5:4b", "qwen3.5:4b"]
    evidence = result.metadata["intelligence"]
    assert evidence["routing"]["applied"] is True
    assert result.metadata["orchestration"]["steps"][0]["model"] == "qwen3.5:4b"
    assert result.metadata["orchestration"]["steps"][0]["actual_models"] == [
        "qwen3.5:4b-actual"
    ]
    assert result.metadata["orchestration"]["response_model"] == "qwen3.5:4b-actual"
    assert result.metadata["orchestration"]["response_model_source"] == "provider"


def test_simple_chat_uses_selected_lightweight_model_when_fast_lane_enabled(monkeypatch):
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.core.config import JarvisConfig

    capable = ModelCapabilities(
        model_id="qwen3.5:4b",
        engine_key="ollama",
        local=True,
        parameter_count_b=4.0,
        context_length=131072,
        supports_tools=True,
        source="test",
    )
    candidates = [CANDIDATE, capable]
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )
    monkeypatch.setattr(
        pipeline_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )

    @AgentRegistry.register("route_chat")
    class _Specialist(BaseAgent):
        agent_id = "route_chat"

        def run(self, input, context=None, **kwargs):
            response = self._generate([Message(role=Role.USER, content=input)])
            return AgentResult(content=response["content"])

    plan = json.dumps(
        {"steps": [{"goal": "reply briefly", "agent": "route_chat", "kind": "general"}]}
    )
    engine = ScriptedEngine([plan])
    config = JarvisConfig()
    config.learning.routing.enable_fast_lane = True
    agent = JarvisAgent(engine, "qwen3.5:4b", tools=[], config=config)
    result = agent.run("Hi Jarvis")

    assert engine.models == ["qwen3.5:2b", "qwen3.5:2b"]
    assert result.metadata["intelligence"]["routing"]["applied"] is True
    assert result.metadata["orchestration"]["steps"][0]["model"] == "qwen3.5:2b"
    assert agent.effective_model == "qwen3.5:2b"


def test_simple_chat_keeps_4b_when_fast_lane_is_disabled_by_default(monkeypatch):
    from openjarvis.agents.jarvis import JarvisAgent

    capable = ModelCapabilities(
        model_id="qwen3.5:4b",
        engine_key="ollama",
        local=True,
        parameter_count_b=4.0,
        context_length=131072,
        supports_tools=True,
        source="test",
    )
    candidates = [CANDIDATE, capable]
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )
    monkeypatch.setattr(
        pipeline_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )

    @AgentRegistry.register("route_chat_default")
    class _Specialist(BaseAgent):
        agent_id = "route_chat_default"

        def run(self, input, context=None, **kwargs):
            response = self._generate([Message(role=Role.USER, content=input)])
            return AgentResult(content=response["content"])

    plan = json.dumps(
        {
            "steps": [
                {"goal": "reply briefly", "agent": "route_chat_default", "kind": "general"}
            ]
        }
    )
    engine = ScriptedEngine([plan])
    agent = JarvisAgent(engine, "qwen3.5:4b", tools=[])
    result = agent.run("Hi Jarvis")

    assert engine.models == ["qwen3.5:4b", "qwen3.5:4b"]
    assert result.metadata["intelligence"]["routing"]["fast_lane_enabled"] is False
    assert result.metadata["orchestration"]["steps"][0]["model"] == "qwen3.5:4b"
    assert agent.effective_model == "qwen3.5:4b"


def test_explicit_4b_is_not_replaced_by_request_routing_even_when_fast_lane_enabled(
    monkeypatch,
):
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.core.config import JarvisConfig

    capable = ModelCapabilities(
        model_id="qwen3.5:4b",
        engine_key="ollama",
        local=True,
        parameter_count_b=4.0,
        context_length=131072,
        supports_tools=True,
        source="test",
    )
    candidates = [CANDIDATE, capable]
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )
    monkeypatch.setattr(
        pipeline_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )

    @AgentRegistry.register("route_chat_explicit")
    class _Specialist(BaseAgent):
        agent_id = "route_chat_explicit"

        def run(self, input, context=None, **kwargs):
            response = self._generate([Message(role=Role.USER, content=input)])
            return AgentResult(content=response["content"])

    plan = json.dumps(
        {
            "steps": [
                {
                    "goal": "reply briefly",
                    "agent": "route_chat_explicit",
                    "kind": "general",
                }
            ]
        }
    )
    engine = ScriptedEngine([plan])
    config = JarvisConfig()
    config.learning.routing.enable_fast_lane = True
    agent = JarvisAgent(
        engine,
        "qwen3.5:4b",
        tools=[],
        config=config,
        explicit_model=True,
    )
    result = agent.run("Hi Jarvis")

    assert engine.models == ["qwen3.5:4b", "qwen3.5:4b"]
    assert result.metadata["intelligence"]["routing"]["applied"] is False
    assert result.metadata["orchestration"]["steps"][0]["model"] == "qwen3.5:4b"
    assert agent.effective_model == "qwen3.5:4b"


def test_unavailable_configured_model_uses_available_local_route(monkeypatch):
    from openjarvis.agents.jarvis import JarvisAgent

    available = ModelCapabilities(
        model_id="qwen3.5:4b",
        engine_key="ollama",
        local=True,
        parameter_count_b=4.0,
        context_length=131072,
        supports_tools=True,
        source="test",
    )
    candidates = [available]
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )
    monkeypatch.setattr(
        pipeline_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )

    @AgentRegistry.register("route_available_fallback")
    class _Specialist(BaseAgent):
        agent_id = "route_available_fallback"

        def run(self, input, context=None, **kwargs):
            response = self._generate([Message(role=Role.USER, content=input)])
            return AgentResult(content=response["content"])

    plan = json.dumps(
        {
            "steps": [
                {
                    "goal": "reply briefly",
                    "agent": "route_available_fallback",
                    "kind": "general",
                }
            ]
        }
    )
    engine = ScriptedEngine([plan])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("Hi Jarvis")

    assert engine.models == ["qwen3.5:4b", "qwen3.5:4b"]
    assert result.metadata["intelligence"]["routing"]["applied"] is True
    assert result.metadata["orchestration"]["steps"][0]["model"] == "qwen3.5:4b"


def test_synthesis_records_provider_reported_response_model():
    from openjarvis.agents.jarvis import JarvisAgent

    @AgentRegistry.register("route_synthesis_probe")
    class _Specialist(BaseAgent):
        agent_id = "route_synthesis_probe"

        def run(self, input, context=None, **kwargs):
            response = self._generate([Message(role=Role.USER, content=input)])
            return AgentResult(content=response["content"])

    plan = json.dumps(
        {
            "steps": [
                {"goal": "part one", "agent": "route_synthesis_probe"},
                {"goal": "part two", "agent": "route_synthesis_probe"},
            ]
        }
    )
    engine = ScriptedEngine([plan, "first result", "second result", "combined answer"])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("Complete both independent parts")

    assert result.content == "combined answer"
    assert result.metadata["orchestration"]["response_model"] == "qwen3.5:2b-actual"
    assert result.metadata["orchestration"]["response_model_source"] == "provider"


def test_missing_provider_model_identity_is_not_fabricated():
    from openjarvis.agents.jarvis import JarvisAgent

    @AgentRegistry.register("route_unreported_identity")
    class _Specialist(BaseAgent):
        agent_id = "route_unreported_identity"

        def run(self, input, context=None, **kwargs):
            response = self._generate([Message(role=Role.USER, content=input)])
            return AgentResult(content=response["content"])

    plan = json.dumps(
        {"steps": [{"goal": "answer", "agent": "route_unreported_identity"}]}
    )
    engine = ScriptedEngine([plan, "answer"])
    engine.report_model = False
    result = JarvisAgent(engine, "qwen3.5:2b", tools=[]).run("Say hello")

    orchestration = result.metadata["orchestration"]
    assert orchestration["steps"][0]["model"] == "qwen3.5:2b"
    assert orchestration["steps"][0]["actual_models"] == []
    assert orchestration["response_model"] == ""
    assert orchestration["response_model_source"] == "unreported"


def test_direct_degraded_path_uses_request_selected_model(monkeypatch):
    from openjarvis.agents.jarvis import JarvisAgent

    capable = ModelCapabilities(
        model_id="qwen3.5:4b",
        engine_key="ollama",
        local=True,
        parameter_count_b=4.0,
        context_length=131072,
        supports_tools=True,
        source="test",
    )
    candidates = [CANDIDATE, capable]
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )
    monkeypatch.setattr(
        pipeline_module,
        "available_models",
        lambda engine, engine_key="": candidates,
    )

    def fail_pipeline_run(self, *args, **kwargs):
        raise RuntimeError("mock coordinator failure")

    monkeypatch.setattr(pipeline_module.IntelligencePipeline, "run", fail_pipeline_run)
    engine = ScriptedEngine(["degraded response"])
    agent = JarvisAgent(engine, "qwen3.5:4b", tools=[])
    result = agent.run("Hi Jarvis")

    assert result.content == "degraded response"
    assert engine.models == ["qwen3.5:4b"]
    assert result.metadata["orchestration"]["model"] == "qwen3.5:4b-actual"
    assert result.metadata["orchestration"]["routing"]["applied"] is True

    engine.report_model = False
    engine.contents.append("response without identity")
    unreported = agent.run("Hi Jarvis")
    degraded_metadata = unreported.metadata["orchestration"]
    assert degraded_metadata["model"] == ""
    assert degraded_metadata["requested_model"] == "qwen3.5:4b"
    assert degraded_metadata["model_identity_source"] == "unreported"


def test_a_stated_read_only_constraint_blocks_a_write_step_before_it_runs():
    from openjarvis.agents.jarvis import JarvisAgent

    ran: list[str] = []

    @AgentRegistry.register("pipe_writer")
    class _Writer(BaseAgent):
        agent_id = "pipe_writer"

        def run(self, input, context=None, **kwargs):
            ran.append(input)
            return AgentResult(content="wrote it")

    plan = json.dumps(
        {
            "steps": [
                {"goal": "write the module", "agent": "pipe_writer", "kind": "write"}
            ]
        }
    )
    engine = ScriptedEngine([plan, "nothing to do"])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("Review src/app.py read-only; don't change anything")

    assert ran == []
    attention = " ".join(result.metadata["orchestration"]["needs_attention"])
    assert "read-only" in attention
    assert (
        result.metadata["intelligence"]["understanding"]["requires_clarification"]
        is False
    )


def test_a_material_ambiguity_returns_one_question_without_calling_a_model():
    from openjarvis.agents.jarvis import JarvisAgent

    engine = ScriptedEngine(["should not be used"])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("do it again")

    assert result.turns == 0
    assert engine.calls == 0
    assert "repeat" in result.content.lower()
    assert "orchestration" not in result.metadata
    assert result.metadata["intelligence"]["request"]["clarification"] == result.content


def test_health_filtering_is_visible_and_overruled_for_the_only_candidate():
    from openjarvis.agents.jarvis import JarvisAgent

    get_default_registry().observe(
        "qwen3.5:2b", engine_key="ollama", ok=False, error="connection refused"
    )

    @AgentRegistry.register("pipe_ok")
    class _Ok(BaseAgent):
        agent_id = "pipe_ok"

        def run(self, input, context=None, **kwargs):
            return AgentResult(content="fine")

    plan = json.dumps(
        {"steps": [{"goal": "answer", "agent": "pipe_ok", "kind": "general"}]}
    )
    engine = ScriptedEngine([plan, "fine"])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("say something")

    health = result.metadata["orchestration"]["model_health"]
    assert health["forced_through_when_all_unavailable"] is True
    # The run still produced an answer instead of pretending there was no model.
    assert result.content == "fine"
