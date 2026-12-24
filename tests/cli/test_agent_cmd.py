"""Tests for the ``jarvis agents`` CLI commands."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.events import EventBus, EventType


class TestAgentCmd:
    def test_agent_ask_shows_execution_and_verification_separately(self) -> None:
        mgr = MagicMock()
        mgr.get_agent.return_value = {"id": "agent-id"}
        mgr.list_messages.return_value = [
            {
                "direction": "agent_to_user",
                "content": "I verified that everything is complete.",
            }
        ]
        bus = EventBus()
        executor = MagicMock()
        executor._bus = bus

        def publish_tool_outcomes(agent_id):
            outcomes = [
                (True, "verified"),
                (True, "not_verified"),
                (True, "verification_failed"),
                (False, "verified"),
            ]
            for index, (success, status) in enumerate(outcomes):
                bus.publish(
                    EventType.TOOL_CALL_END,
                    {
                        "agent": agent_id,
                        "tool": f"tool_{index}",
                        "success": success,
                        "verification": {
                            "status": status,
                            "verifier": "test",
                            "evidence": {"matched": success},
                        },
                        "latency": 0.1,
                    },
                )

        executor.execute_tick.side_effect = publish_tool_outcomes
        with (
            patch("openjarvis.cli.agent_cmd._get_manager", return_value=mgr),
            patch(
                "openjarvis.cli.agent_cmd._get_scheduler_and_executor",
                return_value=(None, executor, None),
            ),
        ):
            result = CliRunner().invoke(
                cli,
                ["agents", "ask", "agent-id", "do something"],
            )

        assert result.exit_code == 0, result.output
        assert "Execution succeeded · verification: verified" in result.output
        assert "Execution succeeded · verification: not_verified" in result.output
        assert (
            "Execution succeeded · verification: verification_failed"
            in result.output
        )
        assert "Execution failed · verification: not_verified" in result.output
        assert "Agent: I verified that everything is complete." in result.output

    def test_agent_ask_requires_confirmation_by_default(self) -> None:
        mgr = MagicMock()
        mgr.get_agent.return_value = {"id": "agent-id"}
        mgr.list_messages.return_value = []
        executor = MagicMock()
        approvals = []

        def capture_confirmation(current_executor, _agent_id, _console):
            approvals.append(current_executor._confirm_callback("Approve tool?"))

        with (
            patch("openjarvis.cli.agent_cmd._get_manager", return_value=mgr),
            patch(
                "openjarvis.cli.agent_cmd._get_scheduler_and_executor",
                return_value=(None, executor, None),
            ),
            patch(
                "openjarvis.cli.agent_cmd._run_tick_with_live_trace",
                side_effect=capture_confirmation,
            ),
        ):
            result = CliRunner().invoke(
                cli,
                ["agents", "ask", "agent-id", "do something"],
                input="n\n",
            )

        assert result.exit_code == 0, result.output
        assert approvals == [False]

    def test_agent_ask_yes_flag_is_explicit_auto_approval(self) -> None:
        mgr = MagicMock()
        mgr.get_agent.return_value = {"id": "agent-id"}
        mgr.list_messages.return_value = []
        executor = MagicMock()
        approvals = []

        def capture_confirmation(current_executor, _agent_id, _console):
            approvals.append(current_executor._confirm_callback("Approve tool?"))

        with (
            patch("openjarvis.cli.agent_cmd._get_manager", return_value=mgr),
            patch(
                "openjarvis.cli.agent_cmd._get_scheduler_and_executor",
                return_value=(None, executor, None),
            ),
            patch(
                "openjarvis.cli.agent_cmd._run_tick_with_live_trace",
                side_effect=capture_confirmation,
            ),
        ):
            result = CliRunner().invoke(
                cli,
                ["agents", "ask", "--yes", "agent-id", "do something"],
            )

        assert result.exit_code == 0, result.output
        assert approvals == [True]

    def test_agent_list_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "list", "--help"])
        assert result.exit_code == 0

    def test_agent_list_error_with_markup_chars_does_not_crash(self) -> None:
        """Regression for #297.

        When ``_get_manager()`` (or anything in the body) raises an
        exception whose message contains Rich markup metacharacters like
        ``[...]``, the error handler must not re-parse that text as markup
        and blow up with a secondary MarkupError traceback. The command
        should print a clean one-line error instead.
        """
        # A message with bracketed text is what triggers the MarkupError
        # when fed to console.print() unescaped.
        boom = RuntimeError("DB locked at [/var/run/x] not a [valid] tag")
        with patch("openjarvis.cli.agent_cmd._get_manager", side_effect=boom):
            result = CliRunner().invoke(cli, ["agents", "list"])
        # No traceback / unhandled exception leaked through.
        assert result.exception is None, result.output
        # The raw message (brackets intact) is surfaced to the user.
        assert "DB locked at [/var/run/x] not a [valid] tag" in result.output

    def test_agent_list_status_without_style_renders_plain(self) -> None:
        """A status with no entry in the style map must not break the table.

        ``budget_exceeded`` and ``needs_attention`` are real agent statuses
        that have no style. The cell used to be built as ``[]status[/]``,
        which Rich rejects ("closing tag '[/]' ... has nothing to close"),
        so the whole listing failed as soon as one agent needed attention.
        """
        mgr = MagicMock()
        mgr.list_agents.return_value = [
            {
                "id": "a1",
                "name": "digest",
                "agent_type": "monitor_operative",
                "status": "budget_exceeded",
            },
            {
                "id": "a2",
                "name": "watcher",
                "agent_type": "monitor_operative",
                "status": "needs_attention",
            },
            {
                "id": "a3",
                "name": "idler",
                "agent_type": "monitor_operative",
                "status": "idle",
            },
        ]
        mgr.list_tasks.return_value = []
        mgr.list_channel_bindings.return_value = []
        with patch("openjarvis.cli.agent_cmd._get_manager", return_value=mgr):
            result = CliRunner().invoke(cli, ["agents", "list"])
        assert result.exception is None, result.output
        assert result.exit_code == 0
        assert "Error:" not in result.output
        for status in ("budget_exceeded", "needs_attention", "idle"):
            assert status in result.output

    def test_agent_info_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "info", "--help"])
        assert result.exit_code == 0

    def test_agent_group_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "--help"])
        assert result.exit_code == 0
        assert "list" in result.output
        assert "info" in result.output


class TestNewAgentCommands:
    def test_launch_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "launch", "--help"])
        assert result.exit_code == 0

    def test_start_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "start", "--help"])
        assert result.exit_code == 0

    def test_stop_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "stop", "--help"])
        assert result.exit_code == 0

    def test_run_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "run", "--help"])
        assert result.exit_code == 0

    def test_status_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "status", "--help"])
        assert result.exit_code == 0

    def test_logs_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "logs", "--help"])
        assert result.exit_code == 0

    def test_daemon_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "daemon", "--help"])
        assert result.exit_code == 0

    def test_watch_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "watch", "--help"])
        assert result.exit_code == 0

    def test_recover_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "recover", "--help"])
        assert result.exit_code == 0

    def test_errors_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "errors", "--help"])
        assert result.exit_code == 0

    def test_ask_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "ask", "--help"])
        assert result.exit_code == 0

    def test_instruct_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "instruct", "--help"])
        assert result.exit_code == 0

    def test_messages_help(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "messages", "--help"])
        assert result.exit_code == 0

    def test_agents_group_has_new_commands(self) -> None:
        result = CliRunner().invoke(cli, ["agents", "--help"])
        assert result.exit_code == 0
        cmds = (
            "launch",
            "start",
            "stop",
            "run",
            "status",
            "logs",
            "daemon",
            "watch",
            "recover",
            "errors",
            "ask",
            "instruct",
            "messages",
        )
        for cmd in cmds:
            assert cmd in result.output, f"Missing command: {cmd}"
