"""Tests for the measured per-model GPU offload profile."""

from __future__ import annotations

import pytest

from openjarvis.engine.offload import (
    ALL_LAYERS,
    MEASURED_OFFLOAD,
    normalize_model_id,
    resolve_num_gpu,
)


def test_profile_matches_measured_values() -> None:
    """The table must stay in sync with the measured values, not drift.

    2026-12-18: ``qwen3.5:4b`` is CPU-only (0). Forcing all 33 layers on this
    RTX 2050 measured 3.4-3.9 tok/s (GPU memory clock capped at 810 MHz) versus
    10.7 tok/s on CPU, so the previous ``33`` entry was actively harmful here.
    """
    assert MEASURED_OFFLOAD["qwen3.5:2b"] == 25
    assert MEASURED_OFFLOAD["qwen3.5:4b"] == 0
    assert MEASURED_OFFLOAD["qwen3.5:9b"] == 20


def test_gpu_placement_can_still_be_forced_with_the_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hosts where the GPU path is healthy can restore full offload."""
    monkeypatch.setenv("JARVIS_NUM_GPU", "33")
    assert resolve_num_gpu("qwen3.5:4b") == 33


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("qwen3.5:4b", "qwen3.5:4b"),
        ("  Qwen3.5:4B  ", "qwen3.5:4b"),
        ("qwen3.5:4b@sha256:deadbeef", "qwen3.5:4b"),
        ("", ""),
    ],
)
def test_normalize_model_id(raw: str, expected: str) -> None:
    assert normalize_model_id(raw) == expected


@pytest.mark.parametrize(
    "model_id,expected",
    [
        ("qwen3.5:2b", 25),
        ("qwen3.5:4b", 0),
        ("qwen3.5:9b", 20),
        ("Qwen3.5:4B@sha256:abc", 0),
    ],
)
def test_resolves_known_models(model_id: str, expected: int) -> None:
    assert resolve_num_gpu(model_id) == expected


def test_unknown_model_never_invents_a_value() -> None:
    """An unmeasured model must get no num_gpu at all, not a borrowed guess."""
    assert resolve_num_gpu("llama3:8b") is None
    assert resolve_num_gpu("") is None


def test_global_env_override_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_NUM_GPU", "7")
    assert resolve_num_gpu("qwen3.5:4b") == 7


def test_global_env_all_means_every_layer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_NUM_GPU", "all")
    assert resolve_num_gpu("qwen3.5:9b") == ALL_LAYERS


def test_invalid_global_env_falls_through_to_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_NUM_GPU", "not-a-number")
    assert resolve_num_gpu("qwen3.5:4b") == 0


def test_profile_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_OFFLOAD_PROFILE", "off")
    assert resolve_num_gpu("qwen3.5:4b") is None


def test_profile_can_be_replaced_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_OFFLOAD_PROFILE", "qwen3.5:4b=16")
    assert resolve_num_gpu("qwen3.5:4b") == 16
    assert resolve_num_gpu("qwen3.5:2b") is None


def test_explicit_profile_argument_beats_the_builtin_table() -> None:
    assert resolve_num_gpu("qwen3.5:4b", profile={"qwen3.5:4b": 12}) == 12
