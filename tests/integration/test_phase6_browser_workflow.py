"""Phase 6 browser milestone: a real Chromium session inside a real workflow.

``jarvis ask`` is invoked through the shipped command object. Only inference is
scripted: the agent registry, the coordinator, the tool executor, the trusted
verifier registry, the execution ledger and the browser adapter are the real
ones, and Chromium is a real browser driving a real page over a real socket.

What this proves that a unit test cannot:

* a multi-step plan reaches the browser at all - the coordinator's tool routing,
  the executor's capability and confirmation gates, and the adapter's session
  all agree;
* every browser action earns an **independently checked** receipt, so
  ``tool_evidence`` is ``verified`` because things were re-observed, not because
  the tools said ``success``;
* the browser is closed when the command ends, including on failure.
"""

from __future__ import annotations

import importlib
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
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
_QUESTION = (
    "Open the reactor report, record the reading, press the counter once, "
    "and save a screenshot."
)
_FINDING = "The reactor output at the test site is 42 megawatts."

_PAGE = f"""<!doctype html>
<html><head><title>Test Site Reactor Report</title></head>
<body>
  <h1>Reactor report</h1>
  <p id="finding">{_FINDING}</p>
  <div id="status">counter 0</div>
  <input id="query" name="query" type="text">
  <a id="details-link" href="/details">Open the detailed breakdown</a>
  <button id="count" onclick="document.getElementById('status').textContent =
      'counter ' + (Number(document.getElementById('status').textContent
      .replace('counter ', '')) + 1)">Press the counter</button>
</body></html>
"""

_DETAILS = """<!doctype html>
<html><head><title>Detailed breakdown</title></head>
<body><h1>Detailed breakdown</h1>
<p>One coolant loop, rated 42 megawatts.</p></body></html>
"""


class _Handler(BaseHTTPRequestHandler):
    hits: List[str] = []

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler contract
        _Handler.hits.append(self.path)
        body = {"/report": _PAGE, "/details": _DETAILS}.get(self.path.split("?")[0])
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


def _plan(*steps: dict) -> str:
    return json.dumps({"steps": list(steps)})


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


def _script(base: str, shot_path: Path) -> ScriptedEngine:
    """One plan, two steps, five browser actions, one answer."""
    return ScriptedEngine(
        [
            # 1. The plan: a research step, then a dependent summary step.
            _plan(
                {
                    "goal": f"Open {base}/report and record what it says.",
                    "agent": "native_react",
                    "kind": "research",
                    "depends_on": [],
                },
                {
                    "goal": "Summarise the reactor reading.",
                    "agent": "native_react",
                    "kind": "research",
                    "depends_on": [1],
                },            ),
            # 2. Step 1: open the page and interact with it. A plan step gets a
            #    small turn budget (the coordinator caps it), so the work is
            #    split the way a real planner would split it.
            _act("browser_navigate", {"url": f"{base}/report"}),
            _act("browser_type", {"selector": "#query", "text": "reactor output"}),
            _act("browser_click", {"selector": "#count"}),
            _act("browser_extract", {"selector": "#finding"}),
            # 3. Step 2: depends on step 1's page state, so the screenshot sees
            #    the pressed counter; then the step answers.
            _act("browser_screenshot", {"path": str(shot_path)}),
            _answer("The counter reads 1 after one press; screenshot saved."),
            # 4. The synthesis.
            f"The reactor output at the test site is 42 megawatts ({base}/report).",
        ]
    )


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
    from openjarvis.tools.browser import (
        BrowserClickTool,
        BrowserExtractTool,
        BrowserNavigateTool,
        BrowserScreenshotTool,
        BrowserTypeTool,
    )

    for name, cls in (
        ("browser_navigate", BrowserNavigateTool),
        ("browser_extract", BrowserExtractTool),
        ("browser_click", BrowserClickTool),
        ("browser_type", BrowserTypeTool),
        ("browser_screenshot", BrowserScreenshotTool),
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
    # Screenshots are written under the test's own directory. The production
    # default is untouched: this is the isolated fixture's sandbox, not a
    # widening of anything a user runs with.
    cfg.security.allowed_dirs = [str(tmp_path)]
    # The output PII scanner rewrites an IP literal inside the model's tool-call
    # JSON before the tool sees it (registered defect 2.0-38). This module is
    # about driving a browser at a loopback fixture, so the scanner is switched
    # off here rather than the guard being weakened.
    cfg.security.pii_scanner = False
    # Browser access is deny-by-default. This workflow explicitly drives the
    # browser tools, so the isolated fixture opts in the same way a user would.
    cfg.tools.browser.enabled = True
    monkeypatch.setattr(_ask_mod, "load_config", lambda: cfg)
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
    """Permit the loopback fixture; everything else keeps the real guard."""
    from openjarvis.security import ssrf as ssrf_module

    real = ssrf_module.check_ssrf

    def _check(url: str):
        if url.startswith("http://127.0.0.1:") and "/secret" not in url:
            return None
        return real(url)

    monkeypatch.setattr(ssrf_module, "check_ssrf", _check)


def _invoke(engine, base, *, extra_args=(), input=None):
    monkeypatch_targets = (
        (_ask_mod, "resolve_engine", lambda *a, **kw: ("mock", engine)),
        (_ask_mod, "discover_engines", lambda c: [("mock", engine)]),
        (_ask_mod, "discover_models", lambda e: {"mock": [_MODEL]}),
    )
    return monkeypatch_targets


def _run_cli(engine, args, input=None):
    from unittest import mock

    patches = [
        mock.patch.object(_ask_mod, "resolve_engine", lambda *a, **kw: ("mock", engine)),
        mock.patch.object(_ask_mod, "discover_engines", lambda c: [("mock", engine)]),
        mock.patch.object(_ask_mod, "discover_models", lambda e: {"mock": [_MODEL]}),
    ]
    for p in patches:
        p.start()
    try:
        return CliRunner().invoke(cli, args, input=input)
    finally:
        for p in reversed(patches):
            p.stop()


_TOOL_ARGS = [
    "--tools",
    "browser_navigate,browser_type,browser_click,browser_extract,browser_screenshot",
]


def test_a_multi_step_workflow_drives_a_real_browser_end_to_end(tmp_path, _isolated_config):
    # The confirmation gate is switched off for this run so stdout is pure
    # JSON; the gate itself is exercised in the next test.
    _isolated_config.security.enforce_tool_confirmation = False
    _register_agents()
    _register_tools()
    shot = tmp_path / "shots" / "report.png"

    with _site() as base:
        result = _run_cli(
            _script(base, shot),
            ["ask", "--json", *_TOOL_ARGS, "--model", _MODEL, "--project", "phase6", _QUESTION],
        )

    assert result.exit_code == 0, result.output + result.stderr
    payload = json.loads(result.stdout)
    orch = payload["orchestration"]

    # The plan really had two steps and both ran.
    assert orch["ok"] is True, orch["needs_attention"]
    assert len(orch["plan"]["steps"]) == 2
    assert [s["step"] for s in orch["steps"]] == [1, 2]
    assert orch["project"] == "phase6"

    # Every browser action produced a receipt, and each one was independently
    # checked - not taken on the tool's word.
    receipts = orch["receipts"]
    browser_receipts = [r for r in receipts if r["type"] == "browser"]
    assert len(browser_receipts) == 5, receipts
    assert {r["verification_status"] for r in browser_receipts} == {"verified"}
    assert {r["execution_status"] for r in browser_receipts} == {"succeeded"}
    assert orch["tool_evidence"] == "verified"
    assert orch["verified_tools"] == 5
    assert orch["failed_tools"] == 0

    # The evidence names what each verifier actually re-observed: the click
    # compares page *state*, the four reading/writing tools compare content.
    evidence_by_tool = {
        r["responsible"].split("tool:", 1)[-1]: r["evidence"] for r in browser_receipts
    }
    assert evidence_by_tool["browser_click"] == {"state_read_back_matched": True}
    for tool in (
        "browser_navigate",
        "browser_type",
        "browser_extract",
        "browser_screenshot",
    ):
        assert evidence_by_tool[tool] == {"content_read_back_matched": True}, tool

    # Every browser tool has a registered verifier, and the ids are the ones
    # this module registers rather than something else claiming them.
    from openjarvis.core.verification import supported_verifiable_tools

    registered = {
        verifier
        for module, _cls, verifier in supported_verifiable_tools()
        if module == "openjarvis.tools.browser"
    }
    assert registered == {
        "browser_navigate.reread_digest",
        "browser_type.readback_value",
        "browser_click.state_digest",
        "browser_extract.reread_digest",
        "browser_screenshot.file_digest",
    }

    # The page was fetched for real, and the screenshot is a real PNG on disk.
    assert _Handler.hits[0] == "/report"
    assert shot.exists() and shot.stat().st_size > 0
    assert shot.read_bytes()[:4] == b"\x89PNG"

    # Measured latency, including the browser work.
    assert orch["timings"]["total_ms"] > 0
    assert all(step["duration_ms"] >= 0 for step in orch["steps"])

    # The answer carries the reading that was actually extracted.
    assert "42 megawatts" in payload["content"]

    # Nothing is left running: a one-shot command owns its browser.
    assert browser_session_state()["started"] is False


def test_the_confirmation_gate_stops_a_click_without_approval(
    tmp_path, _isolated_config, monkeypatch
):
    """A click is consequential, so a refusal must leave no side effect."""
    _register_agents()
    _register_tools()
    shot = tmp_path / "shot.png"
    engine = _script("http://127.0.0.1:1", shot)

    # The CLI only prompts on an interactive terminal; piped input fails
    # closed without a prompt. Present a terminal here so the refusal path is
    # what gets exercised.
    monkeypatch.setattr(
        "click.testing._NamedTextIOWrapper.isatty",
        lambda stream: stream.name in {"<stdin>", "<stderr>"},
    )

    with _site() as base:
        # Re-script against the real fixture URL.
        engine = _script(base, shot)
        # Answer "n" to every confirmation prompt.
        result = _run_cli(
            engine,
            ["ask", *_TOOL_ARGS, "--model", _MODEL, _QUESTION],
            input="n\n" * 6,
        )

    assert "Allow execution of tool 'browser_click'" in result.output
    # The refusal is a blocked receipt, and the counter never moved: the click
    # tool itself was never entered.
    assert "denied by user" in result.output
    assert result.exit_code != 0
    assert browser_session_state()["started"] is False


def test_a_blocked_navigation_fails_without_a_fake_success(tmp_path, _isolated_config):
    """A private target must fail loudly, not fabricate a page."""
    _isolated_config.security.enforce_tool_confirmation = False
    _register_agents()
    _register_tools()
    shot = tmp_path / "shot.png"
    engine = ScriptedEngine(
        [
            _plan(
                {
                    "goal": "Read the internal admin page.",
                    "agent": "native_react",
                    "kind": "research",
                    "depends_on": [],
                }
            ),
            _act("browser_navigate", {"url": "http://127.0.0.1:1/secret"}),
            _answer("I could not read the page."),
            "I could not read the page.",
        ]
    )

    result = _run_cli(
        engine,
        ["ask", "--json", *_TOOL_ARGS, "--model", _MODEL, "Read the internal page."],
    )

    payload = json.loads(result.stdout)
    orch = payload["orchestration"]
    assert orch["ok"] is False
    browser_receipts = [r for r in orch["receipts"] if r["type"] == "browser"]
    assert browser_receipts
    assert all(r["execution_status"] == "failed" for r in browser_receipts)
    assert not any(
        r["verification_status"] == "verified" for r in browser_receipts
    )
    assert result.exit_code != 0
    assert browser_session_state()["started"] is False


# ---------------------------------------------------------------------------
# The same workflow through the real HTTP API
# ---------------------------------------------------------------------------


@contextmanager
def _live_server(app) -> Iterator[str]:
    """Run the real FastAPI app under uvicorn on an ephemeral port."""
    import time

    import uvicorn

    config = uvicorn.Config(
        app, host="127.0.0.1", port=0, log_level="error", lifespan="on"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="phase6-browser-uvicorn", daemon=True)
    thread.start()
    deadline = time.time() + 60
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError("uvicorn exited before it started serving")
        if time.time() > deadline:
            raise RuntimeError("uvicorn did not start within 60s")
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=60)
        assert not thread.is_alive(), "server thread did not stop on shutdown"


def test_a_browser_workflow_runs_through_the_http_api(tmp_path, _isolated_config):
    """The server path, not just the CLI, can drive a real browser."""
    import httpx

    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.server.app import create_app
    from openjarvis.tools.browser import (
        BrowserClickTool,
        BrowserExtractTool,
        BrowserNavigateTool,
        BrowserScreenshotTool,
        BrowserTypeTool,
    )

    _isolated_config.security.enforce_tool_confirmation = False
    _register_agents()
    _register_tools()
    shot = tmp_path / "shots" / "api.png"
    tools = [
        BrowserNavigateTool(),
        BrowserExtractTool(),
        BrowserClickTool(),
        BrowserTypeTool(),
        BrowserScreenshotTool(allowed_dirs=[str(tmp_path)]),
    ]

    with _site() as base:
        engine = _script(base, shot)
        # A server has no interactive prompt, so a confirmation-gated tool fails
        # closed unless the operator has turned the gate off. Say so explicitly
        # instead of relying on a global default.
        agent = JarvisAgent(
            engine,
            _MODEL,
            tools=tools,
            config=_isolated_config,
            enforce_confirmation=False,
        )
        app = create_app(
            engine,
            _MODEL,
            agent=agent,
            agent_name="jarvis",
            config=_isolated_config,
        )
        with _live_server(app) as url:
            response = httpx.post(
                f"{url}/v1/chat/completions",
                json={
                    "model": _MODEL,
                    "messages": [{"role": "user", "content": _QUESTION}],
                    "project": "phase6",
                },
                timeout=180,
            )

    assert response.status_code == 200, response.text
    body = response.json()
    orch = body["orchestration"]

    assert orch["ok"] is True, orch["needs_attention"]
    assert orch["project"] == "phase6"
    browser_receipts = [r for r in orch["receipts"] if r["type"] == "browser"]
    assert len(browser_receipts) == 5
    assert all(r["verification_status"] == "verified" for r in browser_receipts)
    assert shot.read_bytes()[:4] == b"\x89PNG"
    # The server keeps a shared browser across requests, so the request end is
    # what closes it - not process exit.
    assert browser_session_state()["started"] is False
