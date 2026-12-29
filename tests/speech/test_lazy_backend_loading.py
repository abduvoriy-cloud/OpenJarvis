"""Lazy speech backend loading: importing the package must stay lightweight.

The speech package used to import every STT/TTS backend in ``__init__.py``,
so even importing ``openjarvis.speech._stubs`` pulled ``httpx`` (cloud TTS)
and every backend module. These tests pin that importing the package or
discovery helpers loads nothing heavy and that backends are imported only for
the registry key that is actually requested.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from textwrap import dedent
from unittest.mock import MagicMock, patch

HEAVY_MODULES = (
    "httpx",
    "numpy",
    "faster_whisper",
    "onnxruntime",
    "openai",
    "requests",
    "sounddevice",
    "soundfile",
)
STT_KEYS = ("faster-whisper", "openai", "deepgram")
TTS_KEYS = ("kokoro", "piper", "openai_tts", "cartesia", "elevenlabs")
STT_BACKEND_MODULES = (
    "openjarvis.speech.faster_whisper",
    "openjarvis.speech.openai_whisper",
    "openjarvis.speech.deepgram",
)
TTS_BACKEND_MODULES = (
    "openjarvis.speech.kokoro_tts",
    "openjarvis.speech.piper_tts",
    "openjarvis.speech.openai_tts",
    "openjarvis.speech.cartesia_tts",
    "openjarvis.speech.elevenlabs_tts",
)


def _run_probe(tmp_path: Path, body: str) -> dict:
    script = tmp_path / "probe.py"
    prelude = f"""
import json, sys
HEAVY = {HEAVY_MODULES!r}
STT_KEYS = {STT_KEYS!r}
TTS_KEYS = {TTS_KEYS!r}
STT_BACKEND_MODULES = {STT_BACKEND_MODULES!r}
TTS_BACKEND_MODULES = {TTS_BACKEND_MODULES!r}
"""
    script.write_text(prelude + dedent(body), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(script)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_import_speech_package_is_lazy(tmp_path: Path) -> None:
    out = _run_probe(
        tmp_path,
        """
        import openjarvis.speech  # noqa: F401
        from openjarvis.core.registry import SpeechRegistry, TTSRegistry
        loaded = set(sys.modules)
        print(json.dumps({
            "heavy": sorted(m for m in HEAVY if m in loaded),
            "backends": sorted(
                m for m in loaded
                if m.startswith("openjarvis.speech.")
                and m not in ("openjarvis.speech",)
            ),
            "stt": [k for k in STT_KEYS if SpeechRegistry.contains(k)],
            "tts": [k for k in TTS_KEYS if TTSRegistry.contains(k)],
        }))
        """,
    )
    assert out == {"heavy": [], "backends": [], "stt": [], "tts": []}


def test_import_tts_discovery_is_light(tmp_path: Path) -> None:
    out = _run_probe(
        tmp_path,
        """
        import openjarvis.speech._tts_discovery as discovery
        loaded = set(sys.modules)
        print(json.dumps({
            "heavy": sorted(m for m in HEAVY if m in loaded),
            "elevenlabs_loaded": "openjarvis.speech.elevenlabs_tts" in loaded,
            "elevenlabs_voice": discovery.BACKEND_DEFAULT_VOICE["elevenlabs"],
        }))
        """,
    )
    assert out["heavy"] == []
    assert out["elevenlabs_loaded"] is False
    assert out["elevenlabs_voice"] == "6WwXjDDEMyNmFG95zycZ"


def test_ensure_tts_backend_loads_only_requested_module(tmp_path: Path) -> None:
    out = _run_probe(
        tmp_path,
        """
        from openjarvis.speech import ensure_tts_backend
        from openjarvis.core.registry import TTSRegistry
        ok = ensure_tts_backend("piper")
        loaded = set(sys.modules)
        print(json.dumps({
            "ok": ok,
            "contains_piper": TTSRegistry.contains("piper"),
            "contains_cartesia": TTSRegistry.contains("cartesia"),
            "tts_loaded": sorted(m for m in TTS_BACKEND_MODULES if m in loaded),
            "stt_loaded": sorted(m for m in STT_BACKEND_MODULES if m in loaded),
            "httpx_loaded": "httpx" in loaded,
            "numpy_loaded": "numpy" in loaded,
        }))
        """,
    )
    assert out["ok"] is True
    assert out["contains_piper"] is True
    assert out["contains_cartesia"] is False
    assert out["tts_loaded"] == ["openjarvis.speech.piper_tts"]
    assert out["stt_loaded"] == []
    assert out["httpx_loaded"] is False
    assert out["numpy_loaded"] is False


def test_ensure_stt_backend_loads_only_requested_module(tmp_path: Path) -> None:
    out = _run_probe(
        tmp_path,
        """
        from openjarvis.speech import ensure_stt_backend
        from openjarvis.core.registry import SpeechRegistry
        ok = ensure_stt_backend("faster-whisper")
        loaded = set(sys.modules)
        print(json.dumps({
            "ok": ok,
            "contains_faster_whisper": SpeechRegistry.contains("faster-whisper"),
            "contains_deepgram": SpeechRegistry.contains("deepgram"),
            "stt_loaded": sorted(m for m in STT_BACKEND_MODULES if m in loaded),
            "tts_loaded": sorted(m for m in TTS_BACKEND_MODULES if m in loaded),
            "heavy": sorted(m for m in ("faster_whisper", "numpy", "httpx") if m in loaded),
        }))
        """,
    )
    assert out["ok"] is True
    assert out["contains_faster_whisper"] is True
    assert out["contains_deepgram"] is False
    assert out["stt_loaded"] == ["openjarvis.speech.faster_whisper"]
    assert out["tts_loaded"] == []
    assert out["heavy"] == []


def test_unknown_backend_key_loads_nothing(tmp_path: Path) -> None:
    out = _run_probe(
        tmp_path,
        """
        from openjarvis.speech import ensure_stt_backend, ensure_tts_backend
        ok_stt = ensure_stt_backend("does-not-exist")
        ok_tts = ensure_tts_backend("does-not-exist")
        loaded = set(sys.modules)
        print(json.dumps({
            "ok_stt": ok_stt,
            "ok_tts": ok_tts,
            "backends": sorted(
                m for m in STT_BACKEND_MODULES + TTS_BACKEND_MODULES if m in loaded
            ),
        }))
        """,
    )
    assert out == {"ok_stt": False, "ok_tts": False, "backends": []}


def test_get_tts_backend_requests_only_tried_keys(monkeypatch) -> None:
    import openjarvis.speech as speech_pkg
    from openjarvis.core.registry import TTSRegistry
    from openjarvis.speech import _tts_discovery

    class Healthy:
        def __init__(self, key: str) -> None:
            self.backend_id = key

        def health(self) -> bool:
            return True

    called: list[str] = []
    monkeypatch.setattr(
        speech_pkg,
        "ensure_tts_backend",
        lambda key: called.append(key) or True,
    )
    monkeypatch.setattr(TTSRegistry, "contains", lambda key: key == "piper")
    monkeypatch.setattr(TTSRegistry, "get", lambda key: lambda: Healthy(key))

    selected = _tts_discovery.get_tts_backend("piper")

    assert selected is not None
    assert selected.backend_id == "piper"
    assert called == ["piper"]


def test_stt_discovery_requests_backend_module_on_demand(monkeypatch) -> None:
    import openjarvis.speech as speech_pkg
    from openjarvis.speech import _discovery

    called: list[str] = []
    monkeypatch.setattr(
        speech_pkg,
        "ensure_stt_backend",
        lambda key: called.append(key) or False,
    )
    config = MagicMock()
    config.speech.backend = "deepgram"
    config.speech.model = "base"
    config.speech.device = "cpu"
    config.speech.compute_type = "int8"

    assert _discovery._create_backend("deepgram", config) is None
    assert called == ["deepgram"]

    called.clear()
    assert _discovery.get_local_speech_backend(config) is None
    assert "faster-whisper" in called
    assert "deepgram" in called
    assert "openai" in called


def test_tts_tool_requests_backend_module_before_registry_check(monkeypatch) -> None:
    import openjarvis.speech as speech_pkg
    from openjarvis.tools.text_to_speech import TextToSpeechTool

    called: list[str] = []
    monkeypatch.setattr(
        speech_pkg,
        "ensure_tts_backend",
        lambda key: called.append(key) or False,
    )
    registry = MagicMock()
    registry.contains.return_value = False
    with patch("openjarvis.tools.text_to_speech.TTSRegistry", registry):
        result = TextToSpeechTool().execute(text="hello", backend="kokoro")

    assert result.success is False
    assert called == ["kokoro"]


def test_elevenlabs_default_voice_constant_matches_backend() -> None:
    from openjarvis.speech import _tts_discovery
    from openjarvis.speech.elevenlabs_tts import _DEFAULT_VOICE_ID

    assert _tts_discovery.BACKEND_DEFAULT_VOICE["elevenlabs"] == _DEFAULT_VOICE_ID
