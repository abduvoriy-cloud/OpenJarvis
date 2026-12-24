"""Real Chromium tests for the browser adapter.

These run an actual browser. They exist because the mocked suite cannot tell a
working adapter from one that only believes it works: the mocks answer every
question the way the code hopes, including the ones about where the page really
went. Everything here drives Chromium against a loopback fixture server and
asserts on what the browser did.

The fixture pages are deliberately hostile in one respect: they include a link
to a private address, a button that changes nothing, and an endpoint that never
answers. Each of those is a case the adapter has to report honestly rather than
optimistically.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("playwright", reason="browser extra not installed")

from openjarvis.core.types import VerificationStatus  # noqa: E402
from openjarvis.tools import browser as browser_module  # noqa: E402
from openjarvis.tools.browser import (  # noqa: E402
    BrowserClickTool,
    BrowserExtractTool,
    BrowserNavigateTool,
    BrowserScreenshotTool,
    BrowserTypeTool,
    browser_capability,
    browser_session_state,
    close_browser_session,
)
from openjarvis.security import ssrf as ssrf_module  # noqa: E402

#: The unpatched guard, kept so a test can put the real behaviour back.
_REAL_CHECK_SSRF = ssrf_module.check_ssrf

_REPORT_PAGE = """<!doctype html>
<html><head><title>Test Site Reactor Report</title></head>
<body>
  <h1>Reactor report</h1>
  <p id="finding">The reactor output at the test site is 42 megawatts.</p>
  <div id="status">idle</div>
  <input id="query" name="query" type="text">
  <a id="details-link" href="/details">Open the detailed breakdown</a>
  <button id="change" onclick="attempts++">Start the counter</button>
  <button id="noop" onclick="void 0">Do nothing</button>
  <a id="private-link" href="__PRIVATE__">Internal admin</a>
  <script>let attempts = 0;</script>
</body></html>
"""

_PRIVATE_PAGE = """<!doctype html>
<html><head><title>Internal admin</title></head>
<body><h1>Internal admin</h1><p>PRIVATE-CANARY-SECRET</p></body></html>
"""

_DETAILS_PAGE = """<!doctype html>
<html><head><title>Detailed breakdown</title></head>
<body>
  <h1>Detailed breakdown</h1>
  <p>The breakdown lists one coolant loop running at 42 megawatts.</p>
  <a id="back" href="/report">Back to the report</a>
</body></html>
"""

_CHANGING_CLICK = """<!doctype html>
<html><head><title>Counter</title></head>
<body>
  <p id="count">0</p>
  <button id="inc" onclick="document.getElementById('count').textContent =
      String(Number(document.getElementById('count').textContent) + 1)">Increment</button>
</body></html>
"""


class _Fixture:
    """Two loopback servers: a public fixture site, and a private one.

    The second server exists because the interesting SSRF case is a *reachable*
    private destination. A link to a closed port never navigates, so nothing
    lands on a private address and there is nothing to refuse; a link to a live
    private service is the case that must be blocked even though it works.
    """

    def __init__(self) -> None:
        self.hits: list[str] = []
        self.private_hits: list[str] = []
        outer = self

        class PrivateHandler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler contract
                outer.private_hits.append(self.path)
                payload = _PRIVATE_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                return

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler contract
                outer.hits.append(self.path)
                path = self.path.split("?")[0]
                if path.startswith("/hang"):
                    # Never answers. The point is the timeout, not the payload.
                    time.sleep(30)
                    return
                if path == "/redirect-private":
                    # A public URL that answers with a redirect to a private one.
                    self.send_response(302)
                    self.send_header("Location", f"{outer.private_base}/secret")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = {
                    "/report": _REPORT_PAGE.replace(
                        "__PRIVATE__", f"{outer.private_base}/secret"
                    ),
                    "/details": _DETAILS_PAGE,
                    "/counter": _CHANGING_CLICK,
                }.get(path)
                if body is None:
                    self.send_error(404)
                    return
                payload = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.private_server = ThreadingHTTPServer(("127.0.0.1", 0), PrivateHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.private_thread = threading.Thread(
            target=self.private_server.serve_forever, daemon=True
        )

    def __enter__(self) -> "_Fixture":
        self.thread.start()
        self.private_thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        for server, thread in (
            (self.server, self.thread),
            (self.private_server, self.private_thread),
        ):
            server.shutdown()
            server.server_close()
            thread.join(timeout=10)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def private_base(self) -> str:
        return f"http://127.0.0.1:{self.private_server.server_address[1]}"


@pytest.fixture(scope="module")
def fixture() -> Iterator[_Fixture]:
    with _Fixture() as server:
        yield server


@pytest.fixture(autouse=True)
def _clean_session():
    """Every test starts and ends with no browser, so state cannot leak."""
    close_browser_session()
    yield
    close_browser_session()


@pytest.fixture(autouse=True)
def _allow_loopback(monkeypatch, fixture):
    """Permit the public fixture server's own origin, and nothing else.

    The real guard blocks loopback, which is correct: a browser must not be
    pointed at the host's own services. These tests drive a local fixture, so
    that one origin is allowed by exact prefix. The private fixture server on a
    *different* port keeps the real guard, so a link or redirect that reaches it
    is blocked by the production rule rather than by a test stub.
    """
    allowed = tuple(f"{fixture.base}{suffix}" for suffix in ("/", "?"))
    allowed_origin = fixture.base

    def _check(url: str):
        if url == allowed_origin or url.startswith(allowed):
            return None
        return _REAL_CHECK_SSRF(url)

    monkeypatch.setattr(ssrf_module, "check_ssrf", _check)


# ---------------------------------------------------------------------------
# The runtime is real
# ---------------------------------------------------------------------------


class TestRealRuntime:
    def test_capability_separates_installed_from_launched(self):
        report = browser_capability()
        assert report["backend"] == "playwright"
        assert report["available"] is True
        assert report["simulated"] is False
        # Installed is not launched: nothing has driven a page yet.
        assert report["initialized"] is False
        assert browser_session_state()["started"] is False

    def test_actions_run_on_the_thread_that_owns_the_driver(self, fixture):
        """Playwright is single-threaded, and the adapter must respect that.

        Verifiers run on executor worker threads and plan steps can run in
        parallel. If either touched the page directly, Playwright would raise
        "Cannot switch to a different thread" - or, worse, bind the driver to
        the wrong thread. The page object is therefore private to the session's
        own thread, and reachable from anywhere only through ``run``.
        """
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        session = browser_module._session

        with pytest.raises(RuntimeError, match=r"must be used through"):
            _ = session.page  # noqa: B018 - the access itself is the assertion

        # The supported path works from this (non-owner) thread.
        assert session.current_url() == f"{fixture.base}/report"
        assert session.run(lambda: session.page.title()) == "Test Site Reactor Report"

    def test_navigate_launches_a_real_browser(self, fixture):
        result = BrowserNavigateTool().execute(url=f"{fixture.base}/report")

        assert result.success is True, result.content
        assert "Reactor report" in result.content
        assert "42 megawatts" in result.content
        assert result.metadata["title"] == "Test Site Reactor Report"
        assert result.metadata["browser_evidence"]["text_length"] > 0
        # A browser is now genuinely running in this process.
        assert browser_session_state()["started"] is True
        assert fixture.hits[0] == "/report"

    def test_close_releases_the_browser(self, fixture):
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        assert browser_session_state()["started"] is True

        assert close_browser_session() is True
        assert browser_session_state()["started"] is False
        # Idempotent: closing twice is not an error.
        assert close_browser_session() is False


# ---------------------------------------------------------------------------
# Verification of what each action claims
# ---------------------------------------------------------------------------


class TestNavigateVerification:
    def test_reading_the_page_again_confirms_the_text(self, fixture):
        tool = BrowserNavigateTool()
        result = tool.execute(url=f"{fixture.base}/report")

        verification = tool._verify_with_context(
            {"url": f"{fixture.base}/report"}, result
        )

        assert verification.status == VerificationStatus.VERIFIED
        assert verification.evidence == {"content_read_back_matched": True}
        assert verification.verifier == "browser_navigate.reread_digest"

    def test_verifier_does_not_launch_a_browser(self):
        """Verifying must never start one: that would be a side effect of a check."""
        tool = BrowserNavigateTool()
        from openjarvis.core.types import ToolResult

        result = ToolResult(
            tool_name="browser_navigate",
            content="whatever",
            success=True,
            metadata={"browser_evidence": {"text_sha256": "x", "final_url": "http://a/"}},
        )
        verification = tool._verify_with_context({"url": "http://a/"}, result)

        assert verification.status == VerificationStatus.NOT_VERIFIED
        assert verification.evidence == {"browser_started": False}
        assert browser_session_state()["started"] is False

    def test_a_page_that_changes_after_the_read_fails_verification(self, fixture):
        """The recorded text is no longer reproducible, and that is reported."""
        tool = BrowserNavigateTool()
        result = tool.execute(url=f"{fixture.base}/report")
        # Simulate the page changing between the read and the check.
        tampered = result.metadata["browser_evidence"]
        tampered["text_sha256"] = "0" * 64

        verification = tool._verify_with_context({"url": f"{fixture.base}/report"}, result)

        assert verification.status == VerificationStatus.VERIFICATION_FAILED
        assert verification.evidence == {"content_read_back_matched": False}

    def test_navigating_away_makes_a_stale_check_unverifiable(self, fixture):
        tool = BrowserNavigateTool()
        result = tool.execute(url=f"{fixture.base}/report")
        BrowserNavigateTool().execute(url=f"{fixture.base}/details")

        verification = tool._verify_with_context({"url": f"{fixture.base}/report"}, result)

        assert verification.status == VerificationStatus.NOT_VERIFIED
        assert verification.evidence["page_moved"] is True


class TestExtractVerification:
    def test_selected_text_is_verified(self, fixture):
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        tool = BrowserExtractTool()
        result = tool.execute(selector="#finding", extract_type="text")

        assert result.success is True
        assert "42 megawatts" in result.content
        verification = tool._verify_with_context(
            {"selector": "#finding", "extract_type": "text"}, result
        )
        assert verification.status == VerificationStatus.VERIFIED

    def test_link_listings_are_not_claimed_as_verified(self, fixture):
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        tool = BrowserExtractTool()
        result = tool.execute(extract_type="links")

        assert result.success is True
        assert "detailed breakdown" in result.content
        verification = tool._verify_with_context({"extract_type": "links"}, result)
        # Reimplementing the extractor to check the extractor proves nothing.
        assert verification.status == VerificationStatus.NOT_VERIFIED
        assert verification.evidence == {"extract_type": "links"}


class TestTypeVerification:
    def test_typed_value_is_read_back(self, fixture):
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        tool = BrowserTypeTool()
        result = tool.execute(selector="#query", text="reactor output")

        assert result.success is True
        verification = tool._verify_with_context(
            {"selector": "#query", "text": "reactor output"}, result
        )

        assert verification.status == VerificationStatus.VERIFIED
        assert verification.evidence["content_read_back_matched"] is True
        # The text itself must never be recorded: it could be a password.
        assert "reactor output" not in str(result.metadata)

    def test_a_field_holding_something_else_fails_verification(self, fixture):
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        tool = BrowserTypeTool()
        result = tool.execute(selector="#query", text="reactor output")

        verification = tool._verify_with_context(
            {"selector": "#query", "text": "something else entirely"}, result
        )

        assert verification.status == VerificationStatus.VERIFICATION_FAILED
        assert verification.evidence["content_read_back_matched"] is False


class TestClickVerification:
    def test_a_click_that_changes_the_page_is_verified(self, fixture):
        BrowserNavigateTool().execute(url=f"{fixture.base}/counter")
        tool = BrowserClickTool()
        result = tool.execute(selector="#inc")

        assert result.success is True
        assert result.metadata["changed"] is True
        verification = tool._verify_with_context({"selector": "#inc"}, result)

        assert verification.status == VerificationStatus.VERIFIED
        assert verification.evidence == {
            "page_changed": True,
            "state_read_back_matched": True,
        }

    def test_a_click_that_changes_nothing_is_not_verified(self, fixture):
        """The click happened; claiming an effect did not is the honest answer."""
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        tool = BrowserClickTool()
        result = tool.execute(selector="#noop")

        assert result.success is True
        assert result.metadata["changed"] is False
        verification = tool._verify_with_context({"selector": "#noop"}, result)

        assert verification.status == VerificationStatus.VERIFICATION_FAILED
        assert verification.evidence == {"page_changed": False}


class TestScreenshotVerification:
    def test_a_written_screenshot_is_checked_on_disk(self, fixture, tmp_path):
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        target = tmp_path / "shots" / "report.png"
        tool = BrowserScreenshotTool(allowed_dirs=[str(tmp_path)])
        result = tool.execute(path=str(target))

        assert result.success is True
        assert target.exists() and target.stat().st_size > 0
        verification = tool._verify_with_context({"path": str(target)}, result)

        assert verification.status == VerificationStatus.VERIFIED
        assert verification.evidence == {"content_read_back_matched": True}

    def test_an_in_memory_capture_is_not_called_verified(self, fixture):
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        tool = BrowserScreenshotTool(allowed_dirs=[])
        result = tool.execute()

        assert result.success is True
        assert result.metadata["screenshot_base64"]
        verification = tool._verify_with_context({}, result)

        assert verification.status == VerificationStatus.NOT_VERIFIED
        assert verification.evidence == {"written_to_disk": False}


# ---------------------------------------------------------------------------
# Failure paths
# ---------------------------------------------------------------------------


class TestFailures:
    def test_a_hanging_page_times_out_with_a_timeout_category(self, fixture):
        result = BrowserNavigateTool().execute(
            url=f"{fixture.base}/hang", timeout_ms=1000
        )

        assert result.success is False
        assert result.metadata["failure_category"] == "timeout"
        assert "timed out" in result.content.lower()
        # The session survives a timeout: a failed navigation must not wedge it.
        assert BrowserNavigateTool().execute(url=f"{fixture.base}/report").success

    def test_an_unreachable_port_reports_an_error_not_a_page(self, fixture, monkeypatch):
        """A refused connection is a failure, not a page with empty content."""

        def _check(url: str):
            # Allowed past the guard so the failure under test is the transport
            # one, not the policy one.
            if url.startswith("http://127.0.0.1:1/"):
                return None
            return _REAL_CHECK_SSRF(url)

        monkeypatch.setattr(ssrf_module, "check_ssrf", _check)

        result = BrowserNavigateTool().execute(url="http://127.0.0.1:1/nothing-here")

        assert result.success is False
        assert result.metadata["failure_category"] in {"tool_error", "timeout"}
        assert "[Content" not in result.content

    def test_clicking_a_private_link_is_blocked(self, fixture):
        """A link is not a trusted destination just because a page contained it.

        The private server is live on another loopback port, so this is the hard
        case: the browser really can reach it, the click really navigates there,
        and the adapter still refuses to hand the content back.
        """
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        before = len(fixture.private_hits)
        result = BrowserClickTool().execute(selector="#private-link")

        assert result.success is False
        assert result.metadata["failure_category"] == "permission_denied"
        assert "disallowed destination" in result.content
        # The private page was reached (the browser cannot un-request it), but
        # its content never became a tool result.
        assert len(fixture.private_hits) > before
        assert "PRIVATE-CANARY-SECRET" not in result.content
        # The browser was moved off the blocked page rather than left on it.
        assert not browser_module._session.current_url().startswith(
            fixture.private_base
        )

    def test_a_redirect_to_a_private_page_is_blocked(self, fixture):
        """A public URL that redirects to a private one is refused after arrival."""
        result = BrowserNavigateTool().execute(url=f"{fixture.base}/redirect-private")

        assert result.success is False
        assert result.metadata["failure_category"] == "permission_denied"
        assert "redirected" in result.content
        assert "PRIVATE-CANARY-SECRET" not in result.content
        # The browser did not stay parked on the private page.
        assert not browser_module._session.current_url().startswith(
            fixture.private_base
        )

    def test_private_destination_is_refused_outright(self, fixture, monkeypatch):
        """Without the fixture relaxation the guard blocks the request itself."""
        monkeypatch.setattr(ssrf_module, "check_ssrf", _REAL_CHECK_SSRF)

        result = BrowserNavigateTool().execute(url="http://127.0.0.1:9/x")

        assert result.success is False
        assert result.metadata["failure_category"] == "permission_denied"
        assert "SSRF" in result.content
        # Nothing was launched to try it: the refusal is decided before the
        # browser is touched.
        assert browser_session_state()["started"] is False

    def test_missing_element_fails_with_a_usable_hint(self, fixture):
        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        result = BrowserClickTool().execute(selector="#does-not-exist")

        assert result.success is False
        assert "No element matched" in result.content
        # The hint lists what is clickable, so the model can retry meaningfully.
        assert "Visible clickable elements" in result.content


class TestAccessibilityTree:
    """The AX tool broke silently when Playwright removed ``Page.accessibility``.

    It is not a verified tool - re-rendering the tree and comparing it with
    itself would prove nothing - but it must actually read the page.
    """

    def test_ax_tree_reads_the_real_page(self, fixture):
        from openjarvis.tools.browser_axtree import BrowserAXTreeTool

        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        result = BrowserAXTreeTool().execute()

        assert result.success is True, result.content
        assert "Reactor report" in result.content
        assert result.metadata["node_count"] > 1
        # The installed Playwright has no ``Page.accessibility``, so the tool
        # must have used the supported replacement rather than failing.
        assert result.metadata["backend"] == "aria_snapshot"

    def test_ax_tree_depth_limit_keeps_the_root_only(self, fixture):
        from openjarvis.tools.browser_axtree import BrowserAXTreeTool

        BrowserNavigateTool().execute(url=f"{fixture.base}/report")
        deep = BrowserAXTreeTool().execute()
        shallow = BrowserAXTreeTool().execute(max_depth=1)

        assert shallow.success is True
        assert shallow.metadata["node_count"] < deep.metadata["node_count"]
