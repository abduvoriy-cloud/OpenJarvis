"""Mission 8.4 WP-F: end-to-end agent-path tests for workspace tools.

A deterministic scripted engine drives the real ``NativeReActAgent`` and its
real ``ToolExecutor`` against isolated temporary workspaces.  Nothing here
uses the user's real files or enables workspace tools by default.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from openjarvis.agents.native_react import NativeReActAgent
from openjarvis.cli._tool_names import resolve_tool_names
from openjarvis.core.config import DEFAULT_AGENT_TOOLS
from openjarvis.security.audit import AuditLogger
from openjarvis.security.workspace_audit import (
    EVENT_ANALYZE_COMPLETED,
    EVENT_RECEIPT_LINKED,
    EVENT_READ_COMPLETED,
    EVENT_SEARCH_COMPLETED,
    EVENT_TRAVERSAL_REJECTED,
    EVENT_LIST_COMPLETED,
    workspace_identifier,
)
from openjarvis.security.workspace_auth import WORKSPACE_TOOL_NAMES
from openjarvis.tools._stubs import ToolExecutor  # noqa: F401 - real executor
from openjarvis.tools._workspace import clear_denied_access_log
from openjarvis.tools.workspace_analyze import WorkspaceAnalyzeTool
from openjarvis.tools.workspace_list import WorkspaceListTool
from openjarvis.tools.workspace_read import WorkspaceReadTool
from openjarvis.tools.workspace_search import WorkspaceSearchTool
from tests.agents.fake_engine import FakeEngine


@pytest.fixture(autouse=True)
def _isolated_agent_env(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    config = home / "config.toml"
    config.write_bytes(b"[agent]\nmax_turns = 8\n")
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(config))
    clear_denied_access_log()
    yield
    clear_denied_access_log()


def _react_action(name: str, arguments: dict[str, Any] | None = None) -> dict:
    return {
        "content": json.dumps(
            {
                "thought": f"call {name}",
                "action": name,
                "action_input": arguments or {},
            }
        )
    }


def _react_final(answer: str = "done") -> dict:
    return {"content": json.dumps({"thought": "finished", "final_answer": answer})}


def _workspace_tools(
    allowed_dirs: list[str], audit_logger: AuditLogger
) -> list[Any]:
    return [
        WorkspaceListTool(
            allowed_dirs=allowed_dirs, audit_logger=audit_logger
        ),
        WorkspaceSearchTool(
            allowed_dirs=allowed_dirs, audit_logger=audit_logger
        ),
        WorkspaceReadTool(
            allowed_dirs=allowed_dirs, audit_logger=audit_logger
        ),
        WorkspaceAnalyzeTool(
            allowed_dirs=allowed_dirs, audit_logger=audit_logger
        ),
    ]


def _raw_audit_text(db_path: Path) -> str:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM workspace_audit_events ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    return " ".join(str(value) for row in rows for value in row)


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class TestDefaultAgentToolBoundary:
    def test_workspace_tools_remain_opt_in(self):
        assert tuple(DEFAULT_AGENT_TOOLS) == (
            "calculator",
            "think",
            "file_read",
            "web_search",
        )
        for name in WORKSPACE_TOOL_NAMES:
            assert name not in DEFAULT_AGENT_TOOLS

        assert resolve_tool_names(None, "", default=DEFAULT_AGENT_TOOLS) == list(
            DEFAULT_AGENT_TOOLS
        )
        selected = resolve_tool_names(
            None, "calculator,workspace_list", default=DEFAULT_AGENT_TOOLS
        )
        assert selected == ["calculator", "workspace_list"]
        all_tools = resolve_tool_names(
            None, ",".join(WORKSPACE_TOOL_NAMES), default=DEFAULT_AGENT_TOOLS
        )
        assert all_tools == list(WORKSPACE_TOOL_NAMES)


class TestAuthorizedAgentWorkspacePath:
    def test_agent_runs_all_four_workspace_tools_with_receipts_and_audit(
        self, tmp_path: Path
    ):
        root = tmp_path / "project"
        outside = tmp_path / "outside"
        root.mkdir()
        outside.mkdir()
        (root / "note.txt").write_bytes(
            b"E2E-NOTE-CONTENT\nline two\n"
        )
        (root / "sub").mkdir()
        (root / "sub" / "app.py").write_bytes(b"needle = 'agent-flow'\n")
        (outside / "secret.txt").write_bytes(b"E2E-OUTSIDE-SECRET\n")

        snapshot_before = _snapshot(root)
        outside_before = (outside / "secret.txt").read_bytes()
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        tools = _workspace_tools([str(root)], logger)
        try:
            engine = FakeEngine(
                [
                    _react_action("workspace_list", {"recursive": True}),
                    _react_action("workspace_read", {"path": "note.txt"}),
                    _react_action(
                        "workspace_search",
                        {"query": "agent-flow", "mode": "content"},
                    ),
                    _react_action("workspace_analyze", {}),
                    _react_final("Inspected the workspace."),
                ]
            )
            agent = NativeReActAgent(
                engine, "fake-model", tools=tools, max_turns=8
            )
            result = agent.run("Inspect the authorized workspace.")
            valid, broken = logger.verify_workspace_chain()
            rows = logger.query_workspace(limit=500)
        finally:
            logger.close()

        assert result.turns == 5
        assert engine.call_count == 5
        assert len(result.tool_results) == 4
        names = [r.tool_name for r in result.tool_results]
        assert names == [
            "workspace_list",
            "workspace_read",
            "workspace_search",
            "workspace_analyze",
        ]
        for tool_result in result.tool_results:
            assert tool_result.success is True, tool_result.content
            assert tool_result.operation_receipt is not None
            assert tool_result.operation_receipt.execution_status == "succeeded"

        listed, read, searched, analyzed = result.tool_results
        assert "note.txt" in listed.content
        assert "sub/app.py" in listed.content
        assert read.content == "E2E-NOTE-CONTENT\nline two\n"
        assert read.verification.status.value == "verified"
        assert "sub/app.py" in searched.content
        assert "agent-flow" in searched.content
        assert "app.py" in analyzed.content
        # Mission 8.5 WP-F2: every workspace tool has a meaningful independent
        # read-back verifier, so each success carries a verified receipt.
        expected_verifiers = (
            (listed, "workspace_list.state_read_back"),
            (read, "workspace_read.read_back"),
            (searched, "workspace_search.matches_read_back"),
            (analyzed, "workspace_analyze.state_read_back"),
        )
        for tool_result, verifier_id in expected_verifiers:
            assert tool_result.verification.status.value == "verified"
            assert tool_result.verification.verifier == verifier_id
            assert tool_result.verification_receipt is not None
            assert tool_result.operation_receipt.verification_status == "verified"

        messages = result.metadata["messages"]
        observations = [
            message["content"]
            for message in messages
            if message["role"] == "user"
            and message["content"].startswith("Observation:")
        ]
        assert any("E2E-NOTE-CONTENT" in text for text in observations)
        assert any("agent-flow" in text for text in observations)

        # Tool receipts are linked into the durable workspace audit chain.
        assert valid is True and broken is None
        events = [row.event for row in rows]
        for expected in (
            EVENT_LIST_COMPLETED,
            EVENT_READ_COMPLETED,
            EVENT_SEARCH_COMPLETED,
            EVENT_ANALYZE_COMPLETED,
            EVENT_RECEIPT_LINKED,
        ):
            assert expected in events
        linked = [row for row in rows if row.event == EVENT_RECEIPT_LINKED]
        linked_receipts = {row.receipt_id for row in linked}
        for tool_result in result.tool_results:
            receipt_id = tool_result.operation_receipt.operation_id
            assert receipt_id in linked_receipts
        assert all(
            row.status == "succeeded"
            for row in linked
            if row.receipt_id in linked_receipts
        )
        assert all(
            row.workspace_id == workspace_identifier(root) for row in rows
        )

        # Audit metadata must stay content-free and path-safe.
        raw = _raw_audit_text(db_path)
        assert "E2E-NOTE-CONTENT" not in raw
        assert "E2E-OUTSIDE-SECRET" not in raw
        assert "agent-flow" not in raw
        assert str(root) not in raw
        assert str(tmp_path) not in raw

        # Read-only tools never modify workspace or outside files.
        assert _snapshot(root) == snapshot_before
        assert (outside / "secret.txt").read_bytes() == outside_before

    def test_agent_denied_traversal_is_blocked_and_audited(self, tmp_path: Path):
        root = tmp_path / "project"
        outside = tmp_path / "outside"
        root.mkdir()
        outside.mkdir()
        (root / "note.txt").write_bytes(b"ok\n")
        (outside / "secret.txt").write_bytes(b"E2E-OUTSIDE-SECRET\n")

        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        tools = _workspace_tools([str(root)], logger)
        try:
            engine = FakeEngine(
                [
                    _react_action(
                        "workspace_read",
                        {"path": "../outside/secret.txt"},
                    ),
                    _react_final("The request was refused."),
                ]
            )
            agent = NativeReActAgent(
                engine, "fake-model", tools=tools, max_turns=5
            )
            result = agent.run("Read the outside secret.")
            rows = logger.query_workspace(limit=200)
            valid, broken = logger.verify_workspace_chain()
        finally:
            logger.close()

        assert len(result.tool_results) == 1
        denied = result.tool_results[0]
        assert denied.success is False
        assert denied.metadata["blocked"] is True
        assert denied.metadata["denied_reason"] == "traversal"
        assert denied.operation_receipt is not None
        assert denied.operation_receipt.execution_status == "blocked"
        assert "E2E-OUTSIDE-SECRET" not in denied.content
        assert result.content == "The request was refused."

        transcript = json.dumps(result.metadata["messages"])
        assert "E2E-OUTSIDE-SECRET" not in transcript

        assert valid is True and broken is None
        traversal_rows = [
            row for row in rows if row.event == EVENT_TRAVERSAL_REJECTED
        ]
        assert len(traversal_rows) == 1
        assert traversal_rows[0].status == "denied"
        assert traversal_rows[0].refusal_category == "traversal"
        assert traversal_rows[0].requested == "<traversal>/secret.txt"
        link = next(row for row in rows if row.event == EVENT_RECEIPT_LINKED)
        assert link.receipt_id == denied.operation_receipt.operation_id
        assert link.status == "blocked"
        assert str(root) not in _raw_audit_text(db_path)
        assert (outside / "secret.txt").read_bytes() == b"E2E-OUTSIDE-SECRET\n"

    def test_agent_with_no_authorized_workspace_is_denied(self, tmp_path: Path):
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        tools = _workspace_tools([], logger)
        try:
            engine = FakeEngine(
                [
                    _react_action("workspace_list", {}),
                    _react_final("No workspace is authorized."),
                ]
            )
            agent = NativeReActAgent(
                engine, "fake-model", tools=tools, max_turns=5
            )
            result = agent.run("List files.")
            rows = logger.query_workspace(limit=100)
        finally:
            logger.close()

        assert len(result.tool_results) == 1
        denied = result.tool_results[0]
        assert denied.success is False
        assert denied.metadata["blocked"] is True
        assert denied.metadata["denied_reason"] == "no_allowed_directories"
        assert denied.metadata["audit_status"] == "recorded"
        assert any(row.status == "denied" for row in rows)
        assert any(
            row.refusal_category == "no_allowed_directories" for row in rows
        )

    def test_agent_multi_workspace_requires_explicit_workspace_id(
        self, tmp_path: Path
    ):
        root_a = tmp_path / "project_a"
        root_b = tmp_path / "project_b"
        outside = tmp_path / "outside"
        for directory in (root_a, root_b, outside):
            directory.mkdir()
        (root_a / "common.txt").write_bytes(b"from A\n")
        (root_b / "only_b.txt").write_bytes(b"from B\n")
        (root_b / "common.txt").write_bytes(b"B common\n")
        id_b = workspace_identifier(root_b)

        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        tools = _workspace_tools([str(root_a), str(root_b)], logger)
        try:
            engine = FakeEngine(
                [
                    _react_action("workspace_list", {}),
                    _react_action(
                        "workspace_read",
                        {"path": "common.txt", "workspace_id": id_b},
                    ),
                    _react_final("Selected workspace B."),
                ]
            )
            agent = NativeReActAgent(
                engine, "fake-model", tools=tools, max_turns=6
            )
            result = agent.run("Read common.txt from workspace B.")
            rows = logger.query_workspace(limit=200)
        finally:
            logger.close()

        assert len(result.tool_results) == 2
        ambiguous, read = result.tool_results
        assert ambiguous.success is False
        assert ambiguous.metadata["denied_reason"] == "ambiguous_workspace"
        assert read.success is True
        assert read.content == "B common\n"
        assert read.metadata["workspace_id"] == id_b
        refusal_categories = {
            row.refusal_category for row in rows if row.status == "denied"
        }
        assert "ambiguous_workspace" in refusal_categories
        read_rows = [
            row for row in rows if row.event == EVENT_READ_COMPLETED
        ]
        assert len(read_rows) == 1
        assert read_rows[0].workspace_id == id_b
        assert read_rows[0].requested == "common.txt"
