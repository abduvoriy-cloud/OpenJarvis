"""Continuous, explicitly-started wake-word listening.

The session manager (:mod:`openjarvis.speech._voice_session`) decides *what*
happens in a turn. This module owns the thing that keeps going between turns:
the audio stream that feeds the detector, and the handoff of microphone
ownership when a detection turns into a capture.

Why a class and not a loop inside the CLI
-----------------------------------------
A wake-word listener is not a single bounded read. It must:

* hold :data:`microphone_guard` while its stream is open, and **give that
  ownership up before** the turn's capture opens its own stream -- otherwise
  ``GuardedMicrophoneCapture`` fails with ``AudioDeviceUnavailable('held')``;
* keep its detector warm across turns instead of paying the ONNX cold load on
  every utterance;
* be stoppable between frames, without a thread or a daemon that can outlive
  the user's ``Ctrl+C``.

Doing that inline in the CLI made the ownership bug inevitable: the listen
command had no way to say "release now". Here the stream is a context manager
inside :meth:`listen_until_detection`, so the release is structural.

Nothing in this module opens a device at import time. ``sounddevice`` is
imported inside :meth:`_open_stream`, and the detector is injected, so the
whole class is testable with fakes and never starts listening unless called.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

#: Owners used with ``microphone_guard``. Distinct names make ``wake status``
#: and a leaked lock intelligible: "who is holding the microphone?" answers
#: "the listener" or "a command capture", not just "someone".
LISTENER_OWNER = "wake-listener"
CAPTURE_OWNER = "wake-command"

#: Detector frame sizing is owned by the detector module (80 ms / 16 kHz).
_SAMPLE_RATE = 16000


class _ResampledStream:
    """Wrap a native-rate stream so reads stay exact 16 kHz mono detector frames.

    The detector's frame contract never changes: each ``read(frames)`` still
    yields ``frames * 2`` bytes of 16 kHz mono int16. Only the *device* side is
    opened at the rate and channel count PortAudio validated; when that differs
    from 16 kHz mono the payload is downmixed/resampled (the same converter
    command capture uses). Hosts that reject 16 kHz would otherwise fail to
    listen at all.
    """

    def __init__(
        self,
        stream: Any,
        sample_rate: float,
        channels: int,
        target_rate: int,
        out_samples: int,
    ) -> None:
        self._stream = stream
        self._rate = float(sample_rate)
        self._channels = int(channels)
        self._target = int(target_rate)
        self._out_samples = int(out_samples)
        self._native_chunk = max(1, int(round(out_samples * self._rate / self._target)))

    @property
    def read_available(self) -> int:
        """Target-rate frames that can be read without blocking.

        One call to :meth:`read` needs ``_native_chunk`` native frames, so only
        report a full target frame once that many are available. Exposes the
        underlying stream's property only when it has one."""
        available = int(self._stream.read_available)
        if available >= self._native_chunk:
            return self._out_samples
        return 0

    def __enter__(self) -> "_ResampledStream":
        self._stream.__enter__()
        return self

    def __exit__(self, *exc_info: Any) -> Any:
        return self._stream.__exit__(*exc_info)

    def read(self, frames: int) -> tuple[bytes, Any]:
        from openjarvis.speech._voice_pipeline import _to_pipeline_format

        raw, overflow = self._stream.read(self._native_chunk)
        payload = bytes(raw)
        if payload:
            payload = _to_pipeline_format(
                payload, self._rate, self._channels, self._target
            )
        return payload, overflow


def _read_available(stream: Any) -> Optional[int]:
    """Target-rate frames available without blocking, or None when unsupported.

    Real ``sounddevice`` streams expose ``read_available`` as a property. Test
    doubles with only ``read(n)`` return None and keep the blocking path.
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


class ListenerUnavailable(RuntimeError):
    """Raised when the microphone or the detector cannot be used at all."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


#: Reason fragments that indicate a microphone held by another component/app
#: or a momentarily unavailable device -- worth a bounded retry rather than
#: immediately ending the session as DEGRADED. Detector/model failures are
#: deliberately excluded: reloading a broken model will not fix itself.
_TRANSIENT_LISTENER_HINTS = (
    "busy",
    "in use",
    "unavailable",
    "temporarily",
    "portaudio",
    "timed out",
    "timeout",
)


def is_transient_listener_error(reason: str) -> bool:
    """True when a ``ListenerUnavailable`` reason may clear after a backoff."""
    text = str(reason or "").lower()
    if not text:
        return False
    if "detector" in text or "model" in text:
        return False
    return any(hint in text for hint in _TRANSIENT_LISTENER_HINTS)


class WakeListener:
    """Owns the listening stream and detector across many turns.

    Parameters
    ----------
    detector:
        Anything implementing ``process(frame) -> DetectionResult``. Injected
        so tests never need ONNX or a microphone.
    device_manager:
        Optional :class:`AudioDeviceManager`; defaults to one for the host
        default input.
    guard:
        Optional guard override. ``None`` resolves the live process-wide
        :data:`microphone_guard` at open time, so a reloaded module is honoured.
    device:
        PortAudio device index, or ``None`` for the host default.
    stream_factory:
        Test seam. ``(blocksize) -> context manager yielding objects with
        ``read(n)``. Defaults to a real ``sd.RawInputStream``.
    reset_between_calls:
        Clear the detector's rolling state at the start of every
        :meth:`listen_until_detection`. See :meth:`_reset_detector`; leave this
        on unless a caller has another reset boundary.

    Reset boundary
    --------------
    A detector keeps the audio it has already scored -- openWakeWord retains up
    to 10 s of raw audio and its feature history (``AudioFeatures`` in
    ``openwakeword/utils.py``). Detection fires while the wake word is still the
    newest thing in that buffer, so simply *pausing* to run a turn and resuming
    makes the very next frame score the tail of the very same "Hey Jarvis".

    Measured on the real installed ONNX model with one clip then digital
    silence: ten detections, one frame apart, from a single utterance. Without
    a reset boundary that is a self-sustaining wake cascade, not a duplicate
    notification.

    The reset therefore belongs here, at the single place where listening
    resumes, rather than in each caller. It runs while this listener holds the
    microphone guard, before the stream opens, so it cannot overlap another
    listener and no inference is in flight (``listen_until_detection`` is the
    only caller of ``process`` and it is still on this stack below this point).
    """

    def __init__(
        self,
        detector: Any,
        *,
        device_manager: Any = None,
        guard: Any = None,
        device: Optional[int] = None,
        stream_factory: Optional[Callable[[int], Any]] = None,
        reset_between_calls: bool = True,
        poll_interval: float = 0.01,
        stall_timeout: float = 5.0,
        on_stream_open: Optional[Callable[[], None]] = None,
        open_attempts: int = 3,
        open_backoff_seconds: float = 0.15,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._detector = detector
        self._device_manager = device_manager
        self._guard = guard
        self._device = device
        self._stream_factory = stream_factory
        self._reset_between_calls = reset_between_calls
        self._poll_interval = max(0.001, float(poll_interval))
        self._stall_timeout = max(0.0, float(stall_timeout))
        #: Bounded retry for a microphone that another application holds
        #: momentarily at open time. Non-transient errors fail immediately.
        self._open_attempts = max(1, int(open_attempts))
        self._open_backoff_seconds = max(0.0, float(open_backoff_seconds))
        self._sleeper = sleeper
        #: Called once, after the first real microphone stream has opened.
        #: Hosts use this to report LISTENING_READY from a device fact instead
        #: of from "about to try to open".
        self._on_stream_open = on_stream_open
        self._stream_opened_once = False
        self._prepare_lock = threading.RLock()
        self._prepared = False
        self._frames_scored = 0
        self._resets = 0
        #: Highest detector score in the most recent listen call. Lets a
        #: missed wake be diagnosed (near-miss vs detector not scoring) without
        #: lowering the threshold blindly.
        self._peak_score = 0.0
        #: Input-loss counters. Both are audio that will never be scored, so a
        #: missed wake caused by the host can be told apart from a missed wake
        #: caused by the listener not running.
        self._overflows = 0
        self._short_reads = 0
        #: Streams abandoned because the host stopped delivering frames.
        self._stream_reopens = 0

    # -- introspection -----------------------------------------------------

    @property
    def frames_scored(self) -> int:
        return self._frames_scored

    @property
    def overflows(self) -> int:
        """Reads where PortAudio reported dropped input frames.

        ``RawInputStream.read`` returns ``(buffer, overflow)`` and a ``True``
        flag means the host discarded audio between reads -- the device could
        not keep up, or the process stalled. Ignoring the flag (as this module
        did) makes dropped audio invisible: the user hears nothing, the log
        says "no wake word", and the two are indistinguishable.
        """
        return self._overflows

    @property
    def short_reads(self) -> int:
        """Reads that did not fill one detector frame and were skipped.

        Skipping is correct -- a fabricated frame would be scored as speech --
        but it is also lost audio, so it is counted rather than silently
        dropped on the floor.
        """
        return self._short_reads

    @property
    def audio_gaps(self) -> int:
        """Total input-loss events. ``0`` means every read was scored."""
        return self._overflows + self._short_reads

    @property
    def resets(self) -> int:
        """How many times the detector's rolling state has been cleared."""
        return self._resets

    @property
    def peak_score(self) -> float:
        """Highest score seen during the most recent listen call."""
        return self._peak_score

    @property
    def stream_reopens(self) -> int:
        """How many times a stalled listening stream was closed and reopened.

        A stream that stops delivering frames (for example across a host
        Modern Standby transition) is indistinguishable from silence when read
        blocking, so it is detected by polling ``read_available`` and reopened.
        """
        return self._stream_reopens

    def _resolve_guard(self) -> Any:
        if self._guard is not None:
            return self._guard
        from openjarvis.speech import _audio_device

        return _audio_device.microphone_guard

    @property
    def frame_bytes(self) -> int:
        """Bytes per detector step, asked of the detector when possible."""
        from openjarvis.speech._openwakeword import OPENWAKEWORD_FRAME_BYTES

        declared = getattr(self._detector, "frame_bytes", None)
        if isinstance(declared, int) and declared > 0:
            return declared
        return OPENWAKEWORD_FRAME_BYTES

    # -- stream ------------------------------------------------------------

    def _open_stream(self, blocksize: int) -> Any:
        """Return the context manager for one listening stream.

        The openWakeWord model needs exactly 16 kHz mono ``int16`` and short
        reads are skipped rather than padded. The *device* is opened with the
        format PortAudio validated (via the shared manager) and converted to
        that contract when the host rejects 16 kHz mono, so the detector always
        receives exact frames rather than a different rate.
        """
        if self._stream_factory is not None:
            return self._stream_factory(blocksize)
        import sounddevice as sd

        from openjarvis.speech._audio_device import (
            AudioDeviceManager,
            open_raw_input_stream,
        )

        stream_rate = float(_SAMPLE_RATE)
        stream_channels = 1
        manager = self._device_manager
        if manager is None and (
            callable(getattr(sd, "query_devices", None))
            and callable(getattr(sd, "check_input_settings", None))
        ):
            # Real hosts rejecting 16 kHz need the same validated-format
            # fallback command capture uses. Fakes that only expose
            # ``RawInputStream`` (and explicitly injected managers) keep the
            # old behaviour: an implicit manager is used only when the host can
            # actually be inspected.
            manager = AudioDeviceManager(device=self._device)
        if manager is not None:
            info = manager.describe()
            if not getattr(info, "resolved", True):
                detail = getattr(info, "error", "") or "device unavailable"
                raise ListenerUnavailable(f"microphone unavailable: {detail}")
            stream_rate = float(
                getattr(info, "capture_sample_rate", None) or _SAMPLE_RATE
            )
            stream_channels = int(getattr(info, "capture_channels", None) or 1)

        native_blocksize = max(
            1, int(round(blocksize * stream_rate / _SAMPLE_RATE))
        )
        stream = open_raw_input_stream(
            sd,
            attempts=self._open_attempts,
            base_delay=self._open_backoff_seconds,
            sleeper=self._sleeper,
            samplerate=stream_rate,
            channels=stream_channels,
            dtype="int16",
            blocksize=native_blocksize,
            device=self._device,
        )
        if stream_rate == float(_SAMPLE_RATE) and stream_channels == 1:
            return stream
        return _ResampledStream(
            stream, stream_rate, stream_channels, _SAMPLE_RATE, blocksize
        )

    def prepare(self) -> None:
        """Load the detector once. Raises :class:`ListenerUnavailable`.

        Safe to call from a background startup thread and again from
        ``AssistantLoop.run``: the lock serializes concurrent callers and a
        successful load is not repeated.
        """
        with self._prepare_lock:
            if self._prepared:
                return
            try:
                self._detector.load()
            except ListenerUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001 - report as unavailable
                raise ListenerUnavailable(f"{type(exc).__name__}: {exc}") from exc
            self._prepared = True

    def _reset_detector(self) -> None:
        """Clear rolling detector state before scoring a new utterance.

        Only the *state* is discarded; the loaded ONNX sessions are kept, so
        this is cheap (~50 ms on the real model) compared with a reload.

        A detector that does not implement ``reset`` is left alone: calling
        something optional must never be the reason listening stops. A detector
        whose ``reset`` raises is treated as unavailable, because continuing
        would score a buffer we know is stale -- and stale is exactly the state
        that produces false wakes.
        """
        if not self._reset_between_calls:
            return
        reset = getattr(self._detector, "reset", None)
        if not callable(reset):
            return
        try:
            reset()
            # A real openWakeWord reset re-seeds its rolling feature buffer
            # with random embeddings; priming fills the ~16-frame scoring
            # window with silence before the microphone opens. Detectors that
            # do not expose ``prime`` are left alone.
            prime = getattr(self._detector, "prime", None)
            if callable(prime):
                prime()
        except Exception as exc:  # noqa: BLE001 - normalise to one contract
            raise ListenerUnavailable(
                f"detector reset failed: {type(exc).__name__}: {exc}"
            ) from exc
        self._resets += 1

    def listen_until_detection(
        self,
        *,
        should_continue: Callable[[], bool],
        on_frame: Optional[Callable[[], None]] = None,
    ) -> Optional[Any]:
        """Score frames until the wake word fires or *should_continue* is false.

        Returns the detection result, or ``None`` when stopped. Microphone
        ownership is held **only** for the duration of this call: the stream
        context exits -- and ``hold`` releases -- before this method returns, so
        a caller can immediately start a capture with a different owner.

        The detector's rolling state is cleared first (see the class docstring),
        inside the guard but before the stream opens. That ordering matters:
        no inference can be in flight here, and no second listener can be
        holding a detector we are mutating.

        Raises :class:`ListenerUnavailable` when the microphone is held by
        someone else, cannot be opened, or the detector raises.
        """
        frame_bytes = self.frame_bytes
        blocksize = frame_bytes // 2  # int16 mono

        guard = self._resolve_guard()
        detector = self._detector
        self._peak_score = 0.0

        try:
            with guard.hold(LISTENER_OWNER):
                # Reset first: stale audio from the previous utterance is the
                # cause of the duplicate-wake cascade. Done under the guard so
                # it is serialised with any other listener.
                self._reset_detector()
                with contextlib.ExitStack() as stack:
                    stream = stack.enter_context(self._open_stream(blocksize))
                    if not self._stream_opened_once:
                        self._stream_opened_once = True
                        callback = self._on_stream_open
                        if callable(callback):
                            try:
                                callback()
                            except Exception:  # noqa: BLE001 - cue is best effort
                                logger.debug(
                                    "stream-open callback failed", exc_info=True
                                )
                    # Only taken for streams with non-blocking availability;
                    # simple blocking streams keep their old call pattern.
                    last_frame_at: Optional[float] = None
                    while should_continue():
                        available = _read_available(stream)
                        if available is not None and available < blocksize:
                            # The host has no complete frame buffered. Do not
                            # block in ``read``: stop/pause must stay
                            # responsive, and a stalled device would otherwise
                            # hang the listener forever.
                            now = time.monotonic()
                            if last_frame_at is None:
                                last_frame_at = now
                            elif (
                                self._stall_timeout > 0.0
                                and now - last_frame_at >= self._stall_timeout
                            ):
                                stack.close()
                                self._stream_reopens += 1
                                logger.warning(
                                    "wake listener stream delivered no frames "
                                    "for %.1fs; reopening",
                                    self._stall_timeout,
                                )
                                self._reset_detector()
                                stream = stack.enter_context(
                                    self._open_stream(blocksize)
                                )
                                last_frame_at = None
                                continue
                            time.sleep(self._poll_interval)
                            continue
                        raw, overflow = stream.read(blocksize)
                        last_frame_at = None
                        if overflow:
                            # The host dropped audio. Keep scoring (the rest of
                            # the phrase may still be heard) but record it, so a
                            # missed wake has an explanation other than silence.
                            self._overflows += 1
                        payload = bytes(raw)
                        if len(payload) != frame_bytes:
                            # A short read is skipped, never padded: a fabricated
                            # frame would be scored as if the user had spoken.
                            self._short_reads += 1
                            continue
                        result = detector.process(payload)
                        self._frames_scored += 1
                        if result is not None:
                            score = getattr(result, "score", None)
                            if isinstance(score, (int, float)) and score > self._peak_score:
                                self._peak_score = float(score)
                        if on_frame is not None:
                            on_frame()
                        if result is not None and getattr(result, "detected", False):
                            return result
        except ListenerUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - normalise to one contract
            from openjarvis.speech._audio_device import AudioDeviceUnavailable

            if isinstance(exc, AudioDeviceUnavailable):
                raise ListenerUnavailable(
                    f"microphone is in use by {guard.owner!r}"
                ) from exc
            raise ListenerUnavailable(f"{type(exc).__name__}: {exc}") from exc

        return None

    def close(self) -> None:
        """Release the detector's ONNX sessions. Safe to call twice."""
        with self._prepare_lock:
            self._prepared = False
        close = getattr(self._detector, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - closing must never raise
                logger.debug("detector close failed", exc_info=True)


__all__ = [
    "CAPTURE_OWNER",
    "LISTENER_OWNER",
    "ListenerUnavailable",
    "WakeListener",
    "is_transient_listener_error",
]
