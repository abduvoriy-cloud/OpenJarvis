"""Mission 15 Project Sight: typed models for grounded computer control.

The vocabulary here is deliberately separate from Mission 9's computer-task
state machine.  Mission 15 plans use the nine Project Sight states
(``PLANNED`` ... ``BLOCKED``) and every executed step carries its own action
record, grounding, precondition, result, post-condition, verification and
failure reason.  Persisted payloads contain no typed input values, OCR text or
screenshots; only lengths, digests, labels and counts are written to receipts.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping


class PlanStatus(str, Enum):
    PLANNED = "PLANNED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    EXECUTING = "EXECUTING"
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    BLOCKED = "BLOCKED"


class ActionStatus(str, Enum):
    PLANNED = "PLANNED"
    EXECUTING = "EXECUTING"
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    BLOCKED = "BLOCKED"


class SafetyLevel(int, Enum):
    OBSERVE = 0
    LOW_RISK = 1
    CONFIRMATION_REQUIRED = 2
    BLOCKED = 3


PLAN_TERMINAL_STATUSES = frozenset(
    {
        PlanStatus.VERIFIED,
        PlanStatus.UNVERIFIED,
        PlanStatus.FAILED,
        PlanStatus.CANCELLED,
        PlanStatus.BLOCKED,
    }
)
PLAN_RUNNABLE_STATUSES = frozenset({PlanStatus.PLANNED, PlanStatus.APPROVED})

#: Primitive types supported by the Mission 15 planner/executor.
PRIMITIVES = frozenset(
    {
        "observe",
        "windows",
        "inspect",
        "focus_app",
        "click",
        "double_click",
        "scroll",
        "type_text",
        "keyboard_shortcut",
        "navigate_menu",
        "open_app",
        "wait_for_change",
        "manage_window",
        "file_write",
        "file_read",
        "file_list",
        "file_search",
        "open_file",
        "reveal_path",
        "terminal_run",
        "vision_locate",
        "browser_open",
        "browser_read",
        "browser_click",
        "browser_type",
    }
)


class ComputerError(RuntimeError):
    """Base error for Project Sight."""


class ComputerAccessDisabled(ComputerError):
    """Desktop access is deny-by-default and ``[tools.desktop].enabled`` is off."""


class ComputerPlanError(ComputerError):
    """A proposed plan is malformed or cannot be grounded."""


class ComputerStateError(ComputerError):
    """A lifecycle transition was requested from an illegal state."""


def now_ts() -> float:
    return round(time.time(), 3)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, limit: int = 2000) -> str:
    return str(value if value is not None else "")[:limit]


def redact_params(params: Any) -> dict[str, Any]:
    """Return an audit-safe copy of step parameters.

    Text to be typed is never copied: only its length and SHA-256 digest are
    kept.  Target labels longer than 300 chars are truncated.
    """
    if not isinstance(params, Mapping):
        return {}
    out: dict[str, Any] = {}
    for key, value in params.items():
        name = str(key)
        lowered = name.lower()
        if lowered in {
            "text",
            "value",
            "input_text",
            "typed_text",
            "content",
            "command",
        }:
            text = str(value or "")
            out["text_length"] = len(text)
            out["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
            continue
        if any(part in lowered for part in ("password", "secret", "token", "api_key")):
            out[name] = "[redacted]"
            continue
        if lowered in {"x", "y", "notches", "width", "height", "seconds"}:
            out[name] = value
            continue
        if isinstance(value, (bool, int, float)) or value is None:
            out[name] = value
        elif isinstance(value, str):
            out[name] = value[:300]
        elif isinstance(value, (list, tuple)):
            out[name] = [_text(item, 120) for item in list(value)[:32]]
        elif isinstance(value, Mapping):
            out[name] = redact_params(value)
        else:
            out[name] = _text(value, 120)
    return out


_TEXT_PARAM_KEYS = frozenset(
    {"text", "value", "input_text", "typed_text", "content", "command"}
)
#: Inputs that are not typed into UIA controls but must never appear in receipts.
_CONTENT_PARAM_KEYS = frozenset({"content"})
_COMMAND_PARAM_KEYS = frozenset({"command"})


def redact_step_params(params: Any, *, keep_text: bool = False) -> dict[str, Any]:
    """Redact params, optionally preserving ordinary text for execution."""
    if not isinstance(params, Mapping):
        return {}
    if not keep_text:
        return redact_params(params)
    out: dict[str, Any] = {}
    for key, value in params.items():
        if str(key).lower() in _TEXT_PARAM_KEYS:
            out[str(key)] = str(value if value is not None else "")[:2000]
        elif isinstance(value, Mapping):
            out[str(key)] = redact_step_params(value, keep_text=True)
        elif isinstance(value, (list, tuple)):
            out[str(key)] = list(value)[:32]
        else:
            out[str(key)] = value
    return out


def typed_text_values(params: Any) -> list[str]:
    """Return ordinary input text values contained in a params mapping."""
    values: list[str] = []
    if not isinstance(params, Mapping):
        return values
    for key, value in params.items():
        if str(key).lower() in _TEXT_PARAM_KEYS:
            text = str(value if value is not None else "")
            if text:
                values.append(text)
        elif isinstance(value, Mapping):
            values.extend(typed_text_values(value))
    return values


def redact_text_occurrences(text: Any, secret_values: list[str]) -> str:
    """Remove known typed input values from human-readable labels/output."""
    out = str(text if text is not None else "")
    for value in sorted({v for v in secret_values if v}, key=len, reverse=True):
        if value and value in out:
            out = out.replace(value, "[redacted-text]")
    return out


@dataclass
class PlanStep:
    index: int
    action_id: str
    type: str
    target: Any
    params: dict[str, Any]
    description: str = ""
    safety_level: int = int(SafetyLevel.LOW_RISK)
    requires_approval: bool = False
    blocked_reason: str = ""
    safety_reason: str = ""
    grounding: dict[str, Any] = field(default_factory=dict)
    preconditions: list[str] = field(default_factory=list)
    postconditions: list[str] = field(default_factory=list)
    binding: str = ""
    # Private retention flag: only the persisted plan keeps ordinary input text
    # so a separately approved plan can run later. Receipts always drop it.
    keep_text_in_plan: bool = True

    def binding_payload(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "action_id": self.action_id,
            "type": self.type,
            "target": self.target,
            "params": self.params,
            "description": self.description,
        }

    def ensure_binding(self) -> str:
        if not self.binding:
            self.binding = digest(self.binding_payload())[:32]
        return self.binding

    def to_public_dict(self, *, include_text: bool = False) -> dict[str, Any]:
        params = redact_step_params(self.params, keep_text=include_text)
        description = self.description
        target = self.target
        if not include_text:
            secrets = typed_text_values(self.params)
            description = redact_text_occurrences(description, secrets)
            if isinstance(target, str):
                target = redact_text_occurrences(target, secrets)
        return {
            "index": self.index,
            "action_id": self.action_id,
            "type": self.type,
            "target": target,
            "params": params,
            "description": description,
            "safety_level": int(self.safety_level),
            "requires_approval": bool(self.requires_approval),
            "blocked_reason": self.blocked_reason,
            "safety_reason": self.safety_reason,
            "grounding": dict(self.grounding),
            "preconditions": list(self.preconditions),
            "postconditions": list(self.postconditions),
            "binding": self.ensure_binding(),
        }

    def to_storage_dict(self) -> dict[str, Any]:
        data = self.to_public_dict(include_text=True)
        return data

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "PlanStep":
        return cls(
            index=int(raw.get("index") or 0),
            action_id=str(raw.get("action_id") or ""),
            type=str(raw.get("type") or ""),
            target=raw.get("target"),
            params=dict(raw.get("params") or {}),
            description=str(raw.get("description") or ""),
            safety_level=int(raw.get("safety_level") or 0),
            requires_approval=bool(raw.get("requires_approval")),
            blocked_reason=str(raw.get("blocked_reason") or ""),
            safety_reason=str(raw.get("safety_reason") or ""),
            grounding=dict(raw.get("grounding") or {}),
            preconditions=list(raw.get("preconditions") or []),
            postconditions=list(raw.get("postconditions") or []),
            binding=str(raw.get("binding") or ""),
        )


@dataclass
class Approval:
    approval_id: str
    scope: str
    approver: str
    reason: str
    approved_at: float
    binding: str
    plan_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "scope": self.scope,
            "approver": self.approver,
            "reason": self.reason,
            "approved_at": self.approved_at,
            "binding": self.binding,
            "plan_hash": self.plan_hash,
        }


@dataclass
class ComputerPlan:
    plan_id: str
    goal: str
    steps: list[PlanStep]
    source: str = "structured_plan"
    planner: str = "mission15_deterministic"
    project: str = ""
    status: str = PlanStatus.PLANNED.value
    created_at: float = field(default_factory=now_ts)
    updated_at: float = field(default_factory=now_ts)
    plan_hash: str = ""
    notes: list[str] = field(default_factory=list)
    context_refs: list[dict[str, Any]] = field(default_factory=list)
    context_summary: list[str] = field(default_factory=list)
    approval: dict[str, Any] | None = None
    task_id: str = ""
    source_task_id: str = ""
    last_run_id: str = ""
    last_receipt_id: str = ""
    failure_reason: str = ""
    schema: str = "openjarvis.computer.plan.v1"

    def compute_hash(self) -> str:
        payload = {
            "goal": self.goal,
            "project": self.project,
            "steps": [step.binding_payload() for step in self.steps],
        }
        return digest(payload)

    def ensure_hash(self) -> str:
        if not self.plan_hash:
            self.plan_hash = self.compute_hash()
        return self.plan_hash

    @property
    def max_safety_level(self) -> int:
        return max((int(step.safety_level) for step in self.steps), default=0)

    @property
    def requires_approval(self) -> bool:
        return any(bool(step.requires_approval) for step in self.steps)

    @property
    def blocked_reasons(self) -> list[str]:
        return [
            f"{step.action_id}: {step.blocked_reason or step.safety_reason}"
            for step in self.steps
            if int(step.safety_level) >= int(SafetyLevel.BLOCKED)
        ]

    def to_dict(self, *, include_text: bool = False) -> dict[str, Any]:
        goal = self.goal
        if not include_text:
            secrets: list[str] = []
            for step in self.steps:
                secrets.extend(typed_text_values(step.params))
            goal = redact_text_occurrences(goal, secrets)
        return {
            "schema": self.schema,
            "plan_id": self.plan_id,
            "goal": goal,
            "project": self.project,
            "source": self.source,
            "planner": self.planner,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "plan_hash": self.ensure_hash(),
            "max_safety_level": self.max_safety_level,
            "requires_approval": self.requires_approval,
            "blocked_reasons": self.blocked_reasons,
            "notes": list(self.notes),
            "context_refs": list(self.context_refs),
            "context_summary": list(self.context_summary),
            "approval": dict(self.approval) if self.approval else None,
            "task_id": self.task_id,
            "source_task_id": self.source_task_id,
            "last_run_id": self.last_run_id,
            "last_receipt_id": self.last_receipt_id,
            "failure_reason": self.failure_reason,
            "steps": [
                step.to_public_dict(include_text=include_text) for step in self.steps
            ],
        }

    def to_storage_dict(self) -> dict[str, Any]:
        payload = self.to_dict(include_text=True)
        payload["steps"] = [step.to_storage_dict() for step in self.steps]
        return payload

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ComputerPlan":
        steps = [
            PlanStep.from_dict(item)
            for item in raw.get("steps") or []
            if isinstance(item, Mapping)
        ]
        plan = cls(
            plan_id=str(raw.get("plan_id") or ""),
            goal=str(raw.get("goal") or ""),
            steps=steps,
            source=str(raw.get("source") or "structured_plan"),
            planner=str(raw.get("planner") or "mission15_deterministic"),
            project=str(raw.get("project") or ""),
            status=str(raw.get("status") or PlanStatus.PLANNED.value),
            created_at=float(raw.get("created_at") or 0.0),
            updated_at=float(raw.get("updated_at") or 0.0),
            plan_hash=str(raw.get("plan_hash") or ""),
            notes=[str(item) for item in raw.get("notes") or []],
            context_refs=[
                dict(item)
                for item in raw.get("context_refs") or []
                if isinstance(item, Mapping)
            ],
            context_summary=[str(item) for item in raw.get("context_summary") or []],
            approval=dict(raw["approval"])
            if isinstance(raw.get("approval"), Mapping)
            else None,
            task_id=str(raw.get("task_id") or ""),
            source_task_id=str(raw.get("source_task_id") or ""),
            last_run_id=str(raw.get("last_run_id") or ""),
            last_receipt_id=str(raw.get("last_receipt_id") or ""),
            failure_reason=str(raw.get("failure_reason") or ""),
            schema=str(raw.get("schema") or "openjarvis.computer.plan.v1"),
        )
        return plan


@dataclass
class ActionRecord:
    """One executed or skipped action, with its required evidence fields."""

    action_id: str
    index: int
    type: str
    target: Any
    status: str
    grounding: dict[str, Any] = field(default_factory=dict)
    preconditions: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] = field(default_factory=dict)
    postconditions: list[dict[str, Any]] = field(default_factory=list)
    verification: dict[str, Any] = field(default_factory=dict)
    timestamps: dict[str, Any] = field(default_factory=dict)
    failure_reason: str = ""
    safety_level: int = 0
    requires_approval: bool = False
    approval: dict[str, Any] | None = None
    simulated: bool = False
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "index": self.index,
            "type": self.type,
            "target": self.target,
            "description": self.description,
            "safety_level": self.safety_level,
            "requires_approval": self.requires_approval,
            "approval": dict(self.approval) if self.approval else None,
            "status": self.status,
            "grounding": dict(self.grounding),
            "preconditions": list(self.preconditions),
            "result": dict(self.result),
            "postconditions": list(self.postconditions),
            "verification": dict(self.verification),
            "timestamp": self.timestamps.get("started_at", 0.0),
            "timestamps": dict(self.timestamps),
            "failure_reason": self.failure_reason,
            "simulated": bool(self.simulated),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ActionRecord":
        return cls(
            action_id=str(raw.get("action_id") or ""),
            index=int(raw.get("index") or 0),
            type=str(raw.get("type") or ""),
            target=raw.get("target"),
            status=str(raw.get("status") or ActionStatus.FAILED.value),
            grounding=dict(raw.get("grounding") or {}),
            preconditions=list(raw.get("preconditions") or []),
            result=dict(raw.get("result") or {}),
            postconditions=list(raw.get("postconditions") or []),
            verification=dict(raw.get("verification") or {}),
            timestamps=dict(raw.get("timestamps") or {}),
            failure_reason=str(raw.get("failure_reason") or ""),
            safety_level=int(raw.get("safety_level") or 0),
            requires_approval=bool(raw.get("requires_approval")),
            approval=dict(raw["approval"])
            if isinstance(raw.get("approval"), Mapping)
            else None,
            simulated=bool(raw.get("simulated")),
            description=str(raw.get("description") or ""),
        )


@dataclass
class Receipt:
    """Execution receipt for one run of a plan."""

    receipt_id: str
    run_id: str
    plan_id: str
    goal: str
    status: str
    actions: list[ActionRecord] = field(default_factory=list)
    started_at: float = field(default_factory=now_ts)
    completed_at: float = 0.0
    plan_hash: str = ""
    project: str = ""
    task_id: str = ""
    backend: dict[str, Any] = field(default_factory=dict)
    timings_ms: dict[str, Any] = field(default_factory=dict)
    final_observation: dict[str, Any] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)
    failure_reason: str = ""
    limitations: list[str] = field(default_factory=list)
    cancellation: dict[str, Any] | None = None
    resumed_from: str = ""
    schema: str = "openjarvis.computer.receipt.v1"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "receipt_id": self.receipt_id,
            "run_id": self.run_id,
            "plan_id": self.plan_id,
            "goal": self.goal,
            "project": self.project,
            "task_id": self.task_id,
            "plan_hash": self.plan_hash,
            "status": self.status,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "backend": dict(self.backend),
            "timings_ms": dict(self.timings_ms),
            "actions": [action.to_dict() for action in self.actions],
            "final_observation": dict(self.final_observation),
            "summary": dict(self.summary),
            "failure_reason": self.failure_reason,
            "limitations": list(self.limitations),
            "cancellation": dict(self.cancellation) if self.cancellation else None,
            "resumed_from": self.resumed_from,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Receipt":
        return cls(
            receipt_id=str(raw.get("receipt_id") or ""),
            run_id=str(raw.get("run_id") or ""),
            plan_id=str(raw.get("plan_id") or ""),
            goal=str(raw.get("goal") or ""),
            status=str(raw.get("status") or PlanStatus.FAILED.value),
            actions=[
                ActionRecord.from_dict(item)
                for item in raw.get("actions") or []
                if isinstance(item, Mapping)
            ],
            started_at=float(raw.get("started_at") or 0.0),
            completed_at=float(raw.get("completed_at") or 0.0),
            plan_hash=str(raw.get("plan_hash") or ""),
            project=str(raw.get("project") or ""),
            task_id=str(raw.get("task_id") or ""),
            backend=dict(raw.get("backend") or {}),
            timings_ms=dict(raw.get("timings_ms") or {}),
            final_observation=dict(raw.get("final_observation") or {}),
            summary=dict(raw.get("summary") or {}),
            failure_reason=str(raw.get("failure_reason") or ""),
            limitations=[str(item) for item in raw.get("limitations") or []],
            cancellation=dict(raw["cancellation"])
            if isinstance(raw.get("cancellation"), Mapping)
            else None,
            resumed_from=str(raw.get("resumed_from") or ""),
            schema=str(raw.get("schema") or "openjarvis.computer.receipt.v1"),
        )


__all__ = [
    "ActionRecord",
    "ActionStatus",
    "Approval",
    "ComputerAccessDisabled",
    "ComputerError",
    "ComputerPlan",
    "ComputerPlanError",
    "ComputerStateError",
    "PLAN_RUNNABLE_STATUSES",
    "PLAN_TERMINAL_STATUSES",
    "PRIMITIVES",
    "PlanStatus",
    "PlanStep",
    "Receipt",
    "SafetyLevel",
    "canonical_json",
    "digest",
    "new_id",
    "now_ts",
    "redact_params",
    "redact_step_params",
    "redact_text_occurrences",
    "typed_text_values",
]
