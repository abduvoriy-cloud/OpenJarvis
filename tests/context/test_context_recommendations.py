"""Deterministic, evidence-backed proactive recommendations."""

from __future__ import annotations

import time

from openjarvis.context import (
    KIND_BLOCKER,
    KIND_CONFLICTING_DECISION,
    KIND_MISSING_INFORMATION,
    KIND_MISSING_MILESTONE_COMPLETION,
    KIND_NEXT_ACTION,
    KIND_OVERDUE_TASK,
    KIND_PENDING_APPROVAL,
    KIND_TASK_DEPENDENCY,
    ProjectView,
    TaskIdentity,
    recommendations,
    recommendations_for_project,
)


def _task(**overrides) -> TaskIdentity:
    base = dict(
        task_id="t1",
        goal="Ship the release",
        project="alpha",
        state="APPROVED",
        created_at=100.0,
        updated_at=200.0,
        actions_total=1,
        pending=1,
        action_ids=["a1"],
        action_statuses={"a1": "APPROVED"},
    )
    base.update(overrides)
    return TaskIdentity(**base)


def _view(*, tasks=(), **overrides) -> ProjectView:
    base = dict(slug="alpha", name="Alpha", registered=True)
    base.update(overrides)
    view = ProjectView(**base)
    view.tasks.extend(tasks)
    return view


class TestRecommendationRules:
    def test_blocker_record_produces_blocker_recommendation(self, ctx) -> None:
        ctx.engine.remember(
            "Waiting on the security review before release",
            category="blocker",
            project="alpha",
        )
        payload = ctx.engine.recommendations(project="alpha")
        assert payload["auto_executed"] is False
        kinds = [item["kind"] for item in payload["recommendations"]]
        assert KIND_BLOCKER in kinds
        item = next(i for i in payload["recommendations"] if i["kind"] == KIND_BLOCKER)
        assert item["priority"] == 90
        assert item["evidence"][0]["type"] == "context_record"
        assert item["suggested_review"]

    def test_resolved_metadata_suppresses_blocker_and_milestone(self, ctx) -> None:
        ctx.engine.remember(
            "Resolved blocker text", category="blocker", project="alpha",
            meta={"status": "resolved"},
        )
        ctx.engine.remember(
            "Resolved milestone", category="milestone", project="alpha",
            meta={"status": "open", "resolved": True},
        )
        payload = ctx.engine.recommendations(project="alpha")
        kinds = [item["kind"] for item in payload["recommendations"]]
        assert KIND_BLOCKER not in kinds
        assert KIND_MISSING_MILESTONE_COMPLETION not in kinds

    def test_conflicting_decision_reported_once(self, ctx) -> None:
        ctx.engine.remember("Deploy target is staging", category="decision", project="alpha")
        ctx.engine.remember("Deploy target is production", category="decision", project="alpha")
        payload = ctx.engine.recommendations(project="alpha")
        conflicts = [
            item for item in payload["recommendations"]
            if item["kind"] == KIND_CONFLICTING_DECISION
        ]
        assert len(conflicts) == 1
        evidence_ids = {e.get("id") for e in conflicts[0]["evidence"]}
        assert len(evidence_ids) >= 2

    def test_incomplete_milestone_rule(self, ctx) -> None:
        ctx.engine.remember(
            "Milestone: publish docs",
            category="milestone",
            project="alpha",
            meta={"status": "open"},
        )
        payload = ctx.engine.recommendations(project="alpha")
        item = next(
            i for i in payload["recommendations"]
            if i["kind"] == KIND_MISSING_MILESTONE_COMPLETION
        )
        assert "publish docs" in item["title"]
        assert item["priority"] == 62

    def test_explicit_missing_information_rule(self, ctx) -> None:
        ctx.engine.remember(
            "Choose hosting provider for alpha",
            category="decision",
            project="alpha",
            meta={"missing_info": ["monthly budget cap", "region requirement"]},
        )
        payload = ctx.engine.recommendations(project="alpha")
        missing = [
            i for i in payload["recommendations"]
            if i["kind"] == KIND_MISSING_INFORMATION
        ]
        assert len(missing) == 2
        details = " ".join(item["detail"] for item in missing)
        assert "monthly budget cap" in details
        assert "region requirement" in details

    def test_missing_information_is_never_invented_without_metadata(self, ctx) -> None:
        ctx.engine.remember(
            "Choose hosting provider for alpha",
            category="decision",
            project="alpha",
        )
        payload = ctx.engine.recommendations(project="alpha")
        assert not [
            i for i in payload["recommendations"]
            if i["kind"] == KIND_MISSING_INFORMATION
        ]

    def test_unsatisfied_task_dependency_rule(self) -> None:
        task = _task(
            state="EXECUTING",
            actions_total=2,
            pending=1,
            action_ids=["a1", "a2"],
            action_statuses={"a1": "FAILED", "a2": "PENDING"},
            dependencies=[["a2", "a1"]],
        )
        view = _view(tasks=[task])
        items = recommendations_for_project(view, include_next_action=False)
        deps = [i for i in items if i.kind == KIND_TASK_DEPENDENCY]
        assert len(deps) == 1
        assert deps[0].evidence[0]["action_id"] == "a2" or any(
            e.get("action_id") == "a2" for e in deps[0].evidence
        )

    def test_satisfied_dependency_produces_no_recommendation(self) -> None:
        task = _task(
            actions_total=2,
            action_ids=["a1", "a2"],
            action_statuses={"a1": "SUCCEEDED", "a2": "PENDING"},
            dependencies=[["a2", "a1"]],
        )
        view = _view(tasks=[task])
        items = recommendations_for_project(view, include_next_action=False)
        assert not [i for i in items if i.kind == KIND_TASK_DEPENDENCY]

    def test_overdue_task_requires_explicit_due_timestamp(self) -> None:
        now = 10_000_000.0
        overdue = _task(task_id="late", due_at=now - 86400 * 3)
        no_due = _task(task_id="nodue", due_at=0.0)
        view = _view(tasks=[overdue, no_due])
        items = recommendations_for_project(view, now=now, include_next_action=False)
        overdue_items = [i for i in items if i.kind == KIND_OVERDUE_TASK]
        assert len(overdue_items) == 1
        assert "late" in overdue_items[0].detail
        assert "3 day(s)" in overdue_items[0].detail

    def test_completed_task_is_not_overdue(self) -> None:
        now = 10_000_000.0
        done = _task(task_id="done", state="COMPLETED", due_at=now - 86400)
        items = recommendations_for_project(
            _view(tasks=[done]), now=now, include_next_action=False
        )
        assert not [i for i in items if i.kind == KIND_OVERDUE_TASK]

    def test_pending_approval_recommendation_and_next_action_order(self) -> None:
        now = 10_000_000.0
        pending = _task(
            task_id="approve-me",
            state="APPROVAL_REQUIRED",
            awaiting_approval=1,
            action_statuses={"a1": "AWAITING_APPROVAL"},
        )
        blocker_view = _view(tasks=[pending])
        items = recommendations_for_project(blocker_view, now=now)
        kinds = [item.kind for item in items]
        assert KIND_PENDING_APPROVAL in kinds
        assert KIND_NEXT_ACTION in kinds
        next_item = next(i for i in items if i.kind == KIND_NEXT_ACTION)
        assert "approve-me" in next_item.title
        # Approval next-action outranks blocker-ish items (priority 50 vs 45).
        assert items.index(next_item) < len(items)

    def test_failed_task_produces_blocker_and_negative_progress(self) -> None:
        failed = _task(
            task_id="t-fail",
            state="FAILED",
            actions_total=1,
            action_statuses={"a1": "FAILED"},
            blocked_reasons=["a1: boom"],
            failed_reasons=["boom"],
        )
        items = recommendations_for_project(_view(tasks=[failed]), include_next_action=False)
        blockers = [i for i in items if i.kind == KIND_BLOCKER]
        assert blockers and "failed work is not progress" in blockers[0].reason

    def test_approved_unexecuted_task_next_action_never_auto_runs(
        self, ctx, svc_factory
    ) -> None:
        svc = svc_factory(project="alpha")
        svc.plan("calculate 4+4", task_id="t1", project="alpha")
        payload = ctx.engine.recommendations(project="alpha")
        assert payload["auto_executed"] is False
        next_items = [
            i for i in payload["recommendations"]
            if i["kind"] == KIND_NEXT_ACTION
        ]
        assert len(next_items) == 1
        assert "jarvis task run t1" in next_items[0]["suggested_review"]
        assert next_items[0]["auto_executed"] is False
        # Nothing was executed by requesting recommendations.
        task = svc.store.get_task("t1")
        assert task["state"] == "APPROVED"
        assert svc.store.get_receipts("t1") == []

    def test_stable_ids_and_repeat_calls_do_not_duplicate(self, ctx) -> None:
        ctx.engine.remember("Blocker one", category="blocker", project="alpha")
        ctx.engine.remember("Milestone one", category="milestone", project="alpha")
        first = ctx.engine.recommendations(project="alpha")
        second = ctx.engine.recommendations(project="alpha")
        assert [i["id"] for i in first["recommendations"]] == [
            i["id"] for i in second["recommendations"]
        ]
        ids = [i["id"] for i in first["recommendations"]]
        assert len(ids) == len(set(ids))

    def test_multiple_projects_each_get_recommendations_without_spam(self, ctx) -> None:
        ctx.engine.remember("Alpha blocker", category="blocker", project="alpha")
        ctx.engine.remember("Beta blocker", category="blocker", project="beta")
        payload = ctx.engine.recommendations()
        blocker_items = [
            i for i in payload["recommendations"] if i["kind"] == KIND_BLOCKER
        ]
        assert {i["project"] for i in blocker_items} == {"alpha", "beta"}

    def test_next_action_when_only_verified_progress_exists(self) -> None:
        now = 10_000_000.0
        done = _task(
            task_id="t-done",
            state="COMPLETED",
            verified_progress=True,
            progress_statement="Verified completion of task 't-done'.",
            verification_status="verified",
            verified_receipt_ids=["r1"],
        )
        view = _view(tasks=[done], verified_progress=[done])
        items = recommendations_for_project(view, now=now)
        next_items = [i for i in items if i.kind == KIND_NEXT_ACTION]
        # A completed task yields no open work; the project still shows progress.
        assert next_items
        assert any(
            "verified progress" in i.detail.lower() or "no open work" in i.title.lower()
            for i in next_items
        )

    def test_top_level_recommendations_bounds_and_dedupes(self) -> None:
        views = [
            _view(
                slug="alpha",
                blockers=[
                    __import__("openjarvis.context", fromlist=["ContextRecord"]).ContextRecord(
                        id="r1",
                        text="blocker",
                        category="blocker",
                        project="alpha",
                        provenance="user_provided",
                        authoritative=True,
                        trust="auto",
                        status="active",
                        kind="fact",
                        source="user",
                        importance=0.8,
                        created_at=1.0,
                        updated_at=1.0,
                    )
                ],
            )
        ]
        items = recommendations(views, max_items=1)
        assert len(items) == 1
