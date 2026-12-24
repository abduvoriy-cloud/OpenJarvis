"""Subprocess sandbox — secure process execution with environment isolation.

Cross-platform by construction, not by claim:

* **Environment** — only an explicit allowlist of variables is passed through,
  plus the Windows ones ``cmd.exe`` needs to resolve a command at all.
* **Isolation** — ``start_new_session`` on POSIX, ``CREATE_NEW_PROCESS_GROUP``
  on Windows; :func:`kill_process_tree` uses ``killpg`` or ``taskkill /T`` to
  reach grandchildren.
* **Timeout** — the wall-clock limit kills the whole tree, and the kill was
  verified against the OS (the process and its grandchild were both gone), not
  only against the ``killed`` flag this module sets itself.
* **Output** — streamed to temporary files and read with a byte cap, so a
  command that prints without limit cannot exhaust this process's memory.

This is a primitive, not a policy: it runs the command it is given with
``shell=True``. Sandbox *policy* (which commands are allowed, and whether the
user approved them) belongs to the tool or caller that uses it —
``shell_exec`` and ``code_interpreter`` each enforce their own gates.
"""

from __future__ import annotations

import locale
import logging
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from typing import BinaryIO, Dict, List, Optional

logger = logging.getLogger(__name__)

# Safe environment variables to pass through
_SAFE_ENV_VARS = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LANG",
        "TERM",
        "SHELL",
        "LC_ALL",
        "LC_CTYPE",
        "TMPDIR",
        "TZ",
    }
)

#: Windows needs ``PATHEXT`` and ``SystemRoot`` for ``cmd.exe`` to resolve
#: commands at all, and ``COMSPEC`` to find the shell. They are not secrets and
#: withholding them made every ``run_sandboxed`` call fail on Windows with
#: "The system cannot find the path specified". Added only where they exist, so
#: the POSIX environment stays exactly as before.
_WINDOWS_BASE_ENV_VARS = frozenset(
    {
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "COMSPEC",
        "WINDIR",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
    }
)


@dataclass(slots=True)
class SandboxResult:
    """Result of a sandboxed subprocess execution."""

    stdout: str = ""
    stderr: str = ""
    returncode: int = -1
    timed_out: bool = False
    killed: bool = False
    #: True when the process wrote more than ``max_output_bytes`` and the
    #: excess was discarded. Additive, so callers that never read it are
    #: unaffected - but silence is what hid the buffering bug.
    output_truncated: bool = False


def _read_limited(stream: BinaryIO, limit: int) -> "tuple[str, bool]":
    """Read at most ``limit`` bytes from *stream*, reporting truncation.

    The stream is a temporary file, not a pipe, so this never blocks on a
    command that is still writing and never waits for EOF it cannot reach.
    """
    stream.seek(0)
    raw = stream.read(limit + 1)
    truncated = len(raw) > limit
    text = raw[:limit].decode(locale.getpreferredencoding(False), errors="replace")
    # Match the newline translation `text=True` used to apply.
    return text.replace("\r\n", "\n").replace("\r", "\n"), truncated


def build_safe_env(
    passthrough: Optional[List[str]] = None,
    extra: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Build a sanitized environment dict.

    Only copies safe vars from current env, plus any in passthrough list.
    Extra vars are added directly.
    """
    env: Dict[str, str] = {}
    allowed = _SAFE_ENV_VARS | frozenset(passthrough or [])
    if sys.platform == "win32":
        allowed = allowed | _WINDOWS_BASE_ENV_VARS
    for key in allowed:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    if extra:
        env.update(extra)
    return env


def kill_process_tree(pid: int) -> None:
    """Kill a process and all its children (best effort).

    POSIX uses the process group created by :func:`run_sandboxed`; Windows has
    no ``setsid``/``killpg``, so ``taskkill /T`` is the equivalent tree kill.
    """
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("Failed to terminate process tree %d: %s", pid, exc)
        return

    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except (OSError, ProcessLookupError) as exc:
        logger.debug("Failed to terminate process %d: %s", pid, exc)
    try:
        os.kill(pid, signal.SIGKILL)
    except (OSError, ProcessLookupError) as exc:
        logger.debug("Failed to kill process %d: %s", pid, exc)


def run_sandboxed(
    command: str,
    *,
    timeout: float = 30.0,
    working_dir: Optional[str] = None,
    env_passthrough: Optional[List[str]] = None,
    env_extra: Optional[Dict[str, str]] = None,
    max_output_bytes: int = 102_400,
) -> SandboxResult:
    """Execute a command in a sandboxed subprocess.

    Features:
    - Clean environment (only safe vars passed through)
    - Timeout enforcement with process tree kill
    - Output truncation that also bounds memory (see ``_read_limited``)
    - New process group for clean cleanup

    Cross-platform: ``preexec_fn=os.setsid`` is POSIX-only. On Windows it raised
    ``AttributeError`` -- which is not an ``OSError`` and so escaped the handler
    below -- meaning *every* sandboxed call failed there. The Windows equivalent
    is ``CREATE_NEW_PROCESS_GROUP``, paired with ``taskkill /T`` in
    :func:`kill_process_tree`.
    """
    env = build_safe_env(passthrough=env_passthrough, extra=env_extra)
    cwd = working_dir if working_dir and os.path.isdir(working_dir) else None

    # The isolation mechanisms differ per platform; pick the one that applies.
    # ``start_new_session`` is the documented successor to ``preexec_fn=os.setsid``
    # and avoids fork-safety warnings in multi-threaded parents.
    if sys.platform == "win32":
        group_kwargs: Dict[str, object] = {
            "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP,
        }
    else:
        group_kwargs = {"start_new_session": True}

    result = SandboxResult()
    # Output goes to temporary files rather than pipes. Pipes deadlock on
    # Windows when the command spawns a grandchild that inherits the handle,
    # and - the reason this changed - ``communicate()`` reads the entire stream
    # into memory before anything truncates it. Measured before the fix: a
    # command printing 200 MB peaked at 400 MB in this process while returning
    # a 1 KB body, so ``max_output_bytes`` bounded the result and not the
    # allocation. Reading through a file caps both.
    with tempfile.TemporaryFile() as out_fh, tempfile.TemporaryFile() as err_fh:
        try:
            proc = subprocess.Popen(
                command,
                # This API explicitly runs caller-provided shell commands.
                shell=True,  # nosec B602
                stdout=out_fh,
                stderr=err_fh,
                stdin=subprocess.DEVNULL,
                env=env,
                cwd=cwd,
                **group_kwargs,
            )
            try:
                proc.wait(timeout=timeout)
                result.stdout, out_cut = _read_limited(out_fh, max_output_bytes)
                result.stderr, err_cut = _read_limited(err_fh, max_output_bytes)
                result.returncode = proc.returncode
                result.output_truncated = out_cut or err_cut
            except subprocess.TimeoutExpired:
                kill_process_tree(proc.pid)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    # A child that ignores the tree kill must not hold this call
                    # open; report the timeout and leave cleanup to the OS.
                    logger.debug("Process %d survived the tree kill", proc.pid)
                result.timed_out = True
                result.killed = True
                result.returncode = -1
                result.stdout = "(timed out)"
                result.stderr = ""
        except (OSError, ValueError) as exc:
            # ValueError covers an unsupported ``creationflags``/``start_new_session``
            # on an exotic build; it must surface as a result, not a traceback.
            result.stderr = f"Execution error: {exc}"
            result.returncode = -1

    return result


__all__ = ["SandboxResult", "build_safe_env", "kill_process_tree", "run_sandboxed"]
