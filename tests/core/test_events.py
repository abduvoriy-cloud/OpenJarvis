"""Tests for the pub/sub event bus."""

from __future__ import annotations

import logging
import threading
from copy import copy
from dataclasses import replace

import pytest

import openjarvis.core.events as event_module
from openjarvis.core.events import (
    Event,
    EventBus,
    EventType,
    get_event_bus,
    reset_event_bus,
)


class TestEventBus:
    def test_subscribe_and_publish(self) -> None:
        bus = EventBus()
        received: list[Event] = []
        bus.subscribe(EventType.INFERENCE_END, received.append)
        bus.publish(EventType.INFERENCE_END, {"model": "test"})
        assert len(received) == 1
        assert received[0].data["model"] == "test"

    def test_multiple_subscribers(self) -> None:
        bus = EventBus()
        a: list[Event] = []
        b: list[Event] = []
        bus.subscribe(EventType.TOOL_CALL_START, a.append)
        bus.subscribe(EventType.TOOL_CALL_START, b.append)
        bus.publish(EventType.TOOL_CALL_START)
        assert len(a) == 1
        assert len(b) == 1

    def test_failing_subscriber_does_not_starve_later_subscribers(self, caplog) -> None:
        bus = EventBus()
        received: list[Event] = []

        def fail(_event: Event) -> None:
            raise ValueError("boom")

        bus.subscribe(EventType.INFERENCE_END, fail)
        bus.subscribe(EventType.INFERENCE_END, received.append)

        with caplog.at_level(logging.ERROR, logger="openjarvis.core.events"):
            event = bus.publish(EventType.INFERENCE_END, {"model": "test"})

        assert received == [event]
        assert "boom" in caplog.text
        assert "inference_end" in caplog.text

    def test_publish_does_not_swallow_process_control_exceptions(self) -> None:
        bus = EventBus()

        def interrupt(_event: Event) -> None:
            raise KeyboardInterrupt

        bus.subscribe(EventType.INFERENCE_END, interrupt)

        try:
            bus.publish(EventType.INFERENCE_END)
        except KeyboardInterrupt:
            pass
        else:  # pragma: no cover - regression assertion
            raise AssertionError("KeyboardInterrupt should propagate")

    def test_unsubscribe(self) -> None:
        bus = EventBus()
        received: list[Event] = []
        bus.subscribe(EventType.MEMORY_STORE, received.append)
        bus.unsubscribe(EventType.MEMORY_STORE, received.append)
        bus.publish(EventType.MEMORY_STORE)
        assert len(received) == 0

    def test_unsubscribe_missing_callback_no_error(self) -> None:
        bus = EventBus()
        bus.unsubscribe(EventType.INFERENCE_START, lambda e: None)  # no-op

    def test_history_recording(self) -> None:
        bus = EventBus(record_history=True)
        bus.publish(EventType.INFERENCE_START)
        bus.publish(EventType.INFERENCE_END)
        assert len(bus.history) == 2

    def test_history_off_by_default(self) -> None:
        bus = EventBus()
        bus.publish(EventType.INFERENCE_START)
        assert len(bus.history) == 0

    def test_clear_history(self) -> None:
        bus = EventBus(record_history=True)
        bus.publish(EventType.AGENT_TURN_START)
        bus.clear_history()
        assert len(bus.history) == 0

    def test_publish_returns_event(self) -> None:
        bus = EventBus()
        event = bus.publish(EventType.TELEMETRY_RECORD, {"k": "v"})
        assert isinstance(event, Event)
        assert event.event_type == EventType.TELEMETRY_RECORD

    def test_tool_executor_attestation_is_bound_to_event_identity(self) -> None:
        bus = EventBus(record_history=True)
        observations = {}
        data = {
            "tool": "trusted.tool",
            "success": True,
            "verification": {
                "status": "verified",
                "verifier": "test.read_back",
                "evidence": {"content_read_back_matched": True},
            },
        }
        publish_tool_end = bus._tool_executor_event_publisher()

        def inspect_attestation(event: Event) -> None:
            observations["original"] = bus._tool_executor_event_snapshot(event)
            observations["copy"] = bus._tool_executor_event_snapshot(copy(event))
            observations["replacement"] = bus._tool_executor_event_snapshot(replace(event))
            event.event_type = EventType.TOOL_CALL_START
            observations["mutated_event_type"] = bus._tool_executor_event_snapshot(event)
            event.event_type = EventType.TOOL_CALL_END
            event.data["verification"]["evidence"]["content_read_back_matched"] = (
                False
            )
            event.data["tool"] = "attacker.claim"
            observations["after_data_mutation"] = bus._tool_executor_event_snapshot(event)

        bus.subscribe(EventType.TOOL_CALL_END, inspect_attestation)
        event = publish_tool_end(data)

        expected_verification = {
            "status": "verified",
            "verifier": "test.read_back",
            "evidence": {"content_read_back_matched": True},
        }
        assert observations["original"] == (
            expected_verification,
            True,
            "trusted.tool",
        )
        assert observations["copy"] is None
        assert observations["replacement"] is None
        assert observations["mutated_event_type"] is None
        assert observations["after_data_mutation"] == (
            expected_verification,
            True,
            "trusted.tool",
        )
        assert bus._tool_executor_event_snapshot(event) is None
        assert event._tool_executor_attestation is None
        assert bus.history[-1] is event

    def test_previous_module_level_capability_is_not_exported(self) -> None:
        assert not hasattr(event_module, "_TOOL_EXECUTOR_EVENT_CAPABILITY")
        assert not hasattr(event_module, "_TOOL_EXECUTOR_EVENT_ATTESTATION")
        with pytest.raises(ImportError):
            exec(
                "from openjarvis.core.events "
                "import _TOOL_EXECUTOR_EVENT_CAPABILITY"
            )

    def test_ordinary_publish_cannot_forge_tool_executor_attestation(self) -> None:
        bus = EventBus()
        observations = []
        bus.subscribe(
            EventType.TOOL_CALL_END,
            lambda event: observations.append(
                bus._tool_executor_event_snapshot(event)
            ),
        )

        event = bus.publish(
            EventType.TOOL_CALL_END,
            {
                "success": True,
                "verification": {
                    "status": "verified",
                    "verifier": "forged",
                    "evidence": {"content_read_back_matched": True},
                },
                "_tool_executor_attestation": "trusted",
                "_trace_provenance": "trace_collector_v1",
            },
        )

        assert observations == [None]
        assert bus._tool_executor_event_snapshot(event) is None
        assert event._tool_executor_attestation is None

    def test_different_event_types_isolated(self) -> None:
        bus = EventBus()
        a: list[Event] = []
        bus.subscribe(EventType.INFERENCE_START, a.append)
        bus.publish(EventType.INFERENCE_END)
        assert len(a) == 0

    def test_thread_safety(self) -> None:
        bus = EventBus(record_history=True)
        n = 100

        def worker() -> None:
            for _ in range(n):
                thread_name = threading.current_thread().name
                bus.publish(EventType.INFERENCE_END, {"t": thread_name})

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(bus.history) == 4 * n


class TestAgentEventTypes:
    def test_agent_tick_events_exist(self):
        from openjarvis.core.events import EventType

        assert EventType.AGENT_TICK_START
        assert EventType.AGENT_TICK_END
        assert EventType.AGENT_TICK_ERROR

    def test_agent_operational_events_exist(self):
        from openjarvis.core.events import EventType

        assert EventType.AGENT_BUDGET_EXCEEDED
        assert EventType.AGENT_STALL_DETECTED
        assert EventType.AGENT_MESSAGE_RECEIVED
        assert EventType.AGENT_CHECKPOINT_SAVED


class TestSingleton:
    def test_get_event_bus_returns_same_instance(self) -> None:
        reset_event_bus()
        a = get_event_bus()
        b = get_event_bus()
        assert a is b

    def test_reset_replaces_instance(self) -> None:
        reset_event_bus()
        a = get_event_bus()
        reset_event_bus()
        b = get_event_bus()
        assert a is not b
