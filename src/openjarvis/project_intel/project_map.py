"""Work package D: a refreshable, bounded project map.

The map is computed on demand from the files currently visible under the
authorized workspace root(s); no persistent index or cache is kept.  Removing
a file or a workspace authorization therefore changes the next map -- stale
content cannot be retained.  Every node and edge points back to observed files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.project_intel.common import (
    CONFIDENCE_HIGH,
    CONFIDENCE_MEDIUM,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_FILE_BYTES,
    FACT_OBSERVED,
    MAX_EVIDENCE_REFS,
    evidence,
    scan_workspace,
)
from openjarvis.project_intel.code_graph import analyze_python
from openjarvis.project_intel.discovery import (
    CODE_LANGUAGES,
    LANGUAGE_BY_SUFFIX,
    _is_test_file,
    discover_project,
)
from openjarvis.project_intel.traceability import trace_tests

MAP_VERSION = "project-map-v1"


def _component_for_path(relative: str) -> str:
    parts = [part for part in Path(relative).parts if part not in (".", "")]
    if len(parts) > 1 and parts[0].lower() in {"src", "lib"}:
        parts = parts[1:]
    directories = parts[:-1]
    if not directories:
        return "."
    return "/".join(directories[:2])


def build_project_map(
    guard: Any,
    start: Path,
    *,
    max_files: int = DEFAULT_MAX_FILES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    discovery: Optional[Dict[str, Any]] = None,
    graph: Optional[Dict[str, Any]] = None,
    traceability: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a project map from currently authorized, observed files."""
    entries, scan_truncated, scan_skipped = scan_workspace(
        guard, start, max_files=max_files, max_depth=max_depth
    )
    files = [str(entry.get("path", "")) for entry in entries if entry.get("path")]
    if discovery is None:
        discovery = discover_project(
            guard,
            start,
            max_files=max_files,
            max_depth=max_depth,
            max_file_bytes=max_file_bytes,
        )
    if graph is None:
        graph = analyze_python(
            guard,
            start,
            files=files,
            max_files=max_files,
            max_depth=max_depth,
            max_file_bytes=max_file_bytes,
        )
    if traceability is None:
        traceability = trace_tests(
            guard,
            start,
            files=files,
            max_files=max_files,
            max_depth=max_depth,
            max_file_bytes=max_file_bytes,
        )

    source_files: List[str] = []
    for relative in sorted(files):
        if _is_test_file(relative):
            continue
        language = LANGUAGE_BY_SUFFIX.get(Path(relative).suffix.lower())
        if language in CODE_LANGUAGES:
            source_files.append(relative)

    definitions_by_path: Dict[str, List[Dict[str, Any]]] = {}
    for item in graph.get("definitions", []):
        definitions_by_path.setdefault(item["path"], []).append(item)
    edge_list = list(graph.get("import_edges", []))
    edges_by_source: Dict[str, List[Dict[str, Any]]] = {}
    for edge in edge_list:
        edges_by_source.setdefault(edge["source"], []).append(edge)

    files_by_component: Dict[str, List[str]] = {}
    for relative in source_files:
        files_by_component.setdefault(_component_for_path(relative), []).append(relative)

    links_by_impl: Dict[str, List[Dict[str, Any]]] = traceability.get(
        "by_implementation", {}
    )
    component_tests: Dict[str, Dict[str, str]] = {}
    for impl_path, test_items in links_by_impl.items():
        component = _component_for_path(impl_path)
        bucket = component_tests.setdefault(component, {})
        for item in test_items:
            test_path = item.get("test", "")
            confidence = item.get("confidence", CONFIDENCE_MEDIUM)
            previous = bucket.get(test_path)
            if previous is None or confidence == CONFIDENCE_HIGH:
                bucket[test_path] = confidence

    components: List[Dict[str, Any]] = []
    for component, component_files in sorted(files_by_component.items()):
        symbol_total = sum(len(definitions_by_path.get(path, [])) for path in component_files)
        key_modules: List[Dict[str, Any]] = []
        for path in sorted(
            component_files,
            key=lambda item: (
                -len(definitions_by_path.get(item, [])),
                item,
            ),
        )[:6]:
            symbols = definitions_by_path.get(path, [])
            key_modules.append(
                {
                    "path": path,
                    "symbol_count": len(symbols),
                    "classes": [
                        item["name"] for item in symbols if item["kind"] == "class"
                    ][:10],
                    "functions": [
                        item["name"] for item in symbols if item["kind"] == "function"
                    ][:10],
                    "evidence": [evidence(path, kind=FACT_OBSERVED)],
                }
            )
        dependencies: List[str] = []
        for path in component_files:
            for edge in edges_by_source.get(path, []):
                target_component = _component_for_path(edge["target"])
                if target_component != component and target_component not in dependencies:
                    dependencies.append(target_component)
        tests = [
            {"test": test_path, "confidence": confidence}
            for test_path, confidence in sorted(
                component_tests.get(component, {}).items()
            )
        ]
        entry_points = [
            item
            for item in discovery.get("entry_points", [])
            if _component_for_path(item) == component
            or any(item == path for path in component_files)
            or item in component
        ]
        components.append(
            {
                "component": component,
                "files": component_files,
                "file_count": len(component_files),
                "symbol_count": symbol_total,
                "key_modules": key_modules,
                "dependencies": sorted(dependencies),
                "tests": tests[:40],
                "entry_points": sorted(set(entry_points))[:20],
                "evidence": [
                    evidence(path, kind=FACT_OBSERVED)
                    for path in component_files[:4]
                ],
                "confidence": CONFIDENCE_HIGH,
                "basis": FACT_OBSERVED,
            }
        )
    components.sort(key=lambda item: (-item["file_count"], item["component"]))

    important_modules: List[Dict[str, Any]] = []
    for path in sorted(
        (item["path"] for item in graph.get("modules", [])),
        key=lambda item: (
            -(
                len(definitions_by_path.get(item, []))
                + len(edges_by_source.get(item, []))
            ),
            item,
        ),
    )[:20]:
        symbols = definitions_by_path.get(path, [])
        important_modules.append(
            {
                "path": path,
                "symbol_count": len(symbols),
                "imports_out": len(edges_by_source.get(path, [])),
                "symbols": [
                    {
                        "name": item["qualified_name"],
                        "kind": item["kind"],
                        "line": item["line"],
                    }
                    for item in symbols[:15]
                ],
                "evidence": [evidence(path, kind=FACT_OBSERVED)],
            }
        )

    module_dependencies = [
        {
            "source": edge["source"],
            "target": edge["target"],
            "kind": edge.get("kind", "import"),
            "line": edge.get("line", 0),
            "confidence": edge.get("confidence", CONFIDENCE_HIGH),
            "basis": edge.get("basis", "static_analysis"),
            "evidence": edge.get("evidence", []),
        }
        for edge in edge_list[:300]
    ]
    component_dependencies: List[Dict[str, Any]] = []
    seen_pairs: set[Tuple[str, str]] = set()
    for edge in edge_list:
        source_component = _component_for_path(edge["source"])
        target_component = _component_for_path(edge["target"])
        pair = (source_component, target_component)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        component_dependencies.append(
            {
                "source": source_component,
                "target": target_component,
                "example_source": edge["source"],
                "example_target": edge["target"],
                "example_line": edge.get("line", 0),
                "evidence": edge.get("evidence", []),
                "confidence": CONFIDENCE_HIGH,
                "basis": "static_analysis",
            }
        )
    component_dependencies = component_dependencies[:200]

    registration_by_path: Dict[str, List[Dict[str, Any]]] = {}
    for item in graph.get("registrations", []):
        registration_by_path.setdefault(item.get("path", ""), []).append(item)
    cli_by_path: Dict[str, List[Dict[str, Any]]] = {}
    for item in graph.get("cli_entry_points", []):
        cli_by_path.setdefault(item.get("path", ""), []).append(item)
    entry_paths: List[str] = []
    for item in discovery.get("entry_points", []):
        if item in files or item in source_files:
            entry_paths.append(item)
    for item in cli_by_path:
        if item not in entry_paths:
            entry_paths.append(item)
    for item in registration_by_path:
        if item not in entry_paths and len(entry_paths) < 30:
            entry_paths.append(item)
    execution_flows: List[Dict[str, Any]] = []
    for entry_path in entry_paths[:30]:
        registrations = [
            {
                "name": item.get("name", ""),
                "target": item.get("target", ""),
                "kind": item.get("kind", ""),
                "line": item.get("line", 0),
            }
            for item in registration_by_path.get(entry_path, [])[:20]
        ]
        cli_flags = [
            {"kind": item.get("kind", ""), "line": item.get("line", 0)}
            for item in cli_by_path.get(entry_path, [])[:10]
        ]
        imports_out = [
            {"target": edge["target"], "line": edge.get("line", 0)}
            for edge in edges_by_source.get(entry_path, [])[:20]
        ]
        execution_flows.append(
            {
                "entry": entry_path,
                "evidence": [evidence(entry_path, kind=FACT_OBSERVED)],
                "cli_flags": cli_flags,
                "registrations": registrations,
                "imports_out": imports_out,
                "note": "Static flow only; calls are not traced dynamically.",
            }
        )

    configuration_boundaries: List[Dict[str, Any]] = [
        {
            "path": path,
            "kind": "config_file",
            "evidence": [evidence(path, kind=FACT_OBSERVED)],
            "confidence": CONFIDENCE_HIGH,
            "basis": FACT_OBSERVED,
        }
        for path in discovery.get("config_files", [])[:80]
    ] + [
        {
            "path": path,
            "kind": "manifest",
            "evidence": [evidence(path, kind=FACT_OBSERVED)],
            "confidence": CONFIDENCE_HIGH,
            "basis": FACT_OBSERVED,
        }
        for path in discovery.get("manifests", [])[:40]
    ] + [
        {
            "path": item.get("path", ""),
            "kind": item.get("kind", "config_reference"),
            "value": item.get("value", ""),
            "line": item.get("line", 0),
            "evidence": [
                evidence(item.get("path", ""), item.get("line", 1), kind="static_analysis")
            ],
            "confidence": CONFIDENCE_MEDIUM,
            "basis": "static_analysis",
        }
        for item in graph.get("config_references", [])[:80]
    ]

    limitations = list(
        dict.fromkeys(
            list(discovery.get("limitations", []))
            + list(graph.get("limitations", []))
            + list(traceability.get("limitations", []))
            + [
                "The project map is computed on demand from currently authorized "
                "files; it is not persisted or cached between calls."
            ]
        )
    )
    partial = bool(
        scan_truncated
        or discovery.get("partial")
        or graph.get("partial")
        or traceability.get("partial")
    )
    return {
        "map_version": MAP_VERSION,
        "root": str(start),
        "refreshable": True,
        "persisted": False,
        "generated_from": {
            "files": files[:max_files],
            "file_count": len(files),
            "files_skipped": int(scan_skipped),
            "truncated": bool(scan_truncated),
        },
        "files_inspected": len(files),
        "files_skipped": int(scan_skipped),
        "truncated": bool(scan_truncated),
        "partial": partial,
        "components": components[:60],
        "important_modules": important_modules,
        "entry_points": discovery.get("entry_points", [])[:60],
        "execution_flows": execution_flows,
        "module_dependencies": module_dependencies,
        "component_dependencies": component_dependencies,
        "configuration_boundaries": configuration_boundaries[:160],
        "test_coverage_locations": {
            "test_directories": discovery.get("test_directories", []),
            "test_file_count": len(discovery.get("test_files", [])),
            "by_component": {
                component: [
                    {"test": test_path, "confidence": confidence}
                    for test_path, confidence in sorted(tests.items())
                ][:30]
                for component, tests in sorted(component_tests.items())[:60]
            },
            "note": "Locations are observed test paths linked by static evidence; "
            "no test was executed.",
        },
        "project_types": discovery.get("project_types", []),
        "languages": [
            {"language": item["language"], "files": item["files"]}
            for item in discovery.get("languages", [])
        ],
        "limitations": limitations,
    }


__all__ = ["MAP_VERSION", "build_project_map"]
