"""Timeout kills must work on every platform.

Regression: both helpers below used ``os.killpg(pid, signal.SIGKILL)`` inside
their ``subprocess.TimeoutExpired`` handler. Windows has neither ``killpg`` nor
``SIGKILL``, so the ``AttributeError`` replaced ``TimeoutExpired``, the child was
never killed, and the still-open pipes then blocked the drain — the timeout
protection silently did not exist on Windows.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time

import pytest

from openjarvis.core.utils import kill_process_group
from openjarvis.evals.scorers.swebench_harness import _run_subprocess_hard_timeout
from openjarvis.agents.hybrid.mini_swe_agent import _run_bash

#: ``_run_bash`` launches ``bash``; that helper is meaningless without it.
#: A ``bash`` entry on PATH can still be a launcher that fails to start a
#: shell (the WindowsApps WSL relay without a distro), so probe it once.
def _has_usable_bash() -> bool:
    executable = shutil.which("bash")
    if executable is None:
        return False
    try:
        result = subprocess.run(
            [executable, "-c", "exit 0"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


requires_bash = pytest.mark.skipif(
    not _has_usable_bash(),
    reason="the hybrid agent's bash helper needs a working bash",
)


def _spawn_sleeper(seconds: int = 60) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", f"import time; time.sleep({seconds})"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )


class TestKillProcessGroup:
    def test_kills_a_live_child(self) -> None:
        proc = _spawn_sleeper()
        try:
            assert kill_process_group(proc.pid) is True
            proc.wait(timeout=15)
            assert proc.poll() is not None
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)

    def test_is_quiet_for_an_already_dead_pid(self) -> None:
        proc = _spawn_sleeper(0)
        proc.wait(timeout=10)
        # Must not raise: a group that is already gone is not an error.
        assert kill_process_group(proc.pid) in (True, False)


class TestHardTimeoutHelpers:
    def test_swebench_helper_raises_timeout_and_kills_child(self) -> None:
        """The helper must surface TimeoutExpired, not AttributeError."""
        start = time.monotonic()
        with pytest.raises(subprocess.TimeoutExpired):
            _run_subprocess_hard_timeout(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                cwd=None,
                timeout_s=0.5,
            )
        # Generous bound: this is a hang detector, not a timing assertion.
        assert time.monotonic() - start < 60

    @requires_bash
    def test_mini_swe_agent_helper_raises_timeout(self, tmp_path) -> None:
        """Same contract for the hybrid agent's bash helper."""
        start = time.monotonic()
        with pytest.raises(subprocess.TimeoutExpired):
            _run_bash("sleep 60", tmp_path, timeout=1)
        assert time.monotonic() - start < 60
