"""Handle-bound file access for allowlisted file writes."""

from __future__ import annotations

import os
import stat
import sys
import uuid
from pathlib import Path
from typing import Sequence

_REPARSE_POINT_ATTRIBUTE = 0x00000400


def _validate_requested_path_shape(path: Path) -> None:
    """Reject Windows NTFS alternate data stream path components."""
    if os.name != "nt":
        return
    try:
        parts = Path(os.path.abspath(path)).parts
    except (OSError, ValueError) as exc:
        raise PermissionError("Invalid path") from exc
    for index, part in enumerate(parts):
        if index == 0 and part.endswith(":\\"):
            continue
        if ":" in part:
            raise PermissionError("NTFS alternate data streams are not allowed")


def _is_link_or_reparse_point(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT_ATTRIBUTE)


def _reject_link_components(path: Path, roots: Sequence[Path]) -> None:
    for root in roots:
        if not _is_within(path, root):
            continue
        try:
            relative = Path(os.path.relpath(path, root))
        except ValueError:
            continue
        if relative == Path("."):
            return
        current = root
        for part in relative.parts:
            if part in ("", ".", ".."):
                return
            current = current / part
            if os.path.lexists(current) and _is_link_or_reparse_point(current):
                raise PermissionError("Symlink or reparse point is not allowed")
        return


def _validate_atomic_destination(target: Path, roots: Sequence[Path]) -> None:
    _validate_requested_path_shape(target)
    _requested_root(target, roots)
    _reject_link_components(target, roots)
    if not os.path.lexists(target):
        return
    try:
        info = os.lstat(target)
    except OSError as exc:
        raise PermissionError("Target could not be inspected safely") from exc
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & _REPARSE_POINT_ATTRIBUTE
    ):
        raise PermissionError("Symlink or reparse point files are not allowed")
    if not stat.S_ISREG(info.st_mode):
        raise PermissionError("Target is not a regular file")
    if getattr(info, "st_nlink", 1) != 1:
        raise PermissionError("Hard-linked files are not allowed")
    from openjarvis.security.file_policy import is_sensitive_file

    if is_sensitive_file(target):
        raise PermissionError("Target file is sensitive")


def open_contained_file(
    path: Path,
    allowed_dirs: Sequence[Path],
    *,
    access: str,
    append: bool = False,
    create_dirs: bool = False,
    expected_identity: tuple[int, ...] | None = None,
) -> tuple[int, Path, tuple[int, ...], bool]:
    """Open a file, validate its opened target, and return the live descriptor."""
    if not allowed_dirs:
        raise PermissionError("No allowed directories are configured")
    _validate_requested_path_shape(path)
    if os.name == "nt":
        return _open_windows(
            path,
            allowed_dirs,
            access=access,
            append=append,
            create_dirs=create_dirs,
            expected_identity=expected_identity,
        )
    return _open_posix(
        path,
        allowed_dirs,
        access=access,
        append=append,
        create_dirs=create_dirs,
        expected_identity=expected_identity,
    )


def _is_within(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath(
            [os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(root))]
        ) == os.path.normcase(os.path.abspath(root))
    except ValueError:
        return False


def _requested_root(path: Path, allowed_dirs: Sequence[Path]) -> Path:
    candidate = Path(os.path.abspath(path))
    for root in allowed_dirs:
        if _is_within(candidate, root):
            return root
    raise PermissionError("Path is outside allowed directories")


def _validate_target(
    path: Path,
    roots: Sequence[Path],
    identity: tuple[int, ...],
    expected_identity: tuple[int, ...] | None,
) -> None:
    if not any(_is_within(path, root) for root in roots):
        raise PermissionError("Opened file is outside allowed directories")
    from openjarvis.security.file_policy import is_sensitive_file

    if is_sensitive_file(path):
        raise PermissionError("Opened file is sensitive")
    if expected_identity is not None and identity != expected_identity:
        raise PermissionError("File changed after verification context was captured")


def _open_posix_directory(path: Path) -> int:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    directory = getattr(os, "O_DIRECTORY", None)
    if nofollow is None or directory is None or os.open not in os.supports_dir_fd:
        raise OSError("Race-resistant directory-relative file access is unavailable")

    fd = os.open(path.anchor, os.O_RDONLY | directory)
    try:
        for component in path.parts[1:]:
            next_fd = os.open(
                component,
                os.O_RDONLY | directory | nofollow,
                dir_fd=fd,
            )
            os.close(fd)
            fd = next_fd
        return fd
    except Exception:
        os.close(fd)
        raise


def _posix_handle_path(fd: int) -> Path:
    if sys.platform.startswith("linux") and Path("/proc/self/fd").is_dir():
        target = os.readlink(f"/proc/self/fd/{fd}")
        if target.endswith(" (deleted)"):
            raise PermissionError("Opened file was removed during validation")
        return Path(target)
    if sys.platform == "darwin":
        import fcntl

        target = fcntl.fcntl(fd, 50, b"\0" * 4096).split(b"\0", 1)[0]
        if not target:
            raise OSError("Could not resolve opened file path")
        return Path(os.fsdecode(target))
    raise OSError("Race-resistant handle path validation is unavailable")


def _open_posix(
    path: Path,
    allowed_dirs: Sequence[Path],
    *,
    access: str,
    append: bool,
    create_dirs: bool,
    expected_identity: tuple[int, ...] | None,
) -> tuple[int, Path, tuple[int, ...], bool]:
    root = _requested_root(path, allowed_dirs)
    candidate = Path(os.path.abspath(path))
    relative = Path(os.path.relpath(candidate, root))
    parts = relative.parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise PermissionError("Invalid allowlisted path")

    parent_fd = _open_posix_directory(root)
    file_fd = None
    created = False
    try:
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        for component in parts[:-1]:
            try:
                next_fd = os.open(
                    component,
                    directory_flags,
                    dir_fd=parent_fd,
                )
            except FileNotFoundError:
                if not create_dirs:
                    raise
                os.mkdir(component, dir_fd=parent_fd)
                next_fd = os.open(
                    component,
                    directory_flags,
                    dir_fd=parent_fd,
                )
            os.close(parent_fd)
            parent_fd = next_fd

        if access == "read":
            flags = os.O_RDONLY | os.O_NOFOLLOW
            file_fd = os.open(parts[-1], flags, dir_fd=parent_fd)
        elif access == "write":
            flags = os.O_WRONLY | os.O_NOFOLLOW
            if append:
                flags |= os.O_APPEND
            try:
                file_fd = os.open(
                    parts[-1],
                    flags | os.O_CREAT | os.O_EXCL,
                    0o600,
                    dir_fd=parent_fd,
                )
                created = True
            except FileExistsError:
                file_fd = os.open(parts[-1], flags, dir_fd=parent_fd)
        else:
            raise ValueError(f"Unsupported file access mode: {access}")

        stat_result = os.fstat(file_fd)
        actual_path = _posix_handle_path(file_fd)
        if not stat.S_ISREG(stat_result.st_mode):
            raise PermissionError("Target is not a regular file")
        if getattr(stat_result, "st_nlink", 1) != 1:
            raise PermissionError("Hard-linked files are not allowed")
        identity = (stat_result.st_dev, stat_result.st_ino)
        _validate_target(actual_path, allowed_dirs, identity, expected_identity)
        return file_fd, actual_path, identity, created
    except Exception:
        if file_fd is not None:
            os.close(file_fd)
        raise
    finally:
        os.close(parent_fd)


def _windows_path(handle: int) -> Path:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetFinalPathNameByHandleW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    kernel32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    length = kernel32.GetFinalPathNameByHandleW(
        wintypes.HANDLE(handle),
        buffer,
        len(buffer),
        0,
    )
    if length == 0 or length >= len(buffer):
        raise ctypes.WinError(ctypes.get_last_error())
    target = buffer.value
    if target.startswith("\\\\?\\UNC\\"):
        target = "\\\\" + target[8:]
    elif target.startswith("\\\\?\\"):
        target = target[4:]
    return Path(target)


def _delete_windows_handle(handle: int) -> None:
    import ctypes
    from ctypes import wintypes

    class _FileDispositionInfo(ctypes.Structure):
        _fields_ = [("DeleteFile", ctypes.c_ubyte)]

    info = _FileDispositionInfo(True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.SetFileInformationByHandle.restype = wintypes.BOOL
    kernel32.SetFileInformationByHandle(
        wintypes.HANDLE(handle),
        4,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )


def _open_windows(
    path: Path,
    allowed_dirs: Sequence[Path],
    *,
    access: str,
    append: bool,
    create_dirs: bool,
    expected_identity: tuple[int, ...] | None,
) -> tuple[int, Path, tuple[int, ...], bool]:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    if access not in {"read", "write"}:
        raise ValueError(f"Unsupported file access mode: {access}")
    if create_dirs and not path.parent.is_dir():
        raise PermissionError(
            "Safe creation of missing directories is unavailable on Windows"
        )
    _requested_root(path, allowed_dirs)

    class _ByHandleFileInformation(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.GetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_ByHandleFileInformation),
    ]
    kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    generic_access = 0x80000000 if access == "read" else 0x40000000
    share_mode = 0x00000001 | 0x00000002
    open_reparse_point = 0x00200000
    flags = 0x00000080 | open_reparse_point
    invalid_handle = ctypes.c_void_p(-1).value

    handle = kernel32.CreateFileW(
        str(path),
        generic_access,
        share_mode,
        None,
        3 if access == "read" else 1,
        flags,
        None,
    )
    created = access == "write"
    if handle == invalid_handle and access == "write":
        error = ctypes.get_last_error()
        if error not in (80, 183):
            raise ctypes.WinError(error)
        handle = kernel32.CreateFileW(
            str(path),
            generic_access,
            share_mode,
            None,
            3,
            flags,
            None,
        )
        created = False
    if handle == invalid_handle:
        raise ctypes.WinError(ctypes.get_last_error())

    try:
        info = _ByHandleFileInformation()
        if not kernel32.GetFileInformationByHandle(
            wintypes.HANDLE(handle),
            ctypes.byref(info),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.dwFileAttributes & 0x00000400:
            raise PermissionError("Reparse-point files are not allowed")
        if info.dwFileAttributes & 0x00000010:
            raise PermissionError("Target is not a regular file")
        if info.nNumberOfLinks != 1:
            raise PermissionError("Hard-linked files are not allowed")

        actual_path = _windows_path(handle)
        identity = (
            info.dwVolumeSerialNumber,
            info.nFileIndexHigh,
            info.nFileIndexLow,
        )
        _validate_target(actual_path, allowed_dirs, identity, expected_identity)

        fd_flags = os.O_BINARY | (os.O_RDONLY if access == "read" else os.O_WRONLY)
        if append:
            fd_flags |= os.O_APPEND
        fd = msvcrt.open_osfhandle(int(handle), fd_flags)
        handle = None
        return fd, actual_path, identity, created
    except Exception:
        if handle not in (None, invalid_handle):
            if created:
                _delete_windows_handle(handle)
            kernel32.CloseHandle(wintypes.HANDLE(handle))
        raise


def atomic_write_contained(
    path: Path,
    allowed_dirs: Sequence[Path],
    data: bytes,
    *,
    append: bool = False,
    create_dirs: bool = False,
    expected_identity: tuple[int, ...] | None = None,
) -> tuple[Path, tuple[int, ...], bool]:
    """Atomically replace an allowlisted file, preserving the original on error.

    The payload is written to a same-directory temporary file through
    :func:`open_contained_file`, flushed and fsynced, then renamed into place
    with :func:`os.replace`.  Any failure before the rename removes the
    temporary file and leaves the original target untouched.
    """
    if not allowed_dirs:
        raise PermissionError("No allowed directories are configured")
    target = Path(os.path.abspath(path))
    _validate_atomic_destination(target, allowed_dirs)
    target_existed = os.path.lexists(target)
    if expected_identity is not None and not target_existed:
        raise PermissionError("File changed after verification context was captured")
    created = not target_existed

    temp_fd: int | None = None
    temp_path: Path | None = None
    for _ in range(8):
        candidate = target.parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
        try:
            fd, actual_temp, identity, temp_created = open_contained_file(
                candidate,
                allowed_dirs,
                access="write",
                create_dirs=create_dirs,
            )
        except FileExistsError:
            continue
        if not temp_created:
            os.close(fd)
            continue
        temp_fd = fd
        temp_path = actual_temp
        break
    if temp_fd is None or temp_path is None:
        raise OSError("Could not allocate a temporary file for atomic write")

    try:
        if append and target_existed:
            read_fd, _, _, _ = open_contained_file(
                target,
                allowed_dirs,
                access="read",
                expected_identity=expected_identity,
            )
            source = os.fdopen(read_fd, "rb")
        elif expected_identity is not None:
            read_fd, _, _, _ = open_contained_file(
                target,
                allowed_dirs,
                access="read",
                expected_identity=expected_identity,
            )
            os.close(read_fd)
            source = None
        else:
            source = None
        try:
            with os.fdopen(temp_fd, "wb") as handle:
                temp_fd = None
                if source is not None:
                    while True:
                        chunk = source.read(1_048_576)
                        if not chunk:
                            break
                        handle.write(chunk)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            if source is not None:
                source.close()
        _validate_atomic_destination(target, allowed_dirs)
        os.replace(temp_path, target)
        return target, identity, created
    except Exception:
        if temp_fd is not None:
            try:
                os.close(temp_fd)
            except OSError:
                pass
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise
