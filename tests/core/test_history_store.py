"""Phase 4: durable execution history.

The receipt ledger answers "what happened in this process".  These tests are
about the second question: after the process exits, can the same evidence be
read back, filtered, bounded, and recognised as corrupt when it is?

Nothing here converts a receipt into a memory fact; that boundary is asserted
explicitly rather than assumed.
"""

from __future__ import annotations

import json
import sqlite3
import time

import pytest

from openjarvis.core.execution import (
    EXECUTION_BLOCKED,
    EXECUTION_FAILED,
    EXECUTION_SUCCEEDED,
    LEDGER,
    VERIFICATION_NOT_VERIFIED,
    VERIFICATION_VERIFIED,
    OperationReceipt,
    SourceProvenance,
    blocked_receipt,
    build_operation_receipt,
    operation_context,
    record_operation,
    record_receipt,
)
from openjarvis.core.history import (
    HistoryStore,
    attach_history_store,
    current_history_store,
    detach_history_store,
    persist_receipt,
)
from openjarvis.core.types import (
    ToolCall,
    ToolResult,
    VerificationResult,
    VerificationStatus,
)


@pytest.fixture(autouse=True)
def _clean_ledger_and_store():
    LEDGER.clear()
    detach_history_store()
    yield
    detach_history_store()
    LEDGER.clear()


def _receipt(
    *,
    operation_id: str = "op-1",
    task_id: str = "task-1",
    project: str = "alpha",
    execution: str = EXECUTION_SUCCEEDED,
    verification: str = VERIFICATION_NOT_VERIFIED,
    receipt_id: str = "",
    timestamp: float | None = None,
    error: str = "",
    retry_history: tuple[dict[str, str], ...] = (),
) -> OperationReceipt:
    return OperationReceipt(
        contract_id="openjarvis.execution.v1",
        operation_id=operation_id,
        parent_task_id=task_id,
        project=project,
        operation_type="computation",
        requested_action="calculator 19*23",
        execution_status=execution,
        verification_status=verification,
        verification_receipt_id=receipt_id,
        timestamp=time.time() if timestamp is None else timestamp,
        responsible="tool:calculator",
        tool_call_id="call-1",
        input_refs=("19*23",),
        output_refs=("437",),
        evidence=(("recomputed_value_matched", True),),
        error=error,
        retry_history=retry_history,
        source_provenance=(
            SourceProvenance(
                url="https://example.test/a",
                status="retrieved",
                retrieved_at=1700000000.0,
                content_sha256="a" * 64,
            ),
        ),
    )


def test_history_survives_a_restart_and_keeps_the_evidence(tmp_path):
    db = tmp_path / "history.db"
    with HistoryStore(db) as store:
        assert store.record(
            _receipt(
                verification=VERIFICATION_VERIFIED,
                receipt_id="vr-42",
                retry_history=({"attempt": "1", "status": "tool_failed"},),
            )
        )

    # A new process would open the same file; a new instance is that process
    # as far as the store is concerned.
    with HistoryStore(db) as reopened:
        receipts = reopened.for_task("task-1")
        assert len(receipts) == 1
        restored = receipts[0]
        assert restored.operation_id == "op-1"
        assert restored.parent_task_id == "task-1"
        assert restored.project == "alpha"
        assert restored.verification_status == VERIFICATION_VERIFIED
        assert restored.verification_receipt_id == "vr-42"
        assert dict(restored.evidence) == {"recomputed_value_matched": True}
        assert restored.retry_history[0]["status"] == "tool_failed"
        assert restored.source_provenance[0].url == "https://example.test/a"
        assert restored.source_provenance[0].content_sha256 == "a" * 64
        assert restored.verified is True


def test_query_filters_by_project_without_leaking_across_scopes(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    try:
        store.record(_receipt(operation_id="a-1", project="alpha"))
        store.record(_receipt(operation_id="b-1", project="beta"))
        assert [r.operation_id for r in store.for_project("alpha")] == ["a-1"]
        assert [r.operation_id for r in store.for_project("beta")] == ["b-1"]
        assert store.for_project("gamma") == []
        assert store.count() == 2
    finally:
        store.close()


def test_failed_and_blocked_operations_are_queryable(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    try:
        store.record(_receipt(operation_id="ok-1"))
        store.record(
            _receipt(
                operation_id="bad-1",
                execution=EXECUTION_FAILED,
                error="division by zero",
            )
        )
        store.record(
            blocked_receipt(
                step_index=2,
                reason="dependency did not succeed",
                project="alpha",
                task_id="task-1",
            )
        )
        assert [r.operation_id for r in store.failed()] == ["bad-1"]
        blocked = store.blocked()
        assert len(blocked) == 1
        assert blocked[0].execution_status == EXECUTION_BLOCKED
        assert blocked[0].requested_action == "step 2"
        assert store.stats()["failed"] == 1
        assert store.stats()["blocked"] == 1
    finally:
        store.close()


def test_date_range_query_uses_recorded_time(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    try:
        store.record(_receipt(operation_id="old", timestamp=1_000.0))
        store.record(_receipt(operation_id="new", timestamp=2_000.0))
        assert [r.operation_id for r in store.between(1_500.0, 2_500.0)] == ["new"]
        assert [r.operation_id for r in store.between(0.0, 0.0, limit=10)] == []
    finally:
        store.close()


def test_an_undecodable_row_is_skipped_counted_and_removable(tmp_path):
    db = tmp_path / "history.db"
    store = HistoryStore(db)
    try:
        store.record(_receipt(operation_id="good-1"))
        # Simulate an interrupted/foreign writer: the file is structurally
        # valid, but this row's payload is not a receipt.  A reader must not
        # raise and must not treat the row as a receipt.
        with sqlite3.connect(db, timeout=10.0) as raw:
            raw.execute(
                """
                INSERT INTO operation_receipts
                    (operation_id, parent_task_id, execution_status,
                     verification_status, timestamp, recorded_at, payload)
                VALUES ('torn', 'task-1', 'succeeded', 'not_verified', ?, ?, ?)
                """,
                (time.time(), time.time(), '{"operation_id": "torn"'),
            )
        assert [r.operation_id for r in store.for_task("task-1")] == ["good-1"]
        assert store.count() == 2
        report = store.integrity_report()
        assert report["corrupt"] == 1
        assert report["sqlite_integrity"] == "ok"
        assert store.purge_corrupt() == 1
        assert store.integrity_report()["corrupt"] == 0
    finally:
        store.close()


def test_retention_removes_by_age_then_by_cap(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    try:
        now = 10_000_000.0
        store.record(_receipt(operation_id="ancient", timestamp=now - 40 * 86400))
        store.record(_receipt(operation_id="recent-1", timestamp=now - 60))
        store.record(_receipt(operation_id="recent-2", timestamp=now - 30))
        result = store.prune(keep_days=30, now=now)
        assert result["deleted_by_age"] == 1
        assert result["remaining"] == 2
        result = store.prune(max_records=1, now=now)
        assert result["deleted_by_cap"] == 1
        assert [r.operation_id for r in store.recent()] == ["recent-2"]
    finally:
        store.close()


def test_re_recording_the_same_operation_is_idempotent(tmp_path):
    store = HistoryStore(tmp_path / "history.db")
    try:
        receipt = _receipt()
        assert store.record(receipt) is True
        assert store.record(receipt) is False
        assert store.count() == 1
    finally:
        store.close()


def test_record_operation_writes_through_only_when_attached(tmp_path):
    from openjarvis.tools.file_write import FileWriteTool

    target = tmp_path / "note.txt"
    result = ToolResult(tool_name="calculator", content="437", success=True)
    result.verification = VerificationResult(
        status=VerificationStatus.NOT_VERIFIED,
        verifier="",
        evidence={},
    )

    with operation_context(task_id="unattached"):
        record_operation(result)
    assert persist_receipt(_receipt(operation_id="not-attached")) is False

    store = HistoryStore(tmp_path / "history.db")
    previous = attach_history_store(store)
    assert previous is None
    try:
        assert current_history_store() is store
        with operation_context(task_id="task-attached", project="alpha"):
            record_operation(result)
        restored = store.for_task("task-attached")
        assert len(restored) == 1
        assert restored[0].execution_status == EXECUTION_SUCCEEDED
        assert restored[0].verification_status == VERIFICATION_NOT_VERIFIED

        record_receipt(
            blocked_receipt(
                step_index=1,
                reason="dependency did not succeed",
                project="alpha",
                task_id="task-attached",
            )
        )
        assert len(store.for_task("task-attached")) == 2
    finally:
        detach_history_store()
        store.close()
    assert current_history_store() is None


def test_verified_file_write_is_durable_with_its_joined_receipt(tmp_path):
    from openjarvis.tools.file_write import FileWriteTool

    store = HistoryStore(tmp_path / "history.db")
    attach_history_store(store)
    try:
        target = tmp_path / "durable.txt"
        from openjarvis.tools._stubs import ToolExecutor

        executor = ToolExecutor([FileWriteTool(allowed_dirs=[str(tmp_path)])])
        with operation_context(task_id="durable-task", project="alpha"):
            result = executor.execute(
                ToolCall(
                    id="call-durable",
                    name="file_write",
                    arguments=json.dumps(
                        {"path": str(target), "content": "durable\n"}
                    ),
                )
            )
        assert result.success is True
        restored = store.for_task("durable-task")
        assert len(restored) == 1
        receipt = restored[0]
        assert receipt.verification_status == VERIFICATION_VERIFIED
        assert receipt.verification_receipt_id
        assert receipt.verification_receipt_id == result.operation_receipt.verification_receipt_id
        assert dict(receipt.evidence) == {"content_read_back_matched": True}
        # The history store is not a memory store: it holds receipts, and the
        # receipt list is the only thing a caller can retrieve.
        assert not hasattr(store, "facts")
    finally:
        detach_history_store()
        store.close()


def test_corrupt_payload_shapes_are_rejected_by_from_dict():
    for payload in (
        {},
        {"timestamp": 1.0},
        {"operation_id": "x"},
        {"operation_id": "x", "timestamp": "yesterday"},
        {"operation_id": "x", "timestamp": 1.0, "retry_history": ["bad"]},
        {
            "operation_id": "x",
            "timestamp": 1.0,
            "source_provenance": [{"url": "https://x"}],
        },
    ):
        with pytest.raises(ValueError):
            OperationReceipt.from_dict(payload)


def test_build_receipt_round_trips_through_plain_data():
    receipt = build_operation_receipt(
        ToolResult(tool_name="calculator", content="437", success=True),
        params={"expression": "19*23"},
        context=None,
    )
    restored = OperationReceipt.from_dict(receipt.to_dict())
    assert restored.to_dict() == receipt.to_dict()
