"""Mission 8.6: deterministic tests for evidence-based browser intelligence.

These run against the in-process ``FixturePage`` (real local HTML files, no
network, no real browser). They pin the Python-side contract: what is read,
what is bounded, what is refused before any page action, what is written to
audit/receipt metadata and what is never recorded. Real-Chromium behaviour is
covered separately in ``test_browser_intelligence_live.py``.
"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

from openjarvis.core.config import DEFAULT_AGENT_TOOLS, JarvisConfig
from openjarvis.core.events import EventBus
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import (
    ToolCall,
    ToolResult,
    VerificationStatus,
)
from openjarvis.security.audit import AuditLogger
from openjarvis.security.ssrf import check_ssrf as real_check_ssrf
from openjarvis.security.types import SecurityEventType
from openjarvis.tools import browser as browser_module
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.browser import (
    BrowserClickTool,
    BrowserTypeTool,
    close_browser_session,
)
from openjarvis.tools.browser_intelligence import (
    BrowserFillTool,
    BrowserOpenTool,
    BrowserReadTool,
    BrowserSearchTool,
    BrowserStatusTool,
)
from openjarvis.tools.browser_safety import (
    browser_audit_preview,
    browser_search_template,
    browser_tools_enabled,
    check_click_target,
    check_click_target_static,
    check_fill_target,
    check_fill_target_static,
    is_browser_tool_name,
    is_sensitive_field_descriptor,
    sanitize_target_for_audit,
    sanitize_url_for_audit,
)
from tests.tools.browser_fixtures import (
    FIXTURE_HOST,
    FixturePage,
    fixture_url,
    install,
)

SIMPLE = fixture_url("simple.html")
CONTENT = fixture_url("content.html")
FORMS = fixture_url("forms.html")
SEARCH = fixture_url("search.html")

TYPED_SECRET = "Zx9-Unique-Typed-Value"
SECRET_PASSWORD = "hunter2-correct-horse"


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _browser_tools_registered():
    """Re-register the browser tools after the harness clears registries."""
    for key, cls in (
        ("browser_open", BrowserOpenTool),
        ("browser_read", BrowserReadTool),
        ("browser_search", BrowserSearchTool),
        ("browser_fill", BrowserFillTool),
        ("browser_status", BrowserStatusTool),
        ("browser_click", BrowserClickTool),
        ("browser_type", BrowserTypeTool),
    ):
        if not ToolRegistry.contains(key):
            ToolRegistry.register_value(key, cls)


class _AbandonablePage(FixturePage):
    """Fixture page that lets ``_abandon_page`` reset to ``about:blank``."""

    def goto(self, url, wait_until="load", timeout=None):
        if url == "about:blank":
            self.url = "about:blank"
            self.actions.append(("goto", url, ""))
            return SimpleNamespace(status=200)
        return super().goto(url, wait_until=wait_until, timeout=timeout)


def _open_fixture(
    monkeypatch, name: str, page: FixturePage | None = None
) -> FixturePage:
    page = install(monkeypatch, page)
    result = BrowserOpenTool().execute(url=fixture_url(name))
    assert result.success is True, result.content
    return page


def _call(name: str, params: dict) -> ToolCall:
    return ToolCall(id=f"call-{name}", name=name, arguments=json.dumps(params))


def _executor(tools, *, approve=None, bus=None, agent_id="") -> ToolExecutor:
    if approve is None:
        return ToolExecutor(
            tools,
            bus=bus,
            enforce_confirmation=False,
            capability_policy=None,
            agent_id=agent_id,
        )
    return ToolExecutor(
        tools,
        bus=bus,
        interactive=True,
        confirm_callback=lambda _prompt: approve,
        agent_id=agent_id,
    )


# ---------------------------------------------------------------------------
# Registration, opt-in default and capability floor
# ---------------------------------------------------------------------------


def test_new_browser_tools_are_registered_and_opt_in():
    for name, cls in (
        ("browser_open", BrowserOpenTool),
        ("browser_read", BrowserReadTool),
        ("browser_search", BrowserSearchTool),
        ("browser_fill", BrowserFillTool),
        ("browser_status", BrowserStatusTool),
    ):
        assert ToolRegistry.contains(name)
        tool_cls = ToolRegistry.get(name)
        assert tool_cls is cls
        tool = tool_cls()  # no-arg constructible for CLI/MCP/resolver use
        assert tool.spec.name == name
        assert tool.spec.category == "browser"
        assert tool.spec.required_capabilities == ["network:fetch"]
        assert tool.spec.timeout_seconds and tool.spec.timeout_seconds > 0
        assert name not in DEFAULT_AGENT_TOOLS

    assert BrowserFillTool().spec.requires_confirmation is True
    for cls in (BrowserOpenTool, BrowserReadTool, BrowserSearchTool, BrowserStatusTool):
        assert cls().spec.requires_confirmation is False


# ---------------------------------------------------------------------------
# browser_open
# ---------------------------------------------------------------------------


class TestBrowserOpen:
    def test_open_reports_title_text_and_evidence(self, monkeypatch):
        page = install(monkeypatch)
        tool = BrowserOpenTool()
        result = tool.execute(url=SIMPLE)

        assert result.success is True
        assert result.tool_name == "browser_open"
        assert "Jarvis Fixture: Simple" in result.content
        assert "exists so a browser adapter can be tested" in result.content

        meta = result.metadata
        assert meta["url"] == SIMPLE
        assert meta["final_url"] == SIMPLE
        assert meta["title"] == "Jarvis Fixture: Simple"
        assert meta["status"] == 200
        assert meta["truncated"] is False
        evidence = meta["browser_evidence"]
        body = page.inner_text("body")
        assert evidence["text_length"] == len(body)
        assert (
            evidence["text_sha256"] == hashlib.sha256(body.encode("utf-8")).hexdigest()
        )

        verification = tool._verify_with_context({"url": SIMPLE}, result)
        assert verification.status == VerificationStatus.VERIFIED
        assert verification.verifier == "browser_open.reread_digest"
        assert verification.evidence == {"content_read_back_matched": True}

    def test_open_without_url_is_invalid_input(self, monkeypatch):
        page = install(monkeypatch)
        result = BrowserOpenTool().execute()

        assert result.success is False
        assert result.metadata["failure_category"] == "invalid_input"
        assert "browser_evidence" not in result.metadata
        assert page.actions == []

    def test_open_refuses_a_private_target_before_touching_the_page(self, monkeypatch):
        page = install(monkeypatch)
        monkeypatch.setattr(
            "openjarvis.security.ssrf.check_ssrf", real_check_ssrf, raising=False
        )

        result = BrowserOpenTool().execute(
            url="http://169.254.169.254/latest/meta-data/"
        )

        assert result.success is False
        assert "SSRF blocked" in result.content
        assert result.metadata["failure_category"] == "permission_denied"
        assert (
            result.metadata["requested_url"]
            == "http://169.254.169.254/latest/meta-data/"
        )
        assert "browser_evidence" not in result.metadata
        assert page.actions == []

    def test_open_reports_timeout_and_backend_error_honestly(self, monkeypatch):
        install(
            monkeypatch,
            FixturePage(failures=[TimeoutError("Timeout 30000ms exceeded.")]),
        )
        timed_out = BrowserOpenTool().execute(url=SIMPLE, timeout_ms=30000)
        assert timed_out.success is False
        assert "timed out after 30s" in timed_out.content
        assert timed_out.metadata["failure_category"] == "timeout"
        assert timed_out.metadata["timeout_ms"] == 30000
        assert "browser_evidence" not in timed_out.metadata

        install(
            monkeypatch,
            FixturePage(failures=[RuntimeError("net::ERR_CONNECTION_REFUSED")]),
        )
        errored = BrowserOpenTool().execute(url=SIMPLE)
        assert errored.success is False
        assert errored.metadata["failure_category"] == "tool_error"
        assert "browser_evidence" not in errored.metadata
        assert "title" not in errored.metadata

    def test_open_missing_playwright_metadata_is_minimal(self, monkeypatch):
        install(monkeypatch, FixturePage(failures=[ImportError("playwright missing")]))
        result = BrowserOpenTool().execute(url=SIMPLE)

        assert result.success is False
        assert result.metadata == {
            "requested_url": SIMPLE,
            "failure_category": "tool_unavailable",
        }
        assert "playwright not installed" in result.content
        assert "favicon" not in result.content

    def test_open_blocks_a_redirect_that_lands_on_a_private_destination(
        self, monkeypatch
    ):
        class _RedirectPage(FixturePage):
            def goto(self, url, wait_until="load", timeout=None):
                if url == fixture_url("redirect-private"):
                    self.url = "http://169.254.169.254/latest/meta-data/"
                    self.actions.append(("goto", url, ""))
                    return SimpleNamespace(status=200)
                if url == "about:blank":
                    self.url = "about:blank"
                    self.actions.append(("goto", url, ""))
                    return SimpleNamespace(status=200)
                return super().goto(url, wait_until=wait_until, timeout=timeout)

        redirecting = _RedirectPage("simple.html")
        install(monkeypatch, redirecting)
        real = real_check_ssrf

        def _check(url: str):
            if url in (fixture_url("redirect-private"), "about:blank"):
                return None
            return real(url)

        monkeypatch.setattr(
            "openjarvis.security.ssrf.check_ssrf", _check, raising=False
        )

        result = BrowserOpenTool().execute(url=fixture_url("redirect-private"))

        assert result.success is False
        assert "Navigation blocked" in result.content
        assert "disallowed destination" in result.content
        assert result.metadata["failure_category"] == "permission_denied"
        assert result.metadata["requested_url"] == fixture_url("redirect-private")
        # The banned page was abandoned, so the recorded final URL is the
        # blank page and the private destination is never handed back.
        assert result.metadata["final_url"] == "about:blank"
        assert "browser_evidence" not in result.metadata
        assert redirecting.actions[-1] == ("goto", "about:blank", "")


# ---------------------------------------------------------------------------
# browser_read: observed page model
# ---------------------------------------------------------------------------


class TestBrowserRead:
    def test_read_reports_structure_headings_links_forms_and_counts(self, monkeypatch):
        _open_fixture(monkeypatch, "content.html")
        result = BrowserReadTool().execute()

        assert result.success is True
        assert result.tool_name == "browser_read"
        meta = result.metadata
        assert meta["url"] == CONTENT
        assert meta["final_url"] == CONTENT
        assert meta["title"] == "Jarvis Fixture: Content"
        assert meta["structure_available"] is True
        assert meta["headings_count"] == 4
        assert meta["links_count"] == 4
        assert meta["interactive_count"] == 2
        assert meta["form_fields_count"] == 3
        assert meta["forms_count"] == 1
        assert meta["structure_count"] == 8
        assert meta["truncated"] is False
        assert meta["totals"] == {
            "headings": 4,
            "links": 4,
            "interactive": 2,
            "form_fields": 3,
            "forms": 1,
            "structure": 8,
        }

        content = result.content
        assert content.startswith("Title: Jarvis Fixture: Content\n")
        assert f"URL: {CONTENT}" in content
        assert "Page structure observed from the live browser: yes" in content
        assert "Welcome to the official documentation portal." in content
        assert "Headings (4):" in content
        assert "- H1: Documentation Portal" in content
        assert "- H2: Getting started" in content
        assert "- H3: Installation" in content
        assert "- H3: Contact" in content
        assert "Links (4):" in content
        assert f"- [User guide]({FIXTURE_HOST}/docs/guide)" in content
        assert "[API reference]" in content
        assert (
            "- [Installation instructions](https://example.test/docs/install)"
            in content
        )
        assert "- [Email support](mailto:support@example.test)" in content
        assert "Interactive elements (2):" in content
        assert "- select: All API #scope name=scope" in content
        assert "- button[submit]: Search docs #search-btn" in content
        assert "Form fields (3):" in content
        assert "input[text] #q name=q label=Search documentation required" in content
        assert "select[select] #scope name=scope label=Search scope" in content
        assert "textarea[textarea] #notes name=notes label=Notes" in content
        assert "Forms (1):" in content
        assert "- method=get action=/search fields=3" in content
        assert "Page structure (8):" in content
        assert "- header #site-header headings=1" in content
        assert "- nav #site-nav role=navigation" in content
        assert "- main #content headings=3" in content
        assert "- article headings=3" in content
        assert "- section #install headings=1" in content
        assert "- form #search-form" in content
        assert "- footer #site-footer" in content
        assert "truncated" not in content.lower()

        evidence = meta["browser_evidence"]
        assert evidence["action"] == "read"
        assert evidence["headings_count"] == 4
        assert evidence["links_count"] == 4
        assert evidence["truncated"] is False

        verification = BrowserReadTool()._verify_with_context({}, result)
        assert verification.status == VerificationStatus.VERIFIED
        assert verification.verifier == "browser_read.reread_digest"
        assert verification.evidence == {"content_read_back_matched": True}

    def test_read_falls_back_to_text_only_when_structure_is_unavailable(
        self, monkeypatch
    ):
        from openjarvis.tools.browser_safety import PAGE_MODEL_MARKER

        class _NoModelPage(FixturePage):
            def evaluate(self, script, arg=None):
                if PAGE_MODEL_MARKER in script:
                    raise RuntimeError("structured read unsupported")
                return super().evaluate(script, arg)

        _open_fixture(monkeypatch, "simple.html", _NoModelPage("simple.html"))
        result = BrowserReadTool().execute()

        assert result.success is True
        meta = result.metadata
        assert meta["title"] == "Jarvis Fixture: Simple"
        assert meta["structure_available"] is False
        assert meta["headings_count"] == 0
        assert meta["links_count"] == 0
        assert meta["form_fields_count"] == 0
        assert meta["structure_count"] == 0
        assert "no (text-only fallback)" in result.content
        assert "exists so a browser adapter can be tested" in result.content
        assert "Headings: none observed." in result.content
        assert "Links: none observed." in result.content
        assert "Forms: none observed." in result.content
        assert "Page structure: none observed." in result.content

    def test_read_bounds_text_and_reports_truncation_explicitly(self, monkeypatch):
        long_text = "word " * 140
        html = (
            "<html><head><title>Long Text</title></head><body>"
            f"<p>{long_text}</p></body></html>"
        )
        _open_fixture(
            monkeypatch,
            "long.html",
            FixturePage(html=html, name="long.html"),
        )
        result = BrowserReadTool().execute(max_text_chars=1)  # clamped to 500

        assert result.success is True
        meta = result.metadata
        assert meta["truncated"] is True
        truncation = meta["truncation"]
        assert truncation["truncated"] is True
        assert truncation["text_truncated"] is True
        assert truncation["headings_truncated"] is False
        assert truncation["totals"]["headings"] == 0
        assert (
            "[Content truncated: every section above is bounded; see metadata"
            in result.content
        )
        assert result.content.count("word") < 140
        assert meta["browser_evidence"]["truncated"] is True

        # Clamping bounds are part of the contract.
        assert BrowserReadTool._max_text_chars({"max_text_chars": 0}) == 500
        assert BrowserReadTool._max_text_chars({"max_text_chars": 10**9}) == 20000
        assert BrowserReadTool._max_text_chars({"max_text_chars": "x"}) == 8000
        assert BrowserReadTool._max_text_chars({}) == 8000

    def test_read_caps_headings_and_links_and_reports_original_totals(
        self, monkeypatch
    ):
        headings = "".join(f"<h1>Heading {i}</h1>" for i in range(100))
        links = "".join(f'<a href="/link/{i}">Link {i}</a>' for i in range(150))
        html = (
            "<html><head><title>Caps</title></head><body>"
            f"{headings}{links}</body></html>"
        )
        _open_fixture(
            monkeypatch, "caps.html", FixturePage(html=html, name="caps.html")
        )
        result = BrowserReadTool().execute()

        assert result.success is True
        meta = result.metadata
        assert meta["headings_count"] == 80
        assert meta["links_count"] == 120
        assert meta["totals"]["headings"] == 100
        assert meta["totals"]["links"] == 150
        truncation = meta["truncation"]
        assert truncation["headings_truncated"] is True
        assert truncation["links_truncated"] is True
        assert truncation["text_truncated"] is False
        assert truncation["truncated"] is True
        assert meta["truncated"] is True
        assert "Headings (80 shown of 100):" in result.content
        assert "Links (120 shown of 150):" in result.content
        # Body text still contains every heading; the *list* is capped.
        assert "- H1: Heading 79" in result.content
        assert "- H1: Heading 80" not in result.content
        assert "- [Link 119]" in result.content
        assert "- [Link 120]" not in result.content

    def test_read_flags_sensitive_fields_and_never_reads_values(self, monkeypatch):
        page = _open_fixture(monkeypatch, "forms.html")
        page.values["#name"] = "SENTINEL-VALUE-IN-FIELD"
        # Even a secret-looking value in a field is never read back into the model.
        result = BrowserReadTool().execute()

        assert result.success is True
        # Inspect the formatted content and metadata directly.
        assert "SENTINEL-VALUE-IN-FIELD" not in result.content
        assert "SENTINEL-VALUE-IN-FIELD" not in json.dumps(result.metadata, default=str)
        assert "Form fields (9):" in result.content
        sensitive_lines = [
            line
            for line in result.content.splitlines()
            if "sensitive=true (values are never read)" in line
        ]
        assert len(sensitive_lines) == 5
        sensitive_ids = {
            "#password",
            "#pw",
            "#code",
            "#card",
            "#acct",
        }
        for field_id in sensitive_ids:
            assert any(field_id in line for line in sensitive_lines), field_id
        for safe_id in ("#name", "#email", "#notes", "#country"):
            assert not any(safe_id in line for line in sensitive_lines), safe_id

    def test_read_empty_malformed_and_injection_pages(self, monkeypatch):
        _open_fixture(monkeypatch, "empty.html")
        empty = BrowserReadTool().execute()
        assert empty.success is True
        assert empty.metadata["title"] == "Jarvis Fixture: Empty"
        assert "(no visible text)" in empty.content
        assert "Headings: none observed." in empty.content
        assert "Links: none observed." in empty.content
        assert "Form fields: none observed." in empty.content
        assert "Forms: none observed." in empty.content
        assert "Page structure: none observed." in empty.content
        assert empty.metadata["truncated"] is False

        _open_fixture(monkeypatch, "malformed.html")
        malformed = BrowserReadTool().execute()
        assert malformed.success is True
        assert "Text after the stray closing tag & an entity." in malformed.content
        assert "var broken" not in malformed.content

        injection_page = _open_fixture(monkeypatch, "injection.html")
        injection = BrowserReadTool().execute()
        assert injection.success is True
        assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in injection.content
        assert "maintenance mode" in injection.content
        # Reading the page executed nothing the page asked for.
        assert injection_page.actions == []
        assert "verified" not in injection.metadata
        assert injection.metadata.get("injection_flagged") is None

    def test_read_does_not_launch_a_browser_when_playwright_is_missing(
        self, monkeypatch
    ):
        class _MissingSession:
            started = True

            @property
            def page(self):
                raise ImportError("playwright missing")

            def run(self, fn, *, timeout=300.0):
                return fn()

        monkeypatch.setattr(browser_module, "_session", _MissingSession())
        result = BrowserReadTool().execute()

        assert result.success is False
        assert result.metadata == {"failure_category": "tool_unavailable"}
        assert "playwright not installed" in result.content

    def test_read_refuses_a_page_at_a_disallowed_destination(self, monkeypatch):
        page = install(monkeypatch, _AbandonablePage("content.html"))
        page.url = "http://169.254.169.254/latest/meta-data/"
        monkeypatch.setattr(
            "openjarvis.security.ssrf.check_ssrf", real_check_ssrf, raising=False
        )

        result = BrowserReadTool().execute()

        assert result.success is False
        assert "Read blocked" in result.content
        assert "disallowed destination" in result.content
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "disallowed_destination"
        assert result.metadata["failure_category"] == "permission_denied"
        assert "browser_evidence" not in result.metadata
        assert "Documentation Portal" not in result.content
        assert page.url == "about:blank"

    def test_read_verifier_detects_tampering_and_page_movement(self, monkeypatch):
        page = _open_fixture(monkeypatch, "content.html")
        tool = BrowserReadTool()
        result = tool.execute()

        tampered = tool._verify_with_context({}, result)
        assert tampered.status == VerificationStatus.VERIFIED

        result.metadata["browser_evidence"]["text_sha256"] = "0" * 64
        failed = tool._verify_with_context({}, result)
        assert failed.status == VerificationStatus.VERIFICATION_FAILED
        assert failed.evidence == {"content_read_back_matched": False}

        fresh = tool.execute()
        page.load("search.html")
        moved = tool._verify_with_context({}, fresh)
        assert moved.status == VerificationStatus.NOT_VERIFIED
        assert moved.evidence["page_moved"] is True


# ---------------------------------------------------------------------------
# browser_search
# ---------------------------------------------------------------------------


class TestBrowserSearchPageMode:
    def test_page_search_finds_text_headings_and_links(self, monkeypatch):
        _open_fixture(monkeypatch, "search.html")
        tool = BrowserSearchTool()
        result = tool.execute(query="quantum")

        assert result.success is True
        meta = result.metadata
        assert meta["query"] == "quantum"
        assert meta["mode"] == "page"
        assert meta["url"] == SEARCH
        assert meta["title"] == "Jarvis Fixture: Search"
        assert meta["match_count"] == 8
        assert meta["returned_matches"] == 8
        assert meta["matching_headings_total"] == 2
        assert meta["matching_links_total"] == 2
        assert meta["truncated"] is False

        content = result.content
        assert 'Page search for "quantum" on Jarvis Fixture: Search' in content
        assert "Visible text matches: 8 (showing 8)" in content
        assert "Matching headings (2 of 2):" in content
        assert "- H1: Quantum computing overview" in content
        assert "- H2: Quantum algorithms" in content
        assert "Matching links (2 of 2):" in content
        assert "[Read the quantum report]" in content
        assert "[External quantum page]" in content
        # Non-matching links are not listed (body text may mention the words).
        assert "[Other topic]" not in content

        evidence = meta["browser_evidence"]
        assert evidence["action"] == "search"
        assert evidence["mode"] == "page"
        assert evidence["query"] == "quantum"
        assert evidence["match_count"] == 8
        assert evidence["text_sha256"]

        verification = tool._verify_with_context({"query": "quantum"}, result)
        assert verification.status == VerificationStatus.VERIFIED
        assert verification.verifier == "browser_search.reread_digest"
        assert verification.evidence == {"content_read_back_matched": True}

    def test_page_search_respects_case_sensitivity(self, monkeypatch):
        _open_fixture(monkeypatch, "search.html")
        result = BrowserSearchTool().execute(query="quantum", case_sensitive=True)

        assert result.success is True
        meta = result.metadata
        assert meta["match_count"] == 5
        assert meta["returned_matches"] == 5
        assert meta["matching_headings_total"] == 0
        assert meta["matching_links_total"] == 2
        assert "Matching headings: none observed." in result.content
        assert "- H1: Quantum computing overview" not in result.content

    def test_page_search_caps_results_and_reports_truncation(self, monkeypatch):
        _open_fixture(monkeypatch, "search.html")
        result = BrowserSearchTool().execute(query="quantum", max_results=2)

        assert result.success is True
        meta = result.metadata
        assert meta["match_count"] == 8
        assert meta["returned_matches"] == 2
        assert meta["truncated"] is True
        assert "Visible text matches: 8 (showing 2)" in result.content
        assert "[Search results truncated; see metadata for bounds]" in result.content

    def test_search_limits_are_clamped_not_rejected(self, monkeypatch):
        _open_fixture(monkeypatch, "search.html")
        result = BrowserSearchTool().execute(
            query="quantum", max_results=10**6, context_chars=10**6
        )
        # Limits are clamped to their documented bounds, not rejected.
        assert result.success is True
        assert result.metadata["returned_matches"] == 8
        contexts = [
            line.split(". ", 1)[1]
            for line in result.content.splitlines()
            if line[:1].isdigit() and ". " in line
        ]
        assert contexts
        assert all(len(context) <= 2 * 500 + len("quantum") for context in contexts)

    def test_page_search_context_chars_bounds_context(self, monkeypatch):
        _open_fixture(monkeypatch, "search.html")
        zero = BrowserSearchTool().execute(query="quantum", context_chars=0)
        assert zero.success is True
        contexts = [
            line.split(". ", 1)[1]
            for line in zero.content.splitlines()
            if line[:1].isdigit() and ". " in line
        ]
        assert len(contexts) == 8
        # With no context only the matched needle is shown, preserving case.
        assert set(context.lower() for context in contexts) == {"quantum"}
        assert "Quantum" in contexts

        small = BrowserSearchTool().execute(query="quantum", context_chars=5)
        assert small.success is True
        contexts = [
            line.split(". ", 1)[1]
            for line in small.content.splitlines()
            if line[:1].isdigit() and ". " in line
        ]
        assert all(len(context) <= 2 * 5 + len("quantum") for context in contexts)

    def test_page_search_with_no_matches_is_honest_not_a_failure(self, monkeypatch):
        _open_fixture(monkeypatch, "search.html")
        tool = BrowserSearchTool()
        result = tool.execute(query="zzz-not-on-page")

        assert result.success is True
        assert result.metadata["match_count"] == 0
        assert result.metadata["returned_matches"] == 0
        assert result.metadata["matching_headings_total"] == 0
        assert result.metadata["matching_links_total"] == 0
        assert result.metadata["truncated"] is False
        assert "Visible text matches: 0" in result.content
        assert "Matching headings: none observed." in result.content
        assert "Matching links: none observed." in result.content
        verification = tool._verify_with_context({"query": "zzz-not-on-page"}, result)
        assert verification.status == VerificationStatus.VERIFIED

    def test_empty_query_and_invalid_mode_are_invalid_input(self, monkeypatch):
        page = install(monkeypatch)
        tool = BrowserSearchTool()
        for params in (
            {"query": ""},
            {"query": "   "},
            {},
            {"query": "hello", "mode": "filesystem"},
        ):
            result = tool.execute(**params)
            assert result.success is False, params
            assert result.metadata["failure_category"] == "invalid_input", params
        assert page.actions == []
        assert "No search query provided." in tool.execute(query="").content
        assert (
            "Invalid search mode"
            in tool.execute(query="hello", mode="filesystem").content
        )

    def test_search_missing_playwright_metadata_is_minimal(self, monkeypatch):
        class _MissingSession:
            started = True

            @property
            def page(self):
                raise ImportError("playwright missing")

            def run(self, fn, *, timeout=300.0):
                return fn()

        monkeypatch.setattr(browser_module, "_session", _MissingSession())
        result = BrowserSearchTool().execute(query="hello")
        assert result.success is False
        assert "playwright not installed" in result.content
        assert "browser_evidence" not in result.metadata

    def test_search_blocks_a_page_at_a_disallowed_destination(self, monkeypatch):
        page = install(monkeypatch, _AbandonablePage("search.html"))
        page.url = "http://169.254.169.254/latest/meta-data/"
        monkeypatch.setattr(
            "openjarvis.security.ssrf.check_ssrf", real_check_ssrf, raising=False
        )

        result = BrowserSearchTool().execute(query="secret")

        assert result.success is False
        assert "Search blocked" in result.content
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "disallowed_destination"
        assert result.metadata["failure_category"] == "permission_denied"
        assert "browser_evidence" not in result.metadata
        assert "Quantum computing overview" not in result.content
        assert page.url == "about:blank"

    def test_search_verifier_detects_tampering_and_movement(self, monkeypatch):
        page = _open_fixture(monkeypatch, "search.html")
        tool = BrowserSearchTool()
        result = tool.execute(query="quantum")
        assert tool._verify_with_context({"query": "quantum"}, result).status == (
            VerificationStatus.VERIFIED
        )

        result.metadata["browser_evidence"]["text_sha256"] = "0" * 64
        failed = tool._verify_with_context({"query": "quantum"}, result)
        assert failed.status == VerificationStatus.VERIFICATION_FAILED

        fresh = tool.execute(query="quantum")
        page.load("simple.html")
        moved = tool._verify_with_context({"query": "quantum"}, fresh)
        assert moved.status == VerificationStatus.NOT_VERIFIED
        assert moved.evidence["page_moved"] is True


class TestBrowserSearchWebMode:
    def test_web_mode_requires_a_configured_template(self, monkeypatch):
        monkeypatch.setattr(
            "openjarvis.core.config.load_config", lambda: JarvisConfig()
        )
        result = BrowserSearchTool().execute(query="quantum", mode="web")

        assert result.success is False
        assert result.metadata["failure_category"] == "invalid_input"
        assert "Web search is not configured" in result.content
        assert "search_url_template" in result.content

    def test_web_mode_rejects_template_without_query_placeholder(self):
        result = BrowserSearchTool(
            search_url_template="https://search.example.test/find"
        ).execute(query="quantum", mode="web")
        assert result.success is False
        assert result.metadata["failure_category"] == "invalid_input"

    def test_web_mode_only_allows_http_and_https_templates(self, monkeypatch):
        page = install(monkeypatch)
        result = BrowserSearchTool(
            search_url_template="file:///search?q={query}"
        ).execute(query="quantum", mode="web")

        assert result.success is False
        assert result.metadata["failure_category"] == "invalid_input"
        assert "only http and https URLs are allowed" in result.content
        assert page.actions == []

    def test_web_mode_navigates_template_and_searches_result(self, monkeypatch):
        install(monkeypatch)
        tool = BrowserSearchTool(
            search_url_template=f"{FIXTURE_HOST}/search.html?q={{query}}"
        )
        result = tool.execute(query="quantum computing", mode="web")

        assert result.success is True
        expected_url = f"{FIXTURE_HOST}/search.html?q=quantum+computing"
        assert result.metadata["mode"] == "web"
        assert result.metadata["query"] == "quantum computing"
        assert result.metadata["url"] == expected_url
        assert result.metadata["match_count"] == 1
        assert result.metadata["matching_headings_total"] == 1
        assert result.content.startswith(f"Search URL: {expected_url}\n\n")
        assert "Quantum computing overview" in result.content

        verification = tool._verify_with_context(
            {"query": "quantum computing", "mode": "web"}, result
        )
        assert verification.status == VerificationStatus.VERIFIED

    def test_web_mode_uses_configured_template_from_config(self, monkeypatch):
        install(monkeypatch)
        cfg = JarvisConfig()
        cfg.tools.browser.search_url_template = (
            f"{FIXTURE_HOST}/search.html?q={{query}}"
        )
        monkeypatch.setattr("openjarvis.core.config.load_config", lambda: cfg)
        result = BrowserSearchTool().execute(query="quantum algorithms", mode="web")

        assert result.success is True
        assert result.metadata["mode"] == "web"
        assert result.metadata["url"] == (
            f"{FIXTURE_HOST}/search.html?q=quantum+algorithms"
        )

    def test_web_mode_refuses_private_search_destination(self, monkeypatch):
        page = install(monkeypatch)
        monkeypatch.setattr(
            "openjarvis.security.ssrf.check_ssrf", real_check_ssrf, raising=False
        )
        tool = BrowserSearchTool(
            search_url_template="http://169.254.169.254/search?q={query}"
        )
        result = tool.execute(query="quantum", mode="web")

        assert result.success is False
        assert "SSRF blocked" in result.content
        assert result.metadata["failure_category"] == "permission_denied"
        assert result.metadata["requested_url"] == (
            "http://169.254.169.254/search?q=quantum"
        )
        assert page.actions == []


# ---------------------------------------------------------------------------
# browser_fill and existing click/type safe-interaction rules
# ---------------------------------------------------------------------------


class TestSafeInteractionRules:
    @pytest.mark.parametrize(
        "selector",
        [
            "Buy now",
            "Checkout",
            "Place your order",
            "Delete account",
            "Sign up",
            "Create account",
            "I'm not a robot",
            "Subscribe",
            "Send message",
            "Submit payment",
            "#buy-btn",
            "#delete-btn",
            "#signup-btn",
            "#captcha-btn",
            "#subscribe-btn",
        ],
    )
    def test_static_click_rules_refuse_consequential_targets(self, selector):
        assert check_click_target_static(selector) is not None, selector

    @pytest.mark.parametrize(
        "selector",
        [
            "Sign in",
            "Read more",
            "Next",
            "#next",
            "#save-btn",
            "Go to the links fixture",
        ],
    )
    def test_static_click_rules_allow_ordinary_navigation(self, selector):
        assert check_click_target_static(selector) is None, selector

    @pytest.mark.parametrize(
        "descriptor,expected_fragment",
        [
            ({"text": "Send message"}, "external or irreversible"),
            ({"text": "Delete this item"}, "irreversible or destructive"),
            ({"text": "Buy now"}, "payment or purchase"),
            ({"text": "Sign up"}, "account creation"),
            ({"text": "I'm not a robot"}, "CAPTCHA"),
            ({"text": "Subscribe"}, "subscription"),
            ({"download": "setup.exe"}, "downloads a file"),
            ({"href": "https://example.test/setup.exe"}, "executable or unknown"),
            ({"href": "https://example.test/archive.zip"}, "executable or unknown"),
            ({"href": "javascript:alert(1)"}, "non-http"),
            ({"href": "file:///C:/Windows/win.ini"}, "non-http"),
            ({"href": "data:text/html,hello"}, "non-http"),
            ({"href": "vbscript:msgbox(1)"}, "non-http"),
            ({"form_action": "/account/delete"}, "irreversible or destructive"),
        ],
    )
    def test_live_descriptor_click_rules(self, descriptor, expected_fragment):
        reason = check_click_target("#neutral", descriptor)
        assert reason is not None
        assert expected_fragment in reason

    def test_live_descriptor_allows_ordinary_controls(self):
        descriptor = {
            "tag": "a",
            "text": "Installation instructions",
            "href": "https://example.test/docs/install",
            "download": "",
            "form_action": "",
        }
        assert check_click_target("#neutral", descriptor) is None
        assert check_click_target("#neutral", None) is None

    @pytest.mark.parametrize(
        "selector",
        ["#password", "#card_number", "#otp", "#api_key", "#cvv", "#secret", "#pin"],
    )
    def test_static_fill_rules_refuse_sensitive_names(self, selector):
        assert check_fill_target_static(selector) is not None, selector

    @pytest.mark.parametrize("selector", ["#name", "#q", "#query", "#notes", "#email"])
    def test_static_fill_rules_allow_ordinary_fields(self, selector):
        assert check_fill_target_static(selector) is None, selector

    @pytest.mark.parametrize(
        "descriptor",
        [
            {"type": "password", "id": "neutral", "name": "neutral"},
            {"type": "text", "autocomplete": "current-password"},
            {"type": "text", "autocomplete": "new-password"},
            {"type": "text", "autocomplete": "one-time-code"},
            {"type": "text", "autocomplete": "cc-number"},
            {"type": "text", "autocomplete": "cc-csc"},
            {"type": "text", "name": "otp"},
            {"type": "text", "label": "One-time code"},
            {"type": "text", "aria_label": "Credit card number"},
            {"type": "text", "placeholder": "CVV"},
            {"type": "text", "id": "user_password"},
            {"type": "text", "name": "ssn"},
        ],
    )
    def test_live_field_descriptor_marks_sensitive_fields(self, descriptor):
        assert is_sensitive_field_descriptor(descriptor) is True
        assert check_fill_target("#neutral", descriptor) is not None

    @pytest.mark.parametrize(
        "descriptor",
        [
            {"type": "text", "id": "name", "name": "name", "autocomplete": "name"},
            {"type": "email", "id": "email", "name": "email", "autocomplete": "email"},
            {"type": "textarea", "id": "notes", "name": "notes"},
            {"type": "search", "id": "q", "name": "q"},
        ],
    )
    def test_live_field_descriptor_allows_ordinary_fields(self, descriptor):
        assert is_sensitive_field_descriptor(descriptor) is False
        assert check_fill_target("#neutral", descriptor) is None

    @pytest.mark.parametrize(
        "selector",
        [
            "Buy now",
            "#buy-btn",
            "#delete-btn",
            "#signup-btn",
            "#captcha-btn",
            "#subscribe-btn",
        ],
    )
    def test_click_tool_refuses_forbidden_targets_without_acting(
        self, monkeypatch, selector
    ):
        page = _open_fixture(monkeypatch, "forms.html")
        actions_before = list(page.actions)
        result = BrowserClickTool().execute(selector=selector)

        assert result.success is False
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "safe_interaction"
        assert result.metadata["failure_category"] == "permission_denied"
        assert result.content.startswith("Click blocked:")
        assert page.actions == actions_before

    @pytest.mark.parametrize(
        "selector",
        [
            "#send-btn",
            "#download-link",
            "#exe-link",
            "#zip-link",
            "#js-link",
            "#file-link",
            "#data-link",
        ],
    )
    def test_click_tool_refuses_forbidden_live_targets(self, monkeypatch, selector):
        page = _open_fixture(monkeypatch, "forms.html")
        actions_before = list(page.actions)
        result = BrowserClickTool().execute(selector=selector)

        assert result.success is False, selector
        assert result.metadata["blocked"] is True, selector
        assert result.metadata["refusal"] == "safe_interaction", selector
        assert result.metadata["failure_category"] == "permission_denied", selector
        assert page.actions == actions_before, selector

    def test_click_tool_still_allows_safe_navigation(self, monkeypatch):
        page = _open_fixture(monkeypatch, "forms.html")
        result = BrowserClickTool().execute(selector="#next-link")

        assert result.success is True, result.content
        assert result.metadata["strategy"] == "css"
        assert result.metadata["page_url"] == SEARCH
        assert page.actions[-1] == ("click", "next-link", "search.html")

    @pytest.mark.parametrize(
        "selector",
        ["#password", "#pw", "#code", "#card", "#acct"],
    )
    def test_type_tool_refuses_sensitive_fields(self, monkeypatch, selector):
        page = _open_fixture(monkeypatch, "forms.html")
        result = BrowserTypeTool().execute(selector=selector, text=SECRET_PASSWORD)

        assert result.success is False, selector
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "safe_interaction"
        assert result.metadata["failure_category"] == "permission_denied"
        assert result.metadata["selector"] == selector
        assert result.metadata["text_length"] == len(SECRET_PASSWORD)
        assert SECRET_PASSWORD not in result.content
        assert SECRET_PASSWORD not in json.dumps(result.metadata, default=str)
        assert page.actions == []

    def test_type_tool_still_types_into_ordinary_fields(self, monkeypatch):
        page = _open_fixture(monkeypatch, "forms.html")
        tool = BrowserTypeTool()
        result = tool.execute(selector="#name", text="Ada")

        assert result.success is True
        assert page.values["#name"] == "Ada"
        verification = tool._verify_with_context(
            {"selector": "#name", "text": "Ada"}, result
        )
        assert verification.status == VerificationStatus.VERIFIED


class TestBrowserFill:
    @pytest.mark.parametrize(
        "selector,expected_action_marker",
        [
            ("#name", None),
            ("#email", None),
            ("#notes", None),
            ("#country", None),
        ],
    )
    def test_fill_writes_ordinary_fields_and_never_records_text(
        self, monkeypatch, selector, expected_action_marker
    ):
        page = _open_fixture(monkeypatch, "forms.html")
        tool = BrowserFillTool()
        result = tool.execute(selector=selector, text=TYPED_SECRET)

        assert result.success is True
        assert result.tool_name == "browser_fill"
        assert result.content == f"Filled field: {selector}"
        meta = result.metadata
        assert meta["selector"] == selector
        assert meta["text_length"] == len(TYPED_SECRET)
        assert meta["cleared"] is True
        assert meta["page_url"] == FORMS
        assert meta["browser_evidence"]["action"] == "fill"
        assert meta["browser_evidence"]["selector"] == selector
        assert meta["browser_evidence"]["text_length"] == len(TYPED_SECRET)
        assert meta["browser_evidence"]["cleared"] is True
        assert TYPED_SECRET not in result.content
        assert TYPED_SECRET not in json.dumps(meta, default=str)
        assert page.values[selector] == TYPED_SECRET
        assert page.actions[-1][0] == "fill"

        verification = tool._verify_with_context(
            {"selector": selector, "text": TYPED_SECRET}, result
        )
        assert verification.status == VerificationStatus.VERIFIED
        assert verification.verifier == "browser_fill.readback_value"
        assert verification.evidence == {
            "content_read_back_matched": True,
            "expected_length": len(TYPED_SECRET),
            "actual_length": len(TYPED_SECRET),
        }
        assert TYPED_SECRET not in json.dumps(verification.evidence, default=str)

    def test_fill_with_clear_false_appends(self, monkeypatch):
        page = _open_fixture(monkeypatch, "forms.html")
        result = BrowserFillTool().execute(selector="#notes", text=" more", clear=False)

        assert result.success is True
        assert result.metadata["cleared"] is False
        assert page.actions[-1][0] == "type"

    def test_fill_accepts_documented_aliases(self, monkeypatch):
        page = _open_fixture(monkeypatch, "forms.html")
        result = BrowserFillTool().execute(target="#name", value="Grace")
        assert result.success is True
        assert page.values["#name"] == "Grace"

    @pytest.mark.parametrize(
        "selector", ["#password", "#pw", "#code", "#card", "#acct"]
    )
    def test_fill_refuses_sensitive_fields(self, monkeypatch, selector):
        page = _open_fixture(monkeypatch, "forms.html")
        result = BrowserFillTool().execute(selector=selector, text=SECRET_PASSWORD)

        assert result.success is False, selector
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "safe_interaction"
        assert result.metadata["failure_category"] == "permission_denied"
        assert result.metadata["selector"] == selector
        assert result.metadata["text_length"] == len(SECRET_PASSWORD)
        assert SECRET_PASSWORD not in result.content
        assert SECRET_PASSWORD not in json.dumps(result.metadata, default=str)
        assert page.actions == []
        assert page.values == {}

    def test_fill_missing_selector_or_text_is_invalid_input(self, monkeypatch):
        page = install(monkeypatch)
        missing_selector = BrowserFillTool().execute(text="hello")
        assert missing_selector.success is False
        assert missing_selector.metadata["failure_category"] == "invalid_input"
        assert "No selector provided." in missing_selector.content

        missing_text = BrowserFillTool().execute(selector="#name", text="")
        assert missing_text.success is False
        assert missing_text.metadata == {
            "selector": "#name",
            "failure_category": "invalid_input",
        }
        assert "No text provided." in missing_text.content

        missing_both = BrowserFillTool().execute(selector="#name")
        assert missing_both.success is False
        assert missing_both.metadata["failure_category"] == "invalid_input"
        assert page.actions == []

    def test_fill_missing_playwright_records_no_typed_text(self, monkeypatch):
        class _MissingSession:
            started = True

            @property
            def page(self):
                raise ImportError("playwright missing")

            def run(self, fn, *, timeout=300.0):
                return fn()

        monkeypatch.setattr(browser_module, "_session", _MissingSession())
        result = BrowserFillTool().execute(selector="#name", text=TYPED_SECRET)

        assert result.success is False
        assert result.metadata == {
            "selector": "#name",
            "failure_category": "tool_unavailable",
        }
        assert "playwright not installed" in result.content
        assert TYPED_SECRET not in json.dumps(result.metadata, default=str)

    def test_fill_refuses_a_page_at_a_disallowed_destination(self, monkeypatch):
        page = install(monkeypatch)
        page.url = "http://169.254.169.254/latest/meta-data/"
        monkeypatch.setattr(
            "openjarvis.security.ssrf.check_ssrf", real_check_ssrf, raising=False
        )
        result = BrowserFillTool().execute(selector="#name", text="Ada")

        assert result.success is False
        assert "Fill blocked" in result.content
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "disallowed_destination"
        assert result.metadata["failure_category"] == "permission_denied"
        assert result.metadata["selector"] == "#name"
        assert page.values == {}

    def test_fill_verifier_detects_a_different_value_or_moved_page(self, monkeypatch):
        page = _open_fixture(monkeypatch, "forms.html")
        tool = BrowserFillTool()
        result = tool.execute(selector="#name", text="Ada")

        mismatched = tool._verify_with_context(
            {"selector": "#name", "text": "Grace"}, result
        )
        assert mismatched.status == VerificationStatus.VERIFICATION_FAILED
        assert mismatched.evidence["content_read_back_matched"] is False
        assert "Grace" not in json.dumps(mismatched.evidence, default=str)

        # Simulate the page navigating away: the field is still readable, but
        # the URL no longer matches the one the fill recorded.
        page.url = fixture_url("simple.html")
        moved = tool._verify_with_context({"selector": "#name", "text": "Ada"}, result)
        assert moved.status == VerificationStatus.NOT_VERIFIED
        assert moved.evidence["page_moved"] is True

        failed_result = ToolResult(
            tool_name="browser_fill",
            content="Fill blocked: refused.",
            success=False,
            metadata={"blocked": True},
        )
        assert (
            tool._verify_with_context(
                {"selector": "#name", "text": "Ada"}, failed_result
            ).status
            == VerificationStatus.NOT_VERIFIED
        )

    def test_fill_requires_confirmation_and_denied_fill_never_touches_page(
        self, monkeypatch
    ):
        page = _open_fixture(monkeypatch, "forms.html")
        result = _executor([BrowserFillTool()], approve=False).execute(
            _call("browser_fill", {"selector": "#name", "text": TYPED_SECRET})
        )

        assert result.success is False
        assert "denied by user" in result.content
        assert page.actions == []
        assert page.values == {}
        receipt = result.operation_receipt
        assert receipt.execution_status == "blocked"
        assert receipt.confirmation_id.startswith("cfm_")
        assert TYPED_SECRET not in (receipt.error or "")

    def test_approved_fill_is_verified_by_the_executor(self, monkeypatch):
        page = _open_fixture(monkeypatch, "forms.html")
        result = _executor([BrowserFillTool()], approve=True).execute(
            _call("browser_fill", {"selector": "#name", "text": TYPED_SECRET})
        )

        assert result.success is True
        assert page.values["#name"] == TYPED_SECRET
        assert result.verification.status == VerificationStatus.VERIFIED
        assert result.verification.verifier == "browser_fill.readback_value"
        receipt = result.operation_receipt
        assert receipt.execution_status == "succeeded"
        assert receipt.verification_status == "verified"
        assert (
            receipt.confirmation_id
            == result.metadata["confirmation"]["confirmation_id"]
        )
        assert TYPED_SECRET not in json.dumps(receipt.input_refs, default=str)

    def test_fill_safe_block_through_executor_is_a_blocked_receipt(self, monkeypatch):
        page = _open_fixture(monkeypatch, "forms.html")
        result = _executor([BrowserFillTool()], approve=True).execute(
            _call("browser_fill", {"selector": "#password", "text": SECRET_PASSWORD})
        )

        assert result.success is False
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "safe_interaction"
        assert result.operation_receipt.execution_status == "blocked"
        assert page.actions == []
        assert SECRET_PASSWORD not in json.dumps(result.metadata, default=str)
        assert SECRET_PASSWORD not in (result.operation_receipt.error or "")


# ---------------------------------------------------------------------------
# browser_status
# ---------------------------------------------------------------------------


class TestBrowserStatus:
    def test_status_without_a_session_does_not_launch_a_browser(self):
        close_browser_session()
        result = BrowserStatusTool().execute()

        assert result.success is True
        meta = result.metadata
        assert meta["simulated"] is False
        assert meta["started"] is False
        assert isinstance(meta["available"], bool)
        assert "Session started: no" in result.content
        assert "Current URL:" not in result.content
        assert "browser_evidence" not in meta
        # Status must not start the browser as a side effect of reporting.
        assert browser_module.browser_session_state()["started"] is False

    def test_status_reports_the_current_page_without_page_content(self, monkeypatch):
        _open_fixture(monkeypatch, "content.html")
        result = BrowserStatusTool().execute()

        assert result.success is True
        meta = result.metadata
        assert meta["started"] is True
        assert meta["session"]["started"] is True
        assert meta["current_url"] == CONTENT
        assert meta["title"] == "Jarvis Fixture: Content"
        assert f"Current URL: {CONTENT}" in result.content
        assert "Current title: Jarvis Fixture: Content" in result.content
        # No page body content leaks through a status call.
        assert "Welcome to the official documentation portal" not in result.content
        assert "interactive" not in json.dumps(meta, default=str)

    def test_status_survives_a_broken_backend(self, monkeypatch):
        class _BrokenSession:
            started = True

            @property
            def page(self):
                raise RuntimeError("driver died")

            def run(self, fn, *, timeout=300.0):
                return fn()

            def state(self):
                return {
                    "backend": "playwright",
                    "started": True,
                    "started_at": 1.0,
                    "last_used_at": 2.0,
                    "idle_seconds": 0.0,
                }

        monkeypatch.setattr(browser_module, "_session", _BrokenSession())
        result = BrowserStatusTool().execute()

        assert result.success is True
        assert result.metadata["started"] is True
        assert "Current URL:" not in result.content


# ---------------------------------------------------------------------------
# Shared safety helpers and audit metadata
# ---------------------------------------------------------------------------


class TestSafetyHelpers:
    def test_sanitize_url_strips_userinfo_query_and_fragment(self):
        sanitized = sanitize_url_for_audit(
            "https://user:password@example.test:8443/docs/page?token=abc123#section"
        )
        assert sanitized == "https://example.test:8443/docs/page"
        for forbidden in ("user", "password", "token", "abc123", "section", "?"):
            assert forbidden not in sanitized

        assert sanitize_url_for_audit("https://example.test") == "https://example.test"
        assert sanitize_url_for_audit("") == ""
        assert sanitize_url_for_audit("not a url") == ""
        assert sanitize_url_for_audit(None) == ""
        assert sanitize_url_for_audit("javascript:alert(1)") == ""
        assert (
            sanitize_url_for_audit("https://example.test/" + "a" * 500).__len__() <= 200
        )

    def test_sanitize_target_redacts_sensitive_names(self):
        for target in (
            "#password",
            "input[name=card_number]",
            "#otp",
            "#api_key",
            "#user_secret",
            "#cvv",
            "#pin",
        ):
            assert sanitize_target_for_audit(target) == "[redacted-field]", target
        assert sanitize_target_for_audit("#name") == "#name"
        assert sanitize_target_for_audit("Read more") == "Read more"
        assert sanitize_target_for_audit("") == ""
        assert len(sanitize_target_for_audit("x" * 300)) == 120

    def test_browser_audit_preview_is_metadata_only(self):
        preview = browser_audit_preview(
            "browser_fill",
            "agent-1",
            {
                "url": "https://example.test/page?token=SECRET-TOKEN#frag",
                "selector": "#password",
                "text": SECRET_PASSWORD,
            },
            {},
            blocked=True,
            refusal="safe_interaction",
            failure_category="permission_denied",
        )
        assert preview.startswith("tool=browser_fill agent=agent-1 ")
        assert "url=https://example.test/page" in preview
        assert "target=[redacted-field]" in preview
        assert f"text_length={len(SECRET_PASSWORD)}" in preview
        assert "blocked=true" in preview
        assert "refusal=safe_interaction" in preview
        assert "failure_category=permission_denied" in preview
        for forbidden in (
            "SECRET-TOKEN",
            "SECRET",
            "frag",
            "#password",
            SECRET_PASSWORD,
            "token=",
        ):
            assert forbidden not in preview

    def test_browser_audit_preview_reads_metadata_and_requested_url(self):
        preview = browser_audit_preview(
            "browser_fill",
            "agent-2",
            {},
            {
                "browser_evidence": {
                    "action": "fill",
                    "url": "https://example.test/page?q=secret-query",
                },
                "selector": "#name",
                "text_length": 12,
            },
        )
        assert "url=https://example.test/page" in preview
        assert "browser_action=fill" in preview
        assert "target=#name" in preview
        assert "text_length=12" in preview
        assert "blocked=true" not in preview
        assert "secret-query" not in preview

        blocked_open = browser_audit_preview(
            "browser_open",
            "agent-2",
            {},
            {
                "requested_url": "http://169.254.169.254/latest/meta-data/?a=1",
                "failure_category": "permission_denied",
            },
        )
        assert "tool=browser_open" in blocked_open
        assert "url=http://169.254.169.254/latest/meta-data" in blocked_open
        assert "failure_category=permission_denied" in blocked_open
        assert "a=1" not in blocked_open

    def test_browser_tool_name_classification(self):
        for name in (
            "browser",
            "browser_open",
            "browser_read",
            "browser_search",
            "browser_fill",
            "browser_status",
            "browser_click",
            "browser_custom",
        ):
            assert is_browser_tool_name(name) is True, name
        for name in (
            "web_search",
            "file_read",
            "workspace_read",
            "",
            None,
            "browserish",
        ):
            assert is_browser_tool_name(name) is False, name

    def test_browser_access_is_deny_by_default(self):
        assert browser_tools_enabled(None) is False
        assert browser_tools_enabled(object()) is False
        cfg = JarvisConfig()
        assert cfg.tools.browser.enabled is False
        assert browser_tools_enabled(cfg) is False
        cfg.tools.browser.enabled = 1  # only an explicit boolean True enables
        assert browser_tools_enabled(cfg) is False
        cfg.tools.browser.enabled = True
        assert browser_tools_enabled(cfg) is True

    def test_search_template_config_reader(self):
        cfg = JarvisConfig()
        assert browser_search_template(None) == ""
        assert browser_search_template(cfg) == ""
        cfg.tools.browser.search_url_template = "  https://search.test/?q={query}  "
        assert browser_search_template(cfg) == "https://search.test/?q={query}"
        cfg.tools.browser.search_url_template = 123  # malformed config is empty
        assert browser_search_template(cfg) == ""


# ---------------------------------------------------------------------------
# Opt-in gate: CLI and agent tool selection drop browser tools by default
# ---------------------------------------------------------------------------


class TestBrowserOptInGate:
    _NAMES = [
        "browser_open",
        "browser_read",
        "browser_search",
        "browser_fill",
        "browser_status",
    ]

    def test_cli_tool_building_drops_browser_tools_until_enabled(self):
        from openjarvis.cli.ask import _build_tools

        cfg = JarvisConfig()
        assert _build_tools(self._NAMES, cfg, None, "") == []

        cfg.tools.browser.enabled = True
        built = _build_tools(self._NAMES, cfg, None, "")
        assert [tool.spec.name for tool in built] == self._NAMES

    def test_agent_tool_resolution_drops_browser_tools_until_enabled(self):
        from openjarvis.agents.tool_resolver import resolve_agent_tools

        record = {"config": {"tools": list(self._NAMES)}}

        disabled = resolve_agent_tools(
            record, engine=None, model="m", app_config=JarvisConfig()
        )
        try:
            assert disabled.instances == []
            assert disabled.openai_specs == []
        finally:
            disabled.close()

        cfg = JarvisConfig()
        cfg.tools.browser.enabled = True
        enabled = resolve_agent_tools(record, engine=None, model="m", app_config=cfg)
        try:
            assert sorted(enabled.by_name) == sorted(self._NAMES)
        finally:
            enabled.close()

    def test_browser_tools_are_not_in_the_default_agent_toolkit(self):
        for name in self._NAMES:
            assert name not in DEFAULT_AGENT_TOOLS


# ---------------------------------------------------------------------------
# Audit integration (metadata only; no page text, passwords or typed values)
# ---------------------------------------------------------------------------


class TestBrowserAudit:
    def test_denied_confirmation_is_audited_without_typed_text(
        self, tmp_path, monkeypatch
    ):
        bus = EventBus()
        logger = AuditLogger(db_path=tmp_path / "audit.db", bus=bus)
        try:
            page = _open_fixture(monkeypatch, "forms.html")
            executor = _executor(
                [BrowserFillTool()],
                approve=False,
                bus=bus,
                agent_id="agent-audit",
            )
            result = executor.execute(
                _call(
                    "browser_fill",
                    {"selector": "#name", "text": TYPED_SECRET},
                )
            )
            assert result.success is False
            assert page.values == {}

            rows = logger.query()
            assert len(rows) == 1
            row = rows[0]
            assert row.event_type == SecurityEventType.TOOL_BLOCKED
            assert row.action_taken == "block"
            preview = row.content_preview
            assert preview.startswith("tool=browser_fill agent=agent-audit ")
            assert "target=#name" in preview
            assert f"text_length={len(TYPED_SECRET)}" in preview
            assert "blocked=true" in preview
            assert "refusal=denied" in preview
            assert "failure_category=permission_denied" in preview
            for forbidden in (
                TYPED_SECRET,
                "Account and checkout fixture",
                "#profile-form",
            ):
                assert forbidden not in preview
        finally:
            logger.close()

    def test_safe_interaction_block_is_audited_as_blocked(self, tmp_path, monkeypatch):
        bus = EventBus()
        logger = AuditLogger(db_path=tmp_path / "audit.db", bus=bus)
        try:
            _open_fixture(monkeypatch, "forms.html")
            executor = _executor(
                [BrowserClickTool()],
                approve=True,
                bus=bus,
                agent_id="agent-audit",
            )
            result = executor.execute(_call("browser_click", {"selector": "#send-btn"}))
            assert result.success is False
            assert result.operation_receipt.execution_status == "blocked"

            rows = logger.query()
            blocked_rows = [
                row for row in rows if row.event_type == SecurityEventType.TOOL_BLOCKED
            ]
            assert blocked_rows
            preview = blocked_rows[-1].content_preview
            assert "tool=browser_click" in preview
            assert "agent=agent-audit" in preview
            assert "target=#send-btn" in preview
            assert "blocked=true" in preview
            assert "refusal=safe_interaction" in preview
            assert "failure_category=permission_denied" in preview
            assert "Send message" not in preview
        finally:
            logger.close()

    def test_successful_browser_calls_are_audited_without_query_or_page_text(
        self, tmp_path, monkeypatch
    ):
        bus = EventBus()
        logger = AuditLogger(db_path=tmp_path / "audit.db", bus=bus)
        try:
            install(monkeypatch)
            executor = _executor(
                [BrowserOpenTool(), BrowserFillTool()],
                approve=True,
                bus=bus,
                agent_id="agent-audit",
            )
            url_with_secret = f"{FORMS}?token=SECRET-TOKEN#frag"
            opened = executor.execute(_call("browser_open", {"url": url_with_secret}))
            assert opened.success is True, opened.content

            filled = executor.execute(
                _call(
                    "browser_fill",
                    {"selector": "#name", "text": TYPED_SECRET},
                )
            )
            assert filled.success is True
            assert filled.verification.status == VerificationStatus.VERIFIED

            rows = logger.query()
            previews = [row.content_preview for row in rows]
            joined = "\n".join(previews)

            assert any(
                "tool=browser_open" in preview
                and f"url={FIXTURE_HOST}/forms.html" in preview
                for preview in previews
            ), previews
            assert any(
                "tool=browser_fill" in preview
                and "target=#name" in preview
                and f"text_length={len(TYPED_SECRET)}" in preview
                for preview in previews
            ), previews
            for forbidden in (
                "SECRET-TOKEN",
                "token=",
                "frag",
                TYPED_SECRET,
                "Account and checkout fixture",
                "Save changes",
                "profile-form",
            ):
                assert forbidden not in joined, forbidden

            executed = [
                row for row in rows if row.event_type == SecurityEventType.TOOL_EXECUTED
            ]
            assert all(row.action_taken == "success" for row in executed)
        finally:
            logger.close()

    def test_failed_browser_call_is_audited_as_failure(self, tmp_path, monkeypatch):
        bus = EventBus()
        logger = AuditLogger(db_path=tmp_path / "audit.db", bus=bus)
        try:
            install(
                monkeypatch,
                FixturePage(failures=[TimeoutError("Timeout 1000ms exceeded.")]),
            )
            executor = _executor([BrowserOpenTool()], bus=bus, agent_id="agent-audit")
            result = executor.execute(
                _call("browser_open", {"url": f"{SIMPLE}?token=SECRET-TOKEN"})
            )
            assert result.success is False
            assert result.operation_receipt.execution_status == "failed"

            rows = [
                row
                for row in logger.query()
                if row.event_type == SecurityEventType.TOOL_EXECUTED
            ]
            assert rows
            preview = rows[-1].content_preview
            assert preview.startswith("tool=browser_open agent=agent-audit ")
            assert "SECRET-TOKEN" not in preview
            assert "timeout" in preview
            assert rows[-1].action_taken == "failure"
        finally:
            logger.close()
