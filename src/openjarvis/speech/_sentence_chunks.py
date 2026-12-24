"""Split a spoken reply into speakable chunks while it is still being written.

The problem this solves is measurable: a voice reply used to be generated in
full, then synthesised in full, then played. On this host that made
time-to-first-sound ~3.5 s of LLM plus ~4 s of Kokoro even for a short answer,
because Kokoro is CPU-only (``torch`` here is the ``+cpu`` build).

To start talking sooner the reply is cut into sentence-sized chunks as tokens
arrive, and each chunk is synthesised and played before the next one exists.
Only the *first* chunk is latency-critical, so it is allowed to be short: a
greeting or a direct answer gets spoken while the rest of the reply is still
being generated.

This module is deliberately pure -- no engine, no TTS, no I/O -- so the
boundary rules can be tested exactly.
"""

from __future__ import annotations

import logging
import re
from typing import Iterable, Iterator, List, Optional

logger = logging.getLogger(__name__)

#: Sentence end followed by whitespace or end-of-text. A closing quote or
#: bracket may sit between the punctuation and the whitespace ("...Paris.").
_SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*(?:\s|$)")

#: Chunks shorter than this are merged forward. A bare "Hi." is fine to speak,
#: but "Dr." or "e.g." would sound wrong on its own, so tiny fragments ride
#: along with what follows.
MIN_CHUNK_CHARS = 24

#: Hard ceiling. Nothing is spoken as one blob longer than this, so a reply
#: with no punctuation still starts playing in reasonable time instead of
#: waiting for the whole answer.
MAX_CHUNK_CHARS = 220

#: Minimum size for the **first** chunk when a clause boundary exists.
#:
#: TTS cost is linear in the text length (Kokoro measured ~19 ms/char on this
#: host), so a 120-char opening sentence costs ~2.3 s of synthesis before a
#: single word is heard. Cutting the opening at a clause boundary keeps the
#: grammar intact ("The capital of France is Paris,") while making the first
#: synthesis several times cheaper. Small enough to be reached quickly, large
#: enough not to stop on a stray "Yes,".
EARLY_CHUNK_CHARS = 30

#: If no clause boundary appears by this size, the first chunk is cut at a word
#: boundary instead. Waiting for a comma that may never come is what made the
#: opening slow in the first place.
EARLY_FALLBACK_CHARS = 90

#: Clause ends that are safe to break at when speaking *early*.
_CLAUSE_END = re.compile(r"[,;:—](?:\s|$)")

#: Abbreviations that end in a period but not a sentence. Checked against the
#: token immediately before the boundary.
_ABBREVIATIONS = frozenset(
    {
        "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc",
        "e.g", "i.e", "approx", "fig", "no", "inc", "ltd", "co", "dept",
    }
)


def _ends_with_abbreviation(text: str) -> bool:
    """True when *text* ends in ``Dr.``-style punctuation, not a sentence end."""
    stripped = text.rstrip()
    if not stripped.endswith("."):
        return False
    word = re.split(r"[\s(\[]", stripped[:-1])[-1].lower()
    return word in _ABBREVIATIONS


def split_sentences(text: str) -> List[str]:
    """Split *text* into sentences, preserving all characters.

    This is purely structural: it handles abbreviations and closing quotes but
    does *not* apply a length policy. ``merge_short`` owns that, so a caller can
    ask "where are the sentence boundaries?" without also inheriting a decision
    about how much text is worth speaking at once.

    Adjacent chunks concatenate back to the original text, which is what makes
    this safe to use on a live token stream: nothing is dropped or duplicated.
    """
    chunks: List[str] = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        end = match.end()
        candidate = text[start:end]
        if not candidate.strip():
            start = end
            continue
        # "Dr." / "e.g." are punctuation, not sentence ends.
        if _ends_with_abbreviation(candidate):
            continue
        chunks.append(candidate)
        start = end

    tail = text[start:]
    if tail.strip():
        chunks.append(tail)
    return chunks


def _split_long(text: str, limit: int) -> List[str]:
    """Break one oversized chunk on word boundaries under *limit*."""
    if len(text) <= limit:
        return [text]
    pieces: List[str] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = window.rfind(" ")
        if cut < limit * 0.5:  # no reasonable break; cut hard rather than stall
            cut = limit
        pieces.append(remaining[:cut])
        remaining = remaining[cut:]
    if remaining:
        pieces.append(remaining)
    return pieces


def merge_short(
    chunks: Iterable[str], *, min_chars: int = MIN_CHUNK_CHARS
) -> List[str]:
    """Merge fragments below *min_chars* into the following chunk."""
    merged: List[str] = []
    carry = ""
    for chunk in chunks:
        candidate = carry + chunk
        if len(candidate.strip()) < min_chars:
            carry = candidate
            continue
        merged.append(candidate)
        carry = ""
    if carry:
        if merged:
            merged[-1] += carry
        elif carry.strip():
            merged.append(carry)
    return merged


def chunk_reply(text: str) -> List[str]:
    """Full pipeline: sentences -> merge short -> cap long ones."""
    if not text or not text.strip():
        return []
    sentences = merge_short(split_sentences(text))
    out: List[str] = []
    for sentence in sentences:
        out.extend(_split_long(sentence, MAX_CHUNK_CHARS))
    return [c for c in out if c.strip()]


class SentenceStream:
    """Turn a token iterator into speakable chunks as tokens arrive.

    Feed every token to :meth:`feed`; it returns a list of chunks that became
    complete. :meth:`finish` flushes whatever is left. The invariant is that
    every character fed is eventually returned exactly once, in order.

    ``early_chars`` makes the *first* chunk short: it is split at the first
    clause boundary past ``early_chars`` if one exists, then normal
    sentence-sized chunks follow. Only the first chunk affects latency, and a
    short first chunk is the difference between speaking at ~2.5 s and ~5 s on
    a CPU TTS backend.
    """

    def __init__(
        self,
        *,
        min_chars: int = MIN_CHUNK_CHARS,
        max_chars: int = MAX_CHUNK_CHARS,
        early_chars: int = EARLY_CHUNK_CHARS,
        early_fallback_chars: int = EARLY_FALLBACK_CHARS,
    ) -> None:
        self._buffer = ""
        self._min_chars = min_chars
        self._max_chars = max_chars
        self._early_chars = early_chars
        self._early_fallback_chars = early_fallback_chars
        #: Everything handed out so far, in order. Lets a caller recover the
        #: full text after streaming it (the turn's reply, history, logging)
        #: without separately reassembling the tokens.
        self.spoken = ""
        self._emitted_any = False

    @property
    def pending(self) -> str:
        """Text received but not yet spoken. Useful for error paths."""
        return self._buffer

    def feed(self, token: Optional[str]) -> List[str]:
        if not token:
            return []
        self._buffer += token
        ready: List[str] = []
        while True:
            before = len(self._buffer)
            cut = self._next_boundary()
            if cut is None:
                break
            if cut <= 0 or cut > before:
                # A non-advancing or out-of-range boundary would spin forever
                # with no audio, wedging the voice session. Keep the buffer
                # intact and bail out rather than hang.
                logger.error(
                    "chunker produced an unusable boundary (%r of %d chars); "
                    "leaving the buffer untouched",
                    cut,
                    before,
                )
                break
            ready.append(self._buffer[:cut])
            emitted = self._buffer[:cut]
            self._buffer = self._buffer[cut:]
            self.spoken += emitted
            self._emitted_any = True
            if len(self._buffer) >= before:
                logger.error("chunker made no progress; abandoning the flush")
                break
        return ready

    def finish(self) -> List[str]:
        remainder = self._buffer
        self._buffer = ""
        if not remainder.strip():
            return []
        pieces = _split_long(remainder, self._max_chars)
        self.spoken += remainder
        return pieces

    def _next_boundary(self) -> Optional[int]:
        """Index just past a speakable boundary, or ``None`` to keep buffering."""
        # The opening chunk is allowed to be short: cut at the first clause
        # boundary once enough text exists to be worth speaking.
        # The opening chunk is allowed to be short: cut at the first clause
        # boundary once enough text exists to be worth speaking, or at a word
        # boundary if the opening sentence rambles without punctuation.
        if not self._emitted_any:
            if self._early_chars > 0 and len(self._buffer) >= self._early_chars:
                for match in _CLAUSE_END.finditer(self._buffer):
                    if match.end() >= self._early_chars:
                        return match.end()
            if (
                self._early_fallback_chars > 0
                and len(self._buffer) >= self._early_fallback_chars
            ):
                window = self._buffer[: self._early_fallback_chars]
                space = window.rfind(" ")
                if space >= self._early_chars:
                    return space + 1

        # Overlong buffer: do not wait for punctuation that may never come.
        if len(self._buffer) >= self._max_chars:
            window = self._buffer[: self._max_chars]
            cut = window.rfind(" ")
            return cut if cut >= self._max_chars * 0.5 else self._max_chars

        for match in _SENTENCE_END.finditer(self._buffer):
            end = match.end()
            candidate = self._buffer[:end]
            if _ends_with_abbreviation(candidate):
                continue
            if len(candidate.strip()) < self._min_chars:
                continue
            return end
        return None


def iter_reply_chunks(tokens: Iterable[str]) -> Iterator[str]:
    """Convenience: drive :class:`SentenceStream` over a token iterator."""
    stream = SentenceStream()
    for token in tokens:
        yield from stream.feed(token)
    yield from stream.finish()


__all__ = [
    "MAX_CHUNK_CHARS",
    "MIN_CHUNK_CHARS",
    "SentenceStream",
    "chunk_reply",
    "iter_reply_chunks",
    "merge_short",
    "split_sentences",
]
