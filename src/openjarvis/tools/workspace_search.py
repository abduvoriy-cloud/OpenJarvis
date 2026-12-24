"""Read-only, bounded filename and content search inside authorized workspace roots."""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.security.workspace_audit import EVENT_FAILED, EVENT_SEARCH_COMPLETED
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools._workspace import (
    AccessDenied,
    MAX_READ_BYTES_DEFAULT,
    MAX_READ_BYTES_LIMIT,
    MAX_SEARCH_FILES_DEFAULT,
    MAX_SEARCH_FILES_LIMIT,
    MAX_SEARCH_RESULTS_DEFAULT,
    MAX_SEARCH_RESULTS_LIMIT,
    MAX_WALK_DEPTH_LIMIT,
    WorkspaceAuditContext,
    WorkspaceGuard,
    _clamp_int,
    decode_text,
    denied_tool_result,
    match_glob,
    normalize_globs,
)

_SNIPPET_CHARS = 300


@ToolRegistry.register("workspace_search")
class WorkspaceSearchTool(BaseTool):
    """Search filenames and/or text content inside an authorized workspace."""

    tool_id = "workspace_search"

    def __init__(
        self,
        allowed_dirs: Optional[List[str]] = None,
        audit_logger: Any = None,
    ) -> None:
        self._guard = WorkspaceGuard(allowed_dirs)
        self._audit_logger = audit_logger

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="workspace_search",
            required_capabilities=["file:read"],
            description=(
                "Search file names and/or text content inside an authorized "
                "workspace directory. Skips sensitive files, binary files, "
                "symlinks, and generated/VCS directories; reports truncation "
                "explicitly. A successful search with zero matches is still a "
                "successful result."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Substring to find in names or content.",
                    },
                    "path": {
                        "type": "string",
                        "description": (
                            "Directory or file inside an authorized workspace "
                            "root. Omit to search the single authorized root; "
                            "when several workspaces are authorized, pass "
                            "workspace_id to choose one."
                        ),
                    },
                    "workspace_id": {
                        "type": "string",
                        "description": (
                            "Explicit authorized workspace id (see "
                            "'jarvis workspace list'). Required to search a "
                            "root when several workspaces are authorized."
                        ),
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["content", "filename", "both"],
                        "description": (
                            "Search content (default), file names, or both."
                        ),
                    },
                    "glob": {
                        "type": "string",
                        "description": (
                            "Optional comma-separated filename glob filter, "
                            "for example '*.py,*.md'."
                        ),
                    },
                    "extensions": {
                        "type": "string",
                        "description": "Optional comma-separated extension filter.",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": (
                            f"Maximum matches (default: "
                            f"{MAX_SEARCH_RESULTS_DEFAULT}, max: "
                            f"{MAX_SEARCH_RESULTS_LIMIT})."
                        ),
                    },
                    "max_files": {
                        "type": "integer",
                        "description": (
                            f"Maximum files to visit (default: "
                            f"{MAX_SEARCH_FILES_DEFAULT}, max: "
                            f"{MAX_SEARCH_FILES_LIMIT})."
                        ),
                    },
                    "max_file_bytes": {
                        "type": "integer",
                        "description": (
                            f"Maximum bytes read from each file (default: "
                            f"{MAX_READ_BYTES_DEFAULT}, max: "
                            f"{MAX_READ_BYTES_LIMIT})."
                        ),
                    },
                    "case_sensitive": {
                        "type": "boolean",
                        "description": "Match case exactly (default: false).",
                    },
                },
            },
            category="filesystem",
        )

    def execute(self, **params: Any) -> ToolResult:
        ctx = WorkspaceAuditContext(
            self._guard, "workspace_search", audit_logger=self._audit_logger
        )
        query = params.get("query")
        if not isinstance(query, str) or not query.strip():
            return ctx.finalize(
                ToolResult(
                    tool_name="workspace_search",
                    content="A non-empty query is required.",
                    success=False,
                    metadata={"failure_category": "invalid_argument"},
                ),
                event=EVENT_FAILED,
                status="failed",
            )
        mode = str(params.get("mode", "content") or "content").strip().lower()
        if mode in {"files", "file", "name", "names"}:
            mode = "filename"
        if mode not in {"content", "filename", "both"}:
            return ctx.finalize(
                ToolResult(
                    tool_name="workspace_search",
                    content="mode must be one of: content, filename, both.",
                    success=False,
                    metadata={"failure_category": "invalid_argument"},
                ),
                event=EVENT_FAILED,
                status="failed",
            )

        requested = params.get("path")
        workspace_id = params.get("workspace_id")
        try:
            start = self._guard.resolve(
                requested,
                default_to_root=True,
                label="path",
                workspace_id=workspace_id,
                audit=ctx,
            )
            max_results = _clamp_int(
                params.get("max_results"),
                default=MAX_SEARCH_RESULTS_DEFAULT,
                minimum=1,
                maximum=MAX_SEARCH_RESULTS_LIMIT,
                name="max_results",
            )
            max_files = _clamp_int(
                params.get("max_files"),
                default=MAX_SEARCH_FILES_DEFAULT,
                minimum=1,
                maximum=MAX_SEARCH_FILES_LIMIT,
                name="max_files",
            )
            max_file_bytes = _clamp_int(
                params.get("max_file_bytes"),
                default=MAX_READ_BYTES_DEFAULT,
                minimum=1,
                maximum=MAX_READ_BYTES_LIMIT,
                name="max_file_bytes",
            )
            max_depth = _clamp_int(
                params.get("max_depth"),
                default=MAX_WALK_DEPTH_LIMIT,
                minimum=0,
                maximum=MAX_WALK_DEPTH_LIMIT,
                name="max_depth",
            )
            if not start.exists():
                return ctx.finalize(
                    ToolResult(
                        tool_name="workspace_search",
                        content=f"Path not found: {requested or '.'}",
                        success=False,
                        metadata={"failure_category": "not_found"},
                    ),
                    event=EVENT_FAILED,
                    status="failed",
                )
            if not (start.is_dir() or start.is_file()):
                return ctx.finalize(
                    ToolResult(
                        tool_name="workspace_search",
                        content=f"Not a file or directory: {requested or '.'}",
                        success=False,
                        metadata={"failure_category": "invalid_target"},
                    ),
                    event=EVENT_FAILED,
                    status="failed",
                )

            patterns = normalize_globs(
                params.get("glob", params.get("file_pattern")),
                extensions=params.get("extensions"),
            )
            base = start if start.is_dir() else start.parent
            recursive = bool(params.get("recursive", True))
            case_sensitive = bool(params.get("case_sensitive", False))
            needle = query if case_sensitive else query.lower()
            results: list[dict[str, Any]] = []
            truncated = False
            truncation_reason = ""
            files_seen = 0
            files_scanned = 0
            binary_skipped = 0
            read_errors = 0
            bytes_read_total = 0
            stop = False

            for file_path in self._guard.iter_files(
                start,
                recursive=recursive,
                max_depth=max_depth,
                max_files=max_files,
            ):
                files_seen += 1
                if files_seen > max_files:
                    truncated = True
                    truncation_reason = "max_files"
                    break
                try:
                    relative = file_path.relative_to(base).as_posix()
                except ValueError:
                    relative = file_path.name
                if not match_glob(file_path, relative, patterns):
                    continue
                files_scanned += 1
                filename_matched = False
                if mode in {"filename", "both"}:
                    haystack = relative if case_sensitive else relative.lower()
                    if needle in haystack:
                        filename_matched = True
                        if len(results) >= max_results:
                            truncated = True
                            truncation_reason = "max_results"
                            stop = True
                            break
                        results.append(
                            {
                                "path": relative,
                                "type": "filename",
                                "name": file_path.name,
                            }
                        )
                if mode in {"content", "both"}:
                    try:
                        data, byte_truncated, _actual, _size = (
                            self._guard.read_binary_bounded(
                                file_path, max_bytes=max_file_bytes
                            )
                        )
                    except (AccessDenied, OSError):
                        read_errors += 1
                        continue
                    bytes_read_total += len(data)
                    if byte_truncated:
                        truncated = True
                        truncation_reason = truncation_reason or "max_file_bytes"
                    text, binary, _replaced = decode_text(data)
                    if binary:
                        binary_skipped += 1
                        continue
                    for line_number, line in enumerate(text.splitlines(), start=1):
                        haystack = line if case_sensitive else line.lower()
                        if needle not in haystack:
                            continue
                        if len(results) >= max_results:
                            truncated = True
                            truncation_reason = "max_results"
                            stop = True
                            break
                        snippet = line.strip()
                        if len(snippet) > _SNIPPET_CHARS:
                            snippet = snippet[: _SNIPPET_CHARS - 3] + "..."
                        results.append(
                            {
                                "path": relative,
                                "type": "content",
                                "line": line_number,
                                "snippet": snippet,
                                **({"name_match": True} if filename_matched else {}),
                            }
                        )
                    if stop:
                        break
        except AccessDenied as exc:
            return denied_tool_result("workspace_search", requested, exc, audit=ctx)
        except OSError as exc:
            return ctx.finalize(
                ToolResult(
                    tool_name="workspace_search",
                    content=f"Search failed: {exc}",
                    success=False,
                    metadata={"failure_category": "io_error"},
                ),
                event=EVENT_FAILED,
                status="failed",
            )

        if not results:
            content = "No matches found."
        else:
            lines = []
            for item in results:
                if item["type"] == "filename":
                    lines.append(item["path"])
                else:
                    lines.append(
                        f"{item['path']}:{item['line']}: {item['snippet']}"
                    )
            content = "\n".join(lines)
            if truncated:
                reason = f" ({truncation_reason})" if truncation_reason else ""
                content += f"\n... (results truncated{reason})"

        partial = bool(truncated or read_errors)
        result = ToolResult(
            tool_name="workspace_search",
            content=content,
            success=True,
            metadata={
                "query": query,
                "mode": mode,
                "path": str(start),
                "workspace_id": ctx.workspace_id,
                "workspace_root_id": ctx.root_id,
                "results": results,
                "match_count": len(results),
                "truncated": truncated,
                "partial": partial,
                "truncation_reason": truncation_reason,
                "files_scanned": files_scanned,
                "binary_files_skipped": binary_skipped,
                "read_errors": read_errors,
                "bytes_read": bytes_read_total,
                "max_results": max_results,
                "max_files": max_files,
                "max_file_bytes": max_file_bytes,
            },
        )
        return ctx.finalize(
            result,
            event=EVENT_SEARCH_COMPLETED,
            status="partial" if partial else "success",
            truncated=truncated,
            files_inspected=files_scanned,
            results_returned=len(results),
            bytes_read=bytes_read_total,
        )

    def _verify_with_context(
        self,
        params: dict[str, Any],
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Re-read every returned match and check reported truncation claims."""
        matched = False
        try:
            metadata = result.metadata if isinstance(result.metadata, dict) else {}
            claimed_path = metadata.get("path")
            start = self._guard.resolve(
                params.get("path"),
                default_to_root=True,
                label="path",
                workspace_id=params.get("workspace_id"),
            )
            if not (
                isinstance(claimed_path, str)
                and claimed_path
                and Path(claimed_path).resolve(strict=False)
                == start.resolve(strict=False)
            ):
                return VerificationResult(
                    status=VerificationStatus.VERIFICATION_FAILED,
                    verifier="workspace_search.matches_read_back",
                    evidence={"state_read_back_matched": False},
                )
            query = metadata.get("query")
            results = metadata.get("results")
            if not isinstance(query, str) or not query.strip() or not isinstance(results, list):
                return VerificationResult(
                    status=VerificationStatus.VERIFICATION_FAILED,
                    verifier="workspace_search.matches_read_back",
                    evidence={"state_read_back_matched": False},
                )
            max_results = metadata.get("max_results")
            max_file_bytes = metadata.get("max_file_bytes", MAX_READ_BYTES_DEFAULT)
            if (
                isinstance(max_results, bool)
                or not isinstance(max_results, int)
                or max_results < 1
                or isinstance(max_file_bytes, bool)
                or not isinstance(max_file_bytes, int)
                or max_file_bytes < 1
            ):
                return VerificationResult(
                    status=VerificationStatus.VERIFICATION_FAILED,
                    verifier="workspace_search.matches_read_back",
                    evidence={"state_read_back_matched": False},
                )
            truncated = bool(metadata.get("truncated"))
            reason = str(metadata.get("truncation_reason") or "")
            case_sensitive = bool(params.get("case_sensitive", False))
            needle = query if case_sensitive else query.lower()
            base = start if start.is_dir() else start.parent
            ok = len(results) <= max_results
            if int(metadata.get("match_count", -1)) != len(results):
                ok = False
            if truncated:
                if reason not in {"max_results", "max_files", "max_file_bytes"}:
                    ok = False
                if reason == "max_results" and len(results) != max_results:
                    ok = False
            elif reason:
                ok = False

            file_cache: dict[str, list[str]] = {}
            if ok:
                for item in results:
                    if not isinstance(item, dict):
                        ok = False
                        break
                    relative = item.get("path")
                    if not isinstance(relative, str):
                        ok = False
                        break
                    target = self._guard.resolve(
                        (base / Path(relative)).as_posix(),
                        default_to_root=False,
                        label="path",
                    )
                    item_type = item.get("type")
                    if item_type == "filename":
                        haystack = relative if case_sensitive else relative.lower()
                        if needle not in haystack or not target.is_file():
                            ok = False
                            break
                    elif item_type == "content":
                        line_number = item.get("line")
                        if not isinstance(line_number, int) or line_number < 1:
                            ok = False
                            break
                        key = str(target)
                        lines = file_cache.get(key)
                        if lines is None:
                            data, _byte_truncated, _actual, _size = (
                                self._guard.read_binary_bounded(
                                    target, max_bytes=max_file_bytes
                                )
                            )
                            text, binary, _replaced = decode_text(data)
                            if binary:
                                ok = False
                                break
                            lines = text.splitlines()
                            file_cache[key] = lines
                        if line_number > len(lines):
                            ok = False
                            break
                        line = lines[line_number - 1]
                        haystack = line if case_sensitive else line.lower()
                        if needle not in haystack:
                            ok = False
                            break
                    else:
                        ok = False
                        break
                    if len(file_cache) > 500:
                        ok = False
                        break
            matched = bool(ok)
        except (AccessDenied, OSError, ValueError, TypeError):
            matched = False
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="workspace_search.matches_read_back",
            evidence={"state_read_back_matched": matched},
        )


_register_builtin_verifier_safely(
    WorkspaceSearchTool,
    "_verify_with_context",
    "workspace_search.matches_read_back",
)


__all__ = ["WorkspaceSearchTool"]
