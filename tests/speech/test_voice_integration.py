"""End-to-end integration of session manager + adapters + half-duplex.

These tests assemble the real classes from Steps 3-6 and drive them through a
complete wake -> capture -> STT -> answer -> TTS -> cooldown -> armed cycle.
Every external edge (device, detector model, STT, TTS) is faked, so nothing
opens a microphone and nothing touches the network.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from openjarvis.speech._voice_pipeline import (
    GuardedMicrophoneCapture,
    HalfDuplexController,
    VoicePipelineStt,
    VoicePipelineTts,
)
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_word import DetectionResult


class FakeClock:
    def __init__(self) -> None:
        self.now = 50.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeSleeper:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.total = 0.0

    def __call__(self, seconds: float) -> None:
        self.total += seconds
        self.clock.advance(seconds)


class FakeStream:
    def __init__(self, *, frames: int = 3):
        self.opened = 0
        self.closed = 0
        self.reads = 0
        self.frames = frames
        self.guard_probe = None
        self.held_at_close: list[bool] = []

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        if self.guard_probe is not None:
            self.held_at_close.append(self.guard_probe())
        return None

    def read(self, chunk: int):
        self.reads += 1
        return bytes(chunk * 2), False


class FakeSttBackend:
    def __init__(self, text: str = "turn on the lights") -> None:
        self.text = text
        self.received: list[bytes] = []

    def transcribe(self, audio, *, format="wav", language=None):  # noqa: A002
        self.received.append(audio)
        return SimpleNamespace(text=self.text)


class FakeTtsBackend:
    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.audio = b"RIFFreply"

    def synthesize(self, text: str) -> bytes:
        self.spoken.append(text)
        return self.audio


class FakeDetector:
    def __init__(self, detected: bool = True) -> None:
        self.detected = detected

    def process(self, frame):
        return DetectionResult(detected=self.detected, score=0.9, threshold=0.5)


@pytest.fixture(autouse=True)
def _guard():
    # Resolved live: another suite reloads ``_audio_device``, which rebinds its
    # singleton, so an import-time binding would be the wrong object.
    from openjarvis.speech import _audio_device

    guard = _audio_device.AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


def _install_device(monkeypatch, stream):
    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(
            RawInputStream=lambda **kwargs: stream,
            default=SimpleNamespace(device=[1, 2]),
            query_devices=lambda index=None, kind=None: {
                "name": "Fake Mic",
                "max_input_channels": 2,
                "default_samplerate": 44100.0,
                "index": 1,
            },
            check_input_settings=lambda **kwargs: None,
        ),
    )

    class _Manager:
        def describe(self):
            return SimpleNamespace(resolved=True, error="")

    return _Manager()


def _build(monkeypatch, *, text="turn on the lights", detected=True):
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    stream = FakeStream()
    manager_describe = _install_device(monkeypatch, stream)

    half_duplex = HalfDuplexController(tail_seconds=0.3, clock=clock)
    capture = GuardedMicrophoneCapture(
        half_duplex=half_duplex, device_manager=manager_describe
    )

    stt_backend = FakeSttBackend(text)
    tts_backend = FakeTtsBackend()
    played: list[bytes] = []

    manager = VoiceSessionManager(
        detector=FakeDetector(detected),
        audio_input=_CapturingAdapter(capture),
        stt=VoicePipelineStt(stt_backend),
        tts=VoicePipelineTts(
            tts_backend, half_duplex=half_duplex, player=played.append
        ),
        respond=lambda t: f"ok: {t}",
        config=VoiceSessionConfig(max_capture_seconds=2.0, cooldown_seconds=0.1),
        clock=clock,
        sleeper=sleeper,
    )

    return SimpleNamespace(
        manager=manager,
        stream=stream,
        clock=clock,
        sleeper=sleeper,
        half_duplex=half_duplex,
        stt_backend=stt_backend,
        tts_backend=tts_backend,
        played=played,
    )


class _CapturingAdapter:
    """Bridges the manager's ``capture(max_seconds=...)`` to the guard adapter."""

    def __init__(self, capture: GuardedMicrophoneCapture) -> None:
        self._capture = capture
        self._should_continue = None

    def bind(self, predicate) -> None:
        self._should_continue = predicate

    def capture(self, *, max_seconds: float) -> bytes:
        return self._capture.capture(
            max_seconds=max_seconds, should_continue=self._should_continue
        )


# ---------------------------------------------------------------------------
# Full cycle
# ---------------------------------------------------------------------------


def test_full_wake_to_speech_cycle(monkeypatch, _guard) -> None:
    ctx = _build(monkeypatch)
    token = ctx.manager.arm()

    result = ctx.manager.offer_frame(b"\x00" * 2560, token=token)
    assert result is not None and result.detected

    reply = ctx.manager.run_turn(token=token)

    assert reply == "ok: turn on the lights"
    assert ctx.stream.opened == 1
    assert ctx.stream.closed == 1
    assert ctx.stream.held_at_close == []  # no probe wired here
    assert _guard.is_held is False
    assert ctx.stt_backend.received
    assert ctx.tts_backend.spoken == ["ok: turn on the lights"]
    assert ctx.played == [b"RIFFreply"]
    assert ctx.manager.state is WakeState.ARMED


def test_microphone_is_released_before_tts(monkeypatch, _guard) -> None:
    """Ownership must be free when playback begins, or half-duplex is a lie."""
    ctx = _build(monkeypatch)
    token = ctx.manager.arm()

    observed = {}
    original_speak = ctx.tts_backend.synthesize

    def spy_synthesize(text):
        observed["guard_held"] = _guard.is_held
        return original_speak(text)

    ctx.tts_backend.synthesize = spy_synthesize

    ctx.manager.run_turn(token=token)

    assert observed["guard_held"] is False


def test_capture_is_refused_while_speaking(monkeypatch, _guard) -> None:
    """A capture attempted during playback must not open a stream."""
    ctx = _build(monkeypatch)

    ctx.half_duplex.begin_speaking()
    try:
        with pytest.raises(Exception):
            ctx.manager._audio.capture(max_seconds=1.0)
    finally:
        ctx.half_duplex.end_speaking()

    assert ctx.stream.opened == 0
    assert _guard.is_held is False


def test_capture_is_allowed_immediately_after_completed_playback(
    monkeypatch, _guard
) -> None:
    """Regression: a finished utterance must not block the next capture.

    Playback is synchronous, so when ``speak`` returns the audio has ended and
    its reverberation is already behind us. Starting a fresh tail *after* the
    sound stopped made the very next capture fail with ``PlaybackInProgress``
    -- the real-device failure where "Yes?" was spoken and the turn died.
    """
    ctx = _build(monkeypatch)
    token = ctx.manager.arm()

    ctx.manager.run_turn(token=token)

    assert ctx.half_duplex.is_speaking is False
    assert ctx.half_duplex.may_capture() is True, (
        "a completed confirmation left the interlock in tail; "
        "the next capture would be refused"
    )

    # A second turn starts immediately: no clock advance, no extra sleep.
    reply = ctx.manager.run_turn(token=token)
    assert reply
    assert ctx.stream.opened == 2
    assert _guard.is_held is False


def test_capture_waits_for_a_tail_whose_end_was_not_observed(
    monkeypatch, _guard
) -> None:
    """The tail guarantee is preserved for playback of unknown duration.

    An asynchronous player (or any caller that ends speech without knowing
    when the audio stopped) still gets the tail, because reverberation may
    still be in the air.
    """
    ctx = _build(monkeypatch)

    ctx.half_duplex.begin_speaking()
    ctx.half_duplex.end_speaking()  # completed defaults to False

    assert ctx.half_duplex.may_capture() is False

    ctx.clock.advance(0.4)  # past the 0.3s tail
    assert ctx.half_duplex.may_capture() is True


def test_quiet_detector_never_starts_capture(monkeypatch) -> None:
    ctx = _build(monkeypatch, detected=False)
    token = ctx.manager.arm()

    assert ctx.manager.offer_frame(b"\x00" * 2560, token=token) is None
    assert ctx.stream.opened == 0


def test_disarm_between_wake_and_turn_blocks_capture(monkeypatch) -> None:
    ctx = _build(monkeypatch)
    token = ctx.manager.arm()
    ctx.manager.offer_frame(b"\x00" * 2560, token=token)

    ctx.manager.disarm()

    with pytest.raises(Exception):
        ctx.manager.run_turn(token=token)
    assert ctx.stream.opened == 0


def test_repeated_cycles_leak_nothing(monkeypatch, _guard) -> None:
    import threading

    ctx = _build(monkeypatch)
    token = ctx.manager.arm()
    before_threads = threading.active_count()

    for _ in range(5):
        ctx.manager.run_turn(token=token)
        ctx.clock.advance(0.5)

    assert ctx.stream.opened == 5
    assert ctx.stream.closed == 5
    assert _guard.is_held is False
    assert threading.active_count() == before_threads


def test_tts_failure_leaves_device_usable(monkeypatch, _guard) -> None:
    ctx = _build(monkeypatch)
    token = ctx.manager.arm()

    def boom(text):
        raise RuntimeError("speaker exploded")

    ctx.tts_backend.synthesize = boom

    with pytest.raises(RuntimeError):
        ctx.manager.run_turn(token=token)

    assert ctx.manager.state is WakeState.ERROR
    assert _guard.is_held is False
    assert ctx.half_duplex.is_speaking is False


def test_no_arbitrary_execution_from_wake(monkeypatch) -> None:
    """A wake must only run the injected respond callable, nothing else."""
    ctx = _build(monkeypatch)
    token = ctx.manager.arm()
    ctx.manager.offer_frame(b"\x00" * 2560, token=token)

    # offer_frame alone must not capture, transcribe, or speak.
    assert ctx.stream.opened == 0
    assert ctx.stt_backend.received == []
    assert ctx.tts_backend.spoken == []
