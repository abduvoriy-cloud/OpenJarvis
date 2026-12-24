"""Regression tests for the Whisper *decode* width (``beam_size``).

Why this exists: faster-whisper defaults to ``beam_size=5``, which decodes
every candidate hypothesis. On this CPU-only path (``int8``, no CUDA runtime)
that was measured at RTF ~1.1 for a short command -- i.e. a 3 s phrase took
3.3 s to recognise, longer than the utterance itself. Greedy decoding
(``beam_size=1``) measured RTF 0.35-0.5 on the same audio.

These tests pin the *contract* (the value reaches ``model.transcribe``), not a
timing, because a timing assertion would be flaky on a busy machine. The
latency numbers live in the audit/benchmark evidence instead.
"""

from __future__ import annotations

import types

import pytest

from openjarvis.speech import faster_whisper as fw


class RecordingWhisperModel:
    """Records the kwargs of every ``transcribe`` call."""

    calls: list[dict] = []

    def __init__(self, model_size, *, device, compute_type, **kwargs):
        self.device = device
        self.compute_type = compute_type

    def transcribe(self, path, **kwargs):
        type(self).calls.append(kwargs)

        def segments():
            yield types.SimpleNamespace(text=" hello", start=0.0, end=1.0)

        return segments(), types.SimpleNamespace(
            language="en", language_probability=0.9, duration=1.0
        )


@pytest.fixture(autouse=True)
def _patch(monkeypatch):
    RecordingWhisperModel.calls = []
    monkeypatch.setattr(fw, "WhisperModel", RecordingWhisperModel)
    monkeypatch.setattr(
        fw,
        "ctranslate2",
        types.SimpleNamespace(
            get_supported_compute_types=lambda device: {"float16", "int8"}
        ),
    )
    yield


def test_default_is_greedy():
    """The default must be greedy: beam search is the measured slowdown.

    Asserts both halves: the attribute, *and* that the default actually reaches
    the model call. Checking only the attribute would pass even if the value
    were computed and then dropped on the floor.
    """
    backend = fw.FasterWhisperBackend(device="cpu", compute_type="int8")

    assert backend._beam_size == 1

    backend.transcribe(b"RIFF", format="wav")

    assert RecordingWhisperModel.calls[0]["beam_size"] == 1


def test_beam_size_reaches_the_model_call():
    backend = fw.FasterWhisperBackend(
        device="cpu", compute_type="int8", beam_size=1
    )

    backend.transcribe(b"RIFF", format="wav")

    assert RecordingWhisperModel.calls, "transcribe was never called"
    assert RecordingWhisperModel.calls[0]["beam_size"] == 1


def test_beam_width_can_be_raised_back_for_accuracy():
    """Dictation-mode users must be able to restore beam search."""
    backend = fw.FasterWhisperBackend(
        device="cpu", compute_type="int8", beam_size=5
    )

    backend.transcribe(b"RIFF", format="wav")

    assert RecordingWhisperModel.calls[0]["beam_size"] == 5


@pytest.mark.parametrize("bad", [0, -3])
def test_a_nonsense_beam_width_is_clamped_not_crashed(bad):
    """faster-whisper fails deep in decode on 0; fail at construction instead."""
    backend = fw.FasterWhisperBackend(
        device="cpu", compute_type="int8", beam_size=bad
    )

    assert backend._beam_size >= 1


def test_beam_size_survives_the_cuda_to_cpu_fallback(monkeypatch):
    """The CPU retry must keep the same decode width, not reset to default."""
    recorded: list[dict] = []

    class FailingOnce:
        def __init__(self, model_size, *, device, compute_type, **kwargs):
            self.device = device

        def transcribe(self, path, **kwargs):
            recorded.append(dict(kwargs))
            if len(recorded) == 1:
                raise RuntimeError(
                    "Library cublas64_12.dll is not found or cannot be loaded"
                )

            def segments():
                yield types.SimpleNamespace(text=" ok", start=0.0, end=1.0)

            return segments(), types.SimpleNamespace(
                language="en", language_probability=0.9, duration=1.0
            )

    monkeypatch.setattr(fw, "WhisperModel", FailingOnce)
    backend = fw.FasterWhisperBackend(
        model_size="base", device="auto", compute_type="float16", beam_size=1
    )

    backend.transcribe(b"RIFF", format="wav")

    # Both attempts (cuda then cpu) carried the greedy width.
    widths = [c["beam_size"] for c in recorded]
    assert widths == [1, 1], widths
