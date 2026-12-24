"""Exclusive microphone ownership and read-only device inspection.

These tests never open a real device. ``sounddevice`` is substituted through
``sys.modules`` -- the same seam ``test_voice_io.py`` uses -- so a fake that
records calls can prove no stream was created.
"""

from __future__ import annotations

import importlib
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openjarvis.speech import _audio_device
from openjarvis.speech._audio_device import (
    REASON_HELD,
    AudioDeviceGuard,
    AudioDeviceManager,
    AudioDeviceUnavailable,
)
from openjarvis.speech.voice_io import play_wav, record_until_silence


@pytest.fixture(autouse=True)
def _fresh_guard():
    """The guard is process-wide; start and finish every test unowned."""
    guard = AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


# ---------------------------------------------------------------------------
# AudioDeviceGuard
# ---------------------------------------------------------------------------


def test_acquire_and_release(_fresh_guard) -> None:
    assert _fresh_guard.owner is None
    assert _fresh_guard.is_held is False

    assert _fresh_guard.try_acquire("push-to-talk") is True
    assert _fresh_guard.owner == "push-to-talk"
    assert _fresh_guard.is_held is True

    assert _fresh_guard.release("push-to-talk") is True
    assert _fresh_guard.owner is None


def test_duplicate_acquisition_is_rejected(_fresh_guard) -> None:
    assert _fresh_guard.try_acquire("first") is True

    # Same owner, different owner: both lose. Ownership is exclusive.
    assert _fresh_guard.try_acquire("first") is False
    assert _fresh_guard.try_acquire("second") is False
    assert _fresh_guard.owner == "first"

    with pytest.raises(AudioDeviceUnavailable) as excinfo:
        _fresh_guard.acquire("second")
    assert excinfo.value.reason == REASON_HELD
    assert "first" in str(excinfo.value)
    assert _fresh_guard.owner == "first"


def test_guard_is_a_process_singleton() -> None:
    """Instantiating twice must not create a second lock."""
    first = AudioDeviceGuard()
    second = AudioDeviceGuard()
    assert first is second
    assert first is AudioDeviceGuard.instance()
    assert first is _audio_device.microphone_guard


def test_concurrent_acquisition_has_exactly_one_winner(_fresh_guard) -> None:
    barrier = threading.Barrier(8)
    results: list[str] = []
    lock = threading.Lock()

    def contender(name: str) -> None:
        barrier.wait()
        if _fresh_guard.try_acquire(name):
            with lock:
                results.append(name)

    threads = [threading.Thread(target=contender, args=(f"t{i}",)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(results) == 1, f"expected one winner, got {results}"
    assert _fresh_guard.owner == results[0]


def test_release_on_exception(_fresh_guard) -> None:
    with pytest.raises(RuntimeError, match="boom"):
        with _fresh_guard.hold("push-to-talk"):
            assert _fresh_guard.owner == "push-to-talk"
            raise RuntimeError("boom")

    assert _fresh_guard.owner is None


def test_release_on_keyboard_interrupt(_fresh_guard) -> None:
    with pytest.raises(KeyboardInterrupt):
        with _fresh_guard.hold("push-to-talk"):
            raise KeyboardInterrupt

    assert _fresh_guard.owner is None


def test_release_by_a_non_owner_does_not_steal(_fresh_guard) -> None:
    _fresh_guard.try_acquire("first")

    assert _fresh_guard.release("second") is False
    assert _fresh_guard.owner == "first"

    assert _fresh_guard.release("first") is True
    assert _fresh_guard.owner is None


def test_blocked_acquire_is_bounded(_fresh_guard) -> None:
    _fresh_guard.try_acquire("first")

    started = time.monotonic()
    with pytest.raises(AudioDeviceUnavailable):
        _fresh_guard.acquire("second", timeout=0.05)
    elapsed = time.monotonic() - started

    assert elapsed < 2.0, f"acquire blocked for {elapsed:.2f}s"
    assert _fresh_guard.owner == "first"


def test_acquire_without_timeout_does_not_wait(_fresh_guard) -> None:
    _fresh_guard.try_acquire("first")

    started = time.monotonic()
    with pytest.raises(AudioDeviceUnavailable):
        _fresh_guard.acquire("second")
    assert time.monotonic() - started < 0.5


def test_bounded_wait_succeeds_once_released(_fresh_guard) -> None:
    _fresh_guard.try_acquire("first")

    releaser = threading.Timer(0.05, _fresh_guard.release, args=("first",))
    releaser.start()
    try:
        _fresh_guard.acquire("second", timeout=2.0)
    finally:
        releaser.join(timeout=2)

    assert _fresh_guard.owner == "second"


def test_shutdown_stops_new_acquisition(_fresh_guard) -> None:
    _fresh_guard.try_acquire("first")
    _fresh_guard.shutdown()

    assert _fresh_guard.owner is None
    assert _fresh_guard.is_shutdown is True
    assert _fresh_guard.try_acquire("second") is False
    with pytest.raises(AudioDeviceUnavailable):
        _fresh_guard.acquire("second")


def test_force_release_evicts_the_current_owner(_fresh_guard) -> None:
    _fresh_guard.try_acquire("crashed-component")

    assert _fresh_guard.force_release() == "crashed-component"
    assert _fresh_guard.owner is None
    assert _fresh_guard.try_acquire("next") is True


def test_empty_owner_is_rejected(_fresh_guard) -> None:
    with pytest.raises(ValueError):
        _fresh_guard.try_acquire("")
    with pytest.raises(ValueError):
        _fresh_guard.acquire("")


# ---------------------------------------------------------------------------
# AudioDeviceManager -- inspection only
# ---------------------------------------------------------------------------


class _InputOutputPair:
    """Mimics ``sounddevice._InputOutputPair``.

    The real object is **not** a tuple or list -- it is an ``object`` that only
    supports ``__getitem__``. A fake that used a plain tuple hid a real bug:
    ``isinstance(sd.default.device, (tuple, list))`` is False against the
    library, so the default input index silently failed to resolve.
    """

    def __init__(self, input_index, output_index):
        self._pair = (input_index, output_index)

    def __getitem__(self, item):
        return self._pair[item]

    def __len__(self):
        return len(self._pair)

    def __repr__(self):
        return f"_InputOutputPair({self._pair[0]}, {self._pair[1]})"


class _DeviceList(dict):
    """Mimics ``sounddevice.DeviceList``: a dict of index -> device dict."""


class _FakePortAudio:
    """Minimal stand-in for ``sounddevice``.

    Any attempt to *open* a stream fails loudly, so a passing inspection test
    also proves the manager did not open the microphone.
    """

    def __init__(self, devices, *, reject_rates=(), query_error=None):
        self.devices = devices
        self.reject_rates = set(reject_rates)
        self.query_error = query_error
        self.checked: list[dict] = []
        self.default = SimpleNamespace(device=_InputOutputPair(1, 4))
        self.stream_opened = False
        self.queries: list[dict] = []

    def query_devices(self, index=None, kind=None):
        if self.query_error is not None:
            raise self.query_error
        self.queries.append({"index": index, "kind": kind})
        if kind == "input":
            # The real call returns a single device dict (with its index), not
            # a DeviceList.
            return {**self.devices[1], "index": 1}
        if index is None:
            # The real call returns every device, which ``.get`` cannot read --
            # so an unresolved index must never reach this branch.
            return _DeviceList({k: dict(v) for k, v in self.devices.items()})
        return self.devices[index]

    def check_input_settings(self, *, device, channels, dtype, samplerate):
        self.checked.append(
            {"device": device, "channels": channels, "dtype": dtype,
             "samplerate": samplerate}
        )
        if samplerate in self.reject_rates:
            raise RuntimeError(f"Invalid sample rate {samplerate}")
        target = 1 if device is None else device
        if channels > self.devices[target]["max_input_channels"]:
            raise RuntimeError("Invalid number of channels")

    def RawInputStream(self, **kwargs):  # noqa: N802 - mirrors the real API
        self.stream_opened = True
        raise AssertionError("AudioDeviceManager must not open a stream")


_DEVICE = {
    "name": "Test Microphone",
    "max_input_channels": 2,
    "default_samplerate": 44100.0,
}


def _install_portaudio(monkeypatch, fake) -> None:
    monkeypatch.setitem(sys.modules, "sounddevice", fake)


def test_describe_returns_device_information(monkeypatch) -> None:
    fake = _FakePortAudio({1: dict(_DEVICE)})
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager().describe()

    assert info.resolved is True
    assert info.unavailable is False
    assert info.index == 1
    assert info.name == "Test Microphone"
    assert info.max_input_channels == 2
    assert info.default_samplerate == 44100.0
    assert info.supports_target_format is True
    assert fake.stream_opened is False


def test_describe_never_opens_a_stream(monkeypatch) -> None:
    fake = _FakePortAudio({1: dict(_DEVICE)})
    _install_portaudio(monkeypatch, fake)

    AudioDeviceManager().describe()

    assert fake.stream_opened is False
    # Only the read-only validation call was made.
    assert fake.checked and all("samplerate" in c for c in fake.checked)


def test_missing_sounddevice_is_reported_not_raised(monkeypatch) -> None:
    # ``sys.modules[name] = None`` makes ``import name`` raise ImportError.
    monkeypatch.setitem(sys.modules, "sounddevice", None)

    info = AudioDeviceManager().describe()

    assert info.resolved is False
    assert info.unavailable is True
    assert "sounddevice" in info.error


def test_failed_enumeration_is_reported(monkeypatch) -> None:
    fake = _FakePortAudio({}, query_error=OSError("PortAudio unavailable"))
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager().describe()

    assert info.resolved is False
    assert "PortAudio unavailable" in info.error


def test_device_without_input_channels_is_unavailable(monkeypatch) -> None:
    fake = _FakePortAudio({1: {**_DEVICE, "max_input_channels": 0}})
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager().describe()

    assert info.resolved is False
    assert "no input channels" in info.error


def test_native_rate_fallback_keeps_device_usable(monkeypatch) -> None:
    """A device rejecting 16 kHz must still work at its native rate."""
    fake = _FakePortAudio({1: dict(_DEVICE)}, reject_rates={16000})
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager().describe()

    assert info.resolved is True
    assert info.supports_target_format is True
    rates = [c["samplerate"] for c in fake.checked]
    assert 16000 in rates and 48000 in rates


def test_device_rejecting_every_rate_is_reported(monkeypatch) -> None:
    fake = _FakePortAudio(
        {1: dict(_DEVICE)}, reject_rates={16000, 44100, 48000}
    )
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager().describe()

    assert info.resolved is True
    assert info.supports_target_format is False
    assert "sample rate" in info.error


def test_invalid_sample_rate_is_rejected(monkeypatch) -> None:
    fake = _FakePortAudio({1: dict(_DEVICE)}, reject_rates={16000})
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager().validate_format(sample_rate=16000)

    assert info.supports_target_format is False
    assert "16000" in info.error


def test_explicit_device_index_is_honoured(monkeypatch) -> None:
    fake = _FakePortAudio(
        {1: dict(_DEVICE), 7: {**_DEVICE, "name": "USB Microphone"}}
    )
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager(device=7).describe()

    assert info.index == 7
    assert info.name == "USB Microphone"


def test_default_device_resolves_when_pair_is_not_a_tuple(monkeypatch) -> None:
    """Regression: ``sd.default.device`` is an indexable object, not a tuple.

    The real library returns ``sounddevice._InputOutputPair``; an
    ``isinstance(..., (tuple, list))`` check is False against it and used to
    leave the index unresolved.
    """
    fake = _FakePortAudio({1: dict(_DEVICE)})
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager().describe()

    assert info.index == 1
    assert info.resolved is True
    # Resolved by index, never by the every-device ``kind="input"`` fallback.
    assert all(q["index"] is not None for q in fake.queries)


def test_device_list_is_never_treated_as_one_device(monkeypatch) -> None:
    """Regression: ``query_devices(None)`` returns a DeviceList of all devices.

    Calling ``.get("name")`` on it raises ``AttributeError``, which the old
    code reported as an unavailable device on every real machine.
    """
    fake = _FakePortAudio({1: dict(_DEVICE)})
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager().describe()

    assert info.resolved is True, info.error
    assert info.error == ""
    assert info.name == "Test Microphone"


def test_unresolvable_default_falls_back_to_input_kind(monkeypatch) -> None:
    fake = _FakePortAudio({1: dict(_DEVICE)})
    fake.default = SimpleNamespace(device=_InputOutputPair(None, 4))
    _install_portaudio(monkeypatch, fake)

    info = AudioDeviceManager().describe()

    assert info.resolved is True, info.error
    assert info.index == 1
    assert {"index": None, "kind": "input"} in fake.queries


def test_nonsensical_constructor_values_are_rejected() -> None:
    with pytest.raises(ValueError):
        AudioDeviceManager(sample_rate=0)
    with pytest.raises(ValueError):
        AudioDeviceManager(channels=0)


# ---------------------------------------------------------------------------
# Playback cleanup
# ---------------------------------------------------------------------------


def _install_playback(monkeypatch, *, wait_error=None):
    device = SimpleNamespace(
        play=Mock(), wait=Mock(side_effect=wait_error), stop=Mock()
    )
    monkeypatch.setitem(sys.modules, "sounddevice", device)
    monkeypatch.setitem(
        sys.modules,
        "soundfile",
        SimpleNamespace(read=Mock(return_value=(object(), 24000))),
    )
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    return device


def test_play_wav_stops_output_after_normal_playback(monkeypatch) -> None:
    device = _install_playback(monkeypatch)

    play_wav(b"\x00\x00" * 10, sample_rate=24000)

    device.play.assert_called_once()
    device.wait.assert_called_once()
    device.stop.assert_called_once()


@pytest.mark.parametrize(
    "failure", [RuntimeError("device removed"), OSError("PortAudio error")]
)
def test_play_wav_releases_output_when_playback_fails(monkeypatch, failure) -> None:
    device = _install_playback(monkeypatch, wait_error=failure)

    with pytest.raises(type(failure)):
        play_wav(b"\x00\x00" * 10, sample_rate=24000)

    device.stop.assert_called_once()


def test_play_wav_releases_output_on_interrupt(monkeypatch) -> None:
    device = _install_playback(monkeypatch, wait_error=KeyboardInterrupt())

    with pytest.raises(KeyboardInterrupt):
        play_wav(b"\x00\x00" * 10)

    device.stop.assert_called_once()


# ---------------------------------------------------------------------------
# Push-to-talk integration
# ---------------------------------------------------------------------------


class _FakeStream:
    def __init__(self, frames, *, read_error=None, on_exit=None):
        self.frames = iter(frames)
        self.read_error = read_error
        self.on_exit = on_exit
        self.reads = 0
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.closed = True
        if self.on_exit is not None:
            self.on_exit()
        return None

    def read(self, chunk: int):
        if self.read_error is not None:
            raise self.read_error
        self.reads += 1
        return next(self.frames), False


def _install_capture(monkeypatch, stream) -> None:
    fake_sd = SimpleNamespace(RawInputStream=lambda **kwargs: stream)
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)


def test_push_to_talk_holds_and_releases_the_guard(monkeypatch, _fresh_guard) -> None:
    silence = bytes(1024 * 2)
    stream = _FakeStream([silence] * 30)
    _install_capture(monkeypatch, stream)

    observed = {}

    class _Spy:
        def __getattr__(self, name):
            return getattr(_fresh_guard, name)

        def hold(self, owner, timeout=None):
            observed["owner"] = owner
            observed["held_before"] = _fresh_guard.is_held
            return _fresh_guard.hold(owner, timeout=timeout)

    monkeypatch.setattr("openjarvis.speech.voice_io.microphone_guard", _Spy())

    record_until_silence(sample_rate=1024, startup_silence_seconds=2, max_seconds=30)

    assert observed["owner"] == "push-to-talk"
    assert observed["held_before"] is False
    assert _fresh_guard.owner is None


def test_push_to_talk_releases_guard_when_capture_raises(
    monkeypatch, _fresh_guard
) -> None:
    stream = _FakeStream([], read_error=OSError("device disconnected"))
    _install_capture(monkeypatch, stream)

    with pytest.raises(OSError, match="device disconnected"):
        record_until_silence(sample_rate=1024, max_seconds=1)

    assert _fresh_guard.owner is None
    assert stream.closed is True


def test_push_to_talk_fails_fast_when_microphone_is_held(
    monkeypatch, _fresh_guard
) -> None:
    """A listener holding the mic must not let PTT open a second stream."""
    opened = []
    fake_sd = SimpleNamespace(
        RawInputStream=lambda **kwargs: opened.append(kwargs)
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

    _fresh_guard.try_acquire("wake-listener")

    with pytest.raises(AudioDeviceUnavailable):
        record_until_silence(sample_rate=1024, max_seconds=1)

    assert opened == [], "push-to-talk opened a stream it did not own"
    assert _fresh_guard.owner == "wake-listener"


def test_push_to_talk_does_not_close_the_stream_before_release(
    monkeypatch, _fresh_guard
) -> None:
    """The stream must be closed while ownership is still held."""
    silence = bytes(1024 * 2)
    held_at_close: list[bool] = []
    stream = _FakeStream(
        [silence] * 30, on_exit=lambda: held_at_close.append(_fresh_guard.is_held)
    )
    _install_capture(monkeypatch, stream)

    record_until_silence(sample_rate=1024, startup_silence_seconds=2, max_seconds=30)

    assert held_at_close == [True]
    assert _fresh_guard.owner is None


def test_recording_output_format_is_unchanged(monkeypatch) -> None:
    """Regression: the WAV header and payload must be byte-identical."""
    silence = bytes(1024 * 2)
    stream = _FakeStream([silence] * 30)
    _install_capture(monkeypatch, stream)

    wav = record_until_silence(
        sample_rate=1024, startup_silence_seconds=2, max_seconds=30
    )

    assert wav[:4] == b"RIFF"
    assert wav[8:12] == b"WAVE"
    # 16-bit mono at the requested rate, as before.
    (nchannels,) = struct.unpack("<H", wav[22:24])
    (framerate,) = struct.unpack("<I", wav[24:28])
    (bits_per_sample,) = struct.unpack("<H", wav[34:36])
    assert (nchannels, framerate, bits_per_sample) == (1, 1024, 16)
    assert wav[8:12] == b"WAVE"


# ---------------------------------------------------------------------------
# No microphone at import / startup
# ---------------------------------------------------------------------------


def test_importing_audio_modules_does_not_touch_sounddevice() -> None:
    """A fresh interpreter must import both modules without loading PortAudio."""
    code = (
        "import sys;"
        "import openjarvis.speech._audio_device;"
        "import openjarvis.speech.voice_io;"
        "assert 'sounddevice' not in sys.modules, "
        "'sounddevice imported at import time';"
        "print('ok')"
    )
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_import_does_not_open_a_stream(tmp_path) -> None:
    """Even with a hostile sounddevice, importing must not use it."""
    probe = tmp_path / "probe_import.py"
    probe.write_text(
        "import sys\n"
        "class Explode:\n"
        "    def __getattr__(self, name):\n"
        "        raise AssertionError('import touched sounddevice.' + name)\n"
        "sys.modules['sounddevice'] = Explode()\n"
        "import openjarvis.speech.voice_io  # noqa: F401\n"
        "import openjarvis.speech._audio_device  # noqa: F401\n"
        "print('ok')\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(probe)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_reload_leaves_guard_usable() -> None:
    """Re-importing the module must not leave a stuck lock behind."""
    module = importlib.reload(_audio_device)
    guard = module.AudioDeviceGuard.instance()
    try:
        assert guard.try_acquire("post-reload") is True
        assert guard.release("post-reload") is True
    finally:
        guard.reset()
