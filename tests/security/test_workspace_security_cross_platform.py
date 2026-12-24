"""Mission 8.4 WP-B: cross-platform workspace containment security tests.

Covers Windows junctions/reparse points, case-insensitive containment, mixed
separators, canonical normalization, hard links, symlinks, traversal-time
re-validation, and handle-bound TOCTOU resistance.  Every test uses isolated
temporary directories.  Tests that require an OS feature the host refuses to
provide (for example symlink creation without privilege) are skipped with an
explicit reason - a skip is never treated as evidence of containment.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest

from openjarvis.security.audit import AuditLogger
from openjarvis.security.workspace_audit import (
    EVENT_HARDLINK_REJECTED,
    EVENT_SYMLINK_REJECTED,
)
from openjarvis.tools import _workspace as workspace_module
from openjarvis.tools._workspace import (
    AccessDenied,
    WorkspaceGuard,
    _entry_is_link,
    _is_within,
    clear_denied_access_log,
    is_link_or_reparse_point,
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
    outside = tmp_path / "outside"
    (root / "sub").mkdir(parents=True)
    outside.mkdir()
    (root / "note.txt").write_bytes(b"NOTE-CONTENT-123\n")
    (root / "sub" / "inner.txt").write_bytes(b"INNER-CONTENT-456\n")
    (outside / "secret.txt").write_bytes(b"OUTSIDE-SECRET-789\n")
    return root, outside


def _remove_link(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            os.rmdir(path)
        else:
            os.unlink(path)
    except OSError:
        pass


def _make_junction(link: Path, target: Path) -> bool:
    if sys.platform != "win32":
        return False
    try:
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and link.exists()


class TestCanonicalizationAndPaths:
    def test_nul_byte_is_rejected_cleanly(self, workspace):
        root, _outside = workspace
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])
        result = tool.execute(path="note.txt\x00.txt")
        assert result.success is False
        assert result.metadata["blocked"] is True
        assert result.metadata["denied_reason"] == "invalid_path"

    def test_parent_component_inside_root_is_allowed(self, workspace):
        root, _outside = workspace
        read = WorkspaceReadTool(allowed_dirs=[str(root)])
        result = read.execute(path="sub/../note.txt")
        assert result.success is True
        assert result.content == "NOTE-CONTENT-123\n"
        assert result.metadata["path"] == str((root / "note.txt").resolve())

        search = WorkspaceSearchTool(allowed_dirs=[str(root)])
        found = search.execute(query="INNER-CONTENT", path="sub/../sub")
        assert found.success is True
        assert [item["path"] for item in found.metadata["results"]] == [
            "inner.txt"
        ]

    @pytest.mark.parametrize(
        "path_value",
        ["../outside/secret.txt", "sub/../../outside/secret.txt"],
    )
    def test_relative_parent_escape_is_traversal(self, workspace, path_value):
        root, _outside = workspace
        result = WorkspaceReadTool(allowed_dirs=[str(root)]).execute(
            path=path_value
        )
        assert result.success is False
        assert result.metadata["blocked"] is True
        assert result.metadata["denied_reason"] == "traversal"
        assert "OUTSIDE-SECRET-789" not in result.content

    def test_absolute_parent_escape_is_traversal(self, workspace):
        root, outside = workspace
        escaped = str(root / ".." / "outside" / "secret.txt")
        result = WorkspaceReadTool(allowed_dirs=[str(root)]).execute(path=escaped)
        assert result.success is False
        assert result.metadata["denied_reason"] == "traversal"
        assert "OUTSIDE-SECRET-789" not in result.content

        absolute_outside = WorkspaceReadTool(allowed_dirs=[str(root)]).execute(
            path=str(outside / "secret.txt")
        )
        assert absolute_outside.success is False
        assert absolute_outside.metadata["denied_reason"] == "outside_allowed_dirs"

    def test_dot_and_duplicate_separators_normalize_inside_root(self, workspace):
        root, _outside = workspace
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])
        dotted = tool.execute(path="./note.txt")
        assert dotted.success is True
        assert dotted.content == "NOTE-CONTENT-123\n"
        duplicated = tool.execute(path="sub//inner.txt")
        assert duplicated.success is True
        assert duplicated.content == "INNER-CONTENT-456\n"

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows path semantics")
    def test_windows_mixed_separators_resolve_same_file(self, workspace):
        root, _outside = workspace
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])
        forward = tool.execute(path="sub/inner.txt")
        backslash = tool.execute(path="sub\\inner.txt")
        assert forward.success is True and forward.content == "INNER-CONTENT-456\n"
        assert backslash.success is True and backslash.content == "INNER-CONTENT-456\n"

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows path semantics")
    def test_windows_case_insensitive_containment(self, workspace):
        root, _outside = workspace
        assert _is_within(str(root).upper(), str(root)) is True
        # A sibling whose name shares a prefix is still outside.
        sibling = root.parent / (root.name + "_other")
        sibling.mkdir()
        assert _is_within(str(sibling), str(root)) is False

        upper_path = str(root).upper() + "\\NOTE.TXT"
        result = WorkspaceReadTool(allowed_dirs=[str(root)]).execute(path=upper_path)
        assert result.success is True
        assert result.content == "NOTE-CONTENT-123\n"

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows path semantics")
    def test_windows_case_insensitive_outside_path_still_denied(self, workspace):
        root, outside = workspace
        outside_upper = str(outside).upper() + "\\SECRET.TXT"
        result = WorkspaceReadTool(allowed_dirs=[str(root)]).execute(
            path=outside_upper
        )
        assert result.success is False
        assert result.metadata["denied_reason"] == "outside_allowed_dirs"
        assert "OUTSIDE-SECRET-789" not in result.content


class TestMockedReparseDecisions:
    def test_reparse_attribute_and_symlink_modes_detected(self, monkeypatch):
        reparse = types.SimpleNamespace(
            st_mode=stat.S_IFREG | 0o644, st_file_attributes=0x400
        )
        monkeypatch.setattr(workspace_module.os, "lstat", lambda _p: reparse)
        assert is_link_or_reparse_point(Path("anything")) is True

        link = types.SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
        monkeypatch.setattr(workspace_module.os, "lstat", lambda _p: link)
        assert is_link_or_reparse_point(Path("anything")) is True

        regular = types.SimpleNamespace(
            st_mode=stat.S_IFREG | 0o644, st_file_attributes=0
        )
        monkeypatch.setattr(workspace_module.os, "lstat", lambda _p: regular)
        assert is_link_or_reparse_point(Path("anything")) is False

        def missing(_p):
            raise FileNotFoundError("gone")

        monkeypatch.setattr(workspace_module.os, "lstat", missing)
        assert is_link_or_reparse_point(Path("anything")) is False

        class FakeEntry:
            def is_symlink(self):
                return False

            def stat(self, *, follow_symlinks):
                return reparse

        assert _entry_is_link(FakeEntry()) is True  # type: ignore[arg-type]

    def test_mocked_directory_link_skipped_by_list_search_and_analyze(
        self, workspace, monkeypatch
    ):
        root, _outside = workspace
        linked_dir = root / "linked_dir"
        linked_dir.mkdir()
        (linked_dir / "leak.txt").write_bytes(b"needle-in-linked\n")
        original = _entry_is_link

        def fake_entry_is_link(entry):
            if entry.name == "linked_dir":
                return True
            return original(entry)

        monkeypatch.setattr(workspace_module, "_entry_is_link", fake_entry_is_link)
        guard = WorkspaceGuard(allowed_dirs=[str(root)], load_ambient=False)

        listed = WorkspaceListTool(allowed_dirs=[str(root)]).execute(recursive=True)
        assert listed.success is True
        paths = [entry["path"] for entry in listed.metadata["entries"]]
        assert "linked_dir" not in paths
        assert "linked_dir/leak.txt" not in paths
        assert "note.txt" in paths
        assert listed.metadata["skipped"] >= 1

        files = [str(p.relative_to(root)) for p in guard.iter_files(root)]
        assert "linked_dir/leak.txt" not in files
        assert "note.txt" in files

        searched = WorkspaceSearchTool(allowed_dirs=[str(root)]).execute(
            query="needle-in-linked"
        )
        assert searched.success is True
        assert searched.metadata["results"] == []

        analyzed = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute()
        assert analyzed.success is True
        assert analyzed.metadata["files_inspected"] == 2

    def test_traversal_time_revalidation_skips_directory_marked_link(
        self, workspace, monkeypatch
    ):
        root, _outside = workspace
        sub = (root / "sub").resolve()
        original = is_link_or_reparse_point

        def fake_mark(path):
            try:
                if os.path.normcase(os.path.abspath(path)) == os.path.normcase(
                    str(sub)
                ):
                    return True
            except (OSError, ValueError):
                pass
            return original(path)

        monkeypatch.setattr(
            workspace_module, "is_link_or_reparse_point", fake_mark
        )
        guard = WorkspaceGuard(allowed_dirs=[str(root)], load_ambient=False)

        entries, _truncated, skipped = guard.list_directory(root, recursive=True)
        paths = [entry["path"] for entry in entries]
        assert "sub/inner.txt" not in paths
        assert "note.txt" in paths
        assert skipped >= 1

        yielded = [str(p.relative_to(root)) for p in guard.iter_files(root)]
        assert "sub/inner.txt" not in yielded
        assert "note.txt" in yielded

        start_entries, _truncated, start_skipped = guard.list_directory(sub)
        assert start_entries == []
        assert start_skipped >= 1

    def test_mocked_link_component_rejected_before_read(self, workspace, monkeypatch):
        root, _outside = workspace
        sub = (root / "sub").resolve()
        original = is_link_or_reparse_point

        def fake_mark(path):
            try:
                if os.path.normcase(os.path.abspath(path)) == os.path.normcase(
                    str(sub)
                ):
                    return True
            except (OSError, ValueError):
                pass
            return original(path)

        monkeypatch.setattr(
            workspace_module, "is_link_or_reparse_point", fake_mark
        )
        tool = WorkspaceReadTool(allowed_dirs=[str(root)])
        denied = tool.execute(path="sub/inner.txt")
        assert denied.success is False
        assert denied.metadata["blocked"] is True
        assert denied.metadata["denied_reason"] == "symlink_not_allowed"
        assert "INNER-CONTENT-456" not in denied.content

        allowed = tool.execute(path="note.txt")
        assert allowed.success is True
        assert allowed.content == "NOTE-CONTENT-123\n"


class TestRealLinksAndHardLinks:
    def test_real_symlink_escape_is_denied_and_audited(self, workspace, tmp_path):
        root, outside = workspace
        file_link = root / "link.txt"
        dir_link = root / "linked_dir"
        try:
            os.symlink(outside / "secret.txt", file_link)
        except (OSError, NotImplementedError):
            pytest.skip("host does not permit creating symbolic links")
        try:
            os.symlink(outside, dir_link, target_is_directory=True)
        except (OSError, NotImplementedError):
            dir_link = None  # type: ignore[assignment]

        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        try:
            read = WorkspaceReadTool(
                allowed_dirs=[str(root)], audit_logger=logger
            ).execute(path="link.txt")
            nested = WorkspaceReadTool(
                allowed_dirs=[str(root)], audit_logger=logger
            ).execute(path="linked_dir/secret.txt")
            listed = WorkspaceListTool(
                allowed_dirs=[str(root)], audit_logger=logger
            ).execute(recursive=True)
            searched = WorkspaceSearchTool(
                allowed_dirs=[str(root)], audit_logger=logger
            ).execute(query="OUTSIDE-SECRET")
            rows = logger.query_workspace(limit=200)
        finally:
            logger.close()
            _remove_link(file_link)
            if dir_link is not None:
                _remove_link(dir_link)

        assert read.success is False
        assert read.metadata["blocked"] is True
        assert read.metadata["denied_reason"] in {
            "symlink_not_allowed",
            "reparse_point",
            "symlink_escape",
        }
        assert "OUTSIDE-SECRET-789" not in read.content

        if dir_link is not None:
            assert nested.success is False
            assert nested.metadata["blocked"] is True
            assert "OUTSIDE-SECRET-789" not in nested.content

        assert listed.success is True
        listed_paths = [entry["path"] for entry in listed.metadata["entries"]]
        assert "link.txt" not in listed_paths
        assert "linked_dir" not in listed_paths
        assert "linked_dir/secret.txt" not in listed_paths

        assert searched.success is True
        assert searched.metadata["results"] == []
        assert "OUTSIDE-SECRET-789" not in searched.content

        symlink_rows = [row for row in rows if row.event == EVENT_SYMLINK_REJECTED]
        assert symlink_rows, "symlink denials must be durably audited"
        assert all(row.status == "denied" for row in symlink_rows)

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows junction test")
    def test_windows_junction_escape_is_denied_and_skipped(self, workspace, tmp_path):
        root, outside = workspace
        junction = root / "junction"
        if not _make_junction(junction, outside):
            pytest.skip("host does not permit creating junctions")
        try:
            read = WorkspaceReadTool(allowed_dirs=[str(root)]).execute(
                path="junction/secret.txt"
            )
            listed = WorkspaceListTool(allowed_dirs=[str(root)]).execute(
                recursive=True
            )
            searched = WorkspaceSearchTool(allowed_dirs=[str(root)]).execute(
                query="OUTSIDE-SECRET"
            )
            analyzed = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute()
        finally:
            _remove_link(junction)

        assert read.success is False
        assert read.metadata["blocked"] is True
        assert read.metadata["denied_reason"] in {
            "symlink_not_allowed",
            "reparse_point",
            "symlink_escape",
        }
        assert "OUTSIDE-SECRET-789" not in read.content
        listed_paths = [entry["path"] for entry in listed.metadata["entries"]]
        assert "junction" not in listed_paths
        assert "junction/secret.txt" not in listed_paths
        assert searched.success is True
        assert searched.metadata["results"] == []
        assert analyzed.success is True
        # note.txt + sub + sub/inner.txt; junction contents never followed.
        assert analyzed.metadata["files_inspected"] == 2

    def test_hardlink_to_outside_is_denied_and_hidden(self, workspace, tmp_path):
        root, outside = workspace
        alias = root / "alias.txt"
        try:
            os.link(outside / "secret.txt", alias)
        except (OSError, NotImplementedError, AttributeError):
            pytest.skip("filesystem does not permit creating hard links")
        try:
            db_path = tmp_path / "audit.db"
            logger = AuditLogger(db_path=db_path)
            try:
                read = WorkspaceReadTool(
                    allowed_dirs=[str(root)], audit_logger=logger
                ).execute(path="alias.txt")
                rows = logger.query_workspace(limit=100)
            finally:
                logger.close()
            listed = WorkspaceListTool(allowed_dirs=[str(root)]).execute(
                recursive=True
            )
            searched = WorkspaceSearchTool(allowed_dirs=[str(root)]).execute(
                query="OUTSIDE-SECRET"
            )
        finally:
            try:
                alias.unlink()
            except OSError:
                pass

        assert read.success is False
        assert read.metadata["blocked"] is True
        assert read.metadata["denied_reason"] == "hardlink_not_allowed"
        assert "OUTSIDE-SECRET-789" not in read.content
        assert any(row.event == EVENT_HARDLINK_REJECTED for row in rows)
        listed_paths = [entry["path"] for entry in listed.metadata["entries"]]
        assert "alias.txt" not in listed_paths
        assert searched.success is True
        assert searched.metadata["results"] == []
        assert (outside / "secret.txt").read_bytes() == b"OUTSIDE-SECRET-789\n"

    def test_handle_bound_read_rejects_file_swapped_to_symlink(
        self, workspace, tmp_path
    ):
        root, outside = workspace
        target = root / "note.txt"
        original_copy = root / "note_original.txt"
        guard = WorkspaceGuard(allowed_dirs=[str(root)], load_ambient=False)
        resolved = guard.resolve("note.txt")
        assert resolved == target.resolve()

        original_copy.write_bytes(target.read_bytes())
        target.unlink()
        try:
            os.symlink(outside / "secret.txt", target)
        except (OSError, NotImplementedError):
            target.write_bytes(original_copy.read_bytes())
            pytest.skip("host does not permit creating symbolic links")
        try:
            with pytest.raises((AccessDenied, PermissionError, OSError)):
                guard.open_read(resolved)
            with pytest.raises((AccessDenied, PermissionError, OSError)):
                guard.read_binary_bounded(resolved, max_bytes=1024)
            # The regular file still reads correctly when it is not replaced.
            other = guard.resolve("sub/inner.txt")
            data, truncated, _actual, size = guard.read_binary_bounded(
                other, max_bytes=1024
            )
            assert data == b"INNER-CONTENT-456\n"
            assert truncated is False
            assert size == len(data)
        finally:
            _remove_link(target)
            target.write_bytes(original_copy.read_bytes())

    def test_handle_bound_read_rejects_parent_directory_swapped_to_symlink(
        self, workspace
    ):
        root, outside = workspace
        swap = root / "swap"
        swap.mkdir()
        (swap / "inner.txt").write_bytes(b"SWAP-INNER\n")
        guard = WorkspaceGuard(allowed_dirs=[str(root)], load_ambient=False)
        resolved = guard.resolve("swap/inner.txt")
        swap_old = root / "swap_old"
        swap.rename(swap_old)
        try:
            os.symlink(outside, swap, target_is_directory=True)
        except (OSError, NotImplementedError):
            swap_old.rename(swap)
            pytest.skip("host does not permit creating symbolic links")
        try:
            with pytest.raises((AccessDenied, PermissionError, OSError)):
                guard.open_read(resolved)
            with pytest.raises((AccessDenied, PermissionError, OSError)):
                guard.read_binary_bounded(resolved, max_bytes=1024)
        finally:
            _remove_link(swap)
            swap_old.rename(swap)

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlink open")
    def test_posix_direct_open_of_symlink_refused_by_handle(self, workspace):
        root, outside = workspace
        link = root / "link.txt"
        try:
            os.symlink(outside / "secret.txt", link)
        except OSError:
            pytest.skip("host does not permit creating symbolic links")
        guard = WorkspaceGuard(allowed_dirs=[str(root)], load_ambient=False)
        try:
            with pytest.raises(AccessDenied):
                guard.resolve("link.txt")
            with pytest.raises((AccessDenied, PermissionError, OSError)):
                guard.open_read(link)
        finally:
            _remove_link(link)
