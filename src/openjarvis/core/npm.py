"""Portable npm executable resolution.

On Windows npm is the ``npm.cmd`` shim. ``CreateProcess`` does not resolve
``.cmd`` from a bare name, so ``subprocess.run(["npm", ...])`` raises
``FileNotFoundError`` even when Node.js is installed and on ``PATH``. Every
caller that shells out to npm must resolve the real executable first.

``shutil.which`` itself honours ``PATHEXT`` on Windows, but explicit candidate
ordering keeps the behaviour identical across Python versions and makes the
lookup testable without a Windows host.
"""

from __future__ import annotations

import os
import shutil
from typing import List, Optional, Tuple


def npm_candidates() -> Tuple[str, ...]:
    """Return the executable names to try, most portable first.

    ``shutil.which("npm")`` already resolves ``npm.CMD`` through ``PATHEXT``
    on Windows, so the bare name comes first; the explicit shim spellings are
    a fallback for hosts whose ``PATHEXT`` was changed.
    """
    if os.name == "nt":
        return ("npm", "npm.cmd", "npm.exe")
    return ("npm",)


def find_npm() -> Optional[str]:
    """Return the absolute path to npm, or ``None`` when it is absent."""
    for name in npm_candidates():
        found = shutil.which(name)
        if found:
            return found
    return None


def npm_argv(*args: str) -> List[str]:
    """Return an argv list that runs npm with *args* on this host.

    Raises :class:`FileNotFoundError` (not a bare ``RuntimeError``) so callers
    can convert it into an actionable setup message.
    """
    executable = find_npm()
    if executable is None:
        raise FileNotFoundError("npm")
    return [executable, *args]


__all__ = ["find_npm", "npm_argv", "npm_candidates"]
