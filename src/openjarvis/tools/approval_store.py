"""ApprovalStore — SQLite-backed store for proactive agent action approvals.

Three tables:
- ``pending_actions``: actions proposed by the proactive agent awaiting user decision
- ``permission_memory``: remembered user decisions keyed by action pattern
- ``approval_audit``: append-only decision/execution trail with bounded retention

Permission key format: ``"{action_type}:{fingerprint}"``
e.g. ``"email_delete:domain:noreply.github.com"``
     ``"sms_draft_reply:contact:+15551234567"``

Status transitions are enforced with atomic ``UPDATE ... WHERE status = ?``
statements so a decision or execution can happen at most once:

    pending  -> approved | denied | expired
    approved -> executing | expired
    executing -> executed | approved   (release on failure)
    executed | denied | expired        (terminal)

``decide``, ``claim_for_execution``, ``mark_executed``, ``release_execution``
and ``expire_action`` are the hardened entry points.  ``update_status`` remains
as the legacy low-level write used by migration/tests; production decision
paths use the atomic methods above.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from openjarvis.core.paths import get_config_dir

# ---------------------------------------------------------------------------
# Decision constants
# ---------------------------------------------------------------------------

DECISION_ALWAYS_APPROVE = "always_approve"
DECISION_ALWAYS_DENY = "always_deny"
DECISION_ASK = "ask"

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DENIED = "denied"
STATUS_EXPIRED = "expired"
STATUS_EXECUTED = "executed"
STATUS_EXECUTING = "executing"

# Tiers govern default ask behavior
TIER_TRIVIAL = "trivial"  # Execute immediately, no ask
TIER_LOW = "low"  # Ask once, then remember
TIER_MEDIUM = "medium"  # Ask each time unless remembered
TIER_HIGH = "high"  # Always ask, never auto-remember

DEFAULT_AUDIT_RETENTION_DAYS = 90

_SELECT_ACTION = (
    "SELECT id, action_type, description, payload, permission_key, "
    "tier, status, created_at, expires_at, notification_sent, decision_at "
    "FROM pending_actions"
)


@dataclass
class PendingAction:
    """An action proposed by the proactive agent."""

    id: str
    action_type: str
    description: str
    payload: Dict[str, Any]
    permission_key: str
    tier: str
    status: str = STATUS_PENDING
    created_at: str = ""
    expires_at: str = ""
    notification_sent: bool = False
    decision_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "action_type": self.action_type,
            "description": self.description,
            "payload": json.dumps(self.payload),
            "permission_key": self.permission_key,
            "tier": self.tier,
            "status": self.status,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "notification_sent": int(self.notification_sent),
            "decision_at": self.decision_at,
        }

    @classmethod
    def from_row(cls, row: tuple) -> PendingAction:
        (
            id_,
            action_type,
            description,
            payload_json,
            permission_key,
            tier,
            status,
            created_at,
            expires_at,
            notification_sent,
            decision_at,
        ) = row
        return cls(
            id=id_,
            action_type=action_type,
            description=description,
            payload=json.loads(payload_json) if payload_json else {},
            permission_key=permission_key,
            tier=tier,
            status=status,
            created_at=created_at or "",
            expires_at=expires_at or "",
            notification_sent=bool(notification_sent),
            decision_at=decision_at,
        )


@dataclass
class PermissionRule:
    """A remembered user decision for a permission pattern."""

    permission_key: str
    decision: str  # always_approve | always_deny
    times_approved: int = 0
    times_denied: int = 0
    last_updated: str = ""
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "permission_key": self.permission_key,
            "decision": self.decision,
            "times_approved": self.times_approved,
            "times_denied": self.times_denied,
            "last_updated": self.last_updated,
            "notes": self.notes,
        }

    @classmethod
    def from_row(cls, row: tuple) -> PermissionRule:
        (
            permission_key,
            decision,
            times_approved,
            times_denied,
            last_updated,
            notes,
        ) = row
        return cls(
            permission_key=permission_key,
            decision=decision,
            times_approved=times_approved,
            times_denied=times_denied,
            last_updated=last_updated or "",
            notes=notes or "",
        )


# SQLite's ``PRAGMA journal_mode=WAL`` and the initial schema script take a
# write lock on the database file. The serve callback and a polling GUI client
# (threads in one process) can construct stores at the same time, so serialize
# the one-time initialization and use SQLite's busy timeout instead of failing
# closed with "database is locked".
_INIT_LOCK = threading.Lock()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ApprovalStore:
    """SQLite store for proactive agent action approvals and permission memory."""

    def __init__(
        self,
        db_path: str = "",
        *,
        audit_retention_days: Optional[int] = None,
    ) -> None:
        if not db_path:
            db_path = str(get_config_dir() / "approvals.db")
        self._db_path = db_path
        if audit_retention_days is None:
            raw = os.environ.get(
                "OPENJARVIS_APPROVAL_AUDIT_RETENTION_DAYS",
                str(DEFAULT_AUDIT_RETENTION_DAYS),
            )
            try:
                audit_retention_days = int(raw)
            except (TypeError, ValueError):
                audit_retention_days = DEFAULT_AUDIT_RETENTION_DAYS
        self._audit_retention_days = max(0, int(audit_retention_days))
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            db_path, timeout=30.0, check_same_thread=False
        )
        with _INIT_LOCK:
            with self._lock:
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._create_tables()
                self._prune_audit_locked(_utc_now())
                self._conn.commit()

    def _create_tables(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS pending_actions (
                id TEXT PRIMARY KEY,
                action_type TEXT NOT NULL,
                description TEXT NOT NULL,
                payload TEXT NOT NULL,
                permission_key TEXT NOT NULL,
                tier TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                notification_sent INTEGER NOT NULL DEFAULT 0,
                decision_at TEXT
            );

            CREATE TABLE IF NOT EXISTS permission_memory (
                permission_key TEXT PRIMARY KEY,
                decision TEXT NOT NULL,
                times_approved INTEGER NOT NULL DEFAULT 0,
                times_denied INTEGER NOT NULL DEFAULT 0,
                last_updated TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS approval_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_id TEXT NOT NULL DEFAULT '',
                event TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_approval_audit_action
                ON approval_audit(action_id);
            CREATE INDEX IF NOT EXISTS idx_approval_audit_created
                ON approval_audit(created_at);
        """)

    # -- Audit trail -----------------------------------------------------------

    def _record_audit_locked(
        self,
        action_id: str,
        event: str,
        status: str = "",
        detail: str = "",
        *,
        created_at: Optional[str] = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO approval_audit "
            "(action_id, event, status, detail, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                action_id or "",
                event,
                status or "",
                (detail or "")[:500],
                created_at or _utc_now().isoformat(),
            ),
        )

    def record_audit(
        self,
        event: str,
        action_id: str = "",
        status: str = "",
        detail: str = "",
        *,
        created_at: Optional[str] = None,
    ) -> None:
        """Append an audit event.  *created_at* is mainly for retention tests."""
        with self._lock:
            self._record_audit_locked(
                action_id,
                event,
                status,
                detail,
                created_at=created_at,
            )
            self._prune_audit_locked(_utc_now())
            self._conn.commit()

    def list_audit(
        self,
        action_id: Optional[str] = None,
        *,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Return newest audit entries first, optionally filtered by action."""
        capped = max(1, int(limit))
        with self._lock:
            if action_id:
                rows = self._conn.execute(
                    "SELECT id, action_id, event, status, detail, created_at "
                    "FROM approval_audit WHERE action_id = ? "
                    "ORDER BY id DESC LIMIT ?",
                    (action_id, capped),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, action_id, event, status, detail, created_at "
                    "FROM approval_audit ORDER BY id DESC LIMIT ?",
                    (capped,),
                ).fetchall()
        return [
            {
                "id": row[0],
                "action_id": row[1],
                "event": row[2],
                "status": row[3],
                "detail": row[4],
                "created_at": row[5],
            }
            for row in rows
        ]

    def _prune_audit_locked(self, now: datetime) -> int:
        cutoff = now - timedelta(days=self._audit_retention_days)
        cur = self._conn.execute(
            "DELETE FROM approval_audit WHERE created_at < ?",
            (cutoff.isoformat(),),
        )
        return cur.rowcount

    def prune_audit(
        self,
        retention_days: Optional[int] = None,
        *,
        now: Optional[datetime] = None,
    ) -> int:
        """Delete audit rows older than the retention window. Returns count."""
        days = (
            self._audit_retention_days
            if retention_days is None
            else max(0, int(retention_days))
        )
        current = now or _utc_now()
        cutoff = current - timedelta(days=days)
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM approval_audit WHERE created_at < ?",
                (cutoff.isoformat(),),
            )
            self._conn.commit()
            return cur.rowcount

    # -- Pending actions -------------------------------------------------------

    def queue_action(
        self,
        action_type: str,
        description: str,
        payload: Dict[str, Any],
        permission_key: str,
        tier: str,
        ttl_hours: int = 24,
    ) -> PendingAction:
        """Create and persist a new pending action."""
        now = _utc_now()
        action = PendingAction(
            id=uuid.uuid4().hex[:12],
            action_type=action_type,
            description=description,
            payload=payload,
            permission_key=permission_key,
            tier=tier,
            status=STATUS_PENDING,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(hours=ttl_hours)).isoformat(),
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO pending_actions
                    (id, action_type, description, payload, permission_key,
                     tier, status, created_at, expires_at, notification_sent,
                     decision_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action.id,
                    action.action_type,
                    action.description,
                    json.dumps(action.payload),
                    action.permission_key,
                    action.tier,
                    action.status,
                    action.created_at,
                    action.expires_at,
                    int(action.notification_sent),
                    action.decision_at,
                ),
            )
            self._record_audit_locked(
                action.id,
                "queued",
                STATUS_PENDING,
                f"type={action.action_type} tier={action.tier}",
            )
            self._conn.commit()
        return action

    def get_action(self, action_id: str) -> Optional[PendingAction]:
        with self._lock:
            row = self._conn.execute(
                f"{_SELECT_ACTION} WHERE id = ?",
                (action_id,),
            ).fetchone()
        return PendingAction.from_row(row) if row else None

    def list_pending(self) -> List[PendingAction]:
        """Return all non-expired pending actions."""
        now = _utc_now().isoformat()
        with self._lock:
            rows = self._conn.execute(
                f"{_SELECT_ACTION} WHERE status = ? AND expires_at > ? "
                "ORDER BY created_at",
                (STATUS_PENDING, now),
            ).fetchall()
        return [PendingAction.from_row(r) for r in rows]

    def list_approved(self) -> List[PendingAction]:
        """Return approved-but-not-yet-executed, non-expired actions."""
        self.expire_stale()
        now = _utc_now().isoformat()
        with self._lock:
            rows = self._conn.execute(
                f"{_SELECT_ACTION} WHERE status = ? AND expires_at > ? "
                "ORDER BY created_at",
                (STATUS_APPROVED, now),
            ).fetchall()
        return [PendingAction.from_row(r) for r in rows]

    def decide(
        self,
        action_id: str,
        approved: bool,
        *,
        actor: str = "user",
    ) -> Optional[PendingAction]:
        """Atomically move one pending action to approved or denied.

        Returns the updated action when the transition happened, otherwise
        ``None`` (missing, expired, or already decided).  Calling ``decide``
        twice can never replay a decision.
        """
        target = STATUS_APPROVED if approved else STATUS_DENIED
        now = _utc_now().isoformat()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pending_actions SET status = ?, decision_at = ? "
                "WHERE id = ? AND status = ? AND expires_at > ?",
                (target, now, action_id, STATUS_PENDING, now),
            )
            if cur.rowcount == 1:
                self._record_audit_locked(
                    action_id,
                    "approved" if approved else "denied",
                    target,
                    f"actor={actor}",
                )
                self._conn.commit()
                return self.get_action(action_id)

            # If the row was still pending but past its TTL, record expiration
            # instead of leaving it ambiguously pending.
            row = self._conn.execute(
                "SELECT status, expires_at FROM pending_actions WHERE id = ?",
                (action_id,),
            ).fetchone()
            if row and row[0] == STATUS_PENDING and str(row[1]) <= now:
                exp = self._conn.execute(
                    "UPDATE pending_actions SET status = ?, decision_at = ? "
                    "WHERE id = ? AND status = ?",
                    (STATUS_EXPIRED, now, action_id, STATUS_PENDING),
                )
                if exp.rowcount == 1:
                    self._record_audit_locked(
                        action_id,
                        "expired",
                        STATUS_EXPIRED,
                        "expired before decision",
                    )
            self._conn.commit()
            return None

    def claim_for_execution(
        self,
        action_id: str,
        *,
        actor: str = "executor",
    ) -> Optional[PendingAction]:
        """Atomically claim an approved action so it executes at most once."""
        now = _utc_now().isoformat()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pending_actions SET status = ? "
                "WHERE id = ? AND status = ? AND expires_at > ?",
                (STATUS_EXECUTING, action_id, STATUS_APPROVED, now),
            )
            if cur.rowcount == 1:
                self._record_audit_locked(
                    action_id,
                    "execution_claimed",
                    STATUS_EXECUTING,
                    f"actor={actor}",
                )
                self._conn.commit()
                return self.get_action(action_id)

            row = self._conn.execute(
                "SELECT status, expires_at FROM pending_actions WHERE id = ?",
                (action_id,),
            ).fetchone()
            if row and row[0] == STATUS_APPROVED and str(row[1]) <= now:
                exp = self._conn.execute(
                    "UPDATE pending_actions SET status = ?, decision_at = ? "
                    "WHERE id = ? AND status = ?",
                    (STATUS_EXPIRED, now, action_id, STATUS_APPROVED),
                )
                if exp.rowcount == 1:
                    self._record_audit_locked(
                        action_id,
                        "expired",
                        STATUS_EXPIRED,
                        "expired before execution",
                    )
            self._conn.commit()
            return None

    def mark_executed(
        self,
        action_id: str,
        *,
        actor: str = "executor",
    ) -> bool:
        """Atomically finish a claimed execution (executing -> executed)."""
        now = _utc_now().isoformat()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pending_actions SET status = ?, decision_at = ? "
                "WHERE id = ? AND status = ?",
                (STATUS_EXECUTED, now, action_id, STATUS_EXECUTING),
            )
            if cur.rowcount == 1:
                self._record_audit_locked(
                    action_id,
                    "executed",
                    STATUS_EXECUTED,
                    f"actor={actor}",
                )
            self._conn.commit()
            return cur.rowcount == 1

    def release_execution(
        self,
        action_id: str,
        *,
        actor: str = "executor",
        reason: str = "",
    ) -> bool:
        """Return a failed claimed execution to approved for a later retry."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pending_actions SET status = ? "
                "WHERE id = ? AND status = ?",
                (STATUS_APPROVED, action_id, STATUS_EXECUTING),
            )
            if cur.rowcount == 1:
                self._record_audit_locked(
                    action_id,
                    "execution_failed",
                    STATUS_APPROVED,
                    f"actor={actor} reason={reason}",
                )
            self._conn.commit()
            return cur.rowcount == 1

    def expire_action(
        self,
        action_id: str,
        *,
        actor: str = "system",
    ) -> bool:
        """Expire a still-pending or approved action (e.g. on timeout)."""
        now = _utc_now().isoformat()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pending_actions SET status = ?, decision_at = ? "
                "WHERE id = ? AND status IN (?, ?)",
                (
                    STATUS_EXPIRED,
                    now,
                    action_id,
                    STATUS_PENDING,
                    STATUS_APPROVED,
                ),
            )
            if cur.rowcount == 1:
                self._record_audit_locked(
                    action_id,
                    "expired",
                    STATUS_EXPIRED,
                    f"actor={actor}",
                )
            self._conn.commit()
            return cur.rowcount == 1

    def mark_notification_sent(self, action_id: str) -> bool:
        """Record that a notification was sent without changing action status."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE pending_actions SET notification_sent = 1 WHERE id = ?",
                (action_id,),
            )
            self._conn.commit()
            return cur.rowcount == 1

    def update_status(
        self,
        action_id: str,
        status: str,
        *,
        notification_sent: Optional[bool] = None,
    ) -> None:
        """Legacy low-level status write (no transition guard).

        Kept for migrations and existing callers; all user/agent decision and
        execution paths use the atomic methods above instead.
        """
        now = _utc_now().isoformat()
        with self._lock:
            if notification_sent is not None:
                self._conn.execute(
                    "UPDATE pending_actions SET status = ?, decision_at = ?, "
                    "notification_sent = ? WHERE id = ?",
                    (status, now, int(notification_sent), action_id),
                )
            else:
                self._conn.execute(
                    "UPDATE pending_actions SET status = ?, decision_at = ? "
                    "WHERE id = ?",
                    (status, now, action_id),
                )
            self._record_audit_locked(
                action_id,
                "status_updated",
                status,
                "legacy write",
            )
            self._conn.commit()

    def expire_stale(self) -> int:
        """Mark past-TTL pending/approved actions as expired. Returns count."""
        now = _utc_now().isoformat()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, status FROM pending_actions "
                "WHERE status IN (?, ?) AND expires_at <= ?",
                (STATUS_PENDING, STATUS_APPROVED, now),
            ).fetchall()
            count = 0
            for action_id, old_status in rows:
                cur = self._conn.execute(
                    "UPDATE pending_actions SET status = ?, decision_at = ? "
                    "WHERE id = ? AND status = ?",
                    (STATUS_EXPIRED, now, action_id, old_status),
                )
                if cur.rowcount == 1:
                    count += 1
                    self._record_audit_locked(
                        action_id,
                        "expired",
                        STATUS_EXPIRED,
                        f"ttl elapsed from {old_status}",
                    )
            self._conn.commit()
            return count

    # -- Permission memory -----------------------------------------------------

    def get_permission(self, permission_key: str) -> Optional[PermissionRule]:
        with self._lock:
            row = self._conn.execute(
                "SELECT permission_key, decision, times_approved, times_denied, "
                "last_updated, notes FROM permission_memory WHERE permission_key = ?",
                (permission_key,),
            ).fetchone()
        return PermissionRule.from_row(row) if row else None

    def set_permission(
        self,
        permission_key: str,
        decision: str,
        *,
        approved: bool = False,
        notes: str = "",
    ) -> None:
        """Upsert a permission rule, incrementing the relevant counter."""
        now = _utc_now().isoformat()
        with self._lock:
            existing = self.get_permission(permission_key)
            if existing:
                times_approved = existing.times_approved + (1 if approved else 0)
                times_denied = existing.times_denied + (0 if approved else 1)
                self._conn.execute(
                    "UPDATE permission_memory SET decision = ?, times_approved = ?, "
                    "times_denied = ?, last_updated = ?, notes = ? "
                    "WHERE permission_key = ?",
                    (
                        decision,
                        times_approved,
                        times_denied,
                        now,
                        notes or existing.notes,
                        permission_key,
                    ),
                )
            else:
                self._conn.execute(
                    "INSERT INTO permission_memory "
                    "(permission_key, decision, times_approved, times_denied, "
                    "last_updated, notes) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        permission_key,
                        decision,
                        1 if approved else 0,
                        0 if approved else 1,
                        now,
                        notes,
                    ),
                )
            self._record_audit_locked(
                "",
                "permission_set",
                "",
                f"key={permission_key} decision={decision}",
            )
            self._conn.commit()

    def clear_permission(self, permission_key: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM permission_memory WHERE permission_key = ?",
                (permission_key,),
            )
            self._record_audit_locked(
                "",
                "permission_cleared",
                "",
                f"key={permission_key}",
            )
            self._conn.commit()

    def list_permissions(self) -> List[PermissionRule]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT permission_key, decision, times_approved, times_denied, "
                "last_updated, notes FROM permission_memory ORDER BY last_updated DESC"
            ).fetchall()
        return [PermissionRule.from_row(r) for r in rows]

    def get_seen_ids(self) -> set:
        """Return all doc_ids and message_ids previously queued (any status).

        Used by ``ProactiveAgent`` to skip items it has already proposed so
        they don't resurface on every run while still unread/unanswered.
        """
        seen: set = set()
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM pending_actions"
            ).fetchall()
        for (payload_json,) in rows:
            try:
                payload = json.loads(payload_json) if payload_json else {}
            except json.JSONDecodeError:
                continue
            doc_id = payload.get("doc_id", "")
            if doc_id:
                seen.add(doc_id)
            msg_id = payload.get("message_id", "")
            if msg_id:
                seen.add(f"gmail:{msg_id}")
        return seen

    def close(self) -> None:
        with self._lock:
            self._conn.close()


__all__ = [
    "ApprovalStore",
    "PendingAction",
    "PermissionRule",
    "DECISION_ALWAYS_APPROVE",
    "DECISION_ALWAYS_DENY",
    "DECISION_ASK",
    "STATUS_PENDING",
    "STATUS_APPROVED",
    "STATUS_DENIED",
    "STATUS_EXPIRED",
    "STATUS_EXECUTED",
    "STATUS_EXECUTING",
    "TIER_TRIVIAL",
    "TIER_LOW",
    "TIER_MEDIUM",
    "TIER_HIGH",
    "DEFAULT_AUDIT_RETENTION_DAYS",
]
