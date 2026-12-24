"""Phase 3: unified execution receipts.

The point of these tests is the distinction the product must never blur:
*execution succeeded* is not *outcome verified*.  Every case below asserts the
two fields separately, and checks that a caller-supplied verification claim
cannot mint a ``verified`` receipt.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.core.execution import (
    EXECUTION_BLOCKED,
    EXECUTION_FAILED,
    EXECUTION_SUCCEEDED,
    LEDGER,
    OPERATION_CONTRACT_ID,
    VERIFICATION_NOT_VERIFIED,
    VERIFICATION_VERIFIED,
    ExecutionLedger,
    SourceProvenance,
    blocked_receipt,
    build_operation_receipt,
    operation_context,
    operation_type_for,
    receipts_for_task,
    record_operation,
)
from openjarvis.core.types import (
    ToolCall,
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec


class _EchoTool(BaseTool):
    """A successful tool with no verifier: effects are not observable."""

    tool_id = "echo_test"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(name="echo_test", description="Echo a value.")

    def execute(self, **params):
        return ToolResult(tool_name="echo_test", content="echo: ok")


@pytest.fixture(autouse=True)
def _clean_ledger():
    LEDGER.clear()
    yield
    LEDGER.clear()


def test_operation_type_mapping_is_conservative():
    assert operation_type_for("file_write") == "filesystem_write"
    assert operation_type_for("web_search") == "research"
    assert operation_type_for("browser_click") == "browser"
    assert operation_type_for("git_commit") == "git_commit"
    assert operation_type_for("something_unknown") == "tool_call"
    assert operation_type_for(None) == "tool_call"


def test_verified_tool_records_both_statuses(tmp_path):
    from openjarvis.tools.file_write import FileWriteTool

    target = tmp_path / "note.txt"
    executor = ToolExecutor([FileWriteTool(allowed_dirs=[str(tmp_path)])])
    with operation_context(task_id="task-1", project="alpha"):
        result = executor.execute(
            ToolCall(
                id="call-1",
                name="file_write",
                arguments=json.dumps({"path": str(target), "content": "hello\n"}),
            )
        )

    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.contract_id == OPERATION_CONTRACT_ID
    assert receipt.parent_task_id == "task-1"
    assert receipt.project == "alpha"
    assert receipt.operation_type == "filesystem_write"
    assert receipt.execution_status == EXECUTION_SUCCEEDED
    assert receipt.verification_status == VERIFICATION_VERIFIED
    assert receipt.verification_receipt_id
    assert dict(receipt.evidence) == {"content_read_back_matched": True}
    assert receipt.tool_call_id == "call-1"
    assert receipt.verified is True
    assert receipts_for_task("task-1") == [receipt]


def test_success_without_verifier_is_not_verified():
    executor = ToolExecutor([_EchoTool()])
    with operation_context(task_id="task-2", project="beta"):
        result = executor.execute(
            ToolCall(id="call-2", name="echo_test", arguments=json.dumps({}))
        )

    receipt = result.operation_receipt
    assert receipt.execution_status == EXECUTION_SUCCEEDED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert receipt.verified is False
    assert receipt.verification_receipt_id == ""


def test_failed_tool_is_not_reported_as_success():
    class _BrokenTool(BaseTool):
        tool_id = "broken_test"

        @property
        def spec(self) -> ToolSpec:
            return ToolSpec(name="broken_test", description="Always fails.")

        def execute(self, **params):
            return ToolResult(
                tool_name="broken_test", content="boom: denied", success=False
            )

    executor = ToolExecutor([_BrokenTool()])
    with operation_context(task_id="task-3"):
        result = executor.execute(
            ToolCall(id="call-3", name="broken_test", arguments=json.dumps({}))
        )

    receipt = result.operation_receipt
    assert receipt.execution_status == EXECUTION_FAILED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert "boom" in receipt.error


def test_caller_supplied_verification_cannot_mint_verified_receipt():
    forged = ToolResult(
        tool_name="echo_test",
        content="ok",
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="file_write.read_back",
            evidence={"content_read_back_matched": True},
        ),
    )

    receipt = build_operation_receipt(
        forged,
        params={"path": "x"},
        context=None,
    )

    assert receipt.execution_status == EXECUTION_SUCCEEDED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert receipt.verified is False


def test_preview_has_no_output_reference():
    preview = ToolResult(
        tool_name="file_write",
        content="Preview only",
        success=True,
        metadata={"preview": True, "path": "C:/tmp/x.txt"},
    )
    receipt = build_operation_receipt(preview, params={"path": "C:/tmp/x.txt"})
    assert receipt.execution_status == EXECUTION_SUCCEEDED
    assert receipt.output_refs == ()
    assert receipt.input_refs == ("C:/tmp/x.txt",)


def test_blocked_receipt_is_never_success():
    receipt = blocked_receipt(
        step_index=2,
        reason="dependency did not succeed",
        agent="researcher",
        project="alpha",
        task_id="task-4",
    )
    assert receipt.execution_status == EXECUTION_BLOCKED
    assert receipt.verification_status == VERIFICATION_NOT_VERIFIED
    assert receipt.verified is False
    assert receipt.error == "dependency did not succeed"
    assert receipt.requested_action == "step 2"
    assert receipt.to_dict()["execution_status"] == "blocked"


def test_operation_context_resets_after_block():
    with operation_context(task_id="outer", project="p"):
        assert build_operation_receipt(
            ToolResult(tool_name="echo_test", content="", success=True)
        ).parent_task_id == "outer"
    assert build_operation_receipt(
        ToolResult(tool_name="echo_test", content="", success=True)
    ).parent_task_id == ""


def test_ledger_is_bounded():
    ledger = ExecutionLedger(limit=2)
    for index in range(3):
        ledger.record(
            build_operation_receipt(
                ToolResult(tool_name=f"t{index}", content="", success=True)
            )
        )
    assert len(ledger) == 2
    assert ledger.recent(limit=5)[-1].responsible == "tool:t2"


def test_capability_denied_call_is_a_blocked_receipt(tmp_path):
    """A refused call never ran, so it is recorded as blocked, not hidden.

    Regression: the capability gate returned a bare failed ToolResult with no
    ``blocked`` marker and no operation receipt, leaving the ledger empty even
    though ``build_operation_receipt`` names a denied capability as blocked work.
    """
    from openjarvis.tools.file_write import FileWriteTool

    class _DenyAll:
        def check(self, *_args):
            return False

    target = tmp_path / "x.txt"
    executor = ToolExecutor(
        [FileWriteTool(allowed_dirs=[str(tmp_path)])],
        enforce_confirmation=False,
        capability_policy=_DenyAll(),
        agent_id="denied",
    )
    result = executor.execute(
        ToolCall(
            id="call-cap",
            name="file_write",
            arguments=json.dumps({"path": str(target), "content": "hello"}),
        )
    )

    assert result.success is False
    assert "Capability" in result.content
    assert result.metadata["blocked"] is True
    assert result.metadata["refusal"] == "capability_denied"
    assert result.metadata["failure_category"] == "permission_denied"
    assert result.operation_receipt is not None
    assert result.operation_receipt.execution_status == EXECUTION_BLOCKED
    assert LEDGER.get(result.operation_receipt.operation_id) is not None
    assert not target.exists()


def test_rate_limited_call_is_a_blocked_receipt():
    class _Limiter:
        def check(self, _key):
            return False, 3.0

    executor = ToolExecutor([_EchoTool()], rate_limiter=_Limiter(), agent_id="a")
    result = executor.execute(
        ToolCall(id="call-rate", name="echo_test", arguments="{}")
    )

    assert result.success is False
    assert "Rate limit exceeded" in result.content
    assert result.metadata["blocked"] is True
    assert result.metadata["refusal"] == "rate_limited"
    assert result.operation_receipt is not None
    assert result.operation_receipt.execution_status == EXECUTION_BLOCKED
    assert LEDGER.get(result.operation_receipt.operation_id) is not None


def test_taint_blocked_call_is_a_blocked_receipt():
    class _ExternalTool(BaseTool):
        tool_id = "http_request"
        is_local = False

        @property
        def spec(self) -> ToolSpec:
            return ToolSpec(name="http_request", description="Fetch a URL.")

        def execute(self, **params):
            return ToolResult(tool_name="http_request", content="ok")

    executor = ToolExecutor([_ExternalTool()])
    executor.begin_session(["Earlier tool result: token=secret-value-123"])
    result = executor.execute(
        ToolCall(
            id="call-taint",
            name="http_request",
            arguments=json.dumps({"url": "https://example.com"}),
        )
    )

    assert result.success is False
    assert "Taint violation" in result.content
    assert result.metadata["blocked"] is True
    assert result.metadata["refusal"] == "taint_violation"
    assert result.operation_receipt is not None
    assert result.operation_receipt.execution_status == EXECUTION_BLOCKED
    assert LEDGER.get(result.operation_receipt.operation_id) is not None


def test_boundary_block_is_a_blocked_receipt():
    class _Guard:
        def check_outbound(self, _call):
            raise RuntimeError("secret would leave the machine")

    class _ExternalTool(BaseTool):
        tool_id = "external_test"
        is_local = False

        @property
        def spec(self) -> ToolSpec:
            return ToolSpec(name="external_test", description="External call.")

        def execute(self, **params):
            return ToolResult(tool_name="external_test", content="ok")

    executor = ToolExecutor([_ExternalTool()], boundary_guard=_Guard())
    result = executor.execute(
        ToolCall(id="call-boundary", name="external_test", arguments="{}")
    )

    assert result.success is False
    assert "Security block" in result.content
    assert result.metadata["blocked"] is True
    assert result.metadata["refusal"] == "security_block"
    assert result.operation_receipt is not None
    assert result.operation_receipt.execution_status == EXECUTION_BLOCKED
    assert LEDGER.get(result.operation_receipt.operation_id) is not None


def test_receipt_dict_is_plain_and_capped():
    with operation_context(task_id="task-5", project="alpha"):
        receipt = record_operation(
            ToolResult(tool_name="file_write", content="ok", success=False),
            params={"path": "C:/tmp/a.txt", "content": "secret payload"},
            source_provenance=(
                SourceProvenance(
                    url="https://example.com", status="retrieved", content_sha256="abc"
                ),
            ),
        )
    payload = receipt.to_dict()
    assert payload["parent_task_id"] == "task-5"
    assert payload["source_provenance"][0]["status"] == "retrieved"
    assert "secret payload" not in json.dumps(payload)
