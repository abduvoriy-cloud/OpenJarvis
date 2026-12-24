"""Decorator-based registry for runtime discovery of pluggable components.

Adapted from IPW's ``src/ipw/core/registry.py``.  Each typed subclass gets its
own isolated storage so registrations in one registry never leak into another.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any, Callable, Dict, Generic, Tuple, Type, TypeVar

if TYPE_CHECKING:
    from openjarvis.agents._stubs import BaseAgent
    from openjarvis.engine._stubs import InferenceEngine
    from openjarvis.memory.store import FactStore
    from openjarvis.tools.storage._stubs import MemoryBackend

T = TypeVar("T")


class RegistryBase(Generic[T]):
    """Generic registry base class with class-specific entry isolation."""

    @classmethod
    def _entries(cls) -> Dict[str, T]:
        attr_name = f"_registry_entries_{cls.__name__}"
        storage = getattr(cls, attr_name, None)
        if storage is None:
            storage: Dict[str, T] = {}
            setattr(cls, attr_name, storage)
        return storage

    @classmethod
    def register(cls, key: str) -> Callable[[T], T]:
        """Decorator that registers *entry* under *key*."""

        def decorator(entry: T) -> T:
            entries = cls._entries()
            if key in entries:
                raise ValueError(f"{cls.__name__} already has an entry for '{key}'")
            entries[key] = entry
            return entry

        return decorator

    @classmethod
    def register_value(cls, key: str, value: T) -> T:
        """Imperatively register a *value* under *key*."""
        entries = cls._entries()
        if key in entries:
            raise ValueError(f"{cls.__name__} already has an entry for '{key}'")
        entries[key] = value
        return value

    @classmethod
    def get(cls, key: str) -> T:
        """Retrieve the entry for *key*, raising ``KeyError`` if missing."""
        try:
            return cls._entries()[key]
        except KeyError as exc:
            raise KeyError(
                f"{cls.__name__} does not have an entry for '{key}'"
            ) from exc

    @classmethod
    def create(cls, key: str, *args: Any, **kwargs: Any) -> Any:
        """Look up *key* and instantiate it with the given arguments."""
        entry = cls.get(key)
        if not callable(entry):
            raise TypeError(
                f"{cls.__name__} entry '{key}' is not callable"
                " and cannot be instantiated"
            )
        return entry(*args, **kwargs)

    @classmethod
    def items(cls) -> Tuple[Tuple[str, T], ...]:
        """Return all ``(key, entry)`` pairs as a tuple."""
        return tuple(cls._entries().items())

    @classmethod
    def keys(cls) -> Tuple[str, ...]:
        """Return all registered keys as a tuple."""
        return tuple(cls._entries().keys())

    @classmethod
    def contains(cls, key: str) -> bool:
        """Check whether *key* is registered."""
        return key in cls._entries()

    @classmethod
    def clear(cls) -> None:
        """Remove all entries (useful in tests)."""
        cls._entries().clear()


def _local_classes(module: Any) -> Dict[str, type]:
    """Classes defined by *module* itself (not imported into it)."""
    return {
        name: value
        for name, value in vars(module).items()
        if isinstance(value, type)
        and getattr(value, "__module__", None) == module.__name__
    }


def _registry_entry_dicts() -> list[Dict[str, Any]]:
    """The live entry dicts of every instantiated registry."""
    found: list[Dict[str, Any]] = []
    seen: set[type] = set()
    stack = list(RegistryBase.__subclasses__())
    while stack:
        cls = stack.pop()
        if cls in seen:
            continue
        seen.add(cls)
        stack.extend(cls.__subclasses__())
        storage = getattr(cls, f"_registry_entries_{cls.__name__}", None)
        if isinstance(storage, dict):
            found.append(storage)
    return found


def _restore_class_identity(module: Any, old_classes: Dict[str, type]) -> None:
    """Keep the pre-reload class objects in *module* and in registries."""
    replacements: Dict[int, type] = {}
    for name, old_cls in old_classes.items():
        new_cls = vars(module).get(name)
        if isinstance(new_cls, type) and new_cls is not old_cls:
            replacements[id(new_cls)] = old_cls
            setattr(module, name, old_cls)
    if not replacements:
        return
    # A module-level singleton created by the reload (e.g. a lazily started
    # process-global session) is still an instance of the recreated class.
    # Rebind it to the original class so methods patched or imported elsewhere
    # keep applying to the instance the module actually uses.
    for value in list(vars(module).values()):
        new_cls = type(value)
        old_cls = replacements.get(id(new_cls))
        if old_cls is not None and new_cls is not old_cls:
            try:
                value.__class__ = old_cls
            except TypeError:
                pass
    for entries in _registry_entry_dicts():
        for key, value in list(entries.items()):
            old_cls = replacements.get(id(value))
            if old_cls is not None:
                entries[key] = old_cls


def reload_preserving_identity(module: Any) -> None:
    """Reload *module* without replacing its existing class objects.

    Re-running a module that carries ``@Registry.register`` decorators is the
    only way to repopulate a cleared registry, but a plain ``importlib.reload``
    also recreates every class defined in that module. Other modules that
    already imported the old class then hold a stale reference, so isinstance
    checks and ``except`` clauses stop matching. This restores the original
    class objects (and module-level instances of them) after the decorators
    have run.
    """
    old_classes = _local_classes(module)
    try:
        importlib.reload(module)
    finally:
        _restore_class_identity(module, old_classes)


# ---------------------------------------------------------------------------
# Typed subclass registries — one per primitive
# ---------------------------------------------------------------------------


class ModelRegistry(RegistryBase[Any]):
    """Registry for ``ModelSpec`` objects."""


class EngineRegistry(RegistryBase[Type["InferenceEngine"]]):
    """Registry for inference engine backends."""


class MemoryRegistry(RegistryBase[Type["MemoryBackend"]]):
    """Registry for memory / retrieval backends."""


class FactStoreRegistry(RegistryBase[Type["FactStore"]]):
    """Registry for automatic-memory fact store backends."""


class AgentRegistry(RegistryBase[Type["BaseAgent"]]):
    """Registry for agent implementations."""


class ToolRegistry(RegistryBase[Any]):
    """Registry for tool specifications."""


class RouterPolicyRegistry(RegistryBase[Any]):
    """Registry for router policy implementations."""


class BenchmarkRegistry(RegistryBase[Any]):
    """Registry for benchmark implementations."""


class ChannelRegistry(RegistryBase[Any]):
    """Registry for channel implementations."""


class LearningRegistry(RegistryBase[Any]):
    """Registry for learning policies."""


class SkillRegistry(RegistryBase[Any]):
    """Registry for skill manifests."""


class SpeechRegistry(RegistryBase[Any]):
    """Registry for speech backend implementations."""


class CompressionRegistry(RegistryBase[Any]):
    """Registry for context compression strategies."""


class TTSRegistry(RegistryBase[Any]):
    """Registry for text-to-speech backend implementations."""


class ConnectorRegistry(RegistryBase[Any]):
    """Registry for data source connectors (Gmail, Slack, etc.)."""


class MinerRegistry(RegistryBase[Any]):
    """Registry for Pearl mining provider implementations.

    Each provider implements the ``MiningProvider`` ABC defined in
    ``openjarvis.mining._stubs``. Registry keys are short lowercase strings
    such as ``"vllm-pearl"`` (CUDA + Hopper) and (future) ``"mlx-pearl"``,
    ``"llamacpp-pearl-metal"``, ``"ollama-pearl"``.
    """


__all__ = [
    "AgentRegistry",
    "BenchmarkRegistry",
    "ChannelRegistry",
    "CompressionRegistry",
    "ConnectorRegistry",
    "EngineRegistry",
    "FactStoreRegistry",
    "LearningRegistry",
    "MemoryRegistry",
    "MinerRegistry",
    "ModelRegistry",
    "RegistryBase",
    "RouterPolicyRegistry",
    "reload_preserving_identity",
    "SkillRegistry",
    "SpeechRegistry",
    "TTSRegistry",
    "ToolRegistry",
]
