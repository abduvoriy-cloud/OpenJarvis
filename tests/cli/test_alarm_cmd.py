"""CLI-level tests for ``jarvis alarm`` and the scheduler announcer."""

from __future__ import annotations

import io

import pytest
from click.testing import CliRunner
from rich.console import Console

from openjarvis.cli import cli, scheduler_cmd
from openjarvis.scheduler.store import SchedulerStore
from openjarvis.tools import reminder_tools


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = tmp_path / "scheduler.db"
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: str(path))
    return path


def _save(store: SchedulerStore, **overrides) -> None:
    row = {
        "id": "row1",
        "prompt": "Default",
        "schedule_type": "once",
        "schedule_value": "2026-12-08T10:26:22+00:00",
        "status": "active",
        "next_run": "2026-12-08T10:26:22+00:00",
        "metadata": {},
    }
    row.update(overrides)
    store.save_task(row)


def test_alarm_group_is_registered():
    result = CliRunner().invoke(cli, ["alarm", "--help"])
    assert result.exit_code == 0
    for sub in ("set", "list", "cancel", "test"):
        assert sub in result.output


def test_set_then_list_round_trip(isolated_db):
    runner = CliRunner()
    created = runner.invoke(
        cli, ["alarm", "set", "in 2 hours", "--label", "Take medicine"]
    )
    assert created.exit_code == 0, created.output
    assert "Take medicine" in " ".join(created.output.split())

    listed = runner.invoke(cli, ["alarm", "list"])
    assert listed.exit_code == 0
    assert "Take medicine" in " ".join(listed.output.split())


def test_daily_alarm_shows_daily_in_list(isolated_db):
    runner = CliRunner()
    created = runner.invoke(cli, ["alarm", "set", "7:30 am", "--daily"])
    assert created.exit_code == 0, created.output

    listed = runner.invoke(cli, ["alarm", "list"])
    assert listed.exit_code == 0
    assert "(daily)" in listed.output


def test_bad_time_exits_nonzero(isolated_db):
    result = CliRunner().invoke(cli, ["alarm", "set", "whenever"])
    assert result.exit_code == 1
    assert "accepted formats" in result.output


def test_daily_with_relative_time_exits_nonzero(isolated_db):
    result = CliRunner().invoke(cli, ["alarm", "set", "in 5 minutes", "--daily"])
    assert result.exit_code == 1
    assert "clock time" in result.output


def test_cancel_unknown_id_exits_nonzero(isolated_db):
    result = CliRunner().invoke(cli, ["alarm", "cancel", "nope"])
    assert result.exit_code == 1
    assert "No alarm found" in result.output


def test_cancel_round_trip(isolated_db):
    runner = CliRunner()
    created = runner.invoke(cli, ["alarm", "set", "in 1 hour"])
    alarm_id = created.output.split("Alarm ")[1].split(" set")[0]
    cancelled = runner.invoke(cli, ["alarm", "cancel", alarm_id])
    assert cancelled.exit_code == 0, cancelled.output
    assert "Cancelled alarm" in cancelled.output


def test_alarm_list_with_brackets_is_not_eaten(isolated_db):
    runner = CliRunner()
    created = runner.invoke(
        cli, ["alarm", "set", "in 1 hour", "--label", "check [urgent] inbox"]
    )
    assert created.exit_code == 0, created.output
    listed = runner.invoke(cli, ["alarm", "list"])
    assert "[urgent]" in listed.output


def test_alarm_test_command_speaks(monkeypatch):
    spoken = []
    monkeypatch.setattr(
        "openjarvis.speech.announce.announce",
        lambda text, repeat=1, **kw: spoken.append((text, repeat)) or True,
    )
    result = CliRunner().invoke(
        cli, ["alarm", "test", "--text", "Wake up", "--repeat", "2"]
    )
    assert result.exit_code == 0, result.output
    assert spoken == [("Wake up", 2)]


def test_alarm_test_failure_exits_nonzero(monkeypatch):
    monkeypatch.setattr(
        "openjarvis.speech.announce.announce", lambda *a, **kw: False
    )
    result = CliRunner().invoke(cli, ["alarm", "test"])
    assert result.exit_code == 1
    assert "Could not speak" in result.output


def test_announcer_prints_and_speaks_alarm_with_repeat(monkeypatch, tmp_path):
    store = SchedulerStore(str(tmp_path / "scheduler.db"))
    try:
        _save(
            store,
            id="al1",
            prompt="Wake up",
            metadata={"kind": "alarm", "repeat": 3},
        )
        buffer = io.StringIO()
        console = Console(file=buffer, force_terminal=False, width=200)
        spoken = []
        monkeypatch.setattr(
            "openjarvis.speech.announce.announce",
            lambda text, repeat=1, **kw: spoken.append((text, repeat)) or True,
        )
        announce = scheduler_cmd._make_announcer(console, store)
        announce("al1", "Wake up")

        output = buffer.getvalue()
        assert "Alarm" in output
        assert "Wake up" in output
        assert spoken == [("Wake up", 3)]
    finally:
        store.close()


def test_announcer_prints_reminder_and_speaks_once(monkeypatch, tmp_path):
    store = SchedulerStore(str(tmp_path / "scheduler.db"))
    try:
        _save(store, id="r1", prompt="Call the dentist", metadata={"kind": "reminder"})
        buffer = io.StringIO()
        console = Console(file=buffer, force_terminal=False, width=200)
        spoken = []
        monkeypatch.setattr(
            "openjarvis.speech.announce.announce",
            lambda text, repeat=1, **kw: spoken.append((text, repeat)) or True,
        )
        scheduler_cmd._make_announcer(console, store)("r1", "Call the dentist")

        output = buffer.getvalue()
        assert "Reminder" in output
        assert "Call the dentist" in output
        assert spoken == [("Call the dentist", 1)]
    finally:
        store.close()


def test_announcer_no_voice_only_prints(monkeypatch, tmp_path):
    store = SchedulerStore(str(tmp_path / "scheduler.db"))
    try:
        _save(store, id="al1", prompt="Wake up", metadata={"kind": "alarm"})
        buffer = io.StringIO()
        console = Console(file=buffer, force_terminal=False, width=200)
        spoken = []
        monkeypatch.setattr(
            "openjarvis.speech.announce.announce",
            lambda *a, **kw: spoken.append(a) or True,
        )
        scheduler_cmd._make_announcer(console, store, voice=False)("al1", "Wake up")

        assert "Wake up" in buffer.getvalue()
        assert spoken == []
    finally:
        store.close()


def test_announcer_plays_digest_audio_instead_of_respeaking(monkeypatch, tmp_path):
    store = SchedulerStore(str(tmp_path / "scheduler.db"))
    try:
        _save(
            store,
            id="dg1",
            prompt="Generate my morning digest",
            agent="morning_digest",
        )
        buffer = io.StringIO()
        console = Console(file=buffer, force_terminal=False, width=200)
        spoken = []
        monkeypatch.setattr(
            "openjarvis.speech.announce.announce",
            lambda *a, **kw: spoken.append(a) or True,
        )
        monkeypatch.setattr(scheduler_cmd, "_play_latest_digest_audio", lambda: True)
        scheduler_cmd._make_announcer(console, store)("dg1", "Good morning.")

        output = buffer.getvalue()
        assert "Morning digest" in output
        assert "Good morning." in output
        assert spoken == []
    finally:
        store.close()


def test_announcer_falls_back_to_tts_when_digest_audio_is_missing(
    monkeypatch, tmp_path
):
    store = SchedulerStore(str(tmp_path / "scheduler.db"))
    try:
        _save(
            store,
            id="dg1",
            prompt="Generate my morning digest",
            agent="morning_digest",
        )
        buffer = io.StringIO()
        console = Console(file=buffer, force_terminal=False, width=200)
        spoken = []
        monkeypatch.setattr(scheduler_cmd, "_play_latest_digest_audio", lambda: False)
        monkeypatch.setattr(
            "openjarvis.speech.announce.announce",
            lambda text, repeat=1, **kw: spoken.append((text, repeat)) or True,
        )
        scheduler_cmd._make_announcer(console, store)("dg1", "Good morning.")

        assert spoken == [("Good morning.", 1)]
    finally:
        store.close()
