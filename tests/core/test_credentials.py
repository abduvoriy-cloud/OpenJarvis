"""Tests for credential persistence module."""

import base64
import os

import pytest

from openjarvis.core.credentials import (
    TOOL_CREDENTIALS,
    credential_store_status,
    delete_credential,
    get_credential_status,
    inject_credentials,
    load_credentials,
    save_credential,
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
        }

    def test_encrypted_store_reports_encrypted(self, cred_path, fake_crypto):
        save_credential("web_search", "TAVILY_API_KEY", "tvly-secret", path=cred_path)

        status = credential_store_status(path=cred_path)

        assert status["encrypted"] is True
        assert status["crypto_available"] is True
        assert status["reason"] is None
