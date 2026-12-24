"""Deterministic daily briefing assembled from real Mission 11/12 records.

No language model is called and no activity is fabricated.  Every entry is
labelled as a verified fact, an inference/possible risk, a recommendation or an
unknown, and carries its rationale and evidence source.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

from openjarvis.ops.monitor import iso_utc


def _rec_to_action(rec: Any, project: str = "") -> Dict[str, Any]:
    if isinstance(rec, Mapping):
        data = dict(rec)
    else:
        data = rec.to_dict() if hasattr(rec, "to_dict") else dict(rec)
    return {
        "classification": "recommendation",
        "id": data.get("id", ""),
        "kind": data.get("kind", ""),
        "priority": data.get("priority", 0),
        "project": data.get("project") or project,
        "title": data.get("title", ""),
        "detail": data.get("detail", ""),
        "rationale": data.get("reason", ""),
        "evidence": [dict(item) for item in (data.get("evidence") or [])],
        "suggested_review": data.get("suggested_review", ""),
        "auto_executed": False,
    }


def build_daily_briefing(
    *,
    generated_at: float,
    project_filter: str,
    analyses: Sequence[Mapping[str, Any]],
    findings: Sequence[Any],
    approvals: Mapping[str, Any],
    recommendations: Sequence[Any],
    deadlines: Sequence[Mapping[str, Any]],
    unknowns: Sequence[Mapping[str, Any]],
    overall: Mapping[str, Any],
    unassigned_tasks: Sequence[Mapping[str, Any]] = (),
    schedule_status: Mapping[str, Any] | None = None,
    goals_summary: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    """Assemble the final daily briefing document."""
    confirmed = [
        f.to_dict() if hasattr(f, "to_dict") else dict(f)
        for f in findings
        if getattr(f, "classification", "") == "confirmed_blocker"
    ]
    risks = [
        f.to_dict() if hasattr(f, "to_dict") else dict(f)
        for f in findings
        if getattr(f, "classification", "") == "possible_risk"
    ]
    warnings = [
        f.to_dict() if hasattr(f, "to_dict") else dict(f)
        for f in findings
        if getattr(f, "classification", "") == "info_warning"
    ]

    verified_progress: List[Dict[str, Any]] = []
    active_projects: List[Dict[str, Any]] = []
    for analysis in analyses:
        summary = analysis.get("summary") or {}
        for item in summary.get("verified_progress") or []:
            verified_progress.append(
                {
                    **dict(item),
                    "project": summary.get("slug", ""),
                    "classification": "verified_fact",
                }
            )
        if summary.get("status_key") != "unknown":
            active_projects.append(
                {
                    "classification": "verified_fact",
                    "slug": summary.get("slug", ""),
                    "name": summary.get("name", ""),
                    "status": summary.get("status", ""),
                    "status_key": summary.get("status_key", ""),
                    "status_reason": summary.get("status_reason", ""),
                    "last_activity_at": summary.get("last_activity_at_iso", ""),
                    "tasks_total": summary.get("tasks_total", 0),
                    "pending_approvals": summary.get("pending_approvals", 0),
                    "verified_progress_count": len(summary.get("verified_progress") or []),
                    "rationale": "Project has recorded records/tasks; status derived deterministically from those records.",
                    "source": "context_project_view",
                }
            )

    next_actions = [_rec_to_action(rec) for rec in recommendations]
    # Recommendations derived from deterministic blocker next steps are only
    # added when Mission 12 produced no recommendation for the same project or
    # when a blocker explicitly asks for review; they always carry rationale +
    # source and are never auto-executed.
    covered_projects = {item.get("project", "") for item in next_actions}
    for finding in findings:
        classification = getattr(finding, "classification", "")
        if classification != "confirmed_blocker":
            continue
        if finding.project and finding.project not in covered_projects:
            next_actions.append(
                {
                    "classification": "recommendation",
                    "id": f"rec_from_{finding.id}",
                    "kind": finding.kind,
                    "priority": 80 if finding.severity in ("high", "critical") else 60,
                    "project": finding.project,
                    "title": f"Review: {finding.title}",
                    "detail": finding.reason,
                    "rationale": (
                        f"Confirmed {finding.kind} recorded with severity "
                        f"{finding.severity}; recommending explicit review."
                    ),
                    "evidence": list(finding.evidence)
                    or [
                        {
                            "type": "blocker_finding",
                            "id": finding.id,
                            "evidence_source": finding.evidence_source,
                            "evidence_ref": finding.evidence_ref,
                        }
                    ],
                    "suggested_review": finding.recommended_next_step,
                    "auto_executed": False,
                }
            )

    goals_payload = _goals_briefing_payload(goals_summary)
    goal_counts = goals_payload.get("counts") or {}
    counts = {
        "projects": len(analyses),
        "active_projects": len(active_projects),
        "verified_progress": len(verified_progress),
        "pending_approvals": len(approvals.get("pending") or []),
        "confirmed_blockers": len(confirmed),
        "possible_risks": len(risks),
        "warnings": len(warnings),
        "deadlines": len(deadlines),
        "recommended_next_actions": len(next_actions),
        "unknowns": len(unknowns),
        "goals_available": bool(goals_payload.get("available")),
        "goals_total": goal_counts.get("goals_total", 0),
        "goals_active": (goal_counts.get("goals_by_status") or {}).get("active", 0),
        "goal_verified_outcomes": goal_counts.get("verified_outcomes", 0),
        "goal_blockers": goal_counts.get("goal_blockers", 0),
    }
    status = str(overall.get("status", "Unknown"))
    status_key = str(overall.get("status_key", "unknown"))
    goal_segment = (
        f", {counts['goals_total']} goal(s) ({counts['goals_active']} active)"
        if goals_payload.get("available") and counts["goals_total"]
        else ""
    )
    headline = (
        f"{status}: {counts['active_projects']} active project(s), "
        f"{counts['verified_progress']} verified progress item(s), "
        f"{counts['pending_approvals']} pending approval(s), "
        f"{counts['confirmed_blockers']} confirmed blocker(s)"
        f"{goal_segment}, as of {iso_utc(generated_at)}."
    )
    return {
        "kind": "daily_briefing",
        "generated_at": iso_utc(generated_at),
        "generated_at_epoch": round(float(generated_at), 3),
        "project_filter": project_filter,
        "deterministic": True,
        "llm_used": False,
        "read_only": True,
        "summary": {
            "headline": headline,
            "overall_status": status,
            "overall_status_key": status_key,
            "reason": overall.get("reason", ""),
            "counts": counts,
            "classification": "verified_fact",
        },
        "verified_progress": verified_progress,
        "active_projects": active_projects,
        "pending_approvals": list(approvals.get("pending") or []),
        "approval_counts": dict(approvals.get("counts") or {}),
        "confirmed_blockers": confirmed,
        "possible_risks": risks,
        "warnings": warnings,
        "deadlines": [dict(item) for item in deadlines],
        "recommended_next_actions": next_actions,
        "unknowns": [dict(item) for item in unknowns],
        "unassigned_tasks": [dict(item) for item in unassigned_tasks],
        "goals": goals_payload,
        "schedule": dict(schedule_status or {}),
    }


def _goals_briefing_payload(
    goals_summary: Mapping[str, Any] | None,
) -> Dict[str, Any]:
    """Shape the Mission 14 goal summary for the daily briefing.

    Goal progress stays separately classified as verified, user-reported,
    estimated or unknown; unverified items are never presented as verified.
    """
    if not isinstance(goals_summary, Mapping) or not goals_summary.get("available"):
        reason = ""
        if isinstance(goals_summary, Mapping):
            reason = str(
                goals_summary.get("note")
                or goals_summary.get("error")
                or ""
            )
        return {
            "available": False,
            "reason": reason or "Goal summary not available for this briefing.",
            "classification": "unknown",
            "counts": {},
            "goals": [],
            "pending_approvals": [],
            "goal_blockers": [],
            "verified_outcomes": [],
            "day_plan": None,
            "active_focus_session": None,
            "unknowns": [],
            "auto_executed": False,
            "auto_modified": False,
        }
    goals = []
    for goal in goals_summary.get("goals") or []:
        if not isinstance(goal, Mapping):
            continue
        classification = "unknown"
        evidence_class = str(goal.get("evidence_classification") or "")
        if evidence_class == "verified_progress":
            classification = "verified_fact"
        elif evidence_class == "user_reported_progress":
            classification = "user_reported"
        goals.append(
            {
                "classification": classification,
                "goal_id": str(goal.get("goal_id") or ""),
                "title": str(goal.get("title") or ""),
                "level": str(goal.get("level") or ""),
                "status": str(goal.get("status") or ""),
                "priority": goal.get("priority"),
                "priority_label": str(goal.get("priority_label") or ""),
                "target_date": goal.get("target_date"),
                "project_slugs": list(goal.get("project_slugs") or []),
                "linked_task_ids": list(goal.get("linked_task_ids") or []),
                "milestones_total": goal.get("milestones_total", 0),
                "milestones_completed": goal.get("milestones_completed", 0),
                "milestones_pending": goal.get("milestones_pending", 0),
                "progress_status": str(goal.get("progress_status") or ""),
                "reliable": bool(goal.get("reliable")),
                "evidence_classification": evidence_class,
                "percent_calculated": False,
                "current_milestone": goal.get("current_milestone"),
                "last_progress_update": goal.get("last_progress_update"),
                "stale": bool(goal.get("stale")),
                "trend": dict(goal.get("trend") or {}),
                "verified_accomplishments_count": goal.get(
                    "verified_accomplishments_count", 0
                ),
                "user_reported_progress_count": goal.get(
                    "user_reported_progress_count", 0
                ),
                "estimated_progress_count": goal.get(
                    "estimated_progress_count", 0
                ),
                "verified_outcomes": [
                    {**dict(item), "classification": "verified_fact"}
                    for item in (goal.get("verified_outcomes") or [])
                    if isinstance(item, Mapping)
                ],
                "blockers": [
                    dict(item)
                    for item in (goal.get("blockers") or [])
                    if isinstance(item, Mapping)
                ],
                "blocker_count": goal.get("blocker_count", 0),
                "pending_approvals": [
                    dict(item)
                    for item in (goal.get("pending_approvals") or [])
                    if isinstance(item, Mapping)
                ],
                "pending_approval_count": goal.get("pending_approval_count", 0),
                "unknowns": list(goal.get("unknowns") or []),
                "auto_executed": False,
                "auto_modified": False,
                "source": str(goal.get("source") or "goals_store"),
            }
        )
    return {
        "available": True,
        "classification": "mixed",
        "counts": dict(goals_summary.get("counts") or {}),
        "goals": goals,
        "pending_approvals": [
            dict(item)
            for item in (goals_summary.get("pending_approvals") or [])
            if isinstance(item, Mapping)
        ],
        "goal_blockers": [
            dict(item)
            for item in (goals_summary.get("goal_blockers") or [])
            if isinstance(item, Mapping)
        ],
        "verified_outcomes": [
            {**dict(item), "classification": "verified_fact"}
            for item in (goals_summary.get("verified_outcomes") or [])
            if isinstance(item, Mapping)
        ],
        "day_plan": goals_summary.get("daily_plan_today"),
        "active_focus_session": goals_summary.get("active_focus_session"),
        "unknowns": list(goals_summary.get("unknowns") or []),
        "notes": list(goals_summary.get("notes") or []),
        "generated_at": goals_summary.get("generated_at", ""),
        "auto_executed": False,
        "auto_modified": False,
    }


__all__ = ["build_daily_briefing"]
