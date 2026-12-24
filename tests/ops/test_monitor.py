"""Deterministic project monitoring and blocker detection tests."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from openjarvis.context.projects import ProjectView, TaskIdentity
from openjarvis.ops.monitor import (
    CONFIRMED_BLOCKER,
    INFO_WARNING,
    POSSIBLE_RISK,
    STATUS_BLOCKED,
    STATUS_HEALTHY,
    STATUS_NEEDS_ATTENTION,
    STATUS_STALE,
    STATUS_UNKNOWN,
    classify_project_status,
    detect_project_blockers,
)
from openjarvis.ops.monitor import collect_unknowns

from tests.ops._helpers import complete_verified_task, remember

REQUIRED_FINDING_FIELDS = {
    "id",
    "classification",
    "kind",
    "project",
    "task_id",
    "reason",
    "evidence_source",
    "evidence_ref",
    "timestamp",
    "severity",
    "recommended_next_step",
    "evidence",
}


def _task(
    task_id: str = "t1",
    *,
    state: str = "APPROVED",
    project: str = "alpha",
    updated_at: float | None = None,
    due_at: float = 0.0,
    action_statuses: dict[str, str] | None = None,
    dependencies: list[list[str]] | None = None,
    awaiting_approval: int = 0,
    failed: int = 0,
    blocked_reasons: list[str] | None = None,
) -> TaskIdentity:
    now = time.time()
    effective_updated = updated_at if updated_at is not None else now
    return TaskIdentity(
        task_id=task_id,
        goal=f"goal {task_id}",
        project=project,
        state=state,
        created_at=min(now - 100, effective_updated - 100),
        updated_at=effective_updated,
        actions_total=len(action_statuses or {}),
        succeeded=0,
        failed=failed,
        cancelled=0,
        pending=0,
        awaiting_approval=awaiting_approval,
        verified_actions=0,
        verification_status="not_verified",
        receipt_count=0,
        verified_receipt_ids=[],
        operation_ids=[],
        context_refs=[],
        action_ids=list((action_statuses or {}).keys()),
        action_statuses=dict(action_statuses or {}),
        dependencies=[(item[0], item[1]) for item in (dependencies or [])],
        blocked_reasons=list(blocked_reasons or []),
        failed_reasons=[],
        plan_notes=[],
        verified_progress=False,
        progress_statement="",
        due_at=due_at,
        meta={},
    )


def _view(tasks: list[TaskIdentity], *, slug: str = "alpha", last_activity: float | None = None) -> ProjectView:
    now = time.time()
    return ProjectView(
        slug=slug,
        name=slug.title(),
        registered=True,
        tasks=tasks,
        created_at=now - 1000,
        updated_at=last_activity if last_activity is not None else now,
        last_activity_at=last_activity if last_activity is not None else now,
    )


class TestProjectHealth:
    def test_healthy_project_has_no_false_blockers(self, env) -> None:
        remember(env, "Ship the alpha release", category="goal", project="alpha")
        complete_verified_task(env, "done-healthy", project="alpha")
        view = env.engine.project_view("alpha")
        findings = detect_project_blockers(view, now=time.time())
        assert findings == []
        status, reason, evidence = classify_project_status(view, findings)
        assert status == STATUS_HEALTHY
        assert "no blockers" in reason.lower()
        assert evidence
        assert view.verified_progress

    def test_empty_project_is_unknown_not_healthy_or_failed(self, env) -> None:
        env.project_store.add("empty", name="Empty")
        view = env.engine.project_view("empty")
        findings = detect_project_blockers(view, now=time.time())
        status, reason, _ = classify_project_status(view, findings)
        assert status == STATUS_UNKNOWN
        assert "unknown" in reason.lower()
        unknowns = collect_unknowns(view, findings, now=time.time())
        assert unknowns and unknowns[0]["classification"] == "unknown"

    def test_blocker_record_is_confirmed_with_full_evidence_and_resolution_clears_it(self, env) -> None:
        remember(env, "Waiting on vendor contract", category="blocker", project="alpha")
        view = env.engine.project_view("alpha")
        findings = detect_project_blockers(view, now=time.time())
        blocker = next(f for f in findings if f.kind == "blocker_record")
        payload = blocker.to_dict()
        assert REQUIRED_FINDING_FIELDS <= set(payload)
        assert payload["classification"] == CONFIRMED_BLOCKER
        assert payload["project"] == "alpha"
        assert payload["reason"]
        assert payload["evidence_source"].startswith("context_record:")
        assert payload["timestamp"]
        assert payload["severity"] == "high"
        assert payload["recommended_next_step"]
        assert payload["evidence"]
        status, _, _ = classify_project_status(view, findings)
        assert status == STATUS_BLOCKED

        remember(
            env,
            "Vendor contract signed",
            category="blocker",
            project="beta",
            meta={"status": "resolved"},
        )
        beta_view = env.engine.project_view("beta")
        beta_findings = detect_project_blockers(beta_view, now=time.time())
        assert not [f for f in beta_findings if f.kind == "blocker_record"]
        assert classify_project_status(beta_view, beta_findings)[0] == STATUS_HEALTHY

    def test_explicit_overdue_only_never_invents_deadlines(self, env) -> None:
        past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        outcome = remember(
            env,
            "Overdue explicit item",
            category="ongoing_work",
            project="alpha",
            meta={"due_at": past},
        )
        remember(
            env,
            "Text says due tomorrow but has no structured deadline",
            category="ongoing_work",
            project="alpha",
        )
        view = env.engine.project_view("alpha")
        findings = detect_project_blockers(view, now=time.time())
        overdue = [f for f in findings if f.kind == "overdue_work"]
        assert len(overdue) == 1
        assert overdue[0].evidence_ref == outcome.record.id
        assert overdue[0].classification == CONFIRMED_BLOCKER
        assert all("tomorrow" not in f.title for f in overdue)
        assert all(f.kind != "overdue_task" for f in findings)

    def test_conflict_is_confirmed_blocker(self, env) -> None:
        remember(env, "The staging database is postgres", category="decision", project="alpha")
        remember(env, "The staging database is sqlite", category="decision", project="alpha")
        view = env.engine.project_view("alpha")
        findings = detect_project_blockers(view, now=time.time())
        conflicts = [f for f in findings if f.kind == "unresolved_conflict"]
        assert conflicts
        assert conflicts[0].classification == CONFIRMED_BLOCKER
        assert conflicts[0].severity == "high"
        assert classify_project_status(view, findings)[0] == STATUS_BLOCKED

    def test_missing_information_is_possible_risk_not_confirmed_failure(self, env) -> None:
        remember(
            env,
            "Prepare the beta rollout",
            category="project",
            project="beta",
            meta={"missing_information": "rollout owner is unknown"},
        )
        view = env.engine.project_view("beta")
        findings = detect_project_blockers(view, now=time.time())
        missing = [f for f in findings if f.kind == "missing_information"]
        assert missing
        assert missing[0].classification == POSSIBLE_RISK
        assert missing[0].severity == "low"
        assert not [f for f in findings if f.classification == CONFIRMED_BLOCKER and "missing" in f.kind]
        status, _, _ = classify_project_status(view, findings)
        assert status == STATUS_NEEDS_ATTENTION

    def test_incomplete_milestone_and_withheld_records_are_informational(self, env) -> None:
        remember(
            env,
            "Launch beta to customers",
            category="milestone",
            project="beta",
            meta={"status": "open"},
        )
        remember(
            env,
            "Unverified guess about beta rollout date",
            category="knowledge",
            project="beta",
            provenance="unverified_inference",
        )
        view = env.engine.project_view("beta")
        findings = detect_project_blockers(view, now=time.time())
        kinds = {f.kind: f for f in findings}
        assert "incomplete_milestone" in kinds
        assert kinds["incomplete_milestone"].classification == INFO_WARNING
        assert "withheld_records" in kinds
        assert kinds["withheld_records"].classification == INFO_WARNING
        assert view.withheld >= 1
        status, _, _ = classify_project_status(view, findings)
        assert status == STATUS_NEEDS_ATTENTION


class TestTaskBlockers:
    def test_failed_task_and_blocked_action_are_confirmed(self) -> None:
        now = time.time()
        view = _view(
            [
                _task(
                    "t-fail",
                    state="FAILED",
                    updated_at=now - 30,
                    action_statuses={"a1": "FAILED"},
                    failed=1,
                    blocked_reasons=["a1: tool failed"],
                )
            ]
        )
        findings = detect_project_blockers(view, now=now)
        failed = [f for f in findings if f.kind == "failed_task"]
        assert failed and failed[0].task_id == "t-fail"
        assert failed[0].classification == CONFIRMED_BLOCKER
        assert REQUIRED_FINDING_FIELDS <= set(failed[0].to_dict())
        assert classify_project_status(view, findings)[0] == STATUS_BLOCKED

    def test_pending_approval_is_confirmed_but_project_needs_attention(self) -> None:
        now = time.time()
        view = _view(
            [
                _task(
                    "t-approval",
                    state="APPROVAL_REQUIRED",
                    awaiting_approval=1,
                    action_statuses={"a1": "AWAITING_APPROVAL"},
                )
            ]
        )
        findings = detect_project_blockers(view, now=now)
        pending = [f for f in findings if f.kind == "pending_approval"]
        assert pending and pending[0].classification == CONFIRMED_BLOCKER
        assert pending[0].task_id == "t-approval"
        status, reason, _ = classify_project_status(view, findings)
        assert status == STATUS_NEEDS_ATTENTION
        assert "awaiting approval" in reason

    def test_unresolved_dependency_confirmed_but_pending_dependency_is_only_warning(self) -> None:
        now = time.time()
        failed_dep = _view(
            [
                _task(
                    "t-dep-bad",
                    state="PARTIALLY_COMPLETED",
                    action_statuses={"a1": "FAILED", "a2": "BLOCKED"},
                    dependencies=[["a2", "a1"]],
                    failed=2,
                    blocked_reasons=["a2: dependency_failed on a1"],
                )
            ]
        )
        findings = detect_project_blockers(failed_dep, now=now)
        unresolved = [f for f in findings if f.kind == "unresolved_dependency"]
        assert unresolved and unresolved[0].classification == CONFIRMED_BLOCKER
        assert unresolved[0].task_id == "t-dep-bad"
        assert unresolved[0].action_id == "a2"

        pending_dep = _view(
            [
                _task(
                    "t-dep-ok",
                    state="APPROVED",
                    action_statuses={"a1": "APPROVED", "a2": "PENDING"},
                    dependencies=[["a2", "a1"]],
                )
            ]
        )
        pending_findings = detect_project_blockers(pending_dep, now=now)
        assert not [f for f in pending_findings if f.kind == "unresolved_dependency"]
        pending_warn = [f for f in pending_findings if f.kind == "dependency_pending"]
        assert pending_warn and pending_warn[0].classification == INFO_WARNING

    def test_overdue_task_uses_explicit_due_at_only(self) -> None:
        now = time.time()
        overdue_view = _view(
            [_task("t-overdue", state="APPROVED", due_at=now - 3600)]
        )
        findings = detect_project_blockers(overdue_view, now=now)
        overdue = [f for f in findings if f.kind == "overdue_task"]
        assert overdue and overdue[0].classification == CONFIRMED_BLOCKER
        assert overdue[0].task_id == "t-overdue"

        no_due = _view([_task("t-no-due", state="APPROVED", due_at=0.0)])
        assert not [f for f in detect_project_blockers(no_due, now=now) if f.kind == "overdue_task"]

    def test_stale_task_and_project_are_possible_risks_and_status_stale(self) -> None:
        old = time.time() - 10 * 86400
        view = _view(
            [_task("t-stale", state="APPROVED", updated_at=old, action_statuses={"a1": "APPROVED"})],
            last_activity=time.time() - 40 * 86400,
        )
        findings = detect_project_blockers(view, now=time.time())
        stale_task = [f for f in findings if f.kind == "stale_task"]
        stale_project = [f for f in findings if f.kind == "stale_project_update"]
        assert stale_task and stale_task[0].classification == POSSIBLE_RISK
        assert stale_project and stale_project[0].classification == POSSIBLE_RISK
        assert not [f for f in findings if f.classification == CONFIRMED_BLOCKER]
        status, _, _ = classify_project_status(view, findings)
        assert status == STATUS_STALE

    def test_stale_context_record_and_unknown_activity_do_not_become_failures(self, env) -> None:
        import json

        from openjarvis.context import ContextEngine
        from openjarvis.memory.store import LocalFactStore

        env.project_store.add("stale-demo", name="Stale Demo")
        view = env.engine.project_view("stale-demo")
        assert classify_project_status(view, [])[0] == STATUS_UNKNOWN
        stale_record = remember(
            env,
            "Old project note",
            category="project",
            project="stale-demo",
        )
        old = time.time() - 400 * 86400
        lines = [
            line
            for line in env.facts_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        rewritten = []
        for line in lines:
            data = json.loads(line)
            if data.get("id") == stale_record.record.id:
                data["created_at"] = old
                data["updated_at"] = old
            rewritten.append(json.dumps(data))
        env.facts_path.write_text("\n".join(rewritten) + "\n", encoding="utf-8")
        fresh_store = LocalFactStore(env.facts_path)
        fresh_engine = ContextEngine(
            store=fresh_store,
            projects=env.project_store,
            task_db_path=env.task_db,
        )
        view = fresh_engine.project_view("stale-demo")
        findings = detect_project_blockers(view, now=time.time())
        assert any(f.classification == POSSIBLE_RISK for f in findings)
        assert not any(f.classification == CONFIRMED_BLOCKER for f in findings)
