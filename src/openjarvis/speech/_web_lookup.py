"""Give voice questions a fast path to the web.

Why not the ReAct agent: it was measured at 66-98 s end to end on this host for
a single search, because it caps generation at 1024 tokens and does not stream.
That is unusable when the user is standing in front of the machine waiting for
an answer.

This module takes the opposite trade: a keyword heuristic decides "this needs
the world's current state", one tool call fetches it, and one short LLM call
summarises it for speech. It cannot do multi-hop research, and it does not try
to -- it answers "who won last night", not "compare three sources".

The heuristic is deliberately conservative. Firing a search on every question
would make ordinary conversation slower and noisier, so a question only
triggers a search when it contains a time-sensitive or factual cue ("today",
"latest", "who won") and is not an obvious personal or procedural request.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: Cues that a question is about the world's *current* state. These are the
#: only cases where searching genuinely beats the local model, which already
#: knows static facts (capitals, heights, dates in the past).
#:
#: Measured rationale: "What is the capital of Iceland?" took 10.94 s with a
#: search and 0.66 s without, and the searched answer was no better. Static
#: knowledge must stay local; searching it is pure latency.
_TIME_SENSITIVE = (
    "today", "tonight", "yesterday", "tomorrow", "this week", "this month",
    "this year", "right now", "currently", "latest", "recent", "recently",
    "current", "breaking", "just happened", "update", "news", "live",
)
_CURRENT_STATE = (
    "weather", "forecast", "temperature outside", "stock", "share price",
    "exchange rate", "score", "who won", "election results", "release date",
    "how much does .* cost now", "is .* open", "traffic",
)
_EXPLICIT = (
    "search the web", "search for", "search online", "look up", "google",
    "look online", "find out", "check online", "on the internet",
)

#: Requests that are about the user, the machine, or the conversation. A web
#: search cannot answer these, and firing one would be pure latency.
_NOT_SEARCHABLE = re.compile(
    r"^\s*(what time is it|what'?s the time|what day is it|what'?s the date|"
    r"set a timer|remind me|play |pause|stop|open |close |take a screenshot|"
    r"what can you do|who are you|are you (there|awake)|thank you|thanks|"
    r"good (morning|night|evening)|how are you)\b",
    re.IGNORECASE,
)

@dataclass(frozen=True, slots=True)
class SearchDecision:
    """Whether to search, and why. The reason goes into the prompt."""

    needed: bool
    reason: str = ""

    def __bool__(self) -> bool:
        return self.needed


def should_search(text: str) -> SearchDecision:
    """Decide from the wording alone whether *text* needs the web.

    Pure and cheap: no model, no I/O. Kept separate from the fetch so the rule
    can be tested without mocking a network.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return SearchDecision(False)
    if _NOT_SEARCHABLE.match(cleaned):
        return SearchDecision(False)

    lowered = cleaned.lower()
    for phrase in _EXPLICIT:
        if phrase in lowered:
            return SearchDecision(True, f"asked to {phrase}")

    for cue in _TIME_SENSITIVE:
        if re.search(rf"\b{re.escape(cue)}\b", lowered):
            return SearchDecision(True, f"time-sensitive wording {cue!r}")

    for cue in _CURRENT_STATE:
        if re.search(cue, lowered):
            return SearchDecision(True, f"question about current state ({cue})")

    return SearchDecision(False)


def _format_results(result: Any, *, max_chars: int = 3000) -> str:
    """Flatten a ToolResult into prompt text, keeping it short."""
    content = getattr(result, "content", "") or ""
    # Web results are markdown with "---" separators. For speech the model only
    # needs the substance, so collapse runs of blank lines.
    content = re.sub(r"\n{3,}", "\n\n", content).strip()
    if len(content) > max_chars:
        content = content[:max_chars].rsplit(" ", 1)[0] + " ..."
    return content


def summarize_prompt(question: str, results: str) -> str:
    """Prompt for turning web results into one or two spoken sentences."""
    return (
        "Answer the question using only the search results below. "
        "Reply in one or two short spoken sentences. No markdown, no lists, "
        "no links. If the results do not contain the answer, say so plainly "
        "instead of guessing.\n\n"
        f"Question: {question}\n\n"
        f"Search results:\n{results}"
    )


class WebLookup:
    """Run one web search and turn it into spoken-answer material."""

    def __init__(self, tool: Any = None, *, max_chars: int = 3000) -> None:
        self._tool = tool
        self._max_chars = max_chars

    def _resolve_tool(self) -> Optional[Any]:
        if self._tool is not None:
            return self._tool
        try:
            from openjarvis.tools.web_search import WebSearchTool

            self._tool = WebSearchTool()
        except Exception:  # noqa: BLE001 - search is optional, never fatal
            logger.debug("web search tool unavailable", exc_info=True)
            return None
        return self._tool

    def fetch(self, question: str) -> Optional[str]:
        """Return usable result text, or ``None`` when there is nothing to add.

        Never raises: a voice turn must still answer offline. A failed search is
        reported to the caller as ``None`` so it can fall back to the model's own
        knowledge rather than telling the user "search error: ...".
        """
        tool = self._resolve_tool()
        if tool is None:
            return None
        try:
            result = tool.execute(query=question)
        except Exception:  # noqa: BLE001 - see docstring
            # The question is user speech: never write it to logs.
            logger.warning("web lookup failed")
            return None

        if not getattr(result, "success", False):
            logger.info("web lookup returned no usable result")
            return None

        text = _format_results(result, max_chars=self._max_chars)
        # "No results found." is a success with nothing in it. A model told to
        # "use only these results" would then answer from an empty page.
        if len(text) < 40:
            return None
        return text


__all__ = [
    "SearchDecision",
    "WebLookup",
    "should_search",
    "summarize_prompt",
]
