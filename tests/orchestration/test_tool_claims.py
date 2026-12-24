"""Prose must not claim a tool ran when no call succeeded.

Measured live on the demo server: a delegated step answered

    "The computation for 48x37 has been completed using the calculator:"

with zero tool results and no number at all. The orchestration block was honest
(``tool_evidence: none``), but the sentence the user reads asserts the tool
performed the work. ``needs_attention`` lives in a collapsed footer, so the
answer itself has to deny the claim.

These tests pin both directions:

* a real claim is caught, recorded on the step, and denied in the answer;
* advice ("you could use the calculator"), a plain result, and a claim about a
  tool that *did* succeed are all left alone - a caveat the answer does not need
  is a false accusation, which is the same defect from the other side.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import ToolResult
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.coordinator import OrchestrationCoordinator
from openjarvis.orchestration.planner import Plan, PlanStep


class _Engine:
    engine_id = "test"

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        return {"content": "", "usage": {}}


class _Tool:
    """Minimal stand-in for a registered tool (name only)."""

    def __init__(self, name):
        self.spec = type("Spec", (), {"name": name})()


@pytest.fixture(autouse=True)
def _local_only_models(monkeypatch):
    from openjarvis.orchestration.capabilities import ModelCapabilities

    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(model_id="qwen3.5:2b", engine_key="test", source="test")
        ],
    )


def _register(name, content, tool_results=()):
    @AgentRegistry.register(name)
    class _Agent(BaseAgent):
        agent_id = name

        def run(self, input, context=None, **kwargs):
            return AgentResult(content=content, tool_results=list(tool_results))

    return _Agent


def _run(content, *, tool_results=(), tools=("calculator", "think")):
    _register("claim_agent", content, tool_results)
    coord = OrchestrationCoordinator(
        engine=_Engine(),
        model="qwen3.5:2b",
        engine_key="test",
        tools=[_Tool(name) for name in tools],
    )
    plan = Plan(
        goal="compute",
        steps=(PlanStep(index=1, goal="compute", agent="claim_agent"),),
        source="test",
    )
    coord._planner = type("P", (), {"plan": lambda self, goal, **k: plan})()
    return coord.run("compute")


# -- detection -------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "The computation has been completed using the calculator:",
        "The calculation from the calculator is 1,776.",
        "I used the calculator and got 1776.",
        "Ran the calculator to confirm.",
    ],
)
def test_a_claim_of_a_tool_that_did_not_run_is_caught(text):
    assert OrchestrationCoordinator._claimed_tool_names(
        text, ["calculator", "think"]
    ) == ["calculator"]


@pytest.mark.parametrize(
    "text",
    [
        "You could use a calculator for this.",
        "You should call the calculator next.",
        "We can use the think tool here.",
        "The result of 48*37 is 1776.",
        "I am not sure how to do that.",
        "",
    ],
)
def test_advice_and_plain_prose_are_not_claims(text):
    assert OrchestrationCoordinator._claimed_tool_names(
        text, ["calculator", "think"]
    ) == []


def test_a_tool_that_was_not_available_is_never_accused():
    """Only names the step actually had can be a false claim about it."""
    assert (
        OrchestrationCoordinator._claimed_tool_names(
            "I used the calculator.", ["think", "web_search"]
        )
        == []
    )


@pytest.mark.parametrize(
    "text",
    [
        # ``think`` is a tool *and* an everyday verb - the same collision §24.1
        # bounded for name resolution. Silence is the safe reading here.
        "I used to think that this was easy.",
        "I used the think approach.",
        "I called think first.",
    ],
)
def test_an_ambiguous_word_needs_explicit_tool_evidence(text):
    assert OrchestrationCoordinator._claimed_tool_names(text, ["think"]) == []


@pytest.mark.parametrize(
    "text",
    [
        "I used the think tool to plan.",
        "I ran the `think` step.",
        "Called the think tool twice.",
    ],
)
def test_an_ambiguous_word_with_tool_evidence_is_a_claim(text):
    assert OrchestrationCoordinator._claimed_tool_names(text, ["think"]) == ["think"]


# -- the step record and the answer ---------------------------------------


def test_the_claim_is_recorded_and_the_answer_is_corrected():
    result = _run("The computation has been completed using the calculator:")

    assert result.steps[0].claimed_tools == ["calculator"]
    assert result.steps[0].to_dict()["claimed_tools"] == ["calculator"]
    assert any("no such tool call succeeded" in note for note in result.needs_attention)
    # The model's words survive; the denial is a separate sentence.
    assert result.answer.startswith("The computation has been completed")
    assert "no calculator call succeeded in this run" in result.answer


def test_a_successful_tool_call_is_not_accused():
    ok = ToolResult(tool_name="calculator", content="1776.0", success=True)
    result = _run("The calculation from the calculator is 1776.", tool_results=[ok])

    assert result.steps[0].claimed_tools == []
    assert not any("no such tool call succeeded" in n for n in result.needs_attention)
    assert "Note:" not in result.answer


def test_a_failed_call_does_not_count_as_using_the_tool():
    """A failed call is graded failed; the claim is still false."""
    bad = ToolResult(tool_name="calculator", content="error", success=False)
    result = _run("I used the calculator and got 1776.", tool_results=[bad])

    assert result.steps[0].claimed_tools == ["calculator"]
    assert "no calculator call succeeded" in result.answer


def test_a_clean_answer_gets_no_caveat():
    result = _run("The result of 48*37 is 1776.")
    assert result.steps[0].claimed_tools == []
    assert "Note:" not in result.answer


def test_the_caveat_names_every_claimed_tool_once():
    result = _run("I used the calculator, and I used the think tool.")
    assert sorted(result.steps[0].claimed_tools) == ["calculator", "think"]
    assert result.answer.count("Note:") == 1
    note = result.answer.split("Note:")[-1]
    assert "calculator" in note
    assert "think" in note


def test_a_repeated_claim_produces_one_note():
    result = _run("I used the calculator. Then I used the calculator again.")
    assert result.steps[0].claimed_tools == ["calculator"]
    assert result.answer.count("Note:") == 1


def test_an_empty_answer_gets_no_note():
    result = _run("")
    assert result.steps[0].claimed_tools == []
    assert result.answer == ""
