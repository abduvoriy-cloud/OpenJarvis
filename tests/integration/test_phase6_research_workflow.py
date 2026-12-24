"""Phase 6: one real workflow that joins research, project scope and receipts.

The layers under test are the shipped ones: uvicorn serves the real FastAPI app,
``JarvisAgent`` plans through the real ``OrchestrationCoordinator``, and the
shipped ``http_request`` tool fetches a real page over a real loopback socket.
Only the inference engine is scripted - a local 2B model cannot be relied on to
emit one exact ReAct action, and these tests claim the execution path, not the
model's prose.

The source is a loopback HTTP server, so the SSRF guard is relaxed for this
module only. Every other check (redirect re-validation, the 1 MB cap, digest
comparison) still runs.
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Iterator, List, Sequence

import httpx
import pytest

from openjarvis.core.config import load_config
from openjarvis.core.registry import AgentRegistry, ToolRegistry
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities

_MODEL = "qwen3.5:2b"
_QUESTION = "What is the reactor output at the test site?"
_BODY = (
    "<html><head><title>Test site reactor report</title></head><body>"
    "<h1>Reactor report</h1>"
    "<p>The reactor output at the test site is 42 megawatts.</p>"
    "</body></html>"
)


class ScriptedEngine:
    engine_id = "ollama"

    def __init__(self, contents: Sequence[str]) -> None:
        self.contents: List[str] = list(contents)
        self.calls = 0

    def list_models(self) -> List[str]:
        return [_MODEL]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.calls += 1
        content = self.contents.pop(0) if self.contents else "ok"
        return {
            "content": content,
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }


class _SourceHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler contract
        self.server.state["hits"] += 1  # type: ignore[attr-defined]
        bodies = self.server.bodies  # type: ignore[attr-defined]
        body = bodies[min(self.server.state["hits"] - 1, len(bodies) - 1)]  # type: ignore[attr-defined]
        payload = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):  # keep pytest output clean
        return


@contextmanager
def _source_server(*bodies: str) -> Iterator[tuple[str, dict]]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SourceHandler)
    server.bodies = list(bodies)  # type: ignore[attr-defined]
    server.state = {"hits": 0}  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        # The PII scanner is off in this module's config (see ``_build_app``):
        # it would otherwise redact an IP literal inside the model's tool-call
        # JSON before the tool ran, corrupting the URL. That is a separate,
        # registered defect; here the loopback address is the point.
        yield f"http://127.0.0.1:{port}/report", server.state  # type: ignore[attr-defined]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


@contextmanager
def _live_server(app) -> Iterator[str]:
    import uvicorn

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", lifespan="on")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="phase6-uvicorn", daemon=True)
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


def _register_agents() -> None:
    from openjarvis.agents.native_react import NativeReActAgent

    if not AgentRegistry.contains("native_react"):
        AgentRegistry.register("native_react")(NativeReActAgent)


def _register_tools() -> list:
    from openjarvis.tools.http_request import HttpRequestTool

    if not ToolRegistry.contains("http_request"):
        ToolRegistry.register("http_request")(HttpRequestTool)
    return [HttpRequestTool()]


def _build_app(engine, tools, *, tmp_path):
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.server.app import create_app

    cfg = load_config()
    cfg.history.db_path = str(tmp_path / "history.db")
    cfg.traces.db_path = str(tmp_path / "traces.db")
    # The output PII scanner would rewrite the loopback IP inside the scripted
    # model's tool-call JSON, mangling the URL before the tool sees it. That
    # interaction is a registered defect; this module tests fetching, so the
    # scanner is switched off rather than the guard being weakened.
    cfg.security.pii_scanner = False
    agent = JarvisAgent(engine, _MODEL, tools=tools, config=cfg)
    app = create_app(engine, _MODEL, agent=agent, agent_name="jarvis", config=cfg)
    return app, cfg


def _plan(*steps: dict) -> str:
    return json.dumps({"steps": list(steps)})


def _step(goal: str, *, depends_on: Any = ()) -> dict:
    return {
        "goal": goal,
        "agent": "native_react",
        "kind": "research",
        "depends_on": list(depends_on),
    }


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


@pytest.fixture(autouse=True)
def _fixed_routing(monkeypatch):
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(
                model_id=_MODEL,
                engine_key="ollama",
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


def _script(url: str) -> ScriptedEngine:
    return ScriptedEngine(
        [
            _plan(
                _step(f"Fetch {url} and report the reactor output."),
                _step("Summarise the reactor output.", depends_on=(1,)),
            ),
            _react("http_request", {"url": url}),
            _answer(f"The reactor output at the test site is 42 megawatts. Source: {url}"),
            _answer("The test site reactor output is 42 megawatts."),
            f"The reactor output at the test site is 42 megawatts ({url}).",
        ]
    )


def test_one_workflow_joins_research_project_scope_and_receipts(tmp_path, monkeypatch):
    _register_agents()
    tools = _register_tools()
    with _source_server(_BODY) as (url, source_state):
        # The source is loopback, which the real guard blocks by design. Relax
        # only the guard; the tool, redirect handling and verifier stay real.
        monkeypatch.setattr(
            "openjarvis.tools.http_request.check_ssrf", lambda _url: None
        )
        engine = _script(url)
        app, _cfg = _build_app(engine, tools, tmp_path=tmp_path)
        with _live_server(app) as base_url:
            response = httpx.post(
                f"{base_url}/v1/chat/completions",
                json={
                    "model": _MODEL,
                    "messages": [{"role": "user", "content": _QUESTION}],
                    "project": "phase6",
                },
                timeout=120,
            )

    assert response.status_code == 200, response.text
    body = response.json()
    orch = body["orchestration"]

    assert orch["ok"] is True, orch["needs_attention"]
    assert orch["project"] == "phase6"
    assert orch["plan"]["steps"]
    assert len(orch["steps"]) == 2
    assert orch["tool_evidence"] == "verified", orch["tool_evidence"]
    assert 42 in [int(value) for value in _numbers(body["choices"][0]["message"]["content"])]

    summary = orch["receipts_summary"]
    assert summary["execution"] == {"succeeded": 1}
    assert summary["verification"] == {"verified": 1}
    receipt = orch["receipts"][0]
    assert receipt["parent_task_id"] == orch["task_id"]
    assert receipt["project"] == "phase6"
    assert receipt["verification_status"] == "verified"
    assert receipt["evidence"] == {"content_read_back_matched": True}

    quality = orch["research_quality"]
    assert quality["sources_verified"] >= 1
    assert quality["sources_used"] >= 1
    assert quality["claims"]
    # The page was fetched twice: once to read it and once to prove the bytes
    # were reproducible.
    assert source_state["hits"] >= 2


def test_a_changed_page_is_not_claimed_as_verified_research(tmp_path, monkeypatch):
    """Two fetches disagree, so the receipt must say verification failed."""
    _register_agents()
    tools = _register_tools()
    with _source_server(
        *(_BODY.replace("42", str(42 + i)) for i in range(12))
    ) as (url, _source_state):
        monkeypatch.setattr(
            "openjarvis.tools.http_request.check_ssrf", lambda _url: None
        )
        engine = _script(url)
        app, _cfg = _build_app(engine, tools, tmp_path=tmp_path)
        with _live_server(app) as base_url:
            response = httpx.post(
                f"{base_url}/v1/chat/completions",
                json={
                    "model": _MODEL,
                    "messages": [{"role": "user", "content": _QUESTION}],
                },
                timeout=120,
            )

    assert response.status_code == 200, response.text
    orch = response.json()["orchestration"]
    assert orch["ok"] is False
    assert orch["tool_evidence"] == "failed"
    failed = [
        receipt
        for receipt in orch["receipts"]
        if receipt["verification_status"] == "verification_failed"
    ]
    assert failed, "every mismatched fetch must leave a failed receipt"
    assert all(
        receipt["evidence"] == {"content_read_back_matched": False}
        for receipt in failed
    )
    assert not any(
        receipt["verification_status"] == "verified" for receipt in orch["receipts"]
    )


def _numbers(text: str) -> List[str]:
    out = []
    for token in text.replace(".", " ").replace(",", " ").split():
        if token.isdigit():
            out.append(token)
    return out
