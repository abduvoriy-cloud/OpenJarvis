"""Tests for the spoken-alarm fast path in voice mode."""

from __future__ import annotations

from typing import Any

import pytest

from openjarvis.scheduler.store import SchedulerStore
from openjarvis.speech._assistant_loop import LocalResponder
from openjarvis.speech._reminder_intent import parse_alarm_request
from openjarvis.tools import reminder_tools


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = tmp_path / "scheduler.db"
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: str(path))
    return path


class _ExplodingEngine:
    def generate(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the language model was called for an alarm request")

    async def stream(self, *args: Any, **kwargs: Any):
        raise AssertionError("the language model was called for an alarm request")
        yield ""  # pragma: no cover


class _EchoEngine:
    def __init__(self) -> None:
        self.calls: list[Any] = []

    def generate(self, messages: Any, **kwargs: Any) -> Any:
        self.calls.append(messages)
        return {"content": "model reply"}


@pytest.mark.parametrize(
    "text,expected",
    [
        ("set an alarm for 7:30 am", ("7:30 am", "Alarm", False)),
        ("set alarm at 7 pm", ("7 pm", "Alarm", False)),
        ("wake me up at 6:30", ("6:30", "Wake up", False)),
        ("set a daily alarm for 7:00", ("7:00", "Alarm", True)),
        ("set an alarm in 10 minutes", ("in 10 minutes", "Alarm", False)),
        ("har kuni soat 7:30 da budilnik qo'y", ("7:30", "Alarm", True)),
        ("meni soat 6:45 da uyg'ot", ("6:45", "Wake up", False)),
        ("budilnikni ertaga soat 7 ga qo'y", ("tomorrow 7", "Alarm", False)),
    ],
)
def test_recognises_real_alarm_phrasing(text, expected):
    assert parse_alarm_request(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "what alarms do I have?",
        "show my alarms",
        "cancel my alarm",
        "what is the weather today?",
        "remind me to set an alarm at 7",
        "set an alarm sometime",
        "alarm",
        "",
    ],
)
def test_does_not_swallow_questions_or_ordinary_requests(text):
    assert parse_alarm_request(text) is None


def test_voice_alarm_is_created_without_calling_the_model(isolated_db):
    responder = LocalResponder(
        engine=_ExplodingEngine(), model="fake", engine_name="ollama"
    )
    reply = responder("wake me up at 6:30 am")

    assert reply.startswith("Okay.")
    assert "AM" in reply or "PM" in reply
    assert "T" not in reply and "+" not in reply

    store = SchedulerStore(str(isolated_db))
    try:
        rows = store.list_tasks()
    finally:
        store.close()
    assert len(rows) == 1
    assert rows[0]["prompt"] == "Wake up"
    assert rows[0]["metadata"]["kind"] == "alarm"
    assert rows[0]["schedule_type"] == "once"


def test_voice_daily_alarm_is_stored_as_cron(isolated_db):
    responder = LocalResponder(
        engine=_ExplodingEngine(), model="fake", engine_name="ollama"
    )
    reply = responder("har kuni soat 7:30 da budilnik qo'y")

    assert "Daily alarm" in reply
    store = SchedulerStore(str(isolated_db))
    try:
        rows = store.list_tasks()
    finally:
        store.close()
    assert len(rows) == 1
    assert rows[0]["schedule_type"] == "cron"
    assert rows[0]["schedule_value"] == "30 7 * * *"
    assert rows[0]["metadata"]["daily"] is True


def test_ordinary_question_still_goes_to_the_model(isolated_db):
    engine = _EchoEngine()
    responder = LocalResponder(engine=engine, model="fake", engine_name="ollama")
    assert responder("what is the capital of France?") == "model reply"
    assert engine.calls
