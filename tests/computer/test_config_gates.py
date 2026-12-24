"""Safe configuration behaviour for the desktop/browser access gates.

All tests run against isolated temporary config files/homes. Nothing here
touches the real user configuration, starts a browser/desktop backend or
enables any tool by default.
"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig, load_config
from openjarvis.observability.computer_experience import collect_computer_status


def _invoke(args: list[str]):
    return CliRunner().invoke(cli, args)


def _isolated_home(tmp_path: Path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    monkeypatch.delenv("OPENJARVIS_CONFIG", raising=False)
    load_config.cache_clear()
    return home


def test_defaults_are_disabled_and_status_is_read_only(tmp_path, monkeypatch):
    home = _isolated_home(tmp_path, monkeypatch)
    config = load_config(create_dir=False)
    status = collect_computer_status(config)

    assert status["readonly"] is True
    assert status["desktop"]["gate"]["allowed"] is False
    assert status["browser"]["gate"]["allowed"] is False
    assert config.tools.desktop.enabled is False
    assert config.tools.browser.enabled is False
    # Read-only inspection must not create the home or a config file.
    assert not (home / "config.toml").exists()
    assert not home.exists() or list(home.iterdir()) == []


def test_config_set_desktop_gate_warns_and_writes_only_isolated_file(
    tmp_path, monkeypatch
):
    home = _isolated_home(tmp_path, monkeypatch)
    config_file = home / "config.toml"

    result = _invoke(["config", "set", "tools.desktop.enabled", "true"])

    assert result.exit_code == 0, result.output
    content = config_file.read_text(encoding="utf-8")
    assert "enabled = true" in content
    assert "real desktop automation" in result.output
    assert "Written to:" in result.output

    load_config.cache_clear()
    config = load_config(create_dir=False)
    assert config.tools.desktop.enabled is True
    assert config.tools.browser.enabled is False
    status = collect_computer_status(config)
    assert status["desktop"]["gate"]["allowed"] is True
    assert status["browser"]["gate"]["allowed"] is False
    # Enabling the gate never disables confirmation enforcement.
    assert status["confirmation"]["enforced"] is True


def test_config_set_browser_gate_warns_without_touching_desktop(tmp_path, monkeypatch):
    home = _isolated_home(tmp_path, monkeypatch)
    config_file = home / "config.toml"
    config_file.write_text(
        "[tools.desktop]\nenabled = false\n\n[intelligence]\nmax_tokens = 512\n",
        encoding="utf-8",
    )

    result = _invoke(["config", "set", "tools.browser.enabled", "true"])

    assert result.exit_code == 0, result.output
    assert "real browser automation" in result.output
    assert "tools.desktop" in config_file.read_text(encoding="utf-8")
    assert "max_tokens = 512" in config_file.read_text(encoding="utf-8")
    load_config.cache_clear()
    config = load_config(create_dir=False)
    assert config.tools.browser.enabled is True
    assert config.tools.desktop.enabled is False


def test_config_set_disabling_gate_has_no_enable_warning(tmp_path, monkeypatch):
    home = _isolated_home(tmp_path, monkeypatch)
    config_file = home / "config.toml"
    config_file.write_text("[tools.desktop]\nenabled = true\n", encoding="utf-8")

    result = _invoke(["config", "set", "tools.desktop.enabled", "false"])

    assert result.exit_code == 0, result.output
    assert "Warning" not in result.output
    load_config.cache_clear()
    assert load_config(create_dir=False).tools.desktop.enabled is False


def test_invalid_gate_value_is_rejected_without_modifying_config(tmp_path, monkeypatch):
    home = _isolated_home(tmp_path, monkeypatch)
    config_file = home / "config.toml"
    original = "[tools.desktop]\nenabled = false\n"
    config_file.write_text(original, encoding="utf-8")

    result = _invoke(["config", "set", "tools.desktop.enabled", "maybe"])

    assert result.exit_code != 0
    assert config_file.read_text(encoding="utf-8") == original


def test_status_cli_reports_disabled_gates_on_isolated_missing_config(
    tmp_path, monkeypatch
):
    home = _isolated_home(tmp_path, monkeypatch)
    result = _invoke(["computer", "status", "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["readonly"] is True
    assert payload["configuration"]["present"] is False
    assert payload["desktop"]["gate"]["allowed"] is False
    assert payload["browser"]["gate"]["allowed"] is False
    assert not (home / "config.toml").exists()


def test_gate_helpers_require_exact_boolean_true():
    from openjarvis.tools.browser_safety import browser_tools_enabled
    from openjarvis.tools.desktop_safety import desktop_tools_enabled

    for surface, helper in (
        ("desktop", desktop_tools_enabled),
        ("browser", browser_tools_enabled),
    ):
        cfg = JarvisConfig()
        assert helper(cfg) is False
        section = getattr(cfg.tools, surface)
        for value in ("true", "1", 1, [True]):
            section.enabled = value  # type: ignore[assignment]
            assert helper(cfg) is False, (surface, value)
        section.enabled = True
        assert helper(cfg) is True
