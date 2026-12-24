"""Exclusive microphone ownership and read-only device inspection.

This module is the foundation for a future wake-word listener, but it
deliberately implements **no listening**. It provides two things:

``AudioDeviceManager``
    Read-only inspection of audio devices. It never opens a stream: a
    microphone is not a file you can stat, and probing one to answer "is it
    there?" would light the OS recording indicator and, on some hosts, take
    exclusive control away from whatever is actually recording.

``AudioDeviceGuard``
    Process-wide, thread-safe, non-blocking exclusive ownership of the
    microphone. Only one component may hold the microphone at a time, so a
    future background listener can never quietly open a second stream next to
    push-to-talk.

Both are import-safe: importing this module does not import ``sounddevice``,
enumerate devices, or touch an audio device. ``sounddevice`` is imported lazily
inside the methods that need it and honours ``sys.modules`` so tests can
substitute a fake (the same seam ``speech/voice_io.py`` already uses).
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterator, Optional

#: The capture format the whole voice pipeline already uses.
#:
#: ``speech/voice_io.py`` records 16 kHz, mono, ``int16``. A future listener
#: must consume exactly that format, or it would need a resampling stage that
#: changes what Whisper is fed.
TARGET_SAMPLE_RATE = 16000
TARGET_CHANNELS = 1
TARGET_DTYPE = "int16"

#: Why the microphone could not be claimed.
REASON_HELD = "held"  # another component owns it
REASON_UNAVAILABLE = "unavailable"  # device missing, denied, or ended
REASON_SHUTDOWN = "shutdown"  # the owning guard was shut down
REASON_TIMEOUT = "timeout"  # acquisition exceeded its bounded wait


@dataclass(frozen=True, slots=True)
class AudioDeviceInfo:
    """A snapshot of the input device the pipeline would use.

    ``resolved`` is ``False`` when the device could not be inspected at all
    (``sounddevice`` missing, PortAudio failed, no input device). The other
    fields stay populated with the *target* format in that case, so callers
    have one shape to handle rather than a ``None`` that hides why.

    ``resolved_sample_rate`` / ``resolved_channels`` are the values PortAudio
    actually accepted, which is **not** always the target format: many hosts
    reject 16 kHz and only accept their native 44.1/48 kHz. Capture must open
    with these rather than re-asserting the target and failing.
    """

    index: Optional[int]
    name: str
    default_samplerate: Optional[float]
    max_input_channels: int
    supports_target_format: bool
    resolved: bool
    error: str = ""
    #: Sample rate PortAudio accepted (``None`` when nothing validated).
    resolved_sample_rate: Optional[float] = None
    #: Channel count PortAudio accepted (``None`` when nothing validated).
    resolved_channels: Optional[int] = None

    @property
    def unavailable(self) -> bool:
        """True when the device could not be identified."""
        return not self.resolved

    @property
    def capture_sample_rate(self) -> float:
        """Rate a capture stream should request, falling back to the default."""
        return float(self.resolved_sample_rate or TARGET_SAMPLE_RATE)

    @property
    def capture_channels(self) -> int:
        """Channel count a capture stream should request."""
        return int(self.resolved_channels or TARGET_CHANNELS)


class AudioDeviceUnavailable(RuntimeError):
    """Raised when the microphone cannot be exclusively claimed."""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        message = f"Microphone unavailable ({reason})"
        if detail:
            message = f"{message}: {detail}"
        super().__init__(message)


def _import_sounddevice() -> Any:
    """Import ``sounddevice`` lazily.

    Raises ``RuntimeError`` with the same install hint the recording helpers
    use, so every audio entry point fails the same way.
    """
    try:
        import sounddevice as sd
    except ImportError:
        raise RuntimeError(
            "sounddevice is required for audio input. "
            "Install with: pip install sounddevice"
        ) from None
    return sd


#: PortAudio error text that means "the device is momentarily held by someone
#: else" rather than "this device configuration can never work". Windows WASAPI
#: sometimes reports a generic host error when another application holds the
#: microphone exclusively, so that message is included.
_TRANSIENT_OPEN_HINTS = (
    "busy",
    "in use",
    "already in use",
    "unavailable",
    "temporarily",
    "resource busy",
    "being used by another",
    "unanticipated host error",
)


def is_transient_audio_open_error(exc: BaseException) -> bool:
    """True when opening the microphone failed for a reason worth retrying.

    Guard contention (``AudioDeviceUnavailable(REASON_HELD)``) is deliberately
    *not* retried here: a second in-process owner is a policy violation that
    should fail fast and say who holds the device. ``REASON_UNAVAILABLE`` and
    PortAudio/OS "busy"/"unavailable" errors are transient -- another app may
    still be closing its stream.
    """
    if isinstance(exc, AudioDeviceUnavailable) or (
        type(exc).__name__ == "AudioDeviceUnavailable"
    ):
        # Duck-typed as well as isinstance(): a reloaded module creates a new
        # exception class, and the reason token is the stable contract.
        return getattr(exc, "reason", "") == REASON_UNAVAILABLE
    text = str(exc).lower()
    if not any(hint in text for hint in _TRANSIENT_OPEN_HINTS):
        return False
    name = type(exc).__name__
    return name in {"PortAudioError", "OSError", "TimeoutError"} or isinstance(
        exc, (OSError, TimeoutError)
    )


def open_raw_input_stream(
    sd: Any,
    *,
    attempts: int = 3,
    base_delay: float = 0.15,
    max_delay: float = 0.6,
    sleeper: Optional[Callable[[float], None]] = None,
    **stream_kwargs: Any,
) -> Any:
    """Open ``sd.RawInputStream`` with bounded retry on transient busy errors.

    ``sounddevice.RawInputStream(...)`` opens the device in its constructor, so
    the retry wraps construction. Non-transient errors (bad device index,
    unsupported format, missing sounddevice) propagate immediately on the first
    attempt; only busy/unavailable errors are retried, with exponential backoff
    capped at *max_delay*. The final error is re-raised unchanged so callers
    keep their existing error contract.
    """
    bounded_attempts = max(1, int(attempts))
    sleep = sleeper or time.sleep
    for attempt in range(1, bounded_attempts + 1):
        try:
            return sd.RawInputStream(**stream_kwargs)
        except Exception as exc:  # noqa: BLE001 - classified below
            if (
                attempt >= bounded_attempts
                or not is_transient_audio_open_error(exc)
            ):
                raise
            delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
            if delay > 0:
                sleep(delay)
    raise RuntimeError("unreachable")  # pragma: no cover


def _candidate_samplerates(preferred: int) -> tuple[float, ...]:
    """Return sample rates to try, most preferred first, without duplicates."""
    rates: list[float] = [float(preferred)]
    # 44.1/48 kHz are the hosts' native rates; several backends only accept
    # those. Probing them is what turns "works on the developer's machine"
    # into "works on a laptop whose default device is a 44.1 kHz array".
    for rate in (48000.0, 44100.0):
        if rate not in rates:
            rates.append(rate)
    return tuple(rates)


class AudioDeviceManager:
    """Identify and validate the input device without opening a stream.

    Parameters
    ----------
    device:
        PortAudio device index, or ``None`` for the host default input.
    sample_rate, channels, dtype:
        The format a consumer needs. Defaults match ``voice_io``.
    """

    def __init__(
        self,
        device: Optional[int] = None,
        *,
        sample_rate: int = TARGET_SAMPLE_RATE,
        channels: int = TARGET_CHANNELS,
        dtype: str = TARGET_DTYPE,
    ) -> None:
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if channels <= 0:
            raise ValueError("channels must be positive")
        self._device = device
        self._sample_rate = sample_rate
        self._channels = channels
        self._dtype = dtype

    @property
    def device(self) -> Optional[int]:
        return self._device

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    @property
    def channels(self) -> int:
        return self._channels

    @property
    def dtype(self) -> str:
        return self._dtype

    def _resolve_index(self, sd: Any) -> Optional[int]:
        """Return the explicit index, or the host default input's index.

        ``sd.default.device`` is a ``sounddevice._InputOutputPair``, which is
        **not** a tuple or list -- it only supports indexing. Duck-typing on
        ``__getitem__`` is therefore required; an ``isinstance(..., tuple)``
        check silently fails against the real library and leaves the index
        unresolved.
        """
        if self._device is not None:
            return self._device
        default = getattr(sd, "default", None)
        candidate = getattr(default, "device", None)
        # ``default.device`` is an ``(input, output)`` pair; either half may be
        # ``None``. Accept a real sequence *or* an indexable pair object.
        if candidate is not None and hasattr(candidate, "__getitem__"):
            try:
                index = candidate[0]
            except (IndexError, KeyError, TypeError):
                index = None
        else:
            index = candidate
        return index if isinstance(index, int) else None

    def _validate(
        self,
        sd: Any,
        index: Optional[int],
        *,
        channels: Optional[int] = None,
        sample_rate: Optional[int] = None,
    ) -> tuple[bool, str]:
        """Ask PortAudio whether a format is acceptable. Never opens a stream."""
        check = getattr(sd, "check_input_settings", None)
        if not callable(check):
            # Older/fake backends cannot validate; assume the caller's format.
            return True, ""
        try:
            check(
                device=index,
                channels=self._channels if channels is None else channels,
                dtype=self._dtype,
                samplerate=(
                    self._sample_rate if sample_rate is None else sample_rate
                ),
            )
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"
        return True, ""

    def describe(self) -> AudioDeviceInfo:
        """Return a snapshot of the selected input device.

        Sequential fallbacks, cheapest first:

        1. the caller's format at the caller's rate;
        2. the caller's format at a host-native rate (the MME/WASAPI path
           usually resamples transparently, so 16 kHz mono still works even
           when the device's native rate is 44.1 kHz);
        3. mono at the caller's rate.

        A device that validates none of these is reported as unavailable
        rather than assumed to work.
        """
        try:
            sd = _import_sounddevice()
        except RuntimeError as exc:
            return AudioDeviceInfo(
                index=self._device,
                name="",
                default_samplerate=None,
                max_input_channels=0,
                supports_target_format=False,
                resolved=False,
                error=str(exc),
            )

        try:
            index = self._resolve_index(sd)
            # ``query_devices(None)`` returns a ``DeviceList`` of every device,
            # not one device, so an unresolved index must be queried by kind.
            raw = (
                sd.query_devices(kind="input")
                if index is None
                else sd.query_devices(index)
            )
            name = str(raw.get("name", "") or "")
            max_channels = int(raw.get("max_input_channels", 0) or 0)
            native = raw.get("default_samplerate")
            native = float(native) if native else None
            if index is None:
                resolved_index = raw.get("index")
                index = resolved_index if isinstance(resolved_index, int) else None
        except Exception as exc:
            return AudioDeviceInfo(
                index=self._device,
                name="",
                default_samplerate=None,
                max_input_channels=0,
                supports_target_format=False,
                resolved=False,
                error=f"{type(exc).__name__}: {exc}",
            )

        if max_channels < 1:
            return AudioDeviceInfo(
                index=index,
                name=name,
                default_samplerate=native,
                max_input_channels=max_channels,
                supports_target_format=False,
                resolved=False,
                error="device has no input channels",
            )

        attempts: list[dict[str, Any]] = [
            {"channels": self._channels, "sample_rate": self._sample_rate}
        ]
        for rate in _candidate_samplerates(self._sample_rate)[1:]:
            attempts.append({"channels": self._channels, "sample_rate": int(rate)})
        if self._channels != TARGET_CHANNELS:
            attempts.append(
                {"channels": TARGET_CHANNELS, "sample_rate": self._sample_rate}
            )

        last_error = ""
        for attempt in attempts:
            ok, error = self._validate(sd, index, **attempt)
            if ok:
                return AudioDeviceInfo(
                    index=index,
                    name=name,
                    default_samplerate=native,
                    max_input_channels=max_channels,
                    supports_target_format=True,
                    resolved=True,
                    resolved_sample_rate=float(attempt["sample_rate"]),
                    resolved_channels=int(attempt["channels"]),
                )
            last_error = error

        return AudioDeviceInfo(
            index=index,
            name=name,
            default_samplerate=native,
            max_input_channels=max_channels,
            supports_target_format=False,
            resolved=True,
            error=last_error,
        )

    def validate_format(
        self,
        *,
        sample_rate: Optional[int] = None,
        channels: Optional[int] = None,
    ) -> AudioDeviceInfo:
        """Validate an explicit format, reporting why it was rejected.

        Unlike :meth:`describe` this does not fall back to another rate: a
        caller that names a rate wants to know *that* rate is acceptable.
        """
        resolved = self.describe()
        if not resolved.resolved:
            return resolved
        want_rate = self._sample_rate if sample_rate is None else sample_rate
        want_channels = self._channels if channels is None else channels
        ok, error = self._validate(
            _import_sounddevice(), resolved.index, channels=want_channels,
            sample_rate=want_rate,
        )
        if ok:
            # Record the *named* format, not whatever ``describe`` fell back to.
            return replace(
                resolved,
                supports_target_format=True,
                resolved_sample_rate=float(want_rate),
                resolved_channels=int(want_channels),
                error="",
            )
        return replace(
            resolved,
            supports_target_format=False,
            resolved_sample_rate=None,
            resolved_channels=None,
            error=error,
        )


class AudioDeviceGuard:
    """Process-wide, non-blocking, thread-safe microphone ownership.

    A single module-level instance (:data:`microphone_guard`) is the shared
    guard; constructing another one gives you *that* guard, not a second lock,
    so "one owner" cannot be defeated by instantiating the class twice.

    The guard holds no device handle and opens no stream. It is a lock with a
    reason: whoever holds it is *allowed* to open the microphone, and everyone
    else gets a fast, explicit failure instead of two streams fighting over
    one device.

    Acquisition never blocks indefinitely: ``try_acquire`` never waits at all,
    and :meth:`acquire` waits at most ``timeout`` seconds (default ``None``
    meaning "one attempt").
    """

    _instance: Optional["AudioDeviceGuard"] = None
    _instance_lock = threading.Lock()

    def __new__(cls, *args: Any, **kwargs: Any) -> "AudioDeviceGuard":
        with cls._instance_lock:
            if cls._instance is None:
                instance = super().__new__(cls)
                instance._init_state()
                cls._instance = instance
            return cls._instance

    def _init_state(self) -> None:
        self._lock = threading.Lock()
        self._owner: Optional[str] = None
        self._changed = threading.Condition(self._lock)
        self._shutdown = False

    @classmethod
    def instance(cls) -> "AudioDeviceGuard":
        """Return the shared guard (creating it on first use)."""
        return cls()

    @property
    def owner(self) -> Optional[str]:
        """Name of the current owner, or ``None`` when free."""
        with self._lock:
            return self._owner

    @property
    def is_held(self) -> bool:
        return self.owner is not None

    @property
    def is_shutdown(self) -> bool:
        with self._lock:
            return self._shutdown

    def try_acquire(self, owner: str) -> bool:
        """Claim the microphone, returning ``False`` if someone else has it.

        Never waits, never raises, and is safe to call from any thread.
        """
        if not owner:
            raise ValueError("owner must be a non-empty string")
        with self._lock:
            if self._shutdown:
                return False
            if self._owner is not None:
                return False
            self._owner = owner
            self._changed.notify_all()
            return True

    def acquire(self, owner: str, timeout: Optional[float] = None) -> None:
        """Claim the microphone or raise :class:`AudioDeviceUnavailable`.

        ``timeout=None`` waits only for the immediate attempt. A positive
        timeout polls the non-blocking acquire at a small interval, so a busy
        device produces a bounded, explicit failure instead of a hang. This
        deliberately does not use a blocking ``Lock.acquire``: a guard held by
        a crashed component should surface as "busy", not freeze the caller.
        """
        if not owner:
            raise ValueError("owner must be a non-empty string")
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must not be negative")

        # ``time.monotonic`` is used rather than a condition-variable timeout
        # so that clock adjustments cannot extend the wait.
        deadline = time.monotonic() + timeout if timeout else None
        interval = 0.01
        while True:
            with self._lock:
                if self._shutdown:
                    raise AudioDeviceUnavailable(REASON_SHUTDOWN)
                if self._owner is None:
                    self._owner = owner
                    self._changed.notify_all()
                    return
                current = self._owner
            if deadline is None:
                raise AudioDeviceUnavailable(
                    REASON_HELD, f"currently held by {current!r}"
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AudioDeviceUnavailable(
                    REASON_HELD if current != owner else REASON_TIMEOUT,
                    f"currently held by {current!r}",
                )
            time.sleep(min(interval, remaining))

    def release(self, owner: str) -> bool:
        """Release ownership. Returns ``False`` if *owner* did not hold it.

        Releasing a guard you do not hold is a bug in the caller, so it is
        reported rather than silently ignored — but it must never raise, or an
        exception handler could mask the original error.
        """
        with self._lock:
            if self._owner != owner:
                return False
            self._owner = None
            self._changed.notify_all()
            return True

    def force_release(self) -> Optional[str]:
        """Drop ownership regardless of who holds it; return the evicted owner.

        For recovery paths only (a component died mid-recording). Normal code
        uses :meth:`release` so a stale owner cannot stomp a live one.
        """
        with self._lock:
            evicted = self._owner
            self._owner = None
            self._changed.notify_all()
            return evicted

    @contextmanager
    def hold(self, owner: str, timeout: Optional[float] = None) -> Iterator[None]:
        """Context manager that releases ownership even on exception.

        This is the form push-to-talk uses. Release is in ``finally`` so an
        ``OSError`` from PortAudio, a ``KeyboardInterrupt``, or a bug in the
        recorder all leave the guard free.
        """
        self.acquire(owner, timeout=timeout)
        try:
            yield
        finally:
            self.release(owner)

    def shutdown(self) -> None:
        """Stop granting ownership and evict the current owner.

        Idempotent. Does not close any stream — the owner's own ``finally``
        does that; this only guarantees no *new* owner appears afterwards.
        """
        with self._lock:
            self._shutdown = True
            self._owner = None
            self._changed.notify_all()

    def reset(self) -> None:
        """Restore the guard to a pristine, open state.

        For tests and explicit recovery. Never called during normal operation.
        """
        with self._lock:
            self._owner = None
            self._shutdown = False
            self._changed.notify_all()


#: The single process-wide guard every audio consumer must share.
microphone_guard = AudioDeviceGuard()


__all__ = [
    "AudioDeviceGuard",
    "AudioDeviceInfo",
    "AudioDeviceManager",
    "AudioDeviceUnavailable",
    "is_transient_audio_open_error",
    "open_raw_input_stream",
    "REASON_HELD",
    "REASON_SHUTDOWN",
    "REASON_TIMEOUT",
    "REASON_UNAVAILABLE",
    "TARGET_CHANNELS",
    "TARGET_DTYPE",
    "TARGET_SAMPLE_RATE",
    "microphone_guard",
]
