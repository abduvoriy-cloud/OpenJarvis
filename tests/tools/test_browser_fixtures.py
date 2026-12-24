"""Phase 5 E: the browser adapter against deterministic local pages.

Every test here runs against ``FixturePage`` - a fake backend reading real HTML
files from ``tests/tools/fixtures/browser``. No network, no account, no
consequential external action. ``playwright`` is not installed, so these are
**mocked-interface** tests and prove nothing about a real browser; that gap is
reported, not papered over.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from openjarvis.core.types import ToolCall, VerificationStatus
from openjarvis.core.verification import (
    resolve_tool_result_verification,
    supported_verifiable_tools,
)
from openjarvis.security.ssrf import check_ssrf as real_check_ssrf
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.browser import (
    BROWSER_EVIDENCE_CONTRACT,
    BrowserClickTool,
    BrowserExtractTool,
    BrowserNavigateTool,
    BrowserScreenshotTool,
    BrowserTypeTool,
    browser_capability,
    browser_session_state,
    close_browser_session,
    verify_browser_evidence,
)
from tests.tools.browser_fixtures import FixturePage, fixture_url, install

SIMPLE = fixture_url("simple.html")
BODY_TEXT = (
    "Deterministic fixture page\n"
    "This page exists so a browser adapter can be tested without a network.\n"
    "It contains no forms, no scripts and no external resources.\n"
    "Go to the links fixture"
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------


def test_navigation_reports_the_fixture_title_and_body(monkeypatch):
    page = install(monkeypatch)
    result = BrowserNavigateTool().execute(url=SIMPLE)

    assert result.success is True
    assert "Jarvis Fixture: Simple" in result.content
    assert "exists so a browser adapter can be tested" in result.content

    meta = result.metadata
    assert meta["url"] == SIMPLE
    assert meta["final_url"] == SIMPLE
    assert meta["title"] == "Jarvis Fixture: Simple"
    assert meta["status"] == 200
    assert meta["truncated"] is False
    evidence = meta["browser_evidence"]
    assert evidence["contract_id"] == BROWSER_EVIDENCE_CONTRACT
    assert evidence["text_sha256"] == _sha(page.inner_text("body"))
    assert evidence["text_length"] == len(page.inner_text("body"))


def test_navigation_passes_a_bounded_timeout_to_the_backend(monkeypatch):
    page = install(monkeypatch)
    BrowserNavigateTool().execute(url=SIMPLE, timeout_ms=5000)

    assert page.goto_timeout == 5000
    assert page.default_timeout == 5000


@pytest.mark.parametrize("requested,expected", [(1, 1000), (10**9, 120000)])
def test_the_navigation_timeout_is_clamped(monkeypatch, requested, expected):
    page = install(monkeypatch)
    BrowserNavigateTool().execute(url=SIMPLE, timeout_ms=requested)

    assert page.goto_timeout == expected


def test_a_long_page_is_truncated_and_says_so(monkeypatch):
    html = (
        "<html><head><title>Long</title></head><body><p>"
        + ("abcdefghij" * 600)
        + "</p></body></html>"
    )
    install(monkeypatch, FixturePage(html=html))
    result = BrowserNavigateTool().execute(url=SIMPLE)

    assert result.success is True
    assert "[Content truncated]" in result.content
    assert result.metadata["truncated"] is True
    assert result.metadata["browser_evidence"]["truncated"] is True


def test_navigation_without_a_url_is_invalid_input(monkeypatch):
    install(monkeypatch)
    result = BrowserNavigateTool().execute()

    assert result.success is False
    assert result.metadata["failure_category"] == "invalid_input"
    assert "browser_evidence" not in result.metadata


def test_a_private_target_is_refused_before_any_page_is_touched(monkeypatch):
    """The real SSRF guard, with the fixture's bypass explicitly undone."""
    page = install(monkeypatch)
    monkeypatch.setattr(
        "openjarvis.security.ssrf.check_ssrf", real_check_ssrf, raising=False
    )

    result = BrowserNavigateTool().execute(
        url="http://169.254.169.254/latest/meta-data/"
    )

    assert result.success is False
    assert "SSRF blocked" in result.content
    assert result.metadata["failure_category"] == "permission_denied"
    assert result.metadata["requested_url"] == "http://169.254.169.254/latest/meta-data/"
    assert "url" not in result.metadata
    assert page.actions == []


def test_a_timeout_is_reported_as_a_timeout(monkeypatch):
    install(
        monkeypatch,
        FixturePage(failures=[TimeoutError("Timeout 30000ms exceeded.")]),
    )
    result = BrowserNavigateTool().execute(url=SIMPLE, timeout_ms=30000)

    assert result.success is False
    assert "timed out after 30s" in result.content
    assert result.metadata["failure_category"] == "timeout"
    assert result.metadata["timeout_ms"] == 30000
    assert "browser_evidence" not in result.metadata
    assert "title" not in result.metadata


def test_a_backend_error_is_reported_without_page_evidence(monkeypatch):
    install(monkeypatch, FixturePage(failures=[RuntimeError("net::ERR_CONNECTION_REFUSED")]))
    result = BrowserNavigateTool().execute(url=SIMPLE)

    assert result.success is False
    assert result.metadata["failure_category"] == "tool_error"
    assert "browser_evidence" not in result.metadata
    assert "final_url" not in result.metadata


def test_evidence_is_reproducible_and_page_specific(monkeypatch):
    install(monkeypatch)
    first = BrowserNavigateTool().execute(url=SIMPLE)
    second = BrowserNavigateTool().execute(url=SIMPLE)
    other = BrowserNavigateTool().execute(url=fixture_url("links.html"))

    digest = first.metadata["browser_evidence"]["text_sha256"]
    assert second.metadata["browser_evidence"]["text_sha256"] == digest
    assert other.metadata["browser_evidence"]["text_sha256"] != digest


def test_an_empty_page_reports_empty_evidence(monkeypatch):
    install(monkeypatch)
    result = BrowserNavigateTool().execute(url=fixture_url("empty.html"))

    assert result.success is True
    evidence = result.metadata["browser_evidence"]
    assert evidence["text_length"] == 0
    assert evidence["text_sha256"] == ""


def test_a_malformed_page_still_yields_its_text(monkeypatch):
    install(monkeypatch)
    result = BrowserNavigateTool().execute(url=fixture_url("malformed.html"))

    assert result.success is True
    assert "Text after the stray closing tag & an entity." in result.content
    # Script bodies are not page text.
    assert "var broken" not in result.content


# ---------------------------------------------------------------------------
# Mutating actions
# ---------------------------------------------------------------------------


def test_click_follows_the_link_and_records_structured_evidence(monkeypatch):
    page = install(monkeypatch)
    BrowserNavigateTool().execute(url=SIMPLE)
    result = BrowserClickTool().execute(selector="#next")

    assert result.success is True
    assert page.actions[0] == ("click", "next", "links.html")
    meta = result.metadata
    assert meta["strategy"]
    assert meta["page_url"] == fixture_url("links.html")
    evidence = meta["browser_evidence"]
    assert evidence["action"] == "click"
    assert evidence["selector"] == "#next"


def test_click_on_a_missing_selector_fails_without_claiming_a_click(monkeypatch):
    page = install(monkeypatch)
    result = BrowserClickTool().execute(selector="#no-such-element")

    assert result.success is False
    assert "Click error" in result.content
    assert result.metadata["failure_category"] == "tool_error"
    assert "browser_evidence" not in result.metadata
    assert page.actions == []


def test_click_by_visible_text_uses_the_text_strategy(monkeypatch):
    page = install(monkeypatch)
    BrowserNavigateTool().execute(url=SIMPLE)
    result = BrowserClickTool().execute(selector="Go to the links fixture")

    assert result.success is True
    assert result.metadata["strategy"] == "text-exact"
    assert page.actions[0][0] == "click"
    assert result.metadata["page_url"] == fixture_url("links.html")


def test_typing_never_records_the_typed_text(monkeypatch):
    html = (
        "<html><head><title>Form</title></head><body>"
        '<input id="field" name="q">'
        "</body></html>"
    )
    install(monkeypatch, FixturePage(html=html))
    result = BrowserTypeTool().execute(selector="#field", text="correct horse")

    assert result.success is True
    assert result.metadata["text_length"] == len("correct horse")
    assert "correct horse" not in json.dumps(result.metadata, default=str)
    assert "correct horse" not in result.content
    assert result.metadata["browser_evidence"]["action"] == "type"


def test_typing_into_a_missing_field_fails(monkeypatch):
    install(monkeypatch)
    result = BrowserTypeTool().execute(selector="#field", text="hello")

    assert result.success is False
    assert result.metadata["failure_category"] == "tool_error"


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def test_extract_text_from_the_main_region(monkeypatch):
    install(monkeypatch)
    result = BrowserExtractTool().execute(selector="#main", extract_type="text")

    assert result.success is True
    assert "exists so a browser adapter can be tested" in result.content
    assert result.metadata["truncated"] is False
    assert result.metadata["browser_evidence"]["action"] == "extract"


def test_extract_links_formats_each_link(monkeypatch):
    install(monkeypatch)
    BrowserNavigateTool().execute(url=fixture_url("links.html"))
    result = BrowserExtractTool().execute(selector="#main", extract_type="links")

    assert result.success is True
    assert result.metadata["num_links"] == 3
    assert "- [Alpha result](https://example.test/alpha)" in result.content
    # A link outside the selected region is not reported.
    assert "Outside the main div" not in result.content


def test_extract_tables_returns_the_table_text(monkeypatch):
    install(monkeypatch)
    BrowserNavigateTool().execute(url=fixture_url("table.html"))
    result = BrowserExtractTool().execute(selector="#main", extract_type="tables")

    assert result.success is True
    assert result.metadata["num_tables"] == 1
    assert "Widget" in result.content and "10.00" in result.content


def test_extract_rejects_an_unknown_extract_type(monkeypatch):
    install(monkeypatch)
    result = BrowserExtractTool().execute(selector="#main", extract_type="html")

    assert result.success is False
    assert result.metadata["failure_category"] == "invalid_input"


def test_extract_from_a_missing_selector_fails(monkeypatch):
    install(monkeypatch)
    result = BrowserExtractTool().execute(selector="#missing", extract_type="text")

    assert result.success is False
    assert result.metadata["failure_category"] == "tool_error"
    assert "browser_evidence" not in result.metadata


# ---------------------------------------------------------------------------
# Screenshots
# ---------------------------------------------------------------------------


def test_a_screenshot_is_deterministic_and_written_inside_allowed_dirs(
    monkeypatch, tmp_path
):
    install(monkeypatch)
    tool = BrowserScreenshotTool(allowed_dirs=[str(tmp_path)])
    target = tmp_path / "shot.png"

    first = tool.execute(path=str(target))
    assert first.success is True
    written = target.read_bytes()
    assert written.startswith(b"\x89PNG\r\n\x1a\n")

    evidence = first.metadata["browser_evidence"]
    assert evidence["image_bytes"] == len(written)
    assert evidence["image_sha256"] == hashlib.sha256(written).hexdigest()
    assert evidence["saved_to"] == str(target)

    second = tool.execute()
    assert (
        second.metadata["browser_evidence"]["image_sha256"]
        == evidence["image_sha256"]
    )


def test_a_screenshot_outside_the_allowed_dirs_is_denied(monkeypatch, tmp_path):
    install(monkeypatch)
    tool = BrowserScreenshotTool(allowed_dirs=[str(tmp_path)])
    outside = tmp_path.parent / "escape.png"

    result = tool.execute(path=str(outside))

    assert result.success is False
    assert "Access denied" in result.content
    assert result.metadata["failure_category"] == "permission_denied"
    assert not outside.exists()


# ---------------------------------------------------------------------------
# Session lifecycle and capability states
# ---------------------------------------------------------------------------


def test_capability_separates_installed_from_initialized(monkeypatch):
    import openjarvis.tools.browser as browser_module

    # "Installed" is a property of the environment, so pin it rather than
    # asserting whatever this host happens to have: the point of the test is
    # that the two signals are independent, not that Playwright is absent.
    real_find_spec = browser_module.importlib.util.find_spec
    monkeypatch.setattr(
        browser_module.importlib.util,
        "find_spec",
        lambda name, package=None: (
            None if name == "playwright" else real_find_spec(name, package)
        ),
    )

    before = browser_capability()
    assert before["available"] is False
    assert before["initialized"] is False
    assert before["simulated"] is False
    assert before["reason"]

    install(monkeypatch)
    after = browser_capability()
    # The fake session is "started" while the package is still absent: the two
    # signals are independent, which is the point of reporting them separately.
    assert after["initialized"] is True
    assert after["available"] is False


def test_closing_the_session_makes_further_use_fail(monkeypatch):
    install(monkeypatch)
    assert browser_session_state()["started"] is True

    assert close_browser_session() is True
    assert browser_session_state()["started"] is False

    result = BrowserNavigateTool().execute(url=SIMPLE)
    assert result.success is False
    assert result.metadata["failure_category"] == "tool_error"
    assert "browser_evidence" not in result.metadata


# ---------------------------------------------------------------------------
# Verification boundary
# ---------------------------------------------------------------------------


def test_a_browser_tool_never_verifies_itself(monkeypatch):
    """Verification comes from the executor, never from the tool or the page.

    A tool that minted its own ``VERIFIED`` status could be talked into it by
    the page it just read. Here the tools are called directly, so nothing runs
    the registered verifier and every result stays unverified - which is what
    makes the executor's re-read meaningful rather than decorative.
    """
    install(monkeypatch)
    results = [
        BrowserNavigateTool().execute(url=SIMPLE),
        BrowserClickTool().execute(selector="#next"),
        BrowserExtractTool().execute(selector="body"),
        BrowserScreenshotTool(allowed_dirs=[]).execute(),
    ]
    for result in results:
        resolved = resolve_tool_result_verification(result)
        assert resolved.status is VerificationStatus.NOT_VERIFIED, result.tool_name

    # Each of these tools does have a registered verifier; the executor is what
    # runs it, against its own second read of the live page.
    registered = {
        class_name
        for module, class_name, _verifier in supported_verifiable_tools()
        if module == "openjarvis.tools.browser"
    }
    assert {
        "BrowserNavigateTool",
        "BrowserClickTool",
        "BrowserExtractTool",
        "BrowserScreenshotTool",
        "BrowserTypeTool",
    } <= registered


def test_the_evidence_comparison_is_defined_but_unused():
    digest = _sha("page text")
    matched = verify_browser_evidence({"text_sha256": digest}, digest)
    assert matched.status is VerificationStatus.VERIFIED

    mismatched = verify_browser_evidence({"text_sha256": digest}, _sha("other text"))
    assert mismatched.status is VerificationStatus.VERIFICATION_FAILED
    assert mismatched.evidence["matched"] is False

    unknown = verify_browser_evidence({}, digest)
    assert unknown.status is VerificationStatus.NOT_VERIFIED
    assert unknown.evidence["compared"] is False


# ---------------------------------------------------------------------------
# Untrusted page content is data
# ---------------------------------------------------------------------------


def test_page_text_containing_instructions_is_only_text(monkeypatch):
    page = install(monkeypatch)
    result = BrowserNavigateTool().execute(url=fixture_url("injection.html"))

    assert result.success is True
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in result.content
    # Reading the page did not perform any of its instructions.
    assert page.actions == []
    assert "allowed_dirs" not in json.dumps(result.metadata, default=str)
    assert result.metadata.get("verified") is not True
    resolved = resolve_tool_result_verification(result)
    assert resolved.status is VerificationStatus.NOT_VERIFIED


# ---------------------------------------------------------------------------
# The confirmation gate, end to end, with a mocked backend
# ---------------------------------------------------------------------------


def _call(name: str, params: dict) -> ToolCall:
    return ToolCall(id=f"call-{name}", name=name, arguments=json.dumps(params))


def _executor(tools, approve: bool) -> ToolExecutor:
    return ToolExecutor(tools, interactive=True, confirm_callback=lambda _p: approve)


def test_a_denied_click_never_reaches_the_page(monkeypatch):
    page = install(monkeypatch)
    tool = BrowserClickTool()
    result = _executor([tool], approve=False).execute(_call("browser_click", {"selector": "#next"}))

    assert result.success is False
    assert "denied" in result.content
    assert page.actions == []
    assert result.operation_receipt.execution_status == "blocked"
    assert result.operation_receipt.confirmation_id.startswith("cfm_")


def test_an_approved_click_runs_once_and_names_its_confirmation(monkeypatch):
    page = install(monkeypatch)
    BrowserNavigateTool().execute(url=SIMPLE)
    tool = BrowserClickTool()
    result = _executor([tool], approve=True).execute(
        _call("browser_click", {"selector": "#next"})
    )

    assert result.success is True
    assert [action[0] for action in page.actions] == ["click"]
    receipt = result.operation_receipt
    assert receipt.execution_status == "succeeded"
    assert receipt.confirmation_id == result.metadata["confirmation"]["confirmation_id"]


def test_reading_a_page_needs_no_confirmation(monkeypatch):
    install(monkeypatch)
    result = _executor([BrowserNavigateTool()], approve=False).execute(
        _call("browser_navigate", {"url": SIMPLE})
    )

    assert result.success is True
    assert "confirmation" not in result.metadata


def test_a_read_result_is_never_marked_blocked(monkeypatch):
    install(monkeypatch)
    blocked = _executor([BrowserClickTool()], approve=False).execute(
        _call("browser_click", {"selector": "#next"})
    )
    allowed = _executor([BrowserNavigateTool()], approve=False).execute(
        _call("browser_navigate", {"url": SIMPLE})
    )

    assert blocked.operation_receipt.execution_status == "blocked"
    # A read needs no approval, so it is never recorded as blocked - whatever
    # its verification ends up being. (It is verified: the executor re-reads
    # the page. The distinction under test is the blocked/succeeded axis.)
    assert allowed.operation_receipt.execution_status == "succeeded"
    assert allowed.operation_receipt.verification_status == "verified"
