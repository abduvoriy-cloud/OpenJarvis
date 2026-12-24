"""The raw-adapter inbound path must confirm exactly like the webhook path.

``JarvisSystem.wire_channel`` is the other way a channel message reaches an
agent. It has its own pairing store, approval broker and deduplicator, so it
needs its own proof that ``/pair`` and ``/approve`` work and that nothing runs
before an exact command arrives.
"""

from __future__ import annotations

import json
import re
from typing import Any
from unittest.mock import MagicMock

from openjarvis.channels._stubs import ChannelMessage
from openjarvis.core.config import JarvisConfig
from openjarvis.core.events import EventBus
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.security.confirmation import ConfirmationBroker
from openjarvis.security.pairing import PairingStore
from openjarvis.system import JarvisSystem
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


def _system(tmp_path, tool: _Deleter) -> JarvisSystem:
    config = JarvisConfig()
    config.sessions.db_path = str(tmp_path / "sessions.db")
    system = JarvisSystem(
        config=config,
        bus=EventBus(record_history=False),
        engine=MagicMock(),
        engine_key="mock",
        model="test-model",
        agent_name="",
    )
    broker = ConfirmationBroker()

    def ask(
        query: str,
        *,
        context: bool = True,
        prior_messages: Any = None,
        agent: str = "",
        confirm_callback: Any = None,
        interactive: bool = False,
        enforce_confirmation: Any = None,
    ) -> dict[str, Any]:
        if "DELETE" not in query:
            return {"content": "hello"}
        executor = ToolExecutor(
            [tool],
            interactive=bool(interactive),
            confirm_callback=confirm_callback,
            enforce_confirmation=bool(enforce_confirmation),
            confirmation_broker=broker,
        )
        result = executor.execute(
            ToolCall(
                id="call-1", name="deleter", arguments=json.dumps({"record": "r1"})
            )
        )
        return {"content": result.content}

    system.ask = ask  # type: ignore[method-assign]
    return system


def _cm(content: str, *, message_id: str, conversation_id: str = "chat-1"):
    return ChannelMessage(
        channel="telegram",
        sender="42",
        content=content,
        message_id=message_id,
        conversation_id=conversation_id,
    )


def _wire(system: JarvisSystem, channel: MagicMock):
    system.wire_channel(channel)
    return channel.on_message.call_args[0][0]


def _last_sent(channel: MagicMock) -> str:
    return channel.send.call_args[0][1]


def _notice(channel: MagicMock) -> str:
    for call in reversed(channel.send.call_args_list):
        text = call[0][1]
        if "/approve" in text:
            return text
    raise AssertionError(f"no approval notice in {channel.send.call_args_list!r}")


def _code(channel: MagicMock) -> str:
    notice = _notice(channel)
    match = _CODE_RE.search(notice)
    assert match, f"no code in {notice!r}"
    return match.group(1)


def test_pair_then_approve_executes_once(tmp_path):
    tool = _Deleter()
    system = _system(tmp_path, tool)
    channel = MagicMock()
    handler = _wire(system, channel)

    issued = PairingStore().issue(channel_type="telegram", sender_id="42")
    handler(_cm(f"/pair {issued.code}", message_id="m0"))
    assert "Paired" in _last_sent(channel)

    handler(_cm("DELETE record r1", message_id="m1"))
    assert tool.calls == []
    assert "waiting for explicit human approval" in _last_sent(channel)

    code = _code(channel)
    handler(_cm(f"/approve {code}", message_id="m2"))

    assert tool.calls == [{"record": "r1"}]
    assert "executed once" in _last_sent(channel)
    assert "Operation receipt:" in _last_sent(channel)


def test_a_redelivered_message_does_not_ask_twice(tmp_path):
    tool = _Deleter()
    system = _system(tmp_path, tool)
    channel = MagicMock()
    handler = _wire(system, channel)

    issued = PairingStore().issue(channel_type="telegram", sender_id="42")
    handler(_cm(f"/pair {issued.code}", message_id="m0"))

    handler(_cm("DELETE record r1", message_id="m1"))
    handler(_cm("DELETE record r1", message_id="m1"))

    notices = [call for call in channel.send.call_args_list if "/approve" in call[0][1]]
    assert len(notices) == 1
    assert tool.calls == []


def test_deny_runs_nothing(tmp_path):
    tool = _Deleter()
    system = _system(tmp_path, tool)
    channel = MagicMock()
    handler = _wire(system, channel)

    issued = PairingStore().issue(channel_type="telegram", sender_id="42")
    handler(_cm(f"/pair {issued.code}", message_id="m0"))
    handler(_cm("DELETE record r1", message_id="m1"))
    code = _code(channel)

    handler(_cm(f"/deny {code}", message_id="m2"))

    assert tool.calls == []
    assert "Denied" in _last_sent(channel)


def test_an_unpaired_sender_cannot_approve(tmp_path):
    tool = _Deleter()
    system = _system(tmp_path, tool)
    channel = MagicMock()
    handler = _wire(system, channel)

    issued = PairingStore().issue(channel_type="telegram", sender_id="42")
    handler(_cm(f"/pair {issued.code}", message_id="m0"))
    handler(_cm("DELETE record r1", message_id="m1"))
    code = _code(channel)

    intruder = ChannelMessage(
        channel="telegram",
        sender="99",
        content=f"/approve {code}",
        message_id="m9",
        conversation_id="chat-9",
    )
    handler(intruder)

    assert tool.calls == []
    assert "not paired" in _last_sent(channel)


def test_free_form_yes_still_reaches_the_agent_but_authorizes_nothing(tmp_path):
    tool = _Deleter()
    system = _system(tmp_path, tool)
    channel = MagicMock()
    handler = _wire(system, channel)

    issued = PairingStore().issue(channel_type="telegram", sender_id="42")
    handler(_cm(f"/pair {issued.code}", message_id="m0"))
    handler(_cm("DELETE record r1", message_id="m1"))

    handler(_cm("yes", message_id="m2"))

    assert tool.calls == []
    assert _last_sent(channel) == "hello"
