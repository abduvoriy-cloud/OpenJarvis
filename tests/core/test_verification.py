from __future__ import annotations

import pytest

from openjarvis.core.types import VerificationResult, VerificationStatus
from openjarvis.core.verification import normalize_verification_result


@pytest.mark.parametrize(
    "verification",
    [
        VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="file_write.read_back",
            evidence={"content_read_back_matched": True},
        ),
        {
            "status": "verified",
            "verifier": "file_write.read_back",
            "evidence": {"content_read_back_matched": True},
        },
    ],
)
def test_normalizes_affirmative_readback_evidence(verification):
    normalized = normalize_verification_result(
        verification,
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.VERIFIED
    assert normalized.verifier == "file_write.read_back"
    assert normalized.evidence == {"content_read_back_matched": True}


@pytest.mark.parametrize(
    "evidence",
    [
        {},
        {"completed": True},
    ],
)
def test_empty_or_non_outcome_evidence_cannot_be_verified(evidence):
    normalized = normalize_verification_result(
        {
            "status": "verified",
            "verifier": "test_verifier",
            "evidence": evidence,
        },
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.NOT_VERIFIED
    assert normalized.verifier == ""
    assert normalized.evidence == {}


def test_completed_false_alone_is_not_verified():
    normalized = normalize_verification_result(
        {
            "status": "verified",
            "verifier": "test_verifier",
            "evidence": {"completed": False},
        },
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.NOT_VERIFIED
    assert normalized.verifier == ""
    assert normalized.evidence == {}


def test_explicit_negative_evidence_becomes_verification_failed():
    normalized = normalize_verification_result(
        {
            "status": "verified",
            "verifier": "file_write.read_back",
            "evidence": {"content_read_back_matched": False},
        },
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.VERIFICATION_FAILED
    assert normalized.evidence == {"content_read_back_matched": False}


@pytest.mark.parametrize(
    "evidence",
    [
        {"unapproved": True},
        {"content_read_back_matched": 1},
        {"content_read_back_matched": "true"},
    ],
)
def test_unallowlisted_or_wrong_typed_evidence_fails_closed(evidence):
    normalized = normalize_verification_result(
        {
            "status": "verified",
            "verifier": "test_verifier",
            "evidence": evidence,
        },
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.NOT_VERIFIED
    assert normalized.evidence == {}


def test_empty_verifier_fails_closed():
    normalized = normalize_verification_result(
        {
            "status": "verified",
            "verifier": "  ",
            "evidence": {"content_read_back_matched": True},
        },
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.NOT_VERIFIED


def test_affirmative_evidence_survives_unlisted_diagnostics():
    """Extra verifier diagnostics must not erase a genuine outcome.

    Regression: the allowlist rejected the entire evidence map when a verifier
    attached any additional key, so a real read-back match was reported as
    "not verified" simply because the tool also recorded a path or a count.
    """
    normalized = normalize_verification_result(
        {
            "status": "verified",
            "verifier": "file_write.read_back",
            "evidence": {
                "completed": True,
                "content_read_back_matched": True,
                "secret_count": 98765,
                "path_is_safe": True,
            },
        },
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.VERIFIED
    assert normalized.verifier == "file_write.read_back"
    # Only the declared, boolean-valued keys are retained for output.
    assert normalized.evidence == {
        "completed": True,
        "content_read_back_matched": True,
    }


def test_unlisted_diagnostics_alone_still_fail_closed():
    """Dropping diagnostics must not turn an unsupported claim into a pass."""
    normalized = normalize_verification_result(
        {
            "status": "verified",
            "verifier": "file_write.read_back",
            "evidence": {"flagged_safe": True},
        },
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.NOT_VERIFIED
    assert normalized.evidence == {}


@pytest.mark.parametrize("execution_success", [False, 1, "yes", None])
def test_verified_requires_exact_boolean_execution_success(execution_success):
    normalized = normalize_verification_result(
        {
            "status": "verified",
            "verifier": "file_write.read_back",
            "evidence": {"content_read_back_matched": True},
        },
        execution_success=execution_success,
    )

    assert normalized.status is VerificationStatus.NOT_VERIFIED


def test_preserves_valid_verification_failed_claim():
    normalized = normalize_verification_result(
        VerificationResult(
            status=VerificationStatus.VERIFICATION_FAILED,
            verifier="file_write.read_back",
            evidence={"content_read_back_matched": False},
        ),
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.VERIFICATION_FAILED
    assert normalized.verifier == "file_write.read_back"
    assert normalized.evidence == {"content_read_back_matched": False}


def test_never_upgrades_not_verified():
    normalized = normalize_verification_result(
        {
            "status": "not_verified",
            "verifier": "file_write.read_back",
            "evidence": {"content_read_back_matched": True},
        },
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.NOT_VERIFIED
    assert normalized.verifier == ""
    assert normalized.evidence == {}


@pytest.mark.parametrize(
    "value",
    [
        None,
        "verified",
        [],
        {"status": "unknown", "verifier": "test", "evidence": {}},
        {"status": "verified", "verifier": "test", "evidence": []},
    ],
)
def test_malformed_input_fails_closed(value):
    normalized = normalize_verification_result(value, execution_success=True)

    assert normalized.status is VerificationStatus.NOT_VERIFIED
    assert normalized.verifier == ""
    assert normalized.evidence == {}


def test_normalization_does_not_mutate_or_retain_input_evidence():
    evidence = {"content_read_back_matched": True}
    value = {
        "status": "verified",
        "verifier": "file_write.read_back",
        "evidence": evidence,
    }

    normalized = normalize_verification_result(value, execution_success=True)
    normalized.evidence["content_read_back_matched"] = False

    assert evidence == {"content_read_back_matched": True}
    assert value["status"] == "verified"


def test_normalization_copies_verification_result_evidence():
    evidence = {"content_read_back_matched": True}
    value = VerificationResult(
        status=VerificationStatus.VERIFIED,
        verifier="file_write.read_back",
        evidence=evidence,
    )

    normalized = normalize_verification_result(value, execution_success=True)
    normalized.evidence["content_read_back_matched"] = False

    assert value.evidence == {"content_read_back_matched": True}


def test_raising_verification_result_property_fails_closed():
    class RaisingStatusVerificationResult(VerificationResult):
        @property
        def status(self):
            raise RuntimeError("malformed status")

        def __init__(self):
            VerificationResult.status.__set__(self, VerificationStatus.VERIFIED)
            VerificationResult.verifier.__set__(self, "file_write.read_back")
            VerificationResult.evidence.__set__(
                self,
                {"content_read_back_matched": True},
            )

    normalized = normalize_verification_result(
        RaisingStatusVerificationResult(),
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.NOT_VERIFIED
    assert normalized.evidence == {}


def test_malformed_verification_result_status_fails_closed():
    normalized = normalize_verification_result(
        VerificationResult(
            status="verified",
            verifier="file_write.read_back",
            evidence={"content_read_back_matched": True},
        ),
        execution_success=True,
    )

    assert normalized.status is VerificationStatus.NOT_VERIFIED
