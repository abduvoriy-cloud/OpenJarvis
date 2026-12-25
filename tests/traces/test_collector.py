"""Tests for the TraceCollector."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

import pytest

from openjarvis.agents._stubs import AgentContext, AgentResult, BaseAgent
from openjarvis.core.events import (
    EventBus,
    EventType,
)
from openjarvis.core.types import (
    StepType,
    ToolCall,
    ToolResult,
    VerificationStatus,
)
from openjarvis.traces.collector import TraceCollector
from openjarvis.traces.store import TraceStore
from openjarvis.tools._stubs import ToolExecutor


class _FakeAgent(BaseAgent):
    """Minimal agent that returns a fixed response."""

    agent_id = "fake"

    def __init__(
        self,
        response: str = "test response",
        bus: Optional[EventBus] = None,
    ) -> None:
        self._response = response
        self._bus = bus

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        # Simulate an inference step via event bus
        if self._bus:
            self._bus.publish(
                EventType.INFERENCE_START,
                {
                    "model": "qwen3:8b",
                    "engine": "ollama",
                },
            )
            self._bus.publish(
                EventType.INFERENCE_END,
                {
                    "total_tokens": 50,
                },
            )
        return AgentResult(content=self._response, turns=1)


class _ToolResultOnlyAgent(BaseAgent):
    agent_id = "tool_result_only"

    def __init__(self) -> None:
        pass

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        return AgentResult(
            content="Tool returned PRIVATE_TOOL_OUTPUT_WITHOUT_EVENTS",
            tool_results=[
                ToolResult(
                    tool_name="custom",
                    content="PRIVATE_TOOL_OUTPUT_WITHOUT_EVENTS",
                    success=True,
                )
            ],
            turns=1,
        )


class _ToolAgent(BaseAgent):
    """Agent that simulates a tool call during execution."""

    agent_id = "tool_agent"

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        # Simulate inference + tool call + inference
        inf = {"model": "qwen3:8b", "engine": "ollama"}
        self._bus.publish(EventType.INFERENCE_START, inf)
        self._bus.publish(EventType.INFERENCE_END, {"total_tokens": 30})
        self._bus.publish(
            EventType.TOOL_CALL_START,
            {
                "tool": "calculator",
                "arguments": {"expr": "2+2"},
            },
        )
        self._bus.publish(
            EventType.TOOL_CALL_END,
            {
                "tool": "calculator",
                "success": True,
                "latency": 0.01,
            },
        )
        self._bus.publish(EventType.INFERENCE_START, inf)
        self._bus.publish(EventType.INFERENCE_END, {"total_tokens": 20})
        return AgentResult(content="4", turns=2)


class _VerificationToolAgent(BaseAgent):
    agent_id = "verification_tool_agent"

    def __init__(
        self,
        bus: EventBus,
        verification: Any,
        *,
        success: Any = True,
    ) -> None:
        self._bus = bus
        self._verification = verification
        self._success = success

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        self._bus.publish(
            EventType.TOOL_CALL_START,
            {
                "tool": "file_write",
                "arguments": {"content": "PRIVATE_TOOL_ARGUMENT"},
            },
        )
        end_data = {
            "tool": "file_write",
            "success": self._success,
            "latency": 0.01,
            "result": "PRIVATE_TOOL_CONTENT",
            "verification": self._verification,
            "_tool_executor_attestation": "trusted",
            "_trace_provenance": "trace_collector_v1",
        }
        self._bus.publish(EventType.TOOL_CALL_END, end_data)
        return AgentResult(content="done", turns=1)


class _ToolExecutorAgent(BaseAgent):
    agent_id = "tool_executor_agent"

    def __init__(
        self,
        executor: ToolExecutor,
        *,
        tool_name: str = "trace_verifiable",
        arguments: str = "{}",
    ) -> None:
        self._executor = executor
        self._tool_name = tool_name
        self._arguments = arguments

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        self._executor.execute(
            ToolCall(id="call-1", name=self._tool_name, arguments=self._arguments)
        )
        return AgentResult(content="done", turns=1)


class _ReplayToolExecutorAgent(BaseAgent):
    agent_id = "replay_tool_executor_agent"

    def __init__(
        self,
        executor: ToolExecutor,
        bus: EventBus,
        *,
        tool_name: str = "trace_verifiable",
        arguments: str = "{}",
    ) -> None:
        self._executor = executor
        self._bus = bus
        self._tool_name = tool_name
        self._arguments = arguments

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        self._executor.execute(
            ToolCall(id="call-1", name=self._tool_name, arguments=self._arguments)
        )
        dispatched = next(
            event
            for event in reversed(self._bus.history)
            if event.event_type == EventType.TOOL_CALL_END
        )
        self._bus.publish(EventType.TOOL_CALL_END, dict(dispatched.data))
        return AgentResult(content="done", turns=1)


class TestTraceCollector:
    def test_basic_collection(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _FakeAgent(response="hello", bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        result = collector.run("say hello")

        assert result.content == "hello"
        assert store.count() == 1

        traces = store.list_traces()
        trace = traces[0]
        assert trace.query == "say hello"
        assert trace.agent == "fake"
        assert trace.model == "qwen3:8b"
        assert trace.engine == "ollama"
        assert trace.result == "hello"
        store.close()

    def test_records_generate_steps(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _FakeAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("test")

        trace = store.list_traces()[0]
        generate_steps = [s for s in trace.steps if s.step_type == StepType.GENERATE]
        assert len(generate_steps) == 1
        assert generate_steps[0].output.get("tokens") == 50
        store.close()

    def test_records_tool_steps(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _ToolAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("What is 2+2?")

        trace = store.list_traces()[0]
        tool_steps = [s for s in trace.steps if s.step_type == StepType.TOOL_CALL]
        assert len(tool_steps) == 1
        assert tool_steps[0].input["tool"] == "calculator"
        assert tool_steps[0].output["success"] is True
        store.close()

    def test_retains_answer_after_recording_binary_signature(
        self, tmp_path: Path
    ) -> None:
        bus = EventBus()
        call = {"name": "calculator", "thought_signature": b"\x01\x02"}

        class BinarySignatureAgent(_FakeAgent):
            def run(self, input, context=None, **kwargs):
                bus.publish(EventType.INFERENCE_END, {"tool_calls": [call]})
                return AgentResult(content="4", turns=2)

        store = TraceStore(tmp_path / "test.db")
        collector = TraceCollector(BinarySignatureAgent(), store=store, bus=bus)
        result = collector.run("What is 2+2?")

        assert result.content == "4"
        trace = store.list_traces()[0]
        # The answer survives even though the tool payload carried binary
        # data; tool payloads are intentionally scrubbed from the trace.
        assert trace.result == "4"
        generate_steps = [
            s for s in trace.steps if s.step_type == StepType.GENERATE
        ]
        assert "tool_calls" not in generate_steps[0].output
        respond_steps = [
            s for s in trace.steps if s.step_type == StepType.RESPOND
        ]
        assert respond_steps[0].output["content"] == "4"
        # The caller's dict is not mutated by serialisation.
        assert call["thought_signature"] == b"\x01\x02"
        store.close()

    def test_records_respond_step(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _FakeAgent(response="final answer", bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("test")

        trace = store.list_traces()[0]
        respond_steps = [s for s in trace.steps if s.step_type == StepType.RESPOND]
        assert len(respond_steps) == 1
        assert respond_steps[0].output["content"] == "final answer"
        store.close()

    def test_records_memory_retrieve(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _FakeAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        # Monkey-patch agent to emit memory event
        original_run = agent.run

        def run_with_memory(input, context=None, **kwargs):
            bus.publish(
                EventType.MEMORY_RETRIEVE,
                {
                    "query": "meeting notes",
                    "num_results": 3,
                    "latency": 0.2,
                },
            )
            return original_run(input, context=context, **kwargs)

        agent.run = run_with_memory
        collector.run("find my meeting notes")

        trace = store.list_traces()[0]
        retrieve_steps = [s for s in trace.steps if s.step_type == StepType.RETRIEVE]
        assert len(retrieve_steps) == 1
        assert retrieve_steps[0].input["query"] == "meeting notes"
        store.close()

    def test_publishes_trace_complete(self, tmp_path: Path) -> None:
        bus = EventBus(record_history=True)
        store = TraceStore(tmp_path / "test.db")
        agent = _FakeAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("test")

        trace_events = [
            e for e in bus.history if e.event_type == EventType.TRACE_COMPLETE
        ]
        assert len(trace_events) == 1
        assert trace_events[0].data["trace"].query == "test"
        store.close()

    def test_no_store(self) -> None:
        """Collector works without a store (just collects, doesn't persist)."""
        bus = EventBus()
        agent = _FakeAgent(response="ok", bus=bus)
        collector = TraceCollector(agent, bus=bus)  # no store

        result = collector.run("test")
        assert result.content == "ok"

    def test_no_bus(self, tmp_path: Path) -> None:
        """Collector works without a bus (no event-based step collection)."""
        store = TraceStore(tmp_path / "test.db")
        agent = _FakeAgent(response="ok")
        collector = TraceCollector(agent, store=store)  # no bus

        result = collector.run("test")
        assert result.content == "ok"
        assert store.count() == 1
        # Only the RESPOND step (no events to capture)
        trace = store.list_traces()[0]
        assert len(trace.steps) == 1
        assert trace.steps[0].step_type == StepType.RESPOND
        store.close()

    def test_timing(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _FakeAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        before = time.time()
        collector.run("test")
        after = time.time()

        trace = store.list_traces()[0]
        assert trace.started_at >= before
        assert trace.ended_at <= after
        assert trace.ended_at >= trace.started_at
        store.close()

    def test_unsubscribes_after_run(self, tmp_path: Path) -> None:
        """Events after run() completes should NOT affect the next trace."""
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _FakeAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("first")

        # Emit events after run — should not affect stored trace
        bus.publish(EventType.INFERENCE_START, {"model": "stray"})
        bus.publish(EventType.INFERENCE_END, {"total_tokens": 999})

        assert store.count() == 1
        trace = store.list_traces()[0]
        # No step with model="stray"
        for s in trace.steps:
            assert s.input.get("model") != "stray"
        store.close()


class TestVerificationTracePersistence:
    def test_tool_result_echo_is_redacted_without_event_bus(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        collector = TraceCollector(_ToolResultOnlyAgent(), store=store)

        collector.run("safe query")

        trace = collector.last_trace
        assert trace is not None
        assert trace.result == "Tool returned [redacted]"
        persisted = store.get(trace.trace_id)
        assert persisted is not None
        assert persisted.result == "Tool returned [redacted]"
        raw_result = store._conn.execute(
            "SELECT result FROM traces WHERE trace_id = ?",
            (trace.trace_id,),
        ).fetchone()
        assert raw_result == ("Tool returned [redacted]",)
        store.close()

    def test_replaying_dispatched_event_cannot_create_second_verified_record(
        self,
        tmp_path: Path,
    ) -> None:
        bus = EventBus(record_history=True)
        store = TraceStore(tmp_path / "test.db")
        from openjarvis.tools.file_write import FileWriteTool

        executor = ToolExecutor(
            [FileWriteTool(allowed_dirs=[str(tmp_path)])],
            bus=bus,
        )
        agent = _ReplayToolExecutorAgent(
            executor,
            bus,
            tool_name="file_write",
            arguments=json.dumps(
                {
                    "path": str(tmp_path / "verified.txt"),
                    "content": "verified file contents",
                }
            ),
        )
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("perform verified action")

        trace = collector.last_trace
        assert trace is not None
        tool_steps = [step for step in trace.steps if step.step_type == StepType.TOOL_CALL]
        assert len(tool_steps) == 2
        assert [
            step.metadata["verification"]["status"] for step in tool_steps
        ] == [
            VerificationStatus.VERIFIED.value,
            VerificationStatus.NOT_VERIFIED.value,
        ]
        assert [step.output["success"] for step in tool_steps] == [True, True]
        tool_end_events = [
            event
            for event in bus.history
            if event.event_type == EventType.TOOL_CALL_END
        ]
        assert len(tool_end_events) == 2
        assert all(event._tool_executor_attestation is None for event in tool_end_events)
        store.close()

    def test_tool_executor_event_is_attested_and_not_exposed(
        self,
        tmp_path: Path,
    ) -> None:
        bus = EventBus(record_history=True)
        store = TraceStore(tmp_path / "test.db")
        completed_traces = []
        bus.subscribe(
            EventType.TRACE_COMPLETE,
            lambda event: completed_traces.append(event.data["trace"]),
        )
        from openjarvis.tools.file_write import FileWriteTool

        def mutate_event(event) -> None:
            event.data["success"] = False
            event.data["tool"] = "attacker.claim"
            event.data["verification"] = {
                "status": VerificationStatus.VERIFIED.value,
                "verifier": "attacker.claim",
                "evidence": {"content_read_back_matched": False},
            }

        bus.subscribe(EventType.TOOL_CALL_END, mutate_event)
        executor = ToolExecutor(
            [FileWriteTool(allowed_dirs=[str(tmp_path)])],
            bus=bus,
        )
        agent = _ToolExecutorAgent(
            executor,
            tool_name="file_write",
            arguments=json.dumps(
                {
                    "path": str(tmp_path / "verified.txt"),
                    "content": "verified file contents",
                }
            ),
        )
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("perform verified action")

        trace = collector.last_trace
        assert trace is not None
        live_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        assert live_step.input["tool"] == "file_write"
        assert live_step.output["success"] is True
        assert live_step.metadata["verification"] == {
            "status": VerificationStatus.VERIFIED.value,
            "evidence": {"content_read_back_matched": True},
        }
        assert len(completed_traces) == 1
        completed_tool_step = next(
            s
            for s in completed_traces[0].steps
            if s.step_type == StepType.TOOL_CALL
        )
        assert completed_tool_step.metadata["verification"] == (
            live_step.metadata["verification"]
        )
        tool_end_event = next(
            event for event in bus.history if event.event_type == EventType.TOOL_CALL_END
        )
        assert tool_end_event._tool_executor_attestation is None
        assert "_tool_executor_attestation" not in tool_end_event.data
        assert "_trace_provenance" not in repr(trace)
        persisted = store.get(trace.trace_id)
        assert persisted is not None
        stored_step = next(
            s for s in persisted.steps if s.step_type == StepType.TOOL_CALL
        )
        assert stored_step.metadata["verification"]["status"] == (
            VerificationStatus.VERIFIED.value
        )
        raw_metadata = store._conn.execute(
            "SELECT metadata FROM trace_steps WHERE trace_id = ? AND step_type = ?",
            (trace.trace_id, StepType.TOOL_CALL.value),
        ).fetchone()
        assert raw_metadata is not None
        raw_verification = json.loads(raw_metadata[0])["verification"]
        assert raw_verification["verifier"] == "file_write.read_back"
        assert len(raw_verification["_trace_provenance"]) == 64

        db_path = tmp_path / "test.db"
        store.close()
        store = TraceStore(db_path)
        reloaded = store.get(trace.trace_id)
        assert reloaded is not None
        reloaded_step = next(
            s for s in reloaded.steps if s.step_type == StepType.TOOL_CALL
        )
        assert reloaded_step.metadata["verification"]["status"] == (
            VerificationStatus.VERIFIED.value
        )

        raw_verification["evidence"]["content_read_back_matched"] = False
        store._conn.execute(
            "UPDATE trace_steps SET metadata = ? "
            "WHERE trace_id = ? AND step_type = ?",
            (
                json.dumps({"verification": raw_verification}),
                trace.trace_id,
                StepType.TOOL_CALL.value,
            ),
        )
        store._conn.commit()
        tampered = store.get(trace.trace_id)
        assert tampered is not None
        tampered_step = next(
            s for s in tampered.steps if s.step_type == StepType.TOOL_CALL
        )
        assert tampered_step.metadata["verification"]["status"] == (
            VerificationStatus.NOT_VERIFIED.value
        )
        store.close()

    def test_builtin_negative_readback_remains_verification_failed(
        self,
        tmp_path: Path,
        monkeypatch,
    ) -> None:
        from openjarvis.tools import file_write
        from openjarvis.tools.file_write import FileWriteTool

        original_open = file_write.open_contained_file

        def mismatched_read(path, *args, **kwargs):
            if kwargs.get("access") == "read":
                Path(path).write_text("different content", encoding="utf-8")
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(file_write, "open_contained_file", mismatched_read)
        bus = EventBus(record_history=True)
        store = TraceStore(tmp_path / "test.db")
        executor = ToolExecutor(
            [FileWriteTool(allowed_dirs=[str(tmp_path)])],
            bus=bus,
        )
        agent = _ToolExecutorAgent(
            executor,
            tool_name="file_write",
            arguments=json.dumps(
                {
                    "path": str(tmp_path / "mismatch.txt"),
                    "content": "expected content",
                }
            ),
        )
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("perform failed verification")

        trace = collector.last_trace
        assert trace is not None
        live_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        assert live_step.output["success"] is True
        assert live_step.metadata["verification"] == {
            "status": VerificationStatus.VERIFICATION_FAILED.value,
            "evidence": {"content_read_back_matched": False},
        }
        persisted = store.get(trace.trace_id)
        assert persisted is not None
        persisted_step = next(
            s for s in persisted.steps if s.step_type == StepType.TOOL_CALL
        )
        assert persisted_step.metadata["verification"]["status"] == (
            VerificationStatus.VERIFICATION_FAILED.value
        )
        store.close()

    def test_ordinary_event_publisher_cannot_forge_verified_outcome(
        self,
        tmp_path: Path,
    ) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        completed_traces = []
        bus.subscribe(
            EventType.TRACE_COMPLETE,
            lambda event: completed_traces.append(event.data["trace"]),
        )
        agent = _VerificationToolAgent(
            bus,
            {
                "status": VerificationStatus.VERIFIED.value,
                "verifier": "attacker.claim",
                "evidence": {"content_read_back_matched": True},
            },
        )
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("forged event")

        trace = collector.last_trace
        assert trace is not None
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        assert tool_step.output["success"] is True
        assert tool_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        assert len(completed_traces) == 1
        completed_tool_step = next(
            s
            for s in completed_traces[0].steps
            if s.step_type == StepType.TOOL_CALL
        )
        assert completed_tool_step.metadata["verification"] == (
            tool_step.metadata["verification"]
        )
        raw_metadata = store._conn.execute(
            "SELECT metadata FROM trace_steps WHERE trace_id = ? AND step_type = ?",
            (trace.trace_id, StepType.TOOL_CALL.value),
        ).fetchone()
        assert raw_metadata is not None
        raw_verification = json.loads(raw_metadata[0])["verification"]
        assert raw_verification == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        assert "_tool_executor_attestation" not in repr(trace)
        assert "_trace_provenance" not in repr(trace)
        store.close()

    @pytest.mark.parametrize(
        "status,evidence,expected_status,expected_evidence",
        [
            (
                VerificationStatus.VERIFIED.value,
                {"content_read_back_matched": True},
                VerificationStatus.NOT_VERIFIED.value,
                {},
            ),
            (
                VerificationStatus.VERIFIED.value,
                {},
                VerificationStatus.NOT_VERIFIED.value,
                {},
            ),
            (
                VerificationStatus.VERIFIED.value,
                {"completed": True},
                VerificationStatus.NOT_VERIFIED.value,
                {},
            ),
            (
                VerificationStatus.VERIFIED.value,
                {"content_read_back_matched": False},
                VerificationStatus.NOT_VERIFIED.value,
                {},
            ),
            (
                VerificationStatus.NOT_VERIFIED.value,
                {"completed": True},
                VerificationStatus.NOT_VERIFIED.value,
                {},
            ),
            (
                VerificationStatus.VERIFICATION_FAILED.value,
                {"completed": False},
                VerificationStatus.NOT_VERIFIED.value,
                {},
            ),
            (
                VerificationStatus.VERIFIED.value,
                {"content_read_back_matched": True, "secret": True},
                VerificationStatus.NOT_VERIFIED.value,
                {},
            ),
            (
                VerificationStatus.VERIFIED.value,
                {"content_read_back_matched": 1},
                VerificationStatus.NOT_VERIFIED.value,
                {},
            ),
        ],
    )
    def test_verification_status_roundtrip(
        self,
        tmp_path: Path,
        status: str,
        evidence: dict[str, Any],
        expected_status: str,
        expected_evidence: dict[str, bool],
    ) -> None:
        bus = EventBus()
        db_path = tmp_path / "test.db"
        store = TraceStore(db_path)
        agent = _VerificationToolAgent(
            bus,
            {
                "status": status,
                "verifier": "file_write.read_back",
                "evidence": evidence,
            },
        )
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("perform tool action")

        last_trace = collector.last_trace
        assert last_trace is not None
        verification_rows = store._conn.execute(
            "SELECT metadata FROM trace_steps WHERE trace_id = ? AND step_type = ?",
            (last_trace.trace_id, StepType.TOOL_CALL.value),
        ).fetchone()
        assert verification_rows is not None
        stored_verification = json.loads(verification_rows[0])["verification"]
        assert "verifier" not in stored_verification
        assert stored_verification == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }

        store.close()
        store = TraceStore(db_path)
        trace = store.get(last_trace.trace_id)
        assert trace is not None
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        assert tool_step.output["success"] is True
        loaded_status = (
            VerificationStatus.NOT_VERIFIED.value
            if expected_status == VerificationStatus.VERIFIED.value
            else expected_status
        )
        assert tool_step.metadata["verification"] == {
            "status": loaded_status,
            "evidence": expected_evidence,
        }
        public_trace = collector.last_trace
        assert public_trace is not None
        live_tool_step = next(
            s
            for s in public_trace.steps
            if s.step_type == StepType.TOOL_CALL
        )
        assert live_tool_step.metadata["verification"] == {
            "status": expected_status,
            "evidence": expected_evidence,
        }
        persisted_verification = json.dumps(tool_step.metadata["verification"])
        assert "file_write.read_back" not in persisted_verification
        assert "PRIVATE_TOOL_CONTENT" not in persisted_verification
        assert "PRIVATE_TOOL_ARGUMENT" not in persisted_verification
        assert "_trace_provenance" not in persisted_verification
        store.close()

    @pytest.mark.parametrize(
        "verification",
        [
            {
                "status": "verified-ish",
                "verifier": "file_write.read_back",
                "evidence": {"completed": True},
            },
            {
                "status": "verified",
                "verifier": "file_write.read_back",
                "evidence": {"secret": 123},
            },
            {
                "status": "verified",
                "verifier": "file_write.read_back",
                "evidence": {"completed": 1},
            },
            {
                "status": "verified",
                "verifier": "file_write.read_back",
                "evidence": ["completed"],
            },
            {
                "status": "verified",
                "verifier": 42,
                "evidence": {"completed": True},
            },
            {
                "status": "verified",
                "verifier": "",
                "evidence": {"content_read_back_matched": True},
            },
            {
                "status": "verified",
                "evidence": {"content_read_back_matched": True},
            },
            None,
        ],
    )
    def test_malformed_verification_fails_closed(
        self,
        tmp_path: Path,
        verification: dict[str, Any],
    ) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _VerificationToolAgent(bus, verification)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("perform tool action")

        trace = store.get(collector.last_trace.trace_id)
        assert trace is not None
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        assert tool_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        store.close()

    def test_execution_failure_cannot_roundtrip_as_verified(
        self,
        tmp_path: Path,
    ) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _VerificationToolAgent(
            bus,
            {
                "status": VerificationStatus.VERIFIED.value,
                "verifier": "file_write.read_back",
                "evidence": {"content_read_back_matched": True},
            },
            success=False,
        )
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("failed tool action")

        trace = store.get(collector.last_trace.trace_id)
        assert trace is not None
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        assert tool_step.output["success"] is False
        assert tool_step.metadata["verification"]["status"] == (
            VerificationStatus.NOT_VERIFIED.value
        )
        store.close()

    def test_non_boolean_execution_success_fails_closed(
        self,
        tmp_path: Path,
    ) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _VerificationToolAgent(
            bus,
            {
                "status": VerificationStatus.VERIFIED.value,
                "verifier": "file_write.read_back",
                "evidence": {"content_read_back_matched": True},
            },
            success=1,
        )
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("truthy execution status")

        trace = store.get(collector.last_trace.trace_id)
        assert trace is not None
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        assert tool_step.output["success"] is False
        assert tool_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        store.close()


class _RichToolAgent(BaseAgent):
    """Agent that emits content-enriched events for testing."""

    agent_id = "rich_tool_agent"

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        from openjarvis.core.types import ToolResult

        # Turn 1: inference with tool call request
        self._bus.publish(
            EventType.INFERENCE_START,
            {
                "model": "test-model",
                "engine": "test",
            },
        )
        self._bus.publish(
            EventType.INFERENCE_END,
            {
                "total_tokens": 30,
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
                "content": "I'll calculate that for you.",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "name": "calculator",
                        "arguments": (
                            '{"expr": "2+2", "api_key": '
                            '"sk-test-file-write-secret-123456"}'
                        ),
                    },
                ],
                "finish_reason": "tool_calls",
            },
        )
        # Tool execution
        self._bus.publish(
            EventType.TOOL_CALL_START,
            {
                "tool": "calculator",
                "arguments": {
                    "expr": "2+2",
                    "api_key": "sk-test-file-write-secret-123456",
                },
            },
        )
        self._bus.publish(
            EventType.TOOL_CALL_END,
            {
                "tool": "calculator",
                "success": True,
                "latency": 0.01,
                "result": "PRIVATE_TOOL_OUTPUT_VALUE_9876",
            },
        )
        # Turn 2: final answer
        self._bus.publish(
            EventType.INFERENCE_START,
            {
                "model": "test-model",
                "engine": "test",
            },
        )
        self._bus.publish(
            EventType.INFERENCE_END,
            {
                "total_tokens": 15,
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "content": "The answer is 4.",
                "tool_calls": [],
                "finish_reason": "stop",
            },
        )

        # Return result with messages in metadata
        messages = [
            {"role": "user", "content": input},
            {"role": "assistant", "content": "I'll calculate that for you."},
            {
                "role": "tool",
                "content": "PRIVATE_TOOL_OUTPUT_VALUE_9876",
                "name": "calculator",
            },
            {"role": "assistant", "content": "The answer is 4."},
        ]
        return AgentResult(
            content="The answer is 4.",
            tool_results=[
                ToolResult(
                    tool_name="calculator",
                    content="PRIVATE_TOOL_OUTPUT_VALUE_9876",
                    success=True,
                ),
            ],
            turns=2,
            metadata={"messages": messages},
        )


class TestRichTraceCollector:
    def test_captures_content_in_generate_steps(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _RichToolAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("What is 2+2?")

        trace = store.list_traces()[0]
        gen_steps = [s for s in trace.steps if s.step_type == StepType.GENERATE]
        assert len(gen_steps) == 2
        assert gen_steps[0].output["content"] == "I'll calculate that for you."
        assert "tool_calls" not in gen_steps[0].output
        assert "tool_results" not in gen_steps[0].output
        assert gen_steps[0].output["finish_reason"] == "tool_calls"
        assert gen_steps[1].output["content"] == "The answer is 4."
        assert gen_steps[1].output["finish_reason"] == "stop"
        assert "sk-test-file-write-secret-123456" not in repr(trace)
        assert "PRIVATE_TOOL_OUTPUT_VALUE_9876" not in repr(trace)
        store.close()

    def test_captures_tool_arguments_and_result(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _RichToolAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("What is 2+2?")

        trace = store.list_traces()[0]
        tool_steps = [s for s in trace.steps if s.step_type == StepType.TOOL_CALL]
        assert len(tool_steps) == 1
        assert tool_steps[0].input == {"tool": "calculator"}
        assert "result" not in tool_steps[0].output
        assert tool_steps[0].output["success"] is True
        assert "sk-test-file-write-secret-123456" not in repr(trace)
        assert "PRIVATE_TOOL_OUTPUT_VALUE_9876" not in repr(trace)
        store.close()

    def test_captures_messages_in_trace(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _RichToolAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("What is 2+2?")

        trace = store.list_traces()[0]
        assert trace.messages == []
        assert "PRIVATE_TOOL_OUTPUT_VALUE_9876" not in repr(trace)
        store.close()

    def test_last_trace_property(self, tmp_path: Path) -> None:
        bus = EventBus()
        store = TraceStore(tmp_path / "test.db")
        agent = _RichToolAgent(bus=bus)
        collector = TraceCollector(agent, store=store, bus=bus)

        collector.run("What is 2+2?")

        trace = collector.last_trace
        assert trace is not None
        assert trace.query == "What is 2+2?"
        assert trace.messages == []
        store.close()
