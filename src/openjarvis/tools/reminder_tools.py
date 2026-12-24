"""Reminder tools — local, persistent reminders on top of the task scheduler.

Why this exists
---------------
Windows has no addressable reminder API that JARVIS can use without a paid
service or extra install, and the only calendar tools shipped were
Apple-Calendar-only (useless here). Reminders are a core assistant capability,
so they are modelled as one-shot scheduled tasks with ``metadata.kind ==
"reminder"``.

One source of truth
-------------------
Reminders live in the same ``scheduler.db`` the scheduler daemon already owns,
so ``jarvis scheduler list`` and ``jarvis reminder list`` see the same rows. No
second database, no duplicated state.

Delivery, stated honestly
-------------------------
A reminder is "delivered" when it becomes durably visible as due:

* while JARVIS (or ``jarvis scheduler start``) is running, the scheduler fires
  the task, which writes a run-log row without calling the language model;
* either way, ``reminder_due`` computes overdue reminders straight from the
  task table, so a reminder is never lost just because the app was closed.

There is no desktop toast: that would need an extra dependency. The tool says
so instead of pretending a popup happened.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.tools._stubs import BaseTool, ToolSpec

REMINDER_KIND = "reminder"

_UNIT_SECONDS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
}

_RELATIVE_RE = re.compile(
    r"^in\s+(\d+(?:\.\d+)?)\s*([a-zA-Z]+)$", re.IGNORECASE
)
_CLOCK_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", re.IGNORECASE)

_WHEN_HELP = (
    "accepted formats: an ISO 8601 time (e.g. 2026-12-08T18:00:00+05:00), "
    "a relative delay (e.g. 'in 15 minutes', 'in 2 hours'), "
    "or a clock time (e.g. '18:00', 'tomorrow 7:30 am')"
)

# Language models routinely append a full stop to a parameter value
# ("in 10 minutes."). Rejecting that teaches the user nothing, so trailing
# sentence punctuation is stripped before parsing.
_TRAILING_PUNCT = " \t\r\n.,;:!\"'`"

# "at 6pm" / "by 6pm" / "around 6pm" are how people (and local models) phrase
# a clock time.
_PREPOSITION_PREFIXES = ("at ", "by ", "around ")


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _strip_leading_preposition(text: str) -> str:
    lowered = text.lower()
    for prefix in _PREPOSITION_PREFIXES:
        if lowered.startswith(prefix):
            return text[len(prefix):].strip()
    return text


def _parse_iso(value: str) -> Optional[datetime]:
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        # A bare ISO timestamp is what a user means by "local time".
        parsed = parsed.replace(tzinfo=_local_now().tzinfo)
    return parsed


def resolve_when(
    when: str, *, now: Optional[datetime] = None
) -> Tuple[datetime, str]:
    """Resolve a human-friendly time expression to an absolute instant.

    Returns ``(instant, note)`` where *note* records any assumption made, so
    the caller can repeat it back instead of silently guessing.

    Raises :class:`ValueError` with the accepted formats when *when* cannot be
    understood or is in the past.
    """
    if not isinstance(when, str) or not when.strip():
        raise ValueError(f"`when` is required; {_WHEN_HELP}")

    base = now or _local_now()
    start = base
    text = _strip_leading_preposition(when.strip().strip(_TRAILING_PUNCT))
    if not text:
        raise ValueError(f"`when` is required; {_WHEN_HELP}")

    relative = _RELATIVE_RE.match(text)
    if relative:
        amount = float(relative.group(1))
        unit = relative.group(2).lower()
        if unit not in _UNIT_SECONDS:
            raise ValueError(f"unknown unit {unit!r} in {when!r}; {_WHEN_HELP}")
        delta = timedelta(seconds=amount * _UNIT_SECONDS[unit])
        if delta.total_seconds() <= 0:
            raise ValueError(f"{when!r} is not in the future")
        return base + delta, ""

    day_note = ""
    clock_text = text
    lowered = text.lower()
    if lowered.startswith("tomorrow"):
        clock_text = text[len("tomorrow"):].strip()
        base = base + timedelta(days=1)
        day_note = "tomorrow"
    elif lowered.startswith("today"):
        clock_text = text[len("today"):].strip()
        day_note = "today"
    # "tomorrow at 7:30 am" is how both people and models write it, so the
    # preposition can also follow the day word.
    clock_text = _strip_leading_preposition(clock_text)

    clock = _CLOCK_RE.match(clock_text)
    if clock:
        hour = int(clock.group(1))
        minute = int(clock.group(2) or 0)
        meridiem = (clock.group(3) or "").lower()
        if meridiem:
            if not 1 <= hour <= 12:
                raise ValueError(f"hour out of range in {when!r}; {_WHEN_HELP}")
            hour = hour % 12 + (12 if meridiem == "pm" else 0)
        if hour > 23 or minute > 59:
            raise ValueError(f"time out of range in {when!r}; {_WHEN_HELP}")
        target = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        note = day_note
        if target <= start:
            # Compare against the *unshifted* moment. "tomorrow 7:30 am" said
            # at 9 am is 7:30 am tomorrow, not the day after; but "today 18:00"
            # said at 19:00 is in the past and must not be silently moved.
            if day_note:
                raise ValueError(
                    f"{when!r} has already passed; give a future time, "
                    f"{_WHEN_HELP}"
                )
            # "18:00" said at 19:00 almost always means the next 18:00.
            target += timedelta(days=1)
            note = "assumed tomorrow (that time has already passed)"
        return target, note

    parsed = _parse_iso(text)
    if parsed is not None:
        if parsed <= start:
            raise ValueError(
                f"{when!r} is in the past; give a future time, {_WHEN_HELP}"
            )
        return parsed, day_note

    raise ValueError(f"could not understand the time {when!r}; {_WHEN_HELP}")


def _scheduler_db_path() -> str:
    """Resolve the same database file the scheduler daemon uses."""
    from openjarvis.core.config import DEFAULT_CONFIG_DIR, load_config

    config = load_config()
    configured = getattr(getattr(config, "scheduler", None), "db_path", None)
    return str(configured or (DEFAULT_CONFIG_DIR / "scheduler.db"))


@contextmanager
def _open_scheduler():
    """Yield ``(store, scheduler)`` on a short-lived connection."""
    from openjarvis.scheduler.scheduler import TaskScheduler
    from openjarvis.scheduler.store import SchedulerStore

    store = SchedulerStore(_scheduler_db_path())
    try:
        yield store, TaskScheduler(store)
    finally:
        store.close()


def _format_when(value: Optional[str]) -> str:
    if not value:
        return "unknown time"
    parsed = _parse_iso(value)
    if parsed is None:
        return value
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M")


def _poll_hint() -> str:
    try:
        from openjarvis.core.config import load_config

        interval = getattr(load_config().scheduler, "poll_interval", 60)
        return f"the scheduler checks every {interval}s"
    except Exception:  # noqa: BLE001 - a hint must never fail the tool
        return "the scheduler polls periodically"


def _is_reminder(row: Dict[str, Any]) -> bool:
    return str((row.get("metadata") or {}).get("kind") or "") == REMINDER_KIND


def _reminders(store: Any) -> List[Dict[str, Any]]:
    """Every stored task that this module created as a reminder."""
    return [row for row in store.list_tasks() if _is_reminder(row)]


def _pending(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [row for row in rows if row.get("status") in ("active", "paused")]


class _ReminderToolBase(BaseTool):
    is_local = True

    def _error(self, message: str) -> ToolResult:
        return ToolResult(tool_name=self.tool_id, content=message, success=False)


@ToolRegistry.register("reminder_create")
class ReminderCreateTool(_ReminderToolBase):
    """Create a local reminder that survives restarts."""

    tool_id = "reminder_create"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="reminder_create",
            required_capabilities=["schedule:create"],
            description=(
                "Save a reminder for a future time. Use this for anything the "
                "user wants to be reminded of ('remind me to call Sara at 6pm'). "
                "The reminder is stored locally and survives restarts; it "
                "becomes due while JARVIS is running, and stays visible "
                "afterwards even if the app was closed."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "What the user should be reminded of.",
                    },
                    "when": {
                        "type": "string",
                        "description": (
                            "When to remind, as an ISO 8601 time "
                            "(2026-12-08T18:00:00+05:00), a relative delay "
                            "('in 15 minutes'), or a clock time "
                            "('18:00', 'tomorrow 7:30 am')."
                        ),
                    },
                },
                "required": ["text", "when"],
            },
            category="productivity",
        )

    def execute(self, **params: Any) -> ToolResult:
        text = str(params.get("text") or "").strip()
        when = params.get("when")
        if not text:
            return self._error("A reminder needs `text` (what to remind you of).")
        try:
            instant, note = resolve_when(str(when or ""))
        except ValueError as exc:
            return self._error(str(exc))

        payload = {
            "kind": REMINDER_KIND,
            "created_at": _local_now().isoformat(timespec="seconds"),
            "requested_when": str(when or ""),
        }
        scheduled = instant.astimezone(timezone.utc).isoformat(timespec="seconds")
        try:
            with _open_scheduler() as (_, sched):
                task = sched.create_task(
                    prompt=text,
                    schedule_type="once",
                    schedule_value=scheduled,
                    metadata=payload,
                )
        except Exception as exc:  # noqa: BLE001 - report, never fake success
            return self._error(
                f"Could not save the reminder: {type(exc).__name__}: {exc}"
            )

        assumed = f" ({note})" if note else ""
        return ToolResult(
            tool_name=self.tool_id,
            content=(
                f"Reminder {task.id} set for {_format_when(scheduled)} local time"
                f"{assumed}: {text}. It becomes due while JARVIS is running "
                f"({_poll_hint()}); it is also reported as overdue by "
                f"reminder_due if JARVIS was closed at that time."
            ),
            success=True,
            # What the verifier will look for when it re-opens the store.
            metadata={
                "reminder_id": task.id,
                "scheduled_at": scheduled,
                "prompt": text,
            },
        )

    def verify(
        self,
        params: dict[str, Any],
        result: ToolResult,
    ) -> Optional[VerificationResult]:
        """Re-open the scheduler store and confirm the row is really there.

        The store is reopened rather than reused, so this checks durable state
        and not the object the tool just built. A row that is missing, belongs
        to another prompt, or sits at a different time resolves to
        ``verification_failed``.
        """
        reminder_id = result.metadata.get("reminder_id")
        scheduled = result.metadata.get("scheduled_at")
        prompt = result.metadata.get("prompt")
        matched = False

        if all(isinstance(v, str) and v for v in (reminder_id, scheduled, prompt)):
            try:
                with _open_scheduler() as (store, _):
                    row = store.get_task(reminder_id)
                matched = bool(
                    row
                    and row.get("prompt") == prompt
                    and row.get("schedule_value") == scheduled
                    and row.get("status") == "active"
                    and _is_reminder(row)
                )
            except Exception:  # noqa: BLE001 - fail closed, never raise
                matched = False

        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="reminder_create.read_back",
            evidence={"state_read_back_matched": matched},
        )


@ToolRegistry.register("reminder_list")
class ReminderListTool(_ReminderToolBase):
    """List reminders that have not fired yet."""

    tool_id = "reminder_list"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="reminder_list",
            required_capabilities=["schedule:create"],
            description=(
                "List pending reminders with their ids and due times. Use "
                "before cancelling or rescheduling so the id is real."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "include_completed": {
                        "type": "boolean",
                        "description": (
                            "Also list reminders that already became due. "
                            "Defaults to false."
                        ),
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
                rows = _reminders(store)
        except Exception as exc:  # noqa: BLE001
            return self._error(
                f"Could not read reminders: {type(exc).__name__}: {exc}"
            )

        rows.sort(key=lambda r: (r.get("next_run") or "", r.get("id") or ""))
        if not include_completed:
            rows = _pending(rows)
        if not rows:
            return ToolResult(
                tool_name=self.tool_id,
                content="No reminders." if include_completed else "No pending reminders.",
                success=True,
            )

        lines = []
        for row in rows:
            status = row.get("status") or "active"
            when = _format_when(row.get("next_run") or row.get("schedule_value"))
            lines.append(f"{row['id']} [{status}] {when} — {row['prompt']}")
        return ToolResult(
            tool_name=self.tool_id, content="\n".join(lines), success=True
        )


@ToolRegistry.register("reminder_cancel")
class ReminderCancelTool(_ReminderToolBase):
    """Cancel a pending reminder by id."""

    tool_id = "reminder_cancel"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="reminder_cancel",
            required_capabilities=["schedule:create"],
            description=(
                "Cancel a pending reminder. Get the id from reminder_list; "
                "an unknown id is reported as an error rather than silently "
                "doing nothing."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "reminder_id": {
                        "type": "string",
                        "description": "Reminder id from reminder_list.",
                    },
                },
                "required": ["reminder_id"],
            },
            category="productivity",
        )

    def execute(self, **params: Any) -> ToolResult:
        reminder_id = str(params.get("reminder_id") or "").strip()
        if not reminder_id:
            return self._error("`reminder_id` is required (see reminder_list).")
        try:
            with _open_scheduler() as (store, sched):
                row = store.get_task(reminder_id)
                if row is None or not _is_reminder(row):
                    return self._error(f"No reminder found with id {reminder_id!r}.")
                if row.get("status") == "completed":
                    return self._error(
                        f"Reminder {reminder_id} already became due at "
                        f"{_format_when(row.get('last_run'))}; there is nothing "
                        "left to cancel."
                    )
                if row.get("status") == "cancelled":
                    return ToolResult(
                        tool_name=self.tool_id,
                        content=f"Reminder {reminder_id} was already cancelled.",
                        success=True,
                    )
                sched.cancel_task(reminder_id)
                prompt = row.get("prompt", "")
        except Exception as exc:  # noqa: BLE001
            return self._error(
                f"Could not cancel the reminder: {type(exc).__name__}: {exc}"
            )
        return ToolResult(
            tool_name=self.tool_id,
            content=f"Cancelled reminder {reminder_id}: {prompt}",
            success=True,
            metadata={"reminder_id": reminder_id},
        )

    def verify(
        self,
        params: dict[str, Any],
        result: ToolResult,
    ) -> Optional[VerificationResult]:
        """Confirm the row really is cancelled by re-reading the store."""
        reminder_id = result.metadata.get("reminder_id") or params.get("reminder_id")
        matched = False
        if isinstance(reminder_id, str) and reminder_id:
            try:
                with _open_scheduler() as (store, _):
                    row = store.get_task(reminder_id)
                matched = bool(
                    row
                    and _is_reminder(row)
                    and row.get("status") == "cancelled"
                )
            except Exception:  # noqa: BLE001 - fail closed
                matched = False

        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="reminder_cancel.read_back",
            evidence={"state_read_back_matched": matched},
        )


@ToolRegistry.register("reminder_due")
class ReminderDueTool(_ReminderToolBase):
    """Report reminders that are due, including overdue ones."""

    tool_id = "reminder_due"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="reminder_due",
            required_capabilities=["schedule:create"],
            description=(
                "Report which reminders are due right now: ones that already "
                "fired (with when they fired) and ones that came due while "
                "JARVIS was closed. Call this when the user asks 'what's due', "
                "'any reminders?', or at the start of a session."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Maximum reminders to report (default 10).",
                    },
                    "window_hours": {
                        "type": "integer",
                        "description": (
                            "How far back to look for reminders that already "
                            "fired (default 24 hours)."
                        ),
                    },
                },
                "required": [],
            },
            category="productivity",
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            limit = int(params.get("limit", 10))
        except (TypeError, ValueError):
            limit = 10
        limit = max(1, min(limit, 100))
        try:
            window_hours = float(params.get("window_hours", 24))
        except (TypeError, ValueError):
            window_hours = 24.0
        window_hours = max(0.0, min(window_hours, 24 * 365))

        now = _local_now()
        cutoff = now - timedelta(hours=window_hours)
        try:
            with _open_scheduler() as (store, _):
                rows = _reminders(store)
                logs = {
                    row["id"]: store.get_run_logs(row["id"], limit=1)
                    for row in rows
                }
        except Exception as exc:  # noqa: BLE001
            return self._error(
                f"Could not read reminders: {type(exc).__name__}: {exc}"
            )

        fired: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []
        overdue: List[Dict[str, Any]] = []
        for row in rows:
            entry = logs.get(row["id"]) or []
            last = entry[0] if entry else None
            if last is not None:
                finished = _parse_iso(str(last.get("finished_at") or ""))
                if finished is None or finished >= cutoff:
                    fired.append(("fired", row, last))
                continue
            due_at = _parse_iso(str(row.get("next_run") or ""))
            if due_at is not None and due_at <= now and row.get("status") == "active":
                overdue.append(row)

        fired.sort(key=lambda item: item[2].get("finished_at") or "", reverse=True)

        lines: List[str] = []
        for _, row, last in fired[:limit]:
            stamp = _format_when(last.get("finished_at"))
            lines.append(f"FIRED {stamp} — {row['prompt']} (id {row['id']})")
        for row in overdue[: max(0, limit - len(lines))]:
            lines.append(
                f"DUE {_format_when(row.get('next_run'))} — {row['prompt']} "
                f"(id {row['id']}); it came due while JARVIS was not running"
            )

        if not lines:
            return ToolResult(
                tool_name=self.tool_id,
                content="Nothing is due right now.",
                success=True,
            )
        return ToolResult(
            tool_name=self.tool_id, content="\n".join(lines), success=True
        )


_register_builtin_verifier_safely(
    ReminderCreateTool,
    "verify",
    "reminder_create.read_back",
)
_register_builtin_verifier_safely(
    ReminderCancelTool,
    "verify",
    "reminder_cancel.read_back",
)


__all__ = [
    "REMINDER_KIND",
    "ReminderCancelTool",
    "ReminderCreateTool",
    "ReminderDueTool",
    "ReminderListTool",
    "resolve_when",
]
