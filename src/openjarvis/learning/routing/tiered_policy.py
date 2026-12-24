"""Three-tier routing policy for the Qwen3.5 family, from measured evidence.

Phase 12 measured what each installed model is actually good for on this
hardware; Phase 13 measured how fast each one runs once its GPU layers are
placed correctly. This policy turns those two results into routing rules.

The shape it implements is a **two-model router with one explicit escalation**,
because that is what the measurements support:

* ``qwen3.5:4b`` — the resident default. It never failed hard reasoning and
  matched the 9B on every other hard category, while running ~3x faster than the
  9B once fully offloaded (33.5 vs 10.4 tok/s).
* ``qwen3.5:2b`` — the fast lane, for low-risk, latency-sensitive work. It is
  competent at tools, planning, code and instruction following at ~1.4x the 4B's
  speed (46.4 tok/s), and is excluded for arithmetic.
* ``qwen3.5:9b`` — **explicit escalation only**. On everything measured it was
  slower, hungrier, and not more accurate than the 4B, so routing to it
  automatically would buy nothing and cost a ~20 s swap.

Two rules are deliberately asymmetric:

1. **The 9B is never chosen without being asked for.** Silence is not evidence
   of need. A caller opts in via context metadata.
2. **The 2B is never chosen for arithmetic.** That is the one measured capability
   boundary: it got multi-step percentage problems wrong where the 4B and 9B got
   them right.

Speed comes from the GPU offload profile (``openjarvis.engine.offload``), which
the engine applies per model automatically. This module only decides *which*
model runs, so a routing change and a placement change stay independently
testable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

from openjarvis.core.registry import RouterPolicyRegistry
from openjarvis.core.types import RoutingContext
from openjarvis.learning._stubs import RouterPolicy

#: Tier markers matched against the size token of an available model id, e.g.
#: ``qwen3.5:4b`` -> ``4b``. Tokenised rather than substring-matched so a
#: ``12b`` model is never mistaken for the ``2b`` tier.
FAST_MARKER = "2b"
DEFAULT_MARKER = "4b"
DEEP_MARKER = "9b"

#: Complexity below which the fast lane is allowed to serve the request.
#: Chosen to line up with the ``low`` band the existing complexity estimator
#: uses, so the two routers disagree about the same queries rather than drifting.
FAST_MAX_COMPLEXITY = 0.20

#: Urgency above which latency beats everything else (matches HeuristicRouter's
#: rule 5 threshold so an urgency override means the same thing in both).
FAST_MIN_URGENCY = 0.80

#: Context metadata keys that request the deep tier explicitly.
ESCALATION_KEYS = ("escalate", "allow_escalation", "deep")

#: Quantity words that, combined with at least two numbers, mark a word problem
#: rather than casual arithmetic. The Phase 12 tank problem ("2500 litres,
#: 1825 full, gains 500") scores complexity 0.12 with no math signal, yet it is
#: exactly the multi-step case the 2B got wrong, so the fast lane must not take
#: it just because the shared classifier under-reads it.
_ARITHMETIC_WORDS = (
    "percent",
    "%",
    "total",
    "remaining",
    "left over",
    "average",
    "mean of",
    "ratio",
    "fraction",
    "half",
    "third",
    "quarter",
    "times",
    "each",
    "per ",
    "profit",
    "discount",
    "interest",
    "distance",
    "speed",
    "rate of",
    "how many",
    "how much",
)

#: Phrases that mark a reasoning task rather than a chat turn. A query can be
#: short and still need the default tier. Matched on word boundaries: a substring
#: test would make "improve" match "prove" and "proofread" match "proof", sending
#: ordinary editing requests to the slow tier for no reason.
_REASONING_RE = re.compile(
    r"\b(?:prove|proof|theorem|contradiction|derive|derivation|"
    r"step[- ]by[- ]step)\b",
    re.IGNORECASE,
)

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


def _is_arithmetic_problem(text: str) -> bool:
    """A word problem: two or more numbers plus a quantity/operation word.

    ``2+2`` stays out (one number repeated, no word), so trivial arithmetic is
    still served by the fast lane.
    """
    if len(_NUMBER_RE.findall(text or "")) < 2:
        return False
    lowered = (text or "").lower()
    return any(word in lowered for word in _ARITHMETIC_WORDS)


def _needs_reasoning(text: str) -> bool:
    """A proof-style request, matched on whole words."""
    return bool(_REASONING_RE.search(text or ""))



def _size_tokens(model_id: str) -> List[str]:
    """Split a model id into lowercase alphanumeric tokens.

    ``qwen3.5:4b`` -> ``["qwen3.5", "4b"]``; ``qwen3.5:12b`` keeps ``12b``
    intact so it does not match the ``2b`` marker.
    """
    return [t for t in re.split(r"[^a-z0-9.]+", (model_id or "").lower()) if t]


def _find_tier(available: List[str], marker: str) -> Optional[str]:
    """First available model whose size token is exactly *marker*."""
    for model_id in available:
        if marker in _size_tokens(model_id):
            return model_id
    return None


@dataclass(frozen=True)
class TieredDecision:
    """The chosen model plus why, in a form a caller can report honestly."""

    model: str
    tier: str
    #: The caller explicitly asked for the deep tier.
    escalation_requested: bool = False
    #: The request was granted (the deep model exists and was chosen).
    escalation_granted: bool = False
    #: Why an escalation could not be granted. Empty when not applicable.
    escalation_error: str = ""
    #: The decision reused a model already selected for this session.
    sticky: bool = False

    def to_dict(self) -> dict:
        return {
            "model": self.model,
            "tier": self.tier,
            "escalation_requested": self.escalation_requested,
            "escalation_granted": self.escalation_granted,
            "escalation_error": self.escalation_error,
            "sticky": self.sticky,
        }

    def describe(self) -> str:
        """One line safe to print or log."""
        parts = [f"tier={self.tier}", f"model={self.model or 'none'}"]
        if self.escalation_requested:
            if self.escalation_granted:
                parts.append("escalated")
            else:
                parts.append(f"escalation NOT granted ({self.escalation_error})")
        if self.sticky:
            parts.append("sticky")
        return ", ".join(parts)


class TieredRouterPolicy(RouterPolicy):
    """Route to fast / default / deep by measured capability and urgency.

    Falls back gracefully: if a tier's model is not installed, the next tier
    down serves the request rather than failing. The one exception is
    escalation — if the deep model is absent, the decision degrades to the
    default rather than pretending the escalation happened.
    """

    def __init__(
        self,
        available_models: Optional[List[str]] = None,
        *,
        default_model: str = "",
        fallback_model: str = "",
        fast_lane_enabled: bool = False,
    ) -> None:
        self._available = list(available_models or [])
        self._default = default_model
        self._fallback = fallback_model
        # The 2B fast lane is opt-in; without this flag the default tier runs.
        self._fast_lane_enabled = bool(fast_lane_enabled)
        # Session -> model that is already resident for it. Routing is sticky
        # because a tier flip is not free: measured cold reloads are 4.4 s (2B)
        # and 5.2 s (4B), and the 4B's 3935 MB leaves 161 MB, so swapping also
        # evicts VRAM. Re-deciding the same question every turn would pay that
        # repeatedly for no benefit.
        self._sticky: dict[str, str] = {}
        self._sticky_order: List[str] = []
        self._sticky_limit = 256

    # -------------------------------------------------------------- stickiness
    def _remember(self, session: str, model: str) -> None:
        if session not in self._sticky:
            self._sticky_order.append(session)
            if len(self._sticky_order) > self._sticky_limit:
                oldest = self._sticky_order.pop(0)
                self._sticky.pop(oldest, None)
        self._sticky[session] = model

    def resident_model(self, session: str) -> str:
        """The model already chosen for *session*, or ``""`` if none."""
        return self._sticky.get(session, "")

    def forget_session(self, session: str) -> None:
        self._sticky.pop(session, None)
        if session in self._sticky_order:
            self._sticky_order.remove(session)

    @property
    def available_models(self) -> List[str]:
        return list(self._available)

    # ------------------------------------------------------------------ rules
    def _wants_deep(self, context: RoutingContext) -> bool:
        """True only when the caller explicitly asked for the deep tier."""
        for key in ESCALATION_KEYS:
            if context.metadata.get(key):
                return True
        tier = str(context.metadata.get("tier", "")).strip().lower()
        return tier == "deep"

    def _fast_eligible(self, context: RoutingContext) -> bool:
        """Whether the fast lane may serve this request.

        The arithmetic exclusion is absolute: it is the one place the 2B was
        measured to be wrong, so neither low complexity nor high urgency buys it
        back. It is applied before the urgency shortcut, which otherwise sends
        every "urgent" arithmetic question to the model that cannot do it.

        The shared complexity estimator under-reads word problems — the Phase 12
        tank problem scored 0.12 — so this gate also looks at the query itself
        for multi-step arithmetic and proof-style reasoning. That check only ever
        *removes* fast-lane eligibility; it never promotes anything to the deep
        tier.
        """
        if not self._fast_lane_enabled:
            return False
        if context.has_math and context.complexity_score > FAST_MAX_COMPLEXITY:
            return False
        text = getattr(context, "query", "") or ""
        if _is_arithmetic_problem(text) or _needs_reasoning(text):
            return False
        if context.urgency >= FAST_MIN_URGENCY:
            return True
        return context.complexity_score <= FAST_MAX_COMPLEXITY

    def tier_for(self, context: RoutingContext) -> str:
        """The tier name this context maps to, before availability is checked."""
        if self._wants_deep(context):
            return "deep"
        if self._fast_eligible(context):
            return "fast"
        return "default"

    def select_model(self, context: RoutingContext) -> str:
        return self.decide(context).model

    def decide(self, context: RoutingContext) -> TieredDecision:
        """Choose a model and record enough context to report the choice honestly.

        ``select_model`` delegates here so the ``RouterPolicy`` contract is
        unchanged; callers that can show the user *why* should use this instead.
        """
        available = self._available
        if not available:
            return TieredDecision(
                model=self._default or self._fallback or "", tier="none"
            )

        session = str(context.metadata.get("session_id", "") or "")
        wants_deep = self._wants_deep(context)

        # An explicit escalation always wins, and moves the session up: a later
        # turn that does not escalate must not drag a hard conversation back
        # down to a model that already failed it.
        if wants_deep:
            deep = _find_tier(available, DEEP_MARKER)
            if deep:
                if session:
                    self._remember(session, deep)
                return TieredDecision(
                    model=deep,
                    tier="deep",
                    escalation_requested=True,
                    escalation_granted=True,
                )
            # Asked for, but not available. Fall through to the normal path and
            # report the failure rather than returning a model while implying
            # the escalation happened.
            error = f"no {DEEP_MARKER} model is available"
        else:
            error = ""

        tier = "default" if wants_deep else self.tier_for(context)

        # Sticky: keep a session on the model that is already loaded for it,
        # unless this turn escalates. This is what avoids paying the swap cost
        # on every alternation between the fast lane and the default.
        if session:
            current = self._sticky.get(session)
            if current and current in available:
                return TieredDecision(
                    model=current,
                    tier=tier,
                    escalation_requested=wants_deep,
                    escalation_granted=False,
                    escalation_error=error,
                    sticky=True,
                )

        if tier == "fast":
            fast = _find_tier(available, FAST_MARKER)
            if fast:
                if session:
                    self._remember(session, fast)
                return TieredDecision(
                    model=fast,
                    tier="fast",
                    escalation_requested=wants_deep,
                    escalation_error=error,
                )

        chosen = (
            _find_tier(available, DEFAULT_MARKER)
            or (self._default if self._default in available else "")
            or (self._fallback if self._fallback in available else "")
            or available[0]
        )
        if session:
            self._remember(session, chosen)
        return TieredDecision(
            model=chosen,
            tier=tier if tier != "deep" else "default",
            escalation_requested=wants_deep,
            escalation_error=error,
        )



def ensure_registered() -> None:
    """Register the tiered policy under ``"tiered"`` if not already present."""
    if not RouterPolicyRegistry.contains("tiered"):
        RouterPolicyRegistry.register_value("tiered", TieredRouterPolicy)


ensure_registered()

__all__ = [
    "DEFAULT_MARKER",
    "DEEP_MARKER",
    "FAST_MARKER",
    "TieredDecision",
    "TieredRouterPolicy",
    "ensure_registered",
]
