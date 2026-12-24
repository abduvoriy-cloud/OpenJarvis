"""Plan creation and validation for the verified task workflow.

Planning is deterministic and proposal-only.  A supported goal is recognised
without an LLM; a structured plan may also be supplied as JSON.  Neither path
executes a tool.  Every action is validated against the live tool specification
and assigned a risk class from the tool contract and its arguments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any, Mapping, Sequence

from openjarvis.security.confirmation import confirmation_binding
from openjarvis.tasks.models import RiskAssessment

MAX_PLAN_ACTIONS = 32

#: Local, non-mutating operations.  These are safe to run without a task-level
#: approval, while still passing every gate in ``ToolExecutor``.
_LOW_RISK_TOOLS = frozenset(
    {
        "calculator",
        "think",
        "file_read",
        "workspace_list",
        "workspace_search",
        "workspace_read",
        "workspace_analyze",
        "reminder_list",
        "reminder_due",
        "retrieval",
        "knowledge_search",
        "git_status",
        "git_diff",
        "git_log",
    }
)

#: Read-only operations that leave the machine, or previews that write nothing.
#: They are flagged moderate but do not mutate state.
_MODERATE_READ_TOOLS = frozenset(
    {
        "web_search",
        "get_weather",
        "fx_macro_data",
    }
)


class PlanValidationError(ValueError):
    """A proposed plan is malformed, incomplete, or references an unknown tool."""


@dataclass(frozen=True, slots=True)
class PlannedAction:
    action_id: str
    tool: str
    arguments: dict[str, Any]
    description: str
    depends_on: tuple[str, ...]
    risk: RiskAssessment
    binding: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "tool": self.tool,
            "arguments": self.arguments,
            "description": self.description,
            "depends_on": list(self.depends_on),
            "risk": self.risk.to_dict(),
            "binding": self.binding,
        }


@dataclass(frozen=True, slots=True)
class TaskPlan:
    goal: str
    actions: tuple[PlannedAction, ...]
    planner: str
    plan_hash: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)
    context_refs: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    context_summary: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "planner": self.planner,
            "plan_hash": self.plan_hash,
            "notes": list(self.notes),
            "context_refs": [dict(ref) for ref in self.context_refs],
            "context_summary": list(self.context_summary),
            "actions": [action.to_dict() for action in self.actions],
        }


def context_evidence_for_plan(
    context: Any,
    goal: str,
    *,
    project: str = "",
    max_items: int = 5,
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Resolve authoritative context references for a task plan.

    ``context`` may be a ``ContextEngine`` (queried through its bounded
    authoritative retrieval), an already computed retrieval result, or a plain
    list of reference dicts.  Only authoritative, current records become plan
    references; non-authoritative records and conflicts are summarised by count
    so the plan never treats inference as fact.  Record text is not copied into
    the task plan - references carry ids, category, provenance and score only.
    """
    if context is None:
        return ((), ())
    result: Any = context
    try:
        if hasattr(context, "retrieve_for_request"):
            result = context.retrieve_for_request(
                goal, project=project, max_items=max_items
            )
        elif hasattr(context, "search"):
            result = context.search(
                goal,
                project=project,
                max_items=max_items,
                authoritative_only=True,
            )
    except Exception:  # noqa: BLE001 - context is advisory for planning
        return ((), ("context retrieval failed; planning continued without it",))
    items = getattr(result, "items", None)
    if items is None and isinstance(result, (list, tuple)):
        items = result
    if items is None:
        return ((), ())
    refs: list[dict[str, Any]] = []
    for item in list(items)[:max_items]:
        if isinstance(item, dict):
            rid = str(item.get("id") or item.get("record_id") or "")
            if not rid:
                continue
            authoritative = bool(item.get("authoritative", True))
            if not authoritative:
                continue
            ref = {
                "id": rid,
                "category": str(item.get("category") or ""),
                "provenance": str(item.get("provenance") or ""),
                "project": str(item.get("project") or project or ""),
                "score": round(float(item.get("score") or 0.0), 4),
            }
        else:
            rid = str(getattr(item, "record_id", "") or "")
            if not rid or not bool(getattr(item, "authoritative", False)):
                continue
            ref = {
                "id": rid,
                "category": str(getattr(item, "category", "") or ""),
                "provenance": str(getattr(item, "provenance", "") or ""),
                "project": str(getattr(item, "project", "") or project or ""),
                "score": round(float(getattr(item, "score", 0.0) or 0.0), 4),
            }
        refs.append(ref)
    summary: list[str] = []
    if refs:
        summary.append(
            f"context: {len(refs)} authoritative reference(s) attached "
            f"(ids: {', '.join(ref['id'] for ref in refs)})"
        )
    conflicts = getattr(result, "conflicts", None) or []
    if conflicts:
        summary.append(
            f"context: {len(conflicts)} conflict(s) detected and excluded from "
            "authoritative planning facts"
        )
    withheld = int(getattr(result, "withheld", 0) or 0)
    dropped_authority = int(getattr(result, "dropped_by_authority", 0) or 0)
    if withheld or dropped_authority:
        summary.append(
            f"context: {withheld + dropped_authority} non-authoritative or withheld "
            "record(s) not used as planning facts"
        )
    error = str(getattr(result, "error", "") or "")
    if error:
        summary.append(f"context retrieval error: {error}")
    return (tuple(refs), tuple(summary))


def assess_risk(tool: Any, arguments: Mapping[str, Any]) -> RiskAssessment:
    """Derive risk and approval policy from the tool contract and arguments.

    Unknown tools are consequential by default.  The existing confirmation flag
    is a floor: a task can require approval even when a tool forgot to declare
    it, and can never lower the risk of a tool that did declare it.
    """
    spec = tool.spec
    name = str(spec.name)
    args = arguments if isinstance(arguments, Mapping) else {}
    declares_confirmation = bool(spec.requires_confirmation)

    if declares_confirmation:
        return RiskAssessment(
            level="high",
            consequential=True,
            requires_approval=True,
            reason="tool declares requires_confirmation",
        )

    if name in {"file_write", "apply_patch"} and args.get("dry_run") is True:
        return RiskAssessment(
            level="moderate",
            consequential=False,
            requires_approval=False,
            reason="dry-run preview writes nothing",
        )

    if name == "http_request":
        method = str(args.get("method", "GET") or "GET").upper()
        if method in {"GET", "HEAD", "OPTIONS"}:
            return RiskAssessment(
                level="moderate",
                consequential=False,
                requires_approval=False,
                reason=f"read-only HTTP method {method}",
            )
        return RiskAssessment(
            level="high",
            consequential=True,
            requires_approval=True,
            reason=f"state-changing HTTP method {method}",
        )

    if name in _LOW_RISK_TOOLS:
        return RiskAssessment(
            level="low",
            consequential=False,
            requires_approval=False,
            reason="local read-only / computation tool",
        )

    if name in _MODERATE_READ_TOOLS:
        return RiskAssessment(
            level="moderate",
            consequential=False,
            requires_approval=False,
            reason="read-only external lookup",
        )

    return RiskAssessment(
        level="high",
        consequential=True,
        requires_approval=True,
        reason=(
            "state-changing, external-effect or unclassified tool requires "
            "explicit approval"
        ),
    )


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _infer_actions(goal: str) -> list[dict[str, Any]]:
    raw = str(goal or "").strip()
    if not raw:
        return []
    # Keep line breaks in explicit file content while still tolerating the
    # single-line whitespace used by the other deterministic intents.
    raw_probe = re.sub(r"^(?:jarvis[,:\s]+)", "", raw, flags=re.IGNORECASE)
    raw_probe = re.sub(r"^please\s+", "", raw_probe, flags=re.IGNORECASE)
    text = " ".join(raw.split())
    probe = re.sub(r"^(?:jarvis[,:\s]+)", "", text, flags=re.IGNORECASE)
    probe = re.sub(r"^please\s+", "", probe, flags=re.IGNORECASE)

    calc = re.match(r"^(?:calculate|calc|compute)\s+(.+)$", probe, re.IGNORECASE)
    if calc:
        return [
            {
                "id": "a1",
                "tool": "calculator",
                "description": "Calculate the requested expression",
                "arguments": {"expression": calc.group(1).strip()},
            }
        ]

    write = re.match(
        r"^write\s+(?P<path>.+?)\s+with\s+content\s*[:=]\s*(?P<content>.*)$",
        raw_probe,
        re.IGNORECASE | re.DOTALL,
    )
    if write:
        return [
            {
                "id": "a1",
                "tool": "file_write",
                "description": f"Write {write.group('content').strip()[:80]!r} to the requested file",
                "arguments": {
                    "path": _strip_quotes(write.group("path")),
                    "content": write.group("content"),
                    "create_dirs": True,
                },
            }
        ]

    read = re.match(
        r"^(?:read|show)\s+(?:file\s+)?(.+)$", raw_probe.strip(), re.IGNORECASE
    )
    if read:
        return [
            {
                "id": "a1",
                "tool": "file_read",
                "description": "Read the requested file",
                "arguments": {"path": _strip_quotes(read.group(1))},
            }
        ]

    remind = re.match(
        r"^remind\s+me(?:\s+to)?\s+(?P<text>.+?)\s+"
        r"(?P<when>in\s+.+|tomorrow(?:\s+.+)?|at\s+.+|on\s+.+)$",
        probe,
        re.IGNORECASE,
    )
    if remind:
        return [
            {
                "id": "a1",
                "tool": "reminder_create",
                "description": "Create the requested local reminder",
                "arguments": {
                    "text": _strip_quotes(remind.group("text")),
                    "when": remind.group("when").strip(),
                },
            }
        ]
    return []


def _validate_value(value: Any, schema: Mapping[str, Any], label: str) -> None:
    expected = schema.get("type")
    if not expected:
        return
    types = expected if isinstance(expected, list) else [expected]
    checks = {
        "string": lambda v: isinstance(v, str),
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "boolean": lambda v: isinstance(v, bool),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "null": lambda v: v is None,
    }
    if not any(checks.get(str(kind), lambda _v: True)(value) for kind in types):
        raise PlanValidationError(
            f"{label} must be of type {expected!r}, got {type(value).__name__}"
        )


def _validate_arguments(tool: Any, arguments: Any, action_id: str) -> dict[str, Any]:
    if not isinstance(arguments, Mapping):
        raise PlanValidationError(f"action {action_id}: arguments must be a JSON object")
    try:
        clean = json.loads(json.dumps(dict(arguments), ensure_ascii=False))
    except (TypeError, ValueError) as exc:
        raise PlanValidationError(
            f"action {action_id}: arguments are not JSON-serialisable: {exc}"
        ) from exc
    schema = tool.spec.parameters if isinstance(tool.spec.parameters, Mapping) else {}
    properties = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
    required = schema.get("required") if isinstance(schema.get("required"), Sequence) else []
    for key in required:
        if isinstance(key, str) and key not in clean:
            raise PlanValidationError(
                f"action {action_id}: tool {tool.spec.name!r} requires argument {key!r}"
            )
    for key, value in clean.items():
        prop = properties.get(key)
        if isinstance(prop, Mapping):
            _validate_value(value, prop, f"action {action_id} argument {key!r}")
    return clean


def _check_cycles(dependencies: Mapping[str, tuple[str, ...]]) -> None:
    state: dict[str, int] = {}

    def visit(node: str, trail: list[str]) -> None:
        mark = state.get(node, 0)
        if mark == 1:
            cycle = " -> ".join([*trail, node])
            raise PlanValidationError(f"plan dependencies contain a cycle: {cycle}")
        if mark == 2:
            return
        state[node] = 1
        for dep in dependencies.get(node, ()):
            visit(dep, [*trail, node])
        state[node] = 2

    for node in dependencies:
        visit(node, [])


def _plan_hash(goal: str, actions: Sequence[PlannedAction]) -> str:
    payload = {
        "goal": goal,
        "actions": [
            {
                "action_id": action.action_id,
                "tool": action.tool,
                "arguments": action.arguments,
                "depends_on": list(action.depends_on),
            }
            for action in actions
        ],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class TaskPlanner:
    """Turn a goal or explicit plan into validated, immutable actions."""

    def plan(
        self,
        goal: str,
        *,
        plan_data: Any = None,
        tools: Mapping[str, Any] | None = None,
        project: str = "",
        context: Any = None,
    ) -> TaskPlan:
        tool_map = dict(tools or {})
        goal_text = str(goal or "").strip()
        if plan_data is None:
            proposals = _infer_actions(goal_text)
            planner_name = "deterministic_intent"
            if not proposals:
                raise PlanValidationError(
                    "This goal is not a built-in deterministic command. Provide an "
                    "explicit JSON plan with --plan, or use one of: "
                    "'calculate <expression>', 'read <path>', "
                    "'write <path> with content: <text>', "
                    "'remind me to <text> in <time>'."
                )
        else:
            planner_name = "structured_plan"
            if isinstance(plan_data, Mapping):
                proposals = plan_data.get("actions")
                if not goal_text:
                    goal_text = str(plan_data.get("goal") or "").strip()
            else:
                proposals = plan_data
            if not isinstance(proposals, Sequence) or isinstance(proposals, (str, bytes)):
                raise PlanValidationError("plan must contain an 'actions' list")
            proposals = list(proposals)

        if not proposals:
            raise PlanValidationError("plan must contain at least one action")
        if len(proposals) > MAX_PLAN_ACTIONS:
            raise PlanValidationError(
                f"plan has {len(proposals)} actions; the limit is {MAX_PLAN_ACTIONS}"
            )
        if not goal_text:
            raise PlanValidationError("goal must not be empty")

        actions: list[PlannedAction] = []
        seen_ids: set[str] = set()
        for index, raw in enumerate(proposals, start=1):
            if not isinstance(raw, Mapping):
                raise PlanValidationError(f"action {index} must be an object")
            action_id = str(raw.get("action_id") or raw.get("id") or f"a{index}").strip()
            if not action_id:
                raise PlanValidationError(f"action {index} has an empty id")
            if len(action_id) > 64:
                raise PlanValidationError(f"action id {action_id!r} is too long")
            if action_id in seen_ids:
                raise PlanValidationError(f"duplicate action id: {action_id}")
            seen_ids.add(action_id)

            tool_name = str(raw.get("tool") or "").strip()
            if not tool_name:
                raise PlanValidationError(f"action {action_id}: missing tool name")
            if tool_name not in tool_map:
                available = ", ".join(sorted(tool_map)) or "(none)"
                raise PlanValidationError(
                    f"action {action_id}: tool {tool_name!r} is not available "
                    f"(available: {available})"
                )
            tool = tool_map[tool_name]
            arguments_raw = raw.get("arguments", raw.get("args", {}))
            arguments = _validate_arguments(tool, arguments_raw, action_id)

            deps_raw = raw.get("depends_on", raw.get("dependencies", []))
            if deps_raw is None:
                deps_raw = []
            if isinstance(deps_raw, str) or not isinstance(deps_raw, Sequence):
                raise PlanValidationError(
                    f"action {action_id}: depends_on must be a list of action ids"
                )
            deps = tuple(dict.fromkeys(str(dep).strip() for dep in deps_raw if str(dep).strip()))
            for dep in deps:
                if dep == action_id:
                    raise PlanValidationError(
                        f"action {action_id}: cannot depend on itself"
                    )

            description = str(
                raw.get("description")
                or f"{tool_name}: {tool.spec.description}"
            ).strip()[:500]
            risk = assess_risk(tool, arguments)
            actions.append(
                PlannedAction(
                    action_id=action_id,
                    tool=tool_name,
                    arguments=arguments,
                    description=description,
                    depends_on=deps,
                    risk=risk,
                    binding=confirmation_binding(tool_name, arguments),
                )
            )

        known = {action.action_id for action in actions}
        for action in actions:
            unknown = [dep for dep in action.depends_on if dep not in known]
            if unknown:
                raise PlanValidationError(
                    f"action {action.action_id}: unknown dependencies: {', '.join(unknown)}"
                )
        _check_cycles({action.action_id: action.depends_on for action in actions})
        context_refs, context_summary = context_evidence_for_plan(
            context, goal_text, project=project
        )
        return TaskPlan(
            goal=goal_text,
            actions=tuple(actions),
            planner=planner_name,
            plan_hash=_plan_hash(goal_text, actions),
            context_refs=context_refs,
            context_summary=context_summary,
        )


__all__ = [
    "MAX_PLAN_ACTIONS",
    "PlanValidationError",
    "PlannedAction",
    "TaskPlan",
    "TaskPlanner",
    "assess_risk",
    "context_evidence_for_plan",
]
