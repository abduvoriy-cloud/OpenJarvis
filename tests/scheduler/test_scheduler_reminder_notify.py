"""The fired reminder must reach the person, not only the database.

A reminder that writes a run log nobody reads is not a reminder. The scheduler
takes an optional ``on_reminder`` callback so the CLI can print the text; these
tests pin the contract and its ordering.
"""

from __future__ import annotations

import pytest

from openjarvis.scheduler.scheduler import ScheduledTask, TaskScheduler
from openjarvis.scheduler.store import SchedulerStore


def _reminder_task(task_id: str = "rem1", prompt: str = "take the bins out") -> dict:
    return {
        "id": task_id,
        "prompt": prompt,
        "schedule_type": "once",
        "schedule_value": "2026-12-08T10:26:22+00:00",
        "status": "active",
        "next_run": "2026-12-08T10:26:22+00:00",
        "metadata": {"kind": "reminder"},
    }


@pytest.fixture
def store(tmp_path):
    s = SchedulerStore(str(tmp_path / "scheduler.db"))
    try:
        yield s
    finally:
        s.close()


def test_callback_receives_the_reminder_text(store):
    seen = []
    store.save_task(_reminder_task())
    sched = TaskScheduler(store, on_reminder=lambda tid, text: seen.append((tid, text)))

    sched._execute_task(ScheduledTask.from_dict(store.get_task("rem1")))

    assert seen == [("rem1", "take the bins out")]


def test_callback_runs_only_after_the_run_is_recorded(store):
    """Ordering matters: a printed reminder must never outrun its own log."""
    store.save_task(_reminder_task())
    observed = {}

    def on_reminder(task_id: str, text: str) -> None:
        observed["logs"] = store.get_run_logs(task_id)
        observed["status"] = store.get_task(task_id)["status"]

    sched = TaskScheduler(store, on_reminder=on_reminder)
    sched._execute_task(ScheduledTask.from_dict(store.get_task("rem1")))

    assert observed["logs"], "the reminder was announced before its run was logged"
    assert observed["logs"][0]["success"] == 1
    assert observed["status"] == "completed"


def test_a_failing_callback_does_not_lose_the_reminder(store, caplog):
    """A notifier bug must not crash the poll loop or undo the record."""
    store.save_task(_reminder_task())

    def boom(task_id: str, text: str) -> None:
        raise RuntimeError("notifier exploded")

    sched = TaskScheduler(store, on_reminder=boom)
    sched._execute_task(ScheduledTask.from_dict(store.get_task("rem1")))

    task = store.get_task("rem1")
    assert task["status"] == "completed"
    assert store.get_run_logs("rem1")[0]["success"] == 1


def test_ordinary_scheduled_tasks_do_not_trigger_the_reminder_callback(store):
    """Only ``metadata.kind == "reminder"`` is a reminder."""
    seen = []
    store.save_task(
        {
            "id": "task1",
            "prompt": "summarise the news",
            "schedule_type": "once",
            "schedule_value": "2026-12-08T10:26:22+00:00",
            "status": "active",
            "next_run": "2026-12-08T10:26:22+00:00",
            "metadata": {},
        }
    )
    system = type("System", (), {"ask": lambda self, prompt, **kw: "summary"})()
    sched = TaskScheduler(
        store, system, on_reminder=lambda tid, text: seen.append(text)
    )

    sched._execute_task(ScheduledTask.from_dict(store.get_task("task1")))

    assert seen == []
    assert store.get_run_logs("task1")[0]["result"] == "summary"


def test_no_callback_is_silent_by_default(store):
    store.save_task(_reminder_task())
    sched = TaskScheduler(store)
    sched._execute_task(ScheduledTask.from_dict(store.get_task("rem1")))
    assert store.get_run_logs("rem1")[0]["success"] == 1
