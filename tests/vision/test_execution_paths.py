"""Image-context integration through the intelligence and coordinator paths."""

from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest

from openjarvis.agents._stubs import AgentContext, AgentResult, BaseAgent
from openjarvis.agents.jarvis import JarvisAgent
from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.agents.simple import SimpleAgent
from openjarvis.core.events import EventBus, EventType
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import Message, Role, ToolResult
from openjarvis.intelligence import pipeline as pipeline_module
from openjarvis.intelligence.pipeline import IntelligencePipeline
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities
from openjarvis.orchestration.coordinator import OrchestrationCoordinator
from openjarvis.orchestration.planner import Plan, PlanStep
from openjarvis.security.guardrails import GuardrailsEngine
from openjarvis.security.types import (
    RedactionMode,
    ScanFinding,
    ScanResult,
    ThreatLevel,
)
from openjarvis.telemetry.instrumented_engine import InstrumentedEngine
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.vision import provider as vision_provider_module
from openjarvis.vision.inputs import ImageInput
from openjarvis.vision.provider import VisionUnavailableError

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
IMAGE = ImageInput.from_bytes(PNG, source_name="harmless.png")


def _vision_models():
    return [
        ModelCapabilities(
            model_id="text-only",
            engine_key="ollama",
            local=True,
            supports_vision=False,
            source="test",
        ),
        ModelCapabilities(
            model_id="vision-local",
            engine_key="ollama",
            local=True,
            parameter_count_b=4,
            supports_vision=True,
            source="test",
        ),
    ]


class _Engine:
    engine_id = "ollama"
    _host = "http://127.0.0.1:11434"

    def __init__(self, *, empty: bool = False):
        self.empty = empty
        self.calls: list[tuple[str, list[str], str]] = []

    def generate(self, messages, *, model, **kwargs):
        user_messages = [message for message in messages if message.role == Role.USER]
        images = [
            encoded for message in user_messages for encoded in message.images or []
        ]
        prompt = user_messages[-1].content if user_messages else ""
        self.calls.append((model, images, prompt))
        content = "" if self.empty else "The image shows an apple. SECRET"
        return {
            "content": content,
            "model": f"{model}-provider-id",
            "usage": {"prompt_tokens": 3, "completion_tokens": 4},
        }


class _SecretScanner:
    def __init__(self):
        self.scanned: list[str] = []

    def scan(self, text: str):
        self.scanned.append(text)
        start = text.find("SECRET")
        if start < 0:
            return ScanResult()
        return ScanResult(
            findings=[
                ScanFinding(
                    pattern_name="test-secret",
                    matched_text="SECRET",
                    threat_level=ThreatLevel.HIGH,
                    start=start,
                    end=start + 6,
                )
            ]
        )

    def redact(self, text: str) -> str:
        return text.replace("SECRET", "[REDACTED]")


class _Planner:
    def __init__(self, steps):
        self.steps = tuple(steps)

    def plan(self, goal, **kwargs):
        return Plan(goal=goal, steps=self.steps, source="test")


class _ToolCallingEngine(_Engine):
    """Scripted engine that records every call, including image payloads."""

    def __init__(self, responses):
        super().__init__()
        self._responses = list(responses)

    def generate(self, messages, *, model, **kwargs):
        user_messages = [message for message in messages if message.role == Role.USER]
        images = [
            encoded for message in user_messages for encoded in message.images or []
        ]
        prompt = user_messages[-1].content if user_messages else ""
        self.calls.append((model, images, prompt))
        response = self._responses.pop(0)
        return {
            "model": f"{model}-provider-id",
            "usage": {"prompt_tokens": 3, "completion_tokens": 4},
            **response,
        }


class _EchoTool(BaseTool):
    tool_id = "vision_echo"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="vision_echo",
            description="Echo a short note from the tool loop.",
            parameters={
                "type": "object",
                "properties": {"note": {"type": "string"}},
                "required": ["note"],
            },
        )

    def execute(self, **params) -> ToolResult:
        return ToolResult(
            tool_name="vision_echo",
            content=f"tool saw: {params.get('note', '')}",
            success=True,
        )


def _register_agent(key="vision_test"):
    class VisionTestAgent(BaseAgent):
        agent_id = key

        def run(self, input, context=None, **kwargs):
            messages = self._build_messages(input, context)
            response = self._generate(messages)
            return AgentResult(content=response.get("content", ""), turns=1)

    AgentRegistry.register_value(key, VisionTestAgent)
    return VisionTestAgent


@pytest.fixture(autouse=True)
def _local_capabilities(monkeypatch):
    models = _vision_models()
    monkeypatch.setattr(
        vision_provider_module, "available_models", lambda *_args: models
    )
    monkeypatch.setattr(coordinator_module, "available_models", lambda *_args: models)
    monkeypatch.setattr(pipeline_module, "available_models", lambda *_args: models)


def test_pipeline_passes_validated_image_to_coordinator():
    engine = _Engine()
    pipeline = IntelligencePipeline(
        engine=engine, model="vision-local", engine_key="ollama"
    )
    prepared = pipeline.prepare("Describe the attached image", images=[IMAGE])
    assert prepared.to_dict()["image_count"] == 1
    assert prepared.routing["decision"]["requirements"].startswith(
        "chat, vision, local only"
    )

    class CapturingCoordinator:
        def run(self, goal, **kwargs):
            assert goal == "Describe the attached image"
            assert kwargs["images"] == (IMAGE,)
            return SimpleNamespace(
                answer="The image shows an apple.",
                steps=[],
                ok=True,
                conflicts=[],
                needs_attention=[],
                synthesis={},
                research={},
                research_quality={},
                timings={},
            )

    result = pipeline.execute(prepared, coordinator=CapturingCoordinator())
    assert result.answer == "The image shows an apple."
    assert result.evidence["request"]["image_count"] == 1
    assert "data_base64" not in str(result.evidence)


def test_pipeline_prefers_configured_confirmed_vision_model(monkeypatch):
    small = ModelCapabilities(
        model_id="qwen3.5:4b",
        engine_key="ollama",
        local=True,
        parameter_count_b=4.0,
        supports_vision=True,
        source="test",
    )
    large = ModelCapabilities(
        model_id="qwen3.5:9b",
        engine_key="ollama",
        local=True,
        parameter_count_b=9.0,
        supports_vision=True,
        source="test",
    )
    models = [small, large]
    monkeypatch.setattr(vision_provider_module, "available_models", lambda *_a: models)
    monkeypatch.setattr(pipeline_module, "available_models", lambda *_a: models)
    pipeline = IntelligencePipeline(
        engine=_Engine(), model="qwen3.5:4b", engine_key="ollama"
    )

    prepared = pipeline.prepare(
        "Describe everything visible in the attached image", images=[IMAGE]
    )

    assert prepared.routing["decision"]["model"] == "qwen3.5:4b"
    assert prepared.routing["pinned_configured_vision_model"] is True


def test_pipeline_falls_back_to_available_vision_model_when_configured_missing(
    monkeypatch,
):
    small = ModelCapabilities(
        model_id="qwen3.5:4b",
        engine_key="ollama",
        local=True,
        parameter_count_b=4.0,
        supports_vision=True,
        source="test",
    )
    text_only = ModelCapabilities(
        model_id="text-only",
        engine_key="ollama",
        local=True,
        supports_vision=False,
        source="test",
    )
    models = [small, text_only]
    monkeypatch.setattr(vision_provider_module, "available_models", lambda *_a: models)
    monkeypatch.setattr(pipeline_module, "available_models", lambda *_a: models)
    pipeline = IntelligencePipeline(
        engine=_Engine(), model="missing-model", engine_key="ollama"
    )

    prepared = pipeline.prepare(
        "Describe everything visible in the attached image", images=[IMAGE]
    )

    assert prepared.routing["decision"]["model"] == "qwen3.5:4b"
    assert prepared.routing["pinned_configured_vision_model"] is False


def test_coordinator_multi_step_agent_receives_image_and_records_identity():
    _register_agent()
    inner = _Engine()
    scanner = _SecretScanner()
    bus = EventBus(record_history=True)
    guarded = GuardrailsEngine(
        inner,
        scanners=[scanner],
        mode=RedactionMode.REDACT,
        scan_input=True,
        scan_output=True,
        bus=bus,
    )
    wrapped = InstrumentedEngine(guarded, bus)
    steps = (
        PlanStep(1, "Inspect the main object", agent="vision_test", depends_on=()),
        PlanStep(2, "Describe its visible color", agent="vision_test", depends_on=(1,)),
    )
    coordinator = OrchestrationCoordinator(
        engine=wrapped,
        model="vision-local",
        engine_key="ollama",
        planner=_Planner(steps),
        pin_configured_model=True,
    )

    result = coordinator.run("Describe the image in two steps", images=[IMAGE])

    assert result.ok
    assert len(result.steps) == 2
    assert all(step.vision_inference_succeeded for step in result.steps)
    assert all(
        step.actual_models == ["vision-local-provider-id"] for step in result.steps
    )
    assert all(step.model_id == "vision-local" for step in result.steps)
    assert len([call for call in inner.calls if call[1]]) == 2
    assert all(call[0] == "vision-local" for call in inner.calls)
    assert "[REDACTED]" in result.answer
    assert "SECRET" not in result.answer
    assert any("SECRET" in item for item in scanner.scanned)
    event_types = [event.event_type for event in bus.history]
    assert EventType.TELEMETRY_RECORD in event_types
    assert EventType.INFERENCE_END in event_types


def test_coordinator_fails_honestly_when_vision_inference_returns_empty():
    _register_agent("vision_empty")
    coordinator = OrchestrationCoordinator(
        engine=_Engine(empty=True),
        model="vision-local",
        engine_key="ollama",
        planner=_Planner((PlanStep(1, "Inspect it", agent="vision_empty"),)),
    )

    result = coordinator.run("Describe the image", images=[IMAGE])

    assert "couldn't inspect" in result.answer
    assert result.synthesis["performed"] is False
    assert not any(step.vision_inference_succeeded for step in result.steps)
    assert all("apple" not in step.content.lower() for step in result.steps)


def test_jarvis_agent_routes_image_through_pipeline_and_wrapped_coordinator(
    monkeypatch,
):
    from openjarvis.agents.simple import SimpleAgent

    AgentRegistry.register_value("simple", SimpleAgent)
    monkeypatch.setattr(
        coordinator_module,
        "TaskPlanner",
        lambda *_args, **_kwargs: _Planner(
            (PlanStep(1, "Inspect the attached image", agent="simple"),)
        ),
    )
    inner = _Engine()
    scanner = _SecretScanner()
    bus = EventBus(record_history=True)
    guarded = GuardrailsEngine(
        inner,
        scanners=[scanner],
        mode=RedactionMode.REDACT,
        scan_input=True,
        scan_output=True,
        bus=bus,
    )
    wrapped = InstrumentedEngine(guarded, bus)
    context = AgentContext()
    context.memory_context_enabled = False
    context.conversation.add(
        Message(
            role=Role.USER,
            content="[Image attached to this request.]",
            images=[IMAGE.data_base64],
        )
    )

    result = JarvisAgent(wrapped, "vision-local").run(
        "Describe the attached image", context
    )

    step = result.metadata["orchestration"]["steps"][0]
    assert step["vision_inference_succeeded"] is True
    assert step["actual_models"] == ["vision-local-provider-id"]
    assert any(call[1] for call in inner.calls)
    assert "[REDACTED]" in result.content
    assert any(event.event_type == EventType.TELEMETRY_RECORD for event in bus.history)


def test_coordinator_rejects_unknown_vision_capability_before_plan_or_inference(
    monkeypatch,
):
    monkeypatch.setattr(
        vision_provider_module,
        "available_models",
        lambda *_args: [
            ModelCapabilities(
                model_id="unknown",
                engine_key="ollama",
                local=True,
                supports_vision=None,
                source="test",
            )
        ],
    )
    engine = _Engine()
    coordinator = OrchestrationCoordinator(
        engine=engine,
        model="unknown",
        engine_key="ollama",
        planner=_Planner((PlanStep(1, "Inspect it", agent="vision_test"),)),
    )

    with pytest.raises(VisionUnavailableError, match="confirmed vision"):
        coordinator.run("Describe the image", images=[IMAGE])
    assert engine.calls == []


def test_jarvis_agent_does_not_degrade_unsupported_image_to_text_answer(monkeypatch):
    monkeypatch.setattr(
        vision_provider_module,
        "available_models",
        lambda *_args: [
            ModelCapabilities(
                model_id="uncertain-model",
                engine_key="ollama",
                local=True,
                supports_vision=None,
                source="test",
            )
        ],
    )
    engine = _Engine()
    context = AgentContext()
    context.memory_context_enabled = False
    context.conversation.add(
        Message(role=Role.USER, content="image", images=[IMAGE.data_base64])
    )

    result = JarvisAgent(engine, "uncertain-model").run("What is shown?", context)

    assert "could not inspect" in result.content
    assert result.metadata["vision"]["inference_succeeded"] is False
    assert engine.calls == []


def test_text_only_coordinator_path_does_not_receive_image_payload():
    _register_agent("text_only_test")
    engine = _Engine()
    coordinator = OrchestrationCoordinator(
        engine=engine,
        model="text-only",
        engine_key="ollama",
        planner=_Planner((PlanStep(1, "Answer text", agent="text_only_test"),)),
    )

    result = coordinator.run("Answer this text question")

    assert result.steps[0].vision_inference_succeeded is False
    assert all(not call[1] for call in engine.calls)


def _capturing_coordinator(seen: dict, *, answer: str = "The image shows an apple."):
    class CapturingCoordinator:
        def run(self, goal, **kwargs):
            seen["goal"] = goal
            seen["kwargs"] = kwargs
            return SimpleNamespace(
                answer=answer,
                steps=[],
                ok=True,
                conflicts=[],
                needs_attention=[],
                synthesis={},
                research={},
                research_quality={},
                timings={},
            )

    return CapturingCoordinator()


def test_pipeline_run_forwards_images_without_prepared_request():
    seen: dict = {}
    pipeline = IntelligencePipeline(
        engine=_Engine(), model="vision-local", engine_key="ollama"
    )

    result = pipeline.run(
        "Read the sign in this image and explain it",
        coordinator=_capturing_coordinator(seen),
        images=[IMAGE],
    )

    assert seen["goal"] == "Read the sign in this image and explain it"
    assert seen["kwargs"]["images"] == (IMAGE,)
    assert result.answer == "The image shows an apple."
    assert result.evidence["request"]["image_count"] == 1


def test_pipeline_run_without_images_stays_text_only():
    seen: dict = {}
    pipeline = IntelligencePipeline(
        engine=_Engine(), model="text-only", engine_key="ollama"
    )

    result = pipeline.run(
        "Explain photosynthesis in one sentence",
        coordinator=_capturing_coordinator(seen, answer="Plants use light."),
    )

    assert "images" not in seen["kwargs"]
    assert result.answer == "Plants use light."
    assert result.evidence["request"]["image_count"] == 0


def test_jarvis_agent_explicit_images_preserve_mixed_text(monkeypatch):
    AgentRegistry.register_value("simple", SimpleAgent)
    monkeypatch.setattr(
        coordinator_module,
        "TaskPlanner",
        lambda *_args, **_kwargs: _Planner(
            (PlanStep(1, "Describe the photo", agent="simple"),)
        ),
    )
    engine = _Engine()
    context = AgentContext()
    context.memory_context_enabled = False

    result = JarvisAgent(engine, "vision-local").run(
        "What color is the car in the photo?",
        context,
        images=[IMAGE.data_base64],
    )

    step = result.metadata["orchestration"]["steps"][0]
    assert step["vision_inference_succeeded"] is True
    assert step["actual_models"] == ["vision-local-provider-id"]
    assert any(
        call[1] == [IMAGE.data_base64] and call[2].strip() for call in engine.calls
    )


def test_jarvis_agent_context_images_are_threaded_to_inference(monkeypatch):
    AgentRegistry.register_value("simple", SimpleAgent)
    monkeypatch.setattr(
        coordinator_module,
        "TaskPlanner",
        lambda *_args, **_kwargs: _Planner(
            (PlanStep(1, "Inspect the attached photo", agent="simple"),)
        ),
    )
    engine = _Engine()
    context = AgentContext(images=[IMAGE.data_base64])
    context.memory_context_enabled = False

    result = JarvisAgent(engine, "vision-local").run(
        "Say what is in the picture.",
        context,
    )

    step = result.metadata["orchestration"]["steps"][0]
    assert step["vision_inference_succeeded"] is True
    assert any(call[1] == [IMAGE.data_base64] for call in engine.calls)


def test_tool_calling_agent_keeps_mixed_image_payload_across_turns():
    engine = _ToolCallingEngine(
        [
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "name": "vision_echo",
                        "arguments": '{"note":"looked closely"}',
                    }
                ],
            },
            {"content": "The sign in the photo says EXIT."},
        ]
    )
    agent = OrchestratorAgent(
        engine,
        "text-only",
        tools=[_EchoTool()],
        max_turns=3,
    )
    context = AgentContext(images=[IMAGE.data_base64])
    context.memory_context_enabled = False

    result = agent.run("Read the sign in this photo.", context)

    assert result.content == "The sign in the photo says EXIT."
    assert result.turns == 2
    assert len(engine.calls) == 2
    assert all(call[0] == "vision-local" for call in engine.calls)
    assert all(call[1] == [IMAGE.data_base64] for call in engine.calls)
    assert all(call[2] == "Read the sign in this photo." for call in engine.calls)


def test_coordinator_keeps_image_when_history_exceeds_window():
    _register_agent("vision_history_test")
    engine = _Engine()
    coordinator = OrchestrationCoordinator(
        engine=engine,
        model="vision-local",
        engine_key="ollama",
        planner=_Planner(
            (PlanStep(1, "Inspect the attached image", agent="vision_history_test"),)
        ),
    )
    history = [
        Message(
            role=Role.USER,
            content="An earlier image request",
            images=[IMAGE.data_base64],
        )
    ]
    history.extend(
        Message(
            role=Role.USER if index % 2 == 0 else Role.ASSISTANT,
            content=f"earlier turn {index}",
        )
        for index in range(30)
    )

    result = coordinator.run("Describe the attached image", history=history)

    assert result.steps[0].vision_inference_succeeded is True
    assert any(call[1] == [IMAGE.data_base64] for call in engine.calls)


def test_text_only_agent_keeps_empty_images_on_current_user_message():
    engine = _Engine()
    agent = SimpleAgent(engine, "text-only")
    context = AgentContext()

    messages = agent._build_messages("Hello without an image", context)
    result = agent.run("Hello without an image", context)

    assert messages[-1].images is None
    assert result.content
    assert engine.calls[0][0] == "text-only"
    assert engine.calls[0][1] == []
