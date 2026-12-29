"""Regression guards for project license metadata and attribution artifacts."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
TAURI_DIR = ROOT / "frontend" / "src-tauri"
TAURI_CONFIG = TAURI_DIR / "tauri.conf.json"


def _load_toml(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def test_root_license_is_apache_2_0() -> None:
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "Apache License" in text
    assert "Version 2.0" in text
    pyproject = _load_toml(ROOT / "pyproject.toml")
    license_meta = pyproject.get("project", {}).get("license", {})
    assert license_meta.get("text") == "Apache-2.0"


def test_tauri_crate_license_matches_root() -> None:
    data = _load_toml(TAURI_DIR / "Cargo.toml")
    assert data["package"]["license"] == "Apache-2.0"


def test_rust_workspace_crates_declare_apache_license() -> None:
    manifests = sorted((ROOT / "rust" / "crates").glob("*/Cargo.toml"))
    assert manifests, "expected first-party Rust workspace crates"
    for manifest in manifests:
        pkg = _load_toml(manifest).get("package", {})
        assert pkg.get("license") == "Apache-2.0", (
            f"{manifest.relative_to(ROOT)} must declare Apache-2.0"
        )


def test_frontend_package_declares_apache_license() -> None:
    data = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert data.get("license") == "Apache-2.0"


def test_tauri_bundle_embeds_project_license() -> None:
    config = json.loads(TAURI_CONFIG.read_text(encoding="utf-8"))
    bundle = config.get("bundle", {})
    assert bundle.get("license") == "Apache-2.0"
    license_file = bundle.get("licenseFile")
    assert license_file, "bundle.licenseFile must point at the project LICENSE"
    resolved = (TAURI_DIR / license_file).resolve()
    assert resolved == (ROOT / "LICENSE").resolve()
    assert "Apache License" in resolved.read_text(encoding="utf-8")


def test_notice_and_third_party_notices_exist() -> None:
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "The OpenJarvis Authors" in notice
    assert "Apache License, Version 2.0" in notice

    third_party = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "not legal advice or a compliance certification" in third_party
    assert "## Summary" in third_party
    assert "## External components fetched at install/build time (LEGAL REVIEW)" in third_party
    assert "Ollama" in third_party
    assert "qwen3.5:2b" in third_party
    assert "## Flagged licenses requiring legal review (LEGAL REVIEW)" in third_party
    assert "UNKNOWN" in third_party


def test_attribution_generator_is_present() -> None:
    assert (ROOT / "scripts" / "generate_third_party_notices.py").is_file()
