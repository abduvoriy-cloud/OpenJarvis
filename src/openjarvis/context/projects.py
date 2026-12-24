"""Project intelligence built from real tasks, receipts and memory records.

Nothing here invents project state.  Every field is derived from one of three
sources that already exist:

* the project registry (names, slugs, orphaning),
* current fact records scoped to a project (or global), read through the
  existing trust/lifecycle rules,
* Mission 11 task rows, actions and receipt payloads in ``TaskStore``.

"Verified progress" is stricter than "a task exists": it requires the task to
be COMPLETED, every action to have succeeded, the aggregate verification status
to be verified, and at least one receipt to say ``verification.verified``.
Failed, cancelled, partially completed, waiting or orphaned work is reported
as such and never counted as progress.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from openjarvis.context.models import (
    CATEGORY_BLOCKER,
    CATEGORY_CONSTRAINT,
    CATEGORY_DECISION,
    CATEGORY_GOAL,
    CATEGORY_KNOWLEDGE,
    CATEGORY_MILESTONE,
    CATEGORY_ONGOING_WORK,
    CATEGORY_PREFERENCE,
    CATEGORY_PROJECT,
    ContextRecord,
    due_timestamp,
    is_authoritative,
    normalize_category,
    normalize_provenance,
    provenance_of,
    record_category,
    record_meta,
    record_updated_at,
    stale_info,
)
from openjarvis.memory.projects import ProjectStore, normalize_slug
from openjarvis.memory.store import (
    KIND_EVENT,
    STATUS_ACTIVE,
    STATUS_CONFLICTED,
    STATUS_SUPERSEDED,
)

_TERMINAL_FAILED_TASK_STATES = frozenset({"FAILED", "CANCELLED"})
_ACTIVE_TASK_STATES = frozenset(
    {
        "REQUEST_RECEIVED",
        "UNDERSTANDING",
        "PLAN_CREATED",
        "APPROVAL_REQUIRED",
        "APPROVED",
        "EXECUTING",
        "VERIFYING",
    }
)
_COMPLETED_MILESTONE_STATES = frozenset({"done", "completed", "complete", "verified", "closed"})


def _parse_ts(value: Any) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        pass
    try:
        from datetime import datetime, timezone

        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (ValueError, TypeError, OverflowError):
        return 0.0


@dataclass(slots=True)
class TaskIdentity:
    """Compact, truthful view of one Mission 11 task for project context."""

    task_id: str
    goal: str
    project: str
    state: str
    created_at: float = 0.0
    updated_at: float = 0.0
    actions_total: int = 0
    succeeded: int = 0
    failed: int = 0
    cancelled: int = 0
    pending: int = 0
    awaiting_approval: int = 0
    verified_actions: int = 0
    verification_status: str = "not_verified"
    receipt_count: int = 0
    verified_receipt_ids: List[str] = field(default_factory=list)
    operation_ids: List[str] = field(default_factory=list)
    context_refs: List[str] = field(default_factory=list)
    action_ids: List[str] = field(default_factory=list)
    action_statuses: Dict[str, str] = field(default_factory=dict)
    dependencies: List[List[str]] = field(default_factory=list)
    blocked_reasons: List[str] = field(default_factory=list)
    failed_reasons: List[str] = field(default_factory=list)
    plan_notes: List[str] = field(default_factory=list)
    verified_progress: bool = False
    progress_statement: str = ""
    due_at: float = 0.0
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "project": self.project,
            "state": self.state,
            "created_at": round(self.created_at, 3),
            "updated_at": round(self.updated_at, 3),
            "actions_total": self.actions_total,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "cancelled": self.cancelled,
            "pending": self.pending,
            "awaiting_approval": self.awaiting_approval,
            "verified_actions": self.verified_actions,
            "verification_status": self.verification_status,
            "receipt_count": self.receipt_count,
            "verified_receipt_ids": list(self.verified_receipt_ids),
            "operation_ids": list(self.operation_ids),
            "context_refs": list(self.context_refs),
            "action_ids": list(self.action_ids),
            "action_statuses": dict(self.action_statuses),
            "dependencies": [list(item) for item in self.dependencies],
            "blocked_reasons": list(self.blocked_reasons),
            "failed_reasons": list(self.failed_reasons),
            "plan_notes": list(self.plan_notes),
            "verified_progress": self.verified_progress,
            "progress_statement": self.progress_statement,
            "due_at": round(self.due_at, 3),
        }


@dataclass(slots=True)
class ProjectView:
    """Read-only project intelligence for one slug."""

    slug: str
    name: str = ""
    description: str = ""
    registered: bool = False
    orphaned: bool = False
    created_at: float = 0.0
    updated_at: float = 0.0
    last_activity_at: float = 0.0
    goals: List[ContextRecord] = field(default_factory=list)
    project_notes: List[ContextRecord] = field(default_factory=list)
    preferences: List[ContextRecord] = field(default_factory=list)
    decisions: List[ContextRecord] = field(default_factory=list)
    constraints: List[ContextRecord] = field(default_factory=list)
    milestones: List[ContextRecord] = field(default_factory=list)
    blockers: List[ContextRecord] = field(default_factory=list)
    ongoing_work: List[ContextRecord] = field(default_factory=list)
    knowledge: List[ContextRecord] = field(default_factory=list)
    conflicts: List[ContextRecord] = field(default_factory=list)
    stale_records: List[ContextRecord] = field(default_factory=list)
    tasks: List[TaskIdentity] = field(default_factory=list)
    verified_progress: List[TaskIdentity] = field(default_factory=list)
    incomplete_milestones: List[ContextRecord] = field(default_factory=list)
    dependencies: List[Dict[str, Any]] = field(default_factory=list)
    withheld: int = 0
    unassigned_task_count: int = 0

    @property
    def all_records(self) -> List[ContextRecord]:
        return [
            *self.goals,
            *self.project_notes,
            *self.preferences,
            *self.decisions,
            *self.constraints,
            *self.milestones,
            *self.blockers,
            *self.ongoing_work,
            *self.knowledge,
        ]

    @property
    def has_data(self) -> bool:
        return bool(
            self.all_records
            or self.conflicts
            or self.tasks
            or self.registered
        )

    @property
    def active(self) -> bool:
        return bool(self.tasks or self.all_records or self.registered)

    def counts(self) -> Dict[str, int]:
        return {
            "goals": len(self.goals),
            "project_notes": len(self.project_notes),
            "preferences": len(self.preferences),
            "decisions": len(self.decisions),
            "constraints": len(self.constraints),
            "milestones": len(self.milestones),
            "blockers": len(self.blockers),
            "ongoing_work": len(self.ongoing_work),
            "knowledge": len(self.knowledge),
            "conflicts": len(self.conflicts),
            "stale": len(self.stale_records),
            "tasks": len(self.tasks),
            "verified_progress": len(self.verified_progress),
            "incomplete_milestones": len(self.incomplete_milestones),
            "withheld": self.withheld,
        }

    def to_dict(
        self,
        *,
        include_text: bool = True,
        include_meta: bool = True,
        include_tasks: bool = True,
    ) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "registered": self.registered,
            "orphaned": self.orphaned,
            "active": self.active,
            "created_at": round(self.created_at, 3),
            "updated_at": round(self.updated_at, 3),
            "last_activity_at": round(self.last_activity_at, 3),
            "counts": self.counts(),
            "goals": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.goals],
            "project_notes": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.project_notes],
            "preferences": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.preferences],
            "decisions": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.decisions],
            "constraints": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.constraints],
            "milestones": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.milestones],
            "blockers": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.blockers],
            "ongoing_work": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.ongoing_work],
            "knowledge": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.knowledge],
            "conflicts": [r.to_dict(include_text=include_text, include_meta=include_meta) for r in self.conflicts],
            "stale_records": [
                r.to_dict(include_text=include_text, include_meta=include_meta)
                for r in self.stale_records
            ],
            "incomplete_milestones": [
                r.to_dict(include_text=include_text, include_meta=include_meta)
                for r in self.incomplete_milestones
            ],
            "dependencies": [dict(item) for item in self.dependencies],
            "withheld": self.withheld,
            "unassigned_task_count": self.unassigned_task_count,
        }
        if include_tasks:
            data["tasks"] = [task.to_dict() for task in self.tasks]
            data["verified_progress"] = [task.to_dict() for task in self.verified_progress]
        return data


def _task_identity(task: Mapping[str, Any], store: Any) -> TaskIdentity:
    task_id = str(task.get("task_id") or "")
    actions: List[Dict[str, Any]] = []
    receipts: List[Dict[str, Any]] = []
    try:
        actions = list(store.get_actions(task_id))
    except Exception:  # noqa: BLE001 - read model must not crash
        actions = []
    try:
        receipts = list(store.get_receipts(task_id))
    except Exception:  # noqa: BLE001
        receipts = []
    counts: Dict[str, int] = {}
    for action in actions:
        status = str(action.get("status") or "")
        counts[status] = counts.get(status, 0) + 1
    succeeded = counts.get("SUCCEEDED", 0)
    failed = sum(
        counts.get(status, 0)
        for status in ("FAILED", "VERIFICATION_FAILED", "BLOCKED", "REJECTED")
    )
    cancelled = counts.get("CANCELLED", 0)
    pending = sum(
        counts.get(status, 0)
        for status in ("PENDING", "AWAITING_APPROVAL", "APPROVED", "EXECUTING")
    )
    awaiting = counts.get("AWAITING_APPROVAL", 0)
    verified_actions = sum(
        1
        for action in actions
        if action.get("status") == "SUCCEEDED"
        and str(action.get("verification_status") or "") == "verified"
    )
    if not actions:
        verification_status = "not_verified"
    elif any(
        str(action.get("verification_status") or "") == "verification_failed"
        for action in actions
    ):
        verification_status = "verification_failed"
    elif all(
        action.get("status") == "SUCCEEDED"
        and str(action.get("verification_status") or "") == "verified"
        for action in actions
    ):
        verification_status = "verified"
    else:
        verification_status = "not_verified"

    verified_receipt_ids: List[str] = []
    operation_ids: List[str] = []
    context_refs: List[str] = []
    for receipt in receipts:
        refs = receipt.get("evidence_refs") or {}
        if not isinstance(refs, Mapping):
            refs = {}
        operation_id = str(refs.get("operation_id") or "")
        if operation_id:
            operation_ids.append(operation_id)
        verification = receipt.get("verification") or {}
        if isinstance(verification, Mapping) and (
            verification.get("verified") is True
            or str(verification.get("status") or "") == "verified"
        ):
            verified_id = str(verification.get("receipt_id") or operation_id or "")
            if verified_id:
                verified_receipt_ids.append(verified_id)
        for ref in refs.get("context_refs") or []:
            if isinstance(ref, str) and ref:
                context_refs.append(ref)
            elif isinstance(ref, Mapping):
                ref_id = str(ref.get("id") or ref.get("record_id") or "")
                if ref_id:
                    context_refs.append(ref_id)

    state = str(task.get("state") or "")
    plan = task.get("plan") if isinstance(task.get("plan"), Mapping) else {}
    plan_notes = [str(note) for note in (plan.get("notes") or []) if str(note).strip()]
    summary = task.get("summary") if isinstance(task.get("summary"), Mapping) else {}
    verified_progress = (
        state == "COMPLETED"
        and bool(actions)
        and succeeded == len(actions)
        and failed == 0
        and cancelled == 0
        and verification_status == "verified"
        and bool(verified_receipt_ids)
    )
    blocked_reasons = [
        f"{action.get('action_id')}: {action.get('error') or 'blocked'}"
        for action in actions
        if action.get("status") in ("BLOCKED", "FAILED", "VERIFICATION_FAILED", "REJECTED")
        and (action.get("error") or action.get("status"))
    ]
    dependencies = [
        [str(action.get("action_id") or ""), str(dep)]
        for action in actions
        for dep in (action.get("depends_on") or [])
        if dep
    ]
    plan_meta = plan.get("meta") if isinstance(plan.get("meta"), Mapping) else {}
    due_at = (
        _parse_ts(task.get("due_at"))
        or _parse_ts(summary.get("due_at"))
        or _parse_ts(plan.get("due_at"))
        or _parse_ts(plan.get("deadline_at"))
        or _parse_ts(plan_meta.get("due_at"))
        or _parse_ts(plan_meta.get("deadline_at"))
    )
    statement = ""
    if verified_progress:
        statement = (
            f"Verified completion of task {task_id!r} ({verified_actions} verified "
            f"action(s), {len(verified_receipt_ids)} verified receipt(s))."
        )
    return TaskIdentity(
        task_id=task_id,
        goal=str(task.get("goal") or ""),
        project=str(task.get("project") or ""),
        state=state,
        created_at=float(task.get("created_at") or 0.0),
        updated_at=float(task.get("updated_at") or 0.0),
        actions_total=len(actions),
        succeeded=succeeded,
        failed=failed,
        cancelled=cancelled,
        pending=pending,
        awaiting_approval=awaiting,
        verified_actions=verified_actions,
        verification_status=verification_status,
        receipt_count=len(receipts),
        verified_receipt_ids=list(dict.fromkeys(verified_receipt_ids)),
        operation_ids=list(dict.fromkeys(operation_ids)),
        context_refs=list(dict.fromkeys(context_refs)),
        action_ids=[str(a.get("action_id") or "") for a in actions],
        action_statuses={
            str(a.get("action_id") or ""): str(a.get("status") or "")
            for a in actions
            if a.get("action_id")
        },
        dependencies=dependencies,
        blocked_reasons=blocked_reasons,
        failed_reasons=[str(item.get("error") or item.get("status") or "") for item in actions if item.get("status") != "SUCCEEDED" and item.get("error")],
        plan_notes=plan_notes,
        verified_progress=verified_progress,
        progress_statement=statement,
        due_at=due_at,
        meta={"summary": dict(summary)},
    )


class ProjectIntelligence:
    """Build project views from the fact store, registry and task store."""

    def __init__(
        self,
        *,
        fact_store: Any = None,
        project_store: Optional[ProjectStore] = None,
        task_store: Any = None,
        records: Optional[Sequence[Any]] = None,
        now: Optional[float] = None,
    ) -> None:
        self._fact_store = fact_store
        self._project_store = project_store or ProjectStore()
        self._task_store = task_store
        self._records = list(records) if records is not None else None
        self._now = now

    def _now_ts(self) -> float:
        return time.time() if self._now is None else float(self._now)

    def _load_records(self) -> List[Any]:
        if self._records is not None:
            return list(self._records)
        if self._fact_store is None:
            return []
        try:
            return list(self._fact_store.list())
        except Exception:  # noqa: BLE001 - intelligence degrades, never crashes
            return []

    def _load_tasks(self) -> List[Dict[str, Any]]:
        if self._task_store is None:
            return []
        try:
            return list(self._task_store.list_tasks(limit=500))
        except Exception:  # noqa: BLE001
            return []

    def recognized_slugs(self) -> List[str]:
        try:
            return sorted(project.slug for project in self._project_store.list())
        except Exception:  # noqa: BLE001
            return []

    def _data_slugs(self) -> set[str]:
        slugs = set()
        for record in self._load_records():
            slug = str(getattr(record, "project", "") or "").strip().lower()
            if slug:
                slugs.add(slug)
        for task in self._load_tasks():
            slug = str(task.get("project") or "").strip().lower()
            if slug:
                slugs.add(slug)
        return slugs

    def overview(self) -> Dict[str, Any]:
        recognized = self.recognized_slugs()
        data = self._data_slugs()
        return {
            "recognized_projects": recognized,
            "orphaned_projects": sorted(data - set(recognized)),
            "active_projects": sorted(set(recognized) | data),
        }

    def list_projects(self, *, include_orphans: bool = True) -> List[ProjectView]:
        registered = {project.slug: project for project in self._project_store.list()}
        data_slugs = self._data_slugs()
        slugs = set(registered) | (data_slugs if include_orphans else set())
        return [self._build(slug, registered.get(slug)) for slug in sorted(slugs)]

    def project(self, slug: str) -> ProjectView:
        key = normalize_slug(slug)
        project = self._project_store.get(key)
        return self._build(key, project)

    def _build(self, slug: str, project: Any) -> ProjectView:
        moment = self._now_ts()
        view = ProjectView(
            slug=slug,
            name=str(getattr(project, "name", "") or ""),
            description=str(getattr(project, "description", "") or ""),
            registered=project is not None,
            orphaned=project is None,
            created_at=float(getattr(project, "created_at", 0.0) or 0.0),
            updated_at=float(getattr(project, "updated_at", 0.0) or 0.0),
        )
        groups = {
            CATEGORY_GOAL: view.goals,
            CATEGORY_PROJECT: view.project_notes,
            CATEGORY_PREFERENCE: view.preferences,
            CATEGORY_DECISION: view.decisions,
            CATEGORY_CONSTRAINT: view.constraints,
            CATEGORY_MILESTONE: view.milestones,
            CATEGORY_BLOCKER: view.blockers,
            CATEGORY_ONGOING_WORK: view.ongoing_work,
            CATEGORY_KNOWLEDGE: view.knowledge,
        }
        latest = view.updated_at
        for record in self._load_records():
            record_project = str(getattr(record, "project", "") or "").strip().lower()
            if record_project and record_project != slug:
                continue
            # Global records are visible to a project, but only records that
            # are genuinely current or disputed are part of its intelligence.
            status = str(getattr(record, "status", STATUS_ACTIVE) or STATUS_ACTIVE)
            if status == STATUS_SUPERSEDED:
                continue
            if status == STATUS_CONFLICTED:
                view.conflicts.append(ContextRecord.from_fact(record, now=moment))
                latest = max(latest, record_updated_at(record))
                continue
            recallable = getattr(record, "recallable", None)
            if recallable is None:
                recallable = bool(getattr(record, "trusted_for_recall", False))
            if not recallable:
                view.withheld += 1
                continue
            record_view = ContextRecord.from_fact(record, now=moment)
            if record_view.stale:
                view.stale_records.append(record_view)
            category = normalize_category(record_category(record))
            if category in groups:
                groups[category].append(record_view)
            else:
                view.knowledge.append(record_view)
            latest = max(latest, record_updated_at(record))
            meta = record_meta(record)
            if category == CATEGORY_MILESTONE:
                state = str(meta.get("status") or meta.get("state") or "").strip().lower()
                completed = (
                    state in _COMPLETED_MILESTONE_STATES
                    or meta.get("completed") is True
                    or meta.get("completed_at") not in (None, "", 0, 0.0)
                )
                if not completed:
                    view.incomplete_milestones.append(record_view)
            raw_deps = meta.get("depends_on") or meta.get("dependencies")
            if isinstance(raw_deps, str):
                raw_deps = [raw_deps]
            if isinstance(raw_deps, (list, tuple)):
                for dep in raw_deps:
                    if isinstance(dep, Mapping):
                        target = dep.get("id") or dep.get("task_id") or dep.get("milestone")
                    else:
                        target = dep
                    if target:
                        view.dependencies.append(
                            {
                                "from_record_id": record_view.id,
                                "from": record_view.text,
                                "depends_on": str(target),
                                "source": "context_record",
                            }
                        )
        if self._task_store is not None:
            all_tasks = self._load_tasks()
            for task in all_tasks:
                task_project = str(task.get("project") or "").strip().lower()
                if not task_project:
                    view.unassigned_task_count += 1
                if task_project != slug:
                    continue
                identity = _task_identity(task, self._task_store)
                view.tasks.append(identity)
                if identity.verified_progress:
                    view.verified_progress.append(identity)
                for action_id, dep in identity.dependencies:
                    view.dependencies.append(
                        {
                            "from_task_id": identity.task_id,
                            "from": action_id,
                            "depends_on": dep,
                            "source": "task_action",
                        }
                    )
                latest = max(latest, identity.updated_at or identity.created_at)
        view.last_activity_at = latest
        for collection in (
            view.goals,
            view.decisions,
            view.constraints,
            view.preferences,
            view.milestones,
            view.blockers,
            view.ongoing_work,
            view.knowledge,
            view.project_notes,
        ):
            collection.sort(
                key=lambda record: (
                    bool(record.authoritative),
                    float(record.importance or 0.0),
                    record.updated_at,
                    record.id,
                ),
                reverse=True,
            )
        return view


__all__ = [
    "ProjectIntelligence",
    "ProjectView",
    "TaskIdentity",
]
