"""Tests for secure file creation helpers (Section 4).

The mode-bit assertions here are POSIX-only: Windows ``os.chmod`` cannot encode
a mode (``stat`` always reports ``0o777``), so the equivalent Windows guarantee
is the owner-only DACL, asserted in
``tests/core/test_file_permissions_windows.py``.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

import pytest

posix_mode_bits = pytest.mark.skipif(
    os.name == "nt",
    reason="Windows chmod cannot express mode bits; DACL coverage is in "
    "tests/core/test_file_permissions_windows.py",
)


class TestSecureMkdir:
    """secure_mkdir should create directories with 0o700."""

    @posix_mode_bits
    def test_creates_directory_with_700(self) -> None:
        from openjarvis.security.file_utils import secure_mkdir

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "secure_dir"
            result = secure_mkdir(target)
            assert result.is_dir()
            mode = stat.S_IMODE(os.stat(target).st_mode)
            assert mode == 0o700

    def test_creates_parent_directories(self) -> None:
        from openjarvis.security.file_utils import secure_mkdir

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "a" / "b" / "c"
            result = secure_mkdir(target)
            assert result.is_dir()

    @posix_mode_bits
    def test_existing_directory_gets_permission_fix(self) -> None:
        from openjarvis.security.file_utils import secure_mkdir

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "existing"
            target.mkdir(mode=0o755)
            secure_mkdir(target)
            mode = stat.S_IMODE(os.stat(target).st_mode)
            assert mode == 0o700


class TestSecureCreate:
    """secure_create should create files with 0o600."""

    @posix_mode_bits
    def test_creates_file_with_600(self) -> None:
        from openjarvis.security.file_utils import secure_create

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "secure_file.db"
            result = secure_create(target)
            assert result.exists()
            mode = stat.S_IMODE(os.stat(target).st_mode)
            assert mode == 0o600

    @posix_mode_bits
    def test_existing_file_gets_permission_fix(self) -> None:
        from openjarvis.security.file_utils import secure_create

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "existing.db"
            target.write_text("data")
            os.chmod(target, 0o644)
            secure_create(target)
            mode = stat.S_IMODE(os.stat(target).st_mode)
            assert mode == 0o600

    @posix_mode_bits
    def test_creates_parent_directory_with_700(self) -> None:
        from openjarvis.security.file_utils import secure_create

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "sub" / "file.db"
            secure_create(target)
            parent_mode = stat.S_IMODE(os.stat(target.parent).st_mode)
            assert parent_mode == 0o700


def test_refuses_empty_or_dot_path_without_touching_anything(monkeypatch):
    """An empty path is not the current directory.

    ``Path("")`` is ``Path(".")``. Before this guard, ``secure_create(Path(""))``
    chmod'ed the process's working directory and, on Windows, replaced its
    DACL (41s for a repo root with inherited entries). It must now refuse
    before any filesystem call.
    """
    from openjarvis.security import file_utils

    touched: list[str] = []
    monkeypatch.setattr(file_utils.os, "chmod", lambda *a, **k: touched.append("chmod"))
    monkeypatch.setattr(
        file_utils, "restrict_to_current_user", lambda _p: touched.append("acl")
    )

    for bad in (Path(""), Path(".")):
        with pytest.raises(ValueError, match="file path"):
            file_utils.secure_create(bad)

    assert touched == []


def test_mkdir_of_current_directory_is_a_quiet_noop(monkeypatch):
    """The cwd is a legitimate parent, so mkdir accepts it but does nothing."""
    from openjarvis.security import file_utils

    touched: list[str] = []
    monkeypatch.setattr(file_utils.os, "chmod", lambda *a, **k: touched.append("chmod"))
    monkeypatch.setattr(
        file_utils, "restrict_to_current_user", lambda _p: touched.append("acl")
    )

    assert file_utils.secure_mkdir(Path(".")) == Path(".")
    assert touched == []
