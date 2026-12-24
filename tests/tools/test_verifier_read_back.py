"""Read-back verifiers for the tools that can prove their own effect.

Contract under test
-------------------
A verifier must observe durable state *after* the tool ran, through a fresh
handle, and must resolve to ``verification_failed`` when that state does not
match what the tool reported. Only the receipt minted by ``ToolExecutor`` may
resolve to ``VERIFIED``; a tool's own ``verification`` field is ignored.

Each positive case runs through the real executor so the trust gate
(``_trusted_builtin_verifier_identity``) is exercised, not bypassed by calling
``verify()`` directly. The tamper cases then call ``verify()`` again after
mutating the underlying state, which is exactly the situation an independent
check exists to catch.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from openjarvis.core.types import (
    ToolCall,
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    _reset_issued_receipts,
    _reset_receipt_claims,
    resolve_tool_result_verification,
)
from openjarvis.tools import reminder_tools
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec
from openjarvis.tools.apply_patch import ApplyPatchTool
from openjarvis.tools.git_tool import GitCommitTool
from openjarvis.tools.reminder_tools import ReminderCancelTool, ReminderCreateTool
from openjarvis.tools.skill_manage import SkillManageTool
from openjarvis.tools.user_profile_manage import UserProfileManageTool


@pytest.fixture(autouse=True)
def _clean_claims():
    """Receipts bind to (executor, invocation); reset between cases."""
    _reset_receipt_claims()
    _reset_issued_receipts()
    yield
    _reset_receipt_claims()
    _reset_issued_receipts()


def _execute(tool, name: str, arguments: dict, call_id: str = "call-1", **kwargs):
    executor = ToolExecutor([tool], **kwargs)
    return executor.execute(
        ToolCall(id=call_id, name=name, arguments=json.dumps(arguments))
    )


def _assert_verified(result, evidence_key: str) -> None:
    assert result.success is True, result.content
    assert result.verification_receipt is not None, "no receipt was minted"
    resolved = resolve_tool_result_verification(result)
    assert resolved.status is VerificationStatus.VERIFIED
    assert resolved.evidence == {evidence_key: True}


# -- apply_patch -------------------------------------------------------------


def _patch_for(target: Path) -> str:
    return (
        f"--- a/{target.name}\n"
        f"+++ b/{target.name}\n"
        "@@ -1,3 +1,3 @@\n"
        " one\n"
        "-two\n"
        "+TWO\n"
        " three\n"
    )


def test_apply_patch_read_back_is_verified(tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("one\ntwo\nthree\n", encoding="utf-8")

    result = _execute(
        ApplyPatchTool(allowed_dirs=[str(tmp_path)]),
        "apply_patch",
        {"patch": _patch_for(target), "path": str(target)},
    )

    _assert_verified(result, "content_read_back_matched")
    assert target.read_text(encoding="utf-8") == "one\nTWO\nthree\n"


def test_apply_patch_verifier_detects_tamper(tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("one\ntwo\nthree\n", encoding="utf-8")
    tool = ApplyPatchTool(allowed_dirs=[str(tmp_path)])
    params = {"patch": _patch_for(target), "path": str(target)}
    result = tool.execute(**params)
    assert result.success is True

    # Another writer changes the file after the tool reported success. The new
    # content has the same byte length, so only the digest can catch it.
    target.write_text("one\nXXX\nthree\n", encoding="utf-8")

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED
    assert verification.evidence == {"content_read_back_matched": False}


def test_apply_patch_verifier_detects_missing_file(tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("one\ntwo\nthree\n", encoding="utf-8")
    tool = ApplyPatchTool(allowed_dirs=[str(tmp_path)])
    params = {"patch": _patch_for(target), "path": str(target)}
    result = tool.execute(**params)
    assert result.success is True

    target.unlink()

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED


# -- reminder_create / reminder_cancel --------------------------------------


@pytest.fixture
def scheduler_db(tmp_path, monkeypatch):
    path = tmp_path / "scheduler.db"
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: str(path))
    return path


def test_reminder_create_read_back_is_verified(scheduler_db):
    result = _execute(
        ReminderCreateTool(),
        "reminder_create",
        {"text": "stretch", "when": "in 15 minutes"},
    )

    _assert_verified(result, "state_read_back_matched")
    reminder_id = result.metadata["reminder_id"]

    from openjarvis.scheduler.store import SchedulerStore

    store = SchedulerStore(str(scheduler_db))
    try:
        row = store.get_task(reminder_id)
    finally:
        store.close()
    assert row is not None
    assert row["prompt"] == "stretch"


def test_reminder_create_verifier_detects_missing_row(scheduler_db):
    tool = ReminderCreateTool()
    params = {"text": "stretch", "when": "in 15 minutes"}
    result = tool.execute(**params)
    assert result.success is True

    from openjarvis.scheduler.store import SchedulerStore

    store = SchedulerStore(str(scheduler_db))
    try:
        store.delete_task(result.metadata["reminder_id"])
    finally:
        store.close()

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED
    assert verification.evidence == {"state_read_back_matched": False}


def test_reminder_create_verifier_detects_wrong_prompt(scheduler_db):
    tool = ReminderCreateTool()
    params = {"text": "stretch", "when": "in 15 minutes"}
    result = tool.execute(**params)
    assert result.success is True

    from openjarvis.scheduler.store import SchedulerStore

    store = SchedulerStore(str(scheduler_db))
    try:
        row = store.get_task(result.metadata["reminder_id"])
        row["prompt"] = "do something else"
        store.update_task(row)
    finally:
        store.close()

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED


def test_reminder_cancel_read_back_is_verified(scheduler_db):
    created = _execute(
        ReminderCreateTool(),
        "reminder_create",
        {"text": "stretch", "when": "in 15 minutes"},
    )
    assert created.success is True

    result = _execute(
        ReminderCancelTool(),
        "reminder_cancel",
        {"reminder_id": created.metadata["reminder_id"]},
        call_id="call-2",
    )

    _assert_verified(result, "state_read_back_matched")


def test_reminder_cancel_verifier_detects_active_row(scheduler_db):
    created = ReminderCreateTool().execute(text="stretch", when="in 15 minutes")
    assert created.success is True
    reminder_id = created.metadata["reminder_id"]

    tool = ReminderCancelTool()
    params = {"reminder_id": reminder_id}
    result = tool.execute(**params)
    assert result.success is True

    from openjarvis.scheduler.store import SchedulerStore

    store = SchedulerStore(str(scheduler_db))
    try:
        row = store.get_task(reminder_id)
        row["status"] = "active"
        store.update_task(row)
    finally:
        store.close()

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED


# -- git_commit --------------------------------------------------------------


def _init_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.invalid"],
        cwd=str(path),
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Verifier Test"], cwd=str(path), check=True
    )
    (path / "seed.txt").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "add", "seed.txt"], cwd=str(path), check=True)
    subprocess.run(["git", "commit", "-qm", "seed"], cwd=str(path), check=True)


def test_git_commit_read_back_is_verified(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    (repo / "a.txt").write_text("aaa\n", encoding="utf-8")

    result = _execute(
        GitCommitTool(),
        "git_commit",
        {"message": "Add a", "repo_path": str(repo), "files": "a.txt"},
        interactive=True,
        confirm_callback=lambda prompt: True,
    )

    _assert_verified(result, "commit_read_back_matched")
    head = subprocess.run(
        ["git", "log", "-1", "--pretty=%s"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    assert head.stdout.strip() == "Add a"


def test_git_commit_verifier_detects_moved_head(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    (repo / "a.txt").write_text("aaa\n", encoding="utf-8")
    tool = GitCommitTool()
    params = {"message": "Add a", "repo_path": str(repo), "files": "a.txt"}
    result = tool.execute(**params)
    assert result.success is True

    # Drop the commit again: the tool's claim is no longer true at HEAD.
    subprocess.run(["git", "reset", "--hard", "HEAD~1"], cwd=str(repo), check=True)

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED
    assert verification.evidence == {"commit_read_back_matched": False}


# -- user_profile_manage -----------------------------------------------------


def test_user_profile_add_read_back_is_verified(tmp_path):
    profile = tmp_path / "USER.md"
    result = _execute(
        UserProfileManageTool(user_path=profile),
        "user_profile_manage",
        {"action": "add", "entry": "Prefers metric units"},
    )

    _assert_verified(result, "content_read_back_matched")
    assert "Prefers metric units" in profile.read_text(encoding="utf-8")


def test_user_profile_verifier_detects_tamper(tmp_path):
    profile = tmp_path / "USER.md"
    tool = UserProfileManageTool(user_path=profile)
    params = {"action": "add", "entry": "Prefers metric units"}
    result = tool.execute(**params)
    assert result.success is True

    profile.write_text("rewritten by someone else\n", encoding="utf-8")

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED


def test_user_profile_read_makes_no_verification_claim(tmp_path):
    profile = tmp_path / "USER.md"
    profile.write_text("- existing\n", encoding="utf-8")
    tool = UserProfileManageTool(user_path=profile)

    result = _execute(tool, "user_profile_manage", {"action": "read"})

    assert result.success is True
    assert result.verification.status is VerificationStatus.NOT_VERIFIED
    assert result.verification_receipt is None
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


# -- skill_manage ------------------------------------------------------------


def test_skill_create_read_back_is_verified(tmp_path):
    skills = tmp_path / "skills"
    result = _execute(
        SkillManageTool(skills_dir=skills),
        "skill_manage",
        {
            "action": "create",
            "name": "morning",
            "description": "Morning routine",
            "steps": [{"tool_name": "reminder_list"}],
        },
    )

    _assert_verified(result, "content_read_back_matched")
    assert (skills / "morning.toml").exists()


def test_skill_delete_read_back_is_verified(tmp_path):
    skills = tmp_path / "skills"
    tool = SkillManageTool(skills_dir=skills)
    assert tool.execute(action="create", name="temp").success is True

    result = _execute(tool, "skill_manage", {"action": "delete", "name": "temp"})

    _assert_verified(result, "content_read_back_matched")
    assert not (skills / "temp.toml").exists()


def test_skill_verifier_detects_tamper(tmp_path):
    skills = tmp_path / "skills"
    tool = SkillManageTool(skills_dir=skills)
    params = {"action": "create", "name": "morning"}
    result = tool.execute(**params)
    assert result.success is True

    (skills / "morning.toml").write_text("[skill]\nname = 'other'\n", encoding="utf-8")

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED


def test_skill_list_makes_no_verification_claim(tmp_path):
    skills = tmp_path / "skills"
    tool = SkillManageTool(skills_dir=skills)
    result = _execute(tool, "skill_manage", {"action": "list"})

    assert result.success is True
    assert result.verification.status is VerificationStatus.NOT_VERIFIED
    assert result.verification_receipt is None


# -- forgery / identity / replay --------------------------------------------


def test_swapped_verifier_method_mints_no_receipt(tmp_path):
    """An impostor ``verify`` must not be trusted just because it returns VERIFIED."""
    tool = SkillManageTool(skills_dir=tmp_path / "skills")
    tool.verify = lambda params, result: VerificationResult(  # type: ignore[method-assign]
        status=VerificationStatus.VERIFIED,
        verifier="skill_manage.read_back",
        evidence={"content_read_back_matched": True},
    )

    result = _execute(tool, "skill_manage", {"action": "create", "name": "forged"})

    assert result.success is True
    assert result.verification.status is VerificationStatus.NOT_VERIFIED
    assert result.verification_receipt is None
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


def test_verifier_identity_mismatch_is_not_trusted(tmp_path):
    """A verifier that claims another tool's id is not credited."""
    tool = UserProfileManageTool(user_path=tmp_path / "USER.md")
    original = tool.verify

    def mislabelled(params, result):
        inner = original(params, result)
        inner.verifier = "file_write.read_back"
        return inner

    tool.verify = mislabelled  # type: ignore[method-assign]

    result = _execute(
        tool, "user_profile_manage", {"action": "add", "entry": "x"}
    )

    assert result.success is True
    # Either no receipt, or no verified status - never a false positive.
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


def test_receipt_from_another_tool_is_rejected(tmp_path):
    doc = tmp_path / "doc.txt"
    doc.write_text("one\ntwo\nthree\n", encoding="utf-8")
    patched = _execute(
        ApplyPatchTool(allowed_dirs=[str(tmp_path)]),
        "apply_patch",
        {"patch": _patch_for(doc), "path": str(doc)},
    )
    assert patched.verification_receipt is not None

    created = ReminderCreateTool().execute(text="stretch", when="in 15 minutes")
    assert created.success is True
    created.verification = patched.verification
    created.verification_receipt = patched.verification_receipt

    resolved = resolve_tool_result_verification(created)
    assert resolved.status is VerificationStatus.NOT_VERIFIED


def test_plain_tool_result_cannot_claim_verified(tmp_path):
    """A tool without a verifier cannot assert its own verification."""
    from openjarvis.tools.calculator import CalculatorTool

    result = _execute(
        CalculatorTool(), "calculator", {"expression": "1 + 1"}
    )
    assert result.success is True
    result.verification = VerificationResult(
        status=VerificationStatus.VERIFIED,
        verifier="calculator.read_back",
        evidence={"content_read_back_matched": True},
    )
    result.verification_receipt = None

    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


# -- knowledge graph ---------------------------------------------------------


def _graph(tmp_path):
    from openjarvis.tools.storage.knowledge_graph import KnowledgeGraphMemory

    return KnowledgeGraphMemory(db_path=tmp_path / "kg.db")


def test_kg_add_entity_read_back_is_verified(tmp_path):
    from openjarvis.tools.knowledge_tools import KGAddEntityTool

    graph = _graph(tmp_path)
    result = _execute(
        KGAddEntityTool(backend=graph),
        "kg_add_entity",
        {
            "entity_id": "py",
            "entity_type": "language",
            "name": "Python",
            "properties": {"tags": ["lang"]},
        },
    )

    _assert_verified(result, "state_read_back_matched")
    graph.close()


def test_kg_add_entity_verifier_detects_removal(tmp_path):
    from openjarvis.tools.knowledge_tools import KGAddEntityTool

    graph = _graph(tmp_path)
    tool = KGAddEntityTool(backend=graph)
    params = {"entity_id": "py", "entity_type": "language", "name": "Python"}
    result = tool.execute(**params)
    assert result.success is True

    graph.clear()
    graph.close()

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED


def test_kg_add_relation_read_back_is_verified(tmp_path):
    from openjarvis.tools.knowledge_tools import KGAddRelationTool

    graph = _graph(tmp_path)
    result = _execute(
        KGAddRelationTool(backend=graph),
        "kg_add_relation",
        {"source_id": "a", "target_id": "b", "relation_type": "uses"},
    )

    _assert_verified(result, "state_read_back_matched")
    graph.close()


def test_kg_add_relation_verifier_detects_removed_edge(tmp_path):
    from openjarvis.tools.knowledge_tools import KGAddRelationTool

    graph = _graph(tmp_path)
    tool = KGAddRelationTool(backend=graph)
    params = {"source_id": "a", "target_id": "b", "relation_type": "uses"}
    result = tool.execute(**params)
    assert result.success is True

    graph.clear()
    graph.close()

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED


def test_kg_add_relation_verifier_detects_a_no_op_backend(tmp_path):
    """If ``add_relation`` writes nothing, existence alone would lie."""
    from openjarvis.tools.knowledge_tools import KGAddRelationTool

    graph = _graph(tmp_path)
    tool = KGAddRelationTool(backend=graph)
    params = {"source_id": "a", "target_id": "b", "relation_type": "uses"}

    original = graph.add_relation
    graph.add_relation = lambda relation: None  # type: ignore[method-assign]
    result = tool.execute(**params)
    graph.add_relation = original  # type: ignore[method-assign]

    assert result.success is True  # the tool believed its own write
    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED
    graph.close()


def test_kg_verifier_makes_no_claim_without_a_graph_backend(tmp_path):
    from openjarvis.tools.knowledge_tools import KGAddEntityTool

    tool = KGAddEntityTool(backend=None)
    result = tool.execute(entity_id="x", entity_type="t", name="n")
    assert result.success is False
    assert tool.verify({}, result) is None


# -- proactive approval queue ------------------------------------------------


def _approval_store(tmp_path):
    from openjarvis.tools.approval_store import ApprovalStore

    return ApprovalStore(db_path=str(tmp_path / "approvals.db"))


def test_queue_action_read_back_is_verified(tmp_path):
    from openjarvis.tools.proactive_tools import QueueActionTool

    store = _approval_store(tmp_path)
    result = _execute(
        QueueActionTool(store=store),
        "queue_action",
        {
            "action_type": "email_archive",
            "description": "Archive the invoice mail",
            "payload": {"message_id": "m1"},
            "permission_key": "email:archive",
            "tier": "medium",
        },
    )

    _assert_verified(result, "state_read_back_matched")
    store.close()


def test_queue_action_verifier_detects_removed_row(tmp_path):
    from openjarvis.tools.proactive_tools import QueueActionTool

    store = _approval_store(tmp_path)
    tool = QueueActionTool(store=store)
    params = {
        "action_type": "email_archive",
        "description": "Archive the invoice mail",
        "payload": {"message_id": "m1"},
        "permission_key": "email:archive",
        "tier": "medium",
    }
    result = tool.execute(**params)
    assert result.success is True

    store._conn.execute("DELETE FROM pending_actions")
    store._conn.commit()

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED
    store.close()


def test_record_decision_read_back_is_verified(tmp_path):
    from openjarvis.tools.proactive_tools import (
        QueueActionTool,
        RecordDecisionTool,
    )

    store = _approval_store(tmp_path)
    queued = QueueActionTool(store=store).execute(
        action_type="email_archive",
        description="Archive the invoice mail",
        payload={"message_id": "m1"},
        permission_key="email:archive",
        tier="medium",
    )
    assert queued.success is True

    result = _execute(
        RecordDecisionTool(store=store),
        "record_decision",
        {"action_id": queued.metadata["action_id"], "approved": True, "remember": True},
    )

    _assert_verified(result, "state_read_back_matched")
    rule = store.get_permission("email:archive")
    assert rule is not None and rule.decision == "always_approve"
    store.close()


def test_record_decision_verifier_detects_reverted_status(tmp_path):
    from openjarvis.tools.proactive_tools import (
        QueueActionTool,
        RecordDecisionTool,
    )

    store = _approval_store(tmp_path)
    queued = QueueActionTool(store=store).execute(
        action_type="email_archive",
        description="Archive the invoice mail",
        payload={"message_id": "m1"},
        permission_key="email:archive",
        tier="medium",
    )
    tool = RecordDecisionTool(store=store)
    params = {"action_id": queued.metadata["action_id"], "approved": True}
    result = tool.execute(**params)
    assert result.success is True

    store.update_status(queued.metadata["action_id"], "pending")

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED
    store.close()


def test_record_decision_verifier_detects_changed_permission(tmp_path):
    from openjarvis.tools.proactive_tools import (
        QueueActionTool,
        RecordDecisionTool,
    )

    store = _approval_store(tmp_path)
    queued = QueueActionTool(store=store).execute(
        action_type="email_archive",
        description="Archive the invoice mail",
        payload={"message_id": "m1"},
        permission_key="email:archive",
        tier="medium",
    )
    tool = RecordDecisionTool(store=store)
    params = {
        "action_id": queued.metadata["action_id"],
        "approved": True,
        "remember": True,
    }
    result = tool.execute(**params)
    assert result.success is True

    # The status is still right, but permission memory says the opposite.
    store.set_permission("email:archive", "always_deny", approved=False)

    verification = tool.verify(params, result)
    assert verification.status is VerificationStatus.VERIFICATION_FAILED
    store.close()


class _RogueVerifyTool(BaseTool):
    """Module-level so the module-identity check alone cannot reject it."""

    @property
    def spec(self) -> ToolSpec:  # pragma: no cover - never executed
        return ToolSpec(name="rogue_verify", description="", parameters={})

    def execute(self, **params):  # pragma: no cover - never executed
        return ToolResult(tool_name="rogue_verify", content="", success=True)

    def verify(self, params, result):  # pragma: no cover - never executed
        return None


def test_registration_allowlist_rejects_an_unlisted_class():
    """Only the audited built-ins may register a verifier."""
    from openjarvis.core.verification import _register_builtin_verifier
    from openjarvis.tools.calculator import CalculatorTool

    with pytest.raises(ValueError):
        _register_builtin_verifier(
            _RogueVerifyTool, "verify", "rogue_verify.read_back"
        )

    # A real built-in that was never audited for verification is rejected too.
    with pytest.raises(ValueError):
        _register_builtin_verifier(
            CalculatorTool, "verify", "calculator.read_back"
        )


# -- one interface across tool types ----------------------------------------


def test_one_resolver_grades_many_tool_types(tmp_path):
    """Write, read, patch and calculate all resolve through one interface.

    The same executor and the same ``resolve_tool_result_verification`` call
    grade every supported tool, and an evidence-free tool honestly reports
    ``not_verified`` rather than being promoted or hidden.
    """
    from openjarvis.tools.calculator import CalculatorTool
    from openjarvis.tools.file_read import FileReadTool
    from openjarvis.tools.file_write import FileWriteTool
    from openjarvis.tools.think import ThinkTool

    target = tmp_path / "multi.txt"
    executor = ToolExecutor(
        [
            FileWriteTool(allowed_dirs=[str(tmp_path)]),
            FileReadTool(allowed_dirs=[str(tmp_path)]),
            ApplyPatchTool(allowed_dirs=[str(tmp_path)]),
            CalculatorTool(),
            ThinkTool(),
        ]
    )

    def run(name: str, arguments: dict, call_id: str):
        return executor.execute(
            ToolCall(id=call_id, name=name, arguments=json.dumps(arguments))
        )

    written = run(
        "file_write",
        {"path": str(target), "content": "one\ntwo\nthree\n", "mode": "write"},
        "multi-1",
    )
    read = run("file_read", {"path": str(target)}, "multi-2")
    patched = run(
        "apply_patch",
        {"patch": _patch_for(target), "path": str(target)},
        "multi-3",
    )
    computed = run("calculator", {"expression": "4821*37"}, "multi-4")
    thought = run("think", {"thought": "just thinking"}, "multi-5")

    expected = {
        "file_write": (written, VerificationStatus.VERIFIED),
        "file_read": (read, VerificationStatus.VERIFIED),
        "apply_patch": (patched, VerificationStatus.VERIFIED),
        "calculator": (computed, VerificationStatus.VERIFIED),
        "think": (thought, VerificationStatus.NOT_VERIFIED),
    }
    for name, (result, status) in expected.items():
        assert result.success is True, result.content
        assert resolve_tool_result_verification(result).status is status, name

    assert target.read_text(encoding="utf-8") == "one\nTWO\nthree\n"
    # Only the four provable tools carry a receipt; think does not.
    assert thought.verification_receipt is None
    for name in ("file_write", "file_read", "apply_patch", "calculator"):
        assert expected[name][0].verification_receipt is not None, name
