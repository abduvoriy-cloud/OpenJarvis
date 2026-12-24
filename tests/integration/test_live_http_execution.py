"""Phase 4 A: the live HTTP path, end to end, over a real socket.

Every layer below the model is the shipped one: uvicorn serves the real FastAPI
app built by ``create_app``, the request is a real ``POST /v1/chat/completions``
on a loopback port, ``JarvisAgent`` plans and dispatches through the real
``OrchestrationCoordinator``, and the calculator / file reader are the shipped
tools run by the real ``ToolExecutor`` with receipts minted by the same trusted
verifier registry the CLI uses.

Only the *inference engine* is scripted.  A local 2B model cannot be relied on
to emit one specific ReAct action, and what these tests claim is the transport +
orchestration + execution path, not the model's arithmetic.  Scripting the
engine is the same substitution ``tests/orchestration`` makes; no part of the
coordinator, the executor, the verification layer or the response builder is
replaced.
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator, List, Sequence

import httpx
import pytest

from openjarvis.core.config import load_config
from openjarvis.core.registry import AgentRegistry, ToolRegistry
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities

_MODEL = "qwen3.5:2b"


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class ScriptedEngine:
    """Return prepared contents in order; record how many calls were made."""

    engine_id = "ollama"

    def __init__(self, contents: Sequence[str]) -> None:
        self.contents: List[str] = list(contents)
        self.calls = 0

    def list_models(self) -> List[str]:
        return [_MODEL]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.calls += 1
        content = self.contents.pop(0) if self.contents else "ok"
        return {
            "content": content,
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }


def _register_tools(*, reader_dirs: Sequence[str] = ()) -> list:
    """Make the shipped tools available on the (per-test cleared) registries.

    A first import of a tool module runs its ``@ToolRegistry.register``
    decorator; a later test finds the module cached and the registry cleared, so
    the two cases need different handling. Registering only when the key is
    absent covers both without ever double-registering.
    """
    from openjarvis.tools.calculator import CalculatorTool
    from openjarvis.tools.file_read import FileReadTool

    if not ToolRegistry.contains("calculator"):
        ToolRegistry.register("calculator")(CalculatorTool)
    tools: list = [CalculatorTool()]
    if reader_dirs:
        if not ToolRegistry.contains("file_read"):
            ToolRegistry.register("file_read")(FileReadTool)
        tools.append(FileReadTool(allowed_dirs=[str(d) for d in reader_dirs]))
    return tools


def _register_agents() -> None:
    from openjarvis.agents.native_react import NativeReActAgent

    if not AgentRegistry.contains("native_react"):
        AgentRegistry.register("native_react")(NativeReActAgent)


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


def _build_app(engine, tools, *, tmp_path, config=None):
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.server.app import create_app

    agent = JarvisAgent(engine, _MODEL, tools=tools)
    cfg = config if config is not None else load_config()
    cfg.history.db_path = str(tmp_path / "history.db")
    cfg.traces.db_path = str(tmp_path / "traces.db")
    app = create_app(
        engine,
        _MODEL,
        agent=agent,
        agent_name="jarvis",
        config=cfg,
    )
    return app, cfg


def _post(base_url: str, content: str, *, project: str = "") -> dict:
    body: dict[str, Any] = {
        "model": _MODEL,
        "messages": [{"role": "user", "content": content}],
    }
    if project:
        body["project"] = project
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
    """Model routing is an input to these tests, not their subject.

    The scripted engine advertises no probeable Ollama server, so capability
    discovery would (correctly) refuse to call it tool-capable and the router
    would fall back. Pinning the single candidate keeps the run deterministic
    without touching the coordinator, executor or verifier.
    """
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
# A1: the primary path
# ---------------------------------------------------------------------------


def test_live_http_calculator_run_reports_and_persists_its_receipt(tmp_path):
    """One real request, one real tool call, one verifiable receipt.

    The assertions the product depends on: the run has an identity, it reports
    progress, it carries the receipt that proves the number, the evidence grade
    is ``verified`` (not merely "a tool ran"), and the same receipt is still
    readable from the durable store after the server has shut down.
    """
    _register_agents()
    tools = _register_tools()
    engine = ScriptedEngine(
        [
            _plan(_step("Compute 4821*37")),
            _react("calculator", {"expression": "4821*37"}),
            _answer("4821*37 is 178377."),
        ]
    )
    from openjarvis.core.history import HistoryStore

    app, cfg = _build_app(engine, tools, tmp_path=tmp_path)
    with _live_server(app) as base_url:
        body = _post(base_url, "What is 4821*37?")

    assert "178377" in body["choices"][0]["message"]["content"]

    orch = body["orchestration"]
    assert orch["ok"] is True
    assert orch["tool_evidence"] == "verified"
    assert orch["task_id"]
    assert orch["progress"] == {
        "total": 1,
        "completed": 1,
        "blocked": 0,
        "failed": 0,
        "partial": False,
    }

    summary = orch["receipts_summary"]
    assert summary["total"] == 1
    assert summary["execution"] == {"succeeded": 1}
    assert summary["verification"] == {"verified": 1}

    receipt = orch["receipts"][0]
    assert receipt["parent_task_id"] == orch["task_id"]
    assert receipt["execution_status"] == "succeeded"
    assert receipt["verification_status"] == "verified"
    assert receipt["verification_receipt_id"]
    assert receipt["evidence"] == {"recomputed_value_matched": True}
    assert receipt["requested_action"] == "calculator 4821*37"

    # The HTTP payload and the durable store must be the same evidence: the
    # server is gone now, so this reads a file, not the process ledger.
    assert app.state.history_store._closed is True
    with HistoryStore(cfg.history.db_path) as store:
        persisted = store.for_task(orch["task_id"])
    assert [r.operation_id for r in persisted] == [receipt["operation_id"]]
    assert persisted[0].verification_status == "verified"
    assert dict(persisted[0].evidence) == {"recomputed_value_matched": True}


def test_the_history_store_is_closed_by_the_shutdown_hook(tmp_path):
    """Clean shutdown must release the SQLite handle, not leak it."""
    _register_agents()
    tools = _register_tools()
    engine = ScriptedEngine([_plan(_step("Compute 2+2")), _answer("4")])
    app, _cfg = _build_app(engine, tools, tmp_path=tmp_path)

    with _live_server(app) as base_url:
        _post(base_url, "What is 2+2?")
        assert app.state.history_store is not None
        assert app.state.history_store._closed is False

    assert app.state.history_store._closed is True


# ---------------------------------------------------------------------------
# A2: a tool that never ran
# ---------------------------------------------------------------------------


def test_live_http_reports_a_tool_failure_instead_of_hiding_it(tmp_path):
    """A step that calls no real tool is a failure, not an absent verification.

    Both attempts name an unregistered tool, so the coordinator recovers by
    dropping the tool and letting the agent answer in prose. That is not a
    repair: the requested action never happened. The failure must be classified,
    counted and visible, and the refused attempts are recorded as failed
    receipts - never as executed or verified work.
    """
    _register_agents()
    tools = _register_tools()
    engine = ScriptedEngine(
        [
            _plan(_step("Compute 4821*37")),
            _react("not_a_tool", {}),
            _react("not_a_tool", {}),
        ]
    )
    app, _cfg = _build_app(engine, tools, tmp_path=tmp_path)
    with _live_server(app) as base_url:
        body = _post(base_url, "Compute 4821*37 with a tool.")

    orch = body["orchestration"]
    step = orch["steps"][0]
    assert orch["ok"] is False
    assert orch["tool_evidence"] == "unverified"

    # Prose is not the requested tool call, so the step is not "completed".
    assert orch["progress"]["failed"] == 1
    assert orch["progress"]["completed"] == 0
    assert orch["progress"]["partial"] is True
    assert orch["abandoned_steps"] == 1
    assert step["abandoned_tool"] is True
    assert step["recovered"] is True

    # A recovered failure is still a failure the client must see: the category
    # survives the retry that "fixed" it, and is marked as recovered so it is
    # not confused with an unresolved one.
    assert orch["failures"]["by_category"] == {"tool_unavailable": 1}
    assert orch["failures"]["recovered"] == 1
    assert step["recovery"]["initial_failure"]["category"] == "tool_unavailable"
    assert step["recovery"]["initial_failure"]["retryable"] is False
    assert step["correlation_id"].startswith(orch["task_id"] + "/step1")

    assert any("Unknown tool" in note for note in orch["needs_attention"])
    recovered_error = [item for item in orch["errors"] if item.get("recovered")]
    assert recovered_error and "not_a_tool" in recovered_error[0]["message"]
    # Nothing executed, so nothing may be claimed as success or verification.
    # The two refused attempts are still auditable as failed receipts.
    summary = orch["receipts_summary"]
    assert summary["execution"] == {"failed": 2}
    assert "succeeded" not in summary["execution"]
    assert summary["verification"] == {"not_verified": 2}
    assert len(orch["receipts"]) == 2
    assert all(r["execution_status"] == "failed" for r in orch["receipts"])
    assert any("dropped its tool" in line for line in orch["limitations"])


# ---------------------------------------------------------------------------
# A3: a real verification failure, recovered
# ---------------------------------------------------------------------------


def test_live_http_verification_failure_is_retried_and_the_failure_kept(tmp_path):
    """A trusted verifier disagrees, the step retries, the first attempt is kept.

    The tool is the shipped ``file_read``: asked for a relative name it reads
    inside its allowed directory, while the verifier resolves the *requested*
    name against the process working directory. The two are different files, so
    the read-back check refuses to certify the result. That is a genuine
    ``verification_mismatch`` produced by the real verifier, not a simulated one.
    """
    _register_agents()
    (tmp_path / "note.txt").write_text("hello from the sandbox\n", encoding="utf-8")
    tools = _register_tools(reader_dirs=[tmp_path])
    engine = ScriptedEngine(
        [
            _plan(_step("Read note.txt and quote it")),
            _react("file_read", {"path": "note.txt"}),
            _answer("The file says hello from the sandbox."),
            "The note contains a greeting from the sandbox.",
        ]
    )
    app, _cfg = _build_app(engine, tools, tmp_path=tmp_path)
    with _live_server(app) as base_url:
        body = _post(base_url, "Read note.txt and quote it.")

    orch = body["orchestration"]
    step = orch["steps"][0]
    assert step["recovered"] is True
    assert step["recovery"]["attempts"] == 2
    assert step["recovery"]["initial_failure"]["category"] == "verification_mismatch"
    assert step["recovery"]["initial_failure"]["message"]

    # The mismatch is still in the receipt list: a successful retry rewrites the
    # answer, never the history of what happened.
    summary = orch["receipts_summary"]
    assert summary["verification"]["verification_failed"] == 1
    assert summary["execution"]["succeeded"] == 1
    assert summary["failures"]["verification_mismatch"] == 1

    # Recovering by dropping the tool is reported honestly, not as success.
    assert step["abandoned_tool"] is True
    assert any("without using a tool" in note for note in orch["needs_attention"])
    assert any("dropped its tool" in line for line in orch["limitations"])


# ---------------------------------------------------------------------------
# A4: blocked work
# ---------------------------------------------------------------------------


def test_live_http_blocked_step_is_reported_with_a_blocked_receipt(tmp_path):
    """A step behind a failed dependency never ran; it must not read as done.

    Step 1's tool fails twice and the step falls back to prose, so it has no
    result for step 2 to build on. Step 2 must therefore be blocked - not run
    on the prose - and the blocked step needs a receipt, because no tool call
    exists to leave one.
    """
    _register_agents()
    tools = _register_tools()
    engine = ScriptedEngine(
        [
            _plan(
                _step("Compute 4821*37", depends_on=[]),
                _step("Double the previous answer", depends_on=[1]),
            ),
            _react("not_a_tool", {}),
            _react("not_a_tool", {}),
        ]
    )
    app, _cfg = _build_app(engine, tools, tmp_path=tmp_path)
    with _live_server(app) as base_url:
        body = _post(base_url, "Compute 4821*37 then double it.")

    orch = body["orchestration"]
    assert orch["progress"]["blocked"] == 1
    assert orch["progress"]["failed"] == 1
    assert orch["progress"]["partial"] is True
    blocked = [s for s in orch["steps"] if s["blocked"]]
    assert len(blocked) == 1
    assert blocked[0]["step"] == 2
    assert "dropped its tool" in blocked[0]["error"]
    assert any("step 2 blocked" in note for note in orch["needs_attention"])

    # A blocked step has no tool call, so its receipt is the only record that
    # the work was skipped rather than finished. Step 1's two refused attempts
    # remain in the receipt list as failed work alongside it.
    assert orch["receipts_summary"]["execution"] == {"failed": 2, "blocked": 1}
    blocked_receipt = next(
        receipt
        for receipt in orch["receipts"]
        if receipt["execution_status"] == "blocked"
    )
    assert blocked_receipt["requested_action"] == "step 2"
    assert any("not attempted" in line for line in orch["limitations"])


# ---------------------------------------------------------------------------
# A5: project scope and a synthesis that disagrees with the receipts
# ---------------------------------------------------------------------------


def test_live_http_project_scope_reaches_the_response_and_the_receipts(tmp_path):
    _register_agents()
    tools = _register_tools()
    engine = ScriptedEngine(
        [
            _plan(_step("Compute 21*2")),
            _react("calculator", {"expression": "21*2"}),
            _answer("21*2 is 42."),
        ]
    )
    app, cfg = _build_app(engine, tools, tmp_path=tmp_path)
    with _live_server(app) as base_url:
        body = _post(base_url, "What is 21*2?", project="alpha")

    orch = body["orchestration"]
    assert orch["project"] == "alpha"
    assert orch["receipts"][0]["project"] == "alpha"
    assert orch["receipts_summary"]["total"] == 1

    from openjarvis.core.history import HistoryStore

    with HistoryStore(cfg.history.db_path) as store:
        assert [r.project for r in store.for_project("alpha")] == ["alpha"]
        assert store.for_project("beta") == []


def test_live_http_synthesis_that_disagrees_is_replaced_by_verified_values(tmp_path):
    """The model's prose must not be able to overrule a verified tool value."""
    _register_agents()
    tools = _register_tools()
    engine = ScriptedEngine(
        [
            _plan(_step("Compute 4821*37")),
            _react("calculator", {"expression": "4821*37"}),
            _answer("4821*37 is 178378."),
        ]
    )
    app, _cfg = _build_app(engine, tools, tmp_path=tmp_path)
    with _live_server(app) as base_url:
        body = _post(base_url, "What is 4821*37?")

    orch = body["orchestration"]
    # The block is only emitted when the check ran, so its presence *is* the
    # "checked" signal; it then has to name the conflict and the replacement.
    assert "synthesis" in orch
    assert orch["synthesis"]["consistent"] is False
    assert orch["synthesis"]["withheld"] is True
    assert orch["synthesis"]["conflicts"] == ["178378"]
    assert orch["synthesis"]["verified_values"] == ["178377"]
    content = body["choices"][0]["message"]["content"]
    assert "Final verified result: 178377" in content
    # The rejected number may appear, but only inside the notice that rejects
    # it. It must never be delivered as the answer.
    wrong_lines = [line for line in content.splitlines() if "178378" in line]
    assert wrong_lines, "the notice must name the value it rejected"
    assert all("withheld" in line for line in wrong_lines)
    assert any("conflicting numbers" in line for line in orch["limitations"])


# ---------------------------------------------------------------------------
# A6: memory unavailable
# ---------------------------------------------------------------------------


def test_live_http_turn_succeeds_when_no_memory_backend_is_available(tmp_path):
    """Retrieval is best effort: a missing store costs context, not the request."""
    _register_agents()
    tools = _register_tools()
    engine = ScriptedEngine(
        [
            _plan(_step("Compute 6*7")),
            _react("calculator", {"expression": "6*7"}),
            _answer("6*7 is 42."),
        ]
    )
    cfg = load_config()
    cfg.agent.context_from_memory = True
    app, _cfg = _build_app(engine, tools, tmp_path=tmp_path, config=cfg)
    # No memory backend is attached to the app at all.
    assert app.state.memory_backend is None
    with _live_server(app) as base_url:
        body = _post(base_url, "What is 6*7?")

    assert "42" in body["choices"][0]["message"]["content"]
    orch = body["orchestration"]
    assert orch["ok"] is True
    assert orch["tool_evidence"] == "verified"
    # Retrieval was attempted and measured; it found nothing to use, which is
    # not the same as "context was used". Reporting ``used: false`` is honest.
    assert orch["steps"][0]["memory"]["used"] is False
