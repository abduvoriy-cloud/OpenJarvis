"""Concrete adapters wiring the session manager to the existing voice pipeline.

The session manager is deliberately abstract. This module supplies the real
implementations:

``GuardedMicrophoneCapture``
    Bounded capture that takes :data:`microphone_guard` ownership for exactly
    as long as the stream is open, and honours cancellation between reads.
``VoicePipelineStt`` / ``VoicePipelineTts``
    Thin shims over the configured backends. TTS holds a half-duplex latch so
    capture cannot run while JARVIS is speaking.
``HalfDuplexController``
    The microphone/playback interlock (Phase 6). It does **not** implement
    acoustic echo cancellation; it prevents capture while playback is active
    and for a short tail afterwards, which is the honest, testable guarantee.

Nothing here starts a thread or opens a device at import time. All device
access happens inside ``capture``/``speak``, which the armed session triggers.
"""

from __future__ import annotations

import inspect
import io
import logging
import threading
import time
import wave
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Iterator, Optional

from openjarvis.speech._audio_device import (
    AudioDeviceGuard,
    AudioDeviceManager,
    open_raw_input_stream,
)
from openjarvis.speech._sentence_chunks import chunk_reply
from openjarvis.speech._silence import (
    DEFAULT_CAPTURE_ONSET_FRAMES,
    CaptureReport,
    SilenceTracker,
    StopDecision,
)
from openjarvis.speech._voice_session import classify_stt_error

logger = logging.getLogger(__name__)

#: Matches ``voice_io._CHUNK`` / 16 kHz mono int16.
_CAPTURE_CHUNK = 1024
_CAPTURE_SAMPLE_RATE = 16000

#: Silence detection for command capture. Same threshold and trailing-silence
#: duration push-to-talk uses, so a voice command behaves like the chat path.
#: The decision itself lives in :mod:`openjarvis.speech._silence` -- this module
#: used to carry a second copy of it, which is how the two drifted apart.
_CAPTURE_SILENCE_THRESHOLD = 500
_CAPTURE_SILENCE_SECONDS = 1.5
#: Stop early when the user never starts talking. Without this, a click on the
#: wake word would keep the device open for the full ``max_seconds``.
_CAPTURE_STARTUP_SILENCE_SECONDS = 15.0
#: Loud frames required before speech is confirmed. A wake word often leaves one
#: transient click behind; one such frame must not arm a recording that then
#: waits out the whole ceiling.
_CAPTURE_ONSET_FRAMES = DEFAULT_CAPTURE_ONSET_FRAMES
#: Minimum confirmed speech duration handed to STT. Two loud frames are only
#: 128 ms at the 64 ms capture chunk: a click, chair creak or speaker pop that
#: long used to be confirmed as speech, sent to Whisper, and returned as an
#: empty transcript -- which the conversation loop then retried. 0.18 s is the
#: same floor barge-in already uses for a click-vs-word decision.
_CAPTURE_MIN_SPEECH_SECONDS = 0.18
#: Polling cadence and stall ceiling for real capture streams. Polling
#: ``read_available`` instead of blocking in ``read`` keeps cancellation
#: responsive and turns a dead/suspended device into a recoverable failure
#: instead of an indefinitely hung turn.
_CAPTURE_POLL_INTERVAL = 0.01
_CAPTURE_STALL_SECONDS = 3.0
#: Audio kept before the confirmed speech onset, so the first syllable is not
#: clipped when the energy gate needs two loud frames to confirm speech.
_CAPTURE_PREROLL_SECONDS = 0.25
#: Silence kept after the last speech before handing the turn to Whisper.
#: Leading/trailing silence is what makes a short command arrive as several
#: seconds of near-empty audio, which degrades recognition and adds latency.
_CAPTURE_TAIL_SECONDS = 0.3


def _stream_frames_available(stream: Any) -> Optional[int]:
    """Frames available without blocking, or None when unsupported.

    Real ``sounddevice`` streams expose ``read_available``; fakes that only
    implement ``read`` keep the original blocking path.
    """
    try:
        value = stream.read_available
    except AttributeError:
        return None
    except Exception:  # noqa: BLE001 - a failed availability probe is a stall
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class CaptureCancelled(RuntimeError):
    """Raised when capture is stopped because its session was invalidated."""


class PlaybackInProgress(RuntimeError):
    """Raised when capture is attempted while playback owns the audio path."""


class HalfDuplexController:
    """Interlock that keeps capture and playback from overlapping.

    States
    ------
    ``idle``
        Neither capture nor playback active.
    ``speaking``
        Playback active. Capture is refused.
    ``tail``
        Playback finished; capture is still refused until ``tail_seconds``
        elapse so the speaker's reverberation is not transcribed as speech.

    The tail is only meaningful when playback's end was **not** observed --
    i.e. an asynchronous player, or a caller that ended the utterance without
    knowing when the audio actually stopped. :meth:`end_speaking` therefore
    takes ``completed``: a synchronous player (``play_wav`` blocks on
    ``sd.wait()``) reports ``completed=True`` and has already outlasted the
    reverberation by definition, so a capture that starts afterwards is not in
    a tail.

    This distinction is not cosmetic. Without it, the confirmation phrase
    ("Yes?") ended and immediately started a *fresh* 0.35 s tail, so the
    command capture that follows was refused every single time with
    ``PlaybackInProgress`` -- a deterministic failure, not a race.

    This is half-duplex, **not** echo cancellation. Calling it AEC would be a
    lie: it prevents *self-triggering* only by refusing to listen.
    """

    def __init__(
        self,
        *,
        tail_seconds: float = 0.35,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if tail_seconds < 0:
            raise ValueError("tail_seconds must not be negative")
        self._tail_seconds = float(tail_seconds)
        self._clock = clock
        self._sleep = sleeper
        self._lock = threading.RLock()
        self._speaking = False
        self._tail_until: Optional[float] = None
        #: Set while TTS is active, so a capture started concurrently aborts.
        self._cancel_capture = threading.Event()
        #: True when playback was observed to finish (tail already elapsed).
        self._utterance_complete = False

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            return self._speaking

    @property
    def in_tail(self) -> bool:
        with self._lock:
            if self._utterance_complete:
                return False
            if self._tail_until is None:
                return False
            return self._clock() < self._tail_until

    @property
    def tail_seconds(self) -> float:
        return self._tail_seconds

    def may_capture(self) -> bool:
        """True only when neither playback nor an unelapsed tail is active."""
        with self._lock:
            if self._speaking:
                return False
            if self._utterance_complete:
                # Playback ended and its reverberation is already behind us.
                return True
            if self._tail_until is None:
                return True
            return self._clock() >= self._tail_until

    def begin_speaking(self) -> None:
        """Claim the audio path for playback and ask any capture to stop."""
        with self._lock:
            self._speaking = True
            self._utterance_complete = False
            self._cancel_capture.set()

    def end_speaking(self, *, completed: bool = False) -> None:
        """Release playback.

        ``completed=True`` means the caller observed the audio actually stop
        (synchronous playback). The reverberation tail has already elapsed by
        the time control returns, so the tail is recorded as satisfied rather
        than re-armed. ``completed=False`` keeps the historical behaviour: the
        tail starts now, and capture waits it out.
        """
        with self._lock:
            self._speaking = False
            self._tail_until = self._clock() + self._tail_seconds
            self._utterance_complete = bool(completed)
            self._cancel_capture.clear()

    def wait_until_capturable(self, *, timeout: Optional[float] = None) -> bool:
        """Block until :meth:`may_capture` is True, bounded.

        Exists for callers that must capture straight after playback: it waits
        on the *interlock's* own state (latch, then any real tail) instead of
        sleeping for a guessed duration, which is what an arbitrary
        ``time.sleep`` would do. Returns ``False`` if the bound expired so the
        caller can report a truthful failure rather than capture over
        JARVIS's own voice.
        """
        if timeout is None:
            timeout = self._tail_seconds + 1.0
        if timeout < 0:
            raise ValueError("timeout must not be negative")

        deadline = self._clock() + timeout
        while True:
            if self.may_capture():
                return True
            remaining = deadline - self._clock()
            if remaining <= 0:
                return False
            self._sleep(min(0.02, remaining))

    @property
    def capture_cancelled(self) -> bool:
        return self._cancel_capture.is_set()

    def reset(self) -> None:
        with self._lock:
            self._speaking = False
            self._tail_until = None
            self._utterance_complete = False
            self._cancel_capture.clear()


def _to_pipeline_format(
    payload: bytes,
    stream_rate: float,
    stream_channels: int,
    target_rate: int,
) -> bytes:
    """Downmix/convert *payload* to mono ``int16`` at *target_rate*.

    The alternative -- refusing to record unless the device supports exactly
    16 kHz mono -- would make the assistant unusable on the many hosts whose
    default device only advertises 44.1/48 kHz. The alternative to *that* --
    silently opening a different microphone -- is worse, so this converts
    instead. Nothing downstream sees a changed format.
    """
    import numpy as np

    samples = np.frombuffer(payload, dtype=np.int16)
    if stream_channels > 1:
        usable = len(samples) - (len(samples) % stream_channels)
        samples = samples[:usable].reshape(-1, stream_channels).mean(axis=1)
    samples = samples.astype(np.float32)
    src_rate = float(stream_rate)
    dst_rate = float(target_rate)
    if src_rate != dst_rate and len(samples):
        if dst_rate < src_rate:
            # Downsampling needs an anti-alias low-pass before decimation.
            # Linear interpolation folds everything above the new Nyquist
            # back into the speech band (aliasing), which makes recognition
            # worse on hosts that only run at 44.1/48 kHz. scipy is already
            # an optional dependency of the speech stack; fall back to the
            # linear path when it is absent.
            try:
                from math import gcd

                from scipy.signal import resample_poly
            except ImportError:
                resample_poly = None  # type: ignore[assignment]
            if resample_poly is not None:
                up = max(1, int(round(dst_rate)))
                down = max(1, int(round(src_rate)))
                common = gcd(up, down) or 1
                up //= common
                down //= common
                samples = np.asarray(
                    resample_poly(samples, up, down), dtype=np.float32
                )
            else:
                count = int(round(len(samples) * dst_rate / src_rate))
                if count <= 0:
                    return b""
                samples = np.interp(
                    np.linspace(0.0, 1.0, count, endpoint=False),
                    np.linspace(0.0, 1.0, len(samples), endpoint=False),
                    samples,
                )
        else:
            count = int(round(len(samples) * dst_rate / src_rate))
            if count <= 0:
                return b""
            samples = np.interp(
                np.linspace(0.0, 1.0, count, endpoint=False),
                np.linspace(0.0, 1.0, len(samples), endpoint=False),
                samples,
            )
    return np.clip(np.rint(samples), -32768, 32767).astype(np.int16).tobytes()


class SleepClock:
    """Small indirection so tail waiting is testable without real sleeps."""

    def __init__(self, sleep: Callable[[float], None] = time.sleep) -> None:
        self._sleep = sleep

    def wait(self, seconds: float) -> None:
        if seconds > 0:
            self._sleep(seconds)


class GuardedMicrophoneCapture:
    """Bounded capture under exclusive device ownership.

    Ownership is acquired with the same :data:`microphone_guard` push-to-talk
    uses, so the two can never open competing streams. A busy guard surfaces as
    ``AudioDeviceUnavailable`` rather than a second stream.

    Parameters
    ----------
    device_manager:
        Optional manager used only for its format check before opening.
    half_duplex:
        Interlock consulted before the stream is opened and between reads.
    device:
        PortAudio input index. ``None`` means the host default -- and means the
        *same* default the device manager inspected. An explicit index is
        passed to ``RawInputStream`` so capture records from the device that
        was validated, not silently from a different one.
    sample_rate, channels:
        The format capture hands downstream. The stream is opened with
        whatever format the device actually accepted (which may be 48 kHz on
        hosts that reject 16 kHz) and resampled to this format first, so STT
        always receives exactly what it expects.
    """

    def __init__(
        self,
        *,
        half_duplex: Optional[HalfDuplexController] = None,
        device_manager: Optional[AudioDeviceManager] = None,
        guard: Optional[AudioDeviceGuard] = None,
        device: Optional[int] = None,
        sample_rate: int = _CAPTURE_SAMPLE_RATE,
        stop_on_silence: bool = True,
        silence_threshold: int = _CAPTURE_SILENCE_THRESHOLD,
        silence_seconds: float = _CAPTURE_SILENCE_SECONDS,
        startup_silence_seconds: float = _CAPTURE_STARTUP_SILENCE_SECONDS,
        onset_frames: int = _CAPTURE_ONSET_FRAMES,
        min_speech_seconds: float = _CAPTURE_MIN_SPEECH_SECONDS,
    ) -> None:
        self._half_duplex = half_duplex
        self._manager = device_manager or AudioDeviceManager(device=device)
        #: ``None`` defers to the manager's device (host default).
        self._device = device
        # ``None`` means "the live process-wide guard", resolved at capture
        # time. Binding the module singleton here would pin a guard object that
        # a later ``importlib.reload`` of ``_audio_device`` no longer owns.
        self._guard = guard
        self._sample_rate = sample_rate
        self._stop_on_silence = stop_on_silence
        self._silence_threshold = silence_threshold
        self._silence_seconds = silence_seconds
        self._startup_silence_seconds = startup_silence_seconds
        self._onset_frames = onset_frames
        self._min_speech_seconds = min_speech_seconds
        #: Measurements from the most recent ``capture`` call. Read by the CLI
        #: to explain a capture that heard nothing.
        self._last_report: Optional[CaptureReport] = None

    def _resolve_guard(self) -> AudioDeviceGuard:
        """Return the guard to use, preferring an explicitly injected one."""
        if self._guard is not None:
            return self._guard
        from openjarvis.speech import _audio_device

        return _audio_device.microphone_guard

    def capture(
        self,
        *,
        max_seconds: float,
        should_continue: Optional[Callable[[], bool]] = None,
        owner: str = "wake-word",
    ) -> bytes:
        """Record up to *max_seconds* of audio and return WAV bytes.

        With ``stop_on_silence`` (the default) recording ends as soon as the
        user stops talking, mirroring ``voice_io.record_until_silence``: a
        command is a phrase, not a fixed ten-second window. The device is
        never held open for the full ceiling when nobody speaks.

        Raises :class:`PlaybackInProgress` if TTS owns the audio path,
        :class:`CaptureCancelled` if *should_continue* turns false or playback
        starts mid-capture, and lets device errors propagate unchanged.
        """
        # A stale report from a previous turn must never be used to classify the
        # result of this one, including when this capture fails before opening.
        self._last_report = None
        if self._half_duplex is not None and not self._half_duplex.may_capture():
            raise PlaybackInProgress(
                "cannot capture while JARVIS is speaking or in the tail interval"
            )

        import sounddevice as sd

        from openjarvis.speech.voice_io import _frames_to_wav

        # Validate before opening; never opens a stream to inspect.
        info = self._manager.describe()
        if not info.resolved:
            raise RuntimeError(f"microphone unavailable: {info.error}")

        # Open with the format PortAudio accepted for *this* device. Many hosts
        # reject 16 kHz and only run at their native 44.1/48 kHz; re-asserting
        # the target here is what made a "validated" device fail at open time.
        #
        # Older/duck-typed device reports have no resolved format recorded; in
        # that case the target format is the only claim available, so it is used
        # rather than silently guessing a different rate.
        stream_rate = float(
            getattr(info, "capture_sample_rate", None) or self._sample_rate
        )
        stream_channels = int(getattr(info, "capture_channels", None) or 1)
        resample = stream_rate != self._sample_rate or stream_channels != 1

        # Chunk sizing is in output frames so silence accounting keeps meaning
        # the same thing regardless of the device's native rate.
        chunks = max(1, int(max_seconds * self._sample_rate / _CAPTURE_CHUNK))

        # The decision lives in one place (``_silence``), shared with
        # push-to-talk. This loop owns only the device, the cancellation checks
        # and the resampling.
        tracker = SilenceTracker(
            chunk_seconds=_CAPTURE_CHUNK / self._sample_rate,
            threshold=self._silence_threshold,
            onset_frames=self._onset_frames,
            trailing_silence_seconds=self._silence_seconds,
            startup_silence_seconds=self._startup_silence_seconds,
            max_seconds=max_seconds,
            min_speech_seconds=self._min_speech_seconds,
            # A fixed gate at the configured threshold both missed quiet real
            # speech (never confirmed -> audio thrown away) and cut a loud
            # onset's quiet continuation, which the trim then discarded. The
            # configured threshold stays the ceiling; ambient calibrates the
            # actual onset/release floors.
            adaptive_threshold=True,
            sample_rate=self._sample_rate,
            channels=1,
            source_sample_rate=int(stream_rate),
            source_channels=stream_channels,
        )

        frames: list[bytes] = []
        reason = ""
        #: Index of the frame that first *confirmed* speech, used to trim the
        #: silence the user sat through while the mic was open.
        onset_index: Optional[int] = None
        frame_seconds = _CAPTURE_CHUNK / self._sample_rate
        preroll_chunks = max(
            1, int(round(_CAPTURE_PREROLL_SECONDS / frame_seconds))
        )
        tail_chunks = max(1, int(round(_CAPTURE_TAIL_SECONDS / frame_seconds)))
        trailing_chunks = max(1, int(self._silence_seconds / frame_seconds))

        # ``blocksize`` is the device's own block; resampling may yield a
        # slightly different number of output samples per read, so the loop
        # accumulates output bytes rather than counting reads.
        read_chunk = int(round(_CAPTURE_CHUNK * stream_rate / self._sample_rate))

        # Chained ``with``: the stream closes before ownership is released.
        with (
            self._resolve_guard().hold(owner),
            open_raw_input_stream(
                sd,
                samplerate=stream_rate,
                channels=stream_channels,
                dtype="int16",
                blocksize=read_chunk,
                device=self._device if self._device is not None else None,
            ) as stream,
        ):
            reads_done = 0
            last_frame_at = time.monotonic()
            while reads_done < chunks:
                if should_continue is not None and not should_continue():
                    raise CaptureCancelled("session invalidated during capture")
                if (
                    self._half_duplex is not None
                    and self._half_duplex.capture_cancelled
                ):
                    raise CaptureCancelled("playback started during capture")
                available = _stream_frames_available(stream)
                if available is not None and available < read_chunk:
                    if (
                        time.monotonic() - last_frame_at
                        >= _CAPTURE_STALL_SECONDS
                    ):
                        raise RuntimeError(
                            "microphone stream stalled: no frames delivered "
                            f"in {_CAPTURE_STALL_SECONDS:g}s"
                        )
                    time.sleep(_CAPTURE_POLL_INTERVAL)
                    continue
                raw, _overflow = stream.read(read_chunk)
                reads_done += 1
                last_frame_at = time.monotonic()
                payload = bytes(raw)
                if resample:
                    payload = _to_pipeline_format(
                        payload, stream_rate, stream_channels, self._sample_rate
                    )
                if not payload:
                    continue
                frames.append(payload)

                decision = tracker.process(payload)
                if onset_index is None and tracker.speech_detected:
                    onset_index = len(frames) - 1
                if self._stop_on_silence and decision.stop:
                    reason = decision.reason
                    break

        report = tracker.report(reason)
        self._last_report = report
        # A capture that never confirmed speech used to return a silent WAV and
        # let STT report an empty transcript. Say what was measured instead.
        diagnosis = report.diagnosis() if self._stop_on_silence else ""
        if diagnosis:
            logger.warning("wake capture: %s", diagnosis)

        # Trim the leading wait-for-speech silence and most of the trailing
        # silence from what STT receives. The full capture stays measured in
        # the report; only the audio handed to the recogniser is tightened so
        # a one-word command is not decoded as several seconds of near-silence
        # (which is both slower and a common source of Whisper hallucinations).
        stt_frames = frames
        if (
            self._stop_on_silence
            and onset_index is not None
            and frames
        ):
            start = max(0, onset_index - preroll_chunks)
            end = len(frames)
            if reason == StopDecision.SPEECH_THEN_SILENCE:
                end = len(frames) - max(0, trailing_chunks - tail_chunks)
            trimmed = frames[start:end]
            if trimmed:
                stt_frames = trimmed

        return _frames_to_wav(stt_frames, self._sample_rate)

    @property
    def last_report(self) -> Optional[CaptureReport]:
        """Measurements from the most recent :meth:`capture` (``None`` before)."""
        return self._last_report


#: A frame counts as non-silent for STT diagnostics above this raw-int16 RMS.
#: 100 is roughly -50 dBFS: below quiet speech (~150-400 RMS on a laptop mic)
#: and above ordinary room tone (~20-90 RMS), matching the capture gates.
_STT_NON_SILENT_RMS = 100.0


@dataclass(frozen=True, slots=True)
class SttAudioMetrics:
    """Privacy-safe measurements of the exact bytes handed to the recogniser.

    Only numbers and a format token: no samples, no transcript. Zero/empty
    defaults mean the audio could not be decoded as a WAV for measurement.
    """

    sample_rate: int = 0
    channels: int = 0
    dtype: str = ""
    duration_s: float = 0.0
    peak: float = 0.0
    rms: float = 0.0
    non_silent_s: float = 0.0


def _stt_audio_metrics(audio: bytes) -> SttAudioMetrics:
    """Measure a WAV buffer without retaining or logging its contents."""
    if not audio:
        return SttAudioMetrics()
    try:
        with wave.open(io.BytesIO(audio), "rb") as wf:
            sample_rate = int(wf.getframerate())
            channels = int(wf.getnchannels())
            width = int(wf.getsampwidth())
            nframes = int(wf.getnframes())
            raw = wf.readframes(nframes)
    except Exception:  # noqa: BLE001 - diagnostics must never fail a turn
        return SttAudioMetrics()
    if sample_rate <= 0 or channels <= 0 or nframes <= 0 or not raw:
        return SttAudioMetrics(sample_rate=max(0, sample_rate), channels=max(0, channels))
    dtype = {1: "uint8", 2: "int16", 4: "int32"}.get(width, f"pcm{width * 8}")
    duration = nframes / float(sample_rate)
    if width not in (1, 2, 4):
        return SttAudioMetrics(
            sample_rate=sample_rate,
            channels=channels,
            dtype=dtype,
            duration_s=duration,
        )
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - numpy ships with the speech extra
        return SttAudioMetrics(
            sample_rate=sample_rate,
            channels=channels,
            dtype=dtype,
            duration_s=duration,
        )
    if width == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) * 256.0
    elif width == 2:
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float64)
    else:
        samples = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 65536.0
    usable = (samples.size // channels) * channels
    if usable <= 0:
        return SttAudioMetrics(
            sample_rate=sample_rate,
            channels=channels,
            dtype=dtype,
            duration_s=duration,
        )
    samples = samples[:usable]
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(samples * samples)))
    # Non-silent duration is measured in 64 ms frames (the capture chunk),
    # across all channels, so stereo audio is not counted twice as long.
    frame_frames = max(1, int(round(0.064 * sample_rate)))
    frame_samples = frame_frames * channels
    complete = (samples.size // frame_samples) * frame_samples
    non_silent_frames = 0
    if complete > 0:
        blocks = samples[:complete].reshape(-1, frame_samples)
        block_rms = np.sqrt(np.mean(blocks * blocks, axis=1))
        non_silent_frames = int(np.count_nonzero(block_rms > _STT_NON_SILENT_RMS))
    return SttAudioMetrics(
        sample_rate=sample_rate,
        channels=channels,
        dtype=dtype,
        duration_s=duration,
        peak=peak,
        rms=rms,
        non_silent_s=non_silent_frames * frame_frames / float(sample_rate),
    )


class VoicePipelineStt:
    """STT shim over an existing ``SpeechBackend``.

    It is also the measurement point for the STT handoff: before delegating it
    records privacy-safe level/format facts about the exact WAV bytes the
    recogniser receives, the inference duration, and (on failure) only a coarse
    error category -- never the transcript, samples or an error message.
    """

    def __init__(
        self,
        backend: Any,
        *,
        language: Optional[str] = None,
        hotwords: Optional[str] = None,
    ) -> None:
        self._backend = backend
        self._language = language
        #: Optional per-call vocabulary bias. Barge-in uses it to keep a short
        #: "stop"/"to'xta" from being dropped while the assistant is talking;
        #: backends that do not accept ``hotwords`` simply do not get it.
        self._hotwords = str(hotwords or "").strip()
        self._hotwords_supported: Optional[bool] = None
        #: Measurements from the most recent :meth:`transcribe` call.
        self.last_metrics: SttAudioMetrics = SttAudioMetrics()
        self.last_inference_ms: float = 0.0
        self.last_error_category: str = ""

    def _supports_hotwords(self) -> bool:
        if self._hotwords_supported is None:
            try:
                params = inspect.signature(
                    self._backend.transcribe
                ).parameters.values()
            except (TypeError, ValueError):
                params = ()
            self._hotwords_supported = any(
                param.name == "hotwords"
                or param.kind is inspect.Parameter.VAR_KEYWORD
                for param in params
            )
        return self._hotwords_supported

    def transcribe(self, audio: bytes, *, format: str = "wav") -> Any:
        self.last_metrics = (
            _stt_audio_metrics(audio)
            if str(format).lower().lstrip(".") == "wav"
            else SttAudioMetrics()
        )
        self.last_inference_ms = 0.0
        self.last_error_category = ""
        started = time.perf_counter()
        try:
            kwargs: dict[str, Any] = {
                "format": format,
                "language": self._language or None,
            }
            if self._hotwords and self._supports_hotwords():
                kwargs["hotwords"] = self._hotwords
            return self._backend.transcribe(audio, **kwargs)
        except Exception as exc:
            self.last_error_category = (
                "empty_audio" if not audio else classify_stt_error(exc)
            )
            raise
        finally:
            self.last_inference_ms = (time.perf_counter() - started) * 1000.0


def _audio_payload(result: Any) -> bytes:
    """Extract playable bytes from whatever a TTS backend returned.

    Backends disagree: some return ``bytes``, the project's own
    :class:`~openjarvis.speech.tts.TTSResult` carries ``.audio``, and a raw
    numpy array is possible too. Normalising here is what stops "plays fine in
    chat" from being untrue for the assistant loop -- Kokoro returns a
    ``TTSResult``, and passing that straight to ``play_wav`` raised
    ``TypeError`` instead of speaking.
    """
    if result is None:
        return b""
    if isinstance(result, (bytes, bytearray, memoryview)):
        return bytes(result)
    try:
        import numpy as np
    except ImportError:
        np = None  # type: ignore[assignment]
    # The docstring always promised raw numpy arrays, but only ``result.audio``
    # was inspected: a backend returning a bare ndarray raised TypeError.
    if np is not None and isinstance(result, np.ndarray):
        audio = result
    else:
        audio = getattr(result, "audio", None)
    if isinstance(audio, (bytes, bytearray, memoryview)):
        return bytes(audio)
    if np is not None and isinstance(audio, np.ndarray):
        if audio.ndim > 1:
            if 1 in audio.shape:
                audio = audio.reshape(-1)
            else:
                # Multi-channel raw audio (e.g. shape (samples, channels)) is
                # mixed to mono. The raw playback fallback treats headerless
                # bytes as mono; leaving channels interleaved would halve the
                # apparent rate and play every sample at the wrong pitch.
                audio = audio.mean(axis=1)
        if np.issubdtype(audio.dtype, np.floating):
            # Non-finite samples must never reach the int16 cast: NaN/inf
            # become arbitrary garbage values, which sound like a click or
            # squeal. Treat them as silence.
            if audio.size and not bool(np.all(np.isfinite(audio))):
                audio = np.nan_to_num(
                    audio, copy=True, nan=0.0, posinf=0.0, neginf=0.0
                )
            # Float audio is normally in [-1, 1]. Casting it straight to int16
            # truncates every sample to 0/+-1: silence, clicks or buzz. Scale
            # normalised floats to full scale; if a backend already returned
            # int16-range floats, clip those instead of overflowing.
            peak = float(np.max(np.abs(audio))) if audio.size else 0.0
            values = audio * 32767.0 if peak <= 1.5 else audio
            pcm = np.clip(np.rint(values), -32768, 32767).astype(np.int16)
        else:
            if audio.dtype == np.uint8:
                # Unsigned 8-bit PCM is centred on 128 and spans 256 steps.
                pcm = ((audio.astype(np.int16) - 128) * 256).astype(np.int16)
            else:
                pcm = np.clip(audio, -32768, 32767).astype(np.int16)
        return np.ascontiguousarray(pcm).tobytes()
    raise TypeError(
        f"TTS backend returned {type(result).__name__}, which has no audio bytes"
    )


@dataclass(frozen=True, slots=True)
class TtsStageMetrics:
    """Privacy-safe split of one reply's synthesis and playback time.

    Only durations and coarse tokens: no text, no audio. ``synth_ms`` sums the
    time spent synthesising audio and ``playback_ms`` sums the time the player
    blocked; with lookahead synthesis the two overlap, so their sum can be
    larger than the wall time of the reply. ``synth_status`` is
    ``completed`` / ``failed`` / ``skipped`` and ``playback_status`` is
    ``completed`` / ``interrupted`` / ``failed`` / ``skipped``.

    Mission 9a adds two monotonic marks for the first chunk of the reply:
    ``first_chunk_synth_ms`` is how long the first chunk took to synthesise
    and ``player_start_ms`` is the time from the start of that synthesis to
    the moment the audio player started the first chunk (synthesis plus any
    device setup). Both are durations only, never text or audio.
    """

    synth_ms: float = 0.0
    playback_ms: float = 0.0
    synth_status: str = "skipped"
    playback_status: str = "skipped"
    first_chunk_synth_ms: float = 0.0
    player_start_ms: float = 0.0


class VoicePipelineTts:
    """TTS shim that also drives the half-duplex interlock.

    Playback is bracketed by ``begin_speaking``/``end_speaking`` so capture is
    refused for the duration *and* the tail -- even if synthesis or playback
    raises, because every exit path goes through ``end_speaking``.

    The configured voice is **not** implicit. ``voice_id``/``speed`` default to
    ``None`` (backend default), and the caller passes what
    ``speech._tts_discovery.voice_preferences`` resolved. Keyword arguments are
    filtered against the backend's ``synthesize`` signature, so a backend that
    only accepts ``text`` keeps working instead of raising ``TypeError``.

    ``fallback_backends`` are tried in order when the primary backend fails to
    synthesize. This mirrors ``cli._voice_chat.speak``: a voice assistant that
    goes mute because one backend broke is worse than one that speaks with a
    substitute voice.
    """

    def __init__(
        self,
        backend: Any,
        *,
        half_duplex: Optional[HalfDuplexController] = None,
        session: Any = None,
        player: Optional[Callable[[bytes], None]] = None,
        voice_id: Optional[str] = None,
        speed: Optional[float] = None,
        output_format: str = "wav",
        fallback_backends: Optional[list[Any]] = None,
        cache_short_utterances: bool = True,
        barge_in: Any = None,
        output_device: Any = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._backend = backend
        self._half_duplex = half_duplex
        self._session = session
        self._player = player
        self._voice_id = voice_id
        self._speed = speed
        self._output_format = output_format
        #: Optional PortAudio output index/name. ``None`` keeps the host default
        #: (what the working AirPods path already uses). Only forwarded when set
        #: so a host without an explicit output choice behaves byte-for-byte as
        #: before.
        self._output_device = output_device
        self._fallbacks = list(fallback_backends or ())
        #: Interruption monitor. ``None`` means barge-in is not configured, and
        #: the shim behaves exactly as before: playback is not interruptible.
        self._barge_in = barge_in
        #: Set by :meth:`request_stop`; cleared at the start of every speech
        #: window so a stop from the previous reply cannot mute the next one.
        self._stop = threading.Event()
        self._stop_reason = ""
        self._stop_lock = threading.Lock()
        #: True between ``speech_window`` entry and exit. A stop request that
        #: arrives when no window is open has nothing to interrupt and is
        #: ignored, so a transcription finishing after playback cannot
        #: retroactively mark a fully spoken reply as interrupted.
        self._window_open = False
        #: The text currently being spoken, read by the monitor to reject the
        #: speaker's own words leaking back into the microphone.
        self._current_text = ""
        #: Recent spoken chunks from this reply. The echo judge runs after a
        #: slow transcription, by which time the current chunk may have moved
        #: on (or be empty between streamed batches); a short rolling history
        #: keeps the words that were actually audible when the user said
        #: "stop". In-memory only, cleared at the start of each reply window.
        self._recent_text: list[str] = []
        self._recent_lock = threading.Lock()
        #: Outer-window bookkeeping. Streamed replies call ``speak_chunks``
        #: once per sentence batch; nesting keeps one monitor and one
        #: half-duplex bracket across the whole reply instead of reopening and
        #: closing them between batches.
        self._window_depth = 0
        self._window_monitoring = False
        self._window_monitor: Any = None
        #: Backend that actually produced the last utterance. ``None`` before
        #: the first successful speak; tests and status reporting read it.
        self.last_backend_id: Optional[str] = None
        #: True when the last utterance came from a fallback backend.
        self.used_fallback = False
        #: The confirmation phrase ("Yes?") is synthesised on **every** wake and
        #: never changes: measured 0.55 s per wake on this CPU backend, all of it
        #: spent before capture can begin. Only very short, fixed utterances are
        #: cached, so a real answer is always freshly synthesised.
        self._cache: Optional[_ShortUtteranceCache] = (
            _ShortUtteranceCache() if cache_short_utterances else None
        )
        #: One worker for lookahead synthesis while a chunk is playing. Created
        #: lazily so an unused shim (tests, a status check) starts no thread.
        self._render_pool: Optional[ThreadPoolExecutor] = None
        #: Monotonic clock for the stage split. Injectable so tests can assert
        #: exact durations; production uses the real clock.
        self._now: Callable[[], float] = clock if clock is not None else time.monotonic
        #: Per-turn measurements of synthesis and playback (numbers only). Read
        #: by the session manager after the reply; reset at the start of every
        #: turn so the wake acknowledgement never counts against an answer.
        self._stage_lock = threading.Lock()
        self._stage_metrics = TtsStageMetrics()
        #: Monotonic origin of the first chunk render of this turn, used to
        #: measure player start without counting confirmation playback.
        self._first_render_started_at: Optional[float] = None
        self._first_chunk_recorded = False
        self._player_start_recorded = False
        #: Which stage raised the most recent error: ``"synth"`` or
        #: ``"playback"``. A failure is reported by exception; this says where.
        self._last_error_stage = ""

    # -- stage measurements ------------------------------------------------

    def reset_metrics(self) -> None:
        """Forget the previous turn's synthesis/playback measurements."""
        with self._stage_lock:
            self._stage_metrics = TtsStageMetrics()
            self._first_render_started_at = None
            self._first_chunk_recorded = False
            self._player_start_recorded = False
            self._last_error_stage = ""

    @property
    def last_metrics(self) -> TtsStageMetrics:
        """Measured synthesis/playback split of the current turn so far."""
        with self._stage_lock:
            return self._stage_metrics

    @property
    def last_error_stage(self) -> str:
        """``"synth"`` or ``"playback"`` for the last failure, else ``""``."""
        with self._stage_lock:
            return self._last_error_stage

    def _add_synth(self, elapsed_ms: float, ok: bool) -> None:
        with self._stage_lock:
            metrics = self._stage_metrics
            status = "completed" if ok else "failed"
            if metrics.synth_status == "failed":
                status = "failed"
            elapsed_ms = max(0.0, elapsed_ms)
            updates: dict[str, Any] = {
                "synth_ms": metrics.synth_ms + elapsed_ms,
                "synth_status": status,
            }
            # The first completed (or failed) render of the turn is the first
            # chunk's synthesis; lookahead renders start only after it returns.
            if not self._first_chunk_recorded:
                self._first_chunk_recorded = True
                updates["first_chunk_synth_ms"] = elapsed_ms
            self._stage_metrics = replace(metrics, **updates)
            if not ok:
                self._last_error_stage = "synth"

    def _mark_player_started(self) -> None:
        """Record when the player first started this turn's first chunk.

        The origin is the start of the first chunk render, so the mark covers
        synthesis plus player setup. It is a duration only; no audio is kept.
        """
        with self._stage_lock:
            if self._player_start_recorded:
                return
            origin = self._first_render_started_at
            if origin is None:
                return
            self._player_start_recorded = True
            elapsed_ms = max(0.0, (self._now() - origin) * 1000.0)
            self._stage_metrics = replace(
                self._stage_metrics, player_start_ms=elapsed_ms
            )

    def _add_playback(self, elapsed_ms: float, status: str) -> None:
        with self._stage_lock:
            metrics = self._stage_metrics
            final = status
            if metrics.playback_status == "failed":
                final = "failed"
            self._stage_metrics = replace(
                metrics,
                playback_ms=metrics.playback_ms + max(0.0, elapsed_ms),
                playback_status=final,
            )
            if status == "failed":
                self._last_error_stage = "playback"

    # -- interruption ------------------------------------------------------

    def attach_barge_in(self, monitor: Any) -> None:
        """Attach an interruption monitor. ``None`` disables barge-in."""
        self._barge_in = monitor

    @property
    def current_text(self) -> str:
        """The text being spoken right now, or ``""`` between utterances."""
        return self._current_text

    @property
    def recent_text(self) -> str:
        """Rolling text of recently spoken chunks in the current reply.

        Barge-in reads this after transcription finishes so echo matching sees
        the words that were audible when the user spoke, not only whatever
        chunk happens to be current seconds later.
        """
        with self._recent_lock:
            return " ".join(self._recent_text)

    def _remember_spoken(self, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            return
        with self._recent_lock:
            self._recent_text.append(cleaned)
            while len(self._recent_text) > 6 or (
                len(self._recent_text) > 1
                and sum(len(part) for part in self._recent_text) > 1600
            ):
                self._recent_text.pop(0)

    def _clear_recent_spoken(self) -> None:
        with self._recent_lock:
            self._recent_text.clear()

    def request_stop(self, *, reason: str = "barge-in") -> bool:
        """Ask the current utterance to stop. Safe from any thread.

        Returns ``True`` when a speech window was open, so a caller can tell
        "stopped the reply" from "nothing was playing". Playback polls the flag
        and halts within one poll interval; the chunk loop drops any queued
        chunk. This never raises -- it is called from the monitor's worker.

        A request outside a window is deliberately ignored: the audio has
        already finished, so setting the flag would only make the session
        report a completed reply as cancelled.
        """
        if not self._window_open:
            return False
        with self._stop_lock:
            self._stop_reason = reason
        self._stop.set()
        return True

    @property
    def stop_requested(self) -> bool:
        return self._stop.is_set()

    @property
    def stop_reason(self) -> str:
        with self._stop_lock:
            return self._stop_reason

    def clear_stop(self) -> None:
        """Forget a previous interruption. Called at the start of each window."""
        self._stop.clear()
        with self._stop_lock:
            self._stop_reason = ""

    def _ensure_pool(self) -> ThreadPoolExecutor:
        if self._render_pool is None:
            self._render_pool = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="openjarvis-tts-render"
            )
        return self._render_pool

    def speak(
        self,
        text: str,
        *,
        voice_id: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> None:
        """Synthesize and play *text*. Returns only after playback finished.

        The player is synchronous (``play_wav`` blocks on ``sd.wait()``), so
        when this returns the audio has genuinely ended. That fact is reported
        to the interlock through ``completed=``; otherwise the interlock would
        start a fresh reverberation tail *after* the sound had already
        finished, and the capture that follows a confirmation phrase would be
        refused every time.

        Long replies are spoken in sentence-sized chunks (see
        :func:`~openjarvis.speech._sentence_chunks.chunk_reply`). That does not
        make the *first* sound arrive sooner -- the text is already complete
        when this is called -- but it stops one bad backend call from silencing
        the whole reply, and it means the interlock's end-of-speech tail is
        measured from the last real chunk rather than a long synthesised blob.
        For speaking *while generating*, use :meth:`speak_chunks`.

        This never caches: the same text spoken twice may legitimately need
        different audio, and a reply depends on the question. Fixed phrases use
        :meth:`speak_fixed`.
        """
        self.speak_chunks(chunk_reply(text) or [text], voice_id=voice_id, speed=speed)

    def speak_fixed(
        self,
        text: str,
        *,
        voice_id: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> None:
        """Speak a phrase the caller promises is **verbatim and repeatable**.

        Only for fixed acknowledgements such as the wake confirmation, which is
        identical on every turn. On this host synthesising it costs ~0.53 s per
        wake, all before the microphone opens, so the audio is reused.

        This is an explicit opt-in rather than a length heuristic on purpose: a
        heuristic cannot tell "Yes?" from "What time is it?", and caching the
        second would repeat a stale clock reading forever. A long phrase is
        still refused, so a caller cannot accidentally pin a real answer.

        The half-duplex interlock is held exactly as in :meth:`speak`: the
        confirmation's reverberation tail is what the capture window after it
        waits for.

        Barge-in is **off** for a fixed acknowledgement: a sub-second "Yes?" is
        over before an interruption could be recognised, and opening the
        microphone for it would only add device churn.
        """
        with self.speech_window(barge_in=False):
            self._synthesize_and_play(
                text,
                voice_id=voice_id,
                speed=speed,
                cacheable=True,
            )

    def speak_chunks(
        self,
        chunks: Iterable[str],
        *,
        voice_id: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> None:
        """Synthesize and play each chunk in order, inside one speech window.

        Synthesis of chunk *n+1* runs **while chunk n is playing**. Measured on
        this host, a three-chunk reply took 19.94 s sequentially (5.45 s of
        synthesis + 14.30 s of playback) but is bounded by playback alone when
        overlapped, saving ~5 s of time the microphone spends closed.

        Only one chunk of lookahead is kept. Playback is ~2-3x slower than
        synthesis here, so a longer queue would only add memory and latency
        without any gain, and out-of-order output is never possible this way.

        The interlock brackets the *whole* sequence, not each chunk: releasing
        it between chunks would open the microphone mid-reply and let the
        assistant transcribe its own voice. Every exit path still releases it
        exactly once.
        """
        # A punctuation-only fragment ("...", "—", a markdown rule) has no
        # words to say; handing it to a TTS model can produce a click or squeak
        # instead of speech. Skip it rather than synthesising noise.
        ordered = [
            c for c in chunks if c and c.strip() and any(ch.isalnum() for ch in c)
        ]
        if not ordered:
            return

        voice = voice_id if voice_id is not None else self._voice_id
        rate = speed if speed is not None else self._speed

        with self.speech_window():
            if self._stop.is_set():
                return
            # Synthesize the first chunk before playing anything, so a total
            # backend failure raises here rather than after partial speech.
            pending: Optional[Future] = None
            audio = self._render(ordered[0], voice_id=voice, speed=rate)

            for index, chunk in enumerate(ordered):
                # A stop request may arrive before the chunk is reached, which is
                # the buffered-audio case: those bytes are never played at all.
                if self._stop.is_set():
                    break
                self._current_text = chunk
                self._remember_spoken(chunk)
                # Start the next chunk rendering while this one plays. A single
                # worker keeps backend access serialized.
                if index + 1 < len(ordered):
                    pending = self._render_async(
                        ordered[index + 1], voice_id=voice, speed=rate
                    )
                # A backend that returns no audio (a stub, or a silent result)
                # must not be handed to the player at all.
                if audio and not self._play(audio):
                    break
                if pending is not None:
                    audio = self._resolve(pending)
                    pending = None
            self._current_text = ""

    def _render(
        self, text: str, *, voice_id: Optional[str], speed: Optional[float]
    ) -> bytes:
        """Synthesize *text* to audio bytes, trying fallbacks. May raise."""
        candidates = [self._backend, *self._fallbacks]
        errors: list[str] = []
        started = self._now()
        with self._stage_lock:
            if self._first_render_started_at is None:
                self._first_render_started_at = started
        ok = False

        try:
            for index, backend in enumerate(candidates):
                try:
                    raw = self._synthesize_with(
                        backend, text, voice_id=voice_id, speed=speed
                    )
                    # Conversion is part of "did this backend work": an object
                    # without audio bytes is a backend failure, not a crash.
                    audio = _audio_payload(raw)
                except Exception as exc:  # noqa: BLE001 - try the next backend
                    errors.append(f"{type(exc).__name__}: {exc}")
                    logger.warning(
                        "TTS backend %r failed (%s); trying the next available backend",
                        getattr(backend, "backend_id", type(backend).__name__),
                        exc,
                    )
                    continue
                self.last_backend_id = getattr(
                    backend, "backend_id", type(backend).__name__
                )
                self.used_fallback = index > 0
                ok = True
                return audio

            raise RuntimeError("all TTS backends failed: " + "; ".join(errors))
        finally:
            # Measured even when every backend failed, so a broken TTS shows
            # how long it spent before failing. Lookahead renders run on the
            # worker thread and accumulate here too.
            self._add_synth((self._now() - started) * 1000.0, ok)

    def synthesize_and_play(
        self,
        text: str,
        *,
        voice_id: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> None:
        """Synthesize and play one chunk **without** touching the interlock.

        Only valid inside :meth:`speech_window`. Streaming needs this split: the
        chunks are produced over several seconds, but the microphone must stay
        refused for the whole reply -- bracketing each chunk would open it between
        sentences and let the assistant transcribe its own voice.
        """
        self._synthesize_and_play(
            text,
            voice_id=voice_id if voice_id is not None else self._voice_id,
            speed=speed if speed is not None else self._speed,
        )

    @contextmanager
    def reply_window(self) -> Iterator[None]:
        """Keep one barge-in window open for a whole streamed reply.

        ``VoiceSessionManager`` hands one sentence batch at a time to
        :meth:`speak_chunks` while generation continues. Wrapping the whole
        reply in this context means a "stop" recognised while no audio is
        playing (for example while the next sentence is being generated) still
        reaches :meth:`request_stop`, and the stop flag is not cleared between
        batches. Nested :meth:`speech_window` calls join this outer window.
        """
        with self.speech_window():
            yield

    @contextmanager
    def speech_window(self, *, barge_in: bool = True) -> Iterator[None]:
        """Hold the half-duplex interlock across a sequence of chunks.

        When a monitor is attached and *barge_in* is true, the interruption
        window opens and closes with the outermost context: monitoring never
        outlives the utterance, so the microphone cannot be held by a forgotten
        thread. Nested contexts join the outer window instead of restarting the
        monitor or clearing a stop request received between streamed batches.

        ``completed`` is passed to the interlock only when the audio genuinely
        played out. An interrupted utterance ended mid-word, so the reverberation
        tail is armed exactly as for any other cut-off playback -- the
        microphone must not re-open on the speaker's decaying tail.
        """
        if self._window_depth > 0:
            self._window_depth += 1
            try:
                yield
            finally:
                self._window_depth -= 1
            return

        completed = False
        monitor = self._barge_in if barge_in else None
        self.clear_stop()
        self._clear_recent_spoken()
        self._window_open = True
        self._window_depth = 1
        self._window_monitoring = False
        self._window_monitor = monitor
        if self._half_duplex is not None:
            self._half_duplex.begin_speaking()
        try:
            if monitor is not None:
                # A monitor that cannot listen is not fatal: the reply still
                # plays, it is simply not interruptible. ``start`` records why.
                self._window_monitoring = bool(
                    monitor.start(on_interrupt=self.request_stop)
                )
            yield
            completed = True
        finally:
            # The outer window ends the moment playback returns; teardown is
            # not part of it. Closing it first means a transcription that
            # finishes during ``monitor.stop()`` cannot mark the finished reply
            # as interrupted.
            self._window_depth = 0
            self._window_open = False
            if self._window_monitoring:
                self._window_monitoring = False
                try:
                    monitor.stop()  # type: ignore[union-attr]
                except Exception:  # noqa: BLE001 - teardown must release the mic
                    logger.debug("barge-in stop failed", exc_info=True)
            self._window_monitor = None
            self._current_text = ""
            # Always release, even on synthesis or playback failure, so a
            # broken speaker cannot leave the microphone permanently refused.
            # A failure keeps the historical tail: playback may have been cut
            # off mid-word, and the speaker may still be ringing.
            if self._half_duplex is not None:
                self._half_duplex.end_speaking(
                    completed=completed and not self._stop.is_set()
                )

    def wait_until_capturable(self, *, timeout: Optional[float] = None) -> bool:
        """Block until the interlock allows capture. True when it does.

        A TTS shim with no interlock is trivially capturable, so this returns
        ``True`` rather than making callers special-case it.
        """
        if self._half_duplex is None:
            return True
        return self._half_duplex.wait_until_capturable(timeout=timeout)

    @property
    def is_speaking(self) -> bool:
        return bool(self._half_duplex is not None and self._half_duplex.is_speaking)

    def _synth_kwargs(
        self, backend: Any, *, voice_id: Optional[str], speed: Optional[float]
    ) -> dict[str, Any]:
        """Return only the keywords *backend*'s ``synthesize`` accepts."""
        wanted: dict[str, Any] = {"output_format": self._output_format}
        if voice_id:
            wanted["voice_id"] = voice_id
        if speed is not None:
            wanted["speed"] = speed

        synth = getattr(backend, "synthesize", None)
        if not callable(synth):
            return {}
        try:
            params = inspect.signature(synth).parameters
        except (TypeError, ValueError):
            return {}
        if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return wanted
        return {key: value for key, value in wanted.items() if key in params}

    def _synthesize_with(self, backend: Any, text: str, *, voice_id, speed) -> Any:
        kwargs = self._synth_kwargs(backend, voice_id=voice_id, speed=speed)
        if self._session is not None and hasattr(self._session, "synthesize"):
            return self._session.synthesize(backend, text, kwargs)
        if hasattr(backend, "synthesize"):
            return backend.synthesize(text, **kwargs)
        raise RuntimeError("TTS backend cannot synthesize")

    def _render_async(
        self, text: str, *, voice_id: Optional[str], speed: Optional[float]
    ) -> "Future[bytes]":
        """Start rendering *text* on the single render executor.

        One worker, not a pool: the backend (torch/Kokoro) is not guaranteed to
        be thread-safe, and there is only ever one chunk of lookahead.
        """
        return self._ensure_pool().submit(
            self._render, text, voice_id=voice_id, speed=speed
        )

    @staticmethod
    def _resolve(future: "Future[bytes]") -> bytes:
        """Wait for a render, re-raising the backend error in the caller."""
        return future.result()

    def _synthesize_and_play(
        self,
        text: str,
        *,
        voice_id: Optional[str] = None,
        speed: Optional[float] = None,
        cacheable: bool = False,
    ) -> None:
        # A fixed phrase repeated every turn (the wake confirmation) is served
        # from cache: synthesising it costs ~0.55 s on every wake before the
        # microphone even opens, and the result cannot have changed.
        reuse = (
            cacheable
            and self._cache is not None
            and self._cache.is_cacheable(text, voice_id=voice_id, speed=speed)
        )
        if reuse:
            cached = self._cache.get(text, voice_id=voice_id, speed=speed)
            if cached is not None:
                self.last_backend_id = cached.backend_id
                self.used_fallback = cached.used_fallback
                self._current_text = text
                self._remember_spoken(text)
                self._play(cached.audio)
                return

        candidates = [self._backend, *self._fallbacks]
        errors: list[str] = []
        audio: bytes = b""

        for index, backend in enumerate(candidates):
            try:
                raw = self._synthesize_with(
                    backend, text, voice_id=voice_id, speed=speed
                )
                audio = _audio_payload(raw)
            except Exception as exc:  # noqa: BLE001 - try the next backend
                errors.append(f"{type(exc).__name__}: {exc}")
                logger.warning(
                    "TTS backend %r failed (%s); trying the next available backend",
                    getattr(backend, "backend_id", type(backend).__name__),
                    exc,
                )
                continue
            backend_id = getattr(backend, "backend_id", type(backend).__name__)
            self.last_backend_id = backend_id
            self.used_fallback = index > 0
            if audio and reuse:
                self._cache.put(
                    text,
                    _CachedAudio(
                        audio=audio,
                        backend_id=backend_id,
                        used_fallback=self.used_fallback,
                    ),
                    voice_id=voice_id,
                    speed=speed,
                )
            break
        else:
            raise RuntimeError("all TTS backends failed: " + "; ".join(errors))

        if not audio:
            return

        self._current_text = text
        self._remember_spoken(text)
        self._play(audio)

    def _play(self, audio: bytes) -> bool:
        """Play *audio*, returning False when a stop request interrupted it.

        The injected player is the test seam and is assumed blocking; the real
        path goes through :func:`~openjarvis.speech.voice_io.play_wav`, which
        polls ``self._stop`` so "stop" ends the audio rather than the sentence.
        """
        if self._stop.is_set():
            return False
        player = self._player
        started = self._now()
        status = "failed"
        try:
            if player is None:
                from openjarvis.speech.voice_io import play_wav

                finished = play_wav(
                    audio,
                    stop_event=self._stop,
                    device=self._output_device,
                    on_started=self._mark_player_started,
                )
                ok = bool(finished) and not self._stop.is_set()
            else:
                # The test/injected player is synchronous; its start is now.
                self._mark_player_started()
                player(audio)
                ok = not self._stop.is_set()
            status = "completed" if ok else "interrupted"
            return ok
        finally:
            # Player time only; synthesis of the same chunk is counted in
            # ``_render``. A raised player is recorded as a playback failure.
            self._add_playback((self._now() - started) * 1000.0, status)


@dataclass(frozen=True, slots=True)
class _CachedAudio:
    """Synthesised audio for one short utterance, with its provenance."""

    audio: bytes
    backend_id: str
    used_fallback: bool


class _ShortUtteranceCache:
    """Bounded LRU cache for repeated short phrases.

    Only fixed phrases are worth caching: the wake confirmation is the same two
    characters on every turn, and re-synthesising it costs ~0.55 s before the
    microphone even opens. The size limit is deliberately small (a handful of
    phrases) and the length limit prevents an actual answer from being pinned --
    a reply depends on what was just asked, so serving a stale one would be wrong.
    """

    #: Hard guard against pinning a real answer. The caller already promised the
    #: phrase is fixed (:meth:`VoicePipelineTts.speak_fixed`); this stops a misuse
    #: from caching something that is plausibly a genuine reply. A fixed
    #: acknowledgement is a few words ("Yes?", "One moment."), so 24 characters
    #: is generous while excluding even a one-clause answer.
    MAX_CHARS = 24
    MAX_ENTRIES = 16

    def __init__(self) -> None:
        self._entries: "OrderedDict[tuple[str, str, float], _CachedAudio]" = (
            OrderedDict()
        )
        self._lock = threading.Lock()

    def is_cacheable(
        self, text: str, *, voice_id: Optional[str], speed: Optional[float]
    ) -> bool:
        del voice_id, speed  # part of the key; only the length is checked here
        cleaned = (text or "").strip()
        return bool(cleaned) and len(cleaned) <= self.MAX_CHARS

    def get(
        self, text: str, *, voice_id: Optional[str], speed: Optional[float]
    ) -> Optional[_CachedAudio]:
        key = self._key(text, voice_id, speed)
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
            return entry

    def put(
        self,
        text: str,
        entry: _CachedAudio,
        *,
        voice_id: Optional[str],
        speed: Optional[float],
    ) -> None:
        key = self._key(text, voice_id, speed)
        with self._lock:
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > self.MAX_ENTRIES:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    @staticmethod
    def _key(
        text: str, voice_id: Optional[str], speed: Optional[float]
    ) -> tuple[str, str, float]:
        # The voice and speed change the audio, so they are part of the key.
        return (" ".join((text or "").split()), voice_id or "", speed or 0.0)


@dataclass(frozen=True, slots=True)
class PipelineHealth:
    """Non-invasive readiness report. Never opens a device."""

    stt_ready: bool
    tts_ready: bool
    detector_ready: bool
    microphone_resolved: bool
    detail: str = ""


def build_health_report(
    *,
    stt_ready: bool,
    tts_ready: bool,
    detector_ready: bool,
    manager: Optional[AudioDeviceManager] = None,
) -> PipelineHealth:
    """Assemble a health report using read-only inspection only."""
    resolved = False
    detail = ""
    try:
        info = (manager or AudioDeviceManager()).describe()
        resolved = info.resolved
        if not resolved:
            detail = info.error
    except Exception as exc:  # noqa: BLE001 - health must never raise
        detail = f"{type(exc).__name__}: {exc}"

    return PipelineHealth(
        stt_ready=stt_ready,
        tts_ready=tts_ready,
        detector_ready=detector_ready,
        microphone_resolved=resolved,
        detail=detail,
    )


__all__ = [
    "CaptureCancelled",
    "GuardedMicrophoneCapture",
    "HalfDuplexController",
    "PipelineHealth",
    "PlaybackInProgress",
    "SleepClock",
    "VoicePipelineStt",
    "VoicePipelineTts",
    "build_health_report",
]
