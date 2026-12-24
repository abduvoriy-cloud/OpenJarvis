"""Phase 4 B at the coordinator boundary: rejection must happen *before* synthesis.

The unit tests pin the measurement. This file pins the wiring that makes the
measurement matter: a source the run decided does not address the question must
not reach the synthesis prompt, and the reduction the CLI and HTTP surfaces share
must say so. Asserting on the prompt is deliberate - "the irrelevant text was
removed from the answer afterwards" is not the same guarantee, because by then
the model has already read it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.execution import (
    SOURCE_RETRIEVED,
    OperationReceipt,
    SourceProvenance,
)
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import ToolResult
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.coordinator import OrchestrationCoordinator
from openjarvis.orchestration.planner import Plan, PlanStep
from openjarvis.orchestration.summary import summarise_orchestration

_WALL = "https://www.britannica.com/topic/Berlin-Wall"
_CAKE = "https://recipes.example.com/cake"


def _receipt(url: str, body: str, task: str) -> OperationReceipt:
    return OperationReceipt(
        contract_id="openjarvis.execution.v1",
        operation_id="op-" + task,
        parent_task_id=task,
        project="",
        operation_type="research",
        requested_action="web_search",
        execution_status="succeeded",
        verification_status="not_verified",
        verification_receipt_id="",
        timestamp=1796995200.0,
        responsible="tool:web_search",
        tool_call_id="call-1",
        source_provenance=(
            SourceProvenance(
                url=url,
                status=SOURCE_RETRIEVED,
                retrieved_at=1796995200.0,
                content_sha256=body[:12],
                detail="trafilatura",
            ),
        ),
    )


def _retrieved(url: str, body: str, task: str) -> ToolResult:
    return ToolResult(
        tool_name="web_search",
        content=body,
        operation_receipt=_receipt(url, body, task),
    )


@pytest.fixture
def _stub(monkeypatch):
    from openjarvis.orchestration.capabilities import ModelCapabilities

    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(model_id="qwen3.5:2b", source="live")
        ],
    )
    return monkeypatch


class _RecordingEngine:
    engine_id = "ollama"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, **kwargs):
        # The synthesis prompt is the one that carries the step results.
        self.prompts.append("\n".join(str(m.content) for m in messages))
        return {"content": "The Berlin Wall fell on 9 November 1989."}


def _run_two_step(stub) -> tuple[Any, _RecordingEngine]:
    engine = _RecordingEngine()
    step_one_text = (
        "The Berlin Wall fell on 9 November 1989. "
        f"See {_WALL} for the primary account.\n\n"
        "Chocolate cake is best baked at 180 degrees for 30 minutes. "
        f"See {_CAKE} for the recipe."
    )
    wall = _retrieved(
        _WALL,
        "Berlin Wall\n\nThe Berlin Wall fell on 9 November 1989.",
        "t-wall",
    )
    cake = _retrieved(
        _CAKE,
        "Chocolate cake\n\nBake the cake at 180 degrees for 30 minutes.",
        "t-cake",
    )
    calls: list[str] = []

    class _Agent(BaseAgent):
        agent_id = "native_react"

        def run(self, goal, context=None, **_):
            calls.append(goal)
            if len(calls) == 1:
                return AgentResult(content=step_one_text, tool_results=[wall, cake])
            return AgentResult(content="Step two summarised the findings.")

    stub.setattr(AgentRegistry, "contains", classmethod(lambda cls, k: True))
    stub.setattr(AgentRegistry, "get", classmethod(lambda cls, k: _Agent))
    stub.setattr(AgentRegistry, "keys", classmethod(lambda cls: ["native_react"]))

    coordinator = OrchestrationCoordinator(engine=engine, model="qwen3.5:2b")
    coordinator._build_agent = lambda key, model: _Agent(engine, model)
    plan = Plan(
        goal="When did the Berlin Wall fall?",
        steps=[
            PlanStep(index=1, goal="Find out when the Berlin Wall fell."),
            PlanStep(index=2, goal="Summarise the findings.", depends_on=(1,)),
        ],
    )
    coordinator._planner = type("P", (), {"plan": lambda self, goal, **k: plan})()
    result = coordinator.run("When did the Berlin Wall fall?")
    return result, engine


def test_irrelevant_source_text_never_reaches_the_synthesis_prompt(_stub):
    result, engine = _run_two_step(_stub)

    assert engine.prompts, "synthesis was not called, so this proves nothing"
    synthesis_prompt = engine.prompts[-1]
    assert "9 November 1989" in synthesis_prompt
    assert "Chocolate cake" not in synthesis_prompt
    assert "180 degrees" not in synthesis_prompt
    # The model is told material was withheld rather than silently given less.
    assert "withheld" in synthesis_prompt.lower()


def test_the_run_records_which_sources_it_refused_and_why(_stub):
    result, _engine = _run_two_step(_stub)
    quality = result.research_quality

    assert quality["checked"] is True
    rejected = {item["host"]: item["rejected"] for item in quality["rejected"]}
    assert "recipes.example.com" in rejected
    assert "none of the question's terms" in rejected["recipes.example.com"]
    assert "britannica.com" in {item["host"] for item in quality["usable"]}
    assert quality["withheld_from_synthesis"]


def test_claims_are_traced_to_the_passage_that_supports_them(_stub):
    result, _engine = _run_two_step(_stub)

    claims = result.research_quality["claims"]
    assert claims
    supported = [c for c in claims if c["verification"] == "supported"]
    assert supported
    assert supported[0]["source_url"] == _WALL
    assert supported[0]["passage_ref"].startswith("paragraph ")
    assert supported[0]["matched_terms"]


def test_the_shared_summary_reports_the_research_quality_block(_stub):
    result, _engine = _run_two_step(_stub)
    block = result.to_dict()
    summary = summarise_orchestration({"orchestration": block})

    assert summary is not None
    quality = summary["research_quality"]
    assert quality["sources_rejected"] >= 1
    assert quality["sources_verified"] == 0
    assert quality["claim_status"].get("supported", 0) >= 1
    assert quality["rejected"][0]["reason"]
    assert any("did not address the question" in line for line in summary["limitations"])


def test_research_quality_is_absent_when_nothing_external_was_read():
    from openjarvis.orchestration.relevance import assess_research

    assessment = assess_research("What is 2+2?", "4", [])
    assert assessment.to_dict() == {"checked": False}
    summary = summarise_orchestration(
        {"orchestration": {"steps": [], "research_quality": assessment.to_dict()}}
    )
    assert "research_quality" not in summary


def test_a_failed_retrieval_is_reported_but_never_used_as_support(_stub):
    from openjarvis.core.execution import SOURCE_RETRIEVAL_FAILED

    wall = _retrieved(
        _WALL,
        "Berlin Wall\n\nThe Berlin Wall fell on 9 November 1989.",
        "t-wall",
    )
    broken = ToolResult(
        tool_name="web_search",
        content="Failed to fetch: HTTP 503",
        success=False,
        operation_receipt=OperationReceipt(
            contract_id="openjarvis.execution.v1",
            operation_id="op-broken",
            parent_task_id="t-broken",
            project="",
            operation_type="research",
            requested_action="web_search",
            execution_status="succeeded",
            verification_status="not_verified",
            verification_receipt_id="",
            timestamp=1796995200.0,
            responsible="tool:web_search",
            tool_call_id="call-2",
            source_provenance=(
                SourceProvenance(
                    url="https://broken.example.org/wall",
                    status=SOURCE_RETRIEVAL_FAILED,
                    detail="HTTP 503",
                ),
            ),
        ),
    )

    from openjarvis.orchestration.relevance import assess_research

    assessment = assess_research(
        "When did the Berlin Wall fall?",
        "The Berlin Wall fell on 9 November 1989.",
        [wall, broken],
    )
    payload = assessment.to_dict()
    assert [item["host"] for item in payload["rejected"]] == ["broken.example.org"]
    assert "retrieval failed" in payload["rejected"][0]["rejected"]
    assert payload["claims"][0]["source_url"] == _WALL
    assert payload["claims"][0]["verification"] == "supported"


def test_the_block_is_plain_json_so_both_surfaces_see_the_same_bytes(_stub):
    result, _engine = _run_two_step(_stub)
    encoded = json.dumps(result.to_dict()["research_quality"])
    assert "term_coverage" in encoded
    for forbidden in ("confidence", "certainty"):
        assert forbidden not in encoded
