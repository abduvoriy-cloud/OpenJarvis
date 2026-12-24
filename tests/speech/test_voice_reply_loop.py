"""Mission 8.1: focused mocked tests for the voice reply and playback loop.

Everything here is fake-injected: no microphone, no PortAudio output stream, no
Kokoro model and no network. The tests pin the ten required behaviours of the
reply path through the existing :class:`VoicePipelineTts` and
:class:`VoiceSessionManager`:

1. synthesis success
2. playback success (completion awaited)
3. synthesis failure
4. playback failure
5. missing output device
6. empty assistant response
7. duplicate-playback prevention (including streamed-batch barge-in)
8. real synthesis/playback telemetry
9. follow-up routing without a second wake
10. spoken stop returning to wake standby in always-ready mode

Mocked players prove wiring and accounting only; they are not evidence of
audible hardware playback.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from openjarvis.speech._assistant_loop import (
    AssistantLoop,
    wrap_with_conversation_control,
)
from openjarvis.speech._conversation import ConversationLimits, ConversationWindow
from openjarvis.speech._voice_pipeline import HalfDuplexController, VoicePipelineTts
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._voice_telemetry import (
    VoiceDiagnosticsLog,
    diagnostics_path,
)
from openjarvis.speech._wake_supervisor import SupervisorConfig, WakeSupervisor


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeClock:
    def __init__(self, start: float = 10.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakeBackend:
    backend_id = "fake-kokoro"

    def __init__(self, *, clock=None, synth_seconds: float = 0.0, error=None) -> None:
        self.clock = clock
        self.synth_seconds = synth_seconds
        self.error = error
        self.calls: list[str] = []

    def synthesize(self, text: str, **kwargs):
        self.calls.append(text)
        if self.clock is not None and self.synth_seconds:
            self.clock.advance(self.synth_seconds)
        if self.error is not None:
            raise self.error

        class Result:
            audio = b"RIFF" + text.encode("utf-8")

        return Result()


class FakeAudio:
    last_report = None

    def __init__(self, audio: bytes = b"RIFFcaptured") -> None:
        self.audio = audio
        self.calls = 0

    def capture(self, *, max_seconds: float) -> bytes:
        self.calls += 1
        return self.audio


class FakeStt:
    def __init__(self, text: str = "what time is it") -> None:
        self.text = text
        self.calls = 0

    def transcribe(self, audio, *, format: str = "wav"):
        self.calls += 1
        return SimpleNamespace(text=self.text)


class RecordingTts:
    def __init__(self) -> None:
        self.spoken: list[str] = []

    def speak(self, text: str) -> None:
        self.spoken.append(text)


class QueueStt:
    def __init__(self, texts) -> None:
        self.texts = list(texts)

    def transcribe(self, audio, *, format: str = "wav"):
        return SimpleNamespace(text=self.texts.pop(0) if self.texts else "")


class FakeListener:
    audio_gaps = 0

    def __init__(self, detections: int = 1) -> None:
        self.remaining = detections
        self.served = 0
        self.calls = 0
        self.closed = 0

    def prepare(self) -> None:
        return None

    def listen_until_detection(self, *, should_continue):
        self.calls += 1
        if not should_continue() or self.remaining <= 0:
            return None
        self.remaining -= 1
        self.served += 1
        return SimpleNamespace(score=0.95)

    def close(self) -> None:
        self.closed += 1


def _session(
    *,
    tts,
    respond,
    audio=None,
    stt=None,
    clock=None,
    events=None,
) -> VoiceSessionManager:
    kwargs = {}
    if clock is not None:
        kwargs["clock"] = clock
    return VoiceSessionManager(
        detector=None,
        audio_input=audio or FakeAudio(),
        stt=stt or FakeStt(),
        tts=tts,
        respond=respond,
        config=VoiceSessionConfig(cooldown_seconds=0.0, max_capture_seconds=1.0),
        sleeper=lambda seconds: None,
        on_event=(lambda kind, message: events.append((kind, message)))
        if events is not None
        else None,
        **kwargs,
    )


def _record_in_telemetry(tmp_path, timing):
    log = VoiceDiagnosticsLog(
        directory=tmp_path, session_id="m8-1", clock=lambda: 2000.0
    )
    loop = AssistantLoop(
        manager=SimpleNamespace(),
        listener=SimpleNamespace(),
        supervisor=SimpleNamespace(),
        telemetry=log,
    )
    loop._last_stop_classification = "none"  # noqa: SLF001
    loop._record_turn(timing)  # noqa: SLF001
    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    record = json.loads(raw.strip().splitlines()[-1])
    return raw, record


# ---------------------------------------------------------------------------
# 1. Synthesis success
# ---------------------------------------------------------------------------


def test_01_synthesis_success_produces_audio_for_playback():
    clock = FakeClock()
    backend = FakeBackend(clock=clock, synth_seconds=0.1)
    played: list[bytes] = []

    def player(audio: bytes) -> None:
        played.append(audio)
        clock.advance(0.25)

    tts = VoicePipelineTts(backend, player=player, clock=clock)
    manager = _session(tts=tts, respond=lambda text: "Hello there.", clock=clock)
    token = manager.arm()

    reply = manager.run_turn(token=token)

    assert reply == "Hello there."
    assert backend.calls == ["Hello there."]
    assert played == [b"RIFFHello there."]
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == ""
    assert timing.playback_status == "completed"
    metrics = tts.last_metrics
    assert metrics.synth_status == "completed"
    assert metrics.playback_status == "completed"
    assert metrics.synth_ms == pytest.approx(100.0)
    assert metrics.playback_ms == pytest.approx(250.0)
    assert metrics.first_chunk_synth_ms == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# 2. Playback success
# ---------------------------------------------------------------------------


def test_02_playback_success_is_awaited_and_reported_completed():
    clock = FakeClock()
    backend = FakeBackend(clock=clock, synth_seconds=0.05)
    state = {"finished": False}
    played: list[bytes] = []

    def player(audio: bytes) -> None:
        played.append(audio)
        clock.advance(0.20)
        state["finished"] = True

    tts = VoicePipelineTts(backend, player=player, clock=clock)
    tts.reset_metrics()

    tts.speak_chunks(["Ready."])

    # The call returned only after the synchronous player finished.
    assert state["finished"] is True
    assert played == [b"RIFFReady."]
    assert tts.stop_requested is False
    metrics = tts.last_metrics
    assert metrics.synth_status == "completed"
    assert metrics.playback_status == "completed"
    assert metrics.playback_ms == pytest.approx(200.0)


# ---------------------------------------------------------------------------
# 3. Synthesis failure
# ---------------------------------------------------------------------------


def test_03_synthesis_failure_is_reported_as_synth_and_never_plays():
    clock = FakeClock()
    backend = FakeBackend(
        clock=clock,
        synth_seconds=0.05,
        error=RuntimeError("SECRET backend detail"),
    )
    played: list[bytes] = []
    tts = VoicePipelineTts(backend, player=played.append, clock=clock)
    tts.reset_metrics()

    with pytest.raises(RuntimeError, match="all TTS backends failed"):
        tts.speak_chunks(["Hello."])

    assert played == []
    metrics = tts.last_metrics
    assert metrics.synth_status == "failed"
    assert metrics.playback_status == "skipped"
    assert metrics.synth_ms == pytest.approx(50.0)
    assert tts.last_error_stage == "synth"


# ---------------------------------------------------------------------------
# 4. Playback failure
# ---------------------------------------------------------------------------


def test_04_playback_failure_is_reported_as_playback_and_releases_interlock():
    clock = FakeClock()
    backend = FakeBackend(clock=clock, synth_seconds=0.05)
    controller = HalfDuplexController(clock=clock, tail_seconds=0.0)

    def player(audio: bytes) -> None:
        clock.advance(0.02)
        raise OSError("speaker disconnected")

    tts = VoicePipelineTts(
        backend, half_duplex=controller, player=player, clock=clock
    )
    tts.reset_metrics()

    with pytest.raises(OSError, match="speaker disconnected"):
        tts.speak_chunks(["Hello."])

    metrics = tts.last_metrics
    assert metrics.synth_status == "completed"
    assert metrics.playback_status == "failed"
    assert metrics.playback_ms == pytest.approx(20.0)
    assert tts.last_error_stage == "playback"
    assert controller.is_speaking is False


# ---------------------------------------------------------------------------
# 5. Missing output device
# ---------------------------------------------------------------------------


def test_05_missing_output_device_fails_visibly_and_keeps_device_selection(
    monkeypatch, tmp_path
):
    clock = FakeClock()
    backend = FakeBackend(clock=clock, synth_seconds=0.05)
    play_calls: list[dict] = []

    def missing_device_play_wav(audio, **kwargs):
        play_calls.append(dict(kwargs))
        raise OSError("No output device matching 'missing-speaker'")

    monkeypatch.setattr(
        "openjarvis.speech.voice_io.play_wav", missing_device_play_wav
    )
    tts = VoicePipelineTts(
        backend, output_device="missing-speaker", clock=clock
    )
    events: list[tuple[str, str]] = []
    manager = _session(
        tts=tts,
        respond=lambda text: "Hello.",
        stt=FakeStt("private question"),
        clock=clock,
        events=events,
    )
    token = manager.arm()

    with pytest.raises(OSError, match="No output device"):
        manager.run_turn(token=token)

    assert len(play_calls) == 1
    assert play_calls[0]["device"] == "missing-speaker"
    assert play_calls[0]["stop_event"] is not None
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == "tts"
    assert timing.tts_error_stage == "playback"
    assert timing.playback_status == "failed"
    assert ("playback", "failed") in events
    assert manager.state is WakeState.ERROR

    raw, record = _record_in_telemetry(tmp_path, timing)
    assert record["tts_status"] == "failed"
    assert record["playback_status"] == "failed"
    assert record["tts_error_stage"] == "playback"
    assert "private question" not in raw
    assert "No output device" not in raw


# ---------------------------------------------------------------------------
# 6. Empty assistant response
# ---------------------------------------------------------------------------


def test_06_empty_assistant_response_skips_tts_and_playback():
    backend = FakeBackend()
    played: list[bytes] = []
    tts = VoicePipelineTts(backend, player=played.append)
    events: list[tuple[str, str]] = []
    manager = _session(tts=tts, respond=lambda text: "", events=events)
    token = manager.arm()

    assert manager.run_turn(token=token) == ""

    assert played == []
    assert backend.calls == []
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == ""
    assert timing.playback_status == "skipped"
    assert timing.tts_ms == 0.0
    assert timing.first_audio_ms == 0.0
    assert not any(kind == "playback" for kind, _ in events)
    assert not any(kind == "tts" for kind, _ in events)
    metrics = tts.last_metrics
    assert metrics.synth_status == "skipped"
    assert metrics.playback_status == "skipped"
    assert manager.state is WakeState.ARMED


# ---------------------------------------------------------------------------
# 7. Duplicate-playback prevention and streamed-batch stop
# ---------------------------------------------------------------------------


def test_07_streamed_batches_are_played_once_each_without_duplication():
    backend = FakeBackend()
    played: list[bytes] = []
    tts = VoicePipelineTts(backend, player=played.append)

    class StreamingResponder:
        def stream_into(self, text, *, on_chunks):
            on_chunks(["First sentence."])
            on_chunks(["Second sentence."])
            return "First sentence. Second sentence."

    manager = _session(tts=tts, respond=StreamingResponder())
    token = manager.arm()

    reply = manager.run_turn(token=token)

    assert reply == "First sentence. Second sentence."
    assert backend.calls == ["First sentence.", "Second sentence."]
    assert played == [b"RIFFFirst sentence.", b"RIFFSecond sentence."]
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.playback_status == "completed"


def test_07b_barge_in_in_first_streamed_batch_stops_the_whole_reply():
    """Regression: the next batch's speech window must not clear the stop."""
    backend = FakeBackend()
    played: list[bytes] = []
    holder: dict[str, VoicePipelineTts] = {}

    def player(audio: bytes) -> None:
        played.append(audio)
        if len(played) == 1:
            assert holder["tts"].request_stop(reason="barge-in") is True

    tts = VoicePipelineTts(backend, player=player)
    holder["tts"] = tts
    batches: list[str] = []

    class StreamingResponder:
        def stream_into(self, text, *, on_chunks):
            batches.append("first")
            on_chunks(["First sentence."])
            batches.append("second")
            on_chunks(["Second sentence."])
            return "First sentence. Second sentence."

    events: list[tuple[str, str]] = []
    manager = _session(
        tts=tts, respond=StreamingResponder(), events=events
    )
    token = manager.arm()

    assert manager.run_turn(token=token) == ""

    assert batches == ["first"]
    assert backend.calls == ["First sentence."]
    assert played == [b"RIFFFirst sentence."]
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.cancelled is True
    assert timing.playback_status == "interrupted"
    assert timing.tts_error_stage == ""
    assert tts.last_metrics.playback_status == "interrupted"
    assert tts.stop_requested is False  # cleared on the way out
    assert ("playback", "interrupted") in events
    assert manager.state is WakeState.ARMED


# ---------------------------------------------------------------------------
# 8. Telemetry
# ---------------------------------------------------------------------------


def test_08_turn_telemetry_reports_real_synth_and_playback_durations(
    tmp_path,
):
    clock = FakeClock()
    backend = FakeBackend(clock=clock, synth_seconds=0.1)
    played: list[bytes] = []

    def player(audio: bytes) -> None:
        played.append(audio)
        clock.advance(0.3)

    def respond(text: str) -> str:
        clock.advance(0.05)
        return "private answer"

    tts = VoicePipelineTts(backend, player=player, clock=clock)
    manager = _session(
        tts=tts,
        respond=respond,
        stt=FakeStt("private question"),
        clock=clock,
    )
    token = manager.arm()

    assert manager.run_turn(token=token) == "private answer"
    timing = manager.last_turn_timing
    assert timing is not None
    raw, record = _record_in_telemetry(tmp_path, timing)

    assert played == [b"RIFFprivate answer"]
    assert record["event"] == "turn"
    assert record["tts_status"] == "completed"
    assert record["playback_status"] == "completed"
    assert record["synth_ms"] == pytest.approx(100.0)
    assert record["playback_ms"] == pytest.approx(300.0)
    assert record["tts_first_chunk_ms"] == pytest.approx(100.0)
    assert record["player_start_ms"] == pytest.approx(100.0)
    assert record["first_audio_ms"] == pytest.approx(50.0)
    assert record["first_audible_est_ms"] == pytest.approx(150.0)
    assert "private question" not in raw
    assert "private answer" not in raw


# ---------------------------------------------------------------------------
# 9. Follow-up routing
# ---------------------------------------------------------------------------


def _build_loop(transcripts, *, stop_ends_session=False, limits=None):
    events: list[tuple[str, str]] = []
    spoken: list[str] = []
    responded: list[str] = []
    tts = RecordingTts()
    stop_report: list[bool] = []
    exit_report: list[bool] = []

    def base_respond(text: str) -> str:
        responded.append(text)
        return f"answer to {text}"

    wrapped = wrap_with_conversation_control(
        base_respond,
        on_stop=lambda: stop_report.append(True),
        on_exit=lambda: exit_report.append(True),
    )
    manager = VoiceSessionManager(
        detector=None,
        audio_input=FakeAudio(),
        stt=QueueStt(transcripts),
        tts=tts,
        respond=wrapped,
        config=VoiceSessionConfig(cooldown_seconds=0.0, max_capture_seconds=1.0),
        sleeper=lambda seconds: None,
        on_event=lambda kind, message: events.append((kind, message)),
    )
    supervisor = WakeSupervisor(
        manager=manager,
        config=SupervisorConfig(max_attempts_per_turn=1),
        sleeper=lambda seconds: None,
    )
    listener = FakeListener(detections=1)
    window = ConversationWindow(
        limits or ConversationLimits(max_turns=2, max_silent_turns=2)
    )
    loop = AssistantLoop(
        manager=manager,
        listener=listener,
        supervisor=supervisor,
        confirm="",
        stop_requested=lambda: False,
        on_event=lambda kind, message: events.append((kind, message)),
        stop_word_source=stop_report,
        conversation=window,
        exit_word_source=exit_report,
        stop_ends_session=stop_ends_session,
    )
    loop.arm()
    return SimpleNamespace(
        manager=manager,
        listener=listener,
        loop=loop,
        spoken=tts.spoken,
        responded=responded,
        events=events,
        window=window,
    )


def test_09_follow_up_turn_is_routed_to_assistant_without_second_wake():
    rig = _build_loop(
        ["first question", "follow-up question"],
        limits=ConversationLimits(max_turns=1, max_silent_turns=2),
    )

    rig.loop.run()

    assert rig.responded == ["first question", "follow-up question"]
    assert rig.spoken == [
        "answer to first question",
        "answer to follow-up question",
    ]
    # One wake opened the conversation; the follow-up was captured directly.
    assert rig.listener.served == 1
    assert rig.listener.remaining == 0
    assert any(kind == "conversation" for kind, _ in rig.events)
    assert rig.manager.state is WakeState.ARMED


# ---------------------------------------------------------------------------
# 10. Stop to standby
# ---------------------------------------------------------------------------


def test_10_spoken_stop_in_always_ready_mode_returns_to_standby():
    rig = _build_loop(
        ["first question", "stop"],
        stop_ends_session=False,
        limits=ConversationLimits(max_turns=3, max_silent_turns=2),
    )

    stats = rig.loop.run()

    assert stats.stop_commands == 1
    assert stats.exit_commands == 0
    assert rig.responded == ["first question"]
    assert rig.spoken == ["answer to first question"]
    assert (
        "stop",
        "stop word recognised; returning to wake standby",
    ) in rig.events
    assert ("standby", "exit") not in rig.events
    assert not any(kind == "disarmed" for kind, _ in rig.events)
    assert rig.manager.token is not None
    assert rig.manager.state is WakeState.ARMED
