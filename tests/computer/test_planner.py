"""Mission 15 deterministic/structured planner tests."""

from __future__ import annotations

import json

import pytest

from openjarvis.computer.models import (
    ComputerPlanError,
    PlanStatus,
    SafetyLevel,
)
from openjarvis.computer.planner import MAX_PLAN_STEPS, ComputerPlanner, parse_goal


def test_parse_goal_handles_multiple_clauses():
    steps = parse_goal(
        "open notepad; type 'hello world' into Name; wait 2s; press ctrl+c"
    )
    assert [step["type"] for step in steps] == [
        "open_app",
        "type_text",
        "wait_for_change",
        "keyboard_shortcut",
    ]
    assert steps[0]["target"] == "notepad"
    assert steps[1]["params"]["text"] == "hello world"
    assert steps[1]["target"] == "Name"
    assert steps[2]["params"]["timeout_seconds"] == 2.0
    assert steps[3]["params"]["shortcut"] == "ctrl+c"


def test_parse_goal_supports_click_scroll_menu_inspect():
    steps = parse_goal(
        "click Save, scroll down 4, navigate File > Save As, inspect Calculator, list windows"
    )
    kinds = [step["type"] for step in steps]
    assert kinds == [
        "click",
        "scroll",
        "navigate_menu",
        "inspect",
        "windows",
    ]
    assert steps[0]["target"] == "Save"
    assert steps[1]["params"] == {"direction": "down", "notches": 4}
    assert steps[2]["target"] == ["File", "Save As"]
    assert steps[3]["target"] == "Calculator"


def test_parse_goal_rejects_unknown_clause():
    with pytest.raises(ComputerPlanError):
        parse_goal("make me a sandwich")


def test_plan_open_notepad_is_planned_and_hashed():
    plan = ComputerPlanner().plan("open notepad")
    assert plan.status == PlanStatus.PLANNED.value
    assert len(plan.steps) == 1
    step = plan.steps[0]
    assert step.type == "open_app"
    assert step.safety_level == int(SafetyLevel.LOW_RISK)
    assert step.params["app"]["app_id"] == "notepad"
    assert step.params["app_id"] == "notepad"
    assert step.binding
    assert plan.plan_hash
    assert plan.requires_approval is False


def test_plan_with_consequential_step_is_awaiting_approval():
    plan = ComputerPlanner().plan("open notepad, click Save")
    assert plan.status == PlanStatus.AWAITING_APPROVAL.value
    assert plan.requires_approval is True
    assert plan.max_safety_level == 2


def test_plan_with_blocked_step_is_blocked():
    for goal in (
        "open cmd",
        "open powershell",
        "click Pay now",
        "click Delete",
        "press ctrl+alt+delete",
        "type 'password=hunter2' into Name",
    ):
        plan = ComputerPlanner().plan(goal)
        assert plan.status == PlanStatus.BLOCKED.value, goal
        assert plan.max_safety_level == 3
        assert plan.blocked_reasons


def test_structured_plan_accepts_aliases_and_steps():
    planner = ComputerPlanner()
    plan = planner.plan(
        "structured demo",
        plan_id="plan_struct",
        plan_data={
            "goal": "structured demo",
            "steps": [
                {"action": "desktop_click", "target": "Cancel", "count": 2},
                {"primitive": "desktop_type", "target": "Name", "text": "hello"},
                {"tool": "desktop_scroll", "direction": "up", "notches": 2},
                {"type": "desktop_activate", "target": "Calculator"},
                {"type": "desktop_screen"},
                {"type": "wait", "seconds": 1},
            ],
        },
    )
    assert [step.type for step in plan.steps] == [
        "double_click",
        "type_text",
        "scroll",
        "focus_app",
        "observe",
        "wait_for_change",
    ]
    assert plan.steps[0].params["count"] == 2
    assert plan.steps[1].params["text"] == "hello"
    assert plan.steps[2].params["notches"] == 2
    assert plan.source == "structured_plan"
    assert plan.status == PlanStatus.PLANNED.value


def test_structured_plan_redacts_typed_text_in_public_output_only():
    planner = ComputerPlanner()
    text = "super secret ordinary words"
    plan = planner.plan(
        f"type '{text}' into Name and say {text}",
        plan_id="plan_redact",
        plan_data={
            "goal": f"type '{text}' into Name and say {text}",
            "steps": [
                {
                    "type": "type_text",
                    "target": f"Name {text}",
                    "text": text,
                    "description": f"Type {text} into the field",
                }
            ],
        },
    )
    public = plan.to_dict()
    assert text not in json.dumps(public)
    assert plan.steps[0].params["text"] == text
    assert plan.goal == f"type '{text}' into Name and say {text}"


def test_public_goal_redaction_removes_typed_text_even_from_natural_goal():
    secret = "alpha beta"
    plan = ComputerPlanner().plan(f"type '{secret}' into Name")
    assert secret not in plan.to_dict()["goal"]
    assert secret not in json.dumps(plan.to_dict())


def test_plan_validation_errors():
    planner = ComputerPlanner()
    with pytest.raises(ComputerPlanError):
        planner.plan("")
    with pytest.raises(ComputerPlanError):
        planner.plan("demo", plan_data={"goal": "demo", "steps": []})
    with pytest.raises(ComputerPlanError):
        planner.plan("demo", plan_data={"goal": "demo"})
    with pytest.raises(ComputerPlanError):
        planner.plan(
            "demo",
            plan_data={
                "goal": "demo",
                "steps": [{"type": "type_text", "target": "Name", "text": ""}],
            },
        )
    with pytest.raises(ComputerPlanError):
        planner.plan(
            "demo",
            plan_data={
                "goal": "demo",
                "steps": [{"type": "type_text", "target": "Name", "text": "a\nb"}],
            },
        )
    with pytest.raises(ComputerPlanError):
        planner.plan(
            "demo",
            plan_data={
                "goal": "demo",
                "steps": [{"type": "click", "target": ""}],
            },
        )
    with pytest.raises(ComputerPlanError):
        planner.plan(
            "demo",
            plan_data={
                "goal": "demo",
                "steps": [{"type": "scroll", "direction": "sideways"}],
            },
        )
    with pytest.raises(ComputerPlanError):
        planner.plan(
            "demo",
            plan_data={
                "goal": "demo",
                "steps": [
                    {"type": "observe", "action_id": "dup"},
                    {"type": "windows", "action_id": "dup"},
                ],
            },
        )
    too_many = [{"type": "observe"} for _ in range(MAX_PLAN_STEPS + 1)]
    with pytest.raises(ComputerPlanError):
        planner.plan("demo", plan_data={"goal": "demo", "steps": too_many})


def test_unknown_primitive_is_preserved_and_blocked():
    plan = ComputerPlanner().plan(
        "demo",
        plan_data={"goal": "demo", "steps": [{"type": "delete_file", "target": "/"}]},
    )
    assert plan.status == PlanStatus.BLOCKED.value
    assert plan.steps[0].type == "delete_file"
    assert plan.steps[0].safety_level == 3


def test_plan_carries_preconditions_postconditions_and_safety_reasons():
    plan = ComputerPlanner().plan("click Save")
    step = plan.steps[0]
    assert step.preconditions
    assert step.postconditions
    assert step.safety_reason
    assert step.requires_approval is True


def test_plan_attaches_mission12_context_evidence():
    class _Item:
        record_id = "ctx_1"
        authoritative = True
        category = "ongoing_work"
        provenance = "user_provided"
        project = "demo"
        score = 0.91

    class _Result:
        items = [_Item()]
        conflicts = []
        withheld = 1
        dropped_by_authority = 0
        error = ""

    class _Context:
        def retrieve_for_request(self, goal, *, project="", max_items=5):
            return _Result()

    plan = ComputerPlanner().plan("open notepad", project="demo", context=_Context())
    assert plan.context_refs == [
        {
            "id": "ctx_1",
            "category": "ongoing_work",
            "provenance": "user_provided",
            "project": "demo",
            "score": 0.91,
        }
    ]
    assert any("context:" in note for note in plan.notes)


def test_plan_from_steps_preserves_task_bindings():
    plan = ComputerPlanner().from_steps(
        "adapted",
        [{"type": "observe"}],
        task_id="task_1",
        source_task_id="task_1",
        source="mission11_approved_task_plan",
    )
    assert plan.task_id == "task_1"
    assert plan.source_task_id == "task_1"
    assert plan.source == "mission11_approved_task_plan"
