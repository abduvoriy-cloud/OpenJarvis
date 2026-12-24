"""End-to-end channel confirmation through the real bridge.

These tests drive :meth:`ChannelBridge.handle_incoming` exactly as a webhook
route does: pairing command in, chat turn, approval notice out, decision
command in, tool executed through the real executor. The only stand-ins are the
model (a deterministic system that asks for one tool) and the transport (a list
of sent strings).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from openjarvis.channels._stubs import ChannelStatus
from openjarvis.channels.approvals import ChannelApprovalBroker
from openjarvis.core.events import EventBus
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security.confirmation import ConfirmationBroker
from openjarvis.server.channel_bridge import ChannelBridge
from openjarvis.server.session_store import SessionStore
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

_CODE_RE = re.compile(r"/approve ([A-Z0-9]{4}-[A-Z0-9]{4})")


class _Deleter(BaseTool):
    def __init__(self) -> None:
        self.tool_id = "deleter"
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


class _ToolAgentSystem:
    """A deterministic system: one query marker asks for one consequential tool."""

    def __init__(self, tool: _Deleter) -> None:
        self.tool = tool
        self.broker = ConfirmationBroker()
        self.asks: list[str] = []

    def ask(
        self,
        query: str,
        *,
        context: bool = True,
        prior_messages: Any = None,
        agent: str = "",
        confirm_callback: Any = None,
        interactive: bool = False,
        enforce_confirmation: Any = None,
    ) -> dict[str, Any]:
        self.asks.append(query)
        if "DELETE" not in query:
            return {"content": "nothing to do"}
        executor = ToolExecutor(
            [self.tool],
            interactive=bool(interactive),
            confirm_callback=confirm_callback,
            enforce_confirmation=bool(enforce_confirmation),
            confirmation_broker=self.broker,
        )
        result = executor.execute(
            ToolCall(
                id="call-1",
                name="deleter",
                arguments=json.dumps({"record": "r1"}),
            )
        )
        return {"content": result.content}


class _Adapter:
    def __init__(self, *, deliver: bool = True) -> None:
        self.deliver = deliver
        self.sent: list[dict[str, Any]] = []

    def list_channels(self) -> list[str]:
        return ["telegram"]

    def status(self) -> ChannelStatus:
        return ChannelStatus.CONNECTED

    def send(
        self,
        destination: str,
        content: str,
        *,
        conversation_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        self.sent.append(
            {
                "to": destination,
                "content": content,
                "conversation_id": conversation_id,
            }
        )
        return self.deliver


def _bridge(
    tmp_path: Path,
    *,
    tool: _Deleter | None = None,
    adapter: _Adapter | None = None,
    broker: ChannelApprovalBroker | None = None,
) -> tuple[ChannelBridge, _ToolAgentSystem, _Adapter, _Deleter]:
    tool = tool or _Deleter()
    adapter = adapter or _Adapter()
    system = _ToolAgentSystem(tool)
    bridge = ChannelBridge(
        channels={"telegram": adapter},
        session_store=SessionStore(db_path=tmp_path / "sessions.db"),
        bus=EventBus(record_history=False),
        system=system,
        approval_broker=broker,
    )
    return bridge, system, adapter, tool


def _pair(
    bridge: ChannelBridge,
    *,
    sender: str = "42",
    channel: str = "telegram",
) -> str:
    issued = bridge._pairing_store.issue(channel_type=channel, sender_id=sender)
    reply = bridge.handle_incoming(
        sender, f"/pair {issued.code}", channel, conversation_id="chat-1"
    )
    assert "Paired" in reply
    return issued.code


def _code_from(adapter: _Adapter) -> str:
    match = _CODE_RE.search(adapter.sent[-1]["content"])
    assert match, f"no code in {adapter.sent[-1]['content']!r}"
    return match.group(1)


def test_pair_then_approve_executes_the_operation_once(tmp_path):
    bridge, system, adapter, tool = _bridge(tmp_path)
    _pair(bridge)

    blocked = bridge.handle_incoming(
        "42",
        "DELETE record r1",
        "telegram",
        metadata={"message_id": "m1"},
        conversation_id="chat-1",
    )
    assert tool.calls == []
    assert "waiting for explicit human approval" in blocked
    assert adapter.sent[-1]["to"] == "chat-1"

    code = _code_from(adapter)
    reply = bridge.handle_incoming(
        "42",
        f"/approve {code}",
        "telegram",
        metadata={"message_id": "m2"},
        conversation_id="chat-1",
    )

    assert tool.calls == [{"record": "r1"}]
    assert "executed once" in reply
    assert "Operation receipt:" in reply


def test_a_duplicate_webhook_executes_nothing_twice(tmp_path):
    bridge, system, adapter, tool = _bridge(tmp_path)
    _pair(bridge)

    bridge.handle_incoming(
        "42",
        "DELETE record r1",
        "telegram",
        metadata={"message_id": "m1"},
        conversation_id="chat-1",
    )
    code = _code_from(adapter)

    first = bridge.handle_incoming(
        "42",
        f"/approve {code}",
        "telegram",
        metadata={"message_id": "m2"},
        conversation_id="chat-1",
    )
    duplicate = bridge.handle_incoming(
        "42",
        f"/approve {code}",
        "telegram",
        metadata={"message_id": "m2"},
        conversation_id="chat-1",
    )

    assert "executed once" in first
    assert duplicate == ""
    assert tool.calls == [{"record": "r1"}]


def test_a_duplicate_chat_message_does_not_ask_twice(tmp_path):
    bridge, system, adapter, tool = _bridge(tmp_path)
    _pair(bridge)

    payload = {
        "metadata": {"message_id": "m1"},
        "conversation_id": "chat-1",
    }
    bridge.handle_incoming("42", "DELETE record r1", "telegram", **payload)
    bridge.handle_incoming("42", "DELETE record r1", "telegram", **payload)

    notices = [s for s in adapter.sent if "/approve" in s["content"]]
    assert len(notices) == 1
    assert tool.calls == []


def test_deny_through_the_bridge_runs_nothing(tmp_path):
    bridge, system, adapter, tool = _bridge(tmp_path)
    _pair(bridge)

    bridge.handle_incoming(
        "42",
        "DELETE record r1",
        "telegram",
        metadata={"message_id": "m1"},
        conversation_id="chat-1",
    )
    code = _code_from(adapter)

    reply = bridge.handle_incoming(
        "42",
        f"/deny {code}",
        "telegram",
        metadata={"message_id": "m2"},
        conversation_id="chat-1",
    )

    assert tool.calls == []
    assert "Denied" in reply


def test_an_unpaired_sender_cannot_approve(tmp_path):
    bridge, system, adapter, tool = _bridge(tmp_path)
    _pair(bridge)
    bridge.handle_incoming(
        "42",
        "DELETE record r1",
        "telegram",
        metadata={"message_id": "m1"},
        conversation_id="chat-1",
    )
    code = _code_from(adapter)

    reply = bridge.handle_incoming(
        "99",
        f"/approve {code}",
        "telegram",
        metadata={"message_id": "m9"},
        conversation_id="chat-9",
    )

    assert tool.calls == []
    assert "not paired" in reply
    # The legitimate request is still pending and still executable once.
    bridge.handle_incoming(
        "42",
        f"/approve {code}",
        "telegram",
        metadata={"message_id": "m2"},
        conversation_id="chat-1",
    )
    assert tool.calls == [{"record": "r1"}]


def test_free_form_yes_authorizes_nothing(tmp_path):
    bridge, system, adapter, tool = _bridge(tmp_path)
    _pair(bridge)
    bridge.handle_incoming(
        "42",
        "DELETE record r1",
        "telegram",
        metadata={"message_id": "m1"},
        conversation_id="chat-1",
    )

    reply = bridge.handle_incoming(
        "42",
        "yes",
        "telegram",
        metadata={"message_id": "m2"},
        conversation_id="chat-1",
    )

    assert tool.calls == []
    assert reply == "nothing to do"
    # The request is still pending; only the exact command can spend it.
    assert bridge.security_snapshot()["pending_approvals"] == 1


def test_an_approval_code_does_not_survive_a_restart(tmp_path):
    bridge, system, adapter, tool = _bridge(tmp_path)
    _pair(bridge)
    bridge.handle_incoming(
        "42",
        "DELETE record r1",
        "telegram",
        metadata={"message_id": "m1"},
        conversation_id="chat-1",
    )
    code = _code_from(adapter)

    # Same durable pairing store, brand-new process-local approval state.
    restarted = ChannelBridge(
        channels={"telegram": _Adapter()},
        session_store=SessionStore(db_path=tmp_path / "sessions.db"),
        bus=EventBus(record_history=False),
        system=system,
        pairing_store=bridge._pairing_store,
        approval_broker=ChannelApprovalBroker(),
    )
    reply = restarted.handle_incoming(
        "42",
        f"/approve {code}",
        "telegram",
        metadata={"message_id": "m2"},
        conversation_id="chat-1",
    )

    assert tool.calls == []
    assert "not valid" in reply or "expired" in reply


def test_an_undeliverable_notice_means_nothing_runs(tmp_path):
    adapter = _Adapter(deliver=False)
    bridge, system, adapter, tool = _bridge(tmp_path, adapter=adapter)
    _pair(bridge)

    bridge.handle_incoming(
        "42",
        "DELETE record r1",
        "telegram",
        metadata={"message_id": "m1"},
        conversation_id="chat-1",
    )

    assert tool.calls == []
    assert bridge.security_snapshot()["pending_approvals"] == 0


def test_security_snapshot_reports_pairing_without_secrets(tmp_path):
    bridge, system, adapter, tool = _bridge(tmp_path)
    _pair(bridge)

    snapshot = bridge.security_snapshot()

    assert snapshot["pairing_enabled"] is True
    assert snapshot["approvals_enabled"] is True
    assert snapshot["paired_identities"] == 1
    assert snapshot["pending_approvals"] == 0
    assert "code" not in json.dumps(snapshot)


def test_a_second_approval_after_success_is_refused(tmp_path):
    bridge, system, adapter, tool = _bridge(tmp_path)
    _pair(bridge)
    bridge.handle_incoming(
        "42",
        "DELETE record r1",
        "telegram",
        metadata={"message_id": "m1"},
        conversation_id="chat-1",
    )
    code = _code_from(adapter)

    bridge.handle_incoming(
        "42",
        f"/approve {code}",
        "telegram",
        metadata={"message_id": "m2"},
        conversation_id="chat-1",
    )
    second = bridge.handle_incoming(
        "42",
        f"/approve {code}",
        "telegram",
        metadata={"message_id": "m3"},
        conversation_id="chat-1",
    )

    assert tool.calls == [{"record": "r1"}]
    assert "already spent" in second
