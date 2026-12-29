"""Built-in SQLite database backup/restore for the personal install.

Uses SQLite's online backup API for a consistent snapshot even while live,
writes a JSON manifest with SHA-256 per file, and restore validates hashes
before touching anything. Credentials are excluded (they have their own
encrypted backup: ``jarvis credentials backup``).

Encryption
----------
New backups are Fernet-encrypted by default (manifest version 2). The Fernet
key is owner-only and lives in the OpenJarvis home (``<OPENJARVIS_HOME>/backup.key``)
rather than inside the backup folder, so a copied backup directory does not
carry its own decryption key. Pass an explicit ``key_path`` / ``--key-file``
to use a key stored elsewhere. Legacy plaintext manifests (version 1, or
version 2 with ``encrypted: false``) remain readable, verifiable and
restorable for backward compatibility.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

BACKUP_FORMAT = "openjarvis-sqlite-backup"
#: Legacy plaintext manifest version (still verify/restore-compatible).
BACKUP_VERSION = 1
#: Encrypted manifest version (default for new backups).
ENCRYPTED_BACKUP_VERSION = 2
KEY_FILE_NAME = "backup.key"
#: Owner-only archive of rotated keys, named by non-secret key fingerprint.
KEY_ARCHIVE_DIR = "backup.keys"
KEY_KIT_FORMAT = "openjarvis-backup-key-kit"
KEY_KIT_VERSION = 1
#: Minimum recovery passphrase length (the passphrase never unlocks backups
#: directly; it only protects the exported recovery kit).
MIN_RECOVERY_PASSPHRASE = 12
KNOWN_DATABASES: tuple[str, ...] = (
    "memory.db", "telemetry.db", "traces.db", "history.db",
    "audit.db", "sessions.db", "optimize.db", "agents.db",
)


def _fernet():
    """Return the ``Fernet`` class, or ``None`` when crypto is unavailable."""
    try:
        from cryptography.fernet import Fernet
    except Exception:  # pragma: no cover - optional dependency guard
        return None
    return Fernet


def _key_id(key: bytes) -> str:
    """Non-secret fingerprint so a wrong key fails with a clear message."""
    return hashlib.sha256(key).hexdigest()[:16]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _sqlite_sanity(path: Path) -> bool:
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except (sqlite3.Error, OSError, ValueError):
        return False
    try:
        row = conn.execute("PRAGMA quick_check").fetchone()
        return bool(row) and str(row[0]).lower() == "ok"
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def _sqlite_sanity_bytes(data: bytes) -> bool:
    """Check an in-memory SQLite image without writing plaintext to disk."""
    if not data:
        return False
    try:
        conn = sqlite3.connect(":memory:")
    except sqlite3.Error:
        return False
    try:
        try:
            conn.deserialize(bytes(data))
        except AttributeError:  # pragma: no cover - Python < 3.11 fallback
            return _sqlite_sanity_bytes_via_temp(bytes(data))
        except (sqlite3.Error, ValueError):
            return False
        row = conn.execute("PRAGMA quick_check").fetchone()
        return bool(row) and str(row[0]).lower() == "ok"
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def _sqlite_sanity_bytes_via_temp(data: bytes) -> bool:  # pragma: no cover
    """Fallback for Python versions without ``Connection.deserialize``."""
    import tempfile

    fd, name = tempfile.mkstemp(prefix=".oj-backup-check-", suffix=".db")
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        if os.name == "nt":
            try:
                from openjarvis.security.file_utils import restrict_to_current_user

                restrict_to_current_user(path)
            except Exception:
                pass
        else:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        return _sqlite_sanity(path)
    except OSError:
        return False
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _backup_one(source: Path, dest: Path) -> dict[str, Any]:
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    # Closing the destination connection can leave -wal/-shm sidecars behind;
    # the .bak must be a single self-contained file (clean checkpoint/delete the
    # journal so the main file alone carries every committed page).
    _fold_sidecars(dest)
    return {
        "file": dest.name,
        "source": str(source),
        "sha256": _sha256_file(dest),
        "bytes": dest.stat().st_size,
        "integrity_ok": _sqlite_sanity(dest),
        "encrypted": False,
    }


def _backup_bytes(source: Path) -> bytes:
    """Return a self-contained SQLite image of *source* without touching disk.

    The online backup API is used so a live WAL database is snapshotted
    consistently. ``VACUUM`` on the in-memory copy normalizes a WAL header
    into a rollback-journal image (all committed WAL pages are already copied)
    so the serialized bytes can be reopened anywhere without sidecars.
    """
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    try:
        mem = sqlite3.connect(":memory:")
        try:
            src.backup(mem)
            mem.execute("VACUUM")
            return bytes(mem.serialize())
        finally:
            mem.close()
    finally:
        src.close()


def _backup_one_encrypted(
    source: Path, dest: Path, *, key: bytes, fernet_cls: Any
) -> dict[str, Any]:
    from openjarvis.security.file_utils import secure_write_text

    plaintext = _backup_bytes(source)
    integrity_ok = _sqlite_sanity_bytes(plaintext)
    if not integrity_ok:
        raise RuntimeError(
            f"Database snapshot failed its integrity check: {source.name}"
        )
    token = fernet_cls(key).encrypt(plaintext).decode("ascii")
    # Fernet tokens are ASCII text, so the owner-only atomic text writer can
    # persist the ciphertext without ever writing plaintext to the backup dir.
    secure_write_text(dest, token, mode=0o600, encoding="utf-8")
    return {
        "file": dest.name,
        "source": str(source),
        "sha256": _sha256_file(dest),
        "bytes": dest.stat().st_size,
        "integrity_ok": integrity_ok,
        "encrypted": True,
        "plaintext_sha256": hashlib.sha256(plaintext).hexdigest(),
        "plaintext_bytes": len(plaintext),
    }


def _atomic_replace(staging: Path, target: Path) -> None:
    """Atomically replace ``target`` with ``staging`` (same-volume safe)."""
    tmpname = target.with_name(f".{target.name}.replace-tmp-{os.getpid()}")
    shutil.copyfile(staging, tmpname)
    os.replace(tmpname, target)
    try:
        staging.unlink(missing_ok=True)
    except OSError:
        pass


def _fold_sidecars(path: Path) -> None:
    """Checkpoint any WAL in ``path`` into the main file and remove sidecars."""
    wal = path.with_name(path.name + "-wal")
    shm = path.with_name(path.name + "-shm")
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    for sidecar in (wal, shm):
        try:
            sidecar.unlink(missing_ok=True)
        except OSError:
            pass


def _load_key_file(path: Path, fernet_cls: Any) -> bytes:
    key = path.read_bytes().strip()
    try:
        fernet_cls(key)
    except Exception as exc:
        raise RuntimeError(
            f"Backup key file is not a valid Fernet key: {path}"
        ) from exc
    return key


def _load_or_create_key(key_path: Path, fernet_cls: Any) -> bytes:
    """Load the backup key, creating it owner-only when absent.

    An existing key file is never overwritten; an invalid existing file is a
    hard error rather than a reason to silently replace (and orphan) it.
    """
    if key_path.exists():
        return _load_key_file(key_path, fernet_cls)
    from openjarvis.security.file_utils import secure_mkdir, secure_write_text

    key = fernet_cls.generate_key()
    secure_mkdir(key_path.parent, mode=0o700)
    secure_write_text(key_path, key.decode("ascii"), mode=0o600, encoding="utf-8")
    return key


def _resolve_backup_key(
    *,
    manifest_file: Path,
    payload: dict[str, Any],
    key_path: str | Path | None,
) -> tuple[bytes | None, str | None]:
    """Locate and validate the backup key. Returns ``(key, reason)``."""
    fernet_cls = _fernet()
    if fernet_cls is None:
        return None, "cryptography package unavailable"
    candidates: list[Path] = []
    if key_path is not None:
        candidates.append(Path(key_path).expanduser())
    else:
        try:
            from openjarvis.core.paths import get_config_dir

            candidates.append(get_config_dir() / KEY_FILE_NAME)
        except Exception:
            pass
        recorded = payload.get("config_dir")
        if isinstance(recorded, str) and recorded:
            candidates.append(Path(recorded) / KEY_FILE_NAME)
        candidates.append(manifest_file.parent / KEY_FILE_NAME)
    expected_key_id = str(payload.get("key_id") or "")
    # After key rotation, older backups stay readable through archived keys.
    # Only the non-secret key_id from the manifest selects the archive file.
    if key_path is None and expected_key_id and expected_key_id.isalnum():
        for base in list(candidates):
            candidates.append(base.parent / KEY_ARCHIVE_DIR / f"{expected_key_id}.key")
        try:
            from openjarvis.core.paths import get_config_dir

            archived = get_config_dir() / KEY_ARCHIVE_DIR / f"{expected_key_id}.key"
            candidates.append(archived)
        except Exception:
            pass
    seen: set[str] = set()
    last_reason: str | None = None
    for candidate in candidates:
        key_str = str(candidate)
        if key_str in seen:
            continue
        seen.add(key_str)
        if not candidate.is_file():
            continue
        try:
            key = candidate.read_bytes().strip()
            fernet_cls(key)
        except Exception:
            last_reason = "key file is not a valid Fernet key"
            if key_path is not None:
                return None, last_reason
            continue
        if expected_key_id and _key_id(key) != expected_key_id:
            last_reason = "key does not match manifest key_id"
            if key_path is not None:
                return None, last_reason
            continue
        return key, None
    if key_path is not None:
        return None, last_reason or "key file not found at the given path"
    return None, last_reason or "backup key file not found (pass --key-file)"


def _manifest_encrypted(payload: dict[str, Any]) -> bool:
    return (
        payload.get("version") == ENCRYPTED_BACKUP_VERSION
        and payload.get("encrypted") is True
    )


def _write_manifest(manifest_path: Path, payload: dict[str, Any]) -> None:
    temporary = manifest_path.with_name(
        f".{manifest_path.name}.tmp-{os.getpid()}"
    )
    try:
        temporary.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        os.replace(temporary, manifest_path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def backup_databases(
    output_dir: str | Path,
    *,
    databases: list[str | Path] | None = None,
    config_dir: Path | None = None,
    encrypt: bool = True,
    key_path: str | Path | None = None,
) -> dict[str, Any]:
    """Back up SQLite databases into output_dir, never overwriting existing files.

    Encrypted with a Fernet key by default; pass ``encrypt=False`` for a legacy
    plaintext backup. The default key lives at ``<config_dir>/backup.key``
    (owner-only) and is kept out of the backup directory.
    """
    from openjarvis.core.paths import get_config_dir
    from openjarvis.security.file_utils import secure_mkdir

    cfg_dir = config_dir or get_config_dir()
    out_dir = Path(output_dir).expanduser()
    manifest_path = out_dir / "backup.manifest.json"
    if databases:
        sources: list[Path] = []
        for item in databases:
            candidate = Path(item).expanduser()
            if not candidate.is_absolute():
                candidate = cfg_dir / candidate
            if not candidate.is_file():
                raise FileNotFoundError(f"Database not found: {candidate}")
            sources.append(candidate)
    else:
        sources = [
            cfg_dir / name for name in KNOWN_DATABASES if (cfg_dir / name).is_file()
        ]
    if not sources:
        raise FileNotFoundError(
            f"No databases found to back up under {cfg_dir}. Pass an explicit --db path, or run the product once to create its stores."
        )
    targets = [out_dir / f"{p.name}.bak" for p in sources]
    for target in targets:
        if target.exists():
            raise FileExistsError(f"Refusing to overwrite an existing backup: {target}")
    if manifest_path.exists():
        raise FileExistsError(f"Refusing to overwrite an existing manifest: {manifest_path}")

    fernet_cls = None
    key: bytes | None = None
    resolved_key_path: Path | None = None
    if encrypt:
        fernet_cls = _fernet()
        if fernet_cls is None:
            raise RuntimeError(
                "Encrypted database backup requires the 'cryptography' package; run `uv sync` and try again (or pass --no-encrypt for a legacy plaintext backup)."
            )
        resolved_key_path = (
            Path(key_path).expanduser() if key_path is not None else cfg_dir / KEY_FILE_NAME
        )
        key = _load_or_create_key(resolved_key_path, fernet_cls)

    secure_mkdir(out_dir)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    records: list[dict[str, Any]] = []
    written: list[Path] = []
    try:
        for source, target in zip(sources, targets, strict=True):
            if encrypt and key is not None and fernet_cls is not None:
                records.append(
                    _backup_one_encrypted(
                        source, target, key=key, fernet_cls=fernet_cls
                    )
                )
            else:
                records.append(_backup_one(source, target))
            written.append(target)
        manifest: dict[str, Any] = {
            "format": BACKUP_FORMAT,
            "version": ENCRYPTED_BACKUP_VERSION if encrypt else BACKUP_VERSION,
            "created_at": stamp,
            "config_dir": str(cfg_dir),
            "encrypted": bool(encrypt),
            "encryption": "fernet" if encrypt else None,
            "key_id": _key_id(key) if key is not None else None,
            "files": records,
        }
        _write_manifest(manifest_path, manifest)
    except Exception:
        for path in written:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    return {
        "output_dir": str(out_dir),
        "manifest": str(manifest_path),
        "created_at": stamp,
        "files": records,
        "backed_up": len(records),
        "encrypted": bool(encrypt),
        "key_path": str(resolved_key_path) if resolved_key_path is not None else None,
    }


def verify_backup(
    manifest_path: str | Path,
    *,
    config_dir: Path | None = None,
    key_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify a backup manifest without writing anything.

    Checks manifest format/version, that every listed ``.bak`` file exists,
    its SHA-256 matches, and (for encrypted backups) that it decrypts with the
    key and passes SQLite ``quick_check``. Plaintext legacy manifests still
    verify directly. Returns per-file results; ``ok`` is True only when every
    file passes.
    """
    manifest_file = Path(manifest_path).expanduser()
    backup_dir = manifest_file.parent
    payload = _load_manifest(manifest_file)
    manifest_encrypted = _manifest_encrypted(payload)
    fernet_cls = None
    key: bytes | None = None
    key_reason: str | None = None
    if manifest_encrypted:
        fernet_cls = _fernet()
        if fernet_cls is None:
            key_reason = "cryptography package unavailable"
        else:
            key, key_reason = _resolve_backup_key(
                manifest_file=manifest_file, payload=payload, key_path=key_path
            )
    files: list[dict[str, Any]] = []
    for record in payload["files"]:
        if not isinstance(record, dict):
            files.append({"file": "?", "ok": False, "reason": "malformed record"})
            continue
        name = str(record.get("file") or "")
        if not name or Path(name).name != name or not name.endswith(".bak"):
            files.append({"file": name or "?", "ok": False, "reason": "unsafe file name"})
            continue
        backup_file = backup_dir / name
        if not backup_file.is_file():
            files.append({"file": name, "ok": False, "reason": "missing"})
            continue
        expected = str(record.get("sha256") or "")
        actual = _sha256_file(backup_file)
        if actual != expected:
            files.append(
                {
                    "file": name,
                    "ok": False,
                    "reason": "sha256 mismatch",
                    "expected": expected[:12],
                    "actual": actual[:12],
                }
            )
            continue
        if manifest_encrypted:
            if key is None or fernet_cls is None:
                files.append(
                    {
                        "file": name,
                        "ok": False,
                        "reason": key_reason or "backup key unavailable",
                    }
                )
                continue
            try:
                plaintext = fernet_cls(key).decrypt(backup_file.read_bytes().strip())
            except Exception:
                files.append(
                    {
                        "file": name,
                        "ok": False,
                        "reason": "decryption failed (wrong key or tampered)",
                    }
                )
                continue
            expected_plain = str(record.get("plaintext_sha256") or "")
            if expected_plain and hashlib.sha256(plaintext).hexdigest() != expected_plain:
                files.append(
                    {
                        "file": name,
                        "ok": False,
                        "reason": "plaintext sha256 mismatch",
                    }
                )
                continue
            integrity_ok = _sqlite_sanity_bytes(plaintext)
        else:
            integrity_ok = _sqlite_sanity(backup_file)
        files.append(
            {
                "file": name,
                "ok": bool(integrity_ok),
                "reason": "ok" if integrity_ok else "quick_check failed",
                "bytes": backup_file.stat().st_size,
            }
        )
    return {
        "manifest": str(manifest_file),
        "created_at": payload.get("created_at"),
        "encrypted": manifest_encrypted,
        "ok": all(f.get("ok") for f in files) and bool(files),
        "files": files,
    }


def list_backups(backup_dir: str | Path) -> dict[str, Any]:
    """List backup manifests found in a directory (newest first)."""
    directory = Path(backup_dir).expanduser()
    if not directory.is_dir():
        return {"directory": str(directory), "backups": []}
    found: list[dict[str, Any]] = []
    for manifest_path in sorted(
        directory.glob("*.manifest.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        try:
            payload = _load_manifest(manifest_path)
        except (RuntimeError, OSError):
            continue
        found.append(
            {
                "manifest": str(manifest_path),
                "created_at": payload.get("created_at"),
                "files": [
                    str(r.get("file"))
                    for r in payload.get("files") or []
                    if isinstance(r, dict)
                ],
                "config_dir": payload.get("config_dir"),
                "encrypted": _manifest_encrypted(payload),
            }
        )
    return {"directory": str(directory), "backups": found}


def _load_manifest(manifest_path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Backup manifest is unreadable: {manifest_path}") from exc
    if not isinstance(payload, dict) or payload.get("format") != BACKUP_FORMAT:
        raise RuntimeError("Not an OpenJarvis database backup manifest.")
    version = payload.get("version")
    if version not in (BACKUP_VERSION, ENCRYPTED_BACKUP_VERSION):
        raise RuntimeError(f"Unsupported backup manifest version: {version!r}")
    if version == ENCRYPTED_BACKUP_VERSION:
        encrypted = payload.get("encrypted")
        if not isinstance(encrypted, bool):
            raise RuntimeError("Backup manifest is missing its encryption flag.")
        if encrypted and payload.get("encryption") != "fernet":
            raise RuntimeError(
                f"Unsupported backup encryption: {payload.get('encryption')!r}"
            )
    elif payload.get("encrypted") is True:
        # A version 1 manifest cannot carry encryption. Do not let a forged
        # flag make verify skip the plaintext quick_check.
        raise RuntimeError("Version 1 backup manifest cannot be encrypted.")
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        raise RuntimeError("Backup manifest lists no files.")
    return payload


def restore_databases(
    manifest_path: str | Path,
    *,
    config_dir: Path | None = None,
    overwrite: bool = False,
    key_path: str | Path | None = None,
) -> dict[str, Any]:
    """Restore databases from a backup manifest, validating hashes first."""
    from openjarvis.core.paths import get_config_dir

    manifest_file = Path(manifest_path).expanduser()
    backup_dir = manifest_file.parent
    payload = _load_manifest(manifest_file)
    # Restore into the caller's explicit directory or the active OpenJarvis
    # home. Never trust the manifest's recorded config_dir as a write target:
    # that would let a moved/foreign backup direct writes to an arbitrary
    # directory (and breaks restoring onto a new home/machine).
    cfg_dir = Path(config_dir) if config_dir is not None else get_config_dir()
    manifest_encrypted = _manifest_encrypted(payload)
    fernet_cls = None
    key: bytes | None = None
    if manifest_encrypted:
        fernet_cls = _fernet()
        if fernet_cls is None:
            raise RuntimeError(
                "Encrypted backup restore requires the 'cryptography' package; run `uv sync` and try again"
            )
        key, key_reason = _resolve_backup_key(
            manifest_file=manifest_file, payload=payload, key_path=key_path
        )
        if key is None:
            raise RuntimeError(
                f"Cannot restore encrypted backup: {key_reason or 'backup key unavailable'}."
            )
    plan: list[tuple[Path, Path]] = []
    for record in payload["files"]:
        if not isinstance(record, dict):
            raise RuntimeError("Backup manifest contains a malformed file record.")
        name = str(record.get("file") or "")
        if not name or Path(name).name != name or not name.endswith(".bak"):
            raise RuntimeError(f"Backup manifest has an unsafe file name: {name!r}")
        backup_file = backup_dir / name
        if not backup_file.is_file():
            raise RuntimeError(f"Backup file is missing: {backup_file}")
        expected = str(record.get("sha256") or "")
        if _sha256_file(backup_file) != expected:
            raise RuntimeError(
                f"Backup file {name} does not match its manifest SHA-256; refusing to restore."
            )
        if manifest_encrypted and key is not None and fernet_cls is not None:
            try:
                plaintext = fernet_cls(key).decrypt(backup_file.read_bytes().strip())
            except Exception as exc:
                raise RuntimeError(
                    f"Backup file {name} could not be decrypted (wrong key or tampered data); refusing to restore."
                ) from exc
            expected_plain = str(record.get("plaintext_sha256") or "")
            if (
                expected_plain
                and hashlib.sha256(plaintext).hexdigest() != expected_plain
            ):
                raise RuntimeError(
                    f"Backup file {name} decrypted content does not match its manifest hash; refusing to restore."
                )
            if not _sqlite_sanity_bytes(plaintext):
                raise RuntimeError(
                    f"Backup file {name} failed its SQLite integrity check; refusing to restore."
                )
            del plaintext
        target = cfg_dir / name[: -len(".bak")]
        if target.exists() and not overwrite:
            raise FileExistsError(
                f"Refusing to overwrite an existing database without --overwrite: {target}"
            )
        plan.append((backup_file, target))
    cfg_dir.mkdir(parents=True, exist_ok=True)
    restored: list[str] = []
    staged: list[tuple[Path, Path]] = []
    try:
        for backup_file, target in plan:
            staging = target.with_name(f".{target.name}.restore-tmp")
            if manifest_encrypted and key is not None and fernet_cls is not None:
                plaintext = fernet_cls(key).decrypt(backup_file.read_bytes().strip())
                staging.write_bytes(plaintext)
            else:
                shutil.copyfile(backup_file, staging)
            if not _sqlite_sanity(staging):
                raise RuntimeError(
                    f"Restored database failed its integrity check: {target.name}"
                )
            staged.append((staging, target))
        for staging, target in staged:
            for suffix in ("-wal", "-shm"):
                sidecar = target.with_name(target.name + suffix)
                try:
                    sidecar.unlink(missing_ok=True)
                except OSError:
                    pass
            # Replace via a unique temp name + os.replace: on Windows a direct
            # replace onto a live database file can be denied while the file
            # still has a handle open; the two-step same-volume rename is safer.
            _atomic_replace(staging, target)
            restored.append(target.name)
    except Exception:
        for staging, _t in staged:
            try:
                staging.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    return {
        "manifest": str(manifest_file),
        "config_dir": str(cfg_dir),
        "restored": restored,
        "overwritten": bool(overwrite),
        "encrypted": manifest_encrypted,
    }


# -- backup key recovery / escrow / rotation -------------------------------

def _key_paths(key_path: str | Path | None, config_dir: Path | None) -> tuple[Path, Path]:
    """Return (active key path, owner-only key archive directory)."""
    if key_path is not None:
        active = Path(key_path).expanduser()
    else:
        if config_dir is None:
            from openjarvis.core.paths import get_config_dir

            config_dir = get_config_dir()
        active = Path(config_dir).expanduser() / KEY_FILE_NAME
    return active, active.parent / KEY_ARCHIVE_DIR


def _read_valid_key(path: Path, fernet_cls: Any) -> bytes:
    if not path.is_file():
        raise FileNotFoundError(f"Backup key file not found: {path}")
    return _load_key_file(path, fernet_cls)


def _derive_kit_key(passphrase: str, salt: bytes, *, n: int, r: int, p: int) -> bytes:
    if not isinstance(passphrase, str) or len(passphrase) < MIN_RECOVERY_PASSPHRASE:
        raise ValueError(
            f"Recovery passphrase must be at least {MIN_RECOVERY_PASSPHRASE} characters."
        )
    raw = hashlib.scrypt(
        passphrase.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=256 * 1024 * 1024, dklen=32
    )
    return base64.urlsafe_b64encode(raw)


def backup_key_status(
    *, key_path: str | Path | None = None, config_dir: Path | None = None
) -> dict[str, Any]:
    """Report whether the active backup key exists and is a valid Fernet key.

    Never returns key material, only existence, validity, the non-secret
    key fingerprint and the count of archived (rotated) keys.
    """
    active, archive_dir = _key_paths(key_path, config_dir)
    archived: list[str] = []
    if archive_dir.is_dir():
        for item in sorted(archive_dir.glob("*.key")):
            payload = item.read_bytes().strip()
            try:
                _fernet()(payload)
            except Exception:
                continue
            archived.append(_key_id(payload))
    result: dict[str, Any] = {
        "key_path": str(active),
        "exists": active.is_file(),
        "valid": False,
        "key_id": None,
        "archive_dir": str(archive_dir),
        "archived_key_ids": archived,
    }
    if not active.is_file():
        return result
    try:
        key = active.read_bytes().strip()
        _fernet()(key)
    except Exception:
        result["error"] = "key file is not a valid Fernet key"
        return result
    result["valid"] = True
    result["key_id"] = _key_id(key)
    return result


def export_key_recovery_kit(
    output_path: str | Path,
    passphrase: str,
    *,
    key_path: str | Path | None = None,
    config_dir: Path | None = None,
) -> dict[str, Any]:
    """Write a passphrase-protected escrow copy of the active backup key.

    The kit contains the Fernet key encrypted under a scrypt-derived key
    (n=2**14, r=8, p=1, random 16-byte salt). It is written owner-only and
    never overwrites an existing file. Store it separately from the backups:
    anyone holding both the kit and its passphrase can decrypt the backups.
    """
    from openjarvis.security.file_utils import secure_write_text

    fernet_cls = _fernet()
    if fernet_cls is None:
        raise RuntimeError("Backup key recovery requires the 'cryptography' package; run `uv sync` and try again")
    active, _archive = _key_paths(key_path, config_dir)
    key = _read_valid_key(active, fernet_cls)
    dest = Path(output_path).expanduser()
    if dest.exists():
        raise FileExistsError(f"Refusing to overwrite an existing recovery kit: {dest}")
    n, r, p = 2**14, 8, 1
    salt = os.urandom(16)
    derived = _derive_kit_key(passphrase, salt, n=n, r=r, p=p)
    token = fernet_cls(derived).encrypt(key).decode("ascii")
    envelope = {
        "format": KEY_KIT_FORMAT,
        "version": KEY_KIT_VERSION,
        "kdf": "scrypt",
        "kdf_params": {"n": n, "r": r, "p": p, "dklen": 32},
        "salt": base64.urlsafe_b64encode(salt).decode("ascii"),
        "key_id": _key_id(key),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ciphertext": token,
    }
    secure_write_text(
        dest, json.dumps(envelope, indent=2, sort_keys=True) + "\n", mode=0o600, encoding="utf-8"
    )
    return {
        "kit": str(dest),
        "key_id": envelope["key_id"],
        "created_at": envelope["created_at"],
        "kdf": "scrypt",
    }


def recover_backup_key_from_kit(
    kit_path: str | Path,
    passphrase: str,
    *,
    key_path: str | Path | None = None,
    config_dir: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Restore the active backup key from a passphrase-protected kit.

    Refuses a wrong passphrase, a tampered/malformed kit, or an invalid
    recovered key. An existing active key is never overwritten unless
    `overwrite=True`; a missing active key is recreated owner-only.
    """
    from openjarvis.security.file_utils import secure_mkdir, secure_write_text

    fernet_cls = _fernet()
    if fernet_cls is None:
        raise RuntimeError("Backup key recovery requires the 'cryptography' package; run `uv sync` and try again")
    source = Path(kit_path).expanduser()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Recovery kit is unreadable: {source}") from exc
    if not isinstance(payload, dict) or payload.get("format") != KEY_KIT_FORMAT:
        raise RuntimeError("Not an OpenJarvis backup key recovery kit.")
    if payload.get("version") != KEY_KIT_VERSION:
        raise RuntimeError(f"Unsupported recovery kit version: {payload.get('version')!r}")
    if payload.get("kdf") != "scrypt":
        raise RuntimeError(f"Unsupported recovery kit KDF: {payload.get('kdf')!r}")
    params = payload.get("kdf_params")
    if not isinstance(params, dict):
        raise RuntimeError("Recovery kit is missing KDF parameters.")
    try:
        n, r, p, dklen = (int(params[k]) for k in ("n", "r", "p", "dklen"))
        salt = base64.urlsafe_b64decode(str(payload.get("salt") or "").encode("ascii"))
        token = str(payload.get("ciphertext") or "").encode("ascii")
    except Exception as exc:
        raise RuntimeError("Recovery kit parameters are malformed.") from exc
    if (
        n < 2**13 or n > 2**20 or n & (n - 1)
        or r < 1 or r > 32 or p < 1 or p > 16 or dklen != 32 or len(salt) != 16 or not token
    ):
        raise RuntimeError("Recovery kit parameters are outside safe limits.")
    try:
        derived = _derive_kit_key(passphrase, salt, n=n, r=r, p=p)
        key = fernet_cls(derived).decrypt(token).strip()
        fernet_cls(key)
    except Exception as exc:
        raise RuntimeError(
            "Recovery kit could not be decrypted (wrong passphrase or tampered kit)."
        ) from exc
    expected = str(payload.get("key_id") or "")
    if expected and _key_id(key) != expected:
        raise RuntimeError("Recovered key does not match the kit key_id.")
    active, _archive = _key_paths(key_path, config_dir)
    existed = active.is_file()
    if existed:
        current = active.read_bytes().strip()
        if current == key:
            return {
                "key_path": str(active),
                "key_id": _key_id(key),
                "recovered": False,
                "unchanged": True,
            }
        if not overwrite:
            raise FileExistsError(
                f"Refusing to overwrite an existing backup key: {active} (pass --overwrite to replace it)"
            )
    secure_mkdir(active.parent, mode=0o700)
    if existed:
        # Atomic replacement: write a sibling temp owner-only, then rename.
        staging = active.with_name(f".{active.name}.recover-tmp-{os.getpid()}")
        secure_write_text(staging, key.decode("ascii"), mode=0o600, encoding="utf-8")
        try:
            os.replace(staging, active)
        finally:
            try:
                staging.unlink(missing_ok=True)
            except OSError:
                pass
    else:
        secure_write_text(active, key.decode("ascii"), mode=0o600, encoding="utf-8")
    return {
        "key_path": str(active),
        "key_id": _key_id(key),
        "recovered": True,
        "unchanged": False,
    }


def rotate_backup_key(
    *,
    key_path: str | Path | None = None,
    config_dir: Path | None = None,
) -> dict[str, Any]:
    """Archive the active backup key and create a fresh one.

    Existing backups are never modified. The old key is preserved under
    `backup.keys/<old-key-id>.key` (owner-only) and backup verify/restore
    automatically find it by the manifest's non-secret `key_id`. New backups
    use the new active `backup.key`.
    """
    from openjarvis.security.file_utils import secure_mkdir, secure_write_text

    fernet_cls = _fernet()
    if fernet_cls is None:
        raise RuntimeError("Backup key rotation requires the 'cryptography' package; run `uv sync` and try again")
    active, archive_dir = _key_paths(key_path, config_dir)
    old_key = _read_valid_key(active, fernet_cls)
    old_id = _key_id(old_key)
    secure_mkdir(archive_dir, mode=0o700)
    archive = archive_dir / f"{old_id}.key"
    if archive.exists():
        existing = archive.read_bytes().strip()
        if existing != old_key:
            raise FileExistsError(f"Refusing to overwrite a different archived key: {archive}")
    else:
        secure_write_text(archive, old_key.decode("ascii"), mode=0o600, encoding="utf-8")
    new_key = fernet_cls.generate_key()
    staging = active.with_name(f".{active.name}.rotate-tmp-{os.getpid()}")
    secure_write_text(staging, new_key.decode("ascii"), mode=0o600, encoding="utf-8")
    try:
        os.replace(staging, active)
    finally:
        try:
            staging.unlink(missing_ok=True)
        except OSError:
            pass
    return {
        "key_path": str(active),
        "old_key_id": old_id,
        "new_key_id": _key_id(new_key),
        "archived_key": str(archive),
        "backups_modified": False,
    }
