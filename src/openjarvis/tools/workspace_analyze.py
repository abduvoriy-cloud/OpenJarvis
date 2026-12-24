"""Evidence-backed project discovery, code analysis, and investigation tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.project_intel.code_graph import analyze_python
from openjarvis.project_intel.common import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_FILE_BYTES,
    MAX_FILE_BYTES_LIMIT,
    scan_workspace,
)
from openjarvis.project_intel.discovery import discover_project
from openjarvis.project_intel.investigation import investigate
from openjarvis.project_intel.project_map import build_project_map
from openjarvis.project_intel.traceability import trace_tests
from openjarvis.security.workspace_audit import EVENT_ANALYZE_COMPLETED, EVENT_FAILED
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools._workspace import (
    AccessDenied,
    MAX_WALK_DEPTH_LIMIT,
    WorkspaceAuditContext,
    WorkspaceGuard,
    _clamp_int,
    denied_tool_result,
)

_MAX_ANALYSIS_FILES_DEFAULT = DEFAULT_MAX_FILES
_MAX_ANALYSIS_FILES_LIMIT = 10000

_ACTIONS = ("discover", "code_graph", "traceability", "map", "investigate")


@ToolRegistry.register("workspace_analyze")
class WorkspaceAnalyzeTool(BaseTool):
    """Discover and investigate an authorized workspace using observed files."""

    tool_id = "workspace_analyze"

    def __init__(
        self,
        allowed_dirs: Optional[List[str]] = None,
        audit_logger: Any = None,
    ) -> None:
        self._guard = WorkspaceGuard(allowed_dirs)
        self._audit_logger = audit_logger

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="workspace_analyze",
            required_capabilities=["file:read"],
            description=(
                "Analyze an authorized workspace directory using actual observed "
                "files. Actions: 'discover' (project structure, manifests, "
                "entry points, tests, docs), 'code_graph' (bounded Python AST "
                "imports, classes, functions, registrations), 'traceability' "
                "(evidence-backed test-to-implementation links), 'map' "
                "(refreshable component map), 'investigate' (answer a question "
                "with cited file paths and line ranges). Read-only; every "
                "conclusion is grounded in inspected files."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(_ACTIONS),
                        "description": (
                            "Project intelligence action (default: discover)."
                        ),
                    },
                    "question": {
                        "type": "string",
                        "description": (
                            "Technical question for action='investigate'. "
                            "Answers cite actual inspected file paths and lines."
                        ),
                    },
                    "path": {
                        "type": "string",
                        "description": (
                            "Directory inside an authorized workspace root; "
                            "omit to analyze the single authorized root. When "
                            "several workspaces are authorized, pass "
                            "workspace_id to choose one."
                        ),
                    },
                    "workspace_id": {
                        "type": "string",
                        "description": (
                            "Explicit authorized workspace id (see "
                            "'jarvis workspace list'). Required to analyze a "
                            "root when several workspaces are authorized."
                        ),
                    },
                    "max_files": {
                        "type": "integer",
                        "description": (
                            f"Maximum files to inspect (default: "
                            f"{_MAX_ANALYSIS_FILES_DEFAULT}, max: "
                            f"{_MAX_ANALYSIS_FILES_LIMIT})."
                        ),
                    },
                    "max_depth": {
                        "type": "integer",
                        "description": (
                            f"Maximum traversal depth (default: "
                            f"{DEFAULT_MAX_DEPTH}, max: {MAX_WALK_DEPTH_LIMIT})."
                        ),
                    },
                    "max_file_bytes": {
                        "type": "integer",
                        "description": (
                            f"Maximum bytes read per file (default: "
                            f"{DEFAULT_MAX_FILE_BYTES}, max: "
                            f"{MAX_FILE_BYTES_LIMIT})."
                        ),
                    },
                },
            },
            category="filesystem",
        )

    @staticmethod
    def _discover_report(
        discovery: dict,
        start: Path,
        top_level_dirs: List[str],
    ) -> dict:
        files_inspected = int(discovery.get("files_inspected", 0))
        languages = [
            {"language": item["language"], "files": item["files"]}
            for item in discovery.get("languages", [])
        ]
        manifests = list(discovery.get("manifests", []))
        entry_points = list(discovery.get("entry_points", []))
        test_files = list(discovery.get("test_files", []))
        test_directories = list(discovery.get("test_directories", []))
        truncated = bool(discovery.get("truncated", False))
        report = {
            "action": "discover",
            "root": str(start),
            "files_inspected": files_inspected,
            "files_skipped": discovery.get("files_skipped", 0),
            "truncated": truncated,
            "partial": bool(discovery.get("partial", truncated)),
            "project_types": list(discovery.get("project_types", [])),
            "languages": languages,
            "manifests": manifests,
            "entry_points": entry_points,
            "test_files": test_files,
            "test_directories": test_directories,
            "top_level_dirs": top_level_dirs,
            "frameworks": discovery.get("frameworks", []),
            "package_managers": discovery.get("package_managers", []),
            "config_files": discovery.get("config_files", []),
            "source_directories": discovery.get("source_directories", []),
            "documentation": discovery.get("documentation", []),
            "architecture_docs": discovery.get("architecture_docs", []),
            "scripts": discovery.get("scripts", []),
            "package_scripts": discovery.get("package_scripts", []),
            "findings": discovery.get("findings", []),
            "limitations": discovery.get("limitations", []),
            "evidence": {
                "manifests": manifests[:25],
                "entry_points": entry_points[:25],
                "test_files": test_files[:25],
                "test_directories": test_directories[:25],
                "top_level_directories": top_level_dirs[:50],
            },
            "inspected_files": discovery.get("inspected_files", [])[:files_inspected],
        }
        return report

    def execute(self, **params: Any) -> ToolResult:
        ctx = WorkspaceAuditContext(
            self._guard, "workspace_analyze", audit_logger=self._audit_logger
        )
        requested = params.get("path")
        workspace_id = params.get("workspace_id")
        action = str(params.get("action") or "discover").strip().lower()
        try:
            start = self._guard.resolve(
                requested,
                default_to_root=True,
                label="path",
                workspace_id=workspace_id,
                audit=ctx,
            )
            max_files = _clamp_int(
                params.get("max_files"),
                default=_MAX_ANALYSIS_FILES_DEFAULT,
                minimum=1,
                maximum=_MAX_ANALYSIS_FILES_LIMIT,
                name="max_files",
            )
            max_depth = _clamp_int(
                params.get("max_depth"),
                default=DEFAULT_MAX_DEPTH,
                minimum=0,
                maximum=MAX_WALK_DEPTH_LIMIT,
                name="max_depth",
            )
            max_file_bytes = _clamp_int(
                params.get("max_file_bytes"),
                default=DEFAULT_MAX_FILE_BYTES,
                minimum=1,
                maximum=MAX_FILE_BYTES_LIMIT,
                name="max_file_bytes",
            )
            if action not in _ACTIONS:
                return self._failed(
                    ctx,
                    "action must be one of: " + ", ".join(_ACTIONS),
                    "invalid_argument",
                )
            if not start.exists():
                return self._failed(
                    ctx,
                    f"Path not found: {requested or '.'}",
                    "not_found",
                )
            if not start.is_dir():
                return self._failed(
                    ctx,
                    f"Not a directory: {requested or '.'}",
                    "invalid_target",
                )

            top_entries, _list_truncated, _skipped = self._guard.list_directory(
                start, recursive=False, max_entries=500
            )
            top_level_dirs = sorted(
                entry["path"]
                for entry in top_entries
                if entry["type"] == "directory"
            )

            if action == "discover":
                discovery = discover_project(
                    self._guard,
                    start,
                    max_files=max_files,
                    max_depth=max_depth,
                    max_file_bytes=max_file_bytes,
                )
                report = self._discover_report(discovery, start, top_level_dirs)
                report["workspace_id"] = ctx.workspace_id
                report["workspace_root_id"] = ctx.root_id
                report["max_files"] = max_files
                report["max_depth"] = max_depth
                report["max_file_bytes"] = max_file_bytes
                content = self._discover_content(
                    start, report, discovery, max_files
                )
                result = ToolResult(
                    tool_name="workspace_analyze",
                    content=content,
                    success=True,
                    metadata=report,
                )
                return ctx.finalize(
                    result,
                    event=EVENT_ANALYZE_COMPLETED,
                    status="partial" if report["truncated"] else "success",
                    truncated=report["truncated"],
                    files_inspected=report["files_inspected"],
                    results_returned=report["files_inspected"],
                )

            if action == "code_graph":
                graph = analyze_python(
                    self._guard,
                    start,
                    max_files=max_files,
                    max_depth=max_depth,
                    max_file_bytes=max_file_bytes,
                )
                report = dict(graph)
                report.update(
                    {
                        "action": "code_graph",
                        "workspace_id": ctx.workspace_id,
                        "workspace_root_id": ctx.root_id,
                        "max_files": max_files,
                        "max_depth": max_depth,
                        "max_file_bytes": max_file_bytes,
                        "files_inspected": graph.get("files_analyzed", 0),
                    }
                )
                lines = [
                    f"Code relationship analysis: {start}",
                    f"Python files seen: {graph.get('python_files_seen', 0)}; "
                    f"parsed: {graph.get('files_analyzed', 0)}",
                    f"Definitions: {len(graph.get('definitions', []))} "
                    f"(classes={len(graph.get('classes', []))}, "
                    f"functions={len(graph.get('functions', []))})",
                    f"Internal import edges: {len(graph.get('import_edges', []))}",
                    f"Registrations/commands: {len(graph.get('registrations', []))}",
                    f"Parse errors: {len(graph.get('parse_errors', []))}",
                    f"Static call edges (unresolved): {len(graph.get('calls', []))}",
                ]
                if graph.get("limited_support"):
                    lines.append(
                        "Limited support (inventory only): "
                        + ", ".join(
                            f"{item['language']} ({item['files']})"
                            for item in graph["limited_support"]
                        )
                    )
                for item in graph.get("limitations", [])[:6]:
                    lines.append(f"Limitation: {item}")
                result = ToolResult(
                    tool_name="workspace_analyze",
                    content="\n".join(lines),
                    success=True,
                    metadata=report,
                )
                return ctx.finalize(
                    result,
                    event=EVENT_ANALYZE_COMPLETED,
                    status="partial" if report.get("partial") else "success",
                    truncated=bool(report.get("truncated")),
                    files_inspected=int(report.get("files_inspected", 0)),
                    results_returned=len(graph.get("import_edges", [])),
                )

            if action == "traceability":
                trace = trace_tests(
                    self._guard,
                    start,
                    max_files=max_files,
                    max_depth=max_depth,
                    max_file_bytes=max_file_bytes,
                )
                report = dict(trace)
                report.update(
                    {
                        "action": "traceability",
                        "workspace_id": ctx.workspace_id,
                        "workspace_root_id": ctx.root_id,
                        "max_files": max_files,
                        "max_depth": max_depth,
                        "max_file_bytes": max_file_bytes,
                    }
                )
                lines = [
                    f"Test traceability: {start}",
                    f"Test files: {len(trace.get('test_files', []))}; "
                    f"implementation files: {len(trace.get('implementation_files', []))}; "
                    f"links: {len(trace.get('links', []))}",
                ]
                if not trace.get("links"):
                    lines.append(
                        "No evidence-backed test-to-implementation links were found "
                        "in the inspected files."
                    )
                for link in trace.get("links", [])[:15]:
                    signal = ", ".join(
                        f"{item['kind']}@{item['line']}"
                        for item in link.get("signals", [])[:3]
                    )
                    lines.append(
                        f"  - {link['test']} -> {link['implementation']} "
                        f"({link['confidence']}; {signal})"
                    )
                for item in trace.get("limitations", [])[:6]:
                    lines.append(f"Limitation: {item}")
                result = ToolResult(
                    tool_name="workspace_analyze",
                    content="\n".join(lines),
                    success=True,
                    metadata=report,
                )
                return ctx.finalize(
                    result,
                    event=EVENT_ANALYZE_COMPLETED,
                    status="partial" if trace.get("partial") else "success",
                    truncated=bool(trace.get("truncated")),
                    files_inspected=int(trace.get("files_inspected", 0)),
                    results_returned=len(trace.get("links", [])),
                )

            if action == "map":
                project_map = build_project_map(
                    self._guard,
                    start,
                    max_files=max_files,
                    max_depth=max_depth,
                    max_file_bytes=max_file_bytes,
                )
                report = dict(project_map)
                report.update(
                    {
                        "action": "map",
                        "workspace_id": ctx.workspace_id,
                        "workspace_root_id": ctx.root_id,
                        "max_files": max_files,
                        "max_depth": max_depth,
                        "max_file_bytes": max_file_bytes,
                    }
                )
                lines = [
                    f"Project map: {start} (computed on demand; not persisted)",
                    f"Files inspected: {project_map.get('files_inspected', 0)}",
                    f"Components: {len(project_map.get('components', []))}",
                ]
                for component in project_map.get("components", [])[:12]:
                    lines.append(
                        f"  - {component['component']}: "
                        f"{component['file_count']} source file(s), "
                        f"{component['symbol_count']} symbol(s), "
                        f"tests linked={len(component.get('tests', []))}"
                    )
                lines.append(
                    f"Entry points observed: {len(project_map.get('entry_points', []))}; "
                    f"dependencies: {len(project_map.get('module_dependencies', []))}; "
                    f"test locations: {project_map.get('test_coverage_locations', {}).get('test_file_count', 0)} file(s)"
                )
                if project_map.get("partial"):
                    lines.append(
                        "Map is partial: traversal or analysis bounds were reached."
                    )
                result = ToolResult(
                    tool_name="workspace_analyze",
                    content="\n".join(lines),
                    success=True,
                    metadata=report,
                )
                return ctx.finalize(
                    result,
                    event=EVENT_ANALYZE_COMPLETED,
                    status="partial" if project_map.get("partial") else "success",
                    truncated=bool(project_map.get("truncated")),
                    files_inspected=int(project_map.get("files_inspected", 0)),
                    results_returned=len(project_map.get("components", [])),
                )

            # action == "investigate"
            question = params.get("question")
            if not isinstance(question, str) or not question.strip():
                return self._failed(
                    ctx,
                    "A non-empty question is required for action='investigate'.",
                    "invalid_argument",
                )
            finding_report = investigate(
                self._guard,
                start,
                question,
                max_files=max_files,
                max_depth=max_depth,
                max_file_bytes=max_file_bytes,
            )
            report = dict(finding_report)
            report.update(
                {
                    "action": "investigate",
                    "workspace_id": ctx.workspace_id,
                    "workspace_root_id": ctx.root_id,
                    "max_files": max_files,
                    "max_depth": max_depth,
                    "max_file_bytes": max_file_bytes,
                }
            )
            result = ToolResult(
                tool_name="workspace_analyze",
                content=finding_report["answer"],
                success=True,
                metadata=report,
            )
            return ctx.finalize(
                result,
                event=EVENT_ANALYZE_COMPLETED,
                status="partial" if finding_report.get("partial") else "success",
                truncated=bool(finding_report.get("search_truncated")),
                files_inspected=int(finding_report.get("files_inspected", 0)),
                results_returned=len(finding_report.get("matches", [])),
            )
        except AccessDenied as exc:
            return denied_tool_result("workspace_analyze", requested, exc, audit=ctx)
        except OSError as exc:
            return self._failed(ctx, f"Workspace analysis failed: {exc}", "io_error")

    def _failed(
        self, ctx: WorkspaceAuditContext, content: str, category: str
    ) -> ToolResult:
        return ctx.finalize(
            ToolResult(
                tool_name="workspace_analyze",
                content=content,
                success=False,
                metadata={"failure_category": category},
            ),
            event=EVENT_FAILED,
            status="failed",
        )

    def _discover_content(
        self,
        start: Path,
        report: dict,
        discovery: dict,
        max_files: int,
    ) -> str:
        project_types = report["project_types"]
        language_ranking = report["languages"]
        lines = [
            f"Workspace analysis: {start}",
            f"Files inspected: {report['files_inspected']}"
            + (" (truncated at max_files)" if report["truncated"] else ""),
            "Project types observed: "
            + (
                ", ".join(project_types)
                if project_types
                else "unknown (no recognized manifest observed)"
            ),
            "Languages observed: "
            + (
                ", ".join(
                    f"{item['language']} ({item['files']})"
                    for item in language_ranking
                )
                if language_ranking
                else "none recognized"
            ),
            "Manifests/config observed: "
            + (", ".join(report["manifests"]) if report["manifests"] else "none observed"),
            "Frameworks declared in manifests: "
            + (
                ", ".join(item["value"] for item in report.get("frameworks", []))
                if report.get("frameworks")
                else "none observed"
            ),
            "Package managers observed: "
            + (
                ", ".join(item["value"] for item in report.get("package_managers", []))
                if report.get("package_managers")
                else "none observed"
            ),
            "Configuration files observed: "
            + (
                ", ".join(report.get("config_files", [])[:20])
                if report.get("config_files")
                else "none observed"
            ),
            "Entry points observed: "
            + (", ".join(report["entry_points"]) if report["entry_points"] else "none observed"),
            "Tests observed: "
            + (
                f"{len(report['test_files'])} file(s)"
                + (
                    f" in {', '.join(report['test_directories'])}"
                    if report["test_directories"]
                    else ""
                )
                if report["test_files"]
                else "none observed"
            ),
            "Documentation observed: "
            + (
                ", ".join(report.get("documentation", [])[:20])
                if report.get("documentation")
                else "none observed"
            ),
            "Architecture documentation observed: "
            + (
                ", ".join(report.get("architecture_docs", [])[:20])
                if report.get("architecture_docs")
                else "none observed"
            ),
            "Top-level directories observed: "
            + (", ".join(report["top_level_dirs"]) if report["top_level_dirs"] else "none observed"),
            "Evidence is limited to the entries actually observed inside the "
            "authorized workspace; no files were modified.",
        ]
        for item in discovery.get("limitations", [])[:5]:
            lines.append(f"Limitation: {item}")
        if report["truncated"]:
            lines.append(
                "Analysis is incomplete: traversal stopped at max_files="
                f"{max_files}."
            )
        return "\n".join(lines)

    def _verify_with_context(
        self,
        params: dict[str, Any],
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Re-observe the workspace and compare the report's grounded claims."""
        matched = False
        try:
            metadata = result.metadata if isinstance(result.metadata, dict) else {}
            action = str(metadata.get("action") or "discover")
            requested = params.get("path")
            workspace_id = params.get("workspace_id")
            start = self._guard.resolve(
                requested,
                default_to_root=True,
                label="path",
                workspace_id=workspace_id,
            )
            claimed_root = metadata.get("root")
            if isinstance(claimed_root, str) and claimed_root:
                if Path(claimed_root).resolve(strict=False) != start.resolve(
                    strict=False
                ):
                    return VerificationResult(
                        status=VerificationStatus.VERIFICATION_FAILED,
                        verifier="workspace_analyze.state_read_back",
                        evidence={"state_read_back_matched": False},
                    )
            max_files = metadata.get("max_files", _MAX_ANALYSIS_FILES_DEFAULT)
            max_depth = metadata.get("max_depth", DEFAULT_MAX_DEPTH)
            if (
                isinstance(max_files, bool)
                or not isinstance(max_files, int)
                or isinstance(max_depth, bool)
                or not isinstance(max_depth, int)
            ):
                return VerificationResult(
                    status=VerificationStatus.VERIFICATION_FAILED,
                    verifier="workspace_analyze.state_read_back",
                    evidence={"state_read_back_matched": False},
                )
            fresh_entries, fresh_truncated, _skipped = scan_workspace(
                self._guard, start, max_files=max_files, max_depth=max_depth
            )
            fresh_paths = [str(entry.get("path", "")) for entry in fresh_entries]
            fresh_set = set(fresh_paths)

            if action == "discover":
                reported = [str(item) for item in metadata.get("inspected_files", [])]
                manifests = [str(item) for item in metadata.get("manifests", [])]
                tests = [str(item) for item in metadata.get("test_files", [])]
                matched = (
                    reported == fresh_paths
                    and int(metadata.get("files_inspected", -1)) == len(reported)
                    and bool(metadata.get("truncated")) == bool(fresh_truncated)
                    and all(path in fresh_set for path in manifests)
                    and all(path in fresh_set for path in tests)
                )
            elif action == "code_graph":
                modules = [
                    str(item.get("path", ""))
                    for item in metadata.get("modules", [])
                    if isinstance(item, dict)
                ]
                definitions = metadata.get("definitions", [])
                edges = metadata.get("import_edges", [])
                matched = (
                    all(path in fresh_set for path in modules)
                    and int(metadata.get("files_analyzed", -1)) == len(modules)
                    and all(
                        str(item.get("path", "")) in set(modules)
                        for item in definitions
                        if isinstance(item, dict)
                    )
                    and all(
                        str(edge.get("source", "")) in fresh_set
                        and str(edge.get("target", "")) in fresh_set
                        for edge in edges
                        if isinstance(edge, dict)
                    )
                )
            elif action == "traceability":
                impl = {str(item) for item in metadata.get("implementation_files", [])}
                tests = {str(item) for item in metadata.get("test_files", [])}
                links = metadata.get("links", [])
                matched = (
                    impl.issubset(fresh_set)
                    and tests.issubset(fresh_set)
                    and not (impl & tests)
                    and all(
                        str(link.get("implementation", "")) in impl
                        and str(link.get("test", "")) in tests
                        for link in links
                        if isinstance(link, dict)
                    )
                )
            elif action == "map":
                generated = metadata.get("generated_from", {})
                files = [str(item) for item in generated.get("files", [])]
                components = metadata.get("components", [])
                matched = (
                    isinstance(generated, dict)
                    and files == fresh_paths
                    and int(metadata.get("files_inspected", -1)) == len(files)
                    and bool(generated.get("truncated")) == bool(fresh_truncated)
                    and metadata.get("persisted") is False
                    and metadata.get("refreshable") is True
                    and all(
                        str(path) in fresh_set
                        for component in components
                        if isinstance(component, dict)
                        for path in component.get("files", [])
                    )
                )
            elif action == "investigate":
                inspected = [str(item) for item in metadata.get("inspected_files", [])]
                inspected_set = set(inspected)
                matches = metadata.get("matches", [])
                evidence_refs = metadata.get("evidence", [])
                key_files = [str(item) for item in metadata.get("key_files", [])]
                matched = (
                    int(metadata.get("files_inspected", -1)) == len(inspected)
                    and inspected_set.issubset(fresh_set)
                    and all(path in inspected_set for path in key_files)
                    and all(
                        str(hit.get("path", "")) in inspected_set
                        for hit in matches
                        if isinstance(hit, dict)
                    )
                    and all(
                        str(ref.get("path", "")) in inspected_set
                        for ref in evidence_refs
                        if isinstance(ref, dict)
                    )
                )
            else:
                matched = False
        except (AccessDenied, OSError, ValueError, TypeError):
            matched = False
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="workspace_analyze.state_read_back",
            evidence={"state_read_back_matched": matched},
        )


_register_builtin_verifier_safely(
    WorkspaceAnalyzeTool,
    "_verify_with_context",
    "workspace_analyze.state_read_back",
)


__all__ = ["WorkspaceAnalyzeTool"]
