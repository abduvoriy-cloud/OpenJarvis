"""Home Assistant MCP: ``jarvis add`` → ``mcp-servers.json`` → real HTTP MCP.

A real loopback Streamable HTTP MCP server (stdlib ``http.server``) stands in
for Home Assistant.  It requires ``Authorization: Bearer <token>`` on every
request, performs the MCP ``initialize`` + ``notifications/initialized``
handshake, advertises two Home Assistant tools, and records every
``tools/call``.  No part of the transport, loader or adapter is mocked.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

import pytest
from click.testing import CliRunner

from openjarvis.cli.add_cmd import add
from openjarvis.core.config import MCPConfig
from tests.mcp.mock_ha_server import DEFAULT_TOKEN, MockHomeAssistantServer

_TOKEN = DEFAULT_TOKEN


@pytest.fixture
def mock_ha_server():
    with MockHomeAssistantServer(_TOKEN) as server:
        yield server


def _add_home_assistant(tmp_path: Path, url: str, token: str) -> tuple[Path, Path]:
    mcp_dir = tmp_path / "mcp"
    servers_file = tmp_path / "mcp-servers.json"
    with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
        mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
    ):
        result = CliRunner().invoke(
            add,
            ["home-assistant", "--url", url, "--key", token],
        )
        assert result.exit_code == 0, result.output
        assert token not in result.output
    return mcp_dir, servers_file


def test_add_then_loader_connects_with_bearer_and_calls_tool(
    tmp_path: Path, mock_ha_server: MockHomeAssistantServer
) -> None:
    _mcp_dir, servers_file = _add_home_assistant(
        tmp_path, mock_ha_server.url, _TOKEN
    )

    from openjarvis.mcp.loader import load_mcp_tools_from_config

    tools, clients = load_mcp_tools_from_config(
        MCPConfig(enabled=True, servers=str(servers_file)),
        config_dir=tmp_path,
    )
    try:
        names = {tool.spec.name for tool in tools}
        assert names == {"ha_turn_on", "ha_get_state"}
        # External MCP tools stay untrusted by default.
        assert all(tool.spec.requires_confirmation for tool in tools)

        turn_on = next(t for t in tools if t.spec.name == "ha_turn_on")
        result = turn_on.execute(entity_id="light.kitchen")
        assert result.success is True
        payload = json.loads(result.content)
        assert payload == {
            "tool": "ha_turn_on",
            "entity_id": "light.kitchen",
            "state": "on",
        }
    finally:
        for client in clients:
            client.close()

    # The full MCP handshake ran against the server, every request carried
    # the Bearer token, and the call reached the Home Assistant tool.
    assert mock_ha_server.methods == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
    ]
    assert mock_ha_server.authorization_headers == [f"Bearer {_TOKEN}"] * 4
    # The session id returned by the server is echoed on later requests.
    assert mock_ha_server.session_headers[0] == ""
    assert mock_ha_server.session_headers[1] == "mock-ha-session-1"
    assert mock_ha_server.session_headers[-1] == "mock-ha-session-1"
    assert mock_ha_server.tool_calls == [
        ("ha_turn_on", {"entity_id": "light.kitchen"})
    ]
    assert mock_ha_server.request_paths == ["/api/mcp"] * 4


def test_wrong_token_server_is_skipped_and_healthy_server_still_loads(
    tmp_path: Path, mock_ha_server: MockHomeAssistantServer
) -> None:
    servers_file = tmp_path / "mcp-servers.json"
    servers_file.write_text(
        json.dumps(
            [
                {
                    "name": "home-assistant-bad",
                    "url": mock_ha_server.url,
                    "token": "wrong-token",
                },
                {
                    "name": "home-assistant-good",
                    "url": mock_ha_server.url,
                    "token": _TOKEN,
                },
            ]
        ),
        encoding="utf-8",
    )

    from openjarvis.mcp.loader import load_mcp_tools_from_config

    tools, clients = load_mcp_tools_from_config(
        MCPConfig(enabled=True, servers=str(servers_file)),
        config_dir=tmp_path,
    )
    try:
        assert {t.spec.name for t in tools} == {"ha_turn_on", "ha_get_state"}
        result = next(t for t in tools if t.spec.name == "ha_get_state").execute(
            entity_id="sensor.temperature"
        )
        assert result.success is True
        assert json.loads(result.content)["entity_id"] == "sensor.temperature"
    finally:
        for client in clients:
            client.close()

    # The bad server was rejected at initialize while the good one performed
    # its own full handshake and call. Servers load concurrently, so request
    # arrival order is not deterministic -- count the headers instead.
    headers = mock_ha_server.authorization_headers
    assert headers.count("Bearer wrong-token") == 1
    assert headers.count(f"Bearer {_TOKEN}") == 4
    assert mock_ha_server.tool_calls == [
        ("ha_get_state", {"entity_id": "sensor.temperature"})
    ]


def test_missing_token_is_not_sent_and_server_unreachable(
    tmp_path: Path, mock_ha_server: MockHomeAssistantServer
) -> None:
    servers_file = tmp_path / "mcp-servers.json"
    servers_file.write_text(
        json.dumps([{"name": "home-assistant", "url": mock_ha_server.url}]),
        encoding="utf-8",
    )

    from openjarvis.mcp.loader import load_mcp_tools_from_config

    tools, clients = load_mcp_tools_from_config(
        MCPConfig(enabled=True, servers=str(servers_file)),
        config_dir=tmp_path,
    )
    assert tools == []
    assert clients == []
    # No Authorization header was sent (empty string), so the server refused.
    assert mock_ha_server.authorization_headers == [""]
