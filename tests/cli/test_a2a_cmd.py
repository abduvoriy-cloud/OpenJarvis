"""CLI tests for ``jarvis a2a`` (remote-node server and client calls)."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from typing import Iterator, Optional

import pytest
import uvicorn
from click.testing import CliRunner

from openjarvis.a2a.http import create_a2a_app
from openjarvis.a2a.protocol import AgentCard
from openjarvis.a2a.server import A2AServer
from openjarvis.cli.a2a_cmd import a2a


@contextmanager
def _live_node(auth_token: Optional[str] = None) -> Iterator[str]:
    server = A2AServer(
        AgentCard(name="CLI Node", description="remote", url=""),
        handler=lambda text: f"echo:{text}",
        auth_token=auth_token,
    )
    app = create_a2a_app(server)
    uv = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    )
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
        yield f"http://127.0.0.1:{port}"
    finally:
        uv.should_exit = True
        thread.join(timeout=10)


def test_serve_refuses_without_token():
    runner = CliRunner()
    result = runner.invoke(a2a, ["serve", "--host", "127.0.0.1", "--port", "0"])
    assert result.exit_code != 0
    assert "Refusing to start an unauthenticated A2A node" in result.output


def test_serve_refuses_unauthenticated_non_loopback():
    runner = CliRunner()
    result = runner.invoke(
        a2a,
        ["serve", "--host", "0.0.0.0", "--port", "0", "--allow-unauthenticated"],
    )
    assert result.exit_code != 0
    assert "Refusing to start an unauthenticated A2A node" in result.output


def test_cli_card_send_get_cancel_roundtrip():
    runner = CliRunner()
    with _live_node(auth_token="sek") as url:
        card = runner.invoke(a2a, ["card", url, "--token", "sek", "--json"])
        assert card.exit_code == 0, card.output
        card_data = json.loads(card.output)
        assert card_data["name"] == "CLI Node"
        assert card_data["authentication"] == {"schemes": ["bearer"]}

        sent = runner.invoke(
            a2a, ["send", url, "hello", "--token", "sek", "--json"]
        )
        assert sent.exit_code == 0, sent.output
        sent_data = json.loads(sent.output)
        assert sent_data["state"] == "completed"
        assert sent_data["output"] == "echo:hello"
        task_id = sent_data["id"]
        assert task_id

        got = runner.invoke(a2a, ["get", url, task_id, "--token", "sek"])
        assert got.exit_code == 0, got.output
        assert "state=completed" in got.output
        assert "echo:hello" in got.output

        canceled = runner.invoke(
            a2a, ["cancel", url, task_id, "--token", "sek", "--json"]
        )
        assert canceled.exit_code == 0, canceled.output
        assert json.loads(canceled.output)["state"] == "canceled"


def test_cli_uses_env_token_and_reports_unauthorized():
    runner = CliRunner()
    with _live_node(auth_token="sek") as url:
        ok = runner.invoke(
            a2a,
            ["send", url, "hi"],
            env={"OPENJARVIS_A2A_TOKEN": "sek"},
        )
        assert ok.exit_code == 0, ok.output
        assert "echo:hi" in ok.output

        denied = runner.invoke(a2a, ["send", url, "hi"])
        assert denied.exit_code != 0
        assert "Unauthorized" in denied.output
