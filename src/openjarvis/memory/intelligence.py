"""Persistent intelligence: remember, recall, resolve conflicts, consolidate.

This module is the policy layer over the fact store. The store only persists
records; the decisions that matter for trust live here, in one place:

* **remember** writes a scoped record and decides whether it *supersedes* an
  older value (same channel, later statement — tracked, never overwritten) or
  *conflicts* with it (different channel — both kept, neither recalled as fact,
  the user is asked);
* **recall** returns ranked, project-scoped, provenance-carrying records and
  reports what it withheld;
* **resolve** applies a human decision to a conflict;
* **consolidate** merges duplicate records without losing provenance and is
  safe to run twice.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from openjarvis.memory.conflicts import (
    SUBJECT_VARIANT,
    content_tokens,
    find_conflicts,
    parse_assertion,
    precedence,
    subject_match,
)
from openjarvis.memory.projects import ProjectStore, normalize_slug
from openjarvis.memory.recall import RecallResult, rank
from openjarvis.memory.store import (
    DEFAULT_IMPORTANCE,
    KIND_EVENT,
    KIND_FACT,
    RECORD_KINDS,
    STATUS_ACTIVE,
    STATUS_CONFLICTED,
    STATUS_SUPERSEDED,
    TRUST_UNTRUSTED,
    Fact,
    FactStore,
    classify_document_trust,
)

logger = logging.getLogger(__name__)

#: Source recorded for statements the person makes directly.
SOURCE_USER = "user"

#: Structured context categories whose existing records may not be silently
#: superseded when ``protect_existing`` is requested. A changed goal or a
#: revised decision is a *conflict* for the user to settle, not a routine
#: update a later statement can overwrite on its own.
PROTECTED_CONTEXT_CATEGORIES = frozenset(
    {"decision", "goal", "preference", "constraint"}
)

#: Minimum identifying words for an *event*. Episodic memory must record what
#: happened, not that a message was sent: "hi" or "thanks" is a turn, not an
#: episode, and storing it would fill the log with entries that can never answer
#: "when did we ship 2.4.0?".
MIN_EVENT_TOKENS = 2


def is_substantive_event(text: str) -> bool:
    """Whether *text* describes something worth remembering as an episode."""
    return len(content_tokens(text)) >= MIN_EVENT_TOKENS



@dataclass(slots=True)
class RememberOutcome:
    """What ``remember`` did, in enough detail to report honestly."""

    record: Optional[Fact]
    #: Older records this statement replaced (now ``superseded``).
    superseded: List[Fact] = field(default_factory=list)
    #: Records that contradict this statement from another channel. Non-empty
    #: means the statement was stored as ``conflicted`` and is not recallable.
    conflicts: List[Fact] = field(default_factory=list)
    #: True when an identical record already existed and nothing was written.
    duplicate: bool = False
    #: True when the statement was quarantined instead of being made recallable.
    quarantined: bool = False

    @property
    def needs_decision(self) -> bool:
        return bool(self.conflicts)

    @property
    def written(self) -> bool:
        return self.record is not None and not self.duplicate


@dataclass(slots=True)
class ConsolidationReport:
    """Result of one idempotent consolidation pass."""

    merged_groups: int = 0
    records_retired: int = 0
    #: Human-readable notes, one per merged group.
    notes: List[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.records_retired > 0


class MemoryIntelligence:
    """Scoped, conflict-aware, consolidating memory over a :class:`FactStore`."""

    def __init__(
        self,
        store: FactStore,
        *,
        projects: Optional[ProjectStore] = None,
    ) -> None:
        self._store = store
        self._projects = projects or ProjectStore()

    # -- projects -----------------------------------------------------------

    @property
    def projects(self) -> ProjectStore:
        return self._projects

    def ensure_project(self, slug: str, **kwargs: Any) -> str:
        """Validate *slug* and register it, returning the normalized slug."""
        normalized = normalize_slug(slug)
        self._projects.add(normalized, **kwargs)
        return normalized

    # -- write --------------------------------------------------------------

    def remember(
        self,
        text: str,
        *,
        source: str = SOURCE_USER,
        project: str = "",
        user_id: str = "",
        kind: str = KIND_FACT,
        importance: float = DEFAULT_IMPORTANCE,
        trust: str = "",
        occurred_at: Optional[float] = None,
        register_project: bool = False,
        category: str = "",
        meta: Optional[Dict[str, Any]] = None,
        protect_existing: bool = False,
    ) -> RememberOutcome:
        """Store *text* as a scoped record, resolving precedence honestly.

        ``trust`` defaults to the injection scanner's verdict on the text, so a
        hostile statement is stored as audit evidence and never recalled. Pass
        ``trust="trusted"`` only for text a person explicitly vouched for.

        ``category`` and ``meta`` attach structured personal-context data
        without changing trust or lifecycle rules. With ``protect_existing``,
        a same-channel update that would supersede an existing decision, goal,
        preference or constraint is downgraded to a conflict instead; the
        existing record is left untouched until the user decides.
        """
        text = (text or "").strip()
        if not text:
            return RememberOutcome(record=None)
        category = (category or "").strip().lower()
        meta = dict(meta or {}) if isinstance(meta, dict) else {}

        scope = normalize_slug(project) if project else ""
        scope_user = (user_id or "").strip()
        if scope and register_project:
            self._projects.add(scope)
        elif scope:
            # A write into a named scope is activity on it, whether or not the
            # project was declared first.
            self._projects.touch(scope)

        kind = (kind or KIND_FACT).strip().lower()
        if kind not in RECORD_KINDS:
            kind = KIND_FACT
        tier = (trust or "").strip().lower() or classify_document_trust(text)
        quarantined = tier == TRUST_UNTRUSTED

        existing = self._store.list()
        # Only a *fact* dedupes. The same sentence can describe two different
        # events ("deployed 2.4.0 to staging" happened on two days), and
        # collapsing them would erase an occurrence the user asked us to
        # remember. A pending claim dedupes as well: re-extracting the same
        # contradiction on every turn must not append a new copy each time.
        duplicate = None
        if kind == KIND_FACT:
            duplicate = next(
                (
                    record
                    for record in existing
                    if (record.project or "") == scope
                    and (record.user_id or "") == scope_user
                    and (record.kind or KIND_FACT) == kind
                    and record.text.strip().lower() == text.lower()
                    and record.status in ("", STATUS_ACTIVE, STATUS_CONFLICTED)
                ),
                None,
            )
        if duplicate is not None:
            pending = (
                [
                    record
                    for record in find_conflicts(
                        text, existing, project=scope, user_id=scope_user
                    )
                    if record.id != duplicate.id
                ]
                if duplicate.status == STATUS_CONFLICTED
                else []
            )
            return RememberOutcome(
                record=duplicate,
                conflicts=pending,
                duplicate=True,
                quarantined=quarantined,
            )

        # A quarantined statement is not allowed to supersede anything: it has
        # no authority to correct a value the user can see.
        conflicts: List[Fact] = []
        supersede_targets: List[Fact] = []
        if not quarantined and kind == KIND_FACT:
            # Episodes are occurrences, not values. An event sentence is never
            # compared for conflicts, so recording "Completed task: deploy X"
            # cannot be turned into a disputed current value.
            new_assertion = parse_assertion(text)
            for candidate in find_conflicts(
                text, existing, project=scope, user_id=scope_user
            ):
                old_assertion = parse_assertion(candidate.text)
                reworded = (
                    new_assertion is not None
                    and old_assertion is not None
                    and subject_match(new_assertion, old_assertion) == SUBJECT_VARIANT
                )
                # A reworded subject may be a correction or may be a different
                # field with the same name; only the user knows. Never let
                # rewording silently replace a value.
                protected = (
                    protect_existing
                    and (candidate.category or "").strip().lower()
                    in PROTECTED_CONTEXT_CATEGORIES
                )
                if (
                    not reworded
                    and not protected
                    and precedence(source, candidate.source) == "supersede"
                ):
                    supersede_targets.append(candidate)
                else:
                    conflicts.append(candidate)

        if conflicts:
            # Mixed or cross-channel disagreement: keep everything, recall
            # nothing of the new statement, and let a human decide.
            record = self._write(
                text,
                source=source,
                project=scope,
                user_id=scope_user,
                kind=kind,
                importance=importance,
                trust=tier,
                status=STATUS_CONFLICTED,
                created_at=occurred_at,
                category=category,
                meta=meta,
            )
            return RememberOutcome(
                record=record,
                superseded=[],
                conflicts=conflicts,
                quarantined=quarantined,
            )

        supersedes_id = supersede_targets[-1].id if supersede_targets else ""
        record = self._write(
            text,
            source=source,
            project=scope,
            user_id=scope_user,
            kind=kind,
            importance=importance,
            trust=tier,
            status=STATUS_ACTIVE,
            supersedes=supersedes_id,
            created_at=occurred_at,
            category=category,
            meta=meta,
        )
        if record is not None:
            for old in supersede_targets:
                self._store.update(
                    old.id,
                    status=STATUS_SUPERSEDED,
                    superseded_by=record.id,
                )
        return RememberOutcome(
            record=record,
            superseded=supersede_targets,
            quarantined=quarantined,
        )

    def remember_event(
        self,
        text: str,
        *,
        source: str = SOURCE_USER,
        project: str = "",
        user_id: str = "",
        occurred_at: Optional[float] = None,
        importance: float = DEFAULT_IMPORTANCE,
        category: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> RememberOutcome:
        """Store something that *happened*. Never compared for conflicts.

        An event is a point in time, not a current value, so two deployments do
        not contradict each other — they are two events. A message that carries
        no identifying words is refused: episodic memory records what happened,
        not that something was said.
        """
        if not is_substantive_event(text):
            return RememberOutcome(record=None)
        return self.remember(
            text,
            source=source,
            project=project,
            user_id=user_id,
            kind=KIND_EVENT,
            importance=importance,
            occurred_at=occurred_at,
            category=category,
            meta=meta,
        )

    def _write(
        self,
        text: str,
        *,
        source: str,
        project: str,
        user_id: str = "",
        kind: str,
        importance: float,
        trust: str,
        status: str,
        supersedes: str = "",
        created_at: Optional[float],
        category: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> Optional[Fact]:
        recorder = getattr(self._store, "record", None)
        if callable(recorder):
            return recorder(
                text,
                source=source,
                trust=trust,
                project=project,
                user_id=user_id,
                kind=kind,
                importance=importance,
                status=status,
                supersedes=supersedes,
                created_at=created_at,
                # Events are occurrences, not values: two identical event
                # sentences at different times are two events.
                dedupe=kind == KIND_FACT,
                category=category,
                meta=meta or {},
            )
        # Third-party store without the richer API: keep the fact, record it
        # with the legacy path so memory still works, and say so.
        added = self._store.add_with_trust(text, source=source, trust=trust)
        logger.info(
            "Fact store %r has no record() API; stored without scope/metadata",
            type(self._store).__name__,
        )
        if not added:
            return None
        return next(
            (
                fact
                for fact in self._store.list()
                if fact.text.strip().lower() == text.strip().lower()
            ),
            None,
        )

    # -- read ---------------------------------------------------------------

    def recall(
        self,
        query: str,
        *,
        project: str = "",
        user_id: str = "",
        limit: int = 5,
        now: Optional[float] = None,
    ) -> RecallResult:
        scope = normalize_slug(project) if project else ""
        return rank(
            self._store.list(),
            query,
            project=scope,
            user_id=(user_id or "").strip(),
            limit=limit,
            now=now,
        )

    def history(self, record_id: str) -> List[Fact]:
        listed = getattr(self._store, "history", None)
        if callable(listed):
            return listed(record_id)
        record = self._store.get(record_id)
        return [record] if record is not None else []

    def pending_conflicts(
        self,
        *,
        project: str = "",
        user_id: str = "",
    ) -> List[Fact]:
        """Conflicted records awaiting a human decision."""
        scope = normalize_slug(project) if project else ""
        scope_user = (user_id or "").strip()
        return [
            record
            for record in self._store.list()
            if record.status == STATUS_CONFLICTED
            and (not scope or (record.project or "") in ("", scope))
            and (not scope_user or (record.user_id or "") in ("", scope_user))
        ]

    # -- resolution ---------------------------------------------------------

    def resolve(
        self,
        record_id: str,
        *,
        keep: Optional[str] = None,
        discard: bool = False,
    ) -> bool:
        """Settle a conflict with a human decision.

        *record_id* is the **conflicted** statement; ``keep`` names the record
        whose value should remain current:

        * ``keep=record_id`` accepts the conflicted statement itself, and the
          values it disagreed with stop being current;
        * ``keep=<other id>`` rejects it - the other value stays current and the
          rejected statement is kept as history, pointing at what won;
        * ``discard=True`` stores no winner at all ("that claim was wrong").

        Nothing is ever deleted: the losing side is marked ``superseded`` and
        the chain is recorded in both directions, so the decision is auditable.
        """
        record = self._store.get(record_id)
        if record is None:
            return False
        if record.status != STATUS_CONFLICTED:
            return False
        if discard:
            return self._store.update(record.id, status=STATUS_SUPERSEDED)
        if keep and keep != record.id:
            winner = self._store.get(keep)
            if winner is None:
                return False
            # The rejected statement keeps its provenance and points at the
            # value that stands. The winner is not modified: it was already
            # current, and rewriting its source or date would falsify history.
            return self._store.update(
                record.id,
                status=STATUS_SUPERSEDED,
                superseded_by=winner.id,
            )
        # Accept the conflicted statement as the current value; the records it
        # disagreed with stay, but stop being current.
        rivals = [
            candidate
            for candidate in self._store.list()
            if candidate.id != record.id
            and candidate.status in ("", STATUS_ACTIVE)
            and (candidate.project or "") == (record.project or "")
            and (candidate.user_id or "") == (record.user_id or "")
        ]
        if not self._store.update(record.id, status=STATUS_ACTIVE):
            return False
        for rival in find_conflicts(
            record.text,
            rivals,
            project=record.project,
            user_id=(record.user_id or ""),
        ):
            self._store.update(
                rival.id, status=STATUS_SUPERSEDED, superseded_by=record.id
            )
        return True

    # -- consolidation ------------------------------------------------------

    def consolidate(self, *, dry_run: bool = False) -> ConsolidationReport:
        """Merge duplicate records, preserving provenance. Idempotent.

        A duplicate is a record whose text is the same once case, spacing and
        trailing punctuation are ignored, within the same project and kind. The
        **oldest** record is kept so the original timestamp and source survive;
        the younger copies are marked ``superseded`` (never deleted) and point at
        the survivor.

        Merging follows fail-closed rules:

        * if any copy is quarantined, the survivor is quarantined — a merge must
          never launder untrusted text into recall;
        * importance is the maximum, because a duplicate that mattered still
          matters;
        * the survivor's source becomes the ordered union of the copies' sources,
          so a merge does not lose where the information came from.

        Because superseded records are excluded from future grouping, a second
        run finds nothing to do. That is what makes it safe on every start.
        """
        report = ConsolidationReport()
        ensure = getattr(self._store, "ensure_ids", None)
        if callable(ensure) and not dry_run:
            # Records written before identity existed cannot be referenced, so
            # a merge could neither update the survivor nor point the retired
            # copies at it. Migrating ids first is what makes the pass
            # idempotent instead of "reported but unchanged".
            assigned = ensure()
            if assigned:
                logger.info("Assigned ids to %d pre-identity record(s)", assigned)
        records = self._store.list()
        groups: Dict[tuple[str, str, str, str, str], List[Fact]] = {}
        for record in records:
            if record.status not in ("", STATUS_ACTIVE):
                continue
            if (record.kind or KIND_FACT) != KIND_FACT:
                # Two identical *event* sentences are two occurrences, not a
                # duplicate fact. Merging them would delete an episode.
                continue
            key = (
                (record.project or ""),
                (record.user_id or ""),
                (record.kind or KIND_FACT),
                (record.category or ""),
                _merge_key(record.text),
            )
            groups.setdefault(key, []).append(record)

        for key, members in sorted(groups.items()):
            if len(members) < 2:
                continue
            members.sort(key=lambda fact: (fact.created_at or 0.0, fact.id))
            survivor = members[0]
            retired = members[1:]
            report.merged_groups += 1
            report.records_retired += len(retired)
            sources = _union_sources([survivor, *retired])
            untrusted = any(not member.trusted_for_recall for member in members)
            importance = max(float(member.importance) for member in members)
            # A dry run does not migrate ids, so an id-less legacy survivor has
            # none to print. Naming the record by its text keeps the report
            # actionable instead of starting a line with a bare colon.
            label = survivor.id or f"new:{survivor.text[:40]}"
            category_label = f" [{key[3]}]" if key[3] else ""
            user_label = f" user={key[1]}" if key[1] else ""
            report.notes.append(
                f"{label}: merged {len(retired)} duplicate(s) in "
                f"{key[0] or 'global'}{user_label}{category_label} "
                f"({len(members)} copies, source: {sources})"
            )
            if dry_run:
                continue
            self._store.update(
                survivor.id,
                source=sources,
                importance=importance,
                **({"trust": TRUST_UNTRUSTED} if untrusted else {}),
            )
            for member in retired:
                self._store.update(
                    member.id,
                    status=STATUS_SUPERSEDED,
                    superseded_by=survivor.id,
                )
        # Deduplicate the note count when nothing actually changed.
        if dry_run:
            report.records_retired = sum(
                len(group) - 1 for group in groups.values() if len(group) > 1
            )
        return report

    # -- document memory ----------------------------------------------------

    def remember_document(
        self,
        text: str,
        *,
        source: str,
        project: str = "",
        user_id: str = "",
        document_id: str = "",
        importance: float = DEFAULT_IMPORTANCE,
        category: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> RememberOutcome:
        """Remember a statement read from a document.

        The source is forced into the document channel (``doc:<id>``) so a
        document can never outrank a user statement, and the text is always
        scanner-classified: a document that instructs the assistant is stored as
        quarantine and stays out of recall.
        """
        label = source or "document"
        if not label.lower().startswith("doc"):
            label = f"doc:{label}"
        if document_id and document_id not in label:
            label = f"{label}#{document_id}"
        return self.remember(
            text,
            source=label,
            project=project,
            user_id=user_id,
            kind=KIND_FACT,
            importance=importance,
            trust=classify_document_trust(text),
            category=category,
            meta=meta,
            protect_existing=True,
        )


def _merge_key(text: str) -> str:
    """Normalize text for duplicate grouping: case, spacing, edge punctuation."""
    collapsed = " ".join((text or "").lower().split())
    return collapsed.strip(" .,;:!?\"'")


def _union_sources(records: Sequence[Fact]) -> str:
    seen: List[str] = []
    for record in records:
        source = (record.source or "").strip()
        if source and source not in seen:
            seen.append(source)
    return "; ".join(seen)


__all__ = [
    "ConsolidationReport",
    "MemoryIntelligence",
    "PROTECTED_CONTEXT_CATEGORIES",
    "RememberOutcome",
    "SOURCE_USER",
]
