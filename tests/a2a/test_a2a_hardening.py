"""A2A hardening tests: persistent tasks, device registry, CLI pairing."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner
from fastapi.testclient import TestClient

from openjarvis.a2a.devices import DeviceRegistry
from openjarvis.a2a.http import create_a2a_app
from openjarvis.a2a.protocol import AgentCard
from openjarvis.a2a.server import A2AServer


def _body(text: str = "ping", req_id: str = "1") -> dict:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tasks/send",
        "params": {"message": {"role": "user", "parts": [{"text": text}]}},
    }


def test_task_store_survives_restart(tmp_path: Path):
    db = str(tmp_path / "tasks.db")
    first = A2AServer(
        AgentCard(name="node"),
        handler=lambda text: f"echo:{text}",
        store_path=db,
    )
    resp = first.handle_request(_body("hello"))
    task_id = resp["result"]["id"]
    assert resp["result"]["state"] == "completed"

    # A new server instance on the same DB sees the task without re-running it.
    second_calls = []

    def handler(text: str) -> str:
        second_calls.append(text)
        return "should not run"

    second = A2AServer(
        AgentCard(name="node"),
        handler=handler,
        store_path=db,
    )
    got = second.handle_request(
        {"jsonrpc": "2.0", "id": "2", "method": "tasks/get", "params": {"id": task_id}}
    )
    assert got["result"]["id"] == task_id
    assert got["result"]["output"] == "echo:hello"
    assert second_calls == []

    canceled = second.handle_request(
        {
            "jsonrpc": "2.0",
            "id": "3",
            "method": "tasks/cancel",
            "params": {"id": task_id},
        }
    )
    assert canceled["result"]["state"] == "canceled"


def test_device_registry_pair_authenticate_revoke(tmp_path: Path):
    registry = DeviceRegistry(str(tmp_path / "devices.db"))
    device, token = registry.pair("Laptop")
    assert device.name == "Laptop"
    assert registry.authenticate(token) is True
    assert registry.authenticate("wrong") is False

    listed = registry.list()
    assert len(listed) == 1
    assert listed[0].last_seen_at is not None

    assert registry.revoke(device.device_id) is True
    assert registry.authenticate(token) is False
    assert registry.revoke("missing") is False


def test_server_accepts_device_token_and_rejects_after_revoke(tmp_path: Path):
    registry = DeviceRegistry(str(tmp_path / "devices.db"))
    device, device_token = registry.pair("Phone")
    server = A2AServer(
        AgentCard(name="node"),
        handler=lambda text: f"echo:{text}",
        auth_token="master-secret",
        device_registry=registry,
    )
    client = TestClient(create_a2a_app(server))

    ok = client.post(
        "/a2a/tasks",
        json=_body("via-device"),
        headers={"Authorization": f"Bearer {device_token}"},
    )
    assert ok.status_code == 200
    assert ok.json()["result"]["output"] == "echo:via-device"

    master = client.post(
        "/a2a/tasks",
        json=_body("via-master"),
        headers={"Authorization": "Bearer master-secret"},
    )
    assert master.status_code == 200

    registry.revoke(device.device_id)
    denied = client.post(
        "/a2a/tasks",
        json=_body("after-revoke"),
        headers={"Authorization": f"Bearer {device_token}"},
    )
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == -32001


def test_server_card_advertises_bearer_with_registry_only(tmp_path: Path):
    registry = DeviceRegistry(str(tmp_path / "devices.db"))
    server = A2AServer(
        AgentCard(name="node"),
        handler=lambda text: text,
        device_registry=registry,
    )
    card = TestClient(create_a2a_app(server)).get("/.well-known/agent.json")
    assert card.json()["authentication"] == {"schemes": ["bearer"]}


def test_cli_pair_devices_and_revoke(tmp_path: Path, monkeypatch):
    from openjarvis.cli import a2a_cmd

    db_path = str(tmp_path / "devices.db")
    monkeypatch.setattr(a2a_cmd, "_devices_db_path", lambda: db_path)
    runner = CliRunner()

    paired = runner.invoke(a2a_cmd.a2a, ["pair", "--name", "Tablet", "--json"])
    assert paired.exit_code == 0, paired.output
    payload = json.loads(paired.output)
    assert payload["name"] == "Tablet"
    assert payload["device_id"]
    assert payload["token"]

    listed = runner.invoke(a2a_cmd.a2a, ["devices", "--json"])
    assert listed.exit_code == 0, listed.output
    items = json.loads(listed.output)
    assert len(items) == 1
    assert items[0]["device_id"] == payload["device_id"]
    assert "token" not in items[0]

    revoked = runner.invoke(a2a_cmd.a2a, ["revoke", payload["device_id"]])
    assert revoked.exit_code == 0, revoked.output
    listed2 = json.loads(
        runner.invoke(a2a_cmd.a2a, ["devices", "--json"]).output
    )
    assert listed2[0]["revoked"] is True

    missing = runner.invoke(a2a_cmd.a2a, ["revoke", "nope"])
    assert missing.exit_code != 0


def test_serve_requires_both_tls_files():
    from openjarvis.cli import a2a_cmd

    runner = CliRunner()
    result = runner.invoke(
        a2a_cmd.a2a,
        ["serve", "--token", "sek", "--tls-cert", "only-cert.pem"],
    )
    assert result.exit_code != 0
    assert "both --tls-cert and --tls-key" in result.output
