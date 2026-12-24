"""Phase 5 B: confirmation is a record with a lifetime, not a boolean.

The executor has always refused a ``requires_confirmation`` tool unless an
interactive callback said yes. That gate could not answer four questions:
*which* action was approved, *when* it stops being valid, whether it was
*already used*, and what the record says when the answer is no. These tests pin
the answers, and pin them at the executor - not only at the broker - because a
record nobody consults is documentation.
"""

from __future__ import annotations

from typing import Any

import pytest

from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security.confirmation import (
    CONFIRMATION_APPROVED,
    CONFIRMATION_DENIED,
    CONFIRMATION_EXPIRED,
    CONFIRMATION_PENDING,
    CONFIRMATION_SKIPPED,
    CONFIRMATION_USED,
    ConfirmationBroker,
    confirmation_binding,
    confirmation_target,
)
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec


class _Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _DangerousTool(BaseTool):
    tool_id = "dangerous"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="dangerous",
            description="A tool with an external effect.",
            requires_confirmation=True,
        )

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(params)
        return ToolResult(tool_name="dangerous", content="executed!", success=True)


# ---------------------------------------------------------------------------
# The record itself
# ---------------------------------------------------------------------------


def _broker(clock: _Clock | None = None, ttl: float = 300.0) -> ConfirmationBroker:
    return ConfirmationBroker(ttl_seconds=ttl, clock=clock or _Clock())


def test_a_request_carries_everything_a_reviewer_needs():
    clock = _Clock()
    record = _broker(clock).request(
        tool_name="browser_click",
        params={"selector": "#buy"},
        parent_task_id="task-1",
        operation_id="op-1",
    )

    assert record.status == CONFIRMATION_PENDING
    assert record.confirmation_id.startswith("cfm_")
    assert record.parent_task_id == "task-1"
    assert record.operation_id == "op-1"
    assert record.action == "browser_click"
    assert record.target == "selector=#buy"
    assert record.risk == "consequential"
    assert record.created_at == clock.now
    assert record.expires_at == clock.now + 300.0
    assert record.binding == confirmation_binding("browser_click", {"selector": "#buy"})


def test_an_approval_is_single_use():
    broker = _broker()
    record = broker.request(tool_name="browser_click", params={"selector": "#buy"})
    broker.decide(record.confirmation_id, True)

    used, reason = broker.consume(
        record.confirmation_id, tool_name="browser_click", params={"selector": "#buy"}
    )
    assert reason == ""
    assert used is not None and used.status == CONFIRMATION_USED

    again, reason = broker.consume(
        record.confirmation_id, tool_name="browser_click", params={"selector": "#buy"}
    )
    assert reason == "already_used"
    assert again is not None and again.status == CONFIRMATION_USED


def test_a_denial_cannot_be_upgraded_to_an_approval():
    broker = _broker()
    record = broker.request(tool_name="browser_click", params={"selector": "#buy"})
    broker.decide(record.confirmation_id, False)

    # A second, later "yes" for the same id must not revive it.
    again = broker.decide(record.confirmation_id, True)
    assert again is not None and again.status == CONFIRMATION_DENIED
    _, reason = broker.consume(
        record.confirmation_id, tool_name="browser_click", params={"selector": "#buy"}
    )
    assert reason == "denied"


def test_missing_approval_is_not_approval():
    broker = _broker()
    record = broker.request(tool_name="browser_click", params={"selector": "#buy"})
    _, reason = broker.consume(
        record.confirmation_id, tool_name="browser_click", params={"selector": "#buy"}
    )
    assert reason == "not_approved"


def test_an_approval_expires():
    clock = _Clock()
    broker = _broker(clock, ttl=30.0)
    record = broker.request(tool_name="browser_click", params={"selector": "#buy"})
    broker.decide(record.confirmation_id, True)

    clock.advance(31.0)
    expired, reason = broker.consume(
        record.confirmation_id, tool_name="browser_click", params={"selector": "#buy"}
    )
    assert reason == "expired"
    assert expired is not None and expired.status == CONFIRMATION_EXPIRED


def test_an_approval_arriving_after_expiry_is_refused():
    clock = _Clock()
    broker = _broker(clock, ttl=30.0)
    record = broker.request(tool_name="browser_click", params={"selector": "#buy"})

    clock.advance(60.0)
    decided = broker.decide(record.confirmation_id, True)
    assert decided is not None
    assert decided.status == CONFIRMATION_EXPIRED
    assert decided.reason


def test_the_target_cannot_change_after_approval():
    broker = _broker()
    record = broker.request(tool_name="browser_click", params={"selector": "#buy"})
    broker.decide(record.confirmation_id, True)

    _, reason = broker.consume(
        record.confirmation_id,
        tool_name="browser_click",
        params={"selector": "#delete-account"},
    )
    assert reason == "target_changed"


def test_the_action_cannot_change_after_approval():
    broker = _broker()
    record = broker.request(tool_name="browser_click", params={"selector": "#buy"})
    broker.decide(record.confirmation_id, True)

    _, reason = broker.consume(
        record.confirmation_id, tool_name="browser_type", params={"selector": "#buy"}
    )
    assert reason == "action_changed"


def test_an_unknown_id_is_refused_rather_than_trusted():
    broker = _broker()
    record, reason = broker.consume(
        "cfm_does_not_exist", tool_name="browser_click", params={}
    )
    assert record is None
    assert reason == "unknown_confirmation"


def test_binding_ignores_transport_keys_and_key_order():
    left = confirmation_binding("t", {"a": 1, "b": [2, 3]})
    right = confirmation_binding("t", {"b": [2, 3], "a": 1})
    assert left == right
    # ``_taint`` is transport, not part of the action.
    assert confirmation_binding("t", {"a": 1, "b": [2, 3], "_taint": "x"}) == left
    # A different value is a different action.
    assert confirmation_binding("t", {"a": 2}) != confirmation_binding("t", {"a": 1})


def test_credential_values_are_redacted_from_the_displayed_target():
    target = confirmation_target(
        {"selector": "#password", "text": "hunter2", "password": "hunter2"}
    )
    # Nothing credential-shaped reaches the displayed or persisted target.
    assert "hunter2" not in target
    # A password field's payload is redacted even though the key is generic.
    assert "text=[redacted]" in target
    assert "selector=#password" in target
    # A secret-named argument is not displayed at all.
    assert "password=" not in target


def test_an_ordinary_typed_message_is_still_described():
    """Redaction must not swallow the reviewer's ability to see what happened."""
    target = confirmation_target({"selector": "#comment", "text": "hello there"})
    assert "text=hello there" in target


def test_a_credential_change_still_changes_the_binding():
    a = confirmation_binding("login", {"selector": "#password", "text": "one"})
    b = confirmation_binding("login", {"selector": "#password", "text": "two"})
    assert a != b


def test_records_are_bounded_and_settled_ones_are_dropped_first():
    broker = ConfirmationBroker(ttl_seconds=1.0, max_records=3, clock=_Clock())
    ids = [broker.request(tool_name="t", params={"i": index}).confirmation_id for index in range(6)]
    assert len(broker) <= 3
    # The most recent records survive; the oldest were evicted.
    assert broker.get(ids[-1]) is not None
    assert broker.get(ids[0]) is None


# ---------------------------------------------------------------------------
# The executor consults it
# ---------------------------------------------------------------------------


def _call(params: dict[str, Any] | None = None, name: str = "dangerous") -> ToolCall:
    import json

    return ToolCall(id="call-1", name=name, arguments=json.dumps(params or {}))


def test_a_denied_call_produces_a_blocked_receipt_and_does_not_run():
    tool = _DangerousTool()
    executor = ToolExecutor(
        [tool], interactive=True, confirm_callback=lambda _prompt: False
    )
    result = executor.execute(_call({"selector": "#buy"}))

    assert result.success is False
    assert "denied by user" in result.content
    assert tool.calls == []
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == "blocked"
    assert receipt.verification_status == "not_verified"
    assert receipt.confirmation_id.startswith("cfm_")
    assert result.metadata["blocked"] is True
    assert result.metadata["failure_category"] == "permission_denied"


def test_a_missing_callback_is_a_blocked_receipt_not_a_silent_skip():
    tool = _DangerousTool()
    result = ToolExecutor([tool]).execute(_call({}))

    assert result.success is False
    assert "requires confirmation" in result.content
    assert tool.calls == []
    assert result.operation_receipt is not None
    assert result.operation_receipt.execution_status == "blocked"
    # No id exists because nobody was asked; the refusal is still recorded.
    assert result.operation_receipt.confirmation_id == ""


def test_an_approved_call_runs_and_the_receipt_names_the_confirmation():
    tool = _DangerousTool()
    executor = ToolExecutor(
        [tool], interactive=True, confirm_callback=lambda _prompt: True
    )
    result = executor.execute(_call({"selector": "#buy"}))

    assert result.success is True
    assert tool.calls == [{"selector": "#buy"}]
    receipt = result.operation_receipt
    assert receipt is not None
    assert receipt.execution_status == "succeeded"
    assert receipt.confirmation_id.startswith("cfm_")
    assert receipt.confirmation_id == result.metadata["confirmation"]["confirmation_id"]


def test_each_call_gets_its_own_confirmation():
    tool = _DangerousTool()
    ids: list[str] = []

    def approve(prompt: str) -> bool:
        ids.append(prompt.split("confirmation ")[1].split(",")[0])
        return True

    executor = ToolExecutor([tool], interactive=True, confirm_callback=approve)
    first = executor.execute(_call({"selector": "#a"}))
    second = executor.execute(_call({"selector": "#b"}))

    assert len(ids) == 2 and ids[0] != ids[1]
    assert first.operation_receipt.confirmation_id != second.operation_receipt.confirmation_id


def test_an_expired_approval_blocks_the_call():
    clock = _Clock()
    broker = ConfirmationBroker(ttl_seconds=1.0, clock=clock)

    def approve_and_wait(_prompt: str) -> bool:
        clock.advance(5.0)  # the user took too long to answer
        return True

    tool = _DangerousTool()
    executor = ToolExecutor(
        [tool],
        interactive=True,
        confirm_callback=approve_and_wait,
        confirmation_broker=broker,
    )
    result = executor.execute(_call({}))

    assert result.success is False
    assert "expired" in result.content
    assert tool.calls == []
    assert result.operation_receipt.execution_status == "blocked"


def test_a_callback_that_raises_is_not_consent():
    def explode(_prompt: str) -> bool:
        raise RuntimeError("UI crashed")

    tool = _DangerousTool()
    result = ToolExecutor(
        [tool], interactive=True, confirm_callback=explode
    ).execute(_call({}))

    assert result.success is False
    assert tool.calls == []
    assert result.operation_receipt.execution_status == "blocked"


def test_disabling_enforcement_still_leaves_a_record():
    tool = _DangerousTool()
    result = ToolExecutor(
        [tool],
        interactive=False,
        enforce_confirmation=False,
    ).execute(_call({"selector": "#buy"}))

    assert result.success is True
    assert tool.calls == [{"selector": "#buy"}]
    record = result.metadata["confirmation"]
    # The call ran unasked, and the record says exactly that.
    assert record["status"] == CONFIRMATION_SKIPPED
    assert "enforce_tool_confirmation" in record["reason"]


def test_the_confirmation_id_survives_a_receipt_round_trip():
    """Durable history must keep the join, or a restart loses the approval."""
    from openjarvis.core.execution import OperationReceipt

    tool = _DangerousTool()
    result = ToolExecutor(
        [tool], interactive=True, confirm_callback=lambda _prompt: True
    ).execute(_call({}))

    exported = result.operation_receipt.to_dict()
    restored = OperationReceipt.from_dict(exported)
    assert restored.confirmation_id == result.operation_receipt.confirmation_id


@pytest.mark.parametrize(
    "reason,needle",
    [
        ("expired", "expired"),
        ("target_changed", "arguments changed"),
    ],
)
def test_refusals_explain_themselves(reason: str, needle: str):
    from openjarvis.security.confirmation import REFUSAL_MESSAGES

    assert needle in REFUSAL_MESSAGES[reason]
