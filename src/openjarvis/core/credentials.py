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

import hashlib
import json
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
    "not installed. Install the core dependencies with: uv sync "
    "(the security-signing extra is kept as a compatibility alias)"
)

# OS keyring namespace. Values are stored one entry per tool section, so no
# secret ever appears in a filename or an index file.
_KEYRING_SERVICE = "OpenJarvis Credentials"
_KEYRING_MARKER = {"storage": "os-keyring"}
_BACKEND_ENV = "OPENJARVIS_CREDENTIAL_BACKEND"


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
    """Whether *raw* is shaped like a Fernet token rather than plaintext."""
    stripped = raw.strip()
    return stripped.startswith(_ENCRYPTED_PREFIX) and len(stripped) > 60


def _credential_backend_preference() -> str:
    """Return the configured credential backend preference.

    ``auto`` (the default when unset) prefers the OS keyring when it is usable
    and falls back to an encrypted file. ``file`` forces the encrypted-file
    backend and never touches the OS keyring. ``keyring`` prefers the OS
    keyring and still falls back to the encrypted file when unavailable.
    Unknown values fail safe to the file backend rather than silently enabling
    keyring writes the operator did not ask for.
    """
    raw = os.environ.get(_BACKEND_ENV, "").strip().lower()
    if raw in {"", "auto"}:
        return "auto"
    if raw in {"keyring", "os", "os-keyring", "os_keyring"}:
        return "keyring"
    if raw in {
        "file",
        "encrypted-file",
        "encrypted_file",
        "local",
        "off",
        "disabled",
    }:
        return "file"
    logger.warning("Unknown %s value; using encrypted file backend", _BACKEND_ENV)
    return "file"


def _default_keyring_backend():
    """Return the Python keyring module when a real backend is usable."""
    try:
        import keyring as _keyring
    except Exception:
        return None
    try:
        backend = _keyring.get_keyring()
    except Exception:
        return None
    module_name = type(backend).__module__.lower()
    class_name = type(backend).__name__.lower()
    if "fail" in module_name or "null" in module_name or "fail" in class_name:
        return None
    return _keyring


def _keyring_backend():
    """Return the active keyring module, or ``None`` for the file backend.

    Tests monkeypatch this hook with synthetic in-memory keyrings; production
    uses the real OS store and never writes to it from the test suite.
    """
    if _credential_backend_preference() == "file":
        return None
    return _default_keyring_backend()


def keyring_available() -> bool:
    """Whether an OS keyring backend is selected and usable (read-only check)."""
    return _keyring_backend() is not None


def _keyring_get(backend: Any, username: str) -> str | None:
    try:
        return backend.get_password(_KEYRING_SERVICE, username)
    except Exception as exc:
        raise OSError(f"OS keyring read failed ({type(exc).__name__})") from exc


def _keyring_set(backend: Any, username: str, value: str) -> None:
    try:
        backend.set_password(_KEYRING_SERVICE, username, value)
    except Exception as exc:
        raise OSError(f"OS keyring write failed ({type(exc).__name__})") from exc


def _keyring_delete_if_present(backend: Any, username: str) -> None:
    if _keyring_get(backend, username) is None:
        return
    try:
        backend.delete_password(_KEYRING_SERVICE, username)
    except Exception as exc:
        raise OSError(f"OS keyring delete failed ({type(exc).__name__})") from exc


def _keyring_tool_username(tool_name: str) -> str:
    return f"tool:{tool_name}"


def _secret_keyring_username(path: Path) -> str:
    try:
        resolved = str(path.expanduser().resolve(strict=False))
    except OSError:
        resolved = str(path.expanduser().absolute())
    normalised = os.path.normcase(resolved).encode("utf-8")
    digest = hashlib.sha256(normalised).hexdigest()[:32]
    return f"secret:{digest}"


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _is_keyring_marker(raw: str) -> bool:
    """Whether *raw* is the non-secret marker left for an OS-keyring entry."""
    if _looks_encrypted(raw):
        return False
    try:
        return json.loads(raw) == _KEYRING_MARKER
    except (TypeError, ValueError):
        return False


def _remove_key_sidecar(path: Path) -> None:
    key_file = _key_path(path)
    try:
        if key_file.exists():
            key_file.unlink()
    except OSError:
        logger.warning("Could not remove retired key file %s", key_file)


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


class _MigrationConflict(Exception):
    """Raised internally when legacy and keyring stores disagree."""


def _load_file_checked(
    path: Path,
) -> tuple[dict[str, dict[str, str]], str | None]:
    """Load only the file-backed store, preserving malformed input."""
    with _LOCK:
        if not path.exists():
            return {}, None
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            return {}, f"could not read {path}: {exc}"

        if _looks_encrypted(raw):
            try:
                loaded = tomllib.loads(_decrypt_store(raw, path))
                if _validate_tool_creds_shape(loaded):
                    return loaded, None
                return {}, "encrypted credential store has an unexpected structure"
            except ImportError as exc:
                return {}, f"{exc} ({path} is encrypted)"
            except (OSError, ValueError) as exc:
                return {}, f"encrypted credential store is unreadable: {exc}"

        try:
            loaded = tomllib.loads(raw)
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
        if not _validate_tool_creds_shape(loaded):
            return {}, "credential file has an unexpected structure"
        return loaded, None


def _validate_tool_creds_shape(creds: Any) -> bool:
    """Whether *creds* contains only declared tool/key string pairs."""
    if not isinstance(creds, dict):
        return False
    for tool_name, section in creds.items():
        if not isinstance(tool_name, str) or tool_name not in TOOL_CREDENTIALS:
            return False
        if not isinstance(section, dict):
            return False
        for key, value in section.items():
            if key not in TOOL_CREDENTIALS[tool_name] or not isinstance(value, str):
                return False
    return True


def _keyring_load_tools() -> tuple[dict[str, dict[str, str]], str | None]:
    """Read all declared tool credential sections from the OS keyring."""
    backend = _keyring_backend()
    if backend is None:
        return {}, None
    creds: dict[str, dict[str, str]] = {}
    for tool_name in TOOL_CREDENTIALS:
        try:
            raw = _keyring_get(backend, _keyring_tool_username(tool_name))
        except OSError as exc:
            return {}, str(exc)
        if raw is None:
            continue
        try:
            section = json.loads(raw)
        except (TypeError, ValueError):
            return {}, "OS keyring credential entry is unreadable"
        if not isinstance(section, dict) or not all(
            isinstance(k, str) and isinstance(v, str)
            for k, v in section.items()
        ):
            return {}, "OS keyring credential entry is unreadable"
        if section:
            creds[tool_name] = section
    return creds, None


def _retire_tool_file(path: Path) -> None:
    """Remove the legacy file after keyring read-back has been verified."""
    try:
        if path.exists():
            path.unlink()
    except OSError:
        logger.warning(
            "OS keyring holds verified credentials but the retired file %s "
            "could not be removed",
            path,
        )
        return
    _remove_key_sidecar(path)


def _migrate_tool_file_to_keyring(
    path: Path,
    file_creds: dict[str, dict[str, str]],
) -> str:
    """Copy legacy file credentials to the OS keyring, then retire the file.

    Returns ``"ok"``, ``"conflict"``, or ``"error"``. Secret values are only
    ever held in memory and compared for read-back; they are never logged.
    """
    backend = _keyring_backend()
    if backend is None:
        return "error"
    created: list[str] = []
    try:
        if not _validate_tool_creds_shape(file_creds):
            raise _MigrationConflict()
        for tool_name, section in file_creds.items():
            if not section:
                continue
            username = _keyring_tool_username(tool_name)
            payload = _canonical_json(section)
            existing = _keyring_get(backend, username)
            if existing is not None:
                if existing != payload:
                    raise _MigrationConflict()
                continue
            _keyring_set(backend, username, payload)
            created.append(username)
            if _keyring_get(backend, username) != payload:
                raise OSError("OS keyring read-back verification failed")

        loaded, reason = _keyring_load_tools()
        if reason:
            raise OSError(reason)
        for tool_name, section in file_creds.items():
            if section and loaded.get(tool_name) != section:
                raise OSError("OS keyring read-back verification failed")

        _retire_tool_file(path)
        logger.info(
            "Migrated %d tool credential section(s) from %s to the OS keyring",
            sum(1 for section in file_creds.values() if section),
            path,
        )
        return "ok"
    except _MigrationConflict:
        for username in reversed(created):
            try:
                _keyring_delete_if_present(backend, username)
            except OSError:
                logger.warning("Could not roll back a partial OS keyring migration entry")
        logger.warning(
            "OS keyring conflicts with the legacy credential file at %s; "
            "the file was left untouched",
            path,
        )
        return "conflict"
    except Exception as exc:
        for username in reversed(created):
            try:
                _keyring_delete_if_present(backend, username)
            except OSError:
                logger.warning("Could not roll back a partial OS keyring migration entry")
        logger.warning(
            "Could not migrate credential file %s to the OS keyring; "
            "leaving the existing store untouched (%s)",
            path,
            type(exc).__name__,
        )
        return "error"


def _load_state(
    path: Path,
) -> tuple[dict[str, dict[str, str]], str | None, str]:
    """Return ``(credentials, reason, backend)`` for the effective store."""
    backend = _keyring_backend()
    if backend is None:
        creds, reason = _load_file_checked(path)
        return creds, reason, "file"

    if path.exists():
        file_creds, file_reason = _load_file_checked(path)
        if file_reason:
            return {}, file_reason, "keyring"
        if file_creds:
            outcome = _migrate_tool_file_to_keyring(path, file_creds)
            if outcome == "conflict":
                return (
                    file_creds,
                    "credential file conflicts with the OS keyring; "
                    "the file was left untouched",
                    "file",
                )
            if outcome == "error":
                # Keyring is temporarily unusable: keep serving and saving
                # through the encrypted-file backend instead of losing data.
                return file_creds, None, "file"

    keyring_creds, keyring_reason = _keyring_load_tools()
    if keyring_reason:
        return {}, keyring_reason, "keyring"
    return keyring_creds, None, "keyring"


def _load_checked(path: Path) -> tuple[dict[str, dict[str, str]], str | None]:
    """Load the effective store, returning ``(credentials, unreadable_reason)``."""
    creds, reason, _backend = _load_state(path)
    return creds, reason


def load_credentials(path: Path | None = None) -> dict[str, dict[str, str]]:
    """Load credentials, preserving malformed input as a recoverable backup."""
    p = Path(path) if path else _default_path()
    creds, reason, _backend = _load_state(p)
    if reason:
        logger.error("%s", reason)
    return creds


def credential_store_status(path: Path | None = None) -> dict[str, Any]:
    """Describe how the credential store is persisted, without side effects.

    Returns ``{"path", "encrypted", "crypto_available", "reason", "backend",
    "keyring_available", "stored"}``:

    * ``encrypted`` — secrets are in the OS keyring or a Fernet-token file;
    * ``crypto_available`` — the ``cryptography`` package is importable;
    * ``reason`` — ``None`` when readable, otherwise why it could not be read;
    * ``backend`` — ``"keyring"``, ``"encrypted_file"``, ``"plaintext_file"``,
      or ``"none"``;
    * ``keyring_available`` — whether an OS keyring backend is selected;
    * ``stored`` — whether any credential entries are present.

    Unlike :func:`load_credentials` this never migrates or renames anything; it
    only reports. Callers that want to tell the user "your secrets are
    encrypted" must use this rather than assuming.
    """
    p = Path(path) if path else _default_path()
    fernet = _fernet()
    keyring_ok = _keyring_backend() is not None
    status: dict[str, Any] = {
        "path": str(p),
        "encrypted": False,
        "crypto_available": fernet is not None,
        "reason": None,
        "backend": "none",
        "keyring_available": keyring_ok,
        "stored": False,
    }

    if keyring_ok:
        keyring_creds, keyring_reason = _keyring_load_tools()
        if keyring_reason:
            status["reason"] = keyring_reason
        elif keyring_creds:
            status["encrypted"] = True
            status["backend"] = "keyring"
            status["stored"] = True

    if not p.exists():
        return status
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as exc:
        status["reason"] = f"could not read {p}: {exc}"
        return status

    if _is_keyring_marker(raw):
        return status
    if not _looks_encrypted(raw):
        try:
            file_creds = tomllib.loads(raw)
        except tomllib.TOMLDecodeError as exc:
            status["reason"] = f"malformed credential file: {exc}"
            return status
        if file_creds:
            status["stored"] = True
            status["encrypted"] = False
            status["backend"] = "plaintext_file"
        return status

    status["stored"] = True
    status["encrypted"] = True
    if status["backend"] != "keyring":
        status["backend"] = "encrypted_file"
    if fernet is None:
        status["reason"] = f"{_CRYPTO_MISSING} ({p} is encrypted)"
        return status
    if status["reason"] is None:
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


def _keyring_write_tool_sections(creds: dict[str, dict[str, str]]) -> None:
    """Persist all tool sections to the OS keyring with read-back verification.

    Any partial write is rolled back to the values observed before the call.
    Errors contain only exception type names, never secret values.
    """
    backend = _keyring_backend()
    if backend is None:
        raise OSError("OS keyring backend is unavailable")
    if not _validate_tool_creds_shape(creds):
        raise ValueError("Credential store has an unexpected structure")

    previous: dict[str, str | None] = {}
    for tool_name in TOOL_CREDENTIALS:
        username = _keyring_tool_username(tool_name)
        previous[username] = _keyring_get(backend, username)

    try:
        for tool_name in TOOL_CREDENTIALS:
            username = _keyring_tool_username(tool_name)
            section = creds.get(tool_name)
            if section:
                payload = _canonical_json(section)
                _keyring_set(backend, username, payload)
                if _keyring_get(backend, username) != payload:
                    raise OSError("OS keyring read-back verification failed")
            else:
                _keyring_delete_if_present(backend, username)

        loaded, reason = _keyring_load_tools()
        if reason:
            raise OSError(reason)
        expected = {name: section for name, section in creds.items() if section}
        if loaded != expected:
            raise OSError("OS keyring read-back verification failed")
    except Exception:
        for username, value in previous.items():
            try:
                if value is None:
                    _keyring_delete_if_present(backend, username)
                else:
                    _keyring_set(backend, username, value)
            except OSError:
                logger.warning("Could not roll back a partial OS keyring write")
        raise


def _write_credentials(
    creds: dict[str, dict[str, str]],
    path: Path,
    *,
    backend: str = "file",
) -> None:
    """Persist *creds* through *backend*, verifying keyring writes.

    In file mode the store keeps its name whether or not it is encrypted, so
    the plaintext is replaced rather than duplicated. Without ``cryptography``
    the file stays plaintext — visibly, via :func:`credential_store_status` —
    instead of failing the save. Once an OS-keyring write has been verified the
    legacy file and its key sidecar are retired so no stale copy remains.
    """
    if backend == "keyring":
        _keyring_write_tool_sections(creds)
        _retire_tool_file(path)
        return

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


def _load_writable(path: Path) -> tuple[dict[str, dict[str, str]], str]:
    """Load the store for a mutation, refusing to clobber unreadable secrets.

    ``load_credentials`` degrades to ``{}`` so a broken store cannot take the
    process down. Overwriting it with a single new key would then silently
    delete every other credential, so mutations turn that degradation into an
    error instead.
    """
    creds, reason, backend = _load_state(path)
    if reason:
        raise RuntimeError(
            f"Refusing to modify the credential store: {reason}. "
            "The existing credential store was left untouched."
        )
    return creds, backend


def save_credential(
    tool_name: str,
    key: str,
    value: str,
    *,
    path: Path | None = None,
) -> None:
    """Save a single credential key, validate, persist, and set os.environ."""
    _validate_credential_key(tool_name, key)
    stripped = value.strip()
    if not stripped:
        raise ValueError("Credential value must not be empty")

    p = Path(path) if path else _default_path()
    with _LOCK:
        creds, backend = _load_writable(p)
        if tool_name not in creds:
            creds[tool_name] = {}
        creds[tool_name][key] = stripped
        _write_credentials(creds, p, backend=backend)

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
        creds, backend = _load_writable(p)
        tool_creds = creds.get(tool_name)
        if tool_creds is not None:
            tool_creds.pop(key, None)
            if not tool_creds:
                creds.pop(tool_name, None)
            _write_credentials(creds, p, backend=backend)

    os.environ.pop(key, None)


# ---------------------------------------------------------------------------
# Generic secret JSON stores (OAuth / connector tokens)
#
# Tool credentials live in one TOML store; connector OAuth files are separate
# JSON documents. Both share the same backend policy: OS keyring first when
# available, otherwise a Fernet-encrypted file with an adjacent key sidecar.
# For JSON stores the original path remains as a non-secret marker file when
# the payload lives in the OS keyring, so Path.exists() checks keep working.
# ---------------------------------------------------------------------------


def _preserve_corrupt_secret_file(path: Path) -> None:
    """Move a malformed credential JSON file aside instead of deleting it."""
    backup = path.with_name(f"{path.name}.corrupt-{time.time_ns()}")
    try:
        os.replace(path, backup)
        os.chmod(backup, 0o600)
        restrict_to_current_user(backup)
    except OSError:
        logger.exception("Could not preserve malformed credential file %s", path)
        raise
    logger.warning(
        "Malformed credential file moved to %s; treating it as absent",
        backup,
    )


def _parse_secret_file(path: Path) -> tuple[Any | None, str | None, str]:
    """Return ``(payload, reason, state)`` for a secret JSON file.

    *state* is ``missing``, ``marker``, ``plaintext``, ``encrypted``,
    ``corrupt``, or ``unreadable``. Malformed plaintext JSON is preserved as
    `.corrupt-*`; an encrypted file that cannot be decrypted is left untouched.
    No secret value is ever included in a returned reason.
    """
    if not path.exists():
        return None, None, "missing"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None, "could not read credential file", "unreadable"

    if _is_keyring_marker(raw):
        return None, None, "marker"

    if _looks_encrypted(raw):
        try:
            plaintext = _decrypt_store(raw, path)
        except ImportError:
            return None, "credential file is encrypted but cryptography is unavailable", "encrypted"
        except (OSError, ValueError):
            return None, "encrypted credential file is unreadable", "encrypted"
        try:
            return json.loads(plaintext), None, "encrypted"
        except (TypeError, ValueError):
            _preserve_corrupt_secret_file(path)
            return None, "malformed credential file", "corrupt"

    try:
        return json.loads(raw), None, "plaintext"
    except (TypeError, ValueError):
        _preserve_corrupt_secret_file(path)
        return None, "malformed credential file", "corrupt"


def _write_keyring_marker(path: Path) -> None:
    """Replace a legacy JSON file with a non-secret OS-keyring marker."""
    secure_write_text(
        path,
        json.dumps(_KEYRING_MARKER),
        mode=0o600,
        encoding="utf-8",
    )


def _migrate_secret_file_to_keyring(
    path: Path,
    payload: Any,
    backend: Any,
    username: str,
) -> bool:
    """Copy a legacy secret JSON file to the OS keyring, then leave a marker.

    The keyring value is read back before the file is retired. On any failure
    a newly created keyring entry is rolled back and the file is left exactly
    as it was. Returns ``True`` when the payload is safely in the keyring.
    """
    canonical = _canonical_json(payload)
    created = False
    try:
        existing = _keyring_get(backend, username)
        if existing is not None:
            if existing != canonical:
                logger.warning(
                    "OS keyring conflicts with credential file %s; "
                    "the file was left untouched",
                    path,
                )
                return False
            _write_keyring_marker(path)
            _remove_key_sidecar(path)
            return True

        _keyring_set(backend, username, canonical)
        created = True
        if _keyring_get(backend, username) != canonical:
            raise OSError("OS keyring read-back verification failed")
        _write_keyring_marker(path)
        _remove_key_sidecar(path)
        logger.info("Migrated credential file %s to the OS keyring", path)
        return True
    except Exception as exc:
        if created:
            try:
                _keyring_delete_if_present(backend, username)
            except OSError:
                logger.warning("Could not roll back a partial OS keyring migration")
        logger.warning(
            "Could not migrate credential file %s to the OS keyring; "
            "leaving the existing file untouched (%s)",
            path,
            type(exc).__name__,
        )
        return False


def load_secret_json(path: str | Path) -> Any | None:
    """Load a secret JSON document from the OS keyring or encrypted file.

    Returns ``None`` when the document is missing, unreadable, or malformed.
    A legacy plaintext (or formerly encrypted) file is migrated to the OS
    keyring opportunistically after read-back verification; the original file
    becomes a non-secret marker only after that verification succeeds.
    """
    p = Path(path).expanduser()
    with _LOCK:
        backend = _keyring_backend()
        if backend is not None:
            username = _secret_keyring_username(p)
            keyring_readable = True
            try:
                existing = _keyring_get(backend, username)
            except OSError:
                logger.warning(
                    "OS keyring read failed for %s; falling back to credential file",
                    p,
                )
                keyring_readable = False
                existing = None

            if keyring_readable and existing is not None:
                try:
                    return json.loads(existing)
                except (TypeError, ValueError):
                    logger.warning(
                        "OS keyring credential entry for %s is unreadable", p
                    )
                    return None

            if keyring_readable:
                payload, reason, state = _parse_secret_file(p)
                if state == "missing":
                    return None
                if state == "marker":
                    logger.warning(
                        "Credential marker %s exists but the OS keyring entry is missing",
                        p,
                    )
                    return None
                if reason:
                    logger.warning("Credential file %s: %s", p, reason)
                    return None
                if state in {"plaintext", "encrypted"}:
                    _migrate_secret_file_to_keyring(p, payload, backend, username)
                return payload

        payload, reason, state = _parse_secret_file(p)
        if state == "marker":
            logger.warning(
                "Credential %s is stored in the OS keyring; "
                "the encrypted-file backend cannot read it",
                p,
            )
            return None
        if reason:
            logger.warning("Credential file %s: %s", p, reason)
            return None
        return payload


def _write_secret_file(path: Path, payload: Any) -> None:
    """Persist a secret JSON document to an encrypted (or plaintext) file."""
    if path.exists():
        try:
            existing_raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise OSError("Could not read existing credential file") from exc
        if _is_keyring_marker(existing_raw):
            raise OSError(
                "Credential is stored in the OS keyring; "
                "enable the keyring backend to update it"
            )
        if _looks_encrypted(existing_raw):
            try:
                _decrypt_store(existing_raw, path)
            except ImportError as exc:
                raise OSError(
                    "Existing credential file is encrypted but cryptography is unavailable"
                ) from exc
            except (OSError, ValueError) as exc:
                raise OSError(
                    "Refusing to overwrite an unreadable encrypted credential file"
                ) from exc
        else:
            try:
                json.loads(existing_raw)
            except (TypeError, ValueError):
                _preserve_corrupt_secret_file(path)

    plaintext = json.dumps(payload, indent=2, sort_keys=True)
    Fernet = _fernet()
    if Fernet is None:
        secure_write_text(path, plaintext, mode=0o600, encoding="utf-8")
        return
    key = _load_or_create_key(path)
    token = Fernet(key).encrypt(plaintext.encode("utf-8")).decode("ascii")
    secure_write_text(path, token, mode=0o600, encoding="utf-8")


def save_secret_json(path: str | Path, payload: Any) -> None:
    """Persist a secret JSON document through the selected credential backend.

    The OS keyring is preferred when usable; the value is read back before a
    non-secret marker replaces any legacy file. If the keyring cannot be used,
    the document is written to a Fernet-encrypted file with an adjacent key.
    """
    p = Path(path).expanduser()
    try:
        canonical = _canonical_json(payload)
    except (TypeError, ValueError) as exc:
        raise ValueError("Credential payload is not JSON-serializable") from exc

    with _LOCK:
        backend = _keyring_backend()
        if backend is not None:
            username = _secret_keyring_username(p)
            try:
                previous = _keyring_get(backend, username)
            except OSError:
                logger.warning(
                    "OS keyring read failed for %s; falling back to encrypted credential file",
                    p,
                )
                backend = None
                previous = None
            if backend is not None:
                # Never replace an unreadable encrypted file with a marker;
                # that would destroy the only copy of its secrets.
                if previous is None and p.exists():
                    try:
                        raw = p.read_text(encoding="utf-8")
                    except OSError as exc:
                        raise OSError("Could not read existing credential file") from exc
                    if not _is_keyring_marker(raw):
                        if _looks_encrypted(raw):
                            try:
                                _decrypt_store(raw, p)
                            except ImportError as exc:
                                raise OSError(
                                    "Existing credential file is encrypted but "
                                    "cryptography is unavailable"
                                ) from exc
                            except (OSError, ValueError) as exc:
                                raise OSError(
                                    "Refusing to overwrite an unreadable encrypted "
                                    "credential file"
                                ) from exc
                        else:
                            try:
                                json.loads(raw)
                            except (TypeError, ValueError):
                                _preserve_corrupt_secret_file(p)

                changed = previous != canonical
                try:
                    if changed:
                        _keyring_set(backend, username, canonical)
                        if _keyring_get(backend, username) != canonical:
                            raise OSError("OS keyring read-back verification failed")
                    _write_keyring_marker(p)
                    _remove_key_sidecar(p)
                except Exception as exc:
                    if changed:
                        try:
                            if previous is None:
                                _keyring_delete_if_present(backend, username)
                            else:
                                _keyring_set(backend, username, previous)
                        except OSError:
                            logger.warning(
                                "Could not roll back a partial OS keyring write"
                            )
                    raise OSError(
                        "Could not persist credential to the OS keyring"
                    ) from exc
                return

        _write_secret_file(p, payload)


def delete_secret_json(path: str | Path) -> None:
    """Delete a secret JSON document from every backend representation.

    The OS keyring entry is removed (with read-back verification) before any
    marker or legacy file is deleted. A failure while removing the file
    restores the previous keyring value rather than leaving a partial delete.
    """
    p = Path(path).expanduser()
    with _LOCK:
        backend = _keyring_backend()
        if backend is not None:
            username = _secret_keyring_username(p)
            try:
                existing = _keyring_get(backend, username)
                if existing is not None:
                    _keyring_delete_if_present(backend, username)
                    if _keyring_get(backend, username) is not None:
                        raise OSError("OS keyring delete verification failed")
            except OSError as exc:
                raise OSError(
                    "Could not delete credential from the OS keyring"
                ) from exc

            try:
                if p.exists():
                    p.unlink()
            except OSError as exc:
                if existing is not None:
                    try:
                        _keyring_set(backend, username, existing)
                    except OSError:
                        logger.warning(
                            "Could not restore an OS keyring entry after a failed delete"
                        )
                raise OSError("Could not delete credential file") from exc
            _remove_key_sidecar(p)
            return

        if p.exists():
            try:
                raw = p.read_text(encoding="utf-8")
            except OSError:
                raw = ""
            if _is_keyring_marker(raw):
                raise OSError(
                    "Credential is stored in the OS keyring; "
                    "enable the keyring backend to delete it"
                )
            try:
                p.unlink()
            except OSError as exc:
                raise OSError("Could not delete credential file") from exc
        _remove_key_sidecar(p)


# Credential JSON files under ~/.openjarvis/connectors. news_rss.json is
# non-secret feed configuration and deliberately excluded.
_CREDENTIAL_JSON_FILES = frozenset(
    {
        "google.json",
        "gdrive.json",
        "gcalendar.json",
        "gcontacts.json",
        "gmail.json",
        "google_tasks.json",
        "strava.json",
        "spotify.json",
        "dropbox.json",
        "github.json",
        "oura.json",
        "weather.json",
        "slack.json",
        "notion.json",
        "granola.json",
        "imap.json",
        "gmail_imap.json",
        "outlook.json",
    }
)
_BACKUP_FORMAT = "openjarvis-credentials-backup"
_BACKUP_VERSION = 1


def _connectors_dir() -> Path:
    return get_config_dir() / "connectors"


def _read_tool_file_readonly(path: Path) -> dict[str, dict[str, str]]:
    """Read the file-backed tool store without migrating or renaming it."""
    with _LOCK:
        if not path.exists():
            return {}
        raw = path.read_text(encoding="utf-8")
        if _looks_encrypted(raw):
            loaded = tomllib.loads(_decrypt_store(raw, path))
        else:
            loaded = tomllib.loads(raw)
        if not _validate_tool_creds_shape(loaded):
            raise ValueError("Credential store has an unexpected structure")
        return loaded


def _read_secret_file_readonly(path: Path) -> tuple[Any | None, str | None, str]:
    """Read a secret JSON file without migrating, renaming, or decrypting side effects."""
    if not path.exists():
        return None, None, "missing"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None, "could not read credential file", "unreadable"
    if _is_keyring_marker(raw):
        return None, None, "marker"
    if _looks_encrypted(raw):
        try:
            plaintext = _decrypt_store(raw, path)
        except (ImportError, OSError, ValueError):
            return None, "encrypted credential file is unreadable", "unreadable"
        try:
            return json.loads(plaintext), None, "encrypted"
        except (TypeError, ValueError):
            return None, "malformed credential file", "corrupt"
    try:
        return json.loads(raw), None, "plaintext"
    except (TypeError, ValueError):
        return None, "malformed credential file", "corrupt"


def migrate_credentials() -> dict[str, Any]:
    """Move legacy plaintext credentials to the secure backend.

    Tool credentials move to the OS keyring when usable, otherwise to a
    Fernet-encrypted file (when cryptography is available). Connector JSON
    credentials follow the same policy. Every migration is read back before
    the old representation is retired; failures leave existing files intact.
    Returns a summary that contains no secret values.
    """
    with _LOCK:
        status = credential_store_status()
        if status["reason"]:
            raise RuntimeError(
                f"Cannot migrate credentials: {status['reason']}"
            )

        tool_result = "none"
        path = Path(status["path"])
        if status.get("stored"):
            if status.get("backend") == "keyring":
                tool_result = "already_keyring"
            else:
                try:
                    creds = _read_tool_file_readonly(path)
                except Exception as exc:
                    raise RuntimeError(
                        "Cannot migrate credentials: credential file is unreadable"
                    ) from exc
                migrated = False
                backend = _keyring_backend()
                if backend is not None:
                    outcome = _migrate_tool_file_to_keyring(path, creds)
                    if outcome == "ok":
                        tool_result = "keyring"
                        migrated = True
                    elif outcome == "conflict":
                        raise RuntimeError(
                            "Cannot migrate credentials: OS keyring conflicts "
                            "with the credential file; the file was left untouched"
                        )
                    else:
                        raise RuntimeError(
                            "Cannot migrate credentials: OS keyring migration "
                            "failed; the file was left untouched"
                        )
                if not migrated:
                    if _fernet() is None:
                        tool_result = "plaintext_unchanged"
                    else:
                        _write_credentials(creds, path, backend="file")
                        loaded = _read_tool_file_readonly(path)
                        if loaded != creds:
                            raise OSError("Credential migration verification failed")
                        tool_result = "encrypted_file"

        connectors: dict[str, str] = {}
        for filename in sorted(_CREDENTIAL_JSON_FILES):
            connector_path = _connectors_dir() / filename
            backend = _keyring_backend()
            existing: str | None = None
            if backend is not None:
                try:
                    existing = _keyring_get(
                        backend, _secret_keyring_username(connector_path)
                    )
                except OSError:
                    existing = None

            payload, read_reason, state = _read_secret_file_readonly(connector_path)
            if state == "missing":
                if existing is not None:
                    connectors[filename] = "already_keyring"
                continue
            if state == "marker":
                connectors[filename] = (
                    "already_keyring" if existing is not None else "keyring_entry_missing"
                )
                continue
            if read_reason:
                connectors[filename] = "unreadable"
                continue

            if backend is not None:
                if existing is not None:
                    try:
                        canonical = _canonical_json(payload)
                    except (TypeError, ValueError):
                        connectors[filename] = "unreadable"
                        continue
                    if existing != canonical:
                        connectors[filename] = "conflict"
                        continue
                ok = _migrate_secret_file_to_keyring(
                    connector_path,
                    payload,
                    backend,
                    _secret_keyring_username(connector_path),
                )
                if ok:
                    connectors[filename] = "keyring"
                else:
                    connectors[filename] = "error"
                continue

            if state == "encrypted":
                connectors[filename] = "already_encrypted"
            elif state == "plaintext":
                if _fernet() is None:
                    connectors[filename] = "plaintext_unchanged"
                    continue
                try:
                    _write_secret_file(connector_path, payload)
                    check, check_reason, _state = _read_secret_file_readonly(
                        connector_path
                    )
                    if check_reason or check != payload:
                        raise OSError("Credential migration verification failed")
                except OSError:
                    connectors[filename] = "error"
                else:
                    connectors[filename] = "encrypted_file"

        return {
            "tool_store": tool_result,
            "connectors": connectors,
            "errors": sorted(
                name
                for name, outcome in connectors.items()
                if outcome in {"unreadable", "error", "conflict", "keyring_entry_missing"}
            ),
        }


def backup_credentials(
    output_path: str | Path, *, include_keyring: bool = False
) -> dict[str, Any]:
    """Write an encrypted backup of saved credentials without overwriting files.

    The backup is encrypted with a freshly generated key stored beside it at
    `<output>.key` (owner-only). OS-keyring entries are included only when
    *include_keyring* is true and the keyring is readable; otherwise they are
    listed as skipped so the caller can show the caveat. Returns a summary
    without secret values.
    """
    out = Path(output_path).expanduser()
    key_out = out.with_name(out.name + ".key")
    with _LOCK:
        if out.exists() or key_out.exists():
            raise FileExistsError(
                "Refusing to overwrite an existing backup or key file"
            )
        status = credential_store_status()
        if status["reason"]:
            raise RuntimeError("Cannot back up: credential store is unreadable")

        skipped_keyring: list[str] = []
        tool_creds: dict[str, dict[str, str]] = {}
        if status.get("stored"):
            if status.get("backend") == "keyring":
                if include_keyring:
                    tool_creds, reason = _keyring_load_tools()
                    if reason:
                        raise RuntimeError(
                            "Cannot back up: OS keyring credential entry is unreadable"
                        )
                else:
                    skipped_keyring.append("tool_credentials")
            else:
                try:
                    tool_creds = _read_tool_file_readonly(Path(status["path"]))
                except Exception as exc:
                    raise RuntimeError(
                        "Cannot back up: credential file is unreadable"
                    ) from exc

        connector_secrets: dict[str, Any] = {}
        backend = _keyring_backend()
        for filename in sorted(_CREDENTIAL_JSON_FILES):
            connector_path = _connectors_dir() / filename
            if backend is not None:
                try:
                    existing = _keyring_get(
                        backend, _secret_keyring_username(connector_path)
                    )
                except OSError as exc:
                    existing = None
                    if include_keyring:
                        raise RuntimeError(
                            "Cannot back up: OS keyring could not be read"
                        ) from exc
                if existing is not None:
                    if not include_keyring:
                        skipped_keyring.append(filename)
                        continue
                    try:
                        connector_secrets[filename] = json.loads(existing)
                    except (TypeError, ValueError) as exc:
                        raise RuntimeError(
                            "Cannot back up: OS keyring credential entry is unreadable"
                        ) from exc
                    continue

            payload, read_reason, state = _read_secret_file_readonly(connector_path)
            if state == "missing":
                continue
            if state == "marker":
                skipped_keyring.append(filename)
                continue
            if read_reason:
                raise RuntimeError(
                    f"Cannot back up credential file {filename}: {read_reason}"
                )
            connector_secrets[filename] = payload

        Fernet = _fernet()
        if Fernet is None:
            raise RuntimeError(
                "Credential backup requires the 'cryptography' package; "
                "run `uv sync` and try again"
            )

        payload = {
            "format": _BACKUP_FORMAT,
            "version": _BACKUP_VERSION,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "includes_keyring": bool(include_keyring),
            "tool_credentials": tool_creds,
            "connector_secrets": connector_secrets,
        }
        key = Fernet.generate_key()
        secure_write_text(key_out, key.decode("ascii"), mode=0o600, encoding="utf-8")
        try:
            token = (
                Fernet(key)
                .encrypt(json.dumps(payload, sort_keys=True).encode("utf-8"))
                .decode("ascii")
            )
            secure_write_text(out, token, mode=0o600, encoding="utf-8")
        except Exception:
            try:
                key_out.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return {
            "output": str(out),
            "key_path": str(key_out),
            "tool_sections": len(tool_creds),
            "connector_secrets": len(connector_secrets),
            "skipped_keyring": skipped_keyring,
            "includes_keyring": bool(include_keyring),
        }


def restore_credentials(
    backup_path: str | Path, *, overwrite: bool = False
) -> dict[str, Any]:
    """Restore an encrypted backup, refusing to overwrite by default.

    Validates the entire backup before writing anything. Existing tool or
    connector credentials cause a refusal unless *overwrite* is true. Restored
    values go through the selected backend (OS keyring or encrypted file) and
    are read back to verify. Returns a summary without secret values.
    """
    src = Path(backup_path).expanduser()
    key_path = src.with_name(src.name + ".key")
    if not src.exists():
        raise FileNotFoundError("Credential backup not found")
    if not key_path.exists():
        raise FileNotFoundError("Credential backup key file not found")
    Fernet = _fernet()
    if Fernet is None:
        raise RuntimeError(
            "Credential restore requires the 'cryptography' package; "
            "run `uv sync` and try again"
        )
    try:
        key = key_path.read_bytes().strip()
        raw = src.read_text(encoding="utf-8").strip()
        plaintext = Fernet(key).decrypt(raw.encode("utf-8"))
        backup = json.loads(plaintext.decode("utf-8"))
    except Exception as exc:
        raise ValueError(
            "Credential backup could not be decrypted or read"
        ) from exc

    if (
        not isinstance(backup, dict)
        or backup.get("format") != _BACKUP_FORMAT
        or backup.get("version") != _BACKUP_VERSION
    ):
        raise ValueError("Unsupported credential backup format")
    tool_creds = backup.get("tool_credentials", {})
    connector_secrets = backup.get("connector_secrets", {})
    if not _validate_tool_creds_shape(tool_creds):
        raise ValueError("Credential backup contains an invalid tool credential store")
    if not isinstance(connector_secrets, dict):
        raise ValueError("Credential backup contains invalid connector credentials")
    for filename, payload in connector_secrets.items():
        if (
            not isinstance(filename, str)
            or filename not in _CREDENTIAL_JSON_FILES
            or Path(filename).name != filename
        ):
            raise ValueError(
                "Credential backup contains an unknown connector credential file"
            )
        try:
            _canonical_json(payload)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "Credential backup contains a non-JSON connector credential"
            ) from exc

    with _LOCK:
        status = credential_store_status()
        if status["reason"]:
            raise RuntimeError(
                "Cannot restore: existing credential store is unreadable"
            )
        backend = _keyring_backend()
        conflicts: list[str] = []
        if tool_creds and status.get("stored"):
            conflicts.append("tool_credentials")
        for filename in connector_secrets:
            connector_path = _connectors_dir() / filename
            exists = connector_path.exists()
            if not exists and backend is not None:
                try:
                    exists = (
                        _keyring_get(
                            backend, _secret_keyring_username(connector_path)
                        )
                        is not None
                    )
                except OSError as exc:
                    raise RuntimeError(
                        "Cannot inspect the OS keyring; restore aborted"
                    ) from exc
            if exists:
                conflicts.append(filename)
        if conflicts and not overwrite:
            raise FileExistsError(
                "Refusing to overwrite existing credentials; pass --overwrite "
                "to replace them"
            )

        if tool_creds:
            target_backend = "keyring" if backend is not None else "file"
            _write_credentials(
                tool_creds, _default_path(), backend=target_backend
            )
            expected = {name: section for name, section in tool_creds.items() if section}
            if target_backend == "keyring":
                loaded, reason = _keyring_load_tools()
                if reason or loaded != expected:
                    raise OSError("Credential restore verification failed")
            else:
                loaded = _read_tool_file_readonly(_default_path())
                if loaded != expected:
                    raise OSError("Credential restore verification failed")

        for filename, payload in sorted(connector_secrets.items()):
            connector_path = _connectors_dir() / filename
            save_secret_json(connector_path, payload)
            if load_secret_json(connector_path) != payload:
                raise OSError("Credential restore verification failed")

        return {
            "tool_sections": len(tool_creds),
            "connector_secrets": len(connector_secrets),
            "overwritten": bool(conflicts),
        }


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
