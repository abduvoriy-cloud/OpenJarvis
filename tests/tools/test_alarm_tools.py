"""Tests for the alarm tools and their scheduler integration."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from openjarvis.core.registry import ToolRegistry
from openjarvis.scheduler.scheduler import ScheduledTask, TaskScheduler
from openjarvis.scheduler.store import SchedulerStore
from openjarvis.tools import reminder_tools
from openjarvis.tools.alarm_tools import (
    AlarmCancelTool,
    AlarmCreateTool,
    AlarmListTool,
)


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "scheduler.db"
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: str(path))
    return path


@pytest.fixture
def tashkent(monkeypatch):
    import openjarvis.core.config as config_mod

    monkeypatch.setattr(
        config_mod,
        "load_config",
        lambda: SimpleNamespace(
            scheduler=SimpleNamespace(timezone="Asia/Tashkent")
        ),
    )


def test_alarm_tools_are_registered():
    ToolRegistry.register_value("alarm_create", AlarmCreateTool)
    ToolRegistry.register_value("alarm_list", AlarmListTool)
    ToolRegistry.register_value("alarm_cancel", AlarmCancelTool)
    for key in ("alarm_create", "alarm_list", "alarm_cancel"):
        assert ToolRegistry.contains(key)


def test_one_shot_alarm_is_stored_with_alarm_metadata(db_path, tashkent):
    result = AlarmCreateTool().execute(time="in 2 hours", label="Take medicine")
    assert result.success, result.content

    store = SchedulerStore(str(db_path))
    try:
        rows = store.list_tasks()
    finally:
        store.close()

    assert len(rows) == 1
    row = rows[0]
    assert row["prompt"] == "Take medicine"
    assert row["schedule_type"] == "once"
    assert row["status"] == "active"
    meta = row["metadata"]
    assert meta["kind"] == "alarm"
    assert meta["repeat"] == 2
    assert meta["daily"] is False
    assert meta["timezone"] == "Asia/Tashkent"


def test_repeat_is_clamped_to_a_sane_range(db_path, tashkent):
    high = AlarmCreateTool().execute(time="in 1 hour", repeat=50)
    low = AlarmCreateTool().execute(time="in 2 hours", repeat=0)
    assert high.metadata["repeat"] == 10
    assert low.metadata["repeat"] == 1


def test_daily_alarm_uses_cron_in_the_configured_timezone(db_path, tashkent):
    result = AlarmCreateTool().execute(time="7:30 am", label="Wake up", daily=True)
    assert result.success, result.content
    assert "daily at 07:30" in result.content
    assert "Asia/Tashkent" in result.content

    store = SchedulerStore(str(db_path))
    try:
        row = store.list_tasks()[0]
    finally:
        store.close()

    assert row["schedule_type"] == "cron"
    assert row["schedule_value"] == "30 7 * * *"
    meta = row["metadata"]
    assert meta["kind"] == "alarm"
    assert meta["daily"] is True
    assert meta["timezone"] == "Asia/Tashkent"
    next_run = datetime.fromisoformat(row["next_run"])
    local = next_run.astimezone(ZoneInfo("Asia/Tashkent"))
    assert (local.hour, local.minute) == (7, 30)


def test_daily_alarm_accepts_a_plain_clock_time(db_path, tashkent):
    result = AlarmCreateTool().execute(time="18:05", daily=True)
    assert result.success, result.content
    store = SchedulerStore(str(db_path))
    try:
        row = store.list_tasks()[0]
    finally:
        store.close()
    assert row["schedule_value"] == "5 18 * * *"


def test_daily_alarm_rejects_a_relative_time(db_path, tashkent):
    result = AlarmCreateTool().execute(time="in 10 minutes", daily=True)
    assert result.success is False
    assert "clock time" in result.content


def test_bad_time_is_reported_with_accepted_formats(db_path, tashkent):
    result = AlarmCreateTool().execute(time="whenever")
    assert result.success is False
    assert "accepted formats" in result.content


def test_missing_time_is_rejected(db_path, tashkent):
    result = AlarmCreateTool().execute(label="No time")
    assert result.success is False
    assert "time" in result.content


def test_list_and_cancel_round_trip(db_path, tashkent):
    created = AlarmCreateTool().execute(time="in 3 hours", label="Call mom")
    alarm_id = created.metadata["alarm_id"]

    listed = AlarmListTool().execute()
    assert listed.success
    assert alarm_id in listed.content
    assert "Call mom" in listed.content

    cancelled = AlarmCancelTool().execute(alarm_id=alarm_id)
    assert cancelled.success
    assert "Cancelled alarm" in cancelled.content

    pending = AlarmListTool().execute()
    assert pending.content == "No pending alarms."


def test_cancel_unknown_id_is_an_error(db_path, tashkent):
    result = AlarmCancelTool().execute(alarm_id="nope")
    assert result.success is False
    assert "No alarm found" in result.content


def test_daily_alarm_listing_marks_daily(db_path, tashkent):
    AlarmCreateTool().execute(time="7:00", label="Stand up", daily=True)
    listed = AlarmListTool().execute()
    assert "(daily)" in listed.content
    assert "Stand up" in listed.content


def test_reminder_list_does_not_show_alarms(db_path, tashkent):
    from openjarvis.tools.reminder_tools import ReminderListTool

    AlarmCreateTool().execute(time="in 1 hour", label="Alarm only")
    listed = ReminderListTool().execute()
    assert "Alarm only" not in listed.content


def test_scheduler_fires_alarm_without_calling_the_model(db_path):
    store = SchedulerStore(str(db_path))
    try:
        store.save_task(
            {
                "id": "al1",
                "prompt": "Wake up",
                "schedule_type": "once",
                "schedule_value": "2026-12-08T10:26:22+00:00",
                "status": "active",
                "next_run": "2026-12-08T10:26:22+00:00",
                "metadata": {"kind": "alarm", "repeat": 3},
            }
        )
        system = SimpleNamespace(ask=MagicMock(side_effect=AssertionError("model called")))
        seen = []
        sched = TaskScheduler(
            store,
            system,
            on_reminder=lambda tid, text: seen.append((tid, text)),
        )
        sched._execute_task(ScheduledTask.from_dict(store.get_task("al1")))

        assert seen == [("al1", "Wake up")]
        assert store.get_run_logs("al1")[0]["success"] == 1
        assert store.get_task("al1")["status"] == "completed"
        system.ask.assert_not_called()
    finally:
        store.close()


def test_scheduler_announces_a_finished_digest_task(db_path):
    store = SchedulerStore(str(db_path))
    try:
        store.save_task(
            {
                "id": "dg1",
                "prompt": "Generate my morning digest",
                "schedule_type": "cron",
                "schedule_value": "0 5 * * *",
                "status": "active",
                "next_run": "2026-12-08T10:26:22+00:00",
                "agent": "morning_digest",
                "metadata": {"timezone": "Asia/Tashkent"},
            }
        )
        system = SimpleNamespace(ask=lambda prompt, **kw: "Good morning. All quiet.")
        seen = []
        sched = TaskScheduler(
            store,
            system,
            on_reminder=lambda tid, text: seen.append((tid, text)),
        )
        sched._execute_task(ScheduledTask.from_dict(store.get_task("dg1")))

        assert seen == [("dg1", "Good morning. All quiet.")]
        assert store.get_run_logs("dg1")[0]["success"] == 1
        # A cron task stays active after firing.
        assert store.get_task("dg1")["status"] == "active"
    finally:
        store.close()


def test_fixed_offset_timezone_evaluates_cron(monkeypatch):
    nxt = TaskScheduler._compute_next_cron(
        "30 7 * * *",
        datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc),
        "UTC+05:00",
    )
    assert nxt == "2026-12-25T02:30:00+00:00"


def test_alarm_timezone_falls_back_to_utc_offset(monkeypatch):
    import openjarvis.core.config as config_mod
    from openjarvis.tools import alarm_tools

    monkeypatch.setattr(
        config_mod,
        "load_config",
        lambda: SimpleNamespace(scheduler=SimpleNamespace(timezone="")),
    )
    spec = alarm_tools._alarm_timezone()
    assert spec.startswith("UTC+") or spec.startswith("UTC-")
