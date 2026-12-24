"""Privacy-safe structured diagnostics for the voice pipeline.

Mission 3 needs to answer "where did the voice turn break?" from a real run
without recording anything the user said. This module writes one JSON object
per line to ``<openjarvis-home>/run/voice-diagnostics.jsonl`` and refuses
anything outside an explicit allow-list of numeric/enumerated fields. There is
no field for a transcript, an audio buffer, a prompt or a reply, so a caller
cannot accidentally persist speech by passing an extra keyword.

What is recorded (all measured, none derived from audio content):

* event timestamps (``ts``),
* wake detector score (``wake_score``),
* capture duration, peak/ambient RMS, sample rate/channels, source format,
  configured/effective threshold and the VAD decision (``speech_detected`` /
  ``capture_reason``),
* STT duration and coarse transcript category (successful/empty/error),
* measurements of the exact audio handed to STT: input/output sample rates,
  duration, encoding/channels, peak/RMS amplitude, non-silent duration,
  trimming duration, inference duration, detected-segment count and a coarse
  error category (never transcript text or samples),
* stop-command classification (stop/exit/wake_phrase/none),
* barge-in stage/status and measurements (gate RMS, effective threshold,
  speech/audio duration, STT duration, coarse transcript category and match
  reason; never the transcript text),
* LLM and TTS execution status (completed/skipped/failed/interrupted),
* the reply's timing split: time from the LLM request to the first spoken
  chunk (``first_audio_ms``), the TTS stage's total synthesis time
  (``synth_ms``) and player time (``playback_ms``), and which TTS sub-stage
  raised on failure (``tts_error_stage``: synth/playback),
* Mission 9a monotonic latency marks (all durations, never text or audio):
  wake detection to confirmation finished (``wake_to_confirm_ms``) and to the
  capture window opening (``wake_to_capture_ms``), capture speech onset and
  end relative to capture start plus measured trailing silence
  (``capture_speech_onset_s``, ``capture_speech_end_s``,
  ``capture_trailing_silence_s``), the estimated prompt token count
  (``prompt_tokens``), time from the LLM request to its first token
  (``llm_ttft_ms``), first-chunk synthesis time
  (``tts_first_chunk_ms``), time from the first chunk to the audio player
  starting (``player_start_ms``), and the derived first-audible estimate
  (``first_audible_est_ms``),
* startup warm-up durations per stage (``warmup_stage``: tts/stt/llm,
  ``warmup_ms``, ``warmup_status``: completed/failed/timeout/skipped), and
* session-level loop counters.

Writing is best-effort: a diagnostics problem must never fail a voice turn.
The log is bounded by rotation (one previous generation kept).
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from openjarvis.core.paths import get_config_dir

DIAGNOSTICS_FILENAME = "voice-diagnostics.jsonl"
DEFAULT_MAX_BYTES = 256 * 1024

#: Keys allowed in a record. Additions here are the only way anything can be
#: persisted, which keeps the privacy boundary in one reviewable place.
SAFE_FIELDS = frozenset(
    {
        "session_id",
        "event",
        "ts",
        "turn_id",
        "wake_score",
        "capture_duration_s",
        "capture_peak_rms",
        "capture_ambient_rms",
        "capture_sample_rate",
        "capture_channels",
        "capture_source_sample_rate",
        "capture_source_channels",
        "capture_threshold",
        "capture_effective_threshold",
        "capture_reason",
        "empty_reason",
        "speech_detected",
        "stt_ms",
        "stt_status",
        "input_sample_rate",
        "output_sample_rate",
        "stt_audio_sample_rate",
        "stt_audio_channels",
        "stt_audio_dtype",
        "stt_audio_duration_s",
        "stt_audio_peak",
        "stt_audio_rms",
        "stt_audio_non_silent_s",
        "stt_trim_duration_s",
        "stt_segment_count",
        "stt_inference_ms",
        "stt_error_category",
        "transcript_category",
        "stop_classification",
        "barge_stage",
        "barge_status",
        "barge_speech_seconds",
        "barge_audio_duration_s",
        "barge_peak_rms",
        "barge_ambient_rms",
        "barge_effective_threshold",
        "barge_stt_ms",
        "barge_match_reason",
        "barge_transcript_category",
        "barge_transcript_hint",
        "barge_transcript_tokens",
        "barge_echo_overlap",
        "barge_stop_applied",
        "wake_peak_score",
        "llm_status",
        "tts_status",
        "playback_status",
        "error_stage",
        "wakes",
        "turns_completed",
        "conversation_turns",
        "stop_commands",
        "exit_commands",
        "failures",
        "empty_captures",
        "empty_transcriptions",
        "input_gaps",
        "tts_ms",
        "reply_ms",
        "total_ms",
        "first_audio_ms",
        "synth_ms",
        "playback_ms",
        "tts_error_stage",
        "warmup_stage",
        "warmup_status",
        "warmup_ms",
        # Mission 9a: monotonic latency marks. Numeric only; there is still
        # no field that can carry speech, a prompt or generated text.
        "wake_to_confirm_ms",
        "wake_to_capture_ms",
        "capture_speech_onset_s",
        "capture_speech_end_s",
        "capture_trailing_silence_s",
        "prompt_tokens",
        "llm_ttft_ms",
        "tts_first_chunk_ms",
        "player_start_ms",
        "first_audible_est_ms",
    }
)

#: String fields are additionally constrained to a short token and stripped of
#: control characters. They are only ever assigned enumerated status values.
_STRING_FIELDS = frozenset(
    {
        "session_id",
        "event",
        "capture_reason",
        "empty_reason",
        "stt_status",
        "stt_audio_dtype",
        "stt_error_category",
        "transcript_category",
        "stop_classification",
        "barge_stage",
        "barge_status",
        "barge_match_reason",
        "barge_transcript_category",
        "barge_transcript_hint",
        "llm_status",
        "tts_status",
        "playback_status",
        "error_stage",
        "tts_error_stage",
        "warmup_stage",
        "warmup_status",
    }
)
_MAX_STRING = 80


def diagnostics_dir(directory: Optional[Path] = None) -> Path:
    if directory is not None:
        return Path(directory)
    return get_config_dir() / "run"


def diagnostics_path(directory: Optional[Path] = None) -> Path:
    return diagnostics_dir(directory) / DIAGNOSTICS_FILENAME


def _clean_value(key: str, value: Any) -> Any:
    if key in _STRING_FIELDS:
        text = str(value or "")
        cleaned = "".join(ch for ch in text if ch.isprintable())
        return cleaned[:_MAX_STRING]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value != value:  # NaN
            return 0.0
        return value
    return None


class VoiceDiagnosticsLog:
    """Append-only structured log with a hard field allow-list."""

    def __init__(
        self,
        *,
        directory: Optional[Path] = None,
        session_id: str = "",
        max_bytes: int = DEFAULT_MAX_BYTES,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.directory = diagnostics_dir(directory)
        self.session_id = str(session_id or "")[:64]
        self.max_bytes = max(1024, int(max_bytes))
        self._clock = clock
        self._lock = threading.Lock()
        self.last_error = ""

    @property
    def path(self) -> Path:
        return diagnostics_path(self.directory)

    def record(self, event: str, **fields: Any) -> Optional[dict[str, Any]]:
        """Persist one privacy-safe record. Returns what was written, if any."""
        payload: dict[str, Any] = {
            "event": str(event or "")[:64],
            "ts": round(float(self._clock()), 3),
        }
        if self.session_id:
            payload["session_id"] = self.session_id
        for key, value in fields.items():
            if key not in SAFE_FIELDS:
                continue
            cleaned = _clean_value(key, value)
            if cleaned is not None:
                payload[key] = cleaned
        try:
            line = json.dumps(payload, sort_keys=True, separators=(",", ":"))
            with self._lock:
                self.directory.mkdir(parents=True, exist_ok=True)
                target = self.path
                try:
                    if target.exists() and target.stat().st_size >= self.max_bytes:
                        backup = target.with_name(target.name + ".1")
                        try:
                            os.replace(target, backup)
                        except OSError:
                            target.write_text("", encoding="utf-8")
                except OSError:
                    pass
                with target.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            self.last_error = ""
            return payload
        except (OSError, TypeError, ValueError) as exc:
            # Diagnostics must never break voice mode.
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None


__all__ = [
    "DEFAULT_MAX_BYTES",
    "DIAGNOSTICS_FILENAME",
    "SAFE_FIELDS",
    "VoiceDiagnosticsLog",
    "diagnostics_dir",
    "diagnostics_path",
]
