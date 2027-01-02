"""Tests for ``jarvis hud`` and the wake-word HUD launcher."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.cli import hud_cmd


def test_hud_command_is_registered() -> None:
    result = CliRunner().invoke(cli, ["hud", "--help"])

    assert result.exit_code == 0, result.output
    assert "--no-open" in result.output


def test_hud_url_uses_configured_server_and_loopback_for_wildcard(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "openjarvis.core.config.load_config",
        lambda: SimpleNamespace(server=SimpleNamespace(host="0.0.0.0", port=8123)),
    )

    assert hud_cmd.hud_url() == "http://127.0.0.1:8123/hud"
    assert hud_cmd.hud_url(wake=True) == "http://127.0.0.1:8123/hud?wake=1"
    assert hud_cmd.hud_url(view="full") == "http://127.0.0.1:8123/hud/full"
    assert (
        hud_cmd.hud_url(wake=True, view="full")
        == "http://127.0.0.1:8123/hud/full?wake=1"
    )


def test_hud_no_open_prints_url(monkeypatch) -> None:
    monkeypatch.setattr(
        hud_cmd,
        "hud_url",
        lambda wake=False, view=None: "http://127.0.0.1:8000/hud",
    )

    result = CliRunner().invoke(cli, ["hud", "--no-open"])

    assert result.exit_code == 0, result.output
    assert "http://127.0.0.1:8000/hud" in result.output


def test_hud_help_lists_full_flag() -> None:
    result = CliRunner().invoke(cli, ["hud", "--help"])

    assert result.exit_code == 0, result.output
    assert "--full" in result.output


def test_hud_full_no_open_switches_mode_and_prints_full_url(monkeypatch) -> None:
    notified = []
    monkeypatch.setattr(
        hud_cmd, "notify_hud_mode", lambda mode, **kw: notified.append(mode) or True
    )
    monkeypatch.setattr(
        hud_cmd,
        "hud_url",
        lambda wake=False, view=None: (
            f"http://127.0.0.1:8000/hud/{view}" if view else "http://127.0.0.1:8000/hud"
        ),
    )

    result = CliRunner().invoke(cli, ["hud", "--full", "--no-open"])

    assert result.exit_code == 0, result.output
    assert "http://127.0.0.1:8000/hud/full" in result.output
    assert notified == ["full"]


def test_notify_hud_mode_posts_mode_to_server(monkeypatch) -> None:
    captured = {}

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout=0):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(hud_cmd, "_server_base", lambda: "http://127.0.0.1:8123")
    monkeypatch.setattr(hud_cmd.urllib.request, "urlopen", fake_urlopen)

    assert hud_cmd.notify_hud_mode("full") is True
    request = captured["request"]
    assert request.full_url == "http://127.0.0.1:8123/v1/hud/mode"
    assert request.get_method() == "POST"
    assert request.data == b'{"mode": "full"}'


def test_notify_hud_mode_returns_false_when_server_unreachable(monkeypatch) -> None:
    def broken_urlopen(request, timeout=0):
        raise OSError("connection refused")

    monkeypatch.setattr(hud_cmd, "_server_base", lambda: "http://127.0.0.1:8123")
    monkeypatch.setattr(hud_cmd.urllib.request, "urlopen", broken_urlopen)

    assert hud_cmd.notify_hud_mode("full") is False


def test_hackless_url_uses_configured_server(monkeypatch) -> None:
    monkeypatch.setattr(
        "openjarvis.core.config.load_config",
        lambda: SimpleNamespace(server=SimpleNamespace(host="0.0.0.0", port=8123)),
    )
    assert hud_cmd.hackless_url() == "http://127.0.0.1:8123/hackless"


def test_app_browser_command_uses_dedicated_profile(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(
        hud_cmd.shutil,
        "which",
        lambda name: "msedge.exe" if name == "msedge" else None,
    )

    command = hud_cmd._app_browser_command("http://127.0.0.1:8000/hud")

    assert command is not None
    assert command[0] == "msedge.exe"
    assert "--app=http://127.0.0.1:8000/hud" in command
    assert any(
        arg.startswith("--user-data-dir=") and "hud-browser" in arg
        for arg in command
    )


def test_app_browser_command_finds_program_files_edge(tmp_path, monkeypatch) -> None:
    program_files = tmp_path / "pf"
    edge_dir = program_files / "Microsoft" / "Edge" / "Application"
    edge_dir.mkdir(parents=True)
    edge_exe = edge_dir / "msedge.exe"
    edge_exe.write_bytes(b"stub")
    monkeypatch.setenv("ProgramFiles(x86)", str(program_files))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf2"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(hud_cmd.shutil, "which", lambda name: None)

    command = hud_cmd._app_browser_command("http://127.0.0.1:8000/hud")

    assert command is not None
    assert command[0] == str(edge_exe)
    assert "--app=http://127.0.0.1:8000/hud" in command


def test_launch_hud_prefers_app_window_browser(monkeypatch) -> None:
    launched = []
    monkeypatch.setattr(
        hud_cmd,
        "_app_browser_command",
        lambda url: ["msedge.exe", f"--app={url}", "--new-window"],
    )
    monkeypatch.setattr(
        hud_cmd.subprocess,
        "Popen",
        lambda command, **kwargs: launched.append(command),
    )
    opened = []
    monkeypatch.setattr(hud_cmd.webbrowser, "open", lambda url: opened.append(url))

    url = hud_cmd.launch_hud("http://127.0.0.1:8000/hud")

    assert url == "http://127.0.0.1:8000/hud"
    assert launched == [
        ["msedge.exe", "--app=http://127.0.0.1:8000/hud", "--new-window"]
    ]
    assert opened == []


def test_launch_hud_falls_back_to_default_browser(monkeypatch) -> None:
    monkeypatch.setattr(hud_cmd, "_app_browser_command", lambda url: None)
    opened = []
    monkeypatch.setattr(hud_cmd.webbrowser, "open", lambda url: opened.append(url))

    hud_cmd.launch_hud("http://127.0.0.1:8000/hud")

    assert opened == ["http://127.0.0.1:8000/hud"]


def test_open_hud_on_wake_launches_once_per_session(monkeypatch) -> None:
    import threading

    monkeypatch.setenv("OPENJARVIS_HUD_ON_WAKE", "1")
    hud_cmd._reset_wake_launch_guard()
    calls = []
    done = threading.Event()

    def fake_launch(url=None, *, wake=False):
        calls.append((url, wake))
        done.set()
        return "http://127.0.0.1:8000/hud?wake=1"

    monkeypatch.setattr(hud_cmd, "launch_hud", fake_launch)

    try:
        hud_cmd.open_hud_on_wake()
        assert done.wait(timeout=3)
        hud_cmd.open_hud_on_wake()
        if hud_cmd._wake_thread is not None:
            hud_cmd._wake_thread.join(timeout=3)
    finally:
        hud_cmd._reset_wake_launch_guard()

    assert calls == [(None, True)]


def test_open_hud_on_wake_respects_opt_out(monkeypatch) -> None:
    monkeypatch.setenv("OPENJARVIS_HUD_ON_WAKE", "0")
    hud_cmd._reset_wake_launch_guard()
    calls = []
    monkeypatch.setattr(
        hud_cmd, "launch_hud", lambda *a, **kw: calls.append((a, kw))
    )

    hud_cmd.open_hud_on_wake()

    assert calls == []
    assert hud_cmd._wake_thread is None
