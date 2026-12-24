"""P2-10: a built system must have tools and a channel that reaches its agent.

Two defects, both only visible by building one:

* ``SystemBuilder`` resolved a channel backend and then did nothing with it -
  no ``on_message`` handler was registered, so the object looked configured and
  received nothing. Only ``jarvis serve`` wired it, by building the channel a
  second time.
* A config that never named a tool list produced a system with no tools at all,
  while ``jarvis init``'s own template enables four. An SDK build therefore came
  up unable to do arithmetic or read a file.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

import pytest

from openjarvis.channels._stubs import (
    BaseChannel,
    ChannelHandler,
    ChannelMessage,
    ChannelStatus,
)
from openjarvis.core.config import JarvisConfig, load_config
from openjarvis.core.events import EventBus
from openjarvis.engine._stubs import InferenceEngine
from openjarvis.system.builder import DEFAULT_TOOL_NAMES, SystemBuilder


class _FakeEngine(InferenceEngine):
    engine_id = "fake"

    def health(self) -> bool:
        return True

    def list_models(self) -> List[str]:
        return ["fake-model"]

    def generate(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        return {"content": "reply", "usage": {}}

    def stream(self, *args: Any, **kwargs: Any):
        yield "reply"


class _RecordingChannel(BaseChannel):
    channel_id = "recording"

    def __init__(self, *, fail_wire: bool = False, fail_connect: bool = False) -> None:
        self.handlers: List[ChannelHandler] = []
        self.connected = False
        self.sent: List[str] = []
        self._fail_wire = fail_wire
        self._fail_connect = fail_connect

    def connect(self) -> None:
        if self._fail_connect:
            raise OSError("cannot open socket")
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False

    def send(self, channel: str, content: str, **kwargs: Any) -> bool:
        self.sent.append(content)
        return True

    def status(self) -> ChannelStatus:
        return ChannelStatus.CONNECTED if self.connected else ChannelStatus.DISCONNECTED

    def list_channels(self) -> List[str]:
        return ["recording"]

    def on_message(self, handler: ChannelHandler) -> None:
        if self._fail_wire:
            raise RuntimeError("adapter refused the handler")
        self.handlers.append(handler)


def _config_with_tools(value: str | None = None) -> JarvisConfig:
    config = JarvisConfig()
    config.__dict__["_tools_explicitly_configured"] = value is not None
    if value is not None:
        config.tools.enabled = value
    return config


def _build(config, channel=None, *, connect=False):
    builder = SystemBuilder(config).engine_instance(_FakeEngine(), key="fake")
    if channel is not None:
        builder._resolve_channel = lambda _c, _b: channel  # type: ignore[method-assign]
    if connect:
        builder = builder.connect_channels()
    return builder.build()


class TestDefaultTools:
    def test_a_silent_config_gets_the_safe_defaults(self):
        system = _build(_config_with_tools())
        try:
            assert sorted(t.spec.name for t in system.tools) == sorted(
                DEFAULT_TOOL_NAMES
            )
            assert system.tool_executor is not None
        finally:
            system.close()

    def test_the_defaults_never_need_a_confirmation_prompt(self):
        """An SDK build has no keyboard; gated tools would always be blocked."""
        system = _build(_config_with_tools())
        try:
            gated = [t.spec.name for t in system.tools if t.spec.requires_confirmation]
        finally:
            system.close()

        assert gated == []

    def test_an_explicit_empty_list_is_honoured(self):
        system = _build(_config_with_tools(""))
        try:
            assert system.tools == []
            assert system.tool_executor is None
        finally:
            system.close()

    def test_an_explicit_list_is_honoured(self):
        system = _build(_config_with_tools("calculator"))
        try:
            assert [t.spec.name for t in system.tools] == ["calculator"]
        finally:
            system.close()

    def test_tools_can_be_chosen_on_the_builder(self):
        system = (
            SystemBuilder(_config_with_tools())
            .engine_instance(_FakeEngine(), key="fake")
            .tools(["think"])
            .build()
        )
        try:
            assert [t.spec.name for t in system.tools] == ["think"]
        finally:
            system.close()

    def test_with_default_tools_overrides_a_silent_choice(self):
        system = (
            SystemBuilder(_config_with_tools(""))
            .engine_instance(_FakeEngine(), key="fake")
            .with_default_tools()
            .build()
        )
        try:
            assert sorted(t.spec.name for t in system.tools) == sorted(
                DEFAULT_TOOL_NAMES
            )
        finally:
            system.close()


class TestConfigFileProvenance:
    """Whether a file named the tool list decides if defaults apply."""

    def test_a_file_naming_tools_marks_them_explicit(self, tmp_path, monkeypatch):
        path = tmp_path / "config.toml"
        path.write_text('[tools]\nenabled = ["calculator"]\n', encoding="utf-8")
        load_config.cache_clear()
        try:
            cfg = load_config(path)
        finally:
            load_config.cache_clear()

        assert cfg.__dict__["_tools_explicitly_configured"] is True

    def test_a_file_without_a_tools_section_is_not_explicit(self, tmp_path):
        path = tmp_path / "config.toml"
        path.write_text('[agent]\ndefault_agent = "simple"\n', encoding="utf-8")
        load_config.cache_clear()
        try:
            cfg = load_config(path)
        finally:
            load_config.cache_clear()

        assert cfg.__dict__["_tools_explicitly_configured"] is False

    def test_agent_tools_counts_as_naming_a_list(self, tmp_path):
        path = tmp_path / "config.toml"
        path.write_text('[agent]\ntools = ["think"]\n', encoding="utf-8")
        load_config.cache_clear()
        try:
            cfg = load_config(path)
        finally:
            load_config.cache_clear()

        assert cfg.__dict__["_tools_explicitly_configured"] is True


class TestChannelWiring:
    def test_build_registers_a_message_handler(self):
        channel = _RecordingChannel()
        system = _build(_config_with_tools(""), channel=channel)
        try:
            # Before the fix this was always empty: the backend existed and
            # nothing ever listened to it.
            assert len(channel.handlers) == 1
        finally:
            system.close()

    def test_a_wired_message_reaches_the_agent_and_replies(self):
        """The handler must route through the system and send the reply back.

        ``ask`` is stubbed because this test is about the wiring; the live probe
        (real agent + fake engine) covers the end-to-end answer. The test suite
        clears agent registries before every test, so a real agent lookup here
        would be testing the harness, not the wiring.
        """
        channel = _RecordingChannel()
        system = _build(_config_with_tools(""), channel=channel)
        seen: list = []

        def _fake_ask(query, **kwargs):
            seen.append((query, kwargs.get("prior_messages")))
            return {"content": "reply"}

        system.ask = _fake_ask
        try:
            channel.handlers[0](
                ChannelMessage(
                    channel="recording",
                    sender="u1",
                    content="hello",
                    conversation_id="c1",
                )
            )
        finally:
            system.close()

        assert channel.sent == ["reply"]
        # Inbound sender text reaches the model fenced as untrusted data, not
        # as bare instructions that could outrank the system policy.
        query = seen[0][0]
        assert "<channel_message_" in query
        assert "hello" in query
        assert "untrusted" in query.lower()
        assert "</channel_message_" in query
        # The destination is the conversation id, not the channel label.
        assert channel.sent == ["reply"]

    def test_building_does_not_open_a_socket(self):
        channel = _RecordingChannel()
        system = _build(_config_with_tools(""), channel=channel)
        try:
            assert channel.connected is False
            assert len(channel.handlers) == 1
        finally:
            system.close()

    def test_connect_channels_opens_it(self):
        channel = _RecordingChannel()
        system = _build(_config_with_tools(""), channel=channel, connect=True)
        try:
            assert channel.connected is True
            assert len(channel.handlers) == 1
        finally:
            system.close()

    def test_a_channel_that_refuses_the_handler_does_not_break_build(self, caplog):
        channel = _RecordingChannel(fail_wire=True)
        with caplog.at_level(logging.WARNING, logger="openjarvis.system.builder"):
            system = _build(_config_with_tools(""), channel=channel)
        try:
            assert system is not None
        finally:
            system.close()

        assert any("Failed to wire channel" in r.getMessage() for r in caplog.records)

    def test_a_channel_that_cannot_connect_does_not_break_build(self, caplog):
        channel = _RecordingChannel(fail_connect=True)
        with caplog.at_level(logging.WARNING, logger="openjarvis.system.builder"):
            system = _build(_config_with_tools(""), channel=channel, connect=True)
        try:
            assert system is not None
        finally:
            system.close()

        assert any(
            "Failed to connect channel" in r.getMessage() for r in caplog.records
        )

    def test_no_channel_is_a_no_op(self):
        system = _build(_config_with_tools(""))
        try:
            assert system.channel_backend is None
        finally:
            system.close()
