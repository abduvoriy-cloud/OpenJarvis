"""Phase 6: the same researched workflow, driven through the real CLI.

``jarvis ask`` is invoked with the shipped command object. Only the inference
engine is scripted: the agent registry, the coordinator, the tool executor, the
trusted verifier registry and the ``http_request`` tool are the real ones, and
the page is served over a real loopback socket.

This is the CLI counterpart of ``test_phase6_research_workflow.py``. It proves
that the latency numbers and the source-verification count reach the surface a
user actually runs, and that a verified turn exits 0.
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

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.core.registry import AgentRegistry, ToolRegistry
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities

_ask_mod = importlib.import_module("openjarvis.cli.ask")

_MODEL = "test-model"
_QUESTION = "What is the reactor output at the test site?"
_BODY = (
    "<html><head><title>Test site reactor report</title></head><body>"
    "<h1>Reactor report</h1>"
    "<p>The reactor output at the test site is 42 megawatts.</p>"
    "</body></html>"
)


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


class _SourceHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler contract
        self.server.state["hits"] += 1  # type: ignore[attr-defined]
        payload = _BODY.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        return


@contextmanager
def _source_server() -> Iterator[tuple[str, dict]]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SourceHandler)
    server.state = {"hits": 0}  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        yield f"http://127.0.0.1:{port}/report", server.state  # type: ignore[attr-defined]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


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
    from openjarvis.tools.http_request import HttpRequestTool

    if not ToolRegistry.contains("http_request"):
        ToolRegistry.register("http_request")(HttpRequestTool)


def _plan(*steps: dict) -> str:
    return json.dumps({"steps": list(steps)})


def _react(action: str, arguments: dict) -> str:
    return json.dumps(
        {
            "thought": "fetch the report",
            "action": action,
            "action_input": json.dumps(arguments),
        }
    )


def _answer(text: str) -> str:
    return json.dumps({"thought": "done", "final_answer": text})


def _script(url: str) -> ScriptedEngine:
    return ScriptedEngine(
        [
            _plan(
                {
                    "goal": f"Fetch {url} and report the reactor output.",
                    "agent": "native_react",
                    "kind": "research",
                    "depends_on": [],
                },
                {
                    "goal": "Summarise the reactor output.",
                    "agent": "native_react",
                    "kind": "research",
                    "depends_on": [1],
                },
            ),
            _react("http_request", {"url": url}),
            _answer(f"The reactor output at the test site is 42 megawatts. Source: {url}"),
            _answer("The test site reactor output is 42 megawatts."),
            f"The reactor output at the test site is 42 megawatts ({url}).",
        ]
    )


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    cfg = JarvisConfig()
    cfg.telemetry.enabled = False
    cfg.telemetry.gpu_metrics = False
    cfg.traces.enabled = False
    cfg.memory.enabled = False
    cfg.memory.backend = "local"
    cfg.memory.facts_path = str(tmp_path / "facts.jsonl")
    cfg.skills.enabled = False
    cfg.history.db_path = str(tmp_path / "history.db")
    cfg.security.enforce_tool_confirmation = False
    # See ``_build_app`` in test_phase6_research_workflow.py: the output PII
    # scanner rewrites an IP literal inside the model's tool-call JSON.
    cfg.security.pii_scanner = False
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
def _clean_ledger():
    from openjarvis.core.execution import LEDGER
    from openjarvis.core.history import detach_history_store

    LEDGER.clear()
    detach_history_store()
    yield
    detach_history_store()
    LEDGER.clear()


def test_cli_ask_reports_verified_research_and_measured_latency(
    monkeypatch, tmp_path, _isolated_config
):
    # A completed, verified, project-scoped run is the only case allowed to
    # write a memory episode. Asserting the file proves the write happened
    # rather than trusting a flag in the response.
    _isolated_config.memory.enabled = True
    _register_agents()
    _register_tools()
    with _source_server() as (url, source_state):
        # The source is loopback, blocked by the real guard on purpose.
        monkeypatch.setattr(
            "openjarvis.tools.http_request.check_ssrf", lambda _url: None
        )
        engine = _script(url)
        monkeypatch.setattr(
            _ask_mod, "resolve_engine", lambda *a, **kw: ("mock", engine)
        )
        monkeypatch.setattr(_ask_mod, "discover_engines", lambda c: [("mock", engine)])
        monkeypatch.setattr(
            _ask_mod, "discover_models", lambda e: {"mock": [_MODEL]}
        )

        result = CliRunner().invoke(
            cli,
            [
                "ask",
                "--json",
                "--tools",
                "http_request",
                "--model",
                _MODEL,
                "--project",
                "phase6",
                _QUESTION,
            ],
        )

    assert result.exit_code == 0, result.output + result.stderr
    payload = json.loads(result.stdout)
    orch = payload["orchestration"]

    assert orch["ok"] is True, orch["needs_attention"]
    assert orch["project"] == "phase6"
    assert orch["tool_evidence"] == "verified"
    assert orch["receipts_summary"]["verification"] == {"verified": 1}
    assert orch["research_quality"]["sources_verified"] >= 1
    assert orch["research_quality"]["sources_used"] >= 1

    # The interface reports measured latency, not a placeholder.
    timings = orch["timings"]
    assert set(timings) == {"plan_ms", "steps_ms", "synthesis_ms", "total_ms"}
    assert all(isinstance(value, float) and value >= 0 for value in timings.values())
    assert timings["total_ms"] > 0
    assert [step["duration_ms"] for step in orch["steps"]] and all(
        step["duration_ms"] >= 0 for step in orch["steps"]
    )
    # Each fetch is real: one read plus one re-fetch to prove reproducibility.
    assert source_state["hits"] >= 2

    # The same run also filed one memory episode under the project. Research,
    # project scope and receipts are joined here; the episode is the durable
    # trace that the task completed.
    facts_path = _isolated_config.memory.facts_path
    facts = Path(facts_path).read_text(encoding="utf-8") if Path(facts_path).exists() else ""
    assert "Completed task" in facts
    assert "phase6" in facts
    assert "reactor output" in facts.lower()


def test_cli_ask_exits_nonzero_when_the_receipt_cannot_be_verified(
    monkeypatch, tmp_path
):
    """A changed page must not be sold as verified work, even at the CLI."""
    _register_agents()
    _register_tools()
    with _source_server() as (url, _source_state):
        monkeypatch.setattr(
            "openjarvis.tools.http_request.check_ssrf", lambda _url: None
        )
        engine = _script(url)
        monkeypatch.setattr(
            _ask_mod, "resolve_engine", lambda *a, **kw: ("mock", engine)
        )
        monkeypatch.setattr(_ask_mod, "discover_engines", lambda c: [("mock", engine)])
        monkeypatch.setattr(
            _ask_mod, "discover_models", lambda e: {"mock": [_MODEL]}
        )

        # First read succeeds; every later fetch returns different bytes.
        import openjarvis.tools.http_request as http_module

        real_execute = http_module.HttpRequestTool.execute
        calls = {"n": 0}

        def flaky_execute(self, **params):
            calls["n"] += 1
            result = real_execute(self, **params)
            if calls["n"] > 1 and result.success:
                from openjarvis.core.types import ToolResult

                return ToolResult(
                    tool_name="http_request",
                    content=result.content + " changed",
                    success=True,
                    metadata=dict(result.metadata),
                )
            return result

        monkeypatch.setattr(http_module.HttpRequestTool, "execute", flaky_execute)

        result = CliRunner().invoke(
            cli,
            [
                "ask",
                "--json",
                "--tools",
                "http_request",
                "--model",
                _MODEL,
                _QUESTION,
            ],
        )

    assert result.exit_code != 0
    payload = json.loads(result.stdout)
    orch = payload["orchestration"]
    assert orch["ok"] is False
    failed = [
        receipt
        for receipt in orch["receipts"]
        if receipt["verification_status"] == "verification_failed"
    ]
    assert failed
    assert all(
        receipt["evidence"] == {"content_read_back_matched": False}
        for receipt in failed
    )
    assert not any(
        receipt["verification_status"] == "verified" for receipt in orch["receipts"]
    )
