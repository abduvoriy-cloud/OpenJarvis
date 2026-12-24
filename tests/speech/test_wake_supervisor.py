"""Tests for bounded supervision and recovery.

No real sleeping, no microphone, no threads. The supervisor's contract is that
it never re-arms and never restarts capture on its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_supervisor import (
    PERMANENT,
    TRANSIENT,
    RecoveryOutcome,
    SupervisorConfig,
    WakeSupervisor,
)

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


@dataclass
class FakeAudio:
    error: Exception | None = None
    errors: list[Exception] = field(default_factory=list)
    calls: int = 0

    def capture(self, *, max_seconds: float) -> bytes:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        if self.error is not None:
            raise self.error
        return b"RIFFaudio"


@dataclass
class FakeStt:
    text: str = "hello"
    error: Exception | None = None

    def transcribe(self, audio, *, format="wav"):  # noqa: A002
        if self.error is not None:
            raise self.error
        return _R(self.text)


@dataclass
class _R:
    text: str


@dataclass
class FakeTts:
    error: Exception | None = None
    spoken: list[str] = field(default_factory=list)

    def speak(self, text: str) -> None:
        if self.error is not None:
            raise self.error
        self.spoken.append(text)


class FakeSleeper:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)


class FakeGuard:
    def __init__(self) -> None:
        self.owner = None


class FakeHalfDuplex:
    def __init__(self) -> None:
        self.is_speaking = False


def _manager(audio=None, stt=None, tts=None):
    return VoiceSessionManager(
        detector=type("D", (), {"process": lambda self, f: _quiet()})(),
        audio_input=audio or FakeAudio(),
        stt=stt or FakeStt(),
        tts=tts or FakeTts(),
        respond=lambda t: f"reply {t}",
        config=VoiceSessionConfig(cooldown_seconds=0.0),
        clock=lambda: 0.0,
        sleeper=lambda s: None,
    )


def _quiet():
    from openjarvis.speech._wake_word import DetectionResult

    return DetectionResult(detected=False, score=0.0, threshold=0.5)


def _supervisor(manager, *, sleeper=None, **kwargs):
    defaults = dict(
        manager=manager,
        guard=FakeGuard(),
        half_duplex=FakeHalfDuplex(),
        sleeper=sleeper or FakeSleeper(),
    )
    defaults.update(kwargs)
    return WakeSupervisor(**defaults)


# ---------------------------------------------------------------------------
# Status reporting
# ---------------------------------------------------------------------------


def test_status_reports_default_disabled_state() -> None:
    supervisor = _supervisor(_manager())

    status = supervisor.status()

    assert status.state == "disabled"
    assert status.armed is False
    assert status.microphone_owned is False
    assert status.tts_active is False


def test_status_reports_unavailable_detector() -> None:
    supervisor = _supervisor(
        _manager(), detector_available=False, detector_reason="not installed"
    )

    status = supervisor.status()

    assert status.detector_available is False
    assert status.detector_reason == "not installed"


def test_status_reports_microphone_owner() -> None:
    guard = FakeGuard()
    guard.owner = "push-to-talk"
    supervisor = _supervisor(_manager(), guard=guard)

    status = supervisor.status()

    assert status.microphone_owned is True
    assert status.microphone_owner == "push-to-talk"


def test_status_reports_tts_active() -> None:
    half = FakeHalfDuplex()
    half.is_speaking = True
    supervisor = _supervisor(_manager(), half_duplex=half)

    assert supervisor.status().tts_active is True


def test_status_serializes() -> None:
    payload = _supervisor(_manager()).status().as_dict()

    assert payload["state"] == "disabled"
    assert isinstance(payload["armed"], bool)


# ---------------------------------------------------------------------------
# Refuses to run when the detector is unavailable
# ---------------------------------------------------------------------------


def test_unavailable_detector_disarms_without_capture() -> None:
    audio = FakeAudio()
    manager = _manager(audio=audio)
    token = manager.arm()
    supervisor = _supervisor(
        manager, detector_available=False, detector_reason="openwakeword missing"
    )

    outcome, text = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.DISARMED
    assert "openwakeword" in text
    assert audio.calls == 0, "captured audio for a detector that cannot fire"


# ---------------------------------------------------------------------------
# Bounded retry
# ---------------------------------------------------------------------------


def test_transient_failure_is_retried_once() -> None:
    audio = FakeAudio(errors=[OSError("device hiccup")])
    manager = _manager(audio=audio)
    token = manager.arm()
    sleeper = FakeSleeper()
    supervisor = _supervisor(manager, sleeper=sleeper)

    outcome, text = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.RETRIED_OK
    assert text == "reply hello"
    assert audio.calls == 2
    assert sleeper.sleeps == [0.25]


def test_permanent_failure_is_not_retried() -> None:
    """A detector/unavailable error must not be retried."""
    stt = FakeStt(error=ValueError("bad config"))
    manager = _manager(stt=stt)
    token = manager.arm()
    sleeper = FakeSleeper()
    supervisor = _supervisor(manager, sleeper=sleeper)

    outcome, _ = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.REJECTED
    assert sleeper.sleeps == []


def test_backoff_is_capped() -> None:
    audio = FakeAudio(errors=[OSError("a"), OSError("b"), OSError("c")])
    manager = _manager(audio=audio)
    token = manager.arm()
    sleeper = FakeSleeper()
    supervisor = _supervisor(
        manager,
        sleeper=sleeper,
        config=SupervisorConfig(
            max_attempts_per_turn=3,
            base_backoff_seconds=2.0,
            max_backoff_seconds=3.0,
            max_consecutive_failures=99,
        ),
    )

    supervisor.run_turn(token=token)

    assert all(delay <= 3.0 for delay in sleeper.sleeps)


def test_stale_token_is_rejected_without_retry() -> None:
    manager = _manager()
    manager.arm()
    manager.disarm()
    sleeper = FakeSleeper()
    supervisor = _supervisor(manager, sleeper=sleeper)

    outcome, _ = supervisor.run_turn(token="stale")

    assert outcome is RecoveryOutcome.REJECTED
    assert sleeper.sleeps == []


# ---------------------------------------------------------------------------
# Give-up and no self-recovery
# ---------------------------------------------------------------------------


def test_repeated_failure_disarms_and_stops() -> None:
    audio = FakeAudio(error=ValueError("permanent"))
    manager = _manager(audio=audio)
    supervisor = _supervisor(
        manager,
        config=SupervisorConfig(max_consecutive_failures=2),
    )

    # Under the threshold the session is restored to ARMED, so the same token
    # stays usable for the next turn. Only the threshold disarms, and that is
    # what the second iteration must prove. (Re-arming here would be rejected
    # as an invalid transition from armed to arming.)
    token = manager.arm()
    for _ in range(2):
        outcome, _ = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.DISARMED
    assert manager.state is WakeState.DISARMED
    assert supervisor.is_given_up is False  # disarmed cleanly, not ERROR
    assert supervisor.status().consecutive_failures == 2


def test_supervisor_never_rearms_automatically() -> None:
    manager = _manager()
    token = manager.arm()
    supervisor = _supervisor(
        manager, config=SupervisorConfig(max_consecutive_failures=1)
    )
    # Make the detector actually fail.
    manager._detector.process = lambda frame: (_ for _ in ()).throw(
        RuntimeError("boom")
    )

    # Force an error path.
    manager.offer_frame(b"\x00", token=token)
    assert manager.state is WakeState.ERROR

    # Supervisor status reflects it; nothing auto-arms, no new token appears.
    assert supervisor.status().state == "error"
    assert supervisor.status().armed is False
    # Recovering requires an explicit caller decision; the supervisor itself
    # never calls arm(), so a second arm is the only way forward.
    new_token = manager.arm()
    assert new_token.value != token.value
    assert manager.state is WakeState.ARMED


def test_success_resets_failure_counter() -> None:
    audio = FakeAudio(errors=[OSError("hiccup")])
    manager = _manager(audio=audio)
    supervisor = _supervisor(manager)
    token = manager.arm()

    supervisor.run_turn(token=token)
    status = supervisor.status()

    assert status.consecutive_failures == 0
    assert status.completed_turns == 1


def test_cancelled_capture_is_permanent() -> None:
    from openjarvis.speech._voice_pipeline import CaptureCancelled

    audio = FakeAudio(error=CaptureCancelled("session gone"))
    manager = _manager(audio=audio)
    token = manager.arm()
    sleeper = FakeSleeper()
    supervisor = _supervisor(manager, sleeper=sleeper)

    supervisor.run_turn(token=token)

    assert sleeper.sleeps == [], "retried a cancelled capture"


def test_classification_is_conservative() -> None:
    from openjarvis.speech._wake_supervisor import _classify

    assert _classify(OSError("x")) == TRANSIENT
    assert _classify(TimeoutError()) == TRANSIENT
    assert _classify(ValueError("x")) == PERMANENT
    assert _classify(RuntimeError("x")) == PERMANENT
