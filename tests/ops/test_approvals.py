"""Approval Center tests: real Mission 11 approvals, no auto approval/execution."""

from __future__ import annotations

import json
import sqlite3

import pytest

from openjarvis.tasks.service import TaskStateError

from tests.ops._helpers import plan_pending, remember


class TestApprovalCenter:
    def test_pending_shows_exact_action_arguments_task_risk_reason_evidence(self, env) -> None:
        remember(
            env,
            "Write alpha release notes for the release checklist",
            category="goal",
            project="alpha",
        )
        planned = plan_pending(
            env,
            "approval-1",
            project="alpha",
            target_name="release.txt",
            goal="Write alpha release notes for the release checklist",
        )
        data = env.center.approvals()
        assert data["counts"]["pending"] == 1
        assert data["auto_approve_enabled"] is False
        assert data["auto_execute_enabled"] is False
        item = data["pending"][0]
        target = env.allowed / "release.txt"
        assert item["approval_state"] == "pending"
        assert item["project"] == "alpha"
        assert item["task"]["task_id"] == "approval-1"
        assert item["task"]["goal"] == "Write alpha release notes for the release checklist"
        assert item["task"]["state"] == "APPROVAL_REQUIRED"
        assert item["proposed_action"].startswith("file_write:")
        assert item["action"]["action_id"] == "a1"
        assert item["action"]["tool"] == "file_write"
        assert item["action"]["arguments"] == {
            "path": str(target),
            "content": "draft body",
        }
        assert item["action"]["binding"] == planned["actions"][0]["binding"]
        assert item["action"]["target"]
        assert item["risk"]["level"] == "high"
        assert item["risk"]["requires_approval"] is True
        assert item["risk"]["reason"]
        assert item["reason_approval_required"]
        evidence_types = {entry["type"] for entry in item["evidence"]}
        assert {"task", "action_binding"} <= evidence_types
        assert "plan_context_ref" in evidence_types
        assert item["auto_approved"] is False
        assert item["auto_executed"] is False
        # Reading the Approval Center never mutates or runs anything.
        assert not target.exists()
        assert env.service.get_task("approval-1")["state"] == "APPROVAL_REQUIRED"
        assert env.service.get_task("approval-1")["receipts"] == []
        assert env.center.overview()["pending_approvals"]
        assert env.center.briefing()["pending_approvals"]
        assert env.service.get_task("approval-1")["state"] == "APPROVAL_REQUIRED"
        assert not target.exists()

    def test_approve_delegates_to_mission11_records_decision_but_never_executes(self, env) -> None:
        plan_pending(env, "approve-1", project="alpha", target_name="approved.txt")
        target = env.allowed / "approved.txt"
        result = env.center.approve(
            "approve-1", "a1", approver="tester", reason="explicit user approval"
        )
        assert result["decision"] == "approved"
        assert result["execution"] == "NOT_EXECUTED"
        assert result["auto_executed"] is False
        task = result["task"]
        assert task["state"] == "APPROVED"
        # Mission 11 approval authority recorded the exact action decision.
        action = next(a for a in task["actions"] if a["action_id"] == "a1")
        assert action["approval"]["status"] == "approved"
        assert action["approval"]["approval_id"].startswith("apr_")
        assert action["approval"]["approved_by"] == "tester"
        assert action["approval"]["reason"] == "explicit user approval"
        assert action["approval"]["binding"] == action["binding"]
        # Approval alone never executes the action.
        assert task["receipts"] == []
        assert not target.exists()
        after = env.center.approvals()
        assert after["counts"]["pending"] == 0
        assert after["counts"]["approved"] == 1
        approved_item = after["approved"][0]
        assert approved_item["approval_state"] == "approved"
        assert approved_item["approved_by"] == "tester"
        assert approved_item["decision_reason"] == "explicit user approval"
        assert approved_item["auto_executed"] is False
        # Only an explicit Mission 11 run executes.
        done = env.service.run_task("approve-1")
        assert done["state"] == "COMPLETED"
        assert target.read_text(encoding="utf-8") == "draft body"

    def test_reject_delegates_and_nothing_executes(self, env) -> None:
        plan_pending(env, "reject-1", project="alpha", target_name="rejected.txt")
        target = env.allowed / "rejected.txt"
        result = env.center.reject(
            "reject-1", "a1", approver="tester", reason="not wanted"
        )
        assert result["decision"] == "rejected"
        assert result["execution"] == "NOT_EXECUTED"
        assert result["auto_executed"] is False
        task = result["task"]
        assert task["state"] == "FAILED"
        assert task["receipts"] == []
        assert not target.exists()
        rejected = env.center.approvals()["rejected"]
        assert len(rejected) == 1
        assert rejected[0]["approval_state"] == "rejected"
        assert rejected[0]["approved_by"] == "tester"
        assert rejected[0]["decision_reason"] == "not wanted"
        with pytest.raises(TaskStateError):
            env.service.run_task("reject-1")

    def test_binding_tamper_is_refused_through_ops_approval(self, env) -> None:
        plan_pending(env, "tamper-ops", project="alpha", target_name="tamper.txt")
        target = env.allowed / "tamper.txt"
        with sqlite3.connect(env.task_db) as conn:
            conn.execute(
                "UPDATE task_actions SET arguments_json=? WHERE task_id=? AND action_id=?",
                (json.dumps({"path": str(target), "content": "tampered"}), "tamper-ops", "a1"),
            )
        with pytest.raises(TaskStateError) as excinfo:
            env.center.approve("tamper-ops", "a1", reason="try")
        assert "binding" in str(excinfo.value)
        assert not target.exists()
        assert env.service.get_task("tamper-ops")["state"] == "APPROVAL_REQUIRED"
        assert env.center.approvals()["counts"]["pending"] == 1

    def test_project_filter_and_decided_state_visibility(self, env) -> None:
        plan_pending(env, "alpha-pending", project="alpha", target_name="a.txt")
        plan_pending(env, "beta-pending", project="beta", target_name="b.txt")
        alpha = env.center.approvals(project="alpha")
        assert [item["task"]["task_id"] for item in alpha["pending"]] == ["alpha-pending"]
        env.center.approve("beta-pending", "a1", reason="ok")
        assert env.center.approvals(project="beta")["counts"]["approved"] == 1
        assert env.center.approvals(project="alpha")["counts"]["approved"] == 0
        assert env.center.approvals()["counts"]["pending"] == 1
        assert env.center.approvals()["counts"]["approved"] == 1

    def test_approve_unknown_task_reports_error(self, env) -> None:
        with pytest.raises(LookupError):
            env.center.approve("does-not-exist", "a1")
