"""Tests for the read-only unified resource snapshot endpoint."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.core.config import JarvisConfig  # noqa: E402
from openjarvis.server.app import create_app  # noqa: E402
from openjarvis.system.resource_manager import reset_resource_manager  # noqa: E402


def _engine():
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    return engine


def _config():
    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False
    return cfg


def test_resources_endpoint_returns_unified_snapshot(monkeypatch):
    monkeypatch.setenv("OPENJARVIS_DISABLE_GPU_PROBE", "1")
    # The suite pins the floor to 0 so host RAM does not affect unrelated
    # tests; this endpoint test asserts the shipped default policy.
    monkeypatch.setenv("OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB", "1024")
    reset_resource_manager()
    try:
        app = create_app(_engine(), "test-model", config=_config())
        client = TestClient(app)
        response = client.get("/v1/resources")
        assert response.status_code == 200
        payload = response.json()
        assert payload["schema_version"] == 1
        assert payload["pressure"] in {"low", "moderate", "high", "unknown"}
        for section in ("cpu", "memory", "vram", "concurrency", "policy"):
            assert section in payload
        assert payload["vram"]["source"] == "disabled"
        assert payload["concurrency"]["limit"] == payload["policy"]["max_parallel"]
        assert payload["policy"]["min_free_ram_mb"] == 1024

        refreshed = client.get("/v1/resources?refresh=true")
        assert refreshed.status_code == 200
        assert refreshed.json()["schema_version"] == 1
    finally:
        reset_resource_manager()
