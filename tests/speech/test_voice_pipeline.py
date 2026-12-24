"""Tests for the concrete pipeline adapters and the half-duplex interlock.

No test opens a real device: ``sounddevice`` is substituted through
``sys.modules`` with fakes that record calls, exactly as the Step 1 suite does.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from openjarvis.speech._voice_pipeline import (
    _CAPTURE_STARTUP_SILENCE_SECONDS,
    CaptureCancelled,
    GuardedMicrophoneCapture,
    HalfDuplexController,
    PlaybackInProgress,
    VoicePipelineStt,
    VoicePipelineTts,
    _audio_payload,
    build_health_report,
)


def test_followup_capture_waits_longer_for_user_to_begin_speaking():
    assert _CAPTURE_STARTUP_SILENCE_SECONDS == 15.0


def _live_audio_device():
    """The *current* ``_audio_device`` module.

    Another suite reloads that module, which rebinds its classes and singleton.
    Resolving through the live module keeps these tests order-independent
    instead of comparing against a stale import-time binding.
    """
    from openjarvis.speech import _audio_device

    return _audio_device


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeStream:
    """Mimics ``sd.RawInputStream`` context manager."""

    def __init__(
        self,
        *,
        frames: int = 4,
        error: Exception | None = None,
        on_exit=None,
        guard_probe=None,
    ):
        self.opened = 0
        self.closed = 0
        self.reads = 0
        self.frames = frames
        self.error = error
        self.on_exit = on_exit
        # Called at __exit__ time to record whether ownership was still held.
        self.guard_probe = guard_probe
        self.held_at_close: list[bool] = []

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        if self.guard_probe is not None:
            self.held_at_close.append(self.guard_probe())
        if self.on_exit is not None:
            self.on_exit()
        return None

    def read(self, chunk: int):
        self.reads += 1
        if self.error is not None:
            raise self.error
        return bytes(chunk * 2), False


def _install(monkeypatch, stream, *, resolved=True):
    """Install a sounddevice fake plus a resolved device manager."""
    fake = SimpleNamespace(
        RawInputStream=lambda **kwargs: stream,
        default=SimpleNamespace(device=[1, 2]),
        query_devices=lambda index=None, kind=None: {
            "name": "Fake Mic",
            "max_input_channels": 2,
            "default_samplerate": 44100.0,
            "index": 1,
        },
        check_input_settings=lambda **kwargs: None,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake)

    class _Manager:
        def describe(self):
            return SimpleNamespace(
                resolved=resolved, error="" if resolved else "no device"
            )

    return fake, _Manager()


@pytest.fixture(autouse=True)
def _guard():
    guard = _live_audio_device().AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


# ---------------------------------------------------------------------------
# Half-duplex interlock
# ---------------------------------------------------------------------------


def test_idle_controller_may_capture() -> None:
    controller = HalfDuplexController(clock=FakeClock())

    assert controller.may_capture() is True
    assert controller.is_speaking is False
    assert controller.in_tail is False


def test_speaking_blocks_capture() -> None:
    controller = HalfDuplexController(clock=FakeClock())
    controller.begin_speaking()

    assert controller.is_speaking is True
    assert controller.may_capture() is False


def test_tail_blocks_capture_until_it_expires() -> None:
    clock = FakeClock()
    controller = HalfDuplexController(tail_seconds=0.4, clock=clock)
    controller.begin_speaking()
    controller.end_speaking()

    assert controller.may_capture() is False
    clock.advance(0.2)
    assert controller.may_capture() is False
    clock.advance(0.25)
    assert controller.may_capture() is True


def test_end_speaking_clears_cancellation() -> None:
    controller = HalfDuplexController(clock=FakeClock())
    controller.begin_speaking()
    assert controller.capture_cancelled is True

    controller.end_speaking()

    assert controller.capture_cancelled is False


def test_negative_tail_is_rejected() -> None:
    with pytest.raises(ValueError):
        HalfDuplexController(tail_seconds=-0.1)


def test_reset_clears_speaking_and_tail() -> None:
    controller = HalfDuplexController(clock=FakeClock())
    controller.begin_speaking()
    controller.end_speaking()

    controller.reset()

    assert controller.is_speaking is False
    assert controller.in_tail is False
    assert controller.may_capture() is True


# ---------------------------------------------------------------------------
# Symbolic / half-duplex capture
# ---------------------------------------------------------------------------


def test_capture_refuses_while_speaking(monkeypatch) -> None:
    stream = FakeStream()
    _, manager = _install(monkeypatch, stream)
    controller = HalfDuplexController(clock=FakeClock())
    controller.begin_speaking()
    capture = GuardedMicrophoneCapture(half_duplex=controller, device_manager=manager)

    with pytest.raises(PlaybackInProgress):
        capture.capture(max_seconds=1)

    assert stream.opened == 0, "opened a stream while TTS was active"


def test_capture_refuses_during_tail(monkeypatch) -> None:
    stream = FakeStream()
    _, manager = _install(monkeypatch, stream)
    clock = FakeClock()
    controller = HalfDuplexController(tail_seconds=0.5, clock=clock)
    controller.begin_speaking()
    controller.end_speaking()
    capture = GuardedMicrophoneCapture(half_duplex=controller, device_manager=manager)

    with pytest.raises(PlaybackInProgress):
        capture.capture(max_seconds=1)
    assert stream.opened == 0

    clock.advance(0.6)
    capture.capture(max_seconds=1)
    assert stream.opened == 1


def test_capture_holds_and_releases_the_device(monkeypatch, _guard) -> None:
    stream = FakeStream(frames=2)
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(device_manager=manager)

    wav = capture.capture(max_seconds=0.13)

    assert wav.startswith(b"RIFF")
    assert stream.opened == 1 and stream.closed == 1
    assert _guard.is_held is False


def test_stream_closes_before_ownership_is_released(monkeypatch, _guard) -> None:
    """The next owner must never inherit a half-open stream."""
    stream = FakeStream(frames=1, guard_probe=lambda: _guard.is_held)
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(device_manager=manager)

    capture.capture(max_seconds=0.07)

    assert stream.held_at_close == [True]
    assert _guard.is_held is False


def test_capture_respects_should_continue(monkeypatch, _guard) -> None:
    stream = FakeStream()
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(device_manager=manager)

    with pytest.raises(CaptureCancelled):
        capture.capture(max_seconds=1, should_continue=lambda: False)

    assert stream.reads == 0
    assert _guard.is_held is False


def test_playback_start_mid_capture_cancels(monkeypatch, _guard) -> None:
    stream = FakeStream()
    controller = HalfDuplexController(clock=FakeClock())
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(half_duplex=controller, device_manager=manager)

    original_read = stream.read

    def read_then_speak(chunk):
        data = original_read(chunk)
        controller.begin_speaking()
        return data

    stream.read = read_then_speak

    with pytest.raises(CaptureCancelled):
        capture.capture(max_seconds=1)

    assert _guard.is_held is False


def test_guard_held_by_another_owner_blocks_capture(monkeypatch, _guard) -> None:
    stream = FakeStream()
    _, manager = _install(monkeypatch, stream)
    _guard.try_acquire("push-to-talk")
    capture = GuardedMicrophoneCapture(device_manager=manager)

    # Resolve the exception class live: a reloaded module would otherwise make
    # ``pytest.raises`` compare against a stale class object.
    with pytest.raises(_live_audio_device().AudioDeviceUnavailable):
        capture.capture(max_seconds=1)

    assert stream.opened == 0


def test_unresolved_device_fails_before_opening(monkeypatch) -> None:
    stream = FakeStream()
    _, manager = _install(monkeypatch, stream, resolved=False)
    capture = GuardedMicrophoneCapture(device_manager=manager)

    with pytest.raises(RuntimeError, match="microphone unavailable"):
        capture.capture(max_seconds=1)

    assert stream.opened == 0


def test_capture_error_still_releases_ownership(monkeypatch, _guard) -> None:
    stream = FakeStream(error=OSError("device removed"))
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(device_manager=manager)

    with pytest.raises(OSError):
        capture.capture(max_seconds=1)

    assert stream.closed == 1
    assert _guard.is_held is False


class _ScriptedStream:
    """RawInputStream fake returning a prepared sequence of 16 kHz mono frames."""

    def __init__(self, frames: list[bytes]) -> None:
        self._frames = list(frames)
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def read(self, chunk: int):
        if self.reads >= len(self._frames):
            return bytes(chunk * 2), False
        payload = self._frames[self.reads]
        self.reads += 1
        return payload, False


def test_capture_trims_wait_and_trailing_silence_before_stt(
    monkeypatch, _guard
) -> None:
    """STT must not be handed seconds of silence before/after the user's words.

    The full capture stays measured in the report, but the WAV handed to the
    recogniser keeps only the preroll before speech onset and a short tail.
    """
    import io
    import wave

    import numpy as np

    from openjarvis.speech._voice_pipeline import _CAPTURE_CHUNK

    silent = np.zeros(_CAPTURE_CHUNK, dtype=np.int16).tobytes()
    loud = np.full(_CAPTURE_CHUNK, 2000, dtype=np.int16).tobytes()
    # 10 silent frames (0.64 s) while the mic waits, 4 spoken frames, then
    # enough silence to hit the 0.96 s trailing-silence stop.
    script = [silent] * 10 + [loud] * 4 + [silent] * 20
    stream = _ScriptedStream(script)
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=manager,
        silence_threshold=500,
        silence_seconds=0.96,
        startup_silence_seconds=5.0,
        onset_frames=2,
    )

    wav = capture.capture(max_seconds=4.0)

    full_frames = stream.reads
    report = capture.last_report
    assert report is not None
    assert report.speech_detected is True
    assert report.frames == full_frames, "the report no longer measures the capture"

    with wave.open(io.BytesIO(wav), "rb") as wf:
        kept = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)

    kept_frames = len(kept) / _CAPTURE_CHUNK
    # Most of the initial 10-frame wait is gone.
    assert kept_frames < full_frames - 10
    # The speech itself, and some preroll around it, survives.
    assert kept_frames >= 4
    assert int(np.abs(kept).max()) > 1500


def test_capture_keeps_quiet_continuation_after_loud_onset(
    monkeypatch, _guard
) -> None:
    """Mission 3: quiet continuation was cut at the gate and then trimmed away."""
    import io
    import wave

    import numpy as np

    from openjarvis.speech._voice_pipeline import _CAPTURE_CHUNK

    def tone(amplitude: int) -> bytes:
        return np.full(_CAPTURE_CHUNK, amplitude, dtype=np.int16).tobytes()

    # Ambient, loud onset, quiet continuation below 500 but above ambient,
    # then ambient silence long enough to end the capture.
    script = (
        [tone(40)] * 6
        + [tone(2000)] * 4
        + [tone(220)] * 10
        + [tone(40)] * 15
    )
    stream = _ScriptedStream(script)
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=manager,
        silence_threshold=500,
        silence_seconds=0.192,
        startup_silence_seconds=5.0,
        onset_frames=2,
    )

    wav = capture.capture(max_seconds=4.0)

    report = capture.last_report
    assert report is not None
    assert report.speech_detected is True
    assert report.reason == "speech-then-silence"
    assert report.effective_threshold < 500
    with wave.open(io.BytesIO(wav), "rb") as wf:
        kept = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    frames_kept = kept.reshape(-1, _CAPTURE_CHUNK)
    # All ten quiet-speech frames survive, not just a short tail.
    quiet_kept = sum(
        1 for f in frames_kept if 150 <= abs(int(f[0])) <= 300
    )
    assert quiet_kept >= 8, f"only {quiet_kept} quiet continuation frames kept"


def test_capture_without_speech_is_not_trimmed_into_a_short_empty_wav(
    monkeypatch, _guard
) -> None:
    """A silent capture keeps its measured frames so diagnosis matches the WAV."""
    import io
    import wave

    from openjarvis.speech._voice_pipeline import _CAPTURE_CHUNK

    silent = b"\x00\x00" * _CAPTURE_CHUNK
    stream = _ScriptedStream([silent] * 12)
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=manager,
        silence_threshold=500,
        startup_silence_seconds=0.2,
        onset_frames=2,
    )

    wav = capture.capture(max_seconds=2.0)

    report = capture.last_report
    assert report is not None
    assert report.speech_detected is False
    with wave.open(io.BytesIO(wav), "rb") as wf:
        assert wf.getnframes() == report.frames * _CAPTURE_CHUNK


def test_capture_treats_a_two_frame_click_as_transient_not_speech(
    monkeypatch, _guard
) -> None:
    """Regression: a 128 ms click must not be sent to STT as an utterance."""
    import numpy as np

    from openjarvis.speech._voice_pipeline import _CAPTURE_CHUNK

    silent = np.zeros(_CAPTURE_CHUNK, dtype=np.int16).tobytes()
    loud = np.full(_CAPTURE_CHUNK, 2000, dtype=np.int16).tobytes()
    stream = _ScriptedStream([loud, loud] + [silent] * 20)
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=manager,
        silence_threshold=500,
        startup_silence_seconds=0.2,
        onset_frames=2,
    )

    capture.capture(max_seconds=2.0)

    report = capture.last_report
    assert report is not None
    assert report.speech_detected is False
    assert report.reason == "startup-timeout"
    assert report.transient_frames == 2
    assert stream.reads == 3, "the click armed a long capture"


def test_capture_confirms_sustained_speech_with_the_min_speech_floor(
    monkeypatch, _guard
) -> None:
    """Three or more loud frames still pass; real speech is unaffected."""
    import numpy as np

    from openjarvis.speech._voice_pipeline import _CAPTURE_CHUNK

    silent = np.zeros(_CAPTURE_CHUNK, dtype=np.int16).tobytes()
    loud = np.full(_CAPTURE_CHUNK, 2000, dtype=np.int16).tobytes()
    stream = _ScriptedStream([loud] * 4 + [silent] * 20)
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=manager,
        silence_threshold=500,
        silence_seconds=0.128,
        startup_silence_seconds=5.0,
        onset_frames=2,
    )

    capture.capture(max_seconds=4.0)

    report = capture.last_report
    assert report is not None
    assert report.speech_detected is True
    assert report.reason == "speech-then-silence"
    assert report.transient_frames == 0


# ---------------------------------------------------------------------------
# TTS adapter drives the interlock
# ---------------------------------------------------------------------------


class FakeTtsBackend:
    def __init__(self, audio=b"RIFFout", error=None):
        self.audio = audio
        self.error = error
        self.calls = 0

    def synthesize(self, text):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.audio


def test_tts_marks_speaking_for_the_duration() -> None:
    controller = HalfDuplexController(clock=FakeClock())
    seen = {}
    backend = FakeTtsBackend()

    def player(audio):
        seen["speaking"] = controller.is_speaking
        seen["may_capture"] = controller.may_capture()

    tts = VoicePipelineTts(backend, half_duplex=controller, player=player)

    tts.speak("hello")

    assert seen == {"speaking": True, "may_capture": False}
    assert controller.is_speaking is False


def test_tts_failure_still_releases_the_interlock() -> None:
    controller = HalfDuplexController(clock=FakeClock())
    tts = VoicePipelineTts(
        FakeTtsBackend(error=RuntimeError("synth failed")),
        half_duplex=controller,
        player=lambda audio: None,
    )

    with pytest.raises(RuntimeError):
        tts.speak("hello")

    assert controller.is_speaking is False
    assert controller.may_capture() is False  # in tail, not speaking


def test_playback_failure_still_releases_the_interlock() -> None:
    controller = HalfDuplexController(clock=FakeClock())
    tts = VoicePipelineTts(
        FakeTtsBackend(),
        half_duplex=controller,
        player=lambda audio: (_ for _ in ()).throw(OSError("speaker gone")),
    )

    with pytest.raises(OSError):
        tts.speak("hello")

    assert controller.is_speaking is False


def test_tts_without_audio_does_not_play() -> None:
    played = []
    tts = VoicePipelineTts(FakeTtsBackend(audio=b""), player=lambda a: played.append(a))

    tts.speak("hello")

    assert played == []


def test_audio_payload_accepts_and_scales_a_raw_float_ndarray() -> None:
    """The docstring promised raw ndarrays; previously only ``.audio`` worked."""
    import numpy as np

    arr = np.array([0.0, 0.25, -0.25, 1.0], dtype=np.float32)
    pcm = np.frombuffer(_audio_payload(arr), dtype=np.int16)

    assert pcm.tolist()[0] == 0
    assert pcm.tolist()[1] > 8000
    assert pcm.tolist()[2] < -8000
    assert pcm.tolist()[3] == 32767


def test_audio_payload_flattens_column_audio_and_clips_large_floats() -> None:
    """A raw cast truncated normalised floats to 0/+-1: silence or buzz."""
    import numpy as np

    column = np.array([[0.5], [-0.5]], dtype=np.float32)
    pcm = np.frombuffer(_audio_payload(column), dtype=np.int16)
    assert len(pcm) == 2
    assert pcm.tolist()[0] > 16000
    assert pcm.tolist()[1] < -16000

    # Already-scaled floats are clipped instead of wrapping around.
    large = np.array([40000.0, -40000.0], dtype=np.float32)
    clipped = np.frombuffer(_audio_payload(large), dtype=np.int16)
    assert clipped.tolist() == [32767, -32768]


def test_tts_plays_float_ndarray_audio_at_full_scale() -> None:
    import numpy as np

    played: list[bytes] = []
    audio = np.array([0.0, 0.5, -0.5, 0.0], dtype=np.float32)
    tts = VoicePipelineTts(FakeTtsBackend(audio=audio), player=played.append)

    tts.speak("hello")

    assert len(played) == 1
    pcm = np.frombuffer(played[0], dtype=np.int16)
    assert int(np.abs(pcm).max()) > 15000


def test_punctuation_only_chunks_are_not_synthesised() -> None:
    """A fragment with no words must not be turned into a click or squeak."""
    played: list[bytes] = []
    backend = FakeTtsBackend()
    tts = VoicePipelineTts(backend, player=played.append)

    tts.speak_chunks(["...", "Hello!", " — ", "world"])

    assert backend.calls == 2
    assert len(played) == 2

    silent_backend = FakeTtsBackend()
    VoicePipelineTts(silent_backend, player=played.append).speak_chunks(
        ["...", "!!!", "   "]
    )
    assert silent_backend.calls == 0


def test_repeated_speech_cycles_do_not_leak_state() -> None:
    clock = FakeClock()
    controller = HalfDuplexController(tail_seconds=0.1, clock=clock)
    tts = VoicePipelineTts(
        FakeTtsBackend(), half_duplex=controller, player=lambda a: None
    )

    for _ in range(10):
        tts.speak("x")
        clock.advance(0.2)

    assert controller.is_speaking is False
    assert controller.may_capture() is True


def test_stale_capture_report_is_cleared_at_the_start_of_a_capture(
    monkeypatch, _guard
) -> None:
    """A previous turn's report must not classify this turn's failure."""
    stream = FakeStream(frames=1)
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(device_manager=manager)

    capture.capture(max_seconds=0.07)
    assert capture.last_report is not None

    _guard.try_acquire("another-owner")
    with pytest.raises(_live_audio_device().AudioDeviceUnavailable):
        capture.capture(max_seconds=1)

    assert capture.last_report is None


def test_output_device_is_forwarded_to_playback(monkeypatch) -> None:
    seen: list[dict] = []

    def fake_play_wav(audio, **kwargs):
        seen.append(kwargs)
        return True

    monkeypatch.setattr("openjarvis.speech.voice_io.play_wav", fake_play_wav)
    tts = VoicePipelineTts(FakeTtsBackend(), output_device="4")
    tts.speak("hello")

    assert seen and seen[0]["device"] == "4"


def test_default_output_keeps_playback_on_host_default(monkeypatch) -> None:
    seen: list[dict] = []

    def fake_play_wav(audio, **kwargs):
        seen.append(kwargs)
        return True

    monkeypatch.setattr("openjarvis.speech.voice_io.play_wav", fake_play_wav)
    tts = VoicePipelineTts(FakeTtsBackend())
    tts.speak("hello")

    assert seen and seen[0]["device"] is None


# ---------------------------------------------------------------------------
# STT shim and health report
# ---------------------------------------------------------------------------


def test_stt_shim_forwards_audio_and_language() -> None:
    class Backend:
        def __init__(self):
            self.args = None

        def transcribe(self, audio, *, format="wav", language=None):
            self.args = (audio, format, language)
            return "ok"

    backend = Backend()
    stt = VoicePipelineStt(backend, language="en")

    assert stt.transcribe(b"RIFF") == "ok"
    assert backend.args == (b"RIFF", "wav", "en")


def test_health_report_never_opens_a_device(monkeypatch) -> None:
    stream = FakeStream()
    _install(monkeypatch, stream)

    report = build_health_report(stt_ready=True, tts_ready=True, detector_ready=False)

    assert report.microphone_resolved is True
    assert report.detector_ready is False
    assert stream.opened == 0


def test_health_report_survives_a_probe_exception() -> None:
    class Broken:
        def describe(self):
            raise RuntimeError("boom")

    report = build_health_report(
        stt_ready=True,
        tts_ready=True,
        detector_ready=False,
        manager=Broken(),
    )

    assert report.microphone_resolved is False
    assert "boom" in report.detail


class NonBlockingSilentStream:
    """Real-style stream whose device stopped delivering frames."""

    def __init__(self):
        self.opened = 0
        self.closed = 0
        self.reads = 0

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return None

    @property
    def read_available(self) -> int:
        return 0

    def read(self, chunk: int):
        self.reads += 1
        raise AssertionError("blocking read called with no frames available")


def test_capture_stays_cancellable_when_stream_has_no_frames(
    monkeypatch, _guard
) -> None:
    import openjarvis.speech._voice_pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "_CAPTURE_POLL_INTERVAL", 0.001)
    stream = NonBlockingSilentStream()
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(device_manager=manager)
    checks = {"n": 0}

    def should_continue() -> bool:
        checks["n"] += 1
        return checks["n"] <= 5

    with pytest.raises(CaptureCancelled):
        capture.capture(max_seconds=1, should_continue=should_continue)

    assert stream.reads == 0
    assert stream.closed == 1
    assert _guard.is_held is False


def test_capture_reports_a_stalled_stream_instead_of_hanging(
    monkeypatch, _guard
) -> None:
    import openjarvis.speech._voice_pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "_CAPTURE_POLL_INTERVAL", 0.001)
    monkeypatch.setattr(pipeline_mod, "_CAPTURE_STALL_SECONDS", 0.02)
    stream = NonBlockingSilentStream()
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(device_manager=manager)

    with pytest.raises(RuntimeError, match="stalled"):
        capture.capture(max_seconds=1)

    assert stream.reads == 0
    assert stream.closed == 1
    assert _guard.is_held is False


# ---------------------------------------------------------------------------
# Mission 4: capture noise handling, STT boundary diagnostics, payload checks
# ---------------------------------------------------------------------------


def test_capture_does_not_run_to_ceiling_in_intermittent_room_noise(
    monkeypatch, _guard
) -> None:
    """Mission 4 regression: noisy tail must end promptly and keep speech."""
    import io
    import wave

    import numpy as np

    from openjarvis.speech._voice_pipeline import _CAPTURE_CHUNK

    def tone(amplitude: int) -> bytes:
        return np.full(_CAPTURE_CHUNK, amplitude, dtype=np.int16).tobytes()

    # Ambient, a short loud utterance, then noise fluctuating above the old
    # 60 floor but inside the calibrated noise band.
    noise = [tone(x) for x in [55, 70, 58, 45, 62, 80, 50, 60, 59, 57] * 6]
    script = [tone(20)] * 5 + [tone(1200)] * 4 + noise
    stream = _ScriptedStream(script)
    _, manager = _install(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=manager,
        silence_threshold=500,
        silence_seconds=0.192,
        startup_silence_seconds=5.0,
        onset_frames=2,
    )

    wav = capture.capture(max_seconds=6.0)

    report = capture.last_report
    assert report is not None
    assert report.speech_detected is True
    assert report.reason == "speech-then-silence"
    assert report.frames <= 16, "noise held the capture open"
    assert report.effective_threshold >= 90.0
    with wave.open(io.BytesIO(wav), "rb") as wf:
        kept = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    assert int(np.abs(kept).max()) >= 1000, "the utterance was trimmed away"


def _wav_bytes(
    samples: "object", sample_rate: int, channels: int = 1
) -> bytes:
    import io
    import wave

    import numpy as np

    pcm = np.asarray(samples, dtype="<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def test_stt_shim_measures_the_exact_wav_at_the_boundary() -> None:
    import numpy as np

    samples = np.concatenate(
        [np.zeros(8000, dtype=np.int16), np.full(8192, 1000, dtype=np.int16)]
    )
    wav = _wav_bytes(samples, 16000)

    seen: dict = {}

    class _Backend:
        def transcribe(self, audio, *, format="wav", language=None):
            seen.update(audio=audio, format=format, language=language)
            return SimpleNamespace(
                text="hello",
                segments=[SimpleNamespace(text="hello"), SimpleNamespace(text="there")],
            )

    shim = VoicePipelineStt(_Backend(), language="en")
    shim.transcribe(wav)

    assert seen["audio"] == wav, "the measured buffer must be the handed-off one"
    assert seen["format"] == "wav"
    assert seen["language"] == "en"
    metrics = shim.last_metrics
    assert metrics.sample_rate == 16000
    assert metrics.channels == 1
    assert metrics.dtype == "int16"
    assert metrics.duration_s == pytest.approx(16192 / 16000, abs=1e-6)
    assert metrics.peak == pytest.approx(1000.0, rel=1e-6)
    expected_rms = 1000.0 * (8192 / 16192) ** 0.5
    assert metrics.rms == pytest.approx(expected_rms, rel=1e-6)
    # 8192 samples of tone = eight complete 64 ms frames at 16 kHz.
    assert metrics.non_silent_s == pytest.approx(0.512, abs=1e-6)
    assert shim.last_inference_ms >= 0.0
    assert shim.last_error_category == ""


def test_stt_shim_handles_stereo_wav_without_double_counting() -> None:
    import numpy as np

    frames = 8192
    stereo = np.zeros((frames, 2), dtype=np.int16)
    stereo[:, 0] = 800
    stereo[:, 1] = 800
    wav = _wav_bytes(stereo, 16000, channels=2)

    shim = VoicePipelineStt(
        SimpleNamespace(
            transcribe=lambda audio, **kwargs: SimpleNamespace(text="ok", segments=[])
        )
    )
    shim.transcribe(wav)

    metrics = shim.last_metrics
    assert metrics.channels == 2
    assert metrics.duration_s == pytest.approx(8192 / 16000, abs=1e-6)
    assert metrics.non_silent_s == pytest.approx(0.512, abs=1e-6)
    assert metrics.peak == pytest.approx(800.0, rel=1e-6)


def test_stt_shim_reports_header_sample_rate_verbatim() -> None:
    """An 8 kHz WAV must be measured at 8 kHz, not silently assumed 16 kHz."""
    import numpy as np

    wav = _wav_bytes(np.full(4000, 600, dtype=np.int16), 8000)
    shim = VoicePipelineStt(
        SimpleNamespace(
            transcribe=lambda audio, **kwargs: SimpleNamespace(text="ok", segments=[])
        )
    )
    shim.transcribe(wav)

    metrics = shim.last_metrics
    assert metrics.sample_rate == 8000
    assert metrics.duration_s == pytest.approx(0.5, abs=1e-6)
    assert metrics.non_silent_s == pytest.approx(0.448, abs=1e-6)


def test_stt_shim_empty_audio_and_error_categories() -> None:
    calls: list[bytes] = []

    class _EmptyBackend:
        def transcribe(self, audio, **kwargs):
            calls.append(audio)
            return SimpleNamespace(text="", segments=[])

    shim = VoicePipelineStt(_EmptyBackend())
    shim.transcribe(b"")
    assert calls == [b""]
    assert shim.last_metrics.sample_rate == 0
    assert shim.last_metrics.duration_s == 0.0
    assert shim.last_error_category == ""

    class _Boom:
        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        def transcribe(self, audio, **kwargs):
            raise self.exc

    cases = [
        (RuntimeError("decoder failed"), "decode"),
        (RuntimeError("model failed to load"), "model"),
        (ValueError("bad audio input"), "input"),
        (ImportError("missing faster_whisper"), "dependency"),
        (TimeoutError("timed out"), "timeout"),
        (RuntimeError("something else"), "inference"),
    ]
    for exc, expected in cases:
        shim = VoicePipelineStt(_Boom(exc))
        with pytest.raises(type(exc)):
            shim.transcribe(b"RIFFfake")
        assert shim.last_error_category == expected

    shim = VoicePipelineStt(_Boom(RuntimeError("decoder failed")))
    with pytest.raises(RuntimeError):
        shim.transcribe(b"")
    assert shim.last_error_category == "empty_audio"


def test_stt_shim_forwards_optional_hotwords_only_when_backend_accepts() -> None:
    seen: dict = {}

    class _WithHotwords:
        def transcribe(
            self, audio, *, format="wav", language=None, hotwords=None
        ):  # noqa: ANN001
            seen.update(
                format=format, language=language, hotwords=hotwords, audio=audio
            )
            return SimpleNamespace(text="Stop")

    shim = VoicePipelineStt(
        _WithHotwords(), language="en", hotwords="Stop, toxta"
    )
    shim.transcribe(b"RIFFfake")

    assert seen["hotwords"] == "Stop, toxta"
    assert seen["language"] == "en"
    assert seen["format"] == "wav"
    assert shim.last_inference_ms >= 0.0

    calls: list[dict] = []

    class _WithoutHotwords:
        def transcribe(self, audio, *, format="wav", language=None):  # noqa: ANN001
            calls.append({"format": format, "language": language})
            return SimpleNamespace(text="Stop")

    shim2 = VoicePipelineStt(_WithoutHotwords(), language="en", hotwords="Stop")
    shim2.transcribe(b"RIFFfake")
    assert calls == [{"format": "wav", "language": "en"}]


def test_audio_payload_mixes_stereo_and_handles_integer_and_non_finite() -> None:
    import numpy as np

    stereo = np.array([[0.5, 0.5], [-0.25, -0.25]], dtype=np.float32)
    mixed = np.frombuffer(_audio_payload(stereo), dtype=np.int16)
    assert len(mixed) == 2
    assert mixed.tolist()[0] > 16000
    assert mixed.tolist()[1] < -8000

    integer = np.array([0, 1000, -1000, 32767, -32768], dtype=np.int32)
    pcm = np.frombuffer(_audio_payload(integer), dtype=np.int16)
    assert pcm.tolist() == [0, 1000, -1000, 32767, -32768]

    bad = np.array([np.nan, np.inf, -np.inf, 0.5], dtype=np.float32)
    safe = np.frombuffer(_audio_payload(bad), dtype=np.int16)
    assert safe.tolist()[:3] == [0, 0, 0]
    assert int(safe[3]) > 16000
