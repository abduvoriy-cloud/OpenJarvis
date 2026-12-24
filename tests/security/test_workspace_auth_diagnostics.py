"""Mission 8.4 WP-D/WP-G: workspace authorization management and diagnostics.

All configuration, audit databases, and workspaces are isolated under pytest
temporary directories.  The real user configuration and the OpenJarvis source
repository are never authorized or modified.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from openjarvis.security.audit import AuditLogger
from openjarvis.security.workspace_audit import (
    AUDIT_RECORDED,
    EVENT_READ_COMPLETED,
    reset_workspace_audit_sinks,
)
from openjarvis.security.workspace_auth import (
    WORKSPACE_TOOL_NAMES,
    WorkspaceAuthorizationError,
    authorize_workspace,
    list_authorizations,
    remove_workspace,
    resolve_config_path,
    workspace_tools_enabled,
)
from openjarvis.security.workspace_diagnostics import (
    BLOCKED,
    DEGRADED,
    HEALTHY,
    UNAVAILABLE,
    UNVERIFIED,
    collect_workspace_diagnostics,
    configured_audit_path,
)
from openjarvis.tools._workspace import clear_denied_access_log
from openjarvis.tools.workspace_list import WorkspaceListTool
from openjarvis.tools.workspace_read import WorkspaceReadTool


@pytest.fixture(autouse=True)
def _isolated_environment(tmp_path: Path, monkeypatch):
    home = tmp_path / "jarvis_home"
    home.mkdir()
    config_dir = home
    config_file = config_dir / "config.toml"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(config_file))
    reset_workspace_audit_sinks()
    clear_denied_access_log()
    yield config_file
    clear_denied_access_log()
    reset_workspace_audit_sinks()


@pytest.fixture
def project_root(tmp_path: Path):
    root = tmp_path / "isolated_project"
    root.mkdir()
    (root / "note.txt").write_bytes(b"ISOLATED-PROJECT-NOTE\n")
    return root


def _write_config(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


class TestWorkspaceAuthorizationManagement:
    def test_missing_config_lists_nothing_and_creates_no_file(self, tmp_path):
        config = tmp_path / "absent" / "config.toml"
        assert list_authorizations(config) == []
        assert not config.exists()
        assert workspace_tools_enabled(config) is False
        assert resolve_config_path() == Path(
            os.environ["OPENJARVIS_CONFIG"]
        ).resolve()

    def test_authorize_list_and_remove_round_trip(self, project_root, tmp_path):
        config = tmp_path / "home" / "config.toml"
        change = authorize_workspace(project_root, config_path=config)
        assert change.ok is True
        assert change.action == "authorized"
        assert change.changed is True
        assert change.workspace is not None
        assert change.workspace.active is True
        assert change.workspace.status == "active"
        assert change.workspace.path == str(project_root.resolve())
        workspace_id = change.workspace.workspace_id
        assert workspace_id.startswith("ws-")

        import tomlkit

        doc = tomlkit.parse(config.read_text(encoding="utf-8"))
        assert doc["security"]["allowed_dirs"] == [str(project_root.resolve())]
        assert workspace_tools_enabled(config) is False

        listed = list_authorizations(config)
        assert len(listed) == 1
        assert listed[0].workspace_id == workspace_id
        assert listed[0].active is True

        again = authorize_workspace(project_root, config_path=config)
        assert again.ok is True
        assert again.action == "already_authorized"
        assert again.changed is False

        removed = remove_workspace(workspace_id, config_path=config)
        assert removed.ok is True
        assert removed.action == "removed"
        assert removed.changed is True
        assert list_authorizations(config) == []

        missing = remove_workspace(workspace_id, config_path=config)
        assert missing.ok is False
        assert missing.action == "not_found"

    def test_remove_by_root_id_and_absolute_path_only_removes_target(
        self, tmp_path
    ):
        first = tmp_path / "first"
        second = tmp_path / "second"
        first.mkdir()
        second.mkdir()
        config = tmp_path / "config.toml"
        assert authorize_workspace(first, config_path=config).ok
        second_change = authorize_workspace(second, config_path=config)
        assert second_change.ok
        assert len(list_authorizations(config)) == 2

        by_root_id = remove_workspace(
            second_change.workspace.root_id, config_path=config
        )
        assert by_root_id.ok is True
        remaining = list_authorizations(config)
        assert [item.path for item in remaining] == [str(first.resolve())]

        by_path = remove_workspace(str(first.resolve()), config_path=config)
        assert by_path.ok is True
        assert list_authorizations(config) == []

    def test_enable_tools_is_additive_and_preserves_other_settings(
        self, project_root, tmp_path
    ):
        config = tmp_path / "config.toml"
        _write_config(
            config,
            '[engine]\ndefault = "ollama"\n\n'
            '[security]\naudit_log_path = "audit.db"\n'
            "enforce_tool_confirmation = false\n\n"
            '[tools]\nenabled = ["calculator", "web_search"]\n\n'
            '[agent]\ntools = "think"\n',
        )
        change = authorize_workspace(
            project_root, config_path=config, enable_tools=True
        )
        assert change.ok is True
        assert set(change.tools_added) == set(WORKSPACE_TOOL_NAMES)
        assert change.tools_enabled is True
        assert workspace_tools_enabled(config) is True

        import tomlkit

        doc = tomlkit.parse(config.read_text(encoding="utf-8"))
        enabled = list(doc["tools"]["enabled"])
        assert enabled[:2] == ["calculator", "web_search"]
        for name in WORKSPACE_TOOL_NAMES:
            assert enabled.count(name) == 1
        assert doc["agent"]["tools"] == "think"
        assert doc["engine"]["default"] == "ollama"
        assert doc["security"]["audit_log_path"] == "audit.db"
        assert doc["security"]["enforce_tool_confirmation"] is False
        assert doc["security"]["allowed_dirs"] == [str(project_root.resolve())]

        # A second call adds nothing and reports unchanged.
        repeat = authorize_workspace(
            project_root, config_path=config, enable_tools=True
        )
        assert repeat.action == "already_authorized"
        assert repeat.tools_added == []
        assert repeat.changed is False

    def test_rejected_authorizations_never_touch_config(
        self, tmp_path, project_root
    ):
        config = tmp_path / "config.toml"
        original = '[security]\nallowed_dirs = []\n'
        _write_config(config, original)

        sibling = tmp_path / "sibling"
        sibling.mkdir()
        missing = tmp_path / "missing"
        not_a_dir = tmp_path / "file.txt"
        not_a_dir.write_bytes(b"not a directory\n")

        cases = [
            ("relative/workspace", "absolute"),
            ("", "empty"),
            (str(missing), "does not exist"),
            (str(not_a_dir), "must be a directory"),
            (str(sibling / ".." / "sibling"), ".."),
            (str(project_root) + "\x00evil", "NUL"),
            (str(Path.home()), "home directory"),
            (str(Path(tmp_path.anchor)), "filesystem root"),
        ]
        for raw, expected_fragment in cases:
            result = authorize_workspace(raw, config_path=config)
            assert result.ok is False, raw
            assert result.action == "rejected"
            assert expected_fragment.lower() in result.message.lower(), (
                raw,
                result.message,
            )
            assert config.read_text(encoding="utf-8") == original

    def test_symlink_or_junction_root_rejected_when_supported(
        self, tmp_path, project_root
    ):
        config = tmp_path / "config.toml"
        link = tmp_path / "root_link"
        if sys.platform == "win32":
            try:
                proc = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(project_root)],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
            except (OSError, subprocess.SubprocessError):
                proc = None
            if proc is None or proc.returncode != 0 or not link.exists():
                pytest.skip("host does not permit creating junctions or symlinks")
        else:
            try:
                os.symlink(project_root, link, target_is_directory=True)
            except (OSError, NotImplementedError):
                pytest.skip("host does not permit creating symbolic links")
        try:
            result = authorize_workspace(link, config_path=config)
            assert result.ok is False
            assert result.action == "rejected"
            assert not config.exists()
        finally:
            try:
                if link.is_dir() and not link.is_symlink():
                    os.rmdir(link)
                else:
                    os.unlink(link)
            except OSError:
                pass

    def test_corrupt_config_is_rejected_without_overwrite(self, project_root, tmp_path):
        config = tmp_path / "config.toml"
        broken = "[security\nallowed_dirs = [\n"
        _write_config(config, broken)
        with pytest.raises(WorkspaceAuthorizationError):
            authorize_workspace(project_root, config_path=config)
        assert config.read_text(encoding="utf-8") == broken
        with pytest.raises(WorkspaceAuthorizationError):
            list_authorizations(config)

    def test_remove_does_not_create_missing_config(self, tmp_path):
        config = tmp_path / "missing-config.toml"
        result = remove_workspace("ws-deadbeef", config_path=config)
        assert result.ok is False
        assert result.action == "not_found"
        assert not config.exists()

    def test_ambient_authorization_reaches_tools_and_audit(
        self, project_root, tmp_path
    ):
        from openjarvis.core.config import load_config

        config = tmp_path / "ambient" / "config.toml"
        db_path = tmp_path / "ambient" / "audit.db"
        change = authorize_workspace(project_root, config_path=config)
        assert change.ok is True
        # Add the audit path setting without disturbing allowed_dirs.
        import tomlkit

        doc = tomlkit.parse(config.read_text(encoding="utf-8"))
        doc["security"]["audit_log_path"] = str(db_path)
        config.write_text(tomlkit.dumps(doc), encoding="utf-8")

        os.environ["OPENJARVIS_CONFIG"] = str(config)
        reset_workspace_audit_sinks()

        cfg = load_config(config)
        assert str(project_root.resolve()) in [
            str(Path(item).resolve()) for item in cfg.security.allowed_dirs
        ]

        listed = WorkspaceListTool().execute()
        read = WorkspaceReadTool().execute(path="note.txt")
        assert listed.success is True
        assert read.success is True
        assert read.content == "ISOLATED-PROJECT-NOTE\n"
        assert read.metadata["audit_status"] == AUDIT_RECORDED
        reset_workspace_audit_sinks()

        logger = AuditLogger(db_path=db_path)
        try:
            valid, broken = logger.verify_workspace_chain()
            rows = logger.query_workspace(event=EVENT_READ_COMPLETED, limit=10)
        finally:
            logger.close()
        assert valid is True and broken is None
        assert len(rows) == 1
        assert rows[0].workspace_id == change.workspace.workspace_id
        assert rows[0].requested == "note.txt"


class TestWorkspaceDiagnostics:
    def test_no_configuration_reports_blocked_authorization_and_unverified_audit(
        self, _isolated_environment
    ):
        config = _isolated_environment
        report = collect_workspace_diagnostics(config_path=config)
        assert report["authorization"]["status"] == BLOCKED
        assert report["authorization"]["workspace_count"] == 0
        assert report["authorization"]["active_workspace_count"] == 0
        assert report["authorization"]["tools_enabled_in_config"] is False

        assert report["tools"]["registered_count"] == len(WORKSPACE_TOOL_NAMES)
        assert report["tools"]["status"] == HEALTHY
        assert report["tools"]["enabled_in_config"] is False

        assert report["audit"]["status"] == UNVERIFIED
        assert report["audit"]["chain_valid"] is None
        assert report["audit"]["event_count"] == 0
        assert report["audit"]["last_successful"] is None
        assert report["audit"]["last_denied"] is None

        assert report["verification"]["status"] == HEALTHY
        assert report["verification"]["workspace_read_verifier"]
        assert report["verification"]["workspace_verifiers"] == {
            "workspace_list": "workspace_list.state_read_back",
            "workspace_search": "workspace_search.matches_read_back",
            "workspace_read": "workspace_read.read_back",
            "workspace_analyze": "workspace_analyze.state_read_back",
        }
        assert report["verification"]["unverified_tools"] == []
        assert report["platform_security_tests"]["status"] == UNVERIFIED
        assert "do not execute tests" in report["platform_security_tests"]["note"]
        assert report["overall_status"] == BLOCKED

    def test_healthy_runtime_reports_chain_and_last_operations(
        self, project_root, tmp_path, _isolated_environment
    ):
        config = _isolated_environment
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        try:
            allowed = WorkspaceReadTool(
                allowed_dirs=[str(project_root)], audit_logger=logger
            ).execute(path="note.txt")
            denied = WorkspaceReadTool(
                allowed_dirs=[str(project_root)], audit_logger=logger
            ).execute(path="../outside/secret.txt")
        finally:
            logger.close()
        assert allowed.success is True
        assert denied.success is False

        import tomlkit

        doc = tomlkit.parse(
            "[security]\n"
            f"allowed_dirs = [{json.dumps(str(project_root.resolve()))}]\n"
            f"audit_log_path = {json.dumps(str(db_path))}\n"
            "[tools]\n"
            f"enabled = {json.dumps(list(WORKSPACE_TOOL_NAMES))}\n"
        )
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(tomlkit.dumps(doc), encoding="utf-8")

        assert configured_audit_path(config_path=config) == str(db_path)
        report = collect_workspace_diagnostics(config_path=config, db_path=str(db_path))

        assert report["authorization"]["status"] == HEALTHY
        assert report["authorization"]["active_workspace_count"] == 1
        assert report["authorization"]["tools_enabled_in_config"] is True
        assert report["tools"]["status"] == HEALTHY
        assert report["tools"]["enabled_in_config"] is True
        assert report["audit"]["status"] == HEALTHY
        assert report["audit"]["chain_valid"] is True
        assert report["audit"]["event_count"] > 0
        assert report["audit"]["last_successful"]["tool"] == "workspace_read"
        assert report["audit"]["last_successful"]["requested"] == "note.txt"
        assert report["audit"]["last_denied"]["refusal_category"] == "traversal"
        assert report["audit"]["last_denied"]["requested"] == (
            "<traversal>/secret.txt"
        )
        assert report["audit"]["inspection_status"] == "ok"
        assert report["platform_security_tests"]["status"] == UNVERIFIED
        assert report["overall_status"] == HEALTHY

    def test_missing_authorized_root_degrades_authorization(
        self, project_root, tmp_path, _isolated_environment
    ):
        config = _isolated_environment
        missing = tmp_path / "deleted_workspace"
        import tomlkit

        doc = tomlkit.parse(
            "[security]\n"
            f"allowed_dirs = [{json.dumps(str(project_root.resolve()))}, "
            f"{json.dumps(str(missing))}]\n"
        )
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(tomlkit.dumps(doc), encoding="utf-8")

        report = collect_workspace_diagnostics(
            config_path=config, db_path=str(tmp_path / "absent.db")
        )
        auth = report["authorization"]
        assert auth["status"] == DEGRADED
        assert auth["workspace_count"] == 2
        assert auth["active_workspace_count"] == 1
        statuses = {item["status"] for item in auth["workspaces"]}
        assert statuses == {"active", "missing"}
        assert report["audit"]["status"] == UNVERIFIED
        assert report["overall_status"] == DEGRADED

    def test_tampered_audit_chain_degrades_audit_and_overall(
        self, project_root, tmp_path, _isolated_environment
    ):
        config = _isolated_environment
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(
            "[security]\n"
            f"allowed_dirs = [{json.dumps(str(project_root.resolve()))}]\n",
            encoding="utf-8",
        )
        db_path = tmp_path / "audit.db"
        logger = AuditLogger(db_path=db_path)
        try:
            WorkspaceReadTool(
                allowed_dirs=[str(project_root)], audit_logger=logger
            ).execute(path="note.txt")
        finally:
            logger.close()
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                "UPDATE workspace_audit_events SET requested = 'tampered' WHERE id = 1"
            )
            conn.commit()
        finally:
            conn.close()

        report = collect_workspace_diagnostics(
            config_path=config, db_path=str(db_path)
        )
        assert report["audit"]["status"] == DEGRADED
        assert report["audit"]["chain_valid"] is False
        assert report["audit"]["chain_broken_at"] == 1
        assert report["overall_status"] == DEGRADED

    def test_corrupt_audit_database_is_unavailable_not_healthy(
        self, tmp_path, _isolated_environment
    ):
        config = _isolated_environment
        bogus = tmp_path / "not-a-database.db"
        bogus.write_bytes(b"this is definitely not sqlite")
        report = collect_workspace_diagnostics(config_path=config, db_path=str(bogus))
        assert report["audit"]["status"] == UNAVAILABLE
        assert report["audit"]["error"]
        assert report["overall_status"] == UNAVAILABLE

    def test_corrupt_config_marks_authorization_unavailable(
        self, tmp_path, _isolated_environment
    ):
        config = _isolated_environment
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text("[security\nbroken = [\n", encoding="utf-8")
        report = collect_workspace_diagnostics(
            config_path=config, db_path=str(tmp_path / "audit.db")
        )
        assert report["authorization"]["status"] == UNAVAILABLE
        assert report["authorization"]["error"]
        assert report["overall_status"] == UNAVAILABLE

    def test_configured_audit_path_defaults_to_home_audit_db(
        self, _isolated_environment
    ):
        config = _isolated_environment
        home = Path(os.environ["OPENJARVIS_HOME"])
        assert configured_audit_path(config_path=config) == str(home / "audit.db")
