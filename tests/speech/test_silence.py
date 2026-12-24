"""The shared speech/silence decision, and the two captures that use it.

These tests never open a device: ``sounddevice`` is substituted through
``sys.modules``, the same seam ``test_voice_io`` and ``test_voice_pipeline``
use. The interesting property is not "RMS works" but that one implementation
now backs push-to-talk and the wake-command capture, and that a capture which
hears nothing explains itself instead of printing ``Nothing heard``.
"""

from __future__ import annotations

import logging
import struct
import sys
from types import SimpleNamespace

import pytest

from openjarvis.speech._silence import (
    DEFAULT_CAPTURE_ONSET_FRAMES,
    DEFAULT_SILENCE_THRESHOLD,
    INT16_SCALE,
    CaptureReport,
    SilenceTracker,
    StopDecision,
    normalized_rms,
    rms_int16,
)
from openjarvis.speech.voice_io import record_until_silence_detailed


def frame(amplitude: int, samples: int = 1024) -> bytes:
    """A constant-amplitude int16 frame; RMS equals ``abs(amplitude)``."""
    return struct.pack(f"<{samples}h", *([amplitude] * samples))


@pytest.fixture(autouse=True)
def _release_guard():
    """No test may inherit a microphone owner from another test."""
    from openjarvis.speech import _audio_device

    guard = _audio_device.AudioDeviceGuard.instance()
    guard.reset()
    yield
    guard.reset()


# ---------------------------------------------------------------------------
# Sample decoding and RMS
# ---------------------------------------------------------------------------


def test_rms_matches_a_reference_computation() -> None:
    samples = (100, -200, 300, -400)
    payload = struct.pack("<4h", *samples)

    expected = (sum(s * s for s in samples) / len(samples)) ** 0.5

    assert rms_int16(payload) == pytest.approx(expected, rel=1e-12)


def test_rms_of_empty_and_half_sample_is_zero() -> None:
    assert rms_int16(b"") == 0.0
    assert rms_int16(b"\x10") == 0.0


def test_a_stray_trailing_byte_is_ignored_not_fatal() -> None:
    """A short read must not abort a recording (the old duct-tape behaviour)."""
    payload = struct.pack("<h", 1000) + b"\x01"

    assert rms_int16(payload) == pytest.approx(1000.0)


def test_normalized_rms_is_the_scale_wake_word_uses() -> None:
    from openjarvis.speech._wake_word import _INT16_SCALE, _rms_int16

    payload = struct.pack("<2h", -32768, -32768)

    assert normalized_rms(payload) == pytest.approx(1.0)
    assert _rms_int16(payload) == pytest.approx(normalized_rms(payload))
    assert _INT16_SCALE == INT16_SCALE


def test_voice_io_exposes_the_shared_rms_not_a_copy() -> None:
    """Three implementations of this arithmetic is how the paths drifted."""
    from openjarvis.speech import voice_io

    assert voice_io._rms is rms_int16


# ---------------------------------------------------------------------------
# Tracker decisions
# ---------------------------------------------------------------------------


def _tracker(**kwargs) -> SilenceTracker:
    options = {
        "chunk_seconds": 0.064,
        "threshold": 500.0,
        "trailing_silence_seconds": 0.128,
        "startup_silence_seconds": 5.0,
        "max_seconds": 30.0,
    }
    options.update(kwargs)
    return SilenceTracker(**options)


def test_speech_is_confirmed_then_ends_after_trailing_silence() -> None:
    tracker = _tracker()

    for _ in range(2):
        assert tracker.process(frame(40)).stop is False
    for _ in range(3):
        assert tracker.process(frame(3000)).stop is False

    assert tracker.process(frame(40)).stop is False
    decision = tracker.process(frame(40))

    assert decision.stop is True
    assert decision.reason == StopDecision.SPEECH_THEN_SILENCE
    report = tracker.report(decision.reason)
    assert report.speech_detected is True
    assert report.ambient_rms == pytest.approx(40.0)
    assert report.peak_rms == pytest.approx(3000.0)
    assert report.diagnosis() == ""


def test_a_single_loud_frame_is_not_speech_when_onset_needs_two() -> None:
    """A click or a door must not arm a recording that then waits it out."""
    tracker = _tracker(
        onset_frames=2,
        startup_silence_seconds=0.128,
    )

    assert tracker.process(frame(5000)).stop is False
    decision = tracker.process(frame(0))

    assert decision.stop is True
    assert decision.reason == StopDecision.STARTUP_TIMEOUT
    report = tracker.report(decision.reason)
    assert report.speech_detected is False
    assert "brief loud audio" in report.diagnosis()


def test_onset_two_accepts_sustained_speech() -> None:
    tracker = _tracker(onset_frames=2, trailing_silence_seconds=0.064)

    tracker.process(frame(3000))
    assert tracker.speech_detected is False
    tracker.process(frame(3000))
    assert tracker.speech_detected is True

    decision = tracker.process(frame(0))
    assert decision.stop is True
    assert decision.reason == StopDecision.SPEECH_THEN_SILENCE


def test_onset_one_preserves_the_single_frame_rule() -> None:
    tracker = _tracker(onset_frames=1, trailing_silence_seconds=0.064)

    assert tracker.speech_detected is False
    tracker.process(frame(3000))
    assert tracker.speech_detected is True


def test_min_speech_rejects_a_two_frame_click_as_transient() -> None:
    """Two loud frames (128 ms at 64 ms chunks) are a click, not speech.

    Regression: such a transient used to confirm speech, get handed to
    Whisper, and come back as an empty transcript the conversation retried.
    """
    tracker = _tracker(
        onset_frames=2,
        min_speech_seconds=0.18,
        startup_silence_seconds=0.128,
    )

    assert tracker.process(frame(3000)).stop is False
    assert tracker.process(frame(3000)).stop is False
    assert tracker.speech_detected is False, "a 2-frame click confirmed speech"

    decision = tracker.process(frame(0))
    assert decision.stop is True
    assert decision.reason == StopDecision.STARTUP_TIMEOUT
    assert tracker.speech_detected is False
    assert tracker.speech_seconds == 0.0
    assert tracker.report(decision.reason).transient_frames == 2
    assert "brief loud audio" in tracker.report(decision.reason).diagnosis()


def test_min_speech_accepts_sustained_speech_after_the_floor() -> None:
    """Three 64 ms frames = 192 ms >= the 180 ms floor; speech is real."""
    tracker = _tracker(
        onset_frames=2,
        min_speech_seconds=0.18,
        trailing_silence_seconds=0.064,
    )

    tracker.process(frame(3000))
    tracker.process(frame(3000))
    assert tracker.speech_detected is False
    tracker.process(frame(3000))
    assert tracker.speech_detected is True
    assert tracker.speech_seconds == pytest.approx(3 * 0.064)

    decision = tracker.process(frame(0))
    assert decision.stop is True
    assert decision.reason == StopDecision.SPEECH_THEN_SILENCE


def test_a_room_louder_than_the_threshold_explains_the_ceiling() -> None:
    """The old code recorded the full ceiling and said nothing about why."""
    tracker = _tracker(
        chunk_seconds=1.0,
        max_seconds=3.0,
        startup_silence_seconds=10.0,
    )

    decision = StopDecision(False)
    for _ in range(3):
        decision = tracker.process(frame(900))

    assert decision.stop is True
    assert decision.reason == StopDecision.MAX_DURATION
    report = tracker.report(decision.reason)
    assert report.speech_detected is True
    diagnosis = report.diagnosis()
    assert "never dropped below the 500 RMS threshold" in diagnosis
    assert "peak 900 RMS" in diagnosis
    assert "speech.silence_threshold" in diagnosis


def test_sustained_background_noise_above_300_hits_the_ceiling_and_explains_it() -> (
    None
):
    """Regression (Task A): AGC/device noise above the active 300 threshold.

    With a fixed energy gate, steady background above the threshold confirms
    speech in two frames and never produces 1.5 s of trailing silence, so the
    capture reaches its ceiling. The measured report must say that, not claim
    the user was silent.
    """
    chunk = 1024 / 16000.0
    tracker = _tracker(
        chunk_seconds=chunk,
        threshold=300.0,
        onset_frames=2,
        trailing_silence_seconds=1.5,
        startup_silence_seconds=5.0,
        max_seconds=10.0,
    )

    decision = StopDecision(False)
    frames = 0
    while not decision.stop and frames < 1000:
        frames += 1
        decision = tracker.process(frame(340))

    assert decision.stop is True
    assert decision.reason == StopDecision.MAX_DURATION
    # The ceiling is respected (10 s / 64 ms rounds down to 156 frames).
    assert frames == max(1, int(10.0 / chunk))
    report = tracker.report(decision.reason)
    assert report.speech_detected is True
    assert report.duration_seconds <= 10.0
    assert report.peak_rms == pytest.approx(340.0)
    diagnosis = report.diagnosis()
    assert "never dropped below the 300 RMS threshold" in diagnosis
    assert "peak 340 RMS" in diagnosis
    assert "speech.silence_threshold" in diagnosis


def test_sustained_background_noise_below_300_stops_at_startup_not_the_ceiling() -> (
    None
):
    """AGC-style idle noise under the threshold must not hold the mic open."""
    chunk = 1024 / 16000.0
    tracker = _tracker(
        chunk_seconds=chunk,
        threshold=300.0,
        onset_frames=2,
        trailing_silence_seconds=1.5,
        startup_silence_seconds=1.5,
        max_seconds=10.0,
    )

    decision = StopDecision(False)
    frames = 0
    while not decision.stop and frames < 1000:
        frames += 1
        decision = tracker.process(frame(240))

    assert decision.stop is True
    assert decision.reason == StopDecision.STARTUP_TIMEOUT
    assert frames < int(10.0 / chunk)
    report = tracker.report(decision.reason)
    assert report.speech_detected is False
    assert "idles at about 240 RMS" in report.diagnosis()


def test_speech_followed_by_silence_ends_well_before_the_ceiling_at_300() -> None:
    """Regression (Task A): normal speech + quiet tail still ends promptly."""
    chunk = 1024 / 16000.0
    tracker = _tracker(
        chunk_seconds=chunk,
        threshold=300.0,
        onset_frames=2,
        trailing_silence_seconds=1.5,
        startup_silence_seconds=5.0,
        max_seconds=10.0,
    )

    for _ in range(3):
        tracker.process(frame(60))  # quiet room below threshold
    for _ in range(10):
        tracker.process(frame(900))  # speech
    decision = StopDecision(False)
    quiet_frames = 0
    while not decision.stop and quiet_frames < 1000:
        quiet_frames += 1
        decision = tracker.process(frame(80))

    assert decision.stop is True
    assert decision.reason == StopDecision.SPEECH_THEN_SILENCE
    # 1.5 s of trailing silence is ~23 frames, far below the 10 s ceiling.
    assert quiet_frames == max(1, int(1.5 / chunk))
    report = tracker.report(decision.reason)
    assert report.speech_detected is True
    assert report.duration_seconds < 10.0
    assert report.ambient_rms == pytest.approx(60.0)
    assert report.peak_rms == pytest.approx(900.0)
    assert report.diagnosis() == ""
    # Only the speech frames count toward speech_seconds, not the quiet tail.
    assert tracker.speech_seconds == pytest.approx(10 * chunk)


def test_single_room_transients_do_not_reopen_trailing_silence() -> None:
    tracker = _tracker(
        chunk_seconds=0.064,
        threshold=300,
        onset_frames=2,
        trailing_silence_seconds=0.256,
        max_seconds=5,
    )
    tracker.process(frame(1200))
    tracker.process(frame(1200))
    tracker.process(frame(60))
    tracker.process(frame(60))
    tracker.process(frame(900))  # measured click/transient
    tracker.process(frame(60))
    tracker.process(frame(60))
    decision = tracker.process(frame(60))

    assert decision.reason == StopDecision.SPEECH_THEN_SILENCE
    assert tracker.report(decision.reason).transient_frames == 1


def test_measured_room_transients_do_not_produce_continuous_noise_diagnosis() -> None:
    report = CaptureReport(
        frames=125,
        chunk_seconds=0.064,
        speech_detected=True,
        ambient_rms=46.3,
        peak_rms=562.2,
        threshold=300,
        reason=StopDecision.MAX_DURATION,
        transient_frames=7,
    )

    diagnosis = report.diagnosis()
    assert "isolated loud frame(s)" in diagnosis
    assert "does not indicate continuous loud input" in diagnosis
    assert "try 700" not in diagnosis


def test_an_unheard_command_names_the_threshold_and_the_direction() -> None:
    tracker = _tracker(chunk_seconds=1.0, startup_silence_seconds=2.0)

    decision = StopDecision(False)
    for _ in range(2):
        decision = tracker.process(frame(30))

    assert decision.reason == StopDecision.STARTUP_TIMEOUT
    report = tracker.report(decision.reason)
    assert report.speech_detected is False
    diagnosis = report.diagnosis()
    assert "No speech above the 500 RMS threshold" in diagnosis
    assert "lower speech.silence_threshold" in diagnosis


def test_an_ambient_level_close_to_the_threshold_advises_raising_it() -> None:
    tracker = _tracker(chunk_seconds=1.0, startup_silence_seconds=2.0)

    for _ in range(2):
        decision = tracker.process(frame(430))

    report = tracker.report(decision.reason)
    assert "idles at about 430 RMS" in report.diagnosis()
    assert "above 430" in report.diagnosis()


def test_a_silent_capture_that_hits_the_ceiling_still_explains_itself() -> None:
    """``startup_silence_seconds`` longer than ``max_seconds`` must not silence
    the diagnosis: the user still gets a measured sentence instead of an empty
    transcript with no reason."""
    tracker = _tracker(
        chunk_seconds=1.0,
        startup_silence_seconds=10.0,
        max_seconds=2.0,
    )

    decision = StopDecision(False)
    for _ in range(2):
        decision = tracker.process(frame(30))

    assert decision.reason == StopDecision.MAX_DURATION
    report = tracker.report(decision.reason)
    assert report.speech_detected is False
    assert "No speech above the 500 RMS threshold" in report.diagnosis()
    assert "lower speech.silence_threshold" in report.diagnosis()


def test_brief_loud_audio_that_needs_a_longer_onset_is_named() -> None:
    """Onset 2 plus a ceiling shorter than the startup window: the loud blip is
    reported as brief audio, not as a dead microphone."""
    tracker = _tracker(
        chunk_seconds=1.0,
        onset_frames=2,
        startup_silence_seconds=10.0,
        max_seconds=2.0,
    )

    decision = StopDecision(False)
    decision = tracker.process(frame(3000))
    decision = tracker.process(frame(30))

    assert decision.reason == StopDecision.MAX_DURATION
    report = tracker.report(decision.reason)
    assert report.speech_detected is False
    assert "brief loud audio" in report.diagnosis()
    assert "peak 3000 RMS" in report.diagnosis()


def test_report_duration_is_frames_times_chunk() -> None:
    report = CaptureReport(
        frames=10,
        chunk_seconds=0.064,
        speech_detected=True,
        ambient_rms=40.0,
        peak_rms=3000.0,
        threshold=DEFAULT_SILENCE_THRESHOLD,
        reason=StopDecision.SPEECH_THEN_SILENCE,
    )

    assert report.duration_seconds == pytest.approx(0.64)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"chunk_seconds": 0},
        {"chunk_seconds": 0.1, "onset_frames": 0},
        {"chunk_seconds": 0.1, "max_seconds": 0},
        {"chunk_seconds": 0.1, "threshold": -1},
        {"chunk_seconds": 0.1, "trailing_silence_seconds": -1},
        {"chunk_seconds": 0.1, "min_speech_seconds": -0.1},
    ],
)
def test_invalid_configuration_is_rejected(kwargs) -> None:
    with pytest.raises(ValueError):
        SilenceTracker(**kwargs)


# ---------------------------------------------------------------------------
# The real recorder, with a faked device
# ---------------------------------------------------------------------------


class _ScriptedStream:
    def __init__(self, frames: list[bytes]) -> None:
        self._frames = iter(frames)
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return None

    def read(self, chunk: int):
        self.reads += 1
        return next(self._frames), False


def _install_audio(monkeypatch, stream: _ScriptedStream) -> None:
    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=lambda **kwargs: stream),
    )


def test_record_until_silence_detailed_reports_the_measured_decision(monkeypatch):
    frames = [frame(40), frame(40), frame(3000), frame(3000), frame(3000)]
    frames += [frame(0)] * 4
    stream = _ScriptedStream(frames)
    _install_audio(monkeypatch, stream)

    result = record_until_silence_detailed(
        silence_seconds=0.128,
        startup_silence_seconds=5,
        max_seconds=1,
    )

    assert result.audio.startswith(b"RIFF")
    assert result.report.speech_detected is True
    assert result.report.reason == StopDecision.SPEECH_THEN_SILENCE
    assert stream.reads == 7


def test_record_until_silence_detailed_explains_a_loud_room(monkeypatch):
    stream = _ScriptedStream([frame(900)] * 20)
    _install_audio(monkeypatch, stream)

    result = record_until_silence_detailed(max_seconds=0.192)

    assert result.report.reason == StopDecision.MAX_DURATION
    assert "speech.silence_threshold" in result.report.diagnosis()


# ---------------------------------------------------------------------------
# The wake-command capture uses the same tracker
# ---------------------------------------------------------------------------


class _Manager:
    def describe(self):
        return SimpleNamespace(
            resolved=True,
            error="",
            capture_sample_rate=16000,
            capture_channels=1,
        )


def _capture(monkeypatch, frames, **kwargs):
    from openjarvis.speech._voice_pipeline import GuardedMicrophoneCapture

    stream = _ScriptedStream(frames)
    _install_audio(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(device_manager=_Manager(), **kwargs)
    return capture, stream


def test_wake_capture_records_its_measurements(monkeypatch, caplog) -> None:
    frames = [frame(40), frame(40), frame(3000), frame(3000), frame(3000)]
    frames += [frame(0)] * 4
    capture, _stream = _capture(
        monkeypatch,
        frames,
        onset_frames=1,
        silence_seconds=0.128,
    )

    with caplog.at_level(logging.WARNING, logger="openjarvis.speech._voice_pipeline"):
        audio = capture.capture(max_seconds=1)

    assert audio.startswith(b"RIFF")
    report = capture.last_report
    assert report is not None
    assert report.speech_detected is True
    assert report.reason == StopDecision.SPEECH_THEN_SILENCE
    assert not caplog.records


def test_wake_capture_warns_when_it_hears_nothing(monkeypatch, caplog) -> None:
    capture, _stream = _capture(
        monkeypatch,
        [frame(30)] * 10,
        onset_frames=1,
        startup_silence_seconds=0.128,
    )

    with caplog.at_level(logging.WARNING, logger="openjarvis.speech._voice_pipeline"):
        capture.capture(max_seconds=1)

    assert capture.last_report.speech_detected is False
    messages = [r.getMessage() for r in caplog.records]
    assert any("speech.silence_threshold" in m for m in messages)


def test_wake_capture_requires_two_loud_frames_before_speaking(monkeypatch) -> None:
    """The default onset is 2 for a wake command; one blip is not an utterance."""
    capture, _stream = _capture(
        monkeypatch,
        [frame(6000), frame(0), frame(0), frame(0)],
        startup_silence_seconds=0.128,
    )

    capture.capture(max_seconds=1)

    assert capture.last_report.speech_detected is False
    assert capture.last_report.reason == StopDecision.STARTUP_TIMEOUT


def test_default_capture_onset_is_two_frames_everywhere() -> None:
    assert DEFAULT_CAPTURE_ONSET_FRAMES == 2
    from openjarvis.speech import _voice_pipeline, voice_io

    assert _voice_pipeline._CAPTURE_ONSET_FRAMES == 2
    import inspect

    for func in (
        voice_io.record_until_silence,
        voice_io.record_until_silence_detailed,
    ):
        assert inspect.signature(func).parameters["onset_frames"].default == 2


def test_startup_timeout_does_not_cut_a_two_frame_onset_in_progress() -> None:
    """A loud first frame at the startup boundary still needs its second frame."""
    tracker = _tracker(
        chunk_seconds=1.0,
        onset_frames=2,
        startup_silence_seconds=1.0,
        trailing_silence_seconds=1.0,
        max_seconds=30.0,
    )

    first = tracker.process(frame(900))
    assert first.stop is False
    assert tracker.speech_detected is False

    second = tracker.process(frame(900))
    assert second.stop is False
    assert tracker.speech_detected is True

    third = tracker.process(frame(0))
    assert third.stop is True
    assert third.reason == StopDecision.SPEECH_THEN_SILENCE


def test_max_duration_boundary_ending_in_silence_is_speech_then_silence() -> None:
    """The reason must be the meaningful one, not the ceiling it happened on."""
    tracker = _tracker(
        chunk_seconds=1.0,
        onset_frames=1,
        trailing_silence_seconds=1.0,
        startup_silence_seconds=10.0,
        max_seconds=2.0,
    )

    tracker.process(frame(900))
    decision = tracker.process(frame(0))

    assert decision.stop is True
    assert decision.reason == StopDecision.SPEECH_THEN_SILENCE


def test_adaptive_gate_confirms_quiet_speech_below_configured_threshold() -> None:
    """Mission 3: real laptop-mic speech sat at 150-400 RMS under a 500 gate."""
    tracker = SilenceTracker(
        chunk_seconds=0.064,
        threshold=500.0,
        onset_frames=2,
        trailing_silence_seconds=0.192,
        startup_silence_seconds=5.0,
        max_seconds=5.0,
        min_speech_seconds=0.18,
        adaptive_threshold=True,
    )
    for _ in range(4):
        tracker.process(frame(40))
    assert tracker.speech_detected is False

    for _ in range(4):
        tracker.process(frame(180))
    assert tracker.speech_detected is True
    assert tracker.report().effective_threshold < 500.0


def test_adaptive_gate_keeps_quiet_continuation_after_loud_onset() -> None:
    """A loud onset followed by quiet speech must not be declared silence."""
    tracker = SilenceTracker(
        chunk_seconds=0.064,
        threshold=500.0,
        onset_frames=2,
        trailing_silence_seconds=0.192,
        startup_silence_seconds=5.0,
        max_seconds=5.0,
        min_speech_seconds=0.18,
        adaptive_threshold=True,
    )
    for _ in range(4):
        tracker.process(frame(40))
    for _ in range(4):
        assert not tracker.process(frame(2000)).stop
    assert tracker.speech_detected is True

    # 220 RMS is below the configured 500 gate but above the ambient-derived
    # release floor (~80), so it is the same utterance, not silence.
    for _ in range(8):
        decision = tracker.process(frame(220))
        assert decision.stop is False

    stopped = None
    for _ in range(5):
        stopped = tracker.process(frame(40))
        if stopped.stop:
            break
    assert stopped is not None and stopped.stop is True
    assert stopped.reason == StopDecision.SPEECH_THEN_SILENCE


def test_adaptive_gate_is_off_by_default() -> None:
    tracker = _tracker(
        chunk_seconds=0.064,
        threshold=500.0,
        onset_frames=2,
        trailing_silence_seconds=0.192,
        startup_silence_seconds=5.0,
        max_seconds=5.0,
    )
    for _ in range(4):
        tracker.process(frame(40))
    for _ in range(4):
        tracker.process(frame(180))
    assert tracker.speech_detected is False
    assert tracker.report().effective_threshold == 0.0


def test_ambient_noise_below_300_never_confirms_speech() -> None:
    tracker = _tracker(
        chunk_seconds=0.064,
        threshold=300.0,
        onset_frames=2,
        startup_silence_seconds=0.256,
        trailing_silence_seconds=0.128,
        max_seconds=5.0,
    )

    decision = StopDecision(False)
    for _ in range(4):
        decision = tracker.process(frame(250))
        assert tracker.speech_detected is False
        if decision.stop:
            break

    assert decision.stop is True
    assert decision.reason == StopDecision.STARTUP_TIMEOUT
    assert tracker.report(decision.reason).speech_detected is False


def test_quiet_speech_just_above_300_is_confirmed_after_two_frames() -> None:
    tracker = _tracker(
        chunk_seconds=0.064,
        threshold=300.0,
        onset_frames=2,
        trailing_silence_seconds=0.064,
    )

    tracker.process(frame(320))
    assert tracker.speech_detected is False
    tracker.process(frame(320))
    assert tracker.speech_detected is True

    decision = tracker.process(frame(0))
    assert decision.stop is True
    assert decision.reason == StopDecision.SPEECH_THEN_SILENCE


def test_speech_seconds_counts_the_onset_run_when_speech_is_confirmed() -> None:
    tracker = _tracker(
        chunk_seconds=0.064,
        onset_frames=2,
        trailing_silence_seconds=0.128,
    )
    assert tracker.speech_seconds == 0.0

    tracker.process(frame(900))
    # A single unconfirmed frame is not speech yet.
    assert tracker.speech_seconds == 0.0

    tracker.process(frame(900))
    assert tracker.speech_seconds == pytest.approx(2 * 0.064)

    tracker.process(frame(0))
    tracker.process(frame(0))
    # Trailing silence is buffered, but it is not part of what was said.
    assert tracker.speech_seconds == pytest.approx(2 * 0.064)


def test_speech_seconds_ignores_trailing_silence_after_more_loud_frames() -> None:
    tracker = _tracker(
        chunk_seconds=0.032,
        onset_frames=2,
        trailing_silence_seconds=0.45,
        max_seconds=3.0,
    )
    for _ in range(4):
        tracker.process(frame(1200))
    for _ in range(12):
        tracker.process(frame(0))

    assert tracker.speech_detected is True
    assert tracker.speech_seconds == pytest.approx(4 * 0.032)


def test_configured_threshold_reaches_push_to_talk_and_wake_capture(
    monkeypatch,
) -> None:
    stream = _ScriptedStream([frame(250)] * 4)
    _install_audio(monkeypatch, stream)
    detailed = record_until_silence_detailed(
        silence_threshold=300,
        startup_silence_seconds=0.128,
        max_seconds=1,
    )
    assert detailed.report.threshold == 300.0
    assert detailed.report.speech_detected is False

    capture, _ = _capture(
        monkeypatch,
        [frame(250)] * 4,
        silence_threshold=300,
        startup_silence_seconds=0.128,
    )
    capture.capture(max_seconds=1)
    assert capture.last_report.threshold == 300.0
    assert capture.last_report.speech_detected is False


def test_adaptive_room_noise_does_not_hold_capture_open() -> None:
    """Mission 4: noise above the old 60-RMS floor reset the silence timer.

    A real capture stretched a 2.4 s question into 19.2 s because ordinary
    room noise (frames ~55-80 RMS against an ambient of ~20) sat above the
    release floor. The calibrated gate must let the trailing-silence timer
    complete instead of running to the ceiling.
    """
    tracker = SilenceTracker(
        chunk_seconds=0.064,
        threshold=500.0,
        onset_frames=2,
        trailing_silence_seconds=0.192,
        startup_silence_seconds=5.0,
        max_seconds=10.0,
        min_speech_seconds=0.18,
        adaptive_threshold=True,
    )
    for _ in range(5):
        tracker.process(frame(20))
    for _ in range(4):
        assert tracker.process(frame(1200)).stop is False
    assert tracker.speech_detected is True

    decision = StopDecision(False)
    for rms in [70, 80, 58, 62, 75, 55, 60, 80] * 4:
        decision = tracker.process(frame(rms))
        if decision.stop:
            break

    assert decision.stop is True
    assert decision.reason == StopDecision.SPEECH_THEN_SILENCE
    assert tracker.frames <= 16


def test_adaptive_noise_band_does_not_confirm_speech() -> None:
    """Room noise just above the old 60 floor must not be taken for speech."""
    tracker = SilenceTracker(
        chunk_seconds=0.064,
        threshold=500.0,
        onset_frames=2,
        trailing_silence_seconds=0.192,
        startup_silence_seconds=0.256,
        max_seconds=5.0,
        min_speech_seconds=0.18,
        adaptive_threshold=True,
    )
    tracker.process(frame(20))
    decision = StopDecision(False)
    for rms in (70, 80, 75, 70):
        decision = tracker.process(frame(rms))
        assert tracker.speech_detected is False
    assert decision.stop is True
    assert decision.reason == StopDecision.STARTUP_TIMEOUT


def test_adaptive_gate_recovers_from_a_single_loud_seed_frame() -> None:
    """A lone sub-gate transient must not keep the adaptive gate high.

    Real captures showed an effective threshold of 245 RMS in a room whose
    ambient measured 58 RMS: the first quiet frame seeded the noise floor high
    and the EMA took seconds to decay. The bootstrap uses the minimum of the
    first few quiet frames, so quiet speech confirms right after the transient.
    """
    tracker = SilenceTracker(
        chunk_seconds=0.064,
        threshold=500.0,
        onset_frames=2,
        trailing_silence_seconds=0.192,
        startup_silence_seconds=5.0,
        max_seconds=5.0,
        min_speech_seconds=0.18,
        adaptive_threshold=True,
    )
    # One loud-but-sub-gate frame (e.g. a device-start click) followed by a
    # quiet room. Under the old single-frame seed, the gate stayed above 200
    # for many frames and 180-RMS speech was never confirmed.
    tracker.process(frame(300))
    for _ in range(3):
        tracker.process(frame(40))

    for _ in range(4):
        decision = tracker.process(frame(180))
        assert decision.stop is False
    assert tracker.speech_detected is True
    assert tracker.report().effective_threshold < 200.0


def test_adaptive_quiet_speech_still_confirms_after_noisy_frames() -> None:
    """Raising the floor for noise must not hide genuinely quiet speech."""
    tracker = SilenceTracker(
        chunk_seconds=0.064,
        threshold=500.0,
        onset_frames=2,
        trailing_silence_seconds=0.192,
        startup_silence_seconds=5.0,
        max_seconds=5.0,
        min_speech_seconds=0.18,
        adaptive_threshold=True,
    )
    for _ in range(4):
        tracker.process(frame(20))
    for _ in range(4):
        tracker.process(frame(80))
    for _ in range(4):
        assert tracker.process(frame(180)).stop is False
    assert tracker.speech_detected is True
    assert tracker.report().effective_threshold >= 90.0
