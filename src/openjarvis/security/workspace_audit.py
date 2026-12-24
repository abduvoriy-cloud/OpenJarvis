"""Durable, content-free auditing for workspace access (Mission 8.4).

Workspace tool invocations append metadata-only rows to the
``workspace_audit_events`` table of the *existing* security audit SQLite
database (see :class:`openjarvis.security.audit.AuditLogger`).  The table has
its own hash chain so tampering is detectable, and no second database is
created.

Everything in this module is deliberately fail-soft for the *operation*: a
missing or unwritable audit database never turns a permitted read into a
failed one, but the persistence failure is reported explicitly (result
metadata, health API, CLI) rather than swallowed silently.  Denials are still
returned as blocked and still recorded in the bounded in-process log.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from openjarvis.security.types import WorkspaceAuditRecord

logger = logging.getLogger(__name__)

# -- event names -------------------------------------------------------------

EVENT_REQUESTED = "workspace_access_requested"
EVENT_ALLOWED = "workspace_authorization_allowed"
EVENT_DENIED = "workspace_authorization_denied"
EVENT_LIST_COMPLETED = "workspace_list_completed"
EVENT_SEARCH_COMPLETED = "workspace_search_completed"
EVENT_READ_COMPLETED = "workspace_read_completed"
EVENT_ANALYZE_COMPLETED = "workspace_analyze_completed"
EVENT_FAILED = "workspace_operation_failed"
#: Partially completed operations are recorded on the tool's ``*_completed``
#: or failed event with ``status="partial"`` plus ``truncated``/``read_errors``
#: metadata, so one row answers both "what ran" and "was it complete".
EVENT_RECEIPT_LINKED = "workspace_operation_receipt"
EVENT_SENSITIVE_DENIED = "workspace_sensitive_access_denied"
EVENT_TRAVERSAL_REJECTED = "workspace_path_traversal_rejected"
EVENT_SYMLINK_REJECTED = "workspace_symlink_rejected"
EVENT_HARDLINK_REJECTED = "workspace_hardlink_rejected"

#: All event names this subsystem can write.  Useful for inspection/allowlists.
WORKSPACE_AUDIT_EVENTS = frozenset(
    {
        EVENT_REQUESTED,
        EVENT_ALLOWED,
        EVENT_DENIED,
        EVENT_LIST_COMPLETED,
        EVENT_SEARCH_COMPLETED,
        EVENT_READ_COMPLETED,
        EVENT_ANALYZE_COMPLETED,
        EVENT_FAILED,
        EVENT_RECEIPT_LINKED,
        EVENT_SENSITIVE_DENIED,
        EVENT_TRAVERSAL_REJECTED,
        EVENT_SYMLINK_REJECTED,
        EVENT_HARDLINK_REJECTED,
    }
)

# Audit persistence states reported separately from operation results.
AUDIT_RECORDED = "recorded"
AUDIT_FAILED = "failed"
AUDIT_UNAVAILABLE = "unavailable"
AUDIT_NOT_CONFIGURED = "not_configured"


def denial_event_name(reason: str) -> str:
    """Map an ``AccessDenied.reason`` to the specific denial event name."""
    value = str(reason or "")
    if value == "sensitive_path":
        return EVENT_SENSITIVE_DENIED
    if value == "traversal":
        return EVENT_TRAVERSAL_REJECTED
    if value in {"symlink_escape", "symlink_not_allowed", "reparse_point"}:
        return EVENT_SYMLINK_REJECTED
    if value == "hardlink_not_allowed":
        return EVENT_HARDLINK_REJECTED
    return EVENT_DENIED


# -- root identifiers --------------------------------------------------------


def canonical_root(root: Any) -> str:
    """Return the normalized canonical string for an authorized root."""
    try:
        resolved = Path(root).expanduser().resolve(strict=False)
        return os.path.normcase(str(resolved))
    except (OSError, RuntimeError):
        return os.path.normcase(os.path.abspath(os.fspath(root)))


def root_identifier(root: Any) -> str:
    """Return a stable, non-disclosing identifier for an authorized root."""
    digest = hashlib.sha256(canonical_root(root).encode("utf-8")).hexdigest()
    return f"r-{digest[:16]}"


def workspace_identifier(root: Any) -> str:
    """Return the deterministic workspace id derived from the root identity."""
    return f"ws-{root_identifier(root)[2:10]}"


# -- write results and sinks -------------------------------------------------


@dataclass(frozen=True, slots=True)
class AuditWriteResult:
    """Outcome of one audit persistence attempt (separate from operation)."""

    status: str = AUDIT_RECORDED
    event_id: Optional[int] = None
    error: str = ""

    @property
    def persisted(self) -> bool:
        return self.status == AUDIT_RECORDED

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"status": self.status, "persisted": self.persisted}
        if self.event_id is not None:
            out["event_id"] = self.event_id
        if self.error:
            out["error"] = self.error
        return out


class WorkspaceAuditSink:
    """Interface used by workspace tools to persist audit records."""

    def record(self, record: WorkspaceAuditRecord) -> AuditWriteResult:
        raise NotImplementedError


class _NullSink(WorkspaceAuditSink):
    def __init__(self, reason: str) -> None:
        self._reason = reason

    def record(self, record: WorkspaceAuditRecord) -> AuditWriteResult:
        return AuditWriteResult(status=AUDIT_UNAVAILABLE, error=self._reason)


class _AuditLoggerSink(WorkspaceAuditSink):
    def __init__(self, audit_logger: Any, key: str) -> None:
        self._logger = audit_logger
        self.key = key

    def record(self, record: WorkspaceAuditRecord) -> AuditWriteResult:
        try:
            row_id = self._logger.log_workspace(record)
            return AuditWriteResult(status=AUDIT_RECORDED, event_id=int(row_id))
        except Exception as exc:  # noqa: BLE001 - failure must be reported, not raised
            _note_failure(self.key, exc)
            return AuditWriteResult(
                status=AUDIT_FAILED,
                error=f"{type(exc).__name__}: {str(exc)[:180]}",
            )


_SINKS: Dict[str, WorkspaceAuditSink] = {}
_SINKS_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()
_FAILURE_COUNT = 0
_UNAVAILABLE_COUNT = 0
_LAST_ERROR = ""


def _note_failure(key: str, exc: BaseException) -> None:
    global _FAILURE_COUNT, _LAST_ERROR
    with _STATE_LOCK:
        _FAILURE_COUNT += 1
        _LAST_ERROR = f"{type(exc).__name__}: {str(exc)[:180]}"
    logger.warning("Workspace audit persistence failed for %s: %s", key, exc)


def _note_unavailable(reason: str) -> None:
    global _UNAVAILABLE_COUNT, _LAST_ERROR
    with _STATE_LOCK:
        _UNAVAILABLE_COUNT += 1
        _LAST_ERROR = reason


def reset_workspace_audit_sinks() -> None:
    """Close and forget cached audit sinks (tests / diagnostics)."""
    global _FAILURE_COUNT, _UNAVAILABLE_COUNT, _LAST_ERROR
    with _SINKS_LOCK:
        sinks = list(_SINKS.values())
        _SINKS.clear()
    for sink in sinks:
        closer = getattr(getattr(sink, "_logger", None), "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass
    with _STATE_LOCK:
        _FAILURE_COUNT = 0
        _UNAVAILABLE_COUNT = 0
        _LAST_ERROR = ""


def sink_for_logger(audit_logger: Any) -> WorkspaceAuditSink:
    """Wrap an explicitly supplied ``AuditLogger`` (or compatible object)."""
    if audit_logger is None:
        raise TypeError("audit_logger is required")
    return _AuditLoggerSink(audit_logger, key="explicit")


def resolve_ambient_db_path(config: Any = None) -> str:
    """Return the configured audit database path, or ``""`` if unusable."""
    try:
        if config is None:
            from openjarvis.core.config import load_config

            config = load_config()
        security = getattr(config, "security", None)
        raw = getattr(security, "audit_log_path", "") if security is not None else ""
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not resolve audit configuration: %s", exc)
        return ""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    return raw


def resolve_workspace_audit_sink(config: Any = None) -> WorkspaceAuditSink:
    """Return the cached durable sink for the configured audit database.

    A missing/invalid configuration yields a sink that reports ``unavailable``
    for every event instead of raising, so the caller can report the audit
    result separately from the operation result.
    """
    db_path = resolve_ambient_db_path(config)
    if not db_path:
        _note_unavailable("audit log path is not configured")
        return _NullSink("audit log path is not configured")
    key = os.path.normcase(os.path.abspath(db_path))
    with _SINKS_LOCK:
        existing = _SINKS.get(key)
        if existing is not None:
            return existing
    try:
        from openjarvis.security.audit import AuditLogger

        audit_logger = AuditLogger(db_path=db_path)
    except Exception as exc:  # noqa: BLE001 - DB unavailable must not break tools
        _note_unavailable(f"{type(exc).__name__}: {str(exc)[:120]}")
        logger.warning("Workspace audit database unavailable (%s): %s", key, exc)
        return _NullSink(f"audit database unavailable: {type(exc).__name__}")
    sink = _AuditLoggerSink(audit_logger, key=key)
    with _SINKS_LOCK:
        _SINKS.setdefault(key, sink)
        return _SINKS[key]


def audit_sink_state() -> dict[str, Any]:
    """Return process-level write health observed by this module."""
    with _STATE_LOCK:
        return {
            "open_sinks": len(_SINKS),
            "failure_count": _FAILURE_COUNT,
            "unavailable_count": _UNAVAILABLE_COUNT,
            "last_error": _LAST_ERROR,
        }


# -- read-only inspection ----------------------------------------------------


@dataclass(slots=True)
class AuditQueryOutcome:
    """Result of a read-only audit inspection."""

    status: str = "ok"  # ok | missing | unavailable
    records: List[WorkspaceAuditRecord] = field(default_factory=list)
    error: str = ""


@dataclass(slots=True)
class AuditStoreState:
    """Probed state of the durable workspace audit store."""

    status: str = "UNVERIFIED"  # HEALTHY | DEGRADED | UNVERIFIED | UNAVAILABLE
    event_count: int = 0
    chain_valid: Optional[bool] = None
    chain_broken_at: Optional[int] = None
    error: str = ""


def _readonly_connect(db_path: str) -> sqlite3.Connection:
    path = Path(db_path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(str(path))
    uri = "file:" + quote(path.resolve().as_posix(), safe="/:") + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=5.0)


def _row_to_record(row: tuple) -> WorkspaceAuditRecord:
    return WorkspaceAuditRecord(
        timestamp=float(row[0] or 0.0),
        event=str(row[1] or ""),
        tool=str(row[2] or ""),
        workspace_id=str(row[3] or ""),
        root_id=str(row[4] or ""),
        requested=str(row[5] or ""),
        classification=str(row[6] or ""),
        status=str(row[7] or ""),
        refusal_category=str(row[8] or ""),
        truncated=bool(row[9]),
        files_inspected=int(row[10] or 0),
        results_returned=int(row[11] or 0),
        bytes_read=int(row[12] or 0),
        receipt_id=str(row[13] or ""),
        operation_ref=str(row[14] or ""),
    )


_SELECT_COLUMNS = (
    "timestamp, event, tool, workspace_id, root_id, requested, classification,"
    " status, refusal_category, truncated, files_inspected, results_returned,"
    " bytes_read, receipt_id, operation_ref"
)


def read_workspace_audit(
    db_path: Any,
    *,
    event: Optional[str] = None,
    tool: Optional[str] = None,
    workspace_id: Optional[str] = None,
    status: Optional[str] = None,
    since: Optional[float] = None,
    limit: int = 100,
) -> AuditQueryOutcome:
    """Read workspace audit rows through a read-only SQLite connection.

    This never creates or migrates the database, so inspection is safe even
    when no audit has ever been written.
    """
    if not db_path or not str(db_path).strip():
        return AuditQueryOutcome(status="missing", error="audit log path not configured")
    try:
        conn = _readonly_connect(str(db_path))
    except FileNotFoundError:
        return AuditQueryOutcome(status="missing", error="audit database does not exist")
    except sqlite3.Error as exc:
        return AuditQueryOutcome(status="unavailable", error=str(exc)[:200])
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table'"
            " AND name='workspace_audit_events'"
        ).fetchone()
        if not has_table:
            return AuditQueryOutcome(status="missing", error="no workspace audit events yet")
        sql = f"SELECT {_SELECT_COLUMNS} FROM workspace_audit_events WHERE 1=1"
        params: list = []
        if event is not None:
            sql += " AND event = ?"
            params.append(event)
        if tool is not None:
            sql += " AND tool = ?"
            params.append(tool)
        if workspace_id is not None:
            sql += " AND workspace_id = ?"
            params.append(workspace_id)
        if status is not None:
            sql += " AND status = ?"
            params.append(status)
        if since is not None:
            sql += " AND timestamp >= ?"
            params.append(since)
        sql += " ORDER BY id DESC LIMIT ?"
        try:
            bounded = max(1, min(int(limit), 1000))
        except (TypeError, ValueError):
            bounded = 100
        params.append(bounded)
        rows = conn.execute(sql, params).fetchall()
        return AuditQueryOutcome(
            status="ok", records=[_row_to_record(row) for row in rows]
        )
    except sqlite3.Error as exc:
        return AuditQueryOutcome(status="unavailable", error=str(exc)[:200])
    finally:
        conn.close()


def probe_workspace_audit_store(db_path: Any) -> AuditStoreState:
    """Probe the real audit store: never report HEALTHY on initialization alone."""
    if not db_path or not str(db_path).strip():
        return AuditStoreState(status="UNAVAILABLE", error="audit log path not configured")
    try:
        conn = _readonly_connect(str(db_path))
    except FileNotFoundError:
        return AuditStoreState(status="UNVERIFIED", error="no audit database yet")
    except sqlite3.Error as exc:
        return AuditStoreState(status="UNAVAILABLE", error=str(exc)[:200])
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table'"
            " AND name='workspace_audit_events'"
        ).fetchone()
        if not has_table:
            return AuditStoreState(status="UNVERIFIED", error="no workspace audit events yet")
        count_row = conn.execute(
            "SELECT COUNT(*) FROM workspace_audit_events"
        ).fetchone()
        event_count = int(count_row[0] if count_row else 0)
        rows = conn.execute(
            "SELECT id, timestamp, event, tool, workspace_id, root_id, requested,"
            " classification, status, refusal_category, truncated,"
            " files_inspected, results_returned, bytes_read, receipt_id,"
            " operation_ref, row_hash, prev_hash"
            " FROM workspace_audit_events ORDER BY id"
        ).fetchall()
        expected_prev = ""
        seen_hashed = False
        for row in rows:
            rid = row[0]
            stored_hash = row[16]
            stored_prev = row[17]
            if not stored_hash:
                if seen_hashed:
                    return AuditStoreState(
                        status="DEGRADED",
                        event_count=event_count,
                        chain_valid=False,
                        chain_broken_at=int(rid),
                        error="unhashed row after hashed row",
                    )
                continue
            seen_hashed = True
            if stored_prev != expected_prev:
                return AuditStoreState(
                    status="DEGRADED",
                    event_count=event_count,
                    chain_valid=False,
                    chain_broken_at=int(rid),
                    error="prev_hash mismatch",
                )
            fields = [row[1]] + list(row[2:16])
            hash_input = f"{stored_prev}|" + "|".join(str(v) for v in fields)
            computed = hashlib.sha256(hash_input.encode()).hexdigest()
            if computed != stored_hash:
                return AuditStoreState(
                    status="DEGRADED",
                    event_count=event_count,
                    chain_valid=False,
                    chain_broken_at=int(rid),
                    error="row_hash mismatch",
                )
            expected_prev = stored_hash
        return AuditStoreState(
            status="HEALTHY", event_count=event_count, chain_valid=True
        )
    except sqlite3.Error as exc:
        return AuditStoreState(status="UNAVAILABLE", error=str(exc)[:200])
    finally:
        conn.close()


__all__ = [
    "AUDIT_FAILED",
    "AUDIT_NOT_CONFIGURED",
    "AUDIT_RECORDED",
    "AUDIT_UNAVAILABLE",
    "AuditQueryOutcome",
    "AuditStoreState",
    "AuditWriteResult",
    "EVENT_ALLOWED",
    "EVENT_ANALYZE_COMPLETED",
    "EVENT_DENIED",
    "EVENT_FAILED",
    "EVENT_HARDLINK_REJECTED",
    "EVENT_LIST_COMPLETED",
    "EVENT_READ_COMPLETED",
    "EVENT_RECEIPT_LINKED",
    "EVENT_REQUESTED",
    "EVENT_SEARCH_COMPLETED",
    "EVENT_SENSITIVE_DENIED",
    "EVENT_SYMLINK_REJECTED",
    "EVENT_TRAVERSAL_REJECTED",
    "WORKSPACE_AUDIT_EVENTS",
    "WorkspaceAuditSink",
    "audit_sink_state",
    "canonical_root",
    "denial_event_name",
    "probe_workspace_audit_store",
    "read_workspace_audit",
    "reset_workspace_audit_sinks",
    "resolve_ambient_db_path",
    "resolve_workspace_audit_sink",
    "root_identifier",
    "sink_for_logger",
    "workspace_identifier",
]
