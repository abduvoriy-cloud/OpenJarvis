"""Language-aware TTS backend resolution.

Kokoro covers only a fixed set of languages and its default voice is English.
These tests pin the rule that a config asking for an unsupported pronunciation
language (for example Uzbek) switches to an installed matching Piper voice,
while explicit Piper/cloud choices are respected.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from openjarvis.speech import _tts_discovery as discovery


@dataclass
class _Speech:
    tts_backend: str = "kokoro"
    voice_id: str = "bm_george"
    voice_speed: float = 1.0
    language: str = "uz"


@dataclass
class _Config:
    speech: _Speech


def _touch_voices(directory, *names):
    for name in names:
        (directory / f"{name}.onnx").write_bytes(b"stub")
        (directory / f"{name}.onnx.json").write_text("{}", encoding="utf-8")


@pytest.fixture
def piper_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_PIPER_DIR", str(tmp_path))
    monkeypatch.setattr(discovery, "_piper_package_available", lambda: True)
    return tmp_path


def test_uzbek_language_switches_kokoro_to_installed_piper_voice(piper_dir):
    _touch_voices(piper_dir, "uz_UZ-cv30fd02-medium", "en_US-amy-medium")
    config = _Config(_Speech(language="uz", tts_backend="kokoro", voice_id="bm_george"))
    assert discovery.voice_preferences(config) == (
        "piper",
        "uz_UZ-cv30fd02-medium",
        1.0,
    )


def test_language_tag_region_is_ignored(piper_dir):
    _touch_voices(piper_dir, "uz_UZ-cv30fd02-medium")
    config = _Config(_Speech(language="uz_UZ", voice_speed=1.25))
    assert discovery.voice_preferences(config) == (
        "piper",
        "uz_UZ-cv30fd02-medium",
        1.25,
    )


def test_russian_language_picks_russian_voice(piper_dir):
    _touch_voices(piper_dir, "uz_UZ-cv30fd02-medium", "ru_RU-dmitri-medium")
    config = _Config(_Speech(language="ru"))
    assert discovery.voice_preferences(config)[:2] == (
        "piper",
        "ru_RU-dmitri-medium",
    )


@pytest.mark.parametrize("language", ["en", "en_US", "zh", "ja", "es", ""])
def test_languages_kokoro_supports_stay_on_kokoro(piper_dir, language):
    _touch_voices(piper_dir, "uz_UZ-cv30fd02-medium")
    config = _Config(_Speech(language=language))
    assert discovery.voice_preferences(config) == ("kokoro", "bm_george", 1.0)


def test_missing_voice_speed_uses_default(piper_dir):
    _touch_voices(piper_dir, "uz_UZ-cv30fd02-medium")
    config = _Config(_Speech(language="uz", voice_speed=None))
    assert discovery.voice_preferences(config) == (
        "piper",
        "uz_UZ-cv30fd02-medium",
        1.0,
    )


def test_missing_matching_voice_keeps_kokoro(piper_dir):
    _touch_voices(piper_dir, "en_US-amy-medium")
    config = _Config(_Speech(language="uz"))
    assert discovery.voice_preferences(config) == ("kokoro", "bm_george", 1.0)


def test_missing_piper_package_keeps_kokoro(piper_dir, monkeypatch):
    _touch_voices(piper_dir, "uz_UZ-cv30fd02-medium")
    monkeypatch.setattr(discovery, "_piper_package_available", lambda: False)
    config = _Config(_Speech(language="uz"))
    assert discovery.voice_preferences(config) == ("kokoro", "bm_george", 1.0)


def test_explicit_piper_backend_is_preserved(piper_dir):
    _touch_voices(piper_dir, "uz_UZ-cv30fd02-medium", "en_US-amy-medium")
    config = _Config(
        _Speech(
            tts_backend="piper",
            voice_id="en_US-amy-medium",
            language="en",
        )
    )
    assert discovery.voice_preferences(config) == (
        "piper",
        "en_US-amy-medium",
        1.0,
    )


@pytest.mark.parametrize("backend", ["openai_tts", "cartesia", "elevenlabs"])
def test_explicit_cloud_backend_is_preserved(piper_dir, backend):
    _touch_voices(piper_dir, "uz_UZ-cv30fd02-medium")
    config = _Config(
        _Speech(tts_backend=backend, voice_id="cloud-voice", language="uz")
    )
    assert discovery.voice_preferences(config) == (backend, "cloud-voice", 1.0)


def test_announce_uses_language_matched_piper_backend(piper_dir, monkeypatch):
    from openjarvis.speech import announce as announce_mod
    from openjarvis.speech.tts import TTSResult

    _touch_voices(piper_dir, "uz_UZ-cv30fd02-medium")
    seen = {}
    calls = []

    class Backend:
        backend_id = "piper"

        def synthesize(self, text, **kwargs):
            calls.append((text, kwargs))
            return TTSResult(audio=b"RIFF0000", format="wav", sample_rate=22050)

    def fake_get(preferred, attempted=None):
        seen["preferred"] = preferred
        return Backend()

    monkeypatch.setattr(discovery, "get_tts_backend", fake_get)
    monkeypatch.setattr(
        "openjarvis.speech.voice_io.play_wav", lambda audio, **kwargs: None
    )
    config = SimpleNamespace(
        speech=SimpleNamespace(
            tts_backend="kokoro",
            voice_id="bm_george",
            voice_speed=1.0,
            language="uz",
        )
    )

    assert announce_mod.announce("Salom", config=config) is True
    assert seen["preferred"] == "piper"
    assert calls[0][1]["voice_id"] == "uz_UZ-cv30fd02-medium"

def test_piper_synthesis_uses_clear_articulation_settings(monkeypatch, tmp_path):
    """Slower, lower-noise Piper synthesis improves Uzbek intelligibility."""
    from types import SimpleNamespace as NS

    from openjarvis.speech.piper_tts import PiperTTSBackend

    captured = {}

    class FakeCfg:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    class FakeVoice:
        def synthesize_wav(self, text, wav_file, syn_config=None):
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(22050)
            wav_file.writeframes(b"\\x00\\x00" * 2205)

    class FakePiper:
        SynthesisConfig = FakeCfg
        PiperVoice = NS(load=lambda path, use_cuda=False: FakeVoice())

    monkeypatch.setattr("openjarvis.speech.piper_tts._import_piper", lambda: FakePiper)
    (tmp_path / "uz_UZ-cv30fd02-medium.onnx").write_bytes(b"stub")
    backend = PiperTTSBackend(model_dir=str(tmp_path))
    result = backend.synthesize("Salom", voice_id="uz_UZ-cv30fd02-medium", speed=0.87)
    assert result.audio
    assert captured["noise_scale"] == 0.45
    assert captured["noise_w_scale"] == 0.55
    assert captured["sentence_silence"] == 0.35
    assert captured["length_scale"] == pytest.approx(1.0 / 0.87)


def test_piper_synthesis_caches_repeated_phrases(monkeypatch, tmp_path):
    """A repeated phrase is rendered once, then served from cache."""
    from types import SimpleNamespace as NS

    from openjarvis.speech.piper_tts import PiperTTSBackend

    calls = {"n": 0}

    class FakeCfg:
        def __init__(self, **kwargs):
            pass

    class FakeVoice:
        def synthesize_wav(self, text, wav_file, syn_config=None):
            calls["n"] += 1
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(22050)
            wav_file.writeframes(b"\x00\x00" * 2205)

    class FakePiper:
        SynthesisConfig = FakeCfg
        PiperVoice = NS(load=lambda path, use_cuda=False: FakeVoice())

    monkeypatch.setattr(
        "openjarvis.speech.piper_tts._import_piper", lambda: FakePiper
    )
    (tmp_path / "uz_UZ-cv30fd02-medium.onnx").write_bytes(b"stub")
    backend = PiperTTSBackend(model_dir=str(tmp_path))
    backend.synthesize("Salom", voice_id="uz_UZ-cv30fd02-medium", speed=0.87)
    backend.synthesize("Salom", voice_id="uz_UZ-cv30fd02-medium", speed=0.87)
    assert calls["n"] == 1
