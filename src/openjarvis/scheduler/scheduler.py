"""Task scheduler — cron/interval/once execution with background polling."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from openjarvis.scheduler.store import SchedulerStore

logger = logging.getLogger(__name__)

# Event type strings (avoids editing core EventType enum)
SCHEDULER_TASK_START = "scheduler_task_start"
SCHEDULER_TASK_END = "scheduler_task_end"


@dataclass(slots=True)
class ScheduledTask:
    """A task scheduled for future or recurring execution."""

    id: str
    prompt: str
    schedule_type: str  # "cron" | "interval" | "once"
    schedule_value: str  # cron expression, interval seconds, ISO datetime
    context_mode: str = "isolated"
    status: str = "active"
    next_run: Optional[str] = None
    last_run: Optional[str] = None
    agent: str = "simple"
    tools: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a plain dict for store persistence."""
        return {
            "id": self.id,
            "prompt": self.prompt,
            "schedule_type": self.schedule_type,
            "schedule_value": self.schedule_value,
            "context_mode": self.context_mode,
            "status": self.status,
            "next_run": self.next_run,
            "last_run": self.last_run,
            "agent": self.agent,
            "tools": self.tools,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> ScheduledTask:
        """Deserialize from a plain dict."""
        return cls(
            id=d["id"],
            prompt=d["prompt"],
            schedule_type=d["schedule_type"],
            schedule_value=d["schedule_value"],
            context_mode=d.get("context_mode", "isolated"),
            status=d.get("status", "active"),
            next_run=d.get("next_run"),
            last_run=d.get("last_run"),
            agent=d.get("agent", "simple"),
            tools=d.get("tools", ""),
            metadata=d.get("metadata", {}),
        )


def _now_iso() -> str:
    """Return current UTC time as ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _resolve_zone(timezone_name: Optional[str]) -> Any:
    """Resolve an IANA name or a fixed ``UTC+HH:MM`` offset to a tzinfo.

    Daily alarms created on Windows cannot rely on the OS exposing an IANA zone
    name, so the alarm tool stores a fixed offset string in that case. Both
    forms must evaluate the cron expression identically.
    """
    if not timezone_name:
        return None
    name = str(timezone_name).strip()
    if name.upper().startswith("UTC") and len(name) > 3:
        rest = name[3:].strip()
        sign = -1 if rest.startswith("-") else 1
        digits = rest.lstrip("+-")
        hours_text, _, minutes_text = digits.partition(":")
        try:
            delta = timedelta(
                hours=int(hours_text or 0), minutes=int(minutes_text or 0)
            )
        except ValueError:
            delta = None
        if delta is not None:
            return timezone(sign * delta)
    try:
        return ZoneInfo(name)
    except Exception:
        logger.warning("Unknown scheduler timezone %r; falling back to UTC", name)
        return None


class TaskScheduler:
    """Scheduler that polls for due tasks and executes them.

    Parameters
    ----------
    store:
        The persistence backend.
    system:
        Optional ``JarvisSystem`` instance for executing prompts.
    poll_interval:
        Seconds between poll cycles (default 60).
    bus:
        Optional event bus for publishing scheduler events.
    on_reminder:
        Optional callback invoked with ``(task_id, text)`` when a reminder
        fires. Firing writes a durable run log, but a log nobody reads is not a
        reminder: the caller that owns a user-facing surface (the CLI's
        ``scheduler start``) passes a callback so the text reaches the person
        waiting for it. Kept optional so tests and library callers stay silent.
    """

    def __init__(
        self,
        store: SchedulerStore,
        system: Any = None,
        *,
        poll_interval: int = 60,
        bus: Any = None,
        on_reminder: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self._store = store
        self._system = system
        self._poll_interval = poll_interval
        self._bus = bus
        self._on_reminder = on_reminder
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    # -- Public API ----------------------------------------------------------

    def set_system(self, system: Any) -> None:
        """Attach the ``JarvisSystem`` used to execute due prompts.

        Every production caller builds the scheduler *before* the system
        exists, so they must attach it afterwards. Without this the poll loop
        has nothing to run prompts on and must not pretend it succeeded.
        """
        self._system = system

    def start(self) -> None:
        """Start the background polling daemon thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._poll_loop, daemon=True, name="jarvis-scheduler"
        )
        self._thread.start()
        logger.info("Scheduler started (poll_interval=%ds)", self._poll_interval)

    def stop(self) -> None:
        """Signal the background thread to stop and wait for it."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=self._poll_interval + 5)
            self._thread = None
        logger.info("Scheduler stopped")

    def create_task(
        self,
        prompt: str,
        schedule_type: str,
        schedule_value: str,
        **kwargs: Any,
    ) -> ScheduledTask:
        """Create and persist a new scheduled task."""
        task = ScheduledTask(
            id=uuid.uuid4().hex[:16],
            prompt=prompt,
            schedule_type=schedule_type,
            schedule_value=schedule_value,
            agent=kwargs.get("agent", "simple"),
            tools=kwargs.get("tools", ""),
            context_mode=kwargs.get("context_mode", "isolated"),
            metadata=kwargs.get("metadata", {}),
        )
        task.next_run = self._compute_next_run(task)
        with self._lock:
            self._store.save_task(task.to_dict())
        return task

    def list_tasks(self, *, status: Optional[str] = None) -> List[ScheduledTask]:
        """Return tasks, optionally filtered by *status*."""
        with self._lock:
            rows = self._store.list_tasks(status=status)
        return [ScheduledTask.from_dict(r) for r in rows]

    def pause_task(self, task_id: str) -> None:
        """Pause an active task."""
        with self._lock:
            d = self._store.get_task(task_id)
            if d is None:
                raise KeyError(f"Task not found: {task_id}")
            d["status"] = "paused"
            self._store.update_task(d)

    def resume_task(self, task_id: str) -> None:
        """Resume a paused task."""
        with self._lock:
            d = self._store.get_task(task_id)
            if d is None:
                raise KeyError(f"Task not found: {task_id}")
            d["status"] = "active"
            # Recompute next_run from now
            task = ScheduledTask.from_dict(d)
            task.next_run = self._compute_next_run(task)
            self._store.update_task(task.to_dict())

    def cancel_task(self, task_id: str) -> None:
        """Cancel a task (sets status to cancelled)."""
        with self._lock:
            d = self._store.get_task(task_id)
            if d is None:
                raise KeyError(f"Task not found: {task_id}")
            d["status"] = "cancelled"
            d["next_run"] = None
            self._store.update_task(d)

    # -- Background loop -----------------------------------------------------

    def _poll_loop(self) -> None:
        """Poll for due tasks and execute them until stopped."""
        while not self._stop_event.is_set():
            try:
                now = _now_iso()
                with self._lock:
                    due = self._store.get_due_tasks(now)
                for task_dict in due:
                    task = ScheduledTask.from_dict(task_dict)
                    self._execute_task(task)
            except Exception:
                logger.exception("Scheduler poll error")
            self._stop_event.wait(timeout=self._poll_interval)

    def _execute_task(self, task: ScheduledTask) -> None:
        """Execute a single due task and log the result."""
        started_at = _now_iso()
        started_monotonic = time.monotonic()
        executed_operator_id: Optional[str] = None

        # Publish start event
        if self._bus is not None:
            self._bus.publish(
                SCHEDULER_TASK_START,
                {"task_id": task.id, "prompt": task.prompt},
            )

        success = False
        result_text = ""
        error_text = ""
        # Reminders and alarms are scheduled with metadata.kind in
        # {"reminder", "alarm"} (alarms may be one-shot or daily cron). Firing
        # one means "make it durably visible as due", which is exactly what the
        # run log does; there is nothing for a language model to answer, and
        # calling one would add seconds of latency plus a chance to paraphrase
        # the user's own note.
        task_kind = str((task.metadata or {}).get("kind") or "")
        is_reminder = task_kind in ("reminder", "alarm")
        # The morning digest already synthesized its narrative and audio; the
        # caller's on_reminder hook is the only way that spoken briefing reaches
        # the person who asked for it on a schedule.
        is_digest = task.agent == "morning_digest"
        # Mission 13 ops briefings are deterministic and local: they must never
        # call a language model.  The handler lives in openjarvis.ops and reuses
        # the Mission 11/12 stores; importing lazily keeps the scheduler
        # decoupled and avoids import cycles.
        is_ops_briefing = (
            str((task.metadata or {}).get("kind") or "") == "ops_daily_briefing"
        )

        try:
            if is_reminder:
                result_text = task.prompt
                success = True
            elif is_ops_briefing:
                from openjarvis.ops.schedule import execute_scheduled_briefing

                result_text = execute_scheduled_briefing(task.metadata or {})
                success = True
            elif self._system is not None:
                raw_tools = (
                    task.tools
                    if isinstance(task.tools, list)
                    else task.tools.split(",")
                )
                tools_list = (
                    [t.strip() for t in raw_tools if t.strip()] if task.tools else []
                )
                ask_kwargs: Dict[str, Any] = {
                    "agent": task.agent,
                    "tools": tools_list if tools_list else None,
                }
                meta = task.metadata or {}
                if meta.get("operator_id"):
                    operator_id = str(meta["operator_id"])
                    executed_operator_id = operator_id
                    from openjarvis.operators.manager import OperatorManager

                    operator_manager = getattr(
                        self._system, "operator_manager", None
                    )
                    if isinstance(operator_manager, OperatorManager):
                        # Fail closed: capability policy and per-operator
                        # throttling gate every scheduled tick.
                        tools_list = operator_manager.authorize_tick(
                            operator_id, tools_list
                        )
                        operator_manager.check_rate_limit(operator_id)
                        ask_kwargs["tools"] = tools_list if tools_list else None
                    ask_kwargs["system_prompt"] = meta.get("system_prompt", "")
                    ask_kwargs["operator_id"] = operator_id
                raw_result = self._system.ask(
                    task.prompt,
                    **ask_kwargs,
                )
                if isinstance(raw_result, dict):
                    # JarvisSystem.ask returns a result dict; the run log
                    # column only accepts text.
                    result_text = str(raw_result.get("content", raw_result))
                else:
                    result_text = str(raw_result)
                success = True
            else:
                result_text = f"[dry-run] Would execute: {task.prompt}"
                error_text = (
                    "no execution system attached; task was not run "
                    "(attach one with TaskScheduler.set_system)"
                )
                success = False
        except Exception as exc:
            error_text = str(exc)
            logger.error("Task %s failed: %s", task.id, exc)

        finished_at = _now_iso()

        # Log the run
        with self._lock:
            self._store.log_run(
                task_id=task.id,
                started_at=started_at,
                finished_at=finished_at,
                success=success,
                result=result_text,
                error=error_text,
            )

            # Update task state
            d = self._store.get_task(task.id)
            if d is not None:
                d["last_run"] = finished_at
                next_run = self._compute_next_run(ScheduledTask.from_dict(d))
                d["next_run"] = next_run
                if next_run is None:
                    d["status"] = "completed"
                self._store.update_task(d)

        if executed_operator_id:
            from openjarvis.operators.manager import OperatorManager

            operator_manager = getattr(self._system, "operator_manager", None)
            if isinstance(operator_manager, OperatorManager):
                operator_manager.record_tick(
                    executed_operator_id,
                    success,
                    error=error_text,
                    duration_seconds=time.monotonic() - started_monotonic,
                )

        # Publish end event
        if self._bus is not None:
            self._bus.publish(
                SCHEDULER_TASK_END,
                {
                    "task_id": task.id,
                    "success": success,
                    "result": result_text,
                    "error": error_text,
                },
            )

        # Surface the reminder only after the run log and the status update are
        # committed, so a callback that prints (or crashes) can never make the
        # store disagree with what the user was told.
        if (is_reminder or is_digest) and success and self._on_reminder is not None:
            try:
                self._on_reminder(task.id, result_text)
            except Exception:  # noqa: BLE001 - a notifier must not kill polling
                logger.exception("Announcement callback failed for task %s", task.id)

    def _compute_next_run(self, task: ScheduledTask) -> Optional[str]:
        """Compute the next run time for a task.

        Returns an ISO 8601 string, or ``None`` if the task should not run again.
        """
        now = datetime.now(timezone.utc)

        if task.schedule_type == "once":
            # If already run, no more runs
            if task.last_run is not None:
                return None
            # Otherwise the schedule_value is the target ISO datetime
            return task.schedule_value

        if task.schedule_type == "interval":
            seconds = float(task.schedule_value)
            next_time = now + timedelta(seconds=seconds)
            return next_time.isoformat()

        if task.schedule_type == "cron":
            timezone_name = str((task.metadata or {}).get("timezone") or "") or None
            return self._compute_next_cron(task.schedule_value, now, timezone_name)

        return None

    @staticmethod
    def _compute_next_cron(
        cron_expr: str,
        now: datetime,
        timezone_name: str | None = None,
    ) -> Optional[str]:
        """Compute the next run time from a cron expression.

        Evaluate in the configured IANA timezone and persist the result in UTC.
        Missing cron support is fatal instead of silently changing semantics.
        """
        try:
            from croniter import croniter  # type: ignore[import-untyped]
        except ImportError as exc:
            raise RuntimeError(
                "croniter is required for cron schedules; reinstall OpenJarvis"
            ) from exc

        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        zone = _resolve_zone(timezone_name)
        local_now = now.astimezone(zone) if zone is not None else now
        next_local = croniter(cron_expr, local_now).get_next(datetime)
        if next_local.tzinfo is None:
            next_local = next_local.replace(tzinfo=local_now.tzinfo)
        return next_local.astimezone(timezone.utc).isoformat()


__all__ = [
    "SCHEDULER_TASK_END",
    "SCHEDULER_TASK_START",
    "ScheduledTask",
    "TaskScheduler",
]
