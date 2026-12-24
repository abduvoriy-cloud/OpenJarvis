"""TraceCollector — wraps any BaseAgent to record interaction traces."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from openjarvis.agents._stubs import AgentContext, AgentResult, BaseAgent
from openjarvis.core.events import (
    EventBus,
    EventType,
)
from openjarvis.core.types import StepType, Trace, TraceStep
from openjarvis.core.verification import issue_verification_evidence_snapshot
from openjarvis.orchestration.summary import summarise_orchestration
from openjarvis.traces.store import (
    TraceStore,
    _public_verification_metadata,
    _safe_skill_metadata,
    _sanitize_trace_for_tool_privacy,
    _validated_verification_metadata,
)


def _count(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def _evidence_metadata(metadata: Any) -> Optional[Dict[str, Any]]:
    """Return a bounded evidence block for a trace, or None without a run summary.

    Reads the same shared orchestration summary the server and CLI surfaces
    use, so a trace cannot describe a run's evidence differently. Only counts
    and short labels cross into the trace; raw tool payloads and answers stay
    out.
    """
    if not isinstance(metadata, dict):
        return None
    summary = summarise_orchestration(metadata)
    if not isinstance(summary, dict):
        return None
    evidence: Dict[str, Any] = {
        "tool_evidence": str(summary.get("tool_evidence", "none"))[:40],
        "verified_tools": _count(summary.get("verified_tools")),
        "failed_tools": _count(summary.get("failed_tools")),
        "unverified_tools": _count(summary.get("unverified_tools")),
    }
    synthesis = summary.get("synthesis")
    if isinstance(synthesis, dict):
        evidence["synthesis"] = {
            "consistent": bool(synthesis.get("consistent", True)),
            "withheld": bool(synthesis.get("withheld", False)),
            "conflicts": [
                str(item)[:40] for item in synthesis.get("conflicts") or []
            ][:5],
        }
    research = summary.get("research")
    if isinstance(research, dict):
        evidence["research"] = {
            "retrieved": len(research.get("retrieved") or []),
            "unretrieved_citations": len(
                research.get("unretrieved_citations") or []
            ),
            "unknown_citations": len(research.get("unknown_citations") or []),
        }
    claims = summary.get("verification_claims")
    if isinstance(claims, dict):
        evidence["verification_claims"] = {
            "consistent": bool(claims.get("consistent", True)),
            "count": len(claims.get("claims") or []),
        }
    return evidence


class TraceCollector:
    """Wraps a ``BaseAgent`` and records a :class:`Trace` for every ``run()``.

    The collector subscribes to the ``EventBus`` to capture inference, tool,
    and memory events emitted during agent execution, converting them into
    ``TraceStep`` objects.  When the agent finishes, the complete ``Trace``
    is persisted to the ``TraceStore`` and published on the bus.

    Raw tool arguments and results are removed before a trace is persisted,
    exposed as ``last_trace``, or published on the event bus.

    Usage::

        agent = OrchestratorAgent(engine, model, tools=tools, bus=bus)
        collector = TraceCollector(agent, store=trace_store, bus=bus)
        result = collector.run("What is 2+2?")
        trace = collector.last_trace  # Sanitized trace with safe tool metadata
    """

    def __init__(
        self,
        agent: BaseAgent,
        *,
        store: Optional[TraceStore] = None,
        bus: Optional[EventBus] = None,
    ) -> None:
        self._agent = agent
        self._store = store
        self._bus = bus
        self._current_steps: list[TraceStep] = []
        self._current_tool_arguments: list[Any] = []
        self._current_model: str = ""
        self._current_engine: str = ""
        self._last_trace: Optional[Trace] = None

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        """Execute the wrapped agent and record a trace."""
        self._current_steps = []
        self._current_tool_arguments = []
        self._current_model = ""
        self._current_engine = ""

        # Subscribe to events for trace collection
        unsubs = self._subscribe()

        started_at = time.time()
        tool_arguments: list[Any] = []
        try:
            result = self._agent.run(input, context=context, **kwargs)
        finally:
            self._unsubscribe(unsubs)
            tool_arguments = self._current_tool_arguments
            self._current_tool_arguments = []

        ended_at = time.time()

        # Add final respond step
        self._current_steps.append(
            TraceStep(
                step_type=StepType.RESPOND,
                timestamp=ended_at,
                duration_seconds=0.0,
                output={"content": result.content, "turns": result.turns},
            )
        )

        # Extract messages from agent result metadata
        messages: List[Dict[str, Any]] = result.metadata.get("messages", [])
        evidence = _evidence_metadata(result.metadata)

        # Build and persist the trace
        trace = Trace(
            query=input,
            agent=getattr(self._agent, "agent_id", "unknown"),
            model=self._current_model,
            engine=self._current_engine,
            steps=list(self._current_steps),
            result=result.content,
            messages=messages,
            metadata={"evidence": evidence} if evidence is not None else {},
            started_at=started_at,
            ended_at=ended_at,
        )
        _sanitize_trace_for_tool_privacy(
            trace,
            tool_arguments=tool_arguments,
            tool_results=result.tool_results,
        )
        # Recompute totals from steps
        for step in trace.steps:
            trace.total_latency_seconds += step.duration_seconds
            trace.total_tokens += step.output.get("tokens", 0)

        try:
            if self._store is not None:
                self._store.save(trace)
        finally:
            for step in trace.steps:
                if step.step_type == StepType.TOOL_CALL:
                    step.metadata["verification"] = _public_verification_metadata(
                        step.metadata.get("verification"),
                        step.output.get("success"),
                        expected_tool_name=step.input.get("tool", ""),
                    )
            self._last_trace = trace

        if self._bus is not None:
            self._bus.publish(EventType.TRACE_COMPLETE, {"trace": trace})

        return result

    @property
    def last_trace(self) -> Optional[Trace]:
        """Return the trace from the most recent ``run()``."""
        return self._last_trace

    # -- event handlers --------------------------------------------------------

    def _subscribe(self) -> list[tuple]:
        if self._bus is None:
            return []
        handlers = [
            (EventType.INFERENCE_START, self._on_inference_start),
            (EventType.INFERENCE_END, self._on_inference_end),
            (EventType.TOOL_CALL_START, self._on_tool_start),
            (EventType.TOOL_CALL_END, self._on_tool_end),
            (EventType.MEMORY_RETRIEVE, self._on_memory_retrieve),
        ]
        for evt_type, handler in handlers:
            self._bus.subscribe(evt_type, handler)
        return handlers

    def _unsubscribe(self, handlers: list[tuple]) -> None:
        if self._bus is None:
            return
        for evt_type, handler in handlers:
            self._bus.unsubscribe(evt_type, handler)

    def _on_inference_start(self, event: Any) -> None:
        self._current_model = event.data.get("model", self._current_model)
        self._current_engine = event.data.get("engine", self._current_engine)
        self._inference_start_time = event.timestamp

    def _on_inference_end(self, event: Any) -> None:
        start = getattr(self, "_inference_start_time", event.timestamp)
        data = event.data
        usage = data.get("usage", {})
        self._current_steps.append(
            TraceStep(
                step_type=StepType.GENERATE,
                timestamp=start,
                duration_seconds=event.timestamp - start,
                input={"model": self._current_model},
                output={
                    "prompt_tokens": usage.get("prompt_tokens", 0),
                    "completion_tokens": usage.get("completion_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                    "tokens": usage.get(
                        "total_tokens",
                        data.get("total_tokens", 0),
                    ),
                    "content": data.get("content", ""),
                    "tool_calls": data.get("tool_calls", []),
                    "tool_results": data.get("tool_results", []),
                    "content_blocks": data.get("content_blocks", []),
                    "finish_reason": data.get("finish_reason", ""),
                },
                metadata={
                    "engine": self._current_engine,
                    "ttft": data.get("ttft", 0.0),
                    "energy_joules": data.get("energy_joules", 0.0),
                    "power_watts": data.get("power_watts", 0.0),
                    "gpu_utilization_pct": data.get(
                        "gpu_utilization_pct",
                        0.0,
                    ),
                    "throughput_tok_per_sec": data.get(
                        "throughput_tok_per_sec",
                        0.0,
                    ),
                },
            )
        )

    def _on_tool_start(self, event: Any) -> None:
        self._tool_start_time = event.timestamp
        data = event.data if isinstance(event.data, dict) else {}
        self._current_tool_arguments.append(data.get("arguments"))

    def _on_tool_end(self, event: Any) -> None:
        start = getattr(self, "_tool_start_time", event.timestamp)
        data = event.data if isinstance(event.data, dict) else {}
        snapshot = (
            self._bus._tool_executor_event_snapshot(event)
            if isinstance(self._bus, EventBus)
            else None
        )
        if snapshot is None:
            verification = None
            execution_success = data.get("success")
            tool_name = data.get("tool", "")
        else:
            verification, execution_success, tool_name = snapshot
        if snapshot is None:
            trusted_evidence = None
        else:
            receipt = (
                self._bus._tool_executor_attested_receipt(event)
                if isinstance(self._bus, EventBus)
                else None
            )
            trusted_evidence = issue_verification_evidence_snapshot(receipt)
        metadata = {
            "verification": _validated_verification_metadata(
                trusted_evidence,
                execution_success,
                expected_tool_name=tool_name,
            ),
            **_safe_skill_metadata(data.get("metadata")),
        }
        self._current_steps.append(
            TraceStep(
                step_type=StepType.TOOL_CALL,
                timestamp=start,
                duration_seconds=data.get(
                    "latency",
                    event.timestamp - start,
                ),
                input={"tool": tool_name},
                output={
                    "success": (
                        execution_success is True
                        if snapshot is not None
                        else data.get("success") is True
                    ),
                },
                metadata=metadata,
            )
        )

    def _on_memory_retrieve(self, event: Any) -> None:
        self._current_steps.append(
            TraceStep(
                step_type=StepType.RETRIEVE,
                timestamp=event.timestamp,
                duration_seconds=event.data.get("latency", 0.0),
                input={"query": event.data.get("query", "")},
                output={
                    "num_results": event.data.get("num_results", 0),
                },
            )
        )


def record_response_trace(
    store: Optional[TraceStore],
    *,
    query: str,
    result: str,
    model: str = "",
    engine: str = "",
    agent: str = "server",
    started_at: float,
    ended_at: float,
) -> Optional[Trace]:
    """Persist a minimal single-step ``Trace`` for a non-agent response.

    The streaming SSE and WebSocket chat paths stream straight from the
    engine, bypassing the agent (and therefore ``TraceCollector``). They call
    this so those interactions still land in ``traces.db`` — otherwise streamed
    chats, which are the desktop GUI's main path, would never produce traces.

    Best-effort: returns the saved ``Trace`` or ``None`` (when *store* is
    ``None`` or persistence raised), and never propagates an exception into the
    caller's response path.
    """
    if store is None:
        return None
    try:
        duration = max(0.0, ended_at - started_at)
        trace = Trace(
            query=query,
            agent=agent,
            model=model,
            engine=engine,
            result=result,
            started_at=started_at,
            ended_at=ended_at,
            steps=[
                TraceStep(
                    step_type=StepType.RESPOND,
                    timestamp=ended_at,
                    duration_seconds=duration,
                    output={"content": result},
                )
            ],
        )
        trace.total_latency_seconds = duration
        store.save(trace)
        return trace
    except Exception:
        import logging

        logging.getLogger("openjarvis.traces").debug(
            "record_response_trace failed", exc_info=True
        )
        return None


__all__ = ["TraceCollector", "record_response_trace"]
