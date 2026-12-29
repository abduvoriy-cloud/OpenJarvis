#!/usr/bin/env python3
"""Generate THIRD_PARTY_NOTICES.md from repository lockfiles and local metadata.

This is an inventory aid, not a legal opinion. It flags entries whose license
metadata could not be resolved locally and lists components that are fetched
at install/build time rather than vendored. Review with counsel before public
distribution.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

EXTERNAL_COMPONENTS = [
    (
        "Ollama (desktop sidecar / installer)",
        "Downloaded at build/install time from GitHub releases or ollama.com",
        "Not bundled license text; redistribution terms require review",
    ),
    (
        "Starter model qwen3.5:2b",
        "Pulled at install time by Ollama",
        "Model weights license not verified; requires review",
    ),
    (
        "Python runtime and native toolchain",
        "Provided by user environment / uv",
        "Not vendored by this repository",
    ),
]


def _clean(value: str) -> str:
    return " ".join(str(value).split()).replace("|", "\\|")


def _normalise_py_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _site_packages(root: Path) -> list[Path]:
    venv = root / ".venv"
    candidates = list(venv.glob("Lib/site-packages")) + list(
        venv.glob("lib/python*/site-packages")
    )
    return [p for p in candidates if p.is_dir()]


def _py_licenses(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for site in _site_packages(root):
        for dist in site.glob("*.dist-info"):
            meta = dist / "METADATA"
            if not meta.exists():
                continue
            headers: dict[str, list[str]] = {}
            try:
                with meta.open(encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if not line.strip():
                            break
                        if line[:1] in (" ", "\t"):
                            continue
                        if ":" not in line:
                            continue
                        key, _, value = line.partition(":")
                        headers.setdefault(key.strip(), []).append(value.strip())
            except OSError:
                continue
            names = headers.get("Name", [])
            if not names:
                continue
            name = _normalise_py_name(names[0])
            lic = ""
            if headers.get("License-Expression"):
                lic = "; ".join(headers["License-Expression"])
            elif headers.get("License"):
                raw = "; ".join(headers["License"])
                if raw and raw.upper() not in {"UNKNOWN", "NONE"}:
                    lic = raw
            if not lic:
                classifiers = [
                    c.split("License ::", 1)[1].strip()
                    for c in headers.get("Classifier", [])
                    if "License ::" in c
                ]
                if classifiers:
                    lic = "; ".join(dict.fromkeys(classifiers))
            if lic:
                result[name] = lic
    return result


def _python_entries(root: Path) -> list[tuple[str, str, str]]:
    lock = root / "uv.lock"
    if not lock.exists():
        return []
    data = tomllib.loads(lock.read_text(encoding="utf-8"))
    installed = _py_licenses(root)
    entries = []
    for pkg in data.get("package", []):
        name = pkg.get("name", "")
        version = pkg.get("version", "")
        if not name:
            continue
        lic = installed.get(_normalise_py_name(name), "UNKNOWN (not installed in audit environment)")
        entries.append((name, version, lic))
    return sorted(entries, key=lambda e: (e[0].lower(), e[1]))


def _npm_entries(root: Path) -> list[tuple[str, str, str]]:
    lock = root / "frontend" / "package-lock.json"
    if not lock.exists():
        return []
    data = json.loads(lock.read_text(encoding="utf-8"))
    entries = []
    for key, pkg in data.get("packages", {}).items():
        if not key:
            continue
        name = pkg.get("name") or key.rsplit("node_modules/", 1)[-1]
        version = pkg.get("version", "")
        raw = pkg.get("license")
        if isinstance(raw, dict):
            raw = raw.get("type", "")
        if not raw:
            raw = pkg.get("licenses")
            if isinstance(raw, list):
                raw = "; ".join(
                    str(x.get("type", x)) if isinstance(x, dict) else str(x) for x in raw
                )
            elif isinstance(raw, dict):
                raw = raw.get("type", "")
        lic = raw if raw else "UNKNOWN (missing in lockfile)"
        entries.append((name, version, lic))
    return sorted(entries, key=lambda e: (e[0].lower(), e[1]))


def _cargo_cache(root: Path) -> dict[tuple[str, str], str]:
    cache: dict[tuple[str, str], str] = {}
    cargo_src = Path.home() / ".cargo" / "registry" / "src"
    if not cargo_src.is_dir():
        return cache
    for index_dir in cargo_src.iterdir():
        if not index_dir.is_dir():
            continue
        for crate_dir in index_dir.iterdir():
            manifest = crate_dir / "Cargo.toml"
            if not manifest.exists():
                continue
            try:
                data = tomllib.loads(manifest.read_text(encoding="utf-8"))
            except Exception:
                continue
            pkg = data.get("package", {})
            name = pkg.get("name")
            version = pkg.get("version")
            lic = pkg.get("license")
            if name and version and lic:
                cache.setdefault((name, version), lic)
    return cache


def _rust_entries(root: Path) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    cache = _cargo_cache(root)
    third: dict[tuple[str, str], str] = {}
    first: dict[tuple[str, str], str] = {}
    # First-party workspace crates
    for manifest in sorted((root / "rust" / "crates").glob("*/Cargo.toml")):
        try:
            data = tomllib.loads(manifest.read_text(encoding="utf-8"))
        except Exception:
            continue
        pkg = data.get("package", {})
        first[(pkg.get("name", ""), pkg.get("version", ""))] = pkg.get("license", "UNKNOWN")
    tauri_manifest = root / "frontend" / "src-tauri" / "Cargo.toml"
    if tauri_manifest.exists():
        try:
            data = tomllib.loads(tauri_manifest.read_text(encoding="utf-8"))
            pkg = data.get("package", {})
            first[(pkg.get("name", ""), pkg.get("version", ""))] = pkg.get("license", "UNKNOWN")
        except Exception:
            pass
    for lock_rel in ("rust/Cargo.lock", "frontend/src-tauri/Cargo.lock"):
        lock = root / lock_rel
        if not lock.exists():
            continue
        try:
            data = tomllib.loads(lock.read_text(encoding="utf-8"))
        except Exception:
            continue
        for pkg in data.get("package", []):
            name = pkg.get("name", "")
            version = pkg.get("version", "")
            if not name:
                continue
            key = (name, version)
            if not pkg.get("source"):
                lic = pkg.get("license") or first.get(key, "UNKNOWN")
                if lic and lic != "UNKNOWN":
                    first[key] = lic
                continue
            if key in third:
                continue
            third[key] = cache.get(key, "UNKNOWN (not in local cargo registry cache)")
    fmt = lambda items: sorted(
        ((n, v, l) for (n, v), l in items.items()), key=lambda e: (e[0].lower(), e[1])
    )
    return fmt(third), fmt(first)


def render(root: Path) -> str:
    py = _python_entries(root)
    npm = _npm_entries(root)
    rust_third, rust_first = _rust_entries(root)
    py_unknown = [e for e in py if e[2].startswith("UNKNOWN")]
    npm_unknown = [e for e in npm if e[2].startswith("UNKNOWN")]
    rust_unknown = [e for e in rust_third if e[2].startswith("UNKNOWN")]

    lines: list[str] = []
    lines.append("# Third-Party Notices and License Inventory")
    lines.append("")
    lines.append(
        "Generated by `scripts/generate_third_party_notices.py` from `uv.lock`, "
        "`frontend/package-lock.json`, `rust/Cargo.lock`, "
        "`frontend/src-tauri/Cargo.lock`, and locally installed package metadata."
    )
    lines.append("")
    lines.append(
        "This file is an inventory aid, **not legal advice or a compliance "
        "certification**. Entries marked `UNKNOWN` could not be resolved "
        "locally; entries marked `LEGAL REVIEW` require owner/counsel review "
        "before public distribution. Re-run the generator after dependency changes."
    )
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Ecosystem | Entries | Unresolved license metadata |")
    lines.append("|---|---|---|")
    lines.append(f"| Python (`uv.lock`) | {len(py)} | {len(py_unknown)} |")
    lines.append(f"| JavaScript/TypeScript (`frontend/package-lock.json`) | {len(npm)} | {len(npm_unknown)} |")
    lines.append(f"| Rust registry crates (`Cargo.lock` union) | {len(rust_third)} | {len(rust_unknown)} |")
    lines.append(f"| First-party workspace crates | {len(rust_first)} | 0 expected |")
    lines.append("")
    lines.append("## External components fetched at install/build time (LEGAL REVIEW)")
    lines.append("")
    lines.append("| Component | Acquisition | Notice / license status |")
    lines.append("|---|---|---|")
    for name, acq, status in EXTERNAL_COMPONENTS:
        lines.append(f"| {_clean(name)} | {_clean(acq)} | {_clean(status)} |")
    lines.append("")
    lines.append("## First-party workspace crates")
    lines.append("")
    lines.append("| Crate | Version | License |")
    lines.append("|---|---|---|")
    for name, version, lic in rust_first:
        lines.append(f"| {_clean(name)} | {_clean(version)} | {_clean(lic)} |")
    lines.append("")

    flag_re = re.compile(r"\b(?:A?GPL|LGPL|MPL|EUPL|SSPL|CDDL|EPL)\b", re.IGNORECASE)
    flagged: list[tuple[str, str, str, str]] = []
    for eco, entries in (
        ("Python", py),
        ("npm", npm),
        ("Rust", rust_third),
        ("first-party", rust_first),
    ):
        for name, version, lic in entries:
            if flag_re.search(lic):
                flagged.append((eco, name, version, lic))
    lines.append("## Flagged licenses requiring legal review (LEGAL REVIEW)")
    lines.append("")
    lines.append(
        "The licenses below may carry additional redistribution, linking, or "
        "modification obligations. This list is heuristic and is not a legal conclusion."
    )
    lines.append("")
    lines.append("| Ecosystem | Package | Version | License |")
    lines.append("|---|---|---|---|")
    if flagged:
        for eco, name, version, lic in sorted(flagged, key=lambda r: (r[0], r[1].lower(), r[2])):
            lines.append(
                f"| {_clean(eco)} | {_clean(name)} | {_clean(version)} | {_clean(lic)} |"
            )
    else:
        lines.append("| — | _(none detected in local metadata)_ | — | — |")
    lines.append("")

    def table(title: str, entries: list[tuple[str, str, str]]) -> None:
        lines.append(f"## {title}")
        lines.append("")
        lines.append("| Package | Version | License |")
        lines.append("|---|---|---|")
        for name, version, lic in entries:
            lines.append(
                f"| {_clean(name)} | {_clean(version)} | {_clean(lic)} |"
            )
        lines.append("")

    table("Python packages (uv.lock)", py)
    table("JavaScript / TypeScript packages (npm lockfile)", npm)
    table("Rust registry crates (Cargo.lock union)", rust_third)
    lines.append("---")
    lines.append("")
    lines.append(
        "Regenerate with: `.venv\\Scripts\\python.exe scripts/generate_third_party_notices.py` "
        "(or `python3 scripts/generate_third_party_notices.py`)."
    )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root (default: parent of scripts/)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output Markdown path (default: <root>/THIRD_PARTY_NOTICES.md)",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    output = args.output or (root / "THIRD_PARTY_NOTICES.md")
    text = render(root)
    output.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {output} ({len(text)} chars)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
