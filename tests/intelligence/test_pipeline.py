"""The unified pipeline: stage order, evidence, clarification, memory writes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.intelligence import pipeline as pipeline_module
from openjarvis.intelligence.model_health import ModelHealthRegistry
from openjarvis.intelligence.pipeline import EVIDENCE_CONTRACT_ID, IntelligencePipeline
from openjarvis.memory.request_context import ProjectResolution
from openjarvis.orchestration.capabilities import ModelCapabilities


class _Memory:
    def __init__(
        self, *, project: str = "", hint: str = "", status: str = "single"
    ) -> None:
        self.resolution = ProjectResolution(project=project, status=status)
        self.planning_hint = hint
        self.latency_ms = 4.0

    @property
    def project(self) -> str:
        return self.resolution.project

    def to_dict(self):
        return {"project": self.project, "facts": 1, "episodes": 1}


class _Step:
    def __init__(self, index: int, *, verified: int = 1, blocked: bool = False) -> None:
        self.step = SimpleNamespace(index=index)
        self.verified = verified
        self.failed = 0
        self.unverified = 0
        self.blocked = blocked
        self.ok = not blocked
        self.tool_results = []


class _Result:
    def __init__(
        self, *, ok: bool = True, source: str = "model", blocked: bool = False
    ) -> None:
        self.answer = "the answer"
        self.ok = ok
        self.steps = [_Step(0, blocked=blocked)]
        self.conflicts = []
        self.needs_attention = [] if ok else ["step 0 failed"]
        self.synthesis = {"consistent": True}
        self.research = {}
        self.research_quality = {}
        self.plan = SimpleNamespace(source=source, steps=[object()], notes=())
        self.timings = {
            "plan_ms": 2.0,
            "steps_ms": 5.0,
            "synthesis_ms": 3.0,
            "total_ms": 10.0,
        }
        self.model_health = {}


class _Coordinator:
    def __init__(self, result=None, *, raises: Exception | None = None) -> None:
        self.result = result or _Result()
        self.raises = raises
        self.calls: list[tuple[str, dict]] = []

    def run(self, goal, **kwargs):
        self.calls.append((goal, kwargs))
        if self.raises is not None:
            raise self.raises
        return self.result


def _pipeline(**kwargs) -> IntelligencePipeline:
    return IntelligencePipeline(
        engine=kwargs.pop("engine", object()),
        model=kwargs.pop("model", "qwen3.5:2b"),
        engine_key="ollama",
        health=kwargs.pop("health", ModelHealthRegistry()),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# prepare
# ---------------------------------------------------------------------------


def test_prepare_reads_the_goal_and_records_stage_timings():
    prepared = _pipeline().prepare("Search for the latest release notes")
    assert prepared.understanding.intent == "research"
    assert prepared.understanding.requirements.needs_tools is True
    assert set(prepared.timings) == {"understand_ms", "memory_ms", "route_ms"}
    assert all(value >= 0 for value in prepared.timings.values())


def test_prepare_uses_the_request_memory_and_its_project():
    memory = _Memory(project="openjarvis", hint="Earlier decision: use markdown tables")
    prepared = _pipeline().prepare("add it to the docs", request_memory=memory)
    assert prepared.memory is memory
    assert prepared.memory_source == "request_context"
    assert prepared.project == "openjarvis"
    assert "use markdown tables" in prepared.planning_context


def test_prepare_merges_resolved_references_into_the_planning_context():
    history = [SimpleNamespace(role="user", content="calculate 37*48")]
    prepared = _pipeline().prepare("do it again", history=history)
    assert "refers to" in prepared.planning_context
    assert "37*48" in prepared.planning_context


def test_prepare_retrieves_when_a_provider_is_supplied():
    calls: list[str] = []

    class _Provider:
        def retrieve(self, query: str):
            calls.append(query)
            return _Memory(project="p", hint="remembered")

    prepared = _pipeline().prepare("what did we decide?", provider=_Provider())
    assert calls == ["what did we decide?"]
    assert prepared.memory_source == "provider"
    assert "remembered" in prepared.planning_context


def test_a_failed_retrieval_is_reported_not_silently_swallowed():
    class _Provider:
        def retrieve(self, query: str):
            raise RuntimeError("store offline")

    prepared = _pipeline().prepare("hello", provider=_Provider())
    assert prepared.memory is None
    assert "store offline" in prepared.memory_note


def test_no_context_is_recorded_as_unavailable():
    prepared = _pipeline().prepare("hello")
    assert prepared.memory is None
    assert prepared.memory_source == "unavailable"
    assert prepared.memory_note


def test_route_evidence_lists_candidates_and_the_decision(monkeypatch):
    candidates = [
        ModelCapabilities(
            model_id="qwen3.5:2b",
            engine_key="ollama",
            local=True,
            context_length=8192,
            parameter_count_b=2.0,
            supports_tools=True,
            source="probe",
        )
    ]
    monkeypatch.setattr(
        pipeline_module, "available_models", lambda engine, key="": candidates
    )
    prepared = _pipeline().prepare("Search the web for release notes")
    routing = prepared.routing
    assert routing["candidate_count"] == 1
    assert routing["decision"]["model"] == "qwen3.5:2b"
    assert routing["configured_model"] == "qwen3.5:2b"
    assert routing["applied"] is False


def test_simple_chat_is_classified_as_speed_sensitive():
    prepared = _pipeline().prepare("Hi Jarvis")
    assert prepared.understanding.requirements.prefer == "speed"


def test_fast_lane_2b_is_not_routed_without_explicit_enablement(monkeypatch):
    from openjarvis.core.config import JarvisConfig

    candidates = [
        ModelCapabilities(
            model_id="qwen3.5:2b",
            engine_key="ollama",
            local=True,
            context_length=8192,
            parameter_count_b=2.0,
            supports_tools=True,
            source="probe",
        ),
        ModelCapabilities(
            model_id="qwen3.5:4b",
            engine_key="ollama",
            local=True,
            context_length=8192,
            parameter_count_b=4.0,
            supports_tools=True,
            source="probe",
        ),
    ]
    monkeypatch.setattr(
        pipeline_module, "available_models", lambda engine, key="": candidates
    )
    prepared = _pipeline(model="qwen3.5:4b").prepare("Hi Jarvis")
    assert prepared.routing["fast_lane_enabled"] is False
    assert prepared.routing["decision"]["model"] == "qwen3.5:4b"

    config = JarvisConfig()
    config.learning.routing.enable_fast_lane = True
    enabled = _pipeline(model="qwen3.5:4b", config=config).prepare("Hi Jarvis")
    assert enabled.routing["fast_lane_enabled"] is True
    assert enabled.routing["decision"]["model"] == "qwen3.5:2b"


def test_deep_tier_is_not_routed_automatically_for_the_4b_default(monkeypatch):
    candidates = [
        ModelCapabilities(
            model_id="qwen3.5:4b",
            engine_key="ollama",
            local=True,
            context_length=16384,
            parameter_count_b=4.0,
            supports_tools=True,
            source="probe",
        ),
        ModelCapabilities(
            model_id="qwen3.5:9b",
            engine_key="ollama",
            local=True,
            context_length=16384,
            parameter_count_b=9.0,
            supports_tools=True,
            source="probe",
        ),
    ]
    monkeypatch.setattr(
        pipeline_module, "available_models", lambda engine, key="": candidates
    )
    prepared = _pipeline(model="qwen3.5:4b").prepare(
        "Use desktop_open_app to open Notepad"
    )
    assert prepared.routing["decision"]["model"] == "qwen3.5:4b"
    assert prepared.routing["applied"] is False


def test_route_records_a_probe_failure_instead_of_pretending():
    prepared = _pipeline(engine=None).prepare("hello")
    routing = prepared.routing
    # available_models on a None engine yields no candidates (or an error), but
    # the record must say which happened; it must never invent a model.
    if routing["probe_error"]:
        assert "probe failed" in routing["probe_error"]
    assert routing["decision"]["model"] in {"", "qwen3.5:2b"}


def test_a_read_only_constraint_installs_a_permission_check():
    prepared = _pipeline().prepare("Review src/app.py read-only; don't change anything")
    assert prepared.permission_check is not None

    class _WriteStep:
        kind = "write"
        goal = "save the file"

    assert "read-only" in (prepared.permission_check(_WriteStep()) or "")


def test_an_unconstrained_request_installs_no_permission_check():
    prepared = _pipeline().prepare("Summarise what HTTP is")
    assert prepared.permission_check is None


# ---------------------------------------------------------------------------
# execute / run
# ---------------------------------------------------------------------------


def test_execute_passes_project_and_context_to_the_coordinator():
    memory = _Memory(project="openjarvis", hint="hint")
    prepared = _pipeline().prepare("add a test", request_memory=memory)
    coordinator = _Coordinator()
    result = _pipeline().execute(prepared, coordinator=coordinator)
    _goal, kwargs = coordinator.calls[0]
    assert kwargs["project"] == "openjarvis"
    assert "hint" in kwargs["planning_context"]
    # The same retrieved block must reach the steps, not only the planner.
    assert kwargs["request_memory"] is memory
    assert result.answer == "the answer"


def test_execute_emits_one_evidence_record_with_every_stage():
    prepared = _pipeline().prepare("add a test to src/app.py")
    result = _pipeline().execute(prepared, coordinator=_Coordinator())
    evidence = result.evidence
    assert evidence["contract"] == EVIDENCE_CONTRACT_ID
    assert evidence["provenance"]["understanding"] == "heuristic"
    assert evidence["provenance"]["plan"] == "model"
    assert evidence["provenance"]["answer"] == "model"
    assert evidence["verification"]["ok"] is True
    for stage in (
        "understand_ms",
        "memory_ms",
        "route_ms",
        "execute_ms",
        "verify_ms",
        "remember_ms",
        "total_ms",
    ):
        assert stage in evidence["stages"]
        assert evidence["stages"][stage] >= 0


def test_total_ms_is_the_sum_of_measured_stages():
    prepared = _pipeline().prepare("hello")
    result = _pipeline().execute(prepared, coordinator=_Coordinator())
    stages = result.evidence["stages"]
    expected = (
        stages["understand_ms"]
        + stages["memory_ms"]
        + stages["route_ms"]
        + stages["execute_ms"]
        + stages["verify_ms"]
        + stages["remember_ms"]
    )
    assert stages["total_ms"] == pytest.approx(expected, abs=0.01)


def test_a_clarifying_run_never_calls_the_coordinator():
    coordinator = _Coordinator()
    result = _pipeline().run("do it again", coordinator=coordinator)
    assert coordinator.calls == []
    assert result.clarification
    assert result.answer == result.clarification
    assert result.orchestration is None
    assert result.evidence["request"]["clarification"] == result.clarification
    assert result.evidence["memory"]["write"]["written"] is False


def test_without_a_memory_backend_nothing_is_written_and_the_reason_is_recorded():
    prepared = _pipeline().prepare("add a test", request_memory=_Memory(project="p"))
    result = _pipeline().execute(prepared, coordinator=_Coordinator())
    write = result.evidence["memory"]["write"]
    assert write["written"] is False
    assert "no configuration" in write["reason"]


def test_a_verified_run_writes_one_episode(monkeypatch):
    captured: dict = {}

    class _Intelligence:
        pass

    def fake_record(intelligence, **kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(
        pipeline_module, "intelligence_from_config", lambda config: _Intelligence()
    )
    monkeypatch.setattr(pipeline_module, "record_completed_task", fake_record)

    prepared = _pipeline(config=object()).prepare(
        "add a test", request_memory=_Memory(project="openjarvis", status="single")
    )
    result = _pipeline(config=object()).execute(prepared, coordinator=_Coordinator())
    assert result.evidence["memory"]["write"]["written"] is True
    assert result.memory_record is not None
    assert captured["project"] == "openjarvis"
    assert captured["ok"] is True


def test_a_failed_run_is_never_filed_as_a_completed_task(monkeypatch):
    captured: dict = {}

    def refusing_record(intelligence, **kwargs):
        captured.update(kwargs)
        # The real policy refuses an unverified run; emulate that contract.
        return None if not kwargs.get("ok") or kwargs.get("failed") else object()

    monkeypatch.setattr(
        pipeline_module, "intelligence_from_config", lambda config: object()
    )
    monkeypatch.setattr(pipeline_module, "record_completed_task", refusing_record)
    prepared = _pipeline(config=object()).prepare(
        "add a test", request_memory=_Memory(project="p")
    )
    result = _pipeline(config=object()).execute(
        prepared, coordinator=_Coordinator(_Result(ok=False))
    )
    write = result.evidence["memory"]["write"]
    assert captured["ok"] is False
    assert write["written"] is False
    assert "not fully verified" in write["reason"]


def test_execute_lets_coordinator_failures_propagate_for_the_agent_to_degrade():
    prepared = _pipeline().prepare("hello")
    with pytest.raises(RuntimeError, match="planner stack down"):
        _pipeline().execute(
            prepared,
            coordinator=_Coordinator(raises=RuntimeError("planner stack down")),
        )


# ---------------------------------------------------------------------------
# Privacy routing: cloud only when requested and never with secret material
# ---------------------------------------------------------------------------


def _privacy_candidates():
    return [
        ModelCapabilities(
            model_id="qwen3.5:2b",
            engine_key="ollama",
            local=True,
            context_length=8192,
            parameter_count_b=2.0,
            supports_tools=True,
            source="probe",
        ),
        ModelCapabilities(
            model_id="cloud-big",
            engine_key="cloud",
            local=False,
            context_length=128000,
            parameter_count_b=100.0,
            supports_tools=True,
            source="probe",
        ),
    ]


def test_secret_request_never_routes_to_cloud_even_when_cloud_is_requested(monkeypatch):
    monkeypatch.setattr(
        pipeline_module, "available_models", lambda engine, key="": _privacy_candidates()
    )
    prepared = _pipeline().prepare(
        "Use the cloud to summarise this: sk-proj-ABCDEFGHIJKLMNOP123456"
    )
    assert prepared.understanding.requirements.allow_cloud is False
    assert prepared.understanding.constraint("sensitive_data") is not None
    decision = prepared.routing["decision"]
    assert decision["model"] == "qwen3.5:2b"
    rejected = [(item["model"], item["reason"]) for item in decision["rejected"]]
    assert ("cloud-big", "cloud model while local-only") in rejected


def test_cloud_request_without_secrets_can_consider_cloud(monkeypatch):
    monkeypatch.setattr(
        pipeline_module, "available_models", lambda engine, key="": _privacy_candidates()
    )
    prepared = _pipeline().prepare("Use the cloud to summarise this text")
    assert prepared.understanding.requirements.allow_cloud is True
    decision = prepared.routing["decision"]
    rejected_ids = [item["model"] for item in decision["rejected"]]
    assert "cloud-big" not in rejected_ids


def test_local_only_request_rejects_cloud_and_falls_back_to_local(monkeypatch):
    monkeypatch.setattr(
        pipeline_module, "available_models", lambda engine, key="": _privacy_candidates()
    )
    prepared = _pipeline().prepare("Use the cloud, local only please")
    assert prepared.understanding.requirements.allow_cloud is False
    decision = prepared.routing["decision"]
    assert decision["model"] == "qwen3.5:2b"
    rejected = [(item["model"], item["reason"]) for item in decision["rejected"]]
    assert ("cloud-big", "cloud model while local-only") in rejected
