"""Durable workflow state across store instances and process failure."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from openjarvis.workflow import WorkflowEngine, WorkflowGraph, WorkflowNode
from openjarvis.workflow.state import (
    RUN_CANCELLED,
    RUN_NEEDS_REVIEW,
    RUN_RUNNING,
    STEP_CANCELLED,
    STEP_NEEDS_REVIEW,
    STEP_RUNNING,
    WorkflowDefinitionChangedError,
    WorkflowResumeBlockedError,
    WorkflowRunBusyError,
    WorkflowRunStore,
    WorkflowStateCorruptError,
    WorkflowStateError,
)
from openjarvis.workflow.types import NodeType


def _graph() -> WorkflowGraph:
    graph = WorkflowGraph("durability")
    graph.add_node(WorkflowNode(id="act", node_type=NodeType.AGENT, agent="stub"))
    return graph


def test_run_state_is_visible_to_a_fresh_python_process(tmp_path: Path) -> None:
    db = tmp_path / "workflow_runs.db"
    env = dict(os.environ)
    env["OPENJARVIS_HOME"] = str(tmp_path / "jarvis-home")
    env["PYTHONPATH"] = os.pathsep.join(
        [str(Path.cwd() / "src"), env.get("PYTHONPATH", "")]
    )
    source = (
        """
from openjarvis.workflow.graph import WorkflowGraph
from openjarvis.workflow.types import WorkflowNode, NodeType
from openjarvis.workflow.engine import WorkflowEngine
from openjarvis.workflow.state import WorkflowRunStore
g=WorkflowGraph('cross-process')
g.add_node(WorkflowNode(
    id='step', node_type=NodeType.CONDITION))
WorkflowEngine(state_store=r'''%s''').run(
    g, initial_input='local test', task_id='fresh-process-run')
"""
        % db
    )
    subprocess.run([sys.executable, "-c", source], check=True, env=env, cwd=Path.cwd())

    # A distinct interpreter and SQLite connection read process A's committed row.
    reader = (
        """
from openjarvis.workflow.state import WorkflowRunStore
store=WorkflowRunStore(r'''%s''')
r=store.get_run('fresh-process-run')
step=store.get_steps('fresh-process-run')[0]
assert r is not None and r['initial_input']=='local test' and r['status']=='SUCCEEDED'
assert step['status']=='SUCCEEDED' and step['output_text']=='true'
print(r['status'])
"""
        % db
    )
    result = subprocess.run(
        [sys.executable, "-c", reader],
        check=True,
        capture_output=True,
        text=True,
        env=env,
        cwd=Path.cwd(),
    )
    assert result.stdout.strip() == "SUCCEEDED"
    assert db.exists()


def test_interrupted_action_is_never_replayed_without_approval(tmp_path: Path) -> None:
    db = tmp_path / "workflow_runs.db"
    env = dict(os.environ)
    env["OPENJARVIS_HOME"] = str(tmp_path / "jarvis-home")
    env["PYTHONPATH"] = os.pathsep.join(
        [str(Path.cwd() / "src"), env.get("PYTHONPATH", "")]
    )
    crash_writer = """
import os, sys
from openjarvis.workflow.graph import WorkflowGraph
from openjarvis.workflow.types import WorkflowNode, NodeType
from openjarvis.workflow.state import WorkflowRunStore
g=WorkflowGraph('durability')
g.add_node(WorkflowNode(id='act', node_type=NodeType.AGENT, agent='stub'))
s=WorkflowRunStore(sys.argv[1])
s.create_run(
    run_id='interrupted-action', graph=g, initial_input='',
    context={}, project='')
s.transition_run('interrupted-action', 'RUNNING')
s.start_attempt('interrupted-action', 'act', input_text='')
open(sys.argv[2], 'w').write('effect happened')
os._exit(23)
"""
    sentinel = tmp_path / "mock-external-effect.txt"
    crashed = subprocess.run(
        [sys.executable, "-c", crash_writer, str(db), str(sentinel)],
        env=env,
        cwd=Path.cwd(),
    )
    assert crashed.returncode == 23
    store = WorkflowRunStore(db)
    graph = _graph()

    calls: list[int] = []

    def ask_without_replay(*args, **kwargs):
        calls.append(1)
        return {"content": "again"}

    system = SimpleNamespace(ask=ask_without_replay)
    engine = WorkflowEngine(state_store=store)
    with pytest.raises(WorkflowResumeBlockedError):
        engine.resume("interrupted-action", graph, system)

    assert calls == []
    assert sentinel.read_text() == "effect happened"
    assert store.get_run("interrupted-action")["status"] == RUN_NEEDS_REVIEW
    assert store.get_steps("interrupted-action")[0]["status"] == STEP_NEEDS_REVIEW


def test_explicit_retry_approval_allows_reviewed_action(tmp_path: Path) -> None:
    store = WorkflowRunStore(tmp_path / "workflow_runs.db")
    graph = _graph()
    store.create_run(
        run_id="approved-action", graph=graph, initial_input="", context={}, project=""
    )
    store.transition_run("approved-action", "RUNNING")
    store.start_attempt("approved-action", "act", input_text="")
    store.recover_stale_steps("approved-action")
    store.transition_run("approved-action", "INTERRUPTED", event="recovered")

    calls: list[int] = []

    def ask_after_approval(*args, **kwargs):
        calls.append(1)
        return {"content": "done"}

    system = SimpleNamespace(ask=ask_after_approval)
    result = WorkflowEngine(state_store=store).resume(
        "approved-action",
        graph,
        system,
        retry_steps={"act"},
        approval_reason="effect manually checked",
    )

    assert calls == [1]
    assert result.success is True
    assert store.get_steps("approved-action")[0]["attempts"] == 2


def test_definition_change_blocks_resume(tmp_path: Path) -> None:
    store = WorkflowRunStore(tmp_path / "workflow_runs.db")
    original = _graph()
    store.create_run(
        run_id="changed-definition",
        graph=original,
        initial_input="",
        context={},
        project="",
    )
    changed = WorkflowGraph("durability")
    changed.add_node(
        WorkflowNode(id="act", node_type=NodeType.AGENT, agent="different")
    )
    with pytest.raises(WorkflowDefinitionChangedError, match="definition changed"):
        WorkflowEngine(state_store=store).resume("changed-definition", changed)


def test_corrupt_state_is_reported_without_replacing_the_file(tmp_path: Path) -> None:
    path = tmp_path / "workflow_runs.db"
    original = b"this is intentionally not a sqlite database"
    path.write_bytes(original)
    with pytest.raises(WorkflowStateCorruptError):
        WorkflowRunStore(path)
    assert path.read_bytes() == original


def test_cancel_run_marks_unlocked_running_and_pending_steps_idempotently(
    tmp_path: Path,
) -> None:
    store = WorkflowRunStore(tmp_path / "workflow_runs.db")
    graph = _graph()
    graph.add_node(
        WorkflowNode(id="later", node_type=NodeType.AGENT, agent="stub")
    )
    store.create_run(
        run_id="cancel-me", graph=graph, initial_input="", context={}, project=""
    )
    store.transition_run("cancel-me", RUN_RUNNING, event="run_started")
    store.start_attempt("cancel-me", "act", input_text="")
    assert store.get_steps("cancel-me")[0]["status"] == STEP_RUNNING

    cancelled = store.cancel_run("cancel-me", reason="operator stopped it")

    assert cancelled["status"] == RUN_CANCELLED
    assert cancelled["error"] == "operator stopped it"
    assert store.is_cancelled("cancel-me") is True
    rows = {row["node_id"]: row for row in store.get_steps("cancel-me")}
    assert rows["act"]["status"] == STEP_CANCELLED
    assert rows["later"]["status"] == STEP_CANCELLED
    events = [event["event"] for event in store.get_events("cancel-me")]
    assert events.count("run_cancelled") == 1
    assert events.count("step_cancelled") == 2

    again = store.cancel_run("cancel-me", reason="second request")
    assert again["status"] == RUN_CANCELLED
    assert again["error"] == "operator stopped it"
    assert [e["event"] for e in store.get_events("cancel-me")].count(
        "run_cancelled"
    ) == 1


def test_run_lock_rejects_a_second_claim(tmp_path: Path) -> None:
    store = WorkflowRunStore(tmp_path / "workflow_runs.db")
    with store.execution_lock("same-run"):
        with pytest.raises(WorkflowRunBusyError):
            with store.execution_lock("same-run"):
                pytest.fail("second claimant unexpectedly acquired the run lock")


def test_duplicate_run_claim_reports_a_state_error_and_never_executes(
    tmp_path: Path,
) -> None:
    store = WorkflowRunStore(tmp_path / "workflow_runs.db")
    graph = _graph()
    engine = WorkflowEngine(state_store=store)

    calls: list[str] = []

    def ask(*args, **kwargs):
        calls.append("ask")
        return {"content": "ok"}

    # An active run (crashed between create and lock, or still in flight)
    # refuses a duplicate claim with the run-specific busy error.
    store.create_run(
        run_id="duplicate-run", graph=graph, initial_input="", context={}, project=""
    )
    with pytest.raises(WorkflowRunBusyError, match="already active"):
        engine.run(graph, SimpleNamespace(ask=ask), task_id="duplicate-run")
    assert calls == []

    # A finished run refuses reuse with a clear state error, not a raw sqlite3
    # IntegrityError, and its persisted result stays untouched.
    store.transition_run("duplicate-run", "RUNNING")
    store.start_attempt("duplicate-run", "act", input_text="")
    store.persist_step_result(
        "duplicate-run",
        "act",
        status="SUCCEEDED",
        success=True,
        output="first",
        raw_output="first",
        tainted=False,
        duration_seconds=0.01,
        verification_status="not_verified",
        metadata={},
        tool_results=[],
        error="",
    )
    store.transition_run("duplicate-run", "SUCCEEDED")
    with pytest.raises(WorkflowStateError, match="already exists"):
        engine.run(graph, SimpleNamespace(ask=ask), task_id="duplicate-run")
    assert calls == []
    assert store.get_steps("duplicate-run")[0]["attempts"] == 1
