"""Channel-based confirmation: bound, single-use, and actually executed once.

The tests drive the real path end to end: a consequential tool is blocked by the
real :class:`ToolExecutor` gate, the real handler sends a notice, and the real
``/approve`` / ``/deny`` command resolves it. Only the model and the transport
are absent - the transport is a captured list of strings.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from openjarvis.channels.approvals import (
    APPROVAL_DENIED,
    APPROVAL_EXECUTION_ERROR,
    APPROVAL_RATE_LIMITED,
    APPROVAL_UNKNOWN,
    APPROVAL_UNKNOWN_CONFIRMATION,
    ChannelApprovalBroker,
    ChannelConfirmationHandler,
)
from openjarvis.channels.inbound import handle_security_command
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security.confirmation import ConfirmationBroker
from openjarvis.security.pairing import PairingStore
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

_CODE_RE = re.compile(r"/approve ([A-Z0-9]{4}-[A-Z0-9]{4})")


class _Clock:
    def __init__(self, value: float = 1000.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class _Deleter(BaseTool):
    """A consequential tool that records every invocation."""

    def __init__(self, name: str = "deleter") -> None:
        self.tool_id = name
        self.calls: list[dict[str, Any]] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description="Deletes a record.",
            parameters={},
            requires_confirmation=True,
        )

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(params)
        return ToolResult(
            tool_name=self.tool_id,
            content=f"deleted {params.get('record', '?')}",
            success=True,
        )


def _call(params: dict | None = None, name: str = "deleter") -> ToolCall:
    return ToolCall(id="call-1", name=name, arguments=json.dumps(params or {}))


def _paired(
    tmp_path: Path,
    *,
    channel: str = "telegram",
    sender: str = "42",
) -> PairingStore:
    """A store where *sender* is already paired, without touching real state."""
    store = PairingStore(path=tmp_path / "pairing.json", persist=False)
    issued = store.issue(channel_type=channel, sender_id=sender)
    redeemed = store.redeem(issued.code, channel_type=channel, sender_id=sender)
    assert redeemed.paired
    return store


class _Harness:
    def __init__(
        self,
        tmp_path: Path,
        *,
        sender: str = "42",
        conversation: str = "chat-1",
        paired: bool = True,
        pair_as: str | None = None,
        approval_clock: _Clock | None = None,
        send_result: bool = True,
        **broker_kwargs: Any,
    ) -> None:
        self.tool = _Deleter()
        self.broker = ConfirmationBroker()
        self.approvals = ChannelApprovalBroker(
            clock=approval_clock,
            **broker_kwargs,
        )
        self.pairing = (
            _paired(tmp_path, sender=pair_as or sender)
            if paired
            else PairingStore(path=tmp_path / "pairing.json", persist=False)
        )
        self.sent: list[str] = []
        self._send_result = send_result
        self.sender = sender
        self.conversation = conversation
        self.handler = ChannelConfirmationHandler(
            broker=self.approvals,
            channel_type="telegram",
            sender_id=sender,
            conversation_id=conversation,
            send=self._send,
            pairing_store=self.pairing,
            require_pairing=True,
        )
        self.executor = ToolExecutor(
            [self.tool],
            interactive=True,
            confirm_callback=self.handler,
            enforce_confirmation=True,
            confirmation_broker=self.broker,
        )

    def _send(self, text: str) -> bool:
        self.sent.append(text)
        return self._send_result

    def run(self, params: dict | None = None) -> ToolResult:
        return self.executor.execute(_call(params))

    def code(self) -> str:
        match = _CODE_RE.search(self.sent[-1])
        assert match, f"no approval code in {self.sent[-1]!r}"
        return match.group(1)

    def command(self, text: str, *, sender: str | None = None) -> str | None:
        return handle_security_command(
            text,
            pairing=self.pairing,
            approvals=self.approvals,
            channel_type="telegram",
            sender_id=sender or self.sender,
            conversation_id=self.conversation,
            require_pairing=True,
        )


# ---------------------------------------------------------------------------
# Blocking and noticing
# ---------------------------------------------------------------------------


def test_a_consequential_call_is_blocked_and_the_sender_is_asked(tmp_path):
    harness = _Harness(tmp_path)

    result = harness.run({"record": "r1"})

    assert result.success is False
    assert result.metadata["blocked"] is True
    assert result.metadata["refusal"] == "awaiting_approval"
    assert "waiting for explicit human approval" in result.content
    assert harness.tool.calls == []
    assert harness.approvals.pending_count() == 1
    assert "/approve" in harness.sent[0]
    assert "Nothing has been executed yet." in harness.sent[0]
    assert "record" in harness.sent[0]


def test_the_notice_never_contains_the_stored_secret_hash(tmp_path):
    harness = _Harness(tmp_path)
    harness.run()

    snapshot = harness.approvals.snapshot()[0]
    assert "code_hash" not in snapshot
    assert "salt" not in snapshot
    assert harness.code().replace("-", "") not in json.dumps(snapshot)


# ---------------------------------------------------------------------------
# Approve executes exactly once
# ---------------------------------------------------------------------------


def test_approval_executes_the_exact_operation_once(tmp_path):
    harness = _Harness(tmp_path)
    harness.run({"record": "r1"})
    code = harness.code()

    reply = harness.command(f"/approve {code}")

    assert reply is not None
    assert "executed once" in reply
    assert harness.tool.calls == [{"record": "r1"}]
    assert "Outcome: succeeded" in reply
    assert "deleted r1" in reply
    assert "Confirmation: cfm_" in reply
    assert "Operation receipt:" in reply
    assert harness.approvals.pending_count() == 0


def test_a_second_approval_cannot_run_the_operation_again(tmp_path):
    harness = _Harness(tmp_path)
    harness.run()
    code = harness.code()

    harness.command(f"/approve {code}")
    second = harness.command(f"/approve {code}")

    assert harness.tool.calls == [{}]
    assert second is not None
    assert "already spent" in second


def test_execution_carries_the_original_task_and_project(tmp_path):
    harness = _Harness(tmp_path)
    from openjarvis.core.execution import operation_context

    with operation_context(task_id="task-zzz", project="proj-9"):
        harness.run()
    code = harness.code()

    outcome = harness.approvals.resolve(
        code,
        approved=True,
        channel_type="telegram",
        sender_id="42",
        conversation_id="chat-1",
    )

    assert harness.tool.calls == [{}]
    assert outcome.result is not None
    receipt = outcome.result.operation_receipt
    # The deferred execution re-enters the captured context, so the receipt is
    # joined to the task and project the original turn ran under.
    assert receipt.parent_task_id == "task-zzz"
    assert receipt.project == "proj-9"


# ---------------------------------------------------------------------------
# Deny runs nothing
# ---------------------------------------------------------------------------


def test_deny_records_the_denial_and_runs_nothing(tmp_path):
    harness = _Harness(tmp_path)
    harness.run()
    code = harness.code()

    reply = harness.command(f"/deny {code}")

    assert harness.tool.calls == []
    assert reply is not None
    assert "Denied" in reply
    assert harness.approvals.snapshot()[0]["status"] == APPROVAL_DENIED
    # A later approval of the same request cannot revive it.
    harness.command(f"/approve {code}")
    assert harness.tool.calls == []


# ---------------------------------------------------------------------------
# Authorization boundaries
# ---------------------------------------------------------------------------


def test_an_unpaired_sender_cannot_spend_a_code(tmp_path):
    # Sender 42 is paired and has a real pending request; 77 is not paired.
    harness = _Harness(tmp_path)
    harness.run()
    code = harness.code()

    reply = harness.command(f"/approve {code}", sender="77")

    assert harness.tool.calls == []
    assert reply is not None
    assert "not paired" in reply
    assert harness.approvals.pending_count() == 1  # the real request survives
    # The owner can still spend it, exactly once.
    harness.command(f"/approve {code}")
    assert harness.tool.calls == [{}]


def test_an_unpaired_sender_is_never_sent_a_code(tmp_path):
    harness = _Harness(tmp_path, paired=False)

    result = harness.run()

    assert harness.tool.calls == []
    assert result.success is False
    assert harness.approvals.pending_count() == 0
    assert "not paired" in harness.sent[0]


def test_a_paired_but_wrong_sender_cannot_spend_someone_elses_code(tmp_path):
    harness = _Harness(tmp_path)
    # Sender 99 is also paired, so the refusal is about the *request's* binding,
    # not about pairing.
    issued = harness.pairing.issue(channel_type="telegram", sender_id="99")
    harness.pairing.redeem(issued.code, channel_type="telegram", sender_id="99")

    harness.run()
    code = harness.code()

    stolen = harness.command(f"/approve {code}", sender="99")
    assert stolen is not None
    assert "different sender or conversation" in stolen
    assert harness.tool.calls == []
    # The owner's request is untouched and still works exactly once.
    assert harness.approvals.pending_count() == 1
    harness.command(f"/approve {code}")
    assert harness.tool.calls == [{}]


def test_free_form_yes_authorizes_nothing(tmp_path):
    harness = _Harness(tmp_path)
    harness.run()

    assert harness.command("yes") is None
    assert harness.command("approve it") is None
    assert harness.command("/approve") is not None  # usage, not an execution
    assert harness.tool.calls == []
    assert harness.approvals.pending_count() == 1


# ---------------------------------------------------------------------------
# Expiry, replay, restart, failure
# ---------------------------------------------------------------------------


def test_an_expired_request_runs_nothing(tmp_path):
    clock = _Clock()
    harness = _Harness(tmp_path, approval_clock=clock, ttl_seconds=30.0)
    harness.run()
    code = harness.code()

    clock.value += 31
    reply = harness.command(f"/approve {code}")

    assert harness.tool.calls == []
    assert reply is not None
    assert "expired" in reply.lower()
    assert harness.approvals.pending_count() == 0


def test_an_unknown_code_is_refused(tmp_path):
    harness = _Harness(tmp_path)
    harness.run()

    outcome = harness.approvals.resolve(
        "ZZZZ-ZZZZ",
        approved=True,
        channel_type="telegram",
        sender_id="42",
        conversation_id="chat-1",
    )
    assert outcome.status == APPROVAL_UNKNOWN
    assert harness.tool.calls == []


def test_a_request_from_a_previous_process_is_refused_after_restart(tmp_path):
    harness = _Harness(tmp_path)
    harness.run()
    code = harness.code()

    # A fresh process has no pending records at all.
    fresh = ChannelApprovalBroker()
    outcome = fresh.resolve(
        code,
        approved=True,
        channel_type="telegram",
        sender_id="42",
        conversation_id="chat-1",
    )
    assert outcome.status == APPROVAL_UNKNOWN
    assert harness.tool.calls == []


def test_a_request_whose_context_was_lost_refuses_to_execute(tmp_path):
    """Even if the code is recognized, no captured call means no execution."""
    harness = _Harness(tmp_path)
    harness.run()
    code = harness.code()
    harness.approvals._pending[next(iter(harness.approvals._pending))].context = None

    outcome = harness.approvals.resolve(
        code,
        approved=True,
        channel_type="telegram",
        sender_id="42",
        conversation_id="chat-1",
    )
    assert outcome.status == APPROVAL_UNKNOWN_CONFIRMATION
    assert harness.tool.calls == []


def test_an_undeliverable_notice_cancels_the_request(tmp_path):
    harness = _Harness(tmp_path, send_result=False)

    result = harness.run()

    assert harness.tool.calls == []
    assert result.success is False
    assert harness.approvals.pending_count() == 0
    assert harness.sent  # delivery was attempted


def test_a_changed_argument_set_is_refused_at_execution(tmp_path):
    harness = _Harness(tmp_path)
    harness.run({"record": "r1"})
    code = harness.code()

    pending = harness.approvals._pending[next(iter(harness.approvals._pending))]
    assert pending.context is not None
    pending.context.params["record"] = "r2"  # mutated after approval was issued

    outcome = harness.approvals.resolve(
        code,
        approved=True,
        channel_type="telegram",
        sender_id="42",
        conversation_id="chat-1",
    )
    assert outcome.status == APPROVAL_EXECUTION_ERROR
    assert harness.tool.calls == []


def test_repeated_bad_codes_lock_the_sender(tmp_path):
    harness = _Harness(tmp_path, failure_limit=2)

    for _ in range(2):
        harness.approvals.resolve(
            "ZZZZ-ZZZZ",
            approved=True,
            channel_type="telegram",
            sender_id="42",
            conversation_id="chat-1",
        )
    locked = harness.approvals.resolve(
        "ZZZZ-ZZZZ",
        approved=True,
        channel_type="telegram",
        sender_id="42",
        conversation_id="chat-1",
    )
    assert locked.status == APPROVAL_RATE_LIMITED


def test_a_sender_cannot_park_unbounded_approvals(tmp_path):
    harness = _Harness(tmp_path, max_per_identity=1)
    harness.run()
    harness.run()
    harness.run()

    # Only the first is pending; the rest were refused with a visible message.
    assert harness.approvals.pending_count() == 1
    assert harness.tool.calls == []
    assert any("waiting for your approval" in text for text in harness.sent)


def test_denial_through_the_broker_is_honest_about_status(tmp_path):
    harness = _Harness(tmp_path)
    harness.run()
    code = harness.code()
    harness.command(f"/deny {code}")

    outcome = harness.approvals.resolve(
        code,
        approved=False,
        channel_type="telegram",
        sender_id="42",
        conversation_id="chat-1",
    )
    assert outcome.status == APPROVAL_DENIED
    assert outcome.executed is False


def test_a_plain_boolean_callback_keeps_its_synchronous_meaning(tmp_path):
    """A test double must not be mistaken for a deferred channel handler.

    ``MagicMock`` fabricates any attribute, so a naive ``getattr`` for
    ``handle_confirmation`` would turn an ordinary yes/no callback into a
    silent deferral - the tool would never run and nothing would say why.
    """
    from unittest.mock import MagicMock

    tool = _Deleter()
    broker = ConfirmationBroker()
    confirm = MagicMock(return_value=True)
    executor = ToolExecutor(
        [tool],
        interactive=True,
        confirm_callback=confirm,
        enforce_confirmation=True,
        confirmation_broker=broker,
    )

    result = executor.execute(_call())

    assert result.success is True
    assert tool.calls == [{}]
    confirm.assert_called_once()
