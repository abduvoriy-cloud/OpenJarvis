"""Tests for workflow engine (Phase 15.1)."""

from __future__ import annotations

import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from openjarvis.core.events import EventBus, EventType
from openjarvis.core.types import (
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    _RECEIPT_ISSUER_CAPABILITY,
    _issue_verification_receipt,
)
from openjarvis.workflow.builder import WorkflowBuilder
from openjarvis.workflow.engine import WorkflowEngine
from openjarvis.workflow.graph import WorkflowGraph
from openjarvis.workflow.types import (
    NodeType,
    WorkflowEdge,
    WorkflowNode,
    WorkflowResult,
    WorkflowStepResult,
)

_receipt_seq = 0
# Unique per module: receipts bind to an executor instance, and a shared fixed
# id makes invocation counters collide with other test modules, which the
# replay guard then (correctly) rejects.
_receipt_executor = "test-executor-workflow"


def _issued_receipt(result, *, status, verifier, evidence, tool_name=None):
    """Mint a receipt as a trusted verifier would, for propagation tests.

    This deliberately uses the executor's private issuer: the point of these
    tests is the *consumer* behaviour, and a receipt cannot otherwise exist
    without running a real filesystem write.
    """
    global _receipt_seq
    _receipt_seq += 1
    receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance=_receipt_executor,
        invocation_id=f"{_receipt_seq:016x}",
        tool_name=tool_name or result.tool_name,
        tool_call_id="test-call",
        verification=VerificationResult(
            status=status,
            verifier=verifier,
            evidence=evidence,
        ),
        trusted_verifier_id=verifier,
        execution_success=result.success,
    )
    assert receipt is not None, "test setup failed to mint a receipt"
    return receipt


class TestWorkflowGraph:
    def test_add_node(self):
        g = WorkflowGraph("test")
        g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))
        assert g.get_node("a") is not None
        assert len(g.nodes) == 1

    def test_add_duplicate_node_raises(self):
        g = WorkflowGraph("test")
        g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))
        with pytest.raises(ValueError, match="Duplicate"):
            g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))

    def test_add_edge(self):
        g = WorkflowGraph("test")
        g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))
        g.add_node(WorkflowNode(id="b", node_type=NodeType.AGENT))
        g.add_edge(WorkflowEdge(source="a", target="b"))
        assert len(g.edges) == 1

    def test_add_edge_missing_source_raises(self):
        g = WorkflowGraph("test")
        g.add_node(WorkflowNode(id="b", node_type=NodeType.AGENT))
        with pytest.raises(ValueError, match="Source"):
            g.add_edge(WorkflowEdge(source="a", target="b"))

    def test_validate_acyclic(self):
        g = WorkflowGraph("test")
        g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))
        g.add_node(WorkflowNode(id="b", node_type=NodeType.AGENT))
        g.add_edge(WorkflowEdge(source="a", target="b"))
        valid, msg = g.validate()
        assert valid

    def test_validate_cyclic(self):
        g = WorkflowGraph("test")
        g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))
        g.add_node(WorkflowNode(id="b", node_type=NodeType.AGENT))
        g.add_edge(WorkflowEdge(source="a", target="b"))
        g.add_edge(WorkflowEdge(source="b", target="a"))
        valid, msg = g.validate()
        assert not valid
        assert "Cycle" in msg

    def test_topological_sort(self):
        g = WorkflowGraph("test")
        g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))
        g.add_node(WorkflowNode(id="b", node_type=NodeType.AGENT))
        g.add_node(WorkflowNode(id="c", node_type=NodeType.AGENT))
        g.add_edge(WorkflowEdge(source="a", target="b"))
        g.add_edge(WorkflowEdge(source="b", target="c"))
        order = g.topological_sort()
        assert order.index("a") < order.index("b")
        assert order.index("b") < order.index("c")

    def test_execution_stages(self):
        g = WorkflowGraph("test")
        g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))
        g.add_node(WorkflowNode(id="b", node_type=NodeType.AGENT))
        g.add_node(WorkflowNode(id="c", node_type=NodeType.AGENT))
        g.add_edge(WorkflowEdge(source="a", target="c"))
        g.add_edge(WorkflowEdge(source="b", target="c"))
        stages = g.execution_stages()
        # a and b can run in parallel (stage 1), c after (stage 2)
        assert len(stages) == 2
        assert set(stages[0]) == {"a", "b"}
        assert stages[1] == ["c"]

    def test_predecessors_successors(self):
        g = WorkflowGraph("test")
        g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))
        g.add_node(WorkflowNode(id="b", node_type=NodeType.AGENT))
        g.add_edge(WorkflowEdge(source="a", target="b"))
        assert g.predecessors("b") == ["a"]
        assert g.successors("a") == ["b"]


class TestWorkflowBuilder:
    def test_build_simple(self):
        wf = (
            WorkflowBuilder("test")
            .add_agent("a", agent="simple")
            .add_agent("b", agent="simple")
            .connect("a", "b")
            .build()
        )
        assert wf.name == "test"
        assert len(wf.nodes) == 2
        assert len(wf.edges) == 1

    def test_sequential(self):
        wf = (
            WorkflowBuilder("seq")
            .add_agent("a", agent="simple")
            .add_agent("b", agent="simple")
            .add_agent("c", agent="simple")
            .sequential("a", "b", "c")
            .build()
        )
        assert len(wf.edges) == 2

    def test_build_cyclic_raises(self):
        with pytest.raises(ValueError, match="Invalid"):
            (
                WorkflowBuilder("bad")
                .add_agent("a", agent="simple")
                .add_agent("b", agent="simple")
                .connect("a", "b")
                .connect("b", "a")
                .build()
            )


class TestWorkflowEngine:
    def test_run_invalid_graph(self):
        engine = WorkflowEngine()
        g = WorkflowGraph("bad")
        g.add_node(WorkflowNode(id="a", node_type=NodeType.AGENT))
        g.add_node(WorkflowNode(id="b", node_type=NodeType.AGENT))
        g.add_edge(WorkflowEdge(source="a", target="b"))
        g.add_edge(WorkflowEdge(source="b", target="a"))
        result = engine.run(g)
        assert not result.success

    def test_run_transform_node(self):
        bus = EventBus(record_history=True)
        engine = WorkflowEngine(bus=bus)
        wf = WorkflowBuilder("test").add_transform("t", transform="concatenate").build()
        result = engine.run(wf, initial_input="hello")
        assert result.success

    def test_events_emitted(self):
        bus = EventBus(record_history=True)
        engine = WorkflowEngine(bus=bus)
        wf = WorkflowBuilder("test").add_transform("t", transform="concatenate").build()
        engine.run(wf, initial_input="hello")
        event_types = {e.event_type for e in bus.history}
        assert EventType.WORKFLOW_START in event_types
        assert EventType.WORKFLOW_END in event_types

    @pytest.mark.parametrize(
        ("success", "status", "expected_status"),
        [
            (True, VerificationStatus.VERIFIED, VerificationStatus.VERIFIED),
            (
                True,
                VerificationStatus.NOT_VERIFIED,
                VerificationStatus.NOT_VERIFIED,
            ),
            (
                True,
                VerificationStatus.VERIFICATION_FAILED,
                VerificationStatus.VERIFICATION_FAILED,
            ),
            (False, VerificationStatus.VERIFIED, VerificationStatus.NOT_VERIFIED),
        ],
    )
    def test_tool_node_preserves_execution_and_verification(
        self, success, status, expected_status
    ):
        """A workflow step reports what the executor proved, not what it claims.

        The tool executor here is a stand-in, so it can mint a receipt without
        running a real tool. That keeps the assertion about workflow
        propagation while still going through the deny-by-default resolver:
        a result with no receipt resolves to not_verified.
        """
        graph = WorkflowGraph("tool workflow")
        graph.add_node(
            WorkflowNode(
                id="write",
                node_type=NodeType.TOOL,
                config={"tool_name": "file_write", "tool_args": "{}"},
            )
        )
        evidence = (
            {"content_read_back_matched": True}
            if status == VerificationStatus.VERIFIED
            else {"content_read_back_matched": False}
            if status == VerificationStatus.VERIFICATION_FAILED
            else {}
        )
        tool_result = ToolResult(
            tool_name="file_write",
            content="written",
            success=success,
            verification=VerificationResult(
                status=status,
                verifier="read_back",
                evidence=evidence,
            ),
        )
        if expected_status is not VerificationStatus.NOT_VERIFIED:
            tool_result.verification_receipt = _issued_receipt(
                tool_result,
                status=status,
                verifier="read_back",
                evidence=evidence,
            )
        system = SimpleNamespace(
            tool_executor=SimpleNamespace(execute=lambda call: tool_result)
        )

        result = WorkflowEngine().run(graph, system)

        assert result.success is success
        assert result.verification_status == expected_status
        step = result.steps[0]
        assert step.success is success
        assert step.verification_status == expected_status
        assert len(step.tool_results) == 1
        assert step.tool_results[0].tool_name == "file_write"
        assert step.tool_results[0].success is success
        assert step.tool_results[0].verification_status == expected_status
        if expected_status == VerificationStatus.NOT_VERIFIED:
            assert step.tool_results[0].verifier == ""
            assert step.tool_results[0].evidence == {}
        elif expected_status == VerificationStatus.VERIFICATION_FAILED:
            assert step.tool_results[0].verifier == "read_back"
            assert step.tool_results[0].evidence == {
                "content_read_back_matched": False,
            }
        else:
            assert step.tool_results[0].verifier == "read_back"
            assert step.tool_results[0].evidence == {
                "content_read_back_matched": True,
            }

    def test_direct_tool_node_preserves_file_write_readback_verification(
        self, tmp_path
    ):
        from openjarvis.tools._stubs import ToolExecutor
        from openjarvis.tools.file_write import FileWriteTool

        graph = WorkflowGraph("file write workflow")
        graph.add_node(
            WorkflowNode(
                id="write",
                node_type=NodeType.TOOL,
                config={
                    "tool_name": "file_write",
                    "tool_args": json.dumps(
                        {
                            "path": str(tmp_path / "workflow.txt"),
                            "content": "verified workflow write",
                        }
                    ),
                },
            )
        )

        result = WorkflowEngine().run(
            graph,
            SimpleNamespace(
                tool_executor=ToolExecutor(
                    [FileWriteTool(allowed_dirs=[str(tmp_path)])]
                )
            ),
        )

        step = result.steps[0]
        assert step.success is True
        assert step.verification_status is VerificationStatus.VERIFIED
        assert step.tool_results[0].success is True
        assert step.tool_results[0].verification_status is VerificationStatus.VERIFIED
        assert step.tool_results[0].evidence == {
            "content_read_back_matched": True,
        }

    @pytest.mark.parametrize(
        ("evidence", "expected_status", "expected_evidence"),
        [
            ({}, VerificationStatus.NOT_VERIFIED, {}),
            (
                {"content_read_back_matched": False},
                VerificationStatus.VERIFICATION_FAILED,
                {"content_read_back_matched": False},
            ),
            (
                {
                    "content_read_back_matched": True,
                    "unapproved": True,
                },
                VerificationStatus.VERIFIED,
                {"content_read_back_matched": True},
            ),
            (
                {"unapproved": True},
                VerificationStatus.NOT_VERIFIED,
                {},
            ),
        ],
    )
    def test_direct_tool_node_normalizes_verification_evidence(
        self,
        evidence,
        expected_status,
        expected_evidence,
    ):
        graph = WorkflowGraph("tool workflow")
        graph.add_node(
            WorkflowNode(
                id="write",
                node_type=NodeType.TOOL,
                config={"tool_name": "file_write", "tool_args": "{}"},
            )
        )
        tool_result = ToolResult(
            tool_name="file_write",
            content="written",
            success=True,
            verification=VerificationResult(
                status=VerificationStatus.VERIFIED,
                verifier="read_back",
                evidence=evidence,
            ),
        )
        if expected_status is not VerificationStatus.NOT_VERIFIED:
            tool_result.verification_receipt = _issued_receipt(
                tool_result,
                status=expected_status,
                verifier="read_back",
                evidence=evidence,
            )
        system = SimpleNamespace(
            tool_executor=SimpleNamespace(execute=lambda call: tool_result)
        )

        result = WorkflowEngine().run(graph, system)

        assert result.steps[0].success is True
        assert result.steps[0].verification_status is expected_status
        assert result.steps[0].tool_results[0].success is True
        assert result.steps[0].tool_results[0].verification_status is expected_status
        assert result.steps[0].tool_results[0].evidence == expected_evidence

    def test_failed_transform_does_not_downgrade_verified_tool_step(self):
        graph = WorkflowGraph("tool and transform workflow")
        graph.add_node(
            WorkflowNode(
                id="write",
                node_type=NodeType.TOOL,
                config={"tool_name": "file_write", "tool_args": "{}"},
            )
        )
        graph.add_node(
            WorkflowNode(
                id="transform",
                node_type=NodeType.TRANSFORM,
                transform_expr="concatenate",
            )
        )
        graph.add_edge(WorkflowEdge(source="write", target="transform"))
        tool_result = ToolResult(
            tool_name="file_write",
            content="written",
            success=True,
            verification=VerificationResult(
                status=VerificationStatus.VERIFIED,
                verifier="read_back",
                evidence={"content_read_back_matched": True},
            ),
        )
        tool_result.verification_receipt = _issued_receipt(
            tool_result,
            status=VerificationStatus.VERIFIED,
            verifier="read_back",
            evidence={"content_read_back_matched": True},
        )
        system = SimpleNamespace(
            tool_executor=SimpleNamespace(execute=lambda call: tool_result)
        )

        class FailingTransformEngine(WorkflowEngine):
            def _run_transform_node(self, node, outputs):
                return WorkflowStepResult(
                    node_id=node.id,
                    success=False,
                    output="transform failed",
                )

        result = FailingTransformEngine().run(graph, system)

        assert result.success is False
        assert result.verification_status == VerificationStatus.NOT_VERIFIED
        assert result.steps[0].verification_status == VerificationStatus.VERIFIED
        assert (
            result.steps[0].tool_results[0].verification_status
            == VerificationStatus.VERIFIED
        )

    def test_agent_node_uses_returned_tool_results(self):
        graph = WorkflowGraph("agent workflow")
        graph.add_node(WorkflowNode(id="agent", node_type=NodeType.AGENT))
        receipt = _issued_receipt(
            ToolResult(tool_name="file_write", content="", success=True),
            status=VerificationStatus.VERIFIED,
            verifier="read_back",
            evidence={"content_read_back_matched": True},
        )
        system = SimpleNamespace(
            ask=lambda *args, **kwargs: {
                "content": "The action is complete.",
                "tool_results": [
                    {
                        "tool_name": "file_write",
                        "content": "private tool output",
                        "success": True,
                        "arguments": {"path": "private-path"},
                        "verification": {
                            "status": "verified",
                            "verifier": "read_back",
                            "evidence": {"content_read_back_matched": True},
                        },
                        "_verification_receipt": receipt,
                    }
                ],
            }
        )

        result = WorkflowEngine().run(graph, system)

        assert result.success is True
        assert result.verification_status == VerificationStatus.VERIFIED
        step = result.steps[0]
        assert step.success is True
        assert step.output == "Output withheld because it may contain tool data."
        assert step.verification_status == VerificationStatus.VERIFIED
        assert step.tool_results[0].evidence == {
            "content_read_back_matched": True,
        }
        serialized = str(asdict(result))
        assert "private tool output" not in serialized
        assert "private-path" not in serialized

    @pytest.mark.parametrize("node_type", [NodeType.AGENT, NodeType.LOOP])
    @pytest.mark.parametrize(
        (
            "execution_success",
            "verification",
            "expected_success",
            "expected_status",
            "expected_evidence",
        ),
        [
            (
                True,
                {
                    "status": "verified",
                    "verifier": "read_back",
                    "evidence": {},
                },
                True,
                VerificationStatus.NOT_VERIFIED,
                {},
            ),
            (
                True,
                {
                    "status": "verified",
                    "verifier": "read_back",
                    "evidence": {"content_read_back_matched": False},
                },
                True,
                VerificationStatus.VERIFICATION_FAILED,
                {"content_read_back_matched": False},
            ),
            (
                True,
                {
                    "status": "verified",
                    "verifier": "read_back",
                    "evidence": {
                        "content_read_back_matched": True,
                        "unapproved": "private evidence",
                    },
                },
                True,
                VerificationStatus.VERIFIED,
                {"content_read_back_matched": True},
            ),
            (
                True,
                {
                    "status": "verified",
                    "verifier": "read_back",
                    "evidence": {"unapproved": "private evidence"},
                },
                True,
                VerificationStatus.NOT_VERIFIED,
                {},
            ),
            (
                1,
                {
                    "status": "verified",
                    "verifier": "read_back",
                    "evidence": {"content_read_back_matched": True},
                },
                False,
                VerificationStatus.NOT_VERIFIED,
                {},
            ),
            (
                True,
                {
                    "status": "verification_failed",
                    "verifier": "read_back",
                    "evidence": {"content_read_back_matched": False},
                },
                True,
                VerificationStatus.VERIFICATION_FAILED,
                {"content_read_back_matched": False},
            ),
        ],
    )
    def test_agent_and_loop_nodes_normalize_tool_verification(
        self,
        node_type,
        execution_success,
        verification,
        expected_success,
        expected_status,
        expected_evidence,
    ):
        graph = WorkflowGraph("agent and loop verification")
        graph.add_node(
            WorkflowNode(
                id="action",
                node_type=node_type,
                max_iterations=1,
            )
        )
        entry = {
            "tool_name": "file_write",
            "success": execution_success,
            "verification": verification,
        }
        if expected_status is not VerificationStatus.NOT_VERIFIED:
            # Only a resolved, executor-backed claim can survive; mint the
            # receipt the real executor would have attached.
            entry["_verification_receipt"] = _issued_receipt(
                ToolResult(
                    tool_name="file_write",
                    content="",
                    success=execution_success,
                ),
                status=expected_status,
                verifier=verification["verifier"],
                evidence=verification["evidence"],
            )
        system = SimpleNamespace(
            ask=lambda *args, **kwargs: {
                "content": "The action is complete.",
                "tool_results": [entry],
            }
        )

        result = WorkflowEngine().run(graph, system)

        step = result.steps[0]
        assert step.success is expected_success
        assert step.tool_results[0].success is expected_success
        assert step.verification_status is expected_status
        assert step.tool_results[0].verification_status is expected_status
        assert step.tool_results[0].evidence == expected_evidence
        assert "private evidence" not in repr(step.tool_results[0])

    def test_agent_node_fails_when_a_tool_execution_fails(self):
        graph = WorkflowGraph("agent workflow")
        graph.add_node(WorkflowNode(id="agent", node_type=NodeType.AGENT))
        system = SimpleNamespace(
            ask=lambda *args, **kwargs: {
                "content": "The action is complete.",
                "tool_results": [
                    {
                        "tool_name": "file_write",
                        "success": False,
                        "verification": {
                            "status": "verified",
                            "verifier": "read_back",
                            "evidence": {"content_read_back_matched": True},
                        },
                    }
                ],
            }
        )

        result = WorkflowEngine().run(graph, system)

        assert result.success is False
        assert result.verification_status == VerificationStatus.NOT_VERIFIED
        assert result.steps[0].success is False
        assert result.steps[0].tool_results[0].verification_status == (
            VerificationStatus.NOT_VERIFIED
        )
        assert result.steps[0].tool_results[0].evidence == {}

    def test_agent_node_without_tools_remains_unverified(self):
        graph = WorkflowGraph("agent workflow")
        graph.add_node(WorkflowNode(id="agent", node_type=NodeType.AGENT))
        system = SimpleNamespace(
            ask=lambda *args, **kwargs: {"content": "A text response"}
        )

        result = WorkflowEngine().run(graph, system)

        assert result.success is True
        assert result.verification_status == VerificationStatus.NOT_VERIFIED
        assert result.steps[0].verification_status == VerificationStatus.NOT_VERIFIED
        assert result.steps[0].tool_results == []

    @pytest.mark.parametrize(
        ("statuses", "expected_status"),
        [
            (
                ["verified", "not_verified"],
                VerificationStatus.NOT_VERIFIED,
            ),
            (
                ["verified", "verification_failed"],
                VerificationStatus.VERIFICATION_FAILED,
            ),
            (
                ["verified", "verified"],
                VerificationStatus.VERIFIED,
            ),
        ],
    )
    def test_agent_node_aggregates_mixed_verification_statuses(
        self, statuses, expected_status
    ):
        graph = WorkflowGraph("agent workflow")
        graph.add_node(WorkflowNode(id="agent", node_type=NodeType.AGENT))

        def _entry(index, status):
            evidence = (
                {"content_read_back_matched": True}
                if status == "verified"
                else {"content_read_back_matched": False}
                if status == "verification_failed"
                else {}
            )
            entry = {
                "tool_name": f"tool_{index}",
                "success": True,
                "verification": {
                    "status": status,
                    "verifier": "test_verifier",
                    "evidence": evidence,
                },
            }
            if status != "not_verified":
                entry["_verification_receipt"] = _issued_receipt(
                    ToolResult(
                        tool_name=f"tool_{index}", content="", success=True
                    ),
                    status=VerificationStatus(status),
                    verifier="test_verifier",
                    evidence=evidence,
                )
            return entry

        system = SimpleNamespace(
            ask=lambda *args, **kwargs: {
                "content": "The action is complete.",
                "tool_results": [
                    _entry(index, status)
                    for index, status in enumerate(statuses)
                ],
            }
        )

        result = WorkflowEngine().run(graph, system)

        assert result.success is True
        assert result.verification_status == expected_status

    def test_malformed_agent_tool_results_fail_closed(self):
        graph = WorkflowGraph("agent workflow")
        graph.add_node(WorkflowNode(id="agent", node_type=NodeType.AGENT))
        system = SimpleNamespace(
            ask=lambda *args, **kwargs: {
                "content": "The action is complete.",
                "tool_results": {"tool_name": "file_write", "success": True},
            }
        )

        result = WorkflowEngine().run(graph, system)

        assert result.success is False
        assert result.steps[0].tool_results[0].success is False

    def test_invalid_agent_verification_payload_is_not_verified(self):
        graph = WorkflowGraph("agent workflow")
        graph.add_node(WorkflowNode(id="agent", node_type=NodeType.AGENT))
        system = SimpleNamespace(
            ask=lambda *args, **kwargs: {
                "content": "The action is complete.",
                "tool_results": [
                    {
                        "tool_name": "file_write",
                        "success": True,
                        "verification": {
                            "status": "verified",
                            "verifier": [],
                            "evidence": ["malformed"],
                        },
                    }
                ],
            }
        )

        result = WorkflowEngine().run(graph, system)

        assert result.success is True
        assert result.verification_status == VerificationStatus.NOT_VERIFIED
        assert result.steps[0].tool_results[0].verification_status == (
            VerificationStatus.NOT_VERIFIED
        )
        assert result.steps[0].tool_results[0].verifier == ""
        assert result.steps[0].tool_results[0].evidence == {}

    def test_tool_output_is_redacted_but_preserved_for_internal_chaining(self):
        graph = WorkflowGraph("private workflow")
        graph.add_node(
            WorkflowNode(
                id="read",
                node_type=NodeType.TOOL,
                config={
                    "tool_name": "file_read",
                    "tool_args": '{"path": "private-path"}',
                },
            )
        )
        graph.add_node(
            WorkflowNode(
                id="transform",
                node_type=NodeType.TRANSFORM,
                transform_expr="concatenate",
            )
        )
        graph.add_node(WorkflowNode(id="summarize", node_type=NodeType.AGENT))
        graph.add_edge(WorkflowEdge(source="read", target="transform"))
        graph.add_edge(WorkflowEdge(source="transform", target="summarize"))
        tool_content = "private file contents"
        received_inputs = []
        system = SimpleNamespace(
            tool_executor=SimpleNamespace(
                execute=lambda call: ToolResult(
                    tool_name="file_read",
                    content=tool_content,
                    success=True,
                )
            ),
            ask=lambda query, **kwargs: (
                received_inputs.append(query) or {"content": f"Summary of {query}"}
            ),
        )

        result = WorkflowEngine().run(graph, system)

        assert received_inputs == [tool_content]
        withheld = "Output withheld because it may contain tool data."
        assert result.steps[0].output == withheld
        assert result.steps[1].output == withheld
        assert result.steps[2].output == withheld
        assert result.final_output == withheld
        serialized = str(asdict(result))
        assert tool_content not in serialized
        assert "private-path" not in serialized

    def test_workflow_result_additions_preserve_existing_positional_fields(self):
        step = WorkflowStepResult("legacy", True, "output", 1.5, {"existing": True})
        result = WorkflowResult(
            "legacy",
            True,
            [step],
            "output",
            1.5,
            {"existing": True},
        )

        assert step.metadata == {"existing": True}
        assert step.verification_status == VerificationStatus.NOT_VERIFIED
        assert result.workflow_name == "legacy"
        assert result.metadata == {"existing": True}
        assert result.verification_status == VerificationStatus.NOT_VERIFIED

    def test_loop_node_stops_on_tool_execution_failure(self):
        graph = WorkflowGraph("loop workflow")
        graph.add_node(
            WorkflowNode(id="loop", node_type=NodeType.LOOP, max_iterations=3)
        )
        calls = []

        def ask(*args, **kwargs):
            calls.append(1)
            return {
                "content": "The action is complete.",
                "tool_results": [{"tool_name": "file_write", "success": False}],
            }

        result = WorkflowEngine().run(graph, SimpleNamespace(ask=ask))

        assert result.success is False
        assert result.steps[0].success is False
        assert len(calls) == 1
        assert result.steps[0].tool_results[0].success is False
