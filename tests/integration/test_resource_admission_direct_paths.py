"""Resource admission on direct HTTP chat and CLI `jarvis ask` paths."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from unittest import mock

import pytest
from click.testing import CliRunner

from openjarvis.agents._stubs import AgentResult
from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.intelligence.model_health import reset_default_registry
from openjarvis.server import routes as routes_mod
from openjarvis.system import resource_manager as rm_mod
from openjarvis.system.resource_manager import ResourceManager, ResourcePolicy

try:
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


class FakeEngine:
    engine_id = "mock"

    def __init__(self, content: str = "Hello from engine"):
        self.content = content
        self.generate_calls: list[str] = []
        self.stream_calls = 0

    def health(self) -> bool:
        return True

    def list_models(self) -> list[str]:
        return ["test-model"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        self.generate_calls.append(model)
        return {
            "content": self.content,
            "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
            "model": model,
            "finish_reason": "stop",
        }

    async def stream(
        self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs
    ):
        self.stream_calls += 1
        for token in ("Hello", " world"):
            yield token

    async def stream_full(
        self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs
    ):
        self.stream_calls += 1
        yield SimpleNamespace(
            content="Tool streamed reply", tool_calls=None, finish_reason="stop"
        )


class FakeAgent:
    def __init__(self, content: str = "Hello from agent"):
        self.content = content
        self._model = "test-model"
        self._explicit_model = False
        self._tools = [object()]
        self.calls: list[str] = []

    def run(self, input_text, context=None, **kwargs):
        self.calls.append(input_text)
        return AgentResult(content=self.content, turns=1)


def _test_config() -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False
    return cfg


def _make_app(engine, *, agent=None, manager=None):
    from openjarvis.server.app import create_app

    app = create_app(engine, "test-model", agent=agent, config=_test_config())
    if manager is not None:
        app.state.resource_manager = manager
    return app


def _post_chat(client, **extra):
    body = {
        "model": "test-model",
        "messages": [{"role": "user", "content": "hello"}],
    }
    body.update(extra)
    return client.post("/v1/chat/completions", json=body)


class TestHttpChatResourceAdmission:
    def test_non_streaming_direct_low_memory_returns_503_without_engine_call(self):
        engine = FakeEngine()
        manager = _manager(available_mb=100.0)
        client = TestClient(_make_app(engine, manager=manager))

        resp = _post_chat(client)

        assert resp.status_code == 503
        assert "Resource temporarily unavailable" in resp.json()["detail"]
        assert engine.generate_calls == []
        assert _active_slots(manager) == 0

    def test_non_streaming_agent_low_memory_returns_503_without_agent_call(self):
        engine = FakeEngine()
        agent = FakeAgent()
        manager = _manager(available_mb=100.0)
        client = TestClient(_make_app(engine, agent=agent, manager=manager))

        resp = _post_chat(client)

        assert resp.status_code == 503
        assert "Resource temporarily unavailable" in resp.json()["detail"]
        assert agent.calls == []
        assert _active_slots(manager) == 0

    def test_non_streaming_admission_recovers_and_releases_slot(self):
        state = {"available_mb": 100.0}
        manager = _manager_with_probe(
            lambda: _memory_payload(state["available_mb"])
        )
        engine = FakeEngine(content="recovered")
        client = TestClient(_make_app(engine, manager=manager))

        refused = _post_chat(client)
        assert refused.status_code == 503
        assert engine.generate_calls == []
        assert _active_slots(manager) == 0

        state["available_mb"] = 4096.0
        ok = _post_chat(client)
        assert ok.status_code == 200, ok.text
        assert ok.json()["choices"][0]["message"]["content"] == "recovered"
        assert engine.generate_calls == ["test-model"]
        assert _active_slots(manager) == 0

    def test_non_streaming_busy_timeout_returns_503(self, monkeypatch):
        manager = _manager(max_parallel=1)
        engine = FakeEngine()
        client = TestClient(_make_app(engine, manager=manager))
        monkeypatch.setattr(routes_mod, "_CHAT_RESOURCE_TIMEOUT_S", 0.05)

        held = manager.admit()
        held.__enter__()
        try:
            resp = _post_chat(client)
        finally:
            held.__exit__(None, None, None)

        assert resp.status_code == 503
        assert "Resource temporarily unavailable" in resp.json()["detail"]
        assert engine.generate_calls == []
        assert _active_slots(manager) == 0

    def test_streaming_direct_low_memory_returns_503_without_streaming(self):
        engine = FakeEngine()
        manager = _manager(available_mb=100.0)
        client = TestClient(_make_app(engine, manager=manager))

        resp = _post_chat(client, stream=True)

        assert resp.status_code == 503
        assert "Resource temporarily unavailable" in resp.json()["detail"]
        assert engine.stream_calls == 0
        assert _active_slots(manager) == 0

    def test_streaming_direct_success_releases_slot_after_completion(self):
        engine = FakeEngine()
        manager = _manager()
        client = TestClient(_make_app(engine, manager=manager))

        resp = _post_chat(client, stream=True)

        assert resp.status_code == 200
        assert "Hello" in resp.text
        assert "data: [DONE]" in resp.text
        assert engine.stream_calls == 1
        assert _active_slots(manager) == 0

    def test_streaming_tools_refused_on_low_memory_and_admitted_when_healthy(self):
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "lookup",
                    "description": "Lookup a value",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]
        engine = FakeEngine()
        low = _manager(available_mb=100.0)
        client = TestClient(_make_app(engine, manager=low))
        refused = _post_chat(client, stream=True, tools=tools)
        assert refused.status_code == 503
        assert engine.stream_calls == 0
        assert _active_slots(low) == 0

        healthy = _manager()
        client = TestClient(_make_app(engine, manager=healthy))
        ok = _post_chat(client, stream=True, tools=tools)
        assert ok.status_code == 200, ok.text
        assert "Tool streamed reply" in ok.text
        assert "data: [DONE]" in ok.text
        assert _active_slots(healthy) == 0

    def test_streaming_agent_success_releases_slot_and_low_memory_refuses(self):
        engine = FakeEngine()
        agent = FakeAgent(content="streamed agent")
        low = _manager(available_mb=100.0)
        client = TestClient(_make_app(engine, agent=agent, manager=low))
        refused = _post_chat(client, stream=True)
        assert refused.status_code == 503
        assert agent.calls == []
        assert _active_slots(low) == 0

        healthy = _manager()
        client = TestClient(_make_app(engine, agent=agent, manager=healthy))
        ok = _post_chat(client, stream=True)
        assert ok.status_code == 200, ok.text
        assert "streamed agent" in ok.text
        assert agent.calls == ["hello"]
        assert _active_slots(healthy) == 0

    def test_streaming_slot_released_when_response_fails_before_body(self):
        import asyncio

        from fastapi.responses import StreamingResponse

        manager = _manager()

        async def body():
            yield "data: hello\n\n"

        inner = StreamingResponse(body(), media_type="text/event-stream")
        wrapped = asyncio.run(
            routes_mod._admit_streaming_response(inner, manager, 5.0)
        )
        assert _active_slots(manager) == 1

        async def send(message):
            raise OSError("client disconnected")

        async def receive():
            return {"type": "http.disconnect"}

        scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
        with pytest.raises(Exception):
            asyncio.run(wrapped(scope, receive, send))
        assert _active_slots(manager) == 0

    def test_app_state_resource_manager_false_disables_admission(self, monkeypatch):
        engine = FakeEngine(content="opt out")
        low = _manager(available_mb=100.0)
        monkeypatch.setattr(rm_mod, "get_resource_manager", lambda: low)
        client = TestClient(_make_app(engine, manager=False))

        resp = _post_chat(client)

        assert resp.status_code == 200, resp.text
        assert resp.json()["choices"][0]["message"]["content"] == "opt out"
        assert engine.generate_calls == ["test-model"]

    def test_injected_admission_error_detail_is_redacted(self):
        class SecretManager:
            def admit(self, *, timeout=None):
                raise rm_mod.ResourceExhausted("api_key=sk-secret-should-not-leak")

        engine = FakeEngine()
        client = TestClient(_make_app(engine, manager=SecretManager()))

        resp = _post_chat(client)

        assert resp.status_code == 503
        detail = resp.json()["detail"]
        assert "Resource temporarily unavailable" in detail
        assert "sk-secret-should-not-leak" not in resp.text
        assert "[REDACTED]" in detail
        assert engine.generate_calls == []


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
    monkeypatch.setattr(
        _ask_mod, "merge_discovered_models", lambda *a, **kw: None
    )

    fake_engine = mock.MagicMock()
    fake_engine.engine_id = "mock"
    fake_engine.health.return_value = True
    fake_engine.generate.return_value = {
        "content": "pong",
        "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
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


class TestCliAskResourceAdmission:
    def test_direct_ask_low_memory_exits_1_without_engine_call_or_hint(
        self, monkeypatch, tmp_path
    ):
        manager = _manager(available_mb=100.0)
        engine = _setup_cli(monkeypatch, tmp_path, manager=manager)

        result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])

        assert result.exit_code == 1, result.output
        assert "Resource error:" in result.output
        assert "System resources are busy." in result.output
        assert "is not reachable" not in result.output
        engine.generate.assert_not_called()
        assert _active_slots(manager) == 0

    def test_direct_ask_success_releases_slot(self, monkeypatch, tmp_path):
        manager = _manager()
        engine = _setup_cli(monkeypatch, tmp_path, manager=manager)

        result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])

        assert result.exit_code == 0, result.output
        assert "pong" in result.output
        engine.generate.assert_called_once()
        assert _active_slots(manager) == 0

    def test_agent_ask_low_memory_exits_1_without_running_agent(
        self, monkeypatch, tmp_path
    ):
        manager = _manager(available_mb=100.0)
        _setup_cli(monkeypatch, tmp_path, manager=manager)
        calls: list[tuple] = []

        def fake_run_agent(*args, **kwargs):
            calls.append(args)
            return AgentResult(content="unexpected", turns=1)

        monkeypatch.setattr(_ask_mod, "_run_agent", fake_run_agent)

        result = CliRunner().invoke(cli, ["ask", "--agent", "simple", "Hello"])

        assert result.exit_code == 1, result.output
        assert "Resource error:" in result.output
        assert "is not reachable" not in result.output
        assert calls == []
        assert _active_slots(manager) == 0

    def test_agent_ask_success_releases_slot(self, monkeypatch, tmp_path):
        manager = _manager()
        _setup_cli(monkeypatch, tmp_path, manager=manager)
        calls: list[tuple] = []

        def fake_run_agent(*args, **kwargs):
            calls.append(args)
            return AgentResult(content="agent-ok", turns=1)

        monkeypatch.setattr(_ask_mod, "_run_agent", fake_run_agent)

        result = CliRunner().invoke(cli, ["ask", "--agent", "simple", "Hello"])

        assert result.exit_code == 0, result.output
        assert "agent-ok" in result.output
        assert len(calls) == 1
        assert _active_slots(manager) == 0

    def test_direct_ask_busy_timeout_exits_1_without_engine_call(
        self, monkeypatch, tmp_path
    ):
        manager = _manager(max_parallel=1)
        engine = _setup_cli(monkeypatch, tmp_path, manager=manager)
        monkeypatch.setattr(_ask_mod, "RESOURCE_ADMISSION_TIMEOUT_S", 0.05)
        held = manager.admit()
        held.__enter__()
        try:
            result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])
        finally:
            held.__exit__(None, None, None)

        assert result.exit_code == 1, result.output
        assert "Resource error:" in result.output
        assert "is not reachable" not in result.output
        engine.generate.assert_not_called()
        assert _active_slots(manager) == 0
