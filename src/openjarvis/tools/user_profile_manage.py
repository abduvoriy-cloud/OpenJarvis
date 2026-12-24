"""Manage persistent user profile (USER.md)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Optional

from openjarvis.core.paths import get_config_dir
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("user_profile_manage")
class UserProfileManageTool(BaseTool):
    """Manage persistent user profile (USER.md)."""

    def __init__(self, user_path: Path | str | None = None) -> None:
        if user_path is None:
            user_path = get_config_dir() / "USER.md"
        self._user_path = Path(user_path).expanduser()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="user_profile_manage",
            required_capabilities=["file:read",
"file:write"],
            description=("Read, add, update, or remove entries in user profile."),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["read", "add", "update", "remove"],
                        "description": "Action to perform on user profile.",
                    },
                    "entry": {
                        "type": "string",
                        "description": (
                            "The profile entry content (for add/update/remove)."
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
        if self._user_path.exists():
            content = self._user_path.read_text(encoding="utf-8")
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
        self._user_path.parent.mkdir(parents=True, exist_ok=True)
        existing = (
            self._user_path.read_text(encoding="utf-8")
            if self._user_path.exists()
            else ""
        )
        payload = existing.rstrip() + f"\n- {entry}\n"
        self._user_path.write_text(payload, encoding="utf-8", newline="")
        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content=f"Added: {entry}",
            metadata=self._verification_metadata(payload),
        )

    def _update(self, old: str, new: str) -> ToolResult:
        if not self._user_path.exists():
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content="User profile file does not exist.",
            )
        text = self._user_path.read_text(encoding="utf-8")
        if old not in text:
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content=f"Entry not found: {old}",
            )
        payload = text.replace(old, new, 1)
        self._user_path.write_text(payload, encoding="utf-8", newline="")
        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content=f"Updated: {old} -> {new}",
            metadata=self._verification_metadata(payload),
        )

    def _remove(self, entry: str) -> ToolResult:
        if not self._user_path.exists():
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content="User profile file does not exist.",
            )
        text = self._user_path.read_text(encoding="utf-8")
        lines = text.split("\n")
        new_lines = [ln for ln in lines if entry not in ln]
        if len(new_lines) == len(lines):
            return ToolResult(
                tool_name=self.spec.name,
                success=False,
                content=f"Entry not found: {entry}",
            )
        payload = "\n".join(new_lines)
        self._user_path.write_text(payload, encoding="utf-8", newline="")
        return ToolResult(
            tool_name=self.spec.name,
            success=True,
            content=f"Removed: {entry}",
            metadata=self._verification_metadata(payload),
        )

    def _verification_metadata(self, payload: str) -> dict[str, Any]:
        """Digest of exactly what this call wrote, for a later read-back."""
        return {
            "_verification_path": str(self._user_path),
            "_verification_sha256": hashlib.sha256(
                payload.encode("utf-8")
            ).hexdigest(),
            "_verification_action": "write",
        }

    def verify(
        self,
        params: dict[str, Any],
        result: ToolResult,
    ) -> Optional[VerificationResult]:
        """Read the profile file back and compare bytes with what was written."""
        if result.metadata.get("_verification_action") != "write":
            return None
        path_value = result.metadata.get("_verification_path")
        expected = result.metadata.get("_verification_sha256")
        matched = False
        if isinstance(path_value, str) and isinstance(expected, str):
            try:
                data = Path(path_value).read_bytes()
                matched = hashlib.sha256(data).hexdigest() == expected
            except (OSError, ValueError):
                matched = False
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="user_profile_manage.read_back",
            evidence={"content_read_back_matched": matched},
        )


_register_builtin_verifier_safely(
    UserProfileManageTool,
    "verify",
    "user_profile_manage.read_back",
)
