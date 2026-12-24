"""Continuous-conversation behaviour: one wake, many turns, clean exit.

These tests exercise the *conversation layer* end to end, through the real
:class:`VoiceSessionManager`, :class:`WakeSupervisor` and
:class:`AssistantLoop`. Only the four audio edges are faked (detector, stream,
capture, STT/TTS), which is the same seam ``test_wake_reliability.py`` uses:

* the detector fires **exactly once** for the whole session. If a follow-up
  needed another wake word, the listener would have nothing to detect and the
  test would hang or produce no turn -- so "no second wake" is proven by
  construction rather than by inspecting a flag;
* capture returns canned audio and a queued transcript, so a turn costs
  microseconds and a failure can be injected at an exact turn.

Every listening call is bounded by ``stop_requested`` (a turn budget), so a
regression fails an assertion instead of hanging the suite.
"""

from __future__ import annotations

import random
from types import SimpleNamespace

import pytest

from openjarvis.speech._assistant_loop import (
    AssistantLoop,
    LocalResponder,
    is_stop_command,
    wrap_with_conversation_control,
)
from openjarvis.speech._conversation import (
    ACKNOWLEDGEMENTS,
    AcknowledgementPicker,
    ConversationLimits,
    ConversationWindow,
    is_conversation_exit,
    normalize_utterance,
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


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class OneShotDetector:
    """Fires ``times`` times for the whole process, then stays quiet.

    ``reset`` deliberately does **not** re-arm it: that models a session where
    the user says "Hey Jarvis" a single time. A follow-up that needed the wake
    word again would never be detected, so these tests cannot accidentally pass
    by re-waking.

    ``times`` exists only for the recovery tests, where the three-strike policy
    needs three *separate* wakes to reach its threshold.
    """

    frame_bytes = 2560

    def __init__(self, times: int = 1) -> None:
        self.remaining = times
        self.scored = 0
        self.resets = 0
        self.closed = 0

    @property
    def fired(self) -> bool:
        return self.remaining <= 0

    def load(self) -> None:
        return None

    def process(self, frame):
        self.scored += 1
        if self.remaining <= 0:
            return DetectionResult(detected=False, score=0.0, threshold=0.5)
        self.remaining -= 1
        return DetectionResult(detected=True, score=0.9, threshold=0.5)

    def reset(self) -> None:
        self.resets += 1

    def close(self) -> None:
        self.closed += 1


class EndlessStream:
    """An open stream that always yields one complete frame.

    ``on_read`` lets the rig stop a listen that is waiting for a wake word that
    will never come; without it a test would block forever in the real listener
    loop after its scripted turns ran out.
    """

    def __init__(self, on_read=None) -> None:
        self.opened = 0
        self.closed = 0
        self.reads = 0
        self._on_read = on_read

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return None

    def read(self, n):
        self.reads += 1
        if self._on_read is not None:
            self._on_read(self.reads)
        return FRAME, False


class ScriptedTts:
    """Records speech, and can fail or be interrupted on a chosen phrase."""

    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.fail_on: str = ""
        self.interrupt_after: str = ""
        self._stop = False

    def speak(self, text: str) -> None:
        if self.fail_on and self.fail_on in text:
            raise RuntimeError("speaker unavailable")
        self.spoken.append(text)
        if self.interrupt_after and self.interrupt_after in text:
            self._stop = True

    @property
    def stop_requested(self) -> bool:
        return self._stop

    def clear_stop(self) -> None:
        self._stop = False

    def wait_until_capturable(self, timeout=None) -> bool:
        return True


class Rig:
    """Real manager + supervisor + loop, fake audio edges.

    ``transcripts`` is the queue of things the user says, in order: index 0 is
    the command after the wake word, index 1 the first follow-up, and so on.
    An empty string is a capture that produced no speech.
    """

    def __init__(
        self,
        *,
        transcripts=(),
        capture_errors=(),
        limits=None,
        stop_after: int = 6,
        interrupt_source=None,
        reset_context=None,
        stt_fail_on: str = "",
        wakes: int = 1,
        max_attempts: int = 1,
        capture_heard=None,
        stop_ends_session: bool = True,
        respond=None,
    ) -> None:
        self.events: list[tuple[str, str]] = []
        self.transcripts = list(transcripts)
        self.capture_errors = list(capture_errors)
        #: Optional per-capture measured speech flags. When omitted the fake
        #: exposes no capture report (historical behaviour: unknown speech).
        self.capture_heard = (
            list(capture_heard) if capture_heard is not None else None
        )
        self.last_report = None
        self.capture_calls = 0
        self.stt_calls = 0
        self.stt_fail_on = stt_fail_on
        #: Set when a listen has scored enough silent frames that waiting for a
        #: wake word that will never come is pointless. Keeps every test bounded.
        self.quiet = False
        self.tts = ScriptedTts()
        self.detector = OneShotDetector(wakes)
        self.turns_run = 0
        self.stop_after = stop_after
        self.session = VoiceSessionManager(
            detector=self.detector,
            audio_input=self,
            stt=self,
            tts=self.tts,
            respond=self._respond if respond is None else respond,
            config=VoiceSessionConfig(cooldown_seconds=0.0),
        )
        self.supervisor = WakeSupervisor(
            manager=self.session,
            config=SupervisorConfig(max_attempts_per_turn=max_attempts),
            sleeper=lambda s: None,
        )
        self.listener = WakeListener(self.detector, stream_factory=self._stream)
        self.conversation = ConversationWindow(limits or ConversationLimits())
        self.loop = AssistantLoop(
            manager=self.session,
            listener=self.listener,
            supervisor=self.supervisor,
            conversation=self.conversation,
            stop_requested=lambda: self.turns_run >= self.stop_after or self.quiet,
            on_event=lambda k, m: self.events.append((k, m)),
            stop_word_source=self._stop_report,
            exit_word_source=self._exit_report,
            interrupt_source=interrupt_source or (lambda: ""),
            reset_context=reset_context,
            stop_ends_session=stop_ends_session,
        )
        original = self.loop._run_turn  # noqa: SLF001

        def counted(token, **kwargs):
            result = original(token, **kwargs)
            self.turns_run += 1
            return result

        self.loop._run_turn = counted  # type: ignore[method-assign]  # noqa: SLF001

    # manager edges -------------------------------------------------------
    _stop_report: list[bool] = []
    _exit_report: list[bool] = []

    def __new__(cls, *args, **kwargs):  # type: ignore[override]
        # Two separate report channels per instance, not shared class state.
        instance = super().__new__(cls)
        instance._stop_report = []
        instance._exit_report = []
        return instance

    def _stream(self, blocksize):
        self.quiet = False
        return EndlessStream(on_read=self._frame_read)

    def _frame_read(self, reads: int) -> None:
        # 64 frames is ~5 s of fake audio; the detector has nothing left to say.
        if reads >= 64:
            self.quiet = True

    def capture(self, *, max_seconds: float) -> bytes:
        self.capture_calls += 1
        self.last_report = None
        if self.capture_errors:
            error = self.capture_errors.pop(0)
            if error is not None:
                raise error
        if self.capture_heard is not None and self.capture_heard:
            heard = bool(self.capture_heard.pop(0))
            self.last_report = SimpleNamespace(
                speech_detected=heard,
                reason="speech-then-silence" if heard else "startup-timeout",
            )
        return b"RIFFcaptured"

    def transcribe(self, audio, *, format="wav"):  # noqa: A002
        self.stt_calls += 1
        if self.stt_fail_on and self.stt_calls == 2:
            raise RuntimeError("recogniser crashed")
        text = self.transcripts.pop(0) if self.transcripts else ""
        return SimpleNamespace(text=text)

    def _respond(self, text: str) -> str:
        if is_conversation_exit(text):
            self._exit_report.append(True)
            return ""
        if is_stop_command(text):
            self._stop_report.append(True)
            return ""
        return f"answer to {text}"

    def run(self):
        self.loop.arm()
        return self.loop.run()

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.events]


@pytest.fixture(autouse=True)
def _guard():
    from openjarvis.speech import _audio_device

    guard = _audio_device.AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


# ---------------------------------------------------------------------------
# 1) Acknowledgements
# ---------------------------------------------------------------------------


def test_acknowledgements_never_repeat_consecutively():
    picker = AcknowledgementPicker(rng=random.Random(11))

    spoken = [picker.next_phrase() for _ in range(40)]

    assert set(spoken) <= set(ACKNOWLEDGEMENTS)
    assert all(a != b for a, b in zip(spoken, spoken[1:])), spoken
    assert len(set(spoken)) > 1, "the picker did not vary at all"


def test_acknowledgement_selection_is_deterministic_with_a_chooser():
    picks = iter(["first", "second", "third"])
    picker = AcknowledgementPicker(
        ["a", "b", "c"], chooser=lambda candidates: next(picks)
    )

    assert [picker.next_phrase() for _ in range(3)] == ["first", "second", "third"]


def test_a_single_phrase_is_allowed_to_repeat():
    picker = AcknowledgementPicker(["Yes?"], rng=random.Random(1))

    assert [picker.next_phrase() for _ in range(3)] == ["Yes?"] * 3


def test_an_empty_phrase_list_still_greets():
    """A missing greeting must never be why a wake fails."""
    picker = AcknowledgementPicker([])

    assert picker.next_phrase() == "Yes?"


def test_picker_reset_forgets_the_previous_phrase():
    picker = AcknowledgementPicker(["a", "b"], chooser=lambda c: "a")

    picker.next_phrase()
    assert picker.last == "a"
    picker.reset()
    assert picker.last is None


def test_every_variant_fits_the_short_utterance_cache():
    """Variety must not quietly disable the cached confirmation path."""
    from openjarvis.speech._voice_pipeline import _ShortUtteranceCache

    assert max(len(p) for p in ACKNOWLEDGEMENTS) <= _ShortUtteranceCache.MAX_CHARS


# ---------------------------------------------------------------------------
# 2) Exit vs hard stop
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "goodbye",
        "Goodbye.",
        "good bye",
        "that's all",
        "That's all.",
        "thats all",
        "that's it",
        "That is all",
        "go to sleep",
        "stand by",
        "Standby",
        "okay goodbye",
        "okay, goodbye",
        "Alright, that's all.",
        "Bye!",
        "Bye-bye.",
        "See you later.",
        "that\u2019s all",
    ],
)
def test_exit_phrases_are_recognised(text):
    assert is_conversation_exit(text)


@pytest.mark.parametrize(
    "text",
    [
        "stop",
        "quit",
        "exit",
        "shut down",
        "goodbye, close yourself",
        "Good bye, close yourself",
        "that's all for now",
        "goodbye message please",
        "what time is it",
        "stand by the door",
        "",
    ],
)
def test_non_exit_phrases_are_not_swallowed(text):
    assert not is_conversation_exit(text)


@pytest.mark.parametrize(
    "text",
    [
        "close yourself",
        "Close yourself.",
        "Good bye, close yourself",
        "Goodbye, close yourself!",
        "Good-bye, close yourself.",
        "goodbye close yourself",
        "shut yourself down",
        "turn yourself off",
        "stop now",
        "Stop, please.",
        "please stop",
        "okay, stop",
        "Jarvis, stop",  # callers strip the wake prefix first
        "See you later.",
        "that\u2019s all",
        "stop talking",
        "Stop talking!",
        "stop speaking",
        "be quiet",
        "shut up",
        "that's enough",
        "please stop talking",
    ],
)
def test_natural_stop_commands_are_recognised(text):
    from openjarvis.speech._assistant_loop import strip_wake_prefix

    assert is_stop_command(strip_wake_prefix(text) or text)


@pytest.mark.parametrize(
    "text",
    [
        "I said goodbye to my friend, can you close the door",
        "close the door",
        "shut down the computer",
        "stop the music",
        "stop, the music is too loud",
        "goodbye message please",
        "that's all for now",
        "what is the weather in Andijan?",
        "can you tell me about goodbyes",
        "I will shut down the computer later",
        "stop talking about the budget",
        "be quiet for a moment while I think",
    ],
)
def test_ordinary_sentences_are_not_stop_commands(text):
    assert not is_stop_command(text)


def test_mixed_exit_and_stop_command_reports_a_session_stop():
    """ "Good bye, close yourself" asks to close the session, not just standby."""
    stops: list[int] = []
    exits: list[int] = []
    wrapped = wrap_with_conversation_control(
        lambda text: f"answer to {text}",
        on_stop=lambda: stops.append(1),
        on_exit=lambda: exits.append(1),
    )

    assert wrapped("Good bye, close yourself") == ""
    assert stops == [1]
    assert exits == []


def test_exit_and_hard_stop_are_different_intentions():
    """ "goodbye" is still a stop word, so order in the wrapper matters.

    The loop must consult the exit channel first; otherwise every exit would
    terminate the whole voice session, which is exactly the bug this split
    fixes.
    """
    assert is_conversation_exit("goodbye")
    assert is_stop_command("goodbye")  # unchanged, for barge-in compatibility
    assert is_stop_command("stop")
    assert not is_conversation_exit("stop")


def test_normalisation_only_touches_the_edges():
    assert normalize_utterance("  That's   all.  ") == "that's all"
    assert normalize_utterance("that's all for now") == "that's all for now"


# ---------------------------------------------------------------------------
# 3) The bounded window
# ---------------------------------------------------------------------------


def test_window_bounds_turns():
    window = ConversationWindow(ConversationLimits(max_turns=2, max_silent_turns=9))
    window.start()

    window.record_turn()
    assert window.may_continue() is True
    window.record_turn()
    assert window.may_continue() is False
    assert window.reason() == "turn limit"


def test_window_bounds_consecutive_silence():
    window = ConversationWindow(ConversationLimits(max_turns=9, max_silent_turns=2))
    window.start()

    window.record_silence()
    assert window.may_continue() is True
    window.record_silence()
    assert window.may_continue() is False
    assert window.reason() == "silence"


def test_a_successful_turn_clears_the_silence_streak():
    window = ConversationWindow(ConversationLimits(max_turns=9, max_silent_turns=2))
    window.start()

    window.record_silence()
    window.record_turn()
    window.record_silence()

    assert window.silent_turns == 1
    assert window.may_continue() is True


def test_window_bounds_consecutive_empty_transcripts():
    """A repeated STT miss must not retry forever."""
    window = ConversationWindow(
        ConversationLimits(
            max_turns=9, max_silent_turns=9, max_empty_transcript_turns=2
        )
    )
    window.start()

    window.record_empty_transcript()
    assert window.may_continue() is True
    assert window.silent_turns == 0, "an STT miss is not a silent room"
    window.record_empty_transcript()
    assert window.may_continue() is False
    assert window.reason() == "empty transcript"


def test_a_successful_turn_clears_the_empty_transcript_streak():
    window = ConversationWindow(
        ConversationLimits(
            max_turns=9, max_silent_turns=9, max_empty_transcript_turns=2
        )
    )
    window.start()

    window.record_empty_transcript()
    window.record_turn()
    window.record_empty_transcript()

    assert window.empty_transcript_turns == 1
    assert window.may_continue() is True


def test_zero_limits_close_immediately():
    """``0`` is a hard cap, never "unlimited" -- that is the infinite loop."""
    for limits in (
        ConversationLimits(max_turns=0),
        ConversationLimits(max_silent_turns=0),
        ConversationLimits(max_empty_transcript_turns=0),
    ):
        window = ConversationWindow(limits)
        window.start()
        assert window.may_continue() is False


def test_negative_limits_are_rejected():
    with pytest.raises(ValueError):
        ConversationLimits(max_turns=-1)
    with pytest.raises(ValueError):
        ConversationLimits(max_silent_turns=-1)
    with pytest.raises(ValueError):
        ConversationLimits(max_empty_transcript_turns=-1)


def test_counters_are_per_conversation():
    window = ConversationWindow(ConversationLimits(max_turns=1))
    window.start()
    window.record_turn()
    window.close()

    window.start()  # a new wake opens a new window

    assert window.turns == 0
    assert window.may_continue() is True


# ---------------------------------------------------------------------------
# 4) One wake, many turns
# ---------------------------------------------------------------------------


def test_one_wake_supports_multiple_turns_without_another_wake_word():
    rig = Rig(
        transcripts=["turn on the lights", "and the kitchen too", "thanks, dim them"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=2),
        stop_after=3,
    )

    stats = rig.run()

    assert stats.wakes == 1, "the follow-ups needed another wake word"
    assert stats.turns_completed == 3
    assert stats.conversation_turns == 2, "follow-ups were not counted"
    # The fake detector had exactly one detection in it; if a follow-up had
    # needed a wake word the listener would have found nothing to score.
    assert rig.detector.remaining == 0, "the detector was re-armed for a follow-up"
    assert rig.tts.spoken == [
        "Yes?",
        "answer to turn on the lights",
        "answer to and the kitchen too",
        "answer to thanks, dim them",
    ], rig.tts.spoken


def test_follow_up_turns_do_not_speak_a_confirmation():
    rig = Rig(
        transcripts=["hello", "second", "third"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=2),
        stop_after=3,
    )

    rig.run()

    # Exactly one acknowledgement: the one for the wake.
    assert rig.tts.spoken.count("Yes?") == 1
    assert rig.tts.spoken[0] == "Yes?"


def test_wake_with_no_command_does_not_open_a_conversation():
    """A silent wake is not a conversation; holding the mic open wastes time."""
    rig = Rig(transcripts=[""], stop_after=1)

    stats = rig.run()

    assert "conversation" not in rig.kinds()
    assert stats.wakes == 1
    assert stats.empty_transcripts == 1
    assert stats.conversation_turns == 0
    assert stats.turns_completed == 0


def test_the_conversation_is_announced_before_it_listens():
    rig = Rig(
        transcripts=["hello", "second"],
        limits=ConversationLimits(max_turns=3, max_silent_turns=2),
        stop_after=2,
    )

    rig.run()

    kinds = rig.kinds()
    assert "conversation" in kinds
    opened = kinds.index("conversation")
    follow_up = kinds.index("listening", opened)
    assert opened < follow_up, "the follow-up capture was not announced"
    assert opened < kinds.index("standby")


# ---------------------------------------------------------------------------
# 5) Context
# ---------------------------------------------------------------------------


class RecordingEngine:
    def __init__(self) -> None:
        self.calls: list[list[object]] = []

    def generate(self, messages, **kwargs):
        self.calls.append(list(messages))
        return {"content": f"reply {len(self.calls)}"}


def test_history_gives_the_model_the_previous_turn():
    engine = RecordingEngine()
    responder = LocalResponder(
        engine=engine, model="m", engine_name="ollama", history_turns=2
    )

    responder("first question")
    responder("and the second one")

    second = engine.calls[1]
    contents = [m.content for m in second]
    assert contents[0] == responder._system_prompt  # noqa: SLF001 - identity check
    assert "first question" in contents[1]
    assert "reply 1" in contents[2]
    assert contents[-1] == "and the second one"


def test_history_is_bounded_to_the_configured_turns():
    engine = RecordingEngine()
    responder = LocalResponder(
        engine=engine, model="m", engine_name="ollama", history_turns=1
    )

    for index in range(4):
        responder(f"question {index}")

    last = [m.content for m in engine.calls[-1]]
    # One prior turn = one user + one assistant message, plus system and current.
    assert len(last) == 4
    assert "question 2" in last[1]
    assert "question 3" not in " ".join(last[:-1])


def test_clear_history_prevents_cross_session_leakage():
    engine = RecordingEngine()
    responder = LocalResponder(
        engine=engine, model="m", engine_name="ollama", history_turns=4
    )

    responder("private first session")
    responder.clear_history()
    responder("fresh session")

    last = [m.content for m in engine.calls[-1]]
    assert last[-1] == "fresh session"
    assert not any("private first session" in c for c in last)


def test_the_loop_resets_context_at_session_start():
    starts: list[int] = []
    rig = Rig(
        transcripts=["hello"],
        stop_after=1,
        reset_context=lambda: starts.append(1),
    )

    rig.run()

    assert starts == [1], "the session did not clear the previous conversation"


# ---------------------------------------------------------------------------
# 6) Exit, stop, silence
# ---------------------------------------------------------------------------


def test_exit_returns_to_standby_without_ending_the_session():
    rig = Rig(
        transcripts=["hello", "that's all"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=2),
        stop_after=2,
    )

    stats = rig.run()

    assert stats.exit_commands == 1
    assert stats.stop_commands == 0
    assert rig.session.state is WakeState.ARMED
    assert rig.session.token is not None, "the exit killed the session"
    assert ("exit", "conversation ended") in rig.events
    assert ("standby", "exit") in rig.events


def test_stop_still_ends_the_session():
    rig = Rig(
        transcripts=["hello", "stop"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=2),
        stop_after=4,
    )

    stats = rig.run()

    assert stats.stop_commands == 1
    assert stats.exit_commands == 0
    assert rig.session.state is WakeState.DISARMED
    assert rig.session.token is None
    assert ("stop", "stop word recognised") in rig.events


def test_soft_stop_returns_to_standby_and_keeps_voice_mode_running():
    """Always-ready mode: "stop" ends the conversation, not wake listening.

    The reported defect: after saying "stop" the whole assistant process was
    gone, so the next "Hey Jarvis" never got an answer until a restart.
    """
    rig = Rig(
        transcripts=["hello", "stop", "second question"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=2),
        stop_after=4,
        wakes=2,
        stop_ends_session=False,
    )

    stats = rig.run()

    assert stats.stop_commands == 1
    assert stats.turns_completed == 2
    assert "answer to second question" in rig.tts.spoken
    assert rig.session.token is not None, "soft stop killed the session"
    assert rig.session.state is WakeState.ARMED
    assert (
        "stop",
        "stop word recognised; returning to wake standby",
    ) in rig.events
    assert ("standby", "exit") not in rig.events
    assert rig.loop._stop_hit is False  # noqa: SLF001


def test_soft_stop_spoken_over_the_reply_keeps_voice_mode_running():
    """A barge-in "stop" also returns to standby instead of exiting."""
    rig = Rig(
        transcripts=["hello", "follow up", "second question"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=3),
        stop_after=4,
        wakes=2,
        interrupt_source=lambda: "stop",
        stop_ends_session=False,
    )
    rig.tts.interrupt_after = "answer to follow up"

    stats = rig.run()

    assert stats.stop_commands == 1
    assert stats.turns_completed == 2
    assert "answer to second question" in rig.tts.spoken
    assert rig.session.token is not None
    assert rig.session.state is WakeState.ARMED
    assert (
        "stop",
        "stop word recognised over the reply; returning to wake standby",
    ) in rig.events
    assert rig.loop._stop_hit is False  # noqa: SLF001


def test_silence_ends_the_conversation():
    rig = Rig(
        transcripts=["hello", ""],
        limits=ConversationLimits(max_turns=4, max_silent_turns=1),
        stop_after=4,
    )

    rig.run()

    assert ("standby", "silence") in rig.events


def test_turn_limit_closes_the_conversation():
    rig = Rig(
        transcripts=["hello", "two", "three", "four", "five"],
        limits=ConversationLimits(max_turns=2, max_silent_turns=4),
        stop_after=6,
    )

    stats = rig.run()

    assert stats.conversation_turns == 2
    assert ("standby", "turn limit") in rig.events


def test_one_failed_recognition_does_not_close_the_conversation():
    """A single miss is noise, not an ending: the window keeps listening."""
    rig = Rig(
        transcripts=["hello", "", "and now?"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=2),
        stop_after=3,
    )

    stats = rig.run()

    assert stats.conversation_turns == 1
    assert stats.empty_transcripts == 1
    assert ("standby", "turn limit") not in rig.events
    assert rig.session.state is WakeState.ARMED


# ---------------------------------------------------------------------------
# 7) Failures do not corrupt the conversation
# ---------------------------------------------------------------------------


def test_stt_failure_is_recovered_within_the_conversation():
    rig = Rig(
        transcripts=["hello", "follow up", "never reached"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=3),
        stop_after=4,
        stt_fail_on="raise after the first",
    )

    stats = rig.run()

    assert stats.failures >= 1
    assert rig.session.state is WakeState.ARMED, "one STT failure ended the session"
    assert any(kind == "failed" for kind in rig.kinds())


def test_tts_failure_is_reported_and_the_session_survives():
    rig = Rig(
        transcripts=["hello", "follow up"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=3),
        stop_after=4,
    )
    rig.tts.fail_on = "answer to follow up"

    stats = rig.run()

    assert stats.failures >= 1
    assert rig.session.state is WakeState.ARMED
    assert ("failed",) in [(k,) for k, _ in rig.events] or any(
        k == "failed" for k in rig.kinds()
    )


def test_a_dead_speaker_does_not_lose_the_turn():
    """The confirmation is optional: a speaker failure must not block capture."""
    rig = Rig(transcripts=["hello"], stop_after=1)
    rig.tts.fail_on = "Yes?"

    stats = rig.run()

    assert stats.wakes == 1
    assert stats.turns_completed == 1
    assert any(k == "warning" for k in rig.kinds())


# ---------------------------------------------------------------------------
# 8) Barge-in interplay
# ---------------------------------------------------------------------------


def test_exit_spoken_over_the_reply_closes_the_conversation():
    rig = Rig(
        transcripts=["hello", "follow up"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=3),
        stop_after=3,
        interrupt_source=lambda: "that's all",
    )
    rig.tts.interrupt_after = "answer to follow up"

    stats = rig.run()

    assert stats.exit_commands == 1
    assert stats.empty_transcripts == 0, "the interruption was reported as silence"
    assert any(k == "interrupted" for k in rig.kinds()) is False
    assert ("standby", "exit") in rig.events
    assert rig.session.state is WakeState.ARMED


def test_goodbye_spoken_over_the_reply_closes_conversation_not_session():
    """Goodbye over the reply returns to wake standby, exactly like typing it."""
    rig = Rig(
        transcripts=["hello", "follow up"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=3),
        stop_after=3,
        interrupt_source=lambda: "Goodbye.",
    )
    rig.tts.interrupt_after = "answer to follow up"

    stats = rig.run()

    assert stats.exit_commands == 1
    assert stats.stop_commands == 0
    assert stats.empty_transcripts == 0
    assert ("standby", "exit") in rig.events
    assert rig.session.state is WakeState.ARMED
    assert rig.capture_calls == 2


def test_interruption_without_exit_keeps_the_conversation():
    rig = Rig(
        transcripts=["hello", "follow up", "next one"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=3),
        stop_after=3,
        interrupt_source=lambda: "wait a second",
    )
    rig.tts.interrupt_after = "answer to follow up"

    stats = rig.run()

    assert stats.exit_commands == 0
    assert stats.stop_commands == 0
    assert ("interrupted", "playback interrupted") in rig.events
    assert rig.session.state is WakeState.ARMED


def test_stop_spoken_over_the_reply_ends_the_session():
    """Regression: a barge-in "stop" ends voice mode, exactly like "Hey Jarvis, stop".

    Previously it was classified as an ordinary interruption ("stop talking"),
    so voice mode stayed armed after the user said "stop".
    """
    rig = Rig(
        transcripts=["hello", "follow up", "never reached"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=3),
        stop_after=4,
        interrupt_source=lambda: "stop",
    )
    rig.tts.interrupt_after = "answer to follow up"

    stats = rig.run()

    assert stats.stop_commands == 1
    assert stats.exit_commands == 0
    assert ("stop", "stop word recognised over the reply") in rig.events
    assert ("interrupted", "playback interrupted") not in rig.events
    assert ("standby", "closed") not in rig.events, "a stop reported as a closed window"
    assert rig.session.state is WakeState.DISARMED
    assert rig.session.token is None
    assert rig.capture_calls == 2, "the loop started another turn after a stop"


def test_an_interruption_does_not_spend_the_silence_budget():
    """Regression: speech over the reply is not a silent capture.

    With a one-miss budget, an interruption used to close the conversation on
    the spot even though the user had just spoken.
    """
    rig = Rig(
        transcripts=["hello", "follow up", "next one"],
        limits=ConversationLimits(max_turns=4, max_silent_turns=1),
        stop_after=3,
        interrupt_source=lambda: "wait a second",
    )
    rig.tts.interrupt_after = "answer to follow up"

    rig.run()

    assert ("interrupted", "playback interrupted") in rig.events
    assert ("standby", "silence") not in rig.events, "an interruption spent the budget"
    assert rig.conversation.silent_turns == 0
    assert "answer to next one" in rig.tts.spoken, "the conversation did not continue"


def test_repeated_stop_requests_are_idempotent():
    """A second stop must never be captured: the first one ends the session."""
    rig = Rig(transcripts=["stop", "stop"], stop_after=4)

    stats = rig.run()

    assert stats.stop_commands == 1
    assert stats.exit_commands == 0
    assert stats.wakes == 1, "the loop kept listening after a stop"
    assert rig.capture_calls == 1, "a second turn started after a stop"


@pytest.mark.parametrize(
    "phrase",
    [
        "Stop",
        "Now stop!",
        "Stop now",
        "Please stop",
        "Stop! Stop!",
        "Stop, stop.",
        "Stop, Jarvis",
        "Stop it, Jarvis",
        "stopped",
        # Uzbek stop command and the spellings Whisper produces for it.
        "to'xta",
        "To\u2018xta!",
        "toxta",
        "to'xtang",
        "toxtating",
        "tokhta",
        "tohta",
    ],
)
def test_natural_stop_phrases_are_control_commands(phrase):
    assert is_stop_command(phrase)


@pytest.mark.parametrize(
    "phrase",
    [
        "Stop the music.",
        "Stop working on that.",
        "Please don't stop.",
        "To'xta, hozir emas.",
        "Jarvis",
    ],
)
def test_stop_words_inside_ordinary_sentences_are_not_control_commands(phrase):
    assert not is_stop_command(phrase)


def test_empty_stt_followup_does_not_consume_silence_budget():
    rig = Rig(
        transcripts=["first", "", "second", "goodbye"],
        limits=ConversationLimits(max_turns=6, max_silent_turns=1),
        stop_after=8,
        # Every capture measured speech; the empty transcript is an STT miss,
        # not a silent room.
        capture_heard=[True, True, True, True],
    )
    stats = rig.run()

    assert rig.conversation.silent_turns == 0
    assert stats.empty_transcriptions == 1
    assert stats.turns_completed == 2
    assert stats.conversation_turns == 1
    assert stats.exit_commands == 1
    assert ("listening", "speech was heard; ready to try again") in rig.events
    assert ("standby", "exit") in rig.events
    assert rig.session.state is WakeState.ARMED


def test_measured_silence_followup_does_consume_silence_budget():
    rig = Rig(
        transcripts=["first", "", "never reached"],
        limits=ConversationLimits(max_turns=6, max_silent_turns=1),
        stop_after=8,
        # First capture heard speech; the follow-up capture measured no
        # speech above the gate, so it is a real silent turn.
        capture_heard=[True, False],
    )
    stats = rig.run()

    assert rig.conversation.silent_turns == 1
    assert stats.empty_captures == 1
    assert stats.empty_transcriptions == 0
    assert ("standby", "silence") in rig.events
    assert rig.capture_calls == 2
    assert rig.session.state is WakeState.ARMED


def test_repeated_empty_stt_followups_close_the_conversation():
    """Regression: six consecutive empty transcripts looped indefinitely.

    Live evidence showed "speech detected -> transcription empty" repeating
    without bound. Each miss now counts against its own limit and the window
    closes with an explicit reason.
    """
    rig = Rig(
        transcripts=["first", "", "", "never reached"],
        limits=ConversationLimits(
            max_turns=9, max_silent_turns=4, max_empty_transcript_turns=2
        ),
        stop_after=8,
        capture_heard=[True, True, True],
    )
    stats = rig.run()

    assert stats.empty_transcriptions == 2
    assert stats.turns_completed == 1
    assert stats.conversation_turns == 0
    assert rig.capture_calls == 3, "the loop kept retrying past the bound"
    assert rig.conversation.empty_transcript_turns == 2
    assert rig.conversation.silent_turns == 0, "STT misses spent the silence budget"
    assert ("standby", "empty transcript") in rig.events
    assert ("standby", "silence") not in rig.events
    assert rig.session.state is WakeState.ARMED


# ---------------------------------------------------------------------------
# 9) Ownership and cleanup
# ---------------------------------------------------------------------------


def test_the_microphone_is_released_after_every_turn():
    from openjarvis.speech._audio_device import microphone_guard

    rig = Rig(
        transcripts=["hello", "second"],
        limits=ConversationLimits(max_turns=3, max_silent_turns=2),
        stop_after=2,
    )

    rig.run()

    assert microphone_guard.owner is None
    assert rig.listener.audio_gaps == 0


def test_repeated_capture_failure_disarms_cleanly():
    """Three failed wakes trip the documented three-strike give-up."""
    rig = Rig(
        transcripts=["hello"] * 3,
        capture_errors=[OSError("device unplugged")] * 12,
        limits=ConversationLimits(max_turns=4, max_silent_turns=9),
        stop_after=20,
        wakes=3,
    )

    rig.run()

    from openjarvis.speech._audio_device import microphone_guard

    assert rig.detector.remaining == 0, "the fake never reached the threshold"
    assert rig.session.state is WakeState.DISARMED
    assert rig.session.token is None
    assert microphone_guard.owner is None


def test_a_conversation_that_disarms_does_not_claim_standby():
    """Give-up is not standby: reporting both would hide the failure."""
    rig = Rig(
        transcripts=["hello"],
        capture_errors=[
            None,
            OSError("device unplugged"),
            OSError("device unplugged"),
            OSError("device unplugged"),
        ],
        limits=ConversationLimits(max_turns=9, max_silent_turns=9),
        stop_after=20,
    )

    rig.run()

    assert rig.session.state is WakeState.DISARMED
    assert any(kind == "disarmed" for kind in rig.kinds())
    assert not any(kind == "standby" for kind in rig.kinds()), rig.events


def test_the_listener_is_closed_and_counted_afterwards():
    rig = Rig(transcripts=["hello"], stop_after=1)

    rig.run()

    assert rig.detector.closed == 1


# ---------------------------------------------------------------------------
# 10) Wrapper contract
# ---------------------------------------------------------------------------


def test_the_control_wrapper_reports_exit_and_stop_separately():
    stops: list[bool] = []
    exits: list[bool] = []
    answered: list[str] = []

    wrapped = wrap_with_conversation_control(
        lambda text: (answered.append(text), "reply")[1],
        on_stop=lambda: stops.append(True),
        on_exit=lambda: exits.append(True),
    )

    assert wrapped("that's all") == ""
    assert exits == [True] and stops == []

    assert wrapped("stop") == ""
    assert stops == [True] and exits == [True]

    assert wrapped("what time is it") == "reply"
    assert answered == ["what time is it"]


def test_the_control_wrapper_strips_the_wake_prefix():
    answered: list[str] = []
    wrapped = wrap_with_conversation_control(
        lambda text: (answered.append(text), "ok")[1],
        on_stop=lambda: None,
        on_exit=lambda: None,
    )

    wrapped("Hey Jarvis, what time is it")

    assert answered == ["what time is it"]


@pytest.mark.parametrize("phrase", ["Hey Jarvis", "Jarvis", "Jarvis."])
def test_the_control_wrapper_does_not_answer_a_wake_phrase_alone(phrase):
    answered: list[str] = []
    exits: list[bool] = []
    stops: list[bool] = []
    wrapped = wrap_with_conversation_control(
        lambda text: (answered.append(text), "ok")[1],
        on_stop=lambda: stops.append(True),
        on_exit=lambda: exits.append(True),
    )

    assert wrapped(phrase) == ""
    assert answered == []
    assert stops == [] and exits == []


def test_a_wake_phrase_only_transcript_returns_to_wake_standby_without_answering():
    from openjarvis.speech._assistant_loop import is_wake_phrase_only

    def respond(text):
        if is_wake_phrase_only(text):
            return ""
        return f"answer to {text}"

    rig = Rig(
        transcripts=["Jarvis", "what time is it"],
        wakes=2,
        stop_after=2,
        respond=respond,
    )
    stats = rig.run()

    assert stats.wakes == 2
    assert stats.turns_completed == 1
    assert stats.last_reply == "answer to what time is it"
    assert ("empty", "only the wake phrase was heard") in rig.events
    # The wake-only turn must not open a conversation; the conversation event
    # may only come after the second, answered wake.
    empty_at = rig.events.index(("empty", "only the wake phrase was heard"))
    assert not any(kind == "conversation" for kind, _ in rig.events[:empty_at])


def test_a_wake_phrase_during_a_conversation_re_prompts_and_keeps_listening():
    from openjarvis.speech._assistant_loop import is_wake_phrase_only

    def respond(text):
        if is_wake_phrase_only(text):
            return ""
        return f"answer to {text}"

    rig = Rig(
        transcripts=["hello", "Jarvis", "what time is it"],
        stop_after=3,
        respond=respond,
    )
    stats = rig.run()

    assert stats.turns_completed == 2
    assert stats.conversation_turns == 1
    assert stats.last_reply == "answer to what time is it"
    # The wake phrase was acknowledged again instead of silently ending the
    # conversation, and the follow-up was answered without another wake.
    assert ("conversation", "wake phrase heard; listening for your request") in rig.events
    assert rig.tts.spoken.count("Yes?") >= 2
    assert ("standby", "wake phrase") not in rig.events


def test_repeated_wake_phrases_in_a_conversation_are_bounded():
    from openjarvis.speech._assistant_loop import is_wake_phrase_only

    def respond(text):
        if is_wake_phrase_only(text):
            return ""
        return f"answer to {text}"

    rig = Rig(
        transcripts=["hello", "Jarvis", "Jarvis", "Jarvis", "never reached"],
        stop_after=10,
        respond=respond,
    )
    stats = rig.run()

    assert stats.turns_completed == 1
    assert stats.conversation_turns == 0
    assert stats.last_reply == "answer to hello"
    assert ("standby", "wake phrase") in rig.events
