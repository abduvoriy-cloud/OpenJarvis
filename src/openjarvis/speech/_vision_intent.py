"""Deterministic "what is on my screen" fast path for voice mode.

Like the open-app fast path, this recognises only an explicit request to look
at the current screen. Ordinary questions and conversation return ``None`` and
are answered by the local language model as before. When recognised, the
question is passed to the existing local-only ``VisionService`` (capture ->
OCR -> local Ollama vision model), so the spoken answer is tied to what the
screen actually showed instead of a model guess.
"""

from __future__ import annotations

import re
from typing import Optional

_LEADING_WAKE_RE = re.compile(
    r"^(?:hey|ok|okay)?\s*jarvis\b[\s,;:.\-]*", re.IGNORECASE
)
_POLITE_PREFIX_RE = re.compile(
    r"^(?:please\s+|kindly\s+|can you\s+|could you\s+|would you\s+|will you\s+|"
    r"i want you to\s+|i'd like you to\s+|go ahead and\s+|just\s+)+",
    re.IGNORECASE,
)
_TRAILING_NOISE_RE = re.compile(
    r"\s+(?:right now|now|for me|please)$", re.IGNORECASE
)

_DEFAULT_SCREEN_QUESTION = (
    "Describe what is visible on the screen, including the active window and "
    "any important text."
)

#: "what's on my screen", "what is my screen showing", "what do you see on screen"
_WHAT_ON_SCREEN_RE = re.compile(
    r"^(?:what(?:'s|s|\s+is|\s+are)?|what\s+does)\s+"
    r"(?:currently\s+|right\s+now\s+)?"
    r"(?:(?:my|the)\s+screen\s+(?:showing|show|saying|say)|"
    r"(?:on|showing\s+on)\s+(?:my\s+|the\s+)?screen)\b"
    r"(?P<rest>.*)$",
    re.IGNORECASE,
)
_WHAT_DO_YOU_SEE_RE = re.compile(
    r"^what\s+(?:do\s+you|can\s+you)\s+see\s+(?:on\s+)?(?:my\s+|the\s+)?"
    r"screen\b(?P<rest>.*)$",
    re.IGNORECASE,
)
#: "look at my screen", "read my screen and tell me ...", "describe the screen"
_SCREEN_VERB_RE = re.compile(
    r"^(?:look\s+at|check|see|read|describe|analy[sz]e|explain|tell\s+me\s+about)"
    r"\s+(?:what(?:'s|s|\s+is)?\s+(?:on\s+)?)?"
    r"(?:my\s+|the\s+)?screen\b(?P<rest>.*)$",
    re.IGNORECASE,
)
_READ_SCREEN_RE = re.compile(
    r"^(?:read|show)\s+me\s+(?:what(?:'s|s|\s+is)?\s+on\s+)?(?:my\s+|the\s+)?"
    r"screen\b(?P<rest>.*)$",
    re.IGNORECASE,
)
_FOLLOW_UP_RE = re.compile(
    r"^(?:and\s+|,\s*)?(?:tell\s+me|say|answer|explain)\s+(?P<ask>.+)$",
    re.IGNORECASE,
)
_IMPERATIVE_RE = re.compile(
    r"^(?:read|check|see|find|look\s+at|describe|analy[sz]e)\b", re.IGNORECASE
)


def _question_from_rest(rest: str, default: str) -> str:
    cleaned = " ".join((rest or "").strip(" \t\r\n.,;:!?\"'").split())
    if not cleaned:
        return default
    cleaned = re.sub(r"^(?:and\s+|,\s*)", "", cleaned, flags=re.IGNORECASE)
    match = _FOLLOW_UP_RE.match(cleaned)
    ask = (match.group("ask") if match else cleaned).strip(" \t\r\n.,;:!?\"'")
    if not ask:
        return default
    if _IMPERATIVE_RE.match(ask):
        return ask
    # A short follow-up like "the error message" becomes a full visual task
    # instead of a context-free fragment.
    if len(ask.split()) <= 6 and not re.match(
        r"^(?:what|which|who|where|when|why|how|is|are|does|do|can|did|has|have)\b",
        ask,
        re.IGNORECASE,
    ):
        return f"On the screen, {ask}."
    return ask


def parse_screen_question(text: str) -> Optional[str]:
    """Return the visual question for an explicit screen request, else ``None``."""
    if not isinstance(text, str):
        return None
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None
    cleaned = _LEADING_WAKE_RE.sub("", cleaned).strip(" \t\r\n.,;:!?\"'")
    cleaned = _POLITE_PREFIX_RE.sub("", cleaned).strip(" \t\r\n.,;:!?\"'")
    # Remove trailing time/filler words before matching the command shape.
    for _ in range(2):
        trimmed = _TRAILING_NOISE_RE.sub("", cleaned).strip(" \t\r\n.,;:!?\"'")
        if trimmed == cleaned:
            break
        cleaned = trimmed
    if not cleaned:
        return None

    for pattern in (
        _WHAT_ON_SCREEN_RE,
        _WHAT_DO_YOU_SEE_RE,
        _SCREEN_VERB_RE,
        _READ_SCREEN_RE,
    ):
        match = pattern.match(cleaned)
        if match:
            return _question_from_rest(
                match.groupdict().get("rest", ""), _DEFAULT_SCREEN_QUESTION
            )
    return None


__all__ = ["parse_screen_question"]
