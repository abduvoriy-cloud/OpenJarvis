"""openWakeWord adapter with real, local ONNX inference.

Status
------
Real recognition is **implemented**: :class:`OpenWakeWordDetector` loads the
official ``hey_jarvis`` ONNX model plus openWakeWord's two shared feature
models (melspectrogram + Google speech-embedding) from a local directory and
scores 80 ms frames entirely on CPU through the already-installed
``onnxruntime``.

Invariants this module keeps
----------------------------
* **No implicit download.** Every path is supplied explicitly
  (:data:`DEFAULT_MODEL_DIRS` is only *searched* by the probe). openWakeWord's
  own ``download_models()`` is never called, so a missing file is an error, not
  a fetch.
* **No fake positives.** Every failure path raises; ``process`` never returns
  ``detected=True`` on an error.
* **No device, thread, file write, or network access.** Loading reads three
  local files; nothing else. ``sounddevice`` is never imported here.
* **Stable decisions, not bit-identical scores.** openWakeWord seeds its rolling
  feature buffer with ``np.random.randint`` in ``__init__`` *and* ``reset``
  (``openwakeword/utils.py``, ``AudioFeatures``). A freshly loaded model
  therefore differs across the first ~10 frames of its warm-up. On the
  reference "Hey Jarvis" clip, 12 independent loads all detected at frame 9--10
  with a peak of ``0.9989``, while that first-hit score ranged 0.54--0.96.
  Seeding ``np.random`` before construction makes runs bit-identical, but this
  adapter does not do that: touching global RNG state is not an adapter's job.
  Do not assert exact scores on a fresh instance.

Assets and licensing
--------------------
The pretrained models are published by the openWakeWord project
(https://github.com/dscripka/openWakeWord, Apache-2.0) as GitHub release
assets under tag ``v0.5.1``:

* ``melspectrogram.onnx``
* ``embedding_model.onnx``
* ``hey_jarvis_v0.1.onnx``

They are not redistributed with this project; they are downloaded once by an
operator and hash-verified (the expected SHA-256 digests are asserted by
``tests/speech/test_openwakeword.py``). Verify the upstream license wording
before redistributing any of these files yourself.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from openjarvis.speech._import_guard import HEAVY_IMPORT_LOCK
from openjarvis.speech._wake_word import (
    AudioFrame,
    DetectionResult,
    DetectorError,
    FrameInput,
    FrameSpec,
    InvalidFrameError,
    WakeWordDetector,
)

#: openWakeWord consumes 80 ms of 16 kHz mono int16 audio per inference step.
#: 16000 * 0.08 = 1280 samples = 2560 bytes.
OPENWAKEWORD_FRAME_SAMPLES = 1280
OPENWAKEWORD_FRAME_BYTES = OPENWAKEWORD_FRAME_SAMPLES * 2

#: Files openWakeWord uses. Used to report availability and to locate assets.
_EXPECTED_MODEL_SUFFIXES = (".onnx", ".tflite")

#: The wake-word model this adapter recognizes.
DEFAULT_WAKE_MODEL = "hey_jarvis_v0.1.onnx"

#: Runtime detection threshold. The installed ``hey_jarvis`` model answers to
#: both "Hey Jarvis" and bare "Jarvis"; live bare-"Jarvis" wakes were observed
#: just above 0.5 (0.502/0.503). The default sits above that observed
#: floor (0.55) so room noise / TV cannot self-trigger the assistant;
#: a soft wake that only reaches 0.50-0.54 still fires via 3 consecutive
#: frames at/above the confirm threshold (see below).
#: Measured silence/white-noise peaks stay well below this (0.0001 / 0.26).
DEFAULT_WAKE_THRESHOLD = 0.55

#: Secondary, deliberately weaker path for a soft wake phrase whose score
#: never reaches :data:`DEFAULT_WAKE_THRESHOLD` on any single frame. The model
#: often ramps through the 0.3 range before peaking; requiring two consecutive
#: frames at this level catches the soft "Jarvis" the owner reported missing
#: without turning a lone noise spike into a wake. Synthesized negative
#: sentences (including ones mentioning "Jarvis") peaked at 0.230 and never
#: reached 0.3 for even one frame.
DEFAULT_WAKE_CONFIRM_THRESHOLD = 0.45

#: Consecutive frames at or above :data:`DEFAULT_WAKE_CONFIRM_THRESHOLD`
#: required for the sustained low-confidence path. Below 2 this is disabled.
DEFAULT_WAKE_CONFIRM_FRAMES = 3

#: Consecutive frames at or above :data:`DEFAULT_WAKE_THRESHOLD` required before
#: a high-confidence frame fires. A real spoken wake phrase produces a plateau
#: of 4-8 high frames (measured on the installed model: 0.739, 0.991, 0.999,
#: 0.979 for bare "Jarvis"), while room noise / TV / a bump can spike a single
#: frame to 0.55-0.70. Requiring three consecutive frames rejects those
#: single-frame false wakes and delays a real wake by only ~160 ms.
DEFAULT_WAKE_HIGH_CONFIRM_FRAMES = 3

#: Silence frames fed through the rolling buffer after :meth:`reset` so the
#: model's ~16-frame (~1.28 s) window is full of silence embeddings instead of
#: the random seed left by upstream's reset. Measured on the installed model:
#: feeding 16 zero frames raised the synthesized bare-"Jarvis" peak from 0.828
#: to 0.946 without moving the detection frame.
DEFAULT_WAKE_PRIME_FRAMES = 16

#: Shared feature-extraction assets openWakeWord requires alongside any wake
#: model. Without both, ``openwakeword.Model`` cannot run a single frame.
FEATURE_MODELS = ("melspectrogram.onnx", "embedding_model.onnx")

#: Where models are expected when installed for this project. Searched only;
#: nothing is ever written here by this module.
DEFAULT_MODEL_DIRS = (Path.home() / ".openjarvis" / "models" / "openwakeword",)


class DetectorUnavailableError(DetectorError):
    """Raised when a detector's backing dependency or model is absent.

    Distinct from :class:`~openjarvis.speech._wake_word.DetectorNotLoadedError`
    so callers can tell "you forgot to call load()" apart from "this machine
    cannot run recognition at all".
    """


@dataclass(frozen=True, slots=True)
class DetectorAvailability:
    """Result of probing for a real detector. Never raises, never downloads."""

    available: bool
    package_present: bool
    model_paths: tuple[str, ...]
    reason: str = ""
    missing_assets: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "package_present": self.package_present,
            "model_paths": list(self.model_paths),
            "reason": self.reason,
            "missing_assets": list(self.missing_assets),
        }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_model_paths(
    model_dir: Optional[Path] = None,
    wake_model: str = DEFAULT_WAKE_MODEL,
) -> tuple[Path, Path, Path]:
    """Return ``(wake, melspec, embedding)`` paths for *model_dir*.

    Pure path arithmetic -- existence is *not* checked here, so a caller can
    report precisely which files are missing.
    """
    base = Path(model_dir) if model_dir is not None else DEFAULT_MODEL_DIRS[0]
    return (
        base / wake_model,
        base / FEATURE_MODELS[0],
        base / FEATURE_MODELS[1],
    )


def probe_openwakeword(
    *,
    model_dirs: Optional[tuple[Path, ...]] = None,
    extra_model_paths: tuple[Path, ...] = (),
    wake_model: str = DEFAULT_WAKE_MODEL,
) -> DetectorAvailability:
    """Report whether real wake-word recognition could run right now.

    Performs **no** import side effects beyond a spec lookup, opens **no**
    device, and downloads **nothing**. A returned ``available=False`` is a
    normal state -- not an error -- and every caller must treat it as
    "recognition is off".

    ``available`` is stricter than "some file exists": the *complete* triple
    (wake model + both feature models) must be present, because openWakeWord
    cannot score a frame without the feature models.
    """
    package_present = importlib.util.find_spec("openwakeword") is not None

    dirs = DEFAULT_MODEL_DIRS if model_dirs is None else model_dirs

    found: list[str] = []
    for candidate in extra_model_paths:
        if candidate.is_file() and candidate.suffix.lower() in _EXPECTED_MODEL_SUFFIXES:
            found.append(str(candidate))

    # A complete set is looked for in each directory in order.
    complete_dir: Optional[Path] = None
    #: Best-effort report of what this directory lacks, for the *first*
    #: readable directory that holds any of the required files.
    missing: tuple[str, ...] = (wake_model, *FEATURE_MODELS)
    seeded = False

    for directory in dirs:
        try:
            if not directory.is_dir():
                continue
            entries = set(os.listdir(directory))
        except OSError:
            # An unreadable model directory is simply "no models here".
            continue
        for entry in sorted(entries):
            if entry.lower().endswith(_EXPECTED_MODEL_SUFFIXES):
                found.append(str(directory / entry))
        needed = (wake_model, *FEATURE_MODELS)
        absent = tuple(name for name in needed if name not in entries)
        if not seeded and any(name in entries for name in needed):
            missing = absent
            seeded = True
        if not absent and complete_dir is None:
            complete_dir = directory
            missing = ()
            seeded = True

    if not package_present and not found:
        reason = (
            "openwakeword is not installed and no local model file was found; "
            "recognition is unavailable (nothing was downloaded)"
        )
    elif not package_present:
        reason = (
            "model file present but the openwakeword package is not installed; "
            "recognition is unavailable"
        )
    elif complete_dir is None:
        missing_text = ", ".join(missing) if missing else "model set incomplete"
        reason = (
            "openwakeword is installed but the required local model set is "
            f"incomplete (missing: {missing_text}); nothing was downloaded"
        )
    else:
        reason = ""

    return DetectorAvailability(
        available=package_present and complete_dir is not None,
        package_present=package_present,
        model_paths=tuple(found),
        reason=reason,
        missing_assets=missing,
    )


class OpenWakeWordDetector(WakeWordDetector):
    """Real openWakeWord detector for the official ``hey_jarvis`` model.

    Scoring is done by ``openwakeword.Model`` on CPU. The class owns nothing
    but its own inference sessions: it does not open the microphone, spawn
    threads, or write files.

    Parameters
    ----------
    model_dir:
        Directory holding ``hey_jarvis_v0.1.onnx`` plus the two feature models.
        Defaults to :data:`DEFAULT_MODEL_DIRS`' first entry.
    wake_model:
        Model filename within *model_dir*.
    spec:
        Frame format. Must match openWakeWord's 80 ms / 16 kHz mono contract.
    threshold:
        Score in ``(0, 1]`` above which a frame counts as a detection.
    confirm_threshold:
        Lower score that, sustained for ``confirm_frames`` consecutive frames,
        also counts as a detection. Never exceeds *threshold*.
    confirm_frames:
        Consecutive frames at or above *confirm_threshold* required for the
        sustained path. Values below 2 disable it.
    high_confirm_frames:
        Consecutive frames at or above *threshold* required before a
        high-confidence frame fires. Rejects single-frame noise spikes; a
        value of 1 restores immediate detection.
    availability:
        Pre-computed probe result, for tests and callers that already probed.
    """

    detector_id = "openwakeword-hey-jarvis"

    def __init__(
        self,
        *,
        model_dir: Optional[Path] = None,
        wake_model: str = DEFAULT_WAKE_MODEL,
        spec: Optional[FrameSpec] = None,
        threshold: float = DEFAULT_WAKE_THRESHOLD,
        confirm_threshold: float = DEFAULT_WAKE_CONFIRM_THRESHOLD,
        confirm_frames: int = DEFAULT_WAKE_CONFIRM_FRAMES,
        high_confirm_frames: int = DEFAULT_WAKE_HIGH_CONFIRM_FRAMES,
        availability: Optional[DetectorAvailability] = None,
    ) -> None:
        super().__init__(spec or FrameSpec())
        if not (0.0 < threshold <= 1.0):
            raise ValueError("threshold must be in (0.0, 1.0]")
        if not (0.0 < confirm_threshold <= 1.0):
            raise ValueError("confirm_threshold must be in (0.0, 1.0]")
        if int(confirm_frames) < 0:
            raise ValueError("confirm_frames must be non-negative")
        if int(high_confirm_frames) < 1:
            raise ValueError("high_confirm_frames must be at least 1")
        self._wake_model = wake_model
        self._wake_path, self._melspec_path, self._embedding_path = resolve_model_paths(
            model_dir, wake_model
        )
        self._threshold = float(threshold)
        self._confirm_threshold = min(float(confirm_threshold), self._threshold)
        self._confirm_frames = int(confirm_frames)
        self._confirm_streak = 0
        self._high_confirm_frames = int(high_confirm_frames)
        self._high_streak = 0
        self._model: Any = None
        self._frames_seen = 0
        if availability is None:
            searched = (
                (Path(model_dir),) if model_dir is not None else DEFAULT_MODEL_DIRS
            )
            availability = probe_openwakeword(
                model_dirs=searched, wake_model=wake_model
            )
        self._availability = availability

    # -- introspection -----------------------------------------------------

    @property
    def availability(self) -> DetectorAvailability:
        return self._availability

    @property
    def threshold(self) -> float:
        return self._threshold

    @property
    def confirm_threshold(self) -> float:
        return self._confirm_threshold

    @property
    def confirm_frames(self) -> int:
        return self._confirm_frames

    @property
    def high_confirm_frames(self) -> int:
        return self._high_confirm_frames

    @property
    def model_path(self) -> Path:
        return self._wake_path

    @property
    def frames_seen(self) -> int:
        return self._frames_seen

    # -- lifecycle ---------------------------------------------------------

    def load(self) -> None:
        """Load all three ONNX models from local files. Idempotent."""
        self._ensure_open()
        if self._loaded:
            return

        missing = [
            str(path)
            for path in (self._wake_path, self._melspec_path, self._embedding_path)
            if not path.is_file()
        ]
        if missing:
            raise DetectorUnavailableError(
                "required local model file(s) missing: "
                + ", ".join(missing)
                + " (nothing was downloaded)"
            )
        if importlib.util.find_spec("openwakeword") is None:
            raise DetectorUnavailableError(
                "openwakeword package is not installed; cannot run inference"
            )

        # Imported lazily so probing/status never pays for the import. The
        # guard serializes this import against Kokoro's PyTorch import; SciPy
        # (pulled in by openWakeWord's scikit-learn import) inspects torch
        # while importing and fails if torch is only partially initialized.
        with HEAVY_IMPORT_LOCK:
            import openwakeword  # noqa: F401
            from openwakeword.model import Model

        try:
            model = Model(
                wakeword_models=[str(self._wake_path)],
                inference_framework="onnx",
                melspec_model_path=str(self._melspec_path),
                embedding_model_path=str(self._embedding_path),
            )
        except Exception as exc:  # noqa: BLE001 - all load failures are terminal
            raise DetectorUnavailableError(
                f"failed to load openWakeWord models: {type(exc).__name__}: {exc}"
            ) from exc

        self._model = model
        self._frames_seen = 0
        self._confirm_streak = 0
        self._loaded = True

    def process(self, frame: FrameInput) -> DetectionResult:
        """Score exactly one 80 ms frame and return a structured decision."""
        self._ensure_ready()
        resolved = self._coerce_frame(frame)
        if len(resolved.payload) != OPENWAKEWORD_FRAME_BYTES:
            raise InvalidFrameError(
                "openWakeWord needs exactly "
                f"{OPENWAKEWORD_FRAME_BYTES} bytes (80 ms) per step, got "
                f"{len(resolved.payload)}"
            )

        import numpy as np

        samples = np.frombuffer(resolved.payload, dtype=np.int16)
        try:
            predictions = self._model.predict(samples)
        except Exception as exc:  # noqa: BLE001 - a failed inference is not a wake
            raise DetectorError(
                f"openWakeWord inference failed: {type(exc).__name__}: {exc}"
            ) from exc

        score = float(max(predictions.values())) if predictions else 0.0
        self._frames_seen += 1
        detected = False
        reason = "below-threshold"
        if score >= self._threshold:
            self._confirm_streak = 0
            self._high_streak += 1
            if self._high_streak >= self._high_confirm_frames:
                self._high_streak = 0
                detected = True
                reason = "above-threshold"
            else:
                reason = "confirming-high"
        elif (
            self._confirm_frames >= 2
            and score >= self._confirm_threshold
        ):
            self._high_streak = 0
            self._confirm_streak += 1
            if self._confirm_streak >= self._confirm_frames:
                self._confirm_streak = 0
                detected = True
                reason = "sustained-low-score"
        else:
            self._high_streak = 0
            self._confirm_streak = 0

        return DetectionResult(
            detected=detected,
            score=score,
            threshold=self._threshold,
            frame_index=self._frames_seen,
            duration_seconds=resolved.duration_seconds,
            reason=reason,
        )

    def reset(self) -> None:
        """Clear rolling audio/prediction state without reloading the models.

        Delegates to ``openwakeword.Model.reset``, which also re-seeds the
        feature buffer from the global numpy RNG -- so post-reset scores are
        not bit-identical to a previous session's, by upstream design. Call
        :meth:`prime` after this when real audio is about to be scored.
        """
        self._ensure_open()
        self._frames_seen = 0
        self._confirm_streak = 0
        self._high_streak = 0
        if self._model is not None:
            self._model.reset()

    def prime(self, frames: int = DEFAULT_WAKE_PRIME_FRAMES) -> int:
        """Feed silence through the rolling feature buffer after a reset.

        ``reset()`` re-seeds openWakeWord's feature buffer with random
        embeddings, and the classifier scores the last ~16 frames. Without
        priming, the first ~1.28 s of real audio after every reset is scored
        against that noise, which is why a short bare "Jarvis" uttered right
        after the listener returned to standby could be missed.

        Zero frames update only the model's rolling buffer: ``frames_seen``,
        the sustain streak and the decision path are untouched, and no
        detection is ever reported. Returns the number of frames fed.
        """
        self._ensure_ready()
        count = max(0, int(frames))
        if count == 0 or self._model is None:
            return 0

        import numpy as np

        silent = np.zeros(OPENWAKEWORD_FRAME_SAMPLES, dtype=np.int16)
        for _ in range(count):
            try:
                self._model.predict(silent)
            except Exception as exc:  # noqa: BLE001 - priming is inference
                raise DetectorError(
                    "openWakeWord priming failed: "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
        return count

    def close(self) -> None:
        if self._closed:
            return
        self._model = None
        self._frames_seen = 0
        self._confirm_streak = 0
        self._loaded = False
        self._closed = True


def frame_size_bytes(spec: Optional[FrameSpec] = None) -> int:
    """Bytes in one openWakeWord inference step for *spec*."""
    active = spec or FrameSpec()
    if active.sample_rate != 16000:
        raise ValueError("openWakeWord requires 16 kHz audio")
    samples = int(active.sample_rate * 0.08)
    return samples * active.bytes_per_frame


def validate_openwakeword_frame(frame: AudioFrame) -> None:
    """Reject frames openWakeWord cannot consume, with a specific reason."""
    if frame.sample_rate != 16000:
        raise ValueError(
            f"openWakeWord requires 16000 Hz, got {frame.sample_rate} Hz"
        )
    if frame.channels != 1:
        raise ValueError(f"openWakeWord requires mono, got {frame.channels}ch")
    if frame.dtype != "int16":
        raise ValueError(f"openWakeWord requires int16, got {frame.dtype}")
    if len(frame.payload) != OPENWAKEWORD_FRAME_BYTES:
        raise ValueError(
            "openWakeWord needs exactly "
            f"{OPENWAKEWORD_FRAME_BYTES} bytes (80 ms) per step, got "
            f"{len(frame.payload)}"
        )


def hash_model_assets(model_dir: Optional[Path] = None) -> dict[str, str]:
    """SHA-256 of each installed asset. Read-only; missing files are skipped."""
    base = Path(model_dir) if model_dir is not None else DEFAULT_MODEL_DIRS[0]
    digests: dict[str, str] = {}
    for name in (DEFAULT_WAKE_MODEL, *FEATURE_MODELS):
        path = base / name
        if path.is_file():
            digests[name] = _sha256(path)
    return digests


__all__ = [
    "DEFAULT_MODEL_DIRS",
    "DEFAULT_WAKE_CONFIRM_FRAMES",
    "DEFAULT_WAKE_CONFIRM_THRESHOLD",
    "DEFAULT_WAKE_HIGH_CONFIRM_FRAMES",
    "DEFAULT_WAKE_MODEL",
    "DEFAULT_WAKE_PRIME_FRAMES",
    "DEFAULT_WAKE_THRESHOLD",
    "DetectorAvailability",
    "DetectorUnavailableError",
    "FEATURE_MODELS",
    "OPENWAKEWORD_FRAME_BYTES",
    "OPENWAKEWORD_FRAME_SAMPLES",
    "OpenWakeWordDetector",
    "frame_size_bytes",
    "hash_model_assets",
    "probe_openwakeword",
    "resolve_model_paths",
    "validate_openwakeword_frame",
]
