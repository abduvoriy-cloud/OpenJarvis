"""OJ-P36 isolated probe: WebSocket chat, research SSE, CLI --research admission."""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from click.testing import CliRunner
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.intelligence.model_health import reset_default_registry
from openjarvis.server import api_routes as api_routes_mod
from openjarvis.server import research_router
from openjarvis.system import resource_manager as rm_mod
from openjarvis.system.resource_manager import ResourceManager, ResourcePolicy

_ask_mod = importlib.import_module("openjarvis.cli.ask")


def _memory(available_mb: float) -> dict:
    return {
        "total_mb": 16000.0,
        "available_mb": available_mb,
        "used_mb": 16000.0 - available_mb,
        "percent": round((16000.0 - available_mb) / 16000.0 * 100.0, 1),
    }


def _manager(probe, *, max_parallel: int = 2) -> ResourceManager:
    return ResourceManager(
        ResourcePolicy(
            max_parallel=max_parallel,
            min_free_ram_mb=1024,
            target_free_ram_mb=2048,
        ),
        cpu_probe=lambda: {"percent": 5.0, "count": 4},
        memory_probe=probe,
        vram_probe=lambda: {
            "total_mb": 4096.0,
            "used_mb": 512.0,
            "free_mb": 3584.0,
            "source": "test",
        },
        snapshot_ttl_s=0.0,
    )


def _static_manager(available_mb: float) -> ResourceManager:
    return _manager(lambda: _memory(available_mb))


def _active(mgr: ResourceManager) -> int:
    return mgr.snapshot()["concurrency"]["active"]


class ProbeEngine:
    engine_id = "mock"

    def __init__(self, manager: ResourceManager):
        self.manager = manager
        self.stream_calls = 0
        self.generate_calls = 0
        self.active_during: list[int] = []

    async def stream(self, messages, *, model="test-model", **kw):
        self.stream_calls += 1
        self.active_during.append(_active(self.manager))
        for token in ("ws ", "ok"):
            yield token

    def generate(self, messages, *, model="test-model", **kw):
        self.generate_calls += 1
        self.active_during.append(_active(self.manager))
        return {
            "content": "generated reply",
            "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
            "model": model,
            "finish_reason": "stop",
        }


class ProbeGenerateOnlyEngine:
    engine_id = "mock-generate"

    def __init__(self, manager: ResourceManager):
        self.manager = manager
        self.generate_calls = 0
        self.active_during: list[int] = []

    def generate(self, messages, *, model="test-model", **kw):
        self.generate_calls += 1
        self.active_during.append(_active(self.manager))
        return {
            "content": "generated reply",
            "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
            "model": model,
            "finish_reason": "stop",
        }


def _ws_app(engine, manager) -> TestClient:
    from openjarvis.server.api_routes import include_all_routes

    app = FastAPI()
    app.state.engine = engine
    app.state.model = "test-model"
    app.state.resource_manager = manager
    include_all_routes(app)
    return TestClient(app)


def _send_ws(ws, message: str = "Hi"):
    ws.send_text(json.dumps({"message": message, "model": "test-model"}))
    frames = []
    while True:
        data = ws.receive_json()
        frames.append(data)
        if data.get("type") in ("done", "error"):
            return data, frames


def _research_app(manager) -> TestClient:
    app = FastAPI()
    app.include_router(research_router.router)
    app.state.engine = SimpleNamespace(can_serve=lambda model: True, engine_id="mock")
    app.state.engine_name = "mock"
    app.state.model = "test-model"
    app.state.resource_manager = manager
    return TestClient(app)


def _research_stream(manager: ResourceManager, observed: dict):
    async def fake_stream(query, **kwargs):
        observed["started"] = True
        observed["active_during"] = _active(manager)
        yield 'data: {"type":"done","usage":{}}\n\n'

    return fake_stream


def _cli_engine():
    engine = mock.MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    return engine


def _run_cli_research(manager: ResourceManager, fake_research):
    tmp = tempfile.mkdtemp(prefix="ojp36_cli_")
    os.environ["OPENJARVIS_HOME"] = tmp
    reset_default_registry(remove_snapshots=True)
    cfg = JarvisConfig()
    cfg.telemetry.db_path = str(Path(tmp) / "telemetry.db")
    cfg.traces.enabled = False
    cfg.analytics.enabled = False
    cfg.security.enabled = False
    cfg.agent.default_agent = ""
    engine = _cli_engine()
    with (
        mock.patch.object(_ask_mod, "load_config", lambda: cfg),
        mock.patch.object(_ask_mod, "register_builtin_models", lambda: None),
        mock.patch.object(
            _ask_mod, "merge_discovered_models", lambda *a, **kw: None
        ),
        mock.patch.object(
            _ask_mod, "resolve_engine", lambda *a, **kw: ("mock", engine)
        ),
        mock.patch.object(
            _ask_mod, "discover_engines", lambda c: [("mock", engine)]
        ),
        mock.patch.object(
            _ask_mod, "discover_models", lambda e: {"mock": ["test-model"]}
        ),
        mock.patch.object(
            _ask_mod, "_resolve_ask_resource_manager", lambda: manager
        ),
        mock.patch.object(_ask_mod, "_run_research", fake_research),
    ):
        result = CliRunner().invoke(cli, ["ask", "--research", "Hello"])
    return result


def scenario(name, fn):
    try:
        out = fn()
        out.setdefault("name", name)
        return out
    except Exception as exc:  # noqa: BLE001
        return {"name": name, "ok": False, "error": f"{type(exc).__name__}: {exc}"}


def s_ws_stream_refusal():
    mgr = _static_manager(100.0)
    engine = ProbeEngine(mgr)
    with _ws_app(engine, mgr).websocket_connect("/v1/chat/stream") as ws:
        data, _ = _send_ws(ws)
    return {
        "ok": data["type"] == "error"
        and "Resource temporarily unavailable" in data["detail"]
        and engine.stream_calls == 0
        and _active(mgr) == 0,
        "frame_type": data["type"],
        "stream_calls": engine.stream_calls,
        "active_slots": _active(mgr),
    }


def s_ws_recovery():
    state = {"available": 100.0}
    mgr = _manager(lambda: _memory(state["available"]))
    engine = ProbeEngine(mgr)
    with _ws_app(engine, mgr).websocket_connect("/v1/chat/stream") as ws:
        first, _ = _send_ws(ws, "first")
        state["available"] = 4096.0
        second, _ = _send_ws(ws, "second")
    return {
        "ok": first["type"] == "error"
        and second["type"] == "done"
        and second["content"] == "ws ok"
        and engine.stream_calls == 1
        and engine.active_during == [1]
        and _active(mgr) == 0,
        "first_type": first["type"],
        "second_type": second["type"],
        "stream_calls": engine.stream_calls,
        "active_during": engine.active_during,
        "final_active_slots": _active(mgr),
    }


def s_ws_generate_success():
    mgr = _static_manager(4096.0)
    engine = ProbeGenerateOnlyEngine(mgr)
    with _ws_app(engine, mgr).websocket_connect("/v1/chat/stream") as ws:
        data, _ = _send_ws(ws)
    return {
        "ok": data["type"] == "done"
        and data["content"] == "generated reply"
        and engine.generate_calls == 1
        and engine.active_during == [1]
        and _active(mgr) == 0,
        "frame_type": data["type"],
        "generate_calls": engine.generate_calls,
        "active_during": engine.active_during,
        "final_active_slots": _active(mgr),
    }


def s_ws_redacted_refusal():
    class SecretManager:
        def admit(self, *, timeout=None):
            raise rm_mod.ResourceExhausted("api_key=sk-secret-should-not-leak")

    engine = ProbeEngine(_static_manager(4096.0))
    with _ws_app(engine, SecretManager()).websocket_connect(
        "/v1/chat/stream"
    ) as ws:
        data, _ = _send_ws(ws)
    raw = json.dumps(data)
    return {
        "ok": data["type"] == "error"
        and "Resource temporarily unavailable" in data["detail"]
        and "[REDACTED]" in data["detail"]
        and "sk-secret-should-not-leak" not in raw
        and engine.stream_calls == 0,
        "frame_type": data["type"],
        "redacted": "[REDACTED]" in data["detail"],
        "secret_leaked": "sk-secret-should-not-leak" in raw,
    }


def s_research_refusal():
    mgr = _static_manager(100.0)
    observed = {"started": False}
    with mock.patch.object(
        research_router,
        "_stream_research",
        _research_stream(mgr, observed),
    ):
        resp = _research_app(mgr).post("/api/research", json={"query": "q"})
    body = resp.json()
    return {
        "ok": resp.status_code == 503
        and "Resource temporarily unavailable" in str(body.get("detail", ""))
        and observed["started"] is False
        and _active(mgr) == 0,
        "status_code": resp.status_code,
        "stream_started": observed["started"],
        "active_slots": _active(mgr),
    }


def s_research_success():
    mgr = _static_manager(4096.0)
    observed = {"started": False}
    with mock.patch.object(
        research_router,
        "_stream_research",
        _research_stream(mgr, observed),
    ):
        resp = _research_app(mgr).post("/api/research", json={"query": "q"})
    return {
        "ok": resp.status_code == 200
        and 'data: {"type":"done","usage":{}}' in resp.text
        and observed.get("started") is True
        and observed.get("active_during") == 1
        and _active(mgr) == 0,
        "status_code": resp.status_code,
        "stream_started": observed.get("started"),
        "active_during": observed.get("active_during"),
        "final_active_slots": _active(mgr),
    }


def s_cli_research_refusal():
    mgr = _static_manager(100.0)
    calls: list[tuple] = []

    def fake_research(*args, **kwargs):
        calls.append(kwargs)

    result = _run_cli_research(mgr, fake_research)
    return {
        "ok": result.exit_code == 1
        and "Resource error:" in result.output
        and "System resources are busy." in result.output
        and "is not reachable" not in result.output
        and calls == []
        and _active(mgr) == 0,
        "exit_code": result.exit_code,
        "resource_error_visible": "Resource error:" in result.output,
        "research_calls": len(calls),
        "active_slots": _active(mgr),
    }


def s_cli_research_success():
    mgr = _static_manager(4096.0)
    observed: dict[str, object] = {}

    def fake_research(*args, **kwargs):
        observed["active_during"] = _active(mgr)
        observed["query"] = kwargs.get("query_text")

    result = _run_cli_research(mgr, fake_research)
    return {
        "ok": result.exit_code == 0
        and observed.get("active_during") == 1
        and observed.get("query") == "Hello"
        and _active(mgr) == 0,
        "exit_code": result.exit_code,
        "active_during": observed.get("active_during"),
        "final_active_slots": _active(mgr),
    }


def main() -> int:
    scenarios = [
        ("ws_stream_refusal", s_ws_stream_refusal),
        ("ws_recovery", s_ws_recovery),
        ("ws_generate_success", s_ws_generate_success),
        ("ws_redacted_refusal", s_ws_redacted_refusal),
        ("research_refusal", s_research_refusal),
        ("research_success", s_research_success),
        ("cli_research_refusal", s_cli_research_refusal),
        ("cli_research_success", s_cli_research_success),
    ]
    results = [scenario(name, fn) for name, fn in scenarios]
    payload = {
        "mission": "OJ-P36",
        "all_ok": all(item["ok"] for item in results),
        "scenarios": results,
    }
    out_path = sys.argv[1] if len(sys.argv) > 1 else None
    text = json.dumps(payload, indent=2)
    if out_path:
        Path(out_path).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if payload["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
