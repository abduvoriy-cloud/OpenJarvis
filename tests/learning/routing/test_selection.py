"""Which router policy actually runs, and why (``selection`` module).

``learning.enabled`` gates the trace-driven learning loop, not routing. These
tests pin both the new behaviour (an explicit non-default policy is honoured)
and the backward-compatibility guarantee (default policy + learning off still
means "do not route").
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.learning.routing.selection import (
    DEFAULT_ROUTER_POLICY,
    describe_routing,
    filter_fast_lane_candidates,
    learning_enabled,
    resolve_router_policy,
)


def _config(policy: str, *, enabled: bool = False) -> JarvisConfig:
    config = JarvisConfig()
    config.learning.routing.policy = policy
    config.learning.enabled = enabled
    return config


# ------------------------------------------------------------ backward compat
def test_builtin_default_with_learning_off_does_not_route() -> None:
    """The guarantee Phase 14 must not break."""
    assert DEFAULT_ROUTER_POLICY == "heuristic"
    assert resolve_router_policy(_config("heuristic", enabled=False)) == ""


def test_builtin_default_matches_the_shipped_config() -> None:
    assert JarvisConfig().learning.routing.policy == DEFAULT_ROUTER_POLICY


# ------------------------------------------------------------ explicit choice
def test_non_default_policy_runs_even_with_learning_off() -> None:
    assert resolve_router_policy(_config("tiered", enabled=False)) == "tiered"


def test_configured_policy_runs_when_learning_is_on() -> None:
    assert resolve_router_policy(_config("heuristic", enabled=True)) == "heuristic"
    assert resolve_router_policy(_config("tiered", enabled=True)) == "tiered"


def test_cli_override_always_wins() -> None:
    config = _config("tiered", enabled=False)
    assert resolve_router_policy(config, "learned") == "learned"


def test_override_wins_even_when_nothing_is_configured() -> None:
    assert resolve_router_policy(JarvisConfig(), "tiered") == "tiered"


def test_blank_policy_and_no_override_does_not_route() -> None:
    assert resolve_router_policy(_config("", enabled=True)) == ""


def test_missing_config_object_does_not_route() -> None:
    assert resolve_router_policy(None) == ""


def test_learning_enabled_helper_reads_the_flag() -> None:
    assert learning_enabled(_config("heuristic", enabled=True)) is True
    assert learning_enabled(_config("heuristic", enabled=False)) is False


# ---------------------------------------------------------------- explanation
def test_describe_reports_silent_non_routing() -> None:
    info = describe_routing(_config("heuristic", enabled=False))
    assert info["configured_policy"] == "heuristic"
    assert info["learning_enabled"] is False
    assert info["effective_policy"] == ""
    assert "default" in info["reason"]


def test_describe_reports_the_explicit_non_default_policy() -> None:
    info = describe_routing(_config("tiered", enabled=False))
    assert info["effective_policy"] == "tiered"
    assert "non-default" in info["reason"]


def test_describe_reports_a_cli_override() -> None:
    info = describe_routing(_config("tiered", enabled=False), "learned")
    assert info["effective_policy"] == "learned"
    assert "--route" in info["reason"]


def test_describe_reports_learning_enabled_reason() -> None:
    info = describe_routing(_config("tiered", enabled=True))
    assert "enabled" in info["reason"]


@pytest.mark.parametrize("policy", ["tiered", "learned", "heuristic"])
def test_describe_never_raises_for_known_policies(policy: str) -> None:
    info = describe_routing(_config(policy, enabled=False))
    assert set(info) == {
        "configured_policy",
        "learning_enabled",
        "effective_policy",
        "reason",
    }


def _models(*model_ids: str) -> list:
    return [SimpleNamespace(model_id=model_id) for model_id in model_ids]


def test_deep_tier_candidates_are_excluded_unless_explicitly_allowed() -> None:
    candidates = _models("qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b")

    default = filter_fast_lane_candidates(
        candidates, configured_model="qwen3.5:4b", enabled=False
    )
    assert [m.model_id for m in default] == ["qwen3.5:4b"]

    fast = filter_fast_lane_candidates(
        candidates, configured_model="qwen3.5:4b", enabled=True
    )
    assert [m.model_id for m in fast] == ["qwen3.5:2b", "qwen3.5:4b"]

    allowed = filter_fast_lane_candidates(
        candidates, configured_model="qwen3.5:4b", enabled=False, allow_deep=True
    )
    assert "qwen3.5:9b" in [m.model_id for m in allowed]


def test_explicit_deep_model_is_kept_as_configured_choice() -> None:
    candidates = _models("qwen3.5:4b", "qwen3.5:9b")
    kept = filter_fast_lane_candidates(
        candidates, configured_model="qwen3.5:9b", enabled=False
    )
    assert "qwen3.5:9b" in [m.model_id for m in kept]


def test_only_deep_candidates_are_not_an_automatic_fallback_for_4b() -> None:
    assert (
        filter_fast_lane_candidates(
            _models("qwen3.5:9b"), configured_model="qwen3.5:4b", enabled=False
        )
        == []
    )
