"""Tests for the spoken-reply budget.

Synthesis cost is linear in text length, so a rambling answer is seconds of
speech the user did not ask for. The budget must *finish* the reply, never cut
it mid-word.
"""

from __future__ import annotations

from openjarvis.speech._assistant_loop import DEFAULT_SPOKEN_BUDGET, ReplyBudget

LONG = (
    "The first sentence explains the background in some detail. "
    "The second sentence adds a related point. "
    "A third sentence keeps going because the model is chatty. "
    "A fourth sentence really should not be spoken aloud. "
    "A fifth one even less so."
)


def test_the_default_budget_is_a_couple_of_sentences():
    assert 200 <= DEFAULT_SPOKEN_BUDGET <= 800


def test_a_speech_is_never_cut_mid_word():
    """The whole point: the reply ends on a real sentence boundary."""
    budget = ReplyBudget(120)

    out = budget.fit(LONG)

    assert len(out) < len(LONG)
    assert out.rstrip().endswith("."), out
    # Every word is a whole word from the original.
    for word in out.split():
        assert word in LONG, word


def test_a_short_reply_is_left_completely_alone():
    budget = ReplyBudget(500)
    assert budget.fit(LONG) == LONG


def test_a_zero_budget_means_unlimited():
    budget = ReplyBudget(0)
    assert budget.fit(LONG) == LONG
    assert budget.accept(["anything at all"]) == ["anything at all"]


def test_accept_does_not_start_a_sentence_that_would_overshoot():
    """Stopping *before* the next sentence keeps the total near the budget."""
    first, second = "A sentence of forty chars, short. ", "Another one here. "
    budget = ReplyBudget(len(first) + len(second) - 5)

    taken = budget.accept([first, second])

    assert taken == [first]
    assert budget.exhausted is True
    assert sum(len(c) for c in taken) <= budget._limit
    budget = ReplyBudget(40)

    first = budget.accept(["This sentence alone is over forty characters long. "])
    assert first
    assert budget.exhausted is True

    # Nothing more is accepted after that.
    assert budget.accept(["And this must not be spoken. "]) == []


def test_accept_keeps_everything_when_under_budget():
    budget = ReplyBudget(1000)
    chunks = ["One sentence. ", "Two sentences. ", "Three."]

    assert budget.accept(chunks) == chunks
    assert budget.exhausted is False


def test_exhaustion_is_sticky():
    budget = ReplyBudget(10)
    budget.accept(["far more than ten characters"])
    assert budget.exhausted
    assert budget.accept(["more"]) == []


def test_fit_keeps_at_least_the_first_sentence():
    """Saying nothing is worse than saying one long sentence."""
    budget = ReplyBudget(5)

    out = budget.fit("A sentence that is far longer than five characters.")

    assert out
    assert out.startswith("A sentence")


def test_fit_preserves_sentence_order():
    budget = ReplyBudget(90)

    out = budget.fit(LONG)

    assert out.startswith("The first sentence")
    assert out == LONG[: len(out)]


# ---------------------------------------------------------------------------
# Through the responder
# ---------------------------------------------------------------------------


class ChattyEngine:
    def __init__(self, reply: str):
        self.reply = reply

    async def stream(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        for i in range(0, len(self.reply), 7):
            yield self.reply[i : i + 7]

    def generate(self, messages, **kw):
        return {"content": self.reply}


class NoStreamChatty:
    def __init__(self, reply: str):
        self.reply = reply

    def generate(self, messages, **kw):
        return {"content": self.reply}


def _responder(engine, budget):
    from openjarvis.speech._assistant_loop import LocalResponder

    return LocalResponder(
        engine=engine, model="m", engine_name="ollama", spoken_budget_chars=budget
    )


def test_streaming_stops_speaking_once_the_budget_is_reached():
    responder = _responder(ChattyEngine(LONG), budget=120)
    spoken: list[str] = []

    reply = responder.stream_into("tell me everything", on_chunks=spoken.extend)

    spoken_text = "".join(spoken)
    assert len(spoken_text) < len(LONG)
    # The returned reply is whitespace-trimmed; the chunks keep the separator
    # space, so compare on the trimmed form.
    assert spoken_text.strip() == reply
    assert reply.rstrip().endswith(".")


def test_a_short_streamed_reply_is_unaffected_by_the_budget():
    short = "Paris is the capital of France."
    responder = _responder(ChattyEngine(short), budget=480)
    spoken: list[str] = []

    reply = responder.stream_into("capital?", on_chunks=spoken.extend)

    assert reply == short
    assert "".join(spoken) == short


def test_the_non_streaming_fallback_respects_the_budget():
    responder = _responder(NoStreamChatty(LONG), budget=120)
    spoken: list[str] = []

    reply = responder.stream_into("q", on_chunks=spoken.extend)

    assert len(reply) < len(LONG)
    assert reply.rstrip().endswith(".")
    assert "".join(spoken) == reply
