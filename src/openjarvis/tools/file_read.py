"""File read tool — read file contents with path validation."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.tools._paths import resolve_allowed_dirs, resolve_read_anywhere
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

# Maximum file size to read (1 MB)
_MAX_SIZE_BYTES = 1_048_576


@ToolRegistry.register("file_read")
class FileReadTool(BaseTool):
    """Read file contents with optional directory restrictions."""

    tool_id = "file_read"

    def __init__(
        self,
        allowed_dirs: Optional[List[str]] = None,
        *,
        allow_read_anywhere: Optional[bool] = None,
    ) -> None:
        self._allowed_dirs = [
            Path(d).expanduser().resolve() for d in resolve_allowed_dirs(allowed_dirs)
        ]
        if allow_read_anywhere is None:
            # Only an absent policy may consult configuration; an explicit
            # list (including []) is authoritative.
            allow_read_anywhere = resolve_read_anywhere(allowed_dirs)
        self._allow_anywhere = bool(allow_read_anywhere)
        if self._allow_anywhere and self._allowed_dirs:
            logger.warning(
                "file_read: security.allow_read_anywhere = true supersedes "
                "security.allowed_dirs; reads are unrestricted (sensitive "
                "filenames are still blocked)."
            )

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="file_read",
            required_capabilities=["file:read"],
            description=("Read the contents of a file. Returns the text content."),
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to the file to read.",
                    },
                    "max_lines": {
                        "type": "integer",
                        "description": ("Max lines to return (default: all)."),
                    },
                },
                "required": ["path"],
            },
            category="filesystem",
        )

    def _is_path_allowed(self, path: Path) -> bool:
        """Return ``True`` only when *path* is inside an allowed directory.

        An empty allow-list denies every path. This mirrors
        :class:`~openjarvis.tools.file_write.FileWriteTool` and the documented
        contract of ``security.allowed_dirs`` ("empty means no paths are
        allowed"). Returning ``True`` here made an unset policy read the whole
        disk, which is the opposite of a restriction.

        ``security.allow_read_anywhere`` is the only way back to the old
        behaviour, and it is off unless explicitly enabled.
        """
        if self._allow_anywhere:
            return True
        if not self._allowed_dirs:
            return False
        resolved = path.resolve()
        return any(
            resolved == d or resolved.is_relative_to(d) for d in self._allowed_dirs
        )

    def execute(self, **params: Any) -> ToolResult:
        file_path = params.get("path", "")
        if not file_path:
            return ToolResult(
                tool_name="file_read",
                content="No path provided.",
                success=False,
            )
        path = Path(file_path)
        if not path.is_absolute() and self._allowed_dirs:
            # A relative name means "inside the sandbox", not the process cwd.
            path = self._allowed_dirs[0] / path
        # Block sensitive files (secrets, credentials, keys)
        from openjarvis.security.file_policy import is_sensitive_file

        if is_sensitive_file(path):
            return ToolResult(
                tool_name="file_read",
                content=f"Access denied: {file_path} is a sensitive file.",
                success=False,
            )
        if not self._allow_anywhere and not self._allowed_dirs:
            return ToolResult(
                tool_name="file_read",
                content=(
                    "Access denied: no allowed directories are configured. "
                    "Add at least one directory to [security] allowed_dirs to "
                    "enable file reads."
                ),
                success=False,
            )
        # Check containment before existence: "File not found" for an arbitrary
        # path would leak whether a file exists outside the sandbox.
        if not self._is_path_allowed(path):
            return ToolResult(
                tool_name="file_read",
                content=f"Access denied: {file_path} is outside allowed directories.",
                success=False,
            )
        if not path.exists():
            return ToolResult(
                tool_name="file_read",
                content=f"File not found: {file_path}",
                success=False,
            )
        if not path.is_file():
            return ToolResult(
                tool_name="file_read",
                content=f"Not a file: {file_path}",
                success=False,
            )
        # Check size
        try:
            size = path.stat().st_size
        except OSError as exc:
            return ToolResult(
                tool_name="file_read",
                content=f"Cannot stat file: {exc}",
                success=False,
            )
        if size > _MAX_SIZE_BYTES:
            return ToolResult(
                tool_name="file_read",
                content=f"File too large: {size} bytes (max {_MAX_SIZE_BYTES}).",
                success=False,
            )
        try:
            from openjarvis._rust_bridge import get_rust_module

            _rust = get_rust_module()
            text = _rust.FileReadTool().execute(str(path))
        except ImportError:
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            return ToolResult(
                tool_name="file_read",
                content=f"Read error: {exc}",
                success=False,
            )
        max_lines = params.get("max_lines")
        if max_lines is not None and max_lines > 0:
            lines = text.splitlines(keepends=True)
            text = "".join(lines[:max_lines])
        return ToolResult(
            tool_name="file_read",
            content=text,
            success=True,
            metadata={"path": str(path.resolve()), "size_bytes": size},
        )

    def _verify_with_context(
        self,
        params: dict[str, Any],
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Re-read the file with a fresh handle and compare it to what was returned.

        The tool reads through the Rust extension when it is available; this
        verifier always opens the file in Python, so the bytes are checked by a
        second implementation rather than echoed back.

        ``newline=""`` matters: Python's default text mode rewrites ``\\r\\n`` to
        ``\\n``, while the Rust reader preserves it. Opening without translation
        keeps a Windows file from failing a check it should pass - a verifier
        that cries wolf is worse than none.
        """
        path = result.metadata.get("path")
        returned = result.content if isinstance(result.content, str) else None
        matched = False

        # The tool reports which file it read. If that is not the file the
        # caller asked for, re-reading it proves nothing about the request, so
        # the check fails before the bytes are even compared.
        requested = params.get("path")
        same_target = False
        if isinstance(path, str) and isinstance(requested, str) and requested:
            try:
                same_target = Path(requested).resolve() == Path(path).resolve()
            except (OSError, RuntimeError):
                same_target = False

        if same_target and returned is not None:
            try:
                with open(path, "r", encoding="utf-8", newline="") as handle:
                    actual = handle.read()
            except UnicodeDecodeError:
                try:
                    with open(
                        path, "r", encoding="utf-8", newline="", errors="replace"
                    ) as handle:
                        actual = handle.read()
                except OSError:
                    actual = None
            except OSError:
                actual = None

            if actual is not None:
                max_lines = params.get("max_lines")
                if isinstance(max_lines, int) and max_lines > 0:
                    lines = actual.splitlines(keepends=True)
                    expected = "".join(lines[:max_lines])
                else:
                    expected = actual
                matched = returned == expected

        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="file_read.read_back",
            evidence={"content_read_back_matched": matched},
        )


_register_builtin_verifier_safely(
    FileReadTool,
    "_verify_with_context",
    "file_read.read_back",
)


__all__ = ["FileReadTool"]
