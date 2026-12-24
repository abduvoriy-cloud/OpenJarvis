"""OJ-P15-M01: microphone busy/unavailable hardening (simulated hardware).

Every device edge in this file is fake: no stream is opened on a real device.
Pinned behaviours:

* transient PortAudio busy/unavailable errors are retried a bounded number of
  times with backoff by push-to-talk capture, wake capture and the wake
  listener; non-transient errors (bad device/format) fail on the first attempt;
* a wake listener with no explicit manager still validates/falls back to the
  host-accepted format when the real sounddevice API is present;
* the supervisor classifies busy PortAudio opens as transient;
* the assistant loop retries a transient listener failure a bounded number of
  times without re-arming, then applies the existing DEGRADED + disarm policy.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from openjarvis.speech import _audio_device
from openjarvis.speech._assistant_loop import AssistantLoop
from openjarvis.speech._audio_device import (
    REASON_HELD,
    REASON_UNAVAILABLE,
    AudioDeviceInfo,
    AudioDeviceUnavailable,
    is_transient_audio_open_error,
    open_raw_input_stream,
)
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_listener import (
    ListenerUnavailable,
    WakeListener,
    is_transient_listener_error,
)
from openjarvis.speech._wake_supervisor import (
    PERMANENT,
    TRANSIENT,
    SupervisorConfig,
    WakeSupervisor,
    _classify,
)
from openjarvis.speech._wake_word import DetectionResult
from openjarvis.speech.voice_io import record_until_silence_detailed


class PortAudioError(Exception):
    """Mirrors sounddevice.PortAudioError by class name and message text."""


@pytest.fixture(autouse=True)
def _guard():
    guard = _audio_device.AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


class _Stream:
    def __init__(self, frames):
        self._frames = iter(frames)
        self.reads = 0
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.closed = True
        return None

    def read(self, n):
        self.reads += 1
        try:
            return next(self._frames), False
        except StopIteration:
            return bytes(int(n) * 2), False


class _Detector:
    frame_bytes = 2560

    def load(self):
        pass

    def reset(self):
        pass

    def close(self):
        pass

    def process(self, frame):
        return DetectionResult(detected=True, score=0.9, threshold=0.5)


def _busy_stream_factory(failures: int, frames):
    opened: list[dict] = []

    def factory(**kwargs):
        opened.append(dict(kwargs))
        if len(opened) <= failures:
            raise PortAudioError(
                "Error opening RawInputStream: Device unavailable"
            )
        return _Stream(frames)

    return opened, factory


# ---------------------------------------------------------------------------
# Shared helper / classification
# ---------------------------------------------------------------------------


def test_transient_audio_error_classifier():
    assert is_transient_audio_open_error(
        PortAudioError("Error opening InputStream: Device unavailable")
    )
    assert is_transient_audio_open_error(
        PortAudioError("Unanticipated host error: device busy")
    )
    assert is_transient_audio_open_error(OSError("resource busy"))
    assert not is_transient_audio_open_error(
        PortAudioError("Invalid input device")
    )
    # Guard contention fails fast by design; only REASON_UNAVAILABLE retries.
    assert not is_transient_audio_open_error(
        AudioDeviceUnavailable(REASON_HELD, "held by wake-word")
    )
    assert is_transient_audio_open_error(
        AudioDeviceUnavailable(REASON_UNAVAILABLE, "unplugged")
    )
    assert is_transient_listener_error("microphone unavailable: device busy")
    assert is_transient_listener_error("microphone is in use by 'wake-word'")
    assert not is_transient_listener_error("detector model missing")
    assert not is_transient_listener_error("detector reset failed")
    busy = PortAudioError("Error opening device: Device unavailable")
    assert _classify(busy) == TRANSIENT
    assert _classify(PortAudioError("Invalid input device")) == PERMANENT


def test_open_helper_retries_bounded_and_honours_backoff():
    calls = {"n": 0}

    def raws(**kwargs):
        calls["n"] += 1
        raise PortAudioError("Error opening device: Already in use")

    delays: list[float] = []
    with pytest.raises(PortAudioError):
        open_raw_input_stream(
            SimpleNamespace(RawInputStream=raws),
            attempts=4,
            base_delay=0.1,
            max_delay=0.25,
            sleeper=delays.append,
            samplerate=16000,
        )
    assert calls["n"] == 4
    assert delays == [0.1, 0.2, 0.25]


# ---------------------------------------------------------------------------
# Push-to-talk capture (voice_io)
# ---------------------------------------------------------------------------


def test_push_to_talk_retries_busy_then_records(monkeypatch):
    opened, factory = _busy_stream_factory(2, [bytes(2048)] * 30)
    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=factory),
    )
    delays: list[float] = []
    monkeypatch.setattr(_audio_device.time, "sleep", delays.append)

    result = record_until_silence_detailed(
        sample_rate=1024,
        startup_silence_seconds=1,
        max_seconds=5,
    )

    assert len(opened) == 3
    assert delays == [0.15, 0.3]
    assert result.audio.startswith(b"RIFF")
    # Guard is free after the capture, including across retries.
    assert _audio_device.microphone_guard.owner is None


def test_push_to_talk_does_not_retry_a_permanent_device_error(monkeypatch):
    opened: list[dict] = []

    def factory(**kwargs):
        opened.append(kwargs)
        raise PortAudioError("Invalid input device")

    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=factory),
    )
    delays: list[float] = []
    monkeypatch.setattr(_audio_device.time, "sleep", delays.append)

    with pytest.raises(PortAudioError):
        record_until_silence_detailed(sample_rate=1024, max_seconds=1)

    assert len(opened) == 1
    assert delays == []
    assert _audio_device.microphone_guard.owner is None


# ---------------------------------------------------------------------------
# Wake command capture (GuardedMicrophoneCapture)
# ---------------------------------------------------------------------------


def test_wake_capture_retries_busy_open(monkeypatch):
    from openjarvis.speech._voice_pipeline import GuardedMicrophoneCapture

    opened, factory = _busy_stream_factory(1, [bytes(2048)] * 20)
    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=factory),
    )
    delays: list[float] = []
    monkeypatch.setattr(_audio_device.time, "sleep", delays.append)

    class Manager:
        def describe(self):
            return AudioDeviceInfo(
                index=0,
                name="Fake Mic",
                default_samplerate=16000.0,
                max_input_channels=1,
                supports_target_format=True,
                resolved=True,
                resolved_sample_rate=16000.0,
                resolved_channels=1,
            )

    capture = GuardedMicrophoneCapture(
        device_manager=Manager(), stop_on_silence=False
    )
    audio = capture.capture(max_seconds=0.1)

    assert len(opened) == 2
    assert delays == [0.15]
    assert audio.startswith(b"RIFF")
    assert _audio_device.microphone_guard.owner is None


# ---------------------------------------------------------------------------
# Wake listener
# ---------------------------------------------------------------------------


def test_wake_listener_implicitly_validates_format_and_retries_busy(monkeypatch):
    frame = bytes(2560)
    opened, factory = _busy_stream_factory(1, [frame])
    queries: list[object] = []

    def query_devices(index=None, kind=None):
        queries.append(index if index is not None else kind)
        return {
            "name": "Fake Mic",
            "max_input_channels": 1,
            "default_samplerate": 48000.0,
            "index": 1,
        }

    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(
            RawInputStream=factory,
            default=SimpleNamespace(device=[1, 2]),
            query_devices=query_devices,
            check_input_settings=lambda **kwargs: None,
        ),
    )
    delays: list[float] = []
    listener = WakeListener(_Detector(), sleeper=delays.append)

    result = listener.listen_until_detection(should_continue=lambda: True)

    assert result is not None
    assert listener.frames_scored == 1
    assert len(opened) == 2
    assert delays == [0.15]
    assert opened[-1]["samplerate"] == 16000.0
    assert queries, "the implicit device manager did not inspect the host device"
    assert _audio_device.microphone_guard.owner is None


def test_wake_listener_busy_exhaustion_is_bounded(monkeypatch):
    opened: list[dict] = []

    def factory(**kwargs):
        opened.append(kwargs)
        raise PortAudioError("Error opening device: Device unavailable")

    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=factory),
    )
    delays: list[float] = []
    listener = WakeListener(
        _Detector(),
        open_attempts=2,
        open_backoff_seconds=0.05,
        sleeper=delays.append,
    )

    with pytest.raises(ListenerUnavailable) as excinfo:
        listener.listen_until_detection(should_continue=lambda: True)

    assert len(opened) == 2
    assert delays == [0.05]
    assert "PortAudioError" in excinfo.value.reason
    assert _audio_device.microphone_guard.owner is None


# ---------------------------------------------------------------------------
# Assistant loop bounded retry before DEGRADED
# ---------------------------------------------------------------------------


class _CountingListener:
    def __init__(self, failures: int) -> None:
        self.remaining_failures = failures
        self.calls = 0
        self.closed = 0
        self.audio_gaps = 0

    def prepare(self) -> None:
        pass

    def listen_until_detection(self, *, should_continue, on_frame=None):
        if not should_continue():
            return None
        self.calls += 1
        if self.remaining_failures > 0:
            self.remaining_failures -= 1
            raise ListenerUnavailable(
                "microphone unavailable: device busy (detail secret)"
            )
        return None

    def close(self) -> None:
        self.closed += 1


def _build_loop(listener, *, attempts: int, sleeps: list[float]):
    manager = VoiceSessionManager(
        detector=SimpleNamespace(process=lambda frame: None),
        audio_input=None,
        stt=None,
        tts=None,
        respond=lambda text: "",
        config=VoiceSessionConfig(cooldown_seconds=0.0),
        sleeper=lambda seconds: None,
    )
    supervisor = WakeSupervisor(
        manager=manager,
        config=SupervisorConfig(
            max_attempts_per_turn=2, max_consecutive_failures=3
        ),
        sleeper=lambda seconds: None,
    )
    events: list[tuple[str, str]] = []
    loop = AssistantLoop(
        manager=manager,
        listener=listener,
        supervisor=supervisor,
        confirm="",
        on_event=lambda kind, message: events.append((kind, message)),
        sleeper=sleeps.append,
        listener_retry_attempts=attempts,
        listener_retry_backoff_seconds=0.25,
    )
    return loop, manager, events


def test_assistant_loop_retries_busy_listener_then_recovers():
    listener = _CountingListener(failures=2)
    sleeps: list[float] = []
    loop, manager, events = _build_loop(listener, attempts=3, sleeps=sleeps)
    loop.arm()

    stats = loop.run()

    assert listener.calls == 3
    assert sleeps == [0.25, 0.5]
    assert stats.failures == 0
    assert manager.state is WakeState.ARMED
    assert not any(kind in {"failed", "degraded"} for kind, _ in events)


def test_assistant_loop_busy_exhaustion_still_degrades_without_rearm():
    listener = _CountingListener(failures=99)
    sleeps: list[float] = []
    loop, manager, events = _build_loop(listener, attempts=2, sleeps=sleeps)
    loop.arm()

    stats = loop.run()

    assert listener.calls == 2
    assert sleeps == [0.25]
    assert stats.failures == 0
    assert manager.state is WakeState.DISARMED
    kinds = [kind for kind, _ in events]
    assert kinds.index("degraded") < kinds.index("stopped")
    assert stats.last_error.startswith("microphone unavailable")
