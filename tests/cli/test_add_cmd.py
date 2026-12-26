"""Tests for the ``jarvis add`` CLI command."""

from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

from click.testing import CliRunner

from openjarvis.cli.add_cmd import _MCP_TEMPLATES, add


def _isolated(tmp_path: Path):
    """Point both the per-server dir and the registry file inside tmp_path."""
    mcp_dir = tmp_path / "mcp"
    servers_file = tmp_path / "mcp-servers.json"
    return mcp_dir, servers_file


class TestAddCmd:
    def test_add_help(self) -> None:
        result = CliRunner().invoke(add, ["--help"])
        assert result.exit_code == 0
        assert "MCP server" in result.output

    def test_add_unknown_server(self) -> None:
        result = CliRunner().invoke(add, ["unknown_server"])
        assert result.exit_code != 0
        assert "Unknown MCP server" in result.output
        # Should list known servers
        assert "github" in result.output
        assert "filesystem" in result.output
        assert "home-assistant" in result.output

    def test_add_known_server(self, tmp_path: Path) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(add, ["filesystem"])
            assert result.exit_code == 0
            assert "Added MCP server: filesystem" in result.output

            config_file = mcp_dir / "filesystem.json"
            assert config_file.exists()
            data = json.loads(config_file.read_text())
            assert data["command"] == "npx"
            assert "@modelcontextprotocol/server-filesystem" in data["args"]

            # The server is also registered in the shared servers list that
            # [tools.mcp] servers points at, otherwise it is never loaded.
            registered = json.loads(servers_file.read_text())
            assert [s["name"] for s in registered] == ["filesystem"]
            assert registered[0]["command"] == "npx"

    def test_add_with_key(self, tmp_path: Path) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(
                add,
                ["github", "--key", "test_token"],
            )
            assert result.exit_code == 0

            config_file = mcp_dir / "github.json"
            assert config_file.exists()
            data = json.loads(config_file.read_text())
            assert "env" in data
            assert data["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "test_token"
            # The token must not be echoed back to the terminal.
            assert "test_token" not in result.output

    def test_add_with_env_var_key(self, tmp_path: Path, monkeypatch) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        monkeypatch.setenv("GITHUB_PERSONAL_ACCESS_TOKEN", "env-secret")
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(add, ["github"])
            assert result.exit_code == 0
            data = json.loads((mcp_dir / "github.json").read_text())
            assert data["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "env-secret"
            assert "env-secret" not in result.output

    def test_mcp_templates_complete(self) -> None:
        required_fields = {"command", "args", "env_key", "description"}
        for name, tmpl in _MCP_TEMPLATES.items():
            assert required_fields.issubset(tmpl.keys()), (
                f"Template '{name}' missing fields: {required_fields - tmpl.keys()}"
            )


class TestAddHomeAssistant:
    def test_home_assistant_http_config(self, tmp_path: Path) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(
                add,
                [
                    "home-assistant",
                    "--url",
                    "https://home.local:8123/api/mcp",
                    "--key",
                    "ha-secret-token",
                ],
            )
            assert result.exit_code == 0, result.output
            assert "Added MCP server: home-assistant" in result.output
            # The token must never be printed.
            assert "ha-secret-token" not in result.output

            data = json.loads((mcp_dir / "home-assistant.json").read_text())
            assert data == {
                "name": "home-assistant",
                "url": "https://home.local:8123/api/mcp",
                "token": "ha-secret-token",
            }

            registered = json.loads(servers_file.read_text())
            assert registered == [data]

    def test_home_assistant_default_url_and_env_token(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        monkeypatch.setenv("HOME_ASSISTANT_TOKEN", "env-ha-token")
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(add, ["home-assistant"])
            assert result.exit_code == 0, result.output
            assert "env-ha-token" not in result.output
            data = json.loads((mcp_dir / "home-assistant.json").read_text())
            assert data["url"].endswith("/api/mcp")
            assert data["token"] == "env-ha-token"

    def test_home_assistant_without_token_is_not_reported_as_stored(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        monkeypatch.delenv("HOME_ASSISTANT_TOKEN", raising=False)
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(add, ["home-assistant"])
            assert result.exit_code == 0, result.output
            assert "No token was saved" in result.output
            assert "Token is stored locally" not in result.output
            data = json.loads((mcp_dir / "home-assistant.json").read_text())
            assert "token" not in data
            registered = json.loads(servers_file.read_text())
            assert "token" not in registered[0]

    def test_register_preserves_and_replaces_existing_entries(
        self, tmp_path: Path
    ) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        servers_file.write_text(
            json.dumps(
                [
                    {"name": "memory", "command": "npx", "args": ["-y", "mem"]},
                    {
                        "name": "home-assistant",
                        "url": "http://old.local:8123/api/mcp",
                        "token": "old",
                    },
                ]
            ),
            encoding="utf-8",
        )
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(
                add,
                [
                    "home-assistant",
                    "--url",
                    "https://new.local:8123/api/mcp",
                    "--key",
                    "new-token",
                ],
            )
            assert result.exit_code == 0, result.output

        registered = json.loads(servers_file.read_text())
        assert [s["name"] for s in registered] == ["memory", "home-assistant"]
        assert registered[0]["args"] == ["-y", "mem"]
        assert registered[1]["url"] == "https://new.local:8123/api/mcp"
        assert registered[1]["token"] == "new-token"

    def test_invalid_servers_file_is_not_overwritten(
        self, tmp_path: Path, capsys
    ) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        servers_file.write_text("{not valid json", encoding="utf-8")
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(add, ["home-assistant", "--key", "t"])
            assert result.exit_code == 0
            assert "Not registered in mcp-servers.json" in result.output
        # The broken registry file must stay untouched.
        assert servers_file.read_text(encoding="utf-8") == "{not valid json"

    def test_no_register_flag(self, tmp_path: Path) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(
                add, ["home-assistant", "--key", "t", "--no-register"]
            )
            assert result.exit_code == 0
            assert (mcp_dir / "home-assistant.json").exists()
            assert not servers_file.exists()

    def test_url_rejected_for_stdio_template(self, tmp_path: Path) -> None:
        mcp_dir, servers_file = _isolated(tmp_path)
        with mock.patch("openjarvis.cli.add_cmd._MCP_CONFIG_DIR", mcp_dir), (
            mock.patch("openjarvis.cli.add_cmd._MCP_SERVERS_FILE", servers_file)
        ):
            result = CliRunner().invoke(
                add, ["filesystem", "--url", "http://example.test/mcp"]
            )
            assert result.exit_code != 0
            assert "--url is only supported" in result.output
