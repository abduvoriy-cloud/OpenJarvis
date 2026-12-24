"""Phase 5 I: project history and semantic memory agree, and stay apart.

Two stores answer two different questions:

* :class:`HistoryStore` answers *what ran* - one receipt per operation, with
  execution and verification status, scoped to the project that ran it.
* ``MemoryIntelligence`` answers *what is worth remembering* - an episode for a
  verified run, scoped the same way.

The tests here check the integration points that are easy to get subtly wrong:
isolation between projects, survival across a restart, refusal to turn a failed
run into a remembered success, and the fact that the two stores never quietly
substitute for one another.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.core.execution import (
    EXECUTION_BLOCKED,
    EXECUTION_FAILED,
    LEDGER,
    SourceProvenance,
    operation_context,
    record_operation,
)
from openjarvis.core.history import HistoryStore, detach_history_store
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.memory.intelligence import MemoryIntelligence
from openjarvis.memory.request_context import record_completed_task
from openjarvis.memory.projects import ProjectStore
from openjarvis.memory.store import KIND_EVENT, LocalFactStore
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec
from openjarvis.tools.file_read import FileReadTool
from openjarvis.tools.file_write import FileWriteTool


@pytest.fixture(autouse=True)
def _clean_ledger():
    LEDGER.clear()
    detach_history_store()
    yield
    detach_history_store()
    LEDGER.clear()


def _call(name: str, params: dict) -> ToolCall:
    return ToolCall(id=f"call-{name}", name=name, arguments=json.dumps(params))


class _DeniedTool(BaseTool):
    """A consequential tool a human refuses, so the call is blocked."""

    tool_id = "dangerous"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="dangerous",
            description="Consequential test tool.",
            parameters={},
            requires_confirmation=True,
        )

    def execute(self, **params):
        raise AssertionError("a denied tool must never execute")


def _memory(tmp_path, name: str = "memory.jsonl") -> tuple[MemoryIntelligence, LocalFactStore]:
    store = LocalFactStore(tmp_path / name)
    projects = ProjectStore(tmp_path / "projects.json")
    return MemoryIntelligence(store, projects=projects), store


# ---------------------------------------------------------------------------
# Receipt history by project
# ---------------------------------------------------------------------------


def test_receipts_from_four_kinds_of_work_stay_in_their_project(tmp_path):
    """Research, files, code-adjacent writes and browsing do not leak scopes."""
    from tests.tools.browser_fixtures import fixture_url, install

    class _Research(BaseTool):
        tool_id = "web_search"

        @property
        def spec(self) -> ToolSpec:
            return ToolSpec(name="web_search", description="Search.")

        def execute(self, **params):
            return ToolResult(tool_name="web_search", content="result", success=True)

    class _Computation(BaseTool):
        tool_id = "calculator"

        @property
        def spec(self) -> ToolSpec:
            return ToolSpec(name="calculator", description="Calculate.")

        def execute(self, **params):
            return ToolResult(tool_name="calculator", content="42", success=True)

    monkeypatch = pytest.MonkeyPatch()
    try:
        install(monkeypatch)
        db = tmp_path / "history.db"
        alpha_note = tmp_path / "alpha.md"
        alpha_note.write_text("alpha\n", encoding="utf-8")

        with operation_context(task_id="task-alpha", project="alpha"):
            ToolExecutor([_Research()]).execute(_call("web_search", {"query": "alpha"}))
            ToolExecutor([FileReadTool(allowed_dirs=[str(tmp_path)])]).execute(
                _call("file_read", {"path": str(alpha_note)})
            )
            ToolExecutor([FileWriteTool(allowed_dirs=[str(tmp_path)])]).execute(
                _call("file_write", {"path": str(alpha_note), "content": "alpha 2\n"})
            )
            from openjarvis.tools.browser import BrowserNavigateTool

            ToolExecutor([BrowserNavigateTool()]).execute(
                _call("browser_navigate", {"url": fixture_url("simple.html")})
            )

        with operation_context(task_id="task-beta", project="beta"):
            ToolExecutor([_Computation()]).execute(_call("calculator", {"expression": "6*7"}))

        from openjarvis.core.execution import receipts_for_task

        with HistoryStore(db) as store:
            store.record_many(receipts_for_task("task-alpha", limit=32))
            store.record_many(receipts_for_task("task-beta", limit=32))
            alpha = store.for_project("alpha")
            beta = store.for_project("beta")

        assert {receipt.operation_type for receipt in alpha} == {
            "research",
            "filesystem_read",
            "filesystem_write",
            "browser",
        }
        assert [receipt.operation_type for receipt in beta] == ["computation"]
        assert {receipt.parent_task_id for receipt in alpha} == {"task-alpha"}
        assert {receipt.parent_task_id for receipt in beta} == {"task-beta"}
        # Scoping is exact: a project name is a key, not a substring hint.
        assert [r for r in alpha if r.project != "alpha"] == []
    finally:
        monkeypatch.undo()


def test_a_receipted_run_survives_a_restart_with_its_evidence(tmp_path):
    db = tmp_path / "history.db"
    note = tmp_path / "note.txt"

    with operation_context(task_id="task-p", project="alpha"):
        result = ToolExecutor([FileWriteTool(allowed_dirs=[str(tmp_path)])]).execute(
            _call("file_write", {"path": str(note), "content": "hello\n"})
        )
    with HistoryStore(db) as store:
        assert store.record(result.operation_receipt) is True

    # A fresh instance opening the same file is what a restart looks like.
    with HistoryStore(db) as reopened:
        restored = reopened.for_task("task-p")
        assert len(restored) == 1
        receipt = restored[0]
        assert receipt.project == "alpha"
        assert receipt.verification_status == "verified"
        assert receipt.verification_receipt_id
        assert dict(receipt.evidence) == {"content_read_back_matched": True}


def test_verified_research_keeps_its_source_provenance_across_restart(tmp_path):
    """Provenance is the difference between 'a source said so' and 'I fetched it'."""
    db = tmp_path / "history.db"
    result = ToolResult(
        tool_name="web_search",
        content="The release shipped on Tuesday.",
        success=True,
        metadata={"results": [{"url": "https://example.test/release"}]},
    )
    with operation_context(task_id="task-r", project="alpha"):
        receipt = record_operation(
            result,
            params={"query": "release date"},
            source_provenance=(
                SourceProvenance(
                    url="https://example.test/release",
                    status="retrieved",
                    retrieved_at=1_700_000_000.0,
                    content_sha256="b" * 64,
                ),
            ),
        )

    with HistoryStore(db) as store:
        assert store.record(receipt) is True

    with HistoryStore(db) as reopened:
        restored = reopened.for_task("task-r")[0]
        assert restored.operation_type == "research"
        provenance = restored.source_provenance
        assert len(provenance) == 1
        assert provenance[0].url == "https://example.test/release"
        assert provenance[0].status == "retrieved"
        assert provenance[0].content_sha256 == "b" * 64


# ---------------------------------------------------------------------------
# Failures and refusals are recorded honestly
# ---------------------------------------------------------------------------


def test_a_failed_write_is_recorded_as_failed_not_success(tmp_path):
    db = tmp_path / "history.db"
    outside = tmp_path.parent / "outside-write.txt"

    with operation_context(task_id="task-fail", project="alpha"):
        result = ToolExecutor([FileWriteTool(allowed_dirs=[str(tmp_path)])]).execute(
            _call("file_write", {"path": str(outside), "content": "nope\n"})
        )

    assert result.success is False
    receipt = result.operation_receipt
    assert receipt.execution_status == EXECUTION_FAILED
    assert receipt.verification_status != "verified"
    assert receipt.error

    with HistoryStore(db) as store:
        store.record(receipt)
        assert [r.operation_id for r in store.failed()] == [receipt.operation_id]
        assert store.query(execution_status="succeeded") == []
        assert store.stats()["failed"] == 1


def test_a_denied_confirmation_is_blocked_and_not_counted_as_a_success(tmp_path):
    db = tmp_path / "history.db"
    executor = ToolExecutor(
        [_DeniedTool()], interactive=True, confirm_callback=lambda _p: False
    )

    with operation_context(task_id="task-blocked", project="alpha"):
        result = executor.execute(_call("dangerous", {}))

    receipt = result.operation_receipt
    assert receipt.execution_status == EXECUTION_BLOCKED
    assert receipt.confirmation_id.startswith("cfm_")

    with HistoryStore(db) as store:
        store.record(receipt)
        assert store.stats()["blocked"] == 1
        assert store.stats()["failed"] == 0
        assert store.query(execution_status="succeeded") == []
        assert [r.operation_id for r in store.blocked()] == [receipt.operation_id]


# ---------------------------------------------------------------------------
# A failed run never becomes a remembered success
# ---------------------------------------------------------------------------


def test_a_run_with_a_failed_step_writes_no_episode(tmp_path):
    intelligence, store = _memory(tmp_path)

    written = record_completed_task(
        intelligence,
        goal="Deploy the alpha service and verify the health check",
        project="alpha",
        ok=True,  # the coordinator's summary can still say "ok"
        verified=1,
        failed=1,  # ...but one step did not complete
        steps=2,
    )

    assert written is None
    assert store.list() == []


def test_a_failed_coordinator_run_writes_no_episode(tmp_path):
    intelligence, store = _memory(tmp_path)

    written = record_completed_task(
        intelligence,
        goal="Deploy the alpha service and verify the health check",
        project="alpha",
        ok=False,
        verified=0,
        failed=0,
        steps=3,
    )

    assert written is None
    assert store.list() == []


def test_an_episode_is_written_only_for_verified_multi_step_work(tmp_path):
    intelligence, store = _memory(tmp_path)

    assert (
        record_completed_task(
            intelligence,
            goal="Summarise one document",
            project="alpha",
            ok=True,
            verified=0,
            failed=0,
            steps=1,
        )
        is None
    )
    assert store.list() == []

    record = record_completed_task(
        intelligence,
        goal="Deploy the alpha service and verify the health check",
        project="alpha",
        ok=True,
        verified=2,
        failed=0,
        steps=2,
    )

    assert record is not None
    assert record.project == "alpha"
    assert record.kind == KIND_EVENT
    assert record.text.startswith("Completed task:")


# ---------------------------------------------------------------------------
# Episodes survive a restart and stay in their project
# ---------------------------------------------------------------------------


def test_episodes_survive_a_restart_and_respect_project_scope(tmp_path):
    intelligence, _ = _memory(tmp_path)
    record_completed_task(
        intelligence,
        goal="Migrate the alpha billing table and verify row counts",
        project="alpha",
        ok=True,
        verified=2,
        failed=0,
        steps=2,
    )
    record_completed_task(
        intelligence,
        goal="Publish the beta release notes and verify the feed",
        project="beta",
        ok=True,
        verified=1,
        failed=0,
        steps=2,
    )

    # Reopen the same JSONL file: nothing is passed in memory.
    reopened, reopened_store = _memory(tmp_path)

    alpha = reopened.recall("billing table row counts", project="alpha")
    beta = reopened.recall("release notes feed", project="beta")

    assert alpha.texts() and all("alpha" in text for text in alpha.texts())
    assert beta.texts() and all("beta" in text for text in beta.texts())
    # A scoped recall never surfaces the other project's episode.
    assert all("beta" not in text for text in alpha.texts())
    assert all("alpha" not in text for text in beta.texts())
    assert len([f for f in reopened_store.list() if f.kind == KIND_EVENT]) == 2


def test_execution_history_and_semantic_memory_do_not_substitute(tmp_path):
    """Recording a receipt must not create a fact, and a fact is not a receipt."""
    db = tmp_path / "history.db"
    intelligence, memory_store = _memory(tmp_path)
    note = tmp_path / "note.txt"
    note.write_text("alpha plan\n", encoding="utf-8")

    with operation_context(task_id="task-x", project="alpha"):
        result = ToolExecutor([FileReadTool(allowed_dirs=[str(tmp_path)])]).execute(
            _call("file_read", {"path": str(note)})
        )

    with HistoryStore(db) as store:
        store.record(result.operation_receipt)
        assert store.count() == 1

    # No episode was written by recording a receipt.
    assert memory_store.list() == []

    record_completed_task(
        intelligence,
        goal="Review the alpha migration plan and verify the rollback steps",
        project="alpha",
        ok=True,
        verified=1,
        failed=0,
        steps=2,
    )

    # No receipt was written by remembering an episode.
    with HistoryStore(db) as store:
        assert store.count() == 1
        assert all(
            receipt.operation_type != "memory" for receipt in store.recent(limit=10)
        )
    assert len(memory_store.list()) == 1
