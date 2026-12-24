"""Integration tests for speaking while generating.

These pin the *wiring*, not the timings: a fake engine streams tokens and a fake
TTS records what was spoken. Timings live in the audit evidence, because a
timing assertion would flake on a busy machine.
"""

from __future__ import annotations

import asyncio

import pytest

from openjarvis.core.types import Role
from openjarvis.speech._assistant_loop import (
    LocalResponder,
    wrap_with_stop_words,
    wrap_with_stop_words_tracking,
)
from openjarvis.speech._voice_pipeline import VoicePipelineTts

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeEngine:
    """Streams a canned reply token by token."""

    def __init__(self, reply: str, chunk: int = 4, fail_at: int | None = None):
        self.reply = reply
        self.chunk = chunk
        self.fail_at = fail_at
        self.stream_calls = 0
        self.generate_calls = 0
        self.seen_messages = None

    def _tokens(self):
        for i in range(0, len(self.reply), self.chunk):
            yield self.reply[i : i + self.chunk]

    async def stream(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.stream_calls += 1
        self.seen_messages = messages
        for index, token in enumerate(self._tokens()):
            if self.fail_at is not None and index == self.fail_at:
                raise RuntimeError("engine died mid-stream")
            yield token
            await asyncio.sleep(0)

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.generate_calls += 1
        self.seen_messages = messages
        return {"content": self.reply}


class NoStreamEngine:
    """Only implements ``generate`` -- the older backend shape."""

    def __init__(self, reply: str):
        self.reply = reply
        self.generate_calls = 0

    def generate(self, messages, **kwargs):
        self.generate_calls += 1
        return {"content": self.reply}


class RecordingTts:
    def __init__(self):
        self.spoken: list[str] = []
        self.batches: list[list[str]] = []

    def speak(self, text, **kwargs):
        self.spoken.append(text)

    def speak_chunks(self, chunks, **kwargs):
        batch = list(chunks)
        self.batches.append(batch)
        self.spoken.extend(batch)


class RecordingBackend:
    backend_id = "fake"

    def __init__(self):
        self.texts: list[str] = []

    def synthesize(self, text, **kwargs):
        self.texts.append(text)

        class _R:
            audio = b"RIFF" + text.encode()

        return _R()


def _responder(engine) -> LocalResponder:
    return LocalResponder(
        engine=engine, model="test-model", engine_name="ollama", max_tokens=64
    )


# ---------------------------------------------------------------------------
# Token streaming
# ---------------------------------------------------------------------------


def test_tokens_stream_synchronously_from_an_async_engine():
    engine = FakeEngine("The capital of France is Paris.")
    responder = _responder(engine)

    tokens = list(responder.iter_tokens("capital?"))

    assert "".join(tokens) == engine.reply
    assert engine.stream_calls == 1
    assert engine.generate_calls == 0


def test_streaming_sends_the_user_text_and_system_prompt():
    engine = FakeEngine("ok")
    responder = _responder(engine)

    list(responder.iter_tokens("what time is it"))

    roles = [m.role for m in engine.seen_messages]
    contents = [m.content for m in engine.seen_messages]
    assert roles[0] is Role.SYSTEM
    assert roles[-1] is Role.USER
    assert contents[-1] == "what time is it"


def test_a_streaming_failure_surfaces_to_the_caller():
    engine = FakeEngine(
        "A fairly long reply that will fail part way through it.", fail_at=2
    )
    responder = _responder(engine)

    with pytest.raises(RuntimeError, match="engine died"):
        list(responder.iter_tokens("hi"))


def test_supports_streaming_is_honest_about_the_engine():
    assert _responder(FakeEngine("x")).supports_streaming is True
    assert _responder(NoStreamEngine("x")).supports_streaming is False


def test_closing_the_token_stream_early_closes_the_engine_generator():
    """A stopped reply must close the engine stream, not leave it to GC.

    The un-awaited generator finalizer used to leave an ``athrow`` task
    pending when the per-turn loop was torn down, printing "Task was
    destroyed but it is pending!" and holding the HTTP response open.
    """
    import threading

    closed = threading.Event()

    class ClosingEngine:
        async def stream(self, messages, **kwargs):
            try:
                yield "first "
                await asyncio.sleep(10)
                yield "never"
            finally:
                closed.set()

    responder = LocalResponder(
        engine=ClosingEngine(), model="m", engine_name="ollama"
    )
    iterator = responder.iter_tokens("q")
    assert next(iterator) == "first "

    iterator.close()

    assert closed.wait(2.0), "the engine stream was left open after close"


def test_streaming_reuses_one_background_loop_across_turns():
    """The pooled async HTTP client is per loop, so the loop must be reused."""
    loops = []

    class LoopRecordingEngine:
        async def stream(self, messages, **kwargs):
            loops.append(asyncio.get_running_loop())
            yield "ok"

    responder = LocalResponder(
        engine=LoopRecordingEngine(), model="m", engine_name="ollama"
    )
    list(responder.iter_tokens("one"))
    list(responder.iter_tokens("two"))

    assert len(loops) == 2
    assert loops[0] is loops[1]


# ---------------------------------------------------------------------------
# stream_into
# ---------------------------------------------------------------------------


def test_stream_into_speaks_before_generation_finishes():
    """The first batch must arrive while tokens are still being produced."""
    reply = (
        "The capital of France is Paris, and it is famous. "
        "It has many museums and a tall tower. Visitors go there often."
    )
    responder = _responder(FakeEngine(reply, chunk=3))
    batches: list[list[str]] = []

    full = responder.stream_into("tell me", on_chunks=batches.append)

    assert len(batches) >= 2, batches
    assert full.strip() == reply.strip()


def test_stream_into_returns_exactly_what_it_spoke():
    reply = "One sentence here. And a second one follows it. Third."
    responder = _responder(FakeEngine(reply, chunk=5))
    spoken: list[str] = []

    full = responder.stream_into("q", on_chunks=lambda b: spoken.extend(b))

    assert "".join(spoken) == full
    assert full.strip() == reply.strip()


def test_stream_into_falls_back_for_an_engine_that_cannot_stream():
    engine = NoStreamEngine("A complete non-streamed answer.")
    responder = _responder(engine)
    batches: list[list[str]] = []

    full = responder.stream_into("q", on_chunks=batches.append)

    assert full == "A complete non-streamed answer."
    assert batches == [["A complete non-streamed answer."]]
    assert engine.generate_calls == 1


def test_a_mid_stream_failure_still_speaks_the_partial_reply():
    """Silence after the user waited is the worst outcome, so flush what exists."""
    reply = (
        "This opening sentence is long enough to be spoken. "
        "Then the engine dies partway through the second one."
    )
    responder = _responder(FakeEngine(reply, chunk=4, fail_at=12))
    spoken: list[str] = []

    with pytest.raises(RuntimeError):
        responder.stream_into("q", on_chunks=lambda b: spoken.extend(b))

    assert spoken, "nothing was spoken before the failure"
    assert "opening sentence" in "".join(spoken)


def test_stream_into_keeps_history_like_the_blocking_path():
    responder = LocalResponder(
        engine=FakeEngine("Because it is the capital."),
        model="m", engine_name="ollama", history_turns=2,
    )
    responder.stream_into("why Paris?", on_chunks=lambda b: None)

    texts = [(m.role, m.content) for m in responder._history]
    assert (Role.USER, "why Paris?") in texts
    assert (Role.ASSISTANT, "Because it is the capital.") in texts


def _history_user_turns(responder):
    return [m.content for m in responder._history if m.role.value == "user"]


def test_a_streamed_turn_is_recorded_exactly_once():
    """Regression: iter_tokens used to record the turn twice on full consume.

    It lived in the generator's trailing code, so every completed streamed
    reply put its user question into history twice, and the model then saw the
    previous turn duplicated in its prompt.
    """
    responder = LocalResponder(
        engine=FakeEngine("The capital of France is Paris."),
        model="m", engine_name="ollama", history_turns=4,
    )

    responder.stream_into("why Paris?", on_chunks=lambda b: None)

    assert _history_user_turns(responder) == ["why Paris?"]

    # The next prompt must therefore contain the question once, not twice.
    engine = responder._engine
    list(responder.iter_tokens("and again?"))
    joined = " ".join(m.content for m in engine.seen_messages)
    assert joined.count("why Paris?") == 1


def test_a_budget_truncated_turn_is_still_recorded():
    """Regression: a truncated reply used to record NOTHING, losing the turn.

    stream_into breaks out of the loop when the spoken budget is reached, so any
    code after the loop never ran. The history step now lives in a ``finally``.
    """
    long_reply = " ".join(
        f"Point {i} is here and it is long enough to be spoken aloud clearly."
        for i in range(1, 40)
    )
    responder = LocalResponder(
        engine=FakeEngine(long_reply),
        model="m", engine_name="ollama", history_turns=4,
    )

    spoken = responder.stream_into("ramble at me", on_chunks=lambda b: None)

    assert len(spoken) < len(long_reply), "the budget should have truncated this"
    assert _history_user_turns(responder) == ["ramble at me"]


def test_history_stores_what_was_spoken_not_what_was_generated():
    """The next turn must not be told about text the user never heard."""
    long_reply = " ".join(
        f"Point {i} is here and it is long enough to be spoken aloud clearly."
        for i in range(1, 40)
    )
    responder = LocalResponder(
        engine=FakeEngine(long_reply),
        model="m", engine_name="ollama", history_turns=4,
    )

    spoken = responder.stream_into("ramble at me", on_chunks=lambda b: None)

    assistant_entries = [
        m.content for m in responder._history if m.role.value == "assistant"
    ]
    assert assistant_entries == [spoken]


def test_an_empty_reply_does_not_leave_a_blank_assistant_message():
    """An engine that returns nothing must not put "" into the next prompt.

    A blank assistant turn reads to a small model as "say nothing", and it
    consumes one of the bounded history slots for no information.
    """

    class SilentEngine:
        async def stream(self, messages, **kwargs):
            return
            yield

    responder = LocalResponder(
        engine=SilentEngine(), model="m", engine_name="ollama", history_turns=4,
    )

    responder.stream_into("hello", on_chunks=lambda b: None)

    entries = [(m.role.value, m.content) for m in responder._history]
    assert entries == [("user", "hello")], entries


def test_history_text_is_whitespace_normalised():
    responder = LocalResponder(
        engine=FakeEngine("  Paris   is the capital.  "),
        model="m", engine_name="ollama", history_turns=4,
    )

    responder.stream_into("  why    Paris?  ", on_chunks=lambda b: None)

    entries = [(m.role.value, m.content) for m in responder._history]
    assert ("user", "why Paris?") in entries, entries


def test_a_failed_stream_still_records_the_turn_it_delivered():
    engine = FakeEngine("A fairly long reply that will fail part way through it.",
                        fail_at=3)
    responder = LocalResponder(
        engine=engine, model="m", engine_name="ollama", history_turns=4,
    )
    said = []

    with pytest.raises(RuntimeError, match="engine died"):
        responder.stream_into("say something", on_chunks=said.extend)

    assert _history_user_turns(responder) == ["say something"]


# ---------------------------------------------------------------------------
# The stop-word wrappers must not break streaming
# ---------------------------------------------------------------------------


def test_the_plain_wrapper_forwards_streaming():
    responder = _responder(FakeEngine("An answer that is long enough to speak."))
    wrapped = wrap_with_stop_words(responder)

    assert callable(getattr(wrapped, "stream_into", None))


def test_the_tracking_wrapper_forwards_streaming():
    responder = _responder(FakeEngine("An answer that is long enough to speak."))
    wrapped = wrap_with_stop_words_tracking(responder, on_stop=lambda: None)

    assert callable(getattr(wrapped, "stream_into", None))


@pytest.mark.parametrize("word", ["stop", "goodbye", "never mind", "exit"])
def test_a_stop_word_speaks_nothing_even_when_streaming(word):
    engine = FakeEngine("This must never be spoken aloud.")
    responder = _responder(engine)
    wrapped = wrap_with_stop_words_tracking(responder, on_stop=lambda: None)
    spoken: list[str] = []

    reply = wrapped.stream_into(word, on_chunks=lambda b: spoken.extend(b))

    assert reply == ""
    assert spoken == []
    assert engine.stream_calls == 0, "a stop word must not call the model"


def test_a_stop_word_reports_through_the_streaming_path():
    hits: list[int] = []
    responder = _responder(FakeEngine("unused"))
    wrapped = wrap_with_stop_words_tracking(
        responder, on_stop=lambda: hits.append(1)
    )

    wrapped.stream_into("stop", on_chunks=lambda b: None)

    assert hits == [1]


def test_the_streaming_wrapper_strips_the_wake_prefix():
    engine = FakeEngine("Here is your answer, sir.")
    responder = _responder(engine)
    wrapped = wrap_with_stop_words(responder)

    wrapped.stream_into("Hey Jarvis, what time is it?", on_chunks=lambda b: None)

    assert engine.seen_messages[-1].content == "what time is it?"


def test_a_responder_without_streaming_gets_no_stream_into():
    class Plain:
        def __call__(self, text: str) -> str:
            return "x"

    wrapped = wrap_with_stop_words(Plain())
    assert not callable(getattr(wrapped, "stream_into", None))


# ---------------------------------------------------------------------------
# The TTS shim
# ---------------------------------------------------------------------------


def test_speak_chunks_plays_every_chunk_in_order():
    backend = RecordingBackend()
    played: list[bytes] = []
    tts = VoicePipelineTts(backend, player=played.append)

    tts.speak_chunks(["First part.", "Second part."])

    assert backend.texts == ["First part.", "Second part."]
    assert len(played) == 2


def test_speak_splits_a_long_reply_into_chunks():
    backend = RecordingBackend()
    tts = VoicePipelineTts(backend, player=lambda a: None)
    text = (
        "The capital of France is Paris, which is famous. "
        "It has a tall tower that visitors climb every year. "
        "Millions of people visit it."
    )

    tts.speak(text)

    assert len(backend.texts) > 1
    assert "".join(backend.texts).strip() == text.strip()


def test_a_short_reply_is_spoken_as_one_piece():
    backend = RecordingBackend()
    tts = VoicePipelineTts(backend, player=lambda a: None)

    tts.speak("Yes.")

    assert backend.texts == ["Yes."]


def test_empty_chunks_are_skipped():
    backend = RecordingBackend()
    tts = VoicePipelineTts(backend, player=lambda a: None)

    tts.speak_chunks(["", "  ", "Real text."])

    assert backend.texts == ["Real text."]


def test_speak_chunks_with_nothing_to_say_plays_nothing():
    backend = RecordingBackend()
    played: list[bytes] = []
    tts = VoicePipelineTts(backend, player=played.append)

    tts.speak_chunks([])

    assert backend.texts == []
    assert played == []



# ---------------------------------------------------------------------------
# Synthesis is overlapped with playback
# ---------------------------------------------------------------------------


class SlowBackend:
    """Synthesises slowly and records what was happening while it worked."""

    backend_id = "slow"

    def __init__(self, delay=0.20):
        self.delay = delay
        self.calls = 0
        #: Filled in by the test: a threading.Event that is set while the
        #: player is inside a playback call.
        self.playing = None
        #: For each synthesize call, was playback already in progress when the
        #: call *finished*? Sampling at the end avoids a race: the render is
        #: submitted a moment before playback begins.
        self.saw_playback: list[bool] = []

    def synthesize(self, text, **kwargs):
        import time as _time

        self.calls += 1
        _time.sleep(self.delay)
        if self.playing is not None:
            self.saw_playback.append(self.playing.is_set())

        class _R:
            audio = b"RIFF" + text.encode()

        return _R()


def test_synthesis_of_the_next_chunk_overlaps_playback():
    """Playback and synthesis must not run strictly one after the other.

    Measured on the real backend: 19.94s sequential vs 15.88s overlapped for a
    three-chunk reply. This pins the *wiring*: playback lasts 0.30s while
    synthesis lasts 0.20s, so if they overlap the second synthesis must still be
    running when playback is under way.
    """
    import threading
    import time as _time

    backend = SlowBackend(delay=0.20)
    backend.playing = threading.Event()

    def player(audio):
        backend.playing.set()
        _time.sleep(0.30)
        backend.playing.clear()

    tts = VoicePipelineTts(backend, player=player)
    tts.speak_chunks(["First chunk here. ", "Second chunk here. "])

    assert len(backend.saw_playback) == 2, backend.saw_playback
    assert backend.saw_playback[0] is False, "the first render precedes playback"
    assert backend.saw_playback[1] is True, (
        f"the second render did not overlap playback: {backend.saw_playback}"
    )


def test_the_first_chunk_is_rendered_before_anything_plays():
    """A total backend failure must raise before any partial speech."""

    class AlwaysFails:
        backend_id = "broken"

        def synthesize(self, text, **kwargs):
            raise RuntimeError("backend down")

    played: list[bytes] = []
    tts = VoicePipelineTts(AlwaysFails(), player=played.append)

    with pytest.raises(RuntimeError):
        tts.speak_chunks(["One. ", "Two. "])

    assert played == []


def test_chunks_still_play_in_order_when_overlapped():
    backend = SlowBackend(delay=0.01)
    seen: list[str] = []

    def player(audio):
        seen.append(audio[4:].decode())

    tts = VoicePipelineTts(backend, player=player)
    tts.speak_chunks(["aaa. ", "bbb. ", "ccc. "])

    assert [s.strip() for s in seen] == ["aaa.", "bbb.", "ccc."]


def test_a_render_error_after_partial_playback_surfaces():
    """If chunk 2 fails, the error must reach the caller, not be swallowed."""

    class FailsSecond:
        backend_id = "flaky"

        def __init__(self):
            self.n = 0

        def synthesize(self, text, **kwargs):
            self.n += 1
            if self.n > 1:
                raise RuntimeError("second chunk failed")

            class _R:
                audio = b"RIFF" + text.encode()

            return _R()

    played: list[bytes] = []
    tts = VoicePipelineTts(FailsSecond(), player=played.append)

    with pytest.raises(RuntimeError, match="second chunk failed"):
        tts.speak_chunks(["first. ", "second. "])

    assert len(played) == 1, "the first chunk should have played before the error"


def test_no_worker_thread_is_created_for_a_single_chunk():
    """Nothing to look ahead to, so a one-chunk reply must not spawn a thread."""
    backend = RecordingBackend()
    tts = VoicePipelineTts(backend, player=lambda a: None)

    tts.speak_chunks(["One chunk only but long enough to speak."])

    assert tts._render_pool is None


def test_the_render_worker_is_created_only_when_there_is_lookahead():
    backend = RecordingBackend()
    tts = VoicePipelineTts(backend, player=lambda a: None)

    tts.speak_chunks(["First chunk is long enough. ", "Second chunk as well. "])

    assert tts._render_pool is not None
