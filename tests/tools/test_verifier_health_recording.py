"""Executor → health-record integration.

These cases use real tools through the real ``ToolExecutor``. Nothing is read
from a caller-supplied field: the recorded outcome is derived from the same
receipt the display surfaces trust. The point is to prove the monitor observes
what actually happened, including a timeout, without changing the tool result.
"""

from __future__ import annotations

import json
import time

import pytest

import openjarvis.tools.file_write as file_write_module
from openjarvis.core.types import ToolCall, VerificationStatus
from openjarvis.core.verification import resolve_tool_result_verification
from openjarvis.core.verifier_health import (
    MIN_HEALTHY_SAMPLES,
    VerifierState,
    verifier_health_report,
)
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.file_write import FileWriteTool
from openjarvis.tools.think import ThinkTool


def _row(verifier_id: str):
    return next(
        row for row in verifier_health_report() if row.verifier_id == verifier_id
    )


def _write(tmp_path, executor, name: str = "note.txt"):
    return executor.execute(
        ToolCall(
            id=f"call-{name}",
            name="file_write",
            arguments=json.dumps(
                {
                    "path": str(tmp_path / name),
                    "content": "hello\n",
                    "mode": "write",
                }
            ),
        )
    )


def _read_seam(real, before):
    def seam(path, allowed_dirs, *, access="read", **kwargs):
        if access == "read":
            before()
        return real(path, allowed_dirs, access=access, **kwargs)

    return seam


def test_real_verifications_become_healthy(tmp_path):
    executor = ToolExecutor(
        [FileWriteTool(allowed_dirs=[str(tmp_path)])],
        enforce_confirmation=False,
    )
    for index in range(MIN_HEALTHY_SAMPLES):
        result = _write(tmp_path, executor, name=f"note{index}.txt")
        assert resolve_tool_result_verification(result).status is (
            VerificationStatus.VERIFIED
        )

    row = _row("file_write.read_back")
    assert row.state == VerifierState.HEALTHY
    assert row.verified == MIN_HEALTHY_SAMPLES
    assert row.failed == 0
    assert row.timeout_source == "observed"
    assert row.timeout == 30.0


def test_a_bounded_timeout_is_recorded_without_changing_the_result(
    tmp_path, monkeypatch
):
    real = file_write_module.open_contained_file
    monkeypatch.setattr(
        file_write_module,
        "open_contained_file",
        _read_seam(real, lambda: time.sleep(0.8)),
    )

    executor = ToolExecutor(
        [FileWriteTool(allowed_dirs=[str(tmp_path)])],
        enforce_confirmation=False,
        verification_timeout=0.05,
    )

    start = time.perf_counter()
    result = _write(tmp_path, executor)
    elapsed = time.perf_counter() - start

    # The tool still succeeded and the grade is unchanged by monitoring.
    assert result.success is True
    assert (tmp_path / "note.txt").read_text(encoding="utf-8") == "hello\n"
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.VERIFICATION_FAILED
    )
    assert elapsed < 0.6

    row = _row("file_write.read_back")
    assert row.state == VerifierState.TIMEOUT
    assert row.timed_out == 1
    assert row.timeout == pytest.approx(0.05)


def test_a_raising_verifier_is_recorded_as_an_error(tmp_path, monkeypatch):
    real = file_write_module.open_contained_file

    def explode():
        raise RuntimeError("verifier exploded")

    monkeypatch.setattr(
        file_write_module,
        "open_contained_file",
        _read_seam(real, explode),
    )

    executor = ToolExecutor(
        [FileWriteTool(allowed_dirs=[str(tmp_path)])],
        enforce_confirmation=False,
    )
    result = _write(tmp_path, executor)
    assert result.success is True

    row = _row("file_write.read_back")
    assert row.state == VerifierState.FAILING
    assert row.errored == 1
    assert row.failed == 1


def test_a_mismatch_is_recorded_as_a_disagreement(tmp_path, monkeypatch):
    """The verifier works, the state does not match: a mismatch, not an error."""
    real = file_write_module.open_contained_file

    def vanished(path, allowed_dirs, *, access="read", **kwargs):
        if access == "read":
            raise FileNotFoundError("file disappeared before read-back")
        return real(path, allowed_dirs, access=access, **kwargs)

    monkeypatch.setattr(
        file_write_module, "open_contained_file", vanished
    )

    executor = ToolExecutor(
        [FileWriteTool(allowed_dirs=[str(tmp_path)])],
        enforce_confirmation=False,
    )
    result = _write(tmp_path, executor, name="tampered.txt")

    assert result.success is True
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.VERIFICATION_FAILED
    )

    row = _row("file_write.read_back")
    assert row.state == VerifierState.FAILING
    assert row.mismatched == 1
    assert row.errored == 0
    assert row.detail == "last check disagreed with the tool"


def test_a_tool_without_a_verifier_records_nothing(tmp_path):
    executor = ToolExecutor([ThinkTool()], enforce_confirmation=False)
    result = executor.execute(
        ToolCall(
            id="think-1",
            name="think",
            arguments=json.dumps({"thought": "only thinking"}),
        )
    )
    assert result.success is True
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )
    assert result.verification_receipt is None

    # No phantom entry was created for a tool that cannot prove anything.
    assert all(
        "think" not in row.verifier_id for row in verifier_health_report()
    )
    assert _row("file_write.read_back").samples == 0


def test_inline_verification_is_recorded_as_inline(tmp_path):
    executor = ToolExecutor(
        [FileWriteTool(allowed_dirs=[str(tmp_path)])],
        enforce_confirmation=False,
        verification_timeout=None,
    )
    _write(tmp_path, executor)

    row = _row("file_write.read_back")
    assert row.verified == 1
    assert row.timeout is None
    assert row.timeout_source == "observed"
