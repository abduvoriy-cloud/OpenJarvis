"""Model capability metadata for JARVIS orchestration.

The router must never guess what a model can do.  This module builds
:class:`ModelCapabilities` from evidence, in order of trust:

1. **Live engine introspection** -- Ollama exposes ``/api/show`` with a
   ``capabilities`` list (``completion``, ``tools``, ``thinking``, ``vision``)
   and the model's real context length.  This is the strongest evidence and it
   is used whenever the active engine is a loopback Ollama server.
2. **Installed catalog metadata** -- a :class:`~openjarvis.core.types.ModelSpec`
   from ``ModelRegistry`` (parameter count, context length, explicit
   ``capabilities`` metadata).
3. **Unknown** -- every unproven flag stays ``None``.  ``None`` means "no
   evidence", which the router treats as a failed requirement rather than
   assuming support.

Nothing here performs network egress beyond the loopback engine host, and no
capability is ever invented.
"""

from __future__ import annotations

import inspect
import logging
import threading
from dataclasses import dataclass, field
from typing import (
    Any,
    Dict,
    Iterable,
    Iterator,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

#: Engines that run models on this machine.  Everything else is treated as a
#: remote/cloud provider for routing purposes.
LOCAL_ENGINE_KEYS = frozenset(
    {
        "ollama",
        "vllm",
        "sglang",
        "llamacpp",
        "gemma_cpp",
        "mlx",
        "lmstudio",
        "exo",
        "nexa",
        "uzu",
        "apple_fm",
        "lemonade",
    }
)

#: Engines that imply the request leaves the machine.
CLOUD_ENGINE_KEYS = frozenset(
    {"cloud", "litellm", "nim", "openai", "anthropic", "gemini", "google", "openrouter", "groq"}
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})

_PROBE_TIMEOUT_S = 3.0
_cache: Dict[Tuple[str, str], "ModelCapabilities"] = {}
_cache_lock = threading.Lock()


def is_local_engine(engine_key: str) -> bool:
    """Return True only for engines known to execute on this machine."""
    key = (engine_key or "").strip().lower()
    if key in LOCAL_ENGINE_KEYS:
        return True
    if key in CLOUD_ENGINE_KEYS:
        return False
    # Unknown engine: refuse to call it local.
    return False


@dataclass(frozen=True, slots=True)
class ModelCapabilities:
    """Evidence-backed description of one model on one engine."""

    model_id: str
    engine_key: str = ""
    local: bool = True
    context_length: Optional[int] = None
    parameter_count_b: Optional[float] = None
    supports_tools: Optional[bool] = None
    supports_vision: Optional[bool] = None
    supports_thinking: Optional[bool] = None
    #: Whether the engine reports this model can serve chat/completion.
    #: ``False`` for embedding-only models such as ``nomic-embed-text``;
    #: ``None`` when the engine offered no capability evidence.
    supports_chat: Optional[bool] = None
    source: str = "unknown"
    notes: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def known(self) -> bool:
        return self.source != "unknown"

    def can_chat(self) -> bool:
        """Whether this model is eligible for chat/completion routing.

        Explicit engine evidence wins. When evidence is missing, a model
        whose name clearly marks it as an embedding model is still excluded
        so a downed probe cannot route chat to ``nomic-embed-text``.
        """
        if self.supports_chat is not None:
            return self.supports_chat
        return not is_embedding_model_name(self.model_id)

    def supports_requirement(
        self,
        *,
        needs_chat: bool = False,
        needs_tools: bool = False,
        needs_vision: bool = False,
        min_context: Optional[int] = None,
    ) -> Tuple[bool, List[str]]:
        """Fail-closed requirement check.  Returns ``(ok, reasons)``."""
        reasons: List[str] = []
        if needs_chat:
            if not self.can_chat():
                reason = (
                    "chat: engine says unsupported"
                    if self.supports_chat is False
                    else "chat: embedding-only model name"
                )
                reasons.append(reason)
                return False, reasons
            if self.supports_chat is True:
                reasons.append("chat: declared by engine")
            else:
                # Engines that do not report capability metadata stay
                # eligible for plain chat; only explicit evidence or a
                # clear embedding name excludes a candidate.
                reasons.append("chat: no capability evidence")
        if needs_tools:
            if self.supports_tools is True:
                reasons.append("tools: declared by engine")
            elif self.supports_tools is False:
                reasons.append("tools: engine says unsupported")
                return False, reasons
            else:
                reasons.append("tools: no capability evidence")
                return False, reasons
        if needs_vision:
            if self.supports_vision is True:
                reasons.append("vision: declared by engine")
            elif self.supports_vision is False:
                reasons.append("vision: engine says unsupported")
                return False, reasons
            else:
                reasons.append("vision: no capability evidence")
                return False, reasons
        if min_context is not None:
            if self.context_length is None:
                reasons.append(f"context: unknown, need >= {min_context}")
                return False, reasons
            if self.context_length < min_context:
                reasons.append(
                    f"context: {self.context_length} < required {min_context}"
                )
                return False, reasons
            reasons.append(f"context: {self.context_length} >= {min_context}")
        return True, reasons

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model_id": self.model_id,
            "engine": self.engine_key,
            "local": self.local,
            "context_length": self.context_length,
            "parameter_count_b": self.parameter_count_b,
            "supports_tools": self.supports_tools,
            "supports_vision": self.supports_vision,
            "supports_thinking": self.supports_thinking,
            "supports_chat": self.supports_chat,
            "source": self.source,
            "notes": list(self.notes),
        }


#: Wrapper attributes that hold the real engine. InstrumentedEngine keeps its
#: delegate at ``_inner``; GuardrailsEngine keeps it at ``_engine``.
_ENGINE_WRAPPER_ATTRS = ("_inner", "_engine")


def engine_wrapper_chain(engine: Any) -> Iterator[Any]:
    """Yield *engine* and each supported wrapper delegate, outermost first.

    Only attribute reads happen here. Callers must keep using the outermost
    wrapper for inference so telemetry and security scanning stay in the path;
    this traversal is for read-only facts such as endpoint discovery and
    capability probing. Cycles and self-references stop the walk.
    """
    current = engine
    seen: set[int] = set()
    missing = object()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        wrapped = None
        for attr in _ENGINE_WRAPPER_ATTRS:
            # Only follow attributes that actually exist on the object. A
            # dynamic proxy (for example unittest.mock.MagicMock) invents a
            # new child object for every unknown attribute read, which would
            # otherwise turn this traversal into an unbounded chain.
            if inspect.getattr_static(current, attr, missing) is missing:
                continue
            candidate = getattr(current, attr, None)
            if candidate is not None and candidate is not current:
                wrapped = candidate
                break
        current = wrapped


def unwrap_engine(engine: Any) -> Any:
    """Return the innermost delegate behind supported engine wrappers."""
    innermost = engine
    for innermost in engine_wrapper_chain(engine):
        pass
    return innermost


def _engine_base_url(engine: Any) -> Optional[str]:
    for current in engine_wrapper_chain(engine):
        for attr in ("_host", "base_url", "host", "_base_url"):
            value = getattr(current, attr, None)
            if isinstance(value, str) and value:
                return value.rstrip("/")
    return None


def _is_loopback(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return False
    if host in _LOOPBACK_HOSTS:
        return True
    return host.startswith("127.")


def probe_ollama_show(model_id: str, base_url: str) -> Optional[Dict[str, Any]]:
    """Ask a loopback Ollama server what *model_id* can do.

    Returns ``None`` (never raises, never guesses) when the probe is
    unavailable.  Remote hosts are refused outright.
    """
    if not base_url or not _is_loopback(base_url):
        return None
    try:
        import httpx

        with httpx.Client(base_url=base_url, timeout=_PROBE_TIMEOUT_S) as client:
            response = client.post("/api/show", json={"model": model_id})
            if response.status_code != 200:
                return None
            payload = response.json()
    except Exception as exc:  # noqa: BLE001 - probing is best effort
        logger.debug("Ollama capability probe failed for %s: %s", model_id, exc)
        return None
    if not isinstance(payload, Mapping):
        return None
    return dict(payload)


def _context_from_model_info(payload: Mapping[str, Any]) -> Optional[int]:
    info = payload.get("model_info")
    if not isinstance(info, Mapping):
        return None
    for key, value in info.items():
        if not isinstance(key, str) or not key.endswith(".context_length"):
            continue
        if isinstance(value, int) and value > 0:
            return value
    return None


def _parameter_count_from_label(label: Any) -> Optional[float]:
    """Parse Ollama's ``details.parameter_size`` (``"2.0B"``, ``"7B"``)."""
    if not isinstance(label, str) or not label:
        return None
    text = label.strip().lower()
    multiplier = 1.0
    if text.endswith("b"):
        text = text[:-1]
    elif text.endswith("m"):
        text = text[:-1]
        multiplier = 0.001
    elif text.endswith("t"):
        text = text[:-1]
        multiplier = 1000.0
    try:
        value = float(text)
    except ValueError:
        return None
    if value <= 0:
        return None
    return round(value * multiplier, 3)


def _normalise_capability_names(values: Iterable[Any]) -> Tuple[str, ...]:
    names: List[str] = []
    for value in values:
        if isinstance(value, str) and value.strip():
            names.append(value.strip().lower())
    return tuple(names)


def is_embedding_model_name(model_id: str) -> bool:
    """True when a model id clearly names an embedding model.

    Only used as a conservative fallback when an engine offers no
    capability metadata; explicit ``supports_chat`` evidence always wins.
    """
    name = str(model_id or "").strip().lower()
    if not name:
        return False
    base = name.split(":", 1)[0].rsplit("/", 1)[-1]
    return "embed" in base


def _chat_capability(caps: Tuple[str, ...]) -> Optional[bool]:
    """Infer chat/completion support from engine-reported capabilities.

    Ollama reports ``capabilities: ["completion", ...]`` for chat models
    and ``["embedding"]`` for embedding-only models.  Any capability list
    without ``completion``/``chat`` is treated as unknown unless it
    explicitly advertises ``embedding`` (then it is not a chat model).
    """
    if not caps:
        return None
    if "completion" in caps or "chat" in caps:
        return True
    if "embedding" in caps or "embed" in caps:
        return False
    return None


def _from_probe(
    model_id: str,
    engine_key: str,
    payload: Mapping[str, Any],
    spec: Any,
) -> ModelCapabilities:
    raw_caps = payload.get("capabilities")
    caps = _normalise_capability_names(raw_caps if isinstance(raw_caps, Sequence) else ())
    notes: List[str] = [f"ollama capabilities: {', '.join(caps) or 'none reported'}"]
    details = payload.get("details")
    details = details if isinstance(details, Mapping) else {}
    context_length = _context_from_model_info(payload)
    if context_length is None and spec is not None:
        context_length = getattr(spec, "context_length", None)
    parameter_count = _parameter_count_from_label(details.get("parameter_size"))
    if parameter_count is None and spec is not None:
        parameter_count = getattr(spec, "parameter_count_b", None)
    return ModelCapabilities(
        model_id=model_id,
        engine_key=engine_key,
        local=is_local_engine(engine_key),
        context_length=context_length,
        parameter_count_b=parameter_count,
        supports_tools=("tools" in caps) if caps else None,
        supports_vision=("vision" in caps) if caps else None,
        supports_thinking=("thinking" in caps) if caps else None,
        supports_chat=_chat_capability(caps),
        source="ollama:/api/show",
        notes=tuple(notes),
    )


def _catalog_spec(model_id: str) -> Any:
    try:
        from openjarvis.core.registry import ModelRegistry

        if ModelRegistry.contains(model_id):
            return ModelRegistry.get(model_id)
    except Exception:  # noqa: BLE001 - catalog is optional metadata
        logger.debug("Model catalog unavailable for %s", model_id, exc_info=True)
    return None


def _from_catalog(model_id: str, engine_key: str, spec: Any) -> ModelCapabilities:
    metadata = getattr(spec, "metadata", None)
    metadata = metadata if isinstance(metadata, Mapping) else {}
    declared = metadata.get("capabilities")
    caps = _normalise_capability_names(
        declared if isinstance(declared, Sequence) else ()
    )
    notes: List[str] = []
    if caps:
        notes.append(f"catalog capabilities: {', '.join(caps)}")
    return ModelCapabilities(
        model_id=model_id,
        engine_key=engine_key,
        local=is_local_engine(engine_key),
        context_length=getattr(spec, "context_length", None),
        parameter_count_b=getattr(spec, "parameter_count_b", None),
        supports_tools=("tools" in caps) if caps else None,
        supports_vision=("vision" in caps) if caps else None,
        supports_thinking=("thinking" in caps) if caps else None,
        supports_chat=_chat_capability(caps),
        source="catalog",
        notes=tuple(notes),
    )


def describe(
    model_id: str,
    *,
    engine_key: str = "",
    engine: Any = None,
    cache: bool = True,
) -> ModelCapabilities:
    """Describe *model_id* using the strongest available evidence."""
    model_id = str(model_id or "").strip()
    engine_key = str(engine_key or "").strip().lower()
    if not model_id:
        return ModelCapabilities(model_id="", engine_key=engine_key, local=False)
    key = (engine_key, model_id)
    if cache:
        with _cache_lock:
            cached = _cache.get(key)
        if cached is not None:
            return cached
    spec = _catalog_spec(model_id)
    result: Optional[ModelCapabilities] = None
    if engine_key == "ollama":
        base_url = _engine_base_url(engine) if engine is not None else None
        if base_url is None:
            base_url = "http://127.0.0.1:11434"
        payload = probe_ollama_show(model_id, base_url)
        if payload is not None:
            result = _from_probe(model_id, engine_key, payload, spec)
    if result is None and spec is not None:
        result = _from_catalog(model_id, engine_key, spec)
    if result is None:
        result = ModelCapabilities(
            model_id=model_id,
            engine_key=engine_key,
            local=is_local_engine(engine_key),
            source="unknown",
            notes=("no engine capability evidence",),
        )
    if cache:
        with _cache_lock:
            _cache[key] = result
    return result


def available_models(engine: Any, engine_key: str = "") -> List[ModelCapabilities]:
    """Describe every model the *engine* actually lists.  Never fabricates."""
    if engine is None:
        return []
    try:
        listed = list(engine.list_models())
    except Exception as exc:  # noqa: BLE001 - engine may be down
        logger.debug("list_models failed for %s: %s", engine_key, exc)
        return []
    out: List[ModelCapabilities] = []
    seen = set()
    for model_id in listed:
        if not isinstance(model_id, str) or not model_id or model_id in seen:
            continue
        seen.add(model_id)
        out.append(describe(model_id, engine_key=engine_key, engine=engine))
    return out


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


__all__ = [
    "CLOUD_ENGINE_KEYS",
    "LOCAL_ENGINE_KEYS",
    "ModelCapabilities",
    "available_models",
    "clear_cache",
    "describe",
    "engine_wrapper_chain",
    "is_local_engine",
    "probe_ollama_show",
    "unwrap_engine",
]
