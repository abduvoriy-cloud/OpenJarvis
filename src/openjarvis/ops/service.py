"""Mission 13 Operations Center service layer.

``OperationsCenter`` is a local, deterministic coordination layer above the
existing Mission 11 task authority (planning / approval / execution), Mission
12 context/project intelligence and Mission 16 memory trust.  It is read-only
by default: monitoring, approvals, briefings and status never execute tools,
never call a language model and never approve anything automatically.

The only mutating operations are explicit user actions:

* ``approve`` / ``reject`` delegate to ``TaskService.approve`` (Mission 11's
  existing confirmation/approval authority) and never run the task.
* ``prepare_draft`` delegates to ``TaskService.plan`` and returns an
  unexecuted draft; it never approves or runs anything.
* ``schedule_enable`` / ``schedule_disable`` manage an opt-in row in the
  existing scheduler database; configuration files are never edited.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from openjarvis.context.projects import ProjectView, TaskIdentity
from openjarvis.context.recommendations import recommendations_for_project
from openjarvis.ops.briefing import build_daily_briefing
from openjarvis.ops.monitor import (
    CONFIRMED_BLOCKER,
    DEFAULT_STALE_PROJECT_SECONDS,
    DEFAULT_STALE_TASK_SECONDS,
    INFO_WARNING,
    POSSIBLE_RISK,
    STATUS_BLOCKED,
    STATUS_HEALTHY,
    STATUS_NEEDS_ATTENTION,
    STATUS_STALE,
    STATUS_UNKNOWN,
    collect_deadlines,
    collect_unknowns,
    classify_project_status,
    detect_project_blockers,
    iso_utc,
    summarize_task,
    summarize_verified_progress,
)
from openjarvis.ops.schedule import OpsScheduleManager
from openjarvis.tasks.service import TaskService, build_default_tools
from openjarvis.tasks.store import TaskStore

_STATUS_KEY = {
    STATUS_HEALTHY: "healthy",
    STATUS_NEEDS_ATTENTION: "needs_attention",
    STATUS_BLOCKED: "blocked",
    STATUS_STALE: "stale",
    STATUS_UNKNOWN: "unknown",
}

_FAILED_ACTION_STATES = frozenset({"FAILED", "VERIFICATION_FAILED", "BLOCKED"})


def _identity_from_bundle(bundle: Mapping[str, Any]) -> TaskIdentity:
    """Build a TaskIdentity-shaped view from a Mission 11 task bundle."""
    actions = list(bundle.get("actions") or [])
    statuses = {
        str(action.get("action_id")): str(action.get("status") or "")
        for action in actions
        if isinstance(action, Mapping)
    }
    dependencies: List[tuple[str, str]] = []
    for action in actions:
        if not isinstance(action, Mapping):
            continue
        action_id = str(action.get("action_id") or "")
        for dep in action.get("depends_on") or []:
            dependencies.append((action_id, str(dep)))
    summary = bundle.get("summary") if isinstance(bundle.get("summary"), Mapping) else {}
    awaiting = sum(
        1
        for action in actions
        if isinstance(action, Mapping)
        and action.get("approval_status") == "pending"
    )
    receipts = list(bundle.get("receipts") or [])
    verified_ids = [
        str(receipt.get("receipt_id") or receipt.get("id") or "")
        for receipt in receipts
        if isinstance(receipt, Mapping)
        and (
            receipt.get("verified") is True
            or str(receipt.get("verification_status") or "").lower() in ("verified", "ok")
        )
    ]
    refund_ids = [
        str(receipt.get("operation_id") or "")
        for receipt in receipts
        if isinstance(receipt, Mapping) and receipt.get("operation_id")
    ]
    context_refs = list(bundle.get("context_refs") or [])
    actions_total = int(summary.get("actions_total") or len(actions))
    succeeded = int(
        summary.get("succeeded")
        if summary.get("succeeded") is not None
        else sum(1 for s in statuses.values() if s == "SUCCEEDED")
    )
    failed = int(
        summary.get("failed")
        if summary.get("failed") is not None
        else sum(1 for s in statuses.values() if s in _FAILED_ACTION_STATES)
    )
    cancelled = int(
        summary.get("cancelled")
        if summary.get("cancelled") is not None
        else sum(1 for s in statuses.values() if s == "CANCELLED")
    )
    pending = int(
        summary.get("pending")
        if summary.get("pending") is not None
        else sum(
            1
            for s in statuses.values()
            if s in ("PENDING", "AWAITING_APPROVAL", "APPROVED", "EXECUTING")
        )
    )
    return TaskIdentity(
        task_id=str(bundle.get("task_id") or ""),
        goal=str(bundle.get("goal") or ""),
        project=str(bundle.get("project") or ""),
        state=str(bundle.get("state") or ""),
        created_at=float(bundle.get("created_at") or 0.0),
        updated_at=float(bundle.get("updated_at") or 0.0),
        actions_total=actions_total,
        succeeded=succeeded,
        failed=failed,
        cancelled=cancelled,
        pending=pending,
        awaiting_approval=awaiting,
        verified_actions=len(verified_ids),
        verification_status=str(
            summary.get("verification_status")
            or bundle.get("verification_status")
            or "not_verified"
        ),
        receipt_count=len(receipts),
        verified_receipt_ids=verified_ids,
        operation_ids=refund_ids,
        context_refs=[
            str(ref.get("id") or "") if isinstance(ref, Mapping) else str(ref)
            for ref in context_refs
        ],
        action_ids=list(statuses.keys()),
        action_statuses=statuses,
        dependencies=dependencies,
        blocked_reasons=[],
        failed_reasons=[],
        plan_notes=[],
        verified_progress=False,
        progress_statement="",
        due_at=float(bundle.get("due_at") or 0.0),
        meta={},
    )


class OperationsCenter:
    """Unified, read-only-by-default operations coordination service."""

    def __init__(
        self,
        *,
        context_engine: Any,
        task_service: Optional[TaskService] = None,
        task_store: Optional[TaskStore] = None,
        scheduler_store: Any = None,
        scheduler_db_path: Optional[str | Path] = None,
        now: Optional[float] = None,
        stale_task_seconds: float = DEFAULT_STALE_TASK_SECONDS,
        stale_project_seconds: float = DEFAULT_STALE_PROJECT_SECONDS,
        task_limit: int = 500,
        goal_service: Any = None,
        goal_store_path: Optional[str | Path] = None,
    ) -> None:
        self.context_engine = context_engine
        self.task_store = task_store or (
            task_service.store if task_service is not None else None
        )
        if task_service is None:
            if self.task_store is None:
                raise ValueError("OperationsCenter requires task_service or task_store")
            task_service = TaskService(
                store=self.task_store,
                tools=build_default_tools([]),
                context_engine=context_engine,
            )
        self.task_service = task_service
        self._now_value = now
        self.stale_task_seconds = float(stale_task_seconds)
        self.stale_project_seconds = float(stale_project_seconds)
        self.task_limit = int(task_limit)
        self._scheduler_store = scheduler_store
        self._scheduler_db_path = (
            Path(scheduler_db_path).expanduser()
            if scheduler_db_path is not None
            else None
        )
        # Optional Mission 14 goals integration.  When configured read-only,
        # goal status/progress are embedded in overview and briefing; the
        # goal service itself uses a plain OperationsCenter for blocker
        # lookup, so there is no recursive dependency.
        self.goal_service = goal_service
        if self.goal_service is None and goal_store_path is not None:
            from openjarvis.goals import GoalService

            self.goal_service = GoalService(
                store_path=goal_store_path,
                task_service=self.task_service,
                context_engine=self.context_engine,
                now=now,
            )

    # -- construction ------------------------------------------------------

    @classmethod
    def from_config(
        cls,
        config: Any = None,
        *,
        task_db_path: Optional[str | Path] = None,
        scheduler_db_path: Optional[str | Path] = None,
        context_engine: Any = None,
        task_service: Optional[TaskService] = None,
        task_store: Optional[TaskStore] = None,
        scheduler_store: Any = None,
        now: Optional[float] = None,
        stale_task_seconds: float = DEFAULT_STALE_TASK_SECONDS,
        stale_project_seconds: float = DEFAULT_STALE_PROJECT_SECONDS,
        task_limit: int = 500,
        goal_service: Any = None,
        goal_store_path: Optional[str | Path] = None,
    ) -> "OperationsCenter":
        if config is None:
            from openjarvis.core.config import load_config

            config = load_config()
        if context_engine is None:
            from openjarvis.context import ContextEngine

            context_engine = ContextEngine.from_config(
                config=config, task_db_path=task_db_path
            )
        if task_service is None and task_store is None:
            if task_db_path is not None:
                task_store = TaskStore(task_db_path)
            else:
                task_store = TaskStore()
        if scheduler_store is None and scheduler_db_path is None:
            configured = getattr(
                getattr(config, "scheduler", None), "db_path", ""
            ) or ""
            if configured:
                scheduler_db_path = configured
            else:
                try:
                    from openjarvis.core.paths import get_config_dir

                    scheduler_db_path = str(get_config_dir() / "scheduler.db")
                except Exception:  # noqa: BLE001 - scheduling stays unavailable
                    scheduler_db_path = None
        if goal_service is None and goal_store_path is None:
            try:
                from openjarvis.core.paths import get_config_dir

                goal_store_path = str(get_config_dir() / "goals.json")
            except Exception:  # noqa: BLE001 - goals stay unavailable
                goal_store_path = None
        return cls(
            context_engine=context_engine,
            task_service=task_service,
            task_store=task_store or (task_service.store if task_service else None),
            scheduler_store=scheduler_store,
            scheduler_db_path=scheduler_db_path,
            now=now,
            stale_task_seconds=stale_task_seconds,
            stale_project_seconds=stale_project_seconds,
            task_limit=task_limit,
            goal_service=goal_service,
            goal_store_path=goal_store_path,
        )

    # -- clock / internal analysis ----------------------------------------

    def _now(self) -> float:
        return float(self._now_value) if self._now_value is not None else time.time()

    def _schedule_manager(self) -> Optional[OpsScheduleManager]:
        if self._scheduler_store is not None:
            return OpsScheduleManager(store=self._scheduler_store)
        if self._scheduler_db_path is not None:
            return OpsScheduleManager(db_path=self._scheduler_db_path)
        return None

    def _views(self, project_filter: str = "") -> List[ProjectView]:
        if project_filter:
            try:
                return [self.context_engine.project_view(project_filter)]
            except Exception:  # noqa: BLE001 - unknown project is truthful Unknown
                return [ProjectView(slug=project_filter)]
        try:
            views = list(self.context_engine.projects_view())
        except Exception:  # noqa: BLE001 - context unavailable -> empty, truthful
            views = []
        return views

    def _task_bundles(self) -> List[Dict[str, Any]]:
        try:
            return list(self.task_service.list_tasks(limit=self.task_limit))
        except Exception:  # noqa: BLE001 - report tasks unavailable as empty
            return []

    def _analyze_view(
        self,
        view: ProjectView,
        *,
        moment: float,
        include_next_action: bool = True,
    ) -> Dict[str, Any]:
        recs = recommendations_for_project(
            view, now=moment, include_next_action=include_next_action
        )
        findings = detect_project_blockers(
            view,
            now=moment,
            stale_task_seconds=self.stale_task_seconds,
            stale_project_seconds=self.stale_project_seconds,
            recommendations=recs,
        )
        status, reason, evidence = classify_project_status(view, findings)
        summary = self._project_summary(
            view, findings, status, reason, evidence, moment, recs
        )
        return {
            "view": view,
            "findings": findings,
            "recommendations": recs,
            "summary": summary,
            "status": status,
            "status_key": _STATUS_KEY.get(status, "unknown"),
            "status_reason": reason,
            "status_evidence": evidence,
        }

    def _project_summary(
        self,
        view: ProjectView,
        findings: Sequence[Any],
        status: str,
        reason: str,
        evidence: Sequence[Mapping[str, Any]],
        moment: float,
        recs: Sequence[Any],
    ) -> Dict[str, Any]:
        confirmed = [f for f in findings if f.classification == CONFIRMED_BLOCKER]
        risks = [f for f in findings if f.classification == POSSIBLE_RISK]
        warnings = [f for f in findings if f.classification == INFO_WARNING]
        counts = view.counts() if hasattr(view, "counts") else {}
        task_summaries = [summarize_task(task) for task in view.tasks]
        pending_actions = sum(int(task.awaiting_approval or 0) for task in view.tasks)
        return {
            "slug": view.slug,
            "name": view.name or view.slug,
            "description": view.description or "",
            "registered": bool(view.registered),
            "orphaned": bool(view.orphaned),
            "status": status,
            "status_key": _STATUS_KEY.get(status, "unknown"),
            "status_reason": reason,
            "status_evidence": [dict(item) for item in evidence],
            "record_counts": dict(counts),
            "last_activity_at": round(float(view.last_activity_at or 0.0), 3),
            "last_activity_at_iso": iso_utc(view.last_activity_at),
            "tasks_total": len(view.tasks),
            "pending_approvals": pending_actions,
            "confirmed_blockers": len(confirmed),
            "possible_risks": len(risks),
            "warnings": len(warnings),
            "findings_total": len(findings),
            "verified_progress_count": len(view.verified_progress),
            "verified_progress": summarize_verified_progress(view),
            "recommendations_count": len(recs),
            "unassigned_task_count": int(getattr(view, "unassigned_task_count", 0) or 0),
            "tasks": task_summaries,
            "generated_at": iso_utc(moment),
        }

    def _analyse_all(
        self,
        *,
        project_filter: str = "",
        include_next_action: bool = True,
    ) -> Dict[str, Any]:
        moment = self._now()
        views = self._views(project_filter)
        analyses: List[Dict[str, Any]] = []
        for view in views:
            analyses.append(
                self._analyze_view(
                    view, moment=moment, include_next_action=include_next_action
                )
            )
        findings: List[Any] = []
        for analysis in analyses:
            findings.extend(analysis["findings"])

        # Tasks whose project is not represented by a project view (typically
        # unassigned tasks) still appear in the Operations Center and blockers.
        unassigned_tasks: List[Dict[str, Any]] = []
        if not project_filter:
            bundles = self._task_bundles()
            known_slugs = {analysis["view"].slug for analysis in analyses}
            leftovers = [
                bundle
                for bundle in bundles
                if str(bundle.get("project") or "") not in known_slugs
            ]
            if leftovers:
                groups: Dict[str, List[Dict[str, Any]]] = {}
                for bundle in leftovers:
                    groups.setdefault(str(bundle.get("project") or ""), []).append(bundle)
                for project_key, group in sorted(groups.items()):
                    identities = [_identity_from_bundle(bundle) for bundle in group]
                    synthetic = ProjectView(
                        slug=project_key,
                        name=project_key or "(unassigned)",
                        registered=False,
                        orphaned=False,
                        tasks=identities,
                        last_activity_at=max(
                            (float(item.updated_at or 0.0) for item in identities),
                            default=0.0,
                        ),
                        created_at=min(
                            (float(item.created_at or 0.0) for item in identities),
                            default=0.0,
                        ),
                        updated_at=max(
                            (float(item.updated_at or 0.0) for item in identities),
                            default=0.0,
                        ),
                    )
                    synthetic_analysis = self._analyze_view(
                        synthetic, moment=moment, include_next_action=False
                    )
                    findings.extend(synthetic_analysis["findings"])
                    for identity in identities:
                        unassigned_tasks.append(
                            {
                                **summarize_task(identity),
                                "project": project_key,
                                "unassigned_or_unregistered": True,
                                "source": "task_store:tasks.db",
                            }
                        )

        return {
            "moment": moment,
            "analyses": analyses,
            "findings": findings,
            "unassigned_tasks": unassigned_tasks,
        }

    # -- blockers / grouping ----------------------------------------------

    @staticmethod
    def _group_findings(findings: Iterable[Any]) -> Dict[str, Any]:
        confirmed: List[Dict[str, Any]] = []
        risks: List[Dict[str, Any]] = []
        warnings: List[Dict[str, Any]] = []
        for finding in findings:
            data = finding.to_dict() if hasattr(finding, "to_dict") else dict(finding)
            classification = data.get("classification")
            if classification == CONFIRMED_BLOCKER:
                confirmed.append(data)
            elif classification == POSSIBLE_RISK:
                risks.append(data)
            else:
                warnings.append(data)
        return {
            "confirmed_blockers": confirmed,
            "possible_risks": risks,
            "warnings": warnings,
            "counts": {
                "confirmed_blockers": len(confirmed),
                "possible_risks": len(risks),
                "warnings": len(warnings),
                "total": len(confirmed) + len(risks) + len(warnings),
            },
        }

    def blockers(self, *, project: str = "") -> Dict[str, Any]:
        """Return confirmed blockers, possible risks and warnings separately."""
        data = self._analyse_all(project_filter=project)
        grouped = self._group_findings(data["findings"])
        return {
            "generated_at": iso_utc(data["moment"]),
            "generated_at_epoch": round(data["moment"], 3),
            "project_filter": project,
            "deterministic": True,
            "llm_used": False,
            "read_only": True,
            **grouped,
        }

    # -- approval center ---------------------------------------------------

    def approvals(self, *, project: str = "") -> Dict[str, Any]:
        """Show real Mission 11 approval requests and decisions (no auto action)."""
        moment = self._now()
        bundles = self._task_bundles()
        pending: List[Dict[str, Any]] = []
        approved: List[Dict[str, Any]] = []
        rejected: List[Dict[str, Any]] = []
        for bundle in bundles:
            task_project = str(bundle.get("project") or "")
            if project and task_project != project:
                continue
            for action in bundle.get("actions") or []:
                if not isinstance(action, Mapping):
                    continue
                approval_status = str(action.get("approval_status") or "")
                requires = bool(action.get("requires_approval"))
                if not requires and approval_status in ("", "not_required"):
                    continue
                state = approval_status if approval_status in ("pending", "approved", "rejected") else ""
                if not state:
                    if str(action.get("status") or "") == "REJECTED":
                        state = "rejected"
                    elif str(action.get("status") or "") in (
                        "APPROVED",
                        "EXECUTING",
                        "SUCCEEDED",
                        "FAILED",
                        "VERIFICATION_FAILED",
                        "BLOCKED",
                    ):
                        state = "approved"
                    elif requires:
                        state = "pending"
                evidence: List[Dict[str, Any]] = [
                    {
                        "type": "task",
                        "task_id": bundle.get("task_id"),
                        "project": task_project,
                        "state": bundle.get("state"),
                        "plan_hash": bundle.get("plan_hash"),
                    },
                    {
                        "type": "action_binding",
                        "action_id": action.get("action_id"),
                        "tool": action.get("tool"),
                        "binding": action.get("binding") or action.get("approval_binding") or "",
                    },
                ]
                for ref in bundle.get("context_refs") or []:
                    if isinstance(ref, Mapping):
                        evidence.append(
                            {
                                "type": "plan_context_ref",
                                "id": ref.get("id"),
                                "category": ref.get("category"),
                                "provenance": ref.get("provenance"),
                                "project": ref.get("project"),
                            }
                        )
                item = {
                    "approval_id": action.get("approval_id") or "",
                    "approval_state": state,
                    "project": task_project,
                    "task": {
                        "task_id": bundle.get("task_id"),
                        "goal": bundle.get("goal"),
                        "project": task_project,
                        "state": bundle.get("state"),
                        "created_at": round(float(bundle.get("created_at") or 0.0), 3),
                        "updated_at": round(float(bundle.get("updated_at") or 0.0), 3),
                        "updated_at_iso": iso_utc(bundle.get("updated_at")),
                    },
                    "action": {
                        "action_id": action.get("action_id"),
                        "tool": action.get("tool"),
                        "description": action.get("description") or "",
                        "arguments": action.get("arguments") or {},
                        "target": action.get("confirmation_target")
                        or (action.get("approval") or {}).get("target")
                        or "",
                        "risk": action.get("risk") or "",
                        "risk_reason": action.get("risk_reason") or "",
                        "binding": action.get("binding") or action.get("approval_binding") or "",
                        "depends_on": list(action.get("depends_on") or []),
                        "status": action.get("status") or "",
                        "requires_approval": requires,
                        "approval_status": approval_status,
                    },
                    "proposed_action": f"{action.get('tool')}: {action.get('description') or ''}".strip(": "),
                    "risk": {
                        "level": action.get("risk") or "",
                        "reason": action.get("risk_reason") or "",
                        "consequential": bool(action.get("consequential")),
                        "requires_approval": requires,
                    },
                    "reason_approval_required": (
                        action.get("approval_reason")
                        if state != "pending" and action.get("approval_reason")
                        else action.get("risk_reason")
                        or "Action requires explicit Mission 11 approval before execution."
                    ),
                    "decision_reason": action.get("approval_reason") or "",
                    "approved_by": action.get("approved_by") or "",
                    "decided_at": iso_utc(action.get("approved_at") or 0.0),
                    "decided_at_epoch": round(float(action.get("approved_at") or 0.0), 3),
                    "evidence": evidence,
                    "context_summary": list(bundle.get("context_summary") or []),
                    "auto_approved": False,
                    "auto_executed": False,
                }
                if state == "pending":
                    pending.append(item)
                elif state == "approved":
                    approved.append(item)
                elif state == "rejected":
                    rejected.append(item)
        severity_order = {"high": 0, "moderate": 1, "medium": 1, "low": 2, "": 3}
        pending.sort(
            key=lambda item: (
                severity_order.get(str(item["risk"].get("level") or ""), 9),
                str(item.get("project") or ""),
                str(item["task"].get("task_id") or ""),
                str(item["action"].get("action_id") or ""),
            )
        )
        return {
            "generated_at": iso_utc(moment),
            "generated_at_epoch": round(moment, 3),
            "project_filter": project,
            "read_only": True,
            "llm_used": False,
            "auto_approve_enabled": False,
            "auto_execute_enabled": False,
            "pending": pending,
            "approved": approved,
            "rejected": rejected,
            "counts": {
                "pending": len(pending),
                "approved": len(approved),
                "rejected": len(rejected),
                "total": len(pending) + len(approved) + len(rejected),
            },
        }

    def approve(
        self,
        task_id: str,
        action_id: Optional[str] = None,
        *,
        approver: str = "operator",
        reason: str = "",
    ) -> Dict[str, Any]:
        """Record an explicit approval through Mission 11; never executes."""
        bundle = self.task_service.approve(
            task_id,
            action_id=action_id,
            approved=True,
            reason=reason,
            approver=approver,
        )
        return {
            "decision": "approved",
            "task": bundle,
            "execution": "NOT_EXECUTED",
            "auto_executed": False,
            "next_step": (
                f"Approval recorded by Mission 11. Review with `jarvis task status "
                f"{task_id}`; run explicitly with `jarvis task run {task_id}` when authorized."
            ),
        }

    def reject(
        self,
        task_id: str,
        action_id: Optional[str] = None,
        *,
        approver: str = "operator",
        reason: str = "",
    ) -> Dict[str, Any]:
        """Record an explicit rejection through Mission 11; never executes."""
        bundle = self.task_service.approve(
            task_id,
            action_id=action_id,
            approved=False,
            reason=reason,
            approver=approver,
        )
        return {
            "decision": "rejected",
            "task": bundle,
            "execution": "NOT_EXECUTED",
            "auto_executed": False,
            "next_step": (
                f"Rejection recorded by Mission 11. Inspect with `jarvis task status "
                f"{task_id}`; nothing was executed."
            ),
        }

    # -- recommendations / draft preparation ------------------------------

    def recommendations(
        self,
        *,
        project: str = "",
        max_items: int = 25,
    ) -> Dict[str, Any]:
        moment = self._now()
        payload = self.context_engine.recommendations(
            project=project, max_items=max_items, now=moment
        )
        result = dict(payload) if isinstance(payload, Mapping) else {"recommendations": payload}
        result.setdefault("recommendations", [])
        result["auto_executed"] = False
        result["deterministic"] = True
        result["llm_used"] = False
        result["generated_at"] = iso_utc(moment)
        result["generated_at_epoch"] = round(moment, 3)
        return result

    def prepare_draft(
        self,
        goal: str,
        *,
        project: str = "",
        plan_data: Any = None,
        rationale: str = "",
        source_recommendation: str = "",
    ) -> Dict[str, Any]:
        """Prepare an unexecuted Mission 11 draft using Mission 12 context."""
        goal_text = str(goal or "").strip()
        if not goal_text:
            raise ValueError("goal must not be empty")
        bundle = self.task_service.plan(
            goal_text,
            plan_data=plan_data,
            project=project,
            context=self.context_engine,
        )
        actions = list(bundle.get("actions") or [])
        dependencies: List[Dict[str, Any]] = []
        risks: List[Dict[str, Any]] = []
        for action in actions:
            if not isinstance(action, Mapping):
                continue
            deps = list(action.get("depends_on") or [])
            if deps:
                dependencies.append(
                    {
                        "action_id": action.get("action_id"),
                        "depends_on": deps,
                        "tool": action.get("tool"),
                        "declared_in_plan": True,
                    }
                )
            risks.append(
                {
                    "action_id": action.get("action_id"),
                    "tool": action.get("tool"),
                    "description": action.get("description") or "",
                    "risk": action.get("risk") or "",
                    "risk_reason": action.get("risk_reason") or "",
                    "consequential": bool(action.get("consequential")),
                    "requires_approval": bool(action.get("requires_approval")),
                    "approval_status": action.get("approval_status") or "",
                }
            )
        context_refs = [dict(ref) for ref in (bundle.get("context_refs") or []) if isinstance(ref, Mapping)]
        context_summary = [str(item) for item in (bundle.get("context_summary") or [])]
        pending = list(bundle.get("pending_approvals") or [])
        rationale_text = rationale.strip() or (
            "Draft produced by the deterministic Mission 11 planner with Mission 12 "
            "authoritative context retrieval; no action was approved or executed by "
            "the Operations Center."
        )
        if source_recommendation:
            rationale_text += f" Source recommendation: {source_recommendation}."
        next_step = (
            f"Inspect exact actions with `jarvis task status {bundle.get('task_id')}`. "
            "Approve or reject each pending action explicitly; execution requires a "
            f"separate explicit `jarvis task run {bundle.get('task_id')}`."
            if pending
            else f"Inspect the draft with `jarvis task status {bundle.get('task_id')}`. "
            f"Execution requires a separate explicit `jarvis task run {bundle.get('task_id')}`; "
            "nothing was executed automatically."
        )
        return {
            "prepared": True,
            "draft": True,
            "task_id": bundle.get("task_id"),
            "state": bundle.get("state"),
            "project": bundle.get("project") or project,
            "goal": bundle.get("goal") or goal_text,
            "execution": "NOT_EXECUTED",
            "auto_executed": False,
            "auto_approved": False,
            "requires_user_authorization": True,
            "rationale": rationale_text,
            "source_recommendation": source_recommendation,
            "dependencies": dependencies,
            "risks": risks,
            "highest_risk": (
                max(
                    (item["risk"] for item in risks if item.get("risk")),
                    key=lambda level: {"low": 0, "moderate": 1, "medium": 1, "high": 2}.get(str(level), 1),
                    default="",
                )
                if risks
                else ""
            ),
            "pending_approvals": pending,
            "context_refs": context_refs,
            "context_summary": context_summary,
            "context_evidence": {
                "authoritative_refs": len(context_refs),
                "refs": context_refs,
                "summary": context_summary,
                "conflicts_excluded": any("conflict" in item.lower() for item in context_summary),
                "withheld_or_non_authoritative_excluded": any(
                    "non-authoritative" in item.lower() or "withheld" in item.lower()
                    for item in context_summary
                ),
            },
            "task": bundle,
            "next_step": next_step,
            "llm_used": False,
        }

    # -- project / operations views ---------------------------------------

    def projects(self, *, project: str = "") -> Dict[str, Any]:
        data = self._analyse_all(project_filter=project)
        return {
            "generated_at": iso_utc(data["moment"]),
            "generated_at_epoch": round(data["moment"], 3),
            "project_filter": project,
            "deterministic": True,
            "llm_used": False,
            "read_only": True,
            "count": len(data["analyses"]),
            "projects": [analysis["summary"] for analysis in data["analyses"]],
            "unassigned_tasks": data["unassigned_tasks"],
        }

    def project(self, slug: str) -> Dict[str, Any]:
        data = self._analyse_all(project_filter=slug)
        analysis = data["analyses"][0]
        view = analysis["view"]
        recs_payload = self.recommendations(project=slug, max_items=25)
        grouped = self._group_findings(analysis["findings"])
        return {
            "generated_at": iso_utc(data["moment"]),
            "generated_at_epoch": round(data["moment"], 3),
            "deterministic": True,
            "llm_used": False,
            "read_only": True,
            **analysis["summary"],
            "findings": {
                "confirmed_blockers": grouped["confirmed_blockers"],
                "possible_risks": grouped["possible_risks"],
                "warnings": grouped["warnings"],
                "counts": grouped["counts"],
            },
            "recommendations": recs_payload.get("recommendations") or [],
            "deadlines": collect_deadlines(view, now=data["moment"]),
            "unknowns": collect_unknowns(
                view, analysis["findings"], now=data["moment"]
            ),
            "goal_count": len(view.goals),
            "decision_count": len(view.decisions),
            "constraint_count": len(view.constraints),
            "blocker_record_count": len(view.blockers),
            "withheld": int(view.withheld or 0),
        }

    def _overall_status(
        self,
        analyses: Sequence[Mapping[str, Any]],
        findings: Sequence[Any],
        approvals: Mapping[str, Any],
        *,
        moment: float,
    ) -> Dict[str, Any]:
        statuses = [str(a.get("status") or STATUS_UNKNOWN) for a in analyses]
        non_unknown = [s for s in statuses if s != STATUS_UNKNOWN]
        pending_count = len(approvals.get("pending") or [])
        confirmed = [
            f for f in findings if getattr(f, "classification", "") == CONFIRMED_BLOCKER
        ]
        core_confs = [f for f in confirmed if getattr(f, "kind", "") != "pending_approval"]
        evidence: List[Dict[str, Any]] = [
            {
                "type": "project_status_counts",
                "counts": {
                    key: statuses.count(key)
                    for key in (
                        STATUS_HEALTHY,
                        STATUS_NEEDS_ATTENTION,
                        STATUS_BLOCKED,
                        STATUS_STALE,
                        STATUS_UNKNOWN,
                    )
                },
            }
        ]
        if pending_count:
            evidence.append({"type": "approvals", "pending": pending_count})
        if core_confs:
            evidence.append(
                {
                    "type": "confirmed_blockers",
                    "count": len(core_confs),
                    "kinds": sorted({getattr(item, "kind", "") for item in core_confs}),
                }
            )
        if not analyses and not findings and not pending_count:
            return {
                "status": STATUS_UNKNOWN,
                "status_key": "unknown",
                "reason": "No projects, tasks or approvals are recorded; overall status is unknown.",
                "evidence": evidence,
                "generated_at": iso_utc(moment),
            }
        if STATUS_BLOCKED in statuses:
            status, reason = (
                STATUS_BLOCKED,
                "At least one project has confirmed blocker(s).",
            )
        elif (
            STATUS_NEEDS_ATTENTION in statuses
            or pending_count > 0
            or any(
                getattr(f, "classification", "") == POSSIBLE_RISK
                and getattr(f, "kind", "") not in ("stale_task", "stale_project_update", "stale_context_record")
                for f in findings
            )
        ):
            status, reason = (
                STATUS_NEEDS_ATTENTION,
                "Some projects need attention or approvals are waiting.",
            )
        elif STATUS_STALE in statuses:
            status, reason = (
                STATUS_STALE,
                "Recorded project updates are stale; confirm whether work is still active.",
            )
        elif non_unknown:
            status, reason = (
                STATUS_HEALTHY,
                "Recorded projects are healthy; no blockers, risks, staleness or pending approvals detected.",
            )
        else:
            status, reason = (
                STATUS_UNKNOWN,
                "No project contains enough recorded data to determine health.",
            )
        return {
            "status": status,
            "status_key": _STATUS_KEY.get(status, "unknown"),
            "reason": reason,
            "evidence": evidence,
            "generated_at": iso_utc(moment),
        }

    def goals_summary(self) -> Dict[str, Any]:
        """Read-only Mission 14 goal status for operational summaries."""
        if self.goal_service is None:
            return {
                "kind": "goals_operations_summary",
                "available": False,
                "source": "goals_store",
                "note": "Goals integration is not configured for this OperationsCenter.",
                "counts": {},
                "goals": [],
                "pending_approvals": [],
                "goal_blockers": [],
                "verified_outcomes": [],
                "daily_plan_today": None,
                "active_focus_session": None,
                "unknowns": [],
                "auto_executed": False,
                "auto_modified": False,
            }
        try:
            return self.goal_service.operations_summary(moment=self._now())
        except Exception as exc:  # noqa: BLE001 - goals unavailable is truthful
            return {
                "kind": "goals_operations_summary",
                "available": False,
                "source": "goals_store",
                "error": str(exc)[:240],
                "counts": {},
                "goals": [],
                "pending_approvals": [],
                "goal_blockers": [],
                "verified_outcomes": [],
                "daily_plan_today": None,
                "active_focus_session": None,
                "unknowns": [],
                "auto_executed": False,
                "auto_modified": False,
            }

    @staticmethod
    def _filter_goals_for_project(
        payload: Mapping[str, Any], project: str
    ) -> Dict[str, Any]:
        if not project or not payload.get("available"):
            return dict(payload)
        selected = []
        for goal in payload.get("goals") or []:
            if not isinstance(goal, Mapping):
                continue
            slugs = set(goal.get("project_slugs") or [])
            task_projects = {
                str(task.get("project") or "")
                for task in (goal.get("linked_tasks") or [])
                if isinstance(task, Mapping)
            }
            if project in slugs or project in task_projects:
                selected.append(dict(goal))
        selected_ids = {str(goal.get("goal_id") or "") for goal in selected}
        counts_in = dict(payload.get("counts") or {})
        counts = dict(counts_in)
        counts.update(
            {
                "goals_total": len(selected),
                "archived_goals": counts_in.get("archived_goals", 0),
                "goals_by_status": {
                    status: sum(
                        1 for goal in selected if goal.get("status") == status
                    )
                    for status in (
                        "active",
                        "paused",
                        "completed",
                        "archived",
                    )
                },
                "goals_without_milestones": sum(
                    1
                    for goal in selected
                    if int(goal.get("milestones_total") or 0) == 0
                ),
                "goals_with_verified_progress": sum(
                    1
                    for goal in selected
                    if goal.get("evidence_classification") == "verified_progress"
                ),
                "stale_goals": sum(1 for goal in selected if goal.get("stale")),
                "milestones_total": sum(
                    int(goal.get("milestones_total") or 0) for goal in selected
                ),
                "milestones_completed": sum(
                    int(goal.get("milestones_completed") or 0) for goal in selected
                ),
                "milestones_pending": sum(
                    int(goal.get("milestones_pending") or 0) for goal in selected
                ),
                "linked_tasks": sum(
                    len(goal.get("linked_task_ids") or []) for goal in selected
                ),
                "filtered_for_project": project,
            }
        )
        out = dict(payload)
        out["goals"] = selected
        out["counts"] = counts
        out["verified_outcomes"] = [
            item
            for item in (payload.get("verified_outcomes") or [])
            if isinstance(item, Mapping)
            and str(item.get("goal_id") or "") in selected_ids
        ]
        out["pending_approvals"] = [
            item
            for item in (payload.get("pending_approvals") or [])
            if isinstance(item, Mapping)
            and (
                str(item.get("goal_id") or "") in selected_ids
                or str(item.get("project") or "") == project
            )
        ]
        out["goal_blockers"] = [
            item
            for item in (payload.get("goal_blockers") or [])
            if isinstance(item, Mapping)
            and (
                str(item.get("project") or "") == project
                or any(
                    str(gid) in selected_ids
                    for gid in (item.get("goal_ids") or [])
                )
            )
        ]
        counts["pending_task_approvals"] = len(out["pending_approvals"])
        counts["goal_blockers"] = len(out["goal_blockers"])
        counts["verified_outcomes"] = len(out["verified_outcomes"])
        out["unknowns"] = [
            text
            for text in (payload.get("unknowns") or [])
            if any(f"Goal {gid} " in str(text) for gid in selected_ids)
        ]
        out["filtered_for_project"] = project
        return out

    def overview(self) -> Dict[str, Any]:
        """Unified read-only Operations Center snapshot."""
        data = self._analyse_all(project_filter="", include_next_action=True)
        moment = data["moment"]
        analyses = data["analyses"]
        findings = data["findings"]
        approvals = self.approvals()
        grouped = self._group_findings(findings)
        overall = self._overall_status(analyses, findings, approvals, moment=moment)
        recs = self.recommendations(max_items=25)
        deadlines: List[Dict[str, Any]] = []
        unknowns: List[Dict[str, Any]] = []
        verified_progress: List[Dict[str, Any]] = []
        for analysis in analyses:
            view = analysis["view"]
            summary = analysis["summary"]
            deadlines.extend(collect_deadlines(view, now=moment))
            unknowns.extend(collect_unknowns(view, analysis["findings"], now=moment))
            for item in summary.get("verified_progress") or []:
                verified_progress.append({**dict(item), "project": summary.get("slug", "")})
        deadlines.sort(key=lambda item: (item.get("due_at_epoch", 0), item.get("project", "")))
        goals = self.goals_summary()
        goal_counts = goals.get("counts") or {}
        counts = {
            "goals_total": goal_counts.get("goals_total", 0),
            "active_goals": (goal_counts.get("goals_by_status") or {}).get("active", 0),
            "goal_pending_approvals": goal_counts.get("pending_task_approvals", 0),
            "goal_verified_outcomes": goal_counts.get("verified_outcomes", 0),
            "goal_blockers": goal_counts.get("goal_blockers", 0),
            "goals_available": bool(goals.get("available")),
            "projects": len(analyses),
            "projects_by_status": {
                key: sum(1 for a in analyses if a["status"] == key)
                for key in (
                    STATUS_HEALTHY,
                    STATUS_NEEDS_ATTENTION,
                    STATUS_BLOCKED,
                    STATUS_STALE,
                    STATUS_UNKNOWN,
                )
            },
            "tasks_total": sum(len(a["view"].tasks) for a in analyses)
            + len(data["unassigned_tasks"]),
            "unassigned_tasks": len(data["unassigned_tasks"]),
            "verified_progress": len(verified_progress),
            "pending_approvals": approvals["counts"]["pending"],
            "approved_approvals": approvals["counts"]["approved"],
            "rejected_approvals": approvals["counts"]["rejected"],
            "confirmed_blockers": grouped["counts"]["confirmed_blockers"],
            "possible_risks": grouped["counts"]["possible_risks"],
            "warnings": grouped["counts"]["warnings"],
            "recommendations": len(recs.get("recommendations") or []),
            "deadlines": len(deadlines),
            "unknowns": len(unknowns),
        }
        return {
            "kind": "operations_center",
            "generated_at": iso_utc(moment),
            "generated_at_epoch": round(moment, 3),
            "deterministic": True,
            "llm_used": False,
            "read_only": True,
            "overall": overall,
            "counts": counts,
            "projects": [analysis["summary"] for analysis in analyses],
            "blockers": grouped,
            "pending_approvals": approvals["pending"],
            "approval_counts": approvals["counts"],
            "recommendations": recs.get("recommendations") or [],
            "verified_progress": verified_progress,
            "deadlines": deadlines,
            "unknowns": unknowns,
            "unassigned_tasks": data["unassigned_tasks"],
            "goals": goals,
            "scheduler": self.schedule_status(),
        }

    def briefing(self, *, project: str = "") -> Dict[str, Any]:
        """Build a deterministic daily briefing with fact/inference labels."""
        data = self._analyse_all(project_filter=project, include_next_action=True)
        moment = data["moment"]
        analyses = data["analyses"]
        findings = data["findings"]
        approvals = self.approvals(project=project)
        overall = self._overall_status(analyses, findings, approvals, moment=moment)
        recs_payload = self.recommendations(project=project, max_items=25)
        recommendations = recs_payload.get("recommendations") or []
        deadlines: List[Dict[str, Any]] = []
        unknowns: List[Dict[str, Any]] = []
        for analysis in analyses:
            view = analysis["view"]
            deadlines.extend(collect_deadlines(view, now=moment))
            unknowns.extend(collect_unknowns(view, analysis["findings"], now=moment))
        deadlines.sort(key=lambda item: (item.get("due_at_epoch", 0), item.get("project", "")))
        goals_payload = self._filter_goals_for_project(self.goals_summary(), project)
        return build_daily_briefing(
            generated_at=moment,
            project_filter=project,
            analyses=analyses,
            findings=findings,
            approvals=approvals,
            recommendations=recommendations,
            deadlines=deadlines,
            unknowns=unknowns,
            overall=overall,
            unassigned_tasks=data["unassigned_tasks"],
            schedule_status=self.schedule_status(),
            goals_summary=goals_payload,
        )

    # -- scheduling controls ----------------------------------------------

    def schedule_status(self) -> Dict[str, Any]:
        manager = self._schedule_manager()
        if manager is None:
            return {
                "kind": "ops_daily_briefing",
                "available": False,
                "enabled": False,
                "active": False,
                "schedules": [],
                "note": "No scheduler store/path is configured; scheduling is disabled.",
            }
        return manager.status()

    def schedule_enable(
        self,
        *,
        cron: str = "0 8 * * *",
        timezone: str = "",
        project: str = "",
        replace: bool = False,
    ) -> Dict[str, Any]:
        manager = self._schedule_manager()
        if manager is None:
            raise RuntimeError("no scheduler store/path is configured")
        result = manager.enable(
            cron=cron, timezone=timezone, project=project, replace=replace
        )
        result["status"] = manager.status()
        return result

    def schedule_disable(self) -> Dict[str, Any]:
        manager = self._schedule_manager()
        if manager is None:
            raise RuntimeError("no scheduler store/path is configured")
        return manager.disable()


__all__ = ["OperationsCenter"]
