"""Mission 12 context engine: storage, retrieval, projects, recommendations.

The engine is a thin orchestration layer over components that already exist:

* ``MemoryIntelligence``/``FactStore`` own persistence, trust, conflicts,
  supersession and quarantine;
* ``ProjectStore`` owns project registry identity;
* Mission 11 ``TaskStore`` owns tasks, actions, approvals and receipts;
* pure retrieval/project/recommendation modules own deterministic analysis.

There is no second database and no background process.  Reads are local and
best-effort; writes go through the existing lifecycle with audit metadata.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from openjarvis.context.models import (
    AUTHORITATIVE_PROVENANCE,
    CATEGORY_DECISION,
    CATEGORY_KNOWLEDGE,
    CATEGORY_IMPORTANCE,
    CONTEXT_CATEGORIES,
    PROV_UNVERIFIED_INFERENCE,
    PROV_USER_APPROVED,
    PROV_USER_PROVIDED,
    ConflictSummary,
    ContextRecord,
    ContextRetrievalResult,
    normalize_category,
    normalize_provenance,
    provenance_for_write,
    provenance_of,
    record_category,
    record_meta,
    stale_info,
    token_estimate,
)
from openjarvis.context.projects import ProjectIntelligence, ProjectView
from openjarvis.context.recommendations import Recommendation, recommendations
from openjarvis.context.retrieval import (
    render_planning_context,
    retrieve,
)
from openjarvis.memory.conflicts import find_conflicts
from openjarvis.memory.intelligence import MemoryIntelligence, RememberOutcome
from openjarvis.memory.projects import ProjectSlugError, ProjectStore, normalize_slug
from openjarvis.memory.request_context import (
    PROJECT_AMBIGUOUS,
    RequestProjectError,
    resolve_request_project,
)
from openjarvis.memory.store import (
    KIND_FACT,
    STATUS_ACTIVE,
    STATUS_CONFLICTED,
    STATUS_SUPERSEDED,
    TRUST_TRUSTED,
    TRUST_UNTRUSTED,
    Fact,
    create_fact_store,
)
from openjarvis.tasks.store import TaskStore

logger = logging.getLogger(__name__)


class ContextError(RuntimeError):
    """Base error for context operations that cannot be completed honestly."""


class ContextRecordNotFound(ContextError, LookupError):
    """No context record exists with the requested id."""


class ContextValidationError(ContextError, ValueError):
    """Invalid category, provenance or lifecycle transition."""


@dataclass(slots=True)
class ContextWriteOutcome:
    """Result of an audited context write, including read-back verification."""

    outcome: RememberOutcome
    record: Optional[ContextRecord]
    read_back_verified: bool
    action: str = "remember"

    @property
    def written(self) -> bool:
        return self.outcome.written

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "action": self.action,
            "written": self.written,
            "duplicate": self.outcome.duplicate,
            "quarantined": self.outcome.quarantined,
            "read_back_verified": self.read_back_verified,
            "record": self.record.to_dict() if self.record is not None else None,
            "superseded": [
                {
                    "id": str(getattr(item, "id", "") or ""),
                    "text": str(getattr(item, "text", "") or ""),
                }
                for item in self.outcome.superseded
            ],
            "conflicts": [
                {
                    "id": str(getattr(item, "id", "") or ""),
                    "text": str(getattr(item, "text", "") or ""),
                    "source": str(getattr(item, "source", "") or ""),
                }
                for item in self.outcome.conflicts
            ],
        }
        return data


def _empty_config():
    return None


class ContextEngine:
    """Read/write personal context over existing durable stores."""

    def __init__(
        self,
        *,
        store: Any,
        projects: Optional[ProjectStore] = None,
        task_store: Any = None,
        task_db_path: Optional[str | Path] = None,
        config: Any = None,
        now: Optional[float] = None,
    ) -> None:
        self.store = store
        self.projects = projects or ProjectStore()
        self._task_store = task_store
        self._task_db_path = Path(task_db_path).expanduser() if task_db_path else None
        self._task_store_checked = task_store is not None
        self.config = config
        self._now = now
        self.intelligence = MemoryIntelligence(self.store, projects=self.projects)

    # -- construction -------------------------------------------------------

    @classmethod
    def from_config(
        cls,
        config: Any = None,
        *,
        store: Any = None,
        projects: Optional[ProjectStore] = None,
        task_store: Any = None,
        task_db_path: Optional[str | Path] = None,
        now: Optional[float] = None,
    ) -> "ContextEngine":
        if config is None:
            try:
                from openjarvis.core.config import load_config

                config = load_config()
            except Exception:  # noqa: BLE001 - minimal environments have no config
                config = None
        if store is None:
            memory = getattr(config, "memory", None)
            try:
                store = create_fact_store(
                    getattr(memory, "backend", "local"),
                    path=getattr(memory, "facts_path", None),
                    max_facts=getattr(memory, "max_facts", 1000),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not open fact store for context: %s", exc)
                store = None
        if store is None:
            raise ContextError("No fact store is available for personal context.")
        if projects is None:
            projects = ProjectStore()
        return cls(
            store=store,
            projects=projects,
            task_store=task_store,
            task_db_path=task_db_path,
            config=config,
            now=now,
        )

    def _now_ts(self) -> float:
        return time.time() if self._now is None else float(self._now)

    def _safe_records(self) -> List[Any]:
        try:
            return list(self.store.list())
        except Exception as exc:  # noqa: BLE001 - reads report failure, never crash
            logger.warning("Could not read context records: %s", exc)
            return []

    def _task_store_or_none(self) -> Any:
        if self._task_store_checked:
            return self._task_store
        self._task_store_checked = True
        path = self._task_db_path
        if path is None:
            try:
                from openjarvis.core.paths import get_config_dir

                path = get_config_dir() / "tasks.db"
            except Exception:  # noqa: BLE001
                return None
        try:
            if not Path(path).exists():
                return None
            self._task_store = TaskStore(path)
        except Exception as exc:  # noqa: BLE001 - missing/broken task DB is not fatal
            logger.warning("Could not open task store for context: %s", exc)
            self._task_store = None
        return self._task_store

    def project_intelligence(self) -> ProjectIntelligence:
        return ProjectIntelligence(
            fact_store=self.store,
            project_store=self.projects,
            task_store=self._task_store_or_none(),
            now=self._now,
        )

    # -- scope resolution ---------------------------------------------------

    def _resolve_scope(
        self,
        project: str = "",
        *,
        all_projects: bool = False,
    ) -> tuple[str, str, List[str]]:
        if all_projects:
            return ("", "all", [])
        if project:
            try:
                return (normalize_slug(project), "explicit", [])
            except ProjectSlugError as exc:
                raise ContextValidationError(str(exc)) from exc
        records = self._safe_records()
        try:
            resolution = resolve_request_project(
                "", registry=self.projects, records=records
            )
        except RequestProjectError as exc:  # pragma: no cover - defensive
            raise ContextValidationError(str(exc)) from exc
        return (resolution.project, resolution.status, list(resolution.candidates))

    # -- reads --------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        moment = self._now_ts()
        records = self._safe_records()
        by_category: Dict[str, int] = {}
        by_provenance: Dict[str, int] = {}
        by_project: Dict[str, int] = {}
        active = authoritative = reference_only = conflicted = superseded = 0
        untrusted = stale = 0
        for record in records:
            status = str(getattr(record, "status", STATUS_ACTIVE) or STATUS_ACTIVE)
            category = record_category(record) or "uncategorized"
            by_category[category] = by_category.get(category, 0) + 1
            provenance = provenance_of(record)
            by_provenance[provenance] = by_provenance.get(provenance, 0) + 1
            project = str(getattr(record, "project", "") or "") or "(global)"
            by_project[project] = by_project.get(project, 0) + 1
            if status == STATUS_CONFLICTED:
                conflicted += 1
            elif status == STATUS_SUPERSEDED:
                superseded += 1
            elif status in ("", STATUS_ACTIVE):
                active += 1
                if getattr(record, "trusted_for_recall", False):
                    if provenance in AUTHORITATIVE_PROVENANCE:
                        authoritative += 1
                    else:
                        reference_only += 1
                    is_stale, _ = stale_info(record, now=moment)
                    if is_stale:
                        stale += 1
                else:
                    untrusted += 1
        overview = self.project_intelligence().overview()
        tasks_summary: Dict[str, Any] = {}
        task_store = self._task_store_or_none()
        if task_store is not None:
            try:
                tasks = task_store.list_tasks(limit=500)
                state_counts: Dict[str, int] = {}
                for task in tasks:
                    state = str(task.get("state") or "unknown")
                    state_counts[state] = state_counts.get(state, 0) + 1
                tasks_summary = {
                    "available": True,
                    "total": len(tasks),
                    "by_state": state_counts,
                    "completed": state_counts.get("COMPLETED", 0),
                    "active": sum(
                        count
                        for state, count in state_counts.items()
                        if state not in ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED", "CANCELLED")
                    ),
                }
            except Exception as exc:  # noqa: BLE001
                tasks_summary = {"available": True, "error": f"{type(exc).__name__}: {exc}"}
        else:
            tasks_summary = {"available": False, "total": 0, "by_state": {}}
        memory_cfg = getattr(self.config, "memory", None)
        counts = {
            "total": len(records),
            "active": active,
            "authoritative": authoritative,
            "reference_only": reference_only,
            "conflicted": conflicted,
            "superseded": superseded,
            "untrusted_or_quarantined": untrusted,
            "stale_active": stale,
        }
        summary = "\n".join(
            [
                f"Context records: {len(records)} total, {active} active "
                f"({authoritative} authoritative, {reference_only} reference-only), "
                f"{conflicted} conflicted, {superseded} superseded, "
                f"{untrusted} quarantined/untrusted.",
                f"Stale active records: {stale}.",
                f"Recognized projects: {len(overview['recognized_projects'])}; "
                f"orphaned: {len(overview['orphaned_projects'])}; "
                f"active: {len(overview['active_projects'])}.",
            ]
        )
        if tasks_summary.get("available"):
            summary += (
                f"\nTasks: {tasks_summary.get('total', 0)} total, "
                f"{tasks_summary.get('completed', 0)} completed."
            )
        return {
            "counts": counts,
            "by_category": dict(sorted(by_category.items())),
            "by_provenance": dict(sorted(by_provenance.items())),
            "by_project": dict(sorted(by_project.items())),
            "recognized_projects": overview["recognized_projects"],
            "orphaned_projects": overview["orphaned_projects"],
            "active_projects": overview["active_projects"],
            "tasks": tasks_summary,
            "retrieval": {
                "top_k": int(getattr(memory_cfg, "context_top_k", 5) or 5),
                "max_tokens": int(getattr(memory_cfg, "context_max_tokens", 2048) or 2048),
                "max_chars": 4000,
            },
            "summary": summary,
        }

    def search(
        self,
        query: str,
        *,
        project: str = "",
        categories: Sequence[str] | None = None,
        max_items: Optional[int] = None,
        max_chars: Optional[int] = None,
        max_tokens: Optional[int] = None,
        task_id: str = "",
        authoritative_only: bool = False,
        all_projects: bool = False,
        include_events: bool = True,
        now: Optional[float] = None,
    ) -> ContextRetrievalResult:
        scope, resolution, candidates = self._resolve_scope(
            project, all_projects=all_projects
        )
        memory_cfg = getattr(self.config, "memory", None)
        resolved_items = (
            int(max_items)
            if max_items is not None
            else max(1, int(getattr(memory_cfg, "context_top_k", 8) or 8))
        )
        if max_items is None:
            # Context top-k is the document default (5); a slightly wider
            # default keeps structured categories useful without dumping memory.
            resolved_items = max(resolved_items, 8)
        budget_tokens = (
            int(max_tokens)
            if max_tokens is not None
            else int(getattr(memory_cfg, "context_max_tokens", 2048) or 2048)
        )
        budget_chars = int(max_chars) if max_chars is not None else 4000
        normalized_categories = [
            normalize_category(item) or str(item).strip().lower()
            for item in (categories or ())
            if str(item).strip()
        ]
        for item in normalized_categories:
            if item and item not in CONTEXT_CATEGORIES:
                raise ContextValidationError(
                    f"Unknown context category {item!r}; choose one of: "
                    + ", ".join(CONTEXT_CATEGORIES)
                )
        if resolution == PROJECT_AMBIGUOUS:
            # Never guess a project; retrieval itself is skipped for project
            # scopes, but global records remain visible.
            scope = ""
        overview = self.project_intelligence().overview()
        return retrieve(
            self._safe_records(),
            query,
            project=scope,
            resolution=resolution,
            resolution_candidates=candidates,
            max_items=resolved_items,
            max_chars=budget_chars,
            max_tokens=budget_tokens,
            categories=normalized_categories,
            task_id=task_id,
            authoritative_only=authoritative_only,
            all_projects=all_projects,
            include_events=include_events,
            recognized_projects=overview.get("recognized_projects", []),
            active_projects=overview.get("active_projects", []),
            now=now if now is not None else self._now,
        )

    def retrieve_for_request(
        self,
        query: str,
        *,
        project: str = "",
        max_items: Optional[int] = None,
        max_chars: Optional[int] = None,
        max_tokens: Optional[int] = None,
        task_id: str = "",
        now: Optional[float] = None,
    ) -> ContextRetrievalResult:
        """Authoritative, project-scoped retrieval for planning/context blocks."""
        return self.search(
            query,
            project=project,
            max_items=max_items,
            max_chars=max_chars,
            max_tokens=max_tokens,
            task_id=task_id,
            authoritative_only=True,
            now=now,
        )

    def explain(
        self,
        query: str,
        *,
        project: str = "",
        max_items: Optional[int] = None,
        all_projects: bool = False,
        now: Optional[float] = None,
    ) -> ContextRetrievalResult:
        return self.search(
            query,
            project=project,
            max_items=max_items,
            all_projects=all_projects,
            include_events=True,
            now=now,
        )

    def planning_context(
        self,
        result: ContextRetrievalResult,
        *,
        max_chars: int = 2000,
    ) -> str:
        return render_planning_context(result, max_chars=max_chars)

    def list_records(
        self,
        *,
        project: str = "",
        category: str = "",
        status: str = "",
        all_projects: bool = False,
        include_superseded: bool = False,
        now: Optional[float] = None,
    ) -> List[ContextRecord]:
        scope, _resolution, _candidates = self._resolve_scope(
            project, all_projects=all_projects
        )
        wanted_category = normalize_category(category) if category else ""
        if category and not wanted_category:
            raise ContextValidationError(f"Unknown context category: {category!r}")
        moment = self._now_ts() if now is None else float(now)
        found: List[ContextRecord] = []
        for record in self._safe_records():
            record_project = str(getattr(record, "project", "") or "").strip().lower()
            if not all_projects:
                if scope:
                    if record_project and record_project != scope:
                        continue
                elif record_project:
                    continue
            record_status = str(getattr(record, "status", STATUS_ACTIVE) or STATUS_ACTIVE)
            if status:
                if record_status != status:
                    continue
            elif not include_superseded and record_status == STATUS_SUPERSEDED:
                continue
            if wanted_category and record_category(record) != wanted_category:
                continue
            found.append(ContextRecord.from_fact(record, now=moment))
        found.sort(
            key=lambda rec: (
                rec.updated_at,
                rec.created_at,
                rec.id,
            ),
            reverse=True,
        )
        return found

    def decisions(
        self,
        *,
        project: str = "",
        all_projects: bool = False,
    ) -> List[ContextRecord]:
        return self.list_records(
            project=project,
            category=CATEGORY_DECISION,
            all_projects=all_projects,
        )

    def inspect(
        self,
        record_id: str,
        *,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        if not record_id:
            raise ContextRecordNotFound("a record id is required")
        try:
            record = self.store.get(record_id)
        except Exception as exc:  # noqa: BLE001
            raise ContextError(f"Could not inspect record: {exc}") from exc
        if record is None:
            raise ContextRecordNotFound(f"context record not found: {record_id}")
        moment = self._now_ts() if now is None else float(now)
        history: List[Dict[str, Any]] = []
        try:
            for item in self.intelligence.history(record_id):
                history.append(
                    ContextRecord.from_fact(item, now=moment).to_dict(
                        include_text=True, include_meta=True
                    )
                )
        except Exception:  # noqa: BLE001 - history is advisory
            history = []
        related_conflicts: List[Dict[str, Any]] = []
        if str(getattr(record, "status", "")) == STATUS_CONFLICTED:
            rivals = [
                candidate
                for candidate in self._safe_records()
                if getattr(candidate, "id", "") != record_id
                and str(getattr(candidate, "status", "")) in ("", STATUS_ACTIVE)
                and find_conflicts(
                    str(getattr(record, "text", "")),
                    [candidate],
                    project=str(getattr(record, "project", "") or ""),
                )
            ]
            related_conflicts = [
                ContextRecord.from_fact(item, now=moment).to_dict(
                    include_text=True, include_meta=True
                )
                for item in rivals
            ]
        else:
            rivals = [
                candidate
                for candidate in self._safe_records()
                if getattr(candidate, "id", "") != record_id
                and str(getattr(candidate, "status", "")) in ("", STATUS_ACTIVE)
                and find_conflicts(
                    str(getattr(record, "text", "")),
                    [candidate],
                    project=str(getattr(record, "project", "") or ""),
                )
            ]
            related_conflicts = [
                ContextRecord.from_fact(item, now=moment).to_dict(
                    include_text=True, include_meta=True
                )
                for item in rivals
            ]
        view = ContextRecord.from_fact(record, now=moment)
        return {
            "record": view.to_dict(include_text=True, include_meta=True),
            "history": history,
            "conflicts": related_conflicts,
            "lifecycle": {
                "status": view.status,
                "supersedes": str(getattr(record, "supersedes", "") or ""),
                "superseded_by": str(getattr(record, "superseded_by", "") or ""),
                "deletion": "Use `jarvis memory forget <query>` for destructive deletion; context corrections preserve history.",
            },
        }

    def conflicts(self, *, project: str = "", all_projects: bool = False) -> List[ConflictSummary]:
        scope, _resolution, _candidates = self._resolve_scope(
            project, all_projects=all_projects
        )
        moment = self._now_ts()
        records = self._safe_records()
        in_scope: List[Any] = []
        for record in records:
            record_project = str(getattr(record, "project", "") or "").strip().lower()
            if not all_projects:
                if scope:
                    if record_project and record_project != scope:
                        continue
                elif record_project:
                    continue
            in_scope.append(record)
        summaries: List[ConflictSummary] = []
        seen_ids: set[str] = set()
        for record in in_scope:
            if str(getattr(record, "status", "")) != STATUS_CONFLICTED:
                continue
            record_id = str(getattr(record, "id", "") or "")
            rivals = [
                candidate
                for candidate in in_scope
                if getattr(candidate, "id", "") != record_id
                and str(getattr(candidate, "status", "")) in ("", STATUS_ACTIVE)
                and find_conflicts(
                    str(getattr(record, "text", "")),
                    [candidate],
                    project=str(getattr(record, "project", "") or ""),
                )
            ]
            ids = [record_id, *[str(getattr(item, "id", "") or "") for item in rivals]]
            summaries.append(
                ConflictSummary(
                    reason="stored_conflicted",
                    record_ids=ids,
                    records=[
                        ContextRecord.from_fact(item, now=moment).to_dict(
                            include_text=True, include_meta=True
                        )
                        for item in [record, *rivals]
                    ],
                    project=str(getattr(record, "project", "") or ""),
                )
            )
            seen_ids.add(record_id)
        active = [
            record
            for record in in_scope
            if str(getattr(record, "status", STATUS_ACTIVE) or STATUS_ACTIVE)
            in ("", STATUS_ACTIVE)
        ]
        for index, left in enumerate(active):
            for right in active[index + 1 :]:
                left_id = str(getattr(left, "id", "") or id(left))
                right_id = str(getattr(right, "id", "") or id(right))
                pair = tuple(sorted([left_id, right_id]))
                if pair in handled_pair_set(summaries):
                    continue
                if find_conflicts(
                    str(getattr(left, "text", "")),
                    [right],
                    project=str(getattr(left, "project", "") or ""),
                ):
                    summaries.append(
                        ConflictSummary(
                            reason="active_records_disagree",
                            record_ids=[left_id, right_id],
                            records=[
                                ContextRecord.from_fact(left, now=moment).to_dict(
                                    include_text=True, include_meta=True
                                ),
                                ContextRecord.from_fact(right, now=moment).to_dict(
                                    include_text=True, include_meta=True
                                ),
                            ],
                            project=str(getattr(left, "project", "") or ""),
                        )
                    )
        return summaries

    def stale_records(
        self,
        *,
        project: str = "",
        all_projects: bool = False,
    ) -> List[ContextRecord]:
        return [
            record
            for record in self.list_records(
                project=project,
                all_projects=all_projects,
                include_superseded=False,
            )
            if record.stale and record.status in ("", STATUS_ACTIVE)
        ]

    def projects_view(self, *, include_orphans: bool = True) -> List[ProjectView]:
        return self.project_intelligence().list_projects(include_orphans=include_orphans)

    def project_view(self, slug: str) -> ProjectView:
        return self.project_intelligence().project(slug)

    def recommendations(
        self,
        *,
        project: str = "",
        max_items: int = 25,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        intelligence = self.project_intelligence()
        if project:
            try:
                key = normalize_slug(project)
            except ProjectSlugError as exc:
                raise ContextValidationError(str(exc)) from exc
            views = [intelligence.project(key)]
            scope = {"project": key, "mode": "explicit"}
        else:
            all_views = intelligence.list_projects(include_orphans=True)
            # Only views with real data or explicit registration are considered
            # active; empty registry entries are still shown so the user can
            # see that nothing is recorded for them.
            views = [view for view in all_views if view.has_data]
            scope = {"project": "", "mode": "all_active"}
        items = recommendations(
            views,
            now=now if now is not None else self._now,
            max_items=max_items,
        )
        return {
            "scope": scope,
            "count": len(items),
            "recommendations": [item.to_dict() for item in items],
            "auto_executed": False,
        }

    # -- writes / user control ---------------------------------------------

    def _validate_write_category(self, category: str) -> str:
        if not category:
            return ""
        normalized = normalize_category(category)
        if not normalized:
            raise ContextValidationError(
                f"Unknown context category {category!r}; choose one of: "
                + ", ".join(CONTEXT_CATEGORIES)
            )
        return normalized

    def remember(
        self,
        text: str,
        *,
        category: str = "",
        project: str = "",
        provenance: str = PROV_USER_PROVIDED,
        importance: Optional[float] = None,
        meta: Optional[Mapping[str, Any]] = None,
        kind: str = KIND_FACT,
        protect_existing: Optional[bool] = None,
    ) -> ContextWriteOutcome:
        if not str(text or "").strip():
            raise ContextValidationError("context text must not be empty")
        normalized_category = self._validate_write_category(category)
        raw_provenance = str(provenance or "").strip()
        label = normalize_provenance(raw_provenance)
        if not label:
            raise ContextValidationError(
                f"Unknown provenance {provenance!r}; choose one of: "
                "user_provided, user_approved, verified_system, imported, derived, "
                "unverified_inference"
            )
        try:
            scope = normalize_slug(project) if project else ""
        except ProjectSlugError as exc:
            raise ContextValidationError(str(exc)) from exc
        if scope:
            # Write into a named scope registers activity; explicit registration
            # still happens through `jarvis memory project add`.
            self.projects.touch(scope)
        merged_meta: Dict[str, Any] = dict(meta or {})
        merged_meta["provenance"] = label
        if normalized_category:
            merged_meta.setdefault("category", normalized_category)
        if label == PROV_UNVERIFIED_INFERENCE:
            merged_meta["inferred"] = True

        # An inference that duplicates an existing current record must not
        # downgrade it through the store's untrusted-duplicate rule.
        if label == PROV_UNVERIFIED_INFERENCE:
            existing = self._find_duplicate(
                str(text).strip(), scope=scope, kind=kind
            )
            if existing is not None:
                outcome = RememberOutcome(
                    record=existing,
                    duplicate=True,
                    quarantined=True,
                )
                return ContextWriteOutcome(
                    outcome=outcome,
                    record=ContextRecord.from_fact(
                        self.store.get(getattr(existing, "id", ""))
                        if getattr(existing, "id", "")
                        else existing,
                        now=self._now_ts(),
                    ),
                    read_back_verified=True,
                    action="remember",
                )

        credentials = provenance_for_write(
            label,
            source="",
            trust="",
        )
        source = credentials["source"]
        trust = credentials["trust"]
        if label == PROV_UNVERIFIED_INFERENCE:
            trust = TRUST_UNTRUSTED
        else:
            # Authoritative labels still pass through the injection scanner via
            # the existing remember() default: trust is only forced for the
            # quarantined inference case.  A manually supplied hostile string is
            # stored as quarantine evidence, not made recallable.
            trust = ""

        protected = (
            normalized_category in {"goal", "preference", "decision", "constraint"}
            if protect_existing is None
            else bool(protect_existing)
        )
        resolved_importance = (
            float(importance)
            if importance is not None
            else CATEGORY_IMPORTANCE.get(normalized_category, 0.5)
        )
        outcome = self.intelligence.remember(
            str(text).strip(),
            source=source,
            project=scope,
            kind=kind,
            importance=resolved_importance,
            trust=trust,
            category=normalized_category,
            meta=merged_meta,
            protect_existing=protected,
        )
        record = self._verify_read_back(outcome)
        return ContextWriteOutcome(
            outcome=outcome,
            record=record,
            read_back_verified=record is not None,
            action="remember",
        )

    def _find_duplicate(
        self, text: str, *, scope: str, kind: str = KIND_FACT
    ) -> Optional[Fact]:
        lowered = str(text).strip().lower()
        for record in self._safe_records():
            if (
                str(getattr(record, "text", "")).strip().lower() == lowered
                and str(getattr(record, "project", "") or "") == scope
                and str(getattr(record, "kind", "") or KIND_FACT) == kind
                and str(getattr(record, "status", "") or STATUS_ACTIVE)
                in ("", STATUS_ACTIVE, STATUS_CONFLICTED)
            ):
                return record
        return None

    def _verify_read_back(self, outcome: RememberOutcome) -> Optional[ContextRecord]:
        record = outcome.record
        if record is None:
            return None
        record_id = str(getattr(record, "id", "") or "")
        stored = None
        if record_id:
            try:
                stored = self.store.get(record_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Context write read-back failed: %s", exc)
                return None
        if stored is None:
            return None
        if str(getattr(stored, "text", "")) != str(getattr(record, "text", "")):
            return None
        return ContextRecord.from_fact(stored, now=self._now_ts())

    def approve(
        self,
        record_id: str,
        *,
        note: str = "",
        approver: str = "user",
    ) -> ContextWriteOutcome:
        """Explicitly approve a stored inference/reference as user-approved."""
        record = self._get_record_or_raise(record_id)
        status = str(getattr(record, "status", STATUS_ACTIVE) or STATUS_ACTIVE)
        if status == STATUS_CONFLICTED:
            raise ContextValidationError(
                "Cannot approve a conflicted record; resolve the conflict first."
            )
        if status == STATUS_SUPERSEDED:
            raise ContextValidationError(
                "Cannot approve a superseded record; inspect its history and correct the current record."
            )
        meta = record_meta(record)
        previous = provenance_of(record)
        now = self._now_ts()
        meta.update(
            {
                "provenance": PROV_USER_APPROVED,
                "previous_provenance": previous,
                "approved_by": approver,
                "approved_at": now,
                "approval_note": str(note or ""),
                "inferred": False,
                "user_approved": True,
            }
        )
        updated = self.store.update(
            record_id,
            trust=TRUST_TRUSTED,
            meta=meta,
        )
        if not updated:
            raise ContextError(f"Could not update record {record_id}")
        stored = self._get_record_or_raise(record_id)
        verified = bool(
            stored is not None
            and str(getattr(stored, "trust", "")) == TRUST_TRUSTED
            and provenance_of(stored) == PROV_USER_APPROVED
        )
        view = ContextRecord.from_fact(stored, now=self._now_ts())
        return ContextWriteOutcome(
            outcome=RememberOutcome(record=stored),
            record=view,
            read_back_verified=verified,
            action="approve",
        )

    def correct(
        self,
        record_id: str,
        new_text: str,
        *,
        category: Optional[str] = None,
        meta: Optional[Mapping[str, Any]] = None,
        provenance: str = PROV_USER_PROVIDED,
        note: str = "",
    ) -> ContextWriteOutcome:
        """Record an explicit user correction while keeping the old record."""
        if not str(new_text or "").strip():
            raise ContextValidationError("corrected text must not be empty")
        record = self._get_record_or_raise(record_id)
        status = str(getattr(record, "status", STATUS_ACTIVE) or STATUS_ACTIVE)
        if status == STATUS_SUPERSEDED:
            raise ContextValidationError(
                "This record is already superseded; inspect the current record instead."
            )
        old_category = record_category(record)
        target_category = (
            self._validate_write_category(category)
            if category is not None
            else old_category
        )
        label = normalize_provenance(provenance)
        if not label:
            raise ContextValidationError(f"Unknown provenance: {provenance!r}")
        merged_meta: Dict[str, Any] = dict(meta or {})
        merged_meta.update(
            {
                "provenance": label,
                "corrected_from": record_id,
                "correction_note": str(note or ""),
                "corrected_at": self._now_ts(),
            }
        )
        if target_category:
            merged_meta.setdefault("category", target_category)
        scope = str(getattr(record, "project", "") or "")
        kind = str(getattr(record, "kind", "") or KIND_FACT)
        credentials = provenance_for_write(label, source="", trust="")
        trust = TRUST_UNTRUSTED if label == PROV_UNVERIFIED_INFERENCE else ""
        if label == PROV_UNVERIFIED_INFERENCE:
            merged_meta["inferred"] = True

        # If text is unchanged, update category/meta on the existing record
        # rather than creating a duplicate with no history.
        if str(getattr(record, "text", "")).strip().lower() == str(new_text).strip().lower():
            meta_update = dict(record_meta(record))
            meta_update.update(merged_meta)
            self.store.update(
                record_id,
                category=target_category,
                meta=meta_update,
            )
            stored = self._get_record_or_raise(record_id)
            return ContextWriteOutcome(
                outcome=RememberOutcome(record=stored, duplicate=True),
                record=ContextRecord.from_fact(stored, now=self._now_ts()),
                read_back_verified=True,
                action="correct",
            )

        outcome = self.intelligence.remember(
            str(new_text).strip(),
            source=credentials["source"],
            project=scope,
            kind=kind,
            importance=float(getattr(record, "importance", 0.5) or 0.5),
            trust=trust,
            category=target_category,
            meta=merged_meta,
            protect_existing=False,
        )
        new_record = outcome.record
        if (
            new_record is not None
            and outcome.written
            and not outcome.conflicts
            and str(getattr(new_record, "id", "")) != record_id
        ):
            # If the conflict parser did not recognise the rewrite as the same
            # subject, an explicit correction still retires the old record and
            # preserves it in the supersede chain.
            if str(getattr(new_record, "supersedes", "") or "") == "":
                self.store.update(new_record.id, supersedes=record_id)
            if str(getattr(record, "status", "") or STATUS_ACTIVE) in (
                "",
                STATUS_ACTIVE,
                STATUS_CONFLICTED,
            ):
                self.store.update(
                    record_id,
                    status=STATUS_SUPERSEDED,
                    superseded_by=new_record.id,
                )
        record_view = self._verify_read_back(outcome)
        return ContextWriteOutcome(
            outcome=outcome,
            record=record_view,
            read_back_verified=record_view is not None,
            action="correct",
        )

    def mark_irrelevant(
        self,
        record_id: str,
        *,
        reason: str = "",
    ) -> ContextWriteOutcome:
        """Mark a record irrelevant via the existing superseded lifecycle."""
        record = self._get_record_or_raise(record_id)
        status = str(getattr(record, "status", STATUS_ACTIVE) or STATUS_ACTIVE)
        if status == STATUS_SUPERSEDED:
            raise ContextValidationError(
                "Record is already superseded or marked irrelevant."
            )
        meta = record_meta(record)
        meta.update(
            {
                "irrelevant_by": "user",
                "irrelevant_reason": str(reason or ""),
                "marked_irrelevant_at": self._now_ts(),
                "irrelevant_original_status": status,
                "irrelevant": True,
            }
        )
        updated = self.store.update(
            record_id,
            status=STATUS_SUPERSEDED,
            meta=meta,
        )
        if not updated:
            raise ContextError(f"Could not update record {record_id}")
        stored = self._get_record_or_raise(record_id)
        return ContextWriteOutcome(
            outcome=RememberOutcome(record=stored),
            record=ContextRecord.from_fact(stored, now=self._now_ts()),
            read_back_verified=str(getattr(stored, "status", "")) == STATUS_SUPERSEDED,
            action="irrelevant",
        )

    def resolve_conflict(
        self,
        record_id: str,
        *,
        keep: Optional[str] = None,
        discard: bool = False,
        note: str = "",
    ) -> Dict[str, Any]:
        record = self._get_record_or_raise(record_id)
        resolved = self.intelligence.resolve(record_id, keep=keep, discard=discard)
        if not resolved:
            raise ContextValidationError(
                "Conflict could not be resolved: record is not conflicted or the winner is invalid."
            )
        stored = self._get_record_or_raise(record_id)
        meta = record_meta(stored)
        meta.update(
            {
                "resolved_by": "user",
                "resolved_at": self._now_ts(),
                "resolution_note": str(note or ""),
                "resolution": "discarded" if discard else ("kept" if keep in (None, record_id) else f"kept:{keep}"),
            }
        )
        self.store.update(record_id, meta=meta)
        stored = self._get_record_or_raise(record_id)
        return {
            "resolved": True,
            "record": ContextRecord.from_fact(stored, now=self._now_ts()).to_dict(
                include_text=True, include_meta=True
            ),
        }

    def _get_record_or_raise(self, record_id: str) -> Fact:
        if not record_id:
            raise ContextRecordNotFound("a record id is required")
        try:
            record = self.store.get(record_id)
        except Exception as exc:  # noqa: BLE001
            raise ContextError(f"Could not read record: {exc}") from exc
        if record is None:
            raise ContextRecordNotFound(f"context record not found: {record_id}")
        return record


def handled_pair_set(summaries: Sequence[ConflictSummary]) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for summary in summaries:
        record_ids = [rid for rid in summary.record_ids if rid]
        for index, left in enumerate(record_ids):
            for right in record_ids[index + 1 :]:
                pairs.add(tuple(sorted([left, right])))
    return pairs


__all__ = [
    "ContextEngine",
    "ContextError",
    "ContextRecordNotFound",
    "ContextValidationError",
    "ContextWriteOutcome",
]
