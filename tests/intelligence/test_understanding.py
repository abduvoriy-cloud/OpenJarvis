"""Request understanding: read the goal, ask only when execution would guess."""

from __future__ import annotations

import pytest

from openjarvis.core.types import Message, Role
from openjarvis.intelligence.understanding import (
    INTENT_BROWSER,
    INTENT_CHAT,
    INTENT_CODING,
    INTENT_MEMORY,
    INTENT_RESEARCH,
    INTENT_WORKFLOW,
    understand,
)


def _history(*pairs: tuple[str, str]) -> list[Message]:
    return [Message(role=Role(role), content=content) for role, content in pairs]


# ---------------------------------------------------------------------------
# Intent and capabilities
# ---------------------------------------------------------------------------


def test_a_research_question_is_read_as_research_with_tool_need():
    reading = understand("Search for the latest benchmark results and cite sources")
    assert reading.intent == INTENT_RESEARCH
    assert reading.requirements.needs_tools is True
    assert reading.requires_clarification is False
    assert reading.source == "heuristic"


def test_a_browser_task_is_read_as_browser_work():
    reading = understand("Open the admin page in the browser and click Save")
    assert reading.intent == INTENT_BROWSER
    assert reading.requirements.needs_tools is True


def test_a_coding_request_keeps_the_named_file_as_an_explicit_target():
    reading = understand(
        "Refactor src/openjarvis/agents/jarvis.py to remove the helper"
    )
    assert reading.intent == INTENT_CODING
    refs = [r for r in reading.references if r.kind == "explicit_file"]
    assert refs and refs[0].value == "src/openjarvis/agents/jarvis.py"
    assert refs[0].confidence == 1.0


def test_a_memory_request_is_read_as_memory_not_as_chat():
    reading = understand("Remember that I prefer concise answers")
    assert reading.intent == INTENT_MEMORY


def test_a_sequenced_request_is_read_as_workflow_with_a_secondary_intent():
    reading = understand(
        "First search for the release notes, then summarise the changes"
    )
    assert reading.intent == INTENT_WORKFLOW
    assert INTENT_RESEARCH in reading.secondary_intents


def test_a_plain_question_stays_chat_and_asks_nothing():
    reading = understand("What is a monad?")
    assert reading.intent == INTENT_CHAT
    assert reading.requires_clarification is False


def test_an_explicit_tool_request_is_a_tool_need_without_an_action_verb():
    reading = understand("What is 37 * 48? Use the calculator and answer with the number.")
    assert reading.requirements.needs_tools is True
    assert reading.requirements.prefer == "quality"
    # Naming a tool in a question is not a request to use one.
    assert understand("What is a calculator?").requirements.needs_tools is False
    # Backticked code identifiers are not tool names.
    assert understand("What does `my_var` mean?").requirements.needs_tools is False


@pytest.mark.parametrize(
    "text",
    [
        "Turn on the kitchen light.",
        "Turn off the bedroom lamp",
        "Switch on the porch lights",
        "Set the thermostat to 22 degrees",
        "Chiroqni yoq",
        "Chiroqni o‘chir",
        "Konditsionerni yoqib qo‘y",
    ],
)
def test_smart_home_commands_require_tools_not_direct_chat(text):
    reading = understand(text)
    assert reading.requirements.needs_tools is True


def test_small_talk_still_does_not_require_tools():
    for text in ("Tell me a joke", "What is a monad?", "How are you?"):
        assert understand(text).requirements.needs_tools is False


def test_intent_signals_are_recorded_for_audit():
    reading = understand("screenshot the dashboard in the browser")
    assert reading.signals
    assert any(
        "screenshot" in signal.lower() for signal in reading.signals[INTENT_BROWSER]
    )


# ---------------------------------------------------------------------------
# Constraints
# ---------------------------------------------------------------------------


def test_a_read_only_request_is_recorded_and_can_refuse_a_write_step():
    reading = understand("Review main.py read-only; don't change anything")
    kinds = {c.kind for c in reading.constraints}
    assert "no_writes" in kinds
    assert reading.read_only is True

    class _Step:
        kind = "write"
        goal = "save the rewritten module"

    class _ReadStep:
        kind = "read"
        goal = "read the module"

    assert reading.blocked_reason(_Step()) == "the user asked for a read-only run"
    assert reading.blocked_reason(_ReadStep()) is None


def test_a_quick_request_prefers_speed():
    reading = understand("Quick: what's 2+2?")
    assert reading.requirements.prefer == "speed"
    assert reading.constraint("quick") is not None


def test_a_no_delete_request_refuses_a_delete_step():
    reading = understand("Clean up the cache but don't delete anything")
    assert reading.no_deletes is True

    class _Step:
        kind = "write"
        goal = "delete the old cache files"

    assert "delete" in (reading.blocked_reason(_Step()) or "")


def test_unenforceable_constraints_are_recorded_as_such():
    reading = understand("Summarise this offline without internet")
    constraint = reading.constraint("local_only")
    assert constraint is not None
    assert constraint.enforceable is False


# ---------------------------------------------------------------------------
# Reference resolution
# ---------------------------------------------------------------------------


def test_a_repeat_request_resolves_against_history():
    history = _history(("user", "calculate 37*48"), ("assistant", "1776"))
    reading = understand("do it again", history=history)
    assert reading.requires_clarification is False
    ref = next(r for r in reading.references if r.kind == "repeat")
    assert "37*48" in ref.value
    assert ref.source == "history"


def test_a_repeat_request_with_no_history_asks_one_question():
    reading = understand("do it again")
    assert reading.requires_clarification is True
    assert "repeat" in reading.clarification_question.lower()


def test_a_file_reference_resolves_from_history():
    history = _history(("user", "open notes.md"))
    reading = understand("summarise that file", history=history)
    assert reading.requires_clarification is False
    ref = next(r for r in reading.references if r.kind == "artifact")
    assert ref.value == "notes.md"


def test_a_file_reference_with_no_antecedent_asks_which_file():
    reading = understand("summarise that file")
    assert reading.requires_clarification is True
    assert "which file" in reading.clarification_question.lower()


def test_the_project_reference_resolves_from_request_scope():
    reading = understand("add a test to the project", project="openjarvis")
    ref = next(r for r in reading.references if r.kind == "project")
    assert ref.value == "openjarvis"
    assert ref.resolved is True


def test_an_unfilled_placeholder_blocks_execution():
    reading = understand("Email <your name> the report")
    assert reading.requires_clarification is True
    assert "your name" in reading.clarification_question


def test_angle_brackets_in_code_are_not_treated_as_placeholders():
    reading = understand("Explain why List<int> fails in my Python file notes.py")
    assert reading.requires_clarification is False


# ---------------------------------------------------------------------------
# No unnecessary clarification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "goal",
    [
        "What is it?",
        "How does TCP congestion control work?",
        "Find the best pizza in Lisbon",
        "Write a haiku about the sea",
        "Compare Postgres and SQLite for a small app",
    ],
)
def test_open_ended_requests_are_not_blocked(goal: str):
    assert understand(goal).requires_clarification is False


def test_an_empty_request_asks_exactly_one_question():
    reading = understand("   ")
    assert reading.requires_clarification is True
    assert reading.clarification_question == "What would you like me to do?"


def test_a_read_only_coding_request_without_a_target_asks_for_one():
    reading = understand("Review the code read-only, don't change anything")
    questions = " ".join(a.kind for a in reading.ambiguities)
    assert "missing_target" in questions
    assert reading.requires_clarification is True


def test_the_planning_hint_only_carries_resolved_references():
    history = _history(("user", "calculate 37*48"))
    reading = understand("do it again", history=history)
    hint = reading.planning_hint()
    assert "refers to" in hint
    assert "37*48" in hint


def test_to_dict_reports_every_decision():
    reading = understand("read src/app.py read-only and don't change anything")
    payload = reading.to_dict()
    assert payload["source"] == "heuristic"
    assert payload["intent"] == INTENT_CODING
    assert payload["constraints"]
    assert "requirements" in payload
    assert payload["requires_clarification"] is False


# ---------------------------------------------------------------------------
# Privacy routing
# ---------------------------------------------------------------------------


def test_explicit_cloud_is_allowed_for_a_plain_request():
    reading = understand("Summarise this, use the cloud")
    assert reading.requirements.allow_cloud is True
    assert reading.constraint("sensitive_data") is None


def test_local_only_overrides_an_explicit_cloud_request():
    reading = understand("Use the cloud but local only")
    assert reading.constraint("local_only") is not None
    assert reading.requirements.allow_cloud is False


def test_no_network_overrides_an_explicit_cloud_request():
    reading = understand("Use openai with no network access")
    assert reading.constraint("no_network") is not None
    assert reading.requirements.allow_cloud is False


@pytest.mark.parametrize(
    ("secret", "label"),
    [
        ("sk-proj-ABCDEFGHIJKLMNOP123456", "api_key"),
        ("ghp_ABCDEFGHIJKLMNOPQRSTUVWX1234567890", "github_token"),
        ("AKIAABCDEFGHIJKLMNOP", "aws_access_key"),
        ("password=hunter2", "secret_assignment"),
        ("-----BEGIN RSA PRIVATE KEY-----", "private_key_block"),
        ("Bearer abcdefghijklmnopqrstuvwxyz123456", "bearer_token"),
        ("xoxb-1234567890-abcdef", "slack_token"),
        ("AIza" + "A" * 35, "google_api_key"),
    ],
)
def test_secret_like_material_disables_cloud_and_is_redacted(secret: str, label: str):
    reading = understand("Use the cloud to check this: " + secret)
    assert reading.requirements.allow_cloud is False
    constraint = reading.constraint("sensitive_data")
    assert constraint is not None
    assert constraint.evidence == label
    assert secret not in constraint.evidence
    assert secret not in str(reading.to_dict()["constraints"])
    assert reading.to_dict()["requirements"]["allow_cloud"] is False


def test_sensitive_material_is_reported_when_cloud_was_not_requested():
    reading = understand("Summarise this text: password=hunter2")
    assert reading.requirements.allow_cloud is False
    assert reading.constraint("sensitive_data") is not None
