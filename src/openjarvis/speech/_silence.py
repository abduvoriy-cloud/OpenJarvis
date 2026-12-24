"""The one speech/silence decision used by every microphone capture path.

What this module is
-------------------
This is an **energy gate**, not a voice-activity detector in the model sense.
A frame is speech when its RMS amplitude exceeds a threshold. There is no
spectral model, no speaker model and no noise classification. It is fast,
deterministic, dependency-free, and it is what ``speech/voice_io.py`` and
``speech/_voice_pipeline.py`` both used to implement separately, with a third
copy of the arithmetic in ``speech/_wake_word.py``.

Why it moved here
-----------------
Three copies of the same eight-line state machine meant a fix to one of them
was invisible to the other two. The duplication had already drifted:
``voice_io`` truncated an odd trailing byte, ``_wake_word`` refused it, and the
normalisation divisor (``32768``) lived in a third place. One implementation,
one behaviour.

What it deliberately does **not** claim
---------------------------------------
A fixed RMS threshold cannot tell "a person speaking quietly" from "a loud fan"
-- both are sustained energy at the same level. Model VADs (Silero, WebRTC's
GMM) solve that with learned spectral features; neither is installed here and
this module will not pretend otherwise. What it does instead:

* **Onset hysteresis** (``onset_frames``): a single loud frame -- a keyboard
  click, a door, a notification chime -- no longer counts as the start of an
  utterance. Speech onset must persist.
* **A diagnosis instead of silence**: when a capture ends without ever
  confirming speech, :meth:`CaptureReport.diagnosis` explains *why* using the
  measured ambient level and the configured threshold, and says which value to
  change. ``Nothing heard`` on its own is not actionable.
* **One configurable threshold** (``speech.silence_threshold``) so a
  high-gain microphone that idles above 500 RMS can be corrected without a code
  change.

Threshold units are raw 16-bit sample units (0-32768), matching the values a
user sees in a level meter, not a normalised ``0..1`` scale.
"""

from __future__ import annotations

import math
import sys
from array import array
from dataclasses import dataclass
from typing import List, Optional

#: 16-bit samples are divided by this to land in ``[-1.0, 1.0]``. ``32768`` (not
#: ``32767``) so the most negative sample maps to exactly ``-1.0``.
INT16_SCALE = 32768.0

#: Default speech/silence boundary in raw int16 units. Roughly -36 dBFS on a
#: 16-bit scale: quiet enough for a normal microphone, high enough that room
#: tone and breathing do not hold a capture open.
DEFAULT_SILENCE_THRESHOLD = 500.0

#: Loud frames required before speech is confirmed at capture sites that open
#: the microphone *before* the user speaks (wake command, barge-in, chat
#: push-to-talk). Two frames ignore a single keyboard click, door slam or
#: speaker transient without requiring the user to hold a normal syllable.
DEFAULT_CAPTURE_ONSET_FRAMES = 2

#: Lowest gate adaptive mode will ever apply, in raw int16 RMS units. The old
#: floor of 60 was measured to sit inside ordinary room noise on a real host
#: (frame median ~58, bursts to ~580): noise fluctuated above it, kept the
#: trailing-silence timer from ever completing, and stretched a 2.4 s question
#: into a 19 s capture. 90 stays well below quiet speech (~150-400 RMS) while
#: clearing the normal noise band; the tracked noise floor raises it further
#: when the room is noisier.
_ADAPTIVE_MIN_THRESHOLD = 90.0
#: Per-frame exponential smoothing weight for the adaptive noise floor. At the
#: 64 ms capture chunk this adapts over roughly 0.6 s, fast enough to follow a
#: room getting louder without chasing isolated frames.
_NOISE_FLOOR_ALPHA = 0.1
#: Quiet frames used to seed the noise floor before smoothing takes over.
#: Seeding from one frame let a lone loud transient at capture start (a click,
#: chair creak, or the device's first buffer) anchor the gate high for seconds:
#: a real capture reported an effective threshold of 245 RMS in a room whose
#: ambient measured 58 RMS. Taking the minimum of a few quiet frames recovers
#: the true room floor immediately instead of decaying into it.
_NOISE_BOOTSTRAP_FRAMES = 3

#: ``array("h")`` is C ``short``: 2 bytes on every mainstream ABI, but not
#: guaranteed by the language. Probe once so the fast path is only used when it
#: is actually 16-bit; otherwise fall back to ``struct``, which is explicit.
_ARRAY_IS_INT16 = array("h").itemsize == 2


def iter_int16(payload: bytes) -> List[int]:
    """Decode little-endian int16 samples from *payload*.

    A trailing odd byte is ignored: half a sample cannot be decoded, and one
    stray byte at the end of a read must not abort a recording.
    """
    even = len(payload) // 2 * 2
    if _ARRAY_IS_INT16:
        samples = array("h")
        samples.frombytes(payload[:even])
        if sys.byteorder == "big":  # pragma: no cover - x86 CI is little-endian
            # ``array`` uses native order; frames are defined little-endian.
            samples.byteswap()
        return samples
    # Fallback: struct is explicit about both width and byte order.
    import struct

    return [value for (value,) in struct.iter_unpack("<h", payload[:even])]


def rms_int16(payload: bytes) -> float:
    """Return the RMS of little-endian int16 *payload* in raw sample units.

    ``math.fsum`` is used rather than ``sum`` so a long frame's accumulated
    squares stay exact: the decision is a comparison against a threshold, and a
    drifting sum is how a threshold quietly stops meaning anything.
    """
    samples = iter_int16(payload)
    count = len(samples)
    if count == 0:
        return 0.0
    total = math.fsum(float(sample) * float(sample) for sample in samples)
    return math.sqrt(total / count)


def normalized_rms(payload: bytes) -> float:
    """Return RMS on the detector scale used by ``_wake_word`` (``0..1``)."""
    return rms_int16(payload) / INT16_SCALE


@dataclass(frozen=True, slots=True)
class StopDecision:
    """Whether the capture loop should end after this frame, and why."""

    stop: bool
    reason: str = ""

    #: Reasons a caller may branch on.
    SPEECH_THEN_SILENCE = "speech-then-silence"
    STARTUP_TIMEOUT = "startup-timeout"
    MAX_DURATION = "max-duration"


@dataclass(frozen=True, slots=True)
class CaptureReport:
    """Measured facts about one finished capture.

    Kept separate from the audio so a caller can explain a failed capture
    without re-reading the WAV, and so tests can assert on the decision rather
    than on bytes.
    """

    frames: int
    chunk_seconds: float
    speech_detected: bool
    ambient_rms: float
    peak_rms: float
    threshold: float
    reason: str
    transient_frames: int = 0
    #: Format of the audio this report measured. Zero means "unknown", which is
    #: what hand-built reports in tests and legacy callers leave it as.
    sample_rate: int = 0
    channels: int = 1
    source_sample_rate: int = 0
    source_channels: int = 1
    #: Lowest threshold the capture actually applied frame-by-frame. When
    #: adaptive gating is on this can be below the configured ``threshold``
    #: (a quiet microphone); zero means the configured value was used.
    effective_threshold: float = 0.0
    #: Mission 9a onset/endpoint timing in seconds relative to capture start.
    #: ``speech_onset_s`` is the first frame of the confirmed onset run,
    #: ``speech_end_s`` is the end of the last frame counted as speech, and
    #: ``trailing_silence_s`` is the measured silence between that end and the
    #: capture decision. All are frame-derived audio time (not wall clock) and
    #: stay zero when no speech was confirmed.
    speech_onset_s: float = 0.0
    speech_end_s: float = 0.0
    trailing_silence_s: float = 0.0

    @property
    def duration_seconds(self) -> float:
        return self.frames * self.chunk_seconds

    def diagnosis(self) -> str:
        """Return an actionable sentence, or ``""`` when nothing looks wrong.

        The shapes, all measured rather than guessed:

        * speech was never confirmed -- compare the ambient level with the
          threshold and name the direction to move it (this also covers a
          capture that hit its ceiling without ever confirming speech, which is
          what a hurt threshold or a two-frame onset on quiet speech looks like);
        * speech was confirmed and never ended -- the input never dropped below
          the threshold, which is what a too-high gain looks like.
        """
        threshold = round(self.effective_threshold or self.threshold)
        ambient = round(self.ambient_rms)
        peak = round(self.peak_rms)

        if not self.speech_detected:
            if self.reason in (
                StopDecision.STARTUP_TIMEOUT,
                StopDecision.MAX_DURATION,
            ):
                if self.peak_rms > (self.effective_threshold or self.threshold):
                    # Loud frames existed but never enough in a row: a click, a
                    # door, or speech that was too short for the onset rule.
                    return (
                        f"Heard brief loud audio (peak {peak} RMS) but no "
                        f"continuous speech, so nothing was transcribed. If you "
                        f"did speak, try again and hold the sentence."
                    )
                if ambient >= self.threshold * 0.75:
                    return (
                        f"Your microphone idles at about {ambient} RMS, close to "
                        f"the {threshold} speech threshold, so speech could not "
                        f"be separated from the background. Set "
                        f"speech.silence_threshold above {ambient} (for example "
                        f"{max(round(ambient * 1.5), threshold + 100)})."
                    )
                return (
                    f"No speech above the {threshold} RMS threshold was heard "
                    f"in {self.duration_seconds:.1f}s (ambient about {ambient} "
                    f"RMS). If you did speak, lower speech.silence_threshold "
                    f"(for example {max(50, round(peak * 0.6))})."
                )
            return ""

        if self.reason == StopDecision.MAX_DURATION:
            if self.transient_frames and self.ambient_rms < self.threshold * 0.5:
                return (
                    f"The {self.duration_seconds:.1f}s capture reached its time "
                    f"limit after {self.transient_frames} isolated loud frame(s); "
                    f"background averaged {ambient} RMS and peak audio was "
                    f"{peak} RMS. This does not indicate continuous loud input."
                )
            target = max(round(self.threshold * 1.5), 700)
            return (
                f"The recording ran to its {self.duration_seconds:.1f}s ceiling "
                f"because the input never dropped below the {threshold} RMS "
                f"threshold (peak {peak} RMS). If you were not speaking the "
                f"whole time, the input level is too high: set "
                f"speech.silence_threshold above the background (try {target})."
            )
        return ""


class SilenceTracker:
    """Per-frame speech decision plus the start/stop policy for one capture.

    One instance per capture. ``process`` is the only mutator, so the loop in a
    caller is::

        decision = tracker.process(payload)
        if decision.stop:
            break
        ...
        report = tracker.report()

    Parameters
    ----------
    chunk_seconds:
        Duration of one frame, used to turn the time-based limits into frame
        counts. Callers already know it (chunk size / sample rate).
    threshold:
        Raw-int16 RMS above which a frame is speech.
    onset_frames:
        Consecutive loud frames required before speech is *confirmed*. ``1``
        reproduces the old behaviour exactly; ``2`` ignores single-frame
        transients.
    trailing_silence_seconds:
        How long the level must stay under the threshold after speech before the
        capture ends.
    startup_silence_seconds:
        Give up if speech never starts within this long.
    max_seconds:
        Hard ceiling regardless of level.
    min_speech_seconds:
        Minimum duration of loud audio required before speech is confirmed.
        ``0`` (the default) confirms on ``onset_frames`` alone, preserving the
        original tracker contract. Callers that hand audio to STT set a small
        positive value so a two-frame click (128 ms at 64 ms frames) cannot be
        confirmed as an utterance and then transcribed as an empty result.
    adaptive_threshold:
        When ``True`` the configured *threshold* is a ceiling, not a fixed
        gate. Once a few quiet frames have measured the room, speech onset and
        release use a floor a few times above the tracked ambient noise level
        (never above the configured threshold). The noise floor keeps adapting
        from quiet frames during the capture, so intermittent room noise cannot
        hold the trailing-silence timer open while quiet continuation above the
        floor still counts as speech. The release gate is deliberately *not*
        lowered below the onset gate: that let noise reset the timer forever.
        Default ``False`` keeps the fixed-threshold contract every existing
        caller and test relies on.
    sample_rate, channels, source_sample_rate, source_channels:
        Descriptive format metadata copied into :meth:`report`. They never
        influence the decision.
    """

    def __init__(
        self,
        *,
        chunk_seconds: float,
        threshold: float = DEFAULT_SILENCE_THRESHOLD,
        onset_frames: int = 1,
        trailing_silence_seconds: float = 1.5,
        startup_silence_seconds: float = 5.0,
        max_seconds: float = 30.0,
        min_speech_seconds: float = 0.0,
        adaptive_threshold: bool = False,
        sample_rate: int = 0,
        channels: int = 1,
        source_sample_rate: int = 0,
        source_channels: int = 1,
    ) -> None:
        if chunk_seconds <= 0:
            raise ValueError("chunk_seconds must be positive")
        if threshold < 0:
            raise ValueError("threshold must be non-negative")
        if onset_frames < 1:
            raise ValueError("onset_frames must be at least 1")
        if trailing_silence_seconds < 0 or startup_silence_seconds < 0:
            raise ValueError("silence windows must be non-negative")
        if max_seconds <= 0:
            raise ValueError("max_seconds must be positive")
        if min_speech_seconds < 0:
            raise ValueError("min_speech_seconds must be non-negative")

        self._chunk_seconds = float(chunk_seconds)
        self._threshold = float(threshold)
        self._onset_frames = int(onset_frames)
        self._min_speech_seconds = float(min_speech_seconds)
        self._adaptive = bool(adaptive_threshold)
        self._sample_rate = int(sample_rate or 0)
        self._channels = int(channels or 1)
        self._source_sample_rate = int(source_sample_rate or 0)
        self._source_channels = int(source_channels or 1)
        #: Release floor used after speech is confirmed. Before confirmation it
        #: equals the onset threshold; with adaptive gating it is lowered at
        #: the moment of confirmation using the ambient measured so far.
        self._release_threshold = self._threshold
        self._effective_threshold = self._threshold
        # Consecutive loud frames needed to confirm the *initial* onset. When
        # min_speech_seconds is set this is larger than the hysteresis onset,
        # so a short click stays an unconfirmed transient instead of speech.
        self._confirm_frames = max(
            self._onset_frames,
            int(math.ceil(self._min_speech_seconds / self._chunk_seconds - 1e-9)),
        )
        self._silence_chunks = max(
            1, int(trailing_silence_seconds / self._chunk_seconds)
        )
        self._startup_chunks = max(
            1, int(startup_silence_seconds / self._chunk_seconds)
        )
        self._max_chunks = max(1, int(max_seconds / self._chunk_seconds))

        self._frames = 0
        self._loud_run = 0
        self._silence_run = 0
        self._speech = False
        self._speech_frames = 0
        #: Onset/endpoint marks (1-based frame numbers) for the privacy-safe
        #: capture report. ``_onset_frame`` is the first loud frame of the run
        #: that confirmed speech; ``_last_speech_frame`` is the last frame
        #: counted as speech. Both stay zero/None without confirmed speech.
        self._onset_frame: Optional[int] = None
        self._last_speech_frame = 0
        self._peak = 0.0
        self._ambient_total = 0.0
        self._ambient_frames = 0
        self._transient_frames = 0
        #: Smoothed background RMS from quiet frames, updated throughout the
        #: capture (not only before speech). ``None`` until the first quiet
        #: frame calibrates it.
        self._noise_floor: Optional[float] = None
        #: Minimum and count of quiet frames during the short bootstrap that
        #: precedes exponential smoothing (see ``_NOISE_BOOTSTRAP_FRAMES``).
        self._noise_bootstrap_min: Optional[float] = None
        self._noise_bootstrap_count = 0

    # -- introspection ------------------------------------------------------

    @property
    def threshold(self) -> float:
        return self._threshold

    @property
    def speech_detected(self) -> bool:
        return self._speech

    @property
    def frames(self) -> int:
        return self._frames

    @property
    def speech_seconds(self) -> float:
        """Duration of loud audio that formed the utterance.

        Counts loud frames (including the onset run) rather than every frame
        read: trailing silence is part of the buffer but not part of what the
        user said. Callers use this to reject a click or door slam without
        also rejecting a genuinely short spoken word.
        """
        return self._speech_frames * self._chunk_seconds

    # -- decision -----------------------------------------------------------

    def _dynamic_threshold(self, *, ambient_multiple: float) -> float:
        """Ambient-calibrated gate, never above the configured threshold.

        With no quiet frame measured yet the configured threshold is used, so a
        loud room cannot be mistaken for speech before calibration. The floor
        is derived from the measured room, not from the configured value:
        tying it to ``threshold * 0.25`` kept a 500-RMS configuration at a
        125-RMS gate, which is still above quiet laptop-mic speech.
        """
        if self._noise_floor is None:
            if self._ambient_frames <= 0:
                return self._threshold
            ambient = self._ambient_total / self._ambient_frames
        else:
            ambient = self._noise_floor
        floor = max(ambient * ambient_multiple, _ADAPTIVE_MIN_THRESHOLD)
        return min(self._threshold, floor)

    def _observe_noise(self, rms: float) -> None:
        """Fold one quiet frame into the smoothed background level.

        The first few quiet frames seed the floor with their minimum rather
        than trusting a single sample: one transient frame at capture start
        must not hold the adaptive gate above quiet speech while the EMA
        slowly decays back to the room's actual level.
        """
        if self._noise_bootstrap_count < _NOISE_BOOTSTRAP_FRAMES:
            self._noise_bootstrap_count += 1
            if self._noise_bootstrap_min is None:
                self._noise_bootstrap_min = rms
            else:
                self._noise_bootstrap_min = min(self._noise_bootstrap_min, rms)
            self._noise_floor = self._noise_bootstrap_min
            return
        self._noise_floor = (
            (1.0 - _NOISE_FLOOR_ALPHA) * self._noise_floor
            + _NOISE_FLOOR_ALPHA * rms
        )

    def process(self, payload: bytes) -> StopDecision:
        """Classify one frame and say whether the capture should end."""
        self._frames += 1
        rms = rms_int16(payload)
        self._peak = max(self._peak, rms)
        if self._adaptive:
            frame_threshold = self._dynamic_threshold(ambient_multiple=2.5)
            if self._speech:
                self._release_threshold = frame_threshold
            self._effective_threshold = min(self._effective_threshold, frame_threshold)
        else:
            frame_threshold = self._threshold
        loud = rms > frame_threshold
        if self._adaptive and not loud:
            # Noise is whatever sits below the gate. Updating it after onset
            # as well as before is what stops a noisy room from holding the
            # trailing-silence timer open until the capture ceiling.
            self._observe_noise(rms)

        self._classify(rms, loud)

        # A completed utterance is reported as speech-then-silence even when it
        # lands on the final allowed frame. Checking the ceiling first turned a
        # perfectly normal ending into MAX_DURATION and made the diagnosis claim
        # the input "never dropped below the threshold", which was false.
        if self._speech and self._silence_run >= self._silence_chunks:
            return StopDecision(True, StopDecision.SPEECH_THEN_SILENCE)
        if self._frames >= self._max_chunks:
            return StopDecision(True, StopDecision.MAX_DURATION)
        # Do not declare "speech never started" while a loud onset is still being
        # counted: with a one-frame startup window, frame 1 of a two-frame onset
        # would otherwise time out before frame 2 could confirm it.
        if (
            not self._speech
            and self._frames >= self._startup_chunks
            and self._loud_run == 0
        ):
            return StopDecision(True, StopDecision.STARTUP_TIMEOUT)
        return StopDecision(False)

    def _classify(self, rms: float, loud: bool) -> None:
        if loud:
            self._loud_run += 1
            if not self._speech:
                if self._loud_run >= self._confirm_frames:
                    self._speech = True
                    self._silence_run = 0
                    # The onset run is the ``_confirm_frames`` consecutive loud
                    # frames that ended on this one; record where it began so
                    # the report can state speech onset time separately from
                    # the trailing silence that ended the capture.
                    self._onset_frame = max(
                        1, self._frames - self._confirm_frames + 1
                    )
                    self._last_speech_frame = self._frames
                    # The whole onset run is part of the utterance, not a
                    # transient: sustained loud input must never be reported
                    # as "isolated loud frames".
                    self._speech_frames += self._confirm_frames
                    # The release gate is the same noise-calibrated gate as
                    # onset: quiet continuation above it stays speech, while a
                    # lowered release floor would let room noise reset the
                    # trailing-silence timer indefinitely.
                # Until speech is confirmed these frames are a pending onset,
                # not isolated transients. The quiet branch below counts them
                # only when the run never reaches the confirmation count.
                return
            if self._loud_run >= self._onset_frames:
                # A resumed utterance counts its whole onset run, so the
                # pending loud frames before confirmation are not lost from
                # ``speech_seconds`` either.
                if self._loud_run == self._onset_frames:
                    self._speech_frames += self._onset_frames
                else:
                    self._speech_frames += 1
                self._silence_run = 0
                self._last_speech_frame = self._frames
            else:
                # Hysteresis after onset too: one click during a pause cannot
                # restart the trailing-silence timer. It becomes a measured
                # transient only if quiet audio breaks the run below onset.
                self._silence_run += 1
            return

        # Before confirmation every loud frame in the run is still pending. A
        # run that confirmed speech was already credited to ``speech_frames``
        # and must not also be counted as transient on the quiet frame after it.
        if not self._speech:
            self._transient_frames += self._loud_run
            self._loud_run = 0
            # Ambient is measured only before speech is confirmed, so a loud
            # utterance cannot inflate the number reported to the user.
            self._ambient_total += rms
            self._ambient_frames += 1
            return
        pending = (
            self._loud_run if self._loud_run < self._onset_frames else 0
        )
        self._loud_run = 0
        if pending:
            self._transient_frames += pending
        self._silence_run += 1

    # -- report -------------------------------------------------------------

    def report(self, reason: Optional[str] = None) -> CaptureReport:
        """Summarise the capture. ``reason`` defaults to "ended by the caller"."""
        ambient = (
            self._ambient_total / self._ambient_frames if self._ambient_frames else 0.0
        )
        if self._speech and self._onset_frame is not None:
            speech_onset_s = max(0, self._onset_frame - 1) * self._chunk_seconds
            speech_end_s = self._last_speech_frame * self._chunk_seconds
            trailing_silence_s = (
                max(0, self._frames - self._last_speech_frame) * self._chunk_seconds
            )
        else:
            speech_onset_s = 0.0
            speech_end_s = 0.0
            trailing_silence_s = 0.0
        return CaptureReport(
            frames=self._frames,
            chunk_seconds=self._chunk_seconds,
            speech_detected=self._speech,
            ambient_rms=ambient,
            peak_rms=self._peak,
            threshold=self._threshold,
            reason=reason or "",
            transient_frames=self._transient_frames,
            sample_rate=self._sample_rate,
            channels=self._channels,
            source_sample_rate=self._source_sample_rate,
            source_channels=self._source_channels,
            effective_threshold=self._effective_threshold if self._adaptive else 0.0,
            speech_onset_s=speech_onset_s,
            speech_end_s=speech_end_s,
            trailing_silence_s=trailing_silence_s,
        )


__all__ = [
    "CaptureReport",
    "DEFAULT_CAPTURE_ONSET_FRAMES",
    "DEFAULT_SILENCE_THRESHOLD",
    "INT16_SCALE",
    "SilenceTracker",
    "StopDecision",
    "iter_int16",
    "normalized_rms",
    "rms_int16",
]
