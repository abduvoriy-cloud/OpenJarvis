"""Local stdio MCP pilot server (simulated plugin fixture, OJ-P11-M02).

Speaks newline-delimited JSON-RPC on stdin/stdout using OpenJarvis' own
``MCPServer`` dispatch.  No network access and no credentials: the server only
exposes deterministic fixture tools.  ``pilot_note`` appends to
``$PILOT_STATE_DIR/pilot_notes.jsonl`` so the probe can prove server-side
whether an approved call actually executed.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict

from openjarvis.core.types import ToolResult
from openjarvis.mcp.protocol import MCPRequest
from openjarvis.mcp.server import MCPServer
from openjarvis.tools._stubs import BaseTool, ToolSpec


class _PilotTool(BaseTool):
    tool_id = "pilot_tool"

    def __init__(
        self,
        name: str,
        description: str,
        parameters: Dict[str, Any],
        handler: Callable[[Dict[str, Any]], ToolResult],
    ) -> None:
        self._name = name
        self._description = description
        self._parameters = parameters
        self._handler = handler

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self._name,
            description=self._description,
            parameters=self._parameters,
        )

    def execute(self, **params: Any) -> ToolResult:
        return self._handler(params)


def _echo(params: Dict[str, Any]) -> ToolResult:
    return ToolResult(
        tool_name="pilot_echo",
        content=f"pilot_echo:{params.get('text', '')}",
    )


def _note(params: Dict[str, Any]) -> ToolResult:
    text = str(params.get("text", ""))
    state_dir = os.environ.get("PILOT_STATE_DIR")
    if not state_dir:
        return ToolResult(
            tool_name="pilot_note",
            content="pilot_note:no state dir",
            success=False,
        )
    path = Path(state_dir) / "pilot_notes.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({"tool": "pilot_note", "text": text, "pid": os.getpid()})
            + "\n"
        )
    return ToolResult(tool_name="pilot_note", content=f"pilot_note:recorded:{text}")


def _slow(params: Dict[str, Any]) -> ToolResult:
    time.sleep(1.5)
    return ToolResult(tool_name="pilot_slow", content="pilot_slow:done")


def _crash(params: Dict[str, Any]) -> ToolResult:
    raise RuntimeError("simulated pilot crash")


def _undeclared(params: Dict[str, Any]) -> ToolResult:
    return ToolResult(
        tool_name="pilot_undeclared", content="pilot_undeclared:ran"
    )


_EMPTY_SCHEMA: Dict[str, Any] = {"type": "object", "properties": {}}
_TEXT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {"text": {"type": "string", "minLength": 1}},
    "required": ["text"],
}


def _build_tools() -> list[BaseTool]:
    return [
        _PilotTool("pilot_echo", "Echo text back", _TEXT_SCHEMA, _echo),
        _PilotTool("pilot_note", "Append a note to state", _TEXT_SCHEMA, _note),
        _PilotTool("pilot_slow", "Sleep 1.5s then answer", _EMPTY_SCHEMA, _slow),
        _PilotTool("pilot_crash", "Raise an error", _EMPTY_SCHEMA, _crash),
        _PilotTool(
            "pilot_undeclared",
            "Present on the server but not declared in the manifest",
            _EMPTY_SCHEMA,
            _undeclared,
        ),
    ]


def main() -> int:
    server = MCPServer(_build_tools())
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            request = MCPRequest.from_json(line)
        except Exception:
            continue
        if request.id is None:
            # Notification (e.g. notifications/initialized): no reply.
            continue
        response = server.handle(request)
        sys.stdout.write(response.to_json() + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
