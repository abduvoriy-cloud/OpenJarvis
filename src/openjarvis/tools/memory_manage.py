"""Manage persistent agent memory (MEMORY.md)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openjarvis.core.paths import get_config_dir
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("memory_manage")
class MemoryManageTool(BaseTool):
    """Manage persistent agent memory (MEMORY.md)."""

    def __init__(self, memory_path: Path | str | None = None) -> None:
        if memory_path is None:
            memory_path = get_config_dir() / "MEMORY.md"
        self._memory_path = Path(memory_path).expanduser()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="memory_manage",
            required_capabilities=["memory:read",
"memory:write"],
            description=(
                "Read, add, update, or remove entries in persistent agent memory."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["read", "add", "update", "remove"],
                        "description": "Action to perform on memory.",
                    },
                    "entry": {
                        "type": "string",
                        "description": (
                            "The memory entry content (for add/update/remove)."
                        ),
                    },
                    "new_entry": {
                        "type": "string",
                        "description": (
                            "Replacement content (for update action only)."
                        ),
                    },
                },
                "required": ["action"],
            },
            category="memory",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = params.get("action", "read")
        entry = params.get("entry", "")
        new_entry = params.get("new_entry", "")
        if action == "read":
            return self._read()
        elif action == "add":
            return self._add(entry)
        elif action == "update":
            return self._update(entry, new_entry)
        elif action == "remove":
            return self._remove(entry)
        return ToolResult(
            tool_name=self.spec.name,
            success=False,
            content=f"Unknown action: {action}",
        )

    def _read(self) -> ToolResult:
        content = ""
        if self._memory_path.exists():
            content = self._memory_path.read_text(encoding="utf-8")
        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content=content or "(empty)",
        )

    def _add(self, entry: str) -> ToolResult:
        if not entry:
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content="Entry cannot be empty.",
            )
        self._memory_path.parent.mkdir(parents=True, exist_ok=True)
        existing = (
            self._memory_path.read_text(encoding="utf-8")
            if self._memory_path.exists()
            else ""
        )
        self._memory_path.write_text(
            existing.rstrip() + f"\n- {entry}\n", encoding="utf-8"
        )
        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content=f"Added: {entry}",
        )

    def _update(self, old: str, new: str) -> ToolResult:
        if not self._memory_path.exists():
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content="Memory file does not exist.",
            )
        text = self._memory_path.read_text(encoding="utf-8")
        if old not in text:
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content=f"Entry not found: {old}",
            )
        self._memory_path.write_text(text.replace(old, new, 1), encoding="utf-8")
        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content=f"Updated: {old} -> {new}",
        )

    def _remove(self, entry: str) -> ToolResult:
        if not self._memory_path.exists():
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content="Memory file does not exist.",
            )
        text = self._memory_path.read_text(encoding="utf-8")
        lines = text.split("\n")
        new_lines = [ln for ln in lines if entry not in ln]
        if len(new_lines) == len(lines):
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content=f"Entry not found: {entry}",
            )
        self._memory_path.write_text("\n".join(new_lines), encoding="utf-8")
        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content=f"Removed: {entry}",
        )

    # -- verification -------------------------------------------------------

    def _current_text(self) -> str | None:
        """Return the file's text, or ``None`` when it cannot be read.

        ``read_text`` applies universal-newline translation, and the tool writes
        through ``write_text`` (which translates the other way on Windows), so
        the same normalisation applies to the snapshot and the read-back -- the
        platform difference cancels out instead of producing a false failure.
        """
        try:
            if not self._memory_path.exists():
                return ""
            return self._memory_path.read_text(encoding="utf-8")
        except OSError:
            return None

    def _capture_verification_context(self, params: dict[str, Any]) -> Any:
        """Snapshot the file before a mutating action.

        Re-reading after the write only proves *something* is on disk. Comparing
        against the pre-write snapshot proves the tool did exactly what it
        reported, and only that. ``read`` needs no snapshot: its own output is
        compared against the file.
        """
        if (params.get("action") or "read") == "read":
            return None
        return self._current_text()

    def _verify_with_context(
        self,
        params: dict[str, Any],
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Re-open the memory file and compare it to the reported effect."""
        action = params.get("action") or "read"
        entry = params.get("entry") or ""
        new_entry = params.get("new_entry") or ""
        actual = self._current_text()
        matched = False

        if actual is not None:
            if action == "read":
                matched = result.content == (actual or "(empty)")
            elif isinstance(context, str) and isinstance(entry, str) and entry:
                if action == "add":
                    expected = context.rstrip() + f"\n- {entry}\n"
                    matched = actual == expected
                elif action == "update" and entry in context:
                    matched = actual == context.replace(entry, new_entry, 1)
                elif action == "remove" and entry in context:
                    kept = [ln for ln in context.split("\n") if entry not in ln]
                    matched = actual == "\n".join(kept)

        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="memory_manage.read_back",
            evidence={"content_read_back_matched": matched},
        )


_register_builtin_verifier_safely(
    MemoryManageTool,
    "_verify_with_context",
    "memory_manage.read_back",
)


__all__ = ["MemoryManageTool"]
