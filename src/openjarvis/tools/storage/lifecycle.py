"""Age and trust interpretation for the document-memory lifecycle.

Document memory (``tools.storage``) and automatic fact memory (``memory``) are
separate subsystems, but the safety rules for shedding stored content are the
same and are easy to get subtly wrong:

* an unreadable timestamp is **unknown age**, never "very old";
* only the backend's own ``auto`` tier may expire unattended;
* a blank erasure query is an error, not a wildcard.

The helpers here are the single implementation of the timestamp/trust decoding
used by :mod:`openjarvis.tools.storage.sqlite`, the CLI and the automatic sweep.
The store still owns the schema; this module owns the interpretation.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: 1970-01-01T00:00:00Z expressed as a Julian day number.
JULIAN_DAY_UNIX_EPOCH = 2440587.5

#: Plausible Julian-day range for a document timestamp: 1858-11-17 to
#: 2118-12-31. The Rust backend writes ``julianday('now')`` (~2.46 million).
_JULIAN_PLAUSIBLE = (2_400_000.0, 2_600_000.0)

#: Plausible Unix-epoch range: 2000-01-01 to 2100-01-01. Legacy databases (and
#: hand-written ones) may carry seconds since the epoch instead. The two ranges
#: do not overlap, so a value can be classified without guessing.
_UNIX_PLAUSIBLE = (946_684_800.0, 4_102_444_800.0)

_SECONDS_PER_DAY = 86400.0


def document_created_at(raw: Any) -> Optional[float]:
    """Decode a stored ``created_at`` into Unix seconds, or ``None``.

    ``None`` means the age is genuinely unknown (``NULL``, zero, negative, NaN
    or outside both plausible ranges). Callers must treat it as "do not expire"
    rather than substituting 0, which would make every legacy document look
    infinitely old.
    """
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    # NaN is not equal to itself; infinities fall outside both ranges.
    if value != value:
        return None

    low, high = _JULIAN_PLAUSIBLE
    if low <= value <= high:
        return (value - JULIAN_DAY_UNIX_EPOCH) * _SECONDS_PER_DAY

    low, high = _UNIX_PLAUSIBLE
    if low <= value <= high:
        return value

    return None


def document_trust(metadata: Any) -> str:
    """Return the ``trust`` tier stored in document *metadata*, or ``""``.

    Metadata is free-form JSON persisted by callers, so this never raises: an
    unparseable blob, a non-object, or a non-string tier is a legacy/unknown
    document. Only the exact lower-case tier names used by ``memory.store`` are
    meaningful; anything else fails closed (and is therefore never expired).
    """
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except (TypeError, ValueError):
            return ""
    if not isinstance(metadata, dict):
        return ""
    trust = metadata.get("trust")
    return trust if isinstance(trust, str) else ""


def document_age_label(
    created_at: Optional[float], *, now: Optional[float] = None
) -> str:
    """Human age for a document, or ``"?"`` when the timestamp is unknown.

    Mirrors the fact-lifecycle label: ``<1d``, ``12d``, ``future?`` for clock
    skew, and ``?`` for unknown age. Unknown age is shown distinctly because
    expiry preserves such documents.
    """
    if created_at is None or created_at <= 0:
        return "?"
    moment = time.time() if now is None else float(now)
    days = (moment - created_at) / _SECONDS_PER_DAY
    if days < 0:
        return "future?"
    if days < 1:
        return "<1d"
    return f"{int(days)}d"


def configured_document_ttl_days(config: Any) -> float:
    """Read ``[tools.storage] document_ttl_days`` defensively.

    ``0`` (the default) disables ageing. A malformed value is treated as
    disabled and reported, because a typo must never delete documents.
    """
    memory_cfg = getattr(config, "memory", None)
    raw = getattr(memory_cfg, "document_ttl_days", 0.0)
    try:
        days = float(raw or 0.0)
    except (TypeError, ValueError):
        logger.warning(
            "Ignoring non-numeric document_ttl_days=%r; document ageing is disabled",
            raw,
        )
        return 0.0
    if days < 0:
        logger.warning(
            "Ignoring negative document_ttl_days=%r; document ageing is disabled", raw
        )
        return 0.0
    return days


#: Failures already reported. ``jarvis ask`` resolves the backend more than once
#: per command and a long-lived server sweeps repeatedly; one warning per distinct
#: reason is enough to be actionable without training the user to ignore it.
_WARNED: set[tuple[str, str]] = set()


def reset_document_lifecycle_warnings() -> None:
    """Forget which sweep failures were reported. Used by tests."""
    _WARNED.clear()


def _warn_once(key: str, message: str, *args: Any) -> None:
    if key in _WARNED:
        return
    _WARNED.add(key)
    logger.warning(message, *args)


def sweep_document_memory(
    config: Any,
    *,
    backend: Any = None,
    purpose: str = "document memory",
) -> int:
    """Apply the configured document TTL once and return how many were removed.

    This is the unattended path. It is a no-op unless ``document_ttl_days`` is
    positive, and it never raises: a store that cannot expire (or is broken)
    must not take down ``jarvis serve``/``ask``. The failure is reported once,
    naming the purpose, so a configured TTL that silently does nothing is
    visible.

    ``backend`` may be injected to avoid constructing a second store; when it
    is omitted the configured backend is resolved through the normal single
    construction path.
    """
    days = configured_document_ttl_days(config)
    if days <= 0:
        return 0

    owned = backend is None
    if backend is None:
        from openjarvis.tools.storage.resolve import resolve_memory_backend

        backend = resolve_memory_backend(config, purpose=purpose)
    if backend is None:
        return 0

    try:
        expired = backend.expire_documents(ttl_seconds=days * _SECONDS_PER_DAY)
    except NotImplementedError:
        _warn_once(
            "unsupported",
            "Document ageing is configured but this memory backend cannot expire "
            "documents; %s will keep every chunk.",
            purpose,
        )
    except Exception as exc:  # noqa: BLE001 - ageing must never break a run
        _warn_once(
            f"{type(exc).__name__}:{exc}",
            "Document ageing failed for %s; nothing was removed this run: %s: %s",
            purpose,
            type(exc).__name__,
            exc,
        )
        logger.debug("Document ageing failed", exc_info=True)
    else:
        if expired:
            logger.info(
                "Document memory: expired %d chunk(s) older than %g day(s)",
                len(expired),
                days,
            )
        return len(expired)
    finally:
        # A backend resolved here is short-lived; close it if it supports
        # closing. An injected backend belongs to the caller.
        if owned and hasattr(backend, "close"):
            try:
                backend.close()
            except Exception:  # noqa: BLE001 - cleanup must not mask the result
                logger.debug("Closing the memory backend failed", exc_info=True)

    return 0


__all__ = [
    "JULIAN_DAY_UNIX_EPOCH",
    "configured_document_ttl_days",
    "document_age_label",
    "document_created_at",
    "document_trust",
    "reset_document_lifecycle_warnings",
    "sweep_document_memory",
]
