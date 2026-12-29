"""Tests for session management (Phase 15.4)."""

from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from openjarvis.sessions.session import (
    Session,
    SessionIdentity,
    SessionStore,
)


class TestSession:
    def test_create_session(self):
        session = Session(session_id="s1")
        assert session.session_id == "s1"
        assert len(session.messages) == 0

    def test_add_message(self):
        session = Session(session_id="s1")
        session.add_message("user", "Hello")
        assert len(session.messages) == 1
        assert session.messages[0].role == "user"
        assert session.messages[0].content == "Hello"
        assert session.last_activity > 0


class TestSessionIdentity:
    def test_create_identity(self):
        identity = SessionIdentity(
            user_id="u1",
            display_name="Alice",
            channel_ids={"telegram": "t123"},
        )
        assert identity.user_id == "u1"
        assert identity.channel_ids["telegram"] == "t123"


class TestSessionStore:
    def _make_store(self, tmp_path, **kwargs):
        return SessionStore(db_path=tmp_path / "sessions.db", **kwargs)

    def test_create_session(self, tmp_path):
        store = self._make_store(tmp_path)
        session = store.get_or_create("user1", display_name="Alice")
        assert session.session_id != ""
        assert session.identity is not None
        assert session.identity.user_id == "user1"
        store.close()

    def test_get_existing_session(self, tmp_path):
        store = self._make_store(tmp_path)
        s1 = store.get_or_create("user1")
        s2 = store.get_or_create("user1")
        assert s1.session_id == s2.session_id
        store.close()

    def test_save_message(self, tmp_path):
        store = self._make_store(tmp_path)
        session = store.get_or_create("user1")
        store.save_message(session.session_id, "user", "Hello")
        store.save_message(session.session_id, "assistant", "Hi there!")

        # Reload session
        reloaded = store.get_or_create("user1")
        assert len(reloaded.messages) == 2
        assert reloaded.messages[0].content == "Hello"
        assert reloaded.messages[1].content == "Hi there!"
        store.close()

    def test_link_channel(self, tmp_path):
        store = self._make_store(tmp_path)
        session = store.get_or_create("user1")
        store.link_channel(session.session_id, "telegram", "t123")
        store.link_channel(session.session_id, "discord", "d456")

        reloaded = store.get_or_create("user1")
        assert reloaded.identity.channel_ids.get("telegram") == "t123"
        assert reloaded.identity.channel_ids.get("discord") == "d456"
        store.close()

    def test_session_expiry(self, tmp_path):
        store = self._make_store(tmp_path, max_age_hours=0.0001)  # ~0.36 seconds
        s1 = store.get_or_create("user1")
        time.sleep(0.5)
        s2 = store.get_or_create("user1")
        assert s1.session_id != s2.session_id
        store.close()

    def test_decay(self, tmp_path):
        store = self._make_store(tmp_path, max_age_hours=0.0001)
        store.get_or_create("user1")
        time.sleep(0.5)
        removed = store.decay()
        assert removed >= 1
        store.close()

    def test_list_sessions(self, tmp_path):
        store = self._make_store(tmp_path)
        store.get_or_create("user1")
        store.get_or_create("user2")
        sessions = store.list_sessions()
        assert len(sessions) == 2
        store.close()

    def test_get_returns_session_with_messages(self, tmp_path):
        store = self._make_store(tmp_path)
        session = store.get_or_create("user1")
        store.save_message(session.session_id, "user", "Hello")
        fetched = store.get(session.session_id)
        assert fetched is not None
        assert fetched.session_id == session.session_id
        assert fetched.identity is not None
        assert fetched.identity.user_id == "user1"
        assert [m.content for m in fetched.messages] == ["Hello"]
        assert store.get("missing") is None
        store.close()

    def test_list_sessions_can_include_messages(self, tmp_path):
        store = self._make_store(tmp_path)
        session = store.get_or_create("user1")
        store.save_message(session.session_id, "user", "Hello")
        listed = store.list_sessions(include_messages=True)
        assert len(listed) == 1
        assert [m.content for m in listed[0].messages] == ["Hello"]
        store.close()

    def test_delete_removes_session_and_messages(self, tmp_path):
        store = self._make_store(tmp_path)
        session = store.get_or_create("user1")
        store.save_message(session.session_id, "user", "Hello")
        assert store.delete(session.session_id) is True
        assert store.get(session.session_id) is None
        assert (
            store._conn.execute(
                "SELECT COUNT(*) FROM session_messages WHERE session_id = ?",
                (session.session_id,),
            ).fetchone()[0]
            == 0
        )
        assert store.delete(session.session_id) is False
        store.close()

    def test_to_dict_shape(self, tmp_path):
        store = self._make_store(tmp_path)
        session = store.get_or_create("user1", channel="cli", channel_user_id="c1")
        store.save_message(session.session_id, "user", "Hello", channel="cli")
        payload = store.get(session.session_id).to_dict()
        assert payload["session_id"] == session.session_id
        assert payload["user_id"] == "user1"
        assert payload["channel_ids"] == {"cli": "c1"}
        assert payload["messages"][0]["role"] == "user"
        assert payload["messages"][0]["content"] == "Hello"
        assert payload["messages"][0]["channel"] == "cli"
        assert "created_at" in payload and "last_activity" in payload
        store.close()

    def test_consolidation(self, tmp_path):
        from unittest.mock import patch

        now = time.time()
        with patch("openjarvis.sessions.session.time.time", return_value=now):
            store = self._make_store(tmp_path, consolidation_threshold=5)
            session = store.get_or_create("user1")
            for i in range(6):
                store.save_message(session.session_id, "user", f"msg {i}")

        reloaded = store.get_or_create("user1")
        assert len(reloaded.messages) == 4
        assert reloaded.messages[0].role == "system"
        assert "msg 0" in reloaded.messages[0].content
        assert "msg 2" in reloaded.messages[0].content
        assert [m.content for m in reloaded.messages[1:]] == [
            "msg 3",
            "msg 4",
            "msg 5",
        ]
        store.close()

    def test_consolidation_keeps_recent_half_when_timestamps_collide(
        self, tmp_path, monkeypatch
    ):
        """A tied clock must not delete the messages consolidation keeps.

        ``consolidate()`` used to delete ``timestamp <= oldest_ts`` of the
        oldest half. ``time.time()`` only advances every ~15.6 ms on Windows, so
        a burst shares one timestamp and that range matched every row —
        measured: 40 messages collapsed to a single summary line.
        """
        from openjarvis.sessions import session as session_mod

        store = self._make_store(tmp_path, consolidation_threshold=10_000)
        session = store.get_or_create("user1")
        monkeypatch.setattr(session_mod.time, "time", lambda: 1_700_000_000.0)
        for i in range(40):
            store.save_message(
                session.session_id, "user" if i % 2 == 0 else "assistant", f"m{i}"
            )

        before = store._load_messages(session.session_id)
        assert len({m.timestamp for m in before}) == 1, "the clock must be tied"

        store._consolidation_threshold = 0  # force consolidation
        store.consolidate(session.session_id)
        after = store._load_messages(session.session_id)

        # 40 messages -> summarise the oldest 20, keep the newest 20, and place
        # the summary before the retained half with an earlier timestamp.
        assert len(after) == 21
        assert after[0].role == "system"
        assert after[0].content.startswith("Session history summary:")
        assert [m.content for m in after[1:]] == [f"m{i}" for i in range(20, 40)]
        assert after[0].timestamp < after[1].timestamp
        store.close()

    def test_messages_replay_in_save_order_when_timestamps_collide(
        self, tmp_path, monkeypatch
    ):
        """History must follow insertion order, not a coarse timestamp."""
        from openjarvis.sessions import session as session_mod

        store = self._make_store(tmp_path, consolidation_threshold=10_000)
        session = store.get_or_create("user1")
        monkeypatch.setattr(session_mod.time, "time", lambda: 1_700_000_000.0)
        for i in range(12):
            store.save_message(session.session_id, "user", f"m{i}")

        assert [m.content for m in store._load_messages(session.session_id)] == [
            f"m{i}" for i in range(12)
        ]
        store.close()

    def test_consolidation_places_summary_before_kept_messages_and_repeats(
        self, tmp_path
    ):
        from unittest.mock import patch

        base = time.time() - 100.0
        ts = iter([base + i for i in range(30)])
        with patch(
            "openjarvis.sessions.session.time.time", side_effect=lambda: next(ts)
        ):
            store = self._make_store(tmp_path, consolidation_threshold=4)
            session = store.get_or_create("user1")
            for i in range(5):
                store.save_message(session.session_id, "user", f"msg {i}")

            reloaded = store.get_or_create("user1")
            assert len(reloaded.messages) == 4
            assert reloaded.messages[0].role == "system"
            assert reloaded.messages[0].timestamp < reloaded.messages[1].timestamp
            assert [m.content for m in reloaded.messages[1:]] == [
                "msg 2",
                "msg 3",
                "msg 4",
            ]

            store.save_message(session.session_id, "user", "msg 5")
            reloaded2 = store.get_or_create("user1")
            assert len(reloaded2.messages) == 4
            assert reloaded2.messages[0].role == "system"
            assert reloaded2.messages[0].timestamp < reloaded2.messages[1].timestamp
            assert [m.content for m in reloaded2.messages[1:]] == [
                "msg 3",
                "msg 4",
                "msg 5",
            ]
        store.close()

    def test_consolidation_rolls_back_when_summary_cannot_be_saved(self, tmp_path):
        store = SessionStore(tmp_path / "sessions.db", consolidation_threshold=10)
        session = store.get_or_create("test-user")
        messages = [f"message {i}" for i in range(6)]
        for text in messages:
            store.save_message(session.session_id, "user", text)
        store._conn.execute(
            "CREATE TEMP TRIGGER reject_summary BEFORE INSERT ON session_messages "
            "WHEN NEW.role = 'system' BEGIN SELECT RAISE(ABORT, 'fixture failure'); END"
        )

        with pytest.raises(sqlite3.IntegrityError, match="fixture failure"):
            store.consolidate(session.session_id)

        store.save_message(session.session_id, "user", "later message")
        store.close()
        reopened = SessionStore(tmp_path / "sessions.db")
        assert [m.content for m in reopened.get_or_create("test-user").messages] == [
            *messages,
            "later message",
        ]
        reopened.close()

    def test_consolidation_orders_summary_before_legacy_null_times(self, tmp_path):
        store = SessionStore(tmp_path / "sessions.db", consolidation_threshold=10)
        session = store.get_or_create("test-user")
        for i in range(6):
            store.save_message(session.session_id, "user", f"message {i}")
        with store._conn:
            store._conn.execute(
                "UPDATE session_messages SET timestamp = NULL WHERE session_id = ?",
                (session.session_id,),
            )

        store.consolidate(session.session_id)

        summary, *kept = store.get_or_create("test-user").messages
        assert summary.role == "system"
        assert [m.content for m in kept] == ["message 3", "message 4", "message 5"]
        store.close()

    def test_concurrent_saves_consolidate_only_once(self, tmp_path, monkeypatch):
        path = tmp_path / "sessions.db"
        first = SessionStore(path, consolidation_threshold=8)
        second = SessionStore(path, consolidation_threshold=8)
        session = first.get_or_create("test-user")
        for i in range(8):
            first.save_message(session.session_id, "user", f"message {i}")
        barrier = Barrier(2, timeout=5)

        def wait_for_both(consolidate):
            def run(session_id, *, threshold):
                barrier.wait()
                consolidate(session_id, threshold=threshold)

            return run

        for store in (first, second):
            monkeypatch.setattr(
                store, "_consolidate", wait_for_both(store._consolidate)
            )

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [
                    pool.submit(store.save_message, session.session_id, "user", text)
                    for store, text in ((first, "new first"), (second, "new second"))
                ]
                for result in results:
                    result.result()
            summary, *kept = first.get_or_create("test-user").messages
            assert summary.role == "system"
            kept_text = [message.content for message in kept]
            assert kept_text[:3] == ["message 5", "message 6", "message 7"]
            assert set(kept_text[3:]) == {"new first", "new second"}
        finally:
            first.close()
            second.close()

    def test_cross_channel_session(self, tmp_path):
        store = self._make_store(tmp_path)
        s1 = store.get_or_create("user1", channel="telegram", channel_user_id="t1")
        store.save_message(s1.session_id, "user", "From Telegram", channel="telegram")
        store.link_channel(s1.session_id, "discord", "d1")
        store.save_message(s1.session_id, "user", "From Discord", channel="discord")

        reloaded = store.get_or_create("user1")
        assert len(reloaded.messages) == 2
        assert reloaded.messages[0].channel == "telegram"
        assert reloaded.messages[1].channel == "discord"
        store.close()


class TestConsolidationSummary:
    """A summary must not silently discard most of the history it replaces.

    The old implementation kept the first ten discarded messages at 100
    characters each and deleted the rest of the old half without a trace.
    """

    def _store(self, tmp_path, **kwargs):
        return SessionStore(db_path=tmp_path / "sessions.db", **kwargs)

    def test_every_discarded_message_gets_a_line(self, tmp_path):
        store = self._store(tmp_path, consolidation_threshold=10_000)
        session = store.get_or_create("user1")
        for i in range(40):
            store.save_message(session.session_id, "user", f"m{i}")

        store._consolidation_threshold = 0
        store.consolidate(session.session_id)

        summary = store._load_messages(session.session_id)[0].content
        lines = summary.splitlines()
        # Old half is m0..m19; every one of them must be represented, in order.
        assert lines[0].startswith("Session history summary:")
        assert lines[1:] == [f"[user] m{i}" for i in range(20)]
        assert "omitted" not in summary
        store.close()

    def test_a_second_consolidation_keeps_the_first_summary(self, tmp_path):
        """Re-consolidation used to truncate the earlier summary to 100 chars."""
        store = self._store(tmp_path, consolidation_threshold=10_000)
        session = store.get_or_create("user1")
        for i in range(40):
            store.save_message(session.session_id, "user", f"m{i}")
        store._consolidation_threshold = 0
        store.consolidate(session.session_id)

        for i in range(40, 80):
            store.save_message(session.session_id, "user", f"m{i}")
        store.consolidate(session.session_id)

        summary = store._load_messages(session.session_id)[0].content
        assert "[user] m0" in summary.splitlines()
        assert "[user] m19" in summary.splitlines()
        store.close()

    def test_a_message_is_capped_per_entry_not_dropped(self, tmp_path):
        store = self._store(tmp_path, consolidation_threshold=10_000)
        session = store.get_or_create("user1")
        store.save_message(session.session_id, "user", "x" * 5_000)
        for i in range(19):
            store.save_message(session.session_id, "assistant", f"a{i}")

        store._consolidation_threshold = 0
        store.consolidate(session.session_id)

        summary = store._load_messages(session.session_id)[0].content
        lines = summary.splitlines()[1:]
        # The huge message is represented once, bounded, and the nine that came
        # after it are all still there (they were previously beyond the first
        # ten and vanished).
        assert len(lines) == 10
        assert lines[0].startswith("[user] x")
        assert len(lines[0]) <= 200 + len("[user] ")
        assert lines[1:] == [f"[assistant] a{i}" for i in range(9)]
        store.close()

    def test_dropped_lines_are_counted_in_the_header(self, tmp_path, monkeypatch):
        from openjarvis.sessions import session as session_mod

        monkeypatch.setattr(session_mod, "_SUMMARY_ENTRY_CHARS", 20)
        monkeypatch.setattr(session_mod, "_SUMMARY_TOTAL_CHARS", 100)
        store = self._store(tmp_path, consolidation_threshold=10_000)
        session = store.get_or_create("user1")
        for i in range(40):
            store.save_message(session.session_id, "user", f"message number {i}")

        store._consolidation_threshold = 0
        store.consolidate(session.session_id)

        summary = store._load_messages(session.session_id)[0].content
        lines = summary.splitlines()
        assert "earlier line(s) omitted for space" in lines[0]
        kept = len(lines) - 1
        dropped = 20 - kept
        assert dropped > 0
        assert f"{dropped} earlier line(s) omitted for space" in lines[0]
        # The survivors are the newest, adjacent to the retained recent half.
        assert lines[-1].endswith("message number 19")
        store.close()


class TestDecayIsWired:
    """``decay`` had no production caller, so expired rows lived forever."""

    def _store(self, tmp_path, **kwargs):
        return SessionStore(db_path=tmp_path / "sessions.db", **kwargs)

    def test_get_or_create_sweeps_stale_sessions(self, tmp_path):
        store = self._store(tmp_path, max_age_hours=24)
        store._conn.execute(
            "INSERT INTO sessions (session_id, user_id, display_name,"
            " channel_ids, created_at, last_activity, metadata)"
            " VALUES ('stale', 'ghost', '', '{}', 0, 0, '{}')"
        )
        store._conn.execute(
            "INSERT INTO session_messages (session_id, role, content,"
            " channel, timestamp, metadata)"
            " VALUES ('stale', 'user', 'old', '', 0, '{}')"
        )
        store._conn.commit()

        store.get_or_create("fresh")

        assert (
            store._conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE session_id = 'stale'"
            ).fetchone()[0]
            == 0
        )
        assert (
            store._conn.execute(
                "SELECT COUNT(*) FROM session_messages"
                " WHERE session_id = 'stale'"
            ).fetchone()[0]
            == 0
        )
        store.close()

    def test_replacing_an_expired_session_deletes_the_old_row(self, tmp_path):
        store = self._store(tmp_path, max_age_hours=0.0001)  # ~0.36 seconds
        first = store.get_or_create("user1")
        store.save_message(first.session_id, "user", "old chat")
        time.sleep(0.5)

        second = store.get_or_create("user1")

        assert second.session_id != first.session_id
        rows = store._conn.execute(
            "SELECT session_id FROM sessions WHERE user_id = 'user1'"
        ).fetchall()
        assert [row[0] for row in rows] == [second.session_id]
        assert (
            store._conn.execute(
                "SELECT COUNT(*) FROM session_messages WHERE session_id = ?",
                (first.session_id,),
            ).fetchone()[0]
            == 0
        )
        store.close()

    def test_the_sweep_is_throttled_but_forceable(self, tmp_path):
        store = self._store(tmp_path, max_age_hours=24)
        store.get_or_create("user1")  # first call sets the clock

        assert store.maybe_decay() == 0
        store._conn.execute(
            "INSERT INTO sessions (session_id, user_id, display_name,"
            " channel_ids, created_at, last_activity, metadata)"
            " VALUES ('stale', 'ghost', '', '{}', 0, 0, '{}')"
        )
        store._conn.commit()

        assert store.maybe_decay() == 0  # still throttled
        assert store.maybe_decay(force=True) == 1
        store.close()

    def test_sqlite_uses_wal_and_foreign_keys(self, tmp_path):
        store = self._store(tmp_path, max_age_hours=24)
        try:
            mode = store._conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert str(mode).lower() == "wal"
            fk = store._conn.execute("PRAGMA foreign_keys").fetchone()[0]
            assert fk == 1
        finally:
            store.close()
