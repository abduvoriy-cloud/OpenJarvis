"""Tests for the ``GET /v1/status`` runtime status endpoint."""

from __future__ import annotations

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.observability import status_registry as registry  # noqa: E402


def _fake_probes():
    return {
        "ollama": lambda config=None, now=None: (
            registry.READY,
            "fake ollama",
            {"version": "test"},
        ),
        "memory": lambda config=None, now=None: (
            registry.STANDBY,
            "automatic memory disabled",
            {},
        ),
        "browser": lambda config=None, now=None: (
            registry.STANDBY,
            "no browser session",
            {},
        ),
        "vision": lambda config=None, now=None: (registry.READY, "ocr ok", {}),
        "wake": lambda config=None, now=None: (
            registry.UNKNOWN,
            "no wake session record",
            {},
        ),
    }


def _make_client(tmp_path, monkeypatch, *, fake_probes=True):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("OPENJARVIS_STATUS_PUBLISHER", raising=False)
    registry.reset_status_cache()
    if fake_probes:
        monkeypatch.setattr(registry, "_DEFAULT_PROBES", _fake_probes())

    from openjarvis.server.routes import router

    app = FastAPI()
    app.include_router(router)
    app.state.config = None
    return TestClient(app)


def test_status_returns_components_with_honest_overall(tmp_path, monkeypatch):
    client = _make_client(tmp_path, monkeypatch)
    response = client.get("/v1/status")
    assert response.status_code == 200
    payload = response.json()

    assert payload["schema_version"] == 1
    assert payload["publisher_enabled"] is True
    assert payload["overall"] == registry.UNKNOWN  # gui + wake are UNKNOWN
    components = {item["name"]: item for item in payload["components"]}
    assert components["api"]["state"] == registry.READY
    assert components["ollama"]["state"] == registry.READY
    assert components["memory"]["state"] == registry.STANDBY
    assert components["browser"]["state"] == registry.STANDBY
    assert components["vision"]["state"] == registry.READY
    assert components["gui"]["state"] == registry.UNKNOWN
    assert components["wake"]["state"] == registry.UNKNOWN
    for item in payload["components"]:
        assert {"name", "state", "reason", "updated_at", "ttl"} <= set(item)

    registry_dir = registry.registry_dir()
    assert (registry_dir / "api.json").exists()
    assert (registry_dir / "ollama.json").exists()
    # Pre-existing unrelated status files are never touched by this registry.
    assert not (registry_dir.parent / "browser_automation.json").exists()


def test_gui_source_publishes_gui_heartbeat(tmp_path, monkeypatch):
    client = _make_client(tmp_path, monkeypatch)
    response = client.get("/v1/status?source=gui")
    assert response.status_code == 200
    components = {item["name"]: item for item in response.json()["components"]}
    assert components["gui"]["state"] == registry.READY
    assert components["gui"]["ttl"] == registry.HEARTBEAT_TTL


def test_status_disabled_publisher_writes_nothing(tmp_path, monkeypatch):
    client = _make_client(tmp_path, monkeypatch)
    monkeypatch.setenv("OPENJARVIS_STATUS_PUBLISHER", "0")
    response = client.get("/v1/status?source=gui")
    assert response.status_code == 200
    payload = response.json()
    assert payload["publisher_enabled"] is False
    assert payload["overall"] == registry.UNKNOWN
    assert all(item["state"] == registry.UNKNOWN for item in payload["components"])
    assert not (tmp_path / "home" / "status").exists()


def test_status_snapshot_failure_returns_unknown_not_500(tmp_path, monkeypatch):
    client = _make_client(tmp_path, monkeypatch)

    def boom(*args, **kwargs):
        raise RuntimeError("snapshot failed")

    monkeypatch.setattr(registry, "status_snapshot", boom)
    response = client.get("/v1/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["overall"] == registry.UNKNOWN
    assert payload["components"] == []
    assert payload["error"] == "status_snapshot_unavailable"
