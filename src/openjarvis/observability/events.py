"""Structured diagnostic events for observability.

The observability layer is a *consumer* of runtime signals.  It never executes
actions, never mutates the event bus and never invents identifiers that the
caller did not provide.  Correlation identifiers are carried only when they are
actually available:

``session_id``, ``turn_id``, ``action_id``, ``event_id``, ``component_id`` and
``timestamp``.

Events hold redacted, bounded data from the moment they are constructed, so an
in-memory diagnostic log cannot become a credential or private-content copy.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from openjarvis.core.events import Event, EventBus, EventType
from openjarvis.observability.redaction import (
    DEFAULT_MAX_ITEMS,
    json_safe,
    redact_text,
    redact_value,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

CORRELATION_FIELDS: tuple[str, ...] = (
    "session_id",
    "turn_id",
    "action_id",
    "event_id",
    "component_id",
)


class DiagnosticEventType(str, Enum):
    """Structured diagnostic categories.

    Includes every category Mission 7C requires: component lifecycle, health
    changes, task lifecycle, action execution, verification, recovery, retry
    exhaustion, cancellation, orphan operations, unknown outcomes, resource and
    model availability, and runtime errors.
    """

    COMPONENT_STARTUP = "component_startup"
    COMPONENT_SHUTDOWN = "component_shutdown"
    HEALTH_CHANGED = "health_changed"
    TASK_STATE_CHANGED = "task_state_changed"
    ACTION_STARTED = "action_started"
    ACTION_COMPLETED = "action_completed"
    ACTION_FAILED = "action_failed"
    ACTION_CANCELLED = "action_cancelled"
    VERIFICATION_OUTCOME = "verification_outcome"
    RECOVERY_ATTEMPT = "recovery_attempt"
    RECOVERY_OUTCOME = "recovery_outcome"
    RETRY_EXHAUSTED = "retry_exhausted"
    CANCELLATION_REQUESTED = "cancellation_requested"
    ORPHAN_OPERATION = "orphan_operation"
    UNKNOWN_OUTCOME = "unknown_outcome"
    RESOURCE_AVAILABILITY = "resource_availability"
    MODEL_AVAILABILITY = "model_availability"
    RUNTIME_ERROR = "runtime_error"
    SECURITY_EVENT = "security_event"


class DiagnosticSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


_SEVERITY_ORDER: dict[DiagnosticSeverity, int] = {
    DiagnosticSeverity.INFO: 10,
    DiagnosticSeverity.WARNING: 20,
    DiagnosticSeverity.ERROR: 30,
    DiagnosticSeverity.CRITICAL: 40,
}


def _clean_identifier(value: Any) -> Optional[str]:
    """Return a stripped identifier only when one was really supplied."""
    if not isinstance(value, str):
        return None
    cleaned = redact_text(value.strip(), max_length=200)
    return cleaned or None


def _coerce_event_type(value: Any) -> DiagnosticEventType:
    if isinstance(value, DiagnosticEventType):
        return value
    try:
        return DiagnosticEventType(str(value))
    except ValueError as exc:
        raise ValueError(f"Unknown diagnostic event type: {value!r}") from exc


def _coerce_severity(value: Any) -> DiagnosticSeverity:
    if isinstance(value, DiagnosticSeverity):
        return value
    try:
        return DiagnosticSeverity(str(value))
    except ValueError as exc:
        raise ValueError(f"Unknown diagnostic severity: {value!r}") from exc


@dataclass(frozen=True, slots=True)
class DiagnosticEvent:
    """One redacted, JSON-serializable diagnostic event.

    Missing correlation identifiers stay ``None`` and are omitted by
    :meth:`to_dict`; no dummy or generated identifier is ever substituted.
    """

    event_type: DiagnosticEventType
    timestamp: float
    severity: DiagnosticSeverity = DiagnosticSeverity.INFO
    message: str = ""
    session_id: Optional[str] = None
    turn_id: Optional[str] = None
    action_id: Optional[str] = None
    event_id: Optional[str] = None
    component_id: Optional[str] = None
    details: Mapping[str, Any] = field(default_factory=dict)
    source: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_type", _coerce_event_type(self.event_type))
        object.__setattr__(self, "severity", _coerce_severity(self.severity))

        stamp = self.timestamp
        if not isinstance(stamp, (int, float)) or not math.isfinite(float(stamp)):
            stamp = time.time()
        object.__setattr__(self, "timestamp", float(stamp))

        object.__setattr__(self, "message", redact_text(self.message, max_length=300))
        object.__setattr__(self, "source", redact_text(self.source, max_length=120))
        for name in CORRELATION_FIELDS:
            object.__setattr__(self, name, _clean_identifier(getattr(self, name)))

        raw_details = self.details
        if isinstance(raw_details, Mapping):
            safe_details = redact_value(dict(raw_details), max_items=DEFAULT_MAX_ITEMS)
            if not isinstance(safe_details, dict):
                safe_details = {"value": safe_details}
        elif raw_details is None:
            safe_details = {}
        else:
            safe_details = {"value": redact_value(raw_details)}
        object.__setattr__(self, "details", safe_details)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe dictionary omitting unavailable identifiers."""
        out: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "event_type": self.event_type.value,
            "timestamp": self.timestamp,
            "severity": self.severity.value,
            "message": self.message,
        }
        for name in CORRELATION_FIELDS:
            value = getattr(self, name)
            if value:
                out[name] = value
        if self.source:
            out["source"] = self.source
        if self.details:
            out["details"] = redact_value(dict(self.details))
        return json_safe(out)

    def to_json(self) -> str:
        """Stable JSON serialization safe for logs and diagnostics files."""
        return json.dumps(
            self.to_dict(),
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DiagnosticEvent":
        """Rebuild an event from a dictionary (round-trip helper)."""
        if not isinstance(data, Mapping):
            raise TypeError("DiagnosticEvent.from_dict expects a mapping")
        identifiers = {
            name: data.get(name)
            for name in CORRELATION_FIELDS
            if data.get(name) not in (None, "")
        }
        return cls(
            event_type=data.get("event_type", DiagnosticEventType.RUNTIME_ERROR),
            timestamp=data.get("timestamp", time.time()),
            severity=data.get("severity", DiagnosticSeverity.INFO),
            message=str(data.get("message", "") or ""),
            details=data.get("details")
            if isinstance(data.get("details"), Mapping)
            else {},
            source=str(data.get("source", "") or ""),
            **identifiers,
        )


class DiagnosticEventLog:
    """Thread-safe, bounded in-memory diagnostic event log.

    This is deliberately *not* a database.  Durable history stays in the
    existing stores; this log only keeps a bounded recent window for the
    current process and fans events out to read-only observers.
    """

    def __init__(self, *, max_events: int = 1000) -> None:
        if max_events < 1:
            raise ValueError("max_events must be >= 1")
        self._max_events = int(max_events)
        self._events: deque[DiagnosticEvent] = deque(maxlen=self._max_events)
        self._lock = threading.RLock()
        self._subscribers: list[Callable[[DiagnosticEvent], None]] = []
        self._total_recorded = 0

    @property
    def max_events(self) -> int:
        return self._max_events

    @property
    def total_recorded(self) -> int:
        with self._lock:
            return self._total_recorded

    def __len__(self) -> int:
        with self._lock:
            return len(self._events)

    def subscribe(self, callback: Callable[[DiagnosticEvent], None]) -> None:
        with self._lock:
            self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[DiagnosticEvent], None]) -> None:
        with self._lock:
            try:
                self._subscribers.remove(callback)
            except ValueError:
                pass

    def record(self, event: DiagnosticEvent) -> DiagnosticEvent:
        """Append *event* (already redacted at construction) and notify observers."""
        if not isinstance(event, DiagnosticEvent):
            raise TypeError("DiagnosticEventLog.record expects a DiagnosticEvent")
        with self._lock:
            self._events.append(event)
            self._total_recorded += 1
            subscribers = list(self._subscribers)
        # Observers must never break recording or each other.
        for callback in subscribers:
            try:
                callback(event)
            except Exception:  # noqa: BLE001 - observer failure is isolated
                logger.debug("Diagnostic event observer failed")
        return event

    def emit(
        self,
        event_type: DiagnosticEventType | str,
        *,
        message: str = "",
        severity: DiagnosticSeverity | str = DiagnosticSeverity.INFO,
        timestamp: Optional[float] = None,
        details: Optional[Mapping[str, Any]] = None,
        source: str = "",
        session_id: Optional[str] = None,
        turn_id: Optional[str] = None,
        action_id: Optional[str] = None,
        event_id: Optional[str] = None,
        component_id: Optional[str] = None,
    ) -> DiagnosticEvent:
        """Construct and record an event.  Never invents missing identifiers."""
        event = DiagnosticEvent(
            event_type=event_type,  # type: ignore[arg-type]
            timestamp=time.time() if timestamp is None else timestamp,
            severity=severity,  # type: ignore[arg-type]
            message=message,
            session_id=session_id,
            turn_id=turn_id,
            action_id=action_id,
            event_id=event_id,
            component_id=component_id,
            details=details or {},
            source=source,
        )
        return self.record(event)

    def recent(
        self,
        limit: int = 50,
        *,
        event_types: Optional[Sequence[DiagnosticEventType | str]] = None,
        min_severity: Optional[DiagnosticSeverity | str] = None,
    ) -> list[DiagnosticEvent]:
        """Return up to *limit* events, newest first."""
        if limit <= 0:
            return []
        wanted: Optional[set[DiagnosticEventType]] = None
        if event_types is not None:
            wanted = {_coerce_event_type(item) for item in event_types}
        minimum: Optional[DiagnosticSeverity] = None
        if min_severity is not None:
            minimum = _coerce_severity(min_severity)
        with self._lock:
            snapshot = reversed(self._events)
            out: list[DiagnosticEvent] = []
            for event in snapshot:
                if wanted is not None and event.event_type not in wanted:
                    continue
                if minimum is not None and (
                    _SEVERITY_ORDER[event.severity] < _SEVERITY_ORDER[minimum]
                ):
                    continue
                out.append(event)
                if len(out) >= limit:
                    break
            return out

    def errors(self, limit: int = 20) -> list[DiagnosticEvent]:
        """Recent events at ERROR or CRITICAL severity, newest first."""
        if limit <= 0:
            return []
        with self._lock:
            out = [
                event
                for event in reversed(self._events)
                if _SEVERITY_ORDER[event.severity]
                >= _SEVERITY_ORDER[DiagnosticSeverity.ERROR]
            ]
            return out[:limit]

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


# ---------------------------------------------------------------------------
# EventBus adapter (subscription only; the bus itself is never modified)
# ---------------------------------------------------------------------------

#: Existing EventBus event types that map onto diagnostic categories.  Any bus
#: type not listed here is simply not subscribed to; the adapter never invents
#: synthetic bus events.
DEFAULT_EVENT_MAP: dict[EventType, DiagnosticEventType] = {
    EventType.INFERENCE_START: DiagnosticEventType.ACTION_STARTED,
    EventType.INFERENCE_END: DiagnosticEventType.ACTION_COMPLETED,
    EventType.TOOL_CALL_START: DiagnosticEventType.ACTION_STARTED,
    EventType.TOOL_CALL_END: DiagnosticEventType.ACTION_COMPLETED,
    EventType.TOOL_TIMEOUT: DiagnosticEventType.RUNTIME_ERROR,
    EventType.LOOP_GUARD_TRIGGERED: DiagnosticEventType.RUNTIME_ERROR,
    EventType.SECURITY_SCAN: DiagnosticEventType.SECURITY_EVENT,
    EventType.SECURITY_ALERT: DiagnosticEventType.SECURITY_EVENT,
    EventType.SECURITY_BLOCK: DiagnosticEventType.SECURITY_EVENT,
    EventType.CAPABILITY_DENIED: DiagnosticEventType.SECURITY_EVENT,
    EventType.TAINT_VIOLATION: DiagnosticEventType.SECURITY_EVENT,
    EventType.RATE_LIMITED: DiagnosticEventType.SECURITY_EVENT,
    EventType.SCHEDULER_TASK_START: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.SCHEDULER_TASK_END: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.AGENT_TURN_START: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.AGENT_TURN_END: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.SESSION_START: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.SESSION_END: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.WORKFLOW_START: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.WORKFLOW_NODE_START: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.WORKFLOW_NODE_END: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.WORKFLOW_END: DiagnosticEventType.TASK_STATE_CHANGED,
    EventType.SKILL_EXECUTE_START: DiagnosticEventType.ACTION_STARTED,
    EventType.SKILL_EXECUTE_END: DiagnosticEventType.ACTION_COMPLETED,
    EventType.AGENT_TICK_ERROR: DiagnosticEventType.RUNTIME_ERROR,
    EventType.AGENT_BUDGET_EXCEEDED: DiagnosticEventType.RUNTIME_ERROR,
    EventType.AGENT_STALL_DETECTED: DiagnosticEventType.RUNTIME_ERROR,
    EventType.OPERATOR_TICK_END: DiagnosticEventType.TASK_STATE_CHANGED,
}

_ERROR_BUS_TYPES = frozenset(
    {
        EventType.TOOL_TIMEOUT,
        EventType.LOOP_GUARD_TRIGGERED,
        EventType.SECURITY_ALERT,
        EventType.SECURITY_BLOCK,
        EventType.TAINT_VIOLATION,
        EventType.CAPABILITY_DENIED,
        EventType.RATE_LIMITED,
        EventType.AGENT_TICK_ERROR,
        EventType.AGENT_BUDGET_EXCEEDED,
        EventType.AGENT_STALL_DETECTED,
    }
)

_WARNING_BUS_TYPES = frozenset({EventType.SECURITY_SCAN})


class EventBusDiagnosticAdapter:
    """Subscribe to an existing :class:`EventBus` and record diagnostic events.

    Read-only with respect to the bus: it only calls ``subscribe`` /
    ``unsubscribe`` and never publishes or mutates events.
    """

    def __init__(
        self,
        event_log: DiagnosticEventLog,
        *,
        event_map: Optional[Mapping[EventType, DiagnosticEventType]] = None,
        bus: Optional[EventBus] = None,
    ) -> None:
        self._log = event_log
        self._map = dict(DEFAULT_EVENT_MAP if event_map is None else event_map)
        self._attached: list[tuple[EventBus, list[EventType]]] = []
        self._lock = threading.RLock()
        if bus is not None:
            self.attach(bus)

    @property
    def mapped_event_types(self) -> tuple[EventType, ...]:
        return tuple(self._map.keys())

    def attach(self, bus: EventBus) -> None:
        """Subscribe the adapter to every mapped event type on *bus*."""
        with self._lock:
            if any(existing is bus for existing, _ in self._attached):
                return
            subscribed: list[EventType] = []
            for bus_type in self._map:
                bus.subscribe(bus_type, self._on_event)
                subscribed.append(bus_type)
            self._attached.append((bus, subscribed))

    def detach(self, bus: EventBus) -> None:
        with self._lock:
            remaining: list[tuple[EventBus, list[EventType]]] = []
            for existing, subscribed in self._attached:
                if existing is bus:
                    for bus_type in subscribed:
                        bus.unsubscribe(bus_type, self._on_event)
                else:
                    remaining.append((existing, subscribed))
            self._attached = remaining

    def detach_all(self) -> None:
        with self._lock:
            attached = list(self._attached)
            self._attached = []
        for bus, subscribed in attached:
            for bus_type in subscribed:
                bus.unsubscribe(bus_type, self._on_event)

    def _severity_for(self, event: Event) -> DiagnosticSeverity:
        if event.event_type in _ERROR_BUS_TYPES:
            return DiagnosticSeverity.ERROR
        if event.event_type in _WARNING_BUS_TYPES:
            return DiagnosticSeverity.WARNING
        data = event.data if isinstance(event.data, Mapping) else {}
        if data.get("success") is False:
            return DiagnosticSeverity.ERROR
        return DiagnosticSeverity.INFO

    def _component_id_for(self, event: Event) -> Optional[str]:
        data = event.data if isinstance(event.data, Mapping) else {}
        for key in ("component_id", "component"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    def convert(self, event: Event) -> Optional[DiagnosticEvent]:
        """Convert one bus event without inventing missing fields."""
        mapped = self._map.get(event.event_type)
        if mapped is None:
            return None
        data = dict(event.data) if isinstance(event.data, Mapping) else {}
        severity = self._severity_for(event)

        if mapped is DiagnosticEventType.ACTION_COMPLETED and (
            data.get("success") is False or bool(data.get("error"))
        ):
            mapped = DiagnosticEventType.ACTION_FAILED
            severity = DiagnosticSeverity.ERROR

        identifiers: dict[str, str] = {}
        for name in CORRELATION_FIELDS:
            value = data.get(name)
            if isinstance(value, str) and value.strip():
                identifiers[name] = value.strip()
        component_id = identifiers.get("component_id") or self._component_id_for(event)
        if component_id:
            identifiers["component_id"] = component_id

        # Correlation identifiers are also useful inside details when present,
        # but keeping them top-level means callers can filter consistently.
        details = {
            key: value
            for key, value in data.items()
            if key not in CORRELATION_FIELDS and key != "component"
        }
        details["bus_event_type"] = event.event_type.value
        state = data.get("state") or data.get("status")
        if state is not None:
            details.setdefault("state", state)

        message = (
            f"{event.event_type.value}"
            if not details.get("message")
            else str(details.pop("message"))
        )
        return DiagnosticEvent(
            event_type=mapped,
            timestamp=event.timestamp,
            severity=severity,
            message=message,
            details=details,
            source=f"event_bus:{event.event_type.value}",
            **identifiers,
        )

    def _on_event(self, event: Event) -> None:
        """Bus subscriber entry point.  Never raises into the publisher."""
        try:
            converted = self.convert(event)
            if converted is not None:
                self._log.record(converted)
        except Exception:  # noqa: BLE001 - observability must not break runtime
            logger.debug("Diagnostic event adapter failed to convert an event")


__all__ = [
    "CORRELATION_FIELDS",
    "DEFAULT_EVENT_MAP",
    "SCHEMA_VERSION",
    "DiagnosticEvent",
    "DiagnosticEventLog",
    "DiagnosticEventType",
    "DiagnosticSeverity",
    "EventBusDiagnosticAdapter",
]
