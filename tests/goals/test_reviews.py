"""Deterministic, read-only daily, weekly and per-goal reviews."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pytest

from openjarvis.goals import GoalNotFoundError


def _day(clock_value: float) -> str:
    return datetime.fromtimestamp(clock_value, tz=timezone.utc).strftime("%Y-%m-%d")


def _all_codes(items) -> set[str]:
    return {item.get("kind") or item.get("code") or "" for item in items or []}


class TestGoalReview:
    def test_goal_without_milestones_is_unknown_and_not_judged(self, env) -> None:
        goal = env.make_goal(title="Vague goal", purpose="Why it matters")
        review = env.service.goal_review(goal["id"])
        assert review["kind"] == "goal_review"
        assert review["read_only"] is True
        assert review["deterministic"] is True
        assert review["llm_used"] is False
        assert review["auto_modified"] is False
        assert review["auto_executed"] is False
        assert review["strategy_assessment"]["realistic"] is None
        assert "no measurable milestones" in review["strategy_assessment"]["basis"].lower()
        assert _all_codes(review["missing_information"]) >= {
            "no_measurable_milestones",
            "no_target_date",
        }
        assert "no_purpose_recorded" not in _all_codes(review["missing_information"])
        assert "progress_unknown" in _all_codes(review["findings"])
        assert "no_progress_evidence" in _all_codes(review["findings"])
        assert "add_milestones" in _all_codes(review["recommendations"])
        assert review["progress"]["milestones_total"] == 0
        assert review["progress"]["reliable"] is False

    def test_missing_purpose_is_reported_not_invented(self, env) -> None:
        goal = env.make_goal(title="No purpose")
        review = env.service.goal_review(goal["id"])
        missing = _all_codes(review["missing_information"])
        assert "no_purpose_recorded" in missing

    def test_passed_target_date_with_incomplete_milestones_is_not_realistic(self, env) -> None:
        goal = env.make_goal(
            title="Overdue goal",
            purpose="Ship it",
            target_date="2027-01-01",
        )
        env.service.add_milestone(goal["id"], title="First")
        env.service.add_milestone(goal["id"], title="Second")
        review = env.service.goal_review(goal["id"])
        assert review["strategy_assessment"]["realistic"] is False
        assert "target date passed" in review["strategy_assessment"]["basis"].lower()
        assert "explicit_target_date_passed" in _all_codes(review["findings"])
        assert "review_target_date" in _all_codes(review["recommendations"])

    def test_completed_milestones_make_strategy_realistic_without_auto_completing(self, env) -> None:
        goal = env.make_goal(title="Nearly done", target_date="2027-06-01")
        first = env.service.add_milestone(goal["id"], title="One")
        second = env.service.add_milestone(goal["id"], title="Two")
        env.service.complete_milestone(first["id"], user_confirmed=True, note="done one")
        env.service.complete_milestone(second["id"], user_confirmed=True, note="done two")
        review = env.service.goal_review(goal["id"])
        assert review["strategy_assessment"]["realistic"] is True
        assert "consider_complete" in _all_codes(review["recommendations"])
        assert env.service.get_goal(goal["id"])["goal"]["status"] == "active"

    def test_stale_goal_is_reported_with_refresh_recommendation(self, env) -> None:
        goal = env.make_goal(title="Stale goal", purpose="Keep it")
        env.service.add_milestone(goal["id"], title="One")
        env.clock.advance(20 * 86400)
        review = env.service.goal_review(goal["id"])
        assert review["progress"]["stale"] is True
        assert "stale_goal" in _all_codes(review["findings"])
        assert "refresh_plan" in _all_codes(review["recommendations"])
        assert review["strategy_assessment"]["realistic"] is None

    def test_repeated_deferrals_and_blockers_are_detected(self, env) -> None:
        goal = env.make_goal(title="Deferred goal", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="One", estimated_minutes=20)
        plan = env.service.propose_daily_plan(available_minutes=60)
        item_id = plan["items"][0]["item_id"]
        title = plan["items"][0]["title"]
        for _ in range(2):
            fresh = env.service.propose_daily_plan(available_minutes=60)
            target = next(
                item["item_id"] for item in fresh["items"] if item["title"] == title
            )
            env.service.edit_daily_plan(fresh["id"], deferred_item_ids=[target])
        env.engine.remember("Cache backend is redis", category="decision", project="demo")
        env.engine.remember("Cache backend is memcached", category="decision", project="demo")
        review = env.service.goal_review(goal["id"])
        assert "repeatedly_deferred" in _all_codes(review["findings"])
        assert "split_or_reschedule" in _all_codes(review["recommendations"])
        assert review["blockers"]
        assert "blocker" in _all_codes(review["findings"])
        assert "review_blocker" in _all_codes(review["recommendations"])
        assert item_id

    def test_invalid_pending_proposal_is_flagged_not_fixed(self, env) -> None:
        goal = env.make_goal(title="Bad plan")
        proposal = env.service.propose_decomposition(
            goal["id"],
            {"milestones": [{"title": "Broken", "tasks": [{"title": "x", "description": ""}]}]},
        )
        assert proposal["validation"]["valid"] is False
        review = env.service.goal_review(goal["id"])
        assert "proposal_validation_issues" in _all_codes(review["findings"])
        assert env.service.list_milestones(goal["id"]) == []
        assert env.service.get_proposal(proposal["id"])["status"] == "proposed"

    def test_goal_review_is_read_only_and_not_guilt_based(self, env) -> None:
        goal = env.make_goal(title="Reflection goal")
        env.service.add_milestone(goal["id"], title="One")
        env.service.record_progress(goal["id"], note="Started", classification="estimated_progress")
        before = json.dumps(env.store.read(), sort_keys=True)
        for action in (
            lambda: env.service.goal_review(goal["id"]),
            lambda: env.service.daily_review(),
            lambda: env.service.weekly_review(),
        ):
            review = action()
            assert review["read_only"] is True
            assert review["auto_modified"] is False
            assert review["auto_executed"] is False
            assert review["llm_used"] is False
            text = json.dumps(review).lower()
            for banned in (
                "lazy",
                "shame",
                "guilt",
                "disappoint",
                "excuse",
                "undisciplined",
                "procrastinat",
            ):
                assert banned not in text
        after = json.dumps(env.store.read(), sort_keys=True)
        assert before == after

    def test_missing_goal_review_raises(self, env) -> None:
        with pytest.raises(GoalNotFoundError):
            env.service.goal_review("goal_missing")


class TestDailyReview:
    def test_no_plan_reports_missing_information_and_no_completion(self, env) -> None:
        review = env.service.daily_review()
        assert review["kind"] == "daily_review"
        assert review["date"] == _day(env.clock.value)
        assert review["planned"] == []
        assert review["completed"] == []
        assert review["counts"]["planned_items"] == 0
        assert "no_daily_plan" in _all_codes(review["missing_information"])
        assert review["auto_modified"] is False
        assert review["auto_executed"] is False

    def test_plan_without_evidence_is_planned_not_completed(self, env) -> None:
        goal = env.make_goal(title="Daily goal", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="Daily milestone", estimated_minutes=30)
        plan = env.service.propose_daily_plan(available_minutes=60)
        env.service.accept_daily_plan(plan["id"])
        review = env.service.daily_review()
        assert review["counts"]["planned_items"] == 1
        assert review["counts"]["verified_completed"] == 0
        assert review["counts"]["planned_items_without_evidence"] == 1
        assert review["completed"] == []
        assert review["planned_without_evidence"][0]["item_id"] == plan["items"][0]["item_id"]
        assert review["planned_without_evidence"][0]["status"] == "no_completion_evidence"
        assert "reschedule_or_defer" in _all_codes(review["recommendations"])
        assert env.service.get_goal(goal["id"])["goal"]["status"] == "active"

    def test_verified_task_completion_is_counted_in_daily_review(self, env) -> None:
        # Mission 11 task timestamps use the system clock; align the test
        # clock so the verified completion falls on the reviewed day.
        env.clock.value = time.time()
        goal = env.make_goal(title="Verified daily", project_slugs=["demo"])
        planned = env.task_service.plan(
            "calculate 5 * 5",
            task_id="task_review_calc",
            plan_data={
                "actions": [
                    {
                        "action_id": "a1",
                        "tool": "calculator",
                        "arguments": {"expression": "5 * 5"},
                    }
                ]
            },
            project="demo",
        )
        env.service.link_task(goal["id"], planned["task_id"])
        plan = env.service.propose_daily_plan(available_minutes=60)
        assert [item["task_id"] for item in plan["items"]] == ["task_review_calc"]
        env.task_service.run_task("task_review_calc")
        review = env.service.daily_review()
        assert review["counts"]["verified_completed"] == 1
        assert review["counts"]["planned_items"] == 1
        assert review["counts"]["planned_items_with_verified_completion"] == 1
        assert review["counts"]["planned_items_without_evidence"] == 0
        completed = review["completed"][0]
        assert completed["task_id"] == "task_review_calc"
        assert completed["classification"] == "verified_fact"
        assert completed["verification_status"] == "verified"
        assert completed["verified_receipt_ids"]
        assert review["planned_without_evidence"] == []

    def test_user_reported_progress_is_separate_from_completed(self, env) -> None:
        goal = env.make_goal(title="Reported daily", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="Daily milestone")
        env.service.propose_daily_plan(available_minutes=None)
        env.service.record_progress(
            goal["id"], note="Worked on it offline", classification="user_reported_progress"
        )
        review = env.service.daily_review()
        assert review["completed"] == []
        assert len(review["user_reported_progress"]) == 1
        assert review["counts"]["user_reported_progress_events"] == 1
        assert review["counts"]["verified_completed"] == 0
        assert review["user_reported_progress"][0]["classification"] == "user_reported"

    def test_unknown_availability_and_repeated_deferrals(self, env) -> None:
        goal = env.make_goal(title="Deferral daily", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="Daily milestone", estimated_minutes=20)
        first = env.service.propose_daily_plan(available_minutes=None)
        env.service.edit_daily_plan(
            first["id"], deferred_item_ids=[first["items"][0]["item_id"]]
        )
        plan = env.service.propose_daily_plan(available_minutes=None)
        title = plan["items"][0]["title"]
        same = [
            item["item_id"] for item in plan["items"] if item["title"] == title
        ]
        env.service.edit_daily_plan(plan["id"], deferred_item_ids=same)
        # First plan used the same item title, so two deferrals are recorded.
        review = env.service.daily_review()
        assert "availability_unknown" in _all_codes(review["missing_information"])
        assert review["repeatedly_deferred"]
        assert any(item["deferral_count"] >= 2 for item in review["repeatedly_deferred"])
        assert "split_deferred" in _all_codes(review["recommendations"])

    def test_focus_session_outcome_is_included_but_not_verified(self, env) -> None:
        goal = env.make_goal(title="Focus daily")
        session = env.service.start_focus(goal_id=goal["id"], notes="writing")
        env.clock.advance(300)
        env.service.finish_focus(session["id"], outcome="Drafted an outline")
        review = env.service.daily_review()
        assert review["counts"]["focus_sessions"] == 1
        assert review["focus_sessions"][0]["session_id"] == session["id"]
        assert review["focus_sessions"][0]["user_reported_outcome"] == "Drafted an outline"
        assert review["focus_sessions"][0]["state"] == "completed"
        assert review["completed"] == []

    def test_daily_review_rejects_bad_date(self, env) -> None:
        with pytest.raises(Exception):
            env.service.daily_review(date="not-a-date")


class TestWeeklyReview:
    def test_weekly_review_aggregates_evidence_movement_and_adjustments(self, env) -> None:
        # Align the deterministic clock with the system clock so verified task
        # timestamps fall inside the weekly window.
        env.clock.value = time.time()
        goal = env.make_goal(
            title="Weekly goal", priority=3, project_slugs=["demo"], target_date="2027-06-01"
        )
        milestone = env.service.add_milestone(goal["id"], title="Weekly milestone")
        task = env.pending_task(task_id="task_weekly_priority", project="demo")
        env.service.link_task(goal["id"], task["task_id"])
        env.service.set_priority_override(task["task_id"], 1, reason="do this week")
        env.service.update_goal(goal["id"], priority=2)
        env.service.complete_milestone(
            milestone["id"], user_confirmed=True, note="Finished milestone"
        )
        env.service.record_progress(goal["id"], note="Weekly note")
        session = env.service.start_focus(goal_id=goal["id"])
        env.clock.advance(600)
        env.service.finish_focus(session["id"], outcome="Steady progress")
        plan = env.service.propose_daily_plan(available_minutes=30)
        # The pending Mission 11 task is deferred (blocked by pending
        # approval) and then explicitly deferred in the plan.
        assert plan["deferred"]
        deferred_id = plan["deferred"][0]["item_id"]
        env.service.edit_daily_plan(plan["id"], deferred_item_ids=[deferred_id])
        verified = env.verified_task("7 * 6", task_id="task_weekly_verified")
        env.service.link_task(env.make_goal(title="Second goal")["id"], verified["task_id"])
        env.clock.value = time.time() + 5
        review = env.service.weekly_review(end=env.clock.value)
        assert review["kind"] == "weekly_review"
        assert review["read_only"] is True
        assert review["auto_modified"] is False
        assert review["auto_executed"] is False
        assert review["llm_used"] is False
        assert review["week_end"] == _day(env.clock.value)
        counts = review["counts"]
        assert counts["goals"] == 2
        assert counts["active_goals"] == 2
        assert counts["milestones_completed_in_window"] == 1
        assert counts["verified_tasks_completed_in_window"] == 1
        assert counts["daily_plans_in_window"] == 1
        assert counts["planned_items_in_window"] == 0
        assert counts["deferred_items_in_window"] == 1
        assert counts["focus_sessions_in_window"] == 1
        assert counts["focus_sessions_completed"] == 1
        assert counts["priority_adjustments"] >= 2
        assert review["milestone_movement"][0]["milestone_id"] == milestone["id"]
        assert review["milestone_movement"][0]["classification"] == "user_reported_progress"
        types = {item["type"] for item in review["priority_adjustments"]}
        assert "task_priority_override" in types
        assert "goal_updated" in types
        override = next(
            item for item in review["priority_adjustments"] if item["type"] == "task_priority_override"
        )
        assert override["priority"] == 1
        assert override["reason"] == "do this week"
        assert override["source"] == "user_override"
        assert review["planned_vs_completed"]["verified_tasks_completed"][0]["task_id"] == verified["task_id"]
        assert review["planned_vs_completed"]["focus_sessions_completed"] == 1

    def test_weekly_review_reports_missing_information_and_stale_goals(self, env) -> None:
        goal = env.make_goal(title="No milestones weekly")
        env.clock.advance(20 * 86400)
        review = env.service.weekly_review()
        assert review["counts"]["goals"] == 1
        assert review["counts"]["stale_goals"] == 1
        missing = _all_codes(review["missing_information"])
        assert "goal_without_milestones" in missing
        assert "goal_without_target_date" in missing
        assert review["stale_goals"][0]["goal_id"] == goal["id"]
        assert "stale_goal_review" in _all_codes(review["recommendations"])
        assert "decompose_goal" in _all_codes(review["recommendations"])
        assert goal["id"]

    def test_archived_goals_excluded_from_weekly(self, env) -> None:
        active = env.make_goal(title="Active weekly")
        archived = env.make_goal(title="Archived weekly")
        env.service.archive_goal(archived["id"])
        review = env.service.weekly_review()
        ids = [item["goal_id"] for item in review["goals"]]
        assert ids == [active["id"]]

    def test_weekly_ignores_old_events_and_flags_repeated_deferrals(self, env) -> None:
        goal = env.make_goal(title="Old news", project_slugs=["demo"])
        ms = env.service.add_milestone(goal["id"], title="Old milestone")
        env.service.complete_milestone(ms["id"], user_confirmed=True, note="long ago")
        env.clock.advance(10 * 86400)
        env.service.add_milestone(goal["id"], title="Fresh milestone", estimated_minutes=15)
        for _ in range(2):
            plan = env.service.propose_daily_plan(available_minutes=60)
            item = plan["items"][0]
            env.service.edit_daily_plan(plan["id"], deferred_item_ids=[item["item_id"]])
        review = env.service.weekly_review()
        assert review["counts"]["milestones_completed_in_window"] == 0
        assert review["milestone_movement"] == []
        assert review["counts"]["deferred_items_in_window"] == 2
        assert review["repeatedly_deferred"]
        assert any(item["deferral_count"] >= 2 for item in review["repeatedly_deferred"])
        assert "repeatedly_deferred" in _all_codes(review["recommendations"])

    def test_weekly_review_rejects_bad_end(self, env) -> None:
        with pytest.raises(Exception):
            env.service.weekly_review(end="definitely-not-a-date")
