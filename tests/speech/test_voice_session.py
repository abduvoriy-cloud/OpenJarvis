"""State-machine tests for :class:`VoiceSessionManager`.

Every dependency is a fake. No test opens a microphone, starts a thread, or
sleeps in real time (clock and sleeper are injected).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from openjarvis.speech._voice_session import (
    ALLOWED_TRANSITIONS,
    InvalidTransition,
    NotArmedError,
    SessionToken,
    StaleSessionError,
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_word import DetectionResult

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


@dataclass
class FakeDetector:
    """Returns whatever the test queues; records frames it was given."""

    results: list[bool] = field(default_factory=list)
    error: Exception | None = None
    frames: list[object] = field(default_factory=list)

    def process(self, frame):  # noqa: ANN001 - protocol shape
        self.frames.append(frame)
        if self.error is not None:
            raise self.error
        detected = self.results.pop(0) if self.results else False
        return DetectionResult(
            detected=detected,
            score=0.9 if detected else 0.0,
            threshold=0.5,
        )


@dataclass
class FakeAudio:
    """Capture source that records calls and can fail or be cancelled."""

    audio: bytes = b"RIFFfake"
    error: Exception | None = None
    calls: list[float] = field(default_factory=list)
    on_capture: object = None

    def capture(self, *, max_seconds: float) -> bytes:
        self.calls.append(max_seconds)
        if self.on_capture is not None:
            self.on_capture()
        if self.error is not None:
            raise self.error
        return self.audio


@dataclass
class FakeStt:
    text: str = "hello there"
    error: Exception | None = None
    received: list[bytes] = field(default_factory=list)

    def transcribe(self, audio, *, format="wav"):  # noqa: ANN001, A002
        self.received.append(audio)
        if self.error is not None:
            raise self.error
        return _Transcript(self.text)


@dataclass
class _Transcript:
    text: str


@dataclass
class FakeTts:
    error: Exception | None = None
    spoken: list[str] = field(default_factory=list)

    def speak(self, text: str) -> None:
        self.spoken.append(text)
        if self.error is not None:
            raise self.error


class FakeClock:
    """Deterministic monotonic clock."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeSleeper:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.sleeps: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.clock.advance(seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def sleeper(clock: FakeClock) -> FakeSleeper:
    return FakeSleeper(clock)


@pytest.fixture
def parts():
    return {
        "detector": FakeDetector(),
        "audio": FakeAudio(),
        "stt": FakeStt(),
        "tts": FakeTts(),
        "respond": lambda text: f"reply to {text}",
    }


@pytest.fixture
def manager(parts, clock, sleeper):
    return VoiceSessionManager(
        detector=parts["detector"],
        audio_input=parts["audio"],
        stt=parts["stt"],
        tts=parts["tts"],
        respond=parts["respond"],
        clock=clock,
        sleeper=sleeper,
    )


# ---------------------------------------------------------------------------
# Default state and explicit consent
# ---------------------------------------------------------------------------


def test_default_state_is_disabled(manager) -> None:
    assert manager.state is WakeState.DISABLED
    assert manager.token is None
    assert manager.snapshot().is_armed is False


def test_frames_are_rejected_while_disabled(manager) -> None:
    """No arm -> no session -> a frame cannot even be considered."""
    with pytest.raises(StaleSessionError):
        manager.offer_frame(b"\x00" * 2560, token="anything")


def test_arming_is_required_before_a_turn(manager) -> None:
    with pytest.raises(StaleSessionError):
        manager.run_turn(token="never-issued")


def test_disabled_state_never_opens_the_microphone(manager, parts) -> None:
    for _ in range(5):
        with pytest.raises(StaleSessionError):
            manager.offer_frame(b"\x00" * 2560, token="x")

    assert parts["audio"].calls == []


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


def test_arm_mints_a_token_and_enters_armed(manager) -> None:
    token = manager.arm()

    assert isinstance(token, SessionToken)
    assert manager.state is WakeState.ARMED
    assert manager.is_current(token)
    assert manager.snapshot().token == token.value


def test_each_arm_gets_a_unique_token(manager) -> None:
    first = manager.arm()
    manager.disarm()
    second = manager.arm()

    assert first.value != second.value


def test_stale_token_is_rejected_after_rearm(manager) -> None:
    old = manager.arm()
    manager.disarm()
    new = manager.arm()

    with pytest.raises(StaleSessionError):
        manager.run_turn(token=old)

    assert manager.is_current(new)
    assert manager.snapshot().rejected_stale_count == 1


def test_disarm_invalidates_the_token(manager) -> None:
    token = manager.arm()
    manager.disarm()

    assert manager.token is None
    assert not manager.is_current(token)
    assert manager.state is WakeState.DISARMED


def test_token_from_a_foreign_manager_is_rejected(parts, clock, sleeper) -> None:
    other = VoiceSessionManager(
        detector=parts["detector"],
        audio_input=parts["audio"],
        stt=parts["stt"],
        tts=parts["tts"],
        respond=parts["respond"],
        clock=clock,
        sleeper=sleeper,
    )
    foreign = other.arm()

    manager = VoiceSessionManager(
        detector=parts["detector"],
        audio_input=parts["audio"],
        stt=parts["stt"],
        tts=parts["tts"],
        respond=parts["respond"],
        clock=clock,
        sleeper=sleeper,
    )
    manager.arm()

    with pytest.raises(StaleSessionError):
        manager.run_turn(token=foreign)


# ---------------------------------------------------------------------------
# Wake gating
# ---------------------------------------------------------------------------


def test_offer_frame_returns_none_when_detector_is_quiet(manager) -> None:
    token = manager.arm()
    parts_detector = manager._detector
    parts_detector.results = [False]

    assert manager.offer_frame(b"\x00" * 2560, token=token) is None


def test_offer_frame_returns_result_on_detection(manager) -> None:
    token = manager.arm()
    manager._detector.results = [True]

    result = manager.offer_frame(b"\x00" * 2560, token=token)

    assert result is not None
    assert result.detected is True


def test_frames_are_ignored_outside_the_armed_state(manager) -> None:
    """A wake during capture must not queue a second capture."""
    token = manager.arm()
    manager._state = WakeState.CAPTURING
    manager._detector.results = [True]

    assert manager.offer_frame(b"\x00" * 2560, token=token) is None


def test_detector_failure_fails_closed(manager) -> None:
    token = manager.arm()
    manager._detector.error = RuntimeError("model exploded")

    result = manager.offer_frame(b"\x00" * 2560, token=token)

    assert result is None
    assert manager.state is WakeState.ERROR
    assert manager.snapshot().last_error_category == "detector"


# ---------------------------------------------------------------------------
# Full turn
# ---------------------------------------------------------------------------


def test_run_turn_runs_the_pipeline(manager, parts) -> None:
    token = manager.arm()

    reply = manager.run_turn(token=token)

    assert reply == "reply to hello there"
    assert parts["audio"].calls == [10.0]
    assert parts["stt"].received == [b"RIFFfake"]
    assert parts["tts"].spoken == ["reply to hello there"]
    assert manager.state is WakeState.ARMED
    assert manager.snapshot().completed_count == 1


def test_capture_limit_is_passed_from_config(parts, clock, sleeper) -> None:
    manager = VoiceSessionManager(
        detector=parts["detector"],
        audio_input=parts["audio"],
        stt=parts["stt"],
        tts=parts["tts"],
        respond=parts["respond"],
        config=VoiceSessionConfig(max_capture_seconds=3.5),
        clock=clock,
        sleeper=sleeper,
    )
    manager.arm()

    manager.run_turn(token=manager.token)

    assert parts["audio"].calls == [3.5]


def test_cooldown_is_observed_before_rearming(manager, sleeper) -> None:
    token = manager.arm()

    manager.run_turn(token=token)

    assert sleeper.sleeps == [0.5]
    assert manager.state is WakeState.ARMED


def test_empty_transcript_does_not_speak(manager, parts) -> None:
    token = manager.arm()
    parts["stt"].text = "   "

    reply = manager.run_turn(token=token)

    assert reply == ""
    assert parts["tts"].spoken == []
    assert manager.state is WakeState.ARMED


# ---------------------------------------------------------------------------
# Errors fail closed
# ---------------------------------------------------------------------------


def test_stt_failure_fails_closed(manager, parts) -> None:
    token = manager.arm()
    parts["stt"].error = RuntimeError("whisper crashed")

    with pytest.raises(RuntimeError):
        manager.run_turn(token=token)

    assert manager.state is WakeState.ERROR
    assert manager.snapshot().last_error_category == "stt"


def test_tts_failure_fails_closed(manager, parts) -> None:
    token = manager.arm()
    parts["tts"].error = RuntimeError("speaker gone")

    with pytest.raises(RuntimeError):
        manager.run_turn(token=token)

    assert manager.state is WakeState.ERROR
    assert manager.snapshot().last_error_category == "tts"


def test_capture_failure_fails_closed(manager, parts) -> None:
    token = manager.arm()
    parts["audio"].error = OSError("device disconnected")

    with pytest.raises(OSError):
        manager.run_turn(token=token)

    assert manager.state is WakeState.ERROR


def test_error_state_never_self_recovers(manager) -> None:
    token = manager.arm()
    manager._detector.error = RuntimeError("boom")
    manager.offer_frame(b"\x00" * 2560, token=token)
    assert manager.state is WakeState.ERROR

    # The token is retained so a bounded retry can reuse the *same* session,
    # but ERROR blocks all work: a frame is ignored, and nothing auto-arms.
    assert manager.offer_frame(b"\x00" * 2560, token=token) is None
    assert manager.state is WakeState.ERROR

    with pytest.raises(NotArmedError):
        manager.run_turn(token=token)
    assert manager.state is WakeState.ERROR


def test_explicit_arm_is_the_only_way_out_of_error(manager) -> None:
    token = manager.arm()
    manager._detector.error = RuntimeError("boom")
    manager.offer_frame(b"\x00" * 2560, token=token)
    assert manager.state is WakeState.ERROR

    new = manager.arm()

    assert manager.state is WakeState.ARMED
    assert manager.is_current(new)


def test_error_then_disarm_stays_disarmed(manager) -> None:
    token = manager.arm()
    manager._detector.error = RuntimeError("boom")
    manager.offer_frame(b"\x00" * 2560, token=token)

    manager.disarm()

    assert manager.state is WakeState.DISARMED


# ---------------------------------------------------------------------------
# Cancellation mid-capture
# ---------------------------------------------------------------------------


def test_disarm_during_capture_drops_the_audio(manager, parts) -> None:
    """Disarming mid-capture must discard the audio, not transcribe it."""
    token = manager.arm()
    parts["audio"].on_capture = lambda: manager.disarm()

    with pytest.raises(StaleSessionError):
        manager.run_turn(token=token)

    assert parts["stt"].received == []
    assert parts["tts"].spoken == []


def test_turn_after_disarm_is_rejected(manager) -> None:
    token = manager.arm()
    manager.disarm()

    with pytest.raises(StaleSessionError):
        manager.run_turn(token=token)


# ---------------------------------------------------------------------------
# Transition table
# ---------------------------------------------------------------------------


def test_invalid_transition_raises(manager) -> None:
    with pytest.raises(InvalidTransition):
        manager._transition(WakeState.SPEAKING)


def test_disabled_cannot_jump_to_capturing(manager) -> None:
    with pytest.raises(InvalidTransition):
        manager._transition(WakeState.CAPTURING)


def test_every_state_has_a_transition_row() -> None:
    for state in WakeState:
        assert state in ALLOWED_TRANSITIONS


def test_error_is_reachable_from_every_active_state() -> None:
    for state in (
        WakeState.ARMING,
        WakeState.ARMED,
        WakeState.CAPTURING,
        WakeState.PROCESSING,
        WakeState.SPEAKING,
        WakeState.COOLDOWN,
    ):
        assert WakeState.ERROR in ALLOWED_TRANSITIONS[state]


def test_turn_from_wrong_state_raises(manager) -> None:
    token = manager.arm()
    manager._state = WakeState.CAPTURING

    with pytest.raises(NotArmedError):
        manager.run_turn(token=token)


def test_wake_budget_is_enforced(parts, clock, sleeper) -> None:
    manager = VoiceSessionManager(
        detector=parts["detector"],
        audio_input=parts["audio"],
        stt=parts["stt"],
        tts=parts["tts"],
        respond=parts["respond"],
        config=VoiceSessionConfig(max_wakes_per_session=1),
        clock=clock,
        sleeper=sleeper,
    )
    token = manager.arm()

    manager.run_turn(token=token)
    with pytest.raises(NotArmedError, match="budget"):
        manager.run_turn(token=token)


# ---------------------------------------------------------------------------
# No I/O, no threads, no mic
# ---------------------------------------------------------------------------


def test_construction_opens_no_device(parts, clock, sleeper) -> None:
    manager = VoiceSessionManager(
        detector=parts["detector"],
        audio_input=parts["audio"],
        stt=parts["stt"],
        tts=parts["tts"],
        respond=parts["respond"],
        clock=clock,
        sleeper=sleeper,
    )

    assert manager.state is WakeState.DISABLED
    assert parts["audio"].calls == []


def test_snapshot_is_immutable(manager) -> None:
    snapshot = manager.snapshot()
    with pytest.raises(Exception):
        snapshot.state = WakeState.ARMED


def test_manager_starts_no_threads(manager, parts) -> None:
    import threading

    before = threading.active_count()
    token = manager.arm()
    manager.run_turn(token=token)

    assert threading.active_count() == before


# ---------------------------------------------------------------------------
# Interruption mid-turn (stop button / hotkey / disarm while speaking)
# ---------------------------------------------------------------------------


@dataclass
class DisarmingTts(FakeTts):
    """Speaks, then disarms -- what a stop control does during playback."""

    manager: object = None

    def speak(self, text: str) -> None:
        super().speak(text)
        self.manager.disarm(reason="user")


def test_disarm_while_speaking_ends_the_turn_cleanly(parts, clock, sleeper) -> None:
    """A user interruption is not a failure.

    Regression: ``run_turn`` advanced to ``COOLDOWN`` after speaking, but the
    chatter had already driven the machine to ``DISARMED``. That edge is not
    legal, so the normal "stop talking" path ended in ``ERROR`` with
    ``last_error='InvalidTransition: cannot move from disarmed to cooldown'``
    and the failure category ``tts``.
    """
    tts = DisarmingTts()
    manager = VoiceSessionManager(
        detector=parts["detector"],
        audio_input=parts["audio"],
        stt=parts["stt"],
        tts=tts,
        respond=parts["respond"],
        clock=clock,
        sleeper=sleeper,
    )
    tts.manager = manager

    token = manager.arm()
    manager.run_turn(token=token)

    snapshot = manager.snapshot()
    assert snapshot.state is WakeState.DISARMED
    assert snapshot.last_error == ""
    assert snapshot.last_error_category == ""
    # The reply was still spoken -- it was already playing when the stop came.
    assert tts.spoken == ["reply to hello there"]


def test_disarm_during_cooldown_is_not_an_error(manager, parts) -> None:
    """Disarming inside the cooldown sleep must not fabricate a failure.

    Regression: the sleep ran, the session was disarmed during it, and the
    following ``ARMED`` transition raised ``InvalidTransition``.
    """
    token = manager.arm()
    original_sleep = manager._sleep  # noqa: SLF001 - injected test seam

    def sleep_and_disarm(seconds: float) -> None:
        manager.disarm(reason="user")
        original_sleep(seconds)

    manager._sleep = sleep_and_disarm  # noqa: SLF001

    manager.run_turn(token=token)

    snapshot = manager.snapshot()
    assert snapshot.state is WakeState.DISARMED
    assert snapshot.last_error == ""


def test_cancelled_turn_does_not_complete_or_rearm(manager, parts) -> None:
    """Cancellation must not count a completed turn nor hand back a token."""
    token = manager.arm()
    original_sleep = manager._sleep  # noqa: SLF001

    def sleep_and_disarm(seconds: float) -> None:
        manager.disarm(reason="user")
        original_sleep(seconds)

    manager._sleep = sleep_and_disarm  # noqa: SLF001
    manager.run_turn(token=token)

    snapshot = manager.snapshot()
    assert snapshot.completed_count == 0
    assert snapshot.is_armed is False
    assert manager.token is None


def test_stop_after_generation_starts_halts_further_speech(parts, clock, sleeper):
    """Once cancelled, no further chunk may reach the speaker.

    A streaming responder keeps producing sentences; the stop must take effect
    for chunks produced *after* it, not only for the one being spoken.
    """

    class StreamingResponder:
        def __init__(self) -> None:
            self.requested: list[str] = []

        def supports_streaming(self) -> bool:
            return True

        def stream_into(self, text, *, on_chunks):
            self.requested.append(text)
            for i in range(5):
                chunk = f"chunk {i}."
                try:
                    on_chunks([chunk])
                except Exception:  # noqa: BLE001 - cancellation sentinel
                    self.halted_at = i
                    raise
            return "chunk 0. chunk 1. chunk 2. chunk 3. chunk 4."

    responder = StreamingResponder()
    tts = DisarmingTts()
    manager = VoiceSessionManager(
        detector=parts["detector"],
        audio_input=parts["audio"],
        stt=parts["stt"],
        tts=tts,
        respond=responder,
        clock=clock,
        sleeper=sleeper,
    )
    tts.manager = manager

    token = manager.arm()
    manager.run_turn(token=token)

    # Only the chunk that was mid-playback reached the speaker, and generation
    # unwound instead of producing the remaining sentences.
    assert tts.spoken == ["chunk 0."]
    assert getattr(responder, "halted_at", None) == 0
    assert manager.snapshot().state is WakeState.DISARMED


# ---------------------------------------------------------------------------
# Stage timing (Phase 11)
# ---------------------------------------------------------------------------


class _AdvancingAudio(FakeAudio):
    """Capture that advances the injected clock by a fixed cost."""

    def __init__(self, clock, seconds=0.2):
        super().__init__()
        self._clock = clock
        self._seconds = seconds

    def capture(self, *, max_seconds: float) -> bytes:
        self._clock.advance(self._seconds)
        return super().capture(max_seconds=max_seconds)


class _AdvancingStt(FakeStt):
    def __init__(self, clock, seconds=0.5):
        super().__init__()
        self._clock = clock
        self._seconds = seconds

    def transcribe(self, audio, *, format="wav"):
        self._clock.advance(self._seconds)
        return super().transcribe(audio, format=format)


class _AdvancingTts(FakeTts):
    def __init__(self, clock, seconds=0.3):
        super().__init__()
        self._clock = clock
        self._seconds = seconds

    def speak(self, text: str) -> None:
        self._clock.advance(self._seconds)
        super().speak(text)


def test_a_turn_records_capture_stt_and_tts_separately() -> None:
    """Stage numbers are the point: they say which part to attack on this host."""
    clock = FakeClock()
    manager = VoiceSessionManager(
        detector=FakeDetector(),
        audio_input=_AdvancingAudio(clock),
        stt=_AdvancingStt(clock),
        tts=_AdvancingTts(clock),
        respond=lambda text: "spoken reply",
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    token = manager.arm()
    manager.run_turn(token=token)

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.capture_ms == pytest.approx(200.0)
    assert timing.stt_ms == pytest.approx(500.0)
    assert timing.tts_ms == pytest.approx(300.0)
    assert timing.reply_chars == len("spoken reply")
    assert timing.total_ms >= 1000.0
    assert timing.error_stage == ""


def test_a_failed_turn_still_publishes_where_it_spent_its_time() -> None:
    clock = FakeClock()

    class _BoomStt(FakeStt):
        def transcribe(self, audio, *, format="wav"):
            clock.advance(0.4)
            raise RuntimeError("whisper exploded")

    manager = VoiceSessionManager(
        detector=FakeDetector(),
        audio_input=_AdvancingAudio(clock),
        stt=_BoomStt(),
        tts=FakeTts(),
        respond=lambda text: "unused",
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    token = manager.arm()
    with pytest.raises(RuntimeError):
        manager.run_turn(token=token)

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == "stt"
    assert timing.stt_ms == pytest.approx(400.0)


def test_timing_is_absent_before_the_first_turn(manager) -> None:
    assert manager.last_turn_timing is None


# ---------------------------------------------------------------------------
# Capture vs recognition emptiness, stage events, playback lifecycle
# ---------------------------------------------------------------------------


@dataclass
class _ReportAudio(FakeAudio):
    """Fake capture that exposes a measured report like the real adapter."""

    report: object = None

    @property
    def last_report(self):
        return self.report


def _manager_with(
    audio,
    stt=None,
    tts=None,
    events=None,
    clock=None,
    sleeper=None,
    respond=lambda text: f"reply to {text}",
):
    clock = clock or FakeClock()
    return VoiceSessionManager(
        detector=FakeDetector(),
        audio_input=audio,
        stt=stt or FakeStt(),
        tts=tts or FakeTts(),
        respond=respond,
        clock=clock,
        sleeper=sleeper or FakeSleeper(clock),
        on_event=(lambda k, m: events.append((k, m))) if events is not None else None,
    )


def test_empty_capture_skips_stt_and_is_classified_as_capture() -> None:
    """No speech above threshold means no STT call and a capture-empty reason."""
    audio = _ReportAudio(
        report=SimpleNamespace(speech_detected=False, reason="startup-timeout")
    )
    stt = FakeStt(text="hallucinated text")
    events: list[tuple[str, str]] = []
    manager = _manager_with(audio, stt=stt, events=events)
    token = manager.arm()

    reply = manager.run_turn(token=token)

    assert reply == ""
    assert stt.received == [], "a silent capture must not be sent to STT"
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.empty_reason == "capture"
    assert timing.capture_heard_speech is False
    assert timing.capture_reason == "startup-timeout"
    kinds = [kind for kind, _ in events]
    assert "audio" in kinds
    assert "speech" in kinds
    assert any(k == "speech" and "no speech detected" in m for k, m in events)
    assert any(k == "stt" and "skipped" in m for k, m in events)
    assert "heard" not in kinds
    assert "playback" not in kinds


@pytest.mark.parametrize("reason", ["caller-ended", "max-duration", ""])
def test_silent_capture_skips_stt_for_any_stop_reason(reason) -> None:
    """The measured speech flag, not the stop reason, decides capture-empty."""
    audio = _ReportAudio(
        report=SimpleNamespace(speech_detected=False, reason=reason)
    )
    stt = FakeStt(text="hallucinated text")
    manager = _manager_with(audio, stt=stt)
    token = manager.arm()

    reply = manager.run_turn(token=token)

    assert reply == ""
    assert stt.received == [], "a silent capture must never reach STT"
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.empty_reason == "capture"
    assert timing.capture_reason == reason


def test_stt_empty_after_speech_is_classified_as_stt() -> None:
    audio = _ReportAudio(
        report=SimpleNamespace(speech_detected=True, reason="speech-then-silence")
    )
    stt = FakeStt(text="   ")
    events: list[tuple[str, str]] = []
    manager = _manager_with(audio, stt=stt, events=events)
    token = manager.arm()

    manager.run_turn(token=token)

    assert stt.received == [b"RIFFfake"]
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.empty_reason == "stt"
    assert timing.capture_heard_speech is True
    assert any(k == "stt" and m == "transcription empty" for k, m in events)


def test_empty_text_without_a_capture_report_is_stt_empty(manager) -> None:
    manager.replace_stt(FakeStt(text=""))
    token = manager.arm()
    manager.run_turn(token=token)
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.empty_reason == "stt"
    assert timing.capture_heard_speech is None


def test_stage_events_and_transcript_is_not_serialised() -> None:
    events: list[tuple[str, str]] = []
    clock = FakeClock()
    manager = _manager_with(
        _ReportAudio(
            report=SimpleNamespace(speech_detected=True, reason="speech-then-silence")
        ),
        tts=_AdvancingTts(clock),
        events=events,
        clock=clock,
    )
    token = manager.arm()

    manager.run_turn(token=token)

    kinds = [kind for kind, _ in events]
    assert kinds == [
        "audio",
        "speech",
        "stt",
        "heard",
        "llm",
        "response",
        "reply",
        "tts",
        "playback",
    ]
    assert ("heard", "hello there") in events
    assert ("reply", "reply to hello there") in events
    assert ("playback", "completed") in events
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.transcript == "hello there"
    serialised = timing.to_dict()
    assert "transcript" not in serialised
    assert "hello there" not in str(serialised)
    assert timing.playback_status == "completed"


def test_tts_failure_reports_failed_playback_and_stage() -> None:
    class _BoomTts(FakeTts):
        def speak(self, text: str) -> None:
            raise RuntimeError("speaker gone")

    events: list[tuple[str, str]] = []
    manager = _manager_with(FakeAudio(), tts=_BoomTts(), events=events)
    token = manager.arm()

    with pytest.raises(RuntimeError):
        manager.run_turn(token=token)

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == "tts"
    assert timing.playback_status == "failed"
    assert ("playback", "failed") in events


def test_interrupted_playback_is_reported() -> None:
    clock = FakeClock()

    class _InterruptibleTts(_AdvancingTts):
        stop_requested = True

        def clear_stop(self) -> None:
            self.stop_requested = False

    events: list[tuple[str, str]] = []
    manager = _manager_with(
        FakeAudio(),
        tts=_InterruptibleTts(clock),
        events=events,
        clock=clock,
    )
    token = manager.arm()

    assert manager.run_turn(token=token) == ""
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.cancelled is True
    assert timing.playback_status == "interrupted"
    assert ("playback", "interrupted") in events


def test_streamed_reply_emits_tts_started_once_and_measures_real_time() -> None:
    """Task D: one lifecycle event per turn, not one per streamed chunk batch."""
    clock = FakeClock()

    class _StreamingResponder:
        def stream_into(self, text, *, on_chunks):
            clock.advance(0.25)
            on_chunks(["First sentence. "])
            clock.advance(0.1)
            on_chunks(["Second sentence."])
            return "First sentence. Second sentence."

    events: list[tuple[str, str]] = []
    manager = _manager_with(
        FakeAudio(),
        tts=_AdvancingTts(clock),
        events=events,
        clock=clock,
        respond=_StreamingResponder(),
    )
    token = manager.arm()

    manager.run_turn(token=token)

    tts_events = [(k, m) for k, m in events if k == "tts"]
    assert tts_events == [("tts", "TTS started")]
    timing = manager.last_turn_timing
    assert timing is not None
    # first_audio is from the end of STT to the first chunk, not the whole reply.
    assert timing.first_audio_ms == pytest.approx(250.0)
    # Two chunks were spoken, each advancing the clock by 0.3 s.
    assert timing.tts_ms == pytest.approx(600.0)
    assert timing.playback_status == "completed"
    assert ("playback", "completed") in events


def test_zero_elapsed_tts_with_spoken_text_still_reports_completed() -> None:
    """Task D: playback status is based on spoken text, not tts_ms > 0."""
    events: list[tuple[str, str]] = []
    manager = _manager_with(
        FakeAudio(),
        tts=FakeTts(),  # does not advance the clock: measured tts_ms is 0.0
        events=events,
    )
    token = manager.arm()

    reply = manager.run_turn(token=token)

    assert reply == "reply to hello there"
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.tts_ms == 0.0
    assert timing.playback_status == "completed"
    assert ("playback", "completed") in events


def test_tts_failure_records_elapsed_tts_time_and_failed_playback() -> None:
    """Task D: a failed synthesis still reports how long the stage took."""
    clock = FakeClock()

    class _BoomTts(FakeTts):
        def speak(self, text: str) -> None:
            clock.advance(0.25)
            raise RuntimeError("speaker gone")

    events: list[tuple[str, str]] = []
    manager = _manager_with(FakeAudio(), tts=_BoomTts(), events=events, clock=clock)
    token = manager.arm()

    with pytest.raises(RuntimeError):
        manager.run_turn(token=token)

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == "tts"
    assert timing.tts_ms == pytest.approx(250.0)
    assert timing.playback_status == "failed"
    assert ("playback", "failed") in events


def test_skipped_playback_reports_zero_timing_and_no_playback_event() -> None:
    """A stop/empty reply is truthfully 0 ms for first-audio and TTS.

    Its status is "skipped" rather than "completed"/"failed", and no playback
    lifecycle event is emitted for audio that was never handed to a speaker.
    """
    events: list[tuple[str, str]] = []
    manager = _manager_with(
        FakeAudio(), tts=FakeTts(), events=events, respond=lambda text: ""
    )
    token = manager.arm()

    assert manager.run_turn(token=token) == ""

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.first_audio_ms == 0.0
    assert timing.tts_ms == 0.0
    assert timing.playback_status == "skipped"
    assert "playback" not in [kind for kind, _ in events]
    assert "tts" not in [kind for kind, _ in events]


def test_observer_failure_never_breaks_a_turn() -> None:
    def broken(kind: str, message: str) -> None:
        raise RuntimeError("observer bug")

    manager = VoiceSessionManager(
        detector=FakeDetector(),
        audio_input=FakeAudio(),
        stt=FakeStt(),
        tts=FakeTts(),
        respond=lambda text: "ok",
        clock=FakeClock(),
        sleeper=lambda s: None,
        on_event=broken,
    )
    token = manager.arm()

    assert manager.run_turn(token=token) == "ok"


# ---------------------------------------------------------------------------
# Mission 4: privacy-safe STT boundary diagnostics on the turn record
# ---------------------------------------------------------------------------


def _session_wav() -> bytes:
    import io
    import wave

    import numpy as np

    samples = np.concatenate(
        [
            np.zeros(8000, dtype=np.int16),  # 0.5 s silence
            np.full(8192, 800, dtype=np.int16),  # 0.512 s tone
        ]
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def _speech_report():
    return SimpleNamespace(
        speech_detected=True,
        reason="speech-then-silence",
        duration_seconds=1.5,
        peak_rms=800.0,
        ambient_rms=30.0,
        sample_rate=16000,
        channels=1,
        source_sample_rate=44100,
        source_channels=4,
        threshold=500.0,
        effective_threshold=90.0,
    )


def test_turn_records_stt_boundary_diagnostics_without_transcript() -> None:
    from openjarvis.speech._voice_pipeline import VoicePipelineStt

    segments = [SimpleNamespace(text="hello"), SimpleNamespace(text="there")]

    class _Backend:
        def transcribe(self, audio, *, format="wav", language=None):
            assert format == "wav"
            assert language == "en"
            return SimpleNamespace(text="hello there", segments=segments)

    manager = _manager_with(
        _ReportAudio(audio=_session_wav(), report=_speech_report()),
        stt=VoicePipelineStt(_Backend(), language="en"),
    )
    token = manager.arm()

    assert manager.run_turn(token=token) == "reply to hello there"

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.transcript_category == "successful"
    assert timing.stt_audio_sample_rate == 16000
    assert timing.stt_audio_channels == 1
    assert timing.stt_audio_dtype == "int16"
    assert timing.stt_audio_duration_s == pytest.approx(1.012, abs=1e-3)
    assert timing.stt_audio_peak == pytest.approx(800.0, rel=1e-3)
    assert timing.stt_audio_rms > 0
    assert timing.stt_audio_non_silent_s == pytest.approx(0.512, abs=1e-3)
    # Full capture 1.5 s vs 1.012 s handed to STT => 0.488 s trimmed.
    assert timing.stt_trim_duration_s == pytest.approx(0.488, abs=2e-3)
    assert timing.stt_segment_count == 2
    assert timing.stt_inference_ms >= 0.0
    assert timing.stt_error_category == ""
    serialised = timing.to_dict()
    assert "transcript" not in serialised
    assert "hello there" not in str(serialised)
    assert serialised["stt_audio_sample_rate"] == 16000


def test_turn_records_empty_stt_output_with_audio_metrics_and_zero_segments() -> None:
    from openjarvis.speech._voice_pipeline import VoicePipelineStt

    class _Backend:
        def transcribe(self, audio, *, format="wav", language=None):
            return SimpleNamespace(text="   ", segments=[])

    manager = _manager_with(
        _ReportAudio(audio=_session_wav(), report=_speech_report()),
        stt=VoicePipelineStt(_Backend()),
    )
    token = manager.arm()
    assert manager.run_turn(token=token) == ""

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.transcript_category == "empty"
    assert timing.empty_reason == "stt"
    assert timing.stt_segment_count == 0
    assert timing.stt_error_category == ""
    # The diagnostics prove valid speech-level audio reached the recogniser.
    assert timing.stt_audio_duration_s == pytest.approx(1.012, abs=1e-3)
    assert timing.stt_audio_non_silent_s == pytest.approx(0.512, abs=1e-3)
    assert timing.stt_audio_sample_rate == 16000


def test_turn_records_stt_error_category_without_exception_text() -> None:
    from openjarvis.speech._voice_pipeline import VoicePipelineStt

    class _Backend:
        def transcribe(self, audio, *, format="wav", language=None):
            raise RuntimeError(r"decoder failed on C:\private\clip.wav")

    manager = _manager_with(
        _ReportAudio(audio=_session_wav(), report=_speech_report()),
        stt=VoicePipelineStt(_Backend()),
    )
    token = manager.arm()
    with pytest.raises(RuntimeError):
        manager.run_turn(token=token)

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.transcript_category == "error"
    assert timing.error_stage == "stt"
    assert timing.stt_error_category == "decode"
    serialised = timing.to_dict()
    assert "private" not in str(serialised)
    assert "decoder failed" not in str(serialised)
    # The audio was still measured before the failed inference.
    assert timing.stt_audio_duration_s == pytest.approx(1.012, abs=1e-3)
    assert timing.stt_audio_sample_rate == 16000


def test_turn_records_empty_audio_error_category() -> None:
    from openjarvis.speech._voice_pipeline import VoicePipelineStt

    class _Backend:
        def transcribe(self, audio, *, format="wav", language=None):
            raise RuntimeError("boom")

    manager = _manager_with(
        _ReportAudio(audio=b"", report=_speech_report()),
        stt=VoicePipelineStt(_Backend()),
    )
    token = manager.arm()
    with pytest.raises(RuntimeError):
        manager.run_turn(token=token)

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.stt_error_category == "empty_audio"
    assert timing.stt_audio_sample_rate == 0
    assert timing.stt_audio_duration_s == 0.0


# ---------------------------------------------------------------------------
# Mission 5: synthesis vs playback split reported by the TTS shim
# ---------------------------------------------------------------------------


def test_turn_records_tts_shim_synth_and_playback_metrics() -> None:
    from openjarvis.speech._voice_pipeline import TtsStageMetrics

    class _MeasuredTts(FakeTts):
        def __init__(self) -> None:
            super().__init__()
            self.resets = 0
            self.last_metrics = TtsStageMetrics()
            self.last_error_stage = ""

        def reset_metrics(self) -> None:
            self.resets += 1
            self.last_metrics = TtsStageMetrics()

        def speak(self, text: str) -> None:
            super().speak(text)
            self.last_metrics = TtsStageMetrics(
                synth_ms=120.0,
                playback_ms=300.0,
                synth_status="completed",
                playback_status="completed",
            )

    clock = FakeClock()
    tts = _MeasuredTts()
    manager = _manager_with(FakeAudio(), tts=tts, clock=clock)
    token = manager.arm()

    manager.run_turn(token=token)

    # The window was reset exactly once, before the reply was spoken.
    assert tts.resets == 1
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.synth_ms == pytest.approx(120.0)
    assert timing.playback_ms == pytest.approx(300.0)
    assert timing.tts_error_stage == ""
    serialised = timing.to_dict()
    assert serialised["synth_ms"] == 120.0
    assert serialised["playback_ms"] == 300.0
    assert "hello there" not in str(serialised)


def test_tts_failure_records_which_tts_substage_raised() -> None:
    from openjarvis.speech._voice_pipeline import TtsStageMetrics

    class _FailingTts(FakeTts):
        last_error_stage = "playback"
        last_metrics = TtsStageMetrics(
            synth_ms=10.0,
            playback_ms=5.0,
            synth_status="completed",
            playback_status="failed",
        )

        def speak(self, text: str) -> None:
            raise OSError("device gone")

    manager = _manager_with(FakeAudio(), tts=_FailingTts())
    token = manager.arm()

    with pytest.raises(OSError):
        manager.run_turn(token=token)

    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.error_stage == "tts"
    assert timing.tts_error_stage == "playback"
    assert timing.synth_ms == pytest.approx(10.0)
    assert timing.playback_ms == pytest.approx(5.0)
    assert timing.playback_status == "failed"


def test_empty_stt_turn_does_not_inherit_previous_turn_metrics() -> None:
    """Metrics are reset at turn start, not only after a transcript exists.

    Real diagnostics showed an empty-STT turn reporting the previous turn's
    ``synth_ms``/``playback_ms`` and LLM token counts because the reset lived
    after the "did STT return text?" branch. The empty turn must report zero.
    """
    from openjarvis.speech._assistant_loop import LlmStageMetrics
    from openjarvis.speech._voice_pipeline import TtsStageMetrics

    class _MeteredTts(FakeTts):
        def __init__(self) -> None:
            super().__init__()
            self.resets = 0
            self.last_metrics = TtsStageMetrics()

        def reset_metrics(self) -> None:
            self.resets += 1
            self.last_metrics = TtsStageMetrics()

        def speak(self, text: str) -> None:
            super().speak(text)
            self.last_metrics = TtsStageMetrics(
                synth_ms=120.0,
                playback_ms=300.0,
                synth_status="completed",
                playback_status="completed",
            )

    class _MeteredResponder:
        def __init__(self) -> None:
            self.resets = 0
            self._metrics = LlmStageMetrics()

        def reset_metrics(self) -> None:
            self.resets += 1
            self._metrics = LlmStageMetrics()

        @property
        def last_generation_metrics(self) -> LlmStageMetrics:
            return self._metrics

        def __call__(self, text: str) -> str:
            self._metrics = LlmStageMetrics(prompt_tokens=42, ttft_ms=310.0)
            return f"reply to {text}"

    tts = _MeteredTts()
    responder = _MeteredResponder()
    manager = _manager_with(FakeAudio(), tts=tts, respond=responder)
    token = manager.arm()

    assert manager.run_turn(token=token) == "reply to hello there"
    first = manager.last_turn_timing
    assert first is not None
    assert first.synth_ms == pytest.approx(120.0)
    assert first.playback_ms == pytest.approx(300.0)
    assert first.prompt_tokens == 42
    assert first.llm_ttft_ms == pytest.approx(310.0)

    manager.replace_stt(FakeStt(text=""))
    assert manager.run_turn(token=token) == ""
    empty = manager.last_turn_timing
    assert empty is not None
    assert empty.empty_reason == "stt"
    assert empty.playback_status == "skipped"
    assert empty.synth_ms == 0.0
    assert empty.playback_ms == 0.0
    assert empty.prompt_tokens == 0
    assert empty.llm_ttft_ms == 0.0
    # Exactly one reset per turn, including the turn with no transcript.
    assert tts.resets == 2
    assert responder.resets == 2


def test_duck_typed_tts_without_metrics_still_succeeds() -> None:
    """A shim exposing no measurements must not break the turn."""
    manager = _manager_with(FakeAudio(), tts=FakeTts())
    token = manager.arm()

    reply = manager.run_turn(token=token)

    assert reply == "reply to hello there"
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.synth_ms == 0.0
    assert timing.playback_ms == 0.0
    assert timing.tts_error_stage == ""
