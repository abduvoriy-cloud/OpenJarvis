"""Shared read-only workspace authorization and bounded filesystem helpers.

Every workspace tool is deny-by-default: it may only touch paths inside the
explicitly configured ``security.allowed_dirs`` roots.  There is deliberately
no ambient working-directory fallback and no ``allow_read_anywhere`` escape
hatch here.  The helpers centralize canonicalization, symlink/reparse-point
rejection, sensitive-path filtering, bounded traversal, handle-bound reads, and
denial recording so all workspace tools enforce the same policy.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import stat
import threading
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, List, Optional, Sequence

from openjarvis.core.types import ToolResult
from openjarvis.security.file_policy import is_sensitive_file
from openjarvis.security.types import WorkspaceAuditRecord
from openjarvis.security.workspace_audit import (
    AUDIT_FAILED,
    AUDIT_NOT_CONFIGURED,
    AUDIT_RECORDED,
    AUDIT_UNAVAILABLE,
    EVENT_ALLOWED,
    EVENT_DENIED,
    EVENT_RECEIPT_LINKED,
    EVENT_REQUESTED,
    AuditWriteResult,
    WorkspaceAuditSink,
    denial_event_name,
    resolve_workspace_audit_sink,
    root_identifier,
    sink_for_logger,
    workspace_identifier,
)
from openjarvis.tools._paths import resolve_allowed_dirs, validate_allowed_dirs
from openjarvis.tools._safe_file_write import open_contained_file

logger = logging.getLogger(__name__)

# Hard safety ceilings.  Callers may request smaller values, never larger ones.
MAX_LIST_ENTRIES_DEFAULT = 200
MAX_LIST_ENTRIES_LIMIT = 1000
MAX_SEARCH_RESULTS_DEFAULT = 100
MAX_SEARCH_RESULTS_LIMIT = 500
MAX_SEARCH_FILES_DEFAULT = 5000
MAX_SEARCH_FILES_LIMIT = 20000
MAX_READ_BYTES_DEFAULT = 262_144
MAX_READ_BYTES_LIMIT = 1_048_576
MAX_READ_LINES_DEFAULT = 2000
MAX_READ_LINES_LIMIT = 10_000
MAX_WALK_DEPTH_LIMIT = 10

#: Generated, dependency, VCS, and cache directories that are not useful to a
#: workspace model and can be enormous.  They are skipped during traversal.
EXCLUDED_DIR_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".bzr",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        "node_modules",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        ".cache",
        ".idea",
        ".vscode",
        ".next",
        ".nuxt",
        ".parcel-cache",
        ".turbo",
        "dist",
        "build",
        "target",
        "coverage",
        "htmlcov",
        "vendor",
        "bower_components",
        ".gradle",
        ".dart_tool",
        "Pods",
    }
)

#: Directories that commonly hold credentials or private keys.  They are
#: excluded from listing, search, reading, and analysis.
SENSITIVE_DIR_NAMES = frozenset(
    {
        ".ssh",
        ".aws",
        ".gnupg",
        ".gpg",
        ".kube",
        ".azure",
        ".docker",
        ".terraform",
        ".secrets",
        "secrets",
        "secret",
        "private_keys",
    }
)

_REPARSE_POINT = 0x0400


class AccessDenied(PermissionError):
    """A workspace request was refused by policy before it could run."""

    def __init__(self, message: str, *, reason: str = "permission_denied") -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class DenialRecord:
    """One bounded, content-free record of a refused workspace access."""

    timestamp: float
    tool: str
    requested: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "tool": self.tool,
            "requested": self.requested,
            "reason": self.reason,
        }


_DENIAL_LOG: deque[DenialRecord] = deque(maxlen=512)
_DENIAL_LOCK = threading.Lock()


def record_workspace_denial(tool: str, requested: Any, reason: str) -> DenialRecord:
    """Record a denied workspace access attempt in a bounded process log."""
    text = ""
    if isinstance(requested, (str, os.PathLike)):
        try:
            text = os.fspath(requested)
        except TypeError:
            text = str(requested)
    text = text.replace("\r", " ").replace("\n", " ").strip()[:240]
    record = DenialRecord(
        timestamp=time.time(),
        tool=str(tool)[:80],
        requested=text,
        reason=str(reason)[:240],
    )
    with _DENIAL_LOCK:
        _DENIAL_LOG.append(record)
    logger.warning(
        "Workspace access denied: tool=%s reason=%s path=%s",
        record.tool,
        record.reason,
        record.requested,
    )
    return record


def denied_access_attempts() -> tuple[DenialRecord, ...]:
    """Return a snapshot of recorded workspace denials (oldest first)."""
    with _DENIAL_LOCK:
        return tuple(_DENIAL_LOG)


def clear_denied_access_log() -> None:
    """Clear the in-process denial log.  Intended for tests and diagnostics."""
    with _DENIAL_LOCK:
        _DENIAL_LOG.clear()


def is_link_or_reparse_point(path: Path) -> bool:
    """Return True for a symlink, junction, or other reparse point."""
    try:
        result = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(result.st_mode):
        return True
    attributes = getattr(result, "st_file_attributes", 0)
    return bool(attributes & _REPARSE_POINT)


def is_sensitive_workspace_path(path: Path) -> bool:
    """Return True if *path* is a sensitive file or lives under a secrets dir."""
    try:
        if is_sensitive_file(path):
            return True
    except Exception:
        # Fail closed if policy evaluation itself fails.
        return True
    try:
        parts = path.parts
    except Exception:
        return True
    for part in parts:
        if part.lower() in SENSITIVE_DIR_NAMES:
            return True
    return False


def _norm(path: os.PathLike[str] | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _is_within(path: os.PathLike[str] | str, root: os.PathLike[str] | str) -> bool:
    try:
        return os.path.commonpath([_norm(path), _norm(root)]) == _norm(root)
    except ValueError:
        return False


def _has_windows_alternate_data_stream(path: os.PathLike[str] | str) -> bool:
    """Return True when a Windows path component uses an NTFS stream name."""
    if os.name != "nt":
        return False
    try:
        parts = Path(os.path.abspath(os.fspath(path))).parts
    except (OSError, ValueError):
        return True
    for index, part in enumerate(parts):
        if index == 0 and part.endswith(":\\"):
            continue
        if ":" in part:
            return True
    return False


def _entry_is_link(entry: os.DirEntry[str]) -> bool:
    try:
        if entry.is_symlink():
            return True
    except OSError:
        return True
    try:
        info = entry.stat(follow_symlinks=False)
    except OSError:
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _clamp_int(
    value: Any, *, default: int, minimum: int, maximum: int, name: str
) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise AccessDenied(f"{name} must be an integer.", reason="invalid_argument")
    if value < minimum:
        raise AccessDenied(
            f"{name} must be at least {minimum}.", reason="invalid_argument"
        )
    return min(value, maximum)


def _display_path(path: Path, start: Path) -> str:
    try:
        relative = path.relative_to(start)
        text = relative.as_posix()
        return text if text and text != "." else path.name
    except ValueError:
        return path.name


def _sanitize_audit_path(raw: Any, root: Optional[Path]) -> str:
    """Return a workspace-relative (or masked) path safe to persist in audit."""
    if raw is None:
        return ""
    try:
        text = os.fspath(raw) if isinstance(raw, os.PathLike) else str(raw)
    except TypeError:
        text = str(raw)
    text = text.replace("\r", " ").replace("\n", " ").strip()
    if not text:
        return ""
    try:
        candidate = Path(text).expanduser()
    except (OSError, RuntimeError, ValueError):
        return "<unparsed>"
    if ".." in candidate.parts:
        name = candidate.name[:200]
        return f"<traversal>/{name}" if name else "<traversal>"
    if candidate.is_absolute():
        if root is not None:
            absolute = Path(os.path.abspath(candidate))
            if _is_within(absolute, root):
                return _display_path(absolute, root)[:240]
        name = candidate.name[:200]
        return f"<outside>/{name}" if name else "<outside>"
    return candidate.as_posix()[:240]


def _denial_classification(reason: str) -> str:
    return {
        "outside_allowed_dirs": "outside",
        "outside_selected_workspace": "outside_selected_workspace",
        "traversal": "traversal",
        "sensitive_path": "sensitive",
        "symlink_escape": "link",
        "symlink_not_allowed": "link",
        "reparse_point": "link",
        "hardlink_not_allowed": "hardlink",
        "ambiguous_workspace": "ambiguous",
        "unknown_workspace": "unknown_workspace",
    }.get(str(reason or ""), "invalid")


def _path_classification(path: Path) -> str:
    try:
        if is_link_or_reparse_point(path):
            return "link"
        if path.is_dir():
            return "directory"
        if path.is_file():
            return "file"
        return "missing"
    except OSError:
        return "unknown"


@dataclass(frozen=True, slots=True)
class WorkspaceRootEntry:
    """One explicitly authorized workspace root with stable identifiers."""

    id: str
    root_id: str
    path: Path

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "root_id": self.root_id, "path": str(self.path)}


class WorkspaceGuard:
    """Read-only authorization boundary for explicit workspace roots.

    Multiple roots are supported.  Each root has a deterministic ``id`` and a
    non-disclosing ``root_id``.  Relative paths are anchored to the one root
    that unambiguously matches; when several roots could match, a
    ``workspace_id`` must be supplied or the request is denied as ambiguous.
    """

    def __init__(
        self,
        allowed_dirs: Optional[Sequence[str]] = None,
        *,
        load_ambient: bool = True,
    ) -> None:
        if allowed_dirs is None and load_ambient:
            raw_dirs = resolve_allowed_dirs(None)
        else:
            raw_dirs = validate_allowed_dirs([] if allowed_dirs is None else allowed_dirs)
        entries: List[WorkspaceRootEntry] = []
        seen: set[str] = set()
        for raw in raw_dirs:
            try:
                root = Path(raw).expanduser().resolve()
            except (OSError, RuntimeError):
                # An unresolvable configured root cannot authorize anything.
                continue
            key = _norm(root)
            if key not in seen:
                seen.add(key)
                entries.append(
                    WorkspaceRootEntry(
                        id=workspace_identifier(root),
                        root_id=root_identifier(root),
                        path=root,
                    )
                )
        self._entries: tuple[WorkspaceRootEntry, ...] = tuple(entries)
        self._roots: tuple[Path, ...] = tuple(entry.path for entry in entries)

    @property
    def roots(self) -> tuple[Path, ...]:
        return self._roots

    @property
    def workspaces(self) -> tuple[WorkspaceRootEntry, ...]:
        return self._entries

    @property
    def configured(self) -> bool:
        return bool(self._roots)

    def workspace_entries(self) -> list[dict[str, str]]:
        return [entry.to_dict() for entry in self._entries]

    def root_for(self, workspace_id: Any) -> Path:
        wanted = str(workspace_id or "").strip()
        if not wanted:
            raise AccessDenied("No workspace_id provided.", reason="invalid_argument")
        for entry in self._entries:
            if entry.id == wanted:
                return entry.path
        raise AccessDenied(
            f"Access denied: unknown workspace '{wanted}'.",
            reason="unknown_workspace",
        )

    def require_authorized(self) -> None:
        if not self._roots:
            raise AccessDenied(
                "Access denied: no workspace directories are authorized. "
                "Add at least one directory to [security] allowed_dirs.",
                reason="no_allowed_directories",
            )

    def _select_anchor(
        self,
        raw_path: str,
        *,
        requested: Path,
        selected: Optional[Path],
        default_to_root: bool,
    ) -> tuple[Path, bool]:
        """Return ``(anchor_root, relative_path_used)`` for a request."""
        if requested.is_absolute():
            lexical = Path(os.path.abspath(requested))
            containing = None
            for root in self._roots:
                if _is_within(lexical, root):
                    containing = root
                    break
            if selected is not None:
                if containing is None:
                    return selected, False
                if _norm(containing) != _norm(selected):
                    return selected, False
                return selected, True
            if containing is None:
                return self._roots[0], False
            return containing, True

        if selected is not None:
            return selected, True
        if len(self._roots) == 1:
            return self._roots[0], True
        if ".." in requested.parts:
            # Let containment decide whether this is a traversal (outside) or
            # an in-root parent reference (sub/../file).
            return self._roots[0], True

        # Several roots configured: a relative path must match exactly one.
        matches: list[Path] = []
        for root in self._roots:
            candidate = Path(os.path.abspath(root / requested))
            if _is_within(candidate, root) and os.path.lexists(candidate):
                matches.append(root)
        if len(matches) > 1:
            raise AccessDenied(
                "Access denied: relative path matches multiple authorized "
                "workspaces; pass workspace_id to choose one.",
                reason="ambiguous_workspace",
            )
        if len(matches) == 1:
            return matches[0], True
        raise AccessDenied(
            "Access denied: relative path is ambiguous across the authorized "
            "workspaces; pass workspace_id to choose one.",
            reason="ambiguous_workspace",
        )

    def resolve(
        self,
        raw_path: Any,
        *,
        default_to_root: bool = False,
        label: str = "path",
        workspace_id: Optional[str] = None,
        audit: Optional["WorkspaceAuditContext"] = None,
    ) -> Path:
        """Resolve *raw_path* inside the authorized roots or raise AccessDenied.

        Relative paths are never anchored to the process working directory.
        Containment is checked before existence so denials cannot be used as an
        existence oracle.  When *audit* is supplied the guard records requested,
        authorization-allowed, and denial events for the operation.
        """
        selected: Optional[Path] = None
        hint: Optional[Path] = None
        try:
            self.require_authorized()
            if workspace_id is not None and str(workspace_id).strip():
                selected = self.root_for(workspace_id)
            if raw_path is None or (isinstance(raw_path, str) and not raw_path.strip()):
                if default_to_root:
                    raw_path = "."
                else:
                    raise AccessDenied(f"No {label} provided.", reason="invalid_argument")
            if isinstance(raw_path, os.PathLike):
                raw_path = os.fspath(raw_path)
            if not isinstance(raw_path, str):
                raise AccessDenied(f"Invalid {label}.", reason="invalid_argument")
            if "\x00" in raw_path:
                raise AccessDenied("Invalid path.", reason="invalid_path")

            requested = Path(raw_path).expanduser()
            if selected is not None:
                hint = selected
            elif len(self._roots) == 1:
                hint = self._roots[0]
            if audit is not None:
                audit.set_root(hint)
                audit.record(
                    EVENT_REQUESTED,
                    requested=_sanitize_audit_path(raw_path, hint),
                    classification="requested",
                    status="requested",
                )

            anchor, inside = self._select_anchor(
                raw_path,
                requested=requested,
                selected=selected,
                default_to_root=default_to_root,
            )
            traversal = ".." in requested.parts
            lexical = (
                Path(os.path.abspath(requested))
                if requested.is_absolute()
                else Path(os.path.abspath(anchor / requested))
            )
            if _has_windows_alternate_data_stream(lexical):
                raise AccessDenied("Invalid path.", reason="invalid_path")
            if not any(_is_within(lexical, root) for root in self._roots):
                reason = "traversal" if traversal else "outside_allowed_dirs"
                raise AccessDenied(
                    f"Access denied: path is outside allowed directories: {raw_path}",
                    reason=reason,
                )
            if selected is not None and not _is_within(lexical, selected):
                raise AccessDenied(
                    "Access denied: path is outside the selected workspace.",
                    reason="outside_selected_workspace",
                )
            if is_sensitive_workspace_path(lexical):
                raise AccessDenied(
                    f"Access denied: {raw_path} is a sensitive path.",
                    reason="sensitive_path",
                )

            # Reject links before resolution as well as escapes after resolution.
            self._reject_link_components(lexical)
            try:
                canonical = (lexical if not requested.is_absolute() else requested).resolve(
                    strict=False
                )
            except (OSError, RuntimeError):
                raise AccessDenied(
                    f"Access denied: cannot resolve path: {raw_path}",
                    reason="unresolvable_path",
                )
            if not any(_is_within(canonical, root) for root in self._roots):
                raise AccessDenied(
                    f"Access denied: path resolves outside allowed directories: {raw_path}",
                    reason="symlink_escape",
                )
            self._reject_link_components(canonical)
            if is_sensitive_workspace_path(canonical):
                raise AccessDenied(
                    f"Access denied: {raw_path} is a sensitive path.",
                    reason="sensitive_path",
                )
            if audit is not None:
                audit.set_root(anchor)
                audit.record(
                    EVENT_ALLOWED,
                    requested=_sanitize_audit_path(raw_path, anchor),
                    classification=_path_classification(canonical),
                    status="allowed",
                )
            return canonical
        except AccessDenied as exc:
            if audit is not None:
                root_hint = hint or selected
                audit.record_denial(
                    exc.reason,
                    requested=_sanitize_audit_path(raw_path, root_hint),
                    classification=_denial_classification(exc.reason),
                )
            raise

    def _reject_link_components(self, path: Path) -> None:
        for root in self._roots:
            if not _is_within(path, root):
                continue
            try:
                relative = Path(os.path.relpath(path, root))
            except ValueError:
                continue
            if relative == Path("."):
                return
            current = root
            for part in relative.parts:
                if part in ("", ".", ".."):
                    return
                current = current / part
                if os.path.lexists(current) and is_link_or_reparse_point(current):
                    raise AccessDenied(
                        f"Access denied: symlink or reparse point is not allowed: {path}",
                        reason="symlink_not_allowed",
                    )
            return

    def open_read(
        self, path: Path
    ) -> tuple[Any, Path, tuple[int, ...], int]:
        """Open a validated regular file for binary reading using a live handle."""
        if not any(_is_within(path, root) for root in self._roots):
            raise AccessDenied(
                "Access denied: path is outside allowed directories.",
                reason="outside_allowed_dirs",
            )
        if is_sensitive_workspace_path(path):
            raise AccessDenied(
                "Access denied: sensitive path.", reason="sensitive_path"
            )
        try:
            fd, actual_path, identity, _created = open_contained_file(
                path, self._roots, access="read"
            )
        except PermissionError as exc:
            message = str(exc)
            lowered = message.lower()
            if "sensitive" in lowered:
                reason = "sensitive_path"
            elif "outside" in lowered or "allowlisted" in lowered:
                reason = "outside_allowed_dirs"
            elif "hard-linked" in lowered:
                reason = "hardlink_not_allowed"
            elif "reparse" in lowered:
                reason = "reparse_point"
            elif "symlink" in lowered:
                reason = "symlink_not_allowed"
            else:
                reason = "permission_denied"
            raise AccessDenied(
                f"Access denied: {message}", reason=reason
            ) from exc
        except FileNotFoundError:
            raise
        except NotADirectoryError:
            raise
        except OSError:
            raise
        try:
            info = os.fstat(fd)
            size = int(info.st_size)
            handle = os.fdopen(fd, "rb")
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        return handle, actual_path, identity, size

    def list_directory(
        self,
        start: Path,
        *,
        recursive: bool = False,
        max_depth: int = 3,
        max_entries: int = MAX_LIST_ENTRIES_DEFAULT,
    ) -> tuple[list[dict[str, Any]], bool, int]:
        """List directory entries in deterministic order with hard bounds."""
        entries: list[dict[str, Any]] = []
        skipped = 0
        truncated = False
        stack: list[tuple[Path, int]] = [(start, 0)]
        while stack:
            current, depth = stack.pop()
            # Re-validate at traversal time: a directory may have been replaced
            # by a symlink/junction after it was validated or queued.
            if is_link_or_reparse_point(current) or not any(
                _is_within(current, root) for root in self._roots
            ):
                skipped += 1
                continue
            try:
                with os.scandir(current) as iterator:
                    raw_entries = sorted(
                        list(iterator), key=lambda item: item.name.lower()
                    )
            except OSError:
                skipped += 1
                continue
            subdirs: list[tuple[Path, int]] = []
            for entry in raw_entries:
                if len(entries) >= max_entries:
                    truncated = True
                    stack.clear()
                    break
                try:
                    entry_path = Path(entry.path)
                    if _entry_is_link(entry):
                        skipped += 1
                        continue
                    if is_sensitive_workspace_path(entry_path):
                        skipped += 1
                        continue
                    is_dir = entry.is_dir(follow_symlinks=False)
                    is_file = entry.is_file(follow_symlinks=False)
                    if is_dir:
                        if entry.name in EXCLUDED_DIR_NAMES:
                            skipped += 1
                            continue
                        info = entry.stat(follow_symlinks=False)
                        entries.append(
                            {
                                "path": _display_path(entry_path, start),
                                "type": "directory",
                                "size_bytes": 0,
                                "modified": float(getattr(info, "st_mtime", 0.0)),
                            }
                        )
                        if recursive and depth < max_depth:
                            subdirs.append((entry_path, depth + 1))
                    elif is_file:
                        if is_sensitive_workspace_path(entry_path):
                            skipped += 1
                            continue
                        # On Windows DirEntry.stat(follow_symlinks=False) can
                        # report st_nlink as 0; lstat on the validated path
                        # returns the real link count.
                        info = os.lstat(entry_path)
                        if getattr(info, "st_nlink", 1) != 1:
                            skipped += 1
                            continue
                        entries.append(
                            {
                                "path": _display_path(entry_path, start),
                                "type": "file",
                                "size_bytes": int(info.st_size),
                                "modified": float(getattr(info, "st_mtime", 0.0)),
                            }
                        )
                    else:
                        skipped += 1
                except OSError:
                    skipped += 1
                    continue
            for item in reversed(subdirs):
                stack.append(item)
        entries.sort(key=lambda item: (item["path"].lower(), item["type"]))
        return entries, truncated, skipped

    def iter_files(
        self,
        start: Path,
        *,
        recursive: bool = True,
        max_depth: int = MAX_WALK_DEPTH_LIMIT,
        max_files: int = MAX_SEARCH_FILES_DEFAULT,
    ) -> Iterator[Path]:
        """Yield regular, non-sensitive, non-link files under *start*.

        Yields at most ``max_files + 1`` items so callers can detect whether a
        scan was truncated at the file-count ceiling.
        """
        if is_link_or_reparse_point(start):
            return
        if start.is_file():
            try:
                info = os.lstat(start)
            except OSError:
                return
            if getattr(info, "st_nlink", 1) != 1:
                return
            if is_sensitive_workspace_path(start):
                return
            yield start
            return
        if not start.is_dir():
            return
        yielded = 0
        stack: list[tuple[Path, int]] = [(start, 0)]
        while stack:
            current, depth = stack.pop()
            # Re-validate at traversal time to close the swap-after-check gap
            # (a subdirectory replaced by a symlink/junction before it is read).
            if is_link_or_reparse_point(current) or not any(
                _is_within(current, root) for root in self._roots
            ):
                continue
            try:
                with os.scandir(current) as iterator:
                    raw_entries = sorted(
                        list(iterator), key=lambda item: item.name.lower()
                    )
            except OSError:
                continue
            subdirs: list[tuple[Path, int]] = []
            for entry in raw_entries:
                try:
                    entry_path = Path(entry.path)
                    if _entry_is_link(entry):
                        continue
                    if is_sensitive_workspace_path(entry_path):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name in EXCLUDED_DIR_NAMES:
                            continue
                        if recursive and depth < max_depth:
                            subdirs.append((entry_path, depth + 1))
                    elif entry.is_file(follow_symlinks=False):
                        info = os.lstat(entry_path)
                        if getattr(info, "st_nlink", 1) != 1:
                            continue
                        yielded += 1
                        yield entry_path
                        if yielded > max_files:
                            return
                except OSError:
                    continue
            for item in reversed(subdirs):
                stack.append(item)

    def read_binary_bounded(
        self, path: Path, *, max_bytes: int
    ) -> tuple[bytes, bool, Path, int]:
        """Read at most *max_bytes* from *path*; report truncation and size."""
        handle, actual_path, _identity, size_bytes = self.open_read(path)
        with handle:
            data = handle.read(max_bytes + 1)
        truncated = len(data) > max_bytes
        if truncated:
            data = data[:max_bytes]
        return data, truncated, actual_path, size_bytes


def decode_text(data: bytes) -> tuple[str, bool, bool]:
    """Decode UTF-8 text; return (text, binary, replacement_used)."""
    if b"\x00" in data[:8192]:
        return "", True, False
    try:
        return data.decode("utf-8-sig"), False, False
    except UnicodeDecodeError:
        return data.decode("utf-8-sig", errors="replace"), False, True


@dataclass(slots=True)
class WorkspaceReadOutcome:
    text: str = ""
    binary: bool = False
    truncated: bool = False
    lines_truncated: bool = False
    replacement_chars: bool = False
    size_bytes: int = 0
    bytes_read: int = 0
    line_count: int = 0
    actual_path: Optional[Path] = None


def read_text_with_guard(
    guard: WorkspaceGuard,
    path: Path,
    *,
    max_bytes: int = MAX_READ_BYTES_DEFAULT,
    max_lines: Optional[int] = None,
) -> WorkspaceReadOutcome:
    """Read bounded UTF-8 text through a validated handle."""
    data, byte_truncated, actual_path, size_bytes = guard.read_binary_bounded(
        path, max_bytes=max_bytes
    )
    outcome = WorkspaceReadOutcome(
        truncated=byte_truncated,
        size_bytes=size_bytes,
        bytes_read=len(data),
        actual_path=actual_path,
    )
    text, binary, replaced = decode_text(data)
    if binary:
        outcome.binary = True
        return outcome
    outcome.replacement_chars = replaced
    line_limit = max_lines if isinstance(max_lines, int) and max_lines > 0 else None
    if line_limit is not None:
        lines = text.splitlines(keepends=True)
        if len(lines) > line_limit:
            text = "".join(lines[:line_limit])
            outcome.lines_truncated = True
        outcome.line_count = min(len(lines), line_limit)
        if len(lines) > line_limit and not outcome.truncated:
            outcome.truncated = True
    else:
        outcome.line_count = len(text.splitlines()) if text else 0
    outcome.text = text
    return outcome


class WorkspaceAuditContext:
    """Per-invocation audit trail with results kept separate from operation.

    The context records every durable audit write attempt so the tool result
    can report ``recorded`` / ``failed`` / ``unavailable`` / ``not_configured``
    without changing the operation's own success value.
    """

    def __init__(
        self,
        guard: WorkspaceGuard,
        tool: str,
        *,
        audit_logger: Any = None,
        audit_sink: Optional[WorkspaceAuditSink] = None,
    ) -> None:
        self.guard = guard
        self.tool = tool
        self.operation_ref = uuid.uuid4().hex[:16]
        self._explicit_sink: Optional[WorkspaceAuditSink]
        if audit_sink is not None:
            self._explicit_sink = audit_sink
        elif audit_logger is not None:
            if hasattr(audit_logger, "log_workspace"):
                self._explicit_sink = sink_for_logger(audit_logger)
            elif hasattr(audit_logger, "record"):
                self._explicit_sink = audit_logger
            else:
                self._explicit_sink = sink_for_logger(audit_logger)
        else:
            self._explicit_sink = None
        self._sink: Optional[WorkspaceAuditSink] = None
        self.results: list[AuditWriteResult] = []
        self.event_ids: list[int] = []
        self.root: Optional[Path] = None
        self.workspace_id = ""
        self.root_id = ""
        self.denied_reason = ""
        self._denial_recorded = False
        self._op_requested = ""
        self._op_classification = ""
        self._op_status = ""

    @property
    def sink(self) -> WorkspaceAuditSink:
        if self._sink is None:
            self._sink = (
                self._explicit_sink
                if self._explicit_sink is not None
                else resolve_workspace_audit_sink()
            )
        return self._sink

    def set_root(self, root: Optional[Path]) -> None:
        if root is None:
            return
        self.root = root
        self.root_id = root_identifier(root)
        self.workspace_id = workspace_identifier(root)

    def record(
        self,
        event: str,
        *,
        requested: str = "",
        classification: str = "",
        status: str = "",
        refusal_category: str = "",
        truncated: bool = False,
        files_inspected: int = 0,
        results_returned: int = 0,
        bytes_read: int = 0,
        receipt_id: str = "",
    ) -> AuditWriteResult:
        record = WorkspaceAuditRecord(
            event=event,
            tool=self.tool,
            workspace_id=self.workspace_id,
            root_id=self.root_id,
            requested=requested,
            classification=classification,
            status=status,
            refusal_category=refusal_category,
            truncated=bool(truncated),
            files_inspected=int(files_inspected or 0),
            results_returned=int(results_returned or 0),
            bytes_read=int(bytes_read or 0),
            receipt_id=receipt_id,
            operation_ref=self.operation_ref,
        )
        result = self.sink.record(record)
        self.results.append(result)
        if result.event_id is not None:
            self.event_ids.append(result.event_id)
        if result.status != AUDIT_RECORDED:
            logger.warning(
                "Workspace audit not persisted: event=%s tool=%s status=%s error=%s",
                event,
                self.tool,
                result.status,
                result.error,
            )
        if event == EVENT_ALLOWED:
            self._op_requested = requested
            self._op_classification = classification
            self._op_status = status
        return result

    def record_denial(
        self,
        reason: str,
        *,
        requested: str = "",
        classification: str = "",
    ) -> Optional[AuditWriteResult]:
        """Record one denial event per operation (idempotent)."""
        if self._denial_recorded:
            return None
        self._denial_recorded = True
        self.denied_reason = str(reason or "permission_denied")
        self._op_requested = requested
        self._op_classification = classification
        self._op_status = "denied"
        return self.record(
            denial_event_name(self.denied_reason),
            requested=requested,
            classification=classification,
            status="denied",
            refusal_category=self.denied_reason,
        )

    def finalize(
        self,
        result: ToolResult,
        *,
        event: str,
        status: str,
        requested: Optional[str] = None,
        classification: Optional[str] = None,
        truncated: bool = False,
        files_inspected: int = 0,
        results_returned: int = 0,
        bytes_read: int = 0,
        register_link: bool = True,
    ) -> ToolResult:
        """Record the terminal event, annotate metadata, and enable linking."""
        req = self._op_requested if requested is None else requested
        cls = self._op_classification if classification is None else classification
        self._op_status = status
        self.record(
            event,
            requested=req,
            classification=cls,
            status=status,
            refusal_category=self.denied_reason if status == "denied" else "",
            truncated=truncated,
            files_inspected=files_inspected,
            results_returned=results_returned,
            bytes_read=bytes_read,
        )
        self.attach(result, register_link=register_link, truncated=truncated)
        return result

    def attach(
        self,
        result: ToolResult,
        *,
        register_link: bool = True,
        truncated: bool = False,
    ) -> ToolResult:
        """Attach audit persistence metadata (distinct from the operation)."""
        statuses = [item.status for item in self.results]
        if not statuses:
            overall = AUDIT_NOT_CONFIGURED
        elif all(item == AUDIT_RECORDED for item in statuses):
            overall = AUDIT_RECORDED
        elif all(item == AUDIT_UNAVAILABLE for item in statuses):
            overall = AUDIT_UNAVAILABLE
        else:
            overall = AUDIT_FAILED
        errors = [item.error for item in self.results if item.error]
        metadata: dict[str, Any] = {
            "status": overall,
            "persisted": overall == AUDIT_RECORDED,
            "operation_ref": self.operation_ref,
            "event_ids": list(self.event_ids),
            "workspace_id": self.workspace_id,
            "root_id": self.root_id,
        }
        if errors:
            metadata["error"] = errors[0][:240]
        if not isinstance(result.metadata, dict):
            result.metadata = {}
        result.metadata["workspace_audit"] = metadata
        result.metadata["audit_status"] = overall
        if register_link and self.results:
            _register_pending_link(
                self.operation_ref,
                self,
                {
                    "requested": self._op_requested,
                    "classification": self._op_classification,
                    "status": self._op_status,
                    "refusal_category": self.denied_reason,
                    "truncated": bool(truncated),
                },
            )
        return result


_PENDING_LINKS: "OrderedDict[str, tuple[WorkspaceAuditContext, dict[str, Any]]]" = (
    OrderedDict()
)
_PENDING_LINKS_LOCK = threading.Lock()
_MAX_PENDING_LINKS = 512


def _register_pending_link(
    operation_ref: str,
    context: WorkspaceAuditContext,
    fields: dict[str, Any],
) -> None:
    with _PENDING_LINKS_LOCK:
        _PENDING_LINKS[operation_ref] = (context, fields)
        _PENDING_LINKS.move_to_end(operation_ref)
        while len(_PENDING_LINKS) > _MAX_PENDING_LINKS:
            _PENDING_LINKS.popitem(last=False)


def link_workspace_receipt(result: ToolResult) -> Optional[int]:
    """Link the executor-minted operation receipt id into the audit chain.

    Called by the tool executor after ``record_operation``.  A no-op for
    results that did not come from a workspace tool.
    """
    metadata = getattr(result, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    audit_meta = metadata.get("workspace_audit")
    if not isinstance(audit_meta, dict):
        return None
    ref = audit_meta.get("operation_ref")
    if not isinstance(ref, str) or not ref:
        return None
    with _PENDING_LINKS_LOCK:
        entry = _PENDING_LINKS.pop(ref, None)
    if entry is None:
        return None
    context, fields = entry
    receipt = getattr(result, "operation_receipt", None)
    receipt_id = getattr(receipt, "operation_id", "") if receipt is not None else ""
    execution_status = (
        getattr(receipt, "execution_status", "") if receipt is not None else ""
    )
    write = context.record(
        EVENT_RECEIPT_LINKED,
        requested=str(fields.get("requested", "")),
        classification=str(fields.get("classification", "")),
        status=str(execution_status or fields.get("status", "")),
        refusal_category=str(fields.get("refusal_category", "")),
        truncated=bool(fields.get("truncated", False)),
        receipt_id=str(receipt_id or "")[:120],
    )
    context.attach(result, register_link=False, truncated=bool(fields.get("truncated", False)))
    return write.event_id


def record_blocked_workspace_call(
    tool: Any,
    result: ToolResult,
    params: Any,
    *,
    refusal: str,
    failure_category: str = "permission_denied",
) -> bool:
    """Record an executor-level block (gate refusal) for a workspace tool.

    A tool blocked by the ToolExecutor never runs its own ``execute()``, so it
    cannot create a :class:`WorkspaceAuditContext`.  This helper builds the
    equivalent context from the tool's guard and audit logger, records a
    denied event with the block reason, and attaches the pending receipt link
    so the executor's normal ``link_workspace_receipt`` writes the blocked
    receipt-link row.  No authorization gate is altered: this only records
    what the gate already decided.  A no-op for non-workspace tools.
    """
    if isinstance(tool, dict):
        tool = None
    guard = getattr(tool, "_guard", None)
    if not isinstance(guard, WorkspaceGuard):
        return False
    tool_name = str(getattr(tool, "tool_id", "") or getattr(tool, "name", "") or "")
    if not tool_name:
        spec = getattr(tool, "spec", None)
        tool_name = str(getattr(spec, "name", "") or "")
    try:
        context = WorkspaceAuditContext(
            guard,
            tool_name,
            audit_logger=getattr(tool, "_audit_logger", None),
        )
        root: Optional[Path] = None
        requested_raw: Any = None
        if isinstance(params, dict):
            requested_raw = params.get("path")
            workspace_id = params.get("workspace_id")
            if isinstance(workspace_id, str) and workspace_id.strip():
                try:
                    root = guard.root_for(workspace_id)
                except AccessDenied:
                    root = None
        if root is None and len(guard.roots) == 1:
            root = guard.roots[0]
        context.set_root(root)
        requested = _sanitize_audit_path(requested_raw, root)
        reason = str(refusal or failure_category or "permission_denied")[:120]
        context.denied_reason = reason
        context._op_requested = requested
        context._op_classification = "executor_gate"
        context._op_status = "denied"
        context.record(
            EVENT_DENIED,
            requested=requested,
            classification="executor_gate",
            status="denied",
            refusal_category=reason,
        )
        context.attach(result, register_link=True)
        return True
    except Exception:
        logger.debug("Could not record blocked workspace audit", exc_info=True)
        return False


def denied_tool_result(
    tool_name: str,
    requested: Any,
    exc: AccessDenied | Exception,
    *,
    extra: Optional[dict[str, Any]] = None,
    audit: Optional[WorkspaceAuditContext] = None,
) -> ToolResult:
    """Build a blocked ToolResult and record the denial."""
    reason = getattr(exc, "reason", "permission_denied")
    message = str(exc) or "Access denied."
    record_workspace_denial(tool_name, requested, reason)
    metadata: dict[str, Any] = {
        "blocked": True,
        "failure_category": "permission_denied",
        "refusal": "workspace_access_denied",
        "denied_reason": reason,
    }
    if extra:
        metadata.update(extra)
    result = ToolResult(
        tool_name=tool_name,
        content=message,
        success=False,
        metadata=metadata,
    )
    if audit is not None:
        audit.record_denial(
            reason,
            requested=_sanitize_audit_path(requested, audit.root),
            classification=_denial_classification(reason),
        )
        audit.attach(result, register_link=True)
    return result


def match_glob(path: Path, relative: str, patterns: Sequence[str]) -> bool:
    """Case-insensitive match of file name or relative path against globs."""
    if not patterns:
        return True
    name = path.name.lower()
    rel = relative.lower()
    for raw in patterns:
        pattern = str(raw).strip().lower()
        if not pattern:
            continue
        if "/" in pattern or "\\" in pattern:
            if fnmatch.fnmatchcase(rel, pattern.replace("\\", "/")):
                return True
        elif fnmatch.fnmatchcase(name, pattern):
            return True
    return False


def normalize_globs(value: Any, *, extensions: Any = None) -> list[str]:
    """Normalize ``glob`` / ``extensions`` search filters.

    Accepts a comma-separated string, a list of strings, or a single string.
    Extensions may be supplied as ``py,md`` or ``.py,.md``.
    """
    globs: list[str] = []
    if value is not None:
        if isinstance(value, str):
            globs.extend(part.strip() for part in value.split(",") if part.strip())
        elif isinstance(value, (list, tuple, set)):
            globs.extend(str(part).strip() for part in value if str(part).strip())
        elif value:
            globs.append(str(value).strip())
    if extensions is not None:
        if isinstance(extensions, str):
            raw_exts = [part.strip() for part in extensions.split(",") if part.strip()]
        elif isinstance(extensions, (list, tuple, set)):
            raw_exts = [str(part).strip() for part in extensions if str(part).strip()]
        else:
            raw_exts = [str(extensions).strip()] if extensions else []
        for ext in raw_exts:
            ext = ext.lower()
            if not ext.startswith("."):
                ext = "." + ext
            globs.append("*" + ext)
    return globs


__all__ = [
    "AccessDenied",
    "DenialRecord",
    "EXCLUDED_DIR_NAMES",
    "MAX_LIST_ENTRIES_DEFAULT",
    "MAX_LIST_ENTRIES_LIMIT",
    "MAX_READ_BYTES_DEFAULT",
    "MAX_READ_BYTES_LIMIT",
    "MAX_READ_LINES_DEFAULT",
    "MAX_READ_LINES_LIMIT",
    "MAX_SEARCH_FILES_DEFAULT",
    "MAX_SEARCH_FILES_LIMIT",
    "MAX_SEARCH_RESULTS_DEFAULT",
    "MAX_SEARCH_RESULTS_LIMIT",
    "MAX_WALK_DEPTH_LIMIT",
    "SENSITIVE_DIR_NAMES",
    "WorkspaceAuditContext",
    "WorkspaceGuard",
    "WorkspaceReadOutcome",
    "WorkspaceRootEntry",
    "clear_denied_access_log",
    "decode_text",
    "denied_access_attempts",
    "denied_tool_result",
    "is_link_or_reparse_point",
    "is_sensitive_workspace_path",
    "link_workspace_receipt",
    "match_glob",
    "normalize_globs",
    "read_text_with_guard",
    "record_workspace_denial",
]
