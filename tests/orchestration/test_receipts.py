"""Receipts drive the final answer's wording.

A tool receipt is the only proof that a call was independently verified. When
no receipt exists (``verified_tools == 0``), a sentence saying the work was
"verified" is the model's own text, not a tool result. These tests pin the
one rule that links receipt status to the final answer, the numeric and
research mismatches around it, and the bounded evidence block the trace keeps.

Every test here is a fixture or a scripted engine: no network, no desktop and
no real user files are touched.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.execution import (
    SOURCE_RETRIEVED,
    SOURCE_SEARCH_RESULT_ONLY,
    OperationReceipt,
    SourceProvenance,
)
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import (
    _RECEIPT_ISSUER_CAPABILITY,
    _issue_verification_receipt,
)
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.consistency import SynthesisCheck
from openjarvis.orchestration.coordinator import OrchestrationCoordinator
from openjarvis.orchestration.planner import Plan, PlanStep
from openjarvis.orchestration.research import check_research
from openjarvis.orchestration.summary import summarise_orchestration
from openjarvis.traces.collector import TraceCollector
from openjarvis.traces.store import TraceStore

_seq = 0


def _verified_calculator(content: str) -> ToolResult:
    """A calculator result carrying a genuinely minted receipt."""
    global _seq
    _seq += 1
    verification = VerificationResult(
        status=VerificationStatus.VERIFIED,
        verifier="calculator.recompute",
        evidence={"recomputed_value_matched": True},
    )
    result = ToolResult(
        tool_name="calculator",
        content=content,
        success=True,
        verification=verification,
    )
    result.verification_receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="receipts-test",
        invocation_id=f"receipts-calc-{_seq:08d}",
        tool_name="calculator",
        tool_call_id="call-1",
        verification=verification,
        trusted_verifier_id="calculator.recompute",
        execution_success=True,
    )
    return result


def _unverified(content: str = "42") -> ToolResult:
    return ToolResult(tool_name="calculator", content=content, success=True)


def _forged_verified(content: str = "1776") -> ToolResult:
    """A hand-built result that *claims* verified without a receipt."""
    return ToolResult(
        tool_name="calculator",
        content=content,
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="calculator.recompute",
            evidence={"recomputed_value_matched": True},
        ),
    )


def _receipt_result(*provenance: SourceProvenance) -> ToolResult:
    """A tool result with executor-style source provenance."""
    from openjarvis.core.execution import build_operation_receipt

    result = ToolResult(tool_name="web_search", content="", success=True)
    result.operation_receipt = build_operation_receipt(
        result, source_provenance=provenance
    )
    return result


def _retrieved(url: str, body: str) -> ToolResult:
    receipt = OperationReceipt(
        contract_id="openjarvis.execution.v1",
        operation_id="op-receipts",
        parent_task_id="t-receipts",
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
    return ToolResult(tool_name="web_search", content=body, operation_receipt=receipt)


class _Engine:
    engine_id = "test"

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        return {"content": "", "usage": {}}


@pytest.fixture(autouse=True)
def _local_only_models(monkeypatch):
    from openjarvis.orchestration.capabilities import ModelCapabilities

    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(model_id="qwen3.5:2b", engine_key="test", source="test")
        ],
    )


def _run(
    content: str,
    *,
    tool_results=(),
    goal: str = "compute the result",
):
    @AgentRegistry.register("receipt_agent")
    class _Agent(BaseAgent):
        agent_id = "receipt_agent"

        def run(self, input, context=None, **kwargs):
            return AgentResult(content=content, tool_results=list(tool_results))

    coord = OrchestrationCoordinator(
        engine=_Engine(), model="qwen3.5:2b", engine_key="test", tools=[]
    )
    plan = Plan(
        goal=goal,
        steps=(PlanStep(index=1, goal=goal, agent="receipt_agent"),),
        source="test",
    )
    coord._planner = type("P", (), {"plan": lambda self, g, **k: plan})()
    return coord.run(goal)


# -- the receipt-status rule ------------------------------------------------


def test_verification_claim_rule_requires_at_least_one_verified_tool():
    from openjarvis.core.verification import (
        verification_claim_allowed,
        verification_status_label,
    )

    assert verification_claim_allowed(verified_tools=0) is False
    assert verification_claim_allowed(verified_tools=1) is True
    # Truthy non-integers must never pass for a verified count.
    assert verification_claim_allowed(verified_tools=True) is False
    assert verification_claim_allowed(verified_tools="1") is False

    assert verification_status_label() == "none"
    assert verification_status_label(verified_tools=0, unverified_tools=1) == "unverified"
    assert verification_status_label(verified_tools=1, unverified_tools=1) == "unverified"
    assert verification_status_label(verified_tools=1, failed_tools=1) == "failed"
    assert verification_status_label(verified_tools=1) == "verified"


# -- verification claims in the answer -------------------------------------


def test_a_verified_claim_without_any_verified_receipt_is_unsupported():
    from openjarvis.orchestration.consistency import (
        check_verification_claims,
        verification_claims_in,
    )

    answer = "I computed the result and independently verified it: 42."
    assert verification_claims_in(answer)

    check = check_verification_claims(
        answer, verified_tools=0, unverified_tools=1, failed_tools=0
    )
    assert check.checked is True
    assert check.consistent is False
    assert check.claims
    assert "no tool call" in check.reason()
    assert check.caveat()
    payload = check.to_dict()
    assert payload["consistent"] is False
    assert payload["verified_tools"] == 0
    assert isinstance(payload["claims"], list)


def test_negated_and_machine_notice_verification_words_are_not_claims():
    from openjarvis.orchestration.consistency import (
        check_verification_claims,
        verification_claims_in,
    )

    for text in (
        "The tool result is not verified; treat it as unverified.",
        "The calculation could not be independently verified, so do not rely on it.",
        "Verification notice: the model's synthesis stated 14,208, which matches "
        "no independently verified tool result.",
        "Note: no tool call in this run was independently verified, so any claim "
        "above is the model's own text.",
    ):
        assert verification_claims_in(text) == [], text
        check = check_verification_claims(text, verified_tools=0)
        assert check.consistent is True, text


def test_a_verified_claim_is_consistent_when_a_receipt_backed_call_exists():
    from openjarvis.orchestration.consistency import (
        check_verification_claims,
        verification_claims_in,
    )

    check = check_verification_claims(
        "The calculator result 1776 is verified.", verified_tools=1
    )
    assert check.checked is True
    assert check.consistent is True
    assert check.claims
    assert "independently confirmed" in verification_claims_in(
        "The result was independently confirmed."
    )


def test_empty_answer_makes_no_claim():
    from openjarvis.orchestration.consistency import check_verification_claims

    check = check_verification_claims("", verified_tools=0)
    assert check.claims == ()
    assert check.consistent is True


# -- numeric / receipt boundaries ------------------------------------------


def test_a_forged_verified_result_is_not_numeric_evidence():
    from openjarvis.orchestration.consistency import verified_numeric_outputs

    assert verified_numeric_outputs([_forged_verified("1776")]) == []
    # Real receipts still count.
    assert verified_numeric_outputs([_verified_calculator("1776")]) == [1776.0]


def test_numeric_synthesis_check_is_not_checked_without_verified_values():
    check = SynthesisCheck(checked=False, consistent=True)
    assert check.reason() == ""
    assert check.to_dict()["verified_values"] == []


# -- coordinator end-to-end -------------------------------------------------


def test_coordinator_denies_a_verified_claim_when_tools_are_unverified():
    result = _run(
        "The calculation was independently verified: 42.",
        tool_results=[_unverified("42")],
    )
    # The model's words are kept; one machine-generated note is appended.
    assert "independently verified: 42" in result.answer
    assert "no tool call" in result.answer.lower()
    assert result.verification_claims["consistent"] is False
    assert result.verification_claims["verified_tools"] == 0
    assert result.verification_claims["unverified_tools"] == 1


def test_coordinator_denies_a_verified_claim_for_a_forged_receipt():
    result = _run(
        "The calculator result 1776 is verified.",
        tool_results=[_forged_verified("1776")],
    )
    assert "no tool call" in result.answer.lower()
    assert result.verification_claims["consistent"] is False
    assert result.verification_claims["verified_tools"] == 0
    assert result.verification_claims["unverified_tools"] == 1


def test_coordinator_keeps_a_verified_claim_when_a_real_receipt_exists():
    result = _run(
        "The verified result is 1776.",
        tool_results=[_verified_calculator("1776")],
    )
    assert result.verification_claims["consistent"] is True
    assert result.verification_claims["verified_tools"] == 1
    assert "no tool call in this run was independently verified" not in result.answer
    summary = summarise_orchestration({"orchestration": result.to_dict()})
    assert summary["tool_evidence"] == "verified"


def test_unsupported_verification_claim_surfaces_in_the_shared_summary():
    result = _run(
        "The outcome was verified: 42.",
        tool_results=[_unverified("42")],
    )
    summary = summarise_orchestration({"orchestration": result.to_dict()})
    claims = summary.get("verification_claims")
    assert isinstance(claims, dict)
    assert claims["consistent"] is False
    assert claims["verified_tools"] == 0
    assert any(
        "verification" in line.lower() and "no tool call" in line.lower()
        for line in summary.get("limitations", [])
    )


def test_coordinator_flags_an_invented_source_in_the_answer():
    page = _retrieved(
        "https://example.test/wall",
        "Berlin Wall\n\nThe Berlin Wall fell on 9 November 1989.",
    )
    result = _run(
        "According to https://ghost.example/page, the Berlin Wall fell in 1989.",
        tool_results=[page],
        goal="When did the Berlin Wall fall?",
    )
    assert result.research["unknown_citations"] == ["https://ghost.example/page"]
    assert "Source notice:" in result.answer
    assert "ghost.example" in result.answer
    assert result.research_quality["claim_status"].get("cited_unretrieved", 0) >= 1


# -- research: unknown citations -------------------------------------------


def test_research_flags_a_cited_url_the_run_never_saw():
    tool_results = [
        _receipt_result(
            SourceProvenance(url="https://example.test/read", status=SOURCE_RETRIEVED)
        )
    ]
    answer = (
        "According to https://invented.example/claim, X is true. "
        "See https://example.test/read for the full page."
    )
    check = check_research(answer, tool_results)
    assert check.checked is True
    assert check.unknown_citations == ["https://invented.example/claim"]
    assert "unknown_citations" in check.to_dict()
    assert check.to_dict()["unknown_citations"] == ["https://invented.example/claim"]
    caveat = check.caveat()
    assert "invented.example" in caveat
    assert "never appeared" in caveat


def test_research_known_retrieved_citation_is_not_unknown():
    tool_results = [
        _receipt_result(
            SourceProvenance(url="https://example.test/read", status=SOURCE_RETRIEVED)
        )
    ]
    check = check_research("See https://example.test/read for details.", tool_results)
    assert check.unknown_citations == []
    assert check.unretrieved_citations == []
    assert check.caveat() == ""


def test_research_mention_caveat_still_wins_for_search_only_citations():
    tool_results = [
        _receipt_result(
            SourceProvenance(
                url="https://example.test/notes",
                status=SOURCE_SEARCH_RESULT_ONLY,
            )
        )
    ]
    check = check_research(
        "According to https://example.test/notes, the release adds X.", tool_results
    )
    assert check.unretrieved_citations == ["https://example.test/notes"]
    assert check.unknown_citations == []
    assert "appeared only in search results" in check.caveat()


def test_an_unknown_cited_url_is_not_supported_by_an_unrelated_source():
    from openjarvis.orchestration.relevance import assess_research

    page = _retrieved(
        "https://example.test/wall",
        "Berlin Wall\n\nThe Berlin Wall fell on 9 November 1989.",
    )
    answer = (
        "According to https://ghost.example/history, the Berlin Wall fell in "
        "November 1989."
    )
    assessment = assess_research("When did the Berlin Wall fall?", answer, [page])
    assert assessment.claims
    claim = assessment.claims[0]
    assert claim.verification == "cited_unretrieved"
    assert claim.source_url == "https://ghost.example/history"


# -- trace evidence ---------------------------------------------------------


class _TraceAgent(BaseAgent):
    agent_id = "trace_evidence_agent"

    def __init__(self, metadata):
        self._metadata = dict(metadata)

    def run(self, input, context=None, **kwargs):
        return AgentResult(content="done", turns=1, metadata=dict(self._metadata))


def _orchestration_metadata(**overrides):
    block = {
        "verified": True,
        "steps": [
            {
                "step": {"step": 1},
                "agent": "receipt_agent",
                "verified_tools": 1,
                "failed_tools": 0,
                "unverified_tools": 0,
            }
        ],
        "synthesis": {
            "checked": True,
            "consistent": False,
            "conflicts": ["14,208"],
            "verified_values": ["3552"],
            "withheld": True,
        },
        "research": {
            "checked": True,
            "retrieved": ["https://example.test/a"],
            "mentioned_only": [],
            "unretrieved_citations": [],
            "unknown_citations": ["https://ghost.example/x"],
        },
    }
    block.update(overrides)
    return {"orchestration": block}


def test_trace_records_a_bounded_evidence_block(tmp_path: Path):
    store = TraceStore(tmp_path / "traces.db")
    collector = TraceCollector(
        _TraceAgent(_orchestration_metadata()), store=store
    )
    collector.run("what did the tools establish?")

    trace = collector.last_trace
    assert trace is not None
    evidence = trace.metadata.get("evidence")
    assert isinstance(evidence, dict)
    assert evidence["tool_evidence"] == "verified"
    assert evidence["verified_tools"] == 1
    assert evidence["synthesis"] == {
        "consistent": False,
        "withheld": True,
        "conflicts": ["14,208"],
    }
    assert evidence["research"]["unknown_citations"] == 1
    persisted = store.get(trace.trace_id)
    assert persisted is not None
    assert persisted.metadata["evidence"] == evidence
    store.close()


def test_trace_evidence_never_upgrades_an_unverified_run(tmp_path: Path):
    store = TraceStore(tmp_path / "traces.db")
    metadata = _orchestration_metadata(
        verified=False,
        steps=[
            {
                "step": {"step": 1},
                "agent": "receipt_agent",
                "verified_tools": 0,
                "failed_tools": 0,
                "unverified_tools": 1,
            }
        ],
    )
    collector = TraceCollector(_TraceAgent(metadata), store=store)
    collector.run("unverified run")

    trace = collector.last_trace
    assert trace is not None
    evidence = trace.metadata["evidence"]
    assert evidence["tool_evidence"] == "unverified"
    assert evidence["verified_tools"] == 0
    assert evidence["unverified_tools"] == 1
    store.close()


def test_trace_without_orchestration_metadata_has_no_evidence_block(tmp_path: Path):
    store = TraceStore(tmp_path / "traces.db")
    collector = TraceCollector(_TraceAgent({}), store=store)
    collector.run("plain chat")

    trace = collector.last_trace
    assert trace is not None
    assert "evidence" not in trace.metadata
    store.close()
