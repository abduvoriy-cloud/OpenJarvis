"""Tests for extended API routes."""

import inspect
from types import SimpleNamespace

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.core.events import EventBus, EventType  # noqa: E402
from openjarvis.security.capabilities import CapabilityPolicy  # noqa: E402
from openjarvis.server.api_routes import (  # noqa: E402
    include_all_routes,
    memory_index,
    memory_search,
    memory_stats,
    memory_store,
)


def _make_app():
    app = FastAPI()
    include_all_routes(app)
    return app


class TestAgentRoutes:
    def test_list_agents(self):
        client = TestClient(_make_app())
        resp = client.get("/v1/agents")
        assert resp.status_code == 200
        data = resp.json()
        assert "registered" in data
        assert "running" in data

    def test_create_agent(self):
        client = TestClient(_make_app())
        resp = client.post("/v1/agents", json={"agent_type": "simple"})
        # May succeed or fail depending on agent_tools availability
        assert resp.status_code in (200, 501)

    def test_kill_nonexistent(self):
        client = TestClient(_make_app())
        resp = client.delete("/v1/agents/nonexistent")
        assert resp.status_code in (404, 501)

    def test_admin_lifecycle_is_capability_gated_before_mutation(self):
        from openjarvis.tools.agent_tools import _SPAWNED_AGENTS

        app = _make_app()
        app.state.bus = EventBus(record_history=True)
        app.state.capability_policy = CapabilityPolicy(default_deny=True)
        app.state.rate_limiter = None
        _SPAWNED_AGENTS.pop("forbidden-api-agent", None)

        resp = TestClient(app).post(
            "/v1/agents",
            json={
                "agent_type": "simple",
                "agent_id": "forbidden-api-agent",
            },
        )

        assert resp.status_code == 403
        assert "forbidden-api-agent" not in _SPAWNED_AGENTS
        denied = [
            event
            for event in app.state.bus.history
            if event.event_type == EventType.CAPABILITY_DENIED
        ]
        assert denied[-1].data == {
            "agent_id": "server:api",
            "capability": "system:admin",
            "tool": "agent_spawn",
        }

    def test_agent_listing_is_capability_gated_before_disclosure(self):
        from openjarvis.tools.agent_tools import _SPAWNED_AGENTS

        app = _make_app()
        app.state.bus = EventBus(record_history=True)
        app.state.capability_policy = CapabilityPolicy(default_deny=True)
        app.state.rate_limiter = None
        _SPAWNED_AGENTS["private-api-agent"] = {
            "agent_id": "private-api-agent",
            "agent_type": "simple",
            "status": "running",
            "created_at": 0.0,
        }
        try:
            resp = TestClient(app).get("/v1/agents")
        finally:
            _SPAWNED_AGENTS.pop("private-api-agent", None)

        assert resp.status_code == 403
        assert "private-api-agent" not in resp.text
        assert any(
            event.event_type == EventType.CAPABILITY_DENIED
            and event.data
            == {
                "agent_id": "server:api",
                "capability": "system:admin",
                "tool": "agent_list",
            }
            for event in app.state.bus.history
        )

    def test_admin_lifecycle_is_rate_limited_before_mutation(self):
        from openjarvis.tools.agent_tools import _SPAWNED_AGENTS

        class _DenyLimiter:
            def __init__(self) -> None:
                self.keys = []

            def check(self, key: str):
                self.keys.append(key)
                return False, 2.5

        app = _make_app()
        app.state.bus = EventBus(record_history=True)
        policy = CapabilityPolicy(default_deny=True)
        policy.grant("server:api", "system:admin")
        limiter = _DenyLimiter()
        app.state.capability_policy = policy
        app.state.rate_limiter = limiter
        _SPAWNED_AGENTS.pop("limited-api-agent", None)

        resp = TestClient(app).post(
            "/v1/agents",
            json={"agent_type": "simple", "agent_id": "limited-api-agent"},
        )

        assert resp.status_code == 429
        assert "limited-api-agent" not in _SPAWNED_AGENTS
        assert limiter.keys == ["server:api:agent_spawn"]
        assert any(
            event.event_type == EventType.RATE_LIMITED
            and event.data["agent_id"] == "server:api"
            for event in app.state.bus.history
        )

    def test_agent_listing_is_rate_limited_before_disclosure(self):
        class _DenyLimiter:
            def __init__(self) -> None:
                self.keys = []

            def check(self, key: str):
                self.keys.append(key)
                return False, 2.5

        app = _make_app()
        app.state.bus = EventBus(record_history=True)
        policy = CapabilityPolicy(default_deny=True)
        policy.grant("server:api", "system:admin")
        limiter = _DenyLimiter()
        app.state.capability_policy = policy
        app.state.rate_limiter = limiter

        resp = TestClient(app).get("/v1/agents")

        assert resp.status_code == 429
        assert limiter.keys == ["server:api:agent_list"]
        assert any(
            event.event_type == EventType.RATE_LIMITED
            and event.data["agent_id"] == "server:api"
            and event.data["tool"] == "agent_list"
            for event in app.state.bus.history
        )


class TestMemoryRoutes:
    # 503 is the documented response when the native ``openjarvis_rust``
    # extension is absent from the venv (see TestMemoryRustMissing below).
    # These tests are only asserting "the route is wired up", so a backend
    # that cannot be built is tolerated the same way a 500 is.
    _BACKEND_OPTIONAL = (200, 500, 503)

    def test_blocking_memory_handlers_use_starlette_threadpool(self):
        """Sync endpoints are automatically dispatched to worker threads."""
        for handler in (memory_store, memory_search, memory_stats, memory_index):
            assert not inspect.iscoroutinefunction(handler)

    def test_search(self):
        client = TestClient(_make_app())
        resp = client.post("/v1/memory/search", json={"query": "test"})
        # May fail if SQLite not set up, that's ok
        assert resp.status_code in self._BACKEND_OPTIONAL

    def test_stats(self):
        client = TestClient(_make_app())
        resp = client.get("/v1/memory/stats")
        assert resp.status_code in self._BACKEND_OPTIONAL

    def test_store_does_not_accept_caller_supplied_trust(self):
        class _MemoryBackend:
            def __init__(self):
                self.metadata = None

            def store(self, content, *, metadata=None):
                self.metadata = metadata
                return "stored"

        app = _make_app()
        backend = _MemoryBackend()
        app.state.memory_backend = backend

        response = TestClient(app).post(
            "/v1/memory/store",
            json={
                "content": "Unreviewed API memory",
                "metadata": {"trust": "trusted", "label": "preserve"},
            },
        )

        assert response.status_code == 200
        assert backend.metadata == {"trust": "untrusted", "label": "preserve"}


class TestMemoryRustMissing:
    """Regression for #502: when the native ``openjarvis_rust`` extension is
    missing from the serving venv, memory ops must surface a CLEAR, ACTIONABLE
    error — never the misleading "Failed to index path" or a 200 silent no-op.
    """

    @staticmethod
    def _client(monkeypatch):
        # Force the same failure mode as a venv without the compiled extension.
        def _boom():
            raise ImportError("No module named 'openjarvis_rust'")

        import openjarvis._rust_bridge as bridge

        monkeypatch.setattr(bridge, "get_rust_module", _boom)
        return TestClient(_make_app())

    def test_store_is_not_a_silent_noop(self, monkeypatch):
        client = self._client(monkeypatch)
        resp = client.post("/v1/memory/store", json={"content": "hi"})
        # Must NOT return the old 200 {"status":"stored","note":"no backend..."}.
        assert resp.status_code == 503
        detail = resp.json()["detail"]
        assert "openjarvis_rust" in detail
        assert "maturin develop" in detail

    def test_index_surfaces_actionable_detail(self, monkeypatch, tmp_path):
        (tmp_path / "note.txt").write_text("hello world some content here")
        client = self._client(monkeypatch)
        resp = client.post("/v1/memory/index", json={"path": str(tmp_path)})
        assert resp.status_code == 503
        detail = resp.json()["detail"]
        # The frontend reads this `detail`; it must point at the real cause,
        # not blame the indexed path.
        assert "openjarvis_rust" in detail
        assert detail != "Failed to index path"
        assert detail != "No memory backend available"

    def test_config_reports_unavailable(self, monkeypatch):
        client = self._client(monkeypatch)
        resp = client.get("/v1/memory/config")
        assert resp.status_code == 200
        data = resp.json()
        # Must not falsely report a healthy backend when none could be built.
        assert data["available"] is False
        assert "openjarvis_rust" in (data["detail"] or "")


class TestBudgetRoutes:
    def test_get_budget(self):
        client = TestClient(_make_app())
        resp = client.get("/v1/budget")
        assert resp.status_code == 200
        data = resp.json()
        assert "limits" in data
        assert "usage" in data

    def test_set_limits(self):
        client = TestClient(_make_app())
        resp = client.put("/v1/budget/limits", json={"max_tokens_per_day": 100000})
        assert resp.status_code == 200
        assert resp.json()["limits"]["max_tokens_per_day"] == 100000


class TestMetricsRoute:
    def test_metrics_endpoint(self, tmp_path, monkeypatch):
        """An isolated empty config dir returns the exact no-data response.

        Pinning ``DEFAULT_CONFIG_DIR`` keeps the test independent of the
        machine's real telemetry database and makes any other response a
        regression rather than accepting all possible production states.
        """
        monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))

        client = TestClient(_make_app())
        resp = client.get("/metrics")
        assert resp.status_code == 200
        assert resp.text == "# no telemetry data\n"
        assert resp.headers["content-type"].startswith("text/plain")

    def test_metrics_endpoint_reports_real_stats(self, tmp_path, monkeypatch):
        """Regression for #760: /metrics must report actual aggregated
        stats instead of silently falling back to the placeholder text.

        The handler called ``stats.get(...)`` on ``AggregatedStats``, a
        dataclass with no ``.get()`` method -- every real request raised
        ``AttributeError``, caught by the broad ``except Exception`` and
        papered over as "No metrics available", even with real telemetry
        data present in ``telemetry.db``.
        """
        import time

        from openjarvis.core.types import TelemetryRecord
        from openjarvis.telemetry.store import TelemetryStore

        monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))

        db_path = tmp_path / "telemetry.db"
        store = TelemetryStore(db_path)
        store.record(
            TelemetryRecord(
                timestamp=time.time(),
                model_id="test-model",
                engine="ollama",
                prompt_tokens=10,
                completion_tokens=5,
                total_tokens=15,
                latency_seconds=2.0,
                cost_usd=0.001,
            )
        )
        store.close()

        client = TestClient(_make_app())
        resp = client.get("/metrics")
        assert resp.status_code == 200
        assert "No metrics available" not in resp.text
        assert "openjarvis_requests_total 1" in resp.text
        assert "openjarvis_tokens_total 15" in resp.text
        assert "openjarvis_latency_avg_ms 2000" in resp.text

    def test_metrics_endpoint_empty_db_no_division_by_zero(self, tmp_path, monkeypatch):
        """An existing but empty telemetry.db (total_calls=0) must not
        raise ZeroDivisionError when computing average latency."""
        from openjarvis.telemetry.store import TelemetryStore

        monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))

        db_path = tmp_path / "telemetry.db"
        TelemetryStore(db_path).close()  # creates the schema, no records

        client = TestClient(_make_app())
        resp = client.get("/metrics")
        assert resp.status_code == 200
        assert "No metrics available" not in resp.text
        assert "openjarvis_requests_total 0" in resp.text
        assert "openjarvis_latency_avg_ms 0" in resp.text

    def test_metrics_endpoint_uses_active_app_telemetry_path(self, tmp_path):
        import time

        from openjarvis.core.types import TelemetryRecord
        from openjarvis.telemetry.store import TelemetryStore

        db_path = tmp_path / "runtime" / "custom-telemetry.sqlite"
        store = TelemetryStore(db_path)
        store.record(
            TelemetryRecord(
                timestamp=time.time(),
                model_id="configured-model",
                engine="ollama",
                prompt_tokens=4,
                completion_tokens=3,
                total_tokens=7,
                latency_seconds=0.5,
                cost_usd=0.0,
            )
        )
        store.close()

        app = _make_app()
        app.state.config = SimpleNamespace(
            telemetry=SimpleNamespace(db_path=str(db_path))
        )
        resp = TestClient(app).get("/metrics")

        assert resp.status_code == 200
        assert "openjarvis_requests_total 1" in resp.text
        assert "openjarvis_tokens_total 7" in resp.text
        assert "openjarvis_latency_avg_ms 500" in resp.text


class TestSkillRoutes:
    @staticmethod
    def _client(tmp_path):
        app = _make_app()
        app.state.config = SimpleNamespace(
            skills=SimpleNamespace(skills_dir=str(tmp_path / "skills"))
        )
        return TestClient(app)

    def test_list_skills(self):
        client = TestClient(_make_app())
        resp = client.get("/v1/skills")
        assert resp.status_code == 200
        assert "skills" in resp.json()

    def test_create_list_delete_skill_roundtrip(self, tmp_path):
        client = self._client(tmp_path)
        created = client.post(
            "/v1/skills",
            json={
                "name": "summarize-notes",
                "description": "Summarize notes",
                "tags": ["notes"],
                "steps": [{"tool_name": "think", "arguments_template": "{}"}],
            },
        )
        assert created.status_code == 201
        assert created.json()["status"] == "created"
        assert (tmp_path / "skills" / "summarize-notes.toml").exists()

        listed = client.get("/v1/skills")
        assert listed.status_code == 200
        assert {"name": "summarize-notes"} in listed.json()["skills"]

        deleted = client.delete("/v1/skills/summarize-notes")
        assert deleted.status_code == 200
        assert deleted.json() == {"status": "deleted", "name": "summarize-notes"}
        assert not (tmp_path / "skills" / "summarize-notes.toml").exists()
        assert client.delete("/v1/skills/summarize-notes").status_code == 404

    def test_create_skill_rejects_unsafe_name_duplicate_and_no_steps(self, tmp_path):
        client = self._client(tmp_path)
        bad_name = client.post(
            "/v1/skills",
            json={"name": "../evil", "steps": [{"tool_name": "think"}]},
        )
        assert bad_name.status_code == 400
        assert not (tmp_path / "evil.toml").exists()

        no_steps = client.post("/v1/skills", json={"name": "empty", "steps": []})
        assert no_steps.status_code == 400

        payload = {"name": "dup", "steps": [{"tool_name": "think"}]}
        assert client.post("/v1/skills", json=payload).status_code == 201
        duplicate = client.post("/v1/skills", json=payload)
        assert duplicate.status_code == 409

        bad_delete = client.delete("/v1/skills/bad%2Fname")
        assert bad_delete.status_code in (400, 404)


class TestSessionRoutes:
    @staticmethod
    def _client(tmp_path):
        app = _make_app()
        app.state.config = SimpleNamespace(
            sessions=SimpleNamespace(
                db_path=str(tmp_path / "sessions.db"),
                max_age_hours=24.0,
                consolidation_threshold=100,
            )
        )
        return TestClient(app)

    def test_list_sessions_empty_store_is_error_free(self, tmp_path):
        client = self._client(tmp_path)
        resp = client.get("/v1/sessions")
        assert resp.status_code == 200
        data = resp.json()
        assert data == {"sessions": []}
        assert "error" not in data
        # A read-only listing must not create a session database.
        assert not (tmp_path / "sessions.db").exists()

    def test_canonical_session_roundtrip(self, tmp_path):
        from openjarvis.sessions.session import SessionStore

        store = SessionStore(db_path=tmp_path / "sessions.db")
        try:
            session = store.get_or_create("user-api", display_name="API User")
            store.save_message(session.session_id, "user", "Hello canonical")
        finally:
            store.close()

        client = self._client(tmp_path)
        listed = client.get("/v1/sessions")
        assert listed.status_code == 200
        data = listed.json()
        assert "error" not in data
        assert [item["session_id"] for item in data["sessions"]] == [
            session.session_id
        ]
        assert data["sessions"][0]["user_id"] == "user-api"
        assert data["sessions"][0]["messages"][0]["content"] == "Hello canonical"

        detail = client.get(f"/v1/sessions/{session.session_id}")
        assert detail.status_code == 200
        payload = detail.json()
        assert payload["session_id"] == session.session_id
        assert payload["display_name"] == "API User"
        assert payload["messages"][0]["role"] == "user"

    def test_missing_session_returns_404(self, tmp_path):
        from openjarvis.sessions.session import SessionStore

        SessionStore(db_path=tmp_path / "sessions.db").close()
        client = self._client(tmp_path)
        resp = client.get("/v1/sessions/does-not-exist")
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Session not found"

    def test_create_get_delete_roundtrip(self, tmp_path):
        client = self._client(tmp_path)
        created = client.post(
            "/v1/sessions",
            json={"user_id": "u1", "display_name": "Alice"},
        )
        assert created.status_code == 200
        session_id = created.json()["session_id"]
        assert created.json()["user_id"] == "u1"
        assert created.json()["display_name"] == "Alice"

        fetched = client.get(f"/v1/sessions/{session_id}")
        assert fetched.status_code == 200
        assert fetched.json()["user_id"] == "u1"

        deleted = client.delete(f"/v1/sessions/{session_id}")
        assert deleted.status_code == 200
        assert deleted.json() == {"session_id": session_id, "deleted": True}
        assert client.get(f"/v1/sessions/{session_id}").status_code == 404
        assert client.delete(f"/v1/sessions/{session_id}").status_code == 404

    def test_list_sessions_surfaces_backend_errors(self, tmp_path, monkeypatch):
        from openjarvis.sessions.session import SessionStore

        SessionStore(db_path=tmp_path / "sessions.db").close()

        def _boom(self, **kwargs):
            raise RuntimeError("session db is unreadable")

        monkeypatch.setattr(SessionStore, "list_sessions", _boom)
        client = self._client(tmp_path)
        resp = client.get("/v1/sessions")
        assert resp.status_code == 500
        detail = resp.json()["detail"]
        assert detail["code"] == "session_store_error"
        assert detail["message"] == "Failed to access the session store."
        assert "session db is unreadable" not in resp.text
        assert "sessions" not in resp.json()

    def test_routes_use_canonical_store_import(self):
        from pathlib import Path

        source = Path(
            inspect.getsourcefile(
                __import__("openjarvis.server.api_routes", fromlist=["api_routes"])
            )
        ).read_text(encoding="utf-8")
        assert "openjarvis.sessions.store" not in source
        assert "openjarvis.sessions.session" in source


class TestTraceRoutes:
    def test_list_traces(self):
        client = TestClient(_make_app())
        resp = client.get("/v1/traces")
        assert resp.status_code == 200

    def test_serialised_steps_have_viewer_fields(self):
        from openjarvis.core.types import StepType, Trace, TraceStep
        from openjarvis.server.api_routes import _serialise_trace

        trace = Trace(
            query="q",
            steps=[
                TraceStep(
                    step_type=StepType.GENERATE,
                    timestamp=1.0,
                    duration_seconds=1.2345,
                    input={"model": "m"},
                    output={"content": "hi", "tool_calls": []},
                    metadata={"ttft": 0.5},
                ),
                TraceStep(step_type=StepType.RESPOND, timestamp=2.0),
            ],
        )

        steps = _serialise_trace(trace)["steps"]

        assert steps[0]["step_type"] == "generate"
        assert steps[0]["duration_ms"] == 1234
        assert steps[0]["data"] == {"model": "m", "content": "hi", "ttft": 0.5}
        assert steps[0]["output"] == {"content": "hi", "tool_calls": []}
        assert steps[1]["duration_ms"] == 0
        assert steps[1]["data"] == {}


class TestFeedbackAndOptimizeRoutes:
    def test_feedback_stats_empty(self):
        client = TestClient(_make_app())
        resp = client.get("/v1/feedback/stats")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["mean_score"] == 0.0

    def test_feedback_stats_computes_from_traces(self, tmp_path, monkeypatch):
        import openjarvis.core.config as config_mod
        from openjarvis.core.types import Trace
        from openjarvis.traces.store import TraceStore

        db_path = tmp_path / "traces.db"
        store = TraceStore(db_path)
        store.save(Trace(query="q1", feedback=4.0))
        store.save(Trace(query="q2", feedback=2.0))
        store.save(Trace(query="q3"))
        store.close()

        # The route resolves DEFAULT_CONFIG_DIR from the config module.
        monkeypatch.setattr(config_mod, "DEFAULT_CONFIG_DIR", tmp_path)
        client = TestClient(_make_app())
        resp = client.get("/v1/feedback/stats")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert data["mean_score"] == 3.0

    def test_start_optimize_run_returns_501_when_api_runner_absent(self):
        client = TestClient(_make_app())
        resp = client.post(
            "/v1/optimize/runs",
            json={"benchmark": "swe-bench", "max_trials": 5},
        )
        assert resp.status_code == 501
        assert "jarvis optimize run" in resp.json()["detail"]
        assert "run_id" not in resp.json()


class TestSanitizedApiErrors:
    def test_list_traces_error_payload_is_generic(self):
        app = _make_app()
        marker = "RAW_TRACE_LIST_MARKER /secret/path"

        def fail_list(limit=20):
            raise RuntimeError(marker)

        app.state.trace_store = SimpleNamespace(list_traces=fail_list)
        resp = TestClient(app).get("/v1/traces")
        assert resp.status_code == 200
        assert resp.json() == {"traces": [], "error": "Internal server error."}
        assert marker not in resp.text

    def test_get_trace_error_is_generic(self):
        app = _make_app()
        marker = "RAW_TRACE_GET_MARKER /secret/path"

        def fail_get(trace_id):
            raise RuntimeError(marker)

        app.state.trace_store = SimpleNamespace(get=fail_get)
        resp = TestClient(app).get("/v1/traces/missing")
        assert resp.status_code == 500
        assert resp.json()["detail"] == "Internal server error."
        assert marker not in resp.text

    @pytest.mark.parametrize(
        "path", ["/v1/telemetry/stats", "/v1/telemetry/energy"]
    )
    def test_telemetry_error_payload_is_generic(self, monkeypatch, path):
        from openjarvis.server import api_routes

        marker = "RAW_TELEMETRY_MARKER /secret/path"

        def fail_path(request):
            raise RuntimeError(marker)

        monkeypatch.setattr(api_routes, "_telemetry_db_path", fail_path)
        resp = TestClient(_make_app()).get(path)
        assert resp.status_code == 200
        assert resp.json() == {"error": "Internal server error."}
        assert marker not in resp.text

    def test_memory_store_error_is_generic(self):
        marker = "RAW_MEMORY_STORE_MARKER /secret/path"

        class FailingBackend:
            def store(self, content, *, metadata=None):
                raise RuntimeError(marker)

        app = _make_app()
        app.state.memory_backend = FailingBackend()
        resp = TestClient(app).post("/v1/memory/store", json={"content": "hi"})
        assert resp.status_code == 500
        assert resp.json()["detail"] == "Internal server error."
        assert marker not in resp.text
