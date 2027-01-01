"""Tier 2 OSS adapter tests: Trivy, nmap, OWASP ZAP; plus ClamAV parser."""

from __future__ import annotations

import json
import time
from pathlib import Path

import openjarvis.hackless.engines as engines
from openjarvis.hackless.core import Assessment, Scope, ScopeEntry
from openjarvis.hackless.engines import (
    AttackEngine,
    MalwareForensicsEngine,
    VulnerabilityEngine,
    WebApiEngine,
    _parse_clamscan_output,
    _parse_nmap_xml,
    _parse_trivy_report,
    _resolve_tool,
    _resolve_zap,
    _tool_available,
    _zap_risk_level,
)
from openjarvis.security.types import ThreatLevel


def _assessment(tmp_path: Path, permissions=None) -> Assessment:
    scope = Scope(
        entries=[
            ScopeEntry(kind="host", value="127.0.0.1"),
            ScopeEntry(kind="path", value="."),
        ],
        workspace_root=str(tmp_path),
        owner_confirmation="lab-owner-confirmed",
        permissions=permissions,
    )
    return Assessment(
        id="tier2",
        created_at=time.time(),
        scope=scope,
        target=str(tmp_path),
    )


def test_parse_trivy_report_dedupes_and_maps() -> None:
    raw = json.dumps(
        {
            "Results": [
                {
                    "Target": "requirements.txt",
                    "Vulnerabilities": [
                        {
                            "VulnerabilityID": "CVE-1",
                            "PkgName": "flask",
                            "InstalledVersion": "0.12.2",
                            "FixedVersion": "1.0",
                            "Severity": "HIGH",
                            "Title": "flask vuln",
                        },
                        {
                            "VulnerabilityID": "CVE-1",
                            "PkgName": "flask",
                            "InstalledVersion": "0.12.2",
                            "FixedVersion": "1.0",
                            "Severity": "HIGH",
                            "Title": "flask vuln",
                        },
                        {
                            "VulnerabilityID": "CVE-2",
                            "PkgName": "requests",
                            "InstalledVersion": "2.19.0",
                            "Severity": "CRITICAL",
                        },
                    ],
                }
            ]
        }
    )
    items = _parse_trivy_report(raw)
    assert len(items) == 2
    assert {i["id"] for i in items} == {"CVE-1", "CVE-2"}
    assert _parse_trivy_report("not json") == []
    assert _parse_trivy_report("[]") == []


def test_parse_nmap_xml_open_ports() -> None:
    raw = """<?xml version="1.0"?>
    <nmaprun>
      <host>
        <ports>
          <port protocol="tcp" portid="8000">
            <state state="open"/>
            <service name="http" product="lab"/>
          </port>
          <port protocol="tcp" portid="80">
            <state state="closed"/>
          </port>
        </ports>
      </host>
    </nmaprun>
    """
    ports = _parse_nmap_xml(raw)
    assert len(ports) == 1
    assert ports[0]["port"] == 8000
    assert ports[0]["service"] == "http"
    assert _parse_nmap_xml("<not-xml") == []


def test_zap_risk_level() -> None:
    assert _zap_risk_level("High") is ThreatLevel.HIGH
    assert _zap_risk_level("Medium") is ThreatLevel.MEDIUM
    assert _zap_risk_level("Low") is ThreatLevel.LOW
    assert _zap_risk_level("Informational") is None


def test_parse_clamscan_output() -> None:
    raw = (
        "C:\\lab\\evil.ps1: Win.Test.EICAR_HDB-1 FOUND\n"
        "\n----------- SCAN SUMMARY -----------\n"
    )
    pairs = _parse_clamscan_output(raw)
    assert pairs == [("C:\\lab\\evil.ps1", "Win.Test.EICAR_HDB-1")]
    assert _parse_clamscan_output("") == []


def test_trivy_requires_tools_execute_permission(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        engines, "_resolve_tool", lambda name: "trivy" if name == "trivy" else None
    )
    (tmp_path / "requirements.txt").write_text("requests==2.19.0\n", encoding="utf-8")
    a = _assessment(tmp_path, permissions=("filesystem.read",))
    findings = VulnerabilityEngine()._trivy_scan(a, tmp_path)
    assert findings == []
    skipped = [e for e in a.evidence if e.action == "trivy_skipped"]
    assert skipped and "permission denied" in skipped[0].detail


def test_nmap_requires_tools_execute_permission(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        engines, "_resolve_tool", lambda name: "nmap" if name == "nmap" else None
    )
    a = _assessment(tmp_path, permissions=("filesystem.read",))
    findings = AttackEngine()._nmap_scan(a, "127.0.0.1", set())
    assert findings == []
    skipped = [e for e in a.evidence if e.action == "nmap_skipped"]
    assert skipped and "permission denied" in skipped[0].detail


def test_zap_requires_tools_execute_permission(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        engines,
        "_resolve_zap",
        lambda: ("java", "zap.jar", str(tmp_path)),
    )
    a = _assessment(tmp_path, permissions=("filesystem.read",))
    findings = WebApiEngine()._zap_baseline(a, "http://127.0.0.1:9/")
    assert findings == []
    skipped = [e for e in a.evidence if e.action == "zap_skipped"]
    assert skipped and "permission denied" in skipped[0].detail


def test_clamscan_resolver_alias() -> None:
    local = Path.home() / ".openjarvis" / "tools" / "clamav" / "clamscan.exe"
    if local.is_file():
        assert _resolve_tool("clamscan") is not None


def test_clamscan_adapter_maps_infected_output(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "evil.ps1").write_text("hello", encoding="utf-8")
    fake_out = f"{tmp_path / 'evil.ps1'}: Win.Test.EICAR_HDB-1 FOUND\n"
    monkeypatch.setattr(
        engines,
        "_resolve_tool",
        lambda name: str(tmp_path / "clamscan.exe") if name == "clamscan" else None,
    )
    monkeypatch.setattr(engines, "_run_tool", lambda cmd, **kwargs: (False, fake_out))
    a = _assessment(tmp_path)
    findings = MalwareForensicsEngine().run(a)
    assert any(f.title.startswith("ClamAV: Win.Test.EICAR_HDB-1") for f in findings)
    assert any(
        e.action == "clamscan_scan" and "infected=1" in e.detail for e in a.evidence
    )


def test_tier2_tool_availability_consistent() -> None:
    assert _tool_available("zap") == (_resolve_zap() is not None)
    assert _tool_available("trivy") == (_resolve_tool("trivy") is not None)
    assert _tool_available("nmap") == (_resolve_tool("nmap") is not None)
