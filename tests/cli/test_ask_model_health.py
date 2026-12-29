"""Direct-to-engine ``jarvis ask --agent ''`` records measured model health.

The coordinator records per-step outcomes itself; the direct CLI path does not
go through the coordinator, so before this fix a successful ``jarvis ask``
left ``jarvis health --json`` reporting "no model observations recorded" even
in the same OpenJarvis home.
"""

from __future__ import annotations

import importlib
import json
import os
from unittest import mock

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.engine import EngineConnectionError
from openjarvis.intelligence.model_health import (
    get_default_registry,
    reset_default_registry,
)

_ask_mod = importlib.import_module("openjarvis.cli.ask")


def _setup_direct(monkeypatch, tmp_path):
    cfg = JarvisConfig()
    cfg.telemetry.db_path = str(tmp_path / "telemetry.db")
    cfg.traces.enabled = False
    cfg.agent.default_agent = ""
    monkeypatch.setattr(_ask_mod, "load_config", lambda: cfg)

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
    return fake_engine


def test_direct_ask_records_success_observation_for_other_processes(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    reset_default_registry(remove_snapshots=True)
    _setup_direct(monkeypatch, tmp_path)

    result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])
    assert result.exit_code == 0, result.output

    snapshot = get_default_registry().snapshot()
    entry = next(m for m in snapshot["models"] if m["model"] == "test-model")
    assert entry["available"] is True
    assert entry["successes"] == 1
    assert entry["failures"] == 0
    assert entry["engine"] == "mock"
    path = tmp_path / "model_health" / f"{os.getpid()}.json"
    assert path.is_file()
    document = json.loads(path.read_text(encoding="utf-8"))
    assert any(
        m["model_id"] == "test-model" and m["successes"] == 1
        for m in document["models"]
    )


def test_direct_ask_connection_failure_is_recorded_as_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    reset_default_registry(remove_snapshots=True)
    fake_engine = _setup_direct(monkeypatch, tmp_path)
    fake_engine.generate.side_effect = EngineConnectionError("ollama refused")

    result = CliRunner().invoke(cli, ["ask", "--agent", "", "Hello"])
    assert result.exit_code != 0

    snapshot = get_default_registry().snapshot()
    entry = next(m for m in snapshot["models"] if m["model"] == "test-model")
    assert entry["available"] is False
    assert entry["failures"] == 1
    assert "ollama refused" in entry["last_error"]
    assert entry["last_error"] != ""
    reset_default_registry(remove_snapshots=True)
