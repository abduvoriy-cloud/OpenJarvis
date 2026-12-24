"""Bounded verification: a hung or broken verifier fails closed, never wedges.

The defect these pin: ``ToolExecutor`` used to invoke a tool's verifier in the
calling thread with no bound. A verifier that blocked on a filesystem read, a
lock, or a bug hung the whole executor forever, and the tool call never
returned. Independent verification must be bounded like the tool call it checks.

Every case runs through the real executor and resolves through the real
``resolve_tool_result_verification`` gate. The slow/raising seam is the built-in
``open_contained_file`` the file-write verifier uses *after* the write, so the
trust gate (``_trusted_builtin_verifier_identity``) is still exercised.
"""

from __future__ import annotations

import json
import time

import pytest

import openjarvis.tools.file_write as file_write_module
from openjarvis.core.types import (
    ToolCall,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    _reset_issued_receipts,
    _reset_receipt_claims,
    normalize_verification_result,
    resolve_tool_result_verification,
    supported_verifiable_tools,
)
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.file_write import FileWriteTool


@pytest.fixture(autouse=True)
def _clean_claims():
    _reset_receipt_claims()
    _reset_issued_receipts()
    yield
    _reset_receipt_claims()
    _reset_issued_receipts()


def _write(tmp_path, executor):
    return executor.execute(
        ToolCall(
            id="call-timeout",
            name="file_write",
            arguments=json.dumps(
                {
                    "path": str(tmp_path / "note.txt"),
                    "content": "hello\n",
                    "mode": "write",
                }
            ),
        )
    )


def _read_seam(real, before):
    """Wrap the file-write *read* seam used by the verifier only.

    The write path opens with ``access="write"``; only post-execution read-back
    uses ``access="read"`` for ``mode="write"``. That isolates the verifier.
    ``real`` is bound before patching, so there is no self-recursion.
    """

    def seam(path, allowed_dirs, *, access="read", **kwargs):
        if access == "read":
            before()
        return real(path, allowed_dirs, access=access, **kwargs)

    return seam


def test_a_hanging_verifier_times_out_as_failed(tmp_path, monkeypatch):
    real = file_write_module.open_contained_file
    monkeypatch.setattr(
        file_write_module,
        "open_contained_file",
        _read_seam(real, lambda: time.sleep(0.8)),
    )

    tool = FileWriteTool(allowed_dirs=[str(tmp_path)])
    executor = ToolExecutor([tool], verification_timeout=0.05)

    start = time.perf_counter()
    result = _write(tmp_path, executor)
    elapsed = time.perf_counter() - start

    # The write itself succeeded and is on disk; only the check is bounded.
    assert result.success is True
    assert (tmp_path / "note.txt").read_text(encoding="utf-8") == "hello\n"
    assert elapsed < 0.6, f"verifier timeout did not bound the call ({elapsed:.2f}s)"

    resolved = resolve_tool_result_verification(result)
    assert resolved.status is VerificationStatus.VERIFICATION_FAILED
    assert resolved.evidence == {"completed": False}
    assert result.verification_receipt is not None


def test_a_raising_verifier_is_failed_with_a_receipt(tmp_path, monkeypatch):
    real = file_write_module.open_contained_file

    def explode() -> None:
        raise RuntimeError("verifier exploded")

    monkeypatch.setattr(
        file_write_module,
        "open_contained_file",
        _read_seam(real, explode),
    )

    tool = FileWriteTool(allowed_dirs=[str(tmp_path)])
    executor = ToolExecutor([tool], verification_timeout=5.0)
    result = _write(tmp_path, executor)

    assert result.success is True
    resolved = resolve_tool_result_verification(result)
    assert resolved.status is VerificationStatus.VERIFICATION_FAILED
    assert resolved.evidence == {"completed": False}
    assert result.verification_receipt is not None


def test_disabling_the_bound_preserves_inline_verification(tmp_path):
    """``verification_timeout=None`` is the backward-compatible escape hatch."""
    tool = FileWriteTool(allowed_dirs=[str(tmp_path)])
    executor = ToolExecutor([tool], verification_timeout=None)
    result = _write(tmp_path, executor)

    resolved = resolve_tool_result_verification(result)
    assert resolved.status is VerificationStatus.VERIFIED
    assert resolved.evidence == {"content_read_back_matched": True}


def test_missing_evidence_is_not_verified():
    """A verifier that observed nothing cannot be promoted to verified."""
    assert (
        normalize_verification_result(None, execution_success=True).status
        is VerificationStatus.NOT_VERIFIED
    )
    assert (
        normalize_verification_result(
            VerificationResult(), execution_success=True
        ).status
        is VerificationStatus.NOT_VERIFIED
    )


def test_supported_tools_are_introspectable():
    """One registry answers "which tools can prove their effect"."""
    supported = supported_verifiable_tools()
    assert supported, "no trusted verifier is registered"
    assert all(
        isinstance(module, str)
        and isinstance(name, str)
        and isinstance(verifier_id, str)
        and module
        and name
        and verifier_id
        for module, name, verifier_id in supported
    )
    verifier_ids = {verifier_id for _, _, verifier_id in supported}
    assert {
        "file_write.read_back",
        "file_read.read_back",
        "apply_patch.read_back",
        "calculator.recompute",
    } <= verifier_ids
