"""Regression tests: skill attribution must survive trace sanitization.

Raw tool arguments and results are scrubbed from persisted traces for
privacy. That scrubber previously rebuilt TOOL_CALL step metadata as
``{"verification": ...}`` only, which silently deleted the skill tags that
SkillOptimizer buckets runs by. These tests pin the allowlisted attribution
path end to end, including the SQLite round trip.
"""

from __future__ import annotations

from openjarvis.core.events import EventBus
from openjarvis.core.types import StepType, ToolCall
from openjarvis.skills.executor import SkillExecutor
from openjarvis.skills.tool_adapter import SkillTool
from openjarvis.skills.types import SkillManifest
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.traces.collector import TraceCollector
from openjarvis.traces.store import (
    _safe_skill_metadata,
    _sanitize_trace_for_tool_privacy,
)


def _skill_agent(bus: EventBus, tool_executor: ToolExecutor):
    class _StubAgent:
        agent_id = "stub"

        def run(self, query, context=None, **kwargs):
            from openjarvis.agents._stubs import AgentResult

            tool_executor.execute(
                ToolCall(id="t1", name="skill_my-skill", arguments="{}")
            )
            return AgentResult(content="done", turns=1)

    return _StubAgent()


def _make_skill_tool(bus: EventBus) -> SkillTool:
    manifest = SkillManifest(
        name="my-skill",
        description="x",
        markdown_content="Body",
        metadata={"openjarvis": {"source": "openclaw"}},
    )
    return SkillTool(manifest, SkillExecutor(ToolExecutor([], bus=bus)))


class TestSkillMetadataSurvivesTracePrivacy:
    def test_collector_keeps_skill_metadata_in_last_trace(self) -> None:
        bus = EventBus(record_history=True)
        tool_executor = ToolExecutor([_make_skill_tool(bus)], bus=bus)
        collector = TraceCollector(
            agent=_skill_agent(bus, tool_executor),
            store=None,
            bus=bus,
        )

        collector.run("test")

        tool_steps = [
            step
            for step in collector.last_trace.steps
            if step.step_type == StepType.TOOL_CALL
        ]
        assert tool_steps, "expected a captured tool step"
        assert tool_steps[0].metadata["skill"] == "my-skill"
        assert tool_steps[0].metadata["skill_source"] == "openclaw"
        assert tool_steps[0].metadata["skill_kind"] == "instructional"

    def test_skill_metadata_survives_sqlite_round_trip(self, tmp_path) -> None:
        from openjarvis.traces.store import TraceStore

        bus = EventBus(record_history=True)
        store = TraceStore(tmp_path / "traces.db")
        tool_executor = ToolExecutor([_make_skill_tool(bus)], bus=bus)
        collector = TraceCollector(
            agent=_skill_agent(bus, tool_executor),
            store=store,
            bus=bus,
        )

        collector.run("test")

        persisted = store.list_traces()[0]
        tool_steps = [
            step
            for step in persisted.steps
            if step.step_type == StepType.TOOL_CALL
        ]
        assert tool_steps[0].metadata["skill"] == "my-skill"
        assert tool_steps[0].metadata["skill_source"] == "openclaw"
        # Payload keys stay absent after the round trip.
        assert "arguments" not in tool_steps[0].input
        assert "result" not in tool_steps[0].output
        store.close()

    def test_sanitizer_drops_payload_but_keeps_attribution(self) -> None:
        from openjarvis.core.types import Trace, TraceStep

        trace = Trace(trace_id="t", query="q", agent="a", model="m", engine="e")
        trace.steps = [
            TraceStep(
                step_type=StepType.TOOL_CALL,
                timestamp=0.0,
                input={"tool": "skill_my-skill", "arguments": '{"private": 1}'},
                output={"success": True, "result": "PRIVATE_OUTPUT"},
                metadata={
                    "skill": "my-skill",
                    "skill_source": "openclaw",
                    "skill_kind": "instructional",
                    "steps": 2,
                    "skill_private_payload": "PRIVATE_OUTPUT",
                },
            )
        ]

        _sanitize_trace_for_tool_privacy(trace)

        step = trace.steps[0]
        assert step.metadata["skill"] == "my-skill"
        assert step.metadata["steps"] == 2
        assert "skill_private_payload" not in step.metadata
        assert "PRIVATE_OUTPUT" not in repr(step)

    def test_safe_skill_metadata_bounds_and_filters(self) -> None:
        assert _safe_skill_metadata(None) == {}
        assert _safe_skill_metadata({"skill": 5}) == {}
        assert _safe_skill_metadata({"skill": "s", "other": "x"}) == {
            "skill": "s"
        }
        # Long values are truncated rather than dropped.
        bounded = _safe_skill_metadata({"skill": "s" * 500})
        assert len(bounded["skill"]) == 200
