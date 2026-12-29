"""Cross-component fault-injection and error-recovery tests (OJ-P34 / scenario 16).

Every test is isolated: temporary OPENJARVIS_HOME paths, in-memory TestClient,
deterministic workflow/computer stores and fake engines/agents. No live
services, user data, or network calls.
"""

from __future__ import annotations

import importlib
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.workflow import (
    WorkflowEdge,
    WorkflowEngine,
    WorkflowGraph,
    WorkflowNode,
)
from openjarvis.workflow.state import WorkflowRunStore
from openjarvis.workflow.types import NodeType

# ---------------------------------------------------------------------------
# Workflow crash / resume
# ---------------------------------------------------------------------------


def test_stale_running_condition_is_safely_retried_and_succeeds(tmp_path: Path):
    store = WorkflowRunStore(tmp_path / "workflow.db")
    graph = WorkflowGraph("condition-crash")
    graph.add_node(WorkflowNode(id="cond", node_type=NodeType.CONDITION))
    store.create_run(
        run_id="cond-run", graph=graph, initial_input="local", context={}, project=""
    )
    store.transition_run("cond-run", "RUNNING", event="run_started")
    store.start_attempt("cond-run", "cond", input_text="local")

    result = WorkflowEngine(state_store=store).resume(
        "cond-run", graph, SimpleNamespace()
    )

    step = store.get_steps("cond-run")[0]
    assert result.success is True
    assert step["status"] == "SUCCEEDED"
    assert step["attempts"] == 2
    assert store.get_run("cond-run")["recovery_count"] == 1


def test_uncertain_agent_step_blocks_until_approved_then_resumes_once(tmp_path: Path):
    from openjarvis.workflow.state import (
        RUN_NEEDS_REVIEW,
        STEP_NEEDS_REVIEW,
        WorkflowResumeBlockedError,
    )

    store = WorkflowRunStore(tmp_path / "workflow.db")
    graph = WorkflowGraph("agent-crash")
    graph.add_node(WorkflowNode(id="act", node_type=NodeType.AGENT, agent="stub"))
    calls: list[int] = []

    def ask(*args, **kwargs):
        calls.append(1)
        return {"content": "done"}

    store.create_run(
        run_id="agent-run", graph=graph, initial_input="", context={}, project=""
    )
    store.transition_run("agent-run", "RUNNING", event="run_started")
    store.start_attempt("agent-run", "act", input_text="")

    with pytest.raises(WorkflowResumeBlockedError, match="act"):
        WorkflowEngine(state_store=store).resume(
            "agent-run", graph, SimpleNamespace(ask=ask)
        )
    assert calls == []
    assert store.get_run("agent-run")["status"] == RUN_NEEDS_REVIEW
    assert store.get_steps("agent-run")[0]["status"] == STEP_NEEDS_REVIEW

    # Blank approval is refused and does not execute the action.
    with pytest.raises(Exception, match="approval"):
        WorkflowEngine(state_store=store).resume(
            "agent-run",
            graph,
            SimpleNamespace(ask=ask),
            retry_steps={"act"},
            approval_reason="   ",
        )
    assert calls == []

    result = WorkflowEngine(state_store=store).resume(
        "agent-run",
        graph,
        SimpleNamespace(ask=ask),
        retry_steps={"act"},
        approval_reason="effect manually checked",
    )
    assert result.success is True
    assert calls == [1]
    assert store.get_steps("agent-run")[0]["attempts"] == 2


def test_verifying_step_is_finalized_from_recorded_result_without_replay(
    tmp_path: Path,
):
    db = tmp_path / "workflow.db"

    class CrashAfterPersist(WorkflowRunStore):
        def transition_step(self, run_id, node_id, status, **kwargs):
            if status == "SUCCEEDED":
                raise RuntimeError("simulated crash before finalization")
            return super().transition_step(run_id, node_id, status, **kwargs)

    store = CrashAfterPersist(db)
    graph = WorkflowGraph("verifying-crash")
    graph.add_node(WorkflowNode(id="act", node_type=NodeType.AGENT, agent="stub"))
    store.create_run(
        run_id="ver-run", graph=graph, initial_input="", context={}, project=""
    )
    store.transition_run("ver-run", "RUNNING", event="run_started")
    store.start_attempt("ver-run", "act", input_text="")
    with pytest.raises(RuntimeError, match="simulated crash"):
        store.persist_step_result(
            "ver-run",
            "act",
            status="SUCCEEDED",
            success=True,
            output="public",
            raw_output="public",
            tainted=False,
            duration_seconds=0.1,
            verification_status="not_verified",
            metadata={},
            tool_results=[],
            error="",
        )
    assert store.get_steps("ver-run")[0]["status"] == "VERIFYING"

    calls: list[int] = []

    def ask(*args, **kwargs):
        calls.append(1)
        return {"content": "REPLAYED"}

    recovered = WorkflowEngine(state_store=WorkflowRunStore(db)).resume(
        "ver-run", graph, SimpleNamespace(ask=ask)
    )
    assert calls == []
    assert recovered.success is True
    assert recovered.final_output == "public"
    assert store.get_run("ver-run")["status"] == "SUCCEEDED"
    assert store.get_steps("ver-run")[0]["status"] == "SUCCEEDED"


def test_cancelled_workflow_resume_is_refused_without_reexecution(tmp_path: Path):
    from openjarvis.workflow.state import WorkflowStateError

    store = WorkflowRunStore(tmp_path / "workflow.db")
    graph = WorkflowGraph("cancel")
    graph.add_node(WorkflowNode(id="first", node_type=NodeType.AGENT, agent="first"))
    graph.add_node(WorkflowNode(id="second", node_type=NodeType.AGENT, agent="second"))
    graph.add_edge(WorkflowEdge(source="first", target="second"))
    calls: list[str] = []

    def ask(text, agent=None, tools=None):
        calls.append(agent)
        store.cancel_run("cancel-run", reason="operator stop")
        return {"content": "first"}

    result = WorkflowEngine(state_store=store).run(
        graph, SimpleNamespace(ask=ask), task_id="cancel-run"
    )
    assert result.success is False
    assert calls == ["first"]
    with pytest.raises(WorkflowStateError, match="cancelled"):
        WorkflowEngine(state_store=store).resume(
            "cancel-run", graph, SimpleNamespace(ask=ask)
        )
    assert calls == ["first"]


# ---------------------------------------------------------------------------
# Computer execution engine fault injection
# ---------------------------------------------------------------------------


def test_interrupted_executing_plan_becomes_unverified_and_duplicate_refused(
    tmp_path: Path,
):
    from tests.computer._helpers import make_engine
    from tests.tools.desktop_fixtures import FixtureDesktopBackend

    from openjarvis.computer.models import ComputerStateError, PlanStatus

    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    plan = engine.plan("open notepad", plan_id="plan_crash")
    plan.status = PlanStatus.EXECUTING.value
    store.save_plan(plan)

    with pytest.raises(ComputerStateError, match="not auto-resumed"):
        engine.run("plan_crash")
    reloaded = store.get_plan("plan_crash")
    assert reloaded.status == PlanStatus.UNVERIFIED.value
    assert "interrupted" in reloaded.failure_reason
    assert backend.actions == []
    with pytest.raises(ComputerStateError, match="duplicate"):
        engine.run("plan_crash")


def test_computer_backend_exception_fails_honestly_and_redacts_credentials(
    tmp_path: Path,
):
    from tests.computer._helpers import make_engine
    from tests.tools.desktop_fixtures import FixtureDesktopBackend

    from openjarvis.computer.models import ActionStatus, PlanStatus

    raw_token = "sk-abcdefghijklmnopqrstuvwx"

    class ExplodingBackend(FixtureDesktopBackend):
        def open_app(self, app_id, *, timeout):
            raise RuntimeError(f"backend exploded api_key={raw_token}")

    engine, _, _ = make_engine(tmp_path, backend=ExplodingBackend())
    engine.plan("open notepad", plan_id="plan_boom")
    receipt = engine.run("plan_boom")

    payload = json.dumps(receipt.to_dict())
    assert receipt.status == PlanStatus.FAILED.value
    assert receipt.actions[0].status == ActionStatus.FAILED.value
    assert "RuntimeError" in receipt.failure_reason
    assert raw_token not in payload
    assert "api_key=[REDACTED]" in payload


# ---------------------------------------------------------------------------
# HTTP chat failures
# ---------------------------------------------------------------------------


def _test_config() -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False
    return cfg


def _mock_engine(content: str = "ok", models: list[str] | None = None) -> MagicMock:
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = models or ["test-model"]
    engine.generate.return_value = {
        "content": content,
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        "model": "test-model",
        "finish_reason": "stop",
    }
    return engine


def _chat_body(content: str = "hello", *, stream: bool = False) -> dict:
    return {
        "model": "test-model",
        "messages": [{"role": "user", "content": content}],
        "stream": stream,
    }


def test_http_non_streaming_engine_failure_is_sanitized_json_and_recovers():
    from fastapi.testclient import TestClient

    from openjarvis.server.app import create_app

    engine = _mock_engine()
    marker = "SECRET_ENGINE_DETAIL /private/path"
    calls = {"n": 0}

    def generate(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError(marker)
        return {
            "content": "recovered",
            "usage": {},
            "model": "test-model",
            "finish_reason": "stop",
        }

    engine.generate.side_effect = generate
    client = TestClient(
        create_app(engine, "test-model", config=_test_config()),
        raise_server_exceptions=False,
    )

    first = client.post("/v1/chat/completions", json=_chat_body())
    assert first.status_code == 500
    assert first.headers["content-type"].startswith("application/json")
    assert first.json() == {"detail": "Internal server error."}
    assert marker not in first.text

    second = client.post("/v1/chat/completions", json=_chat_body())
    assert second.status_code == 200
    assert second.json()["choices"][0]["message"]["content"] == "recovered"


def test_http_non_streaming_agent_failure_is_sanitized_json_and_recovers():
    from fastapi.testclient import TestClient

    from openjarvis.agents._stubs import AgentResult
    from openjarvis.server.app import create_app

    engine = _mock_engine()
    agent = MagicMock()
    agent.agent_id = "mock"
    agent._model = "test-model"
    agent._explicit_model = False
    agent._tools = []
    agent.supports_token_streaming = False
    marker = "SECRET_AGENT_DETAIL /private/path"
    calls = {"n": 0}

    def run(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError(marker)
        return AgentResult(content="agent recovered", turns=1)

    agent.run.side_effect = run
    client = TestClient(
        create_app(engine, "test-model", agent=agent, config=_test_config()),
        raise_server_exceptions=False,
    )

    first = client.post("/v1/chat/completions", json=_chat_body())
    assert first.status_code == 500
    assert first.json() == {"detail": "Internal server error."}
    assert marker not in first.text

    second = client.post("/v1/chat/completions", json=_chat_body())
    assert second.status_code == 200
    assert second.json()["choices"][0]["message"]["content"] == "agent recovered"


def test_http_stream_failure_emits_generic_error_and_server_recovers():
    from fastapi.testclient import TestClient

    from openjarvis.server.app import create_app

    engine = _mock_engine()
    marker = "SECRET_STREAM_DETAIL"
    calls = {"n": 0}

    async def stream(messages, *, model, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError(marker)
        for token in ["ok", " now"]:
            yield token

    engine.stream = stream
    client = TestClient(
        create_app(engine, "test-model", config=_test_config()),
        raise_server_exceptions=False,
    )

    first = client.post("/v1/chat/completions", json=_chat_body(stream=True))
    assert first.status_code == 200
    assert "The request failed. Check the server logs for details." in first.text
    assert "event: error" in first.text
    assert marker not in first.text

    second = client.post("/v1/chat/completions", json=_chat_body(stream=True))
    assert second.status_code == 200
    assert " now" in second.text


def test_http_memory_failure_does_not_fail_the_reply():
    from fastapi.testclient import TestClient

    from openjarvis.server.app import create_app

    engine = _mock_engine(content="reply despite memory")
    memory = MagicMock()
    memory.submit.side_effect = RuntimeError("memory store exploded")
    client = TestClient(
        create_app(
            engine, "test-model", memory_service=memory, config=_test_config()
        ),
        raise_server_exceptions=False,
    )

    response = client.post("/v1/chat/completions", json=_chat_body())
    assert response.status_code == 200
    assert (
        response.json()["choices"][0]["message"]["content"]
        == "reply despite memory"
    )
    memory.submit.assert_called_once()


# ---------------------------------------------------------------------------
# CLI ask error paths
# ---------------------------------------------------------------------------


def _setup_cli_direct(monkeypatch, tmp_path: Path, side_effect) -> MagicMock:
    from openjarvis.intelligence.model_health import reset_default_registry

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    reset_default_registry(remove_snapshots=True)
    ask_mod = importlib.import_module("openjarvis.cli.ask")
    cfg = JarvisConfig()
    cfg.telemetry.db_path = str(tmp_path / "telemetry.db")
    cfg.traces.enabled = False
    cfg.agent.default_agent = ""
    monkeypatch.setattr(ask_mod, "load_config", lambda: cfg)

    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    engine.generate.side_effect = side_effect
    monkeypatch.setattr(
        ask_mod, "resolve_engine", lambda *args, **kwargs: ("mock", engine)
    )
    monkeypatch.setattr(ask_mod, "discover_engines", lambda config: [("mock", engine)])
    monkeypatch.setattr(
        ask_mod, "discover_models", lambda eng: {"mock": ["test-model"]}
    )
    return engine


def test_cli_direct_generic_engine_error_exits_cleanly_without_leaking(
    monkeypatch, tmp_path: Path
):
    from click.testing import CliRunner

    from openjarvis.cli import cli
    from openjarvis.intelligence.model_health import reset_default_registry

    raw_token = "sk-abcdefghijklmnopqrstuvwx"
    _setup_cli_direct(
        monkeypatch,
        tmp_path,
        RuntimeError(f"backend exploded api_key={raw_token}"),
    )

    result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "Engine error:" in result.output
    assert raw_token not in result.output
    assert "api_key=[REDACTED]" in result.output
    reset_default_registry(remove_snapshots=True)


def test_cli_agent_generic_error_exits_cleanly_without_leaking(
    monkeypatch, tmp_path: Path
):
    from click.testing import CliRunner

    from openjarvis.cli import cli

    raw_token = "sk-abcdefghijklmnopqrstuvwx"
    _setup_cli_direct(monkeypatch, tmp_path, RuntimeError("unused"))
    ask_mod = importlib.import_module("openjarvis.cli.ask")

    def boom(*args, **kwargs):
        raise RuntimeError(f"agent exploded api_key={raw_token}")

    monkeypatch.setattr(ask_mod, "_run_agent", boom)
    result = CliRunner().invoke(cli, ["ask", "--agent", "simple", "Hello"])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "Agent error:" in result.output
    assert raw_token not in result.output
    assert "api_key=[REDACTED]" in result.output


# ---------------------------------------------------------------------------
# Backup tamper / wrong-key refusal
# ---------------------------------------------------------------------------


def _make_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
        conn.executemany("INSERT INTO t(v) VALUES (?)", [("row-1",), ("row-2",)])
        conn.commit()
    finally:
        conn.close()


def test_backup_tamper_and_wrong_key_refused_with_data_intact(tmp_path: Path):
    from cryptography.fernet import Fernet

    from openjarvis.core.backup import (
        backup_databases,
        restore_databases,
        verify_backup,
    )

    home = tmp_path / "home"
    _make_db(home / "memory.db")
    out = tmp_path / "backup"
    backup_databases(out, config_dir=home)
    manifest = out / "backup.manifest.json"
    live_before = (home / "memory.db").read_bytes()

    assert verify_backup(manifest, key_path=home / "backup.key")["ok"] is True

    target = out / "memory.db.bak"
    data = bytearray(target.read_bytes())
    data[-5] ^= 0xFF
    target.write_bytes(bytes(data))
    tampered = verify_backup(manifest, key_path=home / "backup.key")
    assert tampered["ok"] is False
    assert tampered["files"][0]["reason"] == "sha256 mismatch"
    with pytest.raises(RuntimeError, match="SHA-256"):
        restore_databases(manifest, config_dir=home, overwrite=True)
    assert (home / "memory.db").read_bytes() == live_before

    out2 = tmp_path / "backup2"
    backup_databases(out2, config_dir=home)
    wrong_key = tmp_path / "wrong.key"
    wrong_key.write_bytes(Fernet.generate_key())
    wrong = verify_backup(out2 / "backup.manifest.json", key_path=wrong_key)
    assert wrong["ok"] is False
    assert wrong["files"][0]["reason"] == "key does not match manifest key_id"
