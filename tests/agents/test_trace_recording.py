"""Tests for trace recording in AgentExecutor."""

from __future__ import annotations

from unittest.mock import patch

from openjarvis.agents._stubs import AgentResult
from openjarvis.agents.executor import AgentExecutor
from openjarvis.agents.manager import AgentManager
from openjarvis.core.events import EventBus, EventType
from openjarvis.traces.store import TraceStore


def test_executor_records_trace(tmp_path):
    """execute_tick records a trace with steps to TraceStore."""
    mgr = AgentManager(str(tmp_path / "agents.db"))
    trace_store = TraceStore(str(tmp_path / "traces.db"))
    bus = EventBus()
    executor = AgentExecutor(mgr, bus, trace_store=trace_store)

    agent = mgr.create_agent("trace-test")

    def fake_invoke(agent_dict):
        bus.publish(
            EventType.TOOL_CALL_START,
            {
                "agent": agent_dict["id"],
                "tool": "web_search",
                "args": {"query": "test"},
            },
        )
        bus.publish(
            EventType.TOOL_CALL_END,
            {
                "agent": agent_dict["id"],
                "tool": "web_search",
                "result": "search results...",
                "duration": 0.5,
            },
        )
        return AgentResult(content="found it", metadata={"tokens_used": 100})

    with patch.object(executor, "_invoke_agent", side_effect=fake_invoke):
        executor.execute_tick(agent["id"])

    traces = trace_store.list_traces(agent=agent["id"])
    assert len(traces) == 1
    assert traces[0].agent == agent["id"]
    assert traces[0].outcome == "success"
    assert len(traces[0].steps) == 1
    assert traces[0].steps[0].step_type.value == "tool_call"
    assert traces[0].steps[0].input["tool"] == "web_search"
    assert traces[0].total_latency_seconds > 0

    mgr.close()
    trace_store.close()


class _FrozenWallClock:
    """``time.time()`` frozen; ``perf_counter`` still real.

    ``time.time()`` ticks every ~15.6 ms on this Windows host (measured: 2000
    of 2000 back-to-back calls returned the same value), so a short tick timed
    with it recorded ``total_latency_seconds == 0.0`` -- a trace claiming the
    agent finished instantly. Freezing the wall clock makes that failure
    deterministic instead of load-dependent.
    """

    def __init__(self) -> None:
        import time as _time

        self._real = _time
        self.perf_counter = _time.perf_counter
        self.monotonic = _time.monotonic
        self.sleep = _time.sleep

    def time(self) -> float:
        return 1_700_000_000.0


def test_trace_latency_survives_a_frozen_wall_clock(tmp_path, monkeypatch):
    """The duration must not come from the coarse wall clock."""
    from openjarvis.agents import executor as executor_module

    frozen = _FrozenWallClock()
    monkeypatch.setattr(executor_module, "time", frozen)

    mgr = AgentManager(str(tmp_path / "agents.db"))
    trace_store = TraceStore(str(tmp_path / "traces.db"))
    bus = EventBus()
    executor = AgentExecutor(mgr, bus, trace_store=trace_store)
    agent = mgr.create_agent("clock-test")

    with patch.object(
        executor,
        "_invoke_agent",
        side_effect=lambda agent_dict: AgentResult(content="done", metadata={}),
    ):
        executor.execute_tick(agent["id"])

    traces = trace_store.list_traces(agent=agent["id"])
    assert len(traces) == 1
    # A real tick did real work; claiming 0.0 s is the bug this pins.
    assert traces[0].total_latency_seconds > 0.0
    assert traces[0].ended_at >= traces[0].started_at
    # Timestamps still come from the wall clock (users read them).
    assert traces[0].started_at == 1_700_000_000.0

    mgr.close()
    trace_store.close()


def test_executor_records_error_trace(tmp_path):
    """execute_tick records an error trace on failure."""
    from openjarvis.agents.errors import FatalError
    mgr = AgentManager(str(tmp_path / "agents.db"))
    trace_store = TraceStore(str(tmp_path / "traces.db"))
    bus = EventBus()
    executor = AgentExecutor(mgr, bus, trace_store=trace_store)

    agent = mgr.create_agent("error-trace")

    with patch.object(
        executor,
        "_invoke_agent",
        side_effect=FatalError("boom"),
    ):
        executor.execute_tick(agent["id"])

    traces = trace_store.list_traces(agent=agent["id"])
    assert len(traces) == 1
    assert traces[0].outcome == "error"

    mgr.close()
    trace_store.close()


def test_executor_no_trace_without_store(tmp_path):
    """Without trace_store, no error is raised."""
    mgr = AgentManager(str(tmp_path / "agents.db"))
    bus = EventBus()
    executor = AgentExecutor(mgr, bus)  # No trace_store

    agent = mgr.create_agent("no-trace")

    def fake_invoke(agent_dict):
        return AgentResult(content="done", metadata={})

    with patch.object(executor, "_invoke_agent", side_effect=fake_invoke):
        executor.execute_tick(agent["id"])

    updated = mgr.get_agent(agent["id"])
    assert updated["status"] == "idle"
    mgr.close()
