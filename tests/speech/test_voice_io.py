"""Timing behavior for microphone silence detection."""

from __future__ import annotations

import struct
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openjarvis.speech.voice_io import (
    play_audio_file,
    play_wav,
    record_until_silence,
)


class _FakeStream:
    def __init__(self, frames: list[bytes]) -> None:
        self.frames = iter(frames)
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return None

    def read(self, chunk: int):
        self.reads += 1
        return next(self.frames), False


def _install_audio(monkeypatch, stream: _FakeStream) -> None:
    fake_sd = SimpleNamespace(RawInputStream=lambda **kwargs: stream)
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)


def test_initial_silence_stops_at_startup_timeout(monkeypatch) -> None:
    silence = bytes(1024 * 2)
    stream = _FakeStream([silence] * 30)
    _install_audio(monkeypatch, stream)

    record_until_silence(
        sample_rate=1024,
        startup_silence_seconds=2,
        max_seconds=30,
    )

    assert stream.reads == 2


def test_post_speech_uses_normal_silence_window(monkeypatch) -> None:
    speech = struct.pack("1024h", *([1000] * 1024))
    silence = bytes(1024 * 2)
    # Speech must span two frames (the unified onset rule), then the normal
    # two-frame trailing-silence window applies.
    stream = _FakeStream([speech, speech, silence, silence, silence])
    _install_audio(monkeypatch, stream)

    record_until_silence(
        sample_rate=1024,
        silence_seconds=2,
        startup_silence_seconds=1,
        max_seconds=30,
    )

    assert stream.reads == 4


def test_single_loud_frame_is_not_speech_onset(monkeypatch) -> None:
    """A one-frame click must not open a full capture window."""
    speech = struct.pack("1024h", *([1000] * 1024))
    silence = bytes(1024 * 2)
    stream = _FakeStream([speech, silence, silence, silence])
    _install_audio(monkeypatch, stream)

    record_until_silence(
        sample_rate=1024,
        silence_seconds=2,
        startup_silence_seconds=1,
        max_seconds=30,
    )

    assert stream.reads == 2


def _install_playback(monkeypatch, read):
    device = SimpleNamespace(play=Mock(), wait=Mock(), stop=Mock())
    monkeypatch.setitem(sys.modules, "sounddevice", device)
    monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace(read=read))
    return device


def test_play_audio_file_uses_the_decoded_sample_rate(tmp_path, monkeypatch):
    samples = object()
    read = Mock(return_value=(samples, 44100))
    device = _install_playback(monkeypatch, read)
    path = tmp_path / "digest.mp3"

    play_audio_file(path)

    read.assert_called_once_with(str(path), dtype="float32")
    device.play.assert_called_once_with(samples, 44100)
    device.wait.assert_called_once()
    device.stop.assert_called_once()


def test_play_audio_file_does_not_treat_decode_failures_as_raw_pcm(monkeypatch):
    device = _install_playback(
        monkeypatch, Mock(side_effect=RuntimeError("unsupported audio"))
    )
    with pytest.raises(RuntimeError, match="unsupported audio"):
        play_audio_file("invalid.mp3")
    device.play.assert_not_called()


@pytest.mark.parametrize(
    "failure", [RuntimeError("device failed"), KeyboardInterrupt()]
)
def test_play_audio_file_stops_on_failure_or_interrupt(monkeypatch, failure):
    device = _install_playback(monkeypatch, Mock(return_value=(object(), 16000)))
    device.wait.side_effect = failure
    with pytest.raises(type(failure)):
        play_audio_file("digest.wav")
    device.stop.assert_called_once()


def test_play_wav_forwards_explicit_output_device(monkeypatch):
    samples = object()
    device = _install_playback(
        monkeypatch, Mock(return_value=(samples, 24000))
    )

    # A numeric string is a PortAudio index; sounddevice treats strings as
    # name substrings, which made `--output-device 5` fail to match.
    assert play_wav(b"RIFFfake", device="4") is True

    device.play.assert_called_once_with(samples, 24000, device=4)
    device.wait.assert_called_once()
    device.stop.assert_called_once()


def test_play_wav_keeps_named_output_device_as_substring(monkeypatch):
    samples = object()
    device = _install_playback(
        monkeypatch, Mock(return_value=(samples, 24000))
    )

    assert play_wav(b"RIFFfake", device="Speakers") is True

    device.play.assert_called_once_with(samples, 24000, device="Speakers")


def test_play_wav_accepts_integer_output_device(monkeypatch):
    samples = object()
    device = _install_playback(
        monkeypatch, Mock(return_value=(samples, 24000))
    )

    assert play_wav(b"RIFFfake", device=5) is True

    device.play.assert_called_once_with(samples, 24000, device=5)


@pytest.mark.parametrize("device_arg", [None, ""])
def test_play_wav_leaves_host_default_when_device_unset(monkeypatch, device_arg):
    samples = object()
    device = _install_playback(
        monkeypatch, Mock(return_value=(samples, 24000))
    )

    play_wav(b"RIFFfake", device=device_arg)

    device.play.assert_called_once_with(samples, 24000)


@pytest.mark.parametrize(
    "header",
    [
        b"ID3\x03\x00\x00\x00\x00\x00\x00",  # MP3 with an ID3 tag
        b"fLaC\x00\x00\x00\x22",  # FLAC
        b"OggS\x00\x02\x00\x00\x00\x00\x00\x00",  # Ogg
        b"\xff\xfb\x90\x00",  # bare MPEG frame sync
    ],
)
def test_play_wav_refuses_compressed_bytes_instead_of_playing_raw_noise(
    monkeypatch, header
):
    """Undecodable compressed audio must not be played as int16 PCM.

    Regression: the raw fallback turned an already-compressed bitstream into
    loud broadband noise, which is heard as a high-pitched squeal.
    """
    device = _install_playback(
        monkeypatch, Mock(side_effect=RuntimeError("unknown format"))
    )

    with pytest.raises(RuntimeError, match="compressed audio"):
        play_wav(header)

    device.play.assert_not_called()
    device.wait.assert_not_called()


def test_play_wav_raw_fallback_still_accepts_headerless_pcm(monkeypatch):
    """Genuinely headerless PCM keeps the old fallback path."""
    device = _install_playback(
        monkeypatch, Mock(side_effect=RuntimeError("no header"))
    )
    pcm = struct.pack("<4h", 0, 1000, -1000, 0)

    assert play_wav(pcm, sample_rate=16000) is True

    device.play.assert_called_once()
    played, rate = device.play.call_args.args[0], device.play.call_args.args[1]
    assert rate == 16000
    assert len(played) == 4
    device.wait.assert_called_once()


def _make_wav(samples, sample_rate: int, channels: int = 1) -> bytes:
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


def test_play_wav_decodes_a_wav_and_preserves_header_rate_and_signal(
    monkeypatch,
) -> None:
    """WAV playback integrity: decoded float32 audio, header rate, no noise."""
    import numpy as np

    sample_rate = 24000
    t = np.arange(6000) / float(sample_rate)
    source = (0.5 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    wav = _make_wav(np.rint(source * 32767).astype(np.int16), sample_rate)

    played: dict = {}
    device = SimpleNamespace(
        play=lambda data, sr, **kwargs: played.update(
            data=data, sr=sr, kwargs=kwargs
        ),
        wait=Mock(),
        stop=Mock(),
    )
    monkeypatch.setitem(sys.modules, "sounddevice", device)

    # Even when the caller-supplied fallback differs, a valid WAV header wins.
    assert play_wav(wav, sample_rate=44100) is True

    assert played["sr"] == sample_rate
    data = played["data"]
    assert data.dtype == np.float32
    assert data.shape == (6000,)
    assert bool(np.all(np.isfinite(data)))
    assert float(np.max(np.abs(data))) == pytest.approx(0.5, abs=0.002)
    device.wait.assert_called_once()
    device.stop.assert_called_once()


def test_play_wav_keeps_stereo_channels_intact(monkeypatch) -> None:
    import numpy as np

    left = np.full(1600, 1000, dtype=np.int16)
    right = np.full(1600, -1000, dtype=np.int16)
    stereo = np.column_stack([left, right])
    wav = _make_wav(stereo, 16000, channels=2)

    played: dict = {}
    device = SimpleNamespace(
        play=lambda data, sr, **kwargs: played.update(data=data, sr=sr),
        wait=Mock(),
        stop=Mock(),
    )
    monkeypatch.setitem(sys.modules, "sounddevice", device)

    assert play_wav(wav) is True

    assert played["sr"] == 16000
    data = played["data"]
    assert data.shape == (1600, 2)
    assert float(data[0, 0]) > 0.0
    assert float(data[0, 1]) < 0.0
