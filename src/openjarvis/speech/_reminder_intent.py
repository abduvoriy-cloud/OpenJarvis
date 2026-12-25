"""Deterministic "remind me" fast path for voice mode.

Why not just ask the model
--------------------------
The voice loop answers with a single engine call. A 2B model on this hardware
takes tens of seconds to run a tool-calling ReAct loop, and the spoken result
would be whatever the model claims rather than what the store actually holds.
"Remind me to call the plumber at six" is a *structured* request: it has a
recognisable shape and a local tool that either created the row or did not.
Parsing it here makes the action instant and makes the confirmation true.

Scope
-----
Only explicit reminder phrasing is handled. Anything else returns ``None`` and
is answered by the model exactly as before, so this cannot silently swallow an
ordinary question such as "remind me what you said about the budget".
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

# Triggers at the start of an utterance. Ordered longest-first so
# "set a reminder to" is not clipped by "remind me".
_TRIGGERS = (
    "please set a reminder to",
    "please remind me to",
    "set a reminder to",
    "set a reminder for",
    "remind me to",
    "remind me",
)

# Words that introduce the time part. The marker itself is kept when retrying
# because "in 10 minutes" is only valid with "in".
_MARKER_RE = re.compile(
    r"\s+(?:at|by|around|in|on|tomorrow|tonight)\b", re.IGNORECASE
)

_TRAILING = " \t\r\n.,;:!?\"'`"

# The wake phrase is normally consumed before the command is captured, but STT
# sometimes carries it in ("Hey Jarvis, remind me..."). Dropping it here costs
# nothing and keeps the fast path working on the transcript it really gets.
_LEADING_WAKE_RE = re.compile(
    r"^(?:hey|ok|okay)?\s*jarvis\b[\s,;:.\-–—]*", re.IGNORECASE
)

# An utterance starting with these is a question or a meta request, not a
# command to create something. "remind me to ask ..." is still a command, so
# these only match immediately after the trigger.
_NOT_A_COMMAND = (
    "what",
    "when",
    "whether",
    "how",
    "why",
    "who",
    "if i",
    "that i",
)


def _strip_trigger(text: str) -> Optional[str]:
    lowered = text.lower()
    for trigger in _TRIGGERS:
        if lowered.startswith(trigger):
            return text[len(trigger):].strip(_TRAILING)
    return None


def parse_reminder_request(text: str) -> Optional[Tuple[str, str]]:
    """Return ``(what, when)`` for an explicit reminder request, else ``None``."""
    if not isinstance(text, str):
        return None
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None
    cleaned = _LEADING_WAKE_RE.sub("", cleaned).strip(_TRAILING)
    if not cleaned:
        return None

    body = _strip_trigger(cleaned)
    if body is None:
        return None

    lowered = body.lower()
    for negative in _NOT_A_COMMAND:
        if lowered.startswith(negative):
            return None
    if not body:
        return None

    from openjarvis.tools.reminder_tools import resolve_when

    # Walk the time markers from the *earliest* one: "call the plumber tomorrow
    # at 7:30 am" must keep "tomorrow", while "call Sam at the office at 6pm"
    # has to fall through to the last marker because "at the office at 6pm" is
    # not a time. ``body`` is prefixed with a space so a marker at position 0
    # still matches the leading ``\s+``.
    for match in _MARKER_RE.finditer(" " + body):
        start = match.start()
        with_marker = body[start:].strip(_TRAILING)
        without_marker = body[match.end() - 1 :].strip(_TRAILING)
        what = body[:start].strip(_TRAILING)
        if not what:
            continue
        for candidate in (with_marker, without_marker):
            if not candidate:
                continue
            try:
                resolve_when(candidate)
            except ValueError:
                continue
            return what, candidate
    return None


# -- alarm parsing -----------------------------------------------------------

_ALARM_WORD_RE = re.compile(
    r"\b(?:alarms?|budilnik\w*|uyg['ʻ‘`’]?o\w*|uyqudan|wake\s*(?:me|up))\b",
    re.IGNORECASE,
)
_ALARM_QUESTION_PREFIXES = (
    "what",
    "when",
    "which",
    "how",
    "why",
    "who",
    "show",
    "list",
    "cancel",
    "delete",
    "remove",
    "stop",
    "disable",
    "turn off",
    "qanday",
    "qachon",
    "nechta",
    "qaysi",
    "ko'rsat",
    "koʻrsat",
    "bekor",
    "o'chir",
    "oʻchir",
)
_WAKE_WORD_RE = re.compile(
    r"\b(?:wake\s*(?:me|up)|uyg['ʻ‘`’]?o\w*|uyqudan)\b", re.IGNORECASE
)
_DAILY_WORD_RE = re.compile(
    r"\b(?:every\s*day|daily|each\s+day|har\s*kuni|harkuni)\b", re.IGNORECASE
)
_ALARM_REL_TIME_RE = re.compile(
    r"\bin\s+\d+(?:\.\d+)?\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\b",
    re.IGNORECASE,
)
_ALARM_CLOCK_RE = re.compile(
    r"(?:(?P<day>tomorrow|today|ertaga|bugun)\s+)?"
    r"(?:(?P<prep>at|soat)\s+)?"
    r"(?P<clock>\d{1,2}(?::\d{2})?\s*(?:am|pm)?)"
    r"(?:\s*(?P<tail>da|ga|gacha))?\b",
    re.IGNORECASE,
)

_DAY_WORDS = {"ertaga": "tomorrow", "bugun": "today"}


def parse_alarm_request(text: str) -> Optional[Tuple[str, str, bool]]:
    """Return ``(when, label, daily)`` for an explicit alarm request, else None."""
    if not isinstance(text, str):
        return None
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None
    cleaned = _LEADING_WAKE_RE.sub("", cleaned).strip(_TRAILING)
    if not cleaned or cleaned.endswith("?"):
        return None
    if not _ALARM_WORD_RE.search(cleaned):
        return None
    lowered = cleaned.lower()
    if lowered.startswith(_ALARM_QUESTION_PREFIXES):
        return None
    if lowered.startswith(("remind me", "please remind me", "set a reminder", "eslat")):
        return None

    from openjarvis.tools.reminder_tools import resolve_when

    daily = bool(_DAILY_WORD_RE.search(cleaned))
    label = "Wake up" if _WAKE_WORD_RE.search(cleaned) else "Alarm"

    relative = _ALARM_REL_TIME_RE.search(cleaned)
    if relative and not daily:
        candidate = relative.group(0).strip()
        try:
            resolve_when(candidate)
        except ValueError:
            return None
        return candidate, label, False

    for match in _ALARM_CLOCK_RE.finditer(cleaned):
        clock = " ".join(match.group("clock").split())
        day = (match.group("day") or "").lower()
        prep = (match.group("prep") or "").lower()
        tail = (match.group("tail") or "").lower()
        explicit = bool(
            day
            or prep
            or tail
            or ":" in clock
            or re.search(r"\b(?:am|pm)\b", clock, re.IGNORECASE)
        )
        if not explicit:
            continue
        if daily:
            candidate = clock
        else:
            day_word = _DAY_WORDS.get(day, day)
            candidate = f"{day_word} {clock}".strip()
        try:
            resolve_when(candidate)
        except ValueError:
            continue
        return candidate, label, daily
    return None


__all__ = ["parse_alarm_request", "parse_reminder_request"]
