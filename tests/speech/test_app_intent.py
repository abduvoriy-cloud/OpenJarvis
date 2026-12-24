"""Tests for the spoken "open <app>" fast path.

The voice loop has no tool loop, so a model reply alone cannot launch an
application.  These tests pin the narrow contract of the deterministic fast
path: recognise explicit open commands, resolve real Windows shortcuts or
known websites, never launch from a question, and return a truthful failure
message instead of letting the model claim success.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from openjarvis.speech._app_intent import (
    LaunchTarget,
    launch_open_request,
    parse_open_request,
    resolve_open_target,
)
from openjarvis.speech._assistant_loop import LocalResponder


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("open Telegram", "Telegram"),
        ("Open Telegram.", "Telegram"),
        ("please open Instagram", "Instagram"),
        ("Hey Jarvis, open Telegram", "Telegram"),
        ("Jarvis, please launch the Telegram app", "Telegram"),
        ("open up Telegram", "Telegram"),
        ("open Telegram for me", "Telegram"),
        ("launch Google Chrome", "Google Chrome"),
        ("start Telegram", "Telegram"),
    ],
)
def test_recognises_explicit_open_commands(text, expected):
    assert parse_open_request(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "what is open source?",
        "how do I open a bank account",
        "start a timer",
        "open",
        "open?",
        "",
        "   ",
        "open the pod bay doors and sing",
        "remind me to open Telegram at 6pm",
    ],
)
def test_does_not_swallow_ordinary_requests(text):
    assert parse_open_request(text) is None


def test_resolves_the_best_start_menu_shortcut(tmp_path):
    telegram = tmp_path / "Telegram.lnk"
    telegram.write_text("")
    (tmp_path / "Uninstall Telegram.lnk").write_text("")
    (tmp_path / "Деинсталлировать Telegram.lnk").write_text("")

    resolved = resolve_open_target("telegram", search_dirs=[tmp_path])

    assert resolved == LaunchTarget("shortcut", str(telegram), "Telegram")


def test_matches_a_shortcut_with_a_longer_display_name(tmp_path):
    chrome = tmp_path / "Google Chrome.lnk"
    chrome.write_text("")

    resolved = resolve_open_target("chrome", search_dirs=[tmp_path])

    assert resolved == LaunchTarget("shortcut", str(chrome), "Google Chrome")


def test_known_web_service_resolves_to_its_url(tmp_path):
    resolved = resolve_open_target("Instagram", search_dirs=[tmp_path])

    assert resolved == LaunchTarget(
        "url", "https://www.instagram.com/", "Instagram"
    )


def test_installed_shortcut_beats_the_web_fallback(tmp_path):
    telegram = tmp_path / "Telegram.lnk"
    telegram.write_text("")

    resolved = resolve_open_target("telegram", search_dirs=[tmp_path])

    assert resolved is not None
    assert resolved.kind == "shortcut"
    assert resolved.target == str(telegram)


@pytest.mark.parametrize("target", ["powershell", "Windows Terminal", "cmd.exe"])
def test_blocked_applications_are_not_resolved(tmp_path, target):
    assert resolve_open_target(target, search_dirs=[tmp_path]) is None


def test_unknown_target_reports_failure_without_launching(tmp_path):
    calls: list[LaunchTarget] = []

    result = launch_open_request(
        "open zqxjkv", launcher=calls.append, search_dirs=[tmp_path]
    )

    assert result is not None
    ok, spoken = result
    assert not ok
    assert "couldn't find" in spoken
    assert calls == []


def test_launch_exception_returns_a_truthful_failure(tmp_path):
    (tmp_path / "Telegram.lnk").write_text("")

    def explode(_target):
        raise OSError("launch denied")

    result = launch_open_request(
        "open Telegram", launcher=explode, search_dirs=[tmp_path]
    )

    assert result == (False, "I couldn't open Telegram.")


def test_successful_launch_uses_the_resolved_target(tmp_path):
    (tmp_path / "Telegram.lnk").write_text("")
    calls: list[LaunchTarget] = []

    result = launch_open_request(
        "open Telegram", launcher=calls.append, search_dirs=[tmp_path]
    )

    assert result == (True, "Opening Telegram.")
    assert len(calls) == 1
    assert calls[0].kind == "shortcut"
    assert calls[0].display_name == "Telegram"


class _ExplodingEngine:
    """Fails the test if a voice action accidentally calls the model."""

    def generate(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the language model was called for an open command")

    async def stream(self, *args: Any, **kwargs: Any):
        raise AssertionError("the language model was called for an open command")
        yield ""  # pragma: no cover - keeps this an async generator


def test_voice_open_command_bypasses_the_model(monkeypatch, tmp_path, caplog):
    import openjarvis.speech._app_intent as app_intent

    (tmp_path / "Telegram.lnk").write_text("")
    launched: list[LaunchTarget] = []
    monkeypatch.setattr(app_intent, "_shortcut_dirs", lambda: [tmp_path])
    monkeypatch.setattr(app_intent, "_default_launcher", launched.append)

    responder = LocalResponder(
        engine=_ExplodingEngine(), model="fake", engine_name="ollama"
    )
    with caplog.at_level(logging.INFO, logger="openjarvis.speech._assistant_loop"):
        reply = responder("open Telegram")

    assert reply == "Opening Telegram."
    assert len(launched) == 1
    assert launched[0].display_name == "Telegram"
    assert "handled a spoken app launch locally" in caplog.text
    assert "Telegram" not in caplog.text


def test_voice_open_command_works_when_streaming(monkeypatch, tmp_path):
    import openjarvis.speech._app_intent as app_intent

    (tmp_path / "Telegram.lnk").write_text("")
    monkeypatch.setattr(app_intent, "_shortcut_dirs", lambda: [tmp_path])
    monkeypatch.setattr(app_intent, "_default_launcher", lambda _target: None)

    responder = LocalResponder(
        engine=_ExplodingEngine(), model="fake", engine_name="ollama"
    )
    chunks: list[str] = []
    spoken = responder.stream_into("open Telegram", on_chunks=chunks.extend)

    assert spoken == "Opening Telegram."
    assert chunks == ["Opening Telegram."]
