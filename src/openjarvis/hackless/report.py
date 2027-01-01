"""HACKLESS assessment report builder (JSON + Markdown)."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from openjarvis.hackless.core import Assessment, verify_evidence_chain


def build_report(a: Assessment, fmt: str = "json") -> Any:
    sev_counts: Dict[str, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    by_engine: Dict[str, int] = {}
    for f in a.findings:
        sev_counts[f.severity.value] = sev_counts.get(f.severity.value, 0) + 1
        by_engine[f.engine] = by_engine.get(f.engine, 0) + 1
    plans_by_fp = {
        str(p.get("fingerprint")): p for p in a.remediation_plans if isinstance(p, dict)
    }
    findings: List[Dict[str, Any]] = []
    for f in a.prioritized():
        fd = f.to_dict()
        fd["plan"] = plans_by_fp.get(f.fingerprint)
        findings.append(fd)
    report: Dict[str, Any] = {
        "assessment_id": a.id,
        "generated_at": time.time(),
        "created_at": a.created_at,
        "target": a.target,
        "status": a.status,
        "phase": a.phase,
        "phases": list(a.phase_history),
        "error": a.error,
        "severity_counts": sev_counts,
        "by_engine": by_engine,
        "findings": findings,
        "validation": dict(a.validation),
        "remediation_plans": list(a.remediation_plans),
        "remediation_log": list(a.remediation_log),
        "evidence_count": len(a.evidence),
        "evidence_chain": verify_evidence_chain(a.evidence),
    }
    if str(fmt).lower() in ("md", "markdown"):
        return render_markdown(report)
    return report


def render_markdown(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("# HACKLESS Assessment Report")
    lines.append("")
    lines.append(f"- Assessment: {report['assessment_id']}")
    lines.append(f"- Target: {report['target'] or '(workspace)'}")
    lines.append(f"- Status: {report['status']} (phase {report['phase']})")
    lines.append(f"- Evidence records: {report['evidence_count']}")
    chain = report.get("evidence_chain") or {}
    lines.append(
        "- Evidence chain: "
        + ("valid" if chain.get("valid") else "BROKEN")
        + f" (head {str(chain.get('head', ''))[:16]})"
    )
    sc = report.get("severity_counts") or {}
    lines.append(
        "- Severity: "
        + ", ".join(
            f"{k}={sc.get(k, 0)}" for k in ("critical", "high", "medium", "low")
        )
    )
    lines.append("")
    lines.append("## Cycle")
    lines.append("")
    phases = [
        p.get("phase", "") for p in report.get("phases") or [] if isinstance(p, dict)
    ]
    lines.append(" -> ".join(phases) if phases else report.get("phase", ""))
    lines.append("")
    validation = report.get("validation") or {}
    if validation:
        lines.append("## Validation")
        lines.append("")
        for key in (
            "summary",
            "auto_applicable",
            "manual_required",
            "compound_findings",
        ):
            if key in validation:
                lines.append(f"- {key}: {validation[key]}")
        lines.append("")
    lines.append("## Findings")
    lines.append("")
    if not report.get("findings"):
        lines.append("No findings.")
    for i, f in enumerate(report.get("findings") or [], 1):
        lines.append(f"### {i}. [{f.get('severity')}] {f.get('title')}")
        lines.append("")
        lines.append(f"- Engine: {f.get('engine')}")
        lines.append(f"- Target: {f.get('target') or '-'}")
        lines.append(f"- CWE: {f.get('cwe') or '-'} · CVE: {f.get('cve') or '-'}")
        lines.append(f"- Remediation kind: {f.get('remediation_kind')}")
        if f.get("evidence"):
            lines.append(f"- Evidence: {f.get('evidence')}")
        if f.get("remediation"):
            lines.append(f"- Remediation: {f.get('remediation')}")
        if f.get("plan"):
            plan = f["plan"]
            lines.append(
                f"- Plan: {plan.get('plan')} (backup={plan.get('requires_backup')})"
            )
        lines.append("")
    log = report.get("remediation_log") or []
    if log:
        lines.append("## Remediation log")
        lines.append("")
        for item in log:
            lines.append(
                f"- {item.get('action')} {item.get('fingerprint', '')} -> "
                f"{item.get('result', '')}"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


__all__ = ["build_report", "render_markdown"]
