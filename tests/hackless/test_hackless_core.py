"""HACKLESS scope guard + remediation cycle tests."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from openjarvis.hackless.core import (
    Assessment,
    Finding,
    Orchestrator,
    Scope,
    ScopeEntry,
    ScopeViolation,
)
from openjarvis.hackless.engines import RemediationEngine, VulnerabilityEngine
from openjarvis.security.types import ThreatLevel


def _scope(tmp_path: Path, owner: str = "lab-owner-confirmed") -> Scope:
    return Scope(
        entries=[
            ScopeEntry(kind="host", value="127.0.0.1"),
            ScopeEntry(kind="path", value="."),
        ],
        workspace_root=str(tmp_path),
        owner_confirmation=owner,
    )


def test_empty_scope_refuses_active_probes(tmp_path: Path) -> None:
    s = Scope(entries=[], workspace_root=str(tmp_path), owner_confirmation="x")
    with pytest.raises(ScopeViolation):
        s.check_host("127.0.0.1")


def test_missing_owner_confirmation_refuses(tmp_path: Path) -> None:
    s = _scope(tmp_path, owner="")
    with pytest.raises(ScopeViolation):
        s.check_host("127.0.0.1")


def test_expired_scope_refuses(tmp_path: Path) -> None:
    s = _scope(tmp_path)
    s.expires_at = time.time() - 10
    with pytest.raises(ScopeViolation):
        s.check_host("127.0.0.1")


def test_public_host_refused_even_when_listed(tmp_path: Path) -> None:
    s = Scope(
        entries=[ScopeEntry(kind="host", value="8.8.8.8")],
        workspace_root=str(tmp_path),
        owner_confirmation="ok",
    )
    with pytest.raises(ScopeViolation):
        s.check_host("8.8.8.8")


def test_path_escape_refused(tmp_path: Path) -> None:
    s = _scope(tmp_path)
    outside = tmp_path.parent / "outside.txt"
    with pytest.raises(ScopeViolation):
        s.allows_passive_path(outside)


def test_passive_workspace_scan_finds_secret(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text(
        "token = 'AKIAIOSFODNN7EXAMPLE'\n", encoding="utf-8"
    )
    a = Assessment(
        id="t1", created_at=time.time(), scope=_scope(tmp_path), target=str(tmp_path)
    )
    findings = VulnerabilityEngine().run(a)
    assert any(f.engine == "vulnerability" for f in findings)


def test_header_remediation_requires_approval_then_verifies(tmp_path: Path) -> None:
    a = Assessment(
        id="t2",
        created_at=time.time(),
        scope=_scope(tmp_path),
        target="http://127.0.0.1:8000/",
    )
    f = Finding(
        engine="web_api",
        title="Missing security header: x-frame-options",
        severity=ThreatLevel.MEDIUM,
        target="http://127.0.0.1:8000/",
        remediation_kind="header_add",
        remediation_payload={
            "url": "http://127.0.0.1:8000/",
            "header": "x-frame-options",
        },
    )
    a.add_finding(f)
    rem = RemediationEngine()
    with pytest.raises(ScopeViolation):
        rem.apply(a, f.fingerprint, f"approve:{f.fingerprint}")
    token = rem.approve(a, f.fingerprint)
    out = rem.apply(a, f.fingerprint, token)
    assert out["applied"] is True
    assert any(e.action == "remediate_header_add" for e in a.evidence)


def test_manual_remediation_never_auto_applies(tmp_path: Path) -> None:
    a = Assessment(id="t3", created_at=time.time(), scope=_scope(tmp_path))
    f = Finding(engine="defense", title="x", remediation_kind="manual")
    a.add_finding(f)
    rem = RemediationEngine()
    rem.approve(a, f.fingerprint)
    with pytest.raises(ScopeViolation):
        rem.apply(a, f.fingerprint, f"approve:{f.fingerprint}")


def test_orchestrator_isolates_engine_failure(tmp_path: Path) -> None:
    from openjarvis.hackless.engines import BaseEngine

    class Boom(BaseEngine):
        engine_id = "boom"
        kind = "intelligence"
        title = "Boom"

        def run(self, a):
            raise RuntimeError("kaboom")

    orch = Orchestrator()
    orch.register(Boom())
    a = orch.new_assessment(_scope(tmp_path))
    out = orch.run_cycle(a)
    assert out.status == "complete"
    assert any(e.action == "engine_error" for e in out.evidence)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
