"""Speech subsystem — speech-to-text and text-to-speech backends.

Backends register themselves with ``SpeechRegistry`` / ``TTSRegistry`` when
their module is imported. This package intentionally does **not** import them
eagerly: cloud modules pull in ``httpx``, and local backends pull in
``numpy`` / ``faster_whisper`` / ``onnxruntime``. Importing
``openjarvis.speech`` (or a lightweight submodule such as ``speech._stubs``)
must stay cheap.

Callers that resolve a backend by registry key (discovery, the TTS tool) use
:func:`ensure_stt_backend` / :func:`ensure_tts_backend` to import only the
module they need, on demand.
"""

from __future__ import annotations

import importlib
import logging

logger = logging.getLogger(__name__)

#: Registry key -> module name inside this package (STT backends).
STT_BACKEND_MODULES = {
    "faster-whisper": "faster_whisper",
    "openai": "openai_whisper",
    "deepgram": "deepgram",
}

#: Registry key -> module name inside this package (TTS backends).
TTS_BACKEND_MODULES = {
    "kokoro": "kokoro_tts",
    "piper": "piper_tts",
    "openai_tts": "openai_tts",
    "cartesia": "cartesia_tts",
    "elevenlabs": "elevenlabs_tts",
}


def _load_backend_module(module_name: str) -> bool:
    """Import a backend module so its registration decorator runs.

    ``importlib.import_module`` is idempotent and thread-safe; the module is
    only executed once. Returns ``False`` when the module's own optional
    dependencies are missing (the same behavior the old eager import loop had).
    """
    try:
        importlib.import_module(f".{module_name}", __name__)
    except ImportError as exc:
        logger.debug("Optional speech backend %s not loaded: %s", module_name, exc)
        return False
    return True


def ensure_stt_backend(key: str) -> bool:
    """Load the built-in STT backend module registered under *key*, if any.

    Returns ``True`` if the module was loaded (or is already loaded);
    ``False`` for unknown keys or backends whose optional dependency is
    missing. Callers should still check the registry, which may also contain
    user-registered or test backends.
    """
    module_name = STT_BACKEND_MODULES.get(key)
    if module_name is None:
        return False
    return _load_backend_module(module_name)


def ensure_tts_backend(key: str) -> bool:
    """Load the built-in TTS backend module registered under *key*, if any."""
    module_name = TTS_BACKEND_MODULES.get(key)
    if module_name is None:
        return False
    return _load_backend_module(module_name)


__all__ = [
    "STT_BACKEND_MODULES",
    "TTS_BACKEND_MODULES",
    "ensure_stt_backend",
    "ensure_tts_backend",
]
