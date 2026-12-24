"""CLI tests for ``jarvis task`` using the real command group and real tools."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from openjarvis.cli import cli


def _text(result) -> str:
    output = result.output or ""
    stderr = getattr(result, "stderr", "") or ""
    return output + (stderr if stderr and stderr not in output else "")


def _invoke(*args: str, input: str | None = None):
    return CliRunner().invoke(cli, ["task", *args], input=input)


class TestTaskCliSurface:
    def test_group_and_subcommand_help(self) -> None:
        result = _invoke("--help")
        assert result.exit_code == 0, _text(result)
        for name in (
            "plan",
            "approve",
            "run",
            "status",
            "history",
            "receipt",
            "cancel",
        ):
            assert name in _text(result)
        root = CliRunner().invoke(cli, ["--help"])
        assert root.exit_code == 0
        assert "task" in _text(root)

    def test_plan_calculate_run_and_inspect_json(self, tmp_path: Path) -> None:
        db = tmp_path / "tasks.db"
        runner = CliRunner()
        planned = runner.invoke(
            cli,
            [
                "task",
                "plan",
                "calculate 6*7",
                "--id",
                "cli-calc",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert planned.exit_code == 0, _text(planned)
        plan_bundle = json.loads(planned.output)
        assert plan_bundle["task_id"] == "cli-calc"
        assert plan_bundle["state"] == "APPROVED"
        assert plan_bundle["actions"][0]["tool"] == "calculator"
        assert plan_bundle["receipts"] == []

        ran = runner.invoke(
            cli,
            ["task", "run", "cli-calc", "--db", str(db), "--json"],
        )
        assert ran.exit_code == 0, _text(ran)
        done = json.loads(ran.output)
        assert done["state"] == "COMPLETED"
        action = done["actions"][0]
        assert action["status"] == "SUCCEEDED"
        assert action["verification_status"] == "verified"
        assert "42" in done["receipts"][0]["execution"]["result_preview"]

        status = runner.invoke(
            cli, ["task", "status", "cli-calc", "--db", str(db), "--json"]
        )
        assert status.exit_code == 0, _text(status)
        assert json.loads(status.output)["state"] == "COMPLETED"

        duplicate = runner.invoke(
            cli, ["task", "run", "cli-calc", "--db", str(db), "--json"]
        )
        assert duplicate.exit_code != 0
        assert "duplicate execution refused" in _text(duplicate)

        history = runner.invoke(
            cli, ["task", "history", "--db", str(db), "--json"]
        )
        assert history.exit_code == 0, _text(history)
        rows = json.loads(history.output)
        assert [row["task_id"] for row in rows] == ["cli-calc"]

        alias = runner.invoke(cli, ["task", "list", "--db", str(db), "--json"])
        assert alias.exit_code == 0, _text(alias)
        assert json.loads(alias.output)[0]["task_id"] == "cli-calc"

        receipt = runner.invoke(
            cli,
            [
                "task",
                "receipt",
                "cli-calc",
                "--action",
                "a1",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert receipt.exit_code == 0, _text(receipt)
        payload = json.loads(receipt.output)
        assert payload["schema"] == "openjarvis.task_receipt.v1"
        operation_id = payload["evidence_refs"]["operation_id"]
        by_operation = runner.invoke(
            cli,
            [
                "task",
                "receipt",
                "--operation",
                operation_id,
                "--db",
                str(db),
                "--json",
            ],
        )
        assert by_operation.exit_code == 0, _text(by_operation)
        assert json.loads(by_operation.output)["action_id"] == "a1"

        human_status = runner.invoke(
            cli, ["task", "status", "cli-calc", "--db", str(db)]
        )
        assert human_status.exit_code == 0, _text(human_status)
        assert "Task cli-calc: COMPLETED" in _text(human_status)
        assert "verification=verified" in _text(human_status)
        assert "event " in _text(human_status)

    def test_approval_flow_shows_exact_action_and_writes_only_after_run(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "workspace"
        root.mkdir()
        target = root / "hello.txt"
        db = tmp_path / "tasks.db"
        runner = CliRunner()
        planned = runner.invoke(
            cli,
            [
                "task",
                "plan",
                f"write {target} with content: hello from task",
                "--id",
                "cli-write",
                "--db",
                str(db),
            ],
        )
        assert planned.exit_code == 0, _text(planned)
        output = _text(planned)
        assert "Task cli-write: APPROVAL_REQUIRED" in output
        assert "Approval required for:" in output
        arg_lines = [
            line.split("exact arguments:", 1)[1].strip()
            for line in output.splitlines()
            if "exact arguments:" in line
        ]
        assert arg_lines, output
        assert json.loads(arg_lines[0]) == {
            "path": str(target),
            "content": "hello from task",
            "create_dirs": True,
        }
        assert "--action a1" in output
        assert "file_write" in output
        assert not target.exists()

        refused = runner.invoke(
            cli,
            [
                "task",
                "run",
                "cli-write",
                "--db",
                str(db),
                "--allow-dir",
                str(root),
            ],
        )
        assert refused.exit_code != 0
        assert "awaiting approval" in _text(refused)
        assert not target.exists()

        approved = runner.invoke(
            cli,
            [
                "task",
                "approve",
                "cli-write",
                "--action",
                "a1",
                "--reason",
                "explicit approval",
                "--db",
                str(db),
            ],
        )
        assert approved.exit_code == 0, _text(approved)
        assert "Task cli-write: APPROVED" in _text(approved)
        assert "approval=approved" in _text(approved)
        assert not target.exists()

        ran = runner.invoke(
            cli,
            [
                "task",
                "run",
                "cli-write",
                "--db",
                str(db),
                "--allow-dir",
                str(root),
            ],
        )
        assert ran.exit_code == 0, _text(ran)
        assert "Task cli-write: COMPLETED" in _text(ran)
        assert target.read_text(encoding="utf-8") == "hello from task"
        assert "verification=verified" in _text(ran)

        receipt = runner.invoke(
            cli,
            [
                "task",
                "receipt",
                "cli-write",
                "--action",
                "a1",
                "--db",
                str(db),
            ],
        )
        assert receipt.exit_code == 0, _text(receipt)
        receipt_text = _text(receipt)
        assert "Verification: status=verified verified=True" in receipt_text
        assert "content_read_back_matched" in receipt_text
        assert "Approval: required=True status=approved" in receipt_text

    def test_rejection_and_cancel_paths(self, tmp_path: Path) -> None:
        root = tmp_path / "workspace"
        root.mkdir()
        target = root / "rejected.txt"
        db = tmp_path / "tasks.db"
        plan = json.dumps(
            {
                "goal": "write rejected",
                "actions": [
                    {
                        "id": "a1",
                        "tool": "file_write",
                        "arguments": {"path": str(target), "content": "no"},
                    }
                ],
            }
        )
        runner = CliRunner()
        planned = runner.invoke(
            cli,
            [
                "task",
                "plan",
                "--plan",
                plan,
                "--id",
                "cli-reject",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert planned.exit_code == 0, _text(planned)
        assert json.loads(planned.output)["state"] == "APPROVAL_REQUIRED"

        rejected = runner.invoke(
            cli,
            [
                "task",
                "approve",
                "cli-reject",
                "--action",
                "a1",
                "--reject",
                "--reason",
                "not allowed",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert rejected.exit_code == 0, _text(rejected)
        bundle = json.loads(rejected.output)
        assert bundle["state"] == "FAILED"
        assert bundle["actions"][0]["status"] == "REJECTED"
        assert bundle["actions"][0]["approval"]["reason"] == "not allowed"
        assert bundle["receipts"] == []
        assert not target.exists()

        run_rejected = runner.invoke(
            cli,
            [
                "task",
                "run",
                "cli-reject",
                "--db",
                str(db),
                "--allow-dir",
                str(root),
            ],
        )
        assert run_rejected.exit_code != 0
        assert "already FAILED" in _text(run_rejected)

        second = runner.invoke(
            cli,
            [
                "task",
                "plan",
                "--plan",
                plan,
                "--id",
                "cli-cancel",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert second.exit_code == 0, _text(second)
        cancelled = runner.invoke(
            cli,
            [
                "task",
                "cancel",
                "cli-cancel",
                "--reason",
                "changed my mind",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert cancelled.exit_code == 0, _text(cancelled)
        cancel_bundle = json.loads(cancelled.output)
        assert cancel_bundle["state"] == "CANCELLED"
        assert cancel_bundle["actions"][0]["status"] == "CANCELLED"
        assert cancel_bundle["actions"][0]["error"] == "changed my mind"

    def test_plan_from_file_and_stdin_and_invalid_plan_error(self, tmp_path: Path) -> None:
        db = tmp_path / "tasks.db"
        plan = {
            "goal": "think",
            "actions": [
                {"id": "a1", "tool": "think", "arguments": {"thought": "quiet"}}
            ],
        }
        plan_file = tmp_path / "plan.json"
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        runner = CliRunner()
        from_file = runner.invoke(
            cli,
            [
                "task",
                "plan",
                "--plan",
                str(plan_file),
                "--id",
                "cli-file-plan",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert from_file.exit_code == 0, _text(from_file)
        assert json.loads(from_file.output)["state"] == "APPROVED"

        from_stdin = runner.invoke(
            cli,
            [
                "task",
                "plan",
                "--plan",
                "-",
                "--id",
                "cli-stdin-plan",
                "--db",
                str(db),
                "--json",
            ],
            input=json.dumps(plan),
        )
        assert from_stdin.exit_code == 0, _text(from_stdin)
        assert json.loads(from_stdin.output)["goal"] == "think"

        invalid = runner.invoke(
            cli,
            [
                "task",
                "plan",
                "--plan",
                '{"actions":[]}',
                "--id",
                "cli-invalid",
                "--db",
                str(db),
            ],
        )
        assert invalid.exit_code != 0
        invalid_text = _text(invalid)
        assert "cli-invalid" in invalid_text
        assert "plan rejected" in invalid_text
        assert "at least one action" in invalid_text

        bad_json = runner.invoke(
            cli,
            ["task", "plan", "--plan", "{not json", "--db", str(db)],
        )
        assert bad_json.exit_code != 0
        assert "not valid JSON" in _text(bad_json)

        failed_status = runner.invoke(
            cli, ["task", "status", "cli-invalid", "--db", str(db), "--json"]
        )
        assert failed_status.exit_code == 0, _text(failed_status)
        assert json.loads(failed_status.output)["state"] == "FAILED"

    def test_partial_completion_exit_code_and_history_filter(self, tmp_path: Path) -> None:
        root = tmp_path / "workspace"
        root.mkdir()
        target = root / "not-written.txt"
        db = tmp_path / "tasks.db"
        plan = {
            "goal": "partial",
            "actions": [
                {"id": "calc", "tool": "calculator", "arguments": {"expression": "5+5"}},
                {
                    "id": "write",
                    "tool": "file_write",
                    "arguments": {"path": str(target), "content": "no"},
                },
            ],
        }
        runner = CliRunner()
        planned = runner.invoke(
            cli,
            [
                "task",
                "plan",
                "--plan",
                json.dumps(plan),
                "--id",
                "cli-partial",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert planned.exit_code == 0, _text(planned)
        approved = runner.invoke(
            cli,
            [
                "task",
                "approve",
                "cli-partial",
                "--action",
                "write",
                "--reject",
                "--reason",
                "not this time",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert approved.exit_code == 0, _text(approved)
        assert json.loads(approved.output)["state"] == "APPROVED"

        ran = runner.invoke(
            cli,
            [
                "task",
                "run",
                "cli-partial",
                "--db",
                str(db),
                "--allow-dir",
                str(root),
                "--json",
            ],
        )
        assert ran.exit_code == 3, _text(ran)
        done = json.loads(ran.output)
        assert done["state"] == "PARTIALLY_COMPLETED"
        assert done["summary"]["succeeded"] == 1
        assert done["summary"]["failed"] == 1
        assert not target.exists()

        filtered = runner.invoke(
            cli,
            [
                "task",
                "history",
                "--status",
                "PARTIALLY_COMPLETED",
                "--db",
                str(db),
                "--json",
            ],
        )
        assert filtered.exit_code == 0, _text(filtered)
        assert [row["task_id"] for row in json.loads(filtered.output)] == ["cli-partial"]
        empty = runner.invoke(
            cli,
            ["task", "history", "--status", "COMPLETED", "--db", str(db)],
        )
        assert empty.exit_code == 0
        assert "No matching tasks." in _text(empty)

    def test_missing_task_errors_are_nonzero(self, tmp_path: Path) -> None:
        db = tmp_path / "tasks.db"
        for args in (
            ["task", "status", "missing", "--db", str(db)],
            ["task", "run", "missing", "--db", str(db)],
            ["task", "cancel", "missing", "--db", str(db)],
            ["task", "receipt", "missing", "--db", str(db)],
            ["task", "approve", "missing", "--db", str(db)],
        ):
            result = CliRunner().invoke(cli, args)
            assert result.exit_code != 0, (args, _text(result))
            assert "not found" in _text(result) or "receipt" in _text(result)
