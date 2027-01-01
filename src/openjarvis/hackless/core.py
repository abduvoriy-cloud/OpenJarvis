"""HACKLESS core: scope guard, evidence, findings, orchestrator.

Dependency-light by design (stdlib + existing security primitives) so the
platform stays fast and auditable on the reference laptop.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from openjarvis.core.config import DEFAULT_CONFIG_DIR
from openjarvis.security.types import ThreatLevel


def _now() -> float:
    return time.time()


def _sev_rank(level: Any) -> int:
    order = {
        ThreatLevel.LOW: 0,
        ThreatLevel.MEDIUM: 1,
        ThreatLevel.HIGH: 2,
        ThreatLevel.CRITICAL: 3,
    }
    key = level if isinstance(level, ThreatLevel) else None
    if key is None:
        try:
            key = ThreatLevel(str(level).lower())
        except Exception:
            return 1
    return order[key]


class EngineKind(str, Enum):
    ATTACK = "attack"
    DEFENSE = "defense"
    AI_SECURITY = "ai_security"
    INTELLIGENCE = "intelligence"
    ORCHESTRATOR = "orchestrator"


class ScopeViolation(ValueError):
    """Raised when an action falls outside the approved lab scope."""


_LOCAL_SUFFIXES = (".localhost", ".local", ".test", ".internal", ".lan")


def _is_private_or_local_host(host: str) -> bool:
    h = (host or "").strip().lower().strip("[]")
    if not h or h == "localhost":
        return True
    if h.endswith(_LOCAL_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return "." not in h
    return bool(ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved)


@dataclass(slots=True)
class ScopeEntry:
    """One allow-listed lab target."""

    kind: str
    value: str
    ports: Tuple[int, ...] = ()

    def matches_host(self, host: str) -> bool:
        h = (host or "").strip().lower()
        v = self.value.strip().lower()
        if self.kind in ("host", "ip"):
            return h == v
        if self.kind == "cidr":
            try:
                return ipaddress.ip_address(h) in ipaddress.ip_network(v, strict=False)
            except ValueError:
                return False
        if self.kind == "domain":
            return h == v or h.endswith("." + v.lstrip("."))
        return False

    def matches_url(self, url: str) -> bool:
        p = urlparse(url)
        host = p.hostname or ""
        if self.kind == "url_prefix":
            return url.startswith(self.value) and self.matches_host(host)
        return self.matches_host(host)

    def matches_path(self, path: Path, root: Path) -> bool:
        if self.kind != "path":
            return False
        try:
            raw = Path(self.value)
            target = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
            resolved = path.resolve()
            return resolved == target or target in resolved.parents
        except Exception:
            return False

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "value": self.value, "ports": list(self.ports)}


@dataclass(slots=True)
class Scope:
    """Explicit lab allow-list. Empty scope refuses everything active."""

    entries: List[ScopeEntry] = field(default_factory=list)
    workspace_root: str = ""
    owner_confirmation: str = ""
    expires_at: float = 0.0

    @property
    def active(self) -> bool:
        return (
            bool(self.entries)
            and bool(self.owner_confirmation.strip())
            and (self.expires_at <= 0 or self.expires_at > _now())
        )

    def require_active(self) -> None:
        if not self.active:
            raise ScopeViolation(
                "HACKLESS scope is not active: entries and owner_confirmation "
                "are required and the scope must not be expired."
            )

    def _root(self) -> Path:
        return Path(self.workspace_root or ".").resolve()

    def check_host(self, host: str, *, port: Optional[int] = None) -> None:
        self.require_active()
        if not _is_private_or_local_host(host):
            raise ScopeViolation(
                f"Refused non-lab host {host!r}: HACKLESS probes loopback/LAN/"
                f"lab targets only."
            )
        for e in self.entries:
            if e.matches_host(host) and (
                port is None or not e.ports or port in e.ports
            ):
                return
        raise ScopeViolation(f"Host {host!r} is outside the approved HACKLESS scope.")

    def check_url(self, url: str, *, port: Optional[int] = None) -> None:
        self.require_active()
        p = urlparse(url)
        if p.scheme not in ("http", "https"):
            raise ScopeViolation(
                f"Unsupported URL scheme {p.scheme!r}: http/https only."
            )
        host = p.hostname or ""
        check_port = (
            port
            if port is not None
            else (p.port or (443 if p.scheme == "https" else 80))
        )
        if not _is_private_or_local_host(host):
            raise ScopeViolation(f"Refused non-lab URL host {host!r}.")
        for e in self.entries:
            if e.matches_url(url) and (not e.ports or check_port in e.ports):
                return
        raise ScopeViolation(f"URL {url!r} is outside the approved HACKLESS scope.")

    def check_path(self, path: Path) -> Path:
        self.require_active()
        root = self._root()
        resolved = path.resolve() if path.is_absolute() else (root / path).resolve()
        if resolved != root and root not in resolved.parents:
            raise ScopeViolation(
                f"Path {resolved} escapes the approved workspace root."
            )
        for e in self.entries:
            if e.matches_path(resolved, root):
                return resolved
        raise ScopeViolation(
            f"Path {resolved} is outside the approved HACKLESS scope entries."
        )

    def allows_passive_path(self, path: Path) -> Path:
        root = self._root()
        resolved = path.resolve() if path.is_absolute() else (root / path).resolve()
        if resolved != root and root not in resolved.parents:
            raise ScopeViolation(
                f"Path {resolved} escapes the approved workspace root."
            )
        return resolved

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entries": [e.to_dict() for e in self.entries],
            "workspace_root": self.workspace_root,
            "active": self.active,
            "expires_at": self.expires_at,
            "owner_confirmation_set": bool(self.owner_confirmation.strip()),
        }


@dataclass(slots=True)
class Finding:
    """One evidence-backed security finding."""

    engine: str
    title: str
    severity: ThreatLevel = ThreatLevel.MEDIUM
    target: str = ""
    evidence: str = ""
    cwe: str = ""
    cve: str = ""
    remediation: str = ""
    remediation_kind: str = "manual"
    remediation_payload: Dict[str, Any] = field(default_factory=dict)
    fingerprint: str = ""

    def __post_init__(self) -> None:
        if not self.fingerprint:
            raw = f"{self.engine}|{self.title}|{self.target}|{self.cwe}".encode()
            self.fingerprint = hashlib.sha256(raw).hexdigest()[:16]

    @property
    def priority(self) -> int:
        return _sev_rank(self.severity)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d


@dataclass(slots=True)
class EvidenceRecord:
    seq: int
    ts: float
    engine: str
    action: str
    target: str
    detail: str = ""
    finding_fp: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Assessment:
    id: str
    created_at: float
    scope: Scope
    target: str = ""
    phase: str = "DISCOVER"
    findings: List[Finding] = field(default_factory=list)
    evidence: List[EvidenceRecord] = field(default_factory=list)
    status: str = "running"
    error: str = ""
    approved_tokens: set = field(default_factory=set)

    def add_evidence(
        self,
        engine: str,
        action: str,
        target: str,
        detail: str = "",
        finding_fp: str = "",
    ) -> EvidenceRecord:
        rec = EvidenceRecord(
            seq=len(self.evidence) + 1,
            ts=_now(),
            engine=engine,
            action=action,
            target=target,
            detail=detail[:300],
            finding_fp=finding_fp,
        )
        self.evidence.append(rec)
        return rec

    def add_finding(self, f: Finding) -> Finding:
        known = {x.fingerprint for x in self.findings}
        if f.fingerprint not in known:
            self.findings.append(f)
        else:
            f = next(x for x in self.findings if x.fingerprint == f.fingerprint)
        self.add_evidence(
            f.engine,
            "finding",
            f.target,
            f"{f.severity.value}: {f.title}",
            f.fingerprint,
        )
        return f

    def find(self, fingerprint: str) -> Optional[Finding]:
        return next((x for x in self.findings if x.fingerprint == fingerprint), None)

    def prioritized(self) -> List[Finding]:
        return sorted(self.findings, key=lambda x: (-x.priority, x.fingerprint))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "phase": self.phase,
            "target": self.target,
            "status": self.status,
            "error": self.error,
            "scope": self.scope.to_dict(),
            "findings": [f.to_dict() for f in self.prioritized()],
            "evidence": [e.to_dict() for e in self.evidence],
        }


_EVIDENCE_LOCK = threading.Lock()


def _evidence_path() -> Path:
    d = Path(DEFAULT_CONFIG_DIR) / "hackless"
    d.mkdir(parents=True, exist_ok=True)
    return d / "evidence.jsonl"


def persist_evidence(records: Iterable[EvidenceRecord]) -> int:
    n = 0
    with _EVIDENCE_LOCK:
        p = _evidence_path()
        with p.open("a", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r.to_dict(), ensure_ascii=False) + "\n")
                n += 1
    return n


class Orchestrator:
    """Plans and runs the full lab cycle across registered engines.

    Each engine declares a kind (attack / defense / intelligence /
    ai_security). `run_cycle` executes DISCOVER..REPORT for an
    assessment target, enforcing scope inside every engine run and
    recording evidence. One engine failure never sinks the cycle.
    """

    def __init__(self) -> None:
        self._engines: Dict[str, Any] = {}
        self._assessments: Dict[str, Assessment] = {}
        self._lock = threading.Lock()

    def register(self, engine: Any) -> None:
        self._engines[engine.engine_id] = engine

    def engine(self, engine_id: str) -> Any:
        return self._engines.get(engine_id)

    def engines(self) -> List[Dict[str, Any]]:
        return [e.describe() for e in self._engines.values()]

    def new_assessment(self, scope: Scope, target: str = "") -> Assessment:
        a = Assessment(
            id=uuid.uuid4().hex[:12], created_at=_now(), scope=scope, target=target
        )
        with self._lock:
            self._assessments[a.id] = a
        return a

    def get(self, aid: str) -> Optional[Assessment]:
        return self._assessments.get(aid)

    def run_cycle(
        self, assessment: Assessment, engine_ids: Optional[List[str]] = None
    ) -> Assessment:
        ids = engine_ids or list(self._engines.keys())
        assessment.phase = "DISCOVER"
        collected: List[Finding] = []
        for eid in ids:
            eng = self._engines.get(eid)
            if eng is None:
                assessment.add_evidence("orchestrator", "engine_missing", eid)
                continue
            try:
                found = eng.run(assessment)
            except ScopeViolation as exc:
                assessment.add_evidence(
                    eid, "scope_refused", assessment.target, str(exc)[:200]
                )
                continue
            except Exception as exc:  # noqa: BLE001
                assessment.error = f"{eid}: {type(exc).__name__}: {exc}"[:300]
                assessment.add_evidence(
                    eid, "engine_error", assessment.target, assessment.error
                )
                continue
            collected.extend(found or [])
        assessment.phase = "ANALYZE"
        for f in collected:
            assessment.add_finding(f)
        assessment.phase = "PRIORITIZE"
        assessment.prioritized()
        assessment.phase = "REPORT"
        assessment.status = "complete"
        try:
            persist_evidence(assessment.evidence)
        except Exception:
            pass
        return assessment


__all__ = [
    "Assessment",
    "EngineKind",
    "EvidenceRecord",
    "Finding",
    "Orchestrator",
    "Scope",
    "ScopeEntry",
    "ScopeViolation",
    "_is_private_or_local_host",
]
