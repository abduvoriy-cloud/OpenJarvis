"""Secure file and directory creation helpers.

All OpenJarvis data files under ``~/.openjarvis/`` should be created
through these helpers to ensure consistent, restrictive permissions.

POSIX and Windows enforce this very differently. On POSIX a mode is real. On
Windows ``os.chmod`` only toggles the read-only attribute: ``os.chmod(p, 0o600)``
leaves the file world-readable (``st_mode`` still reports ``0o666``) because
access is controlled by the DACL, not by POSIX mode bits. Claiming "0o600" on
Windows is therefore a silent no-op that would leave secrets readable by every
local account. :func:`restrict_to_current_user` replaces the DACL with a single
owner-only ACE instead.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


def current_user_sid() -> str:
    """Return the current Windows user's SID string, e.g. ``S-1-5-21-...``.

    Raises ``OSError`` on failure and ``RuntimeError`` on non-Windows hosts.
    """
    if os.name != "nt":
        raise RuntimeError("current_user_sid() is only available on Windows")

    import ctypes
    import ctypes.wintypes as wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

    TOKEN_QUERY = 0x0008
    TokenUser = 1

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)
    ):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken failed")
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, TokenUser, None, 0, ctypes.byref(size))
        if not size.value:
            raise OSError(ctypes.get_last_error(), "Could not size token user")
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(
            token, TokenUser, buffer, size, ctypes.byref(size)
        ):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation failed")
        token_user_sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        sid_string = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(
            ctypes.c_void_p(token_user_sid), ctypes.byref(sid_string)
        ):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW failed")
        try:
            return sid_string.value
        finally:
            kernel32.LocalFree(sid_string)
    finally:
        kernel32.CloseHandle(token)


def acl_principal_sids(path: Path) -> list[str]:
    """Return the SID of each allow/deny ACE on *path*'s DACL, in order.

    Exists so tests can assert the access-control invariant on Windows without
    parsing ``icacls`` output, which is locale-encoded and therefore not
    portable or reliably assertable.
    """
    if os.name != "nt":
        raise RuntimeError("acl_principal_sids() is only available on Windows")

    import ctypes
    import ctypes.wintypes as wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetAce.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetAce.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

    SE_FILE_OBJECT = 1
    DACL_SECURITY_INFORMATION = 0x00000004

    dacl = ctypes.c_void_p()
    security_descriptor = ctypes.c_void_p()
    result = advapi32.GetNamedSecurityInfoW(
        str(path),
        SE_FILE_OBJECT,
        DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(security_descriptor),
    )
    if result != 0:
        raise OSError(result, "GetNamedSecurityInfoW failed")

    sids: list[str] = []
    try:
        if not dacl.value:
            return sids
        # ACL: AclRevision(1) Sbz1(1) AclSize(2) AceCount(2) Sbz2(2)
        header = ctypes.string_at(dacl.value, 8)
        ace_count = int.from_bytes(header[4:6], "little")
        for index in range(ace_count):
            ace = ctypes.c_void_p()
            if not advapi32.GetAce(dacl, index, ctypes.byref(ace)):
                continue
            # ACE_HEADER: AceType(1) AceFlags(1) AceSize(2), then Mask(4), SID.
            ace_header = ctypes.string_at(ace.value, 8)
            if ace_header[0] not in (0x00, 0x01):  # ACCESS_ALLOWED / DENIED
                continue
            sid_string = wintypes.LPWSTR()
            if advapi32.ConvertSidToStringSidW(
                ctypes.c_void_p(ace.value + 8), ctypes.byref(sid_string)
            ):
                sids.append(sid_string.value)
                kernel32.LocalFree(sid_string)
    finally:
        kernel32.LocalFree(security_descriptor)
    return sids


def restrict_to_current_user(path: Path) -> bool:
    """Restrict *path* to the current user only, where the platform requires it.

    Returns ``True`` when a real restriction was applied. On POSIX this is a
    no-op returning ``False``: :func:`os.chmod` with ``0o600`` already does the
    job there, and re-implementing it would only add risk.

    On Windows the file's DACL is replaced with a single allow-full-control ACE
    for the current user, with inheritance disabled, so previously inherited
    ``Everyone`` / ``Users`` / ``Authenticated Users`` entries stop applying.
    Uses ``ctypes`` rather than shelling out to ``icacls`` because ``icacls``
    output is locale-encoded (not UTF-8) and parsing it would be unreliable.
    """
    if os.name != "nt":
        return False

    import ctypes
    import ctypes.wintypes as wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    advapi32.ConvertStringSidToSidW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.ConvertStringSidToSidW.restype = wintypes.BOOL
    advapi32.InitializeAcl.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
    advapi32.InitializeAcl.restype = wintypes.BOOL
    advapi32.AddAccessAllowedAceEx.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    advapi32.AddAccessAllowedAceEx.restype = wintypes.BOOL
    advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD

    ACL_REVISION = 2
    ACL_BUFFER_SIZE = 4096
    FILE_ALL_ACCESS = 0x1F01FF
    SE_FILE_OBJECT = 1
    DACL_SECURITY_INFORMATION = 0x00000004
    PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
    # OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE
    INHERIT_TO_CHILDREN = 0x01 | 0x02

    is_directory = path.is_dir()
    inherit_flags = INHERIT_TO_CHILDREN if is_directory else 0

    sid_text = current_user_sid()
    sid = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW(sid_text, ctypes.byref(sid)):
        raise OSError(ctypes.get_last_error(), "ConvertStringSidToSidW failed")
    try:
        acl = ctypes.create_string_buffer(ACL_BUFFER_SIZE)
        if not advapi32.InitializeAcl(acl, ACL_BUFFER_SIZE, ACL_REVISION):
            raise OSError(ctypes.get_last_error(), "InitializeAcl failed")
        if not advapi32.AddAccessAllowedAceEx(
            acl, ACL_REVISION, inherit_flags, FILE_ALL_ACCESS, sid
        ):
            raise OSError(ctypes.get_last_error(), "AddAccessAllowedAceEx failed")
        # A directory's DACL stays inheritable so files created inside it
        # inherit owner-only access. It is only hardened immediately after
        # creation (see ``secure_mkdir``), while it is still empty, so
        # protecting it cannot retroactively strip access from existing
        # children. For files, protection is what removes inherited
        # Everyone/Users/Authenticated Users entries.
        security_flags = (
            DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION
        )
        result = advapi32.SetNamedSecurityInfoW(
            str(path),
            SE_FILE_OBJECT,
            security_flags,
            None,
            None,
            acl,
            None,
        )
        if result != 0:
            raise OSError(result, "SetNamedSecurityInfoW failed")
    finally:
        kernel32.LocalFree(sid)
    return True


def secure_mkdir(path: Path, mode: int = 0o700) -> Path:
    """Create a directory with restrictive permissions.

    Creates parent directories as needed, then sets *mode* on the target
    directory. On Windows the DACL is replaced with an owner-only, inheritable
    ACE, since ``os.chmod`` cannot express this.

    A directory that already existed is *not* re-hardened: tightening a
    directory's DACL would retroactively remove inherited access from the
    files already inside it, making them unreadable. Existing files are
    hardened individually by :func:`secure_write_text`, which is where the
    actual secrets live.
    """
    # ``Path("")`` is ``Path(".")``: the current working directory, which
    # already exists. It is the legitimate parent of a bare relative filename
    # (``secure_create(Path("foo.db"))``), so it must be accepted - but it must
    # never be chmod'ed or re-hardened on someone's behalf.
    if str(path).strip() in {"", "."} or Path(str(path).strip()) == Path("."):
        return path
    created = not path.exists()
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, mode)
    if created:
        restrict_to_current_user(path)
    return path


def secure_create(path: Path, mode: int = 0o600) -> Path:
    """Ensure a file exists with restrictive permissions.

    Creates the parent directory with ``0o700`` if needed, touches the
    file if it doesn't exist, and sets *mode* on it. On Windows the DACL is
    replaced with an owner-only ACE.

    An empty path is refused rather than treated as the current directory.
    ``Path("")`` is ``Path(".")``, so a caller that passed a blank
    configuration value would otherwise chmod - and, on Windows, rewrite the
    DACL of - whatever directory the process happened to start in. That both
    changes permissions nobody asked to change and is very slow (measured at
    41s for a repo root with inherited entries), which is what made it worth
    a guard rather than a comment.
    """
    raw = str(path).strip()
    if raw in {"", "."} or Path(raw) == Path("."):
        raise ValueError(
            "secure_create requires a file path; refusing an empty path or "
            "the current directory because it would change the permissions "
            "of the working directory"
        )
    secure_mkdir(path.parent, mode=0o700)
    if not path.exists():
        path.touch()
    os.chmod(path, mode)
    restrict_to_current_user(path)
    return path


def secure_write_text(
    path: Path,
    content: str,
    *,
    mode: int = 0o600,
    encoding: str = "utf-8",
) -> Path:
    """Atomically replace *path* with owner-only text content.

    The temporary file is created in the destination directory so
    :func:`os.replace` remains atomic. Permissions are restricted before
    secret bytes are written, then re-applied after replacement for platforms
    whose replace semantics preserve the destination's prior mode.
    """
    secure_mkdir(path.parent, mode=0o700)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary_path = Path(temporary_name)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, mode)
        # Windows has no fchmod and os.chmod only toggles read-only, so
        # restrict the temporary file's DACL before any secret bytes land in it.
        if os.name == "nt":
            restrict_to_current_user(temporary_path)
        with os.fdopen(fd, "w", encoding=encoding) as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
        os.chmod(path, mode)
        # os.replace preserves the destination directory entry, so re-apply
        # the DACL to the final path rather than trusting the temp file's.
        if os.name == "nt":
            restrict_to_current_user(path)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        temporary_path.unlink(missing_ok=True)
        raise
    return path


def secure_write_json(path: Path, payload: Any, *, mode: int = 0o600) -> Path:
    """Atomically persist JSON with restrictive permissions."""
    return secure_write_text(
        path,
        json.dumps(payload, indent=2),
        mode=mode,
        encoding="utf-8",
    )
