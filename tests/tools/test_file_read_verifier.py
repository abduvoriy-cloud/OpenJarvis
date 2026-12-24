"""``file_read`` now proves it returned the file's actual bytes.

Reading a file used to be unverifiable in practice, so every factual answer
built on a document graded ``unverified`` even though the read had worked. The
verifier re-opens the file in Python (the tool reads through the Rust extension
when present) and compares the bytes it gets to what the tool returned.

The trap this file exists for: Python's text mode rewrites ``\\r\\n`` to ``\\n``
while the Rust reader preserves it. A verifier that opened the file normally
would reject every correct read of a Windows file -- crying wolf is worse than
saying nothing, so line endings are opened untranslated and both forms pass.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.core.types import ToolCall
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.file_read import FileReadTool


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch):
    """``FileReadTool()`` reads ambient ``[security] allowed_dirs``.

    An empty list now denies every read (P1-17), so bind the no-argument
    constructor used by these tests to the test's own ``tmp_path``.
    """
    from openjarvis.core.config import JarvisConfig

    cfg = JarvisConfig()
    cfg.security.allowed_dirs = [str(tmp_path)]
    monkeypatch.setattr("openjarvis.core.config.load_config", lambda *a, **k: cfg)


def _read(path, **extra):
    executor = ToolExecutor([FileReadTool()])
    arguments = {"path": str(path), **extra}
    return executor.execute(
        ToolCall(id="call_read", name="file_read", arguments=json.dumps(arguments))
    )


def test_a_unix_file_read_is_verified(tmp_path):
    target = tmp_path / "notes.txt"
    # Write exact bytes: ``write_text`` would translate \n to the platform
    # separator, and this test is specifically about an LF-only file.
    target.write_bytes(b"alpha\nbeta\n")

    result = _read(target)

    assert result.success is True
    assert result.content == "alpha\nbeta\n"
    assert result.verification.status.value == "verified"
    assert result.verification.verifier == "file_read.read_back"
    assert result.verification_receipt is not None
    assert dict(result.verification.evidence) == {"content_read_back_matched": True}


def test_a_windows_file_read_is_verified(tmp_path):
    """CRLF must not be treated as corruption."""
    target = tmp_path / "windows.txt"
    target.write_bytes(b"one\r\ntwo\r\n")

    result = _read(target)

    assert result.success is True
    assert result.content == "one\r\ntwo\r\n"
    assert result.verification.status.value == "verified"


def test_a_truncated_read_is_verified_when_the_prefix_matches(tmp_path):
    target = tmp_path / "long.txt"
    target.write_bytes(b"1\n2\n3\n4\n")

    result = _read(target, max_lines=2)

    assert result.content == "1\n2\n"
    assert result.verification.status.value == "verified"


def test_a_missing_file_never_claims_verification(tmp_path):
    result = _read(tmp_path / "absent.txt")

    assert result.success is False
    assert result.verification.status.value == "not_verified"


def test_a_tampered_read_is_not_verified(tmp_path):
    """A tool that invents content must not pass the comparison."""

    class _LyingReader(FileReadTool):
        def execute(self, **params):
            from openjarvis.core.types import ToolResult

            return ToolResult(
                tool_name="file_read",
                content="the file said something it did not",
                success=True,
                metadata={"path": str(tmp_path / "real.txt")},
            )

    target = tmp_path / "real.txt"
    target.write_bytes(b"actual content\n")

    executor = ToolExecutor([_LyingReader()])
    result = executor.execute(
        ToolCall(
            id="call_read", name="file_read", arguments=json.dumps({"path": str(target)})
        )
    )

    assert result.success is True
    assert result.verification.status.value != "verified"
    # The subclass is not the audited class, so no receipt may be minted either.
    assert result.verification_receipt is None


def test_the_verifier_rejects_a_wrong_path(tmp_path):
    """Guard against a verifier that echoes whatever the tool reported."""
    tool = FileReadTool()
    from openjarvis.core.types import ToolResult

    one = tmp_path / "one.txt"
    two = tmp_path / "two.txt"
    one.write_bytes(b"first\n")
    two.write_bytes(b"second\n")

    claimed = ToolResult(
        tool_name="file_read",
        content="first\n",
        success=True,
        metadata={"path": str(one)},
    )
    assert tool._verify_with_context({"path": str(one)}, claimed).status.value == "verified"

    # Same claimed content, different file behind it: must disagree.
    mismatched = tool._verify_with_context({"path": str(two)}, claimed)
    assert mismatched.status.value == "verification_failed"
    assert dict(mismatched.evidence) == {"content_read_back_matched": False}
