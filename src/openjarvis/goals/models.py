"""Shared vocabulary, validation helpers and errors for Mission 14.

Mission 14 manages *goals*, *milestones*, *decomposition proposals*, *daily
execution plans*, *focus sessions* and *progress evidence*.  It coordinates
the existing Mission 11 (verified tasks), Mission 12 (context), Mission 13
(operations) and Mission 16 (memory trust) layers rather than duplicating
them: tasks stay in ``tasks.db``, context records stay in the fact store and
none of those stores are rewritten here.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

GOAL_LEVELS = ("long_term", "medium_term", "short_term")
DEFAULT_GOAL_LEVEL = "long_term"

GOAL_STATUS_ACTIVE = "active"
GOAL_STATUS_PAUSED = "paused"
GOAL_STATUS_COMPLETED = "completed"
GOAL_STATUS_ARCHIVED = "archived"
GOAL_STATUSES = (
    GOAL_STATUS_ACTIVE,
    GOAL_STATUS_PAUSED,
    GOAL_STATUS_COMPLETED,
    GOAL_STATUS_ARCHIVED,
)

MILESTONE_PENDING = "pending"
MILESTONE_COMPLETED = "completed"
MILESTONE_STATUSES = (MILESTONE_PENDING, MILESTONE_COMPLETED)

PROPOSAL_PROPOSED = "proposed"
PROPOSAL_ACCEPTED = "accepted"
PROPOSAL_REJECTED = "rejected"
PROPOSAL_STATUSES = (PROPOSAL_PROPOSED, PROPOSAL_ACCEPTED, PROPOSAL_REJECTED)

DECOMPOSITION_KIND = "goal_decomposition"

DAILY_PLAN_PROPOSED = "proposed"
DAILY_PLAN_ACCEPTED = "accepted"
DAILY_PLAN_STATUSES = (DAILY_PLAN_PROPOSED, DAILY_PLAN_ACCEPTED)

FOCUS_ACTIVE = "active"
FOCUS_COMPLETED = "completed"

PROGRESS_VERIFIED = "verified_progress"
PROGRESS_USER_REPORTED = "user_reported_progress"
PROGRESS_ESTIMATED = "estimated_progress"
PROGRESS_UNKNOWN = "unknown_progress"
PROGRESS_CLASSIFICATIONS = (
    PROGRESS_VERIFIED,
    PROGRESS_USER_REPORTED,
    PROGRESS_ESTIMATED,
    PROGRESS_UNKNOWN,
)

PRIORITY_MIN = 1
PRIORITY_MAX = 5
DEFAULT_PRIORITY = 3
PRIORITY_LABELS = {
    1: "highest",
    2: "high",
    3: "medium",
    4: "low",
    5: "lowest",
}

CLASSIFICATION_FACT = "verified_fact"
CLASSIFICATION_USER_REPORTED = "user_reported"
CLASSIFICATION_INFERENCE = "inference"
CLASSIFICATION_RECOMMENDATION = "recommendation"
CLASSIFICATION_UNKNOWN = "unknown"

_ISO_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GoalError(RuntimeError):
    """Base class for Mission 14 errors."""


class GoalValidationError(GoalError, ValueError):
    """An explicit goal/milestone/proposal/plan input is invalid."""


class GoalNotFoundError(GoalError, LookupError):
    """The requested goal does not exist."""


class MilestoneNotFoundError(GoalError, LookupError):
    """The requested milestone does not exist."""


class ProposalNotFoundError(GoalError, LookupError):
    """The requested proposal does not exist."""


class DailyPlanNotFoundError(GoalError, LookupError):
    """The requested daily plan does not exist."""


class FocusSessionError(GoalError):
    """A focus session operation is invalid (e.g. duplicate active session)."""


class EvidenceError(GoalError, ValueError):
    """Progress/milestone evidence is missing, unknown or not verified."""


def iso_utc(timestamp: Any) -> str:
    """Format an epoch timestamp as ISO-8601 UTC, or ``""`` for unknown."""
    try:
        value = float(timestamp or 0.0)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_datetime(value: Any) -> Optional[float]:
    """Parse an explicit ISO-8601 date/datetime into an epoch timestamp.

    ``None``/empty string means "not provided" and returns ``None``.  Invalid
    values raise :class:`GoalValidationError`; dates are never guessed or
    inferred.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number <= 0:
            return None
        return number
    text = str(value).strip()
    if not text:
        return None
    normalized = text
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        if _ISO_DATE_ONLY.match(normalized):
            parsed = datetime.strptime(normalized, "%Y-%m-%d").replace(
                tzinfo=timezone.utc
            )
        else:
            parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise GoalValidationError(
            f"Invalid ISO-8601 date/time {value!r}; use e.g. 2027-01-15 or "
            "2027-01-15T09:00:00Z"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).timestamp()


def normalize_key(text: Any) -> str:
    """Normalized text key used for duplicate detection."""
    return " ".join(str(text or "").lower().split())


def new_id(prefix: str, existing: Iterable[str] = ()) -> str:
    taken = set(existing)
    for _ in range(50):
        candidate = f"{prefix}_{uuid.uuid4().hex[:12]}"
        if candidate not in taken:
            return candidate
    return f"{prefix}_{uuid.uuid4().hex}"


def priority_label(priority: int) -> str:
    return PRIORITY_LABELS.get(int(priority), "medium")


def validate_priority(value: Any, *, field: str = "priority") -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise GoalValidationError(
            f"{field} must be an integer between {PRIORITY_MIN} and {PRIORITY_MAX} "
            f"(1 = highest); got {value!r}"
        ) from exc
    if number < PRIORITY_MIN or number > PRIORITY_MAX:
        raise GoalValidationError(
            f"{field} must be between {PRIORITY_MIN} and {PRIORITY_MAX} "
            f"(1 = highest); got {number}"
        )
    return number


def validate_level(value: Any) -> str:
    text = str(value or "").strip().lower().replace("-", "_")
    if text == "longterm":
        text = "long_term"
    if text in ("mediumterm", "mid_term", "midterm"):
        text = "medium_term"
    if text in ("shortterm", "near_term"):
        text = "short_term"
    if text not in GOAL_LEVELS:
        raise GoalValidationError(
            f"level must be one of {', '.join(GOAL_LEVELS)}; got {value!r}"
        )
    return text


def validate_estimated_minutes(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise GoalValidationError(
            f"estimated_minutes must be a positive number; got {value!r}"
        ) from exc
    if number <= 0:
        raise GoalValidationError(
            f"estimated_minutes must be a positive number; got {value!r}"
        )
    return number


__all__ = [
    "CLASSIFICATION_FACT",
    "CLASSIFICATION_INFERENCE",
    "CLASSIFICATION_RECOMMENDATION",
    "CLASSIFICATION_UNKNOWN",
    "CLASSIFICATION_USER_REPORTED",
    "DAILY_PLAN_ACCEPTED",
    "DAILY_PLAN_PROPOSED",
    "DAILY_PLAN_STATUSES",
    "DECOMPOSITION_KIND",
    "DEFAULT_GOAL_LEVEL",
    "DEFAULT_PRIORITY",
    "EvidenceError",
    "FOCUS_ACTIVE",
    "FOCUS_COMPLETED",
    "FocusSessionError",
    "GOAL_LEVELS",
    "GOAL_STATUSES",
    "GOAL_STATUS_ACTIVE",
    "GOAL_STATUS_ARCHIVED",
    "GOAL_STATUS_COMPLETED",
    "GOAL_STATUS_PAUSED",
    "GoalError",
    "GoalNotFoundError",
    "GoalValidationError",
    "MILESTONE_COMPLETED",
    "MILESTONE_PENDING",
    "MILESTONE_STATUSES",
    "MilestoneNotFoundError",
    "PRIORITY_LABELS",
    "PRIORITY_MAX",
    "PRIORITY_MIN",
    "PROGRESS_CLASSIFICATIONS",
    "PROGRESS_ESTIMATED",
    "PROGRESS_UNKNOWN",
    "PROGRESS_USER_REPORTED",
    "PROGRESS_VERIFIED",
    "PROPOSAL_ACCEPTED",
    "PROPOSAL_PROPOSED",
    "PROPOSAL_REJECTED",
    "PROPOSAL_STATUSES",
    "ProposalNotFoundError",
    "DailyPlanNotFoundError",
    "iso_utc",
    "new_id",
    "normalize_key",
    "parse_datetime",
    "priority_label",
    "validate_estimated_minutes",
    "validate_level",
    "validate_priority",
]
