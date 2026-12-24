"""Pick a usable pytest temp root when the default one is not writable.

pytest stores every ``tmp_path`` under ``<tempdir>/pytest-of-<user>``. If that
directory already exists and this account cannot write to it -- an orphan left
by an elevated run, a hardened corporate temp directory, a container volume
owned by another uid -- then **every test that requests ``tmp_path`` errors at
setup** with ``PermissionError: [WinError 5]``. That is a host condition, not a
product defect, but on this machine it meant ``tests/memory`` could not run
without an explicit ``--basetemp`` and the recorded suite status depended on a
command-line flag nobody would guess.

pytest already supports an alternative root through ``PYTEST_DEBUG_TEMPROOT``,
read when the base temp directory is first created. This module decides whether
that redirect is needed and what it should be; :mod:`tests.conftest` applies it
before any test runs. The same problem hits the checkout's ``.pytest_cache``
(left by an elevated run, unwritable by this account), which only *warns* but
silently disables ``--lf``/``--ff``; :func:`substitute_cache_dir` decides where
that goes instead.

The redirects are deliberately narrow:

* an explicit ``--basetemp`` always wins (the caller said what they wanted);
* an existing ``PYTEST_DEBUG_TEMPROOT`` is respected;
* the substitutes live under the same temp dir, so cleanup and retention work
  exactly as before;
* the cache substitute is keyed on the checkout name, so two repositories do
  not share a ``lastfailed`` file;
* when nothing can be made writable, nothing is changed -- pytest emits its own
  error rather than this module inventing a third location.
"""

from __future__ import annotations

import getpass
import os
import tempfile
from pathlib import Path
from typing import Optional, Tuple

#: Subdirectory of the system temp dir used as the fallback root. Keeping it
#: inside the temp dir means the OS still cleans it up.
SUBSTITUTE_DIRNAME = "openjarvis-pytest-temproot"

_PROBE_TEMPLATE = ".openjarvis-write-probe-{pid}-{n}"


def _user() -> str:
    """Return the account name pytest uses in its temp directory name.

    Mirrors ``_pytest.tmpdir.get_user`` (``getpass.getuser()``, falling back to
    ``"unknown"``) so the probe and pytest agree on which directory matters.
    """
    try:
        from _pytest.tmpdir import get_user

        return get_user() or "unknown"
    except Exception:  # pragma: no cover - pytest internals moved
        try:
            return getpass.getuser() or "unknown"
        except (ImportError, OSError, KeyError):
            return "unknown"


def is_writable_dir(path: Path) -> bool:
    """Return whether ``path`` can be created *and* written to.

    ``os.access`` lies on Windows for directories with a deny ACE, and
    ``mkdir(exist_ok=True)`` succeeds on an existing unreadable directory only
    if it happens to be reachable. Writing a file is the only check that
    matches what pytest will actually do.
    """
    probe = None
    try:
        path.mkdir(parents=True, exist_ok=True)
        for index in range(100):
            probe = path / _PROBE_TEMPLATE.format(pid=os.getpid(), n=index)
            try:
                probe.write_bytes(b"x")
                break
            except FileExistsError:
                continue
        else:  # pragma: no cover - 100 colliding probe names
            return False
        return True
    except OSError:
        return False
    finally:
        if probe is not None:
            try:
                probe.unlink()
            except OSError:
                pass


def substitute_temproot(
    *,
    temproot: Optional[Path] = None,
    user: Optional[str] = None,
) -> Tuple[Optional[Path], str]:
    """Return ``(root, note)`` for the redirect pytest should use.

    ``(None, "")`` means "the default is fine" *and* "nothing else can be
    tried"; the two cases are deliberately indistinguishable so the caller
    never has to invent a fallback.
    """
    base = Path(temproot) if temproot is not None else Path(tempfile.gettempdir())
    name = user if user is not None else _user()

    default = base / f"pytest-of-{name}"
    if is_writable_dir(default):
        return None, ""

    alternate = base / SUBSTITUTE_DIRNAME
    # pytest appends ``pytest-of-<user>`` to the temproot itself, so probe the
    # exact directory it will create.
    if not is_writable_dir(alternate / f"pytest-of-{name}"):
        return None, ""

    note = (
        f"The pytest temp root {default} is not writable by this account, so "
        f"tmp_path directories are created under {alternate / f'pytest-of-{name}'} "
        f"for this run (set --basetemp to choose another). To restore the "
        f"default, delete {default} and rerun."
    )
    return alternate, note


#: Sibling of the temp root used when the repository's ``.pytest_cache`` is
#: unwritable. Stable per checkout, so ``--lf`` still finds its own file.
CACHE_SUBSTITUTE_PREFIX = "openjarvis-pytest-cache-"


def substitute_cache_dir(
    configured: Path,
    *,
    rootpath: Path,
    temproot: Optional[Path] = None,
) -> Tuple[Optional[Path], str]:
    """Return ``(cache_dir, note)`` when pytest's cache directory is unusable.

    ``.pytest_cache`` lives inside the checkout, so it inherits whatever ACL a
    previous elevated run left behind. pytest only *warns* about the failure,
    but it warns on every run and ``--lf`` silently stops working. The
    substitute is keyed on the checkout's name so two repositories do not share
    a last-failed file.

    ``(None, "")`` means "leave it alone": either the directory is writable, or
    the alternative is not either.
    """
    if is_writable_dir(configured):
        return None, ""

    base = Path(temproot) if temproot is not None else Path(tempfile.gettempdir())
    alternate = base / f"{CACHE_SUBSTITUTE_PREFIX}{rootpath.name}"
    if not is_writable_dir(alternate):
        return None, ""

    note = (
        f"The pytest cache directory {configured} is not writable by this "
        f"account, so the run cache is kept in {alternate} instead "
        f"(--lf and --ff still work, against that directory). To restore the "
        f"default, delete {configured} and rerun."
    )
    return alternate, note
