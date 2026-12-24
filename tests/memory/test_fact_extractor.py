"""Tests for the LLM-backed fact extractor (openjarvis.memory.extractor)."""

from __future__ import annotations

import pytest

from openjarvis.memory.extractor import FactExtractor


class FakeEngine:
    """Engine stub returning a canned completion (or raising)."""

    def __init__(self, content="", *, raises=None):
        self._content = content
        self._raises = raises
        self.calls = []

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        self.calls.append((messages, model, temperature, max_tokens))
        if self._raises is not None:
            raise self._raises
        return {"content": self._content}


def test_parses_json_array():
    engine = FakeEngine('["User likes coffee", "User lives in Berlin"]')
    extractor = FactExtractor(engine, "qwen3:14b")
    facts = extractor.extract("I like coffee and live in Berlin", "Noted.")
    assert facts == ["User likes coffee", "User lives in Berlin"]


def test_parses_json_array_wrapped_in_prose():
    engine = FakeEngine('Sure! Here are the facts:\n["Fact A", "Fact B"]\nDone.')
    extractor = FactExtractor(engine, "m")
    assert extractor.extract("hi", "hello") == ["Fact A", "Fact B"]


def test_empty_array_returns_no_facts():
    engine = FakeEngine("[]")
    extractor = FactExtractor(engine, "m")
    assert extractor.extract("just chatting", "ok") == []


def test_line_fallback_for_bullets():
    engine = FakeEngine("- User is a teacher\n- User has two kids\n")
    extractor = FactExtractor(engine, "m")
    assert extractor.extract("about me", "noted") == [
        "User is a teacher",
        "User has two kids",
    ]


def test_dedupe_within_turn():
    engine = FakeEngine('["likes tea", "Likes Tea", "likes tea"]')
    extractor = FactExtractor(engine, "m")
    assert extractor.extract("x", "y") == ["likes tea"]


def test_cap_facts_per_turn():
    items = [f'"fact {i}"' for i in range(20)]
    engine = FakeEngine("[" + ", ".join(items) + "]")
    extractor = FactExtractor(engine, "m", max_facts_per_turn=3)
    assert len(extractor.extract("x", "y")) == 3


def test_zero_fact_limit_skips_extraction():
    engine = FakeEngine('["fact"]')
    extractor = FactExtractor(engine, "m", max_facts_per_turn=0)

    assert extractor.extract("x") == []
    assert engine.calls == []


@pytest.mark.parametrize("limit", [-1, 1.5, True])
def test_invalid_fact_limit_is_rejected(limit):
    with pytest.raises(ValueError, match="max_facts_per_turn"):
        FactExtractor(FakeEngine(), "m", max_facts_per_turn=limit)


def test_malformed_json_array_is_rejected():
    extractor = FactExtractor(FakeEngine('["valid", broken]'), "m")
    assert extractor.extract("x") == []


def test_ambiguous_multiple_json_arrays_are_rejected():
    extractor = FactExtractor(FakeEngine('[] and ["valid fact"]'), "m")
    assert extractor.extract("x") == []


def test_object_shaped_facts_are_understood():
    """Small models answer with ``[{"fact": ...}]`` instead of strings.

    Measured on qwen3.5:2b: the object shape is what it returns for a plain
    personal statement, so rejecting it lost real memory.
    """
    extractor = FactExtractor(FakeEngine('[{"fact": "Sam lives in Tbilisi."}]'), "m")
    assert extractor.extract("My name is Sam and I live in Tbilisi.") == [
        "Sam lives in Tbilisi."
    ]


def test_mixed_string_and_object_arrays_keep_both_facts():
    extractor = FactExtractor(FakeEngine('["likes coffee", {"fact": "lives in Berlin"}]'), "m")
    assert extractor.extract("x") == ["likes coffee", "lives in Berlin"]


def test_array_of_unusable_values_is_still_rejected():
    extractor = FactExtractor(FakeEngine('["valid", {"nope": 3}]'), "m")
    assert extractor.extract("x") == []


def test_questions_are_not_facts():
    extractor = FactExtractor(FakeEngine('["How can I help?", "User lives in Berlin"]'), "m")
    assert extractor.extract("hi") == ["User lives in Berlin"]


def test_greetings_are_not_facts():
    extractor = FactExtractor(
        FakeEngine('["Hello", "I am here", "How can I help?", "User prefers tea"]'), "m"
    )
    assert extractor.extract("Say hello in three words.") == ["User prefers tea"]


def test_arithmetic_results_are_not_facts():
    """Measured live: the store held ``48*37=1776`` as a "remembered fact".

    A calculator result is a one-off task detail. Storing it means the next
    retrieval can inject a stale computed number as something the assistant
    believes about the user.
    """
    extractor = FactExtractor(
        FakeEngine(
            '["48*37=1776", "48*37 = 1,776.", "plus 2 equals 4", '
            '"120 / 3 = 40", "User prefers tea"]'
        ),
        "m",
    )
    assert extractor.extract("what is 48*37?") == ["User prefers tea"]


def test_a_computation_about_the_user_is_still_a_fact():
    """``my rent is 1200 + 300`` is something about them, not a stray result."""
    extractor = FactExtractor(
        FakeEngine('["my rent is 1200 + 300", "my commute is 5 + 2 km"]'), "m"
    )
    assert extractor.extract("x") == ["my rent is 1200 + 300", "my commute is 5 + 2 km"]


def test_numbers_that_are_not_arithmetic_are_kept():
    extractor = FactExtractor(
        FakeEngine(
            '["User lives in Berlin 10115", "User runs 5 km daily", "COVID-19"]'
        ),
        "m",
    )
    assert extractor.extract("x") == [
        "User lives in Berlin 10115",
        "User runs 5 km daily",
        "COVID-19",
    ]


def test_a_sentence_about_a_sum_is_not_a_bare_result():
    """Only a bare computation is dropped; "the sum is 12" says something."""
    extractor = FactExtractor(FakeEngine('["The sum is 12"]'), "m")
    assert extractor.extract("x") == ["The sum is 12"]


def test_json_object_with_a_fact_container_is_understood():
    """``{"facts": [...]}`` is a container, not an ambiguous wrapper.

    Measured reason for this change: the prompt asks for a bare array, and
    qwen3.5:2b answers ``{"facts": ["Staging database name is db-beta."]}`` for
    ordinary personal statements. Rejecting the wrapper meant background memory
    captured *nothing* on the only model this install has, so the old
    "reject every object" rule silently disabled the feature.
    """
    extractor = FactExtractor(FakeEngine('{"facts": ["not a top-level array"]}'), "m")
    assert extractor.extract("x") == ["not a top-level array"]


def test_json_object_without_a_fact_container_is_rejected():
    for content in (
        '{"answer": ["not a fact container"]}',
        '{"note": "no list here"}',
    ):
        extractor = FactExtractor(FakeEngine(content), "m")
        assert extractor.extract("x") == [], content


def test_two_fact_containers_are_ambiguous_and_rejected():
    content = '{"facts": ["a"], "memories": ["b"]}'
    extractor = FactExtractor(FakeEngine(content), "m")
    assert extractor.extract("x") == []


def test_a_container_with_an_unusable_item_is_rejected_whole():
    # Half-parsing an array would invent a fact count the model did not state.
    content = '{"facts": ["A real fact", {"count": 3}]}'
    extractor = FactExtractor(FakeEngine(content), "m")
    assert extractor.extract("x") == []


def test_an_empty_container_returns_no_facts():
    assert FactExtractor(FakeEngine('{"facts": []}'), "m").extract("x") == []


def test_truncates_long_facts():
    long_fact = "z" * 500
    engine = FakeEngine(f'["{long_fact}"]')
    extractor = FactExtractor(engine, "m", max_fact_chars=50)
    facts = extractor.extract("x", "y")
    assert len(facts) == 1
    assert len(facts[0]) == 50


def test_empty_user_text_skips_engine():
    engine = FakeEngine('["should not be called"]')
    extractor = FactExtractor(engine, "m")
    assert extractor.extract("   ", "y") == []
    assert engine.calls == []


def test_broken_pipe_returns_empty():
    engine = FakeEngine(raises=BrokenPipeError("client gone"))
    extractor = FactExtractor(engine, "m")
    # Must not raise — extraction is best-effort.
    assert extractor.extract("hi", "hello") == []


def test_generic_exception_returns_empty():
    engine = FakeEngine(raises=RuntimeError("ollama exploded"))
    extractor = FactExtractor(engine, "m")
    assert extractor.extract("hi", "hello") == []


def test_handles_non_dict_result():
    class StrEngine:
        def generate(self, *a, **k):
            return '["plain string result"]'

    extractor = FactExtractor(StrEngine(), "m")
    assert extractor.extract("x", "y") == ["plain string result"]


def test_filters_non_fact_tokens():
    engine = FakeEngine('["none", "N/A", "Real fact"]')
    extractor = FactExtractor(engine, "m")
    assert extractor.extract("x", "y") == ["Real fact"]


def test_assistant_text_is_not_sent_to_extractor():
    engine = FakeEngine('["User is building JARVIS"]')
    extractor = FactExtractor(engine, "m")

    extractor.extract(
        "I am building JARVIS.",
        "The user also plans to build a smart home system.",
    )

    messages = engine.calls[0][0]
    prompt = messages[1].content

    assert "I am building JARVIS." in prompt
    assert "smart home system" not in prompt
