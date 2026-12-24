"""Audio transcription tool — transcribe audio via OpenAI Whisper."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

_SUPPORTED_FORMATS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".webm"}
_MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB


@ToolRegistry.register("audio_transcribe")
class AudioTranscribeTool(BaseTool):
    """Transcribe audio files using OpenAI Whisper or a local provider."""

    tool_id = "audio_transcribe"
    #: The tool *can* send audio to a cloud provider when asked to, so it is not
    #: a local-only tool. ``provider="local"`` keeps everything on the machine.
    is_local = False

    def __init__(self, speech_backend=None):
        #: Injected by tests; otherwise resolved from ``config.speech`` on first
        #: use. Resolving lazily matters: constructing 60 tools at startup must
        #: not load a Whisper model just because the tool exists.
        self._speech_backend = speech_backend

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="audio_transcribe",
            description=(
                "Transcribe an audio file to text."
                " Supports mp3, wav, m4a, ogg, flac, and webm formats."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Path to the audio file to transcribe.",
                    },
                    "language": {
                        "type": "string",
                        "description": "Optional language code (e.g. 'en', 'es').",
                    },
                    "provider": {
                        "type": "string",
                        "description": (
                            "Transcription provider: 'openai' or 'local'."
                            " Default 'openai'. 'local' runs on this machine"
                            " (faster-whisper) and sends no audio off-device."
                        ),
                    },
                },
                "required": ["file_path"],
            },
            category="media",
            # Audio is read from disk and the transcription backend is reached
            # over the network; both are enforced by the canonical floor, and
            # the spec says so too.
            required_capabilities=["file:read", "network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        file_path = params.get("file_path", "")
        if not file_path:
            return ToolResult(
                tool_name="audio_transcribe",
                content="No file_path provided.",
                success=False,
            )

        path = Path(file_path)

        if not path.exists():
            return ToolResult(
                tool_name="audio_transcribe",
                content=f"File not found: {file_path}",
                success=False,
            )

        # Validate format
        suffix = path.suffix.lower()
        if suffix not in _SUPPORTED_FORMATS:
            return ToolResult(
                tool_name="audio_transcribe",
                content=(
                    f"Unsupported audio format '{suffix}'."
                    f" Supported: {', '.join(sorted(_SUPPORTED_FORMATS))}."
                ),
                success=False,
            )

        # Validate file size
        try:
            file_size = path.stat().st_size
        except OSError as exc:
            return ToolResult(
                tool_name="audio_transcribe",
                content=f"Cannot stat file: {exc}",
                success=False,
            )

        if file_size > _MAX_FILE_SIZE_BYTES:
            return ToolResult(
                tool_name="audio_transcribe",
                content=(
                    f"File too large: {file_size} bytes"
                    f" (max {_MAX_FILE_SIZE_BYTES} bytes / 25 MB)."
                ),
                success=False,
            )

        provider = params.get("provider", "openai")
        language = params.get("language")

        if provider == "local":
            return self._transcribe_local(path, suffix, language=language)

        if provider != "openai":
            return ToolResult(
                tool_name="audio_transcribe",
                content=(
                    f"Unsupported provider '{provider}'. Supported: 'openai', 'local'."
                ),
                success=False,
            )

        # OpenAI Whisper provider
        try:
            import openai
        except ImportError:
            return ToolResult(
                tool_name="audio_transcribe",
                content=(
                    "openai package not installed. Install with: pip install openai"
                ),
                success=False,
            )

        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            return ToolResult(
                tool_name="audio_transcribe",
                content="No API key configured. Set OPENAI_API_KEY.",
                success=False,
            )

        try:
            client = openai.OpenAI()
            kwargs: dict[str, Any] = {"model": "whisper-1"}
            if language:
                kwargs["language"] = language

            with open(file_path, "rb") as f:
                kwargs["file"] = f
                transcription = client.audio.transcriptions.create(**kwargs)

            text = transcription.text
            metadata: dict[str, Any] = {
                "file_path": str(path.resolve()),
                "provider": provider,
            }
            if language:
                metadata["language"] = language
            if hasattr(transcription, "duration"):
                metadata["duration_ms"] = int(transcription.duration * 1000)

            return ToolResult(
                tool_name="audio_transcribe",
                content=text,
                success=True,
                metadata=metadata,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="audio_transcribe",
                content=f"Transcription error: {exc}",
                success=False,
            )

    # -- local provider -----------------------------------------------------

    def _local_backend(self):
        """Return the configured local STT backend, or ``None``.

        Reuses ``config.speech`` and the existing speech registry rather than
        instantiating a second Whisper in this file: the same backend that
        powers voice mode transcribes the file, so both paths behave the same
        way for model size, device, compute type and beam width.
        """
        if self._speech_backend is not None:
            return self._speech_backend

        from openjarvis.core.config import load_config
        from openjarvis.speech._discovery import get_local_speech_backend

        # Local-only resolution on purpose: ``get_speech_backend`` honours
        # ``speech.backend``, which may be a cloud provider. Asking for
        # ``provider='local'`` must never upload the recording.
        self._speech_backend = get_local_speech_backend(load_config())
        return self._speech_backend

    def _transcribe_local(self, path: Path, suffix: str, *, language):
        backend = self._local_backend()
        if backend is None:
            return ToolResult(
                tool_name="audio_transcribe",
                content=(
                    "No local speech-to-text backend is available. Install "
                    "faster-whisper, or check speech.backend / speech.model in "
                    "config.toml (run 'jarvis doctor' for details). Audio was "
                    "not sent anywhere."
                ),
                success=False,
            )

        audio_format = suffix.lstrip(".").lower() or "wav"
        supported = [fmt.lower().lstrip(".") for fmt in (backend.supported_formats() or [])]
        if supported and audio_format not in supported:
            return ToolResult(
                tool_name="audio_transcribe",
                content=(
                    f"The local backend '{backend.backend_id}' does not accept "
                    f"'{audio_format}'. Supported: "
                    f"{', '.join(sorted(supported))}."
                ),
                success=False,
            )

        try:
            audio = path.read_bytes()
            result = backend.transcribe(
                audio,
                format=audio_format,
                language=language or None,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="audio_transcribe",
                content=f"Local transcription error: {exc}",
                success=False,
            )

        text = (result.text or "").strip()
        metadata: dict[str, Any] = {
            "file_path": str(path.resolve()),
            "provider": "local",
            "backend": backend.backend_id,
        }
        if result.language:
            metadata["language"] = result.language
        if result.duration_seconds:
            metadata["duration_ms"] = int(result.duration_seconds * 1000)
        if getattr(result, "confidence", None) is not None:
            metadata["confidence"] = result.confidence
        if result.segments:
            metadata["segments"] = len(result.segments)

        if not text:
            # Silence is not a transcription, and reporting it as success would
            # let an empty answer look like a completed one.
            return ToolResult(
                tool_name="audio_transcribe",
                content="No speech detected in the audio.",
                success=False,
                metadata=metadata,
            )

        return ToolResult(
            tool_name="audio_transcribe",
            content=text,
            success=True,
            metadata=metadata,
        )


__all__ = ["AudioTranscribeTool"]
