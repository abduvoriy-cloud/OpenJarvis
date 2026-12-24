"""Operations Center view tests over real Mission 11/12 stores."""

from __future__ import annotations

from tests.ops._helpers import (
    complete_verified_task,
    fail_task,
    plan_low,
    plan_pending,
    remember,
)


class TestOperationsCenter:
    def test_empty_center_is_truthfully_unknown(self, env) -> None:
        overview = env.center.overview()
        assert overview["kind"] == "operations_center"
        assert overview["overall"]["status"] == "Unknown"
        assert overview["counts"]["projects"] == 0
        assert overview["counts"]["tasks_total"] == 0
        assert overview["counts"]["pending_approvals"] == 0
        assert overview["counts"]["verified_progress"] == 0
        assert overview["projects"] == []
        assert overview["blockers"]["confirmed_blockers"] == []
        assert overview["scheduler"]["enabled"] is False
        assert overview["deterministic"] is True
        assert overview["llm_used"] is False
        assert overview["read_only"] is True

    def test_multi_project_overview_combines_real_records_and_tasks(self, env) -> None:
        # alpha: verified progress + pending approval
        remember(env, "Ship alpha release", category="goal", project="alpha")
        done = complete_verified_task(env, "done-alpha", project="alpha")
        plan_pending(
            env,
            "pending-alpha",
            project="alpha",
            target_name="alpha.txt",
            goal="Write alpha release notes",
        )
        # beta: failed task + blocker record
        fail_task(env, "failed-beta", project="beta")
        remember(env, "Waiting on beta vendor", category="blocker", project="beta")
        # gamma: unresolved decision conflict
        remember(env, "The cache backend is redis", category="decision", project="gamma")
        remember(env, "The cache backend is memcached", category="decision", project="gamma")
        # empty registered project: truthful unknown
        env.project_store.add("empty", name="Empty")

        overview = env.center.overview()
        by_slug = {item["slug"]: item for item in overview["projects"]}
        assert {"alpha", "beta", "gamma", "empty"} <= set(by_slug)
        assert by_slug["alpha"]["status"] == "Needs attention"
        assert by_slug["alpha"]["tasks_total"] == 2
        assert by_slug["alpha"]["pending_approvals"] == 1
        assert by_slug["alpha"]["verified_progress_count"] == 1
        assert by_slug["beta"]["status"] == "Blocked"
        assert by_slug["beta"]["confirmed_blockers"] >= 2
        assert by_slug["gamma"]["status"] == "Blocked"
        assert by_slug["empty"]["status"] == "Unknown"
        assert overview["overall"]["status"] == "Blocked"

        assert overview["counts"]["pending_approvals"] == 1
        assert overview["counts"]["projects_by_status"]["Unknown"] >= 1
        assert overview["counts"]["verified_progress"] == 1
        assert overview["counts"]["tasks_total"] == 3
        assert overview["verified_progress"][0]["task_id"] == "done-alpha"
        assert overview["verified_progress"][0]["classification"] == "verified_fact"
        assert overview["verified_progress"][0]["verified_receipt_ids"]
        assert done["receipts"][0]["verification"]["status"] == "verified"
        # Failed/incomplete work is never reported as progress.
        assert all(
            item["task_id"] != "failed-beta" for item in overview["verified_progress"]
        )
        assert overview["pending_approvals"][0]["task"]["task_id"] == "pending-alpha"
        kinds = {item["kind"] for item in overview["blockers"]["confirmed_blockers"]}
        assert {"pending_approval", "failed_task", "blocker_record", "unresolved_conflict"} <= kinds
        grouped = env.center.blockers()
        assert grouped["counts"]["confirmed_blockers"] == len(grouped["confirmed_blockers"])
        assert grouped["counts"]["possible_risks"] == len(grouped["possible_risks"])
        assert grouped["counts"]["warnings"] == len(grouped["warnings"])

    def test_project_detail_contains_tasks_findings_recommendations_and_unknowns(self, env) -> None:
        remember(env, "Prepare alpha release checklist", category="goal", project="alpha")
        plan_pending(
            env,
            "pending-detail",
            project="alpha",
            target_name="detail.txt",
            goal="Prepare alpha release checklist file",
        )
        detail = env.center.project("alpha")
        assert detail["slug"] == "alpha"
        assert detail["status"] == "Needs attention"
        assert detail["tasks"][0]["task_id"] == "pending-detail"
        assert detail["findings"]["confirmed_blockers"]
        assert any(item["kind"] == "pending_approval" for item in detail["findings"]["confirmed_blockers"])
        assert detail["recommendations"]
        assert all(item["auto_executed"] is False for item in detail["recommendations"])
        assert detail["status_evidence"]

        unknown = env.center.project("never-seen")
        assert unknown["status"] == "Unknown"
        assert unknown["tasks"] == []
        assert any(item["classification"] == "unknown" for item in unknown["unknowns"])

    def test_unassigned_tasks_are_visible_and_not_dropped(self, env) -> None:
        plan_low(env, "unassigned-task-1", project="", expression="4*5")
        overview = env.center.overview()
        assert overview["counts"]["unassigned_tasks"] == 1
        assert overview["counts"]["tasks_total"] >= 1
        assert overview["unassigned_tasks"][0]["task_id"] == "unassigned-task-1"
        assert overview["unassigned_tasks"][0]["unassigned_or_unregistered"] is True
        assert overview["unassigned_tasks"][0]["project"] == ""

    def test_withheld_provenance_is_not_presented_as_fact_or_progress(self, env) -> None:
        remember(env, "Real alpha goal", category="goal", project="alpha")
        remember(
            env,
            "An unverified inference that must stay withheld",
            category="knowledge",
            project="alpha",
            provenance="unverified_inference",
        )
        overview = env.center.overview()
        alpha = next(item for item in overview["projects"] if item["slug"] == "alpha")
        assert alpha["verified_progress"] == []
        assert overview["counts"]["verified_progress"] == 0
        assert all(
            "unverified inference" not in str(item)
            for item in overview["verified_progress"]
        )
        warning_kinds = {item["kind"] for item in overview["blockers"]["warnings"]}
        assert "withheld_records" in warning_kinds
        assert not any(
            item["classification"] == "confirmed_blocker"
            for item in overview["blockers"]["confirmed_blockers"]
            if item["kind"] == "withheld_records"
        )

    def test_scheduler_status_is_disabled_and_does_not_create_db(self, env) -> None:
        overview = env.center.overview()
        assert overview["scheduler"]["enabled"] is False
        assert overview["scheduler"]["available"] is False
        assert not env.scheduler_db.exists()
        assert env.center.schedule_status()["enabled"] is False
        assert not env.scheduler_db.exists()
