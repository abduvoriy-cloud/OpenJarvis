"""Always-ready pause/resume/stop behaviour at the loop and supervisor seams."""

from __future__ import annotations

from types import SimpleNamespace

from openjarvis.speech._assistant_loop import AssistantLoop
from openjarvis.speech._voice_pipeline import CaptureCancelled
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_supervisor import (
    RecoveryOutcome,
    SupervisorConfig,
    WakeSupervisor,
)
from openjarvis.speech._wake_word import DetectionResult


class Detector:
    frame_bytes = 2560

    def process(self, frame):
        return DetectionResult(detected=True, score=0.9, threshold=0.5)

    def reset(self) -> None:
        pass

    def close(self) -> None:
        pass


class Capture:
    def capture(self, *, max_seconds: float) -> bytes:
        return b"RIFF-fake"


class Stt:
    def transcribe(self, audio, *, format="wav"):
        return SimpleNamespace(text="hello")


class Tts:
    def __init__(self) -> None:
        self.spoken: list[str] = []

    def speak(self, text: str) -> None:
        self.spoken.append(text)

    def wait_until_capturable(self, timeout=None) -> bool:
        return True


class Listener:
    def __init__(self) -> None:
        self.calls = 0
        self.audio_gaps = 0

    def prepare(self) -> None:
        pass

    def listen_until_detection(self, *, should_continue, on_frame=None):
        self.calls += 1
        if not should_continue():
            return None
        return DetectionResult(detected=True, score=0.9, threshold=0.5)

    def close(self) -> None:
        pass


def _real_loop(*, pause, stop):
    events: list[tuple[str, str]] = []
    tts = Tts()
    manager = VoiceSessionManager(
        detector=Detector(),
        audio_input=Capture(),
        stt=Stt(),
        tts=tts,
        respond=lambda text: "hi",
        config=VoiceSessionConfig(cooldown_seconds=0.0),
    )
    listener = Listener()
    supervisor = WakeSupervisor(
        manager=manager,
        config=SupervisorConfig(max_attempts_per_turn=1),
        cancel_requested=lambda: bool(pause() or stop()),
    )
    loop = AssistantLoop(
        manager=manager,
        listener=listener,
        supervisor=supervisor,
        confirm="",
        stop_requested=stop,
        pause_requested=pause,
        on_event=lambda kind, message: events.append((kind, message)),
    )
    return loop, manager, listener, events


def test_loop_parks_while_paused_then_resumes_without_losing_session() -> None:
    flag = {"paused": True, "turns": 0}
    loop, manager, listener, captured = _real_loop(
        pause=lambda: flag["paused"],
        stop=lambda: flag["turns"] >= 1,
    )

    def on_event(kind, message):
        captured.append((kind, message))
        if kind == "paused":
            flag["paused"] = False

    loop._on_event = on_event  # noqa: SLF001
    original_run_turn = loop._run_turn  # noqa: SLF001

    def counted(token):
        result = original_run_turn(token)
        flag["turns"] += 1
        return result

    loop._run_turn = counted  # type: ignore[method-assign]  # noqa: SLF001
    loop.arm()
    stats = loop.run()

    kinds = [kind for kind, _ in captured]
    assert kinds.count("paused") == 1
    assert kinds.count("resumed") == 1
    assert kinds.index("paused") < kinds.index("resumed") < kinds.index("wake")
    assert listener.calls == 1
    assert stats.wakes == 1
    assert stats.turns_completed == 1
    assert stats.failures == 0
    # Same armed session and token survived the pause.
    assert manager.state is WakeState.ARMED
    assert manager.token is not None


def test_pause_while_stopped_returns_without_resuming() -> None:
    loop, manager, listener, events = _real_loop(
        pause=lambda: True,
        stop=lambda: True,
    )
    loop.arm()

    assert loop._wait_while_paused() is False  # noqa: SLF001
    kinds = [kind for kind, _ in events]
    assert kinds == ["paused"]
    assert listener.calls == 0


def test_supervisor_treats_user_pause_cancellation_as_clean() -> None:
    class RaisingAudio:
        def capture(self, *, max_seconds):
            raise CaptureCancelled("session invalidated during capture")

    manager = VoiceSessionManager(
        detector=Detector(),
        audio_input=RaisingAudio(),
        stt=Stt(),
        tts=Tts(),
        respond=lambda text: "hi",
        config=VoiceSessionConfig(cooldown_seconds=0.0),
    )
    token = manager.arm()
    sleeps: list[float] = []
    supervisor = WakeSupervisor(
        manager=manager,
        config=SupervisorConfig(max_attempts_per_turn=2),
        sleeper=sleeps.append,
        cancel_requested=lambda: True,
    )

    outcome, text = supervisor.run_turn(token=token)

    assert outcome is RecoveryOutcome.COMPLETED
    assert text == ""
    assert manager.state is WakeState.ARMED
    assert manager.token is token
    assert supervisor.status().consecutive_failures == 0
    assert sleeps == [], "pause cancellation was retried"


def test_paused_turn_is_not_counted_as_failure_or_empty_capture() -> None:
    events: list[tuple[str, str]] = []

    class Supervisor:
        def run_turn(self, *, token):
            return RecoveryOutcome.COMPLETED, ""

    manager = SimpleNamespace(
        last_turn_timing=None,
        tts=SimpleNamespace(),
        snapshot=lambda: SimpleNamespace(last_error=""),
        state=WakeState.ARMED,
        token=SimpleNamespace(value="t"),
    )
    loop = AssistantLoop(
        manager=manager,
        listener=object(),
        supervisor=Supervisor(),
        confirm="",
        pause_requested=lambda: True,
        on_event=lambda kind, message: events.append((kind, message)),
    )

    outcome = loop._run_turn(object())  # noqa: SLF001

    assert outcome is RecoveryOutcome.COMPLETED
    assert loop.stats.failures == 0
    assert loop.stats.empty_transcripts == 0
    assert loop.stats.empty_captures == 0
    assert events == []
