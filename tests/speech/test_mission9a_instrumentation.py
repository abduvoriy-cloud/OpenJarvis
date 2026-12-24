"""Mission 9a: privacy-safe instrumentation for the missing latency marks.

Synthetic only: fake clock, fake engine, fake TTS backend, frame-level audio.
These tests pin that every new measurement is populated from monotonic /
frame-derived timing, that no speech, prompt or reply text can be persisted,
and that the capture/wake/LLM/TTS split reaches both ``TurnTiming`` and the
diagnostics log.
"""

from __future__ import annotations

import json
from array import array
from types import SimpleNamespace

import pytest

from openjarvis.engine._base import estimate_prompt_tokens
from openjarvis.speech._assistant_loop import (
    AssistantLoop,
    LlmStageMetrics,
    LocalResponder,
    wrap_with_conversation_control,
)
from openjarvis.speech._silence import (
    StopDecision,
    CaptureReport,
    SilenceTracker,
)
from openjarvis.speech._voice_pipeline import TtsStageMetrics, VoicePipelineTts
from openjarvis.speech._voice_session import TurnTiming, VoiceSessionManager
from openjarvis.speech._voice_telemetry import (
    SAFE_FIELDS,
    VoiceDiagnosticsLog,
    diagnostics_path,
)

MISSION_9A_FIELDS = {
    "wake_to_confirm_ms",
    "wake_to_capture_ms",
    "capture_speech_onset_s",
    "capture_speech_end_s",
    "capture_trailing_silence_s",
    "prompt_tokens",
    "llm_ttft_ms",
    "tts_first_chunk_ms",
    "player_start_ms",
    "first_audible_est_ms",
}


class _Clock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _SequenceClock:
    def __init__(self, values: list[float]) -> None:
        self._values = list(values)

    def __call__(self) -> float:
        if len(self._values) == 1:
            return self._values[0]
        return self._values.pop(0)


class _Backend:
    backend_id = "fake"

    def __init__(self, clock: _Clock, *, synth_seconds: float = 0.1) -> None:
        self._clock = clock
        self._seconds = synth_seconds
        self.calls: list[str] = []

    def synthesize(self, text, **kwargs):  # noqa: ANN001
        self.calls.append(text)
        self._clock.advance(self._seconds)
        return b"fake-audio"


def _frame(value: int, samples: int = 640) -> bytes:
    return array("h", [value] * samples).tobytes()


# ---------------------------------------------------------------------------
# Telemetry allow-list / privacy
# ---------------------------------------------------------------------------


def test_safe_fields_include_mission9a_measurements_and_still_refuse_speech(
    tmp_path,
) -> None:
    assert MISSION_9A_FIELDS <= SAFE_FIELDS
    log = VoiceDiagnosticsLog(
        directory=tmp_path, session_id="sess-9a", clock=lambda: 3000.0
    )
    payload = log.record(
        "turn",
        transcript="my private question",
        prompt="my private prompt",
        reply="my private answer",
        audio=b"\x00\x01",
        wake_to_confirm_ms=410.0,
        wake_to_capture_ms=520.0,
        capture_speech_onset_s=0.128,
        capture_speech_end_s=0.32,
        capture_trailing_silence_s=0.192,
        prompt_tokens=42,
        llm_ttft_ms=310.0,
        tts_first_chunk_ms=80.0,
        player_start_ms=100.0,
        first_audible_est_ms=140.0,
    )

    assert payload is not None
    for key in MISSION_9A_FIELDS:
        assert key in payload
    for forbidden in ("transcript", "prompt", "reply", "audio"):
        assert forbidden not in payload
    assert set(payload) <= SAFE_FIELDS
    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert "private" not in raw
    assert json.loads(raw.strip()) == payload


# ---------------------------------------------------------------------------
# Capture onset / endpoint / trailing silence
# ---------------------------------------------------------------------------


def test_capture_report_splits_onset_endpoint_and_trailing_silence() -> None:
    tracker = SilenceTracker(
        chunk_seconds=0.064,
        threshold=500.0,
        onset_frames=1,
        trailing_silence_seconds=0.128,
        startup_silence_seconds=1.0,
        max_seconds=5.0,
    )
    quiet = _frame(10)
    loud = _frame(2000)

    # Two quiet frames, three loud frames, then the two-frame trailing wait.
    for _ in range(2):
        assert not tracker.process(quiet).stop
    for _ in range(3):
        assert not tracker.process(loud).stop
    assert not tracker.process(quiet).stop
    decision = tracker.process(quiet)
    assert decision.stop is True
    assert decision.reason == StopDecision.SPEECH_THEN_SILENCE

    report = tracker.report(decision.reason)
    assert report.frames == 7
    assert report.speech_detected is True
    assert report.speech_onset_s == pytest.approx(2 * 0.064)
    assert report.speech_end_s == pytest.approx(5 * 0.064)
    assert report.trailing_silence_s == pytest.approx(2 * 0.064)
    assert report.duration_seconds == pytest.approx(7 * 0.064)
    assert (
        report.speech_onset_s + report.trailing_silence_s
        <= report.duration_seconds
    )


def test_capture_report_without_speech_leaves_onset_and_trailing_zero() -> None:
    tracker = SilenceTracker(
        chunk_seconds=0.064,
        threshold=500.0,
        onset_frames=1,
        startup_silence_seconds=0.128,
        max_seconds=5.0,
    )
    quiet = _frame(10)
    assert not tracker.process(quiet).stop
    decision = tracker.process(quiet)
    assert decision.stop is True
    assert decision.reason == StopDecision.STARTUP_TIMEOUT

    report = tracker.report(decision.reason)
    assert report.speech_detected is False
    assert report.speech_onset_s == 0.0
    assert report.speech_end_s == 0.0
    assert report.trailing_silence_s == 0.0


# ---------------------------------------------------------------------------
# TTS first-chunk synthesis and player start
# ---------------------------------------------------------------------------


def test_tts_metrics_measure_first_chunk_synthesis_and_player_start() -> None:
    clock = _Clock()
    backend = _Backend(clock, synth_seconds=0.1)
    played: list[bytes] = []

    def player(audio: bytes) -> None:
        played.append(audio)
        clock.advance(0.3)

    tts = VoicePipelineTts(backend, player=player, clock=clock)
    tts.reset_metrics()
    tts.speak_chunks(["Hello there."])

    metrics = tts.last_metrics
    assert played == [b"fake-audio"]
    assert metrics.first_chunk_synth_ms == pytest.approx(100.0)
    # Synthesis starts at t=0; the player is invoked for the first time at
    # t=0.1, so player start is measured from the chunk handoff, not playback.
    assert metrics.player_start_ms == pytest.approx(100.0)
    assert metrics.synth_ms == pytest.approx(100.0)
    assert metrics.playback_ms == pytest.approx(300.0)

    tts.reset_metrics()
    assert tts.last_metrics == TtsStageMetrics()


def test_reply_player_start_uses_play_wav_started_callback(monkeypatch) -> None:
    clock = _Clock(10.0)
    backend = _Backend(clock, synth_seconds=0.1)

    def fake_play_wav(audio, *, stop_event=None, device=None, on_started=None):
        clock.advance(0.05)  # device / stream setup before audio starts
        assert on_started is not None
        on_started()
        clock.advance(0.2)
        return True

    monkeypatch.setattr("openjarvis.speech.voice_io.play_wav", fake_play_wav)
    tts = VoicePipelineTts(backend, clock=clock)
    tts.reset_metrics()
    tts.speak_chunks(["Hello there."])

    metrics = tts.last_metrics
    assert metrics.first_chunk_synth_ms == pytest.approx(100.0)
    # 100 ms synthesis + 50 ms setup before the device was handed the audio.
    assert metrics.player_start_ms == pytest.approx(150.0)
    assert metrics.playback_ms == pytest.approx(250.0)


# ---------------------------------------------------------------------------
# LLM prompt tokens / TTFT
# ---------------------------------------------------------------------------


class _StreamingEngine:
    def __init__(self, tokens: list[str]) -> None:
        self._tokens = tokens
        self.seen_messages: list = []

    async def stream(self, messages, **kwargs):
        self.seen_messages = messages
        for token in self._tokens:
            yield token


def test_local_responder_records_prompt_tokens_and_streaming_ttft() -> None:
    engine = _StreamingEngine(["Par", "is"])
    clock = _SequenceClock([10.0, 10.25])
    responder = LocalResponder(
        engine=engine,
        model="test-model",
        engine_name="ollama",
        clock=clock,
    )

    tokens = list(responder.iter_tokens("capital of France?"))

    assert "".join(tokens) == "Paris"
    metrics = responder.last_generation_metrics
    assert metrics.ttft_ms == pytest.approx(250.0)
    expected = estimate_prompt_tokens(engine.seen_messages)
    assert metrics.prompt_tokens == expected > 0
    assert metrics.prompt_tokens == estimate_prompt_tokens(
        responder._build_messages("capital of France?")  # noqa: SLF001
    )

    responder.reset_metrics()
    assert responder.last_generation_metrics == LlmStageMetrics()


def test_local_responder_non_streaming_fallback_records_generation_wait() -> None:
    class _Engine:
        def generate(self, messages, **kwargs):
            return {"content": "Hello."}

    clock = _SequenceClock([5.0, 5.4])
    responder = LocalResponder(
        engine=_Engine(),
        model="test-model",
        engine_name="ollama",
        clock=clock,
    )

    assert responder("hello?") == "Hello."
    metrics = responder.last_generation_metrics
    assert metrics.prompt_tokens > 0
    assert metrics.ttft_ms == pytest.approx(400.0)


def test_conversation_wrapper_exposes_the_responder_metrics_source() -> None:
    responder = LocalResponder(
        engine=_StreamingEngine(["ok"]),
        model="test-model",
        engine_name="ollama",
    )
    wrapped = wrap_with_conversation_control(responder, on_stop=lambda: None)

    assert wrapped.metrics_source is responder  # type: ignore[attr-defined]
    assert callable(wrapped.stream_into)  # type: ignore[attr-defined]
    spoken: list[list[str]] = []
    assert wrapped.stream_into("hello", on_chunks=spoken.append) == "ok"
    assert responder.last_generation_metrics.prompt_tokens > 0


# ---------------------------------------------------------------------------
# AssistantLoop telemetry records
# ---------------------------------------------------------------------------


def test_turn_record_persists_mission9a_metrics_without_speech(tmp_path) -> None:
    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-9a-turn")
    loop = AssistantLoop(
        manager=SimpleNamespace(),
        listener=SimpleNamespace(),
        supervisor=SimpleNamespace(),
        telemetry=log,
    )
    loop._last_stop_classification = "none"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            capture_speech_onset_s=0.128,
            capture_speech_end_s=0.9,
            capture_trailing_silence_s=0.192,
            prompt_tokens=42,
            llm_ttft_ms=310.0,
            tts_first_chunk_ms=80.0,
            player_start_ms=100.0,
            first_audible_est_ms=140.0,
            transcript_category="successful",
            playback_status="completed",
            transcript="my private spoken sentence",
        )
    )

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert "private" not in raw
    record = json.loads(raw.strip())
    assert record["capture_speech_onset_s"] == 0.128
    assert record["capture_speech_end_s"] == 0.9
    assert record["capture_trailing_silence_s"] == 0.192
    assert record["prompt_tokens"] == 42
    assert record["llm_ttft_ms"] == 310.0
    assert record["tts_first_chunk_ms"] == 80.0
    assert record["player_start_ms"] == 100.0
    assert record["first_audible_est_ms"] == 140.0
    for forbidden in ("transcript", "prompt", "reply", "audio"):
        assert forbidden not in record
    assert set(record) <= SAFE_FIELDS


def test_wake_to_confirmation_and_capture_window_are_recorded(tmp_path) -> None:
    import time

    from openjarvis.speech._wake_supervisor import RecoveryOutcome

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-9a-wake")

    class _Tts:
        def __init__(self) -> None:
            self.spoken: list[str] = []

        def speak_fixed(self, text: str, **kwargs) -> None:
            self.spoken.append(text)

        def wait_until_capturable(self) -> bool:
            return True

    class _Manager:
        def __init__(self) -> None:
            self.tts = _Tts()
            self.last_turn_timing = None

    class _Supervisor:
        def __init__(self) -> None:
            self.calls: list[object] = []

        def run_turn(self, *, token):
            self.calls.append(token)
            return RecoveryOutcome.COMPLETED, "ok"

    manager = _Manager()
    supervisor = _Supervisor()
    loop = AssistantLoop(
        manager=manager,
        listener=SimpleNamespace(),
        supervisor=supervisor,
        telemetry=log,
    )
    token = object()
    loop._wake_detected_at = time.monotonic() - 0.5  # noqa: SLF001
    loop._run_turn(token, confirm=True)  # noqa: SLF001

    records = [
        json.loads(line)
        for line in diagnostics_path(tmp_path)
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    wake_records = [r for r in records if r["event"] == "wake_confirm"]
    assert len(wake_records) == 1
    record = wake_records[0]
    assert record["wake_to_confirm_ms"] >= 500.0
    assert record["wake_to_capture_ms"] >= record["wake_to_confirm_ms"]
    assert set(record) <= SAFE_FIELDS
    assert manager.tts.spoken == ["Yes?"]
    assert supervisor.calls == [token]


def test_conversation_follow_up_does_not_record_wake_timing(tmp_path) -> None:
    from openjarvis.speech._wake_supervisor import RecoveryOutcome

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-9a-follow")

    class _Tts:
        def wait_until_capturable(self) -> bool:
            return True

    class _Manager:
        def __init__(self) -> None:
            self.tts = _Tts()
            self.last_turn_timing = None

    class _Supervisor:
        def run_turn(self, *, token):
            return RecoveryOutcome.COMPLETED, "ok"

    loop = AssistantLoop(
        manager=_Manager(),
        listener=SimpleNamespace(),
        supervisor=_Supervisor(),
        telemetry=log,
    )
    loop._run_turn(object(), confirm=False)  # noqa: SLF001

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert '"wake_confirm"' not in raw


# ---------------------------------------------------------------------------
# Session manager assembly
# ---------------------------------------------------------------------------


class _Transcript:
    def __init__(self, text: str) -> None:
        self.text = text


def test_session_manager_assembles_mission9a_turn_timing() -> None:
    clock = _Clock(100.0)

    class _Audio:
        last_report = CaptureReport(
            frames=30,
            chunk_seconds=0.064,
            speech_detected=True,
            ambient_rms=20.0,
            peak_rms=1200.0,
            threshold=500.0,
            reason=StopDecision.SPEECH_THEN_SILENCE,
            speech_onset_s=0.192,
            speech_end_s=0.896,
            trailing_silence_s=0.192,
        )

        def capture(self, *, max_seconds: float) -> bytes:
            clock.advance(0.05)
            return b"RIFFfake"

    class _Stt:
        def transcribe(self, audio, *, format="wav"):
            clock.advance(0.1)
            return _Transcript("hello")

    class _Tts:
        def __init__(self) -> None:
            self._metrics = TtsStageMetrics()

        def reset_metrics(self) -> None:
            self._metrics = TtsStageMetrics()

        @property
        def last_metrics(self) -> TtsStageMetrics:
            return self._metrics

        def speak_chunks(self, chunks, **kwargs) -> None:
            for _ in chunks:
                clock.advance(0.2)
            self._metrics = TtsStageMetrics(
                synth_ms=90.0,
                playback_ms=200.0,
                synth_status="completed",
                playback_status="completed",
                first_chunk_synth_ms=80.0,
                player_start_ms=100.0,
            )

    class _Responder:
        def __init__(self) -> None:
            self.last_generation_metrics = LlmStageMetrics()

        def reset_metrics(self) -> None:
            self.last_generation_metrics = LlmStageMetrics()

        def stream_into(self, text, *, on_chunks):
            self.last_generation_metrics = LlmStageMetrics(
                prompt_tokens=42, ttft_ms=310.0
            )
            clock.advance(0.04)  # request start -> first chunk handed to TTS
            on_chunks(["Hello there."])
            return "Hello there."

    manager = VoiceSessionManager(
        detector=SimpleNamespace(),
        audio_input=_Audio(),
        stt=_Stt(),
        tts=_Tts(),
        respond=_Responder(),
        clock=clock,
        sleeper=lambda seconds: clock.advance(seconds),
    )
    token = manager.arm()
    assert manager.run_turn(token=token) == "Hello there."

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.capture_speech_onset_s == pytest.approx(0.192)
    assert timing.capture_speech_end_s == pytest.approx(0.896)
    assert timing.capture_trailing_silence_s == pytest.approx(0.192)
    assert timing.prompt_tokens == 42
    assert timing.llm_ttft_ms == pytest.approx(310.0)
    assert timing.tts_first_chunk_ms == pytest.approx(80.0)
    assert timing.player_start_ms == pytest.approx(100.0)
    assert timing.first_audio_ms == pytest.approx(40.0)
    assert timing.first_audible_est_ms == pytest.approx(140.0)

    payload = timing.to_dict()
    assert payload["capture_speech_onset_s"] == 0.192
    assert payload["capture_trailing_silence_s"] == 0.192
    assert payload["prompt_tokens"] == 42
    assert payload["llm_ttft_ms"] == 310.0
    assert payload["tts_first_chunk_ms"] == 80.0
    assert payload["player_start_ms"] == 100.0
    assert payload["first_audible_est_ms"] == 140.0
    assert "transcript" not in payload
    assert "hello" not in json.dumps(payload)
