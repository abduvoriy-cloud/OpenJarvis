"""HTTP transport tests for the A2A server."""

from __future__ import annotations

from fastapi.testclient import TestClient

from openjarvis.a2a.http import create_a2a_app
from openjarvis.a2a.protocol import AgentCard
from openjarvis.a2a.server import A2AServer


def _server(*, auth_token: str | None = None) -> A2AServer:
    return A2AServer(
        AgentCard(name="RemoteNode", description="remote", url="http://node.local"),
        handler=lambda text: f"echo:{text}",
        auth_token=auth_token,
    )


def _send_body(text: str = "ping") -> dict:
    return {
        "jsonrpc": "2.0",
        "id": "req-1",
        "method": "tasks/send",
        "params": {"message": {"role": "user", "parts": [{"text": text}]}},
    }


def test_agent_card_route_is_public_and_advertises_auth():
    client = TestClient(create_a2a_app(_server(auth_token="sek")))
    resp = client.get("/.well-known/agent.json")
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "RemoteNode"
    assert body["authentication"] == {"schemes": ["bearer"]}


def test_agent_card_has_no_auth_scheme_when_unauthenticated():
    client = TestClient(create_a2a_app(_server()))
    resp = client.get("/.well-known/agent.json")
    assert resp.status_code == 200
    assert resp.json()["authentication"] == {}


def test_tasks_requires_bearer_token_when_configured():
    client = TestClient(create_a2a_app(_server(auth_token="sek")))
    resp = client.post("/a2a/tasks", json=_send_body())
    assert resp.status_code == 401
    body = resp.json()
    assert body["error"]["code"] == -32001
    assert body["id"] == "req-1"


def test_tasks_rejects_wrong_bearer_token():
    client = TestClient(create_a2a_app(_server(auth_token="sek")))
    resp = client.post(
        "/a2a/tasks",
        json=_send_body(),
        headers={"Authorization": "Bearer wrong"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == -32001


def test_tasks_accepts_correct_bearer_token_and_executes():
    client = TestClient(create_a2a_app(_server(auth_token="sek")))
    resp = client.post(
        "/a2a/tasks",
        json=_send_body("hello"),
        headers={"Authorization": "Bearer sek"},
    )
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["state"] == "completed"
    assert result["output"] == "echo:hello"


def test_tasks_works_unauthenticated_when_no_token_configured():
    client = TestClient(create_a2a_app(_server()))
    resp = client.post("/a2a/tasks", json=_send_body("hi"))
    assert resp.status_code == 200
    assert resp.json()["result"]["output"] == "echo:hi"


def test_tasks_rejects_invalid_json_body():
    client = TestClient(create_a2a_app(_server()))
    resp = client.post(
        "/a2a/tasks",
        content=b"not-json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == -32700


def test_tasks_returns_jsonrpc_error_for_unknown_method():
    client = TestClient(create_a2a_app(_server()))
    resp = client.post(
        "/a2a/tasks",
        json={"jsonrpc": "2.0", "id": "2", "method": "nope", "params": {}},
    )
    assert resp.status_code == 200
    assert resp.json()["error"]["code"] == -32601
