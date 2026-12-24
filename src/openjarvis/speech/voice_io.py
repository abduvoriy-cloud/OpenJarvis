"""Microphone recording with silence detection and audio playback helpers."""

from __future__ import annotations

import io
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openjarvis.speech._audio_device import (
    microphone_guard,
    open_raw_input_stream,
)
from openjarvis.speech._silence import (
    DEFAULT_CAPTURE_ONSET_FRAMES,
    DEFAULT_SILENCE_THRESHOLD,
    CaptureReport,
    SilenceTracker,
    rms_int16,
)

_SAMPLE_RATE = 16000
_CHANNELS = 1
_CHUNK = 1024
#: Raw-int16 RMS below which a frame counts as silence. Kept as a module
#: constant because ``_voice_pipeline`` and the CLI both reference the default;
#: the value itself lives in :mod:`openjarvis.speech._silence`.
_SILENCE_THRESHOLD = int(DEFAULT_SILENCE_THRESHOLD)
_SILENCE_SECONDS = 1.5  # seconds of silence before auto-stop
_STARTUP_SILENCE_SECONDS = 5.0  # give up early if speech never begins
_MAX_RECORD_SECONDS = 30  # safety ceiling

#: Backwards-compatible alias. This used to be a second implementation of the
#: same arithmetic; it is now the shared one, so tuning it tunes every capture
#: path at once.
_rms = rms_int16


@dataclass(frozen=True, slots=True)
class CaptureResult:
    """Captured audio plus the measurements that produced it."""

    audio: bytes
    report: CaptureReport


def record_until_silence(
    *,
    sample_rate: int = _SAMPLE_RATE,
    silence_threshold: int = _SILENCE_THRESHOLD,
    silence_seconds: float = _SILENCE_SECONDS,
    startup_silence_seconds: float = _STARTUP_SILENCE_SECONDS,
    max_seconds: float = _MAX_RECORD_SECONDS,
    onset_frames: int = DEFAULT_CAPTURE_ONSET_FRAMES,
) -> bytes:
    """Record from the default microphone until silence is detected.

    Returns raw WAV bytes (16-bit mono).
    Raises RuntimeError if sounddevice is not installed.

    The capture runs under the process-wide :data:`microphone_guard`, so a
    second component (e.g. a wake-word listener) cannot hold the microphone at
    the same time. With no other owner this is a no-op.

    Use :func:`record_until_silence_detailed` when the measurements matter --
    for example to explain a capture that heard nothing.
    """
    return record_until_silence_detailed(
        sample_rate=sample_rate,
        silence_threshold=silence_threshold,
        silence_seconds=silence_seconds,
        startup_silence_seconds=startup_silence_seconds,
        max_seconds=max_seconds,
        onset_frames=onset_frames,
    ).audio


def record_until_silence_detailed(
    *,
    sample_rate: int = _SAMPLE_RATE,
    silence_threshold: int = _SILENCE_THRESHOLD,
    silence_seconds: float = _SILENCE_SECONDS,
    startup_silence_seconds: float = _STARTUP_SILENCE_SECONDS,
    max_seconds: float = _MAX_RECORD_SECONDS,
    onset_frames: int = DEFAULT_CAPTURE_ONSET_FRAMES,
) -> CaptureResult:
    """Same capture as :func:`record_until_silence`, with a report attached.

    ``onset_frames`` defaults to the same two-frame rule as the wake-command
    capture and barge-in: a single click after pressing Enter must not be
    mistaken for speech, while a real syllable spans multiple 64 ms frames.

    Note the honest limitation: this is an energy gate. A sustained background
    louder than ``silence_threshold`` is indistinguishable from speech, and
    :meth:`CaptureReport.diagnosis` reports that case instead of pretending the
    user said nothing. See :mod:`openjarvis.speech._silence`.
    """
    try:
        import sounddevice as sd
    except ImportError:
        raise RuntimeError(
            "sounddevice is required for voice input. "
            "Install with: pip install sounddevice"
        )

    tracker = SilenceTracker(
        chunk_seconds=_CHUNK / sample_rate,
        threshold=silence_threshold,
        onset_frames=onset_frames,
        trailing_silence_seconds=silence_seconds,
        startup_silence_seconds=startup_silence_seconds,
        max_seconds=max_seconds,
    )

    frames: list[bytes] = []
    reason = ""

    # Guard first, then open the device: in the ``with`` chain the stream
    # closes before ownership is released, so the next owner never inherits a
    # half-open capture. ``process`` is the only place the stop rule lives, so
    # this loop cannot drift from the wake-command capture in _voice_pipeline.
    with microphone_guard.hold("push-to-talk"), open_raw_input_stream(
        sd,
        samplerate=sample_rate,
        channels=_CHANNELS,
        dtype="int16",
        blocksize=_CHUNK,
    ) as stream:
        while True:
            raw, _ = stream.read(_CHUNK)
            data = bytes(raw)
            frames.append(data)
            decision = tracker.process(data)
            if decision.stop:
                reason = decision.reason
                break

    return CaptureResult(
        audio=_frames_to_wav(frames, sample_rate),
        report=tracker.report(reason),
    )


def _frames_to_wav(frames: list[bytes], sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(_CHANNELS)
        wf.setsampwidth(2)  # 16-bit
        wf.setframerate(sample_rate)
        wf.writeframes(b"".join(frames))
    return buf.getvalue()


def play_audio_file(path: str | Path) -> None:
    """Decode and play an audio file using its own sample rate.

    Decode errors propagate. Encoded or corrupt file bytes must never be
    interpreted as raw PCM, unlike the raw-audio fallback in ``play_wav``.
    """
    try:
        import sounddevice as sd
        import soundfile as sf
    except ImportError:
        raise RuntimeError(
            "sounddevice and soundfile are required for audio playback. "
            "Install with: pip install 'openjarvis[speech]'"
        ) from None

    data, sample_rate = sf.read(str(path), dtype="float32")
    try:
        sd.play(data, sample_rate)
        sd.wait()
    finally:
        sd.stop()


def _output_device_selector(device: Any) -> Any:
    """Normalise an output-device selector for ``sounddevice.play``.

    PortAudio treats a *string* as a device-name substring, never as an index,
    so ``"5"`` from ``--output-device 5`` or ``speech.output_device`` failed
    with "No output device matching '5'".  A numeric string is an index and is
    converted to ``int``; any other non-empty string stays a name selector.
    """
    if isinstance(device, str):
        cleaned = device.strip()
        if not cleaned:
            return None
        if cleaned.lstrip("+-").isdigit():
            return int(cleaned)
        return cleaned
    return device


def play_wav(
    audio: bytes,
    sample_rate: int = 24000,
    *,
    stop_event: Any = None,
    device: Any = None,
    on_started: Any = None,
) -> bool:
    """Play raw WAV bytes through the output device.

    If the bytes are a valid WAV file, sample rate is read from the header;
    otherwise ``sample_rate`` is used as a fallback. ``device`` optionally names
    a PortAudio output index or device-name substring; leaving it ``None`` or
    empty uses the host default, which is the long-standing AirPods path.

    ``stop_event`` makes playback **interruptible**: when it is set, the output
    stream is stopped within one poll interval and ``False`` is returned. This
    is the playback half of barge-in -- without it, "stop" could only take effect
    after the sentence finished, which is the behaviour barge-in exists to fix.

    Returns ``True`` when the audio played to its natural end. Legacy callers
    that ignore the return value keep working unchanged.

    ``on_started`` is an optional zero-argument callback invoked right after
    the output stream has been handed to the device (``sd.play`` returned).
    Voice telemetry uses it to separate player-start latency from synthesis;
    it never carries audio or text. A failing callback must not break playback.
    """
    try:
        import numpy as np
        import sounddevice as sd
        import soundfile as sf
    except ImportError:
        raise RuntimeError(
            "sounddevice, numpy, and soundfile are required for voice output. "
            "Install with: pip install sounddevice numpy soundfile"
        )

    buf = io.BytesIO(audio)
    try:
        data, sr = sf.read(buf, dtype="float32")
    except Exception as decode_error:
        # Compressed containers that libsndfile cannot decode must never be
        # played as raw int16 PCM: that turns the compressed bitstream into
        # loud broadband noise (often heard as a harsh high-pitched squeal).
        # Only genuinely headerless PCM keeps the raw fallback.
        head = audio[:4]
        if head.startswith((b"ID3", b"fLaC", b"OggS", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
            raise RuntimeError(
                "play_wav could not decode compressed audio; refusing to "
                "play it as raw PCM"
            ) from decode_error
        # Fall back: treat as raw PCM
        import struct

        n = len(audio) // 2
        data = (
            np.array(struct.unpack(f"{n}h", audio[: n * 2]), dtype="float32") / 32768.0
        )
        sr = sample_rate

    play_kwargs: dict[str, Any] = {}
    selector = _output_device_selector(device)
    if selector is not None and selector != "":
        play_kwargs["device"] = selector
    sd.play(data, sr, **play_kwargs)
    if on_started is not None:
        try:
            on_started()
        except Exception:  # noqa: BLE001 - telemetry must never break playback
            pass
    # ``sd.wait()`` can raise (device removed mid-playback, PortAudio error).
    # Without this ``finally`` the output stream stays claimed, and the next
    # playback -- or a future always-armed listener -- fails for no visible
    # reason. ``play_audio_file`` already does this; mirror it.
    try:
        if stop_event is None:
            sd.wait()
            return True
        # Poll instead of ``sd.wait()`` so a stop request is honoured promptly.
        # Duration is derived from the buffer rather than the device clock so the
        # bound is the same on every host; ``sd.stop()`` in the ``finally`` ends
        # the audio in either case.
        total = float(getattr(data, "shape", (0,))[0]) / float(sr or sample_rate)
        deadline = time.monotonic() + max(0.0, total)
        while time.monotonic() < deadline:
            if stop_event.is_set():
                return False
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
        if stop_event.is_set():
            return False
        return True
    finally:
        sd.stop()


__all__ = [
    "CaptureResult",
    "play_audio_file",
    "play_wav",
    "record_until_silence",
    "record_until_silence_detailed",
]
