"""Per-model GPU offload profile for Ollama, taken from measured evidence.

Phase 13 measured, on the reference laptop (RTX 2050, 4 GB), that Ollama's
auto-fit under-allocates badly on this hardware: its GPU memory probe times out
(``llama-server GPU discovery watchdog timed out``) and it then falls back to
stale numbers, leaving e.g. 9 of 33 layers on the CPU. Telling Ollama how many
layers to place produced both a large speed win and, more importantly, a
*reproducible* one: across 42 cold starts every explicit setting landed on the
same layer count and the same VRAM figure, while auto-fit varied.

The numbers below are those measurements, not guesses:

===========  ==========  =============  ==========  =========================
Model        num_gpu     decode tok/s   VRAM        Note
===========  ==========  =============  ==========  =========================
qwen3.5:2b   25 (all)    46.4           3139 MB     957 MB headroom
qwen3.5:4b   0 (CPU)     10.7           0 MB        2026-12-18 re-measurement
qwen3.5:9b   20          10.4           3759 MB     cannot fit fully
===========  ==========  =============  ==========  =========================

Re-measurement of ``qwen3.5:4b`` (2026-12-18, voice-finalization mission, same
RTX 2050 laptop, Ollama 0.40.23 with the ``llama-server`` runner): forcing the
Phase 13 ``num_gpu=33`` placed 33/33 layers on the card but left ~497 MiB of
model tensors in host memory, and with the GPU's memory clock capped at 810 MHz
(of 7001 max; ``SW Power Cap``/``SW Thermal Slowdown`` active) decode fell to
3.4-3.9 tok/s. CPU-only (``num_gpu=0``) measured 10.7 tok/s on the same model
and prompt, and the end-to-end voice follow-up improved from 4.0 s to 2.1 s to
first audio (13.0 s to 5.1 s total). Ollama also evicted the GPU-resident model
when idle, causing a reload on the next question. ``JARVIS_NUM_GPU=33`` still
restores GPU placement on a host where the card is healthy and exclusive.

Why apply this in the engine rather than at each call site: the whole value of
the measurement is that it happens on *every* request. A caller that forgets to
pass ``num_gpu`` silently gets auto-fit back, which is the slow, unstable path
this profile exists to avoid.

Deliberately narrow in scope: this module decides only how many layers to place.
It never changes which model runs, so it cannot smuggle a routing decision in
through the back door.
"""

from __future__ import annotations

import os
from typing import Dict, Mapping, Optional

#: Measured layer placement, keyed by normalised model id. Values are layer
#: counts, not percentages; Ollama clamps a value above the model's depth, so a
#: full-offload entry may exceed the real layer count harmlessly (Phase 13
#: verified ``num_gpu=33`` on the 25-layer 2B behaves identically to 25).
MEASURED_OFFLOAD: Dict[str, int] = {
    "qwen3.5:2b": 25,
    # 0 = CPU-only. On the reference laptop the GPU path is 3x slower for this
    # model (see module docstring); override with JARVIS_NUM_GPU where it is
    # not.
    "qwen3.5:4b": 0,
    "qwen3.5:9b": 20,
}

#: Values that mean "every layer", useful when a caller does not want to track
#: per-model depth. Ollama clamps, so it is safe for all three models above.
ALL_LAYERS = 999


def normalize_model_id(model_id: str) -> str:
    """Reduce a model reference to the form the profile is keyed by.

    Handles the shapes that reach this code: ``qwen3.5:4b``, a digest suffix
    (``qwen3.5:4b@sha256:...``), surrounding whitespace, and case differences.
    """
    text = (model_id or "").strip().lower()
    if not text:
        return ""
    # A pinned digest is not part of the profile key.
    text = text.split("@", 1)[0].strip()
    return text


def _profile() -> Mapping[str, int]:
    """The active profile, allowing it to be replaced wholesale for testing."""
    override = os.environ.get("JARVIS_OFFLOAD_PROFILE", "").strip()
    if not override or override.lower() in {"on", "1", "true", "default"}:
        return MEASURED_OFFLOAD
    if override.lower() in {"off", "0", "false", "none"}:
        return {}
    # ``model=layers,model=layers`` lets a host without this GPU-profile be
    # tuned without editing source.
    parsed: Dict[str, int] = {}
    for chunk in override.split(","):
        if "=" not in chunk:
            continue
        name, _, value = chunk.partition("=")
        key = normalize_model_id(name)
        try:
            parsed[key] = int(value)
        except ValueError:
            continue
    return parsed


def resolve_num_gpu(
    model_id: str,
    *,
    profile: Optional[Mapping[str, int]] = None,
) -> Optional[int]:
    """How many layers to ask Ollama to place on the GPU for *model_id*.

    Returns ``None`` when nothing is known about the model, which means "send no
    ``num_gpu`` and let Ollama decide" — the safe default for models this
    profile has no measurement for. Never invents a value.

    Resolution order:

    1. ``JARVIS_NUM_GPU`` — applies to every model, for a host-wide override.
    2. *profile* (or the built-in measured table), keyed by normalised id.
    3. ``None``.
    """
    global_override = os.environ.get("JARVIS_NUM_GPU", "").strip()
    if global_override:
        if global_override.lower() in {"-1", "all", "*"}:
            return ALL_LAYERS
        try:
            return int(global_override)
        except ValueError:
            pass  # fall through to the profile rather than crash a request

    table = profile if profile is not None else _profile()
    key = normalize_model_id(model_id)
    if not key:
        return None
    if key in table:
        return int(table[key])
    # Tolerate a tag-less reference such as ``qwen3.5`` only when exactly one
    # profile entry matches it; ambiguity must not pick arbitrarily.
    matches = [v for k, v in table.items() if k.split(":", 1)[0] == key]
    if len(matches) == 1:
        return int(matches[0])
    return None


__all__ = [
    "ALL_LAYERS",
    "MEASURED_OFFLOAD",
    "normalize_model_id",
    "resolve_num_gpu",
]
