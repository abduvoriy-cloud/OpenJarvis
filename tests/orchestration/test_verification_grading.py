"""End-to-end verification grading: a real tool's receipt drives the UI grade.

No mocks here. A real :class:`FileWriteTool` writes a real file through the real
:class:`ToolExecutor`, which mints the real receipt. The coordinator counts what
actually happened, and the server block turns that into the grade the UI shows.

This is the seam where overstatement used to live: an agent that answered from
the model alone could look "verified" while nothing was ever checked.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.agents._stubs import AgentResult
from openjarvis.core.types import (
    Conversation,
    ToolCall,
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    RECEIPT_CONTRACT_ID,
    RECEIPT_VERSION,
    VerificationReceipt,
    _RECEIPT_ISSUER_CAPABILITY,
    _issue_verification_receipt,
    _reset_issued_receipts,
    _reset_receipt_claims,
)
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.coordinator import OrchestrationCoordinator
from openjarvis.orchestration.planner import PlanStep
from openjarvis.server.routes import _orchestration_metadata
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.file_write import FileWriteTool


class _WriterAgent:
    """A specialist that reports whatever tool results it was handed."""

    def __init__(self, tool_results):
        self._tool_results = tool_results

    def run(self, goal, context=None, **_):
        return AgentResult(content="wrote it", tool_results=list(self._tool_results))


class _PlanningEngine:
    engine_id = "ollama"

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        return {"content": "done"}


def _write_through_executor(tmp_path, *, content: str):
    target = tmp_path / "note.txt"
    tool = FileWriteTool(allowed_dirs=[str(tmp_path)])
    executor = ToolExecutor([tool])
    return executor.execute(
        ToolCall(
            id="call_1",
            name="file_write",
            arguments=json.dumps(
                {"path": str(target), "content": content, "mode": "write"}
            ),
        )
    )


def _run_step_with(monkeypatch, tool_results):
    monkeypatch.setattr(
        coordinator_module, "available_models", lambda engine, engine_key="": []
    )
    coordinator = OrchestrationCoordinator(
        engine=_PlanningEngine(), model="qwen3.5:2b", engine_key="ollama"
    )
    coordinator._build_agent = lambda key, model: _WriterAgent(tool_results)
    step = PlanStep(index=1, goal="write the note", agent="writer", kind="write")
    return coordinator._run_step(
        step, agent_key="writer", model_id="qwen3.5:2b", conversation=Conversation()
    )


def test_a_verified_tool_receipt_grades_the_answer_verified(tmp_path, monkeypatch):
    result = _write_through_executor(tmp_path, content="hello\n")
    assert result.success is True
    assert result.verification.status.value == "verified"
    assert (tmp_path / "note.txt").read_text(encoding="utf-8") == "hello\n"

    outcome = _run_step_with(monkeypatch, [result])
    assert (outcome.verified, outcome.failed, outcome.unverified) == (1, 0, 0)

    block = _orchestration_metadata(
        {"orchestration": {"verified": outcome.ok, "steps": [outcome.to_dict()]}}
    )
    assert block["tool_evidence"] == "verified"
    assert block["verified_tools"] == 1


def test_a_tool_without_a_receipt_grades_unverified(tmp_path, monkeypatch):
    """A success flag is not evidence; the executor mints the receipt."""
    tool = FileWriteTool(allowed_dirs=[str(tmp_path)])
    raw = tool.execute(path=str(tmp_path / "raw.txt"), content="x\n", mode="write")
    assert raw.success is True
    assert raw.verification_receipt is None

    outcome = _run_step_with(monkeypatch, [raw])
    assert (outcome.verified, outcome.unverified) == (0, 1)

    block = _orchestration_metadata(
        {"orchestration": {"verified": outcome.ok, "steps": [outcome.to_dict()]}}
    )
    assert block["tool_evidence"] == "unverified"
    assert block["verified_tools"] == 0


def test_a_denied_write_never_grades_verified(tmp_path, monkeypatch):
    """The security gate refuses the write, and nothing may claim otherwise."""
    tool = FileWriteTool(allowed_dirs=[str(tmp_path / "elsewhere")])
    executor = ToolExecutor([tool])
    result = executor.execute(
        ToolCall(
            id="call_2",
            name="file_write",
            arguments=json.dumps(
                {"path": str(tmp_path / "denied.txt"), "content": "x", "mode": "write"}
            ),
        )
    )
    assert result.success is False
    assert not (tmp_path / "denied.txt").exists()

    outcome = _run_step_with(monkeypatch, [result])
    block = _orchestration_metadata(
        {"orchestration": {"verified": outcome.ok, "steps": [outcome.to_dict()]}}
    )
    assert block["tool_evidence"] != "verified"
    assert block["verified_tools"] == 0


def test_model_only_answer_grades_none(tmp_path, monkeypatch):
    outcome = _run_step_with(monkeypatch, [])
    block = _orchestration_metadata(
        {"orchestration": {"verified": outcome.ok, "steps": [outcome.to_dict()]}}
    )
    assert block["tool_evidence"] == "none"
    assert block["ok"] is True


# -- adversarial: a receipt object is not provenance -------------------------


def _clean_receipt_state():
    _reset_receipt_claims()
    _reset_issued_receipts()


def test_a_shape_forged_receipt_never_grades_verified(monkeypatch):
    """A hand-built ``VerificationReceipt`` is refused: only the mint record is."""
    _clean_receipt_state()
    forged = VerificationReceipt(
        receipt_version=RECEIPT_VERSION,
        contract_id=RECEIPT_CONTRACT_ID,
        receipt_id="forged-receipt",
        executor_instance="attacker",
        invocation_id="0000000000000001",
        tool_name="file_write",
        tool_call_id="call_1",
        issued_at=0.0,
        status=VerificationStatus.VERIFIED,
        verifier="file_write.read_back",
        evidence=(("content_read_back_matched", True),),
        execution_success=True,
    )
    result = ToolResult(
        tool_name="file_write",
        content="wrote it",
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="file_write.read_back",
            evidence={"content_read_back_matched": True},
        ),
    )
    result.verification_receipt = forged

    outcome = _run_step_with(monkeypatch, [result])
    assert (outcome.verified, outcome.failed, outcome.unverified) == (0, 0, 1)


def test_a_real_receipt_for_another_tool_is_refused(monkeypatch, tmp_path):
    """Provenance is bound to the tool; a file_write proof cannot certify git."""
    _clean_receipt_state()
    receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="real-executor",
        invocation_id="0000000000000002",
        tool_name="file_write",
        tool_call_id="call_2",
        verification=VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="file_write.read_back",
            evidence={"content_read_back_matched": True},
        ),
        trusted_verifier_id="file_write.read_back",
        execution_success=True,
    )
    assert receipt is not None
    result = ToolResult(
        tool_name="git_commit",
        content="committed",
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="file_write.read_back",
            evidence={"content_read_back_matched": True},
        ),
    )
    result.verification_receipt = receipt

    outcome = _run_step_with(monkeypatch, [result])
    assert (outcome.verified, outcome.unverified) == (0, 1)


def test_a_legitimate_receipt_still_grades_verified(tmp_path, monkeypatch):
    """The adversarial cases must not have broken the real path."""
    _clean_receipt_state()
    result = _write_through_executor(tmp_path, content="real\n")
    assert result.verification_receipt is not None

    outcome = _run_step_with(monkeypatch, [result])
    assert (outcome.verified, outcome.failed, outcome.unverified) == (1, 0, 0)
