"""``jarvis goals``, ``jarvis focus``, ``jarvis progress`` and ops CLI tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli


@pytest.fixture
def cli_env(tmp_path: Path):
    home = tmp_path / "ojhome"
    home.mkdir()
    goals_file = tmp_path / "goals.json"
    tasks_db = tmp_path / "tasks.db"
    scheduler_db = tmp_path / "scheduler.db"
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    env = {
        "OPENJARVIS_HOME": str(home),
        "HOME": str(home),
        "USERPROFILE": str(home),
    }
    return {
        "env": env,
        "home": home,
        "tmp_path": tmp_path,
        "goals_file": goals_file,
        "tasks_db": tasks_db,
        "scheduler_db": scheduler_db,
        "allowed": allowed,
    }


def _common(ctx) -> list[str]:
    return [
        "--goals-file",
        str(ctx["goals_file"]),
        "--db",
        str(ctx["tasks_db"]),
        "--allow-dir",
        str(ctx["allowed"]),
    ]


def _goals(ctx, *args: str, input: str | None = None, prefix: bool = False):
    if prefix:
        argv = ["goals", "--json", *_common(ctx), *args]
    else:
        argv = ["goals", *_common(ctx), *args]
    return CliRunner().invoke(cli, argv, env=ctx["env"], input=input)


def _group(name: str, ctx, *args: str, as_json: bool = True, input: str | None = None):
    argv = [name, *_common(ctx), *args]
    if as_json:
        argv = [name, "--json", *_common(ctx), *args]
    return CliRunner().invoke(cli, argv, env=ctx["env"], input=input)


def _json(result, expected_code: int = 0) -> dict:
    assert result.exit_code == expected_code, result.output
    return json.loads(result.output)


def _write_outline(ctx, name: str, outline: dict) -> Path:
    path = ctx["tmp_path"] / f"{name}.json"
    path.write_text(json.dumps(outline), encoding="utf-8")
    return path


def _outline(tasks: int = 1, effort: float = 30.0, title: str = "CLI milestone") -> dict:
    items = []
    for index in range(1, tasks + 1):
        items.append(
            {
                "key": f"t{index}",
                "title": f"Calculate example {index}",
                "description": f"Calculate example number {index} with calculator",
                "estimated_minutes": effort,
                "plan": {
                    "actions": [
                        {
                            "action_id": "a1",
                            "tool": "calculator",
                            "arguments": {"expression": f"{index} + 1"},
                        }
                    ]
                },
            }
        )
    return {"milestones": [{"title": title, "tasks": items}]}


class TestGoalsCli:
    def test_create_list_show_and_common_option_placement(self, cli_env) -> None:
        created = _json(
            _goals(
                cli_env,
                "create",
                "Build a CLI goal",
                "--description",
                "desc",
                "--purpose",
                "purpose",
                "--category",
                "work",
                "--level",
                "medium_term",
                "--priority",
                "2",
                "--target-date",
                "2027-06-30",
                "--project",
                "Demo",
                "--json",
            )
        )
        goal_id = created["id"]
        assert created["title"] == "Build a CLI goal"
        assert created["priority"] == 2
        assert created["project_slugs"] == ["demo"]
        assert created["target_date"] == "2027-06-30T00:00:00Z"

        listed = _json(_goals(cli_env, "list", "--json"))
        assert listed["count"] == 1
        assert listed["goals"][0]["goal_id"] == goal_id

        # --json before the subcommand is inherited by the subcommand.
        listed_prefix = _json(_goals(cli_env, "list", "--no-progress", prefix=True))
        assert listed_prefix["count"] == 1
        assert listed_prefix["goals"][0]["milestones_total"] == 0

        shown = _json(_goals(cli_env, "show", goal_id, "--json"))
        assert shown["goal"]["id"] == goal_id
        assert shown["milestones"] == []
        assert shown["read_only"] is True

        human = _goals(cli_env, "create", "Human goal")
        assert human.exit_code == 0
        assert "Created goal goal_" in human.output
        assert "no explicit target date" in human.output
        human_list = _goals(cli_env, "list")
        assert human_list.exit_code == 0
        assert "Human goal" in human_list.output
        human_show = _goals(cli_env, "show", goal_id)
        assert human_show.exit_code == 0
        assert "Build a CLI goal" in human_show.output

    def test_usage_errors_are_clean(self, cli_env) -> None:
        missing = _goals(cli_env, "create", "--json")
        assert missing.exit_code == 1
        assert "Provide a goal title" in missing.output
        assert "Traceback" not in missing.output
        unknown = _goals(cli_env, "show", "goal_missing", "--json")
        assert unknown.exit_code == 1
        assert "Goal not found" in unknown.output
        assert "Traceback" not in unknown.output
        bad = _goals(cli_env, "create", "Bad", "--priority", "9", "--json")
        assert bad.exit_code == 1
        assert "Traceback" not in bad.output

    def test_lifecycle_and_milestones(self, cli_env) -> None:
        created = _json(_goals(cli_env, "create", "Lifecycle goal", "--json"))
        goal_id = created["id"]
        updated = _json(_goals(cli_env, "update", goal_id, "--title", "Updated goal", "--priority", "1", "--json"))
        assert updated["changed"] is True
        assert updated["goal"]["title"] == "Updated goal"
        assert updated["goal"]["priority"] == 1
        paused = _json(_goals(cli_env, "pause", goal_id, "--reason", "break", "--json"))
        assert paused["status"] == "paused"
        resumed = _json(_goals(cli_env, "resume", goal_id, "--json"))
        assert resumed["status"] == "active"
        human_pause = _goals(cli_env, "pause", goal_id, "--reason", "human pause")
        assert human_pause.exit_code == 0
        assert "now paused" in human_pause.output
        _json(_goals(cli_env, "resume", goal_id, "--json"))
        ms = _json(
            _goals(
                cli_env,
                "milestone-add",
                goal_id,
                "--title",
                "First milestone",
                "--estimated-minutes",
                "45",
                "--json",
            )
        )
        milestones = _json(_goals(cli_env, "milestones", goal_id, "--json"))
        assert milestones["count"] == 1
        assert milestones["milestones"][0]["id"] == ms["id"]
        human_list = _goals(cli_env, "milestones", goal_id)
        assert human_list.exit_code == 0
        assert "First milestone" in human_list.output
        completed = _json(
            _goals(
                cli_env,
                "milestone-complete",
                ms["id"],
                "--user-confirm",
                "--note",
                "Finished by hand",
                "--json",
            )
        )
        assert completed["verified"] is False
        assert completed["evidence_classification"] == "user_reported_progress"
        no_evidence = _goals(cli_env, "milestone-add", goal_id, "--title", "Needs proof", "--json")
        ms2 = _json(no_evidence)
        failed = _goals(cli_env, "milestone-complete", ms2["id"], "--json")
        assert failed.exit_code == 1
        assert "evidence" in failed.output.lower()
        assert "Traceback" not in failed.output
        done = _json(_goals(cli_env, "complete", goal_id, "--note", "user says done", "--json"))
        assert done["status"] == "completed"
        archived = _json(_goals(cli_env, "archive", goal_id, "--reason", "cleanup", "--json"))
        assert archived["status"] == "archived"
        excluded = _json(_goals(cli_env, "list", "--json"))
        assert excluded["count"] == 0
        included = _json(_goals(cli_env, "list", "--include-archived", "--json"))
        assert included["count"] == 1

    def test_decomposition_accept_edit_reject(self, cli_env) -> None:
        goal_id = _json(_goals(cli_env, "create", "Plan CLI goal", "--project", "demo", "--json"))["id"]
        proposal = _json(_goals(cli_env, "plan", goal_id, "--json"))
        assert proposal["validation"]["valid"] is True
        assert proposal["requires_review"] is True
        proposals = _json(_goals(cli_env, "proposals", "--json"))
        assert proposals["count"] == 1
        by_id = _json(_goals(cli_env, "proposal", proposal["id"], "--json"))
        assert by_id["id"] == proposal["id"]
        rejected_proposal = _json(_goals(cli_env, "plan", goal_id, "--json"))
        rejected = _json(_goals(cli_env, "reject", rejected_proposal["id"], "--reason", "not mine", "--json"))
        assert rejected["accepted"] is False
        assert rejected["proposal"]["status"] == "rejected"
        bad_outline = _write_outline(
            cli_env, "bad_outline", {"milestones": [{"title": "Broken", "tasks": [{"title": "x", "description": ""}]}]}
        )
        bad = _json(_goals(cli_env, "plan", goal_id, "--outline", str(bad_outline), "--json"))
        assert bad["validation"]["valid"] is False
        would_fail = _goals(cli_env, "accept", bad["id"], "--json")
        assert would_fail.exit_code == 1
        assert "validation errors" in would_fail.output
        good_outline = _write_outline(cli_env, "good_outline", _outline(2, 20.0))
        edited = _json(_goals(cli_env, "edit", bad["id"], "--outline", str(good_outline), "--json"))
        assert edited["source"] == "user_edited"
        assert edited["validation"]["valid"] is True
        accepted = _json(_goals(cli_env, "accept", bad["id"], "--json"))
        assert accepted["accepted"] is True
        assert accepted["auto_executed"] is False
        assert accepted["auto_approved"] is False
        assert accepted["execution"] == "NOT_EXECUTED"
        assert len(accepted["task_ids"]) == 2
        assert accepted["suggested_only"] == []
        assert all(item["execution"] == "NOT_EXECUTED" for item in accepted["created_tasks"])
        # Default proposal acceptance keeps suggestions as non-tasks.
        goal2 = _json(_goals(cli_env, "create", "Second plan goal", "--json"))["id"]
        default_prop = _json(_goals(cli_env, "plan", goal2, "--json"))
        human_accept = _goals(cli_env, "accept", default_prop["id"])
        assert human_accept.exit_code == 0
        assert "suggestion(s) left as non-tasks" in human_accept.output
        assert "auto_executed=False" in human_accept.output
        bad_json = cli_env["tmp_path"] / "broken.json"
        bad_json.write_text("{nope", encoding="utf-8")
        invalid_file = _goals(cli_env, "plan", goal2, "--outline", str(bad_json), "--json")
        assert invalid_file.exit_code == 1
        assert "invalid JSON" in invalid_file.output
        assert "Traceback" not in invalid_file.output

    def test_daily_plan_and_reviews(self, cli_env) -> None:
        goal_id = _json(_goals(cli_env, "create", "Daily CLI goal", "--project", "demo", "--json"))["id"]
        outline = _write_outline(cli_env, "outline", _outline(2, 30.0))
        proposal = _json(_goals(cli_env, "plan", goal_id, "--outline", str(outline), "--json"))
        _json(_goals(cli_env, "accept", proposal["id"], "--json"))
        plan = _json(_goals(cli_env, "daily", "--available-minutes", "40", "--json"))
        assert plan["availability_known"] is True
        assert len(plan["items"]) == 1
        assert len(plan["deferred"]) == 1
        assert plan["within_availability"] is True
        assert plan["proof_of_execution"] is False
        deferred_id = plan["deferred"][0]["item_id"]
        restored = _json(
            _goals(cli_env, "daily-edit", plan["id"], "--restore", deferred_id, "--json")
        )
        assert len(restored["plan"]["items"]) == 2
        reorder_ids = [item["item_id"] for item in reversed(restored["plan"]["items"])]
        reordered = _json(
            _goals(
                cli_env,
                "daily-edit",
                plan["id"],
                "--order",
                ",".join(reorder_ids),
                "--json",
            )
        )
        assert [item["item_id"] for item in reordered["plan"]["items"]] == reorder_ids
        deferred = _json(
            _goals(
                cli_env,
                "daily-edit",
                plan["id"],
                "--defer",
                reorder_ids[0],
                "--note",
                "later",
                "--json",
            )
        )
        assert deferred["plan"]["deferred"][-1]["item_id"] == reorder_ids[0]
        accepted = _json(_goals(cli_env, "daily-accept", plan["id"], "--json"))
        assert accepted["auto_executed"] is False
        assert accepted["auto_approved"] is False
        shown = _json(_goals(cli_env, "daily-show", plan["id"], "--json"))
        assert shown["status"] == "accepted"
        listed = _json(_goals(cli_env, "daily-list", "--json"))
        assert listed["count"] == 1
        human_daily = _goals(cli_env, "daily-list")
        assert human_daily.exit_code == 0
        assert "availability=known" in human_daily.output
        human_show = _goals(cli_env, "daily-show", plan["id"])
        assert human_show.exit_code == 0
        daily = _json(_goals(cli_env, "review", "--json"))
        assert daily["kind"] == "daily_review"
        assert daily["counts"]["planned_items"] == 1
        assert daily["counts"]["verified_completed"] == 0
        assert daily["counts"]["deferred_items"] == 1
        assert daily["auto_modified"] is False
        goal_review = _json(_goals(cli_env, "review", "--goal", goal_id, "--json"))
        assert goal_review["kind"] == "goal_review"
        assert goal_review["strategy_assessment"]["realistic"] is not None
        weekly = _json(_goals(cli_env, "review", "--weekly", "--json"))
        assert weekly["kind"] == "weekly_review"
        assert weekly["counts"]["goals"] == 1
        conflict = _goals(cli_env, "review", "--goal", goal_id, "--weekly", "--json")
        assert conflict.exit_code == 1
        human_review = _goals(cli_env, "review", "--goal", goal_id)
        assert human_review.exit_code == 0
        assert "recommendations" in human_review.output
        human_weekly = _goals(cli_env, "review", "--weekly")
        assert human_weekly.exit_code == 0
        assert "WEEKLY REVIEW" in human_weekly.output

    def test_priorities_override_and_clear(self, cli_env) -> None:
        goal_id = _json(_goals(cli_env, "create", "Priority goal", "--project", "demo", "--priority", "3", "--json"))["id"]
        outline = _write_outline(cli_env, "priority_outline", _outline(1, 15.0))
        proposal = _json(_goals(cli_env, "plan", goal_id, "--outline", str(outline), "--json"))
        accepted = _json(_goals(cli_env, "accept", proposal["id"], "--json"))
        task_id = accepted["task_ids"][0]
        priorities = _json(_goals(cli_env, "priorities", "--available-minutes", "60", "--json"))
        assert priorities["deterministic"] is True
        assert priorities["llm_used"] is False
        by_id = {item["id"]: item for item in priorities["items"]}
        assert by_id[task_id]["user_priority"]["source"] == "inherited_from_goal"
        assert by_id[task_id]["ai_recommendation"] is None
        overridden = _json(
            _goals(cli_env, "priority-set", task_id, "1", "--reason", "do first", "--json")
        )
        assert overridden["priority"] == 1
        after = _json(_goals(cli_env, "priorities", "--json"))
        assert after["items"][0]["id"] == task_id
        assert after["items"][0]["user_priority"]["source"] == "user_override"
        human_set = _goals(cli_env, "priority-set", task_id, "2", "--reason", "human")
        assert human_set.exit_code == 0
        assert "user overrides remain authoritative" in human_set.output
        cleared = _json(_goals(cli_env, "priority-clear", task_id, "--json"))
        assert cleared["cleared"] is True
        cleared_again = _goals(cli_env, "priority-clear", task_id)
        assert cleared_again.exit_code == 0
        assert "No priority override" in cleared_again.output
        human_priorities = _goals(cli_env, "priorities", "--available-minutes", "60")
        assert human_priorities.exit_code == 0
        human_no_tasks = _goals(cli_env, "priorities", "--no-tasks")
        assert human_no_tasks.exit_code == 0


class TestFocusAndProgressCli:
    def test_focus_lifecycle_cli(self, cli_env) -> None:
        goal_id = _json(_goals(cli_env, "create", "Focus CLI goal", "--json"))["id"]
        started = _json(
            _group("focus", cli_env, "start", "--goal", goal_id, "--notes", "cli focus")
        )
        assert started["state"] == "active"
        assert started["task_auto_completed"] is False
        duplicate = _group("focus", cli_env, "start", "--goal", goal_id)
        assert duplicate.exit_code == 1
        assert "Finish it explicitly" in duplicate.output
        assert "Traceback" not in duplicate.output
        status = _json(_group("focus", cli_env, "status"))
        assert status["active"] is True
        assert status["session"]["id"] == started["id"]
        by_id = _json(_group("focus", cli_env, "status", started["id"]))
        assert by_id["session"]["id"] == started["id"]
        bare_human = _group("focus", cli_env, as_json=False)
        assert bare_human.exit_code == 0
        assert started["id"] in bare_human.output
        finished = _json(
            _group(
                "focus",
                cli_env,
                "finish",
                started["id"],
                "--outcome",
                "Wrote notes",
                "--interrupted",
            )
        )
        assert finished["state"] == "interrupted"
        assert finished["outcome_is_verified"] is False
        assert finished["task_auto_completed"] is False
        assert finished["progress_recorded"] is False
        history = _json(_group("focus", cli_env, "history"))
        assert history["count"] == 1
        assert history["sessions"][0]["id"] == started["id"]
        human_history = _group("focus", cli_env, "history", as_json=False)
        assert human_history.exit_code == 0
        assert "FOCUS HISTORY (1)" in human_history.output
        none_active = _group("focus", cli_env, as_json=False)
        assert none_active.exit_code == 0
        assert "No active focus session" in none_active.output
        no_finish = _group("focus", cli_env, "finish")
        assert no_finish.exit_code == 1
        assert "No active focus session" in no_finish.output

    def test_progress_cli_update_show_overview(self, cli_env) -> None:
        goal_id = _json(_goals(cli_env, "create", "Progress CLI goal", "--json"))["id"]
        _json(_goals(cli_env, "milestone-add", goal_id, "--title", "First", "--json"))
        updated = _json(
            _group(
                "progress",
                cli_env,
                "update",
                goal_id,
                "--note",
                "Drafted by hand",
                "--classification",
                "estimated_progress",
            )
        )
        assert updated["verified"] is False
        assert updated["evidence_classification"] == "estimated_progress"
        assert "not verified" in updated["note"]
        rejected = _group(
            "progress",
            cli_env,
            "update",
            goal_id,
            "--note",
            "trust me",
            "--classification",
            "verified_progress",
        )
        assert rejected.exit_code == 2
        assert "Traceback" not in rejected.output
        missing_note = _group("progress", cli_env, "update", goal_id)
        assert missing_note.exit_code != 0
        shown = _json(_group("progress", cli_env, "show", goal_id))
        assert shown["percent_calculated"] is False
        assert shown["verified_accomplishments"] == []
        assert len(shown["estimated_progress"]) == 1
        overview = _json(_group("progress", cli_env, "overview"))
        assert overview["percent_calculated"] is False
        assert overview["counts"]["goals"] == 1
        assert overview["counts"]["estimated_only"] == 1
        human_show = _group("progress", cli_env, "show", goal_id, as_json=False)
        assert human_show.exit_code == 0
        assert "percent_calculated=False" in human_show.output
        assert "not verified" in human_show.output
        human_overview = _group("progress", cli_env, "overview", as_json=False)
        assert human_overview.exit_code == 0
        assert "PROGRESS OVERVIEW" in human_overview.output
        human_update = _group(
            "progress",
            cli_env,
            "update",
            goal_id,
            "--note",
            "A second human note",
            as_json=False,
        )
        assert human_update.exit_code == 0
        assert "verified=False" in human_update.output
        bare = _group("progress", cli_env, as_json=False)
        assert bare.exit_code == 0
        assert "PROGRESS OVERVIEW" in bare.output
        missing = _group("progress", cli_env, "show", "goal_missing")
        assert missing.exit_code == 1
        assert "Goal not found" in missing.output

    def test_ops_overview_accepts_goals_file(self, cli_env) -> None:
        goal_id = _json(_goals(cli_env, "create", "Ops visible goal", "--project", "demo", "--json"))["id"]
        assert goal_id.startswith("goal_")
        result = CliRunner().invoke(
            cli,
            [
                "ops",
                "overview",
                "--json",
                "--goals-file",
                str(cli_env["goals_file"]),
                "--db",
                str(cli_env["tasks_db"]),
                "--scheduler-db",
                str(cli_env["scheduler_db"]),
            ],
            env=cli_env["env"],
        )
        data = _json(result)
        assert data["goals"]["available"] is True
        assert data["goals"]["counts"]["goals_total"] == 1
        assert data["counts"]["goals_total"] == 1
        assert data["goals"]["goals"][0]["goal_id"] == goal_id
        briefing = CliRunner().invoke(
            cli,
            [
                "ops",
                "briefing",
                "--json",
                "--goals-file",
                str(cli_env["goals_file"]),
                "--db",
                str(cli_env["tasks_db"]),
                "--scheduler-db",
                str(cli_env["scheduler_db"]),
            ],
            env=cli_env["env"],
        )
        brief = _json(briefing)
        assert brief["goals"]["available"] is True
        assert brief["summary"]["counts"]["goals_total"] == 1
        help_result = CliRunner().invoke(
            cli, ["ops", "overview", "--help"], env=cli_env["env"]
        )
        assert help_result.exit_code == 0
        assert "--goals-file" in help_result.output
