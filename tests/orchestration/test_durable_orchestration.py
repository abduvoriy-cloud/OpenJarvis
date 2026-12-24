"""Durable orchestration integration: checkpoints, safe resume, honest proof.

Offline only: a scripted engine supplies plans/synthesis, and real tools run
through the real ``ToolExecutor`` so verification receipts are genuinely minted.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import ToolCall, VerificationStatus
from openjarvis.core.verification import resolve_tool_result_verification
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities
from openjarvis.orchestration.coordinator import OrchestrationCoordinator
from openjarvis.orchestration.durable import (
    restore_tool_result,
    serialize_tool_result,
)
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.calculator import CalculatorTool
from openjarvis.workflow.state import (
    RUN_BLOCKED,
    RUN_CANCELLED,
    RUN_FAILED,
    RUN_NEEDS_REVIEW,
    RUN_RUNNING,
    RUN_SUCCEEDED,
    STEP_BLOCKED,
    STEP_CANCELLED,
    STEP_FAILED,
    STEP_NEEDS_REVIEW,
    STEP_RUNNING,
    STEP_SUCCEEDED,
    WorkflowResumeBlockedError,
    WorkflowRunStore,
    WorkflowStateError,
)


class ScriptedEngine:
    engine_id = "ollama"

    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = []

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        self.calls.append(
            {
                "model": model,
                "user": [
                    m.content
                    for m in messages
                    if getattr(getattr(m, "role", None), "value", "") == "user"
                ],
            }
        )
        return {"content": self.contents.pop(0) if self.contents else "answer"}


@pytest.fixture(autouse=True)
def _fixed_candidates(monkeypatch):
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(
                model_id="qwen3.5:2b",
                engine_key="ollama",
                local=True,
                parameter_count_b=2.0,
                context_length=131072,
                supports_tools=True,
                source="test",
            )
        ],
    )


def _make_agent(key, behaviour):
    @AgentRegistry.register(key)
    class _Specialist(BaseAgent):
        agent_id = key

        def run(self, input, context=None, **kwargs):
            return behaviour(input, context)

    return _Specialist


def _plan(*steps):
    return json.dumps({"steps": list(steps)})


def _calculator(expression: str, call_id: str):
    executor = ToolExecutor([CalculatorTool()])
    return executor.execute(
        ToolCall(
            id=call_id,
            name="calculator",
            arguments=json.dumps({"expression": expression}),
        )
    )


class _Interrupted(BaseException):
    """Simulate a process stop that bypasses the coordinator's Exception catch."""


def test_durable_run_checkpoints_and_resume_never_replays_completed_steps(tmp_path):
    db = tmp_path / "workflow_runs.db"
    store = WorkflowRunStore(db)
    calls = {"calc": 0}

    def calc_agent(_text, _context):
        calls["calc"] += 1
        if calls["calc"] == 1:
            return AgentResult(
                content="37*48 = 1776",
                tool_results=[_calculator("37*48", "call-1")],
            )
        if calls["calc"] == 2:
            raise _Interrupted("stopped while the second step was running")
        return AgentResult(
            content="1776*2 = 3552",
            tool_results=[_calculator("1776*2", "call-2")],
        )

    _make_agent("durable_calc", calc_agent)
    plan = _plan(
        {
            "goal": "Compute 37*48",
            "agent": "durable_calc",
            "kind": "general",
            "depends_on": [],
        },
        {
            "goal": "Double the previous result",
            "agent": "durable_calc",
            "kind": "general",
            "depends_on": [1],
        },
    )
    engine = ScriptedEngine([plan, "unused first synthesis"])
    coordinator = OrchestrationCoordinator(
        engine=engine,
        model="qwen3.5:2b",
        engine_key="ollama",
        state_store=store,
    )
    with pytest.raises(_Interrupted):
        coordinator.run("Compute 37*48, then double it", task_id="durable-chain")

    run = store.get_run("durable-chain")
    assert run is not None
    assert run["status"] == RUN_RUNNING
    assert run["workflow_name"] == "orchestration"
    definition = json.loads(run["definition_json"])
    assert [node["id"] for node in definition["nodes"]] == ["step-1", "step-2"]
    steps = {row["node_id"]: row for row in store.get_steps("durable-chain")}
    assert steps["step-1"]["status"] == STEP_SUCCEEDED
    assert steps["step-1"]["verification_status"] == "verified"
    assert steps["step-1"]["attempts"] == 1
    assert steps["step-2"]["status"] == STEP_RUNNING
    stored_tools = json.loads(steps["step-1"]["tool_results_json"])
    assert stored_tools[0]["verification"] == {
        "status": "verified",
        "verifier": "calculator.recompute",
        "evidence": {"recomputed_value_matched": True},
    }
    assert stored_tools[0]["verification_receipt"] is None
    assert calls["calc"] == 2

    # Resume must refuse to replay the uncertain action until a person approves.
    with pytest.raises(WorkflowResumeBlockedError):
        coordinator.resume("durable-chain")
    assert calls["calc"] == 2
    blocked_run = store.get_run("durable-chain")
    assert blocked_run["status"] == RUN_NEEDS_REVIEW
    steps = {row["node_id"]: row for row in store.get_steps("durable-chain")}
    assert steps["step-2"]["status"] == STEP_NEEDS_REVIEW

    resume_engine = ScriptedEngine(["The final verified result is 3552."])
    resumed = OrchestrationCoordinator(
        engine=resume_engine,
        model="qwen3.5:2b",
        engine_key="ollama",
        state_store=WorkflowRunStore(db),
    ).resume(
        "durable-chain",
        retry_steps=["step-2"],
        approval_reason="operator confirmed step 2 had no external effect",
    )
    assert calls["calc"] == 3
    # Resume never re-planned: only synthesis reached the engine.
    assert len(resume_engine.calls) == 1
    by_index = {outcome.step.index: outcome for outcome in resumed.steps}
    assert (by_index[1].verified, by_index[1].failed, by_index[1].unverified) == (
        0,
        0,
        1,
    )
    assert by_index[1].verified_values == []
    assert (by_index[2].verified, by_index[2].failed, by_index[2].unverified) == (
        1,
        0,
        0,
    )
    assert by_index[2].verified_values == [3552.0]
    assert resumed.run_id == "durable-chain"
    assert resumed.task_id == "durable-chain"
    assert resumed.ok is False
    assert any("restored steps" in note for note in resumed.needs_attention)
    assert any(
        "step 1 ran 1 tool call(s) with no independent verification" in note
        for note in resumed.needs_attention
    )
    assert "3552" in resumed.answer

    final_run = WorkflowRunStore(db).get_run("durable-chain")
    assert final_run["status"] == RUN_SUCCEEDED
    final_steps = {
        row["node_id"]: row
        for row in WorkflowRunStore(db).get_steps("durable-chain")
    }
    assert final_steps["step-1"]["attempts"] == 1
    assert final_steps["step-2"]["attempts"] == 2
    assert final_steps["step-2"]["verification_status"] == "verified"


def test_blocked_dependency_is_persisted_and_reported(tmp_path):
    store = WorkflowRunStore(tmp_path / "workflow_runs.db")
    calls = []

    def denied_agent(text, _context):
        calls.append(text)
        return AgentResult(content="must not run")

    _make_agent("durable_denied", denied_agent)
    engine = ScriptedEngine(
        [
            _plan(
                {
                    "goal": "Write the note",
                    "agent": "durable_denied",
                    "kind": "write",
                    "depends_on": [],
                },
                {
                    "goal": "Verify the note",
                    "agent": "durable_denied",
                    "kind": "verify",
                    "depends_on": [1],
                },
            ),
            "blocked answer",
        ]
    )
    coordinator = OrchestrationCoordinator(
        engine=engine,
        model="qwen3.5:2b",
        engine_key="ollama",
        state_store=store,
        permission_check=lambda _step: "file writes are disabled",
    )
    result = coordinator.run("Write the note, then verify it", task_id="blocked-run")

    assert calls == []
    assert result.ok is False
    assert [outcome.blocked for outcome in result.steps] == [True, True]
    assert any(
        "step 1 blocked: permission denied" in note
        for note in result.needs_attention
    )
    assert any("step 2 blocked" in note for note in result.needs_attention)
    run = store.get_run("blocked-run")
    assert run is not None and run["status"] == RUN_BLOCKED
    rows = {row["node_id"]: row for row in store.get_steps("blocked-run")}
    assert rows["step-1"]["status"] == STEP_BLOCKED
    assert rows["step-2"]["status"] == STEP_BLOCKED
    assert "permission denied" in rows["step-1"]["error"]


def test_failed_step_blocks_dependents_and_requires_review_to_resume(tmp_path):
    db = tmp_path / "workflow_runs.db"
    store = WorkflowRunStore(db)
    calls = []

    def failing_agent(text, _context):
        calls.append(text)
        raise RuntimeError("boom")

    _make_agent("durable_failing", failing_agent)
    engine = ScriptedEngine(
        [
            _plan(
                {
                    "goal": "Compute the value",
                    "agent": "durable_failing",
                    "kind": "general",
                    "depends_on": [],
                },
                {
                    "goal": "Double it",
                    "agent": "durable_failing",
                    "kind": "general",
                    "depends_on": [1],
                },
            ),
            "failed answer",
        ]
    )
    coordinator = OrchestrationCoordinator(
        engine=engine,
        model="qwen3.5:2b",
        engine_key="ollama",
        state_store=store,
    )
    result = coordinator.run("Compute the value, then double it", task_id="failed-run")
    assert calls
    assert result.ok is False
    by_index = {outcome.step.index: outcome for outcome in result.steps}
    assert by_index[1].ok is False
    assert by_index[2].blocked is True
    assert any(
        "step 1" in note and "failed" in note for note in result.needs_attention
    )
    assert any("step 2 blocked" in note for note in result.needs_attention)
    run = store.get_run("failed-run")
    assert run is not None and run["status"] == RUN_FAILED
    rows = {row["node_id"]: row for row in store.get_steps("failed-run")}
    assert rows["step-1"]["status"] == STEP_FAILED
    assert rows["step-2"]["status"] == STEP_BLOCKED
    assert "boom" in rows["step-1"]["error"]

    # Resuming a failed action without approval must not replay it.
    before = len(calls)
    with pytest.raises(WorkflowResumeBlockedError):
        coordinator.resume("failed-run")
    assert len(calls) == before
    rows = {row["node_id"]: row for row in store.get_steps("failed-run")}
    assert rows["step-1"]["status"] == STEP_NEEDS_REVIEW
    assert store.get_run("failed-run")["status"] == RUN_NEEDS_REVIEW


def test_duplicate_run_id_is_refused_before_planning_or_execution(tmp_path):
    store = WorkflowRunStore(tmp_path / "workflow_runs.db")
    calls = []

    def once_agent(text, _context):
        calls.append(text)
        return AgentResult(content="done")

    _make_agent("durable_dup", once_agent)
    plan = _plan({"goal": "do the thing", "agent": "durable_dup", "kind": "general"})
    first_engine = ScriptedEngine([plan, "first answer"])
    first = OrchestrationCoordinator(
        engine=first_engine,
        model="qwen3.5:2b",
        engine_key="ollama",
        state_store=store,
    ).run("do the thing", task_id="same-run")
    assert first.run_id == "same-run"
    assert len(calls) == 1

    second_engine = ScriptedEngine([plan, "second answer"])
    second = OrchestrationCoordinator(
        engine=second_engine,
        model="qwen3.5:2b",
        engine_key="ollama",
        state_store=store,
    )
    with pytest.raises(WorkflowStateError):
        second.run("do the thing", task_id="same-run")
    assert len(calls) == 1
    assert second_engine.calls == []
    assert len(store.list_runs()) == 1


def test_serialized_tool_evidence_never_restores_as_verified():
    original = _calculator("37*48", "call-evidence")
    original_status = resolve_tool_result_verification(original).status
    assert original_status == VerificationStatus.VERIFIED

    stored = serialize_tool_result(original)
    assert stored["verification_receipt"] is None
    restored = restore_tool_result(stored)
    assert restored.verification_receipt is None
    assert (
        resolve_tool_result_verification(restored).status
        == VerificationStatus.NOT_VERIFIED
    )

    # A recorded failure is a downgrade and survives without being promoted.
    failed = restore_tool_result(
        {
            "tool_name": "calculator",
            "content": "wrong",
            "success": True,
            "verification": {
                "status": "verification_failed",
                "verifier": "calculator.recompute",
                "evidence": {"recomputed_value_matched": False},
            },
        }
    )
    assert (
        resolve_tool_result_verification(failed).status
        == VerificationStatus.VERIFICATION_FAILED
    )


def test_forged_in_memory_verification_is_not_serialized_as_verified():
    """T-82 / S-12: no verifier identity before a resolver projection."""
    from openjarvis.core.types import SkillStepOutcome, ToolResult, VerificationResult

    forged = ToolResult(
        tool_name="calculator",
        content="42",
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="calculator.recompute",
            evidence={"recomputed_value_matched": True},
        ),
    )
    stored = serialize_tool_result(forged)
    assert stored["verification"] == {
        "status": "not_verified",
        "verifier": "",
        "evidence": {},
    }
    assert stored["verification_receipt"] is None

    forged_child = SkillStepOutcome(
        tool_name="calculator",
        success=True,
        verification_status=VerificationStatus.VERIFIED,
        verifier="calculator.recompute",
        evidence={"recomputed_value_matched": True},
    )
    stored_with_child = serialize_tool_result(
        ToolResult(
            tool_name="skill",
            content="ok",
            success=True,
            skill_outcomes=[forged_child],
        )
    )
    assert stored_with_child["skill_outcomes"][0]["verification"] == {
        "status": "not_verified",
        "verifier": "",
        "evidence": {},
    }

    # A recorded failure is a downgrade, not an escalation, and survives.
    failed = ToolResult(
        tool_name="calculator",
        content="wrong",
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFICATION_FAILED,
            verifier="calculator.recompute",
            evidence={"recomputed_value_matched": False},
        ),
    )
    assert serialize_tool_result(failed)["verification"] == {
        "status": "verification_failed",
        "verifier": "calculator.recompute",
        "evidence": {"recomputed_value_matched": False},
    }


def test_fresh_process_reads_persisted_orchestration_run(tmp_path):
    db = tmp_path / "workflow_runs.db"
    env = dict(os.environ)
    env["OPENJARVIS_HOME"] = str(tmp_path / "jarvis-home")
    env["PYTHONPATH"] = os.pathsep.join(
        [str(Path.cwd() / "src"), env.get("PYTHONPATH", "")]
    )
    plan = _plan(
        {
            "goal": "Answer from the specialist",
            "agent": "fresh_durable_agent",
            "kind": "general",
        }
    )
    writer = f"""
import json
from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities
from openjarvis.orchestration.coordinator import OrchestrationCoordinator
from openjarvis.workflow.state import WorkflowRunStore

class Engine:
    engine_id = "ollama"
    def __init__(self, contents):
        self.contents = list(contents)
    def list_models(self):
        return ["qwen3.5:2b"]
    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        return {{"content": self.contents.pop(0)}}

coordinator_module.available_models = lambda engine, engine_key="": [
    ModelCapabilities(
        model_id="qwen3.5:2b", engine_key="ollama", local=True,
        parameter_count_b=2.0, context_length=131072, supports_tools=True,
        source="test",
    )
]

@AgentRegistry.register("fresh_durable_agent")
class _Specialist(BaseAgent):
    agent_id = "fresh_durable_agent"
    def run(self, input, context=None, **kwargs):
        return AgentResult(content="specialist from first process")

result = OrchestrationCoordinator(
    engine=Engine([{plan!r}, "synthesised later"]),
    model="qwen3.5:2b",
    engine_key="ollama",
    state_store=WorkflowRunStore({str(db)!r}),
).run("answer the question", task_id="fresh-orchestration-run")
print(result.run_id)
"""
    subprocess.run(
        [sys.executable, "-c", writer],
        check=True,
        env=env,
        cwd=Path.cwd(),
    )
    reader = f"""
from openjarvis.workflow.state import WorkflowRunStore
store = WorkflowRunStore({str(db)!r})
run = store.get_run("fresh-orchestration-run")
assert run is not None
assert run["workflow_name"] == "orchestration"
assert run["status"] == "SUCCEEDED"
assert run["initial_input"] == "answer the question"
steps = store.get_steps("fresh-orchestration-run")
assert len(steps) == 1
assert steps[0]["node_id"] == "step-1"
assert steps[0]["status"] == "SUCCEEDED"
assert "specialist from first process" in steps[0]["raw_output"]
print(run["status"])
"""
    result = subprocess.run(
        [sys.executable, "-c", reader],
        check=True,
        capture_output=True,
        text=True,
        env=env,
        cwd=Path.cwd(),
    )
    assert result.stdout.strip() == "SUCCEEDED"


def test_jarvis_agent_opt_in_checkpoints_orchestration(monkeypatch):
    monkeypatch.setenv("JARVIS_DURABLE_ORCHESTRATION", "1")

    @AgentRegistry.register("jarvis_durable_opt")
    class _Specialist(BaseAgent):
        agent_id = "jarvis_durable_opt"

        def run(self, input, context=None, **kwargs):
            return AgentResult(content="specialist says done")

    from openjarvis.agents.jarvis import JarvisAgent

    plan = _plan(
        {"goal": "do the thing", "agent": "jarvis_durable_opt", "kind": "general"}
    )
    engine = ScriptedEngine([plan, "final answer"])
    agent = JarvisAgent(engine, "qwen3.5:2b", tools=[])
    result = agent.run("do the thing")
    metadata = result.metadata["orchestration"]
    assert metadata["run_id"]
    assert metadata["run_id"] == metadata["task_id"]
    run = WorkflowRunStore().get_run(metadata["run_id"])
    assert run is not None
    assert run["workflow_name"] == "orchestration"
    assert run["status"] == RUN_SUCCEEDED


def test_durable_orchestration_cancel_stops_remaining_steps_and_skips_synthesis(
    tmp_path,
):
    db = tmp_path / "workflow_runs.db"
    store = WorkflowRunStore(db)
    seen = []

    def cancel_agent(text, _context):
        seen.append(text)
        store.cancel_run("cancel-orch", reason="operator cancelled")
        return AgentResult(content="first step completed")

    _make_agent("durable_cancel", cancel_agent)
    plan = _plan(
        {
            "goal": "First step",
            "agent": "durable_cancel",
            "kind": "general",
            "depends_on": [],
        },
        {
            "goal": "Second step",
            "agent": "durable_cancel",
            "kind": "general",
            "depends_on": [1],
        },
    )
    engine = ScriptedEngine([plan, "synthesis must not be called"])
    result = OrchestrationCoordinator(
        engine=engine,
        model="qwen3.5:2b",
        engine_key="ollama",
        state_store=store,
    ).run("Do two things", task_id="cancel-orch")

    assert len(seen) == 1
    # Only the planning call reached the model; synthesis was skipped on cancel.
    assert len(engine.calls) == 1
    assert result.answer.startswith("Run cancelled after 1 of 2 step(s)")
    assert result.synthesis == {"performed": False, "reason": "run cancelled"}
    assert any("cancelled" in note for note in result.needs_attention)
    # Cancellation is distinct from a blocked dependency: the step was not
    # blamed on an earlier failure, and it is reported as cancelled.
    assert any(outcome.cancelled for outcome in result.steps)
    assert not any(outcome.blocked for outcome in result.steps)
    assert result.steps[1].to_dict()["cancelled"] is True
    assert result.steps[1].ok is False
    run = WorkflowRunStore(db).get_run("cancel-orch")
    assert run is not None and run["status"] == RUN_CANCELLED
    rows = {row["node_id"]: row for row in WorkflowRunStore(db).get_steps("cancel-orch")}
    assert rows["step-1"]["status"] == STEP_SUCCEEDED
    assert rows["step-2"]["status"] == STEP_CANCELLED

    with pytest.raises(WorkflowStateError, match="cancelled"):
        OrchestrationCoordinator(
            engine=ScriptedEngine(["unused"]),
            model="qwen3.5:2b",
            engine_key="ollama",
            state_store=WorkflowRunStore(db),
        ).resume("cancel-orch")
    assert len(seen) == 1
