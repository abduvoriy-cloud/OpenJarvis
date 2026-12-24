"""Optional, explicit startup launcher for voice mode.

Nothing here runs on import and nothing touches Windows startup unless the
user invokes ``jarvis wake install-startup --confirm-hardware-accepted``.
On Windows the launcher is a small ``.vbs`` file in the current user's Startup
folder. It starts ``pythonw.exe`` hidden (no terminal window), sets
``HF_HUB_OFFLINE=1`` only for that process, and runs ``jarvis wake assist
--keep-awake`` after sign-in. Startup is per-user (no registry write, no admin
rights, no power-setting change) and removing it is a plain file delete.
Duplicate runtime processes are prevented by ``WakeSessionRuntime``'s exclusive
session lock, not by a second launcher-owned lock. The launcher is a one-shot
start at sign-in: it never restarts a crashed session in a loop.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

LAUNCHER_NAME = "OpenJarvis Wake.vbs" if sys.platform == "win32" else "OpenJarvis Wake.cmd"
LEGACY_LAUNCHER_NAMES = ("OpenJarvis Wake.cmd",)


def startup_dir() -> Path:
    """The current user's Startup folder (or an XDG autostart directory)."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return (
                Path(appdata)
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs"
                / "Startup"
            )
        return Path.home() / "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup"
    return Path.home() / ".config" / "autostart"


def launcher_path(directory: Optional[Path] = None) -> Path:
    base = Path(directory) if directory is not None else startup_dir()
    return base / LAUNCHER_NAME


def _windowless_python(python_executable: Optional[str]) -> str:
    """Prefer the GUI-subsystem interpreter so no console window is created."""
    exe = python_executable or sys.executable
    if sys.platform == "win32":
        path = Path(exe)
        if path.name.lower() == "python.exe":
            return str(path.with_name("pythonw.exe"))
    return exe


def launcher_command(python_executable: Optional[str] = None) -> str:
    """The command the launcher runs. Explicit, visible, opt-in voice mode."""
    exe = _windowless_python(python_executable)
    return f'"{exe}" -m openjarvis.cli wake assist --keep-awake'


def _vbs_literal(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def launcher_contents(python_executable: Optional[str] = None) -> str:
    if sys.platform == "win32":
        command = launcher_command(python_executable)
        # WScript.Shell.Run(..., 0, False): hidden window, do not wait. The
        # environment change applies only to the launcher process and its
        # child, never to the user's environment.
        return (
            "' OpenJarvis Wake - hidden per-user startup launcher.\r\n"
            "Option Explicit\r\n"
            "Dim shell, env\r\n"
            'Set shell = CreateObject("WScript.Shell")\r\n'
            'Set env = shell.Environment("PROCESS")\r\n'
            'env("HF_HUB_OFFLINE") = "1"\r\n'
            f"shell.Run {_vbs_literal(command)}, 0, False\r\n"
        )
    return launcher_command(python_executable) + "\n"


def _legacy_paths(base: Path) -> list[Path]:
    return [
        base / name
        for name in LEGACY_LAUNCHER_NAMES
        if name != LAUNCHER_NAME
    ]


def install_startup(
    *,
    directory: Optional[Path] = None,
    python_executable: Optional[str] = None,
) -> Path:
    """Write the Startup launcher. Caller must have user confirmation.

    Idempotent: rewriting the same launcher replaces it in place. Legacy
    visible ``.cmd`` launchers are removed only after the new one is written,
    so next sign-in cannot run both.
    """
    path = launcher_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write bytes so Windows newline translation cannot turn CRLF into CRCRLF.
    path.write_bytes(launcher_contents(python_executable).encode("utf-8"))
    for legacy in _legacy_paths(path.parent):
        try:
            legacy.unlink()
        except FileNotFoundError:
            pass
    return path


def uninstall_startup(*, directory: Optional[Path] = None) -> bool:
    """Remove the Startup launcher (and any legacy one). Returns if any existed."""
    base = Path(directory) if directory is not None else startup_dir()
    removed = False
    for path in [base / LAUNCHER_NAME, *_legacy_paths(base)]:
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        removed = True
    return removed


__all__ = [
    "LAUNCHER_NAME",
    "LEGACY_LAUNCHER_NAMES",
    "install_startup",
    "launcher_command",
    "launcher_contents",
    "launcher_path",
    "startup_dir",
    "uninstall_startup",
]
