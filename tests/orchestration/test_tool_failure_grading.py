"""A tool call that failed is a failure, not an absent verification.

These tests exist because a live run exposed the distinction being flattened:
the 2B model emitted an action whose *name* was a prose sentence, the executor
correctly answered ``Unknown tool: Use the calculator tool`` with
``success=False``, and the orchestration block reported
``unverified_tools: 1`` -- i.e. it told the user "a tool ran without a
verifier" when in reality nothing ran at all. Three states must stay distinct:

* ``failed``     - the call did not work (unknown tool, denied, error), or a
                   trusted verifier checked it and disagreed;
* ``verified``   - it worked and a receipt attests an independent check;
* ``unverified`` - it worked and nothing independent checked it.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.agents._stubs import AgentContext, AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import (
    _RECEIPT_ISSUER_CAPABILITY,
    _issue_verification_receipt,
)
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.coordinator import OrchestrationCoordinator, _tool_counts
from openjarvis.orchestration.planner import PlanStep


def _failed_call(name: str = "Use the calculator tool", content: str = "Unknown tool: Use the calculator tool"):
    return ToolResult(tool_name=name, content=content, success=False)


def _ok_without_receipt(name: str = "calculator"):
    result = ToolResult(tool_name=name, content="178377.0", success=True)
    return result


_verified_seq = 0


def _ok_with_verified_receipt(name: str = "calculator"):
    """A successful call with a genuinely minted receipt, not a bare object()."""
    global _verified_seq
    _verified_seq += 1
    verifier = "calculator.recompute"
    result = ToolResult(tool_name=name, content="178377.0", success=True)
    result.verification = VerificationResult(
        status=VerificationStatus.VERIFIED,
        verifier=verifier,
        evidence={"recomputed_value_matched": True},
    )
    result.verification_receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="grading-test",
        invocation_id=f"grading-{_verified_seq:08d}",
        tool_name=name,
        tool_call_id="call-1",
        verification=result.verification,
        trusted_verifier_id=verifier,
        execution_success=True,
    )
    return result


def test_an_unsuccessful_call_counts_as_failed_not_unverified():
    counts = _tool_counts(AgentResult(content="x", tool_results=[_failed_call()]))
    assert counts == (0, 1, 0)


def test_a_successful_call_without_a_receipt_counts_as_unverified():
    counts = _tool_counts(AgentResult(content="x", tool_results=[_ok_without_receipt()]))
    assert counts == (0, 0, 1)


def test_a_successful_call_with_a_verified_receipt_counts_as_verified():
    counts = _tool_counts(
        AgentResult(content="x", tool_results=[_ok_with_verified_receipt()])
    )
    assert counts == (1, 0, 0)


def test_a_scratchpad_call_does_not_dilute_a_verified_result():
    """Measured live: a verified calculator plus ``think`` graded ``unverified``.

    ``think`` echoes its input, so there is nothing for a verifier to check. The
    run had real, independently recomputed arithmetic evidence; reporting
    "unverified" for it is the same overstatement as an unearned green check,
    pointing the other way.
    """
    counts = _tool_counts(
        AgentResult(
            content="x",
            tool_results=[
                _ok_with_verified_receipt(),
                _ok_without_receipt("think"),
            ],
        ),
        evidence_free=["think"],
    )
    assert counts == (1, 0, 0)


def test_a_scratchpad_only_step_has_no_evidence_rather_than_bad_evidence():
    counts = _tool_counts(
        AgentResult(content="x", tool_results=[_ok_without_receipt("think")]),
        evidence_free=["think"],
    )
    assert counts == (0, 0, 0)


def test_a_failed_scratchpad_call_still_counts_as_a_failure():
    """The tool is a no-op; the failure is still real and must not disappear."""
    counts = _tool_counts(
        AgentResult(content="x", tool_results=[_failed_call("think")]),
        evidence_free=["think"],
    )
    assert counts == (0, 1, 0)


def test_a_tool_that_does_not_declare_evidence_free_keeps_the_stricter_grade():
    counts = _tool_counts(
        AgentResult(content="x", tool_results=[_ok_without_receipt("web_search")]),
        evidence_free=["think"],
    )
    assert counts == (0, 0, 1)


def test_the_coordinator_reads_the_declaration_from_the_tool_itself():
    from openjarvis.tools.think import ThinkTool

    class _Calc:
        class spec:  # noqa: N801 - mimics ToolSpec's ``name`` attribute
            name = "calculator"

    coord = OrchestrationCoordinator(engine=object(), model="m", tools=[ThinkTool(), _Calc()])
    assert coord._evidence_free_tools() == ["think"]


def test_a_failed_verification_outranks_a_successful_flag():
    result = ToolResult(tool_name="file_write", content="ok", success=True)
    result.verification = VerificationResult(
        status=VerificationStatus.VERIFICATION_FAILED,
        verifier="file_write.read_back",
        evidence={"content_read_back_matched": False},
    )
    result.verification_receipt = object()

    counts = _tool_counts(AgentResult(content="x", tool_results=[result]))
    assert counts == (0, 1, 0)


def test_a_failed_call_is_not_described_as_a_verification_failure():
    """The reported reason must be the real one, not a guess."""
    from openjarvis.orchestration.coordinator import _first_failure_reason

    # A prose action name is flagged as invalid rather than quoted; the real
    # reason ("Unknown tool") must still come from the executor.
    reason = _first_failure_reason(
        AgentResult(content="x", tool_results=[_failed_call()])
    )
    assert "not a valid tool name" in reason
    assert "Unknown tool: Use the calculator tool" in reason
    assert "verification" not in reason


@pytest.fixture
def _stub(monkeypatch):
    from openjarvis.orchestration.capabilities import ModelCapabilities

    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(model_id="qwen3.5:2b", source="live")
        ],
    )
    return monkeypatch


def _coordinator(engine, agent_factory):
    coordinator = OrchestrationCoordinator(engine=engine, model="qwen3.5:2b")
    coordinator._build_agent = agent_factory
    return coordinator


def test_an_unknown_tool_call_produces_a_truthful_retry_note(_stub):
    prompts: list[str] = []

    class _Agent(BaseAgent):
        agent_id = "native_react"

        def run(self, goal, context=None, **_):
            prompts.append(goal)
            if len(prompts) == 1:
                return AgentResult(content="trying", tool_results=[_failed_call()])
            return AgentResult(content="4821 x 37 = 178377")

    _stub.setattr(AgentRegistry, "contains", classmethod(lambda cls, k: True))
    _stub.setattr(AgentRegistry, "get", classmethod(lambda cls, k: _Agent))
    _stub.setattr(AgentRegistry, "keys", classmethod(lambda cls: ["native_react"]))

    engine = type(
        "E",
        (),
        {
            "engine_id": "ollama",
            "list_models": lambda self: ["qwen3.5:2b"],
            "generate": lambda self, *a, **k: {"content": "answer"},
        },
    )()
    from openjarvis.orchestration.planner import Plan

    coordinator = _coordinator(engine, lambda key, model: _Agent(engine, model))
    coordinator._planner = type(
        "P", (), {"plan": lambda self, goal, **k: Plan.single(goal)}
    )()

    result = coordinator.run("What is 4821*37? Use the calculator tool.")

    # The retry is told what actually went wrong, not a guess about verification.
    assert "Unknown tool" in prompts[1], prompts[1]
    assert "failed independent verification" not in prompts[1]
    assert result.steps[0].recovered is True


def test_a_persistent_unknown_tool_reports_failed_with_the_real_reason(_stub):
    class _Agent(BaseAgent):
        agent_id = "native_react"

        def run(self, goal, context=None, **_):
            return AgentResult(content="", tool_results=[_failed_call()])

    _stub.setattr(AgentRegistry, "contains", classmethod(lambda cls, k: True))
    _stub.setattr(AgentRegistry, "get", classmethod(lambda cls, k: _Agent))
    _stub.setattr(AgentRegistry, "keys", classmethod(lambda cls: ["native_react"]))

    engine = type(
        "E",
        (),
        {
            "engine_id": "ollama",
            "list_models": lambda self: ["qwen3.5:2b"],
            "generate": lambda self, *a, **k: {"content": "answer"},
        },
    )()
    from openjarvis.orchestration.planner import Plan

    coordinator = _coordinator(engine, lambda key, model: _Agent(engine, model))
    coordinator._planner = type(
        "P", (), {"plan": lambda self, goal, **k: Plan.single(goal)}
    )()

    result = coordinator.run("Use the calculator tool.")

    step = result.steps[0]
    assert step.failed == 1
    assert step.unverified == 0
    assert "Unknown tool" in step.tool_error
    assert any("Unknown tool" in note for note in result.needs_attention), result.needs_attention

def test_a_prose_action_name_is_reported_as_invalid_not_quoted():
    """A 2B model can put its whole reasoning trace in the action *name*.

    Live, that produced ``tool_name`` = several hundred characters of prose with
    backticks and newlines, which was echoed verbatim into the retry note, the
    X-Ray footer and ``needs_attention``. The name is unusable as a name, so say
    that instead of printing it.
    """
    from openjarvis.orchestration.coordinator import _first_failure_reason

    prose = (
        "skill_calculator(expression=\"4821*37\")` or just the name if it is "
        "auto-discovered. Given the error message it seems the system tried to "
        "invoke a function named `call` with an argument."
    )
    result = AgentResult(
        content="x",
        tool_results=[
            ToolResult(tool_name=prose, content="Unknown tool", success=False)
        ],
    )

    reason = _first_failure_reason(result)

    assert "not a valid tool name" in reason
    assert len(reason) < 220
    assert "auto-discovered" not in reason


def test_an_ordinary_tool_name_is_still_quoted_exactly():
    from openjarvis.orchestration.coordinator import _first_failure_reason

    result = AgentResult(
        content="x",
        tool_results=[
            ToolResult(
                tool_name="calculator",
                content="Unknown tool: calculator",
                success=False,
            )
        ],
    )

    assert _first_failure_reason(result) == "calculator: Unknown tool: calculator"


# -- recovery honesty -----------------------------------------------------


def _live_coordinator(agent_factory):
    """A coordinator whose planner says "one step" and whose agent is scripted."""
    from openjarvis.orchestration.planner import Plan

    engine = type(
        "E",
        (),
        {
            "engine_id": "ollama",
            "list_models": lambda self: ["qwen3.5:2b"],
            "generate": lambda self, *a, **k: {"content": "answer"},
        },
    )()
    coordinator = _coordinator(engine, agent_factory)
    coordinator._planner = type(
        "P", (), {"plan": lambda self, goal, **k: Plan.single(goal)}
    )()
    return coordinator, engine


def test_recovery_that_drops_the_tool_is_reported_as_unverified_not_repaired(_stub):
    """Live, a failed calculator step was "recovered" by pure prose.

    The block said ``recovered: true`` with zero tool evidence while the answer
    claimed the calculation had been executed. A recovery that abandons the tool
    is not a repair and must carry the earlier reason so the user can see it.
    """
    calls: list[int] = []

    class _Agent(BaseAgent):
        agent_id = "native_react"

        def run(self, goal, context=None, **_):
            calls.append(1)
            if len(calls) == 1:
                return AgentResult(content="trying", tool_results=[_failed_call()])
            # Second attempt answers without calling any tool at all.
            return AgentResult(content="111 x 111 = 12321, computed locally")

    _stub.setattr(AgentRegistry, "contains", classmethod(lambda cls, k: True))
    _stub.setattr(AgentRegistry, "get", classmethod(lambda cls, k: _Agent))
    _stub.setattr(AgentRegistry, "keys", classmethod(lambda cls: ["native_react"]))

    coordinator, engine = _live_coordinator(lambda key, model: _Agent(engine, model))
    result = coordinator.run("Compute 111*111 with the calculator.")

    step = result.steps[0]
    assert step.recovered is True
    assert step.abandoned_tool is True
    assert step.verified == 0 and step.unverified == 0
    # The reason the tool was dropped is preserved instead of being thrown away.
    assert "Unknown tool" in step.prior_failure
    assert any("recovered without using a tool" in note for note in result.needs_attention)
    assert step.to_dict()["abandoned_tool"] is True


def test_recovery_that_actually_uses_the_tool_is_not_flagged_as_abandoned(_stub):
    """The flag must not appear when the retry really did call a real tool."""
    calls: list[int] = []

    class _Agent(BaseAgent):
        agent_id = "native_react"

        def run(self, goal, context=None, **_):
            calls.append(1)
            if len(calls) == 1:
                return AgentResult(content="trying", tool_results=[_failed_call()])
            return AgentResult(content="178377", tool_results=[_ok_without_receipt()])

    _stub.setattr(AgentRegistry, "contains", classmethod(lambda cls, k: True))
    _stub.setattr(AgentRegistry, "get", classmethod(lambda cls, k: _Agent))
    _stub.setattr(AgentRegistry, "keys", classmethod(lambda cls: ["native_react"]))

    coordinator, engine = _live_coordinator(lambda key, model: _Agent(engine, model))
    result = coordinator.run("What is 4821*37?")

    step = result.steps[0]
    assert step.recovered is True
    assert step.abandoned_tool is False
    assert step.unverified == 1
    assert not any("recovered without using a tool" in note for note in result.needs_attention)
    # The earlier reason is still available, just not framed as an abandonment.
    assert "Unknown tool" in step.prior_failure


def test_a_reassigned_step_keeps_the_original_failure_reason(_stub):
    """Reassignment used to replace the whole outcome, losing the *why*."""
    seen: list[str] = []

    class _Bad(BaseAgent):
        agent_id = "native_react"

        def run(self, goal, context=None, **_):
            return AgentResult(content="", tool_results=[_failed_call()])

    class _Good(BaseAgent):
        agent_id = "simple"

        def run(self, goal, context=None, **_):
            seen.append(goal)
            return AgentResult(content="answered in prose")

    classes = {"native_react": _Bad, "simple": _Good}
    _stub.setattr(AgentRegistry, "contains", classmethod(lambda cls, k: k in classes))
    _stub.setattr(AgentRegistry, "get", classmethod(lambda cls, k: classes[k]))
    _stub.setattr(AgentRegistry, "keys", classmethod(lambda cls: list(classes)))

    coordinator, engine = _live_coordinator(
        lambda key, model: classes.get(key, _Good)(engine, model)
    )
    result = coordinator.run("What is 4821*37? Use the calculator.")

    step = result.steps[0]
    assert step.reassigned_from == "native_react"
    assert "Unknown tool" in step.prior_failure
    assert step.abandoned_tool is True
    assert any("recovered without using a tool" in note for note in result.needs_attention)


# -- a failed call is never graded verified -------------------------------


def test_a_step_with_a_failed_call_is_neither_ok_nor_usable_downstream():
    """The two properties every surface reads, stated directly.

    ``ok`` drives the answer's grade; ``provides_a_result`` decides whether a
    dependent step may build on it. A failed call must set both to false, so no
    later step and no summary can treat it as work that happened.
    """
    from openjarvis.orchestration.coordinator import StepOutcome

    outcome = StepOutcome(step=PlanStep(index=1, goal="g"), agent="native_react")
    outcome.tool_results = [
        _failed_call("", "Invalid tool call: no tool name was given.")
    ]
    outcome.verified, outcome.failed, outcome.unverified = _tool_counts(
        AgentResult(content="x", tool_results=outcome.tool_results)
    )

    assert (outcome.verified, outcome.failed, outcome.unverified) == (0, 1, 0)
    assert outcome.ok is False
    assert outcome.provides_a_result is False


def test_a_missing_tool_name_is_failed_and_never_verified(_stub):
    """End to end: the honest "invalid call" result is graded as a failure.

    This is the shape the reported defect produced after the fix. It must not
    become an ``ok`` step with a verified answer.
    """

    class _Agent(BaseAgent):
        agent_id = "native_react"

        def run(self, goal, context=None, **_):
            return AgentResult(
                content="The tool could not be used, so this is prose only.",
                tool_results=[
                    ToolResult(
                        tool_name="",
                        content="Invalid tool call: no tool name was given. "
                        "Available tools: think",
                        success=False,
                    )
                ],
            )

    _stub.setattr(AgentRegistry, "contains", classmethod(lambda cls, k: True))
    _stub.setattr(AgentRegistry, "get", classmethod(lambda cls, k: _Agent))
    _stub.setattr(AgentRegistry, "keys", classmethod(lambda cls: ["native_react"]))

    coordinator, engine = _live_coordinator(lambda key, model: _Agent(engine, model))
    result = coordinator.run("Compare microservices with monoliths.")

    step = result.steps[0]
    assert step.verified == 0
    assert step.unverified == 0
    assert step.failed >= 1
    assert step.ok is False
    # The user is told the run was not verified rather than shown a green check.
    assert result.needs_attention


# -- tool-unavailable recovery -------------------------------------------
#
# Phase 17, task 6. A plan can name a tool this run cannot call. The recovery
# has to name the tools that *are* available, and a model that then declines to
# call anything must produce no fabricated call and no verified result.


def test_a_step_naming_an_absent_tool_is_told_the_real_ones(_stub):
    seen: list[str] = []

    class _Agent(BaseAgent):
        agent_id = "native_react"

        def run(self, goal, context=None, **_):
            seen.append(goal)
            # The model answers in prose, calling no tool at all.
            return AgentResult(content="the page could not be opened", tool_results=[])

    class _Think:
        spec = type("S", (), {"name": "think"})()

        def execute(self, **_):
            raise AssertionError("must not run")

    _stub.setattr(AgentRegistry, "contains", classmethod(lambda cls, k: True))
    _stub.setattr(AgentRegistry, "get", classmethod(lambda cls, k: _Agent))
    _stub.setattr(AgentRegistry, "keys", classmethod(lambda cls: ["native_react"]))

    from openjarvis.orchestration.planner import Plan

    engine = type(
        "E",
        (),
        {
            "engine_id": "ollama",
            "list_models": lambda self: ["qwen3.5:2b"],
            "generate": lambda self, *a, **k: {"content": "answer"},
        },
    )()
    coordinator = OrchestrationCoordinator(
        engine=engine, model="qwen3.5:2b", tools=[_Think()]
    )
    coordinator._build_agent = lambda key, model: _Agent(engine, model)
    coordinator._planner = type(
        "P", (), {"plan": lambda self, goal, **k: Plan.single(goal)}
    )()

    result = coordinator.run("Open http://example.test/a with http_request")

    # The step instruction names the missing tool and the ones actually offered.
    assert "`http_request`" in seen[0]
    assert "think" in seen[0]
    assert "do not invent a tool name" in seen[0]

    step = result.steps[0]
    # No call was invented, so nothing failed and nothing was verified.
    assert step.tool_results == []
    assert (step.verified, step.failed, step.unverified) == (0, 0, 0)
    assert step.ok is True
    assert result.needs_attention == []
