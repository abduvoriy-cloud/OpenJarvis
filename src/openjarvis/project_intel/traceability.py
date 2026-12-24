"""Work package E: evidence-backed test-to-implementation traceability.

Connections are derived only from actual test content: resolved import
statements and explicit source/module references in test files.  A test file
whose name resembles an implementation file is never linked on that basis.
Python tests are parsed with :mod:`ast`; other languages get regex-level
support and are marked as limited.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from openjarvis.project_intel.common import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_FILE_BYTES,
    FACT_STATIC,
    MAX_EVIDENCE_REFS,
    evidence,
    read_text_bounded,
    scan_workspace,
)
from openjarvis.project_intel.code_graph import (
    _build_module_index,
    _internal_targets_for_import,
    _module_names_for_path,
)
from openjarvis.project_intel.discovery import CODE_LANGUAGES, LANGUAGE_BY_SUFFIX, _is_test_file

_CONFIDENCE_RANK = {
    CONFIDENCE_HIGH: 3,
    CONFIDENCE_MEDIUM: 2,
    CONFIDENCE_LOW: 1,
}


def _test_imports_python(tree: ast.AST) -> List[Dict[str, Any]]:
    imports: List[Dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(
                    {
                        "kind": "import",
                        "module": alias.name,
                        "names": [],
                        "level": 0,
                        "line": int(getattr(node, "lineno", 0) or 0),
                    }
                )
        elif isinstance(node, ast.ImportFrom):
            imports.append(
                {
                    "kind": "from",
                    "module": node.module or "",
                    "names": [alias.name for alias in node.names],
                    "level": int(node.level or 0),
                    "line": int(getattr(node, "lineno", 0) or 0),
                }
            )
    return imports


def _string_constants_python(tree: ast.AST) -> List[Tuple[str, int]]:
    out: List[Tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            if 4 <= len(value) <= 240 and "\n" not in value:
                out.append((value, int(getattr(node, "lineno", 0) or 0)))
                if len(out) >= 500:
                    break
    return out


def _test_definitions_python(tree: ast.AST) -> List[Dict[str, Any]]:
    definitions: List[Dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            definitions.append(
                {"name": node.name, "line": int(getattr(node, "lineno", 0) or 0), "kind": "function"}
            )
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            definitions.append(
                {"name": node.name, "line": int(getattr(node, "lineno", 0) or 0), "kind": "class"}
            )
    definitions.sort(key=lambda item: (item["line"], item["name"]))
    return definitions[:200]


def trace_tests(
    guard: Any,
    start: Path,
    *,
    files: Optional[List[str]] = None,
    max_files: int = DEFAULT_MAX_FILES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> Dict[str, Any]:
    """Connect implementation files with tests using imports and references."""
    files_skipped = 0
    scan_truncated = False
    if files is None:
        entries, scan_truncated, scan_skipped = scan_workspace(
            guard, start, max_files=max_files, max_depth=max_depth
        )
        files = [str(entry.get("path", "")) for entry in entries if entry.get("path")]
        files_skipped = int(scan_skipped)

    implementation_files: List[str] = []
    test_files: List[str] = []
    for relative in sorted(files):
        suffix = Path(relative).suffix.lower()
        language = LANGUAGE_BY_SUFFIX.get(suffix)
        if not language or language not in CODE_LANGUAGES:
            continue
        # README-like or config-like suffixes are never implementation units.
        if _is_test_file(relative):
            test_files.append(relative)
        else:
            implementation_files.append(relative)

    module_index = _build_module_index(implementation_files)
    module_names: Dict[str, List[str]] = {
        path: _module_names_for_path(path) for path in implementation_files
    }
    name_to_paths: Dict[str, List[str]] = {}
    for path in implementation_files:
        for name in module_names.get(path, []):
            name_to_paths.setdefault(name, []).append(path)
    # Prefer the most specific dotted name (longest) when scanning strings.
    clean_name_to_paths: Dict[str, List[str]] = {
        name: [path]
        for name, paths in name_to_paths.items()
        if name
    }

    links: Dict[Tuple[str, str], Dict[str, Any]] = {}
    parse_errors: List[Dict[str, Any]] = []
    read_errors: List[Dict[str, str]] = []
    test_definitions: List[Dict[str, Any]] = []
    limitations: List[str] = []
    limited_languages: Set[str] = set()

    def add_link(
        impl_path: str,
        test_path: str,
        *,
        signal_kind: str,
        line: int,
        confidence: str,
        symbols: Optional[List[str]] = None,
        detail: str = "",
    ) -> None:
        key = (impl_path, test_path)
        entry = links.get(key)
        if entry is None:
            entry = {
                "implementation": impl_path,
                "test": test_path,
                "confidence": confidence,
                "basis": FACT_STATIC,
                "signals": [],
                "symbols": [],
            }
            links[key] = entry
        entry["signals"].append(
            {
                "kind": signal_kind,
                "path": test_path,
                "line": line,
                "detail": detail[:160],
                "confidence": confidence,
                "basis": FACT_STATIC,
            }
        )
        for symbol in symbols or []:
            if symbol and symbol not in entry["symbols"]:
                entry["symbols"].append(symbol)
        if _CONFIDENCE_RANK.get(confidence, 0) > _CONFIDENCE_RANK.get(entry["confidence"], 0):
            entry["confidence"] = confidence

    for test_path in test_files:
        suffix = Path(test_path).suffix.lower()
        language = LANGUAGE_BY_SUFFIX.get(suffix) or ""
        text, was_truncated, error = read_text_bounded(
            guard, start, test_path, max_bytes=max_file_bytes
        )
        if error:
            read_errors.append({"path": test_path, "reason": error})
            continue
        if was_truncated:
            limitations.append(
                f"{test_path} exceeded max_file_bytes; only its prefix was inspected."
            )
        if suffix != ".py":
            limited_languages.add(language or suffix)
            patterns = [
                r"""(?:from\s+['"]([^'"]+)['"]|require\(\s*['"]([^'"]+)['"]\s*\))""",
                r"""import\s+([A-Za-z0-9_.]+)""",
            ]
            for match in re.finditer(patterns[0], text):
                imported = (match.group(1) or match.group(2) or "").strip()
                if not imported:
                    continue
                line = text.count("\n", 0, match.start()) + 1
                normalized = imported.lstrip("./").replace("/", ".")
                for path, names in module_names.items():
                    if normalized and any(
                        name.endswith(normalized) or normalized.endswith(name)
                        for name in names
                        if len(name) >= 4
                    ):
                        add_link(
                            path,
                            test_path,
                            signal_kind="import",
                            line=line,
                            confidence=CONFIDENCE_MEDIUM,
                            detail=f"import '{imported}' in non-Python test",
                        )
            for match in re.finditer(r"""['"]([A-Za-z0-9_./-]+\.(?:py|js|ts|tsx|jsx|rs|go))['"]""", text):
                line = text.count("\n", 0, match.start()) + 1
                value = match.group(1).replace("\\", "/")
                if value in module_index or value in implementation_files:
                    target = value if value in implementation_files else module_index[value]
                    add_link(
                        target,
                        test_path,
                        signal_kind="string_reference",
                        line=line,
                        confidence=CONFIDENCE_MEDIUM,
                        detail=f"path string '{value}'",
                    )
            continue

        try:
            tree = ast.parse(text, filename=test_path)
        except SyntaxError as exc:
            parse_errors.append(
                {
                    "path": test_path,
                    "line": int(exc.lineno or 0) or 1,
                    "kind": "syntax_error",
                    "error": str(exc.msg)[:200],
                    "evidence": [
                        evidence(test_path, int(exc.lineno or 0) or 1, kind=FACT_STATIC)
                    ],
                }
            )
            continue
        except (ValueError, RecursionError, MemoryError) as exc:
            parse_errors.append(
                {
                    "path": test_path,
                    "line": 1,
                    "kind": "parse_error",
                    "error": f"{type(exc).__name__}: {str(exc)[:160]}",
                }
            )
            continue

        definitions = _test_definitions_python(tree)
        if definitions:
            test_definitions.append({"test_path": test_path, "tests": definitions[:100]})

        for raw in _test_imports_python(tree):
            targets = _internal_targets_for_import(
                test_path,
                int(raw.get("level") or 0),
                raw.get("module"),
                list(raw.get("names") or []),
                module_index,
            )
            for target, matched_module in targets:
                symbols = list(raw.get("names") or [])
                add_link(
                    target,
                    test_path,
                    signal_kind="import",
                    line=int(raw.get("line", 0) or 0),
                    confidence=CONFIDENCE_HIGH,
                    symbols=symbols,
                    detail=f"import resolves to {matched_module}",
                )

        for value, line in _string_constants_python(tree):
            if value in module_index and module_index[value] in module_names:
                add_link(
                    module_index[value],
                    test_path,
                    signal_kind="string_reference",
                    line=line,
                    confidence=CONFIDENCE_MEDIUM,
                    detail=f"path/module string '{value}'",
                )
                continue
            if "/" in value or "\\" in value:
                normalized = value.replace("\\", "/").lstrip("./")
                if normalized in implementation_files:
                    add_link(
                        normalized,
                        test_path,
                        signal_kind="string_reference",
                        line=line,
                        confidence=CONFIDENCE_MEDIUM,
                        detail=f"path string '{value}'",
                    )
                    continue
            for token in re.findall(r"[A-Za-z_][A-Za-z0-9_.]{5,}", value):
                paths = clean_name_to_paths.get(token)
                if not paths:
                    continue
                for path in paths:
                    add_link(
                        path,
                        test_path,
                        signal_kind="string_reference",
                        line=line,
                        confidence=CONFIDENCE_MEDIUM,
                        detail=f"module name '{token}' referenced in test string",
                    )

    link_list = sorted(
        links.values(),
        key=lambda item: (
            -_CONFIDENCE_RANK.get(item["confidence"], 0),
            item["implementation"],
            item["test"],
        ),
    )
    for item in link_list:
        item["signals"] = item["signals"][:12]
        item["symbols"] = item["symbols"][:40]
        item["evidence"] = [
            evidence(signal["path"], signal["line"], kind=FACT_STATIC)
            for signal in item["signals"][:6]
        ]

    by_implementation: Dict[str, List[Dict[str, Any]]] = {}
    for item in link_list:
        by_implementation.setdefault(item["implementation"], []).append(
            {
                "test": item["test"],
                "confidence": item["confidence"],
                "signals": [
                    {
                        "kind": signal["kind"],
                        "line": signal["line"],
                        "detail": signal["detail"],
                    }
                    for signal in item["signals"][:6]
                ],
                "symbols": item["symbols"][:20],
            }
        )

    if limited_languages:
        limitations.append(
            "Non-Python test files have limited support: links rely on regex "
            "imports and explicit path strings only."
        )
    if parse_errors:
        limitations.append(
            f"{len(parse_errors)} test file(s) could not be parsed; their links are "
            "unknown rather than inferred from names."
        )
    limitations.append(
        "Connections reflect static imports and explicit references, not runtime "
        "coverage; no test was executed."
    )

    return {
        "root": str(start),
        "files_inspected": len(test_files) + len(implementation_files),
        "files_skipped": files_skipped,
        "truncated": bool(scan_truncated),
        "partial": bool(scan_truncated or parse_errors),
        "implementation_files": implementation_files,
        "test_files": test_files,
        "links": link_list[: MAX_EVIDENCE_REFS * 4],
        "by_implementation": {
            path: items[:20] for path, items in list(by_implementation.items())[:400]
        },
        "test_definitions": test_definitions[:200],
        "parse_errors": parse_errors[:100],
        "read_errors": read_errors[:60],
        "limitations": limitations,
    }


__all__ = ["trace_tests"]
