"""Tests for the Piper TTS backend (local neural voices, incl. Uzbek)."""

from __future__ import annotations

import types
import wave

import pytest

from openjarvis.core.registry import TTSRegistry
from openjarvis.speech import piper_tts
from openjarvis.speech.piper_tts import PiperTTSBackend


class _FakeSynthesisConfig:
    def __init__(self, speaker_id=None, length_scale=None, **kwargs):
        self.length_scale = length_scale


class _FakeVoice:
    loaded: list[str] = []
    synced: list[tuple[str, _FakeSynthesisConfig]] = []

    def __init__(self, path: str) -> None:
        self.path = path

    @classmethod
    def load(cls, model_path: str, use_cuda: bool = False):
        cls.loaded.append(model_path)
        return cls(model_path)

    def synthesize_wav(self, text, wav_file, syn_config=None, set_wav_format=True):
        type(self).synced.append((text, syn_config))
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(22050)
        wav_file.writeframes(b"\x00\x00" * 22050)  # one second of silence


def _fake_piper() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        PiperVoice=_FakeVoice,
        SynthesisConfig=_FakeSynthesisConfig,
    )


@pytest.fixture
def voice_dir(tmp_path):
    (tmp_path / "uz_UZ-cv30fd02-medium.onnx").write_bytes(b"model")
    (tmp_path / "uz_UZ-cv30fd02-medium.onnx.json").write_text("{}")
    (tmp_path / "en_US-test-medium.onnx").write_bytes(b"model")
    return tmp_path


@pytest.fixture
def fake_piper(monkeypatch):
    _FakeVoice.loaded = []
    _FakeVoice.synced = []
    monkeypatch.setattr(piper_tts, "_import_piper", _fake_piper)
    return _fake_piper


def test_piper_registered():
    TTSRegistry.register_value("piper", PiperTTSBackend)
    assert TTSRegistry.contains("piper")


def test_piper_is_in_discovery_order_with_uzbek_default():
    from openjarvis.speech._tts_discovery import (
        BACKEND_DEFAULT_VOICE,
        TTS_BACKEND_ORDER,
    )

    assert "piper" in TTS_BACKEND_ORDER
    assert TTS_BACKEND_ORDER.index("piper") < TTS_BACKEND_ORDER.index("openai_tts")
    assert BACKEND_DEFAULT_VOICE["piper"] == "uz_UZ-cv30fd02-medium"


def test_available_voices_lists_onnx_stems(voice_dir):
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    assert backend.available_voices() == [
        "en_US-test-medium",
        "uz_UZ-cv30fd02-medium",
    ]


def test_available_voices_missing_dir_is_empty(tmp_path):
    backend = PiperTTSBackend(model_dir=str(tmp_path / "missing"))
    assert backend.available_voices() == []
    assert backend.available() is False


def test_available_requires_package_and_voice(voice_dir, monkeypatch):
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    monkeypatch.setattr(
        piper_tts.importlib.util, "find_spec", lambda name: object()
    )
    assert backend.available() is True
    monkeypatch.setattr(piper_tts.importlib.util, "find_spec", lambda name: None)
    assert backend.available() is False


def test_default_voice_prefers_uzbek_when_present(voice_dir, fake_piper):
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    result = backend.synthesize("Salom")
    assert result.voice_id == "uz_UZ-cv30fd02-medium"
    assert result.metadata["model"].endswith("uz_UZ-cv30fd02-medium.onnx")
    assert _FakeVoice.loaded == [str(voice_dir / "uz_UZ-cv30fd02-medium.onnx")]


def test_default_voice_falls_back_to_first_installed(tmp_path, fake_piper):
    (tmp_path / "en_US-test-medium.onnx").write_bytes(b"model")
    backend = PiperTTSBackend(model_dir=str(tmp_path))
    result = backend.synthesize("Hello")
    assert result.voice_id == "en_US-test-medium"


def test_synthesize_returns_wav_from_piper(voice_dir, fake_piper):
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    result = backend.synthesize(
        "Salom, men Jarvisman.", voice_id="uz_UZ-cv30fd02-medium"
    )

    assert result.format == "wav"
    assert result.sample_rate == 22050
    assert result.voice_id == "uz_UZ-cv30fd02-medium"
    assert result.duration_seconds == pytest.approx(1.0)
    assert result.metadata["backend"] == "piper"
    assert result.audio[:4] == b"RIFF"
    with wave.open(__import__("io").BytesIO(result.audio), "rb") as wf:
        assert wf.getframerate() == 22050
        assert wf.getnchannels() == 1


def test_speed_maps_to_inverse_length_scale(voice_dir, fake_piper):
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    backend.synthesize("Tez", speed=2.0)
    _, config = _FakeVoice.synced[-1]
    assert config.length_scale == pytest.approx(0.5)

    backend.synthesize("Sekin", speed=0.5)
    _, config = _FakeVoice.synced[-1]
    assert config.length_scale == pytest.approx(2.0)


def test_voice_loaded_once_and_reused(voice_dir, fake_piper):
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    backend.synthesize("Bir")
    backend.synthesize("Ikki")
    assert len(_FakeVoice.loaded) == 1


def test_missing_voice_raises_actionable_error(voice_dir, fake_piper):
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    with pytest.raises(RuntimeError) as exc_info:
        backend.synthesize("Salom", voice_id="not-installed")
    message = str(exc_info.value)
    assert "not-installed" in message
    assert "uz_UZ-cv30fd02-medium" in message


def test_no_voices_raises_with_directory_hint(tmp_path, fake_piper):
    backend = PiperTTSBackend(model_dir=str(tmp_path))
    with pytest.raises(RuntimeError, match="OPENJARVIS_PIPER_DIR"):
        backend.synthesize("Salom")


def test_empty_text_returns_empty_audio_without_loading(voice_dir, fake_piper):
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    result = backend.synthesize("   ")
    assert result.audio == b""
    assert _FakeVoice.loaded == []


def test_warm_loads_and_synthesizes_short_utterance(voice_dir, fake_piper):
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    assert backend.warm() is True
    assert len(_FakeVoice.loaded) == 1
    assert _FakeVoice.synced[-1][0] == "."


def test_env_var_overrides_voice_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENJARVIS_PIPER_DIR", str(tmp_path))
    assert piper_tts.default_voice_dir() == tmp_path


def test_health_false_when_package_missing(voice_dir, monkeypatch):
    def fail_import():
        raise ImportError("piper-tts not installed")

    monkeypatch.setattr(piper_tts, "_import_piper", fail_import)
    backend = PiperTTSBackend(model_dir=str(voice_dir))
    assert backend.health() is False
