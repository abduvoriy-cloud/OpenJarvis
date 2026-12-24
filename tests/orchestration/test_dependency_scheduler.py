"""The scheduler: real dependency edges, real concurrency, real blocking.

The coordinator used to walk ``plan.steps`` in a straight line. That is a
pipeline, not an orchestrator: it cannot express "these two steps are
independent" (so everything is needlessly serial), nor "this step needs step 1's
output" (so the ordering was implicit and unverifiable), nor "step 3 must not run
because step 2 failed" (so a doomed step still ran and produced confident text).

These tests pin the three behaviours and the honesty rules around them:

* independent steps genuinely overlap in time (measured, not asserted by
  construction),
* dependent steps see the earlier step's output,
* a failure blocks its dependents, and a blocked step is reported as blocked --
  never as a success and never as a failure of its own agent.

Concurrency is opt-in: a plan that says nothing about dependencies is treated as
an ordered chain, because that is what an ordered list from a small local model
almost always means.
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import ToolResult
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.coordinator import OrchestrationCoordinator
from openjarvis.orchestration.planner import Plan, PlanStep, parse_plan


class ScriptedEngine:
    engine_id = "ollama"

    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = 0

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        self.calls += 1
        if self.contents:
            return {"content": self.contents.pop(0)}
        return {"content": "ok"}


@pytest.fixture(autouse=True)
def _models(monkeypatch):
    from openjarvis.orchestration.capabilities import ModelCapabilities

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
            return behaviour(input, context, key)

    return _Specialist


def _coordinator(engine, plan, **kwargs):
    coordinator = OrchestrationCoordinator(
        engine=engine, model="qwen3.5:2b", engine_key="ollama", **kwargs
    )
    coordinator._planner = type("P", (), {"plan": lambda self, goal, **k: plan})()
    return coordinator


# -- the plan model ------------------------------------------------------


def test_an_undeclared_dependency_means_follow_the_previous_step():
    """An ordered list from a small model is a chain unless it says otherwise."""
    step = PlanStep(index=2, goal="write the summary")
    assert step.dependencies == (1,)
    assert step.independent is False


def test_an_explicit_empty_dependency_list_means_independent():
    step = PlanStep(index=2, goal="research pricing", depends_on=())
    assert step.dependencies == ()
    assert step.independent is True


def test_the_first_step_never_depends_on_anything():
    assert PlanStep(index=1, goal="start").dependencies == ()


def test_parse_keeps_a_declared_dependency():
    plan = parse_plan(
        json.dumps(
            {
                "steps": [
                    {"goal": "collect data"},
                    {"goal": "analyse it", "depends_on": [1]},
                ]
            }
        ),
        goal="do both",
    )
    assert plan is not None
    assert plan.steps[1].dependencies == (1,)


def test_parse_marks_an_explicit_independent_step():
    plan = parse_plan(
        json.dumps(
            {
                "steps": [
                    {"goal": "check vendor A", "depends_on": []},
                    {"goal": "check vendor B", "depends_on": []},
                ]
            }
        ),
        goal="compare",
    )
    assert plan is not None
    assert plan.steps[0].independent is True
    assert plan.steps[1].independent is True


def test_parse_drops_impossible_dependencies_instead_of_failing_the_plan():
    """A hallucinated forward or self reference must not stall the run."""
    plan = parse_plan(
        json.dumps(
            {
                "steps": [
                    {"goal": "first", "depends_on": [1, 2, 99, "x", True]},
                    {"goal": "second"},
                ]
            }
        ),
        goal="goal",
    )
    assert plan is not None
    # Step 1 cannot depend on itself or on a later step; the junk is dropped.
    assert plan.steps[0].dependencies == ()
    assert 2 not in plan.steps[0].dependencies


# -- execution ----------------------------------------------------------


def test_independent_steps_really_overlap_in_time():
    """Measured overlap, not "the code has a thread pool in it"."""
    barrier = threading.Barrier(2, timeout=5)
    observed: list[int] = []
    lock = threading.Lock()

    def behaviour(text, ctx, key):
        with lock:
            observed.append(threading.get_ident())
        # Both workers must arrive before either may finish: serial execution
        # would deadlock here and fail on the barrier timeout instead of passing.
        barrier.wait()
        return AgentResult(content=f"{key} done")

    _make_agent("par_one", behaviour)
    _make_agent("par_two", behaviour)

    plan = Plan(
        goal="two independent jobs",
        steps=(
            PlanStep(index=1, goal="job one", agent="par_one", depends_on=()),
            PlanStep(index=2, goal="job two", agent="par_two", depends_on=()),
        ),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["combined"]), plan).run("two independent jobs")

    assert len(observed) == 2
    assert result.parallel_groups == [[1, 2]]
    assert [step.ok for step in result.steps] == [True, True]


def test_independent_steps_that_need_different_models_run_serially(monkeypatch):
    """Never load two models at once: split the group instead of thrashing.

    A ``code`` step needs the measured 3B floor and routes to the 9B; a
    ``general`` step stays on the pinned 2B. Running both at once would make each
    one trigger a reload, so the scheduler runs them one after the other and
    must not claim a parallel group.
    """
    from openjarvis.orchestration.capabilities import ModelCapabilities

    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(
                model_id="qwen3.5:2b", engine_key="ollama", local=True,
                parameter_count_b=2.0, context_length=131072, supports_tools=True,
                source="test",
            ),
            ModelCapabilities(
                model_id="qwen3.5:9b", engine_key="ollama", local=True,
                parameter_count_b=9.0, context_length=131072, supports_tools=True,
                source="test",
            ),
        ],
    )
    order: list[int] = []
    lock = threading.Lock()

    def behaviour(text, ctx, key):
        with lock:
            order.append(threading.get_ident())
        return AgentResult(content=f"{key} done")

    _make_agent("mix_code", behaviour)
    _make_agent("mix_general", behaviour)
    plan = Plan(
        goal="two jobs",
        steps=(
            PlanStep(index=1, goal="fix code", agent="mix_code", kind="code", depends_on=()),
            PlanStep(
                index=2, goal="write notes", agent="mix_general", kind="write",
                depends_on=(),
            ),
        ),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["a", "b", "combined"]), plan).run("two jobs")

    assert result.parallel_groups == []
    assert [step.ok for step in result.steps] == [True, True]
    assert {step.routing["model"] for step in result.steps} == {
        "qwen3.5:2b",
        "qwen3.5:9b",
    }


def test_a_dependent_step_is_told_the_earlier_result():
    seen_input: list[str] = []
    seen_conversation: list[list[str]] = []

    def first(text, ctx, key):
        return AgentResult(content="the answer is 42")

    def second(text, ctx, key):
        seen_input.append(text)
        seen_conversation.extend(m.content for m in ctx.conversation.messages)
        return AgentResult(content="reported 42")

    _make_agent("dep_first", first)
    _make_agent("dep_second", second)

    plan = Plan(
        goal="two-step",
        steps=(
            PlanStep(index=1, goal="work it out", agent="dep_first"),
            PlanStep(index=2, goal="report it", agent="dep_second", depends_on=(1,)),
        ),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["final"]), plan).run("two-step")

    # The result is delivered as an explicit fact in the dependent step's own
    # instruction, not appended to a shared transcript every later step reads.
    assert "the answer is 42" in seen_input[0]
    assert seen_conversation == []
    assert [step.ok for step in result.steps] == [True, True]
    # No overlap was possible, so no parallel group was claimed.
    assert result.parallel_groups == []


def test_a_failed_dependency_blocks_its_dependent_instead_of_running_it():
    ran: list[str] = []

    def broken(text, ctx, key):
        ran.append("broken")
        return AgentResult(
            content="",
            tool_results=[
                ToolResult(tool_name="calculator", content="Unknown tool", success=False)
            ],
        )

    def dependent(text, ctx, key):
        ran.append("dependent")
        return AgentResult(content="should never happen")

    _make_agent("blk_broken", broken)
    _make_agent("blk_dependent", dependent)

    plan = Plan(
        goal="chain",
        steps=(
            PlanStep(index=1, goal="do the impossible", agent="blk_broken"),
            PlanStep(index=2, goal="then use it", agent="blk_dependent", depends_on=(1,)),
        ),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["final"]), plan).run("chain")

    assert "dependent" not in ran, "a doomed step must not run"
    assert result.steps[1].blocked is True
    assert result.steps[1].content == ""
    assert any("blocked" in note for note in result.needs_attention)
    assert result.ok is False


def test_a_permission_denial_is_reported_as_blocked_not_failed():
    ran: list[str] = []
    _make_agent("perm_agent", lambda text, ctx, key: (ran.append(key), AgentResult(content="did it"))[1])

    plan = Plan(
        goal="gated",
        steps=(PlanStep(index=1, goal="touch the vault", agent="perm_agent"),),
        source="test",
    )
    result = _coordinator(
        ScriptedEngine(["final"]),
        plan,
        permission_check=lambda step: "tool 'vault_write' is not allowed",
    ).run("gated")

    assert ran == [], "the agent must not run before permission is granted"
    assert result.steps[0].blocked is True
    assert any("blocked" in note for note in result.needs_attention)
    assert not any("failed:" in note for note in result.needs_attention)


def test_a_failing_specialist_is_reassigned_to_another_one():
    """Reassignment is the honest form of "switch model when one is unsuitable"."""
    attempts: list[str] = []

    def fails(text, ctx, key):
        attempts.append(key)
        raise RuntimeError("this agent cannot do it")

    _make_agent("reassign_bad", fails)
    _make_agent("reassign_good", lambda text, ctx, key: (attempts.append(key), AgentResult(content="handled"))[1])

    plan = Plan(
        goal="needs a capable owner",
        steps=(PlanStep(index=1, goal="do it", agent="reassign_bad"),),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["final"]), plan).run("needs a capable owner")

    step = result.steps[0]
    assert step.ok is True
    assert step.content == "handled"
    assert step.reassigned_from == "reassign_bad"
    assert "reassign_good" in attempts


def test_two_steps_writing_different_content_to_one_file_are_a_conflict(tmp_path):
    target = str(tmp_path / "report.md")

    def write_size(size, text):
        def behaviour(text_in, ctx, key):
            result = ToolResult(
                tool_name="file_write",
                content="ok",
                success=True,
                metadata={"path": target, "size_bytes": size},
            )
            return AgentResult(content=text, tool_results=[result])

        return behaviour

    _make_agent("conflict_a", write_size(10, "ten bytes"))
    _make_agent("conflict_b", write_size(999, "nine hundred"))

    plan = Plan(
        goal="both write the report",
        steps=(
            PlanStep(index=1, goal="write it", agent="conflict_a", depends_on=()),
            PlanStep(index=2, goal="write it too", agent="conflict_b", depends_on=()),
        ),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["combined"]), plan).run("both write the report")

    assert result.conflicts, "two different writes to one path must be reported"
    assert target in result.conflicts[0]
    assert any("conflicting results" in note for note in result.needs_attention)


def test_agreeing_writes_are_not_a_conflict(tmp_path):
    target = str(tmp_path / "same.md")

    def write_same(text_in, ctx, key):
        result = ToolResult(
            tool_name="file_write",
            content="ok",
            success=True,
            metadata={"path": target, "size_bytes": 42},
        )
        return AgentResult(content="same", tool_results=[result])

    _make_agent("agree_a", write_same)
    _make_agent("agree_b", write_same)

    plan = Plan(
        goal="both write",
        steps=(
            PlanStep(index=1, goal="write", agent="agree_a", depends_on=()),
            PlanStep(index=2, goal="write", agent="agree_b", depends_on=()),
        ),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["combined"]), plan).run("both write")

    assert result.conflicts == []


def test_max_parallel_one_serialises_even_independent_steps():
    order: list[str] = []

    def behaviour(text, ctx, key):
        order.append(key)
        time.sleep(0.01)
        return AgentResult(content=key)

    _make_agent("serial_a", behaviour)
    _make_agent("serial_b", behaviour)

    plan = Plan(
        goal="two jobs",
        steps=(
            PlanStep(index=1, goal="a", agent="serial_a", depends_on=()),
            PlanStep(index=2, goal="b", agent="serial_b", depends_on=()),
        ),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["combined"]), plan, max_parallel=1).run("two jobs")

    assert order == ["serial_a", "serial_b"]
    assert result.parallel_groups == []


def test_an_impossible_plan_terminates_instead_of_looping():
    """Defence in depth: the planner already forbids these edges."""
    plan = Plan(
        goal="stuck",
        steps=(PlanStep(index=3, goal="wait forever", depends_on=(2,)),),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["x"]), plan).run("stuck")

    assert result.steps[0].blocked is True
    assert any("unresolved dependency" in note for note in result.needs_attention)


def test_blocked_steps_are_recorded_as_blocked_receipts():
    """A blocked step must appear as missing work, not vanish from the record."""

    def broken(text, ctx, key):
        return AgentResult(
            content="",
            tool_results=[
                ToolResult(tool_name="calculator", content="Unknown tool", success=False)
            ],
        )

    _make_agent("rec_broken", broken)
    _make_agent("rec_dependent", lambda text, ctx, key: AgentResult(content="nope"))

    plan = Plan(
        goal="chain",
        steps=(
            PlanStep(index=1, goal="do the impossible", agent="rec_broken"),
            PlanStep(index=2, goal="then use it", agent="rec_dependent", depends_on=(1,)),
        ),
        source="test",
    )
    from openjarvis.core.execution import LEDGER, receipts_for_task

    LEDGER.clear()
    try:
        result = _coordinator(ScriptedEngine(["final"]), plan).run("chain", project="alpha")
        assert result.task_id
        receipts = receipts_for_task(result.task_id)
        blocked = [r for r in receipts if r.execution_status == "blocked"]
        assert len(blocked) == 1
        assert blocked[0].requested_action == "step 2"
        assert blocked[0].verified is False
        assert blocked[0].project == "alpha"
        assert "depends on step 1" in blocked[0].error
        # The dependent step never ran, so nothing in the ledger claims success.
        assert not any(
            r.verification_status == "verified" for r in receipts
        )
    finally:
        LEDGER.clear()


def test_retry_receipts_carry_the_failed_attempt_history():
    """A retry is the same step, tried twice. The receipt must say so."""

    seen: list[int] = []

    def flaky(text, ctx, key):
        attempt = len(seen)
        seen.append(attempt)
        from openjarvis.core.execution import record_operation
        from openjarvis.core.types import ToolResult

        if attempt == 0:
            return AgentResult(
                content="",
                tool_results=[
                    ToolResult(
                        tool_name="calculator", content="Unknown tool", success=False
                    )
                ],
            )
        record_operation(
            ToolResult(tool_name="calculator", content="4", success=True),
            params={"expression": "2+2"},
        )
        return AgentResult(content="4")

    _make_agent("retry_flaky", flaky)
    plan = Plan(
        goal="retry",
        steps=(PlanStep(index=1, goal="add 2+2", agent="retry_flaky"),),
        source="test",
    )
    from openjarvis.core.execution import LEDGER, receipts_for_task

    LEDGER.clear()
    try:
        result = _coordinator(ScriptedEngine(["final"]), plan).run("retry")
        assert seen == [0, 1], "the step should have been attempted twice"
        receipts = receipts_for_task(result.task_id)
        assert len(receipts) == 1
        history = receipts[0].retry_history
        assert len(history) == 1
        assert history[0]["attempt"] == "1"
        assert history[0]["status"] == "tool_failed"
        assert history[0]["agent"] == "retry_flaky"
        assert "Unknown tool" in history[0]["reason"]
        assert receipts[0].to_dict()["retry_history"][0]["attempt"] == "1"
    finally:
        LEDGER.clear()


def test_a_fallback_runs_after_the_step_it_was_linked_to_fails():
    """A remedy must not be defeated by the failure it exists to handle.

    Measured live on L4: the 2B planner wrote ``depends_on: [1]`` for
    "Read X; if it is unreachable, get the same report from Y", so the fallback
    was blocked and the run answered "the goal could not be achieved" without
    ever trying the user's explicit remedy. The baseline plan left it
    independent and it worked.
    """
    ran: list[str] = []
    seen: list[str] = []

    def primary(text, ctx, key):
        ran.append("primary")
        return AgentResult(
            content="",
            tool_results=[
                ToolResult(
                    tool_name="http_request",
                    content="connection refused",
                    success=False,
                )
            ],
        )

    def fallback(text, ctx, key):
        ran.append("fallback")
        seen.append(text)
        return AgentResult(content="Plant A reports 42 megawatts")

    _make_agent("fb_primary", primary)
    _make_agent("fb_fallback", fallback)

    plan = Plan(
        goal="read the report",
        steps=(
            PlanStep(
                index=1,
                goal="Read http://127.0.0.1:1/unreachable with `http_request`",
                agent="fb_primary",
            ),
            PlanStep(
                index=2,
                goal="Read http://127.0.0.1:2/plant-a as the alternative",
                agent="fb_fallback",
                depends_on=(1,),
            ),
        ),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["final"]), plan).run("read the report")

    assert ran == ["primary", "fallback"], ran
    assert result.steps[1].blocked is False
    assert result.steps[1].ok is True
    assert result.steps[1].relaxed_dependencies == [1]
    # The failed step's prose is not offered as an input to its replacement.
    assert "connection refused" not in seen[0]
    assert "fallback" in seen[0].lower()
    assert any("ran as a fallback" in note for note in result.needs_attention)
    assert result.steps[1].to_dict()["relaxed_dependencies"] == [1]


def test_a_fallback_still_waits_when_it_also_consumes_another_step():
    """Only a step whose *whole* dependency set is broken may run early."""
    ran: list[str] = []

    def ok_step(text, ctx, key):
        ran.append("ok")
        return AgentResult(content="42")

    def broken(text, ctx, key):
        ran.append("broken")
        return AgentResult(
            content="",
            tool_results=[
                ToolResult(tool_name="calculator", content="Unknown tool", success=False)
            ],
        )

    def fallback(text, ctx, key):
        ran.append("fallback")
        return AgentResult(content="used both")

    _make_agent("fb2_ok", ok_step)
    _make_agent("fb2_broken", broken)
    _make_agent("fb2_fallback", fallback)

    plan = Plan(
        goal="combine",
        steps=(
            PlanStep(index=1, goal="get the first number", agent="fb2_ok"),
            PlanStep(index=2, goal="get the second number", agent="fb2_broken", depends_on=(1,)),
            PlanStep(
                index=3,
                goal="combine both numbers, otherwise report the first",
                agent="fb2_fallback",
                depends_on=(1, 2),
            ),
        ),
        source="test",
    )
    result = _coordinator(ScriptedEngine(["final"]), plan).run("combine")

    assert "fallback" not in ran
    assert result.steps[2].blocked is True
    assert result.steps[2].relaxed_dependencies == []


def test_a_fallback_note_does_not_relax_a_step_without_a_remedy_phrasing():
    """Ordinary dependent prose keeps the strict rule: no marker, no early run."""
    from openjarvis.orchestration.coordinator import _FALLBACK_MARKERS

    assert _FALLBACK_MARKERS.search("Read the report from the alternative URL")
    assert _FALLBACK_MARKERS.search("If it is unreachable, use the mirror")
    assert _FALLBACK_MARKERS.search("Use the cached copy instead")
    assert not _FALLBACK_MARKERS.search("Then summarise the report for the user")
    assert not _FALLBACK_MARKERS.search("Double the previous result")
