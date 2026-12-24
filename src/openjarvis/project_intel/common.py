"""Shared bounded helpers for Project Intelligence (Mission 8.5).

Everything here is deterministic and read-only: no code execution, no shell,
no network, no filesystem writes.  Files are reached only through an existing
:class:`~openjarvis.tools._workspace.WorkspaceGuard` so Mission 8.3/8.4
authorization, symlink/reparse rejection, sensitive-path filtering, and
handle-bound reads stay in force.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.tools._workspace import (
    AccessDenied,
    WorkspaceGuard,
    decode_text,
)

DEFAULT_MAX_FILES = 2000
MAX_FILES_LIMIT = 10000
DEFAULT_MAX_DEPTH = 8
DEFAULT_MAX_FILE_BYTES = 131_072
MAX_FILE_BYTES_LIMIT = 262_144

LIST_LIMIT = 50
MAX_EVIDENCE_REFS = 200

CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"

FACT_OBSERVED = "observed"
FACT_STATIC = "static_analysis"
FACT_INFERENCE = "inference"


def evidence(
    path: str,
    line: Optional[int] = None,
    end_line: Optional[int] = None,
    *,
    kind: str = FACT_OBSERVED,
) -> Dict[str, Any]:
    """Build one evidence reference with real, observed line numbers only."""
    ref: Dict[str, Any] = {"path": path, "kind": kind}
    if isinstance(line, int) and line >= 1:
        ref["start_line"] = line
        ref["end_line"] = (
            end_line if isinstance(end_line, int) and end_line >= line else line
        )
    return ref


def finding(
    kind: str,
    value: str,
    *,
    refs: Optional[List[Dict[str, Any]]] = None,
    confidence: str = CONFIDENCE_HIGH,
    basis: str = FACT_OBSERVED,
    **extra: Any,
) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "kind": kind,
        "value": value,
        "evidence": list(refs or [])[:10],
        "confidence": confidence,
        "basis": basis,
    }
    data.update(extra)
    return data


def scan_workspace(
    guard: WorkspaceGuard,
    start: Path,
    *,
    max_files: int = DEFAULT_MAX_FILES,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> Tuple[List[Dict[str, Any]], bool, int]:
    """Return ``(file_entries, truncated, skipped)`` under *start*.

    Uses the Mission 8.4 guard listing so links, reparse points, sensitive
    paths, hard links, and excluded generated directories are skipped by the
    same policy as the workspace tools.  Paths are relative to *start*, using
    forward slashes, and deterministically sorted.
    """
    max_files = max(1, int(max_files))
    max_entries = min(max_files * 2 + 64, 20_000)
    entries, truncated, skipped = guard.list_directory(
        start,
        recursive=True,
        max_depth=max_depth,
        max_entries=max_entries,
    )
    files = [entry for entry in entries if entry.get("type") == "file"]
    if len(files) > max_files:
        files = files[:max_files]
        truncated = True
    files.sort(key=lambda item: (str(item.get("path", "")).lower(), str(item.get("path", ""))))
    return files, bool(truncated), int(skipped)


def read_text_bounded(
    guard: WorkspaceGuard,
    start: Path,
    relative: str,
    *,
    max_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> Tuple[str, bool, str]:
    """Read one file relative to *start* through a validated handle.

    Returns ``(text, truncated, error)``.  ``error`` is empty on success and a
    short reason otherwise (``binary``, ``io_error: ...``, ``access_denied``).
    """
    target = start / Path(relative)
    try:
        data, truncated, _actual, _size = guard.read_binary_bounded(
            target, max_bytes=max_bytes
        )
    except AccessDenied:
        return "", False, "access_denied"
    except FileNotFoundError:
        return "", False, "not_found"
    except OSError as exc:
        return "", False, f"io_error: {exc}"[:160]
    text, binary, _replaced = decode_text(data)
    if binary:
        return "", False, "binary"
    return text, bool(truncated), ""


def find_line(text: str, needle: str, *, default: int = 1) -> int:
    """Return the first 1-based line containing *needle* (case-insensitive)."""
    if not needle:
        return default
    lowered = needle.lower()
    for number, line in enumerate(text.splitlines(), start=1):
        if lowered in line.lower():
            return number
    return default


def relative_posix(path: Path, start: Path) -> str:
    try:
        return path.relative_to(start).as_posix()
    except ValueError:
        return path.name


_SAFE_REL = re.compile(r"^[^/\\][^\\]*$")


def is_safe_relative(relative: Any) -> bool:
    """Reject absolute, parent-traversing, or NUL-bearing relative paths."""
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        return False
    text = relative.replace("\\", "/")
    if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        return False
    parts = [part for part in text.split("/") if part not in ("", ".")]
    return bool(parts) and all(part != ".." for part in parts)


def safe_relative_path(relative: Any) -> str:
    if not isinstance(relative, str):
        return ""
    text = relative.replace("\\", "/")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return ""
    return "/".join(parts)


def split_identifier(name: str) -> List[str]:
    """Split ``camelCase``, ``snake_case``, and dotted names into words."""
    words: List[str] = []
    for chunk in re.split(r"[^A-Za-z0-9]+", name or ""):
        if not chunk:
            continue
        for piece in re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+", chunk):
            words.append(piece.lower())
    return words


def clip_list(items: List[Any], limit: int = LIST_LIMIT) -> Tuple[List[Any], bool]:
    if len(items) <= limit:
        return list(items), False
    return list(items[:limit]), True


__all__ = [
    "CONFIDENCE_HIGH",
    "CONFIDENCE_LOW",
    "CONFIDENCE_MEDIUM",
    "DEFAULT_MAX_DEPTH",
    "DEFAULT_MAX_FILES",
    "DEFAULT_MAX_FILE_BYTES",
    "FACT_INFERENCE",
    "FACT_OBSERVED",
    "FACT_STATIC",
    "LIST_LIMIT",
    "MAX_FILES_LIMIT",
    "MAX_FILE_BYTES_LIMIT",
    "clip_list",
    "evidence",
    "find_line",
    "finding",
    "is_safe_relative",
    "read_text_bounded",
    "relative_posix",
    "safe_relative_path",
    "scan_workspace",
    "split_identifier",
]
