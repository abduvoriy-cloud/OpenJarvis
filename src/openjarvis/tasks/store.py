"""SQLite persistence for verified tasks, actions, events and receipts.

Each method opens a short-lived connection so a CLI cancellation or status
lookup in another process sees the same authoritative state.  State changes
that guard a transition use one ``BEGIN IMMEDIATE`` transaction, which is what
prevents one action or task from being claimed or executed twice.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from openjarvis.tasks.models import (
    ACTION_RUNNABLE_STATES,
    ACTION_TERMINAL_STATES,
    ActionStatus,
    TASK_ACTIVE_STATES,
    TASK_TERMINAL_STATES,
    TaskState,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id            TEXT PRIMARY KEY,
    goal               TEXT NOT NULL,
    project            TEXT NOT NULL DEFAULT '',
    state              TEXT NOT NULL,
    plan_hash          TEXT NOT NULL DEFAULT '',
    plan_json          TEXT NOT NULL DEFAULT '{}',
    summary_json       TEXT NOT NULL DEFAULT '{}',
    cancel_requested   INTEGER NOT NULL DEFAULT 0,
    cancel_reason      TEXT NOT NULL DEFAULT '',
    cancel_requested_at REAL NOT NULL DEFAULT 0,
    runner_pid         INTEGER NOT NULL DEFAULT 0,
    heartbeat_at       REAL NOT NULL DEFAULT 0,
    failure_reason     TEXT NOT NULL DEFAULT '',
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL,
    state_version      INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_tasks_updated ON tasks(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state, updated_at DESC);

CREATE TABLE IF NOT EXISTS task_actions (
    task_id            TEXT NOT NULL,
    action_id          TEXT NOT NULL,
    ordinal            INTEGER NOT NULL,
    tool               TEXT NOT NULL,
    description        TEXT NOT NULL DEFAULT '',
    arguments_json     TEXT NOT NULL DEFAULT '{}',
    depends_on_json    TEXT NOT NULL DEFAULT '[]',
    risk               TEXT NOT NULL DEFAULT 'high',
    risk_reason        TEXT NOT NULL DEFAULT '',
    consequential      INTEGER NOT NULL DEFAULT 1,
    requires_approval  INTEGER NOT NULL DEFAULT 1,
    binding            TEXT NOT NULL DEFAULT '',
    approval_status    TEXT NOT NULL DEFAULT 'not_required',
    approval_id        TEXT NOT NULL DEFAULT '',
    approved_at        REAL NOT NULL DEFAULT 0,
    approved_by        TEXT NOT NULL DEFAULT '',
    approval_reason    TEXT NOT NULL DEFAULT '',
    approval_binding   TEXT NOT NULL DEFAULT '',
    status             TEXT NOT NULL,
    started_at         REAL NOT NULL DEFAULT 0,
    finished_at        REAL NOT NULL DEFAULT 0,
    operation_id       TEXT NOT NULL DEFAULT '',
    verification_status TEXT NOT NULL DEFAULT 'not_verified',
    error              TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (task_id, action_id),
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_actions_status ON task_actions(task_id, status);

CREATE TABLE IF NOT EXISTS task_events (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id            TEXT NOT NULL,
    at                 REAL NOT NULL,
    from_state         TEXT NOT NULL DEFAULT '',
    to_state           TEXT NOT NULL DEFAULT '',
    action_id          TEXT NOT NULL DEFAULT '',
    event              TEXT NOT NULL,
    detail_json        TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_task ON task_events(task_id, id);

CREATE TABLE IF NOT EXISTS task_receipts (
    operation_id       TEXT PRIMARY KEY,
    task_id            TEXT NOT NULL,
    action_id          TEXT NOT NULL,
    tool               TEXT NOT NULL,
    payload_json       TEXT NOT NULL,
    created_at         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_receipts_task ON task_receipts(task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_receipts_action ON task_receipts(task_id, action_id);
"""

SCHEMA_VERSION = 1


class TaskStoreError(RuntimeError):
    """The task database could not be opened or failed its integrity check."""


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _loads(value: Any, fallback: Any) -> Any:
    if not isinstance(value, str) or not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _task_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    task = dict(row)
    task["cancel_requested"] = bool(task.get("cancel_requested"))
    task["plan"] = _loads(task.pop("plan_json", "{}"), {})
    task["summary"] = _loads(task.pop("summary_json", "{}"), {})
    return task


def _action_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    action = dict(row)
    action["arguments"] = _loads(action.pop("arguments_json", "{}"), {})
    action["depends_on"] = _loads(action.pop("depends_on_json", "[]"), [])
    action["consequential"] = bool(action.get("consequential"))
    action["requires_approval"] = bool(action.get("requires_approval"))
    return action


class TaskStore:
    """Durable task state, action approvals and structured receipts."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            from openjarvis.core.paths import get_config_dir

            path = get_config_dir() / "tasks.db"
        self.path = Path(path).expanduser()
        try:
            from openjarvis.security.file_utils import secure_create, secure_mkdir

            secure_mkdir(self.path.parent)
            existed = self.path.exists()
            secure_create(self.path)
        except Exception:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            existed = self.path.exists()
        try:
            with self._connection() as conn:
                integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise TaskStoreError(
                        f"Task database integrity check failed: {integrity}"
                    )
                version = int(conn.execute("PRAGMA user_version").fetchone()[0])
                if version not in (0, SCHEMA_VERSION):
                    raise TaskStoreError(
                        f"Unsupported task database schema version: {version}"
                    )
                conn.executescript(_SCHEMA)
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                conn.commit()
        except sqlite3.DatabaseError as exc:
            label = "existing" if existed else "new"
            raise TaskStoreError(
                f"Could not open {label} task database {self.path}: {exc}"
            ) from exc

    # -- connection helpers ------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15.0, isolation_level=None)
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

    @staticmethod
    def _event(
        conn: sqlite3.Connection,
        task_id: str,
        at: float,
        event: str,
        *,
        from_state: str = "",
        to_state: str = "",
        action_id: str = "",
        detail: Any = None,
    ) -> None:
        conn.execute(
            """INSERT INTO task_events
               (task_id, at, from_state, to_state, action_id, event, detail_json)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                task_id,
                float(at),
                str(from_state or ""),
                str(to_state or ""),
                str(action_id or ""),
                str(event),
                _json(detail if detail is not None else {}),
            ),
        )

    # -- task creation and reads ------------------------------------------
    def create_task(
        self,
        *,
        task_id: str,
        goal: str,
        project: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        stamp = float(now if now is not None else time.time())
        try:
            with self._transaction() as conn:
                conn.execute(
                    """INSERT INTO tasks
                       (task_id, goal, project, state, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        task_id,
                        str(goal),
                        str(project or ""),
                        TaskState.REQUEST_RECEIVED.value,
                        stamp,
                        stamp,
                    ),
                )
                self._event(
                    conn,
                    task_id,
                    stamp,
                    "request_received",
                    to_state=TaskState.REQUEST_RECEIVED.value,
                    detail={"goal": str(goal)[:2000]},
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"task already exists: {task_id}") from exc
        task = self.get_task(task_id)
        if task is None:  # pragma: no cover - transaction guarantees the row
            raise TaskStoreError("task was not persisted")
        return task

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        if not isinstance(task_id, str) or not task_id:
            return None
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
        return _task_row(row)

    def list_tasks(self, *, status: str = "", limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        with self._connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE state=? ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                    (str(status), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tasks ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [task for row in rows if (task := _task_row(row)) is not None]

    def get_actions(self, task_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM task_actions WHERE task_id=? ORDER BY ordinal ASC",
                (task_id,),
            ).fetchall()
        return [action for row in rows if (action := _action_row(row)) is not None]

    def get_action(self, task_id: str, action_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM task_actions WHERE task_id=? AND action_id=?",
                (task_id, action_id),
            ).fetchone()
        return _action_row(row)

    def get_events(self, task_id: str, *, limit: int = 500) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 2000))
        with self._connection() as conn:
            rows = conn.execute(
                """SELECT * FROM task_events WHERE task_id=?
                   ORDER BY id ASC LIMIT ?""",
                (task_id, limit),
            ).fetchall()
        events: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["detail"] = _loads(item.pop("detail_json", "{}"), {})
            events.append(item)
        return events

    def get_receipts(self, task_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """SELECT * FROM task_receipts WHERE task_id=?
                   ORDER BY created_at ASC, rowid ASC""",
                (task_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            payload = _loads(row["payload_json"], None)
            if isinstance(payload, dict):
                out.append(payload)
        return out

    def get_receipt_by_operation(self, operation_id: str) -> dict[str, Any] | None:
        if not isinstance(operation_id, str) or not operation_id:
            return None
        with self._connection() as conn:
            row = conn.execute(
                "SELECT payload_json FROM task_receipts WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
        payload = _loads(row["payload_json"], None) if row is not None else None
        return payload if isinstance(payload, dict) else None

    def get_receipt_for_action(self, task_id: str, action_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                """SELECT payload_json FROM task_receipts
                   WHERE task_id=? AND action_id=?
                   ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                (task_id, action_id),
            ).fetchone()
        payload = _loads(row["payload_json"], None) if row is not None else None
        return payload if isinstance(payload, dict) else None

    # -- planning and state transitions -----------------------------------
    def transition(
        self,
        task_id: str,
        *,
        from_state: TaskState | str | None,
        to_state: TaskState | str,
        event: str,
        detail: Any = None,
        action_id: str = "",
        now: float | None = None,
    ) -> bool:
        """Guarded task transition; returns False when the guard did not match."""
        stamp = float(now if now is not None else time.time())
        target = TaskState(to_state).value
        expected = (
            TaskState(from_state).value if from_state is not None else None
        )
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT state FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if row is None:
                return False
            current = str(row["state"])
            if expected is not None and current != expected:
                return False
            cursor = conn.execute(
                """UPDATE tasks
                   SET state=?, updated_at=?, state_version=state_version + 1
                   WHERE task_id=? AND state=?""",
                (target, stamp, task_id, current),
            )
            if cursor.rowcount <= 0:
                return False
            self._event(
                conn,
                task_id,
                stamp,
                event,
                from_state=current,
                to_state=target,
                action_id=action_id,
                detail=detail,
            )
            return True

    def set_failure_reason(self, task_id: str, reason: str) -> None:
        with self._transaction() as conn:
            conn.execute(
                "UPDATE tasks SET failure_reason=?, updated_at=? WHERE task_id=?",
                (str(reason)[:1000], time.time(), task_id),
            )

    def save_plan(self, task_id: str, plan: Any, *, now: float | None = None) -> bool:
        """Persist an immutable plan and all its proposed actions once."""
        stamp = float(now if now is not None else time.time())
        plan_dict = plan.to_dict() if hasattr(plan, "to_dict") else dict(plan)
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT state FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if row is None:
                return False
            existing = conn.execute(
                "SELECT COUNT(*) FROM task_actions WHERE task_id=?", (task_id,)
            ).fetchone()[0]
            if existing:
                raise TaskStoreError(f"task {task_id} already has a persisted plan")
            conn.execute(
                """UPDATE tasks
                   SET plan_hash=?, plan_json=?, updated_at=?, state_version=state_version + 1
                   WHERE task_id=?""",
                (
                    str(plan_dict.get("plan_hash") or ""),
                    _json(plan_dict),
                    stamp,
                    task_id,
                ),
            )
            for ordinal, action in enumerate(plan.actions, start=1):
                requires = bool(action.risk.requires_approval)
                status = (
                    ActionStatus.AWAITING_APPROVAL.value
                    if requires
                    else ActionStatus.APPROVED.value
                )
                conn.execute(
                    """INSERT INTO task_actions
                       (task_id, action_id, ordinal, tool, description,
                        arguments_json, depends_on_json, risk, risk_reason,
                        consequential, requires_approval, binding,
                        approval_status, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        task_id,
                        action.action_id,
                        ordinal,
                        action.tool,
                        action.description,
                        _json(action.arguments),
                        _json(list(action.depends_on)),
                        action.risk.level,
                        action.risk.reason,
                        1 if action.risk.consequential else 0,
                        1 if requires else 0,
                        action.binding,
                        "pending" if requires else "not_required",
                        status,
                    ),
                )
        return True

    # -- approval ----------------------------------------------------------
    def apply_approval_decision(
        self,
        task_id: str,
        action_id: str,
        *,
        approved: bool,
        approval_id: str,
        reason: str = "",
        approver: str = "operator",
        expected_binding: str | None = None,
        now: float | None = None,
    ) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
        """Atomically record one explicit decision; never revives a settled one."""
        stamp = float(now if now is not None else time.time())
        with self._transaction() as conn:
            task_raw = conn.execute(
                "SELECT * FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if task_raw is None:
                return "not_found", None, None
            if str(task_raw["state"]) != TaskState.APPROVAL_REQUIRED.value:
                return "invalid_state", _task_row(task_raw), None
            action_raw = conn.execute(
                "SELECT * FROM task_actions WHERE task_id=? AND action_id=?",
                (task_id, action_id),
            ).fetchone()
            if action_raw is None:
                return "action_not_found", _task_row(task_raw), None
            if not bool(action_raw["requires_approval"]):
                return "not_required", _task_row(task_raw), _action_row(action_raw)
            if str(action_raw["approval_status"]) != "pending":
                return "already_decided", _task_row(task_raw), _action_row(action_raw)
            if expected_binding is not None and str(action_raw["binding"]) != expected_binding:
                return "binding_mismatch", _task_row(task_raw), _action_row(action_raw)
            status = (
                ActionStatus.APPROVED.value if approved else ActionStatus.REJECTED.value
            )
            approval_status = "approved" if approved else "rejected"
            error = "" if approved else (reason or "approval rejected")
            finished = 0.0 if approved else stamp
            conn.execute(
                """UPDATE task_actions
                   SET approval_status=?, approval_id=?, approved_at=?, approved_by=?,
                       approval_reason=?, approval_binding=?, status=?, error=?,
                       finished_at=?
                   WHERE task_id=? AND action_id=? AND approval_status='pending'""",
                (
                    approval_status,
                    approval_id,
                    stamp,
                    str(approver or "operator")[:80],
                    str(reason or "")[:500],
                    str(action_raw["binding"]),
                    status,
                    error,
                    finished,
                    task_id,
                    action_id,
                ),
            )
            conn.execute(
                "UPDATE tasks SET updated_at=?, state_version=state_version + 1 WHERE task_id=?",
                (stamp, task_id),
            )
            self._event(
                conn,
                task_id,
                stamp,
                "action_approved" if approved else "action_rejected",
                action_id=action_id,
                detail={
                    "approval_id": approval_id,
                    "approved": bool(approved),
                    "reason": str(reason or "")[:500],
                    "approver": str(approver or "operator")[:80],
                    "binding": str(action_raw["binding"]),
                    "tool": str(action_raw["tool"]),
                },
            )
            task_out = _task_row(
                conn.execute(
                    "SELECT * FROM tasks WHERE task_id=?", (task_id,)
                ).fetchone()
            )
            action_out = _action_row(
                conn.execute(
                    "SELECT * FROM task_actions WHERE task_id=? AND action_id=?",
                    (task_id, action_id),
                ).fetchone()
            )
        return "ok", task_out, action_out

    def remaining_pending_approvals(self, task_id: str) -> list[str]:
        with self._connection() as conn:
            rows = conn.execute(
                """SELECT action_id FROM task_actions
                   WHERE task_id=? AND approval_status='pending'
                   ORDER BY ordinal ASC""",
                (task_id,),
            ).fetchall()
        return [str(row["action_id"]) for row in rows]

    # -- execution lifecycle ----------------------------------------------
    def begin_execution(
        self, task_id: str, *, runner_pid: int, now: float | None = None
    ) -> bool:
        stamp = float(now if now is not None else time.time())
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT state FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if row is None or str(row["state"]) != TaskState.APPROVED.value:
                return False
            pending = conn.execute(
                """SELECT COUNT(*) FROM task_actions
                   WHERE task_id=? AND approval_status='pending'""",
                (task_id,),
            ).fetchone()[0]
            if pending:
                return False
            cursor = conn.execute(
                """UPDATE tasks
                   SET state=?, runner_pid=?, heartbeat_at=?, updated_at=?,
                       state_version=state_version + 1
                   WHERE task_id=? AND state=?""",
                (
                    TaskState.EXECUTING.value,
                    int(runner_pid),
                    stamp,
                    stamp,
                    task_id,
                    TaskState.APPROVED.value,
                ),
            )
            if cursor.rowcount <= 0:
                return False
            self._event(
                conn,
                task_id,
                stamp,
                "execution_started",
                from_state=TaskState.APPROVED.value,
                to_state=TaskState.EXECUTING.value,
                detail={"runner_pid": int(runner_pid)},
            )
            return True

    def heartbeat(self, task_id: str, *, runner_pid: int, now: float | None = None) -> None:
        stamp = float(now if now is not None else time.time())
        with self._transaction() as conn:
            conn.execute(
                """UPDATE tasks SET heartbeat_at=?
                   WHERE task_id=? AND runner_pid=? AND state IN (?, ?)""",
                (
                    stamp,
                    task_id,
                    int(runner_pid),
                    TaskState.EXECUTING.value,
                    TaskState.VERIFYING.value,
                ),
            )

    def get_cancel_request(self, task_id: str) -> tuple[bool, str]:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT cancel_requested, cancel_reason FROM tasks WHERE task_id=?",
                (task_id,),
            ).fetchone()
        if row is None:
            return False, ""
        return bool(row["cancel_requested"]), str(row["cancel_reason"] or "")

    def claim_action(
        self, task_id: str, action_id: str, *, now: float | None = None
    ) -> bool:
        """Atomically claim one APPROVED action for execution."""
        stamp = float(now if now is not None else time.time())
        with self._transaction() as conn:
            task_row = conn.execute(
                "SELECT state, cancel_requested FROM tasks WHERE task_id=?",
                (task_id,),
            ).fetchone()
            if (
                task_row is None
                or str(task_row["state"]) != TaskState.EXECUTING.value
                or bool(task_row["cancel_requested"])
            ):
                return False
            cursor = conn.execute(
                """UPDATE task_actions SET status=?, started_at=?, error=''
                   WHERE task_id=? AND action_id=? AND status=?""",
                (
                    ActionStatus.EXECUTING.value,
                    stamp,
                    task_id,
                    action_id,
                    ActionStatus.APPROVED.value,
                ),
            )
            if cursor.rowcount <= 0:
                return False
            self._event(
                conn,
                task_id,
                stamp,
                "action_started",
                action_id=action_id,
            )
            return True

    def mark_action_blocked(
        self,
        task_id: str,
        action_id: str,
        *,
        error: str,
        now: float | None = None,
    ) -> bool:
        stamp = float(now if now is not None else time.time())
        runnable = tuple(status.value for status in ACTION_RUNNABLE_STATES)
        with self._transaction() as conn:
            cursor = conn.execute(
                f"""UPDATE task_actions
                    SET status=?, error=?, finished_at=?
                    WHERE task_id=? AND action_id=?
                      AND status IN ({','.join('?' for _ in runnable)})""",
                (
                    ActionStatus.BLOCKED.value,
                    str(error)[:500],
                    stamp,
                    task_id,
                    action_id,
                    *runnable,
                ),
            )
            if cursor.rowcount <= 0:
                return False
            self._event(
                conn,
                task_id,
                stamp,
                "action_blocked",
                action_id=action_id,
                detail={"error": str(error)[:500]},
            )
            return True

    def cancel_unstarted_actions(
        self, task_id: str, *, reason: str = "", now: float | None = None
    ) -> int:
        stamp = float(now if now is not None else time.time())
        runnable = tuple(status.value for status in ACTION_RUNNABLE_STATES) + (
            ActionStatus.AWAITING_APPROVAL.value,
        )
        with self._transaction() as conn:
            rows = conn.execute(
                f"""SELECT action_id FROM task_actions
                    WHERE task_id=? AND status IN ({','.join('?' for _ in runnable)})""",
                (task_id, *runnable),
            ).fetchall()
            cursor = conn.execute(
                f"""UPDATE task_actions
                    SET status=?, error=?, finished_at=?
                    WHERE task_id=? AND status IN ({','.join('?' for _ in runnable)})""",
                (
                    ActionStatus.CANCELLED.value,
                    str(reason or "cancelled before execution")[:500],
                    stamp,
                    task_id,
                    *runnable,
                ),
            )
            for row in rows:
                self._event(
                    conn,
                    task_id,
                    stamp,
                    "action_cancelled",
                    action_id=str(row["action_id"]),
                    detail={"reason": str(reason or "")[:500]},
                )
            return int(cursor.rowcount or 0)

    def complete_action(
        self,
        task_id: str,
        action_id: str,
        *,
        status: ActionStatus,
        operation_id: str,
        verification_status: str,
        error: str,
        receipt: Mapping[str, Any],
        tool: str,
        now: float | None = None,
    ) -> bool:
        """Attach the real outcome and receipt to an EXECUTING action once."""
        stamp = float(now if now is not None else time.time())
        with self._transaction() as conn:
            cursor = conn.execute(
                """UPDATE task_actions
                   SET status=?, finished_at=?, operation_id=?,
                       verification_status=?, error=?
                   WHERE task_id=? AND action_id=? AND status=?""",
                (
                    status.value,
                    stamp,
                    operation_id,
                    verification_status,
                    str(error or "")[:1000],
                    task_id,
                    action_id,
                    ActionStatus.EXECUTING.value,
                ),
            )
            if cursor.rowcount <= 0:
                return False
            conn.execute(
                """INSERT INTO task_receipts
                   (operation_id, task_id, action_id, tool, payload_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    operation_id,
                    task_id,
                    action_id,
                    tool,
                    _json(dict(receipt)),
                    stamp,
                ),
            )
            conn.execute(
                "UPDATE tasks SET updated_at=?, state_version=state_version + 1 WHERE task_id=?",
                (stamp, task_id),
            )
            self._event(
                conn,
                task_id,
                stamp,
                "action_finished",
                action_id=action_id,
                detail={
                    "status": status.value,
                    "verification_status": verification_status,
                    "operation_id": operation_id,
                    "error": str(error or "")[:500],
                },
            )
            return True

    def finish_task(
        self,
        task_id: str,
        *,
        from_state: TaskState | str,
        to_state: TaskState | str,
        event: str,
        summary: Mapping[str, Any],
        failure_reason: str = "",
        now: float | None = None,
    ) -> bool:
        stamp = float(now if now is not None else time.time())
        expected = TaskState(from_state).value
        target = TaskState(to_state).value
        with self._transaction() as conn:
            cursor = conn.execute(
                """UPDATE tasks
                   SET state=?, summary_json=?, failure_reason=?, updated_at=?,
                       runner_pid=0, heartbeat_at=0, state_version=state_version + 1
                   WHERE task_id=? AND state=?""",
                (
                    target,
                    _json(dict(summary)),
                    str(failure_reason or "")[:1000],
                    stamp,
                    task_id,
                    expected,
                ),
            )
            if cursor.rowcount <= 0:
                return False
            self._event(
                conn,
                task_id,
                stamp,
                event,
                from_state=expected,
                to_state=target,
                detail=dict(summary),
            )
            return True

    # -- cancellation and recovery ----------------------------------------
    def request_cancel(
        self, task_id: str, *, reason: str = "Cancelled by user", now: float | None = None
    ) -> tuple[str, dict[str, Any] | None]:
        """Cancel a not-yet-running task, or signal a running one safely.

        Returns ``(code, task)`` where code is ``not_found``, ``terminal``,
        ``cancelled`` (settled now) or ``cancel_requested`` (running task will
        stop before its next action and let the in-flight action report its real
        outcome).
        """
        stamp = float(now if now is not None else time.time())
        text = str(reason or "Cancelled by user")[:500]
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if row is None:
                return "not_found", None
            state = str(row["state"])
            if state in {item.value for item in TASK_TERMINAL_STATES}:
                return "terminal", _task_row(row)
            if state in {item.value for item in TASK_ACTIVE_STATES}:
                if not bool(row["cancel_requested"]):
                    conn.execute(
                        """UPDATE tasks
                           SET cancel_requested=1, cancel_reason=?, cancel_requested_at=?,
                               updated_at=?, state_version=state_version + 1
                           WHERE task_id=?""",
                        (text, stamp, stamp, task_id),
                    )
                    self._event(
                        conn,
                        task_id,
                        stamp,
                        "task_cancel_requested",
                        detail={"reason": text},
                    )
                else:
                    conn.execute(
                        "UPDATE tasks SET cancel_reason=?, updated_at=? WHERE task_id=?",
                        (text, stamp, task_id),
                    )
                return "cancel_requested", _task_row(
                    conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
                )
            conn.execute(
                """UPDATE tasks
                   SET state=?, cancel_requested=1, cancel_reason=?, cancel_requested_at=?,
                       failure_reason=?, updated_at=?, state_version=state_version + 1
                   WHERE task_id=?""",
                (
                    TaskState.CANCELLED.value,
                    text,
                    stamp,
                    text,
                    stamp,
                    task_id,
                ),
            )
            runnable = tuple(status.value for status in ACTION_RUNNABLE_STATES) + (
                ActionStatus.AWAITING_APPROVAL.value,
            )
            action_rows = conn.execute(
                f"""SELECT action_id FROM task_actions
                    WHERE task_id=? AND status IN ({','.join('?' for _ in runnable)})""",
                (task_id, *runnable),
            ).fetchall()
            conn.execute(
                f"""UPDATE task_actions
                    SET status=?, error=?, finished_at=?
                    WHERE task_id=? AND status IN ({','.join('?' for _ in runnable)})""",
                (
                    ActionStatus.CANCELLED.value,
                    text,
                    stamp,
                    task_id,
                    *runnable,
                ),
            )
            for item in action_rows:
                self._event(
                    conn,
                    task_id,
                    stamp,
                    "action_cancelled",
                    action_id=str(item["action_id"]),
                    detail={"reason": text},
                )
            self._event(
                conn,
                task_id,
                stamp,
                "task_cancelled",
                from_state=state,
                to_state=TaskState.CANCELLED.value,
                detail={"reason": text},
            )
            return "cancelled", _task_row(
                conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            )

    def recover_interrupted(
        self,
        *,
        now: float | None = None,
        stale_seconds: float = 60.0,
        active_checker: Any = None,
    ) -> list[str]:
        """Fail tasks left mid-flight by a stopped process; never retry effects.

        Pre-execution states are settled as failed after their heartbeat window.
        A running task is considered abandoned only when its heartbeat is stale
        (and ``active_checker``, when supplied, does not report it active).  An
        action that was EXECUTING has an unknown effect, so it is recorded as
        failed and is never claimed again.
        """
        stamp = float(now if now is not None else time.time())
        recovered: list[str] = []
        with self._transaction() as conn:
            rows = conn.execute(
                """SELECT * FROM tasks
                   WHERE state NOT IN (?, ?, ?, ?)""",
                (
                    TaskState.COMPLETED.value,
                    TaskState.PARTIALLY_COMPLETED.value,
                    TaskState.FAILED.value,
                    TaskState.CANCELLED.value,
                ),
            ).fetchall()
            for row in rows:
                task_id = str(row["task_id"])
                state = str(row["state"])
                updated = float(row["updated_at"] or 0.0)
                if state in {
                    TaskState.APPROVAL_REQUIRED.value,
                    TaskState.APPROVED.value,
                }:
                    # Waiting for an explicit human decision or run: resumable.
                    continue
                if state in {TaskState.EXECUTING.value, TaskState.VERIFYING.value}:
                    heartbeat = float(row["heartbeat_at"] or 0.0)
                    if heartbeat and (stamp - heartbeat) <= float(stale_seconds):
                        continue
                    pid = int(row["runner_pid"] or 0)
                    if callable(active_checker) and active_checker(pid, heartbeat, stamp):
                        continue
                elif stamp - updated <= float(stale_seconds):
                    continue
                reason = (
                    "Interrupted during planning; no actions were executed."
                    if state
                    in {
                        TaskState.REQUEST_RECEIVED.value,
                        TaskState.UNDERSTANDING.value,
                        TaskState.PLAN_CREATED.value,
                    }
                    else "Interrupted while running; in-flight action outcomes are "
                    "unknown and no automatic retry was attempted."
                )
                action_rows = conn.execute(
                    "SELECT action_id, status FROM task_actions WHERE task_id=?",
                    (task_id,),
                ).fetchall()
                for action in action_rows:
                    aid = str(action["action_id"])
                    status = str(action["status"])
                    if status in {
                        ActionStatus.EXECUTING.value,
                        ActionStatus.APPROVED.value,
                        ActionStatus.PENDING.value,
                        ActionStatus.AWAITING_APPROVAL.value,
                    }:
                        new_status = (
                            ActionStatus.FAILED.value
                            if status == ActionStatus.EXECUTING.value
                            else ActionStatus.CANCELLED.value
                        )
                        error = (
                            "interrupted_by_restart: outcome unknown; action may or "
                            "may not have taken effect"
                            if status == ActionStatus.EXECUTING.value
                            else "task interrupted before this action started"
                        )
                        conn.execute(
                            """UPDATE task_actions
                               SET status=?, error=?, finished_at=?
                               WHERE task_id=? AND action_id=?""",
                            (new_status, error, stamp, task_id, aid),
                        )
                        self._event(
                            conn,
                            task_id,
                            stamp,
                            "action_recovered",
                            action_id=aid,
                            detail={"status": new_status, "error": error},
                        )
                summary = {
                    "recovered_after_interruption": True,
                    "actions_total": len(action_rows),
                }
                conn.execute(
                    """UPDATE tasks
                       SET state=?, summary_json=?, failure_reason=?, updated_at=?,
                           runner_pid=0, heartbeat_at=0,
                           state_version=state_version + 1
                       WHERE task_id=?""",
                    (
                        TaskState.FAILED.value,
                        _json(summary),
                        reason,
                        stamp,
                        task_id,
                    ),
                )
                self._event(
                    conn,
                    task_id,
                    stamp,
                    "recovered_after_interruption",
                    from_state=state,
                    to_state=TaskState.FAILED.value,
                    detail={"reason": reason},
                )
                recovered.append(task_id)
        return recovered


__all__ = ["TaskStore", "TaskStoreError"]
