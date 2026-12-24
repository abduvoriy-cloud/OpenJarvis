"""Structured, deterministic reviews (daily, weekly and per-goal).

Reviews report facts and constructive, actionable suggestions.  They never use
guilt-based language, never label missed work as personal failure, and never
silently rewrite a user-approved goal or plan.  Every recommendation carries a
rationale and supporting evidence and is explicitly flagged
``auto_executed: False``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from openjarvis.goals.models import (
    CLASSIFICATION_FACT,
    CLASSIFICATION_INFERENCE,
    CLASSIFICATION_RECOMMENDATION,
    CLASSIFICATION_UNKNOWN,
    CLASSIFICATION_USER_REPORTED,
    GOAL_STATUS_ACTIVE,
    GOAL_STATUS_COMPLETED,
    PROGRESS_VERIFIED,
    PROGRESS_USER_REPORTED,
    iso_utc,
    normalize_key,
)
from openjarvis.goals.progress import task_is_verified_complete, task_verified_summary


def _day_of(timestamp: Any) -> str:
    try:
        value = float(timestamp or 0.0)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d")


def _rec(
    *,
    kind: str,
    title: str,
    detail: str,
    rationale: str,
    evidence: Sequence[Mapping[str, Any]] = (),
    priority: int = 50,
) -> Dict[str, Any]:
    return {
        "classification": CLASSIFICATION_RECOMMENDATION,
        "kind": kind,
        "title": title,
        "detail": detail,
        "rationale": rationale,
        "evidence": [dict(item) for item in evidence],
        "priority": priority,
        "auto_executed": False,
    }


def _fact(
    *,
    kind: str,
    detail: str,
    rationale: str = "",
    evidence: Sequence[Mapping[str, Any]] = (),
    classification: str = CLASSIFICATION_FACT,
) -> Dict[str, Any]:
    return {
        "classification": classification,
        "kind": kind,
        "detail": detail,
        "rationale": rationale,
        "evidence": [dict(item) for item in evidence],
    }


def _deferred_items_for_goal(plans: Sequence[Mapping[str, Any]], goal_id: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for plan in plans:
        for item in plan.get("deferred") or []:
            if not isinstance(item, Mapping):
                continue
            item_goal = str(item.get("goal_id") or "")
            if goal_id and item_goal and item_goal != goal_id:
                continue
            key = normalize_key(item.get("title") or item.get("item_id") or "")
            if not key:
                continue
            counts[key] = counts.get(key, 0) + 1
    return counts


def build_goal_review(
    *,
    goal: Mapping[str, Any],
    progress: Mapping[str, Any],
    milestones: Sequence[Mapping[str, Any]],
    proposals: Sequence[Mapping[str, Any]],
    daily_plans: Sequence[Mapping[str, Any]],
    task_bundles: Mapping[str, Mapping[str, Any]],
    blockers: Sequence[Mapping[str, Any]],
    now: float,
    stale_goal_days: float = 14.0,
) -> Dict[str, Any]:
    """Answer whether the current strategy remains realistic and useful."""
    goal_id = str(goal.get("id") or "")
    title = str(goal.get("title") or "")
    status = str(goal.get("status") or "")
    findings: List[Dict[str, Any]] = []
    recommendations: List[Dict[str, Any]] = []
    missing_information: List[Dict[str, Any]] = []

    verified = list(progress.get("verified_accomplishments") or [])
    user_reported = list(progress.get("user_reported_progress") or [])
    estimated = list(progress.get("estimated_progress") or [])
    total_ms = int(progress.get("milestones_total") or 0)
    completed_ms = int(progress.get("milestones_completed") or 0)
    remaining_ms = int(progress.get("milestones_total") or 0) - completed_ms

    for item in verified:
        findings.append(
            _fact(
                kind="verified_accomplishment",
                detail=f"Verified: {item.get('progress_statement', '')}",
                rationale="Backed by Mission 11 verified receipts.",
                evidence=[
                    {
                        "type": "task_receipts",
                        "task_id": item.get("task_id", ""),
                        "receipt_ids": item.get("verified_receipt_ids") or [],
                        "source": item.get("source", ""),
                    }
                ],
            )
        )
    for item in user_reported:
        findings.append(
            _fact(
                kind="user_reported_progress",
                detail=str(item.get("progress_statement") or item.get("title") or ""),
                rationale="Explicitly reported by the user; not independently verified.",
                evidence=[{"type": "user_report", "source": item.get("source", "")}],
                classification=CLASSIFICATION_USER_REPORTED,
            )
        )

    if total_ms == 0:
        missing_information.append(
            {
                "classification": CLASSIFICATION_UNKNOWN,
                "kind": "no_measurable_milestones",
                "detail": "Goal has no milestones, so progress cannot be calculated reliably.",
                "rationale": "A goal without measurable milestones has no measurable execution path yet.",
                "evidence": [{"type": "goal", "goal_id": goal_id}],
            }
        )
        findings.append(
            _fact(
                kind="progress_unknown",
                detail="No milestones are recorded; progress is unknown rather than estimated.",
                classification=CLASSIFICATION_UNKNOWN,
            )
        )
        recommendations.append(
            _rec(
                kind="add_milestones",
                title=f"Propose milestones for: {title}",
                detail=(
                    "Run `jarvis goals plan "
                    f"{goal_id}` to create a decomposition proposal, then review "
                    "and accept it explicitly."
                ),
                rationale="Progress cannot be measured without verifiable milestones.",
                evidence=[{"type": "goal", "goal_id": goal_id}],
                priority=70,
            )
        )
    else:
        findings.append(
            _fact(
                kind="milestone_state",
                detail=(
                    f"{completed_ms} of {total_ms} milestone(s) completed with evidence; "
                    f"{remaining_ms} remaining."
                ),
                evidence=[
                    {
                        "type": "milestones",
                        "completed_ids": [
                            item.get("milestone_id") for item in progress.get("completed_milestones") or []
                        ],
                    }
                ],
            )
        )
    if not goal.get("target_date"):
        missing_information.append(
            {
                "classification": CLASSIFICATION_UNKNOWN,
                "kind": "no_target_date",
                "detail": "No explicit target date is recorded for this goal.",
                "rationale": "No deadline is inferred or fabricated.",
                "evidence": [{"type": "goal", "goal_id": goal_id}],
            }
        )
    if not str(goal.get("purpose") or "").strip():
        missing_information.append(
            {
                "classification": CLASSIFICATION_UNKNOWN,
                "kind": "no_purpose_recorded",
                "detail": "No purpose or motivation is recorded for this goal.",
                "rationale": "Motivation is never invented by the system.",
                "evidence": [{"type": "goal", "goal_id": goal_id}],
            }
        )

    if progress.get("stale"):
        findings.append(
            _fact(
                kind="stale_goal",
                detail=str(progress.get("stale_reason") or "No recent progress evidence."),
                rationale=(
                    "The recorded evidence is older than the review threshold; this "
                    "is a planning signal, not a judgment about effort."
                ),
                classification=CLASSIFICATION_INFERENCE,
            )
        )
        recommendations.append(
            _rec(
                kind="refresh_plan",
                title=f"Reassess the next step for: {title}",
                detail=(
                    "Consider a smaller concrete next milestone, or record an explicit "
                    "progress update if work has continued off-plan."
                ),
                rationale=str(progress.get("stale_reason") or "No recent progress evidence."),
                evidence=[{"type": "goal_progress", "goal_id": goal_id, "last_update": progress.get("last_progress_update_iso") or ""}],
                priority=60,
            )
        )

    deferred_counts = _deferred_items_for_goal(daily_plans, goal_id)
    repeated = {key: count for key, count in deferred_counts.items() if count >= 2}
    for key, count in sorted(repeated.items()):
        findings.append(
            _fact(
                kind="repeatedly_deferred",
                detail=f"Item '{key}' was deferred {count} times in recorded daily plans.",
                rationale="Repeated deferral often indicates the task is too large or the plan capacity is unrealistic.",
                classification=CLASSIFICATION_INFERENCE,
                evidence=[{"type": "daily_plans", "goal_id": goal_id, "deferral_count": count}],
            )
        )
        recommendations.append(
            _rec(
                kind="split_or_reschedule",
                title=f"Review deferred item: {key}",
                detail="Split it into a smaller step or explicitly drop it from the plan.",
                rationale=f"The item has been deferred {count} times.",
                evidence=[{"type": "daily_plans", "goal_id": goal_id, "deferral_count": count}],
                priority=55,
            )
        )

    for blocker in blockers:
        findings.append(
            {
                "classification": CLASSIFICATION_FACT
                if blocker.get("classification") == "confirmed_blocker"
                else CLASSIFICATION_INFERENCE,
                "kind": "blocker",
                "detail": (
                    f"[{blocker.get('kind')}] {blocker.get('title')}: "
                    f"{blocker.get('reason')}"
                ),
                "rationale": str(blocker.get("recommended_next_step") or ""),
                "evidence": list(blocker.get("evidence") or []),
                "source": str(blocker.get("evidence_source") or ""),
            }
        )
        recommendations.append(
            _rec(
                kind="review_blocker",
                title=f"Review blocker: {blocker.get('title', '')}",
                detail=str(
                    blocker.get("recommended_next_step")
                    or "Review the recorded blocker."
                ),
                rationale=str(
                    blocker.get("reason") or "Recorded blocker affects this goal."
                ),
                evidence=list(blocker.get("evidence") or []),
                priority=70,
            )
        )

    target_epoch = float(goal.get("target_date_epoch") or 0.0)
    target_passed = bool(
        target_epoch > 0
        and target_epoch < now
        and status in (GOAL_STATUS_ACTIVE, "paused")
        and not (total_ms > 0 and completed_ms == total_ms)
    )
    if target_passed:
        findings.append(
            _fact(
                kind="explicit_target_date_passed",
                detail=(
                    f"The explicit target date {iso_utc(target_epoch)} has passed "
                    f"while {remaining_ms} of {total_ms} milestone(s) remain."
                ),
                rationale="Explicit deadline passed; the plan may need re-scoping with the user.",
                classification=CLASSIFICATION_INFERENCE,
                evidence=[{"type": "goal_target_date", "goal_id": goal_id, "target_date": iso_utc(target_epoch)}],
            )
        )
        recommendations.append(
            _rec(
                kind="review_target_date",
                title=f"Review target date or scope for: {title}",
                detail="Either revise the explicit target date (a user edit) or reduce scope; nothing is changed automatically.",
                rationale="The explicit target date has passed and milestones remain incomplete.",
                evidence=[{"type": "goal_target_date", "goal_id": goal_id, "target_date": iso_utc(target_epoch)}],
                priority=65,
            )
        )

    invalid_proposals = [
        proposal
        for proposal in proposals
        if proposal.get("status") == "proposed"
        and not bool((proposal.get("validation") or {}).get("valid", True))
    ]
    if invalid_proposals:
        findings.append(
            _fact(
                kind="proposal_validation_issues",
                detail=f"{len(invalid_proposals)} proposed decomposition(s) still have validation errors.",
                rationale="Invalid proposals cannot be accepted until corrected or rejected.",
                classification=CLASSIFICATION_INFERENCE,
                evidence=[{"type": "proposals", "ids": [p.get("id") for p in invalid_proposals]}],
            )
        )

    if status == GOAL_STATUS_ACTIVE and total_ms > 0 and completed_ms == total_ms:
        recommendations.append(
            _rec(
                kind="consider_complete",
                title=f"Confirm completion for: {title}",
                detail=(
                    f"All {total_ms} milestone(s) are complete; run `jarvis goals complete "
                    f"{goal_id}` if the outcome satisfies the goal."
                ),
                rationale="Every recorded milestone is completed with evidence.",
                evidence=[{"type": "milestones", "completed": completed_ms, "total": total_ms}],
                priority=75,
            )
        )

    if status == GOAL_STATUS_COMPLETED:
        findings.append(
            _fact(
                kind="goal_completed",
                detail="Goal is marked completed by explicit user action.",
                evidence=[{"type": "goal", "goal_id": goal_id, "completed_at": iso_utc(goal.get("completed_at") or 0)}],
            )
        )
    if not verified and not user_reported and not estimated and status == GOAL_STATUS_ACTIVE:
        findings.append(
            _fact(
                kind="no_progress_evidence",
                detail="No progress evidence has been recorded yet.",
                rationale="Reported factually; no work is assumed and no failure is inferred.",
                classification=CLASSIFICATION_UNKNOWN,
            )
        )

    if target_passed:
        realistic: Optional[bool] = False
        realistic_basis = (
            "Explicit target date passed with incomplete milestones; the current "
            "strategy may need re-scoping."
        )
    elif total_ms == 0:
        realistic = None
        realistic_basis = "Cannot assess: goal has no measurable milestones yet."
    elif progress.get("stale") and completed_ms < total_ms:
        realistic = None
        realistic_basis = (
            "Cannot determine: no recent progress evidence; add evidence or review "
            "the plan."
        )
    elif completed_ms == total_ms:
        realistic = True
        realistic_basis = "All recorded milestones are completed with evidence."
    else:
        realistic = True
        realistic_basis = (
            "Milestones exist and at least one evidence signal is present or the plan "
            "is still current; no contradiction was detected."
        )

    return {
        "kind": "goal_review",
        "generated_at": iso_utc(now),
        "deterministic": True,
        "llm_used": False,
        "read_only": True,
        "goal_id": goal_id,
        "goal_title": title,
        "status": status,
        "progress": {
            "progress_status": progress.get("progress_status"),
            "reliable": progress.get("reliable"),
            "evidence_classification": progress.get("evidence_classification"),
            "milestones_completed": completed_ms,
            "milestones_total": total_ms,
            "verified_accomplishments": len(verified),
            "user_reported": len(user_reported),
            "estimated": len(estimated),
            "stale": bool(progress.get("stale")),
            "trend": dict(progress.get("trend") or {}),
        },
        "strategy_assessment": {
            "realistic": realistic,
            "basis": realistic_basis,
            "note": (
                "This is a deterministic planning assessment from recorded evidence; "
                "it does not modify the goal."
            ),
        },
        "findings": findings,
        "blockers": [dict(item) for item in blockers],
        "missing_information": missing_information,
        "recommendations": recommendations,
        "auto_modified": False,
        "auto_executed": False,
        "note": (
            "Recommendations are advisory; missed work is not treated as personal "
            "failure and no user-approved goal is rewritten automatically."
        ),
    }


def build_daily_review(
    *,
    day: str,
    plans: Sequence[Mapping[str, Any]],
    all_plans: Sequence[Mapping[str, Any]],
    focus_sessions: Sequence[Mapping[str, Any]],
    progress_events: Sequence[Mapping[str, Any]],
    task_bundles: Mapping[str, Mapping[str, Any]],
    blockers: Sequence[Mapping[str, Any]],
    now: float,
) -> Dict[str, Any]:
    """Summarise planned versus evidenced work for one calendar day (UTC)."""
    planned: List[Dict[str, Any]] = []
    deferred: List[Dict[str, Any]] = []
    for plan in plans:
        for item in plan.get("items") or []:
            if isinstance(item, Mapping):
                planned.append(dict(item))
        for item in plan.get("deferred") or []:
            if isinstance(item, Mapping):
                deferred.append(
                    {
                        "title": item.get("title", ""),
                        "item_id": item.get("item_id", ""),
                        "goal_id": item.get("goal_id", ""),
                        "reason": item.get("reason", ""),
                    }
                )

    # Verified completed tasks on this day.
    verified_completed: List[Dict[str, Any]] = []
    verified_task_ids: set[str] = set()
    for task_id, bundle in task_bundles.items():
        if not task_is_verified_complete(bundle):
            continue
        if _day_of(bundle.get("updated_at")) != day:
            continue
        info = task_verified_summary(bundle)
        verified_task_ids.add(task_id)
        verified_completed.append(
            {
                "classification": CLASSIFICATION_FACT,
                "source": "task_store:tasks.db",
                "task_id": task_id,
                "title": info["goal"],
                "state": info["state"],
                "verification_status": info["verification_status"],
                "verified_receipt_ids": info["verified_receipt_ids"],
                "timestamp": info["timestamp"],
                "timestamp_iso": info["timestamp_iso"],
            }
        )
    verified_completed.sort(key=lambda item: (str(item["timestamp_iso"]), item["task_id"]))

    # Progress events recorded on this day.
    day_events: List[Dict[str, Any]] = []
    completed_milestone_ids: set[str] = set()
    for event in progress_events:
        ts = float(event.get("timestamp") or 0.0)
        if _day_of(ts) != day:
            continue
        entry = {
            "classification": (
                CLASSIFICATION_FACT
                if event.get("classification") == PROGRESS_VERIFIED
                else CLASSIFICATION_USER_REPORTED
            ),
            "event_id": event.get("id", ""),
            "goal_id": event.get("goal_id", ""),
            "milestone_id": event.get("milestone_id", ""),
            "task_id": event.get("task_id", ""),
            "kind": event.get("kind", "progress_update"),
            "title": event.get("title") or event.get("note") or "",
            "note": event.get("note", ""),
            "evidence_classification": event.get("classification", ""),
            "timestamp": ts,
            "timestamp_iso": iso_utc(ts),
            "source": f"goals_store:progress_event={event.get('id')}",
        }
        day_events.append(entry)
        if event.get("kind") == "milestone_completed" and event.get("milestone_id"):
            completed_milestone_ids.add(str(event.get("milestone_id")))

    # Daily plans are proposals; completion requires independent evidence.
    not_completed: List[Dict[str, Any]] = []
    verified_planned_ids: set[str] = set()
    for item in planned:
        if item.get("deferred"):
            continue
        task_id = str(item.get("task_id") or "")
        milestone_id = str(item.get("milestone_id") or "")
        done = bool(
            (task_id and task_id in verified_task_ids)
            or (milestone_id and milestone_id in completed_milestone_ids)
        )
        if done:
            verified_planned_ids.add(str(item.get("item_id") or ""))
            continue
        not_completed.append(
            {
                "item_id": item.get("item_id", ""),
                "title": item.get("title", ""),
                "kind": item.get("kind", ""),
                "goal_id": item.get("goal_id", ""),
                "milestone_id": milestone_id,
                "task_id": task_id,
                "status": "no_completion_evidence",
                "note": (
                    "A proposed plan item is not proof of execution; no verified "
                    "completion evidence was found for today."
                ),
            }
        )

    # Repeatedly deferred across all recorded plans (not only today).
    deferral_counts: Dict[str, int] = {}
    for plan in all_plans:
        for item in plan.get("deferred") or []:
            if not isinstance(item, Mapping):
                continue
            key = normalize_key(item.get("title") or item.get("item_id") or "")
            if key:
                deferral_counts[key] = deferral_counts.get(key, 0) + 1
    repeatedly_deferred = [
        {"title": title, "deferral_count": count}
        for title, count in sorted(deferral_counts.items())
        if count >= 2
    ]

    sessions_today: List[Dict[str, Any]] = []
    for session in focus_sessions:
        if _day_of(session.get("start_time")) != day and _day_of(session.get("end_time")) != day:
            continue
        sessions_today.append(
            {
                "session_id": session.get("id", ""),
                "state": session.get("state", ""),
                "goal_id": session.get("goal_id", ""),
                "milestone_id": session.get("milestone_id", ""),
                "task_id": session.get("task_id", ""),
                "project": session.get("project", ""),
                "start_time": session.get("start_time_iso", ""),
                "end_time": session.get("end_time_iso", ""),
                "duration_seconds": session.get("duration_seconds"),
                "user_reported_outcome": session.get("user_reported_outcome", ""),
                "source": f"goals_store:focus_session={session.get('id')}",
            }
        )

    recommendations: List[Dict[str, Any]] = []
    missing_information: List[Dict[str, Any]] = []
    if not plans:
        missing_information.append(
            {
                "classification": CLASSIFICATION_UNKNOWN,
                "kind": "no_daily_plan",
                "detail": f"No daily plan is recorded for {day}.",
                "rationale": "Planned work cannot be reviewed without a recorded plan.",
                "evidence": [{"type": "daily_plans", "date": day}],
            }
        )
    for plan in plans:
        if not plan.get("availability_known", False):
            missing_information.append(
                {
                    "classification": CLASSIFICATION_UNKNOWN,
                    "kind": "availability_unknown",
                    "detail": (
                        f"Available time was not provided for plan {plan.get('id')}; "
                        "capacity fit is unverified."
                    ),
                    "rationale": "Available time is not invented.",
                    "evidence": [{"type": "daily_plan", "plan_id": plan.get("id")}],
                }
            )
    if not_completed and plans:
        recommendations.append(
            _rec(
                kind="reschedule_or_defer",
                title=f"Review {len(not_completed)} item(s) without completion evidence",
                detail=(
                    "Explicitly defer, reschedule, or split these items in the next "
                    "daily plan. No automatic rescheduling was performed."
                ),
                rationale=(
                    "These planned items have no verified completion evidence for "
                    f"{day}; a proposed plan is not proof of execution."
                ),
                evidence=[
                    {"type": "daily_plan_items", "item_ids": [item["item_id"] for item in not_completed]},
                ],
                priority=55,
            )
        )
    for item in repeatedly_deferred[:5]:
        recommendations.append(
            _rec(
                kind="split_deferred",
                title=f"Split or drop repeatedly deferred item: {item['title']}",
                detail="Consider a smaller next step or remove it from the plan.",
                rationale=f"Deferred {item['deferral_count']} times in recorded plans.",
                evidence=[{"type": "daily_plans", "title": item["title"], "deferral_count": item["deferral_count"]}],
                priority=50,
            )
        )
    for blocker in blockers:
        recommendations.append(
            _rec(
                kind="review_blocker",
                title=f"Review blocker: {blocker.get('title', '')}",
                detail=str(blocker.get("recommended_next_step") or "Review the recorded blocker."),
                rationale=str(blocker.get("reason") or "Recorded blocker affects planned work."),
                evidence=list(blocker.get("evidence") or []),
                priority=70,
            )
        )

    counts = {
        "planned_items": len(planned),
        "verified_completed": len(verified_completed),
        "user_reported_progress_events": sum(
            1 for item in day_events if item["classification"] == CLASSIFICATION_USER_REPORTED
        ),
        "planned_items_with_verified_completion": len(verified_planned_ids),
        "planned_items_without_evidence": len(not_completed),
        "deferred_items": len(deferred),
        "focus_sessions": len(sessions_today),
    }
    return {
        "kind": "daily_review",
        "date": day,
        "generated_at": iso_utc(now),
        "deterministic": True,
        "llm_used": False,
        "read_only": True,
        "planned": planned,
        "completed": verified_completed,
        "user_reported_progress": [
            item for item in day_events if item["classification"] == CLASSIFICATION_USER_REPORTED
        ],
        "progress_events": day_events,
        "planned_without_evidence": not_completed,
        "deferred": deferred,
        "repeatedly_deferred": repeatedly_deferred,
        "focus_sessions": sessions_today,
        "blockers": [dict(item) for item in blockers],
        "counts": counts,
        "missing_information": missing_information,
        "recommendations": recommendations,
        "auto_modified": False,
        "auto_executed": False,
        "note": (
            "Planned versus completed uses verified evidence only. Unfinished items "
            "are reported factually as planning information, not as personal failure."
        ),
    }


def build_weekly_review(
    *,
    start: float,
    end: float,
    goals: Sequence[Mapping[str, Any]],
    progress_by_goal: Mapping[str, Mapping[str, Any]],
    daily_plans: Sequence[Mapping[str, Any]],
    focus_sessions: Sequence[Mapping[str, Any]],
    progress_events: Sequence[Mapping[str, Any]],
    task_bundles: Mapping[str, Mapping[str, Any]],
    blockers: Sequence[Mapping[str, Any]],
    audit: Sequence[Mapping[str, Any]],
    now: float,
) -> Dict[str, Any]:
    """Aggregate the last 7 days across goals, milestone movement and priorities."""
    def _in_window(ts: Any) -> bool:
        try:
            value = float(ts or 0.0)
        except (TypeError, ValueError):
            return False
        return start <= value <= end

    goal_entries: List[Dict[str, Any]] = []
    milestone_movement: List[Dict[str, Any]] = []
    stale_goals: List[Dict[str, Any]] = []
    missing_information: List[Dict[str, Any]] = []
    recommendations: List[Dict[str, Any]] = []
    for goal in goals:
        goal_id = str(goal.get("id") or "")
        progress = progress_by_goal.get(goal_id) or {}
        completed_in_window = [
            {
                "milestone_id": item.get("milestone_id", ""),
                "title": item.get("title", ""),
                "completed_at": item.get("completed_at_iso", ""),
                "classification": item.get("classification", ""),
            }
            for item in progress.get("completed_milestones") or []
            if _in_window(item.get("completed_at"))
        ]
        milestone_movement.extend(
            {"goal_id": goal_id, "goal_title": goal.get("title", ""), **item}
            for item in completed_in_window
        )
        events_in_window = [
            event
            for event in progress_events
            if str(event.get("goal_id") or "") == goal_id and _in_window(event.get("timestamp"))
        ]
        entry = {
            "goal_id": goal_id,
            "title": goal.get("title", ""),
            "level": goal.get("level", ""),
            "status": goal.get("status", ""),
            "user_priority": goal.get("priority"),
            "progress_status": progress.get("progress_status", "unknown"),
            "reliable": progress.get("reliable", False),
            "evidence_classification": progress.get("evidence_classification", "unknown_progress"),
            "milestones_completed": progress.get("milestones_completed", 0),
            "milestones_total": progress.get("milestones_total", 0),
            "milestones_completed_in_window": len(completed_in_window),
            "progress_events_in_window": len(events_in_window),
            "verified_accomplishments_in_window": sum(
                1
                for item in progress.get("verified_accomplishments") or []
                if _in_window(item.get("timestamp"))
            ),
            "last_progress_update": progress.get("last_progress_update_iso") or "",
            "stale": bool(progress.get("stale")),
            "trend": dict(progress.get("trend") or {}),
        }
        goal_entries.append(entry)
        if progress.get("stale") and goal.get("status") == GOAL_STATUS_ACTIVE:
            stale_goals.append(
                {
                    "goal_id": goal_id,
                    "title": goal.get("title", ""),
                    "stale_reason": progress.get("stale_reason", ""),
                }
            )
            recommendations.append(
                _rec(
                    kind="stale_goal_review",
                    title=f"Review stale goal: {goal.get('title', '')}",
                    detail="Consider recording a progress update or choosing a smaller next step.",
                    rationale=str(progress.get("stale_reason") or "No recent progress evidence."),
                    evidence=[{"type": "goal", "goal_id": goal_id}],
                    priority=60,
                )
            )
        if int(progress.get("milestones_total") or 0) == 0 and goal.get("status") == GOAL_STATUS_ACTIVE:
            missing_information.append(
                {
                    "classification": CLASSIFICATION_UNKNOWN,
                    "kind": "goal_without_milestones",
                    "goal_id": goal_id,
                    "detail": f"Goal '{goal.get('title', '')}' has no measurable milestones.",
                    "rationale": "Progress cannot be calculated reliably without milestones.",
                    "evidence": [{"type": "goal", "goal_id": goal_id}],
                }
            )
            recommendations.append(
                _rec(
                    kind="decompose_goal",
                    title=f"Propose milestones for: {goal.get('title', '')}",
                    detail=f"Run `jarvis goals plan {goal_id}` and review the proposal.",
                    rationale="The goal has no measurable execution path yet.",
                    evidence=[{"type": "goal", "goal_id": goal_id}],
                    priority=55,
                )
            )
        if not goal.get("target_date"):
            missing_information.append(
                {
                    "classification": CLASSIFICATION_UNKNOWN,
                    "kind": "goal_without_target_date",
                    "goal_id": goal_id,
                    "detail": f"No explicit target date for '{goal.get('title', '')}'.",
                    "rationale": "No deadline is inferred.",
                    "evidence": [{"type": "goal", "goal_id": goal_id}],
                }
            )

    # Plans / sessions / verified tasks in the window.
    plans_in_window = [
        plan for plan in daily_plans if _in_window(plan.get("created_at")) or str(plan.get("date") or "") >= _day_of(start)
    ]
    planned_active = [
        plan for plan in daily_plans if _day_of(start) <= str(plan.get("date") or "") <= _day_of(end)
    ]
    verified_tasks_in_window: List[Dict[str, Any]] = []
    for task_id, bundle in task_bundles.items():
        if not task_is_verified_complete(bundle):
            continue
        updated = float(bundle.get("updated_at") or 0.0)
        if _in_window(updated):
            info = task_verified_summary(bundle)
            verified_tasks_in_window.append(
                {
                    "task_id": task_id,
                    "title": info["goal"],
                    "verification_status": info["verification_status"],
                    "timestamp_iso": info["timestamp_iso"],
                }
            )
    sessions_in_window = [
        session for session in focus_sessions if _in_window(session.get("start_time"))
    ]
    completed_sessions = [
        session for session in sessions_in_window if session.get("state") == "completed"
    ]
    deferral_counts: Dict[str, int] = {}
    deferred_total = 0
    for plan in daily_plans:
        if not (_day_of(start) <= str(plan.get("date") or "") <= _day_of(end)):
            continue
        for item in plan.get("deferred") or []:
            if not isinstance(item, Mapping):
                continue
            deferred_total += 1
            key = normalize_key(item.get("title") or item.get("item_id") or "")
            if key:
                deferral_counts[key] = deferral_counts.get(key, 0) + 1
    repeated = [
        {"title": title, "deferral_count": count}
        for title, count in sorted(deferral_counts.items())
        if count >= 2
    ]
    for item in repeated[:5]:
        recommendations.append(
            _rec(
                kind="repeatedly_deferred",
                title=f"Review repeatedly deferred item: {item['title']}",
                detail="Split it into a smaller step or drop it explicitly from future plans.",
                rationale=f"Deferred {item['deferral_count']} times this week.",
                evidence=[{"type": "daily_plans", "week_start": _day_of(start), "week_end": _day_of(end)}],
                priority=50,
            )
        )

    priority_adjustments: List[Dict[str, Any]] = []
    for event in audit:
        if not _in_window(event.get("timestamp")):
            continue
        kind = str(event.get("type") or "")
        if kind == "task_priority_override":
            priority_adjustments.append(
                {
                    "type": kind,
                    "task_id": event.get("task_id", ""),
                    "priority": event.get("priority"),
                    "previous": event.get("previous"),
                    "reason": event.get("reason", ""),
                    "timestamp": event.get("timestamp_iso", ""),
                    "source": "user_override",
                }
            )
        elif kind == "goal_updated":
            changes = event.get("changes") or {}
            if isinstance(changes, Mapping) and "priority" in changes:
                priority_adjustments.append(
                    {
                        "type": kind,
                        "goal_id": event.get("goal_id", ""),
                        "priority": changes.get("priority", {}).get("new")
                        if isinstance(changes.get("priority"), Mapping)
                        else changes.get("priority"),
                        "previous": changes.get("priority", {}).get("old")
                        if isinstance(changes.get("priority"), Mapping)
                        else None,
                        "timestamp": event.get("timestamp_iso", ""),
                        "source": "user_defined",
                    }
                )

    weekly_counts = {
        "goals": len(goals),
        "active_goals": sum(1 for g in goals if g.get("status") == GOAL_STATUS_ACTIVE),
        "milestones_completed_in_window": len(milestone_movement),
        "verified_tasks_completed_in_window": len(verified_tasks_in_window),
        "daily_plans_in_window": len(planned_active),
        "planned_items_in_window": sum(
            len(plan.get("items") or []) for plan in planned_active
        ),
        "deferred_items_in_window": deferred_total,
        "focus_sessions_in_window": len(sessions_in_window),
        "focus_sessions_completed": len(completed_sessions),
        "stale_goals": len(stale_goals),
        "priority_adjustments": len(priority_adjustments),
        "blockers": len(blockers),
    }
    return {
        "kind": "weekly_review",
        "week_start": _day_of(start),
        "week_end": _day_of(end),
        "window_start": iso_utc(start),
        "window_end": iso_utc(end),
        "generated_at": iso_utc(now),
        "deterministic": True,
        "llm_used": False,
        "read_only": True,
        "goals": goal_entries,
        "milestone_movement": milestone_movement,
        "blockers": [dict(item) for item in blockers],
        "priority_adjustments": priority_adjustments,
        "planned_vs_completed": {
            "daily_plans": len(planned_active),
            "planned_items": weekly_counts["planned_items_in_window"],
            "verified_tasks_completed": verified_tasks_in_window,
            "user_reported_progress_events": sum(
                1 for event in progress_events if _in_window(event.get("timestamp"))
            ),
            "focus_sessions_started": len(sessions_in_window),
            "focus_sessions_completed": len(completed_sessions),
            "deferred_items": deferred_total,
        },
        "repeatedly_deferred": repeated,
        "stale_goals": stale_goals,
        "counts": weekly_counts,
        "missing_information": missing_information,
        "recommendations": recommendations,
        "auto_modified": False,
        "auto_executed": False,
        "note": (
            "Weekly review is derived only from recorded evidence; no work is "
            "assumed and missed items are planning information, not personal failure."
        ),
    }


__all__ = ["build_daily_review", "build_goal_review", "build_weekly_review"]
