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


def test_hud_no_open_prints_url(monkeypatch) -> None:
    monkeypatch.setattr(hud_cmd, "hud_url", lambda wake=False: "http://127.0.0.1:8000/hud")

    result = CliRunner().invoke(cli, ["hud", "--no-open"])

    assert result.exit_code == 0, result.output
    assert "http://127.0.0.1:8000/hud" in result.output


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
