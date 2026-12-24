"""Mission 15 integration seams with Missions 11, 12 and 13.

All tests are offline and isolated: temporary stores only, no real desktop,
no real ``~/.openjarvis``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from openjarvis.computer.integrations import (
    MISSION11_DESKTOP_TOOL_MAP,
    adapt_task_service_plan,
    mission11_task_to_plan,
    receipt_evidence_ref,
    record_verified_completion,
)
from openjarvis.computer.models import ComputerPlanError, PlanStatus
from openjarvis.computer.store import ComputerStore
from openjarvis.context import ContextEngine
from openjarvis.memory.projects import ProjectStore
from openjarvis.memory.store import LocalFactStore
from openjarvis.security.confirmation import confirmation_binding
from tests.computer._helpers import make_engine
from tests.tools.desktop_fixtures import FixtureDesktopBackend


def _action(
    action_id: str,
    tool: str,
    arguments: dict[str, Any],
    *,
    status: str = "PENDING",
    requires_approval: bool = False,
    approval_status: str = "not_required",
    binding: str | None = None,
    approval_id: str = "",
    approved_by: str = "",
    approved_at: float = 0.0,
    description: str = "",
    **extra: Any,
) -> dict[str, Any]:
    if binding is None:
        binding = confirmation_binding(tool, arguments)
    return {
        "action_id": action_id,
        "tool": tool,
        "arguments": dict(arguments),
        "status": status,
        "requires_approval": requires_approval,
        "approval_status": approval_status,
        "approval_id": approval_id,
        "approved_by": approved_by,
        "approved_at": approved_at,
        "binding": binding,
        "description": description or f"{tool} action",
        "risk": "medium" if requires_approval else "low",
        **extra,
    }


def _task(
    *,
    task_id: str = "task_1",
    state: str = "APPROVED",
    goal: str = "Open Notepad and type a greeting",
    actions: list[dict[str, Any]] | None = None,
    plan: dict[str, Any] | None = None,
    project: str = "demo",
) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "goal": goal,
        "state": state,
        "project": project,
        "actions": actions
        if actions is not None
        else [_action("act_1", "desktop_activate", {"target": "Notepad"})],
        "plan": plan or {},
        "receipts": [],
        "events": [],
        "is_terminal": False,
        "requires_approval": False,
        "pending_approvals": [],
    }


def test_desktop_tool_map_covers_only_desktop_tools():
    assert set(MISSION11_DESKTOP_TOOL_MAP) == {
        "desktop_screen",
        "desktop_understand",
        "desktop_capture",
        "desktop_status",
        "desktop_context",
        "desktop_click",
        "desktop_type",
        "desktop_scroll",
        "desktop_activate",
    }
    assert all(key.startswith("desktop_") for key in MISSION11_DESKTOP_TOOL_MAP)
    assert set(MISSION11_DESKTOP_TOOL_MAP.values()) <= {
        "observe",
        "inspect",
        "click",
        "type_text",
        "scroll",
        "focus_app",
    }


def test_approved_task_adapts_without_replanning_or_execution():
    task = _task(
        actions=[
            _action("act_1", "desktop_activate", {"target": "Notepad"}),
            _action("act_2", "desktop_type", {"target": "Name", "text": "hello"}),
            _action("act_3", "desktop_scroll", {"direction": "down", "notches": 4}),
            _action("act_4", "desktop_screen", {"include_ocr": False}),
        ]
    )
    plan = mission11_task_to_plan(task, plan_id="plan_m11")

    assert plan.plan_id == "plan_m11"
    assert plan.source == "mission11_approved_task_plan"
    assert plan.task_id == "task_1"
    assert plan.source_task_id == "task_1"
    assert plan.project == "demo"
    assert plan.goal == "Open Notepad and type a greeting"
    assert any(
        "adapted from approved Mission 11 task plan task_1" in n for n in plan.notes
    )
    assert [step.action_id for step in plan.steps] == [
        "act_1",
        "act_2",
        "act_3",
        "act_4",
    ]
    assert [step.type for step in plan.steps] == [
        "focus_app",
        "type_text",
        "scroll",
        "observe",
    ]
    assert plan.steps[0].target == "Notepad"
    assert plan.steps[1].params["text"] == "hello"
    assert plan.steps[2].params["direction"] == "down"
    assert plan.steps[2].params["notches"] == 4
    assert plan.steps[3].params == {"include_ocr": False}
    assert plan.status == PlanStatus.PLANNED.value
    assert plan.approval is None
    assert plan.plan_hash
    # Public form still redacts typed input text.
    assert "hello" not in json.dumps(plan.to_dict())
    # Nothing was executed or mutated.
    assert task["state"] == "APPROVED"


def test_double_click_maps_and_approved_consequential_action_inherits_approval():
    bind = confirmation_binding("desktop_click", {"target": "Cancel", "count": 2})
    task = _task(
        actions=[
            _action(
                "act_dbl",
                "desktop_click",
                {"target": "Cancel", "count": 2},
                binding=bind,
            )
        ]
    )
    plan = mission11_task_to_plan(task)
    assert plan.steps[0].type == "double_click"
    assert plan.steps[0].params["count"] == 2
    assert plan.status == PlanStatus.PLANNED.value

    save_args = {"target": "Save"}
    save_binding = confirmation_binding("desktop_click", save_args)
    task2 = _task(
        task_id="task_save",
        actions=[
            _action(
                "act_save",
                "desktop_click",
                save_args,
                status="APPROVED",
                requires_approval=True,
                approval_status="approved",
                approval_id="apr_m11_1",
                approved_by="alice",
                approved_at=1234.5,
                binding=save_binding,
            )
        ],
    )
    plan2 = mission11_task_to_plan(task2, plan_id="plan_inherit")
    assert plan2.status == PlanStatus.APPROVED.value
    assert plan2.steps[0].requires_approval is True
    assert plan2.approval is not None
    assert plan2.approval["scope"] == "mission11_task_plan"
    assert plan2.approval["approver"] == "alice"
    assert plan2.approval["approved_at"] == 1234.5
    assert plan2.approval["binding"] == plan2.plan_hash
    assert plan2.approval["plan_hash"] == plan2.plan_hash
    assert plan2.approval["source_task_id"] == "task_save"
    assert plan2.approval["source_approval_ids"] == ["apr_m11_1"]
    assert plan2.approval["approval_id"].startswith("apr")


def test_consequential_step_not_covered_by_mission11_approval_needs_fresh_approval():
    task = _task(
        task_id="task_uncovered",
        actions=[
            # Mission 11 considered this action low-risk, but the Mission 15
            # classifier marks the label "Save" as level 2.  Approval must NOT
            # be inherited for it.
            _action("act_save", "desktop_click", {"target": "Save"}),
        ],
    )
    plan = mission11_task_to_plan(task)
    assert plan.status == PlanStatus.AWAITING_APPROVAL.value
    assert plan.approval is None
    assert plan.steps[0].requires_approval is True
    assert any("fresh explicit plan approval is required" in n for n in plan.notes)


def test_need_approval_action_without_approved_decision_is_refused():
    task = _task(
        actions=[
            _action(
                "act_save",
                "desktop_click",
                {"target": "Save"},
                requires_approval=True,
                approval_status="pending",
            )
        ]
    )
    with pytest.raises(ComputerPlanError, match="requires approval"):
        mission11_task_to_plan(task)


@pytest.mark.parametrize(
    "state",
    [
        "PLANNED",
        "AWAITING_APPROVAL",
        "EXECUTING",
        "COMPLETED",
        "FAILED",
        "CANCELLED",
        "REJECTED",
        "",
    ],
)
def test_non_approved_tasks_are_refused(state):
    task = _task(state=state)
    with pytest.raises(ComputerPlanError):
        mission11_task_to_plan(task)


@pytest.mark.parametrize(
    "status",
    [
        "SUCCEEDED",
        "FAILED",
        "REJECTED",
        "EXECUTING",
        "CANCELLED",
        "VERIFICATION_FAILED",
    ],
)
def test_decided_or_executed_actions_are_refused(status):
    task = _task(
        actions=[
            _action(
                "act_1",
                "desktop_activate",
                {"target": "Notepad"},
                status=status,
            )
        ]
    )
    with pytest.raises(ComputerPlanError, match="already-decided/executed"):
        mission11_task_to_plan(task)


def test_non_desktop_tools_are_refused():
    task = _task(
        actions=[
            _action("act_1", "workspace_read", {"path": "report.md"}),
        ]
    )
    with pytest.raises(ComputerPlanError, match="only desktop_\\* tools"):
        mission11_task_to_plan(task)


def test_tampered_binding_is_refused():
    task = _task(
        actions=[
            _action(
                "act_1",
                "desktop_activate",
                {"target": "Notepad"},
                binding="0" * 64,
            )
        ]
    )
    with pytest.raises(ComputerPlanError, match="immutable binding"):
        mission11_task_to_plan(task)


def test_missing_binding_or_matching_binding_is_accepted():
    task = _task(
        actions=[
            {
                "action_id": "act_1",
                "tool": "desktop_activate",
                "arguments": {"target": "Notepad"},
                "status": "PENDING",
                "requires_approval": False,
            }
        ]
    )
    plan = mission11_task_to_plan(task)
    assert plan.status == PlanStatus.PLANNED.value


def test_plan_with_blocked_step_returns_blocked_plan_without_inheritance():
    task = _task(
        actions=[
            _action("act_cmd", "desktop_click", {"target": "Delete"}),
        ]
    )
    plan = mission11_task_to_plan(task)
    assert plan.status == PlanStatus.BLOCKED.value
    assert plan.approval is None
    assert plan.blocked_reasons


def test_task_validation_errors():
    with pytest.raises(ComputerPlanError, match="mapping"):
        mission11_task_to_plan(["not", "a", "mapping"])
    task = _task()
    task["task_id"] = task["task_id"] = ""
    task.pop("id", None)
    with pytest.raises(ComputerPlanError, match="task_id"):
        mission11_task_to_plan(task)
    with pytest.raises(ComputerPlanError, match="no actions"):
        mission11_task_to_plan(_task(actions=[]))
    with pytest.raises(ComputerPlanError, match="no goal"):
        mission11_task_to_plan(_task(goal=""))


def test_task_bundle_nested_shape_is_accepted():
    inner = _task()
    bundle = {"task": inner, "receipts": [], "events": []}
    # A nested {"task": {...}} without top-level actions is unwrapped.
    plan = mission11_task_to_plan(bundle)
    assert plan.task_id == "task_1"
    flat_bundle = dict(_task())
    flat_bundle["receipts"] = []
    assert mission11_task_to_plan(flat_bundle).task_id == "task_1"


def test_context_refs_and_summary_copied_from_task_plan():
    task = _task(
        plan={
            "context_refs": [
                {
                    "id": "ctx_1",
                    "category": "ongoing_work",
                    "provenance": "user_provided",
                    "project": "demo",
                    "score": 0.8,
                }
            ],
            "context_summary": ["context: 1 relevant record(s) attached"],
        }
    )
    plan = mission11_task_to_plan(task)
    assert plan.context_refs == [
        {
            "id": "ctx_1",
            "category": "ongoing_work",
            "provenance": "user_provided",
            "project": "demo",
            "score": 0.8,
        }
    ]
    assert "context: 1 relevant record(s) attached" in plan.notes


def test_adapt_task_service_plan_fetches_and_persists(tmp_path):
    class _Service:
        def __init__(self, task: dict[str, Any]) -> None:
            self.task = task
            self.calls: list[str] = []

        def get_task(self, task_id: str) -> dict[str, Any]:
            self.calls.append(task_id)
            return self.task

    service = _Service(_task(task_id="task_svc"))
    store = ComputerStore(tmp_path / "computer")
    plan = adapt_task_service_plan(
        service, "task_svc", plan_id="plan_svc", persist_store=store
    )
    assert service.calls == ["task_svc"]
    assert plan.plan_id == "plan_svc"
    assert store.get_plan("plan_svc") is not None
    assert store.get_plan("plan_svc").source_task_id == "task_svc"


def test_adapted_plan_executes_in_engine_without_double_execution(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    task = _task(
        actions=[
            _action("act_open", "desktop_activate", {"target": "Calculator"}),
        ]
    )
    plan = mission11_task_to_plan(task, plan_id="plan_run_m11")
    engine.store.save_plan(plan)
    receipt = engine.run("plan_run_m11")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert receipt.actions[0].action_id == "act_open"
    assert any(
        w["foreground"] and w["window_id"] == "hwnd:202"
        for w in backend.state["windows"]
    )


# -- Mission 12 ---------------------------------------------------------------


def _context(tmp_path: Path) -> ContextEngine:
    return ContextEngine(
        store=LocalFactStore(tmp_path / "facts.jsonl"),
        projects=ProjectStore(tmp_path / "projects.json"),
        task_db_path=tmp_path / "tasks.db",
    )


def test_verified_completion_is_recorded_once_with_verified_system_provenance(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("open notepad", plan_id="plan_ctx")
    receipt = engine.run("plan_ctx")
    assert receipt.status == PlanStatus.VERIFIED.value
    plan = engine.get_plan("plan_ctx")

    ctx = _context(tmp_path)
    assert record_verified_completion(plan, receipt, ctx) is True
    assert record_verified_completion(plan, receipt, ctx) is False

    records = [r for r in ctx.store.list() if "plan_ctx" in getattr(r, "text", "")]
    assert len(records) == 1
    record = records[0]
    assert "Verified completion of computer plan plan_ctx" in record.text
    assert record.meta.get("provenance") == "verified_system"
    assert record.meta.get("category") == "ongoing_work"
    assert record.meta.get("computer_plan_completion") == "plan_ctx"
    assert record.meta.get("computer_receipt_id") == receipt.receipt_id
    assert record.meta.get("computer_run_id") == receipt.run_id
    assert record.meta.get("status") == "verified"
    assert record.meta.get("verified_actions") == 1
    assert record.meta.get("plan_hash") == plan.plan_hash


def test_verified_completion_skips_non_verified_receipts_and_missing_context(tmp_path):
    backend = FixtureDesktopBackend()
    # No state-change hook: the click runs but cannot be verified.
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("click Save", plan_id="plan_unver")
    engine.approve("plan_unver")
    receipt = engine.run("plan_unver")
    assert receipt.status == PlanStatus.UNVERIFIED.value
    plan = engine.get_plan("plan_unver")

    ctx = _context(tmp_path)
    assert record_verified_completion(plan, receipt, ctx) is False
    assert record_verified_completion(plan, receipt, None) is False
    assert list(ctx.store.list()) == []


def test_verified_completion_redacts_typed_text_from_context(tmp_path):
    backend = FixtureDesktopBackend()
    backend.active_field = "nameField"
    engine, _, _ = make_engine(tmp_path, backend=backend)
    secret = "private note alpha"
    engine.plan(f"type '{secret}' into Name", plan_id="plan_ctx_type")
    receipt = engine.run("plan_ctx_type")
    assert receipt.status == PlanStatus.VERIFIED.value
    plan = engine.get_plan("plan_ctx_type")

    ctx = _context(tmp_path)
    assert record_verified_completion(plan, receipt, ctx) is True
    records = ctx.store.list()
    assert records
    for record in records:
        assert secret not in record.text
    facts_text = (tmp_path / "facts.jsonl").read_text(encoding="utf-8")
    assert secret not in facts_text
    assert "[redacted-text]" in facts_text


def test_verified_completion_swallows_context_write_failure(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("open notepad", plan_id="plan_fail_ctx")
    receipt = engine.run("plan_fail_ctx")
    plan = engine.get_plan("plan_fail_ctx")

    class _Broken:
        def remember(self, *args, **kwargs):
            raise RuntimeError("context store unavailable")

    assert record_verified_completion(plan, receipt, _Broken()) is False
    assert receipt.status == PlanStatus.VERIFIED.value


# -- Mission 13 ---------------------------------------------------------------


def test_receipt_evidence_ref_is_audit_safe_and_carries_source_task(tmp_path):
    backend = FixtureDesktopBackend()
    backend.active_field = "nameField"
    engine, _, _ = make_engine(tmp_path, backend=backend)
    secret = "do not persist this phrase"
    engine.plan(f"type '{secret}' into Name", plan_id="plan_ev")
    receipt = engine.run("plan_ev")
    plan = engine.get_plan("plan_ev")

    ref = receipt_evidence_ref(plan, receipt)
    assert ref["kind"] == "computer_receipt"
    assert ref["receipt_id"] == receipt.receipt_id
    assert ref["run_id"] == receipt.run_id
    assert ref["plan_id"] == "plan_ev"
    assert ref["status"] == "VERIFIED"
    assert ref["plan_hash"] == plan.plan_hash
    assert ref["action_count"] == 1
    assert ref["verified_actions"] == 1
    assert ref["observation_sha256"] == receipt.final_observation["observation_sha256"]
    assert set(ref["timings_ms"]) >= {
        "observe",
        "grounding",
        "action",
        "verification",
        "wait",
        "total",
    }
    assert ref["started_at"] == receipt.started_at
    assert ref["completed_at"] == receipt.completed_at
    assert ref["source_task_id"] == ""

    dumped = json.dumps(ref)
    assert secret not in dumped
    assert "elements" not in dumped
    assert "ocr" not in dumped.lower()


def test_receipt_evidence_ref_without_plan_and_with_source_task_id(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan(
        "",
        plan_id="plan_src",
        plan_data={
            "goal": "observe",
            "steps": [{"type": "observe"}],
        },
    )
    receipt = engine.run("plan_src")
    plan = engine.get_plan("plan_src")
    assert receipt_evidence_ref(None, receipt)["source_task_id"] == ""
    plan.source_task_id = "task_xyz"
    assert receipt_evidence_ref(plan, receipt)["source_task_id"] == "task_xyz"
