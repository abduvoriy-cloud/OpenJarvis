"""Focus sessions: explicit lifecycle, persistence, and no automatic completion."""

from __future__ import annotations

import pytest

from openjarvis.goals import (
    FocusSessionError,
    GoalNotFoundError,
    GoalService,
    GoalStore,
    GoalValidationError,
)


class TestFocusLifecycle:
    def test_start_status_finish_history(self, env) -> None:
        goal = env.make_goal(title="Focus goal")
        milestone = env.service.add_milestone(goal["id"], title="Focus milestone")
        started = env.service.start_focus(
            goal_id=goal["id"], milestone_id=milestone["id"], notes="deep work"
        )
        assert started["id"].startswith("focus_")
        assert started["state"] == "active"
        assert started["goal_id"] == goal["id"]
        assert started["milestone_id"] == milestone["id"]
        assert started["notes"] == "deep work"
        assert started["persisted"] is True
        assert started["auto_executed"] is False
        assert started["auto_approved"] is False
        assert started["task_auto_completed"] is False
        assert started["outcome_is_verified"] is False

        env.clock.advance(600)
        status = env.service.focus_status()
        assert status["active"] is True
        assert status["active_sessions"] == 1
        assert status["session"]["id"] == started["id"]
        assert status["session"]["elapsed_seconds"] == 600.0
        assert status["session"]["elapsed_minutes"] == 10.0
        assert status["task_auto_completed"] is False

        by_id = env.service.focus_status(started["id"])
        assert by_id["active"] is True
        assert by_id["session"]["id"] == started["id"]

        finished = env.service.finish_focus(
            started["id"],
            outcome="Outlined the next milestone",
            notes="stopped at a clean point",
        )
        assert finished["state"] == "completed"
        assert finished["duration_seconds"] == 600.0
        assert finished["duration_minutes"] == 10.0
        assert finished["end_time"] > finished["start_time"]
        assert finished["user_reported_outcome"] == "Outlined the next milestone"
        assert finished["outcome_classification"] == "user_reported_not_verified"
        assert finished["outcome_is_verified"] is False
        assert finished["task_auto_completed"] is False
        assert finished["auto_executed"] is False
        assert finished["progress_recorded"] is False
        assert "stopped at a clean point" in finished["notes"]
        assert "not independently verified" in finished["note"]
        assert env.service.focus_status()["active"] is False
        assert env.service.focus_status()["session"] is None

        history = env.service.focus_history()
        assert [item["id"] for item in history] == [started["id"]]
        assert history[0]["state"] == "completed"
        assert env.service.focus_history(goal_id=goal["id"]) == history
        assert env.service.focus_history(task_id="task_other") == []
        assert env.service.focus_history(limit=1) == history

    def test_only_one_active_session_is_allowed(self, env) -> None:
        first = env.service.start_focus(project="demo")
        with pytest.raises(FocusSessionError, match="already exists"):
            env.service.start_focus(project="demo")
        with pytest.raises(FocusSessionError, match="Finish it explicitly"):
            env.service.start_focus(goal_id=env.make_goal()["id"])
        assert env.service.focus_status()["session"]["id"] == first["id"]
        env.service.finish_focus(first["id"], interrupted=True)
        second = env.service.start_focus(project="demo")
        assert second["id"] != first["id"]

    def test_interrupted_session_is_marked_explicitly(self, env) -> None:
        session = env.service.start_focus(project="demo")
        env.clock.advance(120)
        finished = env.service.finish_focus(session["id"], interrupted=True)
        assert finished["state"] == "interrupted"
        assert finished["possibly_interrupted"] is True
        assert finished["duration_seconds"] == 120.0
        assert finished["duration_minutes"] == 2.0
        with pytest.raises(FocusSessionError, match="already interrupted"):
            env.service.finish_focus(session["id"])

    def test_invalid_associations_are_rejected(self, env) -> None:
        with pytest.raises(FocusSessionError, match="must be associated"):
            env.service.start_focus()
        with pytest.raises(GoalNotFoundError, match="Goal not found"):
            env.service.start_focus(goal_id="goal_missing")
        with pytest.raises(GoalValidationError, match="project slug"):
            env.service.start_focus(project="Not A Slug!")
        goal = env.make_goal(title="Goal one")
        other = env.make_goal(title="Goal two")
        milestone = env.service.add_milestone(goal["id"], title="Milestone")
        with pytest.raises(GoalValidationError, match="belongs to goal"):
            env.service.start_focus(goal_id=other["id"], milestone_id=milestone["id"])
        with pytest.raises(GoalValidationError, match="Unknown Mission 11 task"):
            env.service.start_focus(task_id="task_missing")
        with pytest.raises(FocusSessionError):
            env.service.focus_status("focus_missing")
        with pytest.raises(FocusSessionError):
            env.service.finish_focus("focus_missing")

    def test_archived_goal_cannot_start_focus(self, env) -> None:
        goal = env.make_goal()
        env.service.archive_goal(goal["id"])
        with pytest.raises(GoalValidationError, match="archived"):
            env.service.start_focus(goal_id=goal["id"])

    def test_task_association_inherits_project_and_never_completes_task(self, env) -> None:
        goal = env.make_goal(title="Task focus", project_slugs=["demo"])
        outline = {
            "milestones": [
                {
                    "title": "Calculate",
                    "tasks": [
                        {
                            "key": "t1",
                            "title": "Calculate six times seven",
                            "description": "Calculate six times seven with the calculator",
                            "plan": {
                                "actions": [
                                    {
                                        "action_id": "a1",
                                        "tool": "calculator",
                                        "arguments": {"expression": "6 * 7"},
                                    }
                                ]
                            },
                        }
                    ],
                }
            ]
        }
        proposal = env.service.propose_decomposition(goal["id"], outline)
        accepted = env.service.accept_proposal(proposal["id"])
        task_id = accepted["task_ids"][0]
        session = env.service.start_focus(task_id=task_id)
        assert session["task_id"] == task_id
        assert session["project"] == "demo"
        env.clock.advance(300)
        finished = env.service.finish_focus(session["id"], outcome="I finished the calculation")
        assert finished["task_auto_completed"] is False
        bundle = env.task_service.get_task(task_id)
        assert bundle["state"] not in {"COMPLETED", "RUNNING"}
        assert bundle.get("receipts", []) == []
        progress = env.service.goal_progress(goal["id"])
        assert progress["progress_status"] == "not_started"
        assert progress["evidence_classification"] == "unknown_progress"
        assert progress["verified_accomplishments"] == []
        assert progress["user_reported_progress"] == []


class TestFocusPersistence:
    def test_active_session_persists_across_restart_until_explicit_finish(self, env) -> None:
        goal = env.make_goal(title="Persistent focus")
        session = env.service.start_focus(goal_id=goal["id"], notes="before restart")
        restarted = GoalService(
            store=GoalStore(env.goals_path),
            task_service=env.task_service,
            context_engine=env.engine,
            now=env.clock,
        )
        status = restarted.focus_status()
        assert status["active"] is True
        assert status["persisted"] is True
        assert status["session"]["id"] == session["id"]
        assert status["active_sessions"] == 1
        # Nothing resumes, executes or finishes automatically after restart.
        env.clock.advance(13 * 3600)
        stale = restarted.focus_status()
        assert stale["active"] is True
        assert stale["possibly_interrupted"] is True
        assert stale["session"]["possibly_interrupted"] is True
        assert "finish" in stale["note"].lower()
        finished = restarted.finish_focus(session["id"], interrupted=True)
        assert finished["state"] == "interrupted"
        assert finished["duration_seconds"] == 13 * 3600
        assert restarted.focus_status()["active"] is False
        assert restarted.focus_history()[0]["id"] == session["id"]

    def test_history_is_newest_first_and_filters(self, env) -> None:
        goal = env.make_goal(title="History goal")
        first = env.service.start_focus(goal_id=goal["id"])
        env.clock.advance(10)
        env.service.finish_focus(first["id"])
        second = env.service.start_focus(project="other")
        env.clock.advance(10)
        env.service.finish_focus(second["id"])
        history = env.service.focus_history()
        assert [item["id"] for item in history] == [second["id"], first["id"]]
        assert [item["id"] for item in env.service.focus_history(goal_id=goal["id"])] == [first["id"]]
        assert env.service.focus_history(limit=1)[0]["id"] == second["id"]
        assert all(item["outcome_is_verified"] is False for item in history)
