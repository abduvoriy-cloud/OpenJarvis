"""Tests for the standalone JARVIS HUD page served at ``GET /hud``."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="fastapi required for server route tests")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server.hud_routes import router as hud_router  # noqa: E402


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(hud_router)
    return TestClient(app)


def test_hud_page_is_served_as_html() -> None:
    response = _client().get("/hud")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "no-store" in response.headers.get("cache-control", "")


def test_hud_page_uses_light_blue_palette() -> None:
    html = _client().get("/hud").text

    for colour in ("#6fe7ff", "#dcfaff", "#2f9cff"):
        assert colour in html.lower()
    # The HUD must not have drifted back to the old amber/gold palette.
    for warm in ("#ff9d00", "#ffb000", "#ffc94d"):
        assert warm not in html.lower()


def test_hud_page_talks_to_server_apis_and_wake_mode() -> None:
    html = _client().get("/hud").text

    assert "/v1/chat/completions" in html
    assert "/v1/live-status" in html
    assert "/v1/info" in html
    assert 'params.get("wake") === "1"' in html
    assert "SpeechRecognition" in html


def test_hud_route_is_hidden_from_openapi_schema() -> None:
    app = FastAPI()
    app.include_router(hud_router)

    schema = TestClient(app).get("/openapi.json").json()

    assert "/hud" not in schema.get("paths", {})
    assert "/hud/full" not in schema.get("paths", {})


def test_hud_full_page_is_served_as_control_deck() -> None:
    response = _client().get("/hud/full")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "no-store" in response.headers.get("cache-control", "")


def test_hud_full_page_uses_light_blue_palette() -> None:
    html = _client().get("/hud/full").text.lower()

    for colour in ("#6fe7ff", "#dcfaff", "#2f9cff"):
        assert colour in html
    for warm in ("#ff9d00", "#ffb000", "#ffc94d"):
        assert warm not in html


def test_hud_full_page_wires_controls_to_live_apis() -> None:
    html = _client().get("/hud/full").text

    for endpoint in (
        "/v1/hud/wake",
        "/v1/hud/mode",
        "/v1/chat/completions",
        "/v1/live-status",
        "/v1/status",
        "/v1/info",
        "/v1/models",
        "/v1/tools",
        "/v1/memory/stats",
        "/v1/memory/store",
        "/v1/memory/search",
        "/v1/memory/index",
        "/v1/managed-agents",
        "/v1/connectors",
        "/v1/approvals/pending",
        "/v1/speech/synthesize",
        "/api/digest/schedule",
        "/api/digest/generate",
        "/api/digest/audio",
    ):
        assert endpoint in html, endpoint
    for control in (
        "btnWakeStart",
        "btnWakePause",
        "btnWakeResume",
        "btnWakeStop",
        "btnTestVoice",
        "btnStopAudio",
        "btnMemStore",
        "btnMemSearch",
        "btnMemIndex",
        "btnAgentRun",
        "btnAgentPause",
        "btnAgentResume",
        "btnAgentRecover",
        "btnDigestSave",
        "btnDigestGenerate",
        "btnDigestPlay",
    ):
        assert f'id="{control}"' in html, control


def test_wake_hud_understands_full_system_phrase() -> None:
    html = _client().get("/hud").text

    assert "/hud/full" in html
    assert "/v1/hud/mode" in html
    assert 'id="fullBtn"' in html


def test_hud_mode_round_trips(tmp_path, monkeypatch) -> None:
    from openjarvis.server import hud_routes

    monkeypatch.setattr(
        hud_routes, "_mode_path", lambda: tmp_path / "run" / "hud-mode.json"
    )
    client = _client()

    assert client.get("/v1/hud/mode").json() == {"mode": "wake"}

    set_full = client.post("/v1/hud/mode", json={"mode": "full"})
    assert set_full.status_code == 200
    assert set_full.json()["mode"] == "full"
    assert client.get("/v1/hud/mode").json() == {"mode": "full"}

    set_wake = client.post("/v1/hud/mode", json={"mode": "wake"})
    assert set_wake.status_code == 200
    assert client.get("/v1/hud/mode").json() == {"mode": "wake"}


def test_hud_mode_rejects_unknown_mode(tmp_path, monkeypatch) -> None:
    from openjarvis.server import hud_routes

    monkeypatch.setattr(
        hud_routes, "_mode_path", lambda: tmp_path / "run" / "hud-mode.json"
    )

    response = _client().post("/v1/hud/mode", json={"mode": "turbo"})

    assert response.status_code == 400


def test_hud_wake_rejects_unknown_action() -> None:
    response = _client().post("/v1/hud/wake", json={"action": "explode"})

    assert response.status_code == 400


def test_hud_wake_start_spawns_listener_when_idle(monkeypatch) -> None:
    from openjarvis.server import hud_routes

    monkeypatch.setattr(hud_routes, "_live_wake_session", lambda: None)
    spawned = []

    def fake_spawn(model=None) -> int:
        spawned.append(model)
        return 4242

    monkeypatch.setattr(hud_routes, "_spawn_wake_assist", fake_spawn)

    response = _client().post("/v1/hud/wake", json={"action": "start"})

    assert response.status_code == 200
    assert response.json() == {"action": "start", "status": "started", "pid": 4242}
    assert spawned == [None]


def test_hud_wake_start_uses_server_model(monkeypatch) -> None:
    from openjarvis.server import hud_routes

    app = FastAPI()
    app.include_router(hud_router)
    app.state.model = "qwen3.5:2b"
    monkeypatch.setattr(hud_routes, "_live_wake_session", lambda: None)
    spawned = []

    def fake_spawn(model=None) -> int:
        spawned.append(model)
        return 4242

    monkeypatch.setattr(hud_routes, "_spawn_wake_assist", fake_spawn)

    response = TestClient(app).post("/v1/hud/wake", json={"action": "start"})

    assert response.status_code == 200
    assert spawned == ["qwen3.5:2b"]


def test_hud_wake_start_is_noop_when_already_running(monkeypatch) -> None:
    from openjarvis.server import hud_routes

    monkeypatch.setattr(
        hud_routes, "_live_wake_session", lambda: {"pid": 77, "session_id": "abc"}
    )

    def fail_spawn() -> int:
        raise AssertionError("must not spawn a second listener")

    monkeypatch.setattr(hud_routes, "_spawn_wake_assist", fail_spawn)

    response = _client().post("/v1/hud/wake", json={"action": "start"})

    assert response.status_code == 200
    assert response.json()["status"] == "already_running"
    assert response.json()["pid"] == 77


@pytest.mark.parametrize("action", ["pause", "resume", "stop"])
def test_hud_wake_control_requires_live_session(monkeypatch, action) -> None:
    from openjarvis.server import hud_routes

    monkeypatch.setattr(hud_routes, "_live_wake_session", lambda: None)

    response = _client().post("/v1/hud/wake", json={"action": action})

    assert response.status_code == 409


@pytest.mark.parametrize("action", ["pause", "resume", "stop"])
def test_hud_wake_control_forwards_to_live_session(monkeypatch, action) -> None:
    from openjarvis.server import hud_routes
    from openjarvis.speech import _wake_runtime as wake_runtime

    monkeypatch.setattr(
        hud_routes, "_live_wake_session", lambda: {"pid": 91, "session_id": "s-1"}
    )
    calls = []
    monkeypatch.setattr(
        wake_runtime,
        "write_control_request",
        lambda command, *, session_id, pid: calls.append((command, session_id, pid)),
    )

    response = _client().post("/v1/hud/wake", json={"action": action})

    assert response.status_code == 200
    assert response.json() == {"action": action, "status": "requested", "pid": 91}
    assert calls == [(action, "s-1", 91)]


def test_spawn_wake_assist_disables_duplicate_hud_window(
    tmp_path, monkeypatch
) -> None:
    from openjarvis.server import hud_routes

    monkeypatch.setattr(
        hud_routes, "_mode_path", lambda: tmp_path / "run" / "hud-mode.json"
    )
    captured = {}

    class FakeProc:
        pid = 5151

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(hud_routes.subprocess, "Popen", fake_popen)

    assert hud_routes._spawn_wake_assist() == 5151
    assert captured["command"][-2:] == ["wake", "assist"]
    assert captured["kwargs"]["env"]["OPENJARVIS_HUD_ON_WAKE"] == "0"


def test_spawn_wake_assist_passes_model_flag(tmp_path, monkeypatch) -> None:
    from openjarvis.server import hud_routes

    monkeypatch.setattr(
        hud_routes, "_mode_path", lambda: tmp_path / "run" / "hud-mode.json"
    )
    captured = {}

    class FakeProc:
        pid = 5252

    def fake_popen(command, **kwargs):
        captured["command"] = command
        return FakeProc()

    monkeypatch.setattr(hud_routes.subprocess, "Popen", fake_popen)

    assert hud_routes._spawn_wake_assist(model="qwen3.5:2b") == 5252
    assert captured["command"][-4:] == ["wake", "assist", "--model", "qwen3.5:2b"]


def test_hud_full_page_has_voice_switcher() -> None:
    html = _client().get("/hud/full").text
    assert 'id="btnVoicePiper"' in html
    assert 'id="btnVoiceKokoro"' in html
    assert 'id="voiceChoiceInfo"' in html
    assert "/v1/hud/voice" in html


def test_hud_voice_round_trip_updates_speech_and_digest(tmp_path, monkeypatch) -> None:
    from openjarvis.server import hud_routes

    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[intelligence]\ndefault_model = "qwen3.5:2b"\n\n'
        '[speech]\nbackend = "faster-whisper"\ntts_backend = "piper"\nvoice_id = "uz_UZ-cv30fd02-medium"\nvoice_speed = 1.1\n\n'
        '[digest]\ntts_backend = "piper"\nvoice_id = "uz_UZ-cv30fd02-medium"\nlanguage = "uz"\n\n'
        '[digest.messages]\nsources = ["gmail"]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(hud_routes, "_voice_config_path", lambda: cfg)
    client = _client()

    current = client.get("/v1/hud/voice")
    assert current.status_code == 200
    assert current.json()["choice"] == "piper"
    assert current.json()["voice_id"] == "uz_UZ-cv30fd02-medium"
    assert {c["id"] for c in current.json()["choices"]} == {"piper", "kokoro"}

    switched = client.post("/v1/hud/voice", json={"voice": "kokoro"})
    assert switched.status_code == 200
    assert switched.json() == {
        "backend": "kokoro",
        "voice_id": "bm_george",
        "choice": "kokoro",
        "label": "Kokoro \u00b7 English",
    }

    text = cfg.read_text(encoding="utf-8")
    assert text.count('tts_backend = "kokoro"') == 2
    assert text.count('voice_id = "bm_george"') == 2
    assert "piper" not in text
    # Unrelated keys/sections must survive verbatim.
    assert 'default_model = "qwen3.5:2b"' in text
    assert 'backend = "faster-whisper"' in text
    assert "voice_speed = 1.1" in text
    assert 'language = "uz"' in text
    assert 'sources = ["gmail"]' in text

    back = client.post("/v1/hud/voice", json={"voice": "piper"})
    assert back.status_code == 200
    assert back.json()["choice"] == "piper"
    text = cfg.read_text(encoding="utf-8")
    assert text.count('tts_backend = "piper"') == 2
    assert text.count('voice_id = "uz_UZ-cv30fd02-medium"') == 2


def test_hud_voice_rejects_unknown_choice(tmp_path, monkeypatch) -> None:
    from openjarvis.server import hud_routes

    monkeypatch.setattr(hud_routes, "_voice_config_path", lambda: tmp_path / "config.toml")
    response = _client().post("/v1/hud/voice", json={"voice": "turbo"})
    assert response.status_code == 400


def test_rewrite_voice_appends_missing_keys_without_touching_others() -> None:
    from openjarvis.server.hud_routes import _rewrite_voice_in_config

    text = '[speech]\nbackend = "faster-whisper"\n\n[digest]\nlanguage = "uz"\n'
    out = _rewrite_voice_in_config(text, "kokoro", "bm_george")
    assert 'backend = "faster-whisper"' in out
    assert 'language = "uz"' in out
    assert out.count('tts_backend = "kokoro"') == 2
    assert out.count('voice_id = "bm_george"') == 2


def test_hud_voice_save_failure_is_sanitized(monkeypatch) -> None:
    from openjarvis.server import hud_routes

    marker = "RAW_VOICE_SAVE_MARKER /secret/path"

    def fail_write(choice, request):
        raise OSError(marker)

    monkeypatch.setattr(hud_routes, "write_hud_voice", fail_write)
    response = _client().post("/v1/hud/voice", json={"voice": "piper"})
    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Could not save the voice choice. Check the server logs for details."
    )
    assert marker not in response.text


def test_hud_wake_start_failure_is_sanitized(monkeypatch) -> None:
    from openjarvis.server import hud_routes

    marker = "RAW_WAKE_START_MARKER"
    monkeypatch.setattr(hud_routes, "_live_wake_session", lambda: None)

    def fail_spawn(model=None):
        raise RuntimeError(marker)

    monkeypatch.setattr(hud_routes, "_spawn_wake_assist", fail_spawn)
    response = _client().post("/v1/hud/wake", json={"action": "start"})
    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Could not start the wake assistant. Check the server logs for details."
    )
    assert marker not in response.text


def test_hud_wake_command_failure_is_sanitized(monkeypatch) -> None:
    from openjarvis.server import hud_routes
    from openjarvis.speech import _wake_runtime as wake_runtime

    marker = "RAW_WAKE_COMMAND_MARKER"
    monkeypatch.setattr(
        hud_routes,
        "_live_wake_session",
        lambda: {"pid": 91, "session_id": "s-1"},
    )

    def fail_control(*args, **kwargs):
        raise RuntimeError(marker)

    monkeypatch.setattr(wake_runtime, "write_control_request", fail_control)
    response = _client().post("/v1/hud/wake", json={"action": "pause"})
    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Could not send the wake command. Check the server logs for details."
    )
    assert marker not in response.text
