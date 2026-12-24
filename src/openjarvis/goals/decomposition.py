"""Deterministic goal decomposition and proposal validation.

Decomposition is proposal-only: this module never mutates a goal, never
creates a Mission 11 task on its own and never fabricates deadlines.  It turns
either a user-supplied outline or a small deterministic template into a
structured ``milestones -> tasks`` payload and validates every part of it so
that an invalid plan cannot be accepted silently.

Validation guarantees:

* every milestone/task is attached to a real goal (checked by the service);
* tasks have a clear, non-empty description;
* task-level and action-level dependencies exist, are not self-references and
  contain no cycles;
* deadlines exist only when explicitly supplied and must be valid ISO dates;
* duplicate tasks/milestones are flagged;
* unrealistic or contradictory plans are flagged.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from openjarvis.goals.models import (
    GoalValidationError,
    iso_utc,
    normalize_key,
    parse_datetime,
    validate_estimated_minutes,
)

MAX_PROPOSAL_TASKS = 40
WARN_PROPOSAL_TASKS = 20
MAX_ACTIONS_PER_TASK = 32


def _issue(code: str, message: str, path: str = "") -> Dict[str, str]:
    return {"code": code, "message": message, "path": path}


def deterministic_outline(goal: Mapping[str, Any]) -> Dict[str, Any]:
    """Build a neutral, review-required outline derived from the goal title.

    The template invents no dates, no motivations and no executable actions:
    it only proposes review checkpoints and one suggested (non-executable)
    task per checkpoint.  Every generated entry carries
    ``requires_review: True``.
    """
    title = str(goal.get("title") or "").strip()
    short = title[:120]
    return {
        "source": "deterministic_template",
        "needs_review": True,
        "milestones": [
            {
                "title": f"Clarify success criteria for: {short}",
                "description": (
                    f"Define what a successful outcome looks like for goal "
                    f"'{title}'. No target date is assumed."
                ),
                "requires_review": True,
                "tasks": [
                    {
                        "title": "Define measurable success criteria",
                        "description": (
                            f"Write down measurable success criteria for goal "
                            f"'{title}'."
                        ),
                        "requires_review": True,
                    }
                ],
            },
            {
                "title": f"Complete the core work for: {short}",
                "description": (
                    f"Identify and execute the concrete work required to make "
                    f"progress on goal '{title}'."
                ),
                "requires_review": True,
                "tasks": [
                    {
                        "title": "Identify and complete the next concrete step",
                        "description": (
                            f"Identify the next concrete executable step toward "
                            f"goal '{title}' and prepare it as a Mission 11 draft."
                        ),
                        "requires_review": True,
                    }
                ],
            },
            {
                "title": f"Verify the outcome of: {short}",
                "description": (
                    f"Collect completion evidence and confirm whether goal "
                    f"'{title}' has been achieved."
                ),
                "requires_review": True,
                "tasks": [
                    {
                        "title": "Collect evidence and review progress",
                        "description": (
                            f"Collect verified completion evidence and review "
                            f"progress for goal '{title}'."
                        ),
                        "requires_review": True,
                    }
                ],
            },
        ],
    }


def _cycle_nodes(graph: Mapping[str, Sequence[str]]) -> List[List[str]]:
    """Return dependency cycles (each as a node list) in *graph*."""
    state: Dict[str, int] = {}
    stack: List[str] = []
    cycles: List[List[str]] = []

    def visit(node: str) -> None:
        mark = state.get(node, 0)
        if mark == 1:
            if node in stack:
                cycles.append(stack[stack.index(node):] + [node])
            return
        if mark == 2:
            return
        state[node] = 1
        stack.append(node)
        for dep in graph.get(node, ()):
            visit(dep)
        stack.pop()
        state[node] = 2

    for node in graph:
        visit(node)
    return cycles


def _normalize_plan_actions(
    task_key: str,
    plan: Any,
    known_tools: Optional[Set[str]],
    errors: List[Dict[str, str]],
    warnings: List[Dict[str, str]],
) -> Optional[Dict[str, Any]]:
    if plan is None:
        return None
    if not isinstance(plan, Mapping):
        errors.append(
            _issue(
                "invalid_plan",
                f"task {task_key}: plan must be a JSON object with an 'actions' list",
                task_key,
            )
        )
        return None
    raw_actions = plan.get("actions")
    if not isinstance(raw_actions, list) or not raw_actions:
        errors.append(
            _issue(
                "invalid_plan",
                f"task {task_key}: plan must contain at least one action",
                task_key,
            )
        )
        return None
    if len(raw_actions) > MAX_ACTIONS_PER_TASK:
        errors.append(
            _issue(
                "unrealistic_plan",
                f"task {task_key}: plan has {len(raw_actions)} actions, more than "
                f"the supported maximum of {MAX_ACTIONS_PER_TASK}",
                task_key,
            )
        )
    normalized_actions: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    graph: Dict[str, List[str]] = {}
    for index, raw in enumerate(raw_actions):
        if not isinstance(raw, Mapping):
            errors.append(
                _issue(
                    "invalid_plan",
                    f"task {task_key}: action {index} must be an object",
                    f"{task_key}.actions[{index}]",
                )
            )
            continue
        action_id = str(raw.get("action_id") or raw.get("id") or f"a{index}").strip()
        if not action_id:
            errors.append(
                _issue(
                    "invalid_plan",
                    f"task {task_key}: action {index} has an empty id",
                    f"{task_key}.actions[{index}]",
                )
            )
            continue
        if action_id in seen_ids:
            errors.append(
                _issue(
                    "duplicate_action_id",
                    f"task {task_key}: duplicate action id {action_id!r}",
                    f"{task_key}.actions[{index}]",
                )
            )
            continue
        seen_ids.add(action_id)
        tool = str(raw.get("tool") or "").strip()
        if not tool:
            errors.append(
                _issue(
                    "invalid_plan",
                    f"task {task_key}: action {action_id!r} is missing a tool",
                    f"{task_key}.actions[{index}]",
                )
            )
        elif known_tools is not None and tool not in known_tools:
            errors.append(
                _issue(
                    "unknown_tool",
                    f"task {task_key}: action {action_id!r} uses unknown tool {tool!r}",
                    f"{task_key}.actions[{index}]",
                )
            )
        arguments = raw.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, Mapping):
            errors.append(
                _issue(
                    "invalid_plan",
                    f"task {task_key}: action {action_id!r} arguments must be an object",
                    f"{task_key}.actions[{index}]",
                )
            )
            arguments = {}
        depends_on = raw.get("depends_on") or []
        if isinstance(depends_on, str):
            depends_on = [depends_on]
        if not isinstance(depends_on, list):
            errors.append(
                _issue(
                    "invalid_dependency",
                    f"task {task_key}: action {action_id!r} depends_on must be a list",
                    f"{task_key}.actions[{index}]",
                )
            )
            depends_on = []
        clean_deps: List[str] = []
        for dep in depends_on:
            dep_id = str(dep)
            if dep_id == action_id:
                errors.append(
                    _issue(
                        "contradictory_dependency",
                        f"task {task_key}: action {action_id!r} depends on itself",
                        f"{task_key}.actions[{index}]",
                    )
                )
                continue
            clean_deps.append(dep_id)
        graph[action_id] = list(clean_deps)
        normalized_actions.append(
            {
                "action_id": action_id,
                "tool": tool,
                "arguments": dict(arguments),
                "description": str(raw.get("description") or "").strip(),
                "depends_on": clean_deps,
            }
        )
    for action_id, deps in graph.items():
        for dep in deps:
            if dep not in seen_ids:
                errors.append(
                    _issue(
                        "invalid_dependency",
                        f"task {task_key}: action {action_id!r} depends on unknown "
                        f"action {dep!r}",
                        task_key,
                    )
                )
    for cycle in _cycle_nodes(graph):
        errors.append(
            _issue(
                "contradictory_dependency",
                f"task {task_key}: action dependencies contain a cycle: "
                + " -> ".join(cycle),
                task_key,
            )
        )
    cleaned: Dict[str, Any] = {
        "actions": [
            {
                "action_id": action["action_id"],
                "tool": action["tool"],
                "arguments": action["arguments"],
                "depends_on": action["depends_on"],
            }
            for action in normalized_actions
        ]
    }
    descriptions = {
        action["action_id"]: action["description"] for action in normalized_actions
    }
    cleaned["_descriptions"] = descriptions
    return cleaned


def validate_outline(
    *,
    goal: Mapping[str, Any],
    outline: Any,
    known_tools: Optional[Set[str]] = None,
    existing_task_titles: Iterable[str] = (),
    existing_milestone_titles: Iterable[str] = (),
) -> Dict[str, Any]:
    """Validate and normalize a decomposition payload.

    Returns ``{"valid", "errors", "warnings", "normalized"}``.  The
    normalized payload has a stable shape used by proposal storage and
    acceptance; dates are preserved only when explicitly supplied.
    """
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []
    goal_id = str(goal.get("id") or "")
    goal_title = str(goal.get("title") or "")
    if not isinstance(outline, Mapping):
        errors.append(
            _issue("invalid_outline", "outline must be a JSON object with 'milestones'")
        )
        return {
            "valid": False,
            "errors": errors,
            "warnings": warnings,
            "normalized": _empty_normalized(goal_id, goal_title),
        }
    raw_milestones = outline.get("milestones")
    if not isinstance(raw_milestones, list) or not raw_milestones:
        errors.append(
            _issue(
                "no_milestones",
                "decomposition must propose at least one milestone",
                "milestones",
            )
        )
        raw_milestones = []

    existing_ms_keys = {normalize_key(item) for item in existing_milestone_titles if normalize_key(item)}
    existing_task_keys = {normalize_key(item) for item in existing_task_titles if normalize_key(item)}
    goal_target_epoch = float(goal.get("target_date_epoch") or 0.0)

    normalized_milestones: List[Dict[str, Any]] = []
    seen_ms_titles: Set[str] = set()
    seen_task_titles: Set[str] = set()
    task_keys: Set[str] = set()
    all_tasks: List[Dict[str, Any]] = []
    task_graph: Dict[str, List[str]] = {}

    # First pass: normalize milestone/task structure and basic fields.
    for mi, raw_ms in enumerate(raw_milestones):
        if isinstance(raw_ms, str):
            raw_ms = {"title": raw_ms}
        if not isinstance(raw_ms, Mapping):
            errors.append(
                _issue(
                    "invalid_milestone",
                    f"milestone {mi} must be a string or object",
                    f"milestones[{mi}]",
                )
            )
            continue
        ms_title = str(raw_ms.get("title") or "").strip()
        ms_path = f"milestones[{mi}]"
        if not ms_title:
            errors.append(
                _issue("missing_milestone_title", f"milestone {mi} has no title", ms_path)
            )
            ms_title = f"(untitled milestone {mi + 1})"
        key_title = normalize_key(ms_title)
        if key_title in seen_ms_titles:
            errors.append(
                _issue(
                    "duplicate_milestone",
                    f"milestone {mi}: duplicate milestone title {ms_title!r} in proposal",
                    ms_path,
                )
            )
        elif key_title in existing_ms_keys:
            errors.append(
                _issue(
                    "duplicate_milestone",
                    f"milestone {mi}: a milestone with title {ms_title!r} already "
                    "exists for this goal",
                    ms_path,
                )
            )
        seen_ms_titles.add(key_title)

        target_date_raw = raw_ms.get("target_date")
        target_epoch: Optional[float] = None
        if target_date_raw not in (None, ""):
            try:
                target_epoch = parse_datetime(target_date_raw)
            except GoalValidationError as exc:
                errors.append(
                    _issue("invalid_target_date", f"{ms_path}: {exc}", f"{ms_path}.target_date")
                )
                target_epoch = None
            if (
                target_epoch is not None
                and goal_target_epoch > 0
                and target_epoch > goal_target_epoch
            ):
                errors.append(
                    _issue(
                        "contradictory_deadline",
                        f"{ms_path}: explicit milestone target date "
                        f"{iso_utc(target_epoch)} is after the parent goal target "
                        f"date {iso_utc(goal_target_epoch)}",
                        f"{ms_path}.target_date",
                    )
                )
        else:
            warnings.append(
                _issue(
                    "milestone_without_target_date",
                    f"{ms_path}: no target date supplied; none was invented",
                    f"{ms_path}.target_date",
                )
            )
        try:
            estimated = validate_estimated_minutes(raw_ms.get("estimated_minutes"))
        except GoalValidationError as exc:
            errors.append(_issue("invalid_effort", f"{ms_path}: {exc}", f"{ms_path}.estimated_minutes"))
            estimated = None

        raw_tasks = raw_ms.get("tasks") or []
        if not isinstance(raw_tasks, list):
            errors.append(
                _issue(
                    "invalid_task_list",
                    f"{ms_path}: tasks must be a list",
                    f"{ms_path}.tasks",
                )
            )
            raw_tasks = []
        if not raw_tasks:
            warnings.append(
                _issue(
                    "milestone_without_tasks",
                    f"{ms_path}: milestone {ms_title!r} has no suggested tasks",
                    f"{ms_path}.tasks",
                )
            )
        normalized_tasks: List[Dict[str, Any]] = []
        for ti, raw_task in enumerate(raw_tasks):
            task_path = f"{ms_path}.tasks[{ti}]"
            if isinstance(raw_task, str):
                raw_task = {"description": raw_task, "title": raw_task}
            if not isinstance(raw_task, Mapping):
                errors.append(
                    _issue(
                        "invalid_task",
                        f"{task_path}: task must be a string or object",
                        task_path,
                    )
                )
                continue
            title = str(raw_task.get("title") or "").strip()
            description = str(raw_task.get("description") or "").strip()
            if not description and title:
                description = title
            if not title and description:
                title = description[:80]
            if not description or len(description) < 3:
                errors.append(
                    _issue(
                        "unclear_task",
                        f"{task_path}: task description is missing or too short "
                        "to act on",
                        task_path,
                    )
                )
            if not title:
                errors.append(
                    _issue("missing_task_title", f"{task_path}: task has no title", task_path)
                )
                title = f"(untitled task {ti + 1})"
            raw_key = str(raw_task.get("key") or "").strip()
            if raw_key:
                task_key = raw_key
            else:
                task_key = f"t{len(all_tasks) + 1}"
            if task_key in task_keys:
                errors.append(
                    _issue(
                        "duplicate_task",
                        f"{task_path}: duplicate task key {task_key!r}",
                        task_path,
                    )
                )
                task_key = f"{task_key}_{len(all_tasks) + 1}"
            task_keys.add(task_key)
            norm_title = normalize_key(title)
            norm_desc = normalize_key(description)
            if norm_title in seen_task_titles or norm_desc in seen_task_titles:
                errors.append(
                    _issue(
                        "duplicate_task",
                        f"{task_path}: duplicate task {title!r} in proposal",
                        task_path,
                    )
                )
            if norm_title in existing_task_keys:
                warnings.append(
                    _issue(
                        "possible_duplicate_existing_task",
                        f"{task_path}: a task titled {title!r} already exists in the "
                        "project task store",
                        task_path,
                    )
                )
            seen_task_titles.add(norm_title)
            seen_task_titles.add(norm_desc)
            try:
                task_estimated = validate_estimated_minutes(raw_task.get("estimated_minutes"))
            except GoalValidationError as exc:
                errors.append(_issue("invalid_effort", f"{task_path}: {exc}", task_path))
                task_estimated = None
            raw_plan = raw_task.get("plan")
            if raw_plan is None and isinstance(raw_task.get("actions"), list):
                raw_plan = {"actions": raw_task.get("actions")}
            plan = _normalize_plan_actions(task_key, raw_plan, known_tools, errors, warnings)
            task_deps_raw = raw_task.get("depends_on") or []
            if isinstance(task_deps_raw, str):
                task_deps_raw = [task_deps_raw]
            if not isinstance(task_deps_raw, list):
                errors.append(
                    _issue(
                        "invalid_dependency",
                        f"{task_path}: depends_on must be a list of task keys",
                        task_path,
                    )
                )
                task_deps_raw = []
            deps = [str(dep).strip() for dep in task_deps_raw if str(dep).strip()]
            task_record = {
                "key": task_key,
                "title": title,
                "description": description,
                "project": str(raw_task.get("project") or "").strip(),
                "estimated_minutes": task_estimated,
                "plan": (
                    {"actions": plan["actions"]} if plan is not None else None
                ),
                "plan_action_descriptions": (
                    dict(plan.get("_descriptions") or {}) if plan is not None else {}
                ),
                "depends_on": deps,
                "execution": (
                    "DRAFT_ONLY_REQUIRES_USER_APPROVAL_AND_RUN"
                    if plan is not None
                    else "SUGGESTED_ONLY_NOT_A_TASK"
                ),
                "requires_review": bool(raw_task.get("requires_review", True)),
                "suggested_task_id": (
                    str(raw_task.get("task_id") or raw_task.get("suggested_task_id") or "").strip()
                ),
            }
            normalized_tasks.append(task_record)
            all_tasks.append(task_record)
            task_graph[task_key] = list(deps)

        normalized_milestones.append(
            {
                "key": str(raw_ms.get("key") or f"m{mi + 1}"),
                "title": ms_title,
                "description": str(raw_ms.get("description") or "").strip(),
                "target_date": iso_utc(target_epoch) if target_epoch else None,
                "target_date_epoch": target_epoch,
                "estimated_minutes": estimated,
                "tasks": normalized_tasks,
                "requires_review": bool(raw_ms.get("requires_review", True)),
            }
        )

    # Second pass: resolve task dependencies and detect cycles/contradictions.
    for task in all_tasks:
        for dep in task["depends_on"]:
            if dep == task["key"]:
                errors.append(
                    _issue(
                        "contradictory_dependency",
                        f"task {task['key']}: depends on itself",
                        task["key"],
                    )
                )
            elif dep not in task_keys:
                errors.append(
                    _issue(
                        "invalid_dependency",
                        f"task {task['key']}: depends on unknown task key {dep!r}",
                        task["key"],
                    )
                )
    for cycle in _cycle_nodes(task_graph):
        errors.append(
            _issue(
                "contradictory_dependency",
                "task dependencies contain a cycle: " + " -> ".join(cycle),
            )
        )

    task_count = len(all_tasks)
    if task_count > MAX_PROPOSAL_TASKS:
        errors.append(
            _issue(
                "unrealistic_plan",
                f"proposal contains {task_count} tasks; more than "
                f"{MAX_PROPOSAL_TASKS} is unrealistic for one decomposition",
            )
        )
    elif task_count > WARN_PROPOSAL_TASKS:
        warnings.append(
            _issue(
                "large_plan",
                f"proposal contains {task_count} tasks; consider splitting it into "
                "smaller steps",
            )
        )
    for ms in normalized_milestones:
        effort = sum(
            float(task.get("estimated_minutes") or 0.0) for task in ms["tasks"]
        )
        if effort > 24 * 60:
            warnings.append(
                _issue(
                    "unrealistic_effort",
                    f"milestone {ms['title']!r} has estimated effort {effort:.0f} "
                    "minutes (> 24h); review whether it should be split",
                )
            )

    normalized_tasks_all = []
    for ms in normalized_milestones:
        normalized_tasks_all.extend(ms["tasks"])
    normalized = {
        "goal_id": goal_id,
        "goal_title": goal_title,
        "source": str(outline.get("source") or "user_supplied"),
        "needs_review": True,
        "deadlines_invented": False,
        "milestones": normalized_milestones,
        "task_count": task_count,
        "milestone_count": len(normalized_milestones),
    }
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "normalized": normalized,
    }


def _empty_normalized(goal_id: str, goal_title: str) -> Dict[str, Any]:
    return {
        "goal_id": goal_id,
        "goal_title": goal_title,
        "source": "invalid",
        "needs_review": True,
        "deadlines_invented": False,
        "milestones": [],
        "task_count": 0,
        "milestone_count": 0,
    }


__all__ = [
    "MAX_PROPOSAL_TASKS",
    "deterministic_outline",
    "validate_outline",
]
