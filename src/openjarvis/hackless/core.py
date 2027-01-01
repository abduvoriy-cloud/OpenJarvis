"""HACKLESS core: scope/permissions, evidence chain, findings, orchestrator.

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

# Permission vocabulary. Engines declare the permissions they need; a Scope
# grants them explicitly (permissions) or derives them from its entries.
PERM_NETWORK_ACTIVE = "network.active"
PERM_NETWORK_PASSIVE = "network.passive"
PERM_FILESYSTEM_READ = "filesystem.read"
PERM_FILESYSTEM_WRITE = "filesystem.write"
PERM_TOOL_EXECUTE = "tools.execute"
KNOWN_PERMISSIONS = frozenset(
    {
        PERM_NETWORK_ACTIVE,
        PERM_NETWORK_PASSIVE,
        PERM_FILESYSTEM_READ,
        PERM_FILESYSTEM_WRITE,
        PERM_TOOL_EXECUTE,
    }
)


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
        host = (p.hostname or "").lower()
        if self.kind == "url_prefix":
            try:
                prefix = self.value.strip()
                pp = urlparse(prefix)
                prefix_scheme = (pp.scheme or "").lower()
                url_scheme = (p.scheme or "").lower()
                if not prefix_scheme or prefix_scheme != url_scheme:
                    return False
                if (pp.hostname or "").lower() != host:
                    return False
                prefix_port = pp.port or (
                    443 if prefix_scheme == "https" else 80
                )
                url_port = p.port or (443 if url_scheme == "https" else 80)
                if prefix_port != url_port:
                    return False
                base_path = pp.path or "/"
                target_path = p.path or "/"
                if not base_path.startswith("/"):
                    base_path = "/" + base_path
                if not target_path.startswith("/"):
                    target_path = "/" + target_path
                if base_path.endswith("/"):
                    return target_path.startswith(base_path)
                return target_path == base_path or target_path.startswith(
                    base_path + "/"
                )
            except ValueError:
                return False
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
    permissions: Tuple[str, ...] = ()

    @property
    def active(self) -> bool:
        return (
            bool(self.entries)
            and bool(self.owner_confirmation.strip())
            and (self.expires_at <= 0 or self.expires_at > _now())
        )

    def effective_permissions(self) -> frozenset:
        """Explicit grant if provided; otherwise derived from entries.

        Path entries grant read+write inside the workspace, host/URL entries
        grant active+passive network checks, and any active scope permits
        sandboxed external tool execution. An empty/inactive scope grants
        nothing.
        """
        if self.permissions:
            return frozenset(self.permissions)
        perms = set()
        kinds = {e.kind for e in self.entries}
        if self.active:
            if "path" in kinds:
                perms.add(PERM_FILESYSTEM_READ)
                perms.add(PERM_FILESYSTEM_WRITE)
            if kinds & {"host", "ip", "cidr", "domain", "url_prefix"}:
                perms.add(PERM_NETWORK_ACTIVE)
                perms.add(PERM_NETWORK_PASSIVE)
            perms.add(PERM_TOOL_EXECUTE)
        return frozenset(perms)

    def require_permission(self, perm: str) -> None:
        if perm not in self.effective_permissions():
            raise ScopeViolation(
                "HACKLESS scope does not grant permission " + repr(perm) + "."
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
            "permissions": sorted(self.effective_permissions()),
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
    prev_hash: str = ""
    record_hash: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _record_hash(rec: EvidenceRecord) -> str:
    raw = "|".join(
        [
            str(rec.seq),
            f"{rec.ts:.6f}",
            rec.engine,
            rec.action,
            rec.target,
            rec.detail,
            rec.finding_fp,
            rec.prev_hash,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def verify_evidence_chain(records: Iterable[Any]) -> Dict[str, Any]:
    """Verify the tamper-evident SHA-256 chain over evidence records."""
    prev = "genesis"
    count = 0
    for i, r in enumerate(records):
        d = r.to_dict() if hasattr(r, "to_dict") else r
        if not isinstance(d, dict):
            return {"valid": False, "broken_at": i + 1, "count": count}
        rec = EvidenceRecord(
            seq=int(d.get("seq", 0)),
            ts=float(d.get("ts", 0.0)),
            engine=str(d.get("engine", "")),
            action=str(d.get("action", "")),
            target=str(d.get("target", "")),
            detail=str(d.get("detail", "")),
            finding_fp=str(d.get("finding_fp", "")),
            prev_hash=str(d.get("prev_hash", "")),
            record_hash=str(d.get("record_hash", "")),
        )
        if rec.prev_hash != prev or _record_hash(rec) != rec.record_hash:
            return {"valid": False, "broken_at": i + 1, "count": count}
        prev = rec.record_hash
        count += 1
    return {"valid": True, "count": count, "head": prev}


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
    phase_history: List[Dict[str, Any]] = field(default_factory=list)
    validation: Dict[str, Any] = field(default_factory=dict)
    remediation_plans: List[Dict[str, Any]] = field(default_factory=list)
    remediation_log: List[Dict[str, Any]] = field(default_factory=list)

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self.phase_history.append({"phase": phase, "ts": _now()})

    def add_evidence(
        self,
        engine: str,
        action: str,
        target: str,
        detail: str = "",
        finding_fp: str = "",
    ) -> EvidenceRecord:
        prev = self.evidence[-1].record_hash if self.evidence else "genesis"
        rec = EvidenceRecord(
            seq=len(self.evidence) + 1,
            ts=_now(),
            engine=engine,
            action=action,
            target=target,
            detail=detail[:300],
            finding_fp=finding_fp,
            prev_hash=prev,
        )
        rec.record_hash = _record_hash(rec)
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

    @property
    def evidence_head_hash(self) -> str:
        return self.evidence[-1].record_hash if self.evidence else "genesis"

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
            "phase_history": list(self.phase_history),
            "validation": dict(self.validation),
            "remediation_plans": list(self.remediation_plans),
            "remediation_log": list(self.remediation_log),
            "evidence_head": self.evidence_head_hash,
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


def _assessments_dir() -> Path:
    d = Path(DEFAULT_CONFIG_DIR) / "hackless" / "assessments"
    d.mkdir(parents=True, exist_ok=True)
    return d


def persist_assessment(a: Assessment) -> Path:
    """Persist an assessment (without the owner-confirmation secret text)."""
    d = a.to_dict()
    d["scope"] = {k: v for k, v in (d.get("scope") or {}).items()}
    d["scope"]["owner_confirmation_set"] = bool(a.scope.owner_confirmation.strip())
    p = _assessments_dir() / f"{a.id}.json"
    try:
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return p


def assessment_from_dict(d: Dict[str, Any]) -> Assessment:
    sc = d.get("scope") if isinstance(d.get("scope"), dict) else {}
    entries: List[ScopeEntry] = []
    for e in sc.get("entries") or []:
        if not isinstance(e, dict):
            continue
        try:
            ports = tuple(int(x) for x in (e.get("ports") or []))
        except (TypeError, ValueError):
            ports = ()
        entries.append(
            ScopeEntry(
                kind=str(e.get("kind") or ""),
                value=str(e.get("value") or ""),
                ports=ports,
            )
        )
    confirmed = bool(sc.get("owner_confirmation_set"))
    scope = Scope(
        entries=entries,
        workspace_root=str(sc.get("workspace_root") or ""),
        owner_confirmation="owner-confirmed-previously" if confirmed else "",
        expires_at=float(sc.get("expires_at") or 0.0),
    )
    a = Assessment(
        id=str(d.get("id") or uuid.uuid4().hex[:12]),
        created_at=float(d.get("created_at") or _now()),
        scope=scope,
        target=str(d.get("target") or ""),
    )
    a.phase = str(d.get("phase") or "REPORT")
    a.status = str(d.get("status") or "complete")
    a.error = str(d.get("error") or "")
    for fd in d.get("findings") or []:
        if not isinstance(fd, dict):
            continue
        try:
            sev = ThreatLevel(str(fd.get("severity") or "medium"))
        except Exception:
            sev = ThreatLevel.MEDIUM
        a.findings.append(
            Finding(
                engine=str(fd.get("engine") or ""),
                title=str(fd.get("title") or ""),
                severity=sev,
                target=str(fd.get("target") or ""),
                evidence=str(fd.get("evidence") or ""),
                cwe=str(fd.get("cwe") or ""),
                cve=str(fd.get("cve") or ""),
                remediation=str(fd.get("remediation") or ""),
                remediation_kind=str(fd.get("remediation_kind") or "manual"),
                remediation_payload=dict(fd.get("remediation_payload") or {}),
                fingerprint=str(fd.get("fingerprint") or ""),
            )
        )
    for ed in d.get("evidence") or []:
        if not isinstance(ed, dict):
            continue
        try:
            a.evidence.append(
                EvidenceRecord(
                    seq=int(ed.get("seq", 0)),
                    ts=float(ed.get("ts", 0.0)),
                    engine=str(ed.get("engine") or ""),
                    action=str(ed.get("action") or ""),
                    target=str(ed.get("target") or ""),
                    detail=str(ed.get("detail") or ""),
                    finding_fp=str(ed.get("finding_fp") or ""),
                    prev_hash=str(ed.get("prev_hash") or ""),
                    record_hash=str(ed.get("record_hash") or ""),
                )
            )
        except (TypeError, ValueError):
            continue
    a.phase_history = list(d.get("phase_history") or [])
    a.validation = dict(d.get("validation") or {})
    a.remediation_plans = list(d.get("remediation_plans") or [])
    a.remediation_log = list(d.get("remediation_log") or [])
    return a


class Orchestrator:
    """Plans and runs the full lab cycle across registered engines.

    Each engine declares a kind (attack / defense / intelligence /
    ai_security / orchestrator) and the permissions it needs. run_cycle
    executes DISCOVER -> ANALYZE -> VALIDATE -> PRIORITIZE -> REMEDIATE ->
    VERIFY -> REPORT, enforcing scope/permissions inside every engine run
    and recording a hash-chained evidence trail. One engine failure never
    sinks the cycle.
    """

    def __init__(self) -> None:
        self._engines: Dict[str, Any] = {}
        self._assessments: Dict[str, Assessment] = {}
        self._lock = threading.Lock()

    def register(self, engine: Any) -> None:
        self._engines[engine.engine_id] = engine

    def unregister(self, engine_id: str) -> bool:
        return self._engines.pop(engine_id, None) is not None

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

    def load_persisted(self, limit: int = 100) -> int:
        """Load previously persisted assessments (best-effort, newest first)."""
        loaded = 0
        try:
            files = sorted(
                _assessments_dir().glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return 0
        for p in files[:limit]:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                a = assessment_from_dict(d)
            except Exception:
                continue
            with self._lock:
                if a.id not in self._assessments:
                    self._assessments[a.id] = a
                    loaded += 1
        return loaded

    def run_cycle(
        self, assessment: Assessment, engine_ids: Optional[List[str]] = None
    ) -> Assessment:
        requested = list(engine_ids) if engine_ids else None
        discovery: List[Tuple[str, Any]] = []
        for eid, eng in self._engines.items():
            if getattr(eng, "phase_hook", "") == "validate":
                continue
            if requested is not None and eid not in requested:
                continue
            discovery.append((eid, eng))

        assessment.set_phase("DISCOVER")
        collected: List[Finding] = []
        granted = assessment.scope.effective_permissions()
        for eid, eng in discovery:
            required = tuple(getattr(eng, "permissions", ()) or ())
            missing = [p for p in required if p not in granted]
            if missing:
                assessment.add_evidence(
                    eid,
                    "scope_refused",
                    assessment.target,
                    "permission denied: " + ", ".join(missing),
                )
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

        assessment.set_phase("ANALYZE")
        for f in collected:
            assessment.add_finding(f)

        assessment.set_phase("VALIDATE")
        validator = self._engines.get("orchestrator")
        if validator is not None and hasattr(validator, "validate"):
            try:
                assessment.validation = validator.validate(assessment) or {}
            except Exception as exc:  # noqa: BLE001
                assessment.add_evidence(
                    "orchestrator",
                    "validation_error",
                    assessment.target,
                    f"{type(exc).__name__}: {exc}"[:200],
                )

        assessment.set_phase("PRIORITIZE")
        assessment.prioritized()

        assessment.set_phase("REMEDIATE")
        remediation = self._engines.get("remediation")
        plans: List[Dict[str, Any]] = []
        if remediation is not None and hasattr(remediation, "plan"):
            for f in assessment.prioritized():
                if f.remediation_kind in ("manual", ""):
                    continue
                try:
                    plans.append(remediation.plan(assessment, f.fingerprint))
                except Exception as exc:  # noqa: BLE001
                    assessment.add_evidence(
                        "remediation",
                        "plan_error",
                        f.target,
                        f"{type(exc).__name__}: {exc}"[:200],
                    )
        assessment.remediation_plans = plans
        if plans:
            assessment.add_evidence(
                "remediation",
                "plans_prepared",
                assessment.target,
                f"auto_plannable={len(plans)} (approval still required)",
            )

        assessment.set_phase("VERIFY")
        assessment.add_evidence(
            "verification",
            "verification_pending",
            assessment.target,
            f"findings={len(assessment.findings)} awaiting approved remediation",
        )

        assessment.set_phase("REPORT")
        assessment.status = "complete"
        try:
            persist_evidence(assessment.evidence)
        except Exception:
            pass
        try:
            persist_assessment(assessment)
        except Exception:
            pass
        return assessment


__all__ = [
    "Assessment",
    "EngineKind",
    "EvidenceRecord",
    "Finding",
    "KNOWN_PERMISSIONS",
    "Orchestrator",
    "PERM_FILESYSTEM_READ",
    "PERM_FILESYSTEM_WRITE",
    "PERM_NETWORK_ACTIVE",
    "PERM_NETWORK_PASSIVE",
    "PERM_TOOL_EXECUTE",
    "Scope",
    "ScopeEntry",
    "ScopeViolation",
    "_is_private_or_local_host",
    "assessment_from_dict",
    "persist_assessment",
    "verify_evidence_chain",
]
