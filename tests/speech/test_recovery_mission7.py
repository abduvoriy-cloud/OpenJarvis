"""Mission 7 recovery regression tests (SIMULATED hardware only).

Every microphone, STT, TTS, LLM and listener edge in this file is a fake: no
audio device is opened and no model is loaded. These tests prove the recovery
policy, state cleanup, bounded retry and privacy invariants in software.
Physical wake-word/transcript/speaker acceptance still requires the user at
the machine.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.speech._assistant_loop import AssistantLoop
from openjarvis.speech._audio_device import microphone_guard
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._voice_telemetry import VoiceDiagnosticsLog
from openjarvis.speech._wake_listener import ListenerUnavailable
from openjarvis.speech._wake_runtime import (
    WakeSessionRuntime,
    read_session_state,
)
from openjarvis.speech._wake_supervisor import (
    RecoveryOutcome,
    SupervisorConfig,
    WakeSupervisor,
)
from openjarvis.speech._wake_word import DetectionResult


# ---------------------------------------------------------------------------
# Simulated edges
# ---------------------------------------------------------------------------


class QuietDetector:
    def process(self, frame):
        return DetectionResult(detected=False, score=0.0, threshold=0.5)

    def close(self) -> None:
        pass


class Parts:
    def __init__(self) -> None:
        self.capture_calls = 0
        self.capture_errors: list[BaseException] = []
        self.stt_calls = 0
        self.stt_errors: list[BaseException] = []
        self.stt_text = "hello"
        self.respond_calls = 0
        self.respond_errors: list[BaseException] = []
        self.reply = "answer"
        self.tts_errors: list[BaseException] = []
        self.tts_error_stage = ""
        self.spoken: list[str] = []
        #: Supervisor backoff sleeps only; empty means nothing was retried.
        self.backoffs: list[float] = []

    def respond(self, text: str) -> str:
        self.respond_calls += 1
        if self.respond_errors:
            raise self.respond_errors.pop(0)
        return self.reply


class ScriptedAudio:
    def __init__(self, parts: Parts) -> None:
        self._parts = parts

    def capture(self, *, max_seconds: float) -> bytes:
        self._parts.capture_calls += 1
        if self._parts.capture_errors:
            raise self._parts.capture_errors.pop(0)
        return b"RIFF-simulated"


class ScriptedStt:
    def __init__(self, parts: Parts) -> None:
        self._parts = parts

    def transcribe(self, audio, *, format="wav"):  # noqa: A002
        self._parts.stt_calls += 1
        if self._parts.stt_errors:
            exc = self._parts.stt_errors.pop(0)
            self.last_error_category = (
                "timeout" if isinstance(exc, TimeoutError) else "inference"
            )
            raise exc
        self.last_error_category = ""
        return SimpleNamespace(text=self._parts.stt_text)


class ScriptedTts:
    def __init__(self, parts: Parts) -> None:
        self._parts = parts
        self.last_error_stage = ""
        self._stop = False

    @property
    def stop_requested(self) -> bool:
        return self._stop

    def clear_stop(self) -> None:
        self._stop = False

    def speak(self, text: str) -> None:
        if self._parts.tts_errors:
            exc = self._parts.tts_errors.pop(0)
            self.last_error_stage = self._parts.tts_error_stage
            raise exc
        self.last_error_stage = ""
        self._parts.spoken.append(text)

    def wait_until_capturable(self, timeout=None) -> bool:
        return True


class ChunkThenFailResponder:
    """Speaks one streamed sentence, then the engine dies mid-reply."""

    def __init__(self, parts: Parts) -> None:
        self._parts = parts

    def __call__(self, text: str) -> str:
        return self._parts.respond(text)

    def stream_into(self, text: str, *, on_chunks) -> str:
        self._parts.respond_calls += 1
        on_chunks(["First part spoken."])
        raise self._parts.respond_errors.pop(0)


class StoppingTts(ScriptedTts):
    """Playback that reports a barge-in stop while speaking."""

    def speak(self, text: str) -> None:
        self._parts.spoken.append(text)
        self._stop = True


class ScriptedListener:
    def __init__(
        self,
        *,
        detections: int = 0,
        prepare_error: BaseException | None = None,
        listen_error: BaseException | None = None,
    ) -> None:
        self.remaining = detections
        self.prepare_error = prepare_error
        self.listen_error = listen_error
        self.prepared = 0
        self.closed = 0
        self.audio_gaps = 0
        self.peak_score = 0.0

    def prepare(self) -> None:
        self.prepared += 1
        if self.prepare_error is not None:
            raise self.prepare_error

    def listen_until_detection(self, *, should_continue, on_frame=None):
        if not should_continue():
            return None
        if self.listen_error is not None:
            raise self.listen_error
        if self.remaining <= 0:
            return None
        self.remaining -= 1
        return DetectionResult(detected=True, score=0.9, threshold=0.5)

    def close(self) -> None:
        self.closed += 1


def build_manager(parts: Parts, *, responder=None, tts=None) -> VoiceSessionManager:
    return VoiceSessionManager(
        detector=QuietDetector(),
        audio_input=ScriptedAudio(parts),
        stt=ScriptedStt(parts),
        tts=tts if tts is not None else ScriptedTts(parts),
        respond=responder if responder is not None else parts.respond,
        config=VoiceSessionConfig(cooldown_seconds=0.0),
        sleeper=lambda seconds: None,
    )


def build_supervisor(manager, parts: Parts, **kwargs) -> WakeSupervisor:
    options = dict(
        manager=manager,
        config=SupervisorConfig(
            max_attempts_per_turn=2, max_consecutive_failures=3
        ),
        sleeper=parts.backoffs.append,
    )
    options.update(kwargs)
    return WakeSupervisor(**options)


def build_loop(
    parts: Parts,
    listener,
    *,
    confirm: str = "",
    events=None,
    tts=None,
    responder=None,
):
    manager = build_manager(parts, tts=tts, responder=responder)
    supervisor = build_supervisor(manager, parts)
    loop = AssistantLoop(
        manager=manager,
        listener=listener,
        supervisor=supervisor,
        confirm=confirm,
        stop_requested=lambda: False,
        on_event=(lambda kind, message: events.append((kind, message)))
        if events is not None
        else None,
    )
    return loop, manager


# ---------------------------------------------------------------------------
# Failure recovery at the session/supervisor seam
# ---------------------------------------------------------------------------


def test_stt_timeout_recovers_without_recapturing_or_retrying() -> None:
    parts = Parts()
    parts.stt_errors.append(TimeoutError("recogniser timed out"))
    manager = build_manager(parts)
    token = manager.arm()
    supervisor = build_supervisor(manager, parts)

    outcome, text = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.REJECTED
    assert "timed out" in text
    assert parts.capture_calls == 1, "re-ran capture after the audio was consumed"
    assert parts.stt_calls == 1
    assert parts.respond_calls == 0, "sent an empty/failed transcript to the LLM"
    assert parts.backoffs == [], "retried the whole turn after STT failed"
    assert manager.state is WakeState.ARMED
    assert manager.token is token, "recovery minted a new session"
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == "stt"
    assert timing.stt_error_category == "timeout"

    outcome, text = supervisor.run_turn(token=token)
    assert outcome is RecoveryOutcome.COMPLETED
    assert text == "answer"
    assert parts.capture_calls == 2
    assert supervisor.status().consecutive_failures == 0


def test_repeated_stt_timeouts_disarm_with_one_capture_each() -> None:
    parts = Parts()
    parts.stt_errors.extend(TimeoutError("timed out") for _ in range(3))
    manager = build_manager(parts)
    token = manager.arm()
    supervisor = build_supervisor(manager, parts)

    outcomes = [supervisor.run_turn(token=token)[0] for _ in range(3)]

    assert outcomes == [
        RecoveryOutcome.REJECTED,
        RecoveryOutcome.REJECTED,
        RecoveryOutcome.DISARMED,
    ]
    assert parts.capture_calls == 3, "a retry silently reopened the microphone"
    assert parts.backoffs == []
    assert manager.state is WakeState.DISARMED
    assert manager.token is None


def test_transient_type_error_in_stt_is_not_retried() -> None:
    """OSError is transient at capture but must not replay a consumed audio."""
    parts = Parts()
    parts.stt_errors.append(OSError("decoder io hiccup"))
    manager = build_manager(parts)
    token = manager.arm()
    supervisor = build_supervisor(manager, parts)

    outcome, _ = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.REJECTED
    assert parts.capture_calls == 1
    assert parts.backoffs == []
    assert manager.state is WakeState.ARMED
    assert manager.token is token


@pytest.mark.parametrize(
    "error",
    [TimeoutError("engine timed out"), RuntimeError("engine unavailable")],
    ids=["llm_timeout", "engine_failure"],
)
def test_llm_failure_recovers_then_next_turn_succeeds(error) -> None:
    parts = Parts()
    parts.respond_errors.append(error)
    manager = build_manager(parts)
    token = manager.arm()
    supervisor = build_supervisor(manager, parts)

    outcome, _ = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.REJECTED
    assert parts.capture_calls == 1, "re-recorded the question after LLM failed"
    assert parts.respond_calls == 1
    assert parts.backoffs == [], "re-asked the engine by replaying the turn"
    assert manager.state is WakeState.ARMED
    assert manager.token is token
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == "assistant"
    assert timing.playback_status == "skipped"

    outcome, text = supervisor.run_turn(token=token)
    assert outcome is RecoveryOutcome.COMPLETED
    assert text == "answer"
    assert parts.respond_calls == 2
    assert supervisor.status().consecutive_failures == 0


def test_llm_failure_after_first_chunk_is_attributed_to_assistant_not_tts() -> None:
    parts = Parts()
    parts.respond_errors.append(TimeoutError("stream stalled after one sentence"))
    responder = ChunkThenFailResponder(parts)
    manager = build_manager(parts, responder=responder)
    token = manager.arm()
    supervisor = build_supervisor(manager, parts)

    outcome, _ = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.REJECTED
    assert parts.spoken == ["First part spoken."]
    assert parts.capture_calls == 1
    assert parts.respond_calls == 1
    assert parts.backoffs == [], "retried a partially spoken reply"
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == "assistant", "LLM failure was blamed on TTS"
    assert timing.tts_error_stage == ""
    assert manager.state is WakeState.ARMED
    assert manager.token is token


@pytest.mark.parametrize("stage", ["synth", "playback"])
def test_tts_failure_recovers_without_recapturing(stage: str) -> None:
    parts = Parts()
    parts.tts_errors.append(RuntimeError("speaker failed"))
    parts.tts_error_stage = stage
    manager = build_manager(parts)
    token = manager.arm()
    supervisor = build_supervisor(manager, parts)

    outcome, _ = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.REJECTED
    assert parts.capture_calls == 1, "re-recorded the question after TTS failed"
    assert parts.respond_calls == 1
    assert parts.backoffs == []
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == "tts"
    assert timing.tts_error_stage == stage
    assert timing.playback_status == "failed"
    assert manager.state is WakeState.ARMED
    assert manager.token is token

    outcome, text = supervisor.run_turn(token=token)
    assert outcome is RecoveryOutcome.COMPLETED
    assert text == "answer"
    assert parts.spoken == ["answer"]
    assert supervisor.status().consecutive_failures == 0


# ---------------------------------------------------------------------------
# Listener / microphone failure and cleanup
# ---------------------------------------------------------------------------


def test_listener_prepare_failure_stops_cleanly_and_rearms() -> None:
    parts = Parts()
    events: list[tuple[str, str]] = []
    listener = ScriptedListener(
        prepare_error=ListenerUnavailable("detector model missing")
    )
    loop, manager = build_loop(parts, listener, events=events)
    loop.arm()

    stats = loop.run()

    assert stats.last_error == "detector model missing"
    assert any(kind == "failed" for kind, _ in events)
    assert any(kind == "stopped" for kind, _ in events)
    assert listener.closed == 1
    assert manager.state is WakeState.DISARMED
    assert manager.token is None
    assert not loop._stop_hit  # noqa: SLF001

    # A fresh explicit arm works once the listener is available again.
    healthy = ScriptedListener(detections=1)
    loop2, manager2 = build_loop(Parts(), healthy)
    loop2.arm()
    stats2 = loop2.run()
    assert stats2.wakes == 1
    assert stats2.turns_completed == 1


def test_occupied_microphone_stops_cleanly_without_leaking_ownership() -> None:
    parts = Parts()
    events: list[tuple[str, str]] = []
    listener = ScriptedListener(
        listen_error=ListenerUnavailable(
            "microphone is in use by 'push-to-talk'"
        )
    )
    loop, manager = build_loop(parts, listener, events=events)
    loop.arm()

    stats = loop.run()

    assert "in use" in stats.last_error
    assert any(kind == "failed" for kind, _ in events)
    assert listener.closed == 1
    assert manager.state is WakeState.DISARMED
    assert manager.token is None
    assert microphone_guard.owner is None


def test_unexpected_listener_exception_disarms_and_closes() -> None:
    parts = Parts()
    events: list[tuple[str, str]] = []
    listener = ScriptedListener(listen_error=RuntimeError("portaudio exploded"))
    loop, manager = build_loop(parts, listener, events=events)
    loop.arm()
    assert manager.token is not None

    with pytest.raises(RuntimeError):
        loop.run()

    assert manager.state is WakeState.DISARMED
    assert manager.token is None, "unexpected crash leaked a live token"
    assert listener.closed == 1
    assert ("stopped", "listener closed") in events


def test_failed_confirmation_does_not_cost_the_turn() -> None:
    class FailingConfirmTts:
        def __init__(self) -> None:
            self.fail = True
            self.spoken: list[str] = []

        def speak(self, text: str) -> None:
            if self.fail:
                self.fail = False
                raise RuntimeError("speaker busy")
            self.spoken.append(text)

        def wait_until_capturable(self, timeout=None) -> bool:
            return True

    parts = Parts()
    events: list[tuple[str, str]] = []
    tts = FailingConfirmTts()
    loop, manager = build_loop(
        parts,
        ScriptedListener(detections=1),
        confirm="Yes?",
        events=events,
        tts=tts,
    )
    loop.arm()

    stats = loop.run()

    assert stats.turns_completed == 1
    assert stats.failures == 0
    assert tts.spoken == ["answer"]
    warnings = [m for kind, m in events if kind == "warning"]
    assert warnings and warnings[0].startswith("confirmation failed:")
    assert manager.token is not None


def test_interruption_during_response_returns_to_standby_without_failure() -> None:
    parts = Parts()
    events: list[tuple[str, str]] = []
    loop, manager = build_loop(
        parts,
        ScriptedListener(detections=1),
        events=events,
        tts=StoppingTts(parts),
    )
    loop.arm()
    token = manager.token

    stats = loop.run()

    assert stats.failures == 0
    assert stats.turns_completed == 0
    assert parts.spoken == ["answer"]
    assert ("interrupted", "playback interrupted") in events
    assert manager.state is WakeState.ARMED
    assert manager.token is token


# ---------------------------------------------------------------------------
# Multiple consecutive turns with a failure in the middle
# ---------------------------------------------------------------------------


def test_three_wakes_with_a_recovered_failure_in_the_middle() -> None:
    parts = Parts()
    parts.stt_errors.append(TimeoutError("stt timed out"))
    events: list[tuple[str, str]] = []
    loop, manager = build_loop(
        parts, ScriptedListener(detections=3), events=events
    )
    loop.arm()
    token = manager.token

    stats = loop.run()

    assert stats.wakes == 3
    assert stats.turns_completed == 2
    assert stats.failures == 1
    assert parts.capture_calls == 3, "failed turn re-recorded the same question"
    assert parts.stt_calls == 3
    assert parts.respond_calls == 2
    assert parts.spoken == ["answer", "answer"]
    assert parts.backoffs == []
    assert any(kind == "failed" for kind, _ in events)
    assert manager.state is WakeState.ARMED
    assert manager.token is token
    assert loop._stop_hit is False  # noqa: SLF001


# ---------------------------------------------------------------------------
# Privacy-safe telemetry / persisted status
# ---------------------------------------------------------------------------


def test_telemetry_log_omits_transcript_and_exception_text(tmp_path) -> None:
    parts = Parts()
    parts.stt_text = "my secret question"
    parts.respond_errors.append(
        RuntimeError("engine failed on my secret question")
    )
    telemetry = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess")
    loop, _ = build_loop(parts, ScriptedListener(detections=2))
    loop._telemetry = telemetry  # noqa: SLF001 - attach the real sink
    loop.arm()

    stats = loop.run()

    assert stats.turns_completed == 1
    assert stats.failures == 1
    raw = telemetry.path.read_text(encoding="utf-8")
    assert "secret" not in raw
    assert "my secret question" not in raw
    assert '"error_stage":"assistant"' in raw
    assert '"event":"session_end"' in raw


def test_persisted_failure_status_drops_exception_detail(tmp_path) -> None:
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        start_heartbeat=False,
        session_id="sess-1",
        pid=4242,
    )
    runtime.start()
    runtime.apply_event("failed", "RuntimeError: my secret words")
    stored = read_session_state(tmp_path)
    assert stored is not None
    assert stored["last_error"] == "RuntimeError"
    assert "secret" not in (tmp_path / "wake-session.json").read_text(
        encoding="utf-8"
    )

    runtime.apply_event(
        "disarmed", "transcription failed: TimeoutError: more secret words"
    )
    stored = read_session_state(tmp_path)
    assert stored["last_error"] == "transcription failed"
    assert "secret" not in (tmp_path / "wake-session.json").read_text(
        encoding="utf-8"
    )
    runtime.finish(reason="user stop")
    assert not (tmp_path / "wake-session.lock").exists()
