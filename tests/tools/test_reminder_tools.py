"""Tests for the reminder tools.

Reminders are the Windows-appropriate replacement for the Apple-only calendar
tools. They are one-shot scheduled tasks tagged ``metadata.kind == "reminder"``,
so these tests also pin the contract between the two subsystems:

* the time parser accepts the three shapes the tool advertises and rejects
  everything else with the accepted formats, instead of guessing;
* creating a reminder writes exactly one row to the scheduler store;
* firing a reminder records it as due **without** calling the language model
  (a reminder is not a prompt);
* a reminder fires even when no execution system is attached, while an
  ordinary scheduled prompt still does not (the P1-12 rule).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from openjarvis.core.registry import ToolRegistry
from openjarvis.scheduler.scheduler import ScheduledTask, TaskScheduler
from openjarvis.scheduler.store import SchedulerStore
from openjarvis.tools import reminder_tools
from openjarvis.tools.reminder_tools import (
    ReminderCancelTool,
    ReminderCreateTool,
    ReminderDueTool,
    ReminderListTool,
    resolve_when,
)


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "scheduler.db"
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: str(path))
    return path


@pytest.fixture
def store(db_path):
    s = SchedulerStore(str(db_path))
    try:
        yield s
    finally:
        s.close()


# -- time parsing ------------------------------------------------------------


def test_relative_minutes():
    now = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
    instant, note = resolve_when("in 15 minutes", now=now)
    assert instant == now + timedelta(minutes=15)
    assert note == ""


@pytest.mark.parametrize(
    "text,seconds",
    [("in 30 seconds", 30), ("in 2 hours", 7200), ("in 1 day", 86400)],
)
def test_relative_units(text, seconds):
    now = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
    instant, _ = resolve_when(text, now=now)
    assert instant == now + timedelta(seconds=seconds)


def test_iso_timestamp_is_honoured():
    now = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
    instant, _ = resolve_when("2026-12-08T18:30:00+00:00", now=now)
    assert instant.astimezone(timezone.utc) == datetime(
        2026, 12, 8, 18, 30, tzinfo=timezone.utc
    )


def test_iso_in_the_past_is_rejected():
    now = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="in the past"):
        resolve_when("2020-01-01T00:00:00+00:00", now=now)


def test_clock_time_already_passed_rolls_to_tomorrow_with_a_note():
    now = datetime(2026, 12, 8, 19, 0).astimezone()
    instant, note = resolve_when("18:00", now=now)
    assert instant.date() == (now + timedelta(days=1)).date()
    assert "tomorrow" in note


def test_clock_time_later_today_stays_today():
    now = datetime(2026, 12, 8, 9, 0).astimezone()
    instant, note = resolve_when("18:00", now=now)
    assert instant.date() == now.date()
    assert note == ""


def test_explicit_tomorrow_with_am_pm():
    now = datetime(2026, 12, 8, 9, 0).astimezone()
    instant, _ = resolve_when("tomorrow 7:30 pm", now=now)
    assert instant.date() == (now + timedelta(days=1)).date()
    assert (instant.hour, instant.minute) == (19, 30)


def test_unparseable_time_lists_the_accepted_formats():
    with pytest.raises(ValueError, match="accepted formats"):
        resolve_when("sometime after lunch")


@pytest.mark.parametrize(
    "text",
    ["in 10 minutes.", "in 10 minutes,", " in 10 minutes! ", "in 10 minutes;"],
)
def test_trailing_sentence_punctuation_is_tolerated(text):
    """Local models routinely end a parameter value with a full stop.

    Observed in a real session: qwen3.5 emitted ``when="in 1 minutes."`` and
    the whole reminder failed on the period alone.
    """
    now = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
    instant, _ = resolve_when(text, now=now)
    assert instant == now + timedelta(minutes=10)


@pytest.mark.parametrize("text", ["at 6pm", "6pm", "18:00", "at 18:00"])
def test_clock_variants_people_actually_say(text):
    now = datetime(2026, 12, 8, 9, 0).astimezone()
    instant, _ = resolve_when(text, now=now)
    assert (instant.hour, instant.minute) == (18, 0)


def test_tomorrow_with_am_time_is_not_pushed_a_further_day():
    """Regression: "tomorrow 7:30 am" said at 9 am used to roll two days."""
    now = datetime(2026, 12, 8, 9, 0).astimezone()
    instant, _ = resolve_when("tomorrow 7:30 am", now=now)
    assert instant.date() == (now + timedelta(days=1)).date()
    assert (instant.hour, instant.minute) == (7, 30)


def test_explicit_time_that_already_passed_today_is_rejected_not_moved():
    now = datetime(2026, 12, 8, 19, 0).astimezone()
    with pytest.raises(ValueError, match="already passed"):
        resolve_when("today 18:00", now=now)


def test_empty_time_is_rejected():
    with pytest.raises(ValueError, match="required"):
        resolve_when("   ")


# -- reminder_create ---------------------------------------------------------


def test_create_writes_one_reminder_row(db_path, store):
    result = ReminderCreateTool().execute(text="call Sara", when="in 10 minutes")
    assert result.success is True
    rows = store.list_tasks()
    assert len(rows) == 1
    row = rows[0]
    assert row["prompt"] == "call Sara"
    assert row["metadata"]["kind"] == "reminder"
    assert row["schedule_type"] == "once"
    assert row["status"] == "active"
    assert row["id"] in result.content


def test_create_rejects_empty_text_without_storing_anything(store):
    result = ReminderCreateTool().execute(text="  ", when="in 10 minutes")
    assert result.success is False
    assert "text" in result.content
    assert store.list_tasks() == []


def test_create_rejects_a_bad_time_without_storing_anything(store):
    result = ReminderCreateTool().execute(text="call Sara", when="whenever")
    assert result.success is False
    assert "accepted formats" in result.content
    assert store.list_tasks() == []


def test_create_reports_assumptions_it_made():
    now = datetime.now().astimezone()
    past_clock = (now - timedelta(hours=2)).strftime("%H:%M")
    result = ReminderCreateTool().execute(text="stretch", when=past_clock)
    assert result.success is True
    assert "assumed tomorrow" in result.content


# -- reminder_list / reminder_cancel ----------------------------------------


def test_list_is_empty_by_default(db_path):
    result = ReminderListTool().execute()
    assert result.success is True
    assert result.content == "No pending reminders."


def test_list_shows_pending_reminder(db_path):
    ReminderCreateTool().execute(text="call Sara", when="in 30 minutes")
    result = ReminderListTool().execute()
    assert "call Sara" in result.content
    assert "[active]" in result.content


def test_list_hides_completed_ones_unless_asked(db_path, store):
    created = ReminderCreateTool().execute(text="old", when="in 30 minutes")
    reminder_id = created.content.split()[1]
    sched = TaskScheduler(store)
    sched._execute_task(ScheduledTask.from_dict(store.get_task(reminder_id)))

    assert "old" not in ReminderListTool().execute().content
    assert "old" in ReminderListTool().execute(include_completed=True).content


def test_cancel_unknown_id_fails_honestly(db_path):
    result = ReminderCancelTool().execute(reminder_id="does-not-exist")
    assert result.success is False
    assert "No reminder found" in result.content


def test_cancel_marks_the_reminder_cancelled(db_path, store):
    created = ReminderCreateTool().execute(text="call Sara", when="in 30 minutes")
    reminder_id = created.content.split()[1]

    result = ReminderCancelTool().execute(reminder_id=reminder_id)
    assert result.success is True
    assert store.get_task(reminder_id)["status"] == "cancelled"
    assert ReminderListTool().execute().content == "No pending reminders."


def test_cancelling_a_fired_reminder_says_nothing_is_left(store):
    sched = TaskScheduler(store)
    task = sched.create_task(
        prompt="already happened",
        schedule_type="once",
        schedule_value="2026-01-01T00:00:00+00:00",
        metadata={"kind": "reminder"},
    )
    sched._execute_task(ScheduledTask.from_dict(store.get_task(task.id)))

    result = ReminderCancelTool().execute(reminder_id=task.id)
    assert result.success is False
    assert "already became due" in result.content


# -- firing / reminder_due ---------------------------------------------------


def test_firing_a_reminder_does_not_call_the_language_model(store):
    sched = TaskScheduler(store, system=MagicMock())
    task = sched.create_task(
        prompt="call Sara",
        schedule_type="once",
        schedule_value="2026-01-01T00:00:00+00:00",
        metadata={"kind": "reminder"},
    )
    sched._execute_task(ScheduledTask.from_dict(store.get_task(task.id)))

    sched._system.ask.assert_not_called()
    log = store.get_run_logs(task.id)[0]
    assert log["success"] == 1
    assert log["result"] == "call Sara"
    assert log["error"] == ""
    assert "dry-run" not in log["result"]


def test_reminder_fires_even_with_no_execution_system(store):
    """The P1-12 rule applies to prompts, not reminders: a reminder's
    'execution' is making itself durably due, which needs no system."""
    sched = TaskScheduler(store)
    task = sched.create_task(
        prompt="stretch",
        schedule_type="once",
        schedule_value="2026-01-01T00:00:00+00:00",
        metadata={"kind": "reminder"},
    )
    sched._execute_task(ScheduledTask.from_dict(store.get_task(task.id)))
    log = store.get_run_logs(task.id)[0]
    assert log["success"] == 1
    assert "dry-run" not in log["result"]


def test_ordinary_prompt_without_system_is_still_a_failure(store):
    sched = TaskScheduler(store)
    task = sched.create_task(
        prompt="summarise my day",
        schedule_type="once",
        schedule_value="2026-01-01T00:00:00+00:00",
    )
    sched._execute_task(ScheduledTask.from_dict(store.get_task(task.id)))
    log = store.get_run_logs(task.id)[0]
    assert log["success"] in (0, False)
    assert "not run" in log["error"]


def test_due_reports_a_reminder_that_fired(db_path, store):
    created = ReminderCreateTool().execute(text="call Sara", when="in 1 minute")
    reminder_id = created.content.split()[1]
    TaskScheduler(store)._execute_task(
        ScheduledTask.from_dict(store.get_task(reminder_id))
    )

    result = ReminderDueTool().execute()
    assert result.success is True
    assert "FIRED" in result.content
    assert "call Sara" in result.content


def test_due_reports_an_overdue_reminder_whose_scheduler_never_ran(db_path, store):
    sched = TaskScheduler(store)
    task = sched.create_task(
        prompt="take medicine",
        schedule_type="once",
        schedule_value=(datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
        metadata={"kind": "reminder"},
    )
    result = ReminderDueTool().execute()
    assert "DUE" in result.content
    assert "take medicine" in result.content
    assert task.id in result.content


def test_due_is_silent_when_nothing_is_due(db_path):
    resolved, _ = resolve_when("in 2 hours")
    ReminderCreateTool().execute(
        text="later", when=resolved.isoformat(timespec="seconds")
    )
    result = ReminderDueTool().execute()
    assert result.success is True
    assert result.content == "Nothing is due right now."


def test_due_ignores_a_cancelled_reminder(db_path, store):
    created = ReminderCreateTool().execute(text="cancelled one", when="in 1 minute")
    reminder_id = created.content.split()[1]
    TaskScheduler(store).cancel_task(reminder_id)
    result = ReminderDueTool().execute()
    assert "cancelled one" not in result.content


# -- registration ------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["reminder_create", "reminder_list", "reminder_cancel", "reminder_due"],
)
def test_reminder_tools_are_registered(name):
    # The suite clears every registry between tests while modules stay in
    # sys.modules, so the class-level decorator has to be re-run explicitly.
    import importlib

    if not ToolRegistry.contains(name):
        importlib.reload(reminder_tools)
    assert ToolRegistry.contains(name)
    entry = ToolRegistry.get(name)
    tool = entry() if isinstance(entry, type) else entry
    assert tool.is_local is True
    assert tool.spec.category == "productivity"
    assert tool.spec.requires_confirmation is False
