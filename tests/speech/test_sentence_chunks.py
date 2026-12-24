"""Tests for speech chunking (``_sentence_chunks``).

The contract that matters: every character handed to the chunker is spoken
exactly once, in order. A chunker that silently drops the tail would make the
assistant fail to say the end of its own sentence, which is worse than being
slow -- so the reconstruction invariant is asserted directly.
"""

from __future__ import annotations

import pytest

from openjarvis.speech._sentence_chunks import (
    MAX_CHUNK_CHARS,
    MIN_CHUNK_CHARS,
    SentenceStream,
    chunk_reply,
    iter_reply_chunks,
    merge_short,
    split_sentences,
)


def _reconstruct(chunks):
    return "".join(chunks).replace("  ", " ").strip()


# ---------------------------------------------------------------------------
# split_sentences
# ---------------------------------------------------------------------------


def test_splits_on_sentence_ends():
    text = (
        "The capital of France is Paris. It is a beautiful city "
        "known for its museums. Millions visit every year."
    )
    chunks = split_sentences(text)

    assert len(chunks) == 3
    assert chunks[0].startswith("The capital")
    assert "museums" in chunks[1]
    assert chunks[2].startswith("Millions")


def test_handles_exclamation_and_question_marks():
    chunks = split_sentences("Ready? Yes! Then let us begin the work now.")
    assert len(chunks) == 3


def test_keeps_closing_quote_with_its_sentence():
    """A quote must not be orphaned onto the next chunk."""
    chunks = split_sentences('She replied, "I am fine." Then she left the room.')
    # Trailing whitespace is preserved (it is what makes concatenation lossless).
    assert chunks[0].rstrip().endswith('."')
    assert "Then" in chunks[1]


def test_does_not_split_on_common_abbreviations():
    text = "Dr. Smith works at the hospital. He starts at nine."
    chunks = split_sentences(text)
    # "Dr." must not become its own chunk.
    assert not chunks[0].strip() == "Dr."
    assert chunks[0].startswith("Dr. Smith")


def test_text_without_punctuation_stays_together():
    chunks = split_sentences("this is one long thought with no punctuation at all")
    assert len(chunks) == 1


def test_empty_text_yields_nothing():
    assert split_sentences("") == []
    assert split_sentences("   ") == []


# ---------------------------------------------------------------------------
# merge_short / limits
# ---------------------------------------------------------------------------


def test_short_fragments_are_merged_forward():
    merged = merge_short(["Hi.", " This is the rest of a much longer sentence."])
    assert len(merged) == 1
    assert "Hi." in merged[0]


def test_merge_short_does_not_lose_a_trailing_fragment():
    """The carried tail must be *appended*, not discarded.

    Asserting only ``len(merged) == 1`` would also pass if the tail were
    silently dropped, which is the exact failure this guards.
    """
    merged = merge_short(["A long enough first sentence here.", " tail"])
    assert len(merged) == 1
    assert merged[0].rstrip().endswith("tail"), merged


def test_merge_short_keeps_a_lone_short_fragment():
    merged = merge_short([" ok "])
    assert merged == [" ok "]


def test_chunk_reply_never_drops_a_short_reply():
    """A one-word answer still has to be spoken."""
    assert chunk_reply("Yes.") == ["Yes."]


def test_chunk_reply_respects_the_hard_ceiling():
    """A reply with no punctuation must still be broken up."""
    text = " ".join(["word"] * 200)
    chunks = chunk_reply(text)
    assert all(len(c) <= MAX_CHUNK_CHARS for c in chunks)
    assert len(chunks) > 1


def test_chunk_reply_reconstructs_the_original():
    text = (
        "First sentence, with a comma. Second sentence is also here! "
        "Third one asks a question? And a final tail with no full stop"
    )
    chunks = chunk_reply(text)
    assert _reconstruct(chunks) == text.strip()


def test_chunk_reply_of_empty_is_empty():
    assert chunk_reply("") == []
    assert chunk_reply("   ") == []


# ---------------------------------------------------------------------------
# SentenceStream: token-by-token behaviour
# ---------------------------------------------------------------------------


def test_stream_emits_as_soon_as_a_sentence_completes():
    stream = SentenceStream()
    assert stream.feed("The capital of France") == []
    ready = stream.feed(" is Paris. ")
    assert ready == ["The capital of France is Paris. "]


def test_stream_buffers_an_incomplete_tail():
    stream = SentenceStream()
    stream.feed("A complete sentence that is long enough. And then a partial")
    assert "And then a partial" in stream.pending


def test_finish_flushes_the_remainder():
    stream = SentenceStream()
    stream.feed("Just a short tail")
    assert stream.finish() == ["Just a short tail"]
    assert stream.pending == ""


def test_finish_is_idempotent():
    stream = SentenceStream()
    stream.feed("Tail text")
    stream.finish()
    assert stream.finish() == []


def test_stream_does_not_emit_on_abbreviation():
    """``Dr.`` at a buffer edge must not become its own spoken chunk."""
    stream = SentenceStream()
    assert stream.feed("Please ask Dr.") == []
    # The next sentence end resolves the abbreviation.
    ready = stream.feed(" Smith about the results. ")
    assert ready == ["Please ask Dr. Smith about the results. "]
    assert len(ready[0].strip()) >= MIN_CHUNK_CHARS


def test_stream_buffers_a_short_standalone_sentence():
    """A tiny fragment rides along with what follows instead of being spoken."""
    stream = SentenceStream()
    assert stream.feed("Hi. ") == []
    ready = stream.feed("How can I help you with your work today? ")
    assert ready == ["Hi. How can I help you with your work today? "]


def test_stream_caps_an_unpunctuated_flood():
    """Without punctuation the stream must not buffer without bound."""
    stream = SentenceStream()
    ready = []
    for _ in range(80):
        ready.extend(stream.feed("word "))
    assert ready, "a long unpunctuated reply never became speakable"
    assert all(len(c) <= MAX_CHUNK_CHARS for c in ready)


def test_stream_never_loses_text_across_token_boundaries():
    tokens = ["Hello", " there", ".", " How", " are", " you", "?", " Fine", "."]
    chunks = list(iter_reply_chunks(tokens))
    assert _reconstruct(chunks) == "Hello there. How are you? Fine."


def test_shorter_min_chars_makes_it_more_eager():
    eager = SentenceStream(min_chars=1)
    assert eager.feed("Hi. ") == ["Hi. "]

    lazy = SentenceStream(min_chars=100)
    assert lazy.feed("Hi. ") == []


def test_a_greeting_is_speakable_immediately():
    """The 'Yes?' confirmation path: one short word must not be buffered."""
    stream = SentenceStream(min_chars=1)
    assert stream.feed("Yes?") == ["Yes?"]


def test_boundary_always_advances():
    """A zero-width boundary would make ``feed`` loop forever.

    This is not hypothetical: a stored index must strictly advance, or the
    speak loop spins with no audio and the whole voice session wedges. A hang
    is worse than a wrong chunk, so the progress guarantee is asserted
    directly rather than inferred from other tests.
    """
    stream = SentenceStream()
    for text in [
        "A complete sentence that is long enough to speak. ",
        "No punctuation here at all but it is quite long indeed " * 20,
        "Dr. Smith. ",
        "!",
        "  ",
    ]:
        stream.feed(text)
        cut = stream._next_boundary()
        if cut is not None:
            assert cut > 0, f"zero-width boundary for {text[:40]!r}"


def test_a_zero_width_boundary_returns_instead_of_hanging(monkeypatch):
    """The pathological case: prove ``feed`` gives up rather than spins."""
    stream = SentenceStream()
    monkeypatch.setattr(stream, "_next_boundary", lambda: 0)

    ready = stream.feed("some text")

    assert ready == []
    # The text is still buffered for a later attempt, not lost.
    assert stream.pending == "some text"


def test_the_first_chunk_is_deliberately_short():
    """Latency lives in the first chunk, so it is cut at a clause boundary.

    TTS cost is linear in text length, so a 120-char opening sentence costs
    seconds of silence before the first word. The opening must be short *and*
    grammatical.
    """
    stream = SentenceStream()
    text = (
        "The capital of France is Paris, which is famous for its iconic "
        "landmarks like the Eiffel Tower. It is a big city."
    )
    first = stream.feed(text)
    assert first, "the opening sentence was never emitted"
    assert len(first[0]) < 60, first
    assert first[0].rstrip().endswith(","), first
    # ...and the rest is still spoken.
    rest = stream.finish()
    assert "Eiffel" in "".join(first + rest)


def test_the_early_cut_never_loses_text():
    text = (
        "The capital of France is Paris, which is famous for its iconic "
        "landmarks like the Eiffel Tower. It is a big city."
    )
    chunks = list(iter_reply_chunks(list(text)))
    assert "".join(chunks) == text


def test_a_rambling_opening_falls_back_to_a_word_boundary():
    """No clause punctuation at all must not mean waiting for everything."""
    text = (
        "The reference implementation chooses the earliest feasible candidate "
        "and then validates it before returning so the answer is correct."
    )
    stream = SentenceStream()
    first = stream.feed(text)
    assert first, "the opening was never emitted"
    assert len(first[0]) < len(text)
    assert "".join(first + stream.finish()) == text


def test_early_cut_can_be_disabled():
    stream = SentenceStream(early_chars=0, early_fallback_chars=0)
    text = (
        "The capital of France is Paris, which is famous for its iconic "
        "landmarks like the Eiffel Tower. "
    )
    assert stream.feed(text) == [text]


def test_a_single_short_reply_is_still_one_chunk():
    assert list(iter_reply_chunks(["Yes."])) == ["Yes."]


def test_every_emitted_chunk_is_non_empty():
    """An empty chunk would be passed to TTS and speak silence."""
    _stream = SentenceStream(min_chars=1)
    emitted = list(iter_reply_chunks(list("Hello there. How are you today? Fine.")))
    assert emitted
    assert all(c.strip() for c in emitted), emitted


@pytest.mark.parametrize(
    "text",
    [
        "One. Two. Three.",
        "No punctuation at all and quite a lot of words to go around",
        "Ends mid",
    ],
)
def test_every_input_round_trips(text):
    chunks = list(iter_reply_chunks(list(text)))
    assert _reconstruct(chunks) == text.strip()
