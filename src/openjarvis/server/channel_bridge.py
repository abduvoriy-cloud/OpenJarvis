"""ChannelBridge — unified orchestrator for multi-channel messaging."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from openjarvis.channels._stubs import BaseChannel, ChannelStatus
from openjarvis.channels.approvals import (
    ChannelApprovalBroker,
    ChannelConfirmationHandler,
)
from openjarvis.channels.inbound import (
    InboundDeduplicator,
    handle_security_command,
    inbound_key,
)
from openjarvis.channels.turn import (
    ChannelTurnError,
    channel_failure_reply,
    fence_untrusted,
    publish_channel_exchange,
    run_channel_turn,
)
from openjarvis.core.events import EventBus, EventType
from openjarvis.security.pairing import PairingStore
from openjarvis.server.session_store import SessionStore

logger = logging.getLogger(__name__)

_DEFAULT_MAX_LENGTH = 4000
_SMS_MAX_LENGTH = 1600


def _resolve_channel_resource_manager(resource_manager: Any):
    """Resolve an explicit, global, or opted-out (False) manager."""
    if resource_manager is False:
        return None
    if resource_manager is not None:
        return resource_manager
    try:
        from openjarvis.system.resource_manager import get_resource_manager

        return get_resource_manager()
    except Exception:
        return None

_HELP_TEXT = """\
Available commands:
/agents — list running agents
/agent <id> status — agent state and current task
/agent <id> <message> — send a message to an agent
/agent <id> pause — pause an agent
/agent <id> resume — resume an agent
/notify <channel> — set where to receive notifications
/sessions — list your active sessions
/more — get the rest of a truncated response
/help — show this message\
"""

# Events the bridge subscribes to for notifications
_NOTIFICATION_EVENTS = [
    EventType.AGENT_TICK_END,
    EventType.AGENT_TICK_ERROR,
    EventType.AGENT_BUDGET_EXCEEDED,
    EventType.SCHEDULER_TASK_END,
]


class ChannelBridge:
    """Orchestrates incoming messages across multiple channel adapters.

    Provides backward-compatible ``send()``/``status()``/``list_channels()``
    so it can replace the old single-channel bridge in ``app.state``.
    """

    def __init__(
        self,
        channels: Dict[str, BaseChannel],
        session_store: SessionStore,
        bus: EventBus,
        system: Any = None,
        agent_manager: Any = None,
        deep_research_agent: Any = None,
        pairing_store: PairingStore | None = None,
        approval_broker: ChannelApprovalBroker | None = None,
        pairing_enabled: bool = True,
        approvals_enabled: bool = True,
        require_pairing_for_confirmation: bool = True,
        resource_manager: Any = None,
    ) -> None:
        self._channels = channels
        self._session_store = session_store
        self._bus = bus
        self._system = system
        self._agent_manager = agent_manager
        self._deep_research_agent = deep_research_agent
        self._resource_manager = _resolve_channel_resource_manager(
            resource_manager
        )
        self._pairing_store = (
            pairing_store if pairing_store is not None else PairingStore()
        )
        self._approval_broker = (
            approval_broker if approval_broker is not None else ChannelApprovalBroker()
        )
        self._pairing_enabled = bool(pairing_enabled)
        self._approvals_enabled = bool(approvals_enabled)
        self._require_pairing_for_confirmation = bool(require_pairing_for_confirmation)
        self._inbound_deduper = InboundDeduplicator()
        self._notification_timestamps: Dict[str, float] = {}
        self._subscribe_notifications()

    # --------------------------------------------------------------
    # Backward-compatible BaseChannel interface
    # --------------------------------------------------------------

    def connect(self) -> None:
        for ch in self._channels.values():
            ch.connect()

    def disconnect(self) -> None:
        for ch in self._channels.values():
            ch.disconnect()

    def list_channels(self) -> List[str]:
        result: List[str] = []
        for ch in self._channels.values():
            result.extend(ch.list_channels())
        return result

    def status(self) -> ChannelStatus:
        """Aggregate adapter states into one honest bridge state.

        Precedence: ``CONNECTED`` > ``DEGRADED`` > ``ERROR`` > ``SEND_ONLY`` >
        ``CONNECTING`` > ``DISCONNECTED``.

        ``CONNECTED`` wins because at least one live inbound path exists, which
        is what the bridge is for. ``DEGRADED`` outranks ``SEND_ONLY`` because a
        running-but-unconfirmed adapter is closer to working than one that can
        never receive. ``ERROR`` outranks ``DISCONNECTED`` so a broken adapter
        is not hidden behind a never-connected one.
        """
        statuses = [ch.status() for ch in self._channels.values()]
        if not statuses:
            return ChannelStatus.DISCONNECTED
        for candidate in (
            ChannelStatus.CONNECTED,
            ChannelStatus.DEGRADED,
            ChannelStatus.ERROR,
            ChannelStatus.SEND_ONLY,
            ChannelStatus.CONNECTING,
        ):
            if any(s == candidate for s in statuses):
                return candidate
        return ChannelStatus.DISCONNECTED

    def status_detail(self) -> Dict[str, Any]:
        """Return the aggregate state plus one record per adapter.

        Every status surface (``jarvis channel status``, ``/v1/channels/status``,
        ``/v1/channels``) reads this so they cannot disagree about the same
        bridge.
        """
        adapters: List[Dict[str, Any]] = []
        for key, ch in self._channels.items():
            detail_fn = getattr(ch, "status_detail", None)
            if callable(detail_fn):
                detail = dict(detail_fn())
            else:  # adapter predating the contract
                state = ch.status()
                detail = {
                    "channel_id": key,
                    "status": state.value,
                    "reason": "",
                    "inbound": state.can_receive,
                    "outbound": state.can_send,
                }
            detail["key"] = key
            adapters.append(detail)
        return {
            "status": self.status().value,
            "adapters": adapters,
        }

    def send(
        self,
        channel: str,
        content: str,
        *,
        conversation_id: str = "",
        metadata: Dict[str, Any] | None = None,
        destination: str = "",
    ) -> bool:
        """Send through the adapter registered for *channel* (a type label).

        ``destination`` is the adapter-native recipient id. When omitted, the
        type label is used, which only works for adapters whose type label is
        also their destination (legacy behaviour kept for callers that relied
        on it). Webhook reply-backs must pass the real destination.
        """
        for ch in self._channels.values():
            if channel in ch.list_channels():
                return ch.send(
                    destination or channel,
                    content,
                    conversation_id=conversation_id,
                    metadata=metadata,
                )
        logger.warning("No adapter found for channel %s", channel)
        return False

    def send_to(
        self,
        channel_type: str,
        destination: str,
        content: str,
        *,
        conversation_id: str = "",
        metadata: Dict[str, Any] | None = None,
    ) -> bool:
        """Send *content* to *destination* through the *channel_type* adapter."""
        return self.send(
            channel_type,
            content,
            conversation_id=conversation_id,
            metadata=metadata,
            destination=destination,
        )

    # --------------------------------------------------------------
    # Incoming message handling
    # --------------------------------------------------------------

    def handle_incoming(
        self,
        sender_id: str,
        content: str,
        channel_type: str,
        metadata: Optional[Dict[str, Any]] = None,
        max_length: int = _DEFAULT_MAX_LENGTH,
        conversation_id: str = "",
    ) -> str:
        metadata = metadata or {}

        # Providers retry webhooks. Running the same message twice can execute
        # an operation twice, so an id seen before is dropped entirely.
        message_id = ""
        for key in ("message_id", "event_id", "id"):
            value = metadata.get(key)
            if isinstance(value, str) and value:
                message_id = value
                break
        if message_id and self._inbound_deduper.seen(
            inbound_key(
                channel_type=channel_type,
                sender_id=sender_id,
                conversation_id=conversation_id,
                message_id=message_id,
                content=content,
            )
        ):
            logger.info(
                "Ignored duplicate %s message %s from %s",
                channel_type,
                message_id,
                sender_id,
            )
            return ""

        # Pairing and approvals are exact commands handled before chat routing
        # and before any agent sees the text. Free-form "yes" is not an
        # approval and falls through to the agent, where it authorizes nothing.
        security_reply = handle_security_command(
            content,
            pairing=self._pairing_store,
            approvals=self._approval_broker,
            channel_type=channel_type,
            sender_id=sender_id,
            conversation_id=conversation_id,
            require_pairing=self._require_pairing_for_confirmation,
            pairing_enabled=self._pairing_enabled,
            approvals_enabled=self._approvals_enabled,
        )
        if security_reply is not None:
            return security_reply

        self._session_store.get_or_create(sender_id, channel_type)

        # Command routing
        stripped = content.strip()
        if stripped.startswith("/"):
            result = self._handle_command(sender_id, stripped, channel_type)
            if result is not None:
                return result

        # Regular chat — route to JarvisSystem.ask()
        return self._handle_chat(
            sender_id,
            stripped,
            channel_type,
            max_length,
            conversation_id=conversation_id,
        )

    def security_snapshot(self) -> Dict[str, Any]:
        """Pairing/approval counts for status surfaces. Contains no secrets."""
        return {
            "pairing_enabled": self._pairing_enabled,
            "approvals_enabled": self._approvals_enabled,
            "require_pairing_for_confirmation": (
                self._require_pairing_for_confirmation
            ),
            "paired_identities": self._pairing_store.snapshot()["paired"],
            "pending_approvals": self._approval_broker.pending_count(),
        }

    # --------------------------------------------------------------
    # Command parsing
    # --------------------------------------------------------------

    def _handle_command(
        self,
        sender_id: str,
        content: str,
        channel_type: str,
    ) -> Optional[str]:
        parts = content.split(None, 2)
        cmd = parts[0].lower()

        if cmd == "/help":
            return _HELP_TEXT

        if cmd == "/more":
            return self._handle_more(sender_id, channel_type)

        if cmd == "/notify" and len(parts) >= 2:
            pref = parts[1]
            self._session_store.set_notification_preference(
                sender_id, channel_type, pref
            )
            return f"Notifications will be sent to {pref}."

        if cmd == "/sessions":
            return self._handle_sessions(sender_id)

        if cmd == "/agents":
            return self._handle_agents_list()

        if cmd == "/agent" and len(parts) >= 2:
            agent_id = parts[1]
            rest = parts[2] if len(parts) > 2 else "status"
            return self._handle_agent_command(agent_id, rest)

        # Unknown command — fall through to chat
        return None

    def _handle_more(self, sender_id: str, channel_type: str) -> str:
        session = self._session_store.get_or_create(sender_id, channel_type)
        pending = session.get("pending_response")
        if pending:
            self._session_store.clear_pending_response(sender_id, channel_type)
            return pending
        return "No pending response."

    def _handle_agents_list(self) -> str:
        if not self._agent_manager:
            return "No agent manager configured."
        agents = self._agent_manager.list_agents()
        if not agents:
            return "No agents currently running."
        lines = []
        for a in agents:
            name = a.get("name", a.get("agent_id", "unknown"))
            status = a.get("status", "unknown")
            lines.append(f"  {name} — {status}")
        return "Running agents:\n" + "\n".join(lines)

    def _handle_agent_command(self, agent_id: str, action: str) -> str:
        if not self._agent_manager:
            return "No agent manager configured."
        action_lower = action.strip().lower()
        if action_lower == "status":
            state = self._agent_manager.get_agent(agent_id)
            if state is None:
                return f"Agent '{agent_id}' not found."
            name = state.get("name", agent_id)
            status = state.get("status", "unknown")
            return f"Agent '{name}': {status}"
        if action_lower == "pause":
            self._agent_manager.pause_agent(agent_id)
            return f"Agent '{agent_id}' paused."
        if action_lower == "resume":
            self._agent_manager.resume_agent(agent_id)
            return f"Agent '{agent_id}' resumed."
        # Treat as a message to the agent
        result = self._agent_manager.send_message(agent_id, action)
        return str(result) if result else f"Message sent to agent '{agent_id}'."

    # --------------------------------------------------------------
    # Chat handling
    # --------------------------------------------------------------

    def _handle_sessions(self, sender_id: str) -> str:
        targets = self._session_store.get_notification_targets()
        user_sessions = [t for t in targets if t["sender_id"] == sender_id]
        if not user_sessions:
            return "No active sessions with notification preferences."
        lines = []
        for s in user_sessions:
            lines.append(
                f"  {s['channel_type']} -> "
                f"notifications: {s['preferred_notification_channel']}"
            )
        return "Your sessions:\n" + "\n".join(lines)

    def _handle_chat(
        self,
        sender_id: str,
        content: str,
        channel_type: str,
        max_length: int,
        *,
        conversation_id: str = "",
    ) -> str:
        self._session_store.append_message(sender_id, channel_type, "user", content)

        # Build per-conversation context from this sender's history. It stays
        # scoped to ``(sender_id, channel_type)`` so one chat cannot see
        # another's turns.
        session = self._session_store.get_or_create(sender_id, channel_type)
        history = session.get("conversation_history", [])
        prior_messages: List[Any] = []
        try:
            from openjarvis.core.types import Message, Role
        except Exception:  # noqa: BLE001 - context is optional, reply is not
            Message = None  # type: ignore[assignment]
            Role = None  # type: ignore[assignment]
        if Message is not None:
            for msg in history[:-1]:  # exclude the message just appended
                try:
                    role = Role(msg.get("role", "user"))
                except (ValueError, TypeError):
                    role = Role.USER
                prior_messages.append(
                    Message(role=role, content=str(msg.get("content", "")))
                )

        # Inbound channel text is untrusted. Fence and scan it before any model
        # sees it; the same helper protects the raw-adapter path.
        fenced = fence_untrusted(content)

        from openjarvis.server.resource_admission import (
            RESOURCE_ADMISSION_TIMEOUT_S,
            is_resource_admission_error,
            resource_admission_detail,
            run_with_admission,
        )

        # Consequential tools block here and ask the sender for a one-time
        # approval code instead of running. The handler is installed only on
        # the real-system path; there is no answer without an agent.
        confirm_handler = None
        if self._system is not None:
            confirm_handler = ChannelConfirmationHandler(
                broker=self._approval_broker,
                channel_type=channel_type,
                sender_id=sender_id,
                conversation_id=conversation_id,
                send=lambda text: self.send_to(
                    channel_type,
                    conversation_id or sender_id,
                    text,
                ),
                pairing_store=self._pairing_store,
                require_pairing=self._require_pairing_for_confirmation,
                enabled=self._approvals_enabled,
            )

        response_text = ""
        failure_reason = ""
        try:
            if self._deep_research_agent is not None:
                # A SendBlue/iMessage binding can name a research agent. It is
                # still a real agent call, under a task context, with the same
                # untrusted-content fence.
                from openjarvis.core.execution import (
                    new_task_id,
                    operation_context,
                )

                with operation_context(task_id=new_task_id()):
                    result = run_with_admission(
                        self._resource_manager,
                        RESOURCE_ADMISSION_TIMEOUT_S,
                        self._deep_research_agent.run,
                        fenced.query,
                    )
                response_text = str(getattr(result, "content", "") or "").strip()
                if not response_text:
                    raise ChannelTurnError("the research agent returned no reply")
            elif self._system is not None:
                response_text = run_with_admission(
                    self._resource_manager,
                    RESOURCE_ADMISSION_TIMEOUT_S,
                    run_channel_turn,
                    self._system,
                    fenced,
                    agent=self._channel_agent_name(),
                    prior_messages=prior_messages,
                    confirm_callback=confirm_handler,
                )
            else:
                raise ChannelTurnError("no agent is configured for this channel")
        except ChannelTurnError as exc:
            failure_reason = str(exc)
            logger.warning(
                "Channel turn failed on %s: %s",
                channel_type,
                failure_reason,
            )
        except Exception as exc:  # noqa: BLE001 - answer the sender honestly
            if is_resource_admission_error(exc):
                logger.warning(
                    "Channel chat refused on %s by resource admission: %s",
                    channel_type,
                    resource_admission_detail(exc),
                )
                failure_reason = "system resources are busy"
            else:
                # Never echo raw exception text/type to an external sender; the
                # full trace stays server-side for the operator.
                failure_reason = "internal error"
                logger.exception("Channel chat error on %s", channel_type)

        if not response_text:
            # No fabricated conversational reply: say the request failed.
            response_text = channel_failure_reply(
                channel_type,
                reason=failure_reason,
            )
            self._session_store.append_message(
                sender_id, channel_type, "assistant", response_text
            )
            return response_text

        publish_channel_exchange(
            self._bus,
            fenced.raw,
            response_text,
            channel=channel_type,
        )

        # Format and possibly truncate
        formatted = self._format_response(
            sender_id, channel_type, response_text, max_length
        )
        self._session_store.append_message(
            sender_id, channel_type, "assistant", response_text
        )
        return formatted

    def _channel_agent_name(self) -> str:
        """Return the configured channel agent, or ``""`` for the default."""
        name = getattr(self._system, "agent_name", "") if self._system else ""
        if isinstance(name, str) and name and name != "none":
            return name
        return ""

    def _format_response(
        self,
        sender_id: str,
        channel_type: str,
        response: str,
        max_length: int,
    ) -> str:
        if len(response) <= max_length:
            return response
        # Truncate and store full response for /more retrieval
        truncation_notice = "\n\n... (reply /more for full response)"
        cut_at = max_length - len(truncation_notice)
        truncated = response[:cut_at] + truncation_notice
        self._session_store.set_pending_response(sender_id, channel_type, response)
        return truncated

    # --------------------------------------------------------------
    # Notifications
    # --------------------------------------------------------------

    def _subscribe_notifications(self) -> None:
        for event_type in _NOTIFICATION_EVENTS:
            self._bus.subscribe(event_type, self._on_notification_event)

    def _on_notification_event(self, event) -> None:  # noqa: ANN001
        event_key = str(event.event_type)
        now = time.time()

        # Rate limit: max 1 per event type per 5 minutes
        last = self._notification_timestamps.get(event_key, 0)
        if now - last < 300:
            return
        self._notification_timestamps[event_key] = now

        message = self._format_notification(event)
        if not message:
            return

        targets = self._session_store.get_notification_targets()
        for target in targets:
            pref_channel = target["preferred_notification_channel"]
            sender_id = target["sender_id"]
            self._send_notification(pref_channel, sender_id, message)

    def _format_notification(  # noqa: ANN201
        self,
        event,  # noqa: ANN001
    ) -> Optional[str]:
        data = event.data or {}
        name = data.get("agent_name", data.get("name", "unknown"))

        if event.event_type == EventType.AGENT_TICK_END:
            summary = data.get("summary", data.get("result", ""))
            return f"Agent '{name}' finished: {summary}" if summary else None
        if event.event_type == EventType.AGENT_TICK_ERROR:
            error = data.get("error", "unknown error")
            return f"Agent '{name}' error: {error}"
        if event.event_type == EventType.AGENT_BUDGET_EXCEEDED:
            return f"Agent '{name}' hit budget limit."
        if event.event_type == EventType.SCHEDULER_TASK_END:
            if data.get("success", True):
                return f"Scheduled task '{name}' completed."
            error = data.get("error", "unknown error")
            return f"Scheduled task '{name}' failed: {error}"
        return None

    def _send_notification(
        self,
        channel_type: str,
        sender_id: str,
        message: str,
    ) -> None:
        ch = self._channels.get(channel_type)
        if ch is None:
            logger.warning(
                "No adapter for notification channel %s",
                channel_type,
            )
            return
        try:
            ch.send(sender_id, message)
        except Exception:
            logger.exception("Failed to send notification to %s", channel_type)
