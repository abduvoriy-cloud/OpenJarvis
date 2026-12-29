"""``jarvis backup`` — back up and restore the built-in SQLite databases."""
from __future__ import annotations

import click
from rich.console import Console


@click.group()
def backup() -> None:
    """Back up and restore the built-in SQLite databases."""


@backup.command("create")
@click.argument("output_dir", type=click.Path(file_okay=False))
@click.option(
    "--db",
    "databases",
    multiple=True,
    help="Specific database file to include (repeatable). Default: all known product stores that exist.",
)
@click.option(
    "--key-file",
    "key_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Fernet key file to use/create (default: <OPENJARVIS_HOME>/backup.key).",
)
@click.option(
    "--no-encrypt",
    is_flag=True,
    help="Write a legacy plaintext backup instead of the default encrypted backup.",
)
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt.")
def backup_create(
    output_dir: str,
    databases: tuple[str, ...],
    key_file: str | None,
    no_encrypt: bool,
    yes: bool,
) -> None:
    """Write a consistent backup of the SQLite databases to OUTPUT_DIR.

    Uses SQLite's online backup API, so it is safe while Jarvis is running.
    Backups are encrypted with Fernet by default; the owner-only key lives in
    the OpenJarvis home (or --key-file) and is NOT stored beside the backup.
    Existing files in OUTPUT_DIR are never overwritten. A manifest with
    SHA-256 hashes is written beside the backup files.
    """
    from openjarvis.core.backup import backup_databases

    console = Console()
    if not yes and not click.confirm(
        f"Back up databases to {output_dir}?", default=False
    ):
        console.print("Backup cancelled.")
        return
    try:
        result = backup_databases(
            output_dir,
            databases=list(databases) or None,
            encrypt=not no_encrypt,
            key_path=key_file,
        )
    except (FileExistsError, FileNotFoundError, RuntimeError, OSError) as exc:
        console.print(f"[red]Database backup failed safely: {exc}[/red]")
        raise SystemExit(1)
    except Exception:
        console.print("[red]Database backup failed safely.[/red]")
        raise SystemExit(1)
    console.print(f"Backup written: {result.get('output_dir')}")
    console.print(f"Manifest: {result.get('manifest')}")
    if result.get("encrypted"):
        console.print(
            f"Encryption: Fernet; key file: {result.get('key_path')} "
            "(kept outside the backup folder — back it up separately for off-site copies)"
        )
    else:
        console.print(
            "[yellow]Encryption: NONE (legacy plaintext backup requested)[/yellow]"
        )
    for record in result.get("files") or []:
        console.print(
            f"  {record.get('file')}: {record.get('bytes')} bytes, "
            f"sha256 {str(record.get('sha256') or '')[:12]}…, "
            f"integrity {'ok' if record.get('integrity_ok') else 'CHECK FAILED'}"
        )


@backup.command("restore")
@click.argument("manifest", type=click.Path(dir_okay=False))
@click.option(
    "--key-file",
    "key_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Fernet key file for an encrypted backup (default: search OpenJarvis home).",
)
@click.option(
    "--overwrite", is_flag=True, help="Replace existing databases instead of refusing."
)
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt.")
def backup_restore(
    manifest: str, key_file: str | None, overwrite: bool, yes: bool
) -> None:
    """Restore databases from a backup MANIFEST file.

    Every backup file is hash-checked against the manifest before anything
    is written; encrypted backups are also decrypted and checked with SQLite.
    Existing databases are only replaced with --overwrite.
    """
    from openjarvis.core.backup import restore_databases

    console = Console()
    prompt = f"Restore databases from {manifest}?"
    if overwrite:
        prompt = f"Restore databases from {manifest} and REPLACE existing databases?"
    if not yes and not click.confirm(prompt, default=False):
        console.print("Restore cancelled.")
        return
    try:
        result = restore_databases(
            manifest, overwrite=overwrite, key_path=key_file
        )
    except (FileExistsError, FileNotFoundError, RuntimeError, OSError) as exc:
        console.print(f"[red]Database restore failed safely: {exc}[/red]")
        raise SystemExit(1)
    except Exception:
        console.print("[red]Database restore failed safely.[/red]")
        raise SystemExit(1)
    for name in result.get("restored") or []:
        console.print(f"Restored: {name}")
    if result.get("overwritten"):
        console.print("Existing databases were replaced as requested.")
    if result.get("encrypted"):
        console.print("Encrypted backup decrypted and integrity-checked.")


@backup.command("verify")
@click.argument("manifest", type=click.Path(dir_okay=False))
@click.option(
    "--key-file",
    "key_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Fernet key file for an encrypted backup (default: search OpenJarvis home).",
)
def backup_verify(manifest: str, key_file: str | None) -> None:
    """Verify a backup manifest (hashes + integrity) without restoring."""
    from openjarvis.core.backup import verify_backup

    console = Console()
    try:
        result = verify_backup(manifest, key_path=key_file)
    except (RuntimeError, OSError) as exc:
        console.print(f"[red]Backup verification failed safely: {exc}[/red]")
        raise SystemExit(1)
    except Exception:
        console.print("[red]Backup verification failed safely.[/red]")
        raise SystemExit(1)
    if result.get("encrypted"):
        console.print("Encryption: Fernet (encrypted backup)")
    else:
        console.print("Encryption: none (plaintext legacy backup)")
    for record in result.get("files") or []:
        status = "OK" if record.get("ok") else f"BAD ({record.get('reason')})"
        console.print(f"  {record.get('file')}: {status}")
    if result.get("ok"):
        console.print("Backup verified: all files match the manifest.")
    else:
        console.print("[red]Backup verification FAILED: see above.[/red]")
        raise SystemExit(1)


@backup.command("list")
@click.argument("backup_dir", type=click.Path(file_okay=False))
def backup_list(backup_dir: str) -> None:
    """List backup manifests found in BACKUP_DIR (newest first)."""
    from openjarvis.core.backup import list_backups

    console = Console()
    result = list_backups(backup_dir)
    backups = result.get("backups") or []
    if not backups:
        console.print(f"No backups found in {backup_dir}.")
        return
    for entry in backups:
        files = entry.get("files") or []
        mode = "encrypted" if entry.get("encrypted") else "plaintext"
        console.print(
            f"{entry.get('manifest')}: {entry.get('created_at')}, "
            f"{len(files)} file(s), {mode}"
        )
        for name in files:
            console.print(f"  {name}")


def _read_passphrase(passphrase_file: str | None, *, confirm: bool) -> str:
    """Read a recovery passphrase without echoing it or putting it in argv."""
    import click

    if passphrase_file:
        from pathlib import Path

        value = Path(passphrase_file).expanduser().read_text(encoding="utf-8").rstrip("\r\n")
        if not value:
            raise ValueError("Passphrase file is empty.")
        return value
    return click.prompt(
        "Recovery passphrase",
        hide_input=True,
        confirmation_prompt=confirm,
        type=str,
    )


@backup.group("key")
def backup_key() -> None:
    """Inspect, escrow, recover and rotate the backup encryption key."""


@backup_key.command("status")
@click.option(
    "--key-file",
    "key_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Backup key file to inspect (default: <OPENJARVIS_HOME>/backup.key).",
)
def backup_key_status_cmd(key_file: str | None) -> None:
    """Show whether the active backup key exists, is valid, and its key_id."""
    from openjarvis.core.backup import backup_key_status

    console = Console()
    try:
        result = backup_key_status(key_path=key_file)
    except (RuntimeError, OSError) as exc:
        console.print(f"[red]Backup key status failed safely: {exc}[/red]")
        raise SystemExit(1)
    console.print(f"Key file: {result.get('key_path')}")
    if not result.get("exists"):
        console.print("[yellow]Status: MISSING[/yellow]")
    elif not result.get("valid"):
        console.print("[red]Status: INVALID (not a Fernet key)[/red]")
        raise SystemExit(1)
    else:
        console.print(f"Status: OK; key_id {result.get('key_id')}")
    archived = result.get("archived_key_ids") or []
    console.print(f"Archived rotated keys: {len(archived)}")


@backup_key.command("export")
@click.argument("kit_file", type=click.Path(dir_okay=False))
@click.option(
    "--key-file",
    "key_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Backup key to escrow (default: <OPENJARVIS_HOME>/backup.key).",
)
@click.option(
    "--passphrase-file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Read the recovery passphrase from a file instead of prompting.",
)
def backup_key_export_cmd(
    kit_file: str, key_file: str | None, passphrase_file: str | None
) -> None:
    """Write a passphrase-protected recovery kit for the active backup key.

    Store KIT_FILE separately from the backups. The kit never contains the
    plaintext key, is written owner-only, and never overwrites an existing file.
    """
    from openjarvis.core.backup import export_key_recovery_kit

    console = Console()
    try:
        passphrase = _read_passphrase(passphrase_file, confirm=True)
        result = export_key_recovery_kit(kit_file, passphrase, key_path=key_file)
    except (FileExistsError, FileNotFoundError, RuntimeError, ValueError, OSError) as exc:
        console.print(f"[red]Recovery kit export failed safely: {exc}[/red]")
        raise SystemExit(1)
    console.print(f"Recovery kit written: {result.get('kit')}")
    console.print(f"key_id: {result.get('key_id')} (protect the passphrase separately)")


@backup_key.command("recover")
@click.argument("kit_file", type=click.Path(dir_okay=False))
@click.option(
    "--key-file",
    "key_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Destination key file (default: <OPENJARVIS_HOME>/backup.key).",
)
@click.option(
    "--passphrase-file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Read the recovery passphrase from a file instead of prompting.",
)
@click.option(
    "--overwrite",
    is_flag=True,
    help="Replace an existing different backup key (default: refuse).",
)
def backup_key_recover_cmd(
    kit_file: str, key_file: str | None, passphrase_file: str | None, overwrite: bool
) -> None:
    """Restore the backup key from a recovery KIT_FILE."""
    from openjarvis.core.backup import recover_backup_key_from_kit

    console = Console()
    try:
        passphrase = _read_passphrase(passphrase_file, confirm=False)
        result = recover_backup_key_from_kit(
            kit_file, passphrase, key_path=key_file, overwrite=overwrite
        )
    except (FileExistsError, FileNotFoundError, RuntimeError, ValueError, OSError) as exc:
        console.print(f"[red]Backup key recovery failed safely: {exc}[/red]")
        raise SystemExit(1)
    if result.get("unchanged"):
        console.print(f"Active backup key already matches kit: {result.get('key_path')}")
    else:
        console.print(f"Backup key recovered: {result.get('key_path')}")
    console.print(f"key_id: {result.get('key_id')}")


@backup_key.command("rotate")
@click.option(
    "--key-file",
    "key_file",
    type=click.Path(dir_okay=False),
    default=None,
    help="Backup key to rotate (default: <OPENJARVIS_HOME>/backup.key).",
)
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt.")
def backup_key_rotate_cmd(key_file: str | None, yes: bool) -> None:
    """Archive the old key and create a new backup.key; backups are untouched."""
    from openjarvis.core.backup import rotate_backup_key

    console = Console()
    if not yes and not click.confirm(
        "Rotate backup.key? Existing backups stay unchanged and remain readable via the archived old key.",
        default=False,
    ):
        console.print("Rotation cancelled.")
        return
    try:
        result = rotate_backup_key(key_path=key_file)
    except (FileExistsError, FileNotFoundError, RuntimeError, OSError) as exc:
        console.print(f"[red]Backup key rotation failed safely: {exc}[/red]")
        raise SystemExit(1)
    console.print(f"Old key archived: {result.get('archived_key')}")
    console.print(f"Active key: {result.get('key_path')} (new key_id {result.get('new_key_id')})")
    console.print("Existing backups were not modified.")
