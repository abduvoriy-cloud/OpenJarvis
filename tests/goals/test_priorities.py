"""Transparent deterministic priorities and authoritative user overrides."""

from __future__ import annotations

import copy

import pytest

from openjarvis.goals import GoalValidationError, WEIGHTS, evaluate_item, rank_items


class TestPriorityEngine:
    def test_user_priority_dominates_and_order_is_deterministic(self) -> None:
        now = 1_800_000_000.0
        items = [
            {
                "id": "urgent-but-low",
                "kind": "task",
                "title": "Urgent low priority",
                "user_priority": 5,
                "deadline_epoch": now - 3600,
                "goal_priority": 5,
            },
            {
                "id": "important-no-deadline",
                "kind": "task",
                "title": "Important without a deadline",
                "user_priority": 1,
                "deadline_epoch": 0,
                "goal_priority": 1,
            },
            {
                "id": "medium-overdue",
                "kind": "task",
                "title": "Medium overdue",
                "user_priority": 3,
                "deadline_epoch": now - 3600,
                "goal_priority": 3,
            },
            {
                "id": "medium-soon",
                "kind": "task",
                "title": "Medium due soon",
                "user_priority": 3,
                "deadline_epoch": now + 3600,
                "goal_priority": 3,
            },
        ]
        first = rank_items(items, now=now)
        second = rank_items(list(reversed(copy.deepcopy(items))), now=now)
        ids = [item["id"] for item in first["items"]]
        assert ids == ["important-no-deadline", "medium-overdue", "medium-soon", "urgent-but-low"]
        assert ids == [item["id"] for item in second["items"]]
        assert first["deterministic"] is True
        assert first["llm_used"] is False
        assert first["ai_recommendation_used"] is False
        assert first["weights"] == WEIGHTS
        assert [item["rank"] for item in first["items"]] == [1, 2, 3, 4]
        assert len(first["comparisons"]) == 3
        assert all(item["auto_executed"] is False for item in first["items"])

    def test_importance_and_urgency_are_separate(self) -> None:
        now = 1_800_000_000.0
        important = evaluate_item(
            {
                "id": "important",
                "kind": "goal",
                "title": "Important",
                "user_priority": 1,
                "goal_priority": 1,
                "deadline_epoch": 0,
            },
            now=now,
        )
        urgent = evaluate_item(
            {
                "id": "urgent",
                "kind": "task",
                "title": "Urgent",
                "user_priority": 5,
                "goal_priority": 5,
                "deadline_epoch": now + 600,
            },
            now=now,
        )
        assert important["importance"]["level"] == "highest"
        assert important["urgency"]["level"] == "none"
        assert urgent["importance"]["level"] == "lowest"
        assert urgent["urgency"]["level"] == "due_soon"
        important_factors = {
            f["factor"]: f
            for f in important["system_calculated_priority"]["factors"]
        }
        urgent_factors = {
            f["factor"]: f
            for f in urgent["system_calculated_priority"]["factors"]
        }
        # Urgency is shown separately from importance and never overrides the
        # user's stated priority in the ranking order.
        assert important_factors["deadline_urgency"]["contribution"] == 0.0
        assert urgent_factors["deadline_urgency"]["contribution"] > 0.0
        assert important["system_calculated_priority"]["score"] > urgent["system_calculated_priority"]["score"]

    def test_factors_are_explicit_and_cover_dependency_blocker_effort(self) -> None:
        now = 1_800_000_000.0
        item = evaluate_item(
            {
                "id": "dependent",
                "kind": "task",
                "title": "Dependent task",
                "user_priority": 3,
                "goal_priority": 2,
                "deadline_epoch": now + 3 * 86400,
                "blocked": True,
                "dependencies_remaining": 2,
                "unlocks": 5,
                "estimated_minutes": 45.0,
            },
            now=now,
            available_minutes=30,
        )
        factors = {
            factor["factor"]: factor
            for factor in item["system_calculated_priority"]["factors"]
        }
        assert set(factors) >= {
            "user_priority",
            "goal_alignment",
            "deadline_urgency",
            "dependency_penalty",
            "unlock_bonus",
            "effort_fit",
        }
        assert factors["user_priority"]["contribution"] == 30.0
        assert factors["goal_alignment"]["contribution"] == 16.0
        assert factors["deadline_urgency"]["contribution"] == 20.0
        assert factors["dependency_penalty"]["contribution"] == -15.0
        assert factors["unlock_bonus"]["contribution"] == 9.0  # capped at 3 unlocks
        assert factors["effort_fit"]["contribution"] == -10.0
        assert item["system_calculated_priority"]["score"] == 50.0
        assert item["recommended_priority"]["source"] == "rule_based_recommendation"
        assert "never overrides" in item["recommended_priority"]["rationale"]
        assert item["ai_recommendation"] is None
        assert "user_defined_priority" in item
        assert "system_calculated_priority" in item

    def test_unknown_effort_and_availability_are_reported_not_invented(self) -> None:
        now = 1_800_000_000.0
        no_availability = evaluate_item(
            {"id": "a", "kind": "task", "title": "A", "user_priority": 3},
            now=now,
        )
        assert any("available time was not provided" in text for text in no_availability["uncertainties"])
        unknown_effort = evaluate_item(
            {"id": "a", "kind": "task", "title": "A", "user_priority": 3},
            now=now,
            available_minutes=30,
        )
        assert any("effort is unknown" in text for text in unknown_effort["uncertainties"])
        factors = {f["factor"] for f in unknown_effort["system_calculated_priority"]["factors"]}
        assert "effort_fit" not in factors

    def test_effort_fit_bonus_and_dependency_penalty(self) -> None:
        now = 1_800_000_000.0
        fitting = evaluate_item(
            {"id": "fit", "kind": "milestone", "title": "Fit", "estimated_minutes": 20},
            now=now,
            available_minutes=30,
        )
        overflow = evaluate_item(
            {"id": "over", "kind": "milestone", "title": "Over", "estimated_minutes": 60},
            now=now,
            available_minutes=30,
        )
        assert fitting["system_calculated_priority"]["score"] == overflow["system_calculated_priority"]["score"] + 15.0
        blocked = evaluate_item(
            {"id": "blocked", "kind": "task", "title": "Blocked", "blocked": True},
            now=now,
        )
        assert blocked["system_calculated_priority"]["score"] == 15.0  # 30 default - 15 penalty

    def test_user_override_changes_effective_priority_and_source(self) -> None:
        item = evaluate_item(
            {
                "id": "t1",
                "kind": "task",
                "title": "Task",
                "goal_priority": 3,
                "override_priority": 1,
                "override_reason": "user says now",
            },
            now=1_800_000_000.0,
        )
        assert item["user_priority"]["value"] == 1
        assert item["user_priority"]["source"] == "user_override"
        assert item["user_priority"]["override_reason"] == "user says now"


class TestServicePriorities:
    def test_service_ranking_includes_goals_milestones_and_tasks(self, env) -> None:
        goal = env.make_goal(title="Demo goal", priority=2, project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="Demo milestone", estimated_minutes=30)
        task = env.pending_task(task_id="task_demo_1", project="demo")
        env.service.link_task(goal["id"], task["task_id"])
        data = env.service.priorities(available_minutes=60)
        assert data["kind"] == "priority_ranking"
        assert data["deterministic"] is True
        assert data["llm_used"] is False
        assert data["counts"] == {"items": 3, "goals": 1, "milestones": 1, "tasks": 1}
        assert data["available_minutes"] == 60.0
        by_id = {item["id"]: item for item in data["items"]}
        goal_item = by_id[goal["id"]]
        assert goal_item["user_defined_priority"]["value"] == 2
        assert goal_item["user_defined_priority"]["source"] == "user_defined_goal_priority"
        milestone_item = next(item for item in data["items"] if item["kind"] == "milestone")
        assert milestone_item["user_defined_priority"]["source"] == "inherited_from_goal"
        task_item = by_id[task["task_id"]]
        assert task_item["user_defined_priority"]["source"] == "inherited_from_goal"
        assert all(item["ai_recommendation"] is None for item in data["items"])

    def test_user_override_is_authoritative_over_system_score(self, env) -> None:
        goal = env.make_goal(title="Goal", priority=3, project_slugs=["demo"])
        task = env.pending_task(task_id="task_override", project="demo")
        env.service.link_task(goal["id"], task["task_id"])
        before = env.service.priorities()
        task_before = next(item for item in before["items"] if item["id"] == task["task_id"])
        assert task_before["user_priority"]["source"] == "inherited_from_goal"
        env.service.set_priority_override(task["task_id"], 5, reason="later")
        after = env.service.priorities()
        assert after["items"][0]["kind"] == "goal"
        task_after = next(item for item in after["items"] if item["id"] == task["task_id"])
        assert task_after["user_priority"]["value"] == 5
        assert task_after["user_priority"]["source"] == "user_override"
        assert task_after["user_priority"]["override_reason"] == "later"
        # A system recommendation may be higher than p5, but the user value stays 5.
        assert task_after["user_defined_priority"]["value"] == 5
        env.service.set_priority_override(task["task_id"], 1, reason="now first")
        promoted = env.service.priorities()
        assert promoted["items"][0]["id"] == task["task_id"]
        assert promoted["items"][0]["user_priority"]["value"] == 1
        cleared = env.service.clear_priority_override(task["task_id"])
        assert cleared["cleared"] is True
        assert env.service.priority_overrides() == {}
        again = env.service.priorities()
        task_again = next(item for item in again["items"] if item["id"] == task["task_id"])
        assert task_again["user_priority"]["source"] == "inherited_from_goal"
        assert task_again["user_priority"]["value"] == 3

    def test_override_validates_task_priority_and_clear_noop(self, env) -> None:
        with pytest.raises(GoalValidationError, match="Unknown Mission 11 task"):
            env.service.set_priority_override("task_missing", 1)
        task = env.pending_task(task_id="task_validate", project="demo")
        with pytest.raises(GoalValidationError):
            env.service.set_priority_override(task["task_id"], 0)
        with pytest.raises(GoalValidationError, match="must not be empty"):
            env.service.set_priority_override("  ", 1)
        assert env.service.clear_priority_override(task["task_id"])["cleared"] is False

    def test_priority_filters_and_invalid_availability(self, env) -> None:
        goal_a = env.make_goal(title="Alpha goal", project_slugs=["alpha"], priority=1)
        env.make_goal(title="Beta goal", project_slugs=["beta"], priority=2)
        env.service.add_milestone(goal_a["id"], title="Alpha milestone")
        by_project = env.service.priorities(project="alpha")
        assert by_project["counts"]["goals"] == 1
        assert all(item["goal_id"] == goal_a["id"] for item in by_project["items"])
        no_tasks = env.service.priorities(include_tasks=False)
        assert no_tasks["counts"]["tasks"] == 0
        with pytest.raises(GoalValidationError):
            env.service.priorities(available_minutes=-10)
        with pytest.raises(Exception):
            env.service.priorities(goal_id="goal_missing")
