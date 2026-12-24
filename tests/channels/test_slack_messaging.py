"""Tests for Slack messaging channel — Socket Mode binding and message handling."""

from __future__ import annotations

import sys
import types
from contextlib import contextmanager
from unittest.mock import MagicMock, patch


@contextmanager
def _fake_slack_sdk():
    """Make ``from slack_sdk.socket_mode import SocketModeClient`` succeed.

    ``slack_sdk`` is not installed on every host that runs this suite. Patching
    only ``_socket_mode_loop`` was not enough: ``connect()`` imports the SDK
    first, and that import failing is itself one of the send-only cases.
    """
    sdk = types.ModuleType("slack_sdk")
    socket_mode = types.ModuleType("slack_sdk.socket_mode")
    socket_mode.SocketModeClient = MagicMock()
    web = types.ModuleType("slack_sdk.web")
    web.WebClient = MagicMock()
    modules = {
        "slack_sdk": sdk,
        "slack_sdk.socket_mode": socket_mode,
        "slack_sdk.web": web,
    }
    with patch.dict(sys.modules, modules):
        yield


def test_slack_channel_connect_with_tokens() -> None:
    """CONNECTED requires the Socket Mode client to have connected."""
    from openjarvis.channels._stubs import ChannelStatus
    from openjarvis.channels.slack import SlackChannel

    ch = SlackChannel(
        bot_token="xoxb-test-token",
        app_token="xapp-test-token",
    )

    def _fake_loop() -> None:
        # Mirrors what the real loop does after client.connect() returns.
        ch._ready_event.set()
        ch._status = ChannelStatus.CONNECTED
        ch._status_reason = ""

    # Mock the listener and the SDK import to avoid a real connection.
    with (
        _fake_slack_sdk(),
        patch(
            "openjarvis.channels.slack.SlackChannel._socket_mode_loop",
            side_effect=_fake_loop,
        ),
    ):
        ch.connect()

    assert ch.status() == ChannelStatus.CONNECTED
    assert ch.status_reason() == ""


def test_slack_channel_without_a_handshake_is_degraded() -> None:
    """A listener thread that never confirms a connection is not CONNECTED."""
    from openjarvis.channels._stubs import ChannelStatus
    from openjarvis.channels.slack import SlackChannel

    ch = SlackChannel(
        bot_token="xoxb-test-token",
        app_token="xapp-test-token",
    )
    ch._HANDSHAKE_TIMEOUT = 0.1

    with (
        _fake_slack_sdk(),
        patch("openjarvis.channels.slack.SlackChannel._socket_mode_loop"),
    ):
        ch.connect()

    assert ch.status() == ChannelStatus.DEGRADED
    assert "confirm" in ch.status_reason().lower()


def test_slack_channel_send_only_without_app_token() -> None:
    """A bot token alone can post, but Socket Mode needs an app token."""
    from openjarvis.channels.slack import SlackChannel

    ch = SlackChannel(bot_token="xoxb-test-token")
    with _fake_slack_sdk():
        ch.connect()

    from openjarvis.channels._stubs import ChannelStatus

    # CONNECTED used to be reported here, which told the status command that
    # incoming messages were being received when no listener existed.
    assert ch.status() == ChannelStatus.SEND_ONLY
    assert ch._listener_thread is None  # No Socket Mode listener
    assert "app_token" in ch.status_reason()


def test_slack_channel_send_only_without_the_sdk() -> None:
    """No slack-sdk: outbound still works over HTTP, inbound does not."""
    from openjarvis.channels.slack import SlackChannel

    ch = SlackChannel(bot_token="xoxb-test-token", app_token="xapp-test-token")
    with patch.dict(sys.modules, {"slack_sdk": None}):
        ch.connect()

    from openjarvis.channels._stubs import ChannelStatus

    assert ch.status() == ChannelStatus.SEND_ONLY
    assert "slack-sdk" in ch.status_reason()


def test_slack_channel_no_token_errors() -> None:
    """SlackChannel without any token enters error state."""
    from openjarvis.channels.slack import SlackChannel

    ch = SlackChannel()
    ch.connect()

    from openjarvis.channels._stubs import ChannelStatus

    assert ch.status() == ChannelStatus.ERROR
    assert "token" in ch.status_reason()
