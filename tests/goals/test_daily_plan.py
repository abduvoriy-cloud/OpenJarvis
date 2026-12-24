"""Daily plan proposals: capacity, deferral, uncertainty and explicit edits."""

from __future__ import annotations

import pytest

from openjarvis.goals import (
    DailyPlanNotFoundError,
    GoalNotFoundError,
    GoalValidationError,
)


def _tasks_outline(count: int = 2, effort: float = 40.0, *, linked: bool = False) -> dict:
    tasks = []
    for index in range(1, count + 1):
        task = {
            "key": f"t{index}",
            "title": f"Calculate example {index}",
            "description": f"Calculate example number {index} using the calculator",
            "estimated_minutes": effort,
        }
        if not linked or index == 1:
            task["plan"] = {
                "actions": [
                    {
                        "action_id": "a1",
                        "tool": "calculator",
                        "arguments": {"expression": f"{index} + 1"},
                    }
                ]
            }
        if linked and index == 2:
            task["depends_on"] = ["t1"]
        tasks.append(task)
    return {"milestones": [{"title": "Independent calculations", "tasks": tasks}]}


def _prepare(env, outline: dict, *, title: str = "Daily plan goal", **kwargs):
    goal = env.make_goal(title=title, project_slugs=["demo"], **kwargs)
    proposal = env.service.propose_decomposition(goal["id"], outline)
    assert proposal["validation"]["valid"] is True, proposal["validation"]
    accepted = env.service.accept_proposal(proposal["id"])
    return goal, accepted


class TestDailyPlanProposal:
    def test_capacity_defers_items_instead_of_overloading(self, env) -> None:
        goal, accepted = _prepare(env, _tasks_outline(2, 40.0))
        plan = env.service.propose_daily_plan(available_minutes=50)
        assert plan["id"].startswith("dp_")
        assert plan["status"] == "proposed"
        assert plan["availability_known"] is True
        assert plan["availability_minutes"] == 50.0
        assert plan["within_availability"] is True
        assert plan["remaining_minutes"] == 10.0
        assert plan["planned_minutes_known"] == 40.0
        assert len(plan["items"]) == 1
        assert len(plan["deferred"]) == 1
        assert plan["deferred_for_capacity"] == 1
        assert plan["overload_prevented"] is True
        assert "insufficient remaining available time" in plan["deferred"][0]["defer_reason"]
        assert plan["proof_of_execution"] is False
        assert plan["auto_executed"] is False
        assert plan["auto_approved"] is False
        item = plan["items"][0]
        assert item["goal_id"] == goal["id"]
        assert item["expected_outcome"]
        assert item["estimated_minutes"] == 40.0
        assert item["auto_executed"] is False
        assert item["proof_of_execution"] is False
        assert item["ai_recommendation"] is None
        assert item["user_defined_priority"]["value"] == 3
        assert item["system_calculated_priority"]["factors"]
        assert item["importance"]["level"] == "medium"
        assert item["urgency"]["level"] == "none"
        assert plan["basis"]["sources"] == [
            "goals_store",
            "mission11_tasks",
            "mission13_operations_findings",
        ]
        assert goal["id"] in plan["basis"]["active_goal_ids"]
        assert accepted["task_ids"]

    def test_sufficient_capacity_keeps_all_items_and_sets_order(self, env) -> None:
        _prepare(env, _tasks_outline(2, 25.0))
        plan = env.service.propose_daily_plan(available_minutes=100)
        assert len(plan["items"]) == 2
        assert plan["deferred"] == []
        assert plan["remaining_minutes"] == 50.0
        assert plan["planned_minutes_known"] == 50.0
        assert [item["rank"] for item in plan["items"]] == [1, 2]
        assert [item["estimated_minutes"] for item in plan["items"]] == [25.0, 25.0]

    def test_unknown_availability_is_never_invented(self, env) -> None:
        _prepare(env, _tasks_outline(2, 40.0))
        plan = env.service.propose_daily_plan()
        assert plan["availability_known"] is False
        assert plan["availability_minutes"] is None
        assert plan["within_availability"] is None
        assert plan["remaining_minutes"] is None
        assert len(plan["items"]) == 2
        assert plan["deferred"] == []
        assert any("availability is not assumed" in note for note in plan["uncertainties"])
        assert plan["basis"]["availability_provided"] is False
        assert plan["planned_minutes_known"] == 80.0

    def test_invalid_inputs_are_rejected(self, env) -> None:
        goal = env.make_goal()
        with pytest.raises(GoalValidationError):
            env.service.propose_daily_plan(date="not-a-day")
        with pytest.raises(GoalValidationError):
            env.service.propose_daily_plan(available_minutes=-5)
        with pytest.raises(GoalNotFoundError):
            env.service.propose_daily_plan(goal_ids=["goal_missing"])
        assert env.service.list_daily_plans() == []
        assert goal["id"]

    def test_dependencies_are_reported_and_block_until_verified(self, env) -> None:
        goal, accepted = _prepare(env, _tasks_outline(2, 20.0, linked=True))
        task_id = accepted["task_ids"][0]
        plan = env.service.propose_daily_plan(available_minutes=120)
        by_kind = {item["kind"]: item for item in plan["items"]}
        deferred = plan["deferred"]
        assert len(plan["items"]) == 1
        assert len(deferred) == 1
        waiting = deferred[0]
        assert waiting["kind"] == "suggested_task"
        assert waiting["task_id"] == ""
        assert waiting["dependencies_remaining"] == 1
        assert waiting["dependencies"][0]["key"] == "t1"
        assert waiting["dependencies"][0]["task_id"] == task_id
        assert waiting["dependencies"][0]["resolved"] is False
        assert "waiting on 1 unresolved dependency" in waiting["defer_reason"]
        assert "SUGGESTED_ONLY_NOT_A_TASK" == waiting["execution"]
        assert by_kind["task"]["task_id"] == task_id

        # Complete the Mission 11 task explicitly; the milestone stays pending
        # so its second suggested task can become unblocked.
        env.task_service.run_task(task_id)
        assert env.task_service.get_task(task_id)["state"] == "COMPLETED"
        assert env.service.list_milestones(goal["id"])[0]["status"] == "pending"
        plan_after = env.service.propose_daily_plan(available_minutes=120)
        assert len(plan_after["items"]) == 1
        assert plan_after["deferred"] == []
        after = plan_after["items"][0]
        assert after["kind"] == "suggested_task"
        assert after["dependencies"][0]["resolved"] is True
        assert after["dependencies_remaining"] == 0

    def test_mission13_confirmed_blocker_defers_goal_items(self, env) -> None:
        _prepare(env, _tasks_outline(1, 20.0))
        env.engine.remember(
            "The reporting database is postgresql", category="decision", project="demo"
        )
        env.engine.remember(
            "The reporting database is sqlite", category="decision", project="demo"
        )
        plan = env.service.propose_daily_plan(available_minutes=120)
        assert plan["items"] == []
        assert len(plan["deferred"]) == 1
        item = plan["deferred"][0]
        assert item["blocked"] is True
        assert item["blocker_reasons"]
        assert "blocked:" in item["defer_reason"]
        assert any("unresolved_conflict" in text for text in item["blocker_reasons"])

    def test_pending_mission11_approvals_are_uncertainties_not_execution(self, env) -> None:
        goal = env.make_goal(title="Approval goal", project_slugs=["demo"])
        task = env.pending_task(task_id="task_pending_plan", project="demo")
        env.service.link_task(goal["id"], task["task_id"])
        assert task["state"] == "APPROVAL_REQUIRED"
        plan = env.service.propose_daily_plan(available_minutes=60)
        # A pending approval is a Mission 13 confirmed blocker, so the item is
        # deferred with the reason and the uncertainty recorded explicitly.
        assert plan["items"] == []
        assert len(plan["deferred"]) == 1
        item = plan["deferred"][0]
        assert item["task_id"] == task["task_id"]
        assert item["execution"] == "DRAFT_ONLY_REQUIRES_USER_APPROVAL_AND_RUN"
        assert item["blocked"] is True
        assert "approval pending" in item["defer_reason"].lower()
        assert any("pending approval" in text for text in item["uncertainties"])
        result = env.service.accept_daily_plan(plan["id"])
        assert result["auto_approved"] is False
        assert result["auto_executed"] is False
        still = env.task_service.get_task(task["task_id"])
        assert still["state"] == "APPROVAL_REQUIRED"
        assert still["pending_approvals"]

    def test_accepted_plan_is_not_proof_of_execution(self, env) -> None:
        goal, accepted = _prepare(env, _tasks_outline(1, 20.0))
        plan = env.service.propose_daily_plan(available_minutes=60)
        accepted_plan = env.service.accept_daily_plan(plan["id"])
        assert accepted_plan["accepted"] is True
        assert accepted_plan["auto_executed"] is False
        assert accepted_plan["auto_approved"] is False
        assert "does not approve or execute" in accepted_plan["note"]
        assert env.service.get_daily_plan(plan["id"])["status"] == "accepted"
        task = env.task_service.get_task(accepted["task_ids"][0])
        assert task["state"] not in {"COMPLETED", "RUNNING"}
        assert task.get("receipts", []) == []
        progress = env.service.goal_progress(goal["id"])
        assert progress["progress_status"] == "not_started"
        assert progress["verified_accomplishments"] == []
        assert progress["evidence_classification"] == "unknown_progress"

    def test_daily_plan_filters_goal_and_lists_by_date(self, env) -> None:
        goal_a, _ = _prepare(env, _tasks_outline(1, 10.0), title="Goal A")
        goal_b = env.make_goal(title="Goal B", project_slugs=["demo"])
        env.service.add_milestone(goal_b["id"], title="Milestone B", estimated_minutes=15)
        plan = env.service.propose_daily_plan(
            date="2026-12-21", available_minutes=60, goal_ids=[goal_a["id"]]
        )
        assert plan["date"] == "2026-12-21"
        assert all(item["goal_id"] == goal_a["id"] for item in plan["items"])
        other = env.service.propose_daily_plan(
            date="2026-12-22", available_minutes=60, goal_ids=[goal_b["id"]]
        )
        assert env.service.list_daily_plans(date="2026-12-21") == [plan]
        assert [p["id"] for p in env.service.list_daily_plans(date="2026-12-22")] == [other["id"]]
        assert len(env.service.list_daily_plans()) == 2
        with pytest.raises(DailyPlanNotFoundError):
            env.service.get_daily_plan("dp_missing")


class TestDailyPlanEditing:
    def test_edit_reorder_defer_restore_remove_and_availability(self, env) -> None:
        _prepare(env, _tasks_outline(2, 25.0))
        plan = env.service.propose_daily_plan(available_minutes=100)
        first, second = [item["item_id"] for item in plan["items"]]
        reordered = env.service.edit_daily_plan(plan["id"], order=[second, first])
        assert [item["item_id"] for item in reordered["plan"]["items"]] == [second, first]
        assert [item["rank"] for item in reordered["plan"]["items"]] == [1, 2]

        deferred = env.service.edit_daily_plan(
            plan["id"], deferred_item_ids=[second], note="later today"
        )
        remaining = [item["item_id"] for item in deferred["plan"]["items"]]
        assert remaining == [first]
        assert [item["item_id"] for item in deferred["plan"]["deferred"]] == [second]
        assert "deferred by explicit user edit" in deferred["plan"]["deferred"][0]["defer_reason"]
        assert deferred["auto_executed"] is False

        restored = env.service.edit_daily_plan(plan["id"], restored_item_ids=[second])
        assert {item["item_id"] for item in restored["plan"]["items"]} == {first, second}

        removed = env.service.edit_daily_plan(
            plan["id"], removed_item_ids=[first], note="not today"
        )
        assert [item["item_id"] for item in removed["plan"]["items"]] == [second]
        assert removed["plan"]["deferred"][0]["item_id"] == first
        assert "removed by explicit user edit" in removed["plan"]["deferred"][0]["defer_reason"]
        assert "not today" in removed["plan"]["deferred"][0]["defer_reason"]

        tightened = env.service.edit_daily_plan(
            plan["id"], availability_minutes=10
        )
        assert tightened["plan"]["availability_known"] is True
        assert tightened["plan"]["within_availability"] is False
        assert tightened["plan"]["remaining_minutes"] == 0.0
        assert tightened["plan"]["planned_minutes_known"] == 25.0

        cleared = env.service.edit_daily_plan(plan["id"], availability_minutes=None)
        assert cleared["plan"]["availability_known"] is False
        assert cleared["plan"]["availability_minutes"] is None
        assert cleared["plan"]["within_availability"] is None
        stored_goal_progress = env.service.goal_progress(
            cleared["plan"]["items"][0]["goal_id"]
        )
        assert stored_goal_progress["progress_status"] == "not_started"

    def test_edit_validation_and_state_rules(self, env) -> None:
        _prepare(env, _tasks_outline(2, 25.0))
        plan = env.service.propose_daily_plan(available_minutes=100)
        ids = [item["item_id"] for item in plan["items"]]
        with pytest.raises(GoalValidationError, match="exactly once"):
            env.service.edit_daily_plan(plan["id"], order=[ids[0]])
        with pytest.raises(GoalValidationError, match="exactly once"):
            env.service.edit_daily_plan(plan["id"], order=[ids[0], ids[0]])
        with pytest.raises(GoalValidationError, match="Unknown plan item"):
            env.service.edit_daily_plan(plan["id"], deferred_item_ids=["no-such-item"])
        assert [item["item_id"] for item in env.service.get_daily_plan(plan["id"])["items"]] == ids
        env.service.accept_daily_plan(plan["id"])
        with pytest.raises(GoalValidationError, match="only proposed"):
            env.service.edit_daily_plan(plan["id"], order=list(reversed(ids)))
        with pytest.raises(GoalValidationError, match="only proposed"):
            env.service.accept_daily_plan(plan["id"])
