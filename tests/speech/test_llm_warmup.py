"""Mission 5: bounded one-token local-engine warm-up behind ``_warm_speech``.

The warm-up exists only to make a local engine load the configured model at
session start instead of after the user's first question. These tests are
synthetic (fake engines, no Ollama, no microphone) and pin the contract:

* exactly one request, one token, the configured model, no history;
* the generated text is discarded -- never returned, logged or recorded;
* cloud and non-local engines are never contacted;
* a failure or a wedged engine never raises and never blocks unboundedly;
* the startup thread records each stage's warm-up duration separately in the
  privacy-safe diagnostics log.
"""

from __future__ import annotations

import json
import threading
import time

from openjarvis.speech._assistant_loop import (
    _LLM_WARMUP_MAX_TOKENS,
    _LLM_WARMUP_PROMPT,
    _warm_local_engine,
)


class _RecordingEngine:
    is_cloud = False

    def __init__(self) -> None:
        self.calls: list[tuple[list, dict]] = []

    def generate(self, messages, **kwargs):  # noqa: ANN001
        self.calls.append((list(messages), dict(kwargs)))
        return {"content": "warm-up output nobody should ever read", "usage": {}}


def test_local_warm_up_requests_one_token_and_returns_only_timing():
    engine = _RecordingEngine()

    status, elapsed_ms = _warm_local_engine(engine, "ollama", "qwen3.5:4b")

    assert status == "completed"
    assert elapsed_ms >= 0.0
    assert len(engine.calls) == 1
    messages, kwargs = engine.calls[0]
    # One trivial user message: no system prompt, no conversation history.
    assert len(messages) == 1
    assert str(messages[0].content) == _LLM_WARMUP_PROMPT
    assert kwargs["model"] == "qwen3.5:4b"
    assert kwargs["max_tokens"] == _LLM_WARMUP_MAX_TOKENS == 1
    # The result is a (status, ms) pair only -- the generated text is dropped.
    assert "warm-up output" not in repr((status, elapsed_ms))


def test_cloud_engine_is_never_warmed():
    engine = _RecordingEngine()
    engine.is_cloud = True

    assert _warm_local_engine(engine, "nim", "any-model") == ("skipped", 0.0)
    assert engine.calls == []


def test_non_local_engine_name_is_skipped_even_without_cloud_flag():
    engine = _RecordingEngine()

    assert _warm_local_engine(engine, "openai", "gpt-x") == ("skipped", 0.0)
    assert engine.calls == []


def test_engine_without_generate_is_skipped():
    assert _warm_local_engine(object(), "ollama", "m") == ("skipped", 0.0)


def test_failure_is_reported_as_a_status_and_never_raised():
    class _FailingEngine:
        is_cloud = False

        def generate(self, messages, **kwargs):  # noqa: ANN001
            raise RuntimeError("ollama not reachable at http://localhost:11434")

    status, elapsed_ms = _warm_local_engine(_FailingEngine(), "ollama", "m")

    assert status == "failed"
    assert elapsed_ms >= 0.0


def test_wedged_engine_is_bounded_by_the_timeout():
    release = threading.Event()

    class _WedgedEngine:
        is_cloud = False

        def generate(self, messages, **kwargs):  # noqa: ANN001
            release.wait(5.0)
            return {"content": "", "usage": {}}

    started = time.monotonic()
    try:
        status, elapsed_ms = _warm_local_engine(
            _WedgedEngine(), "ollama", "m", timeout=0.05
        )
    finally:
        release.set()

    assert status == "timeout"
    assert elapsed_ms >= 45.0
    assert time.monotonic() - started < 2.0


def test_startup_thread_warms_the_local_llm_and_records_each_stage(
    monkeypatch, tmp_path
):
    """Wiring: ``build_assistant_loop`` really runs the warm-up off the loop."""
    from types import SimpleNamespace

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
    engine = _RecordingEngine()

    class Backend:
        backend_id = "fake"

        def health(self):
            return True

        def warm(self, voice):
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

    monkeypatch.setattr(engine_mod, "get_engine", lambda cfg, x: ("ollama", engine))
    monkeypatch.setattr(diagnostics_mod, "blocked_reason", lambda required: "")
    monkeypatch.setattr(diagnostics_mod, "install_command", lambda: "install it")
    monkeypatch.setattr(discovery_mod, "get_speech_backend", lambda cfg: Backend())
    monkeypatch.setattr(tts_mod, "voice_preferences", lambda cfg: ("fake", "bm_george", 1.0))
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

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-warm")
    loop_mod.build_assistant_loop(config=cfg, on_event=lambda k, m: None, telemetry=log)

    for thread in threading.enumerate():
        if thread.name == "speech-warm":
            thread.join(timeout=5.0)

    # The startup thread touched the engine once, with the configured model
    # and a one-token budget.
    assert len(engine.calls) == 1
    _messages, kwargs = engine.calls[0]
    assert kwargs["model"] == "fake-model"
    assert kwargs["max_tokens"] == 1

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    records = [json.loads(line) for line in raw.splitlines() if line.strip()]
    warmups = {r["warmup_stage"]: r for r in records if r.get("event") == "warmup"}
    assert set(warmups) == {"tts", "stt", "llm"}
    assert warmups["llm"]["warmup_status"] == "completed"
    assert warmups["tts"]["warmup_status"] == "completed"
    assert warmups["stt"]["warmup_status"] == "completed"
    assert all(r["warmup_ms"] >= 0.0 for r in warmups.values())
    assert "warm-up output" not in raw
