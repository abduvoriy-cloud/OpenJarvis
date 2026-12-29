"""Session management — cross-channel persistent sessions.

Supports consolidation and decay.

Two behaviours are worth stating because both were previously wrong:

* **Consolidation is extractive and loss-reporting.** ``SessionStore`` has no
  model, so it cannot *summarise* meaning — it can only preserve a bounded trace
  of the messages it deletes. Every discarded message contributes a line; the
  caps below bound that trace, and whatever the caps drop is counted in the
  header instead of vanishing silently.
* **Decay actually runs.** ``decay`` removes expired sessions, and
  :meth:`SessionStore.maybe_decay` calls it from ``get_or_create`` — the one
  method every channel, CLI and server path goes through. Before this, expired
  sessions were replaced in place and their rows were never deleted, so the
  database grew without bound.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from openjarvis.core.config import DEFAULT_CONFIG_DIR

#: Header every consolidation summary starts with. Shared so that a later
#: consolidation can recognise an earlier one and fold it in instead of nesting
#: a summary inside a summary (which used to truncate the older summary to 100
#: characters on the second pass).
_SUMMARY_HEADER = "Session history summary:"

#: Per-message cap inside a summary. One huge message must not consume the
#: whole budget and starve every other discarded message.
_SUMMARY_ENTRY_CHARS = 200

#: Total summary budget. At the default consolidation threshold the discarded
#: half is ~50 messages, so 50 x 200 fits; a larger threshold keeps a bounded
#: (and reported) prefix instead of an unbounded summary.
_SUMMARY_TOTAL_CHARS = 10_000

#: ``decay`` is a whole-table sweep. Running it once per store instance is
#: enough; a busy channel must not issue a DELETE scan for every message.
_DECAY_INTERVAL_SECONDS = 3600.0


@dataclass(slots=True)
class SessionIdentity:
    """Canonical user identity across channels."""

    user_id: str
    display_name: str = ""
    # channel_type -> channel_user_id
    channel_ids: Dict[str, str] = field(
        default_factory=dict,
    )


@dataclass(slots=True)
class SessionMessage:
    """A single message within a session."""

    role: str  # "user" | "assistant" | "system"
    content: str
    channel: str = ""
    timestamp: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Session:
    """A conversation session with cross-channel message history."""

    session_id: str = ""
    identity: Optional[SessionIdentity] = None
    messages: List[SessionMessage] = field(default_factory=list)
    created_at: float = 0.0
    last_activity: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def add_message(self, role: str, content: str, *, channel: str = "") -> None:
        self.messages.append(
            SessionMessage(
                role=role,
                content=content,
                channel=channel,
                timestamp=time.time(),
            )
        )
        self.last_activity = time.time()

    def to_dict(self) -> Dict[str, Any]:
        """Serialize the session into the public API representation."""
        identity = self.identity
        return {
            "session_id": self.session_id,
            "user_id": identity.user_id if identity else "",
            "display_name": identity.display_name if identity else "",
            "channel_ids": dict(identity.channel_ids) if identity else {},
            "messages": [
                {
                    "role": message.role,
                    "content": message.content,
                    "channel": message.channel,
                    "timestamp": message.timestamp,
                    "metadata": message.metadata,
                }
                for message in self.messages
            ],
            "created_at": self.created_at,
            "last_activity": self.last_activity,
            "metadata": self.metadata,
        }


def _db_locked(method):
    """Serialize operations on the connection shared by channel callbacks."""

    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._db_lock:
            return method(self, *args, **kwargs)

    return wrapped


class SessionStore:
    """SQLite-backed session persistence with consolidation and decay."""

    def __init__(
        self,
        db_path: Union[str, Path] = DEFAULT_CONFIG_DIR / "sessions.db",
        *,
        max_age_hours: float = 24.0,
        consolidation_threshold: int = 100,
    ) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db_lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        # WAL improves concurrent reader/writer behavior and foreign keys keep
        # session_messages tied to real sessions.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._max_age_hours = max_age_hours
        self._consolidation_threshold = consolidation_threshold
        # ``None`` means "never swept by this instance"; a real timestamp would
        # make the first ``get_or_create`` wait an hour before cleaning up.
        self._last_decay: Optional[float] = None
        self._create_tables()

    def _create_tables(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id    TEXT PRIMARY KEY,
                user_id       TEXT,
                display_name  TEXT DEFAULT '',
                channel_ids   TEXT DEFAULT '{}',
                created_at    REAL,
                last_activity REAL,
                metadata      TEXT DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS session_messages (
                id         INTEGER PRIMARY KEY,
                session_id TEXT NOT NULL,
                role       TEXT NOT NULL,
                content    TEXT NOT NULL,
                channel    TEXT DEFAULT '',
                timestamp  REAL,
                metadata   TEXT DEFAULT '{}',
                FOREIGN KEY (session_id) REFERENCES sessions(session_id)
            );
            CREATE INDEX IF NOT EXISTS idx_messages_session
                ON session_messages(session_id);
            CREATE INDEX IF NOT EXISTS idx_sessions_user
                ON sessions(user_id);
        """)
        self._conn.commit()

    @_db_locked
    def maybe_decay(self, *, force: bool = False) -> int:
        """Run :meth:`decay`, but at most once per ``_DECAY_INTERVAL_SECONDS``.

        ``get_or_create`` is the sole entry point the channel bridge, the CLI
        and the HTTP server share, so it is the natural heartbeat. Throttling
        keeps a chatty channel from issuing a ``DELETE`` scan per message while
        still guaranteeing that idle rows are eventually removed.

        Parameters
        ----------
        force:
            Run even if the interval has not elapsed. Tests and explicit
            maintenance calls use this; production does not.

        Returns
        -------
        int
            Number of sessions removed by this call (0 when throttled).
        """
        now = time.time()
        if (
            not force
            and self._last_decay is not None
            and now - self._last_decay < _DECAY_INTERVAL_SECONDS
        ):
            return 0
        self._last_decay = now
        return self.decay()

    @_db_locked
    def get_or_create(
        self,
        user_id: str,
        *,
        channel: str = "",
        channel_user_id: str = "",
        display_name: str = "",
    ) -> Session:
        """Get existing session for user or create a new one."""
        # Expired sessions used to be replaced here while their rows stayed
        # behind, so nothing ever reclaimed them. Any activity now triggers the
        # sweep (hourly at most).
        self.maybe_decay()

        row = self._conn.execute(
            "SELECT session_id, user_id, display_name,"
            " channel_ids, created_at, last_activity,"
            " metadata "
            "FROM sessions WHERE user_id = ?"
            " ORDER BY last_activity DESC LIMIT 1",
            (user_id,),
        ).fetchone()

        if row:
            session_id = row[0]
            # Check age
            age_hours = (time.time() - (row[5] or 0)) / 3600
            if age_hours > self._max_age_hours:
                # Remove the expired row instead of only ignoring it. It used to
                # be left behind forever; the periodic sweep in ``maybe_decay``
                # would eventually catch it, but the session we are replacing
                # right now must not wait for that.
                self._delete_session(session_id)
                # Session expired, create new
                return self._create_session(
                    user_id,
                    channel,
                    channel_user_id,
                    display_name,
                )

            channel_ids = json.loads(row[3]) if row[3] else {}
            if channel and channel_user_id:
                channel_ids[channel] = channel_user_id
                self._conn.execute(
                    "UPDATE sessions SET channel_ids = ?,"
                    " last_activity = ?"
                    " WHERE session_id = ?",
                    (json.dumps(channel_ids), time.time(), session_id),
                )
                self._conn.commit()

            # Load messages
            messages = self._load_messages(session_id)

            return Session(
                session_id=session_id,
                identity=SessionIdentity(
                    user_id=row[1],
                    display_name=row[2] or display_name,
                    channel_ids=channel_ids,
                ),
                messages=messages,
                created_at=row[4] or 0.0,
                last_activity=row[5] or 0.0,
                metadata=json.loads(row[6]) if row[6] else {},
            )

        return self._create_session(user_id, channel, channel_user_id, display_name)

    def _create_session(
        self,
        user_id: str,
        channel: str,
        channel_user_id: str,
        display_name: str,
    ) -> Session:
        session_id = uuid.uuid4().hex[:16]
        now = time.time()
        channel_ids = {channel: channel_user_id} if channel and channel_user_id else {}
        self._conn.execute(
            "INSERT INTO sessions (session_id, user_id,"
            " display_name, channel_ids,"
            " created_at, last_activity) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, user_id, display_name, json.dumps(channel_ids), now, now),
        )
        self._conn.commit()
        return Session(
            session_id=session_id,
            identity=SessionIdentity(
                user_id=user_id,
                display_name=display_name,
                channel_ids=channel_ids,
            ),
            created_at=now,
            last_activity=now,
        )

    @_db_locked
    def save_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        channel: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Persist a message to a session."""
        self._conn.execute(
            "INSERT INTO session_messages"
            " (session_id, role, content,"
            " channel, timestamp, metadata) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                session_id,
                role,
                content,
                channel,
                time.time(),
                json.dumps(metadata or {}),
            ),
        )
        self._conn.execute(
            "UPDATE sessions SET last_activity = ? WHERE session_id = ?",
            (time.time(), session_id),
        )
        self._conn.commit()

        # Check if consolidation is needed
        count = self._conn.execute(
            "SELECT COUNT(*) FROM session_messages WHERE session_id = ?",
            (session_id,),
        ).fetchone()[0]
        if count > self._consolidation_threshold:
            self._consolidate(session_id, threshold=self._consolidation_threshold)

    @staticmethod
    def _one_line(text: str, limit: int) -> str:
        """Collapse whitespace and bound one message to a single summary line."""
        flat = " ".join(text.split())
        if len(flat) <= limit:
            return flat
        return flat[: max(limit - 1, 0)].rstrip() + "…"

    def _render_summary(self, old_messages: List[SessionMessage]) -> str:
        """Render the messages about to be deleted as a bounded trace.

        There is no model in this class, so this cannot paraphrase. It keeps one
        line per discarded message, in order, and states how many lines the
        budget forced it to drop. Previously only the first ten messages were
        kept (100 characters each) and the rest of the discarded half was
        deleted without a trace.
        """
        lines: List[str] = []
        for msg in old_messages:
            body = msg.content
            if msg.role == "system" and body.startswith(_SUMMARY_HEADER):
                # Fold an earlier summary in at its original position instead of
                # nesting it, so a second consolidation stops truncating the
                # history the first one preserved.
                lines.extend(line for line in body.splitlines()[1:] if line.strip())
            else:
                lines.append(
                    f"[{msg.role}] {self._one_line(body, _SUMMARY_ENTRY_CHARS)}"
                )

        # Drop the oldest lines first: the retained recent half continues from
        # the tail, so those lines are the least useful for context. The count is
        # reported rather than hidden.
        total = sum(len(line) + 1 for line in lines)
        dropped = 0
        while lines and total > _SUMMARY_TOTAL_CHARS:
            total -= len(lines.pop(0)) + 1
            dropped += 1

        header = _SUMMARY_HEADER
        if dropped:
            header += f" ({dropped} earlier line(s) omitted for space)"
        return header + "\n" + "\n".join(lines)

    @_db_locked
    def consolidate(self, session_id: str) -> None:
        """Summarize the oldest half and keep the recent half verbatim.

        The summary is a bounded, loss-reporting trace of *every* discarded
        message (see :meth:`_render_summary`), not a sample of the first ten.
        """
        self._consolidate(session_id, threshold=self._consolidation_threshold // 2)

    def _consolidate(self, session_id: str, *, threshold: int) -> None:
        with self._conn:
            # Reserve the writer slot before reading IDs so a separate store
            # cannot consolidate the same rows between selection and deletion.
            self._conn.execute("BEGIN IMMEDIATE")
            rows = self._conn.execute(
                "SELECT id, role, content, COALESCE(timestamp, 0) "
                "FROM session_messages WHERE session_id = ? "
                "ORDER BY COALESCE(timestamp, 0) ASC, id ASC",
                (session_id,),
            ).fetchall()
            if len(rows) <= threshold or len(rows) < 2:
                return

            split = len(rows) // 2
            old_rows = rows[:split]
            old_messages = [
                SessionMessage(role=role, content=content)
                for _, role, content, _ in old_rows
            ]
            summary = self._render_summary(old_messages)

            self._conn.executemany(
                "DELETE FROM session_messages WHERE id = ?",
                ((row[0],) for row in old_rows),
            )
            # Keep the summary before the first retained message even if the
            # oldest and retained rows have the same recorded timestamp.
            summary_ts = min(old_rows[0][3], math.nextafter(rows[split][3], -math.inf))
            self._conn.execute(
                "INSERT INTO session_messages"
                " (session_id, role, content, channel, timestamp)"
                " VALUES (?, 'system', ?, '', ?)",
                (session_id, summary, summary_ts),
            )

    def _delete_session(self, session_id: str) -> None:
        """Delete one session and its messages (does not commit)."""
        self._conn.execute(
            "DELETE FROM session_messages WHERE session_id = ?",
            (session_id,),
        )
        self._conn.execute(
            "DELETE FROM sessions WHERE session_id = ?",
            (session_id,),
        )

    @_db_locked
    def decay(self, max_age_hours: Optional[float] = None) -> int:
        """Remove sessions older than ``max_age_hours``. Returns count removed.

        Production reaches this through :meth:`maybe_decay` (called from
        ``get_or_create``); before that wiring, the method had no caller and
        expired rows accumulated forever.
        """
        age = self._max_age_hours if max_age_hours is None else max_age_hours
        cutoff = time.time() - (age * 3600)
        cur = self._conn.execute(
            "SELECT session_id FROM sessions WHERE last_activity < ?",
            (cutoff,),
        )
        session_ids = [row[0] for row in cur.fetchall()]
        for sid in session_ids:
            self._delete_session(sid)
        self._conn.commit()
        return len(session_ids)

    @_db_locked
    def link_channel(self, session_id: str, channel: str, channel_user_id: str) -> None:
        """Link a channel identity to an existing session."""
        row = self._conn.execute(
            "SELECT channel_ids FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if row:
            channel_ids = json.loads(row[0]) if row[0] else {}
            channel_ids[channel] = channel_user_id
            self._conn.execute(
                "UPDATE sessions SET channel_ids = ? WHERE session_id = ?",
                (json.dumps(channel_ids), session_id),
            )
            self._conn.commit()

    @_db_locked
    def get(self, session_id: str) -> Optional[Session]:
        """Return one session with its messages, or ``None`` if absent."""
        row = self._conn.execute(
            "SELECT session_id, user_id, display_name,"
            " channel_ids, created_at, last_activity, metadata "
            "FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            return None
        channel_ids = json.loads(row[3]) if row[3] else {}
        metadata = json.loads(row[6]) if row[6] else {}
        return Session(
            session_id=row[0],
            identity=SessionIdentity(
                user_id=row[1] or "",
                display_name=row[2] or "",
                channel_ids=channel_ids,
            ),
            messages=self._load_messages(row[0]),
            created_at=row[4] or 0.0,
            last_activity=row[5] or 0.0,
            metadata=metadata,
        )

    @_db_locked
    def delete(self, session_id: str) -> bool:
        """Delete one session and its messages. Returns ``True`` if it existed."""
        row = self._conn.execute(
            "SELECT 1 FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if row is None:
            return False
        self._delete_session(session_id)
        self._conn.commit()
        return True

    @_db_locked
    def list_sessions(
        self,
        *,
        active_only: bool = True,
        limit: int = 50,
        include_messages: bool = False,
    ) -> List[Session]:
        """List sessions, optionally filtering to active only."""
        sql = (
            "SELECT session_id, user_id, display_name,"
            " channel_ids, created_at, last_activity,"
            " metadata FROM sessions"
        )
        params: list = []
        if active_only:
            cutoff = time.time() - (self._max_age_hours * 3600)
            sql += " WHERE last_activity >= ?"
            params.append(cutoff)
        sql += " ORDER BY last_activity DESC LIMIT ?"
        params.append(limit)

        rows = self._conn.execute(sql, params).fetchall()
        sessions = []
        for row in rows:
            sessions.append(
                Session(
                    session_id=row[0],
                    identity=SessionIdentity(
                        user_id=row[1] or "",
                        display_name=row[2] or "",
                        channel_ids=json.loads(row[3]) if row[3] else {},
                    ),
                    messages=(
                        self._load_messages(row[0]) if include_messages else []
                    ),
                    created_at=row[4] or 0.0,
                    last_activity=row[5] or 0.0,
                    metadata=json.loads(row[6]) if row[6] else {},
                )
            )
        return sessions

    def _load_messages(self, session_id: str) -> List[SessionMessage]:
        rows = self._conn.execute(
            "SELECT role, content, channel, timestamp, metadata "
            # Ties on ``timestamp`` (the clock only steps every ~15.6 ms on
            # Windows) are broken by ``id``, the insertion order, so replay order
            # is stable and the summary stays before the first retained message.
            "FROM session_messages WHERE session_id = ? "
            "ORDER BY COALESCE(timestamp, 0) ASC, id ASC",
            (session_id,),
        ).fetchall()
        return [
            SessionMessage(
                role=row[0],
                content=row[1],
                channel=row[2] or "",
                timestamp=row[3] or 0.0,
                metadata=json.loads(row[4]) if row[4] else {},
            )
            for row in rows
        ]

    @_db_locked
    def close(self) -> None:
        self._conn.close()


__all__ = ["Session", "SessionIdentity", "SessionMessage", "SessionStore"]
