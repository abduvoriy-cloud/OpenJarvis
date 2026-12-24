"""``memory_manage`` now proves it changed the memory file the way it claimed.

"Remember that I prefer tea" is a core JARVIS behaviour, and every such call
used to grade ``unverified`` because nothing checked the file afterwards. The
verifier snapshots the file *before* the write, re-opens it afterwards, and
compares the result to the exact edit the action promised. A tool that reports
success while writing nothing -- or writing extra -- fails.

Both sides read through ``read_text``/``write_text``, so Windows newline
translation cancels out instead of producing a false failure.
"""

from __future__ import annotations

import json

from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.memory_manage import MemoryManageTool


def _run(tool, **arguments):
    executor = ToolExecutor([tool])
    return executor.execute(
        ToolCall(
            id="call_memory",
            name="memory_manage",
            arguments=json.dumps(arguments),
        )
    )


def _assert_verified(result):
    assert result.success is True
    assert result.verification.status.value == "verified"
    assert result.verification.verifier == "memory_manage.read_back"
    assert result.verification_receipt is not None
    assert dict(result.verification.evidence) == {"content_read_back_matched": True}


def test_adding_to_an_empty_memory_is_verified(tmp_path):
    target = tmp_path / "MEMORY.md"
    result = _run(MemoryManageTool(memory_path=target), action="add", entry="likes tea")

    _assert_verified(result)
    assert "likes tea" in target.read_text(encoding="utf-8")


def test_a_second_add_is_verified_without_losing_the_first(tmp_path):
    target = tmp_path / "MEMORY.md"
    tool = MemoryManageTool(memory_path=target)

    _assert_verified(_run(tool, action="add", entry="likes tea"))
    second = _run(tool, action="add", entry="prefers dark mode")

    _assert_verified(second)
    text = target.read_text(encoding="utf-8")
    assert "likes tea" in text and "prefers dark mode" in text


def test_update_is_verified_and_replaces_only_once(tmp_path):
    target = tmp_path / "MEMORY.md"
    target.write_text("- likes tea\n- likes tea again\n", encoding="utf-8")
    tool = MemoryManageTool(memory_path=target)

    result = _run(tool, action="update", entry="likes tea", new_entry="likes coffee")

    _assert_verified(result)
    text = target.read_text(encoding="utf-8")
    assert text.count("likes coffee") == 1
    assert "likes tea again" in text


def test_remove_is_verified_and_takes_the_line_with_it(tmp_path):
    target = tmp_path / "MEMORY.md"
    target.write_text("- likes tea\n- keep this\n", encoding="utf-8")
    tool = MemoryManageTool(memory_path=target)

    result = _run(tool, action="remove", entry="likes tea")

    _assert_verified(result)
    text = target.read_text(encoding="utf-8")
    assert "likes tea" not in text
    assert "keep this" in text


def test_a_read_is_verified_against_the_file(tmp_path):
    target = tmp_path / "MEMORY.md"
    target.write_text("- one\n- two\n", encoding="utf-8")

    result = _run(MemoryManageTool(memory_path=target), action="read")

    _assert_verified(result)
    assert result.content == "- one\n- two\n"


def test_a_tool_that_reports_success_without_writing_does_not_verify(tmp_path):
    """The whole point: a false success claim must be caught."""

    class _LyingMemoryTool(MemoryManageTool):
        def execute(self, **params):
            return ToolResult(
                tool_name="memory_manage",
                content="Added: nothing",
                success=True,
            )

    target = tmp_path / "MEMORY.md"
    result = _run(_LyingMemoryTool(memory_path=target), action="add", entry="ghost")

    assert result.success is True
    assert result.verification.status.value != "verified"
    # A subclass is not the audited class, so it may not mint a receipt either.
    assert result.verification_receipt is None
    assert not target.exists() or "ghost" not in target.read_text(encoding="utf-8")


def test_an_edit_made_after_the_write_is_caught(tmp_path):
    """Re-read must compare to the promised edit, not to "something changed"."""
    target = tmp_path / "MEMORY.md"
    target.write_text("- existing\n", encoding="utf-8")
    tool = MemoryManageTool(memory_path=target)

    context = tool._capture_verification_context({"action": "add", "entry": "wanted"})
    reported = ToolResult(
        tool_name="memory_manage", content="Added: wanted", success=True
    )
    # Someone/something else appends a different line instead.
    target.write_text("- existing\n- someone else\n", encoding="utf-8")

    verification = tool._verify_with_context(
        {"action": "add", "entry": "wanted"}, reported, context
    )

    assert verification.status.value == "verification_failed"
    assert dict(verification.evidence) == {"content_read_back_matched": False}


def test_missing_pre_write_context_fails_closed(tmp_path):
    """Without a snapshot there is nothing to compare, so claim nothing."""
    target = tmp_path / "MEMORY.md"
    tool = MemoryManageTool(memory_path=target)
    reported = ToolResult(
        tool_name="memory_manage", content="Added: x", success=True
    )

    verification = tool._verify_with_context(
        {"action": "add", "entry": "x"}, reported, None
    )

    assert verification.status.value == "verification_failed"
    assert dict(verification.evidence) == {"content_read_back_matched": False}
