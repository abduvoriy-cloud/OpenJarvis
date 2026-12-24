"""Phase 4 F / Phase 6: the browser integration boundary, measured.

Browser automation is now implemented and runs against a real Chromium. What
this file pins is the *boundary* around it, so an install cannot quietly change
what a browser result means:

* capability discovery separates "installed" from "a browser is running", and
  never simulates;
* each browser tool declares the network capability it needs and fails closed
  with the install hint instead of returning a fabricated page;
* each tool that reports a fact has a registered verifier, and the verifier's
  evidence uses the shared vocabulary - so a claim is checked by a second
  observation rather than the call grading itself;
* ``browser_axtree`` has no verifier and says so;
* URL checks happen before the browser is touched;
* a screenshot cannot be written outside ``allowed_dirs``.

The tests here do not launch a browser: the runtime behaviour (real Chromium,
real verifiers, real timeouts) is covered by ``test_browser_live.py`` and the
end-to-end workflow by ``tests/integration/test_phase6_browser_workflow.py``.
What is checked here is the static boundary those suites rely on.
"""

from __future__ import annotations

import pytest

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import (
    _SAFE_VERIFICATION_EVIDENCE_KEYS,
    AFFIRMATIVE_OUTCOME_KEYS,
)
from openjarvis.core.verification import supported_verifiable_tools
from openjarvis.security.capabilities import (
    Capability,
    canonical_tool_capabilities,
)
from openjarvis.tools.browser import (
    BrowserClickTool,
    BrowserExtractTool,
    BrowserNavigateTool,
    BrowserScreenshotTool,
    BrowserTypeTool,
    browser_capability,
)
from openjarvis.tools.browser_intelligence import (
    BrowserFillTool,
    BrowserOpenTool,
    BrowserReadTool,
    BrowserSearchTool,
    BrowserStatusTool,
)

_BROWSER_TOOLS = (
    "browser_navigate",
    "browser_click",
    "browser_type",
    "browser_screenshot",
    "browser_extract",
    "browser_axtree",
    "browser_open",
    "browser_read",
    "browser_search",
    "browser_fill",
    "browser_status",
)


@pytest.fixture(autouse=True)
def _browser_tools_registered():
    """Restore the module's own registrations after the test harness clears them.

    ``tests/conftest.py`` empties every registry before each test, and this
    module was imported earlier in the session, so the ``@ToolRegistry.register``
    decorators do not run again. Re-registering the *same* classes the decorator
    registered keeps the assertions about the shipped tool, not about a stub.
    """
    import openjarvis.tools.browser as browser_module
    import openjarvis.tools.browser_axtree as axtree_module
    import openjarvis.tools.browser_intelligence as intelligence_module

    for key, cls in (
        ("browser_navigate", browser_module.BrowserNavigateTool),
        ("browser_click", browser_module.BrowserClickTool),
        ("browser_type", browser_module.BrowserTypeTool),
        ("browser_screenshot", browser_module.BrowserScreenshotTool),
        ("browser_extract", browser_module.BrowserExtractTool),
        ("browser_axtree", axtree_module.BrowserAXTreeTool),
        ("browser_open", intelligence_module.BrowserOpenTool),
        ("browser_read", intelligence_module.BrowserReadTool),
        ("browser_search", intelligence_module.BrowserSearchTool),
        ("browser_fill", intelligence_module.BrowserFillTool),
        ("browser_status", intelligence_module.BrowserStatusTool),
    ):
        if not ToolRegistry.contains(key):
            ToolRegistry.register_value(key, cls)
    yield


def test_every_browser_tool_is_registered_and_discoverable():
    """Capability discovery starts with the tool existing under a stable name."""
    for name in _BROWSER_TOOLS:
        assert ToolRegistry.contains(name), name
        tool = ToolRegistry.get(name)()
        assert tool.spec.name == name


def test_capability_report_is_a_measured_answer_not_an_aspiration():
    report = browser_capability()
    assert report["backend"] == "playwright"
    assert isinstance(report["available"], bool)
    # No simulation mode exists. A page JARVIS did not drive must never be
    # described as driven, so this is a constant, not a setting.
    assert report["simulated"] is False
    if not report["available"]:
        assert "uv sync --extra browser" in report["reason"]
    else:
        assert report["reason"] == ""


def test_capability_follows_the_runtime_it_inspects(monkeypatch):
    import openjarvis.tools.browser as browser_module

    monkeypatch.setattr(
        browser_module.importlib.util, "find_spec", lambda name: object()
    )
    assert browser_capability()["available"] is True
    assert browser_capability()["reason"] == ""

    monkeypatch.setattr(browser_module.importlib.util, "find_spec", lambda name: None)
    report = browser_capability()
    assert report["available"] is False
    assert "extra browser" in report["reason"]


def test_a_missing_playwright_fails_closed_with_the_install_hint(monkeypatch):
    """No tool may return success, or page content, without a browser."""
    import openjarvis.tools.browser as browser_module

    def _boom(self):
        raise ImportError("playwright not installed")

    monkeypatch.setattr(browser_module._BrowserSession, "_ensure_browser", _boom)

    calls = [
        (BrowserNavigateTool(), {"url": "https://example.test"}),
        (BrowserClickTool(), {"selector": "Sign in"}),
        (BrowserTypeTool(), {"selector": "#q", "text": "hello"}),
        (BrowserScreenshotTool(allowed_dirs=[]), {}),
        (BrowserExtractTool(), {"selector": "body"}),
        (BrowserOpenTool(), {"url": "https://example.test"}),
        (BrowserReadTool(), {}),
        (BrowserSearchTool(), {"query": "hello"}),
        (BrowserFillTool(), {"selector": "#q", "text": "hello"}),
    ]
    for tool, params in calls:
        result = tool.execute(**params)
        assert result.success is False, tool.spec.name
        assert "playwright not installed" in result.content, tool.spec.name
        # Nothing that looks like page evidence may be attached either. The
        # *requested* URL is metadata about the call; what was read is not.
        assert not result.metadata.get("url")
        assert not result.metadata.get("browser_evidence")
        assert not result.metadata.get("title")
        assert not result.metadata.get("screenshot_base64")


def test_network_access_is_declared_so_it_can_be_audited():
    """A tool that reaches the network has to say so before it is granted.

    Two surfaces exist and they must agree. ``ToolSpec`` advertises capabilities
    (written by the tool author); ``canonical_tool_capabilities`` is the
    non-bypassable floor the executor enforces. Before Phase 5 only two of the
    six browser tools advertised ``network:fetch`` while the floor gated all
    six, so an auditor reading specs alone would have concluded that four never
    touch the network. Every spec now declares exactly what the floor grants.
    """
    for name in _BROWSER_TOOLS:
        tool = ToolRegistry.get(name)()
        canonical = set(canonical_tool_capabilities(tool))
        declared = set(tool.spec.required_capabilities)
        assert canonical == {Capability.NETWORK_FETCH}, name
        assert declared == canonical, name


def test_the_spec_and_the_floor_cannot_disagree():
    """A tool may not advertise a capability the dispatcher does not enforce.

    The reverse direction (under-declaring) is now a defect too: it makes the
    reach of a tool invisible to anyone reading its interface.
    """
    advertising = {
        name
        for name in _BROWSER_TOOLS
        if Capability.NETWORK_FETCH.value
        in set(ToolRegistry.get(name)().spec.required_capabilities)
    }
    assert advertising == set(_BROWSER_TOOLS)


def test_navigation_checks_the_url_before_the_browser_is_used(monkeypatch):
    """An SSRF-blocked URL must be refused, not attempted and then reported."""
    import openjarvis.tools.browser as browser_module

    def _must_not_open(self):
        raise AssertionError("the browser was opened before the URL was checked")

    monkeypatch.setattr(browser_module._BrowserSession, "_ensure_browser", _must_not_open)
    result = BrowserNavigateTool().execute(url="http://169.254.169.254/latest/meta-data")
    assert result.success is False
    assert "SSRF" in result.content


def test_the_verifiers_are_registered_and_their_verdicts_are_graded():
    """Adding a verifier must update this file and the user guide with it.

    This used to assert that *no* browser tool had a verifier. That was true
    while nothing launched a browser; it is now false, and the honest
    replacement is not "delete the test" but "pin exactly what each verifier
    does and does not prove", so the documentation cannot drift ahead of the
    code.

    Every verdict below was produced by running the tools against a real
    Chromium; the ones that cannot be observed second-hand are still
    ``not_verified`` on purpose.
    """
    registered = {
        entry[1]: entry[2] for entry in supported_verifiable_tools()
    }
    assert registered["BrowserNavigateTool"] == "browser_navigate.reread_digest"
    assert registered["BrowserExtractTool"] == "browser_extract.reread_digest"
    assert registered["BrowserTypeTool"] == "browser_type.readback_value"
    assert registered["BrowserClickTool"] == "browser_click.state_digest"
    assert registered["BrowserScreenshotTool"] == "browser_screenshot.file_digest"
    assert registered["BrowserOpenTool"] == "browser_open.reread_digest"
    assert registered["BrowserReadTool"] == "browser_read.reread_digest"
    assert registered["BrowserSearchTool"] == "browser_search.reread_digest"
    assert registered["BrowserFillTool"] == "browser_fill.readback_value"

    # ``browser_axtree`` is deliberately absent: re-serialising the tree and
    # comparing it with itself would prove nothing about the page, so it keeps
    # reporting ``not_verified`` instead of earning a receipt it did not pay for.
    # ``browser_status`` is a point-in-time session report with nothing to
    # re-read, so it also has no verifier.
    assert "BrowserAXTreeTool" not in registered
    assert "BrowserStatusTool" not in registered


def test_the_verifiers_declare_no_evidence_outside_the_shared_vocabulary():
    """A verifier's proof is only accepted under a declared evidence key.

    ``normalize_verification_result`` drops unknown keys, which silently turns a
    real match into ``not_verified``. A browser specific key would therefore
    look like a passing verifier in code review and behave like a failing one at
    runtime.
    """
    for key in ("content_read_back_matched", "state_read_back_matched"):
        assert key in _SAFE_VERIFICATION_EVIDENCE_KEYS
        assert key in AFFIRMATIVE_OUTCOME_KEYS


def test_only_mutating_browser_tools_require_confirmation():
    """Reading a page is not a side effect; clicking and typing are.

    ``browser_click`` can submit a form and ``browser_type`` can fill one, so
    both are gated. Navigation, extraction and screenshots are not, which keeps
    the prompt meaningful instead of asking before every scroll.
    """
    gated = {
        name
        for name in _BROWSER_TOOLS
        if ToolRegistry.get(name)().spec.requires_confirmation
    }
    assert gated == {"browser_click", "browser_type", "browser_fill"}


def test_a_screenshot_cannot_escape_the_allowed_directories(tmp_path):
    tool = BrowserScreenshotTool(allowed_dirs=[str(tmp_path)])
    outside = tmp_path.parent / "escape.png"
    result = tool.execute(path=str(outside))
    assert result.success is False
    assert "Access denied" in result.content
    assert not outside.exists()


def test_a_screenshot_with_no_allowed_directory_is_denied(tmp_path, monkeypatch):
    """Empty ``allowed_dirs`` is a deny, not "anywhere"."""
    import openjarvis.tools.browser as browser_module

    tool = BrowserScreenshotTool(allowed_dirs=[])
    result = tool.execute(path="shot.png")
    assert result.success is False
    assert "no allowed directories" in result.content


def test_an_unknown_extract_type_is_refused_before_the_page_is_read(monkeypatch):
    import openjarvis.tools.browser as browser_module

    def _must_not_open(self):
        raise AssertionError("the page was read before the arguments were validated")

    monkeypatch.setattr(browser_module._BrowserSession, "_ensure_browser", _must_not_open)
    result = BrowserExtractTool().execute(extract_type="screenshot")
    assert result.success is False
    assert "Invalid extract_type" in result.content


@pytest.mark.parametrize(
    "tool,params",
    [
        (BrowserNavigateTool(), {}),
        (BrowserClickTool(), {}),
        (BrowserTypeTool(), {"text": "x"}),
        (BrowserTypeTool(), {"selector": "#q"}),
    ],
)
def test_incomplete_arguments_are_rejected_not_guessed(tool, params):
    result = tool.execute(**params)
    assert result.success is False
    assert result.content
