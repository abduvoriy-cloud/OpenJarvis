"""Supply-chain and provenance guards for installers and desktop updates."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DOWNLOAD_OLLAMA = ROOT / "frontend" / "src-tauri" / "scripts" / "download-ollama.sh"
WINDOWS_INSTALL = ROOT / "deploy" / "windows" / "install.ps1"
POSIX_INSTALL = ROOT / "scripts" / "install" / "install.sh"
TAURI_CONFIG = ROOT / "frontend" / "src-tauri" / "tauri.conf.json"


def test_ollama_sidecar_is_pinned_and_checksum_verified() -> None:
    script = DOWNLOAD_OLLAMA.read_text(encoding="utf-8")
    assert "releases/latest/download" not in script
    assert "v0.40.26" in script
    assert "OLLAMA_SIDECAR_SHA256" in script
    assert "SHA-256 mismatch" in script
    for digest in (
        "9398294c675959cbe0e01aa87682dc01efd36a38d307eaa7ce1ba4bae040ab3c",
        "af4d3fd9162092b20626fcf1c28903d45fffe4b32a58a10343121467122a802d",
        "9be76f2e6c315b9d60b4a4bdcf6620e91bb742ab238f0daffb71a4c8e110aaaa",
        "29af00634c3e9122d0c48bc4973b96b5a1fd62ce359b0a25043c36c522bfc891",
        "fe1fd4d173883f2f4cc2dee2b33df05412afdc7ca4635690a3048aaa67687984",
    ):
        assert digest in script


def test_windows_installer_verifies_ollama_and_allows_skipping_model() -> None:
    script = WINDOWS_INSTALL.read_text(encoding="utf-8")
    assert "ollama.com/download/OllamaSetup.exe" not in script
    assert "releases/download/v$OllamaVersion/OllamaSetup.exe" in script
    assert "c9863bd8abebee1edc956b10513ee80e553e8a9e23c23b3b2ba342e9d4ffcd66" in script
    assert "Get-Sha256Hex" in script
    assert "Test-AuthenticodeValid" in script
    assert "Get-AuthenticodeSignature" in script
    assert "[switch] $SkipModel" in script
    assert "OPENJARVIS_SKIP_MODEL" in script
    assert "abduvoriy-cloud/OpenJarvis.git" in script
    assert "open-jarvis/OpenJarvis.git" not in script


def test_posix_installer_verifies_ollama_script() -> None:
    script = POSIX_INSTALL.read_text(encoding="utf-8")
    assert "ollama.com/install.sh | sh" not in script
    assert 'OLLAMA_VERSION="0.40.26"' in script
    assert "releases/download/v${OLLAMA_VERSION}/install.sh" in script
    assert "7ff5d54b5291233de8b689500e1b4507b489abf5878f349211bbe2e0210f4ca7" in script
    assert "SHA-256 mismatch" in script
    assert "abduvoriy-cloud/OpenJarvis.git" in script
    assert "open-jarvis/OpenJarvis.git" not in script


def test_updater_is_disabled_until_owner_signing_is_configured() -> None:
    config = json.loads(TAURI_CONFIG.read_text(encoding="utf-8"))
    updater = config["plugins"]["updater"]
    assert updater["active"] is False
    assert updater["pubkey"] == ""
    endpoints = updater["endpoints"]
    assert endpoints
    assert all("abduvoriy-cloud/OpenJarvis" in url for url in endpoints)
    assert not any("open-jarvis/OpenJarvis" in url for url in endpoints)


def test_analytics_ships_no_builtin_endpoint_or_key() -> None:
    installer = POSIX_INSTALL.read_text(encoding="utf-8")
    assert "sslip.io" not in installer
    assert "phc_ysKu72QaxzYNmDpHFcesD2ZZAe68zkdWJEKoYYkc5e3n" not in installer
    assert 'ANALYTICS_HOST="${OPENJARVIS_ANALYTICS_HOST:-}"' in installer
    assert 'ANALYTICS_KEY="${OPENJARVIS_ANALYTICS_KEY:-}"' in installer
    assert "no analytics host/project key configured" in installer

    config = (ROOT / "src" / "openjarvis" / "core" / "config.py").read_text(
        encoding="utf-8"
    )
    assert 'DEFAULT_ANALYTICS_HOST = ""' in config
    assert 'DEFAULT_ANALYTICS_PROJECT_KEY = ""' in config

    supabase = (ROOT / "frontend" / "src" / "lib" / "supabase.ts").read_text(
        encoding="utf-8"
    )
    assert "mtbtgpwzrbostweaanpr" not in supabase
    assert "VITE_SUPABASE_URL ?? ''" in supabase


def test_uninstall_and_backup_are_documented() -> None:
    install_doc = (ROOT / "docs" / "getting-started" / "install.md").read_text(encoding="utf-8")
    assert "## Backup and restore" in install_doc
    assert "jarvis credentials backup" in install_doc
    assert "sessions.db" in install_doc
    assert "## Uninstall" in install_doc

    windows_doc = (ROOT / "deploy" / "windows" / "README.md").read_text(encoding="utf-8")
    assert "## Backup and restore" in windows_doc
    assert "## Uninstall" in windows_doc
    assert "jarvis-service.ps1" in windows_doc
