"""Speak a short announcement (reminder, alarm, briefing) through TTS.

The scheduler daemon is a long-running process with no voice session, yet a
reminder or alarm that only writes a database row is not delivered. This module
is the one place that turns text into audible speech for such callers, reusing
the same backend selection and voice rules as the interactive voice loop.

Errors are logged and reported as ``False``: a missing audio device or a TTS
failure must never crash the scheduler's polling thread.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def announce(
    text: str,
    *,
    repeat: int = 1,
    config: Optional[Any] = None,
    output_device: Optional[str] = None,
) -> bool:
    """Synthesize *text* and play it *repeat* times.

    Returns ``True`` only if every repetition played to completion.
    """
    spoken = (text or "").strip()
    if not spoken:
        return False
    try:
        if config is None:
            from openjarvis.core.config import load_config

            config = load_config()
        from openjarvis.speech._tts_discovery import (
            default_voice_for,
            get_tts_backend,
            voice_preferences,
        )

        preferred, voice_id, speed = voice_preferences(config)
        backend = get_tts_backend(preferred, attempted=set())
        if backend is None:
            logger.warning("No TTS backend is available to announce the message")
            return False
        backend_id = str(getattr(backend, "backend_id", "") or preferred)
        if backend_id == preferred:
            chosen_voice = voice_id or default_voice_for(backend_id)
        else:
            chosen_voice = default_voice_for(backend_id)
        result = backend.synthesize(
            spoken,
            voice_id=chosen_voice,
            speed=speed,
            output_format="wav",
        )
        audio = bytes(getattr(result, "audio", b"") or b"")
        if not audio:
            logger.warning("TTS backend %s returned no audio", backend_id)
            return False

        from openjarvis.speech.voice_io import play_wav

        play_kwargs: dict[str, Any] = {
            "sample_rate": int(getattr(result, "sample_rate", 24000) or 24000)
        }
        if output_device:
            play_kwargs["device"] = output_device
        for _ in range(max(1, int(repeat or 1))):
            play_wav(audio, **play_kwargs)
        return True
    except Exception as exc:  # noqa: BLE001 - never crash the scheduler loop
        logger.warning("Voice announcement failed (%s)", type(exc).__name__)
        return False


__all__ = ["announce"]
