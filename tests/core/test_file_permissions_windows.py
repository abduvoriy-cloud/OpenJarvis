"""Regression tests for owner-only file permissions (secrets and key material).

Historically these helpers relied on ``os.chmod(path, 0o600)`` alone. On POSIX
that is meaningful; on Windows it only toggles the read-only attribute, so the
credential file and the trace verification key were left readable by every
local account while the code looked correct. These tests assert the platform's
real access-control mechanism so the no-op cannot pass silently again.
"""

from __future__ import annotations

import os

import pytest

from openjarvis.security.file_utils import (
    acl_principal_sids,
    current_user_sid,
    secure_create,
    secure_mkdir,
    secure_write_text,
)

pytestmark = pytest.mark.skipif(
    os.name != "nt",
    reason="Windows DACL hardening is only meaningful on Windows",
)


def _assert_owner_only(path) -> None:
    assert acl_principal_sids(path) == [current_user_sid()], (
        f"{path} is not restricted to the current user"
    )


def test_secure_write_text_is_owner_only(tmp_path):
    target = tmp_path / "secret.txt"
    secure_write_text(target, "top secret", mode=0o600)

    _assert_owner_only(target)
    assert target.read_text(encoding="utf-8") == "top secret"


def test_secure_write_text_replaces_inherited_acl(tmp_path):
    """An existing world-readable file must be tightened, not left as-is."""
    target = tmp_path / "existing.txt"
    target.write_text("before", encoding="utf-8")
    # A freshly created file inherits Everyone/Users/Authenticated Users.
    assert len(acl_principal_sids(target)) > 1

    secure_write_text(target, "after", mode=0o600)

    _assert_owner_only(target)


def test_secure_create_is_owner_only(tmp_path):
    target = tmp_path / "created.txt"
    secure_create(target, mode=0o600)

    _assert_owner_only(target)


def test_secure_mkdir_is_owner_only(tmp_path):
    directory = tmp_path / "private-dir"
    secure_mkdir(directory, mode=0o700)

    _assert_owner_only(directory)


def test_chmod_alone_would_not_have_passed(tmp_path):
    """Pins the premise: os.chmod(0o600) does not restrict Windows access."""
    target = tmp_path / "only-chmod.txt"
    target.write_text("x", encoding="utf-8")

    os.chmod(target, 0o600)

    # The bug being fixed: this does not become owner-only.
    assert acl_principal_sids(target) != [current_user_sid()]


def test_trace_verification_key_is_owner_only(tmp_path):
    """The HMAC key that signs trace verification records must be private."""
    from openjarvis.traces.store import _load_or_create_verification_key

    db_path = str(tmp_path / "traces.db")
    key = _load_or_create_verification_key(db_path)

    assert len(key) == 32
    key_path = tmp_path / "traces.db.verification-key"
    _assert_owner_only(key_path)

    # Reading it again returns the same key, so hardening did not break reload.
    assert _load_or_create_verification_key(db_path) == key


def test_credential_backup_is_owner_only(tmp_path):
    """A corrupt credential file is moved aside; the copy keeps its secrets."""
    from openjarvis.core.credentials import load_credentials

    cred_path = tmp_path / "credentials.toml"
    cred_path.write_text("this is not valid toml [[[", encoding="utf-8")

    assert load_credentials(path=cred_path) == {}

    backups = list(tmp_path.glob("credentials.toml.corrupt-*"))
    assert len(backups) == 1
    _assert_owner_only(backups[0])
