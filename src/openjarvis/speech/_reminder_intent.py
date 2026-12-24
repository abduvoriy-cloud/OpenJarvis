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


__all__ = ["parse_reminder_request"]
