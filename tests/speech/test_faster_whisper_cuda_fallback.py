"""Regression tests for the CTranslate2 CUDA preflight in faster-whisper.

The host this pipeline runs on reports one CUDA device but has no
``cublas64_12.dll``. Crucially, CTranslate2 **constructs** the model fine and
only fails on the first inference::

    RuntimeError: Library cublas64_12.dll is not found or cannot be loaded

So the CPU fallback must wrap the inference call, not the constructor. These
tests pin that behaviour without needing CTranslate2, a GPU, or a download.
"""

from __future__ import annotations

import types

import pytest

from openjarvis.speech import faster_whisper as fw


class FakeWhisperModel:
    """Fails the CUDA inference the way this host does; succeeds on CPU."""

    attempts: list[tuple[str, str]] = []
    infer_devices_failing: set[str] = set()
    error = "Library cublas64_12.dll is not found or cannot be loaded"

    def __init__(self, model_size, *, device, compute_type, **kwargs):
        type(self).attempts.append((device, compute_type))
        self.device = device

    def transcribe(self, path, **kwargs):
        if self.device in type(self).infer_devices_failing:
            raise RuntimeError(type(self).error)

        def segments():
            yield types.SimpleNamespace(
                text=" hello world", start=0.0, end=1.0
            )

        return segments(), types.SimpleNamespace(
            language="en", language_probability=0.99, duration=1.0
        )


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    FakeWhisperModel.attempts = []
    FakeWhisperModel.infer_devices_failing = set()
    FakeWhisperModel.error = "Library cublas64_12.dll is not found or cannot be loaded"
    monkeypatch.setattr(fw, "WhisperModel", FakeWhisperModel)
    # Keep compute-type negotiation deterministic and offline.
    monkeypatch.setattr(
        fw,
        "ctranslate2",
        types.SimpleNamespace(
            get_supported_compute_types=lambda device: {"float16", "int8"}
        ),
    )
    yield


def test_cuda_inference_failure_falls_back_to_cpu_and_retries():
    FakeWhisperModel.infer_devices_failing = {"auto"}
    backend = fw.FasterWhisperBackend(model_size="base", device="auto")

    result = backend.transcribe(b"RIFF", format="wav")

    assert result.text == "hello world"
    assert FakeWhisperModel.attempts == [("auto", "float16"), ("cpu", "int8")]
    # Remembered, so the broken CUDA path is attempted once per backend.
    assert backend._device == "cpu"  # noqa: SLF001


def test_the_fallback_is_not_repeated_on_every_transcription():
    FakeWhisperModel.infer_devices_failing = {"auto"}
    backend = fw.FasterWhisperBackend(model_size="base", device="auto")

    backend.transcribe(b"RIFF", format="wav")
    backend.transcribe(b"RIFF", format="wav")

    # One auto attempt + one CPU build; the second call reuses them.
    assert FakeWhisperModel.attempts == [("auto", "float16"), ("cpu", "int8")]


def test_an_explicit_cuda_device_does_not_silently_become_cpu():
    FakeWhisperModel.infer_devices_failing = {"cuda"}
    backend = fw.FasterWhisperBackend(model_size="base", device="cuda")

    with pytest.raises(RuntimeError, match="cublas"):
        backend.transcribe(b"RIFF", format="wav")

    assert FakeWhisperModel.attempts == [("cuda", "float16")]


def test_unrelated_inference_errors_are_not_masked_by_a_cpu_retry():
    FakeWhisperModel.infer_devices_failing = {"auto"}
    FakeWhisperModel.error = "audio decode failed"

    backend = fw.FasterWhisperBackend(model_size="base", device="auto")

    with pytest.raises(RuntimeError, match="decode failed"):
        backend.transcribe(b"RIFF", format="wav")

    assert FakeWhisperModel.attempts == [("auto", "float16")]


def test_last_error_is_cleared_after_a_successful_fallback():
    FakeWhisperModel.infer_devices_failing = {"auto"}
    backend = fw.FasterWhisperBackend(model_size="base", device="auto")

    backend.transcribe(b"RIFF", format="wav")

    assert backend.last_error() is None


@pytest.mark.parametrize(
    "message",
    [
        "Library cublas64_12.dll is not found or cannot be loaded",
        "Could not load library cudnn_cnn_infer64_8.dll",
        "no CUDA driver found",
        "libcuda.so.1: cannot open shared object file",
    ],
)
def test_cuda_library_detection_covers_the_known_messages(message):
    assert fw._is_missing_cuda_library(RuntimeError(message))  # noqa: SLF001


def test_detection_ignores_non_cuda_failures():
    assert not fw._is_missing_cuda_library(RuntimeError("disk full"))  # noqa: SLF001
    assert not fw._is_missing_cuda_library(ValueError("bad model size"))  # noqa: SLF001
