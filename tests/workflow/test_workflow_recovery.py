"""WorkflowEngine recovery: retries, blocked descendants, and honest partials."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.core.execution import EXECUTION_BLOCKED, LEDGER
from openjarvis.workflow import (
    WorkflowEdge,
    WorkflowEngine,
    WorkflowGraph,
    WorkflowNode,
)
from openjarvis.workflow.types import NodeType


@pytest.fixture(autouse=True)
def _clean_ledger():
    LEDGER.clear()
    yield
    LEDGER.clear()


def _agent(node_id: str, **config) -> WorkflowNode:
    return WorkflowNode(
        id=node_id,
        node_type=NodeType.AGENT,
        agent=node_id,
        config=dict(config),
    )


def _failing_system(message: str = "boom"):
    return SimpleNamespace(
        ask=lambda *args, **kwargs: {"content": message, "error": True}
    )


def test_a_node_opt_in_retry_runs_until_it_succeeds():
    calls = []

    def ask(*args, **kwargs):
        calls.append(1)
        if len(calls) < 3:
            return {"content": "not yet", "error": True}
        return {"content": "done"}

    graph = WorkflowGraph("retry")
    graph.add_node(_agent("a", retries=2))

    result = WorkflowEngine().run(graph, SimpleNamespace(ask=ask))

    assert len(calls) == 3
    assert result.success is True
    assert result.steps[0].success is True
    assert result.steps[0].attempts == 3
    assert result.steps[0].metadata["retried"] is True
    assert result.steps[0].output == "done"


def test_exhausted_retries_stop_and_report_the_real_attempt_count():
    calls = []

    def ask(*args, **kwargs):
        calls.append(1)
        return {"content": "still broken", "error": True}

    graph = WorkflowGraph("retry-exhausted")
    graph.add_node(_agent("a", retries=1))

    result = WorkflowEngine().run(graph, SimpleNamespace(ask=ask))

    assert len(calls) == 2
    assert result.success is False
    assert result.steps[0].attempts == 2
    assert "still broken" in result.steps[0].output
    assert result.needs_attention == ["node a failed: still broken"]


def test_retries_are_off_unless_the_node_asks_for_them():
    calls = []
    graph = WorkflowGraph("no-retry")
    graph.add_node(_agent("a"))

    result = WorkflowEngine().run(
        graph,
        SimpleNamespace(
            ask=lambda *args, **kwargs: (
                calls.append(1) or {"content": "broken", "error": True}
            )
        ),
    )

    assert len(calls) == 1
    assert result.steps[0].attempts == 1
    assert result.steps[0].metadata["attempts"] == 1


def test_a_failed_dependency_blocks_descendants_but_not_siblings():
    calls = []

    def ask(text, agent=None, tools=None):
        calls.append(text)
        if agent == "first":
            return {"content": "first broke", "error": True}
        return {"content": f"ran: {text}"}

    graph = WorkflowGraph("branching")
    graph.add_node(_agent("first"))
    graph.add_node(_agent("dependent"))
    graph.add_node(_agent("grandchild"))
    graph.add_node(_agent("independent"))
    graph.add_edge(WorkflowEdge(source="first", target="dependent"))
    graph.add_edge(WorkflowEdge(source="dependent", target="grandchild"))

    result = WorkflowEngine().run(
        graph,
        SimpleNamespace(ask=ask),
        initial_input="independent task",
        task_id="run-phase6",
    )

    by_id = {step.node_id: step for step in result.steps}
    assert result.success is False
    assert by_id["first"].success is False
    assert by_id["first"].blocked is False
    assert by_id["dependent"].blocked is True
    assert by_id["dependent"].success is False
    assert by_id["grandchild"].blocked is True
    assert "dependency failed: first" in by_id["dependent"].output
    # The unrelated branch still ran: one failure must not cancel the pipeline.
    assert by_id["independent"].success is True
    assert any("independent task" in call for call in calls)
    assert result.blocked_nodes == ["dependent", "grandchild"]
    # Pipeline order: a node never precedes a dependency, and a blocked tail is
    # never the final answer.
    ids = [step.node_id for step in result.steps]
    assert ids.index("first") < ids.index("dependent") < ids.index("grandchild")
    assert result.final_output == "ran: independent task"
    assert result.task_id == "run-phase6"


def test_blocked_nodes_leave_receipts_that_join_the_run():
    graph = WorkflowGraph("receipts")
    graph.add_node(_agent("first"))
    graph.add_node(_agent("dependent"))
    graph.add_edge(WorkflowEdge(source="first", target="dependent"))

    result = WorkflowEngine().run(
        graph,
        _failing_system("first broke"),
        task_id="run-receipts",
    )

    blocked = [
        r for r in LEDGER.recent(limit=128) if r.execution_status == EXECUTION_BLOCKED
    ]
    assert len(blocked) == 1
    assert blocked[0].parent_task_id == "run-receipts"
    assert blocked[0].requested_action == "step 1"
    assert "node dependent" in blocked[0].error
    assert result.blocked_nodes == ["dependent"]


def test_cancelled_workflow_stops_before_next_node_and_refuses_resume(tmp_path):
    from openjarvis.workflow.state import (
        RUN_CANCELLED,
        RUN_SUCCEEDED,
        STEP_CANCELLED,
        STEP_SUCCEEDED,
        WorkflowRunStore,
        WorkflowStateError,
    )

    store = WorkflowRunStore(tmp_path / "workflow_runs.db")
    calls = []

    def ask(text, agent=None, tools=None):
        calls.append(agent)
        if agent == "first":
            # A separate CLI/process cancellation arrives while this node runs.
            store.cancel_run("cancel-wf", reason="stop requested by operator")
            return {"content": "first finished"}
        return {"content": "must not run"}

    graph = WorkflowGraph("cancel")
    graph.add_node(_agent("first"))
    graph.add_node(_agent("second"))
    graph.add_edge(WorkflowEdge(source="first", target="second"))
    engine = WorkflowEngine(state_store=store)

    result = engine.run(
        graph,
        SimpleNamespace(ask=ask),
        task_id="cancel-wf",
    )

    assert calls == ["first"]
    assert result.success is False
    assert any("cancelled" in note for note in result.needs_attention)
    by_id = {step.node_id: step for step in result.steps}
    assert by_id["first"].success is True
    assert by_id["second"].cancelled is True
    assert by_id["second"].success is False
    run = store.get_run("cancel-wf")
    assert run is not None and run["status"] == RUN_CANCELLED
    rows = {row["node_id"]: row for row in store.get_steps("cancel-wf")}
    assert rows["first"]["status"] == STEP_SUCCEEDED
    assert rows["second"]["status"] == STEP_CANCELLED
    assert rows["second"]["attempts"] == 0
    events = [event["event"] for event in store.get_events("cancel-wf")]
    assert "run_cancelled" in events
    assert "step_cancelled" in events

    with pytest.raises(WorkflowStateError, match="cancelled"):
        engine.resume("cancel-wf", graph, SimpleNamespace(ask=ask))
    assert calls == ["first"]

    done_graph = WorkflowGraph("done")
    done_graph.add_node(_agent("only"))
    store2 = WorkflowRunStore(tmp_path / "workflow_runs2.db")
    done = WorkflowEngine(state_store=store2).run(
        done_graph,
        SimpleNamespace(ask=lambda *a, **k: {"content": "ok"}),
        task_id="done-wf",
    )
    assert done.success is True
    assert store2.get_run("done-wf")["status"] == RUN_SUCCEEDED
    with pytest.raises(WorkflowStateError, match="succeeded"):
        store2.cancel_run("done-wf")


def test_an_unrelated_failure_does_not_hide_a_verified_tool_step():
    """A blocked tail must not downgrade work that actually succeeded."""
    from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
    from openjarvis.core.verification import (
        _RECEIPT_ISSUER_CAPABILITY,
        _issue_verification_receipt,
    )

    tool_result = ToolResult(tool_name="file_write", content="ok", success=True)
    tool_result.verification = VerificationResult(
        status=VerificationStatus.VERIFIED,
        verifier="file_write.read_back",
        evidence={"content_read_back_matched": True},
    )
    tool_result.verification_receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="workflow-recovery-test",
        invocation_id="workflow-recovery-0001",
        tool_name="file_write",
        tool_call_id="call-1",
        verification=tool_result.verification,
        trusted_verifier_id="file_write.read_back",
        execution_success=True,
    )
    system = SimpleNamespace(
        tool_executor=SimpleNamespace(execute=lambda call: tool_result),
        ask=lambda *args, **kwargs: {"content": "broken", "error": True},
    )

    graph = WorkflowGraph("verified-then-broken")
    graph.add_node(
        WorkflowNode(
            id="write",
            node_type=NodeType.TOOL,
            config={"tool_name": "file_write", "tool_args": "{}"},
        )
    )
    graph.add_node(_agent("broken"))
    graph.add_edge(WorkflowEdge(source="write", target="broken"))

    result = WorkflowEngine().run(graph, system)

    assert result.success is False
    assert result.steps[0].verification_status == VerificationStatus.VERIFIED
    assert result.verification_status == VerificationStatus.NOT_VERIFIED
