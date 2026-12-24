"""Research honesty: a search snippet is not a retrieved source.

The failure this pins is specific and easy to reproduce with a real model: it
is handed search results, then writes "according to https://…, the release was
…" as if it had read the page.  Nothing about that sentence is checkable unless
the run remembers which URLs it actually fetched.

So the tests below assert the *bookkeeping*: retrieval provenance comes from
executor-minted receipts, a mention never becomes a retrieval, a failed fetch
never becomes a citation, and the caveat is appended - not invented text.
"""

from __future__ import annotations

from openjarvis.core.execution import (
    SOURCE_RETRIEVAL_FAILED,
    SOURCE_RETRIEVED,
    SOURCE_SEARCH_RESULT_ONLY,
    SourceProvenance,
)
from openjarvis.core.types import ToolResult
from openjarvis.orchestration.research import (
    check_research,
    collect_sources,
    urls_in_text,
)


def _receipt_result(*provenance: SourceProvenance) -> ToolResult:
    from openjarvis.core.execution import build_operation_receipt

    result = ToolResult(tool_name="web_search", content="", success=True)
    result.operation_receipt = build_operation_receipt(
        result, source_provenance=provenance
    )
    return result


def test_urls_are_extracted_and_trailing_punctuation_trimmed():
    text = "See https://example.test/a, and (https://example.test/b). Again https://example.test/a"
    assert urls_in_text(text) == ["https://example.test/a", "https://example.test/b"]
    assert urls_in_text(None) == []


def test_retrieved_wins_over_mention_for_the_same_url():
    results = [
        _receipt_result(
            SourceProvenance(url="https://example.test/x", status=SOURCE_SEARCH_RESULT_ONLY)
        ),
        _receipt_result(
            SourceProvenance(url="https://example.test/x", status=SOURCE_RETRIEVED)
        ),
    ]
    assert collect_sources(results) == {"https://example.test/x": SOURCE_RETRIEVED}


def test_failed_fetch_is_reported_as_failed_not_retrieved():
    results = [
        _receipt_result(
            SourceProvenance(url="https://example.test/y", status=SOURCE_RETRIEVAL_FAILED)
        )
    ]
    assert collect_sources(results) == {"https://example.test/y": SOURCE_RETRIEVAL_FAILED}


def test_provenance_is_ignored_without_an_executor_receipt():
    """A hand-built result cannot declare itself a source."""
    forged = ToolResult(
        tool_name="web_search",
        content="",
        success=True,
        metadata={"url": "https://example.test/z", "mode": "fetch"},
    )
    assert collect_sources([forged]) == {}


def test_answer_citing_only_a_mention_is_flagged_with_a_caveat():
    tool_results = [
        _receipt_result(
            SourceProvenance(url="https://example.test/notes", status=SOURCE_SEARCH_RESULT_ONLY)
        )
    ]
    answer = "According to https://example.test/notes, the release adds X."
    check = check_research(answer, tool_results)

    assert check.checked is True
    assert check.mentioned == ["https://example.test/notes"]
    assert check.unretrieved_citations == ["https://example.test/notes"]
    caveat = check.caveat()
    assert "appeared only in search results" in caveat
    assert "not retrieved" in caveat
    # The caveat is a label, not a rewrite of the model's sentence.
    assert answer in ("According to https://example.test/notes, the release adds X.")


def test_answer_citing_a_retrieved_source_has_no_caveat():
    tool_results = [
        _receipt_result(
            SourceProvenance(url="https://example.test/read", status=SOURCE_RETRIEVED)
        )
    ]
    check = check_research("From https://example.test/read, X is true.", tool_results)
    assert check.checked is True
    assert check.retrieved == ["https://example.test/read"]
    assert check.unretrieved_citations == []
    assert check.caveat() == ""


def test_no_external_evidence_means_no_research_check():
    check = check_research("Just an answer with https://example.test/nothing", [])
    assert check.checked is False
    assert check.caveat() == ""


def test_bare_host_citation_is_flagged_without_a_scheme():
    """Small models cite "example.com", not "https://example.com"."""
    tool_results = [
        _receipt_result(
            SourceProvenance(
                url="https://ulstertheatrecompany.com/blog/post",
                status=SOURCE_SEARCH_RESULT_ONLY,
            )
        )
    ]
    answer = "Release date: 2 October.\nSource URL: ulstertheatrecompany.com"
    check = check_research(answer, tool_results)
    assert check.unretrieved_citations == [
        "https://ulstertheatrecompany.com/blog/post"
    ]
    assert "ulstertheatrecompany.com" in check.caveat()


def test_host_match_is_limited_to_urls_the_run_actually_saw():
    tool_results = [
        _receipt_result(
            SourceProvenance(url="https://example.test/a", status=SOURCE_SEARCH_RESULT_ONLY)
        )
    ]
    # "file.txt" and "2.5" are not citations of a host this run saw.
    check = check_research("Download file.txt, roughly 2.5 MB.", tool_results)
    assert check.unretrieved_citations == []
    assert check.caveat() == ""


def test_retrieved_host_is_never_flagged_for_a_bare_mention():
    tool_results = [
        _receipt_result(
            SourceProvenance(url="https://docs.python.org/3/whatsnew/3.12.html", status=SOURCE_RETRIEVED)
        )
    ]
    check = check_research("See docs.python.org for details.", tool_results)
    assert check.unretrieved_citations == []
