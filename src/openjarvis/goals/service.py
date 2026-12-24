"""Goal execution orchestration for Mission 14.

``GoalService`` coordinates durable goals, milestones, decomposition
proposals, daily plans, focus sessions, progress evidence and reviews.  It
does not execute tasks, does not approve tasks and does not silently modify
user-approved data: task execution stays exclusively in Mission 11, context
retrieval stays in Mission 12 and operational monitoring stays in Mission 13.
"""

from __future__ import annotations

import copy
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from openjarvis.goals.decomposition import deterministic_outline, validate_outline
from openjarvis.goals.models import (
    DAILY_PLAN_ACCEPTED,
    DAILY_PLAN_PROPOSED,
    DECOMPOSITION_KIND,
    DEFAULT_GOAL_LEVEL,
    DEFAULT_PRIORITY,
    EvidenceError,
    FOCUS_ACTIVE,
    FOCUS_COMPLETED,
    FocusSessionError,
    GOAL_STATUS_ACTIVE,
    GOAL_STATUS_ARCHIVED,
    GOAL_STATUS_COMPLETED,
    GOAL_STATUS_PAUSED,
    GOAL_STATUSES,
    GOAL_LEVELS,
    GoalNotFoundError,
    GoalValidationError,
    MILESTONE_COMPLETED,
    MILESTONE_PENDING,
    MilestoneNotFoundError,
    PROGRESS_ESTIMATED,
    PROGRESS_UNKNOWN,
    PROGRESS_USER_REPORTED,
    PROGRESS_VERIFIED,
    PROPOSAL_ACCEPTED,
    PROPOSAL_PROPOSED,
    PROPOSAL_REJECTED,
    ProposalNotFoundError,
    DailyPlanNotFoundError,
    iso_utc,
    new_id,
    normalize_key,
    parse_datetime,
    priority_label,
    validate_estimated_minutes,
    validate_level,
    validate_priority,
)
from openjarvis.goals.priority import evaluate_item, rank_items
from openjarvis.goals.progress import (
    compute_progress,
    task_is_verified_complete,
    task_verified_summary,
)
from openjarvis.goals.reviews import (
    build_daily_review,
    build_goal_review,
    build_weekly_review,
)
from openjarvis.goals.store import GoalStore, default_goals_path

_UNSET = object()
_FOCUS_INTERRUPTED = "interrupted"


def _day_of(timestamp: Any) -> str:
    try:
        value = float(timestamp or 0.0)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d")


def _day_bounds(day: str) -> tuple[float, float]:
    try:
        start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise GoalValidationError(
            f"Invalid date {day!r}; use YYYY-MM-DD"
        ) from exc
    start_epoch = start.timestamp()
    return start_epoch, start_epoch + 86400.0


def _resolve_day(value: Any, now: float) -> str:
    if value in (None, ""):
        return _day_of(now)
    text = str(value).strip()
    _day_bounds(text)
    return text


def _normalize_actions_for_planner(
    plan: Mapping[str, Any], descriptions: Mapping[str, Any]
) -> List[Dict[str, Any]]:
    actions: List[Dict[str, Any]] = []
    for action in plan.get("actions") or []:
        if not isinstance(action, Mapping):
            continue
        item = {
            "action_id": action.get("action_id") or action.get("id") or "",
            "tool": action.get("tool") or "",
            "arguments": dict(action.get("arguments") or {}),
            "depends_on": list(action.get("depends_on") or []),
        }
        description = str(descriptions.get(item["action_id"]) or "").strip()
        if description:
            item["description"] = description
        actions.append(item)
    return actions


class GoalService:
    """Manage goals, milestones, proposals, plans, focus, progress, reviews."""

    def __init__(
        self,
        *,
        store: Optional[GoalStore] = None,
        store_path: str | Path | None = None,
        task_service: Any = None,
        task_store: Any = None,
        context_engine: Any = None,
        ops_center: Any = None,
        now: Any = None,
        stale_goal_days: float = 14.0,
        focus_stale_seconds: float = 12 * 3600.0,
    ) -> None:
        if store is None:
            store = GoalStore(store_path if store_path is not None else default_goals_path())
        self.store = store
        self.task_service = task_service
        self.task_store = task_store or (
            getattr(task_service, "store", None) if task_service is not None else None
        )
        self.context_engine = context_engine
        self.ops_center = ops_center
        self._now_value = now
        self.stale_goal_days = float(stale_goal_days)
        self.focus_stale_seconds = float(focus_stale_seconds)

    @classmethod
    def from_config(
        cls,
        config: Any = None,
        *,
        store_path: str | Path | None = None,
        task_db_path: str | Path | None = None,
        scheduler_db_path: str | Path | None = None,
        context_engine: Any = None,
        task_service: Any = None,
        task_store: Any = None,
        ops_center: Any = None,
        now: Any = None,
        allow_dirs: Sequence[str] = (),
    ) -> "GoalService":
        if config is None:
            from openjarvis.core.config import load_config

            config = load_config()
        if context_engine is None:
            from openjarvis.context import ContextEngine

            context_engine = ContextEngine.from_config(
                config=config, task_db_path=task_db_path
            )
        if task_service is None:
            from openjarvis.tasks.service import TaskService, build_default_tools
            from openjarvis.tasks.store import TaskStore

            if task_store is None:
                task_store = TaskStore(task_db_path) if task_db_path else TaskStore()
            directories = [
                str(Path(item).expanduser().resolve()) for item in allow_dirs
            ]
            task_service = TaskService(
                store=task_store,
                tools=build_default_tools(directories),
                context_engine=context_engine,
            )
        return cls(
            store_path=store_path,
            task_service=task_service,
            task_store=task_store or getattr(task_service, "store", None),
            context_engine=context_engine,
            ops_center=ops_center,
            now=now,
        )

    # -- clock -------------------------------------------------------------

    def _now(self) -> float:
        value = self._now_value
        if callable(value):
            return float(value())
        if value is not None:
            return float(value)
        return time.time()

    # -- low-level helpers -------------------------------------------------

    @staticmethod
    def _audit(
        document: Dict[str, Any], event_type: str, moment: float, **fields: Any
    ) -> Dict[str, Any]:
        event = {
            "type": event_type,
            "timestamp": moment,
            "timestamp_iso": iso_utc(moment),
            **fields,
        }
        document.setdefault("audit", []).append(event)
        return event

    def _get_goal(self, document: Mapping[str, Any], goal_id: str) -> Dict[str, Any]:
        goal = (document.get("goals") or {}).get(str(goal_id or ""))
        if not isinstance(goal, Mapping):
            raise GoalNotFoundError(f"Goal not found: {goal_id}")
        return goal  # type: ignore[return-value]

    @staticmethod
    def _milestones_for_goal(
        document: Mapping[str, Any], goal_id: str
    ) -> List[Dict[str, Any]]:
        items = [
            ms
            for ms in (document.get("milestones") or {}).values()
            if isinstance(ms, Mapping) and str(ms.get("goal_id") or "") == goal_id
        ]
        items.sort(key=lambda ms: (int(ms.get("order") or 0), str(ms.get("id") or "")))
        return items  # type: ignore[return-value]

    def _get_milestone(
        self, document: Mapping[str, Any], milestone_id: str
    ) -> Dict[str, Any]:
        milestone = (document.get("milestones") or {}).get(str(milestone_id or ""))
        if not isinstance(milestone, Mapping):
            raise MilestoneNotFoundError(f"Milestone not found: {milestone_id}")
        return milestone  # type: ignore[return-value]

    @staticmethod
    def _require_mutable_goal(goal: Mapping[str, Any]) -> None:
        status = str(goal.get("status") or "")
        if status == GOAL_STATUS_ARCHIVED:
            raise GoalValidationError(
                f"Goal {goal.get('id')} is archived and cannot be modified"
            )
        if status == GOAL_STATUS_COMPLETED:
            raise GoalValidationError(
                f"Goal {goal.get('id')} is completed; resume or create a new goal "
                "to continue work on it"
            )

    @staticmethod
    def _validate_project_slugs(values: Any) -> List[str]:
        from openjarvis.memory.projects import ProjectSlugError, normalize_slug

        if values in (None, ""):
            return []
        if isinstance(values, str):
            raw_items: Iterable[Any] = [part for part in values.split(",") if part.strip()]
        else:
            raw_items = values
        out: List[str] = []
        for item in raw_items:
            try:
                slug = normalize_slug(str(item))
            except ProjectSlugError as exc:
                raise GoalValidationError(str(exc)) from exc
            if slug not in out:
                out.append(slug)
        return out

    def _task_bundles(self, limit: int = 500) -> Dict[str, Dict[str, Any]]:
        if self.task_service is None:
            return {}
        try:
            bundles = self.task_service.list_tasks(limit=limit)
        except Exception:  # noqa: BLE001 - tasks unavailable is reported as unknown
            return {}
        return {
            str(bundle.get("task_id") or ""): bundle
            for bundle in bundles
            if isinstance(bundle, Mapping)
        }

    def _task_bundle(self, task_id: str) -> Optional[Dict[str, Any]]:
        if self.task_service is None:
            return None
        try:
            bundle = self.task_service.get_task(task_id)
        except Exception:  # noqa: BLE001 - missing task is a validation error
            return None
        return bundle if isinstance(bundle, Mapping) else None

    def _require_task_exists(self, task_id: str) -> Optional[Dict[str, Any]]:
        if self.task_service is None:
            return None
        bundle = self._task_bundle(task_id)
        if bundle is None:
            raise GoalValidationError(f"Unknown Mission 11 task: {task_id}")
        return bundle

    def _known_tools(self) -> Optional[set[str]]:
        if self.task_service is None:
            return None
        tool_map = getattr(self.task_service, "_tool_map", None)
        if isinstance(tool_map, Mapping):
            return set(str(name) for name in tool_map.keys())
        return None

    def _validate_parent(
        self,
        document: Mapping[str, Any],
        parent_id: Any,
        *,
        goal_id: str = "",
    ) -> str:
        pid = str(parent_id or "").strip()
        if not pid:
            return ""
        if goal_id and pid == goal_id:
            raise GoalValidationError("A goal cannot be its own parent")
        parent = (document.get("goals") or {}).get(pid)
        if not isinstance(parent, Mapping):
            raise GoalValidationError(f"Parent goal not found: {pid}")
        if parent.get("status") == GOAL_STATUS_ARCHIVED:
            raise GoalValidationError(
                f"Parent goal {pid} is archived and cannot receive child goals"
            )
        seen = {pid}
        cursor: Optional[Mapping[str, Any]] = parent
        while isinstance(cursor, Mapping):
            next_id = str(cursor.get("parent_id") or "")
            if not next_id:
                break
            if goal_id and next_id == goal_id:
                raise GoalValidationError(
                    "Parent relationship would create a cycle of goals"
                )
            if next_id in seen:
                raise GoalValidationError("Existing parent chain contains a cycle")
            seen.add(next_id)
            cursor = (document.get("goals") or {}).get(next_id)
        return pid

    @staticmethod
    def _validate_target_date(
        value: Any,
        *,
        goal_target_epoch: float = 0.0,
        field: str = "target_date",
    ) -> tuple[Optional[str], float]:
        epoch = parse_datetime(value)
        if epoch is None:
            return None, 0.0
        if epoch <= 0:
            raise GoalValidationError(f"{field} must be a valid ISO-8601 date/time")
        if goal_target_epoch and epoch > goal_target_epoch:
            raise GoalValidationError(
                f"{field} {iso_utc(epoch)} is after the parent goal target date "
                f"{iso_utc(goal_target_epoch)}"
            )
        return iso_utc(epoch), epoch

    # -- goals -------------------------------------------------------------

    def create_goal(
        self,
        *,
        title: str,
        description: str = "",
        purpose: str = "",
        category: str = "general",
        level: str = DEFAULT_GOAL_LEVEL,
        priority: Any = DEFAULT_PRIORITY,
        target_date: Any = None,
        parent_id: str = "",
        project_slugs: Any = (),
        task_ids: Any = (),
    ) -> Dict[str, Any]:
        clean_title = str(title or "").strip()
        if not clean_title:
            raise GoalValidationError("Goal title must not be empty")
        level_value = validate_level(level)
        priority_value = validate_priority(priority)
        target_iso, target_epoch = self._validate_target_date(target_date)
        slugs = self._validate_project_slugs(project_slugs)
        linked_tasks: List[str] = []
        for task_id in task_ids or ():
            value = str(task_id or "").strip()
            if not value or value in linked_tasks:
                continue
            self._require_task_exists(value)
            linked_tasks.append(value)
        moment = self._now()
        with self.store.transaction() as document:
            parent = self._validate_parent(document, parent_id)
            title_key = normalize_key(clean_title)
            for existing in (document.get("goals") or {}).values():
                if str(existing.get("status") or "") == GOAL_STATUS_ARCHIVED:
                    continue
                if (
                    normalize_key(existing.get("title") or "") == title_key
                    and str(existing.get("parent_id") or "") == parent
                ):
                    raise GoalValidationError(
                        f"A goal titled {clean_title!r} already exists"
                        + (f" under parent {parent}" if parent else "")
                    )
            goal_id = new_id("goal", (document.get("goals") or {}).keys())
            goal = {
                "id": goal_id,
                "title": clean_title,
                "description": str(description or "").strip(),
                "purpose": str(purpose or "").strip(),
                "category": str(category or "general").strip() or "general",
                "level": level_value,
                "priority": priority_value,
                "priority_label": priority_label(priority_value),
                "status": GOAL_STATUS_ACTIVE,
                "target_date": target_iso,
                "target_date_epoch": target_epoch,
                "parent_id": parent,
                "project_slugs": slugs,
                "task_ids": linked_tasks,
                "created_at": moment,
                "created_at_iso": iso_utc(moment),
                "updated_at": moment,
                "updated_at_iso": iso_utc(moment),
                "paused_at": 0.0,
                "completed_at": 0.0,
                "archived_at": 0.0,
                "status_before_archive": "",
                "goal_completion_user_confirmed": False,
                "source": "user_defined",
                "provenance": "user_provided",
            }
            document.setdefault("goals", {})[goal_id] = goal
            self._audit(
                document,
                "goal_created",
                moment,
                goal_id=goal_id,
                title=clean_title,
                priority=priority_value,
                level=level_value,
            )
            result = copy.deepcopy(goal)
        return result

    def update_goal(self, goal_id: str, **changes: Any) -> Dict[str, Any]:
        allowed = {
            "title",
            "description",
            "purpose",
            "category",
            "level",
            "priority",
            "target_date",
            "parent_id",
            "project_slugs",
        }
        unknown = sorted(set(changes) - allowed)
        if unknown:
            raise GoalValidationError(
                "Unsupported goal field(s): " + ", ".join(unknown)
                + ". Use pause/resume/complete/archive for status changes."
            )
        moment = self._now()
        with self.store.transaction() as document:
            goal = self._get_goal(document, goal_id)
            self._require_mutable_goal(goal)
            diff: Dict[str, Dict[str, Any]] = {}
            updates: Dict[str, Any] = {}

            if "title" in changes:
                new_title = str(changes["title"] or "").strip()
                if not new_title:
                    raise GoalValidationError("Goal title must not be empty")
                if new_title != goal.get("title"):
                    updates["title"] = new_title
            new_parent = goal.get("parent_id") or ""
            if "parent_id" in changes:
                new_parent = self._validate_parent(
                    document, changes["parent_id"], goal_id=goal_id
                )
                if new_parent != (goal.get("parent_id") or ""):
                    updates["parent_id"] = new_parent
            candidate_title = updates.get("title", goal.get("title"))
            candidate_parent = updates.get("parent_id", goal.get("parent_id") or "")
            if "title" in updates or "parent_id" in updates:
                title_key = normalize_key(candidate_title)
                for existing in (document.get("goals") or {}).values():
                    if str(existing.get("id")) == goal_id:
                        continue
                    if str(existing.get("status") or "") == GOAL_STATUS_ARCHIVED:
                        continue
                    if (
                        normalize_key(existing.get("title") or "") == title_key
                        and str(existing.get("parent_id") or "") == candidate_parent
                    ):
                        raise GoalValidationError(
                            f"Another goal titled {candidate_title!r} already exists "
                            "with the same parent"
                        )
            if "description" in changes:
                value = str(changes["description"] or "").strip()
                if value != (goal.get("description") or ""):
                    updates["description"] = value
            if "purpose" in changes:
                value = str(changes["purpose"] or "").strip()
                if value != (goal.get("purpose") or ""):
                    updates["purpose"] = value
            if "category" in changes:
                value = str(changes["category"] or "general").strip() or "general"
                if value != (goal.get("category") or ""):
                    updates["category"] = value
            if "level" in changes:
                value = validate_level(changes["level"])
                if value != goal.get("level"):
                    updates["level"] = value
            if "priority" in changes:
                value = validate_priority(changes["priority"])
                if value != goal.get("priority"):
                    updates["priority"] = value
                    updates["priority_label"] = priority_label(value)
            if "target_date" in changes:
                target_iso, target_epoch = self._validate_target_date(
                    changes["target_date"]
                )
                if (goal.get("target_date") or None) != target_iso:
                    updates["target_date"] = target_iso
                    updates["target_date_epoch"] = target_epoch
            if "project_slugs" in changes:
                value = self._validate_project_slugs(changes["project_slugs"])
                if value != list(goal.get("project_slugs") or []):
                    updates["project_slugs"] = value

            if not updates:
                return {"goal": copy.deepcopy(goal), "changed": False, "changes": {}}
            for key, value in updates.items():
                old = goal.get(key)
                diff[key] = {"old": old, "new": value}
                goal[key] = value
            goal["updated_at"] = moment
            goal["updated_at_iso"] = iso_utc(moment)
            self._audit(
                document,
                "goal_updated",
                moment,
                goal_id=goal_id,
                changes=copy.deepcopy(diff),
            )
            return {
                "goal": copy.deepcopy(goal),
                "changed": True,
                "changes": copy.deepcopy(diff),
            }

    def _transition_goal(
        self,
        goal_id: str,
        *,
        allowed_from: Sequence[str],
        target_status: str,
        error_message: str,
        audit_type: str,
        reason: str = "",
    ) -> Dict[str, Any]:
        moment = self._now()
        with self.store.transaction() as document:
            goal = self._get_goal(document, goal_id)
            current = str(goal.get("status") or "")
            if current not in allowed_from:
                raise GoalValidationError(error_message.format(status=current))
            if target_status == GOAL_STATUS_ARCHIVED:
                goal["status_before_archive"] = current
            goal["status"] = target_status
            goal["updated_at"] = moment
            goal["updated_at_iso"] = iso_utc(moment)
            if target_status == GOAL_STATUS_PAUSED:
                goal["paused_at"] = moment
            elif target_status == GOAL_STATUS_ACTIVE:
                goal["paused_at"] = 0.0
            elif target_status == GOAL_STATUS_COMPLETED:
                goal["completed_at"] = moment
                goal["goal_completion_user_confirmed"] = True
            elif target_status == GOAL_STATUS_ARCHIVED:
                goal["archived_at"] = moment
            self._audit(
                document,
                audit_type,
                moment,
                goal_id=goal_id,
                previous_status=current,
                status=target_status,
                reason=str(reason or ""),
                user_action=True,
            )
            return copy.deepcopy(goal)

    def pause_goal(self, goal_id: str, *, reason: str = "") -> Dict[str, Any]:
        return self._transition_goal(
            goal_id,
            allowed_from=(GOAL_STATUS_ACTIVE,),
            target_status=GOAL_STATUS_PAUSED,
            error_message="Only active goals can be paused (goal is {status})",
            audit_type="goal_paused",
            reason=reason,
        )

    def resume_goal(self, goal_id: str, *, reason: str = "") -> Dict[str, Any]:
        return self._transition_goal(
            goal_id,
            allowed_from=(GOAL_STATUS_PAUSED,),
            target_status=GOAL_STATUS_ACTIVE,
            error_message="Only paused goals can be resumed (goal is {status})",
            audit_type="goal_resumed",
            reason=reason,
        )

    def complete_goal(self, goal_id: str, *, note: str = "") -> Dict[str, Any]:
        return self._transition_goal(
            goal_id,
            allowed_from=(GOAL_STATUS_ACTIVE, GOAL_STATUS_PAUSED),
            target_status=GOAL_STATUS_COMPLETED,
            error_message=(
                "Only active or paused goals can be marked complete (goal is {status})"
            ),
            audit_type="goal_completed",
            reason=note,
        )

    def archive_goal(self, goal_id: str, *, reason: str = "") -> Dict[str, Any]:
        return self._transition_goal(
            goal_id,
            allowed_from=(
                GOAL_STATUS_ACTIVE,
                GOAL_STATUS_PAUSED,
                GOAL_STATUS_COMPLETED,
            ),
            target_status=GOAL_STATUS_ARCHIVED,
            error_message="Goal is already archived (goal is {status})",
            audit_type="goal_archived",
            reason=reason,
        )

    def link_task(
        self,
        goal_id: str,
        task_id: str,
        *,
        milestone_id: str = "",
    ) -> Dict[str, Any]:
        clean_task = str(task_id or "").strip()
        if not clean_task:
            raise GoalValidationError("task_id must not be empty")
        self._require_task_exists(clean_task)
        moment = self._now()
        with self.store.transaction() as document:
            goal = self._get_goal(document, goal_id)
            self._require_mutable_goal(goal)
            if milestone_id:
                milestone = self._get_milestone(document, milestone_id)
                if milestone.get("goal_id") != goal_id:
                    raise GoalValidationError(
                        f"Milestone {milestone_id} does not belong to goal {goal_id}"
                    )
            existing = list(goal.get("task_ids") or [])
            if clean_task in existing:
                raise GoalValidationError(
                    f"Task {clean_task} is already linked to goal {goal_id}"
                )
            for other in (document.get("goals") or {}).values():
                if str(other.get("id") or "") == goal_id:
                    continue
                if str(other.get("status") or "") == GOAL_STATUS_ARCHIVED:
                    continue
                if clean_task in (other.get("task_ids") or []):
                    raise GoalValidationError(
                        f"Task {clean_task} is already linked to goal "
                        f"{other.get('id')}; unlink it there or use another task"
                    )
            existing.append(clean_task)
            goal["task_ids"] = existing
            goal["updated_at"] = moment
            goal["updated_at_iso"] = iso_utc(moment)
            if milestone_id:
                self._get_milestone(document, milestone_id).setdefault(
                    "linked_task_ids", []
                ).append(clean_task)
            self._audit(
                document,
                "task_linked",
                moment,
                goal_id=goal_id,
                task_id=clean_task,
                milestone_id=str(milestone_id or ""),
            )
            return {
                "goal_id": goal_id,
                "task_id": clean_task,
                "milestone_id": str(milestone_id or ""),
                "task_ids": list(existing),
                "auto_executed": False,
                "auto_approved": False,
            }

    # -- milestones --------------------------------------------------------

    def add_milestone(
        self,
        goal_id: str,
        *,
        title: str,
        description: str = "",
        target_date: Any = None,
        estimated_minutes: Any = None,
        suggested_tasks: Optional[Sequence[Mapping[str, Any]]] = None,
    ) -> Dict[str, Any]:
        clean_title = str(title or "").strip()
        if not clean_title:
            raise GoalValidationError("Milestone title must not be empty")
        effort = validate_estimated_minutes(estimated_minutes)
        moment = self._now()
        with self.store.transaction() as document:
            goal = self._get_goal(document, goal_id)
            self._require_mutable_goal(goal)
            existing = self._milestones_for_goal(document, goal_id)
            key = normalize_key(clean_title)
            for ms in existing:
                if normalize_key(ms.get("title") or "") == key:
                    raise GoalValidationError(
                        f"A milestone titled {clean_title!r} already exists for this goal"
                    )
            target_iso, target_epoch = self._validate_target_date(
                target_date,
                goal_target_epoch=float(goal.get("target_date_epoch") or 0.0),
                field="milestone target_date",
            )
            milestone_id = new_id("ms", (document.get("milestones") or {}).keys())
            suggested: List[Dict[str, Any]] = []
            for index, raw in enumerate(suggested_tasks or [], start=1):
                if isinstance(raw, str):
                    text = raw.strip()
                    if text:
                        suggested.append(
                            {
                                "key": f"t{index}",
                                "title": text[:80],
                                "description": text,
                                "estimated_minutes": None,
                                "depends_on": [],
                                "task_id": "",
                                "execution": "SUGGESTED_ONLY_NOT_A_TASK",
                                "requires_review": True,
                            }
                        )
                elif isinstance(raw, Mapping):
                    text = str(raw.get("description") or raw.get("title") or "").strip()
                    if not text:
                        continue
                    suggested.append(
                        {
                            "key": str(raw.get("key") or f"t{index}"),
                            "title": str(raw.get("title") or text[:80]),
                            "description": text,
                            "estimated_minutes": validate_estimated_minutes(
                                raw.get("estimated_minutes")
                            ),
                            "depends_on": list(raw.get("depends_on") or []),
                            "task_id": str(raw.get("task_id") or ""),
                            "execution": "SUGGESTED_ONLY_NOT_A_TASK",
                            "requires_review": True,
                        }
                    )
            order = (max((int(ms.get("order") or 0) for ms in existing), default=0)) + 1
            record = {
                "id": milestone_id,
                "goal_id": goal_id,
                "title": clean_title,
                "description": str(description or "").strip(),
                "order": order,
                "status": MILESTONE_PENDING,
                "target_date": target_iso,
                "target_date_epoch": target_epoch,
                "estimated_minutes": effort,
                "suggested_tasks": suggested,
                "completion_evidence": [],
                "linked_task_ids": [],
                "source": "user_defined",
                "created_at": moment,
                "created_at_iso": iso_utc(moment),
                "updated_at": moment,
                "completed_at": 0.0,
            }
            document.setdefault("milestones", {})[milestone_id] = record
            goal["updated_at"] = moment
            goal["updated_at_iso"] = iso_utc(moment)
            self._audit(
                document,
                "milestone_added",
                moment,
                goal_id=goal_id,
                milestone_id=milestone_id,
                title=clean_title,
            )
            return copy.deepcopy(record)

    def list_milestones(self, goal_id: str) -> List[Dict[str, Any]]:
        document = self.store.read()
        self._get_goal(document, goal_id)
        return [copy.deepcopy(ms) for ms in self._milestones_for_goal(document, goal_id)]

    def complete_milestone(
        self,
        milestone_id: str,
        *,
        task_id: str = "",
        user_confirmed: bool = False,
        note: str = "",
    ) -> Dict[str, Any]:
        moment = self._now()
        with self.store.transaction() as document:
            milestone = self._get_milestone(document, milestone_id)
            goal_id = str(milestone.get("goal_id") or "")
            goal = self._get_goal(document, goal_id)
            self._require_mutable_goal(goal)
            if str(milestone.get("status") or "") == MILESTONE_COMPLETED:
                raise GoalValidationError(
                    f"Milestone {milestone_id} is already completed"
                )
            evidence_entry: Dict[str, Any]
            classification: str
            linked_task = ""
            event_task = ""
            if task_id:
                clean_task = str(task_id).strip()
                bundle = self._task_bundle(clean_task)
                if bundle is None:
                    raise EvidenceError(
                        f"Task {clean_task} was not found in the Mission 11 task store"
                    )
                if not task_is_verified_complete(bundle):
                    state = str(bundle.get("state") or "unknown")
                    raise EvidenceError(
                        f"Task {clean_task} (state {state}) is not a verified "
                        "Mission 11 completion; a completed milestone requires "
                        "verified receipts or an explicit user confirmation"
                    )
                info = task_verified_summary(bundle)
                classification = PROGRESS_VERIFIED
                linked_task = clean_task
                event_task = clean_task
                evidence_entry = {
                    "verified": True,
                    "classification": PROGRESS_VERIFIED,
                    "source": "mission11_task",
                    "task_id": clean_task,
                    "task_state": info["state"],
                    "verification_status": info["verification_status"],
                    "verified_actions": info["verified_actions"],
                    "verified_receipt_ids": info["verified_receipt_ids"],
                    "recorded_at": moment,
                    "recorded_at_iso": iso_utc(moment),
                    "provenance": "verified_system",
                }
                if clean_task not in (goal.get("task_ids") or []):
                    goal["task_ids"] = [*(goal.get("task_ids") or []), clean_task]
            elif user_confirmed:
                clean_note = str(note or "").strip()
                if not clean_note:
                    raise EvidenceError(
                        "User-confirmed milestone completion requires a short note "
                        "describing the outcome"
                    )
                classification = PROGRESS_USER_REPORTED
                evidence_entry = {
                    "verified": False,
                    "classification": PROGRESS_USER_REPORTED,
                    "source": "user_confirmation",
                    "note": clean_note,
                    "recorded_at": moment,
                    "recorded_at_iso": iso_utc(moment),
                    "provenance": "user_provided",
                }
            else:
                raise EvidenceError(
                    "Milestone completion requires evidence: pass a verified "
                    "Mission 11 task_id or explicitly confirm it with a note "
                    "(user_confirmed=True and note=...)"
                )
            evidence = list(milestone.get("completion_evidence") or [])
            evidence.append(evidence_entry)
            milestone["completion_evidence"] = evidence
            milestone["status"] = MILESTONE_COMPLETED
            milestone["completed_at"] = moment
            milestone["completed_at_iso"] = iso_utc(moment)
            milestone["updated_at"] = moment
            if linked_task and linked_task not in (milestone.get("linked_task_ids") or []):
                milestone["linked_task_ids"] = [
                    *(milestone.get("linked_task_ids") or []),
                    linked_task,
                ]
            event_id = new_id(
                "pe", (document.get("progress_events") or {}).keys()
            )
            progress_event = {
                "id": event_id,
                "goal_id": goal_id,
                "milestone_id": milestone_id,
                "task_id": event_task,
                "kind": "milestone_completed",
                "classification": classification,
                "title": f"Milestone completed: {milestone.get('title')}",
                "note": str(note or "").strip(),
                "evidence": [copy.deepcopy(evidence_entry)],
                "provenance": evidence_entry.get("provenance", "user_provided"),
                "timestamp": moment,
                "timestamp_iso": iso_utc(moment),
                "auto_completed": False,
            }
            document.setdefault("progress_events", {})[event_id] = progress_event
            goal["updated_at"] = moment
            goal["updated_at_iso"] = iso_utc(moment)
            self._audit(
                document,
                "milestone_completed",
                moment,
                goal_id=goal_id,
                milestone_id=milestone_id,
                task_id=event_task,
                classification=classification,
                auto_completed_goal=False,
            )
            return {
                "milestone": copy.deepcopy(milestone),
                "progress_event": copy.deepcopy(progress_event),
                "goal_id": goal_id,
                "evidence_classification": classification,
                "verified": classification == PROGRESS_VERIFIED,
                "task_linked": bool(linked_task),
                "task_auto_completed": False,
                "goal_auto_completed": False,
            }


    # -- operational context (Mission 13 read-only) ------------------------

    def _ops_overview(self) -> Optional[Dict[str, Any]]:
        if self.ops_center is not None:
            try:
                return self.ops_center.overview()
            except Exception:  # noqa: BLE001 - ops unavailable is unknown
                return None
        if self.context_engine is None or self.task_service is None:
            return None
        try:
            from openjarvis.ops import OperationsCenter

            center = OperationsCenter(
                context_engine=self.context_engine,
                task_service=self.task_service,
                now=self._now(),
            )
            return center.overview()
        except Exception:  # noqa: BLE001 - ops unavailable is truthfully unknown
            return None

    @staticmethod
    def _all_findings(overview: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
        if not isinstance(overview, Mapping):
            return []
        blockers = overview.get("blockers")
        if not isinstance(blockers, Mapping):
            return []
        findings: List[Dict[str, Any]] = []
        for key in ("confirmed_blockers", "possible_risks", "warnings"):
            for item in blockers.get(key) or []:
                if isinstance(item, Mapping):
                    findings.append(dict(item))
        return findings

    @staticmethod
    def _goal_project_slugs(
        goal: Mapping[str, Any], bundles: Mapping[str, Mapping[str, Any]]
    ) -> List[str]:
        slugs = [str(slug) for slug in (goal.get("project_slugs") or []) if str(slug)]
        for task_id in goal.get("task_ids") or []:
            bundle = bundles.get(str(task_id))
            if bundle and bundle.get("project"):
                project = str(bundle.get("project"))
                if project not in slugs:
                    slugs.append(project)
        return slugs

    @classmethod
    def _findings_for_goal(
        cls,
        goal: Mapping[str, Any],
        findings: Sequence[Mapping[str, Any]],
        bundles: Mapping[str, Mapping[str, Any]],
    ) -> List[Dict[str, Any]]:
        slugs = set(cls._goal_project_slugs(goal, bundles))
        task_ids = {str(item) for item in (goal.get("task_ids") or [])}
        matched: List[Dict[str, Any]] = []
        for finding in findings:
            project = str(finding.get("project") or "")
            task_id = str(finding.get("task_id") or "")
            if (project and project in slugs) or (task_id and task_id in task_ids):
                matched.append(dict(finding))
        matched.sort(
            key=lambda item: (
                str(item.get("classification") or ""),
                str(item.get("kind") or ""),
                str(item.get("id") or ""),
            )
        )
        return matched

    @staticmethod
    def _confirmed_blockers(findings: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
        return [
            dict(item)
            for item in findings
            if str(item.get("classification") or "") == "confirmed_blocker"
        ]

    # -- decomposition proposals ------------------------------------------

    def _context_for_decomposition(self, goal: Mapping[str, Any]) -> Dict[str, Any]:
        engine = self.context_engine
        if engine is None or not hasattr(engine, "retrieve_for_request"):
            return {
                "used": False,
                "reason": "Mission 12 context engine unavailable",
                "records": [],
            }
        slugs = list(goal.get("project_slugs") or [])
        project = slugs[0] if slugs else ""
        query = " ".join(
            part
            for part in (
                str(goal.get("title") or ""),
                str(goal.get("description") or ""),
                str(goal.get("purpose") or ""),
            )
            if part.strip()
        )
        try:
            result = engine.retrieve_for_request(
                query, project=project, max_items=5
            )
        except Exception as exc:  # noqa: BLE001 - retrieval failure is recorded
            return {
                "used": False,
                "error": str(exc)[:240],
                "project_scope": project,
                "records": [],
            }
        records: List[Dict[str, Any]] = []
        for item in getattr(result, "items", None) or []:
            data: Dict[str, Any] = {}
            if hasattr(item, "to_dict"):
                try:
                    raw = item.to_dict(include_text=False, include_meta=False)
                    if isinstance(raw, Mapping):
                        data = dict(raw)
                except Exception:  # noqa: BLE001
                    data = {}
            if not data:
                data = {
                    "record_id": getattr(item, "record_id", ""),
                    "category": getattr(item, "category", ""),
                    "project": getattr(item, "project", ""),
                    "provenance": getattr(item, "provenance", ""),
                    "text": getattr(item, "text", ""),
                }
            records.append(
                {
                    "record_id": str(
                        data.get("record_id") or data.get("id") or ""
                    ),
                    "category": str(data.get("category") or ""),
                    "project": str(data.get("project") or ""),
                    "provenance": str(data.get("provenance") or ""),
                    "title": str(
                        data.get("title")
                        or data.get("summary")
                        or (data.get("text") or data.get("content") or "")[:160]
                    ),
                    "source": "mission12_context_retrieval",
                }
            )
        return {
            "used": True,
            "query": query[:240],
            "project_scope": project,
            "resolution": str(getattr(result, "resolution", "") or ""),
            "record_ids": list(getattr(result, "record_ids", []) or []),
            "withheld": int(getattr(result, "withheld", 0) or 0),
            "stale": int(getattr(result, "stale", 0) or 0),
            "records": records,
            "source": "Mission 12 ContextEngine.retrieve_for_request",
        }

    def _validate_outline_for_goal(
        self,
        document: Mapping[str, Any],
        goal: Mapping[str, Any],
        outline: Any,
    ) -> Dict[str, Any]:
        if isinstance(outline, Sequence) and not isinstance(outline, (str, bytes, Mapping)):
            payload: Any = {"milestones": list(outline), "source": "user_supplied"}
        else:
            payload = outline
        goal_id = str(goal.get("id") or "")
        existing_ms_titles = [
            str(ms.get("title") or "")
            for ms in self._milestones_for_goal(document, goal_id)
        ]
        bundles = self._task_bundles()
        existing_task_titles = [
            str(bundle.get("goal") or "")
            for bundle in bundles.values()
            if str(bundle.get("goal") or "").strip()
        ]
        return validate_outline(
            goal=goal,
            outline=payload,
            known_tools=self._known_tools(),
            existing_task_titles=existing_task_titles,
            existing_milestone_titles=existing_ms_titles,
        )

    def propose_decomposition(
        self,
        goal_id: str,
        outline: Any = None,
    ) -> Dict[str, Any]:
        snapshot = self.store.read()
        goal = self._get_goal(snapshot, goal_id)
        self._require_mutable_goal(goal)
        if outline is None:
            payload: Any = deterministic_outline(goal)
            default_source = "deterministic_template"
        else:
            payload = (
                {"milestones": list(outline), "source": "user_supplied"}
                if isinstance(outline, Sequence)
                and not isinstance(outline, (str, bytes, Mapping))
                else dict(outline)
                if isinstance(outline, Mapping)
                else outline
            )
            default_source = "user_supplied"
        validation = self._validate_outline_for_goal(snapshot, goal, payload)
        context_evidence = self._context_for_decomposition(goal)
        source = str(
            (payload.get("source") if isinstance(payload, Mapping) else "")
            or default_source
        )
        moment = self._now()
        with self.store.transaction() as document:
            current_goal = self._get_goal(document, goal_id)
            self._require_mutable_goal(current_goal)
            proposal_id = new_id("prop", (document.get("proposals") or {}).keys())
            record = {
                "id": proposal_id,
                "kind": DECOMPOSITION_KIND,
                "goal_id": goal_id,
                "goal_title": str(current_goal.get("title") or ""),
                "status": PROPOSAL_PROPOSED,
                "source": source,
                "outline": copy.deepcopy(payload),
                "normalized": copy.deepcopy(validation["normalized"]),
                "validation": {
                    "valid": bool(validation["valid"]),
                    "errors": copy.deepcopy(validation["errors"]),
                    "warnings": copy.deepcopy(validation["warnings"]),
                },
                "context_evidence": copy.deepcopy(context_evidence),
                "requires_review": True,
                "auto_executed": False,
                "auto_approved": False,
                "accepted_milestone_ids": [],
                "accepted_task_ids": [],
                "accepted_suggested_only": [],
                "accepted_at": 0.0,
                "rejected_at": 0.0,
                "rejection_reason": "",
                "created_at": moment,
                "created_at_iso": iso_utc(moment),
                "updated_at": moment,
                "updated_at_iso": iso_utc(moment),
            }
            document.setdefault("proposals", {})[proposal_id] = record
            self._audit(
                document,
                "proposal_created",
                moment,
                proposal_id=proposal_id,
                goal_id=goal_id,
                source=source,
                valid=bool(validation["valid"]),
                errors=len(validation["errors"]),
                warnings=len(validation["warnings"]),
            )
            return copy.deepcopy(record)

    def list_proposals(
        self, *, goal_id: str = "", status: str = ""
    ) -> List[Dict[str, Any]]:
        document = self.store.read()
        items = [
            copy.deepcopy(proposal)
            for proposal in (document.get("proposals") or {}).values()
            if isinstance(proposal, Mapping)
            and (not goal_id or str(proposal.get("goal_id") or "") == goal_id)
            and (not status or str(proposal.get("status") or "") == status)
        ]
        items.sort(
            key=lambda p: (
                -float(p.get("created_at") or 0.0),
                str(p.get("id") or ""),
            )
        )
        return items

    def get_proposal(self, proposal_id: str) -> Dict[str, Any]:
        document = self.store.read()
        proposal = (document.get("proposals") or {}).get(str(proposal_id or ""))
        if not isinstance(proposal, Mapping):
            raise ProposalNotFoundError(f"Proposal not found: {proposal_id}")
        return copy.deepcopy(proposal)  # type: ignore[arg-type]

    def edit_proposal(self, proposal_id: str, outline: Any) -> Dict[str, Any]:
        snapshot = self.store.read()
        proposal = (snapshot.get("proposals") or {}).get(str(proposal_id or ""))
        if not isinstance(proposal, Mapping):
            raise ProposalNotFoundError(f"Proposal not found: {proposal_id}")
        if proposal.get("status") != PROPOSAL_PROPOSED:
            raise GoalValidationError(
                f"Proposal {proposal_id} is {proposal.get('status')}; only proposed "
                "proposals can be edited"
            )
        goal = self._get_goal(snapshot, str(proposal.get("goal_id") or ""))
        self._require_mutable_goal(goal)
        payload: Any = (
            {"milestones": list(outline), "source": "user_edited"}
            if isinstance(outline, Sequence)
            and not isinstance(outline, (str, bytes, Mapping))
            else {**dict(outline), "source": "user_edited"}
            if isinstance(outline, Mapping)
            else outline
        )
        validation = self._validate_outline_for_goal(snapshot, goal, payload)
        context_evidence = self._context_for_decomposition(goal)
        moment = self._now()
        with self.store.transaction() as document:
            current = (document.get("proposals") or {}).get(proposal_id)
            if not isinstance(current, Mapping):
                raise ProposalNotFoundError(f"Proposal not found: {proposal_id}")
            if current.get("status") != PROPOSAL_PROPOSED:
                raise GoalValidationError(
                    f"Proposal {proposal_id} is {current.get('status')}; only proposed "
                    "proposals can be edited"
                )
            self._require_mutable_goal(
                self._get_goal(document, str(current.get("goal_id") or ""))
            )
            current["outline"] = copy.deepcopy(payload)
            current["normalized"] = copy.deepcopy(validation["normalized"])
            current["validation"] = {
                "valid": bool(validation["valid"]),
                "errors": copy.deepcopy(validation["errors"]),
                "warnings": copy.deepcopy(validation["warnings"]),
            }
            current["context_evidence"] = copy.deepcopy(context_evidence)
            current["source"] = "user_edited"
            current["updated_at"] = moment
            current["updated_at_iso"] = iso_utc(moment)
            self._audit(
                document,
                "proposal_edited",
                moment,
                proposal_id=proposal_id,
                goal_id=str(current.get("goal_id") or ""),
                valid=bool(validation["valid"]),
                errors=len(validation["errors"]),
            )
            return copy.deepcopy(dict(current))

    def reject_proposal(
        self, proposal_id: str, *, reason: str = ""
    ) -> Dict[str, Any]:
        moment = self._now()
        with self.store.transaction() as document:
            proposal = (document.get("proposals") or {}).get(str(proposal_id or ""))
            if not isinstance(proposal, Mapping):
                raise ProposalNotFoundError(f"Proposal not found: {proposal_id}")
            if proposal.get("status") != PROPOSAL_PROPOSED:
                raise GoalValidationError(
                    f"Proposal {proposal_id} is {proposal.get('status')}; only "
                    "proposed proposals can be rejected"
                )
            proposal["status"] = PROPOSAL_REJECTED
            proposal["rejected_at"] = moment
            proposal["rejected_at_iso"] = iso_utc(moment)
            proposal["rejection_reason"] = str(reason or "").strip()
            proposal["updated_at"] = moment
            proposal["updated_at_iso"] = iso_utc(moment)
            self._audit(
                document,
                "proposal_rejected",
                moment,
                proposal_id=proposal_id,
                goal_id=str(proposal.get("goal_id") or ""),
                reason=str(reason or "").strip(),
                auto_modified=False,
            )
            return {
                "proposal": copy.deepcopy(dict(proposal)),
                "accepted": False,
                "auto_executed": False,
            }

    def accept_proposal(self, proposal_id: str) -> Dict[str, Any]:
        snapshot = self.store.read()
        proposal = (snapshot.get("proposals") or {}).get(str(proposal_id or ""))
        if not isinstance(proposal, Mapping):
            raise ProposalNotFoundError(f"Proposal not found: {proposal_id}")
        if proposal.get("status") != PROPOSAL_PROPOSED:
            raise GoalValidationError(
                f"Proposal {proposal_id} is {proposal.get('status')}; only proposed "
                "proposals can be accepted"
            )
        validation = proposal.get("validation") or {}
        if not bool(validation.get("valid")):
            errors = validation.get("errors") or []
            first = errors[0].get("message") if errors and isinstance(errors[0], Mapping) else ""
            raise GoalValidationError(
                "Proposal has validation errors and cannot be accepted"
                + (f": {first}" if first else "")
            )
        goal_id = str(proposal.get("goal_id") or "")
        goal = self._get_goal(snapshot, goal_id)
        self._require_mutable_goal(goal)
        normalized = proposal.get("normalized") or {}
        milestones_payload = list(normalized.get("milestones") or [])
        if not milestones_payload:
            raise GoalValidationError("Proposal contains no milestones to accept")

        # Validate every planned Mission 11 task before creating anything.
        planned_tasks: List[Dict[str, Any]] = []
        for ms in milestones_payload:
            for task in ms.get("tasks") or []:
                if task.get("plan"):
                    planned_tasks.append(task)
        if planned_tasks and self.task_service is None:
            raise GoalValidationError(
                "Proposal includes planned tasks but the Mission 11 task service "
                "is unavailable; no draft tasks can be created"
            )
        for task in planned_tasks:
            descriptions = task.get("plan_action_descriptions") or {}
            actions = _normalize_actions_for_planner(task.get("plan") or {}, descriptions)
            project = str(task.get("project") or "") or (
                str((goal.get("project_slugs") or [""])[0] or "")
            )
            try:
                self.task_service._planner.plan(
                    str(task.get("description") or ""),
                    plan_data={"actions": actions},
                    tools=getattr(self.task_service, "_tool_map", {}),
                    project=project,
                    context=self.context_engine,
                )
            except Exception as exc:  # noqa: BLE001 - convert to validation error
                raise GoalValidationError(
                    f"Task {task.get('title')!r} plan is invalid for Mission 11: {exc}"
                ) from exc

        moment = self._now()
        with self.store.transaction() as document:
            current = (document.get("proposals") or {}).get(proposal_id)
            if not isinstance(current, Mapping):
                raise ProposalNotFoundError(f"Proposal not found: {proposal_id}")
            if current.get("status") != PROPOSAL_PROPOSED:
                raise GoalValidationError(
                    f"Proposal {proposal_id} is {current.get('status')}; only proposed "
                    "proposals can be accepted"
                )
            current_goal = self._get_goal(document, goal_id)
            self._require_mutable_goal(current_goal)
            existing_ms = self._milestones_for_goal(document, goal_id)
            next_order = max(
                (int(ms.get("order") or 0) for ms in existing_ms), default=0
            ) + 1
            accepted_ms_ids: List[str] = []
            accepted_task_ids: List[str] = []
            accepted_suggested_only: List[Dict[str, Any]] = []
            created_tasks: List[Dict[str, Any]] = []
            for offset, ms in enumerate(milestones_payload):
                milestone_id = new_id(
                    "ms", (document.get("milestones") or {}).keys()
                )
                suggested: List[Dict[str, Any]] = []
                for task in ms.get("tasks") or []:
                    entry: Dict[str, Any] = {
                        "key": str(task.get("key") or ""),
                        "title": str(task.get("title") or ""),
                        "description": str(task.get("description") or ""),
                        "estimated_minutes": task.get("estimated_minutes"),
                        "depends_on": list(task.get("depends_on") or []),
                        "requires_review": bool(task.get("requires_review", True)),
                        "task_id": "",
                        "execution": "SUGGESTED_ONLY_NOT_A_TASK",
                    }
                    if task.get("plan"):
                        descriptions = task.get("plan_action_descriptions") or {}
                        actions = _normalize_actions_for_planner(
                            task.get("plan") or {}, descriptions
                        )
                        project = str(task.get("project") or "") or (
                            str((current_goal.get("project_slugs") or [""])[0] or "")
                        )
                        try:
                            bundle = self.task_service.plan(
                                str(task.get("description") or ""),
                                plan_data={"actions": actions},
                                project=project,
                                context=self.context_engine,
                            )
                        except Exception as exc:  # noqa: BLE001 - abort tx
                            raise GoalValidationError(
                                f"Mission 11 rejected draft plan for "
                                f"{task.get('title')!r}: {exc}"
                            ) from exc
                        new_task_id = str(bundle.get("task_id") or "")
                        entry["task_id"] = new_task_id
                        entry["task_state"] = str(bundle.get("state") or "")
                        entry["execution"] = "DRAFT_ONLY_REQUIRES_USER_APPROVAL_AND_RUN"
                        accepted_task_ids.append(new_task_id)
                        if new_task_id and new_task_id not in (
                            current_goal.get("task_ids") or []
                        ):
                            current_goal["task_ids"] = [
                                *(current_goal.get("task_ids") or []),
                                new_task_id,
                            ]
                        created_tasks.append(
                            {
                                "task_id": new_task_id,
                                "state": str(bundle.get("state") or ""),
                                "title": str(task.get("title") or ""),
                                "execution": "NOT_EXECUTED",
                                "auto_executed": False,
                                "auto_approved": False,
                                "requires_user_approval_and_run": True,
                            }
                        )
                    else:
                        accepted_suggested_only.append(
                            {
                                "milestone_key": str(ms.get("key") or ""),
                                "key": str(task.get("key") or ""),
                                "title": str(task.get("title") or ""),
                                "execution": "SUGGESTED_ONLY_NOT_A_TASK",
                            }
                        )
                    suggested.append(entry)
                ms_record = {
                    "id": milestone_id,
                    "goal_id": goal_id,
                    "title": str(ms.get("title") or ""),
                    "description": str(ms.get("description") or ""),
                    "order": next_order + offset,
                    "status": MILESTONE_PENDING,
                    "target_date": ms.get("target_date") or None,
                    "target_date_epoch": float(ms.get("target_date_epoch") or 0.0),
                    "estimated_minutes": ms.get("estimated_minutes"),
                    "suggested_tasks": suggested,
                    "completion_evidence": [],
                    "linked_task_ids": [
                        item["task_id"] for item in suggested if item.get("task_id")
                    ],
                    "proposal_id": proposal_id,
                    "source": "accepted_proposal",
                    "requires_review": bool(ms.get("requires_review", True)),
                    "created_at": moment,
                    "created_at_iso": iso_utc(moment),
                    "updated_at": moment,
                    "completed_at": 0.0,
                }
                document.setdefault("milestones", {})[milestone_id] = ms_record
                accepted_ms_ids.append(milestone_id)
            current["status"] = PROPOSAL_ACCEPTED
            current["accepted_at"] = moment
            current["accepted_at_iso"] = iso_utc(moment)
            current["accepted_milestone_ids"] = accepted_ms_ids
            current["accepted_task_ids"] = accepted_task_ids
            current["accepted_suggested_only"] = accepted_suggested_only
            current["updated_at"] = moment
            current["updated_at_iso"] = iso_utc(moment)
            current_goal["updated_at"] = moment
            current_goal["updated_at_iso"] = iso_utc(moment)
            self._audit(
                document,
                "proposal_accepted",
                moment,
                proposal_id=proposal_id,
                goal_id=goal_id,
                milestone_ids=accepted_ms_ids,
                task_ids=accepted_task_ids,
                auto_executed=False,
                auto_approved=False,
            )
            return {
                "proposal": copy.deepcopy(dict(current)),
                "accepted": True,
                "goal_id": goal_id,
                "milestone_ids": accepted_ms_ids,
                "task_ids": accepted_task_ids,
                "created_tasks": created_tasks,
                "suggested_only": accepted_suggested_only,
                "auto_executed": False,
                "auto_approved": False,
                "execution": "NOT_EXECUTED",
                "note": (
                    "Accepted milestones were recorded and planned tasks were "
                    "created only as Mission 11 drafts. Nothing was approved or "
                    "executed automatically."
                ),
            }

    # -- priority transparency and user overrides --------------------------

    def set_priority_override(
        self, task_id: str, priority: Any, *, reason: str = ""
    ) -> Dict[str, Any]:
        clean_task = str(task_id or "").strip()
        if not clean_task:
            raise GoalValidationError("task_id must not be empty")
        value = validate_priority(priority)
        if self.task_service is None:
            raise GoalValidationError(
                "Mission 11 task service is unavailable; cannot verify task "
                f"{clean_task}"
            )
        self._require_task_exists(clean_task)
        moment = self._now()
        with self.store.transaction() as document:
            overrides = document.setdefault("task_overrides", {})
            previous = overrides.get(clean_task)
            previous_priority = (
                previous.get("priority") if isinstance(previous, Mapping) else None
            )
            record = {
                "task_id": clean_task,
                "priority": value,
                "priority_label": priority_label(value),
                "reason": str(reason or "").strip(),
                "updated_at": moment,
                "updated_at_iso": iso_utc(moment),
                "source": "user_override",
            }
            overrides[clean_task] = record
            self._audit(
                document,
                "task_priority_override",
                moment,
                task_id=clean_task,
                priority=value,
                previous=previous_priority,
                reason=str(reason or "").strip(),
                source="user_override",
            )
            return copy.deepcopy(record)

    def clear_priority_override(self, task_id: str) -> Dict[str, Any]:
        clean_task = str(task_id or "").strip()
        moment = self._now()
        with self.store.transaction() as document:
            overrides = document.setdefault("task_overrides", {})
            existing = overrides.pop(clean_task, None)
            if existing is None:
                return {"task_id": clean_task, "cleared": False}
            self._audit(
                document,
                "task_priority_override_cleared",
                moment,
                task_id=clean_task,
                previous=existing.get("priority"),
                reason="",
                source="user_override",
            )
            return {
                "task_id": clean_task,
                "cleared": True,
                "previous_priority": existing.get("priority"),
            }

    def priority_overrides(self) -> Dict[str, Any]:
        document = self.store.read()
        return copy.deepcopy(dict(document.get("task_overrides") or {}))

    def _priority_candidates(
        self,
        document: Mapping[str, Any],
        bundles: Mapping[str, Mapping[str, Any]],
        findings: Sequence[Mapping[str, Any]],
        *,
        goal_id: str = "",
        project: str = "",
        include_tasks: bool = True,
    ) -> List[Dict[str, Any]]:
        candidates: List[Dict[str, Any]] = []
        overrides = document.get("task_overrides") or {}
        goals = [
            g
            for g in (document.get("goals") or {}).values()
            if isinstance(g, Mapping)
            and str(g.get("status") or "") == GOAL_STATUS_ACTIVE
            and (not goal_id or str(g.get("id") or "") == goal_id)
        ]
        goals.sort(key=lambda g: str(g.get("id") or ""))
        covered_tasks: set[str] = set()
        for goal in goals:
            gid = str(goal.get("id") or "")
            slugs = self._goal_project_slugs(goal, bundles)
            if project and project not in slugs:
                continue
            goal_findings = self._findings_for_goal(goal, findings, bundles)
            confirmed = self._confirmed_blockers(goal_findings)
            goal_blocked = bool(confirmed)
            base_project = slugs[0] if slugs else ""
            candidates.append(
                {
                    "id": gid,
                    "kind": "goal",
                    "title": str(goal.get("title") or ""),
                    "goal_id": gid,
                    "milestone_id": "",
                    "task_id": "",
                    "project": base_project,
                    "user_priority": int(goal.get("priority") or DEFAULT_PRIORITY),
                    "user_priority_source": "user_defined_goal_priority",
                    "goal_priority": int(goal.get("priority") or DEFAULT_PRIORITY),
                    "deadline_epoch": float(goal.get("target_date_epoch") or 0.0),
                    "blocked": goal_blocked,
                    "dependencies_remaining": 0,
                    "unlocks": 0,
                    "estimated_minutes": None,
                }
            )
            for ms in self._milestones_for_goal(document, gid):
                if str(ms.get("status") or "") != MILESTONE_PENDING:
                    continue
                candidates.append(
                    {
                        "id": str(ms.get("id") or ""),
                        "kind": "milestone",
                        "title": str(ms.get("title") or ""),
                        "goal_id": gid,
                        "milestone_id": str(ms.get("id") or ""),
                        "task_id": "",
                        "project": base_project,
                        "user_priority": None,
                        "goal_priority": int(goal.get("priority") or DEFAULT_PRIORITY),
                        "deadline_epoch": float(ms.get("target_date_epoch") or 0.0),
                        "blocked": goal_blocked,
                        "dependencies_remaining": 0,
                        "unlocks": 0,
                        "estimated_minutes": ms.get("estimated_minutes"),
                    }
                )
            if include_tasks:
                for task_id in goal.get("task_ids") or []:
                    key = str(task_id)
                    if key in covered_tasks:
                        continue
                    bundle = bundles.get(key)
                    if not bundle:
                        continue
                    if str(bundle.get("state") or "") in {
                        "COMPLETED",
                        "FAILED",
                        "CANCELLED",
                        "PARTIALLY_COMPLETED",
                    }:
                        continue
                    covered_tasks.add(key)
                    override = overrides.get(key)
                    task_blocked = any(
                        str(item.get("task_id") or "") == key
                        and str(item.get("classification") or "") == "confirmed_blocker"
                        for item in goal_findings
                    )
                    candidates.append(
                        {
                            "id": key,
                            "kind": "task",
                            "title": str(bundle.get("goal") or key),
                            "goal_id": gid,
                            "milestone_id": "",
                            "task_id": key,
                            "project": str(bundle.get("project") or base_project),
                            "user_priority": None,
                            "override_priority": (
                                override.get("priority")
                                if isinstance(override, Mapping)
                                else None
                            ),
                            "override_reason": (
                                override.get("reason")
                                if isinstance(override, Mapping)
                                else ""
                            ),
                            "goal_priority": int(goal.get("priority") or DEFAULT_PRIORITY),
                            "deadline_epoch": float(bundle.get("due_at") or 0.0),
                            "blocked": task_blocked,
                            "dependencies_remaining": 0,
                            "unlocks": 0,
                            "estimated_minutes": None,
                            "task_state": str(bundle.get("state") or ""),
                        }
                    )
        if include_tasks and not goal_id:
            for task_id, bundle in bundles.items():
                key = str(task_id)
                if key in covered_tasks:
                    continue
                if project and str(bundle.get("project") or "") != project:
                    continue
                if str(bundle.get("state") or "") in {
                    "COMPLETED",
                    "FAILED",
                    "CANCELLED",
                    "PARTIALLY_COMPLETED",
                }:
                    continue
                override = overrides.get(key)
                task_blocked = any(
                    str(item.get("task_id") or "") == key
                    and str(item.get("classification") or "") == "confirmed_blocker"
                    for item in findings
                )
                candidates.append(
                    {
                        "id": key,
                        "kind": "task",
                        "title": str(bundle.get("goal") or key),
                        "goal_id": "",
                        "milestone_id": "",
                        "task_id": key,
                        "project": str(bundle.get("project") or ""),
                        "user_priority": None,
                        "override_priority": (
                            override.get("priority")
                            if isinstance(override, Mapping)
                            else None
                        ),
                        "override_reason": (
                            override.get("reason")
                            if isinstance(override, Mapping)
                            else ""
                        ),
                        "goal_priority": None,
                        "deadline_epoch": float(bundle.get("due_at") or 0.0),
                        "blocked": task_blocked,
                        "dependencies_remaining": 0,
                        "unlocks": 0,
                        "estimated_minutes": None,
                        "task_state": str(bundle.get("state") or ""),
                    }
                )
        return candidates

    def priorities(
        self,
        *,
        goal_id: str = "",
        project: str = "",
        available_minutes: Any = None,
        include_tasks: bool = True,
    ) -> Dict[str, Any]:
        if available_minutes not in (None, ""):
            available_minutes = validate_estimated_minutes(available_minutes)
        document = self.store.read()
        if goal_id:
            self._get_goal(document, goal_id)
        bundles = self._task_bundles()
        findings = self._all_findings(self._ops_overview())
        candidates = self._priority_candidates(
            document,
            bundles,
            findings,
            goal_id=goal_id,
            project=project,
            include_tasks=include_tasks,
        )
        ranked = rank_items(
            candidates, now=self._now(), available_minutes=available_minutes
        )
        return {
            "kind": "priority_ranking",
            "generated_at": iso_utc(self._now()),
            "goal_id": goal_id,
            "project": project,
            "include_tasks": bool(include_tasks),
            "counts": {
                "items": len(ranked["items"]),
                "goals": sum(1 for item in ranked["items"] if item["kind"] == "goal"),
                "milestones": sum(
                    1 for item in ranked["items"] if item["kind"] == "milestone"
                ),
                "tasks": sum(1 for item in ranked["items"] if item["kind"] == "task"),
            },
            **ranked,
        }


    # -- daily execution planning -----------------------------------------

    def _daily_candidates(
        self,
        document: Mapping[str, Any],
        bundles: Mapping[str, Mapping[str, Any]],
        findings: Sequence[Mapping[str, Any]],
        *,
        goal_ids: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, Any]]:
        allowed_goals = {str(gid) for gid in (goal_ids or []) if str(gid)}
        candidates: List[Dict[str, Any]] = []
        covered_tasks: set[str] = set()
        for goal in sorted(
            (document.get("goals") or {}).values(),
            key=lambda g: str(g.get("id") or ""),
        ):
            if not isinstance(goal, Mapping):
                continue
            if str(goal.get("status") or "") != GOAL_STATUS_ACTIVE:
                continue
            gid = str(goal.get("id") or "")
            if allowed_goals and gid not in allowed_goals:
                continue
            slugs = self._goal_project_slugs(goal, bundles)
            base_project = slugs[0] if slugs else ""
            goal_findings = self._findings_for_goal(goal, findings, bundles)
            confirmed = self._confirmed_blockers(goal_findings)
            possible = [
                item
                for item in goal_findings
                if str(item.get("classification") or "") == "possible_risk"
            ]
            base_blockers = [
                f"[{item.get('kind')}] {item.get('title')}: {item.get('reason')}"
                for item in confirmed
            ]
            base_uncertainties = [
                f"possible risk from Mission 13: [{item.get('kind')}] {item.get('title')}"
                for item in possible
            ]
            for ms in self._milestones_for_goal(document, gid):
                if str(ms.get("status") or "") != MILESTONE_PENDING:
                    continue
                ms_id = str(ms.get("id") or "")
                suggestions = [
                    entry
                    for entry in (ms.get("suggested_tasks") or [])
                    if isinstance(entry, Mapping)
                ]
                by_key = {
                    str(entry.get("key") or ""): entry
                    for entry in suggestions
                    if str(entry.get("key") or "")
                }
                added_for_milestone = 0
                for index, entry in enumerate(suggestions, start=1):
                    key = str(entry.get("key") or f"t{index}")
                    task_id = str(entry.get("task_id") or "")
                    bundle = bundles.get(task_id) if task_id else None
                    if task_id and bundle is None:
                        task_id = ""
                    if task_id:
                        state = str(bundle.get("state") or "")
                        if state in {
                            "COMPLETED",
                            "FAILED",
                            "CANCELLED",
                            "PARTIALLY_COMPLETED",
                        }:
                            continue
                        covered_tasks.add(task_id)
                    item_id = task_id or f"sug:{ms_id}:{key}"
                    deps: List[Dict[str, Any]] = []
                    uncertainties = list(base_uncertainties)
                    for dep_key in entry.get("depends_on") or []:
                        dep_text = str(dep_key)
                        target = by_key.get(dep_text)
                        target_task_id = str(target.get("task_id") or "") if target else ""
                        target_bundle = (
                            bundles.get(target_task_id) if target_task_id else None
                        )
                        resolved = bool(
                            target_bundle is not None
                            and task_is_verified_complete(target_bundle)
                        )
                        target_item_id = (
                            target_task_id
                            if target_task_id
                            else f"sug:{ms_id}:{dep_text}"
                        )
                        deps.append(
                            {
                                "key": dep_text,
                                "item_id": target_item_id,
                                "task_id": target_task_id,
                                "resolved": resolved,
                            }
                        )
                        if target is None:
                            uncertainties.append(
                                f"dependency {dep_text!r} has no matching proposal task"
                            )
                    task_blockers = list(base_blockers)
                    if task_id:
                        for item in goal_findings:
                            if str(item.get("task_id") or "") == task_id and str(
                                item.get("classification") or ""
                            ) == "confirmed_blocker":
                                reason = f"[{item.get('kind')}] {item.get('title')}: {item.get('reason')}"
                                if reason not in task_blockers:
                                    task_blockers.append(reason)
                        summary = bundle.get("summary") or {}
                        pending = int(
                            summary.get("pending")
                            if summary.get("pending") is not None
                            else len(bundle.get("pending_approvals") or [])
                        )
                        pending_approvals = len(bundle.get("pending_approvals") or [])
                        if pending_approvals:
                            uncertainties.append(
                                f"task {task_id} has {pending_approvals} pending "
                                "approval(s) requiring explicit Mission 11 approval"
                            )
                        if pending and not pending_approvals:
                            uncertainties.append(
                                f"task {task_id} has {pending} unfinished action(s)"
                            )
                    candidates.append(
                        {
                            "id": item_id,
                            "item_id": item_id,
                            "kind": "task" if task_id else "suggested_task",
                            "title": str(entry.get("title") or entry.get("description") or item_id),
                            "description": str(entry.get("description") or ""),
                            "goal_id": gid,
                            "milestone_id": ms_id,
                            "task_id": task_id,
                            "project": str((bundle or {}).get("project") or base_project),
                            "expected_outcome": str(
                                entry.get("description")
                                or entry.get("title")
                                or "Complete the suggested task"
                            ),
                            "estimated_minutes": entry.get("estimated_minutes"),
                            "deadline_epoch": float((bundle or {}).get("due_at") or 0.0),
                            "dependencies": deps,
                            "dependencies_remaining": sum(
                                1 for dep in deps if not dep.get("resolved")
                            ),
                            "blocked": bool(task_blockers),
                            "blocker_reasons": task_blockers,
                            "base_uncertainties": uncertainties,
                            "execution": (
                                "DRAFT_ONLY_REQUIRES_USER_APPROVAL_AND_RUN"
                                if task_id
                                else "SUGGESTED_ONLY_NOT_A_TASK"
                            ),
                            "user_priority": None,
                            "goal_priority": int(
                                goal.get("priority") or DEFAULT_PRIORITY
                            ),
                            "unlocks": 0,
                        }
                    )
                    added_for_milestone += 1
                if added_for_milestone == 0:
                    candidates.append(
                        {
                            "id": f"ms:{ms_id}",
                            "item_id": f"ms:{ms_id}",
                            "kind": "milestone",
                            "title": str(ms.get("title") or ""),
                            "description": str(ms.get("description") or ""),
                            "goal_id": gid,
                            "milestone_id": ms_id,
                            "task_id": "",
                            "project": base_project,
                            "expected_outcome": str(
                                ms.get("description")
                                or f"Complete milestone: {ms.get('title')}"
                            ),
                            "estimated_minutes": ms.get("estimated_minutes"),
                            "deadline_epoch": float(ms.get("target_date_epoch") or 0.0),
                            "dependencies": [],
                            "dependencies_remaining": 0,
                            "blocked": bool(confirmed),
                            "blocker_reasons": list(base_blockers),
                            "base_uncertainties": list(base_uncertainties),
                            "execution": (
                                "GOAL_MILESTONE_COMPLETION_REQUIRES_EVIDENCE"
                            ),
                            "user_priority": None,
                            "goal_priority": int(
                                goal.get("priority") or DEFAULT_PRIORITY
                            ),
                            "unlocks": 0,
                        }
                    )
            for task_id in goal.get("task_ids") or []:
                key = str(task_id)
                if key in covered_tasks:
                    continue
                bundle = bundles.get(key)
                if not bundle:
                    continue
                if str(bundle.get("state") or "") in {
                    "COMPLETED",
                    "FAILED",
                    "CANCELLED",
                    "PARTIALLY_COMPLETED",
                }:
                    continue
                covered_tasks.add(key)
                task_blockers = list(base_blockers)
                for item in goal_findings:
                    if str(item.get("task_id") or "") == key and str(
                        item.get("classification") or ""
                    ) == "confirmed_blocker":
                        reason = f"[{item.get('kind')}] {item.get('title')}: {item.get('reason')}"
                        if reason not in task_blockers:
                            task_blockers.append(reason)
                uncertainties = list(base_uncertainties)
                pending_approvals = len(bundle.get("pending_approvals") or [])
                if pending_approvals:
                    uncertainties.append(
                        f"task {key} has {pending_approvals} pending approval(s) "
                        "requiring explicit Mission 11 approval"
                    )
                candidates.append(
                    {
                        "id": key,
                        "item_id": key,
                        "kind": "task",
                        "title": str(bundle.get("goal") or key),
                        "description": str(bundle.get("goal") or ""),
                        "goal_id": gid,
                        "milestone_id": "",
                        "task_id": key,
                        "project": str(bundle.get("project") or base_project),
                        "expected_outcome": str(bundle.get("goal") or key),
                        "estimated_minutes": None,
                        "deadline_epoch": float(bundle.get("due_at") or 0.0),
                        "dependencies": [],
                        "dependencies_remaining": 0,
                        "blocked": bool(task_blockers),
                        "blocker_reasons": task_blockers,
                        "base_uncertainties": uncertainties,
                        "execution": "DRAFT_ONLY_REQUIRES_USER_APPROVAL_AND_RUN",
                        "user_priority": None,
                        "goal_priority": int(goal.get("priority") or DEFAULT_PRIORITY),
                        "unlocks": 0,
                    }
                )
        # Count how many candidates each item unlocks.
        unlocks: Dict[str, int] = {}
        for candidate in candidates:
            for dep in candidate.get("dependencies") or []:
                if not dep.get("resolved"):
                    target = str(dep.get("item_id") or "")
                    unlocks[target] = unlocks.get(target, 0) + 1
        for candidate in candidates:
            candidate["unlocks"] = unlocks.get(str(candidate["item_id"]), 0)
        candidates.sort(key=lambda item: str(item["item_id"]))
        return candidates

    def propose_daily_plan(
        self,
        *,
        date: Any = None,
        available_minutes: Any = None,
        goal_ids: Optional[Sequence[str]] = None,
        notes: str = "",
    ) -> Dict[str, Any]:
        moment = self._now()
        day = _resolve_day(date, moment)
        day_start, day_end = _day_bounds(day)
        if available_minutes not in (None, ""):
            availability = validate_estimated_minutes(available_minutes)
        else:
            availability = None
        document = self.store.read()
        if goal_ids:
            for gid in goal_ids:
                self._get_goal(document, str(gid))
        bundles = self._task_bundles()
        findings = self._all_findings(self._ops_overview())
        candidates = self._daily_candidates(
            document,
            bundles,
            findings,
            goal_ids=goal_ids,
        )
        ranking = rank_items(
            candidates, now=moment, available_minutes=availability
        )
        by_id = {str(item["item_id"]): item for item in candidates}
        plan_uncertainties: List[str] = []
        if availability is None:
            plan_uncertainties.append(
                "available time was not provided; availability is not assumed and "
                "capacity fit is unknown"
            )
        known_capacity = availability is not None
        remaining = float(availability) if known_capacity else None
        items: List[Dict[str, Any]] = []
        deferred: List[Dict[str, Any]] = []
        deferred_capacity = 0
        for evaluated in ranking["items"]:
            candidate = by_id.get(str(evaluated["id"]), {})
            uncertainties = list(candidate.get("base_uncertainties") or [])
            for item in evaluated.get("uncertainties") or []:
                if item not in uncertainties:
                    uncertainties.append(item)
            item: Dict[str, Any] = {
                "item_id": candidate.get("item_id", evaluated["id"]),
                "kind": candidate.get("kind", evaluated.get("kind", "")),
                "title": candidate.get("title", evaluated.get("title", "")),
                "description": candidate.get("description", ""),
                "goal_id": candidate.get("goal_id", ""),
                "milestone_id": candidate.get("milestone_id", ""),
                "task_id": candidate.get("task_id", ""),
                "project": candidate.get("project", ""),
                "expected_outcome": candidate.get("expected_outcome", ""),
                "estimated_minutes": candidate.get("estimated_minutes"),
                "deadline_epoch": candidate.get("deadline_epoch", 0.0),
                "deadline_iso": iso_utc(candidate.get("deadline_epoch")),
                "dependencies": copy.deepcopy(candidate.get("dependencies") or []),
                "dependencies_remaining": int(
                    candidate.get("dependencies_remaining") or 0
                ),
                "blocked": bool(candidate.get("blocked")),
                "blocker_reasons": list(candidate.get("blocker_reasons") or []),
                "uncertainties": uncertainties,
                "execution": candidate.get(
                    "execution", "NOT_EXECUTABLE_WITHOUT_MISSION_11"
                ),
                "rank": evaluated["rank"],
                "user_defined_priority": evaluated["user_defined_priority"],
                "system_calculated_priority": evaluated["system_calculated_priority"],
                "importance": evaluated["importance"],
                "urgency": evaluated["urgency"],
                "recommended_priority": evaluated["recommended_priority"],
                "ai_recommendation": None,
                "auto_executed": False,
                "proof_of_execution": False,
            }
            reason = ""
            if item["blocked"]:
                reason = "blocked: " + "; ".join(item["blocker_reasons"] or ["recorded blocker"])
            elif item["dependencies_remaining"] > 0:
                pending_deps = [
                    str(dep.get("key") or dep.get("item_id") or "")
                    for dep in item["dependencies"]
                    if not dep.get("resolved")
                ]
                reason = (
                    f"waiting on {item['dependencies_remaining']} unresolved "
                    "dependency(ies): " + ", ".join(pending_deps)
                )
            elif known_capacity:
                est = item["estimated_minutes"]
                if est is not None:
                    est_value = float(est)
                    if est_value <= float(remaining or 0.0) + 1e-9:
                        remaining = float(remaining or 0.0) - est_value
                    else:
                        reason = (
                            f"insufficient remaining available time: needs "
                            f"{est_value:g} min, {max(float(remaining or 0.0), 0.0):g} "
                            "min remaining"
                        )
                        deferred_capacity += 1
                elif float(remaining or 0.0) > 0:
                    if "effort is unknown; capacity fit cannot be verified" not in item["uncertainties"]:
                        item["uncertainties"].append(
                            "effort is unknown; capacity fit cannot be verified"
                        )
                else:
                    reason = (
                        "no remaining available time and effort estimate is unknown"
                    )
                    deferred_capacity += 1
            if reason:
                deferred_entry = dict(item)
                deferred_entry["deferred"] = True
                deferred_entry["defer_reason"] = reason
                deferred.append(deferred_entry)
            else:
                items.append(item)
        for index, item in enumerate(items, start=1):
            item["rank"] = index
        planned_known = round(
            sum(
                float(item["estimated_minutes"])
                for item in items
                if item.get("estimated_minutes") is not None
            ),
            2,
        )
        within: Optional[bool]
        remaining_out: Optional[float]
        if known_capacity:
            within = planned_known <= float(availability or 0.0) + 1e-9
            remaining_out = round(max(float(availability or 0.0) - planned_known, 0.0), 2)
        else:
            within = None
            remaining_out = None
        active_goal_ids = sorted(
            {
                str(g.get("id") or "")
                for g in (document.get("goals") or {}).values()
                if isinstance(g, Mapping)
                and str(g.get("status") or "") == GOAL_STATUS_ACTIVE
                and (not goal_ids or str(g.get("id") or "") in {str(x) for x in goal_ids})
            }
        )
        plan_id = new_id("dp", (document.get("daily_plans") or {}).keys())
        plan = {
            "id": plan_id,
            "kind": "daily_plan",
            "date": day,
            "day_start_epoch": day_start,
            "status": DAILY_PLAN_PROPOSED,
            "items": items,
            "deferred": deferred,
            "availability_minutes": float(availability) if known_capacity else None,
            "availability_known": known_capacity,
            "within_availability": within,
            "planned_minutes_known": planned_known,
            "remaining_minutes": remaining_out,
            "deferred_for_capacity": deferred_capacity,
            "overload_prevented": bool(deferred_capacity > 0),
            "uncertainties": plan_uncertainties,
            "notes": str(notes or "").strip(),
            "basis": {
                "active_goal_ids": active_goal_ids,
                "candidates_considered": len(candidates),
                "pending_milestones": sum(
                    1 for item in candidates if item.get("kind") == "milestone"
                ),
                "linked_or_suggested_tasks": sum(
                    1 for item in candidates if item.get("kind") in ("task", "suggested_task")
                ),
                "ops_findings_matched": len(findings),
                "availability_provided": known_capacity,
                "sources": [
                    "goals_store",
                    "mission11_tasks",
                    "mission13_operations_findings",
                ],
                "priority_policy": ranking.get("ranking_policy", ""),
            },
            "requires_user_review": True,
            "created_at": moment,
            "created_at_iso": iso_utc(moment),
            "updated_at": moment,
            "updated_at_iso": iso_utc(moment),
            "accepted_at": 0.0,
            "auto_executed": False,
            "auto_approved": False,
            "proof_of_execution": False,
            "note": (
                "A daily plan is a proposal, not proof of execution. No task is "
                "approved, run or completed by generating or accepting this plan."
            ),
        }
        with self.store.transaction() as stored:
            stored.setdefault("daily_plans", {})[plan_id] = plan
            self._audit(
                stored,
                "daily_plan_proposed",
                moment,
                plan_id=plan_id,
                date=day,
                items=len(items),
                deferred=len(deferred),
                availability_known=known_capacity,
            )
        return copy.deepcopy(plan)

    def list_daily_plans(self, *, date: str = "") -> List[Dict[str, Any]]:
        document = self.store.read()
        items = [
            copy.deepcopy(plan)
            for plan in (document.get("daily_plans") or {}).values()
            if isinstance(plan, Mapping) and (not date or str(plan.get("date") or "") == str(date))
        ]
        items.sort(
            key=lambda plan: (
                -float(plan.get("created_at") or 0.0),
                str(plan.get("id") or ""),
            )
        )
        return items

    def get_daily_plan(self, plan_id: str) -> Dict[str, Any]:
        document = self.store.read()
        plan = (document.get("daily_plans") or {}).get(str(plan_id or ""))
        if not isinstance(plan, Mapping):
            raise DailyPlanNotFoundError(f"Daily plan not found: {plan_id}")
        return copy.deepcopy(plan)  # type: ignore[arg-type]

    def accept_daily_plan(self, plan_id: str) -> Dict[str, Any]:
        moment = self._now()
        with self.store.transaction() as document:
            plan = (document.get("daily_plans") or {}).get(str(plan_id or ""))
            if not isinstance(plan, Mapping):
                raise DailyPlanNotFoundError(f"Daily plan not found: {plan_id}")
            if plan.get("status") != DAILY_PLAN_PROPOSED:
                raise GoalValidationError(
                    f"Daily plan {plan_id} is {plan.get('status')}; only proposed "
                    "plans can be accepted"
                )
            plan["status"] = DAILY_PLAN_ACCEPTED
            plan["accepted_at"] = moment
            plan["accepted_at_iso"] = iso_utc(moment)
            plan["updated_at"] = moment
            plan["updated_at_iso"] = iso_utc(moment)
            self._audit(
                document,
                "daily_plan_accepted",
                moment,
                plan_id=plan_id,
                date=str(plan.get("date") or ""),
                auto_executed=False,
                auto_approved=False,
            )
            return {
                "plan": copy.deepcopy(dict(plan)),
                "accepted": True,
                "auto_executed": False,
                "auto_approved": False,
                "note": (
                    "Accepting the plan does not approve or execute any Mission 11 "
                    "task. Execute tasks only through explicit Mission 11 approval "
                    "and run commands."
                ),
            }

    def edit_daily_plan(
        self,
        plan_id: str,
        *,
        order: Optional[Sequence[str]] = None,
        removed_item_ids: Optional[Sequence[str]] = None,
        deferred_item_ids: Optional[Sequence[str]] = None,
        restored_item_ids: Optional[Sequence[str]] = None,
        availability_minutes: Any = _UNSET,
        note: str = "",
    ) -> Dict[str, Any]:
        moment = self._now()
        with self.store.transaction() as document:
            plan = (document.get("daily_plans") or {}).get(str(plan_id or ""))
            if not isinstance(plan, Mapping):
                raise DailyPlanNotFoundError(f"Daily plan not found: {plan_id}")
            if plan.get("status") != DAILY_PLAN_PROPOSED:
                raise GoalValidationError(
                    f"Daily plan {plan_id} is {plan.get('status')}; only proposed "
                    "plans can be edited"
                )
            items = [dict(item) for item in (plan.get("items") or []) if isinstance(item, Mapping)]
            deferred = [
                dict(item) for item in (plan.get("deferred") or []) if isinstance(item, Mapping)
            ]
            item_ids = {str(item.get("item_id") or "") for item in items}
            deferred_ids = {str(item.get("item_id") or "") for item in deferred}
            note_text = str(note or "").strip()

            def _move_to_deferred(ids: Sequence[str], reason: str) -> None:
                nonlocal items, deferred, item_ids, deferred_ids
                for raw_id in ids:
                    item_id = str(raw_id or "")
                    if not item_id:
                        continue
                    if item_id not in item_ids and item_id not in deferred_ids:
                        raise GoalValidationError(
                            f"Unknown plan item id: {item_id}"
                        )
                    if item_id not in item_ids:
                        continue
                    found = next(
                        item for item in items if str(item.get("item_id")) == item_id
                    )
                    items = [item for item in items if str(item.get("item_id")) != item_id]
                    item_ids.discard(item_id)
                    moved = dict(found)
                    moved["deferred"] = True
                    moved["defer_reason"] = reason
                    deferred.append(moved)
                    deferred_ids.add(item_id)

            _move_to_deferred(
                removed_item_ids or (),
                "removed by explicit user edit" + (f": {note_text}" if note_text else ""),
            )
            _move_to_deferred(
                deferred_item_ids or (),
                "deferred by explicit user edit" + (f": {note_text}" if note_text else ""),
            )
            for raw_id in restored_item_ids or ():
                item_id = str(raw_id or "")
                if item_id not in deferred_ids and item_id not in item_ids:
                    raise GoalValidationError(f"Unknown plan item id: {item_id}")
                if item_id not in deferred_ids:
                    continue
                found = next(
                    item for item in deferred if str(item.get("item_id")) == item_id
                )
                deferred = [item for item in deferred if str(item.get("item_id")) != item_id]
                deferred_ids.discard(item_id)
                restored = dict(found)
                restored.pop("deferred", None)
                restored.pop("defer_reason", None)
                items.append(restored)
                item_ids.add(item_id)
            if order is not None:
                order_ids = [str(value) for value in order]
                if len(order_ids) != len(set(order_ids)) or set(order_ids) != item_ids:
                    raise GoalValidationError(
                        "order must list every current plan item exactly once: "
                        + ", ".join(sorted(item_ids))
                    )
                order_map = {item_id: index for index, item_id in enumerate(order_ids)}
                items.sort(key=lambda item: order_map.get(str(item.get("item_id")), 0))
            for index, item in enumerate(items, start=1):
                item["rank"] = index
            availability_known = bool(plan.get("availability_known"))
            availability_value = plan.get("availability_minutes")
            if availability_minutes is not _UNSET:
                if availability_minutes in (None, ""):
                    availability_known = False
                    availability_value = None
                else:
                    availability_value = validate_estimated_minutes(
                        availability_minutes
                    )
                    availability_known = True
            planned_known = round(
                sum(
                    float(item["estimated_minutes"])
                    for item in items
                    if item.get("estimated_minutes") is not None
                ),
                2,
            )
            if availability_known and availability_value is not None:
                within = planned_known <= float(availability_value) + 1e-9
                remaining_out = round(
                    max(float(availability_value) - planned_known, 0.0), 2
                )
            else:
                within = None
                remaining_out = None
            plan["items"] = items
            plan["deferred"] = deferred
            plan["availability_known"] = availability_known
            plan["availability_minutes"] = (
                float(availability_value)
                if availability_known and availability_value is not None
                else None
            )
            plan["planned_minutes_known"] = planned_known
            plan["within_availability"] = within
            plan["remaining_minutes"] = remaining_out
            plan["updated_at"] = moment
            plan["updated_at_iso"] = iso_utc(moment)
            self._audit(
                document,
                "daily_plan_edited",
                moment,
                plan_id=plan_id,
                date=str(plan.get("date") or ""),
                item_ids=[str(item.get("item_id")) for item in items],
                deferred_ids=[str(item.get("item_id")) for item in deferred],
                note=note_text,
                auto_modified_goals=False,
                auto_executed=False,
            )
            return {
                "plan": copy.deepcopy(dict(plan)),
                "edited": True,
                "auto_executed": False,
                "note": "Only this daily plan proposal was edited; goals and tasks were not changed.",
            }

    # -- focus sessions ----------------------------------------------------

    @staticmethod
    def _get_session(
        document: Mapping[str, Any], session_id: str
    ) -> Dict[str, Any]:
        session = (document.get("focus_sessions") or {}).get(str(session_id or ""))
        if not isinstance(session, Mapping):
            raise FocusSessionError(f"Focus session not found: {session_id}")
        return session  # type: ignore[return-value]

    def _focus_view(
        self, session: Mapping[str, Any], *, moment: float
    ) -> Dict[str, Any]:
        data = copy.deepcopy(dict(session))
        start = float(data.get("start_time") or 0.0)
        end = float(data.get("end_time") or 0.0)
        if str(data.get("state") or "") == FOCUS_ACTIVE and start > 0:
            elapsed = max(0.0, moment - start)
            data["elapsed_seconds"] = round(elapsed, 3)
            data["elapsed_minutes"] = round(elapsed / 60.0, 2)
            data["possibly_interrupted"] = bool(
                self.focus_stale_seconds > 0
                and elapsed > self.focus_stale_seconds
            )
        else:
            data["elapsed_seconds"] = round(
                max(float(data.get("duration_seconds") or 0.0), 0.0), 3
            )
            data["elapsed_minutes"] = round(
                float(data.get("duration_seconds") or 0.0) / 60.0, 2
            )
            data["possibly_interrupted"] = str(
                data.get("state") or ""
            ) == _FOCUS_INTERRUPTED
        data["outcome_is_verified"] = False
        data["task_auto_completed"] = False
        return data

    def start_focus(
        self,
        *,
        goal_id: str = "",
        milestone_id: str = "",
        task_id: str = "",
        project: str = "",
        notes: str = "",
    ) -> Dict[str, Any]:
        from openjarvis.memory.projects import ProjectSlugError, normalize_slug

        clean_goal = str(goal_id or "").strip()
        clean_ms = str(milestone_id or "").strip()
        clean_task = str(task_id or "").strip()
        clean_project = str(project or "").strip()
        if not any((clean_goal, clean_ms, clean_task, clean_project)):
            raise FocusSessionError(
                "A focus session must be associated with a goal, milestone, task "
                "or project"
            )
        if clean_project:
            try:
                clean_project = normalize_slug(clean_project)
            except ProjectSlugError as exc:
                raise GoalValidationError(str(exc)) from exc
        moment = self._now()
        with self.store.transaction() as document:
            if clean_ms:
                milestone = self._get_milestone(document, clean_ms)
                ms_goal_id = str(milestone.get("goal_id") or "")
                if clean_goal and clean_goal != ms_goal_id:
                    raise GoalValidationError(
                        f"Milestone {clean_ms} belongs to goal {ms_goal_id}, not "
                        f"{clean_goal}"
                    )
                clean_goal = ms_goal_id
            if clean_goal:
                goal = self._get_goal(document, clean_goal)
                self._require_mutable_goal(goal)
            if clean_task:
                bundle = self._require_task_exists(clean_task)
                if not clean_project and bundle and bundle.get("project"):
                    try:
                        clean_project = normalize_slug(str(bundle.get("project")))
                    except ProjectSlugError:
                        clean_project = str(bundle.get("project"))
            active = [
                session
                for session in (document.get("focus_sessions") or {}).values()
                if isinstance(session, Mapping)
                and str(session.get("state") or "") == FOCUS_ACTIVE
            ]
            if active:
                existing = sorted(
                    active, key=lambda s: float(s.get("start_time") or 0.0)
                )[0]
                raise FocusSessionError(
                    f"An active focus session already exists ({existing.get('id')}, "
                    f"started {existing.get('start_time_iso') or iso_utc(existing.get('start_time'))}). "
                    "Finish it explicitly with `jarvis focus finish` (use "
                    "--interrupted if it was interrupted) before starting another."
                )
            session_id = new_id("focus", (document.get("focus_sessions") or {}).keys())
            session = {
                "id": session_id,
                "state": FOCUS_ACTIVE,
                "goal_id": clean_goal,
                "milestone_id": clean_ms,
                "task_id": clean_task,
                "project": clean_project,
                "start_time": moment,
                "start_time_iso": iso_utc(moment),
                "end_time": 0.0,
                "end_time_iso": "",
                "duration_seconds": 0.0,
                "user_reported_outcome": "",
                "outcome_classification": "not_recorded",
                "notes": str(notes or "").strip(),
                "persisted": True,
                "created_at": moment,
                "created_at_iso": iso_utc(moment),
                "updated_at": moment,
                "updated_at_iso": iso_utc(moment),
                "auto_completed_tasks": False,
            }
            document.setdefault("focus_sessions", {})[session_id] = session
            self._audit(
                document,
                "focus_started",
                moment,
                session_id=session_id,
                goal_id=clean_goal,
                milestone_id=clean_ms,
                task_id=clean_task,
                project=clean_project,
            )
            view = self._focus_view(session, moment=moment)
            view["auto_executed"] = False
            view["auto_approved"] = False
            return view

    def focus_status(self, session_id: str = "") -> Dict[str, Any]:
        moment = self._now()
        document = self.store.read()
        if session_id:
            session = self._get_session(document, session_id)
            view = self._focus_view(session, moment=moment)
            return {
                "active": str(session.get("state") or "") == FOCUS_ACTIVE,
                "session": view,
                "active_sessions": sum(
                    1
                    for item in (document.get("focus_sessions") or {}).values()
                    if isinstance(item, Mapping)
                    and str(item.get("state") or "") == FOCUS_ACTIVE
                ),
                "task_auto_completed": False,
                "auto_executed": False,
            }
        active_sessions = [
            session
            for session in (document.get("focus_sessions") or {}).values()
            if isinstance(session, Mapping)
            and str(session.get("state") or "") == FOCUS_ACTIVE
        ]
        active_sessions.sort(key=lambda s: float(s.get("start_time") or 0.0))
        view = (
            self._focus_view(active_sessions[-1], moment=moment)
            if active_sessions
            else None
        )
        return {
            "active": bool(view),
            "session": view,
            "active_sessions": len(active_sessions),
            "persisted": bool(view),
            "possibly_interrupted": bool(
                view and view.get("possibly_interrupted")
            ),
            "task_auto_completed": False,
            "auto_executed": False,
            "note": (
                "An active session persisted across restart; finish it explicitly "
                "with `jarvis focus finish <id>` (add --interrupted if it was cut short)."
                if view
                else "No active focus session."
            ),
        }

    def finish_focus(
        self,
        session_id: str,
        *,
        outcome: str = "",
        notes: str = "",
        interrupted: bool = False,
    ) -> Dict[str, Any]:
        moment = self._now()
        with self.store.transaction() as document:
            session = self._get_session(document, session_id)
            if str(session.get("state") or "") != FOCUS_ACTIVE:
                raise FocusSessionError(
                    f"Focus session {session_id} is already {session.get('state')}; "
                    "only active sessions can be finished"
                )
            start = float(session.get("start_time") or moment)
            duration = max(0.0, moment - start)
            state = _FOCUS_INTERRUPTED if interrupted else FOCUS_COMPLETED
            clean_outcome = str(outcome or "").strip()
            clean_notes = str(notes or "").strip()
            session["state"] = state
            session["end_time"] = moment
            session["end_time_iso"] = iso_utc(moment)
            session["duration_seconds"] = round(duration, 3)
            session["duration_minutes"] = round(duration / 60.0, 2)
            session["user_reported_outcome"] = clean_outcome
            session["outcome_classification"] = (
                "user_reported_not_verified" if clean_outcome else "not_recorded"
            )
            if clean_notes:
                existing_notes = str(session.get("notes") or "").strip()
                session["notes"] = (
                    f"{existing_notes}\n{clean_notes}" if existing_notes else clean_notes
                )
            session["updated_at"] = moment
            session["updated_at_iso"] = iso_utc(moment)
            session["auto_completed_tasks"] = False
            self._audit(
                document,
                "focus_finished",
                moment,
                session_id=session_id,
                state=state,
                duration_seconds=round(duration, 3),
                goal_id=str(session.get("goal_id") or ""),
                task_id=str(session.get("task_id") or ""),
                task_auto_completed=False,
            )
            view = self._focus_view(session, moment=moment)
            view["auto_executed"] = False
            view["task_auto_completed"] = False
            view["progress_recorded"] = False
            view["note"] = (
                "The session outcome is user-reported and not independently verified. "
                "No task was completed and no goal progress was recorded automatically; "
                "record evidence explicitly with `jarvis progress update` or by "
                "completing a verified Mission 11 task."
            )
            return view

    def focus_history(
        self,
        *,
        limit: int = 50,
        goal_id: str = "",
        task_id: str = "",
    ) -> List[Dict[str, Any]]:
        moment = self._now()
        document = self.store.read()
        sessions = [
            session
            for session in (document.get("focus_sessions") or {}).values()
            if isinstance(session, Mapping)
            and (not goal_id or str(session.get("goal_id") or "") == goal_id)
            and (not task_id or str(session.get("task_id") or "") == task_id)
        ]
        sessions.sort(
            key=lambda s: (
                -float(s.get("start_time") or 0.0),
                str(s.get("id") or ""),
            )
        )
        try:
            count = max(1, min(int(limit), 500))
        except (TypeError, ValueError):
            count = 50
        return [self._focus_view(session, moment=moment) for session in sessions[:count]]


    # -- progress evidence -------------------------------------------------

    def _progress_for_goal(
        self,
        goal: Mapping[str, Any],
        document: Mapping[str, Any],
        bundles: Mapping[str, Mapping[str, Any]],
        moment: float,
        findings: Optional[Sequence[Mapping[str, Any]]] = None,
    ) -> Dict[str, Any]:
        goal_id = str(goal.get("id") or "")
        milestones = self._milestones_for_goal(document, goal_id)
        events = [
            event
            for event in (document.get("progress_events") or {}).values()
            if isinstance(event, Mapping)
            and str(event.get("goal_id") or "") == goal_id
        ]
        blockers = (
            self._findings_for_goal(goal, findings, bundles)
            if findings is not None
            else []
        )
        return compute_progress(
            goal,
            milestones,
            events,
            task_bundles=bundles,
            now=moment,
            blockers=blockers,
            stale_goal_days=self.stale_goal_days,
        )

    def record_progress(
        self,
        goal_id: str,
        *,
        note: str,
        classification: str = PROGRESS_USER_REPORTED,
        milestone_id: str = "",
        task_id: str = "",
        title: str = "",
        evidence: Optional[Sequence[Mapping[str, Any]]] = None,
    ) -> Dict[str, Any]:
        clean_note = str(note or "").strip()
        if not clean_note:
            raise GoalValidationError("A progress update requires a non-empty note")
        value = str(classification or PROGRESS_USER_REPORTED).strip().lower()
        if value == PROGRESS_VERIFIED:
            raise EvidenceError(
                "Verified progress cannot be self-declared. Verified progress is "
                "recorded only by completing a milestone with a verified Mission 11 "
                "task or by a linked verified task completion."
            )
        if value not in (PROGRESS_USER_REPORTED, PROGRESS_ESTIMATED):
            raise GoalValidationError(
                "classification must be user_reported_progress or "
                "estimated_progress; verified progress requires verified evidence"
            )
        clean_task = str(task_id or "").strip()
        if clean_task and self.task_service is not None:
            self._require_task_exists(clean_task)
        moment = self._now()
        with self.store.transaction() as document:
            goal = self._get_goal(document, goal_id)
            self._require_mutable_goal(goal)
            clean_ms = str(milestone_id or "").strip()
            if clean_ms:
                milestone = self._get_milestone(document, clean_ms)
                if str(milestone.get("goal_id") or "") != goal_id:
                    raise GoalValidationError(
                        f"Milestone {clean_ms} does not belong to goal {goal_id}"
                    )
            evidence_items: List[Dict[str, Any]] = []
            for item in evidence or ():
                if isinstance(item, Mapping):
                    entry = copy.deepcopy(dict(item))
                    entry.setdefault("verified", False)
                    entry.setdefault("recorded_at", moment)
                    evidence_items.append(entry)
            event_id = new_id("pe", (document.get("progress_events") or {}).keys())
            event = {
                "id": event_id,
                "goal_id": goal_id,
                "milestone_id": clean_ms,
                "task_id": clean_task,
                "kind": "progress_update",
                "classification": value,
                "title": str(title or "").strip() or clean_note[:80],
                "note": clean_note,
                "evidence": evidence_items,
                "provenance": "user_provided",
                "verified": False,
                "timestamp": moment,
                "timestamp_iso": iso_utc(moment),
            }
            document.setdefault("progress_events", {})[event_id] = event
            goal["updated_at"] = moment
            goal["updated_at_iso"] = iso_utc(moment)
            self._audit(
                document,
                "progress_recorded",
                moment,
                goal_id=goal_id,
                event_id=event_id,
                classification=value,
                verified=False,
                milestone_id=clean_ms,
                task_id=clean_task,
            )
            return {
                "progress_event": copy.deepcopy(event),
                "verified": False,
                "evidence_classification": value,
                "note": (
                    "Progress update recorded as explicitly reported by the user; "
                    "it is not independently verified."
                    if value == PROGRESS_USER_REPORTED
                    else "Progress update recorded as an explicit estimate; it is not verified."
                ),
            }

    def goal_progress(self, goal_id: str) -> Dict[str, Any]:
        moment = self._now()
        document = self.store.read()
        goal = self._get_goal(document, goal_id)
        bundles = self._task_bundles()
        findings = self._all_findings(self._ops_overview())
        progress = self._progress_for_goal(
            goal, document, bundles, moment, findings
        )
        return {
            "kind": "goal_progress",
            "generated_at": iso_utc(moment),
            "goal_id": goal_id,
            "goal_title": str(goal.get("title") or ""),
            "goal_status": str(goal.get("status") or ""),
            "priority": goal.get("priority"),
            "deterministic": True,
            "llm_used": False,
            **progress,
        }

    def progress_overview(
        self,
        *,
        include_completed: bool = True,
        include_archived: bool = False,
    ) -> Dict[str, Any]:
        moment = self._now()
        document = self.store.read()
        bundles = self._task_bundles()
        findings = self._all_findings(self._ops_overview())
        entries: List[Dict[str, Any]] = []
        for goal in sorted(
            (document.get("goals") or {}).values(),
            key=lambda g: (int(g.get("priority") or DEFAULT_PRIORITY), str(g.get("id") or "")),
        ):
            if not isinstance(goal, Mapping):
                continue
            status = str(goal.get("status") or "")
            if status == GOAL_STATUS_ARCHIVED and not include_archived:
                continue
            if status == GOAL_STATUS_COMPLETED and not include_completed:
                continue
            progress = self._progress_for_goal(
                goal, document, bundles, moment, findings
            )
            entries.append(
                {
                    "goal_id": str(goal.get("id") or ""),
                    "title": str(goal.get("title") or ""),
                    "level": str(goal.get("level") or ""),
                    "status": status,
                    "priority": goal.get("priority"),
                    "priority_label": priority_label(int(goal.get("priority") or DEFAULT_PRIORITY)),
                    "progress_status": progress.get("progress_status"),
                    "reliable": progress.get("reliable"),
                    "evidence_classification": progress.get("evidence_classification"),
                    "percent_calculated": False,
                    "milestones_total": progress.get("milestones_total"),
                    "milestones_completed": progress.get("milestones_completed"),
                    "verified_accomplishments": len(
                        progress.get("verified_accomplishments") or []
                    ),
                    "user_reported_progress": len(
                        progress.get("user_reported_progress") or []
                    ),
                    "estimated_progress": len(
                        progress.get("estimated_progress") or []
                    ),
                    "current_milestone": progress.get("current_milestone"),
                    "last_progress_update": progress.get("last_progress_update_iso"),
                    "stale": bool(progress.get("stale")),
                    "trend": progress.get("trend"),
                    "blockers": len(progress.get("current_blockers") or []),
                }
            )
        return {
            "kind": "progress_overview",
            "generated_at": iso_utc(moment),
            "deterministic": True,
            "llm_used": False,
            "read_only": True,
            "percent_calculated": False,
            "goals": entries,
            "counts": {
                "goals": len(entries),
                "goals_by_status": {
                    status: sum(1 for item in entries if item["status"] == status)
                    for status in GOAL_STATUSES
                },
                "with_verified_evidence": sum(
                    1
                    for item in entries
                    if item["evidence_classification"] == PROGRESS_VERIFIED
                ),
                "user_reported_only": sum(
                    1
                    for item in entries
                    if item["evidence_classification"] == PROGRESS_USER_REPORTED
                ),
                "estimated_only": sum(
                    1
                    for item in entries
                    if item["evidence_classification"] == PROGRESS_ESTIMATED
                ),
                "unknown_progress": sum(
                    1
                    for item in entries
                    if item["evidence_classification"] == PROGRESS_UNKNOWN
                ),
                "cannot_calculate_reliably": sum(
                    1
                    for item in entries
                    if item["progress_status"] == "cannot_calculate_reliably"
                ),
                "stale_goals": sum(1 for item in entries if item["stale"]),
                "verified_accomplishments": sum(
                    item["verified_accomplishments"] for item in entries
                ),
                "user_reported_items": sum(
                    item["user_reported_progress"] for item in entries
                ),
            },
            "note": (
                "Progress is evidence-based and never an arbitrary percentage. "
                "Verified, user-reported, estimated and unknown progress are kept "
                "separate; goals without milestones cannot be calculated reliably."
            ),
        }

    # -- reviews -----------------------------------------------------------

    @staticmethod
    def _linked_bundles(
        document: Mapping[str, Any],
        bundles: Mapping[str, Mapping[str, Any]],
        *,
        goal_ids: Optional[set[str]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        linked: set[str] = set()
        for goal in (document.get("goals") or {}).values():
            if not isinstance(goal, Mapping):
                continue
            if str(goal.get("status") or "") == GOAL_STATUS_ARCHIVED:
                continue
            if goal_ids is not None and str(goal.get("id") or "") not in goal_ids:
                continue
            linked.update(str(item) for item in (goal.get("task_ids") or []))
        return {
            task_id: dict(bundle)
            for task_id, bundle in bundles.items()
            if task_id in linked
        }

    def _collect_goal_findings(
        self,
        document: Mapping[str, Any],
        bundles: Mapping[str, Mapping[str, Any]],
        findings: Sequence[Mapping[str, Any]],
    ) -> List[Dict[str, Any]]:
        unique: Dict[str, Dict[str, Any]] = {}
        for goal in (document.get("goals") or {}).values():
            if not isinstance(goal, Mapping):
                continue
            if str(goal.get("status") or "") == GOAL_STATUS_ARCHIVED:
                continue
            for item in self._findings_for_goal(goal, findings, bundles):
                key = str(item.get("id") or "") or (
                    f"{item.get('classification')}|{item.get('kind')}|"
                    f"{item.get('project')}|{item.get('task_id')}"
                )
                unique.setdefault(key, item)
        return [unique[key] for key in sorted(unique)]

    def goal_review(self, goal_id: str) -> Dict[str, Any]:
        moment = self._now()
        document = self.store.read()
        goal = self._get_goal(document, goal_id)
        bundles = self._task_bundles()
        findings = self._all_findings(self._ops_overview())
        progress = self._progress_for_goal(goal, document, bundles, moment, findings)
        blockers = self._findings_for_goal(goal, findings, bundles)
        milestones = self._milestones_for_goal(document, goal_id)
        proposals = [
            proposal
            for proposal in (document.get("proposals") or {}).values()
            if isinstance(proposal, Mapping)
            and str(proposal.get("goal_id") or "") == goal_id
        ]
        daily_plans = list((document.get("daily_plans") or {}).values())
        return build_goal_review(
            goal=goal,
            progress=progress,
            milestones=milestones,
            proposals=proposals,
            daily_plans=daily_plans,
            task_bundles=bundles,
            blockers=blockers,
            now=moment,
            stale_goal_days=self.stale_goal_days,
        )

    def daily_review(self, *, date: Any = None) -> Dict[str, Any]:
        moment = self._now()
        day = _resolve_day(date, moment)
        document = self.store.read()
        bundles = self._task_bundles()
        findings = self._all_findings(self._ops_overview())
        plans = [
            plan
            for plan in (document.get("daily_plans") or {}).values()
            if isinstance(plan, Mapping) and str(plan.get("date") or "") == day
        ]
        all_plans = [
            plan
            for plan in (document.get("daily_plans") or {}).values()
            if isinstance(plan, Mapping)
        ]
        linked_bundles = self._linked_bundles(document, bundles)
        blockers = self._collect_goal_findings(document, bundles, findings)
        focus_sessions = [
            session
            for session in (document.get("focus_sessions") or {}).values()
            if isinstance(session, Mapping)
        ]
        progress_events = [
            event
            for event in (document.get("progress_events") or {}).values()
            if isinstance(event, Mapping)
        ]
        return build_daily_review(
            day=day,
            plans=plans,
            all_plans=all_plans,
            focus_sessions=focus_sessions,
            progress_events=progress_events,
            task_bundles=linked_bundles,
            blockers=blockers,
            now=moment,
        )

    def weekly_review(self, *, end: Any = None) -> Dict[str, Any]:
        moment = self._now()
        if end not in (None, ""):
            parsed = parse_datetime(end)
            end_epoch = float(parsed) if parsed is not None else moment
        else:
            end_epoch = moment
        start_epoch = end_epoch - 7 * 86400.0
        document = self.store.read()
        bundles = self._task_bundles()
        findings = self._all_findings(self._ops_overview())
        goals = [
            goal
            for goal in (document.get("goals") or {}).values()
            if isinstance(goal, Mapping)
            and str(goal.get("status") or "") != GOAL_STATUS_ARCHIVED
        ]
        progress_by_goal: Dict[str, Dict[str, Any]] = {}
        blockers_all: List[Mapping[str, Any]] = []
        for goal in goals:
            progress = self._progress_for_goal(
                goal, document, bundles, moment, findings
            )
            progress_by_goal[str(goal.get("id") or "")] = progress
            blockers_all.extend(progress.get("current_blockers") or [])
        linked_bundles = self._linked_bundles(document, bundles)
        return build_weekly_review(
            start=start_epoch,
            end=end_epoch,
            goals=goals,
            progress_by_goal=progress_by_goal,
            daily_plans=[
                plan
                for plan in (document.get("daily_plans") or {}).values()
                if isinstance(plan, Mapping)
            ],
            focus_sessions=[
                session
                for session in (document.get("focus_sessions") or {}).values()
                if isinstance(session, Mapping)
            ],
            progress_events=[
                event
                for event in (document.get("progress_events") or {}).values()
                if isinstance(event, Mapping)
            ],
            task_bundles=linked_bundles,
            blockers=blockers_all,
            audit=[
                event
                for event in (document.get("audit") or [])
                if isinstance(event, Mapping)
            ],
            now=moment,
        )

    # -- goal views and Mission 13 operations summary ----------------------

    @staticmethod
    def _compact_task(bundle: Mapping[str, Any]) -> Dict[str, Any]:
        summary = bundle.get("summary") if isinstance(bundle.get("summary"), Mapping) else {}
        pending = [
            {
                "action_id": str(item.get("action_id") or ""),
                "tool": str(item.get("tool") or ""),
                "risk": str(item.get("risk") or ""),
                "binding": str(item.get("binding") or ""),
            }
            for item in (bundle.get("pending_approvals") or [])
            if isinstance(item, Mapping)
        ]
        updated = float(bundle.get("updated_at") or 0.0)
        return {
            "task_id": str(bundle.get("task_id") or ""),
            "goal": str(bundle.get("goal") or ""),
            "project": str(bundle.get("project") or ""),
            "state": str(bundle.get("state") or ""),
            "is_terminal": bool(bundle.get("is_terminal")),
            "verification_status": str(
                summary.get("verification_status")
                or bundle.get("verification_status")
                or "not_verified"
            ),
            "verified_complete": task_is_verified_complete(bundle),
            "pending_approvals": pending,
            "pending_approval_count": len(pending),
            "updated_at": updated,
            "updated_at_iso": iso_utc(updated),
            "source": f"task_store:tasks.db#task={bundle.get('task_id')}",
        }

    def _pending_approvals_for_goal(
        self,
        goal: Mapping[str, Any],
        bundles: Mapping[str, Mapping[str, Any]],
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for task_id in goal.get("task_ids") or []:
            bundle = bundles.get(str(task_id))
            if not bundle:
                continue
            for item in bundle.get("pending_approvals") or []:
                if not isinstance(item, Mapping):
                    continue
                out.append(
                    {
                        "goal_id": str(goal.get("id") or ""),
                        "task_id": str(task_id),
                        "project": str(bundle.get("project") or ""),
                        "action_id": str(item.get("action_id") or ""),
                        "tool": str(item.get("tool") or ""),
                        "risk": str(item.get("risk") or ""),
                        "binding": str(item.get("binding") or ""),
                    }
                )
        return out

    def _goal_summary(
        self,
        goal: Mapping[str, Any],
        document: Mapping[str, Any],
        bundles: Mapping[str, Mapping[str, Any]],
        findings: Sequence[Mapping[str, Any]],
        progress: Mapping[str, Any],
    ) -> Dict[str, Any]:
        gid = str(goal.get("id") or "")
        blockers = self._findings_for_goal(goal, findings, bundles)
        linked_tasks: List[Dict[str, Any]] = []
        missing: List[str] = []
        for task_id in goal.get("task_ids") or []:
            bundle = bundles.get(str(task_id))
            if bundle:
                linked_tasks.append(self._compact_task(bundle))
            else:
                missing.append(str(task_id))
        unknowns: List[str] = []
        if int(progress.get("milestones_total") or 0) == 0:
            unknowns.append(
                "No milestones recorded; progress cannot be calculated reliably."
            )
        if not goal.get("target_date"):
            unknowns.append("No explicit target date recorded; none was invented.")
        if progress.get("stale"):
            unknowns.append(str(progress.get("stale_reason") or "No recent progress evidence."))
        verified_outcomes = [
            {
                "classification": PROGRESS_VERIFIED,
                "statement": str(item.get("progress_statement") or ""),
                "task_id": str(item.get("task_id") or ""),
                "milestone_id": str(item.get("milestone_id") or ""),
                "timestamp_iso": str(item.get("timestamp_iso") or ""),
                "source": str(item.get("source") or ""),
            }
            for item in (progress.get("verified_accomplishments") or [])
        ]
        return {
            "goal_id": gid,
            "title": str(goal.get("title") or ""),
            "level": str(goal.get("level") or ""),
            "status": str(goal.get("status") or ""),
            "priority": goal.get("priority"),
            "priority_label": priority_label(int(goal.get("priority") or DEFAULT_PRIORITY)),
            "category": str(goal.get("category") or ""),
            "parent_id": str(goal.get("parent_id") or ""),
            "target_date": goal.get("target_date") or None,
            "project_slugs": self._goal_project_slugs(goal, bundles),
            "linked_task_ids": [str(item) for item in (goal.get("task_ids") or [])],
            "linked_tasks": linked_tasks,
            "missing_task_ids": missing,
            "milestones_total": progress.get("milestones_total"),
            "milestones_completed": progress.get("milestones_completed"),
            "milestones_pending": int(progress.get("milestones_total") or 0)
            - int(progress.get("milestones_completed") or 0),
            "progress_status": progress.get("progress_status"),
            "reliable": progress.get("reliable"),
            "evidence_classification": progress.get("evidence_classification"),
            "percent_calculated": False,
            "current_milestone": progress.get("current_milestone"),
            "last_progress_update": progress.get("last_progress_update_iso"),
            "stale": bool(progress.get("stale")),
            "trend": copy.deepcopy(progress.get("trend") or {}),
            "verified_outcomes": verified_outcomes,
            "verified_accomplishments_count": len(verified_outcomes),
            "user_reported_progress_count": len(
                progress.get("user_reported_progress") or []
            ),
            "estimated_progress_count": len(
                progress.get("estimated_progress") or []
            ),
            "blockers": blockers,
            "blocker_count": len(blockers),
            "pending_approvals": self._pending_approvals_for_goal(goal, bundles),
            "pending_approval_count": len(
                self._pending_approvals_for_goal(goal, bundles)
            ),
            "unknowns": unknowns,
            "progress": copy.deepcopy(dict(progress)),
            "auto_executed": False,
            "source": f"goals_store:goal={gid}",
        }

    def get_goal(self, goal_id: str) -> Dict[str, Any]:
        moment = self._now()
        document = self.store.read()
        goal = self._get_goal(document, goal_id)
        bundles = self._task_bundles()
        findings = self._all_findings(self._ops_overview())
        progress = self._progress_for_goal(goal, document, bundles, moment, findings)
        summary = self._goal_summary(goal, document, bundles, findings, progress)
        milestones = self._milestones_for_goal(document, goal_id)
        proposals = [
            {
                "id": str(proposal.get("id") or ""),
                "status": str(proposal.get("status") or ""),
                "source": str(proposal.get("source") or ""),
                "valid": bool((proposal.get("validation") or {}).get("valid")),
                "error_count": len((proposal.get("validation") or {}).get("errors") or []),
                "warning_count": len((proposal.get("validation") or {}).get("warnings") or []),
                "created_at": float(proposal.get("created_at") or 0.0),
                "created_at_iso": str(proposal.get("created_at_iso") or ""),
                "updated_at_iso": str(proposal.get("updated_at_iso") or ""),
                "accepted_at_iso": str(proposal.get("accepted_at_iso") or ""),
            }
            for proposal in sorted(
                (document.get("proposals") or {}).values(),
                key=lambda p: (-float(p.get("created_at") or 0.0), str(p.get("id") or "")),
            )
            if isinstance(proposal, Mapping)
            and str(proposal.get("goal_id") or "") == goal_id
        ]
        children = [
            {
                "goal_id": str(child.get("id") or ""),
                "title": str(child.get("title") or ""),
                "status": str(child.get("status") or ""),
                "level": str(child.get("level") or ""),
                "priority": child.get("priority"),
            }
            for child in sorted(
                (document.get("goals") or {}).values(),
                key=lambda g: (int(g.get("priority") or DEFAULT_PRIORITY), str(g.get("id") or "")),
            )
            if isinstance(child, Mapping)
            and str(child.get("parent_id") or "") == goal_id
            and str(child.get("status") or "") != GOAL_STATUS_ARCHIVED
        ]
        return {
            "kind": "goal_detail",
            "generated_at": iso_utc(moment),
            "deterministic": True,
            "llm_used": False,
            "read_only": True,
            "goal": copy.deepcopy(dict(goal)),
            "goal_id": goal_id,
            "title": str(goal.get("title") or ""),
            "status": str(goal.get("status") or ""),
            "priority": goal.get("priority"),
            "priority_label": priority_label(int(goal.get("priority") or DEFAULT_PRIORITY)),
            "summary": summary,
            "milestones": copy.deepcopy(milestones),
            "progress": progress,
            "blockers": summary["blockers"],
            "linked_tasks": summary["linked_tasks"],
            "missing_task_ids": summary["missing_task_ids"],
            "pending_approvals": summary["pending_approvals"],
            "proposals": proposals,
            "child_goals": children,
            "auto_executed": False,
        }

    def list_goals(
        self,
        *,
        status: str = "",
        level: str = "",
        parent_id: Optional[str] = None,
        include_archived: bool = False,
        with_progress: bool = True,
    ) -> List[Dict[str, Any]]:
        status_value = str(status or "").strip().lower()
        if status_value and status_value not in GOAL_STATUSES:
            raise GoalValidationError(
                "status must be one of " + ", ".join(GOAL_STATUSES)
            )
        level_value = validate_level(level) if str(level or "").strip() else ""
        moment = self._now()
        document = self.store.read()
        bundles = self._task_bundles()
        findings = (
            self._all_findings(self._ops_overview()) if with_progress else []
        )
        goals = []
        for goal in (document.get("goals") or {}).values():
            if not isinstance(goal, Mapping):
                continue
            goal_status = str(goal.get("status") or "")
            if not include_archived and goal_status == GOAL_STATUS_ARCHIVED:
                continue
            if status_value and goal_status != status_value:
                continue
            if level_value and str(goal.get("level") or "") != level_value:
                continue
            if parent_id is not None and str(goal.get("parent_id") or "") != str(parent_id or ""):
                continue
            goals.append(goal)
        goals.sort(
            key=lambda g: (
                int(g.get("priority") or DEFAULT_PRIORITY),
                float(g.get("target_date_epoch") or 0.0)
                if float(g.get("target_date_epoch") or 0.0) > 0
                else float("inf"),
                -float(g.get("created_at") or 0.0),
                str(g.get("id") or ""),
            )
        )
        out: List[Dict[str, Any]] = []
        for goal in goals:
            if with_progress:
                progress = self._progress_for_goal(
                    goal, document, bundles, moment, findings
                )
                out.append(
                    self._goal_summary(goal, document, bundles, findings, progress)
                )
            else:
                gid = str(goal.get("id") or "")
                ms = self._milestones_for_goal(document, gid)
                out.append(
                    {
                        "goal_id": gid,
                        "title": str(goal.get("title") or ""),
                        "level": str(goal.get("level") or ""),
                        "status": str(goal.get("status") or ""),
                        "priority": goal.get("priority"),
                        "priority_label": priority_label(
                            int(goal.get("priority") or DEFAULT_PRIORITY)
                        ),
                        "category": str(goal.get("category") or ""),
                        "parent_id": str(goal.get("parent_id") or ""),
                        "target_date": goal.get("target_date") or None,
                        "project_slugs": self._goal_project_slugs(goal, bundles),
                        "milestones_total": len(ms),
                        "milestones_completed": sum(
                            1
                            for item in ms
                            if str(item.get("status") or "") == MILESTONE_COMPLETED
                        ),
                        "linked_task_count": len(goal.get("task_ids") or []),
                        "source": f"goals_store:goal={gid}",
                    }
                )
        return out

    def operations_summary(self, *, moment: Optional[float] = None) -> Dict[str, Any]:
        current = float(moment) if moment is not None else self._now()
        document = self.store.read()
        bundles = self._task_bundles()
        findings = self._all_findings(self._ops_overview())
        goal_summaries: List[Dict[str, Any]] = []
        pending_approvals: List[Dict[str, Any]] = []
        verified_outcomes: List[Dict[str, Any]] = []
        goal_blockers: List[Dict[str, Any]] = []
        unknowns: List[str] = []
        seen_blockers: set[str] = set()
        archived_count = 0
        for goal in sorted(
            (document.get("goals") or {}).values(),
            key=lambda g: (
                int(g.get("priority") or DEFAULT_PRIORITY),
                float(g.get("target_date_epoch") or 0.0)
                if float(g.get("target_date_epoch") or 0.0) > 0
                else float("inf"),
                str(g.get("id") or ""),
            ),
        ):
            if not isinstance(goal, Mapping):
                continue
            if str(goal.get("status") or "") == GOAL_STATUS_ARCHIVED:
                archived_count += 1
                continue
            progress = self._progress_for_goal(
                goal, document, bundles, current, findings
            )
            summary = self._goal_summary(
                goal, document, bundles, findings, progress
            )
            goal_summaries.append(summary)
            pending_approvals.extend(summary["pending_approvals"])
            for item in summary["verified_outcomes"]:
                verified_outcomes.append(
                    {
                        **item,
                        "goal_id": summary["goal_id"],
                        "goal_title": summary["title"],
                    }
                )
            for blocker in summary["blockers"]:
                key = str(blocker.get("id") or "") or (
                    f"{blocker.get('classification')}|{blocker.get('kind')}|"
                    f"{blocker.get('project')}|{blocker.get('task_id')}"
                )
                if key not in seen_blockers:
                    seen_blockers.add(key)
                    goal_blockers.append(
                        {
                            **blocker,
                            "goal_ids": [summary["goal_id"]],
                        }
                    )
                else:
                    for entry in goal_blockers:
                        entry_key = str(entry.get("id") or "") or (
                            f"{entry.get('classification')}|{entry.get('kind')}|"
                            f"{entry.get('project')}|{entry.get('task_id')}"
                        )
                        if entry_key == key:
                            entry.setdefault("goal_ids", []).append(summary["goal_id"])
                            break
            for text in summary["unknowns"]:
                unknowns.append(f"Goal {summary['goal_id']} ({summary['title']}): {text}")

        today = _day_of(current)
        today_plans = [
            plan
            for plan in (document.get("daily_plans") or {}).values()
            if isinstance(plan, Mapping) and str(plan.get("date") or "") == today
        ]
        today_plans.sort(key=lambda p: float(p.get("created_at") or 0.0))
        latest_plan = today_plans[-1] if today_plans else None
        active_sessions = [
            session
            for session in (document.get("focus_sessions") or {}).values()
            if isinstance(session, Mapping)
            and str(session.get("state") or "") == FOCUS_ACTIVE
        ]
        active_sessions.sort(key=lambda s: float(s.get("start_time") or 0.0))
        latest_focus = active_sessions[-1] if active_sessions else None
        proposals = [
            proposal
            for proposal in (document.get("proposals") or {}).values()
            if isinstance(proposal, Mapping)
        ]
        daily_plans = [
            plan
            for plan in (document.get("daily_plans") or {}).values()
            if isinstance(plan, Mapping)
        ]
        focus_sessions = [
            session
            for session in (document.get("focus_sessions") or {}).values()
            if isinstance(session, Mapping)
        ]
        if self.task_service is None:
            unknowns.append(
                "Mission 11 task store is unavailable; verified task evidence "
                "could not be checked."
            )
        counts = {
            "goals_total": len(goal_summaries),
            "archived_goals": archived_count,
            "goals_by_status": {
                status: sum(1 for item in goal_summaries if item["status"] == status)
                for status in GOAL_STATUSES
            },
            "goals_without_milestones": sum(
                1 for item in goal_summaries if int(item.get("milestones_total") or 0) == 0
            ),
            "goals_with_verified_progress": sum(
                1
                for item in goal_summaries
                if item.get("evidence_classification") == PROGRESS_VERIFIED
            ),
            "stale_goals": sum(1 for item in goal_summaries if item["stale"]),
            "milestones_total": sum(int(item.get("milestones_total") or 0) for item in goal_summaries),
            "milestones_completed": sum(
                int(item.get("milestones_completed") or 0) for item in goal_summaries
            ),
            "milestones_pending": sum(
                int(item.get("milestones_pending") or 0) for item in goal_summaries
            ),
            "linked_tasks": sum(
                len(item.get("linked_task_ids") or []) for item in goal_summaries
            ),
            "pending_proposals": sum(
                1 for item in proposals if str(item.get("status") or "") == PROPOSAL_PROPOSED
            ),
            "proposed_daily_plans_today": sum(
                1 for item in today_plans if str(item.get("status") or "") == DAILY_PLAN_PROPOSED
            ),
            "accepted_daily_plans_today": sum(
                1 for item in today_plans if str(item.get("status") or "") == DAILY_PLAN_ACCEPTED
            ),
            "daily_plans_total": len(daily_plans),
            "focus_sessions_total": len(focus_sessions),
            "active_focus_sessions": len(active_sessions),
            "pending_task_approvals": len(pending_approvals),
            "goal_blockers": len(goal_blockers),
            "verified_outcomes": len(verified_outcomes),
        }
        return {
            "kind": "goals_operations_summary",
            "available": True,
            "source": "goals_store",
            "generated_at": iso_utc(current),
            "generated_at_epoch": round(current, 3),
            "deterministic": True,
            "llm_used": False,
            "read_only": True,
            "counts": counts,
            "goals": goal_summaries,
            "pending_approvals": pending_approvals,
            "goal_blockers": goal_blockers,
            "verified_outcomes": verified_outcomes,
            "daily_plan_today": (
                {
                    "plan_id": str(latest_plan.get("id") or ""),
                    "date": str(latest_plan.get("date") or ""),
                    "status": str(latest_plan.get("status") or ""),
                    "items_count": len(latest_plan.get("items") or []),
                    "deferred_count": len(latest_plan.get("deferred") or []),
                    "availability_known": bool(latest_plan.get("availability_known")),
                    "auto_executed": False,
                    "proof_of_execution": False,
                }
                if latest_plan
                else None
            ),
            "active_focus_session": (
                {
                    "session_id": str(latest_focus.get("id") or ""),
                    "goal_id": str(latest_focus.get("goal_id") or ""),
                    "milestone_id": str(latest_focus.get("milestone_id") or ""),
                    "task_id": str(latest_focus.get("task_id") or ""),
                    "project": str(latest_focus.get("project") or ""),
                    "start_time_iso": str(latest_focus.get("start_time_iso") or ""),
                }
                if latest_focus
                else None
            ),
            "unknowns": unknowns,
            "notes": [
                "Goal progress is sourced from the Mission 14 goal store; projects, "
                "blockers and approvals remain sourced from Missions 11/12/13.",
                "No task is approved, executed or completed by this summary; a "
                "proposed daily plan is not proof of execution.",
            ],
            "auto_executed": False,
            "auto_modified": False,
        }


__all__ = ["GoalService"]
