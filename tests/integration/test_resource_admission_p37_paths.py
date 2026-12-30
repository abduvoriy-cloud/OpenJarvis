"""Resource admission on remaining OJ-P37 paths."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from openjarvis.agents.manager import AgentManager
from openjarvis.system import resource_manager as rm_mod
from openjarvis.system.resource_manager import ResourceManager, ResourcePolicy

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False
pytestmark = pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")


def _memory_payload(mb):
    return {
        "total_mb": 16000.0,
        "available_mb": mb,
        "used_mb": 16000.0 - mb,
        "percent": round((16000.0 - mb) / 160.0, 1),
    }


def _manager_with_probe(probe, max_parallel=2):
    return ResourceManager(
        ResourcePolicy(
            max_parallel=max_parallel, min_free_ram_mb=1024, target_free_ram_mb=2048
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


def _manager(available_mb=4096.0):
    return _manager_with_probe(lambda: _memory_payload(available_mb))


def _slots(m):
    return m.snapshot()["concurrency"]["active"]


def _wait_zero(m, timeout=3.0):
    d = time.monotonic() + timeout
    while time.monotonic() < d:
        if _slots(m) == 0:
            return 0
        time.sleep(0.02)
    return _slots(m)


class CountingManager:
    def __init__(self, inner):
        self.inner = inner
        self.admits = 0

    def admit(self, *, timeout=None):
        self.admits += 1
        return self.inner.admit(timeout=timeout)

    def snapshot(self):
        return self.inner.snapshot()

    @property
    def policy(self):
        return self.inner.policy


class SecretManager:
    def admit(self, *, timeout=None):
        raise rm_mod.ResourceExhausted("api_key=sk-secret-should-not-leak")


class FakeEngine:
    engine_id = "mock"
    _model = "test-model"

    def __init__(self, manager=None, fail=False):
        self.manager = manager
        self.fail = fail
        self.generate_calls = 0
        self.stream_calls = 0
        self.active_during = []

    def _note(self):
        if self.manager is not None:
            self.active_during.append(_slots(self.manager))

    def health(self):
        return True

    def list_models(self):
        return ["test-model"]

    def generate(self, messages, *, model="test-model", **kw):
        self.generate_calls += 1
        self._note()
        if self.fail:
            raise RuntimeError("engine exploded api_key=sk-fail-secret")
        return {
            "content": "engine reply",
            "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
            "model": model,
            "finish_reason": "stop",
        }

    async def stream_full(self, messages, *, model="test-model", **kw):
        self.stream_calls += 1
        self._note()
        if self.fail:
            raise RuntimeError("engine exploded api_key=sk-fail-secret")
            yield
        yield SimpleNamespace(
            content="streamed reply", tool_calls=None, finish_reason="stop"
        )


class FakeSystem:
    agent_name = ""

    def __init__(self, manager=None):
        self.manager = manager
        self.calls = 0

    def ask(self, prompt=None, **kw):
        self.calls += 1
        return {"content": "channel reply"}


@pytest.fixture
def agent_mgr(tmp_path):
    m = AgentManager(db_path=str(tmp_path / "agents.db"))
    yield m
    m.close()


def _managed_client(agent_mgr, engine, mgr):
    from openjarvis.server.agent_manager_routes import create_agent_manager_router

    app = FastAPI()
    for r in create_agent_manager_router(agent_mgr):
        app.include_router(r)
    app.state.engine = engine
    app.state.model = "test-model"
    app.state.resource_manager = mgr
    app.state.config = None
    return TestClient(app, raise_server_exceptions=False)


def _create(client):
    r = client.post(
        "/v1/managed-agents",
        json={"name": "p37", "agent_type": "monitor_operative", "config": {}},
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


class TestManagedRun:
    def test_low_memory_503_no_engine(self, agent_mgr):
        e = FakeEngine()
        low = _manager(100.0)
        c = _managed_client(agent_mgr, e, low)
        aid = _create(c)
        r = c.post(f"/v1/managed-agents/{aid}/run")
        assert (
            r.status_code == 503
            and "Resource temporarily unavailable" in r.json()["detail"]
        )
        assert e.generate_calls == 0 and _slots(low) == 0
        assert agent_mgr.get_agent(aid)["status"] != "running"

    def test_redacted(self, agent_mgr):
        e = FakeEngine()
        c = _managed_client(agent_mgr, e, SecretManager())
        aid = _create(c)
        r = c.post(f"/v1/managed-agents/{aid}/run")
        assert (
            r.status_code == 503
            and "sk-secret-should-not-leak" not in r.text
            and e.generate_calls == 0
        )

    def test_recovery_single_slot_accounting(self, agent_mgr):
        e = FakeEngine()
        state = {"mb": 100.0}
        inner = _manager_with_probe(lambda: _memory_payload(state["mb"]))
        counting = CountingManager(inner)
        e.manager = inner
        c = _managed_client(agent_mgr, e, counting)
        aid = _create(c)
        assert c.post(f"/v1/managed-agents/{aid}/run").status_code == 503
        assert e.generate_calls == 0 and _wait_zero(inner) == 0
        state["mb"] = 4096.0
        counting.admits = 0
        r = c.post(f"/v1/managed-agents/{aid}/run")
        assert r.status_code == 200, r.text
        # Route admission is held while the background worker runs (it
        # builds a fresh lightweight engine, so generate_calls may stay 0
        # in this harness); exactly one charge proves no double-counting.
        time.sleep(0.3)
        assert counting.admits == 1, counting.admits
        assert _slots(inner) == 1
        # Cleanup: end tick so worker slot releases on next completion.
        try:
            agent_mgr.update_agent(aid, status="idle")
        except Exception:
            pass

    def test_opt_out_false(self, agent_mgr, monkeypatch):
        e = FakeEngine()
        low = _manager(100.0)
        monkeypatch.setattr(rm_mod, "get_resource_manager", lambda: low)
        c = _managed_client(agent_mgr, e, False)
        aid = _create(c)
        assert c.post(f"/v1/managed-agents/{aid}/run").status_code == 200
        assert _wait_zero(low) == 0

    def test_immediate_low_memory(self, agent_mgr):
        e = FakeEngine()
        low = _manager(100.0)
        c = _managed_client(agent_mgr, e, low)
        aid = _create(c)
        r = c.post(
            f"/v1/managed-agents/{aid}/messages",
            json={"content": "hi", "mode": "immediate", "stream": False},
        )
        assert r.status_code == 503 and e.generate_calls == 0 and _slots(low) == 0

    def test_stream_low_and_success_and_optout(self, agent_mgr, monkeypatch):
        e = FakeEngine()
        low = _manager(100.0)
        c = _managed_client(agent_mgr, e, low)
        aid = _create(c)
        r = c.post(
            f"/v1/managed-agents/{aid}/messages",
            json={"content": "hi", "mode": "queued", "stream": True},
        )
        assert r.status_code == 503 and e.stream_calls == 0 and _slots(low) == 0
        healthy = _manager()
        c2 = _managed_client(agent_mgr, e, healthy)
        aid2 = _create(c2)
        r2 = c2.post(
            f"/v1/managed-agents/{aid2}/messages",
            json={"content": "hi", "mode": "queued", "stream": True},
        )
        assert (
            r2.status_code == 200
            and "streamed reply" in r2.text
            and e.stream_calls == 1
        )
        assert _wait_zero(healthy) == 0
        monkeypatch.setattr(rm_mod, "get_resource_manager", lambda: low)
        c3 = _managed_client(agent_mgr, e, False)
        aid3 = _create(c3)
        r3 = c3.post(
            f"/v1/managed-agents/{aid3}/messages",
            json={"content": "hi", "mode": "queued", "stream": True},
        )
        assert r3.status_code == 200 and e.stream_calls == 2 and _wait_zero(low) == 0


def _channel_bridge(tmp_path, mgr_value, system):
    from openjarvis.channels._stubs import BaseChannel, ChannelStatus
    from openjarvis.core.events import EventBus
    from openjarvis.server.channel_bridge import ChannelBridge
    from openjarvis.server.session_store import SessionStore

    class FakeChannel(BaseChannel):
        channel_id = "fake"

        def __init__(self):
            self._status = ChannelStatus.CONNECTED
            self.sent = []

        def connect(self):
            pass

        def disconnect(self):
            pass

        def send(self, channel, content, **kw):
            self.sent.append(content)
            return True

        def status(self):
            return self._status

        def list_channels(self):
            return ["fake"]

        def on_message(self, h):
            pass

    store = SessionStore(db_path=str(tmp_path / "s.db"))
    b = ChannelBridge(
        channels={"fake": FakeChannel()},
        session_store=store,
        bus=EventBus(record_history=False),
        system=system,
        resource_manager=mgr_value,
    )
    return b, store


class TestChannelBridge:
    def test_low_refuses_then_recovers(self, tmp_path):
        state = {"mb": 100.0}
        mgr = _manager_with_probe(lambda: _memory_payload(state["mb"]))
        sys = FakeSystem()
        b, store = _channel_bridge(tmp_path, mgr, sys)
        try:
            refused = b.handle_incoming("u1", "hello", "fake")
            assert (
                sys.calls == 0
                and ("busy" in refused.lower() or "unavailable" in refused.lower())
                and "sk-" not in refused
                and _slots(mgr) == 0
            )
            state["mb"] = 4096.0
            ok = b.handle_incoming("u1", "hello again", "fake")
        finally:
            store.close()
        assert "channel reply" in ok and sys.calls == 1 and _slots(mgr) == 0

    def test_opt_out_false(self, tmp_path, monkeypatch):
        low = _manager(100.0)
        monkeypatch.setattr(rm_mod, "get_resource_manager", lambda: low)
        sys = FakeSystem()
        b, store = _channel_bridge(tmp_path, False, sys)
        try:
            reply = b.handle_incoming("u1", "hello", "fake")
        finally:
            store.close()
        assert "channel reply" in reply and sys.calls == 1 and _slots(low) == 0


class TestWebhook:
    def _app(self, bridge, mgr):
        from openjarvis.server.webhook_routes import create_webhook_router

        app = FastAPI()
        app.include_router(
            create_webhook_router(bridge=bridge, bluebubbles_password="bb")
        )
        app.state.resource_manager = mgr
        return TestClient(app)

    def _post(self, c, guid):
        return c.post(
            "/webhooks/bluebubbles",
            json={
                "type": "new-message",
                "data": {
                    "handle": {"address": "u@icloud.com"},
                    "text": "hi",
                    "guid": guid,
                },
            },
            headers={"Authorization": "bb"},
        )

    def test_bluebubbles_low_never_calls_bridge(self):
        calls = []

        class B:
            def handle_incoming(self, *a, **kw):
                calls.append(a)
                return "x"

            def send_to(self, *a, **kw):
                return True

        c = self._app(B(), _manager(100.0))
        assert self._post(c, "g1").status_code == 200
        time.sleep(0.5)
        assert calls == []

    def test_bluebubbles_optout_calls_bridge(self, monkeypatch):
        low = _manager(100.0)
        monkeypatch.setattr(rm_mod, "get_resource_manager", lambda: low)
        calls = []

        class B:
            def handle_incoming(self, *a, **kw):
                calls.append(a)
                return "reply"

            def send_to(self, *a, **kw):
                return True

        c = self._app(B(), False)
        assert self._post(c, "g2").status_code == 200
        d = time.monotonic() + 3
        while time.monotonic() < d and not calls:
            time.sleep(0.02)
        assert len(calls) == 1


class TestSlack:
    def test_helper_gates(self):
        import openjarvis.channels.slack_daemon as sm

        helper = getattr(sm, "_run_slack_agent_with_admission", None)
        assert helper is not None, "slack_daemon missing admission helper"
        calls = []
        fake = MagicMock()
        fake.run.side_effect = lambda t: (
            calls.append(t),
            SimpleNamespace(content="ok"),
        )[1]
        low = _manager(100.0)
        with pytest.raises(Exception) as ei:
            helper(fake, "hi", resource_manager=low)
        assert type(ei.value).__name__ in ("ResourceExhausted", "ResourceBusy")
        assert calls == [] and _slots(low) == 0
        healthy = _manager()
        out = helper(fake, "hi", resource_manager=healthy)
        assert out.content == "ok" and calls == ["hi"] and _slots(healthy) == 0


class TestTeamOptOut:
    def test_false_optout(self, agent_mgr, monkeypatch):
        e = FakeEngine()
        low = _manager(100.0)
        monkeypatch.setattr(rm_mod, "get_resource_manager", lambda: low)
        c = _managed_client(agent_mgr, e, False)
        r = c.post(
            "/v1/agents/team/presets/research-squad/run",
            json={"task": "x", "role_ids": ["main", "knowledge"]},
        )
        assert r.status_code == 200, r.text
        assert e.generate_calls > 0 and _slots(low) == 0
