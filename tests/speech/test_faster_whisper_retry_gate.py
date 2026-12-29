"""Retry gate for VAD-empty Faster-Whisper transcripts.

The un-VAD retry exists to recover soft/short commands dropped by VAD, but
running it on non-speech audio (a 1 s test tone) was measured at 85-112 s
because Whisper spun through every temperature fallback. These tests pin the
cheap speech-activity gate and the retry token budget.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from openjarvis.speech import faster_whisper as fw
from openjarvis.speech.faster_whisper import FasterWhisperBackend


def _segment(text: str):
    return SimpleNamespace(text=text, start=0.0, end=1.0)


def _backend(model, **kwargs):
    backend = FasterWhisperBackend(model_size="base", device="cpu", **kwargs)
    backend._model = model
    return backend


def test_vad_empty_non_speech_skips_unvad_retry(monkeypatch):
    info = SimpleNamespace(language="en", language_probability=0.9, duration=1.0)
    calls = []

    def transcribe(path, **kwargs):
        calls.append(dict(kwargs))
        return [], info

    model = MagicMock()
    model.transcribe = transcribe
    monkeypatch.setattr(fw, "_speech_activity_evidence", lambda audio, fmt: False)
    backend = _backend(model, beam_size=5, hotwords="Jarvis", vad_filter=True)

    result = backend.transcribe(b"tone", language="en")

    assert result.text == ""
    assert len(calls) == 1
    assert calls[0]["vad_filter"] is True


def test_vad_empty_with_speech_evidence_retries_with_budget(monkeypatch):
    info = SimpleNamespace(language="en", language_probability=0.9, duration=1.0)
    calls = []
    responses = [([], info), ([_segment(" Stop")], info)]

    def transcribe(path, **kwargs):
        calls.append(dict(kwargs))
        return responses[len(calls) - 1]

    model = MagicMock()
    model.transcribe = transcribe
    monkeypatch.setattr(fw, "_speech_activity_evidence", lambda audio, fmt: True)
    backend = _backend(model, beam_size=5, hotwords="Jarvis", vad_filter=True)

    result = backend.transcribe(b"voice", language="en")

    assert result.text == "Stop"
    assert len(calls) == 2
    assert "vad_filter" not in calls[1]
    assert "hotwords" not in calls[1]
    assert calls[1]["language"] == "en"
    assert calls[1]["max_new_tokens"] == 32


def test_undecodable_audio_keeps_historical_retry(monkeypatch):
    info = SimpleNamespace(language="en", language_probability=0.9, duration=1.0)
    calls = []
    responses = [([], info), ([_segment(" Stop")], info)]

    def transcribe(path, **kwargs):
        calls.append(dict(kwargs))
        return responses[len(calls) - 1]

    model = MagicMock()
    model.transcribe = transcribe
    monkeypatch.setattr(fw, "_speech_activity_evidence", lambda audio, fmt: None)
    backend = _backend(model, beam_size=5, hotwords="Jarvis", vad_filter=True)

    result = backend.transcribe(b"not-real-audio", language="en")

    assert result.text == "Stop"
    assert len(calls) == 2


@pytest.fixture
def fake_vad(monkeypatch):
    np = pytest.importorskip("numpy")
    audio_mod = pytest.importorskip("faster_whisper.audio")
    vad_mod = pytest.importorskip("faster_whisper.vad")

    state = {}

    class _Model:
        def __call__(self, audio):
            return state["probs"]

    monkeypatch.setattr(
        audio_mod,
        "decode_audio",
        lambda buf, sampling_rate=16000: state["audio"],
    )
    monkeypatch.setattr(vad_mod, "get_vad_model", lambda: _Model())
    return np, state


def test_speech_evidence_rejects_brief_tone_spike(fake_vad):
    np, state = fake_vad
    state["audio"] = np.zeros(16000, dtype=np.float32)
    state["probs"] = np.array([0.05] * 28 + [0.44, 0.30])

    assert fw._speech_activity_evidence(b"wav", "wav") is False


def test_speech_evidence_accepts_sustained_speech(fake_vad):
    np, state = fake_vad
    state["audio"] = np.zeros(16000, dtype=np.float32)
    state["probs"] = np.array([0.9] * 20)

    assert fw._speech_activity_evidence(b"wav", "wav") is True


def test_speech_evidence_rejects_silence(fake_vad):
    np, state = fake_vad
    state["audio"] = np.zeros(16000, dtype=np.float32)
    state["probs"] = np.zeros(30)

    assert fw._speech_activity_evidence(b"wav", "wav") is False


@pytest.mark.parametrize(
    "probs,expected",
    [
        ([0.0] * 30, False),  # pure silence
        ([0.10] * 30, False),  # noise well below probability floor
        ([0.24] * 30, False),  # just below the 0.25 floor
        ([0.25] * 3 + [0.05] * 17, True),  # exactly 15% active (boundary)
        ([0.25] * 2 + [0.05] * 18, False),  # 10% active (below boundary)
        ([0.0] * 28 + [0.44, 0.30], False),  # brief tone spike (old regression)
        ([0.90] * 5 + [0.0] * 95, False),  # 5% burst in a long clip
        ([0.90] * 14 + [0.0] * 86, False),  # 14% burst, still below floor
        ([0.90] * 15 + [0.0] * 85, True),  # 15% sustained speech (boundary)
        ([0.40] * 20, True),  # sustained speech-like frames
    ],
)
def test_speech_evidence_threshold_corpus(fake_vad, probs, expected):
    """Gate arithmetic across silence/noise/spike/speech probability profiles."""
    np, state = fake_vad
    state["audio"] = np.zeros(16000, dtype=np.float32)
    state["probs"] = np.array(probs, dtype=np.float32)

    assert fw._speech_activity_evidence(b"wav", "wav") is expected


def test_speech_evidence_rejects_too_short_audio(fake_vad):
    np, state = fake_vad
    state["audio"] = np.zeros(800, dtype=np.float32)  # < 1600 samples (0.1 s)
    state["probs"] = np.array([0.9] * 10, dtype=np.float32)

    assert fw._speech_activity_evidence(b"wav", "wav") is False


def test_speech_evidence_rejects_empty_probabilities(fake_vad):
    np, state = fake_vad
    state["audio"] = np.zeros(16000, dtype=np.float32)
    state["probs"] = np.array([], dtype=np.float32)

    assert fw._speech_activity_evidence(b"wav", "wav") is False


def test_speech_evidence_rejects_none_decoded_audio(fake_vad):
    _, state = fake_vad
    state["audio"] = None
    state["probs"] = None

    assert fw._speech_activity_evidence(b"wav", "wav") is False


def test_speech_evidence_none_when_decode_fails(monkeypatch):
    audio_mod = pytest.importorskip("faster_whisper.audio")

    def boom(buf, sampling_rate=16000):
        raise ValueError("not audio")

    monkeypatch.setattr(audio_mod, "decode_audio", boom)

    assert fw._speech_activity_evidence(b"not audio", "wav") is None
