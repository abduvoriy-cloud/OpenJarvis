"""Phase 11: measured residency, cost-aware routing, and step metric feedback.

The behaviour under test is the reason Phase 11 exists. On the reference laptop
(RTX 2050, 4 GB VRAM) a model that does not fit decodes ~5x slower and every
switch costs a 13-21 s reload. Routing that cannot see that chooses the slowest
option for exactly the steps that use it most. These tests pin down the three
things that fix it: what is resident, what a call will cost, and that latencies
flow back into the registry routing reads.
"""

from __future__ import annotations

import pytest

from openjarvis.intelligence.model_health import ModelHealthRegistry
from openjarvis.orchestration.residency import (
    InferenceCost,
    ResidencyProbe,
    ResidencySnapshot,
    ResidentModel,
    VramState,
    costs_from,
)
from openjarvis.orchestration.router import ModelRouter, TaskRequirements

# -- residency probe -------------------------------------------------------


def test_vram_state_reports_free_and_unknown_safely():
    known = VramState(total_bytes=4 * 1024**3, used_bytes=1024**3, source="test")
    assert known.known is True
    assert known.free_bytes == 3 * 1024**3
    assert known.to_dict()["free_mb"] == pytest.approx(3072.0, abs=0.1)

    unknown = VramState()
    assert unknown.known is False
    assert unknown.free_bytes is None


def test_resident_model_reports_what_reached_vram():
    spilled = ResidentModel(
        model_id="qwen3.5:9b", size_bytes=6_710_000_000, vram_bytes=1_610_000_000
    )
    assert spilled.spills is True
    assert 0.2 < spilled.fit_ratio < 0.3

    whole = ResidentModel(
        model_id="tiny:1b", size_bytes=1_000_000_000, vram_bytes=1_000_000_000
    )
    assert whole.spills is False
    assert whole.fit_ratio == 1.0


def _fake_ps(payload):
    class _Response:
        status_code = 200

        def json(self):
            return payload

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, path):
            return _Response()

    return _Client


def test_residency_probe_reads_ps_and_matches_tags(monkeypatch):
    import httpx

    payload = {
        "models": [
            {
                "name": "qwen3.5:2b",
                "size": 3_120_572_657,
                "size_vram": 2_116_152_196,
                "context_length": 16384,
            }
        ]
    }
    monkeypatch.setattr(httpx, "Client", _fake_ps(payload))
    monkeypatch.setattr(
        "openjarvis.orchestration.residency.read_vram",
        lambda: VramState(
            total_bytes=4 * 1024**3, used_bytes=2103 * 1024**2, source="test"
        ),
    )
    probe = ResidencyProbe("http://127.0.0.1:11434")
    snapshot = probe.snapshot(fresh=True)
    assert snapshot.known is True
    assert snapshot.is_resident("qwen3.5:2b") is True
    # A different size tag is a different file: pricing it as resident would
    # hide a reload.
    assert snapshot.is_resident("qwen3.5:9b") is False
    assert snapshot.get("qwen3.5:9b") is None
    assert snapshot.get("qwen3.5:2b").spills is True
    assert snapshot.vram.known is True


def test_a_tagless_id_resolves_to_latest(monkeypatch):
    import httpx

    payload = {
        "models": [
            {
                "name": "qwen3.5:latest",
                "size": 10,
                "size_vram": 10,
                "context_length": 8192,
            }
        ]
    }
    monkeypatch.setattr(httpx, "Client", _fake_ps(payload))
    monkeypatch.setattr(
        "openjarvis.orchestration.residency.read_vram",
        lambda: VramState(source="test"),
    )
    snapshot = ResidencyProbe("http://x").snapshot(fresh=True)
    assert snapshot.is_resident("qwen3.5") is True
    assert snapshot.is_resident("qwen3.5:latest") is True


def test_residency_probe_caches_within_ttl(monkeypatch):
    calls = {"n": 0}

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, path):
            calls["n"] += 1

            class _R:
                status_code = 200

                def json(self):
                    return {"models": []}

            return _R()

    import httpx

    monkeypatch.setattr(httpx, "Client", _Client)
    monkeypatch.setattr(
        "openjarvis.orchestration.residency.read_vram",
        lambda: VramState(source="test"),
    )
    clock = {"t": 0.0}
    probe = ResidencyProbe("http://x", ttl=5.0, clock=lambda: clock["t"])
    probe.snapshot()
    probe.snapshot()
    assert calls["n"] == 1
    clock["t"] = 6.0  # past the TTL
    probe.snapshot()
    assert calls["n"] == 2
    probe.snapshot(fresh=True)  # fresh always re-reads
    assert calls["n"] == 3


def test_residency_probe_never_raises_when_server_is_down(monkeypatch):
    class _Boom:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, path):
            raise RuntimeError("connection refused")

    import httpx

    monkeypatch.setattr(httpx, "Client", _Boom)
    monkeypatch.setattr(
        "openjarvis.orchestration.residency.read_vram",
        lambda: VramState(source="test"),
    )
    snapshot = ResidencyProbe("http://x").snapshot(fresh=True)
    assert snapshot.known is False
    assert snapshot.resident_ids == ()


def test_residency_probe_without_a_base_url_is_unknown():
    snapshot = ResidencyProbe("").snapshot(fresh=True)
    assert snapshot.known is False


# -- what a call costs -----------------------------------------------------


def _snapshot(*models):
    return ResidencySnapshot(
        models={model.model_id: model for model in models},
        vram=VramState(total_bytes=4 * 1024**3, used_bytes=2 * 1024**3, source="test"),
        source="test",
    )


def test_costs_from_measures_a_known_model():
    health = ModelHealthRegistry()
    health.observe(
        "qwen3.5:2b", engine_key="ollama", latency_ms=3000, load_ms=10,
        decode_ms_per_token=32.0,
    )
    costs = costs_from(["qwen3.5:2b"], health=health, engine_key="ollama")
    cost = costs["qwen3.5:2b"]
    assert cost.known is True
    assert cost.decode_ms_per_token == pytest.approx(32.0, rel=0.2)
    # Not resident, so a call is priced with a reload.
    assert cost.resident is False
    assert cost.predict_seconds(100) > 0.0


def test_costs_from_refuses_an_unmeasured_model():
    """An unmeasured model must not be scored as if it were instant."""
    health = ModelHealthRegistry()
    health.observe("qwen3.5:2b", engine_key="ollama", latency_ms=3000,
                   load_ms=10, decode_ms_per_token=32.0)
    costs = costs_from(["qwen3.5:9b"], health=health, engine_key="ollama")
    assert costs == {}


def test_a_resident_model_is_priced_without_a_reload():
    health = ModelHealthRegistry()
    health.observe("qwen3.5:2b", engine_key="ollama", load_ms=20_000,
                   decode_ms_per_token=32.0)
    resident = costs_from(
        ["qwen3.5:2b"],
        health=health,
        engine_key="ollama",
        residency=_snapshot(
            ResidentModel(model_id="qwen3.5:2b", size_bytes=10, vram_bytes=10)
        ),
    )["qwen3.5:2b"]
    cold = costs_from(["qwen3.5:2b"], health=health, engine_key="ollama")["qwen3.5:2b"]
    assert resident.resident is True
    assert resident.predict_seconds(100) < cold.predict_seconds(100)


# -- cost-aware routing ----------------------------------------------------


def _candidates():
    from openjarvis.orchestration.capabilities import ModelCapabilities

    return [
        ModelCapabilities(
            model_id="qwen3.5:2b", engine_key="ollama", local=True,
            parameter_count_b=9.0, context_length=131072, supports_tools=True,
            source="test",
        ),
        ModelCapabilities(
            model_id="qwen3.5:2b-fast", engine_key="ollama", local=True,
            parameter_count_b=2.0, context_length=131072, supports_tools=True,
            source="test",
        ),
    ]


def test_router_prefers_the_cheaper_model_when_capability_is_close():
    """A 9x-slower model must not win just because it is bigger."""
    router = ModelRouter()
    costs = {
        "qwen3.5:2b": InferenceCost(
            model_id="qwen3.5:2b", load_ms=0.02, decode_ms_per_token=160.0,
            resident=False, source="measured",
        ),
        "qwen3.5:2b-fast": InferenceCost(
            model_id="qwen3.5:2b-fast", load_ms=0.02, decode_ms_per_token=18.0,
            resident=False, source="measured",
        ),
    }
    decision = router.route(
        TaskRequirements(needs_tools=True, prefer="quality"),
        _candidates(),
        costs=costs,
    )
    # Capability per second wins: the small model is ~9x cheaper and only
    # slightly less capable, so it serves a step it is eligible for.
    assert decision.model_id == "qwen3.5:2b-fast"
    assert decision.quality_limited is True
    assert decision.limited_from == "qwen3.5:2b"
    assert decision.cost is not None


def test_router_speed_mode_minimises_predicted_time():
    """Speed mode prices the reload too: a resident model can beat a faster one.

    A model that is already loaded and decodes at 20 ms/token finishes a
    ~160-token step well inside the ~20 s a cold start costs, so speed routing
    keeps it rather than paying a reload for a marginally quicker decode.
    """
    from openjarvis.orchestration.capabilities import ModelCapabilities

    router = ModelRouter()
    candidates = [
        ModelCapabilities(
            model_id="big-resident", engine_key="ollama", local=True,
            parameter_count_b=9.0, context_length=131072, supports_tools=True,
            source="test",
        ),
        ModelCapabilities(
            model_id="small-cold", engine_key="ollama", local=True,
            parameter_count_b=2.0, context_length=131072, supports_tools=True,
            source="test",
        ),
    ]
    costs = {
        "big-resident": InferenceCost(
            model_id="big-resident", load_ms=20_000, decode_ms_per_token=20.0,
            resident=True, source="measured",
        ),
        "small-cold": InferenceCost(
            model_id="small-cold", load_ms=20_000, decode_ms_per_token=10.0,
            resident=False, source="measured",
        ),
    }
    decision = router.route(
        TaskRequirements(needs_tools=True, prefer="speed"), candidates, costs=costs
    )
    assert decision.model_id == "big-resident"


def test_router_falls_back_to_capability_when_cost_is_incomplete():
    """Ranking one measured model against an unmeasured one rewards the unknown."""
    router = ModelRouter()
    costs = {
        "qwen3.5:2b-fast": InferenceCost(
            model_id="qwen3.5:2b-fast", decode_ms_per_token=18.0,
            resident=True, source="measured",
        ),
    }
    decision = router.route(
        TaskRequirements(needs_tools=True, prefer="quality"), _candidates(), costs=costs
    )
    # No cost evidence for the big model, so capability alone decides and the
    # winner is not claimed to be cost-driven.
    assert decision.model_id == "qwen3.5:2b"
    assert decision.quality_limited is False
    assert decision.cost is None


# -- metric feedback -------------------------------------------------------


def test_step_perf_reaches_the_model_health_registry():
    registry = ModelHealthRegistry()
    registry.observe(
        "qwen3.5:2b", engine_key="ollama", latency_ms=100, load_ms=18_000,
        decode_ms_per_token=31.0,
    )
    entry = registry.health("qwen3.5:2b", "ollama")
    assert entry.last_load_ms == pytest.approx(18_000.0)
    assert entry.avg_decode_ms_per_token == pytest.approx(31.0, rel=0.1)
