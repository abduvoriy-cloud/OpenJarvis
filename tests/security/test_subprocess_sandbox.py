"""Tests for subprocess sandbox — secure process execution."""

from __future__ import annotations

import os
import shlex
import sys
import tempfile
import time

import pytest

from openjarvis.core import get_python_executable
from openjarvis.security.subprocess_sandbox import (
    _SAFE_ENV_VARS,
    _WINDOWS_BASE_ENV_VARS,
    build_safe_env,
    kill_process_tree,
    run_sandboxed,
)


def _pid_alive(psutil, pid: int) -> bool:
    """True while *pid* is running (zombies count as gone)."""
    try:
        process = psutil.Process(pid)
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False

#: The sandbox filters the environment; the shell builtins that express its
#: contract differ per platform (``pwd``/``sleep`` vs ``cd``/``timeout``).
IS_POSIX = sys.platform != "win32"


def _py(code: str) -> str:
    """Quote a Python snippet so both ``cmd.exe`` and POSIX shells run it.

    ``shlex.quote`` produces POSIX single quotes, which ``cmd.exe`` passes to
    Python literally (``The filename, directory name, or volume label syntax is
    incorrect``). Quoting with the interpreter's own argv quoting is portable.
    """
    return f"{shlex.quote(get_python_executable())} -c {shlex.quote(code)}"


def _zzz_command() -> str:
    """A command guaranteed not to finish within the test's timeout."""
    if IS_POSIX:
        return "sleep 60"
    # ``ping -n N 127.0.0.1`` needs no interactive console and is present on
    # every supported Windows build; 60 echoes take well over a second.
    return "ping -n 60 127.0.0.1 > NUL"


# ---------------------------------------------------------------------------
# build_safe_env tests
# ---------------------------------------------------------------------------


class TestBuildSafeEnv:
    def test_only_safe_vars_included(self) -> None:
        env = build_safe_env()
        # Windows additionally needs COMSPEC/PATHEXT/SystemRoot for its shell
        # to resolve any command at all; that set is explicit, not a leak.
        safe_keys = set(_SAFE_ENV_VARS)
        if sys.platform == "win32":
            safe_keys |= set(_WINDOWS_BASE_ENV_VARS)
        for key in env:
            assert key in safe_keys, f"{key} is not in the safe allowlist"

    def test_passthrough_works(self) -> None:
        os.environ["MY_CUSTOM_VAR_FOR_TEST"] = "hello"
        try:
            env = build_safe_env(passthrough=["MY_CUSTOM_VAR_FOR_TEST"])
            assert env.get("MY_CUSTOM_VAR_FOR_TEST") == "hello"
        finally:
            del os.environ["MY_CUSTOM_VAR_FOR_TEST"]

    def test_extra_vars_added(self) -> None:
        env = build_safe_env(extra={"FOO": "bar", "BAZ": "qux"})
        assert env["FOO"] == "bar"
        assert env["BAZ"] == "qux"

    def test_unlisted_vars_are_dropped(self) -> None:
        os.environ["LEAKY_TEST_SECRET"] = "do-not-pass"
        try:
            env = build_safe_env()
            assert "LEAKY_TEST_SECRET" not in env
        finally:
            del os.environ["LEAKY_TEST_SECRET"]


# ---------------------------------------------------------------------------
# run_sandboxed tests
# ---------------------------------------------------------------------------


class TestRunSandboxed:
    def test_simple_echo(self) -> None:
        result = run_sandboxed("echo hello", timeout=10.0)
        assert result.returncode == 0
        assert "hello" in result.stdout
        assert not result.timed_out
        assert not result.killed

    def test_timeout_kills_process(self) -> None:
        result = run_sandboxed(_zzz_command(), timeout=1.0)
        assert result.timed_out
        assert result.killed
        assert result.returncode == -1

    def test_working_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            if IS_POSIX:
                command = "pwd"
            else:
                # ``cd`` with no args prints the cwd on Windows.
                command = "cd"
            result = run_sandboxed(command, working_dir=tmpdir, timeout=10.0)
            assert result.returncode == 0, result.stderr
            # Windows may report the 8.3 short form; compare case-insensitively
            # on the leaf name, which is unique in a temp dir.
            from pathlib import Path

            leaf = Path(tmpdir).name.lower()
            assert leaf in result.stdout.strip().lower()

    def test_env_isolation(self) -> None:
        os.environ["TEST_SECRET"] = "super_secret_value"
        try:
            result = run_sandboxed(
                'echo "val=$TEST_SECRET"',
                timeout=10.0,
            )
            assert result.returncode == 0
            assert "super_secret_value" not in result.stdout
        finally:
            del os.environ["TEST_SECRET"]

    def test_output_truncation(self) -> None:
        # Generate output larger than max_output_bytes. ``echo`` of a long
        # literal works in both cmd.exe and POSIX sh, unlike a quoted Python
        # one-liner (shlex's POSIX quoting is not cmd.exe quoting).
        result = run_sandboxed(f"echo {'A' * 200}", timeout=10.0, max_output_bytes=50)
        assert result.returncode == 0, result.stderr
        assert len(result.stdout) <= 50
        assert result.stdout
        # Truncation was previously silent; it is now reported.
        assert result.output_truncated is True

    def test_untruncated_output_is_not_flagged(self) -> None:
        result = run_sandboxed("echo hello", timeout=10.0, max_output_bytes=50)

        assert result.output_truncated is False

    def test_large_output_does_not_buffer_in_this_process(self, tmp_path) -> None:
        """``max_output_bytes`` must bound allocation, not only the result.

        Regression: ``communicate()`` read the whole stream first. Measured
        before the fix: 200 MB printed, 400 MB peak Python heap, 1 KB returned.
        """
        import tracemalloc

        script = tmp_path / "spam.py"
        script.write_text(
            "import sys\n"
            "chunk = 'x' * 65536\n"
            "for _ in range(3200):\n"  # 200 MB
            "    sys.stdout.write(chunk)\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )
        command = f'"{get_python_executable()}" "{script}"'

        tracemalloc.start()
        try:
            result = run_sandboxed(command, timeout=120.0, max_output_bytes=1024)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert result.returncode == 0, result.stderr
        assert len(result.stdout) == 1024
        assert result.output_truncated is True
        # Generous: the point is that it is not proportional to 200 MB.
        assert peak < 20 * 1024 * 1024, f"peak {peak / (1024 * 1024):.1f} MB"

    def test_timeout_kills_the_settled_process_tree(self, tmp_path) -> None:
        """``killed`` is a claim; this checks the OS agrees, grandchildren too."""
        child_pid_file = tmp_path / "child.pid"
        grandchild_pid_file = tmp_path / "grandchild.pid"
        script = tmp_path / "spawn_tree.py"
        script.write_text(
            "import os, subprocess, sys, time\n"
            f"pid_file = {str(child_pid_file)!r}\n"
            f"gc_file = {str(grandchild_pid_file)!r}\n"
            "gc = subprocess.Popen(\n"
            "    [sys.executable, '-c', 'import time; time.sleep(120)']\n"
            ")\n"
            "open(gc_file, 'w').write(str(gc.pid))\n"
            "open(pid_file, 'w').write(str(os.getpid()))\n"
            "time.sleep(120)\n",
            encoding="utf-8",
        )
        command = f'"{get_python_executable()}" "{script}"'

        result = run_sandboxed(command, timeout=5.0)

        assert result.timed_out is True
        assert result.killed is True
        child = int(child_pid_file.read_text())
        grandchild = int(grandchild_pid_file.read_text())
        psutil = pytest.importorskip("psutil")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and (
            _pid_alive(psutil, child) or _pid_alive(psutil, grandchild)
        ):
            time.sleep(0.05)
        if _pid_alive(psutil, child):
            psutil.Process(child).kill()
        if _pid_alive(psutil, grandchild):
            psutil.Process(grandchild).kill()

        assert not _pid_alive(psutil, child), "the process itself survived"
        assert not _pid_alive(psutil, grandchild), "the grandchild survived"

    def test_non_zero_exit_code(self) -> None:
        result = run_sandboxed("exit 42", timeout=10.0)
        assert result.returncode == 42
        assert not result.timed_out

    def test_unknown_command_reports_result_not_raise(self) -> None:
        """An unresolvable command is a result, never an exception.

        Regression: on Windows the sandbox raised ``AttributeError`` from
        ``preexec_fn=os.setsid`` for *every* call, because that is neither an
        ``OSError`` nor handled. The contract is a populated ``SandboxResult``.
        """
        result = run_sandboxed("this-command-does-not-exist-xyzzy", timeout=10.0)
        assert result.returncode != 0
        assert result.stderr


# ---------------------------------------------------------------------------
# kill_process_tree tests
# ---------------------------------------------------------------------------


class TestKillProcessTree:
    def test_no_crash_on_nonexistent_pid(self) -> None:
        # Should not raise on a PID that doesn't exist
        kill_process_tree(999999999)
