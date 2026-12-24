"""OJ-MISSION-10: fast truthful startup, parallel warm-up, discovery, listener.

All tests are synthetic: fake backends, fake loop, fake detector and fake
stream. They pin the non-blocking startup behavior without claiming physical
microphone/speaker or Windows sign-in validation.
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from openjarvis.speech._always_ready import AlwaysReadyRuntime, RuntimeState
from openjarvis.speech._wake_listener import WakeListener
from openjarvis.speech._wake_runtime import (
    WakeSessionRuntime,
    runtime_state_for_event,
)


def test_kokoro_available_probe_does_not_import_or_load(monkeypatch) -> None:
    import sys

    import openjarvis.speech.kokoro_tts as kokoro_mod

    monkeypatch.delitem(sys.modules, "kokoro", raising=False)
    monkeypatch.setattr(
        kokoro_mod.importlib.util,
        "find_spec",
        lambda name: object() if name == "kokoro" else None,
    )
    monkeypatch.setattr(
        kokoro_mod,
        "_import_kokoro",
        lambda: (_ for _ in ()).throw(AssertionError("must not import kokoro")),
    )
    backend = kokoro_mod.KokoroTTSBackend()
    assert backend.available() is True
    assert backend._model is None  # noqa: SLF001
    monkeypatch.setitem(sys.modules, "kokoro", None)
    assert backend.available() is False


def test_heavy_startup_imports_share_a_serialization_lock() -> None:
    """Torch (Kokoro) and SciPy/sklearn (openWakeWord) must not import at once.

    SciPy's array-api helper inspects a concurrently importing ``torch``
    module, so parallel first-time imports leave torch partially initialized
    and abort openWakeWord loading. Both lazy import sites must use the same
    process-wide guard.
    """
    from openjarvis.speech import _import_guard, _openwakeword, kokoro_tts

    assert kokoro_tts.HEAVY_IMPORT_LOCK is _import_guard.HEAVY_IMPORT_LOCK
    assert _openwakeword.HEAVY_IMPORT_LOCK is _import_guard.HEAVY_IMPORT_LOCK
    assert _import_guard.HEAVY_IMPORT_LOCK.acquire(blocking=False)
    _import_guard.HEAVY_IMPORT_LOCK.release()


def test_tts_discovery_prefers_available_over_health(monkeypatch) -> None:
    from unittest.mock import patch

    from openjarvis.core.registry import TTSRegistry
    from openjarvis.speech._tts_discovery import get_tts_backend

    calls = {"available": 0, "health": 0}

    class FakeBackend:
        backend_id = "kokoro"

        def available(self):
            calls["available"] += 1
            return True

        def health(self):
            calls["health"] += 1
            raise AssertionError("health would load the model")

    with patch.object(TTSRegistry, "contains", return_value=True), patch.object(
        TTSRegistry, "get", return_value=FakeBackend
    ):
        backend = get_tts_backend("kokoro", attempted=set())
    assert isinstance(backend, FakeBackend)
    assert calls == {"available": 1, "health": 0}


def test_windowless_launcher_contents_and_legacy_cleanup(tmp_path) -> None:
    from openjarvis.speech import _wake_startup as startup_mod

    if __import__("sys").platform != "win32":
        pytest.skip("Windows Startup launcher")
    content = startup_mod.launcher_contents(r"C:\py\python.exe")
    assert "shell.Run" in content
    assert ", 0, False" in content
    assert "pythonw.exe" in content
    assert "wake assist --keep-awake" in content
    assert 'env("HF_HUB_OFFLINE") = "1"' in content
    assert 'set "HF_HUB_OFFLINE=1"' not in content


class _DeferredLoop:
    deferred_startup = True

    def __init__(self) -> None:
        self.release = threading.Event()
        self.greetings: list[str] = []
        self.disarmed: list[str] = []
        self.armed = 0

    def wait_for_warmup(self, timeout=None):
        return self.release.wait(timeout)

    def warmup_snapshot(self):
        done = self.release.is_set()
        return {
            "done": done,
            "total_ms": 123.0 if done else None,
            "stages": {
                "tts": {"status": "completed", "elapsed_ms": 100.0},
                "stt": {"status": "completed", "elapsed_ms": 25.0},
                "llm": {"status": "completed", "elapsed_ms": 80.0},
            }
            if done
            else {},
        }

    def greet(self, text):
        self.greetings.append(text)
        return True

    def arm(self):
        self.armed += 1
        return "token"

    def run(self):
        return SimpleNamespace(wakes=0)

    def disarm(self, *, reason="user"):
        self.disarmed.append(reason)


def _wait_until(predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not reached in time")


def test_deferred_runtime_reports_listening_and_model_ready_separately() -> None:
    loop = _DeferredLoop()
    states: list[tuple[RuntimeState, str]] = []

    runtime = AlwaysReadyRuntime(
        factory=lambda: loop,
        on_state=lambda state, detail: states.append((state, detail)),
        greeting="Should not block startup.",
        warmup_timeout=5.0,
    )
    started = time.monotonic()
    built = runtime.start()
    elapsed = time.monotonic() - started

    assert built is loop
    assert elapsed < 0.5, "start() must not wait for model warm-up"
    assert loop.greetings == [], "deferred startup must not speak a greeting"
    assert runtime.state is RuntimeState.INITIALIZING
    assert runtime.metrics["greeting_spoken"] is False
    assert runtime.metrics["startup_ms"] is not None
    assert runtime.metrics["model_ready_ms"] is None

    runtime.observe_event("detector_ready", "wake detector ready")
    assert runtime.metrics["wake_detector_ready_ms"] is not None

    runtime.observe_event("listening_ready", "microphone open")
    assert runtime.state is RuntimeState.LISTENING_READY
    metrics = runtime.metrics
    assert metrics["microphone_ready_ms"] is not None
    assert metrics["listening_ready_ms"] == metrics["microphone_ready_ms"]
    assert metrics["usable_wake_ms"] == metrics["listening_ready_ms"]
    assert metrics["model_ready_ms"] is None

    loop.release.set()
    _wait_until(lambda: runtime.state is RuntimeState.MODEL_READY)
    metrics = runtime.metrics
    assert metrics["warmup_completed"] is True
    assert metrics["warmup_ms"] == pytest.approx(123.0)
    assert metrics["tts_init_ms"] == pytest.approx(100.0)
    assert metrics["stt_init_ms"] == pytest.approx(25.0)
    assert metrics["model_init_ms"] == pytest.approx(80.0)
    assert metrics["model_ready_ms"] is not None
    assert [state for state, _ in states][:2] == [
        RuntimeState.INITIALIZING,
        RuntimeState.LISTENING_READY,
    ]
    assert states[-1][0] is RuntimeState.MODEL_READY

    assert runtime.shutdown(reason="test") is True
    assert loop.disarmed == ["user"]


class _SlowDetector:
    frame_bytes = 512

    def __init__(self) -> None:
        self.loads = 0
        self.resets = 0

    def load(self):
        self.loads += 1
        time.sleep(0.05)

    def process(self, frame):
        return None

    def reset(self):
        self.resets += 1


class _Guard:
    def __init__(self) -> None:
        self.owner = ""

    @contextmanager
    def hold(self, owner):
        self.owner = owner
        try:
            yield
        finally:
            self.owner = ""


class _Stream:
    def __init__(self, opened: list[int]) -> None:
        self._opened = opened

    def __enter__(self):
        self._opened.append(1)
        return self

    def __exit__(self, *exc_info):
        return False


def test_listener_prepare_is_concurrent_safe_and_stream_open_fires_once() -> None:
    detector = _SlowDetector()
    opened: list[int] = []
    callbacks: list[str] = []
    listener = WakeListener(
        detector,
        guard=_Guard(),
        stream_factory=lambda n: _Stream(opened),
        on_stream_open=lambda: callbacks.append("open"),
    )
    threads = [
        threading.Thread(target=listener.prepare, name=f"prepare-{i}")
        for i in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=1.0)
    assert detector.loads == 1
    assert callbacks == []

    for _ in range(2):
        assert (
            listener.listen_until_detection(should_continue=lambda: False) is None
        )
    assert len(opened) == 2
    assert callbacks == ["open"]


def test_persisted_status_maps_truthful_fast_startup_events(tmp_path) -> None:
    assert runtime_state_for_event("detector_ready", "") == "INITIALIZING"
    assert runtime_state_for_event("listening_ready", "") == "LISTENING_READY"
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        start_heartbeat=False,
        session_id="fast",
        pid=4242,
    )
    runtime.start()
    runtime.apply_event("detector_ready", "wake detector ready")
    state = runtime.snapshot()
    assert state["runtime_state"] == "INITIALIZING"
    assert state["microphone"] == "closed"

    runtime.apply_event("listening_ready", "microphone open")
    state = runtime.snapshot()
    assert state["runtime_state"] == "LISTENING_READY"
    assert state["state"] == "listening"
    assert state["microphone"] == "open"
    assert state["microphone_owner"] == "wake-listener"
    assert state["last_event"] == "listening_ready"

    runtime.update(
        wake_detector_ready_ms=100.0,
        microphone_ready_ms=250.0,
        listening_ready_ms=250.0,
        model_ready_ms=700.0,
        usable_wake_ms=250.0,
    )
    state = runtime.snapshot()
    assert state["usable_wake_ms"] == pytest.approx(250.0)
    assert state["model_ready_ms"] == pytest.approx(700.0)
    # No user speech or transcript field can be persisted through this path.
    assert "transcript" not in state
    runtime.finish(reason="test")


def test_builder_warmup_stages_run_concurrently(monkeypatch, tmp_path) -> None:
    import openjarvis.engine as engine_mod
    import openjarvis.speech._assistant_loop as loop_mod
    import openjarvis.speech._audio_device as audio_mod
    import openjarvis.speech._barge_in as barge_mod
    import openjarvis.speech._discovery as discovery_mod
    import openjarvis.speech._openwakeword as wake_mod
    import openjarvis.speech._tts_discovery as tts_mod
    import openjarvis.speech._voice_diagnostics as diagnostics_mod
    import openjarvis.speech._voice_pipeline as pipeline_mod
    from openjarvis.speech._voice_telemetry import (
        VoiceDiagnosticsLog,
        diagnostics_path,
    )

    cfg = SimpleNamespace(
        default_model="fake-model",
        speech=SimpleNamespace(
            web_search=False,
            language="en",
            silence_threshold=500,
            output_device="",
        ),
    )
    lock = threading.Lock()
    active = {"now": 0, "max": 0}

    def enter_stage() -> None:
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        time.sleep(0.12)
        with lock:
            active["now"] -= 1

    class Engine:
        is_cloud = False

        def generate(self, messages, **kwargs):
            enter_stage()
            return SimpleNamespace(content="")

        def list_models(self):
            return []

    class Backend:
        backend_id = "fake"

        def health(self):
            enter_stage()
            return True

        def warm(self, voice):
            enter_stage()
            return True

    class Detector:
        frame_bytes = 2560

        def load(self):
            return None

        def process(self, frame):
            return None

        def reset(self):
            return None

        def close(self):
            return None

    class DeviceManager:
        def __init__(self, **kwargs):
            pass

        def describe(self):
            return SimpleNamespace(index=None, name="", resolved=True, error="")

    class Capture:
        def __init__(self, **kwargs):
            pass

    class Duplex:
        is_speaking = False

    class PipelineTts:
        def __init__(self, *args, **kwargs):
            self.current_text = ""

        def speak(self, text):
            return None

        def speak_fixed(self, text):
            return None

        def wait_until_capturable(self, timeout=None):
            return True

        def attach_barge_in(self, monitor):
            return None

    class PipelineStt:
        def __init__(self, *args, **kwargs):
            pass

    class BargeIn:
        def __init__(self, *args, **kwargs):
            self.last_transcript = ""

    class Responder:
        def __init__(self, **kwargs):
            pass

        def __call__(self, text):
            return "ok"

        def clear_history(self):
            return None

    monkeypatch.setattr(engine_mod, "get_engine", lambda cfg, x: ("ollama", Engine()))
    monkeypatch.setattr(diagnostics_mod, "blocked_reason", lambda required: "")
    monkeypatch.setattr(diagnostics_mod, "install_command", lambda: "install it")
    monkeypatch.setattr(discovery_mod, "get_speech_backend", lambda cfg: Backend())
    monkeypatch.setattr(tts_mod, "voice_preferences", lambda cfg: ("fake", "v", 1.0))
    monkeypatch.setattr(tts_mod, "get_tts_backend", lambda want, attempted: Backend())
    monkeypatch.setattr(tts_mod, "TTS_BACKEND_ORDER", ())
    monkeypatch.setattr(wake_mod, "OpenWakeWordDetector", lambda **kw: Detector())
    monkeypatch.setattr(audio_mod, "AudioDeviceManager", DeviceManager)
    monkeypatch.setattr(pipeline_mod, "GuardedMicrophoneCapture", Capture)
    monkeypatch.setattr(pipeline_mod, "HalfDuplexController", Duplex)
    monkeypatch.setattr(pipeline_mod, "VoicePipelineTts", PipelineTts)
    monkeypatch.setattr(pipeline_mod, "VoicePipelineStt", PipelineStt)
    monkeypatch.setattr(barge_mod, "BargeInMonitor", BargeIn)
    monkeypatch.setattr(loop_mod, "LocalResponder", Responder)

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-parallel")
    loop_mod.build_assistant_loop(
        config=cfg,
        on_event=lambda k, m: None,
        telemetry=log,
        defer_warmup=True,
    )
    for thread in threading.enumerate():
        if thread.name == "speech-warm":
            thread.join(timeout=5.0)
    assert active["max"] >= 2, "TTS/STT/LLM warm-up stages were sequential"
    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    records = [json.loads(line) for line in raw.splitlines() if line.strip()]
    warmups = {r["warmup_stage"] for r in records if r.get("event") == "warmup"}
    assert warmups == {"tts", "stt", "llm"}
