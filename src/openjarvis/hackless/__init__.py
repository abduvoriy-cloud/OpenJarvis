"""HACKLESS — Hybrid AI Cybersecurity, Knowledge, Learning & Expert Security System.

A lab-only, scope-guarded cybersecurity platform inside OpenJarvis.
Attack and Defense engines are separate; the AI Security Orchestrator
plans work, enforces scope/permission/resource limits, records evidence,
and drives the DISCOVER -> ANALYZE -> VALIDATE -> PRIORITIZE -> REMEDIATE
-> VERIFY -> REPORT cycle.

Safety invariants (enforced in code, not documentation):
* Every active probe requires an explicit scope entry (host/IP/CIDR,
  domain suffix, TCP port range, URL prefix, or workspace-relative path).
* No scope entry = refusal. An empty scope is a refusal, not a wildcard.
* External/public targets are refused unless they are loopback, RFC1918,
  link-local, .local/.test/.localhost, or the workspace root itself.
* Remediation never applies without an explicit approval token plus a
  backup/rollback plan; verification is required after applying.
* Evidence is content-free metadata only (no secrets, no raw payloads).
* Heavy work goes through the shared resource admission helper.
"""

from openjarvis.hackless.core import (
    Assessment,
    EngineKind,
    EvidenceRecord,
    Finding,
    Orchestrator,
    Scope,
    ScopeEntry,
    ScopeViolation,
)

__all__ = [
    "Assessment",
    "EngineKind",
    "EvidenceRecord",
    "Finding",
    "Orchestrator",
    "Scope",
    "ScopeEntry",
    "ScopeViolation",
]
