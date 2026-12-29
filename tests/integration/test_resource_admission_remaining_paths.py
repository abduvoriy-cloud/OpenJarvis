"""Resource admission on WebSocket chat, research SSE, and CLI `--research`."""

from __future__ import annotations

import importlib
import json
import time
from types import SimpleNamespace
from unittest import mock

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.intelligence.model_health import reset_default_registry
from openjarvis.server import api_routes as api_routes_mod
from openjarvis.server import research_router
from openjarvis.system import resource_manager as rm_mod
from openjarvis.system.resource_manager import ResourceManager, ResourcePolicy

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover
    HAS_FASTAPI = False

pytestmark = pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")

_ask_mod = importlib.import_module("openjarvis.cli.ask")


def _memory_payload(available_mb: float) -> dict:
    return {
        "total_mb": 16000.0,
        "available_mb": available_mb,
        "used_mb": 16000.0 - available_mb,
        "percent": round((16000.0 - available_mb) / 16000.0 * 100.0, 1),
    }


def _manager(*, max_parallel: int = 2, available_mb: float = 4096.0) -> ResourceManager:
    return _manager_with_probe(
        lambda: _memory_payload(available_mb), max_parallel=max_parallel
    )


def _manager_with_probe(probe, *, max_parallel: int = 2) -> ResourceManager:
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


def _active_slots(manager: ResourceManager) -> int:
    return manager.snapshot()["concurrency"]["active"]


def _wait_for_zero(manager: ResourceManager, timeout: float = 2.0) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _active_slots(manager) == 0:
            return 0
        time.sleep(0.01)
    return _active_slots(manager)


class SlotProbeStreamEngine:
    engine_id = "mock"

    def __init__(self, manager: ResourceManager):
        self.manager = manager
        self.stream_calls = 0
        self.active_during: list[int] = []

    async def stream(self, messages, *, model="test-model", **kwargs):
        self.stream_calls += 1
        self.active_during.append(_active_slots(self.manager))
        for token in ("ws ", "ok"):
            yield token


class GenerateOnlyEngine:
    engine_id = "mock-generate"

    def __init__(self, manager: ResourceManager):
        self.manager = manager
        self.generate_calls = 0
        self.active_during: list[int] = []

    def generate(self, messages, *, model="test-model", **kwargs):
        self.generate_calls += 1
        self.active_during.append(_active_slots(self.manager))
        return {
            "content": "generated reply",
            "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
            "model": model,
            "finish_reason": "stop",
        }


class FailingStreamEngine:
    engine_id = "mock-fail"

    def __init__(self):
        self.stream_calls = 0

    async def stream(self, messages, *, model="test-model", **kwargs):
        self.stream_calls += 1
        raise RuntimeError("Engine exploded")
        yield ""  # pragma: no cover - keeps this an async generator


def _ws_app(engine, manager):
    from openjarvis.server.api_routes import include_all_routes

    app = FastAPI()
    app.state.engine = engine
    app.state.model = "test-model"
    app.state.resource_manager = manager
    include_all_routes(app)
    return app


def _send_ws(ws, message: str = "Hi"):
    ws.send_text(json.dumps({"message": message, "model": "test-model"}))
    frames = []
    while True:
        data = ws.receive_json()
        frames.append(data)
        if data.get("type") in ("done", "error"):
            return data, frames


class TestWebSocketChatResourceAdmission:
    def test_low_memory_refuses_then_same_connection_recovers(self):
        state = {"available_mb": 100.0}
        manager = _manager_with_probe(lambda: _memory_payload(state["available_mb"]))
        engine = SlotProbeStreamEngine(manager)
        client = TestClient(_ws_app(engine, manager))

        with client.websocket_connect("/v1/chat/stream") as ws:
            refused, _ = _send_ws(ws, "first")
            assert refused["type"] == "error"
            assert "Resource temporarily unavailable" in refused["detail"]
            assert engine.stream_calls == 0
            assert _active_slots(manager) == 0

            state["available_mb"] = 4096.0
            done, frames = _send_ws(ws, "second")
            assert done["type"] == "done"
            assert done["content"] == "ws ok"
            assert [f["content"] for f in frames if f["type"] == "chunk"] == [
                "ws ",
                "ok",
            ]
            assert engine.stream_calls == 1
            assert engine.active_during == [1]
            assert _wait_for_zero(manager) == 0

    def test_generate_only_engine_holds_slot_during_call(self):
        manager = _manager()
        engine = GenerateOnlyEngine(manager)
        client = TestClient(_ws_app(engine, manager))

        with client.websocket_connect("/v1/chat/stream") as ws:
            done, frames = _send_ws(ws)
            assert done["type"] == "done"
            assert done["content"] == "generated reply"
            assert engine.generate_calls == 1
            assert engine.active_during == [1]
            assert any(f["type"] == "chunk" for f in frames)
        assert _wait_for_zero(manager) == 0

    def test_busy_timeout_refusal_preserves_connection(self, monkeypatch):
        manager = _manager(max_parallel=1)
        engine = SlotProbeStreamEngine(manager)
        client = TestClient(_ws_app(engine, manager))
        monkeypatch.setattr(api_routes_mod, "WS_CHAT_RESOURCE_TIMEOUT_S", 0.05)
        held = manager.admit()
        held.__enter__()
        try:
            with client.websocket_connect("/v1/chat/stream") as ws:
                refused, _ = _send_ws(ws)
                assert refused["type"] == "error"
                assert "Resource temporarily unavailable" in refused["detail"]
                assert engine.stream_calls == 0

                held.__exit__(None, None, None)
                done, _ = _send_ws(ws)
                assert done["type"] == "done"
                assert done["content"] == "ws ok"
                assert engine.stream_calls == 1
        finally:
            if _active_slots(manager):
                held.__exit__(None, None, None)
        assert _wait_for_zero(manager) == 0

    def test_refusal_detail_is_redacted(self):
        class SecretManager:
            def admit(self, *, timeout=None):
                raise rm_mod.ResourceExhausted("api_key=sk-secret-should-not-leak")

        engine = SlotProbeStreamEngine(_manager())
        client = TestClient(_ws_app(engine, SecretManager()))

        with client.websocket_connect("/v1/chat/stream") as ws:
            refused, _ = _send_ws(ws)
        assert refused["type"] == "error"
        assert "Resource temporarily unavailable" in refused["detail"]
        assert "sk-secret-should-not-leak" not in json.dumps(refused)
        assert "[REDACTED]" in refused["detail"]
        assert engine.stream_calls == 0

    def test_app_state_resource_manager_false_disables_admission(self, monkeypatch):
        low = _manager(available_mb=100.0)
        monkeypatch.setattr(rm_mod, "get_resource_manager", lambda: low)
        manager_for_engine = _manager()
        engine = SlotProbeStreamEngine(manager_for_engine)
        client = TestClient(_ws_app(engine, False))

        with client.websocket_connect("/v1/chat/stream") as ws:
            done, _ = _send_ws(ws)
        assert done["type"] == "done"
        assert done["content"] == "ws ok"
        assert engine.stream_calls == 1
        assert _active_slots(low) == 0

    def test_engine_error_still_sanitized_and_releases_slot(self):
        manager = _manager()
        engine = FailingStreamEngine()
        client = TestClient(_ws_app(engine, manager))

        with client.websocket_connect("/v1/chat/stream") as ws:
            error, _ = _send_ws(ws)
        assert error["type"] == "error"
        assert error["detail"] == "Internal server error."
        assert "Engine exploded" not in json.dumps(error)
        assert engine.stream_calls == 1
        assert _wait_for_zero(manager) == 0


def _research_app(manager):
    app = FastAPI()
    app.include_router(research_router.router)
    app.state.engine = SimpleNamespace(can_serve=lambda model: True, engine_id="mock")
    app.state.engine_name = "mock"
    app.state.model = "test-model"
    app.state.resource_manager = manager
    return app


def _fake_research_stream(manager, observed: dict):
    async def fake_stream(query, **kwargs):
        observed["started"] = True
        observed["active_during"] = _active_slots(manager)
        observed["query"] = query
        yield 'data: {"type":"done","usage":{}}\n\n'

    return fake_stream


class TestResearchRouteResourceAdmission:
    def test_low_memory_refuses_before_stream_starts(self, monkeypatch):
        manager = _manager(available_mb=100.0)
        observed = {"started": False}
        monkeypatch.setattr(
            research_router,
            "_stream_research",
            _fake_research_stream(manager, observed),
        )
        client = TestClient(_research_app(manager))

        resp = client.post("/api/research", json={"query": "find notes"})

        assert resp.status_code == 503
        assert "Resource temporarily unavailable" in resp.json()["detail"]
        assert observed["started"] is False
        assert _active_slots(manager) == 0

    def test_success_holds_slot_for_stream_and_releases(self, monkeypatch):
        manager = _manager()
        observed = {"started": False}
        monkeypatch.setattr(
            research_router,
            "_stream_research",
            _fake_research_stream(manager, observed),
        )
        client = TestClient(_research_app(manager))

        resp = client.post("/api/research", json={"query": "find notes"})

        assert resp.status_code == 200, resp.text
        assert 'data: {"type":"done","usage":{}}' in resp.text
        assert observed["started"] is True
        assert observed["active_during"] == 1
        assert observed["query"] == "find notes"
        assert _active_slots(manager) == 0

    def test_busy_timeout_refuses_without_starting_stream(self, monkeypatch):
        manager = _manager(max_parallel=1)
        observed = {"started": False}
        monkeypatch.setattr(
            research_router,
            "_stream_research",
            _fake_research_stream(manager, observed),
        )
        monkeypatch.setattr(research_router, "RESOURCE_ADMISSION_TIMEOUT_S", 0.05)
        held = manager.admit()
        held.__enter__()
        try:
            resp = TestClient(_research_app(manager)).post(
                "/api/research", json={"query": "q"}
            )
        finally:
            held.__exit__(None, None, None)

        assert resp.status_code == 503
        assert "Resource temporarily unavailable" in resp.json()["detail"]
        assert observed["started"] is False
        assert _active_slots(manager) == 0

    def test_refusal_detail_is_redacted(self, monkeypatch):
        class SecretManager:
            def admit(self, *, timeout=None):
                raise rm_mod.ResourceExhausted("api_key=sk-secret-should-not-leak")

        observed = {"started": False}
        monkeypatch.setattr(
            research_router,
            "_stream_research",
            _fake_research_stream(_manager(), observed),
        )

        resp = TestClient(_research_app(SecretManager())).post(
            "/api/research", json={"query": "q"}
        )

        assert resp.status_code == 503
        assert "sk-secret-should-not-leak" not in resp.text
        assert "[REDACTED]" in resp.json()["detail"]
        assert observed["started"] is False

    def test_app_state_resource_manager_false_disables_admission(self, monkeypatch):
        low = _manager(available_mb=100.0)
        monkeypatch.setattr(rm_mod, "get_resource_manager", lambda: low)
        observed = {"started": False}
        manager_for_stream = _manager()
        monkeypatch.setattr(
            research_router,
            "_stream_research",
            _fake_research_stream(manager_for_stream, observed),
        )

        resp = TestClient(_research_app(False)).post(
            "/api/research", json={"query": "q"}
        )

        assert resp.status_code == 200, resp.text
        assert observed["started"] is True
        assert _active_slots(low) == 0


@pytest.fixture(autouse=True)
def _clean_model_health():
    reset_default_registry(remove_snapshots=True)
    yield
    reset_default_registry(remove_snapshots=True)


def _setup_cli(monkeypatch, tmp_path, *, manager):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    cfg = JarvisConfig()
    cfg.telemetry.db_path = str(tmp_path / "telemetry.db")
    cfg.traces.enabled = False
    cfg.analytics.enabled = False
    cfg.security.enabled = False
    cfg.agent.default_agent = ""
    monkeypatch.setattr(_ask_mod, "load_config", lambda: cfg)
    monkeypatch.setattr(_ask_mod, "register_builtin_models", lambda: None)
    monkeypatch.setattr(_ask_mod, "merge_discovered_models", lambda *a, **kw: None)

    fake_engine = mock.MagicMock()
    fake_engine.engine_id = "mock"
    fake_engine.health.return_value = True
    fake_engine.generate.return_value = {
        "content": "pong",
        "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
        "model": "test-model",
        "finish_reason": "stop",
    }
    fake_engine.list_models.return_value = ["test-model"]
    monkeypatch.setattr(
        _ask_mod, "resolve_engine", lambda *a, **kw: ("mock", fake_engine)
    )
    monkeypatch.setattr(
        _ask_mod, "discover_engines", lambda c: [("mock", fake_engine)]
    )
    monkeypatch.setattr(
        _ask_mod, "discover_models", lambda e: {"mock": ["test-model"]}
    )
    monkeypatch.setattr(
        _ask_mod, "_resolve_ask_resource_manager", lambda: manager
    )
    return fake_engine


class TestCliResearchResourceAdmission:
    def test_research_low_memory_exits_1_without_running_research(
        self, monkeypatch, tmp_path
    ):
        manager = _manager(available_mb=100.0)
        _setup_cli(monkeypatch, tmp_path, manager=manager)
        calls: list[tuple] = []

        def fake_run_research(*args, **kwargs):
            calls.append(kwargs)

        monkeypatch.setattr(_ask_mod, "_run_research", fake_run_research)

        result = CliRunner().invoke(cli, ["ask", "--research", "Hello"])

        assert result.exit_code == 1, result.output
        assert "Resource error:" in result.output
        assert "System resources are busy." in result.output
        assert "is not reachable" not in result.output
        assert calls == []
        assert _active_slots(manager) == 0

    def test_research_success_holds_slot_and_releases(self, monkeypatch, tmp_path):
        manager = _manager()
        _setup_cli(monkeypatch, tmp_path, manager=manager)
        observed: dict[str, object] = {}

        def fake_run_research(*args, **kwargs):
            observed["active_during"] = _active_slots(manager)
            observed["query"] = kwargs.get("query_text")

        monkeypatch.setattr(_ask_mod, "_run_research", fake_run_research)

        result = CliRunner().invoke(cli, ["ask", "--research", "Hello"])

        assert result.exit_code == 0, result.output
        assert observed == {"active_during": 1, "query": "Hello"}
        assert _active_slots(manager) == 0

    def test_research_refusal_detail_is_redacted(self, monkeypatch, tmp_path):
        class SecretManager:
            def admit(self, *, timeout=None):
                raise rm_mod.ResourceExhausted("api_key=sk-secret-should-not-leak")

        _setup_cli(monkeypatch, tmp_path, manager=SecretManager())
        calls: list[tuple] = []
        monkeypatch.setattr(
            _ask_mod, "_run_research", lambda *a, **kw: calls.append(kw)
        )

        result = CliRunner().invoke(cli, ["ask", "--research", "Hello"])

        assert result.exit_code == 1, result.output
        assert "Resource error:" in result.output
        assert "sk-secret-should-not-leak" not in result.output
        assert "[REDACTED]" in result.output
        assert calls == []
