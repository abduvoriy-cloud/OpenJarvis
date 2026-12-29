"""Deterministic model routing over real, evidence-backed capabilities.

The router answers one question: *given a task's requirements and the models
that are actually available, which model should run this step, and why?*

Design rules:

* **Fail closed.** A requirement that cannot be proven is not satisfied.
* **Local first.** Unless the caller explicitly allows cloud, only local
  engines are candidates.  There is no hidden fallback.
* **Explainable.** Every decision carries the winning reasons and the
  rejection reason for every other candidate, so the trace can show the user
  why JARVIS picked a model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, List, Mapping, Optional, Sequence, Tuple

from openjarvis.orchestration.capabilities import ModelCapabilities


@dataclass(frozen=True, slots=True)
class TaskRequirements:
    """What a plan step needs from a model."""

    needs_chat: bool = True
    needs_tools: bool = False
    needs_vision: bool = False
    min_context: Optional[int] = None
    min_parameters_b: Optional[float] = None
    allow_cloud: bool = False
    prefer: str = "quality"  # "quality" | "speed"
    #: How much output the step is expected to generate. Only used to price a
    #: candidate model when measured throughput is available; it never changes
    #: which model is *eligible*.
    expected_output_tokens: int = 160

    def describe(self) -> str:
        parts: List[str] = []
        if self.needs_chat:
            parts.append("chat")
        if self.needs_tools:
            parts.append("tool calling")
        if self.needs_vision:
            parts.append("vision")
        if self.min_context:
            parts.append(f">= {self.min_context} ctx")
        if self.min_parameters_b:
            parts.append(f">= {self.min_parameters_b}B")
        parts.append("cloud allowed" if self.allow_cloud else "local only")
        parts.append(self.prefer)
        return ", ".join(parts)


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    """The chosen model plus the evidence behind the choice."""

    model_id: str
    engine_key: str
    score: float = 0.0
    reasons: Tuple[str, ...] = field(default_factory=tuple)
    rejected: Tuple[Tuple[str, str], ...] = field(default_factory=tuple)
    requirements: Optional[TaskRequirements] = None
    #: Measured cost of the winning model, when one was available. Empty means
    #: the decision was made on capability alone (no throughput evidence).
    cost: Optional[dict] = None
    #: True when a more capable model was eligible but lost on measured cost.
    #: The caller may surface this; it is never silent.
    quality_limited: bool = False
    #: The model that lost on cost, when ``quality_limited`` is set.
    limited_from: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.model_id)

    def to_dict(self) -> dict:
        return {
            "model": self.model_id,
            "engine": self.engine_key,
            "score": round(self.score, 4),
            "reasons": list(self.reasons),
            "rejected": [{"model": m, "reason": r} for m, r in self.rejected],
            "requirements": (
                self.requirements.describe() if self.requirements else None
            ),
            "cost": dict(self.cost) if self.cost else None,
            "quality_limited": self.quality_limited,
            "limited_from": self.limited_from,
        }


def _score(
    model: ModelCapabilities,
    req: TaskRequirements,
    latency_ms: Optional[float] = None,
) -> float:
    params = model.parameter_count_b or 0.0
    context = model.context_length or 0
    if req.prefer == "speed":
        # Smaller is faster; scale so a 0.5B model beats a 30B one.
        size_score = 1.0 / (1.0 + params)
        context_score = min(context / 131072.0, 1.0) * 0.1
        if latency_ms is not None and latency_ms > 0:
            # Measured latency outranks the size proxy when both are available:
            # a small model on a busy host can be the slower choice, and the
            # proxy would confidently get that backwards.
            size_score *= 0.5
            size_score += 0.5 / (1.0 + float(latency_ms) / 1000.0)
    else:
        size_score = min(params / 32.0, 1.0)
        context_score = min(context / 262144.0, 1.0) * 0.2
    score = size_score + context_score
    if req.needs_tools and model.supports_tools is True:
        score += 0.05
    if req.needs_vision and model.supports_vision is True:
        score += 0.05
    if model.local:
        score += 0.01
    return round(score, 6)


def _cost_ratio(winner: Any, loser: Any, requirements: TaskRequirements) -> str:
    """Readable measured comparison, e.g. ``9.4x slower (36.1s vs 3.8s)``."""
    if loser is None or not getattr(loser, "known", False):
        return "its cost was not measured"
    tokens = requirements.expected_output_tokens
    fast = float(winner.predict_seconds(tokens))
    slow = float(loser.predict_seconds(tokens))
    if fast <= 0.0 or slow <= 0.0:
        return "an unmeasured cost"
    return f"{slow / fast:.1f}x slower ({slow:.1f}s vs {fast:.1f}s)"


class ModelRouter:
    """Pick the best available model for a set of requirements."""

    def route(
        self,
        requirements: TaskRequirements,
        candidates: Sequence[ModelCapabilities],
        *,
        latency_ms: Optional[Mapping[Tuple[str, str], float]] = None,
        costs: Optional[Mapping[str, Any]] = None,
    ) -> RoutingDecision:
        """Choose a model.

        Two objectives, both gated by capability:

        * ``prefer="speed"`` - minimise predicted wall time.
        * ``prefer="quality"`` - maximise capability *per second*, so a model
          that is 8 % more capable but nine times slower does not win a step the
          smaller model can serve. Capability still decides eligibility, so a
          genuinely hard step keeps its model.

        ``costs`` maps model id to a measured ``InferenceCost``. When it does not
        cover every eligible candidate the router falls back to capability-only
        scoring and says so, because ranking measured models against unmeasured
        ones silently rewards the unmeasured.
        """
        scored: List[Tuple[float, ModelCapabilities, Tuple[str, ...]]] = []
        rejected: List[Tuple[str, str]] = []
        for model in candidates:
            if not model.model_id:
                continue
            if not requirements.allow_cloud and not model.local:
                rejected.append((model.model_id, "cloud model while local-only"))
                continue
            ok, reasons = model.supports_requirement(
                needs_chat=requirements.needs_chat,
                needs_tools=requirements.needs_tools,
                needs_vision=requirements.needs_vision,
                min_context=requirements.min_context,
            )
            if not ok:
                rejected.append((model.model_id, "; ".join(reasons)))
                continue
            if requirements.min_parameters_b is not None:
                params = model.parameter_count_b
                if params is None:
                    rejected.append(
                        (
                            model.model_id,
                            f"parameter count unknown, need >= {requirements.min_parameters_b}B",
                        )
                    )
                    continue
                if params < requirements.min_parameters_b:
                    rejected.append(
                        (
                            model.model_id,
                            f"{params}B < required {requirements.min_parameters_b}B",
                        )
                    )
                    continue
                reasons = reasons + [
                    f"size: {params}B >= {requirements.min_parameters_b}B"
                ]
            measured = None
            if latency_ms is not None:
                measured = latency_ms.get((model.model_id, model.engine_key))
                if measured is None and model.engine_key == "":
                    # Callers that only know model ids (the health registry keys
                    # on both) should not lose the measurement to a blank engine.
                    for (model_id, _engine), value in latency_ms.items():
                        if model_id == model.model_id:
                            measured = value
                            break
            scored.append(
                (_score(model, requirements, measured), model, tuple(reasons))
            )
        if not scored:
            engine_key = candidates[0].engine_key if candidates else ""
            return RoutingDecision(
                model_id="",
                engine_key=engine_key,
                reasons=(
                    "no available model satisfies: " + requirements.describe(),
                ),
                rejected=tuple(rejected),
                requirements=requirements,
            )

        priced = self._price(requirements, scored, costs)
        if priced is not None:
            best_score, best, best_reasons, best_cost, limited_from = priced
            for _, model, _ in scored:
                if model.model_id == best.model_id:
                    continue
                cost = (costs or {}).get(model.model_id)
                if cost is not None and getattr(cost, "known", False):
                    rejected.append(
                        (
                            model.model_id,
                            self._lost_on(
                                requirements,
                                model,
                                cost,
                                best,
                                best_cost,
                            ),
                        )
                    )
                else:
                    rejected.append(
                        (model.model_id, "no measured cost; ranked on capability")
                    )
            return RoutingDecision(
                model_id=best.model_id,
                engine_key=best.engine_key,
                score=best_score,
                reasons=best_reasons + (f"source: {best.source}",),
                rejected=tuple(rejected),
                requirements=requirements,
                cost=best_cost.to_dict() if best_cost is not None else None,
                quality_limited=bool(limited_from),
                limited_from=limited_from,
            )

        scored.sort(key=lambda item: (-item[0], item[1].model_id))
        best_score, best, best_reasons = scored[0]
        for score, model, _ in scored[1:]:
            rejected.append(
                (model.model_id, f"lower score {score:.3f} < {best_score:.3f}")
            )
        return RoutingDecision(
            model_id=best.model_id,
            engine_key=best.engine_key,
            score=best_score,
            reasons=best_reasons + (f"source: {best.source}",),
            rejected=tuple(rejected),
            requirements=requirements,
        )

    @staticmethod
    def _lost_on(
        requirements: TaskRequirements,
        model: ModelCapabilities,
        cost: Any,
        winner: ModelCapabilities,
        winner_cost: Any,
    ) -> str:
        """Why *model* lost to *winner*, in the objective actually used."""
        seconds = float(cost.predict_seconds(requirements.expected_output_tokens))
        winner_seconds = (
            float(winner_cost.predict_seconds(requirements.expected_output_tokens))
            if winner_cost is not None
            else 0.0
        )
        where = "resident" if getattr(cost, "resident", False) else "reload"
        if requirements.prefer == "speed":
            return (
                f"slower: predicted {seconds:.1f}s vs {winner_seconds:.1f}s "
                f"for ~{requirements.expected_output_tokens} tokens "
                f"({cost.decode_ms_per_token:.1f} ms/token, {where})"
            )
        return (
            f"lower capability per second: {seconds:.1f}s predicted vs "
            f"{winner_seconds:.1f}s for ~{requirements.expected_output_tokens} "
            f"tokens ({cost.decode_ms_per_token:.1f} ms/token, {where}, "
            f"vram fit {cost.fit_ratio:.2f})"
        )

    def _price(
        self,
        requirements: TaskRequirements,
        scored: Sequence[Tuple[float, ModelCapabilities, Tuple[str, ...]]],
        costs: Optional[Mapping[str, Any]],
    ) -> Optional[Tuple[float, ModelCapabilities, Tuple[str, ...], Any, str]]:
        """Rank by measured cost. ``None`` when the evidence is incomplete."""
        if not costs:
            return None
        priced: List[Tuple[float, ModelCapabilities, Tuple[str, ...], Any]] = []
        for capability, model, reasons in scored:
            cost = costs.get(model.model_id)
            if cost is None or not getattr(cost, "known", False):
                return None
            seconds = float(
                cost.predict_seconds(requirements.expected_output_tokens)
            )
            # A zero-second prediction is impossible for a real call; clamp so a
            # formatting bug cannot win by accident.
            seconds = max(seconds, 0.05)
            if requirements.prefer == "speed":
                value = 1.0 / seconds
            else:
                value = capability / seconds
            reason = (
                f"predicted {seconds:.1f}s for ~{requirements.expected_output_tokens} "
                f"tokens ({cost.decode_ms_per_token:.1f} ms/token, "
                f"{'resident' if cost.resident else 'reload'})"
            )
            priced.append((value, model, tuple(reasons) + (reason,), cost))
        if not priced:
            return None
        priced.sort(key=lambda item: (-item[0], item[1].model_id))
        best_value, best, best_reasons, best_cost = priced[0]
        # Was a strictly more capable model eligible? If so, the choice was
        # cost-driven and must say so rather than look like a capability call.
        best_capability = max(item[0] for item in scored)
        best_capability_model = next(
            model for capability, model, _ in scored if capability == best_capability
        )
        limited_from = ""
        if (
            best_capability_model.model_id != best.model_id
            and best_capability > _score(best, requirements) * 1.05
        ):
            limited_from = best_capability_model.model_id
            best_reasons = best_reasons + (
                f"cost-limited: {limited_from} is more capable but "
                f"{_cost_ratio(best_cost, costs.get(limited_from), requirements)}",
            )
        return best_value, best, best_reasons, best_cost, limited_from

    def route_from_ids(
        self,
        requirements: TaskRequirements,
        candidates: Iterable[ModelCapabilities],
        *,
        fallback_model: str = "",
        latency_ms: Optional[Mapping[Tuple[str, str], float]] = None,
        costs: Optional[Mapping[str, Any]] = None,
    ) -> RoutingDecision:
        """Route, falling back to *fallback_model* only when it is a candidate.

        The fallback is never invented: if the caller-supplied model is not in
        the candidate set, the decision stays empty and the caller must handle
        "no eligible model" honestly.
        """
        materialised = list(candidates)
        decision = self.route(
            requirements, materialised, latency_ms=latency_ms, costs=costs
        )
        if decision.ok:
            return decision
        if fallback_model:
            for model in materialised:
                if model.model_id != fallback_model:
                    continue
                if not model.can_chat():
                    # Never fall back to a model the engine explicitly
                    # reports as unable to serve chat (embedding-only) or
                    # one whose name marks it as an embedding model.
                    break
                return RoutingDecision(
                    model_id=model.model_id,
                    engine_key=model.engine_key,
                    score=0.0,
                    reasons=(
                        "no model met all requirements; using the caller's "
                        f"configured model for {requirements.describe()}",
                    ),
                    rejected=decision.rejected,
                    requirements=requirements,
                )
        return decision


__all__ = ["ModelRouter", "RoutingDecision", "TaskRequirements"]
