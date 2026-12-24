"""Transparent, deterministic priority engine for goals/milestones/tasks.

No opaque score is produced: every ranked item exposes the user-defined
priority (authoritative), the system-calculated score as a list of explicit
factor contributions, separate *importance* and *urgency* labels (so an urgent
5-priority task is never treated as important and an important task without a
deadline is never treated as urgent), and a rule-based recommendation that
never overrides the user.

Only explicit data is used: user priorities, explicit deadlines, declared
dependencies, explicit effort estimates, recorded blockers and the workload
present in Mission 11.  Unknown effort or availability simply contributes
nothing and is listed as an uncertainty.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

from openjarvis.goals.models import (
    DEFAULT_PRIORITY,
    PRIORITY_MAX,
    PRIORITY_MIN,
    iso_utc,
    priority_label,
)

#: Weights are published so the ranking is fully explainable.
WEIGHTS = {
    "user_priority": 10.0,       # per inverted level: p1=50 ... p5=10
    "goal_alignment": 4.0,       # per inverted linked-goal level: p1=20 ... p5=4
    "deadline_urgency": 40.0,    # max for an overdue explicit deadline
    "dependency_penalty": 15.0,  # unresolved/blocked dependency
    "unlock_bonus": 3.0,         # per dependent unlocked, capped at 3
    "effort_fit_bonus": 5.0,     # estimated effort fits remaining availability
    "effort_overflow_penalty": 10.0,
}

URGENCY_ORDER = ("overdue", "due_soon", "scheduled", "none", "unknown")


def _urgency(deadline_epoch: float, now: float) -> Dict[str, Any]:
    if not deadline_epoch or deadline_epoch <= 0:
        return {
            "level": "none",
            "basis": "no explicit deadline recorded; urgency is not assumed",
            "hours_until_deadline": None,
            "deadline_iso": "",
        }
    seconds = deadline_epoch - now
    hours = round(seconds / 3600.0, 2)
    if seconds < 0:
        level = "overdue"
        basis = f"explicit deadline passed {iso_utc(deadline_epoch)}"
    elif seconds <= 24 * 3600:
        level = "due_soon"
        basis = f"explicit deadline within 24h ({iso_utc(deadline_epoch)})"
    elif seconds <= 7 * 86400:
        level = "scheduled"
        basis = f"explicit deadline within 7 days ({iso_utc(deadline_epoch)})"
    else:
        level = "scheduled"
        basis = f"explicit deadline {iso_utc(deadline_epoch)}"
    return {
        "level": level,
        "basis": basis,
        "hours_until_deadline": hours,
        "deadline_iso": iso_utc(deadline_epoch),
    }


def _deadline_contribution(deadline_epoch: float, now: float) -> tuple[float, str]:
    if not deadline_epoch or deadline_epoch <= 0:
        return 0.0, "no explicit deadline; no urgency points added"
    seconds = deadline_epoch - now
    if seconds < 0:
        return WEIGHTS["deadline_urgency"], "explicit deadline is overdue"
    if seconds <= 24 * 3600:
        return 30.0, "explicit deadline is within 24h"
    if seconds <= 3 * 86400:
        return 20.0, "explicit deadline is within 3 days"
    if seconds <= 7 * 86400:
        return 10.0, "explicit deadline is within 7 days"
    if seconds <= 30 * 86400:
        return 5.0, "explicit deadline is within 30 days"
    return 2.0, "explicit deadline is more than 30 days away"


def _band(score: float) -> int:
    if score >= 75:
        return 1
    if score >= 55:
        return 2
    if score >= 35:
        return 3
    if score >= 15:
        return 4
    return 5


def _effective_user_priority(item: Mapping[str, Any]) -> Dict[str, Any]:
    override = item.get("override_priority")
    if override is not None:
        value = int(override)
        return {
            "value": value,
            "label": priority_label(value),
            "source": "user_override",
            "override_reason": str(item.get("override_reason") or ""),
        }
    value = item.get("user_priority")
    if value is None:
        goal_priority = item.get("goal_priority")
        if goal_priority is not None:
            gp = int(goal_priority)
            return {
                "value": gp,
                "label": priority_label(gp),
                "source": "inherited_from_goal",
                "override_reason": "",
            }
        value = DEFAULT_PRIORITY
        return {
            "value": int(value),
            "label": priority_label(int(value)),
            "source": "default",
            "override_reason": "",
        }
    p = int(value)
    return {
        "value": p,
        "label": priority_label(p),
        "source": str(item.get("user_priority_source") or "user_defined"),
        "override_reason": "",
    }


def evaluate_item(item: Mapping[str, Any], *, now: float, available_minutes: Optional[float] = None) -> Dict[str, Any]:
    """Evaluate one candidate with explicit factor contributions."""
    user = _effective_user_priority(item)
    user_value = int(user["value"])
    deadline_epoch = float(item.get("deadline_epoch") or 0.0)
    goal_priority = item.get("goal_priority")
    blocked = bool(item.get("blocked"))
    dependencies_remaining = int(item.get("dependencies_remaining") or 0)
    unlocks = int(item.get("unlocks") or 0)
    estimated = item.get("estimated_minutes")
    uncertainties: List[str] = []

    factors: List[Dict[str, Any]] = []
    user_points = round(WEIGHTS["user_priority"] * (PRIORITY_MAX + 1 - user_value), 2)
    factors.append(
        {
            "factor": "user_priority",
            "contribution": user_points,
            "explanation": (
                f"user-defined priority p{user_value} ({user['label']}), source="
                f"{user['source']}"
            ),
            "source": "user_defined",
        }
    )
    if goal_priority is not None:
        gp = int(goal_priority)
        align_points = round(WEIGHTS["goal_alignment"] * (PRIORITY_MAX + 1 - gp), 2)
        factors.append(
            {
                "factor": "goal_alignment",
                "contribution": align_points,
                "explanation": (
                    f"linked goal has user priority p{gp} ({priority_label(gp)})"
                ),
                "source": "user_defined",
            }
        )
    deadline_points, deadline_reason = _deadline_contribution(deadline_epoch, now)
    factors.append(
        {
            "factor": "deadline_urgency",
            "contribution": deadline_points,
            "explanation": deadline_reason,
            "source": "system_calculated",
        }
    )
    dep_points = 0.0
    if blocked or dependencies_remaining > 0:
        dep_points = -WEIGHTS["dependency_penalty"]
        detail = "blocked by a recorded blocker" if blocked else (
            f"{dependencies_remaining} unresolved dependenc"
            + ("y" if dependencies_remaining == 1 else "ies")
        )
        factors.append(
            {
                "factor": "dependency_penalty",
                "contribution": dep_points,
                "explanation": f"{detail}; cannot be completed until resolved",
                "source": "system_calculated",
            }
        )
    if unlocks > 0:
        bonus = round(WEIGHTS["unlock_bonus"] * min(unlocks, 3), 2)
        factors.append(
            {
                "factor": "unlock_bonus",
                "contribution": bonus,
                "explanation": f"completing this unlocks {unlocks} dependent item(s)",
                "source": "system_calculated",
            }
        )
    else:
        bonus = 0.0
    fit_points = 0.0
    if available_minutes is not None:
        if estimated is None:
            uncertainties.append(
                "effort is unknown; availability fit cannot be verified"
            )
        else:
            est = float(estimated)
            if est <= float(available_minutes):
                fit_points = WEIGHTS["effort_fit_bonus"]
                factors.append(
                    {
                        "factor": "effort_fit",
                        "contribution": fit_points,
                        "explanation": (
                            f"explicit effort estimate {est:g} min fits available "
                            f"{float(available_minutes):g} min"
                        ),
                        "source": "system_calculated",
                    }
                )
            else:
                fit_points = -WEIGHTS["effort_overflow_penalty"]
                factors.append(
                    {
                        "factor": "effort_fit",
                        "contribution": fit_points,
                        "explanation": (
                            f"explicit effort estimate {est:g} min exceeds available "
                            f"{float(available_minutes):g} min"
                        ),
                        "source": "system_calculated",
                    }
                )
    else:
        uncertainties.append("available time was not provided; fit is unknown")

    score = round(sum(float(f["contribution"]) for f in factors), 2)
    importance_level = priority_label(user_value)
    importance = {
        "level": importance_level,
        "basis": (
            f"user-defined priority p{user_value} ({importance_level}), source="
            f"{user['source']}"
        ),
    }
    urgency = _urgency(deadline_epoch, now)
    recommended = _band(score)
    return {
        "id": str(item.get("id") or ""),
        "kind": str(item.get("kind") or ""),
        "title": str(item.get("title") or ""),
        "project": str(item.get("project") or ""),
        "goal_id": str(item.get("goal_id") or ""),
        "milestone_id": str(item.get("milestone_id") or ""),
        "task_id": str(item.get("task_id") or ""),
        "user_priority": user,
        "user_defined_priority": user,
        "system_calculated_priority": {
            "score": score,
            "band": recommended,
            "band_label": priority_label(recommended),
            "factors": factors,
            "source": "system_calculated",
        },
        "importance": importance,
        "urgency": urgency,
        "recommended_priority": {
            "value": recommended,
            "label": priority_label(recommended),
            "source": "rule_based_recommendation",
            "rationale": (
                f"system score {score:g} maps to band p{recommended} "
                f"({priority_label(recommended)}) using the published weights; "
                "this recommendation never overrides the user-defined priority."
            ),
        },
        "ai_recommendation": None,
        "ai_recommendation_note": "No AI recommendation was requested; deterministic rules only.",
        "deadline_iso": iso_utc(deadline_epoch) if deadline_epoch > 0 else "",
        "deadline_epoch": deadline_epoch if deadline_epoch > 0 else 0.0,
        "blocked": blocked,
        "dependencies_remaining": dependencies_remaining,
        "unlocks": unlocks,
        "estimated_minutes": float(estimated) if estimated is not None else None,
        "uncertainties": uncertainties,
        "auto_executed": False,
    }


def _adjacent_reason(a: Mapping[str, Any], b: Mapping[str, Any]) -> Dict[str, Any]:
    """Explain why *a* ranks above *b* in plain, factor-level terms."""
    reasons: List[str] = []
    pa = int(a["user_priority"]["value"])
    pb = int(b["user_priority"]["value"])
    if pa != pb:
        reasons.append(
            f"user-defined priority: {a['id']} p{pa} ({priority_label(pa)}) outranks "
            f"{b['id']} p{pb} ({priority_label(pb)}); user priority is authoritative"
        )
    else:
        sa = float(a["system_calculated_priority"]["score"])
        sb = float(b["system_calculated_priority"]["score"])
        if sa != sb:
            fa = {f["factor"]: f for f in a["system_calculated_priority"]["factors"]}
            fb = {f["factor"]: f for f in b["system_calculated_priority"]["factors"]}
            deltas = []
            for name in sorted(set(fa) | set(fb)):
                ca = float(fa.get(name, {}).get("contribution", 0.0))
                cb = float(fb.get(name, {}).get("contribution", 0.0))
                if ca != cb:
                    deltas.append((abs(ca - cb), name, ca, cb, fa.get(name) or fb.get(name)))
            deltas.sort(reverse=True, key=lambda item: item[0])
            for _, name, ca, cb, meta in deltas[:4]:
                direction = "higher" if ca > cb else "lower"
                reasons.append(
                    f"factor {name}: {a['id']} contributes {ca:+g} vs {b['id']} "
                    f"{cb:+g} ({direction}) - {meta.get('explanation', '')}"
                )
            reasons.insert(
                0,
                f"same user priority p{pa}; system score {sa:g} outranks {sb:g}",
            )
        else:
            da = float(a.get("deadline_epoch") or 0.0)
            db = float(b.get("deadline_epoch") or 0.0)
            if da and db and da != db:
                reasons.append(
                    f"tie on user priority and system score; {a['id']} has the "
                    f"earlier explicit deadline ({iso_utc(da)} vs {iso_utc(db)})"
                )
            elif da and not db:
                reasons.append(
                    f"tie on user priority and system score; {a['id']} has an explicit "
                    f"deadline ({iso_utc(da)}) while {b['id']} has none"
                )
            elif db and not da:
                reasons.append(
                    f"tie on user priority and system score; {b['id']} has an explicit "
                    f"deadline ({iso_utc(db)}) while {a['id']} has none"
                )
            else:
                reasons.append(
                    "tie on user priority, system score and explicit deadline; "
                    "ordered deterministically by id"
                )
    if not reasons:
        reasons.append("tie on all factors; ordered deterministically by id")
    return {
        "above": a["id"],
        "below": b["id"],
        "reasons": reasons,
    }


def rank_items(
    items: Sequence[Mapping[str, Any]],
    *,
    now: float,
    available_minutes: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluate and rank candidates with explicit comparison explanations."""
    evaluated = [
        evaluate_item(item, now=now, available_minutes=available_minutes)
        for item in items
    ]
    evaluated.sort(
        key=lambda item: (
            int(item["user_priority"]["value"]),
            -float(item["system_calculated_priority"]["score"]),
            float(item.get("deadline_epoch") or 0.0)
            if float(item.get("deadline_epoch") or 0.0) > 0
            else float("inf"),
            item["id"],
        )
    )
    for index, item in enumerate(evaluated, start=1):
        item["rank"] = index
        item["total"] = len(evaluated)
    comparisons: List[Dict[str, Any]] = []
    for a, b in zip(evaluated, evaluated[1:]):
        comparisons.append(_adjacent_reason(a, b))
    for index, item in enumerate(evaluated):
        item["compared_with_previous"] = (
            None
            if index == 0
            else _adjacent_reason(evaluated[index - 1], item)
        )
        item["comparison_with_next"] = (
            None if index >= len(comparisons) else comparisons[index]
        )
    return {
        "deterministic": True,
        "llm_used": False,
        "ai_recommendation_used": False,
        "weights": dict(WEIGHTS),
        "available_minutes": float(available_minutes) if available_minutes is not None else None,
        "ranking_policy": (
            "Ordered first by user-defined priority (authoritative, 1 = highest), "
            "then by system-calculated score, then by earlier explicit deadline, "
            "then by id. System scores and recommendations never override the user."
        ),
        "items": evaluated,
        "comparisons": comparisons,
        "overrides_apply": True,
    }


__all__ = ["URGENCY_ORDER", "WEIGHTS", "evaluate_item", "rank_items"]
