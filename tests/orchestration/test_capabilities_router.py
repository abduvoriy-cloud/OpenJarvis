"""Unit tests for evidence-backed model capabilities and routing."""

from __future__ import annotations

import pytest

from openjarvis.orchestration import capabilities as caps
from openjarvis.orchestration.capabilities import (
    ModelCapabilities,
    describe,
    is_local_engine,
    probe_ollama_show,
)
from openjarvis.orchestration.router import ModelRouter, TaskRequirements


@pytest.fixture(autouse=True)
def _clear_cache():
    caps.clear_cache()
    yield
    caps.clear_cache()


def test_local_and_cloud_engine_keys_are_disjoint():
    assert caps.LOCAL_ENGINE_KEYS.isdisjoint(caps.CLOUD_ENGINE_KEYS)


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("ollama", True),
        ("sglang", True),
        ("cloud", False),
        ("nim", False),
        ("openrouter", False),
        ("something-new", False),
    ],
)
def test_is_local_engine_fails_closed(key, expected):
    assert is_local_engine(key) is expected


def test_probe_refuses_non_loopback_host():
    assert probe_ollama_show("qwen3.5:2b", "https://integrate.api.nvidia.com") is None


def test_describe_uses_probe_evidence(monkeypatch):
    payload = {
        "capabilities": ["completion", "tools", "thinking"],
        "details": {"parameter_size": "2.0B"},
        "model_info": {"qwen35.context_length": 131072},
    }
    monkeypatch.setattr(caps, "probe_ollama_show", lambda model, url: payload)
    described = describe(
        "qwen3.5:2b", engine_key="ollama", engine=None, cache=False
    )
    assert described.source == "ollama:/api/show"
    assert described.supports_tools is True
    assert described.supports_vision is False
    assert described.context_length == 131072
    assert described.parameter_count_b == 2.0
    assert described.local is True


def test_describe_without_evidence_stays_unknown(monkeypatch):
    monkeypatch.setattr(caps, "probe_ollama_show", lambda model, url: None)
    described = describe("mystery-model", engine_key="ollama", engine=None, cache=False)
    assert described.source == "unknown"
    assert described.supports_tools is None
    assert described.supports_vision is None


def test_engine_wrapper_chain_reads_inner_and_engine_without_mutating():
    from types import SimpleNamespace

    from openjarvis.core.events import EventBus
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    raw = SimpleNamespace(_host="http://127.0.0.2:11434")
    guarded = GuardrailsEngine(raw, scanners=[])
    wrapped = InstrumentedEngine(guarded, EventBus())

    assert list(caps.engine_wrapper_chain(wrapped)) == [wrapped, guarded, raw]
    assert caps.unwrap_engine(wrapped) is raw
    assert caps._engine_base_url(wrapped) == "http://127.0.0.2:11434"
    assert wrapped._inner is guarded
    assert guarded._engine is raw


def test_engine_wrapper_chain_is_cycle_safe():
    from types import SimpleNamespace

    a = SimpleNamespace()
    b = SimpleNamespace()
    a._inner = b
    b._engine = a

    assert list(caps.engine_wrapper_chain(a)) == [a, b]
    assert caps.unwrap_engine(a) is b
    assert a._inner is b
    assert b._engine is a
    assert list(caps.engine_wrapper_chain(None)) == []
    assert caps.unwrap_engine(None) is None


def test_describe_probes_custom_local_endpoint_through_default_wrappers(monkeypatch):
    from types import SimpleNamespace

    from openjarvis.core.events import EventBus
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    raw = SimpleNamespace(_host="http://127.0.0.2:11434/")
    wrapped = InstrumentedEngine(GuardrailsEngine(raw, scanners=[]), EventBus())
    payload = {
        "capabilities": ["completion", "vision"],
        "details": {"parameter_size": "3B"},
        "model_info": {"local.context_length": 8192},
    }
    probes = []

    def fake_probe(model, url):
        probes.append((model, url))
        return payload

    monkeypatch.setattr(caps, "probe_ollama_show", fake_probe)
    described = describe(
        "vision-local", engine_key="ollama", engine=wrapped, cache=False
    )

    assert probes == [("vision-local", "http://127.0.0.2:11434")]
    assert described.source == "ollama:/api/show"
    assert described.supports_vision is True


def test_describe_never_probes_wrapped_remote_ollama_endpoint():
    from types import SimpleNamespace

    from openjarvis.core.events import EventBus
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    raw = SimpleNamespace(_host="https://ollama.example")
    wrapped = InstrumentedEngine(GuardrailsEngine(raw, scanners=[]), EventBus())

    described = describe(
        "vision-remote", engine_key="ollama", engine=wrapped, cache=False
    )

    assert described.source == "unknown"
    assert described.supports_vision is None


def test_requirement_check_fails_closed_on_unknown():
    unknown = ModelCapabilities(model_id="m", engine_key="ollama", local=True)
    ok, reasons = unknown.supports_requirement(needs_tools=True)
    assert ok is False
    assert any("no capability evidence" in reason for reason in reasons)


def test_router_rejects_cloud_when_local_only():
    router = ModelRouter()
    decision = router.route(
        TaskRequirements(),
        [
            ModelCapabilities(model_id="cloud-big", engine_key="cloud", local=False, parameter_count_b=100),
            ModelCapabilities(model_id="local-small", engine_key="ollama", local=True, parameter_count_b=2),
        ],
    )
    assert decision.model_id == "local-small"
    assert ("cloud-big", "cloud model while local-only") in decision.rejected


def test_router_allows_cloud_when_requested():
    router = ModelRouter()
    decision = router.route(
        TaskRequirements(allow_cloud=True),
        [ModelCapabilities(model_id="cloud-big", engine_key="cloud", local=False, parameter_count_b=70)],
    )
    assert decision.ok
    assert decision.model_id == "cloud-big"


def test_router_quality_prefers_larger_and_explains():
    router = ModelRouter()
    decision = router.route(
        TaskRequirements(prefer="quality"),
        [
            ModelCapabilities(model_id="small", engine_key="ollama", local=True, parameter_count_b=2),
            ModelCapabilities(model_id="large", engine_key="ollama", local=True, parameter_count_b=30),
        ],
    )
    assert decision.model_id == "large"
    assert any("lower score" in reason for _, reason in decision.rejected)
    assert decision.to_dict()["reasons"]


def test_router_speed_prefers_smaller():
    router = ModelRouter()
    decision = router.route(
        TaskRequirements(prefer="speed"),
        [
            ModelCapabilities(model_id="small", engine_key="ollama", local=True, parameter_count_b=0.8),
            ModelCapabilities(model_id="large", engine_key="ollama", local=True, parameter_count_b=30),
        ],
    )
    assert decision.model_id == "small"


def test_router_reports_no_eligible_model_instead_of_guessing():
    router = ModelRouter()
    decision = router.route(
        TaskRequirements(needs_vision=True),
        [ModelCapabilities(model_id="text-only", engine_key="ollama", local=True, supports_vision=False)],
    )
    assert decision.ok is False
    assert decision.model_id == ""
    assert "no available model satisfies" in decision.reasons[0]


def test_router_requires_min_context_with_evidence():
    router = ModelRouter()
    decision = router.route(
        TaskRequirements(min_context=32000),
        [
            ModelCapabilities(model_id="short", engine_key="ollama", local=True, context_length=8192),
            ModelCapabilities(model_id="long", engine_key="ollama", local=True, context_length=131072),
        ],
    )
    assert decision.model_id == "long"


def test_router_fallback_only_applies_to_a_real_candidate():
    router = ModelRouter()
    candidates = [
        ModelCapabilities(
            model_id="text-only",
            engine_key="ollama",
            local=True,
            supports_vision=False,
        )
    ]
    kept = router.route_from_ids(
        TaskRequirements(needs_vision=True), candidates, fallback_model="text-only"
    )
    assert kept.model_id == "text-only"
    assert any("no model met all requirements" in reason for reason in kept.reasons)

    vanished = router.route_from_ids(
        TaskRequirements(needs_vision=True), candidates, fallback_model="not-installed"
    )
    assert vanished.ok is False

def test_describe_marks_embedding_only_from_probe(monkeypatch):
    monkeypatch.setattr(
        caps,
        "probe_ollama_show",
        lambda model, url: {"capabilities": ["embedding"]},
    )
    described = caps.describe("nomic-embed-text:latest", engine_key="ollama")
    assert described.supports_chat is False
    assert described.can_chat() is False
    assert described.to_dict()["supports_chat"] is False


def test_router_rejects_embedding_only_and_embedding_named_models():
    router = ModelRouter()
    candidates = [
        ModelCapabilities(
            model_id="nomic-embed-text:latest",
            engine_key="ollama",
            local=True,
            parameter_count_b=0.137,
            supports_chat=False,
        ),
        ModelCapabilities(
            model_id="nomic-embed-text:v2",
            engine_key="ollama",
            local=True,
            parameter_count_b=0.137,
        ),
        ModelCapabilities(
            model_id="qwen3.5:4b",
            engine_key="ollama",
            local=True,
            parameter_count_b=4.2,
            supports_chat=True,
        ),
    ]
    decision = router.route(TaskRequirements(), candidates)
    assert decision.model_id == "qwen3.5:4b"
    rejected = dict(decision.rejected)
    assert "chat: engine says unsupported" in rejected["nomic-embed-text:latest"]
    assert "chat: embedding-only model name" in rejected["nomic-embed-text:v2"]


def test_router_never_falls_back_to_embedding_model():
    router = ModelRouter()
    candidates = [
        ModelCapabilities(
            model_id="nomic-embed-text:latest",
            engine_key="ollama",
            local=True,
            supports_chat=False,
        )
    ]
    decision = router.route_from_ids(
        TaskRequirements(),
        candidates,
        fallback_model="nomic-embed-text:latest",
    )
    assert decision.ok is False


def test_available_models_exposes_embedding_chat_verdict(monkeypatch):
    payloads = {
        "nomic-embed-text:latest": {"capabilities": ["embedding"]},
        "qwen3.5:4b": {"capabilities": ["completion", "tools"]},
    }
    monkeypatch.setattr(caps, "probe_ollama_show", lambda model, url: payloads.get(model))
    engine = type("FakeEngine", (), {"list_models": lambda self: list(payloads)})()
    models = caps.available_models(engine, "ollama")
    verdicts = {m.model_id: m.supports_chat for m in models}
    assert verdicts == {"nomic-embed-text:latest": False, "qwen3.5:4b": True}
