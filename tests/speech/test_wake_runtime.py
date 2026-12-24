"""Unit tests for always-ready runtime status, control, keep-awake, startup."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.speech import _wake_keep_awake as keep_mod
from openjarvis.speech._wake_runtime import (
    WakeSessionRuntime,
    clear_control_request,
    get_live_session,
    live_session_from_state,
    read_session_state,
    write_control_request,
)
from openjarvis.speech._wake_startup import (
    install_startup,
    launcher_contents,
    launcher_path,
    uninstall_startup,
)


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_runtime_publishes_privacy_safe_state_and_stops(tmp_path) -> None:
    clock = Clock()
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        clock=clock,
        start_heartbeat=False,
        session_id="sess-1",
        pid=4242,
    )
    runtime.start()
    runtime.apply_event("ready", "listening")
    runtime.update(
        device="device 1 (Laptop mic)",
        model="qwen3.5:4b",
        keep_awake=True,
        keep_awake_note="system sleep prevented (display may turn off)",
        transcript="this must never be written",
        token="secret-token",
    )

    stored = read_session_state(tmp_path)
    assert stored is not None
    assert stored["session_id"] == "sess-1"
    assert stored["state"] == "listening"
    assert stored["microphone"] == "open"
    assert stored["microphone_owner"] == "wake-listener"
    assert stored["device"] == "device 1 (Laptop mic)"
    assert "transcript" not in stored
    assert "token" not in stored
    assert "this must never" not in (tmp_path / "wake-session.json").read_text(
        encoding="utf-8"
    )

    live = live_session_from_state(
        stored,
        now=clock(),
        pid_alive=lambda pid: pid == 4242,
    )
    assert live is not None
    assert live["model"] == "qwen3.5:4b"

    runtime.finish(reason="user stop")
    finished = read_session_state(tmp_path)
    assert finished["state"] == "stopped"
    assert finished["microphone"] == "closed"
    assert finished["end_reason"] == "user stop"
    assert get_live_session(tmp_path) is None


def test_event_mapping_tracks_microphone_ownership(tmp_path) -> None:
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        start_heartbeat=False,
        session_id="sess-1",
        pid=4242,
    )
    runtime.start()
    runtime.apply_event("ready", "listening")
    assert runtime.snapshot()["microphone"] == "open"
    assert runtime.snapshot()["microphone_owner"] == "wake-listener"

    runtime.apply_event("wake", "score 0.9")
    runtime.apply_event("mic_closed", "wake")
    assert runtime.snapshot()["microphone"] == "closed"

    runtime.apply_event("listening", "microphone open; speak whenever ready")
    assert runtime.snapshot()["microphone_owner"] == "wake-command"
    runtime.apply_event("audio", "audio captured")
    assert runtime.snapshot()["microphone"] == "closed"

    runtime.apply_event("paused", "microphone closed")
    assert runtime.snapshot()["paused"] is True
    assert runtime.snapshot()["microphone"] == "closed"
    runtime.apply_event("resumed", "listening")
    assert runtime.snapshot()["paused"] is False


def test_second_live_session_is_refused_and_cannot_clobber_owner(
    tmp_path, monkeypatch
) -> None:
    """Mission 3: two live wake-assist sessions overwrote one status file."""
    from openjarvis.speech import _wake_runtime as runtime_mod

    alive = {1111, 2222}
    monkeypatch.setattr(runtime_mod, "_pid_alive", lambda pid: pid in alive)
    clock = Clock()
    owner = WakeSessionRuntime(
        directory=tmp_path,
        clock=clock,
        start_heartbeat=False,
        session_id="owner",
        pid=1111,
    )
    owner.start()
    owner.apply_event("wake", "score 0.9")
    assert read_session_state(tmp_path)["wakes"] == 1

    second = WakeSessionRuntime(
        directory=tmp_path,
        clock=clock,
        start_heartbeat=False,
        session_id="second",
        pid=2222,
    )
    with pytest.raises(runtime_mod.WakeSessionExists) as excinfo:
        second.start()
    assert excinfo.value.existing["pid"] == 1111

    # Even without start(), a non-owner runtime must never replace the live
    # owner's state file.
    second.update(wakes=99)
    second.increment("wakes")
    stored = read_session_state(tmp_path)
    assert stored["session_id"] == "owner"
    assert stored["wakes"] == 1
    assert second.last_persist_error

    # The owner keeps writing normally.
    owner.increment("wakes")
    assert read_session_state(tmp_path)["wakes"] == 2

    # Finishing releases the lock, so the next session can start cleanly.
    owner.finish(reason="user stop")
    second.start()
    assert read_session_state(tmp_path)["session_id"] == "second"
    second.finish(reason="user stop")


def test_lock_left_by_dead_process_is_reclaimed(tmp_path, monkeypatch) -> None:
    from openjarvis.speech import _wake_runtime as runtime_mod

    lock = tmp_path / "wake-session.lock"
    lock.write_text('{"session_id": "dead", "pid": 999999}', encoding="utf-8")
    monkeypatch.setattr(runtime_mod, "_pid_alive", lambda pid: False)
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        start_heartbeat=False,
        session_id="fresh",
        pid=4242,
    )
    runtime.start()
    assert read_session_state(tmp_path)["session_id"] == "fresh"
    runtime.finish(reason="done")
    assert not lock.exists()


def test_stale_or_dead_session_is_not_live() -> None:
    state = {
        "state": "listening",
        "pid": 4242,
        "updated_at": 100.0,
    }
    assert (
        live_session_from_state(
            state, now=200.0, stale_after=6.0, pid_alive=lambda pid: True
        )
        is None
    )
    fresh = dict(state, updated_at=199.0)
    assert (
        live_session_from_state(
            fresh, now=200.0, stale_after=6.0, pid_alive=lambda pid: False
        )
        is None
    )
    assert (
        live_session_from_state(
            fresh, now=200.0, stale_after=6.0, pid_alive=lambda pid: True
        )
        == fresh
    )
    assert live_session_from_state({"state": "stopped"}) is None


def test_control_pause_resume_stop_is_targeted_and_idempotent(tmp_path) -> None:
    clock = Clock()
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        clock=clock,
        start_heartbeat=False,
        session_id="sess-1",
        pid=4242,
    )
    runtime.start()
    clear_control_request(tmp_path)

    write_control_request(
        "pause", session_id="sess-1", pid=4242, directory=tmp_path
    )
    assert runtime.poll_control() == "pause"
    assert runtime.pause_requested() is True
    # The same request id must not be consumed twice.
    clock.now += 1.0
    assert runtime.poll_control() is None

    write_control_request(
        "resume", session_id="sess-1", pid=4242, directory=tmp_path
    )
    clock.now += 1.0
    assert runtime.poll_control() == "resume"
    assert runtime.pause_requested() is False

    # A request addressed to another session is ignored.
    write_control_request(
        "stop", session_id="other", pid=9999, directory=tmp_path
    )
    clock.now += 1.0
    assert runtime.poll_control() is None
    assert runtime.stop_is_requested is False

    write_control_request(
        "stop", session_id="sess-1", pid=4242, directory=tmp_path
    )
    clock.now += 1.0
    assert runtime.stop_requested() is True
    runtime.finish(reason="control stop")


def test_control_callback_receives_commands(tmp_path) -> None:
    seen: list[str] = []
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        start_heartbeat=False,
        session_id="s",
        pid=123,
    )
    runtime.start()
    runtime.set_control_callback(seen.append)
    write_control_request("pause", session_id="s", pid=123, directory=tmp_path)
    assert runtime.poll_control() == "pause"
    assert seen == ["pause"]
    clear_control_request(tmp_path)


def test_runtime_heartbeat_thread_exits_on_finish(tmp_path) -> None:
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        heartbeat_interval=0.05,
        control_poll_interval=0.02,
        session_id="s",
        pid=123,
    )
    runtime.start()
    runtime.finish(reason="done")
    assert runtime._heartbeat_thread is not None  # noqa: SLF001
    assert runtime._heartbeat_thread.is_alive() is False  # noqa: SLF001


def test_keep_awake_requests_system_only_and_restores(monkeypatch) -> None:
    calls: list[int] = []
    acquired: list[str] = []
    released: list[str] = []
    monkeypatch.setattr(keep_mod, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        keep_mod,
        "_set_execution_state",
        lambda flags: calls.append(flags) or True,
    )
    monkeypatch.setattr(
        keep_mod,
        "_acquire_power_request",
        lambda: acquired.append("held") or "request",
    )
    monkeypatch.setattr(
        keep_mod,
        "_release_power_request",
        lambda request: released.append(request),
    )

    with keep_mod.keep_system_awake(True) as note:
        assert "sleep prevented" in note
        assert acquired == ["held"]
        assert released == []
    assert calls == [
        keep_mod.ES_CONTINUOUS | keep_mod.ES_SYSTEM_REQUIRED,
        keep_mod.ES_CONTINUOUS,
    ]
    assert released == ["request"]
    # ES_DISPLAY_REQUIRED must not be requested: the display may turn off.
    assert not any(flags & keep_mod.ES_DISPLAY_REQUIRED for flags in calls)

    calls.clear()
    acquired.clear()
    released.clear()
    with keep_mod.keep_system_awake(False) as note:
        assert note == "disabled"
    assert calls == []
    assert acquired == []
    assert released == []


def test_keep_awake_power_request_holds_system_and_execution_requests(
    monkeypatch,
) -> None:
    """Modern Standby needs a power request, not just ES_SYSTEM_REQUIRED."""
    cleared: list[tuple[object, int]] = []
    closed: list[object] = []
    set_types: list[int] = []

    class FakeKernel32:
        def PowerSetRequest(self, handle, request_type):
            set_types.append(request_type)
            return 1

        def PowerClearRequest(self, handle, request_type):
            cleared.append((handle, request_type))
            return 1

        def CloseHandle(self, handle):
            closed.append(handle)
            return 1

    holder = keep_mod._PowerRequest(
        "handle-1", "keepalive", FakeKernel32()  # noqa: SLF001
    )
    holder._types = [  # noqa: SLF001
        keep_mod.POWER_REQUEST_SYSTEM_REQUIRED,
        keep_mod.POWER_REQUEST_EXECUTION_REQUIRED,
    ]
    assert keep_mod.POWER_REQUEST_SYSTEM_REQUIRED == 1
    assert keep_mod.POWER_REQUEST_EXECUTION_REQUIRED == 3
    assert keep_mod.POWER_REQUEST_DISPLAY_REQUIRED not in holder._types  # noqa: SLF001
    keep_mod._release_power_request(holder)  # noqa: SLF001

    assert cleared == [
        ("handle-1", keep_mod.POWER_REQUEST_SYSTEM_REQUIRED),
        ("handle-1", keep_mod.POWER_REQUEST_EXECUTION_REQUIRED),
    ]
    assert closed == ["handle-1"]


def test_keep_awake_is_honest_off_windows(monkeypatch) -> None:
    monkeypatch.setattr(keep_mod, "sys", SimpleNamespace(platform="linux"))
    with keep_mod.keep_system_awake(True) as note:
        assert "not available" in note


def test_startup_launcher_is_optional_and_removable(tmp_path) -> None:
    path = install_startup(directory=tmp_path, python_executable=r"C:\py\python.exe")
    assert path == launcher_path(tmp_path)
    content = path.read_bytes().decode("utf-8")
    assert content == launcher_contents(r"C:\py\python.exe")
    assert "wake assist" in content
    assert "--keep-awake" in content
    if __import__("sys").platform == "win32":
        assert 'env("HF_HUB_OFFLINE") = "1"' in content
        assert "pythonw.exe" in content
        assert ", 0, False" in content
    assert uninstall_startup(directory=tmp_path) is True
    assert not path.exists()
    assert uninstall_startup(directory=tmp_path) is False


def test_startup_launcher_is_idempotent_and_removes_legacy_cmd(tmp_path) -> None:
    from openjarvis.speech._wake_startup import launcher_path

    legacy = tmp_path / "OpenJarvis Wake.cmd"
    legacy.write_text("@echo off\r\n", encoding="utf-8")
    first = install_startup(directory=tmp_path, python_executable=r"C:\py\python.exe")
    second = install_startup(directory=tmp_path, python_executable=r"C:\py\python.exe")
    assert first == second == launcher_path(tmp_path)
    assert first.exists()
    assert not legacy.exists()
    # Installing again is stable and does not create a second entry.
    assert list(tmp_path.iterdir()) == [first]
    assert uninstall_startup(directory=tmp_path) is True
    assert not first.exists()
