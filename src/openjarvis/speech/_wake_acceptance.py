"""Privacy-safe aggregation for the real-microphone wake acceptance protocol.

OJ-P8-M02 accepts wake/stop/barge-in behaviour on a real microphone that only
the owner can operate. This module never touches the microphone and never
persists audio or transcript text: it reads only the numeric and enumerated
fields written by :class:`~openjarvis.speech._voice_telemetry.VoiceDiagnosticsLog`
(``voice-diagnostics.jsonl``) and returns plain counts, rates and score
distributions for the acceptance table.

Definitions
-----------
* **wake trials** -- ``wake`` diagnostic events, one per detection with its
  ``wake_score``.
* **false-wake proxy** -- a ``turn`` record with ``speech_detected is False``
  and ``empty_reason == "capture"``: the wake fired and the capture window
  opened, yet no speech crossed the energy gate. This is a *proxy*: it cannot
  distinguish a false trigger from a user who stayed silent, so it is reported
  as a proxy and never as confirmed false wakes.
* **threshold sensitivity** -- how many observed real wake scores would have
  been rejected by candidate thresholds. Nothing is changed here: the shipped
  runtime default is 0.4 (bare "Jarvis" and "Hey Jarvis") and any override is
  an explicit per-session CLI flag.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

DEFAULT_WAKE_THRESHOLD = 0.55
CANDIDATE_THRESHOLDS = (0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7)

#: Enumerated status tokens copied from turn records. Values are sanitised to
#: short single tokens; free-form text can never pass this allow-list.
_TURN_ENUM_FIELDS = (
    "empty_reason",
    "capture_reason",
    "transcript_category",
    "error_stage",
    "stop_classification",
    "playback_status",
    "stt_status",
    "llm_status",
    "tts_status",
)

FALSE_WAKE_DEFINITION = (
    "turn record with speech_detected is False and empty_reason == 'capture' "
    "(wake fired, capture opened, no speech crossed the gate; proxy only)"
)


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _token(value: Any) -> str:
    """Short printable single token for an enumerated field (never text)."""
    if value is None:
        return ""
    text = "".join(ch for ch in str(value) if ch.isprintable())
    return "_".join(text.split())[:32]


def _stats(values: Iterable[float]) -> dict[str, Any]:
    ordered = sorted(v for v in values if v is not None)
    count = len(ordered)
    if count == 0:
        return {
            "count": 0,
            "min": None,
            "median": None,
            "mean": None,
            "max": None,
        }
    middle = count // 2
    if count % 2:
        median = ordered[middle]
    else:
        median = (ordered[middle - 1] + ordered[middle]) / 2.0
    return {
        "count": count,
        "min": round(ordered[0], 3),
        "median": round(median, 3),
        "mean": round(sum(ordered) / count, 3),
        "max": round(ordered[-1], 3),
    }


def threshold_sensitivity(
    scores: Iterable[float],
    thresholds: Iterable[float] = CANDIDATE_THRESHOLDS,
) -> list[dict[str, Any]]:
    """How many observed wake scores each candidate threshold would reject.

    A wake fires when ``score >= threshold``. Raising the threshold trades
    fewer false triggers for missed genuine wakes; this table quantifies the
    second half using the observed real scores only.
    """
    observed = [s for s in scores if s is not None]
    rows: list[dict[str, Any]] = []
    for threshold in thresholds:
        value = float(threshold)
        missed = sum(1 for score in observed if score < value)
        rows.append(
            {
                "threshold": value,
                "observed_wakes": len(observed),
                "would_miss": missed,
                "would_miss_pct": (
                    round(missed * 100.0 / len(observed), 2)
                    if observed
                    else None
                ),
            }
        )
    return rows


def load_wake_diagnostics(
    path: Path,
) -> tuple[list[dict[str, Any]], int]:
    """Read a diagnostics JSONL read-only; return ``(records, malformed)``."""
    records: list[dict[str, Any]] = []
    malformed = 0
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return records, malformed
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            malformed += 1
            continue
        if isinstance(record, dict):
            records.append(record)
        else:
            malformed += 1
    return records, malformed


def summarize_wake_diagnostics(
    records: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Aggregate privacy-safe wake/stop/barge-in statistics from records.

    Only numeric/enumerated diagnostic fields are read. No transcript, reply,
    prompt or audio field is read or copied, and session ids are reduced to a
    count.
    """
    events: dict[str, int] = {}
    sessions: set[str] = set()
    wake_scores: list[float] = []
    confirm_ms: list[float] = []
    capture_ms: list[float] = []
    turn_total = 0
    speech_true = 0
    speech_false = 0
    speech_unknown = 0
    enum_counts: dict[str, dict[str, int]] = {
        name: {} for name in _TURN_ENUM_FIELDS
    }
    error_turns = 0
    interrupted_turns = 0
    false_wake_proxy = 0
    stop_commands = 0
    exit_commands = 0
    wake_turns = 0
    sessions_with_failures = 0
    session_failures_total = 0
    session_records = 0
    records_total = 0

    for record in records:
        if not isinstance(record, Mapping):
            continue
        records_total += 1
        event = _token(record.get("event"))
        if not event:
            continue
        events[event] = events.get(event, 0) + 1
        session_id = record.get("session_id")
        if isinstance(session_id, str) and session_id:
            sessions.add(session_id)
        if event == "wake":
            score = _number(record.get("wake_score"))
            if score is not None:
                wake_scores.append(score)
        elif event == "wake_confirm":
            value = _number(record.get("wake_to_confirm_ms"))
            if value is not None:
                confirm_ms.append(value)
            value = _number(record.get("wake_to_capture_ms"))
            if value is not None:
                capture_ms.append(value)
        elif event == "turn":
            turn_total += 1
            detected = record.get("speech_detected")
            if detected is True:
                speech_true += 1
            elif detected is False:
                speech_false += 1
            else:
                speech_unknown += 1
            for name in _TURN_ENUM_FIELDS:
                token = _token(record.get(name))
                if name == "stop_classification" and token == "none":
                    wake_turns += 1
                bucket = enum_counts[name]
                bucket[token] = bucket.get(token, 0) + 1
            if _token(record.get("error_stage")):
                error_turns += 1
            if _token(record.get("playback_status")) == "interrupted":
                interrupted_turns += 1
            if _token(record.get("stop_classification")) == "stop":
                stop_commands += 1
            elif _token(record.get("stop_classification")) == "exit":
                exit_commands += 1
            if (
                detected is False
                and _token(record.get("empty_reason")) == "capture"
            ):
                false_wake_proxy += 1
        elif event == "session_end":
            session_records += 1
            failures = _number(record.get("failures"))
            if failures is not None:
                session_failures_total += int(failures)
                if failures > 0:
                    sessions_with_failures += 1

    wake_trials = len(wake_scores)
    below_default = sum(
        1 for score in wake_scores if score < DEFAULT_WAKE_THRESHOLD
    )
    return {
        "records_total": records_total,
        "sessions": len(sessions),
        "events": dict(sorted(events.items())),
        "wake_trials": wake_trials,
        "wake_scores": {
            **_stats(wake_scores),
            "default_threshold": DEFAULT_WAKE_THRESHOLD,
            "below_default_threshold": below_default,
        },
        "wake_confirm": {
            "count": max(len(confirm_ms), len(capture_ms)),
            "wake_to_confirm_ms": _stats(confirm_ms),
            "wake_to_capture_ms": _stats(capture_ms),
        },
        "turns": {
            "total": turn_total,
            "speech_detected_true": speech_true,
            "speech_detected_false": speech_false,
            "speech_detected_unknown": speech_unknown,
            "error_turns": error_turns,
            "interrupted_turns": interrupted_turns,
            "stop_classification": dict(
                sorted(enum_counts["stop_classification"].items())
            ),
            **{
                name: dict(sorted(enum_counts[name].items()))
                for name in _TURN_ENUM_FIELDS
                if name != "stop_classification"
            },
        },
        "stop_commands": stop_commands,
        "exit_commands": exit_commands,
        "wake_turns": wake_turns,
        "false_wake_proxy": {
            "definition": FALSE_WAKE_DEFINITION,
            "count": false_wake_proxy,
            "rate_of_wake_trials": (
                round(false_wake_proxy / wake_trials, 4)
                if wake_trials
                else None
            ),
            "pct_of_wake_trials": (
                round(false_wake_proxy * 100.0 / wake_trials, 2)
                if wake_trials
                else None
            ),
            "rate_of_turns": (
                round(false_wake_proxy / turn_total, 4)
                if turn_total
                else None
            ),
            "pct_of_turns": (
                round(false_wake_proxy * 100.0 / turn_total, 2)
                if turn_total
                else None
            ),
        },
        "threshold_sensitivity": threshold_sensitivity(wake_scores),
        "session_end": {
            "records": session_records,
            "with_failures": sessions_with_failures,
            "failures_total": session_failures_total,
        },
    }


__all__ = [
    "CANDIDATE_THRESHOLDS",
    "DEFAULT_WAKE_THRESHOLD",
    "FALSE_WAKE_DEFINITION",
    "load_wake_diagnostics",
    "summarize_wake_diagnostics",
    "threshold_sensitivity",
]
