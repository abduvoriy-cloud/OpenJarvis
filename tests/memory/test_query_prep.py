"""Tests for lexical query preparation shared by the sparse backends."""

from __future__ import annotations

from openjarvis.tools.storage._query import lexical_query, lexical_terms


def test_function_words_are_dropped_and_content_words_kept():
    assert lexical_terms("which drink do I prefer") == ["drink", "prefer"]


def test_a_query_made_only_of_function_words_has_no_search_form():
    assert lexical_terms("is it in the") == []
    assert lexical_query("the") == ""


def test_punctuation_is_split_like_the_backend_splits_it():
    # The Rust layer splits on any non-alphanumeric character, so "48*37" is
    # two terms there; the preparer must count them the same way. A contraction
    # remnant ("user's" -> "user" + "s") is dropped, not searched for.
    assert lexical_terms("48*37") == ["48", "37"]
    assert lexical_terms("user's note") == ["user", "note"]


def test_terms_are_lowercased_deduplicated_and_ordered():
    assert lexical_terms("Tea tea COFFEE tea") == ["tea", "coffee"]


def test_non_english_topics_are_not_dropped():
    # The list is English function words only. A memory note in another
    # language must still be searchable by its own words.
    assert lexical_terms("какой чай я предпочитаю") == [
        "какой",
        "чай",
        "я",
        "предпочитаю",
    ]


def test_the_search_form_keeps_only_content_words():
    assert (
        lexical_query("Find the latest Python release")
        == "find latest python release"
    )


def test_an_empty_query_has_no_search_form():
    assert lexical_query("") == ""
    assert lexical_query("   ") == ""
