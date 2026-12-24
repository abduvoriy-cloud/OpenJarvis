"""Strictly read-only SQLite access for diagnostics.

Existing OpenJarvis stores create databases, directories and WAL sidecars in
their constructors.  A health snapshot must not do any of that: opening a
missing path must not create an empty database, and querying must not change
journal mode or schema.  This helper only opens existing files with SQLite URI
``mode=ro`` and reports a status instead of raising.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Sequence

from openjarvis.observability.redaction import redact_text

READONLY_STATUS_OK = "ok"
READONLY_STATUS_NOT_PRESENT = "not_present"
READONLY_STATUS_ERROR = "error"


def readonly_query(
    db_path: str | Path,
    sql: str,
    params: Sequence[Any] = (),
    *,
    limit: int = 500,
) -> tuple[list[dict[str, Any]], str, str]:
    """Run a SELECT against an existing SQLite file without creating anything.

    Returns ``(rows, status, detail)`` where ``status`` is one of ``"ok"``,
    ``"not_present"`` or ``"error"``.  Never raises for a missing/corrupt/locked
    database; callers decide how to surface the status.
    """
    if not db_path or str(db_path) == ":memory:":
        return [], READONLY_STATUS_NOT_PRESENT, "no database file configured"
    path = Path(db_path).expanduser()
    try:
        if not path.is_file():
            return [], READONLY_STATUS_NOT_PRESENT, "database file does not exist"
        resolved = path.resolve()
        uri = resolved.as_uri() + "?mode=ro"
    except OSError as exc:
        return (
            [],
            READONLY_STATUS_ERROR,
            redact_text(f"{type(exc).__name__}: {exc}", max_length=160),
        )

    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        cursor = conn.execute(sql, tuple(params))
        rows: list[dict[str, Any]] = []
        for row in cursor.fetchmany(max(1, int(limit))):
            rows.append({key: row[key] for key in row.keys()})
        return rows, READONLY_STATUS_OK, ""
    except (sqlite3.Error, OSError) as exc:
        return (
            [],
            READONLY_STATUS_ERROR,
            redact_text(f"{type(exc).__name__}: {exc}", max_length=160),
        )
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


__all__ = [
    "READONLY_STATUS_ERROR",
    "READONLY_STATUS_NOT_PRESENT",
    "READONLY_STATUS_OK",
    "readonly_query",
]
