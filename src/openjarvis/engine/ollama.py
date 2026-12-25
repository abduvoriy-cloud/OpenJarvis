"""Ollama inference engine backend."""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterator, List, Optional

import httpx

from openjarvis.core.ollama_host import normalize_ollama_host, ollama_host_from_env
from openjarvis.core.registry import EngineRegistry
from openjarvis.core.types import Message
from openjarvis.engine._base import (
    EngineConnectionError,
    InferenceEngine,
    estimate_prompt_tokens,
    messages_to_dicts,
)
from openjarvis.engine._http_async import (
    STREAM_TRANSPORT_ERRORS,
    AsyncHTTPEngineMixin,
)
from openjarvis.engine._stubs import StreamChunk
from openjarvis.engine.offload import resolve_num_gpu

logger = logging.getLogger(__name__)

# Qwen3 treats ``/think`` and ``/no_think`` as soft-switch control tokens that
# toggle reasoning mode. Small models (e.g. qwen3:14b) fed a multi-line prompt
# sometimes emit one of these as the sole tool argument, e.g.
# ``{"command": "/no_think"}`` instead of the real command. Ollama parses that
# into a fully-formed tool_call via the model's chat template, so we have to
# drop it on our side before the agent executes garbage.
_QWEN_CONTROL_TOKENS = frozenset({"/think", "/no_think"})


#: Per-context sink for engine usage records. A context variable (not an
#: attribute) so two parallel steps in different threads cannot swap counters,
#: which would attribute one step's decode tokens to the other's model.
_USAGE_SINK: ContextVar[Optional[List[Dict[str, Any]]]] = ContextVar(
    "ollama_usage_sink", default=None
)


@contextmanager
def capture_usage() -> Iterator[List[Dict[str, Any]]]:
    """Collect the ``usage`` dict of every ``generate`` call in this context.

    The coordinator uses this to price each step with the engine's own
    ``load_duration``/``eval_duration`` counters instead of inferring throughput
    from wall time, which mixes prompt length into the number.
    """
    sink: List[Dict[str, Any]] = []
    token = _USAGE_SINK.set(sink)
    try:
        yield sink
    finally:
        _USAGE_SINK.reset(token)


def _is_control_token_only_args(raw_args: Any) -> bool:
    """Return True if tool-call arguments contain nothing but a Qwen3 token.

    ``raw_args`` may be a dict (Ollama's native shape) or a JSON / bare string.
    A call is considered degenerate only when it carries at least one control
    token and no other usable content, so legitimate calls such as
    ``{"command": "date"}`` or ``{"command": "echo /no_think"}`` are kept.
    """
    parsed: Any = raw_args
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
        except (json.JSONDecodeError, TypeError):
            parsed = raw_args

    if isinstance(parsed, str):
        return parsed.strip().lower() in _QWEN_CONTROL_TOKENS

    if not isinstance(parsed, dict) or not parsed:
        return False

    saw_token = False
    for value in parsed.values():
        if not isinstance(value, str):
            return False  # a non-string value is real content
        stripped = value.strip()
        if not stripped:
            continue
        if stripped.lower() in _QWEN_CONTROL_TOKENS:
            saw_token = True
        else:
            return False  # real string content
    return saw_token


def _default_num_ctx() -> int:
    """Default context window (tokens). Override with ``JARVIS_NUM_CTX``.

    Raised above Ollama's 4k default so an image (which costs many tokens)
    plus a real conversation fit. 16k is comfortable for small models on a
    typical consumer GPU.
    """
    try:
        return int(os.environ.get("JARVIS_NUM_CTX", "16384"))
    except ValueError:
        return 16384


#: How long Ollama keeps a model resident after the last request.
#:
#: Ollama's own default is 5 minutes. On a 4 GB card that is actively harmful:
#: the model is unloaded during a normal pause and the next question re-pays
#: the full load (measured 5.2-11.4 s on this host, RTX 2050). Keeping it warm
#: is exactly what a voice assistant wants, because turns arrive minutes apart.
#:
#: How long a model stays loaded after a call. Ollama defaults to 5 minutes;
#: 30 keeps the user's model warm between requests instead of paying a 13-21 s
#: reload each time (measured on the reference laptop).
#:
#: Override with ``JARVIS_OLLAMA_KEEP_ALIVE``. Accepts an Ollama duration
#: string (``"30m"``, ``"2h"``) or ``0``/``""`` to unload immediately.
_DEFAULT_KEEP_ALIVE = "30m"

#: How long a model that is *not* the configured one stays resident when a step
#: legitimately swaps it in. Long enough to serve the rest of a run, short
#: enough that a one-off quality step does not hold the configured model out of
#: VRAM for half an hour afterwards. Override with
#: ``JARVIS_OLLAMA_SWAP_KEEP_ALIVE``.
_SWAP_KEEP_ALIVE = "5m"


def _default_keep_alive() -> str:
    return os.environ.get("JARVIS_OLLAMA_KEEP_ALIVE", _DEFAULT_KEEP_ALIVE)


def _swap_keep_alive() -> str:
    return os.environ.get("JARVIS_OLLAMA_SWAP_KEEP_ALIVE", _SWAP_KEEP_ALIVE)


def _apply_keep_alive(
    payload: Dict[str, Any],
    kwargs: Dict[str, Any],
    *,
    preferred_model: str = "",
) -> None:
    """Set ``keep_alive`` on *payload* unless the caller supplied one.

    ``keep_alive`` is one of the few Ollama fields that is *not* inside
    ``options``, so it has to be added to every request body separately
    (generate, stream, and stream_full each build their own).

    When the caller has named a *preferred* (configured) model, any other model
    in this request is a swap: it gets the shorter keep-alive so it releases
    VRAM back to the preferred model instead of camping there. A model id with
    no tag (``qwen3.5``) matches ``qwen3.5:2b`` on the family prefix, the same
    rule Ollama uses to resolve tags.
    """
    explicit = kwargs.get("keep_alive")
    if explicit is not None:
        payload["keep_alive"] = explicit
        return
    model = str(payload.get("model") or "")
    if preferred_model and model and not _same_model_family(model, preferred_model):
        payload["keep_alive"] = _swap_keep_alive()
        return
    payload["keep_alive"] = _default_keep_alive()


def _same_model_family(left: str, right: str) -> bool:
    """Whether two Ollama ids name the same model file.

    ``qwen3.5`` and ``qwen3.5:latest`` are the same file; ``qwen3.5:2b`` and
    ``qwen3.5:9b`` are not, however similar their prefixes.
    """

    def normalise(model_id: str) -> str:
        text = str(model_id or "").strip().lower()
        return text if ":" in text else f"{text}:latest"

    return normalise(left) == normalise(right)


def _ollama_request_options(
    *,
    temperature: float,
    max_tokens: int,
    kwargs: Dict[str, Any],
    model: str = "",
) -> Dict[str, Any]:
    """Build Ollama ``options`` dict from generate/stream kwargs.

    When the caller does not name ``num_gpu``, the measured profile for *model*
    supplies it. That is the difference between a model running at 33 tok/s and
    at 12 tok/s on the reference laptop, so it must not depend on a caller
    remembering to pass it.
    """
    options: Dict[str, Any] = {
        "temperature": temperature,
        "num_predict": max_tokens,
    }
    if kwargs.get("num_ctx") is not None:
        options["num_ctx"] = int(kwargs["num_ctx"])
    else:
        options["num_ctx"] = _default_num_ctx()
    if kwargs.get("num_gpu") is not None:
        options["num_gpu"] = int(kwargs["num_gpu"])
    else:
        resolved = resolve_num_gpu(model)
        if resolved is not None:
            options["num_gpu"] = resolved
    return options


@EngineRegistry.register("ollama")
class OllamaEngine(AsyncHTTPEngineMixin, InferenceEngine):
    """Ollama backend via its native HTTP API."""

    engine_id = "ollama"

    # Ollama has no context-length overflow signal in its 400 bodies, so the
    # shared ``_raise_stream_http_error`` keeps its default (no
    # ``EngineContextLengthError`` branch, unlike the OpenAI-compat engines).

    _DEFAULT_HOST = "http://localhost:11434"

    def __init__(
        self,
        host: str | None = None,
        *,
        timeout: float = 1800.0,
    ) -> None:
        # Priority: explicit host (from config.toml) > OLLAMA_HOST env var > default
        self._host = normalize_ollama_host(host or "") or ollama_host_from_env(
            self._DEFAULT_HOST
        )
        # Used by the shared async streaming plumbing (AsyncHTTPEngineMixin) so a
        # wedged token read is bounded by ``timeout`` instead of hanging the
        # single event loop for the httpx default.
        self._timeout = timeout
        # Injection seam for tests: an ``httpx.MockTransport`` swapped in here drives
        # the async stream path with no real Ollama server. ``None`` in production so
        # httpx uses its default networking.
        self._async_transport: httpx.AsyncBaseTransport | None = None
        self._client = httpx.Client(base_url=self._host, timeout=timeout)
        # Last stream usage — captured from Ollama's final chunk
        self._last_stream_usage: Dict[str, Any] = {}
        # The model the user configured. Any other model used for one step is a
        # swap and gets the short keep-alive, so it releases VRAM instead of
        # holding the configured model out. Empty means "no preference".
        self._preferred_model = ""

    def prefer_model(self, model_id: str) -> None:
        """Name the model that should stay resident between requests.

        Set by the coordinator for the user's configured model. Purely a
        residency hint: it changes no routing decision and no answer.
        """
        self._preferred_model = str(model_id or "").strip()

    def generate(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        msg_dicts = messages_to_dicts(messages)
        # Ollama expects tool_call arguments as dicts, not JSON strings
        for md in msg_dicts:
            for tc in md.get("tool_calls", []):
                fn = tc.get("function", {})
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        fn["arguments"] = json.loads(args)
                    except (json.JSONDecodeError, TypeError):
                        pass
        payload: Dict[str, Any] = {
            "model": model,
            "messages": msg_dicts,
            "stream": False,
            "options": _ollama_request_options(
                temperature=temperature,
                max_tokens=max_tokens,
                kwargs=kwargs,
                model=model,
            ),
        }
        # Disable extended thinking by default (Qwen3.5 etc.).
        # When enabled, thinking tokens consume the entire budget and
        # the visible content comes back empty.
        if "think" not in kwargs:
            payload["think"] = False
        elif kwargs["think"] is not None:
            payload["think"] = kwargs["think"]
        _apply_keep_alive(payload, kwargs, preferred_model=self._preferred_model)
        # Pass tools if provided
        tools = kwargs.get("tools")
        if tools:
            payload["tools"] = tools

        # Apply structured output / JSON mode
        response_format = kwargs.get("response_format")
        if response_format is not None:
            from openjarvis.engine._stubs import ResponseFormat

            if isinstance(response_format, ResponseFormat):
                payload["format"] = "json"
            elif isinstance(response_format, dict):
                payload["format"] = "json"
        try:
            resp = self._client.post("/api/chat", json=payload)
            if resp.status_code == 400 and tools:
                # Model may not support function calling -- retry without tools
                payload.pop("tools", None)
                resp = self._client.post("/api/chat", json=payload)
            resp.raise_for_status()
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise EngineConnectionError(
                f"Ollama not reachable at {self._host}"
            ) from exc
        except httpx.HTTPStatusError as exc:
            body = exc.response.text[:500] if exc.response else ""
            raise RuntimeError(
                f"Ollama returned {exc.response.status_code}: {body}"
            ) from exc
        data = resp.json()
        # prompt_eval_count = tokens actually evaluated (KV-cache-aware).
        # estimate_prompt_tokens = full prompt size (for cost comparison).
        # We report both so downstream can use the right one:
        #   prompt_tokens        → full size (what cloud would charge)
        #   prompt_tokens_evaluated → actual compute (with KV cache)
        reported_prompt = data.get("prompt_eval_count", 0)
        estimated_prompt = estimate_prompt_tokens(messages)
        prompt_tokens = max(reported_prompt, estimated_prompt)
        prompt_tokens_evaluated = (
            reported_prompt if reported_prompt > 0 else prompt_tokens
        )
        completion_tokens = data.get("eval_count", 0)
        content = data.get("message", {}).get("content", "")
        # Ollama reports its own wall-clock breakdown in nanoseconds. Surface it
        # in ``usage`` so routing can price a *reload* (``load_ms``) and measure a
        # model's real throughput (``decode_ms_per_token``) instead of inferring
        # both from end-to-end latency, which mixes prompt length into the number.
        load_ms = float(data.get("load_duration", 0) or 0) / 1e6
        eval_ms = float(data.get("eval_duration", 0) or 0) / 1e6
        prefill_ms = float(data.get("prompt_eval_duration", 0) or 0) / 1e6
        total_ms = float(data.get("total_duration", 0) or 0) / 1e6
        decode_ms_per_token = (
            round(eval_ms / completion_tokens, 4) if completion_tokens > 0 else 0.0
        )
        result: Dict[str, Any] = {
            "content": content,
            "usage": {
                "prompt_tokens": prompt_tokens,
                "prompt_tokens_evaluated": prompt_tokens_evaluated,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "load_ms": round(load_ms, 3),
                "prefill_ms": round(prefill_ms, 3),
                "decode_ms": round(eval_ms, 3),
                "decode_ms_per_token": decode_ms_per_token,
                "total_ms": round(total_ms, 3),
            },
            "model": data.get("model", model),
            "finish_reason": "stop",
        }
        sink = _USAGE_SINK.get()
        if sink is not None:
            sink.append({**result["usage"], "model": data.get("model", model)})
        # Extract timing from Ollama response (nanoseconds → seconds)
        result["ttft"] = data.get("prompt_eval_duration", 0) / 1e9
        result["engine_timing"] = {
            k: data[k]
            for k in (
                "total_duration",
                "load_duration",
                "prompt_eval_duration",
                "eval_duration",
            )
            if k in data
        }
        # Extract tool calls if present
        raw_tool_calls = data.get("message", {}).get("tool_calls", [])
        if raw_tool_calls:
            tool_calls = []
            for i, tc in enumerate(raw_tool_calls):
                fn = tc.get("function", {})
                raw_args = fn.get("arguments", "{}")
                if _is_control_token_only_args(raw_args):
                    logger.warning(
                        "Dropping Qwen3 control-token tool call %s(%r)",
                        fn.get("name", ""),
                        raw_args,
                    )
                    continue
                tool_calls.append(
                    {
                        "id": tc.get("id", f"call_{i}"),
                        "name": fn.get("name", ""),
                        "arguments": (
                            json.dumps(raw_args)
                            if isinstance(raw_args, dict)
                            else raw_args
                        ),
                    }
                )
            if tool_calls:
                result["tool_calls"] = tool_calls
        return result

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages_to_dicts(messages),
            "stream": True,
            "options": _ollama_request_options(
                temperature=temperature,
                max_tokens=max_tokens,
                kwargs=kwargs,
                model=model,
            ),
        }
        # Mirror generate()'s default: disable extended thinking unless the
        # caller opted in. Qwen3/etc. with thinking on can stall the visible
        # stream for 60+ seconds before any tokens reach the client, which
        # frontends interpret as a "Load failed" timeout.
        if "think" not in kwargs:
            payload["think"] = False
        elif kwargs["think"] is not None:
            payload["think"] = kwargs["think"]
        _apply_keep_alive(payload, kwargs, preferred_model=self._preferred_model)
        # Wall clock from the request to the first visible token, which is what
        # a voice turn's perceived latency is. Ollama's own prompt_eval_duration
        # excludes queueing and connection setup, so it is not the same number.
        stream_started = time.monotonic()
        first_token_ms: Optional[float] = None
        try:
            # ASYNC streaming: ``httpx.AsyncClient`` + ``aiter_lines`` never
            # blocks the event loop between tokens (the previous SYNC
            # ``self._client`` + ``iter_lines`` inside this ``async def`` blocked
            # the single uvicorn worker on every inter-token wait, serializing all
            # concurrent chats and letting one wedged read freeze the whole API).
            # The shared client keeps pooled connections across turns.
            client = self._get_async_client()
            async with client.stream("POST", "/api/chat", json=payload) as resp:
                # ``not is_success`` covers 3xx as well as 4xx/5xx and maps
                # to ``EngineConnectionError`` (matching the OpenAI-compat
                # path) instead of leaking a raw ``httpx.HTTPStatusError``.
                # With redirects off (the default) an unexpected 3xx would
                # otherwise fall through to ``aiter_lines`` and surface as a
                # silent EMPTY stream rather than a clean engine error.
                if not resp.is_success:
                    # Read the (short) error body before touching ``.text``:
                    # a streaming response is otherwise unread.
                    await resp.aread()
                    self._raise_stream_http_error(resp.status_code, resp.text)
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    content = chunk.get("message", {}).get("content", "")
                    if content:
                        if first_token_ms is None:
                            elapsed_ms = (time.monotonic() - stream_started) * 1000.0
                            first_token_ms = elapsed_ms
                        yield content
                    if chunk.get("done", False):
                        reported_prompt = chunk.get("prompt_eval_count", 0)
                        est_prompt = estimate_prompt_tokens(messages)
                        full_prompt = max(reported_prompt, est_prompt)
                        evaluated = (
                            reported_prompt if reported_prompt > 0 else full_prompt
                        )
                        comp = chunk.get("eval_count", 0)
                        eval_ms = float(chunk.get("eval_duration", 0) or 0) / 1e6
                        self._last_stream_usage = {
                            "prompt_tokens": full_prompt,
                            "prompt_tokens_evaluated": evaluated,
                            "completion_tokens": comp,
                            "total_tokens": full_prompt + comp,
                            "load_ms": float(chunk.get("load_duration", 0) or 0)
                            / 1e6,
                            "prefill_ms": float(
                                chunk.get("prompt_eval_duration", 0) or 0
                            )
                            / 1e6,
                            "decode_ms": eval_ms,
                            "decode_ms_per_token": (
                                round(eval_ms / comp, 4) if comp > 0 else 0.0
                            ),
                            "ttft_ms": round(
                                first_token_ms
                                if first_token_ms is not None
                                else (time.monotonic() - stream_started) * 1000.0,
                                3,
                            ),
                        }
                        break
        except STREAM_TRANSPORT_ERRORS as exc:
            # Transport failures (incl. a mid-stream server disconnect) map to a
            # clean error; the set is kept narrow (see STREAM_TRANSPORT_ERRORS)
            # so cancellation still propagates.
            raise EngineConnectionError(
                f"Ollama not reachable at {self._host}"
            ) from exc

    async def stream_full(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator[StreamChunk]:
        """Yield ``StreamChunk``s including tool_calls.

        Unlike the default ``stream_full`` in the base class (which wraps
        ``stream()`` and drops tools), this posts to ``/api/chat`` with
        ``tools`` from kwargs and parses tool_calls out of the streamed
        response. Falls back to a tools-less retry on 400 (mirrors
        ``generate()``'s behaviour for models that don't support tools).
        """
        msg_dicts = messages_to_dicts(messages)
        for md in msg_dicts:
            for tc in md.get("tool_calls", []):
                fn = tc.get("function", {})
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        fn["arguments"] = json.loads(args)
                    except (json.JSONDecodeError, TypeError):
                        pass

        payload: Dict[str, Any] = {
            "model": model,
            "messages": msg_dicts,
            "stream": True,
            "options": _ollama_request_options(
                temperature=temperature,
                max_tokens=max_tokens,
                kwargs=kwargs,
                model=model,
            ),
        }
        if "think" not in kwargs:
            payload["think"] = False
        elif kwargs["think"] is not None:
            payload["think"] = kwargs["think"]
        _apply_keep_alive(payload, kwargs, preferred_model=self._preferred_model)

        tools = kwargs.get("tools")
        if tools:
            payload["tools"] = tools

        async for chunk in self._run_stream(
            payload, messages, retry_without_tools=bool(tools)
        ):
            yield chunk

    async def _run_stream(
        self,
        payload: Dict[str, Any],
        messages: Sequence[Message],
        *,
        retry_without_tools: bool,
    ) -> AsyncIterator[StreamChunk]:
        """Execute the streaming request and yield parsed StreamChunks."""
        try:
            # ASYNC streaming (see ``stream``): shared ``AsyncClient`` +
            # ``aiter_lines`` so rich streaming never stalls the event loop and
            # honours ``timeout``.
            client = self._get_async_client()
            async with client.stream("POST", "/api/chat", json=payload) as resp:
                if resp.status_code == 400 and retry_without_tools:
                    # Model doesn't support tools — retry without them.
                    # PRESERVED: this specific 400 path must still trigger the
                    # tools-less retry; only OTHER non-2xx responses map to
                    # EngineConnectionError below.
                    payload.pop("tools", None)
                    async for c in self._run_stream(
                        payload, messages, retry_without_tools=False
                    ):
                        yield c
                    return
                # ``not is_success`` covers 3xx as well as 4xx/5xx and maps
                # to ``EngineConnectionError`` (matching the OpenAI-compat
                # path) instead of leaking a raw ``httpx.HTTPStatusError``.
                # With redirects off (the default) an unexpected 3xx would
                # otherwise fall through to ``aiter_lines`` and surface as a
                # silent EMPTY stream rather than a clean engine error.
                if not resp.is_success:
                    await resp.aread()
                    self._raise_stream_http_error(resp.status_code, resp.text)

                finish_reason: str | None = None
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    message = chunk.get("message", {}) or {}
                    content = message.get("content", "")
                    raw_tool_calls = message.get("tool_calls") or []

                    if content:
                        yield StreamChunk(content=content)

                    if raw_tool_calls:
                        # Ollama emits fully-formed tool_calls in a single
                        # chunk (not fragmented). Convert to the
                        # OpenAI-delta fragment shape that agent_manager_routes
                        # expects in _merge_tool_call_fragments.
                        fragments: List[Dict[str, Any]] = []
                        for tc in raw_tool_calls:
                            fn = tc.get("function", {}) or {}
                            raw_args = fn.get("arguments", "{}")
                            if _is_control_token_only_args(raw_args):
                                logger.warning(
                                    "Dropping Qwen3 control-token tool call %s(%r)",
                                    fn.get("name", ""),
                                    raw_args,
                                )
                                continue
                            args_str = (
                                json.dumps(raw_args)
                                if isinstance(raw_args, dict)
                                else str(raw_args)
                            )
                            i = len(fragments)
                            fragments.append(
                                {
                                    "index": i,
                                    "id": tc.get("id", f"call_{i}"),
                                    "type": "function",
                                    "function": {
                                        "name": fn.get("name", ""),
                                        "arguments": args_str,
                                    },
                                }
                            )
                        if fragments:
                            yield StreamChunk(tool_calls=fragments)
                            finish_reason = "tool_calls"

                    if chunk.get("done", False):
                        reported_prompt = chunk.get("prompt_eval_count", 0)
                        est_prompt = estimate_prompt_tokens(messages)
                        full_prompt = max(reported_prompt, est_prompt)
                        evaluated = (
                            reported_prompt if reported_prompt > 0 else full_prompt
                        )
                        comp = chunk.get("eval_count", 0)
                        eval_ms = float(chunk.get("eval_duration", 0) or 0) / 1e6
                        self._last_stream_usage = {
                            "prompt_tokens": full_prompt,
                            "prompt_tokens_evaluated": evaluated,
                            "completion_tokens": comp,
                            "total_tokens": full_prompt + comp,
                            "load_ms": float(chunk.get("load_duration", 0) or 0)
                            / 1e6,
                            "prefill_ms": float(
                                chunk.get("prompt_eval_duration", 0) or 0
                            )
                            / 1e6,
                            "decode_ms": eval_ms,
                            "decode_ms_per_token": (
                                round(eval_ms / comp, 4) if comp > 0 else 0.0
                            ),
                        }
                        if finish_reason is None:
                            finish_reason = chunk.get("done_reason") or "stop"
                        yield StreamChunk(
                            finish_reason=finish_reason,
                            usage=dict(self._last_stream_usage),
                        )
                        break
        except STREAM_TRANSPORT_ERRORS as exc:
            # See ``stream``: transport failures (incl. a mid-stream server
            # disconnect) map to a clean error; the set is kept narrow so
            # cancellation still propagates.
            raise EngineConnectionError(
                f"Ollama not reachable at {self._host}"
            ) from exc

    def list_models(self) -> List[str]:
        try:
            resp = self._client.get("/api/tags")
            resp.raise_for_status()
        except (
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.HTTPStatusError,
        ) as exc:
            logger.warning(
                "Failed to list models from Ollama at %s: %s",
                self._host,
                exc,
            )
            return []
        data = resp.json()
        return [m["name"] for m in data.get("models", [])]

    def health(self) -> bool:
        try:
            resp = self._client.get("/api/tags", timeout=2.0)
            return resp.status_code == 200
        except Exception as exc:
            logger.debug("Ollama health check failed at %s: %s", self._host, exc)
            return False

    def close(self) -> None:
        self._client.close()
        self._close_async_client()


__all__ = ["OllamaEngine"]
