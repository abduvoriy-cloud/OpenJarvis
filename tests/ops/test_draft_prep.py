"""Draft task preparation tests: context + Mission 11 planning, never executes."""

from __future__ import annotations

import pytest

from openjarvis.tasks.planner import PlanValidationError

from tests.ops._helpers import remember, write_plan_data


class TestDraftPreparation:
    def test_prepare_draft_uses_context_planning_and_stays_unexecuted(self, env) -> None:
        goal = "Prepare alpha release checklist artifact"
        remembered = remember(env, goal, category="goal", project="alpha")
        target = env.allowed / "checklist.txt"
        plan_data = {
            "goal": goal,
            "actions": [
                {
                    "action_id": "sum",
                    "tool": "calculator",
                    "arguments": {"expression": "1+1"},
                    "description": "sanity check",
                },
                {
                    "action_id": "write",
                    "tool": "file_write",
                    "arguments": {"path": str(target), "content": "checklist"},
                    "description": "write release checklist",
                    "depends_on": ["sum"],
                },
            ],
        }
        draft = env.center.prepare_draft(
            goal,
            project="alpha",
            plan_data=plan_data,
            rationale="Prepared from the deterministic alpha recommendation",
            source_recommendation="rec-alpha-1",
        )
        assert draft["prepared"] is True
        assert draft["draft"] is True
        assert draft["task_id"]
        assert draft["state"] == "APPROVAL_REQUIRED"
        assert draft["execution"] == "NOT_EXECUTED"
        assert draft["auto_executed"] is False
        assert draft["auto_approved"] is False
        assert draft["requires_user_authorization"] is True
        assert draft["llm_used"] is False
        assert "deterministic" in draft["rationale"].lower()
        assert "rec-alpha-1" in draft["rationale"]

        # Mission 12 context refs were attached by the Mission 11 planner.
        ref_ids = [ref["id"] for ref in draft["context_refs"]]
        assert remembered.record.id in ref_ids
        assert draft["context_evidence"]["authoritative_refs"] == len(draft["context_refs"])
        assert draft["context_evidence"]["summary"]
        # Context record text is never copied into plan refs.
        assert all("text" not in ref for ref in draft["context_refs"])

        # Declared dependencies and risks are surfaced with evidence.
        assert draft["dependencies"] == [
            {
                "action_id": "write",
                "depends_on": ["sum"],
                "tool": "file_write",
                "declared_in_plan": True,
            }
        ]
        risks = {item["action_id"]: item for item in draft["risks"]}
        assert set(risks) == {"sum", "write"}
        assert risks["write"]["risk"] == "high"
        assert risks["write"]["requires_approval"] is True
        assert risks["write"]["approval_status"] == "pending"
        assert risks["sum"]["risk"] == "low"
        assert draft["highest_risk"] == "high"

        pending = draft["pending_approvals"]
        assert len(pending) == 1
        assert pending[0]["action_id"] == "write"
        assert pending[0]["arguments"]["path"] == str(target)
        assert pending[0]["binding"] == draft["task"]["actions"][1]["binding"]

        # Draft exists but nothing was approved, executed or written.
        assert draft["task"]["state"] == "APPROVAL_REQUIRED"
        assert draft["task"]["receipts"] == []
        assert draft["task"]["pending_approvals"]
        assert not target.exists()
        stored = env.service.get_task(draft["task_id"])
        assert stored["state"] == "APPROVAL_REQUIRED"
        assert stored["receipts"] == []
        assert "jarvis task run" in draft["next_step"]

        # Even after explicit approval, Ops never runs the draft by itself.
        approved = env.center.approve(draft["task_id"], "write", reason="go")
        assert approved["task"]["state"] == "APPROVED"
        assert not target.exists()
        assert env.service.get_task(draft["task_id"])["receipts"] == []
        # Explicit Mission 11 authorization is the only path to execution.
        done = env.service.run_task(draft["task_id"])
        assert done["state"] == "COMPLETED"
        assert target.read_text(encoding="utf-8") == "checklist"

    def test_low_risk_draft_is_not_executed_automatically(self, env) -> None:
        draft = env.center.prepare_draft("calculate 2+2", project="calcproj")
        assert draft["prepared"] is True
        assert draft["execution"] == "NOT_EXECUTED"
        assert draft["auto_executed"] is False
        assert draft["requires_user_authorization"] is True
        assert draft["pending_approvals"] == []
        assert draft["risks"][0]["risk"] == "low"
        stored = env.service.get_task(draft["task_id"])
        assert stored["state"] in ("PLAN_CREATED", "APPROVED")
        assert stored["receipts"] == []
        assert env.center.overview()["counts"]["verified_progress"] == 0
        assert not any(
            item["task_id"] == draft["task_id"]
            for item in env.center.overview()["verified_progress"]
        )

    def test_prepare_rejects_empty_goal_and_invalid_plan(self, env) -> None:
        with pytest.raises(ValueError):
            env.center.prepare_draft("   ")
        with pytest.raises(PlanValidationError):
            env.center.prepare_draft(
                "write something",
                plan_data={
                    "actions": [
                        {
                            "action_id": "a1",
                            "tool": "file_write",
                            "arguments": {"path": str(env.allowed / "x.txt")},
                        }
                    ]
                },
            )
        # Invalid plan validation failed before any execution or file creation.
        assert not (env.allowed / "x.txt").exists()

    def test_unknown_tool_goal_produces_plan_error_not_execution(self, env) -> None:
        with pytest.raises(PlanValidationError):
            env.center.prepare_draft("chat with the model about the weather")
        assert env.center.overview()["counts"]["verified_progress"] == 0
