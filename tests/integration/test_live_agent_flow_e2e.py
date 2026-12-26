"""Opt-in live E2E: real Ollama model driving real built-in tools via the SDK.

Gated behind ``OPENJARVIS_RUN_LIVE_AGENT_E2E=1`` and marked ``live`` so the
default test lane never talks to a model. What is live here:

* the real ``OllamaEngine`` against the local Ollama server and a real model
  (``OPENJARVIS_LIVE_MODEL``, default ``qwen3.5:4b``);
* the real ``Jarvis.ask_full`` → ``NativeReActAgent`` → ``ToolExecutor`` path;
* ``calculator`` (arithmetic must be confirmed by the tool result) and
  ``reminder_create`` writing a real SQLite ``SchedulerStore`` on disk
  (redirected into ``tmp_path``).

The SDK's ``_run_agent`` builds tools only from the names passed in ``tools=``
(via ``cli.ask._build_tools``); it does not attach MCP servers, so the tool set
the model sees here is exactly the built-in tool named by each test.  The
smart-home MCP path is covered separately by
``tests/integration/test_agent_flow_e2e.py`` with a scripted engine.
"""

from __future__ import annotations

import json
import os
from unittest import mock

import httpx
import pytest

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("OPENJARVIS_RUN_LIVE_AGENT_E2E") != "1",
        reason="set OPENJARVIS_RUN_LIVE_AGENT_E2E=1 to run live Ollama agent E2E",
    ),
]

_MODEL = os.environ.get("OPENJARVIS_LIVE_MODEL", "qwen3.5:4b")


def _require_ollama() -> None:
    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    try:
        response = httpx.get(f"{host}/api/tags", timeout=3.0)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - skip reason only
        pytest.skip(f"Ollama not reachable at {host}: {exc}")
    names = {m.get("name") for m in response.json().get("models", [])}
    if _MODEL not in names:
        pytest.skip(
            f"model {_MODEL!r} not installed in Ollama (available: {sorted(names)})"
        )


def _register_builtins() -> None:
    """Re-register what this test needs (the suite clears registries per test)."""
    from openjarvis.agents.native_react import NativeReActAgent
    from openjarvis.core.registry import AgentRegistry, ToolRegistry
    from openjarvis.tools.calculator import CalculatorTool
    from openjarvis.tools.reminder_tools import ReminderCreateTool

    if not AgentRegistry.contains("native_react"):
        AgentRegistry.register("native_react")(NativeReActAgent)
    if not ToolRegistry.contains("calculator"):
        ToolRegistry.register("calculator")(CalculatorTool)
    if not ToolRegistry.contains("reminder_create"):
        ToolRegistry.register("reminder_create")(ReminderCreateTool)


def _live_jarvis(tmp_path):
    """Build a ``Jarvis`` bound to the real local Ollama engine.

    ``resolve_engine`` is pinned to a real ``OllamaEngine`` instance because the
    per-test registry reset empties ``EngineRegistry``; nothing about inference
    is faked.
    """
    from openjarvis.core.config import JarvisConfig
    from openjarvis.engine.ollama import OllamaEngine
    from openjarvis.sdk import Jarvis

    cfg = JarvisConfig()
    cfg.tools.mcp.enabled = False
    cfg.agent.context_from_memory = False
    cfg.telemetry.enabled = False
    cfg.history.db_path = str(tmp_path / "history.db")
    cfg.traces.db_path = str(tmp_path / "traces.db")

    engine = OllamaEngine()
    patcher = mock.patch(
        "openjarvis.sdk.resolve_engine", return_value=("ollama", engine)
    )
    patcher.start()
    jarvis = Jarvis(config=cfg, engine_key="ollama", model=_MODEL)
    return jarvis, patcher, engine


def test_live_model_uses_calculator_tool(tmp_path) -> None:
    _require_ollama()
    _register_builtins()
    jarvis, patcher, engine = _live_jarvis(tmp_path)
    try:
        result = jarvis.ask_full(
            "Use the calculator tool to compute 17 * 23."
            " Answer with the exact number.",
            agent="native_react",
            tools=["calculator"],
        )
    finally:
        jarvis.close()
        patcher.stop()
        try:
            engine.close()
        except Exception:  # noqa: BLE001 - best effort cleanup
            pass

    assert "391" in result["content"]
    calls = [
        tr for tr in result["tool_results"] if tr["tool_name"] == "calculator"
    ]
    assert calls, result
    assert calls[0]["success"] is True
    assert "391" in calls[0]["content"]


def test_live_model_creates_real_reminder(tmp_path, monkeypatch) -> None:
    _require_ollama()
    _register_builtins()
    db_path = tmp_path / "scheduler.db"
    from openjarvis.tools import reminder_tools

    monkeypatch.setattr(
        reminder_tools, "_scheduler_db_path", lambda: str(db_path)
    )

    jarvis, patcher, engine = _live_jarvis(tmp_path)
    try:
        result = jarvis.ask_full(
            "Use the reminder_create tool to remind me to call Sara in 15 minutes.",
            agent="native_react",
            tools=["reminder_create"],
        )
    finally:
        jarvis.close()
        patcher.stop()
        try:
            engine.close()
        except Exception:  # noqa: BLE001 - best effort cleanup
            pass

    created = [
        tr
        for tr in result["tool_results"]
        if tr["tool_name"] == "reminder_create" and tr["success"]
    ]
    assert created, (result["content"], result["tool_results"])

    from openjarvis.scheduler.store import SchedulerStore

    store = SchedulerStore(str(db_path))
    try:
        tasks = store.list_tasks()
    finally:
        store.close()
    assert len(tasks) == 1
    task = tasks[0]
    assert "sara" in task["prompt"].lower()
    assert task["status"] == "active"
    assert task.get("next_run")
    metadata = task.get("metadata") or {}
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    assert metadata.get("kind") == "reminder"
