"""Tests that ``jarvis ask`` writes durable memory from conversations.

These tests cover the Phase 16 gap: ``jarvis ask`` previously read memory
context via ``RequestMemoryProvider`` but never wrote extracted facts back
to the fact store. After this change, a completed exchange is handed to the
background memory service for fact extraction, exactly like ``jarvis chat``
and ``jarvis serve``.
"""

from __future__ import annotations

import importlib
from unittest import mock

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig, StorageConfig
from openjarvis import memory as _memory_mod
from openjarvis.memory.service import MemoryService
from openjarvis.memory.store import LocalFactStore

_ask_mod = importlib.import_module("openjarvis.cli.ask")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _patch_ask_engine(monkeypatch, tmp_path, *, direct_mode=False):
    """Set up common mocks for ask tests with a working engine.

    Returns the fake engine so tests can inspect generate() calls.
    """
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.agents.orchestrator import OrchestratorAgent
    from openjarvis.agents.simple import SimpleAgent
    from openjarvis.core.registry import AgentRegistry

    for name, cls in (("jarvis", JarvisAgent), ("simple", SimpleAgent),
                      ("orchestrator", OrchestratorAgent)):
        if not AgentRegistry.contains(name):
            AgentRegistry.register_value(name, cls)

    cfg = JarvisConfig()
    cfg.telemetry.db_path = str(tmp_path / "telemetry.db")
    cfg.traces.enabled = False
    cfg.agent.default_agent = "simple" if direct_mode else "jarvis"

    monkeypatch.setattr(_ask_mod, "load_config", lambda: cfg)

    fake_engine = mock.MagicMock()
    fake_engine.engine_id = "mock"
    fake_engine.health.return_value = True
    fake_engine.generate.return_value = {
        "content": "The capital of France is Paris.",
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        "model": "test-model",
        "finish_reason": "stop",
    }
    fake_engine.list_models.return_value = ["test-model"]
    monkeypatch.setattr(
        _ask_mod, "resolve_engine",
        lambda *a, **kw: ("mock", fake_engine),
    )
    monkeypatch.setattr(
        _ask_mod, "discover_engines",
        lambda c: [("mock", fake_engine)],
    )
    monkeypatch.setattr(
        _ask_mod, "discover_models",
        lambda e: {"mock": ["test-model"]},
    )
    return fake_engine


def _enable_memory(cfg, tmp_path):
    """Turn on the memory service with a temp fact store."""
    cfg.memory = StorageConfig(
        enabled=True,
        backend="local",
        extraction_model="test-model",
        max_facts=1000,
        facts_path=str(tmp_path / "memory_facts.jsonl"),
        ttl_days=0.0,
    )


# ---------------------------------------------------------------------------
# memory service is built and started when enabled
# ---------------------------------------------------------------------------


def test_memory_service_started_when_memory_enabled(monkeypatch, tmp_path):
    """With memory.enabled=True, build_memory_service is called and started."""
    fake_engine = _patch_ask_engine(monkeypatch, tmp_path, direct_mode=True)
    cfg = _ask_mod.load_config()
    _enable_memory(cfg, tmp_path)

    started = []

    class FakeService:
        def __init__(self, *a, **k):
            pass
        def start(self):
            started.append(True)
        def submit(self, *a, **k):
            pass
        def stop(self):
            pass

    monkeypatch.setattr(_memory_mod, "build_memory_service",
                        lambda config, engine, model, **kw: FakeService())

    result = CliRunner().invoke(cli, ["ask", "--agent", "", "What is the capital of France?"])
    assert result.exit_code == 0, result.output
    assert started, "MemoryService.start() was not called"


def test_memory_service_not_started_when_disabled(monkeypatch, tmp_path):
    """With memory.enabled=False (default), memory_service.start() is not called.

    The real build_memory_service returns None when memory is disabled, so
    the best-effort start() call is skipped.
    """
    _patch_ask_engine(monkeypatch, tmp_path, direct_mode=True)

    started = []
    # Wrap the real build_memory_service to record whether start() was called.
    real_bms = _memory_mod.build_memory_service

    def recording_bms(config, engine, model, **kw):
        svc = real_bms(config, engine, model, **kw)
        if svc is not None:
            original_start = svc.start

            def start_with_record():
                started.append(True)
                return original_start()

            svc.start = start_with_record
        return svc

    monkeypatch.setattr(_memory_mod, "build_memory_service", recording_bms)

    result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])
    assert result.exit_code == 0, result.output
    assert started == [], "MemoryService.start() should not be called when memory is disabled"


# ---------------------------------------------------------------------------
# submit() is called after the response
# ---------------------------------------------------------------------------


def test_submit_called_after_direct_mode_response(monkeypatch, tmp_path):
    """In direct mode, memory_service.submit() is called with user + assistant text."""
    _patch_ask_engine(monkeypatch, tmp_path, direct_mode=True)
    cfg = _ask_mod.load_config()
    _enable_memory(cfg, tmp_path)

    submitted = []

    class FakeService:
        def start(self):
            pass
        def submit(self, user_text, assistant_text=""):
            submitted.append((user_text, assistant_text))
        def stop(self):
            pass

    monkeypatch.setattr(_memory_mod, "build_memory_service",
                        lambda config, engine, model, **kw: FakeService())

    result = CliRunner().invoke(
        cli, ["ask", "--agent", "", "I love hiking in the mountains"],
    )
    assert result.exit_code == 0, result.output
    assert len(submitted) == 1
    assert submitted[0][0] == "I love hiking in the mountains"
    assert "The capital of France is Paris." in submitted[0][1]


def test_submit_called_after_agent_mode_response(monkeypatch, tmp_path):
    """In agent mode, memory_service.submit() is called after the response."""
    _patch_ask_engine(monkeypatch, tmp_path, direct_mode=False)
    cfg = _ask_mod.load_config()
    _enable_memory(cfg, tmp_path)

    submitted = []

    class FakeService:
        def start(self):
            pass
        def submit(self, user_text, assistant_text=""):
            submitted.append((user_text, assistant_text))
        def stop(self):
            pass

    monkeypatch.setattr(_memory_mod, "build_memory_service",
                        lambda config, engine, model, **kw: FakeService())

    result = CliRunner().invoke(cli, ["ask", "I prefer concise answers"])
    assert result.exit_code == 0, result.output
    assert len(submitted) == 1
    assert submitted[0][0] == "I prefer concise answers"


def test_submit_not_called_when_memory_service_none(monkeypatch, tmp_path):
    """If build_memory_service returns None (e.g. no model), submit is skipped."""
    _patch_ask_engine(monkeypatch, tmp_path, direct_mode=True)
    cfg = _ask_mod.load_config()
    _enable_memory(cfg, tmp_path)

    # build_memory_service returns None (e.g. engine rejected)
    monkeypatch.setattr(_memory_mod, "build_memory_service",
                        lambda config, engine, model, **kw: None)

    result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])
    assert result.exit_code == 0, result.output


# ---------------------------------------------------------------------------
# memory service failure does not fail the ask
# ---------------------------------------------------------------------------


def test_memory_service_start_failure_does_not_fail_ask(monkeypatch, tmp_path):
    """A memory service that fails to start never blocks the answer."""
    _patch_ask_engine(monkeypatch, tmp_path, direct_mode=True)
    cfg = _ask_mod.load_config()
    _enable_memory(cfg, tmp_path)

    def boom(*a, **k):
        raise RuntimeError("memory store is broken")

    monkeypatch.setattr(_memory_mod, "build_memory_service", boom)

    result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])
    assert result.exit_code == 0, result.output
    assert "The capital of France is Paris." in result.output


def test_memory_service_submit_failure_does_not_fail_ask(monkeypatch, tmp_path):
    """A submit() failure never blocks the answer."""
    _patch_ask_engine(monkeypatch, tmp_path, direct_mode=True)
    cfg = _ask_mod.load_config()
    _enable_memory(cfg, tmp_path)

    class FakeService:
        def start(self):
            pass
        def submit(self, *a, **k):
            raise RuntimeError("disk full")
        def stop(self):
            pass

    monkeypatch.setattr(_memory_mod, "build_memory_service",
                        lambda config, engine, model, **kw: FakeService())

    result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])
    assert result.exit_code == 0, result.output
    assert "The capital of France is Paris." in result.output


# ---------------------------------------------------------------------------
# full pipeline: facts are actually stored and recalled
# ---------------------------------------------------------------------------


def test_fact_stored_from_ask_exchange(tmp_path, monkeypatch):
    """End-to-end: an ask exchange is extracted and stored in the fact store.

    Uses a real LocalFactStore and a scripted FactExtractor so the full
    pipeline (submit → worker → extractor → store) is exercised without a
    live model.
    """
    from openjarvis.memory.extractor import FactExtractor

    fake_engine = _patch_ask_engine(monkeypatch, tmp_path, direct_mode=True)
    cfg = _ask_mod.load_config()
    _enable_memory(cfg, tmp_path)
    cfg.memory.facts_path = str(tmp_path / "memory_facts.jsonl")

    # Scripted extractor: returns one durable fact from any input.
    extractor = FactExtractor(fake_engine, "test-model")
    fake_engine.generate.return_value = {
        "content": '["User loves hiking in the mountains"]',
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        "model": "test-model",
        "finish_reason": "stop",
    }

    store = LocalFactStore(tmp_path / "memory_facts.jsonl")
    svc = MemoryService(store, extractor)
    svc.start()

    # Replace build_memory_service so ask uses our real service.
    monkeypatch.setattr(_memory_mod, "build_memory_service",
                        lambda config, engine, model, **kw: svc)

    try:
        result = CliRunner().invoke(
            cli, ["ask", "--agent", "", "I love hiking in the mountains"],
        )
        assert result.exit_code == 0, result.output

        # Wait for the background worker to store the fact.
        import time
        deadline = time.time() + 5.0
        stored = False
        while time.time() < deadline:
            if any(f.text == "User loves hiking in the mountains"
                   for f in store.list()):
                stored = True
                break
            time.sleep(0.05)

        assert stored, "Extracted fact was not stored in the fact store"
    finally:
        svc.stop()


def test_fact_persists_across_store_reopening(tmp_path, monkeypatch):
    """Facts written by ask survive reopening the fact store (restart)."""
    from openjarvis.memory.extractor import FactExtractor

    fake_engine = _patch_ask_engine(monkeypatch, tmp_path, direct_mode=True)
    cfg = _ask_mod.load_config()
    _enable_memory(cfg, tmp_path)
    facts_path = tmp_path / "memory_facts.jsonl"
    cfg.memory.facts_path = str(facts_path)

    extractor = FactExtractor(fake_engine, "test-model")
    fake_engine.generate.return_value = {
        "content": '["User lives in Berlin"]',
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        "model": "test-model",
        "finish_reason": "stop",
    }

    svc = MemoryService(LocalFactStore(facts_path), extractor)
    svc.start()
    monkeypatch.setattr(_memory_mod, "build_memory_service",
                        lambda config, engine, model, **kw: svc)

    try:
        result = CliRunner().invoke(cli, ["ask", "--agent", "", "I live in Berlin"])
        assert result.exit_code == 0, result.output

        import time
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if any(f.text == "User lives in Berlin" for f in svc.list_facts()):
                break
            time.sleep(0.05)
    finally:
        svc.stop()

    # Reopen the store: a fresh instance reads the same JSONL file.
    reopened = LocalFactStore(facts_path)
    texts = [f.text for f in reopened.list()]
    assert "User lives in Berlin" in texts


# ---------------------------------------------------------------------------
# project-scoped memory does not leak
# ---------------------------------------------------------------------------


def test_project_scoped_fact_not_recalled_globally(tmp_path):
    """A fact written under one project is not recalled from global scope."""
    from openjarvis.memory.intelligence import MemoryIntelligence
    from openjarvis.memory.projects import ProjectStore

    facts_path = tmp_path / "memory_facts.jsonl"
    projects_path = tmp_path / "projects.json"
    store = LocalFactStore(facts_path)
    projects = ProjectStore(projects_path)
    intel = MemoryIntelligence(store, projects=projects)

    # Write a project-scoped fact.
    intel.remember(
        "The staging database is db-alpha",
        source="user",
        project="alpha",
        trust="trusted",
    )
    projects.add("alpha")

    # Global recall must not surface the project-scoped fact.
    result = intel.recall("staging database", project="")
    assert all("db-alpha" not in text for text in result.texts())

    # Project-scoped recall does surface it.
    result = intel.recall("staging database", project="alpha")
    assert any("db-alpha" in text for text in result.texts())
