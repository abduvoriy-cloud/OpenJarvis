"""Tests for deterministic digest grounding checks and factual fallback."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from openjarvis.agents.digest_evaluator import DigestEvaluator, fallback_briefing
from openjarvis.core.types import ToolResult

_COLLECTED = (
    "=== WORLD ===\n"
    "[hackernews] AtlasDB 1.0 Released (score 241, 40 comments)\n"
    "[BBC World] Russia resumes strikes across Ukraine after ceasefire ends\n"
    "[Gazeta.uz] Farg'onada 250 mln dollarlik kriptoaktivlar aniqlandi\n"
    "\n"
    "=== ERRORS ===\n"
    "Connector 'gmail' not connected (no credentials)\n"
)


def test_evaluator_scores_grounded_briefing_high():
    score, feedback = DigestEvaluator().evaluate(
        _COLLECTED, "Good morning sir. AtlasDB 1.0 was released."
    )
    assert score >= 7.0
    assert feedback == ""


def test_evaluator_flags_ungrounded_briefing():
    narrative = (
        "hojir janob, harakatlar yo'q.\n\n"
        "mundo bo'limida rusiyaliklar hujum qiladi va birinchi jahon urushi "
        "davom etadi.\n"
        "o'zbekistonda jurnallar yozib beriladi.\n"
        "shunchaki shunday holat."
    )
    score, feedback = DigestEvaluator().evaluate(_COLLECTED, narrative)
    assert score < 4.0
    assert "not supported" in feedback


def test_evaluator_penalizes_repetition_and_markdown():
    narrative = (
        "Good morning sir.\n"
        "AtlasDB 1.0 was released.\n"
        "AtlasDB 1.0 was released.\n"
        "## Summary\n"
        "AtlasDB 1.0 was released."
    )
    score, feedback = DigestEvaluator().evaluate(_COLLECTED, narrative)
    assert score < 7.0
    assert "repeats" in feedback or "markdown" in feedback


def test_fallback_briefing_uses_only_collected_items():
    text = fallback_briefing(_COLLECTED, honorific="janob", language="uz")
    assert text.startswith("Xayrli tong, janob.")
    assert "AtlasDB 1.0 Released" in text
    assert "BBC World" in text
    # Errors section must not leak into the briefing.
    assert "not connected" not in text


def test_fallback_briefing_includes_agenda():
    text = fallback_briefing(
        "", honorific="sir", language="en", agenda_text="- 09:00 Reminder: Call"
    )
    assert text.startswith("Good morning, sir.")
    assert "09:00 Reminder: Call" in text


def test_morning_digest_falls_back_when_model_is_ungrounded(tmp_path):
    from openjarvis.agents.morning_digest import MorningDigestAgent

    engine = MagicMock()
    engine.generate.return_value = {
        "content": "hojir janob, harakatlar yo'q. Boshqa narsalar haqida gap.",
        "finish_reason": "stop",
        "usage": {},
    }
    collect = ToolResult(
        tool_name="digest_collect",
        content=_COLLECTED,
        success=True,
        metadata={"total_items": 3},
    )
    tts = ToolResult(
        tool_name="text_to_speech",
        content="",
        success=False,
        metadata={},
    )
    agent = MorningDigestAgent(
        engine,
        "test-model",
        tools=[],
        sections=["world"],
        section_sources={"world": ["hackernews"]},
        digest_store_path=str(tmp_path / "digest.db"),
        honorific="janob",
        language="uz",
    )
    with patch.object(agent._executor, "execute", side_effect=[collect, tts]):
        result = agent.run("Generate morning digest")

    assert result.content.startswith("Xayrli tong, janob.")
    assert "AtlasDB 1.0 Released" in result.content
    assert "harakatlar yo'q" not in result.content
