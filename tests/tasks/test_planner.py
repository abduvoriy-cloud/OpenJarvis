"""Planning, validation and risk classification tests for verified tasks."""

from __future__ import annotations

from pathlib import Path

import pytest

from openjarvis.tasks.planner import (
    MAX_PLAN_ACTIONS,
    PlanValidationError,
    TaskPlanner,
    assess_risk,
)
from openjarvis.tasks.service import build_default_tools
from tests.tasks._helpers import FakeTool


def _tools(tmp_path: Path) -> dict[str, object]:
    return {tool.spec.name: tool for tool in build_default_tools([str(tmp_path)])}


class TestRiskClassification:
    def test_low_risk_local_read_and_computation(self, tmp_path: Path) -> None:
        tools = _tools(tmp_path)
        assert assess_risk(tools["calculator"], {"expression": "2+2"}).level == "low"
        assert assess_risk(tools["think"], {"thought": "x"}).level == "low"
        assert assess_risk(tools["file_read"], {"path": "x"}).level == "low"
        for name in ("calculator", "think", "file_read"):
            assessment = assess_risk(
                tools[name],
                {"expression": "1", "thought": "x", "path": "x"},
            )
            assert assessment.requires_approval is False
            assert assessment.consequential is False

    def test_write_is_high_risk_and_requires_approval(self, tmp_path: Path) -> None:
        tools = _tools(tmp_path)
        assessment = assess_risk(
            tools["file_write"],
            {"path": str(tmp_path / "a.txt"), "content": "x"},
        )
        assert assessment.level == "high"
        assert assessment.consequential is True
        assert assessment.requires_approval is True

    def test_dry_run_preview_is_moderate_and_writes_nothing(self, tmp_path: Path) -> None:
        tools = _tools(tmp_path)
        assessment = assess_risk(
            tools["file_write"],
            {"path": str(tmp_path / "a.txt"), "content": "x", "dry_run": True},
        )
        assert assessment.level == "moderate"
        assert assessment.consequential is False
        assert assessment.requires_approval is False

    def test_unclassified_tool_is_consequential_by_default(self) -> None:
        tool = FakeTool("something_new")
        assessment = assess_risk(tool, {"value": "x"})
        assert assessment.level == "high"
        assert assessment.requires_approval is True

    def test_declared_confirmation_is_always_high(self) -> None:
        tool = FakeTool("calculator", requires_confirmation=True)
        assessment = assess_risk(tool, {"expression": "2+2"})
        assert assessment.level == "high"
        assert assessment.requires_approval is True
        assert "requires_confirmation" in assessment.reason

    def test_read_only_http_is_moderate_but_mutating_http_is_high(self, tmp_path: Path) -> None:
        class _Http(FakeTool):
            pass

        tool = _Http("http_request")
        assert assess_risk(tool, {"method": "GET"}).requires_approval is False
        assert assess_risk(tool, {"method": "get"}).level == "moderate"
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assessment = assess_risk(tool, {"method": method})
            assert assessment.level == "high"
            assert assessment.requires_approval is True


class TestDeterministicPlanning:
    def test_calculate_intent(self, tmp_path: Path) -> None:
        plan = TaskPlanner().plan("calculate (2+3)*4", tools=_tools(tmp_path))
        assert plan.planner == "deterministic_intent"
        assert len(plan.actions) == 1
        action = plan.actions[0]
        assert action.action_id == "a1"
        assert action.tool == "calculator"
        assert action.arguments == {"expression": "(2+3)*4"}
        assert action.risk.level == "low"
        assert action.binding

    def test_read_intent_quotes_are_stripped(self, tmp_path: Path) -> None:
        plan = TaskPlanner().plan(f"read '{tmp_path / 'note.txt'}'", tools=_tools(tmp_path))
        action = plan.actions[0]
        assert action.tool == "file_read"
        assert action.arguments == {"path": str(tmp_path / "note.txt")}

    def test_write_intent(self, tmp_path: Path) -> None:
        target = tmp_path / "out.txt"
        plan = TaskPlanner().plan(
            f"write {target} with content: hello world\nsecond line",
            tools=_tools(tmp_path),
        )
        action = plan.actions[0]
        assert action.tool == "file_write"
        assert action.arguments["path"] == str(target)
        assert action.arguments["content"] == "hello world\nsecond line"
        assert action.risk.level == "high"
        assert action.risk.requires_approval is True

    def test_remind_intent(self, tmp_path: Path) -> None:
        plan = TaskPlanner().plan(
            "remind me to call Sara in 15 minutes", tools=_tools(tmp_path)
        )
        action = plan.actions[0]
        assert action.tool == "reminder_create"
        assert action.arguments["text"] == "call Sara"
        assert action.arguments["when"] == "in 15 minutes"
        assert action.risk.requires_approval is True

    def test_unsupported_goal_is_rejected_with_guidance(self, tmp_path: Path) -> None:
        with pytest.raises(PlanValidationError) as excinfo:
            TaskPlanner().plan("do something vague", tools=_tools(tmp_path))
        assert "--plan" in str(excinfo.value)

    def test_unknown_goal_without_plan_never_executes(self, tmp_path: Path) -> None:
        tool = FakeTool("calculator")
        with pytest.raises(PlanValidationError):
            TaskPlanner().plan("reflect on life", tools={"calculator": tool})
        assert tool.calls == []

    def test_plan_hash_is_deterministic_and_covers_arguments(self, tmp_path: Path) -> None:
        tools = _tools(tmp_path)
        first = TaskPlanner().plan("calculate 2+2", tools=tools)
        second = TaskPlanner().plan("calculate 2+2", tools=tools)
        other = TaskPlanner().plan("calculate 2+3", tools=tools)
        assert first.plan_hash == second.plan_hash
        assert first.plan_hash != other.plan_hash
        assert len(first.plan_hash) == 64


class TestStructuredPlanValidation:
    def _plan(self, tmp_path: Path, plan: object, goal: str = "test goal"):
        return TaskPlanner().plan(goal, plan_data=plan, tools=_tools(tmp_path))

    def test_goal_can_come_from_plan_when_argument_blank(self, tmp_path: Path) -> None:
        plan = self._plan(
            tmp_path,
            {
                "goal": "goal inside plan",
                "actions": [{"id": "calc", "tool": "calculator", "arguments": {"expression": "2+2"}}],
            },
            goal="",
        )
        assert plan.goal == "goal inside plan"
        assert plan.actions[0].action_id == "calc"

    @pytest.mark.parametrize(
        ("plan", "message"),
        [
            ([], "at least one action"),
            ({"actions": "not-a-list"}, "'actions' list"),
            ({"actions": [1]}, "must be an object"),
            ({"actions": [{"id": "dup", "tool": "calculator", "arguments": {"expression": "1"}}, {"id": "dup", "tool": "calculator", "arguments": {"expression": "2"}}]}, "duplicate action id"),
            ({"actions": [{"id": "a", "tool": "nope", "arguments": {}}]}, "is not available"),
            ({"actions": [{"id": "a", "tool": "calculator", "arguments": {}}]}, "requires argument"),
            ({"actions": [{"id": "a", "tool": "calculator", "arguments": {"expression": 5}}]}, "must be of type"),
            ({"actions": [{"id": "a", "tool": "calculator", "arguments": {"expression": "1"}, "depends_on": "b"}]}, "list of action ids"),
            ({"actions": [{"id": "a", "tool": "calculator", "arguments": {"expression": "1"}, "depends_on": ["a"]}]}, "depend on itself"),
            ({"actions": [{"id": "a", "tool": "calculator", "arguments": {"expression": "1"}, "depends_on": ["missing"]}]}, "unknown dependencies"),
            (
                {
                    "actions": [
                        {"id": "a", "tool": "calculator", "arguments": {"expression": "1"}, "depends_on": ["b"]},
                        {"id": "b", "tool": "calculator", "arguments": {"expression": "2"}, "depends_on": ["a"]},
                    ]
                },
                "cycle",
            ),
        ],
    )
    def test_invalid_plans_are_rejected(self, tmp_path: Path, plan: object, message: str) -> None:
        with pytest.raises(PlanValidationError) as excinfo:
            self._plan(tmp_path, plan)
        assert message in str(excinfo.value)

    def test_action_limit(self, tmp_path: Path) -> None:
        actions = [
            {"id": f"a{i}", "tool": "calculator", "arguments": {"expression": str(i)}}
            for i in range(MAX_PLAN_ACTIONS + 1)
        ]
        with pytest.raises(PlanValidationError) as excinfo:
            self._plan(tmp_path, {"actions": actions})
        assert "limit" in str(excinfo.value)

    def test_non_json_arguments_are_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(PlanValidationError):
            self._plan(
                tmp_path,
                {"actions": [{"id": "a", "tool": "calculator", "arguments": {"expression": object()}}]},
            )

    def test_empty_goal_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(PlanValidationError):
            self._plan(
                tmp_path,
                {"actions": [{"id": "a", "tool": "calculator", "arguments": {"expression": "1"}}]},
                goal="   ",
            )

    def test_planning_never_executes_a_tool(self, tmp_path: Path) -> None:
        tool = FakeTool("calculator")
        plan = TaskPlanner().plan(
            "run the tool",
            plan_data={
                "actions": [
                    {"id": "a", "tool": "calculator", "arguments": {"expression": "1+1"}}
                ]
            },
            tools={"calculator": tool},
        )
        assert len(plan.actions) == 1
        assert tool.calls == []
