"""Safety hardening tests for contained file writes (OJ-P6-M02).

All tests use isolated temporary directories and fixture configs only.  No
developer configuration, real user file or live desktop is touched.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from openjarvis.computer.files import SafeFileError, SafeFileService
from openjarvis.computer.models import (
    ActionStatus,
    ComputerStateError,
    PlanStatus,
)
from openjarvis.tools._paths import validate_allowed_dirs
from openjarvis.tools.file_write import FileWriteTool
from tests.computer._helpers import desktop_config, make_engine
from tests.tools.desktop_fixtures import FixtureDesktopBackend


def _service(root: Path) -> SafeFileService:
    config = SimpleNamespace(security=SimpleNamespace(allowed_dirs=[str(root)]))
    return SafeFileService(config)


def _make_directory_link(link: Path, target: Path) -> bool:
    """Create a symlink or, on Windows, a junction; return success."""
    if sys.platform == "win32":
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
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        return False
    return True


def test_traversal_and_outside_writes_are_blocked(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "escape.txt"
    service = _service(workspace)

    for bad_path in ("../escape.txt", str(outside)):
        with pytest.raises(SafeFileError) as excinfo:
            service.write(path=bad_path, content="must not be written")
        assert excinfo.value.code == "permission_denied"

    tool = FileWriteTool(allowed_dirs=[str(workspace)])
    for bad_path in ("../escape.txt", str(outside)):
        result = tool.execute(path=bad_path, content="must not be written")
        assert result.success is False
    assert not outside.exists()


def test_workspace_write_success_and_read_back_isolated(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    service = _service(workspace)

    wrote = service.write(path="notes.txt", content="hello workspace\n")
    assert wrote["success"] is True
    assert wrote["executed"] is True
    assert wrote["created"] is True
    assert service.verify_write(wrote, content="hello workspace\n", mode="write")
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "hello workspace\n"

    appended = service.write(path="notes.txt", content="tail\n", mode="append")
    assert appended["created"] is False
    assert service.verify_write(appended, content="tail\n", mode="append")
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == (
        "hello workspace\ntail\n"
    )
    assert sorted(p.name for p in workspace.iterdir()) == ["notes.txt"]

    tool = FileWriteTool(allowed_dirs=[str(workspace)])
    result = tool.execute(path=str(workspace / "tool.txt"), content="tool data")
    assert result.success is True
    assert (workspace / "tool.txt").read_text(encoding="utf-8") == "tool data"
    assert sorted(p.name for p in workspace.iterdir()) == ["notes.txt", "tool.txt"]


def test_symlink_target_is_blocked_and_never_replaced(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    real = workspace / "real.txt"
    real.write_text("original", encoding="utf-8")
    alias = workspace / "alias.txt"
    try:
        alias.symlink_to(real)
    except OSError:
        pytest.skip("filesystem does not permit creating symlinks")

    tool = FileWriteTool(allowed_dirs=[str(workspace)])
    result = tool.execute(path=str(alias), content="evil")
    assert result.success is False
    assert "denied" in result.content.lower()
    assert real.read_text(encoding="utf-8") == "original"

    with pytest.raises(SafeFileError) as excinfo:
        _service(workspace).write(path="alias.txt", content="evil")
    assert excinfo.value.code == "permission_denied"
    assert real.read_text(encoding="utf-8") == "original"
    assert alias.is_symlink()


def test_directory_link_escape_is_blocked(tmp_path):
    workspace = tmp_path / "workspace"
    outside_dir = tmp_path / "outside"
    workspace.mkdir()
    outside_dir.mkdir()
    link = workspace / "linked"
    if not _make_directory_link(link, outside_dir):
        pytest.skip("filesystem does not permit creating directory links")
    outside_file = outside_dir / "escape.txt"
    try:
        with pytest.raises(SafeFileError) as excinfo:
            _service(workspace).write(
                path="linked/escape.txt", content="must not be written"
            )
        assert excinfo.value.code == "permission_denied"

        tool = FileWriteTool(allowed_dirs=[str(workspace)])
        result = tool.execute(
            path=str(workspace / "linked" / "escape.txt"),
            content="must not be written",
        )
        assert result.success is False
        assert not outside_file.exists()
    finally:
        if link.exists() or link.is_symlink():
            try:
                if link.is_dir() and not link.is_symlink():
                    os.rmdir(link)
                else:
                    os.unlink(link)
            except OSError:
                pass


@pytest.mark.skipif(
    os.name != "nt", reason="NTFS alternate data streams are Windows-only"
)
def test_windows_ntfs_alternate_data_stream_is_blocked(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    base = workspace / "base.txt"
    base.write_text("visible", encoding="utf-8")
    service = _service(workspace)

    with pytest.raises(SafeFileError) as excinfo:
        service.write(path="base.txt:hidden", content="hidden stream")
    assert excinfo.value.code == "permission_denied"

    with pytest.raises(SafeFileError) as excinfo:
        service.read(path="base.txt:hidden")
    assert excinfo.value.code == "permission_denied"

    tool = FileWriteTool(allowed_dirs=[str(workspace)])
    result = tool.execute(path=str(base) + ":hidden2", content="hidden stream")
    assert result.success is False
    assert base.read_text(encoding="utf-8") == "visible"


def test_validate_allowed_dirs_rejects_nul_and_blank_bytes(tmp_path):
    with pytest.raises(ValueError):
        validate_allowed_dirs(["bad\x00dir"])
    with pytest.raises(ValueError):
        validate_allowed_dirs([""])
    assert validate_allowed_dirs([str(tmp_path)]) == [str(tmp_path)]


def test_file_write_tool_preserves_original_on_write_error(tmp_path, monkeypatch):
    import openjarvis.tools._safe_file_write as safe_file_write

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "keep.txt"
    target.write_text("original", encoding="utf-8")

    def fail_fsync(_fd: int) -> None:
        raise OSError("simulated disk full")

    monkeypatch.setattr(safe_file_write.os, "fsync", fail_fsync)
    tool = FileWriteTool(allowed_dirs=[str(workspace)])
    result = tool.execute(path=str(target), content="replacement")

    assert result.success is False
    assert "write error" in result.content.lower()
    assert target.read_text(encoding="utf-8") == "original"
    assert sorted(p.name for p in workspace.iterdir()) == ["keep.txt"]


def test_file_write_tool_preserves_original_on_replace_error(tmp_path, monkeypatch):
    import openjarvis.tools._safe_file_write as safe_file_write

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "keep.txt"
    target.write_text("original", encoding="utf-8")

    def fail_replace(_src, _dst) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(safe_file_write.os, "replace", fail_replace)
    tool = FileWriteTool(allowed_dirs=[str(workspace)])
    result = tool.execute(path=str(target), content="replacement")

    assert result.success is False
    assert target.read_text(encoding="utf-8") == "original"
    assert sorted(p.name for p in workspace.iterdir()) == ["keep.txt"]


def test_safe_file_service_preserves_original_on_write_error(
    tmp_path, monkeypatch
):
    import openjarvis.tools._safe_file_write as safe_file_write

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "keep.txt"
    target.write_text("original", encoding="utf-8")

    def fail_fsync(_fd: int) -> None:
        raise OSError("simulated disk full")

    monkeypatch.setattr(safe_file_write.os, "fsync", fail_fsync)
    with pytest.raises(SafeFileError) as excinfo:
        _service(workspace).write(path="keep.txt", content="replacement")

    assert excinfo.value.code == "failed"
    assert target.read_text(encoding="utf-8") == "original"
    assert sorted(p.name for p in workspace.iterdir()) == ["keep.txt"]


def test_safe_file_service_preserves_original_on_replace_error(
    tmp_path, monkeypatch
):
    import openjarvis.tools._safe_file_write as safe_file_write

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "keep.txt"
    target.write_text("original", encoding="utf-8")

    def fail_replace(_src, _dst) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(safe_file_write.os, "replace", fail_replace)
    with pytest.raises(SafeFileError) as excinfo:
        _service(workspace).write(path="keep.txt", content="replacement")

    assert excinfo.value.code == "failed"
    assert target.read_text(encoding="utf-8") == "original"
    assert sorted(p.name for p in workspace.iterdir()) == ["keep.txt"]


def test_file_write_requires_approval_bound_to_plan_hash(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = desktop_config(allowed_dirs=[workspace])
    engine, backend, _ = make_engine(
        tmp_path, backend=FixtureDesktopBackend(), config=config
    )
    plan = engine.plan(
        'write file "approved.txt" with "approved content"',
        plan_id="p6_write",
    )
    assert plan.status == PlanStatus.AWAITING_APPROVAL.value

    with pytest.raises(ComputerStateError):
        engine.run("p6_write")
    assert not (workspace / "approved.txt").exists()

    engine.approve("p6_write", approver="tester", reason="reviewed write")
    stored = engine.store.get_plan("p6_write")
    assert stored is not None and isinstance(stored.approval, dict)
    tampered = dict(stored.approval)
    tampered["plan_hash"] = "0" * len(str(tampered.get("plan_hash") or "0" * 64))
    stored.approval = tampered
    engine.store.save_plan(stored)

    with pytest.raises(ComputerStateError):
        engine.run("p6_write")
    assert not (workspace / "approved.txt").exists()
    after_tamper = engine.store.get_plan("p6_write")
    assert after_tamper is not None
    assert after_tamper.status == PlanStatus.AWAITING_APPROVAL.value

    engine.approve("p6_write", approver="tester", reason="fresh bound approval")
    receipt = engine.run("p6_write")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.VERIFIED.value
    assert action.verification["evidence"]["content_read_back_matched"] is True
    assert (workspace / "approved.txt").read_text(encoding="utf-8") == (
        "approved content"
    )
    assert sorted(p.name for p in workspace.iterdir()) == ["approved.txt"]
    assert backend.actions == []


def test_file_write_failed_read_back_reports_not_verified(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = desktop_config(allowed_dirs=[workspace])
    engine, _, _ = make_engine(
        tmp_path, backend=FixtureDesktopBackend(), config=config
    )
    engine.plan('write file "notes.txt" with "hello"', plan_id="p6_readback")
    engine.approve("p6_readback", approver="tester", reason="reviewed")
    engine._files.verify_write = lambda *args, **kwargs: False  # type: ignore[method-assign]
    receipt = engine.run("p6_readback")

    assert receipt.status == PlanStatus.UNVERIFIED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.UNVERIFIED.value
    assert action.verification["evidence"]["content_read_back_matched"] is False
    assert action.postconditions
    assert all(
        condition["status"] == "not_verified"
        for condition in action.postconditions
    )
