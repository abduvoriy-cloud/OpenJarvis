"""A "no tool" word is not a tool call.

Defect (Phase 14 runtime, measured live on ``qwen3.5:9b`` during a ``--deep``
run)::

    jarvis ask --deep "Explain the architectural trade-offs of microservices
    versus monolithic systems."

``qwen3.5:9b`` was selected correctly, then the ReAct loop reported

    Unknown tool: None

and the step failed. The model had written ``Action: None`` - the protocol
skeleton's action slot filled with a word because the question needs no tool.
Read literally, ``None`` is a tool name, so a call was fabricated, a failure was
recorded for something the model never attempted, and the coordinator retried a
step that had done nothing wrong.

Two rules follow, and both are tested here:

1. A closed set of "no tool" words (plus a non-string name) means *no call*.
   Everything else still reaches the executor, so an intended call keeps its
   honest error and a chance to be corrected.
2. When a name does reach the executor and is missing, the answer is "invalid
   call", never "Unknown tool: None" - and it is still a failure, so it can
   never be graded verified.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from openjarvis.agents._stubs import AgentContext
from openjarvis.agents.monitor_operative import MonitorOperativeAgent
from openjarvis.agents.native_react import NativeReActAgent, _resolve_tool_name
from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.agents.tool_actions import (
    absent_action_observation,
    is_absent_tool_name,
)
from openjarvis.core.types import Conversation, ToolCall, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_engine import FakeEngine  # noqa: E402

KNOWN = {"think": object(), "calculator": object(), "file_read": object()}


class _ThinkTool(BaseTool):
    """A real, registered tool so tool resolution has something to match."""

    tool_id = "think"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="think",
            description="Reasoning scratchpad.",
            parameters={
                "type": "object",
                "properties": {"thought": {"type": "string"}},
                "required": ["thought"],
            },
        )

    def execute(self, **params):
        return ToolResult(
            tool_name="think", content=params.get("thought", ""), success=True
        )


# -- The rule itself -------------------------------------------------------


@pytest.mark.parametrize(
    "action",
    ["None", "none", "NONE", "null", "nil", "N/A", "n/a", "-", "--", "", "  ",
     "no_tool", "no tool", "No tool needed", "no action"],
)
def test_no_tool_words_are_recognised(action: str) -> None:
    assert is_absent_tool_name(action, KNOWN) is True


@pytest.mark.parametrize("action", [None, 3, 0, [], {}])
def test_a_non_string_name_is_never_a_tool_name(action) -> None:
    """A JSON null in an action slot is the word, not a name."""
    assert is_absent_tool_name(action, KNOWN) is True


@pytest.mark.parametrize(
    "action",
    [
        "think",
        "calculator",
        "file_read",
        "Call the calculator",
        "To fulfill the request",
    ],
)
def test_real_and_prose_actions_are_not_treated_as_absent(action: str) -> None:
    """The rule is a closed list on purpose.

    Anything looser would silently swallow a call the model meant - a worse
    failure than the one being fixed, because it loses work instead of
    reporting it.
    """
    assert is_absent_tool_name(action, KNOWN) is False


def test_a_tool_literally_named_none_stays_callable() -> None:
    """Registration wins over the word list, so no tool is shadowed."""
    assert is_absent_tool_name("none", {"none": object()}) is False
    assert _resolve_tool_name("none", {"none": object()}) == "none"


def test_resolve_tool_name_returns_empty_for_a_no_tool_word() -> None:
    assert _resolve_tool_name("None", KNOWN) == ""
    assert _resolve_tool_name("null", KNOWN) == ""


def test_the_correction_is_an_observation_not_a_result() -> None:
    """It names no tool result, so no receipt or failure can be minted from it."""
    text = absent_action_observation("None")
    assert "No tool was called" in text
    assert "Final Answer" in text


# -- ReAct ---------------------------------------------------------------


def _react(responses, *, model="qwen3.5:9b", max_turns=3):
    agent = NativeReActAgent(
        FakeEngine(responses),
        model=model,
        tools=[_ThinkTool()],
        max_turns=max_turns,
    )
    return agent.run(
        "Explain the architectural trade-offs of microservices versus monoliths.",
        AgentContext(conversation=Conversation(), tools=["think"]),
    )


def test_react_none_action_does_not_fabricate_a_tool_call() -> None:
    result = _react(
        [
            {
                "content": (
                    "Thought: This is an explanation task; no tool is needed.\n"
                    "Action: None\n"
                    "Action Input: {}"
                )
            },
            {
                "content": (
                    "Final Answer: Monoliths are simpler; microservices scale teams."
                )
            },
        ]
    )
    assert result.tool_results == []
    assert result.turns == 2
    assert result.content.startswith("Monoliths are simpler")


@pytest.mark.parametrize("word", ["None", "null", "N/A"])
def test_every_no_tool_word_is_handled_the_same_way(word: str) -> None:
    result = _react(
        [
            {
                "content": (
                    f"Thought: nothing to run.\nAction: {word}\nAction Input: {{}}"
                )
            },
            {"content": "Final Answer: done"},
        ]
    )
    assert result.tool_results == []


def test_the_correction_is_offered_once_and_never_loops_to_the_budget() -> None:
    """A model that repeats it is answered, not nudged forever."""
    result = _react(
        [
            {"content": "Action: None\nAction Input: {}"},
            {"content": "Action: None\nAction Input: {}"},
            {"content": "Final Answer: never reached"},
        ],
        max_turns=4,
    )
    assert result.tool_results == []
    assert result.turns == 2


def test_a_genuinely_unknown_prose_action_is_still_reported() -> None:
    """The narrow rule must not hide a real bad call."""
    result = _react(
        [
            {"content": "Action: do something useful\nAction Input: {}"},
            {"content": "Final Answer: done"},
        ]
    )
    assert len(result.tool_results) == 1
    failure = result.tool_results[0]
    assert failure.success is False
    assert failure.content.startswith("Unknown tool: do something useful")


def test_a_real_tool_still_runs_on_the_deep_model() -> None:
    """Deep (9b) escalation must not change how tools are selected."""
    result = _react(
        [
            {"content": 'Action: think\nAction Input: {"thought": "compare both"}'},
            {"content": "Final Answer: compared"},
        ],
        model="qwen3.5:9b",
    )
    assert len(result.tool_results) == 1
    assert result.tool_results[0].success is True
    assert result.tool_results[0].tool_name == "think"


# -- Structured orchestrator ---------------------------------------------


def test_structured_tool_none_is_not_dispatched() -> None:
    agent = OrchestratorAgent(
        FakeEngine(
            [
                {"content": "THOUGHT: no tool needed\nTOOL: None\nINPUT: {}"},
                {"content": "FINAL_ANSWER: monoliths trade scale for simplicity"},
            ]
        ),
        model="qwen3.5:9b",
        tools=[_ThinkTool()],
        mode="structured",
        max_turns=3,
    )
    result = agent.run("Compare microservices and monoliths")
    assert result.tool_results == []
    assert "monoliths trade scale" in result.content


# -- Operative text protocol ---------------------------------------------


def _operative(responses, *, max_turns=3):
    agent = MonitorOperativeAgent(
        FakeEngine(responses),
        model="qwen3.5:9b",
        tools=[_ThinkTool()],
        max_turns=max_turns,
    )
    return agent.run("Compare microservices and monoliths")


@pytest.mark.parametrize("word", ["None", "none", "null", "N/A"])
def test_operative_text_protocol_does_not_dispatch_a_no_tool_word(word: str) -> None:
    result = _operative(
        [
            {
                "content": (
                    f"Thought: nothing to run.\nAction: {word}\nAction Input: {{}}"
                )
            },
            {"content": "Final Answer: dev and ops both matter."},
        ]
    )
    assert result.tool_results == []
    assert result.content.startswith("Final Answer: dev and ops both matter")


def test_operative_text_protocol_still_extracts_a_real_tool() -> None:
    call = MonitorOperativeAgent._extract_tool_call(
        'Action: think\nAction Input: {"thought": "x"}'
    )
    assert call is not None
    assert call[0] == "think"


# -- Executor choke point -------------------------------------------------


@pytest.mark.parametrize("name", [None, "", "   "])
def test_a_missing_tool_name_is_reported_as_invalid_not_unknown(name) -> None:
    """`Unknown tool: None` read as though a tool called None existed."""
    executor = ToolExecutor([_ThinkTool()])
    result = executor.execute(ToolCall(id="call-1", name=name, arguments="{}"))
    assert result.success is False
    assert result.tool_name == ""
    assert result.content.startswith("Invalid tool call: no tool name was given")
    assert "Unknown tool" not in result.content


def test_an_unknown_named_tool_still_gets_the_unknown_tool_message() -> None:
    executor = ToolExecutor([_ThinkTool()])
    result = executor.execute(ToolCall(id="call-1", name="nope", arguments="{}"))
    assert result.success is False
    assert result.tool_name == "nope"
    assert result.content.startswith("Unknown tool: nope")
    assert "think" in result.content
