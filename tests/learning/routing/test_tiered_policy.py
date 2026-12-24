"""Tests for the tiered routing policy (fast / default / deep)."""

from __future__ import annotations

from typing import List, Optional

import pytest

from openjarvis.core.types import RoutingContext
from openjarvis.learning.routing.tiered_policy import TieredRouterPolicy

ALL_THREE = ["qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b"]


def _policy(
    available: Optional[List[str]] = None, **kwargs: object
) -> TieredRouterPolicy:
    kwargs.setdefault("fast_lane_enabled", True)
    return TieredRouterPolicy(ALL_THREE if available is None else available, **kwargs)


def test_fast_lane_is_disabled_by_default() -> None:
    policy = TieredRouterPolicy(ALL_THREE, default_model="qwen3.5:4b")
    decision = policy.decide(RoutingContext(query="hi", complexity_score=0.05))
    assert decision.model == "qwen3.5:4b"
    assert decision.tier == "default"


def test_disabled_fast_lane_still_uses_the_only_available_model() -> None:
    policy = TieredRouterPolicy(["qwen3.5:2b"])
    assert (
        policy.select_model(RoutingContext(query="hi", complexity_score=0.05))
        == "qwen3.5:2b"
    )


# ---------------------------------------------------------------- default tier
def test_ordinary_request_uses_the_4b_default() -> None:
    ctx = RoutingContext(query="explain transformers", complexity_score=0.5)
    assert _policy().select_model(ctx) == "qwen3.5:4b"


def test_hard_reasoning_uses_the_4b_not_the_9b() -> None:
    """Phase 12: the 9B was not more accurate, so difficulty alone must not
    escalate. Only an explicit request may."""
    ctx = RoutingContext(query="prove it", complexity_score=0.95, has_reasoning=True)
    assert _policy().select_model(ctx) == "qwen3.5:4b"


# ------------------------------------------------------------------ fast lane
def test_trivial_request_uses_the_fast_lane() -> None:
    ctx = RoutingContext(query="hi", complexity_score=0.05)
    assert _policy().select_model(ctx) == "qwen3.5:2b"


def test_high_urgency_uses_the_fast_lane() -> None:
    ctx = RoutingContext(query="quick", complexity_score=0.7, urgency=0.95)
    assert _policy().select_model(ctx) == "qwen3.5:2b"


def test_multi_step_arithmetic_is_never_sent_to_the_2b() -> None:
    """The one measured 2B capability boundary, at any urgency."""
    hard_math = RoutingContext(
        query="percentages", complexity_score=0.62, has_math=True
    )
    assert _policy().select_model(hard_math) == "qwen3.5:4b"

    urgent_math = RoutingContext(
        query="percentages", complexity_score=0.62, has_math=True, urgency=0.99
    )
    assert _policy().select_model(urgent_math) == "qwen3.5:4b"


def test_trivial_arithmetic_may_stay_on_the_fast_lane() -> None:
    """2+2 is not the multi-step case the 2B failed."""
    ctx = RoutingContext(query="2+2", complexity_score=0.05, has_math=True)
    assert _policy().select_model(ctx) == "qwen3.5:2b"


# ------------------------------------------------------------------ deep tier
@pytest.mark.parametrize("flag", ["escalate", "allow_escalation", "deep"])
def test_explicit_flags_reach_the_9b(flag: str) -> None:
    ctx = RoutingContext(query="x", complexity_score=0.9, metadata={flag: True})
    assert _policy().select_model(ctx) == "qwen3.5:9b"


def test_tier_metadata_reaches_the_9b() -> None:
    ctx = RoutingContext(query="x", complexity_score=0.9, metadata={"tier": "deep"})
    assert _policy().select_model(ctx) == "qwen3.5:9b"


def test_escalation_without_the_model_degrades_to_default() -> None:
    """Asked for, but not installed: answer from the default tier, and never
    return a model that is not available."""
    policy = _policy(["qwen3.5:2b", "qwen3.5:4b"])
    ctx = RoutingContext(query="x", complexity_score=0.9, metadata={"escalate": True})
    assert policy.select_model(ctx) == "qwen3.5:4b"


# --------------------------------------------------------------- availability
def test_only_one_model_installed_is_always_chosen() -> None:
    for model in ALL_THREE:
        policy = _policy([model])
        for complexity in (0.05, 0.5, 0.95):
            ctx = RoutingContext(query="x", complexity_score=complexity)
            assert policy.select_model(ctx) == model


def test_missing_fast_lane_uses_default() -> None:
    policy = _policy(["qwen3.5:4b", "qwen3.5:9b"])
    assert policy.select_model(RoutingContext(complexity_score=0.01)) == "qwen3.5:4b"


def test_size_token_matching_does_not_confuse_12b_with_2b() -> None:
    policy = _policy(["qwen3.5:12b", "qwen3.5:4b"])
    assert policy.select_model(RoutingContext(complexity_score=0.01)) == "qwen3.5:4b"


def test_empty_availability_returns_configured_default() -> None:
    policy = TieredRouterPolicy([], default_model="qwen3.5:4b")
    assert policy.select_model(RoutingContext()) == "qwen3.5:4b"


def test_empty_everything_returns_empty_string() -> None:
    assert TieredRouterPolicy([]).select_model(RoutingContext()) == ""


# ---------------------------------------------------------------- stickiness
def test_session_stays_on_its_first_model_despite_a_later_tier_shift() -> None:
    """A swap is not free (4.4-5.2 s reload + VRAM eviction), so an established
    session must not flip tiers just because the next query scores differently."""
    policy = _policy()
    session = {"session_id": "abc"}

    first = policy.select_model(
        RoutingContext(query="hi", complexity_score=0.05, metadata=session)
    )
    assert first == "qwen3.5:2b"

    later = policy.select_model(
        RoutingContext(query="hard", complexity_score=0.9, metadata=session)
    )
    assert later == "qwen3.5:2b"


def test_different_sessions_are_independent() -> None:
    policy = _policy()
    a = policy.select_model(
        RoutingContext(complexity_score=0.05, metadata={"session_id": "a"})
    )
    b = policy.select_model(
        RoutingContext(complexity_score=0.9, metadata={"session_id": "b"})
    )
    assert a == "qwen3.5:2b"
    assert b == "qwen3.5:4b"


def test_escalation_upgrades_the_session_and_it_sticks() -> None:
    """Once a conversation needs the 9B, later turns must not drop back down."""
    policy = _policy()
    session = {"session_id": "s1"}
    policy.select_model(RoutingContext(complexity_score=0.05, metadata=session))

    escalated = policy.select_model(
        RoutingContext(complexity_score=0.9, metadata={**session, "escalate": True})
    )
    assert escalated == "qwen3.5:9b"

    after = policy.select_model(
        RoutingContext(complexity_score=0.05, metadata=session)
    )
    assert after == "qwen3.5:9b"


def test_no_session_metadata_keeps_the_policy_stateless() -> None:
    policy = _policy()
    assert policy.select_model(RoutingContext(complexity_score=0.05)) == "qwen3.5:2b"
    assert policy.select_model(RoutingContext(complexity_score=0.9)) == "qwen3.5:4b"


def test_session_whose_model_vanishes_is_rerouted() -> None:
    policy = _policy()
    session = {"session_id": "gone"}
    policy.select_model(RoutingContext(complexity_score=0.05, metadata=session))
    policy._available = ["qwen3.5:4b"]  # 2B unloaded underneath the session
    assert (
        policy.select_model(RoutingContext(complexity_score=0.05, metadata=session))
        == "qwen3.5:4b"
    )


def test_forget_session_releases_the_pin() -> None:
    policy = _policy()
    session = {"session_id": "x"}
    policy.select_model(RoutingContext(complexity_score=0.05, metadata=session))
    policy.forget_session("x")
    assert policy.resident_model("x") == ""
    assert (
        policy.select_model(RoutingContext(complexity_score=0.9, metadata=session))
        == "qwen3.5:4b"
    )


# --------------------------------------------------- under-read word problems
def test_tank_word_problem_does_not_reach_the_2b() -> None:
    """The exact Phase 12 failure: the shared estimator scores this 0.12 with
    ``has_math=False``, so a complexity-only gate sent it to the 2B."""
    from openjarvis.learning.routing.router import build_routing_context

    ctx = build_routing_context(
        "A tank holds 2500 liters and is 1825 liters full. It then gains 500 "
        "liters. What percentage is it full now? Show your work."
    )
    assert ctx.has_math is False  # documents the classifier gap
    assert _policy().select_model(ctx) == "qwen3.5:4b"


def test_tank_word_problem_ignores_high_urgency() -> None:
    from openjarvis.learning.routing.router import build_routing_context

    ctx = build_routing_context(
        "A tank holds 2500 liters and is 1825 liters full. It gains 500. "
        "What percentage?",
        urgency=0.99,
    )
    assert _policy().select_model(ctx) == "qwen3.5:4b"


def test_proof_request_leaves_the_fast_lane() -> None:
    from openjarvis.learning.routing.router import build_routing_context

    ctx = build_routing_context("Prove that sqrt(2) is irrational by contradiction")
    assert ctx.complexity_score < 0.20  # under-read by the shared estimator
    assert _policy().select_model(ctx) == "qwen3.5:4b"


def test_quantity_question_leaves_the_fast_lane() -> None:
    from openjarvis.learning.routing.router import build_routing_context

    ctx = build_routing_context("How many items are in 3 boxes of 12?")
    assert _policy().select_model(ctx) == "qwen3.5:4b"


@pytest.mark.parametrize(
    "query",
    ["hello there", "what is the capital of France?", "say hi in Spanish"],
)
def test_chat_turns_stay_on_the_fast_lane(query: str) -> None:
    from openjarvis.learning.routing.router import build_routing_context

    assert _policy().select_model(build_routing_context(query)) == "qwen3.5:2b"


def test_single_number_is_not_treated_as_a_word_problem() -> None:
    from openjarvis.learning.routing.router import build_routing_context

    assert _policy().select_model(build_routing_context("What is 2+2?")) == "qwen3.5:2b"


@pytest.mark.parametrize(
    "query",
    [
        "improve the wording of this sentence",
        "proofread this paragraph",
    ],
)
def test_reasoning_markers_match_whole_words_only(query: str) -> None:
    """A substring test would match "prove" inside "improve" and "proof" inside
    "proofread", sending ordinary editing to the slow tier."""
    from openjarvis.learning.routing.router import build_routing_context

    assert _policy().select_model(build_routing_context(query)) == "qwen3.5:2b"


@pytest.mark.parametrize(
    "query",
    [
        "Prove that sqrt(2) is irrational",
        "derive the quadratic formula step by step",
        "give me a proof of the theorem",
    ],
)
def test_reasoning_phrases_do_leave_the_fast_lane(query: str) -> None:
    from openjarvis.learning.routing.router import build_routing_context

    assert _policy().select_model(build_routing_context(query)) == "qwen3.5:4b"


# --------------------------------------------------------------- decision API
def test_decide_reports_the_fast_tier() -> None:
    decision = _policy().decide(RoutingContext(query="hi", complexity_score=0.05))
    assert decision.tier == "fast"
    assert decision.model == "qwen3.5:2b"
    assert decision.escalation_requested is False


def test_decide_reports_a_granted_escalation() -> None:
    decision = _policy().decide(
        RoutingContext(query="x", complexity_score=0.9, metadata={"escalate": True})
    )
    assert decision.tier == "deep"
    assert decision.escalation_granted is True
    assert decision.escalation_error == ""
    assert "escalated" in decision.describe()


def test_decide_reports_a_refused_escalation_instead_of_claiming_success() -> None:
    policy = _policy(["qwen3.5:2b", "qwen3.5:4b"])
    decision = policy.decide(
        RoutingContext(query="x", complexity_score=0.9, metadata={"escalate": True})
    )
    assert decision.model == "qwen3.5:4b"
    assert decision.escalation_requested is True
    assert decision.escalation_granted is False
    assert "9b" in decision.escalation_error
    assert "NOT granted" in decision.describe()
    assert decision.to_dict()["escalation_granted"] is False


def test_select_model_still_matches_decide() -> None:
    """``select_model`` is the RouterPolicy contract; it must not drift."""
    policy = _policy()
    for ctx in (
        RoutingContext(query="hi", complexity_score=0.05),
        RoutingContext(query="x", complexity_score=0.5),
        RoutingContext(query="x", complexity_score=0.9, metadata={"deep": True}),
    ):
        assert policy.select_model(ctx) == policy.decide(ctx).model


def test_decide_marks_a_sticky_reuse() -> None:
    policy = _policy()
    session = {"session_id": "s"}
    policy.decide(RoutingContext(query="hi", complexity_score=0.05, metadata=session))
    later = policy.decide(
        RoutingContext(query="hard", complexity_score=0.9, metadata=session)
    )
    assert later.sticky is True
    assert later.model == "qwen3.5:2b"


# ------------------------------------------------------- context propagation
def test_build_routing_context_carries_the_session_id() -> None:
    from openjarvis.learning.routing.router import build_routing_context

    ctx = build_routing_context("hi", session_id="sess-42")
    assert ctx.metadata["session_id"] == "sess-42"


def test_build_routing_context_omits_empty_session_and_false_escalation() -> None:
    from openjarvis.learning.routing.router import build_routing_context

    ctx = build_routing_context("hi")
    assert "session_id" not in ctx.metadata
    assert "escalate" not in ctx.metadata


def test_build_routing_context_escalate_flag_is_honoured() -> None:
    from openjarvis.learning.routing.router import build_routing_context

    ctx = build_routing_context("anything", escalate=True)
    assert _policy().select_model(ctx) == "qwen3.5:9b"


# ------------------------------------------------------------------- registry
def test_policy_is_registered_in_production_registry() -> None:
    from openjarvis.core.registry import RouterPolicyRegistry
    from openjarvis.learning import ensure_registered

    ensure_registered()
    assert RouterPolicyRegistry.contains("tiered")
    created = RouterPolicyRegistry.create(
        "tiered", available_models=ALL_THREE, default_model="qwen3.5:4b"
    )
    assert created.select_model(RoutingContext(complexity_score=0.5)) == "qwen3.5:4b"
