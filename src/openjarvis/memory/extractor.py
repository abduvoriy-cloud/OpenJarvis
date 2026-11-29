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
    "If no reliable user-specific fact exists, return []. "
    "Respond with ONLY a JSON array of short fact strings, each under 200 characters."
)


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
            if isinstance(parsed, list) and all(
                isinstance(item, str) for item in parsed
            ):
                return parsed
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

    def _clean_fact(self, item: str) -> str:
        fact = str(item).strip().strip("\"'").strip()
        # Drop obvious non-facts the model sometimes emits.
        if not fact or fact.lower() in ("[]", "none", "n/a", "null"):
            return ""
        if len(fact) > self._max_fact_chars:
            fact = fact[: self._max_fact_chars].rstrip()
        return fact


__all__ = ["FactExtractor"]
