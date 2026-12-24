"""Read-only Mission 13 project monitoring and blocker detection.

Everything in this module is deterministic and evidence-based.  It consumes
Mission 12 project views (which in turn read the context/fact store and the
Mission 11 task store) and never calls a language model, never writes state,
and never invents deadlines, dependencies or progress.

Blocker findings are split into three explicit classes:

* ``confirmed_blocker`` -- a persisted fact blocks or has failed work:
  active blocker record, failed/blocked task, unresolved dependency, explicit
  overdue work, unresolved conflict or an action awaiting explicit approval.
* ``possible_risk`` -- a factual warning that may need attention: stale task
  or project update, stale context record or missing information explicitly
  flagged by the user.
* ``info_warning`` -- informational notes (withheld records, incomplete
  milestones, declared dependencies not yet satisfied).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

from openjarvis.context.projects import ProjectView, TaskIdentity
from openjarvis.context.recommendations import (
    KIND_CONFLICTING_DECISION,
    KIND_MISSING_INFORMATION,
    KIND_MISSING_MILESTONE_COMPLETION,
    due_timestamp,
    recommendations_for_project,
)

CONFIRMED_BLOCKER = "confirmed_blocker"
POSSIBLE_RISK = "possible_risk"
INFO_WARNING = "info_warning"

STATUS_HEALTHY = "Healthy"
STATUS_NEEDS_ATTENTION = "Needs attention"
STATUS_BLOCKED = "Blocked"
STATUS_STALE = "Stale"
STATUS_UNKNOWN = "Unknown"

_STATUS_KEYS = {
    STATUS_HEALTHY: "healthy",
    STATUS_NEEDS_ATTENTION: "needs_attention",
    STATUS_BLOCKED: "blocked",
    STATUS_STALE: "stale",
    STATUS_UNKNOWN: "unknown",
}

DEFAULT_STALE_TASK_SECONDS = 7 * 24 * 60 * 60
DEFAULT_STALE_PROJECT_SECONDS = 30 * 24 * 60 * 60

_FAILED_ACTION_STATES = frozenset(
    {"FAILED", "VERIFICATION_FAILED", "BLOCKED"}
)
_BAD_DEPENDENCY_STATES = frozenset(
    {"FAILED", "VERIFICATION_FAILED", "BLOCKED", "REJECTED", "CANCELLED", "MISSING"}
)
_TERMINAL_TASK_STATES = frozenset(
    {"COMPLETED", "PARTIALLY_COMPLETED", "FAILED", "CANCELLED"}
)
_RESOLVED_RECORD_STATES = frozenset(
    {"resolved", "completed", "done", "cancelled", "closed"}
)

_SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def iso_utc(timestamp: Any) -> str:
    """Render an epoch timestamp as an ISO-8601 UTC string (empty if unknown)."""
    try:
        value = float(timestamp)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    from datetime import datetime, timezone

    return datetime.fromtimestamp(value, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def stable_finding_id(classification: str, kind: str, *parts: Any) -> str:
    raw = ":".join(
        str(item) for item in (classification, kind, *parts) if str(item)
    )
    return "blk_" + raw.replace(" ", "_")[:180]


def _record_ts(record: Any) -> float:
    values = []
    for attr in ("updated_at", "created_at", "timestamp"):
        try:
            values.append(float(getattr(record, attr, 0) or 0))
        except (TypeError, ValueError):
            values.append(0.0)
    return max(values) if values else 0.0


def _record_resolved(record: Any) -> bool:
    meta = getattr(record, "meta", None) or {}
    if isinstance(meta, dict):
        if meta.get("resolved") is True:
            return True
        # Semantic lifecycle state in metadata takes precedence over the
        # store-level status (which stays "active" until Mission 16 expiry).
        meta_state = str(meta.get("status") or meta.get("state") or "").strip().lower()
        if meta_state in _RESOLVED_RECORD_STATES:
            return True
    status = str(getattr(record, "status", "") or "").strip().lower()
    return status in _RESOLVED_RECORD_STATES


def _record_text(record: Any, limit: int = 220) -> str:
    text = str(getattr(record, "text", "") or "").strip()
    if len(text) > limit:
        return text[: limit - 3].rstrip() + "..."
    return text


def _task_ts(task: TaskIdentity) -> float:
    return max(float(task.updated_at or 0.0), float(task.created_at or 0.0))


def _record_evidence(record: Any) -> Dict[str, Any]:
    return {
        "type": "context_record",
        "id": str(getattr(record, "id", "") or ""),
        "category": str(getattr(record, "category", "") or ""),
        "provenance": str(getattr(record, "provenance", "") or ""),
        "project": str(getattr(record, "project", "") or ""),
        "status": str(getattr(record, "status", "") or ""),
    }


def _task_evidence(task: TaskIdentity, *, action_id: str = "") -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "type": "task",
        "id": task.task_id,
        "state": task.state,
        "verification_status": task.verification_status,
        "failed_actions": int(task.failed or 0),
        "awaiting_approval": int(task.awaiting_approval or 0),
    }
    if action_id:
        data["action_id"] = action_id
        data["action_status"] = task.action_statuses.get(action_id, "")
    if task.verified_receipt_ids:
        data["receipt_ids"] = list(task.verified_receipt_ids)
    return data


@dataclass(slots=True)
class BlockerFinding:
    """One deterministic blocker, risk or warning with full evidence."""

    id: str
    classification: str
    kind: str
    project: str
    title: str
    reason: str
    evidence_source: str
    evidence_ref: str
    timestamp: float
    severity: str
    recommended_next_step: str
    task_id: str = ""
    action_id: str = ""
    detail: str = ""
    evidence: List[Dict[str, Any]] = field(default_factory=list)
    detected_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "classification": self.classification,
            "kind": self.kind,
            "project": self.project,
            "task_id": self.task_id,
            "action_id": self.action_id,
            "title": self.title,
            "reason": self.reason,
            "detail": self.detail,
            "evidence_source": self.evidence_source,
            "evidence_ref": self.evidence_ref,
            "evidence": [dict(item) for item in self.evidence],
            "timestamp": iso_utc(self.timestamp),
            "timestamp_epoch": round(float(self.timestamp), 3),
            "severity": self.severity,
            "recommended_next_step": self.recommended_next_step,
            "detected_at": iso_utc(self.detected_at),
        }


def _finding(
    *,
    classification: str,
    kind: str,
    project: str,
    title: str,
    reason: str,
    evidence_source: str,
    evidence_ref: str,
    timestamp: float,
    severity: str,
    recommended_next_step: str,
    now: float,
    task_id: str = "",
    action_id: str = "",
    detail: str = "",
    evidence: Sequence[Dict[str, Any]] = (),
    extra_id: Any = "",
) -> BlockerFinding:
    return BlockerFinding(
        id=stable_finding_id(
            classification, kind, project, task_id, action_id, evidence_ref, extra_id
        ),
        classification=classification,
        kind=kind,
        project=project,
        title=title,
        reason=reason,
        detail=detail,
        evidence_source=evidence_source,
        evidence_ref=str(evidence_ref or ""),
        evidence=[dict(item) for item in evidence],
        timestamp=float(timestamp or 0.0),
        severity=severity,
        recommended_next_step=recommended_next_step,
        task_id=str(task_id or ""),
        action_id=str(action_id or ""),
        detected_at=float(now),
    )


def detect_project_blockers(
    view: ProjectView,
    *,
    now: Optional[float] = None,
    stale_task_seconds: float = DEFAULT_STALE_TASK_SECONDS,
    stale_project_seconds: float = DEFAULT_STALE_PROJECT_SECONDS,
    recommendations: Optional[Sequence[Any]] = None,
) -> List[BlockerFinding]:
    """Return every deterministic finding for one project view."""
    moment = time.time() if now is None else float(now)
    project = view.slug
    findings: List[BlockerFinding] = []
    seen_ids: set[str] = set()

    def add(item: BlockerFinding) -> None:
        if item.id in seen_ids:
            return
        seen_ids.add(item.id)
        findings.append(item)

    # -- 1. Active blocker records ----------------------------------------
    for record in view.blockers:
        if _record_resolved(record):
            continue
        add(
            _finding(
                classification=CONFIRMED_BLOCKER,
                kind="blocker_record",
                project=project,
                title=f"Blocker: {_record_text(record, 70)}",
                reason=(
                    "Active blocker record with no resolved/completed state in "
                    "its metadata."
                ),
                detail=f"Recorded blocker: {_record_text(record)}",
                evidence_source=f"context_record:{record.provenance or record.source or 'store'}",
                evidence_ref=record.id,
                timestamp=_record_ts(record),
                severity="high",
                recommended_next_step=(
                    "Review the blocker record and resolve or update it only after "
                    "confirming with the user."
                ),
                now=moment,
                evidence=[_record_evidence(record)],
            )
        )

    # -- 2. Failed / blocked tasks and actions ----------------------------
    for task in view.tasks:
        failed_statuses = {
            action_id: status
            for action_id, status in (task.action_statuses or {}).items()
            if status in _FAILED_ACTION_STATES
        }
        has_failed_state = task.state in ("FAILED", "PARTIALLY_COMPLETED")
        has_failed_action = bool(failed_statuses)
        if not (has_failed_state or has_failed_action or task.blocked_reasons):
            continue
        is_partial = task.state == "PARTIALLY_COMPLETED"
        is_blocked_only = (
            not has_failed_state and not has_failed_action and bool(task.blocked_reasons)
        )
        kind = "blocked_task" if is_blocked_only else "failed_task"
        severity = "medium" if (is_partial or is_blocked_only) else "high"
        reasons = list(task.blocked_reasons or []) + list(task.failed_reasons or [])
        reason_bits = [f"Task {task.task_id} is {task.state}."]
        if task.failed:
            reason_bits.append(f"{task.failed} failed/blocked action(s).")
        if reasons:
            reason_bits.append("; ".join(str(r) for r in reasons[:2]))
        detail = (
            f"Recorded reasons: {'; '.join(str(r) for r in reasons[:4])}"
            if reasons
            else ""
        )
        evidence = [_task_evidence(task)]
        for action_id, status in list(failed_statuses.items())[:5]:
            evidence.append(
                {
                    "type": "action_failure",
                    "task_id": task.task_id,
                    "action_id": action_id,
                    "status": status,
                }
            )
        add(
            _finding(
                classification=CONFIRMED_BLOCKER,
                kind=kind,
                project=project,
                task_id=task.task_id,
                title=f"{'Task blocked' if is_blocked_only else 'Task failed'}: {task.goal[:70]}",
                reason=" ".join(reason_bits),
                detail=detail,
                evidence_source="task_store:tasks.db",
                evidence_ref=task.task_id,
                timestamp=_task_ts(task),
                severity=severity,
                recommended_next_step=(
                    f"Inspect with `jarvis task status {task.task_id}`; address the "
                    "failure or prepare a new draft. Nothing is retried automatically."
                ),
                now=moment,
                evidence=evidence,
            )
        )

    # -- 3. Pending approvals ---------------------------------------------
    for task in view.tasks:
        awaiting = int(task.awaiting_approval or 0)
        if task.state != "APPROVAL_REQUIRED" and awaiting <= 0:
            continue
        count = awaiting or 1
        pending_ids = [
            action_id
            for action_id, status in (task.action_statuses or {}).items()
            if status == "AWAITING_APPROVAL"
        ]
        add(
            _finding(
                classification=CONFIRMED_BLOCKER,
                kind="pending_approval",
                project=project,
                task_id=task.task_id,
                title=f"Approval pending: {task.goal[:70]}",
                reason=(
                    f"Task {task.task_id} has {count} action(s) awaiting explicit "
                    "approval; no action has run."
                ),
                detail=(
                    "Pending action id(s): " + ", ".join(pending_ids[:8])
                    if pending_ids
                    else ""
                ),
                evidence_source="task_store:tasks.db",
                evidence_ref=task.task_id,
                timestamp=_task_ts(task),
                severity="medium",
                recommended_next_step=(
                    f"Review exact arguments with `jarvis task status {task.task_id}` "
                    "or `jarvis ops approvals`; approve or reject explicitly. "
                    "Nothing runs automatically."
                ),
                now=moment,
                evidence=[_task_evidence(task)],
            )
        )

    # -- 4. Declared dependencies -----------------------------------------
    task_by_id = {task.task_id: task for task in view.tasks}
    for task in view.tasks:
        statuses = dict(task.action_statuses or {})
        for dependency in task.dependencies:
            try:
                action_id, depends_on = dependency[0], dependency[1]
            except (TypeError, IndexError):
                continue
            dep_status = str(statuses.get(depends_on, "MISSING"))
            if task.state in _TERMINAL_TASK_STATES and task.state not in (
                "FAILED",
                "PARTIALLY_COMPLETED",
            ):
                continue
            if dep_status in _BAD_DEPENDENCY_STATES:
                add(
                    _finding(
                        classification=CONFIRMED_BLOCKER,
                        kind="unresolved_dependency",
                        project=project,
                        task_id=task.task_id,
                        action_id=str(action_id),
                        title=(
                            f"Unresolved dependency: {task.task_id} "
                            f"{action_id} -> {depends_on}"
                        ),
                        reason=(
                            f"Declared action dependency {action_id} depends on "
                            f"{depends_on}, whose recorded state is {dep_status}."
                        ),
                        detail=(
                            f"Task {task.task_id} is {task.state}; no dependency "
                            "was inferred or invented."
                        ),
                        evidence_source="task_store:tasks.db",
                        evidence_ref=task.task_id,
                        timestamp=_task_ts(task),
                        severity="high" if dep_status in ("FAILED", "MISSING") else "medium",
                        recommended_next_step=(
                            f"Inspect with `jarvis task status {task.task_id}` and "
                            "resolve or re-plan the dependency explicitly."
                        ),
                        now=moment,
                        evidence=[
                            _task_evidence(task, action_id=str(action_id)),
                            {
                                "type": "declared_dependency",
                                "task_id": task.task_id,
                                "action_id": str(action_id),
                                "depends_on": str(depends_on),
                                "dependency_status": dep_status,
                            },
                        ],
                    )
                )
            elif dep_status != "SUCCEEDED":
                add(
                    _finding(
                        classification=INFO_WARNING,
                        kind="dependency_pending",
                        project=project,
                        task_id=task.task_id,
                        action_id=str(action_id),
                        title=(
                            f"Dependency pending: {task.task_id} "
                            f"{action_id} -> {depends_on}"
                        ),
                        reason=(
                            f"Declared action dependency {action_id} depends on "
                            f"{depends_on}, whose recorded state is {dep_status}."
                        ),
                        detail="The task has not failed; the dependency has simply not succeeded yet.",
                        evidence_source="task_store:tasks.db",
                        evidence_ref=task.task_id,
                        timestamp=_task_ts(task),
                        severity="low",
                        recommended_next_step=(
                            f"No action required unless the task is expected to run; "
                            f"track with `jarvis task status {task.task_id}`."
                        ),
                        now=moment,
                        evidence=[
                            _task_evidence(task, action_id=str(action_id)),
                            {
                                "type": "declared_dependency",
                                "task_id": task.task_id,
                                "action_id": str(action_id),
                                "depends_on": str(depends_on),
                                "dependency_status": dep_status,
                            },
                        ],
                    )
                )

    # Cross-record declared dependencies that point at tasks.
    for dependency in view.dependencies or []:
        if dependency.get("source") == "task_action":
            continue
        target = str(dependency.get("depends_on") or "")
        target_task = task_by_id.get(target)
        if target_task is None or target_task.state not in ("FAILED", "CANCELLED"):
            continue
        add(
            _finding(
                classification=CONFIRMED_BLOCKER,
                kind="unresolved_dependency",
                project=project,
                task_id=target_task.task_id,
                title=f"Unresolved dependency: {dependency.get('from') or dependency.get('from_record_id')} -> {target}",
                reason=(
                    f"Declared dependency target task {target} is {target_task.state}."
                ),
                detail=str(dependency.get("from") or ""),
                evidence_source="context_project_view:declared_dependency",
                evidence_ref=str(
                    dependency.get("from_record_id") or dependency.get("from") or target
                ),
                timestamp=_task_ts(target_task),
                severity="medium",
                recommended_next_step=(
                    f"Inspect `jarvis task status {target}` and the dependent item; "
                    "update the declared dependency explicitly."
                ),
                now=moment,
                evidence=[
                    {
                        "type": "declared_dependency",
                        "from_record_id": dependency.get("from_record_id"),
                        "from": dependency.get("from"),
                        "depends_on": target,
                    },
                    _task_evidence(target_task),
                ],
            )
        )

    # -- 5. Explicit overdue work (never infer deadlines) -----------------
    for task in view.tasks:
        if task.state in ("COMPLETED", "CANCELLED"):
            continue
        due = float(task.due_at or 0.0)
        if due <= 0 or due >= moment:
            continue
        add(
            _finding(
                classification=CONFIRMED_BLOCKER,
                kind="overdue_task",
                project=project,
                task_id=task.task_id,
                title=f"Overdue task: {task.goal[:70]}",
                reason=(
                    f"Task {task.task_id} is {task.state} and its explicit deadline "
                    f"({iso_utc(due)}) has passed."
                ),
                detail="Only the user-provided due_at/deadline_at timestamp is used.",
                evidence_source="task_store:tasks.db",
                evidence_ref=task.task_id,
                timestamp=_task_ts(task),
                severity="high",
                recommended_next_step=(
                    f"Inspect with `jarvis task status {task.task_id}`; confirm "
                    "whether to continue or cancel. No deadline was inferred."
                ),
                now=moment,
                evidence=[
                    {
                        **_task_evidence(task),
                        "explicit_due_at": iso_utc(due),
                    }
                ],
            )
        )
    for record in [*view.ongoing_work, *view.milestones]:
        if _record_resolved(record):
            continue
        due = float(due_timestamp(record) or 0.0)
        if due <= 0 or due >= moment:
            continue
        add(
            _finding(
                classification=CONFIRMED_BLOCKER,
                kind="overdue_work",
                project=project,
                title=f"Overdue item: {_record_text(record, 70)}",
                reason=(
                    f"Record has an explicit deadline ({iso_utc(due)}) that has "
                    "passed and is not resolved."
                ),
                detail=_record_text(record),
                evidence_source=f"context_record:{record.provenance or record.source or 'store'}",
                evidence_ref=record.id,
                timestamp=_record_ts(record),
                severity="medium",
                recommended_next_step=(
                    "Ask the user whether this item is still open; no deadline was inferred."
                ),
                now=moment,
                evidence=[_record_evidence(record)],
            )
        )

    # -- 6. Unresolved conflicts ------------------------------------------
    conflict_record_ids: set[str] = set()
    for record in view.conflicts:
        if _record_resolved(record):
            continue
        conflict_record_ids.add(record.id)
        add(
            _finding(
                classification=CONFIRMED_BLOCKER,
                kind="unresolved_conflict",
                project=project,
                title=f"Unresolved conflict: {_record_text(record, 70)}",
                reason=(
                    "Stored context record conflicts with existing evidence and is "
                    "not resolved; neither value is treated as authoritative."
                ),
                detail=_record_text(record),
                evidence_source=f"context_record:{record.provenance or record.source or 'store'}",
                evidence_ref=record.id,
                timestamp=_record_ts(record),
                severity="high",
                recommended_next_step=(
                    "Inspect with `jarvis context conflicts` and resolve explicitly "
                    "with `jarvis memory resolve <record-id> --keep <id>` or `--discard`."
                ),
                now=moment,
                evidence=[_record_evidence(record)],
            )
        )

    # Mission 12 deterministic recommendations add pairwise conflicts and
    # explicit missing-information / incomplete-milestone signals.
    recs = (
        list(recommendations)
        if recommendations is not None
        else recommendations_for_project(view, now=moment, include_next_action=False)
    )
    for rec in recs:
        kind = str(getattr(rec, "kind", "") or "")
        evidence = [dict(item) for item in (getattr(rec, "evidence", None) or [])]
        rec_id = str(getattr(rec, "id", "") or "")
        if kind == KIND_CONFLICTING_DECISION:
            ids = [str(item.get("id", "")) for item in evidence if item.get("id")]
            if any(item in conflict_record_ids for item in ids):
                continue
            ref = ids[0] if ids else rec_id
            add(
                _finding(
                    classification=CONFIRMED_BLOCKER,
                    kind="unresolved_conflict",
                    project=project,
                    title=str(getattr(rec, "title", "") or "Unresolved conflict"),
                    reason=str(getattr(rec, "reason", "") or "Records disagree."),
                    detail=str(getattr(rec, "detail", "") or ""),
                    evidence_source="context_intelligence:pairwise_conflict",
                    evidence_ref=ref,
                    timestamp=float(moment),
                    severity="high",
                    recommended_next_step=str(
                        getattr(rec, "suggested_review", "")
                        or "Ask the user which value is current; do not pick one automatically."
                    ),
                    now=moment,
                    evidence=evidence,
                    extra_id=rec_id,
                )
            )
        elif kind == KIND_MISSING_INFORMATION:
            ref = str(evidence[0].get("id", "")) if evidence else rec_id
            add(
                _finding(
                    classification=POSSIBLE_RISK,
                    kind="missing_information",
                    project=project,
                    title=str(getattr(rec, "title", "") or "Missing information"),
                    reason=str(
                        getattr(rec, "reason", "")
                        or "Explicitly recorded metadata is missing information."
                    ),
                    detail=str(getattr(rec, "detail", "") or ""),
                    evidence_source="context_record:missing_information",
                    evidence_ref=ref,
                    timestamp=float(moment),
                    severity="low",
                    recommended_next_step=str(
                        getattr(rec, "suggested_review", "")
                        or "Ask the user for the missing details; do not guess."
                    ),
                    now=moment,
                    evidence=evidence,
                    extra_id=rec_id,
                )
            )
        elif kind == KIND_MISSING_MILESTONE_COMPLETION:
            ref = str(evidence[0].get("id", "")) if evidence else rec_id
            add(
                _finding(
                    classification=INFO_WARNING,
                    kind="incomplete_milestone",
                    project=project,
                    title=str(getattr(rec, "title", "") or "Milestone not complete"),
                    reason=str(
                        getattr(rec, "reason", "")
                        or "Milestone has explicit incomplete state."
                    ),
                    detail=str(getattr(rec, "detail", "") or ""),
                    evidence_source="context_record:milestone",
                    evidence_ref=ref,
                    timestamp=float(moment),
                    severity="low",
                    recommended_next_step=str(
                        getattr(rec, "suggested_review", "")
                        or "Confirm with the user whether the milestone is complete."
                    ),
                    now=moment,
                    evidence=evidence,
                    extra_id=rec_id,
                )
            )

    # -- 7. Staleness (possible risks, never confirmed failures) ----------
    for task in view.tasks:
        if task.state in _TERMINAL_TASK_STATES:
            continue
        if task.state == "APPROVAL_REQUIRED" or int(task.awaiting_approval or 0) > 0:
            continue
        ts = _task_ts(task)
        if ts <= 0:
            continue
        age = max(0.0, moment - ts)
        if age <= stale_task_seconds:
            continue
        add(
            _finding(
                classification=POSSIBLE_RISK,
                kind="stale_task",
                project=project,
                task_id=task.task_id,
                title=f"Stale task update: {task.goal[:70]}",
                reason=(
                    f"Task {task.task_id} is {task.state} and its last recorded update "
                    f"was {int(age // 3600)} hour(s) ago (threshold "
                    f"{int(stale_task_seconds // 3600)} hour(s))."
                ),
                detail="Staleness is a monitoring threshold, not a user deadline or confirmed failure.",
                evidence_source="task_store:tasks.db",
                evidence_ref=task.task_id,
                timestamp=ts,
                severity="low",
                recommended_next_step=(
                    f"Inspect `jarvis task status {task.task_id}` and confirm with the "
                    "user whether it is still active; nothing was cancelled or resumed."
                ),
                now=moment,
                evidence=[_task_evidence(task)],
            )
        )

    if view.active and view.last_activity_at > 0:
        age = max(0.0, moment - float(view.last_activity_at))
        if age > stale_project_seconds:
            add(
                _finding(
                    classification=POSSIBLE_RISK,
                    kind="stale_project_update",
                    project=project,
                    title=f"Stale project update: {view.name or project}",
                    reason=(
                        f"No recorded project activity since "
                        f"{iso_utc(view.last_activity_at)} ({int(age // 86400)} day(s) "
                        f"ago; threshold {int(stale_project_seconds // 86400)} day(s))."
                    ),
                    detail="The project may simply be dormant; this is not a confirmed failure.",
                    evidence_source="context_project_view:last_activity_at",
                    evidence_ref=project,
                    timestamp=float(view.last_activity_at),
                    severity="low",
                    recommended_next_step=(
                        "Confirm with the user whether the project is still active; "
                        "do not mark records stale automatically."
                    ),
                    now=moment,
                    evidence=[
                        {
                            "type": "project_activity",
                            "project": project,
                            "last_activity_at": round(float(view.last_activity_at), 3),
                        }
                    ],
                )
            )
    elif view.active and view.last_activity_at <= 0:
        add(
            _finding(
                classification=INFO_WARNING,
                kind="unknown_activity_timestamp",
                project=project,
                title=f"Unknown last activity: {view.name or project}",
                reason="Project has data but no recorded last-activity timestamp.",
                detail="Freshness is unknown; it is not treated as stale or failed.",
                evidence_source="context_project_view:last_activity_at",
                evidence_ref=project,
                timestamp=float(moment),
                severity="info",
                recommended_next_step="Treat freshness as unknown until the user or a record provides a timestamp.",
                now=moment,
                evidence=[],
            )
        )

    for record in view.stale_records:
        if _record_resolved(record):
            continue
        add(
            _finding(
                classification=POSSIBLE_RISK,
                kind="stale_context_record",
                project=project,
                title=f"Stale context record: {_record_text(record, 70)}",
                reason=(
                    "Mission 12 context marked this record stale"
                    + (f": {getattr(record, 'stale_reason', '')}" if getattr(record, "stale_reason", "") else ".")
                ),
                detail=_record_text(record),
                evidence_source=f"context_record:{record.provenance or record.source or 'store'}",
                evidence_ref=record.id,
                timestamp=_record_ts(record),
                severity="low",
                recommended_next_step=(
                    "Verify the record is still current with the user before relying on it."
                ),
                now=moment,
                evidence=[_record_evidence(record)],
            )
        )

    # -- 8. Informational context trust warning ---------------------------
    if int(view.withheld or 0) > 0:
        add(
            _finding(
                classification=INFO_WARNING,
                kind="withheld_records",
                project=project,
                title=f"{int(view.withheld)} withheld record(s)",
                reason=(
                    f"{int(view.withheld)} record(s) were withheld by Mission 16 "
                    "provenance/trust rules and were not used as project facts."
                ),
                detail="Withheld records are excluded from monitoring and planning.",
                evidence_source="mission16:trust_filter",
                evidence_ref=project,
                timestamp=float(moment),
                severity="info",
                recommended_next_step=(
                    "Review provenance/trust in Mission 16 memory tools; withheld "
                    "records are never auto-promoted."
                ),
                now=moment,
                evidence=[
                    {"type": "trust_summary", "project": project, "withheld": int(view.withheld)}
                ],
            )
        )

    findings.sort(
        key=lambda item: (
            _SEVERITY_ORDER.get(item.severity, 99),
            item.classification,
            item.kind,
            item.project,
            item.task_id,
            item.id,
        )
    )
    return findings


def classify_project_status(
    view: ProjectView,
    findings: Sequence[BlockerFinding],
) -> tuple[str, str, List[Dict[str, Any]]]:
    """Derive the truthful project state from recorded data and findings."""
    has_records = bool(view.all_records)
    has_tasks = bool(view.tasks)
    if not has_records and not has_tasks:
        return (
            STATUS_UNKNOWN,
            "No project records or tasks are available, so project health is unknown.",
            [],
        )

    confirmed = [f for f in findings if f.classification == CONFIRMED_BLOCKER]
    core_blockers = [f for f in confirmed if f.kind != "pending_approval"]
    pending = [f for f in confirmed if f.kind == "pending_approval"]
    possible = [f for f in findings if f.classification == POSSIBLE_RISK]
    stale_kinds = {"stale_task", "stale_project_update", "stale_context_record"}
    stale = [f for f in possible if f.kind in stale_kinds]
    non_stale_possible = [f for f in possible if f.kind not in stale_kinds]
    warnings = [f for f in findings if f.classification == INFO_WARNING]

    def evidence_for(items: Sequence[BlockerFinding]) -> List[Dict[str, Any]]:
        return [
            {
                "id": item.id,
                "kind": item.kind,
                "classification": item.classification,
                "reason": item.reason,
                "evidence_source": item.evidence_source,
                "evidence_ref": item.evidence_ref,
                "timestamp": iso_utc(item.timestamp),
                "severity": item.severity,
            }
            for item in items[:12]
        ]

    if core_blockers:
        kinds = sorted({item.kind for item in core_blockers})
        return (
            STATUS_BLOCKED,
            f"Confirmed blocker(s) recorded: {', '.join(kinds)}.",
            evidence_for(core_blockers),
        )
    if pending or non_stale_possible:
        parts = []
        if pending:
            parts.append(f"{len(pending)} task(s) awaiting approval")
        if non_stale_possible:
            parts.append(
                "possible risk(s): "
                + ", ".join(sorted({item.kind for item in non_stale_possible}))
            )
        return (
            STATUS_NEEDS_ATTENTION,
            "Needs attention: " + "; ".join(parts) + ".",
            evidence_for([*pending, *non_stale_possible]),
        )
    if stale:
        return (
            STATUS_STALE,
            "No confirmed blocker, but recorded updates are stale: "
            + ", ".join(sorted({item.kind for item in stale }))
            + ".",
            evidence_for(stale),
        )
    if warnings:
        return (
            STATUS_NEEDS_ATTENTION,
            "Informational warning(s) recorded: "
            + ", ".join(sorted({item.kind for item in warnings}))
            + ".",
            evidence_for(warnings),
        )
    return (
        STATUS_HEALTHY,
        "Recorded data/tasks are present and no blockers, risks, staleness or warnings were detected.",
        [
            {
                "type": "project_view",
                "project": view.slug,
                "records": len(view.all_records),
                "tasks": len(view.tasks),
                "last_activity_at": round(float(view.last_activity_at or 0.0), 3),
            }
        ],
    )


def summarize_task(task: TaskIdentity) -> Dict[str, Any]:
    """Compact, evidence-preserving task summary used by the Operations Center."""
    return {
        "task_id": task.task_id,
        "goal": task.goal,
        "project": task.project,
        "state": task.state,
        "created_at": round(float(task.created_at or 0.0), 3),
        "updated_at": round(float(task.updated_at or 0.0), 3),
        "updated_at_iso": iso_utc(task.updated_at),
        "actions_total": task.actions_total,
        "succeeded": task.succeeded,
        "failed": task.failed,
        "awaiting_approval": task.awaiting_approval,
        "verification_status": task.verification_status,
        "verified_progress": bool(task.verified_progress),
        "progress_statement": task.progress_statement,
        "due_at": round(float(task.due_at or 0.0), 3),
        "due_at_iso": iso_utc(task.due_at),
        "blocked_reasons": list(task.blocked_reasons),
        "failed_reasons": list(task.failed_reasons),
        "dependencies": [list(item) for item in task.dependencies],
        "context_ref_count": len(task.context_refs),
    }


def summarize_verified_progress(view: ProjectView) -> List[Dict[str, Any]]:
    """Only verified task completions count as progress; never estimate."""
    items: List[Dict[str, Any]] = []
    for task in view.verified_progress:
        items.append(
            {
                "classification": "verified_fact",
                "task_id": task.task_id,
                "goal": task.goal,
                "progress_statement": task.progress_statement,
                "state": task.state,
                "verification_status": task.verification_status,
                "verified_receipt_ids": list(task.verified_receipt_ids),
                "verified_actions": int(task.verified_actions or 0),
                "timestamp": iso_utc(task.updated_at),
                "source": f"task_store:tasks.db#task={task.task_id}",
            }
        )
    return items


def collect_deadlines(view: ProjectView, *, now: float) -> List[Dict[str, Any]]:
    """Explicit user-defined deadlines only (never inferred)."""
    items: List[Dict[str, Any]] = []
    for task in view.tasks:
        due = float(task.due_at or 0.0)
        if due <= 0:
            continue
        if task.state in ("COMPLETED", "CANCELLED"):
            continue
        items.append(
            {
                "classification": "verified_fact",
                "kind": "task_deadline",
                "project": view.slug,
                "task_id": task.task_id,
                "title": task.goal[:120],
                "due_at": iso_utc(due),
                "due_at_epoch": round(due, 3),
                "overdue": due < now,
                "state": task.state,
                "source": f"task_store:tasks.db#task={task.task_id}#due_at",
            }
        )
    for record in [*view.ongoing_work, *view.milestones, *view.goals]:
        if _record_resolved(record):
            continue
        due = float(due_timestamp(record) or 0.0)
        if due <= 0:
            continue
        items.append(
            {
                "classification": "verified_fact",
                "kind": "record_deadline",
                "project": view.slug,
                "record_id": record.id,
                "title": _record_text(record, 120),
                "due_at": iso_utc(due),
                "due_at_epoch": round(due, 3),
                "overdue": due < now,
                "source": f"context_record:{record.id}#due_at",
            }
        )
    items.sort(key=lambda item: (item["due_at_epoch"], item["project"], item.get("task_id") or item.get("record_id") or ""))
    return items


def collect_unknowns(view: ProjectView, findings: Sequence[BlockerFinding], *, now: float) -> List[Dict[str, Any]]:
    """Explicit unknown/insufficient-evidence notes, never presented as facts."""
    items: List[Dict[str, Any]] = []
    if not view.tasks and not view.all_records:
        items.append(
            {
                "classification": "unknown",
                "project": view.slug,
                "detail": "No project records or tasks are available.",
                "rationale": "Health cannot be verified without data.",
                "source": "context_project_view",
            }
        )
        return items
    if view.active and view.last_activity_at <= 0:
        items.append(
            {
                "classification": "unknown",
                "project": view.slug,
                "detail": "Last project activity timestamp is unavailable.",
                "rationale": "Freshness cannot be verified.",
                "source": "context_project_view:last_activity_at",
            }
        )
    if view.orphaned:
        items.append(
            {
                "classification": "unknown",
                "project": view.slug,
                "detail": "Project is not registered in the project registry; it was inferred from records/tasks.",
                "rationale": "Registration status is unverified.",
                "source": "context_project_view:orphaned",
            }
        )
    for finding in findings:
        if finding.kind == "unknown_activity_timestamp":
            continue
        if finding.kind == "missing_information":
            items.append(
                {
                    "classification": "unknown",
                    "project": view.slug,
                    "detail": finding.detail or finding.reason,
                    "rationale": "Explicitly flagged missing information; not filled in by inference.",
                    "source": finding.evidence_source,
                    "evidence_ref": finding.evidence_ref,
                }
            )
    return items


__all__ = [
    "BlockerFinding",
    "CONFIRMED_BLOCKER",
    "DEFAULT_STALE_PROJECT_SECONDS",
    "DEFAULT_STALE_TASK_SECONDS",
    "INFO_WARNING",
    "POSSIBLE_RISK",
    "STATUS_BLOCKED",
    "STATUS_HEALTHY",
    "STATUS_NEEDS_ATTENTION",
    "STATUS_STALE",
    "STATUS_UNKNOWN",
    "classify_project_status",
    "collect_deadlines",
    "collect_unknowns",
    "detect_project_blockers",
    "iso_utc",
    "stable_finding_id",
    "summarize_task",
    "summarize_verified_progress",
]
