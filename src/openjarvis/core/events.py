"""Thread-safe pub/sub event bus for inter-primitive telemetry.

Extends IPW's ``EventRecorder`` into a full publish/subscribe system so that
any primitive can emit events (e.g. ``INFERENCE_END``) and any other primitive can
react without direct coupling.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional  # noqa: I001

logger = logging.getLogger(__name__)

@dataclass(frozen=True, slots=True)
class _ToolExecutorAttestation:
    capability: object
    event_id: int
    verification: tuple[Any, Any, Any]
    execution_success: Any
    tool_name: Any
    #: The executor-minted receipt for this execution, or ``None``. This is the
    #: only artifact the trace layer may turn into trusted storage metadata;
    #: the ``verification`` tuple above is a display convenience and is not
    #: itself proof of anything.
    receipt: Any = None


# ---------------------------------------------------------------------------
# Event taxonomy
# ---------------------------------------------------------------------------


class EventType(str, Enum):
    """Supported event categories."""

    INFERENCE_START = "inference_start"
    INFERENCE_END = "inference_end"
    TOOL_CALL_START = "tool_call_start"
    TOOL_CALL_END = "tool_call_end"
    MEMORY_STORE = "memory_store"
    MEMORY_RETRIEVE = "memory_retrieve"
    CHAT_EXCHANGE_COMPLETED = "chat_exchange_completed"
    AGENT_TURN_START = "agent_turn_start"
    AGENT_TURN_END = "agent_turn_end"
    TELEMETRY_RECORD = "telemetry_record"
    TRACE_STEP = "trace_step"
    TRACE_COMPLETE = "trace_complete"
    CHANNEL_MESSAGE_RECEIVED = "channel_message_received"
    CHANNEL_MESSAGE_SENT = "channel_message_sent"
    SECURITY_SCAN = "security_scan"
    SECURITY_ALERT = "security_alert"
    SECURITY_BLOCK = "security_block"
    SCHEDULER_TASK_START = "scheduler_task_start"
    SCHEDULER_TASK_END = "scheduler_task_end"
    BATCH_START = "batch_start"
    BATCH_END = "batch_end"
    # Phase 14 — Agent Hardening & Security
    TOOL_TIMEOUT = "tool_timeout"
    LOOP_GUARD_TRIGGERED = "loop_guard_triggered"
    CAPABILITY_DENIED = "capability_denied"
    TAINT_VIOLATION = "taint_violation"
    RATE_LIMITED = "rate_limited"
    # Phase 15 — Workflow, Skills, Sessions
    WORKFLOW_START = "workflow_start"
    WORKFLOW_NODE_START = "workflow_node_start"
    WORKFLOW_NODE_END = "workflow_node_end"
    WORKFLOW_END = "workflow_end"
    SKILL_EXECUTE_START = "skill_execute_start"
    SKILL_EXECUTE_END = "skill_execute_end"
    SESSION_START = "session_start"
    SESSION_END = "session_end"
    # Phase 16 — A2A Protocol
    A2A_TASK_RECEIVED = "a2a_task_received"
    A2A_TASK_COMPLETED = "a2a_task_completed"
    # Phase 22 — Operators
    OPERATOR_TICK_START = "operator_tick_start"
    OPERATOR_TICK_END = "operator_tick_end"
    # Managed agent lifecycle (distinct from OPERATOR_TICK_* for the operator subsystem)
    AGENT_TICK_START = "agent_tick_start"
    AGENT_TICK_END = "agent_tick_end"
    AGENT_TICK_ERROR = "agent_tick_error"
    AGENT_BUDGET_EXCEEDED = "agent_budget_exceeded"
    AGENT_STALL_DETECTED = "agent_stall_detected"
    AGENT_LEARNING_STARTED = "agent_learning_started"
    AGENT_LEARNING_COMPLETED = "agent_learning_completed"
    AGENT_MESSAGE_RECEIVED = "agent_message_received"
    AGENT_CHECKPOINT_SAVED = "agent_checkpoint_saved"
    # Phase 25 — Configuration Optimization
    OPTIMIZE_RUN_START = "optimize_run_start"
    OPTIMIZE_TRIAL_START = "optimize_trial_start"
    OPTIMIZE_TRIAL_END = "optimize_trial_end"
    OPTIMIZE_RUN_END = "optimize_run_end"
    FEEDBACK_RECEIVED = "feedback_received"


@dataclass(slots=True)
class Event:
    """A single event published on the bus."""

    event_type: EventType
    timestamp: float
    data: Dict[str, Any] = field(default_factory=dict)
    _tool_executor_attestation: Optional[_ToolExecutorAttestation] = field(
        default=None,
        repr=False,
        compare=False,
    )


# Type alias for subscriber callbacks
Subscriber = Callable[[Event], None]


# ---------------------------------------------------------------------------
# EventBus
# ---------------------------------------------------------------------------


class EventBus:
    """Thread-safe publish/subscribe event bus.

    Subscribers are called synchronously in registration order within the
    publishing thread.  An optional *record_history* flag retains all
    published events for later inspection (useful in tests/telemetry).
    """

    def __init__(self, *, record_history: bool = False) -> None:
        self._subscribers: Dict[EventType, List[Subscriber]] = {}
        self._lock = threading.Lock()
        self._record_history = record_history
        self._history: List[Event] = []
        self.__tool_executor_capability = object()

    # -- subscribe / unsubscribe --------------------------------------------

    def subscribe(self, event_type: EventType, callback: Subscriber) -> None:
        """Register *callback* to be called whenever *event_type* is published."""
        with self._lock:
            self._subscribers.setdefault(event_type, []).append(callback)

    def unsubscribe(self, event_type: EventType, callback: Subscriber) -> None:
        """Remove *callback* from listeners for *event_type*."""
        with self._lock:
            listeners = self._subscribers.get(event_type, [])
            try:
                listeners.remove(callback)
            except ValueError:
                pass  # Callback already removed — idempotent

    # -- publish ------------------------------------------------------------

    def publish(
        self,
        event_type: EventType,
        data: Optional[Dict[str, Any]] = None,
    ) -> Event:
        """Create and dispatch an event to all subscribers.

        Returns the published ``Event`` instance.
        """
        return self._publish(event_type, data)

    def _tool_executor_event_publisher(self) -> Callable[[Dict[str, Any]], Event]:
        """Create an executor-scoped publisher for internal tool completion events.

        This private in-process capability prevents ordinary ``publish`` callers
        from asserting execution provenance. It is not a sandbox against hostile
        Python code that can introspect or mutate objects in this process.
        """
        capability = self.__tool_executor_capability

        def publish(data: Dict[str, Any]) -> Event:
            return self._publish_tool_call_end(data, capability)

        return publish

    def _publish_tool_call_end(
        self,
        data: Dict[str, Any],
        capability: object,
    ) -> Event:
        if capability is not self.__tool_executor_capability:
            raise PermissionError("Invalid tool event publisher capability")
        return self._publish(EventType.TOOL_CALL_END, data, capability=capability)

    def _tool_executor_event_snapshot(
        self,
        event: Any,
    ) -> Optional[tuple[Dict[str, Any], Any, Any]]:
        """Return a detached snapshot only for this bus's live executor event."""
        if not isinstance(event, Event) or event.event_type != EventType.TOOL_CALL_END:
            return None
        attestation = event._tool_executor_attestation
        if (
            not isinstance(attestation, _ToolExecutorAttestation)
            or attestation.capability is not self.__tool_executor_capability
            or attestation.event_id != id(event)
        ):
            return None

        status, verifier, evidence = attestation.verification
        if type(evidence) is tuple:
            evidence = dict(evidence)
        return (
            {
                "status": status,
                "verifier": verifier,
                "evidence": evidence,
            },
            attestation.execution_success,
            attestation.tool_name,
        )

    def _tool_executor_attested_receipt(self, event: Any) -> Any:
        """Return the executor-minted receipt for this live event, else ``None``.

        Mirrors :meth:`_tool_executor_event_snapshot`'s authenticity checks.
        Unlike the snapshot, the value returned here is a receipt, and only
        ``core.verification`` can turn a receipt into trusted evidence — which
        is what lets the trace layer authenticate a ``verified`` record without
        trusting anything the event's ``data`` dict says.
        """
        if not isinstance(event, Event) or event.event_type != EventType.TOOL_CALL_END:
            return None
        attestation = event._tool_executor_attestation
        if (
            not isinstance(attestation, _ToolExecutorAttestation)
            or attestation.capability is not self.__tool_executor_capability
            or attestation.event_id != id(event)
        ):
            return None
        return attestation.receipt

    def _publish(
        self,
        event_type: EventType,
        data: Optional[Dict[str, Any]],
        *,
        capability: object | None = None,
    ) -> Event:
        event = Event(event_type=event_type, timestamp=time.time(), data=data or {})
        if (
            event_type == EventType.TOOL_CALL_END
            and capability is self.__tool_executor_capability
        ):
            verification = event.data.get("verification")
            if type(verification) is dict:
                evidence = verification.get("evidence")
                if type(evidence) is dict:
                    evidence = tuple(evidence.items())
                event._tool_executor_attestation = _ToolExecutorAttestation(
                    capability=capability,
                    event_id=id(event),
                    verification=(
                        verification.get("status"),
                        verification.get("verifier"),
                        evidence,
                    ),
                    execution_success=event.data.get("success"),
                    tool_name=event.data.get("tool"),
                    receipt=event.data.get("_verification_receipt"),
                )
        with self._lock:
            if self._record_history:
                self._history.append(event)
            listeners = list(self._subscribers.get(event_type, []))

        try:
            for callback in listeners:
                try:
                    callback(event)
                except Exception:
                    # Subscribers are observers: one broken observer must neither
                    # interrupt the publisher nor starve later subscribers.
                    logger.exception(
                        "Event subscriber %r failed while handling %s",
                        callback,
                        event_type.value,
                    )
        finally:
            event._tool_executor_attestation = None

        return event

    # -- history ------------------------------------------------------------

    @property
    def history(self) -> List[Event]:
        """Return a copy of all recorded events (empty if recording is off)."""
        with self._lock:
            return list(self._history)

    def clear_history(self) -> None:
        """Discard all recorded events."""
        with self._lock:
            self._history.clear()


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

_bus: Optional[EventBus] = None
_bus_lock = threading.Lock()


def get_event_bus(*, record_history: bool = False) -> EventBus:
    """Return the module-level ``EventBus`` singleton, creating it if needed."""
    global _bus
    with _bus_lock:
        if _bus is None:
            _bus = EventBus(record_history=record_history)
        return _bus


def reset_event_bus() -> None:
    """Replace the singleton with a fresh instance (for tests)."""
    global _bus
    with _bus_lock:
        _bus = None


__all__ = [
    "Event",
    "EventBus",
    "EventType",
    "Subscriber",
    "get_event_bus",
    "reset_event_bus",
]
