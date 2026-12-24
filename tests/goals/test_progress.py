"""Evidence-only progress: verified, user-reported, estimated and unknown."""

from __future__ import annotations

import pytest

from openjarvis.goals import (
    EvidenceError,
    GoalValidationError,
    PROGRESS_ESTIMATED,
    PROGRESS_UNKNOWN,
    PROGRESS_USER_REPORTED,
    PROGRESS_VERIFIED,
    task_is_verified_complete,
)


class TestProgressClassification:
    def test_goal_without_milestones_cannot_be_calculated_reliably(self, env) -> None:
        goal = env.make_goal(title="Unmeasured goal")
        progress = env.service.goal_progress(goal["id"])
        assert progress["progress_status"] == "cannot_calculate_reliably"
        assert progress["reliable"] is False
        assert progress["evidence_classification"] == PROGRESS_UNKNOWN
        assert progress["percent_calculated"] is False
        assert "cannot be calculated reliably" in progress["progress_reason"]
        assert progress["milestones_total"] == 0
        assert progress["verified_accomplishments"] == []
        overview = env.service.progress_overview()
        assert overview["percent_calculated"] is False
        assert overview["counts"]["cannot_calculate_reliably"] == 1
        assert overview["counts"]["unknown_progress"] == 1

    def test_recorded_update_without_milestones_stays_unreliable(self, env) -> None:
        goal = env.make_goal(title="Unmeasured goal")
        recorded = env.service.record_progress(
            goal["id"], note="I thought about the goal", classification=PROGRESS_ESTIMATED
        )
        assert recorded["verified"] is False
        assert recorded["evidence_classification"] == PROGRESS_ESTIMATED
        assert "not verified" in recorded["note"]
        progress = env.service.goal_progress(goal["id"])
        assert progress["progress_status"] == "cannot_calculate_reliably"
        assert progress["reliable"] is False
        assert progress["evidence_classification"] == PROGRESS_ESTIMATED
        assert progress["estimated_progress"]
        assert progress["verified_accomplishments"] == []

    def test_user_reported_update_is_explicitly_not_verified(self, env) -> None:
        goal = env.make_goal(title="Reported goal")
        env.service.add_milestone(goal["id"], title="First")
        recorded = env.service.record_progress(
            goal["id"],
            note="Drafted the outline by hand",
            title="Outline drafted",
            evidence=[{"type": "note", "ref": "paper notebook"}],
        )
        assert recorded["verified"] is False
        assert recorded["evidence_classification"] == PROGRESS_USER_REPORTED
        event = recorded["progress_event"]
        assert event["verified"] is False
        assert event["provenance"] == "user_provided"
        assert event["evidence"][0]["verified"] is False
        progress = env.service.goal_progress(goal["id"])
        assert progress["progress_status"] == "not_started"
        assert progress["reliable"] is True
        assert progress["percent_calculated"] is False
        assert progress["evidence_classification"] == PROGRESS_USER_REPORTED
        assert progress["verified_accomplishments"] == []
        assert len(progress["user_reported_progress"]) == 1
        assert progress["user_reported_progress"][0]["note"] == "Drafted the outline by hand"

    def test_progress_update_validation_and_self_declared_verified_rejected(self, env) -> None:
        goal = env.make_goal()
        milestone = env.service.add_milestone(goal["id"], title="Milestone")
        other = env.make_goal(title="Other")
        with pytest.raises(GoalValidationError, match="non-empty note"):
            env.service.record_progress(goal["id"], note="   ")
        with pytest.raises(EvidenceError, match="cannot be self-declared"):
            env.service.record_progress(
                goal["id"], note="trust me", classification=PROGRESS_VERIFIED
            )
        with pytest.raises(GoalValidationError, match="classification must be"):
            env.service.record_progress(goal["id"], note="x", classification="certain")
        with pytest.raises(GoalValidationError, match="does not belong"):
            env.service.record_progress(
                goal["id"], note="x", milestone_id=env.service.add_milestone(other["id"], title="Other ms")["id"]
            )
        with pytest.raises(GoalValidationError, match="Unknown Mission 11 task"):
            env.service.record_progress(goal["id"], note="x", task_id="task_missing")
        assert env.service.goal_progress(goal["id"])["user_reported_progress"] == []
        assert milestone["status"] == "pending"


class TestMilestoneEvidence:
    def test_milestone_completion_requires_evidence(self, env) -> None:
        goal = env.make_goal()
        milestone = env.service.add_milestone(goal["id"], title="Milestone")
        with pytest.raises(EvidenceError, match="requires evidence"):
            env.service.complete_milestone(milestone["id"])
        with pytest.raises(EvidenceError, match="short note"):
            env.service.complete_milestone(milestone["id"], user_confirmed=True)
        still = env.service.list_milestones(goal["id"])[0]
        assert still["status"] == "pending"
        assert still["completion_evidence"] == []

    def test_user_confirmed_milestone_is_user_reported_not_verified(self, env) -> None:
        goal = env.make_goal(title="Two milestones")
        first = env.service.add_milestone(goal["id"], title="First")
        second = env.service.add_milestone(goal["id"], title="Second")
        done = env.service.complete_milestone(
            first["id"], user_confirmed=True, note="Finished the first draft by hand"
        )
        assert done["verified"] is False
        assert done["evidence_classification"] == PROGRESS_USER_REPORTED
        assert done["goal_auto_completed"] is False
        assert done["task_auto_completed"] is False
        assert done["task_linked"] is False
        assert done["milestone"]["status"] == "completed"
        evidence = done["milestone"]["completion_evidence"][0]
        assert evidence["verified"] is False
        assert evidence["classification"] == PROGRESS_USER_REPORTED
        assert evidence["source"] == "user_confirmation"
        progress = env.service.goal_progress(goal["id"])
        assert progress["progress_status"] == "in_progress"
        assert progress["reliable"] is True
        assert progress["milestones_completed"] == 1
        assert progress["milestones_total"] == 2
        assert progress["evidence_classification"] == PROGRESS_USER_REPORTED
        assert progress["verified_accomplishments"] == []
        assert progress["user_reported_progress"]
        assert progress["current_milestone"]["milestone_id"] == second["id"]
        assert env.service.get_goal(goal["id"])["goal"]["status"] == "active"
        with pytest.raises(GoalValidationError, match="already completed"):
            env.service.complete_milestone(first["id"], user_confirmed=True, note="again")

    def test_unverified_or_pending_task_cannot_complete_milestone(self, env) -> None:
        goal = env.make_goal()
        milestone = env.service.add_milestone(goal["id"], title="Milestone")
        task = env.pending_task(task_id="task_unverified")
        for bad in ("task_unverified", "task_missing"):
            with pytest.raises(EvidenceError):
                env.service.complete_milestone(milestone["id"], task_id=bad)
        assert env.service.list_milestones(goal["id"])[0]["status"] == "pending"
        assert task["state"] == "APPROVAL_REQUIRED"

    def test_verified_mission11_task_completes_milestone_as_verified(self, env) -> None:
        goal = env.make_goal(title="Verified goal", project_slugs=["demo"])
        milestone = env.service.add_milestone(goal["id"], title="Calculate", estimated_minutes=10)
        task = env.verified_task("8 * 8", task_id="task_verified_progress")
        assert task["state"] == "COMPLETED"
        done = env.service.complete_milestone(milestone["id"], task_id=task["task_id"])
        assert done["verified"] is True
        assert done["evidence_classification"] == PROGRESS_VERIFIED
        assert done["task_linked"] is True
        assert done["task_auto_completed"] is False
        assert done["goal_auto_completed"] is False
        evidence = done["milestone"]["completion_evidence"][0]
        assert evidence["verified"] is True
        assert evidence["source"] == "mission11_task"
        assert evidence["task_id"] == task["task_id"]
        assert evidence["verification_status"] == "verified"
        progress = env.service.goal_progress(goal["id"])
        assert progress["progress_status"] == "milestones_complete"
        assert progress["remaining_milestones"] == []
        assert progress["current_milestone"] is None
        assert progress["evidence_classification"] == PROGRESS_VERIFIED
        assert progress["percent_calculated"] is False
        assert len(progress["verified_accomplishments"]) == 1
        assert progress["verified_accomplishments"][0]["task_id"] == task["task_id"]
        assert progress["verified_accomplishments"][0]["classification"] == PROGRESS_VERIFIED
        assert progress["user_reported_progress"] == []
        detail = env.service.get_goal(goal["id"])
        assert task["task_id"] in detail["goal"]["task_ids"]
        assert detail["goal"]["status"] == "active"
        assert detail["summary"]["verified_accomplishments_count"] == 1

    def test_all_milestones_complete_does_not_auto_complete_goal(self, env) -> None:
        goal = env.make_goal(title="All done")
        first = env.service.add_milestone(goal["id"], title="One")
        second = env.service.add_milestone(goal["id"], title="Two")
        env.service.complete_milestone(first["id"], user_confirmed=True, note="one done")
        env.service.complete_milestone(second["id"], user_confirmed=True, note="two done")
        progress = env.service.goal_progress(goal["id"])
        assert progress["progress_status"] == "milestones_complete"
        assert progress["reliable"] is True
        assert progress["milestones_completed"] == 2
        assert progress["milestones_total"] == 2
        assert progress["remaining_milestones"] == []
        assert progress["current_milestone"] is None
        assert progress["evidence_classification"] == PROGRESS_USER_REPORTED
        assert env.service.get_goal(goal["id"])["goal"]["status"] == "active"

    def test_verified_linked_task_counts_even_before_milestone_completion(self, env) -> None:
        goal = env.make_goal(title="Linked verified task", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="Milestone")
        task = env.verified_task("2 + 2", task_id="task_linked_verified")
        env.service.link_task(goal["id"], task["task_id"])
        progress = env.service.goal_progress(goal["id"])
        assert progress["progress_status"] == "in_progress"
        assert progress["evidence_classification"] == PROGRESS_VERIFIED
        assert progress["verified_accomplishments"][0]["task_id"] == task["task_id"]
        assert progress["milestones_completed"] == 0

    def test_completed_state_alone_is_not_trusted_as_verified(self) -> None:
        assert task_is_verified_complete({"state": "COMPLETED"}) is False
        assert task_is_verified_complete({"state": "RUNNING", "verification_status": "verified"}) is False
        # A verified receipt is evidence even when the aggregate summary is
        # missing; the COMPLETED state alone is never enough.
        assert task_is_verified_complete(
            {
                "state": "COMPLETED",
                "summary": {"verification_status": "not_verified"},
                "receipts": [{"receipt_id": "r1", "verified": True}],
            }
        ) is True
        assert task_is_verified_complete(
            {
                "state": "COMPLETED",
                "summary": {"verification_status": "verified"},
                "receipts": [{"receipt_id": "r1", "verified": True}],
            }
        ) is True


class TestTrendStalenessAndBlockers:
    def test_trend_requires_two_distinct_dated_events(self, env) -> None:
        goal = env.make_goal(title="Trend goal")
        first = env.service.add_milestone(goal["id"], title="One")
        second = env.service.add_milestone(goal["id"], title="Two")
        before = env.service.goal_progress(goal["id"])
        assert before["trend"]["available"] is False
        assert "insufficient" in before["trend"]["reason"]
        env.service.complete_milestone(first["id"], user_confirmed=True, note="first done")
        one = env.service.goal_progress(goal["id"])
        assert one["trend"]["available"] is False
        env.clock.advance(86400)
        env.service.complete_milestone(second["id"], user_confirmed=True, note="second done")
        env.clock.advance(86400)
        improving = env.service.goal_progress(goal["id"])
        assert improving["trend"]["available"] is True
        assert improving["trend"]["direction"] == "improving"
        assert improving["trend"]["recent_7d"] == 2
        assert improving["trend"]["previous_7d"] == 0
        env.clock.advance(9 * 86400)
        slowing = env.service.goal_progress(goal["id"])
        assert slowing["trend"]["available"] is True
        assert slowing["trend"]["direction"] == "slowing"
        assert slowing["trend"]["recent_7d"] == 0
        assert slowing["trend"]["previous_7d"] == 2
        # Staleness is checked against the separate 14-day threshold.
        assert slowing["stale"] is False
        env.clock.advance(8 * 86400)
        assert env.service.goal_progress(goal["id"])["stale"] is True

    def test_stale_goal_detection_and_recent_update(self, env) -> None:
        goal = env.make_goal(title="Stale goal")
        env.service.add_milestone(goal["id"], title="First")
        env.clock.advance(15 * 86400)
        stale = env.service.goal_progress(goal["id"])
        assert stale["stale"] is True
        assert "No progress evidence" in stale["stale_reason"]
        env.service.record_progress(goal["id"], note="Back to it today")
        fresh = env.service.goal_progress(goal["id"])
        assert fresh["stale"] is False
        assert fresh["last_progress_update_iso"]

    def test_mission13_blockers_appear_in_progress(self, env) -> None:
        goal = env.make_goal(title="Blocked goal", project_slugs=["demo"])
        env.service.add_milestone(goal["id"], title="First")
        clean = env.service.goal_progress(goal["id"])
        assert clean["current_blockers"] == []
        env.engine.remember("Deploy target is region eu", category="decision", project="demo")
        env.engine.remember("Deploy target is region us", category="decision", project="demo")
        blocked = env.service.goal_progress(goal["id"])
        assert blocked["current_blockers"]
        assert all(
            item["classification"] in {"confirmed_blocker", "possible_risk", "info_warning"}
            for item in blocked["current_blockers"]
        )
        assert any(item["classification"] == "confirmed_blocker" for item in blocked["current_blockers"])

    def test_progress_overview_classifies_goals(self, env) -> None:
        unknown = env.make_goal(title="Unknown goal")
        reported = env.make_goal(title="Reported goal")
        env.service.add_milestone(reported["id"], title="Milestone")
        env.service.record_progress(reported["id"], note="Started")
        verified = env.make_goal(title="Verified goal", project_slugs=["demo"])
        env.service.add_milestone(verified["id"], title="Milestone")
        task = env.verified_task("9 * 9", task_id="task_overview_verified")
        env.service.link_task(verified["id"], task["task_id"])
        archived = env.make_goal(title="Archived goal")
        env.service.archive_goal(archived["id"])
        overview = env.service.progress_overview()
        by_id = {item["goal_id"]: item for item in overview["goals"]}
        assert archived["id"] not in by_id
        assert by_id[unknown["id"]]["evidence_classification"] == PROGRESS_UNKNOWN
        assert by_id[reported["id"]]["evidence_classification"] == PROGRESS_USER_REPORTED
        assert by_id[verified["id"]]["evidence_classification"] == PROGRESS_VERIFIED
        assert by_id[verified["id"]]["verified_accomplishments"] == 1
        assert overview["counts"]["goals"] == 3
        assert overview["counts"]["with_verified_evidence"] == 1
        assert overview["counts"]["user_reported_only"] == 1
        assert overview["counts"]["cannot_calculate_reliably"] == 1
        assert overview["percent_calculated"] is False
        assert overview["llm_used"] is False
        with_archived = env.service.progress_overview(include_archived=True)
        assert with_archived["counts"]["goals"] == 4
