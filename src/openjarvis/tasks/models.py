"""Shared task/action state vocabulary for verified actions.

The task lifecycle is deliberately small and truthful.  Execution success and
independent verification are separate fields, just as they are on the existing
``OperationReceipt``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class TaskState(str, Enum):
    REQUEST_RECEIVED = "REQUEST_RECEIVED"
    UNDERSTANDING = "UNDERSTANDING"
    PLAN_CREATED = "PLAN_CREATED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    APPROVED = "APPROVED"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TASK_TERMINAL_STATES = frozenset(
    {
        TaskState.COMPLETED,
        TaskState.PARTIALLY_COMPLETED,
        TaskState.FAILED,
        TaskState.CANCELLED,
    }
)

#: Cancellation is only safe once the task is actually running; terminal tasks
#: are already settled.
TASK_ACTIVE_STATES = frozenset({TaskState.EXECUTING, TaskState.VERIFYING})


class ActionStatus(str, Enum):
    PENDING = "PENDING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXECUTING = "EXECUTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"


ACTION_TERMINAL_STATES = frozenset(
    {
        ActionStatus.SUCCEEDED,
        ActionStatus.FAILED,
        ActionStatus.VERIFICATION_FAILED,
        ActionStatus.BLOCKED,
        ActionStatus.REJECTED,
        ActionStatus.CANCELLED,
    }
)

ACTION_RUNNABLE_STATES = frozenset(
    {ActionStatus.PENDING, ActionStatus.APPROVED}
)


@dataclass(frozen=True, slots=True)
class RiskAssessment:
    """Approval policy derived from the tool contract, never from the model."""

    level: str  # low | moderate | high
    consequential: bool
    requires_approval: bool
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "level": self.level,
            "consequential": self.consequential,
            "requires_approval": self.requires_approval,
            "reason": self.reason,
        }


__all__ = [
    "ACTION_RUNNABLE_STATES",
    "ACTION_TERMINAL_STATES",
    "ActionStatus",
    "RiskAssessment",
    "TASK_ACTIVE_STATES",
    "TASK_TERMINAL_STATES",
    "TaskState",
]
