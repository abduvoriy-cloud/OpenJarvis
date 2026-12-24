"""Task planning, approval and verified execution service.

This module owns the Mission 11 lifecycle.  It never bypasses ``ToolExecutor``:
every real action is dispatched through an executor with confirmation
enforcement left on, and an explicit high-risk approval is redeemed through a
process-local ``ConfirmationBroker`` record bound to the same tool and
arguments.  Planning and approval only write durable task state; only
``run_task`` starts actions.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import time
import uuid
from typing import Any, Mapping, Sequence

from openjarvis.core.execution import (
    EXECUTION_BLOCKED,
    EXECUTION_FAILED,
    EXECUTION_SUCCEEDED,
    VERIFICATION_FAILED,
    VERIFICATION_NOT_VERIFIED,
    VERIFICATION_VERIFIED,
    OperationContext,
    build_operation_receipt,
    operation_context,
)
from openjarvis.core.types import ToolCall, ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import resolve_tool_result_verification
from openjarvis.security.confirmation import (
    RISK_CONSEQUENTIAL,
    ConfirmationBroker,
    confirmation_binding,
    confirmation_target,
    current_broker,
)
from openjarvis.tasks.models import (
    ACTION_RUNNABLE_STATES,
    ActionStatus,
    TASK_TERMINAL_STATES,
    TaskState,
)
from openjarvis.tasks.planner import PlanValidationError, TaskPlan, TaskPlanner
from openjarvis.tasks.store import TaskStore
from openjarvis.tools._stubs import BaseTool, ToolExecutor

logger = logging.getLogger(__name__)

_FAILED_DEPENDENCY_STATUSES = frozenset(
    {
        ActionStatus.FAILED.value,
        ActionStatus.VERIFICATION_FAILED.value,
        ActionStatus.BLOCKED.value,
        ActionStatus.REJECTED.value,
        ActionStatus.CANCELLED.value,
    }
)
_TERMINAL_ACTION_VALUES = frozenset(status.value for status in ActionStatus) - {
    ActionStatus.PENDING.value,
    ActionStatus.AWAITING_APPROVAL.value,
    ActionStatus.APPROVED.value,
    ActionStatus.EXECUTING.value,
}


class TaskStateError(RuntimeError):
    """The requested task transition is not legal in its current state."""


class TaskNotFoundError(LookupError):
    """No task exists with the requested identifier."""


def build_default_tools(allowed_dirs: Sequence[str] | None = None) -> list[BaseTool]:
    """Build the real local tools used by the task CLI.

    This is intentionally a small, deterministic set.  It includes read and
    bounded write tools plus reminders, and leaves dispatch to the existing
    ``ToolExecutor``.  Shell, browser, desktop, channel and MCP tools are not
    auto-enabled by this workflow.
    """
    from openjarvis.tools._paths import validate_allowed_dirs
    from openjarvis.tools.apply_patch import ApplyPatchTool
    from openjarvis.tools.calculator import CalculatorTool
    from openjarvis.tools.file_read import FileReadTool
    from openjarvis.tools.file_write import FileWriteTool
    from openjarvis.tools.reminder_tools import (
        ReminderCancelTool,
        ReminderCreateTool,
        ReminderDueTool,
        ReminderListTool,
    )
    from openjarvis.tools.think import ThinkTool
    from openjarvis.tools.workspace_analyze import WorkspaceAnalyzeTool
    from openjarvis.tools.workspace_list import WorkspaceListTool
    from openjarvis.tools.workspace_read import WorkspaceReadTool
    from openjarvis.tools.workspace_search import WorkspaceSearchTool

    dirs = validate_allowed_dirs(list(allowed_dirs or []))
    return [
        CalculatorTool(),
        ThinkTool(),
        FileReadTool(allowed_dirs=dirs),
        FileWriteTool(allowed_dirs=dirs),
        ApplyPatchTool(allowed_dirs=dirs),
        WorkspaceListTool(allowed_dirs=dirs),
        WorkspaceSearchTool(allowed_dirs=dirs),
        WorkspaceReadTool(allowed_dirs=dirs),
        WorkspaceAnalyzeTool(allowed_dirs=dirs),
        ReminderCreateTool(),
        ReminderListTool(),
        ReminderCancelTool(),
        ReminderDueTool(),
    ]


def _status_counts(actions: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for action in actions:
        status = str(action.get("status") or "")
        counts[status] = counts.get(status, 0) + 1
    return counts


def _aggregate_verification(actions: Sequence[Mapping[str, Any]]) -> str:
    if not actions:
        return VERIFICATION_NOT_VERIFIED
    values = [str(action.get("verification_status") or VERIFICATION_NOT_VERIFIED) for action in actions]
    if VERIFICATION_FAILED in values:
        return VERIFICATION_FAILED
    if all(
        action.get("status") == ActionStatus.SUCCEEDED.value
        and action.get("verification_status") == VERIFICATION_VERIFIED
        for action in actions
    ):
        return VERIFICATION_VERIFIED
    return VERIFICATION_NOT_VERIFIED


class TaskService:
    """Orchestrate one durable task lifecycle over existing tools and receipts."""

    def __init__(
        self,
        *,
        store: TaskStore | None = None,
        tools: Sequence[BaseTool] | None = None,
        executor: ToolExecutor | None = None,
        confirmation_broker: ConfirmationBroker | None = None,
        max_workers: int = 4,
        planner: TaskPlanner | None = None,
        project: str = "",
        stale_seconds: float = 60.0,
        auto_recover: bool = True,
        context_engine: Any = None,
    ) -> None:
        self.store = store or TaskStore()
        #: Optional Mission 12 context engine.  When supplied, planning can
        #: reference authoritative context and a verified COMPLETED task writes
        #: one verified-system progress record (idempotent by task id).
        self.context_engine = context_engine
        self._tools = list(tools) if tools is not None else None
        if self._tools is None and executor is not None:
            hidden = getattr(executor, "_tools", None)
            if isinstance(hidden, Mapping):
                self._tools = list(hidden.values())
        if self._tools is None:
            self._tools = build_default_tools()
        self._tool_map = {tool.spec.name: tool for tool in self._tools}
        self._planner = planner or TaskPlanner()
        self.max_workers = max(1, min(int(max_workers), 8))
        self.project = str(project or "")
        self.stale_seconds = float(stale_seconds)

        if executor is None:
            broker = confirmation_broker or ConfirmationBroker()
            self.executor = ToolExecutor(
                self._tools,
                interactive=False,
                enforce_confirmation=True,
                confirmation_broker=broker,
                agent_id="task-runtime",
            )
            self.confirmation_broker = broker
        else:
            self.executor = executor
            if confirmation_broker is not None:
                self.confirmation_broker = confirmation_broker
            else:
                existing = getattr(executor, "_confirmation_broker", None)
                self.confirmation_broker = existing if existing is not None else current_broker()

        self._pid = os.getpid()
        if auto_recover:
            try:
                self.store.recover_interrupted(stale_seconds=self.stale_seconds)
            except Exception:
                logger.debug("Task recovery check failed", exc_info=True)

    # -- reads -------------------------------------------------------------
    def _bundle(self, task_id: str) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(f"task not found: {task_id}")
        actions = self.store.get_actions(task_id)
        formatted_actions: list[dict[str, Any]] = []
        pending_approvals: list[dict[str, Any]] = []
        for action in actions:
            item = dict(action)
            item["approval"] = {
                "required": bool(action.get("requires_approval")),
                "status": action.get("approval_status"),
                "approval_id": action.get("approval_id") or "",
                "decided_at": action.get("approved_at") or 0,
                "approved_by": action.get("approved_by") or "",
                "reason": action.get("approval_reason") or "",
                "binding": action.get("approval_binding") or "",
                "tool": action.get("tool"),
                "target": confirmation_target(action.get("arguments")),
            }
            formatted_actions.append(item)
            if action.get("approval_status") == "pending":
                pending_approvals.append(
                    {
                        "action_id": action["action_id"],
                        "tool": action["tool"],
                        "description": action["description"],
                        "arguments": action["arguments"],
                        "target": confirmation_target(action.get("arguments")),
                        "risk": action["risk"],
                        "risk_reason": action["risk_reason"],
                        "binding": action["binding"],
                    }
                )
        result = dict(task)
        result["is_terminal"] = task["state"] in {s.value for s in TASK_TERMINAL_STATES}
        result["requires_approval"] = bool(pending_approvals)
        result["pending_approvals"] = pending_approvals
        plan_payload = task.get("plan") if isinstance(task.get("plan"), Mapping) else {}
        result["context_refs"] = [
            dict(ref)
            for ref in (plan_payload.get("context_refs") or [])
            if isinstance(ref, Mapping)
        ]
        result["context_summary"] = [
            str(item) for item in (plan_payload.get("context_summary") or [])
        ]
        result["actions"] = formatted_actions
        result["receipts"] = self.store.get_receipts(task_id)
        result["events"] = self.store.get_events(task_id)
        if not result.get("summary"):
            counts = _status_counts(actions)
            result["summary"] = {
                "actions_total": len(actions),
                "counts": counts,
                "succeeded": counts.get(ActionStatus.SUCCEEDED.value, 0),
                "failed": sum(
                    counts.get(status, 0)
                    for status in (
                        ActionStatus.FAILED.value,
                        ActionStatus.VERIFICATION_FAILED.value,
                        ActionStatus.BLOCKED.value,
                        ActionStatus.REJECTED.value,
                    )
                ),
                "cancelled": counts.get(ActionStatus.CANCELLED.value, 0),
                "pending": counts.get(ActionStatus.PENDING.value, 0)
                + counts.get(ActionStatus.AWAITING_APPROVAL.value, 0)
                + counts.get(ActionStatus.APPROVED.value, 0)
                + counts.get(ActionStatus.EXECUTING.value, 0),
                "verification_status": _aggregate_verification(actions),
            }
        return result

    def get_task(self, task_id: str) -> dict[str, Any]:
        return self._bundle(task_id)

    def list_tasks(self, *, status: str = "", limit: int = 50) -> list[dict[str, Any]]:
        return [self._bundle(row["task_id"]) for row in self.store.list_tasks(status=status, limit=limit)]

    def get_receipt(
        self, *, task_id: str = "", action_id: str = "", operation_id: str = ""
    ) -> dict[str, Any]:
        if operation_id:
            receipt = self.store.get_receipt_by_operation(operation_id)
            if receipt is None:
                raise LookupError(f"receipt not found: {operation_id}")
            return receipt
        if task_id and action_id:
            receipt = self.store.get_receipt_for_action(task_id, action_id)
            if receipt is None:
                raise LookupError(f"receipt not found for task {task_id} action {action_id}")
            return receipt
        if task_id:
            receipts = self.store.get_receipts(task_id)
            if not receipts:
                raise LookupError(f"no receipts for task: {task_id}")
            return receipts[-1]
        raise ValueError("provide --operation, --action with a task, or a task id")

    # -- planning and approval --------------------------------------------
    def plan(
        self,
        goal: str,
        *,
        plan_data: Any = None,
        task_id: str | None = None,
        project: str | None = None,
        context: Any = None,
    ) -> dict[str, Any]:
        """Create and persist a plan; this method never executes an action."""
        task_id = str(task_id or f"task_{uuid.uuid4().hex}")
        goal_text = str(goal or "").strip()
        if not goal_text and isinstance(plan_data, Mapping):
            goal_text = str(plan_data.get("goal") or "").strip()
        effective_project = project if project is not None else self.project
        effective_context = context if context is not None else self.context_engine
        self.store.create_task(
            task_id=task_id,
            goal=goal_text,
            project=effective_project,
        )
        self.store.transition(
            task_id,
            from_state=TaskState.REQUEST_RECEIVED,
            to_state=TaskState.UNDERSTANDING,
            event="understanding_started",
        )
        try:
            plan: TaskPlan = self._planner.plan(
                goal_text,
                plan_data=plan_data,
                tools=self._tool_map,
                project=str(effective_project or ""),
                context=effective_context,
            )
            self.store.save_plan(task_id, plan)
            self.store.transition(
                task_id,
                from_state=TaskState.UNDERSTANDING,
                to_state=TaskState.PLAN_CREATED,
                event="plan_created",
                detail={
                    "planner": plan.planner,
                    "plan_hash": plan.plan_hash,
                    "action_count": len(plan.actions),
                    "context_ref_count": len(plan.context_refs),
                },
            )
            pending = self.store.remaining_pending_approvals(task_id)
            if pending:
                self.store.transition(
                    task_id,
                    from_state=TaskState.PLAN_CREATED,
                    to_state=TaskState.APPROVAL_REQUIRED,
                    event="approval_required",
                    detail={"pending_actions": pending},
                )
            else:
                self.store.transition(
                    task_id,
                    from_state=TaskState.PLAN_CREATED,
                    to_state=TaskState.APPROVED,
                    event="approved_without_approval",
                    detail={
                        "automatic": True,
                        "reason": "no proposed action requires approval",
                        "plan_hash": plan.plan_hash,
                    },
                )
        except PlanValidationError as exc:
            summary = {
                "actions_total": 0,
                "error": str(exc)[:1000],
                "verification_status": VERIFICATION_NOT_VERIFIED,
            }
            self.store.finish_task(
                task_id,
                from_state=TaskState.UNDERSTANDING,
                to_state=TaskState.FAILED,
                event="planning_failed",
                summary=summary,
                failure_reason=f"Plan validation failed: {exc}",
            )
            setattr(exc, "task_id", task_id)
            raise
        return self._bundle(task_id)

    def approve(
        self,
        task_id: str,
        *,
        action_id: str | None = None,
        approved: bool = True,
        reason: str = "",
        approver: str = "operator",
    ) -> dict[str, Any]:
        """Record one explicit decision for one exact action."""
        task = self.store.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(f"task not found: {task_id}")
        pending = self.store.remaining_pending_approvals(task_id)
        if not pending:
            if task["state"] in {s.value for s in TASK_TERMINAL_STATES}:
                raise TaskStateError(
                    f"task {task_id} is already {task['state']}; no approval can be changed"
                )
            raise TaskStateError(f"task {task_id} has no pending approvals")
        if action_id is None:
            if len(pending) != 1:
                raise TaskStateError(
                    "task has multiple pending approvals; specify --action with one of: "
                    + ", ".join(pending)
                )
            action_id = pending[0]
        action = self.store.get_action(task_id, action_id)
        if action is None:
            raise TaskStateError(f"action not found: {action_id}")
        if not action.get("requires_approval"):
            raise TaskStateError(f"action {action_id} does not require approval")
        expected_binding = confirmation_binding(action["tool"], action["arguments"])
        if expected_binding != action.get("binding"):
            raise TaskStateError(
                f"action {action_id} failed its immutable binding check; refusing approval"
            )
        approval_id = f"apr_{uuid.uuid4().hex}"
        code, _, _ = self.store.apply_approval_decision(
            task_id,
            action_id,
            approved=approved,
            approval_id=approval_id,
            reason=reason,
            approver=approver,
            expected_binding=expected_binding,
        )
        labels = {
            "not_found": f"task not found: {task_id}",
            "invalid_state": f"task {task_id} is not awaiting approval",
            "action_not_found": f"action not found: {action_id}",
            "not_required": f"action {action_id} does not require approval",
            "already_decided": f"action {action_id} was already decided",
            "binding_mismatch": f"action {action_id} binding does not match the stored plan",
        }
        if code != "ok":
            raise TaskStateError(labels.get(code, f"could not record approval: {code}"))

        remaining = self.store.remaining_pending_approvals(task_id)
        if not remaining:
            actions = self.store.get_actions(task_id)
            runnable = [
                a
                for a in actions
                if a["status"]
                in {ActionStatus.APPROVED.value, ActionStatus.PENDING.value}
            ]
            if runnable:
                self.store.transition(
                    task_id,
                    from_state=TaskState.APPROVAL_REQUIRED,
                    to_state=TaskState.APPROVED,
                    event="approvals_complete",
                    detail={
                        "approved": [
                            a["action_id"] for a in actions if a["approval_status"] == "approved"
                        ],
                        "rejected": [
                            a["action_id"] for a in actions if a["approval_status"] == "rejected"
                        ],
                    },
                )
            else:
                summary = {
                    "actions_total": len(actions),
                    "counts": _status_counts(actions),
                    "succeeded": 0,
                    "failed": len(actions),
                    "cancelled": 0,
                    "pending": 0,
                    "verification_status": VERIFICATION_NOT_VERIFIED,
                }
                self.store.finish_task(
                    task_id,
                    from_state=TaskState.APPROVAL_REQUIRED,
                    to_state=TaskState.FAILED,
                    event="approvals_rejected",
                    summary=summary,
                    failure_reason="All approval-required actions were rejected; nothing was executed.",
                )
        return self._bundle(task_id)

    def cancel(self, task_id: str, *, reason: str = "Cancelled by user") -> dict[str, Any]:
        code, _ = self.store.request_cancel(task_id, reason=reason)
        if code == "not_found":
            raise TaskNotFoundError(f"task not found: {task_id}")
        return self._bundle(task_id)

    # -- execution ---------------------------------------------------------
    def run_task(self, task_id: str, *, max_workers: int | None = None) -> dict[str, Any]:
        """Execute an APPROVED task once; duplicate/illegal runs are refused."""
        task = self.store.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(f"task not found: {task_id}")
        state = str(task["state"])
        if state in {s.value for s in TASK_TERMINAL_STATES}:
            raise TaskStateError(
                f"task {task_id} is already {state}; duplicate execution refused"
            )
        if state == TaskState.APPROVAL_REQUIRED.value:
            pending = self.store.remaining_pending_approvals(task_id)
            raise TaskStateError(
                f"task {task_id} is awaiting approval for: {', '.join(pending) or 'unknown'}"
            )
        if state != TaskState.APPROVED.value:
            raise TaskStateError(
                f"task {task_id} is {state}; only an APPROVED task can execute"
            )
        if not self.store.begin_execution(task_id, runner_pid=self._pid):
            current = self.store.get_task(task_id)
            current_state = current["state"] if current else "unknown"
            raise TaskStateError(
                f"task {task_id} could not be claimed for execution "
                f"(state={current_state}); duplicate execution refused"
            )
        return self._execute(task_id, max_workers=max_workers)

    def _propagate_blocked(self, task_id: str) -> None:
        while True:
            actions = self.store.get_actions(task_id)
            by_id = {a["action_id"]: a for a in actions}
            changed = False
            for action in actions:
                if action["status"] not in {
                    ActionStatus.APPROVED.value,
                    ActionStatus.PENDING.value,
                }:
                    continue
                bad = [
                    dep
                    for dep in action["depends_on"]
                    if by_id.get(dep, {}).get("status") in _FAILED_DEPENDENCY_STATUSES
                ]
                if bad and self.store.mark_action_blocked(
                    task_id,
                    action["action_id"],
                    error=f"dependency_failed: {', '.join(bad)}",
                ):
                    changed = True
            if not changed:
                return

    def _execute(self, task_id: str, *, max_workers: int | None = None) -> dict[str, Any]:
        workers = max(1, min(int(max_workers or self.max_workers), 8))
        futures: dict[concurrent.futures.Future[Any], tuple[str, dict[str, Any]]] = {}
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="jarvis-task"
        ) as pool:
            while True:
                self.store.heartbeat(task_id, runner_pid=self._pid)
                cancelled, cancel_reason = self.store.get_cancel_request(task_id)
                self._propagate_blocked(task_id)
                if cancelled:
                    self.store.cancel_unstarted_actions(
                        task_id, reason=cancel_reason or "Cancelled by user"
                    )
                else:
                    actions = self.store.get_actions(task_id)
                    by_id = {a["action_id"]: a for a in actions}
                    ready = [
                        action
                        for action in actions
                        if action["status"] == ActionStatus.APPROVED.value
                        and all(
                            by_id.get(dep, {}).get("status") == ActionStatus.SUCCEEDED.value
                            for dep in action["depends_on"]
                        )
                    ]
                    capacity = workers - len(futures)
                    for action in ready[: max(0, capacity)]:
                        if self.store.claim_action(task_id, action["action_id"]):
                            future = pool.submit(self._execute_one, task_id, action)
                            futures[future] = (action["action_id"], action)

                if not futures:
                    break
                done, _ = concurrent.futures.wait(
                    futures,
                    timeout=0.2,
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                for future in done:
                    action_id, action = futures.pop(future)
                    try:
                        outcome = future.result()
                    except Exception as exc:  # noqa: BLE001 - recorded as failure
                        outcome = {"exception": exc, "action": action}
                    self._record_outcome(task_id, action, outcome)

        # Verification phase: settle the task from the receipts, never from an
        # optimistic assumption about what the tools probably did.
        if not self.store.transition(
            task_id,
            from_state=TaskState.EXECUTING,
            to_state=TaskState.VERIFYING,
            event="verification_started",
        ):
            # Recovery or another surface already settled the task.
            return self._bundle(task_id)

        cancelled, cancel_reason = self.store.get_cancel_request(task_id)
        actions = self.store.get_actions(task_id)
        summary = self._summary(task_id, actions)
        if cancelled:
            self.store.finish_task(
                task_id,
                from_state=TaskState.VERIFYING,
                to_state=TaskState.CANCELLED,
                event="task_cancelled",
                summary=summary,
                failure_reason=cancel_reason or "Cancelled by user",
            )
        else:
            succeeded = summary["succeeded"]
            failed_or_cancelled = summary["failed"] + summary["cancelled"]
            if actions and succeeded == len(actions) and failed_or_cancelled == 0:
                final_state = TaskState.COMPLETED
                event = "task_completed"
                reason = ""
            elif succeeded > 0:
                final_state = TaskState.PARTIALLY_COMPLETED
                event = "task_partially_completed"
                reason = self._failure_summary(actions)
            else:
                final_state = TaskState.FAILED
                event = "task_failed"
                reason = self._failure_summary(actions) or "No action completed successfully."
            self.store.finish_task(
                task_id,
                from_state=TaskState.VERIFYING,
                to_state=final_state,
                event=event,
                summary=summary,
                failure_reason=reason,
            )
            if final_state == TaskState.COMPLETED:
                self._record_verified_progress(task_id)
        return self._bundle(task_id)

    def _record_verified_progress(self, task_id: str) -> None:
        """Record a verified COMPLETED task as project progress, once.

        Only a terminal COMPLETED task whose actions all succeeded with
        verified receipts qualifies.  The write goes through the existing
        context engine (verified_system provenance) and is idempotent by task
        id: restarting or re-reading the task never writes a second record.
        Failure to record never changes the task outcome.
        """
        engine = self.context_engine
        if engine is None or not hasattr(engine, "remember"):
            return
        try:
            task = self.store.get_task(task_id)
            if not task or task.get("state") != TaskState.COMPLETED.value:
                return
            actions = self.store.get_actions(task_id)
            receipts = self.store.get_receipts(task_id)
            if not actions:
                return
            if not all(
                action.get("status") == ActionStatus.SUCCEEDED.value
                and str(action.get("verification_status") or "") == VERIFICATION_VERIFIED
                for action in actions
            ):
                return
            verified_receipts = [
                str(
                    (receipt.get("verification") or {}).get("receipt_id")
                    or (receipt.get("evidence_refs") or {}).get("operation_id")
                    or ""
                )
                for receipt in receipts
                if (receipt.get("verification") or {}).get("verified") is True
            ]
            verified_receipts = [item for item in verified_receipts if item]
            if not verified_receipts:
                return
            project = str(task.get("project") or "").strip().lower()
            # Idempotency check over the durable fact store.
            existing_store = getattr(engine, "store", None)
            if existing_store is not None:
                try:
                    for record in existing_store.list():
                        meta = getattr(record, "meta", None) or {}
                        if (
                            isinstance(meta, Mapping)
                            and str(meta.get("task_completion") or "") == task_id
                            and str(meta.get("provenance") or "") == "verified_system"
                        ):
                            return
                        if (
                            isinstance(meta, Mapping)
                            and str(meta.get("task_id") or "") == task_id
                            and str(meta.get("provenance") or "") == "verified_system"
                            and bool(meta.get("task_completion"))
                        ):
                            return
                except Exception:  # noqa: BLE001 - proceed; duplicate text still dedupes
                    pass
            goal = str(task.get("goal") or "").strip()
            text = (
                f"Verified completion of task {task_id}: {goal} "
                f"({len(actions)} verified action(s), "
                f"{len(verified_receipts)} verified receipt(s))."
            )
            engine.remember(
                text,
                category="ongoing_work",
                project=project,
                provenance="verified_system",
                meta={
                    "task_id": task_id,
                    "task_completion": task_id,
                    "status": "completed",
                    "verified_actions": len(actions),
                    "verified_receipts": verified_receipts[:10],
                    "completed_at": time.time(),
                },
            )
        except Exception as exc:  # noqa: BLE001 - progress recording is best effort
            logger.warning(
                "Could not record verified progress for task %s: %s", task_id, exc
            )

    @staticmethod
    def _failure_summary(actions: Sequence[Mapping[str, Any]]) -> str:
        parts = []
        for action in actions:
            if action["status"] in {
                ActionStatus.SUCCEEDED.value,
            }:
                continue
            detail = action.get("error") or action["status"]
            parts.append(f"{action['action_id']}={action['status']}: {detail}")
        return "; ".join(parts)[:1000]

    def _summary(self, task_id: str, actions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        counts = _status_counts(actions)
        succeeded = counts.get(ActionStatus.SUCCEEDED.value, 0)
        failed = sum(
            counts.get(status, 0)
            for status in (
                ActionStatus.FAILED.value,
                ActionStatus.VERIFICATION_FAILED.value,
                ActionStatus.BLOCKED.value,
                ActionStatus.REJECTED.value,
            )
        )
        cancelled = counts.get(ActionStatus.CANCELLED.value, 0)
        verified_count = sum(
            1
            for action in actions
            if action.get("status") == ActionStatus.SUCCEEDED.value
            and action.get("verification_status") == VERIFICATION_VERIFIED
        )
        unverified_count = sum(
            1
            for action in actions
            if action.get("status") == ActionStatus.SUCCEEDED.value
            and action.get("verification_status") != VERIFICATION_VERIFIED
        )
        verification_failed_count = sum(
            1 for action in actions if action.get("verification_status") == VERIFICATION_FAILED
        )
        limitations: list[str] = []
        if unverified_count:
            limitations.append(
                f"{unverified_count} succeeding action(s) have no independent verification; "
                "their effects are UNVERIFIED."
            )
        if verification_failed_count:
            limitations.append(
                f"{verification_failed_count} action(s) failed independent verification."
            )
        return {
            "actions_total": len(actions),
            "counts": counts,
            "succeeded": succeeded,
            "failed": failed,
            "cancelled": cancelled,
            "pending": counts.get(ActionStatus.PENDING.value, 0)
            + counts.get(ActionStatus.AWAITING_APPROVAL.value, 0)
            + counts.get(ActionStatus.APPROVED.value, 0)
            + counts.get(ActionStatus.EXECUTING.value, 0),
            "verified_actions": verified_count,
            "unverified_actions": unverified_count,
            "verification_failed_actions": verification_failed_count,
            "verification_status": _aggregate_verification(actions),
            "receipt_count": len(self.store.get_receipts(task_id)),
            "limitations": limitations,
        }

    def _execute_one(self, task_id: str, action: Mapping[str, Any]) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(f"task not found: {task_id}")
        tool_name = str(action["tool"])
        arguments = action.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}
        expected_binding = confirmation_binding(tool_name, arguments)
        if expected_binding != action.get("binding"):
            return {
                "action": action,
                "blocked_reason": "approval_binding_mismatch",
                "message": "Stored action arguments no longer match the immutable plan binding.",
            }
        if tool_name not in self._tool_map:
            return {
                "action": action,
                "blocked_reason": "tool_unavailable",
                "message": f"Tool {tool_name!r} is not available to the task runtime.",
            }

        preapproved = None
        if bool(action.get("requires_approval")):
            if action.get("approval_status") != "approved":
                return {
                    "action": action,
                    "blocked_reason": "approval_not_granted",
                    "message": "Action requires explicit approval and none was granted.",
                }
            if action.get("approval_binding") != expected_binding:
                return {
                    "action": action,
                    "blocked_reason": "approval_binding_mismatch",
                    "message": "Stored approval binding does not match the proposed action.",
                }
            try:
                record = self.confirmation_broker.request(
                    tool_name=tool_name,
                    params=arguments,
                    parent_task_id=task_id,
                    operation_id="",
                    risk=RISK_CONSEQUENTIAL,
                )
                decided = self.confirmation_broker.decide(
                    record.confirmation_id,
                    True,
                    reason=(
                        f"task approval {action.get('approval_id', '')}: "
                        f"{action.get('approval_reason', '')}"
                    ),
                )
                preapproved = decided or record
                if preapproved.status != "approved":
                    return {
                        "action": action,
                        "blocked_reason": "approval_record_not_valid",
                        "confirmation": preapproved.to_dict(),
                        "message": f"Approval record is {preapproved.status}, not approved.",
                    }
            except Exception as exc:  # noqa: BLE001 - fail closed
                return {
                    "action": action,
                    "blocked_reason": "approval_record_error",
                    "message": f"Could not construct a valid confirmation record: {exc}",
                }

        tool_call = ToolCall(
            id=f"task:{task_id}:{action['action_id']}",
            name=tool_name,
            arguments=json.dumps(arguments, sort_keys=True, ensure_ascii=False),
        )
        with operation_context(
            task_id=task_id,
            project=str(task.get("project") or ""),
            operation_type="task_action",
        ):
            result = self.executor.execute(tool_call, preapproved=preapproved)
        return {
            "action": action,
            "result": result,
            "preapproved": preapproved,
        }

    def _record_outcome(
        self, task_id: str, action_row: Mapping[str, Any], outcome: Mapping[str, Any]
    ) -> None:
        task = self.store.get_task(task_id) or {}
        action = dict(action_row)
        tool = str(action.get("tool") or "")
        args = action.get("arguments") if isinstance(action.get("arguments"), dict) else {}
        started_at = float(action.get("started_at") or time.time())
        finished_at = time.time()
        exception = outcome.get("exception")
        result = outcome.get("result")
        blocked_reason = outcome.get("blocked_reason")
        message = str(outcome.get("message") or "")
        limitations: list[str] = []
        errors: list[str] = []

        operation_receipt_dict: dict[str, Any] | None = None
        operation_id = ""
        execution_status = EXECUTION_FAILED
        verification_status = VERIFICATION_NOT_VERIFIED
        verification_receipt_id = ""
        verification_evidence: dict[str, Any] = {}
        result_content = ""
        fallback_receipt = False

        if isinstance(result, ToolResult):
            verification = resolve_tool_result_verification(result)
            if verification.status is VerificationStatus.VERIFIED:
                verification_status = VERIFICATION_VERIFIED
            elif verification.status is VerificationStatus.VERIFICATION_FAILED:
                verification_status = VERIFICATION_FAILED
            else:
                verification_status = VERIFICATION_NOT_VERIFIED
            verification_evidence = dict(getattr(verification, "evidence", {}) or {})
            receipt_obj = getattr(result, "verification_receipt", None)
            verification_receipt_id = str(getattr(receipt_obj, "receipt_id", "") or "")
            result_content = str(result.content or "")
            op_receipt = getattr(result, "operation_receipt", None)
            if op_receipt is not None and hasattr(op_receipt, "to_dict"):
                operation_receipt_dict = op_receipt.to_dict()
                operation_id = str(getattr(op_receipt, "operation_id", "") or "")
                execution_status = str(getattr(op_receipt, "execution_status", "") or execution_status)
                op_verification = str(getattr(op_receipt, "verification_status", "") or "")
                if op_verification:
                    verification_status = op_verification
                verification_receipt_id = str(
                    getattr(op_receipt, "verification_receipt_id", "") or verification_receipt_id
                )
                if getattr(op_receipt, "error", ""):
                    errors.append(str(op_receipt.error))
            else:
                fallback_receipt = True
                operation_id = f"fallback_{uuid.uuid4().hex}"
                built = build_operation_receipt(
                    result,
                    params=args,
                    context=OperationContext(
                        task_id=task_id,
                        project=str(task.get("project") or ""),
                        operation_type="task_action",
                    ),
                    operation_id=operation_id,
                )
                operation_receipt_dict = built.to_dict()
                execution_status = built.execution_status
                verification_status = built.verification_status
                verification_receipt_id = built.verification_receipt_id or verification_receipt_id
                if built.error:
                    errors.append(built.error)
                limitations.append(
                    "The tool executor did not attach an operation receipt; a fallback "
                    "receipt was built from the returned result."
                )
            if result.metadata.get("blocked") is True:
                execution_status = EXECUTION_BLOCKED
        elif blocked_reason:
            execution_status = EXECUTION_BLOCKED
            operation_id = f"blocked_{uuid.uuid4().hex}"
            message = message or blocked_reason
            errors.append(message)
            limitations.append("The action was blocked before execution; no tool ran.")
        else:
            operation_id = f"failed_{uuid.uuid4().hex}"
            message = f"{type(exception).__name__}: {exception}" if exception else (message or "No result returned")
            errors.append(message)
            fallback_receipt = True
            limitations.append(
                "No tool result or executor receipt was available; the action is "
                "recorded as failed and UNVERIFIED."
            )

        if verification_status == VERIFICATION_NOT_VERIFIED and execution_status == EXECUTION_SUCCEEDED:
            limitations.append(
                "No independent verifier confirmed the effect; execution is UNVERIFIED."
            )
        elif verification_status == VERIFICATION_NOT_VERIFIED and not blocked_reason:
            limitations.append("No independent verification is available for this action outcome.")

        if exception is not None:
            action_status = ActionStatus.FAILED
        elif blocked_reason or execution_status == EXECUTION_BLOCKED:
            action_status = ActionStatus.BLOCKED
        elif execution_status != EXECUTION_SUCCEEDED:
            action_status = ActionStatus.FAILED
        elif verification_status == VERIFICATION_FAILED:
            action_status = ActionStatus.VERIFICATION_FAILED
        else:
            action_status = ActionStatus.SUCCEEDED

        error = ""
        if action_status != ActionStatus.SUCCEEDED:
            error = "; ".join(errors).strip() or result_content[:500] or action_status.value
            if action_status == ActionStatus.VERIFICATION_FAILED:
                error = (
                    "Independent verification failed"
                    + (f": {error}" if error else ".")
                )
        if not fallback_receipt and execution_status == EXECUTION_FAILED and not errors:
            errors.append(result_content[:500] or "Tool reported failure")
            error = error or errors[-1]

        approval = {
            "required": bool(action.get("requires_approval")),
            "status": action.get("approval_status") or "not_required",
            "approval_id": action.get("approval_id") or "",
            "decided_at": action.get("approved_at") or 0,
            "approved_by": action.get("approved_by") or "",
            "reason": action.get("approval_reason") or "",
            "binding": action.get("approval_binding") or action.get("binding") or "",
            "confirmation_id": "",
        }
        if operation_receipt_dict is not None:
            approval["confirmation_id"] = str(
                operation_receipt_dict.get("confirmation_id") or ""
            )
        if isinstance(result, ToolResult):
            approval["confirmation_id"] = approval["confirmation_id"] or str(
                result.metadata.get("confirmation_id") or ""
            )
        # ``confirmation_id`` is copied only from the executor's own receipt or
        # metadata: it proves the broker-gated call was actually redeemed.  A
        # task-approved action whose tool did not consult the confirmation gate
        # has no redeemed confirmation id, and inventing one would overstate it.

        duration_ms = round(max(0.0, (finished_at - started_at) * 1000.0), 3)
        requested_operation = str(action.get("description") or tool)
        target = confirmation_target(args)
        if target and target != "no arguments":
            requested_operation = f"{requested_operation} [{tool} {target}]"
        plan_payload = task.get("plan") if isinstance(task.get("plan"), Mapping) else {}
        context_refs = [
            str(ref.get("id") or ref.get("record_id") or "")
            if isinstance(ref, Mapping)
            else str(ref)
            for ref in (plan_payload.get("context_refs") or [])
        ]
        context_refs = [ref for ref in context_refs if ref]
        evidence_refs = {
            "operation_id": operation_id,
            "verification_receipt_id": verification_receipt_id,
            "input_refs": list((operation_receipt_dict or {}).get("input_refs") or []),
            "output_refs": list((operation_receipt_dict or {}).get("output_refs") or []),
            "context_refs": context_refs,
        }
        receipt_payload: dict[str, Any] = {
            "schema": "openjarvis.task_receipt.v1",
            "task_id": task_id,
            "action_id": action["action_id"],
            "tool": tool,
            "requested_operation": requested_operation,
            "target": target,
            "arguments_binding": action.get("binding") or "",
            "risk": action.get("risk") or "",
            "risk_reason": action.get("risk_reason") or "",
            "started_at": round(started_at, 3),
            "finished_at": round(finished_at, 3),
            "duration_ms": duration_ms,
            "approval": approval,
            "execution": {
                "status": execution_status,
                "action_status": action_status.value,
                "success": action_status == ActionStatus.SUCCEEDED,
                "error": error,
                "result_preview": result_content[:8000],
                "result_truncated": len(result_content) > 8000,
                "operation_receipt": operation_receipt_dict,
            },
            "verification": {
                "status": verification_status,
                "receipt_id": verification_receipt_id,
                "evidence": verification_evidence,
                "verified": verification_status == VERIFICATION_VERIFIED,
            },
            "errors": errors,
            "limitations": list(dict.fromkeys(limitations)),
            "evidence_refs": evidence_refs,
            "source_provenance": list((operation_receipt_dict or {}).get("source_provenance") or []),
        }
        stored = self.store.complete_action(
            task_id,
            str(action["action_id"]),
            status=action_status,
            operation_id=operation_id,
            verification_status=verification_status,
            error=error,
            receipt=receipt_payload,
            tool=tool,
            now=finished_at,
        )
        if not stored:
            logger.warning(
                "Action %s on task %s was no longer EXECUTING when its outcome arrived",
                action.get("action_id"),
                task_id,
            )


__all__ = [
    "TaskNotFoundError",
    "TaskService",
    "TaskStateError",
    "build_default_tools",
]
