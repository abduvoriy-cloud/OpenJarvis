"""``jarvis context`` CLI tests against a real isolated OPENJARVIS_HOME."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli


@pytest.fixture
def isolated_home(tmp_path: Path):
    home = tmp_path / "ojhome"
    home.mkdir()
    env = {
        "OPENJARVIS_HOME": str(home),
        "HOME": str(home),
        "USERPROFILE": str(home),
    }
    return env


def _invoke(env, *args: str, input: str | None = None):
    return CliRunner().invoke(cli, list(args), env=env, input=input)


def _json(result) -> dict:
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


class TestContextCliReadCommands:
    def test_help_lists_all_commands(self, isolated_home) -> None:
        result = _invoke(isolated_home, "context", "--help")
        assert result.exit_code == 0, result.output
        for name in (
            "status",
            "search",
            "explain",
            "projects",
            "project",
            "decisions",
            "recommendations",
            "inspect",
            "conflicts",
            "stale",
            "remember",
            "correct",
            "approve",
            "irrelevant",
            "resolve",
        ):
            assert name in result.output
        # Deletion stays on the existing memory command.
        assert "forget" not in result.output

    def test_status_on_empty_store_is_truthful(self, isolated_home) -> None:
        payload = _json(_invoke(isolated_home, "context", "status", "--json"))
        assert payload["counts"]["total"] == 0
        assert payload["tasks"]["available"] is False
        assert payload["tasks"]["total"] == 0

    def test_remember_search_explain_and_status(self, isolated_home) -> None:
        first = _invoke(
            isolated_home,
            "context", "remember",
            "Ship the context release",
            "-c", "goal", "-p", "alpha", "--json",
        )
        assert first.exit_code == 0, first.output
        record_id = json.loads(first.output)["record"]["id"]

        second = _invoke(
            isolated_home,
            "context", "remember",
            "The staging database is postgres",
            "-c", "decision", "-p", "alpha", "--json",
        )
        assert second.exit_code == 0, second.output

        status = _json(_invoke(isolated_home, "context", "status", "--json"))
        assert status["counts"]["total"] == 2
        assert status["counts"]["authoritative"] == 2
        assert status["by_category"]["goal"] == 1
        assert status["active_projects"] == ["alpha"]

        search = _json(
            _invoke(
                isolated_home, "context", "search", "context release",
                "-p", "alpha", "--json",
            )
        )
        assert search["count"] == 1
        assert search["items"][0]["id"] == record_id
        assert search["items"][0]["reasons"]
        assert search["tokens"] > 0
        assert "latency_ms" in search

        explain = _json(
            _invoke(
                isolated_home, "context", "explain", "context release",
                "-p", "alpha", "--json",
            )
        )
        assert explain["count"] == 1
        assert explain["items"][0]["components"]

    def test_human_output_commands_produce_real_lines(self, isolated_home) -> None:
        _invoke(
            isolated_home, "context", "remember", "Alpha blocker waiting on review",
            "-c", "blocker", "-p", "alpha",
        )
        _invoke(
            isolated_home, "context", "remember", "Milestone publish docs",
            "-c", "milestone", "-p", "alpha",
        )
        _invoke(
            isolated_home, "context", "remember", "Decision one", "-c", "decision",
            "-p", "alpha",
        )
        _invoke(
            isolated_home, "context", "remember", "Action preference dark mode",
            "-c", "preference", "-p", "alpha",
        )
        for args in (
            ("status",),
            ("projects",),
            ("project", "alpha"),
            ("decisions", "-p", "alpha"),
            ("recommendations", "-p", "alpha"),
            ("search", "publish docs", "-p", "alpha"),
            ("explain", "publish docs", "-p", "alpha"),
            ("stale", "--all-projects"),
            ("conflicts", "--all-projects"),
        ):
            result = _invoke(isolated_home, "context", *args)
            assert result.exit_code == 0, f"{args}: {result.output}"
            assert result.output.strip()

    def test_projects_and_project_json(self, isolated_home) -> None:
        add = _invoke(
            isolated_home, "memory", "project", "add", "alpha",
            "--name", "Alpha Project",
        )
        assert add.exit_code == 0, add.output
        _invoke(
            isolated_home, "context", "remember", "Alpha goal text",
            "-c", "goal", "-p", "alpha",
        )
        projects = _json(_invoke(isolated_home, "context", "projects", "--json"))
        assert projects["recognized_projects"] == ["alpha"]
        assert len(projects["projects"]) == 1
        assert projects["projects"][0]["slug"] == "alpha"
        assert projects["projects"][0]["registered"] is True

        project = _json(
            _invoke(isolated_home, "context", "project", "alpha", "--json")
        )
        assert project["name"] == "Alpha Project"
        assert [r["text"] for r in project["goals"]] == ["Alpha goal text"]


class TestContextCliUserControl:
    def test_conflict_exit_code_and_resolution(self, isolated_home) -> None:
        first = _invoke(
            isolated_home, "context", "remember",
            "The staging database is postgres", "-c", "decision", "-p", "alpha",
            "--json",
        )
        assert first.exit_code == 0, first.output
        first_id = json.loads(first.output)["record"]["id"]

        second = _invoke(
            isolated_home, "context", "remember",
            "The staging database is sqlite", "-c", "decision", "-p", "alpha",
            "--json",
        )
        assert second.exit_code == 3, second.output
        second_payload = json.loads(second.output)
        second_id = second_payload["record"]["id"]
        assert second_payload["conflicts"]

        conflicts = _json(
            _invoke(isolated_home, "context", "conflicts", "-p", "alpha", "--json")
        )
        assert conflicts["count"] == 1
        assert conflicts["conflicts"][0]["reason"] == "stored_conflicted"

        resolved = _json(
            _invoke(
                isolated_home, "context", "resolve", second_id,
                "--keep", first_id, "--note", "postgres wins", "--json",
            )
        )
        assert resolved["resolved"] is True
        assert resolved["record"]["status"] == "superseded"

        # After resolution, the kept decision is searchable again.
        search = _json(
            _invoke(
                isolated_home, "context", "search", "staging database",
                "-p", "alpha", "--json",
            )
        )
        assert [item["id"] for item in search["items"]] == [first_id]

    def test_inspect_correct_and_history(self, isolated_home) -> None:
        created = _invoke(
            isolated_home, "context", "remember",
            "Ship alpha in March", "-c", "goal", "-p", "alpha", "--json",
        )
        record_id = json.loads(created.output)["record"]["id"]

        corrected = _invoke(
            isolated_home, "context", "correct", record_id,
            "Ship alpha in April", "--note", "schedule moved", "--json",
        )
        assert corrected.exit_code == 0, corrected.output
        payload = json.loads(corrected.output)
        new_id = payload["record"]["id"]
        assert payload["record"]["text"] == "Ship alpha in April"
        assert payload["record"]["meta"]["corrected_from"] == record_id

        inspected = _json(
            _invoke(isolated_home, "context", "inspect", record_id, "--json")
        )
        assert inspected["record"]["status"] == "superseded"
        assert inspected["lifecycle"]["superseded_by"] == new_id
        assert {item["id"] for item in inspected["history"]} == {record_id, new_id}
        assert "memory forget" in inspected["lifecycle"]["deletion"]

    def test_approve_and_irrelevant(self, isolated_home) -> None:
        inferred = _invoke(
            isolated_home, "context", "remember",
            "Probably prefers weekly demos",
            "-c", "preference", "-p", "alpha",
            "--provenance", "unverified_inference", "--json",
        )
        assert inferred.exit_code == 0, inferred.output
        inferred_id = json.loads(inferred.output)["record"]["id"]

        excluded = _json(
            _invoke(
                isolated_home, "context", "search", "weekly demos",
                "-p", "alpha", "--authoritative-only", "--json",
            )
        )
        assert excluded["count"] == 0
        assert excluded["dropped_by_authority"] >= 1 or excluded["withheld"] >= 1

        approved = _json(
            _invoke(
                isolated_home, "context", "approve", inferred_id,
                "--note", "confirmed", "--json",
            )
        )
        assert approved["record"]["provenance"] == "user_approved"
        assert approved["record"]["authoritative"] is True

        sentinel = _invoke(
            isolated_home, "context", "remember",
            "Old note to retire", "-c", "knowledge", "-p", "alpha", "--json",
        )
        sentinel_id = json.loads(sentinel.output)["record"]["id"]
        marked = _json(
            _invoke(
                isolated_home, "context", "irrelevant", sentinel_id,
                "--reason", "no longer needed", "--json",
            )
        )
        assert marked["record"]["status"] == "superseded"
        assert marked["record"]["meta"]["irrelevant"] is True

    def test_stale_listing_and_search_never_dump_everything(self, isolated_home) -> None:
        for index in range(4):
            _invoke(
                isolated_home, "context", "remember",
                f"Alpha release checklist item {index}", "-c", "knowledge", "-p", "alpha",
            )
        _invoke(
            isolated_home, "context", "remember",
            "Completely unrelated gardening note", "-c", "knowledge", "-p", "alpha",
        )
        search = _json(
            _invoke(
                isolated_home, "context", "search", "release checklist",
                "-p", "alpha", "--limit", "2", "--json",
            )
        )
        assert search["count"] == 2
        assert search["dropped_by_budget"] >= 2
        assert all("release checklist" in item["text"] for item in search["items"])


class TestTaskCliContextIntegration:
    def test_task_plan_and_run_with_context(self, isolated_home) -> None:
        added = _invoke(
            isolated_home, "context", "remember",
            "Verify arithmetic checks for alpha", "-c", "goal", "-p", "alpha",
            "--json",
        )
        assert added.exit_code == 0, added.output
        goal_id = json.loads(added.output)["record"]["id"]

        plan_json = json.dumps(
            {
                "goal": "Verify arithmetic checks for alpha",
                "actions": [
                    {
                        "action_id": "a1",
                        "tool": "calculator",
                        "arguments": {"expression": "7*6"},
                        "description": "arithmetic check",
                    }
                ],
            }
        )
        planned = _invoke(
            isolated_home, "task", "plan",
            "--plan", plan_json,
            "--id", "ctx-task", "--project", "alpha", "--context", "--json",
        )
        assert planned.exit_code == 0, planned.output
        bundle = json.loads(planned.output)
        assert bundle["task_id"] == "ctx-task"
        assert goal_id in [ref["id"] for ref in bundle["context_refs"]]

        ran = _invoke(
            isolated_home, "task", "run", "ctx-task", "--context", "--json"
        )
        assert ran.exit_code == 0, ran.output
        done = json.loads(ran.output)
        assert done["state"] == "COMPLETED"
        assert done["receipts"][0]["evidence_refs"]["context_refs"]
        assert goal_id in done["receipts"][0]["evidence_refs"]["context_refs"]

        project = _json(
            _invoke(isolated_home, "context", "project", "alpha", "--json")
        )
        assert [t["task_id"] for t in project["tasks"]] == ["ctx-task"]
        assert [t["task_id"] for t in project["verified_progress"]] == ["ctx-task"]
        status = _json(_invoke(isolated_home, "context", "status", "--json"))
        assert status["tasks"]["completed"] == 1
        assert status["tasks"]["by_state"]["COMPLETED"] == 1
