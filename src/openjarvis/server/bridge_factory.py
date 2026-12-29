"""One construction path for every channel bridge.

Three entry points build a :class:`~openjarvis.server.channel_bridge.ChannelBridge`
— the CLI server (``cli/serve.py``), the FastAPI app during SendBlue restore
(``server/app.py``), and the agent-manager channel-connect route
(``server/agent_manager_routes.py``). Before this module each one wired a
different subset of services:

* two of them passed no ``system``, so ``_handle_chat`` fell through to
  ``deep_research_agent`` or to "no agent is configured for this channel" and
  never used the request's memory, tools or confirmation callback;
* each built its own pairing/approval settings, so a code issued by
  ``jarvis channel pair`` was redeemable from one server process and not
  another;
* none of them shared the security-command handling configuration, so
  ``require_pairing_for_confirmation`` could differ between surfaces.

The factory does not create a second security system: it builds *one*
:class:`~openjarvis.security.pairing.PairingStore` on the durable default path
and *one* process-local :class:`~openjarvis.channels.approvals.ChannelApprovalBroker`,
and hands the same instances to whichever bridge is being built. Callers that
already own a pair of stores (tests, embedders, the CLI) pass them in and keep
control.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from openjarvis.channels.approvals import ChannelApprovalBroker
from openjarvis.security.pairing import PairingStore
from openjarvis.server.channel_bridge import ChannelBridge
from openjarvis.server.session_store import SessionStore

logger = logging.getLogger(__name__)


@dataclass
class ChannelSecuritySettings:
    """Resolved pairing/approval policy for one bridge.

    ``None`` values mean "use the dataclass default", which is what an embedder
    that passes no config gets. They are resolved once here so every surface
    reads the same numbers.
    """

    pairing_enabled: bool = True
    approvals_enabled: bool = True
    require_pairing_for_confirmation: bool = True
    pairing_ttl_seconds: Optional[float] = None
    pairing_max_attempts: Optional[int] = None
    approvals_ttl_seconds: Optional[float] = None
    approvals_max_pending: Optional[int] = None
    approvals_max_per_identity: Optional[int] = None
    approvals_max_failed_attempts: Optional[int] = None


def security_settings_from_config(config: Any) -> ChannelSecuritySettings:
    """Read ``[channel.pairing]`` / ``[channel.approvals]`` without guessing.

    A missing config, a missing ``channel`` section or an embedder's stand-in
    object all resolve to the documented defaults rather than raising: channel
    wiring must not fail because a test double lacks an attribute.
    """
    channel = getattr(config, "channel", None) if config is not None else None
    pairing = getattr(channel, "pairing", None)
    approvals = getattr(channel, "approvals", None)
    return ChannelSecuritySettings(
        pairing_enabled=bool(getattr(pairing, "enabled", True)),
        approvals_enabled=bool(getattr(approvals, "enabled", True)),
        require_pairing_for_confirmation=bool(
            getattr(pairing, "require_for_confirmation", True)
        ),
        pairing_ttl_seconds=getattr(pairing, "ttl_seconds", None),
        pairing_max_attempts=getattr(pairing, "max_attempts", None),
        approvals_ttl_seconds=getattr(approvals, "ttl_seconds", None),
        approvals_max_pending=getattr(approvals, "max_pending", None),
        approvals_max_per_identity=getattr(approvals, "max_per_identity", None),
        approvals_max_failed_attempts=getattr(approvals, "max_failed_attempts", None),
    )


def build_pairing_store(
    settings: ChannelSecuritySettings,
    *,
    path: Any = None,
    persist: bool = True,
) -> PairingStore:
    """Build the durable pairing store every bridge should share."""
    kwargs: Dict[str, Any] = {"persist": persist}
    if path is not None:
        kwargs["path"] = path
    if settings.pairing_ttl_seconds is not None:
        kwargs["ttl_seconds"] = settings.pairing_ttl_seconds
    if settings.pairing_max_attempts is not None:
        kwargs["max_attempts"] = settings.pairing_max_attempts
    return PairingStore(**kwargs)


def build_approval_broker(settings: ChannelSecuritySettings) -> ChannelApprovalBroker:
    """Build the process-local approval broker.

    Deliberately not persisted: an authorization that outlives the process that
    issued it authorizes a process that no longer exists.
    """
    kwargs: Dict[str, Any] = {}
    if settings.approvals_ttl_seconds is not None:
        kwargs["ttl_seconds"] = settings.approvals_ttl_seconds
    if settings.approvals_max_pending is not None:
        kwargs["max_pending"] = settings.approvals_max_pending
    if settings.approvals_max_per_identity is not None:
        kwargs["max_per_identity"] = settings.approvals_max_per_identity
    if settings.approvals_max_failed_attempts is not None:
        kwargs["failure_limit"] = settings.approvals_max_failed_attempts
    return ChannelApprovalBroker(**kwargs)


@dataclass
class ChannelBridgeServices:
    """The services a bridge needs, so callers can reuse rather than rebuild."""

    pairing_store: PairingStore
    approval_broker: ChannelApprovalBroker
    settings: ChannelSecuritySettings = field(
        default_factory=ChannelSecuritySettings
    )

    @property
    def pairing_enabled(self) -> bool:
        return self.settings.pairing_enabled

    @property
    def approvals_enabled(self) -> bool:
        return self.settings.approvals_enabled

    @property
    def require_pairing_for_confirmation(self) -> bool:
        return self.settings.require_pairing_for_confirmation


def build_bridge_services(
    config: Any = None,
    *,
    pairing_store: Optional[PairingStore] = None,
    approval_broker: Optional[ChannelApprovalBroker] = None,
    pairing_path: Any = None,
    persist_pairing: bool = True,
) -> ChannelBridgeServices:
    """Resolve one consistent set of security services for a bridge."""
    settings = security_settings_from_config(config)
    return ChannelBridgeServices(
        pairing_store=(
            pairing_store
            if pairing_store is not None
            else build_pairing_store(
                settings, path=pairing_path, persist=persist_pairing
            )
        ),
        approval_broker=(
            approval_broker
            if approval_broker is not None
            else build_approval_broker(settings)
        ),
        settings=settings,
    )


def build_channel_bridge(
    *,
    channels: Dict[str, Any],
    session_store: Optional[SessionStore] = None,
    bus: Any = None,
    config: Any = None,
    system: Any = None,
    agent_manager: Any = None,
    deep_research_agent: Any = None,
    services: Optional[ChannelBridgeServices] = None,
    pairing_store: Optional[PairingStore] = None,
    approval_broker: Optional[ChannelApprovalBroker] = None,
    pairing_path: Any = None,
    persist_pairing: bool = True,
    pairing_enabled: Optional[bool] = None,
    approvals_enabled: Optional[bool] = None,
    require_pairing_for_confirmation: Optional[bool] = None,
    resource_manager: Any = None,
) -> ChannelBridge:
    """Build a bridge with the same wiring on every entry point.

    *system* is the request's real agent runtime. Passing it is what makes a
    channel turn use the same agent, tools, memory and confirmation callback as
    the local chat path; omitting it leaves the bridge able to run only a
    ``deep_research_agent``, and to answer honestly when it has nothing.
    """
    if bus is None:
        from openjarvis.core.events import EventBus

        bus = EventBus()
    if session_store is None:
        session_store = SessionStore()

    resolved = services or build_bridge_services(
        config,
        pairing_store=pairing_store,
        approval_broker=approval_broker,
        pairing_path=pairing_path,
        persist_pairing=persist_pairing,
    )

    # Per-call overrides win over config, so a caller can turn pairing off for
    # one embedded bridge without rewriting the config object.
    pairing_enabled = (
        resolved.pairing_enabled if pairing_enabled is None else pairing_enabled
    )
    approvals_enabled = (
        resolved.approvals_enabled if approvals_enabled is None else approvals_enabled
    )
    require_pairing = (
        resolved.require_pairing_for_confirmation
        if require_pairing_for_confirmation is None
        else require_pairing_for_confirmation
    )

    if system is None:
        logger.debug(
            "Building channel bridge without a system; chat turns will use "
            "deep_research_agent or report that no agent is configured"
        )

    return ChannelBridge(
        channels=channels,
        session_store=session_store,
        bus=bus,
        system=system,
        agent_manager=agent_manager,
        deep_research_agent=deep_research_agent,
        pairing_store=resolved.pairing_store,
        approval_broker=resolved.approval_broker,
        pairing_enabled=pairing_enabled,
        approvals_enabled=approvals_enabled,
        require_pairing_for_confirmation=require_pairing,
        resource_manager=resource_manager,
    )


__all__ = [
    "ChannelBridgeServices",
    "ChannelSecuritySettings",
    "build_approval_broker",
    "build_bridge_services",
    "build_channel_bridge",
    "build_pairing_store",
    "security_settings_from_config",
]
