"""ABC for channel implementations and shared types."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional


class ChannelStatus(str, Enum):
    """Channel connection status.

    ``CONNECTED`` means a **verified live inbound path**: the service
    handshake completed (gateway ready, polling started, bridge socket open)
    and messages arriving from the service are delivered to registered
    handlers. Anything weaker is not ``CONNECTED``. The credentials being
    configured, or a listener thread having been spawned, is not evidence.

    ``DEGRADED`` means the adapter is running but the live inbound path is not
    confirmed, or only part of the channel works. Examples: a gateway thread
    is up but has not signalled ready; a WhatsApp bridge is waiting for a QR
    scan; a relay is connected but its self-test failed. Outbound ``send()``
    is still expected to work, so ``DEGRADED`` is stronger than ``SEND_ONLY``
    and weaker than ``CONNECTED``. ``status_reason()`` must explain it.

    ``SEND_ONLY`` is the honest state when inbound is impossible by
    configuration or by design: outbound ``send()`` works, nothing is
    listening. An outbound-only adapter (a webhook, the WhatsApp Cloud API,
    SMTP) belongs here -- it is configured and usable, but never receives.

    ``DISCONNECTED`` means nothing is open (never connected, or deliberately
    stopped). ``CONNECTING`` is a short-lived transitional state; an adapter
    that stays there has not verified anything.
    """

    CONNECTED = "connected"
    DEGRADED = "degraded"
    SEND_ONLY = "send_only"
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    ERROR = "error"

    @property
    def can_receive(self) -> bool:
        """Whether this state asserts a live inbound path."""
        return self is ChannelStatus.CONNECTED

    @property
    def can_send(self) -> bool:
        """Whether outbound delivery is expected to work in this state."""
        return self in (
            ChannelStatus.CONNECTED,
            ChannelStatus.DEGRADED,
            ChannelStatus.SEND_ONLY,
        )


@dataclass(slots=True)
class ChannelMessage:
    """A message received from or sent to a channel."""

    channel: str
    sender: str
    content: str
    message_id: str = ""
    conversation_id: str = ""
    session_id: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


# Type for message handler callbacks
ChannelHandler = Callable[[ChannelMessage], Optional[str]]


class BaseChannel(ABC):
    """Base class for all channel implementations.

    Subclasses must be registered via
    ``@ChannelRegistry.register("name")`` to become discoverable.
    """

    channel_id: str

    #: Human-readable explanation of the current status, set by adapters that
    #: can degrade (e.g. "discord.py is not installed, so no messages are
    #: received"). Empty means "nothing to add".
    _status_reason: str = ""

    def status_reason(self) -> str:
        """Return why :meth:`status` reports what it does, or ``""``.

        Non-abstract so existing adapters stay valid; ``DEGRADED``,
        ``SEND_ONLY`` and ``ERROR`` are the states a user cannot interpret
        without a reason.
        """
        return getattr(self, "_status_reason", "")

    def status_detail(self) -> Dict[str, Any]:
        """Return one machine-readable record describing this adapter.

        Every status surface (CLI, HTTP, doctor) uses this so no two of them
        can describe the same adapter differently.
        """
        status = self.status()
        return {
            "channel_id": str(getattr(self, "channel_id", "") or type(self).__name__),
            "status": status.value,
            "reason": self.status_reason() or "",
            "inbound": status.can_receive,
            "outbound": status.can_send,
        }

    def probe(self, timeout: float = 8.0) -> ChannelStatus:
        """Open the channel, observe the live state, then close it.

        This is the only supported way for a status command to answer "would
        this actually connect right now?". It is opt-in because it opens a
        socket or spawns a bridge. It never raises: a failure is reported
        through :meth:`status` and :meth:`status_reason`.

        A probe that is still ``CONNECTING`` when the timeout expires is
        reported as ``DEGRADED`` with an explicit reason. Returning
        ``CONNECTING`` from a finished probe would leave the caller guessing,
        and returning ``CONNECTED`` would be a claim nothing verified.

        The observed state and reason are kept in :meth:`last_probe` because
        the probe closes the connection afterwards; without that snapshot the
        caller would only see the deliberate ``DISCONNECTED``.
        """
        try:
            self.connect()
        except Exception as exc:  # noqa: BLE001 - reported, never raised
            try:
                self._status = ChannelStatus.ERROR
                self._status_reason = f"connect() raised {type(exc).__name__}: {exc}"
            except Exception:  # noqa: BLE001 - exotic adapter, keep probing honest
                pass
            return self._record_probe()

        try:
            deadline = time.monotonic() + max(0.0, float(timeout))
            while time.monotonic() < deadline:
                status = self.status()
                if status not in (
                    ChannelStatus.CONNECTING,
                    ChannelStatus.DISCONNECTED,
                ):
                    return self._record_probe(status)
                time.sleep(0.02)
            status = self.status()
            if status in (
                ChannelStatus.CONNECTING,
                ChannelStatus.DISCONNECTED,
            ):
                # connect() returned without any listener taking ownership of
                # the state. The adapter is running in the sense that it was
                # asked to connect, but nothing confirmed a live path.
                try:
                    self._status = ChannelStatus.DEGRADED
                    self._status_reason = (
                        "connect() did not confirm a live inbound connection "
                        f"within {timeout:g}s"
                    )
                except Exception:  # noqa: BLE001
                    pass
                return self._record_probe(ChannelStatus.DEGRADED)
            return self._record_probe(status)
        finally:
            try:
                self.disconnect()
            except Exception:  # noqa: BLE001 - closing is best effort
                pass

    def _record_probe(
        self,
        status: ChannelStatus | None = None,
    ) -> ChannelStatus:
        """Snapshot the probe result before :meth:`probe` disconnects."""
        status = status if status is not None else self.status()
        try:
            self._last_probe = {
                "status": status.value,
                "reason": self.status_reason() or "",
            }
        except Exception:  # noqa: BLE001 - exotic adapter
            pass
        return status

    def last_probe(self) -> Dict[str, Any]:
        """Return the most recent :meth:`probe` snapshot, or an empty dict."""
        return dict(getattr(self, "_last_probe", {}) or {})

    @abstractmethod
    def connect(self) -> None:
        """Establish connection to the channel gateway."""

    @abstractmethod
    def disconnect(self) -> None:
        """Close connection to the channel gateway."""

    @abstractmethod
    def send(
        self,
        channel: str,
        content: str,
        *,
        conversation_id: str = "",
        metadata: Dict[str, Any] | None = None,
    ) -> bool:
        """Send a message to a specific channel. Returns True on success.

        Canonical send contract shared by **every** channel adapter:

        ``channel``
            The DESTINATION identifier — the per-adapter native id of the
            place the message goes (Discord/Slack channel id, Telegram chat
            id, email recipient address, ...).  This is *not* the channel
            TYPE label.  An incoming :class:`ChannelMessage` carries that
            destination in its ``conversation_id`` field (``channel`` there
            is only the type label such as ``"discord"``), so dispatch code
            replying to a message must pass ``cm.conversation_id`` here.
        ``conversation_id``
            An optional reply/thread reference — the native id of the
            message being replied to (Discord ``message_reference``, Slack
            ``thread_ts``, Telegram ``reply_to_message_id``, email
            ``In-Reply-To``, ...).  When replying to an inbound message this
            should be ``cm.message_id``, never the channel id.  Passing a
            channel id here yields broken references (e.g. Discord
            ``MESSAGE_REFERENCE_UNKNOWN_MESSAGE``).
        """

    @abstractmethod
    def status(self) -> ChannelStatus:
        """Return the current connection status."""

    @abstractmethod
    def list_channels(self) -> List[str]:
        """Return list of available channel names."""

    @abstractmethod
    def on_message(self, handler: ChannelHandler) -> None:
        """Register a callback for incoming messages."""


__all__ = ["BaseChannel", "ChannelHandler", "ChannelMessage", "ChannelStatus"]
