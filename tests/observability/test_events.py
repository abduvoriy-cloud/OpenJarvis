"""Diagnostic event correlation, redaction, adapter and concurrency tests."""

from __future__ import annotations

import json
import threading
import time

from openjarvis.core.events import EventBus, EventType
from openjarvis.observability.events import (
    CORRELATION_FIELDS,
    DiagnosticEvent,
    DiagnosticEventLog,
    DiagnosticEventType,
    DiagnosticSeverity,
    EventBusDiagnosticAdapter,
)


def test_event_carries_only_available_identifiers():
    event = DiagnosticEvent(
        event_type=DiagnosticEventType.ACTION_STARTED,
        timestamp=100.0,
        message="started",
        session_id="sess-1",
        turn_id="turn-2",
        action_id="act-3",
        event_id=None,
        component_id="runtime",
    )
    data = event.to_dict()
    assert data["session_id"] == "sess-1"
    assert data["turn_id"] == "turn-2"
    assert data["action_id"] == "act-3"
    assert data["component_id"] == "runtime"
    assert "event_id" not in data
    # Missing identifiers are not filled with empty strings or defaults.
    assert all(
        data.get(name) not in ("", None) for name in CORRELATION_FIELDS if name in data
    )


def test_missing_identifiers_are_never_invented():
    event = DiagnosticEvent(
        event_type=DiagnosticEventType.RUNTIME_ERROR,
        timestamp=1.0,
        message="boom",
        session_id="   ",
        turn_id="",
        action_id=None,
    )
    data = event.to_dict()
    for name in CORRELATION_FIELDS:
        assert name not in data
    assert "event_id" not in event.to_dict()
    assert event.session_id is None
    assert event.turn_id is None
    assert event.action_id is None


def test_event_redacts_message_and_details_at_construction():
    event = DiagnosticEvent(
        event_type=DiagnosticEventType.RUNTIME_ERROR,
        timestamp=2.0,
        severity=DiagnosticSeverity.ERROR,
        message="request failed Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456",
        details={
            "api_key": "sk-abcdefghijklmnopqrstuvwxyz",
            "command": "rm -rf /tmp/x",
            "prompt_tokens": 42,
            "error": "password=hunter2",
        },
    )
    data = event.to_dict()
    dumped = json.dumps(data, allow_nan=False)
    for secret in (
        "abcdefghijklmnopqrstuvwxyz123456",
        "sk-abcdefghijklmnopqrstuvwxyz",
        "rm -rf",
        "hunter2",
    ):
        assert secret not in dumped
    assert data["details"]["api_key"] == "[REDACTED]"
    assert data["details"]["command"] == "[REDACTED]"
    assert data["details"]["prompt_tokens"] == 42
    # The event object itself is already redacted in memory.
    assert "hunter2" not in str(event.details)


def test_event_round_trip_and_json_safety():
    event = DiagnosticEvent(
        event_type=DiagnosticEventType.VERIFICATION_OUTCOME,
        timestamp=3.5,
        severity=DiagnosticSeverity.WARNING,
        message="not verified",
        action_id="act-9",
        details={"verification_status": "not_verified", "weird": object()},
    )
    payload = event.to_json()
    parsed = json.loads(payload)
    assert parsed["event_type"] == "verification_outcome"
    restored = DiagnosticEvent.from_dict(parsed)
    assert restored.action_id == "act-9"
    assert restored.event_type is DiagnosticEventType.VERIFICATION_OUTCOME
    assert restored.to_dict() == event.to_dict()
    json.dumps(event.to_dict(), allow_nan=False)

    nonfinite = DiagnosticEvent(
        event_type=DiagnosticEventType.HEALTH_CHANGED,
        timestamp=float("nan"),
        details={"latency": float("inf")},
    )
    json.dumps(nonfinite.to_dict(), allow_nan=False)


def test_event_bus_adapter_maps_correlates_and_filters_failure():
    bus = EventBus(record_history=True)
    log = DiagnosticEventLog()
    adapter = EventBusDiagnosticAdapter(log, bus=bus)

    published = bus.publish(
        EventType.TOOL_CALL_END,
        {
            "session_id": "s-1",
            "turn_id": "t-1",
            "action_id": "a-1",
            "event_id": "e-1",
            "component_id": "tool_runtime",
            "tool_name": "shell_exec",
            "arguments": "cat /etc/passwd",
            "api_key": "sk-abcdefghijklmnopqrstuvwxyz",
            "success": True,
        },
    )
    assert len(log) == 1
    recorded = log.recent(1)[0]
    assert recorded.event_type is DiagnosticEventType.ACTION_COMPLETED
    assert recorded.severity is DiagnosticSeverity.INFO
    assert recorded.session_id == "s-1"
    assert recorded.turn_id == "t-1"
    assert recorded.action_id == "a-1"
    assert recorded.event_id == "e-1"
    assert recorded.component_id == "tool_runtime"
    data = recorded.to_dict()
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in json.dumps(data)
    assert data["details"]["arguments"] == "[REDACTED]"

    bus.publish(EventType.TOOL_CALL_END, {"success": False, "error": "boom"})
    failed = log.recent(1)[0]
    assert failed.event_type is DiagnosticEventType.ACTION_FAILED
    assert failed.severity is DiagnosticSeverity.ERROR
    assert "session_id" not in failed.to_dict()

    # The adapter only subscribed; it did not publish extra events.
    assert len(bus.history) == 2
    assert bus.history[0] is published

    adapter.detach(bus)
    bus.publish(EventType.TOOL_CALL_END, {"success": True})
    assert len(log) == 2


def test_event_bus_adapter_isolates_subscriber_failures():
    class BrokenLog:
        def record(self, event):
            raise RuntimeError("disk full")

    bus = EventBus()
    adapter = EventBusDiagnosticAdapter(BrokenLog(), bus=bus)
    received = []
    bus.subscribe(EventType.TOOL_CALL_START, received.append)
    event = bus.publish(EventType.TOOL_CALL_START, {"action_id": "a-1"})
    assert received == [event]
    adapter.detach(bus)


def test_event_log_bounded_filters_and_observer_isolation():
    log = DiagnosticEventLog(max_events=5)

    def broken(_event):
        raise ValueError("observer failed")

    seen = []
    log.subscribe(broken)
    log.subscribe(seen.append)
    for index in range(8):
        log.emit(
            DiagnosticEventType.TASK_STATE_CHANGED,
            message=f"event-{index}",
            severity=DiagnosticSeverity.ERROR
            if index % 2 == 0
            else DiagnosticSeverity.INFO,
        )
    assert log.total_recorded == 8
    assert len(log) == 5
    assert len(seen) == 8
    recent = log.recent(10)
    assert [event.message for event in recent] == [
        "event-7",
        "event-6",
        "event-5",
        "event-4",
        "event-3",
    ]
    errors = log.errors(10)
    assert all(event.severity is DiagnosticSeverity.ERROR for event in errors)
    # Only the bounded window is retained: events 3..7, of which 4 and 6 errored.
    assert [event.message for event in errors] == ["event-6", "event-4"]


def test_concurrent_event_handling_is_thread_safe():
    log = DiagnosticEventLog(max_events=2000)
    errors: list[BaseException] = []

    def worker(worker_id: int) -> None:
        try:
            for index in range(100):
                log.emit(
                    DiagnosticEventType.RETRY_EXHAUSTED,
                    timestamp=float(index),
                    message=f"worker {worker_id} event {index}",
                    session_id=f"s-{worker_id}",
                    details={"index": index},
                )
        except BaseException as exc:  # pragma: no cover - surfaced by assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert log.total_recorded == 800
    assert len(log) == 800
    serialized = [event.to_json() for event in log.recent(800)]
    assert len(serialized) == 800
    assert all(isinstance(item, str) for item in serialized)


def test_event_adapter_records_recovery_and_unknown_outcome_types():
    log = DiagnosticEventLog()
    log.emit(
        DiagnosticEventType.RECOVERY_ATTEMPT,
        message="restarting worker",
        component_id="recovery",
        details={"attempt": 1},
    )
    log.emit(
        DiagnosticEventType.RECOVERY_OUTCOME,
        message="restart succeeded",
        component_id="recovery",
        details={"succeeded": True},
    )
    log.emit(DiagnosticEventType.UNKNOWN_OUTCOME, message="action not verified")
    assert [event.event_type for event in log.recent(3)] == [
        DiagnosticEventType.UNKNOWN_OUTCOME,
        DiagnosticEventType.RECOVERY_OUTCOME,
        DiagnosticEventType.RECOVERY_ATTEMPT,
    ]


def test_event_recording_overhead_is_bounded():
    log = DiagnosticEventLog(max_events=1000)
    start = time.perf_counter()
    for index in range(500):
        log.emit(
            DiagnosticEventType.ACTION_COMPLETED,
            message="tool completed",
            action_id=f"a-{index}",
            details={"tool": "shell_exec", "prompt_tokens": index},
        )
    elapsed = time.perf_counter() - start
    assert len(log) == 500
    # Generous bound so the test is stable on slow Windows machines; actual
    # recording is a few milliseconds.
    assert elapsed < 1.5
