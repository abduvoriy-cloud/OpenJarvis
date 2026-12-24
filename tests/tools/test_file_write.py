"""Tests for the file_write tool."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

import pytest

from openjarvis.core.types import (
    ToolCall,
    VerificationStatus,
)
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.file_write import FileWriteTool


def _execute_with_verification(tool, **params):
    return ToolExecutor([tool]).execute(
        ToolCall(
            id="file-write-test",
            name="file_write",
            arguments=json.dumps(params),
        )
    )


def _file_write_tool(tmp_path):
    return FileWriteTool(allowed_dirs=[str(tmp_path)])


class TestFileWriteTool:
    def test_spec(self):
        tool = FileWriteTool()
        assert tool.spec.name == "file_write"
        assert tool.spec.category == "filesystem"
        assert "file:write" in tool.spec.required_capabilities

    def test_no_path(self):
        tool = FileWriteTool()
        result = tool.execute(path="", content="hello")
        assert result.success is False
        assert "No path" in result.content

    def test_no_content(self):
        tool = FileWriteTool()
        result = tool.execute(path="/tmp/test.txt")
        assert result.success is False
        assert "No content" in result.content

    def test_write_file(self, tmp_path):
        f = tmp_path / "test.txt"
        tool = _file_write_tool(tmp_path)
        result = tool.execute(path=str(f), content="hello world\n")
        assert result.success is True
        assert f.read_text(encoding="utf-8") == "hello world\n"
        assert result.metadata["size_bytes"] > 0
        assert result.metadata["path"] == str(f.resolve())

    def test_append_mode(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("line1\n", encoding="utf-8")
        tool = _file_write_tool(tmp_path)
        result = tool.execute(path=str(f), content="line2\n", mode="append")
        assert result.success is True
        assert f.read_text(encoding="utf-8") == "line1\nline2\n"

    def test_create_dirs(self, tmp_path):
        f = tmp_path / "sub" / "deep" / "test.txt"
        tool = _file_write_tool(tmp_path)
        result = tool.execute(
            path=str(f),
            content="nested",
            create_dirs=True,
        )
        if os.name == "nt":
            assert result.success is False
            assert not f.exists()
        else:
            assert result.success is True
            assert f.read_text(encoding="utf-8") == "nested"

    def test_create_dirs_false_missing_parent(self, tmp_path):
        f = tmp_path / "nonexistent" / "test.txt"
        tool = _file_write_tool(tmp_path)
        result = tool.execute(path=str(f), content="data")
        assert result.success is False
        assert "Parent directory does not exist" in result.content

    def test_blocks_env_file(self, tmp_path):
        f = tmp_path / ".env"
        tool = _file_write_tool(tmp_path)
        result = tool.execute(path=str(f), content="SECRET=foo")
        assert result.success is False
        assert "sensitive" in result.content.lower()

    def test_blocks_pem_file(self, tmp_path):
        f = tmp_path / "server.pem"
        tool = _file_write_tool(tmp_path)
        result = tool.execute(
            path=str(f),
            content="-----BEGIN CERTIFICATE-----",
        )
        assert result.success is False
        assert "sensitive" in result.content.lower()

    def test_blocks_credentials_json(self, tmp_path):
        f = tmp_path / "credentials.json"
        tool = _file_write_tool(tmp_path)
        result = tool.execute(path=str(f), content='{"token": "abc"}')
        assert result.success is False
        assert "sensitive" in result.content.lower()

    @pytest.mark.parametrize(
        "alias_name,target_name", [("notes.txt", ".env"), (".env", "notes.txt")]
    )
    @pytest.mark.parametrize("target_exists", [True, False])
    @pytest.mark.parametrize("mode", ["write", "append"])
    def test_blocks_symlink_alias_to_sensitive_file(
        self, tmp_path, alias_name, target_name, target_exists, mode
    ):
        sensitive = tmp_path / target_name
        if target_exists:
            sensitive.write_text("SECRET=foo", encoding="utf-8")
        alias = tmp_path / alias_name
        try:
            alias.symlink_to(sensitive)
        except OSError:
            pytest.skip("filesystem does not permit creating symlinks")

        result = _file_write_tool(tmp_path).execute(
            path=str(alias), content="SECRET=bar", mode=mode
        )

        assert result.success is False
        assert "sensitive" in result.content.lower()
        if target_exists:
            assert sensitive.read_text(encoding="utf-8") == "SECRET=foo"
        else:
            assert not sensitive.exists()

    def test_allowed_dirs_blocks(self, tmp_path):
        f = tmp_path / "test.txt"
        tool = FileWriteTool(allowed_dirs=["/some/other/dir"])
        result = tool.execute(path=str(f), content="data")
        assert result.success is False
        assert "Access denied" in result.content

    def test_empty_allowlist_denies_writes(self, tmp_path):
        target = tmp_path / "blocked.txt"
        result = FileWriteTool(allowed_dirs=[]).execute(
            path=str(target),
            content="must not be written",
        )
        assert result.success is False
        assert not target.exists()

    def test_allowed_dirs_permits(self, tmp_path):
        f = tmp_path / "ok.txt"
        tool = FileWriteTool(allowed_dirs=[str(tmp_path)])
        result = tool.execute(path=str(f), content="ok data")
        assert result.success is True
        assert f.read_text(encoding="utf-8") == "ok data"

    def test_file_size_limit(self, tmp_path):
        f = tmp_path / "big.txt"
        # 10 MB + 1 byte exceeds the limit
        big_content = "x" * (10_485_761)
        tool = _file_write_tool(tmp_path)
        result = tool.execute(path=str(f), content=big_content)
        assert result.success is False
        assert "too large" in result.content.lower()

    def test_write_creates_new_file(self, tmp_path):
        f = tmp_path / "new_file.txt"
        assert not f.exists()
        tool = _file_write_tool(tmp_path)
        result = tool.execute(path=str(f), content="brand new")
        assert result.success is True
        assert f.exists()
        assert f.read_text(encoding="utf-8") == "brand new"

    def test_overwrite_existing_file(self, tmp_path):
        f = tmp_path / "existing.txt"
        f.write_text("old content", encoding="utf-8")
        tool = _file_write_tool(tmp_path)
        result = tool.execute(path=str(f), content="new content")
        assert result.success is True
        assert f.read_text(encoding="utf-8") == "new content"

    def test_executor_verifies_write_by_reading_content_back(self, tmp_path):
        f = tmp_path / "verified.txt"
        result = _execute_with_verification(
            _file_write_tool(tmp_path),
            path=str(f),
            content="private file contents",
        )

        assert result.success is True
        assert result.verification.status is VerificationStatus.VERIFIED
        assert result.verification.verifier == "file_write.read_back"
        assert result.verification.evidence == {"content_read_back_matched": True}
        assert "private file contents" not in repr(result.verification)
        assert "_verification_context" not in asdict(result)
        assert "_verification_file_identity" not in asdict(result)

    def test_readback_mismatch_is_not_verified(self, tmp_path, monkeypatch):
        f = tmp_path / "mismatch.txt"
        from openjarvis.tools import file_write

        original_open = file_write.open_contained_file

        def mismatched_read(path, *args, **kwargs):
            if kwargs.get("access") == "read":
                Path(path).write_text("different content", encoding="utf-8")
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(file_write, "open_contained_file", mismatched_read)
        result = _execute_with_verification(
            _file_write_tool(tmp_path),
            path=str(f),
            content="expected content",
        )

        assert result.success is True
        assert result.verification.status is VerificationStatus.VERIFICATION_FAILED
        assert result.verification.evidence["content_read_back_matched"] is False

    def test_replaced_file_identity_fails_readback_verification(
        self,
        tmp_path,
        monkeypatch,
    ):
        f = tmp_path / "replaced.txt"
        from openjarvis.tools import file_write

        original_open = file_write.open_contained_file

        def replaced_read(path, *args, **kwargs):
            if kwargs.get("access") == "read":
                Path(path).rename(Path(path).with_suffix(".original"))
                Path(path).write_text("expected content", encoding="utf-8")
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(file_write, "open_contained_file", replaced_read)
        result = _execute_with_verification(
            _file_write_tool(tmp_path),
            path=str(f),
            content="expected content",
        )

        assert result.success is True
        assert result.verification.status is VerificationStatus.VERIFICATION_FAILED
        assert result.verification.evidence["content_read_back_matched"] is False

    @pytest.mark.skipif(os.name == "nt", reason="POSIX dir_fd race test")
    def test_parent_symlink_swap_fails_closed(self, tmp_path, monkeypatch):
        import openjarvis.tools._safe_file_write as safe_file_write

        allowed = tmp_path / "allowed"
        outside = tmp_path / "outside"
        parent = allowed / "sub"
        allowed.mkdir()
        outside.mkdir()
        parent.mkdir()
        original_open = safe_file_write.os.open
        swapped = False

        def swap_before_open(path, *args, **kwargs):
            nonlocal swapped
            if path == "sub" and "dir_fd" in kwargs and not swapped:
                parent.rename(allowed / "sub-original")
                parent.symlink_to(outside, target_is_directory=True)
                swapped = True
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(safe_file_write.os, "open", swap_before_open)
        result = FileWriteTool(allowed_dirs=[str(allowed)]).execute(
            path=str(parent / "escape.txt"),
            content="must remain outside",
        )

        assert swapped
        assert result.success is False
        assert not (outside / "escape.txt").exists()

    def test_readback_error_is_not_verified(self, tmp_path, monkeypatch):
        f = tmp_path / "read-error.txt"
        from openjarvis.tools import file_write

        original_open = file_write.open_contained_file

        def failing_read(path, *args, **kwargs):
            if kwargs.get("access") == "read":
                raise OSError("read denied")
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(file_write, "open_contained_file", failing_read)
        result = _execute_with_verification(
            _file_write_tool(tmp_path),
            path=str(f),
            content="written content",
        )

        assert result.success is True
        assert result.verification.status is VerificationStatus.VERIFICATION_FAILED
        assert result.verification.evidence["content_read_back_matched"] is False

    def test_executor_verifies_append_and_preserved_prefix(self, tmp_path):
        f = tmp_path / "append-verified.txt"
        f.write_text("existing prefix\n", encoding="utf-8")
        result = _execute_with_verification(
            _file_write_tool(tmp_path),
            path=str(f),
            content="new suffix\n",
            mode="append",
        )

        assert result.success is True
        assert result.verification.status is VerificationStatus.VERIFIED
        assert result.verification.evidence["content_read_back_matched"] is True
        assert f.read_text(encoding="utf-8") == "existing prefix\nnew suffix\n"

    def test_direct_append_result_does_not_expose_verification_context(self, tmp_path):
        f = tmp_path / "direct-append.txt"
        f.write_text("private original prefix", encoding="utf-8")

        result = _file_write_tool(tmp_path).execute(
            path=str(f),
            content=" appended",
            mode="append",
        )
        serialized = asdict(result)

        assert result.success is True
        assert "_verification_context" not in serialized
        assert "prefix_sha256" not in repr(serialized)
        assert "private original prefix" not in repr(serialized)

    def test_concurrent_appends_keep_verification_context_per_call(self, tmp_path):
        files = [tmp_path / "first.txt", tmp_path / "second.txt"]
        prefixes = ["first prefix", "second prefix"]
        for path, prefix in zip(files, prefixes):
            path.write_text(prefix, encoding="utf-8")

        executor = ToolExecutor([_file_write_tool(tmp_path)])
        calls = [
            ToolCall(
                id=f"append-{index}",
                name="file_write",
                arguments=json.dumps(
                    {
                        "path": str(path),
                        "content": f" suffix-{index}",
                        "mode": "append",
                    }
                ),
            )
            for index, path in enumerate(files)
        ]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(executor.execute, calls))

        assert all(
            result.verification.status is VerificationStatus.VERIFIED
            for result in results
        )
        assert files[0].read_text(encoding="utf-8") == "first prefix suffix-0"
        assert files[1].read_text(encoding="utf-8") == "second prefix suffix-1"

    def test_invalid_mode(self, tmp_path):
        f = tmp_path / "test.txt"
        tool = _file_write_tool(tmp_path)
        result = tool.execute(
            path=str(f),
            content="data",
            mode="invalid",
        )
        assert result.success is False
        assert "Invalid mode" in result.content

    def test_dry_run_reports_diff_and_writes_nothing(self, tmp_path):
        f = tmp_path / "preview.txt"
        f.write_text("one\ntwo\nthree\n", encoding="utf-8")

        result = _file_write_tool(tmp_path).execute(
            path=str(f),
            content="one\nTWO\nthree\nfour\n",
            dry_run=True,
        )

        assert result.success is True
        assert "Preview only" in result.content
        assert result.metadata["preview"] is True
        assert result.metadata["would_change"] is True
        assert "-two" in result.metadata["diff"]
        assert "+TWO" in result.metadata["diff"]
        # The disk did not move.
        assert f.read_text(encoding="utf-8") == "one\ntwo\nthree\n"

    def test_dry_run_create_reports_new_file(self, tmp_path):
        f = tmp_path / "new.txt"
        result = _file_write_tool(tmp_path).execute(
            path=str(f), content="new\n", dry_run=True
        )
        assert result.success is True
        assert result.metadata["would_create"] is True
        assert not f.exists()

    def test_executor_does_not_claim_verification_for_preview(self, tmp_path):
        f = tmp_path / "preview-verification.txt"
        f.write_text("old\n", encoding="utf-8")
        result = _execute_with_verification(
            _file_write_tool(tmp_path),
            path=str(f),
            content="new\n",
            dry_run=True,
        )
        assert result.success is True
        assert result.verification.status is VerificationStatus.NOT_VERIFIED
        assert result.operation_receipt.verification_status == "not_verified"
        assert result.operation_receipt.output_refs == ()

    def test_backup_creates_readable_copy_before_overwrite(self, tmp_path):
        f = tmp_path / "backup.txt"
        f.write_text("original\n", encoding="utf-8")
        result = _file_write_tool(tmp_path).execute(
            path=str(f), content="replacement\n", backup=True
        )
        assert result.success is True
        backup = tmp_path / "backup.txt.bak"
        assert result.metadata["backup_path"] == str(backup.resolve())
        assert backup.read_text(encoding="utf-8") == "original\n"
        assert f.read_text(encoding="utf-8") == "replacement\n"
