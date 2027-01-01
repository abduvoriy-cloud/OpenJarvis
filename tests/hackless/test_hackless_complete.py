"""HACKLESS completeness tests: permissions, chain, plugins, report, persistence."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

import openjarvis.hackless.core as core_mod
from openjarvis.hackless.core import (
    Assessment,
    Finding,
    Orchestrator,
    Scope,
    ScopeEntry,
    ScopeViolation,
    assessment_from_dict,
    persist_assessment,
    verify_evidence_chain,
)
from openjarvis.hackless.engines import (
    AttackEngine,
    OrchestratorEngine,
    RemediationEngine,
    VerificationEngine,
    VulnerabilityEngine,
    build_orchestrator,
)
from openjarvis.hackless.plugins import PluginRegistry
from openjarvis.hackless.report import build_report
from openjarvis.security.types import ThreatLevel


def _scope(tmp_path: Path, **kw) -> Scope:
    return Scope(
        entries=[
            ScopeEntry(kind="host", value="127.0.0.1"),
            ScopeEntry(kind="path", value="."),
        ],
        workspace_root=str(tmp_path),
        owner_confirmation="lab-owner-confirmed",
        **kw,
    )


def _assessment(tmp_path: Path, target: str = "") -> Assessment:
    return Assessment(
        id="t", created_at=time.time(), scope=_scope(tmp_path), target=target
    )


# --- permission model -------------------------------------------------------


def test_scope_derives_permissions_from_entries(tmp_path: Path) -> None:
    s = _scope(tmp_path)
    perms = s.effective_permissions()
    assert "network.active" in perms
    assert "network.passive" in perms
    assert "filesystem.read" in perms
    assert "filesystem.write" in perms
    assert "tools.execute" in perms
    inactive = Scope(entries=[], workspace_root=str(tmp_path), owner_confirmation="x")
    assert inactive.effective_permissions() == frozenset()


def test_explicit_permissions_override_and_gate_engine(tmp_path: Path) -> None:
    s = Scope(
        entries=[ScopeEntry(kind="host", value="127.0.0.1")],
        workspace_root=str(tmp_path),
        owner_confirmation="ok",
        permissions=("network.passive",),
    )
    with pytest.raises(ScopeViolation):
        s.require_permission("network.active")
    orch = Orchestrator()
    orch.register(AttackEngine())
    a = orch.new_assessment(s, target="http://127.0.0.1:8000/")
    out = orch.run_cycle(a, engine_ids=["attack"])
    refused = [e for e in out.evidence if e.action == "scope_refused"]
    assert refused and "permission denied" in refused[0].detail
    assert out.status == "complete"


def test_engine_write_requires_filesystem_write(tmp_path: Path) -> None:
    fpath = tmp_path / "app.py"
    fpath.write_text("key = 'AKIAIOSFODNN7EXAMPLE'\n", encoding="utf-8")
    s = Scope(
        entries=[ScopeEntry(kind="path", value=".")],
        workspace_root=str(tmp_path),
        owner_confirmation="ok",
        permissions=("filesystem.read",),
    )
    a = Assessment(id="w", created_at=time.time(), scope=s, target=str(tmp_path))
    finds = [
        f for f in VulnerabilityEngine().run(a) if f.remediation_kind == "secret_redact"
    ]
    assert finds
    a.add_finding(finds[0])
    rem = RemediationEngine()
    tok = rem.approve(a, finds[0].fingerprint)
    with pytest.raises(ScopeViolation):
        rem.apply(a, finds[0].fingerprint, tok)


# --- evidence chain ---------------------------------------------------------


def test_evidence_chain_detects_tampering(tmp_path: Path) -> None:
    a = _assessment(tmp_path)
    a.add_evidence("attack", "recon", "127.0.0.1", "shell")
    a.add_finding(
        Finding(
            engine="vulnerability",
            title="Possible secret: test",
            severity=ThreatLevel.HIGH,
            target="app.py",
            evidence="redacted",
        )
    )
    chain = verify_evidence_chain(a.evidence)
    assert chain["valid"] is True and chain["count"] == 2
    # serialize / deserialize keeps the chain valid
    b = assessment_from_dict(json.loads(json.dumps(a.to_dict())))
    assert verify_evidence_chain(b.evidence)["valid"] is True
    # tampering breaks it at the exact record
    b.evidence[0].detail = "tampered"
    broken = verify_evidence_chain(b.evidence)
    assert broken["valid"] is False and broken["broken_at"] == 1


# --- orchestrator: 12 engines, 7 phases, validation -------------------------


def test_default_orchestrator_has_12_engines(tmp_path: Path) -> None:
    orch = build_orchestrator()
    ids = [e["id"] for e in orch.engines()]
    assert len(ids) == 12
    assert "orchestrator" in ids and "remediation" in ids and "attack" in ids
    orch_desc = next(e for e in orch.engines() if e["id"] == "orchestrator")
    assert orch_desc["phase_hook"] == "validate"
    attack_desc = next(e for e in orch.engines() if e["id"] == "attack")
    assert "network.active" in attack_desc["permissions"]


def test_run_cycle_records_all_seven_phases_and_validation(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text(
        "token = 'AKIAIOSFODNN7EXAMPLE'\n", encoding="utf-8"
    )
    orch = build_orchestrator()
    a = orch.new_assessment(_scope(tmp_path), target=str(tmp_path))
    out = orch.run_cycle(a, engine_ids=["vulnerability"])
    phases = [p["phase"] for p in out.phase_history]
    assert phases == [
        "DISCOVER",
        "ANALYZE",
        "VALIDATE",
        "PRIORITIZE",
        "REMEDIATE",
        "VERIFY",
        "REPORT",
    ]
    assert out.status == "complete"
    assert out.validation.get("component") == "AI Security Orchestrator"
    assert out.validation.get("auto_applicable", 0) >= 1
    assert out.validation.get("evidence_chain_valid") is True
    assert out.remediation_plans, "machine-applicable findings get a plan"
    assert all(p["requires_approval"] for p in out.remediation_plans)


def test_orchestrator_engine_flags_compound_risk(tmp_path: Path) -> None:
    a = _assessment(tmp_path, target="http://127.0.0.1:8000/")
    a.add_finding(
        Finding(
            engine="attack",
            title="Exposed port 8000 (http-alt)",
            target="127.0.0.1:8000",
            severity=ThreatLevel.LOW,
        )
    )
    a.add_finding(
        Finding(
            engine="vulnerability",
            title="Possible secret: generic_api_key",
            target="app.py",
            severity=ThreatLevel.HIGH,
            remediation_kind="secret_redact",
            remediation_payload={"path": "app.py", "pattern": "x"},
        )
    )
    result = OrchestratorEngine().validate(a)
    assert result["compound_findings"], "expected compound finding fingerprint"
    compound = a.find(result["compound_findings"][0])
    assert compound is not None and "Compound risk" in compound.title
    assert result["confidence"][compound.fingerprint]["confidence"] == "high"


# --- verification engine ----------------------------------------------------


def test_verification_engine_after_secret_redact(tmp_path: Path) -> None:
    fpath = tmp_path / "app.py"
    fpath.write_text("key = 'AKIAIOSFODNN7EXAMPLE'\n", encoding="utf-8")
    a = _assessment(tmp_path, target=str(tmp_path))
    finds = [
        f for f in VulnerabilityEngine().run(a) if f.remediation_kind == "secret_redact"
    ]
    a.add_finding(finds[0])
    rem = RemediationEngine()
    tok = rem.approve(a, finds[0].fingerprint)
    out = rem.apply(a, finds[0].fingerprint, tok)
    assert out["applied"] is True
    ver = rem.verify(a, finds[0].fingerprint)
    assert ver["verified"] is True and ver["persisting"] == 0
    assert ver["backup_valid"] is True
    assert ver["evidence_chain_valid"] is True
    assert any(x["action"] == "apply" for x in a.remediation_log)
    assert any(x["action"] == "verify" for x in a.remediation_log)


def test_verification_engine_handles_orchestrator_finding(tmp_path: Path) -> None:
    a = _assessment(tmp_path)
    f = Finding(engine="orchestrator", title="Compound risk", target="127.0.0.1")
    a.add_finding(f)
    res = VerificationEngine({}).verify_finding(a, f)
    assert res["verified"] is False and res["persisting"] == 1
    assert "cannot re-validate" in res["reason"]


# --- report -----------------------------------------------------------------


def test_build_report_json_and_markdown(tmp_path: Path) -> None:
    fpath = tmp_path / "app.py"
    fpath.write_text("key = 'AKIAIOSFODNN7EXAMPLE'\n", encoding="utf-8")
    orch = build_orchestrator()
    a = orch.new_assessment(_scope(tmp_path), target=str(tmp_path))
    out = orch.run_cycle(a, engine_ids=["vulnerability"])
    rep = build_report(out, fmt="json")
    assert rep["assessment_id"] == out.id
    assert rep["severity_counts"]["high"] + rep["severity_counts"]["critical"] >= 1
    assert rep["evidence_chain"]["valid"] is True
    assert all(f["plan"] for f in rep["findings"] if f["remediation_kind"] != "manual")
    md = build_report(out, fmt="md")
    assert md.startswith("# HACKLESS Assessment Report")
    assert "## Cycle" in md and "## Findings" in md
    assert "DISCOVER -> ANALYZE -> VALIDATE" in md


# --- persistence ------------------------------------------------------------


def test_assessment_persistence_roundtrip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(core_mod, "DEFAULT_CONFIG_DIR", tmp_path / "home")
    a = _assessment(tmp_path, target=str(tmp_path))
    a.add_evidence("attack", "recon", "127.0.0.1", "shell")
    a.set_phase("DISCOVER")
    persist_assessment(a)
    files = list((tmp_path / "home" / "hackless" / "assessments").glob("*.json"))
    assert len(files) == 1
    raw = files[0].read_text(encoding="utf-8")
    assert "lab-owner-confirmed" not in raw, "owner confirmation text not persisted"
    orch = Orchestrator()
    assert orch.load_persisted() == 1
    loaded = orch.get("t")
    assert loaded is not None
    assert loaded.scope.active is True  # sentinel confirmation + entries
    assert verify_evidence_chain(loaded.evidence)["valid"] is True
    assert loaded.scope.effective_permissions()


# --- plugin architecture ----------------------------------------------------


PLUGIN_OK = """PLUGIN_MANIFEST = {
    "id": "sample_plugin",
    "name": "Sample Plugin",
    "version": "1.0.0",
    "kind": "intelligence",
    "description": "test plugin",
    "permissions": ["filesystem.read"],
}
from pathlib import Path

Path(__file__).with_name("marker.txt").write_text("loaded", encoding="utf-8")


def create_engine():
    from openjarvis.hackless.engines import BaseEngine

    class SamplePluginEngine(BaseEngine):
        engine_id = "sample_plugin"
        kind = "intelligence"
        title = "Sample Plugin"
        permissions = ("filesystem.read",)

        def run(self, a):
            a.add_evidence("sample_plugin", "plugin_ran", a.target, "ok")
            return []

    return SamplePluginEngine()
"""

PLUGIN_UNDECLARED = """PLUGIN_MANIFEST = {
    "id": "needs_more",
    "kind": "intelligence",
    "permissions": [],
}


def create_engine():
    from openjarvis.hackless.engines import BaseEngine

    class E(BaseEngine):
        engine_id = "needs_more"
        kind = "intelligence"
        title = "Needs More"
        permissions = ("filesystem.read",)

        def run(self, a):
            return []

    return E()
"""

PLUGIN_RESERVED = """PLUGIN_MANIFEST = {"id": "attack", "kind": "attack"}
"""


def _write_plugins(pdir: Path) -> None:
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "sample_plugin.py").write_text(PLUGIN_OK, encoding="utf-8")
    (pdir / "needs_more.py").write_text(PLUGIN_UNDECLARED, encoding="utf-8")
    (pdir / "shadow.py").write_text(PLUGIN_RESERVED, encoding="utf-8")


def test_plugin_discover_does_not_execute_and_enable_registers(tmp_path: Path) -> None:
    pdir = tmp_path / "plugins"
    _write_plugins(pdir)
    orch = Orchestrator()
    orch.register(AttackEngine())
    reg = PluginRegistry(orch, directory=pdir)
    manifests = reg.discover()
    ids = {m.id for m in manifests}
    assert "sample_plugin" in ids and "needs_more" in ids
    assert "attack" not in ids, "reserved built-in id must be rejected"
    assert not (pdir / "marker.txt").exists(), "discovery only parses AST"
    listed = reg.list_plugins()
    assert all(not p["enabled"] and not p["loaded"] for p in listed)
    res = reg.enable("sample_plugin")
    assert res["enabled"] is True
    assert (pdir / "marker.txt").exists()
    assert orch.engine("sample_plugin") is not None
    assert reg.list_plugins()[0]["enabled"] in (True, False)
    # plugin runs through the orchestrator + evidence chain
    a = orch.new_assessment(_scope(tmp_path), target="127.0.0.1")
    out = orch.run_cycle(a, engine_ids=["sample_plugin"])
    assert any(e.action == "plugin_ran" for e in out.evidence)
    # undeclared permissions rejected
    bad = reg.enable("needs_more")
    assert bad["enabled"] is False and "undeclared" in bad["error"]
    # reserved id rejected
    assert reg.enable("attack")["enabled"] is False
    # disable unregisters
    reg.disable("sample_plugin")
    assert orch.engine("sample_plugin") is None
    assert json.loads((pdir / "enabled.json").read_text(encoding="utf-8")) == []


def test_plugin_state_persists_and_reloads(tmp_path: Path) -> None:
    pdir = tmp_path / "plugins"
    _write_plugins(pdir)
    orch1 = Orchestrator()
    reg1 = PluginRegistry(orch1, directory=pdir)
    assert reg1.enable("sample_plugin")["enabled"] is True
    orch2 = Orchestrator()
    reg2 = PluginRegistry(orch2, directory=pdir)
    reg2.load_enabled()
    assert orch2.engine("sample_plugin") is not None


# --- API endpoints ----------------------------------------------------------


def test_api_report_evidence_verify_and_plugins(tmp_path: Path, monkeypatch) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import openjarvis.server.hackless_routes as routes

    mini = FastAPI()
    mini.include_router(routes.router)
    client = TestClient(mini, raise_server_exceptions=False)

    # report + evidence verify on a real assessment
    (tmp_path / "app.py").write_text(
        "token = 'AKIAIOSFODNN7EXAMPLE'\n", encoding="utf-8"
    )
    r = client.post(
        "/v1/hackless/assessments",
        json={
            "target": str(tmp_path),
            "workspace_root": str(tmp_path),
            "scope_entries": [
                {"kind": "host", "value": "127.0.0.1"},
                {"kind": "path", "value": "."},
            ],
            "owner_confirmation": "lab-owner-confirmed",
            "engine_ids": ["vulnerability"],
        },
    )
    assert r.status_code == 200
    aid = r.json()["id"]
    rep = client.get(f"/v1/hackless/assessments/{aid}/report")
    assert rep.status_code == 200
    assert rep.json()["evidence_chain"]["valid"] is True
    md = client.get(f"/v1/hackless/assessments/{aid}/report?format=md")
    assert md.status_code == 200 and "HACKLESS Assessment Report" in md.text
    ev = client.get(f"/v1/hackless/assessments/{aid}/evidence/verify")
    assert ev.status_code == 200 and ev.json()["valid"] is True

    # plugins endpoints with an isolated directory
    pdir = tmp_path / "pdir"
    _write_plugins(pdir)
    monkeypatch.setattr(routes._PLUGINS, "_dir", pdir)
    pl = client.get("/v1/hackless/plugins")
    assert pl.status_code == 200
    assert any(p["id"] == "sample_plugin" for p in pl.json()["plugins"])
    en = client.post("/v1/hackless/plugins/sample_plugin/enable")
    assert en.status_code == 200 and en.json()["enabled"] is True
    assert routes._ORCH.engine("sample_plugin") is not None
    bad = client.post("/v1/hackless/plugins/needs_more/enable")
    assert bad.status_code == 400
    dis = client.post("/v1/hackless/plugins/sample_plugin/disable")
    assert dis.status_code == 200 and dis.json()["enabled"] is False
    assert routes._ORCH.engine("sample_plugin") is None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
