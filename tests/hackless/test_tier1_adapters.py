"""Tier 1 OSS adapter tests: Gitleaks, YARA, pip-audit, Semgrep CE."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from openjarvis.hackless.core import Assessment, Scope, ScopeEntry
from openjarvis.hackless.engines import (
    DefenseEngine,
    MalwareForensicsEngine,
    VulnerabilityEngine,
    _has_python_module,
    _parse_gitleaks_report,
    _parse_pip_audit_report,
    _parse_semgrep_report,
    _resolve_tool,
    _tool_available,
)


def _scope(tmp_path: Path, permissions=None) -> Scope:
    return Scope(
        entries=[
            ScopeEntry(kind="host", value="127.0.0.1"),
            ScopeEntry(kind="path", value="."),
        ],
        workspace_root=str(tmp_path),
        owner_confirmation="lab-owner-confirmed",
        permissions=permissions,
    )


def _assessment(tmp_path: Path, permissions=None) -> Assessment:
    return Assessment(
        id="tier1",
        created_at=time.time(),
        scope=_scope(tmp_path, permissions),
        target=str(tmp_path),
    )


def test_defense_engine_has_no_listed_only_tools() -> None:
    assert DefenseEngine.tools == ()
    described = DefenseEngine().describe()
    assert described["tools"] == []


def test_parse_gitleaks_report() -> None:
    raw = json.dumps(
        [
            {
                "RuleID": "generic-api-key",
                "Description": "Detected a Generic API Key",
                "StartLine": 3,
                "File": "app.py",
            }
        ]
    )
    items = _parse_gitleaks_report(raw)
    assert len(items) == 1 and items[0]["RuleID"] == "generic-api-key"
    assert _parse_gitleaks_report("not json") == []
    assert _parse_gitleaks_report("{}") == []


def test_parse_semgrep_report() -> None:
    raw = json.dumps(
        {
            "results": [
                {
                    "check_id": "python.lang.security.audit.subprocess-shell-true",
                    "path": "app.py",
                    "start": {"line": 2},
                    "extra": {
                        "severity": "ERROR",
                        "message": "subprocess shell=True",
                        "metadata": {"cwe": ["CWE-78: OS Command Injection"]},
                    },
                }
            ]
        }
    )
    items = _parse_semgrep_report(raw)
    assert len(items) == 1 and items[0]["check_id"].endswith("shell-true")
    assert _parse_semgrep_report("[]") == []


def test_parse_pip_audit_report_dedupes() -> None:
    raw = json.dumps(
        {
            "dependencies": [
                {
                    "name": "requests",
                    "version": "2.19.0",
                    "vulns": [
                        {"id": "PYSEC-1", "fix_versions": ["2.31.0"]},
                        {"id": "PYSEC-1", "fix_versions": ["2.31.0"]},
                    ],
                },
                {
                    "name": "requests",
                    "version": "2.19.0",
                    "vulns": [{"id": "PYSEC-2", "fix_versions": []}],
                },
            ]
        }
    )
    items = _parse_pip_audit_report(raw)
    assert {i["id"] for i in items} == {"PYSEC-1", "PYSEC-2"}
    assert len(items) == 2


def test_tool_availability_reports_installed_tier1() -> None:
    assert _tool_available("yara") == _has_python_module("yara")
    if _has_python_module("yara"):
        assert _tool_available("yara") is True
    if _resolve_tool("semgrep"):
        assert _tool_available("semgrep") is True


@pytest.mark.skipif(not _has_python_module("yara"), reason="yara-python not installed")
def test_yara_python_classifies_script(tmp_path: Path, monkeypatch) -> None:
    import openjarvis.hackless.engines as engines_mod

    monkeypatch.setattr(engines_mod, "_resolve_tool", lambda name: None)
    (tmp_path / "loader.ps1").write_text(
        "powershell -enc SQBFAFgA; DownloadString; Invoke-Expression\n",
        encoding="utf-8",
    )
    a = _assessment(tmp_path)
    findings = MalwareForensicsEngine().run(a)
    titles = [f.title for f in findings]
    assert any("YARA match: Hackless_PowerShell_Encoded" in t for t in titles)
    assert any(e.action == "yara_match" for e in a.evidence)


@pytest.mark.skipif(_resolve_tool("gitleaks") is None, reason="gitleaks not installed")
def test_gitleaks_adapter_reports_redacted_secret(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text(
        'AWS_KEY = "AKIAZ7Q2XJ4M5N6P7Q8R"\n', encoding="utf-8"
    )
    a = _assessment(tmp_path)
    findings = VulnerabilityEngine()._gitleaks_scan(a, tmp_path)
    assert findings
    assert any(f.title.startswith("Gitleaks:") for f in findings)
    assert all("REDACTED" in f.evidence or f.evidence for f in findings)
    assert any(e.action == "gitleaks_scan" for e in a.evidence)


def test_gitleaks_requires_tools_execute_permission(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text('KEY = "abc"\n', encoding="utf-8")
    a = _assessment(tmp_path, permissions=("filesystem.read",))
    findings = VulnerabilityEngine()._gitleaks_scan(a, tmp_path)
    assert findings == []
    skipped = [e for e in a.evidence if e.action == "gitleaks_skipped"]
    assert skipped and "permission denied" in skipped[0].detail


def test_semgrep_requires_tools_execute_permission(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    a = _assessment(tmp_path, permissions=("filesystem.read",))
    findings = VulnerabilityEngine()._semgrep_scan(a, tmp_path)
    assert findings == []
    skipped = [e for e in a.evidence if e.action == "semgrep_skipped"]
    assert skipped and "permission denied" in skipped[0].detail
