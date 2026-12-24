"""Mission 8.4: ``jarvis workspace`` CLI command tests (isolated config only)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.security.audit import AuditLogger
from openjarvis.security.workspace_audit import (
    AUDIT_RECORDED,
    EVENT_READ_COMPLETED,
    reset_workspace_audit_sinks,
)
from openjarvis.security.workspace_auth import (
    WORKSPACE_TOOL_NAMES,
    list_authorizations,
    workspace_tools_enabled,
)
from openjarvis.tools._workspace import clear_denied_access_log
from openjarvis.tools.workspace_read import WorkspaceReadTool


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    config = home / "config.toml"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(config))
    reset_workspace_audit_sinks()
    clear_denied_access_log()
    yield config
    clear_denied_access_log()
    reset_workspace_audit_sinks()


@pytest.fixture
def project(tmp_path: Path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "note.txt").write_bytes(b"CLI-WORKSPACE-NOTE\n")
    return root


def _invoke(*args: str):
    return CliRunner().invoke(cli, list(args))


class TestWorkspaceCliListAuthorizeRemove:
    def test_help_lists_all_commands(self):
        result = _invoke("workspace", "--help")
        assert result.exit_code == 0
        for command in ("list", "authorize", "remove", "audit", "status"):
            assert command in result.output

    def test_list_without_config_reports_none_and_creates_nothing(
        self, _isolated_env
    ):
        config = _isolated_env
        human = _invoke("workspace", "list")
        assert human.exit_code == 0
        assert "deny-by-default" in human.output
        assert not config.exists()

        machine = _invoke("workspace", "list", "--json")
        assert machine.exit_code == 0
        payload = json.loads(machine.output)
        assert payload["workspace_count"] == 0
        assert payload["workspaces"] == []
        assert not config.exists()

    def test_authorize_list_remove_json_flow(self, project, _isolated_env):
        config = _isolated_env
        authorized = _invoke("workspace", "authorize", str(project), "--json")
        assert authorized.exit_code == 0, authorized.output
        payload = json.loads(authorized.output)
        assert payload["ok"] is True
        assert payload["action"] == "authorized"
        assert payload["changed"] is True
        assert payload["tools_enabled"] is False
        assert payload["tools_added"] == []
        workspace_id = payload["workspace"]["workspace_id"]
        assert payload["workspace"]["path"] == str(project.resolve())
        assert workspace_tools_enabled(config) is False

        listed = _invoke("workspace", "list", "--json")
        assert listed.exit_code == 0
        listing = json.loads(listed.output)
        assert listing["workspace_count"] == 1
        assert listing["workspaces"][0]["workspace_id"] == workspace_id

        human_list = _invoke("workspace", "list")
        assert human_list.exit_code == 0
        assert workspace_id in human_list.output

        removed = _invoke("workspace", "remove", workspace_id, "--json")
        assert removed.exit_code == 0
        removal = json.loads(removed.output)
        assert removal["ok"] is True
        assert removal["action"] == "removed"
        assert list_authorizations(config) == []

        again = _invoke("workspace", "remove", workspace_id)
        assert again.exit_code != 0
        assert "No authorized workspace matches" in again.output

    def test_authorize_enable_tools_is_additive(self, project, _isolated_env):
        config = _isolated_env
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_bytes(
            b'[tools]\nenabled = ["calculator", "web_search"]\n'
        )
        result = _invoke(
            "workspace", "authorize", str(project), "--enable-tools", "--json"
        )
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["ok"] is True
        assert payload["tools_enabled"] is True
        assert set(payload["tools_added"]) == set(WORKSPACE_TOOL_NAMES)

        import tomlkit

        doc = tomlkit.parse(config.read_text(encoding="utf-8"))
        enabled = list(doc["tools"]["enabled"])
        assert enabled[:2] == ["calculator", "web_search"]
        for name in WORKSPACE_TOOL_NAMES:
            assert enabled.count(name) == 1
        assert workspace_tools_enabled(config) is True

    def test_authorize_plain_human_output_explains_opt_in(
        self, project, _isolated_env
    ):
        result = _invoke("workspace", "authorize", str(project))
        assert result.exit_code == 0
        assert "Authorized workspace" in result.output
        assert "opt-in" in result.output

    @pytest.mark.parametrize(
        "bad_path",
        [
            "relative/path",
            str(Path.home()),
            "",
        ],
    )
    def test_authorize_rejections_exit_nonzero_without_config_change(
        self, bad_path, _isolated_env
    ):
        config = _isolated_env
        result = _invoke("workspace", "authorize", bad_path, "--json")
        assert result.exit_code != 0
        payload = json.loads(result.output)
        assert payload["ok"] is False
        assert payload["action"] == "rejected"
        assert not config.exists()

    def test_authorize_and_remove_with_corrupt_config_fail_cleanly(
        self, project, _isolated_env
    ):
        config = _isolated_env
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_bytes(b"[security\nbroken = [\n")
        result = _invoke("workspace", "authorize", str(project))
        assert result.exit_code != 0
        assert "Error:" in result.output
        assert "Traceback" not in result.output

        removed = _invoke("workspace", "remove", "ws-anything")
        assert removed.exit_code != 0
        assert "Error:" in removed.output
        assert "Traceback" not in removed.output

        listed = _invoke("workspace", "list")
        assert listed.exit_code != 0
        assert "Error:" in listed.output


class TestWorkspaceCliAuditAndStatus:
    def test_audit_command_read_only_on_missing_store(self, _isolated_env):
        config = _isolated_env
        home = Path(os.environ["OPENJARVIS_HOME"])
        default_db = home / "audit.db"
        result = _invoke("workspace", "audit", "--json")
        assert result.exit_code == 0
        payload = json.loads(result.output)
        assert payload["status"] == "missing"
        assert payload["records"] == []
        assert payload["db_path"] == str(default_db)
        assert not default_db.exists()
        assert not config.exists()

        human = _invoke("workspace", "audit")
        assert human.exit_code == 0
        assert "No durable workspace audit events yet" in human.output
        assert not default_db.exists()

    def test_audit_command_shows_and_filters_events(self, project, _isolated_env):
        config = _isolated_env
        db_path = config.parent / "audit.db"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_bytes(
            (
                "[security]\n"
                f'audit_log_path = {json.dumps(str(db_path))}\n'
            ).encode("utf-8")
        )
        logger = AuditLogger(db_path=db_path)
        try:
            read = WorkspaceReadTool(
                allowed_dirs=[str(project)], audit_logger=logger
            ).execute(path="note.txt")
            denied = WorkspaceReadTool(
                allowed_dirs=[str(project)], audit_logger=logger
            ).execute(path="../outside/secret.txt")
        finally:
            logger.close()
        assert read.success is True and read.metadata["audit_status"] == AUDIT_RECORDED
        assert denied.success is False

        result = _invoke("workspace", "audit", "--json", "--limit", "100")
        assert result.exit_code == 0
        payload = json.loads(result.output)
        assert payload["status"] == "ok"
        assert payload["db_path"] == str(db_path)
        events = [record["event"] for record in payload["records"]]
        assert EVENT_READ_COMPLETED in events
        assert "workspace_path_traversal_rejected" in events

        filtered = _invoke(
            "workspace",
            "audit",
            "--json",
            "--tool",
            "workspace_read",
            "--event",
            EVENT_READ_COMPLETED,
            "--limit",
            "1",
        )
        assert filtered.exit_code == 0
        filtered_payload = json.loads(filtered.output)
        assert len(filtered_payload["records"]) == 1
        assert filtered_payload["records"][0]["requested"] == "note.txt"
        assert filtered_payload["records"][0]["status"] == "success"

        human = _invoke("workspace", "audit", "--limit", "5")
        assert human.exit_code == 0
        assert "Audit database (read-only)" in human.output
        assert "workspace_read" in human.output

        # Inspection must not mutate the event count.
        after = AuditLogger(db_path=db_path)
        try:
            assert len(after.query_workspace(limit=100)) == len(payload["records"])
        finally:
            after.close()

    def test_status_json_and_human_match_runtime_probes(self, project, _isolated_env):
        config = _isolated_env
        empty = _invoke("workspace", "status", "--json")
        assert empty.exit_code == 0
        payload = json.loads(empty.output)
        assert payload["overall_status"] == "BLOCKED"
        assert payload["authorization"]["status"] == "BLOCKED"
        assert payload["tools"]["status"] == "HEALTHY"
        assert payload["audit"]["status"] == "UNVERIFIED"
        assert payload["verification"]["status"] == "HEALTHY"
        assert payload["platform_security_tests"]["status"] == "UNVERIFIED"
        assert not config.exists()

        authorized = _invoke(
            "workspace", "authorize", str(project), "--enable-tools", "--json"
        )
        assert authorized.exit_code == 0
        workspace_id = json.loads(authorized.output)["workspace"]["workspace_id"]

        db_path = config.parent / "audit.db"
        import tomlkit

        doc = tomlkit.parse(config.read_text(encoding="utf-8"))
        doc["security"]["audit_log_path"] = str(db_path)
        config.write_text(tomlkit.dumps(doc), encoding="utf-8")

        logger = AuditLogger(db_path=db_path)
        try:
            read = WorkspaceReadTool(
                allowed_dirs=[str(project)], audit_logger=logger
            ).execute(path="note.txt")
            assert read.success is True
        finally:
            logger.close()

        healthy = _invoke("workspace", "status", "--json")
        assert healthy.exit_code == 0
        report = json.loads(healthy.output)
        assert report["overall_status"] == "HEALTHY"
        assert report["authorization"]["status"] == "HEALTHY"
        assert report["authorization"]["active_workspace_count"] == 1
        assert report["authorization"]["tools_enabled_in_config"] is True
        assert report["tools"]["enabled_in_config"] is True
        assert report["audit"]["status"] == "HEALTHY"
        assert report["audit"]["last_successful"]["tool"] == "workspace_read"
        assert report["platform_security_tests"]["status"] == "UNVERIFIED"
        assert workspace_id in json.dumps(report["authorization"])

        human = _invoke("workspace", "status")
        assert human.exit_code == 0
        assert "Overall: HEALTHY" in human.output
        assert "Platform security tests: UNVERIFIED" in human.output
        assert "workspace_read verifier" in human.output
