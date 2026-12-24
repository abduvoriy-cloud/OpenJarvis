"""P-01…P-10: the named persistence suite for trace verification metadata.

Before this suite the guarantees below were only covered *incidentally* by
``tests/traces``. The gate asks for them by name, because each one is a promise
the product makes about what survives on disk:

* a save/get round-trip preserves a genuine outcome and its evidence;
* a plaintext or hand-edited provenance marker is not trusted;
* the sidecar key is owner-only and stable across reopen;
* a signature is bound to (trace, step, tool, success) so it cannot be moved;
* the receipt itself never reaches disk (Phase 1a persists no receipts);
* legacy payload rows are scrubbed without losing the record;
* a failed verification is persisted as failed, not silently upgraded;
* an unreadable key fails closed rather than minting a new one.

Every test drives the shipped ``TraceStore``; nothing is asserted about an
internal helper in isolation unless that helper is a documented contract.
"""

from __future__ import annotations

import json
import os
import stat

import pytest

from openjarvis.core.types import (
    StepType,
    ToolResult,
    Trace,
    TraceStep,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.traces.store import (
    _VERIFICATION_PROVENANCE_KEY,
    TraceStore,
    _has_valid_verification_signature,
    _validated_verification_metadata,
    _verification_signature,
)

VERIFIED = VerificationStatus.VERIFIED
NOT_VERIFIED = VerificationStatus.NOT_VERIFIED
FAILED = VerificationStatus.VERIFICATION_FAILED

AFFIRMATIVE = {"content_read_back_matched": True}


def _trace(
    *,
    trace_id="persist-trace",
    tool="file_write",
    success=True,
    verification=None,
    metadata=None,
    query="q",
):
    step_metadata = {} if metadata is None else dict(metadata)
    if verification is not None:
        step_metadata["verification"] = verification
    return Trace(
        trace_id=trace_id,
        query=query,
        agent="orchestrator",
        result="r",
        steps=[
            TraceStep(
                step_type=StepType.TOOL_CALL,
                timestamp=0.0,
                input={"tool": tool},
                output={"success": success},
                metadata=step_metadata,
            )
        ],
    )


def _valid(claim=None, success=True, verifier="file_write.read_back"):
    """Mint a genuine trusted outcome through the real receipt issuer.

    Only an issuer-minted receipt may become trusted trace metadata (RK-29 /
    T-24). Building this fixture from a dict would exercise the very forgeable
    path the product now rejects, so it would no longer describe a genuine
    outcome at all.
    """
    from openjarvis.core.verification import (
        _RECEIPT_ISSUER_CAPABILITY,
        _issue_verification_receipt,
        issue_verification_evidence_snapshot,
    )

    outcome = (
        claim
        if claim is not None
        else {
            "status": VERIFIED.value,
            "verifier": verifier,
            "evidence": AFFIRMATIVE,
        }
    )
    receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="persistence-suite",
        invocation_id="00000000000000ff",
        tool_name="file_write",
        tool_call_id="c-persist",
        verification=outcome,
        trusted_verifier_id=verifier,
        execution_success=success,
    )
    snapshot = issue_verification_evidence_snapshot(receipt)
    assert snapshot is not None, "fixture failed to mint a genuine outcome"
    return snapshot


@pytest.fixture()
def store(tmp_path):
    s = TraceStore(tmp_path / "traces.db")
    yield s
    s.close()


def _tool_step(trace):
    return next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)


# -- P-01 -------------------------------------------------------------------


def test_p01_genuine_outcome_round_trips(store):
    """A validated outcome survives save/get with its evidence intact."""
    store.save(_trace(verification=_valid()))
    reloaded = store.get("persist-trace")
    assert reloaded is not None
    recorded = _tool_step(reloaded).metadata["verification"]
    assert recorded["status"] == VERIFIED.value
    assert recorded["evidence"] == AFFIRMATIVE


# -- P-02 -------------------------------------------------------------------


def test_p02_plaintext_provenance_is_not_trusted(store):
    """A hand-written ``_trace_provenance`` string cannot forge trust."""
    forged = {
        "status": VERIFIED.value,
        "evidence": AFFIRMATIVE,
        _VERIFICATION_PROVENANCE_KEY: "0" * 64,
    }
    store.save(_trace(verification=forged))
    reloaded = store.get("persist-trace")
    recorded = _tool_step(reloaded).metadata["verification"]
    assert recorded["status"] != VERIFIED.value


# -- P-03 -------------------------------------------------------------------


def test_p03_signature_is_rejected_when_tampered_in_the_database(store, tmp_path):
    """Editing the row after signing must invalidate the signature."""
    store.save(_trace(verification=_valid()))
    store._conn.execute(
        "UPDATE trace_steps SET metadata = ? WHERE trace_id = ?",
        (
            json.dumps(
                {
                    "verification": {
                        "status": VERIFIED.value,
                        "verifier": "file_write.read_back",
                        "evidence": AFFIRMATIVE,
                        _VERIFICATION_PROVENANCE_KEY: "f" * 64,
                    }
                }
            ),
            "persist-trace",
        ),
    )
    store._conn.commit()
    reloaded = store.get("persist-trace")
    assert _tool_step(reloaded).metadata["verification"]["status"] != VERIFIED.value


# -- P-04 -------------------------------------------------------------------


def test_p04_signature_is_bound_to_trace_step_tool_and_success(store):
    """The signature covers its coordinates, so it cannot be moved to a row."""
    key = store._verification_key
    signature = _verification_signature(
        key,
        trace_id="a",
        step_index=0,
        tool_name="file_write",
        execution_success=True,
        verification={"status": VERIFIED.value, "evidence": AFFIRMATIVE},
    )
    claim = {
        "status": VERIFIED.value,
        "evidence": AFFIRMATIVE,
        _VERIFICATION_PROVENANCE_KEY: signature,
    }
    assert _has_valid_verification_signature(
        key, claim, trace_id="a", step_index=0, tool_name="file_write",
        execution_success=True,
    )
    for changed in (
        dict(trace_id="b"),
        dict(step_index=1),
        dict(tool_name="file_read"),
        dict(execution_success=False),
    ):
        kwargs = dict(
            trace_id="a", step_index=0, tool_name="file_write",
            execution_success=True,
        )
        kwargs.update(changed)
        assert not _has_valid_verification_signature(key, claim, **kwargs), changed


# -- P-05 -------------------------------------------------------------------


def test_p05_receipt_never_reaches_disk(store, tmp_path):
    """Phase 1a persists no receipts: the proof must not appear in the row."""
    from openjarvis.core.verification import (
        _RECEIPT_ISSUER_CAPABILITY,
        _issue_verification_receipt,
    )

    result = ToolResult(
        tool_name="file_write",
        content="x",
        success=True,
        verification=VerificationResult(
            status=VERIFIED, verifier="file_write.read_back", evidence=AFFIRMATIVE
        ),
    )
    result.verification_receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="p05",
        invocation_id="0000000000000001",
        tool_name="file_write",
        tool_call_id="c1",
        verification=result.verification,
        trusted_verifier_id="file_write.read_back",
        execution_success=True,
    )
    step = TraceStep(
        step_type=StepType.TOOL_CALL,
        timestamp=0.0,
        input={"tool": "file_write"},
        output={"success": True},
        metadata={"verification": _valid()},
    )
    trace = Trace(trace_id="p05", query="q", agent="a", result="r", steps=[step])
    store.save(trace)

    raw = store._conn.execute(
        "SELECT metadata FROM trace_steps WHERE trace_id = ?", ("p05",)
    ).fetchone()[0]
    assert result.verification_receipt.receipt_id not in raw
    assert "verification_receipt" not in raw
    # And the sidecar secret is nowhere in the database file either.
    db_bytes = (tmp_path / "traces.db").read_bytes()
    assert store._verification_key.hex().encode() not in db_bytes


# -- P-06 -------------------------------------------------------------------


def test_p06_sidecar_key_is_owner_only_on_this_host(tmp_path):
    """The key file carries a restrictive ACL, not just POSIX mode bits."""
    path = tmp_path / "traces.db"
    store = TraceStore(path)
    store.close()
    key_path = path.with_name(path.name + ".verification-key")
    assert key_path.is_file()

    if os.name == "nt":
        from openjarvis.security.file_utils import (
            acl_principal_sids,
            current_user_sid,
        )

        sids = acl_principal_sids(key_path)
        owner = current_user_sid()
        assert sids, "expected an explicit DACL on the key file"
        assert owner in sids
        assert all(sid == owner for sid in sids), (
            f"key file grants access to non-owners: {sorted(sids - {owner})}"
        )
    else:
        mode = stat.S_IMODE(key_path.stat().st_mode)
        assert mode & 0o077 == 0, f"key file is group/world accessible: {mode:o}"


# -- P-07 -------------------------------------------------------------------


def test_p07_key_is_stable_across_reopen(tmp_path):
    """Reopening must reuse the key, or every old signature would break."""
    path = tmp_path / "traces.db"
    first = TraceStore(path)
    key = first._verification_key
    first.save(_trace(verification=_valid()))
    first.close()

    second = TraceStore(path)
    try:
        assert second._verification_key == key
        reloaded = second.get("persist-trace")
        assert _tool_step(reloaded).metadata["verification"]["status"] == VERIFIED.value
    finally:
        second.close()


# -- P-08 -------------------------------------------------------------------


def test_p08_failed_verification_is_persisted_as_failed(store):
    """A genuine failure must not be silently upgraded or dropped."""
    failed = _valid(
        {
            "status": FAILED.value,
            "verifier": "file_write.read_back",
            "evidence": {"content_read_back_matched": False},
        },
        success=True,
    )
    store.save(_trace(verification=failed))
    recorded = _tool_step(store.get("persist-trace")).metadata["verification"]
    assert recorded["status"] == FAILED.value
    assert recorded["status"] != VERIFIED.value


# -- P-09 -------------------------------------------------------------------


def test_p09_unreadable_key_fails_closed(tmp_path):
    """A corrupt key must raise, never be replaced by a fresh one."""
    path = tmp_path / "traces.db"
    store = TraceStore(path)
    store.close()
    key_path = path.with_name(path.name + ".verification-key")
    key_path.write_text("not-hex", encoding="ascii")

    with pytest.raises(ValueError):
        TraceStore(path)
    # The bad key must still be there: replacing it would invalidate history.
    assert key_path.read_text(encoding="ascii") == "not-hex"


# -- P-10 -------------------------------------------------------------------


def test_p10_legacy_tool_payloads_are_scrubbed_but_record_kept(tmp_path):
    """A pre-fix row keeps its trace but loses the raw tool payload."""
    path = tmp_path / "legacy.db"
    store = TraceStore(path)
    store.save(_trace(trace_id="legacy", query="leaky"))
    store._conn.execute(
        "UPDATE trace_steps SET input = ? WHERE trace_id = ?",
        (
            json.dumps({"tool": "file_write", "arguments": {"secret": "s3cr3t"}}),
            "legacy",
        ),
    )
    store._conn.commit()
    store.close()

    # Reopening runs the sanitiser, which must scrub without deleting the record.
    reopened = TraceStore(path)
    try:
        reloaded = reopened.get("legacy")
        assert reloaded is not None, "the trace record must be retained"
        raw_input = reopened._conn.execute(
            "SELECT input FROM trace_steps WHERE trace_id = ?", ("legacy",)
        ).fetchone()[0]
        assert "s3cr3t" not in raw_input
    finally:
        reopened.close()
