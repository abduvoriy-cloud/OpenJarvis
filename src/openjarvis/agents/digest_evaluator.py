"""Deterministic quality checks for generated morning digests.

The evaluator does not call an LLM. It checks whether the narrative is
grounded in the collected evidence, stays within the spoken-briefing limits,
and avoids markdown/repetition. Small local models frequently drift away
from the evidence; a low score lets the caller regenerate or fall back to a
factual template instead of delivering hallucinated text.
"""

from __future__ import annotations

import re
from typing import Any, Optional, Tuple

_STOPWORDS = frozenset(
    {
        "that",
        "this",
        "with",
        "from",
        "have",
        "been",
        "were",
        "will",
        "would",
        "could",
        "should",
        "about",
        "there",
        "their",
        "which",
        "what",
        "when",
        "where",
        "your",
        "into",
        "than",
        "then",
        "they",
        "them",
        "also",
        "more",
        "most",
        "some",
        "such",
        "only",
        "over",
        "after",
        "before",
        "while",
        "other",
        "news",
        "today",
        "score",
        "comments",
        "href",
        "https",
        "http",
        "www",
        "com",
    }
)

_EMOJI_RE = re.compile(
    "[\U0001f300-\U0001faff\u2600-\u27bf\ufe0f]",
)
_MARKDOWN_RE = re.compile(r"^\s*(#{1,6}\s|[-*+]\s|\d+\.\s)", re.MULTILINE)
_TOKEN_RE = re.compile(r"[0-9a-zа-яёўқғҳ]+", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"[.!?…\n]+")


def _tokens(text: str) -> set[str]:
    out: set[str] = set()
    for raw in _TOKEN_RE.findall(text.casefold()):
        if len(raw) >= 3 and raw not in _STOPWORDS:
            out.add(raw)
    return out


class DigestEvaluator:
    """Score a digest narrative against its collected evidence (0-10)."""

    def __init__(self, engine: Any = None, model: str = "") -> None:
        self._engine = engine
        self._model = model

    def evaluate(
        self, collected_data: str, narrative: str
    ) -> Tuple[float, str]:
        text = (narrative or "").strip()
        if not text:
            return 0.0, "The briefing is empty. Summarize the collected items."

        evidence = _tokens(collected_data or "")
        sentences = [
            chunk.strip() for chunk in _SENTENCE_SPLIT_RE.split(text) if chunk.strip()
        ]

        # The opening greeting is allowed to contain no evidence tokens.
        checkable = sentences[1:] if len(sentences) > 1 else sentences
        unsupported: list[str] = []
        supported_count = 0
        for sentence in checkable:
            if _tokens(sentence) & evidence:
                supported_count += 1
            else:
                unsupported.append(sentence)

        if checkable:
            ratio = supported_count / len(checkable)
        else:
            ratio = 1.0

        score = 10.0 * ratio
        feedback_parts: list[str] = []
        if unsupported:
            snippet = "; ".join(s[:80] for s in unsupported[:3])
            feedback_parts.append(
                "These sentences are not supported by the collected data: "
                f"{snippet}. Remove or rewrite them using only the data."
            )

        words = len(text.split())
        if words > 220:
            score -= 2.0
            feedback_parts.append("The briefing is longer than 200 words; shorten it.")
        if words > 400:
            score -= 2.0

        normalized = [re.sub(r"\W+", " ", s.casefold()).strip() for s in sentences]
        duplicates = {
            s for s in normalized if s and normalized.count(s) > 1
        }
        if duplicates:
            score -= 2.0 * min(len(duplicates), 2)
            feedback_parts.append("The briefing repeats itself; state each fact once.")

        if _MARKDOWN_RE.search(text):
            score -= 2.0
            feedback_parts.append("Remove markdown headings, bullets, and numbering.")
        if _EMOJI_RE.search(text):
            score -= 1.0
            feedback_parts.append("Remove emojis; this briefing is spoken aloud.")

        score = max(0.0, min(10.0, score))
        feedback = " ".join(feedback_parts)
        if score >= 7.0:
            feedback = ""
        return score, feedback


def fallback_briefing(
    collected_data: str,
    *,
    honorific: str = "sir",
    language: str = "",
    agenda_text: str = "",
) -> str:
    """Build a factual briefing directly from collected data.

    Used when model output fails the grounding check. Only lines that were
    actually collected are included; no synthesis or invention happens here.
    """
    section_labels = {
        "AGENDA": ("Agenda", "Kun tartibi"),
        "MESSAGES": ("Messages", "Xabarlar"),
        "CALENDAR": ("Calendar", "Kalendar"),
        "HEALTH": ("Health", "Salomatlik"),
        "WORLD": ("World", "Dunyo yangiliklari"),
        "MUSIC": ("Music", "Musiqa"),
        "OTHER": ("Other", "Boshqa"),
    }
    use_uzbek = str(language or "").casefold().startswith("uz")
    greeting = (
        f"Xayrli tong, {honorific}." if use_uzbek else f"Good morning, {honorific}."
    )

    sections: list[tuple[str, list[str]]] = []
    current: Optional[tuple[str, list[str]]] = None
    for raw in (collected_data or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("===") and line.endswith("==="):
            name = line.strip("= ").upper()
            if name == "ERRORS":
                current = None
                continue
            current = (name, [])
            sections.append(current)
            continue
        if current is not None:
            current[1].append(line)

    def clean(line: str) -> str:
        line = re.sub(r"<[^>]+>", "", line)
        line = re.sub(r"\[([^\]]+)\]\s*", r"\1: ", line, count=1)
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) > 180:
            line = line[:177].rstrip() + "..."
        return line

    out = [greeting]
    agenda_lines = [
        line.lstrip("- ").strip()
        for line in (agenda_text or "").splitlines()
        if line.strip() and not line.strip().startswith("No reminders")
    ]
    if agenda_lines:
        agenda_item = " | ".join(clean(line) for line in agenda_lines[:4])
        label = "Kun tartibi" if use_uzbek else "Agenda"
        out.append(f"{label}: {agenda_item}")
    for name, lines in sections:
        if not lines:
            continue
        english, uzbek = section_labels.get(name, (name.title(), name.title()))
        label = uzbek if use_uzbek else english
        useful = [line for line in lines if line.count("?") < 2] or lines
        # Prefer one item per source first so a single feed cannot crowd out
        # the others, then fill up to five items total.
        seen_sources: set[str] = set()
        first_pass: list[str] = []
        rest: list[str] = []
        last_source = ""
        for line in useful:
            if line.startswith("["):
                last_source = line.split("]", 1)[0].lstrip("[").strip().casefold()
            if last_source not in seen_sources:
                seen_sources.add(last_source)
                first_pass.append(line)
            else:
                rest.append(line)
        items = [clean(line) for line in (first_pass + rest)[:5]]
        out.append(f"{label}: " + " | ".join(items))
    if len(out) == 1:
        return greeting
    return "\n".join(out)
