"""Which router policy, if any, actually runs for this configuration.

The CLI used to resolve this inline with a rule that quietly disabled routing
whenever ``learning.enabled`` was false::

    if not override and config.learning.enabled:
        policy = config.learning.routing.policy

``learning.enabled`` gates the *learning loop* (trace-driven policy updates). It
has nothing to do with whether a routing policy should run, so a user who set
``[learning.routing] policy = "tiered"`` — as the Phase 14 documentation says to
do — got the configured default model instead, with nothing on screen to say why.

The rule here keeps the old default behaviour intact while honouring an explicit
choice:

* a CLI override always wins;
* with ``learning.enabled = true`` the configured policy runs (unchanged);
* with learning disabled, a policy that differs from the built-in default is
  still honoured, because naming one is deliberate;
* otherwise nothing runs, which is exactly what happened before this phase.

That last point is the backward-compatibility guarantee: ``policy = "heuristic"``
plus learning disabled still means "do not route", so the pinned default in
``tests/core/test_config.py`` keeps its meaning.
"""

from __future__ import annotations

import re
from typing import Any, List, Sequence

#: The shipped default. Setting exactly this value is not an opt-in.
DEFAULT_ROUTER_POLICY = "heuristic"

#: Size markers used to identify the fast-lane and deep models by token, so a
#: 12B model is never mistaken for 2B.
FAST_LANE_MARKER = "2b"
DEEP_MARKER = "9b"


def fast_lane_enabled(config: Any) -> bool:
    """Whether automatic 2B fast-lane routing is explicitly enabled."""
    routing = getattr(getattr(config, "learning", None), "routing", None)
    return bool(getattr(routing, "enable_fast_lane", False))


def _size_tokens(model_id: str) -> List[str]:
    return [t for t in re.split(r"[^a-z0-9.]+", (model_id or "").lower()) if t]


def is_fast_lane_model(model_id: str) -> bool:
    """True when *model_id* names the 2B fast-lane tier."""
    return FAST_LANE_MARKER in _size_tokens(model_id)


def is_deep_model(model_id: str) -> bool:
    """True when *model_id* names the 9B explicit-only tier."""
    return DEEP_MARKER in _size_tokens(model_id)


def filter_fast_lane_candidates(
    candidates: Sequence[Any],
    *,
    configured_model: str = "",
    enabled: bool = False,
    allow_deep: bool = False,
) -> List[Any]:
    """Drop non-configured 2B and deep-tier candidates unless allowed.

    The configured model is kept (the user asked for it directly), and when the
    2B is the only model available it stays as the honest fallback. Disabling
    the lane must also never turn into an automatic 9B choice: if removing the
    2B would leave only deep-tier models, return no candidates so the caller
    keeps its configured model.

    The deep tier (9B) is explicit-only. Capability-only routing otherwise
    ranks it above the resident 4B even when the configured model can serve the
    step, silently swapping to a slower model and ignoring the caller's model.
    Deep candidates are therefore removed unless the configured model itself is
    the deep tier or the caller explicitly opts in via ``allow_deep``.
    """
    items = list(candidates)
    configured = str(configured_model or "")
    if not allow_deep and not is_deep_model(configured):
        items = [
            model
            for model in items
            if not is_deep_model(str(getattr(model, "model_id", "") or ""))
        ]
        if not items:
            return []
    if enabled:
        return items
    kept = [
        model
        for model in items
        if not (
            is_fast_lane_model(str(getattr(model, "model_id", "") or ""))
            and str(getattr(model, "model_id", "") or "") != configured
        )
    ]
    if not kept:
        return items
    if len(kept) != len(items) and not is_deep_model(configured):
        if not any(
            not is_deep_model(str(getattr(model, "model_id", "") or ""))
            for model in kept
        ):
            return []
    return kept


def _config_policy(config: Any) -> str:
    learning = getattr(config, "learning", None)
    routing = getattr(learning, "routing", None)
    return str(getattr(routing, "policy", "") or "").strip()


def learning_enabled(config: Any) -> bool:
    return bool(getattr(getattr(config, "learning", None), "enabled", False))


def resolve_router_policy(config: Any, override: str | None = None) -> str:
    """Return the policy name to run, or ``""`` for no routing.

    Empty string means "keep the configured default model", not an error.
    """
    chosen = str(override or "").strip()
    if chosen:
        return chosen

    if config is None:
        return ""
    policy = _config_policy(config)
    if learning_enabled(config):
        return policy
    # A non-default policy is an explicit request even with learning off.
    if policy and policy != DEFAULT_ROUTER_POLICY:
        return policy
    return ""


def describe_routing(config: Any, override: str | None = None) -> dict[str, Any]:
    """Explain the decision, for ``jarvis config show`` and for receipts."""
    policy = _config_policy(config) if config is not None else ""
    effective = resolve_router_policy(config, override)
    if not effective:
        reason = (
            f"policy is the default ({DEFAULT_ROUTER_POLICY!r}) and "
            "[learning] enabled = false"
            if policy == DEFAULT_ROUTER_POLICY
            else "no routing policy configured"
        )
    elif override:
        reason = "selected by --route"
    elif learning_enabled(config):
        reason = "[learning] enabled = true"
    else:
        reason = "non-default policy configured"
    return {
        "configured_policy": policy,
        "learning_enabled": learning_enabled(config),
        "effective_policy": effective,
        "reason": reason,
    }


__all__ = [
    "DEFAULT_ROUTER_POLICY",
    "DEEP_MARKER",
    "FAST_LANE_MARKER",
    "describe_routing",
    "fast_lane_enabled",
    "filter_fast_lane_candidates",
    "is_deep_model",
    "is_fast_lane_model",
    "learning_enabled",
    "resolve_router_policy",
]
