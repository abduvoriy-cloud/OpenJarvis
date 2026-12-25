"""Alarm tools — local, persistent alarms on top of the task scheduler.

Alarms reuse the reminder plumbing (same ``scheduler.db``, same time parser)
but are tagged ``metadata.kind == "alarm"`` so the scheduler daemon can speak
them differently and repeat them. A one-shot alarm is a ``once`` task; a daily
alarm (``daily=True``) is a cron task ``M H * * *`` evaluated in the configured
scheduler timezone.

The speaker lives in ``openjarvis.speech.announce`` and is driven by the
scheduler daemon (``jarvis scheduler start``); an alarm is still durable and
visible in ``alarm list`` if that daemon was not running when it was due.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import ToolSpec
from openjarvis.tools.reminder_tools import (
    _CLOCK_RE,
    _TRAILING_PUNCT,
    _ReminderToolBase,
    _format_when,
    _local_now,
    _open_scheduler,
    _pending,
    _poll_hint,
    _strip_leading_preposition,
    resolve_when,
)

ALARM_KIND = "alarm"

_DEFAULT_REPEAT = 2
_MAX_REPEAT = 10


def _parse_clock(text: str) -> Optional[Tuple[int, int]]:
    """Parse 'HH:MM', '7:30 am', '7' into ``(hour, minute)`` (24h), else None."""
    cleaned = _strip_leading_preposition(str(text or "").strip().strip(_TRAILING_PUNCT))
    match = _CLOCK_RE.match(cleaned)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    meridiem = (match.group(3) or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def _alarm_timezone() -> str:
    """Timezone spec stored on alarms: IANA name, or a fixed ``UTC±HH:MM``."""
    try:
        from openjarvis.core.config import load_config
        from openjarvis.prompt.time_context import resolve_timezone

        configured = (
            getattr(getattr(load_config(), "scheduler", None), "timezone", "") or ""
        )
        name, _zone = resolve_timezone(configured)
        if name:
            return name
    except Exception:  # noqa: BLE001 - fall back to the machine offset
        pass
    offset = datetime.now().astimezone().utcoffset() or timedelta(0)
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    hours, mins = divmod(abs(minutes), 60)
    return f"UTC{sign}{hours:02d}:{mins:02d}"


def _is_alarm(row: Dict[str, Any]) -> bool:
    return str((row.get("metadata") or {}).get("kind") or "") == ALARM_KIND


def _alarms(store: Any) -> List[Dict[str, Any]]:
    return [row for row in store.list_tasks() if _is_alarm(row)]


def _repeat_from_params(value: Any) -> int:
    try:
        repeat = int(value if value is not None else _DEFAULT_REPEAT)
    except (TypeError, ValueError):
        repeat = _DEFAULT_REPEAT
    return max(1, min(repeat, _MAX_REPEAT))


@ToolRegistry.register("alarm_create")
class AlarmCreateTool(_ReminderToolBase):
    """Set a one-shot or daily alarm that the scheduler speaks aloud."""

    tool_id = "alarm_create"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="alarm_create",
            required_capabilities=["schedule:create"],
            description=(
                "Set an alarm that JARVIS announces aloud when the scheduler is "
                "running ('wake me at 7:30 am'). Use daily=true for a repeating "
                "alarm every day at the same clock time. Use label for what the "
                "alarm is for; it is spoken as the alarm message."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "time": {
                        "type": "string",
                        "description": (
                            "Clock time ('07:30', '7:30 am'), ISO 8601 timestamp, "
                            "or relative delay ('in 15 minutes')."
                        ),
                    },
                    "label": {
                        "type": "string",
                        "description": "What to announce (default 'Alarm').",
                    },
                    "daily": {
                        "type": "boolean",
                        "description": "Repeat every day at this clock time.",
                    },
                    "repeat": {
                        "type": "integer",
                        "description": (
                            "How many times to speak the alarm (1-10, default 2)."
                        ),
                    },
                },
                "required": ["time"],
            },
            category="productivity",
        )

    def execute(self, **params: Any) -> ToolResult:
        time_text = str(params.get("time") or params.get("when") or "").strip()
        label = str(params.get("label") or "").strip() or "Alarm"
        daily = bool(params.get("daily", False))
        repeat = _repeat_from_params(params.get("repeat"))
        if not time_text:
            return self._error(
                "An alarm needs `time` (e.g. '07:30', '7:30 am', 'in 10 minutes')."
            )

        tz_spec = _alarm_timezone()
        payload: Dict[str, Any] = {
            "kind": ALARM_KIND,
            "repeat": repeat,
            "timezone": tz_spec,
            "created_at": _local_now().isoformat(timespec="seconds"),
            "requested_time": time_text,
        }

        if daily:
            clock = _parse_clock(time_text)
            if clock is None:
                return self._error(
                    f"Daily alarms need a clock time such as '07:30' or "
                    f"'7:30 am'; got {time_text!r}."
                )
            hour, minute = clock
            schedule_type = "cron"
            schedule_value = f"{minute} {hour} * * *"
            payload["daily"] = True
            assumed = ""
        else:
            try:
                instant, note = resolve_when(time_text)
            except ValueError as exc:
                return self._error(str(exc))
            schedule_type = "once"
            schedule_value = instant.astimezone(timezone.utc).isoformat(
                timespec="seconds"
            )
            payload["daily"] = False
            assumed = f" ({note})" if note else ""

        try:
            with _open_scheduler() as (_, sched):
                task = sched.create_task(
                    prompt=label,
                    schedule_type=schedule_type,
                    schedule_value=schedule_value,
                    metadata=payload,
                )
        except Exception as exc:  # noqa: BLE001 - report, never fake success
            return self._error(
                f"Could not save the alarm: {type(exc).__name__}: {exc}"
            )

        next_run = getattr(task, "next_run", None) or schedule_value
        if daily:
            hour, minute = _parse_clock(time_text) or (0, 0)
            when_line = (
                f"daily at {hour:02d}:{minute:02d} ({tz_spec})"
            )
        else:
            when_line = f"{_format_when(next_run)} local time{assumed}"
        return ToolResult(
            tool_name=self.tool_id,
            content=(
                f"Alarm {task.id} set for {when_line}: {label}. "
                f"It rings {repeat} time(s) when JARVIS is running ({_poll_hint()}); "
                f"alarms are also saved in `jarvis alarm list` if the scheduler "
                f"was not running at that time."
            ),
            success=True,
            metadata={
                "alarm_id": task.id,
                "scheduled_at": next_run,
                "label": label,
                "repeat": repeat,
                "timezone": tz_spec,
                "daily": daily,
            },
        )


@ToolRegistry.register("alarm_list")
class AlarmListTool(_ReminderToolBase):
    """List alarms that have not fired or been cancelled."""

    tool_id = "alarm_list"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="alarm_list",
            required_capabilities=["schedule:create"],
            description=(
                "List pending alarms with their ids, next ring time, and labels."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "include_completed": {
                        "type": "boolean",
                        "description": "Also list alarms that already fired.",
                    },
                },
                "required": [],
            },
            category="productivity",
        )

    def execute(self, **params: Any) -> ToolResult:
        include_completed = bool(params.get("include_completed", False))
        try:
            with _open_scheduler() as (store, _):
                rows = _alarms(store)
        except Exception as exc:  # noqa: BLE001
            return self._error(
                f"Could not read alarms: {type(exc).__name__}: {exc}"
            )

        rows.sort(key=lambda r: (r.get("next_run") or "", r.get("id") or ""))
        if not include_completed:
            rows = _pending(rows)
        if not rows:
            return ToolResult(
                tool_name=self.tool_id,
                content="No alarms." if include_completed else "No pending alarms.",
                success=True,
            )
        lines = []
        for row in rows:
            status = row.get("status") or "active"
            when = _format_when(row.get("next_run") or row.get("schedule_value"))
            daily = bool((row.get("metadata") or {}).get("daily"))
            suffix = " (daily)" if daily else ""
            lines.append(f"{row['id']} [{status}] {when}{suffix} — {row['prompt']}")
        return ToolResult(
            tool_name=self.tool_id, content="\n".join(lines), success=True
        )


@ToolRegistry.register("alarm_cancel")
class AlarmCancelTool(_ReminderToolBase):
    """Cancel a pending alarm by id."""

    tool_id = "alarm_cancel"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="alarm_cancel",
            required_capabilities=["schedule:create"],
            description=(
                "Cancel a pending alarm. Get the id from alarm_list; an unknown "
                "id is reported as an error."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "alarm_id": {
                        "type": "string",
                        "description": "Alarm id from alarm_list.",
                    },
                },
                "required": ["alarm_id"],
            },
            category="productivity",
        )

    def execute(self, **params: Any) -> ToolResult:
        alarm_id = str(params.get("alarm_id") or "").strip()
        if not alarm_id:
            return self._error("`alarm_id` is required (see alarm_list).")
        try:
            with _open_scheduler() as (store, sched):
                row = store.get_task(alarm_id)
                if row is None or not _is_alarm(row):
                    return self._error(f"No alarm found with id {alarm_id!r}.")
                if row.get("status") == "completed":
                    return self._error(
                        f"Alarm {alarm_id} already rang at "
                        f"{_format_when(row.get('last_run'))}; nothing is left to cancel."
                    )
                if row.get("status") == "cancelled":
                    return ToolResult(
                        tool_name=self.tool_id,
                        content=f"Alarm {alarm_id} was already cancelled.",
                        success=True,
                    )
                sched.cancel_task(alarm_id)
                prompt = row.get("prompt", "")
        except Exception as exc:  # noqa: BLE001
            return self._error(
                f"Could not cancel the alarm: {type(exc).__name__}: {exc}"
            )
        return ToolResult(
            tool_name=self.tool_id,
            content=f"Cancelled alarm {alarm_id}: {prompt}",
            success=True,
            metadata={"alarm_id": alarm_id},
        )


__all__ = [
    "ALARM_KIND",
    "AlarmCancelTool",
    "AlarmCreateTool",
    "AlarmListTool",
]
