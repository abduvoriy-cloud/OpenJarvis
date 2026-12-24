"""Contract tests for executor-minted verification receipts (Phase 1a).

The defect these pin: ``ToolResult.verification`` is caller-supplied, so before
receipts existed any code that could build a ``ToolResult`` could make every
display surface report ``verified`` without a tool ever running. A receipt can
only be minted by ``ToolExecutor`` and is bound to the result it describes, so
``resolve_*`` returns ``NOT_VERIFIED`` for anything unprovenanced.
"""

from __future__ import annotations

import dataclasses

import pytest

from openjarvis.core.types import (
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    RECEIPT_CONTRACT_ID,
    RECEIPT_VERSION,
    VerificationReceipt,
    _RECEIPT_ISSUER_CAPABILITY,
    _issue_verification_receipt,
    _reset_issued_receipts,
    _reset_receipt_claims,
    resolve_tool_result_verification,
    resolve_verification,
    resolve_verification_fields,
)


AFFIRMATIVE = {"content_read_back_matched": True}
NEGATIVE = {"content_read_back_matched": False}


@pytest.fixture(autouse=True)
def _clean_claims():
    """Each test starts with an empty replay record and mint record."""
    _reset_receipt_claims()
    _reset_issued_receipts()
    yield
    _reset_receipt_claims()
    _reset_issued_receipts()


_seq = 0


def _mint(
    *,
    success=True,
    tool_name="file_write",
    status=VerificationStatus.VERIFIED,
    verifier="read_back",
    evidence=None,
    invocation_id=None,
    executor_instance="contract-test-executor",
    trusted_verifier_id=None,
):
    global _seq
    _seq += 1
    return _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance=executor_instance,
        invocation_id=invocation_id or f"{_seq:016x}",
        tool_name=tool_name,
        tool_call_id="call-1",
        verification=VerificationResult(
            status=status,
            verifier=verifier,
            evidence=AFFIRMATIVE if evidence is None else evidence,
        ),
        # Defaults to the same identity the executor would report; the
        # untrusted-verifier case overrides it to prove the gate.
        trusted_verifier_id=(
            verifier if trusted_verifier_id is None else trusted_verifier_id
        ),
        execution_success=success,
    )


def _result(receipt=None, *, success=True, tool_name="file_write"):
    result = ToolResult(
        tool_name=tool_name,
        content="private",
        success=success,
        verification=VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="read_back",
            evidence=AFFIRMATIVE,
        ),
    )
    result.verification_receipt = receipt
    return result


# -- C-01..C-04: minting preconditions ---------------------------------------


def test_c01_receipt_requires_the_issuer_capability():
    with pytest.raises(RuntimeError, match="only be issued by the tool executor"):
        _issue_verification_receipt(
            _capability=object(),
            executor_instance="e",
            invocation_id="1",
            tool_name="file_write",
            tool_call_id="c",
            verification=VerificationResult(
                status=VerificationStatus.VERIFIED,
                verifier="read_back",
                evidence=AFFIRMATIVE,
            ),
            trusted_verifier_id="read_back",
            execution_success=True,
        )


def test_c02_untrusted_verifier_mints_no_receipt():
    """A verifier identity the executor did not accept cannot sign anything."""
    assert (
        _mint(
            verifier="attacker",
            evidence=AFFIRMATIVE,
            trusted_verifier_id="read_back",
        )
        is None
    )


def test_c03_affirmative_receipt_requires_the_outcome_key():
    """VERIFIED with evidence that does not carry the outcome key is refused."""
    assert _mint(evidence={"completed": True}) is None


def test_c04_failed_execution_mints_no_receipt():
    assert _mint(success=False) is None


def test_c05_receipt_shape_is_versioned_and_frozen():
    receipt = _mint()
    assert isinstance(receipt, VerificationReceipt)
    assert receipt.receipt_version == RECEIPT_VERSION
    assert receipt.contract_id == RECEIPT_CONTRACT_ID
    with pytest.raises(dataclasses.FrozenInstanceError):
        receipt.status = VerificationStatus.NOT_VERIFIED  # type: ignore[misc]


# -- C-06..C-09: resolver binding --------------------------------------------


def test_c06_bound_receipt_resolves_as_verified():
    result = _result(_mint())
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.VERIFIED
    )


def test_c07_missing_receipt_is_not_verified():
    result = _result(None)
    resolved = resolve_tool_result_verification(result)
    assert resolved.status is VerificationStatus.NOT_VERIFIED
    assert resolved.evidence == {}


def test_c08_forged_verification_field_is_ignored():
    """The whole point: a hand-set ``verification`` cannot claim success."""
    result = ToolResult(
        tool_name="file_write",
        content="private",
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="read_back",
            evidence=AFFIRMATIVE,
        ),
    )
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


def test_c09_receipt_for_another_tool_is_rejected():
    result = _result(_mint(tool_name="file_write"), tool_name="shell")
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


def test_c10_receipt_with_a_different_success_signal_is_rejected():
    receipt = _mint(success=True)
    result = _result(receipt, success=False)
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


# -- C-11..C-13: tampering and replay ---------------------------------------


@pytest.mark.parametrize(
    "mutate",
    [
        {"contract_id": "openjarvis.verification.v0"},
        {"receipt_version": 99},
        {"receipt_id": ""},
        {"executor_instance": ""},
        {"invocation_id": ""},
        {"verifier": ""},
    ],
)
def test_c11_malformed_receipts_fail_closed(mutate):
    result = _result(_mint())
    result.verification_receipt = dataclasses.replace(
        result.verification_receipt, **mutate
    )
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


def test_c12_non_receipt_object_is_rejected():
    result = _result()
    result.verification_receipt = {"status": "verified"}
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


def test_c13_different_receipt_for_the_same_invocation_is_replay():
    first = _mint(invocation_id="00000000000000aa")
    second = _mint(invocation_id="00000000000000aa")

    assert resolve_verification(_result(first), receipt=first).status is (
        VerificationStatus.VERIFIED
    )
    assert resolve_verification(_result(second), receipt=second).status is (
        VerificationStatus.NOT_VERIFIED
    )


def test_c14_same_receipt_may_be_resolved_repeatedly():
    """Several surfaces read one result; that must not look like replay."""
    receipt = _mint()
    result = _result(receipt)
    for _ in range(3):
        assert resolve_tool_result_verification(result).status is (
            VerificationStatus.VERIFIED
        )


# -- C-13b: authenticity (the receipt itself is forgeable) -------------------


def _forged_receipt(**overrides):
    """A shape-valid receipt built directly, without the issuer.

    This is the exact hole C-13b closes: every field can be written by hand, so
    field validation alone can never tell it from a minted one.
    """
    fields = dict(
        receipt_version=RECEIPT_VERSION,
        contract_id=RECEIPT_CONTRACT_ID,
        receipt_id="deadbeef",
        executor_instance="contract-test-executor",
        invocation_id="00000000000000bb",
        tool_name="file_write",
        tool_call_id="call-1",
        issued_at=0.0,
        status=VerificationStatus.VERIFIED,
        verifier="read_back",
        evidence=(("content_read_back_matched", True),),
        execution_success=True,
    )
    fields.update(overrides)
    return VerificationReceipt(**fields)


def test_c13b_hand_built_receipt_is_not_verified():
    """A fabricated receipt must not pass: only the issuer's object counts."""
    result = _result()
    result.verification_receipt = _forged_receipt()
    assert resolve_tool_result_verification(result).status is (
        VerificationStatus.NOT_VERIFIED
    )


def test_c13c_copy_of_a_genuine_receipt_is_not_verified():
    """Copied fields prove nothing about origin, so identity, not equality."""
    genuine = _mint()
    copy = dataclasses.replace(genuine)
    assert copy == genuine  # structurally identical ...
    result = _result()
    result.verification_receipt = copy
    assert resolve_tool_result_verification(result).status is (  # ... yet rejected
        VerificationStatus.NOT_VERIFIED
    )


def test_c13d_forgery_cannot_occupy_a_real_invocation():
    """A forged receipt must not poison the slot for the genuine one."""
    invocation = "00000000000000cc"
    forged = _forged_receipt(invocation_id=invocation)
    assert resolve_verification(
        _result(), receipt=forged
    ).status is VerificationStatus.NOT_VERIFIED

    genuine = _mint(invocation_id=invocation)
    assert resolve_verification(
        _result(genuine), receipt=genuine
    ).status is VerificationStatus.VERIFIED


# -- C-15..C-17: flattened claims and negative outcomes ---------------------


def test_c15_flattened_affirmative_claim_without_receipt_is_downgraded():
    resolved = resolve_verification_fields(
        status=VerificationStatus.VERIFIED,
        verifier="read_back",
        evidence=AFFIRMATIVE,
        execution_success=True,
        receipt=None,
        tool_name="file_write",
    )
    assert resolved.status is VerificationStatus.NOT_VERIFIED


def test_c16_flattened_affirmative_claim_with_receipt_is_preserved():
    receipt = _mint()
    resolved = resolve_verification_fields(
        status=VerificationStatus.VERIFIED,
        verifier="read_back",
        evidence=AFFIRMATIVE,
        execution_success=True,
        receipt=receipt,
        tool_name="file_write",
    )
    assert resolved.status is VerificationStatus.VERIFIED


def test_c17_negative_outcomes_are_preserved_without_a_receipt():
    """A tool reporting its own failure is a downgrade, not an escalation."""
    resolved = resolve_verification_fields(
        status=VerificationStatus.VERIFICATION_FAILED,
        verifier="read_back",
        evidence=NEGATIVE,
        execution_success=True,
        receipt=None,
        tool_name="file_write",
    )
    assert resolved.status is VerificationStatus.VERIFICATION_FAILED
    assert resolved.evidence == NEGATIVE


def test_c17b_negative_outcome_survives_the_tool_result_resolver():
    """Both resolvers must agree: a negative claim is preserved unprovenanced.

    ``resolve_verification_fields`` already did this; ``resolve_verification``
    used to discard it, which made ``jarvis ask --json`` and the API disagree
    about the same result.
    """
    result = ToolResult(
        tool_name="file_write",
        content="written",
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFICATION_FAILED,
            verifier="read_back",
            evidence=NEGATIVE,
        ),
    )
    assert result.verification_receipt is None

    resolved = resolve_tool_result_verification(result)

    assert resolved.status is VerificationStatus.VERIFICATION_FAILED
    assert resolved.verifier == "read_back"
    assert resolved.evidence == NEGATIVE


def test_c17c_negative_outcome_never_upgrades_to_verified():
    """A non-verified negative claim cannot become ``verified`` by any route."""
    result = ToolResult(
        tool_name="file_write",
        content="written",
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFICATION_FAILED,
            verifier="read_back",
            evidence=NEGATIVE,
        ),
    )
    # Even with a fabricated receipt attached, the status stays negative.
    result.verification_receipt = _mint(
        status=VerificationStatus.VERIFICATION_FAILED,
        evidence=NEGATIVE,
    )
    assert resolve_tool_result_verification(result).status is not (
        VerificationStatus.VERIFIED
    )


def test_c18_resolvers_never_raise_on_garbage():
    class Exploding:
        @property
        def tool_name(self):
            raise RuntimeError("boom")

        @property
        def success(self):
            raise RuntimeError("boom")

        @property
        def verification_receipt(self):
            raise RuntimeError("boom")

    assert resolve_tool_result_verification(Exploding()).status is (
        VerificationStatus.NOT_VERIFIED
    )
    assert resolve_verification(Exploding(), receipt=None).status is (
        VerificationStatus.NOT_VERIFIED
    )


def test_c19_executor_mints_a_receipt_for_a_real_read_back(tmp_path):
    """End-to-end: a genuine file write is provably verified."""
    import json

    from openjarvis.core.types import ToolCall
    from openjarvis.tools._stubs import ToolExecutor
    from openjarvis.tools.file_write import FileWriteTool

    executor = ToolExecutor([FileWriteTool(allowed_dirs=[str(tmp_path)])])
    result = executor.execute(
        ToolCall(
            id="call-1",
            name="file_write",
            arguments=json.dumps(
                {"path": str(tmp_path / "out.txt"), "content": "hello"}
            ),
        )
    )

    assert result.success is True
    assert result.verification.status is VerificationStatus.VERIFIED
    assert result.verification_receipt is not None
    resolved = resolve_tool_result_verification(result)
    assert resolved.status is VerificationStatus.VERIFIED
    assert resolved.evidence == {"content_read_back_matched": True}


def test_c20_executor_mints_distinct_receipts_per_invocation(tmp_path):
    """Two calls on one executor must not share a receipt (no replay)."""
    import json

    from openjarvis.core.types import ToolCall
    from openjarvis.tools._stubs import ToolExecutor
    from openjarvis.tools.file_write import FileWriteTool

    executor = ToolExecutor([FileWriteTool(allowed_dirs=[str(tmp_path)])])
    receipts = []
    for index in range(2):
        result = executor.execute(
            ToolCall(
                id=f"call-{index}",
                name="file_write",
                arguments=json.dumps(
                    {
                        "path": str(tmp_path / f"out{index}.txt"),
                        "content": "hello",
                    }
                ),
            )
        )
        receipts.append(result.verification_receipt)
        assert resolve_tool_result_verification(result).status is (
            VerificationStatus.VERIFIED
        )

    assert receipts[0].receipt_id != receipts[1].receipt_id
    assert receipts[0].invocation_id != receipts[1].invocation_id
