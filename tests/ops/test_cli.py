"""``jarvis ops`` CLI tests against a real isolated OPENJARVIS_HOME."""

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
        "tasks_db": tasks_db,
        "scheduler_db": scheduler_db,
        "allowed": allowed,
    }


def _ops(ctx, *args: str, input: str | None = None):
    return CliRunner().invoke(
        cli,
        [
            "ops",
            *args,
            "--db",
            str(ctx["tasks_db"]),
            "--scheduler-db",
            str(ctx["scheduler_db"]),
        ],
        env=ctx["env"],
        input=input,
    )


def _ctx(ctx, *args: str):
    return CliRunner().invoke(cli, ["context", *args], env=ctx["env"])


def _task(ctx, *args: str):
    return CliRunner().invoke(
        cli, ["task", *args, "--db", str(ctx["tasks_db"])], env=ctx["env"]
    )


def _json(result, expected_code: int = 0) -> dict:
    assert result.exit_code == expected_code, result.output
    return json.loads(result.output)


def _write_plan(ctx, name: str, target: Path, content: str = "cli body") -> Path:
    plan = ctx["tmp_path"] / f"{name}.json"
    plan.write_text(
        json.dumps(
            {
                "actions": [
                    {
                        "action_id": "a1",
                        "tool": "file_write",
                        "arguments": {"path": str(target), "content": content},
                        "description": f"write {target.name}",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return plan


class TestOpsCliSurface:
    def test_help_lists_commands(self, cli_env) -> None:
        result = CliRunner().invoke(cli, ["ops", "--help"], env=cli_env["env"])
        assert result.exit_code == 0, result.output
        for name in (
            "status",
            "overview",
            "projects",
            "project",
            "blockers",
            "approvals",
            "approve",
            "reject",
            "prepare",
            "recommendations",
            "briefing",
            "schedule",
        ):
            assert name in result.output
        root = CliRunner().invoke(cli, ["--help"], env=cli_env["env"])
        assert root.exit_code == 0
        assert "ops" in root.output

    def test_empty_status_and_schedule_status_are_truthful(self, cli_env) -> None:
        status = _json(_ops(cli_env, "status", "--json"))
        assert status["kind"] == "operations_center"
        assert status["overall"]["status"] == "Unknown"
        assert status["counts"]["projects"] == 0
        assert status["deterministic"] is True
        assert status["llm_used"] is False
        assert status["read_only"] is True
        assert status["scheduler"]["enabled"] is False
        assert not cli_env["scheduler_db"].exists()
        assert not (cli_env["home"] / "config.toml").exists()

        human = _ops(cli_env, "status")
        assert human.exit_code == 0, human.output
        assert "Overall: Unknown" in human.output
        assert "llm_used=False" in human.output

        alias = _json(_ops(cli_env, "overview", "--json"))
        assert alias["overall"]["status"] == "Unknown"

        sched = _json(_ops(cli_env, "schedule", "status", "--json"))
        assert sched["enabled"] is False
        assert sched["available"] is False
        assert not cli_env["scheduler_db"].exists()


class TestOpsCliWorkflow:
    def test_real_records_approval_blocker_briefing_and_draft(self, cli_env) -> None:
        remembered = _ctx(
            cli_env,
            "remember",
            "Ship alpha release checklist",
            "-c",
            "goal",
            "-p",
            "alpha",
            "--json",
        )
        assert remembered.exit_code == 0, remembered.output
        goal_id = json.loads(remembered.output)["record"]["id"]

        blocker = _ctx(
            cli_env,
            "remember",
            "Waiting on legal review",
            "-c",
            "blocker",
            "-p",
            "beta",
            "--json",
        )
        assert blocker.exit_code == 0, blocker.output

        target = cli_env["allowed"] / "alpha.txt"
        plan = _write_plan(cli_env, "write-alpha", target)
        planned = _task(
            cli_env,
            "plan",
            "Write alpha release file",
            "--project",
            "alpha",
            "--context",
            "--plan",
            str(plan),
            "--json",
        )
        plan_payload = _json(planned)
        task_id = plan_payload["task_id"]
        assert plan_payload["state"] == "APPROVAL_REQUIRED"
        assert not target.exists()

        # Operations Center shows real project data, blockers and approvals.
        status = _json(_ops(cli_env, "status", "--json"))
        by_slug = {item["slug"]: item for item in status["projects"]}
        assert by_slug["alpha"]["status"] == "Needs attention"
        assert by_slug["alpha"]["pending_approvals"] == 1
        assert by_slug["beta"]["status"] == "Blocked"
        assert status["counts"]["pending_approvals"] == 1
        assert status["blockers"]["confirmed_blockers"]
        pending = status["pending_approvals"][0]
        assert pending["task"]["task_id"] == task_id
        assert pending["action"]["arguments"] == {
            "path": str(target),
            "content": "cli body",
        }

        projects = _json(_ops(cli_env, "projects", "--json"))
        assert projects["count"] >= 2
        project_detail = _json(_ops(cli_env, "project", "alpha", "--json"))
        assert project_detail["status"] == "Needs attention"
        assert project_detail["recommendations"]
        assert project_detail["tasks"][0]["task_id"] == task_id

        blockers = _json(_ops(cli_env, "blockers", "--json"))
        kinds = {item["kind"] for item in blockers["confirmed_blockers"]}
        assert {"pending_approval", "blocker_record"} <= kinds
        assert blockers["counts"]["confirmed_blockers"] == len(blockers["confirmed_blockers"])

        approvals = _json(_ops(cli_env, "approvals", "--json"))
        assert approvals["counts"]["pending"] == 1
        assert approvals["pending"][0]["action"]["binding"] == plan_payload["actions"][0]["binding"]
        assert approvals["pending"][0]["risk"]["level"] == "high"
        assert approvals["pending"][0]["action"]["arguments"]["path"] == str(target)
        assert approvals["auto_approve_enabled"] is False
        assert approvals["auto_execute_enabled"] is False

        approvals_human = _ops(cli_env, "approvals")
        assert approvals_human.exit_code == 0, approvals_human.output
        assert "PENDING (1)" in approvals_human.output
        assert "Exact arguments" in approvals_human.output
        assert task_id in approvals_human.output

        # Daily briefing from the real records, labelled and deterministic.
        briefing = _json(_ops(cli_env, "briefing", "--json"))
        assert briefing["deterministic"] is True
        assert briefing["llm_used"] is False
        assert briefing["summary"]["overall_status"] == "Blocked"
        assert briefing["pending_approvals"][0]["task"]["task_id"] == task_id
        assert briefing["verified_progress"] == []
        assert {item["kind"] for item in briefing["confirmed_blockers"]} >= {
            "pending_approval",
            "blocker_record",
        }
        assert all(
            item["classification"] == "recommendation" and item["rationale"] and item["evidence"]
            for item in briefing["recommended_next_actions"]
        )
        human_briefing = _ops(cli_env, "briefing")
        assert human_briefing.exit_code == 0, human_briefing.output
        assert "VERIFIED PROGRESS (verified_fact)" in human_briefing.output
        assert "PENDING APPROVALS" in human_briefing.output
        assert "CONFIRMED BLOCKERS (verified_fact)" in human_briefing.output
        assert "RECOMMENDED NEXT ACTIONS" in human_briefing.output
        assert "UNKNOWNS (not filled in by inference)" in human_briefing.output

        recs = _json(_ops(cli_env, "recommendations", "--json"))
        assert recs["auto_executed"] is False
        assert recs["llm_used"] is False
        assert recs["recommendations"]

        # Prepare a draft from a recommendation: unexecuted until authorization.
        draft_target = cli_env["allowed"] / "draft.txt"
        draft_plan = _write_plan(cli_env, "draft-plan", draft_target, "draft content")
        draft = _json(
            _ops(
                cli_env,
                "prepare",
                "Prepare alpha draft artifact",
                "--project",
                "alpha",
                "--plan",
                str(draft_plan),
                "--rationale",
                "From recommended next action",
                "--source-recommendation",
                "rec-1",
                "--json",
            )
        )
        draft_id = draft["task_id"]
        assert draft["execution"] == "NOT_EXECUTED"
        assert draft["auto_executed"] is False
        assert draft["requires_user_authorization"] is True
        assert draft["llm_used"] is False
        assert draft["state"] == "APPROVAL_REQUIRED"
        assert goal_id in [ref["id"] for ref in draft["context_refs"]]
        assert draft["pending_approvals"][0]["arguments"]["path"] == str(draft_target)
        assert not draft_target.exists()

        human_prepare = _ops(
            cli_env,
            "prepare",
            "calculate 3+4",
            "--project",
            "alpha",
        )
        assert human_prepare.exit_code == 0, human_prepare.output
        assert "DRAFT PREPARED (NOT EXECUTED)" in human_prepare.output
        assert "auto_executed=False" in human_prepare.output

        # Explicit approval through ops delegates to Mission 11 but never runs.
        approved = _json(
            _ops(
                cli_env,
                "approve",
                draft_id,
                "--action",
                "a1",
                "--reason",
                "looks right",
                "--json",
            )
        )
        assert approved["decision"] == "approved"
        assert approved["execution"] == "NOT_EXECUTED"
        assert approved["auto_executed"] is False
        assert approved["task"]["state"] == "APPROVED"
        assert not draft_target.exists()
        status_after_approve = _json(_ops(cli_env, "status", "--json"))
        assert status_after_approve["approval_counts"]["approved"] == 1
        assert status_after_approve["approval_counts"]["pending"] == 1
        approved_items = _json(_ops(cli_env, "approvals", "--json"))["approved"]
        assert any(
            item["task"]["task_id"] == draft_id and item["approval_state"] == "approved"
            for item in approved_items
        )

        # Reject the pending alpha task via ops; nothing executes.
        rejected = _json(
            _ops(
                cli_env,
                "reject",
                task_id,
                "--action",
                "a1",
                "--reason",
                "not now",
                "--json",
            )
        )
        assert rejected["decision"] == "rejected"
        assert rejected["execution"] == "NOT_EXECUTED"
        assert rejected["task"]["state"] == "FAILED"
        assert not target.exists()
        rejected_items = _json(_ops(cli_env, "approvals", "--json"))["rejected"]
        assert any(item["task"]["task_id"] == task_id for item in rejected_items)

        # Only explicit Mission 11 authorization executes the approved draft.
        run_result = _task(
            cli_env, "run", draft_id, "--allow-dir", str(cli_env["allowed"]), "--json"
        )
        assert run_result.exit_code == 0, run_result.output
        run_payload = json.loads(run_result.output)
        assert run_payload["state"] == "COMPLETED"
        assert draft_target.read_text(encoding="utf-8") == "draft content"

        final_status = _json(_ops(cli_env, "status", "--json"))
        assert final_status["approval_counts"]["pending"] == 0
        assert final_status["approval_counts"]["approved"] == 1
        assert final_status["approval_counts"]["rejected"] == 1
        assert final_status["counts"]["verified_progress"] >= 1
        final_briefing = _json(_ops(cli_env, "briefing", "--json"))
        assert any(
            item["task_id"] == draft_id for item in final_briefing["verified_progress"]
        )

    def test_approve_and_reject_errors_exit_nonzero(self, cli_env) -> None:
        missing = _ops(cli_env, "approve", "nope", "--action", "a1")
        assert missing.exit_code != 0
        assert "not found" in missing.output.lower()

        target = cli_env["allowed"] / "err.txt"
        plan = _write_plan(cli_env, "err-plan", target)
        planned = _json(
            _task(
                cli_env,
                "plan",
                "Write err file",
                "--project",
                "alpha",
                "--plan",
                str(plan),
                "--json",
            )
        )
        task_id = planned["task_id"]
        rejected = _json(_ops(cli_env, "reject", task_id, "--action", "a1", "--json"))
        assert rejected["task"]["state"] == "FAILED"
        again = _ops(cli_env, "approve", task_id, "--action", "a1")
        assert again.exit_code != 0
        assert not target.exists()


class TestOpsCliSchedule:
    def test_enable_duplicate_status_run_and_disable(self, cli_env) -> None:
        before = _ops(cli_env, "schedule", "status")
        assert before.exit_code == 0, before.output
        assert "enabled=False" in before.output
        assert not cli_env["scheduler_db"].exists()

        enabled = _json(
            _ops(
                cli_env,
                "schedule",
                "enable",
                "--cron",
                "15 6 * * *",
                "--timezone",
                "Europe/Berlin",
                "--project",
                "alpha",
                "--json",
            )
        )
        schedule_id = enabled["schedule"]["id"]
        assert enabled["enabled"] is True
        assert enabled["schedule"]["schedule_value"] == "15 6 * * *"
        assert enabled["schedule"]["timezone"] == "Europe/Berlin"
        assert enabled["schedule"]["project"] == "alpha"
        assert enabled["schedule"]["next_run"]
        assert cli_env["scheduler_db"].exists()
        assert not (cli_env["home"] / "config.toml").exists()

        duplicate = _ops(
            cli_env,
            "schedule",
            "enable",
            "--cron",
            "0 7 * * *",
            "--timezone",
            "UTC",
        )
        assert duplicate.exit_code != 0
        assert "already exists" in duplicate.output

        replaced = _json(
            _ops(
                cli_env,
                "schedule",
                "enable",
                "--cron",
                "0 7 * * *",
                "--timezone",
                "UTC",
                "--replace",
                "--json",
            )
        )
        assert replaced["replaced"] is True
        assert replaced["schedule"]["id"] != schedule_id

        status = _json(_ops(cli_env, "schedule", "status", "--json"))
        assert status["enabled"] is True
        assert status["active_count"] == 1
        assert status["cancelled_count"] == 1
        active = next(s for s in status["schedules"] if s["status"] == "active")
        assert active["schedule_value"] == "0 7 * * *"
        assert active["timezone"] == "UTC"
        assert active["local_handler"] is True

        status_human = _ops(cli_env, "schedule", "status")
        assert status_human.exit_code == 0, status_human.output
        assert "enabled=True" in status_human.output

        run = _json(_ops(cli_env, "schedule", "run", "--json"))
        assert run["kind"] == "daily_briefing"
        assert run["deterministic"] is True
        assert run["llm_used"] is False
        assert run["schedule"]["enabled"] is True

        disabled = _json(_ops(cli_env, "schedule", "disable", "--json"))
        assert disabled["disabled"] is True
        assert len(disabled["cancelled_ids"]) == 1
        after = _json(_ops(cli_env, "schedule", "status", "--json"))
        assert after["enabled"] is False
        assert after["active_count"] == 0

    def test_schedule_enable_validation_errors(self, cli_env) -> None:
        bad_cron = _ops(cli_env, "schedule", "enable", "--cron", "nope")
        assert bad_cron.exit_code != 0
        assert "cron" in bad_cron.output.lower() or "invalid" in bad_cron.output.lower()
        bad_tz = _ops(
            cli_env,
            "schedule",
            "enable",
            "--cron",
            "0 8 * * *",
            "--timezone",
            "Mars/Olympus",
        )
        assert bad_tz.exit_code != 0
        assert "timezone" in bad_tz.output.lower()
        assert not cli_env["scheduler_db"].exists()

    def test_prepare_validation_errors(self, cli_env) -> None:
        empty = _ops(cli_env, "prepare", "   ")
        assert empty.exit_code != 0
        bad_json = cli_env["tmp_path"] / "bad.json"
        bad_json.write_text("{not json", encoding="utf-8")
        bad = _ops(cli_env, "prepare", "Write x", "--plan", str(bad_json))
        assert bad.exit_code != 0
        assert "invalid" in bad.output.lower()
        # Nothing was created or executed.
        status = _json(_ops(cli_env, "status", "--json"))
        assert status["counts"]["tasks_total"] == 0
