"""Regression: `jarvis serve` must not leave the channel bridge unable to answer.

`ChannelBridge._handle_chat` consults only `deep_research_agent` and `system`;
it never consults `agent_manager`. `cli/serve.py` used to build the bridge with
`system=None`, so every inbound WhatsApp/Twilio/BlueBubbles/webhook message was
answered with the canned "Sorry, I couldn't process that right now." text even
though the server had a fully working `JarvisSystem` for the channel path.

These tests fail if the bridge is wired with `system=None` again.
"""

from __future__ import annotations

import importlib
from unittest.mock import MagicMock, patch

import pytest

from openjarvis.core.config import JarvisConfig

pytest.importorskip("fastapi", reason="openjarvis[server] not installed")
pytest.importorskip("uvicorn", reason="openjarvis[server] not installed")


CANNED = "Sorry, I couldn't process that right now."


def _run_serve_with_channel(tmp_path, monkeypatch):
    """Run `jarvis serve` against mocks and return the served ChannelBridge."""
    from click.testing import CliRunner

    from openjarvis.cli import cli
    from openjarvis.core.registry import MemoryRegistry
    from openjarvis.server.channel_bridge import ChannelBridge
    from openjarvis.system import JarvisSystem

    serve_mod = importlib.import_module("openjarvis.cli.serve")

    config = JarvisConfig()
    config.agent.tools = ""
    config.server.agent = "orchestrator"
    config.agent_manager.enabled = False
    config.sessions.enabled = True
    config.sessions.db_path = str(tmp_path / "sessions.db")
    config.memory.db_path = str(tmp_path / "memory.db")
    config.telemetry.enabled = False
    config.traces.enabled = False
    config.skills.enabled = False
    config.channel.enabled = True
    config.channel.default_channel = "test-channel"
    config.channel.default_agent = ""
    config.intelligence.default_model = "test-model"

    engine = MagicMock()
    engine.list_models.return_value = ["test-model"]
    engine.health.return_value = True
    engine.name = "mock"

    channel_backend = MagicMock(channel_id="test-channel")
    monkeypatch.setattr(MemoryRegistry, "contains", MagicMock(return_value=False))
    monkeypatch.setattr(serve_mod, "load_config", lambda *a, **k: config)
    monkeypatch.setattr(serve_mod, "inject_credentials", lambda: None)
    monkeypatch.setattr(serve_mod, "resolve_engine", lambda *a, **k: ("mock", engine))
    monkeypatch.setattr(serve_mod, "discover_engines", lambda *a, **k: {})
    monkeypatch.setattr(serve_mod, "discover_models", lambda *a, **k: {})
    monkeypatch.setattr(
        "openjarvis.system.builder.SystemBuilder._resolve_channel",
        lambda *args, **kwargs: channel_backend,
    )
    monkeypatch.setattr(JarvisSystem, "wire_channel", lambda self, channel: None)

    sec = MagicMock()
    sec.engine = engine
    sec.capability_policy = None
    sec.rate_limiter = None
    sec.audit_logger = None
    monkeypatch.setattr("openjarvis.security.setup_security", lambda *a, **k: sec)

    create_app = MagicMock(return_value=MagicMock())

    with (
        patch("openjarvis.server.app.create_app", create_app),
        patch("openjarvis.server.daemon.run_server", lambda *a, **k: None),
    ):
        result = CliRunner().invoke(cli, ["serve"], catch_exceptions=False)

    assert result.exit_code == 0, result.output
    served_bridge = create_app.call_args.kwargs["channel_bridge"]
    assert isinstance(served_bridge, ChannelBridge), (
        f"expected a ChannelBridge, got {type(served_bridge)!r}; "
        f"output was:\n{result.output}"
    )
    return served_bridge


def test_served_bridge_has_a_system_to_answer_with(tmp_path, monkeypatch):
    """The bridge must be given the channel JarvisSystem, not ``None``."""
    bridge = _run_serve_with_channel(tmp_path, monkeypatch)
    assert bridge._system is not None, (
        "ChannelBridge was built with system=None. `_handle_chat` falls through "
        "to the canned error for every inbound message, so no channel can answer."
    )


def test_served_bridge_answers_inbound_chat(tmp_path, monkeypatch):
    """Driving the served bridge with real wiring must not return the canned error."""
    bridge = _run_serve_with_channel(tmp_path, monkeypatch)

    bridge._system.ask = MagicMock(return_value={"content": "It is sunny."})

    reply = bridge.handle_incoming("+15551234567", "What is the weather?", "twilio")

    assert CANNED not in reply, f"inbound chat got the canned error: {reply!r}"
    assert reply == "It is sunny."
    bridge._system.ask.assert_called_once()
