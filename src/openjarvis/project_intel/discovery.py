"""Work package A: evidence-backed project discovery.

All observations come from files and directory entries reached through the
Mission 8.3/8.4 :class:`WorkspaceGuard`.  A manifest is reported as observed
*declared* configuration only: its presence never proves a dependency is
installed, and a test directory never proves tests pass.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.project_intel.common import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_FILE_BYTES,
    FACT_OBSERVED,
    FACT_STATIC,
    MAX_EVIDENCE_REFS,
    evidence,
    find_line,
    finding,
    read_text_bounded,
    scan_workspace,
    split_identifier,
)

LANGUAGE_BY_SUFFIX = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".rs": "Rust",
    ".go": "Go",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".scala": "Scala",
    ".rb": "Ruby",
    ".php": "PHP",
    ".c": "C",
    ".h": "C/C++",
    ".cc": "C++",
    ".cpp": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".hh": "C++",
    ".cs": "C#",
    ".fs": "F#",
    ".swift": "Swift",
    ".m": "Objective-C",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".ps1": "PowerShell",
    ".sql": "SQL",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".sass": "Sass",
    ".less": "Less",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".dart": "Dart",
    ".lua": "Lua",
    ".r": "R",
    ".ex": "Elixir",
    ".exs": "Elixir",
    ".erl": "Erlang",
    ".clj": "Clojure",
    ".hs": "Haskell",
    ".jl": "Julia",
    ".md": "Markdown",
    ".mdx": "Markdown",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".xml": "XML",
    ".graphql": "GraphQL",
    ".proto": "Protocol Buffers",
}

CODE_LANGUAGES = frozenset(
    {
        "Python",
        "JavaScript",
        "TypeScript",
        "Rust",
        "Go",
        "Java",
        "Kotlin",
        "Scala",
        "Ruby",
        "PHP",
        "C",
        "C/C++",
        "C++",
        "C#",
        "F#",
        "Swift",
        "Objective-C",
        "Shell",
        "PowerShell",
        "Dart",
        "Lua",
        "R",
        "Elixir",
        "Erlang",
        "Clojure",
        "Haskell",
        "Julia",
        "Vue",
        "Svelte",
    }
)

MANIFEST_NAMES = {
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "pipfile",
    "poetry.lock",
    "uv.lock",
    "package.json",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "bun.lockb",
    "tsconfig.json",
    "cargo.toml",
    "cargo.lock",
    "go.mod",
    "go.sum",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "makefile",
    "cmakelists.txt",
    "dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
    "composer.json",
    "gemfile",
    "gemfile.lock",
    "mix.exs",
    "rebar.config",
    "pubspec.yaml",
    "deno.json",
    "deno.jsonc",
    "manifest.in",
    "tox.ini",
    "pytest.ini",
    "justfile",
    "taskfile.yml",
    "taskfile.yaml",
    ".gitmodules",
}
MANIFEST_SUFFIXES = (".csproj", ".fsproj", ".vbproj", ".sln", ".vcxproj")

_CONFIG_NAMES = {
    ".editorconfig",
    ".dockerignore",
    ".flake8",
    ".gitignore",
    ".pre-commit-config.yaml",
    ".prettierrc",
    ".prettierrc.json",
    ".eslintrc",
    ".eslintrc.json",
    ".eslintrc.js",
    ".eslintrc.cjs",
    "eslint.config.js",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
    ".coveragerc",
    "jest.config.js",
    "jest.config.ts",
    "vitest.config.ts",
    "vite.config.js",
    "vite.config.ts",
    "webpack.config.js",
    "rollup.config.js",
    "babel.config.js",
    "next.config.js",
    "turbo.json",
    "renovate.json",
    "dependabot.yml",
    "alembic.ini",
    "config.toml",
    "config.yaml",
    "config.yml",
    "config.json",
}
_CONFIG_SUFFIXES = (
    ".config.js",
    ".config.ts",
    ".config.cjs",
    ".config.mjs",
    ".ini",
    ".cfg",
)

_ENTRY_POINT_NAMES = {
    "main.py",
    "app.py",
    "server.py",
    "cli.py",
    "__main__.py",
    "manage.py",
    "wsgi.py",
    "asgi.py",
    "index.js",
    "main.js",
    "main.jsx",
    "main.ts",
    "main.tsx",
    "server.js",
    "server.ts",
    "main.rs",
    "main.go",
    "program.cs",
    "main.c",
    "main.cpp",
    "main.java",
    "index.php",
}

_TEST_DIR_NAMES = {"test", "tests", "__tests__", "spec", "specs", "testing"}

_DOC_SUFFIXES = (".md", ".rst", ".txt", ".adoc")
_DOC_NAMES = {"readme", "changelog", "changes", "history", "contributing", "license", "authors", "notice"}
_ARCHITECTURE_MARKERS = (
    "architecture",
    "design",
    "adr",
    "decisions",
    "overview",
    "blueprint",
)

# Framework/ecosystem markers are searched inside bounded manifest content.
# They describe *declared* dependencies, never installed packages.
_FRAMEWORKS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("Python", "FastAPI", ("fastapi",)),
    ("Python", "Flask", ("flask",)),
    ("Python", "Django", ("django",)),
    ("Python", "Starlette", ("starlette",)),
    ("Python", "Pydantic", ("pydantic",)),
    ("Python", "SQLAlchemy", ("sqlalchemy",)),
    ("Python", "Click", ("click",)),
    ("Python", "Typer", ("typer",)),
    ("Python", "Rich", ("rich",)),
    ("Python", "Textual", ("textual",)),
    ("Python", "pytest", ("pytest",)),
    ("Python", "NumPy", ("numpy",)),
    ("Python", "PyTorch", ("torch",)),
    ("Python", "Transformers", ("transformers",)),
    ("JavaScript", "React", ("\"react\"", "'react'")),
    ("JavaScript", "Next.js", ("\"next\"", "'next'")),
    ("JavaScript", "Vue", ("\"vue\"", "'vue'")),
    ("JavaScript", "Express", ("\"express\"", "'express'")),
    ("JavaScript", "Vite", ("\"vite\"", "'vite'")),
    ("JavaScript", "Jest", ("\"jest\"", "'jest'")),
    ("JavaScript", "Vitest", ("\"vitest\"", "'vitest'")),
    ("Rust", "Tokio", ("tokio",)),
    ("Rust", "Serde", ("serde",)),
    ("Rust", "Axum", ("axum",)),
    ("Rust", "Actix Web", ("actix-web",)),
    ("Rust", "Clap", ("clap",)),
    ("Go", "Gin", ("github.com/gin-gonic/gin",)),
    ("Go", "Cobra", ("github.com/spf13/cobra",)),
    ("Java", "Spring", ("spring-boot", "org.springframework")),
)

_PACKAGE_MANAGERS: Tuple[Tuple[str, str], ...] = (
    ("uv.lock", "uv"),
    ("poetry.lock", "poetry"),
    ("pipfile.lock", "pipenv"),
    ("pipfile", "pipenv"),
    ("package-lock.json", "npm"),
    ("yarn.lock", "yarn"),
    ("pnpm-lock.yaml", "pnpm"),
    ("bun.lockb", "bun"),
    ("cargo.lock", "cargo"),
    ("go.sum", "go modules"),
    ("composer.lock", "composer"),
    ("gemfile.lock", "bundler"),
    ("mix.lock", "mix"),
    ("pubspec.lock", "pub"),
)

_PROJECT_TYPES_BY_MANIFEST = {
    "pyproject.toml": "Python",
    "setup.py": "Python",
    "setup.cfg": "Python",
    "requirements.txt": "Python",
    "pipfile": "Python",
    "package.json": "Node.js / JavaScript",
    "cargo.toml": "Rust",
    "go.mod": "Go",
    "pom.xml": "Java / JVM",
    "build.gradle": "Java / JVM",
    "build.gradle.kts": "Java / JVM",
    "gemfile": "Ruby",
    "composer.json": "PHP",
    "mix.exs": "Elixir",
    "pubspec.yaml": "Dart / Flutter",
    "dockerfile": "Docker",
    "docker-compose.yml": "Docker",
    "docker-compose.yaml": "Docker",
    "compose.yml": "Docker",
    "compose.yaml": "Docker",
    "makefile": "Make / CMake",
    "cmakelists.txt": "Make / CMake",
}
_PROJECT_TYPES_BY_SUFFIX = {
    ".csproj": ".NET",
    ".fsproj": ".NET",
    ".vbproj": ".NET",
    ".sln": ".NET",
}


def _is_test_file(relative: str) -> bool:
    parts = [part.lower() for part in Path(relative).parts[:-1]]
    if any(part in _TEST_DIR_NAMES for part in parts):
        return True
    name = Path(relative).name.lower()
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or name.endswith("_test.go")
        or name.endswith(".test.js")
        or name.endswith(".test.ts")
        or name.endswith(".test.jsx")
        or name.endswith(".test.tsx")
        or name.endswith(".spec.js")
        or name.endswith(".spec.ts")
        or name.endswith(".spec.jsx")
        or name.endswith(".spec.tsx")
    )


def _is_doc_file(relative: str, name: str) -> bool:
    suffix = Path(name).suffix.lower()
    stem = Path(name).stem.lower()
    if suffix in _DOC_SUFFIXES and stem in _DOC_NAMES:
        return True
    parts = [part.lower() for part in Path(relative).parts[:-1]]
    if "docs" in parts or "doc" in parts or "documentation" in parts:
        return suffix in _DOC_SUFFIXES
    return False


def _is_architecture_doc(relative: str) -> bool:
    lowered = relative.lower()
    parts = lowered.split("/")
    if not Path(lowered).suffix.lower() in _DOC_SUFFIXES:
        return False
    if any(
        marker in lowered
        for marker in _ARCHITECTURE_MARKERS
    ):
        return True
    return any(part in {"adr", "decisions", "architecture"} for part in parts[:-1])


def _is_config_file(name: str) -> bool:
    lowered = name.lower()
    if lowered in _CONFIG_NAMES:
        return True
    if lowered.startswith(".env"):
        return False  # sensitive/environment files are excluded by the guard
    if lowered.endswith(_CONFIG_SUFFIXES):
        return True
    if lowered in {".gitignore", ".dockerignore", ".editorconfig"}:
        return True
    return False


def _package_json_evidence(text: str) -> Dict[str, Any]:
    """Extract safe, bounded declarations from a package.json-like text."""
    import json

    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(document, dict):
        return {}
    out: Dict[str, Any] = {}
    scripts = document.get("scripts")
    if isinstance(scripts, dict):
        out["script_names"] = sorted(
            str(key) for key in scripts.keys() if isinstance(key, str)
        )[:40]
    bin_field = document.get("bin")
    if isinstance(bin_field, str):
        out["bins"] = [bin_field]
    elif isinstance(bin_field, dict):
        out["bins"] = sorted(
            str(key) for key in bin_field.keys() if isinstance(key, str)
        )[:40]
    main = document.get("main")
    if isinstance(main, str) and main.strip():
        out["main"] = main.strip()[:160]
    deps = []
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        block = document.get(key)
        if isinstance(block, dict):
            deps.extend(
                str(name) for name in block.keys() if isinstance(name, str)
            )
    out["dependencies"] = sorted(set(deps))[:200]
    return out


def discover_project(
    guard: Any,
    start: Path,
    *,
    max_files: int = DEFAULT_MAX_FILES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> Dict[str, Any]:
    """Discover project facts grounded in observed authorized files."""
    file_entries, scan_truncated, scan_skipped = scan_workspace(
        guard, start, max_files=max_files, max_depth=max_depth
    )
    inspected_files = [str(entry.get("path", "")) for entry in file_entries]
    files_inspected = len(inspected_files)

    architectures: List[str] = []
    languages: Dict[str, int] = {}
    manifests: List[str] = []
    config_files: List[str] = []
    entry_points: List[str] = []
    test_files: List[str] = []
    test_dirs: set[str] = set()
    docs: List[str] = []
    architecture_docs: List[str] = []
    scripts: List[str] = []
    source_dir_counts: Dict[str, int] = {}
    file_languages: Dict[str, str] = {}

    findings_list: List[Dict[str, Any]] = []
    limitations: List[str] = []
    read_errors: List[Dict[str, str]] = []
    truncated_files = 0

    for entry in file_entries:
        relative = str(entry.get("path", ""))
        if not relative:
            continue
        name = Path(relative).name
        lowered = name.lower()
        suffix = Path(name).suffix.lower()
        language = LANGUAGE_BY_SUFFIX.get(suffix)
        if language:
            languages[language] = languages.get(language, 0) + 1
            file_languages[relative] = language
        if lowered in MANIFEST_NAMES or suffix in MANIFEST_SUFFIXES:
            manifests.append(relative)
        if _is_config_file(name):
            config_files.append(relative)
        if lowered in _ENTRY_POINT_NAMES:
            entry_points.append(relative)
        is_test = _is_test_file(relative)
        if is_test:
            test_files.append(relative)
            for part in Path(relative).parts[:-1]:
                if part.lower() in _TEST_DIR_NAMES:
                    test_dirs.add(part)
        elif language in CODE_LANGUAGES:
            top = Path(relative).parts[0] if len(Path(relative).parts) > 1 else "."
            source_dir_counts[top] = source_dir_counts.get(top, 0) + 1
        if _is_doc_file(relative, name):
            docs.append(relative)
        if _is_architecture_doc(relative):
            architecture_docs.append(relative)
        if (
            lowered in {"makefile", "justfile", "taskfile.yml", "taskfile.yaml", "dockerfile"}
            or (Path(relative).parts and Path(relative).parts[0].lower() == "scripts" and suffix in {".sh", ".ps1", ".bat", ".cmd", ".py"})
        ):
            scripts.append(relative)
        if _is_test_file(relative):
            for part in Path(relative).parts[:-1]:
                if part.lower() in _TEST_DIR_NAMES:
                    test_dirs.add(part)
        # Any file inside an explicitly named test directory is a test location.
        if not is_test:
            parts_lower = [part.lower() for part in Path(relative).parts[:-1]]
            if any(part in _TEST_DIR_NAMES for part in parts_lower):
                if relative not in test_files:
                    test_files.append(relative)
                for part in Path(relative).parts[:-1]:
                    if part.lower() in _TEST_DIR_NAMES:
                        test_dirs.add(part)

    manifests = sorted(set(manifests))
    config_files = sorted(set(config_files))
    entry_points = sorted(set(entry_points))
    test_files = sorted(set(test_files))
    docs = sorted(set(docs))
    architecture_docs = sorted(set(architecture_docs))
    scripts = sorted(set(scripts))

    project_types: List[str] = []
    project_type_refs: Dict[str, List[Dict[str, Any]]] = {}
    for manifest in manifests:
        name = Path(manifest).name.lower()
        suffix = Path(manifest).suffix.lower()
        value = _PROJECT_TYPES_BY_MANIFEST.get(name) or _PROJECT_TYPES_BY_SUFFIX.get(suffix)
        if value and value not in project_types:
            project_types.append(value)
        if value:
            project_type_refs.setdefault(value, []).append(
                evidence(manifest, kind=FACT_OBSERVED)
            )

    # Read bounded manifest/config content for line-grounded declarations.
    frameworks: List[Dict[str, Any]] = []
    package_managers: List[Dict[str, Any]] = []
    package_scripts: List[Dict[str, Any]] = []
    manifest_declared_entry_points: List[Dict[str, Any]] = []
    read_cache: Dict[str, Tuple[str, bool, str]] = {}

    def _read(relative: str) -> Tuple[str, bool, str]:
        if relative not in read_cache:
            read_cache[relative] = read_text_bounded(
                guard, start, relative, max_bytes=max_file_bytes
            )
        return read_cache[relative]

    for relative in manifests:
        lower_name = Path(relative).name.lower()
        text, was_truncated, error = _read(relative)
        if error:
            read_errors.append({"path": relative, "reason": error})
            continue
        if was_truncated:
            truncated_files += 1
        if not text:
            continue
        if lower_name in {"pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "package.json", "cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts", "composer.json", "gemfile", "mix.exs"}:
            lowered_text = text.lower()
            for _ecosystem, framework, markers in _FRAMEWORKS:
                for marker in markers:
                    line = find_line(text, marker, default=0)
                    if not line and marker.lower() in lowered_text:
                        line = find_line(text, marker, default=0)
                    if line:
                        frameworks.append(
                            finding(
                                "framework",
                                framework,
                                refs=[evidence(relative, line, kind=FACT_STATIC)],
                                confidence=CONFIDENCE_HIGH,
                                basis=FACT_STATIC,
                                declared_in=relative,
                                note="declared in a manifest; not proof of installation",
                            )
                        )
                        break
        # Package scripts and declared entry points.
        if lower_name == "package.json":
            parsed = _package_json_evidence(text)
            for script_name in parsed.get("script_names", []):
                line = find_line(text, f'"{script_name}"', default=1)
                package_scripts.append(
                    {
                        "name": script_name,
                        "task": "package_script",
                        "source": relative,
                        "line": line,
                    }
                )
                findings_list.append(
                    finding(
                        "script",
                        script_name,
                        refs=[evidence(relative, line, kind=FACT_OBSERVED)],
                        confidence=CONFIDENCE_HIGH,
                        basis=FACT_OBSERVED,
                        source=relative,
                    )
                )
            bins = parsed.get("bins") or []
            for bin_name in bins:
                line = find_line(text, bin_name, default=1)
                manifest_declared_entry_points.append(
                    {"value": bin_name, "source": relative, "line": line, "kind": "bin"}
                )
            if parsed.get("main"):
                line = find_line(text, parsed["main"], default=1)
                manifest_declared_entry_points.append(
                    {
                        "value": parsed["main"],
                        "source": relative,
                        "line": line,
                        "kind": "main",
                    }
                )
        if lower_name == "pyproject.toml":
            console_line = 0
            in_scripts = False
            for number, raw_line in enumerate(text.splitlines(), start=1):
                stripped = raw_line.strip()
                if stripped.startswith("[") and stripped.endswith("]"):
                    in_scripts = "scripts" in stripped.lower()
                    continue
                if in_scripts and "=" in stripped and not stripped.startswith("#"):
                    key = stripped.split("=", 1)[0].strip().strip("\"'")
                    if key:
                        console_line = number
                        manifest_declared_entry_points.append(
                            {
                                "value": key,
                                "source": relative,
                                "line": number,
                                "kind": "console_script",
                            }
                        )
        if lower_name == "setup.py":
            for match in re.finditer(r"['\"]([A-Za-z0-9_.-]+)=([A-Za-z0-9_.:]+)['\"]", text):
                line = text.count("\n", 0, match.start()) + 1
                manifest_declared_entry_points.append(
                    {
                        "value": match.group(1),
                        "source": relative,
                        "line": line,
                        "kind": "console_script",
                    }
                )

    # Deduplicate entries and bound them.
    seen_frameworks: set[str] = set()
    unique_frameworks: List[Dict[str, Any]] = []
    for item in frameworks:
        key = item["value"]
        if key not in seen_frameworks:
            seen_frameworks.add(key)
            unique_frameworks.append(item)
    frameworks = unique_frameworks[:60]

    manifest_names_lower = {Path(item).name.lower(): item for item in manifests}
    for filename, manager in _PACKAGE_MANAGERS:
        if filename in manifest_names_lower:
            relative = manifest_names_lower[filename]
            package_managers.append(
                finding(
                    "package_manager",
                    manager,
                    refs=[evidence(relative, kind=FACT_OBSERVED)],
                    confidence=CONFIDENCE_HIGH,
                    basis=FACT_OBSERVED,
                    source=relative,
                )
            )
    # Manifest-only ecosystems without a lockfile: report conservatively.
    if not package_managers:
        if "pyproject.toml" in manifest_names_lower or "setup.py" in manifest_names_lower:
            relative = manifest_names_lower.get("pyproject.toml") or manifest_names_lower["setup.py"]
            package_managers.append(
                finding(
                    "package_manager",
                    "python packaging (PEP 517/518)",
                    refs=[evidence(relative, kind=FACT_OBSERVED)],
                    confidence=CONFIDENCE_MEDIUM,
                    basis=FACT_OBSERVED,
                    source=relative,
                    note="no lockfile observed; the specific installer is unknown",
                )
            )
        if "package.json" in manifest_names_lower:
            relative = manifest_names_lower["package.json"]
            package_managers.append(
                finding(
                    "package_manager",
                    "npm-compatible (node)",
                    refs=[evidence(relative, kind=FACT_OBSERVED)],
                    confidence=CONFIDENCE_MEDIUM,
                    basis=FACT_OBSERVED,
                    source=relative,
                    note="no lockfile observed; package manager not confirmed",
                )
            )

    for item in manifest_declared_entry_points[:40]:
        if item["value"] and item["value"] not in entry_points:
            entry_points.append(item["value"])
    entry_points = sorted(set(entry_points))

    language_ranking = [
        {
            "language": language,
            "files": count,
            "evidence": [
                evidence(rel, kind=FACT_OBSERVED)
                for rel, lang in sorted(file_languages.items())
                if lang == language
            ][:3],
            "confidence": CONFIDENCE_HIGH,
            "basis": FACT_OBSERVED,
        }
        for language, count in sorted(
            languages.items(), key=lambda item: (-item[1], item[0].lower())
        )
    ]
    source_directories = [
        {
            "path": directory,
            "code_files": count,
            "confidence": CONFIDENCE_HIGH,
            "basis": FACT_OBSERVED,
        }
        for directory, count in sorted(
            source_dir_counts.items(), key=lambda item: (-item[1], item[0].lower())
        )
    ]

    # Structured findings for every category.
    for project_type in project_types:
        findings_list.append(
            finding(
                "project_type",
                project_type,
                refs=project_type_refs.get(project_type, []),
                confidence=CONFIDENCE_HIGH,
                basis=FACT_OBSERVED,
                note="inferred from observed manifests; installation is not proven",
            )
        )
    for item in language_ranking[:30]:
        findings_list.append(
            finding(
                "language",
                item["language"],
                refs=item["evidence"],
                confidence=CONFIDENCE_HIGH,
                basis=FACT_OBSERVED,
                files=item["files"],
            )
        )
    for item in package_managers:
        findings_list.append(item)
    for item in frameworks:
        findings_list.append(item)
    for item in entry_points[:40]:
        refs: List[Dict[str, Any]] = []
        for entry in file_entries:
            if entry.get("path") == item:
                refs.append(evidence(item, kind=FACT_OBSERVED))
                break
        if not refs:
            for declared in manifest_declared_entry_points:
                if declared["value"] == item:
                    refs.append(
                        evidence(
                            declared["source"], declared.get("line", 1), kind=FACT_OBSERVED
                        )
                    )
                    break
        findings_list.append(
            finding(
                "entry_point",
                item,
                refs=refs,
                confidence=CONFIDENCE_HIGH if any(r.get("path") == item for r in refs) else CONFIDENCE_MEDIUM,
                basis=FACT_OBSERVED,
                declared=(not any(r.get("path") == item for r in refs)),
            )
        )
    for directory in source_directories[:20]:
        first = next(
            (
                rel
                for rel in inspected_files
                if rel.startswith(directory["path"] + "/")
            ),
            None,
        )
        refs = [evidence(first, kind=FACT_OBSERVED)] if first else []
        findings_list.append(
            finding(
                "source_directory",
                directory["path"],
                refs=refs,
                confidence=CONFIDENCE_HIGH,
                basis=FACT_OBSERVED,
                code_files=directory["code_files"],
            )
        )
    for directory in sorted(test_dirs):
        first = next(
            (rel for rel in test_files if f"/{directory}/" in f"/{rel}"), None
        )
        findings_list.append(
            finding(
                "test_directory",
                directory,
                refs=[evidence(first, kind=FACT_OBSERVED)] if first else [],
                confidence=CONFIDENCE_HIGH if first else CONFIDENCE_LOW,
                basis=FACT_OBSERVED,
                note="test location only; no conclusion that tests pass",
            )
        )
    for relative in docs[:60]:
        findings_list.append(
            finding(
                "documentation",
                relative,
                refs=[evidence(relative, kind=FACT_OBSERVED)],
                confidence=CONFIDENCE_HIGH,
                basis=FACT_OBSERVED,
            )
        )
    for relative in architecture_docs[:40]:
        findings_list.append(
            finding(
                "architecture_document",
                relative,
                refs=[evidence(relative, kind=FACT_OBSERVED)],
                confidence=CONFIDENCE_HIGH,
                basis=FACT_OBSERVED,
            )
        )
    for relative in config_files[:80]:
        findings_list.append(
            finding(
                "config_file",
                relative,
                refs=[evidence(relative, kind=FACT_OBSERVED)],
                confidence=CONFIDENCE_HIGH,
                basis=FACT_OBSERVED,
            )
        )
    for relative in scripts[:60]:
        findings_list.append(
            finding(
                "build_or_run_script",
                relative,
                refs=[evidence(relative, kind=FACT_OBSERVED)],
                confidence=CONFIDENCE_HIGH,
                basis=FACT_OBSERVED,
            )
        )

    limitations.append(
        "Dependency declarations are read from observed manifests; their presence "
        "does not prove that packages are installed."
    )
    limitations.append(
        "Test locations are observed file paths; no test was executed and passing "
        "tests are not inferred."
    )
    if scan_truncated:
        limitations.append(
            f"Project scan stopped at max_files={max_files}; findings are incomplete."
        )
    if truncated_files:
        limitations.append(
            f"{truncated_files} manifest/config file(s) exceeded max_file_bytes and "
            "were only partially read."
        )
    if read_errors:
        limitations.append(
            f"{len(read_errors)} manifest/config file(s) could not be read."
        )

    return {
        "root": str(start),
        "files_inspected": files_inspected,
        "files_skipped": int(scan_skipped),
        "truncated": bool(scan_truncated),
        "partial": bool(scan_truncated),
        "inspected_files": inspected_files,
        "project_types": project_types,
        "languages": language_ranking,
        "frameworks": frameworks,
        "package_managers": package_managers,
        "manifests": manifests,
        "config_files": config_files,
        "entry_points": entry_points,
        "source_directories": source_directories,
        "test_files": test_files,
        "test_directories": sorted(test_dirs),
        "documentation": docs,
        "architecture_docs": architecture_docs,
        "scripts": scripts,
        "package_scripts": package_scripts[:40],
        "findings": findings_list[: MAX_EVIDENCE_REFS * 2],
        "limitations": limitations,
        "read_errors": read_errors[:40],
    }


def extract_terms(question: str) -> List[str]:
    """Deterministically turn a natural-language question into search terms."""
    stopwords = {
        "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
        "of", "to", "in", "on", "for", "with", "by", "from", "at", "as", "and",
        "or", "not", "does", "do", "did", "how", "what", "where", "when", "why",
        "which", "who", "this", "that", "these", "those", "it", "its", "into",
        "about", "after", "before", "works", "work", "implemented", "implement",
        "component", "components", "code", "file", "files", "which", "are",
        "can", "should", "would", "could", "there", "their", "they", "them",
        "has", "have", "had", "will", "using", "used", "use", "between",
    }
    terms: List[str] = []
    for word in split_identifier(question or ""):
        if len(word) < 2 or word in stopwords:
            continue
        if word not in terms:
            terms.append(word)
        if len(terms) >= 24:
            break
    return terms


__all__ = [
    "CODE_LANGUAGES",
    "LANGUAGE_BY_SUFFIX",
    "discover_project",
    "extract_terms",
]
