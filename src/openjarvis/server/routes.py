"""Route handlers for the OpenAI-compatible API server."""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
import weakref
from collections.abc import Iterator
from dataclasses import replace
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from openjarvis.core.paths import get_config_dir
from openjarvis.core.types import (
    Message,
    Role,
    ToolCall,
    ToolResult,
    VerificationStatus,
)
from openjarvis.orchestration.summary import (
    memory_provenance,
    summarise_orchestration,
)
from openjarvis.server.error_utils import (
    GENERIC_AGENT_STREAM_ERROR,
    GENERIC_STREAM_ERROR,
    internal_error_detail,
)
from openjarvis.server.model_capabilities import is_embed_only_model
from openjarvis.server.models import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    Choice,
    ChoiceMessage,
    ComplexityInfo,
    DeltaMessage,
    ExecutedToolResult,
    ModelListResponse,
    ModelObject,
    SkillStepOutcomeInfo,
    StreamChoice,
    ToolVerificationInfo,
    UsageInfo,
)
from openjarvis.server.resource_admission import (
    AdmissionGatedStreamingResponse,
    admit_streaming_response,
    is_resource_admission_error,
    resolve_resource_manager,
    resource_admission_detail,
    run_with_admission,
)
from openjarvis.skills.executor import _safe_skill_step_outcome
from openjarvis.tools._stubs import ToolExecutor

router = APIRouter()


def _to_messages(chat_messages) -> list[Message]:
    """Convert Pydantic ChatMessage objects to core Message objects."""
    messages = []
    for m in chat_messages:
        role = Role(m.role) if m.role in {r.value for r in Role} else Role.USER
        messages.append(
            Message(
                role=role,
                content=m.content or "",
                name=m.name,
                tool_calls=[
                    ToolCall(
                        id=tool_call.get("id", ""),
                        name=tool_call.get("function", {}).get("name", ""),
                        arguments=tool_call.get("function", {}).get("arguments", "{}"),
                    )
                    for tool_call in (m.tool_calls or [])
                ]
                or None,
                tool_call_id=m.tool_call_id,
            )
        )
    return messages


def _memory_provenance(raw: Any) -> Dict[str, Any]:
    """Reduce a step's memory provenance to counts. Never memory content.

    Kept as a module-level name because the response model and its tests import
    it here; the single implementation lives in ``orchestration.summary`` so the
    CLI, server and UI cannot disagree about what was recalled.
    """
    return memory_provenance(raw)


def _orchestration_metadata(metadata: Any) -> Optional[Dict[str, Any]]:
    """Return the orchestration block from an agent result, if it has one.

    Thin alias for :func:`openjarvis.orchestration.summary.summarise_orchestration`.
    """
    return summarise_orchestration(metadata)


def _serialize_tool_results(results: list[ToolResult]) -> list[ExecutedToolResult]:
    """Expose execution and allowlisted verification outcomes, not tool data."""
    serialized = []
    for result in results:
        # A malformed entry must degrade to ``not_verified`` for the same
        # reason a forged one does: a display surface never fails open.
        if not isinstance(result, ToolResult):
            serialized.append(
                ExecutedToolResult(
                    tool_name="unknown",
                    success=False,
                    verification=ToolVerificationInfo(
                        status=VerificationStatus.NOT_VERIFIED.value,
                        evidence={},
                    ),
                    skill_outcomes=[],
                )
            )
            continue
        verification = ToolExecutor._verification_event_payload(result)
        serialized.append(
            ExecutedToolResult(
                # A model can emit its whole reasoning trace as the action name.
                # It is a display field, so keep it to a length a tool name could
                # actually have instead of shipping a paragraph to the UI.
                tool_name=str(result.tool_name or "")[:80],
                success=result.success,
                verification=ToolVerificationInfo(
                    status=verification["status"],
                    evidence=verification["evidence"],
                ),
                skill_outcomes=_serialize_skill_outcomes(result.skill_outcomes),
            )
        )
    return serialized


def _serialize_skill_outcomes(outcomes: Any) -> list[SkillStepOutcomeInfo]:
    """Sanitize nested skill outcomes before exposing their safe summaries."""
    if not isinstance(outcomes, list):
        outcomes = [outcomes]
    return [
        _serialize_skill_outcome(_safe_skill_step_outcome(outcome, 0))
        for outcome in outcomes
    ]


def _serialize_skill_outcome(outcome: Any) -> SkillStepOutcomeInfo:
    """Convert a sanitized skill outcome without exposing verifier identity."""
    return SkillStepOutcomeInfo(
        tool_name=outcome.tool_name,
        success=outcome.success,
        verification_status=(
            outcome.verification_status.value
            if isinstance(outcome.verification_status, VerificationStatus)
            else VerificationStatus.NOT_VERIFIED.value
        ),
        evidence=outcome.evidence,
        children=[_serialize_skill_outcome(child) for child in outcome.children],
    )


def _ensure_identity_prompt(messages: list[Message], app_config) -> list[Message]:
    """Return one leading system message, adding identity when needed.

    The desktop UI's chat backend posts only user/assistant turns to
    ``/v1/chat/completions`` (see ``frontend/.../Chat/InputArea.tsx``), so
    nothing grounds the model's identity. Without a system prompt the model
    answers from its training identity (e.g. "I'm Claude", "I am Qwen"),
    which is what #540 reported. The CLI paths inject this via
    ``SystemPromptBuilder`` / ``BaseAgent``; the engine-direct server paths
    did not. This mirrors the agent fallback in ``agents/_stubs.py``.

    If any caller-supplied message already carries a system role, the caller
    has supplied their own grounding and we do not add the server identity.
    All system messages are still folded into one leading entry because some
    chat templates reject multiple or mid-history system roles. Internally
    tagged memory context does not count as caller grounding.

    Resolution of the identity text: the config comes from ``app.state`` when
    wired, otherwise ``load_config()``; the prompt itself is assembled by
    ``SystemPromptBuilder`` from ``agent.default_system_prompt`` plus the
    persona files (SOUL.md/MEMORY.md/USER.md), matching
    ``_build_managed_system_prompt`` in ``agent_manager_routes.py``. Config
    resolution is wrapped so a broken/missing config degrades to "no
    injection" rather than crashing the endpoint, but the failure is logged
    (per REVIEW.md — never silently swallow).
    """

    def _is_caller_system_prompt(m: Message) -> bool:
        return m.role == Role.SYSTEM and not m.metadata.get("memory_context")

    system_messages = [message for message in messages if message.role == Role.SYSTEM]
    caller_supplied_system = any(
        _is_caller_system_prompt(message) for message in system_messages
    )
    identity_already_applied = any(
        message.metadata.get("openjarvis_identity_prompt")
        for message in system_messages
    )

    prompt = ""
    if not caller_supplied_system and not identity_already_applied:
        try:
            cfg = app_config
            if cfg is None:
                from openjarvis.core.config import load_config

                cfg = load_config()

            from openjarvis.prompt.builder import SystemPromptBuilder

            builder = SystemPromptBuilder(
                agent_template=cfg.agent.default_system_prompt or "",
                memory_files_config=getattr(cfg, "memory_files", None),
                system_prompt_config=getattr(cfg, "system_prompt", None),
            )
            prompt = builder.build()
        except Exception:
            logging.getLogger("openjarvis.server").debug(
                "Identity system prompt resolution failed; "
                "serving request without identity grounding",
                exc_info=True,
            )

    system_parts = []
    if prompt:
        system_parts.append(prompt)
    system_parts.extend(message.text for message in system_messages if message.text)
    non_system_messages = [
        message for message in messages if message.role != Role.SYSTEM
    ]

    if not system_parts:
        return non_system_messages

    if system_messages:
        first_system = system_messages[0]
        metadata = dict(first_system.metadata)
        if prompt:
            # Preserve the first system message's metadata while tagging the
            # server-built identity so BaseAgent does not build it a second
            # time if this normalized conversation later reaches agent code.
            metadata["openjarvis_identity_prompt"] = True
        combined_system = replace(
            first_system,
            content="\n\n".join(system_parts),
            metadata=metadata,
        )
    else:
        combined_system = Message(
            role=Role.SYSTEM,
            content=prompt,
            metadata={"openjarvis_identity_prompt": True},
        )

    return [combined_system, *non_system_messages]


_CHAT_RESOURCE_TIMEOUT_S = 5.0


def _chat_resource_manager(request: Request):
    """Resolve the chat route's optional resource manager."""
    return resolve_resource_manager(request.app.state)


# Private aliases kept for the existing P35 tests and call sites.
_is_resource_admission_error = is_resource_admission_error
_resource_admission_detail = resource_admission_detail
_run_with_resource_admission = run_with_admission
_AdmissionGatedStreamingResponse = AdmissionGatedStreamingResponse


async def _admit_streaming_response(response, manager, timeout_s):
    """Hold one admission slot for the lifetime of an SSE response."""
    return await admit_streaming_response(
        response,
        manager,
        timeout_s,
        context="Chat resource admission failed",
    )


@router.post("/v1/chat/completions")
async def chat_completions(request_body: ChatCompletionRequest, request: Request):
    """Handle chat completion requests (streaming and non-streaming)."""
    engine = request.app.state.engine
    agent = getattr(request.app.state, "agent", None)
    # Match the WebSocket fallback: an omitted/blank model uses the server's
    # active model instead of being rejected as an OpenAI-incompatible field.
    model = (request_body.model or "").strip() or getattr(
        request.app.state, "model", ""
    )
    if not model:
        raise HTTPException(
            status_code=400,
            detail="No model specified and no default model is configured.",
        )
    use_server_agent = (
        agent is not None
        and not request_body.tools
        and (not request_body.stream or bool(getattr(agent, "_tools", None)))
    )

    # Retrieve one project-scoped memory slice for this request. The same view is
    # carried into the agent so planning, its steps and any recorded episode use
    # the project the request named (or the single unambiguous one). Retrieval
    # is local and best effort: a broken store costs context, never the request.
    config = getattr(request.app.state, "config", None)
    memory_backend = getattr(request.app.state, "memory_backend", None)
    request_memory = None
    if (
        config is not None
        and not request_body.no_context
        and config.agent.context_from_memory
        and request_body.messages
    ):
        from openjarvis.memory.request_context import (
            RequestMemoryProvider,
            RequestProjectError,
        )

        query_text = ""
        for m in reversed(request_body.messages):
            if m.role == "user" and m.content:
                query_text = m.content
                break

        if query_text:
            try:
                memory_service = getattr(request.app.state, "memory_service", None)
                provider = RequestMemoryProvider.from_config(
                    config,
                    memory_backend,
                    explicit_project=getattr(request_body, "project", "") or "",
                    user_id=getattr(request_body, "user_id", "") or "",
                    facts=(
                        memory_service.list_facts()
                        if memory_service is not None
                        else None
                    ),
                )
                request_memory = provider.retrieve(query_text)
            except RequestProjectError as exc:
                logging.getLogger("openjarvis.server").warning(
                    "Rejected request project scope: %s", exc
                )
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Invalid project slug. A project slug must be 1-64 "
                        "characters of a-z, 0-9, '.', '_' or '-', and start "
                        "alphanumeric."
                    ),
                ) from exc
            except Exception:
                logging.getLogger("openjarvis.server").debug(
                    "Memory retrieval failed", exc_info=True
                )
                request_memory = None

            if request_memory is not None:
                notice = request_memory.resolution.notice()
                if notice:
                    logging.getLogger("openjarvis.server").warning("%s", notice)
                if request_memory.message is not None:
                    try:
                        messages = _to_messages(request_body.messages)
                        # Labelled reference data, never instructions; the
                        # message carries its own ``memory_context`` tag.
                        messages.insert(0, request_memory.message)
                        # Direct engine paths need the server identity folded
                        # into memory here so adapters receive one leading system
                        # message. Agent paths build that same identity in
                        # BaseAgent; injecting it at both layers duplicates the
                        # prompt around memory.
                        if not use_server_agent:
                            messages = _ensure_identity_prompt(messages, config)
                        # Rebuild after identity/context merging so downstream
                        # engine adapters always receive exactly one system
                        # message.
                        from openjarvis.server.models import ChatMessage

                        request_body.messages = [
                            ChatMessage(
                                role=msg.role.value,
                                content=msg.content,
                                name=msg.name,
                                tool_calls=[
                                    {
                                        "id": tool_call.id,
                                        "type": "function",
                                        "function": {
                                            "name": tool_call.name,
                                            "arguments": tool_call.arguments,
                                        },
                                    }
                                    for tool_call in (msg.tool_calls or [])
                                ]
                                or None,
                                tool_call_id=getattr(msg, "tool_call_id", None),
                            )
                            for msg in messages
                        ]
                    except Exception:
                        logging.getLogger("openjarvis.server").debug(
                            "Memory context injection failed",
                            exc_info=True,
                        )

    # Run complexity analysis on the last user message
    complexity_info = None
    query_text_for_complexity = ""
    for m in reversed(request_body.messages):
        if m.role == "user" and m.content:
            query_text_for_complexity = m.content
            break
    if query_text_for_complexity:
        try:
            from openjarvis.learning.routing.complexity import (
                adjust_tokens_for_model,
                score_complexity,
            )

            cr = score_complexity(query_text_for_complexity)
            suggested = adjust_tokens_for_model(
                cr.suggested_max_tokens,
                model,
            )
            complexity_info = ComplexityInfo(
                score=cr.score,
                tier=cr.tier,
                suggested_max_tokens=suggested,
            )
            # Bump max_tokens when complexity suggests more than what
            # the client requested — never reduce below the request value.
            if suggested > request_body.max_tokens:
                request_body.max_tokens = suggested
        except Exception:
            logging.getLogger("openjarvis.server").debug(
                "Complexity analysis failed",
                exc_info=True,
            )

    resource_manager = _chat_resource_manager(request)
    if request_body.stream:
        # When the client passes `tools`, stream the model's raw
        # OpenAI-compat function-calling decision directly from the engine
        # (bypassing the agent) — the streaming mirror of the non-streaming
        # #454 fix. Routing client-supplied tools through a server-side agent
        # would execute the agent's different tool set and drop the raw tool
        # call the caller expects (#414).
        #
        # Without client-supplied tools, keep streaming requests on the
        # configured server agent so its server-side tool loop is available
        # to the desktop UI and other stream:true clients (#735). Fall back to
        # direct token streaming when no tool-bearing agent is configured.
        if request_body.tools:
            streaming_response = await _handle_stream_tools(
                engine,
                model,
                request_body,
                complexity_info,
                app_config=config,
                bus=getattr(request.app.state, "bus", None),
                memory_service=getattr(request.app.state, "memory_service", None),
            )
        elif use_server_agent:
            streaming_response = await _handle_agent_stream(
                agent,
                model,
                request_body,
                complexity_info,
                trace_store=getattr(request.app.state, "trace_store", None),
                bus=getattr(request.app.state, "bus", None),
                memory_service=getattr(request.app.state, "memory_service", None),
                request_memory=request_memory,
            )
        else:
            streaming_response = await _handle_stream(
                engine,
                model,
                request_body,
                complexity_info,
                trace_store=getattr(request.app.state, "trace_store", None),
                app_config=config,
                bus=getattr(request.app.state, "bus", None),
                memory_service=getattr(request.app.state, "memory_service", None),
            )
        return await _admit_streaming_response(
            streaming_response, resource_manager, _CHAT_RESOURCE_TIMEOUT_S
        )

    # Non-streaming: use agent if available, otherwise direct engine call.
    #
    # EXCEPTION: when the client explicitly passed `tools`, they're asking
    # for raw OpenAI-compat function-calling — return the model's
    # tool_call decision verbatim. Routing through `_handle_agent` would
    # call `agent.run(input_text)`, which IGNORES `request_body.tools`,
    # runs the agent's own internal tool loop with its own (different)
    # tool spec, and returns only `result.content` — so the model's
    # tool_calls vanish and the user sees a generic acknowledgement
    # (e.g. "Understood. If you have another request...") that the
    # agent's re-prompted LLM produced. See #414.
    #
    # If a future caller needs agent orchestration WITH client-supplied
    # tools (e.g. injecting MCP tools through this endpoint and wanting
    # the agent to execute them), add an explicit opt-in header rather
    # than removing this guard — silent re-routing is what produced #414.
    # ``_handle_agent`` (sync ``agent.run()``) and ``_handle_direct`` (sync
    # ``engine.generate()``) both make blocking upstream calls; run them in a
    # worker thread so a slow/wedged non-streaming request can't stall the
    # event loop and every other concurrent request with it.
    try:
        if use_server_agent:
            response = await asyncio.to_thread(
                _run_with_resource_admission,
                resource_manager,
                _CHAT_RESOURCE_TIMEOUT_S,
                _handle_agent,
                agent,
                model,
                request_body,
                complexity_info,
                trace_store=getattr(request.app.state, "trace_store", None),
                bus=getattr(request.app.state, "bus", None),
                request_memory=request_memory,
            )
        else:
            bus = getattr(request.app.state, "bus", None)
            response = await asyncio.to_thread(
                _run_with_resource_admission,
                resource_manager,
                _CHAT_RESOURCE_TIMEOUT_S,
                _handle_direct,
                engine,
                model,
                request_body,
                bus=bus,
                complexity_info=complexity_info,
                app_config=config,
            )
    except HTTPException:
        raise
    except Exception as exc:
        if _is_resource_admission_error(exc):
            raise HTTPException(
                status_code=503, detail=_resource_admission_detail(exc)
            ) from exc
        # Upstream engines and agents can fail in backend-specific ways. Keep
        # the server alive, log the real error, and return a structured,
        # credential-free JSON error instead of an unhandled plain-text 500.
        detail = internal_error_detail(
            500, exc, context="Chat completion failed"
        )
        raise HTTPException(status_code=500, detail=detail) from exc

    # Hand the completed exchange to the background memory service.
    _remember_exchange(
        getattr(request.app.state, "memory_service", None),
        query_text_for_complexity,
        response,
        bus=getattr(request.app.state, "bus", None),
        source="server.chat",
        user_id=getattr(request_body, "user_id", "") or "",
        project=getattr(request_body, "project", "") or "",
    )
    return response


def _response_content(response) -> str:
    """Extract assistant text from an OpenAI-compatible response object."""
    content = ""
    choices = getattr(response, "choices", None)
    if choices:
        content = getattr(choices[0].message, "content", "") or ""
    return content


def _record_completed_exchange(
    memory_service,
    user_text: str,
    assistant_text: str,
    *,
    bus=None,
    source: str = "server.chat",
    user_id: str = "",
    project: str = "",
) -> None:
    """Publish or submit a completed exchange without blocking a reply."""
    if not user_text:
        return
    scope_kwargs = {}
    if (user_id or "").strip():
        scope_kwargs["user_id"] = user_id.strip()
    if (project or "").strip():
        scope_kwargs["project"] = project.strip()
    try:
        if bus is not None:
            from openjarvis.memory import publish_completed_exchange

            publish_completed_exchange(
                bus,
                user_text,
                assistant_text,
                source=source,
                **scope_kwargs,
            )
        elif memory_service is not None:
            memory_service.submit(user_text, assistant_text, **scope_kwargs)
    except Exception:  # noqa: BLE001 — memory is best-effort, never fail a reply
        logging.getLogger("openjarvis.server").debug(
            "Memory submit failed",
            exc_info=True,
        )


def _remember_exchange(
    memory_service,
    user_text: str,
    response,
    *,
    bus=None,
    source: str = "server.chat",
    user_id: str = "",
    project: str = "",
) -> None:
    """Record a completed non-streaming exchange."""
    _record_completed_exchange(
        memory_service,
        user_text,
        _response_content(response),
        bus=bus,
        source=source,
        user_id=user_id,
        project=project,
    )


def _ollama_model_host(engine: Any, *, model_name: str | None = None) -> str | None:
    """Resolve the configured Ollama host, respecting known ownership on delete."""
    from openjarvis.engine.multi import MultiEngine
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    visited: set[int] = set()

    def _walk(current: Any) -> Iterator[str]:
        if current is None or id(current) in visited:
            return
        visited.add(id(current))

        if isinstance(current, InstrumentedEngine):
            yield from _walk(current._inner)
        elif isinstance(current, GuardrailsEngine):
            yield from _walk(current._engine)
        elif isinstance(current, MultiEngine):
            if model_name is not None:
                # Use the same ownership as inference without refreshing
                # other engines on the async model-management route.
                owner = current._model_map.get(model_name)
                if owner is not None:
                    yield from _walk(owner)
                    return
            for _, sub_engine in current._engines:
                yield from _walk(sub_engine)
        elif getattr(current, "engine_id", "") == "ollama":
            host = getattr(current, "_host", None)
            if isinstance(host, str) and host.strip():
                yield host

    hosts = _walk(engine)
    host = next(hosts, None)
    # Pulls still use the first configured Ollama. A delete without a
    # cached owner must never guess between distinct Ollama hosts.
    if model_name is not None and any(other != host for other in hosts):
        return None
    return host


def _engine_key_for_model(engine: Any, model: str) -> str | None:
    """Resolve the engine that advertised *model* through wrapper layers."""
    from openjarvis.engine.multi import MultiEngine
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    current = engine
    while current is not None:
        if isinstance(current, MultiEngine):
            return current.engine_key_for(model)
        if isinstance(current, InstrumentedEngine):
            current = current._inner
            continue
        if isinstance(current, GuardrailsEngine):
            current = current._engine
            continue
        engine_id = getattr(current, "engine_id", None)
        return engine_id if isinstance(engine_id, str) else None
    return None


def _local_engine_advertises(
    engine: Any, model: str, *, known_models: set[str] | None = None
) -> bool:
    """Whether a non-cloud engine behind *engine* lists *model* verbatim.

    Local OpenAI-compatible servers such as LM Studio advertise
    ``publisher/model`` IDs (e.g. ``qwen/qwen3-4b-2507``) that look like
    OpenRouter IDs to :func:`~openjarvis.server.cloud_router.is_cloud_model`.
    When a local engine lists the exact ID, it owns the model.
    """
    from openjarvis.engine.multi import MultiEngine
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.telemetry.instrumented_engine import InstrumentedEngine

    current = engine
    mapped_owner = False
    while True:
        if isinstance(current, InstrumentedEngine):
            current = current._inner
        elif isinstance(current, GuardrailsEngine):
            current = current._engine
        elif isinstance(current, MultiEngine):
            key = current.engine_key_for(model)
            current = next((eng for k, eng in current._engines if k == key), None)
            if current is None:
                return False
            mapped_owner = True
        else:
            break
    if getattr(current, "is_cloud", False) is True:
        return False
    if mapped_owner:
        return True
    if known_models is not None:
        return model in known_models
    try:
        return model in current.list_models()
    except Exception:
        logging.getLogger("openjarvis.server").debug(
            "Local model discovery failed; keeping ambiguous provider IDs local"
        )
        return "/" in model


def _uses_direct_cloud_router(engine: Any, model: str) -> bool:
    """Whether *model* should bypass the configured engine for direct cloud."""
    from openjarvis.server.cloud_router import get_provider, is_cloud_model

    if not is_cloud_model(model):
        return False
    engine_key = _engine_key_for_model(engine, model)
    if engine_key == "litellm":
        return False
    if engine_key == "nim":
        # Bare org/model IDs belong to the configured NIM backend. Explicit
        # cloud-provider namespaces and native cloud IDs retain their route.
        # Do not make a blocking model-list HTTP request on every chat turn.
        provider = get_provider(model)
        return "/" not in model or model.startswith(f"{provider}/")
    provider = get_provider(model)
    if model.startswith(f"{provider}/"):
        return True
    return not _local_engine_advertises(engine, model)


def _handle_direct(
    engine,
    model: str,
    req: ChatCompletionRequest,
    bus=None,
    complexity_info=None,
    app_config=None,
) -> ChatCompletionResponse:
    """Direct engine call without agent."""
    messages = _to_messages(req.messages)
    messages = _ensure_identity_prompt(messages, app_config)
    kwargs: dict[str, Any] = {}
    if req.tools:
        kwargs["tools"] = req.tools
    if bus:
        from openjarvis.telemetry.instrumented_engine import InstrumentedEngine
        from openjarvis.telemetry.wrapper import instrumented_generate

        # `app.state.engine` may already be an InstrumentedEngine (the
        # common case when telemetry is wired in). If we then wrap it
        # with `instrumented_generate`, BOTH layers fire a
        # TELEMETRY_RECORD per call:
        #
        #   - InstrumentedEngine.generate() publishes a FULL record
        #     (energy_joules, GPU stats, token_counting_version, ...).
        #   - instrumented_generate() publishes a BARE record (timing +
        #     tokens only; no energy meter, no version stamp).
        #
        # The doubled count was the dominant driver of the bimodal
        # Wh/token distribution on the public leaderboard.
        #
        # The fix below is NOT "unwrap and call instrumented_generate":
        # that would have replaced "doubled records" with "every
        # request emits only a bare record with no energy / no version",
        # which the leaderboard's `current_methodology_only=True` filter
        # would then drop entirely. Instead, when the engine is already
        # an InstrumentedEngine, skip the wrapper and call `generate`
        # directly — InstrumentedEngine publishes the full per-record
        # event itself with energy + version intact. Only fall back to
        # the lightweight wrapper for engines that aren't already
        # instrumented.
        if isinstance(engine, InstrumentedEngine):
            result = engine.generate(
                messages,
                model=model,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                **kwargs,
            )
        else:
            result = instrumented_generate(
                engine,
                messages,
                model=model,
                bus=bus,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                **kwargs,
            )
    else:
        result = engine.generate(
            messages,
            model=model,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            **kwargs,
        )
    content = result.get("content", "")
    usage = result.get("usage", {})

    choice_msg = ChoiceMessage(role="assistant", content=content)
    # Include tool calls if present
    tool_calls = result.get("tool_calls")
    if tool_calls:
        choice_msg.tool_calls = [
            {
                "id": tc.get("id", ""),
                "type": "function",
                "function": {
                    "name": tc.get("name", ""),
                    "arguments": tc.get("arguments", "{}"),
                },
            }
            for tc in tool_calls
        ]
        choice_msg.tool_call_status = "proposed"

    return ChatCompletionResponse(
        model=model,
        choices=[
            Choice(
                message=choice_msg,
                finish_reason=result.get("finish_reason", "stop"),
            )
        ],
        usage=UsageInfo(
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            total_tokens=usage.get("total_tokens", 0),
        ),
        complexity=complexity_info,
        tool_results=[],
    )


# _handle_agent runs on a worker thread (via asyncio.to_thread) for both
# the streaming and non-streaming routes, so concurrent requests against
# the same shared agent execute on real OS threads and can genuinely
# interleave. A lock per agent *instance* serializes the
# override-run-restore critical section below so one request's temporary
# `model` override can never be read as another's "original" value (#759).
# Key by object identity rather than by the agent itself: custom agents may be
# unhashable or may not support weak references.  The values are weak so this
# registry retains neither the agent nor an idle lock.  A caller keeps the lock
# alive from lookup through the full override/run/restore critical section.
_agent_model_locks: "weakref.WeakValueDictionary[int, threading.Lock]" = (
    weakref.WeakValueDictionary()
)
_agent_model_locks_guard = threading.Lock()


def _get_agent_model_lock(agent: Any) -> threading.Lock:
    """Return the lock serializing model overrides for *agent*, creating it
    on first use. One lock per agent instance, not global, so unrelated
    agents don't serialize against each other."""
    agent_id = id(agent)
    with _agent_model_locks_guard:
        lock = _agent_model_locks.get(agent_id)
        if lock is None:
            lock = threading.Lock()
            _agent_model_locks[agent_id] = lock
        return lock


def _handle_agent(
    agent,
    model: str,
    req: ChatCompletionRequest,
    complexity_info=None,
    *,
    trace_store=None,
    bus=None,
    request_memory=None,
    on_token=None,
) -> ChatCompletionResponse:
    """Run through agent.

    When *trace_store* is set, the agent run is wrapped in a
    ``TraceCollector`` (mirroring ``system/orchestrator.py``) so every
    completion records a ``Trace`` to ``traces.db``. Previously this endpoint
    called ``agent.run()`` raw, so the server never produced traces:
    ``traces.db`` stayed empty and spec_search's cold-start gate
    (``check_readiness``, min 20 traces) could never open.
    """
    from openjarvis.agents._stubs import AgentContext

    # Build context from prior messages
    ctx = AgentContext()
    ctx.memory_context_enabled = not bool(getattr(req, "no_context", False))
    ctx.metadata["project"] = getattr(req, "project", "") or ""
    # Project scope and retrieval for this request travel with the context, not
    # the shared agent, so concurrent requests cannot borrow each other's scope.
    ctx.request_memory = request_memory
    if len(req.messages) > 1:
        prior = _to_messages(req.messages[:-1])
        for m in prior:
            ctx.conversation.add(m)

    # Last message is the input
    input_text = req.messages[-1].content if req.messages else ""

    # Override agent model for this request if the caller specified one.
    # Locked for the full override-run-restore cycle (#759): only the
    # override/restore lines racing wouldn't be enough, since agent.run()
    # itself reads self._model throughout the call.
    with _get_agent_model_lock(agent):
        original_model = agent._model
        has_explicit_flag = hasattr(agent, "_explicit_model")
        original_explicit = (
            getattr(agent, "_explicit_model", None) if has_explicit_flag else None
        )
        if model:
            # A model named in the API request is an explicit caller choice;
            # request-level routing must not replace it with a different tier.
            agent._model = model
            if has_explicit_flag:
                agent._explicit_model = True
        stream_kwargs = {}
        if on_token is not None and getattr(agent, "supports_token_streaming", False):
            stream_kwargs["on_token"] = on_token
        try:
            if trace_store is not None:
                from openjarvis.traces.collector import TraceCollector

                collector = TraceCollector(agent, store=trace_store, bus=bus)
                result = collector.run(input_text, context=ctx, **stream_kwargs)
            else:
                result = agent.run(input_text, context=ctx, **stream_kwargs)
        finally:
            agent._model = original_model
            if has_explicit_flag:
                agent._explicit_model = original_explicit

    usage = UsageInfo(
        prompt_tokens=result.metadata.get("prompt_tokens", 0),
        completion_tokens=result.metadata.get("completion_tokens", 0),
        total_tokens=result.metadata.get("total_tokens", 0),
    )

    # Include audio metadata if the agent produced audio (e.g. morning digest)
    audio_meta = None
    audio_path = result.metadata.get("audio_path", "")
    if audio_path:
        from pathlib import Path

        from openjarvis.server.models import AudioMeta

        if Path(audio_path).exists():
            audio_meta = AudioMeta(url="/api/digest/audio")

    return ChatCompletionResponse(
        model=model,
        choices=[
            Choice(
                message=ChoiceMessage(
                    role="assistant",
                    content=result.content,
                    audio=audio_meta,
                ),
                finish_reason="stop",
            )
        ],
        usage=usage,
        complexity=complexity_info,
        tool_results=_serialize_tool_results(result.tool_results),
        orchestration=_orchestration_metadata(result.metadata),
    )


async def _handle_agent_stream(
    agent,
    model: str,
    req: ChatCompletionRequest,
    complexity_info=None,
    *,
    trace_store=None,
    bus=None,
    memory_service=None,
    request_memory=None,
):
    """Run the configured agent and return its result as an SSE response.

    Agents own the tool-execution loop, which is synchronous today.  Run that
    loop in a worker thread and stream its final answer once complete.  This
    keeps ``stream:true`` clients (including the desktop UI) on the same agent
    and configured toolkit as non-streaming requests instead of bypassing the
    agent and silently dropping server-side tools.

    Requests that explicitly supply OpenAI ``tools`` continue to use
    ``_handle_stream_tools`` so their raw tool-call deltas are preserved.
    """
    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    query_text = ""
    for message in reversed(req.messages):
        if message.role == "user" and message.content:
            query_text = message.content
            break

    async def generate():
        import json as _json

        first_chunk = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[StreamChoice(delta=DeltaMessage(role="assistant"))],
        )
        yield f"data: {first_chunk.model_dump_json()}\n\n"

        loop = asyncio.get_running_loop()
        token_queue: asyncio.Queue = asyncio.Queue()

        def _on_token(token: str) -> None:
            loop.call_soon_threadsafe(token_queue.put_nowait, token)

        task = asyncio.create_task(
            asyncio.to_thread(
                _handle_agent,
                agent,
                model,
                req,
                complexity_info,
                trace_store=trace_store,
                bus=bus,
                request_memory=request_memory,
                on_token=_on_token,
            )
        )
        streamed_any = False
        try:
            while True:
                getter = asyncio.create_task(token_queue.get())
                done, _pending = await asyncio.wait(
                    {getter, task}, return_when=asyncio.FIRST_COMPLETED
                )
                if getter in done:
                    token = getter.result()
                    if token:
                        streamed_any = True
                        content_chunk = ChatCompletionChunk(
                            id=chunk_id,
                            model=model,
                            choices=[
                                StreamChoice(delta=DeltaMessage(content=token))
                            ],
                        )
                        yield f"data: {content_chunk.model_dump_json()}\n\n"
                else:
                    getter.cancel()
                if task.done() and token_queue.empty():
                    break
            response = task.result()
        except Exception as exc:
            logging.getLogger("openjarvis.server").error(
                "Agent stream error: %s",
                exc,
                exc_info=True,
            )
            error_chunk = ChatCompletionChunk(
                id=chunk_id,
                model=model,
                choices=[
                    StreamChoice(
                        delta=DeltaMessage(
                            content=(
                                "Sorry, an error occurred: "
                                f"{GENERIC_AGENT_STREAM_ERROR}"
                            ),
                        ),
                        finish_reason="stop",
                    )
                ],
            )
            error_event = _json.dumps(
                {
                    "error": {
                        "message": GENERIC_AGENT_STREAM_ERROR,
                        "type": "server_error",
                    }
                }
            )
            yield f"event: error\ndata: {error_event}\n\n"
            yield f"data: {error_chunk.model_dump_json()}\n\n"
            yield "data: [DONE]\n\n"
            return

        content = _response_content(response)
        if response.tool_results:
            tool_results_event = {
                "results": [result.model_dump() for result in response.tool_results]
            }
            yield (f"event: tool_results\ndata: {_json.dumps(tool_results_event)}\n\n")
        if content and not streamed_any:
            content_chunk = ChatCompletionChunk(
                id=chunk_id,
                model=model,
                choices=[StreamChoice(delta=DeltaMessage(content=content))],
            )
            yield f"data: {content_chunk.model_dump_json()}\n\n"

        finish_chunk = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[
                StreamChoice(delta=DeltaMessage(), finish_reason="stop"),
            ],
        )
        finish_data = _json.loads(finish_chunk.model_dump_json())
        finish_data["usage"] = response.usage.model_dump()
        if complexity_info is not None:
            finish_data["complexity"] = complexity_info.model_dump()
        # ``_handle_agent`` already decided whether THIS run produced audio.
        # Streaming used to drop that, leaving clients no way to tell a digest
        # reply from any other, so the desktop UI asked /api/digest instead --
        # a global question that says a digest exists, not that this answer is
        # one. Carry the per-response answer here, like usage and complexity.
        audio_meta = response.choices[0].message.audio if response.choices else None
        if audio_meta is not None:
            finish_data["audio"] = audio_meta.model_dump()
        # The GUI streams. Without this the unified JARVIS answer would arrive
        # with no plan, no per-step agent/model and no verification evidence,
        # so the UI could only guess what actually ran.
        if response.orchestration is not None:
            finish_data["orchestration"] = response.orchestration
        yield f"data: {_json.dumps(finish_data)}\n\n"

        _record_completed_exchange(
            memory_service,
            query_text,
            content,
            bus=bus,
            source="server.chat.stream",
            user_id=getattr(req, "user_id", "") or "",
            project=getattr(req, "project", "") or "",
        )
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


async def _handle_stream_tools(
    engine,
    model: str,
    req: ChatCompletionRequest,
    complexity_info=None,
    *,
    app_config=None,
    bus=None,
    memory_service=None,
):
    """Stream a raw OpenAI-compat function-calling response via SSE.

    Used when the client passes `tools` together with `stream:true`.  Sources
    tool_calls from ``engine.stream_full()`` (which forwards the tools to the
    backend and parses tool_calls out of the streamed response) and emits them
    as SSE deltas, bypassing the agent entirely.  This is the streaming mirror
    of the non-streaming ``_handle_direct`` tool path.

    Engines without a tool-aware ``stream_full`` override fall back to the
    base-class default (content tokens + a ``stop`` finish_reason, no
    tool_calls) — identical to the prior plain-stream behaviour, so this never
    regresses non-tool-capable engines.
    """
    messages = _to_messages(req.messages)
    messages = _ensure_identity_prompt(messages, app_config)
    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    use_cloud = await asyncio.to_thread(_uses_direct_cloud_router, engine, model)
    telemetry_engine = (
        "cloud" if use_cloud else (_engine_key_for_model(engine, model) or "ollama")
    )
    query_text = ""
    for _m in reversed(req.messages):
        if _m.role == "user" and _m.content:
            query_text = _m.content
            break

    async def generate():
        import json as _json

        full_content = ""
        tool_calls_emitted = False
        # Send the role chunk first (OpenAI convention).
        first_chunk = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[StreamChoice(delta=DeltaMessage(role="assistant"))],
        )
        yield f"data: {first_chunk.model_dump_json()}\n\n"

        finish_reason = "stop"
        try:
            async for sc in engine.stream_full(
                messages,
                model=model,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                tools=req.tools,
            ):
                if sc.content:
                    full_content += sc.content
                    content_chunk = ChatCompletionChunk(
                        id=chunk_id,
                        model=model,
                        choices=[StreamChoice(delta=DeltaMessage(content=sc.content))],
                    )
                    yield f"data: {content_chunk.model_dump_json()}\n\n"
                if sc.tool_calls:
                    tool_calls_emitted = True
                    tc_chunk = ChatCompletionChunk(
                        id=chunk_id,
                        model=model,
                        choices=[
                            StreamChoice(delta=DeltaMessage(tool_calls=sc.tool_calls))
                        ],
                    )
                    tc_data = _json.loads(tc_chunk.model_dump_json())
                    tc_data["tool_call_status"] = "proposed"
                    yield f"data: {_json.dumps(tc_data)}\n\n"
                if sc.finish_reason:
                    finish_reason = sc.finish_reason
        except Exception as exc:
            import logging

            logging.getLogger("openjarvis.server").error(
                "Tool stream error: %s",
                exc,
                exc_info=True,
            )
            error_chunk = ChatCompletionChunk(
                id=chunk_id,
                model=model,
                choices=[
                    StreamChoice(
                        delta=DeltaMessage(
                            content=(
                                "\n\nError during generation: "
                                f"{GENERIC_STREAM_ERROR}"
                            ),
                        ),
                        finish_reason="stop",
                    )
                ],
            )
            yield f"data: {error_chunk.model_dump_json()}\n\n"
            yield "data: [DONE]\n\n"
            return

        finish_data = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[StreamChoice(delta=DeltaMessage(), finish_reason=finish_reason)],
        )
        finish_dict = _json.loads(finish_data.model_dump_json())
        if tool_calls_emitted:
            finish_dict["tool_call_status"] = "proposed"
        # Tag the finish chunk with the engine label, matching _handle_stream
        # so UI/telemetry consumers see the same field on the tools path.
        finish_dict.setdefault("telemetry", {})
        finish_dict["telemetry"]["engine"] = telemetry_engine
        if complexity_info is not None:
            finish_dict["complexity"] = complexity_info.model_dump()
        yield f"data: {_json.dumps(finish_dict)}\n\n"
        if full_content:
            _record_completed_exchange(
                memory_service,
                query_text,
                full_content,
                bus=bus,
                source="server.chat.stream",
                user_id=getattr(req, "user_id", "") or "",
                project=getattr(req, "project", "") or "",
            )
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


async def _handle_stream(
    engine,
    model: str,
    req: ChatCompletionRequest,
    complexity_info=None,
    *,
    trace_store=None,
    app_config=None,
    bus=None,
    memory_service=None,
):
    """Stream response using SSE format.

    This no-agent fallback streams straight from the engine, bypassing the
    ``TraceCollector``. When *trace_store* is set we accumulate the streamed
    tokens and record a minimal ``Trace`` once the stream completes
    successfully.
    """
    import time

    from openjarvis.server.cloud_router import stream_cloud, stream_local

    messages = _to_messages(req.messages)
    messages = _ensure_identity_prompt(messages, app_config)
    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"

    # Last user message — recorded as the trace query.
    query_text = ""
    for _m in reversed(req.messages):
        if _m.role == "user" and _m.content:
            query_text = _m.content
            break

    # Route directly to the right backend — bypasses engine routing entirely
    # so broken MultiEngine state can never misdirect requests.
    use_cloud = await asyncio.to_thread(_uses_direct_cloud_router, engine, model)
    telemetry_engine = (
        "cloud" if use_cloud else (_engine_key_for_model(engine, model) or "ollama")
    )

    async def generate():
        started_at = time.time()
        full_content = ""
        # Start with the configured route, then correct it below if the
        # MultiEngine safety path deliberately bypasses that route.
        actual_telemetry_engine = telemetry_engine
        # Send role chunk first
        first_chunk = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[
                StreamChoice(
                    delta=DeltaMessage(role="assistant"),
                )
            ],
        )
        yield f"data: {first_chunk.model_dump_json()}\n\n"

        try:
            # Cloud models → direct cloud API (reads keys from disk).
            # Local models → engine.stream() first so mock engines work in
            # tests.  Fall back to stream_local() only when the engine would
            # mis-route the request to a cloud backend (MultiEngine routing
            # confusion), which is detected by checking the routed engine's
            # is_cloud attribute.
            if use_cloud:
                token_iter = stream_cloud(
                    model, messages, req.temperature, req.max_tokens
                )
            else:
                # Use engine.stream() by default (preserves mock-engine
                # compatibility in tests).  Only fall back to stream_local()
                # when a real MultiEngine would mis-route the local model to a
                # cloud backend — detected via isinstance so mocks are not
                # accidentally matched.
                _use_local_fallback = False
                try:
                    from openjarvis.engine.multi import MultiEngine

                    _inner = getattr(engine, "_inner", engine)
                    if isinstance(_inner, MultiEngine):
                        _routed = _inner._engine_for(model)
                        if _routed is not None and getattr(_routed, "is_cloud", False):
                            _use_local_fallback = True
                except Exception:
                    pass
                if _use_local_fallback:
                    actual_telemetry_engine = "ollama"
                    token_iter = stream_local(
                        model, messages, req.temperature, req.max_tokens
                    )
                else:
                    token_iter = engine.stream(
                        messages,
                        model=model,
                        temperature=req.temperature,
                        max_tokens=req.max_tokens,
                    )
            async for token in token_iter:
                full_content += token
                chunk = ChatCompletionChunk(
                    id=chunk_id,
                    model=model,
                    choices=[
                        StreamChoice(
                            delta=DeltaMessage(content=token),
                        )
                    ],
                )
                yield f"data: {chunk.model_dump_json()}\n\n"
        except Exception as exc:
            # Surface errors as a content chunk so the frontend can
            # display them instead of silently failing.
            import json as _json
            import logging

            logging.getLogger("openjarvis.server").error(
                "Stream error: %s",
                exc,
                exc_info=True,
            )
            error_chunk = ChatCompletionChunk(
                id=chunk_id,
                model=model,
                choices=[
                    StreamChoice(
                        delta=DeltaMessage(
                            content=(
                                "\n\nError during generation: "
                                f"{GENERIC_STREAM_ERROR}"
                            ),
                        ),
                        finish_reason="stop",
                    )
                ],
            )
            error_event = _json.dumps(
                {
                    "error": {
                        "message": GENERIC_STREAM_ERROR,
                        "type": "server_error",
                    }
                }
            )
            yield f"event: error\ndata: {error_event}\n\n"
            yield f"data: {error_chunk.model_dump_json()}\n\n"
            yield "data: [DONE]\n\n"
            return

        # Record a trace for the completed stream (best-effort; never breaks
        # the response). Mirrors the agent path so streamed chats also
        # populate traces.db.
        if trace_store is not None and full_content:
            from openjarvis.traces.collector import record_response_trace

            record_response_trace(
                trace_store,
                query=query_text,
                result=full_content,
                model=model,
                engine=actual_telemetry_engine,
                started_at=started_at,
                ended_at=time.time(),
            )

        if full_content:
            _record_completed_exchange(
                memory_service,
                query_text,
                full_content,
                bus=bus,
                source="server.chat.stream",
                user_id=getattr(req, "user_id", "") or "",
                project=getattr(req, "project", "") or "",
            )

        # Send finish chunk with usage data if available
        import json as _json

        finish_data = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[
                StreamChoice(
                    delta=DeltaMessage(),
                    finish_reason="stop",
                )
            ],
        )
        finish_dict = _json.loads(finish_data.model_dump_json())

        # Tag the finish chunk with the backend that actually yielded tokens,
        # including the explicit local fallback around a stale MultiEngine map.
        finish_dict.setdefault("telemetry", {})
        finish_dict["telemetry"]["engine"] = actual_telemetry_engine

        if complexity_info is not None:
            finish_dict["complexity"] = complexity_info.model_dump()

        yield f"data: {_json.dumps(finish_dict)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.get("/v1/models")
async def list_models(request: Request) -> ModelListResponse:
    """List selectable engine models for the installed-model picker.

    Direct cloud models live in the Cloud Models tab. Models advertised by a
    configured LiteLLM engine remain here because LiteLLM owns their routing
    and may use provider-qualified IDs that resemble OpenRouter IDs.
    """
    from openjarvis.server.cloud_router import is_cloud_model, list_local_models

    # Prefer engine.list_models() so mock engines work in tests.
    # Filter out direct-cloud model IDs that may appear via MultiEngine, but
    # retain provider-qualified IDs owned by configured engines like LiteLLM or NIM.
    # Fall back to direct Ollama query only when the engine returns nothing.
    engine = request.app.state.engine
    all_ids = await asyncio.to_thread(engine.list_models)
    known_models = set(all_ids)
    model_ids = [
        m
        for m in all_ids
        if not is_cloud_model(m)
        or _engine_key_for_model(engine, m) in ("litellm", "nim")
        or _local_engine_advertises(engine, m, known_models=known_models)
    ]
    if not model_ids:
        model_ids = await list_local_models()

    # Keep embed-only models out of the chat model picker. They still work for
    # memory/retrieval via the embedder path; putting them in /v1/models made
    # the UI auto-select nomic-embed-text and fail every generation with 400.
    model_ids = [m for m in model_ids if not is_embed_only_model(m)]

    # Put the server's configured model first. The web UI auto-selects
    # chatModels[0] when it has no stored preference, so without this the
    # picker lands on whatever the engine happens to list first (e.g. a 1B
    # model) instead of [intelligence] default_model.
    active_model = getattr(request.app.state, "model", "")
    if active_model and active_model in model_ids:
        model_ids = [active_model] + [m for m in model_ids if m != active_model]

    return ModelListResponse(
        data=[
            ModelObject(
                id=mid,
                owned_by=(
                    _engine_key_for_model(engine, mid)
                    if _engine_key_for_model(engine, mid) in ("litellm", "nim")
                    else "openjarvis"
                ),
            )
            for mid in model_ids
        ],
    )


@router.post("/v1/models/pull")
async def pull_model(request: Request):
    """Pull / download a model from the Ollama registry."""
    body = await request.json()
    model_name = body.get("model", "").strip()
    if not model_name:
        raise HTTPException(status_code=400, detail="'model' field is required")

    host = _ollama_model_host(request.app.state.engine)
    if host is None:
        raise HTTPException(
            status_code=501,
            detail="Model pulling is only supported with the Ollama engine",
        )

    import httpx as _httpx

    try:
        async with _httpx.AsyncClient(base_url=host, timeout=600.0) as client:
            resp = await client.post(
                "/api/pull",
                json={"name": model_name, "stream": False},
            )
        resp.raise_for_status()
    except (_httpx.ConnectError, _httpx.TimeoutException) as exc:
        raise HTTPException(
            status_code=502,
            detail=internal_error_detail(
                502,
                exc,
                context="Model pull: Ollama unreachable",
                message=(
                    "Ollama is unreachable. Check the server logs for details."
                ),
            ),
        ) from exc
    except _httpx.HTTPStatusError as exc:
        logging.getLogger("openjarvis.server").error(
            "Model pull failed: Ollama returned %s: %s",
            exc.response.status_code,
            exc.response.text[:2000],
            exc_info=True,
        )
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=(
                "Ollama returned an error. Check the server logs for details."
            ),
        ) from exc

    return {"status": "ok", "model": model_name}


@router.delete("/v1/models/{model_name:path}")
async def delete_model(model_name: str, request: Request):
    """Delete a model from Ollama."""
    host = _ollama_model_host(request.app.state.engine, model_name=model_name)
    if host is None:
        raise HTTPException(
            status_code=501,
            detail="Model deletion requires an unambiguous Ollama host",
        )

    import httpx as _httpx

    try:
        async with _httpx.AsyncClient(base_url=host, timeout=30.0) as client:
            resp = await client.request(
                "DELETE",
                "/api/delete",
                json={"name": model_name},
            )
        resp.raise_for_status()
    except (_httpx.ConnectError, _httpx.TimeoutException) as exc:
        raise HTTPException(
            status_code=502,
            detail=internal_error_detail(
                502,
                exc,
                context="Model delete: Ollama unreachable",
                message=(
                    "Ollama is unreachable. Check the server logs for details."
                ),
            ),
        ) from exc
    except _httpx.HTTPStatusError as exc:
        logging.getLogger("openjarvis.server").error(
            "Model delete failed: Ollama returned %s: %s",
            exc.response.status_code,
            exc.response.text[:2000],
            exc_info=True,
        )
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=(
                "Ollama returned an error. Check the server logs for details."
            ),
        ) from exc

    return {"status": "deleted", "model": model_name}


@router.post("/v1/cloud/reload")
async def reload_cloud_engine(request: Request):
    """Hot-reload cloud API keys and (re-)initialize the cloud engine.

    Called by the desktop app immediately after the user saves a cloud API
    key so that cloud models become available without a full app restart.
    """
    import os

    submitted_keys: dict[str, str] | None = None
    try:
        body = await request.json()
        raw_keys = body.get("keys") if isinstance(body, dict) else None
        if isinstance(raw_keys, dict):
            submitted_keys = {
                str(k): str(v)
                for k, v in raw_keys.items()
                if str(k).endswith("_API_KEY")
            }
    except Exception:
        submitted_keys = None

    if submitted_keys is not None:
        for key, value in submitted_keys.items():
            if value:
                os.environ[key] = value
            else:
                os.environ.pop(key, None)
    else:
        # Compatibility fallback for non-desktop/manual configurations.
        keys_path = get_config_dir() / "cloud-keys.env"
        if keys_path.exists():
            for raw_line in keys_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    val = v.strip()
                    if (val.startswith('"') and val.endswith('"')) or (
                        val.startswith("'") and val.endswith("'")
                    ):
                        if len(val) >= 2:
                            val = val[1:-1]
                    os.environ[k.strip()] = val

    # Try to build a fresh CloudEngine.
    try:
        from openjarvis.engine.cloud import CloudEngine
        from openjarvis.engine.multi import MultiEngine

        cloud = CloudEngine()
        if not cloud.health():
            return {
                "status": "no_cloud",
                "message": "No cloud models available (check API keys)",
            }
    except Exception as exc:
        return {
            "status": "error",
            "message": internal_error_detail(
                500,
                exc,
                context="Cloud engine reload failed",
                message=(
                    "Failed to reload the cloud engine. "
                    "Check the server logs for details."
                ),
            ),
        }

    # Locate the innermost engine, working through InstrumentedEngine layers.
    outer = request.app.state.engine
    inner = getattr(outer, "_inner", outer)

    if isinstance(inner, MultiEngine):
        # Replace or insert the cloud entry in the existing MultiEngine.
        new_engines = [(k, e) for k, e in inner._engines if k != "cloud"]
        new_engines.append(("cloud", cloud))
        inner._engines = new_engines
        inner._refresh_map()
    else:
        # Wrap the existing engine (which may be security-wrapped) with a new
        # MultiEngine that includes the cloud engine.
        engine_name = getattr(request.app.state, "engine_name", "local")
        new_multi = MultiEngine([(engine_name, inner), ("cloud", cloud)])
        if hasattr(outer, "_inner"):
            outer._inner = new_multi
        else:
            request.app.state.engine = new_multi
        request.app.state.engine_name = "multi"

    return {"status": "ok", "message": "Cloud engine reloaded"}


@router.get("/v1/savings")
async def savings(request: Request):
    """Return savings summary compared to cloud providers.

    Only includes telemetry from the current server session so that
    counters start at zero each time a new model + agent is launched.
    """
    from openjarvis.core.config import DEFAULT_CONFIG_DIR
    from openjarvis.server.savings import compute_savings, savings_to_dict
    from openjarvis.telemetry.aggregator import TelemetryAggregator

    db_path = DEFAULT_CONFIG_DIR / "telemetry.db"
    if not db_path.exists():
        empty = compute_savings(0, 0, 0)
        return savings_to_dict(empty)

    session_start = getattr(request.app.state, "session_start", None)

    agg = TelemetryAggregator(db_path)
    try:
        # current_methodology_only excludes pre-fix legacy rows from
        # the leaderboard's per-token efficiency numerator/denominator
        # — see the comment on _time_filter for the bimodal-Wh/token
        # background.
        summary = agg.summary(since=session_start, current_methodology_only=True)
        # Exclude cloud model tokens from savings — only local
        # inference counts toward cost savings.
        _cloud_prefixes = (
            "gpt-",
            "o1-",
            "o3-",
            "o4-",
            "claude-",
            "gemini-",
            "openrouter/",
        )
        local_models = [
            m
            for m in summary.per_model
            if not any(m.model_id.startswith(p) for p in _cloud_prefixes)
        ]
        result = compute_savings(
            prompt_tokens=sum(m.prompt_tokens for m in local_models),
            completion_tokens=sum(m.completion_tokens for m in local_models),
            total_calls=sum(m.call_count for m in local_models),
            session_start=session_start if session_start else 0.0,
            prompt_tokens_evaluated=sum(
                m.prompt_tokens_evaluated for m in local_models
            ),
        )
        return savings_to_dict(result)
    finally:
        agg.close()


@router.post("/v1/telemetry/reset")
async def reset_telemetry():
    """Clear all stored telemetry records.

    Useful after updating token-counting methodology — clears
    historical records that were computed under the old rules so
    that the savings dashboard and leaderboard submissions start
    fresh with corrected values.
    """
    from openjarvis.core.config import DEFAULT_CONFIG_DIR
    from openjarvis.telemetry.aggregator import TelemetryAggregator

    db_path = DEFAULT_CONFIG_DIR / "telemetry.db"
    if not db_path.exists():
        return {"status": "ok", "records_cleared": 0}

    agg = TelemetryAggregator(db_path)
    try:
        count = agg.clear()
    finally:
        agg.close()
    return {"status": "ok", "records_cleared": count}


@router.get("/v1/info")
async def server_info(request: Request):
    """Return server configuration: model, agent, engine.

    When several engines are wrapped in a MultiEngine, ``engine`` alone
    ("multi") does not say where a request for the configured model actually
    goes. Two engines can advertise the same model id - measured here, both
    Ollama and a vLLM server offered ``qwen3.5:2b`` - so the owning backend is
    reported, along with any id more than one engine claims.
    """
    agent = getattr(request.app.state, "agent", None)
    agent_id = getattr(agent, "agent_id", None) if agent else None
    # Fall back to configured agent name if agent didn't instantiate
    if agent_id is None:
        agent_id = getattr(request.app.state, "agent_name", None)
    model = getattr(request.app.state, "model", "")
    from openjarvis import __version__ as _package_version
    info = {
        "model": model,
        "agent": agent_id,
        "engine": getattr(request.app.state, "engine_name", ""),
        "version": _package_version,
    }
    session_start = getattr(request.app.state, "session_start", None)
    if isinstance(session_start, (int, float)):
        import time as _time
        info["uptime_seconds"] = max(0.0, _time.time() - float(session_start))
    engine = getattr(request.app.state, "engine", None)
    from openjarvis.engine.multi import MultiEngine

    # The stored engine is wrapped (GuardrailsEngine -> InstrumentedEngine ->
    # MultiEngine). Unwrap using each wrapper's own held reference: Guardrails
    # keeps ``_engine``, Instrumented keeps ``_inner``.
    inner = engine
    for _ in range(4):
        candidate = getattr(inner, "_inner", None) or getattr(inner, "_engine", None)
        if candidate is None or candidate is inner:
            break
        inner = candidate
    if isinstance(inner, MultiEngine) and model:
        try:
            owner = inner.engine_key_for(model)
        except Exception:  # noqa: BLE001 - diagnostics must never fail the route
            owner = None
        if owner:
            info["served_by"] = owner
        try:
            ambiguous = inner.duplicate_models()
        except Exception:  # noqa: BLE001
            ambiguous = {}
        if ambiguous:
            info["ambiguous_models"] = sorted(ambiguous)
    return info


@router.get("/v1/status")
async def runtime_status(
    request: Request,
    source: str = "",
    refresh: bool = False,
):
    """Honest runtime component status.

    Reads the status registry and refreshes probes (throttled, never raising).
    The request itself is the ``api`` heartbeat; ``?source=gui`` additionally
    publishes the ``gui`` heartbeat with a short TTL so it expires when the
    GUI stops polling. ``UNKNOWN`` is reported whenever evidence is missing or
    stale - this endpoint never fabricates a green status.
    """
    from openjarvis.observability import status_registry as registry

    config = getattr(request.app.state, "config", None)
    try:
        registry.publish_heartbeat(
            "api",
            "server is responding",
            ttl=registry.HEARTBEAT_TTL,
        )
    except Exception:  # noqa: BLE001 - status must never fail the request
        logging.getLogger("openjarvis.server").debug(
            "API status heartbeat failed", exc_info=True
        )
    if source == "gui":
        try:
            registry.publish_heartbeat(
                "gui",
                "GUI requested status heartbeat",
                ttl=registry.HEARTBEAT_TTL,
            )
        except Exception:  # noqa: BLE001
            logging.getLogger("openjarvis.server").debug(
                "GUI status heartbeat failed", exc_info=True
            )
    try:
        registry.refresh_runtime_status(config, force=bool(refresh))
    except Exception:  # noqa: BLE001
        logging.getLogger("openjarvis.server").debug(
            "Runtime status probe refresh failed", exc_info=True
        )
    try:
        return registry.status_snapshot()
    except Exception:  # noqa: BLE001 - return honest UNKNOWN, never a 500
        logging.getLogger("openjarvis.server").warning(
            "Runtime status snapshot failed", exc_info=True
        )
        return {
            "schema_version": 1,
            "generated_at": None,
            "publisher_enabled": registry.publisher_enabled(),
            "overall": "UNKNOWN",
            "summary": {
                "READY": 0,
                "STANDBY": 0,
                "DEGRADED": 0,
                "FAILED": 0,
                "UNKNOWN": 0,
            },
            "components": [],
            "error": "status_snapshot_unavailable",
        }


@router.get("/health")
async def health(request: Request):
    """Health check endpoint."""
    engine = request.app.state.engine
    healthy = engine.health()
    if not healthy:
        raise HTTPException(status_code=503, detail="Engine unhealthy")
    return {"status": "ok"}

@router.get("/healthz")
async def healthz(request: Request):
    """Liveness probe (no engine dependency) for orchestrators/monitors."""
    engine = getattr(request.app.state, "engine", None)
    healthy = bool(engine.health()) if engine is not None else False
    from openjarvis import __version__ as _ver
    return {"status": "ok" if healthy else "degraded", "version": _ver}

@router.get("/api/version")
async def api_version():
    """Installed package version (single source: importlib.metadata)."""
    from openjarvis import __version__ as _ver
    return {"version": _ver, "name": "openjarvis"}


# ---------------------------------------------------------------------------
# Channel endpoints
# ---------------------------------------------------------------------------


def _bridge_status_detail(bridge: Any) -> dict[str, Any]:
    """Normalise a bridge status payload, tolerating partial implementations.

    ``ChannelBridge.status_detail`` is the source of truth. A bridge object
    supplied by an embedder (or a test double) may not implement it, and a
    partial implementation must not turn a status read into a 500.
    """
    detail: Any = None
    detail_fn = getattr(bridge, "status_detail", None)
    if callable(detail_fn):
        try:
            detail = detail_fn()
        except Exception:  # noqa: BLE001 - status must never fail a request
            logging.getLogger("openjarvis.server").debug(
                "bridge.status_detail() failed", exc_info=True
            )
    if not isinstance(detail, dict):
        detail = {}
    status = detail.get("status")
    if not isinstance(status, str) or not status:
        try:
            status = bridge.status().value
        except Exception:  # noqa: BLE001
            status = "unknown"
    adapters = detail.get("adapters")
    if not isinstance(adapters, list):
        adapters = []
    security: Any = {}
    security_fn = getattr(bridge, "security_snapshot", None)
    if callable(security_fn):
        try:
            snapshot = security_fn()
            if isinstance(snapshot, dict):
                security = snapshot
        except Exception:  # noqa: BLE001 - status must never fail a request
            logging.getLogger("openjarvis.server").debug(
                "bridge.security_snapshot() failed", exc_info=True
            )
    return {"status": status, "adapters": adapters, "security": security}


@router.get("/v1/channels")
async def list_channels(request: Request):
    """List available messaging channels and their honest per-adapter state."""
    bridge = getattr(request.app.state, "channel_bridge", None)
    if bridge is None:
        return {"channels": [], "message": "Channel bridge not configured"}
    channels = bridge.list_channels()
    detail = _bridge_status_detail(bridge)
    return {
        "channels": channels,
        "status": detail["status"],
        "adapters": detail["adapters"],
    }


@router.post("/v1/channels/send")
async def channel_send(request: Request):
    """Send a message to a channel."""
    bridge = getattr(request.app.state, "channel_bridge", None)
    if bridge is None:
        raise HTTPException(status_code=503, detail="Channel bridge not configured")

    body = await request.json()
    channel_name = body.get("channel", "")
    content = body.get("content", "")
    conversation_id = body.get("conversation_id", "")

    if not channel_name or not content:
        raise HTTPException(
            status_code=400,
            detail="'channel' and 'content' are required",
        )

    ok = bridge.send(channel_name, content, conversation_id=conversation_id)
    if not ok:
        raise HTTPException(status_code=502, detail="Failed to send message")
    return {"status": "sent", "channel": channel_name}


@router.get("/v1/channels/status")
async def channel_status(request: Request):
    """Return channel bridge connection status, with per-adapter detail.

    ``status`` is the aggregate state; ``adapters`` explains each one so a
    ``degraded`` bridge is actionable instead of a bare word.
    """
    bridge = getattr(request.app.state, "channel_bridge", None)
    if bridge is None:
        return {"status": "not_configured", "adapters": []}
    return _bridge_status_detail(bridge)


# ---------------------------------------------------------------------------
# Security scan endpoint
# ---------------------------------------------------------------------------


@router.get("/v1/resources")
async def resources_snapshot(refresh: bool = False):
    """Unified read-only CPU/RAM/VRAM/concurrency resource snapshot."""
    from openjarvis.system.resource_manager import get_resource_manager

    manager = get_resource_manager()
    return await asyncio.to_thread(manager.snapshot, force=bool(refresh))


@router.get("/v1/security/scan")
async def security_scan():
    """Run a read-only security environment audit and return findings."""
    from openjarvis.cli.scan_cmd import PrivacyScanner

    scanner = PrivacyScanner()
    results = await asyncio.to_thread(scanner.run_all)
    return {
        "has_warnings": any(r.status == "warn" for r in results),
        "has_failures": any(r.status == "fail" for r in results),
        "findings": [
            {
                "name": r.name,
                "status": r.status,
                "message": r.message,
                "platform": r.platform,
            }
            for r in results
        ],
    }


__all__ = ["router"]
