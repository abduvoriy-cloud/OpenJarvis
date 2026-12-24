"""LLM-backed extraction of durable facts from a conversation turn.

The extractor takes a single (user, assistant) exchange and asks a small
local model to distill any long-term, user-specific facts worth remembering.
It is deliberately defensive: extraction runs on a background thread far from
the request path, so *any* failure — a dropped Ollama connection, a timeout, a
``BrokenPipeError`` when the client went away, or simply unparseable output —
must degrade to "no facts" rather than propagate.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, List, Optional

from openjarvis.core.types import Message, Role

logger = logging.getLogger(__name__)

_DEFAULT_SYSTEM_PROMPT = (
    "You extract durable, long-term facts about the user. "
    "Use ONLY information explicitly stated by the user in the User message. "
    "The Assistant message, if present, is NOT a source of facts. "
    "Never infer user facts from assistant statements, suggestions, "
    "questions, assumptions, or generated content. "
    "Ignore anything the user quotes or attributes to someone else. "
    "Remember stable preferences, goals, ongoing projects, and constraints. "
    "Do not remember one-off task details or small talk. "
    "Never output greetings, pleasantries, or sentences addressed to the user "
    "such as 'Hello' or 'How can I help?'. Never output questions. "
    "If no reliable user-specific fact exists, return []. "
    "Respond with ONLY a JSON array of short fact strings, each under 200 characters."
)

#: Conversational interjections a small model emits when the user's message is
#: itself small talk ("Say hello in three words."). Storing these makes every
#: later prompt claim the user's durable facts include "Hello" and "How can I
#: help?", so an exact-match rejection is cheap insurance. It is a closed list on
#: purpose: guessing at phrasing would start dropping real facts.
_PLEASANTRIES = frozenset(
    {
        "hello",
        "hi",
        "hey",
        "greetings",
        "good morning",
        "good afternoon",
        "good evening",
        "good night",
        "how are you",
        "how can i help",
        "how can i help you",
        "how may i help you",
        "how may i assist you",
        "i am here",
        "im here",
        "i am ready",
        "yes",
        "no",
        "ok",
        "okay",
        "sure",
        "thanks",
        "thank you",
        "you are welcome",
        "youre welcome",
        "goodbye",
        "bye",
    }
)

#: Keys under which a model may wrap a fact when it answers with objects
#: (``[{"fact": "..."}]``) instead of the requested strings.
_FACT_STRING_KEYS = ("fact", "text", "content", "value", "memory", "statement")

#: Object keys that a model uses to *contain* the fact array when it answers
#: ``{"facts": [...]}`` instead of a bare array. Measured on qwen3.5:2b: the
#: prompt asks for a bare array and this model wraps it in an object for most
#: personal statements, so rejecting the wrapper silently captured no memory at
#: all. Only these keys are honoured, and only when the value is a list, so an
#: arbitrary JSON object is still not treated as facts.
_FACT_CONTAINER_KEYS = ("facts", "memories", "items", "results", "data")

#: Words that make a candidate read as an arithmetic statement rather than a
#: durable fact. The prompt already forbids one-off task details, but a small
#: model still returns the *result* of a calculation ("48*37=1776"). Storing that
#: is not just noise: it is re-injected as a "remembered fact" on later turns, so
#: a stale computed number can surface as something the assistant believes.
_ARITHMETIC_WORDS = frozenset(
    {
        "plus",
        "minus",
        "times",
        "multiplied",
        "divided",
        "over",
        "equals",
        "equal",
        "squared",
        "cubed",
    }
)

_ARITHMETIC_WORD_RE = re.compile(
    r"\b(?:" + "|".join(sorted(_ARITHMETIC_WORDS, key=len, reverse=True)) + r")\b"
)

#: A computation can still be a real fact when it belongs to the user's own life
#: ("my rent is 1200 + 300"). A personal referent means "this is about them", so
#: the arithmetic filter must not apply.
_PERSONAL_WORDS = frozenset(
    {
        "i",
        "me",
        "my",
        "mine",
        "myself",
        "you",
        "your",
        "yours",
        "yourself",
        "we",
        "us",
        "our",
        "ours",
        "ourselves",
        "he",
        "him",
        "his",
        "she",
        "her",
        "hers",
        "they",
        "them",
        "their",
        "theirs",
    }
)


def _is_arithmetic_result(fact: str) -> bool:
    """True when *fact* is just a computed number, not a durable user fact.

    Measured live: the store held ``48*37=1776``, ``48*37 = 1,776.`` and ``plus 2
    equals 4`` alongside real preferences. Those came from the calculator steps
    of ordinary turns, and each one is re-injected as a "remembered fact" later.

    Deliberately narrow, like the other extractor filters:

    * it must contain a digit **and** an arithmetic operator or word;
    * it must not mention a person ("my", "your", "I", ...), because
      "my rent is 1200 + 300" is a fact about the user;
    * after removing digits, operators, and arithmetic words, nothing may be
      left but punctuation/space, so "the sum is 12" is kept.
    """
    lowered = " ".join(str(fact).lower().split())
    if not any(ch.isdigit() for ch in lowered):
        return False
    words = set(re.findall(r"[a-z]+", lowered))
    has_operator = any(ch in lowered for ch in "*×+/÷^=")
    if not has_operator and not (_ARITHMETIC_WORDS & words):
        return False
    if words & _PERSONAL_WORDS:
        return False
    # Whole words, not substrings: removing ``equal`` from ``equals`` would
    # leave an ``s`` and make the verdict depend on frozenset iteration order.
    residue = _ARITHMETIC_WORD_RE.sub(" ", lowered)
    residue = re.sub(r"[0-9,\s.+\-*/×÷^=()]", "", residue)
    return residue.strip() == ""


class FactExtractor:
    """Extract memory-worthy facts from a conversation turn via an engine."""

    def __init__(
        self,
        engine: Any,
        model: str,
        *,
        temperature: float = 0.0,
        max_tokens: int = 512,
        max_facts_per_turn: int = 10,
        max_fact_chars: int = 200,
        system_prompt: Optional[str] = None,
    ) -> None:
        if (
            isinstance(max_facts_per_turn, bool)
            or not isinstance(max_facts_per_turn, int)
            or max_facts_per_turn < 0
        ):
            raise ValueError("max_facts_per_turn must be a non-negative integer")
        self._engine = engine
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._max_facts_per_turn = max_facts_per_turn
        self._max_fact_chars = max_fact_chars
        self._system_prompt = system_prompt or _DEFAULT_SYSTEM_PROMPT

    def extract(self, user_text: str, assistant_text: str = "") -> List[str]:
        """Return durable facts from the exchange. Never raises."""
        user_text = (user_text or "").strip()
        if not user_text or self._max_facts_per_turn == 0:
            return []

        exchange = f"User: {user_text}"

        messages = [
            Message(role=Role.SYSTEM, content=self._system_prompt),
            Message(role=Role.USER, content=exchange),
        ]

        try:
            result = self._engine.generate(
                messages,
                model=self._model,
                temperature=self._temperature,
                max_tokens=self._max_tokens,
            )
        except BrokenPipeError:
            logger.debug("Memory extraction aborted: broken pipe", exc_info=True)
            return []
        except Exception:  # noqa: BLE001
            logger.debug("Memory extraction failed", exc_info=True)
            return []

        if isinstance(result, dict):
            content = result.get("content", "") or ""
        else:
            content = str(result)

        return self._parse(content)

    # -- parsing ------------------------------------------------------------

    def _parse(self, content: str) -> List[str]:
        """Parse model output into a clean, deduped, capped list of facts."""
        if not content or not content.strip() or self._max_facts_per_turn == 0:
            return []

        raw = self._coerce_to_list(content)

        facts: List[str] = []
        seen: set[str] = set()
        for item in raw:
            fact = self._clean_fact(item)
            if not fact:
                continue
            key = fact.lower()
            if key in seen:
                continue
            seen.add(key)
            facts.append(fact)
            if len(facts) == self._max_facts_per_turn:
                break
        return facts

    def _coerce_to_list(self, content: str) -> List[str]:
        """Best-effort conversion of model output to a list of strings."""
        wrapped = self._facts_from_object_container(content)
        if wrapped is not None:
            return wrapped
        # Locate balanced arrays while respecting strings. A single valid array
        # may be wrapped in prose, but multiple or malformed arrays are
        # ambiguous and must not fall through to line-based fact parsing.
        arrays: List[tuple[int, int, str]] = []
        start = -1
        depth = 0
        in_string = False
        escaped = False
        for index, char in enumerate(content):
            if depth == 0:
                if char == "[":
                    start = index
                    depth = 1
                elif char == "]":
                    return []
                continue
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    arrays.append((start, index + 1, content[start : index + 1]))

        if depth:
            return []
        if arrays:
            if len(arrays) != 1:
                return []
            array_start, array_end, array_text = arrays[0]
            surrounding_text = content[:array_start] + content[array_end:]
            if any(char in "{}" for char in surrounding_text):
                return []
            try:
                parsed = json.loads(array_text)
            except (json.JSONDecodeError, RecursionError):
                return []
            if isinstance(parsed, list):
                # A model that answers with objects (``[{"fact": "..."}]``) still
                # stated a fact. Rejecting the whole array because the shape was
                # not the requested one silently loses real memory - measured on
                # qwen3.5:2b, which returns object-shaped facts for most personal
                # statements. Only elements that carry no string at all are
                # unusable.
                resolved: List[str] = []
                for item in parsed:
                    text = self._string_from_item(item)
                    if text is None:
                        return []
                    resolved.append(text)
                return resolved
            return []

        if any(char in "{}" for char in content):
            return []

        # Fall back to line-based parsing only when no JSON array syntax exists.
        #    Deliberately permissive: small local models routinely answer with
        #    one bare fact per line, and rejecting those would quietly stop
        #    memory capture.
        items: List[str] = []
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith(("-", "*", "•")):
                line = line[1:].lstrip()
            else:
                marker_end = 0
                while marker_end < len(line) and line[marker_end].isdigit():
                    marker_end += 1
                if (
                    marker_end > 0
                    and marker_end < len(line)
                    and line[marker_end] in ".)"
                ):
                    line = line[marker_end + 1 :].lstrip()
            items.append(line)
        return items

    def _facts_from_object_container(self, content: str) -> Optional[List[str]]:
        """Resolve a whole-object answer such as ``{"facts": ["..."]}``.

        Returns ``None`` when the content is not a single JSON object, or is one
        without exactly one recognised container key, so every other shape keeps
        the stricter array/prose handling below. An object that *does* carry a
        container is accepted only if every element resolves to a fact; a
        partially-understood array is ambiguous and is dropped rather than
        half-parsed.
        """
        text = (content or "").strip()
        if not text.startswith("{") or not text.endswith("}"):
            return None
        try:
            parsed = json.loads(text)
        except (json.JSONDecodeError, RecursionError):
            return None
        if not isinstance(parsed, dict):
            return None
        containers = [
            value
            for key, value in parsed.items()
            if str(key).strip().lower() in _FACT_CONTAINER_KEYS
            and isinstance(value, list)
        ]
        if len(containers) != 1:
            return None
        items = containers[0]
        if not items:
            return []
        resolved: List[str] = []
        for item in items:
            fact = self._string_from_item(item)
            if fact is None:
                return None
            resolved.append(fact)
        return resolved

    def _string_from_item(self, item: Any) -> Optional[str]:
        """Resolve one parsed array element to a fact string, or ``None``.

        Strings pass through. A model that wraps facts in objects is understood
        through the known fact keys first, then through the single-string-value
        case. Anything else is not a fact and makes the array unusable.
        """
        if isinstance(item, str):
            return item
        if isinstance(item, dict):
            for key in _FACT_STRING_KEYS:
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    return value
            strings = [v for v in item.values() if isinstance(v, str) and v.strip()]
            if len(strings) == 1:
                return strings[0]
        return None

    def _clean_fact(self, item: str) -> str:
        fact = str(item).strip().strip("\"'").strip()
        # Drop obvious non-facts the model sometimes emits.
        if not fact or fact.lower() in ("[]", "none", "n/a", "null"):
            return ""
        # A durable fact is a statement. A question is the model talking back,
        # and an exact pleasantry is small talk that would otherwise be
        # re-injected as a "remembered fact" on every turn.
        if fact.endswith("?"):
            logger.debug("Dropped interrogative memory candidate: %r", fact[:80])
            return ""
        normalised = " ".join(fact.lower().strip("\"' .!").split())
        if normalised in _PLEASANTRIES:
            logger.debug("Dropped conversational memory candidate: %r", fact[:80])
            return ""
        # A calculation's result is a one-off task detail, not a durable fact.
        # Kept after the pleasantry check so both filters stay independent.
        if _is_arithmetic_result(fact):
            logger.debug("Dropped arithmetic memory candidate: %r", fact[:80])
            return ""
        if len(fact) > self._max_fact_chars:
            fact = fact[: self._max_fact_chars].rstrip()
        return fact


__all__ = ["FactExtractor"]
