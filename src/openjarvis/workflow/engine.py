"""WorkflowEngine — executes a WorkflowGraph against a JarvisSystem."""

from __future__ import annotations

import concurrent.futures
import copy
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from openjarvis.core.events import EventBus, EventType
from openjarvis.core.types import (
    ToolCall,
    ToolResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    resolve_tool_result_verification,
)
from openjarvis.workflow.graph import WorkflowGraph
from openjarvis.workflow.state import (
    RUN_BLOCKED,
    RUN_CANCELLED,
    RUN_FAILED,
    RUN_INTERRUPTED,
    RUN_NEEDS_REVIEW,
    RUN_PENDING,
    RUN_RUNNING,
    RUN_SUCCEEDED,
    STEP_BLOCKED,
    STEP_CANCELLED,
    STEP_FAILED,
    STEP_NEEDS_REVIEW,
    STEP_SUCCEEDED,
    STEP_VERIFICATION_FAILED,
    WorkflowResumeBlockedError,
    WorkflowRunStore,
    WorkflowStateError,
    canonical_json,
)
from openjarvis.workflow.types import (
    NodeType,
    WorkflowNode,
    WorkflowResult,
    WorkflowStepResult,
    WorkflowToolResult,
)

_WITHHELD_TOOL_OUTPUT = "Output withheld because it may contain tool data."

logger = logging.getLogger(__name__)


class WorkflowEngine:
    """Execute DAG-based workflows.

    Sequential nodes run in topological order. Parallel-eligible nodes
    (same execution stage, no inter-dependencies) run via ThreadPoolExecutor.
    Condition nodes evaluate expressions against prior step outputs.
    Loop nodes use LoopGuard from Phase 14.3.
    """

    def __init__(
        self,
        *,
        bus: Optional[EventBus] = None,
        max_parallel: int = 4,
        default_node_timeout: int = 300,
        state_store: WorkflowRunStore | str | Path | None = None,
    ) -> None:
        self._bus = bus
        self._max_parallel = max_parallel
        self._default_node_timeout = default_node_timeout
        self._state_store = (
            state_store
            if isinstance(state_store, WorkflowRunStore)
            else WorkflowRunStore(state_store)
        )

    def run(
        self,
        graph: WorkflowGraph,
        system: Any = None,  # JarvisSystem
        *,
        initial_input: str = "",
        context: Optional[Dict[str, Any]] = None,
        task_id: str = "",
        project: str = "",
    ) -> WorkflowResult:
        """Create and execute a workflow run with durable node checkpoints."""
        valid, msg = graph.validate()
        if not valid:
            return WorkflowResult(
                workflow_name=graph.name,
                success=False,
                final_output=f"Invalid workflow: {msg}",
            )
        run_id = (
            task_id.strip()
            if isinstance(task_id, str) and task_id.strip()
            else uuid.uuid4().hex
        )
        ctx = dict(context or {})
        self._state_store.create_run(
            run_id=run_id,
            graph=graph,
            initial_input=initial_input,
            context=ctx,
            project=project,
        )
        with self._state_store.execution_lock(run_id):
            current = self._state_store.get_run(run_id)
            if current is not None and current["status"] == RUN_CANCELLED:
                return WorkflowResult(
                    workflow_name=graph.name,
                    success=False,
                    needs_attention=["run cancelled before execution started"],
                    task_id=run_id,
                )
            self._state_store.transition_run(run_id, RUN_RUNNING, event="run_started")
            return self._execute_persisted_run(graph, system, run_id)

    @property
    def state_store(self) -> WorkflowRunStore:
        """Persistent run store used by this workflow engine."""
        return self._state_store

    def resume(
        self,
        run_id: str,
        graph: WorkflowGraph,
        system: Any = None,
        *,
        retry_steps: Optional[set[str] | list[str]] = None,
        approval_reason: str = "",
    ) -> WorkflowResult:
        """Resume a run, replaying only known-safe work by default.

        A crashed action node and any failed/verification-failed action node
        require explicit per-step approval because the side effect may already
        have happened. Pure condition and transform nodes can be retried.
        """
        valid, msg = graph.validate()
        if not valid:
            raise WorkflowStateError(f"Invalid workflow: {msg}")
        run = self._state_store.verify_definition(run_id, graph)
        with self._state_store.execution_lock(run_id):
            run = self._state_store.verify_definition(run_id, graph)
            if run["status"] == RUN_SUCCEEDED:
                raise WorkflowStateError(f"Workflow run {run_id} already succeeded")
            if run["status"] == RUN_CANCELLED:
                raise WorkflowStateError(
                    f"Workflow run {run_id} was cancelled and cannot be resumed"
                )

            if run["status"] == RUN_RUNNING:
                _, uncertain = self._state_store.recover_stale_steps(run_id)
                self._state_store.transition_run(
                    run_id,
                    RUN_INTERRUPTED,
                    event="recovered",
                )
            else:
                uncertain = []

            nodes = {node.id: node for node in graph.nodes}
            for step in self._state_store.get_steps(run_id):
                if step["status"] not in {STEP_FAILED, STEP_VERIFICATION_FAILED}:
                    continue
                node = nodes.get(step["node_id"])
                if node is not None and node.node_type in {
                    NodeType.AGENT,
                    NodeType.TOOL,
                    NodeType.LOOP,
                }:
                    self._state_store.transition_step(
                        run_id,
                        node.id,
                        STEP_NEEDS_REVIEW,
                        error=(
                            "The step failed after it started; its external effect "
                            "cannot be ruled out. Inspect before retrying."
                        ),
                        event="recovery_review_required",
                    )
                    uncertain.append(node.id)

            retry_ids = set(retry_steps or ())
            persisted_ids = {
                step["node_id"] for step in self._state_store.get_steps(run_id)
            }
            unknown_ids = retry_ids - persisted_ids
            if unknown_ids:
                raise WorkflowStateError(
                    "Unknown workflow step(s): " + ", ".join(sorted(unknown_ids))
                )
            for node_id in sorted(retry_ids):
                self._state_store.approve_retry(
                    run_id,
                    node_id,
                    approval=approval_reason,
                )
            unresolved = sorted(
                step["node_id"]
                for step in self._state_store.get_steps(run_id)
                if step["status"] == STEP_NEEDS_REVIEW
            )
            if unresolved:
                if run["status"] in {RUN_RUNNING, RUN_PENDING}:
                    self._state_store.transition_run(
                        run_id, RUN_INTERRUPTED, event="recovered"
                    )
                current = self._state_store.get_run(run_id)
                if current and current["status"] != RUN_NEEDS_REVIEW:
                    self._state_store.transition_run(
                        run_id,
                        RUN_NEEDS_REVIEW,
                        error="Uncertain action outcomes require review.",
                        event="review_required",
                    )
                raise WorkflowResumeBlockedError(
                    "Cannot safely resume; inspect and explicitly approve retry for: "
                    + ", ".join(unresolved)
                )

            self._state_store.reset_blocked_for_recheck(run_id)
            current = self._state_store.get_run(run_id)
            if current is None:
                raise WorkflowStateError(f"Workflow run not found: {run_id}")
            if current["status"] == RUN_RUNNING:
                self._state_store.transition_run(
                    run_id, RUN_INTERRUPTED, event="recovered"
                )
            self._state_store.transition_run(
                run_id, RUN_RUNNING, event="resume_started"
            )
            return self._execute_persisted_run(graph, system, run_id)

    def _execute_persisted_run(
        self,
        graph: WorkflowGraph,
        system: Any,
        run_id: str,
    ) -> WorkflowResult:
        """Execute pending nodes while preserving checkpoints after every node."""
        run = self._state_store.get_run(run_id)
        if run is None:
            raise WorkflowStateError(f"Workflow run not found: {run_id}")
        initial_input = run["initial_input"]
        project = run["project"] or ""
        try:
            ctx = json.loads(run["context_json"])
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(
                f"Saved workflow context is corrupt: {exc}"
            ) from exc
        t0 = time.time()
        if self._bus:
            self._bus.publish(EventType.WORKFLOW_START, {"workflow": graph.name})

        outputs: Dict[str, str] = {"_input": initial_input}
        tainted_outputs: Dict[str, bool] = {"_input": False}
        all_steps: List[WorkflowStepResult] = []
        blocked_nodes: List[str] = []
        needs_attention: List[str] = []
        cancelled = run["status"] == RUN_CANCELLED
        order = graph.topological_sort()
        position = {node_id: index for index, node_id in enumerate(order)}
        executed: Dict[str, bool] = {}
        records = {row["node_id"]: row for row in self._state_store.get_steps(run_id)}

        # Restore completed step values exactly for downstream nodes. Public
        # output is separately redacted in the store; raw output remains local
        # and owner-only so a resumed DAG has the same dataflow.
        for node_id in order:
            row = records[node_id]
            if row["status"] == STEP_SUCCEEDED:
                node = graph.get_node(node_id)
                outputs[node_id] = row["raw_output"]
                tainted_outputs[node_id] = bool(row["tainted"])
                executed[node_id] = True
                all_steps.append(self._step_from_record(row))
            elif row["status"] == STEP_BLOCKED:
                executed[node_id] = False
                all_steps.append(self._step_from_record(row))
                blocked_nodes.append(node_id)
            elif row["status"] == STEP_CANCELLED:
                executed[node_id] = False
                all_steps.append(self._step_from_record(row))

        pending = [
            node_id
            for node_id in order
            if records[node_id]["status"]
            not in {STEP_SUCCEEDED, STEP_BLOCKED, STEP_CANCELLED}
        ]

        while pending:
            if self._state_store.is_cancelled(run_id):
                cancelled = True
                fresh = {
                    row["node_id"]: row
                    for row in self._state_store.get_steps(run_id)
                }
                known_ids = {step.node_id for step in all_steps}
                for node_id in pending:
                    row = fresh.get(node_id)
                    if (
                        row is not None
                        and row["status"] == STEP_CANCELLED
                        and node_id not in known_ids
                    ):
                        all_steps.append(self._step_from_record(row))
                        executed[node_id] = False
                pending = []
                break
            ready = [
                node_id
                for node_id in pending
                if all(parent in executed for parent in graph.predecessors(node_id))
            ]
            if not ready:
                # A validated DAG cannot deadlock. If it somehow does, report
                # the remaining nodes as blocked rather than spin forever.
                for node_id in pending:
                    all_steps.append(
                        WorkflowStepResult(
                            node_id=node_id,
                            success=False,
                            blocked=True,
                            output="Blocked: unresolved dependency",
                            error="unresolved dependency",
                        )
                    )
                    blocked_nodes.append(node_id)
                    needs_attention.append(
                        f"node {node_id} blocked: unresolved dependency"
                    )
                    executed[node_id] = False
                    self._state_store.transition_step(
                        run_id,
                        node_id,
                        STEP_BLOCKED,
                        error="unresolved dependency",
                        output="Blocked: unresolved dependency",
                    )
                pending = []
                break

            blocked = [
                node_id
                for node_id in ready
                if any(
                    executed[parent] is False for parent in graph.predecessors(node_id)
                )
            ]
            for node_id in blocked:
                broken = sorted(
                    parent
                    for parent in graph.predecessors(node_id)
                    if executed.get(parent) is False
                )
                reason = "dependency failed: " + ", ".join(broken)
                node = graph.get_node(node_id)
                all_steps.append(
                    WorkflowStepResult(
                        node_id=node_id,
                        success=False,
                        blocked=True,
                        output=f"Blocked: {reason}",
                        error=reason,
                    )
                )
                blocked_nodes.append(node_id)
                needs_attention.append(f"node {node_id} blocked: {reason}")
                self._record_blocked(node, reason, position[node_id], run_id, project)
                executed[node_id] = False
                self._state_store.transition_step(
                    run_id,
                    node_id,
                    STEP_BLOCKED,
                    error=reason,
                    output=f"Blocked: {reason}",
                )
                pending.remove(node_id)

            runnable = [node_id for node_id in ready if node_id not in blocked]
            if not runnable:
                continue
            for node_id, step in self._run_nodes(
                runnable,
                outputs,
                tainted_outputs,
                ctx,
                system,
                graph,
                run_id=run_id,
                state_store=self._state_store,
            ):
                all_steps.append(step)
                executed[node_id] = bool(step.success)
                node = graph.get_node(node_id)
                if node is not None:
                    self._store_step_output(
                        node,
                        step,
                        outputs,
                        tainted_outputs,
                        graph,
                    )
                if step.blocked:
                    blocked_nodes.append(node_id)
                    needs_attention.append(
                        f"node {node_id} blocked: {step.error or step.output}"
                    )
                elif not step.success:
                    success = False
                    reason = step.error or step.output or "node did not succeed"
                    needs_attention.append(f"node {node_id} failed: {reason}")
            pending = [node_id for node_id in pending if node_id not in executed]

        if blocked_nodes:
            needs_attention.extend(
                f"node {node_id} blocked" for node_id in blocked_nodes
            )

        if self._state_store.is_cancelled(run_id):
            cancelled = True
        if cancelled:
            known_ids = {step.node_id for step in all_steps}
            for row in self._state_store.get_steps(run_id):
                if row["status"] == STEP_CANCELLED and row["node_id"] not in known_ids:
                    all_steps.append(self._step_from_record(row))
            if not any("cancel" in note.lower() for note in needs_attention):
                needs_attention.append("run cancelled; remaining steps were not executed")

        success = (not cancelled) and all(
            step.success and not step.blocked for step in all_steps
        )

        all_steps.sort(key=lambda step: position.get(step.node_id, 0))
        total = time.time() - t0
        # Final output is the output of the last node that actually produced
        # one. A blocked tail must not become the pipeline's result.
        final_output = next(
            (step.output for step in reversed(all_steps) if not step.blocked),
            "",
        )
        action_steps = []
        for step in all_steps:
            node = graph.get_node(step.node_id)
            if node and node.node_type in {
                NodeType.TOOL,
                NodeType.AGENT,
                NodeType.LOOP,
            }:
                action_steps.append(step)
        verification_status = self._aggregate_verification_status(
            [step.verification_status for step in action_steps]
        )
        if not success and verification_status == VerificationStatus.VERIFIED:
            verification_status = VerificationStatus.NOT_VERIFIED

        if self._bus:
            self._bus.publish(
                EventType.WORKFLOW_END,
                {
                    "workflow": graph.name,
                    "success": success,
                    "verification_status": verification_status.value,
                    "duration": total,
                    "blocked_nodes": list(blocked_nodes),
                },
            )

        states = self._state_store.get_steps(run_id)
        if cancelled or self._state_store.is_cancelled(run_id):
            success = False
            run_status = RUN_CANCELLED
            if not any("cancel" in note.lower() for note in needs_attention):
                needs_attention.append(
                    "run cancelled; remaining steps were not executed"
                )
        elif any(row["status"] == STEP_NEEDS_REVIEW for row in states):
            run_status = RUN_NEEDS_REVIEW
        elif success:
            run_status = RUN_SUCCEEDED
        elif blocked_nodes:
            run_status = RUN_BLOCKED
        else:
            run_status = RUN_FAILED
        if run_status != RUN_CANCELLED:
            self._state_store.transition_run(run_id, run_status, event="run_completed")

        return WorkflowResult(
            workflow_name=graph.name,
            success=success,
            steps=all_steps,
            final_output=final_output,
            total_duration_seconds=total,
            verification_status=verification_status,
            blocked_nodes=list(blocked_nodes),
            needs_attention=list(needs_attention),
            task_id=run_id,
        )

    @staticmethod
    def _step_from_record(row: dict[str, Any]) -> WorkflowStepResult:
        """Rebuild the public result from a durable step row."""
        try:
            verification = VerificationStatus(row["verification_status"])
        except ValueError:
            verification = VerificationStatus.NOT_VERIFIED
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
            raw_tools = json.loads(row["tool_results_json"] or "[]")
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(
                f"Saved result for step {row['node_id']} is corrupt: {exc}"
            ) from exc
        tools = []
        for raw in raw_tools:
            try:
                tools.append(
                    WorkflowToolResult(
                        tool_name=str(raw.get("tool_name", "unknown")),
                        success=bool(raw.get("success", False)),
                        verification_status=VerificationStatus(
                            raw.get("verification_status", "not_verified")
                        ),
                        verifier=str(raw.get("verifier", "")),
                        evidence=dict(raw.get("evidence", {})),
                    )
                )
            except (AttributeError, TypeError, ValueError):
                tools.append(WorkflowToolResult(tool_name="unknown", success=False))
        return WorkflowStepResult(
            node_id=row["node_id"],
            success=row["status"] == STEP_SUCCEEDED,
            output=row["output_text"],
            duration_seconds=float(row["duration_seconds"] or 0.0),
            metadata=metadata if isinstance(metadata, dict) else {},
            verification_status=verification,
            tool_results=tools,
            blocked=row["status"] == STEP_BLOCKED,
            cancelled=row["status"] == STEP_CANCELLED,
            error=row["error"] or "",
            attempts=int(row["attempts"] or 0),
        )

    def _run_nodes(
        self,
        node_ids: List[str],
        outputs: Dict[str, str],
        tainted_outputs: Dict[str, bool],
        ctx: Dict[str, Any],
        system: Any,
        graph: WorkflowGraph,
        *,
        run_id: str,
        state_store: WorkflowRunStore,
    ) -> List[Tuple[str, WorkflowStepResult]]:
        """Execute the ready nodes, concurrently when more than one is ready.

        Each concurrent node gets a snapshot of the outputs as they stood when
        the group started, so it cannot observe a sibling's half-written result.
        Results are returned in pipeline order regardless of completion order.
        """
        nodes = [(node_id, graph.get_node(node_id)) for node_id in node_ids]

        def execute(
            node: WorkflowNode, node_outputs: Dict[str, str], node_ctx: Dict[str, Any]
        ) -> WorkflowStepResult:
            def persist(step: WorkflowStepResult) -> None:
                taint_copy = dict(tainted_outputs)
                public = copy.deepcopy(step)
                self._store_step_output(
                    node, public, dict(node_outputs), taint_copy, graph
                )
                status = STEP_SUCCEEDED if step.success else STEP_FAILED
                if step.verification_status == VerificationStatus.VERIFICATION_FAILED:
                    status = STEP_VERIFICATION_FAILED
                safe_tools = [
                    {
                        "tool_name": item.tool_name,
                        "success": item.success,
                        "verification_status": item.verification_status.value,
                        "verifier": item.verifier,
                        "evidence": item.evidence,
                    }
                    for item in step.tool_results
                ]
                state_store.persist_step_result(
                    run_id,
                    node.id,
                    status=status,
                    success=step.success,
                    output=public.output,
                    raw_output=step.output,
                    tainted=taint_copy.get(node.id, False),
                    duration_seconds=step.duration_seconds,
                    verification_status=step.verification_status.value,
                    metadata=json.loads(canonical_json(step.metadata)),
                    tool_results=safe_tools,
                    error=step.error,
                )

            return self._execute_node(
                node,
                node_outputs,
                node_ctx,
                system,
                graph,
                on_attempt=lambda: state_store.start_attempt(
                    run_id,
                    node.id,
                    input_text=self._get_node_input(node, node_outputs, graph),
                ),
                on_result=persist,
            )

        if len(nodes) <= 1 or self._max_parallel <= 1:
            return [
                (
                    node_id,
                    execute(node, dict(outputs), dict(ctx)),
                )
                for node_id, node in nodes
            ]

        completed: Dict[str, WorkflowStepResult] = {}
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(len(nodes), self._max_parallel),
        ) as pool:
            futures = {
                pool.submit(
                    execute,
                    node,
                    dict(outputs),
                    dict(ctx),
                ): node_id
                for node_id, node in nodes
            }
            for future in concurrent.futures.as_completed(futures):
                node_id = futures[future]
                try:
                    completed[node_id] = future.result(
                        timeout=self._default_node_timeout,
                    )
                except Exception as exc:
                    completed[node_id] = WorkflowStepResult(
                        node_id=node_id,
                        success=False,
                        output=f"Node execution error: {exc}",
                        error=str(exc),
                    )
        return [(node_id, completed[node_id]) for node_id, _node in nodes]

    @staticmethod
    def _record_blocked(
        node: Optional[WorkflowNode],
        reason: str,
        index: int,
        task_id: str,
        project: str,
    ) -> None:
        """Record work that never ran, so a partial pipeline is visible.

        A blocked node has no tool call to mint a receipt, so without this the
        receipt list would simply be shorter and look complete.
        """
        try:
            from openjarvis.core.execution import blocked_receipt, record_receipt

            record_receipt(
                blocked_receipt(
                    step_index=index,
                    reason=f"node {getattr(node, 'id', index)}: {reason}",
                    agent=getattr(node, "agent", "") or "",
                    project=project,
                    task_id=task_id,
                )
            )
        except Exception:  # noqa: BLE001 - instrumentation must not fail a run
            logger.debug("Could not record blocked workflow node", exc_info=True)

    @staticmethod
    def _store_step_output(
        node: WorkflowNode,
        step: WorkflowStepResult,
        outputs: Dict[str, str],
        tainted_outputs: Dict[str, bool],
        graph: WorkflowGraph,
    ) -> None:
        """Keep raw values for chaining and redact tool-derived public output."""
        outputs[node.id] = step.output

        if node.node_type == NodeType.TOOL or step.tool_results:
            tainted = True
        elif node.node_type in {NodeType.AGENT, NodeType.LOOP}:
            tainted = any(
                tainted_outputs.get(parent, False)
                for parent in graph.predecessors(node.id)
            )
        elif node.node_type in {NodeType.CONDITION, NodeType.TRANSFORM}:
            # These nodes can inspect the accumulated outputs map.
            tainted = any(tainted_outputs.values())
        else:
            tainted = False

        tainted_outputs[node.id] = tainted
        if tainted:
            step.output = _WITHHELD_TOOL_OUTPUT

    def _execute_node(
        self,
        node: WorkflowNode,
        outputs: Dict[str, str],
        ctx: Dict[str, Any],
        system: Any,
        graph: WorkflowGraph,
        *,
        on_attempt: Optional[Callable[[], None]] = None,
        on_result: Optional[Callable[[WorkflowStepResult], None]] = None,
    ) -> WorkflowStepResult:
        """Execute a single workflow node, honouring its opt-in retries.

        Retries are off unless ``node.config["retries"]`` says otherwise: a
        failed tool may already have had a partial effect, so only the node's
        author can decide that repeating it is safe.
        """
        if self._bus:
            self._bus.publish(
                EventType.WORKFLOW_NODE_START,
                {"node": node.id, "type": node.node_type.value},
            )

        attempts_allowed = 1 + self._retry_count(node)
        t0 = time.time()
        attempts = 0
        result = WorkflowStepResult(
            node_id=node.id,
            success=False,
            output="node did not run",
        )
        while attempts < attempts_allowed:
            attempts += 1
            if on_attempt is not None:
                on_attempt()
            result = self._dispatch_node(node, outputs, ctx, system, graph)
            if result.success:
                break
            if attempts < attempts_allowed:
                delay = self._retry_delay(node)
                if delay:
                    time.sleep(delay)

        result.duration_seconds = time.time() - t0
        result.attempts = attempts
        result.metadata.setdefault("attempts", attempts)
        if attempts > 1:
            result.metadata["retried"] = True

        if self._bus:
            self._bus.publish(
                EventType.WORKFLOW_NODE_END,
                {
                    "node": node.id,
                    "success": result.success,
                    "verification_status": result.verification_status.value,
                    "duration": result.duration_seconds,
                    "attempts": attempts,
                },
            )

        if on_result is not None:
            on_result(result)

        return result

    @staticmethod
    def _retry_count(node: WorkflowNode) -> int:
        try:
            value = int(node.config.get("retries", 0) or 0)
        except (TypeError, ValueError):
            return 0
        return max(0, min(value, 5))

    @staticmethod
    def _retry_delay(node: WorkflowNode) -> float:
        try:
            value = float(node.config.get("retry_delay_seconds", 0) or 0)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(value, 5.0))

    def _dispatch_node(
        self,
        node: WorkflowNode,
        outputs: Dict[str, str],
        ctx: Dict[str, Any],
        system: Any,
        graph: WorkflowGraph,
    ) -> WorkflowStepResult:
        try:
            if node.node_type == NodeType.AGENT:
                return self._run_agent_node(node, outputs, system, graph)
            if node.node_type == NodeType.TOOL:
                return self._run_tool_node(node, outputs, system)
            if node.node_type == NodeType.CONDITION:
                return self._run_condition_node(node, outputs)
            if node.node_type == NodeType.TRANSFORM:
                return self._run_transform_node(node, outputs)
            if node.node_type == NodeType.LOOP:
                return self._run_loop_node(node, outputs, system, graph)
            return WorkflowStepResult(
                node_id=node.id,
                success=False,
                output=f"Unknown node type: {node.node_type}",
                error=f"unknown node type: {node.node_type}",
            )
        except Exception as exc:
            return WorkflowStepResult(
                node_id=node.id,
                success=False,
                output=f"Node error: {exc}",
                error=str(exc),
            )

    def _get_node_input(
        self,
        node: WorkflowNode,
        outputs: Dict[str, str],
        graph: WorkflowGraph,
    ) -> str:
        """Get input for a node from predecessor outputs."""
        preds = graph.predecessors(node.id)
        if preds:
            parts = [outputs.get(p, "") for p in preds if outputs.get(p)]
            return "\n\n".join(parts) if parts else outputs.get("_input", "")
        return outputs.get("_input", "")

    def _run_agent_node(
        self,
        node: WorkflowNode,
        outputs: Dict[str, str],
        system: Any,
        graph: WorkflowGraph,
    ) -> WorkflowStepResult:
        """Execute an agent node."""
        input_text = self._get_node_input(node, outputs, graph)
        if system is None:
            return WorkflowStepResult(
                node_id=node.id,
                success=False,
                output="No system available for agent execution.",
            )
        try:
            result = system.ask(
                input_text,
                agent=node.agent or None,
                tools=node.tools or None,
            )
            tool_results, results_valid = self._agent_tool_results(
                result.get("tool_results", [])
            )
            return WorkflowStepResult(
                node_id=node.id,
                success=(
                    results_valid
                    and all(tool_result.success for tool_result in tool_results)
                    and result.get("error") is not True
                ),
                output=result.get("content", ""),
                verification_status=self._aggregate_verification_status(
                    [tool_result.verification_status for tool_result in tool_results]
                ),
                tool_results=tool_results,
            )
        except Exception as exc:
            return WorkflowStepResult(
                node_id=node.id,
                success=False,
                output=f"Agent error: {exc}",
            )

    def _run_tool_node(
        self,
        node: WorkflowNode,
        outputs: Dict[str, str],
        system: Any,
    ) -> WorkflowStepResult:
        """Execute a tool node."""
        tool_name = node.config.get("tool_name", "")
        tool_args = node.config.get("tool_args", "{}")
        if system and system.tool_executor:
            tc = ToolCall(id=f"wf_{node.id}", name=tool_name, arguments=tool_args)
            tr = system.tool_executor.execute(tc)
            workflow_tool_result = self._workflow_tool_result(tr)
            output = (
                tr.content
                if isinstance(tr, ToolResult) and isinstance(tr.content, str)
                else ""
            )
            return WorkflowStepResult(
                node_id=node.id,
                success=workflow_tool_result.success,
                output=output,
                verification_status=workflow_tool_result.verification_status,
                tool_results=[workflow_tool_result],
            )
        return WorkflowStepResult(
            node_id=node.id,
            success=False,
            output="No tool executor available.",
        )

    def _run_condition_node(
        self,
        node: WorkflowNode,
        outputs: Dict[str, str],
    ) -> WorkflowStepResult:
        """Evaluate a condition expression against outputs."""
        expr = node.condition_expr
        if not expr:
            return WorkflowStepResult(
                node_id=node.id,
                success=True,
                output="true",
            )
        # Simple expression evaluation — check if key exists and is truthy.
        # A bare eval() (even with empty __builtins__) is escapable via
        # attribute/subclass walks and allows unbounded-CPU expressions like
        # (9**9)**9. Use the shared allowlist AST interpreter instead: it has
        # no attribute access, no dunder names, and no reachable callables
        # beyond a fixed set of safe builtins, so escape vectors are
        # unreachable by construction. Anything it cannot evaluate raises and
        # is treated as a false condition (unchanged fail-safe behavior).
        from openjarvis.tools.templates.loader import safe_eval_expr

        try:
            result = str(safe_eval_expr(expr, {"outputs": outputs}))
        except Exception:
            result = "false"
        return WorkflowStepResult(
            node_id=node.id,
            success=True,
            output=result,
        )

    def _run_transform_node(
        self,
        node: WorkflowNode,
        outputs: Dict[str, str],
    ) -> WorkflowStepResult:
        """Apply a text transformation."""
        expr = node.transform_expr
        preds = [outputs.get(p, "") for p in outputs if p != "_input"]
        combined = "\n\n".join(preds) if preds else ""
        if expr == "concatenate":
            return WorkflowStepResult(node_id=node.id, output=combined)
        if expr == "first_line":
            return WorkflowStepResult(
                node_id=node.id,
                output=combined.split("\n")[0] if combined else "",
            )
        return WorkflowStepResult(node_id=node.id, output=combined)

    def _run_loop_node(
        self,
        node: WorkflowNode,
        outputs: Dict[str, str],
        system: Any,
        graph: WorkflowGraph,
    ) -> WorkflowStepResult:
        """Execute a loop node (re-runs agent until condition or max iterations)."""
        input_text = self._get_node_input(node, outputs, graph)
        max_iter = node.max_iterations
        last_output = input_text
        tool_results: List[WorkflowToolResult] = []
        success = True
        for i in range(max_iter):
            if system:
                result = system.ask(last_output, agent=node.agent or None)
                last_output = result.get("content", "")
                iteration_results, results_valid = self._agent_tool_results(
                    result.get("tool_results", [])
                )
                tool_results.extend(iteration_results)
                if (
                    not results_valid
                    or any(not tool_result.success for tool_result in iteration_results)
                    or result.get("error") is True
                ):
                    success = False
                    break
                # Check if loop should terminate
                if (
                    node.condition_expr
                    and node.condition_expr.lower() in last_output.lower()
                ):
                    break
            else:
                break
        return WorkflowStepResult(
            node_id=node.id,
            success=success,
            output=last_output,
            metadata={"iterations": i + 1},
            verification_status=self._aggregate_verification_status(
                [tool_result.verification_status for tool_result in tool_results]
            ),
            tool_results=tool_results,
        )

    @staticmethod
    def _aggregate_verification_status(
        statuses: List[VerificationStatus],
    ) -> VerificationStatus:
        if any(status == VerificationStatus.VERIFICATION_FAILED for status in statuses):
            return VerificationStatus.VERIFICATION_FAILED
        if statuses and all(
            status == VerificationStatus.VERIFIED for status in statuses
        ):
            return VerificationStatus.VERIFIED
        return VerificationStatus.NOT_VERIFIED

    @staticmethod
    def _workflow_tool_result(result: ToolResult) -> WorkflowToolResult:
        if not isinstance(result, ToolResult):
            return WorkflowToolResult(tool_name="unknown", success=False)
        tool_name = result.tool_name
        execution_success = result.success is True
        # Resolve against the executor-minted receipt so a hand-built
        # ToolResult cannot inject a verified workflow step.
        verification = resolve_tool_result_verification(result)

        return WorkflowToolResult(
            tool_name=(
                tool_name if isinstance(tool_name, str) and tool_name else "unknown"
            ),
            success=execution_success,
            verification_status=verification.status,
            verifier=verification.verifier,
            evidence=dict(verification.evidence),
        )

    @classmethod
    def _agent_tool_results(
        cls,
        results: Any,
    ) -> tuple[List[WorkflowToolResult], bool]:
        if results is None:
            return [], True
        if not isinstance(results, list):
            return [WorkflowToolResult(tool_name="unknown", success=False)], False

        workflow_results: List[WorkflowToolResult] = []
        all_results_valid = True
        for result in results:
            if not isinstance(result, dict):
                workflow_results.append(
                    WorkflowToolResult(tool_name="unknown", success=False)
                )
                all_results_valid = False
                continue

            tool_name = result.get("tool_name")
            success = result.get("success")
            raw_verification = result.get("verification")

            valid_result = (
                isinstance(tool_name, str) and bool(tool_name) and type(success) is bool
            )
            if not valid_result:
                tool_name = (
                    tool_name if isinstance(tool_name, str) and tool_name else "unknown"
                )
                success = False
                all_results_valid = False

            normalized = ToolResult(
                tool_name=tool_name,
                content="",
                success=success,
                verification=raw_verification,
                verification_receipt=result.get("_verification_receipt"),
            )
            workflow_results.append(cls._workflow_tool_result(normalized))

        return workflow_results, all_results_valid


__all__ = ["WorkflowEngine"]
