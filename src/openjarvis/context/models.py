"""Structured personal-context models over the existing fact store.

Mission 12 does not introduce a second memory database.  A personal-context
record *is* a :class:`openjarvis.memory.store.Fact` with an optional
``category`` and structured ``meta``; trust, conflict, supersession,
quarantine and lifecycle semantics remain owned by ``MemoryIntelligence`` and
the fact store.  This module adds the vocabulary on top:

* context categories (goal, project, preference, decision, ongoing work,
  knowledge, constraint, milestone, blocker),
* provenance labels that distinguish who stands behind a record,
* small read-only dataclasses used by retrieval, project intelligence,
  recommendations and the CLI.

Everything here is JSON-serialisable and contains no hidden mutable state.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from openjarvis.memory.recall import RECENCY_HALF_LIFE_DAYS, recency
from openjarvis.memory.store import (
    KIND_FACT,
    STATUS_ACTIVE,
    STATUS_CONFLICTED,
    STATUS_SUPERSEDED,
    TRUST_AUTO,
    TRUST_TRUSTED,
    TRUST_UNTRUSTED,
    Fact,
)

# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------

CATEGORY_GOAL = "goal"
CATEGORY_PROJECT = "project"
CATEGORY_PREFERENCE = "preference"
CATEGORY_DECISION = "decision"
CATEGORY_ONGOING_WORK = "ongoing_work"
CATEGORY_KNOWLEDGE = "knowledge"
CATEGORY_CONSTRAINT = "constraint"
CATEGORY_MILESTONE = "milestone"
CATEGORY_BLOCKER = "blocker"

CONTEXT_CATEGORIES = (
    CATEGORY_GOAL,
    CATEGORY_PROJECT,
    CATEGORY_PREFERENCE,
    CATEGORY_DECISION,
    CATEGORY_ONGOING_WORK,
    CATEGORY_KNOWLEDGE,
    CATEGORY_CONSTRAINT,
    CATEGORY_MILESTONE,
    CATEGORY_BLOCKER,
)

_CATEGORY_ALIASES = {
    "goals": CATEGORY_GOAL,
    "objective": CATEGORY_GOAL,
    "objectives": CATEGORY_GOAL,
    "projects": CATEGORY_PROJECT,
    "preferences": CATEGORY_PREFERENCE,
    "prefer": CATEGORY_PREFERENCE,
    "decisions": CATEGORY_DECISION,
    "ongoing": CATEGORY_ONGOING_WORK,
    "work": CATEGORY_ONGOING_WORK,
    "ongoing-work": CATEGORY_ONGOING_WORK,
    "ongoingwork": CATEGORY_ONGOING_WORK,
    "knowledge": CATEGORY_KNOWLEDGE,
    "fact": CATEGORY_KNOWLEDGE,
    "facts": CATEGORY_KNOWLEDGE,
    "constraints": CATEGORY_CONSTRAINT,
    "requirement": CATEGORY_CONSTRAINT,
    "requirements": CATEGORY_CONSTRAINT,
    "milestones": CATEGORY_MILESTONE,
    "blockers": CATEGORY_BLOCKER,
    "blocked": CATEGORY_BLOCKER,
}

#: Categories where the user's existing record must not be silently replaced
#: by a later write unless the caller explicitly allows supersession.
PROTECTED_CATEGORIES = frozenset(
    {
        CATEGORY_GOAL,
        CATEGORY_PREFERENCE,
        CATEGORY_DECISION,
        CATEGORY_CONSTRAINT,
    }
)

#: Default ranking prior per category.  A decision or hard constraint matters
#: more than incidental knowledge when lexical relevance ties.
CATEGORY_IMPORTANCE: Dict[str, float] = {
    CATEGORY_GOAL: 0.85,
    CATEGORY_PROJECT: 0.70,
    CATEGORY_PREFERENCE: 0.75,
    CATEGORY_DECISION: 0.85,
    CATEGORY_ONGOING_WORK: 0.65,
    CATEGORY_KNOWLEDGE: 0.50,
    CATEGORY_CONSTRAINT: 0.90,
    CATEGORY_MILESTONE: 0.75,
    CATEGORY_BLOCKER: 0.80,
    "": 0.50,
}

#: Age (days) after which a record is reported as possibly stale.  Staleness
#: is a review hint, never an automatic deletion or a claim that it is wrong.
CATEGORY_STALE_DAYS: Dict[str, float] = {
    CATEGORY_GOAL: 90.0,
    CATEGORY_PROJECT: 60.0,
    CATEGORY_PREFERENCE: 180.0,
    CATEGORY_DECISION: 180.0,
    CATEGORY_ONGOING_WORK: 14.0,
    CATEGORY_KNOWLEDGE: 365.0,
    CATEGORY_CONSTRAINT: 180.0,
    CATEGORY_MILESTONE: 180.0,
    CATEGORY_BLOCKER: 30.0,
    "": 180.0,
}

# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------

PROV_USER_PROVIDED = "user_provided"
PROV_USER_APPROVED = "user_approved"
PROV_VERIFIED_SYSTEM = "verified_system"
PROV_IMPORTED = "imported"
PROV_DERIVED = "derived"
PROV_UNVERIFIED_INFERENCE = "unverified_inference"

PROVENANCE_LABELS = (
    PROV_USER_PROVIDED,
    PROV_USER_APPROVED,
    PROV_VERIFIED_SYSTEM,
    PROV_IMPORTED,
    PROV_DERIVED,
    PROV_UNVERIFIED_INFERENCE,
)

#: Only records whose provenance is one of these may act as authoritative
#: planning facts.  Imported, derived and inferred statements are stored and
#: searchable, but they are not allowed to override or silently stand in for a
#: user-provided/approved or verified-system record.
AUTHORITATIVE_PROVENANCE = frozenset(
    {
        PROV_USER_PROVIDED,
        PROV_USER_APPROVED,
        PROV_VERIFIED_SYSTEM,
    }
)

_PROVENANCE_ALIASES = {
    "user": PROV_USER_PROVIDED,
    "user-provided": PROV_USER_PROVIDED,
    "user_provided": PROV_USER_PROVIDED,
    "provided": PROV_USER_PROVIDED,
    "approved": PROV_USER_APPROVED,
    "user-approved": PROV_USER_APPROVED,
    "user_approved": PROV_USER_APPROVED,
    "verified": PROV_VERIFIED_SYSTEM,
    "verified-system": PROV_VERIFIED_SYSTEM,
    "verified_system": PROV_VERIFIED_SYSTEM,
    "system": PROV_VERIFIED_SYSTEM,
    "import": PROV_IMPORTED,
    "imported": PROV_IMPORTED,
    "derived": PROV_DERIVED,
    "summary": PROV_DERIVED,
    "inferred": PROV_UNVERIFIED_INFERENCE,
    "inference": PROV_UNVERIFIED_INFERENCE,
    "unverified": PROV_UNVERIFIED_INFERENCE,
    "unverified-inference": PROV_UNVERIFIED_INFERENCE,
    "unverified_inference": PROV_UNVERIFIED_INFERENCE,
}

_PROVENANCE_SOURCE = {
    PROV_USER_PROVIDED: "user",
    PROV_USER_APPROVED: "user-approved",
    PROV_VERIFIED_SYSTEM: "system:verified",
    # Imported documents and derived notes join the existing document/auto
    # channels so the normal supersession rules apply within their channel.
    PROV_IMPORTED: "doc:import",
    PROV_DERIVED: "auto:derived",
    PROV_UNVERIFIED_INFERENCE: "auto:inferred",
}

_PROVENANCE_TRUST = {
    PROV_USER_PROVIDED: TRUST_TRUSTED,
    PROV_USER_APPROVED: TRUST_TRUSTED,
    PROV_VERIFIED_SYSTEM: TRUST_TRUSTED,
    PROV_IMPORTED: TRUST_AUTO,
    PROV_DERIVED: TRUST_AUTO,
    PROV_UNVERIFIED_INFERENCE: TRUST_UNTRUSTED,
}

# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------


def normalize_category(value: Any) -> str:
    """Return a canonical context category, or ``""`` for unknown/blank."""
    text = str(value or "").strip().lower().replace(" ", "_")
    if not text:
        return ""
    if text in CONTEXT_CATEGORIES:
        return text
    return _CATEGORY_ALIASES.get(text, "")


def normalize_provenance(value: Any) -> str:
    """Return a canonical provenance label, or ``""`` when unrecognised."""
    text = str(value or "").strip().lower().replace(" ", "_")
    if not text:
        return ""
    if text in PROVENANCE_LABELS:
        return text
    return _PROVENANCE_ALIASES.get(text, "")


def provenance_for_write(
    provenance: str,
    *,
    source: str = "",
    trust: str = "",
) -> Dict[str, str]:
    """Map a requested provenance label to source/trust for a fact write.

    ``unverified_inference`` is deliberately quarantined (``trust=untrusted``)
    and tagged ``meta["inferred"]=True`` by the engine.  An unknown label is
    not silently treated as user-provided: it falls back to the existing
    source/trust channel semantics.
    """
    label = normalize_provenance(provenance)
    if not label:
        return {"source": source, "trust": trust, "provenance": ""}
    return {
        "source": source or _PROVENANCE_SOURCE[label],
        "trust": trust or _PROVENANCE_TRUST[label],
        "provenance": label,
    }


def provenance_of(record: Any) -> str:
    """Best-effort provenance label for an existing fact record.

    Explicit metadata wins.  Legacy records are mapped conservatively:
    quarantined text is always unverified inference, document/import sources
    are imported, automatic extraction is derived, and only a manually
    trusted record is treated as user-provided.  There is no legacy equivalent
    of user-approved or verified-system, so those are never invented.
    """
    meta = getattr(record, "meta", None)
    if isinstance(meta, Mapping):
        explicit = normalize_provenance(meta.get("provenance"))
        if explicit:
            return explicit
        if meta.get("inferred") is True:
            return PROV_UNVERIFIED_INFERENCE
        if meta.get("approved_by") or meta.get("user_approved") is True:
            return PROV_USER_APPROVED
        if meta.get("verified_by") or meta.get("verified") is True:
            return PROV_VERIFIED_SYSTEM
    trust = str(getattr(record, "trust", "") or "").strip().lower()
    source = str(getattr(record, "source", "") or "").strip().lower()
    if trust == TRUST_UNTRUSTED or not trust:
        return PROV_UNVERIFIED_INFERENCE
    if source.startswith(("doc", "file:", "index", "import")):
        return PROV_IMPORTED
    if trust == TRUST_TRUSTED:
        if source.startswith("system"):
            return PROV_VERIFIED_SYSTEM
        return PROV_USER_PROVIDED
    return PROV_DERIVED


def is_authoritative(record: Any) -> bool:
    """Whether *record* is current, recallable and authoritative."""
    recallable = getattr(record, "recallable", None)
    if recallable is None:
        recallable = bool(getattr(record, "trusted_for_recall", False))
    if not recallable:
        return False
    if str(getattr(record, "status", STATUS_ACTIVE) or STATUS_ACTIVE) not in (
        "",
        STATUS_ACTIVE,
    ):
        return False
    return provenance_of(record) in AUTHORITATIVE_PROVENANCE


def source_for_provenance(provenance: str) -> str:
    label = normalize_provenance(provenance)
    return _PROVENANCE_SOURCE.get(label, "")


def trust_for_provenance(provenance: str) -> str:
    label = normalize_provenance(provenance)
    return _PROVENANCE_TRUST.get(label, "")


# ---------------------------------------------------------------------------
# Record helpers
# ---------------------------------------------------------------------------


def record_category(record: Any) -> str:
    """Category of *record*, with a conservative legacy fallback."""
    category = normalize_category(getattr(record, "category", ""))
    if category:
        return category
    meta = getattr(record, "meta", None)
    if isinstance(meta, Mapping):
        category = normalize_category(meta.get("category"))
        if category:
            return category
    return ""


def record_meta(record: Any) -> Dict[str, Any]:
    meta = getattr(record, "meta", None)
    return dict(meta) if isinstance(meta, Mapping) else {}


def _parse_timestamp(value: Any) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        pass
    try:
        from datetime import datetime, timezone

        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (ValueError, TypeError, OverflowError):
        return 0.0


def due_timestamp(record: Any) -> float:
    """Explicit due/deadline timestamp stored in metadata, or ``0.0``.

    Deadlines are never inferred from text or from task age.  Only an explicit
    timestamp in structured metadata counts.
    """
    meta = record_meta(record)
    for key in ("due_at", "deadline_at", "due"):
        if key in meta:
            parsed = _parse_timestamp(meta.get(key))
            if parsed > 0:
                return parsed
    return 0.0


def stale_info(
    record: Any,
    *,
    now: Optional[float] = None,
) -> tuple[bool, str]:
    """Return ``(is_stale, human_reason)`` without mutating anything.

    A record with no timestamp has unknown age and is not labelled stale; an
    explicit stale flag in metadata is respected.  Superseded records are
    history rather than stale facts.
    """
    status = str(getattr(record, "status", STATUS_ACTIVE) or STATUS_ACTIVE)
    if status == STATUS_SUPERSEDED:
        return (False, "")
    meta = record_meta(record)
    if meta.get("stale") is True or meta.get("stale_reason"):
        return (True, str(meta.get("stale_reason") or "marked stale"))
    created = float(getattr(record, "created_at", 0.0) or 0.0)
    if created <= 0:
        return (False, "")
    category = record_category(record)
    threshold = float(meta.get("stale_after_days") or CATEGORY_STALE_DAYS.get(category, 180.0))
    moment = time.time() if now is None else float(now)
    age_days = max(0.0, (moment - created) / 86400.0)
    if age_days > threshold:
        return (True, f"older than {int(threshold)} days")
    return (False, "")


def record_updated_at(record: Any) -> float:
    updated = float(getattr(record, "updated_at", 0.0) or 0.0)
    created = float(getattr(record, "created_at", 0.0) or 0.0)
    return max(updated, created)


def normalize_text_key(text: str) -> str:
    """Normalised text for deduplication: case, spacing, edge punctuation."""
    collapsed = " ".join(str(text or "").lower().split())
    return collapsed.strip(" .,;:!?\"'")


def stable_id(prefix: str, *parts: Any) -> str:
    digest = hashlib.sha256(
        "\x1f".join(str(part or "") for part in parts).encode("utf-8")
    ).hexdigest()[:16]
    return f"{prefix}_{digest}"


@dataclass(slots=True)
class ContextRecord:
    """Read-only view of one fact as personal context."""

    id: str
    text: str
    category: str
    project: str
    provenance: str
    authoritative: bool
    trust: str
    status: str
    kind: str
    source: str
    importance: float
    created_at: float
    updated_at: float
    stale: bool = False
    stale_reason: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_fact(
        cls,
        fact: Any,
        *,
        now: Optional[float] = None,
    ) -> "ContextRecord":
        stale, reason = stale_info(fact, now=now)
        created = float(getattr(fact, "created_at", 0.0) or 0.0)
        return cls(
            id=str(getattr(fact, "id", "") or ""),
            text=str(getattr(fact, "text", "") or ""),
            category=record_category(fact),
            project=str(getattr(fact, "project", "") or ""),
            provenance=provenance_of(fact),
            authoritative=is_authoritative(fact),
            trust=str(getattr(fact, "trust", "") or ""),
            status=str(getattr(fact, "status", "") or STATUS_ACTIVE),
            kind=str(getattr(fact, "kind", "") or KIND_FACT),
            source=str(getattr(fact, "source", "") or ""),
            importance=float(getattr(fact, "importance", 0.5) or 0.0),
            created_at=created,
            updated_at=max(created, float(getattr(fact, "updated_at", 0.0) or 0.0)),
            stale=stale,
            stale_reason=reason,
            meta=record_meta(fact),
        )

    def to_dict(self, *, include_text: bool = True, include_meta: bool = True) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "id": self.id,
            "category": self.category,
            "project": self.project,
            "provenance": self.provenance,
            "authoritative": self.authoritative,
            "trust": self.trust,
            "status": self.status,
            "kind": self.kind,
            "source": self.source,
            "importance": round(self.importance, 4),
            "created_at": round(self.created_at, 3),
            "updated_at": round(self.updated_at, 3),
            "stale": self.stale,
            "stale_reason": self.stale_reason,
        }
        if include_text:
            data["text"] = self.text
        if include_meta:
            data["meta"] = dict(self.meta)
        return data


@dataclass(slots=True)
class RetrievedItem:
    """One selected record plus the exact signals that put it there."""

    record_id: str
    text: str
    category: str
    project: str
    provenance: str
    authoritative: bool
    trust: str
    source: str
    kind: str
    created_at: float
    score: float
    components: Dict[str, float] = field(default_factory=dict)
    reasons: List[str] = field(default_factory=list)
    stale: bool = False
    stale_reason: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self, *, include_text: bool = True, include_meta: bool = True) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "id": self.record_id,
            "category": self.category,
            "project": self.project,
            "provenance": self.provenance,
            "authoritative": self.authoritative,
            "trust": self.trust,
            "source": self.source,
            "kind": self.kind,
            "created_at": round(self.created_at, 3),
            "score": round(self.score, 6),
            "components": {key: round(value, 6) for key, value in self.components.items()},
            "reasons": list(self.reasons),
            "stale": self.stale,
            "stale_reason": self.stale_reason,
        }
        if include_text:
            data["text"] = self.text
        if include_meta:
            data["meta"] = dict(self.meta)
        return data


@dataclass(slots=True)
class ConflictSummary:
    """Evidence that two records disagree, never a chosen winner."""

    reason: str
    record_ids: List[str] = field(default_factory=list)
    records: List[Dict[str, Any]] = field(default_factory=list)
    project: str = ""

    def to_dict(self, *, include_text: bool = True) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "reason": self.reason,
            "record_ids": list(self.record_ids),
            "project": self.project,
        }
        if include_text:
            data["records"] = [dict(item) for item in self.records]
        return data


@dataclass(slots=True)
class ContextRetrievalResult:
    """Bounded, explainable retrieval result (counts + selected records)."""

    query: str = ""
    project: str = ""
    resolution: str = "global"
    resolution_candidates: List[str] = field(default_factory=list)
    items: List[RetrievedItem] = field(default_factory=list)
    conflicts: List[ConflictSummary] = field(default_factory=list)
    withheld: int = 0
    stale: int = 0
    candidates_scanned: int = 0
    dropped_by_score: int = 0
    dropped_by_budget: int = 0
    dropped_by_dedup: int = 0
    dropped_by_conflict: int = 0
    dropped_by_authority: int = 0
    chars: int = 0
    tokens: int = 0
    latency_ms: float = 0.0
    max_items: int = 0
    max_chars: int = 0
    max_tokens: int = 0
    provenance_distribution: Dict[str, int] = field(default_factory=dict)
    category_counts: Dict[str, int] = field(default_factory=dict)
    recognized_projects: List[str] = field(default_factory=list)
    active_projects: List[str] = field(default_factory=list)
    error: str = ""

    @property
    def record_ids(self) -> List[str]:
        return [item.record_id for item in self.items]

    @property
    def authoritative_items(self) -> List[RetrievedItem]:
        return [item for item in self.items if item.authoritative]

    def to_dict(
        self,
        *,
        include_text: bool = True,
        include_meta: bool = False,
    ) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "query": self.query,
            "project": self.project,
            "resolution": self.resolution,
            "resolution_candidates": list(self.resolution_candidates),
            "count": len(self.items),
            "record_ids": self.record_ids,
            "items": [
                item.to_dict(include_text=include_text, include_meta=include_meta)
                for item in self.items
            ],
            "conflicts": [
                conflict.to_dict(include_text=include_text)
                for conflict in self.conflicts
            ],
            "withheld": self.withheld,
            "stale": self.stale,
            "candidates_scanned": self.candidates_scanned,
            "dropped_by_score": self.dropped_by_score,
            "dropped_by_budget": self.dropped_by_budget,
            "dropped_by_dedup": self.dropped_by_dedup,
            "dropped_by_conflict": self.dropped_by_conflict,
            "dropped_by_authority": self.dropped_by_authority,
            "chars": self.chars,
            "tokens": self.tokens,
            "latency_ms": round(self.latency_ms, 3),
            "limits": {
                "max_items": self.max_items,
                "max_chars": self.max_chars,
                "max_tokens": self.max_tokens,
            },
            "provenance_distribution": dict(self.provenance_distribution),
            "category_counts": dict(self.category_counts),
            "recognized_projects": list(self.recognized_projects),
            "active_projects": list(self.active_projects),
        }
        if self.error:
            data["error"] = self.error
        return data

    def observability(self) -> Dict[str, Any]:
        """Metadata safe for telemetry/evidence: no record text or meta."""
        return self.to_dict(include_text=False, include_meta=False)


def token_estimate(text: str) -> int:
    """Whitespace token estimate, matching the document context helper."""
    return len(str(text or "").split())


__all__ = [
    "AUTHORITATIVE_PROVENANCE",
    "CATEGORY_BLOCKER",
    "CATEGORY_CONSTRAINT",
    "CATEGORY_DECISION",
    "CATEGORY_GOAL",
    "CATEGORY_IMPORTANCE",
    "CATEGORY_KNOWLEDGE",
    "CATEGORY_MILESTONE",
    "CATEGORY_ONGOING_WORK",
    "CATEGORY_PREFERENCE",
    "CATEGORY_PROJECT",
    "CATEGORY_STALE_DAYS",
    "CONTEXT_CATEGORIES",
    "ConflictSummary",
    "ContextRecord",
    "ContextRetrievalResult",
    "PROTECTED_CATEGORIES",
    "PROVENANCE_LABELS",
    "PROV_DERIVED",
    "PROV_IMPORTED",
    "PROV_UNVERIFIED_INFERENCE",
    "PROV_USER_APPROVED",
    "PROV_USER_PROVIDED",
    "PROV_VERIFIED_SYSTEM",
    "RECENCY_HALF_LIFE_DAYS",
    "RetrievedItem",
    "due_timestamp",
    "is_authoritative",
    "normalize_category",
    "normalize_provenance",
    "normalize_text_key",
    "provenance_for_write",
    "provenance_of",
    "recency",
    "record_category",
    "record_meta",
    "record_updated_at",
    "source_for_provenance",
    "stable_id",
    "stale_info",
    "token_estimate",
    "trust_for_provenance",
]
