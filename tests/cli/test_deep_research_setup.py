"""Tests for the deep-research-setup CLI command."""

from __future__ import annotations

import gzip
import sqlite3
from pathlib import Path

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _create_fake_notes_db(db_path: Path) -> None:
    """Create a minimal Apple Notes SQLite database."""
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE ZICCLOUDSYNCINGOBJECT (
            Z_PK INTEGER PRIMARY KEY,
            ZTITLE TEXT,
            ZTITLE1 TEXT,
            ZMODIFICATIONDATE REAL,
            ZIDENTIFIER TEXT,
            ZNOTE INTEGER
        );
        CREATE TABLE ZICNOTEDATA (
            Z_PK INTEGER PRIMARY KEY,
            ZDATA BLOB,
            ZNOTE INTEGER
        );
    """)
    content = gzip.compress(b"Test note about meetings")
    conn.execute(
        "INSERT INTO ZICCLOUDSYNCINGOBJECT VALUES "
        "(1, NULL, 'Test Note', 694310400.0, 'n1', 1)"
    )
    conn.execute("INSERT INTO ZICNOTEDATA VALUES (1, ?, 1)", (content,))
    conn.commit()
    conn.close()


def _create_fake_imessage_db(db_path: Path) -> None:
    """Create a minimal iMessage SQLite database."""
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
        CREATE TABLE chat (
            ROWID INTEGER PRIMARY KEY,
            chat_identifier TEXT, display_name TEXT
        );
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
        CREATE TABLE message (
            ROWID INTEGER PRIMARY KEY, text TEXT, handle_id INTEGER,
            date INTEGER, is_from_me INTEGER
        );
    """)
    conn.execute("INSERT INTO handle VALUES (1, '+15551234567')")
    conn.execute("INSERT INTO chat VALUES (1, '+15551234567', 'Test Chat')")
    conn.execute("INSERT INTO chat_message_join VALUES (1, 1)")
    conn.execute(
        "INSERT INTO message VALUES (1, 'Hello from test', 1, 694310400000000000, 0)"
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_detect_local_sources(tmp_path: Path) -> None:
    """Auto-detection finds Apple Notes and iMessage when DBs exist."""
    from openjarvis.cli.deep_research_setup_cmd import detect_local_sources

    notes_db = tmp_path / "NoteStore.sqlite"
    imessage_db = tmp_path / "chat.db"
    _create_fake_notes_db(notes_db)
    _create_fake_imessage_db(imessage_db)

    sources = detect_local_sources(
        notes_db_path=notes_db,
        imessage_db_path=imessage_db,
        obsidian_vault_path=None,
    )
    ids = [s["connector_id"] for s in sources]
    assert "apple_notes" in ids
    assert "imessage" in ids


def test_detect_skips_missing_sources(tmp_path: Path) -> None:
    """Auto-detection skips sources whose files don't exist."""
    from openjarvis.cli.deep_research_setup_cmd import detect_local_sources

    sources = detect_local_sources(
        notes_db_path=tmp_path / "nonexistent.sqlite",
        imessage_db_path=tmp_path / "nonexistent.db",
        obsidian_vault_path=None,
    )
    assert len(sources) == 0


def test_detect_includes_obsidian_when_vault_exists(tmp_path: Path) -> None:
    """Auto-detection includes Obsidian when vault path exists."""
    from openjarvis.cli.deep_research_setup_cmd import detect_local_sources

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("# Hello")

    sources = detect_local_sources(
        notes_db_path=tmp_path / "nonexistent.sqlite",
        imessage_db_path=tmp_path / "nonexistent.db",
        obsidian_vault_path=vault,
    )
    ids = [s["connector_id"] for s in sources]
    assert "obsidian" in ids


def test_ingest_sources(tmp_path: Path) -> None:
    """ingest_sources connects and ingests documents into KnowledgeStore."""
    from openjarvis.cli.deep_research_setup_cmd import (
        detect_local_sources,
        ingest_sources,
    )
    from openjarvis.connectors.store import KnowledgeStore

    notes_db = tmp_path / "NoteStore.sqlite"
    _create_fake_notes_db(notes_db)

    sources = detect_local_sources(
        notes_db_path=notes_db,
        imessage_db_path=tmp_path / "nonexistent.db",
        obsidian_vault_path=None,
    )

    db_path = tmp_path / "knowledge.db"
    state_db = str(tmp_path / "sync_state.db")
    store = KnowledgeStore(str(db_path))
    total = ingest_sources(sources, store, state_db=state_db)

    assert total > 0
    assert store.count() > 0
    store.close()


def test_detect_token_sources_finds_connected(tmp_path: Path) -> None:
    """detect_token_sources finds sources with valid credential files."""
    from openjarvis.cli.deep_research_setup_cmd import detect_token_sources

    connectors_dir = tmp_path / "connectors"
    connectors_dir.mkdir()
    (connectors_dir / "slack.json").write_text('{"token": "xoxb-test"}')
    (connectors_dir / "notion.json").write_text('{"token": "ntn_test"}')

    sources = detect_token_sources(connectors_dir=connectors_dir)
    ids = [s["connector_id"] for s in sources]
    assert "slack" in ids
    assert "notion" in ids


def test_detect_token_sources_skips_empty(tmp_path: Path) -> None:
    """detect_token_sources skips files with empty or invalid JSON."""
    from openjarvis.cli.deep_research_setup_cmd import detect_token_sources

    connectors_dir = tmp_path / "connectors"
    connectors_dir.mkdir()
    (connectors_dir / "slack.json").write_text("{}")
    (connectors_dir / "notion.json").write_text("invalid json")

    sources = detect_token_sources(connectors_dir=connectors_dir)
    assert len(sources) == 0


def test_detect_token_sources_empty_dir(tmp_path: Path) -> None:
    """detect_token_sources returns empty list when no credential files exist."""
    from openjarvis.cli.deep_research_setup_cmd import detect_token_sources

    connectors_dir = tmp_path / "connectors"
    connectors_dir.mkdir()

    sources = detect_token_sources(connectors_dir=connectors_dir)
    assert len(sources) == 0


def test_detect_token_sources_reads_encrypted_credentials(tmp_path: Path) -> None:
    """Encrypted connector credentials are detected and plaintext stays off disk."""
    from openjarvis.cli.deep_research_setup_cmd import detect_token_sources
    from openjarvis.core.credentials import save_secret_json

    connectors_dir = tmp_path / "connectors"
    connectors_dir.mkdir()
    creds = connectors_dir / "slack.json"
    save_secret_json(creds, {"token": "xoxb-synthetic-encrypted"})

    assert "xoxb-synthetic-encrypted" not in creds.read_text(encoding="utf-8")
    sources = detect_token_sources(connectors_dir=connectors_dir)
    assert [s["connector_id"] for s in sources] == ["slack"]


def test_detect_token_sources_reads_keyring_entries(
    tmp_path: Path, monkeypatch
) -> None:
    """Keyring markers and keyring-only entries both count as connected."""
    from openjarvis.cli.deep_research_setup_cmd import detect_token_sources
    from openjarvis.core import credentials as credentials_module
    from openjarvis.core.credentials import save_secret_json

    class FakeKeyring:
        def __init__(self) -> None:
            self.data: dict[tuple[str, str], str] = {}

        def get_password(self, service: str, username: str) -> str | None:
            return self.data.get((service, username))

        def set_password(self, service: str, username: str, value: str) -> None:
            self.data[(service, username)] = value

        def delete_password(self, service: str, username: str) -> None:
            self.data.pop((service, username), None)

    fake = FakeKeyring()
    monkeypatch.setattr(
        credentials_module, "_keyring_backend", lambda: fake
    )
    connectors_dir = tmp_path / "connectors"
    connectors_dir.mkdir()
    slack = connectors_dir / "slack.json"
    notion = connectors_dir / "notion.json"
    save_secret_json(slack, {"token": "xoxb-synthetic-keyring"})
    save_secret_json(notion, {"token": "ntn_synthetic_keyring"})

    # Marker file exists after a normal keyring save.
    assert slack.exists()
    # A keyring-only entry (for example after the marker was removed) is
    # still recognized.
    notion.unlink()
    assert not notion.exists()

    sources = detect_token_sources(connectors_dir=connectors_dir)
    assert {s["connector_id"] for s in sources} == {"slack", "notion"}


def test_prompt_connect_sources_recognizes_keyring_only_entries(
    tmp_path: Path, monkeypatch
) -> None:
    """The interactive prompt must not ask to reconnect keyring-only sources."""
    from openjarvis.cli import deep_research_setup_cmd as module
    from openjarvis.core import credentials as credentials_module
    from openjarvis.core.credentials import save_secret_json

    class FakeKeyring:
        def __init__(self) -> None:
            self.data: dict[tuple[str, str], str] = {}

        def get_password(self, service: str, username: str) -> str | None:
            return self.data.get((service, username))

        def set_password(self, service: str, username: str, value: str) -> None:
            self.data[(service, username)] = value

        def delete_password(self, service: str, username: str) -> None:
            self.data.pop((service, username), None)

    fake = FakeKeyring()
    monkeypatch.setattr(
        credentials_module, "_keyring_backend", lambda: fake
    )
    connectors_dir = tmp_path / "connectors"
    connectors_dir.mkdir()
    creds = connectors_dir / "slack.json"
    save_secret_json(creds, {"token": "xoxb-synthetic-prompt"})
    creds.unlink()

    monkeypatch.setattr(module, "DEFAULT_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(
        module,
        "_TOKEN_SOURCES",
        [
            {
                "connector_id": "slack",
                "display_name": "Slack",
                "creds_file": "slack.json",
                "prompt_label": "Bot token",
            }
        ],
    )

    def fail_confirm(*_args, **_kwargs):
        raise AssertionError("prompted even though keyring credentials exist")

    monkeypatch.setattr(module.click, "confirm", fail_confirm)

    import io

    from rich.console import Console

    buf = io.StringIO()
    console = Console(file=buf, width=200, no_color=True)
    assert module._prompt_connect_sources(console) == []
    assert "All token sources already connected." in buf.getvalue()


def _render(content: str, sources: list[str]) -> str:
    """Run the research printer against a fake result and return the text."""
    import io

    from rich.console import Console

    from openjarvis.cli.deep_research_setup_cmd import _print_agent_result

    buf = io.StringIO()
    console = Console(file=buf, width=200, no_color=True)
    result = type(
        "Result",
        (),
        {"content": content, "metadata": {"sources": sources}},
    )()
    _print_agent_result(console, result)
    return buf.getvalue()


def test_research_output_keeps_bracketed_words() -> None:
    """Agent text and source names are data, not Rich markup.

    Measured on this host, Rich deletes almost every bracketed word (`[note]`,
    `[draft]`, `[completed]`), so an unescaped printer silently rewrites a
    research answer that cites anything other than `[1]`-style markers.
    """
    out = _render(
        "The filing says [note] and [draft] differ; see [1].",
        ["report [final].pdf"],
    )
    assert "[note]" in out
    assert "[draft]" in out
    assert "[1]" in out
    assert "[final]" in out


def test_research_output_without_sources_prints_no_header() -> None:
    out = _render("plain answer", [])
    assert "plain answer" in out
    assert "Sources:" not in out
