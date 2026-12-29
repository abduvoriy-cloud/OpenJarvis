"""Tests for Faster-Whisper speech backend."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech.faster_whisper import FasterWhisperBackend


@pytest.fixture(autouse=True)
def _register_faster_whisper():
    """Re-register after any registry clear."""
    if not SpeechRegistry.contains("faster-whisper"):
        SpeechRegistry.register_value("faster-whisper", FasterWhisperBackend)


def test_faster_whisper_backend_registers():
    """Backend registers itself in SpeechRegistry."""
    assert SpeechRegistry.contains("faster-whisper")


def test_faster_whisper_transcribe():
    """Transcribe returns a TranscriptionResult."""
    from openjarvis.speech._stubs import TranscriptionResult

    mock_model = MagicMock()
    mock_segment = MagicMock()
    mock_segment.text = " Hello world"
    mock_segment.start = 0.0
    mock_segment.end = 1.2
    mock_segment.avg_logprob = -0.3

    mock_info = MagicMock()
    mock_info.language = "en"
    mock_info.language_probability = 0.95
    mock_info.duration = 1.5

    mock_model.transcribe.return_value = ([mock_segment], mock_info)

    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        return_value=mock_model,
    ):
        from openjarvis.speech.faster_whisper import FasterWhisperBackend

        backend = FasterWhisperBackend(model_size="base", device="cpu")
        result = backend.transcribe(b"fake audio bytes")

        assert isinstance(result, TranscriptionResult)
        assert result.text == "Hello world"
        assert result.language == "en"
        assert result.duration_seconds == 1.5


def test_faster_whisper_transcribe_temp_file_reopenable_and_removed():
    """The temp file must be closed before the model reads it, and gone after.

    On Windows, an open NamedTemporaryFile holds an exclusive handle, so
    PyAV's reopen of the path inside model.transcribe() fails with EACCES
    unless the file is closed first. Opening the path inside the mocked
    transcribe reproduces that failure mode on Windows.
    """
    import os

    mock_info = MagicMock()
    mock_info.language = "en"
    mock_info.language_probability = 0.95
    mock_info.duration = 1.5

    seen = {}

    def fake_transcribe(path, **kwargs):
        seen["path"] = path
        with open(path, "rb") as fh:
            seen["content"] = fh.read()
        return iter(()), mock_info

    mock_model = MagicMock()
    mock_model.transcribe.side_effect = fake_transcribe

    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        return_value=mock_model,
    ):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        backend.transcribe(b"fake audio bytes")

    assert seen["content"] == b"fake audio bytes"
    assert not os.path.exists(seen["path"])


def test_faster_whisper_transcribe_removes_temp_file_on_error():
    """The temp file is cleaned up even when transcription fails."""
    import os

    seen = {}

    def fake_transcribe(path, **kwargs):
        seen["path"] = path
        raise RuntimeError("decode failed")

    mock_model = MagicMock()
    mock_model.transcribe.side_effect = fake_transcribe

    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        return_value=mock_model,
    ):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        with pytest.raises(RuntimeError, match="decode failed"):
            backend.transcribe(b"fake audio bytes")

    assert "path" in seen
    assert not os.path.exists(seen["path"])
    assert "decode failed" in (backend.last_error() or "")


def test_faster_whisper_falls_back_from_unsupported_float16():
    mock_model = MagicMock()

    with (
        patch(
            "openjarvis.speech.faster_whisper.WhisperModel",
            return_value=mock_model,
        ) as mock_whisper,
        patch(
            "openjarvis.speech.faster_whisper.ctranslate2",
            MagicMock(
                get_supported_compute_types=MagicMock(return_value={"float32", "int8"})
            ),
        ),
    ):
        backend = FasterWhisperBackend(
            model_size="base",
            device="cpu",
            compute_type="float16",
        )
        assert backend._ensure_model() is mock_model

    mock_whisper.assert_called_once_with("base", device="cpu", compute_type="int8")


def test_faster_whisper_missing_dependency_hint_uses_desktop_extra():
    with patch("openjarvis.speech.faster_whisper.WhisperModel", new=None):
        backend = FasterWhisperBackend()

        with pytest.raises(ImportError) as excinfo:
            backend._ensure_model()

    assert "uv sync --extra desktop" in str(excinfo.value)
    assert "uv sync --extra speech" not in str(excinfo.value)


def test_faster_whisper_health_no_model():
    """Health returns False before model is loaded."""
    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        new=None,
    ):
        backend = FasterWhisperBackend()
        assert backend.health() is False
        assert "uv sync --extra desktop" in (backend.last_error() or "")


def test_faster_whisper_health_captures_load_error():
    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        side_effect=RuntimeError("missing cublas64_12.dll"),
    ):
        backend = FasterWhisperBackend()
        assert backend.health() is False
        assert "missing cublas64_12.dll" in (backend.last_error() or "")


def test_faster_whisper_supported_formats():
    """Backend supports standard audio formats."""
    with patch("openjarvis.speech.faster_whisper.WhisperModel"):
        from openjarvis.speech.faster_whisper import FasterWhisperBackend

        backend = FasterWhisperBackend.__new__(FasterWhisperBackend)
        formats = backend.supported_formats()
        assert "wav" in formats
        assert "mp3" in formats
        assert "webm" in formats


def _segment(text: str):
    return SimpleNamespace(text=text, start=0.0, end=1.0)


def _mock_model():
    model = MagicMock()
    info = MagicMock(language="en", language_probability=0.9, duration=1.0)
    model.transcribe.return_value = ([_segment(" hello")], info)
    return model


def test_faster_whisper_hotwords_enable_vad_filter():
    """A vocabulary hint is forwarded, always together with the VAD filter.

    Hotwords alone can make Whisper "hear" the hinted word in noise (#1301).
    """
    model = _mock_model()
    response = model.transcribe.return_value
    calls = []

    def transcribe(path, *, hotwords=None, vad_filter=False):
        calls.append((hotwords, vad_filter))
        return response

    model.transcribe = transcribe
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        backend.transcribe(b"audio", hotwords="Jarvis")

    assert calls == [("Jarvis", True)]


def test_faster_whisper_older_model_accepts_audio_without_unsupported_hint():
    model = _mock_model()
    response = model.transcribe.return_value
    calls = []

    def transcribe(path, *, language=None):
        calls.append(language)
        return response

    model.transcribe = transcribe
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        result = backend.transcribe(b"audio", language="en", hotwords="Jarvis")

    assert calls == ["en"]
    assert result.language == "en"


def test_empty_vad_result_retries_once_without_vad_or_hotwords():
    """VAD can drop a short/soft command; retry once with plain decoding."""
    info = MagicMock(language="en", language_probability=0.9, duration=1.0)
    calls = []
    responses = [([], info), ([_segment("Stop")], info)]

    def transcribe(path, **kwargs):
        calls.append(dict(kwargs))
        return responses[len(calls) - 1]

    model = MagicMock()
    model.transcribe = transcribe
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(
            model_size="base",
            device="cpu",
            beam_size=5,
            hotwords="Jarvis",
            vad_filter=True,
        )
        result = backend.transcribe(b"audio", language="en")

    assert result.text == "Stop"
    assert len(calls) == 2
    assert calls[0]["vad_filter"] is True
    assert calls[0]["hotwords"] == "Jarvis"
    assert "vad_filter" not in calls[1]
    assert "hotwords" not in calls[1]
    assert calls[1]["language"] == "en"
    assert calls[1]["beam_size"] == 5


def test_successful_vad_result_is_not_retried():
    model, calls = _recording_model()
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(
            model_size="base",
            device="cpu",
            hotwords="Jarvis",
            vad_filter=True,
        )
        result = backend.transcribe(b"audio", language="en")

    assert result.text == "hello"
    assert len(calls) == 1


def test_faster_whisper_without_hotwords_keeps_defaults():
    model = _mock_model()
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        backend.transcribe(b"audio", language="en")

    # The hotwords/VAD contract is what this test guards: neither may be added
    # implicitly. ``beam_size`` is always sent now (greedy by default), so it is
    # named explicitly rather than weakening the assertion to a subset check.
    assert model.transcribe.call_args.kwargs == {"language": "en", "beam_size": 1}


def _recording_model():
    model = MagicMock()
    info = MagicMock(language="en", language_probability=0.9, duration=1.0)
    calls = []

    def transcribe(path, **kwargs):
        calls.append(dict(kwargs))
        return [_segment(" hello")], info

    model.transcribe = transcribe
    return model, calls


def test_faster_whisper_configured_hotwords_and_vad_apply_by_default():
    model, calls = _recording_model()
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(
            model_size="base",
            device="cpu",
            hotwords="  Jarvis  ",
            vad_filter=True,
        )
        backend.transcribe(b"audio", language="en")

    assert calls == [
        {
            "language": "en",
            "beam_size": 1,
            "hotwords": "Jarvis",
            "vad_filter": True,
        }
    ]


def test_narrow_andijan_hotwords_preserve_english_greedy_decode():
    model, calls = _recording_model()
    hotwords = "Andijan, weather, forecast, temperature"
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(
            model_size="base",
            device="cpu",
            compute_type="int8",
            beam_size=1,
            hotwords=hotwords,
        )
        backend.transcribe(b"saved clip", language="en")

    assert calls[0]["language"] == "en"
    assert calls[0]["beam_size"] == 1
    assert calls[0]["hotwords"] == hotwords
    assert backend._device == "cpu"
    assert backend._compute_type == "int8"


def test_control_phrase_hints_are_not_enabled_globally():
    """Keep Andijan hints opt-in until stop/goodbye regressions are checked."""
    from openjarvis.core.config import SpeechConfig

    assert SpeechConfig().hotwords == ""


def test_faster_whisper_vad_filter_alone_needs_no_hotwords():
    model, calls = _recording_model()
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(model_size="base", device="cpu", vad_filter=True)
        backend.transcribe(b"audio", language="en")

    assert calls[0]["vad_filter"] is True
    assert "hotwords" not in calls[0]


def test_faster_whisper_per_call_hotwords_override_and_can_be_cleared():
    model, calls = _recording_model()
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(
            model_size="base", device="cpu", hotwords="Jarvis"
        )
        backend.transcribe(b"audio", hotwords="Kubernetes")
        backend.transcribe(b"audio", hotwords="")

    assert calls[0]["hotwords"] == "Kubernetes"
    assert calls[0]["vad_filter"] is True
    assert "hotwords" not in calls[1]
    assert "vad_filter" not in calls[1]


def test_faster_whisper_auto_language_does_not_force_english():
    model, calls = _recording_model()
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        backend.transcribe(b"audio")
        backend.transcribe(b"audio", language="")
        backend.transcribe(b"audio", language="pt")

    assert "language" not in calls[0]
    assert "language" not in calls[1]
    assert calls[2]["language"] == "pt"


def test_discovery_forwards_configured_whisper_options():
    from types import SimpleNamespace

    from openjarvis.speech import _discovery

    seen = {}

    class FakeBackend:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    config = SimpleNamespace(
        speech=SimpleNamespace(
            model="base",
            device="cpu",
            compute_type="int8",
            beam_size=1,
            hotwords="Jarvis",
            vad_filter=True,
        )
    )
    with (
        patch.object(SpeechRegistry, "contains", return_value=True),
        patch.object(SpeechRegistry, "get", return_value=FakeBackend),
    ):
        backend = _discovery._create_backend("faster-whisper", config)

    assert isinstance(backend, FakeBackend)
    assert seen == {
        "model_size": "base",
        "device": "cpu",
        "compute_type": "int8",
        "beam_size": 1,
        "hotwords": "Jarvis",
        "vad_filter": True,
    }


def test_concurrent_transcribe_calls_are_serialized():
    """The shared Whisper model must not run two decodes at once."""
    import threading
    import time

    from openjarvis.speech._stubs import TranscriptionResult

    active = 0
    max_active = 0
    guard = threading.Lock()
    info = SimpleNamespace(language="en", language_probability=0.9, duration=0.5)

    def fake_transcribe(path, **kwargs):
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.08)
        with guard:
            active -= 1
        return iter(()), info

    mock_model = MagicMock()
    mock_model.transcribe.side_effect = fake_transcribe
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=mock_model):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        results = []
        threads = [
            threading.Thread(
                target=lambda: results.append(backend.transcribe(b"fake audio bytes"))
            )
            for _ in range(4)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
    assert len(results) == 4
    assert all(isinstance(r, TranscriptionResult) for r in results)
    assert max_active == 1
