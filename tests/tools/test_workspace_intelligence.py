"""Mission 8.3: bounded, read-only workspace intelligence tests.

Every test uses an isolated temporary workspace, never the user's real files.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.core.types import ToolCall
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools._workspace import (
    clear_denied_access_log,
    denied_access_attempts,
)
from openjarvis.tools.workspace_analyze import WorkspaceAnalyzeTool
from openjarvis.tools.workspace_list import WorkspaceListTool
from openjarvis.tools.workspace_read import WorkspaceReadTool
from openjarvis.tools.workspace_search import WorkspaceSearchTool


@pytest.fixture(autouse=True)
def _clean_denials():
    clear_denied_access_log()
    yield
    clear_denied_access_log()


@pytest.fixture
def workspace(tmp_path: Path):
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "outside.txt").write_text("outside secret\n", encoding="utf-8")
    return root, outside


def _call(executor: ToolExecutor, name: str, **arguments):
    return executor.execute(
        ToolCall(
            id="call_1",
            name=name,
            arguments=json.dumps(arguments),
        )
    )


class TestWorkspaceAuthorization:
    def test_empty_policy_denies_every_workspace_tool_and_records_denial(
        self, workspace
    ):
        root, _outside = workspace
        (root / "note.txt").write_text("hello\n", encoding="utf-8")
        tools = [
            (WorkspaceListTool(allowed_dirs=[]), {"path": str(root)}),
            (WorkspaceSearchTool(allowed_dirs=[]), {"query": "hello"}),
            (WorkspaceReadTool(allowed_dirs=[]), {"path": str(root / "note.txt")}),
            (WorkspaceAnalyzeTool(allowed_dirs=[]), {"path": str(root)}),
        ]
        for tool, params in tools:
            result = tool.execute(**params)
            assert result.success is False
            assert result.metadata["blocked"] is True
            assert result.metadata["refusal"] == "workspace_access_denied"
            assert "no workspace directories" in result.content.lower()
        assert len(denied_access_attempts()) == len(tools)
        assert {item.tool for item in denied_access_attempts()} == {
            "workspace_list",
            "workspace_search",
            "workspace_read",
            "workspace_analyze",
        }

    def test_explicit_empty_list_never_loads_ambient_config(self, monkeypatch):
        monkeypatch.setattr(
            "openjarvis.core.config.load_config",
            lambda *a, **k: (_ for _ in ()).throw(
                AssertionError("explicit policy must win")
            ),
        )
        assert WorkspaceListTool(allowed_dirs=[]).spec.name == "workspace_list"
        assert WorkspaceReadTool(allowed_dirs=[]).spec.name == "workspace_read"

    def test_ambient_default_is_deny_by_default(self, monkeypatch):
        cfg = JarvisConfig()  # allowed_dirs defaults to []
        monkeypatch.setattr("openjarvis.core.config.load_config", lambda *a, **k: cfg)
        result = WorkspaceListTool().execute(path=".")
        assert result.success is False
        assert result.metadata["blocked"] is True

    def test_outside_path_denied_before_existence_check(self, workspace, tmp_path):
        root, _outside = workspace
        missing_outside = tmp_path / "missing-outside.txt"
        result = WorkspaceListTool(allowed_dirs=[str(root)]).execute(
            path=str(missing_outside)
        )
        assert result.success is False
        assert "outside allowed directories" in result.content
        assert "not found" not in result.content.lower()
        assert result.metadata["denied_reason"] == "outside_allowed_dirs"

    def test_path_traversal_is_denied(self, workspace):
        root, _outside = workspace
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])
        result = tool.execute(path="../outside/outside.txt")
        assert result.success is False
        assert "outside allowed directories" in result.content
        assert "outside secret" not in result.content

    def test_relative_paths_anchor_to_first_authorized_root(self, workspace, tmp_path):
        root, _outside = workspace
        (root / "note.txt").write_bytes(b"anchored\n")
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])
        # Even if the process cwd changes, relative names stay inside root.
        old_cwd = os.getcwd()
        try:
            os.chdir(tmp_path)
            result = tool.execute(path="note.txt")
        finally:
            os.chdir(old_cwd)
        assert result.success is True
        assert result.content == "anchored\n"

    def test_symlink_file_escape_is_denied(self, workspace):
        root, outside = workspace
        link = root / "link.txt"
        try:
            link.symlink_to(outside / "outside.txt")
        except OSError:
            pytest.skip("filesystem does not permit creating symlinks")
        result = WorkspaceReadTool(allowed_dirs=[str(root)]).execute(path=str(link))
        assert result.success is False
        assert result.metadata["blocked"] is True
        assert "outside secret" not in result.content

    def test_symlinked_directory_is_not_traversed_or_listed(self, workspace):
        root, outside = workspace
        (outside / "leak.txt").write_text("leak\n", encoding="utf-8")
        try:
            (root / "linked").symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip("filesystem does not permit creating symlinks")
        list_result = WorkspaceListTool(allowed_dirs=[str(root)]).execute(
            recursive=True, max_depth=4
        )
        assert list_result.success is True
        assert all("leak" not in entry["path"] for entry in list_result.metadata["entries"])
        assert all("linked" not in entry["path"] for entry in list_result.metadata["entries"])
        search_result = WorkspaceSearchTool(allowed_dirs=[str(root)]).execute(
            query="leak", mode="content"
        )
        assert search_result.success is True
        assert search_result.metadata["results"] == []

    def test_sensitive_files_and_directories_are_excluded(self, workspace):
        root, _outside = workspace
        (root / ".env").write_text("TOKEN=supersecret\n", encoding="utf-8")
        (root / "credentials.json").write_text(
            '{"password":"supersecret"}\n', encoding="utf-8"
        )
        sensitive_dir = root / ".ssh"
        sensitive_dir.mkdir()
        (sensitive_dir / "notes.txt").write_text("supersecret\n", encoding="utf-8")
        (root / "visible.txt").write_text("visible\n", encoding="utf-8")

        listed = WorkspaceListTool(allowed_dirs=[str(root)]).execute(recursive=True)
        names = " ".join(entry["path"] for entry in listed.metadata["entries"])
        assert "visible.txt" in names
        assert ".env" not in names
        assert "credentials.json" not in names
        assert ".ssh" not in names

        read = WorkspaceReadTool(allowed_dirs=[str(root)]).execute(
            path=str(root / ".env")
        )
        assert read.success is False
        assert "sensitive" in read.content.lower()
        assert "supersecret" not in read.content

        search = WorkspaceSearchTool(allowed_dirs=[str(root)]).execute(
            query="supersecret", mode="content"
        )
        assert search.success is True
        assert search.metadata["results"] == []

    def test_hardlink_to_outside_file_is_denied_and_not_listed(self, workspace):
        root, outside = workspace
        link = root / "alias.txt"
        try:
            os.link(outside / "outside.txt", link)
        except OSError:
            pytest.skip("filesystem does not permit creating hard links")
        read = WorkspaceReadTool(allowed_dirs=[str(root)]).execute(path="alias.txt")
        assert read.success is False
        assert read.metadata["blocked"] is True
        assert "outside secret" not in read.content
        listed = WorkspaceListTool(allowed_dirs=[str(root)]).execute()
        assert "alias.txt" not in [
            entry["path"] for entry in listed.metadata["entries"]
        ]
        found = WorkspaceSearchTool(allowed_dirs=[str(root)]).execute(
            query="outside secret", mode="content"
        )
        assert found.success is True
        assert found.metadata["results"] == []

    def test_excluded_generated_directories_are_not_traversed(self, workspace):
        root, _outside = workspace
        git = root / ".git"
        git.mkdir()
        (git / "config").write_text("needle\n", encoding="utf-8")
        nm = root / "node_modules"
        nm.mkdir()
        (nm / "pkg.js").write_text("needle\n", encoding="utf-8")
        (root / "app.py").write_text("needle\n", encoding="utf-8")

        search = WorkspaceSearchTool(allowed_dirs=[str(root)]).execute(query="needle")
        assert search.success is True
        assert [item["path"] for item in search.metadata["results"]] == ["app.py"]


class TestWorkspaceList:
    def test_authorized_listing_is_sorted_and_bounded(self, workspace):
        root, _outside = workspace
        (root / "b.txt").write_text("bb", encoding="utf-8")
        (root / "a.txt").write_text("a", encoding="utf-8")
        (root / "sub").mkdir()
        (root / "sub" / "c.txt").write_text("ccc", encoding="utf-8")

        listed = WorkspaceListTool(allowed_dirs=[str(root)]).execute()
        assert listed.success is True
        assert [entry["path"] for entry in listed.metadata["entries"]] == [
            "a.txt",
            "b.txt",
            "sub",
        ]
        assert listed.metadata["truncated"] is False
        assert listed.metadata["entry_count"] == 3

        truncated = WorkspaceListTool(allowed_dirs=[str(root)]).execute(max_entries=1)
        assert truncated.success is True
        assert truncated.metadata["truncated"] is True
        assert len(truncated.metadata["entries"]) == 1
        assert "truncated" in truncated.content.lower()

        exact = WorkspaceListTool(allowed_dirs=[str(root)]).execute(max_entries=3)
        assert exact.metadata["truncated"] is False

        recursive = WorkspaceListTool(allowed_dirs=[str(root)]).execute(
            recursive=True, max_depth=2
        )
        assert "sub/c.txt" in [entry["path"] for entry in recursive.metadata["entries"]]

    def test_list_rejects_file_and_missing_inside_paths(self, workspace):
        root, _outside = workspace
        (root / "a.txt").write_text("a", encoding="utf-8")
        tool = WorkspaceListTool(allowed_dirs=[str(root)])
        assert tool.execute(path=str(root / "a.txt")).success is False
        assert tool.execute(path="missing-dir").success is False


class TestWorkspaceSearch:
    def test_filename_search_is_case_insensitive_and_filterable(self, workspace):
        root, _outside = workspace
        (root / "Main.py").write_text("x\n", encoding="utf-8")
        (root / "README.md").write_text("main docs\n", encoding="utf-8")
        tool = WorkspaceSearchTool(allowed_dirs=[str(root)])
        result = tool.execute(query="MAIN", mode="filename")
        assert result.success is True
        assert [item["path"] for item in result.metadata["results"]] == ["Main.py"]
        py_only = tool.execute(query="main", mode="both", extensions="py")
        assert [item["path"] for item in py_only.metadata["results"]] == ["Main.py"]

    def test_content_search_returns_line_numbers_snippets_and_zero_match_success(
        self, workspace
    ):
        root, _outside = workspace
        (root / "src").mkdir()
        (root / "src" / "app.py").write_text(
            "first line\nneedle here\nlast\n", encoding="utf-8"
        )
        tool = WorkspaceSearchTool(allowed_dirs=[str(root)])
        result = tool.execute(query="NEEDLE", mode="content")
        assert result.success is True
        assert result.metadata["match_count"] == 1
        item = result.metadata["results"][0]
        assert item["path"] == "src/app.py"
        assert item["line"] == 2
        assert "needle here" in item["snippet"]
        assert result.metadata["truncated"] is False

        zero = tool.execute(query="no-such-token-anywhere", mode="content")
        assert zero.success is True
        assert zero.metadata["results"] == []
        assert zero.metadata["match_count"] == 0
        assert zero.metadata["truncated"] is False
        assert "no matches" in zero.content.lower()

    def test_search_reports_result_truncation_and_file_truncation(self, workspace):
        root, _outside = workspace
        (root / "many.txt").write_text(
            "needle\n" * 10, encoding="utf-8"
        )
        tool = WorkspaceSearchTool(allowed_dirs=[str(root)])
        capped = tool.execute(query="needle", max_results=3)
        assert capped.success is True
        assert capped.metadata["truncated"] is True
        assert capped.metadata["truncation_reason"] == "max_results"
        assert len(capped.metadata["results"]) == 3

        for index in range(3):
            (root / f"f{index}.txt").write_text("nope\n", encoding="utf-8")
        file_capped = tool.execute(query="needle", max_files=1)
        assert file_capped.success is True
        assert file_capped.metadata["truncated"] is True
        assert file_capped.metadata["truncation_reason"] == "max_files"

        large = root / "large.txt"
        large.write_text("needle at start\n" + ("x" * 200) + "\n", encoding="utf-8")
        byte_capped = tool.execute(
            query="needle", path=str(large), max_file_bytes=10
        )
        assert byte_capped.success is True
        assert byte_capped.metadata["truncated"] is True

    def test_binary_files_are_skipped_without_failure(self, workspace):
        root, _outside = workspace
        (root / "binary.bin").write_bytes(b"needle\x00\x01\x02")
        (root / "text.txt").write_text("needle\n", encoding="utf-8")
        result = WorkspaceSearchTool(allowed_dirs=[str(root)]).execute(
            query="needle", mode="content"
        )
        assert result.success is True
        assert result.metadata["binary_files_skipped"] == 1
        assert [item["path"] for item in result.metadata["results"]] == ["text.txt"]


class TestWorkspaceRead:
    def test_bounded_read_reports_byte_and_line_truncation(self, workspace):
        root, _outside = workspace
        target = root / "long.txt"
        target.write_bytes(b"one\ntwo\nthree\n")
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])

        full = tool.execute(path=str(target))
        assert full.success is True
        assert full.content == "one\ntwo\nthree\n"
        assert full.metadata["truncated"] is False

        lines = tool.execute(path=str(target), max_lines=2)
        assert lines.success is True
        assert lines.content == "one\ntwo\n"
        assert lines.metadata["truncated"] is True
        assert lines.metadata["lines_truncated"] is True

        by_bytes = tool.execute(path=str(target), max_bytes=4)
        assert by_bytes.success is True
        assert by_bytes.metadata["truncated"] is True
        assert len(by_bytes.content.encode("utf-8")) <= 4

    def test_binary_rejection_and_invalid_targets(self, workspace):
        root, _outside = workspace
        binary = root / "blob.bin"
        binary.write_bytes(b"\x00\x01\x02\x03")
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])
        result = tool.execute(path=str(binary))
        assert result.success is False
        assert result.metadata["failure_category"] == "binary_file"
        assert "binary" in result.content.lower()

        assert tool.execute(path="missing.txt").success is False
        assert tool.execute(path=str(root)).success is False
        assert tool.execute(path="").success is False

    def test_read_rejects_sensitive_and_hardlinked_or_linked_paths(self, workspace):
        root, outside = workspace
        (root / ".env").write_text("SECRET=1", encoding="utf-8")
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])
        assert tool.execute(path=".env").success is False

        link = root / "inside-link.txt"
        (root / "real.txt").write_text("real\n", encoding="utf-8")
        try:
            link.symlink_to(root / "real.txt")
        except OSError:
            pytest.skip("filesystem does not permit creating symlinks")
        denied = tool.execute(path=str(link))
        assert denied.success is False
        assert denied.metadata["blocked"] is True

    def test_read_does_not_disclose_outside_file_even_for_missing_paths(
        self, workspace, tmp_path
    ):
        root, _outside = workspace
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])
        result = tool.execute(path=str(tmp_path / "absent-outside.txt"))
        assert result.success is False
        assert "outside allowed directories" in result.content
        assert "not found" not in result.content.lower()


class TestWorkspaceAnalyze:
    def test_evidence_backed_discovery_is_grounded_in_observed_files(self, workspace):
        root, _outside = workspace
        (root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        (root / "src").mkdir()
        (root / "src" / "main.py").write_text("print('hi')\n", encoding="utf-8")
        (root / "tests").mkdir()
        (root / "tests" / "test_main.py").write_text("assert True\n", encoding="utf-8")
        (root / "README.md").write_text("# Demo\n", encoding="utf-8")
        (root / ".env").write_text("SECRET=1\n", encoding="utf-8")

        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute()
        assert result.success is True
        meta = result.metadata
        assert "Python" in meta["project_types"]
        assert "pyproject.toml" in meta["manifests"]
        assert ".env" not in meta["manifests"]
        assert "src/main.py" in meta["entry_points"]
        assert "tests/test_main.py" in meta["test_files"]
        assert "src" in meta["top_level_dirs"]
        assert "tests" in meta["top_level_dirs"]
        assert meta["truncated"] is False
        assert meta["files_inspected"] == 4
        assert "Files inspected: 4" in result.content
        assert ".env" not in result.content

    def test_empty_workspace_reports_unknown_without_inventing_project(self, workspace):
        root, _outside = workspace
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute()
        assert result.success is True
        assert result.metadata["project_types"] == []
        assert result.metadata["files_inspected"] == 0
        assert "unknown" in result.content.lower()

    def test_analysis_reports_max_files_truncation(self, workspace):
        root, _outside = workspace
        for index in range(4):
            (root / f"m{index}.py").write_text("x = 1\n", encoding="utf-8")
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(max_files=2)
        assert result.success is True
        assert result.metadata["truncated"] is True
        assert result.metadata["files_inspected"] == 2
        assert "truncated" in result.content.lower()


class TestWorkspaceReceiptsAndWiring:
    def test_receipts_distinguish_success_failure_and_blocked(self, workspace):
        root, _outside = workspace
        (root / "note.txt").write_text("alpha\nbeta\n", encoding="utf-8")
        tools = [
            WorkspaceListTool(allowed_dirs=[str(root)]),
            WorkspaceSearchTool(allowed_dirs=[str(root)]),
            WorkspaceReadTool(allowed_dirs=[str(root)]),
            WorkspaceAnalyzeTool(allowed_dirs=[str(root)]),
        ]
        executor = ToolExecutor(tools)

        listed = _call(executor, "workspace_list")
        assert listed.success is True
        assert listed.operation_receipt is not None
        assert listed.operation_receipt.execution_status == "succeeded"
        assert listed.operation_receipt.verification_status == "verified"
        assert listed.verification.verifier == "workspace_list.state_read_back"

        zero = _call(executor, "workspace_search", query="not-present")
        assert zero.success is True
        assert zero.operation_receipt.execution_status == "succeeded"
        # A successful zero-result search stays success and is independently
        # verified against the re-read search state.
        assert zero.metadata["results"] == []
        assert zero.operation_receipt.verification_status == "verified"
        assert zero.verification.verifier == "workspace_search.matches_read_back"

        truncated = _call(
            executor, "workspace_search", query="alpha", max_results=1
        )
        assert truncated.success is True
        assert truncated.metadata["truncated"] is False

        read = _call(executor, "workspace_read", path=str(root / "note.txt"))
        assert read.success is True
        assert read.verification.status.value == "verified"
        assert read.verification.verifier == "workspace_read.read_back"
        assert dict(read.verification.evidence) == {"content_read_back_matched": True}
        assert read.operation_receipt.execution_status == "succeeded"
        assert read.operation_receipt.verification_status == "verified"

        truncated_read = _call(
            executor, "workspace_read", path=str(root / "note.txt"), max_lines=1
        )
        assert truncated_read.success is True
        assert truncated_read.metadata["truncated"] is True
        assert truncated_read.verification.status.value == "verified"

        denied = _call(executor, "workspace_read", path="../outside/outside.txt")
        assert denied.success is False
        assert denied.metadata["blocked"] is True
        assert denied.verification.status.value == "not_verified"
        assert denied.verification_receipt is None
        assert denied.operation_receipt.execution_status == "blocked"
        assert denied.operation_receipt.verification_status == "not_verified"

        analyzed = _call(executor, "workspace_analyze")
        assert analyzed.success is True
        assert analyzed.operation_receipt.execution_status == "succeeded"
        assert analyzed.operation_receipt.verification_status == "verified"
        assert analyzed.verification.verifier == "workspace_analyze.state_read_back"

    def test_file_tool_kwargs_binds_workspace_tools_without_read_anywhere(self):
        from openjarvis.tools._paths import file_tool_kwargs

        cfg = JarvisConfig()
        cfg.security.allowed_dirs = []
        cfg.security.allow_read_anywhere = True
        for name in (
            "workspace_list",
            "workspace_search",
            "workspace_read",
            "workspace_analyze",
        ):
            assert file_tool_kwargs(name, cfg) == {"allowed_dirs": []}
            assert "allow_read_anywhere" not in file_tool_kwargs(name, cfg)

    def test_workspace_tools_can_be_configured_via_entry_points(
        self, workspace, monkeypatch
    ):
        root, _outside = workspace
        (root / "note.txt").write_bytes(b"allowed\n")
        cfg = JarvisConfig()
        cfg.security.allowed_dirs = [str(root)]
        cfg.tools.enabled = (
            "workspace_list,workspace_search,workspace_read,workspace_analyze"
        )
        from openjarvis.agents.tool_resolver import ensure_registries_populated

        ensure_registries_populated()

        from openjarvis.cli.ask import _build_tools

        cli_tools = {
            tool.spec.name: tool
            for tool in _build_tools(
                ["workspace_list", "workspace_search", "workspace_read", "workspace_analyze"],
                cfg,
                None,
                "",
            )
        }
        assert cli_tools["workspace_read"].execute(path="note.txt").content == "allowed\n"

        from openjarvis.system.builder import SystemBuilder

        system_tools = {
            tool.spec.name: tool
            for tool in SystemBuilder(config=cfg)._resolve_tools(cfg, None, "", None)
        }
        for name in cli_tools:
            assert name in system_tools
        assert system_tools["workspace_list"].execute().success is True

        from openjarvis.mcp.server import MCPServer

        mcp_tools = {
            tool.spec.name: tool
            for tool in MCPServer(allowed_dirs=cfg.security.allowed_dirs).get_tools()
        }
        assert "workspace_read" in mcp_tools
        assert mcp_tools["workspace_read"].execute(path="note.txt").content == "allowed\n"
