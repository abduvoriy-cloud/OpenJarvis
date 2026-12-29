"""``jarvis credentials`` — inspect, migrate, back up and restore credentials."""

from __future__ import annotations

import click
from rich.console import Console


@click.group()
def credentials() -> None:
    """Inspect and manage saved credentials at rest."""


@credentials.command("status")
def credentials_status() -> None:
    """Show how saved credentials are stored without revealing values."""
    from openjarvis.core.credentials import credential_store_status

    console = Console()
    status = credential_store_status()
    backend_labels = {
        "keyring": "OS keyring",
        "encrypted_file": "encrypted file",
        "plaintext_file": "plaintext file",
        "none": "none",
    }
    backend = str(status.get("backend") or "none")
    console.print(f"Storage backend: {backend_labels.get(backend, backend)}")
    console.print(f"Store path: {status.get('path')}")
    console.print(f"Credentials stored: {'yes' if status.get('stored') else 'no'}")
    console.print(
        "Encrypted at rest: yes" if status.get("encrypted") else "Encrypted at rest: no"
    )
    console.print(
        "OS keyring available: yes"
        if status.get("keyring_available")
        else "OS keyring available: no"
    )
    console.print(
        "Encryption package available: yes"
        if status.get("crypto_available")
        else "Encryption package available: no"
    )
    if status.get("reason"):
        console.print(f"[red]Credential store unreadable: {status['reason']}[/red]")
        raise SystemExit(1)


@credentials.command("migrate")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt.")
def credentials_migrate(yes: bool) -> None:
    """Move plaintext credentials to the OS keyring or an encrypted file.

    Existing files are left untouched on errors or conflicts. No secret values
    are displayed.
    """
    from openjarvis.core.credentials import migrate_credentials

    console = Console()
    if not yes and not click.confirm(
        "Migrate saved credentials to the most secure available store?",
        default=False,
    ):
        console.print("Migration cancelled.")
        return
    try:
        result = migrate_credentials()
    except (RuntimeError, OSError, ValueError) as exc:
        console.print(f"[red]Credential migration failed safely: {exc}[/red]")
        raise SystemExit(1)
    except Exception:
        console.print("[red]Credential migration failed safely.[/red]")
        raise SystemExit(1)

    console.print(f"Tool credentials: {result.get('tool_store', 'none')}")
    connectors = result.get("connectors") or {}
    if connectors:
        console.print(f"Connector credentials checked: {len(connectors)}")
        for filename, outcome in sorted(connectors.items()):
            console.print(f"  {filename}: {outcome}")
    else:
        console.print("Connector credentials checked: 0")
    errors = result.get("errors") or []
    if errors:
        console.print(
            "[yellow]Some credential files were left untouched: "
            + ", ".join(errors)
            + "[/yellow]"
        )
        raise SystemExit(1)


@credentials.command("backup")
@click.argument("output", type=click.Path(dir_okay=False))
@click.option(
    "--include-keyring",
    is_flag=True,
    help="Also include secrets stored in the OS keyring.",
)
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt.")
def credentials_backup(output: str, include_keyring: bool, yes: bool) -> None:
    """Write an encrypted backup of saved credentials.

    The backup is encrypted with a newly generated key saved beside it at
    OUTPUT.key. Existing output or key files are never overwritten. OS keyring
    entries are skipped unless --include-keyring is passed.
    """
    from openjarvis.core.credentials import backup_credentials

    console = Console()
    if not yes and not click.confirm(
        f"Write an encrypted credential backup to {output}?",
        default=False,
    ):
        console.print("Backup cancelled.")
        return
    try:
        result = backup_credentials(output, include_keyring=include_keyring)
    except (RuntimeError, OSError, ValueError) as exc:
        console.print(f"[red]Credential backup failed safely: {exc}[/red]")
        raise SystemExit(1)
    except Exception:
        console.print("[red]Credential backup failed safely.[/red]")
        raise SystemExit(1)

    console.print(f"Backup written: {result.get('output')}")
    console.print(f"Backup key: {result.get('key_path')}")
    console.print("Keep the backup and its key file together; the key is required to restore.")
    console.print(f"Tool credential sections: {result.get('tool_sections', 0)}")
    console.print(f"Connector credential files: {result.get('connector_secrets', 0)}")
    skipped = result.get("skipped_keyring") or []
    if skipped:
        console.print(
            "OS keyring entries skipped (pass --include-keyring to include them): "
            + ", ".join(skipped)
        )


@credentials.command("restore")
@click.argument("backup", type=click.Path(dir_okay=False))
@click.option(
    "--overwrite",
    is_flag=True,
    help="Replace existing credentials instead of refusing.",
)
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt.")
def credentials_restore(backup: str, overwrite: bool, yes: bool) -> None:
    """Restore credentials from an encrypted backup.

    The backup file and its .key file are validated before anything is
    written. Existing credentials are only replaced when --overwrite is given.
    """
    from openjarvis.core.credentials import restore_credentials

    console = Console()
    prompt = f"Restore credentials from {backup}?"
    if overwrite:
        prompt = f"Restore credentials from {backup} and replace existing credentials?"
    if not yes and not click.confirm(prompt, default=False):
        console.print("Restore cancelled.")
        return
    try:
        result = restore_credentials(backup, overwrite=overwrite)
    except (FileNotFoundError, FileExistsError, RuntimeError, OSError, ValueError) as exc:
        console.print(f"[red]Credential restore failed safely: {exc}[/red]")
        raise SystemExit(1)
    except Exception:
        console.print("[red]Credential restore failed safely.[/red]")
        raise SystemExit(1)

    console.print(f"Tool credential sections restored: {result.get('tool_sections', 0)}")
    console.print(
        f"Connector credential files restored: {result.get('connector_secrets', 0)}"
    )
    if result.get("overwritten"):
        console.print("Existing credentials were replaced as requested.")
