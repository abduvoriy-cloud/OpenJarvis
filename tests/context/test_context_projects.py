"""Project intelligence: real records, tasks, receipts, verified progress."""

from __future__ import annotations

import time

from openjarvis.context import ContextEngine
from openjarvis.memory.projects import ProjectStore
from openjarvis.memory.store import LocalFactStore
from openjarvis.tasks.service import TaskService, build_default_tools
from openjarvis.tasks.store import TaskStore


def _service(ctx, project: str = "alpha") -> TaskService:
    return TaskService(
        store=TaskStore(str(ctx.task_db_path)),
        tools=build_default_tools([]),
        project=project,
        context_engine=ctx.engine,
    )


class TestProjectViews:
    def test_multiple_projects_are_separated_and_global_records_visible(self, ctx) -> None:
        ctx.projects.add("alpha", name="Alpha", description="First project")
        ctx.projects.add("beta", name="Beta")
        ctx.engine.remember("Alpha goal: ship context engine", category="goal", project="alpha")
        ctx.engine.remember("Beta goal: ship dashboard", category="goal", project="beta")
        ctx.engine.remember("Global constraint: stay offline", category="constraint")

        alpha = ctx.engine.project_view("alpha")
        beta = ctx.engine.project_view("beta")
        assert alpha.registered is True and alpha.orphaned is False
        assert alpha.name == "Alpha"
        assert [r.text for r in alpha.goals] == ["Alpha goal: ship context engine"]
        assert [r.text for r in alpha.constraints] == ["Global constraint: stay offline"]
        assert [r.text for r in beta.goals] == ["Beta goal: ship dashboard"]
        assert beta.description == ""

        overview = ctx.engine.project_intelligence().overview()
        assert overview["recognized_projects"] == ["alpha", "beta"]
        assert overview["orphaned_projects"] == []
        assert set(overview["active_projects"]) == {"alpha", "beta"}

    def test_orphaned_project_data_is_reported_not_invented(self, ctx) -> None:
        ctx.engine.remember("Gamma goal without registry entry", category="goal", project="gamma")
        view = ctx.engine.project_view("gamma")
        assert view.registered is False
        assert view.orphaned is True
        assert [r.text for r in view.goals] == ["Gamma goal without registry entry"]
        overview = ctx.engine.project_intelligence().overview()
        assert overview["orphaned_projects"] == ["gamma"]
        assert overview["recognized_projects"] == []

    def test_project_view_groups_categories_and_conflicts_and_stale(self, ctx) -> None:
        now = time.time()
        ctx.engine.remember("Goal text", category="goal", project="alpha")
        ctx.engine.remember(
            "The staging database is postgres", category="decision", project="alpha"
        )
        ctx.engine.remember(
            "The staging database is sqlite", category="decision", project="alpha"
        )
        ctx.engine.remember("Milestone one done", category="milestone", project="alpha",
                            meta={"status": "completed"})
        ctx.engine.remember("Milestone two open", category="milestone", project="alpha")
        ctx.engine.remember("Blocker text", category="blocker", project="alpha")
        # Insert an aged record directly so staleness is exercised from disk.
        ctx.store.record(
            "Old ongoing work",
            source="user",
            trust="auto",
            project="alpha",
            category="ongoing_work",
            created_at=now - 30 * 86400,
            meta={"provenance": "user_provided"},
        )
        view = ctx.engine.project_view("alpha")
        assert len(view.goals) == 1
        assert len(view.decisions) == 1  # second became a conflict
        assert len(view.conflicts) == 1
        assert [m.text for m in view.incomplete_milestones] == ["Milestone two open"]
        assert [b.text for b in view.blockers] == ["Blocker text"]
        assert view.stale_records

    def test_incomplete_milestones_require_explicit_incomplete_metadata(self, ctx) -> None:
        ctx.engine.remember("Milestone completed flag", category="milestone",
                            project="alpha", meta={"completed": True})
        ctx.engine.remember("Milestone done status", category="milestone",
                            project="alpha", meta={"status": "done"})
        ctx.engine.remember("Milestone with completed_at", category="milestone",
                            project="alpha", meta={"completed_at": 1234})
        ctx.engine.remember("Milestone open default", category="milestone", project="alpha")
        view = ctx.engine.project_view("alpha")
        assert [m.text for m in view.incomplete_milestones] == ["Milestone open default"]

    def test_record_dependencies_are_surfaced(self, ctx) -> None:
        ctx.engine.remember(
            "Publish release notes",
            category="milestone",
            project="alpha",
            meta={"depends_on": ["milestone-write-tests", "review"]},
        )
        view = ctx.engine.project_view("alpha")
        deps = {(d["from_record_id"], d["depends_on"], d["source"]) for d in view.dependencies}
        assert ("milestone-write-tests" in str(deps))
        targets = {d["depends_on"] for d in view.dependencies if d["source"] == "context_record"}
        assert targets == {"milestone-write-tests", "review"}


class TestVerifiedProgress:
    def test_completed_verified_task_is_progress_with_receipt_and_refs(self, ctx) -> None:
        ctx.projects.add("alpha", name="Alpha")
        ctx.engine.remember("Alpha goal: verify arithmetic", category="goal", project="alpha")
        svc = _service(ctx)
        planned = svc.plan("calculate 21*2", task_id="t1", project="alpha")
        assert planned["state"] == "APPROVED"
        ran = svc.run_task("t1")
        assert ran["state"] == "COMPLETED"

        view = ctx.engine.project_view("alpha")
        assert [t.task_id for t in view.tasks] == ["t1"]
        assert [t.task_id for t in view.verified_progress] == ["t1"]
        identity = view.tasks[0]
        assert identity.verified_progress is True
        assert identity.verification_status == "verified"
        assert identity.verified_receipt_ids
        assert "Verified completion of task 't1'" in identity.progress_statement

    def test_failed_task_is_not_verified_progress(self, ctx) -> None:
        svc = _service(ctx)
        svc.plan("calculate 21*2 using words that break parser", task_id="t-fail", project="alpha")
        ran = svc.run_task("t-fail")
        state = ran.get("state") or ran.get("task", {}).get("state")
        assert state == "FAILED"
        view = ctx.engine.project_view("alpha")
        assert view.tasks
        assert view.verified_progress == []
        assert view.tasks[0].failed >= 1
        # No ongoing-work progress record was written.
        assert not [
            record for record in ctx.store.list()
            if record.category == "ongoing_work"
        ]

    def test_pending_approval_task_is_not_progress(self, ctx) -> None:
        from openjarvis.tasks.service import TaskService

        tools = build_default_tools([])
        svc = TaskService(
            store=TaskStore(str(ctx.task_db_path)),
            tools=tools,
            project="alpha",
            context_engine=ctx.engine,
        )
        svc.plan("calculate 2+2", task_id="t1", project="alpha")
        view = ctx.engine.project_view("alpha")
        assert view.tasks[0].state == "APPROVED"
        assert view.verified_progress == []

    def test_verified_completion_writes_one_progress_record_idempotently(self, ctx) -> None:
        svc = _service(ctx)
        svc.plan("calculate 6*7", task_id="t1", project="alpha")
        svc.run_task("t1")
        progress = [
            record for record in ctx.store.list() if record.category == "ongoing_work"
        ]
        assert len(progress) == 1
        assert progress[0].source == "system:verified"
        assert progress[0].meta["provenance"] == "verified_system"
        assert progress[0].meta["task_completion"] == "t1"

        # Calling the recorder again does not duplicate.
        svc._record_verified_progress("t1")
        progress_again = [
            record for record in ctx.store.list() if record.category == "ongoing_work"
        ]
        assert len(progress_again) == 1

    def test_restart_continuity_reloads_same_project_state(self, ctx) -> None:
        ctx.projects.add("alpha", name="Alpha")
        svc = _service(ctx)
        svc.plan("calculate 8*8", task_id="t1", project="alpha")
        svc.run_task("t1")

        # Simulate a restart: brand-new stores and engine over the same files.
        from openjarvis.tasks.store import TaskStore

        restarted = ContextEngine(
            store=LocalFactStore(ctx.facts_path),
            projects=ProjectStore(ctx.projects_path),
            task_store=TaskStore(str(ctx.task_db_path)),
            task_db_path=ctx.task_db_path,
        )
        view = restarted.project_view("alpha")
        assert [t.task_id for t in view.tasks] == ["t1"]
        assert [t.task_id for t in view.verified_progress] == ["t1"]
        status = restarted.status()
        assert status["counts"]["authoritative"] >= 1
        recs = restarted.recommendations(project="alpha")
        assert recs["auto_executed"] is False

    def test_unverified_task_never_recorded_even_if_meta_exists(self, ctx) -> None:
        svc = _service(ctx)
        svc.plan("calculate 9*9", task_id="t1", project="alpha")
        # Mark the task COMPLETED in a way that lacks verified receipts.
        task_store = svc.store
        task_store.create_task(task_id="t-fake", goal="fake", project="alpha")
        task_store.save_plan(
            "t-fake",
            __import__("openjarvis.tasks.planner", fromlist=["TaskPlan"]).TaskPlan(
                goal="fake", actions=(), planner="manual"
            ),
        )
        task_store.transition(
            "t-fake",
            from_state=task_store.get_task("t-fake")["state"],
            to_state="COMPLETED",
            event="done",
        )
        svc._record_verified_progress("t-fake")
        assert not [
            record for record in ctx.store.list()
            if record.source == "system:verified"
        ]

    def test_task_action_dependencies_are_reported(self, ctx) -> None:
        svc = _service(ctx)
        plan = {
            "goal": "two step math",
            "actions": [
                {
                    "action_id": "a1",
                    "tool": "calculator",
                    "arguments": {"expression": "2+2"},
                    "description": "first",
                },
                {
                    "action_id": "a2",
                    "tool": "calculator",
                    "arguments": {"expression": "3+3"},
                    "description": "second",
                    "depends_on": ["a1"],
                },
            ],
        }
        svc.plan("two step math", plan_data=plan, task_id="tdep", project="alpha")
        view = ctx.engine.project_view("alpha")
        dep_pairs = {
            (d["from"], d["depends_on"], d["source"]) for d in view.dependencies
        }
        assert ("a2", "a1", "task_action") in dep_pairs
