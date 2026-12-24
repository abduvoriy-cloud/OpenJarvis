"""Regression tests for the TTS warm-up hook.

The voice loop warms the synthesis pipeline while the user is still being
greeted. Kokoro's first utterance otherwise pays a multi-second pipeline/G2P
load after "Hey Jarvis" — measured 4.6-7.2 s cold versus 2.4-3.6 s warm on this
host. These tests pin the contract:

* the base class default is a harmless no-op (so cloud/null backends need no
  change and a warm-up failure can never be fatal);
* Kokoro builds the pipeline for the voice's *language*, not always English;
* an empty voice id still resolves to the default voice.
"""

from __future__ import annotations

from typing import List

import pytest

from openjarvis.speech.tts import TTSBackend, TTSResult


class _NullBackend(TTSBackend):
    backend_id = "null"

    def synthesize(self, text: str, *, voice_id: str = "", speed: float = 1.0,
                   output_format: str = "mp3") -> TTSResult:
        return TTSResult(audio=b"", format=output_format, voice_id=voice_id)

    def available_voices(self) -> List[str]:
        return []

    def health(self) -> bool:
        return True


class _WarmBackend(_NullBackend):
    def __init__(self) -> None:
        self.calls: list[str] = []

    def warm(self, voice_id: str = "") -> bool:
        self.calls.append(voice_id)
        return True


def test_base_warm_is_a_noop():
    backend = _NullBackend()
    assert backend.warm() is False
    assert backend.warm("af_heart") is False


def test_warm_is_optional_and_overridable():
    backend = _WarmBackend()
    assert backend.warm("bm_george") is True
    assert backend.calls == ["bm_george"]


class _FakePipeline:
    """Records the text/voice it was called with and yields one frame."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(self, text, *, voice, speed):  # noqa: ANN001
        self.calls.append((text, voice))
        yield 0, 0, [0.0]


@pytest.fixture
def kokoro_with_fake_pipeline(monkeypatch):
    """Kokoro backend whose pipeline construction is observed, not executed."""
    from openjarvis.speech.kokoro_tts import KokoroTTSBackend

    backend = KokoroTTSBackend()
    requested: list[str] = []
    pipeline = _FakePipeline()

    def fake_ensure(lang_code: str):
        requested.append(lang_code)
        return pipeline

    monkeypatch.setattr(backend, "_ensure_pipeline", fake_ensure, raising=True)
    return backend, requested, pipeline


def test_kokoro_warm_builds_pipeline_for_the_voice_language(
    kokoro_with_fake_pipeline,
):
    backend, requested, pipeline = kokoro_with_fake_pipeline
    assert backend.warm("bm_george") is True
    # British English voice -> "b", not the American default.
    assert requested == ["b"]
    # A real token is pushed through so lazy G2P/decoder paths materialize.
    assert pipeline.calls and pipeline.calls[0][1] == "bm_george"


def test_kokoro_warm_maps_mandarin_voice_to_mandarin_pipeline(
    kokoro_with_fake_pipeline,
):
    backend, requested, _ = kokoro_with_fake_pipeline
    assert backend.warm("zf_xiaoxiao") is True
    assert requested == ["z"]


def test_kokoro_warm_with_empty_voice_uses_default_voice(
    kokoro_with_fake_pipeline,
):
    from openjarvis.speech.kokoro_tts import _DEFAULT_VOICE_ID

    backend, requested, pipeline = kokoro_with_fake_pipeline
    assert backend.warm("") is True
    assert pipeline.calls[0][1] == _DEFAULT_VOICE_ID
    # Default voice is American English.
    assert requested == ["a"]


def test_kokoro_warm_propagates_pipeline_failure(
    kokoro_with_fake_pipeline, monkeypatch
):
    """warm() may raise; the voice loop's caller guards it with try/except.

    Pinning this keeps the failure where the loop can log it instead of
    swallowing it inside the backend, where it would be invisible.
    """
    backend, _, _ = kokoro_with_fake_pipeline

    def boom(lang_code: str):
        raise RuntimeError("pipeline exploded")

    monkeypatch.setattr(backend, "_ensure_pipeline", boom, raising=True)
    with pytest.raises(RuntimeError, match="pipeline exploded"):
        backend.warm("bm_george")
