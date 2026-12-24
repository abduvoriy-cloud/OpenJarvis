"""Mission 8.4: durable workspace audit, receipts, and multi-workspace tests.

All filesystem activity uses isolated pytest temporary directories.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from openjarvis.core.types import ToolCall
from openjarvis.security.audit import AuditLogger
from openjarvis.security.workspace_audit import (
    AUDIT_FAILED,
    AUDIT_RECORDED,
    AUDIT_UNAVAILABLE,
    EVENT_ALLOWED,
    EVENT_ANALYZE_COMPLETED,
    EVENT_DENIED,
    EVENT_FAILED,
    EVENT_HARDLINK_REJECTED,
    EVENT_LIST_COMPLETED,
    EVENT_READ_COMPLETED,
    EVENT_RECEIPT_LINKED,
    EVENT_REQUESTED,
    EVENT_SEARCH_COMPLETED,
    EVENT_SENSITIVE_DENIED,
    EVENT_SYMLINK_REJECTED,
    EVENT_TRAVERSAL_REJECTED,
    AuditWriteResult,
    denial_event_name,
    probe_workspace_audit_store,
    read_workspace_audit,
    workspace_identifier,
)
from openjarvis.tools import workspace_read as workspace_read_module
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools._workspace import (
    clear_denied_access_log,
    is_link_or_reparse_point,
)
from openjarvis.tools.workspace_analyze import WorkspaceAnalyzeTool
from openjarvis.tools.workspace_list import WorkspaceListTool
from openjarvis.tools.workspace_read import WorkspaceReadTool
from openjarvis.tools.workspace_search import WorkspaceSearchTool


@pytest.fixture(autouse=True)
def _clean_denials():
    clear_denied_access_log()
    yield
    clear_denied_access_log()


@pytest.fixture
def sample_workspace(tmp_path: Path):
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "outside.txt").write_bytes(b"OUTSIDE-SECRET-911\n")
    (root / "note.txt").write_bytes(
        b"alpha line\nbeta UNIQUE-FILE-CONTENT-77\n"
    )
    (root / "sub").mkdir()
    (root / "sub" / "app.py").write_bytes(b"needle = 'pipeline'\n")
    return root, outside


def _call(executor: ToolExecutor, name: str, **arguments: Any):
    return executor.execute(
        ToolCall(id="call_1", name=name, arguments=json.dumps(arguments))
    )


def _raw_rows(db_path: Path) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT * FROM workspace_audit_events ORDER BY id").fetchall()
    finally:
        conn.close()


class TestDurableWorkspaceAudit:
    def test_all_four_tools_write_durable_metadata_events(self, sample_workspace, tmp_path):
        root, _outside = sample_workspace
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        tools = [
            WorkspaceListTool(allowed_dirs=[str(root)], audit_logger=logger),
            WorkspaceSearchTool(allowed_dirs=[str(root)], audit_logger=logger),
            WorkspaceReadTool(allowed_dirs=[str(root)], audit_logger=logger),
            WorkspaceAnalyzeTool(allowed_dirs=[str(root)], audit_logger=logger),
        ]
        try:
            listed = tools[0].execute(recursive=True)
            searched = tools[1].execute(query="needle", mode="content")
            read = tools[2].execute(path="note.txt", max_lines=1)
            analyzed = tools[3].execute()
        finally:
            logger.close()

        assert listed.success and searched.success and read.success and analyzed.success
        assert listed.metadata["audit_status"] == AUDIT_RECORDED
        assert searched.metadata["audit_status"] == AUDIT_RECORDED
        assert read.metadata["audit_status"] == AUDIT_RECORDED
        assert analyzed.metadata["audit_status"] == AUDIT_RECORDED

        logger2 = AuditLogger(db_path=db_path)
        try:
            rows = logger2.query_workspace(limit=200)
            valid, broken = logger2.verify_workspace_chain()
        finally:
            logger2.close()
        assert valid is True and broken is None

        events = {row.event for row in rows}
        assert {
            EVENT_REQUESTED,
            EVENT_ALLOWED,
            EVENT_LIST_COMPLETED,
            EVENT_SEARCH_COMPLETED,
            EVENT_READ_COMPLETED,
            EVENT_ANALYZE_COMPLETED,
        } <= events
        for row in rows:
            assert row.workspace_id == workspace_identifier(root)
            assert row.root_id.startswith("r-")
        read_completed = next(row for row in rows if row.event == EVENT_READ_COMPLETED)
        assert read_completed.status == "partial"
        assert read_completed.truncated is True
        assert read_completed.files_inspected == 1
        assert read_completed.results_returned == 1
        assert read_completed.bytes_read == (root / "note.txt").stat().st_size

        raw = " ".join(str(value) for row in _raw_rows(db_path) for value in row)
        assert "UNIQUE-FILE-CONTENT-77" not in raw
        assert "OUTSIDE-SECRET-911" not in raw
        assert str(root) not in raw
        assert str(tmp_path) not in raw

    def test_read_completed_records_relative_path_and_counts(self, sample_workspace, tmp_path):
        root, _outside = sample_workspace
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        try:
            result = WorkspaceReadTool(
                allowed_dirs=[str(root)], audit_logger=logger
            ).execute(path=str(root / "note.txt"))
            assert result.success is True
            rows = logger.query_workspace(event=EVENT_READ_COMPLETED, limit=10)
        finally:
            logger.close()
        assert len(rows) == 1
        row = rows[0]
        assert row.requested == "note.txt"
        assert row.classification == "file"
        assert row.status == "success"
        assert row.truncated is False
        assert row.bytes_read == len(result.content.encode("utf-8"))
        assert row.files_inspected == 1
        assert row.results_returned == 1
        assert row.workspace_id and row.root_id

    def test_sensitive_traversal_and_link_denials_use_specific_events_once(
        self, sample_workspace, tmp_path, monkeypatch
    ):
        root, outside = sample_workspace
        (root / ".env").write_text("PASSWORD=topsecret\n", encoding="utf-8")
        (root / "linked.txt").write_text("ok\n", encoding="utf-8")
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        tool = WorkspaceReadTool(allowed_dirs=[str(root)], audit_logger=logger)
        try:
            sensitive = tool.execute(path=".env")
            traversal = tool.execute(path="../outside/outside.txt")

            original = is_link_or_reparse_point

            def mark_link(path: Path) -> bool:
                if Path(path).name == "linked.txt":
                    return True
                return original(path)

            monkeypatch.setattr(
                "openjarvis.tools._workspace.is_link_or_reparse_point", mark_link
            )
            link = tool.execute(path="linked.txt")
            rows = logger.query_workspace(limit=100)
        finally:
            logger.close()

        assert sensitive.success is False and sensitive.metadata["blocked"] is True
        assert traversal.success is False and traversal.metadata["blocked"] is True
        assert link.success is False and link.metadata["blocked"] is True
        assert sensitive.metadata["audit_status"] == AUDIT_RECORDED

        events = [row.event for row in rows]
        assert events.count(EVENT_SENSITIVE_DENIED) == 1
        assert events.count(EVENT_TRAVERSAL_REJECTED) == 1
        assert events.count(EVENT_SYMLINK_REJECTED) == 1
        assert EVENT_DENIED not in events
        sensitive_row = next(r for r in rows if r.event == EVENT_SENSITIVE_DENIED)
        assert sensitive_row.refusal_category == "sensitive_path"
        assert sensitive_row.status == "denied"
        traversal_row = next(r for r in rows if r.event == EVENT_TRAVERSAL_REJECTED)
        assert traversal_row.refusal_category == "traversal"
        assert traversal_row.requested.startswith("<traversal>/")
        raw = " ".join(str(value) for row in _raw_rows(tmp_path / "audit.db") for value in row)
        assert "PASSWORD" not in raw and "topsecret" not in raw

    def test_denial_event_mapping_covers_link_and_hardlink(self):
        assert denial_event_name("sensitive_path") == EVENT_SENSITIVE_DENIED
        assert denial_event_name("traversal") == EVENT_TRAVERSAL_REJECTED
        assert denial_event_name("symlink_escape") == EVENT_SYMLINK_REJECTED
        assert denial_event_name("symlink_not_allowed") == EVENT_SYMLINK_REJECTED
        assert denial_event_name("reparse_point") == EVENT_SYMLINK_REJECTED
        assert denial_event_name("hardlink_not_allowed") == EVENT_HARDLINK_REJECTED
        assert denial_event_name("outside_allowed_dirs") == EVENT_DENIED

    def test_hardlink_denial_is_durably_audited_when_supported(self, sample_workspace, tmp_path):
        root, outside = sample_workspace
        link = root / "alias.txt"
        try:
            os.link(outside / "outside.txt", link)
        except OSError:
            pytest.skip("filesystem does not permit creating hard links")
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        try:
            result = WorkspaceReadTool(
                allowed_dirs=[str(root)], audit_logger=logger
            ).execute(path="alias.txt")
            rows = logger.query_workspace(limit=50)
        finally:
            logger.close()
        assert result.success is False
        assert result.metadata["blocked"] is True
        hardlink_rows = [row for row in rows if row.event == EVENT_HARDLINK_REJECTED]
        assert len(hardlink_rows) == 1
        assert hardlink_rows[0].refusal_category == "hardlink_not_allowed"
        assert "OUTSIDE-SECRET-911" not in result.content

    def test_search_zero_matches_and_truncation_statuses(self, sample_workspace, tmp_path):
        root, _outside = sample_workspace
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        tool = WorkspaceSearchTool(allowed_dirs=[str(root)], audit_logger=logger)
        try:
            zero = tool.execute(query="no-such-token-xyz")
            truncated = tool.execute(query="e", max_results=1)
            rows = logger.query_workspace(event=EVENT_SEARCH_COMPLETED, limit=10)
        finally:
            logger.close()
        assert zero.success is True and zero.metadata["truncated"] is False
        assert truncated.success is True and truncated.metadata["truncated"] is True
        statuses = {
            (row.status, row.truncated, row.results_returned) for row in rows
        }
        assert ("success", False, 0) in statuses
        assert any(status == "partial" and trunc for status, trunc, _ in statuses)

    def test_operation_failed_event_is_recorded(self, sample_workspace, tmp_path):
        root, _outside = sample_workspace
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        try:
            result = WorkspaceReadTool(
                allowed_dirs=[str(root)], audit_logger=logger
            ).execute(path="missing.txt")
            rows = logger.query_workspace(event=EVENT_FAILED, limit=10)
        finally:
            logger.close()
        assert result.success is False
        assert result.metadata["failure_category"] == "not_found"
        assert len(rows) == 1
        assert rows[0].status == "failed"
        assert rows[0].requested == "missing.txt"

    def test_restart_persistence_and_tamper_detection(self, sample_workspace, tmp_path):
        root, _outside = sample_workspace
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        try:
            result = WorkspaceReadTool(
                allowed_dirs=[str(root)], audit_logger=logger
            ).execute(path="note.txt")
            assert result.success is True
        finally:
            logger.close()

        restarted = AuditLogger(db_path=db_path)
        try:
            rows = restarted.query_workspace(limit=20)
            valid, broken = restarted.verify_workspace_chain()
            assert rows and valid is True and broken is None
        finally:
            restarted.close()

        readonly = read_workspace_audit(db_path, limit=20)
        assert readonly.status == "ok"
        assert len(readonly.records) == len(rows)
        assert probe_workspace_audit_store(db_path).status == "HEALTHY"

        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                "UPDATE workspace_audit_events SET requested = 'tampered' WHERE id = 1"
            )
            conn.commit()
        finally:
            conn.close()

        tampered = AuditLogger(db_path=db_path)
        try:
            valid, broken = tampered.verify_workspace_chain()
        finally:
            tampered.close()
        assert valid is False
        assert broken == 1
        probe = probe_workspace_audit_store(db_path)
        assert probe.status == "DEGRADED"
        assert probe.chain_valid is False
        assert probe.chain_broken_at == 1

    def test_audit_persistence_failure_is_reported_separately_from_operation(
        self, sample_workspace
    ):
        root, _outside = sample_workspace

        class FailingLogger:
            def log_workspace(self, record: Any) -> int:
                raise RuntimeError("disk full")

        result = WorkspaceReadTool(
            allowed_dirs=[str(root)], audit_logger=FailingLogger()
        ).execute(path="note.txt")
        assert result.success is True
        assert "alpha line" in result.content
        assert result.metadata["audit_status"] == AUDIT_FAILED
        audit_meta = result.metadata["workspace_audit"]
        assert audit_meta["persisted"] is False
        assert audit_meta["status"] == AUDIT_FAILED
        assert "RuntimeError" in audit_meta["error"]

    def test_audit_unavailable_is_reported_separately_from_operation(
        self, sample_workspace
    ):
        root, _outside = sample_workspace

        class UnavailableSink:
            def record(self, record: Any) -> AuditWriteResult:
                return AuditWriteResult(
                    status=AUDIT_UNAVAILABLE, error="audit store offline"
                )

        result = WorkspaceListTool(
            allowed_dirs=[str(root)], audit_logger=UnavailableSink()
        ).execute()
        assert result.success is True
        assert result.metadata["audit_status"] == AUDIT_UNAVAILABLE
        assert result.metadata["workspace_audit"]["persisted"] is False
        assert result.metadata["workspace_audit"]["error"] == "audit store offline"

    def test_missing_ambient_audit_configuration_never_breaks_operation(
        self, sample_workspace, monkeypatch
    ):
        root, _outside = sample_workspace
        monkeypatch.setattr(
            "openjarvis.tools._workspace.resolve_workspace_audit_sink",
            lambda *a, **k: type(
                "S",
                (),
                {
                    "record": staticmethod(
                        lambda record: AuditWriteResult(
                            status=AUDIT_UNAVAILABLE, error="not configured"
                        )
                    )
                },
            )(),
        )
        result = WorkspaceListTool(allowed_dirs=[str(root)]).execute()
        assert result.success is True
        assert result.metadata["audit_status"] == AUDIT_UNAVAILABLE


class TestReadOnlyAuditInspection:
    def test_missing_store_is_reported_and_not_created(self, tmp_path):
        missing = tmp_path / "does-not-exist.db"
        outcome = read_workspace_audit(missing)
        assert outcome.status == "missing"
        assert outcome.records == []
        assert not missing.exists()
        probe = probe_workspace_audit_store(missing)
        assert probe.status == "UNVERIFIED"
        assert not missing.exists()

    def test_existing_database_without_workspace_table_is_missing_not_migrated(self, tmp_path):
        db = tmp_path / "other.db"
        conn = sqlite3.connect(db)
        try:
            conn.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
            conn.commit()
        finally:
            conn.close()
        outcome = read_workspace_audit(db)
        assert outcome.status == "missing"
        conn = sqlite3.connect(db)
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        finally:
            conn.close()
        assert "workspace_audit_events" not in tables

    def test_filters_and_limit_apply_to_readonly_query(self, sample_workspace, tmp_path):
        root, _outside = sample_workspace
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        try:
            WorkspaceReadTool(allowed_dirs=[str(root)], audit_logger=logger).execute(
                path="note.txt"
            )
            WorkspaceListTool(allowed_dirs=[str(root)], audit_logger=logger).execute()
        finally:
            logger.close()
        db = tmp_path / "audit.db"
        read_only = read_workspace_audit(db, tool="workspace_read", limit=100)
        assert read_only.status == "ok"
        assert {r.tool for r in read_only.records} == {"workspace_read"}
        requested_only = read_workspace_audit(db, event=EVENT_REQUESTED, limit=1)
        assert len(requested_only.records) == 1


class TestReceiptsAndAuditLinking:
    def test_executor_links_receipt_into_workspace_audit_chain(self, sample_workspace, tmp_path):
        root, _outside = sample_workspace
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        tools = [
            WorkspaceListTool(allowed_dirs=[str(root)], audit_logger=logger),
            WorkspaceReadTool(allowed_dirs=[str(root)], audit_logger=logger),
        ]
        executor = ToolExecutor(tools)
        try:
            read = _call(executor, "workspace_read", path="note.txt")
            denied = _call(executor, "workspace_read", path="../outside/outside.txt")
            rows = logger.query_workspace(limit=100)
        finally:
            logger.close()

        assert read.success is True
        assert read.operation_receipt is not None
        receipt_id = read.operation_receipt.operation_id
        assert read.verification.status.value == "verified"
        assert read.operation_receipt.execution_status == "succeeded"
        assert read.metadata["audit_status"] == AUDIT_RECORDED
        linked = [row for row in rows if row.event == EVENT_RECEIPT_LINKED]
        success_link = next(row for row in linked if row.receipt_id == receipt_id)
        assert success_link.status == "succeeded"
        assert success_link.tool == "workspace_read"
        assert success_link.requested == "note.txt"
        assert success_link.workspace_id == workspace_identifier(root)

        assert denied.operation_receipt is not None
        denied_receipt_id = denied.operation_receipt.operation_id
        assert denied.operation_receipt.execution_status == "blocked"
        blocked_link = next(row for row in linked if row.receipt_id == denied_receipt_id)
        assert blocked_link.status == "blocked"
        assert blocked_link.refusal_category == "traversal"
        assert denied.metadata["audit_status"] == AUDIT_RECORDED

    def test_file_disappearing_during_access_fails_cleanly_and_is_audited(
        self, sample_workspace, tmp_path, monkeypatch
    ):
        root, _outside = sample_workspace
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        original = workspace_read_module.read_text_with_guard

        def vanish_after_resolve(guard: Any, path: Path, **kwargs: Any):
            Path(path).unlink()
            return original(guard, path, **kwargs)

        monkeypatch.setattr(
            workspace_read_module, "read_text_with_guard", vanish_after_resolve
        )
        try:
            result = WorkspaceReadTool(
                allowed_dirs=[str(root)], audit_logger=logger
            ).execute(path="note.txt")
            rows = logger.query_workspace(limit=50)
        finally:
            logger.close()
        assert result.success is False
        assert result.metadata["failure_category"] == "not_found"
        failed = [row for row in rows if row.event == EVENT_FAILED]
        assert len(failed) == 1 and failed[0].status == "failed"


class TestMultiWorkspaceAuthorization:
    @pytest.fixture
    def two_roots(self, tmp_path: Path):
        root_a = tmp_path / "project_a"
        root_b = tmp_path / "project_b"
        outside = tmp_path / "outside"
        for directory in (root_a, root_b, outside):
            directory.mkdir()
        (root_a / "only_a.txt").write_bytes(b"from project A\n")
        (root_b / "only_b.txt").write_bytes(b"from project B\n")
        (root_a / "common.txt").write_bytes(b"A common\n")
        (root_b / "common.txt").write_bytes(b"B common\n")
        (root_a / "a.py").write_bytes(b"needle_a = 1\n")
        (root_b / "b.py").write_bytes(b"needle_b = 1\n")
        (outside / "secret.txt").write_bytes(b"outside\n")
        return root_a, root_b, outside

    def test_relative_paths_resolve_to_the_unique_root_and_ambiguous_are_denied(
        self, two_roots
    ):
        root_a, root_b, _outside = two_roots
        tool = WorkspaceReadTool(allowed_dirs=[str(root_a), str(root_b)])

        a_result = tool.execute(path="only_a.txt")
        assert a_result.success is True and a_result.content == "from project A\n"
        b_result = tool.execute(path="only_b.txt")
        assert b_result.success is True and b_result.content == "from project B\n"

        ambiguous = tool.execute(path="common.txt")
        assert ambiguous.success is False
        assert ambiguous.metadata["blocked"] is True
        assert ambiguous.metadata["denied_reason"] == "ambiguous_workspace"

        missing_relative = tool.execute(path="nowhere.txt")
        assert missing_relative.success is False
        assert missing_relative.metadata["denied_reason"] == "ambiguous_workspace"

    def test_explicit_workspace_id_selects_one_root_across_all_four_tools(self, two_roots):
        root_a, root_b, _outside = two_roots
        id_a = workspace_identifier(root_a)
        id_b = workspace_identifier(root_b)
        assert id_a != id_b
        dirs = [str(root_a), str(root_b)]

        listed = WorkspaceListTool(allowed_dirs=dirs).execute(workspace_id=id_a)
        assert listed.success is True
        assert listed.metadata["workspace_id"] == id_a
        assert [entry["path"] for entry in listed.metadata["entries"]] == [
            "a.py",
            "common.txt",
            "only_a.txt",
        ]

        searched = WorkspaceSearchTool(allowed_dirs=dirs).execute(
            query="needle_b", workspace_id=id_b
        )
        assert searched.success is True
        assert [item["path"] for item in searched.metadata["results"]] == ["b.py"]

        read = WorkspaceReadTool(allowed_dirs=dirs).execute(
            workspace_id=id_b, path="common.txt"
        )
        assert read.success is True
        assert read.content == "B common\n"
        assert read.metadata["workspace_id"] == id_b

        analyzed = WorkspaceAnalyzeTool(allowed_dirs=dirs).execute(workspace_id=id_a)
        assert analyzed.success is True
        assert analyzed.metadata["root"] == str(root_a.resolve())
        assert analyzed.metadata["files_inspected"] == 3

    def test_default_root_request_denied_when_multiple_workspaces_exist(self, two_roots):
        root_a, root_b, _outside = two_roots
        dirs = [str(root_a), str(root_b)]
        for tool, params in (
            (WorkspaceListTool(allowed_dirs=dirs), {}),
            (WorkspaceSearchTool(allowed_dirs=dirs), {"query": "needle"}),
            (WorkspaceAnalyzeTool(allowed_dirs=dirs), {}),
        ):
            result = tool.execute(**params)
            assert result.success is False
            assert result.metadata["denied_reason"] == "ambiguous_workspace"

    def test_selected_workspace_never_grants_access_to_another_root(self, two_roots):
        root_a, root_b, _outside = two_roots
        dirs = [str(root_a), str(root_b)]
        id_a = workspace_identifier(root_a)

        absolute_other = WorkspaceReadTool(allowed_dirs=dirs).execute(
            workspace_id=id_a, path=str(root_b / "only_b.txt")
        )
        assert absolute_other.success is False
        assert absolute_other.metadata["denied_reason"] == "outside_selected_workspace"

        parent_hop = WorkspaceReadTool(allowed_dirs=dirs).execute(
            workspace_id=id_a, path="../project_b/only_b.txt"
        )
        assert parent_hop.success is False
        assert parent_hop.metadata["blocked"] is True
        assert parent_hop.metadata["denied_reason"] in {
            "outside_selected_workspace",
            "traversal",
        }
        assert "project B" not in parent_hop.content

        traversal_out = WorkspaceReadTool(allowed_dirs=dirs).execute(
            workspace_id=id_a, path="../outside/secret.txt"
        )
        assert traversal_out.success is False
        assert traversal_out.metadata["blocked"] is True
        assert "outside\n" not in traversal_out.content

    def test_unknown_workspace_id_and_unauthorized_absolute_paths_denied(self, two_roots):
        root_a, root_b, outside = two_roots
        dirs = [str(root_a), str(root_b)]
        unknown = WorkspaceListTool(allowed_dirs=dirs).execute(
            workspace_id="ws-doesnotexist"
        )
        assert unknown.success is False
        assert unknown.metadata["denied_reason"] == "unknown_workspace"

        outside_result = WorkspaceReadTool(allowed_dirs=dirs).execute(
            path=str(outside / "secret.txt")
        )
        assert outside_result.success is False
        assert outside_result.metadata["denied_reason"] == "outside_allowed_dirs"

    def test_ambiguous_and_cross_root_denials_are_audited(self, two_roots, tmp_path):
        root_a, root_b, _outside = two_roots
        dirs = [str(root_a), str(root_b)]
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        id_a = workspace_identifier(root_a)
        try:
            ambiguous = WorkspaceReadTool(
                allowed_dirs=dirs, audit_logger=logger
            ).execute(path="common.txt")
            cross = WorkspaceReadTool(
                allowed_dirs=dirs, audit_logger=logger
            ).execute(workspace_id=id_a, path=str(root_b / "only_b.txt"))
            rows = logger.query_workspace(limit=100)
        finally:
            logger.close()
        assert ambiguous.metadata["denied_reason"] == "ambiguous_workspace"
        assert cross.metadata["denied_reason"] == "outside_selected_workspace"
        refusals = {row.refusal_category for row in rows if row.status == "denied"}
        assert {"ambiguous_workspace", "outside_selected_workspace"} <= refusals
