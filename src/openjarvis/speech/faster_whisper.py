"""Faster-Whisper speech-to-text backend (local, CTranslate2-based)."""

from __future__ import annotations

import logging
import os
import tempfile
from inspect import signature
from typing import List, Optional

from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech._stubs import Segment, SpeechBackend, TranscriptionResult

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None  # type: ignore[assignment, misc]

try:
    import ctranslate2
except ImportError:
    ctranslate2 = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

#: Compute type used when a CUDA device exists but its runtime is broken.
#: ``int8`` is supported by every CTranslate2 CPU build and is the fastest
#: option that does not need AVX-512 VNNI.
_CUDA_FALLBACK_COMPUTE_TYPE = "int8"

#: Substrings that identify a load failure caused by a missing CUDA runtime
#: library rather than by the model itself. CTranslate2 reports a usable CUDA
#: device count while ``cublas``/``cudnn`` are absent, so ``device="auto"``
#: selects CUDA and only fails once the model is actually built.
_CUDA_LIBRARY_MARKERS = (
    "cublas",
    "cudnn",
    "libcuda",
    "cannot be loaded",
    "no cuda driver",
)


def _accepts_kwarg(func: object, name: str) -> bool:
    """True when *func* takes keyword *name* (explicitly or via ``**kwargs``).

    Used to forward newer faster-whisper options only to versions that accept
    them. A plain ``"beam_size" in params`` check would also skip mocks and
    wrappers declared as ``transcribe(path, **kwargs)``, which is the common
    shape in tests and in third-party shims.
    """
    try:
        params = signature(func).parameters
    except (TypeError, ValueError):
        return False
    if name in params:
        return True
    return any(p.kind is p.VAR_KEYWORD for p in params.values())


def _is_missing_cuda_library(exc: BaseException) -> bool:
    """True when *exc* says the CUDA runtime is present but incomplete."""
    message = str(exc).lower()
    return any(marker in message for marker in _CUDA_LIBRARY_MARKERS)


def _joined_segment_text(segments: object) -> str:
    """Join segment text the same way the result's ``text`` is built."""
    return "".join(str(getattr(seg, "text", "") or "") for seg in segments).strip()


@SpeechRegistry.register("faster-whisper")
class FasterWhisperBackend(SpeechBackend):
    """Local speech-to-text using Faster-Whisper (CTranslate2)."""

    backend_id = "faster-whisper"
    supports_hotwords = True
    #: Runs on this machine via CTranslate2; nothing is uploaded.
    is_local = True

    def __init__(
        self,
        model_size: str = "base",
        device: str = "auto",
        compute_type: str = "float16",
        *,
        beam_size: int = 1,
        hotwords: str = "",
        vad_filter: bool = False,
    ) -> None:
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        #: See ``SpeechConfig.beam_size``. Validated rather than trusted:
        #: faster-whisper raises deep inside decode for a bad width, which
        #: would surface as a failed turn instead of a config problem.
        self._beam_size = max(1, int(beam_size))
        #: Optional vocabulary hint from ``SpeechConfig.hotwords``. Empty keeps
        #: the decode call identical to the historical greedy path.
        self._hotwords = str(hotwords or "").strip()
        #: Explicit VAD filter opt-in from ``SpeechConfig.vad_filter``.
        self._vad_filter = bool(vad_filter)
        self._model: Optional[WhisperModel] = None
        self._last_error: Optional[str] = None

    def _resolve_compute_type(self) -> str:
        """Pick a CTranslate2 compute type supported by the configured device."""
        if ctranslate2 is None:
            return self._compute_type

        try:
            supported = set(ctranslate2.get_supported_compute_types(self._device))
        except Exception as exc:
            logger.debug(
                "Could not inspect CTranslate2 compute types for %s: %s",
                self._device,
                exc,
            )
            return self._compute_type

        if self._compute_type in supported:
            return self._compute_type

        preferences = (
            ("int8", "float32", "int8_float32", "int16")
            if self._compute_type == "float16"
            else ("float32", "int8", "int8_float32", "int16")
        )
        fallback = next((value for value in preferences if value in supported), None)
        if fallback is None:
            return self._compute_type

        logger.warning(
            "CTranslate2 compute_type=%r is not supported on device=%r; "
            "using %r instead",
            self._compute_type,
            self._device,
            fallback,
        )
        return fallback

    def _ensure_model(self) -> WhisperModel:
        """Lazy-load the Whisper model on first use.

        ``device="auto"`` asks CTranslate2 to pick, and it reports a CUDA
        device whenever the *driver* is visible -- even when ``cublas64_12.dll``
        is missing. Model **construction succeeds** in that case; the failure
        only appears on the first inference, which is why the CPU fallback is
        driven from :meth:`transcribe` (see :meth:`_fall_back_to_cpu`).
        """
        if self._model is None:
            if WhisperModel is None:
                self._last_error = (
                    "faster-whisper is not installed. "
                    "Install with: uv sync --extra desktop"
                )
                raise ImportError(self._last_error)
            compute_type = self._resolve_compute_type()
            self._model = WhisperModel(
                self._model_size,
                device=self._device,
                compute_type=compute_type,
            )
        self._last_error = None
        return self._model

    def _fall_back_to_cpu(self, exc: BaseException) -> bool:
        """Rebuild on CPU after a CUDA library failure. True when rebuilt."""
        logger.warning(
            "CTranslate2's device=%r cannot run inference (%s); "
            "falling back to device='cpu', compute_type=%r",
            self._device,
            exc,
            _CUDA_FALLBACK_COMPUTE_TYPE,
        )
        self._device = "cpu"
        self._compute_type = _CUDA_FALLBACK_COMPUTE_TYPE
        self._model = None  # force a rebuild under the new device
        try:
            self._ensure_model()
        except Exception:  # noqa: BLE001 - the original error is more useful
            logger.debug("CPU rebuild failed", exc_info=True)
            return False
        return True

    def transcribe(
        self,
        audio: bytes,
        *,
        format: str = "wav",
        language: Optional[str] = None,
        hotwords: Optional[str] = None,
    ) -> TranscriptionResult:
        """Transcribe audio bytes using Faster-Whisper.

        A CUDA runtime that is visible but broken fails on the **first
        inference**, not at construction, so the CPU retry lives here: one
        failed call falls back and is repeated rather than surfaced to the
        user. Any other error propagates unchanged.
        """
        try:
            segments_list, info, vad_applied = self._transcribe_once(
                audio, format=format, language=language, hotwords=hotwords
            )
        except Exception as exc:
            if (
                self._device == "auto"
                and _is_missing_cuda_library(exc)
                and self._fall_back_to_cpu(exc)
            ):
                segments_list, info, vad_applied = self._transcribe_once(
                    audio, format=format, language=language, hotwords=hotwords
                )
            else:
                self._last_error = str(exc)
                raise
        self._last_error = None

        # A live session showed speech crossing the capture gate while Whisper
        # returned zero segments under VAD (the VAD filter can drop a short or
        # soft command). Retry once with plain decoding so a real utterance is
        # not silently lost; only an empty first result triggers this, so
        # successful transcripts keep their exact existing behaviour.
        if vad_applied and not _joined_segment_text(segments_list):
            try:
                retry_segments, retry_info, _ = self._transcribe_once(
                    audio,
                    format=format,
                    language=language,
                    hotwords="",
                    disable_vad=True,
                )
            except Exception:  # noqa: BLE001 - keep the original empty result
                logger.debug("empty-transcript VAD retry failed", exc_info=True)
            else:
                if _joined_segment_text(retry_segments):
                    segments_list, info = retry_segments, retry_info

        # Build result
        text = _joined_segment_text(segments_list)
        segments = [
            Segment(
                text=seg.text.strip(),
                start=seg.start,
                end=seg.end,
                confidence=None,
            )
            for seg in segments_list
        ]

        return TranscriptionResult(
            text=text,
            language=getattr(info, "language", None),
            confidence=getattr(info, "language_probability", None),
            duration_seconds=getattr(info, "duration", 0.0),
            segments=segments,
        )

    def _transcribe_once(
        self,
        audio: bytes,
        *,
        format: str,
        language: Optional[str],
        hotwords: Optional[str],
        disable_vad: bool = False,
    ) -> tuple[list, object, bool]:
        """One inference attempt. Returns ``(segments, info, vad_applied)``.

        Privacy note: faster-whisper's API takes a *path*, so the captured audio
        is written to the system temporary directory for the duration of the
        call. Nothing leaves the machine, the file is unlinked in ``finally``,
        and it is never copied elsewhere or used as a cache -- but an OS crash,
        a forced kill, or a full disk during the call can leave the temporary
        WAV behind. Voice mode does not therefore promise "no audio ever
        touches the disk"; it promises no audio is *retained* by JARVIS. An
        operator who cannot allow even a transient copy should run voice mode
        on an encrypted or tmpfs-backed temp directory.
        """
        model = self._ensure_model()

        # Write audio to a temp file (faster-whisper needs a file path).
        # delete=False + manual unlink: on Windows an open
        # NamedTemporaryFile holds an exclusive handle, so PyAV's reopen
        # of tmp.name inside model.transcribe() fails with EACCES.
        suffix = f".{format}" if not format.startswith(".") else format
        tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        try:
            with tmp:
                tmp.write(audio)

            kwargs: dict = {}
            # Greedy decoding by default: a spoken command is a short, clean
            # phrase, and beam search costs ~2x the wall time on CPU here
            # (measured RTF 1.10 -> 0.49 on 3 s of audio) for no audible gain.
            # Guarded by signature like ``hotwords`` below: an older
            # faster-whisper that predates the keyword must still work rather
            # than raising on an unexpected argument.
            if _accepts_kwarg(model.transcribe, "beam_size"):
                kwargs["beam_size"] = self._beam_size
            if language:
                kwargs["language"] = language
            # A per-call hint wins; otherwise the configured default applies.
            # Empty means the historical path: no hotwords and no VAD.
            resolved_hotwords = hotwords if hotwords is not None else self._hotwords
            vad_enabled = self._vad_filter
            # Older supported Faster-Whisper releases lack this keyword.
            if (
                not disable_vad
                and resolved_hotwords
                and _accepts_kwarg(model.transcribe, "hotwords")
            ):
                # A vocabulary hint fixes names Whisper otherwise
                # mishears ("Jarvis" -> "Charis", "Service"). On its own
                # it can make the model "hear" the hinted word in noise,
                # so it always comes with the VAD filter (#1301).
                kwargs["hotwords"] = resolved_hotwords
                vad_enabled = True
            vad_applied = False
            if (
                not disable_vad
                and vad_enabled
                and _accepts_kwarg(model.transcribe, "vad_filter")
            ):
                kwargs["vad_filter"] = True
                vad_applied = True

            segments_iter, info = model.transcribe(tmp.name, **kwargs)
            return list(segments_iter), info, vad_applied
        finally:
            try:
                os.unlink(tmp.name)
            except OSError as unlink_exc:
                logger.debug(
                    "Could not remove temp audio file %s: %s",
                    tmp.name,
                    unlink_exc,
                )

    def health(self) -> bool:
        """Check if model is loaded or loadable."""
        try:
            self._ensure_model()
            return True
        except Exception as exc:
            self._last_error = str(exc)
            logger.debug("Faster-Whisper health check failed: %s", exc)
            return False

    def last_error(self) -> Optional[str]:
        """Return the last model load or transcription error, if any."""
        return self._last_error

    def supported_formats(self) -> List[str]:
        """Supported audio formats (same as ffmpeg/Whisper)."""
        return ["wav", "mp3", "m4a", "ogg", "flac", "webm"]
