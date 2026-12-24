"""Tests for the ``jarvis channel`` CLI commands."""

from __future__ import annotations

import re
from unittest import mock

from click.testing import CliRunner

from openjarvis.channels._stubs import ChannelStatus
from openjarvis.cli import cli


def _patch_channel(
    list_channels=None,
    send_return=True,
    status_return=ChannelStatus.DISCONNECTED,
):
    """Return patches for load_config and _get_channel."""
    cfg = mock.MagicMock()
    cfg.channel.default_channel = ""

    bridge_instance = mock.MagicMock()
    bridge_instance.list_channels.return_value = list_channels or []
    bridge_instance.send.return_value = send_return
    bridge_instance.status.return_value = status_return
    # ``status --probe`` calls BaseChannel.probe(), which closes the connection
    # afterwards and keeps the observed state in last_probe().
    bridge_instance.probe.return_value = status_return
    bridge_instance.last_probe.return_value = {}

    config_patch = mock.patch(
        "openjarvis.core.config.load_config",
        return_value=cfg,
    )
    get_channel_patch = mock.patch(
        "openjarvis.cli.channel_cmd._get_channel",
        return_value=bridge_instance,
    )
    return config_patch, get_channel_patch, bridge_instance


class TestChannelHelp:
    def test_subcommands_in_help(self) -> None:
        result = CliRunner().invoke(cli, ["channel", "--help"])
        assert result.exit_code == 0
        assert "list" in result.output
        assert "send" in result.output
        assert "status" in result.output


class TestChannelList:
    def test_list_with_channels(self) -> None:
        config_p, getch_p, _ = _patch_channel(
            list_channels=["slack", "discord"],
        )
        with config_p, getch_p:
            result = CliRunner().invoke(cli, ["channel", "list"])
        assert result.exit_code == 0
        assert "slack" in result.output
        assert "discord" in result.output

    def test_list_no_channels(self) -> None:
        config_p, getch_p, _ = _patch_channel(list_channels=[])
        with config_p, getch_p:
            result = CliRunner().invoke(cli, ["channel", "list"])
        assert result.exit_code == 0
        assert "No channels available" in result.output

    def test_list_connection_error(self) -> None:
        config_p, getch_p, inst = _patch_channel()
        inst.list_channels.side_effect = ConnectionError("refused")
        with config_p, getch_p:
            result = CliRunner().invoke(cli, ["channel", "list"])
        assert result.exit_code == 0
        assert "Failed" in result.output or "refused" in result.output


class TestChannelSend:
    def test_send_success(self) -> None:
        config_p, getch_p, _ = _patch_channel(send_return=True)
        with config_p, getch_p:
            result = CliRunner().invoke(
                cli,
                ["channel", "send", "slack", "Hello!"],
            )
        assert result.exit_code == 0
        assert "Message sent" in result.output

    def test_send_failure(self) -> None:
        config_p, getch_p, _ = _patch_channel(send_return=False)
        with config_p, getch_p:
            result = CliRunner().invoke(
                cli,
                ["channel", "send", "slack", "Hello!"],
            )
        assert result.exit_code == 0
        assert "Failed to send" in result.output


class TestChannelStatus:
    def test_status_shows_info(self) -> None:
        config_p, getch_p, _ = _patch_channel(
            status_return=ChannelStatus.DISCONNECTED,
        )
        with config_p, getch_p:
            result = CliRunner().invoke(cli, ["channel", "status"])
        assert result.exit_code == 0
        assert "disconnected" in result.output
        # A fresh adapter has never connected; that is not "the bot is
        # offline". The command says which one it is.
        assert "No connection is open in this process" in result.output

    def test_send_only_is_surfaced_with_its_reason(self) -> None:
        config_p, getch_p, bridge = _patch_channel(
            status_return=ChannelStatus.SEND_ONLY,
        )
        bridge.status_reason.return_value = (
            "discord.py is not installed, so replies can be sent but incoming "
            "messages are not received"
        )
        with config_p, getch_p:
            result = CliRunner().invoke(cli, ["channel", "status"])

        assert result.exit_code == 0
        assert "send_only" in result.output
        assert "discord.py is not installed" in result.output
        assert "no incoming messages are received" in result.output

    def test_error_shows_the_reason(self) -> None:
        config_p, getch_p, bridge = _patch_channel(
            status_return=ChannelStatus.ERROR,
        )
        bridge.status_reason.return_value = "no Slack bot token configured"
        with config_p, getch_p:
            result = CliRunner().invoke(cli, ["channel", "status"])

        assert "error" in result.output
        assert "no Slack bot token configured" in result.output

    def test_probe_reports_what_connecting_found(self) -> None:
        """Without --probe an adapter is never connected, so degraded states
        could never be surfaced. probe() connects, observes, then closes; the
        command reports the snapshot instead of the deliberate DISCONNECTED."""
        config_p, getch_p, bridge = _patch_channel()
        bridge.last_probe.return_value = {
            "status": "send_only",
            "reason": (
                "discord.py is not installed, so replies can be sent but "
                "incoming messages are not received"
            ),
        }

        with config_p, getch_p:
            result = CliRunner().invoke(cli, ["channel", "status", "--probe"])

        assert result.exit_code == 0
        assert "send_only" in result.output
        assert "discord.py is not installed" in result.output
        bridge.probe.assert_called_once()
        # probe() performs its own teardown; the command must not close twice.
        bridge.disconnect.assert_not_called()

    def test_probe_never_tracebacks_when_connect_raises(self) -> None:
        config_p, getch_p, bridge = _patch_channel()
        bridge.probe.side_effect = RuntimeError("port already in use")

        with config_p, getch_p:
            result = CliRunner().invoke(cli, ["channel", "status", "--probe"])

        assert result.exit_code == 0
        assert "Probe failed: port already in use" in result.output

    def test_probe_falls_back_to_connect_without_a_probe_method(self) -> None:
        """An adapter predating probe() is still probed via connect()."""
        config_p, getch_p, bridge = _patch_channel()
        del bridge.probe

        def fake_connect() -> None:
            bridge.status.return_value = ChannelStatus.SEND_ONLY

        bridge.connect.side_effect = fake_connect

        with config_p, getch_p:
            result = CliRunner().invoke(cli, ["channel", "status", "--probe"])

        assert result.exit_code == 0
        assert "send_only" in result.output
        bridge.connect.assert_called_once()
        bridge.disconnect.assert_called_once()


class TestChannelPair:
    _CODE = re.compile(r"([A-Z2-9]{4}-[A-Z2-9]{4})")

    def test_pair_issues_a_local_one_time_code(self) -> None:
        from openjarvis.core.paths import get_config_dir

        result = CliRunner().invoke(
            cli,
            ["channel", "pair", "--channel-type", "telegram", "--sender", "42"],
        )

        assert result.exit_code == 0, result.output
        assert "Pairing code:" in result.output
        match = self._CODE.search(result.output)
        assert match, result.output

        raw = (get_config_dir() / "channels" / "pairing.json").read_text(
            encoding="utf-8"
        )
        assert match.group(1).replace("-", "") not in raw

    def test_pair_requires_a_sender(self) -> None:
        result = CliRunner().invoke(
            cli, ["channel", "pair", "--channel-type", "telegram"]
        )
        assert result.exit_code != 0
        assert "sender" in result.output.lower()

    def test_pending_list_and_revoke_round_trip(self) -> None:
        from openjarvis.security.pairing import PairingStore

        store = PairingStore()
        issued = store.issue(channel_type="telegram", sender_id="42")

        pending = CliRunner().invoke(cli, ["channel", "pair", "--pending"])
        assert pending.exit_code == 0
        assert "42" in pending.output

        store.redeem(issued.code, channel_type="telegram", sender_id="42")
        listed = CliRunner().invoke(cli, ["channel", "pair", "--list"])
        assert listed.exit_code == 0
        assert "42" in listed.output

        revoked = CliRunner().invoke(
            cli,
            [
                "channel",
                "pair",
                "--channel-type",
                "telegram",
                "--sender",
                "42",
                "--revoke",
            ],
        )
        assert revoked.exit_code == 0
        assert "Revoked" in revoked.output
        assert PairingStore().is_paired("telegram", "42") is False
