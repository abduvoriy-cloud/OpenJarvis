"""Is a source about the question, and does it actually support the claim?

The run already records *whether* a page was fetched (``research.py``). That
answers "was this read?", not "is it relevant?" and not "does it support the
sentence that cites it?". A retrieved page about a different topic is still
unverified evidence for the claim it is attached to, and a search snippet that
matches every word of the question is still not a retrieved source.

This module measures the second question without guessing. Every score here is
a *term coverage*: the fraction of the question's content terms that literally
appear in the source's title or supporting passage. That is a countable fact
about the two strings, so it is reported as ``term_coverage`` and never as
"confidence" or "relevance score" - a number with a confidence-sounding name
would invite exactly the trust this is meant to withhold.

What is measured, per source:

* which question terms it contains, and how many,
* whether it was retrieved, only mentioned, or failed to fetch,
* whether it duplicates an earlier source (same URL, same digest, or nearly
  identical text),
* whether it is a primary document (carries a DOI/arXiv identifier, or is
  published by the organisation reporting the work) or secondary (it reports
  what another source said),
* the publication date when the text states one, plus when we fetched it.

Per important claim in the answer: the source it best matches, the passage that
matched, the terms that matched, the same coverage figure, and a support grade
that distinguishes "a retrieved source contains these terms" from "a search
snippet does", because only one of those is evidence.

A source that mentions *none* of the question's terms is rejected, and the
synthesiser is not shown its text. Zero overlap is unambiguous; anything above
zero is left to the claim-level check rather than guessed at, because a primary
source may legitimately use different vocabulary than the question.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Sequence

if TYPE_CHECKING:  # pragma: no cover - annotation only
    from datetime import date
from urllib.parse import urlsplit

from openjarvis.core.execution import (
    SOURCE_RETRIEVAL_FAILED,
    SOURCE_RETRIEVED,
    SOURCE_SEARCH_RESULT_ONLY,
)
from openjarvis.core.verification import resolve_tool_result_verification

#: Words that carry no retrieval signal. Kept small and generic: a stopword list
#: that knows a topic would silently bias coverage toward that topic.
_STOPWORDS = frozenset(
    """
    a an the and or but if then than that this these those of in on for to from by
    with without into onto about over under between among during before after is
    are was were be been being do does did doing have has had having will would
    shall should can could may might must it its it's as at not no nor so such
    what which who whom whose when where why how much many more most less least
    i you we they he she them us our your their there here also just only very
    tell explain describe give list summarize summarise report say says said
    according please compare difference between vs versus
    one two three four five six seven eight nine ten first second third
    """.split()
)

#: Characters that end a sentence for claiming purposes. Decimals are protected
#: by the lookbehind, so "4.2 percent." keeps its number intact.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")

_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")

_SENTENCE_URL_RE = re.compile(r"https?://[^\s<>\"'`)\]]+")

#: A date the *document itself* states. Only explicit, unambiguous forms count;
#: a bare "2024" is a year, not a publication date.
_DATE_RES = (
    re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"),
    re.compile(
        r"\b(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|"
        r"September|October|November|December)\s+\d{4})\b"
    ),
    re.compile(
        r"\b((?:January|February|March|April|May|June|July|August|September|"
        r"October|November|December)\s+\d{1,2},?\s+\d{4})\b"
    ),
)

#: A quantity with a unit, so "two countries" is not compared with "4.2%".
#: The number and the unit must be in the *same* alternative: with the number
#: outside it, only ``%`` ever bound a value, so "50 percent" and "2 billion"
#: matched a unit with no number. That both missed real contradictions and made
#: ``_quantities`` call ``float(None)``.
_QUANTITY_RE = re.compile(
    r"(?<![\w.])(-?\d+(?:\.\d+)?)\s*"
    r"(%|percent\b|percentage points?\b|"
    r"million\b|billion\b|trillion\b|"
    r"km\b|kilometres?|kilometers?|miles?|mi\b|kg|kilograms?|tonnes?|tons?)",
    re.IGNORECASE,
)

#: DOI and arXiv identifiers mark a document that reports work itself rather
#: than reporting what somebody else reported.
_PRIMARY_IDENTIFIER_RE = re.compile(
    r"\b(10\.\d{4,9}/[^\s\"'<>]+)|(\barXiv:\s*\d{4}\.\d{4,5})", re.IGNORECASE
)

#: A sentence that hands the fact to somebody else is secondary reporting.
_ATTRIBUTION_RE = re.compile(
    r"\b(according to|as reported by|reported by|says that|cited in|"
    r"quoting|in an interview with|told (?:the|reporters))\b",
    re.IGNORECASE,
)

_ACADEMIC_HOSTS = ("arxiv.org", "doi.org", "ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov")

#: Passages are bounded so a whole article cannot be quoted back at the user.
_MAX_PASSAGE = 700
_MAX_SOURCES = 25
_MAX_CLAIMS = 12
_COVERAGE_FLOOR = 0.34


# ---------------------------------------------------------------------------
# Question
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Question:
    """The content-bearing terms a source has to match to be about this task."""

    text: str
    terms: tuple[str, ...]
    years: tuple[int, ...]

    def __bool__(self) -> bool:  # pragma: no cover - trivial
        return bool(self.terms)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z][a-z'\-]*|\d+(?:\.\d+)?", (text or "").lower())


def parse_question(text: Any) -> Question:
    """Extract the terms that make a source "about" *text*.

    Crude stemming (trailing ``s``/``es``/``ing``/``ed``) is applied so
    "unemployment" matches "unemployed" only when the shared stem is right;
    over-stemming would manufacture overlap that is not in the text.
    """
    if not isinstance(text, str) or not text.strip():
        return Question(text="", terms=(), years=())
    terms: list[str] = []
    seen: set[str] = set()
    years: list[int] = []
    for token in _tokens(text):
        if token.isdigit() and len(token) == 4:
            year = int(token)
            if 1800 <= year <= 2100 and year not in years:
                years.append(year)
            continue
        if len(token) < 3 or token in _STOPWORDS:
            continue
        stem = _stem(token)
        if stem in seen:
            continue
        seen.add(stem)
        terms.append(stem)
    return Question(text=text.strip(), terms=tuple(terms[:12]), years=tuple(years[:4]))


def _stem(word: str) -> str:
    """Return a conservative stem: never shorter than 4 characters."""
    if word.endswith("ies") and len(word) > 5:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _terms_in(text: str) -> set[str]:
    return {_stem(t) for t in _tokens(text) if len(t) >= 3 and t not in _STOPWORDS}


def coverage(question: Question, text: str) -> tuple[float, tuple[str, ...]]:
    """Return (fraction of question terms present, which ones)."""
    if not question.terms:
        return 0.0, ()
    found = _terms_in(text)
    matched = tuple(term for term in question.terms if term in found)
    return round(len(matched) / len(question.terms), 3), matched


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class SourceEvidence:
    """One source as the run actually encountered it."""

    url: str
    status: str
    title: str = ""
    passage: str = ""
    location: str = ""
    host: str = ""
    retrieved_at: float = 0.0
    content_sha256: str = ""
    published: str = ""
    kind: str = "unknown"
    kind_reason: str = ""
    matched_terms: tuple[str, ...] = ()
    term_coverage: float = 0.0
    duplicate_of: str = ""
    #: Days between the publication date the text states and the check, or -1
    #: when the text states no date. Never estimated from the fetch time.
    age_days: float = -1.0
    stale: bool = False
    #: Why this source may not be used, or "" when it may.
    rejected_because: str = ""
    #: Independent verification status of the tool call that produced this
    #: source ("verified", "not_verified", "verification_failed"). A retrieved
    #: page is evidence of what it said; only a verified receipt is evidence
    #: that the fetch itself was reproducible.
    verification: str = ""

    @property
    def usable(self) -> bool:
        return not self.rejected_because

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "url": self.url[:300],
            "status": self.status,
            "host": self.host,
            "kind": self.kind,
            "term_coverage": self.term_coverage,
            "matched_terms": list(self.matched_terms[:8]),
        }
        if self.title:
            out["title"] = self.title[:160]
        if self.location:
            out["passage_ref"] = self.location[:120]
        if self.published:
            out["published"] = self.published[:40]
        if self.age_days >= 0:
            out["age_days"] = int(self.age_days)
            out["stale"] = self.stale
        if self.retrieved_at:
            out["retrieved_at"] = round(self.retrieved_at, 3)
        if self.verification:
            out["verification"] = self.verification
        if self.kind_reason:
            out["kind_reason"] = self.kind_reason[:160]
        if self.duplicate_of:
            out["duplicate_of"] = self.duplicate_of[:300]
        if self.rejected_because:
            out["rejected"] = self.rejected_because[:200]
        return out


def _host(url: str) -> str:
    try:
        host = urlsplit(url).hostname or ""
    except (TypeError, ValueError):
        return ""
    host = host.lower().strip(".")
    return host[4:] if host.startswith("www.") else host


def _paragraphs(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"\n\s*\n|\n(?=### )", text or "") if p.strip()]
    return [p for p in parts if len(p) >= 20]


def _title_and_summary(block: str) -> tuple[str, str]:
    title = ""
    summary = ""
    for line in block.splitlines():
        line = line.strip()
        if line.startswith("### "):
            title = line[4:].strip()
        elif line.lower().startswith("summary:"):
            summary = line[len("summary:") :].strip()
    return title, summary


def _search_blocks(text: str) -> dict[str, tuple[str, str]]:
    """Map normalized URL -> (title, snippet) from the search tool's output."""
    blocks: dict[str, tuple[str, str]] = {}
    for block in re.split(r"\n-{3,}\n", text or ""):
        title, summary = _title_and_summary(block)
        match = re.search(r"^Source:\s*(\S+)\s*$", block, re.MULTILINE)
        if not match:
            continue
        key = match.group(1).rstrip(".,;:!?").rstrip("/").lower()
        blocks[key] = (title, summary)
    return blocks


def _best_passage(question: Question, text: str) -> tuple[str, str, float, tuple[str, ...]]:
    """Pick the passage with the highest question coverage.

    Returns ``(passage, location, coverage, matched_terms)``. Ties keep the
    earliest passage, so the reported location is stable across runs.
    """
    paragraphs = _paragraphs(text)
    if not paragraphs:
        paragraphs = [(text or "").strip()]
    # The first passage is the fallback even at zero coverage: the text is still
    # the source's text, and a later claim match or publisher check needs it.
    # Returning "" would make "this page mentions none of the terms" a claim
    # about nothing.
    first = paragraphs[0][:_MAX_PASSAGE]
    first_score, first_matched = coverage(question, first)
    best = (first, "paragraph 1", first_score, first_matched)
    for index, paragraph in enumerate(paragraphs[1:12], start=2):
        score, matched = coverage(question, paragraph)
        if score > best[2]:
            best = (paragraph[:_MAX_PASSAGE], f"paragraph {index}", score, matched)
        if score >= 0.999:
            break
    return best


def _publication_date(text: str) -> str:
    for pattern in _DATE_RES:
        match = pattern.search(text or "")
        if match:
            return match.group(1)
    return ""


def _parse_publication_date(value: str) -> "date | None":
    """Parse the explicit date forms :func:`_publication_date` returns."""
    from datetime import datetime

    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%B %d, %Y", "%B %d %Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _mark_freshness(
    sources: Sequence[SourceEvidence], now: float | None, stale_after_days: int
) -> None:
    """Record how old each dated source is, at the check's clock.

    Age comes only from a date the document states. A fetch timestamp says when
    *we* read it, which is not evidence about how current its content is.
    """
    from datetime import date, datetime

    reference = (
        datetime.fromtimestamp(now).date()
        if isinstance(now, (int, float)) and not isinstance(now, bool)
        else date.today()
    )
    for source in sources:
        published = _parse_publication_date(source.published)
        if published is None:
            continue
        source.age_days = float((reference - published).days)
        source.stale = source.age_days > stale_after_days


def _classify_source(text: str, host: str) -> tuple[str, str]:
    """Return ``(kind, reason)`` from evidence in the text and the host.

    Only two positive signals are trusted: a document that carries its own
    DOI/arXiv identifier, and an academic or government publisher. A document
    that hands a fact to another named source (``according to``) is secondary
    reporting even on a first-party host, because the sentence is quoting.
    """
    if _PRIMARY_IDENTIFIER_RE.search(text or ""):
        return "primary", "carries its own DOI/arXiv identifier"
    if host.endswith(".gov") or host in _ACADEMIC_HOSTS or host.endswith(".edu"):
        return "primary", f"{host} is an institutional publisher"
    if _ATTRIBUTION_RE.search(text or ""):
        return "secondary", "reports what another source said"
    return "unknown", "no first-hand or attribution marker in the text"


def _normalize_url(url: str) -> str:
    return (url or "").rstrip(".,;:!?").rstrip("/").lower()


def _shingles(text: str, size: int = 5) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    if len(words) < size:
        return set()
    return {" ".join(words[i : i + size]) for i in range(len(words) - size + 1)}


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


# ---------------------------------------------------------------------------
# Claims
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ClaimSupport:
    """One claim from the answer and the source passage that best supports it."""

    claim: str
    source_url: str = ""
    passage_ref: str = ""
    matched_terms: tuple[str, ...] = ()
    term_coverage: float = 0.0
    #: ``supported`` (retrieved source carries the terms), ``snippet_only``
    #: (only a search result carries them), ``weak`` (partial term overlap),
    #: ``rejected_source`` (the best match is a source this run refused to use),
    #: ``unmatched`` (nothing overlaps), ``cited_unretrieved`` (the claim names
    #: a URL that was never fetched).
    verification: str = "unmatched"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "claim": self.claim[:300],
            "verification": self.verification,
            "term_coverage": self.term_coverage,
        }
        if self.source_url:
            out["source_url"] = self.source_url[:300]
        if self.passage_ref:
            out["passage_ref"] = self.passage_ref[:120]
        if self.matched_terms:
            out["matched_terms"] = list(self.matched_terms[:8])
        return out


@dataclass(slots=True)
class Contradiction:
    """Two retrieved passages that state different values for the same thing."""

    subject: tuple[str, ...]
    unit: str
    left_url: str
    left_value: str
    right_url: str
    right_value: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "subject": list(self.subject[:6]),
            "unit": self.unit,
            "left": {"url": self.left_url[:200], "value": self.left_value[:40]},
            "right": {"url": self.right_url[:200], "value": self.right_value[:40]},
        }


def _quantities(text: str) -> list[tuple[float, str]]:
    """Return ``(value, unit)`` pairs, with the unit normalized to a short tag."""
    out: list[tuple[float, str]] = []
    for match in _QUANTITY_RE.finditer(text or ""):
        raw = match.group(1)
        # The unit alternative is a separate branch, so a bare "percent" or "km"
        # matches with no number captured. That is not a quantity, and calling
        # float(None) raised TypeError — not the ValueError the guard catches —
        # which crashed source assessment on ordinary prose.
        if raw is None:
            continue
        unit = next((group for group in match.groups()[1:] if group), "")
        if not unit:
            continue
        tag = {
            "%": "%",
            "percent": "%",
            "percentage point": "pp",
            "percentage points": "pp",
            "million": "million",
            "billion": "billion",
            "trillion": "trillion",
        }.get(unit.lower(), unit.lower())
        try:
            out.append((float(raw), tag))
        except (TypeError, ValueError):
            continue
    return out


def _sentence_subject(sentence: str) -> tuple[str, ...]:
    return tuple(
        sorted(
            term
            for term in _terms_in(sentence)
            if len(term) >= 4 and not any(ch.isdigit() for ch in term)
        )
    )[:8]


#: Regimen/frequency words. Two passages that differ on one of these are
#: measuring different things ("two doses" vs "single dose"), so a numeric
#: difference between them is not a contradiction.
_QUALIFIERS = frozenset(
    """
    single two three four double triple half first second third annual monthly
    weekly quarterly daily total average median
    """.split()
)

_NEGATIONS = frozenset(
    "not no never none neither nor without cannot".split()
)


def _qualifiers(text: str) -> tuple[frozenset[str], bool]:
    tokens = {t for t in _tokens(text)}
    return frozenset(tokens & _QUALIFIERS), bool(tokens & _NEGATIONS)


def _find_contradictions(sources: Sequence[SourceEvidence]) -> list[Contradiction]:
    """Compare quantities stated by two *retrieved* sources about the same thing.

    Deliberately narrow. Both sides must share a unit, describe the same subject
    in nearly the same words, agree on the qualifiers (dose, frequency, total),
    agree on negation, state the same year when either states one, and disagree
    on the value. Each condition removes a real false-positive class: "97% of
    two doses" and "93% of a single dose" are two different measurements that a
    looser rule called a conflict and would have made the product look broken on
    a correct pair of sources.
    """
    stated: list[
        tuple[frozenset[str], frozenset[int], frozenset[str], bool, float, str, str, str]
    ] = []
    for source in sources:
        if source.status != SOURCE_RETRIEVED or not source.passage:
            continue
        if source.duplicate_of:
            # A republished copy is the same evidence. Counting it would report
            # one disagreement twice, which reads as two independent conflicts.
            continue
        subject = frozenset(_sentence_subject(source.passage))
        if len(subject) < 2:
            continue
        qualifiers, negated = _qualifiers(source.passage)
        years = frozenset(int(y) for y in _YEAR_RE.findall(source.passage))
        for value, unit in _quantities(source.passage):
            stated.append(
                (subject, years, qualifiers, negated, value, unit, source.url, f"{value:g}{unit}")
            )

    found: list[Contradiction] = []
    for i, left in enumerate(stated):
        (
            left_subject,
            left_years,
            left_qualifiers,
            left_negated,
            left_value,
            left_unit,
            left_url,
            left_text,
        ) = left
        for right in stated[i + 1 :]:
            (
                right_subject,
                right_years,
                right_qualifiers,
                right_negated,
                right_value,
                right_unit,
                right_url,
                right_text,
            ) = right
            if right_url == left_url or left_unit != right_unit:
                continue
            if left_qualifiers != right_qualifiers or left_negated != right_negated:
                continue
            shared = left_subject & right_subject
            if len(shared) < 2:
                continue
            smaller = min(len(left_subject), len(right_subject))
            if len(shared) / smaller < 0.75:
                continue
            if left_years and right_years and left_years != right_years:
                continue
            if abs(left_value - right_value) <= max(1e-9, abs(left_value) * 1e-6):
                continue
            found.append(
                Contradiction(
                    subject=tuple(sorted(shared)),
                    unit=left_unit,
                    left_url=left_url,
                    left_value=left_text,
                    right_url=right_url,
                    right_value=right_text,
                )
            )
    return found[:5]


# ---------------------------------------------------------------------------
# Assessment
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ResearchAssessment:
    """The measured relationship between a question, its sources and an answer."""

    question: Question
    sources: list[SourceEvidence] = field(default_factory=list)
    claims: list[ClaimSupport] = field(default_factory=list)
    contradictions: list[Contradiction] = field(default_factory=list)
    #: Texts removed from the material handed to the synthesiser.
    withheld_from_synthesis: list[str] = field(default_factory=list)
    checked: bool = False
    stale_after_days: int = 730

    @property
    def usable(self) -> list[SourceEvidence]:
        return [s for s in self.sources if s.usable]

    @property
    def rejected(self) -> list[SourceEvidence]:
        return [s for s in self.sources if not s.usable]

    def reject_reason(self, url: str) -> str:
        key = _normalize_url(url)
        for source in self.sources:
            if _normalize_url(source.url) == key:
                return source.rejected_because
        return ""

    def to_dict(self) -> dict[str, Any]:
        if not self.checked:
            return {"checked": False}
        groups: dict[str, int] = {}
        for claim in self.claims:
            groups[claim.verification] = groups.get(claim.verification, 0) + 1
        out: dict[str, Any] = {
            "checked": True,
            "usable": [s.to_dict() for s in self.usable][:10],
            "rejected": [s.to_dict() for s in self.rejected][:10],
            "claims": [c.to_dict() for c in self.claims][: _MAX_CLAIMS],
            "claim_status": groups,
        }
        if self.contradictions:
            out["contradictions"] = [c.to_dict() for c in self.contradictions]
        if self.withheld_from_synthesis:
            out["withheld_from_synthesis"] = [
                item[:200] for item in self.withheld_from_synthesis[:8]
            ]
        if self.question.terms:
            out["question_terms"] = list(self.question.terms[:12])
        return out


def _source_from_entry(
    question: Question,
    url: str,
    status: str,
    provenance: Any,
    content: str,
    blocks: dict[str, tuple[str, str]],
    verification: str = "",
) -> SourceEvidence:
    host = _host(url)
    key = _normalize_url(url)
    title = ""
    passage = ""
    location = ""
    if status == SOURCE_SEARCH_RESULT_ONLY:
        title, snippet = blocks.get(key, ("", ""))
        passage = snippet[:_MAX_PASSAGE]
        location = "search snippet"
        score, matched = coverage(question, f"{title} {snippet}")
    elif status == SOURCE_RETRIEVED:
        first_line = ""
        for line in (content or "").splitlines():
            if line.strip():
                first_line = line.strip()
                break
        title = first_line[:160]
        passage, location, score, matched = _best_passage(question, content)
    else:
        passage = str(getattr(provenance, "detail", "") or "")[:_MAX_PASSAGE]
        location = "failed retrieval"
        score, matched = coverage(question, passage)

    published = _publication_date(content or "")
    # The identifier may appear in the URL rather than the body: a DOI link
    # (``doi.org/10.1016/...``) is the identifier. Include it in the evidence.
    kind, reason = _classify_source(f"{title} {passage} {url}", host)
    return SourceEvidence(
        url=url,
        status=status,
        title=title,
        passage=passage,
        location=location,
        host=host,
        retrieved_at=float(getattr(provenance, "retrieved_at", 0.0) or 0.0),
        content_sha256=str(getattr(provenance, "content_sha256", "") or ""),
        published=published,
        kind=kind,
        kind_reason=reason,
        matched_terms=matched,
        term_coverage=score,
        verification=verification,
    )


def _mark_duplicates(sources: list[SourceEvidence]) -> None:
    """Reject a source that repeats an earlier one.

    Three independent signals, because each misses a different copy: the same
    URL (already merged upstream), the same fetched digest, and near-identical
    text republished under another URL. The later source is the one rejected so
    the citation a reader sees points at the first occurrence.
    """
    digests: dict[str, str] = {}
    shingles: list[tuple[str, set[str]]] = []
    for source in sources:
        duplicate = ""
        if source.content_sha256:
            first = digests.get(source.content_sha256)
            if first:
                duplicate = first
            else:
                digests[source.content_sha256] = source.url
        if not duplicate and len(source.passage) >= 120:
            current = _shingles(source.passage)
            for earlier_url, earlier in shingles:
                if _jaccard(current, earlier) >= 0.9:
                    duplicate = earlier_url
                    break
            if not duplicate:
                shingles.append((source.url, current))
        if duplicate:
            source.duplicate_of = duplicate
            source.rejected_because = "duplicates an earlier source"


def _mark_irrelevant(question: Question, sources: list[SourceEvidence]) -> None:
    """Reject a source that mentions none of the question's terms.

    Zero overlap is the only rejection this file makes on relevance grounds.
    Above zero the claim-level check takes over: a primary source routinely
    phrases things differently than the question, and rejecting it for that
    would discard the best evidence in the run.
    """
    if not question.terms:
        return
    for source in sources:
        if source.rejected_because:
            continue
        if source.status == SOURCE_RETRIEVAL_FAILED:
            source.rejected_because = "retrieval failed; no content was read"
            continue
        if source.term_coverage == 0.0:
            wanted = ", ".join(question.terms[:4])
            source.rejected_because = (
                f"mentions none of the question's terms ({wanted})"
            )


def assess_sources(
    tool_results: Iterable[Any],
    query: Any,
    *,
    now: float | None = None,
    stale_after_days: int = 730,
) -> ResearchAssessment:
    """Build the source-level half of the assessment."""
    question = parse_question(query)
    assessment = ResearchAssessment(
        question=question,
        stale_after_days=max(0, int(stale_after_days)),
    )
    found: dict[str, SourceEvidence] = {}
    for result in tool_results or ():
        receipt = getattr(result, "operation_receipt", None)
        provenance_items = getattr(receipt, "source_provenance", ()) or ()
        if not provenance_items:
            continue
        content = getattr(result, "content", "")
        if not isinstance(content, str):
            content = ""
        try:
            verification = resolve_tool_result_verification(result).status.value
        except Exception:  # noqa: BLE001 - an unreadable receipt is not verified
            verification = ""
        blocks = _search_blocks(content) if "Source:" in content else {}
        for item in provenance_items:
            url = getattr(item, "url", "")
            status = getattr(item, "status", "")
            if not isinstance(url, str) or not url or not isinstance(status, str):
                continue
            key = _normalize_url(url)
            candidate = _source_from_entry(
                question, url, status, item, content, blocks, verification
            )
            existing = found.get(key)
            rank = {
                SOURCE_RETRIEVAL_FAILED: 1,
                SOURCE_SEARCH_RESULT_ONLY: 2,
                SOURCE_RETRIEVED: 3,
            }
            if existing is None or rank.get(status, 0) > rank.get(existing.status, 0):
                found[key] = candidate
    sources = list(found.values())[:_MAX_SOURCES]
    if not sources:
        return assessment
    assessment.checked = True
    _mark_duplicates(sources)
    _mark_irrelevant(question, sources)
    _mark_freshness(sources, now, assessment.stale_after_days)
    assessment.sources = sources
    assessment.contradictions = _find_contradictions(sources)
    return assessment


def _sentences(answer: str) -> list[str]:
    if not isinstance(answer, str) or not answer.strip():
        return []
    out: list[str] = []
    for paragraph in answer.splitlines():
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        for sentence in _SENTENCE_SPLIT.split(paragraph):
            sentence = sentence.strip()
            if len(sentence) >= 25:
                out.append(sentence)
    return out


def _is_machine_notice(sentence: str) -> bool:
    """Skip the caveats this build appends; they are not research claims."""
    for marker in (
        "Source notice:",
        "Verification notice:",
        "Note: no ",
        "Final verified result:",
        "Verified results:",
        "Unresolved:",
    ):
        if sentence.startswith(marker):
            return True
    return False


def _claim_terms(sentence: str) -> tuple[str, ...]:
    """Content terms of one claim: the words the source must actually contain."""
    terms: list[str] = []
    seen: set[str] = set()
    for token in _tokens(sentence):
        if len(token) < 4 or token in _STOPWORDS:
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?", token):
            continue
        stem = _stem(token)
        if stem in seen:
            continue
        seen.add(stem)
        terms.append(stem)
    return tuple(terms[:12])


def _claim_coverage(sentence: str, passage: str) -> tuple[float, tuple[str, ...]]:
    """Fraction of the *claim's* terms the source passage contains.

    This is deliberately not the question's terms. "The question was about
    inflation" does not support "inflation rose 0.4 points in March"; the
    passage has to contain the claim's own words for the claim to be traced to
    it, and a passage that shares only the topic is exactly the near-miss this
    check exists to expose.
    """
    terms = _claim_terms(sentence)
    if not terms:
        return 0.0, ()
    found = _terms_in(passage)
    matched = tuple(term for term in terms if term in found)
    return round(len(matched) / len(terms), 3), matched


def _best_source(
    sentence: str,
    sources: Sequence[SourceEvidence],
) -> tuple[float, SourceEvidence | None, tuple[str, ...]]:
    best: tuple[float, SourceEvidence | None, tuple[str, ...]] = (0.0, None, ())
    for source in sources:
        if source.status == SOURCE_RETRIEVAL_FAILED:
            continue
        score, matched = _claim_coverage(sentence, source.passage)
        if score > best[0]:
            best = (score, source, matched)
    return best


def attach_claims(assessment: ResearchAssessment, answer: str) -> None:
    """Match each claim in *answer* to the source that best supports it."""
    if not assessment.checked:
        return
    known = {_normalize_url(source.url): source for source in assessment.sources}
    claims: list[ClaimSupport] = []
    for sentence in _sentences(answer):
        if _is_machine_notice(sentence):
            continue
        cited_urls = _SENTENCE_URL_RE.findall(sentence)
        cited = [
            known[_normalize_url(url)]
            for url in cited_urls
            if _normalize_url(url) in known
        ]
        unknown = [url for url in cited_urls if _normalize_url(url) not in known]
        if cited and cited[0].status != SOURCE_RETRIEVED:
            target = cited[0]
            claims.append(
                ClaimSupport(
                    claim=sentence,
                    source_url=target.url,
                    passage_ref=target.location,
                    matched_terms=_claim_terms(sentence)[:8],
                    term_coverage=0.0,
                    verification="cited_unretrieved",
                )
            )
            continue
        if unknown:
            # A URL the run never fetched is not made "supported" by whichever
            # unrelated source happens to share terms with the sentence.
            claims.append(
                ClaimSupport(
                    claim=sentence,
                    source_url=unknown[0].rstrip(".,;:!?"),
                    matched_terms=_claim_terms(sentence)[:8],
                    term_coverage=0.0,
                    verification="cited_unretrieved",
                )
            )
            continue
        # A usable source wins outright: naming a rejected one as the support
        # for a delivered claim would be pointing at evidence this run refused.
        score, source, matched = _best_source(sentence, assessment.usable)
        if source is None or score < _COVERAGE_FLOOR:
            rejected_score, rejected, rejected_terms = _best_source(
                sentence, assessment.rejected
            )
            if rejected is not None and rejected_score >= _COVERAGE_FLOOR:
                claims.append(
                    ClaimSupport(
                        claim=sentence,
                        source_url=rejected.url,
                        passage_ref=rejected.location,
                        matched_terms=rejected_terms,
                        term_coverage=rejected_score,
                        verification="rejected_source",
                    )
                )
                continue
            claims.append(ClaimSupport(claim=sentence, verification="unmatched"))
            continue
        if source.status == SOURCE_SEARCH_RESULT_ONLY:
            verification = "snippet_only"
        elif score >= 0.6:
            verification = "supported"
        else:
            verification = "weak"
        claims.append(
            ClaimSupport(
                claim=sentence,
                source_url=source.url,
                passage_ref=source.location,
                matched_terms=matched,
                term_coverage=score,
                verification=verification,
            )
        )
        if len(claims) >= _MAX_CLAIMS:
            break
    assessment.claims = claims


def assess_research(
    query: Any,
    answer: Any,
    tool_results: Iterable[Any],
    *,
    now: float | None = None,
    stale_after_days: int = 730,
) -> ResearchAssessment:
    """Full assessment: sources, then the answer's claims against them."""
    assessment = assess_sources(
        tool_results, query, now=now, stale_after_days=stale_after_days
    )
    attach_claims(assessment, answer if isinstance(answer, str) else "")
    return assessment


def filter_irrelevant_sources(
    text: str,
    assessment: ResearchAssessment,
) -> tuple[str, list[str]]:
    """Remove material from a rejected source before synthesis.

    A step's prose presents a source's content and its citation together, often
    as one paragraph, so the paragraph is the unit: if it names a rejected URL
    or host, the whole paragraph is withheld and recorded. Dropping only the
    citing sentence would leave the rejected content in the prompt while
    removing the one thing that identified it.

    The goal is that the synthesiser never reads the material, not that the
    answer is rewritten afterwards: a rejected source quoted into the final
    prose is already inside the answer by then.
    """
    if not isinstance(text, str) or not text.strip() or not assessment.rejected:
        return text, []
    targets: list[tuple[str, str]] = []
    for source in assessment.rejected:
        key = _normalize_url(source.url)
        if key:
            targets.append((key, source.host))
    kept: list[str] = []
    removed: list[str] = []
    for paragraph in text.split("\n\n"):
        lowered = paragraph.lower()
        hit = False
        for key, host in targets:
            if key and key in lowered:
                hit = True
            elif host and len(host) > 3 and host in lowered:
                hit = True
            if hit:
                break
        if hit:
            removed.append(paragraph.strip()[:300])
        elif paragraph.strip():
            kept.append(paragraph.strip())
    if not removed:
        return text, []
    return "\n\n".join(kept), removed


__all__ = [
    "ClaimSupport",
    "Contradiction",
    "Question",
    "ResearchAssessment",
    "SourceEvidence",
    "assess_research",
    "assess_sources",
    "attach_claims",
    "coverage",
    "filter_irrelevant_sources",
    "parse_question",
]
