"""Isolated OJ-P6-M02 file/workspace safety probe (simulated fixture only).

Uses temporary directories under the approved temp root and the deterministic
FixtureDesktopBackend.  No developer config, real user file or live desktop is
touched.  Every emitted record is explicitly marked ``"simulated": true``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openjarvis.computer.files import SafeFileError, SafeFileService  # noqa: E402
from openjarvis.computer.models import (  # noqa: E402
    ActionStatus,
    ComputerStateError,
    PlanStatus,
)
from openjarvis.tools import _safe_file_write as safe_file_write  # noqa: E402
from openjarvis.tools.file_write import FileWriteTool  # noqa: E402

EVIDENCE = Path(__file__).resolve().parent


def _service(root: Path) -> SafeFileService:
    config = SimpleNamespace(security=SimpleNamespace(allowed_dirs=[str(root)]))
    return SafeFileService(config)


def _make_directory_link(link: Path, target: Path) -> bool:
    if os.name == "nt":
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


def main() -> int:
    temp_root = Path(
        tempfile.mkdtemp(prefix="p6m02-probe-", dir=r"C:\Users\i7\AppData\Local\Temp\opencode")
    )
    try:
        workspace = temp_root / "workspace"
        outside = temp_root / "outside"
        workspace.mkdir()
        outside.mkdir()
        service = _service(workspace)
        tool = FileWriteTool(allowed_dirs=[str(workspace)])
        records: list[dict[str, object]] = []

        # 1. Traversal outside the allowed root is blocked.
        outside_file = outside / "escape.txt"
        traversal_code = "not_blocked"
        try:
            service.write(path="../outside/escape.txt", content="nope")
        except SafeFileError as exc:
            traversal_code = exc.code
        tool_traversal = tool.execute(
            path=str(workspace / ".." / "outside" / "escape.txt"),
            content="nope",
        )
        records.append(
            {
                "case": "traversal_blocked",
                "service_code": traversal_code,
                "tool_success": bool(tool_traversal.success),
                "outside_file_exists": outside_file.exists(),
                "simulated": True,
            }
        )

        # 2. Directory link escape is blocked (junction on Windows, symlink on POSIX).
        link = workspace / "linked"
        link_outside = outside / "linked-escape.txt"
        if _make_directory_link(link, outside):
            link_code = "not_blocked"
            try:
                service.write(path="linked/linked-escape.txt", content="nope")
            except SafeFileError as exc:
                link_code = exc.code
            link_tool = tool.execute(
                path=str(link / "linked-escape.txt"), content="nope"
            )
            records.append(
                {
                    "case": "directory_link_escape_blocked",
                    "service_code": link_code,
                    "tool_success": bool(link_tool.success),
                    "outside_file_exists": link_outside.exists(),
                    "simulated": True,
                }
            )
            try:
                if link.is_dir() and not link.is_symlink():
                    os.rmdir(link)
                else:
                    os.unlink(link)
            except OSError:
                pass
        else:
            records.append(
                {
                    "case": "directory_link_escape_blocked",
                    "skipped": "filesystem refused directory link creation",
                    "simulated": True,
                }
            )

        # 3. NTFS alternate data stream path is blocked on Windows.
        if os.name == "nt":
            ads_code = "not_blocked"
            try:
                service.write(path="adsbase.txt:hidden", content="hidden")
            except SafeFileError as exc:
                ads_code = exc.code
            records.append(
                {
                    "case": "ntfs_ads_blocked",
                    "service_code": ads_code,
                    "simulated": True,
                }
            )
        else:
            records.append(
                {
                    "case": "ntfs_ads_blocked",
                    "skipped": "not Windows",
                    "simulated": True,
                }
            )

        # 4. Workspace-inside atomic write + read-back, original preserved on error.
        wrote = service.write(path="notes.txt", content="alpha\n")
        read_back_ok = service.verify_write(wrote, content="alpha\n", mode="write")
        appended = service.write(path="notes.txt", content="beta\n", mode="append")
        append_ok = service.verify_write(appended, content="beta\n", mode="append")
        original = (workspace / "notes.txt").read_text(encoding="utf-8")
        original_os_fsync = safe_file_write.os.fsync

        def fail_fsync(_fd: int) -> None:
            raise OSError("simulated disk full")

        safe_file_write.os.fsync = fail_fsync
        try:
            preserved = False
            try:
                service.write(path="notes.txt", content="corrupt")
            except SafeFileError:
                preserved = (
                    (workspace / "notes.txt").read_text(encoding="utf-8")
                    == original
                )
        finally:
            safe_file_write.os.fsync = original_os_fsync
        records.append(
            {
                "case": "workspace_write_success_read_back",
                "created": wrote["created"],
                "read_back_ok": read_back_ok,
                "append_read_back_ok": append_ok,
                "append_created": appended["created"],
                "content_length": len(original),
                "original_preserved_on_error": preserved,
                "temp_leftovers": sorted(
                    p.name
                    for p in workspace.iterdir()
                    if p.name not in {"notes.txt", "linked"}
                ),
                "simulated": True,
            }
        )

        # 5. Engine file_write approval bound to plan hash; pending JSON + receipt.
        from tests.computer._helpers import desktop_config, make_engine
        from tests.tools.desktop_fixtures import FixtureDesktopBackend

        config = desktop_config(allowed_dirs=[workspace])
        engine, backend, _ = make_engine(
            temp_root / "engine", backend=FixtureDesktopBackend(), config=config
        )
        plan = engine.plan(
            'write file "approved.txt" with "approved content"',
            plan_id="probe_p6_write",
        )
        blocked_without_approval = False
        try:
            engine.run("probe_p6_write")
        except ComputerStateError:
            blocked_without_approval = True
        pending = {
            "mission": "OJ-P6-M02",
            "simulated": True,
            "plan_id": plan.plan_id,
            "plan_hash": plan.plan_hash,
            "status": plan.status,
            "requires_approval": bool(plan.requires_approval),
            "approval": plan.approval,
            "run_without_approval_blocked": blocked_without_approval,
            "file_exists_before_approval": (workspace / "approved.txt").exists(),
        }
        (EVIDENCE / "approval_pending.json").write_text(
            json.dumps(pending, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        engine.approve("probe_p6_write", approver="probe", reason="reviewed")
        receipt = engine.run("probe_p6_write")
        action = receipt.actions[0]
        receipt_check = {
            "mission": "OJ-P6-M02",
            "simulated": True,
            "receipt_id": receipt.receipt_id,
            "receipt_status": receipt.status,
            "action_status": action.status,
            "action_verification": action.verification,
            "postconditions": action.postconditions,
            "file_content_matches": (
                (workspace / "approved.txt").read_text(encoding="utf-8")
                == "approved content"
            ),
            "content_absent_from_receipt": (
                "approved content" not in json.dumps(receipt.to_dict())
                and str(temp_root) not in json.dumps(receipt.to_dict())
            ),
            "desktop_backend_actions": len(backend.actions),
            "temp_leftovers": sorted(
                p.name
                for p in workspace.iterdir()
                if p.name not in {"notes.txt", "approved.txt"}
            ),
            "simulated": True,
        }
        (EVIDENCE / "receipt_check.json").write_text(
            json.dumps(receipt_check, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        records.append(
            {
                "case": "approval_plan_hash_receipt",
                "receipt_status": receipt.status,
                "action_status": action.status,
                "blocked_without_approval": blocked_without_approval,
                "file_content_matches": receipt_check["file_content_matches"],
                "simulated": True,
            }
        )

        ok = (
            traversal_code == "permission_denied"
            and not tool_traversal.success
            and not outside_file.exists()
            and read_back_ok
            and append_ok
            and preserved
            and blocked_without_approval
            and receipt.status == PlanStatus.VERIFIED.value
            and action.status == ActionStatus.VERIFIED.value
            and receipt_check["file_content_matches"]
            and receipt_check["content_absent_from_receipt"]
            and not receipt_check["temp_leftovers"]
            and all(
                record.get("skipped")
                or (
                    record.get("service_code") in (None, "permission_denied")
                    and record.get("tool_success") in (None, False)
                    and record.get("outside_file_exists") in (None, False)
                )
                for record in records
            )
        )
        for record in records:
            print(json.dumps(record, ensure_ascii=False))
        print(json.dumps({"probe": "BLOCKED_SUCCESS_PROBE_OK" if ok else "PROBE_FAILED", "simulated": True}))
        return 0 if ok else 1
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
