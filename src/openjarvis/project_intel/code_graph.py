"""Work package B: bounded static code relationship analysis.

Python files are parsed with the standard :mod:`ast` module -- nothing is
executed, imported, or written.  Other languages are reported as limited
support (inventory only); their syntax is never guessed.  Every relationship
record carries the file and source line it was derived from.  Static call
edges are textual and explicitly unresolved (dynamic dispatch, aliases, and
runtime monkeypatching are not modelled).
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
    evidence,
    read_text_bounded,
    scan_workspace,
)
from openjarvis.project_intel.discovery import (
    CODE_LANGUAGES,
    LANGUAGE_BY_SUFFIX,
    extract_terms,
)

MAX_SYMBOLS = 4000
MAX_CALLS = 20000
MAX_IMPORTS = 10000
MAX_CONFIG_REFS = 2000
MAX_REGISTRATIONS = 2000
_CONFIG_PATH_RE = re.compile(
    r"^[A-Za-z0-9_.\-/\\]+\.(?:toml|ya?ml|json|ini|cfg|conf|env)$"
)


def _module_names_for_path(relative: str) -> List[str]:
    path = Path(relative)
    parts = list(path.parts)
    if not parts:
        return []
    stem = path.stem
    if stem == "__init__" and len(parts) > 1:
        parts = parts[:-1]
    else:
        parts = parts[:-1] + [stem]
    candidates: List[str] = []
    if parts:
        candidates.append(".".join(parts))
    if len(parts) > 1 and parts[0].lower() in {"src", "lib"}:
        candidates.append(".".join(parts[1:]))
    if len(parts) > 2 and parts[0].lower() == "src":
        candidates.append(".".join(parts[1:]))
    return list(dict.fromkeys(candidates))


def _package_parts(relative: str) -> List[str]:
    path = Path(relative)
    parts = list(path.parts)
    if not parts:
        return []
    return parts[:-1]


def _unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return getattr(node, "id", "") or type(node).__name__


def _call_label(func: ast.AST) -> str:
    label = _unparse(func)
    label = label.split("(", 1)[0].strip()
    return label[:160]


def _decorator_info(decorator: ast.AST) -> Optional[Dict[str, Any]]:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    label = _unparse(target)
    last = label.rsplit(".", 1)[-1].lower()
    if last not in {"register", "command", "route", "tool", "task"}:
        return None
    name = ""
    if isinstance(decorator, ast.Call):
        if decorator.args and isinstance(decorator.args[0], ast.Constant):
            if isinstance(decorator.args[0].value, str):
                name = decorator.args[0].value
        for keyword in decorator.keywords:
            if keyword.arg in {"name", "path", "rule"} and isinstance(keyword.value, ast.Constant):
                if isinstance(keyword.value.value, str):
                    name = keyword.value.value
    return {
        "kind": last,
        "name": name[:160],
        "decorator": _unparse(decorator)[:160],
        "line": int(getattr(decorator, "lineno", 0) or 0),
    }


def _targets_base_parts(
    current_relative: str,
    level: int,
    module: Optional[str],
) -> Optional[List[str]]:
    if level <= 0:
        parts = (module or "").split(".") if module else []
        return [part for part in parts if part]
    package = _package_parts(current_relative)
    drop = max(0, level - 1)
    if drop:
        if drop > len(package):
            return None
        package = package[:-drop]
    base = list(package)
    if module:
        base.extend(part for part in module.split(".") if part)
    return base


def _lookup_dotted(
    candidate: str,
    module_index: Dict[str, str],
) -> Optional[str]:
    if not candidate:
        return None
    if candidate in module_index:
        return module_index[candidate]
    alternatives = [candidate]
    if candidate.startswith("src."):
        alternatives.append(candidate[4:])
    else:
        alternatives.append("src." + candidate)
    if candidate.startswith("lib."):
        alternatives.append(candidate[4:])
    for alternative in alternatives:
        if alternative in module_index:
            return module_index[alternative]
    return None


def _resolve_candidate(
    candidate: str,
    module_index: Dict[str, str],
) -> Optional[str]:
    target = _lookup_dotted(candidate, module_index)
    if target is not None:
        return target
    # A package import may point at a package directory without __init__.py:
    # only report an edge when an import actually names a known module prefix
    # and that prefix has an observed __init__.py.  Never invent a target.
    parts = candidate.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        prefix = ".".join(parts[:cut])
        found = _lookup_dotted(prefix, module_index)
        if found is not None and Path(found).name == "__init__.py":
            return found
    return None


def _build_module_index(files: List[str]) -> Dict[str, str]:
    index: Dict[str, str] = {}
    for relative in sorted(files):
        for name in _module_names_for_path(relative):
            index.setdefault(name, relative)
    return index


def _internal_targets_for_import(
    current_relative: str,
    level: int,
    module: Optional[str],
    names: List[str],
    module_index: Dict[str, str],
) -> List[Tuple[str, str]]:
    """Return ``[(target_relative, matched_module)]`` for one import node."""
    base_parts = _targets_base_parts(current_relative, level, module)
    if base_parts is None:
        return []
    base = ".".join(base_parts)
    targets: List[Tuple[str, str]] = []
    seen: Set[str] = set()
    direct = _resolve_candidate(base, module_index) if base else None
    if direct is not None and direct not in seen:
        seen.add(direct)
        targets.append((direct, base))
    for name in names:
        if not name or name == "*":
            continue
        candidate = f"{base}.{name}" if base else name
        resolved = _resolve_candidate(candidate, module_index)
        if resolved is not None and resolved not in seen:
            seen.add(resolved)
            targets.append((resolved, candidate))
    return targets


class _FileVisitor(ast.NodeVisitor):
    def __init__(self, relative: str) -> None:
        self.relative = relative
        self.stack: List[str] = []
        self.imports: List[Dict[str, Any]] = []
        self.definitions: List[Dict[str, Any]] = []
        self.classes: List[Dict[str, Any]] = []
        self.functions: List[Dict[str, Any]] = []
        self.calls: List[Dict[str, Any]] = []
        self.registrations: List[Dict[str, Any]] = []
        self.config_references: List[Dict[str, Any]] = []
        self.cli_flags: List[Dict[str, Any]] = []

    def _qual(self, name: str) -> str:
        return ".".join(self.stack + [name])

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append(
                {
                    "kind": "import",
                    "module": alias.name,
                    "names": [],
                    "level": 0,
                    "line": int(getattr(node, "lineno", 0) or 0),
                }
            )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        names = [alias.name for alias in node.names]
        self.imports.append(
            {
                "kind": "from",
                "module": node.module or "",
                "names": names,
                "level": int(node.level or 0),
                "line": int(getattr(node, "lineno", 0) or 0),
            }
        )
        self.generic_visit(node)

    def _record_decorators(self, node: ast.AST, qual: str) -> None:
        for decorator in getattr(node, "decorator_list", []) or []:
            info = _decorator_info(decorator)
            if info is not None:
                info["target"] = qual
                info["path"] = self.relative
                self.registrations.append(info)

    def _record_definition(
        self,
        node: ast.AST,
        kind: str,
        qual: str,
        *,
        bases: Optional[List[str]] = None,
        is_async: bool = False,
    ) -> None:
        record = {
            "path": self.relative,
            "kind": kind,
            "name": getattr(node, "name", ""),
            "qualified_name": qual,
            "line": int(getattr(node, "lineno", 0) or 0),
            "end_line": int(getattr(node, "end_lineno", 0) or getattr(node, "lineno", 0) or 0),
            "async": bool(is_async),
        }
        if bases:
            record["bases"] = bases
        self.definitions.append(record)
        if kind == "class":
            self.classes.append(record)
        elif kind == "function":
            self.functions.append(record)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qual = self._qual(node.name)
        bases = [_unparse(base) for base in node.bases] + [
            _unparse(keyword.value) for keyword in node.keywords if keyword.arg == "metaclass"
        ]
        self._record_definition(node, "class", qual, bases=bases)
        self._record_decorators(node, qual)
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node, is_async=True)

    def _visit_function(self, node: Any, *, is_async: bool) -> None:
        qual = self._qual(node.name)
        self._record_definition(node, "function", qual, is_async=is_async)
        self._record_decorators(node, qual)
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_If(self, node: ast.If) -> None:
        test = node.test
        if (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id == "__name__"
            and len(test.comparators) == 1
            and isinstance(test.comparators[0], ast.Constant)
            and test.comparators[0].value == "__main__"
        ):
            self.cli_flags.append(
                {
                    "path": self.relative,
                    "kind": "__main__",
                    "line": int(getattr(node, "lineno", 0) or 0),
                }
            )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        caller = ".".join(self.stack) if self.stack else "<module>"
        label = _call_label(node.func)
        if label:
            self.calls.append(
                {
                    "path": self.relative,
                    "caller": caller,
                    "callee": label,
                    "line": int(getattr(node, "lineno", 0) or 0),
                }
            )
        lowered = label.lower()
        if "argumentparser" in lowered:
            self.cli_flags.append(
                {
                    "path": self.relative,
                    "kind": "argparse",
                    "line": int(getattr(node, "lineno", 0) or 0),
                }
            )
        if (
            lowered in {"getenv", "os.getenv", "os.environ.get", "environ.get", "load_config", "read_config"}
            or lowered.endswith(".getenv")
            or lowered.endswith("load_config")
            or lowered.endswith("read_config")
        ):
            first = ""
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                first = node.args[0].value[:160]
            self.config_references.append(
                {
                    "path": self.relative,
                    "kind": "env_var" if ("env" in lowered or lowered.endswith("getenv")) else "config_call",
                    "value": first,
                    "callee": label[:120],
                    "line": int(getattr(node, "lineno", 0) or 0),
                }
            )
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            value = node.value
            if (
                0 < len(value) <= 120
                and "\n" not in value
                and _CONFIG_PATH_RE.match(value)
            ):
                self.config_references.append(
                    {
                        "path": self.relative,
                        "kind": "config_reference",
                        "value": value,
                        "callee": "",
                        "line": int(getattr(node, "lineno", 0) or 0),
                    }
                )
        self.generic_visit(node)


def analyze_python(
    guard: Any,
    start: Path,
    *,
    files: Optional[List[str]] = None,
    max_files: int = DEFAULT_MAX_FILES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> Dict[str, Any]:
    """Parse bounded Python files and extract static relationships."""
    files_skipped = 0
    scan_truncated = False
    if files is None:
        entries, scan_truncated, scan_skipped = scan_workspace(
            guard, start, max_files=max_files, max_depth=max_depth
        )
        files = [str(entry.get("path", "")) for entry in entries if entry.get("path")]
        files_skipped = int(scan_skipped)

    python_files = sorted(path for path in files if Path(path).suffix.lower() == ".py")
    language_counts: Dict[str, int] = {}
    language_samples: Dict[str, List[str]] = {}
    for relative in sorted(files):
        suffix = Path(relative).suffix.lower()
        language = LANGUAGE_BY_SUFFIX.get(suffix)
        if language and language in CODE_LANGUAGES and language != "Python":
            language_counts[language] = language_counts.get(language, 0) + 1
            language_samples.setdefault(language, []).append(relative)

    module_index = _build_module_index(python_files)
    imports_raw: List[Dict[str, Any]] = []
    import_edges: List[Dict[str, Any]] = []
    external_imports: Set[str] = set()
    definitions: List[Dict[str, Any]] = []
    classes: List[Dict[str, Any]] = []
    functions: List[Dict[str, Any]] = []
    calls: List[Dict[str, Any]] = []
    registrations: List[Dict[str, Any]] = []
    config_references: List[Dict[str, Any]] = []
    cli_entry_points: List[Dict[str, Any]] = []
    parse_errors: List[Dict[str, Any]] = []
    modules: List[Dict[str, Any]] = []
    limitations: List[str] = []
    read_errors: List[Dict[str, str]] = []
    truncated_sources: List[str] = []
    files_analyzed = 0
    truncated = bool(scan_truncated)
    symbols_truncated = False
    calls_truncated = False
    imports_truncated = False

    for relative in python_files:
        text, was_truncated, error = read_text_bounded(
            guard, start, relative, max_bytes=max_file_bytes
        )
        if error:
            read_errors.append({"path": relative, "reason": error})
            continue
        if was_truncated:
            truncated = True
            truncated_sources.append(relative)
            parse_errors.append(
                {
                    "path": relative,
                    "line": 0,
                    "kind": "truncated_source",
                    "error": "source exceeded max_file_bytes; parsing skipped",
                    "confidence": CONFIDENCE_HIGH,
                    "basis": FACT_STATIC,
                }
            )
            continue
        try:
            tree = ast.parse(text, filename=relative)
        except SyntaxError as exc:
            parse_errors.append(
                {
                    "path": relative,
                    "line": int(exc.lineno or 0) or 1,
                    "kind": "syntax_error",
                    "error": str(exc.msg)[:200],
                    "confidence": CONFIDENCE_HIGH,
                    "basis": FACT_STATIC,
                    "evidence": [
                        evidence(relative, int(exc.lineno or 0) or 1, kind=FACT_STATIC)
                    ],
                }
            )
            continue
        except (ValueError, RecursionError, MemoryError) as exc:
            parse_errors.append(
                {
                    "path": relative,
                    "line": 1,
                    "kind": "parse_error",
                    "error": f"{type(exc).__name__}: {str(exc)[:160]}",
                    "confidence": CONFIDENCE_HIGH,
                    "basis": FACT_STATIC,
                }
            )
            continue

        files_analyzed += 1
        visitor = _FileVisitor(relative)
        try:
            visitor.visit(tree)
        except RecursionError:
            parse_errors.append(
                {
                    "path": relative,
                    "line": 1,
                    "kind": "parse_error",
                    "error": "tree too deeply nested for bounded traversal",
                    "confidence": CONFIDENCE_HIGH,
                    "basis": FACT_STATIC,
                }
            )
            continue

        module_names = _module_names_for_path(relative)
        module_record = {
            "path": relative,
            "module_names": module_names,
            "import_count": len(visitor.imports),
            "class_count": len(visitor.classes),
            "function_count": len(visitor.functions),
        }
        modules.append(module_record)

        for item in visitor.definitions:
            if len(definitions) < MAX_SYMBOLS:
                definitions.append(item)
            else:
                symbols_truncated = True
        for item in visitor.classes:
            if len(classes) < MAX_SYMBOLS:
                classes.append(item)
        for item in visitor.functions:
            if len(functions) < MAX_SYMBOLS:
                functions.append(item)
        for item in visitor.calls:
            if len(calls) < MAX_CALLS:
                calls.append(item)
            else:
                calls_truncated = True
        for item in visitor.registrations:
            if len(registrations) < MAX_REGISTRATIONS:
                registrations.append(item)
        for item in visitor.config_references:
            if len(config_references) < MAX_CONFIG_REFS:
                config_references.append(item)
        for item in visitor.cli_flags:
            cli_entry_points.append(item)

        for raw in visitor.imports:
            if len(imports_raw) >= MAX_IMPORTS:
                imports_truncated = True
                break
            record = dict(raw)
            record["path"] = relative
            targets = _internal_targets_for_import(
                relative,
                int(raw.get("level") or 0),
                raw.get("module"),
                list(raw.get("names") or []),
                module_index,
            )
            record["targets"] = [
                {"target": target, "module": matched} for target, matched in targets
            ]
            imports_raw.append(record)
            if targets:
                for target, matched in targets:
                    import_edges.append(
                        {
                            "source": relative,
                            "target": target,
                            "kind": "import",
                            "line": int(raw.get("line", 0) or 0),
                            "module": matched,
                            "level": int(raw.get("level") or 0),
                            "evidence": [
                                evidence(
                                    relative,
                                    int(raw.get("line", 0) or 0),
                                    kind=FACT_STATIC,
                                )
                            ],
                            "confidence": CONFIDENCE_HIGH,
                            "basis": FACT_STATIC,
                        }
                    )
            else:
                label = raw.get("module") or ""
                if label:
                    external_imports.add(label)

    # Resolve class inheritance against classes defined in inspected files.
    class_lookup: Dict[str, List[Dict[str, Any]]] = {}
    for item in classes:
        class_lookup.setdefault(item["name"], []).append(item)
    inheritance: List[Dict[str, Any]] = []
    for item in classes:
        for base in item.get("bases", []) or []:
            simple = base.rsplit(".", 1)[-1].strip()
            candidates = class_lookup.get(simple, [])
            resolved_path = ""
            resolved_qualified = ""
            confidence = CONFIDENCE_LOW
            if len(candidates) == 1:
                resolved_path = candidates[0]["path"]
                resolved_qualified = candidates[0]["qualified_name"]
                confidence = CONFIDENCE_HIGH
            elif len(candidates) > 1:
                same_file = [c for c in candidates if c["path"] == item["path"]]
                if len(same_file) == 1:
                    resolved_path = same_file[0]["path"]
                    resolved_qualified = same_file[0]["qualified_name"]
                    confidence = CONFIDENCE_MEDIUM
                else:
                    confidence = CONFIDENCE_LOW
            inheritance.append(
                {
                    "class": item["name"],
                    "qualified_name": item["qualified_name"],
                    "path": item["path"],
                    "line": item["line"],
                    "base": base,
                    "resolved_path": resolved_path,
                    "resolved_qualified": resolved_qualified,
                    "confidence": confidence,
                    "basis": FACT_STATIC,
                    "evidence": [evidence(item["path"], item["line"], kind=FACT_STATIC)],
                }
            )

    for language, count in sorted(language_counts.items()):
        samples = language_samples.get(language, [])[:3]
        limitations.append(
            f"{language}: {count} file(s) observed; code relationship analysis is "
            "Python-only, so these files have limited support (inventory only)."
        )
    if parse_errors:
        limitations.append(
            f"{len(parse_errors)} Python file(s) could not be fully parsed; their "
            "relationships are unknown rather than assumed."
        )
    if scan_truncated or truncated:
        limitations.append(
            "Analysis is bounded; truncated inputs were not treated as complete."
        )
    limitations.append(
        "Static call edges record the syntactically written callee only; dynamic "
        "dispatch, aliases, and runtime registration are not resolved."
    )

    return {
        "root": str(start),
        "python_files_seen": len(python_files),
        "files_analyzed": files_analyzed,
        "files_skipped": files_skipped,
        "truncated": bool(truncated),
        "partial": bool(truncated or parse_errors or symbols_truncated or calls_truncated or imports_truncated),
        "symbols_truncated": symbols_truncated,
        "calls_truncated": calls_truncated,
        "imports_truncated": imports_truncated,
        "modules": modules,
        "definitions": definitions,
        "classes": classes,
        "functions": functions,
        "imports": imports_raw,
        "import_edges": import_edges,
        "external_imports": sorted(external_imports)[:400],
        "inheritance": inheritance,
        "calls": calls,
        "registrations": registrations,
        "cli_entry_points": cli_entry_points,
        "config_references": config_references[:600],
        "parse_errors": parse_errors[:200],
        "read_errors": read_errors[:100],
        "truncated_sources": truncated_sources[:100],
        "limited_support": [
            {
                "language": language,
                "files": count,
                "sample_paths": language_samples.get(language, [])[:3],
                "detail": "static relationship analysis supports Python only",
                "confidence": CONFIDENCE_HIGH,
                "basis": FACT_STATIC,
            }
            for language, count in sorted(language_counts.items())
        ],
        "limitations": limitations,
    }


__all__ = [
    "MAX_CALLS",
    "MAX_IMPORTS",
    "MAX_SYMBOLS",
    "analyze_python",
]
