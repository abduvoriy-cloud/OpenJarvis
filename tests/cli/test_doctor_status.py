"""Tests for doctor integration with the runtime status registry."""

from __future__ import annotations

import json
import time

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.cli.doctor_cmd import (
    _check_status_registry,
    _check_verifier_health_rows,
)
from openjarvis.observability import status_registry as registry


def _rows_by_name(checks):
    return {check.name: check for check in checks}


def test_status_rows_map_states_and_never_claim_ok_for_unknown(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("OPENJARVIS_STATUS_PUBLISHER", raising=False)

    rows = _rows_by_name(_check_status_registry())
    assert len(rows) >= len(registry.COMPONENTS)
    for name, row in rows.items():
        assert name.startswith("Status: ")
        assert row.status == "warn"
        assert row.message.startswith("UNKNOWN")
    assert not (tmp_path / "home" / "status").exists()


def test_status_rows_reflect_published_states(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("OPENJARVIS_STATUS_PUBLISHER", raising=False)

    registry.publish_component("api", registry.READY, "server responding")
    registry.publish_component("ollama", registry.FAILED, "Ollama unreachable")
    registry.publish_component("memory", registry.STANDBY, "memory disabled")
    registry.publish_component("browser", registry.DEGRADED, "Playwright missing")

    rows = _rows_by_name(_check_status_registry())
    assert rows["Status: api"].status == "ok"
    assert rows["Status: api"].message.startswith("READY")
    assert rows["Status: ollama"].status == "fail"
    assert rows["Status: ollama"].message.startswith("FAILED")
    assert rows["Status: memory"].status == "warn"
    assert rows["Status: browser"].status == "warn"


def test_stale_status_reports_unknown_in_doctor(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("OPENJARVIS_STATUS_PUBLISHER", raising=False)

    registry.publish_component(
        "ollama",
        registry.READY,
        "ok",
        ttl=10.0,
        now=time.time() - 1000.0,
    )
    row = _rows_by_name(_check_status_registry())["Status: ollama"]
    assert row.status == "warn"
    assert row.message.startswith("UNKNOWN - stale")


def test_status_rows_omitted_when_publisher_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OPENJARVIS_STATUS_PUBLISHER", "0")
    assert _check_status_registry() == []


def test_verifier_rows_include_status_registry_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("OPENJARVIS_STATUS_PUBLISHER", raising=False)
    registry.publish_component("ollama", registry.READY, "ok")

    rows = _check_verifier_health_rows()
    assert rows
    assert any("status registry: ollama=READY" in (row.details or "") for row in rows)


def test_doctor_json_includes_status_rows_read_only(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    monkeypatch.delenv("OPENJARVIS_STATUS_PUBLISHER", raising=False)

    result = CliRunner().invoke(cli, ["doctor", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    status_rows = [row for row in payload if row["name"].startswith("Status: ")]
    assert len(status_rows) >= len(registry.COMPONENTS)
    assert all(row["status"] != "fail" for row in status_rows)
    assert not (home / "status").exists()
