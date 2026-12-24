"""Bounded, verified read-only file access inside authorized workspace roots."""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.security.workspace_audit import EVENT_FAILED, EVENT_READ_COMPLETED
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools._workspace import (
    AccessDenied,
    MAX_READ_BYTES_DEFAULT,
    MAX_READ_BYTES_LIMIT,
    MAX_READ_LINES_DEFAULT,
    MAX_READ_LINES_LIMIT,
    WorkspaceAuditContext,
    WorkspaceGuard,
    _clamp_int,
    denied_tool_result,
    read_text_with_guard,
)


@ToolRegistry.register("workspace_read")
class WorkspaceReadTool(BaseTool):
    """Read a bounded text file through a validated, race-resistant handle."""

    tool_id = "workspace_read"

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
            name="workspace_read",
            required_capabilities=["file:read"],
            description=(
                "Read bounded UTF-8 text from a file inside an authorized "
                "workspace directory. Rejects sensitive paths, symlinks, "
                "binary files, and reads outside allowed directories; reports "
                "byte and line truncation explicitly."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": (
                            "File inside an authorized workspace root. Relative "
                            "paths are anchored to their unique authorized root; "
                            "when several workspaces are authorized, pass "
                            "workspace_id to choose one."
                        ),
                    },
                    "workspace_id": {
                        "type": "string",
                        "description": (
                            "Explicit authorized workspace id (see "
                            "'jarvis workspace list'). Required for relative "
                            "paths when several workspaces are authorized."
                        ),
                    },
                    "max_bytes": {
                        "type": "integer",
                        "description": (
                            f"Maximum bytes to read (default: "
                            f"{MAX_READ_BYTES_DEFAULT}, max: "
                            f"{MAX_READ_BYTES_LIMIT})."
                        ),
                    },
                    "max_lines": {
                        "type": "integer",
                        "description": (
                            f"Maximum lines to return (default: "
                            f"{MAX_READ_LINES_DEFAULT}, max: "
                            f"{MAX_READ_LINES_LIMIT})."
                        ),
                    },
                },
                "required": ["path"],
            },
            category="filesystem",
        )

    def execute(self, **params: Any) -> ToolResult:
        ctx = WorkspaceAuditContext(
            self._guard, "workspace_read", audit_logger=self._audit_logger
        )
        requested = params.get("path")
        workspace_id = params.get("workspace_id")
        try:
            path = self._guard.resolve(
                requested,
                default_to_root=False,
                label="path",
                workspace_id=workspace_id,
                audit=ctx,
            )
            max_bytes = _clamp_int(
                params.get("max_bytes"),
                default=MAX_READ_BYTES_DEFAULT,
                minimum=1,
                maximum=MAX_READ_BYTES_LIMIT,
                name="max_bytes",
            )
            max_lines = _clamp_int(
                params.get("max_lines"),
                default=MAX_READ_LINES_DEFAULT,
                minimum=1,
                maximum=MAX_READ_LINES_LIMIT,
                name="max_lines",
            )
            if not path.exists():
                return ctx.finalize(
                    ToolResult(
                        tool_name="workspace_read",
                        content=f"File not found: {requested}",
                        success=False,
                        metadata={"failure_category": "not_found"},
                    ),
                    event=EVENT_FAILED,
                    status="failed",
                )
            if not path.is_file():
                return ctx.finalize(
                    ToolResult(
                        tool_name="workspace_read",
                        content=f"Not a file: {requested}",
                        success=False,
                        metadata={"failure_category": "invalid_target"},
                    ),
                    event=EVENT_FAILED,
                    status="failed",
                )
            outcome = read_text_with_guard(
                self._guard, path, max_bytes=max_bytes, max_lines=max_lines
            )
        except AccessDenied as exc:
            return denied_tool_result("workspace_read", requested, exc, audit=ctx)
        except FileNotFoundError:
            return ctx.finalize(
                ToolResult(
                    tool_name="workspace_read",
                    content=f"File not found: {requested}",
                    success=False,
                    metadata={"failure_category": "not_found"},
                ),
                event=EVENT_FAILED,
                status="failed",
            )
        except OSError as exc:
            return ctx.finalize(
                ToolResult(
                    tool_name="workspace_read",
                    content=f"Read error: {exc}",
                    success=False,
                    metadata={"failure_category": "io_error"},
                ),
                event=EVENT_FAILED,
                status="failed",
            )

        if outcome.binary:
            return ctx.finalize(
                ToolResult(
                    tool_name="workspace_read",
                    content=f"Binary file not supported: {requested}",
                    success=False,
                    metadata={
                        "failure_category": "binary_file",
                        "path": str(outcome.actual_path or path),
                        "size_bytes": outcome.size_bytes,
                    },
                ),
                event=EVENT_FAILED,
                status="failed",
            )
        metadata = {
            "path": str(outcome.actual_path or path),
            "workspace_id": ctx.workspace_id,
            "workspace_root_id": ctx.root_id,
            "size_bytes": outcome.size_bytes,
            "bytes_read": outcome.bytes_read,
            "truncated": outcome.truncated,
            "bytes_truncated": outcome.truncated,
            "lines_truncated": outcome.lines_truncated,
            "line_count": outcome.line_count,
            "replacement_chars": outcome.replacement_chars,
            "encoding": "utf-8",
            "max_bytes": max_bytes,
            "max_lines": max_lines,
        }
        result = ToolResult(
            tool_name="workspace_read",
            content=outcome.text,
            success=True,
            metadata=metadata,
        )
        return ctx.finalize(
            result,
            event=EVENT_READ_COMPLETED,
            status="partial" if outcome.truncated else "success",
            truncated=outcome.truncated,
            files_inspected=1,
            results_returned=1,
            bytes_read=outcome.bytes_read,
        )

    def _verify_with_context(
        self,
        params: dict[str, Any],
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Re-open the file through a fresh handle and compare returned text."""
        matched = False
        try:
            metadata = result.metadata if isinstance(result.metadata, dict) else {}
            claimed_path = metadata.get("path")
            requested = params.get("path")
            if (
                isinstance(claimed_path, str)
                and claimed_path
                and isinstance(requested, str)
                and requested
                and isinstance(result.content, str)
            ):
                target = self._guard.resolve(
                    requested, default_to_root=False, label="path"
                )
                same_target = Path(claimed_path).resolve(strict=False) == target
                if same_target:
                    max_bytes = metadata.get("max_bytes", MAX_READ_BYTES_DEFAULT)
                    max_lines = metadata.get("max_lines", MAX_READ_LINES_DEFAULT)
                    if (
                        isinstance(max_bytes, int)
                        and not isinstance(max_bytes, bool)
                        and isinstance(max_lines, int)
                        and not isinstance(max_lines, bool)
                    ):
                        recheck = read_text_with_guard(
                            self._guard,
                            target,
                            max_bytes=max_bytes,
                            max_lines=max_lines,
                        )
                        matched = (
                            not recheck.binary
                            and recheck.text == result.content
                            and bool(recheck.actual_path)
                        )
        except (AccessDenied, OSError, ValueError):
            matched = False
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="workspace_read.read_back",
            evidence={"content_read_back_matched": matched},
        )


_register_builtin_verifier_safely(
    WorkspaceReadTool,
    "_verify_with_context",
    "workspace_read.read_back",
)


__all__ = ["WorkspaceReadTool"]
