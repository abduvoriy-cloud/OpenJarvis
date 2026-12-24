"""Tests for InstrumentedEngine, GuardrailsEngine, and MultiEngine stream_full
delegation."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Dict, List

import pytest

from openjarvis.core.events import EventBus
from openjarvis.core.types import Message, Role
from openjarvis.engine._stubs import InferenceEngine, StreamChunk
from openjarvis.engine.multi import MultiEngine
from openjarvis.security.guardrails import GuardrailsEngine
from openjarvis.telemetry.instrumented_engine import InstrumentedEngine


def test_multi_engine_preserves_known_owner_when_discovery_fails(monkeypatch):
    engine = _FakeStreamFullEngine([])
    monkeypatch.setattr(engine, "list_models", lambda: ["private/model"])
    multi = MultiEngine([("local", engine)])

    def unavailable():
        raise RuntimeError("metadata unavailable")

    monkeypatch.setattr(engine, "list_models", unavailable)
    multi._refresh_map()
    assert multi.engine_key_for("private/model") == "local"
    assert multi._engine_for("private/model") is engine


def test_multi_engine_honors_healthy_model_removal(monkeypatch):
    engine = _FakeStreamFullEngine([])
    monkeypatch.setattr(engine, "list_models", lambda: ["private/model"])
    multi = MultiEngine([("local", engine)])
    monkeypatch.setattr(engine, "list_models", lambda: [])
    multi._refresh_map()
    assert multi.engine_key_for("private/model") is None


# ---------------------------------------------------------------------------
# Fake engine that yields predetermined StreamChunks via stream_full
# ---------------------------------------------------------------------------


class _FakeStreamFullEngine(InferenceEngine):
    engine_id = "fake-sf"

    def __init__(self, chunks: list[StreamChunk]) -> None:
        self._chunks = chunks

    def generate(self, messages, *, model, **kwargs) -> Dict[str, Any]:
        return {"content": "ok", "usage": {}}

    async def stream(self, messages, *, model, **kwargs) -> AsyncIterator[str]:
        yield "ok"

    async def stream_full(
        self, messages, *, model, **kwargs
    ) -> AsyncIterator[StreamChunk]:
        for c in self._chunks:
            yield c

    def list_models(self) -> List[str]:
        return ["fake-model"]

    def health(self) -> bool:
        return True


# ---------------------------------------------------------------------------
# InstrumentedEngine.stream_full delegation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_instrumented_delegates_stream_full():
    """InstrumentedEngine.stream_full delegates to inner engine."""
    expected = [
        StreamChunk(content="Hello"),
        StreamChunk(content=" world"),
        StreamChunk(finish_reason="stop"),
    ]
    inner = _FakeStreamFullEngine(expected)
    bus = EventBus(record_history=True)
    engine = InstrumentedEngine(inner, bus)

    result = []
    async for chunk in engine.stream_full(
        [Message(role=Role.USER, content="test")],
        model="fake-model",
    ):
        result.append(chunk)

    assert len(result) == 3
    assert result[0].content == "Hello"
    assert result[1].content == " world"
    assert result[2].finish_reason == "stop"


# ---------------------------------------------------------------------------
# GuardrailsEngine.stream_full delegation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_guardrails_delegates_stream_full():
    """GuardrailsEngine.stream_full delegates to wrapped engine."""
    expected = [
        StreamChunk(content="safe output"),
        StreamChunk(finish_reason="stop"),
    ]
    inner = _FakeStreamFullEngine(expected)
    engine = GuardrailsEngine(inner, scanners=[])

    result = []
    async for chunk in engine.stream_full(
        [Message(role=Role.USER, content="test")],
        model="fake-model",
    ):
        result.append(chunk)

    assert len(result) == 2
    assert result[0].content == "safe output"
    assert result[1].finish_reason == "stop"


# ---------------------------------------------------------------------------
# MultiEngine.stream_full routing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_multi_routes_stream_full_by_model():
    """MultiEngine routes stream_full to the correct engine by model name."""
    chunks_a = [StreamChunk(content="from A"), StreamChunk(finish_reason="stop")]
    chunks_b = [StreamChunk(content="from B"), StreamChunk(finish_reason="stop")]

    engine_a = _FakeStreamFullEngine(chunks_a)
    engine_a.list_models = lambda: ["model-a"]

    engine_b = _FakeStreamFullEngine(chunks_b)
    engine_b.list_models = lambda: ["model-b"]

    multi = MultiEngine([("a", engine_a), ("b", engine_b)])
    assert multi.engine_key_for("model-a") == "a"
    assert multi.engine_key_for("model-b") == "b"
    assert multi.engine_key_for("missing") is None

    # Route to engine A
    result_a = []
    async for chunk in multi.stream_full(
        [Message(role=Role.USER, content="test")],
        model="model-a",
    ):
        result_a.append(chunk)

    assert result_a[0].content == "from A"

    # Route to engine B
    result_b = []
    async for chunk in multi.stream_full(
        [Message(role=Role.USER, content="test")],
        model="model-b",
    ):
        result_b.append(chunk)

    assert result_b[0].content == "from B"


# ---------------------------------------------------------------------------
# MultiEngine model ownership when two engines advertise the same model id
# ---------------------------------------------------------------------------


class _ListedEngine(_FakeStreamFullEngine):
    """Fake engine whose model list can be changed between refreshes."""

    def __init__(self, models: list[str], *, label: str = "") -> None:
        super().__init__([])
        self.models = models
        self.label = label
        self.generate_calls = 0

    def list_models(self) -> List[str]:
        return list(self.models)

    def generate(self, messages, *, model, **kwargs) -> Dict[str, Any]:
        self.generate_calls += 1
        return {"content": f"from {self.label}", "usage": {}}


def test_the_first_engine_keeps_a_model_two_engines_advertise(caplog):
    """Measured live: a vLLM server also offered ``qwen3.5:2b`` and won it.

    ``serve.py`` puts the engine the user asked for first, and
    ``discover_engines()`` puts the configured default first. A later entry
    overwriting that ownership sent every request for the chosen model to a
    server that answered HTTP 500.
    """
    requested = _ListedEngine(["qwen3.5:2b"], label="ollama")
    other = _ListedEngine(["qwen3.5:2b", "bigcode/starcoder2-15b"], label="vllm")

    with caplog.at_level("WARNING", logger="openjarvis.engine.multi"):
        multi = MultiEngine([("ollama", requested), ("vllm", other)])

    assert multi.engine_key_for("qwen3.5:2b") == "ollama"
    assert multi._engine_for("qwen3.5:2b") is requested
    # A model only the other engine has is still its own.
    assert multi.engine_key_for("bigcode/starcoder2-15b") == "vllm"
    # The ambiguity is reported, not silent.
    warnings = [
        r.getMessage() for r in caplog.records if "qwen3.5:2b" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert "routing to ollama" in warnings[0]


def test_the_duplicate_is_exposed_for_diagnostics(caplog):
    requested = _ListedEngine(["m"], label="a")
    other = _ListedEngine(["m"], label="b")

    with caplog.at_level("WARNING", logger="openjarvis.engine.multi"):
        multi = MultiEngine([("a", requested), ("b", other)])

    assert multi.duplicate_models() == {"m": ["b"]}
    assert multi.engine_key_for("m") == "a"


def test_the_duplicate_warns_once_per_refresh_cycle(caplog):
    """``list_models()`` and a failed lookup both refresh; the log must not spam."""
    requested = _ListedEngine(["m"], label="a")
    other = _ListedEngine(["m"], label="b")

    with caplog.at_level("WARNING", logger="openjarvis.engine.multi"):
        multi = MultiEngine([("a", requested), ("b", other)])
        for _ in range(4):
            multi.list_models()

    warnings = [
        r
        for r in caplog.records
        if "advertised by more than one engine" in r.getMessage()
    ]
    assert len(warnings) == 1


def test_the_second_engine_takes_over_when_the_first_stops_serving_it():
    requested = _ListedEngine(["m"], label="a")
    other = _ListedEngine(["m"], label="b")
    multi = MultiEngine([("a", requested), ("b", other)])
    assert multi.engine_key_for("m") == "a"

    # The user unloads the model from the first engine: no stale ownership.
    requested.models = []
    multi._refresh_map()

    assert multi.engine_key_for("m") == "b"
    assert multi._engine_for("m") is other


def test_a_request_for_the_shared_model_goes_to_the_first_engine():
    requested = _ListedEngine(["m"], label="a")
    other = _ListedEngine(["m"], label="b")
    multi = MultiEngine([("a", requested), ("b", other)])

    out = multi.generate([Message(role=Role.USER, content="hi")], model="m")

    assert out["content"] == "from a"
    assert requested.generate_calls == 1
    assert other.generate_calls == 0
