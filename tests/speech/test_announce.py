"""Tests for spoken announcements (reminders, alarms, briefings)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.speech import announce as announce_mod
from openjarvis.speech.tts import TTSResult


class _Backend:
    def __init__(self, backend_id: str = "piper", *, fail: bool = False) -> None:
        self.backend_id = backend_id
        self.calls: list[tuple[str, dict]] = []
        self._fail = fail

    def synthesize(self, text: str, **kwargs):
        self.calls.append((text, kwargs))
        if self._fail:
            raise RuntimeError("tts exploded")
        return TTSResult(
            audio=b"RIFF0000",
            format="wav",
            voice_id=kwargs.get("voice_id", ""),
            sample_rate=22050,
        )


def _config(tts_backend: str = "piper", voice_id: str = "uz_UZ-cv30fd02-medium"):
    return SimpleNamespace(
        speech=SimpleNamespace(
            tts_backend=tts_backend, voice_id=voice_id, voice_speed=1.0
        )
    )


@pytest.fixture
def played(monkeypatch):
    calls: list[tuple[bytes, dict]] = []
    monkeypatch.setattr(
        "openjarvis.speech.voice_io.play_wav",
        lambda audio, **kwargs: calls.append((audio, kwargs)),
    )
    return calls


def test_announce_synthesizes_and_plays_with_configured_voice(monkeypatch, played):
    backend = _Backend("piper")
    monkeypatch.setattr(
        "openjarvis.speech._tts_discovery.get_tts_backend",
        lambda preferred, attempted=None: backend,
    )

    ok = announce_mod.announce("Salom, vaqt bo'ldi", config=_config())

    assert ok is True
    assert backend.calls == [
        (
            "Salom, vaqt bo'ldi",
            {
                "voice_id": "uz_UZ-cv30fd02-medium",
                "speed": 1.0,
                "output_format": "wav",
            },
        )
    ]
    assert played == [(b"RIFF0000", {"sample_rate": 22050})]


def test_announce_repeats_playback_for_alarms(monkeypatch, played):
    backend = _Backend("piper")
    monkeypatch.setattr(
        "openjarvis.speech._tts_discovery.get_tts_backend",
        lambda preferred, attempted=None: backend,
    )

    assert announce_mod.announce("Wake up", repeat=3, config=_config()) is True
    assert len(backend.calls) == 1  # synthesized once
    assert len(played) == 3


def test_fallback_backend_gets_its_own_default_voice(monkeypatch, played):
    backend = _Backend("kokoro")
    monkeypatch.setattr(
        "openjarvis.speech._tts_discovery.get_tts_backend",
        lambda preferred, attempted=None: backend,
    )

    assert announce_mod.announce("Hello", config=_config()) is True
    assert backend.calls[0][1]["voice_id"] == "bm_george"


def test_no_backend_returns_false(monkeypatch, played):
    monkeypatch.setattr(
        "openjarvis.speech._tts_discovery.get_tts_backend",
        lambda preferred, attempted=None: None,
    )
    assert announce_mod.announce("Hello", config=_config()) is False
    assert played == []


def test_synthesis_failure_returns_false_instead_of_raising(monkeypatch, played):
    backend = _Backend("piper", fail=True)
    monkeypatch.setattr(
        "openjarvis.speech._tts_discovery.get_tts_backend",
        lambda preferred, attempted=None: backend,
    )
    assert announce_mod.announce("Hello", config=_config()) is False
    assert played == []


def test_playback_failure_returns_false_instead_of_raising(monkeypatch):
    backend = _Backend("piper")
    monkeypatch.setattr(
        "openjarvis.speech._tts_discovery.get_tts_backend",
        lambda preferred, attempted=None: backend,
    )

    def boom(audio, **kwargs):
        raise RuntimeError("no output device")

    monkeypatch.setattr("openjarvis.speech.voice_io.play_wav", boom)
    assert announce_mod.announce("Hello", config=_config()) is False


def test_empty_text_is_not_sent_to_tts(monkeypatch, played):
    backend = _Backend("piper")
    monkeypatch.setattr(
        "openjarvis.speech._tts_discovery.get_tts_backend",
        lambda preferred, attempted=None: backend,
    )
    assert announce_mod.announce("   ", config=_config()) is False
    assert backend.calls == []
