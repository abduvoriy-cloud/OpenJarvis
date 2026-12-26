"""Tests for the standalone JARVIS HUD page served at ``GET /hud``."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="fastapi required for server route tests")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server.hud_routes import router as hud_router  # noqa: E402


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(hud_router)
    return TestClient(app)


def test_hud_page_is_served_as_html() -> None:
    response = _client().get("/hud")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "no-store" in response.headers.get("cache-control", "")


def test_hud_page_uses_light_blue_palette() -> None:
    html = _client().get("/hud").text

    for colour in ("#6fe7ff", "#dcfaff", "#2f9cff"):
        assert colour in html.lower()
    # The HUD must not have drifted back to the old amber/gold palette.
    for warm in ("#ff9d00", "#ffb000", "#ffc94d"):
        assert warm not in html.lower()


def test_hud_page_talks_to_server_apis_and_wake_mode() -> None:
    html = _client().get("/hud").text

    assert "/v1/chat/completions" in html
    assert "/v1/live-status" in html
    assert "/v1/info" in html
    assert 'params.get("wake") === "1"' in html
    assert "SpeechRecognition" in html


def test_hud_route_is_hidden_from_openapi_schema() -> None:
    app = FastAPI()
    app.include_router(hud_router)

    schema = TestClient(app).get("/openapi.json").json()

    assert "/hud" not in schema.get("paths", {})
