"""Tests for credential persistence module."""

import base64
import json
import os

import pytest

from openjarvis.core import credentials as credentials_module
from openjarvis.core.credentials import (
    TOOL_CREDENTIALS,
    credential_store_status,
    delete_credential,
    delete_secret_json,
    get_credential_status,
    inject_credentials,
    load_credentials,
    load_secret_json,
    save_credential,
    save_secret_json,
)

_CREDENTIAL_ENV_KEYS = frozenset(
    key for keys in TOOL_CREDENTIALS.values() for key in keys
)
_ENV_BASELINE = {
    key: value for key, value in os.environ.items() if key in _CREDENTIAL_ENV_KEYS
}


@pytest.fixture
def cred_path(tmp_path):
    return tmp_path / "credentials.toml"


def _restore_credential_environ(snapshot):
    """Restore credential variables without disturbing pytest/process internals."""
    for key in _CREDENTIAL_ENV_KEYS:
        if key in snapshot:
            os.environ[key] = snapshot[key]
        else:
            os.environ.pop(key, None)


@pytest.fixture(autouse=True)
def _isolate_environ():
    """Reset os.environ to the collection baseline around every test.

    save_credential()/inject_credentials()/delete_credential() mutate
    os.environ directly as a side effect of file persistence -- they are
    production code, not test doubles, so monkeypatch's undo stack has no
    idea those mutations happened. A test that used
    monkeypatch.delenv("TAVILY_API_KEY") to clear the var before calling
    one of these functions would have monkeypatch snapshot whatever value
    had already leaked in from an earlier test and then RESTORE that
    leaked value at teardown -- permanently re-leaking it into every
    later test in the session, including tests/security/
    test_data_boundary_audit.py's cloud-surface detection (#788).
    Resetting both before and after each test makes isolation independent
    of test order while preserving legitimate ambient credentials supplied
    by the developer or CI process.
    """
    _restore_credential_environ(_ENV_BASELINE)
    yield
    _restore_credential_environ(_ENV_BASELINE)


def test_save_and_load(cred_path):
    save_credential("web_search", "TAVILY_API_KEY", "tvly-123", path=cred_path)
    creds = load_credentials(path=cred_path)
    assert creds["web_search"]["TAVILY_API_KEY"] == "tvly-123"


def test_credential_special_characters_round_trip(cred_path):
    value = 'quote" backslash\\ internal\nnewline and unicode: café 🔐'

    save_credential("email", "EMAIL_PASSWORD", value, path=cred_path)

    assert load_credentials(path=cred_path)["email"]["EMAIL_PASSWORD"] == value
    assert cred_path.read_text(encoding="utf-8")


def test_malformed_file_is_backed_up_and_store_recovers(cred_path):
    malformed = '[email]\nEMAIL_PASSWORD = "unterminated\n'
    cred_path.write_text(malformed, encoding="utf-8")

    assert load_credentials(path=cred_path) == {}
    assert not cred_path.exists()
    backups = list(cred_path.parent.glob("credentials.toml.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == malformed

    save_credential("web_search", "TAVILY_API_KEY", "recovered", path=cred_path)
    assert load_credentials(path=cred_path) == {
        "web_search": {"TAVILY_API_KEY": "recovered"}
    }


def test_atomic_write_failure_preserves_existing_credentials(cred_path, monkeypatch):
    save_credential("web_search", "TAVILY_API_KEY", "original", path=cred_path)
    original = cred_path.read_bytes()

    def fail_replace(source, destination):
        raise OSError("replace blocked")

    monkeypatch.setattr("openjarvis.security.file_utils.os.replace", fail_replace)
    with pytest.raises(OSError, match="replace blocked"):
        save_credential("web_search", "TAVILY_API_KEY", "new", path=cred_path)

    assert cred_path.read_bytes() == original


def test_restore_environ_preserves_legitimate_ambient_key(cred_path):
    """Regression for #788 must not erase a real key from the parent process."""
    baseline = {"TAVILY_API_KEY": "tvly-legitimate-ambient"}
    _restore_credential_environ(baseline)

    save_credential("web_search", "TAVILY_API_KEY", "tvly-test", path=cred_path)
    assert os.environ["TAVILY_API_KEY"] == "tvly-test"

    _restore_credential_environ(baseline)
    assert os.environ["TAVILY_API_KEY"] == "tvly-legitimate-ambient"


def test_save_sets_env(cred_path):
    os.environ.pop("TAVILY_API_KEY", None)
    save_credential("web_search", "TAVILY_API_KEY", "tvly-abc", path=cred_path)
    assert os.environ["TAVILY_API_KEY"] == "tvly-abc"


def test_save_rejects_unknown_key(cred_path):
    with pytest.raises(ValueError, match="Unknown credential key"):
        save_credential("web_search", "BOGUS_KEY", "val", path=cred_path)


def test_save_rejects_empty_value(cred_path):
    with pytest.raises(ValueError, match="empty"):
        save_credential("web_search", "TAVILY_API_KEY", "  ", path=cred_path)


def test_get_status(cred_path, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-x")
    status = get_credential_status("web_search")
    assert status["TAVILY_API_KEY"] is True


def test_get_status_missing():
    os.environ.pop("TAVILY_API_KEY", None)
    status = get_credential_status("web_search")
    assert status["TAVILY_API_KEY"] is False


def test_file_permissions(cred_path):
    """Credentials must be inaccessible to other local accounts.

    Windows has no POSIX mode: ``os.chmod(p, 0o600)`` is a no-op there and
    ``st_mode`` keeps reporting 0o666, so this asserts the platform's real
    mechanism rather than a value that only means something on POSIX.
    """
    save_credential("web_search", "TAVILY_API_KEY", "tvly-x", path=cred_path)

    if os.name == "nt":
        from openjarvis.security.file_utils import (
            acl_principal_sids,
            current_user_sid,
        )

        assert acl_principal_sids(cred_path) == [current_user_sid()]
        return

    mode = oct(cred_path.stat().st_mode & 0o777)
    assert mode == "0o600"


def test_inject_credentials_restores_saved_value(cred_path):
    save_credential("web_search", "TAVILY_API_KEY", "tvly-persisted", path=cred_path)
    os.environ.pop("TAVILY_API_KEY", None)

    inject_credentials(path=cred_path)

    assert os.environ["TAVILY_API_KEY"] == "tvly-persisted"


def test_delete_credential_removes_file_value_and_env(cred_path):
    save_credential("web_search", "TAVILY_API_KEY", "tvly-delete", path=cred_path)

    delete_credential("web_search", "TAVILY_API_KEY", path=cred_path)

    assert load_credentials(path=cred_path) == {}
    assert "TAVILY_API_KEY" not in os.environ


def test_delete_rejects_unknown_key(cred_path):
    with pytest.raises(ValueError, match="Unknown credential key"):
        delete_credential("web_search", "BOGUS_KEY", path=cred_path)


class TestOptionalCredentials:
    """web_search runs keyless, so its keys are upgrades, not prerequisites."""

    def test_web_search_declares_both_search_keys(self):
        from openjarvis.core.credentials import TOOL_CREDENTIALS

        assert "TAVILY_API_KEY" in TOOL_CREDENTIALS["web_search"]
        assert "YOUDOTCOM_API_KEY" in TOOL_CREDENTIALS["web_search"]

    def test_search_keys_are_optional(self):
        from openjarvis.core.credentials import is_credential_optional

        assert is_credential_optional("web_search", "TAVILY_API_KEY") is True
        assert is_credential_optional("web_search", "YOUDOTCOM_API_KEY") is True
        assert is_credential_optional("web_search", "SERPLY_API_KEY") is True
        assert is_credential_optional("web_search", "FIRECRAWL_API_KEY") is True

    def test_other_tool_keys_stay_required(self):
        from openjarvis.core.credentials import is_credential_optional

        assert is_credential_optional("telegram", "TELEGRAM_BOT_TOKEN") is False

    def test_web_search_has_no_required_keys(self):
        from openjarvis.core.credentials import get_required_credentials

        assert get_required_credentials("web_search") == []

    def test_required_keys_unchanged_for_other_tools(self):
        from openjarvis.core.credentials import get_required_credentials

        assert get_required_credentials("image_generate") == ["OPENAI_API_KEY"]

    def test_youdotcom_key_can_be_persisted(self, tmp_path, monkeypatch):
        """Unknown keys are rejected by save_credential, so the Settings UI
        cannot store a key that is not declared."""
        from openjarvis.core.credentials import load_credentials, save_credential

        path = tmp_path / "credentials.toml"
        monkeypatch.delenv("YOUDOTCOM_API_KEY", raising=False)
        save_credential("web_search", "YOUDOTCOM_API_KEY", "ydc-key", path=path)
        assert load_credentials(path=path)["web_search"]["YOUDOTCOM_API_KEY"] == (
            "ydc-key"
        )

    def test_serply_key_can_be_persisted(self, tmp_path, monkeypatch):
        """Same guard for the Serply key: declared, so the Settings UI can
        store it, and still not required for web_search to run."""
        from openjarvis.core.credentials import load_credentials, save_credential

        path = tmp_path / "credentials.toml"
        monkeypatch.delenv("SERPLY_API_KEY", raising=False)
        save_credential("web_search", "SERPLY_API_KEY", "srp-key", path=path)
        assert load_credentials(path=path)["web_search"]["SERPLY_API_KEY"] == (
            "srp-key"
        )

    def test_firecrawl_key_can_be_persisted(self, tmp_path, monkeypatch):
        """Same guard for the Firecrawl key: declared, so the Settings UI can
        store it, and still not required for web_search to run."""
        from openjarvis.core.credentials import load_credentials, save_credential

        path = tmp_path / "credentials.toml"
        monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
        save_credential("web_search", "FIRECRAWL_API_KEY", "fc-test", path=path)
        assert load_credentials(path=path)["web_search"]["FIRECRAWL_API_KEY"] == (
            "fc-test"
        )


class _FakeInvalidToken(Exception):
    """Stand-in for ``cryptography.fernet.InvalidToken``."""


class _FakeFernet:
    """A real round-trip cipher with the ``Fernet`` call shape.

    ``cryptography`` is an optional dependency and is absent from the test
    environment, so the encryption-at-rest path is exercised by substituting
    this class for the module's ``_fernet`` hook. It authenticates with the key
    (a wrong key fails), and its tokens are shaped like Fernet tokens so
    ``_looks_encrypted`` takes the encrypted branch.
    """

    def __init__(self, key: bytes) -> None:
        if not isinstance(key, bytes) or not key.startswith(b"fkey:"):
            raise ValueError("invalid Fernet key")
        self._key = key

    @classmethod
    def generate_key(cls) -> bytes:
        return b"fkey:" + base64.urlsafe_b64encode(os.urandom(24)).rstrip(b"=")

    def encrypt(self, data: bytes) -> bytes:
        body = base64.urlsafe_b64encode(data).decode("ascii")
        return f"gAAAAA{body}:{self._key.hex()}".encode("ascii")

    def decrypt(self, token: bytes) -> bytes:
        text = token.decode("ascii")
        marker = self._key.hex()
        if not text.startswith("gAAAAA") or not text.endswith(f":{marker}"):
            raise _FakeInvalidToken("token does not authenticate with this key")
        return base64.urlsafe_b64decode(text[6 : -(len(marker) + 1)])


@pytest.fixture
def fake_crypto(monkeypatch):
    monkeypatch.setattr(
        "openjarvis.core.credentials._fernet", lambda: _FakeFernet
    )
    return _FakeFernet


class TestEncryptionAtRest:
    """P0-4: the store is encrypted when the crypto backend is available."""

    def test_save_encrypts_and_round_trips(self, cred_path, fake_crypto):
        save_credential("web_search", "TAVILY_API_KEY", "tvly-secret", path=cred_path)

        raw = cred_path.read_text(encoding="utf-8")
        assert raw.startswith("gAAAAA")
        assert "tvly-secret" not in raw
        assert load_credentials(path=cred_path) == {
            "web_search": {"TAVILY_API_KEY": "tvly-secret"}
        }

    def test_key_file_is_owner_only(self, cred_path, fake_crypto):
        save_credential("web_search", "TAVILY_API_KEY", "tvly-secret", path=cred_path)

        key_file = cred_path.with_name("credentials.toml.key")
        assert key_file.exists()
        assert key_file.read_bytes().startswith(b"fkey:")

        if os.name == "nt":
            from openjarvis.security.file_utils import (
                acl_principal_sids,
                current_user_sid,
            )

            assert acl_principal_sids(key_file) == [current_user_sid()]
        else:
            assert oct(key_file.stat().st_mode & 0o777) == "0o600"

    def test_key_is_reused_across_saves(self, cred_path, fake_crypto):
        save_credential("web_search", "TAVILY_API_KEY", "one", path=cred_path)
        first = cred_path.with_name("credentials.toml.key").read_bytes()

        save_credential("web_search", "YOUDOTCOM_API_KEY", "two", path=cred_path)
        second = cred_path.with_name("credentials.toml.key").read_bytes()

        assert first == second
        assert load_credentials(path=cred_path)["web_search"] == {
            "TAVILY_API_KEY": "one",
            "YOUDOTCOM_API_KEY": "two",
        }

    def test_legacy_plaintext_is_encrypted_on_first_save(self, cred_path, fake_crypto):
        cred_path.write_text(
            '[web_search]\nTAVILY_API_KEY = "legacy"\n', encoding="utf-8"
        )
        assert load_credentials(path=cred_path) == {
            "web_search": {"TAVILY_API_KEY": "legacy"}
        }

        save_credential("web_search", "YOUDOTCOM_API_KEY", "new", path=cred_path)

        raw = cred_path.read_text(encoding="utf-8")
        assert raw.startswith("gAAAAA")
        assert "legacy" not in raw
        assert load_credentials(path=cred_path)["web_search"] == {
            "TAVILY_API_KEY": "legacy",
            "YOUDOTCOM_API_KEY": "new",
        }

    def test_no_plaintext_replica_is_left_behind(self, cred_path, fake_crypto):
        save_credential("web_search", "TAVILY_API_KEY", "tvly-secret", path=cred_path)

        assert sorted(p.name for p in cred_path.parent.iterdir()) == [
            "credentials.toml",
            "credentials.toml.key",
        ]

    def test_delete_keeps_the_store_encrypted(self, cred_path, fake_crypto):
        save_credential("web_search", "TAVILY_API_KEY", "one", path=cred_path)
        save_credential("web_search", "YOUDOTCOM_API_KEY", "two", path=cred_path)

        delete_credential("web_search", "TAVILY_API_KEY", path=cred_path)

        assert cred_path.read_text(encoding="utf-8").startswith("gAAAAA")
        assert load_credentials(path=cred_path) == {
            "web_search": {"YOUDOTCOM_API_KEY": "two"}
        }


class TestEncryptionFailSafes:
    """An unreadable store is never overwritten, renamed, or silently emptied."""

    def test_plaintext_fallback_when_crypto_is_absent(self, cred_path, monkeypatch):
        monkeypatch.setattr("openjarvis.core.credentials._fernet", lambda: None)

        save_credential("web_search", "TAVILY_API_KEY", "tvly-plain", path=cred_path)

        raw = cred_path.read_text(encoding="utf-8")
        assert "tvly-plain" in raw  # plaintext TOML, not a fake encryption claim
        status = credential_store_status(path=cred_path)
        assert status["encrypted"] is False
        assert status["crypto_available"] is False
        assert status["reason"] is None

    def test_undecryptable_store_is_not_overwritten_or_renamed(
        self, cred_path, fake_crypto
    ):
        save_credential("web_search", "TAVILY_API_KEY", "tvly-secret", path=cred_path)
        key_file = cred_path.with_name("credentials.toml.key")
        # Replace the key: the token now exists but cannot be authenticated.
        key_file.write_bytes(_FakeFernet.generate_key())

        before = cred_path.read_bytes()
        names_before = sorted(p.name for p in cred_path.parent.iterdir())

        with pytest.raises(RuntimeError, match="Refusing to modify"):
            save_credential("web_search", "YOUDOTCOM_API_KEY", "x", path=cred_path)

        assert cred_path.read_bytes() == before
        assert sorted(p.name for p in cred_path.parent.iterdir()) == names_before
        assert not list(cred_path.parent.glob("credentials.toml.corrupt-*"))

    def test_encrypted_store_without_crypto_is_refused(
        self, cred_path, fake_crypto, monkeypatch
    ):
        save_credential("web_search", "TAVILY_API_KEY", "tvly-secret", path=cred_path)
        before = cred_path.read_bytes()
        monkeypatch.setattr("openjarvis.core.credentials._fernet", lambda: None)

        assert load_credentials(path=cred_path) == {}
        status = credential_store_status(path=cred_path)
        assert status["encrypted"] is True
        assert status["reason"]

        with pytest.raises(RuntimeError, match="Refusing to modify"):
            save_credential("web_search", "YOUDOTCOM_API_KEY", "x", path=cred_path)
        with pytest.raises(RuntimeError, match="Refusing to modify"):
            delete_credential("web_search", "TAVILY_API_KEY", path=cred_path)

        assert cred_path.read_bytes() == before

    def test_status_does_not_rename_a_malformed_store(self, cred_path, fake_crypto):
        cred_path.write_text("[broken\n", encoding="utf-8")

        status = credential_store_status(path=cred_path)

        assert status["reason"]
        assert cred_path.exists()
        assert not list(cred_path.parent.glob("credentials.toml.corrupt-*"))


class TestCredentialStoreStatus:
    def test_missing_store_reports_plaintext(self, cred_path, fake_crypto):
        status = credential_store_status(path=cred_path)

        assert status == {
            "path": str(cred_path),
            "encrypted": False,
            "crypto_available": True,
            "reason": None,
            "backend": "none",
            "keyring_available": False,
            "stored": False,
        }

    def test_encrypted_store_reports_encrypted(self, cred_path, fake_crypto):
        save_credential("web_search", "TAVILY_API_KEY", "tvly-secret", path=cred_path)

        status = credential_store_status(path=cred_path)

        assert status["encrypted"] is True
        assert status["crypto_available"] is True
        assert status["reason"] is None


class _FakeKeyring:
    """In-memory OS-keyring stand-in with optional failure injection."""

    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}
        self.set_calls = 0
        self.fail_set_on_call: int | None = None
        self.corrupt_set = False

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.set_calls += 1
        if self.fail_set_on_call == self.set_calls:
            raise RuntimeError("synthetic keyring write failure")
        self.data[(service, username)] = "{}" if self.corrupt_set else value

    def delete_password(self, service: str, username: str) -> None:
        self.data.pop((service, username), None)


@pytest.fixture
def synth_keyring(monkeypatch):
    keyring = _FakeKeyring()
    monkeypatch.setattr(
        "openjarvis.core.credentials._keyring_backend", lambda: keyring
    )
    return keyring


class TestKeyringBackendSelection:
    def test_default_preference_is_auto(self, monkeypatch):
        monkeypatch.delenv("OPENJARVIS_CREDENTIAL_BACKEND", raising=False)
        assert credentials_module._credential_backend_preference() == "auto"

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("file", "file"),
            ("encrypted-file", "file"),
            ("keyring", "keyring"),
            ("os-keyring", "keyring"),
            ("auto", "auto"),
            ("unexpected", "file"),
        ],
    )
    def test_env_preference_parsing(self, monkeypatch, raw, expected):
        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", raw)
        assert credentials_module._credential_backend_preference() == expected

    def test_file_backend_never_probes_keyring(self, monkeypatch):
        calls: list[int] = []

        def fake_default():
            calls.append(1)
            return _FakeKeyring()

        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
        monkeypatch.setattr(
            "openjarvis.core.credentials._default_keyring_backend",
            fake_default,
        )
        assert credentials_module._keyring_backend() is None
        assert credentials_module.keyring_available() is False
        assert calls == []

    def test_auto_and_keyring_use_default_backend(self, monkeypatch, synth_keyring):
        monkeypatch.setattr(
            "openjarvis.core.credentials._default_keyring_backend",
            lambda: synth_keyring,
        )
        for raw in ("auto", "keyring"):
            monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", raw)
            assert credentials_module._keyring_backend() is synth_keyring
            assert credentials_module.keyring_available() is True


class TestToolCredentialsKeyring:
    def test_round_trip_and_delete_never_write_file(self, cred_path, synth_keyring):
        save_credential(
            "web_search",
            "TAVILY_API_KEY",
            "SYNTH_TAVILY_SECRET",
            path=cred_path,
        )

        assert not cred_path.exists()
        assert not cred_path.with_name("credentials.toml.key").exists()
        entry = synth_keyring.data[
            (credentials_module._KEYRING_SERVICE, "tool:web_search")
        ]
        assert json.loads(entry) == {"TAVILY_API_KEY": "SYNTH_TAVILY_SECRET"}

        assert load_credentials(path=cred_path) == {
            "web_search": {"TAVILY_API_KEY": "SYNTH_TAVILY_SECRET"}
        }
        status = credential_store_status(path=cred_path)
        assert status["backend"] == "keyring"
        assert status["encrypted"] is True
        assert status["stored"] is True
        assert status["keyring_available"] is True
        assert status["reason"] is None

        delete_credential("web_search", "TAVILY_API_KEY", path=cred_path)
        assert synth_keyring.data == {}
        assert load_credentials(path=cred_path) == {}
        status = credential_store_status(path=cred_path)
        assert status["stored"] is False
        assert status["backend"] == "none"

    def test_legacy_plaintext_file_migrates_after_read_back(
        self, cred_path, synth_keyring
    ):
        cred_path.write_text(
            '[web_search]\nTAVILY_API_KEY = "SYNTH_LEGACY_TOOL"\n',
            encoding="utf-8",
        )

        assert load_credentials(path=cred_path) == {
            "web_search": {"TAVILY_API_KEY": "SYNTH_LEGACY_TOOL"}
        }

        assert not cred_path.exists()
        assert not cred_path.with_name("credentials.toml.key").exists()
        assert not list(cred_path.parent.glob("credentials.toml.corrupt-*"))
        entry = synth_keyring.data[
            (credentials_module._KEYRING_SERVICE, "tool:web_search")
        ]
        assert json.loads(entry) == {"TAVILY_API_KEY": "SYNTH_LEGACY_TOOL"}

    def test_legacy_encrypted_file_migrates_and_retires_key(
        self, cred_path, fake_crypto, synth_keyring, monkeypatch
    ):
        monkeypatch.setattr(
            "openjarvis.core.credentials._keyring_backend", lambda: None
        )
        save_credential(
            "web_search", "TAVILY_API_KEY", "SYNTH_ENCRYPTED_TOOL", path=cred_path
        )
        assert cred_path.exists()
        assert cred_path.with_name("credentials.toml.key").exists()

        monkeypatch.setattr(
            "openjarvis.core.credentials._keyring_backend", lambda: synth_keyring
        )
        assert load_credentials(path=cred_path) == {
            "web_search": {"TAVILY_API_KEY": "SYNTH_ENCRYPTED_TOOL"}
        }
        assert not cred_path.exists()
        assert not cred_path.with_name("credentials.toml.key").exists()
        assert "SYNTH_ENCRYPTED_TOOL" in synth_keyring.data[
            (credentials_module._KEYRING_SERVICE, "tool:web_search")
        ]

    def test_migration_failure_leaves_file_and_rolls_back(
        self, cred_path, synth_keyring, caplog
    ):
        legacy = (
            '[web_search]\nTAVILY_API_KEY = "SYNTH_ROLLBACK_ONE"\n\n'
            '[email]\nEMAIL_PASSWORD = "SYNTH_ROLLBACK_TWO"\n'
        )
        cred_path.write_text(legacy, encoding="utf-8")
        before = cred_path.read_bytes()
        synth_keyring.fail_set_on_call = 2

        assert load_credentials(path=cred_path) == {
            "web_search": {"TAVILY_API_KEY": "SYNTH_ROLLBACK_ONE"},
            "email": {"EMAIL_PASSWORD": "SYNTH_ROLLBACK_TWO"},
        }

        assert cred_path.read_bytes() == before
        assert synth_keyring.data == {}
        assert "SYNTH_ROLLBACK" not in caplog.text

    def test_migration_read_back_failure_rolls_back(
        self, cred_path, synth_keyring, caplog
    ):
        cred_path.write_text(
            '[web_search]\nTAVILY_API_KEY = "SYNTH_MISMATCH_TOOL"\n',
            encoding="utf-8",
        )
        before = cred_path.read_bytes()
        synth_keyring.corrupt_set = True

        assert load_credentials(path=cred_path) == {
            "web_search": {"TAVILY_API_KEY": "SYNTH_MISMATCH_TOOL"}
        }
        assert cred_path.read_bytes() == before
        assert synth_keyring.data == {}
        assert "SYNTH_MISMATCH" not in caplog.text

    def test_conflicting_keyring_keeps_file_and_refuses_writes(
        self, cred_path, synth_keyring, caplog
    ):
        legacy = (
            '[web_search]\nTAVILY_API_KEY = "SYNTH_FILE_TOOL"\n\n'
            '[email]\nEMAIL_PASSWORD = "SYNTH_FILE_MAIL"\n'
        )
        cred_path.write_text(legacy, encoding="utf-8")
        synth_keyring.data[
            (credentials_module._KEYRING_SERVICE, "tool:email")
        ] = json.dumps({"EMAIL_PASSWORD": "SYNTH_KEYRING_MAIL"})
        before = cred_path.read_bytes()

        loaded = load_credentials(path=cred_path)

        assert loaded == {
            "web_search": {"TAVILY_API_KEY": "SYNTH_FILE_TOOL"},
            "email": {"EMAIL_PASSWORD": "SYNTH_FILE_MAIL"},
        }
        assert cred_path.read_bytes() == before
        assert "conflict" in caplog.text.lower()
        assert set(synth_keyring.data) == {
            (credentials_module._KEYRING_SERVICE, "tool:email")
        }

        with pytest.raises(RuntimeError, match="Refusing to modify"):
            save_credential(
                "web_search", "TAVILY_API_KEY", "SYNTH_NEW", path=cred_path
            )
        assert cred_path.read_bytes() == before

    def test_keyring_write_failure_does_not_set_env_or_leak_secret(
        self, cred_path, synth_keyring, monkeypatch
    ):
        monkeypatch.delenv("TAVILY_API_KEY", raising=False)
        synth_keyring.fail_set_on_call = 1

        with pytest.raises(OSError) as excinfo:
            save_credential(
                "web_search",
                "TAVILY_API_KEY",
                "SYNTH_WRITE_FAILURE",
                path=cred_path,
            )

        assert "SYNTH_WRITE_FAILURE" not in str(excinfo.value)
        assert "TAVILY_API_KEY" not in os.environ
        assert synth_keyring.data == {}
        assert not cred_path.exists()


class TestSecretJsonStore:
    def test_keyring_round_trip_uses_non_secret_marker(
        self, tmp_path, synth_keyring
    ):
        path = tmp_path / "connectors" / "google.json"
        payload = {
            "access_token": "SYNTH_GOOGLE_ACCESS",
            "refresh_token": "SYNTH_GOOGLE_REFRESH",
        }

        save_secret_json(path, payload)

        assert path.exists()
        raw = path.read_text(encoding="utf-8")
        assert json.loads(raw) == {"storage": "os-keyring"}
        assert "SYNTH_" not in raw
        assert not path.with_name("google.json.key").exists()
        assert load_secret_json(path) == payload

        delete_secret_json(path)
        assert not path.exists()
        assert synth_keyring.data == {}
        assert load_secret_json(path) is None

    def test_plaintext_json_migrates_to_keyring_with_marker(
        self, tmp_path, synth_keyring
    ):
        path = tmp_path / "connectors" / "strava.json"
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps({"access_token": "SYNTH_STRAVA_ACCESS"}),
            encoding="utf-8",
        )

        assert load_secret_json(path) == {"access_token": "SYNTH_STRAVA_ACCESS"}

        raw = path.read_text(encoding="utf-8")
        assert json.loads(raw) == {"storage": "os-keyring"}
        assert "SYNTH_STRAVA" not in raw

    def test_encrypted_json_migrates_to_keyring_and_retires_key(
        self, tmp_path, fake_crypto, synth_keyring, monkeypatch
    ):
        path = tmp_path / "connectors" / "spotify.json"
        monkeypatch.setattr(
            "openjarvis.core.credentials._keyring_backend", lambda: None
        )
        save_secret_json(path, {"access_token": "SYNTH_SPOTIFY_ACCESS"})
        assert path.read_text(encoding="utf-8").startswith("gAAAAA")
        assert path.with_name("spotify.json.key").exists()

        monkeypatch.setattr(
            "openjarvis.core.credentials._keyring_backend", lambda: synth_keyring
        )
        assert load_secret_json(path) == {"access_token": "SYNTH_SPOTIFY_ACCESS"}
        assert json.loads(path.read_text(encoding="utf-8")) == {
            "storage": "os-keyring"
        }
        assert not path.with_name("spotify.json.key").exists()

    def test_file_fallback_encrypts_and_round_trips(
        self, tmp_path, fake_crypto, monkeypatch
    ):
        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
        path = tmp_path / "connectors" / "oura.json"

        save_secret_json(path, {"token": "SYNTH_OURA_PAT"})

        raw = path.read_text(encoding="utf-8")
        assert raw.startswith("gAAAAA")
        assert "SYNTH_OURA_PAT" not in raw
        assert path.with_name("oura.json.key").exists()
        assert load_secret_json(path) == {"token": "SYNTH_OURA_PAT"}

        delete_secret_json(path)
        assert not path.exists()
        assert not path.with_name("oura.json.key").exists()

    def test_malformed_plaintext_json_is_preserved_as_corrupt(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
        path = tmp_path / "connectors" / "weather.json"
        path.parent.mkdir(parents=True)
        path.write_text("{broken", encoding="utf-8")

        assert load_secret_json(path) is None

        assert not path.exists()
        backups = list(path.parent.glob("weather.json.corrupt-*"))
        assert len(backups) == 1
        assert backups[0].read_text(encoding="utf-8") == "{broken"

    def test_unreadable_encrypted_file_is_not_overwritten_or_renamed(
        self, tmp_path, fake_crypto, monkeypatch
    ):
        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
        path = tmp_path / "connectors" / "github.json"
        save_secret_json(path, {"token": "SYNTH_GITHUB_PAT"})
        key_file = path.with_name("github.json.key")
        key_file.write_bytes(_FakeFernet.generate_key())
        before = path.read_bytes()

        assert load_secret_json(path) is None
        assert path.read_bytes() == before
        assert not list(path.parent.glob("github.json.corrupt-*"))

        with pytest.raises(OSError, match="Refusing to overwrite"):
            save_secret_json(path, {"token": "SYNTH_NEW_PAT"})
        assert path.read_bytes() == before

    def test_keyring_write_failure_is_sanitized_and_rolls_back(
        self, tmp_path, synth_keyring
    ):
        path = tmp_path / "connectors" / "google_tasks.json"
        synth_keyring.fail_set_on_call = 1

        with pytest.raises(OSError) as excinfo:
            save_secret_json(path, {"access_token": "SYNTH_TASKS_ACCESS"})

        assert "SYNTH_TASKS_ACCESS" not in str(excinfo.value)
        assert synth_keyring.data == {}
        assert not path.exists()

    def test_marker_without_keyring_entry_is_not_treated_as_data(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
        path = tmp_path / "connectors" / "granola.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"storage": "os-keyring"}', encoding="utf-8")

        assert load_secret_json(path) is None
        assert json.loads(path.read_text(encoding="utf-8")) == {
            "storage": "os-keyring"
        }
        with pytest.raises(OSError, match="OS keyring"):
            delete_secret_json(path)
        assert path.exists()

    def test_keyring_marker_save_does_not_clobber_unreadable_encrypted_file(
        self, tmp_path, fake_crypto, synth_keyring, monkeypatch
    ):
        path = tmp_path / "connectors" / "dropbox.json"
        monkeypatch.setattr(
            "openjarvis.core.credentials._keyring_backend", lambda: None
        )
        save_secret_json(path, {"token": "SYNTH_DROPBOX"})
        path.with_name("dropbox.json.key").write_bytes(_FakeFernet.generate_key())
        before = path.read_bytes()

        monkeypatch.setattr(
            "openjarvis.core.credentials._keyring_backend", lambda: synth_keyring
        )
        with pytest.raises(OSError, match="unreadable encrypted"):
            save_secret_json(path, {"token": "SYNTH_REPLACEMENT"})
        assert path.read_bytes() == before
        assert synth_keyring.data == {}

class TestMigrateBackupRestore:
    @pytest.fixture
    def home(self, tmp_path, monkeypatch):
        config_dir = tmp_path / "openjarvis"
        connectors_dir = config_dir / "connectors"
        connectors_dir.mkdir(parents=True)
        monkeypatch.setattr(
            credentials_module,
            "_default_path",
            lambda: config_dir / "credentials.toml",
        )
        monkeypatch.setattr(
            credentials_module, "_connectors_dir", lambda: connectors_dir
        )
        return config_dir

    def test_migrate_file_backend_encrypts_plaintext(
        self, home, fake_crypto, caplog, monkeypatch
    ):
        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
        tool_path = home / "credentials.toml"
        tool_path.write_text(
            '[web_search]\nTAVILY_API_KEY = "SYNTH_MIGRATE_TOOL"\n',
            encoding="utf-8",
        )
        connector_path = home / "connectors" / "strava.json"
        connector_path.write_text(
            json.dumps({"access_token": "SYNTH_MIGRATE_STRAVA"}),
            encoding="utf-8",
        )

        summary = credentials_module.migrate_credentials()

        assert summary["tool_store"] == "encrypted_file"
        assert summary["connectors"]["strava.json"] == "encrypted_file"
        assert summary["errors"] == []
        assert "SYNTH_MIGRATE" not in json.dumps(summary)
        assert "SYNTH_MIGRATE" not in caplog.text
        assert tool_path.read_text(encoding="utf-8").startswith("gAAAAA")
        assert connector_path.read_text(encoding="utf-8").startswith("gAAAAA")
        assert load_credentials(path=tool_path) == {
            "web_search": {"TAVILY_API_KEY": "SYNTH_MIGRATE_TOOL"}
        }
        assert load_secret_json(connector_path) == {
            "access_token": "SYNTH_MIGRATE_STRAVA"
        }

    def test_migrate_to_keyring_retires_plaintext_files(self, home, synth_keyring):
        tool_path = home / "credentials.toml"
        tool_path.write_text(
            '[web_search]\nTAVILY_API_KEY = "SYNTH_KEYRING_TOOL"\n',
            encoding="utf-8",
        )
        connector_path = home / "connectors" / "google.json"
        connector_path.write_text(
            json.dumps({"access_token": "SYNTH_KEYRING_GOOGLE"}),
            encoding="utf-8",
        )

        summary = credentials_module.migrate_credentials()

        assert summary["tool_store"] == "keyring"
        assert summary["connectors"]["google.json"] == "keyring"
        assert not tool_path.exists()
        assert not tool_path.with_name("credentials.toml.key").exists()
        assert json.loads(connector_path.read_text(encoding="utf-8")) == {
            "storage": "os-keyring"
        }
        assert "SYNTH_KEYRING" not in json.dumps(summary)

    def test_migrate_conflicting_connector_leaves_file_and_keyring_untouched(
        self, home, synth_keyring
    ):
        connector_path = home / "connectors" / "strava.json"
        connector_path.write_text(
            json.dumps({"access_token": "SYNTH_FILE_STRAVA"}),
            encoding="utf-8",
        )
        before = connector_path.read_bytes()
        backend = credentials_module._keyring_backend()
        username = credentials_module._secret_keyring_username(connector_path)
        synth_keyring.data[(credentials_module._KEYRING_SERVICE, username)] = (
            credentials_module._canonical_json({"access_token": "SYNTH_KEYRING_STRAVA"})
        )
        keyring_before = dict(synth_keyring.data)

        summary = credentials_module.migrate_credentials()

        assert summary["connectors"]["strava.json"] == "conflict"
        assert "strava.json" in summary["errors"]
        assert connector_path.read_bytes() == before
        assert synth_keyring.data == keyring_before
        assert backend is not None

    def test_migrate_tool_conflict_leaves_file_untouched(self, home, synth_keyring):
        tool_path = home / "credentials.toml"
        tool_path.write_text(
            '[web_search]\nTAVILY_API_KEY = "SYNTH_FILE_TOOL"\n',
            encoding="utf-8",
        )
        before = tool_path.read_bytes()
        synth_keyring.data[
            (credentials_module._KEYRING_SERVICE, "tool:web_search")
        ] = json.dumps({"TAVILY_API_KEY": "SYNTH_KEYRING_TOOL"})

        with pytest.raises(RuntimeError, match="left untouched"):
            credentials_module.migrate_credentials()

        assert tool_path.read_bytes() == before
        assert json.loads(
            synth_keyring.data[
                (credentials_module._KEYRING_SERVICE, "tool:web_search")
            ]
        ) == {"TAVILY_API_KEY": "SYNTH_KEYRING_TOOL"}

    def test_migrate_tool_keyring_failure_leaves_file_untouched(
        self, home, synth_keyring
    ):
        tool_path = home / "credentials.toml"
        tool_path.write_text(
            '[web_search]\nTAVILY_API_KEY = "SYNTH_FAIL_TOOL"\n',
            encoding="utf-8",
        )
        before = tool_path.read_bytes()
        synth_keyring.fail_set_on_call = 1

        with pytest.raises(RuntimeError, match="left untouched"):
            credentials_module.migrate_credentials()

        assert tool_path.read_bytes() == before
        assert synth_keyring.data == {}

    def test_migrate_connector_keyring_failure_leaves_file_untouched(
        self, home, synth_keyring
    ):
        connector_path = home / "connectors" / "oura.json"
        connector_path.write_text(
            json.dumps({"token": "SYNTH_FAIL_OURA"}),
            encoding="utf-8",
        )
        before = connector_path.read_bytes()
        synth_keyring.fail_set_on_call = 1

        summary = credentials_module.migrate_credentials()

        assert summary["connectors"]["oura.json"] == "error"
        assert connector_path.read_bytes() == before
        assert synth_keyring.data == {}

    def test_backup_and_restore_round_trip_no_overwrite_by_default(
        self, home, tmp_path, fake_crypto, monkeypatch
    ):
        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
        tool_path = home / "credentials.toml"
        connector_path = home / "connectors" / "spotify.json"
        save_credential(
            "web_search", "TAVILY_API_KEY", "SYNTH_BACKUP_TOOL", path=tool_path
        )
        save_secret_json(connector_path, {"access_token": "SYNTH_BACKUP_SPOTIFY"})

        backup_dir = tmp_path / "backups"
        backup_dir.mkdir()
        backup_path = backup_dir / "credentials.backup"
        summary = credentials_module.backup_credentials(backup_path)

        assert summary["tool_sections"] == 1
        assert summary["connector_secrets"] == 1
        assert summary["skipped_keyring"] == []
        assert backup_path.exists()
        assert backup_path.with_name("credentials.backup.key").exists()
        assert "SYNTH_BACKUP" not in backup_path.read_text(encoding="utf-8")
        assert "SYNTH_BACKUP" not in json.dumps(summary)

        with pytest.raises(FileExistsError):
            credentials_module.backup_credentials(backup_path)

        tool_path.unlink()
        tool_path.with_name("credentials.toml.key").unlink()
        connector_path.unlink()
        connector_path.with_name("spotify.json.key").unlink()

        restored = credentials_module.restore_credentials(backup_path)
        assert restored["tool_sections"] == 1
        assert restored["connector_secrets"] == 1
        assert "SYNTH_BACKUP" not in json.dumps(restored)
        assert load_credentials(path=tool_path) == {
            "web_search": {"TAVILY_API_KEY": "SYNTH_BACKUP_TOOL"}
        }
        assert load_secret_json(connector_path) == {
            "access_token": "SYNTH_BACKUP_SPOTIFY"
        }

        with pytest.raises(FileExistsError, match="overwrite"):
            credentials_module.restore_credentials(backup_path)
        overwritten = credentials_module.restore_credentials(
            backup_path, overwrite=True
        )
        assert overwritten["overwritten"] is True

    def test_restore_validates_before_writing_anything(
        self, home, tmp_path, fake_crypto, monkeypatch
    ):
        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
        tool_path = home / "credentials.toml"
        save_credential(
            "web_search", "TAVILY_API_KEY", "SYNTH_VALIDATE_TOOL", path=tool_path
        )
        backup_dir = tmp_path / "backups"
        backup_dir.mkdir()
        backup_path = backup_dir / "credentials.backup"
        credentials_module.backup_credentials(backup_path)
        backup_path.with_name("credentials.backup.key").write_bytes(
            _FakeFernet.generate_key()
        )
        tool_path.unlink()
        tool_path.with_name("credentials.toml.key").unlink()

        with pytest.raises(ValueError, match="could not be decrypted"):
            credentials_module.restore_credentials(backup_path)

        assert not tool_path.exists()
        assert load_credentials(path=tool_path) == {}

    def test_restore_rejects_unknown_connector_file_and_writes_nothing(
        self, home, tmp_path, fake_crypto, monkeypatch
    ):
        monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
        backup_dir = tmp_path / "backups"
        backup_dir.mkdir()
        backup_path = backup_dir / "bad.backup"
        key = _FakeFernet.generate_key()
        backup_path.with_name("bad.backup.key").write_bytes(key)
        payload = {
            "format": credentials_module._BACKUP_FORMAT,
            "version": credentials_module._BACKUP_VERSION,
            "tool_credentials": {
                "web_search": {"TAVILY_API_KEY": "SYNTH_UNSAFE_TOOL"}
            },
            "connector_secrets": {"../escape.json": {"token": "SYNTH_UNSAFE"}},
        }
        backup_path.write_text(
            _FakeFernet(key)
            .encrypt(json.dumps(payload).encode("utf-8"))
            .decode("ascii"),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="unknown connector"):
            credentials_module.restore_credentials(backup_path)

        tool_path = home / "credentials.toml"
        assert not tool_path.exists()
        assert not (home / "escape.json").exists()
        assert not (home / "connectors" / "escape.json").exists()

    def test_backup_keyring_entries_require_explicit_include_flag(
        self, home, tmp_path, synth_keyring, fake_crypto
    ):
        tool_path = home / "credentials.toml"
        connector_path = home / "connectors" / "google.json"
        save_credential(
            "web_search", "TAVILY_API_KEY", "SYNTH_KEYRING_BACKUP", path=tool_path
        )
        save_secret_json(connector_path, {"access_token": "SYNTH_KEYRING_GOOGLE"})
        backup_dir = tmp_path / "backups"
        backup_dir.mkdir()

        skipped = credentials_module.backup_credentials(backup_dir / "without")
        assert "tool_credentials" in skipped["skipped_keyring"]
        assert "google.json" in skipped["skipped_keyring"]
        assert skipped["tool_sections"] == 0
        assert skipped["connector_secrets"] == 0

        included = credentials_module.backup_credentials(
            backup_dir / "with", include_keyring=True
        )
        assert included["includes_keyring"] is True
        assert included["tool_sections"] == 1
        assert included["connector_secrets"] == 1
        assert included["skipped_keyring"] == []
        assert "SYNTH_KEYRING" not in json.dumps(included)

