"""Mission 8.5 WP-F1: executor-level blocked receipts for workspace tools.

A workspace tool stopped by a ToolExecutor gate never runs its own execute(),
so it cannot open its own WorkspaceAuditContext.  These tests verify that the
block is still recorded in the workspace audit chain and that the blocked
operation receipt is linked to it -- while every gate still refuses exactly
as before.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from openjarvis.core.types import ToolCall
from openjarvis.core.verification import VerificationStatus
from openjarvis.security.audit import AuditLogger
from openjarvis.security.capabilities import CapabilityPolicy
from openjarvis.security.workspace_audit import (
    EVENT_DENIED,
    EVENT_LIST_COMPLETED,
    EVENT_READ_COMPLETED,
    EVENT_RECEIPT_LINKED,
)
from openjarvis.tools._stubs import ToolExecutor, ToolSpec
from openjarvis.tools._workspace import clear_denied_access_log
from openjarvis.tools.file_read import FileReadTool
from openjarvis.tools.workspace_list import WorkspaceListTool
from openjarvis.tools.workspace_read import WorkspaceReadTool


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
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "note.txt").write_bytes(b"alpha one\nbeta two\n")
    return root


def _call(executor: ToolExecutor, name: str, **arguments):
    return executor.execute(
        ToolCall(id="call-1", name=name, arguments=json.dumps(arguments))
    )


class _ConfirmWorkspaceListTool(WorkspaceListTool):
    """Test-only workspace tool subclass that declares confirmation required."""

    @property
    def spec(self) -> ToolSpec:
        base = super().spec
        return ToolSpec(
            name=base.name,
            description=base.description,
            parameters=base.parameters,
            category=base.category,
            cost_estimate=base.cost_estimate,
            latency_estimate=base.latency_estimate,
            requires_confirmation=True,
            timeout_seconds=base.timeout_seconds,
            required_capabilities=base.required_capabilities,
            metadata=base.metadata,
        )


class TestExecutorBlockedWorkspaceReceipts:
    def test_capability_block_links_workspace_receipt_and_audit_denial(
        self, workspace, tmp_path
    ):
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        policy = CapabilityPolicy(default_deny=True)
        tool = WorkspaceReadTool(
            allowed_dirs=[str(workspace)], audit_logger=logger
        )
        executor = ToolExecutor([tool], capability_policy=policy)
        try:
            result = _call(executor, "workspace_read", path="note.txt")
            rows = logger.query_workspace(limit=100)
            valid, broken = logger.verify_workspace_chain()
        finally:
            logger.close()

        # The gate is unchanged: the tool never ran and nothing was read.
        assert result.success is False
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "capability_denied"
        assert result.content == (
            "Capability 'file:read' denied for agent '' "
            "on tool 'workspace_read'."
        )
        assert "alpha one" not in result.content
        assert result.operation_receipt is not None
        assert result.operation_receipt.execution_status == "blocked"
        assert result.operation_receipt.verification_status == "not_verified"
        assert result.verification.status is VerificationStatus.NOT_VERIFIED
        assert result.verification_receipt is None

        # The block is durable in the workspace audit chain and linked.
        assert result.metadata["audit_status"] == "recorded"
        assert result.metadata["workspace_audit"]["persisted"] is True
        assert valid is True and broken is None
        events = [row.event for row in rows]
        assert EVENT_READ_COMPLETED not in events
        assert EVENT_DENIED in events
        assert EVENT_RECEIPT_LINKED in events

        denial = next(row for row in rows if row.event == EVENT_DENIED)
        link = next(row for row in rows if row.event == EVENT_RECEIPT_LINKED)
        assert denial.tool == "workspace_read"
        assert denial.status == "denied"
        assert denial.refusal_category == "capability_denied"
        assert denial.requested == "note.txt"
        assert denial.workspace_id
        assert link.tool == "workspace_read"
        assert link.status == "blocked"
        assert link.refusal_category == "capability_denied"
        assert link.receipt_id == result.operation_receipt.operation_id
        assert link.workspace_id == denial.workspace_id

    def test_confirmation_unavailable_block_is_linked_and_tool_never_runs(
        self, workspace, tmp_path
    ):
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        tool = _ConfirmWorkspaceListTool(
            allowed_dirs=[str(workspace)], audit_logger=logger
        )
        # interactive=False and no callback: the confirmation gate refuses.
        executor = ToolExecutor([tool], interactive=False, enforce_confirmation=True)
        try:
            result = _call(executor, "workspace_list")
            rows = logger.query_workspace(limit=100)
            valid, broken = logger.verify_workspace_chain()
        finally:
            logger.close()

        assert result.success is False
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "confirmation_unavailable"
        assert "requires confirmation" in result.content
        assert "note.txt" not in result.content
        assert result.operation_receipt.execution_status == "blocked"
        assert result.metadata["audit_status"] == "recorded"
        assert valid is True and broken is None

        events = [row.event for row in rows]
        assert EVENT_LIST_COMPLETED not in events
        denial = next(row for row in rows if row.event == EVENT_DENIED)
        link = next(row for row in rows if row.event == EVENT_RECEIPT_LINKED)
        assert denial.refusal_category == "confirmation_unavailable"
        assert link.status == "blocked"
        assert link.refusal_category == "confirmation_unavailable"
        assert link.receipt_id == result.operation_receipt.operation_id
        assert link.tool == "workspace_list"

    def test_cancelled_executor_links_blocked_workspace_receipt(
        self, workspace, tmp_path
    ):
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        executor = ToolExecutor(
            [
                WorkspaceListTool(
                    allowed_dirs=[str(workspace)], audit_logger=logger
                )
            ]
        )
        executor.cancel("user pressed stop")
        try:
            result = _call(executor, "workspace_list")
            rows = logger.query_workspace(limit=100)
            valid, broken = logger.verify_workspace_chain()
        finally:
            logger.close()

        assert result.success is False
        assert result.metadata["blocked"] is True
        assert result.metadata["refusal"] == "cancelled"
        assert result.metadata["failure_category"] == "process_interrupted"
        assert result.operation_receipt.execution_status == "blocked"
        assert result.metadata["audit_status"] == "recorded"
        assert valid is True and broken is None

        events = [row.event for row in rows]
        assert EVENT_LIST_COMPLETED not in events
        denial = next(row for row in rows if row.event == EVENT_DENIED)
        link = next(row for row in rows if row.event == EVENT_RECEIPT_LINKED)
        assert denial.refusal_category == "cancelled"
        assert link.status == "blocked"
        assert link.refusal_category == "cancelled"
        assert link.receipt_id == result.operation_receipt.operation_id
        assert link.tool == "workspace_list"

    def test_non_workspace_blocked_result_is_unchanged(
        self, workspace, tmp_path
    ):
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        policy = CapabilityPolicy(default_deny=True)
        executor = ToolExecutor(
            [FileReadTool(allowed_dirs=[str(workspace)])],
            capability_policy=policy,
        )
        try:
            result = _call(
                executor, "file_read", path=str(workspace / "note.txt")
            )
            rows = logger.query_workspace(limit=100)
        finally:
            logger.close()

        assert result.success is False
        assert result.metadata["blocked"] is True
        assert "workspace_audit" not in result.metadata
        assert "audit_status" not in result.metadata
        assert rows == []

    def test_workspace_access_denial_via_executor_stays_blocked_and_linked(
        self, workspace, tmp_path
    ):
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        executor = ToolExecutor(
            [
                WorkspaceReadTool(
                    allowed_dirs=[str(workspace)], audit_logger=logger
                )
            ]
        )
        try:
            result = _call(
                executor, "workspace_read", path="../outside/secret.txt"
            )
            rows = logger.query_workspace(limit=100)
            valid, broken = logger.verify_workspace_chain()
        finally:
            logger.close()

        assert result.success is False
        assert result.metadata["blocked"] is True
        assert result.metadata["denied_reason"] == "traversal"
        assert result.operation_receipt.execution_status == "blocked"
        assert result.metadata["audit_status"] == "recorded"
        assert valid is True and broken is None
        # No duplicate receipt link row is created for a tool-level denial.
        links = [row for row in rows if row.event == EVENT_RECEIPT_LINKED]
        assert len(links) == 1
        assert links[0].receipt_id == result.operation_receipt.operation_id
        assert links[0].status == "blocked"
        assert links[0].refusal_category == "traversal"
