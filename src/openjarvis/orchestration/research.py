"""What a run actually read, and what it merely saw a search engine mention.

A search response contains titles, snippets and links.  None of that is a
retrieved page: JARVIS has not seen a single byte of it.  When the answer then
lists those links, a reader reasonably assumes the pages were read, and a model
asked to "summarise the source" will happily quote a snippet as if it were the
source's text.

This module keeps the distinction measurable.  It reads provenance from the
executor-minted operation receipts (never from tool prose), and reports:

* which URLs were actually retrieved (bytes fetched, digest recorded),
* which were only mentioned by a search engine,
* which of the answer's cited URLs fall into the second group.

It never rewrites the answer.  It appends one machine-generated sentence, the
same way the arithmetic consistency check does, because the honest fix is to
label the limitation rather than to invent the missing content.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from openjarvis.core.execution import (
    SOURCE_RETRIEVAL_FAILED,
    SOURCE_RETRIEVED,
    SOURCE_SEARCH_RESULT_ONLY,
)

#: A URL as it appears in prose or a markdown link.  Trailing punctuation is
#: trimmed, because a sentence ends with "." far more often than a URL does.
_URL_RE = re.compile(r"https?://[^\s<>\"'`)\]]+")

_MAX_URLS = 25


def _normalize(url: str) -> str:
    return url.rstrip(".,;:!?").rstrip("/").lower()


def urls_in_text(text: Any) -> list[str]:
    """Return distinct URLs mentioned in *text*, in first-seen order."""
    if not isinstance(text, str) or not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in _URL_RE.findall(text):
        candidate = match.rstrip(".,;:!?")
        key = _normalize(candidate)
        if key and key not in seen:
            seen.add(key)
            found.append(candidate)
        if len(found) >= _MAX_URLS:
            break
    return found


def _host(url: str) -> str:
    """Return the bare host of *url* (no scheme, no ``www.``), or ``""``."""
    try:
        from urllib.parse import urlsplit

        host = urlsplit(url).hostname or ""
    except (TypeError, ValueError):
        return ""
    host = host.lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host if "." in host else ""


def collect_sources_detailed(
    tool_results: Iterable[Any],
) -> dict[str, tuple[str, str]]:
    """Map normalized URL -> ``(original URL, status)`` from executor receipts.

    The original string is kept so a caveat can quote the URL as the tool
    reported it, not a lowercased, slash-stripped approximation that may no
    longer resolve.
    """
    entries: dict[str, tuple[str, str]] = {}
    rank = {
        SOURCE_RETRIEVAL_FAILED: 1,
        SOURCE_SEARCH_RESULT_ONLY: 2,
        SOURCE_RETRIEVED: 3,
    }
    for result in tool_results or ():
        receipt = getattr(result, "operation_receipt", None)
        provenance = getattr(receipt, "source_provenance", ()) or ()
        for item in provenance:
            url = getattr(item, "url", "")
            status = getattr(item, "status", "")
            if not isinstance(url, str) or not url or not isinstance(status, str):
                continue
            key = _normalize(url)
            current = entries.get(key)
            if current is None or rank.get(status, 0) >= rank.get(current[1], 0):
                entries[key] = (url, status)
    return entries


def collect_sources(tool_results: Iterable[Any]) -> dict[str, str]:
    """Map normalized URL -> provenance status from executor receipts.

    A status is only taken from an ``OperationReceipt`` the executor minted.
    ``retrieved`` wins over a mention, and a failed retrieval never becomes a
    retrieved source.
    """
    return {
        key: status
        for key, (_, status) in collect_sources_detailed(tool_results).items()
    }


@dataclass(slots=True)
class ResearchCheck:
    """The measured result of comparing an answer with what was retrieved."""

    checked: bool = False
    retrieved: list[str] = field(default_factory=list)
    mentioned: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    #: URLs the answer cites that were only mentioned in search results.
    unretrieved_citations: list[str] = field(default_factory=list)
    #: URLs the answer cites that appeared in no provenance row from this run
    #: at all: never retrieved, never mentioned, never attempted.
    unknown_citations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "checked": self.checked,
            "retrieved": self.retrieved[:10],
            "mentioned": self.mentioned[:10],
            "failed": self.failed[:10],
            "unretrieved_citations": self.unretrieved_citations[:10],
            "unknown_citations": self.unknown_citations[:10],
        }

    def caveat(self) -> str:
        """Return the sentence to append, or ``""`` when nothing is unproven."""
        sentences: list[str] = []
        if self.unretrieved_citations:
            listed = ", ".join(self.unretrieved_citations[:5])
            sentences.append(
                f"{listed} appeared only in search results; the page content "
                "was not retrieved, so any detail attributed to it comes from "
                "a search snippet rather than the source itself."
            )
        if self.unknown_citations:
            listed = ", ".join(self.unknown_citations[:5])
            verb = "was" if len(self.unknown_citations) == 1 else "were"
            sentences.append(
                f"{listed} {verb} cited but never appeared in any search "
                "result or retrieved page from this run, so that source was "
                "not checked."
            )
        if not sentences:
            return ""
        return "Source notice: " + " ".join(sentences)


def check_research(answer: Any, tool_results: Iterable[Any]) -> ResearchCheck:
    """Compare the answer's cited URLs with the run's retrieval provenance."""
    entries = collect_sources_detailed(tool_results)
    if not entries:
        # Nothing external was touched: there is no research claim to check.
        return ResearchCheck(checked=False)
    check = ResearchCheck(checked=True)
    for key, (url, status) in sorted(entries.items()):
        if status == SOURCE_RETRIEVED:
            check.retrieved.append(url)
        elif status == SOURCE_SEARCH_RESULT_ONLY:
            check.mentioned.append(url)
        elif status == SOURCE_RETRIEVAL_FAILED:
            check.failed.append(url)

    flagged: set[str] = set()
    for url in urls_in_text(answer):
        key = _normalize(url)
        status = entries.get(key, ("", ""))[1]
        if status == SOURCE_SEARCH_RESULT_ONLY:
            check.unretrieved_citations.append(url)
            flagged.add(key)
        elif not status:
            # Cited but absent from every receipt: the run never even saw a
            # search result for it. A fabricated source is not a citation.
            check.unknown_citations.append(url)
            flagged.add(key)

    # A model often drops the scheme: "Source: example.com". That citation was
    # still never retrieved, and leaving it unflagged would let the one shape of
    # citation a small model prefers go unchecked. Matching only the *host of a
    # URL this run actually saw* keeps it precise - an ordinary word that
    # happens to precede a dot is not a citation.
    text = answer if isinstance(answer, str) else ""
    lowered = text.lower()
    if lowered:
        for key, (url, status) in sorted(entries.items()):
            if status != SOURCE_SEARCH_RESULT_ONLY or key in flagged:
                continue
            host = _host(url)
            if host and host in lowered:
                check.unretrieved_citations.append(url)
                flagged.add(key)
    return check


__all__ = [
    "ResearchCheck",
    "check_research",
    "collect_sources",
    "collect_sources_detailed",
    "urls_in_text",
]
