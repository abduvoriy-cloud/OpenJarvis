"""SQLite-backed session store for channel conversations."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Optional

from openjarvis.core.paths import get_config_dir

logger = logging.getLogger(__name__)

_MAX_HISTORY_TURNS = 20


def _db_locked(func):
    """Serialize access to a session-store connection shared by worker threads."""

    @wraps(func)
    def wrapped(self, *args, **kwargs):
        with self._db_lock:
            return func(self, *args, **kwargs)

    return wrapped


class SessionStore:
    """Manages per-sender, per-channel conversation sessions.

    Each session tracks conversation history, notification preferences,
    and pending long responses for the ``/more`` command.

    History is bounded in two directions: ``append_message`` keeps at most
    ``_MAX_HISTORY_TURNS`` messages, and :meth:`expire_sessions` clears the
    history of sessions that have been idle. The latter had no caller, so an
    install that received one message from a thousand senders kept a thousand
    histories forever.
    """

    #: ``expire_sessions`` is a whole-table sweep; once per instance per hour is
    #: enough, and it keeps a chatty channel from issuing it per message.
    _EXPIRE_INTERVAL_SECONDS = 3600.0

    def __init__(
        self,
        db_path: str = "",
        *,
        history_max_age_hours: float = 24.0,
    ) -> None:
        if not db_path:
            db_path = str(get_config_dir() / "sessions.db")
        # Ensure the parent directory exists (skip for :memory:)
        if db_path != ":memory:":
            from openjarvis.security.file_utils import secure_create

            secure_create(Path(db_path))
        self._db_lock = threading.RLock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        # WAL improves concurrent reader/writer behavior and foreign keys guard
        # any future relational links; busy_timeout avoids immediate lock errors.
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.row_factory = sqlite3.Row
        self._history_max_age_hours = history_max_age_hours
        # ``None`` means "not swept yet by this instance", so the first request
        # cleans up instead of waiting an hour.
        self._last_expire: Optional[float] = None
        self._create_tables()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    @_db_locked
    def _create_tables(self) -> None:
        self._db.executescript(
            """\
            CREATE TABLE IF NOT EXISTS channel_sessions (
                sender_id                    TEXT    NOT NULL,
                channel_type                 TEXT    NOT NULL,
                conversation_history         TEXT    NOT NULL DEFAULT '[]',
                preferred_notification_channel TEXT,
                pending_response             TEXT,
                created_at                   TIMESTAMP DEFAULT (datetime('now')),
                updated_at                   TIMESTAMP DEFAULT (datetime('now')),
                last_active_seq              INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (sender_id, channel_type)
            );
            CREATE INDEX IF NOT EXISTS idx_sessions_updated_at
                ON channel_sessions (updated_at);
            """
        )
        # ``updated_at`` is ``datetime('now')`` — whole seconds — so two
        # channels touched in the same second are indistinguishable, and the
        # reply went to whichever row SQLite happened to return. A global
        # monotonic counter breaks the tie in true activity order. It must be
        # global rather than per-row: a per-row counter compares "this channel
        # was touched 5 times" with "that channel was touched 5 times", which
        # says nothing about which happened later. ``rowid`` cannot help
        # either, because an UPDATE leaves it unchanged.
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS channel_sessions_meta ("
            " key TEXT PRIMARY KEY, value INTEGER NOT NULL)"
        )
        columns = {
            row[1] for row in self._db.execute("PRAGMA table_info(channel_sessions)")
        }
        if "last_active_seq" not in columns:
            self._db.execute(
                "ALTER TABLE channel_sessions"
                " ADD COLUMN last_active_seq INTEGER NOT NULL DEFAULT 0"
            )
        self._db.commit()

    def _next_seq(self) -> int:
        """Allocate the next global activity sequence number, atomically."""
        row = self._db.execute(
            "INSERT INTO channel_sessions_meta (key, value) VALUES ('seq', 1)"
            " ON CONFLICT(key) DO UPDATE SET value = value + 1"
            " RETURNING value"
        ).fetchone()
        return int(row[0])

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @_db_locked
    def get_or_create(self, sender_id: str, channel_type: str) -> Dict[str, Any]:
        # Idle histories were never reclaimed: ``expire_sessions`` existed but
        # had no caller. Every inbound message passes through here, so this is
        # the heartbeat (hourly at most).
        self.maybe_expire()

        row = self._db.execute(
            "SELECT * FROM channel_sessions WHERE sender_id = ? AND channel_type = ?",
            (sender_id, channel_type),
        ).fetchone()
        if row is None:
            self._db.execute(
                "INSERT INTO channel_sessions"
                " (sender_id, channel_type, last_active_seq) VALUES (?, ?, ?)",
                (sender_id, channel_type, self._next_seq()),
            )
            self._db.commit()
            return {
                "sender_id": sender_id,
                "channel_type": channel_type,
                "conversation_history": [],
                "preferred_notification_channel": None,
                "pending_response": None,
            }
        return {
            "sender_id": row["sender_id"],
            "channel_type": row["channel_type"],
            "conversation_history": json.loads(row["conversation_history"]),
            "preferred_notification_channel": row["preferred_notification_channel"],
            "pending_response": row["pending_response"],
        }

    @_db_locked
    def append_message(
        self,
        sender_id: str,
        channel_type: str,
        role: str,
        content: str,
    ) -> None:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            row = self._db.execute(
                "SELECT conversation_history FROM channel_sessions "
                "WHERE sender_id = ? AND channel_type = ?",
                (sender_id, channel_type),
            ).fetchone()
            if row is None:
                self._db.rollback()
                return
            history: List[Dict[str, str]] = json.loads(row["conversation_history"])
            history.append({"role": role, "content": content})
            if len(history) > _MAX_HISTORY_TURNS:
                history = history[-_MAX_HISTORY_TURNS:]
            self._db.execute(
                "UPDATE channel_sessions "
                "SET conversation_history = ?, "
                "updated_at = datetime('now'), "
                "last_active_seq = ? "
                "WHERE sender_id = ? AND channel_type = ?",
                (json.dumps(history), self._next_seq(), sender_id, channel_type),
            )
            self._db.commit()
        except Exception:
            self._db.rollback()
            raise

    @_db_locked
    def set_notification_preference(
        self,
        sender_id: str,
        channel_type: str,
        preferred: str,
    ) -> None:
        self._db.execute(
            "UPDATE channel_sessions "
            "SET preferred_notification_channel = ?, "
            "updated_at = datetime('now'), "
            "last_active_seq = ? "
            "WHERE sender_id = ? AND channel_type = ?",
            (preferred, self._next_seq(), sender_id, channel_type),
        )
        self._db.commit()

    @_db_locked
    def set_pending_response(
        self,
        sender_id: str,
        channel_type: str,
        response: str,
    ) -> None:
        self._db.execute(
            "UPDATE channel_sessions "
            "SET pending_response = ?, "
            "updated_at = datetime('now'), "
            "last_active_seq = ? "
            "WHERE sender_id = ? AND channel_type = ?",
            (response, self._next_seq(), sender_id, channel_type),
        )
        self._db.commit()

    @_db_locked
    def clear_pending_response(self, sender_id: str, channel_type: str) -> None:
        self.set_pending_response(sender_id, channel_type, None)

    @_db_locked
    def maybe_expire(self, *, force: bool = False) -> int:
        """Run :meth:`expire_sessions` at most once per hour.

        Called from :meth:`get_or_create`, which every inbound channel message
        goes through. Returns the number of sessions cleared (0 when throttled).
        """
        now = time.time()
        if (
            not force
            and self._last_expire is not None
            and now - self._last_expire < self._EXPIRE_INTERVAL_SECONDS
        ):
            return 0
        self._last_expire = now
        return self.expire_sessions(self._history_max_age_hours)

    @_db_locked
    def expire_sessions(self, max_age_hours: float = 24) -> int:
        """Forget the history of sessions idle for longer than *max_age_hours*.

        The row itself is kept: ``preferred_notification_channel`` is a durable
        preference, not conversation state. Only ``conversation_history`` and
        the unanswered ``pending_response`` are dropped, so a returning sender
        starts a clean conversation but still gets notified where they asked to.
        """
        cur = self._db.execute(
            "UPDATE channel_sessions "
            "SET conversation_history = '[]', "
            "pending_response = NULL "
            "WHERE updated_at < datetime('now', ? || ' hours')",
            (f"-{float(max_age_hours)}",),
        )
        self._db.commit()
        return cur.rowcount

    @_db_locked
    def get_last_active_channel(self, sender_id: str) -> Optional[str]:
        # ``updated_at`` is ``datetime('now')`` — second resolution — so two
        # channels touched in the same second tie and the ORDER BY alone picked
        # an arbitrary one, answering on the wrong channel. ``last_active_seq``
        # is bumped on every activity update and breaks the tie in true order
        # (``rowid`` cannot: an UPDATE keeps it unchanged).
        row = self._db.execute(
            "SELECT channel_type FROM channel_sessions "
            "WHERE sender_id = ? "
            "ORDER BY updated_at DESC, last_active_seq DESC LIMIT 1",
            (sender_id,),
        ).fetchone()
        return row["channel_type"] if row else None

    @_db_locked
    def get_notification_targets(self) -> List[Dict[str, str]]:
        """Return all senders with a notification channel."""
        rows = self._db.execute(
            "SELECT sender_id, channel_type, "
            "preferred_notification_channel "
            "FROM channel_sessions "
            "WHERE preferred_notification_channel IS NOT NULL"
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def close(self) -> None:
        self._db.close()
