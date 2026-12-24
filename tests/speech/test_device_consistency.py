"""P3 regressions: device identity survives into command capture.

Three separate defects are pinned here, all of them "the format we validated is
not the format we opened":

1. Capture ignored the resolved device and always opened the host default, so a
   user who configured ``speech.input_device`` could hear a confirmation from
   one microphone and be recorded on another.
2. The device manager validated 16 kHz but did not record which rate actually
   passed, so capture re-asserted the target and failed at open time on hosts
   that only accept their native 44.1/48 kHz.
3. There was no path to feed a genuinely supported device format downstream, so
   the only options were "refuse" (unusable on many machines) or "silently use a
   different microphone" (worse).

No test opens a device: ``sounddevice`` is replaced through ``sys.modules`` with
a fake that records every open. Nothing here listens for a wake word.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from openjarvis.speech import _audio_device, _voice_pipeline
from openjarvis.speech._voice_pipeline import GuardedMicrophoneCapture

TARGET_RATE = 16000
TARGET_CHANNELS = 1


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class RecordingStream:
    """``sd.RawInputStream`` fake: records the kwargs and serves silence."""

    def __init__(self) -> None:
        self.opened_with: list[dict] = []
        self.reads = 0
        self.frames_per_read: int | None = None

    def __call__(self, **kwargs):
        self.opened_with.append(dict(kwargs))
        self.frames_per_read = kwargs.get("blocksize")
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def read(self, chunk: int):
        self.reads += 1
        channels = self.opened_with[-1]["channels"]
        return bytes(chunk * 2 * channels), False


@pytest.fixture(autouse=True)
def _guard():
    guard = _audio_device.AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


def _install_sounddevice(monkeypatch, stream: RecordingStream) -> None:
    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(
            RawInputStream=stream,
            default=SimpleNamespace(device=[1, 2]),
            query_devices=lambda index=None, kind=None: {
                "name": "Fake Mic",
                "max_input_channels": 2,
                "default_samplerate": 48000.0,
                "index": 1,
            },
            check_input_settings=lambda **kwargs: None,
        ),
    )


class StubManager:
    """Duck-typed device manager returning a chosen :class:`AudioDeviceInfo`."""

    def __init__(self, info) -> None:
        self.info = info
        self.describe_calls = 0

    def describe(self):
        self.describe_calls += 1
        return self.info


def _info(*, rate, channels, index=1):
    return _audio_device.AudioDeviceInfo(
        index=index,
        name="Fake Mic",
        default_samplerate=48000.0,
        max_input_channels=2,
        supports_target_format=True,
        resolved=True,
        resolved_sample_rate=float(rate),
        resolved_channels=channels,
    )


# ---------------------------------------------------------------------------
# 1) The device index reaches the stream
# ---------------------------------------------------------------------------


def test_capture_opens_the_configured_device_not_the_host_default(monkeypatch):
    stream = RecordingStream()
    _install_sounddevice(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=StubManager(_info(rate=48000, channels=1)),
        device=7,
        stop_on_silence=False,
    )

    capture.capture(max_seconds=0.04)

    assert stream.opened_with, "no stream was opened"
    assert stream.opened_with[0]["device"] == 7, (
        "capture fell back to the host default microphone"
    )


def test_explicit_device_none_still_means_host_default(monkeypatch):
    """``None`` is a real choice, not a missing value: keep passing ``None``."""
    stream = RecordingStream()
    _install_sounddevice(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=StubManager(_info(rate=48000, channels=1)),
        stop_on_silence=False,
    )

    capture.capture(max_seconds=0.04)

    assert stream.opened_with[0]["device"] is None


def test_the_listener_opens_the_configured_device(monkeypatch):
    """The other consumer of the resolved device: wake listening.

    Capture and listening must agree on the device, or the wake word is heard
    by one microphone and the command recorded by another.
    """
    from openjarvis.speech._wake_listener import WakeListener

    opened: list[dict] = []

    class Closing:
        def __init__(self, **kwargs):
            opened.append(dict(kwargs))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def read(self, n):
            raise StopIteration("one frame is enough")

    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=lambda **kwargs: Closing(**kwargs)),
    )

    class Detector:
        frame_bytes = 2560

        def load(self):
            pass

        def process(self, frame):
            from openjarvis.speech._wake_word import DetectionResult

            return DetectionResult(detected=False, score=0.0, threshold=0.5)

        def reset(self):
            pass

        def close(self):
            pass

    listener = WakeListener(Detector(), device=7)

    with pytest.raises(Exception):
        # The fake stream ends after one read; the point is the open kwargs.
        listener.listen_until_detection(should_continue=lambda: True)

    assert opened and opened[0]["device"] == 7
    assert opened[0]["samplerate"] == TARGET_RATE, (
        "openWakeWord's frame contract is fixed at 16 kHz"
    )


def test_the_listener_opens_the_validated_format_and_keeps_16k_frames(monkeypatch):
    """A host that only accepts its native rate still yields exact 16k frames."""
    from openjarvis.speech._wake_listener import WakeListener
    from openjarvis.speech._wake_word import DetectionResult

    stream = RecordingStream()
    _install_sounddevice(monkeypatch, stream)
    seen: list[int] = []

    class Detector:
        frame_bytes = 2560

        def load(self):
            pass

        def reset(self):
            pass

        def close(self):
            pass

        def process(self, frame):
            seen.append(len(frame))
            return DetectionResult(detected=bool(seen), score=0.9, threshold=0.5)

    listener = WakeListener(
        Detector(),
        device_manager=StubManager(_info(rate=48000, channels=2)),
        device=7,
    )
    result = listener.listen_until_detection(should_continue=lambda: True)

    assert result is not None
    assert stream.opened_with[0]["samplerate"] == 48000.0
    assert stream.opened_with[0]["channels"] == 2
    assert stream.opened_with[0]["blocksize"] == 3840  # 1280 samples at 48 kHz
    assert seen == [2560], "the detector saw a non-16 kHz-mono frame"
    assert listener.frames_scored == 1


def test_an_unavailable_listener_device_is_reported_not_opened(monkeypatch):
    from openjarvis.speech._wake_listener import ListenerUnavailable, WakeListener

    opened = []

    class FakeRawInputStream:
        def __init__(self, **kwargs):
            opened.append(kwargs)

    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=FakeRawInputStream),
    )

    class Detector:
        frame_bytes = 2560

        def load(self):
            pass

        def reset(self):
            pass

    manager = StubManager(
        SimpleNamespace(resolved=False, error="unplugged")
    )
    listener = WakeListener(Detector(), device_manager=manager)

    with pytest.raises(ListenerUnavailable, match="unplugged"):
        listener.listen_until_detection(should_continue=lambda: True)
    assert opened == []


# ---------------------------------------------------------------------------
# 2) The validated format is what gets opened
# ---------------------------------------------------------------------------


def test_capture_opens_at_the_resolved_rate_not_the_target(monkeypatch):
    """The 16 kHz validation mismatch: PortAudio accepted 48 kHz, so open 48."""
    stream = RecordingStream()
    _install_sounddevice(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=StubManager(_info(rate=48000, channels=1)),
        stop_on_silence=False,
    )

    capture.capture(max_seconds=0.04)

    kwargs = stream.opened_with[0]
    assert kwargs["samplerate"] == 48000.0, (
        "capture re-asserted 16 kHz instead of the rate that validated"
    )
    assert kwargs["channels"] == 1
    assert kwargs["dtype"] == "int16"


def test_capture_opens_16k_when_the_device_actually_supports_it(monkeypatch):
    stream = RecordingStream()
    _install_sounddevice(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=StubManager(_info(rate=TARGET_RATE, channels=1)),
        stop_on_silence=False,
    )

    capture.capture(max_seconds=0.04)

    assert stream.opened_with[0]["samplerate"] == TARGET_RATE


def test_capture_opens_with_the_resolved_channel_count(monkeypatch):
    stream = RecordingStream()
    _install_sounddevice(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=StubManager(_info(rate=48000, channels=2)),
        stop_on_silence=False,
    )

    capture.capture(max_seconds=0.04)

    assert stream.opened_with[0]["channels"] == 2


def test_an_older_duck_typed_manager_still_opens_the_target_format(monkeypatch):
    """A manager that reports only ``resolved`` must not crash capture."""
    stream = RecordingStream()
    _install_sounddevice(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=StubManager(SimpleNamespace(resolved=True, error="")),
        stop_on_silence=False,
    )

    capture.capture(max_seconds=0.04)

    assert stream.opened_with[0]["samplerate"] == TARGET_RATE
    assert stream.opened_with[0]["channels"] == 1


# ---------------------------------------------------------------------------
# 3) Downstream still receives one canonical format
# ---------------------------------------------------------------------------


def test_non_16k_capture_is_resampled_to_16k_mono(monkeypatch):
    """STT must never see the device's native rate, whatever it is."""
    import io
    import wave

    stream = RecordingStream()
    _install_sounddevice(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=StubManager(_info(rate=48000, channels=2)),
        stop_on_silence=False,
    )

    wav = capture.capture(max_seconds=0.04)

    with wave.open(io.BytesIO(wav), "rb") as wf:
        assert wf.getframerate() == TARGET_RATE
        assert wf.getnchannels() == TARGET_CHANNELS


def test_native_rate_capture_keeps_the_duration(monkeypatch):
    """Resampling must preserve length, or silence timing drifts."""
    import io
    import wave

    stream = RecordingStream()
    _install_sounddevice(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        device_manager=StubManager(_info(rate=48000, channels=1)),
        stop_on_silence=False,
    )

    wav = capture.capture(max_seconds=0.04)  # 640 output samples per chunk

    with wave.open(io.BytesIO(wav), "rb") as wf:
        samples = wf.getnframes()

    assert stream.reads, "nothing was read"
    expected = stream.reads * _voice_pipeline._CAPTURE_CHUNK
    # One sample of rounding per read is acceptable; a whole chunk is not.
    assert abs(samples - expected) <= stream.reads * 2


def test_the_resampler_downmixes_stereo_to_mono():
    import numpy as np

    left = np.full(8, 1000, dtype=np.int16)
    right = np.full(8, 3000, dtype=np.int16)
    stereo = np.column_stack([left, right]).astype(np.int16).tobytes()

    mono = _voice_pipeline._to_pipeline_format(stereo, 16000, 2, 16000)
    values = np.frombuffer(mono, dtype=np.int16)

    assert len(values) == 8
    assert set(values.tolist()) == {2000}


def test_the_resampler_does_not_clip_loud_audio():
    import numpy as np

    loud = np.full(4, 32767, dtype=np.int16).tobytes()
    out = _voice_pipeline._to_pipeline_format(loud, 8000, 1, 16000)

    values = np.frombuffer(out, dtype=np.int16)
    assert len(values) == 8
    assert values.max() == 32767


def test_downsampling_suppresses_aliases_above_the_new_nyquist():
    """48 kHz -> 16 kHz must low-pass first, not fold ultrasound into speech.

    A 12 kHz tone is above the 8 kHz Nyquist of the target rate, so plain
    linear interpolation aliases it to a 4 kHz whistle inside the speech band.
    The anti-aliased path attenuates it almost completely.
    """
    import numpy as np

    rate = 48000
    t = np.arange(rate, dtype=np.float64) / rate  # one second
    tone = np.rint(8000 * np.sin(2 * np.pi * 12000 * t)).astype(np.int16)

    out = _voice_pipeline._to_pipeline_format(tone.tobytes(), rate, 1, 16000)
    samples = np.frombuffer(out, dtype=np.int16).astype(np.float32)
    rms = float(np.sqrt(np.mean(samples * samples)))

    assert len(samples) == 16000
    # The source tone has an RMS of ~5657; linear interpolation keeps most of
    # that energy after folding it to 4 kHz.
    assert rms < 100.0


def test_downsampling_keeps_a_speech_band_tone():
    import numpy as np

    rate = 48000
    t = np.arange(rate, dtype=np.float64) / rate
    tone = np.rint(8000 * np.sin(2 * np.pi * 1000 * t)).astype(np.int16)

    out = _voice_pipeline._to_pipeline_format(tone.tobytes(), rate, 1, 16000)
    samples = np.frombuffer(out, dtype=np.int16).astype(np.float32)

    assert len(samples) == 16000
    assert 5000.0 < float(np.sqrt(np.mean(samples * samples))) < 6200.0


# ---------------------------------------------------------------------------
# 4) The device manager records what actually validated
# ---------------------------------------------------------------------------


class _PortAudio:
    def __init__(self, reject_rates=(), channels=2):
        self.reject_rates = set(reject_rates)
        self.checked: list[int] = []
        self._channels = channels

    def query_devices(self, index=None, kind=None):
        if kind == "input":
            return {
                "name": "Test Microphone",
                "max_input_channels": self._channels,
                "default_samplerate": 48000.0,
                "index": 1,
            }
        return {
            "name": "Test Microphone",
            "max_input_channels": self._channels,
            "default_samplerate": 48000.0,
        }

    def check_input_settings(self, *, device, channels, dtype, samplerate):
        self.checked.append(samplerate)
        if samplerate in self.reject_rates:
            raise RuntimeError(f"Invalid sample rate {samplerate}")
        if channels > self._channels:
            raise RuntimeError("Invalid number of channels")

    def RawInputStream(self, **kwargs):  # noqa: N802 - mirrors the real API
        raise AssertionError("describe/validate must not open a stream")


def test_describe_records_the_native_rate_it_fell_back_to(monkeypatch):
    fake = _PortAudio(reject_rates={16000})
    monkeypatch.setitem(sys.modules, "sounddevice", fake)

    info = _audio_device.AudioDeviceManager().describe()

    assert info.resolved is True
    assert info.resolved_sample_rate == 48000.0, (
        "the accepted rate was validated but not recorded"
    )
    assert info.capture_sample_rate == 48000.0


def test_describe_records_16k_when_the_device_accepts_it(monkeypatch):
    fake = _PortAudio()
    monkeypatch.setitem(sys.modules, "sounddevice", fake)

    info = _audio_device.AudioDeviceManager().describe()

    assert info.resolved_sample_rate == 16000.0
    assert info.capture_sample_rate == 16000.0


def test_validate_format_records_the_named_format_not_the_fallback(monkeypatch):
    """Validating an explicit rate must report *that* rate, not describe's."""
    fake = _PortAudio(reject_rates={16000})
    monkeypatch.setitem(sys.modules, "sounddevice", fake)

    info = _audio_device.AudioDeviceManager().validate_format(sample_rate=48000)

    assert info.supports_target_format is True
    assert info.resolved_sample_rate == 48000.0


def test_validate_format_failure_clears_the_recorded_format(monkeypatch):
    fake = _PortAudio(reject_rates={16000})
    monkeypatch.setitem(sys.modules, "sounddevice", fake)

    info = _audio_device.AudioDeviceManager().validate_format(sample_rate=16000)

    assert info.supports_target_format is False
    assert info.resolved_sample_rate is None, (
        "a rejected format must not leave a rate that capture would open"
    )
    assert "16000" in info.error


def test_unresolved_device_still_reports_the_target_fallback():
    info = _audio_device.AudioDeviceInfo(
        index=None,
        name="",
        default_samplerate=None,
        max_input_channels=0,
        supports_target_format=False,
        resolved=False,
        error="no device",
    )

    # One shape for callers: a claim that is clearly the target, not a guess.
    assert info.capture_sample_rate == float(TARGET_RATE)
    assert info.capture_channels == TARGET_CHANNELS
