"""A2A client, remote-node loopback, and tool-adapter tests."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator, Optional, Tuple

import pytest
import uvicorn

from openjarvis.a2a.client import A2AClient, A2AClientError
from openjarvis.a2a.http import create_a2a_app
from openjarvis.a2a.protocol import AgentCard
from openjarvis.a2a.server import A2AServer
from openjarvis.a2a.tool import A2AAgentTool


@contextmanager
def _live_node(
    *,
    auth_token: Optional[str] = None,
    handler: Callable[[str], str] = lambda text: f"echo:{text}",
) -> Iterator[Tuple[str, A2AServer]]:
    server = A2AServer(
        AgentCard(name="Remote Node", description="remote node", url=""),
        handler=handler,
        auth_token=auth_token,
    )
    app = create_a2a_app(server)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    uv = uvicorn.Server(config)
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10.0
    while not uv.started and time.time() < deadline:
        if not thread.is_alive():
            break
        time.sleep(0.02)
    if not uv.started:
        uv.should_exit = True
        thread.join(timeout=5)
        pytest.fail("A2A loopback node failed to start")
    port = uv.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", server
    finally:
        uv.should_exit = True
        thread.join(timeout=10)


def test_client_discovers_unauthenticated_node_over_loopback():
    with _live_node() as (url, _server):
        client = A2AClient(url, timeout=10.0)
        card = client.discover()
        assert card.name == "Remote Node"
        assert card.authentication == {}


def test_client_with_token_roundtrip_send_get_cancel():
    with _live_node(auth_token="sek") as (url, _server):
        client = A2AClient(url, timeout=10.0, auth_token="sek")
        card = client.discover()
        assert card.authentication == {"schemes": ["bearer"]}

        sent = client.send_task("hello")
        assert sent.state == "completed"
        assert sent.output_text == "echo:hello"
        assert sent.task_id

        fetched = client.get_task(sent.task_id)
        assert fetched.task_id == sent.task_id
        assert fetched.state == "completed"
        assert fetched.output_text == "echo:hello"

        canceled = client.cancel_task(sent.task_id)
        assert canceled.state == "canceled"


def test_client_missing_token_gets_401_on_task_but_can_discover():
    with _live_node(auth_token="sek") as (url, _server):
        client = A2AClient(url, timeout=10.0)
        card = client.discover()
        assert card.authentication == {"schemes": ["bearer"]}
        with pytest.raises(A2AClientError) as excinfo:
            client.send_task("hello")
        assert excinfo.value.status_code == 401
        assert "Unauthorized" in str(excinfo.value)


def test_client_wrong_token_gets_401():
    with _live_node(auth_token="sek") as (url, _server):
        client = A2AClient(url, timeout=10.0, auth_token="nope")
        with pytest.raises(A2AClientError) as excinfo:
            client.send_task("hello")
        assert excinfo.value.status_code == 401


def test_client_raises_on_jsonrpc_task_not_found():
    with _live_node() as (url, _server):
        client = A2AClient(url, timeout=10.0)
        with pytest.raises(A2AClientError) as excinfo:
            client.get_task("does-not-exist")
        assert excinfo.value.code == -32602


def test_agent_tool_calls_remote_node_with_auth():
    with _live_node(auth_token="sek") as (url, _server):
        tool = A2AAgentTool(A2AClient(url, timeout=10.0, auth_token="sek"))
        assert tool.spec.category == "a2a"
        assert tool.spec.required_capabilities == ["network:fetch"]
        result = tool.execute(input="ping")
        assert result.success is True
        assert result.content == "echo:ping"
        assert result.metadata["task_id"]


def test_agent_tool_reports_failure_when_unauthorized():
    with _live_node(auth_token="sek") as (url, _server):
        tool = A2AAgentTool(A2AClient(url, timeout=10.0))
        result = tool.execute(input="ping")
        assert result.success is False
        assert "Unauthorized" in result.content


def test_client_surfaces_failed_task_state():
    def bad_handler(text: str) -> str:
        raise ValueError("boom")

    with _live_node(handler=bad_handler) as (url, _server):
        client = A2AClient(url, timeout=10.0)
        task = client.send_task("hello")
        assert task.state == "failed"
        assert task.output_text == "boom"
