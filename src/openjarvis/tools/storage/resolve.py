"""One implementation of "give me the configured memory backend".

Three call sites need the same thing: ``jarvis ask`` / the SDK
(:func:`openjarvis.cli.ask._get_memory_backend`) and ``SystemBuilder``
(:meth:`openjarvis.system.builder.SystemBuilder._resolve_memory`). They had
drifted: one passed ``db_path`` only for sqlite, the other passed it to every
backend -- which raises ``TypeError`` for ``bm25`` (whose constructor takes no
arguments), so the same config worked from ``jarvis ask`` and failed from the
SDK.

They also disagreed about silence. Both swallowed the failure, so a configured
backend that could not be opened produced a turn with no memory and no signal,
indistinguishable from "the store had no matching document". That is the
failure mode this project has spent several milestones removing.

The policy implemented here:

* A backend that opens is returned.
* A backend that is configured but *cannot* be opened is reported once per
  distinct failure with a message naming the backend, the path and the reason.
  The caller still gets ``None`` -- memory stays optional, it just stops being
  silently optional.
* Repeats of the same failure are logged once. ``jarvis ask`` asks for the
  backend several times per command and ``chat`` builds one per session; a
  warning per call would train the user to ignore it.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "resolve_memory_backend",
    "resolve_memory_facts",
    "reset_memory_backend_warnings",
]

# (what, failure reason) -> already logged. Process-wide on purpose: the same
# broken config reports itself once, not once per call site.
_WARNED: set[tuple[str, str]] = set()


def reset_memory_backend_warnings() -> None:
    """Forget which failures have been reported. Used by tests."""
    _WARNED.clear()


def _warn_once(key: str, reason: str, message: str, *args: Any) -> None:
    signature = (key, reason)
    if signature in _WARNED:
        return
    _WARNED.add(signature)
    logger.warning(message, *args)


def resolve_memory_backend(
    config: Any,
    *,
    purpose: str = "memory context",
    warn: bool = True,
):
    """Instantiate ``config.memory.default_backend`` or explain why not.

    Parameters
    ----------
    config:
        A ``JarvisConfig``. Only ``config.memory.default_backend`` and
        ``config.memory.db_path`` are read.
    purpose:
        What the backend is for, used in the warning text ("memory context",
        "memory tools", ...), so the user knows which feature lost its store.
    warn:
        Set to ``False`` for probing callers that will report the failure
        themselves in a more specific way.
    """
    try:
        import openjarvis.tools.storage  # noqa: F401 -- trigger registration
        from openjarvis.core.registry import MemoryRegistry
    except Exception as exc:  # noqa: BLE001 - an import failure must not crash ask
        if warn:
            _warn_once(
                "<import>",
                repr(exc),
                "Memory storage package failed to import, so %s is disabled: %s",
                purpose,
                exc,
            )
        logger.debug("Memory storage import failed", exc_info=True)
        return None

    memory_cfg = getattr(config, "memory", None)
    key = str(getattr(memory_cfg, "default_backend", "") or "")
    if not key:
        if warn:
            _warn_once(
                "<unset>",
                "empty",
                "No memory backend is configured (memory.default_backend is "
                "empty), so %s is disabled.",
                purpose,
            )
        return None

    if not MemoryRegistry.contains(key):
        if warn:
            available = MemoryRegistry.keys()
            _warn_once(
                key,
                "unregistered",
                "Memory backend %r is configured but not available, so %s is "
                "disabled. Available backends: %s. Check memory.default_backend "
                "and the optional dependencies for that backend.",
                key,
                purpose,
                ", ".join(available) if available else "none registered",
            )
        return None

    db_path = getattr(memory_cfg, "db_path", None)
    try:
        # Only sqlite takes a path. Passing db_path to the others raised
        # TypeError and made an otherwise valid config fail in SystemBuilder.
        if key == "sqlite" and db_path:
            return MemoryRegistry.create(key, db_path=db_path)
        return MemoryRegistry.create(key)
    except Exception as exc:  # noqa: BLE001 - degraded memory, not a crash
        if warn:
            _warn_once(
                key,
                f"{type(exc).__name__}: {exc}",
                "Memory backend %r is configured but could not be opened, so "
                "%s is disabled for this run: %s: %s (path=%s)",
                key,
                purpose,
                type(exc).__name__,
                exc,
                db_path,
            )
        logger.debug("Memory backend %r failed to open", key, exc_info=True)
        return None


def resolve_memory_facts(config: Any, *, purpose: str = "memory context") -> list:
    """Load the configured durable facts, reporting a real failure once.

    ``memory.enabled = False`` is a deliberate choice, not a failure: the
    memory service is off, so there are no facts to load and no warning. A
    store that *is* enabled but cannot be read is different — the user's facts
    exist and are silently missing from the prompt, which is exactly the kind
    of quiet grounding loss this codebase keeps finding.
    """
    memory_cfg = getattr(config, "memory", None)
    if memory_cfg is None or not getattr(memory_cfg, "enabled", False):
        return []

    try:
        from openjarvis.memory import load_configured_facts

        return load_configured_facts(config)
    except Exception as exc:  # noqa: BLE001 - degraded memory, not a crash
        _warn_once(
            "<facts>",
            f"{type(exc).__name__}: {exc}",
            "Stored memory facts could not be read, so %s will run without "
            "them: %s: %s (path=%s)",
            purpose,
            type(exc).__name__,
            exc,
            getattr(memory_cfg, "facts_path", None),
        )
        logger.debug("Memory facts failed to load", exc_info=True)
        return []
