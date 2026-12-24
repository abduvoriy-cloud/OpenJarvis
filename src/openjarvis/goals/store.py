"""Durable JSON store for Mission 14 goals, milestones, plans and focus sessions.

The store follows the existing local persistence architecture used by the
project registry and memory stores: one JSON document under the configured
OpenJarvis home, protected by the same cross-process lock, written atomically
through a temporary file plus ``os.replace``.  Before replacing an existing
document the previous bytes are copied to ``<path>.bak`` so a bad write can be
recovered; the document itself is never silently rewritten on read.

Schema migrations are explicit and additive: unknown future/older sections are
preserved, missing sections receive their empty defaults and the schema version
is bumped only when :meth:`GoalStore.migrate` is called (or during a normal
write after loading an older schema version).  No user data is overwritten.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

from openjarvis.core.paths import get_config_dir
from openjarvis.memory.store import _cross_process_lock

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
_SECTIONS = (
    "goals",
    "milestones",
    "proposals",
    "daily_plans",
    "progress_events",
    "focus_sessions",
    "task_overrides",
)


class GoalStoreError(RuntimeError):
    """The goal store could not be read or written safely."""


def default_goals_path() -> Path:
    return get_config_dir() / "goals.json"


def _empty_document() -> Dict[str, Any]:
    document: Dict[str, Any] = {"schema_version": SCHEMA_VERSION}
    for section in _SECTIONS:
        document[section] = {}
    document["audit"] = []
    return document


class GoalStore:
    """Durable goal execution store (JSON, atomic writes, cross-process lock)."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._path = (
            Path(path).expanduser() if path is not None else default_goals_path()
        )

    @property
    def path(self) -> Path:
        return self._path

    @property
    def backup_path(self) -> Path:
        return self._path.with_suffix(self._path.suffix + ".bak")

    def _lock_path(self) -> Path:
        return self._path.with_suffix(self._path.suffix + ".lock")

    # -- parsing / migration ------------------------------------------------

    def _parse(self, raw: str) -> Optional[Dict[str, Any]]:
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return None
        if not isinstance(parsed, dict):
            return None
        return parsed

    def _migrate_document(self, parsed: Dict[str, Any]) -> Dict[str, Any]:
        """Return an additive, validated document; never drop unknown keys."""
        migrated = copy.deepcopy(parsed)
        version = migrated.get("schema_version")
        try:
            version_number = int(version or 0)
        except (TypeError, ValueError):
            version_number = 0
        for section in _SECTIONS:
            if not isinstance(migrated.get(section), dict):
                migrated[section] = {}
        if not isinstance(migrated.get("audit"), list):
            migrated["audit"] = []
        if version_number < SCHEMA_VERSION:
            migrated["schema_version"] = SCHEMA_VERSION
            migrated["migrated_from"] = version_number
        else:
            migrated.setdefault("schema_version", version_number)
        return migrated

    def _load(self) -> Dict[str, Any]:
        raw: Optional[str] = None
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _empty_document()
        except OSError as exc:
            raise GoalStoreError(f"Could not read goal store at {self._path}: {exc}") from exc
        parsed = self._parse(raw)
        if parsed is None:
            # Try the last known-good backup before giving up; never overwrite
            # the corrupt primary document on a read.
            backup = self.backup_path
            try:
                backup_raw = backup.read_text(encoding="utf-8")
                parsed_backup = self._parse(backup_raw)
            except OSError:
                parsed_backup = None
            if parsed_backup is not None:
                logger.warning(
                    "Goal store %s is not valid JSON; recovered from backup %s",
                    self._path,
                    backup,
                )
                parsed = parsed_backup
            else:
                raise GoalStoreError(
                    f"Goal store {self._path} is not valid JSON and no readable "
                    "backup exists; the file was left untouched"
                )
        return self._migrate_document(parsed)

    def _flush(self, document: Dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True)
        # Preserve the previous document as a recoverable backup (best effort).
        try:
            if self._path.exists():
                previous = self._path.read_bytes()
                fd, bak_name = tempfile.mkstemp(
                    dir=str(self._path.parent),
                    prefix=self._path.name + ".",
                    suffix=".bak.tmp",
                )
                try:
                    with os.fdopen(fd, "wb") as handle:
                        handle.write(previous)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(bak_name, self.backup_path)
                except BaseException:
                    try:
                        os.unlink(bak_name)
                    except OSError:
                        pass
                    raise
        except OSError:
            logger.warning("Could not refresh goal store backup at %s", self.backup_path)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._path.parent), prefix=self._path.name + ".", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    # -- public API ---------------------------------------------------------

    def exists(self) -> bool:
        return self._path.exists()

    def read(self) -> Dict[str, Any]:
        """Return a read-only snapshot of the durable document."""
        with _cross_process_lock(self._lock_path()):
            return self._load()

    @contextmanager
    def transaction(self) -> Iterator[Dict[str, Any]]:
        """Atomic read-modify-write; changes flush only on normal exit."""
        with _cross_process_lock(self._lock_path()):
            document = self._load()
            yield document
            self._flush(document)

    def migrate(self) -> Dict[str, Any]:
        """Explicitly migrate the on-disk document to the current schema."""
        with self.transaction() as document:
            return {
                "path": str(self._path),
                "schema_version": document.get("schema_version", SCHEMA_VERSION),
                "sections": {name: len(document.get(name) or {}) for name in _SECTIONS},
            }

    def backup(self, destination: str | Path | None = None) -> str:
        """Write a recoverable copy of the current document; returns its path."""
        document = self.read()
        if destination is not None:
            target = Path(destination).expanduser()
        else:
            target = self.path.with_suffix(
                self.path.suffix + f".backup-{int(time.time())}"
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return str(target)


__all__ = ["GoalStore", "GoalStoreError", "SCHEMA_VERSION", "default_goals_path"]
