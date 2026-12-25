"""Installable mobile web client (PWA) served by the A2A HTTP app."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner
from fastapi.testclient import TestClient

from openjarvis.a2a.http import create_a2a_app
from openjarvis.a2a.protocol import AgentCard
from openjarvis.a2a.server import A2AServer
from openjarvis.a2a.web import WEB_HTML, icon_png, manifest_json
from openjarvis.cli.a2a_cmd import a2a

REPO = Path(__file__).resolve().parents[2]
TOKEN = "super-secret-node-token"


def _server(*, auth_token: str | None = None) -> A2AServer:
    return A2AServer(
        AgentCard(
            name="PWA Node",
            description="node with web client",
            url="http://node.local",
        ),
        handler=lambda text: f"echo:{text}",
        auth_token=auth_token,
    )


def _client(*, auth_token: str | None = None, web_enabled: bool = True) -> TestClient:
    return TestClient(
        create_a2a_app(_server(auth_token=auth_token), web_enabled=web_enabled)
    )


def test_root_serves_mobile_html_shell_without_leaking_token():
    client = _client(auth_token=TOKEN)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    html = resp.text
    assert 'name="viewport"' in html
    assert 'rel="manifest"' in html
    assert 'href="/manifest.webmanifest"' in html
    assert "/a2a/tasks" in html
    assert "serviceWorker" in html
    assert "loadToken" not in html  # implementation detail stays internal
    assert TOKEN not in html
    assert "Bearer" in html


def test_web_shell_is_public_while_tasks_stay_protected():
    client = _client(auth_token=TOKEN)
    assert client.get("/").status_code == 200
    assert client.get("/manifest.webmanifest").status_code == 200
    assert client.get("/sw.js").status_code == 200
    denied = client.post(
        "/a2a/tasks",
        json={"jsonrpc": "2.0", "id": "1", "method": "tasks/send",
              "params": {"input": "hi"}},
    )
    assert denied.status_code == 401


def test_web_form_payload_round_trips_to_completed_task():
    client = _client(auth_token=TOKEN)
    html = client.get("/").text
    # The client sends both `input` and the canonical message parts shape.
    assert "input: text" in html
    assert "parts: [{ text: text }]" in html
    resp = client.post(
        "/a2a/tasks",
        headers={"Authorization": f"Bearer {TOKEN}"},
        json={
            "jsonrpc": "2.0",
            "id": "web-1",
            "method": "tasks/send",
            "params": {
                "input": "salom",
                "message": {"role": "user", "parts": [{"text": "salom"}]},
            },
        },
    )
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["state"] == "completed"
    assert result["output"] == "echo:salom"


def test_manifest_is_installable_and_uses_node_card():
    client = _client()
    resp = client.get("/manifest.webmanifest")
    assert resp.status_code == 200
    assert "manifest+json" in resp.headers["content-type"]
    body = resp.json()
    assert body["name"] == "PWA Node"
    assert body["description"] == "node with web client"
    assert body["display"] == "standalone"
    assert body["start_url"] == "/"
    assert body["theme_color"] == "#0b1220"
    sizes = {icon["sizes"] for icon in body["icons"]}
    assert {"192x192", "512x512", "any"} <= sizes


def test_manifest_icons_are_served_as_png_and_svg():
    client = _client()
    svg = client.get("/icon.svg")
    assert svg.status_code == 200
    assert svg.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in svg.text

    for size in (192, 512):
        png = client.get(f"/icons/icon-{size}.png")
        assert png.status_code == 200
        assert png.headers["content-type"] == "image/png"
        assert png.content.startswith(b"\x89PNG\r\n\x1a\n")
        # IHDR starts at byte 8: length(4) + "IHDR"(4) + width(4) + height(4).
        assert int.from_bytes(png.content[16:20], "big") == size
        assert int.from_bytes(png.content[20:24], "big") == size

    assert client.get("/icons/icon-64.png").status_code == 404
    assert icon_png(192) is icon_png(192)  # cached


def test_service_worker_caches_shell_only_and_never_tasks():
    client = _client()
    resp = client.get("/sw.js")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["content-type"]
    assert resp.headers["service-worker-allowed"] == "/"
    js = resp.text
    assert '"/"' in js
    assert "/manifest.webmanifest" in js
    assert 'url.pathname.startsWith("/a2a/")' in js
    assert 'url.pathname.startsWith("/.well-known/")' in js
    assert 'request.method !== "GET"' in js
    assert "Authorization" not in js
    assert TOKEN not in js


def test_protocol_only_node_omits_web_client_routes():
    client = _client(web_enabled=False)
    assert client.get("/").status_code == 404
    assert client.get("/manifest.webmanifest").status_code == 404
    assert client.get("/sw.js").status_code == 404
    assert client.get("/icon.svg").status_code == 404
    assert client.get("/icons/icon-192.png").status_code == 404
    assert client.get("/.well-known/agent.json").status_code == 200


def test_manifest_json_matches_builder():
    payload = manifest_json("N", "D")
    assert '"name": "N"' in payload
    assert '"description": "D"' in payload


def test_serve_help_exposes_no_web_flag():
    result = CliRunner().invoke(a2a, ["serve", "--help"])
    assert result.exit_code == 0
    assert "--no-web" in result.output


def test_user_guide_documents_routes_and_pwa_limits():
    text = (REPO / "docs" / "user-guide" / "a2a.md").read_text(encoding="utf-8")
    for needle in (
        "GET /",
        "/manifest.webmanifest",
        "/sw.js",
        "/icon.svg",
        "/a2a/tasks",
        "--no-web",
        "jarvis a2a pair",
        "local storage",
        "never contain or cache",
    ):
        assert needle in text, needle
    nav = (REPO / "mkdocs.yml").read_text(encoding="utf-8")
    assert "user-guide/a2a.md" in nav
    # The HTML shell is static; it carries no token placeholder.
    assert "{{" not in WEB_HTML
