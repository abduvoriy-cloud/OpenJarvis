"""Regression: the real-device "cannot capture while JARVIS is speaking" failure.

Observed on hardware::

    wake detected (score 0.512)
    turn failed: cannot capture while JARVIS is speaking or in the tail interval

Root cause was **not** a race. Playback is synchronous (``play_wav`` blocks on
``sd.wait()``), so ``VoicePipelineTts.speak`` returned only *after* "Yes?" had
finished -- and then called ``end_speaking()``, which started a brand-new
0.35 s tail at that instant. The capture that follows every confirmation was
therefore always inside a tail, and the supervisor retried at 0.25 s, still
inside it, so both attempts failed.

These tests pin the fix at each layer:

1. interlock: completing an utterance does not arm a tail;
2. TTS shim: it reports completion, and a failure still arms one;
3. capture: a real capture right after a confirmation is admitted;
4. loop: the confirmation is followed by a working capture, end to end;
5. the safety interlock is *not* bypassed (capture during real playback still
   raises), and the tail is still honoured when playback's end is unobserved;
6. concurrency: a capture racing playback never slips through.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from openjarvis.speech._assistant_loop import DEFAULT_CONFIRMATION, AssistantLoop
from openjarvis.speech._voice_pipeline import (
    GuardedMicrophoneCapture,
    HalfDuplexController,
    PlaybackInProgress,
    VoicePipelineTts,
)
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_listener import WakeListener
from openjarvis.speech._wake_supervisor import SupervisorConfig, WakeSupervisor
from openjarvis.speech._wake_word import DetectionResult


class ManualClock:
    """A clock that only moves when told to, so tails are exact."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class CountingSleeper:
    """Sleeps by advancing the fake clock; records that it was asked at all."""

    def __init__(self, clock: ManualClock) -> None:
        self.clock = clock
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        self.clock.advance(seconds)


class FakeStream:
    def __init__(self, *, frames: int = 1, payload: bytes = b"\x00" * 2048):
        self.frames = frames
        self.payload = payload
        self.opened = 0
        self.closed = 0
        self.reads = 0

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return None

    def read(self, chunk: int):
        self.reads += 1
        if self.reads > self.frames:
            raise StopIteration("exhausted")
        return self.payload, False


@pytest.fixture(autouse=True)
def _guard():
    from openjarvis.speech import _audio_device

    guard = _audio_device.AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


# ---------------------------------------------------------------------------
# 1) Interlock contract
# ---------------------------------------------------------------------------


def test_completed_utterance_does_not_arm_a_tail():
    clock = ManualClock()
    half = HalfDuplexController(tail_seconds=0.35, clock=clock)

    half.begin_speaking()
    half.end_speaking(completed=True)

    assert half.is_speaking is False
    assert half.in_tail is False
    assert half.may_capture() is True


def test_unobserved_end_still_arms_the_tail():
    clock = ManualClock()
    half = HalfDuplexController(tail_seconds=0.35, clock=clock)

    half.begin_speaking()
    half.end_speaking()

    assert half.in_tail is True
    assert half.may_capture() is False

    clock.advance(0.35)
    assert half.may_capture() is True


def test_new_playback_re_arms_the_tail_even_after_a_completed_utterance():
    clock = ManualClock()
    half = HalfDuplexController(tail_seconds=0.35, clock=clock)

    half.begin_speaking()
    half.end_speaking(completed=True)
    assert half.may_capture() is True

    half.begin_speaking()
    assert half.may_capture() is False  # speaking again
    half.end_speaking()  # end not observed this time
    assert half.in_tail is True


def test_capture_is_still_refused_while_actually_speaking():
    """The safety interlock must not be weakened by the fix."""
    half = HalfDuplexController(clock=ManualClock())
    half.begin_speaking()

    assert half.may_capture() is False


def test_wait_until_capturable_returns_immediately_when_already_free():
    clock = ManualClock()
    sleeper = CountingSleeper(clock)
    half = HalfDuplexController(tail_seconds=0.35, clock=clock, sleeper=sleeper)

    half.begin_speaking()
    half.end_speaking(completed=True)

    assert half.wait_until_capturable() is True
    assert sleeper.calls == [], "waited despite the interlock already allowing capture"


def test_wait_until_capturable_waits_out_a_real_tail():
    clock = ManualClock()
    sleeper = CountingSleeper(clock)
    half = HalfDuplexController(tail_seconds=0.35, clock=clock, sleeper=sleeper)

    half.begin_speaking()
    half.end_speaking()  # tail armed, end unobserved

    assert half.wait_until_capturable() is True
    assert sleeper.calls, "did not wait for a tail that was genuinely active"
    assert clock.now >= 100.0 + 0.35


def test_wait_until_capturable_gives_up_at_its_bound():
    clock = ManualClock()
    sleeper = CountingSleeper(clock)
    half = HalfDuplexController(tail_seconds=10.0, clock=clock, sleeper=sleeper)
    half.begin_speaking()
    half.end_speaking()

    assert half.wait_until_capturable(timeout=0.1) is False
    assert clock.now < 100.0 + 10.0


def test_wait_until_capturable_is_bounded_by_speaking_state():
    """If playback never ends, waiting cannot hang forever."""
    clock = ManualClock()
    sleeper = CountingSleeper(clock)
    half = HalfDuplexController(tail_seconds=0.1, clock=clock, sleeper=sleeper)
    half.begin_speaking()

    assert half.wait_until_capturable(timeout=0.2) is False


# ---------------------------------------------------------------------------
# 2) TTS shim reports completion
# ---------------------------------------------------------------------------


class SilentBackend:
    backend_id = "stand-in"

    def synthesize(self, text, **kwargs):
        return b"RIFFyes"


def test_tts_reports_completion_for_synchronous_playback():
    clock = ManualClock()
    half = HalfDuplexController(tail_seconds=0.35, clock=clock)
    tts = VoicePipelineTts(SilentBackend(), half_duplex=half, player=lambda a: None)

    tts.speak(DEFAULT_CONFIRMATION)

    assert half.may_capture() is True


def test_tts_failure_still_arms_the_tail():
    class Broken:
        backend_id = "broken"

        def synthesize(self, text, **kwargs):
            raise RuntimeError("speaker exploded")

    clock = ManualClock()
    half = HalfDuplexController(tail_seconds=0.35, clock=clock)
    tts = VoicePipelineTts(Broken(), half_duplex=half, player=lambda a: None)

    with pytest.raises(RuntimeError):
        tts.speak("Yes?")

    # Playback may have been cut off mid-word; keep the tail.
    assert half.is_speaking is False
    assert half.in_tail is True


def test_tts_playback_failure_arms_the_tail_too():
    clock = ManualClock()
    half = HalfDuplexController(tail_seconds=0.35, clock=clock)
    tts = VoicePipelineTts(
        SilentBackend(),
        half_duplex=half,
        player=lambda a: (_ for _ in ()).throw(OSError("device removed")),
    )

    with pytest.raises(OSError):
        tts.speak("Yes?")

    assert half.is_speaking is False
    assert half.in_tail is True


# ---------------------------------------------------------------------------
# 3) Real capture right after a confirmation
# ---------------------------------------------------------------------------


def _install_stream(monkeypatch, stream):
    import sys

    monkeypatch.setitem(
        sys.modules,
        "sounddevice",
        SimpleNamespace(RawInputStream=lambda **kwargs: stream),
    )

    class _Manager:
        def describe(self):
            return SimpleNamespace(resolved=True, error="")

    return _Manager()


def test_capture_is_admitted_immediately_after_a_confirmation(monkeypatch):
    """The exact sequence that failed on the device."""
    clock = ManualClock()
    sleeper = CountingSleeper(clock)
    half = HalfDuplexController(tail_seconds=0.35, clock=clock, sleeper=sleeper)
    stream = FakeStream(frames=4)
    manager = _install_stream(monkeypatch, stream)
    tts = VoicePipelineTts(SilentBackend(), half_duplex=half, player=lambda a: None)
    capture = GuardedMicrophoneCapture(
        half_duplex=half, device_manager=manager, stop_on_silence=False
    )

    tts.speak("Yes?")  # confirmation finishes
    wav = capture.capture(max_seconds=0.2)  # command

    assert wav.startswith(b"RIFF")
    assert stream.opened == 1
    assert stream.closed == 1


def test_capture_during_playback_still_raises(monkeypatch):
    half = HalfDuplexController(clock=ManualClock())
    stream = FakeStream(frames=2)
    manager = _install_stream(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        half_duplex=half, device_manager=manager, stop_on_silence=False
    )

    half.begin_speaking()
    with pytest.raises(PlaybackInProgress):
        capture.capture(max_seconds=0.2)

    assert stream.opened == 0, "opened a stream while JARVIS was speaking"


# ---------------------------------------------------------------------------
# 4) End-to-end loop: wake -> "Yes?" -> capture -> ... -> listening
# ---------------------------------------------------------------------------


class FiringDetector:
    frame_bytes = 2560

    def __init__(self, *, fires: int = 1):
        self.fires = fires
        self.seen = 0

    def load(self):
        pass

    def process(self, frame):
        self.seen += 1
        return DetectionResult(
            detected=self.seen <= self.fires, score=0.81, threshold=0.5
        )

    def close(self):
        pass


class StubStream:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def read(self, chunk):
        return b"\x00" * 2560, False


class LoopRig:
    """Full loop with the real interlock and capture; faked edges only."""

    def __init__(self, *, transcript: str = "what is two plus two", fires: int = 1):
        self.clock = ManualClock()
        self.sleeper = CountingSleeper(self.clock)
        self.half = HalfDuplexController(
            tail_seconds=0.35, clock=self.clock, sleeper=self.sleeper
        )
        self.manager_describe = SimpleNamespace(
            describe=lambda: SimpleNamespace(resolved=True, error="")
        )
        self.played: list[bytes] = []
        self.tts = VoicePipelineTts(
            SilentBackend(), half_duplex=self.half, player=self.played.append
        )
        # Per-call capture used by the session; constructed with silence
        # detection off so each test controls how many frames are read.
        self._capture = GuardedMicrophoneCapture(
            half_duplex=self.half,
            device_manager=self.manager_describe,
            stop_on_silence=False,
        )
        self.transcript = transcript
        self.responded: list[str] = []
        self.stt_calls = 0

        self.session = VoiceSessionManager(
            detector=FiringDetector(fires=fires),
            audio_input=self,
            stt=self,
            tts=self.tts,
            respond=self._respond,
            config=VoiceSessionConfig(max_capture_seconds=2.0, cooldown_seconds=0.0),
            clock=self.clock,
            sleeper=lambda s: self.clock.advance(s),
        )
        self.supervisor = WakeSupervisor(
            manager=self.session,
            half_duplex=self.half,
            config=SupervisorConfig(max_attempts_per_turn=1),
        )
        self.listener = WakeListener(
            FiringDetector(fires=fires), stream_factory=lambda n: StubStream()
        )

    # -- session edges ----------------------------------------------------
    def capture(self, *, max_seconds: float) -> bytes:
        return self.capture_impl(max_seconds=max_seconds)

    def capture_impl(self, *, max_seconds: float) -> bytes:
        return self._capture.capture(max_seconds=max_seconds)

    def transcribe(self, audio, *, format="wav"):  # noqa: A002
        self.stt_calls += 1
        return SimpleNamespace(text=self.transcript)

    def _respond(self, text: str) -> str:
        self.responded.append(text)
        return f"answer: {text}"

    def build(self, *, stop_after_wakes: int = 1):
        events: list[tuple[str, str]] = []
        state = {"wakes": 0}

        loop = AssistantLoop(
            manager=self.session,
            listener=self.listener,
            supervisor=self.supervisor,
            stop_requested=lambda: state["wakes"] >= stop_after_wakes,
            on_event=lambda k, m: events.append((k, m)),
        )
        original = loop._run_turn  # noqa: SLF001

        def counted(token):
            state["wakes"] += 1
            return original(token)

        loop._run_turn = counted  # type: ignore[method-assign]  # noqa: SLF001
        return loop, events


def test_full_cycle_wake_confirmation_capture_stt_answer_and_back_to_listening(
    monkeypatch,
):
    from openjarvis.speech._audio_device import microphone_guard

    rig = LoopRig(transcript="what is two plus two")
    stream = FakeStream(frames=100)
    _install_stream(monkeypatch, stream)
    loop, events = rig.build(stop_after_wakes=1)
    loop.arm()

    stats = loop.run()

    kinds = [k for k, _ in events]
    assert "wake" in kinds and "ready" in kinds and "stopped" in kinds
    assert stats.wakes == 1
    assert stats.turns_completed == 1
    assert stats.failures == 0
    assert stats.last_error == ""
    # "Yes?" plus the spoken answer.
    assert len(rig.played) == 2
    assert rig.responded == ["what is two plus two"]
    assert rig.stt_calls == 1
    # Back to listening: still armed, no resident tail, mic free.
    assert rig.session.state is WakeState.ARMED
    assert rig.half.may_capture() is True
    assert microphone_guard.owner is None


def test_loop_does_not_fail_with_the_original_error_after_confirmation(monkeypatch):
    """The exact regression: this used to report 'cannot capture while ...'."""
    rig = LoopRig()
    stream = FakeStream(frames=100)
    _install_stream(monkeypatch, stream)
    loop, events = rig.build(stop_after_wakes=1)
    loop.arm()

    stats = loop.run()

    failed = [m for k, m in events if k == "failed"]
    assert not any("speaking" in m or "tail interval" in m for m in failed)
    assert "cannot capture while JARVIS is speaking" not in stats.last_error
    assert stats.turns_completed == 1


def test_loop_waits_out_a_tail_it_cannot_observe(monkeypatch):
    """If playback ends without reporting completion, the loop waits it out."""
    rig = LoopRig()
    stream = FakeStream(frames=100)
    _install_stream(monkeypatch, stream)
    # The confirmation goes through ``speak_fixed`` when the shim offers it, so
    # that is the path that must arm the unobserved tail here.
    rig.tts.speak_fixed = lambda text: (
        rig.half.begin_speaking(),
        rig.half.end_speaking(),
    )
    loop, _ = rig.build(stop_after_wakes=1)
    loop.arm()

    stats = loop.run()

    assert stats.turns_completed == 1
    # The tail armed at t=100 and the loop had to wait it out before capture.
    assert rig.sleeper.calls, "the loop never waited on the interlock"
    assert rig.clock.now >= 100.35


def test_stop_word_returns_to_listening_without_an_answer_utterance():
    from openjarvis.speech._assistant_loop import wrap_with_stop_words

    rig = LoopRig(transcript="stop")
    rig.session.replace_responder(wrap_with_stop_words(rig.session._respond))  # noqa: SLF001
    loop, _ = rig.build(stop_after_wakes=1)
    loop.arm()

    stats = loop.run()

    assert rig.responded == []
    assert stats.turns_completed == 0
    # Only "Yes?" was spoken; no answer.
    assert len(rig.played) == 1
    assert rig.session.state is WakeState.ARMED


def test_ctrl_c_style_stop_releases_the_microphone_and_detector():
    from openjarvis.speech._audio_device import microphone_guard

    rig = LoopRig(fires=50)  # would keep firing if not stopped
    loop, events = rig.build(stop_after_wakes=0)
    stop = {"now": False}
    loop._stop_requested = lambda: stop["now"]  # noqa: SLF001
    loop.arm()

    stop["now"] = True
    stats = loop.run()

    assert stats.wakes == 0
    assert microphone_guard.owner is None
    assert ("stopped", "listener closed") in events


def test_failure_in_capture_is_reported_and_releases_the_microphone():
    from openjarvis.speech._audio_device import microphone_guard

    rig = LoopRig()

    def explode(*, max_seconds: float) -> bytes:
        raise PlaybackInProgress("still speaking")

    rig.capture_impl = explode  # type: ignore[assignment]
    loop, events = rig.build(stop_after_wakes=1)
    loop.arm()

    stats = loop.run()

    assert stats.failures == 1
    assert any(k == "failed" for k, _ in events)
    assert microphone_guard.owner is None


def test_disarm_during_a_turn_stops_the_loop_and_releases_the_microphone():
    from openjarvis.speech._audio_device import microphone_guard

    rig = LoopRig(fires=5)

    def disarm_on_capture(*, max_seconds: float) -> bytes:
        rig.session.disarm()
        raise RuntimeError("disarmed")

    rig.capture_impl = disarm_on_capture  # type: ignore[assignment]
    loop, _ = rig.build(stop_after_wakes=5)
    loop.arm()

    loop.run()

    # The turn fails after the disarm; the loop must not resurrect the session.
    assert rig.session.state in (WakeState.DISARMED, WakeState.ERROR)
    assert rig.session.token is None
    assert microphone_guard.owner is None


def test_stop_while_the_answer_is_playing_is_a_clean_exit_not_a_failure(monkeypatch):
    """Regression: stopping JARVIS mid-sentence used to log an internal error.

    The user disarms while the reply is audible, which is what a stop button or
    hotkey does. The turn then tried to advance from DISARMED to COOLDOWN,
    raised ``InvalidTransition``, and the loop recorded it as a failure --
    ``errors=1`` for a perfectly normal interruption. It must instead be a
    clean stop with no failures counted.
    """
    from openjarvis.speech._audio_device import microphone_guard

    rig = LoopRig(fires=5)
    stream = FakeStream(frames=100)
    _install_stream(monkeypatch, stream)

    original_respond = rig.session._respond  # noqa: SLF001 - test seam

    def respond_then_disarm(text: str) -> str:
        reply = original_respond(text)
        # The reply is being spoken when the user stops it.
        rig.session.disarm(reason="user")
        return reply

    rig.session.replace_responder(respond_then_disarm)

    loop, events = rig.build(stop_after_wakes=5)
    loop.arm()
    stats = loop.run()

    assert stats.failures == 0, f"interruption counted as a failure: {stats}"
    assert rig.session.state is WakeState.DISARMED
    assert rig.session.token is None
    assert microphone_guard.owner is None


def test_repeated_wake_cycles_release_and_reacquire_microphone(monkeypatch):
    """Each cycle opens its own stream and leaves no owner behind for the next."""
    from openjarvis.speech._audio_device import microphone_guard

    class OwnershipStream(FakeStream):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.owners = []

        def __enter__(self):
            self.owners.append(microphone_guard.owner)
            return super().__enter__()

    rig = LoopRig(transcript="what is two plus two", fires=2)
    stream = OwnershipStream(frames=100)
    _install_stream(monkeypatch, stream)
    loop, _events = rig.build(stop_after_wakes=2)
    loop.arm()

    stats = loop.run()

    assert stats.wakes == 2
    assert stats.turns_completed == 2
    assert rig.responded == ["what is two plus two", "what is two plus two"]
    assert stream.opened == 2
    assert stream.closed == 2
    assert len(stream.owners) == 2
    assert all(owner for owner in stream.owners), "capture ran without the guard"
    assert microphone_guard.owner is None
    assert rig.session.state is WakeState.ARMED


# ---------------------------------------------------------------------------
# 5) Genuine concurrency: the latch must hold under real contention
# ---------------------------------------------------------------------------


def test_capture_from_another_thread_is_refused_while_speaking(monkeypatch):
    """Deterministic overlap: playback is held by the main thread."""
    half = HalfDuplexController(tail_seconds=0.0)
    stream = FakeStream(frames=2)
    manager = _install_stream(monkeypatch, stream)
    capture = GuardedMicrophoneCapture(
        half_duplex=half, device_manager=manager, stop_on_silence=False
    )

    half.begin_speaking()
    outcome: dict[str, object] = {}

    def attempt():
        try:
            capture.capture(max_seconds=0.2)
        except PlaybackInProgress as exc:
            outcome["error"] = exc
        except Exception as exc:  # noqa: BLE001 - any other error is a failure
            outcome["other"] = exc
        else:
            outcome["admitted"] = True

    thread = threading.Thread(target=attempt)
    thread.start()
    thread.join(timeout=5.0)
    half.end_speaking(completed=True)

    assert "admitted" not in outcome, "capture slipped through during playback"
    assert isinstance(outcome.get("error"), PlaybackInProgress)
    assert "other" not in outcome
    assert stream.opened == 0, "opened a stream while JARVIS was speaking"


def test_speaking_latch_is_visible_from_another_thread():
    half = HalfDuplexController(tail_seconds=0.0)
    half.begin_speaking()
    seen = {}

    def watcher():
        seen["speaking"] = half.is_speaking
        seen["may_capture"] = half.may_capture()

    thread = threading.Thread(target=watcher)
    thread.start()
    thread.join(timeout=5.0)
    half.end_speaking(completed=True)

    assert seen == {"speaking": True, "may_capture": False}
    assert half.may_capture() is True
