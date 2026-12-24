"""Persistent task store for the A2A server.

Without a path the server keeps tasks in process memory (the historical
behaviour). With a path, tasks survive a node restart so a peer can still
inspect or cancel tasks it submitted earlier.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from openjarvis.a2a.protocol import A2ATask


class A2ATaskStore:
    """SQLite-backed A2A task store."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, timeout=30.0, check_same_thread=False)
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS a2a_tasks (
                    id TEXT PRIMARY KEY,
                    state TEXT NOT NULL,
                    input TEXT NOT NULL,
                    output TEXT NOT NULL,
                    history TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def save(self, task: A2ATask) -> None:
        payload = task.to_dict()
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO a2a_tasks
                    (id, state, input, output, history, metadata, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload["id"],
                    payload["state"],
                    payload["input"],
                    payload["output"],
                    json.dumps(payload["history"], ensure_ascii=False),
                    json.dumps(payload["metadata"], ensure_ascii=False),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            self._conn.commit()

    def get(self, task_id: str) -> Optional[A2ATask]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, state, input, output, history, metadata "
                "FROM a2a_tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
        if not row:
            return None
        task_id_, state, input_text, output_text, history_json, metadata_json = row
        return A2ATask(
            task_id=task_id_,
            state=state,
            input_text=input_text,
            output_text=output_text,
            history=json.loads(history_json) if history_json else [],
            metadata=json.loads(metadata_json) if metadata_json else {},
        )

    def list(self) -> List[Dict[str, object]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, state, input, output, updated_at "
                "FROM a2a_tasks ORDER BY updated_at DESC"
            ).fetchall()
        return [
            {
                "id": row[0],
                "state": row[1],
                "input": row[2],
                "output": row[3],
                "updated_at": row[4],
            }
            for row in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._conn.close()


__all__ = ["A2ATaskStore"]
