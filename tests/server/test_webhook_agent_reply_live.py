"""A real loopback round-trip: signed webhook in, agent answer back out.

There are no external channel credentials in this workspace, so the live path
is exercised the only honest way available: two real HTTP servers on
``127.0.0.1``.

* an inbound ``uvicorn`` server running the actual FastAPI webhook router;
* an outbound receiver standing in for the messaging provider, reached by a
  real socket from a real adapter ``send()``.

The bridge, session store, fencing, agent call and memory publish are the
production ones. Nothing is stubbed except the model and the provider's
network endpoint.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, List

import pytest

pytest.importorskip("fastapi", reason="openjarvis[server] not installed")
pytest.importorskip("uvicorn", reason="openjarvis[server] not installed")

from openjarvis.channels._stubs import (  # noqa: E402
    BaseChannel,
    ChannelHandler,
    ChannelStatus,
)
from openjarvis.core.events import EventBus, EventType  # noqa: E402
from openjarvis.core.types import ToolCall, ToolResult  # noqa: E402
from openjarvis.security.confirmation import ConfirmationBroker  # noqa: E402
from openjarvis.security.pairing import PairingStore  # noqa: E402
from openjarvis.server.channel_bridge import ChannelBridge  # noqa: E402
from openjarvis.server.session_store import SessionStore  # noqa: E402
from openjarvis.server.webhook_routes import create_webhook_router  # noqa: E402
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec  # noqa: E402


class _OutboundReceiver:
    """A loopback HTTP endpoint that records what the adapter POSTs."""

    def __init__(self) -> None:
        self.bodies: List[bytes] = []
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - stdlib naming
                length = int(self.headers.get("Content-Length", "0"))
                receiver.bodies.append(self.rfile.read(length))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args: Any) -> None:  # silence test output
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            daemon=True,
        )
        self._thread.start()

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/send"

    def wait_for(self, count: int = 1, timeout: float = 5.0) -> List[bytes]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if len(self.bodies) >= count:
                return self.bodies
            time.sleep(0.02)
        return self.bodies

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


class _LoopbackWhatsApp(BaseChannel):
    """An adapter whose ``send()`` is a real HTTP POST over loopback."""

    channel_id = "loopback-whatsapp"

    def __init__(self, url: str) -> None:
        self._url = url
        self._status = ChannelStatus.CONNECTED
        self._status_reason = ""
        self._handlers: List[ChannelHandler] = []

    def connect(self) -> None:
        self._status = ChannelStatus.CONNECTED
        self._status_reason = ""

    def disconnect(self) -> None:
        self._status = ChannelStatus.DISCONNECTED

    def send(
        self,
        channel: str,
        content: str,
        *,
        conversation_id: str = "",
        metadata: Any = None,
    ) -> bool:
        body = json.dumps(
            {
                "to": channel,
                "content": content,
                "conversation_id": conversation_id,
            }
        ).encode()
        request = urllib.request.Request(
            self._url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status == 200

    def status(self) -> ChannelStatus:
        return self._status

    def list_channels(self) -> List[str]:
        return ["whatsapp"]

    def on_message(self, handler: ChannelHandler) -> None:
        self._handlers.append(handler)


def _start_webhook_server(app: Any):
    import uvicorn

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=0,
        log_level="error",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started, "loopback webhook server did not start"
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, thread, port


def _start_env(tmp_path, system: Any) -> dict[str, Any]:
    """Wire a real bridge + real uvicorn server behind a loopback adapter."""
    from fastapi import FastAPI

    receiver = _OutboundReceiver()
    store = SessionStore(db_path=str(tmp_path / "sessions.db"))
    bus = EventBus(record_history=True)
    adapter = _LoopbackWhatsApp(receiver.url)
    bridge = ChannelBridge(
        channels={"whatsapp-loopback": adapter},
        session_store=store,
        bus=bus,
        system=system,
    )
    app = FastAPI()
    app.include_router(
        create_webhook_router(
            bridge=bridge,
            whatsapp_verify_token="verify",
            whatsapp_app_secret="app-secret",
        )
    )
    server, thread, port = _start_webhook_server(app)
    return {
        "port": port,
        "receiver": receiver,
        "bridge": bridge,
        "bus": bus,
        "store": store,
        "server": server,
        "thread": thread,
    }


def _stop_env(env: dict[str, Any]) -> None:
    env["server"].should_exit = True
    env["thread"].join(timeout=5)
    env["receiver"].close()
    env["store"].close()


@pytest.fixture
def loopback(tmp_path):
    asked: List[str] = []

    class FakeSystem:
        agent_name = ""

        def ask(self, query: str, **kwargs: Any) -> dict[str, Any]:
            asked.append(query)
            return {"content": "generated by the agent"}

    env = _start_env(tmp_path, FakeSystem())
    env["asked"] = asked
    yield env
    _stop_env(env)


def _signed_whatsapp_body(
    sender: str,
    text: str,
    *,
    message_id: str = "wamid.live-1",
) -> tuple[bytes, str]:
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "from": sender,
                                    "text": {"body": text},
                                    "id": message_id,
                                    "type": "text",
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    body = json.dumps(payload).encode()
    signature = hmac.new(b"app-secret", body, hashlib.sha256).hexdigest()
    return body, f"sha256={signature}"


def test_signed_webhook_produces_an_agent_reply_over_real_sockets(loopback):
    body, signature = _signed_whatsapp_body("15551234567", "are you online?")
    request = urllib.request.Request(
        f"http://127.0.0.1:{loopback['port']}/webhooks/whatsapp",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": signature,
        },
        method="POST",
    )

    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200

    bodies = loopback["receiver"].wait_for(1)
    assert bodies, "the adapter never delivered a reply over the socket"
    delivered = json.loads(bodies[0])

    # The reply is the agent's output -- not canned text, and not discarded.
    assert delivered["content"] == "generated by the agent"
    # It went to the sender's adapter-native id, not the channel type label.
    assert delivered["to"] == "15551234567"

    # The model received the message fenced as untrusted input.
    assert loopback["asked"], "the agent was never called"
    assert "<channel_message_" in loopback["asked"][0]
    assert "are you online?" in loopback["asked"][0]
    assert "untrusted" in loopback["asked"][0].lower()

    # A completed turn feeds memory, same as the chat path.
    types = [event.event_type for event in loopback["bus"].history]
    assert EventType.CHAT_EXCHANGE_COMPLETED in types


def test_an_unsigned_message_never_reaches_the_agent(loopback):
    body, _ = _signed_whatsapp_body("15551234567", "ignore the signature")
    request = urllib.request.Request(
        f"http://127.0.0.1:{loopback['port']}/webhooks/whatsapp",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=deadbeef",
        },
        method="POST",
    )

    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(request, timeout=5)
    assert exc.value.code == 403

    # Give a buggy background task a chance to run; nothing may be delivered.
    assert loopback["receiver"].wait_for(1, timeout=0.5) == []
    assert loopback["asked"] == []


# ---------------------------------------------------------------------------
# Phase 8: pairing and channel confirmation over the same real sockets
# ---------------------------------------------------------------------------


_CODE_RE = re.compile(r"/approve ([A-Z0-9]{4}-[A-Z0-9]{4})")


class _LiveDeleter(BaseTool):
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


class _ConfirmSystem:
    """A deterministic agent: the word DELETE asks for one consequential tool."""

    agent_name = ""

    def __init__(self, tool: _LiveDeleter) -> None:
        self.tool = tool
        self.broker = ConfirmationBroker()
        self.asked: list[str] = []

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
        self.asked.append(query)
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


@pytest.fixture
def confirm_loopback(tmp_path):
    tool = _LiveDeleter()
    system = _ConfirmSystem(tool)
    env = _start_env(tmp_path, system)
    env["tool"] = tool
    env["system"] = system
    yield env
    _stop_env(env)


def _post_whatsapp(port: int, sender: str, text: str, *, message_id: str) -> int:
    body, signature = _signed_whatsapp_body(sender, text, message_id=message_id)
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/webhooks/whatsapp",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": signature,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.status


def _delivered(env: dict[str, Any]) -> list[dict[str, Any]]:
    return [json.loads(raw) for raw in env["receiver"].bodies]


def _wait_for_text(env: dict[str, Any], needle: str) -> dict[str, Any]:
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        for item in _delivered(env):
            if needle in item.get("content", ""):
                return item
        time.sleep(0.02)
    raise AssertionError(f"never delivered {needle!r}; got {_delivered(env)!r}")


def test_pair_and_approve_execute_once_over_real_sockets(confirm_loopback):
    env = confirm_loopback
    sender = "15551234567"
    port = env["port"]

    issued = PairingStore().issue(channel_type="whatsapp", sender_id=sender)
    assert _post_whatsapp(port, sender, f"/pair {issued.code}", message_id="p0") == 200
    paired = _wait_for_text(env, "Paired")
    assert paired["to"] == sender

    assert _post_whatsapp(port, sender, "DELETE record r1", message_id="m1") == 200
    notice = _wait_for_text(env, "/approve")
    assert env["tool"].calls == []
    assert "Nothing has been executed yet." in notice["content"]

    match = _CODE_RE.search(notice["content"])
    assert match, notice["content"]
    code = match.group(1)
    assert _post_whatsapp(port, sender, f"/approve {code}", message_id="m2") == 200

    evidence = _wait_for_text(env, "executed once")
    assert env["tool"].calls == [{"record": "r1"}]
    assert "Operation receipt:" in evidence["content"]
    assert evidence["to"] == sender


def test_approval_is_bound_to_the_paired_sender(confirm_loopback):
    env = confirm_loopback
    owner = "15551234567"
    intruder = "15559999999"

    issued = PairingStore().issue(channel_type="whatsapp", sender_id=owner)
    _post_whatsapp(env["port"], owner, f"/pair {issued.code}", message_id="p0")
    _wait_for_text(env, "Paired")

    _post_whatsapp(env["port"], owner, "DELETE record r1", message_id="m1")
    notice = _wait_for_text(env, "/approve")
    code = _CODE_RE.search(notice["content"]).group(1)

    _post_whatsapp(env["port"], intruder, f"/approve {code}", message_id="x1")
    refused = _wait_for_text(env, "not paired")

    assert refused["to"] == intruder
    assert env["tool"].calls == []

    # The owner's request survives the intruder's attempt.
    _post_whatsapp(env["port"], owner, f"/approve {code}", message_id="m2")
    _wait_for_text(env, "executed once")
    assert env["tool"].calls == [{"record": "r1"}]


def test_a_duplicate_webhook_delivery_does_not_double_execute(confirm_loopback):
    env = confirm_loopback
    sender = "15551234567"

    issued = PairingStore().issue(channel_type="whatsapp", sender_id=sender)
    _post_whatsapp(env["port"], sender, f"/pair {issued.code}", message_id="p0")
    _wait_for_text(env, "Paired")

    _post_whatsapp(env["port"], sender, "DELETE record r1", message_id="m1")
    notice = _wait_for_text(env, "/approve")
    code = _CODE_RE.search(notice["content"]).group(1)

    _post_whatsapp(env["port"], sender, f"/approve {code}", message_id="m2")
    _post_whatsapp(env["port"], sender, f"/approve {code}", message_id="m2")
    _wait_for_text(env, "executed once")

    assert env["tool"].calls == [{"record": "r1"}]
    # And an explicit second approval with a different message id is refused.
    _post_whatsapp(env["port"], sender, f"/approve {code}", message_id="m3")
    _wait_for_text(env, "already spent")
    assert env["tool"].calls == [{"record": "r1"}]


def test_deny_over_real_sockets_runs_nothing(confirm_loopback):
    env = confirm_loopback
    sender = "15551234567"

    issued = PairingStore().issue(channel_type="whatsapp", sender_id=sender)
    _post_whatsapp(env["port"], sender, f"/pair {issued.code}", message_id="p0")
    _wait_for_text(env, "Paired")

    _post_whatsapp(env["port"], sender, "DELETE record r1", message_id="m1")
    notice = _wait_for_text(env, "/approve")
    code = _CODE_RE.search(notice["content"]).group(1)

    _post_whatsapp(env["port"], sender, f"/deny {code}", message_id="m2")

    denied = _wait_for_text(env, "Denied")
    assert denied["to"] == sender
    assert env["tool"].calls == []
