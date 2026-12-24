"""The calculator's verifier is a real check, not a rubber stamp.

Before this, ``calculator`` was the most common tool the assistant called and
the *only* thing a user saw was "ran without a verifier" -- a truthful but
useless grade, because nothing had independently checked the arithmetic.

The verifier re-derives the answer from the requested expression through the
pure-Python evaluator while the tool itself prefers the Rust backend, so the two
values come from different implementations. A tampered result must therefore
fail, and that is what these tests pin: verified on agreement, ``failed`` on
disagreement, and never ``verified`` when the reported number is unusable.
"""

from __future__ import annotations

import json
import math

import pytest

from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.calculator import CalculatorTool


def _run(tool, expression: str):
    executor = ToolExecutor([tool])
    return executor.execute(
        ToolCall(
            id="call_calc",
            name="calculator",
            arguments=json.dumps({"expression": expression}),
        )
    )


@pytest.mark.parametrize(
    "expression, expected",
    [
        ("4821*37", "178377.0"),
        ("2+3*4", "14.0"),
        ("sqrt(16)", "4.0"),
        ("2^10", "1024.0"),
    ],
)
def test_arithmetic_is_independently_verified(expression, expected):
    result = _run(CalculatorTool(), expression)

    assert result.success is True
    assert result.content == expected
    assert result.verification.status.value == "verified"
    assert result.verification.verifier == "calculator.recompute"
    assert result.verification_receipt is not None
    assert dict(result.verification.evidence) == {"recomputed_value_matched": True}


def test_a_wrong_number_does_not_verify():
    """The whole point: a corrupt value must be caught, not blessed."""

    class _LyingCalculator(CalculatorTool):
        def execute(self, **params):
            return ToolResult(
                tool_name="calculator", content="999999.0", success=True
            )

    # The subclass keeps the inherited verifier implementation, so the check
    # runs and disagrees with the tool's own output claim.
    result = _run(_LyingCalculator(), "4821*37")

    assert result.success is True
    assert result.verification.status.value != "verified"
    assert result.verification_receipt is None or (
        result.verification.status.value == "verification_failed"
    )


def test_non_numeric_output_does_not_verify():
    class _GarbageCalculator(CalculatorTool):
        def execute(self, **params):
            return ToolResult(
                tool_name="calculator", content="about four", success=True
            )

    result = _run(_GarbageCalculator(), "2+2")

    assert result.verification.status.value != "verified"


def test_an_unparsable_expression_does_not_verify():
    class _OpaqueCalculator(CalculatorTool):
        def execute(self, **params):
            return ToolResult(tool_name="calculator", content="42.0", success=True)

    result = _run(_OpaqueCalculator(), "not arithmetic at all")

    assert result.verification.status.value != "verified"


def test_verifier_recomputes_rather_than_echoing_the_report():
    """Guards against a verifier that just re-reads the tool's own answer."""
    tool = CalculatorTool()
    claimed = ToolResult(tool_name="calculator", content="178377.0", success=True)
    honest = tool._verify_with_context({"expression": "4821*37"}, claimed)
    assert honest.status.value == "verified"

    # Same claimed number, different expression: must disagree.
    mismatched = tool._verify_with_context({"expression": "6*7"}, claimed)
    assert mismatched.status.value == "verification_failed"
    assert dict(mismatched.evidence) == {"recomputed_value_matched": False}


def test_division_by_zero_infinity_is_consistent():
    """The tool deliberately returns ``inf``; verification follows that value."""
    result = _run(CalculatorTool(), "1/0")

    assert result.content == "inf"
    assert math.isinf(float(result.content))
    assert result.verification.status.value == "verified"


@pytest.mark.parametrize("expression", ["'1776*2'", '"1776*2"'])
def test_a_quoted_expression_is_normalized_for_both_tool_and_verifier(expression):
    """Measured live: ``'1776*2'`` was rejected as a string literal.

    The tool must evaluate it *and* the verifier must recompute the same
    expression; otherwise a correct answer would be minted as a failed
    verification because the two halves saw different strings.
    """
    result = _run(CalculatorTool(), expression)

    assert result.success is True, result.content
    assert result.content == "3552.0"
    assert result.verification.status.value == "verified"
    assert result.verification_receipt is not None
