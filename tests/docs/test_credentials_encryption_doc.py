"""Guards for the credentials-at-rest documentation.

`docs/user-guide/security.md` is the page that explains how secrets are stored.
An earlier version of the code wrote plaintext TOML while nothing documented
that, so "saved in the app" could be mistaken for "encrypted". These checks pin
the honest description: encrypted when the backend exists, plainly reported when
it does not, and never silently overwritten when it cannot be read.
"""

from __future__ import annotations

from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parents[2] / "docs" / "user-guide" / "security.md"
HEADING = "## Credentials at rest"


@pytest.fixture(scope="module")
def section() -> str:
    text = DOC.read_text(encoding="utf-8")
    assert HEADING in text, "security.md has no 'Credentials at rest' section"
    return text.split(HEADING, 1)[1].split("\n## ", 1)[0]


def test_names_the_store_and_key_paths(section: str) -> None:
    assert "credentials.toml" in section
    assert "credentials.toml.key" in section


def test_states_the_plaintext_fallback_is_reported(section: str) -> None:
    assert "security-signing" in section, "document how to install the backend"
    lowered = section.lower()
    assert "plaintext" in lowered


def test_states_an_unreadable_store_is_not_destroyed(section: str) -> None:
    lowered = section.lower()
    assert "not" in lowered and "renamed" in lowered
    assert "refuses" in lowered, "saving must be described as refusing, not repairing"


def test_distinguishes_the_vault(section: str) -> None:
    assert "vault.enc" in section


def test_documented_status_keys_match_the_function() -> None:
    from openjarvis.core.credentials import credential_store_status

    status = credential_store_status(Path(__file__).resolve().parents[2] / "nope.toml")
    for key in (
        "path",
        "encrypted",
        "crypto_available",
        "reason",
        "backend",
        "keyring_available",
        "stored",
    ):
        assert key in status
        assert key in DOC.read_text(encoding="utf-8")


def test_documents_keyring_backend_and_override(section: str) -> None:
    assert "OPENJARVIS_CREDENTIAL_BACKEND" in section
    assert "jarvis credentials migrate" in section
    assert "jarvis credentials backup" in section
    assert "jarvis credentials restore" in section
    assert "--include-keyring" in section
