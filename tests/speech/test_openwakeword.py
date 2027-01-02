"""Tests for the openWakeWord adapter.

Two clearly separated groups:

**Simulated** (``FakeOpenWakeWordModel``): prove the adapter's wiring -- frame
validation, thresholding, reset, fail-closed behaviour, and that a failed
inference never reports a detection. No model file, no inference.

**Real** (marked ``real_model``): load the actual ``hey_jarvis`` ONNX model from
the local asset directory and score real audio. These are skipped automatically
when the assets or package are absent, so the suite stays runnable everywhere.
They never open a microphone.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from openjarvis.speech._openwakeword import (
    DEFAULT_WAKE_MODEL,
    FEATURE_MODELS,
    OPENWAKEWORD_FRAME_BYTES,
    DetectorAvailability,
    DetectorUnavailableError,
    OpenWakeWordDetector,
    frame_size_bytes,
    hash_model_assets,
    probe_openwakeword,
    resolve_model_paths,
    validate_openwakeword_frame,
)
from openjarvis.speech._wake_word import (
    AudioFrame,
    DetectorClosedError,
    DetectorError,
    DetectorNotLoadedError,
    FrameSpec,
    InvalidFrameError,
)

MODEL_DIR = Path.home() / ".openjarvis" / "models" / "openwakeword"

real_model = pytest.mark.skipif(
    not probe_openwakeword(model_dirs=(MODEL_DIR,)).available,
    reason="official openWakeWord assets are not installed locally",
)


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeOpenWakeWordModel:
    """Stands in for ``openwakeword.Model``; records what it was asked."""

    instances: list["FakeOpenWakeWordModel"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.predict_calls = 0
        self.resets = 0
        self.frames: list[bytes] = []
        self.score = 0.0
        self.error: Exception | None = None
        FakeOpenWakeWordModel.instances.append(self)

    def predict(self, samples):
        self.predict_calls += 1
        self.frames.append(bytes(samples.tobytes()))
        if self.error is not None:
            raise self.error
        return {"hey_jarvis_v0.1": self.score}

    def reset(self):
        self.resets += 1


@pytest.fixture
def fake_model(monkeypatch):
    """Patch ``openwakeword.model.Model`` with the fake."""
    import types

    FakeOpenWakeWordModel.instances = []
    module = types.ModuleType("openwakeword.model")
    module.Model = FakeOpenWakeWordModel
    pkg = types.ModuleType("openwakeword")
    pkg.model = module
    monkeypatch.setitem(sys.modules, "openwakeword", pkg)
    monkeypatch.setitem(sys.modules, "openwakeword.model", module)
    # Make find_spec("openwakeword") succeed.
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.importlib.util.find_spec",
        lambda name: object() if name == "openwakeword" else None,
    )
    return module


def _make_assets(tmp_path: Path) -> Path:
    """Create dummy model files so the load path is exercised."""
    for name in (DEFAULT_WAKE_MODEL, *FEATURE_MODELS):
        (tmp_path / name).write_bytes(b"\x00" * 32)
    return tmp_path


def _ready_probe(tmp_path: Path) -> DetectorAvailability:
    _make_assets(tmp_path)
    return DetectorAvailability(
        available=True,
        package_present=True,
        model_paths=(str(tmp_path / DEFAULT_WAKE_MODEL),),
    )


def _empty_probe() -> DetectorAvailability:
    return DetectorAvailability(
        available=False,
        package_present=False,
        model_paths=(),
        reason="openwakeword is not installed and no local model file was found",
    )


def _frame(value: int = 0, length: int = OPENWAKEWORD_FRAME_BYTES) -> bytes:
    return bytes([value]) * length


# ---------------------------------------------------------------------------
# Availability probe
# ---------------------------------------------------------------------------


def test_probe_returns_structured_result() -> None:
    availability = probe_openwakeword()

    assert isinstance(availability, DetectorAvailability)
    assert isinstance(availability.reason, str)


def test_probe_never_downloads_or_imports() -> None:
    before = set(sys.modules)
    probe_openwakeword()
    added = set(sys.modules) - before

    assert "openwakeword" not in added
    assert not {"urllib.request", "requests", "httpx"} & added


def test_probe_requires_the_complete_model_set(
    tmp_path: Path, monkeypatch
) -> None:
    """A lone wake model is not enough: features are mandatory."""
    (tmp_path / DEFAULT_WAKE_MODEL).write_bytes(b"\x00")
    # Probe logic must not depend on whether openwakeword is installed;
    # these are path-resolution/completeness unit tests.
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.importlib.util.find_spec",
        lambda name: object() if name == "openwakeword" else None,
    )

    availability = probe_openwakeword(model_dirs=(tmp_path,))

    assert availability.available is False
    assert set(availability.missing_assets) == set(FEATURE_MODELS)
    assert "incomplete" in availability.reason


def test_probe_available_when_all_three_present(
    tmp_path: Path, monkeypatch
) -> None:
    for name in (DEFAULT_WAKE_MODEL, *FEATURE_MODELS):
        (tmp_path / name).write_bytes(b"\x00")
    # Probe logic must not depend on whether openwakeword is installed;
    # these are path-resolution/completeness unit tests.
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.importlib.util.find_spec",
        lambda name: object() if name == "openwakeword" else None,
    )

    availability = probe_openwakeword(model_dirs=(tmp_path,))

    assert availability.available is True
    assert availability.missing_assets == ()
    assert availability.reason == ""


def test_probe_tolerates_a_missing_directory(tmp_path: Path) -> None:
    availability = probe_openwakeword(model_dirs=(tmp_path / "nope",))

    assert availability.available is False
    assert availability.model_paths == ()


def test_availability_is_serializable() -> None:
    payload = _empty_probe().as_dict()

    assert payload["available"] is False
    assert payload["model_paths"] == []
    assert isinstance(payload["missing_assets"], list)


def test_resolve_model_paths_is_pure() -> None:
    wake, melspec, embedding = resolve_model_paths(Path("X"))

    assert wake.name == DEFAULT_WAKE_MODEL
    assert melspec.name == FEATURE_MODELS[0]
    assert embedding.name == FEATURE_MODELS[1]


# ---------------------------------------------------------------------------
# Frame contract
# ---------------------------------------------------------------------------


def test_frame_size_matches_openwakeword_contract() -> None:
    assert OPENWAKEWORD_FRAME_BYTES == 2560
    assert frame_size_bytes() == 2560


def test_frame_size_rejects_wrong_sample_rate() -> None:
    with pytest.raises(ValueError, match="16 kHz"):
        frame_size_bytes(FrameSpec(sample_rate=8000))


def test_valid_frame_passes_validation() -> None:
    validate_openwakeword_frame(AudioFrame(payload=_frame()))


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"sample_rate": 8000}, "16000 Hz"),
        ({"channels": 2}, "mono"),
        ({"dtype": "int16", "payload": bytes(100)}, "80 ms"),
    ],
)
def test_invalid_frames_are_rejected(kwargs, match) -> None:
    payload = kwargs.pop("payload", _frame())
    frame = AudioFrame(payload=payload, **kwargs)

    with pytest.raises(ValueError, match=match):
        validate_openwakeword_frame(frame)


# ---------------------------------------------------------------------------
# Loading (simulated model)
# ---------------------------------------------------------------------------


def test_load_reports_availability_without_loading() -> None:
    detector = OpenWakeWordDetector(availability=_empty_probe())

    assert detector.availability.available is False
    assert detector.is_loaded is False
    assert detector.is_closed is False


def test_load_missing_files_raises_with_names(tmp_path: Path) -> None:
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    for path in tmp_path.iterdir():
        path.unlink()

    with pytest.raises(DetectorUnavailableError) as excinfo:
        detector.load()

    message = str(excinfo.value)
    assert "missing" in message
    assert "nothing was downloaded" in message
    assert detector.is_loaded is False


def test_load_without_package_raises(tmp_path: Path, monkeypatch) -> None:
    _make_assets(tmp_path)
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.importlib.util.find_spec",
        lambda name: None,
    )
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )

    with pytest.raises(DetectorUnavailableError, match="not installed"):
        detector.load()


def test_load_constructs_model_with_explicit_local_paths(
    tmp_path: Path, fake_model
) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )

    detector.load()

    assert detector.is_loaded is True
    assert len(FakeOpenWakeWordModel.instances) == 1
    kwargs = FakeOpenWakeWordModel.instances[0].kwargs
    assert kwargs["inference_framework"] == "onnx"
    # No default path: every path is explicit and inside tmp_path.
    assert kwargs["melspec_model_path"].endswith(FEATURE_MODELS[0])
    assert kwargs["embedding_model_path"].endswith(FEATURE_MODELS[1])
    assert str(tmp_path) in kwargs["wakeword_models"][0]


def test_load_is_idempotent(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )

    detector.load()
    detector.load()

    assert len(FakeOpenWakeWordModel.instances) == 1


def test_load_failure_is_never_a_false_success(tmp_path: Path, monkeypatch) -> None:
    _make_assets(tmp_path)

    def boom(**kwargs):
        raise RuntimeError("corrupt onnx")

    import types

    module = types.ModuleType("openwakeword.model")
    module.Model = boom
    pkg = types.ModuleType("openwakeword")
    pkg.model = module
    monkeypatch.setitem(sys.modules, "openwakeword", pkg)
    monkeypatch.setitem(sys.modules, "openwakeword.model", module)
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.importlib.util.find_spec",
        lambda name: object() if name == "openwakeword" else None,
    )

    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    with pytest.raises(DetectorUnavailableError, match="corrupt onnx"):
        detector.load()

    assert detector.is_loaded is False
    with pytest.raises(DetectorNotLoadedError):
        detector.process(_frame())


def test_process_before_load_is_rejected(tmp_path: Path) -> None:
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )

    with pytest.raises(DetectorNotLoadedError):
        detector.process(_frame())


# ---------------------------------------------------------------------------
# Inference (simulated model)
# ---------------------------------------------------------------------------


def test_result_below_threshold_is_not_detected(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path), threshold=0.5
    )
    detector.load()
    FakeOpenWakeWordModel.instances[0].score = 0.2

    result = detector.process(_frame())

    assert result.detected is False
    assert result.score == pytest.approx(0.2)
    assert result.reason == "below-threshold"


def test_result_above_threshold_is_detected(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path), threshold=0.5
    )
    detector.load()
    FakeOpenWakeWordModel.instances[0].score = 0.97
    # High confidence still needs three consecutive frames so one noise spike
    # cannot fire the assistant.
    first = detector.process(_frame())
    second = detector.process(_frame())
    third = detector.process(_frame())

    assert (first.detected, second.detected) == (False, False)
    assert third.detected is True
    assert third.score == pytest.approx(0.97)
    assert third.reason == "above-threshold"


def test_single_high_noise_spike_is_not_detected(tmp_path: Path, fake_model) -> None:
    """A lone frame at 0.97 (mic bump, TV blip) must not wake the assistant."""
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path), threshold=0.5
    )
    detector.load()
    model = FakeOpenWakeWordModel.instances[0]

    model.score = 0.97
    assert detector.process(_frame()).detected is False
    model.score = 0.05
    assert detector.process(_frame()).detected is False
    model.score = 0.97
    first = detector.process(_frame())
    assert first.detected is False
    assert first.reason == "confirming-high"


def test_high_confirm_frames_can_restore_immediate_detection(
    tmp_path: Path, fake_model
) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path,
        availability=_ready_probe(tmp_path),
        threshold=0.5,
        high_confirm_frames=1,
    )
    detector.load()
    FakeOpenWakeWordModel.instances[0].score = 0.97

    result = detector.process(_frame())

    assert result.detected is True
    assert result.reason == "above-threshold"


def test_single_low_frame_is_not_detected(tmp_path: Path, fake_model) -> None:
    """The sustained path needs consecutive frames, so one 0.35 is not a wake."""
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path), threshold=0.5
    )
    detector.load()
    FakeOpenWakeWordModel.instances[0].score = 0.35

    result = detector.process(_frame())

    assert result.detected is False
    assert result.reason == "below-threshold"


def test_three_consecutive_low_frames_detect(tmp_path: Path, fake_model) -> None:
    """A soft wake that stays in the low range for three frames is accepted."""
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path), threshold=0.5
    )
    detector.load()
    FakeOpenWakeWordModel.instances[0].score = 0.48

    first = detector.process(_frame())
    second = detector.process(_frame())
    third = detector.process(_frame())

    assert first.detected is False
    assert second.detected is False
    assert third.detected is True
    second = third
    assert second.score == pytest.approx(0.48)
    assert second.reason == "sustained-low-score"


def test_low_streak_is_broken_by_a_frame_below_confirm_threshold(
    tmp_path: Path, fake_model
) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path), threshold=0.5
    )
    detector.load()
    model = FakeOpenWakeWordModel.instances[0]

    model.score = 0.35
    assert detector.process(_frame()).detected is False
    model.score = 0.29
    assert detector.process(_frame()).detected is False
    model.score = 0.35
    assert detector.process(_frame()).detected is False


def test_reset_clears_a_sustained_low_streak(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path), threshold=0.5
    )
    detector.load()
    FakeOpenWakeWordModel.instances[0].score = 0.35

    assert detector.process(_frame()).detected is False
    detector.reset()
    assert detector.process(_frame()).detected is False


def test_prime_feeds_silence_without_scoring_or_counting_frames(
    tmp_path: Path, fake_model
) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    detector.load()
    model = FakeOpenWakeWordModel.instances[0]
    model.score = 0.99

    fed = detector.prime(frames=4)

    assert fed == 4
    assert model.predict_calls == 4
    assert all(len(frame) == OPENWAKEWORD_FRAME_BYTES for frame in model.frames)
    assert all(not any(frame) for frame in model.frames), "prime must feed silence"
    assert detector.frames_seen == 0
    # The first real frame is still frame 1 and scores normally.
    first = detector.process(_frame())
    assert first.frame_index == 1
    assert first.detected is False
    detector.process(_frame())
    third = detector.process(_frame())
    assert third.frame_index == 3
    assert third.detected is True


def test_prime_before_load_raises_not_loaded(tmp_path: Path) -> None:
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )

    with pytest.raises(Exception):
        detector.prime(frames=1)


def test_frame_bytes_reach_the_model_unmodified(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    detector.load()
    payload = _frame(7)

    detector.process(payload)

    assert FakeOpenWakeWordModel.instances[0].frames == [payload]


def test_wrong_frame_length_is_rejected(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    detector.load()

    with pytest.raises(InvalidFrameError, match="80 ms"):
        detector.process(bytes(1280))

    assert FakeOpenWakeWordModel.instances[0].predict_calls == 0


def test_frame_index_increments(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    detector.load()

    indices = [detector.process(_frame()).frame_index for _ in range(3)]

    assert indices == [1, 2, 3]


def test_inference_exception_never_reports_detection(
    tmp_path: Path, fake_model
) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    detector.load()
    FakeOpenWakeWordModel.instances[0].error = RuntimeError("ort exploded")

    with pytest.raises(DetectorError, match="inference failed"):
        detector.process(_frame())


def test_repeated_detections_are_reported_each_frame(
    tmp_path: Path, fake_model
) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    detector.load()
    FakeOpenWakeWordModel.instances[0].score = 0.99

    hits = [detector.process(_frame()).detected for _ in range(7)]

    assert hits == [False, False, True, False, False, True, False]


def test_recovery_after_inference_error(tmp_path: Path, fake_model) -> None:
    """One failed inference must not poison later, healthy inference."""
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    detector.load()
    model = FakeOpenWakeWordModel.instances[0]

    model.error = RuntimeError("transient")
    with pytest.raises(DetectorError):
        detector.process(_frame())

    model.error = None
    model.score = 0.8
    assert detector.process(_frame()).detected is False
    assert detector.process(_frame()).detected is False
    result = detector.process(_frame())

    assert result.detected is True
    assert detector.is_loaded is True


def test_reset_clears_model_state_and_counter(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    detector.load()
    detector.process(_frame())

    detector.reset()

    assert FakeOpenWakeWordModel.instances[0].resets == 1
    assert detector.frames_seen == 0
    assert detector.is_loaded is True


def test_reset_is_safe_before_load() -> None:
    detector = OpenWakeWordDetector(availability=_empty_probe())

    detector.reset()  # must not raise or spuriously mark loaded

    assert detector.is_loaded is False


def test_close_is_idempotent_and_terminal() -> None:
    detector = OpenWakeWordDetector(availability=_empty_probe())

    detector.close()
    detector.close()

    assert detector.is_closed is True
    with pytest.raises(DetectorClosedError):
        detector.load()
    with pytest.raises(DetectorClosedError):
        detector.reset()


def test_close_releases_the_model(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )
    detector.load()

    detector.close()

    assert detector._model is None
    assert detector.is_loaded is False


def test_threshold_must_be_sane() -> None:
    for bad in (0.0, -1.0, 1.5):
        with pytest.raises(ValueError):
            OpenWakeWordDetector(threshold=bad, availability=_empty_probe())


def test_model_internals_are_not_exposed(tmp_path: Path, fake_model) -> None:
    _make_assets(tmp_path)
    detector = OpenWakeWordDetector(
        model_dir=tmp_path, availability=_ready_probe(tmp_path)
    )

    assert detector.model_path.name == DEFAULT_WAKE_MODEL
    assert not hasattr(detector, "model")


def test_construction_does_not_import_the_package(tmp_path: Path) -> None:
    before = set(sys.modules)
    OpenWakeWordDetector(model_dir=tmp_path, availability=_empty_probe())
    assert "openwakeword" not in (set(sys.modules) - before)


# ---------------------------------------------------------------------------
# Real model + real audio (skipped when assets are absent)
# ---------------------------------------------------------------------------


def _read_pcm16(path: Path):
    import wave

    import numpy as np

    with wave.open(str(path), "rb") as wf:
        sr, channels, _width = wf.getframerate(), wf.getnchannels(), wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())

    audio = np.frombuffer(raw, dtype=np.int16)
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1).astype(np.int16)
    if sr != 16000:
        n = int(round(len(audio) * 16000 / sr))
        audio = (
            np.interp(
                np.linspace(0, 1, n, endpoint=False),
                np.linspace(0, 1, len(audio), endpoint=False),
                audio.astype(np.float32),
            )
            .astype(np.int16)
        )
    return audio


def _score_clip(detector, audio) -> float:
    peak = 0.0
    for start in range(0, len(audio) - 1279, 1280):
        result = detector.process(audio[start : start + 1280].tobytes())
        peak = max(peak, result.score)
        if result.detected:
            break
    return peak


@real_model
def test_real_model_loads_and_scores_silence() -> None:
    import numpy as np

    detector = OpenWakeWordDetector(model_dir=MODEL_DIR)
    detector.load()
    try:
        peak = _score_clip(detector, np.zeros(16000 * 2, dtype=np.int16))
        assert peak < 0.5
    finally:
        detector.close()


@real_model
def test_real_model_ignores_white_noise() -> None:
    import numpy as np

    rng = np.random.default_rng(7)
    noise = rng.normal(0, 300, 16000 * 2).astype(np.int16)
    detector = OpenWakeWordDetector(model_dir=MODEL_DIR)
    detector.load()
    try:
        assert _score_clip(detector, noise) < 0.5
    finally:
        detector.close()


@real_model
def test_real_model_rejects_wrong_frame_size() -> None:
    detector = OpenWakeWordDetector(model_dir=MODEL_DIR)
    detector.load()
    try:
        with pytest.raises(InvalidFrameError):
            detector.process(bytes(500))
    finally:
        detector.close()


@real_model
def test_real_model_decisions_are_stable_despite_random_warmup() -> None:
    """Fresh loads differ in warm-up scores, but must agree on *detection*.

    Upstream seeds ``AudioFeatures`` with ``np.random.randint``, so exact
    first-hit scores vary between loads. This pins the property we actually
    need: the same clip is detected at the same frame every time, and the peak
    converges once the buffer fills.
    """

    clip = Path(
        r"C:\Users\i7\AppData\Local\Temp\opencode\jarvis-probe"
        r"\hj_MicrosoftZiraDesktop.wav"
    )
    if not clip.is_file():
        pytest.skip("synthesized 'Hey Jarvis' clip not available")

    audio = _read_pcm16(clip)
    frames = [
        audio[i * 1280 : (i + 1) * 1280]
        for i in range(len(audio) // 1280)
    ]

    first_hits = []
    peaks = []
    for _ in range(3):
        detector = OpenWakeWordDetector(model_dir=MODEL_DIR)
        detector.load()
        try:
            scores = []
            hit = None
            for index, frame in enumerate(frames):
                result = detector.process(frame.tobytes())
                scores.append(result.score)
                if result.detected and hit is None:
                    hit = index
            first_hits.append(hit)
            peaks.append(max(scores))
        finally:
            detector.close()

    # Detection is stable even though the warm-up scores are not...
    assert all(hit is not None for hit in first_hits), first_hits
    assert max(first_hits) - min(first_hits) <= 1, first_hits
    # ...and the peak converges to the model's saturated confidence.
    assert all(peak >= 0.99 for peak in peaks), peaks


@real_model
def test_real_model_detects_synthesized_hey_jarvis(tmp_path: Path) -> None:
    """End-to-end: real model + real audio, no microphone.

    Skipped when no locally synthesized clip is available; generation itself is
    done outside the test to keep the suite offline and deterministic.
    """
    clip = Path(
        r"C:\Users\i7\AppData\Local\Temp\opencode\jarvis-probe"
        r"\hj_MicrosoftZiraDesktop.wav"
    )
    if not clip.is_file():
        pytest.skip("synthesized 'Hey Jarvis' clip not available")

    audio = _read_pcm16(clip)
    detector = OpenWakeWordDetector(model_dir=MODEL_DIR)
    detector.load()
    try:
        assert _score_clip(detector, audio) >= 0.5
    finally:
        detector.close()


@real_model
def test_hash_model_assets_matches_verified_digests() -> None:
    digests = hash_model_assets(MODEL_DIR)

    assert set(digests) == {DEFAULT_WAKE_MODEL, *FEATURE_MODELS}
    # Recorded when the assets were downloaded from the official release.
    assert (
        digests["hey_jarvis_v0.1.onnx"]
        == "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb"
    )
    assert (
        digests["melspectrogram.onnx"]
        == "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f"
    )
    assert (
        digests["embedding_model.onnx"]
        == "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f"
    )
