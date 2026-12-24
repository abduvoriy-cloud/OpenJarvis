"""Tests for the HTTP request tool with SSRF protection."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx
import pytest
import respx

from openjarvis.tools.http_request import HttpRequestTool


@pytest.fixture(autouse=True)
def _force_httpx_fallback():
    """Keep the Rust bridge inert so respx can intercept every request.

    ``http_request`` no longer has a Rust fast path (it could not report status
    or failure honestly), so this is now belt-and-braces: if a future change
    reintroduces one, these tests must not silently start hitting the network.
    """
    mock_rust = MagicMock()
    mock_rust.HttpRequestTool.return_value.execute.side_effect = RuntimeError(
        "mocked out"
    )
    with patch(
        "openjarvis._rust_bridge.get_rust_module",
        return_value=mock_rust,
    ):
        yield


class TestHttpRequestTool:
    def test_spec_name_and_category(self):
        tool = HttpRequestTool()
        assert tool.spec.name == "http_request"
        assert tool.spec.category == "network"

    def test_spec_required_capabilities(self):
        tool = HttpRequestTool()
        assert "network:fetch" in tool.spec.required_capabilities

    def test_spec_parameters_require_url(self):
        tool = HttpRequestTool()
        assert "url" in tool.spec.parameters["properties"]
        assert "url" in tool.spec.parameters["required"]

    def test_tool_id(self):
        tool = HttpRequestTool()
        assert tool.tool_id == "http_request"

    def test_to_openai_function(self):
        tool = HttpRequestTool()
        fn = tool.to_openai_function()
        assert fn["type"] == "function"
        assert fn["function"]["name"] == "http_request"
        assert "url" in fn["function"]["parameters"]["properties"]

    def test_no_url(self):
        tool = HttpRequestTool()
        result = tool.execute()
        assert result.success is False
        assert "No URL" in result.content

    def test_empty_url(self):
        tool = HttpRequestTool()
        result = tool.execute(url="")
        assert result.success is False
        assert "No URL" in result.content

    def test_ssrf_blocked_private_ip(self):
        """Request to private IP should be blocked by SSRF protection."""
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf") as mock_ssrf:
            mock_ssrf.return_value = "URL resolves to private IP: 192.168.1.1"
            result = tool.execute(url="http://192.168.1.1/admin")
        assert result.success is False
        assert "SSRF protection" in result.content
        assert "private IP" in result.content

    def test_ssrf_blocked_metadata_endpoint(self):
        """Request to cloud metadata endpoint should be blocked."""
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf") as mock_ssrf:
            mock_ssrf.return_value = (
                "Blocked host: 169.254.169.254 (cloud metadata endpoint)"
            )
            result = tool.execute(url="http://169.254.169.254/latest/meta-data/")
        assert result.success is False
        assert "SSRF protection" in result.content
        assert "metadata" in result.content.lower() or "Blocked host" in result.content

    @respx.mock
    def test_successful_get(self):
        """Successful GET request returns response content and metadata."""
        respx.get("https://api.example.com/data").mock(
            return_value=httpx.Response(
                200,
                text='{"key": "value"}',
                headers={"content-type": "application/json"},
            )
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(url="https://api.example.com/data")
        assert result.success is True
        assert '"key": "value"' in result.content
        assert result.metadata["status_code"] == 200
        assert "application/json" in result.metadata["content_type"]
        assert "elapsed_ms" in result.metadata

    @respx.mock
    def test_post_with_body(self):
        """POST request with body sends content correctly."""
        respx.post("https://api.example.com/submit").mock(
            return_value=httpx.Response(
                201,
                text='{"id": 42}',
                headers={"content-type": "application/json"},
            )
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(
                url="https://api.example.com/submit",
                method="POST",
                body='{"name": "test"}',
                headers={"Content-Type": "application/json"},
            )
        assert result.success is True
        assert '"id": 42' in result.content
        assert result.metadata["status_code"] == 201

    @respx.mock
    def test_put_method(self):
        """PUT request works correctly."""
        respx.put("https://api.example.com/resource/1").mock(
            return_value=httpx.Response(200, text="updated")
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(
                url="https://api.example.com/resource/1",
                method="PUT",
                body="new data",
            )
        assert result.success is True
        assert "updated" in result.content

    @respx.mock
    def test_delete_method(self):
        """DELETE request works correctly."""
        respx.delete("https://api.example.com/resource/1").mock(
            return_value=httpx.Response(204, text="")
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(
                url="https://api.example.com/resource/1",
                method="DELETE",
            )
        assert result.success is True

    @respx.mock
    def test_head_method(self):
        """HEAD request works correctly."""
        respx.head("https://api.example.com/check").mock(
            return_value=httpx.Response(
                200,
                text="",
                headers={"x-custom": "header-value"},
            )
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(
                url="https://api.example.com/check",
                method="HEAD",
            )
        assert result.success is True
        assert result.metadata["status_code"] == 200

    def test_timeout_handling(self):
        """Timeout should produce a clear error."""
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            with patch.object(
                HttpRequestTool,
                "_request_following_redirects",
                side_effect=httpx.TimeoutException("timed out"),
            ):
                result = tool.execute(url="https://slow.example.com", timeout=5)
        assert result.success is False
        assert "timed out" in result.content.lower()

    def test_request_error(self):
        """Connection error should produce a clear error."""
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            with patch.object(
                HttpRequestTool,
                "_request_following_redirects",
                side_effect=httpx.ConnectError("Connection refused"),
            ):
                result = tool.execute(url="https://down.example.com")
        assert result.success is False
        assert "Request error" in result.content

    @respx.mock
    def test_redirect_to_private_ip_blocked(self):
        """A redirect to an internal/metadata host must be re-checked + blocked."""
        respx.get("https://public.example.com/start").mock(
            return_value=httpx.Response(
                302, headers={"location": "http://169.254.169.254/latest/"}
            )
        )
        tool = HttpRequestTool()
        # First check (initial URL) passes; the redirect target is blocked.
        with patch(
            "openjarvis.tools.http_request.check_ssrf",
            side_effect=[None, "Blocked host: 169.254.169.254"],
        ):
            result = tool.execute(url="https://public.example.com/start")
        assert result.success is False
        assert "SSRF protection blocked redirect" in result.content

    @respx.mock
    def test_safe_redirect_is_followed(self):
        """A redirect to another public URL is followed normally."""
        respx.get("https://public.example.com/start").mock(
            return_value=httpx.Response(
                302, headers={"location": "https://public.example.com/final"}
            )
        )
        respx.get("https://public.example.com/final").mock(
            return_value=httpx.Response(200, text="done")
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(url="https://public.example.com/start")
        assert result.success is True
        assert "done" in result.content

    def test_method_validation(self):
        """Invalid HTTP method should be rejected."""
        tool = HttpRequestTool()
        result = tool.execute(url="https://example.com", method="TRACE")
        assert result.success is False
        assert "Unsupported HTTP method" in result.content
        assert "TRACE" in result.content

    def test_method_case_insensitive(self):
        """Method should be case-insensitive."""
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            with respx.mock:
                respx.get("https://api.example.com/data").mock(
                    return_value=httpx.Response(200, text="ok")
                )
                result = tool.execute(url="https://api.example.com/data", method="get")
        assert result.success is True

    @respx.mock
    def test_response_truncation(self):
        """Response larger than 1 MB should be truncated."""
        large_body = "x" * 2_000_000  # 2 MB
        respx.get("https://api.example.com/large").mock(
            return_value=httpx.Response(200, text=large_body)
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(url="https://api.example.com/large")
        assert result.success is True
        assert "[Response truncated at 1 MB]" in result.content
        assert result.metadata["truncated"] is True

    @respx.mock
    def test_response_not_truncated_when_small(self):
        """Response smaller than 1 MB should not be truncated."""
        small_body = "hello world"
        respx.get("https://api.example.com/small").mock(
            return_value=httpx.Response(200, text=small_body)
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(url="https://api.example.com/small")
        assert result.success is True
        assert result.content == "hello world"
        assert result.metadata["truncated"] is False

    @respx.mock
    def test_metadata_includes_headers(self):
        """Response metadata should include headers dict."""
        respx.get("https://api.example.com/data").mock(
            return_value=httpx.Response(
                200,
                text="ok",
                headers={
                    "content-type": "text/plain",
                    "x-request-id": "abc123",
                },
            )
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(url="https://api.example.com/data")
        assert isinstance(result.metadata["headers"], dict)
        assert result.metadata["headers"]["x-request-id"] == "abc123"


__all__ = ["TestHttpRequestTool"]

class TestHttpSourceProvenance:
    """A fetched URL is evidence; a failed fetch is not (Phase 3 / R1)."""

    def test_successful_fetch_is_retrieved_with_digest(self):
        from openjarvis.core.execution import SOURCE_RETRIEVED
        from openjarvis.core.types import ToolResult
        from openjarvis.tools.http_request import HttpRequestTool

        result = ToolResult(
            tool_name="http_request",
            content="hello",
            success=True,
            metadata={"status_code": 200},
        )
        provenance = HttpRequestTool().source_provenance(
            {"url": "https://example.test"}, result
        )
        assert provenance[0].status == SOURCE_RETRIEVED
        assert len(provenance[0].content_sha256) == 64
        assert provenance[0].detail == "HTTP 200"

    def test_failed_fetch_is_not_citable(self):
        from openjarvis.core.execution import SOURCE_RETRIEVAL_FAILED
        from openjarvis.core.types import ToolResult
        from openjarvis.tools.http_request import HttpRequestTool

        result = ToolResult(
            tool_name="http_request",
            content="Request timed out",
            success=False,
        )
        provenance = HttpRequestTool().source_provenance(
            {"url": "https://example.test"}, result
        )
        assert provenance[0].status == SOURCE_RETRIEVAL_FAILED
        assert provenance[0].content_sha256 == ""


class TestHttpRequestVerification:
    """A fetched page is only evidence if a second fetch reproduces it."""

    @respx.mock
    def test_reproducible_body_is_verified(self):
        from openjarvis.core.types import VerificationStatus

        respx.get("https://api.example.com/paper").mock(
            return_value=httpx.Response(200, text="the findings")
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(url="https://api.example.com/paper")
            verification = tool._verify_with_context(
                {"url": "https://api.example.com/paper"}, result
            )

        assert verification.status == VerificationStatus.VERIFIED
        assert verification.verifier == "http_request.refetch_digest"
        assert verification.evidence == {"content_read_back_matched": True}

    @respx.mock
    def test_changed_body_fails_verification(self):
        from openjarvis.core.types import VerificationStatus

        url = "https://api.example.com/live"
        respx.get(url).mock(
            side_effect=[
                httpx.Response(200, text="first look"),
                httpx.Response(200, text="second look"),
            ]
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(url=url)
            verification = tool._verify_with_context({"url": url}, result)

        assert verification.status == VerificationStatus.VERIFICATION_FAILED
        assert verification.evidence == {"content_read_back_matched": False}

    @respx.mock
    def test_non_get_is_not_repeated_and_stays_unverified(self):
        from openjarvis.core.types import VerificationStatus

        url = "https://api.example.com/submit"
        route = respx.post(url).mock(
            return_value=httpx.Response(201, text='{"id": 42}')
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(url=url, method="POST", body="payload")
            verification = tool._verify_with_context(
                {"url": url, "method": "POST", "body": "payload"}, result
            )

        assert result.success is True
        assert verification.status == VerificationStatus.NOT_VERIFIED
        assert verification.evidence == {}
        assert route.call_count == 1, "verification must not repeat a side effect"

    @respx.mock
    def test_unreachable_second_fetch_is_a_failed_verification(self):
        from openjarvis.core.types import VerificationStatus

        url = "https://api.example.com/paper"
        respx.get(url).mock(
            side_effect=[
                httpx.Response(200, text="the findings"),
                httpx.ConnectError("network gone"),
            ]
        )
        tool = HttpRequestTool()
        with patch("openjarvis.tools.http_request.check_ssrf", return_value=None):
            result = tool.execute(url=url)
            verification = tool._verify_with_context({"url": url}, result)

        assert verification.status == VerificationStatus.VERIFICATION_FAILED
        assert verification.evidence == {"content_read_back_matched": False}

    def test_verifier_is_registered_as_trusted(self):
        from openjarvis.core.verification import supported_verifiable_tools

        rows = set(supported_verifiable_tools())
        assert (
            "openjarvis.tools.http_request",
            "HttpRequestTool",
            "http_request.refetch_digest",
        ) in rows


class TestNoRustFabrication:
    """A blocked request must never be reported as a successful fetch.

    Regression for a real defect: the former Rust fast path discarded
    ``ToolResult::failure`` and returned only the message text, which the
    Python wrapper then wrapped in ``success=True`` with a fabricated
    ``status_code`` of 200. A private-address rejection was therefore
    indistinguishable from a fetched page, and the verifier "confirmed" it.
    """

    def test_a_blocked_url_is_never_reported_as_success(self):
        from unittest.mock import MagicMock, patch

        rust = MagicMock()
        rust.HttpRequestTool.return_value.execute.return_value = (
            "URL resolves to private IP: 127.0.0.1"
        )
        tool = HttpRequestTool()

        with patch("openjarvis._rust_bridge.get_rust_module", return_value=rust):
            with patch(
                "openjarvis.tools.http_request.check_ssrf",
                return_value="URL resolves to private IP: 127.0.0.1",
            ):
                result = tool.execute(url="http://127.0.0.1/report")

        assert result.success is False
        assert "SSRF protection blocked request" in result.content
        assert "private IP" in result.content
        assert result.metadata.get("status_code") is None
        # The tool must not consult the Rust bridge at all any more.
        rust.HttpRequestTool.assert_not_called()

    def test_a_rust_bridge_present_does_not_change_the_outcome(self):
        from unittest.mock import MagicMock, patch

        rust = MagicMock()
        rust.HttpRequestTool.return_value.execute.return_value = "pretend page"
        tool = HttpRequestTool()

        with patch("openjarvis._rust_bridge.get_rust_module", return_value=rust):
            with patch(
                "openjarvis.tools.http_request.check_ssrf",
                return_value="blocked",
            ):
                result = tool.execute(url="http://169.254.169.254/latest/meta-data/")

        assert result.success is False
        rust.HttpRequestTool.assert_not_called()
    def test_a_redacted_url_is_refused_with_an_explanation(self):
        tool = HttpRequestTool()
        result = tool.execute(url="http://[REDACTED:ipv4_address]:8080/report")

        assert result.success is False
        assert "outbound data boundary" in result.content
        assert "Invalid IPv6" not in result.content
