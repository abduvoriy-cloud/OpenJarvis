"""OJ-P35 isolated probe: direct HTTP chat + CLI ask resource admission."""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

from click.testing import CliRunner

from openjarvis.agents._stubs import AgentResult
from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.intelligence.model_health import reset_default_registry
from openjarvis.server.app import create_app
from openjarvis.system.resource_manager import ResourceManager, ResourcePolicy

try:
    from fastapi.testclient import TestClient
except Exception as exc:  # pragma: no cover
    print(json.dumps({"ok": False, "error": f"fastapi missing: {exc}"}))
    sys.exit(1)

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


class FakeEngine:
    engine_id = "mock"

    def __init__(self, content: str = "probe reply"):
        self.content = content
        self.calls: list[str] = []
        self.stream_calls = 0

    def health(self) -> bool:
        return True

    def list_models(self) -> list[str]:
        return ["test-model"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.calls.append(model)
        return {
            "content": self.content,
            "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
            "model": model,
            "finish_reason": "stop",
        }

    async def stream(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.stream_calls += 1
        for token in ("probe ", "stream"):
            yield token


class FakeAgent:
    def __init__(self):
        self._model = "test-model"
        self._explicit_model = False
        self._tools = [object()]
        self.calls: list[str] = []

    def run(self, input_text, context=None, **kw):
        self.calls.append(input_text)
        return AgentResult(content="probe agent", turns=1)


def _config() -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False
    return cfg


def _client(engine, *, agent=None, manager=None) -> TestClient:
    app = create_app(engine, "test-model", agent=agent, config=_config())
    app.state.resource_manager = manager
    return TestClient(app)


def _post(client):
    return client.post(
        "/v1/chat/completions",
        json={
            "model": "test-model",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )


def _cli_env(tmp: str):
    os.environ["OPENJARVIS_HOME"] = tmp
    reset_default_registry(remove_snapshots=True)
    cfg = _config()
    cfg.telemetry.db_path = str(Path(tmp) / "telemetry.db")
    cfg.agent.default_agent = ""
    return cfg


def _cli_engine(cfg):
    engine = mock.MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.generate.return_value = {
        "content": "pong",
        "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
        "model": "test-model",
        "finish_reason": "stop",
    }
    engine.list_models.return_value = ["test-model"]
    return engine


def _run_cli(manager, args):
    tmp = tempfile.mkdtemp(prefix="ojp35_cli_")
    cfg = _cli_env(tmp)
    engine = _cli_engine(cfg)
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
    ):
        result = CliRunner().invoke(cli, args)
    return result, engine


def scenario(name, fn):
    try:
        out = fn()
        out.setdefault("name", name)
        return out
    except Exception as exc:  # noqa: BLE001
        return {"name": name, "ok": False, "error": f"{type(exc).__name__}: {exc}"}


def s_http_direct_low_memory():
    engine = FakeEngine()
    mgr = _static_manager(100.0)
    resp = _post(_client(engine, manager=mgr))
    body = resp.json()
    return {
        "ok": resp.status_code == 503
        and "Resource temporarily unavailable" in str(body.get("detail", ""))
        and engine.calls == []
        and _active(mgr) == 0,
        "status_code": resp.status_code,
        "detail_prefix": str(body.get("detail", ""))[:60],
        "engine_calls": len(engine.calls),
        "active_slots": _active(mgr),
    }


def s_http_agent_low_memory():
    engine = FakeEngine()
    agent = FakeAgent()
    mgr = _static_manager(100.0)
    resp = _post(_client(engine, agent=agent, manager=mgr))
    return {
        "ok": resp.status_code == 503 and agent.calls == [] and _active(mgr) == 0,
        "status_code": resp.status_code,
        "agent_calls": len(agent.calls),
        "active_slots": _active(mgr),
    }


def s_http_recovery():
    state = {"available": 100.0}
    mgr = _manager(lambda: _memory(state["available"]))
    engine = FakeEngine(content="recovered")
    client = _client(engine, manager=mgr)
    first = _post(client)
    first_active = _active(mgr)
    state["available"] = 4096.0
    second = _post(client)
    return {
        "ok": first.status_code == 503
        and first_active == 0
        and second.status_code == 200
        and second.json()["choices"][0]["message"]["content"] == "recovered"
        and len(engine.calls) == 1
        and _active(mgr) == 0,
        "first_status": first.status_code,
        "first_active_slots": first_active,
        "second_status": second.status_code,
        "engine_calls": len(engine.calls),
        "final_active_slots": _active(mgr),
    }


def s_http_streaming_success():
    engine = FakeEngine()
    mgr = _static_manager(4096.0)
    client = _client(engine, manager=mgr)
    resp = _post_stream(client)
    return {
        "ok": resp.status_code == 200
        and "probe " in resp.text
        and "data: [DONE]" in resp.text
        and engine.stream_calls == 1
        and _active(mgr) == 0,
        "status_code": resp.status_code,
        "stream_calls": engine.stream_calls,
        "active_slots": _active(mgr),
    }


def _post_stream(client):
    return client.post(
        "/v1/chat/completions",
        json={
            "model": "test-model",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": True,
        },
    )


def s_cli_direct_refusal():
    mgr = _static_manager(100.0)
    result, engine = _run_cli(mgr, ["ask", "--agent", "", "Hello"])
    out = result.output
    return {
        "ok": result.exit_code == 1
        and "Resource error:" in out
        and "is not reachable" not in out
        and engine.generate.call_count == 0
        and _active(mgr) == 0,
        "exit_code": result.exit_code,
        "resource_error_visible": "Resource error:" in out,
        "misleading_engine_hint": "is not reachable" in out,
        "engine_calls": engine.generate.call_count,
        "active_slots": _active(mgr),
    }


def s_cli_agent_refusal():
    mgr = _static_manager(100.0)
    calls = []
    tmp = tempfile.mkdtemp(prefix="ojp35_cli_")
    cfg = _cli_env(tmp)
    engine = _cli_engine(cfg)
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
            _ask_mod, "_resolve_ask_resource_manager", lambda: mgr
        ),
        mock.patch.object(
            _ask_mod,
            "_run_agent",
            lambda *a, **kw: calls.append(a) or AgentResult(content="x", turns=1),
        ),
    ):
        result = CliRunner().invoke(
            cli, ["ask", "--agent", "simple", "Hello"]
        )
    return {
        "ok": result.exit_code == 1
        and "Resource error:" in result.output
        and calls == []
        and _active(mgr) == 0,
        "exit_code": result.exit_code,
        "agent_calls": len(calls),
        "active_slots": _active(mgr),
    }


def s_cli_recovery():
    mgr = _static_manager(4096.0)
    result, engine = _run_cli(mgr, ["ask", "--agent", "", "Hello"])
    return {
        "ok": result.exit_code == 0
        and "pong" in result.output
        and engine.generate.call_count == 1
        and _active(mgr) == 0,
        "exit_code": result.exit_code,
        "engine_calls": engine.generate.call_count,
        "active_slots": _active(mgr),
    }


def main() -> int:
    scenarios = [
        ("http_direct_low_memory", s_http_direct_low_memory),
        ("http_agent_low_memory", s_http_agent_low_memory),
        ("http_recovery", s_http_recovery),
        ("http_streaming_success", s_http_streaming_success),
        ("cli_direct_refusal", s_cli_direct_refusal),
        ("cli_agent_refusal", s_cli_agent_refusal),
        ("cli_recovery_success", s_cli_recovery),
    ]
    results = [scenario(name, fn) for name, fn in scenarios]
    payload = {
        "mission": "OJ-P35",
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
