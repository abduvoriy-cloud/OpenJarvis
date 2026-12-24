"""Tests for the ``jarvis vault`` CLI commands."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import pytest
from click.testing import CliRunner

from openjarvis.cli.vault_cmd import vault


class TestVaultCmd:
    def test_vault_group_help(self) -> None:
        result = CliRunner().invoke(vault, ["--help"])
        assert result.exit_code == 0
        assert "set" in result.output
        assert "get" in result.output
        assert "list" in result.output
        assert "remove" in result.output

    @pytest.mark.parametrize("args", [["list"], ["get", "k"], ["remove", "k"]])
    def test_existing_vault_without_crypto_fails_actionably(
        self, tmp_path: Path, args
    ) -> None:
        """A vault that exists but cannot be opened must not report "empty".

        The backend is missing, so every read silently returned ``{}`` and the
        CLI printed "Vault is empty" with exit 0 — telling the user they have no
        secrets when in fact it could not read any.
        """
        vault_file = tmp_path / "vault.enc"
        vault_file.write_bytes(b"gAAAAAB-ciphertext-from-a-crypto-capable-machine")

        with (
            mock.patch("openjarvis.cli.vault_cmd._VAULT_FILE", vault_file),
            mock.patch("openjarvis.cli.vault_cmd._fernet", return_value=(
                None,
                "The vault needs the 'cryptography' package",
            )),
        ):
            result = CliRunner().invoke(vault, args)

        assert result.exit_code == 1
        assert "cryptography" in result.output.lower()
        assert "empty" not in result.output.lower()

    def test_absent_vault_reads_as_empty_without_crypto(
        self, tmp_path: Path
    ) -> None:
        """No vault file genuinely means empty — that needs no backend."""
        with (
            mock.patch(
                "openjarvis.cli.vault_cmd._VAULT_FILE", tmp_path / "absent.enc"
            ),
            mock.patch("openjarvis.cli.vault_cmd._fernet", return_value=(
                None,
                "The vault needs the 'cryptography' package",
            )),
        ):
            result = CliRunner().invoke(vault, ["list"])

        assert result.exit_code == 0
        assert "empty" in result.output.lower()

    def test_vault_set_help(self) -> None:
        result = CliRunner().invoke(vault, ["set", "--help"])
        assert result.exit_code == 0

    def test_vault_get_help(self) -> None:
        result = CliRunner().invoke(vault, ["get", "--help"])
        assert result.exit_code == 0

    def test_vault_list_empty(self) -> None:
        with mock.patch(
            "openjarvis.cli.vault_cmd._VAULT_FILE",
            Path("/nonexistent/vault.enc"),
        ):
            result = CliRunner().invoke(vault, ["list"])
            assert result.exit_code == 0
            assert "empty" in result.output.lower()

    def test_vault_roundtrip(self, tmp_path: Path) -> None:
        pytest.importorskip("cryptography")

        vault_file = tmp_path / "vault.enc"
        key_file = tmp_path / ".vault_key"

        with (
            mock.patch("openjarvis.cli.vault_cmd._VAULT_FILE", vault_file),
            mock.patch("openjarvis.cli.vault_cmd._VAULT_KEY_FILE", key_file),
            mock.patch(
                "openjarvis.cli.vault_cmd.DEFAULT_CONFIG_DIR",
                tmp_path,
            ),
        ):
            runner = CliRunner()

            # Set a credential
            result = runner.invoke(vault, ["set", "MY_API_KEY", "secret123"])
            assert result.exit_code == 0

            # Get it back
            result = runner.invoke(vault, ["get", "MY_API_KEY"])
            assert result.exit_code == 0
            assert "secret123" in result.output

    def test_vault_remove_not_found(self) -> None:
        with mock.patch(
            "openjarvis.cli.vault_cmd._VAULT_FILE",
            Path("/nonexistent/vault.enc"),
        ):
            result = CliRunner().invoke(vault, ["remove", "nonexistent"])
            assert result.exit_code == 0
            assert "not found" in result.output.lower()
