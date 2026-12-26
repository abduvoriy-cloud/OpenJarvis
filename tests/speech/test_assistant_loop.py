"""Tests for the continuous voice assistant and its integration fixes.

Everything here is fake-injected: no microphone, no ONNX model, no engine, no
network. The tests exist because three defects were real and silent:

* the listener held the microphone for its whole session, so the capture that
  follows a wake could never acquire it;
* the TTS shim dropped ``voice_id``/``speed``, so Kokoro ignored the configured
  voice;
* the shim had no fallback, so one broken backend silenced the assistant.

The fourth group covers the loop itself: confirmation ordering, stop words,
and a turn failing without killing the session.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.speech._assistant_loop import (
    DEFAULT_CONFIRMATION,
    AssistantLoop,
    LocalResponder,
    LoopStats,
    build_assistant_loop,
    is_stop_command,
    is_wake_phrase_only,
    strip_wake_prefix,
    wrap_with_conversation_control,
    wrap_with_stop_words,
)
from openjarvis.speech._voice_pipeline import (
    HalfDuplexController,
    VoicePipelineTts,
)
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._wake_listener import (
    CAPTURE_OWNER,
    LISTENER_OWNER,
    ListenerUnavailable,
    WakeListener,
)
from openjarvis.speech._wake_supervisor import SupervisorConfig, WakeSupervisor
from openjarvis.speech._wake_word import DetectionResult

# ---------------------------------------------------------------------------
# Audio guard fixture: always the live singleton
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _guard():
    from openjarvis.speech import _audio_device

    guard = _audio_device.AudioDeviceGuard.instance()
    guard.reset()
    yield guard
    guard.reset()


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeStream:
    """Stream that records who owned the guard when it was opened/closed."""

    def __init__(self, *, reads_before_eof: int = 1, payload: bytes = b"\x00" * 2560):
        self.reads_before_eof = reads_before_eof
        self.payload = payload
        self.reads = 0
        self.opened = 0
        self.closed = 0

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return None

    def read(self, chunk: int):
        self.reads += 1
        if self.reads > self.reads_before_eof:
            raise StopIteration("fake stream exhausted")
        return self.payload, False


class RecordingDetector:
    def __init__(self, *, detections: int = 1, score: float = 0.77):
        self.detections = detections
        self.score = score
        self.scored = 0
        self.loaded = 0
        self.closed = 0

    @property
    def frame_bytes(self) -> int:
        return 2560

    def load(self) -> None:
        self.loaded += 1

    def process(self, frame):
        self.scored += 1
        fire = self.scored == self.detections
        return DetectionResult(detected=fire, score=self.score, threshold=0.5)

    def close(self) -> None:
        self.closed += 1


class SpyTtsBackend:
    backend_id = "spy"

    def __init__(self, *, audio: bytes = b"RIFFspy", error: Exception | None = None):
        self.audio = audio
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def synthesize(self, text, **kwargs):
        self.calls.append((text, kwargs))
        if self.error is not None:
            raise self.error
        return self.audio


class TextOnlyTts:
    """A backend whose ``synthesize`` accepts ``text`` and nothing else."""

    backend_id = "text-only"

    def __init__(self):
        self.calls: list[str] = []

    def synthesize(self, text):
        self.calls.append(text)
        return b"RIFFmini"


# ---------------------------------------------------------------------------
# A) Microphone handoff: the whole point of WakeListener
# ---------------------------------------------------------------------------


def test_listener_releases_the_guard_before_returning():
    from openjarvis.speech._audio_device import microphone_guard

    seen_owners: list[str | None] = []

    def factory(blocksize: int):
        seen_owners.append(microphone_guard.owner)
        return FakeStream(reads_before_eof=1)

    listener = WakeListener(RecordingDetector(detections=1), stream_factory=factory)

    result = listener.listen_until_detection(should_continue=lambda: True)

    assert result is not None
    # Owned while listening...
    assert seen_owners == [LISTENER_OWNER]
    # ...and free the moment it returns, so capture can take it.
    assert microphone_guard.owner is None


def test_capture_can_take_over_immediately_after_a_detection():
    """Regression: ``hold('wake-word')`` used to fail with 'held'."""
    from openjarvis.speech._audio_device import AudioDeviceUnavailable, microphone_guard

    listener = WakeListener(
        RecordingDetector(detections=1),
        stream_factory=lambda n: FakeStream(reads_before_eof=1),
    )
    listener.listen_until_detection(should_continue=lambda: True)

    try:
        with microphone_guard.hold(CAPTURE_OWNER):
            assert microphone_guard.owner == CAPTURE_OWNER
    except AudioDeviceUnavailable as exc:  # pragma: no cover - would be a bug
        pytest.fail(f"capture blocked after detection: {exc}")
    finally:
        assert microphone_guard.owner is None


def test_listener_reports_a_held_microphone_as_unavailable(_guard):
    from openjarvis.speech._audio_device import microphone_guard

    microphone_guard.try_acquire("somebody-else")
    listener = WakeListener(RecordingDetector(), stream_factory=lambda n: FakeStream())

    with pytest.raises(ListenerUnavailable) as excinfo:
        listener.listen_until_detection(should_continue=lambda: True)

    assert "somebody-else" in excinfo.value.reason
    # The failed attempt must not steal or drop the other owner's claim.
    assert microphone_guard.owner == "somebody-else"


def test_listener_stops_when_asked_and_closes_the_stream():
    from openjarvis.speech._audio_device import microphone_guard

    stream = FakeStream(reads_before_eof=10_000)
    listener = WakeListener(
        RecordingDetector(detections=0), stream_factory=lambda n: stream
    )

    state = {"stop": False}

    def on_frame():
        if listener.frames_scored >= 3:
            state["stop"] = True

    result = listener.listen_until_detection(
        should_continue=lambda: not state["stop"], on_frame=on_frame
    )

    assert result is None
    assert stream.closed == 1
    assert listener.frames_scored == 3
    assert microphone_guard.owner is None


def test_listener_primes_the_detector_after_reset():
    class PrimingDetector(RecordingDetector):
        def __init__(self):
            super().__init__(detections=0)
            self.resets = 0
            self.primes = 0

        def reset(self):
            self.resets += 1

        def prime(self):
            self.primes += 1

    detector = PrimingDetector()
    listener = WakeListener(
        detector, stream_factory=lambda n: FakeStream(reads_before_eof=2)
    )
    scored = {"n": 0}

    listener.listen_until_detection(
        should_continue=lambda: scored["n"] < 1,
        on_frame=lambda: scored.__setitem__("n", scored["n"] + 1),
    )

    assert detector.resets == 1
    assert detector.primes == 1


def test_loop_records_near_miss_peak_without_any_speech_text(tmp_path):
    import json

    from openjarvis.speech._voice_telemetry import (
        SAFE_FIELDS,
        VoiceDiagnosticsLog,
        diagnostics_path,
    )

    class NearMissListener:
        frame_bytes = 2560
        peak_score = 0.38
        frames_scored = 12
        audio_gaps = 0

        def prepare(self):
            return None

        def listen_until_detection(self, *, should_continue):
            return None

        def close(self):
            return None

    harness = LoopHarness(detections=0)
    harness.manager.arm()
    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-miss")
    loop = AssistantLoop(
        manager=harness.manager,
        listener=NearMissListener(),
        supervisor=harness.supervisor,
        telemetry=log,
        stop_requested=lambda: False,
    )

    loop.run()

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    records = [json.loads(line) for line in raw.splitlines()]
    misses = [record for record in records if record["event"] == "wake_miss"]
    assert len(misses) == 1
    assert misses[0]["wake_peak_score"] == 0.38
    assert set(misses[0]) <= SAFE_FIELDS


def test_listener_reports_peak_score_for_near_miss_diagnosis():
    """A missed wake must be diagnosable without lowering the threshold."""

    class ScoringDetector:
        frame_bytes = 2560

        def __init__(self):
            self.scores: list[float] = []

        def load(self):
            return None

        def process(self, frame):
            score = self.scores.pop(0) if self.scores else 0.0
            return DetectionResult(detected=False, score=score, threshold=0.5)

        def reset(self):
            return None

        def close(self):
            return None

    detector = ScoringDetector()
    detector.scores = [0.21, 0.48, 0.13]
    listener = WakeListener(
        detector, stream_factory=lambda n: FakeStream(reads_before_eof=10_000)
    )
    scored = {"n": 0}

    def on_frame():
        scored["n"] += 1

    listener.listen_until_detection(
        should_continue=lambda: scored["n"] < 3, on_frame=on_frame
    )
    assert listener.peak_score == pytest.approx(0.48)

    detector.scores = [0.05, 0.07]
    scored["n"] = 0
    listener.listen_until_detection(
        should_continue=lambda: scored["n"] < 2, on_frame=on_frame
    )
    assert listener.peak_score == pytest.approx(0.07), "peak score leaked across calls"


# ---------------------------------------------------------------------------
# B) TTS voice parameters are forwarded
# ---------------------------------------------------------------------------


def test_tts_forwards_configured_voice_and_speed():
    backend = SpyTtsBackend()
    tts = VoicePipelineTts(
        backend, voice_id="bm_george", speed=0.95, player=lambda a: None
    )

    tts.speak("Confirmed.")

    assert backend.calls == [
        ("Confirmed.", {"output_format": "wav", "voice_id": "bm_george", "speed": 0.95})
    ]


def test_tts_per_call_voice_overrides_the_default():
    backend = SpyTtsBackend()
    tts = VoicePipelineTts(
        backend, voice_id="bm_george", speed=1.0, player=lambda a: None
    )

    tts.speak("yes", voice_id="bf_emma")

    assert backend.calls[0][1]["voice_id"] == "bf_emma"


def test_tts_filters_kwargs_a_backend_cannot_accept():
    """A text-only backend must still work, not raise ``TypeError``."""
    backend = TextOnlyTts()
    tts = VoicePipelineTts(
        backend, voice_id="bm_george", speed=1.0, player=lambda a: None
    )

    tts.speak("hello")

    assert backend.calls == ["hello"]


# ---------------------------------------------------------------------------
# C) TTS fallback
# ---------------------------------------------------------------------------


def test_tts_falls_back_when_the_primary_backend_fails():
    broken = SpyTtsBackend(error=RuntimeError("cuda exploded"))
    working = SpyTtsBackend(audio=b"RIFFfallback")
    played: list[bytes] = []

    tts = VoicePipelineTts(broken, fallback_backends=[working], player=played.append)
    tts.speak("hello")

    assert tts.used_fallback is True
    assert tts.last_backend_id == "spy"
    assert played == [b"RIFFfallback"]


def test_tts_raises_only_when_every_backend_fails():
    tts = VoicePipelineTts(
        SpyTtsBackend(error=RuntimeError("first")),
        fallback_backends=[SpyTtsBackend(error=RuntimeError("second"))],
        player=lambda a: None,
    )

    with pytest.raises(RuntimeError) as excinfo:
        tts.speak("hello")

    assert "first" in str(excinfo.value) and "second" in str(excinfo.value)


def test_tts_still_releases_the_interlock_when_all_backends_fail():
    controller = HalfDuplexController(tail_seconds=0.0)
    tts = VoicePipelineTts(
        SpyTtsBackend(error=RuntimeError("dead")),
        half_duplex=controller,
        player=lambda a: None,
    )

    with pytest.raises(RuntimeError):
        tts.speak("hello")

    assert controller.is_speaking is False
    assert controller.may_capture() is True


def test_tts_plays_bytes_from_a_tts_result_object():
    """Kokoro returns ``TTSResult``; passing it to playback used to TypeError."""
    from openjarvis.speech.tts import TTSResult

    class ResultTts:
        backend_id = "result-tts"

        def synthesize(self, text, **kwargs):
            return TTSResult(audio=b"RIFFkokoro", format="wav", voice_id="bm_george")

    played: list[bytes] = []
    tts = VoicePipelineTts(ResultTts(), player=played.append)

    tts.speak("hello")

    assert played == [b"RIFFkokoro"]


def test_tts_falls_back_when_a_backend_returns_unplayable_output():
    """Bad output is a backend failure, so the next one gets a turn."""

    class Broken:
        backend_id = "broken-output"

        def synthesize(self, text, **kwargs):
            return object()

    tts = VoicePipelineTts(
        Broken(),
        fallback_backends=[SpyTtsBackend(audio=b"RIFFgood")],
        player=lambda a: None,
    )

    tts.speak("hello")

    assert tts.used_fallback is True


# ---------------------------------------------------------------------------
# D) LocalResponder refuses a cloud engine
# ---------------------------------------------------------------------------


def test_local_responder_refuses_a_non_local_engine():
    responder = LocalResponder(
        engine=SimpleNamespace(generate=lambda *a, **k: {"content": "hi"}),
        model="gpt-4o",
        engine_name="openai",
    )

    with pytest.raises(RuntimeError, match="non-local engine"):
        responder("hello")


def test_local_responder_uses_ollama_and_returns_text():
    calls = {}

    def generate(messages, **kwargs):
        calls["messages"] = messages
        calls["kwargs"] = kwargs
        return {"content": "  It is three o'clock.  "}

    responder = LocalResponder(
        engine=SimpleNamespace(generate=generate),
        model="qwen3.5:2b",
        engine_name="ollama",
    )

    reply = responder("what time is it")

    assert reply == "It is three o'clock."
    assert calls["kwargs"]["model"] == "qwen3.5:2b"
    assert calls["messages"][-1].content == "what time is it"


def test_default_voice_prompt_is_spoken_concise_and_honest():
    """The personality lives in the prompt, separate from STT or execution."""
    responder = LocalResponder(
        engine=SimpleNamespace(generate=lambda *a, **k: {"content": "ok"}),
        model="m",
        engine_name="ollama",
    )
    prompt = responder._system_prompt.lower()  # noqa: SLF001
    assert "concise, natural local voice assistant" in prompt
    assert "one to three short spoken sentences" in prompt
    assert "plain text" in prompt
    assert "no markdown" in prompt
    assert "lists" in prompt and "code blocks" in prompt and "logs" in prompt
    assert "earlier conversation" in prompt  # follow-up references
    assert "vary your acknowledgements" in prompt
    assert "do not understand" in prompt
    assert "clarifying question" in prompt
    assert "never claim that an action succeeded" in prompt
    assert "tool result" in prompt
    assert "more detail only when" in prompt


def test_custom_system_prompt_overrides_the_voice_personality():
    responder = LocalResponder(
        engine=SimpleNamespace(generate=lambda *a, **k: {"content": "ok"}),
        model="m",
        engine_name="ollama",
        system_prompt="custom prompt",
    )
    assert responder._system_prompt == "custom prompt"  # noqa: SLF001


# ---------------------------------------------------------------------------
# E) Stop words and wake-prefix stripping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["stop", "Stop.", "goodbye", "never mind", "that's all", "quit"]
)
def test_stop_phrases_are_recognised(text):
    assert is_stop_command(text)


@pytest.mark.parametrize(
    "text", ["stop the music", "what time is it", "goodbye message please"]
)
def test_non_stop_phrases_are_not_swallowed(text):
    assert not is_stop_command(text)


def test_wake_prefix_is_stripped_from_transcripts():
    assert strip_wake_prefix("Hey Jarvis, what time is it?") == "what time is it?"
    assert strip_wake_prefix("Jarvis") == ""
    assert strip_wake_prefix("Hey Jarvis.") == ""
    assert strip_wake_prefix("turn on the lights") == "turn on the lights"


@pytest.mark.parametrize(
    "text",
    [
        "friend, what time is it?",
        "Friend what time is it?",
        "Hey friend, what time is it?",
        "Hey Charis, what time is it?",
        "Hey service, what time is it?",
        "Jarvis, what time is it?",
    ],
)
def test_misheard_wake_names_are_stripped_in_prefix_position(text):
    assert strip_wake_prefix(text) == "what time is it?"


@pytest.mark.parametrize(
    "text",
    [
        "my friend is coming over",
        "service the car tomorrow",
        "call the service desk",
        "what is the service status",
    ],
)
def test_ordinary_mentions_of_friend_or_service_survive(text):
    assert strip_wake_prefix(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "Hey Jarvis",
        "Jarvis",
        "hey jarvis.",
        "Jarvis!",
        "Hey Jarvis, ",
        "friend",
        "Friend.",
        "Hey friend",
        "Hey Charis",
    ],
)
def test_wake_phrase_only_is_recognised(text):
    assert is_wake_phrase_only(text)


@pytest.mark.parametrize(
    "text",
    [
        "Hey Jarvis, what time is it?",
        "Jarvis stop",
        "turn on the lights",
        "",
        "my friend is coming over",
        "service the car tomorrow",
    ],
)
def test_commands_are_not_mistaken_for_wake_phrases(text):
    assert not is_wake_phrase_only(text)


@pytest.mark.parametrize(
    "text",
    [
        "Jarvis, stop",
        "Hey Jarvis, stop",
        "friend stop",
        "Hey friend, stop",
        "Jarvis, never mind",
    ],
)
def test_wake_prefixed_stop_phrases_are_recognised(text):
    assert is_stop_command(text)


@pytest.mark.parametrize(
    "text",
    ["my friend wants to stop by", "service stop request", "stop the music"],
)
def test_ordinary_sentences_with_friend_or_service_are_not_stop_commands(text):
    assert not is_stop_command(text)


class _StreamingResponder:
    def __init__(self):
        self.seen: list[tuple[str, str]] = []

    def __call__(self, text: str) -> str:
        self.seen.append(("call", text))
        return "reply"

    def stream_into(self, text: str, *, on_chunks) -> str:
        self.seen.append(("stream", text))
        on_chunks(["reply"])
        return "reply"


def test_a_wake_phrase_only_transcript_is_never_sent_to_the_model():
    answered: list[str] = []
    wrapped = wrap_with_stop_words(
        lambda text: (answered.append(text), "reply")[1]
    )
    for phrase in ("Hey Jarvis", "Jarvis", "Jarvis.", "hey jarvis!"):
        assert wrapped(phrase) == ""
    assert answered == []
    assert wrapped("Jarvis, what time is it?") == "reply"
    assert answered == ["what time is it?"]


def test_wrappers_never_send_a_wake_phrase_only_transcript_while_streaming():
    responder = _StreamingResponder()
    stops: list[bool] = []
    exits: list[bool] = []
    wrapped = wrap_with_conversation_control(
        responder,
        on_stop=lambda: stops.append(True),
        on_exit=lambda: exits.append(True),
    )
    chunks: list[list[str]] = []
    for phrase in ("Hey Jarvis", "Jarvis"):
        assert wrapped(phrase) == ""
        assert wrapped.stream_into(phrase, on_chunks=chunks.append) == ""
    assert responder.seen == []
    assert stops == [] and exits == []
    assert wrapped.stream_into("Jarvis, hello", on_chunks=chunks.append) == "reply"
    assert responder.seen == [("stream", "hello")]


# ---------------------------------------------------------------------------
# F) The loop: confirmation, stop word, failure isolation
# ---------------------------------------------------------------------------


class LoopHarness:
    """Assembles a real manager/supervisor with fake edges."""

    def __init__(self, *, transcript: str = "turn on the lights", detections: int = 1):
        self.transcript = transcript
        self.tts_calls: list[str] = []
        self.responded: list[str] = []
        self.played: list[bytes] = []
        self.backend = SpyTtsBackend()
        self.stt_calls: list[bytes] = []

        self.manager = VoiceSessionManager(
            detector=RecordingDetector(detections=detections),
            audio_input=self,
            stt=self,
            tts=self,
            respond=self._respond,
            config=VoiceSessionConfig(max_capture_seconds=1.0, cooldown_seconds=0.0),
        )
        self.supervisor = WakeSupervisor(
            manager=self.manager, config=SupervisorConfig(max_attempts_per_turn=1)
        )
        self.stream = FakeStream(reads_before_eof=1)
        self.detector = RecordingDetector(detections=detections)
        self.listener = WakeListener(
            self.detector, stream_factory=lambda n: self.stream
        )

    # manager edges -------------------------------------------------------
    def capture(self, *, max_seconds: float) -> bytes:
        return b"RIFFcommand"

    def transcribe(self, audio, *, format="wav"):  # noqa: A002
        self.stt_calls.append(audio)
        return SimpleNamespace(text=self.transcript)

    def speak(self, text: str) -> None:
        self.tts_calls.append(text)

    def _respond(self, text: str) -> str:
        self.responded.append(text)
        return f"answer to {text}"

    # loop ---------------------------------------------------------------
    def build(self, *, stop_after: int | None = None, confirm=DEFAULT_CONFIRMATION):
        state = {"turns": 0}

        def stop_requested() -> bool:
            return stop_after is not None and state["turns"] >= stop_after

        loop = AssistantLoop(
            manager=self.manager,
            listener=self.listener,
            supervisor=self.supervisor,
            confirm=confirm,
            stop_requested=stop_requested,
        )
        original = loop._run_turn  # noqa: SLF001

        def counted(token):
            result = original(token)
            state["turns"] += 1
            return result

        loop._run_turn = counted  # type: ignore[method-assign] # noqa: SLF001
        return loop


def test_confirmation_is_spoken_before_the_turn_answers():
    harness = LoopHarness()
    harness.manager.arm()
    loop = harness.build(stop_after=1)

    loop.run()

    # "Yes?" first, then the assistant's reply from inside the turn.
    assert harness.tts_calls[0] == DEFAULT_CONFIRMATION
    assert harness.tts_calls[-1] == "answer to turn on the lights"
    assert "turn on the lights" in harness.responded


def test_the_confirmation_takes_the_cached_path_when_available():
    """The confirmation is fixed, so it should not be re-synthesised per wake.

    Measured: 0.53 s per wake on this CPU TTS backend, before the microphone
    opens. A shim without ``speak_fixed`` must still work.
    """
    harness = LoopHarness()
    harness.manager.arm()
    fixed: list[str] = []

    harness.speak_fixed = lambda text: fixed.append(text)  # type: ignore[attr-defined]
    loop = harness.build(stop_after=1)
    loop.run()

    assert fixed == [DEFAULT_CONFIRMATION]
    # The confirmation did not also go through the plain path.
    assert DEFAULT_CONFIRMATION not in harness.tts_calls
    assert harness.tts_calls[-1] == "answer to turn on the lights"


def test_a_shim_without_speak_fixed_still_confirms():
    harness = LoopHarness()
    harness.manager.arm()
    loop = harness.build(stop_after=1)

    loop.run()

    assert harness.tts_calls[0] == DEFAULT_CONFIRMATION


def test_listener_and_capture_do_not_overlap_in_a_turn():
    """The guard must be free at capture time, and held only by the turn."""
    harness = LoopHarness()
    harness.manager.arm()
    observed: list[str | None] = []
    original_capture = harness.capture

    def capture(*, max_seconds: float) -> bytes:
        from openjarvis.speech._audio_device import microphone_guard

        observed.append(microphone_guard.owner)
        return original_capture(max_seconds=max_seconds)

    harness.capture = capture  # type: ignore[method-assign]
    loop = harness.build(stop_after=1)
    loop.run()

    # The manager calls the adapter on the harness; the listener released
    # before the turn began, so nothing can report the listener as owner.
    assert all(owner != LISTENER_OWNER for owner in observed)


def test_stop_word_ends_the_turn_without_calling_the_model():
    harness = LoopHarness(transcript="stop")
    harness.manager.arm()

    # Mirror build_assistant_loop's wrapper around the responder.
    from openjarvis.speech._assistant_loop import wrap_with_stop_words

    harness.manager.replace_responder(
        wrap_with_stop_words(harness.manager._respond)  # noqa: SLF001
    )

    loop = harness.build(stop_after=1)
    loop.run()

    assert harness.responded == []  # model never consulted
    # Only the confirmation was spoken; no answer follows a stop word.
    assert harness.tts_calls == [DEFAULT_CONFIRMATION]
    assert harness.manager.state is WakeState.ARMED


def test_a_failing_turn_reports_and_keeps_listening():
    harness = LoopHarness()
    harness.manager.arm()
    harness.manager.replace_stt(
        SimpleNamespace(
            transcribe=lambda audio, format="wav": (_ for _ in ()).throw(
                RuntimeError("whisper exploded")
            )
        )
    )
    harness.supervisor = WakeSupervisor(
        manager=harness.manager,
        config=SupervisorConfig(max_attempts_per_turn=1, max_consecutive_failures=9),
    )

    events: list[tuple[str, str]] = []
    counter = {"n": 0}

    def stop_after_one_turn() -> bool:
        return counter["n"] >= 1

    loop = AssistantLoop(
        manager=harness.manager,
        listener=harness.listener,
        supervisor=harness.supervisor,
        stop_requested=stop_after_one_turn,
        on_event=lambda k, m: events.append((k, m)),
    )
    original = loop._run_turn  # noqa: SLF001

    def counted(token):
        counter["n"] += 1
        return original(token)

    loop._run_turn = counted  # type: ignore[method-assign]  # noqa: SLF001

    # One turn is enough: the loop exits after it because stop is requested.
    loop.run()

    failures = [m for k, m in events if k == "failed"]
    assert failures and "whisper exploded" in failures[0]
    assert loop.stats.failures == 1


def test_loop_requires_an_armed_session():
    harness = LoopHarness()

    with pytest.raises(Exception, match="armed session"):
        harness.build().run()


def test_loop_closes_the_detector_on_exit():
    harness = LoopHarness()
    harness.manager.arm()
    loop = harness.build(stop_after=1)

    loop.run()

    assert harness.detector.closed >= 1
    assert harness.stream.closed == 1


def test_loop_stats_track_a_successful_turn():
    harness = LoopHarness()
    harness.manager.arm()
    loop = harness.build(stop_after=1)

    stats = loop.run()

    assert stats.wakes == 1
    assert stats.turns_completed == 1
    assert stats.last_reply == "answer to turn on the lights"


# ---------------------------------------------------------------------------
# G) Wiring: build_assistant_loop refuses to start without a local engine
# ---------------------------------------------------------------------------


def test_build_loop_refuses_when_no_engine_is_available(monkeypatch):
    import openjarvis.engine as engine_mod

    monkeypatch.setattr(engine_mod, "get_engine", lambda *a, **k: None)

    with pytest.raises(RuntimeError, match="no inference engine"):
        build_assistant_loop()


def test_build_loop_refuses_a_cloud_engine_before_touching_the_microphone(monkeypatch):
    """The per-turn refusal is correct but late: it costs three failed turns.

    Starting with a clear message is the same rule applied earlier. This test
    also pins that the check happens before model selection, which would
    otherwise make the failure look like a model problem.
    """
    import openjarvis.engine as engine_mod

    class CloudEngine:
        is_cloud = True

        def list_models(self):  # would be reached if the check moved later
            raise AssertionError("model selection ran before the cloud check")

    monkeypatch.setattr(
        engine_mod, "get_engine", lambda *a, **k: ("nim", CloudEngine())
    )

    with pytest.raises(RuntimeError, match="needs a local engine"):
        build_assistant_loop()


# ---------------------------------------------------------------------------
# H) Wiring: the shipped loop actually enables the conversation layer
# ---------------------------------------------------------------------------


def test_build_loop_enables_variety_and_a_bounded_conversation(monkeypatch):
    """The builder -- not the class default -- is what the product runs.

    ``AssistantLoop`` keeps its historical one-turn, fixed-confirmation defaults
    so direct construction is unchanged. That makes the builder the only place
    the product decides to vary the greeting, keep history, and open a bounded
    conversation; without this test, deleting that wiring would leave every
    other test green.
    """
    import openjarvis.engine as engine_mod
    import openjarvis.speech._assistant_loop as loop_mod
    import openjarvis.speech._audio_device as audio_mod
    import openjarvis.speech._barge_in as barge_mod
    import openjarvis.speech._discovery as discovery_mod
    import openjarvis.speech._openwakeword as wake_mod
    import openjarvis.speech._tts_discovery as tts_mod
    import openjarvis.speech._voice_diagnostics as diagnostics_mod
    import openjarvis.speech._voice_pipeline as pipeline_mod
    from openjarvis.speech._conversation import (
        ACKNOWLEDGEMENTS,
        AcknowledgementPicker,
        ConversationWindow,
    )

    cfg = SimpleNamespace(
        default_model="fake-model",
        speech=SimpleNamespace(
            web_search=False,
            language="en",
            silence_threshold=500,
            output_device="4",
        ),
    )

    class Engine:
        is_cloud = False

    class Backend:
        backend_id = "fake"

        def health(self):
            return True

        def warm(self, voice):
            return None

    class Detector:
        frame_bytes = 2560

        def load(self):
            return None

        def process(self, frame):
            return None

        def reset(self):
            return None

        def close(self):
            return None

    class DeviceManager:
        def __init__(self, **kwargs):
            captured["device_manager_kwargs"] = kwargs
            captured["device_manager"] = self

    class Capture:
        def __init__(self, **kwargs):
            captured["capture_kwargs"] = kwargs

    class Duplex:
        is_speaking = False

    class PipelineTts:
        def __init__(self, *args, **kwargs):
            captured["tts_kwargs"] = kwargs
            self.current_text = ""

        def speak(self, text):
            return None

        def speak_fixed(self, text):
            return None

        def wait_until_capturable(self, timeout=None):
            return True

        def attach_barge_in(self, monitor):
            return None

    class PipelineStt:
        def __init__(self, *args, **kwargs):
            pass

    class BargeIn:
        def __init__(self, *args, **kwargs):
            captured["barge_kwargs"] = kwargs
            self.last_transcript = ""

    captured = {}

    class Responder:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def __call__(self, text):
            return "ok"

        def clear_history(self):
            captured["cleared"] = True

    monkeypatch.setattr(engine_mod, "get_engine", lambda cfg, x: ("ollama", Engine()))
    monkeypatch.setattr(diagnostics_mod, "blocked_reason", lambda required: "")
    monkeypatch.setattr(diagnostics_mod, "install_command", lambda: "install it")
    monkeypatch.setattr(discovery_mod, "get_speech_backend", lambda cfg: Backend())
    monkeypatch.setattr(tts_mod, "voice_preferences", lambda cfg: ("fake", None, 1.0))
    monkeypatch.setattr(tts_mod, "get_tts_backend", lambda want, attempted: Backend())
    monkeypatch.setattr(tts_mod, "TTS_BACKEND_ORDER", ())
    monkeypatch.setattr(wake_mod, "OpenWakeWordDetector", lambda **kw: Detector())
    monkeypatch.setattr(audio_mod, "AudioDeviceManager", DeviceManager)
    monkeypatch.setattr(pipeline_mod, "GuardedMicrophoneCapture", Capture)
    monkeypatch.setattr(pipeline_mod, "HalfDuplexController", Duplex)
    monkeypatch.setattr(pipeline_mod, "VoicePipelineTts", PipelineTts)
    monkeypatch.setattr(pipeline_mod, "VoicePipelineStt", PipelineStt)
    monkeypatch.setattr(barge_mod, "BargeInMonitor", BargeIn)
    monkeypatch.setattr(loop_mod, "LocalResponder", Responder)

    observer_calls: list[tuple[str, str]] = []

    def observer(kind: str, message: str) -> None:
        observer_calls.append((kind, message))

    loop = build_assistant_loop(config=cfg, on_event=observer)

    assert isinstance(loop._confirm, AcknowledgementPicker)  # noqa: SLF001
    assert loop._confirm.next_phrase() in ACKNOWLEDGEMENTS  # noqa: SLF001
    assert isinstance(loop._conversation, ConversationWindow)  # noqa: SLF001
    assert loop._conversation.limits.max_turns == 20  # noqa: SLF001
    assert loop._conversation.limits.max_silent_turns == 2  # noqa: SLF001
    assert loop._conversation.limits.max_empty_transcript_turns == 2  # noqa: SLF001
    # The capture ceiling must sit above the 15 s startup timeout, otherwise a
    # silent follow-up never gets STARTUP_TIMEOUT and always burns the ceiling.
    from openjarvis.speech._voice_pipeline import _CAPTURE_STARTUP_SILENCE_SECONDS

    session_config = loop._manager._config  # noqa: SLF001
    assert session_config.max_capture_seconds == 20.0
    assert session_config.max_capture_seconds > _CAPTURE_STARTUP_SILENCE_SECONDS
    assert loop._exit_word_source == []  # noqa: SLF001
    assert loop._reset_context is not None  # noqa: SLF001
    assert captured["history_turns"] == 6
    # Observability and output-device wiring: the same observer reaches both
    # the loop and the session manager, and the configured speaker is passed to
    # the TTS shim instead of being silently ignored.
    assert loop._manager._on_event is observer  # noqa: SLF001
    assert captured["tts_kwargs"]["output_device"] == "4"
    assert loop._diagnostics["language"] == "en"  # noqa: SLF001
    assert loop._diagnostics["speaker"] == "4"  # noqa: SLF001
    assert "mic" in loop._diagnostics  # noqa: SLF001
    # Barge-in and capture share the resolved device and the configured
    # threshold; barge-in used to receive the scale knob but not the device.
    assert captured["capture_kwargs"]["silence_threshold"] == 500
    assert captured["barge_kwargs"]["silence_threshold"] == 500
    assert captured["capture_kwargs"]["device_manager"] is captured["device_manager"]
    assert captured["barge_kwargs"]["device_manager"] is captured["device_manager"]
    assert captured["barge_kwargs"]["device"] is None


def test_loop_emits_diagnostics_before_ready():
    harness = LoopHarness()
    harness.manager.arm()
    events: list[tuple[str, str]] = []
    loop = AssistantLoop(
        manager=harness.manager,
        listener=harness.listener,
        supervisor=harness.supervisor,
        stop_requested=lambda: True,
        on_event=lambda kind, message: events.append((kind, message)),
        diagnostics={"mic": "device 1", "stt": "faster-whisper/base"},
    )

    loop.run()

    kinds = [kind for kind, _ in events]
    assert kinds[:2] == ["diagnostics", "ready"]
    assert events[0][1] == "mic=device 1, stt=faster-whisper/base"


def test_stop_aware_capture_forwards_last_report():
    from openjarvis.speech._assistant_loop import _StopAwareCapture

    report = SimpleNamespace(speech_detected=False, reason="startup-timeout")

    class Inner:
        last_report = report

        def capture(self, *, max_seconds, should_continue=None, owner=""):
            return b"RIFFinner"

    wrapped = _StopAwareCapture(Inner(), lambda: False)

    assert wrapped.last_report is report
    assert wrapped.capture(max_seconds=1) == b"RIFFinner"


def _classification_loop(events, *, timing, manager_error=""):
    manager = SimpleNamespace(
        last_turn_timing=timing,
        snapshot=lambda: SimpleNamespace(last_error=manager_error),
    )
    return AssistantLoop(
        manager=manager,
        listener=object(),
        supervisor=object(),
        on_event=lambda kind, message: events.append((kind, message)),
    )


def test_classify_outcome_separates_empty_capture_from_empty_stt():
    from openjarvis.speech._wake_supervisor import RecoveryOutcome

    capture_events: list[tuple[str, str]] = []
    capture_loop = _classification_loop(
        capture_events,
        timing=SimpleNamespace(cancelled=False, empty_reason="capture", error_stage=""),
    )
    capture_loop._classify_outcome(RecoveryOutcome.COMPLETED, "")  # noqa: SLF001
    assert capture_loop.stats.empty_transcripts == 1
    assert capture_loop.stats.empty_captures == 1
    assert capture_loop.stats.empty_transcriptions == 0
    assert ("empty", "no speech detected") in capture_events

    stt_events: list[tuple[str, str]] = []
    stt_loop = _classification_loop(
        stt_events,
        timing=SimpleNamespace(cancelled=False, empty_reason="stt", error_stage=""),
    )
    stt_loop._classify_outcome(RecoveryOutcome.COMPLETED, "")  # noqa: SLF001
    assert stt_loop.stats.empty_transcripts == 1
    assert stt_loop.stats.empty_captures == 0
    assert stt_loop.stats.empty_transcriptions == 1
    assert ("empty", "transcription returned nothing") in stt_events


def test_classify_outcome_counts_failures_by_stage():
    from openjarvis.speech._wake_supervisor import RecoveryOutcome

    for stage, attr in (
        ("audio", "capture_failures"),
        ("stt", "stt_failures"),
        ("tts", "tts_failures"),
    ):
        events: list[tuple[str, str]] = []
        loop = _classification_loop(
            events,
            timing=SimpleNamespace(cancelled=False, empty_reason="", error_stage=stage),
        )
        loop._classify_outcome(RecoveryOutcome.DISARMED, "boom")  # noqa: SLF001

        assert loop.stats.failures == 1
        assert getattr(loop.stats, attr) == 1
        assert loop.stats.last_error == "boom"


def test_loop_stats_serialise_new_counters():
    stats = LoopStats(
        empty_captures=2,
        empty_transcriptions=3,
        capture_failures=4,
        stt_failures=5,
        tts_failures=6,
    )
    payload = stats.as_dict()
    assert payload["empty_captures"] == 2
    assert payload["empty_transcriptions"] == 3
    assert payload["capture_failures"] == 4
    assert payload["stt_failures"] == 5
    assert payload["tts_failures"] == 6
    assert payload["last_answer_timing"] == {}


def test_last_answer_timing_survives_a_final_skipped_turn():
    """Task D: a stop/empty final turn must not hide the last answer's latency."""
    from openjarvis.speech._wake_supervisor import RecoveryOutcome

    class _Timing:
        def __init__(self, payload, *, playback_status, empty_reason=""):
            self._payload = payload
            self.playback_status = playback_status
            self.empty_reason = empty_reason
            self.error_stage = ""
            self.cancelled = False

        def to_dict(self):
            return dict(self._payload)

    answered = {
        "capture_ms": 2100.0,
        "stt_ms": 480.0,
        "first_audio_ms": 900.0,
        "tts_ms": 1500.0,
        "total_ms": 5100.0,
        "playback_status": "completed",
    }
    skipped = {
        "capture_ms": 120.0,
        "stt_ms": 0.0,
        "first_audio_ms": 0.0,
        "tts_ms": 0.0,
        "total_ms": 200.0,
        "empty_reason": "capture",
        "playback_status": "skipped",
    }
    manager = SimpleNamespace(
        last_turn_timing=None,
        tts=SimpleNamespace(),
        snapshot=lambda: SimpleNamespace(last_error=""),
    )

    class _Supervisor:
        def __init__(self):
            self.turn = 0

        def run_turn(self, *, token):
            self.turn += 1
            if self.turn == 1:
                manager.last_turn_timing = _Timing(
                    answered, playback_status="completed"
                )
                return RecoveryOutcome.COMPLETED, "an answer"
            manager.last_turn_timing = _Timing(
                skipped, playback_status="skipped", empty_reason="capture"
            )
            return RecoveryOutcome.COMPLETED, ""

    loop = AssistantLoop(
        manager=manager,
        listener=object(),
        supervisor=_Supervisor(),
        on_event=lambda kind, message: None,
    )

    assert loop._run_turn(object(), confirm=False) is RecoveryOutcome.COMPLETED  # noqa: SLF001
    assert loop.stats.last_answer_timing == answered

    assert loop._run_turn(object(), confirm=False) is RecoveryOutcome.COMPLETED  # noqa: SLF001
    # The literal last turn is the zero-ms skipped capture...
    assert loop.stats.last_timing == skipped
    # ...while the last answered turn's latency remains available.
    assert loop.stats.last_answer_timing == answered


# ---------------------------------------------------------------------------
# H) Privacy-safe logs: user speech must not leak into log records
# ---------------------------------------------------------------------------


def test_unexpected_turn_error_log_omits_the_exception_message(caplog):
    import logging

    class FailingSupervisor:
        def run_turn(self, *, token):
            raise RuntimeError("my private utterance is in this message")

    loop = AssistantLoop(
        manager=SimpleNamespace(
            tts=SimpleNamespace(wait_until_capturable=lambda: True),
            snapshot=lambda: SimpleNamespace(last_error=""),
            last_turn_timing=None,
        ),
        listener=SimpleNamespace(close=lambda: None),
        supervisor=FailingSupervisor(),
        stop_requested=lambda: False,
    )

    with caplog.at_level(logging.WARNING, logger="openjarvis.speech._assistant_loop"):
        loop._run_turn(object(), confirm=False)  # noqa: SLF001

    assert "turn raised unexpectedly: RuntimeError" in caplog.text
    assert "private utterance" not in caplog.text


def _reminder_responder():
    return LocalResponder(
        engine=SimpleNamespace(generate=lambda *a, **k: {"content": "model"}),
        model="m",
        engine_name="ollama",
    )


def test_reminder_success_log_omits_the_reminder_text(monkeypatch, caplog):
    import logging

    from openjarvis.tools import reminder_tools

    class FakeTool:
        def execute(self, **params):
            return SimpleNamespace(success=True, content="created")

    monkeypatch.setattr(reminder_tools, "ReminderCreateTool", FakeTool)

    with caplog.at_level(logging.INFO, logger="openjarvis.speech._assistant_loop"):
        reply = _reminder_responder()("remind me to stretch in 90 seconds")

    assert reply.startswith("Okay.")
    assert "handled a spoken reminder locally" in caplog.text
    assert "stretch" not in caplog.text


def test_reminder_declined_log_omits_the_reminder_text(monkeypatch, caplog):
    import logging

    from openjarvis.tools import reminder_tools

    class FakeTool:
        def execute(self, **params):
            return SimpleNamespace(success=False, content="stretch secret detail")

    monkeypatch.setattr(reminder_tools, "ReminderCreateTool", FakeTool)

    with caplog.at_level(logging.INFO, logger="openjarvis.speech._assistant_loop"):
        _reminder_responder()("remind me to stretch in 90 seconds")

    assert "reminder fast path declined" in caplog.text
    assert "stretch" not in caplog.text
    assert "secret detail" not in caplog.text


def test_reminder_failure_log_omits_the_exception_message(monkeypatch, caplog):
    import logging

    from openjarvis.tools import reminder_tools

    class FakeTool:
        def execute(self, **params):
            raise RuntimeError("stretch secret detail")

    monkeypatch.setattr(reminder_tools, "ReminderCreateTool", FakeTool)

    with caplog.at_level(logging.WARNING, logger="openjarvis.speech._assistant_loop"):
        _reminder_responder()("remind me to stretch in 90 seconds")

    assert "reminder fast path failed: RuntimeError" in caplog.text
    assert "stretch" not in caplog.text
    assert "secret detail" not in caplog.text


# ---------------------------------------------------------------------------
# Voice model selection: never fall back to an embedding model
# ---------------------------------------------------------------------------

def test_select_model_uses_intelligence_config_default() -> None:
    from openjarvis.speech._assistant_loop import _select_model

    cfg = SimpleNamespace(
        default_model=None,
        intelligence=SimpleNamespace(default_model="qwen3.5:4b"),
    )

    class Engine:
        def list_models(self):
            return ["nomic-embed-text:latest", "qwen3.5:2b"]

    assert _select_model(cfg, Engine(), "ollama") == "qwen3.5:4b"


def test_select_model_keeps_top_level_default_for_simple_configs() -> None:
    from openjarvis.speech._assistant_loop import _select_model

    cfg = SimpleNamespace(default_model="fake-model")

    class Engine:
        def list_models(self):
            return ["nomic-embed-text:latest"]

    assert _select_model(cfg, Engine(), "ollama") == "fake-model"


def test_select_model_skips_embedding_models_in_list() -> None:
    from openjarvis.speech._assistant_loop import _select_model

    cfg = SimpleNamespace(default_model="", intelligence=SimpleNamespace(default_model=""))

    class Engine:
        def list_models(self):
            return ["nomic-embed-text:latest", "all-minilm:latest", "qwen3.5:2b"]

    assert _select_model(cfg, Engine(), "ollama") == "qwen3.5:2b"


def test_select_model_never_returns_configured_embedding_model() -> None:
    from openjarvis.speech._assistant_loop import _select_model

    cfg = SimpleNamespace(
        default_model="nomic-embed-text:latest",
        intelligence=SimpleNamespace(default_model="mxbai-embed-large"),
    )

    class Engine:
        def list_models(self):
            return ["nomic-embed-text:latest", "qwen3.5:4b"]

    assert _select_model(cfg, Engine(), "ollama") == "qwen3.5:4b"


def test_select_model_falls_back_when_only_embedders_installed() -> None:
    from openjarvis.speech._assistant_loop import _select_model

    cfg = SimpleNamespace(default_model="", intelligence=SimpleNamespace(default_model=""))

    class Engine:
        def list_models(self):
            return ["nomic-embed-text:latest"]

    assert _select_model(cfg, Engine(), "ollama") == "qwen3.5:2b"
