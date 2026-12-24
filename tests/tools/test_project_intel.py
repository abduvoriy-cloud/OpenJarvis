"""Mission 8.5: Project Intelligence subsystem tests.

Every test builds an isolated temporary workspace.  Nothing here inspects or
modifies the user's real project files.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, Set, Tuple

import pytest

from openjarvis.core.types import ToolCall
from openjarvis.security.audit import AuditLogger
from openjarvis.security.workspace_audit import (
    EVENT_ANALYZE_COMPLETED,
    EVENT_RECEIPT_LINKED,
)
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools._workspace import WorkspaceGuard, clear_denied_access_log
from openjarvis.tools.workspace_analyze import WorkspaceAnalyzeTool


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
def project(tmp_path: Path) -> Tuple[Path, Path]:
    root = tmp_path / "project"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("OUTSIDE_SECRET_TOKEN\n", encoding="utf-8")

    (root / "pyproject.toml").write_text(
        "[project]\n"
        "name = 'demo-intel'\n"
        "dependencies = ['fastapi']\n"
        "\n"
        "[project.scripts]\n"
        "demo = 'demo.cli:main'\n",
        encoding="utf-8",
    )
    src = root / "src" / "demo"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text("", encoding="utf-8")
    (src / "core.py").write_text(
        '"""Core logic."""\n'
        "\n"
        "def greet(name):\n"
        "    return helper(name)\n"
        "\n"
        "def helper(value):\n"
        '    return f"hello {value}"\n',
        encoding="utf-8",
    )
    (src / "cli.py").write_text(
        'from demo.core import greet\n'
        "\n"
        "\n"
        "def run():\n"
        '    return greet("world")\n',
        encoding="utf-8",
    )
    (src / "lookalike_widget.py").write_text(
        "def widget():\n    return 1\n", encoding="utf-8"
    )
    tests_dir = root / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_core.py").write_text(
        "from demo.core import greet\n"
        "\n"
        "\n"
        "def test_greet():\n"
        "    assert greet('x') == 'hello x'\n",
        encoding="utf-8",
    )
    (tests_dir / "test_lookalike_widget.py").write_text(
        "def test_widget():\n    assert True\n", encoding="utf-8"
    )
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=1\n", encoding="utf-8")
    return root, outside


def _disk_files(root: Path) -> Set[str]:
    return {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file()
    }


def _snapshot(root: Path) -> Dict[str, Tuple[bytes, int]]:
    return {
        path.relative_to(root).as_posix(): (
            path.read_bytes(),
            path.stat().st_mtime_ns,
        )
        for path in root.rglob("*")
        if path.is_file()
    }


def _collect_refs(node: Any) -> list[Dict[str, Any]]:
    """Collect every evidence-like dict with a real path and line range."""
    refs: list[Dict[str, Any]] = []
    if isinstance(node, dict):
        path = node.get("path")
        if (
            isinstance(path, str)
            and path
            and "start_line" in node
            and "end_line" in node
        ):
            refs.append(node)
        for value in node.values():
            refs.extend(_collect_refs(value))
    elif isinstance(node, list):
        for item in node:
            refs.extend(_collect_refs(item))
    return refs


def _assert_refs_grounded(
    root: Path, refs: Iterable[Dict[str, Any]], allowed_paths: Set[str]
) -> None:
    checked = 0
    for ref in refs:
        path = ref.get("path")
        if not path:
            continue
        assert path in allowed_paths, f"evidence path not inspected: {path}"
        if "start_line" not in ref or "end_line" not in ref:
            # File-presence evidence carries no line claim, so there is no
            # fabricated line number for empty files.
            continue
        lines = (root / Path(path)).read_text(encoding="utf-8").splitlines()
        start_line = int(ref["start_line"])
        end_line = int(ref["end_line"])
        assert 1 <= start_line <= len(lines), (path, start_line, len(lines))
        assert start_line <= end_line <= len(lines), (path, start_line, end_line)
        checked += 1
    assert checked > 0


class TestProjectDiscovery:
    def test_discovery_is_grounded_and_never_claims_installed_or_passing_tests(
        self, project
    ):
        root, _outside = project
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="discover"
        )
        assert result.success is True
        meta = result.metadata
        assert meta["action"] == "discover"
        assert "Python" in meta["project_types"]
        assert "pyproject.toml" in meta["manifests"]
        assert "tests/test_core.py" in meta["test_files"]
        assert "tests" in meta["test_directories"]
        assert ".env" not in meta["inspected_files"]
        assert meta["files_inspected"] == len(meta["inspected_files"])
        assert meta["truncated"] is False
        assert meta["partial"] is False

        frameworks = {item["value"]: item for item in meta["frameworks"]}
        assert "FastAPI" in frameworks
        fastapi = frameworks["FastAPI"]
        assert fastapi["basis"] == "static_analysis"
        assert fastapi["confidence"] == "high"
        assert "not proof of installation" in fastapi["note"]
        assert fastapi["evidence"][0]["path"] == "pyproject.toml"

        limitations = " ".join(meta["limitations"])
        assert "does not prove" in limitations
        assert "no test was executed" in limitations

        declared = [
            item
            for item in meta["findings"]
            if item["kind"] == "entry_point" and item["value"] == "demo"
        ]
        assert declared
        assert declared[0]["declared"] is True
        assert declared[0]["evidence"][0]["path"] == "pyproject.toml"

        refs = _collect_refs(meta)
        _assert_refs_grounded(root, refs, set(meta["inspected_files"]))
        assert "Files inspected:" in result.content

    def test_discovery_reports_truncation_as_incomplete(self, project):
        root, _outside = project
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="discover", max_files=2
        )
        assert result.success is True
        assert result.metadata["truncated"] is True
        assert result.metadata["partial"] is True
        assert result.metadata["files_inspected"] == 2
        assert "truncated" in result.content.lower()
        assert any(
            "max_files=2" in item for item in result.metadata["limitations"]
        )


class TestCodeGraph:
    def test_python_static_relationships_carry_real_lines(self, project):
        root, _outside = project
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="code_graph"
        )
        assert result.success is True
        meta = result.metadata
        assert meta["partial"] is False
        modules = {item["path"] for item in meta["modules"]}
        assert "src/demo/core.py" in modules
        assert "src/demo/cli.py" in modules

        definitions = {
            (item["path"], item["qualified_name"]): item
            for item in meta["definitions"]
        }
        greet = definitions[("src/demo/core.py", "greet")]
        assert greet["kind"] == "function"
        assert greet["line"] == 3
        assert greet["end_line"] == 4

        edges = {
            (edge["source"], edge["target"]): edge
            for edge in meta["import_edges"]
        }
        edge = edges[("src/demo/cli.py", "src/demo/core.py")]
        assert edge["line"] == 1
        assert edge["confidence"] == "high"
        assert edge["basis"] == "static_analysis"
        assert edge["evidence"][0]["path"] == "src/demo/cli.py"
        assert edge["evidence"][0]["start_line"] == 1

        refs = _collect_refs(meta)
        _assert_refs_grounded(root, refs, _disk_files(root))

    def test_malformed_python_is_reported_not_fatal(self, project):
        root, _outside = project
        (root / "broken.py").write_text(
            "def broken(:\n    pass\n", encoding="utf-8"
        )
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="code_graph"
        )
        assert result.success is True
        errors = {item["path"]: item for item in result.metadata["parse_errors"]}
        assert "broken.py" in errors
        assert errors["broken.py"]["kind"] == "syntax_error"
        assert errors["broken.py"]["line"] >= 1
        assert result.metadata["partial"] is True
        assert "broken.py" not in {
            module["path"] for module in result.metadata["modules"]
        }
        assert any(
            "could not be fully parsed" in item
            for item in result.metadata["limitations"]
        )

    def test_non_python_languages_report_limited_support(self, project):
        root, _outside = project
        web = root / "web"
        web.mkdir()
        (web / "app.ts").write_text(
            "export function run() { return 1; }\n", encoding="utf-8"
        )
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="code_graph"
        )
        assert result.success is True
        limited = {
            item["language"]: item
            for item in result.metadata["limited_support"]
        }
        assert "TypeScript" in limited
        assert limited["TypeScript"]["files"] == 1
        assert "web/app.ts" in limited["TypeScript"]["sample_paths"]
        assert "static relationship analysis supports Python only" in (
            limited["TypeScript"]["detail"]
        )
        assert all(
            module["path"].endswith(".py")
            for module in result.metadata["modules"]
        )
        assert any(
            "limited support" in item
            for item in result.metadata["limitations"]
        )

    def test_analysis_bounds_mark_result_partial(self, project):
        root, _outside = project
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="code_graph", max_files=1
        )
        assert result.success is True
        assert result.metadata["truncated"] is True
        assert result.metadata["partial"] is True
        assert "truncated" in result.content.lower()


class TestTraceability:
    def test_links_require_import_evidence_not_filename_similarity(self, project):
        root, _outside = project
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="traceability"
        )
        assert result.success is True
        meta = result.metadata
        links = {
            (item["implementation"], item["test"]): item
            for item in meta["links"]
        }
        key = ("src/demo/core.py", "tests/test_core.py")
        assert key in links
        link = links[key]
        assert link["confidence"] == "high"
        assert link["basis"] == "static_analysis"
        assert any(
            signal["kind"] == "import" and signal["line"] == 1
            for signal in link["signals"]
        )
        assert link["evidence"][0]["path"] == "tests/test_core.py"
        assert link["evidence"][0]["start_line"] == 1

        # A test whose filename resembles implementation code but which has no
        # import or reference in its actual content is never linked.
        assert (
            "src/demo/lookalike_widget.py",
            "tests/test_lookalike_widget.py",
        ) not in links
        assert all(
            not (
                item["implementation"].endswith("lookalike_widget.py")
                and item["test"].endswith("test_lookalike_widget.py")
            )
            for item in meta["links"]
        )
        assert meta["partial"] is False
        assert "by_implementation" in meta
        _assert_refs_grounded(root, _collect_refs(meta), _disk_files(root))

    def test_malformed_test_file_is_reported_without_guessing_links(self, project):
        root, _outside = project
        (root / "tests" / "test_broken.py").write_text(
            "def test_x(:\n    pass\n", encoding="utf-8"
        )
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="traceability"
        )
        assert result.success is True
        assert result.metadata["partial"] is True
        errors = {
            item["path"]: item for item in result.metadata["parse_errors"]
        }
        assert "tests/test_broken.py" in errors
        assert all(
            link["test"] != "tests/test_broken.py"
            for link in result.metadata["links"]
        )


class TestProjectMap:
    def test_map_is_computed_on_demand_and_refreshes_after_changes(self, project):
        root, _outside = project
        tool = WorkspaceAnalyzeTool(allowed_dirs=[str(root)])
        first = tool.execute(action="map")
        assert first.success is True
        meta = first.metadata
        assert meta["map_version"] == "project-map-v1"
        assert meta["persisted"] is False
        assert meta["refreshable"] is True
        assert meta["partial"] is False
        assert "src/demo/cli.py" in meta["generated_from"]["files"]
        components = {
            item["component"]: item for item in meta["components"]
        }
        assert "demo" in components
        assert "src/demo/core.py" in components["demo"]["files"]
        assert any(
            test["test"] == "tests/test_core.py"
            for test in components["demo"]["tests"]
        )
        _assert_refs_grounded(root, _collect_refs(meta), _disk_files(root))

        # Remove one source file and add another; the next map reflects both
        # and retains nothing from the removed file.
        (root / "src" / "demo" / "cli.py").unlink()
        (root / "src" / "demo" / "extra.py").write_text(
            "def extra():\n    return 2\n", encoding="utf-8"
        )
        second = tool.execute(action="map")
        assert second.success is True
        second_meta = second.metadata
        second_files = set(second_meta["generated_from"]["files"])
        assert "src/demo/cli.py" not in second_files
        assert "src/demo/extra.py" in second_files
        assert "src/demo/cli.py" not in repr(second_meta["components"])
        assert "src/demo/cli.py" not in repr(second_meta["important_modules"])
        assert "src/demo/cli.py" not in repr(second_meta["module_dependencies"])

    def test_revoked_authorization_blocks_map_without_cached_content(
        self, project
    ):
        root, _outside = project
        first = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="map"
        )
        assert first.success is True
        revoked = WorkspaceAnalyzeTool(allowed_dirs=[])
        blocked = revoked.execute(action="map")
        assert blocked.success is False
        assert blocked.metadata["blocked"] is True
        assert blocked.metadata["refusal"] == "workspace_access_denied"
        assert "components" not in blocked.metadata
        assert "generated_from" not in blocked.metadata


class TestInvestigation:
    def test_answer_is_grounded_in_inspected_files(self, project):
        root, _outside = project
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="investigate",
            question="Where is greet implemented and which tests cover it?",
        )
        assert result.success is True
        meta = result.metadata
        assert meta["partial"] is False
        assert meta["complete"] is True
        assert "greet" in meta["terms"]
        assert "src/demo/core.py" in meta["inspected_files"]
        assert any(
            hit["path"] == "src/demo/core.py" and hit["line"] == 3
            for hit in meta["matches"]
        )
        definitions = {
            (item["path"], item["qualified_name"])
            for item in meta["definitions"]
        }
        assert ("src/demo/core.py", "greet") in definitions
        assert any(
            link["implementation"] == "src/demo/core.py"
            and link["test"] == "tests/test_core.py"
            for link in meta["test_links"]
        )
        assert meta["evidence"]
        _assert_refs_grounded(
            root, meta["evidence"], set(meta["inspected_files"])
        )
        assert set(meta["key_files"]).issubset(set(meta["inspected_files"]))
        for hit in meta["matches"]:
            assert hit["path"] in meta["inspected_files"]

        answer = result.content
        assert "src/demo/core.py:3" in answer
        assert "tests/test_core.py" in answer
        assert "Observed facts" in answer
        assert "Static-analysis conclusions" in answer
        assert "Inferences" in answer
        assert "Unknowns" in answer
        assert "complete: yes" in answer

    def test_zero_match_investigation_stays_success_and_reports_unknowns(
        self, project
    ):
        root, _outside = project
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="investigate",
            question="zzzz_nonexistent_symbol_xyz",
        )
        assert result.success is True
        meta = result.metadata
        assert meta["matches"] == []
        assert meta["relevant_files"] == []
        assert meta["evidence"] == []
        assert meta["confidence"] == "low"
        assert meta["complete"] is True
        assert any(
            "No inspected file matched" in item for item in meta["unknowns"]
        )
        assert "No file line matched" in result.content
        assert "no implementation location is supported by evidence" in (
            result.content
        )

    def test_truncated_investigation_is_partial_and_never_looks_complete(
        self, project
    ):
        root, _outside = project
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="investigate", question="greet helper", max_files=1
        )
        assert result.success is True
        meta = result.metadata
        assert meta["search_truncated"] is True
        assert meta["partial"] is True
        assert meta["complete"] is False
        assert any(
            "max_files=1" in reason for reason in meta["truncation_reasons"]
        )
        assert "complete: no - investigation is partial" in result.content
        assert any(
            "stopped at max_files=1" in item for item in meta["limitations"]
        )
        assert any(
            "were not inspected" in item for item in meta["unknowns"]
        )

    def test_investigate_requires_a_question(self, project):
        root, _outside = project
        result = WorkspaceAnalyzeTool(allowed_dirs=[str(root)]).execute(
            action="investigate"
        )
        assert result.success is False
        assert result.metadata["failure_category"] == "invalid_argument"


class TestProjectIntelSecurityAndIntegration:
    def test_all_actions_are_read_only(self, project):
        root, outside = project
        before = _snapshot(root)
        outside_before = _snapshot(outside)
        tool = WorkspaceAnalyzeTool(allowed_dirs=[str(root)])
        for params in (
            {"action": "discover"},
            {"action": "code_graph"},
            {"action": "traceability"},
            {"action": "map"},
            {"action": "investigate", "question": "Where is greet implemented?"},
        ):
            result = tool.execute(**params)
            assert result.success is True, (params, result.content)
        assert _snapshot(root) == before
        assert _snapshot(outside) == outside_before

    def test_traversal_and_unknown_workspace_are_blocked(self, project):
        root, outside = project
        tool = WorkspaceAnalyzeTool(allowed_dirs=[str(root)])
        cases = (
            {"action": "discover", "path": "../outside"},
            {"action": "code_graph", "path": str(outside)},
            {"action": "map", "workspace_id": "ws-does-not-exist"},
            {"action": "investigate", "question": "secret", "path": "../outside"},
        )
        for params in cases:
            result = tool.execute(**params)
            assert result.success is False, params
            assert result.metadata["blocked"] is True, params
            assert (
                result.metadata["refusal"] == "workspace_access_denied"
            ), params
            serialized = result.content + json.dumps(
                result.metadata, default=str
            )
            assert "OUTSIDE_SECRET_TOKEN" not in serialized

    def test_multiple_workspaces_require_explicit_selection(
        self, project, tmp_path
    ):
        root, _outside = project
        other = tmp_path / "other"
        other.mkdir()
        (other / "pyproject.toml").write_text(
            "[project]\nname = 'other'\n", encoding="utf-8"
        )
        (other / "other_mod.py").write_text(
            "def other():\n    return 1\n", encoding="utf-8"
        )
        guard = WorkspaceGuard([str(root), str(other)])
        ids = {Path(entry.path): entry.id for entry in guard.workspaces}
        tool = WorkspaceAnalyzeTool(
            allowed_dirs=[str(root), str(other)]
        )
        ambiguous = tool.execute(action="discover", path=".")
        assert ambiguous.success is False
        assert ambiguous.metadata["denied_reason"] == "ambiguous_workspace"

        selected_root = tool.execute(
            action="discover", workspace_id=ids[root.resolve()], path="."
        )
        assert selected_root.success is True
        assert Path(selected_root.metadata["root"]) == root.resolve()
        assert "src/demo/core.py" in selected_root.metadata["inspected_files"]

        selected_other = tool.execute(
            action="discover", workspace_id=ids[other.resolve()], path="."
        )
        assert selected_other.success is True
        assert Path(selected_other.metadata["root"]) == other.resolve()
        assert (
            "src/demo/core.py"
            not in selected_other.metadata["inspected_files"]
        )

    def test_investigate_receipt_is_verified_and_linked_into_audit_chain(
        self, project, tmp_path
    ):
        root, _outside = project
        logger = AuditLogger(db_path=tmp_path / "audit.db")
        tool = WorkspaceAnalyzeTool(
            allowed_dirs=[str(root)], audit_logger=logger
        )
        executor = ToolExecutor([tool])
        try:
            result = executor.execute(
                ToolCall(
                    id="call-1",
                    name="workspace_analyze",
                    arguments=json.dumps(
                        {
                            "action": "investigate",
                            "question": "Where is greet implemented?",
                        }
                    ),
                )
            )
            rows = logger.query_workspace(limit=200)
            valid, broken = logger.verify_workspace_chain()
        finally:
            logger.close()

        assert result.success is True
        assert result.metadata["audit_status"] == "recorded"
        assert result.operation_receipt.execution_status == "succeeded"
        assert result.operation_receipt.verification_status == "verified"
        assert (
            result.verification.verifier
            == "workspace_analyze.state_read_back"
        )
        assert valid is True and broken is None

        completed = [
            row for row in rows if row.event == EVENT_ANALYZE_COMPLETED
        ]
        assert len(completed) == 1
        assert completed[0].tool == "workspace_analyze"
        assert completed[0].status == "success"
        assert completed[0].files_inspected == result.metadata["files_inspected"]
        links = [row for row in rows if row.event == EVENT_RECEIPT_LINKED]
        assert len(links) == 1
        assert links[0].receipt_id == result.operation_receipt.operation_id
        assert links[0].status == "succeeded"
        assert links[0].tool == "workspace_analyze"
