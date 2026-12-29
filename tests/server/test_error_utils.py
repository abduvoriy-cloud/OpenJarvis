"""Unit tests for client-safe server error helpers."""

from __future__ import annotations

import logging

import pytest

from openjarvis.server import error_utils


def test_client_error_message_known_statuses_and_fallbacks():
    assert error_utils.client_error_message(400) == "Invalid request."
    assert error_utils.client_error_message(404) == "Resource not found."
    assert error_utils.client_error_message(413) == "Request body too large."
    assert error_utils.client_error_message(422) == "Request validation failed."
    assert (
        error_utils.client_error_message(429)
        == "Too many requests. Please try again later."
    )
    assert error_utils.client_error_message(500) == error_utils.GENERIC_INTERNAL_ERROR
    assert error_utils.client_error_message(502) == "Upstream service error."
    # Unknown statuses fall back to static, safe messages.
    assert error_utils.client_error_message(418) == "Request failed."
    assert error_utils.client_error_message(599) == error_utils.GENERIC_INTERNAL_ERROR


def test_log_server_exception_keeps_full_diagnostic(caplog):
    caplog.set_level(logging.ERROR, logger="openjarvis.server")
    try:
        raise RuntimeError("RAW_DIAGNOSTIC_MARKER")
    except RuntimeError as exc:
        error_utils.log_server_exception("unit test context", exc)

    records = [r for r in caplog.records if r.name == "openjarvis.server"]
    assert records
    record = records[-1]
    assert "unit test context" in record.getMessage()
    assert "RAW_DIAGNOSTIC_MARKER" in record.getMessage()
    assert record.exc_info is not None


def test_internal_error_detail_logs_and_returns_static_message(caplog):
    caplog.set_level(logging.ERROR, logger="openjarvis.server")
    try:
        raise ValueError("RAW_INTERNAL_MARKER")
    except ValueError as exc:
        detail = error_utils.internal_error_detail(
            500, exc, context="unit test failure"
        )

    assert detail == error_utils.GENERIC_INTERNAL_ERROR
    assert "RAW_INTERNAL_MARKER" not in detail
    assert any(
        "RAW_INTERNAL_MARKER" in r.getMessage() for r in caplog.records
    )


def test_internal_error_detail_uses_explicit_safe_message():
    exc = RuntimeError("RAW_SECRET_MARKER")
    detail = error_utils.internal_error_detail(
        400,
        exc,
        context="unit test override",
        message="Could not connect the connector. Check the server logs for details.",
    )
    assert detail == (
        "Could not connect the connector. Check the server logs for details."
    )
    assert "RAW_SECRET_MARKER" not in detail


@pytest.mark.parametrize(
    ("raw", "marker"),
    [
        ("Invalid key sk-abcdefghijklmnopqrstuvwx", "sk-abcdefghijklmnopqrstuvwx"),
        ("token=supersecretvalue failed", "supersecretvalue"),
        ("api_key=another-secret", "another-secret"),
        ("password: hunter2-is-secret", "hunter2-is-secret"),
    ],
)
def test_safe_validation_message_redacts_credentials(raw, marker):
    message = error_utils.safe_validation_message(raw)
    assert marker not in message
    assert "REDACTED" in message


def test_safe_validation_message_accepts_exception_instances():
    assert (
        error_utils.safe_validation_message(ValueError("Invalid API key"))
        == "Invalid API key"
    )


def test_safe_validation_message_bounds_length_and_falls_back():
    long_message = error_utils.safe_validation_message("x" * 1000)
    # redact_text truncates to max_length-12 and appends a short suffix.
    assert len(long_message) <= 305
    assert long_message.endswith("...[truncated]")
    assert error_utils.safe_validation_message("") == "Invalid request."
    assert error_utils.safe_validation_message(None) == "Invalid request."
