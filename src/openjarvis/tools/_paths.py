"""Default directory allow-list for the filesystem tools."""

from __future__ import annotations

import os
from typing import Any, List, Optional


def validate_allowed_dirs(allowed_dirs: object) -> List[str]:
    """Validate an active policy without interpreting None as an ambient default."""
    if not isinstance(allowed_dirs, (list, tuple)) or any(
        not isinstance(directory, (str, os.PathLike))
        or not isinstance(os.fspath(directory), str)
        or not os.fspath(directory).strip()
        or "\x00" in os.fspath(directory)
        for directory in allowed_dirs
    ):
        raise ValueError(
            "security.allowed_dirs must be a list of non-empty paths "
            "without NUL bytes"
        )
    return [os.fspath(directory) for directory in allowed_dirs]


def http_request_kwargs(config: Any = None) -> dict[str, Any]:
    """Bind ``http_request`` to the active SSRF policy when a config was supplied.

    Security settings default to the protective value: a missing config or a
    missing attribute leaves SSRF protection on. Nothing in this helper can
    enable the bypass by accident - only an explicit ``false`` in the loaded
    ``[security]`` section does.
    """
    if config is None:
        return {"ssrf_protection": True}
    security = getattr(config, "security", None)
    return {
        "ssrf_protection": bool(getattr(security, "ssrf_protection", True))
    }


def file_tool_kwargs(name: str, config: Any = None) -> dict[str, Any]:
    """Bind native file tools to the caller's config when one was supplied."""
    if (
        name not in {
            "file_read",
            "file_write",
            "apply_patch",
            "browser_screenshot",
            "workspace_list",
            "workspace_search",
            "workspace_read",
            "workspace_analyze",
        }
        or config is None
    ):
        return {}
    kwargs: dict[str, Any] = {
        "allowed_dirs": validate_allowed_dirs(config.security.allowed_dirs)
    }
    if name == "file_read":
        # Passed explicitly so the tool never re-reads ambient configuration;
        # the caller's active policy stays the only source of truth.
        kwargs["allow_read_anywhere"] = bool(
            getattr(config.security, "allow_read_anywhere", False)
        )
    return kwargs


def resolve_allowed_dirs(allowed_dirs: Optional[List[str]]) -> List[str]:
    """Return *allowed_dirs*, or ``[security] allowed_dirs`` from the config.

    An empty list means no paths are allowed. Invalid or unreadable
    configuration must never silently remove a restriction.
    """
    if allowed_dirs is None:
        from openjarvis.core.config import load_config

        allowed_dirs = load_config().security.allowed_dirs
    return validate_allowed_dirs(allowed_dirs)


def resolve_read_anywhere(allowed_dirs: Optional[List[str]]) -> bool:
    """Whether reads are explicitly unrestricted for this tool instance.

    Only consulted when the caller passed no explicit policy, so an explicit
    ``allowed_dirs=[]`` can never be widened by ambient configuration.
    """
    if allowed_dirs is not None:
        return False
    from openjarvis.core.config import load_config

    return bool(getattr(load_config().security, "allow_read_anywhere", False))
