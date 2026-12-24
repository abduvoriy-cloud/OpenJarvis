"""JarvisAgent -- the unified orchestrator behind JARVIS's single interface.

This agent does not answer alone.  It plans the request, hands each step to a
registered specialist agent, routes each step to the model that actually fits
it, keeps a shared conversation so later steps see earlier work, and reports the
result together with the verification evidence JARVIS actually holds.

If planning or dispatch fails, it degrades to a single direct answer rather than
failing the user's request -- and the metadata records that it degraded.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional, Sequence

from openjarvis.agents._stubs import AgentContext, AgentResult, ToolUsingAgent
from openjarvis.core.registry import AgentRegistry

logger = logging.getLogger(__name__)


@AgentRegistry.register("jarvis")
class JarvisAgent(ToolUsingAgent):
    """Plan -> dispatch to specialists -> verify -> answer."""

    agent_id = "jarvis"
    accepts_tools = True
    supports_token_streaming = True
    _default_temperature = 0.3
    _default_max_tokens = 1024
    _default_max_turns = 4

    def __init__(
        self,
        engine: Any,
        model: str,
        *,
        max_steps: int = 4,
        config: Any = None,
        memory_backend: Any = None,
        prompt_builder: Any = None,
        explicit_model: bool = False,
        explicit_tools: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(engine, model, prompt_builder=prompt_builder, **kwargs)
        self._max_steps = max(1, int(max_steps))
        self._config = config
        self._memory_backend = memory_backend
        # A model the caller named explicitly is never replaced by request-level
        # routing. The coordinator still enforces step capability requirements.
        self._explicit_model = bool(explicit_model)
        # The caller named the tools for this turn (e.g. ``--tools``). The
        # direct-chat fast path skips the planner and its tool list, so it must
        # not drop a choice the user made explicitly.
        self._explicit_tools = bool(explicit_tools)
        #: The model this agent actually selected for the latest run.
        self.effective_model = model

    def _engine_key(self) -> str:
        # Runtime requests normally carry InstrumentedEngine(GuardrailsEngine(...))
        # rather than the raw adapter. Routing needs the underlying provider id,
        # while every inference call must keep using the outer wrapper.
        from openjarvis.orchestration.capabilities import unwrap_engine

        base_engine = unwrap_engine(self._engine)
        key = getattr(base_engine, "engine_id", "") or ""
        if not key:
            key = type(base_engine).__name__.replace("Engine", "").lower()
        return str(key)

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        images: Sequence[Any] = (),
        on_token: Optional[Callable[[str], None]] = None,
        **kwargs: Any,
    ) -> AgentResult:
        self._emit_turn_start(input)
        raw_turn_images = tuple(images or ())
        if not raw_turn_images and context is not None:
            raw_turn_images = tuple(getattr(context, "images", None) or ())
        turn_images: tuple[Any, ...] = raw_turn_images
        if raw_turn_images:
            from openjarvis.vision.inputs import ImageInput

            turn_images = tuple(
                item
                if isinstance(item, ImageInput)
                else ImageInput.from_base64(item)
                for item in raw_turn_images
            )
        from openjarvis.orchestration.coordinator import (
            OrchestrationCoordinator,
            pin_configured_model_default,
        )
        from openjarvis.orchestration.memory_context import StepMemoryProvider

        # Persistent memory for *this request*. It travels on the context so one
        # shared server agent cannot leak one request's project scope into
        # another's, and so the coordinator records an episode under the scope
        # the request actually used.
        request_memory = (
            getattr(context, "request_memory", None) if context is not None else None
        )
        project = getattr(request_memory, "project", "") or ""
        if not project and context is not None:
            project = str(getattr(context, "metadata", {}).get("project", "") or "")
        memory_context_enabled = (
            getattr(context, "memory_context_enabled", None)
            if context is not None
            else None
        )
        if memory_context_enabled is False:
            request_memory = None

        # One shared memory for every step, queried with each step's own goal and
        # filtered to the request's project. The fallback keeps the old behaviour
        # (reuse whatever this turn already retrieved) when the agent was built
        # without a config/backend - better a single retrieval than none.
        memory_provider: Any = None
        if memory_context_enabled is False:

            def memory_provider(_goal: str) -> list:
                return []
        else:
            try:
                if self._config is not None or self._memory_backend is not None:
                    memory_provider = StepMemoryProvider.from_config(
                        self._config, self._memory_backend, project=project
                    )
            except Exception as exc:  # noqa: BLE001 - memory must not break a turn
                logger.warning("Could not build step memory provider: %s", exc)
                memory_provider = None

        if memory_context_enabled is not False and memory_provider is None:
            if context is not None and context.memory_results:
                memory_results = list(context.memory_results)

                def memory_provider(
                    _goal: str, _results: list = memory_results
                ) -> list:
                    return list(_results)

        # Carry the turn's conversation into shared step memory. Without this a
        # follow-up served over HTTP was planned against one sentence with no
        # knowledge of what the previous answer said.
        history = list(context.conversation.messages) if context is not None else []
        if memory_context_enabled is False:
            # A caller may attach a previously retrieved system memory message
            # directly to the request conversation. The opt-out must cover that
            # path as well as providers and request_memory.
            history = [
                message
                for message in history
                if not getattr(message, "metadata", {}).get("memory_context")
            ]
        # Structured personal context (Mission 12): built only when the memory
        # service is enabled and the agent's context switch is on.  With the
        # defaults (memory disabled) the pipeline is byte-for-byte the old path.
        context_provider: Any = None
        if memory_context_enabled is not False and self._config is not None:
            memory_cfg = getattr(self._config, "memory", None)
            agent_cfg = getattr(self._config, "agent", None)
            memory_enabled = bool(getattr(memory_cfg, "enabled", False))
            context_enabled = bool(getattr(agent_cfg, "context_from_memory", False))
            if memory_enabled and context_enabled:
                try:
                    from openjarvis.context import ContextEngine

                    context_provider = ContextEngine.from_config(config=self._config)
                except Exception as exc:  # noqa: BLE001 - context must not break a turn
                    logger.warning("Could not build context provider: %s", exc)
                    context_provider = None

        from openjarvis.intelligence.pipeline import IntelligencePipeline

        # One pipeline for the request: it reads the goal, uses the memory the
        # request already retrieved, probes real model evidence, and records a
        # per-stage audit trail. It does not replace the coordinator; it wraps it.
        pipeline = IntelligencePipeline(
            engine=self._engine,
            model=self._model,
            engine_key=self._engine_key(),
            tools=self._tools,
            config=self._config,
            context_provider=context_provider,
            explicit_tools=self._explicit_tools,
        )
        selected_model = self._model
        prepared = None
        try:
            prepared = pipeline.prepare(
                input,
                history=history,
                request_memory=request_memory,
                project=project,
                images=turn_images,
            )
            # Request-level routing chooses the model the coordinator should
            # keep resident for planning, synthesis, and steps it can serve.
            # The coordinator may still override this only when a step has a
            # capability requirement the selected model cannot satisfy.
            route = prepared.routing.get("decision", {})
            routed_model = str(route.get("model", "") or "")
            available_model_ids = {
                str(candidate.get("model", ""))
                for candidate in prepared.routing.get("candidates", [])
                if isinstance(candidate, dict)
            }
            from openjarvis.learning.routing.selection import fast_lane_enabled
            from openjarvis.orchestration.capabilities import is_local_engine

            route_can_apply = (
                not self._explicit_model
                and route.get("engine") == self._engine_key()
                and is_local_engine(self._engine_key())
                and routed_model in available_model_ids
            )
            selected_model = routed_model if route_can_apply else self._model
            prepared.routing["applied"] = (
                route_can_apply and selected_model == routed_model and bool(routed_model)
            )
            self.effective_model = selected_model
            durable_state_store = None
            from openjarvis.orchestration.durable import (
                durable_orchestration_enabled,
            )

            if durable_orchestration_enabled():
                from openjarvis.workflow.state import WorkflowRunStore

                durable_state_store = WorkflowRunStore()
            coordinator = OrchestrationCoordinator(
                engine=self._engine,
                model=selected_model,
                engine_key=self._engine_key(),
                bus=self._bus,
                tools=self._tools,
                capability_policy=self._capability_policy,
                rate_limiter=self._rate_limiter,
                max_turns=min(self._max_turns, 4),
                max_steps=self._max_steps,
                self_agent_key=self.agent_id,
                model_health=pipeline.health,
                memory_provider=memory_provider,
                # A stated constraint ("read-only", "don't delete anything") is
                # enforced before dispatch, not merely recorded. ``None`` when
                # the request stated none, preserving the old behaviour exactly.
                permission_check=prepared.permission_check,
                prompt_builder=getattr(self, "_prompt_builder", None),
                # The approval channel the caller gave *this* agent. Planned steps
                # build their own agent, and a step that runs a consequential tool
                # (a browser click, a file write) can only ask the user through
                # the callback that arrives here. Dropping it made every such step fail
                # with "no confirmation callback is available" no matter what the
                # user was prepared to approve.
                interactive=getattr(self, "_interactive", False),
                confirm_callback=getattr(self, "_confirm_callback", None),
                enforce_confirmation=getattr(self, "_enforce_confirmation", None),
                # Stay on the configured model when it can do the step: measured
                # here, pinning cut a request from 111 s to 26 s. The trade is
                # speed against capability, so it is a switch rather than a law:
                # JARVIS_ROUTING_PIN_CONFIGURED_MODEL=0 prefers the bigger model
                # and pays the reload for it.
                pin_configured_model=pin_configured_model_default(),
                fast_lane_enabled=(
                    fast_lane_enabled(self._config) and not self._explicit_model
                ),
                state_store=durable_state_store,
            )
            if on_token is not None:
                coordinator._token_callback = on_token
            outcome = pipeline.run(
                input,
                coordinator=coordinator,
                prepared=prepared,
                history=history,
                request_memory=request_memory,
                project=project,
                images=turn_images,
            )
        except Exception as exc:  # noqa: BLE001 - never break the chat request
            logger.exception("Orchestration failed; answering directly")
            image_attached = bool(turn_images) or any(
                getattr(message, "images", None)
                for message in (context.conversation.messages if context else ())
            )
            if image_attached:
                # A text-only degraded answer cannot be presented as image
                # understanding. In particular, do not bypass the coordinator's
                # local-only capability checks after they reject a visual request.
                self._emit_turn_end(
                    content_length=0,
                    orchestration_error=str(exc),
                    vision_inference_succeeded=False,
                )
                return AgentResult(
                    content=(
                        "I could not inspect the attached image because local "
                        "vision execution failed."
                    ),
                    turns=0,
                    metadata={
                        "vision": {
                            "required": True,
                            "inference_succeeded": False,
                            "error": str(exc),
                            "model_identity_source": "unreported",
                        },
                        "orchestration": {
                            "degraded": True,
                            "error": str(exc),
                        },
                    },
                )
            messages = self._build_messages(input, context)
            response = self._generate(messages, model=selected_model)
            content = response.get("content", "")
            actual_model = response.get("model")
            actual_model = actual_model.strip() if isinstance(actual_model, str) else ""
            self._emit_turn_end(
                content_length=len(content), orchestration_error=str(exc)
            )
            return AgentResult(
                content=content,
                turns=1,
                metadata={
                    "orchestration": {
                        "degraded": True,
                        "error": str(exc),
                        "model": actual_model,
                        "requested_model": selected_model,
                        "model_identity_source": (
                            "provider" if actual_model else "unreported"
                        ),
                        "routing": (
                            dict(prepared.routing) if prepared is not None else {}
                        ),
                    },
                    "memory": (
                        request_memory.to_dict() if request_memory is not None else {}
                    ),
                },
            )

        if outcome.clarification:
            # A material ambiguity: one question, no plan, no side effects.
            self._emit_turn_end(content_length=len(outcome.answer), clarification=True)
            return AgentResult(
                content=outcome.answer,
                turns=0,
                metadata={"intelligence": outcome.evidence},
            )

        result = outcome.orchestration
        metadata = {
            "orchestration": {
                "task_id": result.task_id,
                "run_id": result.run_id,
                "project": result.project,
                "plan": result.plan.to_dict(),
                "steps": [step.to_dict() for step in result.steps],
                "needs_attention": list(result.needs_attention),
                "verified": result.ok,
                "parallel_groups": [list(g) for g in result.parallel_groups],
                "conflicts": list(result.conflicts),
                "unavailable_agents": dict(result.unavailable_agents),
                "synthesis": dict(result.synthesis),
                "research": dict(result.research),
                "research_quality": dict(result.research_quality),
                "verification_claims": dict(result.verification_claims),
                "model_health": dict(result.model_health),
                "timings": dict(result.timings),
                "response_model": result.response_model,
                "response_model_source": result.response_model_source,
                "effective_model": selected_model,
            },
            # Understanding, routing evidence, stage timings, verification digest
            # and the memory decision, in one record.
            "intelligence": outcome.evidence,
        }
        if request_memory is not None:
            # Counts, project and latency only - never memory content.
            metadata["memory"] = request_memory.to_dict()
        if prepared is not None and prepared.context_provider_used:
            # Counts, provenance, latency and reasons only - never context text.
            metadata["context"] = prepared.context_observability
        if outcome.memory_record is not None:
            metadata["memory_episode"] = {"recorded": True}
        for key, value in result.usage.items():
            metadata[key] = value
        self._emit_turn_end(
            content_length=len(result.answer),
            steps=len(result.steps),
            needs_attention=len(result.needs_attention),
        )
        return AgentResult(
            content=result.answer,
            turns=len(result.steps),
            tool_results=[
                tool_result
                for step in result.steps
                for tool_result in step.tool_results
            ],
            metadata=metadata,
        )


__all__ = ["JarvisAgent"]
