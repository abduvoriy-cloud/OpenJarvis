"""Mission 13 Operations Center integration for Mission 14 goals."""

from __future__ import annotations

import json

import pytest

from openjarvis.goals import GoalService, GoalStore
from openjarvis.ops import OperationsCenter


def _center(env, **kwargs) -> OperationsCenter:
    params = dict(
        context_engine=env.engine,
        task_service=env.task_service,
        scheduler_db_path=env.tmp_path / "scheduler.db",
        now=env.clock.value,
    )
    params.update(kwargs)
    return OperationsCenter(**params)


class TestOverviewIntegration:
    def test_overview_embeds_goal_counts_and_details(self, env) -> None:
        center = _center(env, goal_service=env.service)
        goal = env.make_goal(
            title="Operations goal", priority=2, project_slugs=["demo"]
        )
        env.service.add_milestone(goal["id"], title="Milestone one", estimated_minutes=30)
        plan = env.service.propose_daily_plan(available_minutes=60)
        session = env.service.start_focus(goal_id=goal["id"])
        overview = center.overview()
        assert overview["read_only"] is True
        assert overview["goals"]["available"] is True
        assert overview["goals"]["source"] == "goals_store"
        assert overview["goals"]["read_only"] is True
        assert overview["goals"]["auto_executed"] is False
        assert overview["goals"]["auto_modified"] is False
        assert overview["counts"]["goals_available"] is True
        assert overview["counts"]["goals_total"] == 1
        assert overview["counts"]["active_goals"] == 1
        goals = overview["goals"]
        assert goals["counts"]["goals_total"] == 1
        assert goals["counts"]["goals_by_status"]["active"] == 1
        assert goals["counts"]["milestones_total"] == 1
        assert goals["counts"]["milestones_pending"] == 1
        assert goals["counts"]["pending_proposals"] == 0
        assert goals["counts"]["proposed_daily_plans_today"] == 1
        assert goals["counts"]["active_focus_sessions"] == 1
        assert goals["daily_plan_today"]["plan_id"] == plan["id"]
        assert goals["daily_plan_today"]["proof_of_execution"] is False
        assert goals["daily_plan_today"]["auto_executed"] is False
        assert goals["active_focus_session"]["session_id"] == session["id"]
        assert goals["goals"][0]["goal_id"] == goal["id"]
        assert goals["goals"][0]["status"] == "active"
        assert any("not proof of execution" in note for note in goals["notes"])
        unknowns = goals["unknowns"]
        assert len(unknowns) == 1
        assert "No explicit target date recorded" in unknowns[0]
        assert overview["goals"]["kind"] == "goals_operations_summary"

    def test_goal_without_milestones_is_visible_as_unreliable(self, env) -> None:
        center = _center(env, goal_service=env.service)
        env.make_goal(title="Unmeasured")
        goals = center.overview()["goals"]
        assert goals["counts"]["goals_without_milestones"] == 1
        assert goals["counts"]["goals_with_verified_progress"] == 0
        summary = goals["goals"][0]
        assert summary["reliable"] is False
        assert summary["evidence_classification"] == "unknown_progress"
        assert any("cannot be calculated reliably" in text for text in goals["unknowns"])

    def test_pending_approvals_and_verified_outcomes_are_separate(self, env) -> None:
        center = _center(env, goal_service=env.service)
        goal = env.make_goal(title="Outcome goal", project_slugs=["demo"])
        milestone = env.service.add_milestone(goal["id"], title="Milestone")
        pending = env.pending_task(task_id="task_pending_ops", project="demo")
        env.service.link_task(goal["id"], pending["task_id"])
        verified = env.verified_task("4 * 4", task_id="task_verified_ops")
        env.service.link_task(goal["id"], verified["task_id"])
        env.service.complete_milestone(milestone["id"], task_id=verified["task_id"])
        env.service.record_progress(goal["id"], note="Manual note", classification="estimated_progress")
        goals = center.overview()["goals"]
        assert goals["counts"]["pending_task_approvals"] == 1
        assert goals["counts"]["verified_outcomes"] == 1
        assert len(goals["pending_approvals"]) == 1
        assert goals["pending_approvals"][0]["task_id"] == "task_pending_ops"
        assert goals["pending_approvals"][0]["action_id"] == "a1"
        assert len(goals["verified_outcomes"]) == 1
        assert goals["verified_outcomes"][0]["task_id"] == "task_verified_ops"
        assert goals["verified_outcomes"][0]["classification"] == "verified_progress"
        assert goals["goals"][0]["evidence_classification"] == "verified_progress"
        # Nothing was approved or executed by reading the overview.
        still = env.task_service.get_task("task_pending_ops")
        assert still["state"] == "APPROVAL_REQUIRED"
        assert still["pending_approvals"]
        assert not (env.allowed / "approval.txt").exists()

    def test_user_reported_evidence_is_not_presented_as_verified(self, env) -> None:
        center = _center(env, goal_service=env.service)
        goal = env.make_goal(title="Reported goal")
        milestone = env.service.add_milestone(goal["id"], title="Milestone")
        env.service.complete_milestone(
            milestone["id"], user_confirmed=True, note="I finished it"
        )
        goals = center.overview()["goals"]
        assert goals["counts"]["verified_outcomes"] == 0
        assert goals["counts"]["goals_with_verified_progress"] == 0
        summary = goals["goals"][0]
        assert summary["evidence_classification"] == "user_reported_progress"
        assert summary["verified_outcomes"] == []

    def test_goal_blockers_are_linked_to_goals(self, env) -> None:
        center = _center(env, goal_service=env.service)
        goal = env.make_goal(title="Blocked ops goal", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="Milestone")
        env.engine.remember("Primary region is eu-west", category="decision", project="demo")
        env.engine.remember("Primary region is us-east", category="decision", project="demo")
        goals = center.overview()["goals"]
        assert goals["counts"]["goal_blockers"] >= 1
        assert goals["goal_blockers"]
        blocker = goals["goal_blockers"][0]
        assert goal["id"] in blocker["goal_ids"]
        assert blocker["classification"] == "confirmed_blocker"
        assert goals["goals"][0]["blockers"]
        assert goals["goals"][0]["blocker_count"] >= 1

    def test_goal_reads_do_not_modify_store(self, env) -> None:
        center = _center(env, goal_service=env.service)
        goal = env.make_goal(title="Read only goal", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="One")
        env.service.propose_daily_plan(available_minutes=60)
        before = json.dumps(env.store.read(), sort_keys=True)
        center.overview()
        center.briefing()
        center.goals_summary()
        after = json.dumps(env.store.read(), sort_keys=True)
        assert before == after


class TestBriefingIntegration:
    def test_briefing_embeds_goals_and_headline(self, env) -> None:
        center = _center(env, goal_service=env.service)
        goal = env.make_goal(title="Briefing goal", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="Milestone")
        briefing = center.briefing()
        assert briefing["read_only"] is True
        assert briefing["goals"]["available"] is True
        assert briefing["summary"]["counts"]["goals_available"] is True
        assert briefing["summary"]["counts"]["goals_total"] == 1
        assert briefing["summary"]["counts"]["goals_active"] == 1
        assert "1 goal(s) (1 active)" in briefing["summary"]["headline"]
        assert briefing["goals"]["goals"][0]["goal_id"] == goal["id"]
        assert briefing["goals"]["auto_executed"] is False

    def test_briefing_project_filter_limits_goals(self, env) -> None:
        center = _center(env, goal_service=env.service)
        alpha = env.make_goal(title="Alpha goal", project_slugs=["alpha"])
        beta = env.make_goal(title="Beta goal", project_slugs=["beta"])
        alpha_task = env.verified_task("1 + 1", task_id="task_alpha_brief", project="alpha")
        env.service.link_task(alpha["id"], alpha_task["task_id"])
        blocked = env.make_goal(title="Project via task", project_slugs=[])
        beta_task = env.pending_task(task_id="task_beta_brief", project="beta")
        env.service.link_task(blocked["id"], beta_task["task_id"])
        briefing = center.briefing(project="alpha")
        assert briefing["project_filter"] == "alpha"
        ids = {item["goal_id"] for item in briefing["goals"]["goals"]}
        assert ids == {alpha["id"]}
        assert briefing["goals"]["counts"]["goals_total"] == 1
        assert briefing["summary"]["counts"]["goals_total"] == 1
        assert briefing["goals"]["verified_outcomes"]
        assert all(item["goal_id"] == alpha["id"] for item in briefing["goals"]["verified_outcomes"])
        assert briefing["goals"]["pending_approvals"] == []
        beta_briefing = center.briefing(project="beta")
        beta_ids = {item["goal_id"] for item in beta_briefing["goals"]["goals"]}
        assert beta_ids == {beta["id"], blocked["id"]}
        assert beta_briefing["goals"]["pending_approvals"][0]["task_id"] == "task_beta_brief"
        assert alpha["id"] not in beta_ids

    def test_briefing_without_goals_reports_unavailable(self, env) -> None:
        center = _center(env)
        briefing = center.briefing()
        assert briefing["goals"]["available"] is False
        assert briefing["summary"]["counts"]["goals_available"] is False
        assert briefing["goals"]["goals"] == []
        assert "goal(s)" not in briefing["summary"]["headline"]
        overview = center.overview()
        assert overview["goals"]["available"] is False
        assert overview["counts"]["goals_total"] == 0
        assert overview["counts"]["goals_available"] is False

    def test_operations_center_goal_service_from_store_path(self, env) -> None:
        goal = env.make_goal(title="Loaded from store", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="Milestone")
        center = _center(env, goal_store_path=env.goals_path)
        assert isinstance(center.goal_service, GoalService)
        goals = center.overview()["goals"]
        assert goals["available"] is True
        assert goals["counts"]["goals_total"] == 1
        assert goals["goals"][0]["goal_id"] == goal["id"]
        # The configured service reads the same on-disk store.
        assert center.goal_service.store.path == env.goals_path

    def test_corrupt_goals_store_is_reported_not_hidden(self, env) -> None:
        env.goals_path.write_text("{not json", encoding="utf-8")
        center = _center(env, goal_store_path=env.goals_path)
        goals = center.overview()["goals"]
        assert goals["available"] is False
        assert goals["error"]
        assert goals["goals"] == []
        assert goals["auto_executed"] is False

    def test_archived_goals_are_counted_but_not_listed(self, env) -> None:
        center = _center(env, goal_service=env.service)
        active = env.make_goal(title="Active goal")
        archived = env.make_goal(title="Archived goal")
        env.service.archive_goal(archived["id"])
        goals = center.overview()["goals"]
        assert goals["counts"]["goals_total"] == 1
        assert goals["counts"]["archived_goals"] == 1
        assert [item["goal_id"] for item in goals["goals"]] == [active["id"]]
