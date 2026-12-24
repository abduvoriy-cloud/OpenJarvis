"""A local-transcription request must never resolve to a cloud backend."""

from __future__ import annotations

import pytest

from openjarvis.core.config import JarvisConfig, SpeechConfig
from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech import _stubs
from openjarvis.speech._discovery import (
    get_local_speech_backend,
    get_speech_backend,
)


class _LocalBackend(_stubs.SpeechBackend):
    backend_id = "fake-local"
    is_local = True

    def __init__(self):
        self.healthy = True

    def transcribe(self, audio, *, format="wav", language=None, hotwords=None):
        return _stubs.TranscriptionResult(text="local")

    def health(self):
        return self.healthy

    def supported_formats(self):
        return ["wav"]


class _CloudBackend(_stubs.SpeechBackend):
    backend_id = "fake-cloud"
    # Deliberately does not set is_local: the default must be "remote".

    def transcribe(self, audio, *, format="wav", language=None, hotwords=None):
        return _stubs.TranscriptionResult(text="cloud")

    def health(self):
        return True

    def supported_formats(self):
        return ["wav"]


@pytest.fixture(autouse=True)
def _register_fakes(monkeypatch):
    import openjarvis.speech  # noqa: F401
    from openjarvis.speech import _discovery

    # The fake backends have to participate in discovery order, or the local
    # resolver would only ever look at the real faster-whisper key.
    monkeypatch.setattr(
        _discovery, "DISCOVERY_ORDER", ["fake-local", "fake-cloud"]
    )
    for key, cls in (("fake-local", _LocalBackend), ("fake-cloud", _CloudBackend)):
        SpeechRegistry._entries().pop(key, None)
        SpeechRegistry.register_value(key, cls)
    yield
    for key in ("fake-local", "fake-cloud"):
        SpeechRegistry._entries().pop(key, None)


def _config(backend: str) -> JarvisConfig:
    config = JarvisConfig()
    config.speech = SpeechConfig(backend=backend)
    return config


def test_the_base_backend_is_not_local_by_default():
    assert _stubs.SpeechBackend.is_local is False
    assert _CloudBackend.is_local is False


def test_a_local_request_ignores_a_configured_cloud_backend():
    """The whole point: speech.backend = fake-cloud must not win."""
    backend = get_local_speech_backend(_config("fake-cloud"))

    assert backend is not None
    assert backend.backend_id == "fake-local"


def test_get_speech_backend_still_honours_the_configured_cloud_backend():
    """The ordinary path must keep its old behaviour."""
    backend = get_speech_backend(_config("fake-cloud"))

    assert backend is not None
    assert backend.backend_id == "fake-cloud"


def test_an_unhealthy_local_backend_is_not_returned():
    class _Sick(_LocalBackend):
        backend_id = "fake-local"

        def health(self):
            return False

    SpeechRegistry._entries().pop("fake-local")
    SpeechRegistry.register_value("fake-local", _Sick)
    try:
        assert get_local_speech_backend(_config("fake-cloud")) is None
    finally:
        SpeechRegistry._entries().pop("fake-local", None)
        SpeechRegistry.register_value("fake-local", _LocalBackend)
