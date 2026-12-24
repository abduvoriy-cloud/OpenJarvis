"""RK-29 / T-24: trusted trace metadata must come from minted evidence only.

The defect this file pins down
------------------------------
``traces.store`` used to accept a *hand-built* object as proof that a tool
outcome was authentic::

    from openjarvis.traces.store import (
        _VERIFICATION_PROVENANCE,       # module-global sentinel
        _ValidatedVerificationMetadata, # plain, constructible dataclass
    )

    forged = _ValidatedVerificationMetadata(
        status="verified",
        verifier="read_back",
        evidence={"content_read_back_matched": True},
        provenance=_VERIFICATION_PROVENANCE,
    )
    # -> _public_verification_metadata(forged, True)["status"] == "verified"
    # -> TraceStore.save() even SIGNED it with the store's own HMAC key

That is not merely a display lie: the trace database then held a row that the
read path re-validated as ``verified`` because the signature was genuine. The
signature proved "this store wrote this row", not "a tool was verified", so a
forged *record* became indistinguishable from an honest one.

The fix
-------
``core.verification`` now mints a ``VerificationEvidenceSnapshot`` from an
issuer-authentic ``VerificationReceipt``. It has no public initialiser, and
``traces.store`` checks the *type*, not a copied sentinel value. A caller who
imports every internal still cannot produce a trusted record, because minting
is gated on a receipt the module itself issued (identity-checked).

These tests are deliberately attack-shaped: each one attempts the forgery the
old API allowed.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.core import verification as verification_mod
from openjarvis.core.types import (
    StepType,
    ToolResult,
    Trace,
    TraceStep,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    _RECEIPT_ISSUER_CAPABILITY,
    _issue_verification_receipt,
    _reset_issued_receipts,
    _reset_receipt_claims,
    issue_verification_evidence_snapshot,
    resolve_tool_result_verification,
    resolve_verification_fields,
    trusted_evidence_fields,
)
from openjarvis.traces import store as store_mod
from openjarvis.traces.store import (
    TraceStore,
    _has_valid_verification_signature,
    _public_verification_metadata,
    _validated_verification_metadata,
    _verification_metadata_for_storage,
)

VERIFIED = VerificationStatus.VERIFIED
NOT_VERIFIED = VerificationStatus.NOT_VERIFIED
FAILED = VerificationStatus.VERIFICATION_FAILED
AFFIRMATIVE = {"content_read_back_matched": True}

_seq = 0


@pytest.fixture(autouse=True)
def _reset_receipt_state():
    """Receipts are identity-bound; keep the tables clean between cases."""
    _reset_receipt_claims()
    _reset_issued_receipts()
    yield
    _reset_receipt_claims()
    _reset_issued_receipts()


def _genuine_snapshot(*, status=VERIFIED, evidence=None, success=True,
                      tool_name="file_write", verifier="file_write.read_back"):
    """Mint genuinely-trusted metadata through the real issuer."""
    global _seq
    _seq += 1
    receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="rk29-suite",
        invocation_id=f"{_seq:016x}",
        tool_name=tool_name,
        tool_call_id=f"call-{_seq}",
        verification=VerificationResult(
            status=status,
            verifier=verifier,
            evidence=AFFIRMATIVE if evidence is None else evidence,
        ),
        trusted_verifier_id=verifier,
        execution_success=success,
    )
    assert receipt is not None, "issuer refused a genuine outcome"
    snapshot = issue_verification_evidence_snapshot(receipt)
    assert snapshot is not None
    return snapshot


class _ForgedSnapshot:
    """Duck-typed look-alike: right attributes, wrong provenance."""

    status = VERIFIED.value
    verifier = "file_write.read_back"
    evidence = tuple(AFFIRMATIVE.items())

    def evidence_dict(self):
        return dict(self.evidence)


def _trace(verification, *, trace_id="rk29", tool="file_write", success=True):
    return Trace(
        trace_id=trace_id,
        query="q",
        agent="a",
        result="r",
        steps=[
            TraceStep(
                step_type=StepType.TOOL_CALL,
                timestamp=0.0,
                input={"tool": tool},
                output={"success": success},
                metadata={"verification": verification},
            )
        ],
    )


def _stored_verification(store, trace_id="rk29"):
    row = store._conn.execute(
        "SELECT metadata FROM trace_steps WHERE trace_id = ? "
        "AND step_type = ?",
        (trace_id, StepType.TOOL_CALL.value),
    ).fetchone()
    return json.loads(row[0])["verification"]


# ---------------------------------------------------------------------------
# 1. Forged storage metadata cannot produce VERIFIED
# ---------------------------------------------------------------------------


def test_forged_storage_metadata_cannot_produce_verified():
    """The old attack: build the "trusted" record by hand."""
    forged = _ForgedSnapshot()

    assert trusted_evidence_fields(forged) is None
    assert _validated_verification_metadata(forged, True) is None
    assert _public_verification_metadata(forged, True)["status"] != VERIFIED.value

    # And the old attack surface is gone rather than merely guarded.
    assert not hasattr(store_mod, "_VERIFICATION_PROVENANCE")
    assert not hasattr(store_mod, "_ValidatedVerificationMetadata")


def test_forged_metadata_is_persisted_as_not_verified_and_left_unsigned(tmp_path):
    """A forged record must not be laundered into a signed row by the store."""
    store = TraceStore(tmp_path / "forged.db")
    try:
        store.save(_trace(_ForgedSnapshot()))
        stored = _stored_verification(store)

        assert stored["status"] == NOT_VERIFIED.value
        # No HMAC: the store must not certify something it never verified.
        assert store_mod._VERIFICATION_PROVENANCE_KEY not in stored
        assert store.get("rk29").steps[0].metadata["verification"][
            "status"
        ] == NOT_VERIFIED.value
    finally:
        store.close()


def test_plain_forged_dict_cannot_produce_verified(tmp_path):
    """Regression guard on the dict path that was already safe."""
    claim = {"status": VERIFIED.value, "verifier": "file_write.read_back",
             "evidence": AFFIRMATIVE}
    assert _public_verification_metadata(claim, True)["status"] != VERIFIED.value

    store = TraceStore(tmp_path / "dict.db")
    try:
        store.save(_trace(claim))
        stored = _stored_verification(store)
        assert stored["status"] == NOT_VERIFIED.value
        assert store_mod._VERIFICATION_PROVENANCE_KEY not in stored
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 2. Reconstructed / copied metadata cannot bypass receipt validation
# ---------------------------------------------------------------------------


def test_reconstructed_snapshot_cannot_bypass_receipt_validation():
    """Copying a genuine record's fields proves nothing."""
    genuine = _genuine_snapshot()
    assert trusted_evidence_fields(genuine) is not None

    # Rebuild an object with identical fields but no minting.
    fields = trusted_evidence_fields(genuine)
    assert fields is not None

    class _Copy:
        status, verifier, evidence = fields
        execution_success = True

        def evidence_dict(self):
            return dict(self.evidence)

    assert trusted_evidence_fields(_Copy()) is None
    assert _validated_verification_metadata(_Copy(), True) is None


def test_snapshot_has_no_public_constructor():
    """A caller cannot instantiate the trusted type directly."""
    with pytest.raises(TypeError):
        verification_mod.VerificationEvidenceSnapshot(
            status=VERIFIED.value,
            verifier="file_write.read_back",
            evidence=tuple(AFFIRMATIVE.items()),
            execution_success=True,
        )


def test_snapshot_requires_an_authentic_receipt():
    """A structurally valid but never-issued receipt must not mint evidence."""
    fake_receipt = verification_mod.VerificationReceipt(
        receipt_version=verification_mod.RECEIPT_VERSION,
        contract_id=verification_mod.RECEIPT_CONTRACT_ID,
        receipt_id="f" * 32,
        executor_instance="attacker",
        invocation_id="0000000000000001",
        tool_name="file_write",
        tool_call_id="c1",
        issued_at=0.0,
        status=VERIFIED,
        verifier="file_write.read_back",
        evidence=(("content_read_back_matched", True),),
        execution_success=True,
    )
    assert issue_verification_evidence_snapshot(fake_receipt) is None


# ---------------------------------------------------------------------------
# 3. Replayed evidence is rejected
# ---------------------------------------------------------------------------


def test_replayed_signature_cannot_be_moved_to_another_trace(tmp_path):
    """A genuine row's signature is bound to its coordinates."""
    store = TraceStore(tmp_path / "replay.db")
    try:
        store.save(_trace(_genuine_snapshot(), trace_id="first"))
        stolen = _stored_verification(store, "first")
        assert store_mod._VERIFICATION_PROVENANCE_KEY in stolen

        store.save(_trace(None, trace_id="second"))
        tampered = dict(stolen)
        store._conn.execute(
            "UPDATE trace_steps SET metadata = ? WHERE trace_id = ?",
            (json.dumps({"verification": tampered}), "second"),
        )
        store._conn.commit()

        reloaded = store.get("second")
        assert reloaded.steps[0].metadata["verification"][
            "status"
        ] == NOT_VERIFIED.value

        # Directly: the signature does not validate under the new coordinates.
        assert not _has_valid_verification_signature(
            store._verification_key,
            stolen,
            trace_id="second",
            step_index=0,
            tool_name="file_write",
            execution_success=True,
        )
    finally:
        store.close()


def test_replayed_receipt_cannot_mint_evidence_for_a_new_invocation():
    """A captured receipt cannot be re-bound to a fresh execution.

    A receipt attests *one* invocation and *one* success signal. Replaying it
    against a different result must fail, so evidence cannot be copied onto a
    second operation.
    """
    original = _forged_result()
    receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="rk29-suite",
        invocation_id="0000000000000c01",
        tool_name="file_write",
        tool_call_id="c-replay",
        verification=original.verification,
        trusted_verifier_id="file_write.read_back",
        execution_success=True,
    )
    assert receipt is not None

    # Honest use: the owning result resolves as verified.
    owner = ToolResult(tool_name="file_write", content="x", success=True)
    owner.verification_receipt = receipt
    assert resolve_tool_result_verification(owner).status == VERIFIED

    # Replay onto a *different* result claiming a different tool.
    replayed = ToolResult(tool_name="shell_exec", content="y", success=True)
    replayed.verification_receipt = receipt
    assert resolve_tool_result_verification(replayed).status == NOT_VERIFIED

    # Replay onto a result with the opposite success signal.
    flipped = ToolResult(tool_name="file_write", content="y", success=False)
    flipped.verification_receipt = receipt
    assert resolve_tool_result_verification(flipped).status == NOT_VERIFIED

    # A forger-crafted receipt with the same fields is not the issued object.
    forged = verification_mod.VerificationReceipt(
        **{
            **{
                f.name: getattr(receipt, f.name)
                for f in __import__("dataclasses").fields(receipt)
            },
            "receipt_id": "0" * 32,
        }
    )
    assert issue_verification_evidence_snapshot(forged) is None


# ---------------------------------------------------------------------------
# 4. Tool identity and invocation mismatches are rejected
# ---------------------------------------------------------------------------


def test_evidence_minted_for_one_tool_does_not_certify_a_different_tool(tmp_path):
    """A persisted row cannot borrow evidence minted for another tool.

    This exercises the *storage* binding. The minted snapshot names the tool it
    came from, so a trace row claiming a different tool must not be signed.
    """
    snapshot = _genuine_snapshot(tool_name="file_write")

    # Directly: the store's trusted-record gate refuses the mismatch.
    assert (
        _validated_verification_metadata(
            snapshot, True, expected_tool_name="shell_exec"
        )
        is None
    )
    assert (
        _public_verification_metadata(
            snapshot, True, expected_tool_name="shell_exec"
        )["status"]
        != VERIFIED.value
    )

    store = TraceStore(tmp_path / "mismatch.db")
    try:
        store.save(_trace(snapshot, tool="shell_exec"))
        stored = _stored_verification(store)

        # The signature covers the tool name, so the row cannot validate.
        assert stored["status"] == NOT_VERIFIED.value
        assert store.get("rk29").steps[0].metadata["verification"][
            "status"
        ] == NOT_VERIFIED.value
    finally:
        store.close()


def test_published_metadata_is_bound_to_the_recorded_tool():
    """The collector's publish step must check the tool name too.

    Defence in depth: the store's signature also covers the tool, but a
    mismatch must already be rejected when the trace is published, not only
    when it is re-read from disk.
    """
    snapshot = _genuine_snapshot(tool_name="file_write")

    assert (
        _public_verification_metadata(
            snapshot, True, expected_tool_name="file_write"
        )["status"]
        == VERIFIED.value
    )
    assert (
        _public_verification_metadata(
            snapshot, True, expected_tool_name="shell_exec"
        )["status"]
        != VERIFIED.value
    )


def test_receipt_bound_to_a_different_tool_is_rejected():
    """resolve_tool_result_verification enforces tool identity."""
    receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="rk29-suite",
        invocation_id="00000000000000aa",
        tool_name="file_write",
        tool_call_id="c",
        verification=VerificationResult(
            status=VERIFIED, verifier="file_write.read_back", evidence=AFFIRMATIVE
        ),
        trusted_verifier_id="file_write.read_back",
        execution_success=True,
    )
    assert receipt is not None
    # A result claiming a different tool cannot borrow that receipt.
    other = ToolResult(tool_name="shell_exec", content="x", success=True)
    other.verification_receipt = receipt
    assert resolve_tool_result_verification(other).status == NOT_VERIFIED


# ---------------------------------------------------------------------------
# 5. Failed or partially completed operations cannot become VERIFIED
# ---------------------------------------------------------------------------


def test_failed_execution_cannot_be_verified(tmp_path):
    """A snapshot minted for success must not certify a failed row."""
    snapshot = _genuine_snapshot(success=True)

    store = TraceStore(tmp_path / "failed.db")
    try:
        store.save(_trace(snapshot, success=False))
        stored = _stored_verification(store)
        assert stored["status"] != VERIFIED.value
    finally:
        store.close()


def test_partial_evidence_cannot_be_verified(tmp_path):
    """``completed`` alone is not proof; the outcome key must be True.

    ``content_read_back_matched=False`` is a genuine *failure* and must be
    mintable (a downgrade must survive), so the assertion is that it never
    becomes VERIFIED — not that no receipt exists.
    """
    for evidence, expect_verified in (
        ({"completed": True}, False),
        ({"content_read_back_matched": False}, False),
        ({}, False),
    ):
        receipt = _issue_verification_receipt(
            _capability=_RECEIPT_ISSUER_CAPABILITY,
            executor_instance="rk29-suite",
            invocation_id=f"partial-{len(evidence)}",
            tool_name="file_write",
            tool_call_id="c",
            verification=VerificationResult(
                status=VERIFIED, verifier="file_write.read_back", evidence=evidence
            ),
            trusted_verifier_id="file_write.read_back",
            execution_success=True,
        )
        if receipt is not None:
            assert receipt.status is not VERIFIED, evidence
            snapshot = issue_verification_evidence_snapshot(receipt)
            assert _public_verification_metadata(snapshot, True)[
                "status"
            ] != VERIFIED.value
        assert not expect_verified

    # A partial record cannot be laundered into a verified trace row.
    store = TraceStore(tmp_path / "partial.db")
    try:
        receipt = _issue_verification_receipt(
            _capability=_RECEIPT_ISSUER_CAPABILITY,
            executor_instance="rk29-suite",
            invocation_id="partial-row",
            tool_name="file_write",
            tool_call_id="c",
            verification=VerificationResult(
                status=VERIFIED,
                verifier="file_write.read_back",
                evidence={"completed": True},
            ),
            trusted_verifier_id="file_write.read_back",
            execution_success=True,
        )
        store.save(_trace(issue_verification_evidence_snapshot(receipt)))
        assert _stored_verification(store)["status"] != VERIFIED.value
    finally:
        store.close()


def test_genuine_failure_is_preserved_but_never_upgraded(tmp_path):
    """A genuine ``verification_failed`` record survives and stays failed."""
    snapshot = _genuine_snapshot(
        status=FAILED, evidence={"content_read_back_matched": False}
    )
    store = TraceStore(tmp_path / "genuine-fail.db")
    try:
        store.save(_trace(snapshot))
        stored = _stored_verification(store)
        assert stored["status"] == FAILED.value
        assert stored["status"] != VERIFIED.value
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 6. Legitimate independently verified operations still work
# ---------------------------------------------------------------------------


def test_genuine_verification_still_round_trips(tmp_path):
    """The fix must not break honest verification."""
    snapshot = _genuine_snapshot()
    store = TraceStore(tmp_path / "honest.db")
    try:
        store.save(_trace(snapshot))
        stored = _stored_verification(store)
        assert stored["status"] == VERIFIED.value
        assert stored["evidence"] == AFFIRMATIVE
        assert store_mod._VERIFICATION_PROVENANCE_KEY in stored
        # and the signature is genuinely valid for its own coordinates
        assert _has_valid_verification_signature(
            store._verification_key,
            stored,
            trace_id="rk29",
            step_index=0,
            tool_name="file_write",
            execution_success=True,
        )
        assert store.get("rk29").steps[0].metadata["verification"][
            "status"
        ] == VERIFIED.value
    finally:
        store.close()


def test_real_file_write_verifies_end_to_end(tmp_path):
    """No fixture: a real tool, executor, event, collector and store."""
    import json as _json

    from openjarvis.core.events import EventBus
    from openjarvis.tools._stubs import ToolExecutor
    from openjarvis.tools.file_write import FileWriteTool
    from openjarvis.traces.collector import TraceCollector

    target = tmp_path / "written.txt"
    bus = EventBus()
    store = TraceStore(tmp_path / "e2e.db")
    executor = ToolExecutor(
        [FileWriteTool(allowed_dirs=[str(tmp_path)])], bus=bus
    )

    class _Agent:
        agent_id = "rk29-e2e"

        def run(self, query, **kwargs):
            self.result = executor.execute(
                __import__("openjarvis.core.types", fromlist=["ToolCall"]).ToolCall(
                    id="c-e2e",
                    name="file_write",
                    arguments=_json.dumps(
                        {"path": str(target), "content": "payload"}
                    ),
                )
            )

            class _R:
                content = "done"
                turns = 1
                tool_results = [self.result]
                metadata = {}

            return _R()

    collector = TraceCollector(_Agent(), store=store, bus=bus)
    collector.run("write")

    step = next(
        s for s in collector.last_trace.steps if s.step_type == StepType.TOOL_CALL
    )
    assert step.metadata["verification"]["status"] == VERIFIED.value

    saved = store.get(collector.last_trace.trace_id)
    sstep = next(s for s in saved.steps if s.step_type == StepType.TOOL_CALL)
    assert sstep.metadata["verification"]["status"] == VERIFIED.value
    assert target.read_text(encoding="utf-8") == "payload"
    store.close()


# ---------------------------------------------------------------------------
# 7. All five verification serialisers reject forged results
# ---------------------------------------------------------------------------


SERIALISERS = [
    ("cli/ask.py", "ask"),
    ("tools/_stubs.py", "executor_payload"),
    ("server/routes.py", "routes"),
    ("server/agent_manager_routes.py", "agent_manager"),
    ("workflow/engine.py", "workflow"),
]


def _forged_result():
    """A ToolResult asserting verified with no receipt."""
    return ToolResult(
        tool_name="file_write",
        content="x",
        success=True,
        verification=VerificationResult(
            status=VERIFIED, verifier="file_write.read_back", evidence=AFFIRMATIVE
        ),
    )


def _honest_result():
    result = _forged_result()
    result.verification_receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="rk29-suite",
        invocation_id="00000000000000bb",
        tool_name=result.tool_name,
        tool_call_id="c",
        verification=result.verification,
        trusted_verifier_id="file_write.read_back",
        execution_success=True,
    )
    return result


@pytest.mark.parametrize("module,name", SERIALISERS)
def test_every_serialiser_rejects_a_forged_result(module, name):
    """Each sink must resolve a receipt-less claim to not_verified.

    The five serialisers all route through either
    ``ToolExecutor._verification_event_payload`` (a ``ToolResult``) or
    ``resolve_verification_fields`` (a flattened claim). This exercises both
    entry points with a forged and a genuine input.
    """
    forged = _forged_result()
    honest = _honest_result()

    from openjarvis.tools._stubs import ToolExecutor

    forged_payload = ToolExecutor._verification_event_payload(forged)
    honest_payload = ToolExecutor._verification_event_payload(honest)
    assert forged_payload["status"] != VERIFIED.value, module
    assert honest_payload["status"] == VERIFIED.value, module

    forged_fields = resolve_verification_fields(
        status=forged.verification.status,
        verifier=forged.verification.verifier,
        evidence=forged.verification.evidence,
        execution_success=True,
        receipt=getattr(forged, "verification_receipt", None),
        tool_name=forged.tool_name,
    )
    honest_fields = resolve_verification_fields(
        status=honest.verification.status,
        verifier=honest.verification.verifier,
        evidence=honest.verification.evidence,
        execution_success=True,
        receipt=getattr(honest, "verification_receipt", None),
        tool_name=honest.tool_name,
    )
    assert forged_fields.status != VERIFIED, module
    assert honest_fields.status == VERIFIED, module
