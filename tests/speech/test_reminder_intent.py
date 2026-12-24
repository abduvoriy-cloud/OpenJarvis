"""Tests for the spoken-reminder fast path.

Voice mode is a single engine call with no tool loop, so "remind me to ..."
had no way to act. The fast path parses that one shape of request and calls the
local reminder tool directly. Two properties matter and are pinned here:

* it recognises the phrasing people actually use, and
* it recognises *only* that: everything else must fall through to the model
  untouched, so an ordinary question is never swallowed by a parser.
"""

from __future__ import annotations

from typing import Any

import pytest

from openjarvis.speech._assistant_loop import LocalResponder
from openjarvis.speech._reminder_intent import parse_reminder_request
from openjarvis.tools import reminder_tools


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = tmp_path / "scheduler.db"
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: str(path))
    return path


class _ExplodingEngine:
    """An engine that fails the test if the fast path misses."""

    def generate(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the language model was called for a reminder request")

    async def stream(self, *args: Any, **kwargs: Any):
        raise AssertionError("the language model was called for a reminder request")
        yield ""  # pragma: no cover - keeps this an async generator


class _EchoEngine:
    """Records that the model path ran, and returns a fixed reply."""

    def __init__(self) -> None:
        self.calls: list[Any] = []

    def generate(self, messages: Any, **kwargs: Any) -> Any:
        self.calls.append(messages)
        return {"content": "model reply"}


# -- parsing -----------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "remind me to call the plumber at 6pm",
        "Remind me to call the plumber at 6pm.",
        "please remind me to call the plumber at 18:00",
        "set a reminder to call the plumber in 20 minutes",
        "set a reminder for call the plumber tomorrow at 7:30 am",
        "remind me to stretch in 90 seconds",
    ],
)
def test_recognises_real_reminder_phrasing(text):
    parsed = parse_reminder_request(text)
    assert parsed is not None, text
    what, when = parsed
    assert what
    assert when


def test_keeps_the_whole_activity_when_it_mentions_a_place():
    parsed = parse_reminder_request("remind me to call Sam at the office at 6pm")
    assert parsed is not None
    what, when = parsed
    assert what == "call Sam at the office"
    assert when == "at 6pm"


def test_day_word_stays_part_of_the_time_not_the_activity():
    parsed = parse_reminder_request("remind me to call the plumber tomorrow at 7:30 am")
    assert parsed == ("call the plumber", "tomorrow at 7:30 am")


@pytest.mark.parametrize(
    "text",
    [
        "Hey Jarvis, remind me to stretch at 18:00",
        "hey jarvis remind me to stretch in 5 minutes",
        "Okay Jarvis: remind me to stretch in 5 minutes",
    ],
)
def test_a_leaked_wake_phrase_does_not_defeat_the_parser(text):
    parsed = parse_reminder_request(text)
    assert parsed is not None
    assert parsed[0] == "stretch"


@pytest.mark.parametrize(
    "text",
    [
        "what's the weather today?",
        "remind me what you said about the budget",
        "remind me when the meeting is",
        "tell me a joke",
        "remind me",
        "remind me to",
        "",
        "   ",
    ],
)
def test_does_not_swallow_ordinary_questions(text):
    assert parse_reminder_request(text) is None


def test_a_time_expression_that_cannot_be_understood_is_not_a_reminder():
    # No resolvable time, so it must fall through to the model rather than be
    # turned into a wrong reminder.
    assert parse_reminder_request("remind me to call the plumber sometime") is None


# -- responder integration ---------------------------------------------------


def test_voice_reminder_is_created_without_calling_the_model(isolated_db):
    responder = LocalResponder(
        engine=_ExplodingEngine(), model="fake", engine_name="ollama"
    )
    reply = responder("remind me to stretch in 90 seconds")
    assert reply.startswith("Okay.")
    assert "stretch" in reply

    from openjarvis.scheduler.store import SchedulerStore

    store = SchedulerStore(str(isolated_db))
    try:
        rows = store.list_tasks()
    finally:
        store.close()
    assert len(rows) == 1
    assert rows[0]["prompt"] == "stretch"
    assert rows[0]["metadata"]["kind"] == "reminder"


def test_voice_reminder_is_created_when_streaming(isolated_db):
    responder = LocalResponder(
        engine=_ExplodingEngine(), model="fake", engine_name="ollama"
    )
    spoken: list[list[str]] = []
    reply = responder.stream_into(
        "remind me to drink water in 10 minutes",
        on_chunks=spoken.append,
    )
    assert "drink water" in reply
    # One whole sentence handed to the speaker, not a token stream.
    assert spoken == [[reply]]


def test_ordinary_question_still_goes_to_the_model(isolated_db):
    engine = _EchoEngine()
    responder = LocalResponder(engine=engine, model="fake", engine_name="ollama")
    assert responder("what is the capital of France?") == "model reply"
    assert engine.calls


def test_confirmation_speaks_a_clock_time_not_an_iso_timestamp(isolated_db):
    responder = LocalResponder(
        engine=_ExplodingEngine(), model="fake", engine_name="ollama"
    )
    reply = responder("remind me to stretch in 2 hours")
    assert "at " in reply
    assert "T" not in reply
    assert "+" not in reply
    # 12-hour form: rendered through the real TTS and back through real STT,
    # "9:28 AM" was heard as "9.28am" while "09:28" was heard as "09-28".
    assert ("AM" in reply) or ("PM" in reply)


def test_confirmation_names_the_reminder_activity(isolated_db):
    responder = LocalResponder(
        engine=_ExplodingEngine(), model="fake", engine_name="ollama"
    )
    assert "take the bins out" in responder(
        "remind me to take the bins out in 30 minutes"
    )
