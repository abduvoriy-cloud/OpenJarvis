"""Shared optional ResourceManager admission helpers for inference paths.

The admission layer is deliberately best-effort: when no resource manager is
configured (or injection is explicitly disabled with ``app.state.resource_manager
= False``), requests run without admission. When a manager is present, refusal
messages are credential-redacted and HTTP/SSE wrappers release their slot on
every exit path.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from openjarvis.server.error_utils import internal_error_detail

logger = logging.getLogger("openjarvis.server")

RESOURCE_ADMISSION_TIMEOUT_S = 5.0
_DEFAULT_REFUSAL_PREFIX = "Resource temporarily unavailable"


def resolve_resource_manager(app_state: Any):
    """Resolve an optional resource manager for a request's app state.

    ``app_state.resource_manager is False`` opts out; an injected non-None
    manager is used directly; otherwise the process-wide manager is used.
    Resolution failures degrade to ``None`` so admission stays optional.
    """
    value = getattr(app_state, "resource_manager", None)
    if value is False:
        return None
    if value is not None:
        return value
    try:
        from openjarvis.system.resource_manager import get_resource_manager

        return get_resource_manager()
    except Exception:
        return None


def is_resource_admission_error(exc: BaseException) -> bool:
    return type(exc).__name__ in {"ResourceExhausted", "ResourceBusy"}


def resource_admission_detail(exc: BaseException) -> str:
    from openjarvis.observability.redaction import redact_text

    message = redact_text(str(exc), max_length=240) or "system resources are busy"
    return f"{_DEFAULT_REFUSAL_PREFIX}: {message}"


def run_with_admission(manager, timeout_s, fn, /, *args, **kwargs):
    if manager is None:
        return fn(*args, **kwargs)
    with manager.admit(timeout=timeout_s):
        return fn(*args, **kwargs)


def _release_callable(cm) -> Callable[[], None]:
    released = False

    def release() -> None:
        nonlocal released
        if released:
            return
        released = True
        try:
            cm.__exit__(None, None, None)
        except Exception:
            logger.debug("Failed to release resource admission slot", exc_info=True)

    return release


async def admit_slot(manager, timeout_s) -> Callable[[], None]:
    """Acquire one admission slot and return an idempotent release callback."""
    if manager is None:
        return lambda: None
    cm = manager.admit(timeout=timeout_s)
    await asyncio.to_thread(cm.__enter__)
    return _release_callable(cm)


class AdmissionGatedStreamingResponse(StreamingResponse):
    """StreamingResponse that releases its admission slot on every exit path."""

    def __init__(self, inner: StreamingResponse, release):
        super().__init__(
            inner.body_iterator,
            status_code=inner.status_code,
            media_type=inner.media_type,
            background=inner.background,
        )
        # Preserve headers exactly as the inner handler emitted them.
        self.raw_headers = list(inner.raw_headers)
        self._release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._release()


async def admit_streaming_response(
    response: StreamingResponse,
    manager,
    timeout_s,
    *,
    context: str = "Resource admission failed",
) -> StreamingResponse:
    """Hold one admission slot for the lifetime of an SSE response.

    Admission happens before the response is returned so a refusal yields an
    HTTP error rather than a broken stream. On success the response is wrapped
    so the slot is released exactly once on completion, cancellation, send
    failure, or early pre-body failure.
    """
    if manager is None:
        return response
    try:
        cm = manager.admit(timeout=timeout_s)
        await asyncio.to_thread(cm.__enter__)
    except Exception as exc:
        if is_resource_admission_error(exc):
            raise HTTPException(
                status_code=503, detail=resource_admission_detail(exc)
            ) from exc
        raise HTTPException(
            status_code=500,
            detail=internal_error_detail(500, exc, context=context),
        ) from exc

    return AdmissionGatedStreamingResponse(response, _release_callable(cm))


__all__ = [
    "AdmissionGatedStreamingResponse",
    "RESOURCE_ADMISSION_TIMEOUT_S",
    "admit_slot",
    "admit_streaming_response",
    "is_resource_admission_error",
    "resolve_resource_manager",
    "resource_admission_detail",
    "run_with_admission",
]
