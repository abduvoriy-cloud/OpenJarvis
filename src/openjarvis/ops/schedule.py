"""Opt-in daily briefing scheduling over the existing scheduler database.

Design constraints honoured here:

* No new database or parallel scheduler: ops briefing schedules are rows in the
  existing ``scheduler.db`` marked with ``metadata.kind == "ops_daily_briefing"``.
* Disabled by default.  A schedule exists only after an explicit user action
  (CLI ``jarvis ops schedule enable`` or an explicit service call).
* Local only, bounded and restart-safe: the existing ``TaskScheduler`` owns
  polling, cron computation (timezone-aware via ``croniter`` + ``zoneinfo``) and
  run logs.  No paid or cloud dependency is introduced.
* Duplicate-schedule protection: at most one active/paused ops briefing
  schedule is allowed unless the caller explicitly replaces it.
* No notifications are emitted unless the user configures them separately.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from openjarvis.ops.monitor import iso_utc
from openjarvis.scheduler.scheduler import TaskScheduler
from openjarvis.scheduler.store import SchedulerStore

OPS_BRIEFING_KIND = "ops_daily_briefing"
DEFAULT_BRIEFING_CRON = "0 8 * * *"
DEFAULT_BRIEFING_PROMPT = (
    "Generate the deterministic local JARVIS daily operations briefing "
    "(no language model, no notifications)."
)
_MAX_FINDINGS_FOR_LOG = 8

_LOCK = threading.Lock()


class OpsScheduleError(RuntimeError):
    """Raised when an ops schedule operation cannot be performed safely."""


def _is_ops_briefing_task(task: Dict[str, Any]) -> bool:
    meta = task.get("metadata") or {}
    return isinstance(meta, dict) and str(meta.get("kind") or "") == OPS_BRIEFING_KIND


class OpsScheduleManager:
    """Explicit enable/disable/status control for daily ops briefings."""

    def __init__(
        self,
        *,
        store: Optional[SchedulerStore] = None,
        db_path: Optional[str | Path] = None,
    ) -> None:
        if store is None and not db_path:
            raise ValueError("OpsScheduleManager requires a store or db_path")
        self._store = store
        self._db_path = Path(db_path).expanduser() if db_path else None
        self._owns_store = store is None and db_path is not None

    # -- store lifecycle ---------------------------------------------------

    @property
    def storage_path(self) -> str:
        if self._db_path is not None:
            return str(self._db_path)
        return str(getattr(self._store, "_db_path", "") or "")

    def _get_store(self, *, create: bool) -> Optional[SchedulerStore]:
        if self._store is not None:
            return self._store
        if self._db_path is None:
            return None
        if not create and not self._db_path.exists():
            return None
        self._logger_init()
        self._store = SchedulerStore(self._db_path)
        return self._store

    def _logger_init(self) -> None:
        return None

    def close(self) -> None:
        if self._owns_store and self._store is not None:
            try:
                self._store.close()
            except Exception:  # noqa: BLE001 - closing must not fail a CLI
                pass
        self._store = None

    def _scheduler(self, store: SchedulerStore) -> TaskScheduler:
        return TaskScheduler(store)

    # -- public API --------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        """Return current schedule state without creating any files."""
        store = self._get_store(create=False)
        base: Dict[str, Any] = {
            "kind": OPS_BRIEFING_KIND,
            "storage": self.storage_path,
            "storage_kind": "scheduler.db",
            "available": store is not None,
            "enabled": False,
            "active": False,
            "active_count": 0,
            "paused_count": 0,
            "cancelled_count": 0,
            "schedules": [],
            "run_logs": [],
            "duplicate_protection": True,
            "notifications": "none unless explicitly configured by the user",
            "controls": {
                "enable": "jarvis ops schedule enable --cron '0 8 * * *' --timezone <IANA>",
                "disable": "jarvis ops schedule disable",
                "run_now": "jarvis ops schedule run",
                "status": "jarvis ops schedule status",
            },
            "note": "No daily briefing schedule is configured; scheduling is opt-in.",
        }
        if store is None:
            return base
        tasks = [task for task in store.list_tasks() if _is_ops_briefing_task(task)]
        schedules: List[Dict[str, Any]] = []
        logs_all: List[Dict[str, Any]] = []
        for task in sorted(tasks, key=lambda item: str(item.get("id") or "")):
            meta = task.get("metadata") or {}
            logs = store.get_run_logs(str(task.get("id")), limit=5)
            logs_all.extend(logs)
            schedules.append(
                {
                    "id": task.get("id"),
                    "prompt": task.get("prompt"),
                    "schedule_type": task.get("schedule_type"),
                    "schedule_value": task.get("schedule_value"),
                    "status": task.get("status"),
                    "next_run": task.get("next_run"),
                    "last_run": task.get("last_run"),
                    "timezone": meta.get("timezone") or "UTC",
                    "project": meta.get("project") or "",
                    "kind": OPS_BRIEFING_KIND,
                    "local_handler": True,
                    "run_logs": logs,
                }
            )
        active = [item for item in schedules if item.get("status") == "active"]
        paused = [item for item in schedules if item.get("status") == "paused"]
        cancelled = [item for item in schedules if item.get("status") == "cancelled"]
        base.update(
            {
                "enabled": bool(active),
                "active": bool(active),
                "active_count": len(active),
                "paused_count": len(paused),
                "cancelled_count": len(cancelled),
                "schedules": schedules,
                "run_logs": logs_all[:20],
                "note": (
                    "Daily briefing schedule is active."
                    if active
                    else "Daily briefing schedule is not active; scheduling is opt-in."
                ),
            }
        )
        return base

    def enable(
        self,
        *,
        cron: str = DEFAULT_BRIEFING_CRON,
        timezone: str = "",
        project: str = "",
        replace: bool = False,
    ) -> Dict[str, Any]:
        """Create an explicit opt-in daily briefing schedule."""
        cron_expr = str(cron or "").strip()
        if not cron_expr:
            raise OpsScheduleError("cron expression must not be empty")
        tz = str(timezone or "").strip()
        if tz:
            try:
                ZoneInfo(tz)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise OpsScheduleError(f"unknown IANA timezone: {tz}") from exc
        try:
            from croniter import croniter  # noqa: F401
        except ImportError as exc:  # pragma: no cover - depends on install
            raise OpsScheduleError(
                "croniter is required for cron schedules; reinstall OpenJarvis"
            ) from exc
        from croniter import croniter

        if not croniter.is_valid(cron_expr):
            raise OpsScheduleError(f"invalid cron expression: {cron_expr}")

        with _LOCK:
            store = self._get_store(create=True)
            if store is None:  # pragma: no cover - defensive
                raise OpsScheduleError("scheduler store unavailable")
            scheduler = self._scheduler(store)
            existing = [
                item
                for item in store.list_tasks()
                if _is_ops_briefing_task(item)
                and item.get("status") in ("active", "paused")
            ]
            if existing and not replace:
                ids = ", ".join(str(item.get("id")) for item in existing)
                raise OpsScheduleError(
                    "an ops daily briefing schedule already exists "
                    f"({ids}); use --replace to explicitly replace it"
                )
            for item in existing:
                if replace:
                    scheduler.cancel_task(str(item["id"]))
            metadata: Dict[str, Any] = {
                "kind": OPS_BRIEFING_KIND,
                "ops": True,
                "local": True,
                "no_llm": True,
                "project": str(project or ""),
                "timezone": tz,
                "created_by": "explicit_user_enable",
                "created_at": iso_utc(__import__("time").time()),
                "notifications": False,
            }
            try:
                task = scheduler.create_task(
                    prompt=DEFAULT_BRIEFING_PROMPT,
                    schedule_type="cron",
                    schedule_value=cron_expr,
                    context_mode="isolated",
                    agent="simple",
                    tools="",
                    metadata=metadata,
                )
            except Exception as exc:  # noqa: BLE001 - surface as schedule error
                raise OpsScheduleError(f"could not create briefing schedule: {exc}") from exc
            stored = store.get_task(task.id) or task.to_dict()
            return {
                "enabled": True,
                "created": True,
                "replaced": bool(existing),
                "schedule": {
                    "id": stored.get("id"),
                    "schedule_type": stored.get("schedule_type"),
                    "schedule_value": stored.get("schedule_value"),
                    "status": stored.get("status"),
                    "next_run": stored.get("next_run"),
                    "timezone": tz or "UTC",
                    "project": metadata["project"],
                },
                "status": self.status(),
            }

    def disable(self) -> Dict[str, Any]:
        """Cancel all active/paused ops briefing schedules (opt-in control)."""
        with _LOCK:
            store = self._get_store(create=False)
            if store is None:
                return {
                    "disabled": False,
                    "cancelled_ids": [],
                    "reason": "no scheduler database exists; nothing to disable",
                    "status": self.status(),
                }
            scheduler = self._scheduler(store)
            cancelled: List[str] = []
            for item in store.list_tasks():
                if _is_ops_briefing_task(item) and item.get("status") in (
                    "active",
                    "paused",
                ):
                    scheduler.cancel_task(str(item["id"]))
                    cancelled.append(str(item["id"]))
            return {
                "disabled": True,
                "cancelled_ids": cancelled,
                "reason": (
                    "cancelled ops briefing schedule(s)"
                    if cancelled
                    else "no active or paused ops briefing schedule was present"
                ),
                "status": self.status(),
            }

    def run_now(self, *, project: str = "") -> Dict[str, Any]:
        """Run the deterministic daily briefing immediately (no LLM, no notifications)."""
        from openjarvis.ops.service import OperationsCenter

        center = OperationsCenter.from_config()
        return center.briefing(project=project)


def execute_scheduled_briefing(metadata: Optional[Dict[str, Any]] = None) -> str:
    """Local scheduler handler for due ops briefing rows.

    Called by ``TaskScheduler._execute_task`` when a row has
    ``metadata.kind == "ops_daily_briefing"``.  It builds the deterministic
    briefing, persists nothing sensitive in the scheduler log (only a bounded
    summary), and never calls a language model.
    """
    from openjarvis.ops.service import OperationsCenter

    meta = metadata or {}
    project = str(meta.get("project") or "")
    center = OperationsCenter.from_config()
    briefing = center.briefing(project=project)
    summary = briefing.get("summary") or {}
    counts = summary.get("counts") or {}
    payload = {
        "kind": "daily_briefing_run",
        "generated_at": briefing.get("generated_at"),
        "overall_status": summary.get("overall_status"),
        "counts": counts,
        "project_filter": project,
        "llm_used": False,
        "full_briefing_command": "jarvis ops briefing",
    }
    import json

    return json.dumps(payload, sort_keys=True)


__all__ = [
    "DEFAULT_BRIEFING_CRON",
    "OpsScheduleError",
    "OpsScheduleManager",
    "OPS_BRIEFING_KIND",
    "execute_scheduled_briefing",
]
