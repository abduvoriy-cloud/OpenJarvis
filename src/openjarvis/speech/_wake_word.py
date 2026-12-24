"""Wake-word detector interface and a deterministic reference implementation.

This module is **Step 2** of the wake-word work. It defines the contract a
detector must satisfy and ships one deliberately trivial implementation
(:class:`EnergyGate`) so the contract can be tested without a model, a
microphone, or a network.

What this module deliberately does **not** do
---------------------------------------------
* It never imports ``sounddevice`` or touches an audio device.
* It never starts a thread, a worker, or a timer.
* It never reads or writes a file.
* It never downloads a model.
* It holds no module-level mutable state: every detector owns its own state,
  so two detectors in one process cannot interfere.

The caller feeds frames in. Acquiring the microphone and reading frames stays
the job of the (future) session manager, which is why nothing here can start
listening on its own.

Frame format
------------
A frame is a contiguous block of little-endian ``int16`` PCM samples:

* ``sample_rate`` 16000 Hz, ``channels`` 1, ``dtype`` ``int16`` -- the same
  format ``speech/voice_io.py`` already captures, so a detector can consume
  capture chunks byte-for-byte without a resampling stage.
* Length must be positive and a multiple of ``2 * channels`` bytes.

``AudioFrame`` carries the format explicitly so a mismatched frame is rejected
with a clear error instead of being silently reinterpreted.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional, Union

from openjarvis.speech._silence import (
    INT16_SCALE,
    normalized_rms,
)
from openjarvis.speech._silence import (
    iter_int16 as _iter_int16_shared,
)

#: The capture format the voice pipeline already produces.
DEFAULT_SAMPLE_RATE = 16000
DEFAULT_CHANNELS = 1
DEFAULT_DTYPE = "int16"

#: Bytes per sample, keyed by the only dtype this module currently accepts.
_DTYPE_WIDTH = {"int16": 2}

#: int16 samples are normalized by this divisor to land in ``[-1.0, 1.0]``.
#: ``32768`` (not ``32767``) so that the most negative sample maps to exactly
#: ``-1.0`` and a full-scale square wave has RMS ``1.0``. Defined once, in
#: :mod:`openjarvis.speech._silence`; this alias keeps the detector scale tied to
#: the capture scale instead of duplicating the constant.
_INT16_SCALE = INT16_SCALE


class DetectorError(RuntimeError):
    """Base class for detector lifecycle and input errors."""


class DetectorNotLoadedError(DetectorError):
    """Raised when a frame is processed before :meth:`WakeWordDetector.load`."""


class DetectorClosedError(DetectorError):
    """Raised when a closed detector is used again.

    Closing is terminal on purpose: a detector that silently came back to life
    after ``close()`` would make shutdown ordering impossible to reason about.
    """


class InvalidFrameError(DetectorError, ValueError):
    """Raised when a frame is malformed or does not match the expected format."""


@dataclass(frozen=True, slots=True)
class FrameSpec:
    """The audio format a detector expects.

    ``sample_rate``, ``channels`` and ``dtype`` must match the frame handed to
    :meth:`WakeWordDetector.process`; a mismatch is an error rather than an
    implicit conversion, because silently resampling would change what a real
    model sees.
    """

    sample_rate: int = DEFAULT_SAMPLE_RATE
    channels: int = DEFAULT_CHANNELS
    dtype: str = DEFAULT_DTYPE

    def __post_init__(self) -> None:
        if self.sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if self.channels <= 0:
            raise ValueError("channels must be positive")
        if self.dtype not in _DTYPE_WIDTH:
            raise ValueError(
                f"unsupported dtype {self.dtype!r}; supported: "
                f"{sorted(_DTYPE_WIDTH)}"
            )

    @property
    def bytes_per_sample(self) -> int:
        return _DTYPE_WIDTH[self.dtype]

    @property
    def bytes_per_frame(self) -> int:
        """Bytes in one sample across all channels."""
        return self.bytes_per_sample * self.channels


@dataclass(frozen=True, slots=True)
class AudioFrame:
    """A block of PCM audio plus the format it was captured in."""

    payload: bytes
    sample_rate: int = DEFAULT_SAMPLE_RATE
    channels: int = DEFAULT_CHANNELS
    dtype: str = DEFAULT_DTYPE

    def __post_init__(self) -> None:
        # Construction with an unsupported format is a programming error, so it
        # fails here rather than producing a frame whose length cannot be
        # interpreted. Mismatched-but-valid formats are handled by ``process``.
        if self.sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if self.channels <= 0:
            raise ValueError("channels must be positive")
        if self.dtype not in _DTYPE_WIDTH:
            raise ValueError(
                f"unsupported dtype {self.dtype!r}; supported: "
                f"{sorted(_DTYPE_WIDTH)}"
            )
        if not isinstance(self.payload, (bytes, bytearray, memoryview)):
            raise TypeError("payload must be bytes-like")

    @property
    def sample_count(self) -> int:
        """Samples per channel (floor division for a truncated tail)."""
        width = _DTYPE_WIDTH[self.dtype] * self.channels
        return len(self.payload) // width

    @property
    def duration_seconds(self) -> float:
        return self.sample_count / self.sample_rate

    def matches(self, spec: FrameSpec) -> bool:
        return (
            self.sample_rate == spec.sample_rate
            and self.channels == spec.channels
            and self.dtype == spec.dtype
        )


@dataclass(frozen=True, slots=True)
class DetectionResult:
    """Structured output of one :meth:`WakeWordDetector.process` call.

    ``score`` is detector-specific and only comparable within one detector
    type. ``detected`` is the decision at ``threshold`` and is what a caller
    should branch on; ``score`` exists for logging and tuning.
    """

    detected: bool
    score: float
    threshold: float
    frame_index: int = 0
    duration_seconds: float = 0.0
    reason: str = ""


FrameInput = Union[AudioFrame, bytes, bytearray, memoryview]


class WakeWordDetector(ABC):
    """Contract for anything that turns one audio frame into a decision.

    Lifecycle (explicit, in this order)::

        detector.load()
        while running:
            result = detector.process(frame)
            ...
        detector.reset()      # optional, between utterances or on error
        detector.close()      # terminal

    ``load`` is idempotent, ``reset`` restores "just loaded" state without
    reloading, and ``close`` is idempotent and final. Processing before
    ``load`` raises :class:`DetectorNotLoadedError`; any use after ``close``
    raises :class:`DetectorClosedError`.

    Subclasses implement the four lifecycle methods and must not spawn threads,
    open devices, or write files. ``process`` must be a pure function of the
    frame plus instance state, so the same input sequence always yields the
    same output sequence.
    """

    #: Human-readable identifier, useful in logs and tests.
    detector_id: str = ""

    def __init__(self, spec: Optional[FrameSpec] = None) -> None:
        self._spec = spec or FrameSpec()
        self._loaded = False
        self._closed = False

    @property
    def spec(self) -> FrameSpec:
        """The frame format this detector consumes."""
        return self._spec

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @property
    def is_closed(self) -> bool:
        return self._closed

    def _ensure_open(self) -> None:
        if self._closed:
            raise DetectorClosedError(
                f"{type(self).__name__} is closed and cannot be reused"
            )

    def _ensure_ready(self) -> None:
        self._ensure_open()
        if not self._loaded:
            raise DetectorNotLoadedError(
                f"{type(self).__name__} must be loaded before processing frames"
            )
    def _coerce_frame(self, frame: FrameInput) -> AudioFrame:
        """Normalize input and validate it against :attr:`spec`.

        Accepts an :class:`AudioFrame` (format-checked) or raw bytes-like PCM
        (assumed to already be in ``spec``). Validation happens before any
        arithmetic so a bad frame can never produce a plausible-looking score.
        """
        if isinstance(frame, AudioFrame):
            resolved = frame
        elif isinstance(frame, (bytes, bytearray, memoryview)):
            resolved = AudioFrame(payload=bytes(frame), **self._spec_dict())
        else:
            raise InvalidFrameError(
                f"frame must be AudioFrame or bytes-like, got {type(frame).__name__}"
            )

        if not resolved.matches(self._spec):
            raise InvalidFrameError(
                "frame format mismatch: expected "
                f"{self._spec.sample_rate} Hz/{self._spec.channels}"
                f"ch/{self._spec.dtype}, got "
                f"{resolved.sample_rate} Hz/{resolved.channels}ch/{resolved.dtype}"
            )
        return resolved

    def _spec_dict(self) -> dict[str, object]:
        return {
            "sample_rate": self._spec.sample_rate,
            "channels": self._spec.channels,
            "dtype": self._spec.dtype,
        }

    @abstractmethod
    def load(self) -> None:
        """Prepare the detector. Must be idempotent.

        A real model would load weights here. Implementations must not fetch
        anything over the network; a missing local model is a load-time error,
        not a silent download.
        """

    @abstractmethod
    def process(self, frame: FrameInput) -> DetectionResult:
        """Score one frame and return a structured decision."""

    @abstractmethod
    def reset(self) -> None:
        """Discard rolling state without closing or reloading."""

    @abstractmethod
    def close(self) -> None:
        """Release resources. Idempotent and terminal."""


@dataclass
class _EnergyState:
    """Per-detector mutable state, kept on the instance (no globals)."""

    frames_seen: int = field(default=0)


class EnergyGate(WakeWordDetector):
    """Reference detector that fires on loud frames. **Not** a wake word.

    This is an architectural test double: it measures RMS energy and compares
    it against a fixed threshold. It cannot recognize a word, a speaker, or a
    phrase, and it does not attempt to. Its purpose is to exercise the
    :class:`WakeWordDetector` lifecycle deterministically, without a model.

    Parameters
    ----------
    threshold:
        Normalized RMS in ``(0, 1]``. A frame at or above this value is
        reported as ``detected``. The default ``0.02`` is about -34 dBFS.
    spec:
        Frame format to accept. Defaults to 16 kHz mono int16, matching
        ``speech/voice_io.py``.
    """

    detector_id = "energy-gate-reference"

    def __init__(
        self,
        *,
        threshold: float = 0.02,
        spec: Optional[FrameSpec] = None,
    ) -> None:
        super().__init__(spec)
        if not (0.0 < threshold <= 1.0):
            raise ValueError("threshold must be in (0.0, 1.0]")
        self._threshold = float(threshold)
        self._state = _EnergyState()

    @property
    def threshold(self) -> float:
        return self._threshold

    @property
    def frames_seen(self) -> int:
        return self._state.frames_seen

    def load(self) -> None:
        self._ensure_open()
        # No model, no I/O. Kept as a real state transition so callers cannot
        # accidentally depend on "process works without load".
        self._loaded = True

    def process(self, frame: FrameInput) -> DetectionResult:
        self._ensure_ready()
        resolved = self._coerce_frame(frame)
        self._validate_payload(resolved)

        score = _rms_int16(resolved.payload)
        self._state.frames_seen += 1
        detected = score >= self._threshold

        return DetectionResult(
            detected=detected,
            score=score,
            threshold=self._threshold,
            frame_index=self._state.frames_seen,
            duration_seconds=resolved.duration_seconds,
            reason="above-threshold" if detected else "below-threshold",
        )

    def reset(self) -> None:
        self._ensure_open()
        self._state = _EnergyState()

    def close(self) -> None:
        if self._closed:
            return
        self._state = _EnergyState()
        self._loaded = False
        self._closed = True

    def _validate_payload(self, frame: AudioFrame) -> None:
        size = len(frame.payload)
        if size == 0:
            raise InvalidFrameError("frame is empty")
        unit = self._spec.bytes_per_frame
        if size % unit != 0:
            # A partial sample cannot be decoded; refuse rather than silently
            # dropping or zero-padding the tail.
            raise InvalidFrameError(
                f"frame length {size} is not a multiple of {unit} bytes "
                f"({self._spec.channels} channel(s) of {self._spec.dtype})"
            )


#: ``array("h")`` is C ``short``: 2 bytes on every mainstream ABI, but not
#: guaranteed by the language. The probe and the decoder live in
#: :mod:`openjarvis.speech._silence` so capture and detection cannot disagree
#: about what a sample is. This alias keeps the historical import path.
_ITER_INT16 = _iter_int16_shared


def _iter_int16(payload: bytes) -> List[int]:
    """Decode little-endian int16 samples from *payload*.

    Delegates to the shared decoder: three copies of this arithmetic is how
    ``voice_io`` and the detectors ended up treating a stray trailing byte
    differently.
    """
    return _ITER_INT16(payload)


def _rms_int16(payload: bytes) -> float:
    """Return the normalized RMS of little-endian int16 samples.

    Uses the shared implementation so the wake-word threshold and the capture
    silence threshold are measured on exactly the same scale.
    """
    return normalized_rms(payload)


__all__ = [
    "AudioFrame",
    "DEFAULT_CHANNELS",
    "DEFAULT_DTYPE",
    "DEFAULT_SAMPLE_RATE",
    "DetectionResult",
    "DetectorClosedError",
    "DetectorError",
    "DetectorNotLoadedError",
    "EnergyGate",
    "FrameSpec",
    "InvalidFrameError",
    "WakeWordDetector",
]
