"""Auto-discover available speech-to-text backends."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from openjarvis.core.config import JarvisConfig
    from openjarvis.speech._stubs import SpeechBackend

# Priority order: local first, then cloud
DISCOVERY_ORDER = [
    "faster-whisper",
    "openai",
    "deepgram",
]


def _create_backend(
    key: str,
    config: "JarvisConfig",
) -> Optional["SpeechBackend"]:
    """Try to instantiate a speech backend by registry key."""
    from openjarvis.core.registry import SpeechRegistry
    from openjarvis.speech import ensure_stt_backend

    ensure_stt_backend(key)
    if not SpeechRegistry.contains(key):
        return None

    try:
        backend_cls = SpeechRegistry.get(key)

        if key == "faster-whisper":
            return backend_cls(
                model_size=config.speech.model,
                device=config.speech.device,
                compute_type=config.speech.compute_type,
                beam_size=getattr(config.speech, "beam_size", 1),
                hotwords=getattr(config.speech, "hotwords", ""),
                vad_filter=bool(getattr(config.speech, "vad_filter", False)),
            )
        elif key == "openai":
            api_key = os.environ.get("OPENAI_API_KEY", "")
            if not api_key:
                return None
            return backend_cls(api_key=api_key)
        elif key == "deepgram":
            api_key = os.environ.get("DEEPGRAM_API_KEY", "")
            if not api_key:
                return None
            return backend_cls(api_key=api_key)
        else:
            return backend_cls()
    except Exception:
        return None


def get_speech_backend(config: "JarvisConfig") -> Optional["SpeechBackend"]:
    """Resolve the speech backend from config.

    If ``config.speech.backend`` is ``"auto"``, tries backends in
    priority order and returns the first healthy one.
    """
    backend_key = config.speech.backend

    if backend_key != "auto":
        backend = _create_backend(backend_key, config)
        if backend is None:
            return None
        try:
            return backend if backend.health() else None
        except Exception:
            return None

    # Auto-discovery: try each in priority order
    for key in DISCOVERY_ORDER:
        backend = _create_backend(key, config)
        if backend is None:
            continue
        try:
            if backend.health():
                return backend
        except Exception:
            continue

    return None


def get_local_speech_backend(
    config: "JarvisConfig",
) -> Optional["SpeechBackend"]:
    """Resolve an **on-device** speech backend, ignoring ``speech.backend``.

    A caller that asks for local transcription is making a privacy decision, so
    ``config.speech.backend = "deepgram"`` must not silently route its audio to
    the cloud. Only backends that declare ``is_local`` are considered; a
    backend that does not declare it is treated as remote, which fails closed.
    """
    from openjarvis.core.registry import SpeechRegistry
    from openjarvis.speech import ensure_stt_backend

    # Start from the configured key when it is itself local, then the priority
    # order, so one local backend can be preferred over another.
    candidates: list[str] = []
    configured = getattr(getattr(config, "speech", None), "backend", "auto")
    if configured and configured != "auto":
        candidates.append(configured)
    candidates.extend(key for key in DISCOVERY_ORDER if key not in candidates)

    for key in candidates:
        ensure_stt_backend(key)
        cls = SpeechRegistry.get(key) if SpeechRegistry.contains(key) else None
        if cls is None or not getattr(cls, "is_local", False):
            continue
        backend = _create_backend(key, config)
        if backend is None:
            continue
        try:
            if backend.health():
                return backend
        except Exception:
            continue

    return None
