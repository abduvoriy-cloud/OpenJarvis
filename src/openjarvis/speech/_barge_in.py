"""Barge-in: hear "stop" **while** JARVIS is speaking.

The gap this closes
-------------------
The half-duplex interlock refuses capture for as long as playback runs
(:class:`~openjarvis.speech._voice_pipeline.HalfDuplexController`). That is the
correct guarantee -- it is what stops the assistant transcribing its own voice --
but it also meant the only way to interrupt a reply was to wait for it to end.
A user saying "stop" mid-sentence was simply not heard, because nothing was
listening.

What this is, precisely
-----------------------
A second, deliberately narrow input path that is active only while TTS plays.
It does not transcribe commands, does not reach an agent, does not execute
anything, and never outlives the utterance: it is started and stopped by
:meth:`VoicePipelineTts.speech_window`. Its single output is "the user asked us
to stop".

Recognition is the *existing* matcher
(:func:`~openjarvis.speech._assistant_loop.is_stop_command`) applied to a short
utterance transcribed by the *existing* STT backend. Nothing about the stop
vocabulary is redefined here.

Honesty about echo
------------------
This is **not** acoustic echo cancellation. The microphone can hear the speaker,
so leaked speech is a real input. The defences are cheap and additive:

* the transcript must match the whole-utterance stop matcher (``^stop$``,
  ``^never mind$``, ...), not merely contain the word;
* a transcript that is a substring of what JARVIS is currently saying is
  discarded as self-speech (``spoken_text``);
* a minimum **speech** duration (loud frames only, not trailing silence), so
  a click or a door slam is not transcribed as a stop phrase.

The residual failure mode is asymmetric on purpose: a false interrupt ends a
sentence early, which is annoying; a missed interrupt is the original bug. A
false interrupt can never start work, because this module has no path to a tool.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Callable, Optional, Protocol

from openjarvis.speech._silence import SilenceTracker

logger = logging.getLogger(__name__)

#: Distinct from the listener's and the command capture's owners so
#: ``jarvis wake status`` says *who* holds the microphone during a barge-in.
BARGE_IN_OWNER = "barge-in"

#: 16 kHz mono int16, the format the STT backends already accept.
_SAMPLE_RATE = 16000
#: 32 ms read size. Smaller than the wake detector's 80 ms frame so an
#: interruption is noticed quickly; the transcriber does not care.
_CHUNK = 512

#: Clause boundaries used to separate a user's stop phrase from leaked speaker
#: audio in a mixed transcript. Hyphens are left alone so "good-bye" survives.
_CLAUSE_SPLIT_RE = re.compile(r"[.!?,;\n]+")

#: Tokens keep internal apostrophes ("that's") so the shared stop matcher still
#: sees the words the user said.
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)?")

#: Upper bound on a stop phrase at an utterance edge. Covers "Hey Jarvis, stop
#: please" while keeping the scan O(1) for long mixed transcripts.
_MAX_STOP_PHRASE_TOKENS = 8

#: A leading bare "stop" followed by a determiner is an ordinary command
#: ("stop the music"), not a stop phrase plus echo. Checked explicitly because
#: token-edge scanning has no punctuation to lean on.
_LEADING_STOP_ARTICLES = frozenset(
    {"a", "an", "some", "the", "my", "your", "his", "her", "our", "their"}
)

#: A leading stop phrase before *unpunctuated* echo must leave at least one
#: echo token outside the stop span. Whole-utterance matchers already reject
#: ordinary commands such as "stop the music"; this only proves the remaining
#: token came from the reply rather than an unrelated user sentence.
_MIN_LEADING_ECHO_TOKENS = 1


class _Transcriber(Protocol):
    def transcribe(self, audio: bytes, *, format: str = "wav") -> Any: ...


def _default_matcher() -> Callable[[str], bool]:
    """Resolve the project's stop matcher without a module-level cycle.

    ``_assistant_loop`` imports this package's pipeline module, so importing it
    at module scope here would be circular. Resolving inside the call keeps one
    definition of the stop vocabulary.
    """
    from openjarvis.speech._assistant_loop import is_stop_command

    return is_stop_command


def _normalise(text: str) -> str:
    return " ".join((text or "").lower().split()).strip(" .,!?")


def _tokens(text: str) -> list[str]:
    """Word tokens without punctuation, lowercase, apostrophes preserved."""
    folded = (text or "").lower().replace("\u2019", "'").replace("\u2018", "'")
    return _TOKEN_RE.findall(folded)


def _is_contiguous_run(needles: list[str], haystack: list[str]) -> bool:
    """True when *needles* appears as one contiguous run inside *haystack*."""
    size = len(needles)
    if size == 0 or size > len(haystack):
        return False
    for start in range(0, len(haystack) - size + 1):
        if haystack[start : start + size] == needles:
            return True
    return False


class _FormatAdapter:
    """Normalise a native-rate/channel stream to 16 kHz mono int16 reads.

    Mirrors :class:`~openjarvis.speech._voice_pipeline.GuardedMicrophoneCapture`:
    hosts that reject 16 kHz mono still work, and the monitor reads from the
    device that was validated rather than failing silently at open time.
    """

    def __init__(
        self, stream: Any, sample_rate: float, channels: int, target_rate: int
    ) -> None:
        self._stream = stream
        self._rate = float(sample_rate)
        self._channels = int(channels)
        self._target = int(target_rate)
        self._native_chunk = max(1, int(round(_CHUNK * self._rate / self._target)))

    def __enter__(self) -> "_FormatAdapter":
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


class BargeInMonitor:
    """Listen for a spoken stop phrase while playback is active.

    Parameters
    ----------
    stt:
        Anything with ``transcribe(audio, format="wav")`` -- the same object the
        command path uses, so a backend swap cannot leave barge-in on a
        different recogniser.
    matcher:
        Whole-utterance predicate. Defaults to the shared stop matcher.
    spoken_text:
        Callable returning the text currently being spoken, used to reject the
        assistant's own voice leaking into the microphone.
    reader:
        Injection seam for tests: ``reader(blocksize)`` returns a context
        manager yielding an object with ``read(n) -> (bytes, overflow)``.
        Defaults to a real ``sounddevice.RawInputStream``.
    guard:
        Audio-device guard. ``None`` resolves the live process-wide guard at
        start time, so a reloaded module is honoured.
    device_manager:
        Optional read-only device manager. When supplied, the device is
        validated and the stream opens at the rate/channels it actually
        accepts, resampled to 16 kHz mono. When the device is unavailable the
        failure is recorded in :attr:`last_error` and playback is not blocked.
    diagnostics:
        Optional privacy-safe sink with ``record(event, **fields)`` (usually
        :class:`~openjarvis.speech._voice_telemetry.VoiceDiagnosticsLog`).
        Only allow-listed numeric/enumerated barge-in fields are emitted;
        transcript text is never passed to it.
    """

    def __init__(
        self,
        stt: _Transcriber,
        *,
        matcher: Optional[Callable[[str], bool]] = None,
        spoken_text: Optional[Callable[[], str]] = None,
        reader: Optional[Callable[[int], Any]] = None,
        guard: Any = None,
        device: Optional[int] = None,
        device_manager: Any = None,
        sample_rate: int = _SAMPLE_RATE,
        silence_threshold: int = 500,
        silence_seconds: float = 0.45,
        # Real-mic trials produced loud one-syllable "stop"/"to'xta" attempts
        # of 0.13-0.16 s above the adaptive gate; 0.18 s dropped them as
        # too_short. Three 32 ms frames (0.096 s) still rejects a two-frame
        # click, while letting a fast spoken stop reach STT.
        min_speech_seconds: float = 0.09,
        max_seconds: float = 3.0,
        startup_seconds: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        thread_join_timeout: float = 2.0,
        diagnostics: Any = None,
    ) -> None:
        self._stt = stt
        self._matcher = matcher or _default_matcher()
        self._spoken_text = spoken_text or (lambda: "")
        self._reader = reader
        self._guard = guard
        self._device = device
        self._device_manager = device_manager
        self._sample_rate = sample_rate
        self._threshold = silence_threshold
        self._silence_seconds = silence_seconds
        self._min_speech_seconds = min_speech_seconds
        self._max_seconds = max_seconds
        self._startup_seconds = startup_seconds
        self._clock = clock
        self._join_timeout = thread_join_timeout
        self._diagnostics = diagnostics

        self._lock = threading.RLock()
        self._running = threading.Event()
        self._hit = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._on_interrupt: Optional[Callable[[], None]] = None
        #: Why the last attempt could not listen, or ``""``. Reported, never raised.
        self.last_error = ""
        #: Transcripts that were considered, for diagnostics and tests.
        self.last_transcript = ""
        #: The phrase that actually triggered the interrupt. For a whole
        #: transcript this equals ``last_transcript``; for a mixed speaker-echo
        #: transcript it is the extracted stop clause/span, so the loop's exit
        #: and stop classifiers see the user's command rather than the echo.
        self.last_interrupt_text = ""
        self.starts = 0
        self.stops = 0
        #: Generation of the current listening worker. ``stop()`` and a fresh
        #: ``start()`` advance it, so a slow STT that finishes after its window
        #: closed can never mark a later reply as interrupted or overwrite its
        #: transcript fields.
        self._epoch = 0
        #: Text being spoken when the most recent capture ended. The STT call
        #: can take seconds; matching echo against the current text at judge
        #: time misses the chunk that was actually audible during capture.
        self._pending_spoken_text = ""

    # -- diagnostics -------------------------------------------------------

    def _record(self, stage: str, status: str, **fields: Any) -> None:
        """Emit one privacy-safe barge-in record; never raises."""
        if self._diagnostics is None:
            return
        try:
            self._diagnostics.record(
                "barge_in", barge_stage=stage, barge_status=status, **fields
            )
        except Exception:  # noqa: BLE001 - diagnostics never break a turn
            logger.debug("barge-in telemetry write failed", exc_info=True)

    # -- state -------------------------------------------------------------

    @property
    def available(self) -> bool:
        """True when a transcriber was supplied. No device is touched."""
        return self._stt is not None

    @property
    def interrupted(self) -> bool:
        """True once a stop phrase was recognised in the current utterance."""
        return self._hit.is_set()

    @property
    def active(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    # -- lifecycle ---------------------------------------------------------

    def start(self, *, on_interrupt: Optional[Callable[[], None]] = None) -> bool:
        """Begin listening. Returns False (never raises) when it cannot.

        Blocking is not acceptable here: this is called from the playback path,
        and a device that will not open must not delay the reply. A failure is
        recorded in :attr:`last_error` and playback proceeds uninterrupted.
        """
        if not self.available:
            self.last_error = "no transcriber configured"
            self._record("start", "unavailable")
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                # Already monitoring: a repeated start is the same monitoring.
                return True
            self._hit.clear()
            self.last_error = ""
            self.last_transcript = ""
            self.last_interrupt_text = ""
            self._pending_spoken_text = ""
            self._on_interrupt = on_interrupt
            self._epoch += 1
            epoch = self._epoch
            self._running.set()
            self.starts += 1
            self._record("start", "started")
            self._thread = threading.Thread(
                target=self._run,
                args=(epoch,),
                name="openjarvis-barge-in",
                daemon=True,
            )
            self._thread.start()
            return True

    def _is_current(self, epoch: Optional[int] = None) -> bool:
        with self._lock:
            if epoch is None:
                return True
            return epoch == self._epoch

    def stop(self) -> None:
        """Stop listening and release the microphone. Safe to call twice.

        Bounded by ``thread_join_timeout``. A worker still finishing a
        transcription is a daemon thread that holds no device at that point, so
        leaving it to exit is safer than blocking playback behind a slow STT.
        """
        self._running.clear()
        with self._lock:
            self._epoch += 1
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(self._join_timeout)
            if thread.is_alive():
                logger.debug("barge-in worker still finishing at stop()")
        self.stops += 1

    def reset(self) -> None:
        """Clear the interrupt flag so the next utterance starts fresh."""
        self._hit.clear()
        self.last_transcript = ""
        self.last_interrupt_text = ""

    # -- worker ------------------------------------------------------------

    def _resolve_guard(self) -> Any:
        if self._guard is not None:
            return self._guard
        from openjarvis.speech import _audio_device

        return _audio_device.microphone_guard

    def _open_reader(self) -> Any:
        if self._reader is not None:
            return self._reader(_CHUNK)

        import sounddevice as sd

        stream_rate = float(self._sample_rate)
        stream_channels = 1
        if self._device_manager is not None:
            info = self._device_manager.describe()
            if not getattr(info, "resolved", True):
                detail = getattr(info, "error", "") or "device unavailable"
                raise RuntimeError(f"microphone unavailable: {detail}")
            stream_rate = float(
                getattr(info, "capture_sample_rate", None) or self._sample_rate
            )
            stream_channels = int(getattr(info, "capture_channels", None) or 1)

        blocksize = max(1, int(round(_CHUNK * stream_rate / self._sample_rate)))
        stream = sd.RawInputStream(
            samplerate=stream_rate,
            blocksize=blocksize,
            dtype="int16",
            channels=stream_channels,
            device=self._device,
        )
        if stream_rate == float(self._sample_rate) and stream_channels == 1:
            return stream
        return _FormatAdapter(
            stream, stream_rate, stream_channels, self._sample_rate
        )

    def _run(self, epoch: int) -> None:
        try:
            guard = self._resolve_guard()
            # One worker, many listening cycles. A single ``_read_frames`` call
            # ends after ``startup_seconds`` of silence (or one bounded
            # utterance); exiting here after that timeout left playback with no
            # listener for the rest of a reply -- saying "stop" a second into a
            # sentence was never heard. The cycle reopens the device and keeps
            # the same interruption window until playback ends (``stop()``) or
            # a stop phrase is recognised.
            while (
                self._is_current(epoch)
                and self._running.is_set()
                and not self._hit.is_set()
            ):
                frames: Optional[list[bytes]] = None
                live = False
                error_before = self.last_error
                try:
                    with guard.hold(BARGE_IN_OWNER), self._open_reader() as stream:
                        frames = self._read_frames(stream)
                        # ``stop()`` clears this flag. If playback ended while
                        # the utterance was still being read, there is nothing
                        # left to interrupt, and transcribing it would only
                        # delay the turn.
                        live = self._running.is_set() and self._is_current(epoch)
                except Exception as exc:  # noqa: BLE001 - a monitor must never crash a turn
                    if not self._is_current(epoch):
                        break
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    self._record("device", "error")
                    logger.debug("barge-in could not listen: %s", exc)
                    break
                if not self._is_current(epoch):
                    break
                # A read/device error recorded by ``_read_frames`` ends
                # monitoring rather than spinning on a dead device. A startup
                # timeout with no speech is normal and simply starts the next
                # cycle.
                if self.last_error != error_before:
                    break
                # Judging happens *after* the guard is released. Transcribing
                # while holding the microphone would make the wake listener or
                # the next turn's capture fail with "device held" for as long
                # as Whisper runs; ``AudioDeviceGuard.acquire`` fails
                # immediately rather than waiting.
                if frames and live:
                    self._judge(
                        frames,
                        epoch=epoch,
                        spoken_snapshot=self._pending_spoken_text,
                    )
        except Exception as exc:  # noqa: BLE001 - a monitor must never crash a turn
            if self._is_current(epoch):
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._record("device", "error")
            logger.debug("barge-in could not listen: %s", exc)
        finally:
            # Only the current generation may clear the running flag: an old
            # worker finishing its slow STT after a new start() must not make
            # the new listener look stopped.
            if self._is_current(epoch):
                self._running.clear()

    def listen_once(self, stream: Any) -> None:
        """Read *stream*, then judge what was heard. Synchronous test seam.

        Production splits these two steps around the device guard
        (:meth:`_read_frames` under it, :meth:`_judge` after it) so the
        microphone is never held during transcription. The recognition decision
        here is identical to the worker's: same reader, same judging, same
        order. No thread and no device are involved.
        """
        frames = self._read_frames(stream)
        if frames:
            self._judge(frames, spoken_snapshot=self._pending_spoken_text)

    def _read_frames(self, stream: Any) -> Optional[list[bytes]]:
        """Read one bounded utterance and return it, or ``None`` for nothing.

        Nothing is written to disk and only the current utterance is held, in
        memory, until it ends. The buffer is bounded by ``max_seconds``.
        """
        tracker = SilenceTracker(
            chunk_seconds=_CHUNK / self._sample_rate,
            threshold=self._threshold,
            # Two loud frames, not one: a click from the speaker starting must not
            # be treated as the beginning of an utterance.
            onset_frames=2,
            trailing_silence_seconds=self._silence_seconds,
            startup_silence_seconds=self._startup_seconds,
            max_seconds=self._max_seconds,
            # Match command capture: the configured threshold is a ceiling and
            # the measured room sets the actual gate (floored at 90 RMS). A
            # fixed 500 gate missed a quiet "stop" over playback even though
            # capture heard the same microphone at ~90.
            adaptive_threshold=True,
            sample_rate=self._sample_rate,
            channels=1,
        )
        frames: list[bytes] = []
        empty_reads = 0

        while self._running.is_set():
            try:
                raw, _overflow = stream.read(_CHUNK)
            except Exception as exc:  # noqa: BLE001 - device loss ends monitoring
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._record("gate", "device_error")
                return None
            payload = bytes(raw)
            if not payload:
                # A short read is skipped, never padded: fabricated samples would
                # be transcribed as noise. A stream that keeps returning nothing
                # is dead, so stop rather than spin on it.
                empty_reads += 1
                if empty_reads >= 50:
                    return None
                continue
            empty_reads = 0
            frames.append(payload)
            decision = tracker.process(payload)
            if decision.stop:
                break

        report = tracker.report()
        metrics = {
            "barge_peak_rms": round(report.peak_rms, 3),
            "barge_ambient_rms": round(report.ambient_rms, 3),
            "barge_effective_threshold": round(
                report.effective_threshold or report.threshold, 3
            ),
            "barge_audio_duration_s": round(report.duration_seconds, 3),
        }
        if not tracker.speech_detected:
            self._record("gate", "no_speech", **metrics)
            return None
        # Measure loud audio only. Counting every buffered frame included the
        # trailing silence, so the threshold was always satisfied and a click
        # or door slam (two loud frames + quiet tail) reached Whisper.
        if tracker.speech_seconds < self._min_speech_seconds:
            self._record(
                "gate",
                "too_short",
                barge_speech_seconds=round(tracker.speech_seconds, 3),
                **metrics,
            )
            return None
        self._record(
            "gate",
            "speech",
            barge_speech_seconds=round(tracker.speech_seconds, 3),
            **metrics,
        )
        # Snapshot what was audible when the utterance ended, before the slow
        # STT call. The reply may have advanced to another chunk by judge time.
        self._pending_spoken_text = self._snapshot_spoken_text()

        return frames

    def _snapshot_spoken_text(self) -> str:
        try:
            value = self._spoken_text()
        except Exception:  # noqa: BLE001 - echo context is best effort
            return ""
        return value if isinstance(value, str) else ""

    def _transcript_category(self, text: str) -> str:
        """Coarse, enumerated label for diagnostics. Never stores speech."""
        try:
            from openjarvis.speech._conversation import (
                is_conversation_exit,
                is_stop_phrase,
            )

            cleaned = text
            try:
                from openjarvis.speech._assistant_loop import strip_wake_prefix

                stripped = strip_wake_prefix(text)
                cleaned = stripped if stripped else text
            except Exception:  # noqa: BLE001 - category is best-effort
                pass
            if is_conversation_exit(cleaned):
                return "exit"
            if is_stop_phrase(cleaned):
                return "stop"
        except Exception:  # noqa: BLE001 - category is best-effort
            pass
        return "other"

    def _echo_overlap(self, text: str, spoken_raw: str) -> float:
        """Fraction of the transcript's word types present in the spoken text.

        Diagnostic only (never persisted text): tells a missed echo mix from
        unrelated speech on the next run without logging what was said.
        """
        words = set(_tokens(text))
        if not words:
            return 0.0
        spoken = set(_tokens(spoken_raw))
        if not spoken:
            return 0.0
        return round(len(words & spoken) / len(words), 3)

    def _judge(
        self,
        frames: list[bytes],
        *,
        epoch: Optional[int] = None,
        spoken_snapshot: Optional[str] = None,
    ) -> None:
        if epoch is not None and not self._is_current(epoch):
            self._record("stale", "discarded")
            return
        audio = self._to_wav(frames)
        started = self._clock()
        try:
            transcript = self._stt.transcribe(audio, format="wav")
        except Exception as exc:  # noqa: BLE001 - a failed transcription is not a stop
            self.last_error = f"{type(exc).__name__}: {exc}"
            if epoch is not None and not self._is_current(epoch):
                self._record("stale", "discarded")
                return
            self._record(
                "stt",
                "error",
                barge_stt_ms=round((self._clock() - started) * 1000.0, 3),
            )
            return
        stt_ms = round((self._clock() - started) * 1000.0, 3)
        # A slow transcription can finish after the speech window closed or
        # after a new window started. Discard it instead of marking a reply
        # that is no longer playing (or a later reply) as interrupted.
        if epoch is not None and not self._is_current(epoch):
            self._record("stale", "discarded", barge_stt_ms=stt_ms)
            return

        text = getattr(transcript, "text", transcript)
        text = text if isinstance(text, str) else ""
        spoken_raw = (
            spoken_snapshot
            if spoken_snapshot is not None
            else self._pending_spoken_text
        )
        tokens = _tokens(text)
        overlap = self._echo_overlap(text, spoken_raw)
        base_fields = {
            "barge_transcript_tokens": len(tokens),
            "barge_echo_overlap": overlap,
        }
        self.last_transcript = text
        if not text.strip():
            self._record(
                "stt",
                "empty",
                barge_stt_ms=stt_ms,
                barge_transcript_category="empty",
                **base_fields,
            )
            return
        category = self._transcript_category(text)
        if self._matcher(text):
            # A stop phrase that also appears in the current reply is
            # ambiguous; the safe reading is "that was the speaker".
            if self._is_self_speech(text, spoken_raw):
                self._record(
                    "match",
                    "self_speech",
                    barge_match_reason="whole",
                    barge_transcript_hint="self_speech",
                    barge_transcript_category=category,
                    barge_stt_ms=stt_ms,
                    **base_fields,
                )
                return
            applied = self._interrupt(text, epoch)
            if epoch is not None and not self._is_current(epoch):
                self._record("stale", "discarded", barge_stt_ms=stt_ms)
                return
            fields: dict[str, Any] = {}
            if applied is not None:
                fields["barge_stop_applied"] = applied
            self._record(
                "match",
                "stop",
                barge_match_reason="whole",
                barge_transcript_hint="stop_whole",
                barge_transcript_category=category,
                barge_stt_ms=stt_ms,
                **base_fields,
                **fields,
            )
            return
        phrase = self._stop_over_echo_phrase(text, spoken_raw)
        if phrase:
            applied = self._interrupt(phrase, epoch)
            if epoch is not None and not self._is_current(epoch):
                self._record("stale", "discarded", barge_stt_ms=stt_ms)
                return
            fields = {}
            if applied is not None:
                fields["barge_stop_applied"] = applied
            self._record(
                "match",
                "stop",
                barge_match_reason="stop_over_echo",
                barge_transcript_hint="stop_over_echo",
                barge_transcript_category=category,
                barge_stt_ms=stt_ms,
                **base_fields,
                **fields,
            )
            return
        self._record(
            "match",
            "no_match",
            barge_match_reason="none",
            barge_transcript_hint="echo" if overlap >= 0.6 else "other",
            barge_transcript_category=category,
            barge_stt_ms=stt_ms,
            **base_fields,
        )

    def _interrupt(
        self, matched_text: str = "", epoch: Optional[int] = None
    ) -> Optional[bool]:
        if epoch is not None and not self._is_current(epoch):
            return None
        self.last_interrupt_text = matched_text or self.last_transcript
        self._hit.set()
        callback = self._on_interrupt
        if callback is None:
            return None
        try:
            result = callback()
        except Exception:  # noqa: BLE001 - stopping playback must not raise
            logger.debug("barge-in callback failed", exc_info=True)
            return None
        return bool(result) if isinstance(result, bool) else None

    @staticmethod
    def _echo_matches(remainder: list[str], spoken_tokens: set[str]) -> bool:
        if not remainder or not spoken_tokens:
            return False
        overlap = sum(1 for tok in remainder if tok in spoken_tokens) / len(remainder)
        return overlap >= 0.6

    def _stop_over_echo_phrase(
        self, text: str, spoken_raw: Optional[str] = None
    ) -> Optional[str]:
        """Return the user's stop phrase when it is mixed with speaker echo.

        While TTS plays, the microphone hears both JARVIS and the user, so the
        recogniser often returns one stream like "I cannot stop the timer.
        stop" -- or the same thing without punctuation. Whole-utterance
        matching rejects that even though the user did say "stop". Two shapes
        are accepted:

        * punctuation-separated clauses, where at least one clause is a stop
          command and every other clause is traceable to the spoken reply;
        * token-edge stop phrases (at the start or end of an unpunctuated
          transcript), where the remainder is traceable to the spoken reply.

        Pure echo is rejected first (even when it is partial or split into
        clauses), and ordinary commands such as "stop the music" stay
        non-interrupting.
        """
        if spoken_raw is None:
            spoken_raw = self._snapshot_spoken_text()
        spoken = _normalise(spoken_raw)
        if not spoken:
            return None
        spoken_tokens = _tokens(spoken_raw)
        if not spoken_tokens:
            return None
        spoken_set = set(spoken_tokens)

        tokens = _tokens(text)
        if not tokens:
            return None
        # Pure (possibly partial) echo of the current reply is never a user
        # command, no matter how it is punctuated.
        if _is_contiguous_run(tokens, spoken_tokens):
            return None

        clauses = [
            _normalise(part)
            for part in _CLAUSE_SPLIT_RE.split(text)
            if _normalise(part)
        ]
        stop_clauses = [c for c in clauses if self._matcher(c)]
        if stop_clauses:
            for clause in clauses:
                if self._matcher(clause):
                    continue
                if not self._echo_matches(_tokens(clause), spoken_set):
                    return None
            return stop_clauses[0]

        n = len(tokens)
        if n < 2:
            return None
        upper = min(_MAX_STOP_PHRASE_TOKENS, n - 1)

        # Trailing stop span: "... speaker echo stop" / "... echo hey jarvis stop".
        for size in range(upper, 0, -1):
            span = " ".join(tokens[n - size :])
            if not self._matcher(span):
                continue
            if self._echo_matches(tokens[: n - size], spoken_set):
                return span

        # Leading stop span: "stop speaker echo ...".
        for size in range(upper, 0, -1):
            span_tokens = tokens[:size]
            span = " ".join(span_tokens)
            if not self._matcher(span):
                continue
            if (
                size == 1
                and span_tokens[0] == "stop"
                and tokens[1] in _LEADING_STOP_ARTICLES
            ):
                # "stop the music ..." is an ordinary command, not a stop
                # phrase followed by echo.
                continue
            remainder = tokens[size:]
            if (
                len(remainder) >= _MIN_LEADING_ECHO_TOKENS
                and self._echo_matches(remainder, spoken_set)
            ):
                return span

        # Internal stop span: the capture window starts and ends mid-sentence,
        # so the user's "stop" often lands between two pieces of speaker echo
        # ("upon a time stop it was just"). Neither edge is the stop there.
        # Accept any contiguous stop span when every token outside it still
        # traces back to what JARVIS was saying.
        for size in range(upper, 0, -1):
            for start in range(1, n - size):
                span_tokens = tokens[start : start + size]
                span = " ".join(span_tokens)
                if not self._matcher(span):
                    continue
                if (
                    size == 1
                    and span_tokens[0] == "stop"
                    and tokens[start + 1] in _LEADING_STOP_ARTICLES
                ):
                    continue
                remainder = tokens[:start] + tokens[start + size :]
                if self._echo_matches(remainder, spoken_set):
                    return span

        return None

    def _is_stop_over_echo(self, text: str) -> bool:
        """Boolean form of :meth:`_stop_over_echo_phrase`, kept for clarity."""
        return self._stop_over_echo_phrase(text) is not None

    def _is_self_speech(
        self, text: str, spoken_raw: Optional[str] = None
    ) -> bool:
        """True when *text* looks like JARVIS's own words coming back.

        A stop phrase that also appears in the current reply is ambiguous, and
        the safe reading is "that was the speaker". This is a heuristic, not
        AEC; it is documented as such in the module docstring.
        """
        if spoken_raw is None:
            spoken_raw = self._snapshot_spoken_text()
        spoken = _normalise(spoken_raw)
        candidate = _normalise(text)
        if not spoken or not candidate:
            return False
        return candidate in spoken

    def _to_wav(self, frames: list[bytes]) -> bytes:
        import io
        import wave

        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(self._sample_rate)
            handle.writeframes(b"".join(frames))
        return buffer.getvalue()


__all__ = ["BARGE_IN_OWNER", "BargeInMonitor"]
