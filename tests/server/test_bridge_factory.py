"""Every channel-bridge construction path must wire the same services.

Phase 8 left three entry points building ``ChannelBridge`` directly, each with a
different subset of services. This module pins the fix:

* one factory builds every bridge, so pairing/approval policy cannot drift;
* the factory shares *one* durable pairing store, so a code issued by
  ``jarvis channel pair`` is redeemable by whichever process is serving;
* the request's real ``system`` is attached, so an inbound message runs through
  the same agent, tools, memory and confirmation callback as local chat;
* the approval broker stays process-local and is never persisted.

The last two tests are structural: they fail if a future change reintroduces a
direct ``ChannelBridge(...)`` call or a webhook path that skips
``handle_incoming`` (and therefore the security commands).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from openjarvis.channels._stubs import ChannelStatus
from openjarvis.channels.approvals import ChannelApprovalBroker
from openjarvis.core.config import JarvisConfig
from openjarvis.core.events import EventBus
from openjarvis.security.pairing import PairingStore
from openjarvis.server.bridge_factory import (
    build_bridge_services,
    build_channel_bridge,
    security_settings_from_config,
)
from openjarvis.server.session_store import SessionStore

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC = _REPO_ROOT / "src" / "openjarvis"


class _Adapter:
    """A connected adapter that records outbound text."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def list_channels(self) -> list[str]:
        return ["telegram"]

    def status(self) -> ChannelStatus:
        return ChannelStatus.CONNECTED

    def send(
        self,
        destination: str,
        content: str,
        *,
        conversation_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        self.sent.append({"to": destination, "content": content})
        return True


class _System:
    """A real-enough system: records asks and answers from the agent runtime."""

    agent_name = ""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def ask(self, query: str, **kwargs: Any) -> dict[str, Any]:
        self.asked.append(query)
        return {"content": "answered by the request system"}


def _bridge(tmp_path, *, config=None, system=None, pairing_path=None, **kwargs):
    adapter = _Adapter()
    store = SessionStore(db_path=tmp_path / "sessions.db")
    bridge = build_channel_bridge(
        channels={"telegram": adapter},
        session_store=store,
        bus=EventBus(record_history=False),
        config=config,
        system=system,
        pairing_path=pairing_path or (tmp_path / "pairing.json"),
        **kwargs,
    )
    return bridge, adapter, store


# ---------------------------------------------------------------------------
# The system is what makes a channel turn a real agent turn
# ---------------------------------------------------------------------------


def test_the_request_system_answers_inbound_messages(tmp_path):
    system = _System()
    bridge, adapter, store = _bridge(tmp_path, system=system)
    try:
        reply = bridge.handle_incoming("42", "hello there", "telegram")
        assert reply == "answered by the request system"
        assert system.asked
    finally:
        store.close()


def test_without_a_system_the_bridge_says_so_instead_of_faking_a_reply(tmp_path):
    bridge, adapter, store = _bridge(tmp_path, system=None)
    try:
        reply = bridge.handle_incoming("42", "hello there", "telegram")
        # Honest failure, not a canned conversational answer.
        assert "answered by the request system" not in reply
        assert "no agent" in reply.lower() or "could not" in reply.lower()
    finally:
        store.close()


# ---------------------------------------------------------------------------
# One durable pairing store across processes / entry points
# ---------------------------------------------------------------------------


def test_a_code_from_one_bridge_is_redeemable_by_another(tmp_path):
    """The CLI issues a code; a separately built server bridge redeems it."""
    issued = PairingStore(path=tmp_path / "pairing.json").issue(
        channel_type="telegram", sender_id="42"
    )

    bridge, adapter, store = _bridge(tmp_path, system=_System())
    try:
        reply = bridge.handle_incoming("42", f"/pair {issued.code}", "telegram")
        assert "Paired" in reply
        assert bridge.security_snapshot()["paired_identities"] == 1
        assert PairingStore(path=tmp_path / "pairing.json").is_paired("telegram", "42")
    finally:
        store.close()


def test_injected_stores_are_reused_not_rebuilt(tmp_path):
    pairing = PairingStore(path=tmp_path / "p.json", persist=False)
    broker = ChannelApprovalBroker()
    bridge, adapter, store = _bridge(
        tmp_path, pairing_store=pairing, approval_broker=broker
    )
    try:
        assert bridge._pairing_store is pairing
        assert bridge._approval_broker is broker
    finally:
        store.close()


# ---------------------------------------------------------------------------
# Settings resolve the same way everywhere
# ---------------------------------------------------------------------------


def test_security_settings_come_from_the_channel_config():
    config = JarvisConfig()
    config.channel.pairing.enabled = False
    config.channel.pairing.require_for_confirmation = False
    config.channel.approvals.enabled = False
    config.channel.approvals.ttl_seconds = 33.0

    settings = security_settings_from_config(config)
    assert settings.pairing_enabled is False
    assert settings.require_pairing_for_confirmation is False
    assert settings.approvals_enabled is False
    assert settings.approvals_ttl_seconds == 33.0


def test_missing_config_falls_back_to_documented_defaults():
    settings = security_settings_from_config(None)
    assert settings.pairing_enabled is True
    assert settings.approvals_enabled is True
    assert settings.require_pairing_for_confirmation is True


def test_bridge_snapshot_reflects_the_configured_policy(tmp_path):
    config = JarvisConfig()
    config.channel.pairing.enabled = False
    config.channel.approvals.enabled = True
    bridge, adapter, store = _bridge(tmp_path, config=config)
    try:
        snapshot = bridge.security_snapshot()
        assert snapshot["pairing_enabled"] is False
        assert snapshot["approvals_enabled"] is True
        # And /pair is refused rather than half-enabled.
        reply = bridge.handle_incoming("42", "/pair ABCD-EFGH", "telegram")
        assert "not enabled" in reply.lower() or "disabled" in reply.lower()
    finally:
        store.close()


def test_approvals_are_process_local_and_never_persisted(tmp_path):
    services = build_bridge_services(pairing_path=tmp_path / "pairing.json")
    other = build_bridge_services(pairing_path=tmp_path / "pairing.json")
    # Two builds share the durable file but never the in-memory approvals.
    assert services.approval_broker is not other.approval_broker
    assert not list(tmp_path.glob("*approval*"))


# ---------------------------------------------------------------------------
# Structural guarantees: no bypass paths
# ---------------------------------------------------------------------------


def test_no_module_constructs_a_channel_bridge_outside_the_factory():
    offenders: list[str] = []
    allowed = {"bridge_factory.py", "channel_bridge.py"}
    for path in _SRC.rglob("*.py"):
        if path.name in allowed:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"\bChannelBridge\s*\(", text):
            offenders.append(str(path.relative_to(_REPO_ROOT)))
    assert offenders == [], (
        "ChannelBridge must be built through server.bridge_factory so every "
        f"entry point shares pairing/approval/system wiring: {offenders}"
    )


def test_webhook_routes_never_skip_handle_incoming():
    """Every inbound webhook must pass through the security-command gate."""
    text = (_SRC / "server" / "webhook_routes.py").read_text(encoding="utf-8")
    assert "handle_incoming(" in text
    # No route may reach chat handling directly and bypass /pair and /approve.
    assert "_handle_chat(" not in text
    assert "handle_security_command" not in text  # the bridge owns the policy


def test_create_app_exposes_the_system_for_late_bridge_builds():
    from openjarvis.server.app import create_app

    system = _System()
    config = JarvisConfig()
    app = create_app(
        engine=object(),
        model="test-model",
        bus=EventBus(record_history=False),
        config=config,
        system=system,
    )
    assert app.state.system is system


def test_restored_sendblue_bridge_uses_the_app_system(monkeypatch):
    """The startup restore path must attach the app's system, not a bare bridge."""
    import types

    import openjarvis.channels.sendblue as sendblue_module
    import openjarvis.server.app as app_module

    captured: dict[str, Any] = {}
    system = _System()
    config = JarvisConfig()

    class _FakeSendBlue:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def connect(self) -> bool:
            return True

    class _Manager:
        def list_agents(self):
            return [{"id": "agent-1"}]

        def list_channel_bindings(self, agent_id):
            assert agent_id == "agent-1"
            return [
                {
                    "channel_type": "sendblue",
                    "config": {
                        "api_key_id": "key-id",
                        "api_secret_key": "secret",
                        "from_number": "+15550000000",
                    },
                }
            ]

    def fake_build(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(sendblue_module, "SendBlueChannel", _FakeSendBlue)
    monkeypatch.setattr(
        "openjarvis.server.bridge_factory.build_channel_bridge", fake_build
    )

    state = types.SimpleNamespace(
        engine=None,
        bus=EventBus(record_history=False),
        config=config,
        system=system,
        agent_manager=_Manager(),
        channel_bridge=None,
    )

    app_module._restore_sendblue_bindings(types.SimpleNamespace(state=state))

    assert captured, "the restore path did not build a bridge"
    assert captured["system"] is system
    assert captured["config"] is config
    assert captured["agent_manager"] is state.agent_manager
    assert set(captured["channels"]) == {"sendblue"}


@pytest.mark.parametrize(
    "name",
    ["serve.py", "app.py", "agent_manager_routes.py"],
)
def test_each_entry_point_references_the_factory(name: str):
    """A regression guard against re-inlining bridge construction."""
    candidates = list(_SRC.rglob(name))
    assert candidates, f"{name} not found"
    text = candidates[0].read_text(encoding="utf-8")
    assert "build_channel_bridge" in text


def test_a_session_survives_a_rebuilt_bridge(tmp_path):
    """Preserve existing channel sessions: history is keyed, not rebuilt."""
    store = SessionStore(db_path=tmp_path / "sessions.db")
    system = _System()
    adapter = _Adapter()
    try:
        first = build_channel_bridge(
            channels={"telegram": adapter},
            session_store=store,
            bus=EventBus(record_history=False),
            system=system,
            pairing_path=tmp_path / "pairing.json",
        )
        first.handle_incoming("42", "first message", "telegram")

        # A new bridge over the same store sees the earlier turn.
        second = build_channel_bridge(
            channels={"telegram": adapter},
            session_store=store,
            bus=EventBus(record_history=False),
            system=system,
            pairing_path=tmp_path / "pairing.json",
        )
        history = store.get_or_create("42", "telegram").get("conversation_history", [])
        assert any("first message" in str(m.get("content", "")) for m in history)
        assert second._channels is not first._channels
    finally:
        store.close()


def test_channel_message_model_round_trips_through_the_factory(tmp_path):
    """Sanity: the factory returns a real ChannelBridge with the send contract."""
    bridge, adapter, store = _bridge(tmp_path, system=_System())
    try:
        assert isinstance(bridge._channels["telegram"], _Adapter)
        assert bridge.send_to("telegram", "chat-1", "hi") is True
        assert adapter.sent[-1] == {"to": "chat-1", "content": "hi"}
    finally:
        store.close()
