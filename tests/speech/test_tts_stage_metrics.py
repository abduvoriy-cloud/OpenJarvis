"""Mission 5: separate synthesis and playback measurements on VoicePipelineTts.

Synthetic only: a fake backend, a fake player and a fake clock -- no sound
device. These tests pin that the shim reports ``synth_ms`` and ``playback_ms``
separately, attributes a failure to ``synth`` or ``playback``, records an
interruption, and clears everything at the start of a new turn.
"""

from __future__ import annotations

import pytest

from openjarvis.speech._voice_pipeline import TtsStageMetrics, VoicePipelineTts


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _Backend:
    backend_id = "fake"

    def __init__(self, clock, *, synth_seconds=0.1, error=None) -> None:
        self._clock = clock
        self._seconds = synth_seconds
        self._error = error
        self.calls: list[str] = []

    def synthesize(self, text, **kwargs):  # noqa: ANN001
        self.calls.append(text)
        self._clock.advance(self._seconds)
        if self._error is not None:
            raise self._error
        return b"fake-audio"


def test_speak_chunks_measures_synth_and_playback_separately():
    clock = _Clock()
    backend = _Backend(clock, synth_seconds=0.1)
    played: list[bytes] = []

    def player(audio: bytes) -> None:
        played.append(audio)
        clock.advance(0.3)

    tts = VoicePipelineTts(backend, player=player, clock=clock)
    tts.reset_metrics()
    tts.speak_chunks(["Hello there."])

    metrics = tts.last_metrics
    assert played == [b"fake-audio"]
    assert metrics.synth_ms == pytest.approx(100.0)
    assert metrics.playback_ms == pytest.approx(300.0)
    assert metrics.synth_status == "completed"
    assert metrics.playback_status == "completed"
    assert tts.last_error_stage == ""


def test_reset_metrics_starts_a_clean_window():
    clock = _Clock()
    tts = VoicePipelineTts(
        _Backend(clock), player=lambda audio: clock.advance(0.2), clock=clock
    )
    tts.speak_chunks(["Hello there."])
    assert tts.last_metrics.playback_ms > 0.0

    tts.reset_metrics()

    assert tts.last_metrics == TtsStageMetrics()
    assert tts.last_error_stage == ""


def test_failed_synthesis_is_attributed_to_synth():
    clock = _Clock()
    backend = _Backend(clock, synth_seconds=0.1, error=RuntimeError("tts down"))
    tts = VoicePipelineTts(backend, player=lambda audio: None, clock=clock)
    tts.reset_metrics()

    with pytest.raises(RuntimeError):
        tts.speak_chunks(["Hello there."])

    metrics = tts.last_metrics
    assert metrics.synth_status == "failed"
    assert metrics.synth_ms == pytest.approx(100.0)
    assert metrics.playback_status == "skipped"
    assert metrics.playback_ms == 0.0
    assert tts.last_error_stage == "synth"


def test_failed_playback_is_attributed_to_playback():
    clock = _Clock()

    def player(audio: bytes) -> None:
        clock.advance(0.05)
        raise OSError("device gone")

    tts = VoicePipelineTts(
        _Backend(clock, synth_seconds=0.1), player=player, clock=clock
    )
    tts.reset_metrics()

    with pytest.raises(OSError):
        tts.speak_chunks(["Hello there."])

    metrics = tts.last_metrics
    assert metrics.synth_status == "completed"
    assert metrics.synth_ms == pytest.approx(100.0)
    assert metrics.playback_status == "failed"
    assert metrics.playback_ms == pytest.approx(50.0)
    assert tts.last_error_stage == "playback"


def test_interrupted_playback_is_recorded_as_interrupted():
    clock = _Clock()
    holder: dict[str, VoicePipelineTts] = {}

    def player(audio: bytes) -> None:
        clock.advance(0.05)
        # A barge-in stop arriving while the window is open.
        holder["tts"].request_stop(reason="barge-in")

    tts = VoicePipelineTts(_Backend(clock), player=player, clock=clock)
    holder["tts"] = tts
    tts.reset_metrics()

    tts.speak_chunks(["Hello there."])

    metrics = tts.last_metrics
    assert metrics.synth_status == "completed"
    assert metrics.playback_status == "interrupted"
    assert metrics.playback_ms == pytest.approx(50.0)
