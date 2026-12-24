"""Read-only, bounded directory listing inside authorized workspace roots."""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.security.workspace_audit import EVENT_FAILED, EVENT_LIST_COMPLETED
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools._workspace import (
    AccessDenied,
    MAX_LIST_ENTRIES_DEFAULT,
    MAX_LIST_ENTRIES_LIMIT,
    MAX_WALK_DEPTH_LIMIT,
    WorkspaceAuditContext,
    WorkspaceGuard,
    _clamp_int,
    denied_tool_result,
)


@ToolRegistry.register("workspace_list")
class WorkspaceListTool(BaseTool):
    """List entries inside an explicitly authorized workspace directory."""

    tool_id = "workspace_list"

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
            name="workspace_list",
            required_capabilities=["file:read"],
            description=(
                "List files and directories inside an authorized workspace "
                "directory. Non-recursive by default; results are bounded and "
                "sensitive or generated directories are excluded."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": (
                            "Directory inside an authorized workspace root. "
                            "Relative paths are anchored to their unique "
                            "authorized root; when multiple workspaces are "
                            "authorized, pass workspace_id to choose one."
                        ),
                    },
                    "workspace_id": {
                        "type": "string",
                        "description": (
                            "Explicit authorized workspace id (see "
                            "'jarvis workspace list'). Required to list a root "
                            "when several workspaces are authorized."
                        ),
                    },
                    "recursive": {
                        "type": "boolean",
                        "description": "Descend into subdirectories (default: false).",
                    },
                    "max_depth": {
                        "type": "integer",
                        "description": (
                            f"Maximum depth when recursive (default: 3, max: "
                            f"{MAX_WALK_DEPTH_LIMIT})."
                        ),
                    },
                    "max_entries": {
                        "type": "integer",
                        "description": (
                            f"Maximum entries to return (default: "
                            f"{MAX_LIST_ENTRIES_DEFAULT}, max: "
                            f"{MAX_LIST_ENTRIES_LIMIT})."
                        ),
                    },
                },
            },
            category="filesystem",
        )

    def execute(self, **params: Any) -> ToolResult:
        requested = params.get("path")
        workspace_id = params.get("workspace_id")
        ctx = WorkspaceAuditContext(
            self._guard, "workspace_list", audit_logger=self._audit_logger
        )
        try:
            start = self._guard.resolve(
                requested,
                default_to_root=True,
                label="path",
                workspace_id=workspace_id,
                audit=ctx,
            )
            max_entries = _clamp_int(
                params.get("max_entries"),
                default=MAX_LIST_ENTRIES_DEFAULT,
                minimum=1,
                maximum=MAX_LIST_ENTRIES_LIMIT,
                name="max_entries",
            )
            max_depth = _clamp_int(
                params.get("max_depth"),
                default=3,
                minimum=0,
                maximum=MAX_WALK_DEPTH_LIMIT,
                name="max_depth",
            )
            if not start.exists():
                return ctx.finalize(
                    ToolResult(
                        tool_name="workspace_list",
                        content=f"Path not found: {requested or '.'}",
                        success=False,
                        metadata={"failure_category": "not_found"},
                    ),
                    event=EVENT_FAILED,
                    status="failed",
                )
            if not start.is_dir():
                return ctx.finalize(
                    ToolResult(
                        tool_name="workspace_list",
                        content=f"Not a directory: {requested or '.'}",
                        success=False,
                        metadata={"failure_category": "invalid_target"},
                    ),
                    event=EVENT_FAILED,
                    status="failed",
                )
            recursive = bool(params.get("recursive", False))
            entries, truncated, skipped = self._guard.list_directory(
                start,
                recursive=recursive,
                max_depth=max_depth,
                max_entries=max_entries,
            )
        except AccessDenied as exc:
            return denied_tool_result("workspace_list", requested, exc, audit=ctx)
        except OSError as exc:
            return ctx.finalize(
                ToolResult(
                    tool_name="workspace_list",
                    content=f"Cannot list directory: {exc}",
                    success=False,
                    metadata={"failure_category": "io_error"},
                ),
                event=EVENT_FAILED,
                status="failed",
            )

        lines = []
        for entry in entries:
            if entry["type"] == "directory":
                lines.append(f"[dir]  {entry['path']}/")
            else:
                lines.append(f"[file] {entry['path']} ({entry['size_bytes']} bytes)")
        if not lines:
            content = "Directory is empty."
        else:
            content = "\n".join(lines)
            if truncated:
                content += (
                    f"\n... (truncated at {max_entries} entries; refine the path "
                    "or lower the scope)"
                )
        result = ToolResult(
            tool_name="workspace_list",
            content=content,
            success=True,
            metadata={
                "path": str(start),
                "workspace_id": ctx.workspace_id,
                "workspace_root_id": ctx.root_id,
                "entries": entries,
                "entry_count": len(entries),
                "truncated": truncated,
                "skipped": skipped,
                "max_entries": max_entries,
                "recursive": recursive,
            },
        )
        return ctx.finalize(
            result,
            event=EVENT_LIST_COMPLETED,
            status="partial" if truncated else "success",
            truncated=truncated,
            files_inspected=len(entries),
            results_returned=len(entries),
        )

    def _verify_with_context(
        self,
        params: dict[str, Any],
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Re-list the same directory with the same bounds and compare entries."""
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
            if (
                isinstance(claimed_path, str)
                and claimed_path
                and Path(claimed_path).resolve(strict=False)
                == start.resolve(strict=False)
            ):
                max_entries = metadata.get("max_entries")
                max_depth = _clamp_int(
                    params.get("max_depth"),
                    default=3,
                    minimum=0,
                    maximum=MAX_WALK_DEPTH_LIMIT,
                    name="max_depth",
                )
                reported = metadata.get("entries")
                if (
                    isinstance(reported, list)
                    and isinstance(max_entries, int)
                    and not isinstance(max_entries, bool)
                    and 1 <= max_entries <= MAX_LIST_ENTRIES_LIMIT
                ):
                    entries, truncated, _skipped = self._guard.list_directory(
                        start,
                        recursive=bool(metadata.get("recursive", False)),
                        max_depth=max_depth,
                        max_entries=max_entries,
                    )

                    def _stable(items: list[Any]) -> list[dict[str, Any]]:
                        # Directory mtimes can be reported lazily by the OS
                        # between two consecutive listings; path, type, and
                        # size are the stable directory state.
                        return [
                            {
                                key: value
                                for key, value in item.items()
                                if key != "modified"
                            }
                            for item in items
                            if isinstance(item, dict)
                        ]

                    matched = (
                        len(reported) == len(entries)
                        and _stable(reported) == _stable(entries)
                        and int(metadata.get("entry_count", -1)) == len(entries)
                        and bool(metadata.get("truncated")) == bool(truncated)
                    )
        except (AccessDenied, OSError, ValueError, TypeError):
            matched = False
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="workspace_list.state_read_back",
            evidence={"state_read_back_matched": matched},
        )


_register_builtin_verifier_safely(
    WorkspaceListTool,
    "_verify_with_context",
    "workspace_list.state_read_back",
)


__all__ = ["WorkspaceListTool"]
