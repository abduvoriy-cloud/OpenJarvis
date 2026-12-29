"""Client-safe error sanitization helpers for the OpenJarvis HTTP server.

Route handlers must never echo raw exception text to API clients: exception
strings can contain file paths, upstream payloads, SQL, or credentials.  The
helpers here keep the server-side diagnostic (full exception plus traceback in
the logs) and give the client a static, safe message instead.  Curated
validation messages may be passed through :func:`safe_validation_message`,
which redacts credential patterns and bounds the length.
"""

from __future__ import annotations

import logging
from typing import Any

from openjarvis.observability.redaction import redact_text

logger = logging.getLogger("openjarvis.server")

GENERIC_INTERNAL_ERROR = "Internal server error."
GENERIC_STREAM_ERROR = "The request failed. Check the server logs for details."
GENERIC_RESEARCH_ERROR = "Research failed. Check the server logs for details."
GENERIC_AGENT_STREAM_ERROR = (
    "The agent request failed. Check the server logs for details."
)

_STATUS_MESSAGES: dict[int, str] = {
    400: "Invalid request.",
    401: "Authentication failed.",
    403: "Permission denied.",
    404: "Resource not found.",
    409: "Request conflict.",
    413: "Request body too large.",
    422: "Request validation failed.",
    429: "Too many requests. Please try again later.",
    500: GENERIC_INTERNAL_ERROR,
    502: "Upstream service error.",
    503: "Service temporarily unavailable.",
    504: "Upstream service timed out.",
}


def client_error_message(status_code: int) -> str:
    """Return a static, credential-free message for an HTTP status code."""
    if status_code in _STATUS_MESSAGES:
        return _STATUS_MESSAGES[status_code]
    if status_code >= 500:
        return GENERIC_INTERNAL_ERROR
    return "Request failed."


def log_server_exception(context: str, exc: BaseException) -> None:
    """Log a full exception with traceback for server-side diagnostics."""
    logger.error("%s: %s", context, exc, exc_info=exc)


def internal_error_detail(
    status_code: int,
    exc: BaseException,
    *,
    context: str,
    message: str | None = None,
) -> str:
    """Log *exc* server-side and return a static client-safe detail string."""
    log_server_exception(context, exc)
    return message if message is not None else client_error_message(status_code)


def safe_validation_message(value: Any, *, max_length: int = 300) -> str:
    """Redact credentials and bound a curated validation message."""
    if isinstance(value, BaseException):
        value = str(value)
    return redact_text(value, max_length=max_length) or "Invalid request."
