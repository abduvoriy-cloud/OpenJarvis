"""One request, one pipeline, one evidence record.

JARVIS already had the parts: request memory in ``memory.request_context``,
capability probing and routing in ``orchestration``, planning and execution in
``OrchestrationCoordinator``, failure/retry policy in ``core.failures``, and
verification receipts in ``core.verification``. What was missing was a single
object that runs them in order for one request and leaves behind a record an
operator can audit:

    understand -> retrieve -> route -> plan -> execute -> verify -> remember -> answer

The pipeline does not re-implement any of those stages. It calls them, times
them with ``perf_counter``, and records what each one was given and what it
produced. Failure of an optional stage (memory, health) is reported, never
swapped for invented success.

Provenance is explicit because it matters when judging the system:

* understanding is ``heuristic`` (deterministic, offline);
* routing is ``capabilities+health`` (engine/catalog evidence plus real call
  results);
* the plan says ``model`` or ``fallback`` - the planner's own honest label;
* the answer is ``model`` text, and verification is what receipts say.

Nothing here calls a paid API, downloads a model, or writes memory when the run
was not verified.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence

from openjarvis.intelligence.model_health import (
    ModelHealthRegistry,
    get_default_registry,
)
from openjarvis.intelligence.understanding import Understanding, understand
from openjarvis.memory.request_context import (
    PROJECT_AMBIGUOUS,
    intelligence_from_config,
    record_completed_task,
)
from openjarvis.orchestration.capabilities import available_models
from openjarvis.orchestration.router import (
    ModelRouter,
    RoutingDecision,
    TaskRequirements,
)
from openjarvis.vision.inputs import ImageInput, VisionRequest
from openjarvis.vision.provider import LocalEngineVisionProvider

logger = logging.getLogger(__name__)

EVIDENCE_CONTRACT_ID = "openjarvis.intelligence.v1"


@dataclass
class PreparedRequest:
    """The reading, context and routing decided before any execution."""

    understanding: Understanding
    memory: Any = None
    memory_source: str = "unavailable"
    memory_note: str = ""
    project: str = ""
    planning_context: str = ""
    routing: Dict[str, Any] = field(default_factory=dict)
    permission_check: Any = None
    timings: Dict[str, float] = field(default_factory=dict)
    images: Sequence[ImageInput] = field(default_factory=tuple)
    context: Any = None
    context_source: str = ""
    context_note: str = ""
    context_provider_used: bool = False

    @property
    def requires_clarification(self) -> bool:
        return self.understanding.requires_clarification

    @property
    def context_observability(self) -> Dict[str, Any]:
        """Counts, reasons and provenance only - never retrieved text."""
        if not (self.context_provider_used or self.context is not None):
            return {}
        return {
            "source": self.context_source,
            "note": self.context_note,
            "available": self.context is not None,
            "provider_used": self.context_provider_used,
            "retrieval": _context_observability(self.context),
        }

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "understanding": self.understanding.to_dict(),
            "memory_source": self.memory_source,
            "memory_note": self.memory_note,
            "project": self.project,
            "routing": dict(self.routing),
            "requires_clarification": self.requires_clarification,
            "image_count": len(self.images),
            "timings": dict(self.timings),
        }
        if self.context_provider_used or self.context is not None:
            data["context"] = self.context_observability
        return data


@dataclass
class PipelineResult:
    """What one pipeline run produced, including its audit record."""

    answer: str
    understanding: Understanding
    evidence: Dict[str, Any]
    orchestration: Any = None
    clarification: str = ""
    memory_record: Any = None

    @property
    def ok(self) -> bool:
        if self.clarification:
            return False
        return bool(getattr(self.orchestration, "ok", False))

    @property
    def plan_source(self) -> str:
        plan = getattr(self.orchestration, "plan", None)
        return str(getattr(plan, "source", "") or "")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "answer": self.answer,
            "ok": self.ok,
            "clarification": self.clarification,
            "plan_source": self.plan_source,
            "evidence": dict(self.evidence),
        }


def _ms(start: float, end: float) -> float:
    return round((end - start) * 1000.0, 3)


#: Keys kept when a context provider returns a plain dict instead of the real
#: ``ContextRetrievalResult``.  Text-bearing fields are deliberately absent.
_CONTEXT_OBSERVABILITY_KEYS = frozenset(
    {
        "query",
        "project",
        "resolution",
        "resolution_candidates",
        "count",
        "record_ids",
        "withheld",
        "stale",
        "candidates_scanned",
        "dropped_by_score",
        "dropped_by_budget",
        "dropped_by_dedup",
        "dropped_by_conflict",
        "dropped_by_authority",
        "chars",
        "tokens",
        "latency_ms",
        "limits",
        "provenance_distribution",
        "category_counts",
        "recognized_projects",
        "active_projects",
        "error",
        "conflicts",
    }
)


def _context_observability(result: Any) -> Dict[str, Any]:
    """Safe observability view of a context retrieval result, or ``{}``."""
    if result is None:
        return {}
    observer = getattr(result, "observability", None)
    if callable(observer):
        try:
            return dict(observer())
        except Exception:  # noqa: BLE001 - observability must not break a run
            return {"available": True, "type": type(result).__name__}
    if isinstance(result, dict):
        return {
            key: result[key]
            for key in _CONTEXT_OBSERVABILITY_KEYS
            if key in result
        }
    return {"available": True, "type": type(result).__name__}


def _retrieve_context(provider: Any, goal: str, *, project: str) -> Any:
    """Call the context provider through its narrowest supported entry point."""
    retrieve_for_request = getattr(provider, "retrieve_for_request", None)
    if callable(retrieve_for_request):
        return retrieve_for_request(goal, project=project)
    search = getattr(provider, "search", None)
    if callable(search):
        return search(goal, project=project, authoritative_only=True)
    if callable(provider):
        try:
            return provider(goal, project=project)
        except TypeError:
            return provider(goal)
    return None


def _context_planning_block(result: Any) -> str:
    """Render authoritative context evidence as a bounded reference block."""
    if result is None:
        return ""
    try:
        from openjarvis.context.retrieval import render_planning_context

        return render_planning_context(result)
    except Exception:  # noqa: BLE001 - degraded planning context is better than none
        render = getattr(result, "render_planning", None)
        if callable(render):
            try:
                return str(render())
            except Exception:  # noqa: BLE001
                return ""
        return ""


def _verification_digest(result: Any) -> Dict[str, Any]:
    steps = list(getattr(result, "steps", []) or [])
    verified = sum(int(getattr(step, "verified", 0) or 0) for step in steps)
    failed = sum(int(getattr(step, "failed", 0) or 0) for step in steps)
    unverified = sum(int(getattr(step, "unverified", 0) or 0) for step in steps)
    blocked = [
        int(getattr(getattr(step, "step", None), "index", -1))
        for step in steps
        if getattr(step, "blocked", False)
    ]
    failed_steps = [
        int(getattr(getattr(step, "step", None), "index", -1))
        for step in steps
        if not getattr(step, "ok", True) and not getattr(step, "blocked", False)
    ]
    return {
        "ok": bool(getattr(result, "ok", False)),
        "steps": len(steps),
        "verified_tools": verified,
        "failed_tools": failed,
        "unverified_tools": unverified,
        "blocked_steps": blocked,
        "failed_steps": failed_steps,
        "conflicts": list(getattr(result, "conflicts", []) or []),
        "needs_attention": list(getattr(result, "needs_attention", []) or []),
        "synthesis": dict(getattr(result, "synthesis", {}) or {}),
        "research": dict(getattr(result, "research", {}) or {}),
        "research_quality": dict(getattr(result, "research_quality", {}) or {}),
    }


def _memory_refusal_reason(
    *,
    ok: bool,
    failed: int,
    resolution: str,
    verified: int,
    steps: int,
) -> str:
    if not ok or failed:
        return (
            "the run was not fully verified, so a failure was not filed as "
            "a completed task"
        )
    if str(resolution or "") == PROJECT_AMBIGUOUS:
        return "the project scope was ambiguous, so the episode was not filed anywhere"
    if verified <= 0 and steps <= 1:
        return (
            "no verified evidence and no multi-step plan; a chat turn is "
            "not a completed task"
        )
    return (
        "memory policy refused the episode (for example, the goal carried "
        "no identifying words)"
    )


class IntelligencePipeline:
    """Compose understanding, retrieval, routing, planning and execution."""

    def __init__(
        self,
        *,
        engine: Any,
        model: str,
        engine_key: str = "",
        tools: Sequence[Any] = (),
        health: Optional[ModelHealthRegistry] = None,
        config: Any = None,
        router: Optional[ModelRouter] = None,
        context_provider: Any = None,
        explicit_tools: bool = False,
    ) -> None:
        self.engine = engine
        self.model = str(model or "")
        self.engine_key = str(engine_key or "")
        self.tools = list(tools)
        #: True when the caller explicitly chose the tool list. The direct-chat
        #: fast path bypasses the planner (and its tool prompt), so it must not
        #: silently ignore that explicit choice.
        self.explicit_tools = bool(explicit_tools)
        #: ``None`` disables health filtering (the pre-Phase-9 behaviour). The
        #: default is the process-wide registry so evidence accumulates.
        self.health = health if health is not None else get_default_registry()
        self.config = config
        self.router = router or ModelRouter()
        #: Optional personal-context provider (Mission 12).  ``None`` keeps the
        #: pipeline's timing keys and behavior exactly as before.
        self.context_provider = context_provider

    # -- stage 1-3: understand, retrieve, route ----------------------------

    def prepare(
        self,
        goal: str,
        *,
        history: Sequence[Any] = (),
        request_memory: Any = None,
        project: str = "",
        provider: Any = None,
        images: Sequence[ImageInput] = (),
        context_provider: Any = None,
    ) -> PreparedRequest:
        started = time.perf_counter()

        validated_images: Sequence[ImageInput] = ()
        supplied_images = list(images or ())
        seen_images = {
            image.data_base64
            for image in supplied_images
            if isinstance(image, ImageInput)
        }
        for message in history:
            for encoded in getattr(message, "images", None) or ():
                image = ImageInput.from_base64(encoded)
                if image.data_base64 not in seen_images:
                    supplied_images.append(image)
                    seen_images.add(image.data_base64)
        if supplied_images:
            validated_images = VisionRequest(
                prompt=goal, images=supplied_images
            ).images
            # Fail before planning or memory writes if Vision cannot be served
            # by a positively identified local loopback model.
            LocalEngineVisionProvider(
                self.engine, engine_key=self.engine_key
            ).select_model(preferred_model=self.model)

        understanding = understand(goal, history=history, project=project)
        understood = time.perf_counter()

        memory = request_memory
        source = "request_context" if memory is not None else "unavailable"
        note = ""
        if memory is None and provider is not None:
            try:
                memory = provider.retrieve(goal)
                source = "provider"
            except Exception as exc:  # noqa: BLE001 - context is best effort
                note = f"retrieval failed: {exc}"
                logger.warning("Request memory retrieval failed: %s", exc)
        elif memory is None:
            note = "no request memory or provider was supplied"
        resolved_project = (project or "").strip()
        if not resolved_project and memory is not None:
            resolved_project = str(getattr(memory, "project", "") or "")
        retrieved = time.perf_counter()

        # Structured personal context (Mission 12).  Local, deterministic
        # retrieval through an optional provider; when no provider is supplied
        # no timing key and no planning text are added.
        active_context_provider = (
            context_provider
            if context_provider is not None
            else self.context_provider
        )
        context_result: Any = None
        context_source = ""
        context_note = ""
        if active_context_provider is not None:
            try:
                context_result = _retrieve_context(
                    active_context_provider, goal, project=resolved_project
                )
                if context_result is None:
                    context_source = "unavailable"
                    context_note = "context provider returned no result"
                else:
                    context_source = "context_provider"
            except Exception as exc:  # noqa: BLE001 - context is best effort
                context_note = f"context retrieval failed: {exc}"
                context_source = "error"
                logger.warning("Context retrieval failed: %s", exc)
        context_retrieved = time.perf_counter()

        routing = self._route(understanding, needs_vision=bool(validated_images))
        routed = time.perf_counter()

        planning_parts: List[str] = []
        hint = str(getattr(memory, "planning_hint", "") or "").strip() if memory else ""
        if hint:
            planning_parts.append(hint)
        if context_result is not None:
            context_block = _context_planning_block(context_result)
            if context_block:
                planning_parts.append(context_block)
        reference_hint = understanding.planning_hint().strip()
        if reference_hint:
            planning_parts.append(reference_hint)

        permission_check = None
        if any(item.enforceable for item in understanding.constraints):
            permission_check = understanding.blocked_reason

        timings = {
            "understand_ms": _ms(started, understood),
            "memory_ms": _ms(understood, retrieved),
            "route_ms": _ms(context_retrieved, routed),
        }
        if active_context_provider is not None:
            timings = {
                "understand_ms": _ms(started, understood),
                "memory_ms": _ms(understood, retrieved),
                "context_ms": _ms(retrieved, context_retrieved),
                "route_ms": _ms(context_retrieved, routed),
            }
        return PreparedRequest(
            understanding=understanding,
            memory=memory,
            memory_source=source,
            memory_note=note,
            project=resolved_project,
            planning_context="\n".join(planning_parts),
            routing=routing,
            permission_check=permission_check,
            images=validated_images,
            timings=timings,
            context=context_result,
            context_source=context_source,
            context_note=context_note,
            context_provider_used=active_context_provider is not None,
        )

    def _route(
        self, understanding: Understanding, *, needs_vision: bool = False
    ) -> Dict[str, Any]:
        started = time.perf_counter()
        candidates: List[Any] = []
        error = ""
        try:
            candidates = available_models(self.engine, self.engine_key)
        except Exception as exc:  # noqa: BLE001 - probing must not break a run
            error = f"capability probe failed: {exc}"
            logger.warning("Capability probe failed: %s", exc)
        probed = time.perf_counter()

        filter_record: Dict[str, Any] = {}
        if self.health is not None:
            filtered = self.health.filter(candidates)
            candidates = filtered.candidates
            filter_record = filtered.to_dict()
        latencies = self.health.latencies() if self.health is not None else None

        requirements = understanding.requirements
        routing_candidates = candidates
        pinned_configured_vision_model = False
        if needs_vision:
            requirements = replace(
                requirements, needs_vision=True, allow_cloud=False
            )
            # A confirmed local vision model the caller already selected is a
            # deliberate choice, not an accident of capability ranking. Keep
            # it instead of silently swapping to a larger vision model; only
            # fall back to the wider vision-capable pool when it is not an
            # eligible candidate.
            preferred_vision = [
                model
                for model in candidates
                if str(getattr(model, "model_id", "")) == self.model
                and bool(getattr(model, "local", False))
                and getattr(model, "supports_vision", None) is True
            ]
            if preferred_vision:
                routing_candidates = preferred_vision
                pinned_configured_vision_model = True
        from openjarvis.learning.routing.selection import (
            fast_lane_enabled,
            filter_fast_lane_candidates,
        )

        fast_lane_on = fast_lane_enabled(self.config)
        routing_candidates = filter_fast_lane_candidates(
            routing_candidates,
            configured_model=self.model,
            enabled=fast_lane_on,
        )
        decision: RoutingDecision = self.router.route_from_ids(
            requirements,
            routing_candidates,
            fallback_model=self.model,
            latency_ms=latencies,
        )
        finished = time.perf_counter()

        configured_present = any(
            str(getattr(model, "model_id", "")) == self.model for model in candidates
        )
        configured_rejected = next(
            (
                reason
                for model_id, reason in decision.rejected
                if model_id == self.model
            ),
            "",
        )
        return {
            "requirements": _requirements_dict(requirements),
            "candidates": [_capability_summary(model) for model in candidates],
            "candidate_count": len(candidates),
            "probe_error": error,
            "health": filter_record,
            "health_snapshot": (
                self.health.snapshot() if self.health is not None else {"models": []}
            ),
            "decision": decision.to_dict(),
            "configured_model": self.model,
            "fast_lane_enabled": fast_lane_on,
            "configured_present": configured_present,
            "configured_rejected": configured_rejected,
            "pinned_configured_vision_model": pinned_configured_vision_model,
            # Routing is advisory at request level: the coordinator routes each
            # *step* with health-filtered candidates. Switching the user's model
            # silently here would be a bigger surprise than the mismatch it
            # fixes, so the decision is recorded and left visible.
            "applied": False,
            "probe_ms": _ms(started, probed),
            "route_ms": _ms(probed, finished),
        }

    # -- stages 4-8: execute, verify, remember, answer ---------------------

    def execute(
        self,
        prepared: PreparedRequest,
        *,
        coordinator: Any,
        history: Sequence[Any] = (),
    ) -> PipelineResult:
        run_started = time.perf_counter()
        run_kwargs: Dict[str, Any] = {"history": history}
        if prepared.planning_context:
            run_kwargs["planning_context"] = prepared.planning_context
        if prepared.project:
            run_kwargs["project"] = prepared.project
        if prepared.memory is not None:
            # The same bounded block the planner saw. The coordinator gives it
            # to a step only when that step's own retrieval found nothing, so
            # "we recalled the fact" and "the work could use it" are one path.
            run_kwargs["request_memory"] = prepared.memory
        if prepared.images:
            run_kwargs["images"] = prepared.images
        if _direct_chat_eligible(
            prepared, history, explicit_tools=self.explicit_tools
        ):
            # Advisory: the coordinator applies the fast path only when its
            # simple chat specialist is registered and durable state is off.
            run_kwargs["direct_chat"] = True
        result = coordinator.run(prepared.understanding.goal, **run_kwargs)
        executed = time.perf_counter()

        verification = _verification_digest(result)
        verified_at = time.perf_counter()
        memory_write, record = self._remember(prepared, result, verification)
        remembered = time.perf_counter()

        stages = dict(prepared.timings)
        stages.update(
            {
                "execute_ms": _ms(run_started, executed),
                "verify_ms": _ms(executed, verified_at),
                "remember_ms": _ms(verified_at, remembered),
            }
        )
        # prepare() and execute() are separate calls, so this is the only place
        # that sees the whole request. It is the sum of measured stages, not a
        # second stopwatch that could disagree with them.
        stages["total_ms"] = round(
            sum(prepared.timings.values()) + _ms(run_started, remembered), 3
        )

        evidence = self._evidence(
            prepared=prepared,
            result=result,
            verification=verification,
            memory_write=memory_write,
            stages=stages,
            history=history,
            clarification="",
        )
        return PipelineResult(
            answer=str(getattr(result, "answer", "") or ""),
            understanding=prepared.understanding,
            evidence=evidence,
            orchestration=result,
            memory_record=record,
        )

    def run(
        self,
        goal: str,
        *,
        coordinator: Any,
        prepared: Optional[PreparedRequest] = None,
        history: Sequence[Any] = (),
        request_memory: Any = None,
        project: str = "",
        provider: Any = None,
        images: Sequence[ImageInput] = (),
        context_provider: Any = None,
    ) -> PipelineResult:
        if prepared is None:
            prepared = self.prepare(
                goal,
                history=history,
                request_memory=request_memory,
                project=project,
                provider=provider,
                images=images,
                context_provider=context_provider,
            )
        if prepared.requires_clarification:
            question = prepared.understanding.clarification_question
            stages = dict(prepared.timings)
            stages["total_ms"] = round(sum(stages.values()), 3)
            evidence = self._evidence(
                prepared=prepared,
                result=None,
                verification={},
                memory_write={
                    "written": False,
                    "reason": "not executed; clarification first",
                },
                stages=stages,
                history=history,
                clarification=question,
            )
            return PipelineResult(
                answer=question,
                understanding=prepared.understanding,
                evidence=evidence,
                orchestration=None,
                clarification=question,
            )
        return self.execute(prepared, coordinator=coordinator, history=history)

    # -- memory ------------------------------------------------------------

    def _remember(
        self,
        prepared: PreparedRequest,
        result: Any,
        verification: Dict[str, Any],
    ) -> tuple[Dict[str, Any], Any]:
        memory = prepared.memory
        if memory is None:
            return (
                {
                    "written": False,
                    "reason": ("no request memory scope, so nothing can be attributed"),
                },
                None,
            )
        if self.config is None:
            return (
                {
                    "written": False,
                    "reason": "no configuration; memory backend unknown",
                },
                None,
            )
        intelligence = intelligence_from_config(self.config)
        if intelligence is None:
            return (
                {"written": False, "reason": "no memory backend is configured"},
                None,
            )
        resolution = str(getattr(memory.resolution, "status", "") or "")
        try:
            record = record_completed_task(
                intelligence,
                goal=prepared.understanding.goal,
                project=str(getattr(memory, "project", "") or ""),
                resolution=resolution,
                ok=verification.get("ok", False),
                verified=int(verification.get("verified_tools", 0) or 0),
                failed=int(verification.get("failed_tools", 0) or 0)
                + len(verification.get("failed_steps", []) or []),
                steps=int(verification.get("steps", 0) or 0),
            )
        except Exception as exc:  # noqa: BLE001 - recording is best effort
            logger.warning("Could not record the completed task: %s", exc)
            return ({"written": False, "reason": f"recording failed: {exc}"}, None)
        if record is None:
            return (
                {
                    "written": False,
                    "reason": _memory_refusal_reason(
                        ok=bool(verification.get("ok", False)),
                        failed=int(verification.get("failed_tools", 0) or 0)
                        + len(verification.get("failed_steps", []) or []),
                        resolution=resolution,
                        verified=int(verification.get("verified_tools", 0) or 0),
                        steps=int(verification.get("steps", 0) or 0),
                    ),
                },
                None,
            )
        return (
            {
                "written": True,
                "project": prepared.project,
                "record_type": type(record).__name__,
            },
            record,
        )

    # -- evidence ----------------------------------------------------------

    def _evidence(
        self,
        *,
        prepared: PreparedRequest,
        result: Any,
        verification: Dict[str, Any],
        memory_write: Dict[str, Any],
        stages: Dict[str, float],
        history: Sequence[Any],
        clarification: str,
    ) -> Dict[str, Any]:
        memory = prepared.memory
        memory_retrieval: Dict[str, Any] = {
            "source": prepared.memory_source,
            "note": prepared.memory_note,
            "available": memory is not None,
        }
        if memory is not None:
            try:
                memory_retrieval["counts"] = memory.to_dict()
            except Exception:  # noqa: BLE001 - evidence must not break the answer
                memory_retrieval["counts"] = {}
            memory_retrieval["retrieval_ms"] = round(
                float(getattr(memory, "latency_ms", 0.0) or 0.0), 3
            )

        plan = getattr(result, "plan", None) if result is not None else None
        evidence: Dict[str, Any] = {
            "contract": EVIDENCE_CONTRACT_ID,
            "request": {
                "goal": prepared.understanding.goal,
                "project": prepared.project,
                "history_messages": len(history),
                "image_count": len(prepared.images),
                "clarification": clarification,
            },
            "understanding": prepared.understanding.to_dict(),
            "routing": dict(prepared.routing),
            "memory": {"retrieval": memory_retrieval, "write": dict(memory_write)},
            **(
                {"context": prepared.context_observability}
                if prepared.context_provider_used or prepared.context is not None
                else {}
            ),
            "plan": (
                {
                    "source": str(getattr(plan, "source", "") or ""),
                    "steps": len(getattr(plan, "steps", []) or []),
                    "notes": list(getattr(plan, "notes", ()) or ()),
                }
                if plan is not None
                else {}
            ),
            "verification": dict(verification),
            "stages": dict(stages),
            "provenance": {
                "understanding": "heuristic",
                "routing": "capabilities+health",
                "plan": _plan_provenance(plan),
                "answer": "model" if result is not None else "not executed",
                "memory_write": (
                    "verified-episode" if memory_write.get("written") else "none"
                ),
            },
            "coordinator": dict(getattr(result, "timings", {}) or {}),
            "engine": {
                "key": self.engine_key,
                "id": str(getattr(self.engine, "engine_id", "") or ""),
                "model": self.model,
                # An engine that says it is scripted is labelled as such, so a
                # deterministic test run is never quoted as model reasoning.
                # Real engines do not set this, and the default is honest.
                "scripted": bool(getattr(self.engine, "scripted", False)),
            },
        }
        return evidence


def _plan_provenance(plan: Any) -> str:
    """The plan's own source, or an honest "not planned" when there is none."""
    if plan is None:
        return "not planned"
    return str(getattr(plan, "source", "") or "")


#: Conservative gate for the direct-chat fast path. Only a short, clearly
#: conversational request skips the planner; anything that talks about tools,
#: devices, files, or multi-step work keeps the normal planner path.
_DIRECT_CHAT_MAX_CHARS = 320
_DIRECT_CHAT_MAX_WORDS = 48
_DIRECT_CHAT_WORK_RE = re.compile(
    r"\b("
    r"then|afterwards?|first|finally|step by step|and also|separately|"
    r"both|each|every|list|plan|design|research|investigate|summari[sz]e|"
    r"translate|write|create|edit|delete|remove|rename|move|copy|install|"
    r"run|execute|search|browse|fetch|download|open|click|type|fill|scroll|"
    r"screenshot|capture|remember|memori[sz]e|forget|recall|remind|"
    r"screen|window|desktop|monitor|app|application|browser|file|folder|email|mail|inbox|calendar|gmail|"
    r"directory|path|url|website|page|code|function|script|program|error|"
    r"bug|fix|debug|test|verify|check|tekshir|weather|time|date|news|"
    r"turn (on|off)|switch|toggle|light|lights|lamp|thermostat|temperature|"
    r"lock|unlock|music|volume|chiroq|yoq|yoqib|o[‘’'`ʻ]?chir|yondir"
    r")\b",
    re.IGNORECASE,
)


def _direct_chat_eligible(
    prepared: PreparedRequest,
    history: Sequence[Any],
    *,
    explicit_tools: bool = False,
) -> bool:
    """Whether this request is a simple conversational turn.

    The reading is the pipeline's own heuristic understanding, and the gate is
    deliberately narrow: chat intent, no tool or vision requirement, no attached
    images, no work/device cues, and a short request. Ambiguity has already been
    handled before execution. Returning ``True`` never guarantees the fast path
    runs; the coordinator still requires a registered ``simple`` agent and no
    durable state store.

    A caller that explicitly selected tools (``jarvis ask --tools ...``) keeps
    the model planner: bypassing it would silently drop the tool list the user
    named, even when the wording reads like casual chat.
    """
    if explicit_tools:
        return False
    understanding = prepared.understanding
    requirements = understanding.requirements
    if understanding.intent != "chat":
        return False
    if requirements.needs_tools or requirements.needs_vision:
        return False
    if requirements.min_context:
        return False
    if prepared.images:
        return False
    for message in history:
        if getattr(message, "images", None):
            return False
    goal = (understanding.goal or "").strip()
    if not goal or len(goal) > _DIRECT_CHAT_MAX_CHARS:
        return False
    if len(goal.split()) > _DIRECT_CHAT_MAX_WORDS:
        return False
    return _DIRECT_CHAT_WORK_RE.search(goal) is None


def _requirements_dict(requirements: TaskRequirements) -> Dict[str, Any]:
    return {
        "needs_tools": requirements.needs_tools,
        "needs_vision": requirements.needs_vision,
        "min_context": requirements.min_context,
        "min_parameters_b": requirements.min_parameters_b,
        "allow_cloud": requirements.allow_cloud,
        "prefer": requirements.prefer,
    }


def _capability_summary(model: Any) -> Dict[str, Any]:
    return {
        "model": str(getattr(model, "model_id", "") or ""),
        "engine": str(getattr(model, "engine_key", "") or ""),
        "local": bool(getattr(model, "local", True)),
        "context": getattr(model, "context_length", None),
        "parameters_b": getattr(model, "parameter_count_b", None),
        "tools": getattr(model, "supports_tools", None),
        "vision": getattr(model, "supports_vision", None),
        "source": str(getattr(model, "source", "") or ""),
    }


__all__ = [
    "EVIDENCE_CONTRACT_ID",
    "IntelligencePipeline",
    "PipelineResult",
    "PreparedRequest",
]
