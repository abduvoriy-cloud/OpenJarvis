"""Goal lifecycle, validation, parent rules and durable persistence."""

from __future__ import annotations

import pytest

from openjarvis.goals import (
    GOAL_STATUS_ACTIVE,
    GOAL_STATUS_ARCHIVED,
    GOAL_STATUS_COMPLETED,
    GOAL_STATUS_PAUSED,
    GoalNotFoundError,
    GoalService,
    GoalStore,
    GoalValidationError,
    MilestoneNotFoundError,
)


class TestGoalCreation:
    def test_create_goal_records_all_explicit_fields(self, env) -> None:
        goal = env.make_goal(
            title="Launch a personal finance tracker",
            description="Track spending and savings",
            purpose="Make monthly decisions from facts",
            category="finance",
            level="long_term",
            priority=2,
            target_date="2027-06-30",
            project_slugs=["PersonalFinance"],
        )
        assert goal["id"].startswith("goal_")
        assert goal["title"] == "Launch a personal finance tracker"
        assert goal["description"] == "Track spending and savings"
        assert goal["purpose"] == "Make monthly decisions from facts"
        assert goal["category"] == "finance"
        assert goal["level"] == "long_term"
        assert goal["priority"] == 2
        assert goal["priority_label"] == "high"
        assert goal["status"] == GOAL_STATUS_ACTIVE
        assert goal["target_date"] == "2027-06-30T00:00:00Z"
        assert goal["target_date_epoch"] > 0
        assert goal["project_slugs"] == ["personalfinance"]
        assert goal["parent_id"] == ""
        assert goal["created_at"] > 0
        assert goal["created_at_iso"]
        assert goal["updated_at"] == goal["created_at"]
        assert goal["source"] == "user_defined"
        assert goal["provenance"] == "user_provided"

    def test_no_target_date_is_not_invented(self, env) -> None:
        goal = env.make_goal()
        assert goal["target_date"] is None
        assert goal["target_date_epoch"] == 0.0
        detail = env.service.get_goal(goal["id"])
        unknowns = " ".join(detail["summary"]["unknowns"]).lower()
        assert "no explicit target date" in unknowns
        assert "none was invented" in unknowns

    def test_created_goals_have_unique_stable_ids(self, env) -> None:
        first = env.make_goal(title="First goal")
        second = env.make_goal(title="Second goal")
        assert first["id"] != second["id"]
        assert env.service.get_goal(first["id"])["goal_id"] == first["id"]
        assert env.service.get_goal(second["id"])["goal_id"] == second["id"]

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"title": "   "},
            {"title": "Bad priority", "priority": 0},
            {"title": "Bad priority", "priority": 6},
            {"title": "Bad priority", "priority": "urgent"},
            {"title": "Bad level", "level": "decade"},
            {"title": "Bad date", "target_date": "next Friday"},
        ],
    )
    def test_invalid_goal_inputs_are_rejected(self, env, kwargs) -> None:
        with pytest.raises(GoalValidationError):
            env.service.create_goal(**kwargs)

    def test_duplicate_title_under_same_parent_is_rejected(self, env) -> None:
        first = env.make_goal(title="Write a book")
        with pytest.raises(GoalValidationError, match="already exists"):
            env.make_goal(title="  write a BOOK ")
        second = env.make_goal(title="Different goal")
        assert first["id"] != second["id"]

    def test_same_title_under_different_parent_is_allowed(self, env) -> None:
        parent_a = env.make_goal(title="Parent A")
        parent_b = env.make_goal(title="Parent B")
        child_a = env.make_goal(title="Plan milestones", parent_id=parent_a["id"])
        child_b = env.make_goal(title="Plan milestones", parent_id=parent_b["id"])
        assert child_a["parent_id"] == parent_a["id"]
        assert child_b["parent_id"] == parent_b["id"]

    def test_archived_title_can_be_reused(self, env) -> None:
        first = env.make_goal(title="Old attempt")
        env.service.archive_goal(first["id"], reason="starting over")
        second = env.make_goal(title="Old attempt")
        assert second["id"] != first["id"]
        assert second["status"] == GOAL_STATUS_ACTIVE

    def test_unknown_task_link_is_rejected_on_create(self, env) -> None:
        with pytest.raises(GoalValidationError, match="Unknown Mission 11 task"):
            env.make_goal(task_ids=["task_missing"])


class TestParentValidation:
    def test_missing_parent_is_rejected(self, env) -> None:
        with pytest.raises(GoalValidationError, match="Parent goal not found"):
            env.make_goal(title="Orphan", parent_id="goal_missing")

    def test_self_parent_is_rejected_on_update(self, env) -> None:
        goal = env.make_goal()
        with pytest.raises(GoalValidationError, match="own parent"):
            env.service.update_goal(goal["id"], parent_id=goal["id"])

    def test_cycle_is_rejected(self, env) -> None:
        root = env.make_goal(title="Root")
        child = env.make_goal(title="Child", parent_id=root["id"])
        with pytest.raises(GoalValidationError, match="cycle"):
            env.service.update_goal(root["id"], parent_id=child["id"])

    def test_archived_parent_is_rejected(self, env) -> None:
        parent = env.make_goal(title="Old parent")
        env.service.archive_goal(parent["id"])
        with pytest.raises(GoalValidationError, match="archived"):
            env.make_goal(title="New child", parent_id=parent["id"])

    def test_child_goals_are_listed_in_detail(self, env) -> None:
        parent = env.make_goal(title="Parent")
        child = env.make_goal(title="Child", parent_id=parent["id"])
        detail = env.service.get_goal(parent["id"])
        assert [item["goal_id"] for item in detail["child_goals"]] == [child["id"]]


class TestGoalUpdatesAndTransitions:
    def test_update_is_explicit_and_reports_changes(self, env) -> None:
        goal = env.make_goal(title="Draft goal", priority=4)
        env.clock.advance(60)
        unchanged = env.service.update_goal(goal["id"], title="Draft goal")
        assert unchanged["changed"] is False
        assert unchanged["changes"] == {}
        updated = env.service.update_goal(
            goal["id"],
            title="Refined goal",
            priority=1,
            target_date="2027-01-15",
            project_slugs=["demo"],
        )
        assert updated["changed"] is True
        assert updated["goal"]["title"] == "Refined goal"
        assert updated["goal"]["priority"] == 1
        assert updated["goal"]["priority_label"] == "highest"
        assert updated["goal"]["target_date"] == "2027-01-15T00:00:00Z"
        assert updated["goal"]["updated_at"] > goal["updated_at"]
        assert set(updated["changes"]) == {
            "title",
            "priority",
            "priority_label",
            "target_date",
            "target_date_epoch",
            "project_slugs",
        }

    def test_update_rejects_status_fields_and_unknown_task_links(self, env) -> None:
        goal = env.make_goal()
        with pytest.raises(GoalValidationError, match="Unsupported goal field"):
            env.service.update_goal(goal["id"], status="paused")
        with pytest.raises(GoalValidationError, match="Unknown Mission 11 task"):
            env.service.link_task(goal["id"], "task_missing")

    def test_update_rejects_duplicate_title_with_same_parent(self, env) -> None:
        first = env.make_goal(title="Alpha")
        second = env.make_goal(title="Beta")
        with pytest.raises(GoalValidationError, match="already exists"):
            env.service.update_goal(second["id"], title="alpha")
        assert first["title"] == "Alpha"

    def test_pause_resume_complete_archive_transitions(self, env) -> None:
        goal = env.make_goal()
        paused = env.service.pause_goal(goal["id"], reason="travel")
        assert paused["status"] == GOAL_STATUS_PAUSED
        assert paused["paused_at"] > 0
        with pytest.raises(GoalValidationError, match="Only active goals can be paused"):
            env.service.pause_goal(goal["id"])
        resumed = env.service.resume_goal(goal["id"])
        assert resumed["status"] == GOAL_STATUS_ACTIVE
        assert resumed["paused_at"] == 0.0
        with pytest.raises(GoalValidationError, match="Only paused goals can be resumed"):
            env.service.resume_goal(goal["id"])
        completed = env.service.complete_goal(goal["id"], note="self-confirmed")
        assert completed["status"] == GOAL_STATUS_COMPLETED
        assert completed["completed_at"] > 0
        assert completed["goal_completion_user_confirmed"] is True
        with pytest.raises(GoalValidationError, match="completed"):
            env.service.update_goal(goal["id"], title="Changed after completion")
        archived = env.service.archive_goal(goal["id"], reason="cleanup")
        assert archived["status"] == GOAL_STATUS_ARCHIVED
        assert archived["status_before_archive"] == GOAL_STATUS_COMPLETED
        with pytest.raises(GoalValidationError, match="archived"):
            env.service.update_goal(goal["id"], title="Changed after archive")
        with pytest.raises(GoalValidationError, match="archived"):
            env.service.archive_goal(goal["id"])

    def test_missing_goal_raises_not_found(self, env) -> None:
        with pytest.raises(GoalNotFoundError):
            env.service.get_goal("goal_missing")
        with pytest.raises(GoalNotFoundError):
            env.service.pause_goal("goal_missing")
        with pytest.raises(MilestoneNotFoundError):
            env.service.complete_milestone("ms_missing", user_confirmed=True, note="x")

    def test_audit_records_explicit_actions(self, env) -> None:
        goal = env.make_goal()
        env.service.pause_goal(goal["id"], reason="test")
        env.service.resume_goal(goal["id"])
        audit = env.store.read()["audit"]
        types = [event["type"] for event in audit]
        assert "goal_created" in types
        assert "goal_paused" in types
        assert "goal_resumed" in types
        paused = next(event for event in audit if event["type"] == "goal_paused")
        assert paused["user_action"] is True
        assert paused["reason"] == "test"


class TestMilestonesAndLinks:
    def test_add_milestone_and_validate_target_date(self, env) -> None:
        goal = env.make_goal(target_date="2027-03-01")
        milestone = env.service.add_milestone(
            goal["id"],
            title="First milestone",
            description="Something concrete",
            target_date="2027-02-01",
            estimated_minutes=90,
        )
        assert milestone["id"].startswith("ms_")
        assert milestone["status"] == "pending"
        assert milestone["order"] == 1
        assert milestone["estimated_minutes"] == 90.0
        assert milestone["target_date"] == "2027-02-01T00:00:00Z"
        assert milestone["completion_evidence"] == []
        assert milestone["linked_task_ids"] == []
        with pytest.raises(GoalValidationError, match="already exists"):
            env.service.add_milestone(goal["id"], title=" first MILESTONE ")
        with pytest.raises(GoalValidationError, match="after the parent goal target"):
            env.service.add_milestone(
                goal["id"], title="Too late", target_date="2027-04-01"
            )
        with pytest.raises(GoalValidationError):
            env.service.add_milestone(goal["id"], title="Bad effort", estimated_minutes=-5)

    def test_archived_goal_cannot_receive_milestones(self, env) -> None:
        goal = env.make_goal()
        env.service.archive_goal(goal["id"])
        with pytest.raises(GoalValidationError, match="archived"):
            env.service.add_milestone(goal["id"], title="Late milestone")

    def test_link_task_validates_existence_duplicates_and_milestones(self, env) -> None:
        goal = env.make_goal()
        other = env.make_goal(title="Other goal")
        milestone = env.service.add_milestone(goal["id"], title="Build")
        other_ms = env.service.add_milestone(other["id"], title="Other milestone")
        task = env.pending_task(task_id="task_link_1")
        linked = env.service.link_task(goal["id"], task["task_id"], milestone_id=milestone["id"])
        assert linked["task_id"] == task["task_id"]
        assert task["task_id"] in linked["task_ids"]
        assert linked["auto_executed"] is False
        assert linked["auto_approved"] is False
        milestones = env.service.list_milestones(goal["id"])
        assert milestones[0]["linked_task_ids"] == [task["task_id"]]
        with pytest.raises(GoalValidationError, match="already linked"):
            env.service.link_task(goal["id"], task["task_id"])
        with pytest.raises(GoalValidationError, match="already linked to goal"):
            env.service.link_task(other["id"], task["task_id"])
        task2 = env.pending_task(task_id="task_link_2", target=env.allowed / "b.txt")
        with pytest.raises(GoalValidationError, match="does not belong"):
            env.service.link_task(goal["id"], task2["task_id"], milestone_id=other_ms["id"])
        with pytest.raises(GoalValidationError, match="must not be empty"):
            env.service.link_task(goal["id"], "  ")

    def test_milestones_are_ordered(self, env) -> None:
        goal = env.make_goal()
        first = env.service.add_milestone(goal["id"], title="One")
        second = env.service.add_milestone(goal["id"], title="Two")
        assert [ms["id"] for ms in env.service.list_milestones(goal["id"])] == [
            first["id"],
            second["id"],
        ]
        assert second["order"] == 2


class TestPersistence:
    def test_goals_survive_service_restart(self, env) -> None:
        goal = env.make_goal(
            title="Persistent goal",
            description="Should survive restart",
            priority=2,
            project_slugs=["demo"],
        )
        env.service.add_milestone(goal["id"], title="Milestone one")
        restarted = GoalService(
            store=GoalStore(env.goals_path),
            task_service=env.task_service,
            context_engine=env.engine,
            now=env.clock,
        )
        detail = restarted.get_goal(goal["id"])
        assert detail["goal"]["title"] == "Persistent goal"
        assert detail["goal"]["description"] == "Should survive restart"
        assert detail["goal"]["priority"] == 2
        assert [ms["title"] for ms in detail["milestones"]] == ["Milestone one"]
        assert [item["goal_id"] for item in restarted.list_goals()] == [goal["id"]]
