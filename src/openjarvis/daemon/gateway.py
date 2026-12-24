"""GatewayDaemon — composes channels, sessions, agents, and scheduler.

The production server path (``jarvis serve`` / ``jarvis start``) builds the same
composition through ``create_app`` and ``ChannelBridge``.  This class is the
embeddable form for callers that want to own the lifecycle directly: ``start``
connects every configured channel and starts the agent scheduler; ``stop``
disconnects them and stops the scheduler again.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class GatewayDaemon:
    """Composes channels, sessions, agents, and scheduler into a daemon."""

    def __init__(
        self,
        config: Any = None,
        session_store: Any = None,
        agent_manager: Any = None,
        agent_scheduler: Any = None,
        event_bus: Any = None,
        channels: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._config = config
        self._session_store = session_store
        self._agent_manager = agent_manager
        self._agent_scheduler = agent_scheduler
        self._event_bus = event_bus
        self._channels: Dict[str, Any] = dict(channels or {})
        self._running = False

    @staticmethod
    def session_key(
        platform: str,
        chat_type: str,
        chat_id: str,
        thread_id: Optional[str],
    ) -> str:
        return f"agent:main:{platform}:{chat_type}:{chat_id}:{thread_id}"

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        """Connect channels, start the scheduler, and mark the daemon running."""
        if self._running:
            return
        for name, channel in self._channels.items():
            try:
                channel.connect()
            except Exception as exc:  # noqa: BLE001 - one channel must not block the rest
                if self._event_bus is not None:
                    try:
                        self._event_bus.emit(
                            f"gateway.channel_error:{name}",
                            {"channel": name, "error": str(exc)},
                        )
                    except Exception:
                        pass
        if self._agent_scheduler is not None:
            starter = getattr(self._agent_scheduler, "start", None)
            if callable(starter):
                starter()
        self._running = True

    def stop(self) -> None:
        """Stop the scheduler and disconnect every channel."""
        if not self._running:
            return
        if self._agent_scheduler is not None:
            stopper = getattr(self._agent_scheduler, "stop", None)
            if callable(stopper):
                try:
                    stopper()
                except Exception:
                    pass
        for channel in self._channels.values():
            try:
                channel.disconnect()
            except Exception:
                pass
        self._running = False

    def status(self) -> Dict[str, Any]:
        """Return a small, serialisable lifecycle snapshot."""
        channel_statuses: Dict[str, str] = {}
        for name, channel in self._channels.items():
            try:
                status = channel.status()
                channel_statuses[name] = str(getattr(status, "value", status))
            except Exception as exc:  # noqa: BLE001
                channel_statuses[name] = f"error:{type(exc).__name__}"
        return {
            "running": self._running,
            "channels": channel_statuses,
            "scheduler": self._agent_scheduler is not None,
            "agent_manager": self._agent_manager is not None,
            "sessions": self._session_store is not None,
        }
