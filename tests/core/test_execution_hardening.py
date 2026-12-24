"""Phase 5 C: execution reliability - cancellation, correlation, retry safety.

Three properties are checked here, and each is stated in terms of what the code
can actually guarantee:

* **Cancellation** stops work from *starting*. Python cannot kill a running
  function, so the test asserts the honest half: after ``cancel()`` no tool runs,
  and the refusal is durable as a blocked receipt rather than a silent no-op.
* **Correlation** joins one task, one operation and one failure by id, so a
  failure can be traced to the call that produced it.
* **Retry safety** refuses to retry an operation that may already have taken
  effect, and never loses the first failure when a retry succeeds - the latter
  is covered in ``tests/orchestration/test_dependency_scheduler.py`` and is not
  duplicated here.
"""

from __future__ import annotations

import json
import time
from typing import Any

from openjarvis.core.execution import LEDGER, operation_context
from openjarvis.core.failures import (
    classify_failure,
    correlation_id,
    retry_can_duplicate_effect,
    retry_safety_for,
)
from openjarvis.core.history import HistoryStore
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec


class _Tool(BaseTool):
    def __init__(
        self,
        name: str = "reader",
        *,
        requires_confirmation: bool = False,
        outcome: Any = None,
        sleep: float = 0.0,
        timeout: float | None = None,
        success: bool = True,
    ) -> None:
        self.tool_id = name
        self.calls: list[dict[str, Any]] = []
        self._requires_confirmation = requires_confirmation
        self._outcome = outcome
        self._sleep = sleep
        self._timeout = timeout
        self._success = success

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description="Test tool.",
            parameters={},
            requires_confirmation=self._requires_confirmation,
            timeout_seconds=self._timeout,
        )

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(params)
        if self._outcome is not None:
            raise self._outcome
        if self._sleep:
            time.sleep(self._sleep)
        return ToolResult(
            tool_name=self.tool_id, content="read ok", success=self._success
        )


def _call(name: str = "reader", params: dict | None = None) -> ToolCall:
    return ToolCall(id=f"call-{name}", name=name, arguments=json.dumps(params or {}))


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------


def test_a_cancelled_executor_runs_no_new_work():
    tool = _Tool(requires_confirmation=True)
    executor = ToolExecutor(
        [tool], interactive=True, confirm_callback=lambda _p: True
    )
    executor.cancel("user pressed stop")

    result = executor.execute(_call())

    assert result.success is False
    assert "cancelled before it ran" in result.content
    assert "user pressed stop" in result.content
    assert result.metadata["blocked"] is True
    assert result.metadata["failure_category"] == "process_interrupted"
    assert result.metadata["refusal"] == "cancelled"
    assert tool.calls == []
    assert result.operation_receipt.execution_status == "blocked"


def test_cancelling_while_the_human_decides_does_not_start_the_work():
    tool = _Tool(requires_confirmation=True)
    executor = ToolExecutor([tool], interactive=True)

    def approve_after_cancel(_prompt: str) -> bool:
        executor.cancel("request aborted")
        return True  # approval arrived too late to matter

    executor._confirm_callback = approve_after_cancel
    result = executor.execute(_call())

    assert result.success is False
    assert result.metadata["refusal"] == "cancelled"
    assert tool.calls == []


def test_a_cancelled_read_is_refused_too():
    """Cancellation is about the task, not about whether a call had side effects."""
    tool = _Tool("reader")
    executor = ToolExecutor([tool])
    executor.cancel()

    result = executor.execute(_call())

    assert result.success is False
    assert tool.calls == []


def test_work_finished_before_the_cancel_keeps_its_evidence():
    tool = _Tool("reader")
    executor = ToolExecutor([tool])

    done = executor.execute(_call())
    executor.cancel("later")
    after = executor.execute(_call())

    assert done.success is True
    assert done.operation_receipt.execution_status == "succeeded"
    assert LEDGER.get(done.operation_receipt.operation_id) is not None
    assert after.metadata["blocked"] is True


# ---------------------------------------------------------------------------
# Timeouts and errors carry a category
# ---------------------------------------------------------------------------


def test_a_hung_tool_is_bounded_and_categorised():
    tool = _Tool("slow", sleep=1.0, timeout=0.1)
    executor = ToolExecutor([tool], default_timeout=0.1)

    started = time.perf_counter()
    result = executor.execute(_call("slow"))
    elapsed = time.perf_counter() - started

    assert result.success is False
    assert result.metadata["failure_category"] == "timeout"
    assert result.metadata["timeout_seconds"] == 0.1
    assert elapsed < 1.0
    failure = classify_failure(
        error=result.content,
        tool_name="slow",
        execution_status=result.operation_receipt.execution_status,
    )
    assert failure is not None and failure.category == "timeout"


def test_an_exception_is_categorised_as_a_tool_error():
    tool = _Tool("boom", outcome=RuntimeError("kaboom"))
    result = ToolExecutor([tool]).execute(_call("boom"))

    assert result.success is False
    assert result.metadata["failure_category"] == "tool_error"
    assert "kaboom" in result.content


# ---------------------------------------------------------------------------
# Correlation
# ---------------------------------------------------------------------------


def test_one_task_joins_the_receipt_to_the_failure():
    tool = _Tool("reader", success=False)
    executor = ToolExecutor([tool])

    with operation_context(task_id="task-abc", project="alpha"):
        result = executor.execute(_call())

    receipt = result.operation_receipt
    assert receipt.parent_task_id == "task-abc"
    assert receipt.project == "alpha"
    assert receipt.operation_id

    correlation = correlation_id(
        task_id=receipt.parent_task_id, operation_id=receipt.operation_id
    )
    failure = classify_failure(
        error=result.content,
        tool_name="reader",
        execution_status=receipt.execution_status,
        correlation=correlation,
    )

    assert failure is not None
    assert failure.correlation_id == correlation
    assert "task-abc" in failure.correlation_id
    assert receipt.operation_id in failure.correlation_id


def test_a_blocked_call_is_recorded_against_its_task():
    tool = _Tool("writer", requires_confirmation=True)
    executor = ToolExecutor([tool], interactive=True, confirm_callback=lambda _p: False)

    with operation_context(task_id="task-blocked"):
        result = executor.execute(_call("writer"))

    receipt = result.operation_receipt
    assert receipt.parent_task_id == "task-blocked"
    assert receipt.execution_status == "blocked"
    assert receipt.confirmation_id


# ---------------------------------------------------------------------------
# Duplicate execution / durable history
# ---------------------------------------------------------------------------


def test_the_ledger_keeps_one_entry_per_operation():
    tool = _Tool("reader")
    result = ToolExecutor([tool]).execute(_call())
    receipt = result.operation_receipt

    before = len(LEDGER.recent(limit=4096))
    LEDGER.record(receipt)
    LEDGER.record(receipt)

    assert len(LEDGER.recent(limit=4096)) == before


def test_history_is_idempotent_for_one_operation(tmp_path):
    tool = _Tool("reader")
    result = ToolExecutor([tool]).execute(_call())
    receipt = result.operation_receipt

    with HistoryStore(tmp_path / "history.db") as store:
        assert store.record(receipt) is True
        assert store.count() == 1
        # Re-recording the same operation must not create a second row; a
        # crashed retry that replays its receipt would otherwise inflate counts.
        store.record(receipt)
        assert store.count() == 1
        assert store.get(receipt.operation_id) is not None


# ---------------------------------------------------------------------------
# Retry safety
# ---------------------------------------------------------------------------


def test_a_write_is_not_safe_to_retry_blindly():
    assert retry_safety_for("file_write") == "unsafe"
    failure = classify_failure(
        error="timeout",
        tool_name="file_write",
        execution_status="failed",
    )
    assert failure is not None
    assert retry_can_duplicate_effect(failure) is True


def test_a_read_is_safe_to_retry():
    assert retry_safety_for("file_read") == "safe"
    failure = classify_failure(
        error="timed out",
        tool_name="file_read",
        execution_status="failed",
    )
    assert failure is not None
    assert retry_can_duplicate_effect(failure) is False
