"""Durable execution history for operation receipts.

Phase 3 made JARVIS act.  Those actions left receipts in a bounded, in-process
ledger, which is exactly the right shape for one CLI run and exactly the wrong
shape for an answer the user asks about tomorrow.  This module persists the
same receipts to SQLite so a run can be audited after the process that
produced it exited.

Two boundaries are deliberate:

* **Execution history is not memory.**  A receipt records what *happened*: a
  tool ran, a path was touched, a verifier recomputed a value.  Nothing here
  is ever written back as a semantic fact.  Turning "I wrote x.txt" into "the
  user's favourite file is x.txt" is a different subsystem with a different
  consent story.
* **This store is a second place to *read*, never a second source of truth.**
  The payload is the receipt's own ``to_dict()`` output.  If a row cannot be
  decoded it is reported as corrupt and skipped; the store never repairs a
  receipt by guessing at it, and a partially written row cannot exist because
  SQLite commits the whole row or none of it.

Growth is bounded explicitly rather than by hoping: :meth:`HistoryStore.prune`
applies a retention window and a hard record cap, and the process entry points
call it when they attach the store.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

from openjarvis.core.execution import (
    EXECUTION_BLOCKED,
    EXECUTION_FAILED,
    OperationReceipt,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS operation_receipts (
    operation_id            TEXT PRIMARY KEY,
    parent_task_id          TEXT NOT NULL DEFAULT '',
    project                 TEXT NOT NULL DEFAULT '',
    operation_type          TEXT NOT NULL DEFAULT '',
    responsible             TEXT NOT NULL DEFAULT '',
    tool_call_id            TEXT NOT NULL DEFAULT '',
    execution_status        TEXT NOT NULL DEFAULT '',
    verification_status     TEXT NOT NULL DEFAULT '',
    verification_receipt_id TEXT NOT NULL DEFAULT '',
    requested_action        TEXT NOT NULL DEFAULT '',
    error                   TEXT NOT NULL DEFAULT '',
    failure_category        TEXT NOT NULL DEFAULT '',
    timestamp               REAL NOT NULL,
    recorded_at             REAL NOT NULL,
    payload                 TEXT NOT NULL,
    schema_version          INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_receipts_task ON operation_receipts(parent_task_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_receipts_project ON operation_receipts(project, timestamp);
CREATE INDEX IF NOT EXISTS idx_receipts_time ON operation_receipts(timestamp);
CREATE INDEX IF NOT EXISTS idx_receipts_exec ON operation_receipts(execution_status, timestamp);
"""

#: Failure categories are imported lazily (``core.failures`` imports nothing from
#: here) so a classification bug can never stop a receipt from being written.
def _failure_category(receipt: OperationReceipt) -> str:
    try:
        from openjarvis.core.failures import classify_failure

        failure = classify_failure(
            error=receipt.error,
            tool_name=receipt.requested_action.split(" ", 1)[0],
            execution_status=receipt.execution_status,
            verification_status=receipt.verification_status,
        )
        return failure.category if failure is not None else ""
    except Exception:
        return ""


def _coerce_str(value: Any, limit: int = 0) -> str:
    if not isinstance(value, str):
        return ""
    return value[:limit] if limit else value


def _encode(receipt: OperationReceipt) -> str:
    return json.dumps(
        receipt.to_dict(),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


class HistoryStore:
    """SQLite-backed, thread-safe store of :class:`OperationReceipt`.

    One connection guarded by one lock.  Receipt volume is low (a handful per
    request), so a connection pool would add failure modes without adding
    throughput.
    """

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._path = str(db_path)
        self._lock = threading.RLock()
        self._closed = False
        try:
            from openjarvis.security.file_utils import secure_mkdir

            if self._path != ":memory:":
                secure_mkdir(Path(self._path).expanduser().parent)
        except Exception:
            if self._path != ":memory:":
                Path(self._path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            self._path,
            timeout=10.0,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if self._path != ":memory:":
                try:
                    self._conn.execute("PRAGMA journal_mode=WAL")
                    self._conn.execute("PRAGMA synchronous=FULL")
                except sqlite3.DatabaseError:
                    logger.debug("Could not enable WAL on %s", self._path, exc_info=True)
            self._conn.executescript(_SCHEMA)
            self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            self._conn.commit()

    # -- lifecycle ---------------------------------------------------------
    @property
    def path(self) -> str:
        return self._path

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._conn.commit()
            finally:
                self._conn.close()

    def __enter__(self) -> "HistoryStore":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    # -- write -------------------------------------------------------------
    def record(self, receipt: OperationReceipt) -> bool:
        """Persist *receipt* atomically.  Returns False when it is not new.

        ``INSERT ... ON CONFLICT DO NOTHING`` makes re-persisting after an
        interrupted attempt idempotent: the same operation cannot appear twice,
        and a row is either fully committed or absent.
        """
        if not isinstance(receipt, OperationReceipt):
            raise TypeError("HistoryStore only records OperationReceipt instances")
        payload = _encode(receipt)
        category = _failure_category(receipt)
        with self._lock:
            if self._closed:
                raise RuntimeError("HistoryStore is closed")
            cursor = self._conn.execute(
                """
                INSERT INTO operation_receipts (
                    operation_id, parent_task_id, project, operation_type,
                    responsible, tool_call_id, execution_status,
                    verification_status, verification_receipt_id,
                    requested_action, error, failure_category,
                    timestamp, recorded_at, payload, schema_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(operation_id) DO NOTHING
                """,
                (
                    receipt.operation_id,
                    receipt.parent_task_id,
                    receipt.project,
                    receipt.operation_type,
                    receipt.responsible,
                    receipt.tool_call_id,
                    receipt.execution_status,
                    receipt.verification_status,
                    receipt.verification_receipt_id,
                    receipt.requested_action,
                    receipt.error,
                    category,
                    float(receipt.timestamp),
                    time.time(),
                    payload,
                    SCHEMA_VERSION,
                ),
            )
            inserted = cursor.rowcount > 0
            self._conn.commit()
        return inserted

    def record_many(self, receipts: Iterable[OperationReceipt]) -> int:
        return sum(1 for receipt in receipts if self.record(receipt))

    # -- read --------------------------------------------------------------
    @staticmethod
    def _decode(row: sqlite3.Row) -> Optional[OperationReceipt]:
        try:
            raw = json.loads(row["payload"])
        except (TypeError, ValueError):
            return None
        try:
            return OperationReceipt.from_dict(raw)
        except (TypeError, ValueError, KeyError):
            return None

    def _select(
        self,
        *,
        task_id: str = "",
        project: str = "",
        since: Optional[float] = None,
        until: Optional[float] = None,
        execution_status: str = "",
        verification_status: str = "",
        failure_category: str = "",
        order: str = "asc",
        limit: int = 200,
        offset: int = 0,
    ) -> list[sqlite3.Row]:
        clauses: list[str] = []
        params: list[Any] = []
        if task_id:
            clauses.append("parent_task_id = ?")
            params.append(task_id)
        if project:
            clauses.append("project = ?")
            params.append(project)
        if since is not None:
            clauses.append("timestamp >= ?")
            params.append(float(since))
        if until is not None:
            clauses.append("timestamp <= ?")
            params.append(float(until))
        if execution_status:
            clauses.append("execution_status = ?")
            params.append(execution_status)
        if verification_status:
            clauses.append("verification_status = ?")
            params.append(verification_status)
        if failure_category:
            clauses.append("failure_category = ?")
            params.append(failure_category)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        direction = "DESC" if str(order).lower() == "desc" else "ASC"
        sql = (
            "SELECT * FROM operation_receipts"
            f"{where} ORDER BY timestamp {direction}, rowid {direction}"
            " LIMIT ? OFFSET ?"
        )
        params.extend([max(1, int(limit)), max(0, int(offset))])
        with self._lock:
            if self._closed:
                raise RuntimeError("HistoryStore is closed")
            return list(self._conn.execute(sql, params))

    def query(
        self,
        *,
        task_id: str = "",
        project: str = "",
        since: Optional[float] = None,
        until: Optional[float] = None,
        execution_status: str = "",
        verification_status: str = "",
        failure_category: str = "",
        order: str = "asc",
        limit: int = 200,
        offset: int = 0,
    ) -> list[OperationReceipt]:
        """Return decoded receipts matching the filters (oldest first).

        A row whose payload cannot be decoded is skipped rather than raised:
        one bad row must not hide the rest of a task's history.  Call
        :meth:`integrity_report` to count and :meth:`purge_corrupt` to remove
        them.
        """
        rows = self._select(
            task_id=task_id,
            project=project,
            since=since,
            until=until,
            execution_status=execution_status,
            verification_status=verification_status,
            failure_category=failure_category,
            order=order,
            limit=limit,
            offset=offset,
        )
        out: list[OperationReceipt] = []
        for row in rows:
            decoded = self._decode(row)
            if decoded is not None:
                out.append(decoded)
        return out

    def for_task(self, task_id: str, *, limit: int = 200) -> list[OperationReceipt]:
        return self.query(task_id=task_id, limit=limit)

    def for_project(self, project: str, *, limit: int = 200) -> list[OperationReceipt]:
        return self.query(project=project, limit=limit)

    def failed(self, *, limit: int = 200) -> list[OperationReceipt]:
        return self.query(execution_status=EXECUTION_FAILED, limit=limit)

    def blocked(self, *, limit: int = 200) -> list[OperationReceipt]:
        return self.query(execution_status=EXECUTION_BLOCKED, limit=limit)

    def between(self, start: float, end: float, *, limit: int = 200) -> list[OperationReceipt]:
        return self.query(since=start, until=end, limit=limit)

    def recent(self, *, limit: int = 32) -> list[OperationReceipt]:
        return self.query(order="desc", limit=limit)

    def get(self, operation_id: str) -> Optional[OperationReceipt]:
        if not isinstance(operation_id, str) or not operation_id:
            return None
        with self._lock:
            if self._closed:
                raise RuntimeError("HistoryStore is closed")
            row = self._conn.execute(
                "SELECT * FROM operation_receipts WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
        return self._decode(row) if row is not None else None

    # -- maintenance -------------------------------------------------------
    def count(self) -> int:
        with self._lock:
            if self._closed:
                raise RuntimeError("HistoryStore is closed")
            return int(
                self._conn.execute("SELECT COUNT(*) FROM operation_receipts").fetchone()[0]
            )

    def stats(self) -> dict[str, Any]:
        """Cheap counters for diagnostics; does not decode payloads."""
        with self._lock:
            if self._closed:
                raise RuntimeError("HistoryStore is closed")
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS total,
                       COUNT(DISTINCT parent_task_id) AS tasks,
                       COUNT(DISTINCT project) AS projects,
                       MIN(timestamp) AS oldest,
                       MAX(timestamp) AS newest
                FROM operation_receipts
                """
            ).fetchone()
            failed = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM operation_receipts WHERE execution_status = ?",
                    (EXECUTION_FAILED,),
                ).fetchone()[0]
            )
            blocked = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM operation_receipts WHERE execution_status = ?",
                    (EXECUTION_BLOCKED,),
                ).fetchone()[0]
            )
        return {
            "total": int(row["total"] or 0),
            "tasks": int(row["tasks"] or 0),
            "projects": int(row["projects"] or 0),
            "failed": failed,
            "blocked": blocked,
            "oldest": float(row["oldest"]) if row["oldest"] is not None else 0.0,
            "newest": float(row["newest"]) if row["newest"] is not None else 0.0,
        }

    def integrity_report(self, *, scan_limit: int = 10000) -> dict[str, Any]:
        """Report how many stored payloads cannot be decoded.

        ``sqlite_integrity`` answers a different question (is the file
        structurally sound); a row can be structurally fine and still hold a
        payload this code cannot read, which is what ``corrupt`` counts.
        """
        with self._lock:
            if self._closed:
                raise RuntimeError("HistoryStore is closed")
            try:
                sqlite_integrity = str(
                    self._conn.execute("PRAGMA integrity_check").fetchone()[0]
                )
            except sqlite3.DatabaseError as exc:
                sqlite_integrity = f"error: {exc}"
            rows = list(
                self._conn.execute(
                    "SELECT payload FROM operation_receipts "
                    "ORDER BY timestamp DESC, rowid DESC LIMIT ?",
                    (max(1, int(scan_limit)),),
                )
            )
        corrupt = sum(1 for row in rows if self._decode_row_payload(row["payload"]) is None)
        return {
            "scanned": len(rows),
            "corrupt": corrupt,
            "sqlite_integrity": sqlite_integrity,
        }

    @staticmethod
    def _decode_row_payload(payload: Any) -> Optional[OperationReceipt]:
        try:
            raw = json.loads(payload)
            return OperationReceipt.from_dict(raw)
        except (TypeError, ValueError, KeyError):
            return None

    def purge_corrupt(self, *, scan_limit: int = 10000) -> int:
        """Delete rows whose payload cannot be decoded; return how many."""
        with self._lock:
            if self._closed:
                raise RuntimeError("HistoryStore is closed")
            rows = list(
                self._conn.execute(
                    "SELECT operation_id, payload FROM operation_receipts "
                    "ORDER BY timestamp DESC, rowid DESC LIMIT ?",
                    (max(1, int(scan_limit)),),
                )
            )
            bad = [
                row["operation_id"]
                for row in rows
                if self._decode_row_payload(row["payload"]) is None
            ]
            if bad:
                self._conn.executemany(
                    "DELETE FROM operation_receipts WHERE operation_id = ?",
                    [(operation_id,) for operation_id in bad],
                )
                self._conn.commit()
        return len(bad)

    def prune(
        self,
        *,
        keep_days: float = 0.0,
        max_records: int = 0,
        now: Optional[float] = None,
    ) -> dict[str, int]:
        """Apply retention.  Both limits are explicit; zero means "no limit".

        ``keep_days`` removes receipts older than the window.  ``max_records``
        then removes the oldest survivors until the cap holds.  Returns what
        each rule removed so the caller can log a measured number instead of
        assuming the DB stayed small.
        """
        deleted_age = 0
        deleted_cap = 0
        reference = time.time() if now is None else float(now)
        with self._lock:
            if self._closed:
                raise RuntimeError("HistoryStore is closed")
            if keep_days and keep_days > 0:
                cutoff = reference - float(keep_days) * 86400.0
                cursor = self._conn.execute(
                    "DELETE FROM operation_receipts WHERE timestamp < ?", (cutoff,)
                )
                deleted_age = max(0, int(cursor.rowcount or 0))
            if max_records and max_records > 0:
                cursor = self._conn.execute(
                    """
                    DELETE FROM operation_receipts
                    WHERE operation_id NOT IN (
                        SELECT operation_id FROM operation_receipts
                        ORDER BY timestamp DESC, rowid DESC
                        LIMIT ?
                    )
                    """,
                    (int(max_records),),
                )
                deleted_cap = max(0, int(cursor.rowcount or 0))
            self._conn.commit()
        return {
            "deleted_by_age": deleted_age,
            "deleted_by_cap": deleted_cap,
            "remaining": self.count(),
        }


# -- process-wide attachment ------------------------------------------------

_STORE: Optional[HistoryStore] = None
_STORE_LOCK = threading.Lock()


def attach_history_store(store: Optional[HistoryStore]) -> Optional[HistoryStore]:
    """Make *store* the process-wide receipt sink.  Returns the previous one.

    Attachment is explicit because a library must never create databases in a
    user's home directory as a side effect of importing it.  The server and
    CLI entry points attach; tests attach a temp store or nothing.
    """
    global _STORE
    with _STORE_LOCK:
        previous = _STORE
        _STORE = store
    return previous


def detach_history_store() -> Optional[HistoryStore]:
    return attach_history_store(None)


def current_history_store() -> Optional[HistoryStore]:
    return _STORE


def history_store_from_config(config: Any) -> Optional[HistoryStore]:
    """Build (and prune) the configured store, or return None when disabled.

    Failure to open the store is logged and downgraded to "no durable
    history": losing diagnostics must never stop a chat request.
    """
    settings = getattr(config, "history", None)
    if settings is None or not getattr(settings, "enabled", False):
        return None
    try:
        store = HistoryStore(getattr(settings, "db_path", "") or ":memory:")
        store.prune(
            keep_days=float(getattr(settings, "retention_days", 0) or 0),
            max_records=int(getattr(settings, "max_records", 0) or 0),
        )
        return store
    except Exception:
        logger.warning("Could not open execution history store", exc_info=True)
        return None


def persist_receipt(receipt: OperationReceipt) -> bool:
    """Write *receipt* to the attached store, if any.  Never raises.

    Instrumentation is not allowed to change what a tool reported, so a
    failed persistence is a lost diagnostic line, not a failed operation.
    """
    store = _STORE
    if store is None:
        return False
    try:
        return store.record(receipt)
    except Exception:
        logger.debug("Could not persist operation receipt", exc_info=True)
        return False


def query_history(**filters: Any) -> list[OperationReceipt]:
    """Query the attached store; empty when none is attached."""
    store = _STORE
    if store is None:
        return []
    try:
        return store.query(**filters)
    except Exception:
        logger.debug("Could not query operation history", exc_info=True)
        return []


__all__ = [
    "SCHEMA_VERSION",
    "HistoryStore",
    "attach_history_store",
    "current_history_store",
    "detach_history_store",
    "history_store_from_config",
    "persist_receipt",
    "query_history",
]
