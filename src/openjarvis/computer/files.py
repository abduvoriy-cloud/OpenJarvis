"""Contained workspace file primitives for Mission 15.

All access is scoped to ``[security].allowed_dirs`` through the existing
:class:`WorkspaceGuard` and handle-bound :func:`open_contained_file` helpers.
No function here reads ambient configuration when no explicit policy was
supplied by the caller.  Returned metadata is content-free: lengths, digests,
counts and non-disclosing relative paths only.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Mapping

from openjarvis.tools._safe_file_write import (
    atomic_write_contained,
    open_contained_file,
)
from openjarvis.tools._workspace import (
    MAX_LIST_ENTRIES_LIMIT,
    MAX_READ_BYTES_DEFAULT,
    MAX_READ_BYTES_LIMIT,
    MAX_SEARCH_FILES_DEFAULT,
    MAX_SEARCH_FILES_LIMIT,
    AccessDenied,
    WorkspaceGuard,
    decode_text,
)

MAX_WRITE_BYTES = 10_485_760

#: Extensions that may be opened in their default local application.
SAFE_OPEN_EXTENSIONS = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".log",
        ".json",
        ".jsonl",
        ".csv",
        ".tsv",
        ".xml",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".toml",
        ".html",
        ".htm",
        ".css",
        ".svg",
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".bmp",
        ".webp",
        ".ico",
        ".doc",
        ".docx",
        ".rtf",
        ".odt",
        ".xls",
        ".xlsx",
        ".ods",
        ".ppt",
        ".pptx",
        ".odp",
        ".mp3",
        ".wav",
        ".ogg",
        ".m4a",
        ".mp4",
        ".mkv",
        ".mov",
        ".avi",
    }
)

#: Executable, script and shortcut extensions that are always refused.
BLOCKED_OPEN_EXTENSIONS = frozenset(
    {
        ".exe",
        ".com",
        ".bat",
        ".cmd",
        ".msi",
        ".msp",
        ".scr",
        ".pif",
        ".ps1",
        ".psm1",
        ".vbs",
        ".vbe",
        ".js",
        ".jse",
        ".wsf",
        ".wsh",
        ".hta",
        ".lnk",
        ".url",
        ".reg",
        ".jar",
        ".appref-ms",
        ".dll",
        ".sys",
        ".cpl",
    }
)

_READBACK_VARIANTS = lambda content: {  # noqa: E731
    content.replace("\r\n", "\n").replace("\r", "\n"),
    content.replace("\n", os.linesep).replace("\r\n", "\n").replace("\r", "\n"),
}


class SafeFileError(RuntimeError):
    """A refused or failed workspace file operation."""

    def __init__(self, message: str, *, code: str = "failed") -> None:
        super().__init__(message)
        self.code = code


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def open_file_extension_allowed(path: str | Path) -> tuple[bool, str]:
    """Return whether *path* may be opened in a default application."""
    suffix = Path(str(path or "")).suffix.lower()
    if suffix in BLOCKED_OPEN_EXTENSIONS:
        return False, f"opening {suffix or 'executable'} files is not permitted"
    if suffix not in SAFE_OPEN_EXTENSIONS:
        return (
            False,
            f"extension {suffix or '(none)'} is not on the safe open allowlist",
        )
    return True, ""


class SafeFileService:
    """Workspace-scoped file write/read/list/search/open validation."""

    def __init__(self, config: Any = None) -> None:
        security = getattr(config, "security", None) if config is not None else None
        raw_dirs = getattr(security, "allowed_dirs", None)
        dirs = list(raw_dirs) if isinstance(raw_dirs, (list, tuple)) else []
        # Never consult ambient configuration here: the caller's config is the
        # only policy source, and a missing config means no authorized roots.
        self.guard = WorkspaceGuard(dirs, load_ambient=False)

    # -- path helpers --------------------------------------------------------

    def _resolve(
        self,
        raw: Any,
        *,
        default_to_root: bool = False,
        workspace_id: Any = None,
    ) -> Path:
        try:
            return self.guard.resolve(
                raw,
                default_to_root=default_to_root,
                workspace_id=str(workspace_id) if workspace_id else None,
            )
        except PermissionError as exc:
            # ``AccessDenied`` subclasses ``PermissionError``; catching the
            # base class keeps refusals mapped to BLOCKED even if a helper
            # module was reloaded and the class identity was rebound.
            raise SafeFileError(str(exc), code="permission_denied") from exc

    def _label(self, path: Path) -> str:
        """Return a non-disclosing path relative to its authorized root."""
        for root in self.guard.roots:
            try:
                if path == root:
                    return "."
                if path.is_relative_to(root):
                    return path.relative_to(root).as_posix()
            except (ValueError, OSError):
                continue
        return path.name

    # -- write ---------------------------------------------------------------

    def write(
        self,
        *,
        path: Any,
        content: Any,
        mode: Any = "write",
        workspace_id: Any = None,
    ) -> dict[str, Any]:
        if not isinstance(content, str):
            raise SafeFileError(
                "file_write requires string content", code="invalid_argument"
            )
        canonical_mode = str(mode or "write").strip().lower()
        if canonical_mode not in {"write", "append"}:
            raise SafeFileError(
                "file_write mode must be 'write' or 'append'", code="invalid_argument"
            )
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise SafeFileError(
                f"content is too large ({len(data)} bytes; max {MAX_WRITE_BYTES})",
                code="invalid_argument",
            )
        target = self._resolve(path, workspace_id=workspace_id)
        if target.exists() and target.is_dir():
            raise SafeFileError(
                "file_write target is a directory", code="invalid_argument"
            )
        if not target.parent.exists() or not target.parent.is_dir():
            raise SafeFileError(
                "parent directory does not exist; create it before writing",
                code="invalid_argument",
            )
        # Resolve the parent too so a swapped directory cannot escape the roots.
        self._resolve(str(target.parent), workspace_id=workspace_id)

        prefix_length = 0
        prefix_sha256 = ""
        if canonical_mode == "append" and target.exists():
            try:
                fd, _, _, _ = open_contained_file(
                    target, self.guard.roots, access="read"
                )
            except PermissionError as exc:
                raise SafeFileError(
                    f"Access denied: {exc}", code="permission_denied"
                ) from exc
            except FileNotFoundError:
                fd = None
            if fd is not None:
                with os.fdopen(fd, "rb") as handle:
                    existing = handle.read(MAX_WRITE_BYTES + 1)
                if len(existing) > MAX_WRITE_BYTES:
                    raise SafeFileError(
                        "existing file is too large to append safely",
                        code="invalid_argument",
                    )
                prefix_length = len(existing)
                prefix_sha256 = _sha256_bytes(existing)

        try:
            final_path, identity, created = atomic_write_contained(
                target,
                self.guard.roots,
                data,
                append=canonical_mode == "append",
                create_dirs=False,
            )
            size_bytes = (
                prefix_length + len(data)
                if canonical_mode == "append" and not created
                else len(data)
            )
        except PermissionError as exc:
            raise SafeFileError(
                f"Access denied: {exc}", code="permission_denied"
            ) from exc
        except OSError as exc:
            raise SafeFileError(f"Write error: {exc}", code="failed") from exc

        return {
            "success": True,
            "executed": True,
            "path": self._label(final_path),
            "mode": canonical_mode,
            "size_bytes": int(size_bytes),
            "text_length": len(content),
            "content_sha256": _sha256_bytes(data),
            "created": bool(created),
            "_verification_path": str(final_path),
            "_verification_file_identity": identity,
            "_verification_prefix_length": prefix_length,
            "_verification_prefix_sha256": prefix_sha256,
        }

    def verify_write(
        self,
        verification: Mapping[str, Any],
        *,
        content: str,
        mode: str,
    ) -> bool:
        """Read the written file back through a validated handle."""
        raw_path = str(verification.get("_verification_path") or "")
        if not raw_path:
            return False
        raw_identity = verification.get("_verification_file_identity")
        identity = (
            tuple(raw_identity)
            if isinstance(raw_identity, (tuple, list))
            else None
        )
        try:
            fd, _, _, _ = open_contained_file(
                Path(raw_path),
                self.guard.roots,
                access="read",
                expected_identity=identity,
            )
            with os.fdopen(fd, "rb") as handle:
                raw = handle.read()
        except (OSError, UnicodeError, ValueError, PermissionError):
            return False
        try:
            actual = raw.decode("utf-8")
        except UnicodeError:
            return False
        variants = _READBACK_VARIANTS(content)
        if mode == "write":
            return actual in variants
        try:
            prefix_length = int(
                verification.get("_verification_prefix_length") or 0
            )
        except (TypeError, ValueError):
            return False
        prefix_sha256 = str(verification.get("_verification_prefix_sha256") or "")
        if prefix_length < 0 or prefix_length > len(raw):
            return False
        if (
            hashlib.sha256(raw[:prefix_length]).hexdigest() != prefix_sha256
        ):
            return False
        try:
            suffix = raw[prefix_length:].decode("utf-8")
        except UnicodeError:
            return False
        return suffix in variants

    # -- read ----------------------------------------------------------------

    def read(
        self,
        *,
        path: Any,
        max_bytes: Any = MAX_READ_BYTES_DEFAULT,
        workspace_id: Any = None,
    ) -> dict[str, Any]:
        try:
            limit = int(max_bytes)
        except (TypeError, ValueError):
            raise SafeFileError("max_bytes must be an integer", code="invalid_argument")
        limit = max(1, min(limit, MAX_READ_BYTES_LIMIT))
        target = self._resolve(path, workspace_id=workspace_id)
        if not target.exists():
            raise SafeFileError("file was not found", code="not_found")
        if not target.is_file():
            raise SafeFileError(
                "file_read target is not a regular file", code="invalid_argument"
            )
        try:
            data, truncated, actual, size_bytes = self.guard.read_binary_bounded(
                target, max_bytes=limit
            )
        except PermissionError as exc:
            raise SafeFileError(str(exc), code="permission_denied") from exc
        except FileNotFoundError as exc:
            raise SafeFileError("file was not found", code="not_found") from exc
        except (PermissionError, OSError) as exc:
            raise SafeFileError(f"Read error: {exc}", code="failed") from exc
        text, binary, replaced = decode_text(data)
        return {
            "success": True,
            "executed": True,
            "path": self._label(actual),
            "size_bytes": int(size_bytes),
            "bytes_read": len(data),
            "truncated": bool(truncated),
            "binary": bool(binary),
            "replacement_chars": bool(replaced),
            "text_length": len(text),
            "line_count": len(text.splitlines()) if text else 0,
            "content_sha256": _sha256_bytes(data),
        }

    # -- list ----------------------------------------------------------------

    def list(
        self,
        *,
        path: Any = ".",
        recursive: Any = False,
        max_depth: Any = 3,
        max_entries: Any = 200,
        workspace_id: Any = None,
    ) -> dict[str, Any]:
        target = self._resolve(
            path if path not in (None, "") else ".",
            default_to_root=True,
            workspace_id=workspace_id,
        )
        if not target.exists():
            raise SafeFileError("directory was not found", code="not_found")
        if not target.is_dir():
            raise SafeFileError(
                "file_list target is not a directory", code="invalid_argument"
            )
        try:
            depth = int(max_depth)
        except (TypeError, ValueError):
            raise SafeFileError("max_depth must be an integer", code="invalid_argument")
        depth = max(1, min(depth, 10))
        try:
            entries_limit = int(max_entries)
        except (TypeError, ValueError):
            raise SafeFileError(
                "max_entries must be an integer", code="invalid_argument"
            )
        entries_limit = max(1, min(entries_limit, MAX_LIST_ENTRIES_LIMIT))
        entries, truncated, skipped = self.guard.list_directory(
            target,
            recursive=bool(recursive),
            max_depth=depth,
            max_entries=entries_limit,
        )
        safe_entries = [
            {
                "path": str(item.get("path") or ""),
                "type": str(item.get("type") or ""),
                "size_bytes": int(item.get("size_bytes") or 0),
                "modified": float(item.get("modified") or 0.0),
            }
            for item in entries
        ]
        digest_payload = [
            (item["path"], item["type"], item["size_bytes"]) for item in safe_entries
        ]
        return {
            "success": True,
            "executed": True,
            "path": self._label(target),
            "recursive": bool(recursive),
            "entry_count": len(safe_entries),
            "entries": safe_entries,
            "truncated": bool(truncated),
            "skipped_count": int(skipped),
            "listing_sha256": _sha256_bytes(repr(digest_payload).encode("utf-8")),
        }

    # -- search --------------------------------------------------------------

    def search(
        self,
        *,
        query: Any,
        path: Any = ".",
        recursive: Any = True,
        max_results: Any = 100,
        max_files: Any = MAX_SEARCH_FILES_DEFAULT,
        workspace_id: Any = None,
    ) -> dict[str, Any]:
        needle = str(query or "").strip()
        if not needle:
            raise SafeFileError(
                "file_search requires a non-empty query", code="invalid_argument"
            )
        if len(needle) > 200:
            raise SafeFileError("search query is too long", code="invalid_argument")
        target = self._resolve(
            path if path not in (None, "") else ".",
            default_to_root=True,
            workspace_id=workspace_id,
        )
        if not target.exists():
            raise SafeFileError("search path was not found", code="not_found")
        try:
            result_limit = max(1, min(int(max_results), 500))
        except (TypeError, ValueError):
            raise SafeFileError(
                "max_results must be an integer", code="invalid_argument"
            )
        try:
            file_limit = max(1, min(int(max_files), MAX_SEARCH_FILES_LIMIT))
        except (TypeError, ValueError):
            raise SafeFileError("max_files must be an integer", code="invalid_argument")
        needle_cf = needle.casefold()
        matches: list[dict[str, Any]] = []
        files_scanned = 0
        truncated = False
        for candidate in self.guard.iter_files(
            target,
            recursive=bool(recursive),
            max_files=file_limit,
        ):
            if files_scanned >= file_limit:
                truncated = True
                break
            if len(matches) >= result_limit:
                truncated = True
                break
            files_scanned += 1
            label = self._label(candidate)
            name_matched = needle_cf in label.casefold()
            line_number = 0
            line_matches = 0
            if not name_matched:
                try:
                    data, _trunc, _actual, _size = self.guard.read_binary_bounded(
                        candidate, max_bytes=MAX_READ_BYTES_DEFAULT
                    )
                    text, binary, _replaced = decode_text(data)
                except (AccessDenied, OSError):
                    continue
                if not binary and text:
                    for index, line in enumerate(text.splitlines(), start=1):
                        if needle_cf in line.casefold():
                            line_matches += 1
                            if line_number == 0:
                                line_number = index
            if name_matched or line_matches:
                matches.append(
                    {
                        "path": label,
                        "type": "name" if name_matched else "content",
                        "line_number": line_number,
                        "match_count": 1 if name_matched else line_matches,
                    }
                )
        return {
            "success": True,
            "executed": True,
            "path": self._label(target),
            "query_length": len(needle),
            "match_count": len(matches),
            "matches": matches,
            "files_scanned": files_scanned,
            "truncated": bool(truncated),
        }

    # -- open / reveal validation -------------------------------------------

    def validate_open_file(self, path: Any, *, workspace_id: Any = None) -> Path:
        target = self._resolve(path, workspace_id=workspace_id)
        if not target.exists():
            raise SafeFileError("file was not found", code="not_found")
        if target.is_dir():
            raise SafeFileError(
                "open_file requires a regular file; use reveal_path for a directory",
                code="permission_denied",
            )
        if not target.is_file():
            raise SafeFileError("target is not a regular file", code="invalid_argument")
        allowed, reason = open_file_extension_allowed(target)
        if not allowed:
            raise SafeFileError(f"Access denied: {reason}", code="permission_denied")
        # Open the handle once to confirm the final target is still the same
        # contained regular file, then close it without reading content.
        try:
            fd, actual, _identity, _size = open_contained_file(
                target, self.guard.roots, access="read"
            )
            os.close(fd)
        except PermissionError as exc:
            raise SafeFileError(
                f"Access denied: {exc}", code="permission_denied"
            ) from exc
        except OSError as exc:
            raise SafeFileError(f"Open check failed: {exc}", code="failed") from exc
        return actual

    def validate_reveal(self, path: Any, *, workspace_id: Any = None) -> Path:
        target = self._resolve(path, workspace_id=workspace_id)
        if not target.exists():
            raise SafeFileError("path was not found", code="not_found")
        if target.is_dir():
            return target
        try:
            fd, actual, _identity, _size = open_contained_file(
                target, self.guard.roots, access="read"
            )
            os.close(fd)
        except PermissionError as exc:
            raise SafeFileError(
                f"Access denied: {exc}", code="permission_denied"
            ) from exc
        except OSError as exc:
            raise SafeFileError(f"Reveal check failed: {exc}", code="failed") from exc
        return actual

    def label(self, path: Path) -> str:
        return self._label(path)


__all__ = [
    "BLOCKED_OPEN_EXTENSIONS",
    "SAFE_OPEN_EXTENSIONS",
    "SafeFileError",
    "SafeFileService",
    "open_file_extension_allowed",
]
