"""Tests for the built-in SQLite backup/restore (core.backup + jarvis backup CLI)."""
from __future__ import annotations
import json
import sqlite3
from pathlib import Path
import pytest
from click.testing import CliRunner
from openjarvis.cli.backup_cmd import backup
from openjarvis.core.backup import backup_databases, restore_databases

def _make_db(path: Path, rows: int = 3) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
        conn.executemany("INSERT INTO t(v) VALUES (?)", [(f"row-{i}",) for i in range(rows)])
        conn.commit()
    finally:
        conn.close()

def _count(path: Path) -> int:
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
    finally:
        conn.close()

@pytest.fixture()
def cfg(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    _make_db(home / "memory.db", rows=3)
    _make_db(home / "traces.db", rows=5)
    return home

def test_backup_writes_encrypted_manifest_and_consistent_copies(cfg, tmp_path):
    from openjarvis.core.backup import verify_backup

    out = tmp_path / "backup-1"
    result = backup_databases(out, config_dir=cfg)
    assert result["backed_up"] == 2
    assert result["encrypted"] is True
    assert Path(result["key_path"]) == cfg / "backup.key"
    assert (cfg / "backup.key").is_file()
    manifest = json.loads((out / "backup.manifest.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "openjarvis-sqlite-backup"
    assert manifest["version"] == 2
    assert manifest["encrypted"] is True
    assert manifest["encryption"] == "fernet"
    assert manifest["key_id"]
    assert {f["file"] for f in manifest["files"]} == {"memory.db.bak", "traces.db.bak"}
    assert all(f["integrity_ok"] for f in manifest["files"])
    assert all(f["encrypted"] for f in manifest["files"])
    # Backup files are ciphertext, not readable SQLite databases.
    assert not (out / "memory.db.bak").read_bytes().startswith(b"SQLite format 3\x00")
    assert verify_backup(out / "backup.manifest.json")["ok"] is True

def test_backup_refuses_to_overwrite(cfg, tmp_path):
    out = tmp_path / "backup-2"
    backup_databases(out, config_dir=cfg)
    with pytest.raises(FileExistsError):
        backup_databases(out, config_dir=cfg)

def test_backup_explicit_missing_db_raises(cfg, tmp_path):
    with pytest.raises(FileNotFoundError):
        backup_databases(tmp_path / "b", databases=["nope.db"], config_dir=cfg)

def test_restore_round_trip_with_overwrite(cfg, tmp_path):
    out = tmp_path / "backup-3"
    backup_databases(out, config_dir=cfg)
    # Damage the live database content after the backup.
    conn = sqlite3.connect(str(cfg / "memory.db"))
    conn.execute("DELETE FROM t")
    conn.commit(); conn.close()
    assert _count(cfg / "memory.db") == 0
    result = restore_databases(out / "backup.manifest.json", config_dir=cfg, overwrite=True)
    assert set(result["restored"]) == {"memory.db", "traces.db"}
    assert result["encrypted"] is True
    assert _count(cfg / "memory.db") == 3
    assert _count(cfg / "traces.db") == 5

def test_restore_targets_active_home_not_manifest_recorded_dir(cfg, tmp_path, monkeypatch):
    out = tmp_path / "backup-portable"
    backup_databases(out, config_dir=cfg)
    fresh = tmp_path / "fresh-home"
    fresh.mkdir()
    monkeypatch.setenv("OPENJARVIS_HOME", str(fresh))
    result = restore_databases(out / "backup.manifest.json")
    assert Path(result["config_dir"]) == fresh
    assert _count(fresh / "memory.db") == 3
    assert _count(fresh / "traces.db") == 5
    assert not (fresh / "backup.key").exists()


def test_restore_without_overwrite_refuses(cfg, tmp_path):
    out = tmp_path / "backup-4"
    backup_databases(out, config_dir=cfg)
    with pytest.raises(FileExistsError):
        restore_databases(out / "backup.manifest.json", config_dir=cfg)

def test_restore_rejects_tampered_backup_before_writing(cfg, tmp_path):
    out = tmp_path / "backup-5"
    backup_databases(out, config_dir=cfg)
    # Corrupt one .bak file; the manifest hash must catch it and nothing may change.
    target = out / "memory.db.bak"
    data = bytearray(target.read_bytes())
    data[100] ^= 0xFF
    target.write_bytes(bytes(data))
    before = (cfg / "memory.db").read_bytes()
    with pytest.raises(RuntimeError, match="SHA-256"):
        restore_databases(out / "backup.manifest.json", config_dir=cfg, overwrite=True)
    assert (cfg / "memory.db").read_bytes() == before

def test_cli_create_and_restore_round_trip(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(cfg))
    out = tmp_path / "cli-backup"
    runner = CliRunner()
    created = runner.invoke(backup, ["create", str(out), "--yes"])
    assert created.exit_code == 0, created.output
    assert "Backup written" in created.output
    restored = runner.invoke(backup, ["restore", str(out / "backup.manifest.json"), "--overwrite", "--yes"])
    assert restored.exit_code == 0, restored.output
    assert "Restored: memory.db" in restored.output

def test_cli_restore_without_overwrite_fails_safely(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(cfg))
    out = tmp_path / "cli-backup-2"
    runner = CliRunner()
    assert runner.invoke(backup, ["create", str(out), "--yes"]).exit_code == 0
    refused = runner.invoke(backup, ["restore", str(out / "backup.manifest.json"), "--yes"])
    assert refused.exit_code == 1
    assert "failed safely" in refused.output

def test_verify_backup_reports_ok_and_detects_tamper(cfg, tmp_path):
    from openjarvis.core.backup import list_backups, verify_backup
    out = tmp_path / "backup-v"
    backup_databases(out, config_dir=cfg)
    ok = verify_backup(out / "backup.manifest.json")
    assert ok["ok"] is True
    assert {f["file"] for f in ok["files"]} == {"memory.db.bak", "traces.db.bak"}
    listed = list_backups(out)
    assert len(listed["backups"]) == 1
    assert "memory.db.bak" in listed["backups"][0]["files"]
    target = out / "memory.db.bak"
    data = bytearray(target.read_bytes())
    data[10] ^= 0xFF
    target.write_bytes(bytes(data))
    bad = verify_backup(out / "backup.manifest.json")
    assert bad["ok"] is False
    assert any("sha256 mismatch" in f.get("reason", "") for f in bad["files"])

def test_cli_verify_and_list(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(cfg))
    out = tmp_path / "cli-verify"
    runner = CliRunner()
    assert runner.invoke(backup, ["create", str(out), "--yes"]).exit_code == 0
    v = runner.invoke(backup, ["verify", str(out / "backup.manifest.json")])
    assert v.exit_code == 0
    assert "Backup verified" in v.output
    l = runner.invoke(backup, ["list", str(out)])
    assert l.exit_code == 0
    assert "backup.manifest.json" in l.output
    (out / "memory.db.bak").write_bytes(b"tampered")
    bad = runner.invoke(backup, ["verify", str(out / "backup.manifest.json")])
    assert bad.exit_code == 1
    assert "FAILED" in bad.output


def test_encrypted_backup_hides_plaintext_and_restores(cfg, tmp_path):
    from openjarvis.core.backup import verify_backup

    out = tmp_path / "enc-rt"
    backup_databases(out, config_dir=cfg)
    raw = (out / "memory.db.bak").read_bytes()
    assert not raw.startswith(b"SQLite format 3\x00")
    assert b"row-0" not in raw
    verified = verify_backup(out / "backup.manifest.json", key_path=cfg / "backup.key")
    assert verified["ok"] is True
    assert verified["encrypted"] is True
    conn = sqlite3.connect(str(cfg / "memory.db"))
    conn.execute("DELETE FROM t")
    conn.commit()
    conn.close()
    restored = restore_databases(out / "backup.manifest.json", config_dir=cfg, overwrite=True)
    assert _count(cfg / "memory.db") == 3
    assert restored["encrypted"] is True


def test_encrypted_backup_refuses_wrong_or_missing_key_before_writing(cfg, tmp_path):
    from cryptography.fernet import Fernet
    from openjarvis.core.backup import verify_backup

    out = tmp_path / "enc-key"
    backup_databases(out, config_dir=cfg)
    wrong_key = tmp_path / "wrong.key"
    wrong_key.write_text(Fernet.generate_key().decode("ascii"), encoding="ascii")
    verified = verify_backup(out / "backup.manifest.json", key_path=wrong_key)
    assert verified["ok"] is False
    assert all(
        "key does not match manifest key_id" in f["reason"]
        for f in verified["files"]
    )
    before = (cfg / "memory.db").read_bytes()
    with pytest.raises(RuntimeError, match="Cannot restore encrypted backup"):
        restore_databases(
            out / "backup.manifest.json",
            config_dir=cfg,
            overwrite=True,
            key_path=wrong_key,
        )
    assert (cfg / "memory.db").read_bytes() == before
    with pytest.raises(RuntimeError, match="Cannot restore encrypted backup"):
        restore_databases(
            out / "backup.manifest.json",
            config_dir=cfg,
            overwrite=True,
            key_path=tmp_path / "missing.key",
        )
    assert (cfg / "memory.db").read_bytes() == before
    (cfg / "backup.key").unlink()
    missing_default = verify_backup(out / "backup.manifest.json")
    assert missing_default["ok"] is False
    assert "backup key file not found" in missing_default["files"][0]["reason"]


def test_encrypted_backup_detects_fernet_tamper_even_if_manifest_hash_updated(
    cfg, tmp_path
):
    import hashlib

    from openjarvis.core.backup import verify_backup

    out = tmp_path / "enc-tamper"
    backup_databases(out, config_dir=cfg)
    target = out / "memory.db.bak"
    raw = bytearray(target.read_bytes())
    raw[10] = ord("A") if raw[10] != ord("A") else ord("B")
    target.write_bytes(bytes(raw))
    manifest_path = out / "backup.manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for record in manifest["files"]:
        if record["file"] == target.name:
            record["sha256"] = hashlib.sha256(bytes(raw)).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    verified = verify_backup(manifest_path)
    assert verified["ok"] is False
    by_name = {f["file"]: f for f in verified["files"]}
    assert "decryption failed" in by_name[target.name]["reason"]
    with pytest.raises(RuntimeError, match="could not be decrypted"):
        restore_databases(manifest_path, config_dir=cfg, overwrite=True)


def test_plaintext_backup_compatibility_still_verifies_and_restores(cfg, tmp_path):
    from openjarvis.core.backup import verify_backup

    out = tmp_path / "plain"
    result = backup_databases(out, config_dir=cfg, encrypt=False)
    assert result["encrypted"] is False
    manifest = json.loads((out / "backup.manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == 1
    assert manifest["encrypted"] is False
    assert (out / "memory.db.bak").read_bytes().startswith(b"SQLite format 3\x00")
    assert not (cfg / "backup.key").exists()
    assert _count(out / "memory.db.bak") == 3
    assert verify_backup(out / "backup.manifest.json")["ok"] is True
    conn = sqlite3.connect(str(cfg / "memory.db"))
    conn.execute("DELETE FROM t")
    conn.commit()
    conn.close()
    restored = restore_databases(out / "backup.manifest.json", config_dir=cfg, overwrite=True)
    assert _count(cfg / "memory.db") == 3
    assert restored["encrypted"] is False
    assert restored["restored"]


def test_invalid_existing_key_file_is_not_overwritten(cfg, tmp_path):
    key_file = cfg / "backup.key"
    key_file.write_text("not-a-fernet-key", encoding="utf-8")
    out = tmp_path / "bad-key"
    with pytest.raises(RuntimeError, match="not a valid Fernet key"):
        backup_databases(out, config_dir=cfg)
    assert key_file.read_text(encoding="utf-8") == "not-a-fernet-key"
    assert not (out / "backup.manifest.json").exists()


def test_encrypted_backup_requires_cryptography_package(cfg, tmp_path, monkeypatch):
    import openjarvis.core.backup as backup_mod

    monkeypatch.setattr(backup_mod, "_fernet", lambda: None)
    with pytest.raises(RuntimeError, match="cryptography"):
        backup_mod.backup_databases(tmp_path / "no-crypto", config_dir=cfg)
    assert not (tmp_path / "no-crypto" / "backup.manifest.json").exists()


def test_cli_encrypted_verify_restore_with_explicit_key_file(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(cfg))
    out = tmp_path / "cli-enc"
    runner = CliRunner()
    created = runner.invoke(backup, ["create", str(out), "--yes"])
    assert created.exit_code == 0, created.output
    assert "Encryption: Fernet" in created.output
    key_file = cfg / "backup.key"
    assert key_file.is_file()
    moved_key = tmp_path / "moved-backup.key"
    key_file.rename(moved_key)
    verified = runner.invoke(
        backup,
        ["verify", str(out / "backup.manifest.json"), "--key-file", str(moved_key)],
    )
    assert verified.exit_code == 0, verified.output
    assert "Backup verified" in verified.output
    no_key = runner.invoke(backup, ["verify", str(out / "backup.manifest.json")])
    assert no_key.exit_code == 1
    assert "backup key file not found" in no_key.output
    restored = runner.invoke(
        backup,
        [
            "restore",
            str(out / "backup.manifest.json"),
            "--overwrite",
            "--yes",
            "--key-file",
            str(moved_key),
        ],
    )
    assert restored.exit_code == 0, restored.output
    assert "Restored: memory.db" in restored.output
    assert "Encrypted backup decrypted" in restored.output


def test_cli_no_encrypt_writes_legacy_plaintext(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(cfg))
    out = tmp_path / "cli-plain"
    runner = CliRunner()
    created = runner.invoke(backup, ["create", str(out), "--yes", "--no-encrypt"])
    assert created.exit_code == 0, created.output
    assert "Encryption: NONE" in created.output
    manifest = json.loads((out / "backup.manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == 1
    assert manifest["encrypted"] is False
    verified = runner.invoke(backup, ["verify", str(out / "backup.manifest.json")])
    assert verified.exit_code == 0, verified.output