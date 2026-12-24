"""Stop commands must end the voice session, not just increment a counter.

The defect this pins: ``_classify_outcome`` recognised a stop phrase, incremented
``stats.stop_commands``, and emitted a ``"stop"`` event that nothing consumed.
``_should_continue`` never looked at either, so the loop armed again and kept
listening. The observable symptom was a session that printed "1 stop command"
and then needed Ctrl+C to exit.

Everything here is microphone-free: the stream, capture, STT and TTS are fakes,
and ``stop_requested`` is always false, so the *only* thing that can end these
sessions is the stop command itself.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.speech._assistant_loop import (
    AssistantLoop,
    is_stop_command,
    strip_wake_prefix,
    wrap_with_stop_words_tracking,
)
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_listener import WakeListener
from openjarvis.speech._wake_supervisor import SupervisorConfig, WakeSupervisor
from openjarvis.speech._wake_word import DetectionResult

FRAME = b"\x00" * 2560

STOP_PHRASES = [
    "stop",
    "goodbye",
    "Stop.",
    "Jarvis, stop",
    "Good bye, close yourself",
]
NON_STOP_PHRASES = [
    "what time is it",
    "hello there",
    "turn on the lights",
    "I said goodbye to my friend, can you close the door",
]


# ---------------------------------------------------------------------------
# Fakes (no device, no model, no network)
# ---------------------------------------------------------------------------


class Detector:
    """Fires ``detections`` times, then stays quiet.

    Running dry is a real, legitimate loop exit: ``listen_until_detection``
    returns ``None`` and ``run`` breaks. That lets a "must keep listening" test
    terminate on the stream's own terms rather than on a stop signal, which
    would make the assertion circular.
    """

    frame_bytes = 2560

    def __init__(self, *, detections: int = 10**9) -> None:
        self._n = 0
        self._detections = detections
        self.resets = 0
        self.closed = 0

    def load(self) -> None:
        pass

    def process(self, frame):
        self._n += 1
        return DetectionResult(
            detected=self._n % 2 == 1, score=0.9, threshold=0.5
        )

    def reset(self) -> None:
        self.resets += 1
        self._n = 0

    def close(self) -> None:
        self.closed += 1


class DetectThenSilence(Detector):
    """Fires on the first frame it sees, then answers every frame with quiet."""

    frame_bytes = 2560

    def __init__(self, *, detections: int) -> None:
        super().__init__()
        self._remaining = detections

    def process(self, frame):
        self._n += 1
        if self._remaining > 0:
            self._remaining -= 1
            return DetectionResult(detected=True, score=0.9, threshold=0.5)
        return DetectionResult(detected=False, score=0.0, threshold=0.5)


class Stream:
    """A finite listening stream.

    The real stream blocks until audio arrives, so an endless fake plus a
    detector that has gone quiet would spin forever -- that would be a bug in
    the test, not the code. This one serves a fixed budget per open and then
    raises ``StopIteration``, which the listener already normalises to
    ``ListenerUnavailable``. That is the same path a real unplugged device takes,
    so "kept listening, then the stream died" is an honest exit for the
    negative-control tests.
    """

    def __init__(self, *, reads_per_open: int = 40) -> None:
        self.opened = 0
        self.closed = 0
        self.reads = 0
        self._budget = reads_per_open
        self._left = reads_per_open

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


class Capture:
    def __init__(self, owner: str = "wake-command") -> None:
        self.calls = 0
        self.owner = owner
        self.owners_at_capture: list[str | None] = []

    def capture(self, *, max_seconds: float) -> bytes:
        from openjarvis.speech._audio_device import microphone_guard

        self.calls += 1
        self.owners_at_capture.append(microphone_guard.owner)
        # Claim the device for the duration of the capture, like the real one.
        with microphone_guard.hold(self.owner):
            return b"RIFFcaptured"


class Stt:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    def transcribe(self, audio, *, format: str = "wav"):
        self.calls += 1
        return SimpleNamespace(text=self.text)


class Tts:
    def __init__(self) -> None:
        self.spoken: list[str] = []

    def speak(self, text: str) -> None:
        self.spoken.append(text)

    def wait_until_capturable(self, timeout=None):
        return True


@pytest.fixture(autouse=True)
def _guard():
    from openjarvis.speech import _audio_device

    guard = _audio_device.AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


class Rig:
    """A real loop over fake edges, with no external stop signal."""

    def __init__(self, transcript: str, *, max_turns: int = 6) -> None:
        self.transcript = transcript
        self.events: list[tuple[str, str]] = []
        self.signals: list[bool] = []
        # Enough detections for every turn this test could take, then silence
        # ends the listen legitimately. The loop's own stop logic is what must
        # terminate a stop-phrase test; this only bounds the others.
        self.detector = DetectThenSilence(detections=max_turns)
        self.stream = Stream()
        self.capture = Capture()
        self.stt = Stt(transcript)
        self.tts = Tts()
        self.session = VoiceSessionManager(
            detector=self.detector,
            audio_input=self.capture,
            stt=self.stt,
            tts=self.tts,
            respond=lambda t: "answer",
            config=VoiceSessionConfig(cooldown_seconds=0.0),
        )
        self.session.replace_responder(
            wrap_with_stop_words_tracking(
                lambda t: "answer", on_stop=lambda: self.signals.append(True)
            )
        )
        self.listener = WakeListener(
            self.detector, stream_factory=lambda n: self.stream
        )
        self.turns = {"n": 0}
        self.loop = AssistantLoop(
            manager=self.session,
            listener=self.listener,
            supervisor=WakeSupervisor(
                manager=self.session,
                config=SupervisorConfig(max_attempts_per_turn=1),
            ),
            confirm="",
            stop_requested=lambda: False,  # Ctrl+C never happens in a test
            on_event=lambda k, m: self.events.append((k, m)),
            stop_word_source=self.signals,
        )
        original = self.loop._run_turn  # noqa: SLF001

        def counted(token):
            self.turns["n"] += 1
            if self.turns["n"] > max_turns:  # pragma: no cover - regression only
                raise AssertionError(
                    f"loop never stopped after {self.transcript!r}"
                )
            return original(token)

        self.loop._run_turn = counted  # type: ignore[method-assign]  # noqa: SLF001

    def run(self):
        self.loop.arm()
        token_before = self.session.token
        stats = self.loop.run()
        return stats, token_before


# ---------------------------------------------------------------------------
# 1) Matcher table
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("phrase", STOP_PHRASES)
def test_stop_phrases_are_recognised_after_wake_prefix_removal(phrase):
    assert is_stop_command(strip_wake_prefix(phrase) or phrase)


@pytest.mark.parametrize("phrase", NON_STOP_PHRASES)
def test_non_stop_phrases_are_not_recognised(phrase):
    assert not is_stop_command(strip_wake_prefix(phrase) or phrase)


# ---------------------------------------------------------------------------
# 2) A stop command ends the loop by itself
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("phrase", STOP_PHRASES)
def test_stop_phrase_ends_the_session_without_an_external_signal(phrase):
    rig = Rig(phrase)
    stats, token_before = rig.run()

    assert stats.wakes == 1, f"{phrase!r} did not end the session"
    assert stats.stop_commands == 1
    assert stats.turns_completed == 0, "a stop word must not be answered"
    assert rig.turns["n"] == 1, "the loop started a second turn after stopping"
    assert rig.capture.calls == 1
    assert token_before is not None


@pytest.mark.parametrize("phrase", STOP_PHRASES)
def test_stop_phrase_emits_a_consumed_event(phrase):
    rig = Rig(phrase)
    rig.run()

    kinds = [kind for kind, _ in rig.events]
    assert "stop" in kinds, "the CLI has nothing to print for a stop command"
    assert kinds[-1] == "stopped", "the listener must still close down"


@pytest.mark.parametrize("phrase", NON_STOP_PHRASES)
def test_a_normal_command_does_not_end_the_session(phrase):
    """Negative control: only a stop phrase may terminate the loop."""
    rig = Rig(phrase, max_turns=3)
    stats, _ = rig.run()

    assert stats.stop_commands == 0
    assert stats.wakes == 3, "the loop stopped on a non-stop phrase"
    assert all(kind != "stop" for kind, _ in rig.events)


def test_empty_transcript_does_not_end_the_session():
    rig = Rig("", max_turns=2)
    stats, _ = rig.run()

    assert stats.empty_transcripts == 2
    assert stats.stop_commands == 0
    assert stats.wakes == 2


# ---------------------------------------------------------------------------
# 3) Cleanup on a stop-command exit
# ---------------------------------------------------------------------------


def test_stop_command_disarms_the_session_and_drops_the_token():
    rig = Rig("stop")
    stats, token_before = rig.run()

    assert rig.session.state is WakeState.DISARMED
    assert rig.session.token is None, "a live token survived a clean stop"
    assert token_before is not None
    assert not rig.session.is_current(token_before)
    assert rig.session.snapshot().last_error == ""


def test_stop_command_releases_the_microphone():
    from openjarvis.speech._audio_device import microphone_guard

    rig = Rig("stop")
    rig.run()

    assert microphone_guard.owner is None, "the microphone leaked after stopping"


def test_stop_command_closes_the_listener():
    rig = Rig("stop")
    rig.run()

    assert rig.detector.closed == 1, "detector was not closed on exit"
    assert rig.stream.closed == rig.stream.opened, "a stream was left open"


def test_stop_command_leaves_the_capture_window_usable_again():
    """After stopping, the guard is free: nothing is holding the device."""
    from openjarvis.speech._audio_device import microphone_guard

    rig = Rig("stop")
    rig.run()

    # Re-acquire immediately: a leaked owner would raise here.
    with microphone_guard.hold("after"):
        assert microphone_guard.owner == "after"
    assert microphone_guard.owner is None


def test_stop_command_does_not_depend_on_the_cli_finally_block():
    """The guarantee lives in the loop, not in the CLI's cleanup.

    A host that never calls ``loop.disarm()`` must still be left with no token.
    """
    rig = Rig("goodbye")
    rig.loop.arm()
    rig.loop.run()  # deliberately no disarm() afterwards

    assert rig.session.token is None
    assert rig.session.state is WakeState.DISARMED


def test_run_returns_normally_rather_than_raising():
    """The CLI must be able to print a summary, which needs a return value."""
    rig = Rig("Stop.")
    rig.loop.arm()

    stats = rig.loop.run()

    assert stats.stop_commands == 1
    assert stats.wakes == 1


def test_the_listener_is_not_left_waiting_for_more_audio():
    """``should_continue`` is the listener's own stop signal."""
    rig = Rig("stop")
    rig.run()

    # One listen call, closed after the single detection frame.
    assert rig.stream.opened == 1
    assert rig.stream.closed == 1


# ---------------------------------------------------------------------------
# 4) The stop-hit flag is per-session state, not sticky global state
# ---------------------------------------------------------------------------


def test_stop_hit_starts_clear_and_is_only_set_by_a_stop_phrase():
    rig = Rig("what time is it", max_turns=1)
    rig.loop.arm()
    rig.loop.run()

    assert rig.loop._stop_hit is False  # noqa: SLF001

    stop_rig = Rig("stop")
    stop_rig.run()
    assert stop_rig.loop._stop_hit is True  # noqa: SLF001


def test_a_fresh_loop_can_run_after_a_stopped_one():
    """Two runs of distinct loops must not leak the flag between them."""
    first = Rig("stop")
    first.run()

    second = Rig("what time is it", max_turns=2)
    stats, _ = second.run()

    assert stats.wakes == 2
    assert stats.stop_commands == 0
