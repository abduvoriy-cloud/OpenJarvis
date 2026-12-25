"""Tests for ``jarvis connect`` CLI command."""

from __future__ import annotations

from unittest import mock

from click.testing import CliRunner

from openjarvis.cli import cli


def test_connect_list_no_connectors() -> None:
    """--list with an empty registry shows a 'no connectors' message."""
    runner = CliRunner()
    with mock.patch(
        "openjarvis.cli.connect_cmd.connect.__wrapped__"
        if hasattr(cli, "__wrapped__")
        else "openjarvis.core.registry.ConnectorRegistry.items",
        return_value=(),
    ):
        with mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.items",
            return_value=(),
        ):
            result = runner.invoke(cli, ["connect", "--list"])

    assert result.exit_code == 0
    assert "No connectors registered" in result.output


def test_connect_list_with_connector(tmp_path: object) -> None:
    """--list with a connector registered shows it in the table."""
    runner = CliRunner()

    # Build a minimal mock connector class
    mock_cls = mock.MagicMock()
    mock_cls.auth_type = "filesystem"
    mock_instance = mock.MagicMock()
    mock_instance.is_connected.return_value = True
    mock_cls.return_value = mock_instance

    with mock.patch(
        "openjarvis.core.registry.ConnectorRegistry.items",
        return_value=(("obsidian", mock_cls),),
    ):
        result = runner.invoke(cli, ["connect", "--list"])

    assert result.exit_code == 0
    assert "obsidian" in result.output


def test_connect_help() -> None:
    """--help exits 0 and mentions the word 'connect'."""
    runner = CliRunner()
    result = runner.invoke(cli, ["connect", "--help"])
    assert result.exit_code == 0
    assert "connect" in result.output.lower()


def test_connect_specific_source(tmp_path: object) -> None:
    """connect --path /nonexistent obsidian shows an error gracefully."""
    runner = CliRunner()

    mock_cls = mock.MagicMock()
    mock_cls.auth_type = "filesystem"
    mock_instance = mock.MagicMock()
    # Path does not exist -> is_connected returns False
    mock_instance.is_connected.return_value = False
    mock_cls.return_value = mock_instance

    with (
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.contains",
            return_value=True,
        ),
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.get",
            return_value=mock_cls,
        ),
    ):
        # --path before the positional source arg (standard Click group behaviour)
        result = runner.invoke(cli, ["connect", "--path", "/nonexistent", "obsidian"])

    assert result.exit_code == 0
    # Should mention the source and give an indication something went wrong
    assert "obsidian" in result.output or "nonexistent" in result.output


def _isolated_sync_paths(monkeypatch, tmp_path):
    """Point KnowledgeStore and SyncEngine at a temp config directory."""
    import openjarvis.connectors.sync_engine as sync_engine
    import openjarvis.core.config as core_config

    monkeypatch.setattr(core_config, "DEFAULT_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(sync_engine, "DEFAULT_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(
        "openjarvis.connectors.embeddings.default_embedder",
        lambda: None,
    )


def test_connect_sync_single_obsidian_indexes_vault(tmp_path, monkeypatch) -> None:
    """connect --sync <source> runs the real pipeline and saves a checkpoint."""
    import sqlite3

    from openjarvis.connectors.obsidian import ObsidianConnector
    from openjarvis.connectors.store import KnowledgeStore

    _isolated_sync_paths(monkeypatch, tmp_path / "config")
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("# Hello\n\nSync this note.", encoding="utf-8")

    runner = CliRunner()
    with (
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.contains",
            return_value=True,
        ),
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.get",
            return_value=ObsidianConnector,
        ),
    ):
        result = runner.invoke(
            cli,
            ["connect", "--sync", "--path", str(vault), "obsidian"],
        )

    assert result.exit_code == 0, result.output
    assert "obsidian" in result.output
    assert "chunks indexed" in result.output
    with KnowledgeStore() as store:
        assert store.count() >= 1
    with sqlite3.connect(tmp_path / "config" / "sync_state.db") as conn:
        row = conn.execute(
            "SELECT items_synced, last_sync FROM sync_state WHERE connector_id = ?",
            ("obsidian",),
        ).fetchone()
    assert row is not None
    assert row[0] >= 1
    assert row[1] is not None


def test_connect_sync_all_skips_disconnected_sources(tmp_path, monkeypatch) -> None:
    """connect --sync with no source syncs connected ones, skips the rest."""
    from openjarvis.connectors._stubs import Document

    _isolated_sync_paths(monkeypatch, tmp_path / "config")

    class Connected:
        connector_id = "fake_connected"
        auth_type = "local"

        def is_connected(self):
            return True

        def sync(self, *, since=None, cursor=None):
            yield Document(
                doc_id="fake_connected:1",
                source="fake_connected",
                doc_type="note",
                content="A synced note from the connected source.",
                title="Synced note",
            )

    class Disconnected:
        connector_id = "fake_off"
        auth_type = "oauth"

        def is_connected(self):
            return False

    with mock.patch(
        "openjarvis.core.registry.ConnectorRegistry.items",
        return_value=(
            ("fake_connected", Connected),
            ("fake_off", Disconnected),
        ),
    ):
        result = CliRunner().invoke(cli, ["connect", "--sync"])

    assert result.exit_code == 0, result.output
    assert "fake_connected" in result.output
    assert "fake_off: not connected - skipped" in result.output
    assert "1 source(s) synced" in result.output


def test_connect_sync_errors_and_disconnected_single_source(
    tmp_path, monkeypatch
) -> None:
    """A named disconnected source or a failing sync exits non-zero."""
    _isolated_sync_paths(monkeypatch, tmp_path / "config")

    class Disconnected:
        connector_id = "fake_off"
        auth_type = "oauth"

        def is_connected(self):
            return False

    with (
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.contains",
            return_value=True,
        ),
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.get",
            return_value=Disconnected,
        ),
    ):
        disconnected = CliRunner().invoke(
            cli, ["connect", "--sync", "fake_off"]
        )
    assert disconnected.exit_code == 1
    assert "not connected - skipped" in disconnected.output

    class Broken:
        connector_id = "fake_broken"
        auth_type = "local"

        def is_connected(self):
            return True

        def sync(self, *, since=None, cursor=None):
            raise RuntimeError("boom")

    with mock.patch(
        "openjarvis.core.registry.ConnectorRegistry.items",
        return_value=(("fake_broken", Broken),),
    ):
        failed = CliRunner().invoke(cli, ["connect", "--sync"])
    assert failed.exit_code == 1
    assert "fake_broken: sync failed: boom" in failed.output
    assert "1 failure(s)" in failed.output


def test_connect_sync_unknown_source() -> None:
    result = CliRunner().invoke(cli, ["connect", "--sync", "no_such_source"])
    assert result.exit_code == 1
    assert "Unknown source: no_such_source" in result.output


def test_connect_disconnect() -> None:
    """--disconnect gmail exits 0."""
    runner = CliRunner()

    mock_cls = mock.MagicMock()
    mock_instance = mock.MagicMock()
    mock_cls.return_value = mock_instance

    with (
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.contains",
            return_value=True,
        ),
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.get",
            return_value=mock_cls,
        ),
    ):
        result = runner.invoke(cli, ["connect", "--disconnect", "gmail"])

    assert result.exit_code == 0
    mock_instance.disconnect.assert_called_once()


def test_connect_token_delegates_to_set_token() -> None:
    """Token connectors with set_token() persist via the connector itself."""
    mock_cls = mock.MagicMock()
    mock_cls.auth_type = "token"
    mock_instance = mock.MagicMock()
    mock_instance.is_connected.side_effect = [False, True]
    mock_cls.return_value = mock_instance

    with (
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.contains",
            return_value=True,
        ),
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.get",
            return_value=mock_cls,
        ),
    ):
        result = CliRunner().invoke(
            cli, ["connect", "github_notifications"], input="ghp_test\n"
        )

    assert result.exit_code == 0, result.output
    assert "connected successfully" in result.output
    mock_instance.set_token.assert_called_once_with("ghp_test")


def test_connect_token_weather_prompts_api_key_and_location() -> None:
    """Weather-style token connectors use configure(api_key, location)."""
    mock_cls = mock.MagicMock()
    mock_cls.auth_type = "token"
    mock_instance = mock.MagicMock(spec=["is_connected", "configure"])
    mock_instance.is_connected.side_effect = [False, True]
    mock_cls.return_value = mock_instance

    with (
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.contains",
            return_value=True,
        ),
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.get",
            return_value=mock_cls,
        ),
    ):
        result = CliRunner().invoke(
            cli,
            ["connect", "weather"],
            input="owm_key\nTashkent,UZ\n",
        )

    assert result.exit_code == 0, result.output
    assert "connected successfully" in result.output
    mock_instance.configure.assert_called_once_with(
        api_key="owm_key", location="Tashkent,UZ"
    )


def test_connect_token_generic_fallback_writes_config_dir(
    tmp_path, monkeypatch
) -> None:
    """A token connector without set_token/configure saves <source>.json."""
    import openjarvis.core.config as core_config

    monkeypatch.setattr(core_config, "DEFAULT_CONFIG_DIR", tmp_path)

    class GenericToken:
        auth_type = "token"

        def is_connected(self):
            return (tmp_path / "connectors" / "generic.json").exists()

    with (
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.contains",
            return_value=True,
        ),
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.get",
            return_value=GenericToken,
        ),
    ):
        result = CliRunner().invoke(
            cli, ["connect", "generic"], input="tok\n"
        )

    assert result.exit_code == 0, result.output
    assert "connected successfully" in result.output
    assert (tmp_path / "connectors" / "generic.json").exists()


def test_connect_token_setup_failure_reports_error() -> None:
    """A rejected token is reported without claiming success."""
    mock_cls = mock.MagicMock()
    mock_cls.auth_type = "token"
    mock_instance = mock.MagicMock()
    mock_instance.is_connected.return_value = False
    mock_instance.set_token.side_effect = RuntimeError("bad token")
    mock_cls.return_value = mock_instance

    with (
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.contains",
            return_value=True,
        ),
        mock.patch(
            "openjarvis.core.registry.ConnectorRegistry.get",
            return_value=mock_cls,
        ),
    ):
        result = CliRunner().invoke(
            cli, ["connect", "oura"], input="nope\n"
        )

    assert result.exit_code == 0, result.output
    assert "Token setup failed for oura: bad token" in result.output
    assert "connected successfully" not in result.output
