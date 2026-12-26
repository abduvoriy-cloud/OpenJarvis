"""Long end-to-end agent flow: memory → reminder → smart-home MCP, over HTTP.

Only the *inference engine* is scripted (the same substitution
``tests/integration/test_live_http_execution.py`` makes).  Every other layer is
the shipped one:

* uvicorn serves the real FastAPI app built by ``create_app`` and the request is
  a real ``POST /v1/chat/completions`` on a loopback socket;
* ``JarvisAgent`` plans and dispatches through the real
  ``OrchestrationCoordinator``; the ``native_react`` steps run the real
  ``ToolExecutor`` and the trusted verifier registry;
* ``memory_manage`` reads/writes a real ``MEMORY.md`` file on disk;
* ``reminder_create`` writes to a real SQLite ``SchedulerStore`` and its
  verifier re-opens that store to mint a ``verified`` receipt;
* the Home Assistant tool is discovered from a real loopback Streamable-HTTP
  MCP server (Bearer auth + ``Mcp-Session-Id``) via ``load_mcp_tools_from_config``
  and invoked through the real ``MCPToolAdapter``.

The flow spans three requests and fresh app/agent objects between them, so the
later turns only know what the earlier turns actually persisted.
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator, List, Sequence

import httpx
import pytest

from openjarvis.core.config import MCPConfig, load_config
from openjarvis.core.registry import AgentRegistry
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities
from openjarvis.tools import reminder_tools
from openjarvis.tools.memory_manage import MemoryManageTool
from openjarvis.tools.reminder_tools import ReminderCreateTool
from tests.mcp.mock_ha_server import MockHomeAssistantServer

_MODEL = "qwen3.5:2b"


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class ScriptedEngine:
    """Return prepared contents in order; record the messages it was given."""

    engine_id = "ollama"

    def __init__(self, contents: Sequence[str]) -> None:
        self.contents: List[str] = list(contents)
        self.calls = 0
        self.seen_messages: List[List[str]] = []

    def list_models(self) -> List[str]:
        return [_MODEL]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.calls += 1
        self.seen_messages.append(
            [str(getattr(message, "content", message) or "") for message in messages]
        )
        content = self.contents.pop(0) if self.contents else "ok"
        return {
            "content": content,
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }


def _register_agents() -> None:
    import openjarvis.agents  # noqa: F401
    from openjarvis.agents.native_react import NativeReActAgent

    if not AgentRegistry.contains("native_react"):
        AgentRegistry.register("native_react")(NativeReActAgent)
    if not AgentRegistry.contains("jarvis"):
        from openjarvis.agents.jarvis import JarvisAgent

        AgentRegistry.register("jarvis")(JarvisAgent)


@contextmanager
def _live_server(app) -> Iterator[str]:
    """Serve *app* on an ephemeral loopback port and return its base URL."""
    import uvicorn

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=0,
        log_level="error",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="e2e-uvicorn", daemon=True)
    thread.start()
    deadline = time.time() + 60
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError("uvicorn exited before it started serving")
        if time.time() > deadline:
            raise RuntimeError("uvicorn did not start within 60s")
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=60)
        assert not thread.is_alive(), "server thread did not stop on shutdown"


def _build_app(engine, tools, *, tmp_path, db_name: str):
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.server.app import create_app

    agent = JarvisAgent(
        engine,
        _MODEL,
        tools=tools,
        # MCP tools are untrusted and require explicit confirmation; this test
        # plays the approving user (the confirmation path itself is covered by
        # the security suite). ``interactive=True`` is what the executor gates
        # on -- a callback without it is refused as confirmation_unavailable.
        interactive=True,
        confirm_callback=lambda _prompt: True,
    )
    cfg = load_config()
    cfg.agent.context_from_memory = False
    cfg.history.db_path = str(tmp_path / f"{db_name}-history.db")
    cfg.traces.db_path = str(tmp_path / f"{db_name}-traces.db")
    app = create_app(
        engine,
        _MODEL,
        agent=agent,
        agent_name="jarvis",
        config=cfg,
    )
    return app


def _post(base_url: str, content: str) -> dict:
    body = {
        "model": _MODEL,
        "messages": [{"role": "user", "content": content}],
    }
    response = httpx.post(f"{base_url}/v1/chat/completions", json=body, timeout=120)
    assert response.status_code == 200, response.text
    return response.json()


def _plan(*steps: dict) -> str:
    return json.dumps({"steps": list(steps)})


def _step(goal: str, *, agent: str = "native_react", depends_on: Any = ()) -> dict:
    payload = {"goal": goal, "agent": agent, "kind": "general"}
    if depends_on is not None:
        payload["depends_on"] = list(depends_on)
    return payload


def _react(action: str, arguments: dict) -> str:
    return json.dumps(
        {
            "thought": "call the tool",
            "action": action,
            "action_input": json.dumps(arguments),
        }
    )


def _answer(text: str) -> str:
    return json.dumps({"thought": "done", "final_answer": text})


@pytest.fixture(autouse=True)
def _fixed_routing(monkeypatch):
    """Pin model capabilities so the scripted engine is routed deterministically."""
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(
                model_id=_MODEL,
                engine_key="ollama",
                local=True,
                context_length=8192,
                parameter_count_b=2.0,
                supports_tools=True,
                source="test",
            )
        ],
    )


@pytest.fixture(autouse=True)
def _clean_ledger():
    from openjarvis.core.execution import LEDGER
    from openjarvis.core.history import detach_history_store

    LEDGER.clear()
    detach_history_store()
    yield
    detach_history_store()
    LEDGER.clear()


# ---------------------------------------------------------------------------
# The long flow
# ---------------------------------------------------------------------------


def test_long_flow_persists_memory_reminder_and_smart_home_across_restarts(
    tmp_path, monkeypatch
):
    _register_agents()

    db_path = tmp_path / "scheduler.db"
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: str(db_path))
    memory_file = tmp_path / "MEMORY.md"

    with MockHomeAssistantServer() as ha:
        servers_file = tmp_path / "mcp-servers.json"
        servers_file.write_text(
            json.dumps(
                [
                    {
                        "name": "home-assistant",
                        "url": ha.url,
                        "token": ha.token,
                    }
                ]
            ),
            encoding="utf-8",
        )
        from openjarvis.mcp.loader import load_mcp_tools_from_config

        mcp_tools, mcp_clients = load_mcp_tools_from_config(
            MCPConfig(enabled=True, servers=str(servers_file)),
            config_dir=tmp_path,
        )
        try:
            assert {tool.spec.name for tool in mcp_tools} == {
                "ha_turn_on",
                "ha_get_state",
            }

            def tools_now():
                return [
                    MemoryManageTool(memory_path=memory_file),
                    ReminderCreateTool(),
                    *mcp_tools,
                ]

            # -- Turn 1: save a preference + set a reminder -----------------
            engine1 = ScriptedEngine(
                [
                    _plan(
                        _step("Remember that the user prefers green tea"),
                        _step(
                            "Remind the user to call Sara in 15 minutes",
                            depends_on=[1],
                        ),
                    ),
                    _react(
                        "memory_manage",
                        {"action": "add", "entry": "User prefers green tea"},
                    ),
                    _answer("I'll remember that you prefer green tea."),
                    _react(
                        "reminder_create",
                        {"text": "Call Sara", "when": "in 15 minutes"},
                    ),
                    _answer("Reminder set for 15 minutes from now."),
                    # Two completed steps are combined by one synthesis call.
                    "Done: saved your green-tea preference and set the reminder"
                    " to call Sara in 15 minutes.",
                ]
            )
            app1 = _build_app(engine1, tools_now(), tmp_path=tmp_path, db_name="t1")
            with _live_server(app1) as base_url:
                body1 = _post(
                    base_url,
                    "Remember I prefer green tea and remind me to call Sara"
                    " in 15 minutes.",
                )

            assert body1["choices"][0]["message"]["content"] == (
                "Done: saved your green-tea preference and set the reminder"
                " to call Sara in 15 minutes."
            )
            orch1 = body1["orchestration"]
            assert orch1["ok"] is True
            assert orch1["tool_evidence"] == "verified"
            assert orch1["progress"] == {
                "total": 2,
                "completed": 2,
                "blocked": 0,
                "failed": 0,
                "partial": False,
            }
            summary1 = orch1["receipts_summary"]
            assert summary1["total"] == 2
            assert summary1["execution"] == {"succeeded": 2}
            assert summary1["verification"] == {"verified": 2}
            actions1 = [r["requested_action"] for r in orch1["receipts"]]
            assert any(action.startswith("memory_manage") for action in actions1)
            assert any(action.startswith("reminder_create") for action in actions1)

            # Durable state, read by a fresh handle rather than the tool object.
            assert "User prefers green tea" in memory_file.read_text(encoding="utf-8")
            from openjarvis.scheduler.store import SchedulerStore

            store = SchedulerStore(str(db_path))
            try:
                tasks = store.list_tasks()
            finally:
                store.close()
            assert len(tasks) == 1
            task = tasks[0]
            metadata = task.get("metadata") or {}
            if isinstance(metadata, str):
                metadata = json.loads(metadata)
            assert metadata.get("kind") == "reminder"
            assert task.get("prompt") == "Call Sara"
            assert task.get("status") == "active"
            assert task.get("next_run")
            reminder_id = task.get("id")
            assert reminder_id

            # -- Turn 2 (fresh app = simulated restart): smart home ---------
            engine2 = ScriptedEngine(
                [
                    _plan(_step("Turn on the kitchen light")),
                    _react("ha_turn_on", {"entity_id": "light.kitchen"}),
                    _answer("Kitchen light turned on."),
                    # An unverified (MCP) step leaves result.ok False, so the
                    # coordinator asks the model for a synthesised answer.
                    "Done: the kitchen light is on.",
                ]
            )
            app2 = _build_app(engine2, tools_now(), tmp_path=tmp_path, db_name="t2")
            with _live_server(app2) as base_url:
                # A tool verb ("check") keeps this out of the direct-chat
                # fast path, which would answer without planning at all.
                body2 = _post(base_url, "Check the kitchen light and turn it on.")

            assert body2["choices"][0]["message"]["content"] == (
                "Done: the kitchen light is on."
            )
            # plan → react action → react final answer → synthesis
            assert engine2.calls == 4
            orch2 = body2["orchestration"]
            # MCP tools are untrusted and have no local verifier: the execution
            # is recorded as succeeded, the verification grade stays honest, and
            # the run is not reported as clean (ok False + a named reason).
            assert orch2["ok"] is False
            assert orch2["needs_attention"] == [
                "step 1 ran 1 tool call(s) with no independent verification"
            ]
            assert orch2["tool_evidence"] == "unverified"
            summary2 = orch2["receipts_summary"]
            assert summary2["total"] == 1
            assert summary2["execution"] == {"succeeded": 1}
            assert summary2["verification"] == {"not_verified": 1}
            receipt2 = orch2["receipts"][0]
            assert receipt2["requested_action"] == "ha_turn_on"
            assert receipt2["execution_status"] == "succeeded"
            # The real MCP server received the bearer-authenticated call.
            assert ("ha_turn_on", {"entity_id": "light.kitchen"}) in ha.tool_calls
            assert ha.authorization_headers
            assert all(h == f"Bearer {ha.token}" for h in ha.authorization_headers)

            # -- Turn 3 (another fresh app): memory is read back ------------
            engine3 = ScriptedEngine(
                [
                    _plan(_step("Read the user's saved preferences")),
                    _react("memory_manage", {"action": "read"}),
                    _answer("You prefer green tea."),
                ]
            )
            app3 = _build_app(engine3, tools_now(), tmp_path=tmp_path, db_name="t3")
            with _live_server(app3) as base_url:
                body3 = _post(base_url, "What do I prefer?")

            assert "You prefer green tea." in (
                body3["choices"][0]["message"]["content"]
            )
            orch3 = body3["orchestration"]
            assert orch3["ok"] is True
            assert orch3["tool_evidence"] == "verified"
            assert orch3["receipts_summary"]["verification"] == {"verified": 1}
            # The model's final answer call actually received the persisted
            # entry from the read-back tool result.
            final_prompt = "\n".join(engine3.seen_messages[-1])
            assert "User prefers green tea" in final_prompt

            # The reminder is still there after all the restarts.
            store = SchedulerStore(str(db_path))
            try:
                still_there = store.get_task(reminder_id)
            finally:
                store.close()
            assert still_there is not None
            assert still_there.get("prompt") == "Call Sara"
        finally:
            for client in mcp_clients:
                client.close()
