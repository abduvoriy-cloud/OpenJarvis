"""SQLite-backed trace storage."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Any, Iterator, List, Optional

from openjarvis.core.events import Event, EventBus, EventType
from openjarvis.core.types import (
    StepType,
    Trace,
    TraceStep,
    VerificationStatus,
)
from openjarvis.core.verification import (
    VerificationEvidenceSnapshot,
    normalize_verification_result,
    trusted_evidence_fields,
)

_VERIFICATION_PROVENANCE_KEY = "_trace_provenance"


@contextmanager
def _exclusive_file_lock(path: Path) -> Iterator[None]:
    """Lock a sidecar file across processes while initializing its key."""
    from openjarvis.security.file_utils import restrict_to_current_user, secure_mkdir

    secure_mkdir(path.parent)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.chmod(path, 0o600)
        # Windows: os.chmod above is a no-op for access control, so the lock
        # file would stay group/world readable. It contains no secret, but a
        # predictable, writable sidecar next to the key is still a hazard.
        restrict_to_current_user(path)
        if os.name == "nt":
            import msvcrt

            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _load_or_create_verification_key(db_path: str) -> bytes:
    if db_path == ":memory:":
        return secrets.token_bytes(32)

    database_path = Path(db_path).expanduser().resolve()
    key_path = database_path.with_name(database_path.name + ".verification-key")
    lock_path = database_path.with_name(database_path.name + ".verification-lock")
    from openjarvis.security.file_utils import secure_write_text

    with _exclusive_file_lock(lock_path):
        if key_path.exists():
            try:
                key = bytes.fromhex(key_path.read_text(encoding="ascii").strip())
            except (OSError, UnicodeError, ValueError) as exc:
                raise ValueError("Trace verification key is malformed or unreadable") from exc
            if len(key) != 32:
                raise ValueError("Trace verification key has an invalid length")
            return key

        key = secrets.token_bytes(32)
        secure_write_text(key_path, key.hex(), mode=0o600, encoding="ascii")
        return key


def _verification_signature(
    key: bytes,
    *,
    trace_id: str,
    step_index: int,
    tool_name: str,
    execution_success: Any,
    verification: dict[str, Any],
) -> str:
    payload = {
        "trace_id": trace_id,
        "step_index": step_index,
        "tool": tool_name,
        "success": execution_success,
        "status": verification.get("status"),
        "verifier": verification.get("verifier"),
        "evidence": verification.get("evidence"),
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hmac.new(key, encoded, hashlib.sha256).hexdigest()


def _has_valid_verification_signature(
    key: bytes,
    verification: Any,
    *,
    trace_id: str,
    step_index: int,
    tool_name: str,
    execution_success: Any,
) -> bool:
    if type(verification) is not dict:
        return False
    signature = verification.get(_VERIFICATION_PROVENANCE_KEY)
    if type(signature) is not str:
        return False
    try:
        expected = _verification_signature(
            key,
            trace_id=trace_id,
            step_index=step_index,
            tool_name=tool_name,
            execution_success=execution_success,
            verification=verification,
        )
    except (TypeError, ValueError, RecursionError):
        return False
    return hmac.compare_digest(signature, expected)


def _json_or_default(raw: Any, default: Any) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return default


# Skill attribution tags published by SkillTool. They are descriptive labels
# (which skill ran, where it came from), not tool payloads, and the trace
# optimizer buckets runs by them. Allowlist them so the tool-payload scrubber
# cannot erase attribution along with arguments and results.
_SAFE_SKILL_METADATA_KEYS = frozenset(
    {"skill", "skill_source", "skill_kind", "steps"}
)
_SKILL_METADATA_MAX_LENGTH = 200


def _safe_skill_metadata(metadata: Any) -> dict[str, Any]:
    """Return only bounded, JSON-safe skill attribution fields."""
    if not isinstance(metadata, dict):
        return {}
    safe: dict[str, Any] = {}
    for key in _SAFE_SKILL_METADATA_KEYS:
        value = metadata.get(key)
        if type(value) is str:
            safe[key] = value[:_SKILL_METADATA_MAX_LENGTH]
        elif key == "steps" and type(value) is int:
            safe[key] = value
    return safe


def _safe_verification_metadata(
    verification: Any,
    execution_success: Any,
    *,
    trusted_provenance: bool = False,
    persisted_record: bool = False,
) -> dict[str, Any]:
    """Return bounded verification metadata, failing closed on malformed data."""
    fallback = {
        "status": VerificationStatus.NOT_VERIFIED.value,
        "evidence": {},
    }
    if type(verification) is not dict:
        return fallback

    candidate = verification
    if trusted_provenance and "verifier" not in candidate:
        candidate = {
            **candidate,
            "verifier": "trace_collector",
        }
    elif persisted_record and "verifier" not in candidate:
        candidate = {
            **candidate,
            "verifier": "trace_store",
        }
    if (
        persisted_record
        and not trusted_provenance
        and verification.get("status") == VerificationStatus.VERIFIED.value
    ):
        evidence_candidate = {
            **candidate,
            "status": VerificationStatus.VERIFICATION_FAILED.value,
        }
        normalized_evidence = normalize_verification_result(
            evidence_candidate,
            execution_success=execution_success,
        )
        return {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": dict(normalized_evidence.evidence),
        }

    normalized = normalize_verification_result(
        candidate,
        execution_success=execution_success,
    )
    if (
        normalized.status == VerificationStatus.VERIFIED
        and not trusted_provenance
    ):
        return fallback
    return {
        "status": normalized.status.value,
        "evidence": dict(normalized.evidence),
    }


def _validated_verification_metadata(
    verification: Any,
    execution_success: Any,
    *,
    expected_tool_name: str | None = None,
) -> VerificationEvidenceSnapshot | None:
    """Return the minted *verification* record, or ``None``.

    Accepts only a ``VerificationEvidenceSnapshot`` minted by
    ``core.verification.issue_verification_evidence_snapshot`` from a receipt
    that module actually issued. Anything else — a dict, a receipt, a
    hand-built snapshot-shaped object, or a copy — yields ``None``.

    This is the fix for RK-29 / T-24. Previously any caller could import the
    module-global ``_VERIFICATION_PROVENANCE`` object, build the neighbouring
    dataclass by hand, and the store would sign the forgery with its own HMAC
    key. Trust now comes from the *type* of an object only the verification
    module can mint, not from a sentinel value a caller can copy.

    ``expected_tool_name`` additionally binds the evidence to one tool: a
    snapshot minted for ``file_write`` must never certify a row claiming
    ``shell_exec``.

    *execution_success* is accepted for call-site compatibility and ignored:
    the authoritative success signal is the one recorded at mint time.
    """
    if (
        trusted_evidence_fields(verification, expected_tool_name=expected_tool_name)
        is None
    ):
        return None
    return verification


def _public_verification_metadata(
    verification: Any,
    execution_success: Any,
    *,
    expected_tool_name: str | None = None,
) -> dict[str, Any]:
    trusted = trusted_evidence_fields(
        verification, expected_tool_name=expected_tool_name
    )
    if trusted is None:
        return {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
    status, verifier, evidence = trusted
    return _safe_verification_metadata(
        {
            "status": status,
            "verifier": verifier,
            "evidence": evidence,
        },
        execution_success,
        trusted_provenance=True,
    )


def _verification_metadata_for_storage(
    verification: Any,
    execution_success: Any,
    *,
    key: bytes,
    trace_id: str,
    step_index: int,
    tool_name: str,
) -> dict[str, Any]:
    trusted = trusted_evidence_fields(
        verification, expected_tool_name=tool_name
    )
    if trusted is not None:
        status, verifier, evidence = trusted
        safe = _safe_verification_metadata(
            {
                "status": status,
                "verifier": verifier,
                "evidence": evidence,
            },
            execution_success,
            trusted_provenance=True,
        )
        if safe["status"] != VerificationStatus.NOT_VERIFIED.value:
            safe["verifier"] = verifier
            safe[_VERIFICATION_PROVENANCE_KEY] = _verification_signature(
                key,
                trace_id=trace_id,
                step_index=step_index,
                tool_name=tool_name,
                execution_success=execution_success,
                verification=safe,
            )
        return safe

    return _safe_verification_metadata(verification, execution_success)


def _sanitize_trace_for_tool_privacy(
    trace: Trace,
    *,
    tool_arguments: Any = None,
    tool_results: Any = None,
) -> None:
    """Remove tool payloads and their alternate copies from a trace in place."""
    if not isinstance(trace.steps, list):
        trace.steps = []
    messages = trace.messages if isinstance(trace.messages, list) else []
    tool_steps = [
        step
        for step in trace.steps
        if isinstance(step, TraceStep) and step.step_type == StepType.TOOL_CALL
    ]
    has_tool_messages = any(
        isinstance(message, dict)
        and (
            message.get("role") == "tool"
            or any(
                key in message
                for key in ("tool_calls", "function_call", "tool_call_id")
            )
        )
        for message in messages
    )
    has_tool_step_payloads = any(
        isinstance(step, TraceStep)
        and isinstance(step.output, dict)
        and any(
            key in step.output
            for key in ("tool_calls", "tool_results", "content_blocks")
        )
        for step in trace.steps
    )
    has_agent_tool_payloads = bool(tool_arguments) or bool(tool_results)
    if (
        not tool_steps
        and not has_tool_messages
        and not has_tool_step_payloads
        and not has_agent_tool_payloads
    ):
        return

    sensitive_values: set[str] = set()

    def collect(value: Any) -> None:
        if isinstance(value, str):
            if len(value) >= 4:
                sensitive_values.add(value)
                try:
                    decoded = json.loads(value)
                except (TypeError, json.JSONDecodeError):
                    return
                if decoded != value:
                    collect(decoded)
        elif isinstance(value, dict):
            for nested in value.values():
                collect(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                collect(nested)

    def collect_output(value: Any) -> None:
        if isinstance(value, str):
            if value:
                sensitive_values.add(value)
        elif isinstance(value, dict):
            for nested in value.values():
                collect_output(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                collect_output(nested)

    for step in tool_steps:
        if isinstance(step.input, dict):
            collect(step.input.get("arguments"))
        if isinstance(step.output, dict):
            collect_output(step.output.get("result"))
    if isinstance(tool_arguments, (list, tuple)):
        for arguments in tool_arguments:
            collect(arguments)
    if isinstance(tool_results, (list, tuple)):
        for tool_result in tool_results:
            if isinstance(tool_result, dict):
                collect_output(tool_result)
            else:
                collect_output(getattr(tool_result, "content", None))
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "tool":
            collect_output(message.get("content"))
        for key in ("tool_calls", "function_call"):
            collect(message.get(key))
    for step in trace.steps:
        if not isinstance(step, TraceStep):
            continue
        if not isinstance(step.output, dict):
            continue
        collect(step.output.get("tool_calls"))
        for key in ("tool_results", "content_blocks"):
            collect_output(step.output.get(key))

    def redact(value: Any) -> Any:
        if isinstance(value, str):
            for secret in sorted(sensitive_values, key=len, reverse=True):
                value = value.replace(secret, "[redacted]")
            return value
        if isinstance(value, dict):
            return {
                key: redact(nested)
                for key, nested in value.items()
                if key
                not in {
                    "arguments",
                    "tool_calls",
                    "tool_results",
                    "content_blocks",
                    "tool_result",
                    "function_call",
                    "messages",
                }
            }
        if isinstance(value, list):
            return [redact(nested) for nested in value]
        if isinstance(value, tuple):
            return tuple(redact(nested) for nested in value)
        return value

    trace.query = redact(trace.query)
    trace.result = redact(trace.result)
    if not isinstance(trace.query, str):
        trace.query = ""
    if not isinstance(trace.result, str):
        trace.result = ""
    trace.messages = []
    metadata = redact(trace.metadata)
    trace.metadata = metadata if isinstance(metadata, dict) else {}
    for step in trace.steps:
        if not isinstance(step, TraceStep):
            continue
        if step.step_type != StepType.TOOL_CALL:
            step_input = redact(step.input)
            step_output = redact(step.output)
            step_metadata = redact(step.metadata)
            step.input = step_input if isinstance(step_input, dict) else {}
            step.output = step_output if isinstance(step_output, dict) else {}
            step.metadata = (
                step_metadata if isinstance(step_metadata, dict) else {}
            )

    for step in tool_steps:
        tool_name = (
            step.input.get("tool")
            if isinstance(step.input, dict)
            and type(step.input.get("tool")) is str
            else ""
        )
        success = (
            step.output.get("success")
            if isinstance(step.output, dict)
            and type(step.output.get("success")) is bool
            else False
        )
        verification = (
            step.metadata.get("verification")
            if isinstance(step.metadata, dict)
            else None
        )
        skill_metadata = _safe_skill_metadata(step.metadata)
        step.input = {"tool": tool_name}
        step.output = {"success": success}
        step.metadata = {"verification": verification, **skill_metadata}



def _json_default(value: Any) -> str:
    """Store bytes (e.g. Gemini thought_signature on tool calls) as base64 text."""
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(bytes(value)).decode("ascii")
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


_CREATE_TRACES = """\
CREATE TABLE IF NOT EXISTS traces (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id             TEXT    NOT NULL UNIQUE,
    query                TEXT    NOT NULL DEFAULT '',
    agent                TEXT    NOT NULL DEFAULT '',
    model                TEXT    NOT NULL DEFAULT '',
    engine               TEXT    NOT NULL DEFAULT '',
    result               TEXT    NOT NULL DEFAULT '',
    outcome              TEXT,
    feedback             REAL,
    started_at           REAL    NOT NULL DEFAULT 0.0,
    ended_at             REAL    NOT NULL DEFAULT 0.0,
    total_tokens         INTEGER NOT NULL DEFAULT 0,
    total_latency_seconds REAL   NOT NULL DEFAULT 0.0,
    metadata             TEXT    NOT NULL DEFAULT '{}',
    messages             TEXT    NOT NULL DEFAULT '[]'
);
"""

_CREATE_STEPS = """\
CREATE TABLE IF NOT EXISTS trace_steps (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id         TEXT    NOT NULL,
    step_index       INTEGER NOT NULL,
    step_type        TEXT    NOT NULL,
    timestamp        REAL    NOT NULL DEFAULT 0.0,
    duration_seconds REAL    NOT NULL DEFAULT 0.0,
    input            TEXT    NOT NULL DEFAULT '{}',
    output           TEXT    NOT NULL DEFAULT '{}',
    metadata         TEXT    NOT NULL DEFAULT '{}',
    FOREIGN KEY (trace_id) REFERENCES traces(trace_id)
);
"""

_CREATE_FTS = """\
CREATE VIRTUAL TABLE IF NOT EXISTS traces_fts USING fts5(
    trace_id, query, result, agent,
    content='traces',
    content_rowid='rowid',
    tokenize='unicode61'
);
"""

_FTS_SYNC_INSERT = """\
CREATE TRIGGER IF NOT EXISTS traces_fts_ai AFTER INSERT ON traces BEGIN
    INSERT INTO traces_fts(rowid, trace_id, query, result, agent)
    VALUES (new.rowid, new.trace_id, new.query, new.result, new.agent);
END;
"""

# The delete/update halves of the FTS5 external-content sync pair. Without
# them a row removed from `traces` keeps its index entry: the stored strings
# are not retained (external content), but the full inverted index is, so
# every token of the deleted query and result stays matchable and present in
# the file, and reads through the index start failing with "missing row N
# from content table". Nothing in-tree deletes traces today, but there is no
# retention either, so operators prune by hand — and that is the path that
# breaks.
_FTS_SYNC_DELETE = """\
CREATE TRIGGER IF NOT EXISTS traces_fts_ad AFTER DELETE ON traces BEGIN
    INSERT INTO traces_fts(traces_fts, rowid, trace_id, query, result, agent)
    VALUES ('delete', old.rowid, old.trace_id, old.query, old.result, old.agent);
END;
"""

# Currently defensive: the only UPDATE in this module touches `feedback`,
# which is not indexed. It matters the moment anything updates an indexed
# column, and costs nothing until then.
_FTS_SYNC_UPDATE = """\
CREATE TRIGGER IF NOT EXISTS traces_fts_au AFTER UPDATE ON traces BEGIN
    INSERT INTO traces_fts(traces_fts, rowid, trace_id, query, result, agent)
    VALUES ('delete', old.rowid, old.trace_id, old.query, old.result, old.agent);
    INSERT INTO traces_fts(rowid, trace_id, query, result, agent)
    VALUES (new.rowid, new.trace_id, new.query, new.result, new.agent);
END;
"""

_INSERT_TRACE = """\
INSERT INTO traces (
    trace_id, query, agent, model, engine, result,
    outcome, feedback, started_at, ended_at,
    total_tokens, total_latency_seconds, metadata, messages
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_INSERT_STEP = """\
INSERT INTO trace_steps (
    trace_id, step_index, step_type, timestamp,
    duration_seconds, input, output, metadata
) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""


def _db_locked(func):
    """Serialize access to the connection shared by trace worker threads."""

    @wraps(func)
    def wrapped(self, *args, **kwargs):
        with self._db_lock:
            return func(self, *args, **kwargs)

    return wrapped


class TraceStore:
    """Append-only SQLite store for interaction traces.

    Verified metadata is signed with a restrictive sidecar key so SQLite rows
    cannot assert trusted verification by status or plaintext provenance alone.
    This does not protect against a process or OS user that can read the key.
    """

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = (
            ":memory:"
            if str(db_path) == ":memory:"
            else str(Path(db_path).expanduser())
        )
        if self._db_path != ":memory:":
            from openjarvis.security.file_utils import secure_create

            secure_create(Path(self._db_path))
        self._verification_key = _load_or_create_verification_key(self._db_path)
        # The AgenticRunner dispatches agent work to a ThreadPoolExecutor
        # (for Playwright compat), so trace writes may originate from a
        # different thread than the one that opened the connection.
        # check_same_thread=False permits that use, but WAL does not serialize
        # operations on one connection, so use a lock too.
        self._db_lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        # The schema declares trace_steps.trace_id -> traces.trace_id, but
        # SQLite only enforces it when this per-connection pragma is on. Without
        # it a step could be written for a trace that does not exist. Set before
        # any statement runs: the pragma is a no-op inside a transaction.
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute(_CREATE_TRACES)
        self._conn.execute(_CREATE_STEPS)
        self._conn.execute(_CREATE_FTS)
        self._conn.execute(_FTS_SYNC_INSERT)
        # Databases created before the delete/update triggers existed carry an
        # index with entries for rows that may already be gone. Detect that
        # case once — by the absence of the delete trigger — and rebuild, so a
        # stale index does not outlive the fix.
        needs_fts_rebuild = (
            self._conn.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='trigger' AND name='traces_fts_ad'"
            ).fetchone()
            is None
        )
        self._conn.execute(_FTS_SYNC_DELETE)
        self._conn.execute(_FTS_SYNC_UPDATE)
        # Migrate: add messages column if missing (pre-existing databases)
        try:
            self._conn.execute(
                "ALTER TABLE traces ADD COLUMN messages TEXT NOT NULL DEFAULT '[]'"
            )
        except sqlite3.OperationalError:
            pass  # Column already exists
        if needs_fts_rebuild:
            self._conn.execute("INSERT INTO traces_fts(traces_fts) VALUES('rebuild')")
        self._sanitize_persisted_tool_traces()
        self._conn.commit()

    @_db_locked
    def save(self, trace: Trace) -> None:
        """Persist a complete trace with all its steps.

        ``trace_id`` is a primary key: saving a second, different trace under
        an existing id raises ``sqlite3.IntegrityError`` (the external-corpus
        adapter relies on this to surface duplicate record ids). The server
        avoids re-saving the same trace by keeping the ``TraceCollector`` the
        single writer — see ``server/app.py`` — rather than swallowing
        collisions here.

        The write is atomic: every row (trace header and all steps) lands in
        one transaction, and any failure rolls the whole thing back. Without
        that, a step that cannot be serialised left the header and the steps
        before it committed, producing a trace that claims to be complete but
        is missing data — and leaving the connection mid-transaction.
        """
        _sanitize_trace_for_tool_privacy(trace)
        try:
            self._insert_trace_rows(trace)
        except BaseException:
            self._conn.rollback()
            raise
        self._conn.commit()

    def _insert_trace_rows(self, trace: Trace) -> None:
        """Write the header and every step; the caller owns the transaction."""
        self._conn.execute(
            _INSERT_TRACE,
            (
                trace.trace_id,
                trace.query,
                trace.agent,
                trace.model,
                trace.engine,
                trace.result,
                trace.outcome,
                trace.feedback,
                trace.started_at,
                trace.ended_at,
                trace.total_tokens,
                trace.total_latency_seconds,
                json.dumps(trace.metadata, default=_json_default),
                json.dumps(trace.messages, default=_json_default),
            ),
        )
        for idx, step in enumerate(trace.steps):
            step_metadata = (
                dict(step.metadata) if isinstance(step.metadata, dict) else {}
            )
            if step.step_type == StepType.TOOL_CALL:
                tool_input = step.input if isinstance(step.input, dict) else {}
                tool_output = step.output if isinstance(step.output, dict) else {}
                step_metadata["verification"] = _verification_metadata_for_storage(
                    step_metadata.get("verification"),
                    tool_output.get("success"),
                    key=self._verification_key,
                    trace_id=trace.trace_id,
                    step_index=idx,
                    tool_name=tool_input.get("tool", ""),
                )
            self._conn.execute(
                _INSERT_STEP,
                (
                    trace.trace_id,
                    idx,
                    step.step_type.value
                    if isinstance(step.step_type, StepType)
                    else step.step_type,
                    step.timestamp,
                    step.duration_seconds,
                    json.dumps(step.input, default=_json_default),
                    json.dumps(step.output, default=_json_default),
                    json.dumps(step_metadata, default=_json_default),
                ),
            )


    @_db_locked
    def get(self, trace_id: str) -> Optional[Trace]:
        """Retrieve a trace by id, or ``None`` if not found."""
        row = self._conn.execute(
            "SELECT * FROM traces WHERE trace_id = ?", (trace_id,)
        ).fetchone()
        if row is None:
            return None
        return self._row_to_trace(row)

    @_db_locked
    def list_traces(
        self,
        *,
        agent: Optional[str] = None,
        model: Optional[str] = None,
        outcome: Optional[str] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        limit: int = 100,
    ) -> List[Trace]:
        """Query traces with optional filters."""
        clauses: List[str] = []
        params: List[Any] = []
        if agent is not None:
            clauses.append("agent = ?")
            params.append(agent)
        if model is not None:
            clauses.append("model = ?")
            params.append(model)
        if outcome is not None:
            clauses.append("outcome = ?")
            params.append(outcome)
        if since is not None:
            clauses.append("started_at >= ?")
            params.append(since)
        if until is not None:
            clauses.append("started_at <= ?")
            params.append(until)
        where = " AND ".join(clauses) if clauses else "1=1"
        sql = f"SELECT * FROM traces WHERE {where} ORDER BY started_at DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_trace(r) for r in rows]

    @_db_locked
    def count(self) -> int:
        """Return the total number of stored traces."""
        row = self._conn.execute("SELECT COUNT(*) FROM traces").fetchone()
        return row[0] if row else 0

    @_db_locked
    def search(
        self,
        query: str,
        *,
        agent: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Full-text search across traces. Optionally filter by agent.

        Parameters
        ----------
        query: Plain-text search query (FTS5 punctuation is handled internally).
        agent: Restrict results to traces recorded by this agent.
        limit: Maximum number of results to return.
        """
        terms = re.findall(r"\w+", query)
        if not terms:
            return []
        fts_query = " OR ".join(f'"{term}"' for term in terms)

        sql = (
            "SELECT t.trace_id, t.query, t.result, t.agent, t.model, t.outcome,"
            " t.started_at "
            "FROM traces_fts f JOIN traces t ON f.rowid = t.rowid "
            "WHERE traces_fts MATCH ?"
        )
        params: list[Any] = [fts_query]
        if agent:
            sql += " AND t.agent = ?"
            params.append(agent)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [
            {
                "trace_id": r[0],
                "query": r[1],
                "result": r[2],
                "agent": r[3],
                "model": r[4],
                "outcome": r[5],
                "started_at": r[6],
            }
            for r in rows
        ]

    def subscribe_to_bus(self, bus: EventBus) -> None:
        """Subscribe to ``TRACE_COMPLETE`` events on *bus*."""
        bus.subscribe(EventType.TRACE_COMPLETE, self._on_event)

    def _on_event(self, event: Event) -> None:
        trace = event.data.get("trace")
        if isinstance(trace, Trace):
            self.save(trace)

    @_db_locked
    def update_feedback(self, trace_id: str, score: float) -> bool:
        """Update the feedback score for a trace.

        Returns True if the trace was found and updated, False otherwise.
        """
        cursor = self._conn.execute(
            "UPDATE traces SET feedback = ? WHERE trace_id = ?",
            (score, trace_id),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    @_db_locked
    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    # -- internal helpers ------------------------------------------------------

    @_db_locked
    def _row_to_trace(self, row: tuple) -> Trace:
        """Convert a traces table row + its steps into a Trace object."""
        trace_id = row[1]
        step_rows = self._conn.execute(
            "SELECT * FROM trace_steps WHERE trace_id = ? ORDER BY step_index",
            (trace_id,),
        ).fetchall()
        steps = []
        for sr in step_rows:
            try:
                step_type = StepType(sr[3])
            except (TypeError, ValueError):
                continue
            step_input = _json_or_default(sr[6], {})
            output = _json_or_default(sr[7], {})
            metadata = _json_or_default(sr[8], {})
            if not isinstance(step_input, dict):
                step_input = {}
            if not isinstance(output, dict):
                output = {}
            if not isinstance(metadata, dict):
                metadata = {}
            if step_type == StepType.TOOL_CALL:
                verification = metadata.get("verification")
                execution_success = output.get("success")
                tool_name = step_input.get("tool", "")
                trusted_provenance = _has_valid_verification_signature(
                    self._verification_key,
                    verification,
                    trace_id=trace_id,
                    step_index=sr[2],
                    tool_name=tool_name,
                    execution_success=execution_success,
                )
                metadata["verification"] = _safe_verification_metadata(
                    verification,
                    execution_success,
                    trusted_provenance=trusted_provenance,
                    persisted_record=True,
                )
                # Rebuild tool metadata from the allowlist so stored rows
                # cannot reintroduce payload keys left over from older
                # databases, while skill attribution survives the round trip.
                metadata = {
                    "verification": metadata["verification"],
                    **_safe_skill_metadata(metadata),
                }
            steps.append(
                TraceStep(
                    step_type=step_type,
                    timestamp=sr[4],
                    duration_seconds=sr[5],
                    input=step_input,
                    output=output,
                    metadata=metadata,
                )
            )
        # messages column (index 14) was added after metadata; handle
        # databases created before the column existed.
        messages_raw = row[14] if len(row) > 14 else "[]"
        metadata = _json_or_default(row[13], {})
        messages = _json_or_default(messages_raw, [])
        if not isinstance(metadata, dict):
            metadata = {}
        if not isinstance(messages, list):
            messages = []
        trace = Trace(
            trace_id=trace_id,
            query=row[2],
            agent=row[3],
            model=row[4],
            engine=row[5],
            result=row[6],
            outcome=row[7],
            feedback=row[8],
            started_at=row[9],
            ended_at=row[10],
            total_tokens=row[11],
            total_latency_seconds=row[12],
            metadata=metadata,
            messages=messages,
            steps=steps,
        )
        _sanitize_trace_for_tool_privacy(trace)
        return trace

    def _sanitize_persisted_tool_traces(self) -> None:
        """Scrub legacy tool payloads while retaining their trace records."""
        def malformed_or_contains_payload(raw_data: Any) -> bool:
            data = _json_or_default(raw_data, None)
            return not isinstance(data, dict) or any(
                key in data
                for key in (
                    "arguments",
                    "tool_calls",
                    "tool_results",
                    "content_blocks",
                    "tool_result",
                    "function_call",
                )
            )

        def tool_step_has_payload(
            raw_input: Any,
            raw_output: Any,
            raw_metadata: Any,
        ) -> bool:
            step_input = _json_or_default(raw_input, None)
            step_output = _json_or_default(raw_output, None)
            metadata = _json_or_default(raw_metadata, None)
            if (
                not isinstance(step_input, dict)
                or not isinstance(step_output, dict)
                or not isinstance(metadata, dict)
                or not set(step_input).issubset({"tool"})
                or not set(step_output).issubset({"success"})
                or not set(metadata).issubset({"verification"})
                or type(step_input.get("tool")) is not str
                or type(step_output.get("success")) is not bool
            ):
                return True

            verification = metadata.get("verification")
            if verification is None:
                return False
            if (
                not isinstance(verification, dict)
                or not set(verification).issubset(
                    {
                        "status",
                        "verifier",
                        "evidence",
                        _VERIFICATION_PROVENANCE_KEY,
                    }
                )
            ):
                return True
            status = verification.get(
                "status",
                VerificationStatus.NOT_VERIFIED.value,
            )
            verifier = verification.get("verifier", "")
            provenance = verification.get(_VERIFICATION_PROVENANCE_KEY)
            if (
                type(status) is not str
                or status
                not in {
                    VerificationStatus.NOT_VERIFIED.value,
                    VerificationStatus.VERIFIED.value,
                    VerificationStatus.VERIFICATION_FAILED.value,
                }
                or type(verifier) is not str
                or verifier not in {"", "file_write.read_back"}
                or (
                    provenance is not None
                    and (
                        type(provenance) is not str
                        or re.fullmatch(r"[0-9a-f]{64}", provenance) is None
                    )
                )
            ):
                return True
            evidence = verification.get("evidence", {})
            return not (
                isinstance(evidence, dict)
                and all(
                    type(key) is str
                    and key in {"completed", "content_read_back_matched"}
                    and type(value) is bool
                    for key, value in evidence.items()
                )
            )

        rows = self._conn.execute("SELECT * FROM traces").fetchall()
        for row in rows:
            trace_id = row[1]
            step_rows = self._conn.execute(
                "SELECT step_type, input, output, metadata "
                "FROM trace_steps WHERE trace_id = ?",
                (trace_id,),
            ).fetchall()
            messages = _json_or_default(row[14] if len(row) > 14 else "[]", [])
            has_tool_payload = any(
                (
                    tool_step_has_payload(step_input, output, metadata)
                    if step_type == StepType.TOOL_CALL.value
                    else malformed_or_contains_payload(
                        step_input,
                    )
                    or malformed_or_contains_payload(output)
                )
                for step_type, step_input, output, metadata in step_rows
            ) or (
                not isinstance(messages, list)
                or any(
                    isinstance(message, dict)
                    and (
                        message.get("role") == "tool"
                        or any(
                            key in message
                            for key in (
                                "tool_calls",
                                "function_call",
                                "tool_call_id",
                            )
                        )
                    )
                    for message in messages
                )
            )
            if not has_tool_payload:
                continue

            trace = self._row_to_trace(row)
            self._conn.execute(
                "UPDATE traces SET query = ?, result = ?, metadata = ?, messages = ? "
                "WHERE trace_id = ?",
                (
                    trace.query,
                    trace.result,
                    json.dumps(trace.metadata),
                    json.dumps(trace.messages),
                    trace.trace_id,
                ),
            )
            self._conn.execute(
                "DELETE FROM trace_steps WHERE trace_id = ?",
                (trace.trace_id,),
            )
            for idx, step in enumerate(trace.steps):
                step_metadata = (
                    dict(step.metadata) if isinstance(step.metadata, dict) else {}
                )
                if step.step_type == StepType.TOOL_CALL:
                    tool_input = step.input if isinstance(step.input, dict) else {}
                    tool_output = step.output if isinstance(step.output, dict) else {}
                    step_metadata["verification"] = (
                        _verification_metadata_for_storage(
                            step_metadata.get("verification"),
                            tool_output.get("success"),
                            key=self._verification_key,
                            trace_id=trace.trace_id,
                            step_index=idx,
                            tool_name=tool_input.get("tool", ""),
                        )
                    )
                self._conn.execute(
                    _INSERT_STEP,
                    (
                        trace.trace_id,
                        idx,
                        step.step_type.value,
                        step.timestamp,
                        step.duration_seconds,
                        json.dumps(step.input),
                        json.dumps(step.output),
                        json.dumps(step_metadata),
                    ),
                )

    @_db_locked
    def _fetchall(self, sql: str = "SELECT * FROM traces") -> list:
        return self._conn.execute(sql).fetchall()


__all__ = ["TraceStore"]
