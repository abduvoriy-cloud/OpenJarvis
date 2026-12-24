"""Tests for the voice web-search fast path.

The ReAct agent was measured at 66-98 s for one search, which is unusable in a
voice turn. This path is one tool call plus one short generation, gated by a
cheap heuristic so ordinary conversation never pays for it.
"""

from __future__ import annotations

import pytest

from openjarvis.core.types import ToolResult
from openjarvis.speech._web_lookup import (
    WebLookup,
    should_search,
    summarize_prompt,
)

# ---------------------------------------------------------------------------
# The heuristic
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "what's the weather today",
        "who won the match last night",
        "what is the latest news",
        "search for the best laptop",
        "look up the Eiffel Tower height",
        "what's the current stock price of Apple",
        "what's the exchange rate for euros",
    ],
)
def test_questions_about_the_world_trigger_a_search(question):
    assert should_search(question), question


@pytest.mark.parametrize(
    "question",
    [
        # Static knowledge the local model already has. Searching these was
        # measured at 10.94 s versus 0.66 s locally, with no better answer.
        "what is the capital of Iceland",
        "what is the capital of France",
        "how tall is the Burj Khalifa",
        "who is the president of France",
        "what's the population of Tokyo",
        "when was the Eiffel Tower built",
    ],
)
def test_static_facts_are_answered_locally(question):
    assert not should_search(question), question


@pytest.mark.parametrize(
    "request_",
    [
        "what time is it",
        "set a timer for five minutes",
        "remind me to call mum",
        "open the browser",
        "take a screenshot",
        "what can you do",
        "who are you",
        "thank you",
        "good morning",
        "how are you",
    ],
)
def test_local_and_procedural_requests_do_not_trigger_a_search(request_):
    assert not should_search(request_), request_


@pytest.mark.parametrize(
    "statement",
    [
        "tell me a joke",
        "explain how a transistor works",
        "write a haiku about the sea",
        "the meeting is at four",
    ],
)
def test_general_knowledge_questions_do_not_force_a_search(statement):
    """Without a current-events cue, the local model is asked first."""
    assert not should_search(statement), statement


def test_every_decision_can_explain_itself():
    for text in ("what's the weather today", "what time is it", "hello"):
        decision = should_search(text)
        assert bool(decision) == bool(decision.reason) or not decision.needed


def test_an_empty_string_never_searches():
    assert not should_search("")
    assert not should_search("   ")


def test_the_decision_is_truthy_and_has_a_reason():
    decision = should_search("what's the weather today")
    assert decision
    assert "weather" in decision.reason or "time-sensitive" in decision.reason


# ---------------------------------------------------------------------------
# WebLookup
# ---------------------------------------------------------------------------


class FakeTool:
    def __init__(self, content="A long enough result body to be worth using.",
                 success=True, raises=None):
        self.content = content
        self.success = success
        self.raises = raises
        self.queries: list[str] = []

    def execute(self, **params):
        self.queries.append(params.get("query", ""))
        if self.raises:
            raise self.raises
        return ToolResult(
            tool_name="web_search", content=self.content, success=self.success
        )


def test_a_successful_lookup_returns_the_result_text():
    tool = FakeTool("The Eiffel Tower is 330 metres tall today.")
    lookup = WebLookup(tool)

    text = lookup.fetch("how tall is the eiffel tower")

    assert "330 metres" in text
    assert tool.queries == ["how tall is the eiffel tower"]


def test_an_empty_result_is_reported_as_nothing():
    """A model told "use only these results" must not be handed an empty page."""
    lookup = WebLookup(FakeTool("No results found."))

    assert lookup.fetch("q") is None


def test_an_unsuccessful_result_is_reported_as_nothing():
    lookup = WebLookup(FakeTool("Entry Not Found", success=False))

    assert lookup.fetch("q") is None


def test_a_tool_exception_is_swallowed():
    lookup = WebLookup(FakeTool(raises=RuntimeError("network down")))

    assert lookup.fetch("q") is None


def test_lookup_logs_never_include_the_question_or_result_body(caplog):
    import logging

    with caplog.at_level(logging.INFO, logger="openjarvis.speech._web_lookup"):
        WebLookup(FakeTool(raises=RuntimeError("secret network error"))).fetch(
            "my private question about lisbon"
        )
    assert "web lookup failed" in caplog.text
    assert "private question" not in caplog.text
    assert "secret network error" not in caplog.text

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="openjarvis.speech._web_lookup"):
        WebLookup(FakeTool("secret result body", success=False)).fetch(
            "my private question about lisbon"
        )
    assert "web lookup returned no usable result" in caplog.text
    assert "private question" not in caplog.text
    assert "secret result body" not in caplog.text


def test_long_results_are_truncated_for_the_prompt():
    tool = FakeTool("word " * 2000)
    lookup = WebLookup(tool, max_chars=200)

    text = lookup.fetch("q")

    assert len(text) <= 210
    assert text.endswith("...")


def test_a_missing_tool_degrades_to_no_results():
    """Search being unavailable must never fail a voice turn."""
    lookup = WebLookup()
    lookup._tool = None

    class Boom:
        def __init__(self):
            raise ImportError("no ddgs")

    import openjarvis.tools.web_search as ws

    original = ws.WebSearchTool
    ws.WebSearchTool = Boom
    try:
        assert lookup.fetch("q") is None
    finally:
        ws.WebSearchTool = original


def test_the_prompt_asks_for_short_speech_and_no_markdown():
    prompt = summarize_prompt("who won?", "Team A won.")

    assert "who won?" in prompt
    assert "Team A won." in prompt
    assert "one or two short spoken sentences" in prompt
    assert "no markdown" in prompt.lower()
    assert "instead of guessing" in prompt


# ---------------------------------------------------------------------------
# Through the responder
# ---------------------------------------------------------------------------


class RecordingEngine:
    def __init__(self, reply="Because it is the capital."):
        self.reply = reply
        self.prompts: list[str] = []

    async def stream(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.prompts.append(messages[-1].content)
        for i in range(0, len(self.reply), 8):
            yield self.reply[i : i + 8]

    def generate(self, messages, **kw):
        self.prompts.append(messages[-1].content)
        return {"content": self.reply}


def _responder(engine, search):
    from openjarvis.speech._assistant_loop import LocalResponder

    return LocalResponder(
        engine=engine, model="m", engine_name="ollama", search=search
    )


def test_search_is_off_by_default():
    engine = RecordingEngine()
    responder = _responder(engine, False)

    responder("what's the weather today")

    assert "Search results" not in engine.prompts[0]
    assert responder._search is False


def test_a_searchable_question_is_grounded_in_results():
    engine = RecordingEngine()
    tool = FakeTool("It is sunny and 22 degrees in Lisbon today.")
    responder = _responder(engine, WebLookup(tool))

    responder("what's the weather in Lisbon today")

    assert tool.queries, "no search was performed"
    assert "Search results" in engine.prompts[0]
    assert "22 degrees" in engine.prompts[0]


def test_grounded_answer_log_omits_the_question(caplog):
    import logging

    engine = RecordingEngine()
    tool = FakeTool("It is sunny and 22 degrees in Lisbon today.")
    responder = _responder(engine, WebLookup(tool))

    with caplog.at_level(logging.INFO, logger="openjarvis.speech._assistant_loop"):
        responder("what's the weather in Lisbon today")

    assert "answering from web results" in caplog.text
    assert "lisbon" not in caplog.text


def test_a_non_searchable_question_is_sent_straight_through():
    engine = RecordingEngine()
    tool = FakeTool()
    responder = _responder(engine, WebLookup(tool))

    responder("tell me a joke")

    assert tool.queries == []
    assert "Search results" not in engine.prompts[0]


def test_a_failed_search_still_answers_from_local_knowledge():
    engine = RecordingEngine("Paris.")
    responder = _responder(engine, WebLookup(FakeTool(success=False)))

    reply = responder("what's the weather today")

    assert reply == "Paris."
    assert "Search results" not in engine.prompts[0], (
        "an empty result set must not be presented as evidence"
    )


def test_the_streaming_path_also_uses_search():
    engine = RecordingEngine()
    tool = FakeTool("Result text that is long enough to be used.")
    responder = _responder(engine, WebLookup(tool))

    list(responder.iter_tokens("what's the latest news"))

    assert tool.queries
    assert "Search results" in engine.prompts[0]


def test_history_stores_the_users_words_not_the_injected_prompt():
    engine = RecordingEngine("Here is the answer.")
    responder = _responder(engine, WebLookup(FakeTool("body " * 20)))
    responder._history_turns = 2

    responder("what's the latest news")

    user_entries = [m.content for m in responder._history if m.role.value == "user"]
    assert user_entries == ["what's the latest news"]
