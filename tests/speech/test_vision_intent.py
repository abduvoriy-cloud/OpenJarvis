"""Tests for the deterministic voice screen-question fast path."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.speech._vision_intent import parse_screen_question


@pytest.mark.parametrize(
    "text",
    [
        "what's on my screen",
        "What is on my screen?",
        "what's on my screen right now?",
        "what is my screen showing",
        "what does my screen say",
        "what do you see on my screen",
        "look at my screen",
        "Hey Jarvis, look at the screen",
        "please read my screen",
        "describe the screen",
        "can you check my screen",
        "read the screen",
        "analyze my screen",
        "what is on the screen now",
    ],
)
def test_explicit_screen_requests_are_recognised(text):
    question = parse_screen_question(text)
    assert question
    assert "screen" in question.lower()


@pytest.mark.parametrize(
    "text",
    [
        "what's the weather",
        "read my email",
        "open notepad",
        "tell me a joke",
        "what is on my desk",
        "describe my desktop",
        "screen",
        "remind me what I said about the budget",
        "",
    ],
)
def test_ordinary_requests_are_not_swallowed(text):
    assert parse_screen_question(text) is None


def test_follow_up_question_is_preserved():
    assert (
        parse_screen_question("look at my screen and tell me what the error says")
        == "what the error says"
    )
    assert (
        parse_screen_question("read my screen and read the title bar")
        == "read the title bar"
    )


def test_responder_answers_screen_question_from_vision_service(monkeypatch):
    from openjarvis.speech import _assistant_loop as loop_mod
    from openjarvis.vision import service as vision_service_mod

    captured: dict = {}

    class FakeVisionService:
        def __init__(self, engine, engine_key):
            captured["engine_key"] = engine_key

        def analyze(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(answer="Notepad is open with an untitled document.")

    monkeypatch.setattr(vision_service_mod, "VisionService", FakeVisionService)
    responder = loop_mod.LocalResponder(
        engine=SimpleNamespace(engine_id="ollama"),
        model="qwen3.5:4b",
        engine_name="ollama",
    )

    reply = responder._try_action("what's on my screen")

    assert reply == "Notepad is open with an untitled document."
    assert captured["engine_key"] == "ollama"
    assert captured["source"] == "screen"
    assert captured["remember"] is False
    assert captured["max_width"] == 1280
    assert captured["max_height"] == 720


def test_responder_reports_screen_vision_failure_without_model_fallback(monkeypatch):
    from openjarvis.speech import _assistant_loop as loop_mod
    from openjarvis.vision import service as vision_service_mod

    class BrokenVisionService:
        def __init__(self, engine, engine_key):
            pass

        def analyze(self, **kwargs):
            raise RuntimeError("no vision model")

    monkeypatch.setattr(
        vision_service_mod, "VisionService", BrokenVisionService
    )
    responder = loop_mod.LocalResponder(
        engine=SimpleNamespace(engine_id="ollama"),
        model="qwen3.5:4b",
        engine_name="ollama",
    )

    reply = responder._try_action("look at my screen")

    assert "couldn't analyze the screen" in reply.lower()
