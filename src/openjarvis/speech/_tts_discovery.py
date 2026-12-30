"""Auto-discover available text-to-speech backends.

Mirrors ``speech/_discovery.py``, which does the same for speech-to-text. The
selection rules used to live in ``cli/_voice_chat.py``; they moved here so the
API server can reuse them instead of importing from the CLI package.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from typing import TYPE_CHECKING, Any, Optional

# Mirrors ``elevenlabs_tts._DEFAULT_VOICE_ID``. Kept as a literal here so
# importing this discovery module does not import ``elevenlabs_tts`` (and
# therefore ``httpx``) until an ElevenLabs backend is actually requested.
_ELEVENLABS_VOICE_ID = "6WwXjDDEMyNmFG95zycZ"

if TYPE_CHECKING:
    from openjarvis.core.config import JarvisConfig

logger = logging.getLogger(__name__)

# Priority order: local first, then cloud.
TTS_BACKEND_ORDER = ("kokoro", "piper", "openai_tts", "cartesia", "elevenlabs")

#: Language prefixes Kokoro 0.9.x can pronounce. Kokoro cannot read Uzbek or
#: Russian text, yet its backend is the default and its default voice is
#: English; configuring ``speech.language = "uz"`` without also changing
#: ``tts_backend`` would silently speak Uzbek with an English G2P map.
KOKORO_LANGUAGES = frozenset({"en", "zh", "ja", "fr", "it", "pt", "hi", "es"})

#: Backends that are replaced by a language-matched local Piper voice when
#: the configured language is outside Kokoro's support and Piper is installed.
_LANGUAGE_MATCHABLE_BACKENDS = frozenset({"kokoro", "auto", ""})

#: Process-wide TTS instances: discovery probes would otherwise rebuild the
#: backend (and re-scan the voice directory) on every voice request.
_CACHED_TTS: dict[str, Any] = {}
_CACHED_TTS_LOCK = __import__("threading").RLock()


def _cached_tts_backend(key, factory):
    # Only the local Piper backend is cached process-wide: it owns an
    # expensive ONNX voice model and a directory scan. Other backends are
    # constructed fresh so settings/fallback changes always take effect.
    if key != "piper":
        return factory()
    with _CACHED_TTS_LOCK:
        backend = _CACHED_TTS.get(key)
        if backend is None:
            backend = factory()
            if type(backend).__name__ != "PiperTTSBackend":
                return backend
            _CACHED_TTS[key] = backend
        return backend


def clear_tts_backend_cache() -> None:
    with _CACHED_TTS_LOCK:
        _CACHED_TTS.clear()

# Voice IDs are backend-specific and NOT portable. ``speech.voice_id`` applies
# only to ``speech.tts_backend``; if synthesis falls back to another backend we
# use that backend's own default rather than passing an unrecognized ID through.
BACKEND_DEFAULT_VOICE = {
    "kokoro": "bm_george",  # British male
    "piper": "uz_UZ-cv30fd02-medium",  # local Uzbek voice
    "openai_tts": "onyx",  # deepest OpenAI preset
    "cartesia": "",  # no safe static default; let Cartesia choose
    "elevenlabs": _ELEVENLABS_VOICE_ID,
}


def default_voice_for(backend_id: str) -> str:
    """Return the fallback voice ID for *backend_id*, or an empty string."""
    return BACKEND_DEFAULT_VOICE.get(backend_id, "")


def _normalize_language(language: str) -> str:
    """Return the primary subtag of a language tag (``uz_UZ`` -> ``uz``)."""
    tag = (language or "").strip().lower().replace("_", "-")
    return tag.split("-", 1)[0] if tag else ""


def _piper_package_available() -> bool:
    """Cheap check that a Piper package (old or new wheel name) is importable."""
    try:
        if "piper_tts" in sys.modules and sys.modules["piper_tts"] is None:
            return False
        return (
            importlib.util.find_spec("piper_tts") is not None
            or importlib.util.find_spec("piper") is not None
        )
    except (ImportError, ValueError):
        return False


def _piper_voice_for_language(language: str) -> Optional[str]:
    """Return an installed Piper voice ID for *language*, if one exists."""
    lang = _normalize_language(language)
    if not lang or not _piper_package_available():
        return None
    try:
        from openjarvis.speech.piper_tts import PiperTTSBackend

        voices = PiperTTSBackend().available_voices()
    except Exception:
        logger.debug("Piper voice scan failed", exc_info=True)
        return None
    for voice in voices:
        lowered = voice.lower()
        if (
            lowered.startswith(f"{lang}_")
            or lowered.startswith(f"{lang}-")
            or lowered == lang
        ):
            return voice
    return None


def get_tts_backend(
    preferred: str = "",
    *,
    attempted: Optional[set[str]] = None,
) -> Optional[Any]:
    """Return the first healthy TTS backend, preferring *preferred*.

    ``attempted`` lets a caller carry state across calls so a backend that
    already failed is not retried; it is mutated in place.
    """
    from openjarvis.core.registry import TTSRegistry
    from openjarvis.speech import ensure_tts_backend

    seen = attempted if attempted is not None else set()

    for key in dict.fromkeys((preferred, *TTS_BACKEND_ORDER)):
        if not key or key in seen:
            continue
        seen.add(key)
        # Load only the module for this key, on demand: cloud backends import
        # httpx and local ones pull heavy runtime deps.
        ensure_tts_backend(key)
        if not TTSRegistry.contains(key):
            continue
        try:
            candidate = _cached_tts_backend(key, TTSRegistry.get(key))
            probe = getattr(candidate, "available", None)
            if callable(probe):
                usable = bool(probe())
            else:
                usable = bool(candidate.health())
            if usable:
                return candidate
        except Exception:
            logger.debug("TTS backend %s unavailable", key, exc_info=True)
            continue
    return None


def voice_preferences(config: "JarvisConfig") -> tuple[str, str, float]:
    """Resolve ``(tts_backend, voice_id, speed)`` from *config*.

    When the configured backend is Kokoro (or left at its default) but
    ``speech.language`` is a language Kokoro has no pipeline for (for
    example ``uz`` or ``ru``), an installed Piper voice matching that
    language is preferred instead. Explicit Piper or cloud backends are
    never overridden.
    """
    speech = getattr(config, "speech", None)
    backend = getattr(speech, "tts_backend", "kokoro") or "kokoro"
    voice_id = getattr(speech, "voice_id", "") or ""
    raw_speed = getattr(speech, "voice_speed", 1.0)
    speed = float(1.0 if raw_speed is None else raw_speed)
    language = getattr(speech, "language", "") or ""

    if backend in _LANGUAGE_MATCHABLE_BACKENDS:
        lang = _normalize_language(language)
        if lang and lang not in KOKORO_LANGUAGES:
            matched = _piper_voice_for_language(lang)
            if matched:
                logger.info(
                    "TTS: speech.language=%s is not supported by Kokoro; "
                    "using local Piper voice %s",
                    lang,
                    matched,
                )
                return "piper", matched, speed
    return backend, voice_id, speed


__all__ = [
    "BACKEND_DEFAULT_VOICE",
    "clear_tts_backend_cache",
    "KOKORO_LANGUAGES",
    "TTS_BACKEND_ORDER",
    "default_voice_for",
    "get_tts_backend",
    "voice_preferences",
]
