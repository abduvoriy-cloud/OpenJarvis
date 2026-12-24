"""Helpers for resolving CLI tool selections."""

from __future__ import annotations

from typing import Any


def _normalize_tool_names(value: Any) -> list[str]:
    """Normalize configured tool names from string or list-like values."""
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, (list, tuple, set)):
        names = []
        for item in value:
            text = str(item).strip()
            if text:
                names.append(text)
        return names

    text = str(value).strip()
    return [text] if text else []


def resolve_tool_names(
    cli_value: str | None,
    *configured_values: Any,
    default: Any = (),
) -> list[str]:
    """Resolve tool names, preferring explicit CLI values over config fallbacks.

    ``default`` is returned only when neither the CLI nor any configured value
    named a tool. It is opt-in because callers differ: ``jarvis ask`` and
    ``jarvis chat`` want the safe built-in set so a planned step can act, while
    a command that is *checking* which tools the user enabled must not be told
    the defaults are enabled on their behalf.
    """
    cli_names = _normalize_tool_names(cli_value)
    if cli_names:
        return cli_names

    for configured in configured_values:
        names = _normalize_tool_names(configured)
        if names:
            return names

    return _normalize_tool_names(default)
