"""Everyday-use acceptance test.

This is the "does a normal day work end to end" gate. It drives the same
``ToolExecutor`` the assistant uses through a realistic sequence of tasks and
checks the contract a user actually cares about:

* every user-visible write (remember a preference, set a reminder, save and edit
  a note, record a decision, add knowledge) resolves to ``VERIFIED``;
* a read-only or self-reported action never claims ``VERIFIED``;
* a write that did not survive (or was changed afterwards) resolves to
  ``VERIFICATION_FAILED``;
* each receipt is bound to the tool that produced it, so one tool's success
  cannot be replayed as another's.

Everything runs against temporary stores, with no network and no live state.
The voice loop is the one part that needs a person; it is covered by the manual
checklist in ``docs/`` rather than faked here.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from openjarvis.core.types import ToolCall, VerificationStatus
from openjarvis.core.verification import (
    _reset_issued_receipts,
    _reset_receipt_claims,
    resolve_tool_result_verification,
)
from openjarvis.tools import reminder_tools
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.approval_store import ApprovalStore
from openjarvis.tools.knowledge_tools import KGAddEntityTool, KGAddRelationTool
from openjarvis.tools.proactive_tools import QueueActionTool, RecordDecisionTool


@pytest.fixture(autouse=True)
def _clean_receipts():
    _reset_receipt_claims()
    _reset_issued_receipts()
    yield
    _reset_receipt_claims()
    _reset_issued_receipts()


def _execute(tools, name, arguments, *, interactive=False, confirm=None, call_id="c1"):
    executor = ToolExecutor(
        tools,
        interactive=interactive,
        confirm_callback=confirm,
    )
    return executor.execute(
        ToolCall(id=call_id, name=name, arguments=json.dumps(arguments))
    )


def _status(result):
    return resolve_tool_result_verification(result).status


def test_a_normal_day_of_tasks_is_every_verified():
    """Walk a realistic set of tasks and assert the verification contract."""

    import tempfile

    base = Path(tempfile.mkdtemp(prefix="jarvis-day-"))

    # -- 1. Remember a preference -------------------------------------------
    from openjarvis.tools.user_profile_manage import UserProfileManageTool

    profile = base / "USER.md"
    remember = _execute(
        [UserProfileManageTool(user_path=profile)],
        "user_profile_manage",
        {"action": "add", "entry": "Prefers short answers before 9am"},
    )
    assert remember.success is True
    assert _status(remember) is VerificationStatus.VERIFIED
    assert "Prefers short answers" in profile.read_text(encoding="utf-8")

    # -- 2. Save a note, then edit it ---------------------------------------
    from openjarvis.tools.apply_patch import ApplyPatchTool
    from openjarvis.tools.file_write import FileWriteTool

    note = base / "groceries.txt"
    saved = _execute(
        [FileWriteTool(allowed_dirs=[str(base)])],
        "file_write",
        {"path": str(note), "content": "milk\neggs\nbread\n"},
    )
    assert saved.success is True
    assert _status(saved) is VerificationStatus.VERIFIED

    patched = _execute(
        [ApplyPatchTool(allowed_dirs=[str(base)])],
        "apply_patch",
        {
            "path": str(note),
            "patch": (
                f"--- a/{note.name}\n+++ b/{note.name}\n"
                "@@ -1,3 +1,3 @@\n milk\n-eggs\n+eggs (free range)\n bread\n"
            ),
        },
        call_id="c2",
    )
    assert patched.success is True
    assert _status(patched) is VerificationStatus.VERIFIED
    assert "eggs (free range)" in note.read_text(encoding="utf-8")

    # -- 3. Set a reminder ---------------------------------------------------
    from openjarvis.tools.reminder_tools import ReminderCreateTool

    reminder_db = base / "scheduler.db"
    original_path = reminder_tools._scheduler_db_path
    reminder_tools._scheduler_db_path = lambda: str(reminder_db)
    try:
        reminder = _execute(
            [ReminderCreateTool()],
            "reminder_create",
            {"text": "Call the dentist", "when": "in 15 minutes"},
            call_id="c3",
        )
    finally:
        reminder_tools._scheduler_db_path = original_path
    assert reminder.success is True
    assert _status(reminder) is VerificationStatus.VERIFIED

    # -- 4. Queue an action and record the decision -------------------------
    store = ApprovalStore(db_path=str(base / "approvals.db"))
    try:
        queued = _execute(
            [QueueActionTool(store=store)],
            "queue_action",
            {
                "action_type": "email_archive",
                "description": "Archive the newsletter",
                "payload": {"id": "m-1"},
                "permission_key": "email:archive",
                "tier": "medium",
            },
            call_id="c4",
        )
        assert queued.success is True
        assert _status(queued) is VerificationStatus.VERIFIED

        decided = _execute(
            [RecordDecisionTool(store=store)],
            "record_decision",
            {"action_id": queued.metadata["action_id"], "approved": True},
            call_id="c5",
        )
        assert decided.success is True
        assert _status(decided) is VerificationStatus.VERIFIED
    finally:
        store.close()

    # -- 5. Add knowledge ----------------------------------------------------
    from openjarvis.tools.storage.knowledge_graph import KnowledgeGraphMemory

    graph = KnowledgeGraphMemory(db_path=base / "kg.db")
    try:
        entity = _execute(
            [KGAddEntityTool(backend=graph)],
            "kg_add_entity",
            {"entity_id": "dentist", "entity_type": "place", "name": "Dentist"},
            call_id="c6",
        )
        assert entity.success is True
        assert _status(entity) is VerificationStatus.VERIFIED

        edge = _execute(
            [KGAddRelationTool(backend=graph)],
            "kg_add_relation",
            {
                "source_id": "dentist",
                "target_id": "calendar",
                "relation_type": "used_for",
            },
            call_id="c7",
        )
        assert edge.success is True
        assert _status(edge) is VerificationStatus.VERIFIED
    finally:
        graph.close()

    # -- 6. An honest non-claim ---------------------------------------------
    # ``calculator`` used to live here, because it had no verifier. It has one
    # now (the answer is re-derived and compared), so it is no longer an example
    # of an unverifiable tool. ``think`` echoes its input and has nothing to
    # check, so it remains the honest "success but not verified" case.
    from openjarvis.tools.think import ThinkTool

    scratch = _execute(
        [ThinkTool()], "think", {"thought": "12 times 8 is 96."}, call_id="c8"
    )
    assert scratch.success is True
    assert _status(scratch) is VerificationStatus.NOT_VERIFIED


def test_a_write_changed_after_the_fact_is_not_verified(tmp_path):
    """If the file is altered after the tool reports success, it must fail."""
    from openjarvis.tools.file_write import FileWriteTool

    target = tmp_path / "note.txt"
    tool = FileWriteTool(allowed_dirs=[str(tmp_path)])
    params = {"path": str(target), "content": "original"}
    result = tool.execute(**params)
    assert result.success is True

    # Re-checking the same write now observes different bytes on disk.
    target.write_text("tampered", encoding="utf-8")

    verification = tool._verify_with_context(params, result, None)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED
    assert verification.evidence == {"content_read_back_matched": False}


def test_one_tools_receipt_cannot_be_replayed_as_another(tmp_path):
    """A genuine write receipt attached to a different result is rejected."""
    from openjarvis.tools.file_write import FileWriteTool

    written = _execute(
        [FileWriteTool(allowed_dirs=[str(tmp_path)])],
        "file_write",
        {"path": str(tmp_path / "a.txt"), "content": "hello"},
    )
    assert _status(written) is VerificationStatus.VERIFIED

    from openjarvis.tools.calculator import CalculatorTool

    borrowed = _execute(
        [CalculatorTool()], "calculator", {"expression": "1 + 1"}, call_id="c2"
    )
    borrowed.verification = written.verification
    borrowed.verification_receipt = written.verification_receipt

    assert _status(borrowed) is VerificationStatus.NOT_VERIFIED


def test_a_git_commit_is_verified_when_allowed(tmp_path):
    """A real commit, confirmed through the executor, is provably verified."""
    from openjarvis.tools.git_tool import GitCommitTool

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(
        ["git", "config", "user.email", "a@b.invalid"], cwd=str(repo), check=True
    )
    subprocess.run(
        ["git", "config", "user.name", "Acceptance"], cwd=str(repo), check=True
    )
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "add", "seed.txt"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-qm", "seed"], cwd=str(repo), check=True)

    (repo / "today.txt").write_text("done\n", encoding="utf-8")
    result = _execute(
        [GitCommitTool()],
        "git_commit",
        {"message": "Record today", "repo_path": str(repo), "files": "today.txt"},
        interactive=True,
        confirm=lambda prompt: True,
    )

    assert result.success is True
    assert _status(result) is VerificationStatus.VERIFIED
    head = subprocess.run(
        ["git", "log", "-1", "--pretty=%s"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    assert head.stdout.strip() == "Record today"
