"""HTTP request tool — make HTTP requests with SSRF protection."""

from __future__ import annotations

import logging
import os
import time
import urllib.parse
from typing import Any

import httpx

from openjarvis.core.execution import (
    SOURCE_RETRIEVAL_FAILED,
    SOURCE_RETRIEVED,
    SourceProvenance,
    content_sha256,
)
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.security.ssrf import check_ssrf
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

# Maximum response body size: 1 MB
_MAX_RESPONSE_BYTES = 1_048_576

_ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"})

# Cap redirect chains so a malicious server cannot loop us indefinitely.
_MAX_REDIRECTS = 5

#: Independent verification: fetch the URL a second time and compare digests.
_VERIFIER_ID = "http_request.refetch_digest"

#: A verifier runs inside the executor's 30 s verification budget. Cap the
#: re-fetch well below that so a slow site fails the check instead of starving
#: the worker.
_VERIFY_TIMEOUT_SECONDS = 15.0


class _SSRFRedirectError(Exception):
    """Raised when a redirect target fails the SSRF check."""


@ToolRegistry.register("http_request")
class HttpRequestTool(BaseTool):
    """Make HTTP requests to external APIs with SSRF protection."""

    tool_id = "http_request"
    is_local = False

    def __init__(self, *, ssrf_protection: bool = True) -> None:
        # Explicit constructor flag rather than ambient config: the system
        # builder / CLI / orchestrator bind the active ``[security]`` value so
        # a tool instance always carries the policy it was created under.
        # Default is on, so any caller that forgets the flag stays protected.
        self._ssrf_protection = bool(ssrf_protection)
        self._warned_ssrf_disabled = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="http_request",
            description=(
                "Make an HTTP request to a URL."
                " Supports GET, POST, PUT, DELETE, PATCH,"
                " and HEAD methods. Includes SSRF protection"
                " against private IPs and cloud metadata."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "The URL to send the request to.",
                    },
                    "method": {
                        "type": "string",
                        "description": (
                            "HTTP method (GET, POST, PUT, DELETE, PATCH, HEAD)."
                            " Defaults to GET."
                        ),
                    },
                    "headers": {
                        "type": "object",
                        "description": "Optional HTTP headers as key-value pairs.",
                    },
                    "body": {
                        "type": "string",
                        "description": "Optional request body (for POST, PUT, PATCH).",
                    },
                    "timeout": {
                        "type": "integer",
                        "description": "Request timeout in seconds. Defaults to 30.",
                    },
                },
                "required": ["url"],
            },
            category="network",
            required_capabilities=["network:fetch"],
        )

    def source_provenance(self, params: Any, result: ToolResult) -> Any:
        """Record whether the URL was actually fetched.

        ``http_request`` returns bytes it received, so a successful call is a
        retrieved source with a digest. A failed call is a failed retrieval -
        the URL must not later be cited as if it had been read.
        """
        url = params.get("url", "") if isinstance(params, dict) else ""
        if not isinstance(url, str) or not url:
            return ()
        if result.success:
            status_code = result.metadata.get("status_code", "")
            return (
                SourceProvenance(
                    url=url,
                    status=SOURCE_RETRIEVED,
                    retrieved_at=time.time(),
                    content_sha256=content_sha256(result.content),
                    detail=f"HTTP {status_code}" if status_code else "",
                ),
            )
        return (
            SourceProvenance(
                url=url,
                status=SOURCE_RETRIEVAL_FAILED,
                retrieved_at=time.time(),
                detail=str(result.content)[:160],
            ),
        )

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Fetch the same URL again and compare the bodies byte for byte.

        A successful call is not proof that the URL served those bytes: the
        tool could be wrong, the response could have been replaced, or the body
        could have been assembled from something other than the network. Doing
        the GET a second time is an independent observation of the same remote
        state, and the digest comparison is the evidence.

        Only ``GET`` is repeated. Re-sending a ``POST``/``PUT``/``DELETE`` to
        check it would duplicate a real effect, so those calls stay honestly
        ``not_verified`` rather than being "verified" by side effect. A page
        whose content changed between the two fetches fails the check - that is
        the truth, not a flaky test: the bytes the caller received are no
        longer reproducible.

        ``_request_following_redirects`` re-checks SSRF on every hop, so the
        second fetch cannot reach a private address the first one was denied.
        """
        if not isinstance(params, dict):
            return VerificationResult(verifier=_VERIFIER_ID)
        url = params.get("url", "")
        method = str(params.get("method", "GET") or "GET").upper()
        if (
            not isinstance(url, str)
            or not url
            or method != "GET"
            or getattr(result, "success", None) is not True
        ):
            # Nothing repeatable to check. No evidence key is emitted, so this
            # can never be mistaken for a successful verification.
            return VerificationResult(verifier=_VERIFIER_ID)
        if not isinstance(result.content, str):
            return VerificationResult(
                status=VerificationStatus.VERIFICATION_FAILED,
                verifier=_VERIFIER_ID,
                evidence={"content_read_back_matched": False},
            )

        try:
            timeout = float(params.get("timeout", 30))
        except (TypeError, ValueError):
            timeout = 30.0
        timeout = max(1.0, min(timeout, _VERIFY_TIMEOUT_SECONDS))

        try:
            fresh = self.execute(
                url=url,
                method="GET",
                headers=params.get("headers") or {},
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001 - a verifier must never escape
            logger.debug("http_request re-fetch failed: %s", exc)
            fresh = None

        if getattr(fresh, "success", None) is not True:
            return VerificationResult(
                status=VerificationStatus.VERIFICATION_FAILED,
                verifier=_VERIFIER_ID,
                evidence={"content_read_back_matched": False},
            )

        matched = content_sha256(fresh.content) == content_sha256(result.content)
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier=_VERIFIER_ID,
            evidence={"content_read_back_matched": matched},
        )

    def execute(self, **params: Any) -> ToolResult:
        url = params.get("url", "")
        if not url:
            return ToolResult(
                tool_name="http_request",
                content="No URL provided.",
                success=False,
            )

        method = params.get("method", "GET").upper()
        if method not in _ALLOWED_METHODS:
            return ToolResult(
                tool_name="http_request",
                content=(
                    f"Unsupported HTTP method: {method}."
                    f" Allowed: {', '.join(sorted(_ALLOWED_METHODS))}."
                ),
                success=False,
            )

        if "[REDACTED" in url or "[redacted" in url.lower():
            # The outbound data boundary rewrites PII in tool arguments before
            # the tool runs, so a URL whose host is an IP literal arrives here
            # already mangled. Saying so is the only honest answer: fetching the
            # rewritten URL would either fail obscurely or reach the wrong host.
            return ToolResult(
                tool_name="http_request",
                content=(
                    "URL was redacted by the outbound data boundary before it "
                    "could be fetched (an IP-literal host is treated as PII). "
                    "Use the hostname instead of the raw address."
                ),
                success=False,
            )

        # SSRF protection check (opt-out only through
        # ``[security] ssrf_protection = false``, never silently).
        if self._ssrf_protection:
            ssrf_error = check_ssrf(url)
            if ssrf_error:
                return ToolResult(
                    tool_name="http_request",
                    content=f"SSRF protection blocked request: {ssrf_error}",
                    success=False,
                )
        elif not self._warned_ssrf_disabled:
            self._warned_ssrf_disabled = True
            logger.warning(
                "http_request: SSRF protection is disabled by "
                "[security] ssrf_protection = false; requests to private, "
                "loopback and cloud-metadata addresses are allowed"
            )

        headers = {
            k: os.path.expandvars(v) if isinstance(v, str) else v
            for k, v in (params.get("headers") or {}).items()
        }
        body = params.get("body")
        timeout = params.get("timeout", 30)

        # One code path only. The Rust ``HttpRequestTool`` returns just the body
        # text and cannot report the real status, headers, truncation or elapsed
        # time - and, worse, it turns a ``ToolResult::failure`` into a successful
        # string. That produced fabricated ``success=True`` results (an SSRF
        # rejection read as a fetched page), which then fed the verifier. The
        # httpx path below reports what actually happened, so it is the only one.
        try:
            t0 = time.time()
            # Follow redirects manually so each hop is re-checked for SSRF — an
            # allowed public URL must not be able to 30x-redirect us to an
            # internal/metadata address.
            response = self._request_following_redirects(
                method,
                url,
                headers=headers,
                content=body,
                timeout=float(timeout),
                ssrf_protection=self._ssrf_protection,
            )
            elapsed_ms = (time.time() - t0) * 1000

            content_type = response.headers.get("content-type", "")
            response_headers = dict(response.headers)

            # Truncate response body if larger than 1 MB
            raw_body = response.text
            truncated = False
            if len(raw_body) > _MAX_RESPONSE_BYTES:
                raw_body = raw_body[:_MAX_RESPONSE_BYTES]
                truncated = True

            content = raw_body
            if truncated:
                content += "\n\n[Response truncated at 1 MB]"

            return ToolResult(
                tool_name="http_request",
                content=content,
                success=True,
                metadata={
                    "status_code": response.status_code,
                    "headers": response_headers,
                    "content_type": content_type,
                    "elapsed_ms": round(elapsed_ms, 2),
                    "truncated": truncated,
                    # Provenance the answer can cite. Without it the model saw
                    # only the page body, so a synthesis step could not name
                    # the source it had actually read (measured live: it cited
                    # the agent name instead of either URL).
                    "url": url,
                    "final_url": str(getattr(response, "url", "") or url),
                },
            )
        except httpx.TimeoutException as exc:
            return ToolResult(
                tool_name="http_request",
                content=f"Request timed out after {timeout}s: {exc}",
                success=False,
            )
        except _SSRFRedirectError as exc:
            return ToolResult(
                tool_name="http_request",
                content=f"SSRF protection blocked redirect: {exc}",
                success=False,
            )
        except httpx.RequestError as exc:
            return ToolResult(
                tool_name="http_request",
                content=f"Request error: {exc}",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="http_request",
                content=f"Unexpected error: {exc}",
                success=False,
            )

    @staticmethod
    def _request_following_redirects(
        method: str,
        url: str,
        *,
        headers: dict,
        content: Any,
        timeout: float,
        ssrf_protection: bool = True,
    ) -> httpx.Response:
        """Issue the request, re-checking SSRF on every redirect hop.

        httpx's built-in ``follow_redirects`` would chase a 30x ``Location``
        without re-validating it, letting a public URL bounce us to an internal
        host. We follow manually and run :func:`check_ssrf` on each target
        unless the caller explicitly disabled SSRF protection.
        """
        current_url = url
        current_method = method
        body = content
        # Use module-level ``httpx.request`` (not a private Client) so the SSRF
        # re-check seam stays patchable by callers' tests, with redirects
        # disabled so we control every hop ourselves.
        for _ in range(_MAX_REDIRECTS + 1):
            response = httpx.request(
                current_method,
                current_url,
                headers=headers,
                content=body,
                timeout=timeout,
                follow_redirects=False,
            )
            if response.status_code not in (301, 302, 303, 307, 308):
                return response
            location = response.headers.get("location", "")
            if not location:
                return response
            # Resolve relative redirects against the URL we just fetched.
            current_url = urllib.parse.urljoin(str(response.url), location)
            if ssrf_protection:
                ssrf_error = check_ssrf(current_url)
                if ssrf_error:
                    raise _SSRFRedirectError(ssrf_error)
            # Per RFC 7231, 301/302/303 turn the method into GET and drop
            # the body (except for HEAD).
            if response.status_code in (301, 302, 303) and current_method != "HEAD":
                current_method = "GET"
                body = None
        raise _SSRFRedirectError(f"Exceeded maximum of {_MAX_REDIRECTS} redirects.")


_register_builtin_verifier_safely(
    HttpRequestTool,
    "_verify_with_context",
    _VERIFIER_ID,
)


__all__ = ["HttpRequestTool"]
