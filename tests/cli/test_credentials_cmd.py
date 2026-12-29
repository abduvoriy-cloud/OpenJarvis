"""Tests for ``jarvis credentials`` CLI commands."""

from __future__ import annotations

from click.testing import CliRunner

from openjarvis.cli.credentials_cmd import credentials
from openjarvis.core import credentials as credentials_module


_STATUS = {
    "path": "/tmp/openjarvis/credentials.toml",
    "encrypted": True,
    "crypto_available": True,
    "reason": None,
    "backend": "keyring",
    "keyring_available": True,
    "stored": True,
}


def test_status_reports_backend_without_secret_values(monkeypatch):
    monkeypatch.setattr(
        credentials_module, "credential_store_status", lambda: dict(_STATUS)
    )

    result = CliRunner().invoke(credentials, ["status"])

    assert result.exit_code == 0
    assert "Storage backend: OS keyring" in result.output
    assert "Credentials stored: yes" in result.output
    assert "Encrypted at rest: yes" in result.output
    assert "OS keyring available: yes" in result.output


def test_status_unreadable_store_exits_nonzero(monkeypatch):
    status = dict(_STATUS)
    status.update(
        encrypted=False,
        backend="none",
        reason="encrypted credential store is unreadable",
    )
    monkeypatch.setattr(
        credentials_module, "credential_store_status", lambda: status
    )

    result = CliRunner().invoke(credentials, ["status"])

    assert result.exit_code == 1
    assert "Credential store unreadable" in result.output


def test_migrate_requires_confirmation_unless_yes(monkeypatch):
    called: list[int] = []

    def fake_migrate():
        called.append(1)
        return {"tool_store": "keyring", "connectors": {}, "errors": []}

    monkeypatch.setattr(credentials_module, "migrate_credentials", fake_migrate)

    declined = CliRunner().invoke(credentials, ["migrate"], input="n\n")
    assert declined.exit_code == 0
    assert "cancelled" in declined.output.lower()
    assert called == []

    accepted = CliRunner().invoke(credentials, ["migrate", "--yes"])
    assert accepted.exit_code == 0
    assert called == [1]
    assert "Tool credentials: keyring" in accepted.output


def test_migrate_reports_errors_without_leaking_values(monkeypatch):
    def fake_migrate():
        return {
            "tool_store": "none",
            "connectors": {"strava.json": "conflict"},
            "errors": ["strava.json"],
        }

    monkeypatch.setattr(credentials_module, "migrate_credentials", fake_migrate)

    result = CliRunner().invoke(credentials, ["migrate", "--yes"])

    assert result.exit_code == 1
    assert "strava.json: conflict" in result.output
    assert "left untouched" in result.output


def test_migrate_failure_message_is_sanitized(monkeypatch):
    def fail():
        raise RuntimeError(
            "Cannot migrate credentials: OS keyring conflicts with the "
            "credential file; the file was left untouched"
        )

    monkeypatch.setattr(credentials_module, "migrate_credentials", fail)

    result = CliRunner().invoke(credentials, ["migrate", "--yes"])

    assert result.exit_code == 1
    assert "failed safely" in result.output
    assert "left untouched" in result.output


def test_backup_prompts_and_passes_include_keyring(monkeypatch, tmp_path):
    calls: list[tuple[str, bool]] = []

    def fake_backup(output, *, include_keyring=False):
        calls.append((str(output), include_keyring))
        return {
            "output": str(output),
            "key_path": str(output) + ".key",
            "tool_sections": 1,
            "connector_secrets": 0,
            "skipped_keyring": ["google.json"] if not include_keyring else [],
            "includes_keyring": include_keyring,
        }

    monkeypatch.setattr(credentials_module, "backup_credentials", fake_backup)
    out = tmp_path / "backup.enc"

    declined = CliRunner().invoke(credentials, ["backup", str(out)], input="n\n")
    assert declined.exit_code == 0
    assert "cancelled" in declined.output.lower()
    assert calls == []

    accepted = CliRunner().invoke(
        credentials,
        ["backup", str(out), "--include-keyring", "--yes"],
    )
    assert accepted.exit_code == 0
    assert calls == [(str(out), True)]
    assert "Backup written" in accepted.output
    assert "skip" not in accepted.output.lower()


def test_backup_without_include_keyring_shows_caveat(monkeypatch, tmp_path):
    monkeypatch.setattr(
        credentials_module,
        "backup_credentials",
        lambda output, *, include_keyring=False: {
            "output": str(output),
            "key_path": str(output) + ".key",
            "tool_sections": 0,
            "connector_secrets": 0,
            "skipped_keyring": ["tool_credentials"],
            "includes_keyring": False,
        },
    )
    out = tmp_path / "backup.enc"

    result = CliRunner().invoke(credentials, ["backup", str(out), "--yes"])

    assert result.exit_code == 0
    assert "--include-keyring" in result.output
    assert "tool_credentials" in result.output


def test_restore_prompts_and_passes_overwrite(monkeypatch, tmp_path):
    calls: list[tuple[str, bool]] = []

    def fake_restore(backup, *, overwrite=False):
        calls.append((str(backup), overwrite))
        return {
            "tool_sections": 1,
            "connector_secrets": 2,
            "overwritten": overwrite,
        }

    monkeypatch.setattr(credentials_module, "restore_credentials", fake_restore)
    backup = tmp_path / "backup.enc"

    declined = CliRunner().invoke(credentials, ["restore", str(backup)], input="n\n")
    assert declined.exit_code == 0
    assert calls == []

    accepted = CliRunner().invoke(
        credentials,
        ["restore", str(backup), "--overwrite", "--yes"],
    )
    assert accepted.exit_code == 0
    assert calls == [(str(backup), True)]
    assert "Tool credential sections restored: 1" in accepted.output
    assert "Connector credential files restored: 2" in accepted.output


def test_restore_failure_is_sanitized(monkeypatch, tmp_path):
    def fail(backup, *, overwrite=False):
        raise FileExistsError(
            "Refusing to overwrite existing credentials; pass --overwrite to replace them"
        )

    monkeypatch.setattr(credentials_module, "restore_credentials", fail)

    result = CliRunner().invoke(
        credentials, ["restore", str(tmp_path / "backup.enc"), "--yes"]
    )

    assert result.exit_code == 1
    assert "failed safely" in result.output
    assert "--overwrite" in result.output
