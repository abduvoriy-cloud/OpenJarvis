"""HACKLESS API routes (lab-only, scope-guarded).

All assessments go through the AI Security Orchestrator. Scope is explicit:
an empty scope refuses active probes; public/non-lab hosts are refused;
remediation requires an approval token and a backup before config edits;
every action appends evidence to the assessment and the JSONL audit log.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from openjarvis.hackless.core import (
    Scope,
    ScopeEntry,
    ScopeViolation,
    persist_assessment,
    verify_evidence_chain,
)
from openjarvis.hackless.engines import RemediationEngine, build_orchestrator
from openjarvis.hackless.plugins import PluginRegistry
from openjarvis.hackless.report import build_report

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/hackless", tags=["hackless"])

_ORCH = build_orchestrator()
_REMEDIATION = RemediationEngine()
_PLUGINS = PluginRegistry(_ORCH)
_REPO_ROOT = Path(__file__).resolve().parents[3]

try:  # restore persisted assessments + owner-enabled plugins
    _ORCH.load_persisted()
    _PLUGINS.load_enabled()
except Exception:  # pragma: no cover - best-effort startup
    pass


def _persist(a: Any) -> None:
    try:
        persist_assessment(a)
    except Exception:
        pass


def _error(status: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": detail})


def _scope_from_body(body: Dict[str, Any]) -> Scope:
    entries: List[ScopeEntry] = []
    for e in body.get("scope_entries") or []:
        if not isinstance(e, dict):
            continue
        ports = tuple(int(p) for p in (e.get("ports") or []))
        entries.append(
            ScopeEntry(
                kind=str(e.get("kind") or ""),
                value=str(e.get("value") or ""),
                ports=ports,
            )
        )
    root = str(body.get("workspace_root") or _REPO_ROOT)
    return Scope(
        entries=entries,
        workspace_root=root,
        owner_confirmation=str(body.get("owner_confirmation") or ""),
        expires_at=float(body.get("expires_at") or 0.0),
    )


@router.get("/engines")
async def list_engines() -> Dict[str, Any]:
    return {"engines": _ORCH.engines(), "orchestrator": "orchestrator"}


@router.post("/assessments")
async def create_assessment(request: Request) -> Any:
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return _error(422, "JSON object body required")
    target = str(body.get("target") or "")
    scope = _scope_from_body(body)
    engine_ids = body.get("engine_ids") or None
    assessment = _ORCH.new_assessment(scope, target=target)

    def _run() -> Any:
        return _ORCH.run_cycle(assessment, engine_ids=engine_ids)

    try:
        from openjarvis.server.resource_admission import (
            RESOURCE_ADMISSION_TIMEOUT_S,
            resolve_resource_manager,
            run_with_admission,
        )

        manager = resolve_resource_manager(request.app.state)
        if manager is not None:
            await asyncio.to_thread(
                run_with_admission, manager, RESOURCE_ADMISSION_TIMEOUT_S, _run
            )
        else:
            await asyncio.to_thread(_run)
    except Exception as exc:  # noqa: BLE001
        assessment.status = "failed"
        assessment.error = f"{type(exc).__name__}: {exc}"[:300]
        logger.warning("HACKLESS cycle failed: %s", exc)
    return assessment.to_dict()


@router.get("/assessments")
async def list_assessments() -> Dict[str, Any]:
    items = []
    for a in _ORCH._assessments.values():  # noqa: SLF001 - same process registry
        items.append(
            {
                "id": a.id,
                "status": a.status,
                "phase": a.phase,
                "target": a.target,
                "findings": len(a.findings),
                "evidence": len(a.evidence),
                "error": a.error,
            }
        )
    return {"assessments": items}


@router.get("/assessments/{aid}")
async def get_assessment(aid: str) -> Any:
    a = _ORCH.get(aid)
    if a is None:
        raise HTTPException(status_code=404, detail="assessment not found")
    return a.to_dict()


@router.post("/assessments/{aid}/findings/{fp}/plan")
async def plan_remediation(aid: str, fp: str) -> Any:
    a = _get(aid)
    try:
        out = _REMEDIATION.plan(a, fp)
    except KeyError:
        raise HTTPException(status_code=404, detail="finding not found")
    _persist(a)
    return out


@router.post("/assessments/{aid}/findings/{fp}/approve")
async def approve_remediation(aid: str, fp: str) -> Any:
    a = _get(aid)
    try:
        token = _REMEDIATION.approve(a, fp)
    except KeyError:
        raise HTTPException(status_code=404, detail="finding not found")
    _persist(a)
    return {"fingerprint": fp, "approval_token": token}


@router.post("/assessments/{aid}/findings/{fp}/apply")
async def apply_remediation(aid: str, fp: str, request: Request) -> Any:
    a = _get(aid)
    try:
        body = await request.json()
    except Exception:
        body = {}
    token = str((body or {}).get("approval_token") or "")
    try:
        result = await asyncio.to_thread(_REMEDIATION.apply, a, fp, token)
    except ScopeViolation as exc:
        return _error(403, str(exc))
    except KeyError:
        raise HTTPException(status_code=404, detail="finding not found")
    _persist(a)
    return result


@router.post("/assessments/{aid}/findings/{fp}/rollback")
async def rollback_remediation(aid: str, fp: str, request: Request) -> Any:
    a = _get(aid)
    try:
        body = await request.json()
    except Exception:
        body = {}
    token = str((body or {}).get("rollback_token") or "")
    try:
        result = await asyncio.to_thread(_REMEDIATION.rollback, a, fp, token)
    except ScopeViolation as exc:
        return _error(403, str(exc))
    except KeyError:
        raise HTTPException(status_code=404, detail="finding not found")
    _persist(a)
    return result


@router.post("/assessments/{aid}/findings/{fp}/verify")
async def verify_remediation(aid: str, fp: str) -> Any:
    a = _get(aid)
    try:
        result = await asyncio.to_thread(_REMEDIATION.verify, a, fp)
    except ScopeViolation as exc:
        return _error(403, str(exc))
    except KeyError:
        raise HTTPException(status_code=404, detail="finding not found")
    _persist(a)
    return result


@router.get("/assessments/{aid}/report")
async def assessment_report(aid: str, format: str = "json") -> Any:
    a = _get(aid)
    if str(format).lower() in ("md", "markdown"):
        md = build_report(a, fmt="md")
        return Response(content=md, media_type="text/markdown; charset=utf-8")
    return build_report(a, fmt="json")


@router.get("/assessments/{aid}/evidence/verify")
async def assessment_evidence_verify(aid: str) -> Any:
    a = _get(aid)
    result = verify_evidence_chain(a.evidence)
    result["assessment_id"] = aid
    return result


@router.get("/plugins")
async def list_plugins() -> Dict[str, Any]:
    return {"plugins": _PLUGINS.list_plugins()}


@router.post("/plugins/{pid}/enable")
async def enable_plugin(pid: str) -> Any:
    result = _PLUGINS.enable(pid)
    if not result.get("enabled"):
        return JSONResponse(status_code=400, content=result)
    return result


@router.post("/plugins/{pid}/disable")
async def disable_plugin(pid: str) -> Any:
    return _PLUGINS.disable(pid)


def _get(aid: str) -> Any:
    a = _ORCH.get(aid)
    if a is None:
        raise HTTPException(status_code=404, detail="assessment not found")
    return a


__all__ = ["router"]
