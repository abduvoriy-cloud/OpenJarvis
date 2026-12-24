"""Mission 8.4 WP-E: receipt and verification matrix for workspace tools.

Executes all four workspace tools through the real ``ToolExecutor`` and checks
execution status, verification status, verification receipts, and the durable
receipt-link rows for success, truncation, failure, blocked, and missing
verifier cases.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from openjarvis.core.types import ToolCall
from openjarvis.core.verification import VerificationStatus
from openjarvis.security.audit import AuditLogger
from openjarvis.security.workspace_audit import (
    EVENT_FAILED,
    EVENT_RECEIPT_LINKED,
    EVENT_SEARCH_COMPLETED,
    EVENT_TRAVERSAL_REJECTED,
)
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools._workspace import clear_denied_access_log
from openjarvis.tools.workspace_analyze import WorkspaceAnalyzeTool
from openjarvis.tools.workspace_list import WorkspaceListTool
from openjarvis.tools.workspace_read import WorkspaceReadTool
from openjarvis.tools.workspace_search import WorkspaceSearchTool


@pytest.fixture(autouse=True)
def _isolated_runtime(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(home / "config.toml"))
    clear_denied_access_log()
    yield
    clear_denied_access_log()


@pytest.fixture
def workspace(tmp_path: Path):
    root = tmp_path / "workspace"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "note.txt").write_bytes(b"alpha one\nbeta two\ngamma three\n")
    (root / "second.txt").write_bytes(b"alpha duplicate\n")
    (root / "sub").mkdir()
    (root / "sub" / "app.py").write_bytes(b"alpha = 1\n")
    (outside / "secret.txt").write_bytes(b"OUTSIDE-SECRET\n")
    return root, outside


def _call(executor: ToolExecutor, name: str, **arguments: Any):
    return executor.execute(
        ToolCall(id="call-1", name=name, arguments=json.dumps(arguments))
    )


def _tools(root: Path, logger: AuditLogger):
    allowed = [str(root)]
    return [
        WorkspaceListTool(allowed_dirs=allowed, audit_logger=logger),
        WorkspaceSearchTool(allowed_dirs=allowed, audit_logger=logger),
        WorkspaceReadTool(allowed_dirs=allowed, audit_logger=logger),
        WorkspaceAnalyzeTool(allowed_dirs=allowed, audit_logger=logger),
    ]


class TestReceiptVerificationMatrix:
    def test_success_matrix_marks_verified_workspace_tools(
        self, workspace, tmp_path
    ):
        root, _outside = workspace
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        executor = ToolExecutor(_tools(root, logger))
        try:
            results = [
                _call(executor, "workspace_list", recursive=True),
                _call(executor, "workspace_search", query="alpha"),
                _call(executor, "workspace_read", path="note.txt"),
                _call(executor, "workspace_analyze"),
            ]
            rows = logger.query_workspace(limit=400)
            valid, broken = logger.verify_workspace_chain()
        finally:
            logger.close()

        listed, searched, read, analyzed = results
        for result in results:
            assert result.success is True
            assert result.operation_receipt is not None
            assert result.operation_receipt.execution_status == "succeeded"
            assert result.metadata["audit_status"] == "recorded"

        # Mission 8.5 WP-F2: list, search, read, and analyze each have a
        # meaningful independent read-back verifier, so every success is
        # verified with a matching receipt and read-back evidence.
        expected_verifiers = (
            (listed, "workspace_list.state_read_back"),
            (searched, "workspace_search.matches_read_back"),
            (read, "workspace_read.read_back"),
            (analyzed, "workspace_analyze.state_read_back"),
        )
        for result, verifier_id in expected_verifiers:
            assert result.verification.status is VerificationStatus.VERIFIED
            assert result.verification.verifier == verifier_id
            assert result.verification_receipt is not None
            assert result.operation_receipt.verification_status == "verified"
            assert result.operation_receipt.verification_receipt_id
            assert dict(result.verification.evidence).get(
                "state_read_back_matched"
            ) is True or dict(result.verification.evidence).get(
                "content_read_back_matched"
            ) is True

        assert valid is True and broken is None
        links = [row for row in rows if row.event == EVENT_RECEIPT_LINKED]
        by_receipt = {row.receipt_id: row for row in links}
        for result in results:
            receipt_id = result.operation_receipt.operation_id
            assert receipt_id in by_receipt
            assert by_receipt[receipt_id].status == "succeeded"
            assert by_receipt[receipt_id].tool == result.tool_name
            assert by_receipt[receipt_id].truncated is False

    def test_truncated_operations_keep_truthful_truncation_flags(
        self, workspace, tmp_path
    ):
        root, _outside = workspace
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        executor = ToolExecutor(_tools(root, logger))
        try:
            capped_search = _call(
                executor, "workspace_search", query="alpha", max_results=1
            )
            capped_read = _call(
                executor, "workspace_read", path="note.txt", max_lines=1
            )
            rows = logger.query_workspace(limit=300)
        finally:
            logger.close()

        assert capped_search.success is True
        assert capped_search.metadata["truncated"] is True
        assert capped_search.operation_receipt.execution_status == "succeeded"
        assert capped_search.operation_receipt.verification_status == "verified"
        assert capped_search.verification.status is VerificationStatus.VERIFIED
        assert capped_search.verification.verifier == (
            "workspace_search.matches_read_back"
        )

        assert capped_read.success is True
        assert capped_read.metadata["truncated"] is True
        assert capped_read.operation_receipt.execution_status == "succeeded"
        assert capped_read.operation_receipt.verification_status == "verified"
        assert capped_read.verification.status is VerificationStatus.VERIFIED
        assert capped_read.verification_receipt is not None

        search_rows = [
            row for row in rows if row.event == EVENT_SEARCH_COMPLETED
        ]
        assert len(search_rows) == 1
        assert search_rows[0].status == "partial"
        assert search_rows[0].truncated is True
        read_rows = [
            row
            for row in rows
            if row.event == "workspace_read_completed"
        ]
        assert len(read_rows) == 1
        assert read_rows[0].status == "partial"
        assert read_rows[0].truncated is True

        links = {
            row.receipt_id: row
            for row in rows
            if row.event == EVENT_RECEIPT_LINKED
        }
        assert links[capped_search.operation_receipt.operation_id].truncated is True
        assert links[capped_read.operation_receipt.operation_id].truncated is True

    def test_failure_and_blocked_matrix(self, workspace, tmp_path):
        root, _outside = workspace
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        executor = ToolExecutor(_tools(root, logger))
        try:
            failed = _call(executor, "workspace_read", path="missing.txt")
            blocked = _call(
                executor, "workspace_read", path="../outside/secret.txt"
            )
            rows = logger.query_workspace(limit=200)
        finally:
            logger.close()

        assert failed.success is False
        assert failed.metadata["failure_category"] == "not_found"
        assert failed.operation_receipt is not None
        assert failed.operation_receipt.execution_status == "failed"
        assert failed.operation_receipt.verification_status == "not_verified"
        assert failed.verification.status is VerificationStatus.NOT_VERIFIED
        assert failed.verification_receipt is None

        assert blocked.success is False
        assert blocked.metadata["blocked"] is True
        assert blocked.metadata["denied_reason"] == "traversal"
        assert blocked.operation_receipt.execution_status == "blocked"
        assert blocked.operation_receipt.verification_status == "not_verified"
        assert blocked.verification.status is VerificationStatus.NOT_VERIFIED
        assert blocked.verification_receipt is None

        events = [row.event for row in rows]
        assert EVENT_FAILED in events
        assert EVENT_TRAVERSAL_REJECTED in events
        links = {
            row.receipt_id: row
            for row in rows
            if row.event == EVENT_RECEIPT_LINKED
        }
        failed_link = links[failed.operation_receipt.operation_id]
        assert failed_link.status == "failed"
        blocked_link = links[blocked.operation_receipt.operation_id]
        assert blocked_link.status == "blocked"
        assert blocked_link.refusal_category == "traversal"

    def test_missing_trusted_verifier_stays_not_verified(
        self, workspace, tmp_path, monkeypatch
    ):
        import openjarvis.core.verification as verification_module

        root, _outside = workspace
        full_registry = dict(verification_module._TRUSTED_BUILTIN_VERIFIERS)
        assert any(
            getattr(key, "__module__", "") == "openjarvis.tools.workspace_read"
            for key in full_registry
        )
        # Remove every registration for the module: another test may have
        # reloaded it, which creates a fresh class object in the same registry.
        registry = {
            key: value
            for key, value in full_registry.items()
            if getattr(key, "__module__", "") != "openjarvis.tools.workspace_read"
        }
        assert not any(
            getattr(key, "__module__", "") == "openjarvis.tools.workspace_read"
            for key in registry
        )
        monkeypatch.setattr(
            verification_module, "_TRUSTED_BUILTIN_VERIFIERS", registry
        )

        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        executor = ToolExecutor(_tools(root, logger))
        try:
            read = _call(executor, "workspace_read", path="note.txt")
            rows = logger.query_workspace(limit=100)
        finally:
            logger.close()

        assert read.success is True
        assert read.content == "alpha one\nbeta two\ngamma three\n"
        assert read.verification.status is VerificationStatus.NOT_VERIFIED
        assert read.verification_receipt is None
        assert read.operation_receipt.execution_status == "succeeded"
        assert read.operation_receipt.verification_status == "not_verified"
        assert read.operation_receipt.verification_receipt_id == ""
        link = next(row for row in rows if row.event == EVENT_RECEIPT_LINKED)
        assert link.receipt_id == read.operation_receipt.operation_id
        assert link.status == "succeeded"

        from openjarvis.security.workspace_diagnostics import (
            collect_workspace_diagnostics,
        )

        report = collect_workspace_diagnostics(
            config_path=tmp_path / "absent.toml",
            db_path=str(db_path),
        )
        assert report["verification"]["status"] == "UNAVAILABLE"
        assert report["verification"]["workspace_read_verifier"] is None
        assert "workspace_read" in report["verification"]["unverified_tools"]
