"""HTTP ingress request guards for the OpenJarvis API server.

Two pure-ASGI middlewares protect the HTTP surface:

* :class:`RequestSizeLimitMiddleware` rejects request bodies larger than a
  configurable byte budget with a sanitized 413 response.  It checks the
  declared ``Content-Length`` first and also counts streamed/chunked bodies up
  to ``limit + 1`` bytes, replaying the buffered body to the application so
  multipart uploads and streaming request handlers keep working.
* :class:`HttpRateLimitMiddleware` applies a per-client-IP token bucket to
  HTTP requests and returns a sanitized 429 with ``Retry-After`` when the
  bucket is empty.  Health checks and CORS OPTIONS preflights are exempt.
  WebSocket connections bypass both middlewares.

Settings are read from environment variables only (no config file edits):
``OPENJARVIS_MAX_REQUEST_BODY_BYTES``, ``OPENJARVIS_HTTP_RATE_LIMIT_ENABLED``,
``OPENJARVIS_HTTP_RATE_LIMIT_RPM``, and ``OPENJARVIS_HTTP_RATE_LIMIT_BURST``.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from openjarvis.server.error_utils import client_error_message

__all__ = [
    "DEFAULT_HTTP_RATE_LIMIT_BURST",
    "DEFAULT_HTTP_RATE_LIMIT_RPM",
    "DEFAULT_MAX_REQUEST_BODY_BYTES",
    "HttpRateLimitMiddleware",
    "RequestGuardSettings",
    "RequestSizeLimitMiddleware",
    "load_request_guard_settings",
]

DEFAULT_MAX_REQUEST_BODY_BYTES = 32 * 1024 * 1024
DEFAULT_HTTP_RATE_LIMIT_RPM = 600
DEFAULT_HTTP_RATE_LIMIT_BURST = 120
DEFAULT_MAX_RATE_LIMIT_BUCKETS = 4096

_RATE_LIMIT_EXEMPT_PATHS = frozenset({"/health", "/v1/health", "/api/health"})
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True, slots=True)
class RequestGuardSettings:
    """Environment-derived HTTP ingress guard settings."""

    max_request_body_bytes: int = DEFAULT_MAX_REQUEST_BODY_BYTES
    rate_limit_enabled: bool = True
    rate_limit_rpm: int = DEFAULT_HTTP_RATE_LIMIT_RPM
    rate_limit_burst: int = DEFAULT_HTTP_RATE_LIMIT_BURST


def _env_positive_int(environ: Mapping[str, str], name: str, default: int) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _env_bool(environ: Mapping[str, str], name: str, default: bool) -> bool:
    raw = environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in _TRUE_VALUES:
        return True
    if raw in _FALSE_VALUES:
        return False
    return default


def load_request_guard_settings(
    environ: Mapping[str, str] | None = None,
) -> RequestGuardSettings:
    """Load request guard settings from environment variables (safe defaults)."""
    env = os.environ if environ is None else environ
    return RequestGuardSettings(
        max_request_body_bytes=_env_positive_int(
            env, "OPENJARVIS_MAX_REQUEST_BODY_BYTES", DEFAULT_MAX_REQUEST_BODY_BYTES
        ),
        rate_limit_enabled=_env_bool(
            env, "OPENJARVIS_HTTP_RATE_LIMIT_ENABLED", True
        ),
        rate_limit_rpm=_env_positive_int(
            env, "OPENJARVIS_HTTP_RATE_LIMIT_RPM", DEFAULT_HTTP_RATE_LIMIT_RPM
        ),
        rate_limit_burst=_env_positive_int(
            env, "OPENJARVIS_HTTP_RATE_LIMIT_BURST", DEFAULT_HTTP_RATE_LIMIT_BURST
        ),
    )


async def _send_json_error(
    send: Callable[[dict[str, Any]], Any],
    status_code: int,
    detail: str,
    *,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": headers,
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


class RequestSizeLimitMiddleware:
    """Reject HTTP request bodies larger than ``max_body_bytes``."""

    def __init__(
        self,
        app: Any,
        *,
        max_body_bytes: int = DEFAULT_MAX_REQUEST_BODY_BYTES,
    ) -> None:
        self.app = app
        self.max_body_bytes = (
            max_body_bytes
            if isinstance(max_body_bytes, int) and max_body_bytes > 0
            else DEFAULT_MAX_REQUEST_BODY_BYTES
        )

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        # Fast path: reject an oversized declared Content-Length before reading.
        declared_length = 0
        for name, value in scope.get("headers", []):
            if name.lower() == b"content-length":
                try:
                    parsed = int(value.decode("latin-1").strip())
                except (TypeError, ValueError, UnicodeError):
                    continue
                if parsed > declared_length:
                    declared_length = parsed
        if declared_length > self.max_body_bytes:
            await _send_json_error(
                send, 413, client_error_message(413)
            )
            return

        # Buffer the body up to max+1 bytes so chunked requests are also bounded
        # and the downstream app can still consume the exact same body.
        chunks: list[bytes] = []
        total = 0
        disconnect_seen = False
        while True:
            message = await receive()
            message_type = message.get("type")
            if message_type == "http.disconnect":
                disconnect_seen = True
                break
            if message_type != "http.request":
                continue
            chunk = message.get("body", b"") or b""
            total += len(chunk)
            if total > self.max_body_bytes:
                await _send_json_error(
                    send, 413, client_error_message(413)
                )
                return
            if chunk:
                chunks.append(chunk)
            if not message.get("more_body", False):
                break

        if disconnect_seen:
            return

        body = b"".join(chunks)
        body_replayed = False

        async def replay_receive() -> dict[str, Any]:
            nonlocal body_replayed
            if not body_replayed:
                body_replayed = True
                return {
                    "type": "http.request",
                    "body": body,
                    "more_body": False,
                }
            return await receive()

        await self.app(scope, replay_receive, send)


class HttpRateLimitMiddleware:
    """Per-client-IP token bucket for HTTP ingress."""

    def __init__(
        self,
        app: Any,
        *,
        enabled: bool = True,
        requests_per_minute: int = DEFAULT_HTTP_RATE_LIMIT_RPM,
        burst_size: int = DEFAULT_HTTP_RATE_LIMIT_BURST,
        clock: Callable[[], float] | None = None,
        max_buckets: int = DEFAULT_MAX_RATE_LIMIT_BUCKETS,
    ) -> None:
        self.app = app
        self.enabled = bool(enabled)
        self.requests_per_minute = (
            requests_per_minute
            if isinstance(requests_per_minute, int) and requests_per_minute > 0
            else DEFAULT_HTTP_RATE_LIMIT_RPM
        )
        self.burst_size = (
            burst_size
            if isinstance(burst_size, int) and burst_size > 0
            else DEFAULT_HTTP_RATE_LIMIT_BURST
        )
        self._rate_per_second = self.requests_per_minute / 60.0
        self._clock = clock or time.monotonic
        self._max_buckets = (
            max_buckets
            if isinstance(max_buckets, int) and max_buckets > 0
            else DEFAULT_MAX_RATE_LIMIT_BUCKETS
        )
        self._stale_after_seconds = max(
            60.0, self.burst_size / self._rate_per_second
        )
        self._buckets: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _client_key(scope: dict[str, Any]) -> str:
        client = scope.get("client")
        if isinstance(client, (tuple, list)) and client:
            return str(client[0])
        return "unknown"

    @staticmethod
    def _is_exempt(scope: dict[str, Any]) -> bool:
        method = str(scope.get("method", "")).upper()
        if method == "OPTIONS":
            return True
        path = str(scope.get("path", "") or "/")
        if path != "/":
            path = path.rstrip("/") or "/"
        return path in _RATE_LIMIT_EXEMPT_PATHS

    def _evict_if_needed(self, now: float) -> None:
        if len(self._buckets) < self._max_buckets:
            return
        stale_before = now - self._stale_after_seconds
        for key in list(self._buckets.keys()):
            if len(self._buckets) < self._max_buckets:
                break
            if self._buckets[key][1] <= stale_before:
                del self._buckets[key]
        while len(self._buckets) >= self._max_buckets:
            self._buckets.popitem(last=False)

    def _check(self, key: str) -> tuple[bool, int]:
        now = self._clock()
        with self._lock:
            entry = self._buckets.get(key)
            if entry is None:
                self._evict_if_needed(now)
                tokens = float(self.burst_size)
                last_seen = now
            else:
                tokens = entry[0]
                last_seen = entry[1]
                elapsed = max(0.0, now - last_seen)
                tokens = min(
                    float(self.burst_size),
                    tokens + elapsed * self._rate_per_second,
                )
                self._buckets.move_to_end(key)

            if tokens >= 1.0:
                tokens -= 1.0
                allowed = True
                retry_after = 0
            else:
                allowed = False
                retry_after = max(
                    1,
                    math.ceil((1.0 - tokens) / self._rate_per_second),
                )

            self._buckets[key] = [tokens, now]
            self._buckets.move_to_end(key)
            return allowed, retry_after

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if (
            not self.enabled
            or scope.get("type") != "http"
            or self._is_exempt(scope)
        ):
            await self.app(scope, receive, send)
            return

        allowed, retry_after = self._check(self._client_key(scope))
        if not allowed:
            await _send_json_error(
                send,
                429,
                client_error_message(429),
                extra_headers=[(b"retry-after", str(retry_after).encode("ascii"))],
            )
            return
        await self.app(scope, receive, send)
