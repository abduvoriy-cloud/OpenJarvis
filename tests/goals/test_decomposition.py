"""Deterministic decomposition, validation and explicit proposal acceptance."""

from __future__ import annotations

import pytest

from openjarvis.goals import (
    GoalService,
    GoalStore,
    GoalValidationError,
    ProposalNotFoundError,
    deterministic_outline,
    validate_outline,
)


def _valid_outline() -> dict:
    return {
        "milestones": [
            {
                "title": "Prepare the calculation",
                "description": "Create a checked numeric result",
                "tasks": [
                    {
                        "key": "t1",
                        "title": "Calculate the result",
                        "description": "Calculate 6 times 7 with the calculator tool",
                        "estimated_minutes": 10,
                        "plan": {
                            "actions": [
                                {
                                    "action_id": "a1",
                                    "tool": "calculator",
                                    "arguments": {"expression": "6 * 7"},
                                }
                            ]
                        },
                    },
                    {
                        "key": "t2",
                        "title": "Review the result",
                        "description": "Review the calculated result before using it",
                        "depends_on": ["t1"],
                    },
                ],
            }
        ]
    }


class TestDeterministicOutline:
    def test_default_outline_is_review_required_and_invents_no_dates(self, env) -> None:
        goal = env.make_goal(title="Ship a goal engine")
        outline = deterministic_outline(goal)
        assert outline["source"] == "deterministic_template"
        assert outline["needs_review"] is True
        assert len(outline["milestones"]) == 3
        for milestone in outline["milestones"]:
            assert milestone["requires_review"] is True
            assert "target_date" not in milestone
            assert len(milestone["tasks"]) == 1
            task = milestone["tasks"][0]
            assert task["requires_review"] is True
            assert "plan" not in task

    def test_default_proposal_requires_review_and_has_no_errors(self, env) -> None:
        goal = env.make_goal(title="Ship a goal engine")
        proposal = env.service.propose_decomposition(goal["id"])
        assert proposal["id"].startswith("prop_")
        assert proposal["status"] == "proposed"
        assert proposal["kind"] == "goal_decomposition"
        assert proposal["source"] == "deterministic_template"
        assert proposal["requires_review"] is True
        assert proposal["auto_executed"] is False
        assert proposal["auto_approved"] is False
        assert proposal["validation"]["valid"] is True
        assert proposal["validation"]["errors"] == []
        codes = {item["code"] for item in proposal["validation"]["warnings"]}
        assert "milestone_without_target_date" in codes
        normalized = proposal["normalized"]
        assert normalized["milestone_count"] == 3
        assert normalized["task_count"] == 3
        assert normalized["deadlines_invented"] is False
        for milestone in normalized["milestones"]:
            assert milestone["target_date"] is None
            for task in milestone["tasks"]:
                assert task["execution"] == "SUGGESTED_ONLY_NOT_A_TASK"
                assert task["plan"] is None

    def test_default_proposal_uses_mission12_context(self, env) -> None:
        fact = env.engine.remember(
            "The goal engine project ships verified progress only",
            category="goal",
            project="demo",
            importance=0.9,
        )
        goal = env.make_goal(title="Ship verified progress", project_slugs=["demo"])
        proposal = env.service.propose_decomposition(goal["id"])
        context = proposal["context_evidence"]
        assert context["used"] is True
        assert context["project_scope"] == "demo"
        assert fact.record is not None
        assert fact.record.id in context["record_ids"]
        assert context["records"]
        assert context["source"] == "Mission 12 ContextEngine.retrieve_for_request"

    def test_proposing_never_creates_tasks_or_milestones(self, env) -> None:
        goal = env.make_goal()
        env.service.propose_decomposition(goal["id"])
        assert env.service.list_milestones(goal["id"]) == []
        assert env.task_service.list_tasks() == []
        assert env.service.get_goal(goal["id"])["linked_tasks"] == []


class TestProposalReviewAndAcceptance:
    def test_accept_default_proposal_creates_milestones_and_suggestions_only(self, env) -> None:
        goal = env.make_goal()
        proposal = env.service.propose_decomposition(goal["id"])
        result = env.service.accept_proposal(proposal["id"])
        assert result["accepted"] is True
        assert result["auto_executed"] is False
        assert result["auto_approved"] is False
        assert result["execution"] == "NOT_EXECUTED"
        assert len(result["milestone_ids"]) == 3
        assert result["task_ids"] == []
        assert len(result["suggested_only"]) == 3
        assert env.task_service.list_tasks() == []
        milestones = env.service.list_milestones(goal["id"])
        assert [ms["id"] for ms in milestones] == result["milestone_ids"]
        assert all(ms["status"] == "pending" for ms in milestones)
        assert all(ms["source"] == "accepted_proposal" for ms in milestones)
        assert all(ms["proposal_id"] == proposal["id"] for ms in milestones)
        for milestone in milestones:
            assert milestone["suggested_tasks"][0]["execution"] == "SUGGESTED_ONLY_NOT_A_TASK"
        stored = env.service.get_proposal(proposal["id"])
        assert stored["status"] == "accepted"
        assert stored["accepted_milestone_ids"] == result["milestone_ids"]

    def test_accept_creates_only_unexecuted_mission11_drafts_for_planned_tasks(self, env) -> None:
        goal = env.make_goal(project_slugs=["demo"])
        proposal = env.service.propose_decomposition(goal["id"], _valid_outline())
        assert proposal["validation"]["valid"] is True
        # Proposal creation itself creates nothing executable or durable as a task.
        assert env.task_service.list_tasks() == []
        result = env.service.accept_proposal(proposal["id"])
        assert len(result["task_ids"]) == 1
        task_id = result["task_ids"][0]
        assert len(result["suggested_only"]) == 1
        assert result["suggested_only"][0]["execution"] == "SUGGESTED_ONLY_NOT_A_TASK"
        bundle = env.task_service.get_task(task_id)
        assert bundle["task_id"] == task_id
        assert bundle["state"] not in {"COMPLETED", "RUNNING", "FAILED"}
        assert bundle.get("is_terminal") is False
        assert bundle.get("receipts", []) == []
        created = result["created_tasks"][0]
        assert created["auto_executed"] is False
        assert created["auto_approved"] is False
        assert created["requires_user_approval_and_run"] is True
        assert created["execution"] == "NOT_EXECUTED"
        detail = env.service.get_goal(goal["id"])
        assert task_id in detail["goal"]["task_ids"]
        milestones = env.service.list_milestones(goal["id"])
        assert len(milestones) == 1
        by_key = {item["key"]: item for item in milestones[0]["suggested_tasks"]}
        assert by_key["t1"]["task_id"] == task_id
        assert by_key["t1"]["execution"] == "DRAFT_ONLY_REQUIRES_USER_APPROVAL_AND_RUN"
        assert by_key["t2"]["task_id"] == ""
        assert by_key["t2"]["execution"] == "SUGGESTED_ONLY_NOT_A_TASK"

    def test_accept_requires_proposed_and_valid_status(self, env) -> None:
        goal = env.make_goal()
        proposal = env.service.propose_decomposition(goal["id"])
        env.service.accept_proposal(proposal["id"])
        with pytest.raises(GoalValidationError, match="only proposed"):
            env.service.accept_proposal(proposal["id"])
        with pytest.raises(GoalValidationError, match="only proposed"):
            env.service.reject_proposal(proposal["id"])
        with pytest.raises(GoalValidationError, match="only proposed"):
            env.service.edit_proposal(proposal["id"], _valid_outline())

    def test_invalid_proposal_cannot_be_accepted_and_goal_is_unchanged(self, env) -> None:
        goal = env.make_goal()
        outline = {"milestones": [{"title": "Broken", "tasks": [{"title": "x", "description": ""}]}]}
        proposal = env.service.propose_decomposition(goal["id"], outline)
        assert proposal["validation"]["valid"] is False
        with pytest.raises(GoalValidationError, match="validation errors"):
            env.service.accept_proposal(proposal["id"])
        assert env.service.list_milestones(goal["id"]) == []
        assert env.task_service.list_tasks() == []
        assert env.service.get_proposal(proposal["id"])["status"] == "proposed"

    def test_edit_revalidates_and_accepts_corrected_outline(self, env) -> None:
        goal = env.make_goal()
        bad = {"milestones": [{"title": "Check", "tasks": [{"key": "t1", "title": "x", "description": "no"}]}]}
        proposal = env.service.propose_decomposition(goal["id"], bad)
        assert proposal["validation"]["valid"] is False
        edited = env.service.edit_proposal(proposal["id"], _valid_outline())
        assert edited["source"] == "user_edited"
        assert edited["validation"]["valid"] is True
        assert edited["status"] == "proposed"
        accepted = env.service.accept_proposal(proposal["id"])
        assert accepted["accepted"] is True
        assert len(accepted["task_ids"]) == 1

    def test_reject_proposal_leaves_goal_and_tasks_untouched(self, env) -> None:
        goal = env.make_goal()
        proposal = env.service.propose_decomposition(goal["id"])
        result = env.service.reject_proposal(proposal["id"], reason="not my plan")
        assert result["accepted"] is False
        assert result["auto_executed"] is False
        assert result["proposal"]["status"] == "rejected"
        assert result["proposal"]["rejection_reason"] == "not my plan"
        assert env.service.list_milestones(goal["id"]) == []
        assert env.task_service.list_tasks() == []
        assert env.service.get_goal(goal["id"])["proposals"][0]["status"] == "rejected"

    def test_list_proposals_filters_and_missing_proposal(self, env) -> None:
        first = env.make_goal(title="First")
        second = env.make_goal(title="Second")
        p1 = env.service.propose_decomposition(first["id"])
        p2 = env.service.propose_decomposition(second["id"])
        env.service.reject_proposal(p2["id"])
        assert {p["id"] for p in env.service.list_proposals()} == {p1["id"], p2["id"]}
        assert [p["id"] for p in env.service.list_proposals(goal_id=second["id"])] == [p2["id"]]
        assert [p["id"] for p in env.service.list_proposals(status="rejected")] == [p2["id"]]
        with pytest.raises(ProposalNotFoundError):
            env.service.get_proposal("prop_missing")
        with pytest.raises(ProposalNotFoundError):
            env.service.accept_proposal("prop_missing")

    def test_planned_tasks_require_task_service_on_accept(self, env) -> None:
        goal = env.make_goal()
        proposal = env.service.propose_decomposition(goal["id"], _valid_outline())
        no_tasks = GoalService(
            store=GoalStore(env.tmp_path / "goals_no_tasks.json"),
            task_service=None,
            context_engine=None,
            now=env.clock,
        )
        goal2 = no_tasks.create_goal(title="No task service")
        proposal2 = no_tasks.propose_decomposition(goal2["id"], _valid_outline())
        assert proposal2["validation"]["valid"] is True
        with pytest.raises(GoalValidationError, match="task service"):
            no_tasks.accept_proposal(proposal2["id"])
        assert no_tasks.list_milestones(goal2["id"]) == []
        assert proposal["id"]  # original fixture proposal unaffected


class TestOutlineValidation:
    def _codes(self, result) -> set[str]:
        return {item["code"] for item in result["errors"]}

    def _warn_codes(self, result) -> set[str]:
        return {item["code"] for item in result["warnings"]}

    def test_invalid_document_shapes(self, env) -> None:
        goal = env.make_goal()
        assert validate_outline(goal=goal, outline=[], known_tools=None)["valid"] is False
        no_ms = validate_outline(goal=goal, outline={"milestones": []}, known_tools=None)
        assert "no_milestones" in self._codes(no_ms)
        bad_task_list = validate_outline(
            goal=goal,
            outline={"milestones": [{"title": "M", "tasks": "nope"}]},
            known_tools=None,
        )
        assert "invalid_task_list" in self._codes(bad_task_list)

    def test_missing_titles_and_short_descriptions(self, env) -> None:
        goal = env.make_goal()
        result = validate_outline(
            goal=goal,
            outline={"milestones": [{"title": "", "tasks": [{"title": "", "description": "x"}]}]},
            known_tools=None,
        )
        codes = self._codes(result)
        assert "missing_milestone_title" in codes
        assert "unclear_task" in codes
        assert result["valid"] is False

    def test_explicit_dates_are_preserved_and_contradictions_flagged(self, env) -> None:
        goal = env.make_goal(target_date="2027-01-01")
        ok = validate_outline(
            goal=goal,
            outline={
                "milestones": [
                    {
                        "title": "Earlier",
                        "target_date": "2026-12-15",
                        "tasks": ["Do a clear concrete step"],
                    }
                ]
            },
            known_tools=None,
        )
        assert ok["valid"] is True
        assert ok["normalized"]["milestones"][0]["target_date"] == "2026-12-15T00:00:00Z"
        assert ok["normalized"]["deadlines_invented"] is False
        late = validate_outline(
            goal=goal,
            outline={
                "milestones": [
                    {
                        "title": "Too late",
                        "target_date": "2027-02-01",
                        "tasks": ["Do a clear concrete step"],
                    }
                ]
            },
            known_tools=None,
        )
        assert "contradictory_deadline" in self._codes(late)
        invalid = validate_outline(
            goal=goal,
            outline={"milestones": [{"title": "Bad date", "target_date": "soon"}]},
            known_tools=None,
        )
        assert "invalid_target_date" in self._codes(invalid)

    def test_duplicate_milestones_and_tasks_are_errors(self, env) -> None:
        goal = env.make_goal()
        env.service.add_milestone(goal["id"], title="Existing milestone")
        result = validate_outline(
            goal=goal,
            outline={
                "milestones": [
                    {
                        "title": "Existing milestone",
                        "tasks": [
                            {"key": "t1", "title": "Repeat", "description": "First clear task"},
                            {"key": "t1", "title": "Repeat", "description": "First clear task"},
                        ],
                    },
                    {"title": "existing MILESTONE", "tasks": []},
                ]
            },
            known_tools=None,
        )
        codes = self._codes(result)
        assert "duplicate_milestone" in codes
        assert "duplicate_task" in codes
        assert "milestone_without_tasks" in self._warn_codes(result)

    def test_dependencies_are_validated(self, env) -> None:
        goal = env.make_goal()
        result = validate_outline(
            goal=goal,
            outline={
                "milestones": [
                    {
                        "title": "Deps",
                        "tasks": [
                            {"key": "t1", "title": "A", "description": "Task A description", "depends_on": ["t2"]},
                            {"key": "t2", "title": "B", "description": "Task B description", "depends_on": ["t1"]},
                            {"key": "t3", "title": "C", "description": "Task C description", "depends_on": ["t3", "missing"]},
                        ],
                    }
                ]
            },
            known_tools=None,
        )
        codes = self._codes(result)
        assert "contradictory_dependency" in codes
        assert "invalid_dependency" in codes

    def test_plan_validation_checks_tools_and_action_graph(self, env) -> None:
        goal = env.make_goal()
        result = validate_outline(
            goal=goal,
            outline={
                "milestones": [
                    {
                        "title": "Plans",
                        "tasks": [
                            {
                                "key": "t1",
                                "title": "Unknown tool",
                                "description": "Use something that does not exist",
                                "plan": {"actions": [{"action_id": "a1", "tool": "teleport", "arguments": {}}]},
                            },
                            {
                                "key": "t2",
                                "title": "Empty actions",
                                "description": "Plan with no actions at all",
                                "plan": {"actions": []},
                            },
                            {
                                "key": "t3",
                                "title": "Bad action graph",
                                "description": "Plan with action dependency problems",
                                "plan": {
                                    "actions": [
                                        {"action_id": "a1", "tool": "calculator", "arguments": {"expression": "1+1"}, "depends_on": ["a1", "missing"]},
                                    ]
                                },
                            },
                        ],
                    }
                ]
            },
            known_tools={"calculator"},
        )
        codes = self._codes(result)
        assert "unknown_tool" in codes
        assert "invalid_plan" in codes
        assert "contradictory_dependency" in codes
        assert "invalid_dependency" in codes

    def test_large_and_unrealistic_plans_are_flagged(self, env) -> None:
        goal = env.make_goal()
        tasks = [
            {"key": f"t{i}", "title": f"Task {i}", "description": f"Clear description number {i}"}
            for i in range(21)
        ]
        large = validate_outline(
            goal=goal,
            outline={"milestones": [{"title": "Large", "tasks": tasks}]},
            known_tools=None,
        )
        assert large["valid"] is True
        assert "large_plan" in self._warn_codes(large)
        too_many = validate_outline(
            goal=goal,
            outline={
                "milestones": [
                    {
                        "title": "Too many",
                        "tasks": [*tasks, *[
                            {"key": f"x{i}", "title": f"Extra {i}", "description": f"Extra clear description {i}"}
                            for i in range(20)
                        ]],
                    }
                ]
            },
            known_tools=None,
        )
        assert "unrealistic_plan" in self._codes(too_many)
        effort = validate_outline(
            goal=goal,
            outline={
                "milestones": [
                    {
                        "title": "Huge effort",
                        "estimated_minutes": 25 * 60,
                        "tasks": [{"key": "t1", "title": "Big", "description": "A very large task", "estimated_minutes": 25 * 60}],
                    }
                ]
            },
            known_tools=None,
        )
        assert "unrealistic_effort" in self._warn_codes(effort)
