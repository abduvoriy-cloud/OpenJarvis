"""Query preparation shared by the lexical memory backends.

The FTS5 and BM25 backends both turn a query into an ``OR`` of its tokens. That
is the right behaviour for content words - a document is relevant if it contains
*any* of them - but it makes function words dangerous. ``"the"`` occurs in most
English documents, so a query like *"Find the latest Python release"* matches a
note about jasmine tea purely because both contain "the", and so does the query
``"the"`` on its own.

Measured on the shipped backends with one tea note indexed:

==========================  =========  =========
query                       sqlite     bm25
==========================  =========  =========
``the``                     ``1e-6``   ``0.2877``
``Find the latest Pyth...``  ``1e-6``   ``0.2877``
``which drink do I prefer``  ``3e-6``   ``0.6832``
==========================  =========  =========

Every one of those rows was reported as a successful retrieval, so the step
prompt received the tea note and ``memory.used`` said "yes". The scores do not
separate the cases: a real sparse match can score ``1e-6`` too.

Dropping function words from the *query* fixes it at the cause without touching
ranking: a query with no content words left cannot express a topic, so it is not
searched at all. Only the module above is filtered - stored documents keep their
function words, so phrases remain intact once a document is selected.

This is lexical retrieval only. Dense/embedding backends get the query as the
user wrote it, because their similarity does not depend on shared tokens.
"""

from __future__ import annotations

from typing import List

#: English function words. Deliberately contains no content word: no verbs of
#: asking ("find", "show", "search") and no topic nouns, so a query keeps every
#: word that could identify a document.
_STOPWORDS = frozenset(
    """
    a about above after again against all am an and any are aren as at be
    because been before being below between both but by can could did do does
    doing don down during each few for from further had has have having he her
    here hers herself him himself his how i if in into is it its itself just me
    more most my myself no nor not now of off on once only or other our ours
    ourselves out over own s same she should so some such t than that the their
    theirs them themselves then there these they this those through to too under
    until up very was we were what when where which while who whom why will with
    would you your yours yourself yourselves
    """.split()
)


def lexical_terms(query: str) -> List[str]:
    """Return *query*'s content words, lowercased, in order, without duplicates.

    Splitting mirrors what the backends do: on any non-alphanumeric character,
    so ``"user's"`` becomes ``user`` and ``s`` (and ``s`` is dropped).
    """
    terms: List[str] = []
    seen = set()
    for raw in (query or "").split():
        for term in "".join(ch if ch.isalnum() else " " for ch in raw).split():
            lowered = term.lower()
            if lowered in _STOPWORDS or lowered in seen:
                continue
            seen.add(lowered)
            terms.append(lowered)
    return terms


def lexical_query(query: str) -> str:
    """Return the searchable form of *query*, or ``""`` when it has no topic.

    An empty result means the query was made only of function words. Search would
    match documents for grammatical reasons, not topical ones, so the caller must
    return no results rather than pass it on.
    """
    return " ".join(lexical_terms(query))


__all__ = ["lexical_query", "lexical_terms"]
