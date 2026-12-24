"""Engine discovery — probe running engines and aggregate available models."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from openjarvis.core.config import JarvisConfig
from openjarvis.core.registry import EngineRegistry
from openjarvis.engine._base import InferenceEngine

logger = logging.getLogger(__name__)

# Map registry keys to config host attribute (None = no host arg)
_HOST_MAP: Dict[str, str | None] = {
    "ollama": "ollama_host",
    "vllm": "vllm_host",
    "llamacpp": "llamacpp_host",
    "sglang": "sglang_host",
    "mlx": "mlx_host",
    "lmstudio": "lmstudio_host",
    "exo": "exo_host",
    "nexa": "nexa_host",
    "uzu": "uzu_host",
    "apple_fm": "apple_fm_host",
    "lemonade": "lemonade_host",
    "cloud": None,
    "litellm": None,
    "gemma_cpp": None,
    # In-process: drives the Apple FM SDK directly, so there is no host.
    "afm": None,
}


def _make_engine(key: str, config: JarvisConfig) -> InferenceEngine:
    """Instantiate a registered engine with the appropriate config host."""
    cls = EngineRegistry.get(key)

    # LiteLLM cannot enumerate every model supported by every provider.  Its
    # list_models() contract therefore advertises the configured default
    # model, which must be supplied when discovery constructs the engine.
    if key == "litellm":
        return cls(default_model=config.intelligence.default_model or None)

    # gemma_cpp: pass config fields instead of host
    if key == "gemma_cpp":
        cfg = config.engine.gemma_cpp
        return cls(
            model_path=cfg.model_path or None,
            tokenizer_path=cfg.tokenizer_path or None,
            model_type=cfg.model_type or None,
            num_threads=cfg.num_threads,
        )

    # afm: in-process engine, configured by behaviour rather than a host
    if key == "afm":
        cfg = config.engine.afm
        return cls(
            instructions=cfg.instructions,
            use_case=cfg.use_case,
            guardrails=cfg.guardrails,
            sampling=cfg.sampling,
        )

    host_attr = _HOST_MAP.get(key)
    if host_attr is not None:
        host = getattr(config.engine, host_attr, None)
        if host:
            return cls(host=host)
    return cls()


def _maybe_register_mining_sidecar_engine() -> None:
    """If a mining sidecar exists with a ``vllm_endpoint``, register a derived
    vLLM engine class pointing at it.  Idempotent.  Quiet on error.

    The trigger is the *shape* of the sidecar (presence of ``vllm_endpoint``),
    not the value of its ``provider`` field — this leaves room for future
    non-engine-replacing providers (e.g., a hypothetical cpu-pearl) whose
    sidecars don't include ``vllm_endpoint``.
    """
    try:
        from openjarvis.mining import Sidecar
        from openjarvis.mining._constants import SIDECAR_PATH
    except ImportError:
        return

    if EngineRegistry.contains("vllm-pearl-mining"):
        return  # idempotent

    payload = Sidecar.read(SIDECAR_PATH)
    if payload is None:
        return

    endpoint = payload.get("vllm_endpoint")
    model = payload.get("model")
    if not endpoint or not model:
        return  # data-driven gate: no vllm_endpoint → don't register

    from openjarvis.engine._openai_compat import _OpenAICompatibleEngine

    # Strip a trailing "/v1" path segment so _default_host is the bare
    # base URL and _api_prefix="/v1" combines correctly in request paths.
    api_prefix = "/v1"
    base_url = endpoint.rstrip("/")
    if base_url.endswith(api_prefix):
        base_url = base_url[: -len(api_prefix)]

    _cls = type(
        "VllmPearlMiningEngine",
        (_OpenAICompatibleEngine,),
        {
            "engine_id": "vllm-pearl-mining",
            "_default_host": base_url,
            "_api_prefix": api_prefix,
        },
    )
    EngineRegistry.register_value("vllm-pearl-mining", _cls)


def discover_engines(config: JarvisConfig) -> List[Tuple[str, InferenceEngine]]:
    """Probe registered engines and return ``[(key, instance)]`` for healthy ones.

    Results are sorted with the config default engine first.
    """
    _maybe_register_mining_sidecar_engine()

    # Probe engines concurrently: each health() does a blocking network
    # check with its own timeout, so a serial loop costs the SUM of all
    # probe timeouts (dead localhost ports especially). Running them in
    # threads collapses that to roughly the slowest single probe. The
    # healthy.sort() below normalizes order, so completion order is
    # irrelevant and the result is identical to the serial version (#263).
    keys = list(EngineRegistry.keys())

    def _probe(key: str) -> Tuple[str, InferenceEngine] | None:
        try:
            engine = _make_engine(key, config)
            if engine.health():
                return (key, engine)
        except Exception as exc:
            logger.debug("Engine %r failed during discovery: %s", key, exc)
        return None

    healthy: List[Tuple[str, InferenceEngine]] = []
    if keys:
        with ThreadPoolExecutor(max_workers=len(keys)) as pool:
            for result in pool.map(_probe, keys):
                if result is not None:
                    healthy.append(result)

    default_key = config.engine.default

    def sort_key(item: Tuple[str, Any]) -> Tuple[int, str]:
        return (0 if item[0] == default_key else 1, item[0])

    healthy.sort(key=sort_key)
    return healthy


def discover_models(
    engines: List[Tuple[str, InferenceEngine]],
) -> Dict[str, List[str]]:
    """Call ``list_models()`` on each engine and return a dict."""
    result: Dict[str, List[str]] = {}
    for key, engine in engines:
        try:
            result[key] = engine.list_models()
        except Exception as exc:
            logger.debug("Failed to list models for engine %r: %s", key, exc)
            result[key] = []
    return result


@dataclass(frozen=True)
class EngineResolution:
    """Result of engine selection, including why selection failed.

    ``reason`` is ``None`` on success and a user-facing sentence otherwise.
    Callers that want to explain a failure (the CLI does) should use
    :func:`resolve_engine` instead of the tuple-returning :func:`get_engine`.
    """

    key: str | None
    engine: InferenceEngine | None
    reason: str | None

    @classmethod
    def coerce(cls, value: "EngineResolution | tuple | None") -> "EngineResolution":
        """Normalise a selection result into an :class:`EngineResolution`.

        Accepts the legacy ``(key, engine)`` tuple and ``None``. Integration
        code and existing test doubles still patch the pre-1.0 ``get_engine``
        seam with that shape, so callers that want ``.reason`` can sit on top
        of either without breaking them.
        """
        if isinstance(value, cls):
            return value
        if value is None:
            return cls(None, None, None)
        if isinstance(value, tuple) and len(value) == 2:
            key, engine = value
            return cls(key, engine, None)
        raise TypeError(f"cannot interpret {value!r} as an engine resolution")

    @property
    def resolved(self) -> bool:
        """Whether an engine was selected."""
        return self.engine is not None

    def as_tuple(self) -> Tuple[str, InferenceEngine] | None:
        """Return the legacy ``(key, engine)`` shape, or ``None``."""
        if self.key is None or self.engine is None:
            return None
        return (self.key, self.engine)


def resolve_engine(
    config: JarvisConfig,
    engine_key: str | None = None,
    model: str | None = None,
) -> EngineResolution:
    """Select an engine without ever crossing the local/cloud boundary implicitly.

    An explicit ``engine_key`` is authoritative: it is honoured even when it
    names a cloud engine, and it is never silently substituted. A configured
    default engine is likewise authoritative in the sense that its local/cloud
    class is the class an implicit fallback must stay inside.

    The security property this function exists for: if the default engine is
    local, an implicit fallback may only choose another **local** engine. The
    previous implementation preferred a same-class candidate but then fell back
    to ``candidates[0]`` when none existed, so a momentary Ollama restart could
    route the user's prompt to a hosted NVIDIA/OpenAI endpoint. Sending data
    off-machine is a consent decision, never a recovery strategy, so the
    fallback now fails closed and reports why.

    An unknown or unconfigured default (no key, or a key that is not
    registered) is treated as local — the project's local-first default.

    When *model* is given, an engine is selected only if it can actually serve
    that model (``engine.can_serve(model)``). This stops a healthy engine from
    being chosen for a model whose provider client is missing (see #532).
    """

    def _usable(engine: InferenceEngine) -> bool:
        return engine.health() and (model is None or engine.can_serve(model))

    if engine_key:
        if not EngineRegistry.contains(engine_key):
            reason = f"Engine {engine_key!r} is not registered."
            logger.warning("%s", reason)
            return EngineResolution(None, None, reason)
        try:
            engine = _make_engine(engine_key, config)
            if _usable(engine):
                return EngineResolution(engine_key, engine, None)
        except Exception as exc:
            logger.debug("Engine %r health check failed: %s", engine_key, exc)
        reason = (
            f"Requested engine {engine_key!r} is unavailable"
            f"{f' for model {model!r}' if model else ''}; no substitute was selected."
        )
        logger.warning("%s", reason)
        return EngineResolution(None, None, reason)

    default_key = config.engine.default
    default_is_cloud: bool | None = None
    if default_key and EngineRegistry.contains(default_key):
        default_cls = EngineRegistry.get(default_key)
        default_is_cloud = bool(getattr(default_cls, "is_cloud", False))
        try:
            engine = _make_engine(default_key, config)
            default_is_cloud = bool(getattr(engine, "is_cloud", default_is_cloud))
            if _usable(engine):
                return EngineResolution(default_key, engine, None)
        except Exception as exc:
            logger.debug("Engine %r health check failed: %s", default_key, exc)

    # Unknown default class means local: never assume cloud is acceptable.
    target_is_cloud = bool(default_is_cloud) if default_is_cloud is not None else False
    target_label = "cloud" if target_is_cloud else "local"

    same_class: List[Tuple[str, InferenceEngine]] = []
    crossed: List[Tuple[str, InferenceEngine]] = []
    for key, engine in discover_engines(config):
        if key == default_key:
            continue
        if model is not None and not engine.can_serve(model):
            continue
        bucket = (
            same_class
            if bool(getattr(engine, "is_cloud", False)) == target_is_cloud
            else crossed
        )
        bucket.append((key, engine))

    if same_class:
        chosen = same_class[0]
        logger.warning(
            "Default engine %r is unavailable; using %r", default_key, chosen[0]
        )
        return EngineResolution(chosen[0], chosen[1], None)

    if crossed:
        names = ", ".join(repr(key) for key, _ in crossed)
        reason = (
            f"Default engine {default_key!r} is unavailable and no {target_label} "
            f"engine can serve this request; refusing to fall back to {names} "
            "across the local/cloud boundary."
        )
    elif default_key:
        reason = (
            f"Default engine {default_key!r} is unavailable and no other "
            f"{target_label} engine is healthy."
        )
    else:
        reason = (
            "No default inference engine is configured and no healthy "
            f"{target_label} engine was found."
        )
    logger.warning("%s", reason)
    return EngineResolution(None, None, reason)


def get_engine(
    config: JarvisConfig,
    engine_key: str | None = None,
    model: str | None = None,
) -> Tuple[str, InferenceEngine] | None:
    """Return ``(key, engine)`` or ``None``.

    Backward-compatible wrapper around :func:`resolve_engine`; use that
    function when the refusal reason matters.
    """
    return resolve_engine(config, engine_key, model).as_tuple()


__all__ = [
    "EngineResolution",
    "discover_engines",
    "discover_models",
    "get_engine",
    "resolve_engine",
]
