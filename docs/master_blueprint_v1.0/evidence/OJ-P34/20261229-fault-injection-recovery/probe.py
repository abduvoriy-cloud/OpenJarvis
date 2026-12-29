"""OJ-P34 isolated fault-injection probe. No live config/services/network."""
from __future__ import annotations

import asyncio
import importlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
TEMP_BASE = Path(r"C:\Users\i7\AppData\Local\Temp\opencode")
work = Path(tempfile.mkdtemp(prefix="oj-p34-probe-", dir=str(TEMP_BASE)))
os.environ["OPENJARVIS_HOME"] = str(work / "home")
(work / "home").mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

results = []


def record(name, fn):
    entry = {"scenario": name, "ok": False}
    try:
        detail = fn()
        entry["ok"] = True
        if detail is not None:
            entry["detail"] = detail
    except Exception as exc:
        entry["error"] = f"{type(exc).__name__}: {exc}"
        entry["traceback"] = traceback.format_exc()[-1500:]
    results.append(entry)


# ---- 1. workflow stale RUNNING condition is safely retried ----------------
def wf_condition_retry():
    from openjarvis.workflow import WorkflowEngine, WorkflowGraph, WorkflowNode
    from openjarvis.workflow.state import WorkflowRunStore
    from openjarvis.workflow.types import NodeType

    store = WorkflowRunStore(work / "wf_cond.db")
    graph = WorkflowGraph("cond-crash")
    graph.add_node(WorkflowNode(id="cond", node_type=NodeType.CONDITION))
    store.create_run(run_id="cond-run", graph=graph, initial_input="local", context={}, project="")
    store.transition_run("cond-run", "RUNNING", event="run_started")
    store.start_attempt("cond-run", "cond", input_text="local")
    result = WorkflowEngine(state_store=store).resume("cond-run", graph, SimpleNamespace())
    step = store.get_steps("cond-run")[0]
    return {
        "success": result.success,
        "step_status": step["status"],
        "attempts": step["attempts"],
        "recovery_count": store.get_run("cond-run")["recovery_count"],
    }


# ---- 2. workflow stale RUNNING agent blocks, then approval resumes --------
def wf_agent_block_approve():
    from openjarvis.workflow import WorkflowEngine, WorkflowGraph, WorkflowNode
    from openjarvis.workflow.state import WorkflowResumeBlockedError, WorkflowRunStore
    from openjarvis.workflow.types import NodeType

    store = WorkflowRunStore(work / "wf_agent.db")
    graph = WorkflowGraph("agent-crash")
    graph.add_node(WorkflowNode(id="act", node_type=NodeType.AGENT, agent="stub"))
    calls = []

    def ask(*a, **k):
        calls.append(1)
        return {"content": "done"}

    store.create_run(run_id="agent-run", graph=graph, initial_input="", context={}, project="")
    store.transition_run("agent-run", "RUNNING", event="run_started")
    store.start_attempt("agent-run", "act", input_text="")
    blocked = False
    try:
        WorkflowEngine(state_store=store).resume("agent-run", graph, SimpleNamespace(ask=ask))
    except WorkflowResumeBlockedError as exc:
        blocked = "act" in str(exc)
    after_block = {
        "run": store.get_run("agent-run")["status"],
        "step": store.get_steps("agent-run")[0]["status"],
        "calls": len(calls),
    }
    result = WorkflowEngine(state_store=store).resume(
        "agent-run", graph, SimpleNamespace(ask=ask),
        retry_steps={"act"}, approval_reason="effect manually checked",
    )
    return {
        "blocked": blocked,
        "after_block": after_block,
        "resumed_success": result.success,
        "calls_after": len(calls),
        "attempts": store.get_steps("agent-run")[0]["attempts"],
    }


# ---- 3. workflow VERIFYING row finalizes without replay -------------------
def wf_verifying_finalize():
    from openjarvis.workflow import WorkflowEngine, WorkflowGraph, WorkflowNode
    from openjarvis.workflow.state import WorkflowRunStore
    from openjarvis.workflow.types import NodeType

    class CrashAfterPersist(WorkflowRunStore):
        def transition_step(self, run_id, node_id, status, **kwargs):
            if status == "SUCCEEDED":
                raise RuntimeError("simulated crash before finalization")
            return super().transition_step(run_id, node_id, status, **kwargs)

    store = CrashAfterPersist(work / "wf_verifying.db")
    graph = WorkflowGraph("verifying-crash")
    graph.add_node(WorkflowNode(id="act", node_type=NodeType.AGENT, agent="stub"))
    store.create_run(run_id="ver-run", graph=graph, initial_input="", context={}, project="")
    store.transition_run("ver-run", "RUNNING", event="run_started")
    store.start_attempt("ver-run", "act", input_text="")
    crashed = False
    try:
        store.persist_step_result(
            "ver-run", "act", status="SUCCEEDED", success=True,
            output="public", raw_output="public", tainted=False,
            duration_seconds=0.1, verification_status="not_verified",
            metadata={}, tool_results=[], error="",
        )
    except RuntimeError:
        crashed = True
    mid = store.get_steps("ver-run")[0]["status"]
    calls = []

    class RecoveryStore(WorkflowRunStore):
        pass

    # Same db, normal class so recovery can finalize.
    store2 = RecoveryStore(work / "wf_verifying.db")
    def ask(*a, **k):
        calls.append(1)
        return {"content": "REPLAYED"}
    result = WorkflowEngine(state_store=store2).resume(
        "ver-run", graph, SimpleNamespace(ask=ask)
    )
    return {
        "crashed_mid_verify": crashed,
        "mid_status": mid,
        "replay_calls": len(calls),
        "success": result.success,
        "final_output": result.final_output,
        "final_step": store2.get_steps("ver-run")[0]["status"],
    }


# ---- 4. computer interrupted EXECUTING -> UNVERIFIED, duplicate refusal ---
def computer_interrupted():
    from openjarvis.computer.models import ComputerStateError, PlanStatus
    from tests.computer._helpers import make_engine
    from tests.tools.desktop_fixtures import FixtureDesktopBackend

    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(work / "computer1", backend=backend)
    plan = engine.plan("open notepad", plan_id="plan_crash")
    plan.status = PlanStatus.EXECUTING.value
    store.save_plan(plan)
    first_error = ""
    try:
        engine.run("plan_crash")
    except ComputerStateError as exc:
        first_error = str(exc)
    reloaded = store.get_plan("plan_crash")
    second_error = ""
    try:
        engine.run("plan_crash")
    except ComputerStateError as exc:
        second_error = str(exc)
    return {
        "first_error": first_error,
        "status_after": reloaded.status,
        "failure_reason": reloaded.failure_reason,
        "second_error": second_error,
        "actions": backend.actions,
    }


# ---- 5. computer backend action raises -> honest failed receipt ----------
def computer_backend_raises():
    from openjarvis.computer.models import PlanStatus
    from tests.computer._helpers import make_engine
    from tests.tools.desktop_fixtures import FixtureDesktopBackend

    class ExplodingBackend(FixtureDesktopBackend):
        def open_app(self, app_id, *, timeout):
            raise RuntimeError("backend exploded api_key=sk-abcdefghijklmnopqrstuvwx")

    engine, _, store = make_engine(work / "computer2", backend=ExplodingBackend())
    engine.plan("open notepad", plan_id="plan_boom")
    receipt = engine.run("plan_boom")
    payload = json.dumps(receipt.to_dict())
    return {
        "status": receipt.status,
        "action_status": receipt.actions[0].status,
        "failure_reason": receipt.failure_reason,
        "leaks_secret": "sk-abcdefghijklmnopqrstuvwx" in payload,
        "credential_redacted": "api_key=[REDACTED]" in payload,
    }


# ---- 6. HTTP non-streaming direct/agent failures + recovery --------------
def http_errors():
    from fastapi.testclient import TestClient
    from openjarvis.server.app import create_app
    from openjarvis.core.config import JarvisConfig
    from openjarvis.agents._stubs import AgentResult

    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False

    # Direct engine: first call raises, second succeeds.
    from unittest.mock import MagicMock
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    calls = {"n": 0}
    def gen(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("engine exploded SECRET_ENGINE_DETAIL")
        return {"content": "recovered", "usage": {}, "model": "test-model", "finish_reason": "stop"}
    engine.generate.side_effect = gen
    app = create_app(engine, "test-model", config=cfg)
    client = TestClient(app, raise_server_exceptions=False)
    body = {"model": "test-model", "messages": [{"role": "user", "content": "hi"}]}
    first = client.post("/v1/chat/completions", json=body)
    second = client.post("/v1/chat/completions", json=body)
    direct = {
        "first_status": first.status_code,
        "first_body": first.text[:300],
        "first_is_json": first.headers.get("content-type", "").startswith("application/json"),
        "leaks_secret": "SECRET_ENGINE_DETAIL" in first.text,
        "second_status": second.status_code,
        "second_content": second.json()["choices"][0]["message"]["content"] if second.status_code == 200 else None,
    }

    # Agent: raises then succeeds.
    engine2 = MagicMock()
    engine2.engine_id = "mock"
    engine2.health.return_value = True
    engine2.list_models.return_value = ["test-model"]
    agent = MagicMock()
    agent.agent_id = "mock"
    agent._model = "test-model"
    agent._explicit_model = False
    agent._tools = []
    agent.supports_token_streaming = False
    acalls = {"n": 0}
    def run(*a, **k):
        acalls["n"] += 1
        if acalls["n"] == 1:
            raise RuntimeError("agent exploded SECRET_AGENT_DETAIL")
        return AgentResult(content="agent recovered", turns=1)
    agent.run.side_effect = run
    app2 = create_app(engine2, "test-model", agent=agent, config=cfg)
    client2 = TestClient(app2, raise_server_exceptions=False)
    a1 = client2.post("/v1/chat/completions", json=body)
    a2 = client2.post("/v1/chat/completions", json=body)
    agent_r = {
        "first_status": a1.status_code,
        "first_body": a1.text[:300],
        "leaks_secret": "SECRET_AGENT_DETAIL" in a1.text,
        "second_status": a2.status_code,
        "second_content": a2.json()["choices"][0]["message"]["content"] if a2.status_code == 200 else None,
    }

    # Streaming direct failure emits generic error and server stays usable.
    engine3 = MagicMock()
    engine3.engine_id = "mock"
    engine3.health.return_value = True
    engine3.list_models.return_value = ["test-model"]
    scalls = {"n": 0}
    async def bad_stream(messages, *, model, **k):
        scalls["n"] += 1
        if scalls["n"] == 1:
            raise RuntimeError("stream SECRET_STREAM_DETAIL")
        for tok in ["ok", " now"]:
            yield tok
    engine3.stream = bad_stream
    app3 = create_app(engine3, "test-model", config=cfg)
    client3 = TestClient(app3, raise_server_exceptions=False)
    sbody = {"model": "test-model", "messages": [{"role": "user", "content": "hi"}], "stream": True}
    s1 = client3.post("/v1/chat/completions", json=sbody)
    s2 = client3.post("/v1/chat/completions", json=sbody)
    stream_r = {
        "first_status": s1.status_code,
        "has_generic": "The request failed. Check the server logs for details." in s1.text,
        "leaks_secret": "SECRET_STREAM_DETAIL" in s1.text,
        "second_status": s2.status_code,
        "second_has_ok": " now" in s2.text,
    }

    # Memory submit failure still returns reply.
    from unittest.mock import MagicMock as MM
    engine4 = MagicMock()
    engine4.engine_id = "mock"
    engine4.health.return_value = True
    engine4.list_models.return_value = ["test-model"]
    engine4.generate.return_value = {"content": "reply despite memory", "usage": {}, "model": "test-model", "finish_reason": "stop"}
    spy = MM()
    spy.submit.side_effect = RuntimeError("memory exploded")
    app4 = create_app(engine4, "test-model", memory_service=spy, config=cfg)
    client4 = TestClient(app4, raise_server_exceptions=False)
    m1 = client4.post("/v1/chat/completions", json=body)
    memory_r = {"status": m1.status_code, "content": m1.json()["choices"][0]["message"]["content"] if m1.status_code == 200 else None}

    return {"direct": direct, "agent": agent_r, "stream": stream_r, "memory": memory_r}


# ---- 7. CLI ask error paths -----------------------------------------------
def cli_errors():
    from click.testing import CliRunner
    from openjarvis.cli import cli
    from openjarvis.core.config import JarvisConfig
    from openjarvis.engine import EngineConnectionError, EngineContextLengthError

    ask_mod = importlib.import_module("openjarvis.cli.ask")
    out = {}
    for label, exc in [
        ("connection", EngineConnectionError("ollama refused")),
        ("context", EngineContextLengthError("too long")),
        ("generic", RuntimeError("engine exploded SECRET_CLI_DETAIL api_key=sk-abcdefghijklmnopqrstuvwx")),
    ]:
        cfg = JarvisConfig()
        cfg.telemetry.db_path = str(work / f"telemetry-{label}.db")
        cfg.traces.enabled = False
        cfg.agent.default_agent = ""
        fake_engine = mock.MagicMock()
        fake_engine.engine_id = "mock"
        fake_engine.health.return_value = True
        fake_engine.list_models.return_value = ["test-model"]
        fake_engine.generate.side_effect = exc
        runner = CliRunner()
        with mock.patch.object(ask_mod, "load_config", lambda: cfg), \
             mock.patch.object(ask_mod, "resolve_engine", lambda *a, **k: ("mock", fake_engine)), \
             mock.patch.object(ask_mod, "discover_engines", lambda c: [("mock", fake_engine)]), \
             mock.patch.object(ask_mod, "discover_models", lambda e: {"mock": ["test-model"]}):
            res = runner.invoke(cli, ["ask", "--agent", "", "Hello"])
        out[label] = {
            "exit_code": res.exit_code,
            "output": res.output[:300],
            "exception": type(res.exception).__name__ if res.exception else None,
            "leaks_secret": "sk-abcdefghijklmnopqrstuvwx" in res.output,
            "credential_redacted": "api_key=[REDACTED]" in res.output,
        }
    return out


# ---- 8. backup tamper/wrong-key refusal with data intact ------------------
def backup_tamper():
    from openjarvis.core.backup import backup_databases, restore_databases, verify_backup

    home = work / "backup-home"
    home.mkdir(parents=True, exist_ok=True)
    db = home / "memory.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t(v) VALUES (?)", [(f"row-{i}",) for i in range(4)])
    conn.commit(); conn.close()
    out = work / "backup-out"
    backup_databases(out, config_dir=home)
    manifest = out / "backup.manifest.json"
    good = verify_backup(manifest, key_path=home / "backup.key")
    # tamper ciphertext
    target = out / "memory.db.bak"
    data = bytearray(target.read_bytes())
    data[-5] ^= 0xFF
    target.write_bytes(bytes(data))
    before = db.read_bytes()
    tampered = verify_backup(manifest, key_path=home / "backup.key")
    restore_err = ""
    try:
        restore_databases(manifest, config_dir=home, overwrite=True)
    except Exception as exc:
        restore_err = f"{type(exc).__name__}: {exc}"
    intact = db.read_bytes() == before

    # fresh backup, wrong key
    out2 = work / "backup-out2"
    backup_databases(out2, config_dir=home)
    wrong_key = work / "wrong.key"
    wrong_key.write_bytes(b"x" * 32)
    wrong = verify_backup(out2 / "backup.manifest.json", key_path=wrong_key)
    return {
        "good_ok": good["ok"],
        "tampered_ok": tampered["ok"],
        "tampered_reason": tampered["files"][0]["reason"],
        "restore_refused": restore_err,
        "live_db_intact": intact,
        "wrong_key_ok": wrong["ok"],
        "wrong_key_reason": wrong["files"][0]["reason"],
    }


record("workflow_stale_condition_retry", wf_condition_retry)
record("workflow_stale_agent_block_then_approve", wf_agent_block_approve)
record("workflow_verifying_finalize_without_replay", wf_verifying_finalize)
record("computer_interrupted_executing_unverified", computer_interrupted)
record("computer_backend_exception_honest_receipt", computer_backend_raises)
record("http_direct_agent_stream_memory_failures", http_errors)
record("cli_ask_error_paths", cli_errors)
record("backup_tamper_wrong_key", backup_tamper)

out_path = Path(sys.argv[1])
out_path.write_text(json.dumps({"workdir": str(work), "results": results}, indent=2) + "\n", encoding="utf-8")
print(json.dumps(results, indent=2))
