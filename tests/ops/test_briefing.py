"""Deterministic daily briefing tests: facts, labels, sources, no fabrication."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.ops._helpers import (
    complete_verified_task,
    fail_task,
    plan_low,
    plan_pending,
    remember,
)


class TestDailyBriefing:
    def test_empty_briefing_fabricates_nothing(self, env) -> None:
        briefing = env.center.briefing()
        assert briefing["kind"] == "daily_briefing"
        assert briefing["deterministic"] is True
        assert briefing["llm_used"] is False
        assert briefing["read_only"] is True
        assert briefing["summary"]["overall_status"] == "Unknown"
        assert briefing["verified_progress"] == []
        assert briefing["active_projects"] == []
        assert briefing["pending_approvals"] == []
        assert briefing["confirmed_blockers"] == []
        assert briefing["possible_risks"] == []
        assert briefing["warnings"] == []
        assert briefing["deadlines"] == []
        assert briefing["recommended_next_actions"] == []
        assert briefing["unknowns"] == []
        assert briefing["summary"]["counts"]["verified_progress"] == 0

    def test_briefing_sections_verified_progress_approvals_blockers_facts_vs_inference(self, env) -> None:
        # Verified progress (completed + verified Mission 11 task).
        remember(env, "Ship alpha release", category="goal", project="alpha")
        complete_verified_task(env, "done-brief", project="alpha")
        # Pending approval.
        plan_pending(
            env,
            "pending-brief",
            project="alpha",
            target_name="brief.txt",
            goal="Write alpha briefing artifact",
        )
        # Confirmed blocker record.
        remember(env, "Blocked on legal review", category="blocker", project="beta")
        # Possible risk: explicit missing info.
        remember(
            env,
            "Beta rollout plan",
            category="project",
            project="beta",
            meta={"missing_information": "launch owner is unknown"},
        )
        # Risk/incomplete milestone warning.
        remember(
            env,
            "Beta GA milestone",
            category="milestone",
            project="beta",
            meta={"status": "open"},
        )
        # Explicit deadlines (one future, one overdue) + text-only deadline.
        future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        remember(
            env,
            "Ship alpha v1",
            category="milestone",
            project="alpha",
            meta={"due_at": future},
        )
        remember(
            env,
            "Renew beta certificate",
            category="ongoing_work",
            project="beta",
            meta={"due_at": past},
        )
        remember(
            env,
            "Mentioned in prose only: due sometime next week",
            category="ongoing_work",
            project="alpha",
        )
        # Unknown project (registered empty).
        env.project_store.add("empty", name="Empty")

        briefing = env.center.briefing()
        summary = briefing["summary"]
        assert briefing["deterministic"] is True
        assert briefing["llm_used"] is False
        assert summary["overall_status"] == "Blocked"
        assert "classification" in summary and summary["classification"] == "verified_fact"

        # Verified progress contains only real verified completions.
        progress = briefing["verified_progress"]
        assert [item["task_id"] for item in progress] == ["done-brief"]
        assert all(item["classification"] == "verified_fact" for item in progress)
        assert all(item["source"].startswith("task_store:tasks.db") for item in progress)
        assert all(item["verified_receipt_ids"] for item in progress)
        assert all(item["task_id"] != "pending-brief" for item in progress)

        # Active projects reflect recorded data only.
        active_slugs = {item["slug"] for item in briefing["active_projects"]}
        assert {"alpha", "beta"} <= active_slugs
        assert "empty" not in active_slugs
        assert all(item["classification"] == "verified_fact" for item in briefing["active_projects"])

        # Pending approvals carry exact arguments and evidence.
        pending = briefing["pending_approvals"]
        assert len(pending) == 1
        assert pending[0]["task"]["task_id"] == "pending-brief"
        assert pending[0]["action"]["arguments"]["path"] == str(env.allowed / "brief.txt")
        assert pending[0]["approval_state"] == "pending"
        assert pending[0]["evidence"]

        # Confirmed blockers and possible risks are separated.
        confirmed = briefing["confirmed_blockers"]
        confirmed_kinds = {item["kind"] for item in confirmed}
        assert {"pending_approval", "blocker_record", "overdue_work"} <= confirmed_kinds
        assert all(item["classification"] == "confirmed_blocker" for item in confirmed)
        assert all(item["evidence_source"] for item in confirmed)
        assert all(item["recommended_next_step"] for item in confirmed)
        risks = briefing["possible_risks"]
        assert any(item["kind"] == "missing_information" for item in risks)
        assert all(item["classification"] == "possible_risk" for item in risks)
        assert not any(item["classification"] == "confirmed_blocker" for item in risks)
        warnings = briefing["warnings"]
        assert any(item["kind"] == "incomplete_milestone" for item in warnings)

        # Deadlines are explicit only (prose mention not invented).
        deadlines = briefing["deadlines"]
        assert all(item["classification"] == "verified_fact" for item in deadlines)
        titles = " ".join(item["title"] for item in deadlines)
        assert "Ship alpha v1" in titles
        assert "Renew beta certificate" in titles
        assert "prose only" not in titles
        assert any(item["overdue"] is True for item in deadlines)
        assert any(item["overdue"] is False for item in deadlines)

        # Recommendations carry rationale + supporting source and never auto-run.
        recs = briefing["recommended_next_actions"]
        assert recs
        for rec in recs:
            assert rec["classification"] == "recommendation"
            assert rec["rationale"]
            assert rec["evidence"], rec
            assert rec["auto_executed"] is False
        assert any(rec["project"] == "beta" for rec in recs)

        # Unknowns are explicit and include the empty project.
        assert any(item["project"] == "empty" for item in briefing["unknowns"])
        assert all(item["classification"] == "unknown" for item in briefing["unknowns"])

        # The briefing is read-only: pending approval remains pending, nothing ran.
        assert env.service.get_task("pending-brief")["state"] == "APPROVAL_REQUIRED"
        assert not (env.allowed / "brief.txt").exists()

    def test_briefing_project_filter_scopes_sections(self, env) -> None:
        complete_verified_task(env, "alpha-done", project="alpha")
        fail_task(env, "beta-fail", project="beta")
        briefing = env.center.briefing(project="alpha")
        assert briefing["project_filter"] == "alpha"
        assert all(item["slug"] == "alpha" for item in briefing["active_projects"])
        assert all(item["project"] == "alpha" for item in briefing["confirmed_blockers"])
        assert all(item["task_id"] != "beta-fail" for item in briefing["confirmed_blockers"])
        assert briefing["summary"]["overall_status"] == "Healthy"

    def test_recommendations_never_claim_auto_execution(self, env) -> None:
        remember(env, "Blocked on security review", category="blocker", project="alpha")
        recs = env.center.recommendations(project="alpha")
        assert recs["auto_executed"] is False
        assert recs["llm_used"] is False
        assert recs["recommendations"]
        for rec in recs["recommendations"]:
            assert rec["auto_executed"] is False
            assert rec["reason"]
            assert rec["evidence"]
            assert rec["suggested_review"]
        # Deterministic recommendation call does not execute or mutate task state.
        plan = plan_low(env, "calc-rec", project="alpha")
        assert plan["state"] == "APPROVED"
        env.center.recommendations(project="alpha")
        assert env.service.get_task("calc-rec")["receipts"] == []
