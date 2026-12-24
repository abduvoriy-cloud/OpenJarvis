"""Project contexts for persistent memory.

A *project* is a named, durable scope, so a decision about "the API" cannot be
recalled while working on a different repository. Every remembered record may
carry a ``project`` slug; recall filters on it and records written with no
project stay globally visible.

The registry is a small JSON document next to the fact store, guarded by the
same cross-process lock the fact store uses (two ``jarvis`` processes may run
at once and both may register a project). Slugs are deliberately restricted to
``[a-z0-9._-]``: the slug is echoed by the CLI and matched exactly, so hidden
whitespace or path separators would make one project indistinguishable from
another in output.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from openjarvis.core.paths import get_config_dir
from openjarvis.memory.store import _cross_process_lock

logger = logging.getLogger(__name__)

#: A slug is an exact-match key, so it may not contain whitespace or separators.
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class ProjectSlugError(ValueError):
    """Raised for a slug that cannot be used as an exact-match project key."""


def normalize_slug(slug: str) -> str:
    """Return *slug* lowercased, or raise :class:`ProjectSlugError`."""
    text = (slug or "").strip().lower()
    if not _SLUG_RE.match(text):
        raise ProjectSlugError(
            "A project slug must be 1-64 characters of a-z, 0-9, '.', '_' or '-', "
            f"and start alphanumeric; got {slug!r}"
        )
    return text


@dataclass(slots=True)
class Project:
    """One named memory scope."""

    slug: str
    name: str = ""
    description: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def label(self) -> str:
        return self.name or self.slug


def default_projects_path() -> Path:
    return get_config_dir() / "memory_projects.json"


class ProjectStore:
    """Durable project registry (JSON, atomic writes, cross-process locked)."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._path = (
            Path(path).expanduser() if path is not None else default_projects_path()
        )

    @property
    def path(self) -> Path:
        return self._path

    def _lock_path(self) -> Path:
        return self._path.with_suffix(self._path.suffix + ".lock")

    # -- persistence --------------------------------------------------------

    def _load(self) -> Dict[str, Project]:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError:
            logger.warning("Could not read project registry at %s", self._path)
            return {}
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            # A hand-edited or truncated registry must not take memory down; the
            # records it referenced still exist and simply stop being scoped.
            logger.warning("Project registry is not valid JSON; treating it as empty")
            return {}
        if not isinstance(parsed, dict):
            return {}
        projects: Dict[str, Project] = {}
        for slug, entry in parsed.items():
            if not isinstance(entry, dict):
                continue
            try:
                key = normalize_slug(slug)
            except ProjectSlugError:
                continue
            projects[key] = Project(
                slug=key,
                name=str(entry.get("name", "") or ""),
                description=str(entry.get("description", "") or ""),
                created_at=float(entry.get("created_at", 0.0) or 0.0),
                updated_at=float(entry.get("updated_at", 0.0) or 0.0),
            )
        return projects

    def _flush(self, projects: Dict[str, Project]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {slug: asdict(project) for slug, project in sorted(projects.items())},
            ensure_ascii=False,
            indent=2,
        )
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

    # -- API ---------------------------------------------------------------

    def list(self) -> List[Project]:
        projects = self._load()
        return [projects[slug] for slug in sorted(projects)]

    def get(self, slug: str) -> Optional[Project]:
        return self._load().get(normalize_slug(slug))

    def add(
        self,
        slug: str,
        *,
        name: str = "",
        description: str = "",
        update: bool = False,
    ) -> Project:
        """Register *slug*; without ``update`` an existing project is returned."""
        key = normalize_slug(slug)
        now = time.time()
        with _cross_process_lock(self._lock_path()):
            projects = self._load()
            existing = projects.get(key)
            if existing is not None and not update:
                return existing
            if existing is None:
                project = Project(
                    slug=key,
                    name=(name or "").strip() or key,
                    description=(description or "").strip(),
                    created_at=now,
                    updated_at=now,
                )
            else:
                project = Project(
                    slug=key,
                    name=(name or "").strip() or existing.name,
                    description=(
                        description.strip() if description.strip() else existing.description
                    ),
                    created_at=existing.created_at or now,
                    updated_at=now,
                )
            projects[key] = project
            self._flush(projects)
        return project

    def touch(self, slug: str, *, at: float | None = None) -> bool:
        """Record activity on *slug* without creating it. Returns True if known."""
        key = normalize_slug(slug)
        moment = time.time() if at is None else float(at)
        with _cross_process_lock(self._lock_path()):
            projects = self._load()
            project = projects.get(key)
            if project is None:
                return False
            project.updated_at = max(project.updated_at, moment)
            self._flush(projects)
        return True

    def remove(self, slug: str) -> bool:
        """Forget a project definition. Records are untouched (never delete data)."""
        key = normalize_slug(slug)
        with _cross_process_lock(self._lock_path()):
            projects = self._load()
            if key not in projects:
                return False
            del projects[key]
            self._flush(projects)
        return True


def resolve_project(
    requested: str,
    *,
    store: ProjectStore | None = None,
    records: Any = (),
) -> str:
    """Return the project scope a write should use, or ``""`` for global.

    Explicit ``requested`` wins. Otherwise a single known project is inferred
    (so a one-project install does not need ``--project`` on every command);
    with several projects the caller must say which, because guessing would put
    a fact where it cannot be recalled.
    """
    if requested:
        return normalize_slug(requested)
    registry = store or ProjectStore()
    known = [project.slug for project in registry.list()]
    if len(known) == 1:
        return known[0]
    seen = {
        str(getattr(record, "project", "") or "")
        for record in records
        if getattr(record, "project", "")
    }
    if len(seen) == 1:
        return next(iter(seen))


__all__ = [
    "Project",
    "ProjectSlugError",
    "ProjectStore",
    "default_projects_path",
    "normalize_slug",
    "resolve_project",
]
