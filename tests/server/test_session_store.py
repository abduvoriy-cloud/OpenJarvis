"""Tests for channel session store."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from openjarvis.server.session_store import SessionStore


@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as tmpdir:
        s = SessionStore(db_path=str(Path(tmpdir) / "sessions.db"))
        yield s
        s.close()


class TestGetOrCreate:
    def test_creates_new_session(self, store):
        session = store.get_or_create("user123", "twilio")
        assert session["sender_id"] == "user123"
        assert session["channel_type"] == "twilio"
        assert session["conversation_history"] == []
        assert session["preferred_notification_channel"] is None
        assert session["pending_response"] is None

    def test_returns_existing_session(self, store):
        store.get_or_create("user123", "twilio")
        store.append_message("user123", "twilio", "user", "hello")
        session = store.get_or_create("user123", "twilio")
        assert len(session["conversation_history"]) == 1

    def test_separate_sessions_per_channel(self, store):
        store.get_or_create("user123", "twilio")
        store.get_or_create("user123", "slack")
        store.append_message("user123", "twilio", "user", "hello via sms")
        twilio_session = store.get_or_create("user123", "twilio")
        slack_session = store.get_or_create("user123", "slack")
        assert len(twilio_session["conversation_history"]) == 1
        assert len(slack_session["conversation_history"]) == 0


class TestAppendMessage:
    def test_appends_message(self, store):
        store.get_or_create("user1", "slack")
        store.append_message("user1", "slack", "user", "hi")
        store.append_message("user1", "slack", "assistant", "hello!")
        session = store.get_or_create("user1", "slack")
        assert len(session["conversation_history"]) == 2
        assert session["conversation_history"][0] == {
            "role": "user",
            "content": "hi",
        }
        assert session["conversation_history"][1] == {
            "role": "assistant",
            "content": "hello!",
        }

    def test_concurrent_appends_from_separate_stores_keep_both_messages(
        self, tmp_path, monkeypatch
    ):
        """Concurrent read-modify-write appends must not overwrite each other."""
        import sqlite3
        import threading

        db_path = str(tmp_path / "sessions.db")
        seed = SessionStore(db_path=db_path)
        seed.get_or_create("user1", "slack")
        seed.close()

        first_read = threading.Event()
        release_first_read = threading.Event()
        original_connect = sqlite3.connect

        class ControlledConnection(sqlite3.Connection):
            def execute(self, sql, parameters=(), /):
                if "SELECT conversation_history" in sql and not first_read.is_set():
                    first_read.set()
                    assert release_first_read.wait(timeout=5)
                return super().execute(sql, parameters)

        def connect(*args, **kwargs):
            kwargs["factory"] = ControlledConnection
            return original_connect(*args, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", connect)
        stores = [SessionStore(db_path=db_path), SessionStore(db_path=db_path)]
        errors = []

        def append(store, content):
            try:
                store.append_message("user1", "slack", "user", content)
            except Exception as exc:  # noqa: BLE001 - capture race symptoms
                errors.append(exc)

        first = threading.Thread(target=append, args=(stores[0], "first"))
        second = threading.Thread(target=append, args=(stores[1], "second"))
        first.start()
        assert first_read.wait(timeout=5)
        second.start()
        release_first_read.set()
        first.join(timeout=5)
        second.join(timeout=5)

        assert errors == []
        assert not first.is_alive()
        assert not second.is_alive()
        for store in stores:
            store.close()
        check = SessionStore(db_path=db_path)
        history = check.get_or_create("user1", "slack")["conversation_history"]
        check.close()
        assert {message["content"] for message in history} == {"first", "second"}

    def test_caps_history_at_max_turns(self, store):
        store.get_or_create("user1", "slack")
        for i in range(25):
            store.append_message("user1", "slack", "user", f"msg {i}")
        session = store.get_or_create("user1", "slack")
        assert len(session["conversation_history"]) == 20
        assert session["conversation_history"][0]["content"] == "msg 5"


class TestNotificationPreference:
    def test_set_and_get(self, store):
        store.get_or_create("user1", "twilio")
        store.set_notification_preference("user1", "twilio", "slack")
        session = store.get_or_create("user1", "twilio")
        assert session["preferred_notification_channel"] == "slack"


class TestPendingResponse:
    def test_set_and_get(self, store):
        store.get_or_create("user1", "twilio")
        store.set_pending_response("user1", "twilio", "full long response text here")
        session = store.get_or_create("user1", "twilio")
        assert session["pending_response"] == "full long response text here"

    def test_clear_pending(self, store):
        store.get_or_create("user1", "twilio")
        store.set_pending_response("user1", "twilio", "some text")
        store.clear_pending_response("user1", "twilio")
        session = store.get_or_create("user1", "twilio")
        assert session["pending_response"] is None


class TestExpireSessions:
    def test_expire_clears_old_history(self, store):
        store.get_or_create("user1", "twilio")
        store.append_message("user1", "twilio", "user", "old message")
        # Force the updated_at to be old
        store._db.execute(
            "UPDATE channel_sessions SET updated_at = datetime('now', '-25 hours')"
        )
        store._db.commit()
        store.expire_sessions(max_age_hours=24)
        session = store.get_or_create("user1", "twilio")
        assert session["conversation_history"] == []

    def test_expiry_keeps_the_durable_notification_preference(self, store):
        """Only conversation state is aged out; where to notify is not."""
        store.get_or_create("user1", "twilio")
        store.set_notification_preference("user1", "twilio", "slack")
        store._db.execute(
            "UPDATE channel_sessions SET updated_at = datetime('now', '-25 hours')"
        )
        store._db.commit()

        store.expire_sessions(max_age_hours=24)

        session = store.get_or_create("user1", "twilio")
        assert session["conversation_history"] == []
        assert session["preferred_notification_channel"] == "slack"

    def test_get_or_create_sweeps_idle_history(self, tmp_path):
        """``expire_sessions`` had no production caller; this wires it.

        A fresh store instance is what the server has on startup, and its first
        ``get_or_create`` - the first inbound message - must clean up.
        """
        db = str(tmp_path / "sessions.db")
        first = SessionStore(db_path=db)
        first.get_or_create("user1", "twilio")
        first.append_message("user1", "twilio", "user", "old message")
        first._db.execute(
            "UPDATE channel_sessions SET updated_at = datetime('now', '-48 hours')"
        )
        first._db.commit()
        first.close()

        second = SessionStore(db_path=db)
        try:
            session = second.get_or_create("user1", "twilio")
        finally:
            second.close()

        assert session["conversation_history"] == []

    def test_the_sweep_is_throttled_but_forceable(self, store):
        store.get_or_create("user1", "twilio")  # first call sets the clock
        store.append_message("user1", "twilio", "user", "recent message")
        store._db.execute(
            "UPDATE channel_sessions SET updated_at = datetime('now', '-48 hours')"
        )
        store._db.commit()

        assert store.maybe_expire() == 0  # throttled
        assert store.get_or_create("user1", "twilio")["conversation_history"] != []
        assert store.maybe_expire(force=True) == 1
        assert store.get_or_create("user1", "twilio")["conversation_history"] == []

class TestLastActiveChannel:
    def test_returns_most_recent(self, store):
        store.get_or_create("user1", "twilio")
        store.get_or_create("user1", "slack")
        store.append_message("user1", "slack", "user", "latest")
        result = store.get_last_active_channel("user1")
        assert result == "slack"

    def test_returns_none_for_unknown_user(self, store):
        assert store.get_last_active_channel("nobody") is None

    def test_same_second_ties_route_to_the_truly_latest_channel(self, store):
        """``updated_at`` is second-resolution, so ties must not misroute.

        Before the fix the reply went to whichever tied row SQLite returned,
        which was not necessarily the channel the user had just spoken on.

        The tie is forced rather than hoped for. This test used to append three
        messages and assert SQLite had stamped them all in the same second; under
        a loaded parallel run three appends can straddle a second boundary and the
        test failed on its own precondition, which says nothing about the fix. The
        rows are therefore pinned to one timestamp explicitly, so the *only* thing
        that can order them is ``last_active_seq`` — exactly the mechanism under
        test. Pinning them to ``datetime('now')`` keeps the following "later
        activity wins" assertions meaningful, because a new append is stamped at
        or after that value and must still win on sequence.
        """
        for ch in ("telegram", "discord", "slack"):
            store.get_or_create("user1", ch)
        for channel, text in (("telegram", "a"), ("discord", "b"), ("slack", "c")):
            store.append_message("user1", channel, "user", text)

        with store._db:
            store._db.execute(
                "UPDATE channel_sessions SET updated_at = datetime('now') "
                "WHERE sender_id='user1'"
            )

        stamps = {
            r[0]
            for r in store._db.execute(
                "SELECT updated_at FROM channel_sessions WHERE sender_id='user1'"
            )
        }
        assert len(stamps) == 1, "the rows must share one second to test the tie"
        assert store.get_last_active_channel("user1") == "slack"

        # A later activity on another channel must take over immediately.
        store.append_message("user1", "telegram", "user", "d")
        assert store.get_last_active_channel("user1") == "telegram"
        store.set_pending_response("user1", "discord", "reply")
        assert store.get_last_active_channel("user1") == "discord"

    def test_new_channel_counts_as_activity(self, store):
        store.get_or_create("user1", "telegram")
        store.get_or_create("user1", "slack")
        assert store.get_last_active_channel("user1") == "slack"

    def test_legacy_database_without_sequence_column_migrates(self, tmp_path):
        """An existing DB predates ``last_active_seq``; opening it must upgrade it."""
        import sqlite3

        legacy = tmp_path / "legacy.db"
        conn = sqlite3.connect(legacy)
        conn.executescript(
            """
            CREATE TABLE channel_sessions (
                sender_id TEXT NOT NULL,
                channel_type TEXT NOT NULL,
                conversation_history TEXT NOT NULL DEFAULT '[]',
                preferred_notification_channel TEXT,
                pending_response TEXT,
                created_at TIMESTAMP DEFAULT (datetime('now')),
                updated_at TIMESTAMP DEFAULT (datetime('now')),
                PRIMARY KEY (sender_id, channel_type));
            """
        )
        conn.execute(
            "INSERT INTO channel_sessions (sender_id, channel_type)"
            " VALUES ('u2', 'telegram')"
        )
        conn.commit()
        conn.close()

        upgraded = SessionStore(db_path=str(legacy))
        try:
            columns = {
                r[1]
                for r in upgraded._db.execute("PRAGMA table_info(channel_sessions)")
            }
            assert "last_active_seq" in columns
            assert upgraded.get_last_active_channel("u2") == "telegram"
            upgraded.get_or_create("u2", "discord")
            upgraded.append_message("u2", "discord", "user", "hi")
            assert upgraded.get_last_active_channel("u2") == "discord"
        finally:
            upgraded.close()


class TestInMemoryDatabase:
    """``:memory:`` is a SQLite sentinel, not a path — it must not be created.

    ``secure_create`` treats it as a filename, which fails outright on Windows
    (``:`` is illegal there) and litters the working directory elsewhere.
    """

    def test_in_memory_store_is_usable(self):
        s = SessionStore(db_path=":memory:")
        try:
            session = s.get_or_create("user1", "twilio")
            assert session["sender_id"] == "user1"
        finally:
            s.close()

    def test_in_memory_store_creates_no_file(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        before = set(tmp_path.iterdir())
        s = SessionStore(db_path=":memory:")
        try:
            assert set(tmp_path.iterdir()) == before
            assert not (tmp_path / ":memory:").exists()
        finally:
            s.close()


def test_file_store_uses_wal_and_foreign_keys(store):
    mode = store._db.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"
    fk = store._db.execute("PRAGMA foreign_keys").fetchone()[0]
    assert fk == 1
