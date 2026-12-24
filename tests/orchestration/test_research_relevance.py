"""Phase 4 B: is the source about the question, and does it support the claim?

Every assertion here is about a measured relationship, not a model judgement:
the fraction of a question's (or claim's) content terms that literally appear in
a source passage, whether a page was fetched, whether two sources are the same
page twice, and whether two retrieved passages state different values for the
same measure. The fixtures are realistic search-and-fetch shapes because the
question is whether the *shipped* code reads them honestly, not whether a fake
can be made to pass.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.core.execution import (
    SOURCE_RETRIEVAL_FAILED,
    SOURCE_RETRIEVED,
    SOURCE_SEARCH_RESULT_ONLY,
    OperationReceipt,
    SourceProvenance,
)
from openjarvis.core.types import ToolResult
from openjarvis.orchestration.relevance import (
    assess_research,
    assess_sources,
    filter_irrelevant_sources,
    parse_question,
)

_NOW = 1796995200.0  # 2026-12-11T00:00:00Z, fixed so ages are deterministic


def _receipt(urls: list[tuple[str, str, str, str]], *, task: str = "t1") -> OperationReceipt:
    """Real receipt with one provenance row per ``(url, status, digest, detail)``."""
    return OperationReceipt(
        contract_id="openjarvis.execution.v1",
        operation_id="op-" + task,
        parent_task_id=task,
        project="",
        operation_type="research",
        requested_action="web_search",
        execution_status="succeeded",
        verification_status="not_verified",
        verification_receipt_id="",
        timestamp=_NOW,
        responsible="tool:web_search",
        tool_call_id="call-1",
        source_provenance=tuple(
            SourceProvenance(
                url=url,
                status=status,
                retrieved_at=_NOW,
                content_sha256=digest,
                detail=detail,
            )
            for url, status, digest, detail in urls
        ),
    )


def _retrieved(url: str, body: str, *, digest: str = "", detail: str = "") -> ToolResult:
    return ToolResult(
        tool_name="web_search",
        content=body,
        operation_receipt=_receipt(
            [(url, SOURCE_RETRIEVED, digest or body[:12], detail or "trafilatura")]
        ),
    )


def _search_only(url: str, title: str, snippet: str) -> ToolResult:
    body = f"### {title}\nSource: {url}\nSummary: {snippet}"
    return ToolResult(
        tool_name="web_search",
        content=body,
        operation_receipt=_receipt([(url, SOURCE_SEARCH_RESULT_ONLY, "", "")]),
    )


def _failed(url: str, detail: str) -> ToolResult:
    return ToolResult(
        tool_name="web_search",
        content=f"Failed to fetch: {detail}",
        success=False,
        operation_receipt=_receipt([(url, SOURCE_RETRIEVAL_FAILED, "", detail)]),
    )


# ---------------------------------------------------------------------------
# Subject 1: economics - one relevant primary page, one irrelevant page, a
# republished duplicate, and a second outlet stating a different value.
# ---------------------------------------------------------------------------


def _economics() -> tuple[str, list[ToolResult]]:
    question = "What was the unemployment rate in Spain in 2024?"
    survey = _retrieved(
        "https://www.ine.es/prensa/epa_t4_2024.pdf",
        "Encuesta de Población Activa\n\n"
        "The unemployment rate in Spain was 11.3% in 2024, according to the "
        "labour force survey.",
    )
    # Same bytes republished under a different URL: a duplicate, not a second
    # source. A reader counting sources would otherwise believe two.
    mirror = _retrieved(
        "https://mirror.example.org/ine-epa-2024",
        "Encuesta de Población Activa\n\n"
        "The unemployment rate in Spain was 11.3% in 2024, according to the "
        "labour force survey.",
    )
    # Zero question terms: a cooking page.
    recipe = _retrieved(
        "https://recipes.example.com/paella",
        "Paella valenciana\n\nHeat the rice with saffron and add the seafood at "
        "the end so it does not overcook.",
    )
    # Same measure, different value: a genuine contradiction the run must not
    # resolve by silently picking one.
    other = _retrieved(
        "https://stats.example.com/spain-labour",
        "Spain labour market\n\nThe unemployment rate in Spain was 12.1% in 2024.",
    )
    return question, [survey, mirror, recipe, other]


def test_an_irrelevant_source_is_rejected_and_a_duplicate_is_not_counted_twice():
    question, results = _economics()
    assessment = assess_sources(results, question, now=_NOW)

    rejected = {source.host: source.rejected_because for source in assessment.rejected}
    assert "recipes.example.com" in rejected
    assert "none of the question's terms" in rejected["recipes.example.com"]
    assert "mirror.example.org" in rejected
    assert "duplicates an earlier source" == rejected["mirror.example.org"]

    usable = {source.host for source in assessment.usable}
    assert usable == {"ine.es", "stats.example.com"}

    # Coverage is a countable fraction of the question's terms and is exposed
    # under that name - never as a confidence-flavoured score.
    ine = next(s for s in assessment.usable if s.host == "ine.es")
    assert ine.term_coverage == 1.0
    assert set(ine.matched_terms) == {"unemployment", "rate", "spain"}


def test_two_retrieved_sources_disagreeing_are_reported_as_a_contradiction():
    question, results = _economics()
    assessment = assess_sources(results, question, now=_NOW)

    assert len(assessment.contradictions) == 1
    conflict = assessment.contradictions[0]
    assert conflict.unit == "%"
    assert {conflict.left_value, conflict.right_value} == {"11.3%", "12.1%"}
    assert {conflict.left_url, conflict.right_url} == {
        "https://www.ine.es/prensa/epa_t4_2024.pdf",
        "https://stats.example.com/spain-labour",
    }


def test_a_claim_supported_by_a_retrieved_page_is_marked_supported():
    question, results = _economics()
    answer = (
        "The unemployment rate in Spain was 11.3% in 2024. "
        "The figure comes from the labour force survey."
    )
    assessment = assess_research(question, answer, results, now=_NOW)

    first = assessment.claims[0]
    assert first.verification == "supported"
    assert first.source_url.endswith("epa_t4_2024.pdf")
    # The passage the supporting text came from is named, so a reader can go
    # and check it instead of trusting the sentence.
    assert first.passage_ref.startswith("paragraph ")


def test_a_claim_that_only_the_rejected_page_supports_is_flagged_not_supported():
    question, results = _economics()
    answer = "Heat the rice with saffron and add the seafood at the very end."
    assessment = assess_research(question, answer, results, now=_NOW)

    claim = assessment.claims[0]
    assert claim.verification == "rejected_source"
    assert claim.source_url.endswith("/paella")
    # A rejected source is never cited as the support for a delivered claim.
    assert claim.source_url not in {s.url for s in assessment.usable}


# ---------------------------------------------------------------------------
# Subject 2: health - a primary identifier, and two doses that are *not* a
# contradiction of one dose.
# ---------------------------------------------------------------------------


def test_two_doses_and_one_dose_are_not_reported_as_contradicting():
    question = "How effective is the measles vaccine after two doses?"
    two_doses = _retrieved(
        "https://doi.org/10.1016/S0140-6736(19)30001-1",
        "Measles vaccine effectiveness\n\n"
        "Two doses of the measles vaccine are 97% effective against measles.",
    )
    one_dose = _retrieved(
        "https://www.who.int/news/measles",
        "Measles\n\nA single dose of the measles vaccine is 93% effective.",
    )
    assessment = assess_sources([two_doses, one_dose], question, now=_NOW)

    # Both are retrieved and both are usable; they simply measure different
    # regimens. A looser rule called this a conflict and would have made the
    # product look broken on a correct pair of sources.
    assert len(assessment.usable) == 2
    assert assessment.contradictions == []


def test_a_document_with_its_own_identifier_is_primary():
    question = "How effective is the measles vaccine after two doses?"
    paper = _retrieved(
        "https://doi.org/10.1016/S0140-6736(19)30001-1",
        "Measles vaccine effectiveness\n\n"
        "Two doses of the measles vaccine are 97% effective against measles.",
    )
    news = _retrieved(
        "https://news.example.com/measles",
        "Measles coverage\n\nThe vaccine is 97% effective after two doses, "
        "according to the study authors.",
    )
    assessment = assess_sources([paper, news], question, now=_NOW)

    kinds = {source.host: source.kind for source in assessment.sources}
    assert kinds["doi.org"] == "primary"
    assert kinds["news.example.com"] == "secondary"
    reasons = {source.kind_reason for source in assessment.sources}
    assert any("DOI" in reason for reason in reasons)
    assert any("another source" in reason for reason in reasons)


# ---------------------------------------------------------------------------
# Subject 3: climate - freshness comes from a date in the document, not the
# fetch time; a snippet-only claim is not "supported".
# ---------------------------------------------------------------------------


def test_a_dated_source_carries_its_age_and_a_stale_one_is_flagged():
    question = "How much has sea level risen since 1993?"
    stale = _retrieved(
        "https://climate.example.org/sea-level-2019",
        "Sea level report\nPublished 12 March 2019\n\n"
        "Sea level has risen about 90 millimetres since 1993.",
    )
    fresh = _retrieved(
        "https://climate.example.org/sea-level-2025",
        "Sea level update\nPublished 2025-06-01\n\n"
        "Sea level has risen about 105 millimetres since 1993.",
    )
    assessment = assess_sources([stale, fresh], question, now=_NOW)

    by_host = {source.url: source for source in assessment.sources}
    old = by_host["https://climate.example.org/sea-level-2019"]
    new = by_host["https://climate.example.org/sea-level-2025"]
    assert old.published == "12 March 2019"
    assert old.age_days > 730 and old.stale is True
    assert new.published == "2025-06-01"
    assert new.age_days < 730 and new.stale is False
    # Both dates came from the text; the fetch clock is not publication time.
    assert old.retrieved_at == new.retrieved_at


def test_a_claim_backed_only_by_a_search_snippet_is_not_supported():
    question = "How much has sea level risen since 1993?"
    snippet = _search_only(
        "https://news.example.com/sea-level",
        "Sea level rise accelerates",
        "Sea level has risen about 105 millimetres since 1993, scientists say.",
    )
    assessment = assess_research(
        question,
        "Sea level has risen about 105 millimetres since 1993.",
        [snippet],
        now=_NOW,
    )

    claim = assessment.claims[0]
    assert claim.verification == "snippet_only"
    assert claim.passage_ref == "search snippet"


def test_a_claim_citing_a_url_that_was_never_fetched_is_marked_as_such():
    question = "How much has sea level risen since 1993?"
    snippet = _search_only(
        "https://news.example.com/sea-level",
        "Sea level rise accelerates",
        "Sea level has risen about 105 millimetres since 1993, scientists say.",
    )
    answer = (
        "Sea level has risen about 105 millimetres since 1993 "
        "(https://news.example.com/sea-level)."
    )
    assessment = assess_research(question, answer, [snippet], now=_NOW)

    assert assessment.claims[0].verification == "cited_unretrieved"


# ---------------------------------------------------------------------------
# Subject 4: technology - a failed fetch never becomes a retrieved source,
# and never disappears from the record either.
# ---------------------------------------------------------------------------


def test_a_failed_retrieval_stays_failed_and_is_never_used_as_evidence():
    question = "When was Python 3.13 released?"
    broken = _failed("https://docs.python.org/3.13/whatsnew", "HTTP 503")
    good = _retrieved(
        "https://www.python.org/downloads/release/python-3130",
        "Python 3.13.0\n\nPython 3.13 was released on 7 October 2024.",
    )
    assessment = assess_sources([broken, good], question, now=_NOW)

    failed = [s for s in assessment.sources if s.status == SOURCE_RETRIEVAL_FAILED]
    assert len(failed) == 1
    assert failed[0].usable is False
    assert "retrieval failed" in failed[0].rejected_because
    assert failed[0].url in {s.url for s in assessment.rejected}

    # The claim is traced to the page that was actually read.
    result = assess_research(
        question,
        "Python 3.13 was released on 7 October 2024.",
        [broken, good],
        now=_NOW,
    )
    assert result.claims[0].verification == "supported"
    assert result.claims[0].source_url.endswith("python-3130")


def test_a_search_block_is_parsed_into_titles_and_snippets():
    question = "What changed in Python 3.13?"
    page = ToolResult(
        tool_name="web_search",
        content=(
            "### Python 3.13 released\n"
            "Source: https://www.python.org/downloads/release/python-3130\n"
            "Summary: Python 3.13 adds an experimental free-threaded build.\n\n"
            "---\n\n"
            "### Unrelated recipe\n"
            "Source: https://recipes.example.com/bread\n"
            "Summary: Knead the dough for ten minutes.\n"
        ),
        operation_receipt=_receipt(
            [
                (
                    "https://www.python.org/downloads/release/python-3130",
                    SOURCE_SEARCH_RESULT_ONLY,
                    "",
                    "",
                ),
                ("https://recipes.example.com/bread", SOURCE_SEARCH_RESULT_ONLY, "", ""),
            ]
        ),
    )
    assessment = assess_sources([page], question, now=_NOW)

    by_host = {source.host: source for source in assessment.sources}
    assert by_host["python.org"].title == "Python 3.13 released"
    assert "free-threaded" in by_host["python.org"].passage
    assert by_host["recipes.example.com"].usable is False


# ---------------------------------------------------------------------------
# Subject 5: history - rejection has to happen before synthesis, so the
# synthesiser never reads the irrelevant text.
# ---------------------------------------------------------------------------


def test_irrelevant_material_is_withheld_before_synthesis_but_relevant_text_survives():
    question = "When did the Berlin Wall fall?"
    wall = _retrieved(
        "https://www.britannica.com/topic/Berlin-Wall",
        "Berlin Wall\n\nThe Berlin Wall fell on 9 November 1989.",
    )
    noise = _retrieved(
        "https://recipes.example.com/cake",
        "Chocolate cake\n\nBake the cake at 180 degrees for 30 minutes.",
    )
    assessment = assess_sources([wall, noise], question, now=_NOW)

    step_text = (
        "The Berlin Wall fell on 9 November 1989. "
        "See https://www.britannica.com/topic/Berlin-Wall for details.\n\n"
        "Chocolate cake is baked at 180 degrees for 30 minutes. "
        "See https://recipes.example.com/cake for the recipe."
    )
    filtered, removed = filter_irrelevant_sources(step_text, assessment)

    assert "9 November 1989" in filtered
    assert "britannica" in filtered
    assert "Chocolate cake" not in filtered
    assert "180 degrees" not in filtered
    assert len(removed) >= 1
    assert any("Chocolate cake" in item for item in removed)


def test_rejection_by_host_catches_a_bare_citation_inside_a_sentence():
    question = "When did the Berlin Wall fall?"
    noise = _retrieved(
        "https://recipes.example.com/cake",
        "Chocolate cake\n\nBake the cake at 180 degrees for 30 minutes.",
    )
    assessment = assess_sources([noise], question, now=_NOW)
    filtered, removed = filter_irrelevant_sources(
        "Baking is easy when you follow recipes.example.com carefully.", assessment
    )
    assert filtered == ""
    assert removed == ["Baking is easy when you follow recipes.example.com carefully."]


# ---------------------------------------------------------------------------
# Subject 6: policy - the public contract of the assessment itself.
# ---------------------------------------------------------------------------


def test_nothing_external_means_nothing_to_check():
    assessment = assess_research("What is the capital of France?", "Paris.", [])
    assert assessment.checked is False
    assert assessment.to_dict() == {"checked": False}
    assert assessment.claims == []


def test_the_reported_shape_names_coverage_rather_than_confidence():
    question, results = _economics()
    assessment = assess_research(
        question,
        "The unemployment rate in Spain was 11.3% in 2024.",
        results,
        now=_NOW,
    )
    payload = assessment.to_dict()
    encoded = json.dumps(payload)

    assert "term_coverage" in encoded
    for forbidden in ("confidence", '"score"', "relevance_score", "certainty"):
        assert forbidden not in encoded
    claim = payload["claims"][0]
    for field in ("claim", "source_url", "passage_ref", "matched_terms", "verification"):
        assert field in claim
    assert payload["claim_status"] == {"supported": 1}


def test_assessment_survives_a_second_answer_attaching_claims():
    """Claims are computed from the delivered answer, so they must be re-derivable."""
    question, results = _economics()
    first = assess_research(question, "", results, now=_NOW)
    assert first.claims == []
    from openjarvis.orchestration.relevance import attach_claims

    attach_claims(first, "The unemployment rate in Spain was 11.3% in 2024.")
    assert [c.verification for c in first.claims] == ["supported"]


def test_question_terms_are_stemmed_and_capped():
    question = parse_question("What were the unemployment rates in Spain and Greece in 2024?")
    assert question.years == (2024,)
    assert "unemployment" in question.terms
    # "rates" and "rate" must collide on one stem, not count twice.
    assert question.terms.count("rate") == 1
    assert len(question.terms) <= 12


@pytest.mark.parametrize(
    "host,expected",
    [
        ("https://www.nasa.gov/report", "primary"),
        ("https://arxiv.org/abs/2401.00001", "primary"),
        ("https://example.com/blog", "unknown"),
    ],
)
def test_source_kind_is_decided_from_the_publisher_not_guessed(host, expected):
    page = _retrieved(host, "A report\n\nSome text about a topic of interest.")
    assessment = assess_sources([page], "a topic of interest", now=_NOW)
    assert assessment.sources[0].kind == expected


def test_a_source_records_whether_its_fetch_was_independently_verified():
    """A retrieved page and a *reproducible* fetch are different facts.

    The provenance row proves a URL was fetched. Only the executor-minted
    verification receipt proves the fetch was checked by a second fetch, so
    the assessment must not infer one from the other.
    """
    from openjarvis.core.types import (
        ToolResult,
        VerificationResult,
        VerificationStatus,
    )
    from openjarvis.core.verification import (
        _RECEIPT_ISSUER_CAPABILITY,
        _issue_verification_receipt,
    )

    plain_url = "https://example.org/plain"
    verified_url = "https://example.org/verified"
    plain = _retrieved(plain_url, "Plain page\n\nBody text about the topic.")

    verification = VerificationResult(
        status=VerificationStatus.VERIFIED,
        verifier="http_request.refetch_digest",
        evidence={"content_read_back_matched": True},
    )
    verified = ToolResult(
        tool_name="http_request",
        content="Verified page\n\nBody text about the topic.",
        success=True,
        verification=verification,
        operation_receipt=_receipt(
            [(verified_url, SOURCE_RETRIEVED, "digest-2", "HTTP 200")]
        ),
    )
    verified.verification_receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="relevance-test",
        invocation_id="relevance-verify-0001",
        tool_name="http_request",
        tool_call_id="call-2",
        verification=verification,
        trusted_verifier_id="http_request.refetch_digest",
        execution_success=True,
    )

    payload = assess_sources([plain, verified], "body text topic", now=_NOW).to_dict()

    by_url = {source["url"]: source for source in payload["usable"]}
    assert by_url[plain_url]["verification"] == "not_verified"
    assert by_url[verified_url]["verification"] == "verified"


def test_a_bare_unit_word_does_not_crash_source_assessment():
    """A unit with no number is not a quantity, and must not raise.

    Live: L4's source assessment crashed with ``TypeError: float() argument must
    be a string or a real number, not 'NoneType'``. The quantity pattern lists
    ``percent``, ``km`` and friends as their own alternatives, so ordinary prose
    that mentions the unit without a number matches with no captured value, and
    ``float(None)`` raises ``TypeError`` - which the ``ValueError`` guard around
    the conversion does not catch. One such sentence took down the whole answer
    after the tools had already done their work.
    """
    from openjarvis.orchestration.relevance import _quantities

    for text in (
        "The share is expressed as a percent of capacity.",
        "Distances are recorded in km on the sign.",
        "This is a percentage point scale, not a percentage.",
        "Neither a million nor a billion appears with a figure.",
    ):
        assert _quantities(text) == [], text

    # Real quantities still parse, so the comparison is not weakened.
    assert _quantities("Output fell 50 percent.") == [(50.0, "%")]
    assert _quantities("Output fell 50%.") == [(50.0, "%")]
    assert _quantities("It is 12.5 km away.") == [(12.5, "km")]
    assert _quantities("A 2 billion rise.") == [(2.0, "billion")]
