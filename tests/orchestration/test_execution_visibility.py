"""Phase 5 H: the execution surface can tell four states apart.

The frontend X-Ray footer renders ``orchestration.receipts`` one row per
operation. That only works if the summary exposes, per receipt, enough to
distinguish:

* **verified** - ran, and an independent check agreed,
* **executed** - ran, nothing checked it,
* **blocked** - never ran (denial, cancellation, dependency),
* **failed** - ran and did not complete.

This file pins the data the UI consumes. It does not and cannot verify the
rendering itself; that is stated in the report rather than claimed.
"""

from __future__ import annotations

from openjarvis.core.execution import LEDGER, operation_context, record_operation
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.orchestration.summary import summarise_orchestration
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec


class _Tool(BaseTool):
    def __init__(self, name: str, *, success: bool = True, confirm: bool = False) -> None:
        self.tool_id = name
        self._success = success
        self._confirm = confirm

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description="Test tool.",
            parameters={},
            requires_confirmation=self._confirm,
        )

    def execute(self, **params) -> ToolResult:
        return ToolResult(
            tool_name=self.tool_id, content="done", success=self._success
        )


def _block(task_id: str) -> dict:
    return {
        "verified": True,
        "task_id": task_id,
        "project": "alpha",
        "steps": [{"step": {"step": 1}, "agent": "worker"}],
        "needs_attention": [],
        "plan": {"source": "model", "steps": []},
    }


def _call(name: str) -> ToolCall:
    return ToolCall(id=f"call-{name}", name=name, arguments="{}")


def test_each_operation_state_is_reported_separately():
    LEDGER.clear()
    try:
        with operation_context(task_id="ui-task", project="alpha"):
            # executed, unverified
            record_operation(ToolResult(tool_name="file_read", content="x", success=True))
            # failed
            record_operation(ToolResult(tool_name="file_write", content="boom", success=False))
            # blocked by a denied confirmation
            ToolExecutor(
                [_Tool("dangerous", confirm=True)],
                interactive=True,
                confirm_callback=lambda _p: False,
            ).execute(_call("dangerous"))

        summary = summarise_orchestration({"orchestration": _block("ui-task")})
        receipts = summary["receipts"]
        by_execution = {receipt["execution_status"] for receipt in receipts}

        assert by_execution == {"succeeded", "failed", "blocked"}

        blocked = [r for r in receipts if r["execution_status"] == "blocked"][0]
        assert blocked["confirmation_id"].startswith("cfm_")

        succeeded = [r for r in receipts if r["execution_status"] == "succeeded"][0]
        # Executed is not verified: nothing independently checked the read.
        assert succeeded["verification_status"] == "not_verified"
        assert "confirmation_id" not in succeeded
    finally:
        LEDGER.clear()


def test_the_summary_counts_agree_with_the_rows_it_exposes():
    LEDGER.clear()
    try:
        with operation_context(task_id="count-task"):
            record_operation(ToolResult(tool_name="file_read", content="x", success=True))
            record_operation(ToolResult(tool_name="file_read", content="y", success=True))

        summary = summarise_orchestration({"orchestration": _block("count-task")})

        assert summary["receipts_summary"]["total"] == len(summary["receipts"])
        assert summary["receipts_summary"]["execution"]["succeeded"] == 2
    finally:
        LEDGER.clear()


def test_every_receipt_row_carries_the_identity_the_ui_shows():
    LEDGER.clear()
    try:
        with operation_context(task_id="id-task"):
            executor = ToolExecutor([_Tool("reader")])
            executor.execute(_call("reader"))

        summary = summarise_orchestration({"orchestration": _block("id-task")})
        receipt = summary["receipts"][0]

        for key in ("operation_id", "type", "requested_action", "execution_status", "verification_status"):
            assert receipt.get(key) is not None, key
        assert receipt["operation_id"]
        assert receipt["requested_action"].startswith("reader")
    finally:
        LEDGER.clear()


def test_a_run_that_ran_nothing_exposes_no_rows():
    summary = summarise_orchestration({"orchestration": _block("empty-task")})
    assert "receipts" not in summary
    # And it must not claim tool evidence it does not have.
    assert summary["tool_evidence"] == "none"
