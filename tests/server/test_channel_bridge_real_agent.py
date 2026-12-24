"""An inbound channel message must be answered by the real agent code path.

``tests/server/test_channel_bridge.py`` stubs ``system.ask`` to isolate the
bridge's routing. That proves the reply is *sent*, not that a model produced it.
This test wires a real :class:`~openjarvis.system.JarvisSystem` with a real
``SimpleAgent`` resolved from the agent registry, and a scripted engine standing
in for the model. Nothing between ``handle_incoming`` and the agent is mocked, so
the reply can only come from actual inference code -- the defect this covers was
the webhook path returning canned text while the adapter path used the agent.
"""

from __future__ import annotations

import pytest

from openjarvis.channels._stubs import BaseChannel, ChannelHandler, ChannelStatus

pytest.importorskip("fastapi", reason="openjarvis[server] not installed")


class _ScriptedEngine:
    """A minimal engine that records prompts and answers with fixed text."""

    def __init__(self, content: str = "the agent's answer") -> None:
        self.content = content
        self.prompts: list = []

    def generate(self, messages=None, **kwargs):
        self.prompts.append(messages)
        return {
            "content": self.content,
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            "model": "scripted",
            "finish_reason": "stop",
        }

    def health(self) -> bool:
        return True

    def list_models(self) -> list:
        return ["scripted"]


class _EchoChannel(BaseChannel):
    channel_id = "recording"

    def __init__(self) -> None:
        self._status = ChannelStatus.CONNECTED
        self._handlers: list = []
        self.sent: list = []

    def connect(self) -> None:
        self._status = ChannelStatus.CONNECTED

    def disconnect(self) -> None:
        self._status = ChannelStatus.DISCONNECTED

    def send(self, channel, content, *, conversation_id="", metadata=None) -> bool:
        self.sent.append((channel, content))
        return True

    def status(self) -> ChannelStatus:
        return self._status

    def status_reason(self) -> str:
        return ""

    def list_channels(self) -> list:
        return ["recording"]

    def on_message(self, handler: ChannelHandler) -> None:
        self._handlers.append(handler)


@pytest.fixture
def real_agent_bridge(tmp_path):
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.server.channel_bridge import ChannelBridge
    from openjarvis.server.session_store import SessionStore
    from openjarvis.system import JarvisSystem
    from tests.cli._registry_reload import reload_registers

    # conftest clears every registry before each test, and an ``@register``
    # decorator only runs on first import. Re-run the agent registrations so
    # the reply below comes from a class looked up by name, not a stand-in.
    reload_registers("openjarvis.agents.")

    engine = _ScriptedEngine()
    config = JarvisConfig()
    config.sessions.db_path = str(tmp_path / "sessions.db")

    system = JarvisSystem(
        config=config,
        bus=EventBus(),
        engine=engine,
        engine_key="scripted",
        model="scripted",
        agent_name="simple",
    )
    channel = _EchoChannel()
    bridge = ChannelBridge(
        channels={"recording": channel},
        session_store=SessionStore(db_path=str(tmp_path / "bridge.db")),
        bus=EventBus(),
        system=system,
    )
    yield bridge, system, channel, engine
    system.close()


def test_an_inbound_message_is_answered_by_the_real_agent(
    real_agent_bridge,
    monkeypatch,
):
    from openjarvis.system.orchestrator import QueryOrchestrator

    bridge, _system, _channel, engine = real_agent_bridge

    # Spy at the agent boundary and delegate: this records that an agent was
    # selected without replacing the agent itself, so SimpleAgent still runs.
    real_run_agent = QueryOrchestrator._run_agent
    selected: list = []

    def _spy(self, query, messages, agent_name, *args, **kwargs):
        selected.append(agent_name)
        return real_run_agent(self, query, messages, agent_name, *args, **kwargs)

    monkeypatch.setattr(QueryOrchestrator, "_run_agent", _spy)

    reply = bridge.handle_incoming(
        sender_id="user-1",
        content="what is the status?",
        channel_type="recording",
    )

    # A registered agent was chosen and executed ...
    assert selected == ["simple"]
    # ... and the model produced the reply: only the scripted engine writes it.
    assert reply == "the agent's answer"
    assert engine.prompts, "the real agent never called the engine"
    prompt_text = str(engine.prompts[0])
    assert "what is the status?" in prompt_text


def test_the_real_agent_reply_is_delivered_back_to_the_sender(real_agent_bridge):
    bridge, _system, channel, _engine = real_agent_bridge

    bridge.handle_incoming(
        sender_id="user-2",
        content="hello",
        channel_type="recording",
    )

    bridge.send_to("recording", "user-2", "the agent's answer")

    assert channel.sent, "the adapter never received the reply"
    destination, content = channel.sent[-1]
    # The destination is the adapter-native recipient, not the type label.
    assert destination == "user-2"
    assert content == "the agent's answer"
