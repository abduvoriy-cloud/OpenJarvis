"""Strict wake-word session state machine.

The session manager is the only thing allowed to decide that a wake word
happened and that work should start. It is deliberately paranoid:

* It starts :attr:`WakeState.DISABLED`; nothing arms it implicitly.
* Every arm mints a fresh token. Results carrying a stale token are rejected,
  so a frame that was already in flight when the user disarmed can never start
  a capture.
* Wake events do not execute anything. They transition state; the caller's
  pipeline runs only because the caller asked for it.
* Any error fails closed (``ERROR``), and ``ERROR`` cannot be left except by an
  explicit user arm -- there is no automatic recovery path in this class.

The manager performs no I/O itself. Detector, audio input, STT, the assistant
callable and TTS are all injected, which is what makes it testable without a
microphone and keeps provider choices out of the architecture.
"""

from __future__ import annotations

import threading
import time
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Optional, Protocol, runtime_checkable

from openjarvis.speech._wake_word import DetectionResult


class WakeState(str, Enum):
    """Session lifecycle states. Values are stable strings for the CLI."""

    DISABLED = "disabled"
    DISARMED = "disarmed"
    ARMING = "arming"
    ARMED = "armed"
    CAPTURING = "capturing"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    COOLDOWN = "cooldown"
    ERROR = "error"


#: Transitions that are legal. Anything absent is rejected rather than coerced.
#:
#: ``DISABLED -> ARMING`` requires an explicit arm (which also enables).
#: ``ERROR -> ARMING`` is allowed *only* through an explicit arm call, so a
#: failure never self-heals.
ALLOWED_TRANSITIONS: dict[WakeState, frozenset[WakeState]] = {
    WakeState.DISABLED: frozenset({WakeState.ARMING, WakeState.DISARMED}),
    WakeState.DISARMED: frozenset({WakeState.ARMING}),
    WakeState.ARMING: frozenset(
        {WakeState.ARMED, WakeState.DISARMED, WakeState.ERROR}
    ),
    WakeState.ARMED: frozenset(
        {WakeState.CAPTURING, WakeState.DISARMED, WakeState.ERROR}
    ),
    WakeState.CAPTURING: frozenset(
        {WakeState.PROCESSING, WakeState.DISARMED, WakeState.ERROR}
    ),
    # PROCESSING may skip SPEAKING entirely: an empty transcript is a normal
    # no-speech turn and must cool down without synthesizing anything.
    WakeState.PROCESSING: frozenset(
        {
            WakeState.SPEAKING,
            WakeState.COOLDOWN,
            WakeState.DISARMED,
            WakeState.ERROR,
        }
    ),
    WakeState.SPEAKING: frozenset(
        {WakeState.COOLDOWN, WakeState.DISARMED, WakeState.ERROR}
    ),
    WakeState.COOLDOWN: frozenset(
        {WakeState.ARMED, WakeState.DISARMED, WakeState.ERROR}
    ),
    # Only an explicit arm leaves ERROR; disarm is also permitted.
    WakeState.ERROR: frozenset({WakeState.ARMING, WakeState.DISARMED}),
}


class SessionError(RuntimeError):
    """Base class for session-manager errors."""


class InvalidTransition(SessionError):
    """Raised when a state change is not permitted from the current state."""


class StaleSessionError(SessionError):
    """Raised when a result belongs to a session that is no longer current."""


class NotArmedError(SessionError):
    """Raised when work is requested without a live armed session."""


class _TurnCancelled(Exception):
    """Internal only: unwinds generation after the turn was cancelled.

    Deliberately *not* a :class:`SessionError` subclass -- it never escapes
    :meth:`VoiceSessionManager.run_turn`, and callers must not be able to
    confuse it with a real session failure.
    """


@runtime_checkable
class DetectorProtocol(Protocol):
    """The slice of :class:`WakeWordDetector` the manager needs."""

    def process(self, frame: Any) -> DetectionResult: ...


@runtime_checkable
class AudioInputProtocol(Protocol):
    """Bounded capture. Implementations must not open the mic until called."""

    def capture(self, *, max_seconds: float) -> bytes: ...


@runtime_checkable
class SttProtocol(Protocol):
    def transcribe(self, audio: bytes, *, format: str = "wav") -> Any: ...


@runtime_checkable
class TtsProtocol(Protocol):
    def speak(self, text: str) -> None: ...


def _supports_streaming(responder: Any) -> bool:
    """True when *responder* can speak while generating.

    Duck-typed rather than isinstance-checked: the wrapper returned by
    ``wrap_with_stop_words_tracking`` is a plain function, and tests pass
    callables. Anything implementing ``stream_into`` opts in; everything else
    keeps the ``str -> str`` path.
    """
    return callable(getattr(responder, "stream_into", None))


def _new_token() -> str:
    """Token that cannot collide with a previous session's token."""
    return uuid.uuid4().hex


def classify_stt_error(exc: BaseException) -> str:
    """Map a recognition exception to a coarse, privacy-safe category.

    Only fixed enumerated tokens are returned -- never the exception message,
    which can contain file paths or fragments of the audio being decoded.
    """
    if isinstance(exc, ImportError):
        return "dependency"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, (ValueError, TypeError)):
        return "input"
    if isinstance(exc, EOFError):
        return "decode"
    text = str(exc).lower()
    if any(token in text for token in ("decode", "ffmpeg", "libav", "av error")):
        return "decode"
    if any(
        token in text
        for token in ("model", "ctranslate", "cuda", "cublas", "load")
    ):
        return "model"
    return "inference"


@dataclass(frozen=True, slots=True)
class SessionToken:
    """Identity of one arm->disarm window."""

    value: str
    issued_at: float

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    """Immutable view of the manager, safe to render in a status command."""

    state: WakeState
    token: Optional[str]
    armed_at: Optional[float]
    last_error: str = ""
    last_error_category: str = ""
    detected_count: int = 0
    completed_count: int = 0
    rejected_stale_count: int = 0

    @property
    def is_armed(self) -> bool:
        return self.state in {
            WakeState.ARMED,
            WakeState.CAPTURING,
            WakeState.PROCESSING,
            WakeState.SPEAKING,
            WakeState.COOLDOWN,
        }


@dataclass(frozen=True, slots=True)
class TurnTiming:
    """Where one voice turn's time went, split by stage.

    Voice latency is dominated by different stages on different hardware: STT
    is a short burst, the LLM streams, and TTS on a CPU backend is the slowest
    part per character. Recording them separately is what lets the report say
    which stage to attack instead of guessing. ``first_audio_ms`` is the
    perceived delay between the user finishing and JARVIS starting to speak,
    which is what "feels slow" actually means.
    """

    capture_ms: float = 0.0
    stt_ms: float = 0.0
    first_audio_ms: float = 0.0
    tts_ms: float = 0.0
    reply_ms: float = 0.0
    total_ms: float = 0.0
    reply_chars: int = 0
    cancelled: bool = False
    error_stage: str = ""
    #: What the capture path measured: ``None`` when the input exposes no
    #: capture report (fakes, legacy sources), otherwise whether speech was
    #: actually confirmed above the threshold. This is what separates an empty
    #: microphone capture from an empty recognition result.
    capture_heard_speech: Optional[bool] = None
    capture_reason: str = ""
    #: Privacy-safe measurements from the capture report (numbers only, never
    #: audio or transcript text). Zero/None means the capture source exposes
    #: no report.
    capture_duration_s: float = 0.0
    capture_peak_rms: float = 0.0
    capture_ambient_rms: float = 0.0
    capture_sample_rate: int = 0
    capture_channels: int = 0
    capture_source_sample_rate: int = 0
    capture_source_channels: int = 0
    capture_threshold: float = 0.0
    capture_effective_threshold: float = 0.0
    #: Mission 9a onset/endpoint timing (audio seconds relative to capture
    #: start, frame-derived): when speech was confirmed, when the last speech
    #: frame ended and how much trailing silence was captured after it.
    capture_speech_onset_s: float = 0.0
    capture_speech_end_s: float = 0.0
    capture_trailing_silence_s: float = 0.0
    #: Privacy-safe measurements of the exact WAV handed to STT: its header
    #: rate/channels/encoding, duration, level, non-silent duration, how much
    #: leading/trailing audio trimming removed, actual inference time, how many
    #: segments were detected, and (on failure) only a coarse error category.
    stt_audio_sample_rate: int = 0
    stt_audio_channels: int = 0
    stt_audio_dtype: str = ""
    stt_audio_duration_s: float = 0.0
    stt_audio_peak: float = 0.0
    stt_audio_rms: float = 0.0
    stt_audio_non_silent_s: float = 0.0
    stt_trim_duration_s: float = 0.0
    stt_segment_count: int = 0
    stt_inference_ms: float = 0.0
    stt_error_category: str = ""
    #: Why the turn produced no transcript: ``"capture"`` (no speech captured)
    #: or ``"stt"`` (speech captured but the recogniser returned nothing).
    empty_reason: str = ""
    #: Coarse transcript outcome only: ``successful``, ``empty`` or ``error``.
    #: The recognised text itself is never copied here.
    transcript_category: str = ""
    #: Playback lifecycle: ``completed``, ``failed``, ``interrupted`` or
    #: ``skipped`` (no speech was handed to TTS).
    playback_status: str = ""
    #: Measured split of the TTS stage (numbers only, never text or audio):
    #: total synthesis time and total player time for this turn, as reported
    #: by the TTS shim. Lookahead synthesis overlaps playback, so the two can
    #: sum to more than the wall time spent speaking. Zero means the TTS
    #: implementation exposes no measurements.
    synth_ms: float = 0.0
    playback_ms: float = 0.0
    #: Which TTS sub-stage raised on a failed turn: ``"synth"`` or
    #: ``"playback"``. Empty unless the turn failed in the TTS stage.
    tts_error_stage: str = ""
    #: Mission 9a LLM/TTS latency marks (numbers only, monotonic clocks):
    #: estimated prompt tokens for the exact messages sent, request start to
    #: first generated token (TTFT; full-generation wait on the non-streaming
    #: fallback), first-chunk synthesis time, time from first chunk handoff to
    #: the player starting the first audio, and the derived first-audible
    #: estimate ``first_audio_ms + player_start_ms``.
    prompt_tokens: int = 0
    llm_ttft_ms: float = 0.0
    tts_first_chunk_ms: float = 0.0
    player_start_ms: float = 0.0
    first_audible_est_ms: float = 0.0
    #: Recognised user utterance for this turn. Held only in memory on the
    #: timing object; deliberately omitted from :meth:`to_dict` so it is not
    #: copied into serialisable statistics or logs. The CLI can still render it
    #: when the user opted into transcript display.
    transcript: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "capture_ms": round(self.capture_ms, 1),
            "stt_ms": round(self.stt_ms, 1),
            "first_audio_ms": round(self.first_audio_ms, 1),
            "tts_ms": round(self.tts_ms, 1),
            "reply_ms": round(self.reply_ms, 1),
            "total_ms": round(self.total_ms, 1),
            "reply_chars": self.reply_chars,
            "cancelled": self.cancelled,
            "error_stage": self.error_stage,
            "capture_heard_speech": self.capture_heard_speech,
            "capture_reason": self.capture_reason,
            "capture_duration_s": round(self.capture_duration_s, 3),
            "capture_peak_rms": round(self.capture_peak_rms, 1),
            "capture_ambient_rms": round(self.capture_ambient_rms, 1),
            "capture_sample_rate": self.capture_sample_rate,
            "capture_channels": self.capture_channels,
            "capture_source_sample_rate": self.capture_source_sample_rate,
            "capture_source_channels": self.capture_source_channels,
            "capture_threshold": round(self.capture_threshold, 1),
            "capture_effective_threshold": round(
                self.capture_effective_threshold, 1
            ),
            "capture_speech_onset_s": round(self.capture_speech_onset_s, 3),
            "capture_speech_end_s": round(self.capture_speech_end_s, 3),
            "capture_trailing_silence_s": round(
                self.capture_trailing_silence_s, 3
            ),
            "stt_audio_sample_rate": self.stt_audio_sample_rate,
            "stt_audio_channels": self.stt_audio_channels,
            "stt_audio_dtype": self.stt_audio_dtype,
            "stt_audio_duration_s": round(self.stt_audio_duration_s, 3),
            "stt_audio_peak": round(self.stt_audio_peak, 1),
            "stt_audio_rms": round(self.stt_audio_rms, 1),
            "stt_audio_non_silent_s": round(self.stt_audio_non_silent_s, 3),
            "stt_trim_duration_s": round(self.stt_trim_duration_s, 3),
            "stt_segment_count": self.stt_segment_count,
            "stt_inference_ms": round(self.stt_inference_ms, 1),
            "stt_error_category": self.stt_error_category,
            "empty_reason": self.empty_reason,
            "transcript_category": self.transcript_category,
            "playback_status": self.playback_status,
            "synth_ms": round(self.synth_ms, 1),
            "playback_ms": round(self.playback_ms, 1),
            "tts_error_stage": self.tts_error_stage,
            "prompt_tokens": self.prompt_tokens,
            "llm_ttft_ms": round(self.llm_ttft_ms, 1),
            "tts_first_chunk_ms": round(self.tts_first_chunk_ms, 1),
            "player_start_ms": round(self.player_start_ms, 1),
            "first_audible_est_ms": round(self.first_audible_est_ms, 1),
        }


@dataclass
class VoiceSessionConfig:
    """Tunables. Defaults are conservative; nothing here is provider-specific."""

    max_capture_seconds: float = 10.0
    cooldown_seconds: float = 0.5
    #: How many times a single session may wake before requiring re-arm. ``0``
    #: means unlimited (bounded instead by explicit disarm).
    max_wakes_per_session: int = 0


class VoiceSessionManager:
    """Owns the wake->capture->STT->answer->TTS state machine.

    Parameters
    ----------
    detector:
        Anything implementing ``process(frame) -> DetectionResult``.
    audio_input:
        Bounded capture source. Called only after a validated wake.
    stt, tts:
        Local speech backends.
    respond:
        ``callable(text) -> str`` producing the assistant's reply. Injecting it
        keeps this class free of engine/provider choices.
    config:
        See :class:`VoiceSessionConfig`.
    clock:
        Monotonic clock injection, so cooldown is testable without sleeping.
    sleeper:
        Sleep injection, so tests never actually block.
    """

    def __init__(
        self,
        *,
        detector: DetectorProtocol,
        audio_input: AudioInputProtocol,
        stt: SttProtocol,
        tts: TtsProtocol,
        respond: Callable[[str], str],
        config: Optional[VoiceSessionConfig] = None,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        on_event: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self._detector = detector
        self._audio = audio_input
        self._stt = stt
        self._tts = tts
        self._respond = respond
        self._config = config or VoiceSessionConfig()
        self._clock = clock
        self._sleep = sleeper
        #: Optional stage observer used by the CLI for privacy-safe diagnostics.
        #: Events carry stage status and (when recognised) transcript text in
        #: memory only; nothing is written to disk or logs here.
        self._on_event = on_event

        self._lock = threading.RLock()
        self._state = WakeState.DISABLED
        self._token: Optional[SessionToken] = None
        self._armed_at: Optional[float] = None
        self._last_error = ""
        self._last_error_category = ""
        self._detected = 0
        self._completed = 0
        self._rejected_stale = 0
        self._wakes_this_session = 0
        #: Stage breakdown of the most recent turn. ``None`` before the first
        #: turn. Written on every path, including a failed one, so a slow stage
        #: is diagnosable rather than invisible.
        self._last_timing: Optional[TurnTiming] = None

    def _emit(self, kind: str, message: str) -> None:
        """Report a stage transition without ever breaking the turn."""
        if self._on_event is None:
            return
        try:
            self._on_event(kind, message)
        except Exception:  # noqa: BLE001 - diagnostics must never fail a turn
            pass

    # -- introspection -----------------------------------------------------

    @property
    def state(self) -> WakeState:
        with self._lock:
            return self._state

    @property
    def tts(self) -> TtsProtocol:
        """The speak path, for callers that need to talk outside a turn.

        The assistant loop uses this to voice the wake confirmation. Reading
        the composed collaborator is supported; reaching into ``_tts`` was not.
        """
        return self._tts

    @property
    def token(self) -> Optional[SessionToken]:
        with self._lock:
            return self._token

    @property
    def last_turn_timing(self) -> Optional[TurnTiming]:
        """Stage breakdown of the most recent turn (``None`` before the first)."""
        return self._last_timing

    def snapshot(self) -> SessionSnapshot:
        """Consistent read for status reporting; never touches the microphone."""
        with self._lock:
            return SessionSnapshot(
                state=self._state,
                token=self._token.value if self._token else None,
                armed_at=self._armed_at,
                last_error=self._last_error,
                last_error_category=self._last_error_category,
                detected_count=self._detected,
                completed_count=self._completed,
                rejected_stale_count=self._rejected_stale,
            )

    # -- transitions -------------------------------------------------------

    def _transition(self, target: WakeState) -> None:
        """Apply a transition or raise. Caller must hold the lock."""
        if target is self._state:
            return
        allowed = ALLOWED_TRANSITIONS.get(self._state, frozenset())
        if target not in allowed:
            raise InvalidTransition(
                f"cannot move from {self._state.value} to {target.value}"
            )
        self._state = target

    def _fail(self, category: str, message: str) -> None:
        """Fail closed. Caller must hold the lock.

        Reaching ERROR is unconditional -- it is the one transition that is
        never rejected, because suppressing an error is worse than reporting it
        from an unexpected state.

        The token is deliberately **retained**: it identifies the session, and
        :meth:`recover_after_transient` needs it for the supervisor's bounded
        retry. Retention is safe because ``ERROR`` blocks every work path
        (``run_turn`` and ``offer_frame`` both require ``ARMED``); the token
        alone cannot start anything. ``disarm`` still clears it.
        """
        self._last_error_category = category
        self._last_error = message
        self._state = WakeState.ERROR

    # -- user actions ------------------------------------------------------

    def arm(self) -> SessionToken:
        """Explicitly enable and arm. Mints a fresh token; invalidates any old.

        Arming from ``ERROR`` is the only sanctioned way out of it, and it is
        still a deliberate user action.
        """
        with self._lock:
            if self._state is WakeState.ERROR:
                # Clear the terminal error first so ARMING is legal.
                self._state = WakeState.DISARMED
            self._transition(WakeState.ARMING)

            token = SessionToken(value=_new_token(), issued_at=self._clock())
            self._token = token
            self._armed_at = self._clock()
            self._wakes_this_session = 0
            self._last_error = ""
            self._last_error_category = ""

            self._transition(WakeState.ARMED)
            return token

    def disarm(self, *, reason: str = "user") -> None:
        """Synchronously stop any active work and drop the token.

        Safe to call from any state and idempotent. It does not itself touch
        the microphone: the capture callable observes cancellation through
        :meth:`is_current`, and its ``finally`` releases device ownership.

        ``reason="error"`` also records why, so a session stopped by a failure
        reports the failure rather than a bare "disarmed".
        """
        with self._lock:
            if reason == "error" and not self._last_error:
                self._last_error = "disarmed after error"
            self._token = None
            self._armed_at = None
            self._wakes_this_session = 0
            if self._state is WakeState.DISABLED:
                # Disabling is a distinct, terminal-from-the-user's-view state.
                self._state = WakeState.DISABLED
            else:
                self._state = WakeState.DISARMED

    def abandon(self, *, reason: str = "interrupted") -> None:
        """Drop the token after an interrupted turn, keeping the error text.

        ``KeyboardInterrupt`` is not an exception a worker can handle for the
        caller: it unwinds past every ``except Exception`` in the turn, so the
        session is left holding a live token in ``CAPTURING``. Only the CLI's
        own ``finally`` used to clean that up, which meant any other host -- or
        a future embedded use -- would leak an armed session.

        This is deliberately *not* ``recover_after_transient``: an interrupt is
        the user saying stop, so the session is dropped rather than restored.
        """
        with self._lock:
            if not self._last_error:
                self._last_error = reason
            self._token = None
            self._armed_at = None
            self._wakes_this_session = 0
            self._state = WakeState.DISARMED

    def disable(self) -> None:
        """Return to the default OFF state (the shipped configuration)."""
        with self._lock:
            self._token = None
            self._armed_at = None
            self._state = WakeState.DISABLED

    # -- token validation --------------------------------------------------

    def is_current(self, token: Any) -> bool:
        """True when *token* still identifies the live session."""
        with self._lock:
            return self._token is not None and self._token.value == str(token)

    def _require_current(self, token: Any) -> None:
        """Reject stale/absent tokens, counting the rejection."""
        with self._lock:
            if self._token is None or self._token.value != str(token):
                self._rejected_stale += 1
                raise StaleSessionError(
                    "result belongs to a session that is no longer current"
                )

    def _advance(self, target: WakeState, token: Any) -> bool:
        """Move to *target* for the live session, or report cancellation.

        Returns ``False`` when the user ended the session mid-turn. Every way
        of ending it -- :meth:`disarm`, :meth:`abandon`, :meth:`disable` --
        drops ``_token``, so "no token" is the reliable cancellation signal.

        This exists because the work paths transition *after* an operation
        whose duration the user controls. Disarming while JARVIS is speaking
        left the machine in ``DISARMED`` and then drove it to ``COOLDOWN``,
        which is not a legal edge; the resulting ``InvalidTransition`` was
        recorded as a ``tts`` failure, so a normal "stop talking" turned into a
        reported error. A cancelled turn must stop quietly instead.

        An illegal transition with the session still live is a genuine bug in
        this state machine, so it still raises rather than being swallowed.
        """
        with self._lock:
            if self._token is None or self._token.value != str(token):
                return False
            self._transition(target)
            return True

    # -- the pipeline ------------------------------------------------------

    def offer_frame(self, frame: Any, *, token: Any) -> Optional[DetectionResult]:
        """Feed one frame to the detector, but only for the live session.

        Returns the detection result when it fires, ``None`` otherwise. Raises
        :class:`StaleSessionError` for a token that is not current, so a caller
        cannot mistake "ignored" for "listened to and heard nothing".
        """
        self._require_current(token)
        with self._lock:
            if self._state is not WakeState.ARMED:
                # Frames are only meaningful while armed; a wake during
                # CAPTURING/SPEAKING must not start a second capture.
                return None
            self._detected += 1

        try:
            result = self._detector.process(frame)
        except Exception as exc:  # noqa: BLE001 - detector failure fails closed
            with self._lock:
                self._fail("detector", f"{type(exc).__name__}: {exc}")
            return None

        if result.detected:
            return result
        return None

    def run_turn(self, *, token: Any) -> str:
        """Run one wake->capture->STT->answer->TTS turn for *token*.

        Returns the assistant's reply text. Raises :class:`StaleSessionError`
        if the token is not current, and re-raises the underlying error after
        moving to ``ERROR`` -- it never swallows a failure and pretends the
        turn succeeded.
        """
        self._require_current(token)

        with self._lock:
            if self._state is not WakeState.ARMED:
                raise NotArmedError(f"cannot start a turn from {self._state.value}")
            if (
                self._config.max_wakes_per_session
                and self._wakes_this_session >= self._config.max_wakes_per_session
            ):
                raise NotArmedError("per-session wake budget exhausted")
            self._wakes_this_session += 1
            self._transition(WakeState.CAPTURING)

        audio: Optional[bytes] = None
        # Track the failing stage explicitly. Deriving a category from the
        # exception's class name guesses wrong (a bare ``RuntimeError`` from
        # Whisper and from the speaker are indistinguishable), so the stage we
        # were in is the only reliable signal.
        stage = "audio"
        # Set when the user ended the session mid-turn (stop button, hotkey,
        # disarm). Such a turn is not a failure and must not report one.
        cancelled = False
        # Per-stage stopwatch. Each ``finally`` records its stage even when the
        # stage raised, and the outer ``finally`` publishes the whole turn, so a
        # failed turn still shows where the time went.
        timing_started = self._clock()
        capture_ms = 0.0
        stt_ms = 0.0
        first_audio_ms = 0.0
        tts_ms = 0.0
        reply_ms = 0.0
        reply = ""
        error_stage = ""
        capture_heard_speech: Optional[bool] = None
        capture_reason = ""
        capture_duration_s = 0.0
        capture_peak_rms = 0.0
        capture_ambient_rms = 0.0
        capture_sample_rate = 0
        capture_channels = 0
        capture_source_sample_rate = 0
        capture_source_channels = 0
        capture_threshold = 0.0
        capture_effective_threshold = 0.0
        capture_speech_onset_s = 0.0
        capture_speech_end_s = 0.0
        capture_trailing_silence_s = 0.0
        stt_audio_sample_rate = 0
        stt_audio_channels = 0
        stt_audio_dtype = ""
        stt_audio_duration_s = 0.0
        stt_audio_peak = 0.0
        stt_audio_rms = 0.0
        stt_audio_non_silent_s = 0.0
        stt_trim_duration_s = 0.0
        stt_segment_count = 0
        stt_inference_ms = 0.0
        stt_error_category = ""
        empty_reason = ""
        transcript_category = ""
        transcript_text = ""
        playback_status = ""
        synth_ms = 0.0
        playback_ms = 0.0
        tts_error_stage = ""
        tts_first_chunk_ms = 0.0
        player_start_ms = 0.0
        first_audible_est_ms = 0.0
        prompt_tokens = 0
        llm_ttft_ms = 0.0
        #: True once this turn has actually handed text to the speaker.
        #: Declared up front because the ``finally`` reads it even when the
        #: turn returns early (empty capture/transcript). Playback status is
        #: based on this rather than on whether an elapsed-time measurement
        #: rounded to a positive number.
        spoke = False
        #: Defined before the ``try`` so the ``finally`` can always read the
        #: responder's latency marks, including on early-return/failure paths.
        llm_metrics_source = (
            getattr(self._respond, "metrics_source", None) or self._respond
        )
        # Fresh synthesis/playback and LLM measurements for this turn, reset
        # before capture rather than only after a successful transcript. The
        # wake acknowledgement was spoken before this turn and must not be
        # counted here; and an empty capture / empty transcription must not
        # inherit the previous turn's numbers as its own.
        reset_metrics = getattr(self._tts, "reset_metrics", None)
        if callable(reset_metrics):
            try:
                reset_metrics()
            except Exception:  # noqa: BLE001 - measurement never breaks a turn
                pass
        reset_llm = getattr(llm_metrics_source, "reset_metrics", None)
        if callable(reset_llm):
            try:
                reset_llm()
            except Exception:  # noqa: BLE001 - measurement never breaks a turn
                pass
        try:
            stage_clock = self._clock()
            try:
                audio = self._audio.capture(
                    max_seconds=self._config.max_capture_seconds
                )
            finally:
                capture_ms = (self._clock() - stage_clock) * 1000.0
            # Cancellation may have happened during capture. Drop the audio
            # rather than transcribing something the user disarmed mid-sentence.
            self._require_current(token)

            report = getattr(self._audio, "last_report", None)
            if report is not None:
                capture_heard_speech = bool(
                    getattr(report, "speech_detected", True)
                )
                capture_reason = str(getattr(report, "reason", "") or "")

                def _number(name: str) -> float:
                    try:
                        return float(getattr(report, name, 0.0) or 0.0)
                    except (TypeError, ValueError):
                        return 0.0

                capture_duration_s = _number("duration_seconds")
                capture_peak_rms = _number("peak_rms")
                capture_ambient_rms = _number("ambient_rms")
                capture_threshold = _number("threshold")
                capture_effective_threshold = _number("effective_threshold")
                capture_speech_onset_s = _number("speech_onset_s")
                capture_speech_end_s = _number("speech_end_s")
                capture_trailing_silence_s = _number("trailing_silence_s")
                capture_sample_rate = int(_number("sample_rate"))
                capture_channels = int(_number("channels"))
                capture_source_sample_rate = int(_number("source_sample_rate"))
                capture_source_channels = int(_number("source_channels"))
            self._emit("audio", "audio captured")
            if capture_heard_speech is True:
                self._emit("speech", "speech detected")
            elif capture_heard_speech is False:
                self._emit(
                    "speech",
                    f"no speech detected above threshold ({capture_reason or 'gate'})",
                )

            with self._lock:
                self._transition(WakeState.PROCESSING)

            stage = "stt"
            # A capture that measured no speech above threshold is an empty
            # capture, not a recognition failure. Transcribing the silent/
            # ambient buffer only spends latency (and invites hallucinated
            # text); skip it and report the measured reason instead. The
            # decision comes from the measured flag, not the stop reason: a
            # capture source may end without speech for a reason outside the
            # tracker's enum (for example caller-ended) and must still not be
            # handed to STT.
            capture_empty = report is not None and capture_heard_speech is False
            stage_clock = self._clock()
            try:
                if capture_empty:
                    transcript = None
                else:
                    transcript = self._stt.transcribe(audio, format="wav")
                    segments = getattr(transcript, "segments", None)
                    if segments is not None:
                        try:
                            stt_segment_count = len(segments)
                        except TypeError:
                            stt_segment_count = 0
            finally:
                stt_ms = (self._clock() - stage_clock) * 1000.0
                if not capture_empty:
                    metrics = getattr(self._stt, "last_metrics", None)
                    if metrics is not None:
                        stt_audio_sample_rate = int(
                            getattr(metrics, "sample_rate", 0) or 0
                        )
                        stt_audio_channels = int(
                            getattr(metrics, "channels", 0) or 0
                        )
                        stt_audio_dtype = str(
                            getattr(metrics, "dtype", "") or ""
                        )
                        stt_audio_duration_s = float(
                            getattr(metrics, "duration_s", 0.0) or 0.0
                        )
                        stt_audio_peak = float(
                            getattr(metrics, "peak", 0.0) or 0.0
                        )
                        stt_audio_rms = float(
                            getattr(metrics, "rms", 0.0) or 0.0
                        )
                        stt_audio_non_silent_s = float(
                            getattr(metrics, "non_silent_s", 0.0) or 0.0
                        )
                    if capture_duration_s > 0.0 and stt_audio_duration_s > 0.0:
                        stt_trim_duration_s = max(
                            0.0, capture_duration_s - stt_audio_duration_s
                        )
                    shim_ms = getattr(self._stt, "last_inference_ms", 0.0)
                    try:
                        shim_value = float(shim_ms or 0.0)
                    except (TypeError, ValueError):
                        shim_value = 0.0
                    stt_inference_ms = shim_value if shim_value > 0.0 else stt_ms
                    stt_error_category = str(
                        getattr(self._stt, "last_error_category", "") or ""
                    )
            text = _extract_text(transcript)
            transcript_text = text
            transcript_category = "successful" if text else "empty"
            if not text:
                if capture_empty or capture_heard_speech is False:
                    empty_reason = "capture"
                    self._emit("stt", "transcription skipped: no speech captured")
                else:
                    empty_reason = "stt"
                    self._emit("stt", "transcription empty")
                if not self._advance(WakeState.COOLDOWN, token):
                    return ""
                self._cooldown()
                self._advance(WakeState.ARMED, token)
                return ""
            self._emit("stt", "transcription completed")
            if transcript_text:
                self._emit("heard", transcript_text)

            self._require_current(token)
            stage = "assistant"
            self._emit("llm", "text passed to LLM")
            # Metrics were reset at the start of this turn (see above), so a
            # control phrase that never calls the model leaves them at zero
            # instead of attributing the previous turn's numbers to this one.
            respond_started = self._clock()
            # ``first_audio_ms`` is the perceived latency: from the end of STT
            # to the first chunk handed to the speaker. The first chunk is
            # often far earlier than the full reply, which is exactly why this
            # is the number that matters for "does JARVIS feel responsive".
            first_chunk_seen = False
            response_emitted = False
            tts_started = False
            # One interruption window spans the whole reply, not one per
            # streamed sentence batch. Entered lazily with the first spoken
            # batch and closed after generation ends, so a "stop" recognised
            # while the next batch is being generated still cancels the reply.
            reply_scope = ExitStack()
            reply_window_started = False

            # Prefer speaking while generating. ``_respond`` stays the contract
            # (a ``str -> str`` callable), so a responder that cannot stream
            # needs no special case: ``stream_into`` falls back to it and hands
            # the whole reply over as one chunk.
            def speak_chunks(chunks: Any) -> None:
                nonlocal stage, cancelled, first_audio_ms, tts_ms
                nonlocal first_chunk_seen, response_emitted, tts_started, spoke
                nonlocal reply_window_started
                if cancelled:
                    return
                if not first_chunk_seen:
                    first_audio_ms = (self._clock() - respond_started) * 1000.0
                    first_chunk_seen = True
                if not response_emitted:
                    response_emitted = True
                    self._emit("response", "response generated")
                if not self._advance(WakeState.SPEAKING, token):
                    # The user stopped the session while the reply was being
                    # produced. Do not hand more text to the speaker.
                    cancelled = True
                    return
                # One lifecycle start per turn, not one per streamed batch:
                # streaming calls this callback once per finished sentence.
                if not tts_started:
                    tts_started = True
                    self._emit("tts", "TTS started")
                speak_started = self._clock()
                spoke = True
                # Generation and speaking share one streaming thread: while a
                # chunk is synthesized/played the failing stage is "tts", but
                # once the call returns the turn is back in "assistant". Without
                # restoring the stage, an LLM error on a later token after the
                # first sentence was spoken was misreported as a TTS failure.
                stage = "tts"
                try:
                    if not reply_window_started:
                        open_reply = getattr(self._tts, "reply_window", None)
                        if callable(open_reply):
                            reply_scope.enter_context(open_reply())
                        reply_window_started = True
                    speak_many = getattr(self._tts, "speak_chunks", None)
                    if callable(speak_many):
                        # Joins the reply window (or opens its own for a
                        # single-call shim) and holds the half-duplex interlock.
                        speak_many(chunks)
                    else:
                        # ``TtsProtocol`` only promises ``speak``. A shim without
                        # ``speak_chunks`` has no interlock window to hold either,
                        # so speaking the chunks one by one is equivalent for it.
                        for chunk in chunks:
                            self._tts.speak(chunk)
                except Exception:
                    # Keep ``stage == "tts"`` so the outer handler can read the
                    # shim's synth/playback sub-stage.
                    raise
                else:
                    stage = "assistant"
                finally:
                    # Measure actual elapsed time even when synthesis/playback
                    # raises, so a failed turn still shows where its time went.
                    tts_ms += (self._clock() - speak_started) * 1000.0
                    # Streaming hands each sentence batch to the shim
                    # separately. A stop during batch N must end the *whole*
                    # reply: the shim's next speech window clears its own stop
                    # flag, so without recording it here the remaining batches
                    # would start playing again after the user said "stop".
                    if self._playback_interrupted():
                        cancelled = True

            # A cancelled chunk callback must also end generation: continuing
            # to decode a reply nobody will hear just burns the GPU and makes
            # the next wake slower. Raising here unwinds through
            # ``stream_into``'s ``finally``, so history is still recorded.
            def speak_unless_cancelled(chunks: Any) -> None:
                speak_chunks(chunks)
                if cancelled or not self.is_current(token):
                    raise _TurnCancelled()

            stage_clock = self._clock()
            try:
                if _supports_streaming(self._respond):
                    try:
                        reply = self._respond.stream_into(
                            text, on_chunks=speak_unless_cancelled
                        )
                    except _TurnCancelled:
                        reply = ""
                else:
                    reply = self._respond(text)
                    if reply:
                        response_emitted = True
                        self._emit("response", "response generated")
                        self._emit("reply", str(reply))
                        speak_chunks([reply])
                if _supports_streaming(self._respond) and reply:
                    self._emit("reply", str(reply))
            finally:
                # Close the reply-level interruption window before checking
                # whether playback was interrupted. Closing stops the monitor
                # and ends the half-duplex bracket but deliberately leaves the
                # stop flag set for the check below and for session cleanup.
                reply_scope.close()
                reply_ms = (self._clock() - stage_clock) * 1000.0

            if self._playback_interrupted():
                # The user spoke over the reply. This is NOT a failure and NOT the
                # session-ending stop command: it means "stop talking". End the
                # turn quietly and return to listening, so the next wake works
                # without an explicit re-arm.
                cancelled = True
                clear = getattr(self._tts, "clear_stop", None)
                if callable(clear):
                    clear()
                with self._lock:
                    speaking = self._state is WakeState.SPEAKING
                if speaking and self._advance(WakeState.COOLDOWN, token):
                    self._cooldown()
                    self._advance(WakeState.ARMED, token)
                return ""

            if cancelled or not self._advance(WakeState.COOLDOWN, token):
                # Keep whatever was spoken out of the return value only when
                # nothing was; a partial reply is still the honest answer.
                return reply if isinstance(reply, str) else ""

            self._cooldown()

            # ``_advance`` re-checks the token: the cooldown may have been
            # where the user stopped listening. ``_lock`` is an RLock, so this
            # keeps the completed-count increment atomic with the transition.
            with self._lock:
                if self._advance(WakeState.ARMED, token):
                    self._completed += 1
            return reply

        except StaleSessionError:
            raise
        except _TurnCancelled:
            # The user ended the session mid-reply. Not a failure: the token is
            # already gone, so there is nothing to restore and nothing to
            # report. The partial reply is not returned -- nobody is listening
            # for it, and history was already recorded by the responder.
            return ""
        except KeyboardInterrupt:
            # Not an Exception subclass: the turn unwinds without reaching the
            # handler below, so clean up here before it propagates. The audio is
            # still dropped by ``finally``.
            with self._lock:
                self.abandon(reason="interrupted during turn")
            raise
        except Exception as exc:  # noqa: BLE001 - fail closed, then re-raise
            error_stage = stage
            if stage == "tts":
                # The shim knows whether synthesis or the player raised; only
                # the stage token is copied, never the exception message.
                tts_error_stage = str(
                    getattr(self._tts, "last_error_stage", "") or ""
                )
            if stage in ("audio", "stt"):
                transcript_category = "error"
            if stage == "stt" and not stt_error_category:
                stt_error_category = classify_stt_error(exc)
            if stage == "audio":
                self._emit(
                    "capture_failed", f"{type(exc).__name__}: {exc}"
                )
            elif stage == "stt":
                self._emit(
                    "stt_failed", f"{type(exc).__name__}: {exc}"
                )
            with self._lock:
                self._fail(stage, f"{type(exc).__name__}: {exc}")
            raise
        finally:
            # Never retain audio beyond the turn.
            audio = None
            if error_stage == "tts":
                playback_status = "failed"
            elif not spoke:
                playback_status = "skipped"
            elif cancelled:
                playback_status = "interrupted"
            else:
                playback_status = "completed"
            if playback_status in ("completed", "interrupted", "failed"):
                self._emit("playback", playback_status)
            # Numbers only: the shim may expose a per-turn synth/playback
            # split. A duck-typed TTS without it simply leaves these at zero.
            tts_metrics = getattr(self._tts, "last_metrics", None)
            if tts_metrics is not None:
                try:
                    synth_ms = float(getattr(tts_metrics, "synth_ms", 0.0) or 0.0)
                    playback_ms = float(
                        getattr(tts_metrics, "playback_ms", 0.0) or 0.0
                    )
                    tts_first_chunk_ms = float(
                        getattr(tts_metrics, "first_chunk_synth_ms", 0.0) or 0.0
                    )
                    player_start_ms = float(
                        getattr(tts_metrics, "player_start_ms", 0.0) or 0.0
                    )
                except (TypeError, ValueError):
                    synth_ms = 0.0
                    playback_ms = 0.0
                    tts_first_chunk_ms = 0.0
                    player_start_ms = 0.0
            # First-audible estimate: respond_started -> first chunk handoff
            # (``first_audio_ms``) plus first chunk handoff -> player started
            # (``player_start_ms``, measured by the TTS shim). Labelled an
            # estimate because device output buffering is not observable here.
            if first_audio_ms > 0.0 and player_start_ms > 0.0:
                first_audible_est_ms = first_audio_ms + player_start_ms
            llm_metrics = getattr(llm_metrics_source, "last_generation_metrics", None)
            if llm_metrics is not None:
                try:
                    prompt_tokens = int(
                        getattr(llm_metrics, "prompt_tokens", 0) or 0
                    )
                    llm_ttft_ms = float(getattr(llm_metrics, "ttft_ms", 0.0) or 0.0)
                except (TypeError, ValueError):
                    prompt_tokens = 0
                    llm_ttft_ms = 0.0
            self._last_timing = TurnTiming(
                capture_ms=capture_ms,
                stt_ms=stt_ms,
                first_audio_ms=first_audio_ms,
                tts_ms=tts_ms,
                reply_ms=reply_ms,
                total_ms=(self._clock() - timing_started) * 1000.0,
                reply_chars=len(reply) if isinstance(reply, str) else 0,
                cancelled=cancelled,
                error_stage=error_stage,
                capture_heard_speech=capture_heard_speech,
                capture_reason=capture_reason,
                capture_duration_s=capture_duration_s,
                capture_peak_rms=capture_peak_rms,
                capture_ambient_rms=capture_ambient_rms,
                capture_sample_rate=capture_sample_rate,
                capture_channels=capture_channels,
                capture_source_sample_rate=capture_source_sample_rate,
                capture_source_channels=capture_source_channels,
                capture_threshold=capture_threshold,
                capture_effective_threshold=capture_effective_threshold,
                capture_speech_onset_s=capture_speech_onset_s,
                capture_speech_end_s=capture_speech_end_s,
                capture_trailing_silence_s=capture_trailing_silence_s,
                stt_audio_sample_rate=stt_audio_sample_rate,
                stt_audio_channels=stt_audio_channels,
                stt_audio_dtype=stt_audio_dtype,
                stt_audio_duration_s=stt_audio_duration_s,
                stt_audio_peak=stt_audio_peak,
                stt_audio_rms=stt_audio_rms,
                stt_audio_non_silent_s=stt_audio_non_silent_s,
                stt_trim_duration_s=stt_trim_duration_s,
                stt_segment_count=stt_segment_count,
                stt_inference_ms=stt_inference_ms,
                stt_error_category=stt_error_category,
                empty_reason=empty_reason,
                transcript_category=transcript_category,
                playback_status=playback_status,
                synth_ms=synth_ms,
                playback_ms=playback_ms,
                tts_error_stage=tts_error_stage,
                prompt_tokens=prompt_tokens,
                llm_ttft_ms=llm_ttft_ms,
                tts_first_chunk_ms=tts_first_chunk_ms,
                player_start_ms=player_start_ms,
                first_audible_est_ms=first_audible_est_ms,
                transcript=transcript_text,
            )

    def _playback_interrupted(self) -> bool:
        """True when the TTS shim reports a stop request for this utterance.

        The shim exposes this as a property; a duck-typed shim may expose a
        method. Both are accepted because the session manager's contract is
        ``TtsProtocol`` (``speak`` only), and interrupting is an optional
        capability rather than a requirement.
        """
        flag = getattr(self._tts, "stop_requested", False)
        if callable(flag):
            try:
                return bool(flag())
            except Exception:  # noqa: BLE001 - a broken probe is "not interrupted"
                return False
        return bool(flag)

    def _cooldown(self) -> None:
        if self._config.cooldown_seconds > 0:
            self._sleep(self._config.cooldown_seconds)

    def recover_after_transient(self) -> bool:
        """Re-arm the *current* session after a recoverable failure.

        This exists only for :class:`~openjarvis.speech._wake_supervisor`'s
        bounded retry. It deliberately:

        * only works from ``ERROR``,
        * only when a token is still present (i.e. the session was not
          disarmed), and
        * keeps the same token, so no new session is created and a stale
          result can never be resurrected.

        Returns ``False`` when recovery is not possible; callers must then stop.
        """
        with self._lock:
            if self._state is not WakeState.ERROR or self._token is None:
                return False
            self._state = WakeState.ARMED
            self._last_error = ""
            self._last_error_category = ""
            return True

    # -- test/diagnostic seams --------------------------------------------

    def replace_stt(self, stt: SttProtocol) -> None:
        """Swap the transcriber for the next turn.

        Used by diagnostics and tests to force a specific stage failure. The
        manager is a composition root, so this is a supported seam rather than
        requiring callers to poke at a private attribute.
        """
        with self._lock:
            self._stt = stt

    def replace_responder(self, respond: Callable[[str], str]) -> None:
        """Swap the answer source for the next turn."""
        with self._lock:
            self._respond = respond


def _extract_text(transcript: Any) -> str:
    """Pull text out of a transcription result without assuming a type."""
    if transcript is None:
        return ""
    text = getattr(transcript, "text", transcript)
    if not isinstance(text, str):
        return ""
    return text.strip()


__all__ = [
    "ALLOWED_TRANSITIONS",
    "AudioInputProtocol",
    "DetectorProtocol",
    "InvalidTransition",
    "NotArmedError",
    "SessionError",
    "SessionSnapshot",
    "SessionToken",
    "StaleSessionError",
    "SttProtocol",
    "TtsProtocol",
    "VoiceSessionConfig",
    "VoiceSessionManager",
    "WakeState",
]
