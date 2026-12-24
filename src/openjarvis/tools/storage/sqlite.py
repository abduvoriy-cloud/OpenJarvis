"""SQLite/FTS5 memory backend — zero-dependency default."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from openjarvis.core.events import EventType, get_event_bus
from openjarvis.core.registry import MemoryRegistry
from openjarvis.tools.storage._query import lexical_query
from openjarvis.tools.storage._stubs import (
    MemoryBackend,
    MemoryBackendUnavailable,
    RetrievalResult,
    StoredDocument,
)
from openjarvis.tools.storage.lifecycle import (
    document_created_at,
    document_trust,
)

logger = logging.getLogger(__name__)

#: Key/value row in ``memory_schema`` that records the document-lifecycle
#: migration. Additive and idempotent: older code ignores the table entirely.
SCHEMA_VERSION_KEY = "documents_lifecycle_version"
SCHEMA_VERSION = "1"

#: The whole migration, applied at open time. It only adds an empty bookkeeping
#: table and an index -- no document, trust tier or timestamp is rewritten, so a
#: pre-migration database and a rolled-back database contain exactly the same
#: rows. The original ``created_at`` encoding (Julian day from Rust) stays
#: untouched; decoding is done by ``tools.storage.lifecycle``.
LIFECYCLE_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS memory_schema (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_documents_created_at ON documents(created_at);
"""


def _check_fts5(conn: sqlite3.Connection) -> bool:
    """Return True if the SQLite build includes FTS5."""
    try:
        opts = conn.execute("PRAGMA compile_options").fetchall()
        return any("FTS5" in o[0].upper() for o in opts)
    except sqlite3.Error:
        return False


@MemoryRegistry.register("sqlite")
class SQLiteMemory(MemoryBackend):
    """Full-text search memory backend using SQLite FTS5.

    Uses the built-in ``sqlite3`` module — no extra dependencies.
    """

    backend_id: str = "sqlite"

    def __init__(self, db_path: str | Path = "") -> None:
        if not db_path:
            from openjarvis.core.config import DEFAULT_CONFIG_DIR

            db_path = str(DEFAULT_CONFIG_DIR / "memory.db")

        self._db_path = str(db_path)

        from openjarvis._rust_bridge import get_rust_module

        # The Rust backend is mandatory and there is no Python fallback. When
        # the extension is missing from *this* venv, ``get_rust_module`` raises
        # ImportError; translate it into a clear, actionable error so callers
        # never degrade to a misleading "Failed to index path" or a silent
        # no-op (see #502).
        try:
            _rust = get_rust_module()
        except ImportError as exc:
            raise MemoryBackendUnavailable() from exc
        self._rust_impl = _rust.SQLiteMemory(self._db_path)
        self._conn = None  # type: ignore[assignment]

        # Apply the additive lifecycle migration at open time (#schema). A
        # failure here must not make an otherwise usable backend unopenable
        # (read-only media, a stale lock): retrieval still works, and the
        # lifecycle commands retry and report the real error when used.
        try:
            self.apply_document_lifecycle_schema()
        except (NotImplementedError, OSError, sqlite3.Error) as exc:
            logger.warning(
                "Document-lifecycle schema not applied to %s: %s "
                "(ageing/erasure will retry when used)",
                self._db_path,
                exc,
            )

    def _create_tables(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS documents (
                id       TEXT PRIMARY KEY,
                content  TEXT NOT NULL,
                source   TEXT NOT NULL DEFAULT '',
                metadata TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts
            USING fts5(
                content,
                source,
                tokenize='porter unicode61'
            );
        """)

    def store(
        self,
        content: str,
        *,
        source: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Persist *content* and return a unique document id."""
        meta_json = json.dumps(metadata) if metadata else None
        doc_id = self._rust_impl.store(content, source, meta_json)
        bus = get_event_bus()
        bus.publish(
            EventType.MEMORY_STORE,
            {
                "backend": self.backend_id,
                "doc_id": doc_id,
                "source": source,
            },
        )
        return doc_id

    def replace_source(
        self,
        source: str,
        documents: List[tuple[str, Optional[Dict[str, Any]]]],
    ) -> List[str]:
        """Atomically replace all documents associated with *source*."""
        payload = [
            (content, json.dumps(metadata) if metadata else None)
            for content, metadata in documents
        ]
        doc_ids = self._rust_impl.replace_source(source, payload)
        bus = get_event_bus()
        for doc_id in doc_ids:
            bus.publish(
                EventType.MEMORY_STORE,
                {
                    "backend": self.backend_id,
                    "doc_id": doc_id,
                    "source": source,
                },
            )
        return doc_ids

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 5,
        **kwargs: Any,
    ) -> List[RetrievalResult]:
        """Search via FTS5 MATCH with BM25 ranking — always via Rust backend."""
        if not query.strip():
            return []

        # The Rust layer ORs the query's tokens, so a function word such as
        # "the" matches any document that uses it. Measured: the bare query
        # "the" and "Find the latest Python release" both returned a note about
        # jasmine tea with memory.used=true. Drop function words first; if the
        # query had no topic left, nothing can be relevant to it.
        search = lexical_query(query)
        if not search:
            return []

        from openjarvis._rust_bridge import retrieval_results_from_json

        results = retrieval_results_from_json(
            self._rust_impl.retrieve(search, top_k),
        )
        bus = get_event_bus()
        bus.publish(
            EventType.MEMORY_RETRIEVE,
            {
                "backend": self.backend_id,
                "query": query,
                "num_results": len(results),
            },
        )
        return results

    def delete(self, doc_id: str) -> bool:
        """Delete a document by id — always via Rust backend."""
        return self._rust_impl.delete(doc_id)

    def clear(self) -> None:
        """Remove all stored documents — always via Rust backend."""
        self._rust_impl.clear()

    def count(self) -> int:
        """Return the number of stored documents — always via Rust backend."""
        return self._rust_impl.count()

    # -- document lifecycle (ageing / erasure) ------------------------------
    #
    # The Rust extension owns the schema and the write path, but it exposes no
    # query-by-age API and rebuilding the extension is not required to inspect
    # the same SQLite file. These methods therefore read through a short-lived
    # Python connection to the *same* database and, when they must delete, do it
    # in one SQLite transaction (documents + FTS rows together). WAL is enabled
    # by the Rust backend, so both connections see each other's committed work.
    # No new table of content is introduced, so a rollback cannot lose rows.

    def _resolve_db_path(self) -> str:
        """Mirror the Rust backend's leading-``~`` expansion."""
        raw = str(self._db_path)
        if not raw.startswith("~"):
            return raw
        home = os.environ.get("HOME") or os.environ.get("USERPROFILE")
        if not home:
            raise NotImplementedError(
                "Cannot resolve a '~' memory database path: neither HOME nor "
                "USERPROFILE is set."
            )
        return str(Path(home) / raw[1:].lstrip("/\\"))

    def _open_db(self) -> sqlite3.Connection:
        """Open a short-lived connection to the document database.

        Raises ``NotImplementedError`` (the same honest "this backend cannot do
        that" signal used by the ABC) when the database is in-memory or missing:
        a lifecycle command that silently reported "0 documents" against an
        invisible database would be worse than an error.
        """
        path = self._resolve_db_path()
        if path == ":memory:":
            raise NotImplementedError(
                "Document ageing and erasure need a file-backed SQLite database; "
                "this backend is in-memory, so the lifecycle commands cannot see "
                "its documents."
            )
        if not Path(path).exists():
            raise NotImplementedError(
                f"Document lifecycle needs an existing database file at {path!r}; "
                "index a document first."
            )
        conn = sqlite3.connect(path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _apply_schema(conn: sqlite3.Connection) -> None:
        # A very old database could predate ``created_at``; no amount of
        # migration can invent an age for existing rows, and REST's DEFAULT
        # would not apply to future Rust inserts after ADD COLUMN. Refuse
        # clearly (the CLI reports it, construction only warns) instead of
        # letting the SELECT raise a raw sqlite error later.
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(documents)").fetchall()
        }
        if "created_at" not in columns:
            raise NotImplementedError(
                "This document database has no created_at column, so it predates "
                "document ageing; refusing to guess ages or delete anything."
            )
        with conn:
            conn.executescript(LIFECYCLE_SCHEMA_DDL)
            conn.execute(
                "INSERT OR IGNORE INTO memory_schema (key, value, updated_at) "
                "VALUES (?, ?, ?)",
                (SCHEMA_VERSION_KEY, SCHEMA_VERSION, time.time()),
            )

    def apply_document_lifecycle_schema(self) -> None:
        """Apply the additive, idempotent document-lifecycle migration.

        Safe to call repeatedly and on a database created by any earlier
        version: it adds an empty ``memory_schema`` table and an index on
        ``documents.created_at``. It never rewrites content, metadata, trust or
        timestamps, so it can be rolled back without data loss.
        """
        conn = self._open_db()
        try:
            self._apply_schema(conn)
        finally:
            conn.close()

    @staticmethod
    def _iter_documents(
        conn: sqlite3.Connection,
    ) -> Iterator[tuple[int, StoredDocument]]:
        """Yield ``(rowid, StoredDocument)`` in storage order.

        ``rowid`` is the key the FTS index uses. It is selected alongside the
        public fields so deletion can target exactly the row that was previewed
        even when a legacy/hand-edited row has a NULL ``id`` (SQLite allows that
        for a non-INTEGER primary key).
        """
        cursor = conn.execute(
            "SELECT rowid AS doc_rowid, id, content, source, metadata, created_at "
            "FROM documents ORDER BY rowid"
        )
        try:
            while True:
                batch = cursor.fetchmany(256)
                if not batch:
                    return
                for row in batch:
                    yield (
                        int(row["doc_rowid"]),
                        StoredDocument(
                            id=row["id"] or "",
                            content=row["content"] or "",
                            source=row["source"] or "",
                            trust=document_trust(row["metadata"]),
                            created_at=document_created_at(row["created_at"]),
                        ),
                    )
        finally:
            cursor.close()

    @staticmethod
    def _delete_documents(
        conn: sqlite3.Connection, rows: List[tuple[int, StoredDocument]]
    ) -> None:
        """Delete documents and their FTS rows in one transaction.

        FTS5 rows are keyed by the ``documents`` rowid, so the FTS delete is
        driven by the same rowid before the document row disappears. Both
        statements run inside one transaction: a failure leaves neither half
        applied. The ``id``/``rowid`` pair is matched together so a rowid
        reused by a concurrent insert cannot delete a different document.
        """
        with conn:
            for rowid, document in rows:
                conn.execute(
                    "DELETE FROM documents_fts WHERE rowid = ? AND EXISTS "
                    "(SELECT 1 FROM documents WHERE rowid = ? "
                    "AND COALESCE(id, '') = ?)",
                    (rowid, rowid, document.id),
                )
                conn.execute(
                    "DELETE FROM documents WHERE rowid = ? "
                    "AND COALESCE(id, '') = ?",
                    (rowid, document.id),
                )

    def list_documents(
        self, *, limit: Optional[int] = None
    ) -> List[StoredDocument]:
        """Return stored documents with trust and interpreted age."""
        if limit is not None and limit <= 0:
            return []
        conn = self._open_db()
        try:
            self._apply_schema(conn)
            documents: List[StoredDocument] = []
            for _rowid, document in self._iter_documents(conn):
                documents.append(document)
                if limit is not None and len(documents) >= limit:
                    break
            return documents
        finally:
            conn.close()

    def forget_documents(
        self, query: str, *, dry_run: bool = False
    ) -> List[StoredDocument]:
        """Remove documents whose content contains *query* (case-insensitive).

        Only document **content** is searched, mirroring fact erasure: a source
        path or metadata label is not a deletion selector. A blank query raises
        ``ValueError`` instead of matching every document.
        """
        needle = (query or "").strip().lower()
        if not needle:
            raise ValueError("forget_documents() requires a non-empty query")

        conn = self._open_db()
        try:
            self._apply_schema(conn)
            matched = [
                (rowid, document)
                for rowid, document in self._iter_documents(conn)
                if needle in document.content.lower()
            ]
            if matched and not dry_run:
                self._delete_documents(conn, matched)
            return [document for _rowid, document in matched]
        finally:
            conn.close()

    def expire_documents(
        self,
        *,
        ttl_seconds: float,
        now: Optional[float] = None,
        dry_run: bool = False,
    ) -> List[StoredDocument]:
        """Remove ``auto`` documents older than *ttl_seconds*.

        The fail-safes mirror fact ageing: only ``trust == "auto"`` expires,
        documents whose timestamp cannot be interpreted are preserved, the
        cutoff is exclusive, and a non-positive TTL raises instead of meaning
        "everything".
        """
        ttl = float(ttl_seconds)
        if ttl <= 0:
            raise ValueError(
                f"expire_documents() requires a positive ttl_seconds, got "
                f"{ttl_seconds!r}"
            )
        moment = time.time() if now is None else float(now)
        cutoff = moment - ttl

        # Imported here so this module does not pull the fact-memory package
        # (and its file-locking imports) into every storage backend import.
        from openjarvis.memory.store import TRUST_AUTO

        conn = self._open_db()
        try:
            self._apply_schema(conn)
            doomed = [
                (rowid, document)
                for rowid, document in self._iter_documents(conn)
                if document.created_at is not None
                and document.created_at < cutoff
                and (document.trust or "").strip().lower() == TRUST_AUTO
            ]
            if doomed and not dry_run:
                self._delete_documents(conn, doomed)
            return [document for _rowid, document in doomed]
        finally:
            conn.close()

    @staticmethod
    def _preservable_metadata(raw: Any) -> Optional[Dict[str, Any]]:
        """Return *raw* metadata as a dict, or ``None`` if it cannot be kept.

        An absent/empty blob is ``{}`` (nothing to preserve). Valid JSON that is
        not an object, or text that is not JSON at all, returns ``None`` so the
        retag path leaves the row untouched rather than discarding a field it
        cannot understand.
        """
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return {}
        if isinstance(raw, dict):
            return dict(raw)
        if not isinstance(raw, str):
            return None
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def retag_documents(self, *, dry_run: bool = False) -> List[StoredDocument]:
        """Fill in a missing trust tier on legacy documents.

        ``jarvis memory index`` used to store chunks without a ``trust`` tier,
        and strict recall (``allow_legacy=False``) drops untiered content, so
        those chunks were written and never recalled. This re-scans each
        untiered document's stored **content** with the writer's own classifier
        and records ``auto`` (scanner-clean) or ``untrusted`` (flagged).

        Only a missing/blank tier is filled. An existing ``auto``/``trusted``/
        ``untrusted`` value is never overwritten, content and ``created_at`` are
        untouched, and metadata that is not a JSON object is skipped rather than
        flattened. Returned documents carry the new tier (or, in a dry run, the
        proposed tier) in ``trust``.
        """
        from openjarvis.memory.store import classify_document_trust

        conn = self._open_db()
        try:
            self._apply_schema(conn)
            cursor = conn.execute(
                "SELECT rowid AS doc_rowid, id, content, source, metadata, "
                "created_at FROM documents ORDER BY rowid"
            )
            pending: List[tuple[int, str, Dict[str, Any], StoredDocument]] = []
            try:
                for row in cursor.fetchall():
                    metadata = self._preservable_metadata(row["metadata"])
                    if metadata is None or document_trust(metadata) != "":
                        continue
                    content = row["content"] or ""
                    tier = classify_document_trust(content)
                    metadata["trust"] = tier
                    pending.append(
                        (
                            int(row["doc_rowid"]),
                            row["id"] or "",
                            metadata,
                            StoredDocument(
                                id=row["id"] or "",
                                content=content,
                                source=row["source"] or "",
                                trust=tier,
                                created_at=document_created_at(row["created_at"]),
                            ),
                        )
                    )
            finally:
                cursor.close()

            if pending and not dry_run:
                with conn:
                    for rowid, doc_id, metadata, _document in pending:
                        conn.execute(
                            "UPDATE documents SET metadata = ? "
                            "WHERE rowid = ? AND COALESCE(id, '') = ?",
                            (json.dumps(metadata), rowid, doc_id),
                        )
            return [document for _rowid, _doc_id, _metadata, document in pending]
        finally:
            conn.close()

    def close(self) -> None:
        """Close the database connection."""
        pass


__all__ = ["SQLiteMemory"]
