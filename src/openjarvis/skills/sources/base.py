"""Source resolver ABC + ResolvedSkill dataclass."""

from __future__ import annotations

import logging
import os
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

# Keep every git invocation non-interactive and time-bounded. A clone of a
# private or mistyped repo otherwise stops on a credential prompt or hangs on a
# dead network with no output, leaving `jarvis skill install` stuck forever
# (#756). ``GIT_TERMINAL_PROMPT=0`` makes git fail instead of prompting, and
# ``GIT_SSH_COMMAND`` disables ssh's own interactive prompt.
_GIT_TIMEOUT_SECONDS = 300
_GIT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_SSH_COMMAND": "ssh -oBatchMode=yes -oStrictHostKeyChecking=accept-new",
}


def _git_env() -> Dict[str, str]:
    """Environment for non-interactive git, merged over the current one."""
    return {**os.environ, **_GIT_ENV}


def _run_git(args: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
    """Run git non-interactively with a hard timeout.

    ``TimeoutExpired`` propagates to the caller so it can be handled alongside
    ``CalledProcessError``; callers that ignore it would turn a hung clone into
    a crashed command instead of a clear error.
    """
    return subprocess.run(
        args,
        env=_git_env(),
        timeout=_GIT_TIMEOUT_SECONDS,
        **kwargs,
    )


@dataclass(slots=True)
class ResolvedSkill:
    """A skill found in an upstream source, ready to import.

    Lightweight — does not include the full SKILL.md body.  The importer
    reads the file from *path* when actually installing.
    """

    name: str
    source: str
    path: Path
    category: str
    description: str
    commit: str
    sidecar_data: Dict[str, Any] = field(default_factory=dict)


class SourceResolver(ABC):
    """Abstract base for a skill source resolver.

    Implementations clone or pull an upstream repo into a cache directory,
    walk the cache to find SKILL.md files, and return ResolvedSkill objects
    that the importer can install.
    """

    name: str = ""
    refresh_warning: str = ""

    @abstractmethod
    def cache_dir(self) -> Path:
        """Where this source clones its repo."""

    @abstractmethod
    def sync(self) -> None:
        """Clone or pull the upstream repo into the cache."""

    @abstractmethod
    def list_skills(self) -> List[ResolvedSkill]:
        """Walk the cache directory and return all discoverable skills."""

    def _sync_git_cache(self, repo_url: str) -> None:
        """Refresh a usable cache best-effort; an initial clone must succeed."""
        cache = self.cache_dir()
        self.refresh_warning = ""
        if (cache / ".git").exists():
            try:
                _run_git(
                    ["git", "-C", str(cache), "pull", "--ff-only"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                if not self.list_skills():
                    raise
                self.refresh_warning = (
                    f"Could not refresh {self.name}; using the existing skill "
                    "cache, which may be stale."
                )
                logging.getLogger(__name__).warning(self.refresh_warning)
        else:
            cache.parent.mkdir(parents=True, exist_ok=True)
            # A timeout on the initial clone is fatal: there is no cache to
            # fall back on, and the caller must learn why it failed. Wrapped so
            # the message names the repo instead of a bare git exit code.
            try:
                _run_git(["git", "clone", repo_url, str(cache)], check=True)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(
                    f"Cloning {self.name} skills timed out after "
                    f"{_GIT_TIMEOUT_SECONDS}s: {repo_url}"
                ) from exc

    def resolve(self, query: str) -> List[ResolvedSkill]:
        """Filter list_skills() by name (substring match).

        Empty *query* returns all skills.
        """
        all_skills = self.list_skills()
        if not query:
            return all_skills
        q = query.lower()
        return [s for s in all_skills if q in s.name.lower()]

    def filter_by_category(self, category: str) -> List[ResolvedSkill]:
        """Return skills whose category exactly matches *category*."""
        return [s for s in self.list_skills() if s.category == category]


__all__ = ["ResolvedSkill", "SourceResolver"]
