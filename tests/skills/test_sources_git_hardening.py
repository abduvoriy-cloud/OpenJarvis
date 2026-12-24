"""Git operations in skill sources must never block on a prompt or hang.

``_sync_git_cache`` and ``_read_commit`` shell out to git for third-party repos
that may be private (credential prompt) or unreachable (silent hang). Before
the fix a stuck clone left ``jarvis skill install`` waiting forever, and a
timeout would have been an uncaught ``TimeoutExpired``.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from openjarvis.skills.sources import base as base_mod
from openjarvis.skills.sources.base import SourceResolver, _git_env, _run_git
from openjarvis.skills.sources.github import GitHubResolver


class _Resolver(SourceResolver):
    name = "probe"

    def __init__(self, root: Path) -> None:
        self._root = root

    def cache_dir(self) -> Path:
        return self._root

    def sync(self) -> None:  # pragma: no cover - exercised via _sync_git_cache
        self._sync_git_cache("https://example.invalid/skills.git")

    def list_skills(self):  # noqa: ANN201 - empty cache for these tests
        return []


def test_git_env_disables_interactive_prompts():
    env = _git_env()
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    # BatchMode makes ssh fail instead of asking for a password.
    assert "-oBatchMode=yes" in env["GIT_SSH_COMMAND"]
    # The rest of the environment (PATH, HOME, proxies) must survive.
    import os

    for key in os.environ:
        assert key in env


def test_run_git_passes_timeout_and_env_to_subprocess():
    seen = {}

    def fake_run(args, **kwargs):
        seen["args"] = args
        seen["kwargs"] = kwargs
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        _run_git(["git", "--version"], check=True)

    assert seen["args"] == ["git", "--version"]
    assert seen["kwargs"]["timeout"] == base_mod._GIT_TIMEOUT_SECONDS
    assert seen["kwargs"]["env"]["GIT_TERMINAL_PROMPT"] == "0"


def test_initial_clone_timeout_becomes_a_clear_error(tmp_path):
    resolver = _Resolver(tmp_path / "cache")

    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("git", 300)):
        with pytest.raises(RuntimeError) as excinfo:
            resolver.sync()

    message = str(excinfo.value)
    assert "timed out" in message
    assert "https://example.invalid/skills.git" in message
    # The raised class must not be the bare TimeoutExpired: callers catch
    # CalledProcessError, and a raw TimeoutExpired leaked as an opaque crash.
    assert not isinstance(excinfo.value, subprocess.TimeoutExpired)


def test_refresh_pull_timeout_falls_back_to_the_cache(tmp_path):
    """A hung ``git pull`` on an existing cache must not be fatal."""
    resolver = _Resolver(tmp_path / "cache")
    (resolver.cache_dir() / ".git").mkdir(parents=True)
    # One cached skill so the fallback path is allowed to swallow the failure.
    skill = resolver.cache_dir() / "skills" / "x"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: x\ndescription: d\n---\nbody", encoding="utf-8"
    )
    resolver.list_skills = lambda: [object()]  # type: ignore[method-assign]

    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("git", 300)):
        resolver._sync_git_cache("https://example.invalid/skills.git")

    assert "may be stale" in resolver.refresh_warning


def test_read_commit_returns_empty_on_timeout(tmp_path):
    cache = tmp_path / "cache"
    (cache / ".git").mkdir(parents=True)
    resolver = GitHubResolver(cache, "https://example.invalid/skills.git")

    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("git", 300)):
        assert resolver._read_commit() == ""


@pytest.mark.skipif(
    sys.platform != "win32" and not Path("/bin/sh").exists(),
    reason="needs a shell that can sleep",
)
def test_run_git_really_times_out(tmp_path):
    """End-to-end: a real never-finishing child is bounded by the timeout."""
    # A tiny timeout proves the mechanism without waiting 300 s.
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    original = base_mod._GIT_TIMEOUT_SECONDS
    base_mod._GIT_TIMEOUT_SECONDS = 1
    started = time.perf_counter()
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            _run_git(sleeper, check=True)
    finally:
        base_mod._GIT_TIMEOUT_SECONDS = original
    elapsed = time.perf_counter() - started
    assert elapsed < 15, f"timeout did not fire promptly (took {elapsed:.1f}s)"
