"""Regression tests: a small model's malformed tool *call*, not its arguments.

Two defects were measured live on ``qwen3.5:2b`` and are repaired separately from
the JSON-literal repair in ``test_native_react_action_input.py``:

1. The ``Action`` was a sentence - "To fulfill the request, I will construct a
   sentence that starts with Hello..." - instead of a tool name. The executor
   reported ``Unknown tool: <the sentence>``, which consumed a turn and recorded
   a *tool failure the model never actually attempted*. The run was then graded
   on that fabricated failure.
2. The ``Action Input`` for a one-argument tool was a bare JSON string,
   ``"Write the summary"``. That is valid JSON, so the executor rejected it with
   "expected a JSON object, got str".

Both repairs are narrow on purpose: an ambiguous name or a multi-parameter tool
is passed through untouched so the model still receives the honest error rather
than JARVIS guessing which tool or which parameter was meant.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from openjarvis.agents._stubs import AgentContext
from openjarvis.agents.native_react import (
    NativeReActAgent,
    _arguments_from_call,
    _repair_action_input,
    _resolve_tool_name,
    _tool_name_from_call,
)
from openjarvis.core.types import Conversation, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

KNOWN = {"file_read": object(), "calculator": object(), "think": object()}


# -- Action name resolution ------------------------------------------------


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ("calculator", "calculator"),
        ("  calculator  ", "calculator"),
        ("`calculator`", "calculator"),
        ("Calculator", "calculator"),
    ],
)
def test_an_exact_or_obvious_name_is_resolved(action, expected):
    assert _resolve_tool_name(action, KNOWN) == expected


def test_a_sentence_containing_exactly_one_tool_name_resolves_to_it():
    action = (
        "To fulfill the request, I will use the calculator tool to compute 111*111."
    )
    assert _resolve_tool_name(action, KNOWN) == "calculator"


def test_a_plain_word_that_happens_to_be_a_tool_is_not_a_call():
    """``think`` is a tool *and* an ordinary verb. Do not invent a call."""
    action = "I think I should compute this by hand instead."
    assert _resolve_tool_name(action, KNOWN) == action


def test_an_explicit_tool_phrase_resolves_a_plain_word():
    assert _resolve_tool_name("I will call calculator next.", KNOWN) == "calculator"
    assert _resolve_tool_name("Using think first.", KNOWN) == "think"


def test_a_quoted_name_in_a_call_phrase_resolves():
    """Measured live: a backtick stopped the phrase match and lost the call.

    The model wrote ``Call `calculator` with the expression '48*37'``, which is
    unambiguous, but "verb, space, name" stopped at the backtick. The step then
    reported the calculator as abandoned and the arithmetic went unverified.
    """
    action = "Call `calculator` with the expression '48*37'."
    assert _resolve_tool_name(action, KNOWN) == "calculator"


def test_a_quoted_name_after_the_definite_article_resolves():
    assert _resolve_tool_name('Use the "think" tool here.', KNOWN) == "think"


def test_a_quoted_mention_without_a_tool_verb_is_still_not_a_call():
    """Quoting alone must not turn a mentioned word into an executed call."""
    action = "I won't use the word `think` in my answer."
    assert _resolve_tool_name(action, KNOWN) == action


def test_an_identifier_shaped_name_is_accepted_without_a_marker():
    """An underscore cannot be ordinary prose, so it is unambiguous."""
    assert (
        _resolve_tool_name("I need to file_read the notes.", KNOWN) == "file_read"
    )


def test_a_sentence_naming_no_tool_is_passed_through_unchanged():
    action = "I will construct a sentence that starts with Hello."
    # Never invent a tool: the executor must still report the honest error.
    assert _resolve_tool_name(action, KNOWN) == action


def test_a_sentence_naming_two_tools_is_ambiguous_and_passed_through():
    action = "First file_read the notes, then calculator for the total."
    assert _resolve_tool_name(action, KNOWN) == action


def test_empty_action_stays_empty():
    assert _resolve_tool_name("   ", KNOWN) == ""


# -- Action Input repair ---------------------------------------------------


ONE_ARG = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}


def test_a_bare_string_fills_the_single_required_parameter():
    repaired = _repair_action_input('"Write the summary"', ONE_ARG)
    assert json.loads(repaired) == {"query": "Write the summary"}


def test_a_single_parameter_without_a_required_list_is_filled():
    schema = {"type": "object", "properties": {"path": {"type": "string"}}}
    repaired = _repair_action_input('"notes.txt"', schema)
    assert json.loads(repaired) == {"path": "notes.txt"}


def test_a_single_required_parameter_among_optional_ones_is_filled():
    """One required parameter is unambiguous even when others are optional."""
    schema = {
        "type": "object",
        "properties": {"path": {"type": "string"}, "mode": {"type": "string"}},
        "required": ["path"],
    }
    repaired = _repair_action_input('"notes.txt"', schema)
    assert json.loads(repaired) == {"path": "notes.txt"}


def test_a_multi_parameter_tool_is_never_guessed():
    """Two required parameters means a bare string cannot say which one it is."""
    schema = {
        "type": "object",
        "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
        "required": ["path", "content"],
    }
    raw = '"notes.txt"'
    assert _repair_action_input(raw, schema) == raw


def test_a_json_object_is_untouched():
    raw = '{"query": "already fine"}'
    assert _repair_action_input(raw, ONE_ARG) == raw


def test_non_string_json_is_untouched():
    raw = '["a", "b"]'
    assert _repair_action_input(raw, ONE_ARG) == raw


def test_plain_prose_becomes_the_single_string_argument():
    """For a one-string-parameter tool, one line of prose is the argument."""
    assert json.loads(_repair_action_input("not json at all", ONE_ARG)) == {
        "query": "not json at all"
    }


def test_damaged_json_still_errors_honestly():
    """Structure that *looks* like JSON is never reinterpreted as a string."""
    raw = '{"query": "unterminated'
    assert _repair_action_input(raw, ONE_ARG) == raw
    assert _repair_action_input("[1, 2", ONE_ARG) == "[1, 2"


def test_a_bare_unquoted_scalar_fills_a_single_string_parameter():
    """Measured live: ``Action Input: 48*37`` for a one-string-param tool.

    It is not valid JSON, so it failed as "Invalid arguments JSON: Extra data"
    even after the tool name resolved. With a single declared-string parameter
    the intent is unambiguous.
    """
    schema = {
        "type": "object",
        "properties": {"expression": {"type": "string"}},
        "required": ["expression"],
    }
    assert json.loads(_repair_action_input("48*37", schema)) == {"expression": "48*37"}


def test_a_bare_scalar_for_a_number_parameter_is_not_wrapped():
    """A numeric parameter does not say "the model meant this string"."""
    schema = {
        "type": "object",
        "properties": {"count": {"type": "integer"}},
        "required": ["count"],
    }
    assert _repair_action_input("12", schema) == "12"


def test_a_bare_scalar_for_an_untyped_parameter_is_not_wrapped():
    schema = {"type": "object", "properties": {"query": {}}, "required": ["query"]}
    assert _repair_action_input("48*37", schema) == "48*37"


def test_a_multiline_bare_scalar_is_not_wrapped():
    schema = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
    assert _repair_action_input("line one\nline two", schema) == "line one\nline two"


def test_a_bare_scalar_with_json_structure_is_not_wrapped():
    """A broken object must stay broken so the real error is reported."""
    schema = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
    raw = '{"query": "unterminated'
    assert _repair_action_input(raw, schema) == raw


def test_a_bare_scalar_for_a_multi_parameter_tool_is_not_wrapped():
    schema = {
        "type": "object",
        "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
        "required": ["path", "content"],
    }
    assert _repair_action_input("notes.txt", schema) == "notes.txt"


def test_an_overlong_bare_scalar_is_not_wrapped():
    schema = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
    raw = "x" * 201
    assert _repair_action_input(raw, schema) == raw


def test_missing_schema_is_untouched():
    assert _repair_action_input('"x"', None) == '"x"'
    assert _repair_action_input('"x"', {}) == '"x"'


# -- end to end ------------------------------------------------------------


class _SearchStub(BaseTool):
    tool_id = "artifact_search"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="artifact_search",
            description="Search local artifacts.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        )

    def execute(self, **params) -> ToolResult:
        self.seen = params
        return ToolResult(
            tool_name="artifact_search",
            content=f"found:{params.get('query')}",
            success=True,
        )


def _response(content: str) -> dict:
    return {
        "content": content,
        "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10},
        "model": "test-model",
        "finish_reason": "stop",
    }


def test_a_sentence_action_with_a_bare_string_argument_runs_the_real_tool():
    tool = _SearchStub()
    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = [
        _response(
            "Thought: I should search.\n"
            "Action: I will use artifact_search to look up the notes.\n"
            'Action Input: "project notes"'
        ),
        _response("Thought: done.\nFinal Answer: Found the project notes."),
    ]

    result = NativeReActAgent(engine, "test-model", tools=[tool]).run("find notes")

    # The call reached the real tool with the right argument...
    assert tool.seen == {"query": "project notes"}
    assert result.tool_results[0].success is True
    assert result.tool_results[0].content == "found:project notes"
    # ...so the answer is not graded on a fabricated "Unknown tool" failure.
    assert result.content == "Found the project notes."
    assert all("Unknown tool" not in tr.content for tr in result.tool_results)


def test_an_unresolvable_sentence_action_still_reports_unknown_tool():
    """No matching tool name means no repair - the error must stay honest."""
    tool = _SearchStub()
    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = [
        _response(
            "Thought: hmm.\n"
            "Action: I will construct a sentence that starts with hello.\n"
            "Action Input: {}"
        ),
        _response("Thought: fallback.\nFinal Answer: Hello there."),
    ]

    result = NativeReActAgent(engine, "test-model", tools=[tool]).run("say hello")

    assert result.tool_results[0].success is False
    assert "Unknown tool" in result.tool_results[0].content
    assert not hasattr(tool, "seen")


# -- A call-shaped Action name ---------------------------------------------
#
# Measured live: ``qwen3.5:2b`` wrote
# ``tool_caller(skill="calculator", expression="37*48")`` where a tool name
# belongs. The tool was named *and* given the right expression, but the call
# was rejected as unknown and the retry answered in prose. The recovery is
# narrow: one quoted registered name, and one declared parameter.


def test_a_call_shape_yields_its_one_quoted_registered_name():
    action = 'tool_caller(skill="calculator", expression="37*48")'
    assert _tool_name_from_call(action, KNOWN) == "calculator"


def test_a_call_shape_with_no_registered_name_is_not_repaired():
    assert _tool_name_from_call('tool_caller(skill="mathemagics")', KNOWN) == ""


def test_a_call_shape_with_two_registered_names_is_ambiguous():
    action = 'tool_caller(skill="calculator", fallback="file_read")'
    assert _tool_name_from_call(action, KNOWN) == ""


def test_prose_and_bare_words_are_not_call_shapes():
    assert _tool_name_from_call("I will use the calculator", KNOWN) == ""
    assert _tool_name_from_call('the "calculator" tool', KNOWN) == ""


def test_the_argument_is_recovered_under_the_declared_parameter_name():
    spec = _CalculatorStub().spec
    recovered = _arguments_from_call(
        'tool_caller(skill="calculator", expression="37*48")', spec
    )
    assert json.loads(recovered) == {"expression": "37*48"}


def test_no_argument_recovery_for_a_multi_parameter_or_missing_value():
    multi = ToolSpec(
        name="calculator",
        description="",
        parameters={
            "type": "object",
            "properties": {
                "expression": {"type": "string"},
                "precision": {"type": "integer"},
            },
        },
    )
    assert _arguments_from_call('expression="37*48"', multi) == ""
    single = ToolSpec(
        name="calculator",
        description="",
        parameters={"type": "object", "properties": {"expression": {"type": "string"}}},
    )
    assert _arguments_from_call('skill="calculator"', single) == ""


class _CalculatorStub(BaseTool):
    tool_id = "calculator"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="calculator",
            description="Evaluate a mathematical expression.",
            parameters={
                "type": "object",
                "properties": {"expression": {"type": "string"}},
                "required": ["expression"],
            },
        )

    def execute(self, **params) -> ToolResult:
        self.seen = params
        return ToolResult(
            tool_name="calculator",
            content="1776",
            success=True,
        )


def test_a_call_shaped_action_runs_the_named_tool_with_the_recovered_argument():
    tool = _CalculatorStub()
    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = [
        _response(
            "Thought: compute it.\n"
            'Action: tool_caller(skill="calculator", expression="37*48")\n'
            "Action Input: {}"
        ),
        _response("Thought: done.\nFinal Answer: 37*48 is 1776."),
    ]

    result = NativeReActAgent(engine, "test-model", tools=[tool]).run("compute 37*48")

    assert tool.seen == {"expression": "37*48"}
    assert result.tool_results[0].success is True
    assert result.tool_results[0].content == "1776"
    assert all("Unknown tool" not in tr.content for tr in result.tool_results)


def test_a_dependent_arithmetic_step_stops_after_the_first_numeric_result():
    """One verified input means one calculation; a loop doubles it again."""
    tool = _CalculatorStub()
    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = [
        _response(
            "Thought: double it.\n"
            "Action: calculator\n"
            'Action Input: {"expression": "1776*2"}'
        ),
        _response(
            "Thought: double again.\n"
            "Action: calculator\n"
            'Action Input: {"expression": "3552*2"}'
        ),
        _response("Thought: done.\nFinal Answer: 7104"),
    ]
    context = AgentContext(
        conversation=Conversation(),
        metadata={"stop_after_numeric_tool": True},
    )

    result = NativeReActAgent(engine, "test-model", tools=[tool]).run(
        "double the previous result", context
    )

    assert len(result.tool_results) == 1
    assert result.content == "1776"
    assert engine.generate.call_count == 1


def test_without_the_flag_the_loop_can_call_the_tool_again():
    """The stop is opt-in, so multi-call research steps keep working."""
    tool = _CalculatorStub()
    engine = MagicMock(engine_id="mock")
    engine.generate.side_effect = [
        _response(
            "Thought: first.\nAction: calculator\n"
            'Action Input: {"expression": "1776*2"}'
        ),
        _response(
            "Thought: second.\nAction: calculator\n"
            'Action Input: {"expression": "3552*2"}'
        ),
        _response("Thought: done.\nFinal Answer: 7104"),
    ]

    result = NativeReActAgent(engine, "test-model", tools=[tool]).run(
        "double the previous result"
    )

    assert len(result.tool_results) == 2
    assert result.content == "7104"
