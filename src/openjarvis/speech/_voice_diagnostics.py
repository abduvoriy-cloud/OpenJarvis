"""One source of truth for "can this install actually do voice?".

Why this module exists
----------------------
Voice is assembled from four independent optional dependency sets (wake word,
STT, capture/playback, TTS). Before this module each layer failed separately and
late: ``jarvis doctor`` reported one "Speech backend" line, ``jarvis wake probe``
reported the detector, and nothing reported capture or playback at all. The
result observed on a real install was the worst shape for a user -- JARVIS
started, the wake word never fired, and no single command said *why*.

The rules this module keeps:

* **Read-only.** It performs ``importlib.util.find_spec`` lookups and file
  existence checks. It imports no audio library, opens no device, downloads
  nothing, and writes nothing.
* **No false availability.** A capability is ``ready`` only when every package
  *and* every local model it needs is present. "Importable but no model" is
  reported as unavailable, because that combination fails at the first frame.
* **Actionable.** Every unavailable capability carries the exact missing import
  names and one install command the user can approve. Model assets are listed
  separately because no package install fetches them.
"""

from __future__ import annotations

import importlib.util
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

#: Extras a complete *local* voice stack needs. Kept beside the table below so a
#: change to either cannot silently leave the install hint stale.
VOICE_EXTRAS: tuple[str, ...] = ("voice", "speech", "wakeword")

#: Where openWakeWord assets are expected. Mirrors
#: ``_openwakeword.DEFAULT_MODEL_DIRS`` without importing it at module scope.
WAKE_MODEL_FILES: tuple[str, ...] = (
    "melspectrogram.onnx",
    "embedding_model.onnx",
    "hey_jarvis_v0.1.onnx",
)


@dataclass(frozen=True, slots=True)
class Capability:
    """One independently installable stage of the voice pipeline."""

    key: str
    label: str
    #: Import names that must resolve. ``av`` is faster-whisper's decoder.
    packages: tuple[str, ...]
    #: The pyproject extra that installs them.
    extra: str


@dataclass(frozen=True, slots=True)
class CapabilityReport:
    """Measured state of one capability. Never raises, never imports a backend."""

    key: str
    label: str
    ready: bool
    extra: str = ""
    missing_packages: tuple[str, ...] = ()
    missing_models: tuple[str, ...] = ()
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "ready": self.ready,
            "extra": self.extra,
            "missing_packages": list(self.missing_packages),
            "missing_models": list(self.missing_models),
            "reason": self.reason,
        }

    def line(self) -> str:
        """One-line status, in the shape ``jarvis doctor`` prints."""
        if self.ready:
            return f"{self.label}: ready"
        detail = self.reason or "unavailable"
        return f"{self.label}: unavailable ({detail})"


#: The four stages, in pipeline order. ``numpy`` is a core dependency, so it is
#: not listed; ``soundfile`` is, because ``play_wav`` decodes through it.
CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        key="wake",
        label="Wake word",
        packages=("openwakeword", "onnxruntime"),
        extra="wakeword",
    ),
    Capability(
        key="capture",
        label="Microphone capture",
        packages=("sounddevice", "soundfile"),
        extra="speech",
    ),
    Capability(
        key="stt",
        label="Speech to text",
        packages=("faster_whisper", "av"),
        extra="speech",
    ),
    Capability(
        key="tts",
        label="Text to speech (local)",
        packages=("kokoro", "soundfile", "sounddevice"),
        extra="voice",
    ),
)


def module_available(name: str) -> bool:
    """True when *name* can be imported, without importing it.

    ``find_spec`` can raise for a malformed name or a partially initialised
    parent package; a diagnostics probe must never be the thing that crashes.
    """
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def install_command() -> str:
    """The one command that would install every local voice extra.

    The command has to match how *this* install was created. A uv-managed venv
    deliberately contains no ``pip``, so the classic ``pip install
    "openjarvis[voice,...]"`` advice fails there with ``No module named pip`` --
    an instruction that cannot execute is worse than no instruction. Two things
    are therefore detected instead of assumed:

    * whether ``uv`` is on ``PATH``;
    * the checkout that owns this module, so the extras are installed into the
      editable install that is actually running, not re-downloaded from PyPI
      (which may be a different version than the source tree).

    Detection is read-only: ``shutil.which`` and a file check. Nothing runs.
    """
    extras = ",".join(VOICE_EXTRAS)
    root = project_root()
    if shutil.which("uv"):
        if root is not None:
            return 'uv pip install -e "{}[{}]"'.format(root, extras)
        return 'uv pip install "openjarvis[{}]"'.format(extras)
    if root is not None:
        return 'pip install -e "{}[{}]"'.format(root, extras)
    return 'pip install "openjarvis[{}]"'.format(extras)


def project_root() -> Optional[str]:
    """The checkout containing this module, or ``None`` when installed normally.

    Found by walking up for a ``pyproject.toml`` that declares this project, so
    a stray ``pyproject.toml`` elsewhere on the path cannot be mistaken for it.
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "pyproject.toml"
        try:
            if not candidate.is_file():
                continue
            text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if 'name = "openjarvis"' in text.lower():
            return str(parent)
    return None


def model_install_hint() -> str:
    """Assets are downloaded by the operator, never by the application."""
    return (
        "Wake-word models are not downloaded automatically. Place "
        + ", ".join(WAKE_MODEL_FILES)
        + " in ~/.openjarvis/models/openwakeword/ (see `jarvis wake probe`)."
    )


def _wake_models_missing() -> tuple[str, ...]:
    """Which of the three model files are absent, using the detector's own probe.

    Reuses :func:`probe_openwakeword` rather than re-deriving the directory list:
    two copies of "where models live" is how a probe starts disagreeing with the
    loader it is supposed to describe.
    """
    try:
        from openjarvis.speech._openwakeword import probe_openwakeword

        availability = probe_openwakeword()
    except Exception:  # noqa: BLE001 - a probe must not fail the caller
        return WAKE_MODEL_FILES
    missing = tuple(availability.missing_assets)
    return missing


def _check(capability: Capability) -> CapabilityReport:
    missing = tuple(
        name for name in capability.packages if not module_available(name)
    )
    missing_models: tuple[str, ...] = ()
    if capability.key == "wake":
        # Only meaningful when the package is present: a missing package already
        # explains the failure, and reporting both buries the install step.
        if not missing:
            missing_models = _wake_models_missing()

    if missing:
        reason = "missing package(s): " + ", ".join(missing)
    elif missing_models:
        reason = "missing model(s): " + ", ".join(missing_models)
    else:
        reason = ""

    return CapabilityReport(
        key=capability.key,
        label=capability.label,
        ready=not missing and not missing_models,
        extra=capability.extra,
        missing_packages=missing,
        missing_models=missing_models,
        reason=reason,
    )


def check_capabilities(
    capabilities: Optional[Sequence[Capability]] = None,
) -> list[CapabilityReport]:
    """Probe every stage in pipeline order. Pure inspection."""
    return [_check(cap) for cap in (capabilities or CAPABILITIES)]


def voice_ready(reports: Optional[Sequence[CapabilityReport]] = None) -> bool:
    """True only when *every* stage can run. ``False`` is a normal state."""
    checked = list(reports) if reports is not None else check_capabilities()
    return bool(checked) and all(report.ready for report in checked)


def unavailable_keys(
    reports: Optional[Sequence[CapabilityReport]] = None,
) -> list[str]:
    """Keys of the stages that cannot run, for gating a wake session."""
    checked = list(reports) if reports is not None else check_capabilities()
    return [report.key for report in checked if not report.ready]


def blocked_reason(
    reports: Optional[Sequence[CapabilityReport]] = None,
    *,
    required: Sequence[str] = ("wake", "capture", "stt", "tts"),
) -> str:
    """A single sentence naming what blocks a voice session, or ``""``.

    ``required`` is explicit because a text-only host that only wants wake-word
    detection needs fewer stages than a full assistant session.
    """
    checked = {report.key: report for report in (
        reports if reports is not None else check_capabilities()
    )}
    missing = [
        checked[key] for key in required if key in checked and not checked[key].ready
    ]
    if not missing:
        return ""
    parts = [f"{report.label.lower()} ({report.reason})" for report in missing]
    return "voice is unavailable: " + "; ".join(parts)


def pip_bootstrap_hint() -> str:
    """Advice for a venv with neither ``uv`` nor ``pip``, or ``""`` when one exists.

    A uv-created venv has no pip by design, so ``pip install`` there fails with
    ``No module named pip``. When uv is also unavailable, ``ensurepip`` is the
    only way to make the printed command runnable.
    """
    if shutil.which("uv") or module_available("pip"):
        return ""
    return (
        "This environment has no pip. Run `python -m ensurepip --upgrade` first, "
        "or install uv (https://docs.astral.sh/uv/)."
    )


def summary_lines(
    reports: Optional[Sequence[CapabilityReport]] = None,
) -> list[str]:
    """Human-readable lines shared by ``jarvis doctor`` and ``jarvis wake probe``."""
    checked = list(reports) if reports is not None else check_capabilities()
    lines = [report.line() for report in checked]
    if not all(report.ready for report in checked):
        lines.append(f"Install every local voice extra with: {install_command()}")
        bootstrap = pip_bootstrap_hint()
        if bootstrap:
            lines.append(bootstrap)
        if any(report.missing_models for report in checked):
            lines.append(model_install_hint())
    return lines


__all__ = [
    "CAPABILITIES",
    "Capability",
    "CapabilityReport",
    "VOICE_EXTRAS",
    "WAKE_MODEL_FILES",
    "blocked_reason",
    "check_capabilities",
    "install_command",
    "model_install_hint",
    "module_available",
    "pip_bootstrap_hint",
    "project_root",
    "summary_lines",
    "unavailable_keys",
    "voice_ready",
]
