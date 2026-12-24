"""Mission 15 integration seams with Missions 11, 12, 13 and 16.

The adapters here are deliberately thin and transparent:

* Mission 11: an *approved*, not-yet-executed task plan can be adapted into a
  Mission 15 computer plan without re-planning it and without executing any
  Mission 11 work twice.  Only desktop primitives are mappable; per-action
  approval and immutable bindings are verified first and inherited explicitly.
* Mission 12: context references are attached at planning time (through the
  existing ``context_evidence_for_plan`` helper) and a fully verified computer
  plan is recorded as verified project progress once, idempotently, through
  ``ContextEngine.remember(..., provenance="verified_system")``.
* Mission 13: receipts expose a small, audit-safe evidence reference for the
  operations/context timeline (ids, hashes, counts and timings; no text/OCR).
* Mission 16: the engine never bypasses confirmation, never invents approval
  and never persists typed input values, OCR text or screenshots in receipts.
"""

from __future__ import annotations

import time
from typing import Any, Mapping, Optional

from openjarvis.computer.models import (
    ActionStatus,
    ComputerPlan,
    ComputerPlanError,
    PlanStatus,
    Receipt,
    new_id,
    redact_text_occurrences,
)
from openjarvis.computer.planner import ComputerPlanner
from openjarvis.security.confirmation import confirmation_binding

#: Mission 11 desktop tool name -> Mission 15 primitive.
MISSION11_DESKTOP_TOOL_MAP: dict[str, str] = {
    "desktop_screen": "observe",
    "desktop_understand": "observe",
    "desktop_capture": "observe",
    "desktop_status": "observe",
    "desktop_context": "inspect",
    "desktop_click": "click",
    "desktop_type": "type_text",
    "desktop_scroll": "scroll",
    "desktop_activate": "focus_app",
}


def _task_mapping(task_or_bundle: Any) -> Mapping[str, Any]:
    if not isinstance(task_or_bundle, Mapping):
        raise ComputerPlanError(
            "Mission 11 task must be a mapping from TaskService.get_task"
        )
    nested = task_or_bundle.get("task")
    if (
        isinstance(nested, Mapping)
        and "state" in nested
        and "actions" not in task_or_bundle
    ):
        return nested
    return task_or_bundle


def _action_approval_status(action: Mapping[str, Any]) -> str:
    direct = str(action.get("approval_status") or "").strip().lower()
    if direct:
        return direct
    approval = action.get("approval")
    if isinstance(approval, Mapping):
        return str(approval.get("status") or "").strip().lower()
    return "not_required" if not action.get("requires_approval") else ""


def mission11_task_to_plan(
    task_or_bundle: Any,
    *,
    plan_id: Optional[str] = None,
    context: Any = None,
    planner: Optional[ComputerPlanner] = None,
) -> ComputerPlan:
    """Adapt one APPROVED Mission 11 task plan into a Mission 15 plan.

    Refuses tasks that are not approved, contain rejected/executed actions,
    contain non-desktop tools, fail immutable action bindings, or lack an
    approved decision for an approval-required action.  Nothing is executed
    and no Mission 11 state is modified.
    """
    task = _task_mapping(task_or_bundle)
    task_id = str(task.get("task_id") or task.get("id") or "").strip()
    if not task_id:
        raise ComputerPlanError("Mission 11 task has no task_id")
    state = str(task.get("state") or "").strip().upper()
    if state != "APPROVED":
        raise ComputerPlanError(
            f"Mission 11 task {task_id} is {state or 'unknown'}; only an APPROVED, "
            "not-yet-executed task plan can be adapted without duplicating execution"
        )
    raw_actions = task.get("actions")
    if not isinstance(raw_actions, list) or not raw_actions:
        raise ComputerPlanError(f"Mission 11 task {task_id} has no actions")
    goal = str(task.get("goal") or "").strip()
    if not goal:
        raise ComputerPlanError(f"Mission 11 task {task_id} has no goal")

    raw_steps: list[dict[str, Any]] = []
    approval_records: list[dict[str, Any]] = []
    for action in raw_actions:
        if not isinstance(action, Mapping):
            continue
        action_id = str(action.get("action_id") or "").strip()
        tool_name = str(action.get("tool") or "").strip()
        arguments = (
            dict(action.get("arguments") or {})
            if isinstance(action.get("arguments"), Mapping)
            else {}
        )
        action_status = str(action.get("status") or "").strip().upper()
        if action_status and action_status not in {"PENDING", "APPROVED"}:
            raise ComputerPlanError(
                f"Mission 11 action {action_id or tool_name!r} is {action_status}; "
                "refusing to adapt an already-decided/executed action"
            )
        primary = MISSION11_DESKTOP_TOOL_MAP.get(tool_name)
        if primary is None:
            raise ComputerPlanError(
                f"Mission 11 action {action_id or tool_name!r} uses tool {tool_name!r}; "
                "only desktop_* tools map to Mission 15 computer primitives"
            )
        stored_binding = str(action.get("binding") or "").strip()
        expected_binding = confirmation_binding(tool_name, arguments)
        if stored_binding and stored_binding != expected_binding:
            raise ComputerPlanError(
                f"Mission 11 action {action_id or tool_name!r} failed its immutable "
                "binding check; refusing to adapt the plan"
            )
        requires_approval = bool(action.get("requires_approval"))
        approval_status = _action_approval_status(action)
        if requires_approval and approval_status != "approved":
            raise ComputerPlanError(
                f"Mission 11 action {action_id or tool_name!r} requires approval but "
                f"is {approval_status or 'not approved'}; refusing to adapt the plan"
            )
        if requires_approval:
            approval_records.append(
                {
                    "action_id": action_id,
                    "approval_id": str(
                        action.get("approval_id")
                        or (action.get("approval") or {}).get("approval_id")
                        or ""
                    ),
                    "approved_by": str(
                        action.get("approved_by")
                        or (action.get("approval") or {}).get("approved_by")
                        or ""
                    ),
                    "approved_at": float(
                        action.get("approved_at")
                        or (action.get("approval") or {}).get("decided_at")
                        or 0.0
                    ),
                }
            )
        primitive = primary
        if tool_name == "desktop_click":
            try:
                count = int(arguments.get("count", 1))
            except (TypeError, ValueError):
                count = 1
            if count == 2:
                primitive = "double_click"
        step: dict[str, Any] = {
            "action_id": action_id or f"m11_{len(raw_steps) + 1}",
            "type": primitive,
            "arguments": arguments,
            "params": arguments,
            "description": str(action.get("description") or "").strip()
            or f"{primitive} {action_id}".strip(),
        }
        if primitive == "observe":
            step["params"] = {
                "include_ocr": bool(arguments.get("include_ocr", False)),
            }
            step["target"] = None
        elif primitive == "inspect":
            step["target"] = (
                arguments.get("target") or arguments.get("window_id") or None
            )
            step["params"] = {
                "window_id": arguments.get("window_id") or "",
                "include_ocr": bool(arguments.get("include_ocr", False)),
            }
        elif primitive in {"click", "double_click"}:
            step["target"] = (
                arguments.get("target") or arguments.get("element_id") or ""
            )
            if arguments.get("element_id"):
                step["params"] = {
                    **step["params"],
                    "element_id": arguments.get("element_id"),
                }
            step["params"] = {
                **step["params"],
                "count": 2 if primitive == "double_click" else 1,
                "button": arguments.get("button") or "left",
            }
        elif primitive == "type_text":
            step["target"] = arguments.get("target") or (
                "" if arguments.get("element_id") else "focused"
            )
            text_value = arguments.get("text", arguments.get("value", ""))
            step["params"] = {
                **step["params"],
                "text": text_value,
            }
            if arguments.get("element_id"):
                step["params"]["element_id"] = arguments.get("element_id")
            if arguments.get("window_id"):
                step["params"]["window_id"] = arguments.get("window_id")
        elif primitive == "scroll":
            step["params"] = {
                **step["params"],
                "direction": str(arguments.get("direction") or "").strip().lower(),
                "notches": arguments.get("notches", arguments.get("amount", 3)),
            }
            for key in ("x", "y"):
                if arguments.get(key) is not None:
                    step["params"][key] = arguments[key]
            step["target"] = None
        elif primitive == "focus_app":
            step["target"] = arguments.get("target") or arguments.get("window_id") or ""
            step["params"] = {
                **step["params"],
                "window_id": arguments.get("window_id") or "",
            }
        raw_steps.append(step)

    if not raw_steps:
        raise ComputerPlanError(f"Mission 11 task {task_id} has no mappable actions")

    effective_planner = planner or ComputerPlanner()
    project = str(task.get("project") or "")
    plan = effective_planner.from_steps(
        goal,
        raw_steps,
        project=project,
        context=context,
        plan_id=plan_id,
        source="mission11_approved_task_plan",
        notes=[
            f"adapted from approved Mission 11 task plan {task_id} without re-planning"
        ],
        task_id=task_id,
        source_task_id=task_id,
    )
    task_plan = task.get("plan") if isinstance(task.get("plan"), Mapping) else {}
    if not plan.context_refs and isinstance(task_plan.get("context_refs"), list):
        plan.context_refs = [
            dict(item)
            for item in task_plan["context_refs"]
            if isinstance(item, Mapping)
        ]
    if isinstance(task_plan.get("context_summary"), list):
        for note in task_plan["context_summary"]:
            text = str(note)
            if text and text not in plan.notes:
                plan.notes.append(text)

    # Inherit a plan-level approval only when every approval-required Mission 15
    # step is covered by an explicitly approved Mission 11 action.
    if plan.status == PlanStatus.BLOCKED.value:
        plan.ensure_hash()
        return plan
    needs = [step for step in plan.steps if step.requires_approval]
    if needs:
        covered = {record["action_id"] for record in approval_records}
        if all(step.action_id in covered for step in needs):
            approver = next(
                (r["approved_by"] for r in approval_records if r["approved_by"]),
                "mission11_operator",
            )
            approved_at = max(
                (r["approved_at"] for r in approval_records if r["approved_at"]),
                default=time.time(),
            )
            plan.approval = {
                "approval_id": new_id("apr"),
                "scope": "mission11_task_plan",
                "approver": approver,
                "reason": (
                    f"inherited from approved Mission 11 task plan {task_id} with "
                    f"{len(approval_records)} approved action decision(s)"
                ),
                "approved_at": approved_at,
                "binding": plan.plan_hash,
                "plan_hash": plan.plan_hash,
                "source_task_id": task_id,
                "source_approval_ids": [
                    r["approval_id"] for r in approval_records if r["approval_id"]
                ],
            }
            plan.status = PlanStatus.APPROVED.value
        else:
            plan.status = PlanStatus.AWAITING_APPROVAL.value
            plan.notes.append(
                "some level-2 steps were not covered by approved Mission 11 actions; "
                "fresh explicit plan approval is required"
            )
    plan.ensure_hash()
    return plan


def adapt_task_service_plan(
    service: Any,
    task_id: str,
    *,
    plan_id: Optional[str] = None,
    context: Any = None,
    persist_store: Any = None,
) -> ComputerPlan:
    """Fetch one task from a Mission 11 TaskService, adapt it and optionally store it."""
    task = service.get_task(task_id)
    plan = mission11_task_to_plan(task, plan_id=plan_id, context=context)
    if persist_store is not None:
        persist_store.save_plan(plan)
    return plan


def record_verified_completion(
    plan: ComputerPlan,
    receipt: Receipt,
    context: Any = None,
) -> bool:
    """Record a fully VERIFIED computer plan as project progress once.

    Idempotent by plan id and receipt id in the fact metadata.  Best effort:
    failure to write context never changes the plan's execution outcome.
    """
    engine = context
    if engine is None or not hasattr(engine, "remember"):
        return False
    try:
        if receipt.status != PlanStatus.VERIFIED.value:
            return False
        if not receipt.actions:
            return False
        if not all(
            action.status == ActionStatus.VERIFIED.value for action in receipt.actions
        ):
            return False
        existing_store = getattr(engine, "store", None)
        if existing_store is not None:
            try:
                for record in existing_store.list():
                    meta = getattr(record, "meta", None) or {}
                    if not isinstance(meta, Mapping):
                        continue
                    if str(meta.get("provenance") or "") != "verified_system":
                        continue
                    if str(meta.get("computer_plan_completion") or "") == plan.plan_id:
                        return False
                    if str(meta.get("computer_receipt_id") or "") == receipt.receipt_id:
                        return False
            except Exception:  # noqa: BLE001 - fall through to remember dedupe
                pass
        # Use the public (redacted) plan goal so typed input text never enters
        # the personal context store.
        public_goal = str(plan.to_dict().get("goal") or "")
        redacted_goal = redact_text_occurrences(plan.goal, _plan_text_values(plan))
        text = (
            f"Verified completion of computer plan {plan.plan_id}: "
            f"{redacted_goal or public_goal} "
            f"({len(receipt.actions)} verified action(s), receipt {receipt.receipt_id})."
        )
        engine.remember(
            text,
            category="ongoing_work",
            project=plan.project,
            provenance="verified_system",
            meta={
                "computer_plan_completion": plan.plan_id,
                "computer_receipt_id": receipt.receipt_id,
                "computer_run_id": receipt.run_id,
                "computer_task_id": plan.task_id,
                "source_task_id": plan.source_task_id,
                "status": "verified",
                "plan_hash": plan.plan_hash,
                "verified_actions": len(receipt.actions),
                "completed_at": receipt.completed_at,
            },
        )
        return True
    except Exception:  # noqa: BLE001 - context write is best effort
        return False


def _plan_text_values(plan: ComputerPlan) -> list[str]:
    from openjarvis.computer.models import typed_text_values

    values: list[str] = []
    for step in plan.steps:
        values.extend(typed_text_values(step.params))
    return values


def receipt_evidence_ref(
    plan: Optional[ComputerPlan], receipt: Receipt
) -> dict[str, Any]:
    """Audit-safe Mission 13 operations/context evidence reference."""
    summary = receipt.summary or {}
    return {
        "kind": "computer_receipt",
        "receipt_id": receipt.receipt_id,
        "run_id": receipt.run_id,
        "plan_id": receipt.plan_id,
        "source_task_id": plan.source_task_id if plan is not None else "",
        "status": receipt.status,
        "plan_hash": receipt.plan_hash,
        "action_count": int(summary.get("total_actions") or len(receipt.actions)),
        "verified_actions": int(
            summary.get("verified_actions")
            or sum(
                1 for a in receipt.actions if a.status == ActionStatus.VERIFIED.value
            )
        ),
        "observation_sha256": str(
            (receipt.final_observation or {}).get("observation_sha256") or ""
        ),
        "timings_ms": dict(receipt.timings_ms or {}),
        "started_at": receipt.started_at,
        "completed_at": receipt.completed_at,
    }


__all__ = [
    "MISSION11_DESKTOP_TOOL_MAP",
    "adapt_task_service_plan",
    "mission11_task_to_plan",
    "receipt_evidence_ref",
    "record_verified_completion",
]
