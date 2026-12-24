"""The synthesis check: does the answer state a number no tool produced?

Measured live, E3 produced two correct, independently verified receipts
(1776 and 3552) and a final sentence of ``14,208``. Grading the tool calls
could not catch that - the tools were right. This module is the second
judgement: the sentence built *from* those receipts must not invent a value.

The check is deliberately narrow. It only applies when every verified receipt
in the run is numeric, it treats the goal's own numbers as legitimate, and it
ignores structural labels such as ``Step 2``. A failure never rewrites the
model's words; it is reported and the run is marked unresolved.
"""

from __future__ import annotations

import itertools

import pytest

from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import (
    _RECEIPT_ISSUER_CAPABILITY,
    _issue_verification_receipt,
)
from openjarvis.orchestration.consistency import (
    SynthesisCheck,
    arithmetic_evidence,
    check_synthesis,
    format_number,
    numbers_in,
    verified_numeric_outputs,
)

_seq = itertools.count(1)


def _result(content: str, *, status=VerificationStatus.VERIFIED, success=True):
    """A result carrying a receipt the resolver will actually accept."""
    verified = status is VerificationStatus.VERIFIED
    verification = VerificationResult(
        status=status,
        verifier="calculator.recompute",
        evidence={"recomputed_value_matched": verified},
    )
    result = ToolResult(
        tool_name="calculator",
        content=content,
        success=success,
        verification=verification,
    )
    result.verification_receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="consistency-test",
        invocation_id=f"consistency-{next(_seq):08d}",
        tool_name="calculator",
        tool_call_id="call-1",
        verification=verification,
        trusted_verifier_id="calculator.recompute",
        execution_success=success,
    )
    return result


def _unverified(content: str):
    return ToolResult(tool_name="calculator", content=content, success=True)


# -- parsing ---------------------------------------------------------------


def test_numbers_are_read_with_commas_decimals_and_signs():
    assert numbers_in("14,208 and -3 and 1776.0") == [
        ("14,208", 14208.0),
        ("-3", -3.0),
        ("1776.0", 1776.0),
    ]


def test_identifiers_are_not_quantities():
    assert numbers_in("qwen3.5:2b and utf8") == []


def test_format_number_hides_a_float_artefact():
    assert format_number(3552.0) == "3552"
    assert format_number(3.5) == "3.5"


# -- evidence --------------------------------------------------------------


def test_verified_numeric_outputs_are_collected_and_deduplicated():
    values = verified_numeric_outputs(
        [_result("1776"), _result("1776.0"), _result("3552")]
    )
    assert values == [1776.0, 3552.0]


def test_unverified_and_failed_results_are_not_evidence():
    failed = _result(
        "7104", status=VerificationStatus.VERIFICATION_FAILED, success=True
    )
    assert verified_numeric_outputs([_unverified("1776"), failed]) == []


def test_arithmetic_evidence_requires_every_verified_receipt_to_be_numeric():
    assert arithmetic_evidence([_result("1776"), _result("3552")]) is True
    # A file read is verified too, but its output is prose. Judging a summary
    # of it for "invented numbers" would flag ordinary dates and counts.
    prose = _result("wrote 12 bytes")
    assert arithmetic_evidence([_result("1776"), prose]) is False


def test_no_verified_results_means_nothing_to_check():
    assert arithmetic_evidence([_unverified("1776")]) is False
    assert check_synthesis(
        "14,208", verified_values=[], task_values=[37, 48, 2]
    ).checked is False


# -- the E3 conflict -------------------------------------------------------


def test_the_measured_14208_is_a_conflict():
    check = check_synthesis(
        "The result of doubling the answer from Step 2 is **14,208**.",
        verified_values=[1776.0, 3552.0],
        task_values=[37.0, 48.0, 2.0],
    )
    assert check.checked is True
    assert check.consistent is False
    assert check.conflicts == ("14,208",)
    assert check.verified_values == (1776.0, 3552.0)
    assert "14,208" in check.reason()
    assert "3552" in check.reason()


def test_a_correct_synthesis_is_consistent():
    check = check_synthesis(
        "37 * 48 = 1776, and doubling that gives 3552.",
        verified_values=[1776.0, 3552.0],
        task_values=[37.0, 48.0, 2.0],
    )
    assert check.checked is True
    assert check.consistent is True
    assert check.conflicts == ()


def test_a_comma_grouped_verified_value_matches_the_float():
    check = check_synthesis(
        "The answer is 3,552.",
        verified_values=[3552.0],
        task_values=[],
    )
    assert check.consistent is True


def test_an_equation_operand_is_not_a_fabricated_result():
    """``1776 * 2 = 3552`` performs the step; the 2 is an input, not a claim."""
    check = check_synthesis(
        "1776 * 2 = 3552.",
        verified_values=[3552.0],
        task_values=[1776.0],
    )
    assert check.consistent is True


def test_a_wrong_equation_result_is_still_a_conflict():
    check = check_synthesis(
        "1776 * 2 = 8944.",
        verified_values=[1776.0, 3552.0],
        task_values=[],
    )
    assert check.conflicts == ("8944",)


def test_a_number_only_in_step_prose_is_not_allowed():
    """The step text may itself be the mistake this check exists to catch."""
    check = check_synthesis(
        "The second step said 7104.",
        verified_values=[1776.0, 3552.0],
        task_values=[37.0, 48.0, 2.0],
    )
    assert check.consistent is False


def test_step_labels_and_list_markers_are_not_fabricated_values():
    answer = (
        "Step 1 found 1776. Step 2 doubled it.\n"
        "1. 3552 is the result\n"
        "2. Nothing further is needed."
    )
    check = check_synthesis(
        answer,
        verified_values=[1776.0, 3552.0],
        task_values=[37.0, 48.0, 2.0],
    )
    assert check.consistent is True


def test_conflicts_are_bounded():
    answer = " ".join(str(value) for value in range(100, 140))
    check = check_synthesis(
        answer, verified_values=[1.0], task_values=[]
    )
    assert len(check.conflicts) <= 5


def test_reason_is_empty_when_consistent_or_unchecked():
    assert SynthesisCheck(checked=False, consistent=True).reason() == ""
    assert SynthesisCheck(checked=True, consistent=True).reason() == ""


def test_to_dict_is_plain_data_for_a_transport_surface():
    check = check_synthesis(
        "14,208", verified_values=[1776.0, 3552.0], task_values=[2.0]
    )
    assert check.to_dict() == {
        "checked": True,
        "consistent": False,
        "conflicts": ["14,208"],
        "verified_values": ["1776", "3552"],
    }
