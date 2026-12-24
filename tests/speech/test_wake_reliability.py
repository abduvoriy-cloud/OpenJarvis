"""Phase 2 regressions: duplicate-wake cascade, turn recovery, fail-closed.

Two independent defects, both reproduced against the real installed ONNX model
in ``test_duplicate_wake_real_model.py`` and pinned cheaply here:

1. **Duplicate-wake cascade.** A detector retains the audio it has already
   scored. Detection fires while the wake word is still the newest thing in
   that buffer, so pausing to run a turn and resuming made the next frame score
   the tail of the same utterance. Measured on the real model: ten detections,
   one frame apart, from a single "Hey Jarvis". ``WakeListener`` now clears the
   detector at the single listening-resume boundary.

2. **Turn recovery.** ``AssistantLoop._should_continue`` required ``ARMED``, so
   the first failed turn (which moves the session to ``ERROR``) ended the whole
   session even though the supervisor had counted one failure of three. The
   retry budget and the three-strike policy were unreachable.

These tests need no microphone: the stream and capture are faked, and the
detector is a stub whose buffer behaviour is what makes the cascade
deterministic without ONNX. Every ``should_continue`` here is frame-bounded, so
a regression in the code under test shows up as a failed assertion rather than
a hung suite.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.speech._assistant_loop import (
    AssistantLoop,
    wrap_with_stop_words_tracking,
)
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_listener import ListenerUnavailable, WakeListener
from openjarvis.speech._wake_supervisor import (
    SupervisorConfig,
    WakeSupervisor,
)
from openjarvis.speech._wake_word import DetectionResult

FRAME = b"\x00" * 2560
RESULT = DetectionResult(detected=True, score=0.9, threshold=0.5)


def bounded(frames: int):
    """``should_continue`` that allows at most *frames* reads, then stops.

    Every listening call in this module is bounded by one of these. Without it
    a detector that never fires turns a small logic bug into an infinite loop,
    which is exactly how this test module first hung.
    """
    remaining = {"n": frames}

    def should_continue() -> bool:
        if remaining["n"] <= 0:
            return False
        remaining["n"] -= 1
        return True

    return should_continue


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class RetainingDetector:
    """Models the real bug: the buffer keeps scoring audio it already saw.

    The clip is scored once. From then on every frame still sees that audio at
    the end of the rolling buffer and fires again -- one detection per frame,
    which is the cascade measured on openWakeWord. ``reset`` clears the buffer,
    and because the clip has already been consumed there is nothing left to
    score, so a reset detector goes quiet. That asymmetry is the whole defect.
    """

    frame_bytes = 2560

    def __init__(self, *, fires: int = 1) -> None:
        self._fires = fires
        self._scored = 0
        self._sticky = False
        self._clip_consumed = False
        self.resets = 0
        self.loads = 0
        self.closed = 0

    def load(self) -> None:
        self.loads += 1

    def process(self, frame):
        self._scored += 1
        if not self._clip_consumed and self._scored >= self._fires:
            self._sticky = True
            self._clip_consumed = True
        return DetectionResult(
            detected=self._sticky, score=0.9, threshold=0.5
        )

    def reset(self) -> None:
        self.resets += 1
        self._scored = 0
        self._sticky = False

    def close(self) -> None:
        self.closed += 1


class CountingDetector:
    """Fires on the first frame after each reset. Counts resets."""

    frame_bytes = 2560

    def __init__(self) -> None:
        self.scored = 0
        self.resets = 0
        self.loads = 0
        self.closed = 0

    def load(self) -> None:
        self.loads += 1

    def process(self, frame):
        self.scored += 1
        return DetectionResult(
            detected=self.scored == 1, score=0.8, threshold=0.5
        )

    def reset(self) -> None:
        self.resets += 1
        self.scored = 0

    def close(self) -> None:
        self.closed += 1


class ResetExplodes(CountingDetector):
    def reset(self) -> None:
        raise RuntimeError("buffer corrupt")


class NoResetAtAll:
    """A detector without ``reset`` must not break listening."""

    frame_bytes = 2560

    def load(self) -> None:
        pass

    def process(self, frame):
        return DetectionResult(detected=False, score=0.0, threshold=0.5)

    def close(self) -> None:
        pass


class RaisingDetector(CountingDetector):
    def process(self, frame):
        raise RuntimeError("ORT session died")


class _BoundedDetector(CountingDetector):
    """Fires at most *detections* times, then answers every frame with quiet.

    Used where a test must prove the loop keeps going. Running dry is a real
    exit path (``listen_until_detection`` returns ``None``), so the test never
    depends on a stop signal it is trying to measure.
    """

    def __init__(self, *, detections: int) -> None:
        super().__init__()
        self._remaining = detections

    def process(self, frame):
        self._remaining -= 1
        return DetectionResult(
            detected=self._remaining >= 0, score=0.9, threshold=0.5
        )


class _FiniteStream:
    """Stream with a fixed read budget, so a quiet detector cannot spin."""

    def __init__(self, *, reads: int = 40) -> None:
        self.opened = 0
        self.closed = 0
        self.reads = 0
        self._budget = reads
        self._left = reads

    def __enter__(self):
        self.opened += 1
        self._left = self._budget
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return None

    def read(self, n):
        self.reads += 1
        self._left -= 1
        if self._left < 0:
            raise StopIteration("fake stream exhausted")
        return FRAME, False


class EndlessStream:
    def __init__(self) -> None:
        self.opened = 0
        self.closed = 0
        self.reads = 0

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return None

    def read(self, n):
        self.reads += 1
        return FRAME, False


@pytest.fixture(autouse=True)
def _guard():
    from openjarvis.speech import _audio_device

    guard = _audio_device.AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


# ---------------------------------------------------------------------------
# 1) The reset boundary
# ---------------------------------------------------------------------------


def test_listener_resets_the_detector_before_scoring_a_new_utterance():
    detector = CountingDetector()
    listener = WakeListener(detector, stream_factory=lambda n: EndlessStream())

    listener.listen_until_detection(should_continue=bounded(5))

    assert detector.resets == 1, "listening resumed without clearing stale audio"
    assert listener.resets == 1


def test_each_resume_resets_exactly_once():
    detector = CountingDetector()
    listener = WakeListener(detector, stream_factory=lambda n: EndlessStream())

    for _ in range(3):
        listener.listen_until_detection(should_continue=bounded(5))

    # One reset per listening session: not per frame, and not zero.
    assert detector.resets == 3
    assert listener.resets == 3


def test_reset_happens_inside_the_microphone_guard_and_before_the_stream():
    """Reset must be serialised with listening, and must not overlap a read."""
    from openjarvis.speech._audio_device import microphone_guard

    order: list[str] = []

    class Ordered(CountingDetector):
        def reset(self) -> None:
            order.append(f"reset:owner={microphone_guard.owner!r}")
            super().reset()

    class NamedStream(EndlessStream):
        def __enter__(self):
            order.append(f"open:owner={microphone_guard.owner!r}")
            return super().__enter__()

    listener = WakeListener(Ordered(), stream_factory=lambda n: NamedStream())
    listener.listen_until_detection(should_continue=bounded(5))

    assert order[0] == "reset:owner='wake-listener'"
    assert order[1] == "open:owner='wake-listener'"
    assert microphone_guard.owner is None


def test_no_reset_while_inference_is_running():
    """``process`` is never called concurrently with ``reset``."""
    active = {"scoring": False}
    overlaps: list[str] = []

    class Watching(CountingDetector):
        def process(self, frame):
            active["scoring"] = True
            try:
                return super().process(frame)
            finally:
                active["scoring"] = False

        def reset(self) -> None:
            if active["scoring"]:
                overlaps.append("reset-during-inference")
            super().reset()

    detector = Watching()
    listener = WakeListener(detector, stream_factory=lambda n: EndlessStream())

    for _ in range(5):
        listener.listen_until_detection(should_continue=bounded(5))

    assert overlaps == []


def test_reset_failure_is_reported_as_unavailable():
    listener = WakeListener(ResetExplodes(), stream_factory=lambda n: EndlessStream())

    with pytest.raises(ListenerUnavailable, match="detector reset failed"):
        listener.listen_until_detection(should_continue=bounded(5))


def test_a_detector_without_reset_still_listens():
    stream = EndlessStream()
    listener = WakeListener(NoResetAtAll(), stream_factory=lambda n: stream)

    result = listener.listen_until_detection(should_continue=bounded(3))

    assert result is None
    assert listener.resets == 0
    assert stream.closed == 1


def test_reset_can_be_disabled_for_a_caller_with_its_own_boundary():
    detector = CountingDetector()
    listener = WakeListener(
        detector,
        stream_factory=lambda n: EndlessStream(),
        reset_between_calls=False,
    )

    listener.listen_until_detection(should_continue=bounded(5))

    assert detector.resets == 0


# ---------------------------------------------------------------------------
# 1b) Input-loss accounting
# ---------------------------------------------------------------------------


class ScriptedReads:
    """Stream serving an exact list of ``(payload, overflow)`` reads."""

    def __init__(self, reads) -> None:
        self._reads = list(reads)
        self.opened = 0
        self.closed = 0

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return None

    def read(self, n):
        if not self._reads:
            raise AssertionError("stream read past the scripted list")
        return self._reads.pop(0)


def test_an_overflow_is_counted_and_scoring_continues():
    """PortAudio's dropped-input flag must be reported, not swallowed.

    The listener cannot recover audio the host already discarded, but it must
    not also hide it: a phrase lost to an overflow is the difference between
    "the user did not say it" and "we never heard it".
    """
    detector = NoResetAtAll()
    stream = ScriptedReads([(FRAME, True), (FRAME, False)])
    listener = WakeListener(detector, stream_factory=lambda n: stream)

    assert listener.listen_until_detection(should_continue=bounded(2)) is None

    assert listener.overflows == 1
    assert listener.short_reads == 0
    assert listener.audio_gaps == 1
    assert listener.frames_scored == 2, "scoring stopped at the overflow"


def test_a_short_read_is_counted_and_never_scored():
    """Skipping a truncated block is correct; hiding it is what was wrong."""
    detector = NoResetAtAll()
    stream = ScriptedReads([(b"\x00" * 100, False), (FRAME, False)])
    listener = WakeListener(detector, stream_factory=lambda n: stream)

    assert listener.listen_until_detection(should_continue=bounded(2)) is None

    assert listener.short_reads == 1
    assert listener.overflows == 0
    assert listener.audio_gaps == 1
    # The short block was skipped, so only the complete frame was scored.
    assert listener.frames_scored == 1


def test_clean_reads_report_no_gaps():
    """``audio_gaps == 0`` has to mean "every read was scored"."""
    listener = WakeListener(
        NoResetAtAll(), stream_factory=lambda n: _FiniteStream(reads=3)
    )

    listener.listen_until_detection(should_continue=bounded(3))

    assert listener.audio_gaps == 0
    assert listener.frames_scored == 3


def test_the_duplicate_wake_cascade_is_reproduced_without_a_reset():
    """Without the boundary, one detection becomes an endless cascade.

    This is the regression the real-model test proves with ONNX; here it is
    pinned deterministically by a detector that retains its buffer.
    """
    leaking = RetainingDetector()
    unbounded = WakeListener(
        leaking,
        stream_factory=lambda n: EndlessStream(),
        reset_between_calls=False,
    )
    unbounded.prepare()

    cascade = [
        unbounded.listen_until_detection(should_continue=bounded(20))
        for _ in range(4)
    ]

    assert all(r is not None for r in cascade), "the cascade did not reproduce"
    assert leaking.resets == 0


def test_the_reset_boundary_ends_the_cascade_after_one_wake():
    """With the boundary, the same detector yields exactly one wake."""
    detector = RetainingDetector()
    listener = WakeListener(detector, stream_factory=lambda n: EndlessStream())
    listener.prepare()

    first = listener.listen_until_detection(should_continue=bounded(20))
    second = listener.listen_until_detection(should_continue=bounded(20))

    assert first is not None
    assert second is None, "stale detector audio produced a second wake"
    assert detector.resets == 2  # once per resume, including the first


def test_reset_happens_even_after_an_aborted_listen():
    """A listen that returned None must still leave a clean buffer."""
    detector = CountingDetector()
    listener = WakeListener(
        detector,
        stream_factory=lambda n: EndlessStream(),
        reset_between_calls=False,
    )
    listener.listen_until_detection(should_continue=bounded(0))  # aborted

    fresh = WakeListener(detector, stream_factory=lambda n: EndlessStream())
    fresh.listen_until_detection(should_continue=bounded(5))

    assert detector.resets == 1


# ---------------------------------------------------------------------------
# 2) Turn recovery
# ---------------------------------------------------------------------------


class ScriptedCapture:
    def __init__(self, errors=(), text="turn on the lights"):
        self.errors = list(errors)
        self.text = text
        self.calls = 0

    def capture(self, *, max_seconds):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return b"RIFFcaptured"


class ScriptedStt:
    def __init__(self, text="turn on the lights"):
        self.text = text
        self.calls = 0

    def transcribe(self, audio, *, format="wav"):
        self.calls += 1
        return SimpleNamespace(text=self.text)


class RecordingTts:
    def __init__(self):
        self.spoken: list[str] = []

    def speak(self, text):
        self.spoken.append(text)

    def wait_until_capturable(self, timeout=None):
        return True


class Rig:
    """Real manager + supervisor + loop with fake audio edges."""

    def __init__(self, *, errors=(), max_consecutive_failures=3, max_turns=6):
        self.events: list[tuple[str, str]] = []
        self.capture = ScriptedCapture(errors)
        self.capture.text
        self.tts = RecordingTts()
        self.detector = CountingDetector()
        self.replies: list[str] = []
        self.session = VoiceSessionManager(
            detector=self.detector,
            audio_input=self.capture,
            stt=ScriptedStt(self.capture.text),
            tts=self.tts,
            respond=lambda t: (self.replies.append(t), "answer")[1],
            config=VoiceSessionConfig(cooldown_seconds=0.0),
        )
        self.supervisor = WakeSupervisor(
            manager=self.session,
            config=SupervisorConfig(
                max_attempts_per_turn=1,
                max_consecutive_failures=max_consecutive_failures,
            ),
            sleeper=lambda s: None,
        )
        self.listener = WakeListener(
            self.detector, stream_factory=lambda n: EndlessStream()
        )
        self.turns = {"n": 0}
        self.max_turns = max_turns
        self.loop = AssistantLoop(
            manager=self.session,
            listener=self.listener,
            supervisor=self.supervisor,
            stop_requested=lambda: self.turns["n"] >= self.max_turns,
            on_event=lambda k, m: self.events.append((k, m)),
        )
        original = self.loop._run_turn  # noqa: SLF001

        def counted(token):
            result = original(token)
            self.turns["n"] += 1
            return result

        self.loop._run_turn = counted  # type: ignore[method-assign]  # noqa: SLF001

    def run(self):
        self.loop.arm()
        return self.loop.run()


def test_a_single_failed_turn_does_not_end_the_session():
    rig = Rig(errors=[OSError("device hiccup")])
    stats = rig.run()

    assert stats.wakes >= 2, "the loop stopped after one recoverable failure"
    assert stats.failures == 1
    assert stats.turns_completed >= 1
    assert rig.session.state is WakeState.ARMED


def test_recovery_reuses_the_same_token():
    rig = Rig(errors=[OSError("device hiccup")])
    rig.loop.arm()
    token = rig.session.token
    rig.loop._run_turn(token)  # noqa: SLF001 - one failing turn

    assert rig.session.state is WakeState.ARMED
    assert rig.session.token is token, "recovery minted a new session"
    assert rig.supervisor.is_given_up is False


def test_repeated_failures_disarm_at_the_configured_threshold():
    rig = Rig(errors=[OSError("x")] * 3, max_consecutive_failures=3)
    stats = rig.run()

    assert stats.failures == 3
    assert rig.session.state is WakeState.DISARMED
    assert rig.session.token is None, "a disarmed session kept a live token"
    assert rig.supervisor.status().consecutive_failures == 3


def test_below_threshold_failures_keep_listening():
    rig = Rig(errors=[OSError("a"), OSError("b")], max_consecutive_failures=3)
    stats = rig.run()

    assert stats.failures == 2
    # Two strikes is below three: the session must still be usable.
    assert rig.session.state is WakeState.ARMED


def test_success_resets_the_failure_count():
    rig = Rig(errors=[OSError("a")], max_consecutive_failures=2)
    rig.loop.arm()
    token = rig.session.token

    rig.loop._run_turn(token)  # noqa: SLF001 - fails once
    assert rig.supervisor.status().consecutive_failures == 1

    rig.loop._run_turn(token)  # noqa: SLF001 - succeeds
    assert rig.supervisor.status().consecutive_failures == 0


def test_loop_reports_the_failure_but_keeps_going():
    rig = Rig(errors=[ValueError("permanent")])
    stats = rig.run()

    # The failure is reported with its cause at the moment it happens. It is
    # *not* asserted on ``stats.last_error``: the successful turn that follows
    # clears that, which is the intended behaviour for a status line.
    failures = [message for kind, message in rig.events if kind == "failed"]
    assert failures and "permanent" in failures[0]
    assert stats.failures == 1
    assert stats.turns_completed >= 1
    assert stats.wakes >= 2


def test_the_loop_keeps_listening_in_error_but_stops_when_disarmed():
    """Direct contract: ``ERROR`` is listenable only while a session lives."""
    rig = Rig()
    loop = rig.loop
    loop.arm()

    assert loop._should_continue() is True  # noqa: SLF001 - ARMED

    rig.session._fail("audio", "boom")  # noqa: SLF001 - simulate a turn failure
    assert rig.session.state is WakeState.ERROR
    assert rig.session.token is not None
    assert loop._should_continue() is True  # noqa: SLF001 - recoverable

    rig.session.disarm()
    assert loop._should_continue() is False  # noqa: SLF001 - gone


def test_a_session_stuck_in_error_is_recovered_before_the_turn():
    """No wasted wake: recovery happens before ``run_turn`` requires ARMED."""
    rig = Rig()
    rig.loop.arm()
    rig.session._fail("detector", "ORT session died")  # noqa: SLF001 - token kept
    assert rig.session.state is WakeState.ERROR

    rig.loop._recover_if_needed()  # noqa: SLF001

    assert rig.session.state is WakeState.ARMED
    assert rig.session.token is not None


def test_recovery_before_a_turn_cannot_resurrect_a_disarmed_session():
    rig = Rig()
    rig.loop.arm()
    rig.session.disarm()

    rig.loop._recover_if_needed()  # noqa: SLF001

    assert rig.session.state is WakeState.DISARMED
    assert rig.session.token is None


def test_user_disarm_still_stops_the_loop():
    rig = Rig(errors=[OSError("x")] * 5, max_consecutive_failures=99)

    def disarm_on_capture(*, max_seconds):
        rig.session.disarm()
        raise RuntimeError("disarmed")

    rig.capture.capture = disarm_on_capture
    stats = rig.run()

    assert rig.session.state is WakeState.DISARMED
    assert stats.wakes == 1
    assert rig.loop.run.__self__ is rig.loop  # loop object survived


# ---------------------------------------------------------------------------
# 2b) Listening-resume feedback
# ---------------------------------------------------------------------------


def test_a_relisten_is_announced_and_the_first_listen_is_not():
    """The microphone is closed for the whole turn, so reopening is a state
    change the user must be able to see. One cue per resume; none before the
    first listen, where "ready" already says it.
    """
    rig = Rig(max_turns=2)
    stats = rig.run()

    assert stats.wakes == 2, "the rig did not perform two listens"
    listening = [m for k, m in rig.events if k == "listening"]
    assert listening == ["listening again"]
    assert [k for k, _ in rig.events] == [
        "ready",
        "wake",
        "mic_closed",
        "listening",
        "wake",
        "mic_closed",
        "stopped",
    ], "the resume cue is out of order or missing"


def test_a_single_turn_never_announces_a_resume():
    """A session the user stops after one turn never reopens the mic."""
    rig = Rig(max_turns=1)
    rig.run()

    assert [k for k, _ in rig.events if k == "listening"] == []


def test_session_stats_carry_input_gaps_from_the_listener():
    """The session summary must inherit what the listener counted."""
    rig = Rig(max_turns=1)
    rig.loop._listener = WakeListener(  # noqa: SLF001 - swap the audio edge
        rig.detector,
        stream_factory=lambda n: ScriptedReads([(FRAME, True), (FRAME, False)]),
    )

    stats = rig.run()

    assert stats.wakes == 1
    assert stats.input_gaps == 1


# ---------------------------------------------------------------------------
# 3) Detector errors fail closed, not as tracebacks
# ---------------------------------------------------------------------------


def _loop_with(detector):
    session = VoiceSessionManager(
        detector=detector,
        audio_input=ScriptedCapture(),
        stt=ScriptedStt(),
        tts=RecordingTts(),
        respond=lambda t: "x",
        config=VoiceSessionConfig(cooldown_seconds=0.0),
    )
    listener = WakeListener(detector, stream_factory=lambda n: EndlessStream())
    events: list[tuple[str, str]] = []
    loop = AssistantLoop(
        manager=session,
        listener=listener,
        supervisor=WakeSupervisor(manager=session),
        stop_requested=lambda: False,
        on_event=lambda k, m: events.append((k, m)),
    )
    return loop, session, listener, events


def test_detector_error_ends_voice_mode_cleanly():
    detector = RaisingDetector()
    loop, session, listener, events = _loop_with(detector)
    loop.arm()

    # Must not raise: a raw traceback from a transient detector failure would
    # look like a crash to the user.
    stats = loop.run()

    assert "ORT session died" in stats.last_error
    assert any(k == "failed" for k, _ in events)
    assert any(k == "stopped" for k, _ in events)
    assert session.state is WakeState.DISARMED
    assert session.token is None
    from openjarvis.speech._audio_device import microphone_guard

    assert microphone_guard.owner is None
    assert detector.closed >= 1


def test_detector_error_then_restart_still_works():
    """The clean stop must not poison the next explicit arm."""
    detector = RaisingDetector()
    loop, session, _, _ = _loop_with(detector)
    loop.arm()
    loop.run()

    loop.arm()  # the user's explicit act
    assert session.state is WakeState.ARMED


def test_listener_unavailable_from_reset_is_also_clean():
    detector = ResetExplodes()
    loop, session, _, events = _loop_with(detector)
    loop.arm()

    stats = loop.run()

    assert "detector reset failed" in stats.last_error
    assert any(k == "failed" for k, _ in events)
    assert session.token is None


# ---------------------------------------------------------------------------
# 4) Ctrl+C during a turn leaves no live token
# ---------------------------------------------------------------------------


class InterruptingCapture:
    """Takes the microphone, then raises ``KeyboardInterrupt`` from inside."""

    def capture(self, *, max_seconds):
        from openjarvis.speech._audio_device import microphone_guard

        with microphone_guard.hold("wake-command"):
            raise KeyboardInterrupt


def _interrupt_session():
    return VoiceSessionManager(
        detector=CountingDetector(),
        audio_input=InterruptingCapture(),
        stt=ScriptedStt(),
        tts=RecordingTts(),
        respond=lambda t: "x",
        config=VoiceSessionConfig(cooldown_seconds=0.0),
    )


def test_ctrl_c_during_capture_drops_the_token():
    session = _interrupt_session()
    token = session.arm()

    with pytest.raises(KeyboardInterrupt):
        session.run_turn(token=token)

    assert session.state is WakeState.DISARMED
    assert session.token is None
    assert session.snapshot().last_error


def test_ctrl_c_during_capture_releases_the_microphone():
    from openjarvis.speech._audio_device import microphone_guard

    session = _interrupt_session()
    token = session.arm()

    with pytest.raises(KeyboardInterrupt):
        session.run_turn(token=token)

    assert microphone_guard.owner is None


# ---------------------------------------------------------------------------
# 5) Stop-word accounting
# ---------------------------------------------------------------------------


def test_stop_word_and_empty_transcript_are_counted_differently():
    """A stop word is not a "no speech" event, and vice versa."""
    signals: list[bool] = []

    wrapped = wrap_with_stop_words_tracking(
        lambda t: "answer", on_stop=lambda: signals.append(True)
    )

    assert wrapped("stop") == ""
    assert signals == [True]
    assert wrapped("what time is it") == "answer"
    assert signals == [True]


def test_stop_word_reply_is_empty_but_a_real_reply_is_not():
    wrapped = wrap_with_stop_words_tracking(lambda t: "spoken", on_stop=lambda: None)

    assert wrapped("goodbye") == ""
    assert wrapped("hello") == "spoken"


def _stop_loop(transcript: str, *, max_turns: int = 5):
    """A loop whose only possible exit is the transcript itself.

    ``stop_requested`` is always false and there is no turn budget, so if the
    loop stops it can only be because the stop command ended the session. That
    is what the earlier version of these tests got wrong: it supplied an
    external stop signal, which hid the fact that the loop itself never acted
    on the stop word.

    The detector is ``_BoundedDetector`` rather than a stub that never fires:
    an endless stream plus a quiet detector would wait forever on audio, which
    is correct behaviour but not something a test can wait for.
    """
    signals: list[bool] = []
    session = VoiceSessionManager(
        detector=_BoundedDetector(detections=max_turns),
        audio_input=ScriptedCapture(),
        stt=ScriptedStt(transcript),
        tts=RecordingTts(),
        respond=lambda t: "answer",
        config=VoiceSessionConfig(cooldown_seconds=0.0),
    )
    session.replace_responder(
        wrap_with_stop_words_tracking(
            lambda t: "answer", on_stop=lambda: signals.append(True)
        )
    )
    listener = WakeListener(
        _BoundedDetector(detections=max_turns),
        stream_factory=lambda n: _FiniteStream(),
    )
    events: list[tuple[str, str]] = []
    loop = AssistantLoop(
        manager=session,
        listener=listener,
        supervisor=WakeSupervisor(
            manager=session, config=SupervisorConfig(max_attempts_per_turn=1)
        ),
        confirm="",
        stop_requested=lambda: False,  # never set: the loop must decide
        on_event=lambda k, m: events.append((k, m)),
        stop_word_source=signals,
    )

    # Hard ceiling. If the fix regresses, this fails on the turn count instead
    # of looping forever -- but note it is *not* what stops the run.
    turns = {"n": 0}
    original = loop._run_turn  # noqa: SLF001

    def counted(token):
        turns["n"] += 1
        if turns["n"] > max_turns:  # pragma: no cover - only on regression
            raise AssertionError("loop never stopped after the stop command")
        return original(token)

    loop._run_turn = counted  # type: ignore[method-assign]  # noqa: SLF001
    return loop, session, listener, signals, events, turns


def test_stop_commands_counter_counts_a_stop_word_through_the_loop():
    """End-to-end: the loop's counter, not just the wrapper, must be right."""
    loop, session, listener, signals, events, turns = _stop_loop("stop")
    loop.arm()

    stats = loop.run()

    assert stats.stop_commands == 1
    assert stats.empty_transcripts == 0, "a stop word looked like a failed STT"
    assert signals == []


def test_an_empty_transcript_is_still_counted_as_empty():
    """The counterpart: silence must not be mislabelled as a stop word.

    Two empty turns are run, which also proves the loop kept listening: an
    empty transcript is not a reason to end the session.
    """
    loop, session, listener, signals, events, turns = _stop_loop("", max_turns=2)
    loop.arm()

    stats = loop.run()

    assert stats.empty_transcripts == 2
    assert stats.stop_commands == 0
    assert stats.wakes == 2, "an empty transcript ended the session"
    assert "stop" not in [kind for kind, _ in events]


def test_tracking_wrapper_reports_only_the_stop_word_it_saw():
    """The report is per-turn state, not a sticky global."""
    signals: list[bool] = []
    loop_source: list[bool] = []

    wrapped = wrap_with_stop_words_tracking(
        lambda t: "answer", on_stop=lambda: loop_source.append(True)
    )

    wrapped("turn on the lights")
    assert loop_source == []

    wrapped("never mind")
    assert loop_source == [True]

    signals.clear()
    loop_source.clear()
    wrapped("turn on the lights")
    assert loop_source == []


# ---------------------------------------------------------------------------
# Modern Standby / display-off: reading must never block a stop or a stall
# ---------------------------------------------------------------------------


class _NonBlockingStream:
    """A stream with ``read_available``; serves frames only when told to."""

    def __init__(self, *, available: int = 0, frames: list[bytes] | None = None):
        self.available = available
        self.frames = list(frames or [])
        self.opened = 0
        self.closed = 0
        self.reads = 0

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return None

    @property
    def read_available(self) -> int:
        return self.available

    def read(self, chunk: int):
        self.reads += 1
        payload = self.frames.pop(0) if self.frames else b"\x00" * (chunk * 2)
        return payload, False


def test_listener_stops_promptly_when_stream_has_no_frames_available() -> None:
    """Pause/stop must not wait for a blocked PortAudio read to return."""
    stream = _NonBlockingStream(available=0)
    listener = WakeListener(
        CountingDetector(),
        stream_factory=lambda n: stream,
        poll_interval=0.001,
        stall_timeout=5.0,
    )
    checks = {"n": 0}

    def should_continue() -> bool:
        checks["n"] += 1
        return checks["n"] <= 5

    result = listener.listen_until_detection(should_continue=should_continue)

    assert result is None
    assert stream.reads == 0, "read() was called with no complete frame ready"
    assert stream.opened == 1 and stream.closed == 1
    assert listener.stream_reopens == 0


def test_listener_reopens_a_stalled_stream_and_keeps_listening() -> None:
    stalled = _NonBlockingStream(available=0)
    ready = _NonBlockingStream(available=1280, frames=[FRAME])
    streams = [stalled, ready]

    def factory(blocksize: int):
        return streams.pop(0)

    listener = WakeListener(
        CountingDetector(),
        stream_factory=factory,
        poll_interval=0.001,
        stall_timeout=0.005,
    )

    result = listener.listen_until_detection(should_continue=lambda: True)

    assert result is not None and result.detected
    assert listener.stream_reopens == 1
    assert stalled.opened == 1 and stalled.closed == 1
    assert ready.opened == 1 and ready.reads == 1


def test_resampled_stream_read_available_requires_a_full_native_chunk() -> None:
    from openjarvis.speech._wake_listener import _ResampledStream

    class Native:
        read_available = 3839

    wrapped = _ResampledStream(Native(), 48000.0, 2, 16000, 1280)
    assert wrapped.read_available == 0
    Native.read_available = 3840
    assert wrapped.read_available == 1280
