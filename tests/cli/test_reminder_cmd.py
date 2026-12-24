"""CLI-level tests for ``jarvis reminder``.

The commands are a thin wrapper over the ``reminder_*`` tools, which are tested
separately; what matters here is that they are wired into the CLI, exit codes
are honest, and no model or engine is required.
"""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.tools import reminder_tools


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = tmp_path / "scheduler.db"
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: str(path))
    return path


def test_reminder_group_is_registered():
    result = CliRunner().invoke(cli, ["reminder", "--help"])
    assert result.exit_code == 0
    for sub in ("create", "list", "due", "cancel"):
        assert sub in result.output


def test_create_then_list_round_trip(isolated_db):
    runner = CliRunner()
    created = runner.invoke(
        cli, ["reminder", "create", "call the dentist", "--when", "in 2 hours"]
    )
    assert created.exit_code == 0, created.output
    # Rich wraps at the console width, so compare on collapsed whitespace.
    assert "call the dentist" in " ".join(created.output.split())

    listed = runner.invoke(cli, ["reminder", "list"])
    assert listed.exit_code == 0
    assert "call the dentist" in " ".join(listed.output.split())


def test_create_with_a_bad_time_exits_nonzero(isolated_db):
    result = CliRunner().invoke(
        cli, ["reminder", "create", "something", "--when", "whenever"]
    )
    assert result.exit_code == 1
    assert "accepted formats" in result.output


def test_cancel_unknown_id_exits_nonzero(isolated_db):
    result = CliRunner().invoke(cli, ["reminder", "cancel", "nope"])
    assert result.exit_code == 1
    assert "No reminder found" in result.output


def test_due_says_nothing_is_due_when_empty(isolated_db):
    result = CliRunner().invoke(cli, ["reminder", "due"])
    assert result.exit_code == 0
    assert "Nothing is due" in result.output


def test_list_all_actually_shows_the_status(isolated_db):
    """`[completed]` must survive rendering.

    The tool prints ``id [completed] when — text``, and Rich treats a bracketed
    word as a style tag. Measured on the real command, a fired reminder printed
    as ``id   when — text`` with the status silently deleted, which hides the one
    fact the listing exists to convey.
    """
    from openjarvis.scheduler.store import SchedulerStore

    store = SchedulerStore(str(isolated_db))
    try:
        store.save_task(
            {
                "id": "abc123",
                "prompt": "take the bins out",
                "schedule_type": "once",
                "schedule_value": "2026-12-08T10:26:22+00:00",
                "status": "completed",
                "next_run": None,
                "metadata": {"kind": "reminder"},
            }
        )
    finally:
        store.close()

    result = CliRunner().invoke(cli, ["reminder", "list", "--all"])
    assert result.exit_code == 0, result.output
    assert "[completed]" in result.output
    assert "take the bins out" in result.output


def test_reminder_text_with_brackets_is_not_eaten(isolated_db):
    """User text is data, not markup."""
    runner = CliRunner()
    created = runner.invoke(
        cli,
        ["reminder", "create", "check [urgent] inbox", "--when", "in 2 hours"],
    )
    assert created.exit_code == 0, created.output
    assert "[urgent]" in created.output

    listed = runner.invoke(cli, ["reminder", "list"])
    assert "[urgent]" in listed.output
