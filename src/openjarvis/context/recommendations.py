"""Deterministic, evidence-backed proactive recommendations.

Recommendations are *observations with a suggested review step*, never actions.
Nothing here executes a tool, sends a notification, sets a deadline, or invents
progress.  Every rule is driven by explicit structured evidence:

* blocker records and failed/blocked task actions;
* stored or active conflicting decision/goal/preference/constraint records;
* milestone records whose explicit status says they are incomplete;
* explicit missing-information metadata on a record;
* task actions whose dependency has not succeeded;
* explicit due/deadline timestamps on unfinished tasks;
* tasks waiting for operator approval;
* one deterministic next action per project with recorded work.

IDs are stable hashes of kind, project and evidence identifiers, ordering is
fixed, and duplicate evidence produces one item, so repeated calls do not spam.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set

from openjarvis.context.models import (
    CATEGORY_BLOCKER,
    CATEGORY_CONSTRAINT,
    CATEGORY_DECISION,
    CATEGORY_GOAL,
    CATEGORY_MILESTONE,
    CATEGORY_ONGOING_WORK,
    CATEGORY_PREFERENCE,
    PROTECTED_CATEGORIES,
    ContextRecord,
    due_timestamp,
    normalize_category,
    record_category,
    record_meta,
    stable_id,
)
from openjarvis.context.projects import ProjectView, TaskIdentity
from openjarvis.memory.conflicts import find_conflicts
from openjarvis.memory.store import STATUS_CONFLICTED

KIND_BLOCKER = "blocker"
KIND_CONFLICTING_DECISION = "conflicting_decision"
KIND_MISSING_MILESTONE_COMPLETION = "missing_milestone_completion"
KIND_MISSING_INFORMATION = "missing_information"
KIND_TASK_DEPENDENCY = "task_dependency"
KIND_OVERDUE_TASK = "overdue_task"
KIND_PENDING_APPROVAL = "pending_approval"
KIND_NEXT_ACTION = "next_action"

_RULE_ORDER = {
    KIND_CONFLICTING_DECISION: 0,
    KIND_BLOCKER: 1,
    KIND_OVERDUE_TASK: 2,
    KIND_PENDING_APPROVAL: 3,
    KIND_TASK_DEPENDENCY: 4,
    KIND_MISSING_INFORMATION: 5,
    KIND_MISSING_MILESTONE_COMPLETION: 6,
    KIND_NEXT_ACTION: 7,
}

_RESOLVED_STATES = frozenset(
    {"done", "completed", "complete", "resolved", "closed", "verified", "cancelled"}
)
_MISSING_INFO_KEYS = (
    "missing_info",
    "missing_information",
    "open_question",
    "open_questions",
    "needs_information",
    "unknowns",
)


@dataclass(slots=True)
class Recommendation:
    id: str
    kind: str
    priority: int
    project: str
    title: str
    detail: str
    reason: str
    evidence: List[Dict[str, Any]] = field(default_factory=list)
    suggested_review: str = ""
    auto_executed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "priority": self.priority,
            "project": self.project,
            "title": self.title,
            "detail": self.detail,
            "reason": self.reason,
            "evidence": [dict(item) for item in self.evidence],
            "suggested_review": self.suggested_review,
            "auto_executed": False,
        }


def _record_evidence(record: ContextRecord | Any) -> Dict[str, Any]:
    if isinstance(record, ContextRecord):
        return {
            "type": "context_record",
            "id": record.id,
            "category": record.category,
            "provenance": record.provenance,
            "project": record.project,
            "status": record.status,
        }
    return {
        "type": "context_record",
        "id": str(getattr(record, "record_id", "") or ""),
        "category": getattr(record, "category", ""),
        "provenance": getattr(record, "provenance", ""),
        "project": getattr(record, "project", ""),
        "status": "active",
    }


def _task_evidence(task: TaskIdentity, *, action_id: str = "") -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "type": "task",
        "id": task.task_id,
        "state": task.state,
        "verification_status": task.verification_status,
    }
    if action_id:
        data["action_id"] = action_id
        data["action_status"] = task.action_statuses.get(action_id, "")
    if task.verified_receipt_ids:
        data["receipt_ids"] = list(task.verified_receipt_ids)
    if task.operation_ids:
        data["operation_ids"] = list(task.operation_ids)
    return data


def _snip(text: str, limit: int = 140) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _make(
    kind: str,
    priority: int,
    project: str,
    title: str,
    detail: str,
    reason: str,
    evidence: Sequence[Mapping[str, Any]],
    suggested_review: str = "",
) -> Recommendation:
    evidence_list = [dict(item) for item in evidence]
    identity_parts = [kind, project]
    for item in evidence_list:
        identity_parts.append(
            f"{item.get('type', '')}:{item.get('id', '')}:{item.get('action_id', '')}"
        )
    return Recommendation(
        id=stable_id("ctxrec", *identity_parts),
        kind=kind,
        priority=int(priority),
        project=project,
        title=title,
        detail=detail,
        reason=reason,
        evidence=evidence_list,
        suggested_review=suggested_review,
    )


def _is_resolved(record: ContextRecord) -> bool:
    meta = record.meta or {}
    state = str(meta.get("status") or meta.get("state") or "").strip().lower()
    return state in _RESOLVED_STATES or meta.get("resolved") is True


def _missing_information_items(meta: Mapping[str, Any]) -> List[str]:
    found: List[str] = []
    for key in _MISSING_INFO_KEYS:
        if key not in meta:
            continue
        value = meta.get(key)
        if value is None or value is False:
            continue
        if isinstance(value, str):
            if value.strip():
                found.append(value.strip())
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, str) and item.strip():
                    found.append(item.strip())
                elif isinstance(item, Mapping):
                    text = item.get("question") or item.get("text") or item.get("detail")
                    if text:
                        found.append(str(text).strip())
        elif isinstance(value, Mapping):
            text = value.get("question") or value.get("text") or value.get("detail")
            if text:
                found.append(str(text).strip())
        elif value is True:
            found.append(f"explicit {key} flag")
    return list(dict.fromkeys(found))


def recommendations_for_project(
    view: ProjectView,
    *,
    now: Optional[float] = None,
    include_next_action: bool = True,
) -> List[Recommendation]:
    """Deterministic recommendations for one project view."""
    moment = time.time() if now is None else float(now)
    project = view.slug
    items: List[Recommendation] = []

    # -- conflicting decisions / protected context -------------------------
    handled_conflict_pairs: Set[tuple[str, ...]] = set()
    for record in view.conflicts:
        category = normalize_category(record.category)
        meta = record.meta or {}
        if _is_resolved(record):
            continue
        rivals = [
            candidate
            for candidate in view.all_records
            if candidate.id != record.id
            and candidate.status not in ("superseded", STATUS_CONFLICTED)
            and find_conflicts(record.text, [_as_fact(candidate)], project=record.project or project)
        ]
        evidence: List[Dict[str, Any]] = [_record_evidence(record)]
        for rival in rivals:
            evidence.append(_record_evidence(rival))
        if rivals:
            pair = tuple(sorted(item.get("id", "") for item in evidence))
            if pair in handled_conflict_pairs:
                continue
            handled_conflict_pairs.add(pair)
        label = category or "decision/context"
        detail = (
            f"Stored {label} record conflicts with existing evidence: "
            f"\"{_snip(record.text)}\". The existing record was preserved and "
            "neither value is treated as authoritative until the user decides."
        )
        items.append(
            _make(
                KIND_CONFLICTING_DECISION,
                88,
                project,
                f"Conflicting {label} needs review",
                detail,
                "conflict record is stored as conflicted, or active records contradict each other",
                evidence,
                "Inspect both records with `jarvis context conflicts` and resolve with "
                "`jarvis memory resolve <record-id> --keep <id>` or `--discard`.",
            )
        )

    # Pairwise active contradictions (not stored as conflicted, e.g. imported
    # or hand-edited records).  Only explicit parsed assertions are compared.
    active_records = [
        record
        for record in view.all_records
        if record.status not in ("superseded", STATUS_CONFLICTED)
    ]
    for index, left in enumerate(active_records):
        for right in active_records[index + 1 :]:
            if find_conflicts(left.text, [_as_fact(right)], project=left.project or project):
                pair = tuple(sorted([left.id, right.id]))
                if pair in handled_conflict_pairs:
                    continue
                handled_conflict_pairs.add(pair)
                label_left = left.category or "context"
                items.append(
                    _make(
                        KIND_CONFLICTING_DECISION,
                        88,
                        project,
                        "Active records disagree",
                        (
                            f"Two active {label_left} records disagree: "
                            f"\"{_snip(left.text)}\" vs \"{_snip(right.text)}\". "
                            "Neither is auto-selected."
                        ),
                        "conservative assertion conflict parser found the same subject with different values",
                        [_record_evidence(left), _record_evidence(right)],
                        "Ask the user which value is current; do not pick one automatically.",
                    )
                )

    # -- blockers ----------------------------------------------------------
    for record in view.blockers:
        if _is_resolved(record):
            continue
        items.append(
            _make(
                KIND_BLOCKER,
                90,
                project,
                f"Blocker: {_snip(record.text, 70)}",
                f"Recorded blocker: \"{_snip(record.text, 220)}\".",
                "active blocker record with no resolved/completed state in metadata",
                [_record_evidence(record)],
                "Review the blocker record; update or resolve it only after confirming with the user.",
            )
        )
    for task in view.tasks:
        if task.state in ("FAILED", "PARTIALLY_COMPLETED") or task.blocked_reasons:
            evidence = [_task_evidence(task)]
            for reason in task.blocked_reasons[:3]:
                evidence.append(
                    {
                        "type": "action_failure",
                        "task_id": task.task_id,
                        "detail": reason,
                    }
                )
            items.append(
                _make(
                    KIND_BLOCKER,
                    86,
                    project,
                    f"Task blocked or failed: {_snip(task.goal, 70)}",
                    (
                        f"Task {task.task_id} is {task.state}; "
                        f"{task.failed} failed/blocked action(s). "
                        + ("; ".join(task.blocked_reasons[:2]) if task.blocked_reasons else "")
                    ).strip(),
                    "task state or action status shows failure/blocking; failed work is not progress",
                    evidence,
                    f"Inspect with `jarvis task status {task.task_id}`.",
                )
            )

    # -- missing milestone completion -------------------------------------
    for record in view.incomplete_milestones:
        if _is_resolved(record):
            continue
        state = str((record.meta or {}).get("status") or "open").strip().lower()
        items.append(
            _make(
                KIND_MISSING_MILESTONE_COMPLETION,
                62,
                project,
                f"Milestone not complete: {_snip(record.text, 70)}",
                (
                    f"Milestone \"{_snip(record.text, 200)}\" is marked '{state}' and "
                    "has no completion timestamp."
                ),
                "milestone record has explicit incomplete status/completed=false metadata",
                [_record_evidence(record)],
                "Confirm with the user whether the milestone is still open or completed; do not mark it done automatically.",
            )
        )

    # -- missing information (explicit metadata only) ----------------------
    for record in [*view.all_records, *view.milestones, *view.blockers]:
        if _is_resolved(record):
            continue
        for missing in _missing_information_items(record.meta or {}):
            items.append(
                _make(
                    KIND_MISSING_INFORMATION,
                    65,
                    project,
                    f"Missing information: {_snip(missing, 65)}",
                    (
                        f"Explicitly recorded missing information for \"{_snip(record.text, 140)}\": "
                        f"{missing}"
                    ),
                    "record metadata explicitly lists missing/open information",
                    [
                        _record_evidence(record),
                        {
                            "type": "missing_information",
                            "id": missing,
                            "detail": missing,
                        },
                    ],
                    "Ask the user for the missing detail before relying on this record.",
                )
            )

    # -- task dependencies -------------------------------------------------
    task_by_id = {task.task_id: task for task in view.tasks}
    for task in view.tasks:
        for action_id, dep in task.dependencies:
            if action_id and dep in task.action_statuses:
                dep_status = task.action_statuses.get(dep, "")
                if dep_status == "SUCCEEDED":
                    continue
                items.append(
                    _make(
                        KIND_TASK_DEPENDENCY,
                        70,
                        project,
                        f"Dependency not satisfied in task {task.task_id}",
                        (
                            f"Action '{action_id}' depends on '{dep}', currently {dep_status or 'unknown'}. "
                            "The dependent action cannot run until the dependency succeeds."
                        ),
                        "task action dependency points to an action that has not succeeded",
                        [_task_evidence(task, action_id=action_id), _task_evidence(task, action_id=dep)],
                        f"Inspect the dependency chain with `jarvis task status {task.task_id}`.",
                    )
                )
            elif action_id and dep in task_by_id:
                target = task_by_id[dep]
                if target.state == "COMPLETED" and target.verification_status == "verified":
                    continue
                items.append(
                    _make(
                        KIND_TASK_DEPENDENCY,
                        70,
                        project,
                        f"Task {task.task_id} depends on task {dep}",
                        (
                            f"Action '{action_id}' depends on task {dep}, which is "
                            f"{target.state} ({target.verification_status})."
                        ),
                        "task dependency points to a task without verified completion",
                        [_task_evidence(task, action_id=action_id), _task_evidence(target)],
                        f"Inspect both tasks with `jarvis task status`.",
                    )
                )

    # -- overdue tasks (explicit due_at/deadline_at only) ------------------
    for task in view.tasks:
        if task.state in ("COMPLETED", "CANCELLED"):
            continue
        if task.due_at > 0 and task.due_at < moment:
            overdue_days = int(max(0.0, moment - task.due_at) // 86400)
            items.append(
                _make(
                    KIND_OVERDUE_TASK,
                    86,
                    project,
                    f"Overdue task: {_snip(task.goal, 70)}",
                    (
                        f"Task {task.task_id} is {task.state} and its explicit deadline "
                        f"passed {overdue_days} day(s) ago."
                    ),
                    "task has an explicit due_at/deadline_at timestamp in the past and is unfinished",
                    [_task_evidence(task)],
                    f"Inspect with `jarvis task status {task.task_id}`; nothing was auto-run.",
                )
            )
    for record in [*view.ongoing_work, *view.blockers, *view.milestones]:
        if _is_resolved(record):
            continue
        due = due_timestamp(record)
        if due > 0 and due < moment:
            items.append(
                _make(
                    KIND_OVERDUE_TASK,
                    74,
                    project,
                    f"Overdue item: {_snip(record.text, 70)}",
                    (
                        f"Record \"{_snip(record.text, 180)}\" has an explicit deadline "
                        "that has passed."
                    ),
                    "record metadata has an explicit due_at/deadline_at timestamp in the past",
                    [_record_evidence(record)],
                    "Ask the user whether this item is still open; no deadline was inferred.",
                )
            )

    # -- pending approvals -------------------------------------------------
    for task in view.tasks:
        if task.state == "APPROVAL_REQUIRED" or task.awaiting_approval > 0:
            items.append(
                _make(
                    KIND_PENDING_APPROVAL,
                    85,
                    project,
                    f"Approval pending: {_snip(task.goal, 70)}",
                    (
                        f"Task {task.task_id} has {task.awaiting_approval} action(s) awaiting "
                        "explicit approval; no action has run."
                    ),
                    "persisted task/action state shows approval pending",
                    [_task_evidence(task)],
                    f"Review exact arguments with `jarvis task status {task.task_id}`; "
                    f"approve with `jarvis task approve {task.task_id} --action <ID>`.",
                )
            )

    # -- one deterministic next action ------------------------------------
    if include_next_action:
        next_item = _next_action(view, moment)
        if next_item is not None:
            items.append(next_item)

    # Deduplicate by stable id, then stable order (priority desc, rule order,
    # id).  This is deterministic across runs and independent of record order.
    deduped: Dict[str, Recommendation] = {}
    for item in items:
        deduped.setdefault(item.id, item)
    ordered = sorted(
        deduped.values(),
        key=lambda item: (
            -item.priority,
            _RULE_ORDER.get(item.kind, 99),
            item.project,
            item.id,
        ),
    )
    return ordered


def _as_fact(record: ContextRecord) -> Any:
    """Minimal object shape expected by ``find_conflicts`` for a view record."""
    from openjarvis.memory.store import Fact

    return Fact(
        text=record.text,
        source=record.source,
        created_at=record.created_at,
        trust=record.trust,
        id=record.id,
        project=record.project,
        kind=record.kind,
        importance=record.importance,
        status=record.status,
        category=record.category,
        meta=dict(record.meta),
    )


def _next_action(view: ProjectView, moment: float) -> Optional[Recommendation]:
    project = view.slug

    def has_recommendation(kind: str) -> bool:
        return False  # ordering below is explicit; kept local for readability

    # 1. Approval waiting.
    for task in view.tasks:
        if task.state == "APPROVAL_REQUIRED" or task.awaiting_approval > 0:
            return _make(
                KIND_NEXT_ACTION,
                50,
                project,
                f"Next: review approval for task {task.task_id}",
                (
                    f"No action has executed for task {task.task_id}. Review its exact "
                    "arguments and approve or reject each pending action."
                ),
                "deterministic next-action rule: pending approval outranks other review items",
                [_task_evidence(task)],
                f"jarvis task status {task.task_id}",
            )
    # 2. Blockers or failed tasks.
    open_blockers = [record for record in view.blockers if not _is_resolved(record)]
    if open_blockers:
        record = open_blockers[0]
        return _make(
            KIND_NEXT_ACTION,
            45,
            project,
            f"Next: resolve blocker \"{_snip(record.text, 50)}\"",
            "An active blocker is recorded for this project; review it before planning further work.",
            "deterministic next-action rule: open blocker record",
            [_record_evidence(record)],
            "Review or update the blocker after confirming with the user.",
        )
    failed_task = next(
        (task for task in view.tasks if task.state in ("FAILED", "PARTIALLY_COMPLETED") or task.blocked_reasons),
        None,
    )
    if failed_task is not None:
        return _make(
            KIND_NEXT_ACTION,
            45,
            project,
            f"Next: inspect failed task {failed_task.task_id}",
            f"Task {failed_task.task_id} is {failed_task.state}; failed work is not progress.",
            "deterministic next-action rule: failed/blocked task present",
            [_task_evidence(failed_task)],
            f"jarvis task status {failed_task.task_id}",
        )
    # 3. Unfinished milestones.
    if view.incomplete_milestones:
        milestone = view.incomplete_milestones[0]
        return _make(
            KIND_NEXT_ACTION,
            42,
            project,
            f"Next: review milestone \"{_snip(milestone.text, 50)}\"",
            "A milestone record is explicitly open; confirm its status before planning the next step.",
            "deterministic next-action rule: explicit incomplete milestone",
            [_record_evidence(milestone)],
            "Ask the user whether the milestone is complete or still open.",
        )
    # 4. Approved/active task that has not finished.
    open_task = next(
        (
            task
            for task in sorted(view.tasks, key=lambda t: (-t.updated_at, t.task_id))
            if task.state not in ("COMPLETED", "CANCELLED")
        ),
        None,
    )
    if open_task is not None:
        if open_task.state == "APPROVED":
            detail = (
                f"Task {open_task.task_id} is APPROVED and has not been executed. "
                "Execution remains a separate explicit `jarvis task run` step."
            )
            review = f"jarvis task run {open_task.task_id} (only after operator confirmation)"
        else:
            detail = f"Task {open_task.task_id} is in state {open_task.state}."
            review = f"jarvis task status {open_task.task_id}"
        return _make(
            KIND_NEXT_ACTION,
            40,
            project,
            f"Next: review task {open_task.task_id}",
            detail,
            "deterministic next-action rule: unfinished non-terminal task",
            [_task_evidence(open_task)],
            review,
        )
    # 5. Stale context worth reviewing before acting.
    if view.stale_records:
        record = view.stale_records[0]
        return _make(
            KIND_NEXT_ACTION,
            30,
            project,
            f"Next: review possibly stale context",
            f"Record \"{_snip(record.text, 120)}\" may be stale ({record.stale_reason}). Confirm before relying on it.",
            "deterministic next-action rule: possibly stale current record",
            [_record_evidence(record)],
            "Confirm or correct the record with `jarvis context correct`.",
        )
    # 6. Verified progress but no open work recorded.
    has_open_task = any(
        task.state not in ("COMPLETED", "CANCELLED") for task in view.tasks
    )
    if view.verified_progress and not has_open_task:
        progress = view.verified_progress[-1]
        return _make(
            KIND_NEXT_ACTION,
            20,
            project,
            "No open work recorded",
            (
                f"Last verified progress: {progress.progress_statement} "
                "No open task, milestone or blocker is recorded; ask the user what to do next."
            ),
            "deterministic next-action rule: verified progress exists and no open work is recorded",
            [_task_evidence(progress)],
            "Ask the user to confirm the next goal or task; do not invent one.",
        )
    return None


def recommendations(
    views: Sequence[ProjectView],
    *,
    now: Optional[float] = None,
    max_items: int = 50,
    include_next_action: bool = True,
) -> List[Recommendation]:
    """Flatten per-project recommendations, dedupe and bound deterministically."""
    moment = time.time() if now is None else float(now)
    merged: Dict[str, Recommendation] = {}
    for view in views:
        for item in recommendations_for_project(
            view, now=moment, include_next_action=include_next_action
        ):
            merged.setdefault(item.id, item)
    ordered = sorted(
        merged.values(),
        key=lambda item: (
            -item.priority,
            _RULE_ORDER.get(item.kind, 99),
            item.project,
            item.id,
        ),
    )
    return ordered[: max(0, int(max_items))]


__all__ = [
    "KIND_BLOCKER",
    "KIND_CONFLICTING_DECISION",
    "KIND_MISSING_INFORMATION",
    "KIND_MISSING_MILESTONE_COMPLETION",
    "KIND_NEXT_ACTION",
    "KIND_OVERDUE_TASK",
    "KIND_PENDING_APPROVAL",
    "KIND_TASK_DEPENDENCY",
    "Recommendation",
    "recommendations",
    "recommendations_for_project",
]
