"""Tests for the extra HACKLESS UI-support APIs (tools, scope, summaries)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.hackless.plugins import PluginRegistry
from openjarvis.hackless.tools_inventory import (
    build_tool_inventory,
    clear_tool_cache,
)
from openjarvis.server.hackless_routes import router


def _client() -> TestClient:
    mini = FastAPI()
    mini.include_router(router)
    return TestClient(mini, raise_server_exceptions=False)


def test_scope_validate_reports_inactive_public_and_path_scopes(tmp_path: Path) -> None:
    client = _client()

    inactive = client.post(
        "/v1/hackless/scope/validate",
        json={"target": "http://127.0.0.1:8765/"},
    ).json()
    assert inactive["active"] is False
    assert inactive["target_ok"] is False
    assert any("owner confirmation" in w.lower() for w in inactive["warnings"])

    active = client.post(
        "/v1/hackless/scope/validate",
        json={
            "target": "http://127.0.0.1:8765/",
            "owner_confirmation": "lab-owner",
            "scope_entries": [{"kind": "host", "value": "127.0.0.1"}],
        },
    ).json()
    assert active["active"] is True
    assert active["target_ok"] is True
    assert active["target_kind"] == "url"
    assert "network.active" in active["permissions"]
    assert "tools.execute" in active["permissions"]

    url_prefix = client.post(
        "/v1/hackless/scope/validate",
        json={
            "target": "http://127.0.0.1:8765/api/health",
            "owner_confirmation": "lab-owner",
            "scope_entries": [
                {"kind": "url_prefix", "value": "http://127.0.0.1:8765/"}
            ],
        },
    ).json()
    assert url_prefix["target_ok"] is True
    assert url_prefix["target_reason"] == ""

    url_prefix_sibling = client.post(
        "/v1/hackless/scope/validate",
        json={
            "target": "http://127.0.0.1:8765/api",
            "owner_confirmation": "lab-owner",
            "scope_entries": [
                {"kind": "url_prefix", "value": "http://127.0.0.1:8765/admin"}
            ],
        },
    ).json()
    assert url_prefix_sibling["target_ok"] is False

    url_prefix_port = client.post(
        "/v1/hackless/scope/validate",
        json={
            "target": "http://127.0.0.1:9999/admin",
            "owner_confirmation": "lab-owner",
            "scope_entries": [
                {"kind": "url_prefix", "value": "http://127.0.0.1:8765/admin"}
            ],
        },
    ).json()
    assert url_prefix_port["target_ok"] is False

    refused = client.post(
        "/v1/hackless/scope/validate",
        json={
            "target": "http://8.8.8.8/",
            "owner_confirmation": "owner",
            "scope_entries": [{"kind": "host", "value": "8.8.8.8"}],
        },
    ).json()
    assert refused["target_ok"] is False
    assert "Refused" in refused["target_reason"]
    assert any("not a loopback" in w for w in refused["warnings"])

    outside = client.post(
        "/v1/hackless/scope/validate",
        json={
            "target": "http://127.0.0.2:8765/",
            "owner_confirmation": "owner",
            "scope_entries": [{"kind": "host", "value": "127.0.0.1"}],
        },
    ).json()
    assert outside["target_ok"] is False

    workspace = client.post(
        "/v1/hackless/scope/validate",
        json={
            "target": "",
            "workspace_root": str(tmp_path),
            "owner_confirmation": "owner",
            "scope_entries": [{"kind": "path", "value": "."}],
        },
    ).json()
    assert workspace["target_kind"] == "workspace"
    assert workspace["target_ok"] is True
    assert "filesystem.read" in workspace["permissions"]

    bad_cidr = client.post(
        "/v1/hackless/scope/validate",
        json={
            "owner_confirmation": "owner",
            "scope_entries": [{"kind": "cidr", "value": "not-a-cidr"}],
        },
    ).json()
    assert bad_cidr["entries_error"]


def test_assessment_summaries_include_severity_and_timestamps() -> None:
    client = _client()
    created = client.post(
        "/v1/hackless/assessments",
        json={
            "target": "http://127.0.0.1:9/",
            "workspace_root": ".",
            "owner_confirmation": "owner",
            "scope_entries": [{"kind": "host", "value": "127.0.0.1"}],
            "engine_ids": ["ai_security"],
        },
    )
    assert created.status_code == 200
    aid = created.json()["id"]
    listing = client.get("/v1/hackless/assessments").json()["assessments"]
    match = next(item for item in listing if item["id"] == aid)
    assert isinstance(match["created_at"], float)
    assert isinstance(match["updated_at"], float)
    assert set(match["severity_counts"]) >= {"critical", "high", "medium", "low"}
    assert isinstance(match["engines"], list)
    assert isinstance(match["evidence_head"], str) and match["evidence_head"]


def test_tools_inventory_uses_real_resolvers_and_is_honest(
    tmp_path: Path, monkeypatch
) -> None:
    import openjarvis.hackless.engines as engines_mod

    fake_nmap = tmp_path / "nmap.exe"
    fake_nmap.write_bytes(b"")
    fake_jar = tmp_path / "zap-2.17.1.jar"
    fake_jar.write_bytes(b"")
    fake_java = tmp_path / "java.exe"
    fake_java.write_bytes(b"")

    monkeypatch.setattr(
        engines_mod,
        "_resolve_tool",
        lambda name: str(fake_nmap) if name == "nmap" else None,
    )
    monkeypatch.setattr(
        engines_mod,
        "_resolve_zap",
        lambda: (str(fake_java), str(fake_jar), str(tmp_path)),
    )
    clear_tool_cache()
    try:
        inv = build_tool_inventory(None)
        by_name = {t["name"]: t for t in inv["tools"]}
        assert by_name["nmap"]["available"] is True
        assert by_name["nmap"]["path"] == str(fake_nmap)
        assert by_name["zap"]["available"] is True
        assert by_name["zap"]["version"] == "2.17.1"
        assert by_name["trivy"]["available"] is False
        assert by_name["trivy"]["version"] is None
        assert "trivy" in inv["unavailable"]
        assert inv["tools_dir"]
    finally:
        clear_tool_cache()

    # Endpoint returns the same structured payload.
    resp = _client().get("/v1/hackless/tools")
    assert resp.status_code == 200
    payload = resp.json()
    assert "tools" in payload and "unavailable" in payload


def test_python_tools_read_version_from_metadata_without_cli_probe(
    monkeypatch,
) -> None:
    import sys

    import openjarvis.hackless.engines as engines_mod
    import openjarvis.hackless.tools_inventory as ti

    script = str(Path(sys.executable))
    monkeypatch.setattr(
        engines_mod,
        "_resolve_tool",
        lambda name: script if name in {"semgrep", "pip-audit"} else None,
    )
    monkeypatch.setattr(
        ti.importlib.metadata, "version", lambda name: "9.9.9"
    )

    real_first_line = ti._first_line

    def _guarded(command, *args, **kwargs):
        first = str(command[0]).lower()
        if first.endswith(("semgrep.exe", "semgrep", "pip-audit.exe", "pip-audit")):
            raise AssertionError("CLI version probe should not run for python tools")
        return real_first_line(command, *args, **kwargs)

    monkeypatch.setattr(ti, "_first_line", _guarded)
    clear_tool_cache()
    try:
        inv = build_tool_inventory(None)
    finally:
        clear_tool_cache()
    by_name = {t["name"]: t for t in inv["tools"]}
    assert by_name["semgrep"]["available"] is True
    assert by_name["semgrep"]["version"] == "9.9.9"
    assert by_name["pip-audit"]["available"] is True
    assert by_name["pip-audit"]["version"] == "9.9.9"


def test_plugins_listing_includes_integrity_and_diagnostics(tmp_path: Path) -> None:
    pdir = tmp_path / "plugins"
    pdir.mkdir()
    good = pdir / "sample_plugin.py"
    good.write_text(
        'PLUGIN_MANIFEST = {"id": "sample_plugin", "name": "Sample", '
        '"version": "1.0.0", "kind": "intelligence", "permissions": []}\n',
        encoding="utf-8",
    )
    (pdir / "broken.py").write_text("VALUE = 1\n", encoding="utf-8")
    reg = PluginRegistry(None, directory=pdir)
    listed = reg.list_plugins()
    assert len(listed) == 1
    assert listed[0]["sha256"]
    assert listed[0]["file_name"] == "sample_plugin.py"
    diagnostics = reg.diagnostics()
    assert any(item["file"] == "broken.py" for item in diagnostics)
    assert reg.directory == str(pdir)

    payload = _client().get("/v1/hackless/plugins").json()
    assert "directory" in payload and "diagnostics" in payload


def test_scope_validate_handles_json_body_errors() -> None:
    client = _client()
    resp = client.post(
        "/v1/hackless/scope/validate",
        content=json.dumps(["not", "an", "object"]),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422
