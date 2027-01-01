"""Continuous voice assistant: wake word in, spoken answer out, repeat.

This is the wiring module. It does not re-implement any decision that already
has a home:

* **When a wake counts, and what a turn is** -- :class:`VoiceSessionManager`
  (token-validated, fails closed to ``ERROR``).
* **What to do when a stage fails** -- :class:`WakeSupervisor` (bounded retry,
  disarms after repeated failure, never re-arms by itself).
* **Microphone ownership and the capture format** -- ``GuardedMicrophoneCapture``
  and :class:`WakeListener`.
* **Half-duplex** -- :class:`HalfDuplexController`, so JARVIS never transcribes
  its own voice.

What lives here is the *cycle*: listen -> confirm -> capture -> transcribe ->
answer -> speak -> listen again. The single hard rule is the microphone
handoff: the listener releases the guard before the turn captures, and the
turn's capture releases it before the listener resumes. Both are structural
(context managers), not conventions.

Failure policy
--------------
A failed turn does not kill the session. The supervisor retries transient
errors a bounded number of times, and three consecutive failures disarm. Any
other outcome returns to listening. Nothing here opens a device at import time
and nothing captures audio unless :meth:`AssistantLoop.run` is called by an
explicit user command.
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

from openjarvis.speech._conversation import (
    AcknowledgementPicker,
    ConversationWindow,
    is_conversation_exit,
    is_stop_phrase,
)
from openjarvis.speech._sentence_chunks import SentenceStream
from openjarvis.speech._voice_session import (
    SessionError,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_listener import (
    ListenerUnavailable,
    is_transient_listener_error,
)
from openjarvis.speech._wake_supervisor import (
    RecoveryOutcome,
    WakeSupervisor,
)
from openjarvis.speech._web_lookup import WebLookup

logger = logging.getLogger(__name__)

#: Spoken acknowledgement that the wake word was accepted and the microphone
#: has switched to command capture. Also covers the ~100-200 ms device reopen.
DEFAULT_CONFIRMATION = "Yes?"

#: Characters of spoken reply before the assistant finishes and listens again.
#:
#: Speech is ~19 ms/char on this CPU backend, so 480 chars is already ~9 s of
#: talking. The limit is generous enough for two real sentences and short
#: enough that a rambling answer cannot monopolise the microphone.
DEFAULT_SPOKEN_BUDGET = 480

#: How many times a wake-only transcript inside an open conversation is
#: answered with a fresh acknowledgement before the window gives up and returns
#: to wake standby. Bounded so repeated wake words cannot hold the microphone.
_MAX_WAKE_REPROMPTS = 2

#: Commands that end voice mode instead of being sent to the model. The rule
#: lives in :mod:`openjarvis.speech._conversation` so exit and stop phrases are
#: normalised and punctuated in one place.
#: (Kept as a comment-only marker: ``is_stop_command`` is the public seam.)

#: Wake phrases are sometimes captured as part of the command ("Hey Jarvis,
#: what time is it"). Stripping them avoids answering "what time is it" as if
#: the user had asked about their own greeting. The bare word "Jarvis" is a
#: wake phrase too: the local openWakeWord model scores it the same way as the
#: full "Hey Jarvis" phrase, so a capture that contains only the wake word
#: must be treated as no command rather than sent to the model.
#:
#: Whisper also mis-hears the name: the STT backend notes "Jarvis" coming back
#: as "Charis"/"Service", and on the owner's microphone it came back as
#: "friend". Those aliases are accepted in the wake-prefix position only (at
#: the start of an utterance), so ordinary sentences that merely mention
#: "friend" or "service" are untouched. "Service" is only a wake name after a
#: greeting ("hey service"), never as the first word of a command.
_WAKE_NAME = r"(?:jarvis|jervis|jarvas|javis|harvis|charis|charvis|friend)"
_GREETING_WAKE_NAME = (
    r"(?:jarvis|jervis|jarvas|javis|harvis|charis|charvis|friend|service)"
)
_WAKE_PREFIX_RE = re.compile(
    rf"^\s*(?:(?:hey|hi|ok(?:ay)?)\s+{_GREETING_WAKE_NAME}|{_WAKE_NAME})\b[,\s]*",
    re.IGNORECASE,
)


def is_stop_command(text: str) -> bool:
    """True when *text* asks to leave voice mode.

    A spoken stop often arrives with the wake word attached ("Jarvis, stop",
    "Hey Jarvis, stop") or with the STT's "friend" alias. Stripping the leading
    wake phrase here keeps the responder path and barge-in on one vocabulary.
    A wake-only transcript is not a stop.
    """
    raw = text or ""
    cleaned = strip_wake_prefix(raw)
    return is_stop_phrase(cleaned if cleaned else raw)


def _extract_reply(result: Any) -> str:
    """Pull the reply text out of whatever an engine returned.

    Engines return a dict (``{"content": ...}``) or an object with a
    ``content`` attribute; both shapes are in use across backends.
    """
    if isinstance(result, dict):
        return str(result.get("content") or result.get("text") or "").strip()
    return str(getattr(result, "content", "") or "").strip()


def _clean_for_history(text: str) -> str:
    """Whitespace-normalised text for the conversation history."""
    return " ".join((text or "").split())


def _spoken_when(instant: Any, note: str = "") -> str:
    """Format an instant the way a person says a time.

    Saying a full ISO timestamp aloud ("2026-12-08T18:00:00+05:00") is
    unlistenable, so the spoken form is relative to today: "at 6:00 PM",
    "tomorrow at 7:30 AM", or "on 2026-12-10 at 6:00 PM".

    The 12-hour form is deliberate, not cosmetic: rendering "18:00" and
    "09:28" through the real TTS and back through real STT produced "6-00"
    and "09-28" (i.e. spoken as a number pair), while "9:28 AM" came back
    cleanly as "9.28am".
    """
    from datetime import datetime

    now = datetime.now().astimezone()
    local = instant.astimezone()
    day_delta = (local.date() - now.date()).days
    # %-I is not portable to Windows' strftime, so strip the pad by hand.
    clock = local.strftime("%I:%M %p").lstrip("0")
    if day_delta == 0:
        spoken = f"at {clock}"
    elif day_delta == 1:
        spoken = f"tomorrow at {clock}"
    else:
        spoken = f"on {local.strftime('%Y-%m-%d')} at {clock}"
    # "tomorrow" is already in the sentence; only assumptions are worth adding
    # out loud.
    if note and note.startswith("assumed"):
        spoken += f" ({note})"
    return spoken


class ReplyBudget:
    """Stop a spoken reply at a sentence boundary once it gets long enough.
    Why: synthesis cost is linear in text length (Kokoro measured ~19 ms/char
    and a fixed ~1.1 s per call on this host), so a 600-character answer is over
    10 s of speech before the assistant is listening again. A small local model
    asked for "a sentence or two" still rambles sometimes.

    The rule is *finish, don't truncate*: chunks are whole sentences, so the
    reply always ends on a full stop. A cut mid-word is both ugly to hear and
    impossible to summarise in conversation history.
    """

    def __init__(self, limit_chars: int) -> None:
        self._limit = max(0, int(limit_chars))
        self._spoken = 0
        self.exhausted = False

    def accept(self, chunks: list[str]) -> list[str]:
        """Return the chunks that still fit; set ``exhausted`` when full.

        A chunk that would push the reply *past* the budget is not started at
        all, so the total stays close to the limit instead of overshooting by a
        whole sentence. The first chunk is always accepted: saying one sentence
        is better than saying nothing.
        """
        if self._limit <= 0:
            return list(chunks)
        taken: list[str] = []
        for chunk in chunks:
            if self.exhausted:
                break
            if self._spoken and self._spoken + len(chunk) > self._limit:
                self.exhausted = True
                break
            taken.append(chunk)
            self._spoken += len(chunk)
            if self._spoken >= self._limit:
                self.exhausted = True
        return taken

    def fit(self, text: str) -> str:
        """Trim an already-complete reply to whole sentences within budget."""
        if self._limit <= 0 or len(text) <= self._limit:
            return text

        from openjarvis.speech._sentence_chunks import chunk_reply

        kept = ""
        for chunk in chunk_reply(text):
            if kept and len(kept) + len(chunk) > self._limit:
                break
            kept += chunk
        # If even the first chunk is over budget it is still the best opening
        # sentence available; dropping it would mean saying nothing at all.
        return kept or text[: self._limit]


def strip_wake_prefix(text: str) -> str:
    """Remove a leading wake phrase from a transcript.

    Returns ``""`` when nothing but punctuation remains: "Hey Jarvis." or
    "Jarvis!" is the wake phrase alone, not a command.
    """
    remainder = _WAKE_PREFIX_RE.sub("", (text or "").strip()).strip()
    if not any(ch.isalnum() for ch in remainder):
        return ""
    return remainder


def is_wake_phrase_only(text: str) -> bool:
    """True when *text* is only a wake phrase, with no command attached."""
    stripped = (text or "").strip()
    if not stripped or _WAKE_PREFIX_RE.match(stripped) is None:
        return False
    return strip_wake_prefix(stripped) == ""


@dataclass
class LoopStats:
    """Observable counters for the CLI status line and tests."""

    wakes: int = 0
    turns_completed: int = 0
    empty_transcripts: int = 0
    stop_commands: int = 0
    failures: int = 0
    last_reply: str = ""
    last_error: str = ""
    #: Stage breakdown of the most recent completed turn (Phase 11). Empty
    #: before the first turn. The CLI prints it so a slow stage is visible
    #: without a profiler attached. This follows the *literal* last turn,
    #: including a stop command or empty capture that correctly has no
    #: first-audio/TTS time.
    last_timing: dict[str, Any] = field(default_factory=dict)
    #: Stage breakdown of the most recent turn that actually spoke a reply
    #: (playback completed/interrupted/failed). Kept separately so a final
    #: stop-command turn with 0 ms first-audio/TTS does not hide the latency of
    #: the last answered question.
    last_answer_timing: dict[str, Any] = field(default_factory=dict)
    #: Reads the host dropped before they could be scored, for the whole
    #: session. Non-zero means at least one phrase may never have reached the
    #: detector -- the difference between "not said" and "not heard".
    input_gaps: int = 0
    #: Follow-up utterances answered without a new wake word. ``0`` means the
    #: session only ever ran one turn per wake.
    conversation_turns: int = 0
    #: Times a conversation ended by a spoken exit phrase ("that's all"), as
    #: opposed to the session-ending stop words counted in ``stop_commands``.
    exit_commands: int = 0
    #: Turns whose capture measured no speech above the energy threshold.
    #: Counted separately from a recogniser that heard speech but returned no
    #: text, so "the mic heard nothing" and "STT returned nothing" are not
    #: reported as the same failure.
    empty_captures: int = 0
    #: Turns where speech was captured but transcription returned no text.
    empty_transcriptions: int = 0
    #: Turn failures attributed to the capture, STT and TTS stages.
    capture_failures: int = 0
    stt_failures: int = 0
    tts_failures: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "wakes": self.wakes,
            "turns_completed": self.turns_completed,
            "empty_transcripts": self.empty_transcripts,
            "stop_commands": self.stop_commands,
            "failures": self.failures,
            "last_error": self.last_error,
            "last_timing": dict(self.last_timing),
            "last_answer_timing": dict(self.last_answer_timing),
            "input_gaps": self.input_gaps,
            "conversation_turns": self.conversation_turns,
            "exit_commands": self.exit_commands,
            "empty_captures": self.empty_captures,
            "empty_transcriptions": self.empty_transcriptions,
            "capture_failures": self.capture_failures,
            "stt_failures": self.stt_failures,
            "tts_failures": self.tts_failures,
        }


class AssistantLoop:
    """Runs the wake -> answer -> wake cycle until stopped.

    Parameters
    ----------
    manager:
        An **already armed** :class:`VoiceSessionManager`. The caller arms it,
        because arming is the user's explicit act.
    listener:
        :class:`WakeListener` used between turns.
    supervisor:
        Bounded retry policy for turns.
    confirm:
        Spoken on detection before capture starts. ``""`` disables it; the
        loop still works but the user has no cue that capture is live. A
        string is spoken verbatim; an :class:`AcknowledgementPicker` supplies a
        different phrase each wake (see :meth:`_confirm_wake`).
    stop_requested:
        Polled between frames and between turns. ``Ctrl+C`` in the CLI flips a
        flag through this, so a turn in progress can be abandoned without
        killing the process mid-stream.
    conversation:
        Bounded follow-up window. ``None`` (the default) keeps the historical
        one-turn-per-wake behaviour exactly, so every existing caller is
        unaffected. When supplied, one wake opens a conversation and the
        follow-up turns are captured without another wake word.
    exit_word_source:
        Signal list appended to by the responder wrapper when the user said a
        conversation exit phrase. Same channel shape as ``stop_word_source``,
        and it is why "goodbye" can close the window while "stop" still ends
        the session.
    interrupt_source:
        Callable returning the transcript that interrupted the last playback,
        or ``""``. Used to honour an exit phrase spoken *over* the reply, which
        the barge-in monitor consumes before the turn ever sees the text.
    reset_context:
        Called once at the start of :meth:`run`. The builder wires the
        responder's history reset here, so two sessions in one process cannot
        see each other's conversation.
    stop_ends_session:
        When ``True`` (the default), a spoken stop word ends the whole session.
        ``wake assist`` passes ``False``: in always-ready mode "stop" ends the
        current conversation and returns to wake standby, leaving voice mode
        running. Only Ctrl+C, ``jarvis wake stop`` or a disarmed session end
        the process there.
    """

    def __init__(
        self,
        *,
        manager: VoiceSessionManager,
        listener: Any,
        supervisor: WakeSupervisor,
        confirm: Any = DEFAULT_CONFIRMATION,
        stop_requested: Optional[Callable[[], bool]] = None,
        pause_requested: Optional[Callable[[], bool]] = None,
        stats: Optional[LoopStats] = None,
        on_event: Optional[Callable[[str, str], None]] = None,
        stop_word_source: Optional[list[bool]] = None,
        conversation: Optional[ConversationWindow] = None,
        exit_word_source: Optional[list[bool]] = None,
        interrupt_source: Optional[Callable[[], str]] = None,
        reset_context: Optional[Callable[[], None]] = None,
        diagnostics: Optional[dict[str, str]] = None,
        stop_ends_session: bool = True,
        telemetry: Optional[Any] = None,
        warmup: Optional["StartupWarmupTracker"] = None,
        deferred_startup: bool = False,
        sleeper: Callable[[float], None] = time.sleep,
        listener_retry_attempts: int = 2,
        listener_retry_backoff_seconds: float = 0.25,
    ) -> None:
        self._manager = manager
        self._listener = listener
        self._supervisor = supervisor
        self._confirm = confirm
        #: Bounded in-session retry for a transient listener error (microphone
        #: held by another app/component or momentarily unavailable). The
        #: session token is unchanged and no re-arm happens; after the attempts
        #: are exhausted the existing DEGRADED + disarm policy applies.
        self._sleeper = sleeper
        self._listener_retry_attempts = max(1, int(listener_retry_attempts))
        self._listener_retry_backoff_seconds = max(
            0.0, float(listener_retry_backoff_seconds)
        )
        self._stop_requested = stop_requested or (lambda: False)
        #: Polled between frames and turns. While true the microphone is closed
        #: and no turn starts; the session stays armed and resumes on request.
        self._pause_requested = pause_requested or (lambda: False)
        self.stats = stats or LoopStats()
        self._on_event = on_event
        #: Selected mic / STT / language / TTS summary, printed once at start
        #: so a misselected device is visible before the first wake.
        self._diagnostics = dict(diagnostics or {})
        #: Signals appended to by the responder wrapper (see builder). This is
        #: the only stop-word channel: the wrapper is the one component that
        #: actually sees the phrase.
        self._stop_word_source = stop_word_source
        #: Same channel for conversation exits (not session stops).
        self._exit_word_source = exit_word_source
        self._interrupt_source = interrupt_source or (lambda: "")
        self._reset_context = reset_context
        self._conversation = conversation
        #: A stop command ends the whole session, not just the turn. Set in
        #: :meth:`_classify_outcome` and read by :meth:`_should_continue`.
        self._stop_hit = False
        #: A conversation exit phrase. Deliberately **not** read by
        #: :meth:`_should_continue`: the session keeps running and returns to
        #: wake standby.
        self._exit_hit = False
        #: Whether a spoken stop word ends the session (default) or only ends
        #: the current conversation. Always-ready mode uses the softer form so
        #: "stop" never silently kills wake listening.
        self._stop_ends_session = bool(stop_ends_session)
        #: True when ``_exit_hit`` was caused by a soft spoken stop, so callers
        #: do not also print the generic "conversation ended" standby line.
        self._soft_stop = False
        #: Optional privacy-safe structured diagnostics sink
        #: (:class:`~openjarvis.speech._voice_telemetry.VoiceDiagnosticsLog`).
        self._telemetry = telemetry
        self._turn_counter = 0
        #: Classification of the most recent control utterance
        #: (``stop``/``exit``/``wake_phrase``/``none``), for diagnostics only.
        self._last_stop_classification = "none"
        #: Monotonic wake-detection mark handed from ``run`` to ``_run_turn``
        #: (kept as an attribute so a host/test that wraps ``_run_turn`` with
        #: the historical signature keeps working).
        self._wake_detected_at: Optional[float] = None
        #: One-time startup warm-up progress. ``None`` for hosts that construct
        #: the loop directly; the always-ready runtime treats that as already
        #: ready and simply skips the wait.
        self._warmup = warmup
        #: True only for the real ``wake assist`` path: the always-ready
        #: runtime must not wait for the model or speak a greeting before the
        #: wake listener and microphone are usable.
        self._deferred_startup = bool(deferred_startup)

    # -- startup lifecycle -------------------------------------------------

    @property
    def deferred_startup(self) -> bool:
        return self._deferred_startup

    def wait_for_warmup(self, timeout: Optional[float] = None) -> bool:
        """Wait for the one-time startup warm-up; ``True`` when it completed."""
        if self._warmup is None:
            return True
        return self._warmup.wait(timeout)

    def warmup_snapshot(self) -> dict[str, Any]:
        """Measured startup warm-up result (durations and status tokens only)."""
        if self._warmup is None:
            return {"done": True, "total_ms": 0.0, "stages": {}}
        return self._warmup.snapshot()

    def greet(self, text: str) -> bool:
        """Speak the one-time startup greeting on the already-built TTS backend.

        This is deliberately not a conversation turn: it is never added to the
        responder history, never calls the LLM and never opens the microphone.
        The TTS shim owns the half-duplex interlock, so the opening wake
        listener cannot pick up the greeting as a command. A greeting failure
        is reported as a warning and does not stop voice mode from starting.
        """
        phrase = " ".join(str(text or "").split())
        if not phrase:
            return False
        tts = getattr(self._manager, "tts", None)
        speak_fixed = getattr(tts, "speak_fixed", None)
        speak = getattr(tts, "speak", None)
        if not callable(speak_fixed) and not callable(speak):
            return False
        self._emit("greeting", phrase)
        self._emit("tts", "startup greeting")
        try:
            if callable(speak_fixed):
                speak_fixed(phrase)
            else:
                speak(phrase)
        except Exception as exc:  # noqa: BLE001 - greeting is best effort
            logger.debug("startup greeting failed", exc_info=True)
            self._emit("warning", f"startup greeting failed: {type(exc).__name__}")
            return False
        # Wait out the half-duplex tail before wake standby opens the detector,
        # otherwise the greeting's own reverberation could be scored as speech.
        wait = getattr(tts, "wait_until_capturable", None)
        if callable(wait):
            try:
                wait(timeout=1.0)
            except Exception:  # noqa: BLE001 - tail wait is best effort
                pass
        self._emit("playback", "completed")
        return True

    # -- reporting ---------------------------------------------------------

    def _emit(self, kind: str, message: str) -> None:
        if self._on_event is not None:
            try:
                self._on_event(kind, message)
            except Exception:  # noqa: BLE001 - reporting must never break a turn
                logger.debug("event handler failed", exc_info=True)

    def _record(self, event: str, **fields: Any) -> None:
        """Write one privacy-safe diagnostic record, if a sink is attached."""
        if self._telemetry is None:
            return
        try:
            self._telemetry.record(event, **fields)
        except Exception:  # noqa: BLE001 - diagnostics never break voice mode
            logger.debug("telemetry write failed", exc_info=True)

    def _record_turn(self, timing: Any) -> None:
        """Record measured stage facts for the turn that just finished.

        Only numbers, booleans and enumerated status tokens are passed; the
        transcript text is deliberately never part of this record.
        """
        if self._telemetry is None:
            return
        fields: dict[str, Any] = {
            "turn_id": self._turn_counter,
            "stop_classification": self._last_stop_classification,
        }
        self._turn_counter += 1
        if timing is not None:
            error_stage = str(getattr(timing, "error_stage", "") or "")
            category = str(getattr(timing, "transcript_category", "") or "")
            empty_reason = str(getattr(timing, "empty_reason", "") or "")
            playback = str(getattr(timing, "playback_status", "") or "")
            if error_stage == "stt":
                stt_status = "failed"
            elif error_stage == "audio":
                stt_status = "skipped"
            elif empty_reason == "capture" or (not category and not error_stage):
                stt_status = "skipped"
            elif category == "empty":
                stt_status = "empty"
            elif category == "error":
                stt_status = "failed"
            elif category == "successful":
                stt_status = "completed"
            else:
                stt_status = "skipped"
            if category == "successful":
                if error_stage == "assistant":
                    llm_status = "failed"
                elif error_stage in ("audio", "stt"):
                    llm_status = "skipped"
                else:
                    # The responder ran. TTS failure still means the LLM step
                    # completed; stop/exit/wake-only replies are reported by
                    # stop_classification instead.
                    llm_status = "completed"
                if self._last_stop_classification != "none":
                    # A captured control phrase ("stop"/"goodbye") returns ""
                    # from the responder wrapper without calling the model, so
                    # it genuinely skips the LLM. A stop/exit word said *over*
                    # a reply is classified into the same channel after the
                    # model already ran and playback was interrupted (or no
                    # answer was left to speak); that turn completed the LLM.
                    llm_ran = bool(
                        getattr(timing, "prompt_tokens", 0)
                        or getattr(timing, "llm_ttft_ms", 0.0)
                        or playback in ("completed", "interrupted", "failed")
                    )
                    if not llm_ran:
                        llm_status = "skipped"
            else:
                llm_status = "skipped"
            if error_stage == "tts":
                tts_status = "failed"
            elif playback:
                tts_status = playback
            else:
                tts_status = "skipped"
            capture_source_rate = int(
                getattr(timing, "capture_source_sample_rate", 0) or 0
            )
            capture_rate = int(
                getattr(timing, "capture_sample_rate", 0) or 0
            )
            stt_rate = int(getattr(timing, "stt_audio_sample_rate", 0) or 0)
            fields.update(
                input_sample_rate=capture_source_rate or capture_rate,
                output_sample_rate=stt_rate or capture_rate,
                stt_audio_sample_rate=stt_rate,
                stt_audio_channels=int(
                    getattr(timing, "stt_audio_channels", 0) or 0
                ),
                stt_audio_dtype=str(
                    getattr(timing, "stt_audio_dtype", "") or ""
                ),
                stt_audio_duration_s=float(
                    getattr(timing, "stt_audio_duration_s", 0.0) or 0.0
                ),
                stt_audio_peak=float(
                    getattr(timing, "stt_audio_peak", 0.0) or 0.0
                ),
                stt_audio_rms=float(
                    getattr(timing, "stt_audio_rms", 0.0) or 0.0
                ),
                stt_audio_non_silent_s=float(
                    getattr(timing, "stt_audio_non_silent_s", 0.0) or 0.0
                ),
                stt_trim_duration_s=float(
                    getattr(timing, "stt_trim_duration_s", 0.0) or 0.0
                ),
                stt_segment_count=int(
                    getattr(timing, "stt_segment_count", 0) or 0
                ),
                stt_inference_ms=float(
                    getattr(timing, "stt_inference_ms", 0.0) or 0.0
                ),
                stt_error_category=str(
                    getattr(timing, "stt_error_category", "") or ""
                ),
                capture_duration_s=float(
                    getattr(timing, "capture_duration_s", 0.0) or 0.0
                ),
                capture_peak_rms=float(
                    getattr(timing, "capture_peak_rms", 0.0) or 0.0
                ),
                capture_ambient_rms=float(
                    getattr(timing, "capture_ambient_rms", 0.0) or 0.0
                ),
                capture_sample_rate=int(
                    getattr(timing, "capture_sample_rate", 0) or 0
                ),
                capture_channels=int(
                    getattr(timing, "capture_channels", 0) or 0
                ),
                capture_source_sample_rate=int(
                    getattr(timing, "capture_source_sample_rate", 0) or 0
                ),
                capture_source_channels=int(
                    getattr(timing, "capture_source_channels", 0) or 0
                ),
                capture_threshold=float(
                    getattr(timing, "capture_threshold", 0.0) or 0.0
                ),
                capture_effective_threshold=float(
                    getattr(timing, "capture_effective_threshold", 0.0) or 0.0
                ),
                # Mission 9a: onset/endpoint and trailing silence (audio time).
                capture_speech_onset_s=float(
                    getattr(timing, "capture_speech_onset_s", 0.0) or 0.0
                ),
                capture_speech_end_s=float(
                    getattr(timing, "capture_speech_end_s", 0.0) or 0.0
                ),
                capture_trailing_silence_s=float(
                    getattr(timing, "capture_trailing_silence_s", 0.0) or 0.0
                ),
                capture_reason=str(getattr(timing, "capture_reason", "") or ""),
                empty_reason=empty_reason,
                speech_detected=getattr(timing, "capture_heard_speech", None),
                stt_ms=float(getattr(timing, "stt_ms", 0.0) or 0.0),
                stt_status=stt_status,
                transcript_category=category or "empty",
                llm_status=llm_status,
                tts_status=tts_status,
                playback_status=playback or "skipped",
                error_stage=error_stage,
                tts_ms=float(getattr(timing, "tts_ms", 0.0) or 0.0),
                reply_ms=float(getattr(timing, "reply_ms", 0.0) or 0.0),
                total_ms=float(getattr(timing, "total_ms", 0.0) or 0.0),
                # Mission 5: where the answer latency went. ``first_audio_ms``
                # is measured by the session (LLM request start to the first
                # chunk handed to TTS); synth/playback are measured by the TTS
                # shim with numbers only, never text or audio.
                first_audio_ms=float(
                    getattr(timing, "first_audio_ms", 0.0) or 0.0
                ),
                synth_ms=float(getattr(timing, "synth_ms", 0.0) or 0.0),
                playback_ms=float(getattr(timing, "playback_ms", 0.0) or 0.0),
                tts_error_stage=str(
                    getattr(timing, "tts_error_stage", "") or ""
                ),
                # Mission 9a: LLM/TTS latency split (monotonic durations only).
                prompt_tokens=int(getattr(timing, "prompt_tokens", 0) or 0),
                llm_ttft_ms=float(
                    getattr(timing, "llm_ttft_ms", 0.0) or 0.0
                ),
                tts_first_chunk_ms=float(
                    getattr(timing, "tts_first_chunk_ms", 0.0) or 0.0
                ),
                player_start_ms=float(
                    getattr(timing, "player_start_ms", 0.0) or 0.0
                ),
                first_audible_est_ms=float(
                    getattr(timing, "first_audible_est_ms", 0.0) or 0.0
                ),
            )
        else:
            # A source without timing still gets a coarse category so the
            # diagnostic stream stays continuous.
            fields.update(
                stt_status="skipped",
                transcript_category="empty",
                llm_status="skipped",
                tts_status="skipped",
                playback_status="skipped",
            )
        self._record("turn", **fields)

    def _listen_with_busy_retry(self) -> Any:
        """Listen, retrying a transient busy/unavailable microphone a bounded
        number of times with backoff before the DEGRADED policy applies.

        The same armed session is used throughout (no re-arm, no new token).
        Stop/pause requests cut the wait short via ``_should_continue``, and
        non-transient failures (missing detector/model) are never retried.
        """
        attempts = self._listener_retry_attempts
        for attempt in range(1, attempts + 1):
            try:
                return self._listener.listen_until_detection(
                    should_continue=self._should_continue
                )
            except ListenerUnavailable as exc:
                if (
                    attempt >= attempts
                    or not is_transient_listener_error(exc.reason)
                    or not self._should_continue()
                ):
                    raise
                delay = self._listener_retry_backoff_seconds * (2 ** (attempt - 1))
                logger.debug(
                    "listener transient failure; retry %d/%d after %.2fs",
                    attempt + 1,
                    attempts,
                    delay,
                )
                if delay > 0:
                    self._sleeper(delay)
        raise ListenerUnavailable("listener unavailable")  # pragma: no cover

    def _should_continue(self) -> bool:
        """Keep listening unless the user stopped or the session is gone.

        A spoken stop command is checked first: it is the user's explicit "I am
        done", so it must end the session rather than being counted and
        ignored. This is the same predicate the listener polls between frames,
        which is what lets an in-flight listen abort instead of waiting for
        audio the user has already declined to give.

        This used to require ``WakeState.ARMED``, which quietly turned *every*
        turn failure into a session exit: a failure moves the session to
        ``ERROR``, so the loop refused to listen again even though the
        supervisor had only counted one failure of its configured three. The
        result was the reported "1 wake(s), 0 answer(s), 1 failure(s)" -- the
        retry budget and the three-strike policy could never be reached.

        ``ERROR`` with a live token is now listenable; the supervisor is the
        only thing allowed to decide that recovery has failed, and it disarms
        explicitly. A disarmed session has no token, so it still stops here.
        """
        if self._stop_hit:
            return False
        if self._stop_requested():
            return False
        # Pausing releases the microphone: the listener stops between frames
        # and an in-flight capture is cancelled. The process stays alive and
        # parked in ``_wait_while_paused`` until resumed or stopped.
        if self._pause_requested():
            return False
        state = self._manager.state
        if state is WakeState.ARMED:
            return True
        return state is WakeState.ERROR and self._manager.token is not None

    def _recover_if_needed(self) -> None:
        """Leave ``ERROR`` before listening again, if a session still exists.

        The supervisor restores the session itself after a turn failure, but
        the manager can also land in ``ERROR`` from a path the supervisor never
        saw -- a detector exception in ``offer_frame`` fails closed and keeps
        the token. Without this the loop would wake, be refused because
        ``run_turn`` requires ``ARMED``, and repeat until the failure budget
        drained: three wasted wakes for one recoverable error.

        Recovery is the manager's documented seam (same token, no new session),
        so this cannot resurrect a session the user disarmed: that has no token
        and ``recover_after_transient`` returns ``False``.
        """
        if self._manager.state is WakeState.ERROR:
            self._manager.recover_after_transient()

    # -- lifecycle ---------------------------------------------------------

    def arm(self) -> Any:
        """Arm the session. The explicit user act that enables listening."""
        return self._manager.arm()

    def disarm(self, *, reason: str = "user") -> None:
        """Stop the session. Safe from any state, including mid-turn."""
        self._manager.disarm(reason=reason)

    def replace_stt(self, stt: Any) -> None:
        """Swap the transcriber. Intended for tests and diagnostics."""
        self._manager.replace_stt(stt)

    def replace_responder(self, respond: Callable[[str], str]) -> None:
        """Swap the answer source. Intended for tests and diagnostics."""
        self._manager.replace_responder(respond)

    # -- cycle -------------------------------------------------------------

    def run(self) -> LoopStats:
        """Listen and answer until stopped, disarmed, or given up.

        Returns the :class:`LoopStats` for the session. Every exit path leaves
        the microphone unowned and the detector closed.
        """
        token = self._manager.token
        if token is None or self._manager.state is not WakeState.ARMED:
            raise SessionError("AssistantLoop requires an armed session")

        try:
            try:
                self._listener.prepare()
            except ListenerUnavailable as exc:
                # A detector/model that cannot load is the same "cannot listen"
                # condition as a busy microphone. Report it and stop cleanly,
                # leaving no live token for a host that does not disarm in a
                # CLI finally block.
                self.stats.last_error = exc.reason
                self._emit("failed", exc.reason)
                # A busy/held/missing microphone (or unavailable detector) is
                # a limitation of the listener, not a turn failure. Publish
                # DEGRADED alongside the failed report so status and probes
                # call it degraded rather than FAILED; ``stats.failures``
                # stays untouched.
                self._emit("degraded", exc.reason)
                self._manager.disarm(reason="error")
                return self.stats
            if self._diagnostics:
                self._emit(
                    "diagnostics",
                    ", ".join(
                        f"{key}={value}"
                        for key, value in self._diagnostics.items()
                        if value
                    ),
                )
            if self._deferred_startup:
                self._emit("detector_ready", "wake detector ready")
            else:
                self._emit("ready", "listening")

            # A new session must not inherit the previous one's conversation.
            # Wired by the builder to the responder's history reset; a host that
            # constructs the loop itself simply has no shared state to clear.
            if self._reset_context is not None:
                try:
                    self._reset_context()
                except Exception:  # noqa: BLE001 - context reset is best effort
                    logger.debug("context reset failed", exc_info=True)

            first_listen = True
            while True:
                if self._pause_requested() and not self._stop_hit:
                    if not self._wait_while_paused():
                        break
                if not self._should_continue():
                    break
                # The microphone is closed for the whole turn -- confirmation,
                # capture, the trailing-silence wait, STT, the model and the
                # reply. Reopening it is therefore a state change the user has
                # to be able to see, otherwise "it did not hear me" is
                # indistinguishable from "it was not listening".
                if not first_listen:
                    self._emit("listening", "listening again")
                first_listen = False
                # A listener error must not escape as a traceback: the CLI shows
                # a session summary, and a transient PortAudio/ONNX hiccup
                # should end voice mode cleanly rather than look like a crash.
                # ``should_continue`` returning False inside the listener is not
                # an error and still returns ``None``.
                try:
                    detection = self._listen_with_busy_retry()
                except ListenerUnavailable as exc:
                    self.stats.last_error = exc.reason
                    self._emit("failed", exc.reason)
                    # A busy/held/missing microphone (or unavailable detector)
                    # is a limitation of the listener, not a turn failure:
                    # DEGRADED keeps status/probes out of FAILED and leaves
                    # ``stats.failures`` at zero.
                    self._emit("degraded", exc.reason)
                    # The device may have been lost mid-session; a session that
                    # cannot listen must be reported as such, not left armed.
                    self._manager.disarm(reason="error")
                    break
                if detection is None:
                    # A listening call that scored audio but never crossed the
                    # threshold is a near miss. Record only its peak score so a
                    # missed wake is diagnosable without lowering the threshold
                    # or ever persisting what was said.
                    peak = getattr(self._listener, "peak_score", None)
                    if isinstance(peak, (int, float)) and float(peak) > 0.0:
                        self._record(
                            "wake_miss",
                            wake_peak_score=round(float(peak), 3),
                        )
                    # A pause is not an exit: park and resume on request.
                    if (
                        self._pause_requested()
                        and not self._stop_requested()
                        and not self._stop_hit
                    ):
                        continue
                    break

                # Monotonic mark for the wake decision, before confirmation or
                # any other work; ``_run_turn`` measures confirmation and the
                # capture window against it (durations only, never audio).
                self._wake_detected_at = time.monotonic()
                self.stats.wakes += 1
                self._emit("wake", f"score {getattr(detection, 'score', 0.0):.3f}")
                self._record(
                    "wake",
                    wake_score=round(
                        float(getattr(detection, "score", 0.0) or 0.0), 3
                    ),
                )
                # ``listen_until_detection`` releases the guard and closes the
                # stream before returning, so this is a fact about the device,
                # not an intention.
                self._emit("mic_closed", "wake")

                if not self._manager.is_current(token):
                    # Disarmed during the detection frame; do not start a turn.
                    break

                self._recover_if_needed()
                completed_before = self.stats.turns_completed
                try:
                    outcome = self._run_turn(token)
                finally:
                    self._wake_detected_at = None
                if outcome is RecoveryOutcome.DISARMED:
                    self._emit("disarmed", self.stats.last_error)
                    break
                if not self._manager.is_current(token):
                    break

                # "Hey Jarvis, that's all" must behave like any other exit: back
                # to standby, session intact. Checked before the stop word
                # because the two are reported on separate channels.
                if self._exit_hit:
                    self._exit_hit = False
                    soft_stop = self._soft_stop
                    self._soft_stop = False
                    if not soft_stop:
                        self._emit("standby", "exit")
                    continue
                if self._stop_hit:
                    break

                # A conversation opens only after an *answered* turn: waking the
                # assistant and then saying nothing is not a conversation, and
                # holding the microphone open for two more silent captures would
                # only delay the user's next wake.
                if (
                    self._conversation is not None
                    and self.stats.turns_completed > completed_before
                ):
                    self._converse(token)
        except BaseException:
            # An unexpected crash (including Ctrl+C outside a managed capture)
            # must not leave an embedded host with a live armed token. The CLI
            # also disarms in its finally; doing it here makes the guarantee
            # hold for every host.
            self._manager.disarm(reason="error")
            raise
        finally:
            # A stop command is a clean user-initiated exit, so the session must
            # not be left armed with a live token behind us. ``disarm`` is
            # idempotent and safe from any state, including the DISARMED the CLI
            # sets in its own ``finally``; doing it here means the guarantee
            # holds for every host, not only the CLI.
            if self._stop_hit:
                self._manager.disarm(reason="user")
            self._listener.close()
            self.stats.input_gaps = int(getattr(self._listener, "audio_gaps", 0) or 0)
            self._emit("stopped", "listener closed")
            self._record(
                "session_end",
                wakes=self.stats.wakes,
                turns_completed=self.stats.turns_completed,
                conversation_turns=self.stats.conversation_turns,
                stop_commands=self.stats.stop_commands,
                exit_commands=self.stats.exit_commands,
                failures=self.stats.failures,
                empty_captures=self.stats.empty_captures,
                empty_transcriptions=self.stats.empty_transcriptions,
                input_gaps=self.stats.input_gaps,
            )

        return self.stats

    def _wait_while_paused(self) -> bool:
        """Park with the microphone closed until resumed or stopped.

        Returns True when the session should keep listening after resuming,
        False when it was stopped or disarmed while paused. A pause is a
        session-level hold, not a disarm: the same token stays valid.
        """
        if not self._pause_requested():
            return True
        self._emit(
            "paused",
            "microphone closed; run `jarvis wake resume` to continue",
        )
        while self._pause_requested():
            if self._stop_hit or self._stop_requested():
                break
            if self._manager.state is WakeState.DISARMED or self._manager.token is None:
                break
            time.sleep(0.05)
        if self._stop_hit or self._stop_requested():
            return False
        if self._manager.state is WakeState.DISARMED or self._manager.token is None:
            return False
        self._emit("resumed", "listening")
        return True

    def request_stop_playback(self, *, reason: str = "stop") -> bool:
        """Interrupt any playback happening right now, if the TTS supports it.

        Used by the cross-process control channel so ``wake pause``/``stop``
        stops JARVIS mid-sentence instead of waiting for the reply to finish.
        """
        tts = getattr(self._manager, "tts", None)
        stop = getattr(tts, "request_stop", None)
        if not callable(stop):
            return False
        try:
            return bool(stop(reason=reason))
        except TypeError:
            try:
                return bool(stop())
            except Exception:  # noqa: BLE001 - interruption is best effort
                return False
        except Exception:  # noqa: BLE001
            return False

    def _run_turn(self, token: Any, *, confirm: bool = True) -> RecoveryOutcome:
        """Confirm, then let the supervisor run one bounded turn.

        ``confirm=False`` is for a conversation follow-up: the user is already
        in a live conversation, so saying "I'm here" before every message would
        be both redundant and a false claim that the microphone had just opened
        for the first time.

        The wake listener's monotonic detection mark is carried on
        ``self._wake_detected_at``. When set (and a confirmation ran), one
        ``wake_confirm`` diagnostics record reports wake-to-confirmation and
        wake-to-capture-window latency as durations only.
        """
        # A stop/exit word reported during *this* turn only; a previous turn's
        # signal must never be attributed to an empty transcript that follows it.
        if self._stop_word_source is not None:
            self._stop_word_source.clear()
        if self._exit_word_source is not None:
            self._exit_word_source.clear()
        # The listener's stream is already closed here: its guard is released.
        # Running the confirmation first means the user hears "Yes?" over a
        # closed microphone, not a recording of JARVIS.
        wake_detected_at = self._wake_detected_at
        wake_to_confirm_ms: Optional[float] = None
        if confirm:
            self._confirm_wake()
            if wake_detected_at is not None:
                wake_to_confirm_ms = max(
                    0.0, (time.monotonic() - wake_detected_at) * 1000.0
                )
        # "Yes?" has finished playing, but the interlock may still be in its
        # reverberation tail. Wait on the interlock's own state rather than
        # guessing a duration, so capture cannot start over JARVIS's voice and
        # the safety interlock is honoured rather than bypassed.
        self._wait_for_capture_window()
        if wake_detected_at is not None and wake_to_confirm_ms is not None:
            wake_to_capture_ms = max(
                0.0, (time.monotonic() - wake_detected_at) * 1000.0
            )
            self._record(
                "wake_confirm",
                wake_to_confirm_ms=round(wake_to_confirm_ms, 1),
                wake_to_capture_ms=round(wake_to_capture_ms, 1),
            )

        try:
            outcome, text = self._supervisor.run_turn(token=token)
        except SessionError:
            return RecoveryOutcome.REJECTED
        except Exception as exc:  # noqa: BLE001 - never crash the loop
            self.stats.failures += 1
            self.stats.last_error = f"{type(exc).__name__}: {exc}"
            # Log the type only: the message can echo user speech.
            logger.warning("turn raised unexpectedly: %s", type(exc).__name__)
            return RecoveryOutcome.REJECTED

        timing = getattr(self._manager, "last_turn_timing", None)
        # A pause/stop control request cancels an in-flight capture. That is a
        # deliberate user action, not an empty capture or a failed turn, so it
        # must not spend the silence budget or count toward three-strike disarm.
        if self._pause_requested() or self._stop_requested():
            if not text and outcome in (
                RecoveryOutcome.COMPLETED,
                RecoveryOutcome.RETRIED_OK,
            ):
                self._record_turn(timing)
                return outcome
            if "CaptureCancelled" in self._verdict(text, outcome):
                self._recover_if_needed()
                self._record_turn(timing)
                return RecoveryOutcome.COMPLETED
        self._last_stop_classification = "none"
        self._classify_outcome(outcome, text)
        self._record_turn(timing)
        if timing is not None and hasattr(timing, "to_dict"):
            try:
                self.stats.last_timing = timing.to_dict()
                # Only a turn that actually handed text to the speaker can
                # answer "how long until audio / how long did TTS take". Stop
                # and empty turns legitimately report 0 ms for both.
                if getattr(timing, "playback_status", "") in (
                    "completed",
                    "interrupted",
                    "failed",
                ):
                    self.stats.last_answer_timing = dict(self.stats.last_timing)
            except Exception:  # noqa: BLE001 - reporting must not break a turn
                logger.debug("timing report failed", exc_info=True)
        return outcome

    # -- conversation ------------------------------------------------------

    def _converse(self, token: Any) -> None:
        """Keep listening for follow-ups until the user leaves or a bound hits.

        This is the whole "one wake, then a conversation" feature, and it is
        deliberately built out of the pieces that already exist:

        * each follow-up is a normal supervised turn, so a transient failure is
          retried by the same policy and three consecutive failures still
          disarm;
        * capture is the same silence-terminated capture, so a follow-up is a
          phrase, not a fixed window;
        * no wake listener is opened between turns, which is what lets the user
          speak without repeating the wake phrase -- and also means the wake
          word itself is not being scored while the conversation is live;
        * the exit phrase closes **the window only**. The session token is
          untouched, so the loop returns to wake standby with the same session,
          exactly as it was before the wake.

        Bounds are enforced by :class:`ConversationWindow`. Two consecutive
        silent captures end it, which is what stops a forgotten open
        conversation from becoming an infinite listening loop.
        """
        window = self._conversation
        if window is None:
            return

        window.start()
        end_hint = (
            "say 'stop', 'goodbye' or 'that's all' to end"
            if not self._stop_ends_session
            else "say 'goodbye' or 'that's all' to end"
        )
        self._emit(
            "conversation",
            f"up to {window.limits.max_turns} turns; {end_hint}",
        )
        disarmed = False
        #: Set when the user spoke a wake phrase alone while a conversation was
        #: open and the bounded re-prompt budget ran out. Until then the phrase
        #: is treated as "I am still here, listen": acknowledge again instead
        #: of silently dropping to standby or spending the silence budget.
        wake_only = False
        wake_re_prompts = 0
        try:
            while self._should_continue() and self._manager.is_current(token):
                if not window.may_continue():
                    break
                # The capture inside the turn opens the microphone; say so
                # before it happens, not after.
                self._emit("listening", "microphone open; speak whenever ready")
                self._recover_if_needed()
                completed_before = self.stats.turns_completed
                outcome = self._run_turn(token, confirm=False)

                if outcome is RecoveryOutcome.DISARMED:
                    disarmed = True
                    self._emit("disarmed", self.stats.last_error)
                    return
                if self._exit_hit:
                    # Left set for ``finally``, which reports the reason once and
                    # clears it. The session itself is untouched: back to standby.
                    return
                if self._stop_hit:
                    return
                if (
                    self._pause_requested() or self._stop_requested()
                ) and self.stats.turns_completed == completed_before:
                    # The user paused/stopped mid-conversation without a
                    # completed turn: close the follow-up window and return to
                    # wake standby (or the pause park), not a silence count.
                    return
                if not self._manager.is_current(token):
                    return
                # Checked before the silence bookkeeping: an exit spoken over the
                # reply is consumed by barge-in, so the turn legitimately
                # produced no text and must not be counted as a miss.
                if self._interrupted_with_exit():
                    return
                if self.stats.turns_completed > completed_before:
                    window.record_turn()
                    self.stats.conversation_turns += 1
                elif self._interrupted():
                    # The user spoke over the reply, so this capture heard
                    # speech: it is an interrupted turn, not a silent one.
                    # Counting it as silence spent the budget meant for an
                    # empty room and could close a live conversation.
                    pass
                elif self._speech_was_captured_but_stt_empty():
                    # Speech crossed the capture gate, but recognition returned
                    # no text. Keep the conversation open for a retry; this is
                    # not evidence that the user was silent. Requiring the
                    # measured flag (True, not merely "no report") keeps a
                    # capture source that cannot tell us speech was present on
                    # the bounded silence path instead of retrying forever.
                    # Count it against its own bound so a repeated transient
                    # (or an unrecognisable utterance) cannot loop indefinitely.
                    window.record_empty_transcript()
                    self._emit("listening", "speech was heard; ready to try again")
                elif self._last_transcript_was_wake_only():
                    if wake_re_prompts >= _MAX_WAKE_REPROMPTS:
                        wake_only = True
                        break
                    wake_re_prompts += 1
                    self._emit(
                        "conversation",
                        "wake phrase heard; listening for your request",
                    )
                    self._confirm_wake()
                    self._wait_for_capture_window()
                    if self._stop_requested() or self._pause_requested():
                        return
                else:
                    window.record_silence()
        finally:
            window.close()
            exit_hit = self._exit_hit
            self._exit_hit = False
            soft_stop = self._soft_stop
            self._soft_stop = False
            if disarmed:
                pass
            elif exit_hit and not soft_stop:
                self._emit("standby", "exit")
            elif wake_only:
                self._emit("standby", "wake phrase")
            elif not self._stop_hit and not soft_stop:
                self._emit("standby", window.reason() or "closed")

    def _last_transcript_was_wake_only(self) -> bool:
        """True when the last turn's transcript was only a wake phrase."""
        timing = getattr(self._manager, "last_turn_timing", None)
        if timing is None:
            return False
        return is_wake_phrase_only(str(getattr(timing, "transcript", "") or ""))

    def _speech_was_captured_but_stt_empty(self) -> bool:
        """True when capture measured speech but STT returned no text.

        ``capture_heard_speech`` is ``None`` for capture sources that expose no
        report (fakes, legacy sources); only a measured ``True`` is evidence
        that the user actually made a sound. Treating the unknown case as
        speech would let an unproductive conversation retry without ever
        spending its bounded silence budget.
        """
        timing = getattr(self._manager, "last_turn_timing", None)
        if timing is None:
            return False
        return (
            getattr(timing, "empty_reason", "") == "stt"
            and getattr(timing, "capture_heard_speech", None) is True
        )

    def _interrupted(self) -> bool:
        """True when the last turn's playback was cut short by the user."""
        timing = getattr(self._manager, "last_turn_timing", None)
        return timing is not None and bool(getattr(timing, "cancelled", False))

    def _interrupted_with_exit(self) -> bool:
        """True when the user ended the conversation by speaking over the reply.

        Barge-in deliberately owns its own matcher (the stop words), so its
        utterance never reaches the responder and never sets the exit channel.
        Without this check, "that's all" said while JARVIS was talking would
        cut the reply and then sit in the conversation waiting to be repeated.
        """
        if not self._interrupted():
            return False
        try:
            raw = self._interrupt_source()
            cleaned = strip_wake_prefix(raw)
            return is_conversation_exit(cleaned if cleaned else raw)
        except Exception:  # noqa: BLE001 - a broken probe is "not an exit"
            logger.debug("interrupt transcript probe failed", exc_info=True)
            return False

    def _interrupted_with_stop(self) -> bool:
        """True when the user left voice mode by speaking over the reply.

        Barge-in recognises its utterance with the existing stop matcher and
        discards the text, so a "stop" said mid-reply used to be classified as
        an ordinary interruption ("stop talking") and the session stayed armed.
        This consults the same transcript with the *same* classifier the
        responder channel uses (:func:`is_stop_command`), so both routes into
        voice mode's exit produce one behaviour.

        Callers must test the exit phrase first: "that's all" and "goodbye"
        also match the stop matcher, but they close the conversation rather
        than the session.
        """
        if not self._interrupted():
            return False
        try:
            return is_stop_command(self._interrupt_source())
        except Exception:  # noqa: BLE001 - a broken probe is "not a stop"
            logger.debug("interrupt transcript probe failed", exc_info=True)
            return False

    def _verdict(self, text: str, outcome: RecoveryOutcome) -> str:
        """What to report for a non-completed outcome.

        The supervisor returns *why* it stopped in ``text``; the session
        manager returns the underlying error. Prefer the supervisor's verdict
        (it knows about the threshold) and fall back to the last error rather
        than printing an empty message.
        """
        return (
            text or self._manager.snapshot().last_error or getattr(outcome, "value", "")
        )

    def _confirmation_phrase(self) -> str:
        """The acknowledgement to speak for this wake.

        A string is used verbatim, which is what keeps ``DEFAULT_CONFIRMATION``
        and every caller that passes ``confirm="Yes?"`` bit-for-bit unchanged.
        A picker offers ``next_phrase()`` and supplies variety instead.
        """
        next_phrase = getattr(self._confirm, "next_phrase", None)
        if callable(next_phrase):
            try:
                return str(next_phrase() or "")
            except Exception:  # noqa: BLE001 - a broken picker must not block a wake
                logger.debug("acknowledgement picker failed", exc_info=True)
                return DEFAULT_CONFIRMATION
        if isinstance(self._confirm, str):
            return self._confirm
        return DEFAULT_CONFIRMATION

    def _confirm_wake(self) -> None:
        phrase = self._confirmation_phrase()
        if not phrase:
            return
        tts = self._manager.tts
        # Each acknowledgement is a fixed phrase, so ask for the cached path
        # when the shim offers one (~0.53 s saved per wake on this host). The
        # cache holds every variant independently, so variety costs nothing
        # after the first use of each phrase. A shim that only implements
        # ``speak`` is still fine: this is an optimisation, not a requirement.
        speak = getattr(tts, "speak_fixed", None) or getattr(tts, "speak", None)
        if not callable(speak):
            return
        try:
            speak(phrase)
        except Exception as exc:  # noqa: BLE001 - confirmation is optional
            # A dead speaker must not cost the user their turn: continue to
            # capture and surface the failure in the reply path instead.
            self._emit("warning", f"confirmation failed: {exc}")

    def _wait_for_capture_window(self) -> Optional[bool]:
        """Wait for the half-duplex tail to clear. Returns False on timeout.

        Delegates to the interlock itself, so this waits on *observed* state
        (a lock plus a real elapsed interval) and never on a guessed delay. If
        the bound expires we still let the turn proceed: it will fail with the
        interlock's own explicit error, which is truthful, instead of us
        skipping the safety check.
        """
        wait = getattr(self._manager.tts, "wait_until_capturable", None)
        if not callable(wait):
            return None
        if not wait():
            self._emit(
                "warning",
                "playback tail did not clear before capture; the turn may be refused",
            )
            return False
        return True

    def _classify_outcome(self, outcome: RecoveryOutcome, text: str) -> None:
        if outcome in (RecoveryOutcome.COMPLETED, RecoveryOutcome.RETRIED_OK):
            if not text:
                # An empty reply is one of four things: the user spoke over the
                # reply (barge-in consumed it, so the turn legitimately has no
                # text), a conversation exit, a session stop, or no speech at
                # all. Reporting an interruption as "no speech detected" is how
                # a deliberate "that's all" used to look like a failed capture.
                if self._interrupted():
                    # Exit first: the stop vocabulary also contains "that's
                    # all" and "goodbye", which must close the window rather
                    # than end voice mode.
                    if self._interrupted_with_exit():
                        self.stats.exit_commands += 1
                        self._exit_hit = True
                        self._last_stop_classification = "exit"
                        self._emit("exit", "conversation ended over the reply")
                        return
                    # A barge-in "stop" is the same session-ending command as
                    # "Hey Jarvis, stop": it just arrives through the playback
                    # matcher instead of the responder. Same channel, same
                    # disarm path -- not a second stop system.
                    if self._interrupted_with_stop():
                        self.stats.stop_commands += 1
                        self._last_stop_classification = "stop"
                        if self._stop_ends_session:
                            self._stop_hit = True
                            self._emit(
                                "stop", "stop word recognised over the reply"
                            )
                        else:
                            self._soft_stop = True
                            self._exit_hit = True
                            self._emit(
                                "stop",
                                "stop word recognised over the reply; "
                                "returning to wake standby",
                            )
                        return
                    self._emit("interrupted", "playback interrupted")
                    return
                # Exit before stop: "that's all" must not be mistaken for a
                # session-ending stop. The responder wrapper reports each on its
                # own channel, so only one of them can be set.
                if self._exit_word_source:
                    self._exit_word_source.clear()
                    self.stats.exit_commands += 1
                    # Closing the *window*, not the session: the token stays
                    # live so the loop goes back to wake standby. Deliberately
                    # does not set ``_stop_hit``.
                    self._exit_hit = True
                    self._last_stop_classification = "exit"
                    self._emit("exit", "conversation ended")
                    return
                if self._stop_word_source:
                    self._stop_word_source.clear()
                    self.stats.stop_commands += 1
                    self._last_stop_classification = "stop"
                    if self._stop_ends_session:
                        # A stop command is a session-level decision, not a
                        # per-turn one: record it so ``_should_continue`` ends
                        # the loop instead of listening again for a user who
                        # just said they were done.
                        self._stop_hit = True
                        self._emit("stop", "stop word recognised")
                    else:
                        # Always-ready mode: end the conversation and return
                        # to wake standby; wake listening stays on.
                        self._soft_stop = True
                        self._exit_hit = True
                        self._emit(
                            "stop",
                            "stop word recognised; returning to wake standby",
                        )
                    return
                self.stats.empty_transcripts += 1
                timing = getattr(self._manager, "last_turn_timing", None)
                empty_reason = getattr(timing, "empty_reason", "") if timing else ""
                if self._last_transcript_was_wake_only():
                    # The capture held the wake phrase and nothing else. No
                    # question was asked, so nothing is sent to the model.
                    self._last_stop_classification = "wake_phrase"
                    self._emit("empty", "only the wake phrase was heard")
                elif empty_reason == "capture":
                    self.stats.empty_captures += 1
                    self._emit("empty", "no speech detected")
                elif empty_reason == "stt":
                    self.stats.empty_transcriptions += 1
                    self._emit("empty", "transcription returned nothing")
                else:
                    # A manager that exposes no timing cannot distinguish the
                    # two; report the historical message rather than guessing.
                    self._emit("empty", "no speech detected")
                return
            self.stats.turns_completed += 1
            self.stats.last_reply = text
            self.stats.last_error = ""
            return

        error = self._verdict(text, outcome)
        self.stats.failures += 1
        timing = getattr(self._manager, "last_turn_timing", None)
        stage = getattr(timing, "error_stage", "") if timing else ""
        if stage == "audio":
            self.stats.capture_failures += 1
        elif stage == "stt":
            self.stats.stt_failures += 1
        elif stage == "tts":
            self.stats.tts_failures += 1
        if error:
            self.stats.last_error = error
        self._emit("failed", error or outcome.value)


#: Engine names that keep audio and text on this machine.
_LOCAL_ENGINE_NAMES = frozenset({"ollama", "llamacpp", "llama.cpp", "mlx", "vllm"})

#: One background asyncio loop for streaming replies, shared across turns.
#:
#: Creating an :class:`AsyncLoopRunner` per turn also rebuilt the engine's async
#: HTTP client each time (clients are cached per loop), so every reply paid a
#: fresh connection setup. Reusing the loop keeps the pooled connection warm.
_STREAM_LOOP: Optional[Any] = None
_STREAM_LOOP_LOCK = threading.Lock()


def _stream_loop() -> Any:
    """Return the shared loop, starting it on first use."""
    from openjarvis.engine._async_loop import AsyncLoopRunner

    global _STREAM_LOOP
    with _STREAM_LOOP_LOCK:
        loop = _STREAM_LOOP
        if loop is None or loop.is_closed:
            loop = AsyncLoopRunner(name="openjarvis-voice-stream")
            _STREAM_LOOP = loop
        return loop


def _is_local_engine_name(name: str) -> bool:
    """True when *name* denotes an engine that runs on this machine.

    One rule for both the per-turn check and the up-front wiring check: a
    substring match is used because engines are registered under qualified
    names (``ollama-local``) in some configurations.
    """
    lowered = (name or "").lower()
    return lowered in _LOCAL_ENGINE_NAMES or any(
        local in lowered for local in _LOCAL_ENGINE_NAMES
    )


@dataclass(frozen=True, slots=True)
class LlmStageMetrics:
    """Privacy-safe LLM latency marks for one generated reply.

    ``prompt_tokens`` is an estimate from the exact messages sent (the string
    stream does not expose Ollama's KV-cache-aware ``prompt_eval_count``);
    ``ttft_ms`` is monotonic time from the request start to the first token on
    the streaming path, or the full generation wait on the non-streaming
    fallback where no token is observable earlier. Numbers only, never text.
    """

    prompt_tokens: int = 0
    ttft_ms: float = 0.0


class LocalResponder:
    """Turns a transcript into a reply with a **local** engine only.

    ``get_engine`` can resolve a cloud provider from configuration. Sending a
    voice command there would contradict the promise that this pipeline is
    local, so a non-local engine is refused rather than silently used.
    """

    #: Engine names that keep audio and text on this machine.
    LOCAL_ENGINES = _LOCAL_ENGINE_NAMES

    def __init__(
        self,
        *,
        engine: Any,
        model: str,
        engine_name: str = "",
        system_prompt: str = "",
        temperature: float = 0.3,
        max_tokens: int = 512,
        history_turns: int = 0,
        spoken_budget_chars: int = DEFAULT_SPOKEN_BUDGET,
        search: Any = False,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._engine = engine
        #: Monotonic clock for LLM latency marks; injectable for tests.
        self._now: Callable[[], float] = clock if clock is not None else time.monotonic
        self._model = model
        self._engine_name = engine_name or type(engine).__name__.lower()
        self._system_prompt = system_prompt or (
            "You are JARVIS, a concise, natural local voice assistant. Your "
            "replies are spoken aloud, so answer in one to three short spoken "
            "sentences in plain text: no markdown, lists, code blocks, or "
            "logs. Use the earlier conversation to resolve follow-ups "
            "naturally instead of asking the user to repeat what they already "
            "said. Vary your acknowledgements; do not sound scripted. If you "
            "do not understand the request or it is unclear, say so plainly "
            "and ask a short clarifying question instead of guessing. Never "
            "claim that an action succeeded unless a tool result confirms it; "
            "say what you actually did. Explain in more detail only when the "
            "user asks for it or the situation clearly needs it."
        )
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._history_turns = max(0, int(history_turns))
        self._spoken_budget = spoken_budget_chars
        self._history: list[Any] = []
        # Mission 9a: per-turn privacy-safe LLM latency marks.
        self._generation_lock = threading.Lock()
        self._generation_metrics = LlmStageMetrics()
        # Web search is opt-in: a voice assistant that silently sends every
        # question to a search API is a privacy problem, not a feature. Pass a
        # ``WebLookup`` to inject one (tests, alternate engines).
        if isinstance(search, WebLookup):
            self._search = True
            self._lookup: Optional[WebLookup] = search
        else:
            self._search = bool(search)
            self._lookup = WebLookup() if self._search else None

    def _assert_local(self) -> None:
        if _is_local_engine_name(self._engine_name):
            return
        raise RuntimeError(
            "refusing to send voice input to a non-local engine "
            f"{self._engine_name!r}; "
            "configure a local engine (e.g. ollama) for voice mode"
        )

    # -- latency metrics (numbers only) -----------------------------------

    def reset_metrics(self) -> None:
        """Forget the previous turn's LLM latency marks."""
        with self._generation_lock:
            self._generation_metrics = LlmStageMetrics()

    @property
    def last_generation_metrics(self) -> LlmStageMetrics:
        """Prompt-token estimate and TTFT of the most recent generation."""
        with self._generation_lock:
            return self._generation_metrics

    def _update_generation_metrics(
        self,
        *,
        prompt_tokens: Optional[int] = None,
        ttft_ms: Optional[float] = None,
    ) -> None:
        with self._generation_lock:
            metrics = self._generation_metrics
            self._generation_metrics = LlmStageMetrics(
                prompt_tokens=(
                    metrics.prompt_tokens
                    if prompt_tokens is None
                    else max(0, int(prompt_tokens))
                ),
                ttft_ms=(
                    metrics.ttft_ms
                    if ttft_ms is None
                    else max(0.0, float(ttft_ms))
                ),
            )

    @staticmethod
    def _prompt_token_estimate(messages: list[Any]) -> int:
        """Estimate prompt tokens from the exact messages sent (no text kept)."""
        try:
            from openjarvis.engine._base import estimate_prompt_tokens

            return max(0, int(estimate_prompt_tokens(messages)))
        except Exception:  # noqa: BLE001 - measurement never breaks a turn
            return 0

    def __call__(self, text: str) -> str:
        self._assert_local()

        handled = self._try_action(text)
        if handled is not None:
            self._remember(text, handled)
            return handled

        grounded = self._grounded_text(text)
        messages = self._build_messages(grounded)
        self.reset_metrics()
        self._update_generation_metrics(
            prompt_tokens=self._prompt_token_estimate(messages)
        )
        # Non-streaming engines deliver the whole reply at once, so there is no
        # earlier token to time: the full generation wait is the TTFT proxy.
        started = self._now()
        result = self._engine.generate(
            messages,
            model=self._model,
            temperature=self._temperature,
            max_tokens=self._max_tokens,
        )
        self._update_generation_metrics(
            ttft_ms=(self._now() - started) * 1000.0
        )
        reply = _extract_reply(result)

        self._remember(text, reply)
        return reply

    def _try_action(self, text: str) -> Optional[str]:
        """Handle a structured local request without the language model.

        Voice mode is one engine call with no tool loop. A ReAct loop on this
        hardware costs 66-98 s, and the spoken answer would be whatever the
        model *claims* rather than what the store actually holds. "Remind me
        to call the plumber at six" has a fixed shape and a local tool that
        either created the row or did not, so handling it here makes the
        action instant and the confirmation true.

        Anything unrecognised returns ``None`` and is answered by the model
        exactly as before -- this must never swallow an ordinary question such
        as "remind me what you said about the budget".
        """
        from openjarvis.speech._app_intent import launch_open_request

        opened = launch_open_request(text)
        if opened is not None:
            ok, spoken = opened
            if ok:
                logger.info("handled a spoken app launch locally")
            else:
                logger.info("app launch fast path declined")
            return spoken

        from openjarvis.speech._vision_intent import parse_screen_question

        screen_question = parse_screen_question(text)
        if screen_question is not None:
            return self._answer_screen_question(screen_question)

        from openjarvis.speech._reminder_intent import parse_reminder_request
        from openjarvis.tools.reminder_tools import resolve_when

        parsed = parse_reminder_request(text)
        if parsed is not None:
            what, when = parsed

            # Resolve once and store the absolute instant, so the spoken
            # confirmation and the stored row can never disagree.
            try:
                instant, note = resolve_when(when)
            except ValueError:
                instant = None
            if instant is not None:
                try:
                    from openjarvis.tools.reminder_tools import ReminderCreateTool

                    result = ReminderCreateTool().execute(
                        text=what, when=instant.isoformat(timespec="seconds")
                    )
                except Exception as exc:  # noqa: BLE001 - never strand a voice turn
                    logger.warning("reminder fast path failed: %s", type(exc).__name__)
                    return None
                if not result.success:
                    # Never log the reminder text or tool detail: it is user speech.
                    logger.info("reminder fast path declined")
                    return None

                logger.info("handled a spoken reminder locally")
                return f"Okay. I'll remind you to {what} {_spoken_when(instant, note)}."

        from openjarvis.speech._reminder_intent import parse_alarm_request

        alarm_request = parse_alarm_request(text)
        if alarm_request is not None:
            when_text, label, daily = alarm_request
            try:
                from openjarvis.tools.alarm_tools import AlarmCreateTool

                alarm_result = AlarmCreateTool().execute(
                    time=when_text, label=label, daily=daily
                )
            except Exception as exc:  # noqa: BLE001 - never strand a voice turn
                logger.warning("alarm fast path failed: %s", type(exc).__name__)
                return None
            if not alarm_result.success:
                logger.info("alarm fast path declined")
                return None
            logger.info("handled a spoken alarm locally")
            if daily:
                return f"Okay. Daily alarm set for {when_text}."
            scheduled_at = (alarm_result.metadata or {}).get("scheduled_at")
            try:
                from datetime import datetime as _dt

                alarm_instant = _dt.fromisoformat(str(scheduled_at))
            except (TypeError, ValueError):
                return f"Okay. Alarm set for {when_text}."
            return f"Okay. Alarm set {_spoken_when(alarm_instant)}."

        return None

    def _answer_screen_question(self, question: str) -> str:
        """Answer an explicit screen question through the local vision path."""
        engine_key = self._engine_name
        try:
            from openjarvis.orchestration.capabilities import unwrap_engine

            base = unwrap_engine(self._engine)
            engine_key = (
                getattr(base, "engine_id", "")
                or type(base).__name__.replace("Engine", "").lower()
                or engine_key
            )
        except Exception:  # noqa: BLE001 - fall back to the configured name
            pass
        engine_key = str(engine_key or "").strip().lower()
        if "ollama" in engine_key:
            engine_key = "ollama"
        if engine_key != "ollama":
            return "Screen vision needs the local Ollama engine, so I can't look at the screen right now."

        try:
            from openjarvis.vision.service import VisionService

            service = VisionService(self._engine, engine_key)
            result = service.analyze(
                question=(
                    question
                    + " Answer in one or two short spoken sentences, plain text."
                ),
                source="screen",
                include_ocr=True,
                remember=False,
                temperature=0.2,
                max_tokens=320,
                max_width=1280,
                max_height=720,
            )
        except Exception as exc:  # noqa: BLE001 - never strand a voice turn
            logger.warning(
                "screen vision fast path failed: %s", type(exc).__name__
            )
            return "I couldn't analyze the screen right now."

        answer = " ".join(str(getattr(result, "answer", "") or "").split())
        if not answer:
            return "I couldn't make out anything on the screen."
        if len(answer) > 600:
            cut = answer[:600]
            last_stop = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
            answer = cut[: last_stop + 1] if last_stop > 120 else cut.rstrip() + "…"
        logger.info("handled a spoken screen question locally")
        return answer

    # -- streaming -------------------------------------------------------

    @property
    def supports_streaming(self) -> bool:
        """True when the engine exposes the async streaming API."""
        return callable(getattr(self._engine, "stream", None))

    def _build_messages(self, text: str) -> list[Any]:
        from openjarvis.core.types import Message, Role

        messages: list[Any] = [Message(role=Role.SYSTEM, content=self._system_prompt)]
        messages.extend(self._history)
        messages.append(Message(role=Role.USER, content=text))
        return messages

    def _grounded_text(self, text: str) -> str:
        """Return *text*, or a search-backed question when one is needed.

        A single search plus one short generation beats the ReAct agent for a
        spoken question (measured 66-98 s there). The rule lives in
        :mod:`openjarvis.speech._web_lookup` so it can be tested without a
        network, and it stays off unless searching is enabled.
        """
        if not self._search:
            return text
        from openjarvis.speech._web_lookup import should_search, summarize_prompt

        decision = should_search(text)
        if not decision:
            return text

        results = self._lookup.fetch(text)
        if not results:
            # Offline or empty: answer from the model's own knowledge rather
            # than failing the turn.
            logger.info("search wanted (%s) but returned nothing", decision.reason)
            return text

        # The question is user speech: log only the decision reason.
        logger.info("answering from web results (%s)", decision.reason)
        return summarize_prompt(text, results)

    def _remember(self, user_text: str, reply: str) -> None:
        if not self._history_turns:
            return
        # An empty exchange is not context: an engine that returned nothing (or
        # a turn that produced no speech) would otherwise leave a blank
        # assistant message in the next prompt, which the model can read as
        # "say nothing" and which wastes the bounded history window.
        if not _clean_for_history(user_text):
            return
        from openjarvis.core.types import Message, Role

        self._history.append(
            Message(role=Role.USER, content=_clean_for_history(user_text))
        )
        answered = _clean_for_history(reply)
        if answered:
            self._history.append(Message(role=Role.ASSISTANT, content=answered))
        keep = self._history_turns * 2
        if len(self._history) > keep:
            self._history = self._history[-keep:]

    def clear_history(self) -> None:
        """Drop the in-memory conversation history.

        Called at the start of every session by the loop, so two sessions in one
        process cannot see each other's turns. Only cleaned transcript strings
        are ever held, and only for ``history_turns`` turns; no audio is kept.
        """
        self._history = []

    def iter_tokens(self, text: str) -> Iterator[str]:
        """Yield reply tokens synchronously as the engine produces them.

        The engine API is async and this module is a blocking voice loop, so the
        coroutine runs on a background loop (:class:`AsyncLoopRunner`) and the
        tokens come back over a queue.

        The queue is unbounded on purpose. A *bounded* queue would mean a
        blocking ``put`` inside a coroutine, which blocks the event-loop thread
        whenever the consumer stops reading -- a deadlock, not backpressure.
        Buffering is not a real risk here because generation is already capped
        by ``max_tokens`` (a few hundred tokens at most).

        This does **not** record the turn in history. It is a generator: a
        caller that stops consuming (the reply budget, a stop word) closes it
        early and skips any trailing statement, so recording here silently lost
        the turn. :meth:`stream_into` records exactly once in its ``finally``.
        """
        self._assert_local()
        grounded = self._grounded_text(text)
        messages = self._build_messages(grounded)
        self.reset_metrics()
        self._update_generation_metrics(
            prompt_tokens=self._prompt_token_estimate(messages)
        )

        loop = _stream_loop()
        tokens: "queue.SimpleQueue[Any]" = queue.SimpleQueue()
        end = object()
        cancelled = threading.Event()

        async def produce() -> None:
            stream = self._engine.stream(
                messages,
                model=self._model,
                temperature=self._temperature,
                max_tokens=self._max_tokens,
            )
            try:
                async for token in stream:
                    if cancelled.is_set():
                        return
                    if token:
                        tokens.put(token)
            except Exception as exc:  # noqa: BLE001 - re-raised to the consumer
                tokens.put(exc)
            finally:
                # Close the engine's async generator explicitly. Relying on
                # garbage collection leaves an un-awaited ``athrow`` task on
                # the loop, which surfaces as "Task was destroyed but it is
                # pending!" and can hold the HTTP response open after a stop.
                close = getattr(stream, "aclose", None)
                if callable(close):
                    try:
                        await close()
                    except Exception:  # noqa: BLE001 - cleanup is best effort
                        logger.debug("closing the reply stream failed", exc_info=True)
                tokens.put(end)

        request_started = self._now()
        future = loop.submit(produce())
        first_token_seen = False
        try:
            while True:
                item = tokens.get()
                if item is end:
                    break
                if isinstance(item, BaseException):
                    raise item
                if not first_token_seen:
                    first_token_seen = True
                    self._update_generation_metrics(
                        ttft_ms=(self._now() - request_started) * 1000.0
                    )
                yield item
        finally:
            # Stop the producer from generating into a queue nobody drains.
            # The loop itself is shared, so it stays up for the next turn.
            cancelled.set()
            try:
                if not future.done():
                    future.cancel()
                # Wait briefly for cancellation to unwind ``produce`` so the
                # engine stream is closed before we return (not after a later
                # GC pass).
                future.result(timeout=0.5)
            except Exception:  # noqa: BLE001 - best effort
                pass

    def reply(self, text: str) -> str:
        """Generate a whole reply without streaming (fallback path)."""
        return self(text)

    def stream_into(self, text: str, *, on_chunks: Callable[[list[str]], None]) -> str:
        """Generate and speak incrementally; return the full reply.

        ``on_chunks`` receives batches of finished sentences *as they are
        produced*, so the first batch is spoken while the rest is still being
        generated. Batching matters for the caller's audio interlock: it opens
        the microphone window once for the whole reply rather than once per
        sentence.

        Falls back to :meth:`__call__` when the engine cannot stream, so the
        caller needs a single code path.

        When the accumulated reply would exceed ``spoken_budget_chars`` the
        stream stops at the current sentence boundary. It does *not* truncate
        mid-word: a reply that ends on a full stop sounds finished, while a cut
        word sounds broken. Synthesis cost is linear in length, so this
        bounds the worst-case speaking time for a chatty model.

        The turn is recorded in history exactly once, in a ``finally``. That
        placement is deliberate: this loop breaks early when the budget is
        reached and can be abandoned by a stop word, and a recording step after
        the loop simply never ran on those paths -- so the user's question
        silently vanished from context on exactly the chatty answers most likely
        to matter. History also stores what was actually *spoken* (``said``), not
        what the model produced, so the next turn is not told about text the
        user never heard.
        """
        if not self.supports_streaming:
            reply = self(text)
            if reply:
                spoken = ReplyBudget(self._spoken_budget).fit(reply)
                on_chunks([spoken] if spoken else [reply])
                return spoken or reply
            return reply

        # A structured local action has nothing to stream: it either happened
        # or it did not, and the confirmation is one sentence. Speak it whole
        # rather than paying for a token-by-token generation.
        handled = self._try_action(text)
        if handled is not None:
            on_chunks([handled])
            self._remember(text, handled)
            return handled

        stream = SentenceStream()
        budget = ReplyBudget(self._spoken_budget)
        # What was actually handed to the speaker. ``stream.spoken`` cannot be
        # used for the return value: ``feed`` may emit several sentences at once
        # and the budget can refuse some of them, and history must record what
        # the user heard, not what the model produced.
        said: list[str] = []
        # Everything generated, for the case where nothing could be spoken.
        generated: list[str] = []

        def speak(chunks: list[str]) -> None:
            if not chunks:
                return
            on_chunks(chunks)
            said.extend(chunks)

        try:
            for token in self.iter_tokens(text):
                generated.append(token)
                ready = stream.feed(token)
                if not ready:
                    continue
                speak(budget.accept(ready))
                if budget.exhausted:
                    logger.debug(
                        "spoken budget reached after %d chars; ending the reply",
                        sum(len(c) for c in said),
                    )
                    break
            else:
                # Only reached when the stream finished on its own.
                speak(budget.accept(stream.finish()))
        except Exception:
            # Anything already buffered is still worth saying: a partial answer
            # beats silence after the user has waited for it. The exception is
            # re-raised so the session records the failure honestly.
            try:
                speak(budget.accept(stream.finish()))
            except Exception:  # noqa: BLE001 - do not mask the original
                logger.debug("flushing the partial reply failed", exc_info=True)
            raise
        finally:
            spoken = "".join(said).strip()
            self._remember(text, spoken or "".join(generated).strip())
        return spoken


#: Wall-clock ceiling for the one-token local-engine warm-up. Loading a
#: multi-gigabyte model can take many seconds; a missing or wedged server must
#: not leave the warm-up thread waiting forever.
_LLM_WARMUP_TIMEOUT_SECONDS = 120.0
#: One trivial user turn, one token. The request exists to make the local
#: engine load the configured model; the output is discarded unread and is
#: never added to conversation history or memory.
_LLM_WARMUP_PROMPT = "hi"
_LLM_WARMUP_MAX_TOKENS = 1


class StartupWarmupTracker:
    """Thread-safe progress for the one-time startup warm-up.

    The builder warms TTS, STT and the local model once in a background thread
    while the process is still initializing. The always-ready runtime waits on
    this tracker before its startup greeting so the greeting is the first real
    synthesis on a warm Kokoro pipeline and the status never claims READY while
    the model load is still in flight. If the thread fails or is never started
    (a host that builds components itself), :meth:`snapshot` still reports what
    was measured; waiting is bounded by the caller's timeout.
    """

    STAGES = ("tts", "stt", "llm")

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._started_at = self._clock()
        self._completed_at: Optional[float] = None
        self._stages: dict[str, dict[str, Any]] = {}
        self._stage_durations_ms: dict[str, float] = {}

    def record(self, stage: str, status: str, elapsed_ms: float) -> None:
        value = max(0.0, float(elapsed_ms))
        with self._lock:
            self._stages[stage] = {
                "status": str(status),
                "elapsed_ms": round(value, 1),
            }
            self._stage_durations_ms[stage] = value

    def mark_complete(self) -> None:
        with self._lock:
            if self._completed_at is None:
                self._completed_at = self._clock()
        self._done.set()

    def wait(self, timeout: Optional[float] = None) -> bool:
        return self._done.wait(timeout)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            end = self._completed_at if self._completed_at is not None else self._clock()
            total_ms = max(0.0, (end - self._started_at) * 1000.0)
            return {
                "done": self._completed_at is not None,
                "total_ms": round(total_ms, 1),
                "wall_ms": round(max(0.0, (self._clock() - self._started_at) * 1000.0), 1),
                "stages": {
                    key: dict(value) for key, value in self._stages.items()
                },
            }


def _warm_local_engine(
    engine: Any,
    engine_name: str,
    model: str,
    *,
    timeout: float = _LLM_WARMUP_TIMEOUT_SECONDS,
) -> tuple[str, float]:
    """Load the configured local model with a bounded one-token request.

    The first real question otherwise pays the model load (measured ~11.8 s for
    ``qwen3.5:4b`` on this host) after the user has already spoken. This runs
    on the existing startup warm-up thread so the cost moves to session start;
    it does not remove it. Returns ``(status, elapsed_ms)`` where *status* is
    ``completed``, ``failed``, ``timeout`` or ``skipped``. Cloud and non-local
    engines are never contacted. Never raises, never records history or memory,
    and never returns the generated text.
    """
    if getattr(engine, "is_cloud", False) or not _is_local_engine_name(engine_name):
        return "skipped", 0.0
    generate = getattr(engine, "generate", None)
    if not callable(generate):
        return "skipped", 0.0

    from openjarvis.core.types import Message, Role

    messages = [Message(role=Role.USER, content=_LLM_WARMUP_PROMPT)]
    outcome: dict[str, Any] = {}
    started = time.monotonic()

    def _run() -> None:
        try:
            # Same synchronous entry point the non-streaming responder uses.
            # The result is deliberately dropped: it is not a reply to anyone.
            generate(
                messages,
                model=model,
                temperature=0.0,
                max_tokens=_LLM_WARMUP_MAX_TOKENS,
            )
            outcome["status"] = "completed"
        except Exception as exc:  # noqa: BLE001 - warm-up must never be fatal
            outcome["status"] = "failed"
            # Only the type name: an engine error message can carry host or
            # request detail that does not belong in a log.
            outcome["error"] = type(exc).__name__

    worker = threading.Thread(target=_run, name="llm-warm", daemon=True)
    worker.start()
    worker.join(max(0.0, float(timeout)))
    elapsed_ms = (time.monotonic() - started) * 1000.0
    if worker.is_alive():
        # The daemon worker may finish later; startup must not wait for it.
        return "timeout", elapsed_ms
    status = str(outcome.get("status", "failed"))
    if status != "completed":
        logger.debug(
            "local LLM warm-up did not complete (%s)",
            outcome.get("error", status),
        )
    return status, elapsed_ms


def build_assistant_loop(
    *,
    config: Any = None,
    device: Optional[int] = None,
    threshold: float = 0.4,
    model: Optional[str] = None,
    confirm: Any = None,
    stop_requested: Optional[Callable[[], bool]] = None,
    pause_requested: Optional[Callable[[], bool]] = None,
    on_event: Optional[Callable[[str, str], None]] = None,
    conversation: Optional[ConversationWindow] = None,
    history_turns: int = 6,
    output_device: Optional[str] = None,
    stop_ends_session: bool = True,
    telemetry: Optional[Any] = None,
    defer_warmup: bool = False,
) -> AssistantLoop:
    """Assemble the real components from configuration.

    Kept in the speech package (not the CLI) so the CLI stays a thin shell and
    the wiring is testable. All imports are local: importing this module must
    not pull numpy/torch into unrelated commands.

    ``confirm`` defaults to :class:`AcknowledgementPicker`, so the product
    varies its greeting. Pass a string to pin it (``"Yes?"`` is what
    :class:`AssistantLoop` itself defaults to, which keeps direct construction
    backward-compatible).

    ``conversation`` defaults to an enabled :class:`ConversationWindow`; pass a
    window built with ``ConversationLimits(max_turns=0)`` to get the old
    one-turn-per-wake behaviour back.

    ``threshold`` defaults to the detector's runtime default
    (:data:`openjarvis.speech._openwakeword.DEFAULT_WAKE_THRESHOLD`, 0.55) so
    both "Jarvis" and "Hey Jarvis" are accepted with the same margin.
    """
    from openjarvis.core.config import load_config
    from openjarvis.engine import get_engine
    from openjarvis.speech._audio_device import AudioDeviceManager, microphone_guard
    from openjarvis.speech._discovery import get_speech_backend
    from openjarvis.speech._openwakeword import OpenWakeWordDetector
    from openjarvis.speech._tts_discovery import (
        TTS_BACKEND_ORDER,
        get_tts_backend,
        voice_preferences,
    )
    from openjarvis.speech._voice_diagnostics import blocked_reason, install_command
    from openjarvis.speech._voice_pipeline import (
        GuardedMicrophoneCapture,
        HalfDuplexController,
        VoicePipelineStt,
        VoicePipelineTts,
    )
    from openjarvis.speech._voice_session import VoiceSessionConfig
    from openjarvis.speech._wake_listener import WakeListener

    cfg = config if config is not None else load_config()

    # 1) Local engine, refused early if the config points at a cloud provider.
    resolved = get_engine(cfg, None)
    if resolved is None:
        raise RuntimeError("no inference engine available for voice mode")
    engine_name, engine = resolved

    # Refuse a cloud engine *before* the microphone opens. LocalResponder
    # already refuses on every turn, but reaching that point means the user
    # hears three "turn failed" replies and the session disarms. Failing at
    # startup with the reason is the honest version of the same rule; it does
    # not widen what may leave the machine.
    if getattr(engine, "is_cloud", False) and not _is_local_engine_name(engine_name):
        raise RuntimeError(
            f"voice mode needs a local engine, but {engine_name!r} is a cloud "
            "provider; start your local engine (e.g. `ollama serve`) and retry"
        )

    model = model or _select_model(cfg, engine, engine_name)

    # Refuse to start a voice session on a host that cannot hear. Deliberately
    # placed after engine resolution: "no local engine" and "this is a cloud
    # engine" are more specific failures and must keep their own messages.
    #
    # Limited to the three *local* stages: a configured cloud TTS is resolved
    # below and is the user's choice, so it is not pre-judged here. Raising
    # beats the previous behaviour, where the session armed, the wake word never
    # fired, and nothing said why.
    blocked = blocked_reason(required=("wake", "capture", "stt"))
    if blocked:
        raise RuntimeError(f"{blocked}. To enable voice: {install_command()}")

    deferred = bool(defer_warmup)
    device_manager = AudioDeviceManager(device=device)

    def _listener_stream_opened() -> None:
        if on_event is not None:
            try:
                on_event("listening_ready", "microphone open")
            except Exception:  # noqa: BLE001 - reporting never blocks listening
                logger.debug("listener event handler failed", exc_info=True)

    detector = OpenWakeWordDetector(threshold=threshold)
    listener = WakeListener(
        detector,
        device_manager=device_manager,
        device=device,
        on_stream_open=_listener_stream_opened if deferred else None,
    )
    if deferred:
        # Detector load is CPU-local and expensive (~7 s here). Start it while
        # the engine/STT/TTS components are being resolved; run() waits on the
        # same idempotent prepare() lock before opening the microphone.
        def _preload_detector() -> None:
            try:
                listener.prepare()
            except Exception:  # noqa: BLE001 - run() reports the real failure
                logger.debug("wake detector preload failed", exc_info=True)

        threading.Thread(
            target=_preload_detector,
            name="wake-detector-warm",
            daemon=True,
        ).start()

    # 2) STT/TTS. ``get_tts_backend`` already falls through the local-first
    #    order; the extra list is only used when synthesis itself fails.
    stt_backend = get_speech_backend(cfg)
    if stt_backend is None:
        raise RuntimeError("no speech-to-text backend available")

    want_backend, voice_id, speed = voice_preferences(cfg)
    tts_backend = get_tts_backend(want_backend, attempted=set())
    if tts_backend is None:
        raise RuntimeError("no text-to-speech backend available")

    fallbacks = [
        backend
        for key in TTS_BACKEND_ORDER
        if key != getattr(tts_backend, "backend_id", "")
        for backend in (get_tts_backend(key, attempted=set()),)
        if backend is not None and backend is not tts_backend
    ]

    # Warm the speech pipeline while the user is still being greeted and the
    # listener waits for the wake word. Kokoro's first utterance otherwise pays
    # a multi-second pipeline/G2P load *after* "Hey Jarvis", which reads as a
    # freeze. This runs off the critical path and never raises: a warm-up
    # failure is reported by the real synthesis call instead.
    warmup = StartupWarmupTracker()
    warmup_lock = threading.Lock()

    def _record_warmup(stage: str, status: str, elapsed_ms: float) -> None:
        """Persist one warm-up's duration and outcome (numbers/tokens only)."""
        with warmup_lock:
            warmup.record(stage, status, elapsed_ms)
            if telemetry is None:
                return
            try:
                telemetry.record(
                    "warmup",
                    warmup_stage=stage,
                    warmup_status=status,
                    warmup_ms=round(max(0.0, elapsed_ms), 1),
                )
            except Exception:  # noqa: BLE001 - diagnostics never break startup
                logger.debug("warm-up telemetry write failed", exc_info=True)

    def _warm_speech() -> None:
        try:
            _warm_speech_inner()
        finally:
            warmup.mark_complete()

    def _warm_tts() -> None:
        started = time.monotonic()
        try:
            warm = getattr(tts_backend, "warm", None)
            if callable(warm):
                worked = warm(voice_id)
                elapsed = (time.monotonic() - started) * 1000.0
                _record_warmup(
                    "tts", "skipped" if worked is False else "completed", elapsed
                )
            else:
                _record_warmup("tts", "skipped", 0.0)
        except Exception:  # noqa: BLE001 - warm-up is best effort
            logger.debug("TTS warm-up failed", exc_info=True)
            _record_warmup("tts", "failed", (time.monotonic() - started) * 1000.0)

    def _warm_stt() -> None:
        # The first transcription otherwise pays the Whisper model load *after*
        # the user has already spoken, which reads as a freeze on the very first
        # command. ``health()`` is the backend's own "can I transcribe?" probe
        # and loads the model lazily; it never raises, so a missing model is
        # reported by the real transcription instead.
        started = time.monotonic()
        try:
            ready = getattr(stt_backend, "health", None)
            if callable(ready):
                ok = ready()
                elapsed = (time.monotonic() - started) * 1000.0
                _record_warmup(
                    "stt", "failed" if ok is False else "completed", elapsed
                )
            else:
                _record_warmup("stt", "skipped", 0.0)
        except Exception:  # noqa: BLE001 - warm-up is best effort
            logger.debug("STT warm-up failed", exc_info=True)
            _record_warmup("stt", "failed", (time.monotonic() - started) * 1000.0)

    def _warm_llm() -> None:
        # The first answer otherwise pays the local engine's model load after
        # the user has already spoken. Bounded and local-only: a cloud engine
        # is never contacted and a missing server fails fast or times out.
        try:
            llm_status, llm_ms = _warm_local_engine(engine, engine_name, model)
        except Exception:  # noqa: BLE001 - warm-up is best effort
            logger.debug("LLM warm-up failed", exc_info=True)
            llm_status, llm_ms = "failed", 0.0
        _record_warmup("llm", llm_status, llm_ms)

    def _warm_speech_inner() -> None:
        # The three stages touch independent backends (Kokoro, Whisper, the
        # local engine), so run them concurrently. The coordinator still joins
        # every stage before mark_complete, preserving the one done event the
        # always-ready lifecycle waits on.
        workers = [
            threading.Thread(target=_warm_tts, name="speech-warm-tts", daemon=True),
            threading.Thread(target=_warm_stt, name="speech-warm-stt", daemon=True),
            threading.Thread(target=_warm_llm, name="speech-warm-llm", daemon=True),
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()

    threading.Thread(target=_warm_speech, name="speech-warm", daemon=True).start()

    if output_device is None:
        output_device = str(getattr(cfg.speech, "output_device", "") or "").strip() or None
    else:
        output_device = str(output_device).strip() or None
    half_duplex = HalfDuplexController()
    pipe_tts = VoicePipelineTts(
        tts_backend,
        half_duplex=half_duplex,
        voice_id=voice_id,
        speed=speed,
        fallback_backends=fallbacks,
        output_device=output_device,
    )

    # Barge-in: a second input path that is live only while TTS plays. It reuses
    # the same STT backend as the command path and the same stop matcher, and it
    # can do exactly one thing -- ask the shim to stop. It never reaches an agent
    # or a tool. ``spoken_text`` is read lazily so leaked speaker audio can be
    # recognised as JARVIS's own words.
    from openjarvis.speech._barge_in import BargeInMonitor

    # The *same* resolved device is used by barge-in, command capture and the
    # listener, so "record from the microphone that was validated" is true for
    # all three. The shared manager was created before STT/TTS resolution so
    # the detector preload can overlap it.
    barge_in = BargeInMonitor(
        VoicePipelineStt(
            stt_backend,
            language=cfg.speech.language or None,
            # Whisper's configured hotword ("Jarvis") does not help a
            # one-syllable stop spoken over playback; the live trials showed
            # it being merged into the echo ("Starbot"). Bias the short barge
            # decode toward the stop vocabulary instead. Offline probe with
            # small.en recovered "Stop"/"Stop, toxta" instead of echo only.
            hotwords="Stop, toxta",
        ),
        # Recent chunks, not just the current one: transcription finishes
        # after the chunk that was audible when the user spoke may have moved
        # on (or the stream may be between batches).
        spoken_text=lambda: pipe_tts.recent_text,
        device=device,
        device_manager=device_manager,
        silence_threshold=int(getattr(cfg.speech, "silence_threshold", 500)),
        diagnostics=telemetry,
    )
    pipe_tts.attach_barge_in(barge_in)

    # 3) Capture: silence-terminated so a command is a phrase, not 10 s.

    # Diagnostics are read-only facts resolved before the microphone opens:
    # a misselected input or unexpected STT/TTS backend should be visible
    # before the first wake, not deduced from a silent failure.
    def _diagnostics() -> dict[str, str]:
        try:
            info = device_manager.describe()
            index = info.index if info.index is not None else device
            index_label = index if index is not None else "default"
            mic = f"device {index_label}"
            if info.name:
                mic += f" ({info.name})"
            if not info.resolved and info.error:
                mic += f" [unavailable: {info.error}]"
        except Exception:  # noqa: BLE001 - diagnostics must never block startup
            mic = f"device {device}" if device is not None else "default input"
        stt_id = (
            getattr(stt_backend, "backend_id", "")
            or getattr(cfg.speech, "backend", "")
            or "stt"
        )
        stt_model = (
            getattr(cfg.speech, "model", "")
            or getattr(stt_backend, "model_size", "")
            or getattr(stt_backend, "_model_size", "")
        )
        language = getattr(cfg.speech, "language", "") or "auto"
        beam = getattr(
            stt_backend,
            "beam_size",
            getattr(cfg.speech, "beam_size", 1),
        )
        tts_id = getattr(tts_backend, "backend_id", "") or want_backend or "tts"
        voice = voice_id or "default"
        summary = {
            "mic": mic,
            "stt": f"{stt_id}/{stt_model}" if stt_model else str(stt_id),
            "language": str(language),
            "beam": str(beam),
            "tts": f"{tts_id}/{voice}",
        }
        if output_device:
            summary["speaker"] = output_device
        return summary

    diagnostics = _diagnostics()
    capture = GuardedMicrophoneCapture(
        half_duplex=half_duplex,
        device_manager=device_manager,
        device=device,
        # One knob, shared with ``jarvis chat``'s push-to-talk: the wake path
        # used to hardcode 500 while the chat path read nothing at all.
        silence_threshold=int(getattr(cfg.speech, "silence_threshold", 500)),
    )

    # 4) Detector + listener were created before component discovery so a
    # deferred startup can preload the ONNX model in parallel.

    # 5) Session manager and supervisor.
    responder = LocalResponder(
        engine=engine,
        model=model,
        engine_name=engine_name,
        # Bounded, in-memory history so a follow-up like "and the second one?"
        # refers to what was just said. The window is a turn count, not a token
        # budget: it caps what is sent to the model, and nothing is written to
        # disk.
        history_turns=max(0, int(history_turns)),
        # Search stays off unless asked for. A voice assistant that quietly
        # sends every question to a search API is a privacy decision the user
        # has not made, so this is opt-in via configuration.
        search=bool(getattr(cfg.speech, "web_search", False)),
    )
    # The loop does not exist yet, so the stop-word and exit reports are
    # captured here and handed to it below. Both are per-turn state, cleared
    # inside ``_run_turn``.
    stop_report: list[bool] = []
    exit_report: list[bool] = []
    manager = VoiceSessionManager(
        detector=detector,
        audio_input=_StopAwareCapture(
            capture, stop_requested, pause_requested=pause_requested
        ),
        stt=VoicePipelineStt(stt_backend, language=cfg.speech.language or None),
        tts=pipe_tts,
        respond=wrap_with_conversation_control(
            responder,
            on_stop=lambda: stop_report.append(True),
            on_exit=lambda: exit_report.append(True),
        ),
        config=VoiceSessionConfig(
            # A spoken command is a phrase; silence detection ends it well
            # before this ceiling, which only exists for a stuck stream. The
            # ceiling must stay above the capture's 15 s startup timeout or a
            # silent follow-up never gets STARTUP_TIMEOUT and always burns the
            # ceiling (and a long question can be cut off at the ceiling).
            max_capture_seconds=20.0,
            cooldown_seconds=0.4,
        ),
        # Stage events (audio/speech/stt/heard/llm/tts/playback) share the
        # loop's single privacy-safe observer.
        on_event=on_event,
    )
    def _cancel_requested() -> bool:
        try:
            if stop_requested is not None and stop_requested():
                return True
            if pause_requested is not None and pause_requested():
                return True
        except Exception:  # noqa: BLE001 - a broken predicate is not a cancel
            return False
        return False

    supervisor = WakeSupervisor(
        manager=manager,
        guard=microphone_guard,
        half_duplex=half_duplex,
        cancel_requested=_cancel_requested,
    )

    loop = AssistantLoop(
        manager=manager,
        listener=listener,
        supervisor=supervisor,
        confirm=confirm if confirm is not None else AcknowledgementPicker(),
        stop_requested=stop_requested,
        pause_requested=pause_requested,
        on_event=on_event,
        stop_word_source=stop_report,
        conversation=conversation if conversation is not None else ConversationWindow(),
        exit_word_source=exit_report,
        # Barge-in owns the utterance it interrupted, so this is the only way an
        # exit phrase spoken over the reply can still close the conversation.
        interrupt_source=lambda: (
            getattr(barge_in, "last_interrupt_text", "")
            or barge_in.last_transcript
        ),
        # History is per session: the same process may run voice mode twice.
        reset_context=responder.clear_history,
        diagnostics=diagnostics,
        stop_ends_session=stop_ends_session,
        telemetry=telemetry,
        warmup=warmup,
        deferred_startup=deferred,
    )
    return loop


def _is_embed_only_model(model_name: str) -> bool:
    """Return whether *model_name* is an embedding model, not a chat model."""
    try:
        from openjarvis.server.model_capabilities import is_embed_only_model

        return is_embed_only_model(model_name)
    except Exception:  # noqa: BLE001 - fall back to the conservative check
        leaf = (model_name or "").strip().lower().rsplit("/", 1)[-1].split(":", 1)[0]
        return "embed" in leaf or "minilm" in leaf


def _select_model(cfg: Any, engine: Any, engine_name: str) -> str:
    """Pick the chat model to use, preferring an explicitly configured one.

    The real ``JarvisConfig`` nests the configured model under
    ``[intelligence] default_model``; some callers/tests pass a simple object
    with a top-level ``default_model``. Both are honoured. Embedding models
    (``nomic-embed-text`` etc.) must never be chosen: Ollama answers chat
    requests to them with HTTP 400 and every voice turn fails.
    """
    configured: list[str] = []
    for candidate in (
        getattr(cfg, "default_model", "") or "",
        getattr(getattr(cfg, "intelligence", None), "default_model", "") or "",
    ):
        text = str(candidate).strip()
        if text and text not in configured:
            configured.append(text)
    for candidate in configured:
        if not _is_embed_only_model(candidate):
            return candidate
    try:
        models = engine.list_models()
    except Exception:  # noqa: BLE001 - enumeration is best-effort
        models = []
    for first in models:
        name = str(getattr(first, "name", first))
        if name and not _is_embed_only_model(name):
            return name
    return "qwen3.5:2b"


class _StopAwareCapture:
    """Capture adapter that aborts the stream when stopped *or* paused.

    The supervisor is given the same predicate so a cancellation caused by
    pause/stop is recovered quietly instead of being counted as a failure.
    """

    def __init__(
        self,
        capture: Any,
        stop_requested: Optional[Callable[[], bool]],
        pause_requested: Optional[Callable[[], bool]] = None,
    ):
        self._capture = capture
        self._stop_requested = stop_requested
        self._pause_requested = pause_requested

    @property
    def last_report(self) -> Any:
        """Forward the wrapped capture's measured report.

        ``VoiceSessionManager`` reads this to separate an empty capture from an
        empty recognition; without the forwarder the wake path silently lost
        the distinction and transcribed silent buffers.
        """
        return getattr(self._capture, "last_report", None)

    def _cancelled(self) -> bool:
        try:
            if self._stop_requested is not None and self._stop_requested():
                return True
            if self._pause_requested is not None and self._pause_requested():
                return True
        except Exception:  # noqa: BLE001 - a broken predicate must not capture
            return False
        return False

    def capture(self, *, max_seconds: float) -> bytes:
        should = None
        if self._stop_requested is not None or self._pause_requested is not None:
            should = lambda: not self._cancelled()  # noqa: E731
        return self._capture.capture(
            max_seconds=max_seconds, should_continue=should, owner="wake-command"
        )


def _with_streaming(
    wrapper: Callable[[str], str],
    responder: Any,
    *,
    on_stop: Optional[Callable[[], None]] = None,
    on_exit: Optional[Callable[[], None]] = None,
) -> Any:
    """Give *wrapper* the streaming capability of *responder*, if it has one.

    The wrappers below return plain functions, so they would otherwise silently
    opt out of speaking-while-generating: ``run_turn`` only looks for
    ``stream_into`` and would take the slow whole-reply path for every turn.
    Attaching the method keeps the single ``str -> str`` contract *and*
    streaming. A control phrase must never start speaking, so that branch
    reports and returns "" just like ``wrapper`` does.
    """
    # Let the session manager find the responder's latency metrics through
    # the plain-function wrapper (durations only, never text or audio).
    wrapper.metrics_source = getattr(responder, "metrics_source", responder)  # type: ignore[attr-defined]
    if not callable(getattr(responder, "stream_into", None)):
        return wrapper

    def stream_into(text: str, *, on_chunks: Callable[[list[str]], None]) -> str:
        cleaned = strip_wake_prefix(text)
        if not cleaned:
            # Wake phrase only (or empty): there is no command to send.
            return ""
        if _report_control(cleaned, on_stop=on_stop, on_exit=on_exit):
            return ""
        return responder.stream_into(cleaned, on_chunks=on_chunks)

    wrapper.stream_into = stream_into  # type: ignore[attr-defined]
    return wrapper


def _report_control(
    utterance: str,
    *,
    on_stop: Optional[Callable[[], None]],
    on_exit: Optional[Callable[[], None]],
) -> bool:
    """Report a control phrase and say whether it was one.

    Exit is tested first and is the narrower intention: "goodbye" closes a
    conversation, "stop" ends the session, and an utterance can only be one of
    them. Both mean "say nothing", which is why the caller needs no further
    detail than a boolean.
    """
    if on_exit is not None and is_conversation_exit(utterance):
        _report_signal(on_exit)
        return True
    if is_stop_command(utterance):
        if on_stop is not None:
            _report_signal(on_stop)
        return True
    return False


def _report_signal(report: Callable[[], None]) -> None:
    try:
        report()
    except Exception:  # noqa: BLE001 - accounting must never break a turn
        logger.debug("control-word reporter failed", exc_info=True)


def wrap_with_stop_words(responder: Callable[[str], str]) -> Callable[[str], str]:
    """Wrap the responder so "stop"/"goodbye" ends the turn without an answer.

    Returning ``""`` makes the session manager skip TTS and go straight back to
    listening, which is exactly the behaviour a stop word needs: no model call,
    no spoken reply, no extra delay.
    """

    def respond(text: str) -> str:
        cleaned = strip_wake_prefix(text)
        if not cleaned:
            # Wake phrase only (or empty): no question was asked.
            return ""
        if is_stop_command(cleaned):
            return ""
        return responder(cleaned)

    return _with_streaming(respond, responder)


def wrap_with_stop_words_tracking(
    responder: Callable[[str], str], *, on_stop: Callable[[], None]
) -> Callable[[str], str]:
    """Like :func:`wrap_with_stop_words`, but reports that a stop word was hit.

    The session manager returns ``""`` for both a stop word and an empty
    transcript, and the loop cannot tell them apart from the return value. The
    wrapper knows which happened, so it reports it instead of guessing. The
    reply contract is unchanged: an empty string still means "say nothing".
    """
    return wrap_with_conversation_control(responder, on_stop=on_stop)


def wrap_with_conversation_control(
    responder: Callable[[str], str],
    *,
    on_stop: Callable[[], None],
    on_exit: Optional[Callable[[], None]] = None,
) -> Callable[[str], str]:
    """Report exit *and* stop words on separate channels.

    Two intentions, two channels:

    * a **stop** word ("stop", "quit", "exit") terminates voice mode, and
    * an **exit** phrase ("goodbye", "that's all", "stand by") ends the
      conversation and returns to wake standby.

    The loop acts differently on each, so they must not share a boolean. With
    ``on_exit=None`` this is exactly
    :func:`wrap_with_stop_words_tracking`, which keeps every existing caller
    working unchanged.
    """

    def respond(text: str) -> str:
        cleaned = strip_wake_prefix(text)
        if not cleaned:
            # Wake phrase only (or empty): no question was asked, so the model
            # must not be asked to answer the user's wake word.
            return ""
        if _report_control(cleaned, on_stop=on_stop, on_exit=on_exit):
            return ""
        return responder(cleaned)

    return _with_streaming(respond, responder, on_stop=on_stop, on_exit=on_exit)


__all__ = [
    "AssistantLoop",
    "DEFAULT_CONFIRMATION",
    "LocalResponder",
    "LoopStats",
    "build_assistant_loop",
    "is_stop_command",
    "is_wake_phrase_only",
    "strip_wake_prefix",
    "wrap_with_conversation_control",
    "wrap_with_stop_words",
]
