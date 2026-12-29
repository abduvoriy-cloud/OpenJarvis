"""Isolated tests for backup key recovery, escrow and rotation (OJ-P31)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner
from cryptography.fernet import Fernet

from openjarvis.cli.backup_cmd import backup
from openjarvis.core.backup import (
    backup_databases,
    backup_key_status,
    export_key_recovery_kit,
    recover_backup_key_from_kit,
    restore_databases,
    rotate_backup_key,
    verify_backup,
)

PASSPHRASE = "correct horse battery staple"


def _make_db(path: Path, rows: int = 2) -> None:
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
    _make_db(home / "memory.db")
    return home


def test_key_status_missing_valid_and_corrupted(cfg):
    missing = backup_key_status(config_dir=cfg)
    assert missing["exists"] is False and missing["valid"] is False

    out = cfg.parent / "b1"
    backup_databases(out, config_dir=cfg)
    valid = backup_key_status(config_dir=cfg)
    assert valid["exists"] is True and valid["valid"] is True
    assert len(valid["key_id"]) == 16

    (cfg / "backup.key").write_text("corrupted", encoding="utf-8")
    bad = backup_key_status(config_dir=cfg)
    assert bad["exists"] is True and bad["valid"] is False
    assert "not a valid Fernet key" in bad["error"]


def test_kit_escrow_contains_no_plaintext_and_recovers_lost_key(cfg, tmp_path):
    out = tmp_path / "b-lost"
    backup_databases(out, config_dir=cfg)
    key = (cfg / "backup.key").read_bytes().strip()
    original_id = backup_key_status(config_dir=cfg)["key_id"]
    kit = tmp_path / "escrow" / "backup-key-kit.json"
    exported = export_key_recovery_kit(kit, PASSPHRASE, config_dir=cfg)
    assert exported["key_id"] == original_id
    raw = kit.read_text(encoding="utf-8")
    assert key.decode("ascii") not in raw
    envelope = json.loads(raw)
    assert envelope["format"] == "openjarvis-backup-key-kit"
    assert envelope["kdf"] == "scrypt"
    assert "ciphertext" in envelope

    # Simulate key loss.
    (cfg / "backup.key").unlink()
    assert verify_backup(out / "backup.manifest.json")["ok"] is False
    recovered = recover_backup_key_from_kit(kit, PASSPHRASE, config_dir=cfg)
    assert recovered["recovered"] is True
    assert recovered["key_id"] == original_id
    assert (cfg / "backup.key").read_bytes().strip() == key
    assert verify_backup(out / "backup.manifest.json")["ok"] is True


def test_kit_wrong_passphrase_and_tampering_refused(cfg, tmp_path):
    out = tmp_path / "b-wrong"
    backup_databases(out, config_dir=cfg)
    kit = tmp_path / "kit.json"
    export_key_recovery_kit(kit, PASSPHRASE, config_dir=cfg)
    (cfg / "backup.key").unlink()

    with pytest.raises(RuntimeError, match="could not be decrypted"):
        recover_backup_key_from_kit(kit, "wrong passphrase 12345", config_dir=cfg)
    assert not (cfg / "backup.key").exists()

    payload = json.loads(kit.read_text(encoding="utf-8"))
    token = payload["ciphertext"]
    payload["ciphertext"] = token[:-4] + ("AAAA" if token[-4:] != "AAAA" else "BBBB")
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(RuntimeError, match="could not be decrypted"):
        recover_backup_key_from_kit(tampered, PASSPHRASE, config_dir=cfg)
    assert not (cfg / "backup.key").exists()

    # Invalid KDF parameters are rejected before running scrypt.
    payload = json.loads(kit.read_text(encoding="utf-8"))
    payload["kdf_params"]["n"] = 3
    bad_params = tmp_path / "bad-params.json"
    bad_params.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(RuntimeError, match="outside safe limits"):
        recover_backup_key_from_kit(bad_params, PASSPHRASE, config_dir=cfg)


def test_recovery_refuses_to_overwrite_unless_explicit(cfg, tmp_path):
    backup_databases(tmp_path / "b-over", config_dir=cfg)
    kit = tmp_path / "kit.json"
    export_key_recovery_kit(kit, PASSPHRASE, config_dir=cfg)
    original = (cfg / "backup.key").read_bytes()
    # Same key is recognized without overwrite.
    same = recover_backup_key_from_kit(kit, PASSPHRASE, config_dir=cfg)
    assert same["unchanged"] is True and same["recovered"] is False
    assert (cfg / "backup.key").read_bytes() == original

    # A different existing key is preserved unless --overwrite is explicit.
    (cfg / "backup.key").write_text(Fernet.generate_key().decode("ascii"), encoding="utf-8")
    before = (cfg / "backup.key").read_bytes()
    with pytest.raises(FileExistsError):
        recover_backup_key_from_kit(kit, PASSPHRASE, config_dir=cfg)
    assert (cfg / "backup.key").read_bytes() == before
    replaced = recover_backup_key_from_kit(kit, PASSPHRASE, config_dir=cfg, overwrite=True)
    assert replaced["recovered"] is True
    assert (cfg / "backup.key").read_bytes() == original


def test_short_passphrase_and_existing_kit_refused(cfg, tmp_path):
    backup_databases(tmp_path / "b-short", config_dir=cfg)
    kit = tmp_path / "kit.json"
    with pytest.raises(ValueError, match="at least 12"):
        export_key_recovery_kit(kit, "short", config_dir=cfg)
    assert not kit.exists()
    export_key_recovery_kit(kit, PASSPHRASE, config_dir=cfg)
    with pytest.raises(FileExistsError):
        export_key_recovery_kit(kit, PASSPHRASE, config_dir=cfg)


def test_rotation_preserves_old_backups_and_uses_new_key_for_new_backups(cfg, tmp_path):
    old_out = tmp_path / "backup-old"
    backup_databases(old_out, config_dir=cfg)
    old_key = (cfg / "backup.key").read_bytes()
    old_id = backup_key_status(config_dir=cfg)["key_id"]

    rotated = rotate_backup_key(config_dir=cfg)
    assert rotated["old_key_id"] == old_id
    assert rotated["new_key_id"] != old_id
    assert rotated["backups_modified"] is False
    assert Path(rotated["archived_key"]).is_file()
    assert (cfg / "backup.key").read_bytes() != old_key
    # Archived copy holds the old key for old backups; active key is new.
    assert Path(rotated["archived_key"]).read_bytes().strip() == old_key.strip()
    # Existing backup files are byte-for-byte untouched and still verify.
    assert verify_backup(old_out / "backup.manifest.json")["ok"] is True

    new_out = tmp_path / "backup-new"
    backup_databases(new_out, config_dir=cfg)
    new_manifest = json.loads((new_out / "backup.manifest.json").read_text(encoding="utf-8"))
    assert new_manifest["key_id"] == rotated["new_key_id"]

    # Even with the active key missing, archived-key lookup restores old backup
    # into a fresh isolated home without touching the active home's database.
    saved_active = (cfg / "backup.key").read_bytes()
    (cfg / "backup.key").unlink()
    fresh = tmp_path / "fresh-restore"
    fresh.mkdir()
    restored = restore_databases(old_out / "backup.manifest.json", config_dir=fresh)
    assert restored["encrypted"] is True
    assert _count(fresh / "memory.db") == 2
    assert (cfg / "backup.key").exists() is False
    (cfg / "backup.key").write_bytes(saved_active)


def test_cli_key_status_export_recover_rotate(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(cfg))
    runner = CliRunner()
    out = tmp_path / "cli-b"
    assert runner.invoke(backup, ["create", str(out), "--yes"]).exit_code == 0

    st = runner.invoke(backup, ["key", "status"])
    assert st.exit_code == 0, st.output
    assert "Status: OK" in st.output

    kit = tmp_path / "cli-kit.json"
    pf = tmp_path / "passphrase.txt"
    pf.write_text(PASSPHRASE + "\n", encoding="utf-8")
    exp = runner.invoke(
        backup, ["key", "export", str(kit), "--passphrase-file", str(pf)]
    )
    assert exp.exit_code == 0, exp.output
    assert "Recovery kit written" in exp.output

    (cfg / "backup.key").unlink()
    rec = runner.invoke(
        backup, ["key", "recover", str(kit), "--passphrase-file", str(pf)]
    )
    assert rec.exit_code == 0, rec.output
    assert "Backup key recovered" in rec.output
    assert verify_backup(out / "backup.manifest.json")["ok"] is True

    rot = runner.invoke(backup, ["key", "rotate", "--yes"])
    assert rot.exit_code == 0, rot.output
    assert "Old key archived" in rot.output
    assert verify_backup(out / "backup.manifest.json")["ok"] is True
