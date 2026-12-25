"""Persistent stores for automatically extracted long-term memory facts.

A *fact* is a short, durable statement worth remembering about the user
(e.g. ``"Prefers concise answers"``).  Facts are produced by the memory
service's background extractor and persisted here so they survive across
sessions.  The store is intentionally small and self-contained: it dedupes,
caps the total number of facts, and is safe to call from multiple threads.
"""

from __future__ import annotations

import errno
import json
import math
import os
import sys
import tempfile
import threading
import time
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

from openjarvis.core.paths import get_config_dir
from openjarvis.core.registry import FactStoreRegistry

if sys.platform != "win32":
    import fcntl

import logging

logger = logging.getLogger(__name__)


_WINDOWS_LOCK_RETRY_SECONDS = 0.01
_WINDOWS_LOCK_RETRY_ERRNOS = {errno.EACCES, errno.EAGAIN, errno.EDEADLK}
_WINDOWS_LOCK_RETRY_WINERRORS = {33}  # ERROR_LOCK_VIOLATION


def _lock_windows_blocking(
    file_obj: Any,
    *,
    locking_api: Any | None = None,
    retry_interval: float = _WINDOWS_LOCK_RETRY_SECONDS,
) -> None:
    """Acquire the first-byte Windows lock, retrying until it is available.

    ``msvcrt.LK_LOCK`` only retries a fixed number of times before raising.
    Use the non-blocking operation in our own retry loop so contention never
    turns an otherwise valid store operation into a spurious failure.
    """
    if locking_api is None:
        import msvcrt as locking_api

    while True:
        file_obj.seek(0)
        try:
            locking_api.locking(file_obj.fileno(), locking_api.LK_NBLCK, 1)
            return
        except OSError as exc:
            if (
                exc.errno not in _WINDOWS_LOCK_RETRY_ERRNOS
                and getattr(exc, "winerror", None) not in _WINDOWS_LOCK_RETRY_WINERRORS
            ):
                raise
            time.sleep(retry_interval)


def _unlock_windows(file_obj: Any, *, locking_api: Any | None = None) -> None:
    if locking_api is None:
        import msvcrt as locking_api

    file_obj.seek(0)
    locking_api.locking(file_obj.fileno(), locking_api.LK_UNLCK, 1)


def _default_fact_path() -> Path:
    """Return the env-aware default JSONL path for automatic memory facts."""
    return get_config_dir() / "memory_facts.jsonl"


def _coerce_importance(value: Any) -> float:
    """Clamp a stored importance to ``[0, 1]``.

    The file is hand-editable and may be written by an older build. Importance
    is a ranking prior, so an out-of-range or unparseable value must degrade to
    the neutral default rather than skew (or break) ordering.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return DEFAULT_IMPORTANCE
    number = float(value)
    if number != number:  # NaN
        return DEFAULT_IMPORTANCE
    return min(1.0, max(0.0, number))


def _coerce_meta(value: Any) -> Dict[str, Any]:
    """Return a defensive copy of structured metadata, or an empty dict.

    The JSONL file is hand-editable, so a malformed ``meta`` field must never
    crash a read or be treated as trusted control data. Only a plain object is
    accepted; every other shape degrades to ``{}``.
    """
    if not isinstance(value, dict):
        return {}
    try:
        # Round-trip through JSON so only JSON-serialisable values are kept and
        # mutating the returned dict cannot alias caller-owned nested objects.
        return json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError):
        return {}



# Provenance tiers, recorded on every fact.
TRUST_AUTO = "auto"  # auto-extracted and scanner-clean → recallable
TRUST_TRUSTED = "trusted"  # explicitly vouched for by the user
TRUST_UNTRUSTED = "untrusted"  # scanner flagged the text → quarantined

# Exported because the same tier vocabulary gates document recall in
# tools.storage.context — a second, drifting copy of this set would be a
# security bug waiting to happen.
RECALLABLE_TRUST_TIERS = frozenset({TRUST_AUTO, TRUST_TRUSTED})
_RECALLABLE_TIERS = RECALLABLE_TRUST_TIERS  # internal alias

# Record kinds. A *fact* is a stable statement ("the staging DB is db-a"); an
# *event* is something that happened at a time ("deployed 2.4.0 on Friday").
# Keeping them apart is what makes episodic recall possible: an event is only
# meaningful with its timestamp and source, while a fact is only meaningful as
# the current value (and therefore has to be superseded rather than appended to).
KIND_FACT = "fact"
KIND_EVENT = "event"
RECORD_KINDS = frozenset({KIND_FACT, KIND_EVENT})

# Record status. Only ``active`` records are recallable.
STATUS_ACTIVE = "active"
#: Written but contradicted by an existing record; awaiting a human decision.
#: Deliberately stored (so nothing is silently lost) and deliberately not
#: recalled (so the model is never fed two values for one subject).
STATUS_CONFLICTED = "conflicted"
#: Replaced by a newer record; ``superseded_by`` points at its replacement.
STATUS_SUPERSEDED = "superseded"
RECORD_STATUSES = frozenset(
    {STATUS_ACTIVE, STATUS_CONFLICTED, STATUS_SUPERSEDED}
)

#: Importance is a bounded prior used by ranking; 0.5 is "ordinary".
DEFAULT_IMPORTANCE = 0.5


def classify_document_trust(content: str) -> str:
    """Classify newly written memory as recallable or quarantined.

    Retrieval paths filter untrusted documents out of model-facing context, so
    anything written as ``untrusted`` is silently unreachable. **Every** write
    path therefore has to stamp this — the tool write path, connector ingestion
    and the ``jarvis memory index`` CLI. A path that omits it leaves documents
    with no ``trust`` key, and strict recall (``allow_legacy=False``) drops
    them, so the content appears to be stored but is never recalled.

    Scanner-clean text is ``auto`` (recallable); anything the injection scanner
    flags — or that cannot be scanned at all — stays ``untrusted``.
    """
    try:
        from openjarvis.security.injection_scanner import (
            InjectionScanner,
            is_clean_scan_result,
        )

        return (
            TRUST_AUTO
            if is_clean_scan_result(InjectionScanner().scan(content))
            else TRUST_UNTRUSTED
        )
    except Exception:
        logger.warning(
            "Could not validate memory content scan; quarantining it",
            exc_info=True,
        )
        return TRUST_UNTRUSTED


@contextmanager
def _cross_process_lock(lock_path: Path) -> Iterator[None]:
    """Hold an exclusive, blocking OS-level lock on *lock_path*.

    ``threading.Lock`` only serializes within one process, so it cannot
    protect the load -> modify -> flush cycle when two separate
    ``LocalFactStore`` instances (e.g. in different processes) touch the
    same file (#755). This blocks until the lock is free rather than
    failing fast, since callers want to wait their turn, not error out.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "a+b")
    try:
        if sys.platform == "win32":
            # msvcrt locks a byte range; the file needs at least one byte
            # for the region at offset 0 to be lockable. Several processes
            # can race to seed a brand-new lock file: while one of them
            # holds the byte-range lock, a peer's seed write fails with
            # PermissionError. Close, reopen, and retry until byte 0 exists.
            for _ in range(100):
                try:
                    f.seek(0, os.SEEK_END)
                    if f.tell() == 0:
                        f.write(b"\0")
                        f.flush()
                    break
                except PermissionError:
                    f.close()
                    time.sleep(_WINDOWS_LOCK_RETRY_SECONDS)
                    f = open(lock_path, "a+b")
            else:
                raise PermissionError(
                    f"Could not initialise cross-process lock file: {lock_path}"
                )
            _lock_windows_blocking(f)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if sys.platform == "win32":
                _unlock_windows(f)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        f.close()


@dataclass(slots=True)
class Fact:
    """A single durable memory entry."""

    text: str
    source: str = ""
    created_at: float = 0.0
    # Provenance tier: one of the TRUST_* constants above; blank is untrusted.
    trust: str = ""
    # Stable identity for this record. Assigned on write so a supersede chain,
    # a conflict report and `jarvis memory show <id>` all name the same thing
    # even after the file is rewritten. Blank only on legacy records.
    id: str = ""
    # Project scope; blank means the record is global (visible from every
    # project). Matching is exact: a slug is a key, not a fuzzy hint.
    project: str = ""
    # Per-user / per-tenant scope; blank means the record is global (visible
    # to every user). Matching is exact after whitespace trimming, so two
    # users sharing one store never see each other's records.
    user_id: str = ""
    # KIND_FACT (a current value) or KIND_EVENT (something that happened).
    kind: str = KIND_FACT
    # Bounded prior in [0, 1] used by ranking; 0.5 is "ordinary".
    importance: float = DEFAULT_IMPORTANCE
    # One of the STATUS_* constants. Only ``active`` records are recallable.
    status: str = STATUS_ACTIVE
    # Record id this one replaces (set when a fact is corrected), and the id of
    # the record that replaced it. Both directions are kept so a chain can be
    # followed from either end instead of guessing from timestamps.
    supersedes: str = ""
    superseded_by: str = ""
    # Last write to this record (creation counts). Lets a consolidation pass
    # refresh a record without pretending it is newer than the fact it holds.
    updated_at: float = 0.0
    # Structured personal-context category (goal, project, preference, decision,
    # ongoing_work, knowledge, ...). Blank for legacy/unstructured facts; blank
    # is still a valid fact and keeps pre-Mission-12 records working unchanged.
    category: str = ""
    # Optional structured context metadata (status, milestone, tags, due_at,
    # approval notes, task link...). Never consulted for trust or conflict
    # decisions - those remain in ``trust``, ``status`` and ``supersedes``.
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def trusted_for_recall(self) -> bool:
        """Whether this fact may be placed in model-facing context.

        Only the explicitly supported recallable tiers are allowed. Unknown
        tiers and malformed values fail closed rather than becoming prompt
        input.
        """
        if not isinstance(self.trust, str):
            return False
        return self.trust.strip().lower() in _RECALLABLE_TIERS

    @property
    def recallable(self) -> bool:
        """Whether this record is both trusted *and* current.

        A conflicted record is deliberately stored but not recalled: it means
        two sources disagree, and feeding the model one of two values for the
        same subject is worse than saying "I am not sure". A superseded record
        is history and is only reachable through ``jarvis memory history``.
        """
        return self.trusted_for_recall and (self.status or STATUS_ACTIVE) in {
            STATUS_ACTIVE,
            "",
        }



class FactStore(ABC):
    """Abstract persistent store for extracted memory facts."""

    @abstractmethod
    def add(self, text: str, source: str = "") -> bool:
        """Store *text* as a fact. Returns True if a new fact was stored."""

    def set_trust(self, index: int, trust: str) -> bool:
        """Set the provenance tier of the *index*-th fact (0-based) as returned
        by :meth:`list`. Returns True if a fact was updated."""
        raise NotImplementedError

    def add_many(self, texts: Iterable[str], source: str = "") -> int:
        """Store several facts, returning the count of newly stored ones."""
        added = 0
        for text in texts:
            if self.add(text, source=source):
                added += 1
        return added

    def add_with_trust(self, text: str, source: str = "", trust: str = "") -> bool:
        """Store a provenance-aware fact without breaking legacy backends.

        Third-party stores implementing the original ``add(text, source)``
        contract inherit this adapter. Recallable facts are stored normally;
        quarantined or unknown tiers are dropped because a backend that cannot
        persist provenance cannot safely retain them for model-facing recall.
        Provenance-aware stores should override this method.
        """
        if (trust or "").strip().lower() not in _RECALLABLE_TIERS:
            return False
        return self.add(text, source=source)

    def add_many_with_trust(
        self,
        texts: Iterable[str],
        source: str = "",
        trust: str = "",
    ) -> int:
        """Store several provenance-aware facts."""
        return sum(
            bool(self.add_with_trust(text, source=source, trust=trust))
            for text in texts
        )

    def promote_reviewed(self, index: int, expected_text: str) -> bool:
        """Promote the reviewed fact at *index* when it still matches.

        The default preserves compatibility with third-party implementations;
        stores with concurrent writers should override this with an atomic
        identity check.
        """
        del expected_text
        return self.set_trust(index, TRUST_TRUSTED)

    def forget(self, query: str, *, dry_run: bool = False) -> List[Fact]:
        """Remove every fact whose text contains *query*, case-insensitively.

        Deletion is destructive and unrecoverable, so this is deliberately
        narrow: only the fact **text** is searched (never ``source``), and a
        blank query raises ``ValueError`` instead of matching everything.
        Returns the matched facts in store (insertion) order so the caller can
        report or confirm exactly what would go.

        With ``dry_run=True`` nothing is removed and the would-be victims are
        returned, which is what ``jarvis memory forget --dry-run`` shows.
        """
        raise NotImplementedError

    def expire(
        self,
        *,
        ttl_seconds: float,
        now: float | None = None,
        dry_run: bool = False,
    ) -> List[Fact]:
        """Remove ``auto`` facts older than *ttl_seconds*.

        Fails closed in three ways, because expiry runs unattended:

        * a fact whose ``created_at`` is unknown (``<= 0``, i.e. written before
          timestamps existed) is **never** expired — unknown age is not "old";
        * only :data:`TRUST_AUTO` facts expire. ``trusted`` facts were vouched
          for by a person and ``untrusted`` facts are audit evidence; neither is
          silently aged out;
        * a non-positive *ttl_seconds* raises ``ValueError`` rather than being
          read as "expire everything".

        Returns the expired facts in store (insertion) order.
        """
        raise NotImplementedError

    @abstractmethod
    def list(self) -> List[Fact]:
        """Return all stored facts, oldest first."""

    def get(self, record_id: str) -> "Fact | None":
        """Return the record with *record_id*, or ``None``."""
        for fact in self.list():
            if fact.id and fact.id == record_id:
                return fact
        return None

    def update(self, record_id: str, **changes: Any) -> bool:
        """Apply *changes* to one record. Returns True when it was found.

        Used by conflict resolution (supersede a value) and consolidation
        (refresh provenance) - both need to modify an existing record without
        appending a second copy of it.
        """
        raise NotImplementedError(
            f"fact store {type(self).__name__!r} cannot update records"
        )

    @abstractmethod
    def clear(self) -> int:
        """Remove all stored facts, returning the number removed."""

    @abstractmethod
    def count(self) -> int:
        """Return the number of stored facts."""


@FactStoreRegistry.register("local")
class LocalFactStore(FactStore):
    """Append-only JSONL fact store on the local filesystem.

    Facts are kept human-readable (one JSON object per line) so they can be
    inspected or edited by hand.  Writes are atomic (temp file + rename) and
    guarded by a lock, so concurrent ``add`` calls from the extraction worker
    and ``list``/``clear`` from the CLI never corrupt the file.
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        max_facts: int = 1000,
    ) -> None:
        max_facts = int(max_facts)
        if max_facts <= 0:
            raise ValueError(f"max_facts must be a positive integer, got {max_facts}")
        self._path = (
            Path(path).expanduser() if path is not None else _default_fact_path()
        )
        self._max_facts = max_facts
        self._lock = threading.Lock()
        # Signature of the file the in-memory list was parsed from. Reads use it
        # to skip re-parsing an unchanged JSONL file; every mutating operation
        # still does a full reload, so read-before-write safety is unchanged.
        self._stat_key: Any = None
        # The initial read stays outside the cross-process lock on purpose:
        # constructing a store must never block behind another process's
        # in-flight operation (the race tests start a worker while holding the
        # lock). Instead ``_load`` tolerates the one-syscall-wide window during
        # which ``_flush``'s ``os.replace`` is swapping the file in — on Windows
        # a reader that opens the target mid-swap gets ``PermissionError``.
        self._facts: List[Fact] = self._load()
        self._stat_key = self._signature()

    # -- persistence --------------------------------------------------------

    def _read_text_resilient(self, *, attempts: int = 60) -> str | None:
        """Read the JSONL file, tolerating a concurrent Windows swap-in.

        ``_flush`` publishes new contents with ``os.replace``. On Windows that
        rename fails while any other handle has the target open, and a reader
        that opens the file during the swap gets ``PermissionError`` (WinError
        5/32) instead of the previous or the next contents. The window is a
        single syscall wide, so retrying briefly is the correct fix — it is not
        masking corruption, and the fallback is to raise.

        A ``FileNotFoundError`` is *not* automatically "no facts": once a
        permission error has shown that a swap is in flight, a momentarily
        absent target must be retried too. Treating it as empty here would
        silently truncate the whole store to nothing, which is far worse than
        waiting a few milliseconds.
        """
        delay = 0.002
        saw_permission_error = False
        for attempt in range(attempts):
            try:
                return self._path.read_text(encoding="utf-8")
            except FileNotFoundError:
                if not saw_permission_error or attempt == attempts - 1:
                    return None
                time.sleep(delay)
                delay = min(delay * 2, 0.05)
            except PermissionError:
                if attempt == attempts - 1:
                    raise
                saw_permission_error = True
                time.sleep(delay)
                delay = min(delay * 2, 0.05)
        return None  # pragma: no cover - loop always returns or raises

    def _load(self) -> List[Fact]:
        facts: List[Fact] = []
        text = self._read_text_resilient()
        if text is None:
            return []
        # read_text normalizes physical newlines. splitlines() would also
        # split valid JSON strings at Unicode line and paragraph separators.
        for line in text.split("\n"):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue  # skip malformed lines rather than crashing
            if not isinstance(obj, dict) or not isinstance(obj.get("text"), str):
                continue
            fact_text = obj["text"].strip()
            if not fact_text:
                continue
            # Keep the fact and its provenance even if its timestamp is bad.
            try:
                created_at = float(obj.get("created_at", 0.0))
            except (TypeError, ValueError, OverflowError):
                created_at = 0.0
            facts.append(
                Fact(
                    text=fact_text,
                    source=str(obj.get("source", "")),
                    created_at=created_at if math.isfinite(created_at) else 0.0,
                    trust=str(obj.get("trust", "")),
                    id=str(obj.get("id", "") or ""),
                    project=str(obj.get("project", "") or ""),
                    user_id=str(obj.get("user_id", "") or ""),
                    kind=str(obj.get("kind", "") or KIND_FACT),
                    importance=_coerce_importance(obj.get("importance")),
                    status=str(obj.get("status", "") or STATUS_ACTIVE),
                    supersedes=str(obj.get("supersedes", "") or ""),
                    superseded_by=str(obj.get("superseded_by", "") or ""),
                    updated_at=float(obj.get("updated_at", 0.0) or 0.0),
                    category=str(obj.get("category", "") or "").strip().lower(),
                    meta=_coerce_meta(obj.get("meta")),
                )
            )
        return facts


    def _replace_with_retry(self, tmp_name: str, *, attempts: int = 60) -> None:
        """``os.replace`` that survives a Windows reader holding the target open.

        On Windows ``MoveFileEx`` fails with WinError 5/32 while any other
        handle has the destination open, and ``list()``/``count()`` (plus any
        hand-run ``cat``/editor) take such a handle without the cross-process
        lock. The collision lasts one open() call, so retry with a short
        backoff and only surface the error if it persists.
        """
        delay = 0.002
        for attempt in range(attempts):
            try:
                os.replace(tmp_name, self._path)
                return
            except PermissionError:
                if attempt == attempts - 1:
                    raise
                time.sleep(delay)
                delay = min(delay * 2, 0.05)

    def _flush(self) -> None:
        """Atomically rewrite the JSONL file from the in-memory list."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = "".join(
            json.dumps(asdict(f), ensure_ascii=False) + "\n" for f in self._facts
        )
        # A fixed temp filename lets two concurrent writers interleave into
        # the same temp file before either os.replace() runs (#755); a
        # unique name per flush avoids that collision entirely.
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._path.parent),
            prefix=self._path.name + ".",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_f:
                tmp_f.write(payload)
                tmp_f.flush()
                os.fsync(tmp_f.fileno())
            self._replace_with_retry(tmp_name)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        # The in-memory list now matches the file we just published, so a read
        # later in the same request does not re-parse it.
        self._stat_key = self._signature()

    def _lock_path(self) -> Path:
        return self._path.with_suffix(self._path.suffix + ".lock")

    def _signature(self):
        """Identity of the file on disk, or ``None`` when it does not exist.

        ``mtime_ns`` plus ``size`` (and the inode where the platform reports
        one) is enough to notice every write this store makes, because each
        write publishes a new file through ``os.replace``. It exists so a
        request that reads memory several times does not re-parse the entire
        JSONL store on every call.
        """
        try:
            stat = self._path.stat()
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size, getattr(stat, "st_ino", 0))

    def _sync_from_disk_locked(self, *, allow_cache: bool = False) -> None:
        """Refresh in-memory facts from disk while holding ``self._lock``.

        ``allow_cache`` is set by read paths only. Mutating operations always
        reload: they are about to rewrite the file, and acting on a stale list
        is how an external ``forget`` gets resurrected.
        """
        if allow_cache:
            signature = self._signature()
            if signature is not None and signature == self._stat_key:
                return
        self._facts = self._load()
        self._stat_key = self._signature()

    # -- FactStore API ------------------------------------------------------

    def add(self, text: str, source: str = "", trust: str = "") -> bool:
        text = (text or "").strip()
        if not text:
            return False
        trust = (trust or "").strip().lower()
        with self._lock, _cross_process_lock(self._lock_path()):
            self._sync_from_disk_locked()
            lowered = text.lower()
            duplicate = next(
                (fact for fact in self._facts if fact.text.lower() == lowered),
                None,
            )
            if duplicate is not None:
                # A later hostile derivation must be able to quarantine an
                # older recallable copy. Never auto-promote in the opposite
                # direction; promotion requires explicit human review.
                if trust == TRUST_UNTRUSTED and duplicate.trusted_for_recall:
                    duplicate.trust = TRUST_UNTRUSTED
                    self._flush()
                return False  # dedupe
            self._facts.append(
                Fact(text=text, source=source, created_at=time.time(), trust=trust)
            )
            # Enforce the cap by evicting the oldest entries. max_facts is
            # always positive (validated in __init__), so this slice can't
            # hit Python's `list[-0:]` footgun, which returns the whole
            # list instead of emptying it.
            if len(self._facts) > self._max_facts:
                self._facts = self._facts[-self._max_facts :]
            self._flush()
        return True

    def record(
        self,
        text: str,
        *,
        source: str = "",
        trust: str = "",
        project: str = "",
        user_id: str = "",
        kind: str = KIND_FACT,
        importance: float = DEFAULT_IMPORTANCE,
        status: str = STATUS_ACTIVE,
        record_id: str = "",
        supersedes: str = "",
        created_at: float | None = None,
        dedupe: bool = True,
        category: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> Optional[Fact]:
        """Write a full record and return it, or ``None`` when refused.

        This is the Phase 2 write path: unlike :meth:`add` it carries identity,
        scope, kind, importance and status, so a record can be superseded or
        consolidated later without another copy being appended.

        Deduplication is scoped to ``(project, kind, lowercase text)``. The same
        sentence in two projects is genuinely two records - a decision in
        ``alpha`` says nothing about ``beta`` - so collapsing them would leak one
        project's knowledge into another.

        ``supersedes`` records the id this text replaces; the replaced record is
        *not* modified here (the caller decides, via :meth:`update`, because a
        conflict may need a human decision first).
        """
        text = (text or "").strip()
        if not text:
            return None
        trust = (trust or "").strip().lower()
        project = (project or "").strip().lower()
        user_id = (user_id or "").strip()
        kind = (kind or KIND_FACT).strip().lower()
        if kind not in RECORD_KINDS:
            kind = KIND_FACT
        status = (status or STATUS_ACTIVE).strip().lower()
        if status not in RECORD_STATUSES:
            status = STATUS_ACTIVE
        importance = _coerce_importance(importance)
        category = (category or "").strip().lower()
        meta = _coerce_meta(meta)
        now = time.time() if created_at is None else float(created_at)
        with self._lock, _cross_process_lock(self._lock_path()):
            self._sync_from_disk_locked()
            if dedupe:
                lowered = text.lower()
                duplicate = next(
                    (
                        fact
                        for fact in self._facts
                        if fact.text.lower() == lowered
                        and (fact.project or "") == project
                        and (fact.user_id or "") == user_id
                        and (fact.kind or KIND_FACT) == kind
                        # Only a *current* copy dedupes. Re-stating a value that
                        # was superseded is a real new statement (values can be
                        # changed back), and returning the old superseded record
                        # would hide it from recall forever.
                        and fact.status in ("", STATUS_ACTIVE)
                    ),
                    None,
                )
                if duplicate is not None:
                    if trust == TRUST_UNTRUSTED and duplicate.trusted_for_recall:
                        duplicate.trust = TRUST_UNTRUSTED
                        duplicate.updated_at = now
                        self._flush()
                    return duplicate
            fact = Fact(
                text=text,
                source=source,
                created_at=now,
                trust=trust,
                id=record_id or self._new_record_id(),
                project=project,
                user_id=user_id,
                kind=kind,
                importance=importance,
                status=status,
                supersedes=supersedes,
                updated_at=now,
                category=category,
                meta=meta,
            )
            self._facts.append(fact)
            if len(self._facts) > self._max_facts:
                self._facts = self._facts[-self._max_facts :]
            self._flush()
        return fact

    @staticmethod
    def _new_record_id() -> str:
        return uuid.uuid4().hex[:12]

    def update(self, record_id: str, **changes: Any) -> bool:
        """Apply *changes* to one record by id, under the cross-process lock."""
        allowed = {
            "text",
            "source",
            "trust",
            "project",
            "user_id",
            "kind",
            "importance",
            "status",
            "supersedes",
            "superseded_by",
            "importance_note",
            "category",
            "meta",
        }
        with self._lock, _cross_process_lock(self._lock_path()):
            self._sync_from_disk_locked()
            target = next(
                (fact for fact in self._facts if fact.id and fact.id == record_id),
                None,
            )
            if target is None:
                return False
            for key, value in changes.items():
                if key not in allowed:
                    continue
                if key == "importance":
                    value = _coerce_importance(value)
                elif key == "category":
                    value = str(value or "").strip().lower()
                elif key == "meta":
                    value = _coerce_meta(value)
                elif key == "user_id":
                    value = str(value or "").strip()
                setattr(target, key, value)
            target.updated_at = time.time()
            self._flush()
        return True

    def get(self, record_id: str) -> Optional[Fact]:
        with self._lock:
            self._sync_from_disk_locked()
            return next(
                (fact for fact in self._facts if fact.id and fact.id == record_id),
                None,
            )

    def ensure_ids(self) -> int:
        """Assign an id to every record that has none. Returns how many.

        Records written before identity existed cannot be referenced by
        ``update``/``history``/``resolve``, so consolidation and conflict
        resolution would silently skip them. Assigning ids is a non-destructive
        migration: text, source, trust and timestamps are untouched.
        """
        with self._lock, _cross_process_lock(self._lock_path()):
            self._sync_from_disk_locked()
            assigned = 0
            for fact in self._facts:
                if not fact.id:
                    fact.id = self._new_record_id()
                    assigned += 1
            if assigned:
                self._flush()
        return assigned

    def history(self, record_id: str) -> List[Fact]:
        """Return the supersede chain containing *record_id*, oldest first.

        Walks ``supersedes`` backwards and ``superseded_by`` forwards, so the
        order does not depend on which end the caller started from.
        """
        with self._lock:
            self._sync_from_disk_locked()
            by_id = {fact.id: fact for fact in self._facts if fact.id}
            chain: List[Fact] = []
            current = by_id.get(record_id)
            seen: set[str] = set()
            while current is not None and current.id not in seen:
                seen.add(current.id)
                chain.append(current)
                current = by_id.get(current.supersedes) if current.supersedes else None
            # ``chain`` now runs newest -> oldest; walk forwards from the oldest.
            oldest = chain[-1] if chain else None
            forward: List[Fact] = []
            current = oldest
            while current is not None and current.id not in {f.id for f in forward}:
                forward.append(current)
                current = (
                    by_id.get(current.superseded_by)
                    if current.superseded_by
                    else None
                )
            return forward


    def add_with_trust(self, text: str, source: str = "", trust: str = "") -> bool:
        return self.add(text, source=source, trust=trust)

    def set_trust(self, index: int, trust: str) -> bool:
        trust = (trust or "").strip().lower()
        if trust not in {TRUST_AUTO, TRUST_TRUSTED, TRUST_UNTRUSTED}:
            raise ValueError(f"Unknown fact trust tier: {trust!r}")
        with self._lock, _cross_process_lock(self._lock_path()):
            self._sync_from_disk_locked()
            if not 0 <= index < len(self._facts):
                return False
            self._facts[index].trust = trust
            self._flush()
        return True

    def promote_reviewed(self, index: int, expected_text: str) -> bool:
        """Atomically promote exactly the fact a user reviewed."""
        with self._lock, _cross_process_lock(self._lock_path()):
            self._sync_from_disk_locked()
            if not 0 <= index < len(self._facts):
                return False
            fact = self._facts[index]
            if fact.text != expected_text or fact.trusted_for_recall:
                return False
            fact.trust = TRUST_TRUSTED
            self._flush()
        return True

    def list(self) -> List[Fact]:
        with self._lock:
            self._sync_from_disk_locked(allow_cache=True)
            return list(self._facts)

    def forget(self, query: str, *, dry_run: bool = False) -> List[Fact]:
        """Remove facts whose text contains *query* (case-insensitive).

        The whole read-match-rewrite cycle happens under the cross-process lock
        and removes by matching the loaded list, not by index, so a concurrent
        writer that appended between the CLI's ``list`` and its ``forget``
        cannot shift the deletion onto a neighbouring fact.
        """
        needle = (query or "").strip().lower()
        if not needle:
            # A blank query would match every fact. Refusing here means a
            # typo in a shell argument cannot erase the whole store.
            raise ValueError("forget() requires a non-empty query")
        with self._lock, _cross_process_lock(self._lock_path()):
            self._sync_from_disk_locked()
            matched = [fact for fact in self._facts if needle in fact.text.lower()]
            if matched and not dry_run:
                self._facts = [
                    fact for fact in self._facts if needle not in fact.text.lower()
                ]
                self._flush()
            return matched

    def expire(
        self,
        *,
        ttl_seconds: float,
        now: float | None = None,
        dry_run: bool = False,
    ) -> List[Fact]:
        """Remove ``auto`` facts older than *ttl_seconds*. See ``FactStore``."""
        ttl = float(ttl_seconds)
        if ttl <= 0:
            raise ValueError(
                f"expire() requires a positive ttl_seconds, got {ttl_seconds!r}"
            )
        moment = time.time() if now is None else float(now)
        cutoff = moment - ttl
        with self._lock, _cross_process_lock(self._lock_path()):
            self._sync_from_disk_locked()
            doomed = [
                fact
                for fact in self._facts
                if fact.created_at > 0
                and fact.created_at < cutoff
                and (fact.trust or "").strip().lower() == TRUST_AUTO
            ]
            if doomed and not dry_run:
                keep = set(map(id, doomed))
                self._facts = [fact for fact in self._facts if id(fact) not in keep]
                self._flush()
            return doomed

    def clear(self) -> int:
        with self._lock, _cross_process_lock(self._lock_path()):
            self._sync_from_disk_locked()
            removed = len(self._facts)
            self._facts = []
            if self._path.exists():
                try:
                    self._path.unlink()
                except OSError:
                    self._flush()
        return removed

    def count(self) -> int:
        with self._lock:
            self._sync_from_disk_locked(allow_cache=True)
            return len(self._facts)

    @property
    def path(self) -> Path:
        """Filesystem location of the JSONL store."""
        return self._path


def _ensure_fact_store_backends_registered() -> None:
    """Restore built-in fact-store registrations if a test cleared registries."""
    if not FactStoreRegistry.contains("local"):
        FactStoreRegistry.register_value("local", LocalFactStore)


def create_fact_store(
    backend: str = "local",
    *,
    path: str | Path | None = None,
    max_facts: int = 1000,
) -> FactStore:
    """Construct a fact store for the configured *backend*.

    Only the ``"local"`` (on-disk JSONL) backend is supported today; the
    registry-backed constructor exists so additional backends can be added
    without changing the service or CLI wiring.
    """
    _ensure_fact_store_backends_registered()
    key = (backend or "local").strip().lower()
    if not FactStoreRegistry.contains(key):
        supported = ", ".join(FactStoreRegistry.keys())
        raise ValueError(
            f"Unknown memory backend '{backend}'. Supported backends: {supported}"
        )
    return FactStoreRegistry.create(key, path, max_facts=max_facts)


def user_in_scope(record: Any, user_id: str = "") -> bool:
    """Whether *record* is visible from the given user/tenant scope.

    A record with a blank ``user_id`` is global and visible to everyone. A
    record with a non-blank ``user_id`` is visible only when the caller names
    that same scope; a caller with no user scope (the default single-user CLI)
    sees global records only. This mirrors project scoping: an unnamed context
    must not accidentally read another tenant's records.
    """
    record_user = str(getattr(record, "user_id", "") or "").strip()
    scope = (user_id or "").strip()
    if not record_user:
        return True
    return bool(scope) and record_user == scope


def load_configured_facts(
    config: Any,
    *,
    project: str = "",
    user_id: str = "",
) -> List[Fact]:
    """Load automatic-memory facts from *config* when the service is enabled.

    Context injection is also used by short-lived commands such as
    ``jarvis ask``, where no :class:`MemoryService` instance exists.  This
    helper gives those callers the same configured fact-store view without
    coupling them to the service lifecycle.

    Only *current, recallable* records are returned: a quarantined fact stays
    out of prompts, and so does a fact that is ``conflicted`` (two sources
    disagree and no human has decided yet) or ``superseded`` (a newer value
    replaced it). Those states are visible through ``jarvis memory list`` and
    ``jarvis memory conflicts``, but they are not evidence.

    Scoping: with no *project*, only global facts are returned. Injecting every
    project's facts into every prompt is precisely the cross-contamination that
    project contexts exist to prevent; a caller that knows its project passes it
    explicitly.
    """
    memory = getattr(config, "memory", None)
    if memory is None or not getattr(memory, "enabled", False):
        return []

    store = create_fact_store(
        getattr(memory, "backend", "local"),
        path=getattr(memory, "facts_path", None),
        max_facts=getattr(memory, "max_facts", 1000),
    )
    scope = (project or "").strip().lower()
    selected: List[Fact] = []
    for fact in store.list():
        recallable = getattr(fact, "recallable", None)
        if recallable is None:
            # Third-party fact objects written against the older contract only
            # expose ``trusted_for_recall``; keep them rather than silently
            # emptying every prompt.
            recallable = getattr(fact, "trusted_for_recall", False)
        if recallable is not True:
            # Keep the full list available through FactStore.list() for
            # auditing/CLI use, but never return quarantined, conflicted or
            # superseded facts for model recall.
            continue
        fact_project = (getattr(fact, "project", "") or "").strip().lower()
        if fact_project and fact_project != scope:
            continue
        if not user_in_scope(fact, user_id):
            continue
        selected.append(fact)
    return selected


__all__ = [
    "RECALLABLE_TRUST_TIERS",
    "TRUST_AUTO",
    "TRUST_TRUSTED",
    "TRUST_UNTRUSTED",
    "Fact",
    "FactStore",
    "LocalFactStore",
    "create_fact_store",
    "load_configured_facts",
    "user_in_scope",
]
