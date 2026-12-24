"""Phase 4: structured failure categories and retry safety.

The invariant under test: a retry is allowed only when the operation is
positively known to have no side effects.  Everything else is reported as
unsafe or unknown, which the retry loop treats identically.
"""

from __future__ import annotations

import pytest

from openjarvis.core.failures import (
    CATEGORY_DEPENDENCY_FAILED,
    CATEGORY_INVALID_INPUT,
    CATEGORY_PERMISSION_DENIED,
    CATEGORY_PROCESS_INTERRUPTED,
    CATEGORY_TIMEOUT,
    CATEGORY_TOOL_ERROR,
    CATEGORY_TOOL_UNAVAILABLE,
    CATEGORY_VERIFICATION_MISMATCH,
    RETRY_SAFE,
    RETRY_UNKNOWN,
    RETRY_UNSAFE,
    classify_failure,
    classify_receipt,
    correlation_id,
    may_retry,
    retry_safety_for,
)


def test_timeout_on_a_read_is_safe_to_retry():
    failure = classify_failure(
        error="Tool 'calculator' timed out after 30s.",
        tool_name="calculator",
        execution_status="failed",
    )
    assert failure.category == CATEGORY_TIMEOUT
    assert failure.retry_safety == RETRY_SAFE
    assert failure.retryable is True
    assert may_retry(failure) is True
    assert "no side effects" in failure.message


def test_timeout_on_a_writer_is_never_retried_automatically():
    failure = classify_failure(
        error="Tool 'file_write' timed out after 30s.",
        tool_name="file_write",
        execution_status="failed",
    )
    assert failure.category == CATEGORY_TIMEOUT
    assert failure.retry_safety == RETRY_UNSAFE
    assert failure.retryable is False
    assert may_retry(failure) is False
    assert "effect is unknown" in failure.message


def test_invalid_input_is_actionable_and_safe_only_for_a_reader():
    failure = classify_failure(
        error="Invalid argument: expression is required",
        tool_name="calculator",
        execution_status="failed",
    )
    assert failure.category == CATEGORY_INVALID_INPUT
    assert may_retry(failure) is True
    assert "Fix the arguments" in failure.message


def test_permission_denial_is_not_retryable():
    failure = classify_failure(
        error="Permission denied: path is outside allowed_dirs",
        tool_name="file_write",
        execution_status="failed",
    )
    assert failure.category == CATEGORY_PERMISSION_DENIED
    assert failure.retry_safety == RETRY_UNSAFE
    assert may_retry(failure) is False


def test_unknown_tool_is_unavailable_and_unknown_safety():
    failure = classify_failure(
        error="Unknown tool: not_a_tool",
        tool_name="not_a_tool",
        execution_status="failed",
    )
    assert failure.category == CATEGORY_TOOL_UNAVAILABLE
    assert failure.retry_safety == RETRY_UNKNOWN
    assert failure.retryable is False


def test_verification_mismatch_is_distinct_from_a_tool_failure():
    failure = classify_failure(
        error="",
        tool_name="file_write",
        execution_status="succeeded",
        verification_status="verification_failed",
    )
    assert failure.category == CATEGORY_VERIFICATION_MISMATCH
    assert failure.retry_safety == RETRY_UNSAFE
    assert "verification disagreed" in failure.message
    assert may_retry(failure) is False


def test_process_interruption_is_its_own_category():
    failure = classify_failure(
        error="Interrupted while waiting for the tool",
        tool_name="http_request",
        execution_status="failed",
    )
    assert failure.category == CATEGORY_PROCESS_INTERRUPTED
    assert may_retry(failure) is False


def test_blocked_work_is_a_dependency_failure_not_a_tool_failure():
    failure = classify_failure(
        error="dependency did not succeed",
        tool_name="",
        blocked=True,
        category_hint=CATEGORY_TOOL_ERROR,
    )
    assert failure.category == CATEGORY_DEPENDENCY_FAILED
    assert failure.retryable is False
    assert "not attempted" in failure.message


def test_a_plain_tool_error_uses_the_operation_s_side_effect_profile():
    reader = classify_failure(
        error="boom", tool_name="file_read", execution_status="failed"
    )
    writer = classify_failure(
        error="boom", tool_name="apply_patch", execution_status="failed"
    )
    assert reader.category == CATEGORY_TOOL_ERROR
    assert may_retry(reader) is True
    assert may_retry(writer) is False


def test_success_without_verification_is_not_a_failure():
    assert (
        classify_failure(
            error="",
            tool_name="calculator",
            execution_status="succeeded",
            verification_status="not_verified",
        )
        is None
    )
    assert (
        classify_failure(
            error="",
            tool_name="calculator",
            execution_status="succeeded",
            verification_status="verified",
        )
        is None
    )


def test_a_prose_writer_name_beats_a_reader_substring():
    assert retry_safety_for("Use the file_write tool instead of calculator") == RETRY_UNSAFE
    assert retry_safety_for("Use the calculator tool") == RETRY_SAFE
    assert retry_safety_for("something-new") == RETRY_UNKNOWN


def test_classify_receipt_reads_the_operation_identity_not_caller_proof():
    receipt = {
        "operation_id": "op-9",
        "parent_task_id": "task-9",
        "requested_action": "file_write C:/x.txt",
        "execution_status": "failed",
        "verification_status": "not_verified",
        "error": "permission denied",
    }
    failure = classify_receipt(receipt)
    assert failure.category == CATEGORY_PERMISSION_DENIED
    assert failure.correlation_id == "task-9/op-9"
    assert classify_receipt(
        {
            "operation_id": "op-10",
            "execution_status": "succeeded",
            "verification_status": "not_verified",
        }
    ) is None


def test_correlation_ids_are_stable_and_honest_about_missing_parts():
    assert correlation_id(task_id="t1") == "t1"
    assert correlation_id(task_id="t1", step_index=2) == "t1/step2"
    assert correlation_id(task_id="t1", step_index=2, operation_id="op") == "t1/step2/op"
    assert correlation_id(operation_id="op") == "untasked/op"


@pytest.mark.parametrize(
    "error,expected",
    [
        ("request failed: timeout", CATEGORY_TIMEOUT),
        ("missing required argument 'path'", CATEGORY_INVALID_INPUT),
        ("access denied by policy", CATEGORY_PERMISSION_DENIED),
        ("tool is not installed", CATEGORY_TOOL_UNAVAILABLE),
        ("process was cancelled during shutdown", CATEGORY_PROCESS_INTERRUPTED),
    ],
)
def test_category_keywords_do_not_need_a_category_hint(error, expected):
    failure = classify_failure(error=error, tool_name="tool_x", execution_status="failed")
    assert failure.category == expected
