"""Credential persistence for tools and channels.

Stores credentials in ``~/.openjarvis/credentials.toml`` with 0o600 owner-only
permissions (a real DACL on Windows, mode bits elsewhere).

Encryption at rest
------------------
When the optional ``cryptography`` package is available, the store is written as
a Fernet token instead of plaintext TOML, using a key next to it
(``credentials.toml.key``, also owner-only). The file keeps its name, so the
plaintext is replaced rather than duplicated. Reading is format-agnostic:

* a Fernet token is decrypted with the key;
* anything else is parsed as plaintext TOML, so a hand-edited or legacy store
  keeps working and is encrypted on the next save.

Without ``cryptography`` the store stays plaintext and
:func:`credential_store_status` reports ``encrypted: False``; nothing pretends
otherwise. An encrypted store that cannot be decrypted is never overwritten and
never renamed as "corrupt" — both would destroy the only copy of the secrets.

Thread-safe writes via lock. Sets ``os.environ`` on save for immediate effect.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

import tomlkit

from openjarvis.core.paths import get_config_dir
from openjarvis.security.file_utils import restrict_to_current_user, secure_write_text

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib  # type: ignore[no-redef]

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()

# Fernet tokens are base64 of a payload whose first byte is 0x80, so every token
# starts with "gAAAAA". Used only to choose a decoding path, never as proof of
# authenticity — decryption either succeeds or it does not.
_ENCRYPTED_PREFIX = "gAAAAA"

_CRYPTO_MISSING = (
    "Credentials are stored in plaintext because the 'cryptography' package is "
    "not installed. Install it with: uv sync --extra security-signing"
)


def _default_path() -> Path:
    """Resolve the credentials file under the OpenJarvis root (env-aware)."""
    return get_config_dir() / "credentials.toml"


def _key_path(path: Path) -> Path:
    """Return the encryption key path that belongs to *path*."""
    return path.with_name(path.name + ".key")


def _fernet():
    """Return the ``Fernet`` class, or ``None`` when crypto is unavailable."""
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    return Fernet


def _looks_encrypted(raw: str) -> bool:
    """Whether *raw* is shaped like a Fernet token rather than TOML."""
    stripped = raw.strip()
    return stripped.startswith(_ENCRYPTED_PREFIX) and len(stripped) > 60



TOOL_CREDENTIALS: dict[str, list[str]] = {
    "web_search": [
        "TAVILY_API_KEY",
        "YOUDOTCOM_API_KEY",
        "SERPLY_API_KEY",
        "FIRECRAWL_API_KEY",
    ],
    "get_weather": ["OPENWEATHERMAP_API_KEY"],
    "fx_macro_data": ["FXMACRODATA_API_KEY"],
    "image_generate": ["OPENAI_API_KEY"],
    "slack": ["SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"],
    "telegram": ["TELEGRAM_BOT_TOKEN"],
    "discord": ["DISCORD_BOT_TOKEN"],
    "email": ["EMAIL_USERNAME", "EMAIL_PASSWORD"],
    "whatsapp": ["WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID"],
    "signal": ["SIGNAL_CLI_PATH"],
    "google_chat": ["GOOGLE_CHAT_WEBHOOK_URL"],
    "teams": ["TEAMS_WEBHOOK_URL"],
    "bluebubbles": ["BLUEBUBBLES_SERVER_URL", "BLUEBUBBLES_PASSWORD"],
    "line": ["LINE_CHANNEL_ACCESS_TOKEN", "LINE_CHANNEL_SECRET"],
    "viber": ["VIBER_AUTH_TOKEN"],
    "messenger": ["MESSENGER_PAGE_ACCESS_TOKEN", "MESSENGER_VERIFY_TOKEN"],
    "reddit": [
        "REDDIT_CLIENT_ID",
        "REDDIT_CLIENT_SECRET",
        "REDDIT_USERNAME",
        "REDDIT_PASSWORD",
    ],
    "mastodon": ["MASTODON_ACCESS_TOKEN", "MASTODON_API_BASE_URL"],
    "twitch": ["TWITCH_TOKEN", "TWITCH_CHANNEL"],
    "matrix": ["MATRIX_HOMESERVER", "MATRIX_ACCESS_TOKEN"],
    "mattermost": ["MATTERMOST_URL", "MATTERMOST_TOKEN"],
    "zulip": ["ZULIP_EMAIL", "ZULIP_API_KEY", "ZULIP_SITE"],
    "rocketchat": ["ROCKETCHAT_URL", "ROCKETCHAT_USER_ID", "ROCKETCHAT_AUTH_TOKEN"],
    "xmpp": ["XMPP_JID", "XMPP_PASSWORD"],
    "feishu": ["FEISHU_APP_ID", "FEISHU_APP_SECRET"],
    "nostr": ["NOSTR_PRIVATE_KEY"],
}


# Keys that unlock or upgrade a tool but are not prerequisites for it. Every
# key in TOOL_CREDENTIALS is otherwise treated as required — by the Settings UI,
# by ``jarvis doctor``, and by anything else reading credential status — which
# leaves no way to describe a tool that also works without one. ``web_search``
# is the first such tool: the You.com keyless tier serves it with no key at all,
# and every listed key only raises limits, changes the engine, or improves
# result quality.
OPTIONAL_TOOL_CREDENTIALS: dict[str, frozenset[str]] = {
    "web_search": frozenset(
        {
            "TAVILY_API_KEY",
            "YOUDOTCOM_API_KEY",
            "SERPLY_API_KEY",
            "FIRECRAWL_API_KEY",
        }
    ),
    # Recent USD releases, the USD calendar and every catalogue are keyless;
    # the key unlocks other currencies, full history and FX rates.
    "fx_macro_data": frozenset({"FXMACRODATA_API_KEY"}),
}


def is_credential_optional(tool_name: str, key: str) -> bool:
    """Return whether ``key`` is an upgrade for ``tool_name`` rather than required."""
    return key in OPTIONAL_TOOL_CREDENTIALS.get(tool_name, frozenset())


def get_required_credentials(tool_name: str) -> list[str]:
    """Return only the keys ``tool_name`` cannot run without."""
    optional = OPTIONAL_TOOL_CREDENTIALS.get(tool_name, frozenset())
    return [k for k in TOOL_CREDENTIALS.get(tool_name, []) if k not in optional]


def _decrypt_store(raw: str, path: Path) -> str:
    """Decrypt a Fernet-token store and return the TOML text.

    Raises ``ImportError`` when the crypto backend is missing and ``OSError``/
    ``ValueError`` when the key is absent or the token does not authenticate.
    Callers decide whether that is fatal (save) or degradable (load).
    """
    Fernet = _fernet()
    if Fernet is None:
        raise ImportError(_CRYPTO_MISSING)
    key_file = _key_path(path)
    if not key_file.exists():
        raise OSError(f"encryption key {key_file} is missing")
    key = key_file.read_bytes().strip()
    if not key:
        raise OSError(f"encryption key {key_file} is empty")
    try:
        plaintext = Fernet(key).decrypt(raw.strip().encode("utf-8"))
    except Exception as exc:  # InvalidToken, malformed key, wrong version
        raise ValueError(f"could not decrypt {path}: {exc}") from exc
    return plaintext.decode("utf-8")


def _load_checked(path: Path) -> tuple[dict[str, dict[str, str]], str | None]:
    """Load *path*, returning ``(credentials, unreadable_reason)``.

    ``unreadable_reason`` is set when the store exists but its secrets could not
    be recovered. The file is left exactly as it is in that case: renaming it as
    "corrupt" would hide the only copy of the user's credentials.
    """
    with _LOCK:
        if not path.exists():
            return {}, None
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            return {}, f"could not read {path}: {exc}"

        if _looks_encrypted(raw):
            try:
                return tomllib.loads(_decrypt_store(raw, path)), None
            except ImportError as exc:
                return {}, f"{exc} ({path} is encrypted)"
            except (OSError, ValueError) as exc:
                return {}, f"encrypted credential store is unreadable: {exc}"

        try:
            return tomllib.loads(raw), None
        except tomllib.TOMLDecodeError:
            backup = path.with_name(f"{path.name}.corrupt-{time.time_ns()}")
            try:
                os.replace(path, backup)
                os.chmod(backup, 0o600)
                # The backup holds the same secrets as the original; on Windows
                # os.chmod does not restrict access, so apply the DACL too.
                restrict_to_current_user(backup)
            except OSError:
                logger.exception(
                    "Could not preserve malformed credential file %s",
                    path,
                )
                raise
            logger.warning(
                "Malformed credential file moved to %s; starting with an empty store",
                backup,
            )
            return {}, None


def load_credentials(path: Path | None = None) -> dict[str, dict[str, str]]:
    """Load credentials, preserving malformed input as a recoverable backup."""
    p = Path(path) if path else _default_path()
    creds, reason = _load_checked(p)
    if reason:
        logger.error("%s", reason)
    return creds


def credential_store_status(path: Path | None = None) -> dict[str, Any]:
    """Describe how the credential store is persisted, without side effects.

    Returns ``{"path", "encrypted", "crypto_available", "reason"}``:

    * ``encrypted`` — the file on disk is a Fernet token;
    * ``crypto_available`` — the optional ``cryptography`` package is importable;
    * ``reason`` — ``None`` when readable, otherwise why it could not be read.

    Unlike :func:`load_credentials` this never renames a malformed file; it only
    reports. Callers that want to tell the user "your secrets are encrypted"
    must use this rather than assuming.
    """
    p = Path(path) if path else _default_path()
    fernet = _fernet()
    status: dict[str, Any] = {
        "path": str(p),
        "encrypted": False,
        "crypto_available": fernet is not None,
        "reason": None,
    }
    if not p.exists():
        return status
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as exc:
        status["reason"] = f"could not read {p}: {exc}"
        return status

    if not _looks_encrypted(raw):
        try:
            tomllib.loads(raw)
        except tomllib.TOMLDecodeError as exc:
            status["reason"] = f"malformed credential file: {exc}"
        return status

    status["encrypted"] = True
    if fernet is None:
        status["reason"] = f"{_CRYPTO_MISSING} ({p} is encrypted)"
        return status
    try:
        _decrypt_store(raw, p)
    except (OSError, ValueError) as exc:
        status["reason"] = f"encrypted credential store is unreadable: {exc}"
    return status


def _validate_credential_key(tool_name: str, key: str) -> None:
    allowed = TOOL_CREDENTIALS.get(tool_name, [])
    if key not in allowed:
        raise ValueError(f"Unknown credential key '{key}' for tool '{tool_name}'")


def _load_or_create_key(path: Path) -> bytes:
    """Return the Fernet key for *path*, creating it owner-only when absent.

    An existing key is reused so already-encrypted stores stay readable. A key
    that is present but unusable is only replaced when no encrypted store
    depends on it; otherwise the replacement would destroy the only means of
    decryption.
    """
    Fernet = _fernet()
    if Fernet is None:  # pragma: no cover - callers check first
        raise ImportError(_CRYPTO_MISSING)
    key_file = _key_path(path)
    if key_file.exists():
        key = key_file.read_bytes().strip()
        if not key:
            raise OSError(f"encryption key {key_file} is empty")
        try:
            Fernet(key)
        except Exception:
            raw = path.read_text(encoding="utf-8") if path.exists() else ""
            if _looks_encrypted(raw):
                raise OSError(
                    f"encryption key {key_file} is invalid but {path} is "
                    "encrypted; refusing to replace the key"
                )
        else:
            return key

    key = Fernet.generate_key()
    secure_write_text(key_file, key.decode("ascii"), mode=0o600, encoding="utf-8")
    return key


def _write_credentials(creds: dict[str, dict[str, str]], path: Path) -> None:
    """Persist *creds* to *path*, encrypting when the crypto backend exists.

    The store keeps its name whether or not it is encrypted, so the plaintext
    is replaced rather than duplicated. Without ``cryptography`` the file stays
    plaintext — visibly, via :func:`credential_store_status` — instead of
    failing the save.
    """
    document = tomlkit.document()
    for section, kvs in creds.items():
        table = tomlkit.table()
        for key, value in kvs.items():
            table.add(key, value)
        document.add(section, table)
    plaintext = tomlkit.dumps(document)

    Fernet = _fernet()
    if Fernet is None:
        secure_write_text(path, plaintext, mode=0o600, encoding="utf-8")
        return

    key = _load_or_create_key(path)
    token = Fernet(key).encrypt(plaintext.encode("utf-8")).decode("ascii")
    secure_write_text(path, token, mode=0o600, encoding="utf-8")


def _load_writable(path: Path) -> dict[str, dict[str, str]]:
    """Load the store for a mutation, refusing to clobber unreadable secrets.

    ``load_credentials`` degrades to ``{}`` so a broken store cannot take the
    process down. Overwriting it with a single new key would then silently
    delete every other credential, so mutations turn that degradation into an
    error instead.
    """
    creds, reason = _load_checked(path)
    if reason:
        raise RuntimeError(
            f"Refusing to modify the credential store: {reason}. "
            "The existing file was left untouched."
        )
    return creds


def save_credential(
    tool_name: str,
    key: str,
    value: str,
    *,
    path: Path | None = None,
) -> None:
    """Save a single credential key, validate, write file, and set os.environ."""
    _validate_credential_key(tool_name, key)
    stripped = value.strip()
    if not stripped:
        raise ValueError("Credential value must not be empty")

    p = Path(path) if path else _default_path()
    with _LOCK:
        creds = _load_writable(p)
        if tool_name not in creds:
            creds[tool_name] = {}
        creds[tool_name][key] = stripped
        _write_credentials(creds, p)

    os.environ[key] = stripped


def delete_credential(
    tool_name: str,
    key: str,
    *,
    path: Path | None = None,
) -> None:
    """Delete a persisted credential and remove it from the running process."""
    _validate_credential_key(tool_name, key)
    p = Path(path) if path else _default_path()
    with _LOCK:
        creds = _load_writable(p)
        tool_creds = creds.get(tool_name)
        if tool_creds is not None:
            tool_creds.pop(key, None)
            if not tool_creds:
                creds.pop(tool_name, None)
            _write_credentials(creds, p)

    os.environ.pop(key, None)


def get_credential_status(tool_name: str) -> dict[str, bool]:
    """Return {KEY: bool} for each declared key indicating if set in env.

    Includes optional keys; use :func:`is_credential_optional` to tell whether a
    missing key actually blocks the tool.
    """
    keys = TOOL_CREDENTIALS.get(tool_name, [])
    return {k: bool(os.environ.get(k)) for k in keys}


def inject_credentials(path: Path | None = None) -> None:
    """Load credentials.toml and inject into os.environ. Call at server startup."""
    p = Path(path) if path else _default_path()
    status = credential_store_status(path=p)
    if status["reason"]:
        logger.error("Credential store %s: %s", status["path"], status["reason"])
    elif status["encrypted"]:
        logger.debug("Credential store %s is encrypted at rest", status["path"])
    creds = load_credentials(path=p)
    for _tool, kvs in creds.items():
        for k, v in kvs.items():
            if k not in os.environ:
                os.environ[k] = v


def get_tool_credential(
    tool_name: str,
    key: str,
    *,
    path: Path | None = None,
) -> str | None:
    """Read a single credential without polluting ``os.environ``.

    Falls back to ``os.environ`` if the key is not in credentials.toml,
    for backward compatibility with Docker env var workflows.
    """
    creds = load_credentials(path=path)
    tool_creds = creds.get(tool_name, {})
    value = tool_creds.get(key)
    if value is not None:
        return value
    return os.environ.get(key) or None
