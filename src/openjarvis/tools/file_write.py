"""File write tool — write content to files with path validation."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Any, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import (
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.tools._diff_preview import preview_result
from openjarvis.tools._paths import resolve_allowed_dirs
from openjarvis.tools._safe_file_write import (
    atomic_write_contained,
    open_contained_file,
)
from openjarvis.tools._stubs import BaseTool, ToolSpec

# Maximum file size to write (10 MB)
_MAX_SIZE_BYTES = 10_485_760


def _readback_variants(content: str) -> set[str]:
    """Account for raw and platform-translated text writes on read-back."""
    return {
        content.replace("\r\n", "\n").replace("\r", "\n"),
        content.replace("\n", os.linesep).replace("\r\n", "\n").replace("\r", "\n"),
    }


@ToolRegistry.register("file_write")
class FileWriteTool(BaseTool):
    """Write content to files with optional directory restrictions."""

    tool_id = "file_write"

    def __init__(
        self,
        allowed_dirs: Optional[List[str]] = None,
    ) -> None:
        self._allowed_dirs = [
            Path(d).expanduser().resolve() for d in resolve_allowed_dirs(allowed_dirs)
        ]

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="file_write",
            description=("Write content to a file. Supports write and append modes."),
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to the file to write.",
                    },
                    "content": {
                        "type": "string",
                        "description": "Content to write to the file.",
                    },
                    "mode": {
                        "type": "string",
                        "description": (
                            "Write mode: 'write' (overwrite/create)"
                            " or 'append' (append to existing)."
                            " Default: 'write'."
                        ),
                    },
                    "create_dirs": {
                        "type": "boolean",
                        "description": (
                            "Create parent directories if they"
                            " don't exist. Default: false."
                        ),
                    },
                    "backup": {
                        "type": "boolean",
                        "description": (
                            "Before overwriting an existing file, copy it to"
                            " '<path>.bak'. Default: false."
                        ),
                    },
                    "dry_run": {
                        "type": "boolean",
                        "description": (
                            "Preview the change as a unified diff and write"
                            " nothing. Default: false."
                        ),
                    },
                },
                "required": ["path", "content"],
            },
            category="filesystem",
            required_capabilities=["file:write"],
        )

    def _is_path_allowed(self, path: Path) -> bool:
        """Check if path is within allowed directories."""
        if not self._allowed_dirs:
            return False
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError):
            return False
        return any(
            resolved == d or resolved.is_relative_to(d) for d in self._allowed_dirs
        )

    def _resolve_path(self, file_path: str) -> Path:
        path = Path(file_path)
        if not path.is_absolute() and self._allowed_dirs:
            path = self._allowed_dirs[0] / path
        return path

    def _capture_verification_context(self, params: dict[str, Any]) -> Any:
        """Snapshot append-prefix metadata for this executor invocation only."""
        file_path = params.get("path")
        if (
            params.get("mode", "write") != "append"
            or not isinstance(file_path, str)
            or not file_path
            or not isinstance(params.get("content"), str)
        ):
            return None

        path = self._resolve_path(file_path)
        from openjarvis.security.file_policy import is_sensitive_file

        if is_sensitive_file(path) or not self._is_path_allowed(path):
            return None

        try:
            fd, _, _, _ = open_contained_file(
                path,
                self._allowed_dirs,
                access="read",
            )
            with os.fdopen(fd, "r", encoding="utf-8") as handle:
                original_content = handle.read()
        except FileNotFoundError:
            original_content = ""
        except (OSError, UnicodeError):
            return None
        return {
            "prefix_length": len(original_content),
            "prefix_sha256": hashlib.sha256(
                original_content.encode("utf-8")
            ).hexdigest(),
        }

    def _read_for_preview(self, path: Path) -> Optional[str]:
        """Return the current text for a preview, or ``None`` if unreadable.

        Uses the same contained-handle path as the write and verifier, so a
        preview cannot read a target the write would refuse (symlink alias,
        sensitive name, file outside the allow-list).
        """
        try:
            fd, _, _, _ = open_contained_file(
                path,
                self._allowed_dirs,
                access="read",
            )
        except FileNotFoundError:
            return ""
        except (OSError, ValueError):
            return None
        try:
            with os.fdopen(fd, "r", encoding="utf-8") as handle:
                return handle.read()
        except (OSError, UnicodeError):
            return None

    def execute(self, **params: Any) -> ToolResult:
        file_path = params.get("path", "")
        if not file_path:
            return ToolResult(
                tool_name="file_write",
                content="No path provided.",
                success=False,
            )

        content = params.get("content")
        if content is None:
            return ToolResult(
                tool_name="file_write",
                content="No content provided.",
                success=False,
            )

        mode = params.get("mode", "write")
        if mode not in ("write", "append"):
            return ToolResult(
                tool_name="file_write",
                content=f"Invalid mode: {mode!r}. Use 'write' or 'append'.",
                success=False,
            )

        create_dirs = params.get("create_dirs", False)

        path = self._resolve_path(file_path)

        # Block sensitive files (secrets, credentials, keys)
        from openjarvis.security.file_policy import is_sensitive_file

        if is_sensitive_file(path):
            return ToolResult(
                tool_name="file_write",
                content=f"Access denied: {file_path} is a sensitive file.",
                success=False,
            )

        if not self._is_path_allowed(path):
            return ToolResult(
                tool_name="file_write",
                content=f"Access denied: {file_path} is outside allowed directories.",
                success=False,
            )

        # Check content size before writing
        content_bytes = content.encode("utf-8")
        if len(content_bytes) > _MAX_SIZE_BYTES:
            return ToolResult(
                tool_name="file_write",
                content=(
                    f"Content too large: {len(content_bytes)} bytes"
                    f" (max {_MAX_SIZE_BYTES})."
                ),
                success=False,
            )

        if not create_dirs:
            if not path.parent.exists():
                return ToolResult(
                    tool_name="file_write",
                    content=(
                        f"Parent directory does not exist: {path.parent}."
                        " Set create_dirs=true to create it."
                    ),
                    success=False,
                )

        # Preview comes *after* the same permission and shape checks as a real
        # write: a preview must never reveal a target the write would deny.
        if params.get("dry_run") is True:
            before = self._read_for_preview(path)
            if before is None:
                return ToolResult(
                    tool_name="file_write",
                    content=(
                        f"Cannot preview {file_path}: the existing file could "
                        "not be read safely."
                    ),
                    success=False,
                )
            after = before + content if mode == "append" else content
            summary, metadata = preview_result(
                label=str(path.resolve()),
                before=before,
                after=after,
                would_create=not path.exists(),
            )
            return ToolResult(
                tool_name="file_write",
                content=summary,
                success=True,
                metadata=metadata,
            )

        backup_path: Optional[str] = None
        if params.get("backup") is True and mode == "write" and path.exists():
            candidate = Path(str(path) + ".bak")
            if is_sensitive_file(candidate):
                return ToolResult(
                    tool_name="file_write",
                    content=(
                        f"Access denied: backup target {candidate.name} is a "
                        "sensitive file."
                    ),
                    success=False,
                )
            try:
                shutil.copy2(path, candidate)
                backup_path = str(candidate.resolve())
            except OSError as exc:
                return ToolResult(
                    tool_name="file_write",
                    content=f"Backup failed: {exc}",
                    success=False,
                )

        try:
            final_path, identity, _created = atomic_write_contained(
                path,
                self._allowed_dirs,
                content.encode("utf-8"),
                append=mode == "append",
                create_dirs=create_dirs,
            )
            size = final_path.stat().st_size
        except PermissionError as exc:
            return ToolResult(
                tool_name="file_write",
                content=f"Access denied: {exc}",
                success=False,
            )
        except OSError as exc:
            return ToolResult(
                tool_name="file_write",
                content=f"Write error: {exc}",
                success=False,
            )

        result = ToolResult(
            tool_name="file_write",
            content=f"Successfully wrote to {file_path}",
            success=True,
            metadata={
                "path": str(final_path),
                "size_bytes": size,
                "_verification_file_identity": identity,
            },
        )
        if backup_path:
            result.metadata["backup_path"] = backup_path
        return result

    def _verify_with_context(
        self,
        params: dict[str, Any],
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Read the resulting file back and compare it with the requested write."""
        if result.metadata.get("preview") is True:
            # A preview writes nothing, so there is no effect to observe. Not
            # verified is the honest answer; a read-back would find the old file
            # and report a failure for a call that did exactly what was asked.
            return VerificationResult()
        content = params.get("content")
        path = result.metadata.get("path")
        file_identity = result.metadata.get("_verification_file_identity")
        mode = params.get("mode", "write")
        matched = False

        if (
            isinstance(content, str)
            and isinstance(path, str)
            and isinstance(file_identity, (tuple, list))
        ):
            try:
                fd, _, _, _ = open_contained_file(
                    Path(path),
                    self._allowed_dirs,
                    access="read",
                    expected_identity=tuple(file_identity),
                )
                with os.fdopen(fd, "r", encoding="utf-8") as handle:
                    actual_content = handle.read()
            except (OSError, UnicodeError, ValueError):
                actual_content = None

            if actual_content is not None and mode == "write":
                matched = actual_content in _readback_variants(content)
            elif actual_content is not None and mode == "append":
                if isinstance(context, dict):
                    prefix_length = context.get("prefix_length")
                    prefix_sha256 = context.get("prefix_sha256")
                    if (
                        isinstance(prefix_length, int)
                        and isinstance(prefix_sha256, str)
                        and prefix_length <= len(actual_content)
                    ):
                        prefix = actual_content[:prefix_length]
                        suffix = actual_content[prefix_length:]
                        matched = (
                            hashlib.sha256(prefix.encode("utf-8")).hexdigest()
                            == prefix_sha256
                            and suffix in _readback_variants(content)
                        )

        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="file_write.read_back",
            evidence={"content_read_back_matched": matched},
        )


_register_builtin_verifier_safely(
    FileWriteTool,
    "_verify_with_context",
    "file_write.read_back",
)

__all__ = ["FileWriteTool"]
