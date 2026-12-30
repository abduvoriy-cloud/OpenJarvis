"""Piper TTS backend — local neural voices, one ONNX model per voice.

Requires the ``piper-tts`` package (``pip install piper-tts``) and at least one
voice under ``$OPENJARVIS_PIPER_DIR`` or ``<config_dir>/models/piper``.

Piper voices are small ONNX models with a sidecar ``<name>.onnx.json`` config.
Unlike Kokoro (which selects a language from the voice ID prefix), each Piper
voice is a single language, so the voice ID *is* the model stem, e.g.
``uz_UZ-cv30fd02-medium`` for Uzbek. ``synthesize`` always renders 16-bit mono
PCM wrapped in a WAV container whose sample rate comes from the model config;
``play_wav`` reads that rate from the WAV header.
"""

from __future__ import annotations

import importlib.util
import io
import logging
import os
import sys
import threading
import wave
from pathlib import Path
from typing import Any, Dict, List

from openjarvis.core.config import DEFAULT_CONFIG_DIR
from openjarvis.core.registry import TTSRegistry
from openjarvis.speech._import_guard import HEAVY_IMPORT_LOCK
from openjarvis.speech.tts import TTSBackend, TTSResult

logger = logging.getLogger(__name__)

#: Default voice when ``speech.voice_id`` is empty or not installed.
_DEFAULT_VOICE_ID = "uz_UZ-cv30fd02-medium"

#: Environment override for the voice directory (mirrors other model dirs).
_VOICE_DIR_ENV = "OPENJARVIS_PIPER_DIR"


def default_voice_dir() -> Path:
    """Return the directory searched for Piper ``*.onnx`` voice models."""
    override = os.environ.get(_VOICE_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return DEFAULT_CONFIG_DIR / "models" / "piper"


def _import_piper() -> Any:
    """Import the Piper package lazily, serialized with other heavy imports."""
    module = sys.modules.get("piper_tts")
    if module is None:
        with HEAVY_IMPORT_LOCK:
            module = sys.modules.get("piper_tts")
            if module is None:
                try:
                    import piper_tts as module  # type: ignore[no-redef]
                except ImportError:
                    # Older wheels only expose the deprecated ``piper`` name.
                    import piper as module  # type: ignore[no-redef]
    return module


@TTSRegistry.register("piper")
class PiperTTSBackend(TTSBackend):
    """Piper TTS — local on-device neural voices (including Uzbek)."""

    backend_id = "piper"

    def __init__(
        self,
        *,
        model_dir: str = "",
        use_cuda: bool = False,
        noise_scale: float = 0.45,
        noise_w_scale: float = 0.55,
        sentence_silence: float = 0.35,
    ) -> None:
        # Clear-articulation defaults suit the installed Uzbek voice;
        # settings can override them.
        self._noise_scale = float(noise_scale)
        self._noise_w_scale = float(noise_w_scale)
        self._sentence_silence = float(sentence_silence)
        # Repeated short phrases (greetings, confirmations) bypass repeat
        # synthesis entirely. Bounded by entry count and total bytes.
        self._synth_cache: Dict[tuple, bytes] = {}
        self._synth_cache_bytes = 0
        self._model_dir = (
            Path(model_dir).expanduser() if model_dir else default_voice_dir()
        )
        self._use_cuda = bool(use_cuda)
        self._voices: Dict[str, Any] = {}
        # PiperVoice inference is not documented as thread-safe; one lock also
        # keeps a concurrent health/warm probe from loading the same model twice.
        self._voice_lock = threading.RLock()

    # ------------------------------------------------------------------
    # Voice discovery
    # ------------------------------------------------------------------
    def available_voices(self) -> List[str]:
        """Return the stems of every ``*.onnx`` voice in the model directory."""
        try:
            return sorted(
                path.stem
                for path in self._model_dir.glob("*.onnx")
                if path.is_file()
            )
        except OSError:
            return []

    def _default_voice_id(self) -> str:
        voices = self.available_voices()
        if _DEFAULT_VOICE_ID in voices:
            return _DEFAULT_VOICE_ID
        return voices[0] if voices else ""

    def _resolve_voice_path(self, voice_id: str = "") -> Path:
        name = (voice_id or "").strip() or self._default_voice_id()
        if not name:
            raise RuntimeError(
                f"No Piper voices found in {self._model_dir}. "
                "Place a voice's .onnx and .onnx.json files there or set "
                f"{_VOICE_DIR_ENV}."
            )
        direct = Path(name).expanduser()
        if direct.suffix.lower() == ".onnx":
            candidates = (
                [direct] if direct.is_absolute() else [self._model_dir / direct, direct]
            )
        else:
            candidates = [self._model_dir / f"{name}.onnx"]
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        available = ", ".join(self.available_voices()) or "(none)"
        raise RuntimeError(
            f"Piper voice {name!r} not found in {self._model_dir}. "
            f"Available voices: {available}."
        )

    def _get_voice(self, voice_id: str = "") -> tuple[Any, Path]:
        path = self._resolve_voice_path(voice_id)
        key = str(path.resolve())
        with self._voice_lock:
            voice = self._voices.get(key)
            if voice is None:
                piper = _import_piper()
                try:
                    voice = piper.PiperVoice.load(
                        str(path), use_cuda=self._use_cuda
                    )
                except Exception as exc:
                    raise RuntimeError(
                        f"Failed to load Piper voice {path.name!r}: {exc}"
                    ) from exc
                self._voices[key] = voice
            return voice, path

    def close(self) -> None:
        """Release every cached voice model and rendered-speech cache."""
        with self._voice_lock:
            self._voices.clear()
            self._synth_cache.clear()
            self._synth_cache_bytes = 0

    # ------------------------------------------------------------------
    # TTSBackend contract
    # ------------------------------------------------------------------
    def synthesize(
        self,
        text: str,
        *,
        voice_id: str = "",
        speed: float = 1.0,
        output_format: str = "wav",
    ) -> TTSResult:
        if not (text or "").strip():
            return TTSResult(
                audio=b"",
                format=output_format,
                voice_id=voice_id,
                metadata={"backend": "piper"},
            )

        piper = _import_piper()
        rate = float(speed) if speed and speed > 0 else 1.0
        # Piper's ``length_scale`` is seconds per phoneme: larger is slower.
        # Lower noise scales make phoneme transitions crisper (clearer
        # articulation); a short inter-sentence pause helps longer replies
        # stay intelligible without changing the voice or language.
        syn_config = piper.SynthesisConfig(
            length_scale=1.0 / rate,
            noise_scale=self._noise_scale,
            noise_w_scale=self._noise_w_scale,
            sentence_silence=self._sentence_silence,
        )

        path_name = (voice_id or "").strip().lower() or self._default_voice_id().lower()
        cache_key = (path_name, speed, text)
        with self._voice_lock:
            cached = self._synth_cache.get(cache_key)
        if cached is not None:
            fmt = (output_format or "wav").lower()
            buf = io.BytesIO(cached)
            with wave.open(buf, "rb") as reader:
                sample_rate = reader.getframerate()
                frames = reader.getnframes()
            return TTSResult(
                audio=(
                    cached
                    if fmt in ("wav", "wave")
                    else self._convert_audio(cached, fmt)
                ),
                format="wav" if fmt == "wave" else fmt,
                duration_seconds=frames / sample_rate if sample_rate else 0.0,
                voice_id=path_name,
                sample_rate=sample_rate,
                metadata={"backend": "piper", "cached": True},
            )
        with self._voice_lock:
            voice, path = self._get_voice(voice_id)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav_file:
                voice.synthesize_wav(text, wav_file, syn_config=syn_config)

        wav_bytes = buf.getvalue()
        if len(wav_bytes) <= 524288:
            with self._voice_lock:
                if len(self._synth_cache) >= 32:
                    self._synth_cache.clear()
                    self._synth_cache_bytes = 0
                if cache_key not in self._synth_cache:
                    self._synth_cache[cache_key] = wav_bytes
                    self._synth_cache_bytes += len(wav_bytes)
        buf.seek(0)
        with wave.open(buf, "rb") as reader:
            sample_rate = reader.getframerate()
            frames = reader.getnframes()
        duration = frames / sample_rate if sample_rate else 0.0

        fmt = (output_format or "wav").lower()
        audio = wav_bytes
        if fmt not in ("wav", "wave"):
            audio = self._convert_audio(wav_bytes, fmt)

        return TTSResult(
            audio=audio,
            format="wav" if fmt == "wave" else fmt,
            duration_seconds=duration,
            voice_id=path.stem,
            sample_rate=sample_rate,
            metadata={"backend": "piper", "model": str(path)},
        )

    @staticmethod
    def _convert_audio(wav_bytes: bytes, fmt: str) -> bytes:
        """Convert Piper's WAV output to another container with soundfile."""
        try:
            import soundfile as sf
        except ImportError as exc:
            raise RuntimeError(
                "Piper renders WAV only; install soundfile to request "
                f"output_format={fmt!r}."
            ) from exc
        data, rate = sf.read(io.BytesIO(wav_bytes))
        out = io.BytesIO()
        sf.write(out, data, rate, format=fmt.upper())
        return out.getvalue()

    def warm(self, voice_id: str = "") -> bool:
        """Load the voice model and run one short synthesis ahead of the wake."""
        piper = _import_piper()
        with self._voice_lock:
            voice, _ = self._get_voice(voice_id)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav_file:
                voice.synthesize_wav(".", wav_file, syn_config=piper.SynthesisConfig())
        return True

    def available(self) -> bool:
        """Cheap discovery probe: package and at least one voice installed."""
        if not self.available_voices():
            return False
        try:
            if "piper_tts" in sys.modules and sys.modules["piper_tts"] is None:
                return False
            return (
                importlib.util.find_spec("piper_tts") is not None
                or importlib.util.find_spec("piper") is not None
            )
        except (ImportError, ValueError):
            return False

    def health(self) -> bool:
        try:
            _import_piper()
        except ImportError:
            return False
        return self.available()


__all__ = ["PiperTTSBackend", "default_voice_dir"]
