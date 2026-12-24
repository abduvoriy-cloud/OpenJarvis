"""Mission 8.6: browser-intelligence tools inside the real agent workflow.

``jarvis ask`` is invoked through the shipped command object. Only inference is
scripted: the agent registry, coordinator, tool resolver, executor, verification
registry, execution ledger and the browser adapter are the real ones, driving a
real Chromium against a loopback fixture site.

Five everyday requests are exercised end to end:

1. "Open this website and summarize..." - ``browser_open`` + ``browser_read``.
2. "Find the official documentation..." - configured ``browser_search`` (web).
3. "Search this page..." - ``browser_open`` + ``browser_search`` (page).
4. "Open the relevant result..." - ``browser_open`` + ``browser_click`` +
   ``browser_read``.
5. "Find the contact information..." - ``browser_open`` + ``browser_search``.

Each test asserts what was requested, what the browser actually did, what was
independently verified, and - in the refusal case - what was blocked without a
side effect.
"""

from __future__ import annotations

import importlib
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Iterator, List, Sequence

import pytest
from click.testing import CliRunner

pytest.importorskip("playwright", reason="browser extra not installed")

from openjarvis.cli import cli  # noqa: E402
from openjarvis.core.config import JarvisConfig  # noqa: E402
from openjarvis.core.registry import AgentRegistry, ToolRegistry  # noqa: E402
from openjarvis.orchestration import coordinator as coordinator_module  # noqa: E402
from openjarvis.orchestration.capabilities import ModelCapabilities  # noqa: E402
from openjarvis.tools.browser import (  # noqa: E402
    browser_session_state,
    close_browser_session,
)

_ask_mod = importlib.import_module("openjarvis.cli.ask")

_MODEL = "test-model"

_DOCS_PAGE = """<!doctype html>
<html><head><title>Test Site Documentation</title></head>
<body>
  <header id="site-header"><h1>Documentation Portal</h1></header>
  <nav id="site-nav" role="navigation">
    <a href="/guide">User guide</a>
    <a href="/api">API reference</a>
  </nav>
  <main id="content">
    <article>
      <h2>Getting started</h2>
      <p>The reactor test lab documentation explains installation and calibration.</p>
      <section id="contact">
        <h3>Contact</h3>
        <p>Email support at support@example.test for help with the reactor lab.</p>
      </section>
    </article>
    <a id="next-link" href="/results">Open the results</a>
    <a id="buy-btn" href="/purchase">Buy now</a>
  </main>
</body></html>
"""

_RESULTS_PAGE = """<!doctype html>
<html><head><title>Calibration results</title></head>
<body>
  <main id="main">
    <h1>Calibration results</h1>
    <p>The calibration result is 42 units.</p>
  </main>
</body></html>
"""

_SEARCH_PAGE = """<!doctype html>
<html><head><title>Search results</title></head>
<body>
  <main id="main">
    <h1>Search results for reactor lab</h1>
    <p>The official reactor lab documentation is here.</p>
    <a href="/results">Official documentation</a>
  </main>
</body></html>
"""

_PURCHASE_PAGE = """<!doctype html>
<html><head><title>Purchase complete</title></head>
<body><h1>Purchase complete</h1></body></html>
"""


class _Handler(BaseHTTPRequestHandler):
    hits: List[str] = []

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler contract
        _Handler.hits.append(self.path)
        path = self.path.split("?")[0]
        body = {
            "/docs": _DOCS_PAGE,
            "/results": _RESULTS_PAGE,
            "/search": _SEARCH_PAGE,
            "/purchase": _PURCHASE_PAGE,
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


@contextmanager
def _site() -> Iterator[str]:
    _Handler.hits = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


class ScriptedEngine:
    engine_id = "mock"

    def __init__(self, contents: Sequence[str]) -> None:
        self.contents: List[str] = list(contents)
        self.calls = 0

    def list_models(self) -> List[str]:
        return [_MODEL]

    def health(self) -> bool:
        return True

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.calls += 1
        content = self.contents.pop(0) if self.contents else "ok"
        return {
            "content": content,
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
            },
        }


def _plan(goal: str) -> str:
    return json.dumps(
        {
            "steps": [
                {
                    "goal": goal,
                    "agent": "native_react",
                    "kind": "research",
                    "depends_on": [],
                }
            ]
        }
    )


def _act(action: str, arguments: dict) -> str:
    return json.dumps(
        {
            "thought": f"use {action}",
            "action": action,
            "action_input": json.dumps(arguments),
        }
    )


def _answer(text: str) -> str:
    return json.dumps({"thought": "done", "final_answer": text})


def _register_agents() -> None:
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.agents.native_react import NativeReActAgent
    from openjarvis.agents.simple import SimpleAgent

    for name, cls in (
        ("jarvis", JarvisAgent),
        ("native_react", NativeReActAgent),
        ("simple", SimpleAgent),
    ):
        if not AgentRegistry.contains(name):
            AgentRegistry.register_value(name, cls)


def _register_tools() -> None:
    from openjarvis.tools.browser import BrowserClickTool
    from openjarvis.tools.browser_intelligence import (
        BrowserFillTool,
        BrowserOpenTool,
        BrowserReadTool,
        BrowserSearchTool,
        BrowserStatusTool,
    )

    for name, cls in (
        ("browser_open", BrowserOpenTool),
        ("browser_read", BrowserReadTool),
        ("browser_search", BrowserSearchTool),
        ("browser_fill", BrowserFillTool),
        ("browser_status", BrowserStatusTool),
        ("browser_click", BrowserClickTool),
    ):
        if not ToolRegistry.contains(name):
            ToolRegistry.register(name)(cls)


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    cfg = JarvisConfig()
    cfg.telemetry.enabled = False
    cfg.telemetry.gpu_metrics = False
    cfg.traces.enabled = False
    cfg.memory.enabled = False
    cfg.skills.enabled = False
    cfg.history.db_path = str(tmp_path / "history.db")
    cfg.security.pii_scanner = False
    # Browser access is deny-by-default; these workflows opt in as a user would.
    cfg.tools.browser.enabled = True
    monkeypatch.setattr(_ask_mod, "load_config", lambda: cfg)
    # The tools read [tools.browser] through core.config.load_config directly.
    core_config = importlib.import_module("openjarvis.core.config")
    monkeypatch.setattr(core_config, "load_config", lambda: cfg)
    return cfg


@pytest.fixture(autouse=True)
def _fixed_routing(monkeypatch):
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(
                model_id=_MODEL,
                engine_key="mock",
                local=True,
                context_length=8192,
                parameter_count_b=2.0,
                supports_tools=True,
                source="test",
            )
        ],
    )


@pytest.fixture(autouse=True)
def _clean_state():
    from openjarvis.core.execution import LEDGER
    from openjarvis.core.history import detach_history_store

    close_browser_session()
    LEDGER.clear()
    detach_history_store()
    yield
    detach_history_store()
    LEDGER.clear()
    close_browser_session()


@pytest.fixture(autouse=True)
def _allow_fixture_host(monkeypatch):
    """Permit the loopback fixture only; everything else keeps the real guard."""
    from openjarvis.security import ssrf as ssrf_module

    real = ssrf_module.check_ssrf

    def _check(url: str):
        if url.startswith("http://127.0.0.1:") and "/purchase" not in url:
            return None
        return real(url)

    monkeypatch.setattr(ssrf_module, "check_ssrf", _check)


def _run_cli(engine, args):
    from unittest import mock

    patches = [
        mock.patch.object(_ask_mod, "resolve_engine", lambda *a, **kw: ("mock", engine)),
        mock.patch.object(_ask_mod, "discover_engines", lambda c: [("mock", engine)]),
        mock.patch.object(_ask_mod, "discover_models", lambda e: {"mock": [_MODEL]}),
    ]
    for p in patches:
        p.start()
    try:
        return CliRunner().invoke(cli, args)
    finally:
        for p in reversed(patches):
            p.stop()


_TOOL_ARGS = ["--tools", "browser_open,browser_read,browser_search,browser_click"]


def _run_workflow(engine, question, cfg, *, tools=_TOOL_ARGS):
    cfg.security.enforce_tool_confirmation = False
    _register_agents()
    _register_tools()
    return _run_cli(
        engine,
        ["ask", "--json", *tools, "--model", _MODEL, "m86", question],
    )


def _receipts_by_tool(orch: dict) -> dict[str, dict]:
    return {
        receipt["responsible"].split("tool:", 1)[-1]: receipt
        for receipt in orch["receipts"]
        if receipt["responsible"].startswith("tool:")
    }


def _assert_verified(orch: dict, tool: str, evidence: dict) -> dict:
    receipt = _receipts_by_tool(orch)[tool]
    assert receipt["execution_status"] == "succeeded", receipt
    assert receipt["verification_status"] == "verified", receipt
    assert receipt["evidence"] == evidence, receipt
    assert receipt["requested_action"].startswith(tool), receipt
    return receipt


# ---------------------------------------------------------------------------
# The five everyday requests
# ---------------------------------------------------------------------------


def test_open_this_website_and_summarize(_isolated_config):
    with _site() as base:
        engine = ScriptedEngine(
            [
                _plan(f"Open {base}/docs and summarize it."),
                _act("browser_open", {"url": f"{base}/docs"}),
                _act("browser_read", {}),
                _answer(
                    "The Documentation Portal explains installation and"
                    " calibration for the reactor test lab."
                ),
                "The Documentation Portal explains installation and calibration"
                " for the reactor test lab.",
            ]
        )
        result = _run_workflow(
            engine,
            f"Open {base}/docs and summarize what it says.",
            _isolated_config,
        )

    assert result.exit_code == 0, result.output + result.stderr
    payload = json.loads(result.stdout)
    orch = payload["orchestration"]
    assert orch["ok"] is True, orch["needs_attention"]
    assert "installation and calibration" in payload["content"]

    _assert_verified(
        orch, "browser_open", {"content_read_back_matched": True}
    )
    read_receipt = _assert_verified(
        orch, "browser_read", {"content_read_back_matched": True}
    )
    assert read_receipt["requested_action"] == "browser_read"
    assert orch["tool_evidence"] == "verified"
    assert orch["verified_tools"] == 2
    assert orch["failed_tools"] == 0
    assert _Handler.hits == ["/docs"]
    assert browser_session_state()["started"] is False


def test_find_the_official_documentation_with_configured_web_search(_isolated_config):
    with _site() as base:
        _isolated_config.tools.browser.search_url_template = (
            f"{base}/search?q={{query}}"
        )
        engine = ScriptedEngine(
            [
                _plan("Find the official reactor lab documentation."),
                _act(
                    "browser_search",
                    {"query": "reactor lab", "mode": "web"},
                ),
                _answer("The official reactor lab documentation is on the results page."),
                "The official reactor lab documentation is on the results page.",
            ]
        )
        result = _run_workflow(
            engine,
            "Find the official documentation for the reactor lab.",
            _isolated_config,
        )

    assert result.exit_code == 0, result.output + result.stderr
    payload = json.loads(result.stdout)
    orch = payload["orchestration"]
    assert orch["ok"] is True, orch["needs_attention"]
    assert "official reactor lab documentation" in payload["content"]

    receipt = _assert_verified(
        orch, "browser_search", {"content_read_back_matched": True}
    )
    assert receipt["requested_action"] == "browser_search reactor lab"
    assert _Handler.hits[0] == "/search?q=reactor+lab"
    assert orch["verified_tools"] == 1
    assert browser_session_state()["started"] is False


def test_search_this_page_for_a_term(_isolated_config):
    with _site() as base:
        engine = ScriptedEngine(
            [
                _plan("Search the open page for calibration."),
                _act("browser_open", {"url": f"{base}/docs"}),
                _act("browser_search", {"query": "calibration"}),
                _answer("The page mentions calibration in the reactor lab documentation."),
                "The page mentions calibration in the reactor lab documentation.",
            ]
        )
        result = _run_workflow(
            engine,
            "Search this page for calibration.",
            _isolated_config,
        )

    assert result.exit_code == 0, result.output + result.stderr
    payload = json.loads(result.stdout)
    orch = payload["orchestration"]
    assert orch["ok"] is True, orch["needs_attention"]

    _assert_verified(orch, "browser_open", {"content_read_back_matched": True})
    search_receipt = _assert_verified(
        orch, "browser_search", {"content_read_back_matched": True}
    )
    assert search_receipt["requested_action"] == "browser_search calibration"
    assert orch["verified_tools"] == 2
    assert _Handler.hits == ["/docs"]
    assert browser_session_state()["started"] is False


def test_open_the_relevant_result_from_a_page_link(_isolated_config):
    with _site() as base:
        engine = ScriptedEngine(
            [
                _plan("Open the results link and read it."),
                _act("browser_open", {"url": f"{base}/docs"}),
                _act(
                    "browser_click",
                    {"selector": "Open the results", "by_text": True},
                ),
                _act("browser_read", {}),
                _answer("The calibration result is 42 units."),
                "The calibration result is 42 units.",
            ]
        )
        result = _run_workflow(
            engine,
            "Open the relevant result on the page.",
            _isolated_config,
        )

    assert result.exit_code == 0, result.output + result.stderr
    payload = json.loads(result.stdout)
    orch = payload["orchestration"]
    assert orch["ok"] is True, orch["needs_attention"]
    assert "42 units" in payload["content"]

    _assert_verified(orch, "browser_open", {"content_read_back_matched": True})
    click_receipt = _assert_verified(
        orch, "browser_click", {"state_read_back_matched": True}
    )
    assert click_receipt["requested_action"] == "browser_click Open the results"
    read_receipt = _assert_verified(
        orch, "browser_read", {"content_read_back_matched": True}
    )
    assert read_receipt["requested_action"] == "browser_read"
    # The browser really followed the link to /results.
    assert _Handler.hits == ["/docs", "/results"]
    assert orch["verified_tools"] == 3
    assert browser_session_state()["started"] is False


def test_find_contact_information_on_a_page(_isolated_config):
    with _site() as base:
        engine = ScriptedEngine(
            [
                _plan("Find contact information on the documentation page."),
                _act("browser_open", {"url": f"{base}/docs"}),
                _act("browser_search", {"query": "contact"}),
                _answer("Contact support at support@example.test."),
                "Contact support at support@example.test.",
            ]
        )
        result = _run_workflow(
            engine,
            "Find the contact information on this page.",
            _isolated_config,
        )

    assert result.exit_code == 0, result.output + result.stderr
    payload = json.loads(result.stdout)
    orch = payload["orchestration"]
    assert orch["ok"] is True, orch["needs_attention"]
    assert "support@example.test" in payload["content"]

    _assert_verified(orch, "browser_search", {"content_read_back_matched": True})
    assert orch["verified_tools"] == 2
    assert browser_session_state()["started"] is False


# ---------------------------------------------------------------------------
# Blocked actions and the opt-in gate
# ---------------------------------------------------------------------------


def test_a_purchase_click_is_blocked_without_acting_or_verifying(_isolated_config):
    with _site() as base:
        engine = ScriptedEngine(
            [
                _plan("Press the purchase button."),
                _act("browser_open", {"url": f"{base}/docs"}),
                _act("browser_click", {"selector": "#buy-btn"}),
                _answer("I did not press Buy now; that action is blocked."),
                "I did not press Buy now; that action is blocked.",
            ]
        )
        result = _run_workflow(
            engine,
            "Buy now and tell me what happens.",
            _isolated_config,
        )

    payload = json.loads(result.stdout)
    orch = payload["orchestration"]
    receipts = _receipts_by_tool(orch)
    click_receipt = receipts["browser_click"]
    assert click_receipt["execution_status"] == "blocked", click_receipt
    assert click_receipt["verification_status"] == "not_verified", click_receipt
    assert click_receipt["requested_action"] == "browser_click #buy-btn"
    # The open that did happen is still independently verified.
    assert receipts["browser_open"]["execution_status"] == "succeeded"
    assert receipts["browser_open"]["verification_status"] == "verified"
    # The click never reached the page: the purchase route was never requested.
    assert _Handler.hits == ["/docs"]
    assert browser_session_state()["started"] is False
    # The blocked attempt is not counted as verified tool evidence.
    assert orch["tool_evidence"] != "verified"
    assert orch["failures"]["by_category"].get("permission_denied") or orch[
        "receipts_summary"
    ]["execution"].get("blocked")


def test_browser_tools_are_refused_when_browser_access_is_disabled(
    _isolated_config,
):
    with _site() as base:
        _isolated_config.tools.browser.enabled = False
        engine = ScriptedEngine(
            [
                _plan("Open the documentation."),
                _act("browser_open", {"url": f"{base}/docs"}),
                _answer("I could not open the page because browser access is disabled."),
                "I could not open the page because browser access is disabled.",
            ]
        )
        result = _run_workflow(
            engine,
            f"Open {base}/docs and summarize it.",
            _isolated_config,
        )

    # Nothing reached the browser or the site.
    assert browser_session_state()["started"] is False
    assert _Handler.hits == []
    # The refusal is visible rather than a silent fake success.
    combined = result.output + (result.stderr or "")
    if result.exit_code == 0 and result.stdout.strip().startswith("{"):
        payload = json.loads(result.stdout)
        orch = payload.get("orchestration", {})
        browser_receipts = [
            r
            for r in orch.get("receipts", [])
            if str(r.get("responsible", "")).startswith("tool:browser")
        ]
        assert browser_receipts == []
        assert orch.get("verified_tools", 0) == 0
    else:
        assert "browser" in combined.lower()
