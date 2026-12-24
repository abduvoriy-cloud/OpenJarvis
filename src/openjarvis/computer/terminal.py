"""Guarded workspace-scoped terminal execution for Mission 15.

``terminal_run`` is always an explicitly approved action.  This module adds
the deterministic guardrails around the command itself: dangerous command
families are refused, the working directory must resolve inside the
configured workspace roots, the child process gets a minimal sanitised
environment, output is bounded and never stored, and verification is honest.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from openjarvis.tools._safe_file_write import open_contained_file
from openjarvis.tools._workspace import WorkspaceGuard

DEFAULT_TIMEOUT_SECONDS = 15.0
MAX_TIMEOUT_SECONDS = 120.0
MAX_OUTPUT_BYTES = 102_400
MAX_COMMAND_LENGTH = 4000

_ENV_KEYS = (
    "PATH",
    "SystemRoot",
    "SystemDrive",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "HOME",
    "LANG",
    "TERM",
)

#: Command families that are always refused, regardless of approval.
_DANGEROUS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "destructive filesystem operation",
        re.compile(
            r"(?i)(?:^|[;&|]\s*)(?:rm|rmdir|del|erase|rd|remove-item|ri|"
            r"clear-content|clc)\b|\bformat(?:\.com)?\b|\bdiskpart\b|"
            r"\bclear-recyclebin\b|\bcipher\s+/w\b"
        ),
    ),
    (
        "system shutdown, restart or privilege escalation",
        re.compile(
            r"(?i)\b(?:shutdown|restart-computer|stop-computer|logoff|"
            r"runas|takeown|icacls|bcdedit|vssadmin|reg(?:\.exe)?\s+"
            r"(?:add|delete|import|export|load|unload)|regedit|"
            r"sc(?:\.exe)?\s+(?:delete|config|stop|create)|schtasks|"
            r"net(?:\.exe)?\s+(?:user|localgroup|share|use)|"
            r"start-process\b.*-verb\s+runas|powershell(?:\.exe)?\s+.*"
            r"-verb\s+runas)\b"
        ),
    ),
    (
        "security control or credential tampering",
        re.compile(
            r"(?i)\b(?:set-mppreference|disable-[a-z]+|stop-service|"
            r"add-mppreference|cmdkey|certutil|bitsadmin|mshta|wscript|"
            r"cscript|invoke-expression|iex\s*\(|invoke-webrequest|"
            r"start-bitstransfer|netcat|nc\.exe)\b"
        ),
    ),
    (
        "download piped directly into an interpreter",
        re.compile(
            r"(?i)(?:invoke-webrequest|iwr|irm|invoke-restmethod|curl|wget|"
            r"downloadstring)\b[^\r\n|]*\|\s*(?:iex|invoke-expression|"
            r"powershell|pwsh|cmd|sh|bash|python|py)\b"
        ),
    ),
    (
        "process termination",
        re.compile(r"(?i)\b(?:taskkill|stop-process|tskill|kill)\b"),
    ),
)

#: Commands whose effect is purely observational and safe to re-run for
#: independent verification.  Anything else is left ``UNVERIFIED``.
_READ_ONLY_COMMAND = re.compile(
    r"^(?:echo\b|whoami\b|hostname\b|ver\b|python(?:\.exe)?\s+--version\b|"
    r"py\s+--version\b|dir\b|ls\b|pwd\b|get-location\b|get-childitem\b|"
    r"get-date\b|date\b|time\b|type\s+\S+$|get-content\s+\S+$|"
    r"write-output\b|write-host\b)",
    re.I,
)


class TerminalError(RuntimeError):
    """A refused or failed terminal command."""

    def __init__(self, message: str, *, code: str = "failed") -> None:
        super().__init__(message)
        self.code = code


def validate_command(command: Any) -> tuple[str, str]:
    """Return ``(canonical, refusal)`` for one command string."""
    text = str(command if command is not None else "").strip()
    if not text:
        return "", "terminal_run requires a non-empty command"
    if len(text) > MAX_COMMAND_LENGTH:
        return "", f"command is too long (max {MAX_COMMAND_LENGTH} characters)"
    if any(ord(ch) < 9 or ord(ch) == 127 for ch in text):
        return "", "command contains control characters"
    for reason, pattern in _DANGEROUS_PATTERNS:
        if pattern.search(text):
            return "", f"blocked command: {reason}"
    return text, ""


def is_dangerous_command(command: Any) -> tuple[bool, str]:
    text, refusal = validate_command(command)
    return (not text or bool(refusal)), refusal


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _bounded_output(data: bytes) -> tuple[int, bool, str]:
    truncated = len(data) > MAX_OUTPUT_BYTES
    bounded = data[:MAX_OUTPUT_BYTES]
    return len(data), truncated, _sha256_bytes(bounded)


class TerminalService:
    """Bounded command execution inside explicit workspace roots."""

    def __init__(self, config: Any = None) -> None:
        security = getattr(config, "security", None) if config is not None else None
        raw_dirs = getattr(security, "allowed_dirs", None)
        dirs = list(raw_dirs) if isinstance(raw_dirs, (list, tuple)) else []
        self.guard = WorkspaceGuard(dirs, load_ambient=False)

    def _resolve_cwd(self, raw_cwd: Any, workspace_id: Any = None) -> Path:
        try:
            cwd = self.guard.resolve(
                raw_cwd if raw_cwd not in (None, "") else ".",
                default_to_root=True,
                workspace_id=str(workspace_id) if workspace_id else None,
            )
        except PermissionError as exc:
            # ``AccessDenied`` subclasses ``PermissionError``; catching the
            # base class keeps refusals mapped to BLOCKED across reloads.
            raise TerminalError(str(exc), code="permission_denied") from exc
        if not cwd.exists() or not cwd.is_dir():
            raise TerminalError("working directory was not found", code="not_found")
        return cwd

    def run(
        self,
        *,
        command: Any,
        cwd: Any = None,
        timeout_seconds: Any = None,
        workspace_id: Any = None,
        verify_path: Any = None,
        verify_sha256: Any = None,
    ) -> dict[str, Any]:
        text, refusal = validate_command(command)
        if refusal:
            code = "permission_denied" if text else "invalid_argument"
            raise TerminalError(refusal, code=code)
        working_dir = self._resolve_cwd(cwd, workspace_id)
        try:
            timeout = float(
                DEFAULT_TIMEOUT_SECONDS
                if timeout_seconds in (None, "")
                else timeout_seconds
            )
        except (TypeError, ValueError) as exc:
            raise TerminalError(
                "timeout must be a number", code="invalid_argument"
            ) from exc
        timeout = max(1.0, min(timeout, MAX_TIMEOUT_SECONDS))

        env = {
            key: value
            for key in _ENV_KEYS
            if (value := os.environ.get(key)) is not None
        }
        # Keep Python/Ollama/service credentials out of the child environment.
        env.pop("OLLAMA_HOST", None)

        started = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            completed = subprocess.run(
                text,
                shell=True,  # nosec B602 -- explicitly confirmed, guarded command
                cwd=str(working_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                creationflags=started if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout if isinstance(exc.stdout, bytes) else b""
            stderr = exc.stderr if isinstance(exc.stderr, bytes) else b""
            return {
                "success": False,
                "executed": True,
                "command": text,
                "returncode": -1,
                "timed_out": True,
                "stdout_bytes": len(stdout),
                "stdout_truncated": False,
                "stdout_sha256": _sha256_bytes(stdout[:MAX_OUTPUT_BYTES]),
                "stderr_bytes": len(stderr),
                "stderr_truncated": False,
                "stderr_sha256": _sha256_bytes(stderr[:MAX_OUTPUT_BYTES]),
                "cwd": self._label(working_dir),
                "timeout_seconds": timeout,
            }
        except OSError as exc:
            raise TerminalError(
                f"could not start command: {exc}", code="tool_unavailable"
            ) from exc

        stdout_bytes = completed.stdout if isinstance(completed.stdout, bytes) else b""
        stderr_bytes = completed.stderr if isinstance(completed.stderr, bytes) else b""
        out_len, out_trunc, out_sha = _bounded_output(stdout_bytes)
        err_len, err_trunc, err_sha = _bounded_output(stderr_bytes)
        return {
            "success": int(completed.returncode) == 0,
            "executed": True,
            "command": text,
            "returncode": int(completed.returncode),
            "timed_out": False,
            "stdout_bytes": out_len,
            "stdout_truncated": out_trunc,
            "stdout_sha256": out_sha,
            "stderr_bytes": err_len,
            "stderr_truncated": err_trunc,
            "stderr_sha256": err_sha,
            "cwd": self._label(working_dir),
            "timeout_seconds": timeout,
            "_stdout_sha256_full": _sha256_bytes(stdout_bytes),
            "_stderr_sha256_full": _sha256_bytes(stderr_bytes),
        }

    def verify_path(
        self,
        raw_path: Any,
        *,
        expected_sha256: Any = None,
        workspace_id: Any = None,
    ) -> dict[str, Any]:
        """Read back an explicitly named file after a command."""
        try:
            target = self.guard.resolve(
                raw_path,
                workspace_id=str(workspace_id) if workspace_id else None,
            )
        except PermissionError as exc:
            raise TerminalError(str(exc), code="permission_denied") from exc
        if not target.exists() or not target.is_file():
            raise TerminalError("verification file was not found", code="not_found")
        try:
            fd, actual, _identity, size = open_contained_file(
                target, self.guard.roots, access="read"
            )
            try:
                chunks: list[bytes] = []
                remaining = 10_485_760
                while remaining > 0:
                    chunk = os.read(fd, min(remaining, 65_536))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
            finally:
                os.close(fd)
        except PermissionError as exc:
            raise TerminalError(
                f"Access denied: {exc}", code="permission_denied"
            ) from exc
        except OSError as exc:
            raise TerminalError(
                f"verification read failed: {exc}", code="failed"
            ) from exc
        data = b"".join(chunks)
        digest = _sha256_bytes(data)
        expected = str(expected_sha256 or "").strip().lower()
        matched = bool(data) and (not expected or digest == expected)
        return {
            "path": self._label(actual),
            "size_bytes": max(int(size), len(data)),
            "content_sha256": digest,
            "expected_sha256_matched": matched,
            "matched": matched,
        }

    def _label(self, path: Path) -> str:
        for root in self.guard.roots:
            try:
                if path == root:
                    return "."
                if path.is_relative_to(root):
                    return path.relative_to(root).as_posix()
            except (ValueError, OSError):
                continue
        return path.name

    @staticmethod
    def is_read_only(command: str) -> bool:
        return bool(_READ_ONLY_COMMAND.match(str(command or "").strip()))


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "MAX_TIMEOUT_SECONDS",
    "TerminalError",
    "TerminalService",
    "is_dangerous_command",
    "validate_command",
]
