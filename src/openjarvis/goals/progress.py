"""Evidence-based progress computation for goals.

Progress is never an arbitrary percentage.  It is reported as milestone
counts plus separately classified evidence:

* ``verified_progress`` - Mission 11 COMPLETED tasks with verified receipts and
  completed milestones backed by such a task;
* ``user_reported_progress`` - explicit user-confirmed milestone outcomes and
  user progress updates;
* ``estimated_progress`` - explicitly marked estimates (never verified);
* ``unknown_progress`` - no supporting evidence yet.

A goal without milestones reports that progress cannot be calculated reliably
even if some linked tasks exist; verified accomplishments are still listed.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from openjarvis.goals.models import (
    GOAL_STATUS_ACTIVE,
    MILESTONE_COMPLETED,
    MILESTONE_PENDING,
    PROGRESS_ESTIMATED,
    PROGRESS_UNKNOWN,
    PROGRESS_USER_REPORTED,
    PROGRESS_VERIFIED,
    iso_utc,
)


def _task_verification(bundle: Mapping[str, Any]) -> tuple[str, List[str], int]:
    summary = bundle.get("summary") if isinstance(bundle.get("summary"), Mapping) else {}
    receipts = list(bundle.get("receipts") or [])
    verified_ids: List[str] = []
    for receipt in receipts:
        if not isinstance(receipt, Mapping):
            continue
        verification = receipt.get("verification")
        verified = False
        if isinstance(verification, Mapping):
            verified = verification.get("verified") is True
        if not verified and receipt.get("verified") is True:
            verified = True
        if verified:
            rid = str(
                receipt.get("receipt_id")
                or receipt.get("id")
                or (verification or {}).get("receipt_id")
                or ""
            )
            if rid:
                verified_ids.append(rid)
    verification_status = str(
        summary.get("verification_status")
        or bundle.get("verification_status")
        or "not_verified"
    ).lower()
    verified_actions = int(
        summary.get("verified_actions")
        or bundle.get("verified_actions")
        or len(verified_ids)
    )
    return verification_status, verified_ids, verified_actions


def task_is_verified_complete(bundle: Mapping[str, Any]) -> bool:
    """True only for a Mission 11 COMPLETED task with verified evidence."""
    if str(bundle.get("state") or "") != "COMPLETED":
        return False
    status, verified_ids, verified_actions = _task_verification(bundle)
    if status in ("verified", "ok"):
        return bool(verified_ids) or verified_actions > 0
    # Do not trust the COMPLETED state alone: require an actual verified
    # receipt even when the aggregate status is missing or not verified.
    return bool(verified_ids) and verified_actions > 0


def task_verified_summary(bundle: Mapping[str, Any]) -> Dict[str, Any]:
    status, verified_ids, verified_actions = _task_verification(bundle)
    updated = float(bundle.get("updated_at") or 0.0)
    return {
        "task_id": str(bundle.get("task_id") or ""),
        "goal": str(bundle.get("goal") or ""),
        "state": str(bundle.get("state") or ""),
        "verification_status": status,
        "verified_actions": verified_actions,
        "verified_receipt_ids": verified_ids,
        "timestamp": updated,
        "timestamp_iso": iso_utc(updated),
    }


def compute_progress(
    goal: Mapping[str, Any],
    milestones: Sequence[Mapping[str, Any]],
    progress_events: Sequence[Mapping[str, Any]],
    *,
    task_bundles: Mapping[str, Mapping[str, Any]],
    now: float,
    blockers: Sequence[Mapping[str, Any]] = (),
    stale_goal_days: float = 14.0,
) -> Dict[str, Any]:
    """Compute the evidence-based progress report for one goal."""
    goal_id = str(goal.get("id") or "")
    linked_ids = [str(item) for item in (goal.get("task_ids") or [])]
    ordered_milestones = sorted(
        [dict(ms) for ms in milestones if str(ms.get("goal_id") or "") == goal_id],
        key=lambda ms: (int(ms.get("order") or 0), str(ms.get("id") or "")),
    )

    verified_accomplishments: List[Dict[str, Any]] = []
    user_reported: List[Dict[str, Any]] = []
    estimated: List[Dict[str, Any]] = []
    dated_events: List[Dict[str, Any]] = []

    # 1. Verified linked Mission 11 task completions.
    seen_verified_task_ids: set[str] = set()
    for task_id in linked_ids:
        bundle = task_bundles.get(task_id)
        if not bundle:
            continue
        if not task_is_verified_complete(bundle):
            continue
        info = task_verified_summary(bundle)
        seen_verified_task_ids.add(task_id)
        entry = {
            "classification": PROGRESS_VERIFIED,
            "type": "verified_task",
            "task_id": task_id,
            "title": info["goal"] or f"Task {task_id}",
            "progress_statement": (
                f"Verified completion of task '{task_id}' "
                f"({info['verified_actions']} verified action(s), "
                f"{len(info['verified_receipt_ids'])} verified receipt(s))."
            ),
            "verification_status": info["verification_status"],
            "verified_actions": info["verified_actions"],
            "verified_receipt_ids": info["verified_receipt_ids"],
            "timestamp": info["timestamp"],
            "timestamp_iso": info["timestamp_iso"],
            "source": f"task_store:tasks.db#task={task_id}",
        }
        verified_accomplishments.append(entry)
        if info["timestamp"] > 0:
            dated_events.append(
                {
                    "timestamp": info["timestamp"],
                    "kind": "verified_task",
                    "classification": PROGRESS_VERIFIED,
                    "ref": task_id,
                }
            )

    # 2. Milestone completion evidence.
    completed_milestones: List[Dict[str, Any]] = []
    remaining_milestones: List[Dict[str, Any]] = []
    current_milestone: Optional[Dict[str, Any]] = None
    for ms in ordered_milestones:
        if str(ms.get("status") or "") == MILESTONE_COMPLETED:
            evidence_list = [
                dict(item) for item in (ms.get("completion_evidence") or []) if isinstance(item, Mapping)
            ]
            has_verified = any(bool(item.get("verified")) for item in evidence_list)
            classifications = [
                str(item.get("classification") or "")
                for item in evidence_list
            ]
            classification = (
                PROGRESS_VERIFIED
                if has_verified or PROGRESS_VERIFIED in classifications
                else PROGRESS_USER_REPORTED
            )
            entry = {
                "milestone_id": str(ms.get("id") or ""),
                "title": str(ms.get("title") or ""),
                "description": str(ms.get("description") or ""),
                "completed_at": ms.get("completed_at"),
                "completed_at_iso": iso_utc(ms.get("completed_at")),
                "classification": classification,
                "evidence": evidence_list,
                "source": f"goals_store:milestone={ms.get('id')}",
            }
            completed_milestones.append(entry)
            timestamp = float(ms.get("completed_at") or 0.0)
            if timestamp > 0:
                dated_events.append(
                    {
                        "timestamp": timestamp,
                        "kind": "milestone_completed",
                        "classification": classification,
                        "ref": str(ms.get("id") or ""),
                    }
                )
            for item in evidence_list:
                ts = float(item.get("recorded_at") or 0.0)
                if item.get("verified") is True:
                    # Avoid double-listing the linked task if already present.
                    ref_task = str(item.get("task_id") or "")
                    if ref_task and ref_task in seen_verified_task_ids:
                        # Attach milestone reference to the existing entry.
                        for acc in verified_accomplishments:
                            if acc.get("task_id") == ref_task:
                                acc.setdefault("milestone_ids", []).append(
                                    str(ms.get("id") or "")
                                )
                        continue
                    verified_accomplishments.append(
                        {
                            "classification": PROGRESS_VERIFIED,
                            "type": "milestone_completion",
                            "milestone_id": str(ms.get("id") or ""),
                            "title": str(ms.get("title") or ""),
                            "progress_statement": (
                                f"Milestone '{ms.get('title')}' completed with "
                                "verified task evidence."
                            ),
                            "evidence": [dict(item)],
                            "timestamp": ts,
                            "timestamp_iso": iso_utc(ts),
                            "source": f"goals_store:milestone={ms.get('id')}",
                        }
                    )
                elif item.get("recorded_at"):
                    user_reported.append(
                        {
                            "classification": PROGRESS_USER_REPORTED,
                            "type": "milestone_completion",
                            "milestone_id": str(ms.get("id") or ""),
                            "title": str(ms.get("title") or ""),
                            "progress_statement": (
                                f"Milestone '{ms.get('title')}' completed per "
                                "explicit user confirmation (not independently verified)."
                            ),
                            "note": str(item.get("note") or ""),
                            "timestamp": ts,
                            "timestamp_iso": iso_utc(ts),
                            "source": f"goals_store:milestone={ms.get('id')}#user_confirmed",
                        }
                    )
        else:
            item = {
                "milestone_id": str(ms.get("id") or ""),
                "title": str(ms.get("title") or ""),
                "description": str(ms.get("description") or ""),
                "status": MILESTONE_PENDING,
                "order": int(ms.get("order") or 0),
                "target_date": ms.get("target_date") or None,
                "estimated_minutes": ms.get("estimated_minutes"),
            }
            remaining_milestones.append(item)
            if current_milestone is None:
                current_milestone = item

    # 3. Explicit progress events (updates and milestone completions already
    #    written by the service; de-duplicate milestone_completed events so a
    #    single milestone completion is not listed twice).
    seen_milestone_event_ids: set[str] = set()
    for event in sorted(
        [dict(ev) for ev in progress_events if str(ev.get("goal_id") or "") == goal_id],
        key=lambda ev: (float(ev.get("timestamp") or 0.0), str(ev.get("id") or "")),
    ):
        classification = str(event.get("classification") or PROGRESS_USER_REPORTED)
        kind = str(event.get("kind") or "progress_update")
        ts = float(event.get("timestamp") or 0.0)
        if kind == "milestone_completed":
            ms_id = str(event.get("milestone_id") or "")
            if ms_id:
                seen_milestone_event_ids.add(ms_id)
            # The milestone completion itself already produced a dated event
            # above; only add the event when that milestone was not recorded
            # (avoids double-counting the same completion in the trend).
            already_recorded = any(
                item.get("kind") == "milestone_completed"
                and item.get("ref") == ms_id
                for item in dated_events
            )
            if ts > 0 and not already_recorded:
                dated_events.append(
                    {
                        "timestamp": ts,
                        "kind": "milestone_completed_event",
                        "classification": classification,
                        "ref": str(event.get("id") or ""),
                    }
                )
            continue
        entry = {
            "classification": (
                classification
                if classification in (PROGRESS_USER_REPORTED, PROGRESS_ESTIMATED)
                else PROGRESS_USER_REPORTED
            ),
            "type": "progress_update",
            "event_id": str(event.get("id") or ""),
            "goal_id": goal_id,
            "milestone_id": str(event.get("milestone_id") or ""),
            "task_id": str(event.get("task_id") or ""),
            "title": str(event.get("title") or ""),
            "note": str(event.get("note") or ""),
            "evidence": [dict(item) for item in (event.get("evidence") or []) if isinstance(item, Mapping)],
            "provenance": str(event.get("provenance") or "user_provided"),
            "timestamp": ts,
            "timestamp_iso": iso_utc(ts),
            "source": f"goals_store:progress_event={event.get('id')}",
        }
        if entry["classification"] == PROGRESS_ESTIMATED:
            estimated.append(entry)
        else:
            user_reported.append(entry)
        if ts > 0:
            dated_events.append(
                {
                    "timestamp": ts,
                    "kind": "progress_update",
                    "classification": entry["classification"],
                    "ref": str(event.get("id") or ""),
                }
            )

    # Also list user-reported milestone completions for milestones whose
    # completion event might not have been written (defensive, never verified).
    for ms in ordered_milestones:
        if str(ms.get("status") or "") != MILESTONE_COMPLETED:
            continue
        ms_id = str(ms.get("id") or "")
        if ms_id in seen_milestone_event_ids:
            continue
        evidence_list = list(ms.get("completion_evidence") or [])
        has_verified = any(
            isinstance(item, Mapping) and item.get("verified") is True
            for item in evidence_list
        )
        if not has_verified and not any(
            item.get("milestone_id") == ms_id for item in user_reported
        ):
            timestamp = float(ms.get("completed_at") or 0.0)
            user_reported.append(
                {
                    "classification": PROGRESS_USER_REPORTED,
                    "type": "milestone_completion",
                    "milestone_id": ms_id,
                    "title": str(ms.get("title") or ""),
                    "progress_statement": (
                        f"Milestone '{ms.get('title')}' completed per explicit "
                        "user confirmation (not independently verified)."
                    ),
                    "note": "",
                    "timestamp": timestamp,
                    "timestamp_iso": iso_utc(timestamp),
                    "source": f"goals_store:milestone={ms_id}#user_confirmed",
                }
            )

    verified_accomplishments.sort(key=lambda item: (-(float(item.get("timestamp") or 0.0)), str(item.get("task_id") or item.get("milestone_id") or "")))
    user_reported.sort(key=lambda item: (-(float(item.get("timestamp") or 0.0)), str(item.get("title") or "")))
    estimated.sort(key=lambda item: (-(float(item.get("timestamp") or 0.0)), str(item.get("title") or "")))

    milestones_total = len(ordered_milestones)
    milestones_completed = len(completed_milestones)
    if milestones_total == 0:
        progress_status = "cannot_calculate_reliably"
        reliable = False
        progress_reason = (
            "Goal has no measurable milestones; progress cannot be calculated "
            "reliably."
        )
    elif milestones_completed == milestones_total:
        progress_status = "milestones_complete"
        reliable = True
        progress_reason = (
            f"All {milestones_total} milestone(s) are completed with recorded evidence."
        )
    elif milestones_completed > 0 or verified_accomplishments:
        progress_status = "in_progress"
        reliable = True
        progress_reason = (
            f"{milestones_completed} of {milestones_total} milestone(s) completed; "
            f"{len(verified_accomplishments)} verified accomplishment(s) recorded."
        )
    else:
        progress_status = "not_started"
        reliable = True
        progress_reason = (
            f"None of the {milestones_total} milestone(s) is completed yet and no "
            "verified accomplishment is recorded."
        )

    if verified_accomplishments:
        evidence_classification = PROGRESS_VERIFIED
    elif user_reported:
        evidence_classification = PROGRESS_USER_REPORTED
    elif estimated:
        evidence_classification = PROGRESS_ESTIMATED
    else:
        evidence_classification = PROGRESS_UNKNOWN

    all_updates: List[float] = []
    for item in [*verified_accomplishments, *user_reported, *estimated]:
        ts = float(item.get("timestamp") or 0.0)
        if ts > 0:
            all_updates.append(ts)
    for ms in ordered_milestones:
        if str(ms.get("status") or "") == MILESTONE_COMPLETED:
            ts = float(ms.get("completed_at") or 0.0)
            if ts > 0:
                all_updates.append(ts)
    last_progress = max(all_updates) if all_updates else 0.0

    # Trend needs at least two dated events with distinct timestamps.
    trend: Dict[str, Any]
    dated = sorted(dated_events, key=lambda item: float(item.get("timestamp") or 0.0))
    distinct = {float(item["timestamp"]) for item in dated if float(item.get("timestamp") or 0.0) > 0}
    if len(dated) < 2 or len(distinct) < 2:
        trend = {
            "available": False,
            "reason": (
                "insufficient historical data: at least two progress events with "
                "distinct timestamps are required"
            ),
            "event_count": len(dated),
        }
    else:
        window = 7 * 86400.0
        recent = sum(
            1 for item in dated if now - window <= float(item["timestamp"]) <= now + 1
        )
        previous = sum(
            1
            for item in dated
            if now - 2 * window <= float(item["timestamp"]) < now - window
        )
        if recent > previous:
            direction = "improving"
        elif recent < previous:
            direction = "slowing"
        else:
            direction = "steady"
        trend = {
            "available": True,
            "direction": direction,
            "recent_7d": recent,
            "previous_7d": previous,
            "window_days": 7,
            "basis": "dated milestone completions and recorded progress updates",
            "event_count": len(dated),
            "first_event_at": iso_utc(dated[0]["timestamp"]),
            "latest_event_at": iso_utc(dated[-1]["timestamp"]),
        }

    stale_seconds = float(stale_goal_days) * 86400.0
    status = str(goal.get("status") or "")
    reference_ts = last_progress or float(goal.get("updated_at") or 0.0)
    stale = bool(
        status == GOAL_STATUS_ACTIVE
        and reference_ts > 0
        and (now - reference_ts) > stale_seconds
    )
    stale_reason = ""
    if stale:
        if last_progress > 0:
            stale_reason = (
                f"No progress evidence recorded in the last {stale_goal_days:g} "
                f"day(s); last evidence {iso_utc(last_progress)}."
            )
        else:
            stale_reason = (
                f"No progress evidence has ever been recorded and the goal has not "
                f"been updated in the last {stale_goal_days:g} day(s)."
            )

    return {
        "goal_id": goal_id,
        "progress_status": progress_status,
        "reliable": reliable,
        "progress_reason": progress_reason,
        "percent_calculated": False,
        "note": (
            "Progress is reported as evidence and milestone counts, never as "
            "arbitrary percentages."
        ),
        "evidence_classification": evidence_classification,
        "milestones_total": milestones_total,
        "milestones_completed": milestones_completed,
        "completed_milestones": completed_milestones,
        "remaining_milestones": remaining_milestones,
        "current_milestone": current_milestone,
        "verified_accomplishments": verified_accomplishments,
        "user_reported_progress": user_reported,
        "estimated_progress": estimated,
        "counts": {
            "verified_accomplishments": len(verified_accomplishments),
            "user_reported": len(user_reported),
            "estimated": len(estimated),
            "linked_tasks": len(linked_ids),
        },
        "current_blockers": [dict(item) for item in blockers],
        "last_progress_update": round(last_progress, 3) if last_progress > 0 else 0.0,
        "last_progress_update_iso": iso_utc(last_progress),
        "stale": stale,
        "stale_reason": stale_reason,
        "trend": trend,
        "computed_at": iso_utc(now),
        "computed_at_epoch": round(now, 3),
    }


__all__ = [
    "compute_progress",
    "task_is_verified_complete",
    "task_verified_summary",
]
