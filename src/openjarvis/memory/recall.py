"""Ranked, project-aware recall over remembered records.

Recall answers one question: *which stored records are worth putting in front of
the model for this query?* It never produces text that is not in the store, and
an empty store or an unmatched query returns an explicitly empty result rather
than a plausible sentence.

Ranking is a documented weighted sum of three signals, not a model judgement:

===========  ======  ==================================================
signal       weight  meaning
===========  ======  ==================================================
relevance    0.55    share of the query's content words the record contains
recency      0.25    exponential decay from ``created_at`` (30-day half-life)
importance   0.20    the record's stored prior, in ``[0, 1]``
===========  ======  ==================================================

Relevance is weighted highest because a recent-but-irrelevant memory is noise.
Recency exists so two equally relevant facts resolve to the newer one; importance
lets "this is a hard constraint" outrank incidental detail.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from openjarvis.memory.store import (
    STATUS_ACTIVE,
    STATUS_CONFLICTED,
    Fact,
    user_in_scope,
)
from openjarvis.tools.storage._query import lexical_terms

#: Days after which a memory's recency contribution halves.
RECENCY_HALF_LIFE_DAYS = 30.0

WEIGHT_RELEVANCE = 0.55
WEIGHT_RECENCY = 0.25
WEIGHT_IMPORTANCE = 0.20


@dataclass(slots=True)
class RecalledMemory:
    """One record plus the evidence that put it in the result."""

    record: Fact
    relevance: float
    recency: float
    importance: float

    @property
    def score(self) -> float:
        return (
            WEIGHT_RELEVANCE * self.relevance
            + WEIGHT_RECENCY * self.recency
            + WEIGHT_IMPORTANCE * self.importance
        )

    def explain(self) -> str:
        return (
            f"relevance {self.relevance:.2f} · recency {self.recency:.2f} · "
            f"importance {self.importance:.2f}"
        )


@dataclass(slots=True)
class RecallResult:
    """The outcome of one recall, including what could not be used."""

    query: str
    project: str = ""
    user_id: str = ""
    items: List[RecalledMemory] = field(default_factory=list)
    #: Records that contradict each other on this subject. Reported, never
    #: resolved here: the caller asks the user instead of guessing.
    conflicts: List[Fact] = field(default_factory=list)
    #: Records that matched but are quarantined or superseded, counted so
    #: "nothing found" is distinguishable from "found but withheld".
    withheld: int = 0

    @property
    def empty(self) -> bool:
        return not self.items

    def texts(self) -> List[str]:
        return [item.record.text for item in self.items]


def relevance(query_tokens: frozenset[str], record: Fact) -> float:
    """Share of the query's content words that appear in *record*."""
    if not query_tokens:
        return 0.0
    tokens = frozenset(lexical_terms(record.text))
    if not tokens:
        return 0.0
    return len(query_tokens & tokens) / len(query_tokens)


def query_tokens(query: str) -> frozenset[str]:
    """Content words of *query*, using the retrieval backends' stopword list.

    Reusing ``lexical_terms`` keeps "relevant" meaning the same thing here as in
    document retrieval: a query of function words ("what is the ...") identifies
    no topic, and a record cannot be relevant to a topic it does not mention.
    """
    return frozenset(lexical_terms(query))


def recency(record: Fact, *, now: Optional[float] = None) -> float:
    """Exponential decay of the record's age, in ``[0, 1]``.

    A record with no timestamp scores 0.5 — unknown age is neither fresh nor
    stale, the same way expiry treats it as "not old".
    """
    created = float(record.created_at or 0.0)
    if created <= 0:
        return 0.5
    moment = time.time() if now is None else float(now)
    age_days = max(0.0, (moment - created) / 86400.0)
    # ln(2) per half-life, so RECENCY_HALF_LIFE_DAYS is literally the age at
    # which a memory's recency contribution halves.
    return math.exp(-math.log(2.0) * age_days / RECENCY_HALF_LIFE_DAYS)


def _in_scope(record: Fact, project: str, user_id: str = "") -> bool:
    """Whether *record* is visible from *project* and *user_id*.

    With a project selected, its own records and global ones are visible;
    another project's records are not. With no project selected only global
    records are visible, so an unnamed context cannot accidentally read one
    project's decisions while working on another. The user/tenant rule is the
    same and applies independently: global (blank user) records are visible to
    everyone, while a scoped record is visible only to its own user.
    """
    record_project = (record.project or "").strip().lower()
    if not project:
        if record_project:
            return False
    elif record_project and record_project != project:
        return False
    return user_in_scope(record, user_id)


def rank(
    records: Sequence[Fact],
    query: str,
    *,
    project: str = "",
    user_id: str = "",
    limit: int = 5,
    now: Optional[float] = None,
) -> RecallResult:
    """Rank *records* for *query* under *project* scope.

    A query with no topical terms (empty, or only function words such as
    "what is it?") identifies no subject, so it matches nothing. Returning the
    newest records instead would inject unrelated facts into a prompt - the same
    failure the lexical backends already avoid by refusing a stopword-only
    query (see ``tools/storage/_query.py``).
    """
    tokens = query_tokens(query)
    result = RecallResult(query=query, project=project, user_id=user_id)
    if not tokens:
        return result
    scored: List[RecalledMemory] = []
    for record in records:
        if not _in_scope(record, project, user_id):
            continue
        if record.status == STATUS_CONFLICTED:
            result.conflicts.append(record)
            result.withheld += 1
            continue
        if not record.recallable:
            if record.status in ("", STATUS_ACTIVE):
                result.withheld += 1
            continue
        item = RecalledMemory(
            record=record,
            relevance=relevance(tokens, record),
            recency=recency(record, now=now),
            importance=float(record.importance),
        )
        if item.relevance <= 0.0:
            # A record sharing no content word with the query cannot answer it.
            continue
        scored.append(item)

    scored.sort(
        key=lambda item: (item.score, item.record.created_at or 0.0),
        reverse=True,
    )
    result.items = scored[: max(0, limit)]
    return result


__all__ = [
    "RECENCY_HALF_LIFE_DAYS",
    "RecallResult",
    "RecalledMemory",
    "WEIGHT_IMPORTANCE",
    "WEIGHT_RECENCY",
    "WEIGHT_RELEVANCE",
    "rank",
    "recency",
    "relevance",
]
