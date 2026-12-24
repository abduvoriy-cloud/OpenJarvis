"""Explicit workspace authorization management (Mission 8.4).

Authorization is recorded only as the ``[security] allowed_dirs`` list in the
user's ``config.toml``.  This module never guesses a workspace, never expands a
selection to its parent, and never authorizes a home directory or filesystem
root.  Every helper is fail-closed: anything that cannot be validated is
rejected before the configuration file is touched.
"""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, List, Optional

from openjarvis.security.workspace_audit import root_identifier, workspace_identifier

WORKSPACE_TOOL_NAMES = (
    "workspace_list",
    "workspace_search",
    "workspace_read",
    "workspace_analyze",
)

_REPARSE_POINT = 0x400


class WorkspaceAuthorizationError(ValueError):
    """Raised when an authorization request is invalid or unsafe."""


@dataclass(slots=True)
class WorkspaceAuthorization:
    """One configured workspace root and its current effective state."""

    workspace_id: str
    root_id: str
    path: str
    configured_path: str
    exists: bool
    active: bool
    status: str  # active | missing | invalid
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_id": self.workspace_id,
            "root_id": self.root_id,
            "path": self.path,
            "configured_path": self.configured_path,
            "exists": self.exists,
            "active": self.active,
            "status": self.status,
            "reason": self.reason,
        }


@dataclass(slots=True)
class AuthorizationChange:
    """Outcome of an explicit authorize/remove operation."""

    ok: bool
    action: str  # authorized | already_authorized | removed | not_found | rejected
    message: str
    changed: bool = False
    workspace: Optional[WorkspaceAuthorization] = None
    config_path: str = ""
    tools_added: List[str] | None = None
    tools_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "message": self.message,
            "changed": self.changed,
            "workspace": self.workspace.to_dict() if self.workspace else None,
            "config_path": self.config_path,
            "tools_added": list(self.tools_added or []),
            "tools_enabled": self.tools_enabled,
        }


def resolve_config_path() -> Path:
    """Return the active config file path, matching ``load_config``."""
    override = os.environ.get("OPENJARVIS_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    from openjarvis.core.paths import get_config_path

    return get_config_path()


def _norm(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _is_link_or_reparse_point(path: Path) -> bool:
    try:
        result = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(result.st_mode):
        return True
    attributes = getattr(result, "st_file_attributes", 0)
    return bool(attributes & _REPARSE_POINT)


@contextmanager
def _exclusive_config_lock(config_path: Path) -> Iterator[None]:
    """Serialize config edits across processes with a sidecar lock file."""
    from openjarvis.security.file_utils import restrict_to_current_user, secure_mkdir

    secure_mkdir(config_path.parent)
    lock_path = config_path.with_name(config_path.name + ".workspace-lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.chmod(lock_path, 0o600)
        restrict_to_current_user(lock_path)
        if os.name == "nt":
            import msvcrt

            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _parse_document(path: Path) -> Any:
    import tomlkit

    if not path.exists():
        return tomlkit.document()
    try:
        return tomlkit.parse(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - surface a precise config error
        raise WorkspaceAuthorizationError(
            f"Cannot parse config file {path}: {exc}"
        ) from exc


def _allowed_dirs_from_doc(doc: Any) -> List[str]:
    security = doc.get("security")
    if security is None:
        return []
    allowed = security.get("allowed_dirs", [])
    if not isinstance(allowed, (list, tuple)) and not hasattr(allowed, "__iter__"):
        raise WorkspaceAuthorizationError(
            "security.allowed_dirs in config.toml must be a list of paths"
        )
    if isinstance(allowed, (str, bytes)):
        raise WorkspaceAuthorizationError(
            "security.allowed_dirs in config.toml must be a list of paths"
        )
    entries: List[str] = []
    for item in allowed:
        if not isinstance(item, str) or not item.strip():
            raise WorkspaceAuthorizationError(
                "security.allowed_dirs contains an empty or non-string entry"
            )
        entries.append(item)
    return entries


def _validate_new_root(raw: Any) -> Path:
    """Validate an explicit workspace root and return its canonical path."""
    if not isinstance(raw, (str, os.PathLike)):
        raise WorkspaceAuthorizationError("Workspace path must be a string")
    text = os.fspath(raw)
    if not isinstance(text, str) or not text.strip():
        raise WorkspaceAuthorizationError("Workspace path must not be empty")
    if "\x00" in text:
        raise WorkspaceAuthorizationError("Workspace path contains a NUL byte")
    candidate = Path(text).expanduser()
    if ".." in candidate.parts:
        raise WorkspaceAuthorizationError(
            "'..' path components are not accepted; pass the exact workspace root"
        )
    if not candidate.is_absolute():
        raise WorkspaceAuthorizationError("Workspace path must be absolute")
    if _is_link_or_reparse_point(candidate):
        raise WorkspaceAuthorizationError(
            "Refusing to authorize a symlink, junction, or reparse point"
        )
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise WorkspaceAuthorizationError("Workspace path does not exist") from exc
    except (OSError, RuntimeError) as exc:
        raise WorkspaceAuthorizationError(f"Cannot resolve workspace path: {exc}") from exc
    if not resolved.is_dir():
        raise WorkspaceAuthorizationError("Workspace path must be a directory")
    if resolved.parent == resolved:
        raise WorkspaceAuthorizationError(
            "Refusing to authorize a filesystem root directory"
        )
    try:
        home = Path.home().resolve()
        home.relative_to(resolved)
    except ValueError:
        pass
    else:
        raise WorkspaceAuthorizationError(
            "Refusing to authorize a home directory or one of its ancestors; "
            "choose a specific project directory"
        )
    # Re-check after resolution in case a parent component was swapped.
    if _is_link_or_reparse_point(resolved):
        raise WorkspaceAuthorizationError(
            "Refusing to authorize a path that resolves to a link"
        )
    return resolved


def _describe_entry(raw: str) -> WorkspaceAuthorization:
    try:
        candidate = Path(raw).expanduser()
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        return WorkspaceAuthorization(
            workspace_id="",
            root_id="",
            path=str(raw),
            configured_path=str(raw),
            exists=False,
            active=False,
            status="invalid",
            reason=f"unresolvable: {type(exc).__name__}",
        )
    exists = resolved.exists()
    reason = ""
    status = "active"
    link = _is_link_or_reparse_point(candidate) or _is_link_or_reparse_point(resolved)
    if link:
        status = "invalid"
        reason = "symlink, junction, or reparse point"
    elif not exists:
        status = "missing"
        reason = "directory does not exist"
    elif not resolved.is_dir():
        status = "invalid"
        reason = "not a directory"
    try:
        wid = workspace_identifier(resolved)
        rid = root_identifier(resolved)
    except Exception:  # noqa: BLE001
        wid = ""
        rid = ""
    return WorkspaceAuthorization(
        workspace_id=wid,
        root_id=rid,
        path=str(resolved),
        configured_path=str(raw),
        exists=bool(exists and resolved.is_dir()),
        active=status == "active",
        status=status,
        reason=reason,
    )


def list_authorizations(config_path: Path | str | None = None) -> List[WorkspaceAuthorization]:
    """Inspect configured workspace roots without creating or editing files."""
    path = Path(config_path).expanduser().resolve() if config_path else resolve_config_path()
    if not path.exists():
        return []
    doc = _parse_document(path)
    return [_describe_entry(raw) for raw in _allowed_dirs_from_doc(doc)]


def _enabled_tool_names(doc: Any) -> List[str]:
    names: List[str] = []
    for section_name, key in (("tools", "enabled"), ("agent", "tools")):
        section = doc.get(section_name)
        if section is None:
            continue
        raw = section.get(key, "")
        if isinstance(raw, str):
            values = [part.strip() for part in raw.split(",") if part.strip()]
        elif isinstance(raw, (list, tuple)) or hasattr(raw, "__iter__"):
            values = [str(item).strip() for item in raw if str(item).strip()]
        else:
            values = []
        for value in values:
            if value not in names:
                names.append(value)
    return names


def workspace_tools_enabled(config_path: Path | str | None = None) -> bool:
    """Return True when every workspace tool is named in config tools lists."""
    path = Path(config_path).expanduser().resolve() if config_path else resolve_config_path()
    if not path.exists():
        return False
    try:
        doc = _parse_document(path)
    except WorkspaceAuthorizationError:
        return False
    enabled = set(_enabled_tool_names(doc))
    return all(name in enabled for name in WORKSPACE_TOOL_NAMES)


def _enable_workspace_tools_in_doc(doc: Any) -> List[str]:
    import tomlkit

    if "tools" not in doc:
        doc.add("tools", tomlkit.table())
    tools = doc["tools"]
    existing = tools.get("enabled")
    if existing is None:
        names: List[str] = []
    elif isinstance(existing, str):
        names = [part.strip() for part in existing.split(",") if part.strip()]
    elif isinstance(existing, (list, tuple)) or hasattr(existing, "__iter__"):
        names = [str(item).strip() for item in existing if str(item).strip()]
    else:
        raise WorkspaceAuthorizationError(
            "[tools].enabled in config.toml must be a list or comma-separated string"
        )
    added = [name for name in WORKSPACE_TOOL_NAMES if name not in names]
    if not added:
        return []
    names.extend(added)
    if isinstance(existing, str):
        tools["enabled"] = ", ".join(names)
    else:
        array = tomlkit.array()
        for name in names:
            array.append(name)
        tools["enabled"] = array
    return added


def _write_document(path: Path, doc: Any) -> None:
    import tomlkit

    from openjarvis.security.file_utils import secure_write_text

    secure_write_text(path, tomlkit.dumps(doc), mode=0o600, encoding="utf-8")


def authorize_workspace(
    raw_path: Any,
    *,
    config_path: Path | str | None = None,
    enable_tools: bool = False,
) -> AuthorizationChange:
    """Explicitly add one workspace root to ``[security] allowed_dirs``."""
    path = Path(config_path).expanduser().resolve() if config_path else resolve_config_path()
    try:
        root = _validate_new_root(raw_path)
    except WorkspaceAuthorizationError as exc:
        return AuthorizationChange(
            ok=False,
            action="rejected",
            message=str(exc),
            config_path=str(path),
        )
    canonical = str(root)
    key = _norm(root)
    with _exclusive_config_lock(path):
        doc = _parse_document(path)
        allowed = _allowed_dirs_from_doc(doc)
        already = False
        for entry in allowed:
            try:
                if _norm(Path(entry).expanduser().resolve(strict=False)) == key:
                    already = True
                    break
            except (OSError, RuntimeError, ValueError):
                continue
        changed = False
        tools_added: List[str] = []
        if not already:
            import tomlkit

            if "security" not in doc:
                doc.add("security", tomlkit.table())
            security = doc["security"]
            array = tomlkit.array()
            for entry in allowed:
                array.append(entry)
            array.append(canonical)
            security["allowed_dirs"] = array
            changed = True
        if enable_tools:
            tools_added = _enable_workspace_tools_in_doc(doc)
            if tools_added:
                changed = True
        if changed:
            _write_document(path, doc)
    described = _describe_entry(canonical)
    enabled = workspace_tools_enabled(path)
    if already and not tools_added:
        action = "already_authorized"
        message = f"Workspace is already authorized: {canonical}"
        ok = True
    else:
        action = "authorized"
        parts = []
        if not already:
            parts.append(f"Authorized workspace {described.workspace_id}: {canonical}")
        else:
            parts.append(f"Workspace was already authorized: {canonical}")
        if tools_added:
            parts.append("Enabled tools: " + ", ".join(tools_added))
        message = ". ".join(parts)
        ok = True
    return AuthorizationChange(
        ok=ok,
        action=action,
        message=message,
        changed=changed,
        workspace=described,
        config_path=str(path),
        tools_added=tools_added,
        tools_enabled=enabled,
    )


def _resolve_removal_match(identifier: Any, allowed: List[str]) -> tuple[set[int], Optional[WorkspaceAuthorization]]:
    ident = str(identifier or "").strip()
    if not ident:
        return set(), None
    match_indices: set[int] = set()
    described_match: Optional[WorkspaceAuthorization] = None
    # Match by workspace id or root id first.
    for index, raw in enumerate(allowed):
        info = _describe_entry(raw)
        if ident in {info.workspace_id, info.root_id} and ident:
            match_indices.add(index)
            if described_match is None:
                described_match = info
    if match_indices:
        return match_indices, described_match
    # Otherwise match an absolute path (existing or not).
    candidate = Path(ident).expanduser()
    if candidate.is_absolute() and ".." not in candidate.parts:
        try:
            wanted = _norm(candidate.resolve(strict=False))
        except (OSError, RuntimeError, ValueError):
            wanted = ""
        if wanted:
            for index, raw in enumerate(allowed):
                try:
                    entry_key = _norm(Path(raw).expanduser().resolve(strict=False))
                except (OSError, RuntimeError, ValueError):
                    continue
                if entry_key == wanted:
                    match_indices.add(index)
                    if described_match is None:
                        described_match = _describe_entry(raw)
    return match_indices, described_match


def remove_workspace(
    identifier: Any,
    *,
    config_path: Path | str | None = None,
) -> AuthorizationChange:
    """Remove an authorization by workspace id, root id, or absolute path."""
    path = Path(config_path).expanduser().resolve() if config_path else resolve_config_path()
    if not path.exists():
        return AuthorizationChange(
            ok=False,
            action="not_found",
            message="No configuration file exists; no workspace is authorized.",
            config_path=str(path),
        )
    with _exclusive_config_lock(path):
        doc = _parse_document(path)
        allowed = _allowed_dirs_from_doc(doc)
        match_indices, described = _resolve_removal_match(identifier, allowed)
        if not match_indices:
            return AuthorizationChange(
                ok=False,
                action="not_found",
                message=f"No authorized workspace matches {identifier!r}.",
                config_path=str(path),
            )
        import tomlkit

        security = doc.get("security")
        array = tomlkit.array()
        for index, entry in enumerate(allowed):
            if index not in match_indices:
                array.append(entry)
        if security is None:
            doc.add("security", tomlkit.table())
            security = doc["security"]
        security["allowed_dirs"] = array
        _write_document(path, doc)
    return AuthorizationChange(
        ok=True,
        action="removed",
        message=(
            f"Removed workspace authorization "
            f"{described.workspace_id if described else identifier}: "
            f"{described.path if described else identifier}"
        ),
        changed=True,
        workspace=described,
        config_path=str(path),
        tools_enabled=workspace_tools_enabled(path),
    )


__all__ = [
    "AuthorizationChange",
    "WORKSPACE_TOOL_NAMES",
    "WorkspaceAuthorization",
    "WorkspaceAuthorizationError",
    "authorize_workspace",
    "list_authorizations",
    "remove_workspace",
    "resolve_config_path",
    "workspace_tools_enabled",
]
