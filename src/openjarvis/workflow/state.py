"""Durable workflow execution state and cross-process run claims.

Workflow definitions and execution receipts answer different questions. This
store records the former's run lifecycle and step checkpoints so the engine can
resume deterministic work and refuse to replay an action with an uncertain
outcome. The database is local, owner-only, transactional SQLite.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from openjarvis.core.paths import get_config_dir
from openjarvis.security.file_utils import secure_create, secure_mkdir

if sys.platform != "win32":
    import fcntl

RUN_PENDING = "PENDING"
RUN_RUNNING = "RUNNING"
RUN_SUCCEEDED = "SUCCEEDED"
RUN_FAILED = "FAILED"
RUN_BLOCKED = "BLOCKED"
RUN_INTERRUPTED = "INTERRUPTED"
RUN_NEEDS_REVIEW = "NEEDS_REVIEW"
RUN_CANCELLED = "CANCELLED"

STEP_PENDING = "PENDING"
STEP_RUNNING = "RUNNING"
STEP_SUCCEEDED = "SUCCEEDED"
STEP_FAILED = "FAILED"
STEP_BLOCKED = "BLOCKED"
STEP_VERIFYING = "VERIFYING"
STEP_VERIFICATION_FAILED = "VERIFICATION_FAILED"
STEP_INTERRUPTED = "INTERRUPTED"
STEP_NEEDS_REVIEW = "NEEDS_REVIEW"
STEP_CANCELLED = "CANCELLED"

RUN_STATUSES = frozenset(
    {
        RUN_PENDING,
        RUN_RUNNING,
        RUN_SUCCEEDED,
        RUN_FAILED,
        RUN_BLOCKED,
        RUN_INTERRUPTED,
        RUN_NEEDS_REVIEW,
        RUN_CANCELLED,
    }
)
STEP_STATUSES = frozenset(
    {
        STEP_PENDING,
        STEP_RUNNING,
        STEP_SUCCEEDED,
        STEP_FAILED,
        STEP_BLOCKED,
        STEP_VERIFYING,
        STEP_VERIFICATION_FAILED,
        STEP_INTERRUPTED,
        STEP_NEEDS_REVIEW,
        STEP_CANCELLED,
    }
)

_RUN_TRANSITIONS = {
    RUN_PENDING: {RUN_RUNNING, RUN_FAILED, RUN_CANCELLED},
    RUN_RUNNING: {
        RUN_SUCCEEDED,
        RUN_FAILED,
        RUN_BLOCKED,
        RUN_INTERRUPTED,
        RUN_NEEDS_REVIEW,
        RUN_CANCELLED,
    },
    RUN_INTERRUPTED: {
        RUN_RUNNING,
        RUN_NEEDS_REVIEW,
        RUN_FAILED,
        RUN_CANCELLED,
    },
    RUN_FAILED: {RUN_RUNNING, RUN_NEEDS_REVIEW, RUN_CANCELLED},
    RUN_NEEDS_REVIEW: {RUN_RUNNING, RUN_FAILED, RUN_CANCELLED},
    RUN_SUCCEEDED: set(),
    RUN_BLOCKED: {RUN_RUNNING, RUN_NEEDS_REVIEW, RUN_CANCELLED},
    RUN_CANCELLED: set(),
}
_STEP_TRANSITIONS = {
    STEP_PENDING: {STEP_RUNNING, STEP_BLOCKED, STEP_CANCELLED},
    STEP_RUNNING: {
        STEP_VERIFYING,
        STEP_FAILED,
        STEP_BLOCKED,
        STEP_INTERRUPTED,
        STEP_NEEDS_REVIEW,
        STEP_CANCELLED,
    },
    STEP_VERIFYING: {
        STEP_SUCCEEDED,
        STEP_FAILED,
        STEP_VERIFICATION_FAILED,
        STEP_NEEDS_REVIEW,
        STEP_INTERRUPTED,
        STEP_CANCELLED,
    },
    STEP_FAILED: {STEP_RUNNING, STEP_NEEDS_REVIEW, STEP_CANCELLED},
    STEP_INTERRUPTED: {STEP_RUNNING, STEP_NEEDS_REVIEW, STEP_CANCELLED},
    STEP_NEEDS_REVIEW: {STEP_RUNNING, STEP_PENDING, STEP_CANCELLED},
    STEP_SUCCEEDED: set(),
    STEP_BLOCKED: {STEP_PENDING, STEP_CANCELLED},
    STEP_VERIFICATION_FAILED: {STEP_NEEDS_REVIEW, STEP_CANCELLED},
    STEP_CANCELLED: set(),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id TEXT PRIMARY KEY,
    workflow_name TEXT NOT NULL,
    definition_hash TEXT NOT NULL,
    definition_json TEXT NOT NULL,
    initial_input TEXT NOT NULL,
    context_json TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    recovery_count INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_updated
    ON workflow_runs(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_status
    ON workflow_runs(status, updated_at DESC);
CREATE TABLE IF NOT EXISTS workflow_steps (
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    node_type TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    started_at REAL,
    completed_at REAL,
    duration_seconds REAL NOT NULL DEFAULT 0,
    input_text TEXT NOT NULL DEFAULT '',
    output_text TEXT NOT NULL DEFAULT '',
    raw_output TEXT NOT NULL DEFAULT '',
    tainted INTEGER NOT NULL DEFAULT 0,
    result_success INTEGER,
    verification_status TEXT NOT NULL DEFAULT 'not_verified',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    tool_results_json TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT '',
    recovery_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(run_id, node_id),
    FOREIGN KEY(run_id) REFERENCES workflow_runs(run_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_workflow_steps_status
    ON workflow_steps(run_id, status, ordinal);
CREATE TABLE IF NOT EXISTS workflow_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL DEFAULT '',
    from_status TEXT NOT NULL DEFAULT '',
    to_status TEXT NOT NULL,
    event TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    FOREIGN KEY(run_id) REFERENCES workflow_runs(run_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_workflow_events_run
    ON workflow_events(run_id, event_id);
"""


class WorkflowStateError(RuntimeError):
    """Base error for durable workflow state operations."""


class WorkflowStateCorruptError(WorkflowStateError):
    """The state database is corrupt or has an unsupported schema."""


class WorkflowRunBusyError(WorkflowStateError):
    """Another process currently owns this workflow run."""


class WorkflowTransitionError(WorkflowStateError):
    """A requested state transition is not permitted."""


class WorkflowDefinitionChangedError(WorkflowStateError):
    """The saved run belongs to a different workflow definition."""


class WorkflowResumeBlockedError(WorkflowStateError):
    """The run has uncertain action outcomes that need explicit review."""


def canonical_json(value: Any) -> str:
    try:
        result = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise WorkflowStateError(f"Workflow state is not JSON-safe: {exc}") from exc
    if len(result.encode("utf-8")) > 2_000_000:
        raise WorkflowStateError("Workflow state payload exceeds the 2 MB limit")
    return result


def definition_payload(graph: Any) -> dict[str, Any]:
    """Return a deterministic, JSON-safe representation of the DAG."""
    return {
        "name": graph.name,
        "nodes": [
            {
                "id": node.id,
                "type": node.node_type.value,
                "agent": node.agent,
                "tools": list(node.tools),
                "config": node.config,
                "condition_expr": node.condition_expr,
                "max_iterations": node.max_iterations,
                "transform_expr": node.transform_expr,
            }
            for node in sorted(graph.nodes, key=lambda item: item.id)
        ],
        "edges": [
            {"source": edge.source, "target": edge.target, "condition": edge.condition}
            for edge in sorted(
                graph.edges,
                key=lambda item: (item.source, item.target, item.condition),
            )
        ],
    }


def definition_fingerprint(graph: Any) -> tuple[str, str]:
    payload = canonical_json(definition_payload(graph))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest(), payload


class WorkflowRunStore:
    """SQLite state store for workflow runs and per-step checkpoints."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or (get_config_dir() / "workflow_runs.db")).expanduser()
        secure_mkdir(self.path.parent)
        existed = self.path.exists()
        secure_create(self.path)
        try:
            with self._connection() as conn:
                integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise WorkflowStateCorruptError(
                        f"Workflow state database integrity check failed: {integrity}"
                    )
                version = int(conn.execute("PRAGMA user_version").fetchone()[0])
                if version not in (0, 1):
                    raise WorkflowStateCorruptError(
                        f"Unsupported workflow state schema version: {version}"
                    )
                conn.executescript(_SCHEMA)
                conn.execute("PRAGMA user_version=1")
                conn.commit()
        except sqlite3.DatabaseError as exc:
            label = "existing" if existed else "new"
            raise WorkflowStateCorruptError(
                f"Could not open {label} workflow state database {self.path}: {exc}"
            ) from exc

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            return conn
        except BaseException:
            conn.close()
            raise

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def execution_lock(self, run_id: str) -> Iterator[None]:
        """Acquire a non-blocking OS lock held for the complete run/resume."""
        lock_dir = self.path.with_suffix(self.path.suffix + ".locks")
        secure_mkdir(lock_dir)
        lock_path = lock_dir / f"{_safe_lock_name(run_id)}.lock"
        handle = open(lock_path, "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    if (
                        exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}
                        or getattr(exc, "winerror", None) == 33
                    ):
                        raise WorkflowRunBusyError(
                            f"Workflow run {run_id} is active in another process"
                        ) from exc
                    raise
            else:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise WorkflowRunBusyError(
                        f"Workflow run {run_id} is active in another process"
                    ) from exc
            yield
        finally:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            handle.close()

    def create_run(
        self,
        *,
        run_id: str,
        graph: Any,
        initial_input: str,
        context: dict[str, Any],
        project: str,
    ) -> dict[str, Any]:
        definition_hash, definition = definition_fingerprint(graph)
        context_json = canonical_json(context)
        now = time.time()
        try:
            with self._transaction() as conn:
                conn.execute(
                    """INSERT INTO workflow_runs
                       (run_id, workflow_name, definition_hash, definition_json,
                        initial_input, context_json, project, status, created_at,
                        updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run_id,
                        graph.name,
                        definition_hash,
                        definition,
                        initial_input,
                        context_json,
                        project,
                        RUN_PENDING,
                        now,
                        now,
                    ),
                )
                for ordinal, node_id in enumerate(graph.topological_sort()):
                    node = graph.get_node(node_id)
                    conn.execute(
                        """INSERT INTO workflow_steps
                           (run_id,node_id,ordinal,node_type,status)
                           VALUES(?,?,?,?,?)""",
                        (run_id, node_id, ordinal, node.node_type.value, STEP_PENDING),
                    )
                self._event(conn, run_id, "", "", RUN_PENDING, "run_created", {})
        except sqlite3.IntegrityError as exc:
            # A second ``run(task_id=...)`` claim (or a concurrent process
            # racing the same id) hits the primary key. Report the run-store
            # conflict instead of leaking a raw sqlite3 error, and never start
            # a duplicate execution.
            if "workflow_runs" not in str(exc):
                raise
            existing = self.get_run(run_id)
            if existing and existing["status"] in {RUN_PENDING, RUN_RUNNING}:
                raise WorkflowRunBusyError(
                    f"Workflow run {run_id} is already active "
                    f"(status={existing['status']}); resume or inspect it instead "
                    "of starting a duplicate run"
                ) from exc
            status = existing["status"] if existing else "unknown"
            raise WorkflowStateError(
                f"Workflow run {run_id} already exists (status={status}); "
                "inspect or resume it instead of starting a duplicate run"
            ) from exc
        run = self.get_run(run_id)
        if run is None:  # pragma: no cover - transaction guarantees the row
            raise WorkflowStateError("Workflow run was not persisted")
        return run

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id=?", (run_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_runs(self, *, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        with self._connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM workflow_runs WHERE status=? "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM workflow_runs ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(row) for row in rows]

    def is_cancelled(self, run_id: str) -> bool:
        """Whether the run is in the terminal CANCELLED state."""
        run = self.get_run(run_id)
        return bool(run and run["status"] == RUN_CANCELLED)

    def cancel_run(self, run_id: str, *, reason: str = "Cancelled by user") -> dict[str, Any]:
        """Cancel a run and prevent any further execution or resume.

        Cancellation is persisted in SQLite, so a separate CLI/process can stop
        a run owned by another process. Running/VERIFYING steps are only marked
        cancelled when no execution lock is held: an active process records the
        real outcome of its in-flight step, then observes CANCELLED before
        starting anything else. Repeated cancellation is idempotent.
        """
        existing = self.get_run(run_id)
        if existing is None:
            raise WorkflowStateError(f"Workflow run not found: {run_id}")
        if existing["status"] == RUN_CANCELLED:
            return existing
        if existing["status"] == RUN_SUCCEEDED:
            raise WorkflowTransitionError(
                f"Workflow run {run_id} already succeeded and cannot be cancelled"
            )
        active = False
        try:
            with self.execution_lock(run_id):
                pass
        except WorkflowRunBusyError:
            active = True
        clean_reason = (str(reason or "").strip() or "Cancelled by user")[:2000]
        cancellable = {
            STEP_PENDING,
            STEP_BLOCKED,
            STEP_FAILED,
            STEP_VERIFICATION_FAILED,
            STEP_INTERRUPTED,
            STEP_NEEDS_REVIEW,
        }
        if not active:
            cancellable.update({STEP_RUNNING, STEP_VERIFYING})
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT status FROM workflow_runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise WorkflowStateError(f"Workflow run not found: {run_id}")
            old = row["status"]
            if old == RUN_CANCELLED:
                pass
            else:
                if old == RUN_SUCCEEDED or RUN_CANCELLED not in _RUN_TRANSITIONS.get(
                    old, set()
                ):
                    raise WorkflowTransitionError(
                        f"Run {run_id} cannot be cancelled from status {old}"
                    )
                now = time.time()
                conn.execute(
                    "UPDATE workflow_runs SET status=?,error=?,updated_at=? "
                    "WHERE run_id=?",
                    (RUN_CANCELLED, clean_reason, now, run_id),
                )
                self._event(
                    conn,
                    run_id,
                    "",
                    old,
                    RUN_CANCELLED,
                    "run_cancelled",
                    {"reason": clean_reason, "active_process": active},
                )
                step_rows = conn.execute(
                    "SELECT node_id,status FROM workflow_steps WHERE run_id=?",
                    (run_id,),
                ).fetchall()
                for step_row in step_rows:
                    step_old = step_row["status"]
                    if step_old not in cancellable:
                        continue
                    conn.execute(
                        "UPDATE workflow_steps SET status=?,error=?,completed_at=? "
                        "WHERE run_id=? AND node_id=?",
                        (
                            STEP_CANCELLED,
                            clean_reason[:2000],
                            now,
                            run_id,
                            step_row["node_id"],
                        ),
                    )
                    self._event(
                        conn,
                        run_id,
                        step_row["node_id"],
                        step_old,
                        STEP_CANCELLED,
                        "step_cancelled",
                        {"reason": clean_reason},
                    )
        run = self.get_run(run_id)
        if run is None:  # pragma: no cover - transaction guarantees the row
            raise WorkflowStateError("Workflow run was not persisted")
        return run

    def get_steps(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM workflow_steps WHERE run_id=? ORDER BY ordinal",
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def verify_definition(self, run_id: str, graph: Any) -> dict[str, Any]:
        run = self.get_run(run_id)
        if run is None:
            raise WorkflowStateError(f"Workflow run not found: {run_id}")
        fingerprint, _ = definition_fingerprint(graph)
        if fingerprint != run["definition_hash"]:
            raise WorkflowDefinitionChangedError(
                "Workflow definition changed since this run was created; "
                "resume is blocked to prevent executing a different plan."
            )
        return run

    def get_events(self, run_id: str, *, limit: int = 500) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM workflow_events WHERE run_id=? "
                "ORDER BY event_id LIMIT ?",
                (run_id, max(1, min(int(limit), 2000))),
            ).fetchall()
        return [dict(row) for row in rows]

    def transition_run(
        self, run_id: str, status: str, *, error: str = "", event: str = "status"
    ) -> None:
        if status not in RUN_STATUSES:
            raise WorkflowTransitionError(f"Unknown workflow run status: {status}")
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT status FROM workflow_runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise WorkflowStateError(f"Workflow run not found: {run_id}")
            old = row["status"]
            if status != old and status not in _RUN_TRANSITIONS.get(old, set()):
                raise WorkflowTransitionError(
                    f"Invalid run transition {old} -> {status} for {run_id}"
                )
            conn.execute(
                "UPDATE workflow_runs SET status=?,error=?,updated_at=?, "
                "recovery_count=recovery_count+? WHERE run_id=?",
                (status, error[:2000], time.time(), int(event == "recovered"), run_id),
            )
            self._event(conn, run_id, "", old, status, event, {"error": error[:500]})

    def start_attempt(self, run_id: str, node_id: str, *, input_text: str) -> int:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT status,attempts FROM workflow_steps "
                "WHERE run_id=? AND node_id=?",
                (run_id, node_id),
            ).fetchone()
            if row is None:
                raise WorkflowStateError(f"Unknown step {node_id!r} in run {run_id}")
            old = row["status"]
            if old != STEP_RUNNING and STEP_RUNNING not in _STEP_TRANSITIONS.get(
                old, set()
            ):
                raise WorkflowTransitionError(
                    f"Invalid step transition {old} -> {STEP_RUNNING} for {node_id}"
                )
            attempts = int(row["attempts"]) + 1
            now = time.time()
            conn.execute(
                """UPDATE workflow_steps SET status=?,attempts=?,started_at=?,
                   input_text=?,completed_at=NULL,error=''
                   WHERE run_id=? AND node_id=?""",
                (STEP_RUNNING, attempts, now, input_text[:2_000_000], run_id, node_id),
            )
            conn.execute(
                "UPDATE workflow_runs SET updated_at=? WHERE run_id=?", (now, run_id)
            )
            self._event(
                conn,
                run_id,
                node_id,
                old,
                STEP_RUNNING,
                "attempt_started",
                {"attempt": attempts},
            )
        return attempts

    def persist_step_result(
        self,
        run_id: str,
        node_id: str,
        *,
        status: str,
        success: bool,
        output: str,
        raw_output: str,
        tainted: bool,
        duration_seconds: float,
        verification_status: str,
        metadata: dict[str, Any],
        tool_results: list[dict[str, Any]],
        error: str,
    ) -> None:
        if status not in {STEP_SUCCEEDED, STEP_FAILED, STEP_VERIFICATION_FAILED}:
            raise WorkflowTransitionError(f"Invalid completed step status: {status}")
        values = (
            int(bool(success)),
            output[:2_000_000],
            raw_output[:2_000_000],
            max(0.0, float(duration_seconds)),
            verification_status[:80],
            canonical_json(metadata),
            canonical_json(tool_results),
            error[:2000],
        )
        # Persist the returned action result before marking it final. If the
        # process stops in this small interval, recovery can finalize it without
        # invoking the action a second time.
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT status FROM workflow_steps WHERE run_id=? AND node_id=?",
                (run_id, node_id),
            ).fetchone()
            if row is None:
                raise WorkflowStateError(f"Unknown workflow step: {node_id}")
            old = row["status"]
            if old != STEP_VERIFYING and STEP_VERIFYING not in _STEP_TRANSITIONS.get(
                old, set()
            ):
                raise WorkflowTransitionError(
                    f"Invalid step transition {old} -> {STEP_VERIFYING} for {node_id}"
                )
            conn.execute(
                """UPDATE workflow_steps SET status=?,result_success=?,output_text=?,
                   raw_output=?,tainted=?,duration_seconds=?,verification_status=?,metadata_json=?,
                   tool_results_json=?,error=? WHERE run_id=? AND node_id=?""",
                (
                    STEP_VERIFYING,
                    *values[:3],
                    int(bool(tainted)),
                    *values[3:],
                    run_id,
                    node_id,
                ),
            )
            now = time.time()
            conn.execute(
                "UPDATE workflow_runs SET updated_at=? WHERE run_id=?", (now, run_id)
            )
            self._event(
                conn,
                run_id,
                node_id,
                old,
                STEP_VERIFYING,
                "result_recorded",
                {"success": success},
            )
        self.transition_step(
            run_id,
            node_id,
            status,
            error=error,
            event="verification_complete",
        )

    def transition_step(
        self,
        run_id: str,
        node_id: str,
        status: str,
        *,
        error: str = "",
        output: str | None = None,
        event: str = "status",
    ) -> None:
        if status not in STEP_STATUSES:
            raise WorkflowTransitionError(f"Unknown workflow step status: {status}")
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT status FROM workflow_steps WHERE run_id=? AND node_id=?",
                (run_id, node_id),
            ).fetchone()
            if row is None:
                raise WorkflowStateError(f"Unknown workflow step: {node_id}")
            old = row["status"]
            if status != old and status not in _STEP_TRANSITIONS.get(old, set()):
                raise WorkflowTransitionError(
                    f"Invalid step transition {old} -> {status} for {node_id}"
                )
            now = time.time()
            completed = (
                now
                if status
                in {
                    STEP_SUCCEEDED,
                    STEP_FAILED,
                    STEP_BLOCKED,
                    STEP_VERIFICATION_FAILED,
                    STEP_INTERRUPTED,
                    STEP_NEEDS_REVIEW,
                }
                else None
            )
            conn.execute(
                "UPDATE workflow_steps SET status=?,error=?,completed_at=?, "
                "output_text=COALESCE(?,output_text),"
                "raw_output=COALESCE(?,raw_output), "
                "recovery_count=recovery_count+? WHERE run_id=? AND node_id=?",
                (
                    status,
                    error[:2000],
                    completed,
                    output[:2_000_000] if output is not None else None,
                    output[:2_000_000] if output is not None else None,
                    int(event == "recovered"),
                    run_id,
                    node_id,
                ),
            )
            conn.execute(
                "UPDATE workflow_runs SET updated_at=? WHERE run_id=?", (now, run_id)
            )
            self._event(
                conn, run_id, node_id, old, status, event, {"error": error[:500]}
            )

    def recover_stale_steps(self, run_id: str) -> tuple[list[str], list[str]]:
        """Reconcile RUNNING steps after the caller holds the run lock.

        Pure condition/transform nodes are safe to retry. Agent, tool and loop
        nodes can have effects and require review after an unknown outcome.
        VERIFYING rows already contain the result and are finalized without
        replaying their work.
        """
        retryable: list[str] = []
        review: list[str] = []
        for step in self.get_steps(run_id):
            if step["status"] == STEP_VERIFYING:
                final = _result_status(step)
                self.transition_step(
                    run_id,
                    step["node_id"],
                    final,
                    event="recovered",
                )
            elif step["status"] == STEP_RUNNING:
                if step["node_type"] in {"condition", "transform"}:
                    self.transition_step(
                        run_id,
                        step["node_id"],
                        STEP_INTERRUPTED,
                        error=(
                            "Process stopped during a deterministic step; "
                            "safe to retry."
                        ),
                        event="recovered",
                    )
                    retryable.append(step["node_id"])
                else:
                    message = (
                        "Execution outcome is unknown after process interruption; "
                        "inspect the effect before explicitly retrying this step."
                    )
                    self.transition_step(
                        run_id,
                        step["node_id"],
                        STEP_NEEDS_REVIEW,
                        error=message,
                        event="recovered",
                    )
                    review.append(step["node_id"])
        return retryable, review

    def approve_retry(self, run_id: str, node_id: str, *, approval: str) -> None:
        if not approval.strip():
            raise WorkflowStateError("An explicit retry approval reason is required")
        row = next((s for s in self.get_steps(run_id) if s["node_id"] == node_id), None)
        if row is None:
            raise WorkflowStateError(f"Unknown workflow step: {node_id}")
        if row["status"] != STEP_NEEDS_REVIEW:
            raise WorkflowStateError(
                f"Step {node_id} does not need review (status={row['status']})"
            )
        with self._transaction() as conn:
            conn.execute(
                "UPDATE workflow_steps SET status=?,error='',started_at=NULL, "
                "completed_at=NULL WHERE run_id=? AND node_id=?",
                (STEP_PENDING, run_id, node_id),
            )
            self._event(
                conn,
                run_id,
                node_id,
                STEP_NEEDS_REVIEW,
                STEP_PENDING,
                "retry_approved",
                {"approval": approval[:1000]},
            )

    def reset_blocked_for_recheck(self, run_id: str) -> None:
        """Make previously blocked nodes pending so dependencies are re-evaluated."""
        for step in self.get_steps(run_id):
            if step["status"] == STEP_BLOCKED:
                self.transition_step(
                    run_id,
                    step["node_id"],
                    STEP_PENDING,
                    event="dependency_recheck",
                )

    def _event(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        node_id: str,
        old: str,
        new: str,
        event: str,
        details: dict[str, Any],
    ) -> None:
        conn.execute(
            """INSERT INTO workflow_events
               (run_id,node_id,from_status,to_status,event,details_json,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (
                run_id,
                node_id,
                old,
                new,
                event,
                canonical_json(details),
                time.time(),
            ),
        )


def _result_status(step: dict[str, Any]) -> str:
    if int(step.get("result_success") or 0) != 1:
        return STEP_FAILED
    if step.get("verification_status") == "verification_failed":
        return STEP_VERIFICATION_FAILED
    return STEP_SUCCEEDED


def _safe_lock_name(value: str) -> str:
    # Task ids are generated UUIDs today but this boundary is public; never let
    # a caller turn a run id into a path traversal.
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


__all__ = [
    "RUN_BLOCKED",
    "RUN_CANCELLED",
    "RUN_FAILED",
    "RUN_INTERRUPTED",
    "RUN_NEEDS_REVIEW",
    "RUN_PENDING",
    "RUN_RUNNING",
    "RUN_SUCCEEDED",
    "STEP_BLOCKED",
    "STEP_CANCELLED",
    "STEP_FAILED",
    "STEP_INTERRUPTED",
    "STEP_NEEDS_REVIEW",
    "STEP_PENDING",
    "STEP_RUNNING",
    "STEP_SUCCEEDED",
    "STEP_VERIFICATION_FAILED",
    "STEP_VERIFYING",
    "WorkflowDefinitionChangedError",
    "WorkflowRunBusyError",
    "WorkflowRunStore",
    "WorkflowResumeBlockedError",
    "WorkflowStateCorruptError",
    "WorkflowStateError",
    "WorkflowTransitionError",
    "definition_fingerprint",
]
