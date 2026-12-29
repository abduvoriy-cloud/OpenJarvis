"""Guards for the encrypted database-backup documentation.

New user-visible backups are encrypted by default and the key lives outside the
backup folder. The docs must say that plainly rather than leaving the earlier
"copy the database files" advice as the only instruction.
"""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

ROOT = Path(__file__).resolve().parents[2]
SECURITY = ROOT / "docs" / "user-guide" / "security.md"
INSTALL = ROOT / "docs" / "getting-started" / "install.md"
CLI = ROOT / "docs" / "user-guide" / "cli.md"
HEADING = "## Database backups"


def _section() -> str:
    text = SECURITY.read_text(encoding="utf-8")
    assert HEADING in text
    return text.split(HEADING, 1)[1].split("\n## ", 1)[0]


def _flat_section() -> str:
    return " ".join(_section().lower().replace("**", "").split())


def test_security_doc_states_encrypted_default_and_key_location() -> None:
    section = _section()
    lowered = _flat_section()
    assert "encrypted with fernet by default" in lowered
    assert "<openjarvis_home>/backup.key" in lowered
    assert "not inside the backup directory" in lowered
    assert "--key-file" in section
    assert "--no-encrypt" in section
    assert "version 2" in section
    assert "never the key" in section


def test_security_doc_states_refusals_before_writing() -> None:
    lowered = _flat_section()
    assert "wrong or missing key" in lowered
    assert "tampered" in lowered
    assert "leaves existing databases untouched" in lowered


def test_install_and_cli_docs_point_to_backup_commands() -> None:
    install = INSTALL.read_text(encoding="utf-8")
    assert "jarvis backup create" in install
    assert "#database-backups" in install
    cli = CLI.read_text(encoding="utf-8")
    assert "## `jarvis backup`" in cli
    assert "--key-file" in cli
    assert "--overwrite" in cli


def test_cli_help_matches_documented_options() -> None:
    from openjarvis.cli.backup_cmd import backup

    runner = CliRunner()
    for command, expected in (
        ("create", ["--db", "--key-file", "--no-encrypt", "--yes"]),
        ("verify", ["--key-file"]),
        ("restore", ["--key-file", "--overwrite", "--yes"]),
    ):
        result = runner.invoke(backup, [command, "--help"])
        assert result.exit_code == 0, result.output
        for option in expected:
            assert option in result.output
