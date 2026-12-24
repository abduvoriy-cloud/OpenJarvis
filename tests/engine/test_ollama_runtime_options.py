"""Tests for Ollama runtime option wiring (num_ctx / num_gpu)."""

from __future__ import annotations

from openjarvis.engine.ollama import _ollama_request_options


def test_with_explicit_runtime_kwargs() -> None:
    opts = _ollama_request_options(
        temperature=0.5,
        max_tokens=512,
        kwargs={"num_ctx": 64000, "num_gpu": 12},
    )
    assert opts["num_ctx"] == 64000
    assert opts["num_gpu"] == 12


def test_default_num_ctx_when_omitted(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("JARVIS_NUM_CTX", "24576")
    opts = _ollama_request_options(
        temperature=0.7,
        max_tokens=1024,
        kwargs={},
    )
    assert opts["num_ctx"] == 24576
    assert "num_gpu" not in opts


# ---------------------------------------------------------------------------
# num_gpu comes from the measured per-model profile when the caller omits it.
# Without this the model silently falls back to Ollama's auto-fit, which Phase
# 13 measured as 3-4x slower and unstable on this hardware.
# ---------------------------------------------------------------------------


def test_profile_supplies_num_gpu_for_a_known_model() -> None:
    # 2026-12-18: the 4B is CPU-only in the measured profile (GPU measured
    # 3.4-3.9 tok/s on this capped RTX 2050 vs 10.7 tok/s on CPU). The option
    # must still be sent explicitly so Ollama does not fall back to auto-fit.
    opts = _ollama_request_options(
        temperature=0.0,
        max_tokens=64,
        kwargs={},
        model="qwen3.5:4b",
    )
    assert opts["num_gpu"] == 0


def test_explicit_num_gpu_still_wins_over_the_profile() -> None:
    opts = _ollama_request_options(
        temperature=0.0,
        max_tokens=64,
        kwargs={"num_gpu": 7},
        model="qwen3.5:4b",
    )
    assert opts["num_gpu"] == 7


def test_unknown_model_gets_no_num_gpu() -> None:
    opts = _ollama_request_options(
        temperature=0.0,
        max_tokens=64,
        kwargs={},
        model="llama3:8b",
    )
    assert "num_gpu" not in opts


def test_profile_can_be_disabled_without_touching_callers(
    monkeypatch,  # noqa: ANN001
) -> None:
    monkeypatch.setenv("JARVIS_OFFLOAD_PROFILE", "off")
    opts = _ollama_request_options(
        temperature=0.0,
        max_tokens=64,
        kwargs={},
        model="qwen3.5:4b",
    )
    assert "num_gpu" not in opts
