"""Device registry and pairing for remote A2A nodes.

Each paired device receives its own random bearer token. Only the SHA-256 hash
is stored; the plaintext token is returned once at pairing time and cannot be
recovered later. Revoking a device invalidates its token immediately.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple


@dataclass
class Device:
    device_id: str
    name: str
    created_at: str
    last_seen_at: Optional[str]
    revoked: bool

    def to_dict(self) -> dict:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "created_at": self.created_at,
            "last_seen_at": self.last_seen_at,
            "revoked": self.revoked,
        }


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class DeviceRegistry:
    """SQLite-backed paired-device registry for an A2A node."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, timeout=30.0, check_same_thread=False)
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS a2a_devices (
                    device_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT,
                    revoked INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            self._conn.commit()

    def pair(self, name: str) -> Tuple[Device, str]:
        """Register a new device and return ``(device, token)`` once."""
        now = datetime.now(timezone.utc).isoformat()
        device_id = uuid.uuid4().hex[:12]
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._conn.execute(
                "INSERT INTO a2a_devices "
                "(device_id, name, token_hash, created_at, last_seen_at, revoked) "
                "VALUES (?, ?, ?, ?, NULL, 0)",
                (device_id, name.strip() or device_id, _hash_token(token), now),
            )
            self._conn.commit()
        return (
            Device(
                device_id=device_id,
                name=name.strip() or device_id,
                created_at=now,
                last_seen_at=None,
                revoked=False,
            ),
            token,
        )

    def authenticate(self, token: Optional[str]) -> bool:
        """Validate a device token and update its ``last_seen_at``."""
        if not token:
            return False
        token_hash = _hash_token(token)
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            row = self._conn.execute(
                "SELECT device_id FROM a2a_devices "
                "WHERE token_hash = ? AND revoked = 0",
                (token_hash,),
            ).fetchone()
            if not row:
                return False
            self._conn.execute(
                "UPDATE a2a_devices SET last_seen_at = ? WHERE device_id = ?",
                (now, row[0]),
            )
            self._conn.commit()
        return True

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE a2a_devices SET revoked = 1 WHERE device_id = ?",
                (device_id,),
            )
            self._conn.commit()
        return cur.rowcount > 0

    def list(self) -> List[Device]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT device_id, name, created_at, last_seen_at, revoked "
                "FROM a2a_devices ORDER BY created_at"
            ).fetchall()
        return [
            Device(
                device_id=row[0],
                name=row[1],
                created_at=row[2],
                last_seen_at=row[3],
                revoked=bool(row[4]),
            )
            for row in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._conn.close()


__all__ = ["Device", "DeviceRegistry"]
