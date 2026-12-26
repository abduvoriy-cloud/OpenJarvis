"""Minimal loopback Streamable-HTTP MCP server standing in for Home Assistant.

It requires ``Authorization: Bearer <token>`` on every request, answers the MCP
``initialize`` / ``notifications/initialized`` handshake with an
``Mcp-Session-Id`` header, advertises two Home Assistant tools, and records
every method, header and ``tools/call`` for assertions.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

DEFAULT_TOKEN = "ha-test-long-lived-token"


class _Handler(BaseHTTPRequestHandler):
    server_version = "MockHomeAssistant/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any] | None = None,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        owner: MockHomeAssistantServer = self.server.owner  # type: ignore[attr-defined]
        owner.request_paths.append(self.path)
        owner.authorization_headers.append(self.headers.get("Authorization", ""))
        if self.headers.get("Authorization", "") != f"Bearer {owner.token}":
            self._send_json(401, {"error": "unauthorized"})
            return

        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            self._send_json(400, {"error": "invalid json"})
            return

        method = payload.get("method", "")
        request_id = payload.get("id")
        owner.methods.append(method)
        owner.session_headers.append(self.headers.get("Mcp-Session-Id", ""))

        if request_id is None:
            # JSON-RPC notification (notifications/initialized) — 202 Accepted.
            self._send_json(202, None)
            return

        if method == "initialize":
            result: dict[str, Any] = {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mock-home-assistant", "version": "0.1.0"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "ha_turn_on",
                        "description": "Turn on a Home Assistant entity",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "entity_id": {
                                    "type": "string",
                                    "description": "e.g. light.kitchen",
                                }
                            },
                            "required": ["entity_id"],
                        },
                    },
                    {
                        "name": "ha_get_state",
                        "description": "Read the state of a Home Assistant entity",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"entity_id": {"type": "string"}},
                            "required": ["entity_id"],
                        },
                    },
                ]
            }
        elif method == "tools/call":
            params = payload.get("params", {})
            tool_name = params.get("name", "")
            arguments = params.get("arguments", {})
            owner.tool_calls.append((tool_name, arguments))
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "tool": tool_name,
                                "entity_id": arguments.get("entity_id"),
                                "state": "on",
                            }
                        ),
                    }
                ],
                "isError": False,
            }
        else:
            result = {}

        self._send_json(
            200,
            {"jsonrpc": "2.0", "id": request_id, "result": result},
            extra_headers={"Mcp-Session-Id": "mock-ha-session-1"},
        )


class MockHomeAssistantServer:
    """Start/stop a loopback mock Home Assistant MCP endpoint."""

    def __init__(self, token: str = DEFAULT_TOKEN) -> None:
        self.token = token
        self.request_paths: list[str] = []
        self.authorization_headers: list[str] = []
        self.methods: list[str] = []
        self.session_headers: list[str] = []
        self.tool_calls: list[tuple[str, dict[str, Any]]] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.owner = self  # type: ignore[attr-defined]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/api/mcp"

    def start(self) -> MockHomeAssistantServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def __enter__(self) -> MockHomeAssistantServer:
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()
