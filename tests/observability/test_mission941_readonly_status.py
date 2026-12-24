"""Mission 9.4.1 — ``jarvis computer status`` must be genuinely read-only.

Every test uses a temporary OPENJARVIS_HOME and never touches the real user's
configuration.  Desktop/browser capability probes are stubbed so the tests do
not depend on the host's installed extras.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from click.testing import CliRunner

from openjarvis.cli import cli


def _snapshot(directory: Path) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    if not directory.exists():
        return out
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            out[str(path.relative_to(directory))] = (
                path.stat().st_size,
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
    return out


def _stub_probes(monkeypatch) -> None:
    from openjarvis.tools import browser as browser_mod
    from openjarvis.tools import desktop as desktop_mod

    class _Backend:
        def capability(self):
            return {
                "backend": "fixture-backend",
                "available": True,
                "ocr_available": True,
                "simulated": False,
                "platform": "win32",
                "reason": "",
            }

    monkeypatch.setattr(desktop_mod, "get_desktop_backend", lambda: _Backend())
    monkeypatch.setattr(
        browser_mod,
        "browser_capability",
        lambda: {
            "backend": "playwright",
            "available": False,
            "initialized": False,
            "simulated": False,
            "reason": "playwright is not installed",
        },
    )


def test_status_with_nonexistent_home_creates_no_directory_or_files(
    tmp_path, monkeypatch
):
    from openjarvis.core import config as config_mod

    home = tmp_path / "missing-home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    _stub_probes(monkeypatch)

    ensure_calls: list[bool] = []
    original_ensure = config_mod._ensure_config_dir

    def _spy():
        ensure_calls.append(True)
        return original_ensure()

    monkeypatch.setattr(config_mod, "_ensure_config_dir", _spy)
    assert not home.exists()

    result = CliRunner().invoke(cli, ["computer", "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["readonly"] is True
    assert payload["configuration"]["present"] is False
    assert payload["configuration"]["status"] == "missing"
    assert "nothing was created" in payload["configuration"]["detail"]
    assert ensure_calls == [], "status must not try to create the home directory"
    assert not home.exists(), "computer status must not create OPENJARVIS_HOME"

    human = CliRunner().invoke(cli, ["computer", "status"])
    assert human.exit_code == 0, human.output
    assert "Configuration: missing at" in human.output
    assert "nothing was created" in human.output
    assert not home.exists()


def test_status_does_not_suppress_normal_load_config_directory_setup(
    tmp_path, monkeypatch
):
    """A read-only status call must not poison load_config's cache."""
    from openjarvis.core import config as config_mod

    home = tmp_path / "later-home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    _stub_probes(monkeypatch)
    config_mod.load_config.cache_clear()

    result = CliRunner().invoke(cli, ["computer", "status", "--json"])
    assert result.exit_code == 0, result.output
    assert not home.exists()

    # Normal callers still get the directory-ensuring behavior.
    config_mod.load_config()
    assert home.is_dir()
    config_mod.load_config.cache_clear()


def test_status_with_missing_config_file_does_not_create_it(tmp_path, monkeypatch):
    home = tmp_path / "existing-home"
    home.mkdir()
    marker = home / "keep.txt"
    marker.write_text("pre-existing", encoding="utf-8")
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    _stub_probes(monkeypatch)

    before = _snapshot(home)
    result = CliRunner().invoke(cli, ["computer", "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["configuration"]["present"] is False
    assert payload["configuration"]["path"].endswith("config.toml")
    assert not (home / "config.toml").exists()
    assert _snapshot(home) == before
    assert marker.read_text(encoding="utf-8") == "pre-existing"


def test_status_with_missing_explicit_config_env_creates_nothing(tmp_path, monkeypatch):
    home = tmp_path / "home-env"
    custom = tmp_path / "custom-dir" / "config.toml"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(custom))
    _stub_probes(monkeypatch)

    result = CliRunner().invoke(cli, ["computer", "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["configuration"]["present"] is False
    assert payload["configuration"]["path"].endswith("config.toml")
    assert not home.exists()
    assert not custom.parent.exists()


def test_status_reads_existing_valid_configuration_without_creating_files(
    tmp_path, monkeypatch
):
    home = tmp_path / "configured-home"
    home.mkdir()
    config_file = home / "config.toml"
    config_file.write_text(
        """
[tools.desktop]
enabled = true
max_width = 800
max_height = 600
timeout_seconds = 7.5
allow_ocr = false

[tools.browser]
enabled = true
headless = false
timeout_ms = 12345
viewport_width = 1024
viewport_height = 768

[security]
enforce_tool_confirmation = false
""".lstrip(),
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    _stub_probes(monkeypatch)

    before = _snapshot(home)
    result = CliRunner().invoke(cli, ["computer", "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)

    assert payload["configuration"]["present"] is True
    assert payload["configuration"]["status"] == "loaded"
    assert payload["configuration"]["path"].endswith("config.toml")

    desktop = payload["desktop"]["config"]
    assert desktop["enabled"] is True
    assert desktop["max_width"] == 800
    assert desktop["max_height"] == 600
    assert desktop["timeout_seconds"] == 7.5
    assert desktop["allow_ocr"] is False
    assert payload["desktop"]["gate"]["allowed"] is True

    browser = payload["browser"]["config"]
    assert browser["enabled"] is True
    assert browser["headless"] is False
    assert browser["timeout_ms"] == 12345
    assert browser["viewport_width"] == 1024
    assert browser["viewport_height"] == 768
    assert payload["browser"]["gate"]["allowed"] is True

    assert payload["confirmation"]["enforced"] is False

    human = CliRunner().invoke(cli, ["computer", "status"])
    assert human.exit_code == 0, human.output
    assert "Configuration: loaded from" in human.output

    assert _snapshot(home) == before, "status must not modify the config file or home"


def test_status_with_malformed_config_fails_safely_and_creates_nothing(
    tmp_path, monkeypatch
):
    home = tmp_path / "malformed-home"
    home.mkdir()
    config_file = home / "config.toml"
    config_file.write_text("this is [[[ not valid toml\n", encoding="utf-8")
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    _stub_probes(monkeypatch)

    before = _snapshot(home)
    result = CliRunner().invoke(cli, ["computer", "status"])
    assert result.exit_code != 0
    assert "Could not load configuration" in result.output
    assert "Traceback" not in result.output
    assert _snapshot(home) == before
    assert config_file.read_text(encoding="utf-8") == "this is [[[ not valid toml\n"


def test_status_does_not_construct_tools_or_trigger_config_side_effects(
    tmp_path, monkeypatch
):
    """Reading specs must not run tool constructors (which may load config)."""
    from openjarvis.core.registry import ToolRegistry
    from openjarvis.tools._stubs import ToolSpec

    home = tmp_path / "tool-side-effect-home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    _stub_probes(monkeypatch)

    constructed: list[bool] = []

    class _SideEffectTool:
        def __init__(self):
            constructed.append(True)
            from openjarvis.core.config import load_config

            load_config()

        @property
        def spec(self):
            return ToolSpec(
                name="p941_side_effect",
                description="fixture",
                category="desktop",
                requires_confirmation=True,
            )

    ToolRegistry.register("p941_side_effect")(_SideEffectTool)
    result = CliRunner().invoke(cli, ["computer", "status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    rows = [r for r in payload["tools"] if r.get("name") == "p941_side_effect"]
    assert len(rows) == 1
    assert rows[0]["requires_confirmation"] is True
    assert constructed == []
    assert not home.exists()


def test_status_with_unreadable_config_directory_is_clean_error(tmp_path, monkeypatch):
    """A path that exists as a directory instead of a file must not crash."""
    home = tmp_path / "odd-home"
    (home / "config.toml").mkdir(parents=True)
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    _stub_probes(monkeypatch)

    before = _snapshot(home)
    result = CliRunner().invoke(cli, ["computer", "status", "--json"])
    # Reading the path fails without a traceback, and nothing is created.
    assert result.exit_code != 0
    assert "Could not load configuration" in result.output
    assert "Traceback" not in result.output
    assert _snapshot(home) == before
