"""``jarvis vault`` — encrypted credential store."""

from __future__ import annotations

import json
import sys

import click
from rich.console import Console
from rich.table import Table

from openjarvis.core.config import DEFAULT_CONFIG_DIR
from openjarvis.security.file_utils import secure_create, secure_write_text

_VAULT_FILE = DEFAULT_CONFIG_DIR / "vault.enc"
_VAULT_KEY_FILE = DEFAULT_CONFIG_DIR / ".vault_key"

_CRYPTO_MISSING = (
    "The vault needs the 'cryptography' package, which is not installed. "
    "Install it with: uv sync --extra security-signing"
)


def _fernet():
    """Return ``(Fernet, None)`` or ``(None, reason)``.

    Every command depends on this, so the "no backend" case is resolved once
    here. Callers surface *reason* and exit non-zero rather than reporting an
    empty vault, which would read as "you have no secrets" — a misleading
    answer when in fact nothing could be read at all.
    """
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None, _CRYPTO_MISSING
    return Fernet, None


def _fail(console: Console, reason: str) -> None:
    """Report *reason* and exit non-zero."""
    console.print(f"[red]{reason}[/red]")
    raise SystemExit(1)


def _get_or_create_key() -> bytes:
    """Get or create a Fernet encryption key."""
    Fernet, reason = _fernet()
    if Fernet is None:
        raise ImportError(reason)

    if _VAULT_KEY_FILE.exists():
        return _VAULT_KEY_FILE.read_bytes().strip()

    key = Fernet.generate_key()
    DEFAULT_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    # The key decrypts the whole vault, so its own protection matters as much
    # as the ciphertext's. os.chmod alone leaves it readable by SYSTEM and
    # Administrators on Windows; secure_write_text applies an owner-only DACL.
    secure_write_text(_VAULT_KEY_FILE, key.decode("ascii"), mode=0o600)
    return key


def _load_vault() -> dict:
    """Load and decrypt vault contents.

    A vault file that does not exist yet is an empty vault — that answer needs
    no crypto backend and is truthful. Only when there *is* a vault file that
    cannot be decrypted does the absence of the backend become an error, so
    callers can report it instead of silently answering "empty".
    """
    if not _VAULT_FILE.exists():
        return {}
    Fernet, reason = _fernet()
    if Fernet is None:
        raise ImportError(reason)
    try:
        key = _get_or_create_key()
        f = Fernet(key)
        encrypted = _VAULT_FILE.read_bytes()
        decrypted = f.decrypt(encrypted)
        return json.loads(decrypted.decode())
    except ImportError:
        raise
    except Exception:
        return {}


def _save_vault(data: dict) -> None:
    """Encrypt and save vault contents."""
    from cryptography.fernet import Fernet

    key = _get_or_create_key()
    f = Fernet(key)
    plaintext = json.dumps(data).encode()
    encrypted = f.encrypt(plaintext)
    DEFAULT_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    secure_create(_VAULT_FILE, mode=0o600)
    _VAULT_FILE.write_bytes(encrypted)


@click.group()
def vault() -> None:
    """Manage encrypted credentials."""


@vault.command("set")
@click.argument("key")
@click.argument("value")
def vault_set(key: str, value: str) -> None:
    """Store a credential in the vault."""
    console = Console(stderr=True)
    try:
        data = _load_vault()
        data[key] = value
        _save_vault(data)
        console.print(f"[green]Stored credential: {key}[/green]")
    except ImportError as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(1)


@vault.command("get")
@click.argument("key")
def vault_get(key: str) -> None:
    """Retrieve a credential from the vault."""
    console = Console(stderr=True)
    try:
        data = _load_vault()
        if key in data:
            console.print(data[key])
        else:
            console.print(f"[yellow]Key not found: {key}[/yellow]")
    except ImportError as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(1)


@vault.command("list")
def vault_list() -> None:
    """List all stored credential keys."""
    console = Console(stderr=True)
    try:
        data = _load_vault()
        if not data:
            console.print("[dim]Vault is empty.[/dim]")
            return
        table = Table(title="Vault Keys")
        table.add_column("Key", style="cyan")
        table.add_column("Value Preview", style="dim")
        for k, v in sorted(data.items()):
            preview = v[:4] + "****" if len(v) > 4 else "****"
            table.add_row(k, preview)
        console.print(table)
    except ImportError as exc:
        # Exiting 0 here told the user "Vault is empty" when the truth was
        # "the vault could not be read at all".
        _fail(console, str(exc))


@vault.command("remove")
@click.argument("key")
def vault_remove(key: str) -> None:
    """Remove a credential from the vault."""
    console = Console(stderr=True)
    try:
        data = _load_vault()
        if key in data:
            del data[key]
            _save_vault(data)
            console.print(f"[green]Removed: {key}[/green]")
        else:
            console.print(f"[yellow]Key not found: {key}[/yellow]")
    except ImportError as exc:
        _fail(console, str(exc))


__all__ = ["vault"]
