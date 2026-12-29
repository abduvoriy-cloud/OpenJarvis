"""Local vision contracts over the existing model router and engine boundary."""

from __future__ import annotations

import base64

import pytest

from openjarvis.core.types import Message, Role
from openjarvis.orchestration.capabilities import ModelCapabilities
from openjarvis.vision import provider as provider_module
from openjarvis.vision.inputs import ImageInput, VisionInputError, VisionRequest
from openjarvis.vision.provider import (
    LocalEngineVisionProvider,
    VisionInferenceError,
    VisionUnavailableError,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"validated-test-payload"


def _candidate(model_id: str, parameters: float) -> ModelCapabilities:
    return ModelCapabilities(
        model_id=model_id,
        engine_key="ollama",
        local=True,
        parameter_count_b=parameters,
        supports_vision=True,
        source="test",
    )


class FakeEngine:
    engine_id = "ollama"
    _host = "http://127.0.0.1:11434"

    def __init__(self, failures: set[str] | None = None) -> None:
        self.failures = failures or set()
        self.calls: list[tuple[str, list[str]]] = []
        self.messages: list[list[Message]] = []

    def generate(self, messages, *, model, **kwargs):
        self.calls.append((model, list(messages[-1].images or [])))
        self.messages.append(list(messages))
        if model in self.failures:
            raise RuntimeError("mock load failure")
        return {"content": "mock visual answer", "model": f"{model}-resolved"}


@pytest.fixture
def candidates(monkeypatch):
    models = [_candidate("vision-small", 2), _candidate("vision-large", 8)]
    monkeypatch.setattr(
        provider_module, "available_models", lambda engine, engine_key: models
    )
    return models


def test_image_input_validates_signature_and_limits():
    image = ImageInput.from_bytes(PNG, source_name="private/folder/screen.png")
    assert image.mime_type == "image/png"
    assert image.source_name == "screen.png"
    assert base64.b64decode(image.data_base64) == PNG

    with pytest.raises(VisionInputError, match="unsupported image"):
        ImageInput.from_bytes(b"not an image")
    with pytest.raises(VisionInputError, match="base64"):
        ImageInput.from_base64("%%invalid%%")
    with pytest.raises(VisionInputError, match="byte limit"):
        ImageInput.from_bytes(PNG + b"0" * (12 * 1024 * 1024))
    with pytest.raises(VisionInputError, match="metadata"):
        VisionRequest(
            prompt="Describe",
            images=[ImageInput(image.data_base64, "image/jpeg", image.size_bytes)],
        )


def test_local_provider_routes_and_records_provider_reported_model(candidates):
    engine = FakeEngine()
    provider = LocalEngineVisionProvider(engine, engine_key="ollama")
    image = ImageInput.from_bytes(PNG)

    result = provider.understand(
        VisionRequest(prompt="Describe this screenshot", images=[image])
    )

    assert engine.calls == [("vision-small", [image.data_base64])]
    assert result.requested_model == "vision-small"
    assert result.actual_model == "vision-small-resolved"
    assert result.model_identity_source == "provider"
    assert result.routing["model"] == "vision-small"
    assert result.routing["requirements"] == "chat, vision, local only, speed"
    assert result.content == "mock visual answer"


def test_provider_preserves_explicit_text_context(candidates):
    engine = FakeEngine()
    provider = LocalEngineVisionProvider(engine, engine_key="ollama")
    image = ImageInput.from_bytes(PNG)
    context = Message(role=Role.SYSTEM, content="The user is asking about a chart.")

    provider.understand(
        VisionRequest(
            prompt="Describe this screenshot",
            images=[image],
            history=[context],
        )
    )

    assert engine.messages[0][0] is context
    assert engine.messages[0][-1].images == [image.data_base64]


def test_provider_uses_one_local_fallback_after_inference_failure(candidates):
    engine = FakeEngine(failures={"vision-small"})
    provider = LocalEngineVisionProvider(engine, engine_key="ollama")

    result = provider.understand(
        VisionRequest(
            prompt="Read the visible text", images=[ImageInput.from_bytes(PNG)]
        )
    )

    assert [model for model, _images in engine.calls] == [
        "vision-small",
        "vision-large",
    ]
    assert result.actual_model == "vision-large-resolved"
    assert result.routing["model"] == "vision-large"
    assert len(result.fallback_events) == 1
    assert "vision-small" in result.fallback_events[0]


def test_provider_refuses_unknown_vision_capability(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr(
        provider_module,
        "available_models",
        lambda *_args: [
            ModelCapabilities(
                model_id="unknown-vision", engine_key="ollama", local=True
            )
        ],
    )
    provider = LocalEngineVisionProvider(engine, engine_key="ollama")

    with pytest.raises(VisionUnavailableError, match="confirmed vision"):
        provider.understand(
            VisionRequest(prompt="Describe", images=[ImageInput.from_bytes(PNG)])
        )
    assert engine.calls == []


def test_provider_rejects_remote_engine_before_inference():
    with pytest.raises(VisionUnavailableError, match="local inference"):
        LocalEngineVisionProvider(FakeEngine(), engine_key="openai")
    with pytest.raises(VisionUnavailableError, match="transport adapter"):
        LocalEngineVisionProvider(FakeEngine(), engine_key="vllm")

    remote_ollama = FakeEngine()
    remote_ollama._host = "https://ollama.example"
    with pytest.raises(VisionUnavailableError, match="loopback"):
        LocalEngineVisionProvider(remote_ollama, engine_key="ollama")


def test_provider_reports_exhausted_inference_failure(candidates):
    engine = FakeEngine(failures={"vision-small", "vision-large"})
    provider = LocalEngineVisionProvider(engine, engine_key="ollama")

    with pytest.raises(VisionInferenceError, match="local visual inference failed"):
        provider.understand(
            VisionRequest(prompt="Describe", images=[ImageInput.from_bytes(PNG)])
        )
    assert len(engine.calls) == 2


def _default_wrapper_chain(inner, *, scanners=None):
    from openjarvis.core.events import EventBus
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    guarded = GuardrailsEngine(
        inner,
        scanners=scanners if scanners is not None else [],
        scan_input=True,
        scan_output=True,
    )
    return InstrumentedEngine(guarded, EventBus()), guarded


def test_default_wrapper_chain_keeps_loopback_guard_and_inference_path(candidates):
    from openjarvis.security.types import ScanResult

    class _RecordingScanner:
        def __init__(self) -> None:
            self.scanned: list[str] = []

        def scan(self, text: str):
            self.scanned.append(text)
            return ScanResult()

        def redact(self, text: str) -> str:
            return text

    inner = FakeEngine()
    scanner = _RecordingScanner()
    wrapped, guarded = _default_wrapper_chain(inner, scanners=[scanner])
    provider = LocalEngineVisionProvider(wrapped, engine_key="ollama")

    # Endpoint discovery unwraps, but inference must stay on the outer wrapper.
    assert provider._engine is wrapped
    assert wrapped._inner is guarded
    assert guarded._engine is inner

    image = ImageInput.from_bytes(PNG)
    result = provider.understand(VisionRequest(prompt="Describe", images=[image]))

    assert result.content == "mock visual answer"
    assert inner.calls == [("vision-small", [image.data_base64])]
    assert "Describe" in scanner.scanned
    assert "mock visual answer" in scanner.scanned


@pytest.mark.parametrize(
    "endpoint", ["http://localhost:11434", "http://127.0.0.2:11434"]
)
def test_default_wrapper_chain_accepts_custom_loopback_endpoint(candidates, endpoint):
    inner = FakeEngine()
    inner._host = endpoint
    wrapped, _ = _default_wrapper_chain(inner)
    provider = LocalEngineVisionProvider(wrapped, engine_key="ollama")

    result = provider.understand(
        VisionRequest(prompt="Describe", images=[ImageInput.from_bytes(PNG)])
    )

    assert result.content == "mock visual answer"
    assert len(inner.calls) == 1


def test_default_wrapper_chain_still_rejects_remote_endpoint():
    inner = FakeEngine()
    inner._host = "https://ollama.example"
    wrapped, _ = _default_wrapper_chain(inner)

    with pytest.raises(VisionUnavailableError, match="loopback"):
        LocalEngineVisionProvider(wrapped, engine_key="ollama")
    assert inner.calls == []


def test_candidates_probe_the_unwrapped_engine(monkeypatch):
    inner = FakeEngine()
    wrapped, _ = _default_wrapper_chain(inner)
    seen = {}

    def fake_available(engine, engine_key):
        seen["engine"] = engine
        seen["engine_key"] = engine_key
        return [_candidate("vision-small", 2)]

    monkeypatch.setattr(provider_module, "available_models", fake_available)
    provider = LocalEngineVisionProvider(wrapped, engine_key="ollama")

    result = provider.understand(
        VisionRequest(prompt="Describe", images=[ImageInput.from_bytes(PNG)])
    )

    assert seen == {"engine": inner, "engine_key": "ollama"}
    assert result.content == "mock visual answer"
    assert len(inner.calls) == 1
