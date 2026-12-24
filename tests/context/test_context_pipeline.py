"""Reasoning pipeline integration: optional context, observability, safety."""

from __future__ import annotations

import json
from types import SimpleNamespace

from openjarvis.intelligence.model_health import ModelHealthRegistry
from openjarvis.intelligence.pipeline import IntelligencePipeline
from openjarvis.memory.request_context import ProjectResolution


class _Coordinator:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.result = SimpleNamespace(
            answer="the answer",
            ok=True,
            steps=[SimpleNamespace(index=0, verified=1, failed=0, unverified=0, blocked=False, ok=True)],
            conflicts=[],
            needs_attention=[],
            synthesis={"consistent": True},
            research={},
            research_quality={},
            plan=SimpleNamespace(source="model", steps=[object()], notes=()),
            timings={"plan_ms": 1.0, "steps_ms": 2.0, "synthesis_ms": 1.0, "total_ms": 4.0},
            model_health={},
        )

    def run(self, goal, **kwargs):
        self.calls.append((goal, kwargs))
        return self.result


class _Memory:
    def __init__(self, project: str = "") -> None:
        self.resolution = ProjectResolution(project=project, status="single")
        self.planning_hint = ""
        self.latency_ms = 1.0

    @property
    def project(self) -> str:
        return self.resolution.project

    def to_dict(self):
        return {"project": self.project, "facts": 1}


def _pipeline(context_provider=None) -> IntelligencePipeline:
    return IntelligencePipeline(
        engine=SimpleNamespace(engine_id="stub", scripted=True),
        model="qwen3.5:4b",
        engine_key="stub",
        health=ModelHealthRegistry(),
        context_provider=context_provider,
    )


class TestPipelineWithoutProvider:
    def test_no_context_key_timing_or_evidence_when_unused(self) -> None:
        pipeline = _pipeline()
        prepared = pipeline.prepare("Search for the latest release notes")
        assert set(prepared.timings) == {"understand_ms", "memory_ms", "route_ms"}
        assert "context" not in prepared.to_dict()
        assert prepared.context_provider_used is False
        assert prepared.planning_context == ""
        coordinator = _Coordinator()
        result = pipeline.execute(prepared, coordinator=coordinator)
        assert "context" not in result.evidence
        assert "context_ms" not in result.evidence["stages"]
        assert "planning_context" not in coordinator.calls[0][1] or (
            coordinator.calls[0][1]["planning_context"] == ""
        )


class TestPipelineWithContext:
    def test_prepare_adds_timing_planning_evidence_and_observability(self, ctx) -> None:
        ctx.engine.remember(
            "Alpha release is planned for March",
            category="goal",
            project="alpha",
        )
        ctx.engine.remember(
            "Imported alpha release note",
            category="knowledge",
            project="alpha",
            provenance="imported",
        )
        pipeline = _pipeline(context_provider=ctx.engine)
        prepared = pipeline.prepare(
            "What is the alpha release plan?",
            request_memory=_Memory("alpha"),
        )
        assert "context_ms" in prepared.timings
        assert prepared.timings["context_ms"] >= 0
        assert set(prepared.timings) >= {
            "understand_ms",
            "memory_ms",
            "context_ms",
            "route_ms",
        }
        assert prepared.context_provider_used is True
        assert prepared.context is not None
        assert "Alpha release is planned for March" in prepared.planning_context
        assert "Imported alpha release note" not in prepared.planning_context
        assert "authoritative records only" in prepared.planning_context

        observability = prepared.context_observability
        blob = json.dumps(observability)
        assert "Alpha release is planned for March" not in blob
        assert "Imported alpha release note" not in blob
        retrieval = observability["retrieval"]
        assert retrieval["count"] >= 1
        assert "latency_ms" in retrieval
        assert "tokens" in retrieval
        assert retrieval["provenance_distribution"]

        coordinator = _Coordinator()
        result = pipeline.execute(prepared, coordinator=coordinator)
        assert "context" in result.evidence
        assert "context_ms" in result.evidence["stages"]
        assert (
            "Alpha release is planned for March"
            in coordinator.calls[0][1]["planning_context"]
        )
        blob = json.dumps(result.evidence)
        assert "Alpha release is planned for March" not in blob

    def test_prepare_accepts_per_call_context_provider(self, ctx) -> None:
        ctx.engine.remember("Beta goal is launch", category="goal", project="beta")
        pipeline = _pipeline()
        prepared = pipeline.prepare(
            "What is the beta goal?",
            project="beta",
            context_provider=ctx.engine,
        )
        assert prepared.context_provider_used is True
        assert "Beta goal is launch" in prepared.planning_context

    def test_provider_failure_does_not_break_prepare(self) -> None:
        class Broken:
            def retrieve_for_request(self, *args, **kwargs):
                raise RuntimeError("context store unavailable")

        prepared = _pipeline(context_provider=Broken()).prepare("hello there")
        assert prepared.context_source == "error"
        assert "context retrieval failed" in prepared.context_note
        assert "context_ms" in prepared.timings
        assert prepared.context is None
        assert prepared.context_observability["source"] == "error"

    def test_provider_returning_dict_only_exposes_safe_fields(self) -> None:
        class DictProvider:
            def retrieve_for_request(self, query, **kwargs):
                return {
                    "count": 1,
                    "tokens": 5,
                    "record_ids": ["abc"],
                    "text": "SECRET SHOULD NOT SURFACE",
                    "items": [{"text": "SECRET SHOULD NOT SURFACE"}],
                }

        prepared = _pipeline(context_provider=DictProvider()).prepare("hello")
        obs = prepared.context_observability
        assert obs["retrieval"]["count"] == 1
        assert "SECRET SHOULD NOT SURFACE" not in json.dumps(obs)

    def test_non_authoritative_context_never_enters_planning_block(self, ctx) -> None:
        ctx.engine.remember(
            "Inferred alpha release preference",
            category="preference",
            project="alpha",
            provenance="unverified_inference",
        )
        prepared = _pipeline(context_provider=ctx.engine).prepare(
            "alpha release preference",
            project="alpha",
        )
        assert "Inferred alpha release preference" not in prepared.planning_context
        assert prepared.context.dropped_by_authority >= 1 or prepared.context.withheld >= 1

    def test_context_conflict_is_stated_in_planning_block_not_resolved(self, ctx) -> None:
        ctx.engine.remember("Deploy target is staging", category="decision", project="alpha")
        ctx.engine.remember("Deploy target is production", category="decision", project="alpha")
        prepared = _pipeline(context_provider=ctx.engine).prepare(
            "deploy target", project="alpha"
        )
        assert "CONFLICT" in prepared.planning_context
        assert "do not choose a value" in prepared.planning_context
        assert ctx.engine.conflicts(project="alpha")
