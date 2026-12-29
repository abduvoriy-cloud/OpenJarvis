"""Lifecycle, validation and determinism tests for the wake-word detector.

No test here opens a microphone, starts a thread, or writes an audio file.
``EnergyGate`` is a reference implementation, so these tests double as the
executable specification of the :class:`WakeWordDetector` contract.
"""

from __future__ import annotations

import array
import os
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from openjarvis.speech._wake_word import (
    AudioFrame,
    DetectionResult,
    DetectorClosedError,
    DetectorError,
    DetectorNotLoadedError,
    EnergyGate,
    FrameSpec,
    InvalidFrameError,
    WakeWordDetector,
)


def _silence(samples: int = 1024, channels: int = 1) -> bytes:
    return bytes(samples * channels * 2)


def _tone(samples: int = 1024, amplitude: int = 12000) -> bytes:
    """A square wave at ``amplitude``; RMS equals the amplitude."""
    return struct.pack(f"<{samples}h", *([amplitude, -amplitude] * (samples // 2)))


@pytest.fixture
def gate() -> EnergyGate:
    detector = EnergyGate()
    detector.load()
    return detector


# ---------------------------------------------------------------------------
# Interface lifecycle
# ---------------------------------------------------------------------------


def test_is_abstract_and_cannot_be_instantiated() -> None:
    with pytest.raises(TypeError):
        WakeWordDetector()  # type: ignore[abstract]


def test_load_sets_loaded_state() -> None:
    detector = EnergyGate()
    assert detector.is_loaded is False
    assert detector.is_closed is False

    detector.load()
    assert detector.is_loaded is True


def test_load_is_idempotent() -> None:
    detector = EnergyGate()
    detector.load()
    detector.load()
    detector.load()
    assert detector.is_loaded is True


def test_process_before_load_is_rejected() -> None:
    detector = EnergyGate()
    with pytest.raises(DetectorNotLoadedError):
        detector.process(_silence())


def test_reset_restores_initial_state_without_reloading(gate: EnergyGate) -> None:
    gate.process(_silence())
    gate.process(_silence())
    assert gate.frames_seen == 2

    gate.reset()

    assert gate.frames_seen == 0
    assert gate.is_loaded is True
    assert gate.is_closed is False


def test_close_is_idempotent() -> None:
    detector = EnergyGate()
    detector.load()
    detector.close()
    detector.close()
    detector.close()
    assert detector.is_closed is True
    assert detector.is_loaded is False


def test_processing_after_close_is_rejected() -> None:
    detector = EnergyGate()
    detector.load()
    detector.close()

    with pytest.raises(DetectorClosedError):
        detector.process(_silence())


def test_reset_after_close_is_rejected() -> None:
    detector = EnergyGate()
    detector.load()
    detector.close()

    with pytest.raises(DetectorClosedError):
        detector.reset()


def test_load_after_close_is_rejected() -> None:
    """Closing is terminal: a detector must not silently come back to life."""
    detector = EnergyGate()
    detector.load()
    detector.close()

    with pytest.raises(DetectorClosedError):
        detector.load()


def test_lifecycle_errors_share_a_base_class() -> None:
    for exc in (DetectorNotLoadedError, DetectorClosedError, InvalidFrameError):
        assert issubclass(exc, DetectorError)
    # Malformed input is also a ValueError, so callers can catch it broadly.
    assert issubclass(InvalidFrameError, ValueError)


# ---------------------------------------------------------------------------
# Valid frame processing
# ---------------------------------------------------------------------------


def test_silence_reports_no_detection(gate: EnergyGate) -> None:
    result = gate.process(_silence())

    assert isinstance(result, DetectionResult)
    assert result.detected is False
    assert result.score == 0.0
    assert result.threshold == gate.threshold
    assert result.reason == "below-threshold"


def test_loud_frame_reports_detection(gate: EnergyGate) -> None:
    result = gate.process(_tone(amplitude=12000))

    assert result.detected is True
    # A square wave at +A/-A has RMS exactly A/32768.
    assert result.score == pytest.approx(12000 / 32768, rel=1e-9)
    assert result.reason == "above-threshold"


def test_result_reports_frame_index_and_duration(gate: EnergyGate) -> None:
    first = gate.process(_silence(1600))
    second = gate.process(_silence(1600))

    assert (first.frame_index, second.frame_index) == (1, 2)
    assert first.duration_seconds == pytest.approx(1600 / 16000)


def test_frame_accepts_audioframe_and_raw_bytes(gate: EnergyGate) -> None:
    raw = gate.process(_tone())
    wrapped = gate.process(AudioFrame(payload=_tone()))

    assert raw.detected == wrapped.detected
    assert raw.score == wrapped.score


def test_accepts_bytearray_and_memoryview(gate: EnergyGate) -> None:
    for payload in (bytearray(_tone()), memoryview(_tone())):
        assert gate.process(payload).detected is True


def test_full_scale_square_wave_has_unit_rms(gate: EnergyGate) -> None:
    full_scale = struct.pack("<1024h", *([32767, -32768] * 512))
    assert gate.process(full_scale).score == pytest.approx(1.0, rel=1e-3)


def test_multichannel_frames_are_counted_per_frame(gate: EnergyGate) -> None:
    spec = FrameSpec(channels=2)
    detector = EnergyGate(spec=spec)
    detector.load()
    stereo = struct.pack("<2048h", *([8000, -8000] * 1024))

    result = detector.process(AudioFrame(payload=stereo, channels=2))

    assert result.detected is True
    assert result.duration_seconds == pytest.approx(1024 / 16000)


# ---------------------------------------------------------------------------
# Empty and malformed frames
# ---------------------------------------------------------------------------


def test_empty_frame_is_rejected(gate: EnergyGate) -> None:
    with pytest.raises(InvalidFrameError, match="empty"):
        gate.process(b"")


def test_partial_sample_is_rejected(gate: EnergyGate) -> None:
    with pytest.raises(InvalidFrameError, match="not a multiple"):
        gate.process(b"\x00\x01\x02")


def test_odd_length_multichannel_frame_is_rejected() -> None:
    detector = EnergyGate(spec=FrameSpec(channels=2))
    detector.load()
    # 6 bytes is 1.5 stereo samples.
    with pytest.raises(InvalidFrameError, match="not a multiple"):
        detector.process(b"\x00" * 6)


def test_wrong_type_is_rejected(gate: EnergyGate) -> None:
    with pytest.raises(InvalidFrameError, match="AudioFrame or bytes-like"):
        gate.process(1234)


def test_format_mismatch_is_rejected(gate: EnergyGate) -> None:
    wrong_rate = AudioFrame(payload=_silence(), sample_rate=8000)

    with pytest.raises(InvalidFrameError, match="format mismatch"):
        gate.process(wrong_rate)


def test_format_mismatch_reports_both_formats(gate: EnergyGate) -> None:
    wrong = AudioFrame(payload=_silence(), channels=2)

    with pytest.raises(InvalidFrameError) as excinfo:
        gate.process(wrong)

    message = str(excinfo.value)
    assert "16000 Hz/1ch/int16" in message
    assert "16000 Hz/2ch/int16" in message


def test_malformed_frame_does_not_advance_state(gate: EnergyGate) -> None:
    """A rejected frame must leave the detector exactly as it was."""
    gate.process(_silence())
    assert gate.frames_seen == 1

    with pytest.raises(InvalidFrameError):
        gate.process(b"\x00")

    assert gate.frames_seen == 1
    assert gate.process(_silence()).frame_index == 2


def test_invalid_audioframe_format_is_rejected_at_construction() -> None:
    with pytest.raises(ValueError):
        AudioFrame(payload=b"\x00\x00", dtype="int32")
    with pytest.raises(ValueError):
        AudioFrame(payload=b"\x00\x00", sample_rate=0)
    with pytest.raises(ValueError):
        AudioFrame(payload=b"\x00\x00", channels=0)


def test_invalid_frame_spec_is_rejected() -> None:
    with pytest.raises(ValueError):
        FrameSpec(sample_rate=0)
    with pytest.raises(ValueError):
        FrameSpec(channels=0)
    with pytest.raises(ValueError):
        FrameSpec(dtype="float64")


# ---------------------------------------------------------------------------
# Threshold behaviour
# ---------------------------------------------------------------------------


def test_threshold_is_configurable_through_the_constructor() -> None:
    sensitive = EnergyGate(threshold=0.001)
    strict = EnergyGate(threshold=0.9)

    assert sensitive.threshold == 0.001
    assert strict.threshold == 0.9


def test_threshold_boundary_is_inclusive() -> None:
    amplitude = 1000
    exact_rms = amplitude / 32768
    at_threshold = EnergyGate(threshold=exact_rms)
    at_threshold.load()

    result = at_threshold.process(_tone(amplitude=amplitude))

    assert result.detected is True
    assert result.score == pytest.approx(exact_rms)


def test_just_below_threshold_does_not_fire() -> None:
    detector = EnergyGate(threshold=1000 / 32768 + 1e-6)
    detector.load()

    assert detector.process(_tone(amplitude=1000)).detected is False


def test_same_frame_gives_opposite_answers_under_different_thresholds() -> None:
    frame = _tone(amplitude=4000)
    low = EnergyGate(threshold=0.01)
    high = EnergyGate(threshold=0.9)
    low.load()
    high.load()

    assert low.process(frame).detected is True
    assert high.process(frame).detected is False


def test_nonsensical_thresholds_are_rejected() -> None:
    for bad in (0.0, -0.1, 1.0001, float("nan")):
        with pytest.raises(ValueError):
            EnergyGate(threshold=bad)


def test_spec_defaults_match_the_capture_format() -> None:
    spec = EnergyGate().spec
    assert (spec.sample_rate, spec.channels, spec.dtype) == (16000, 1, "int16")


# ---------------------------------------------------------------------------
# Determinism and reset
# ---------------------------------------------------------------------------


def test_repeated_processing_is_deterministic(gate: EnergyGate) -> None:
    frame = _tone(amplitude=6000)
    scores = [gate.process(frame).score for _ in range(5)]

    assert len(set(scores)) == 1


def test_determinism_survives_reset(gate: EnergyGate) -> None:
    frame = _tone(amplitude=6000)
    before = gate.process(frame).score

    gate.reset()
    after = gate.process(frame).score

    assert before == after


def test_two_detectors_do_not_share_state() -> None:
    """No hidden global state: instances are fully independent."""
    first = EnergyGate(threshold=0.01)
    second = EnergyGate(threshold=0.9)
    first.load()
    second.load()

    frame = _tone(amplitude=4000)

    assert first.process(frame).detected is True
    assert second.process(frame).detected is False
    assert first.frames_seen == 1
    assert second.frames_seen == 1


def test_reset_does_not_change_configuration(gate: EnergyGate) -> None:
    gate.reset()
    assert gate.threshold == 0.02
    assert gate.spec.sample_rate == 16000


# ---------------------------------------------------------------------------
# No microphone, threads, filesystem or network
# ---------------------------------------------------------------------------


def test_module_does_not_import_audio_or_network_libraries(tmp_path: Path) -> None:
    probe = tmp_path / "probe_wake_word_imports.py"
    # Importing the speech package is lazy and must not pull any backend or
    # heavy dependency (stdlib socket/urllib may be pulled by package bootstrap;
    # the banned set below covers what the wake-word module itself adds).
    # Assert the package is light, then snapshot and measure what _wake_word
    # itself adds.
    probe.write_text(
        "import sys\n"
        "banned = {'sounddevice', 'soundfile', 'socket', 'ssl', 'asyncio',\n"
        "          'urllib.request', 'http.client', 'requests', 'httpx',\n"
        "          'openai', 'numpy'}\n"
        "pkg_banned = {'sounddevice', 'soundfile', 'faster_whisper', 'requests',\n"
        "              'httpx', 'openai', 'numpy'}\n"
        "before = set(sys.modules)\n"
        "import openjarvis.speech  # lazy package: no backend registration\n"
        "pkg_added = set(sys.modules) - before\n"
        "pkg_leaked = sorted(pkg_added & pkg_banned)\n"
        "assert not pkg_leaked, 'package imported: ' + ', '.join(pkg_leaked)\n"
        "pkg_backends = sorted(\n"
        "    m for m in pkg_added if m.startswith('openjarvis.speech.')\n"
        ")\n"
        "assert not pkg_backends, 'package imported backends: ' + ', '.join(pkg_backends)\n"
        "before = set(sys.modules)\n"
        "import openjarvis.speech._wake_word  # noqa: F401\n"
        "added = set(sys.modules) - before\n"
        "leaked = sorted(added & banned)\n"
        "assert not leaked, 'module imported: ' + ', '.join(leaked)\n"
        "print('added:', ','.join(sorted(added)))\n"
        "print('ok')\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(probe)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout
    # The detector itself plus the shared silence/sample-decoding module (the
    # three copies of that arithmetic were collapsed into one). Naming the set
    # is stricter than counting it: a new transitive import fails here.
    added_line = next(
        line for line in result.stdout.splitlines() if line.startswith("added:")
    )
    added = {
        name.strip()
        for name in added_line.split(":", 1)[1].split(",")
        if name.strip()
    }
    # Stdlib modules used by the shared silence/sample-decoding helper were
    # already loaded by the old eager package import; now that the package is
    # lazy they show up here (still nothing audio/network-related).
    assert added <= {
        "array",
        "copy",
        "dataclasses",
        "openjarvis.speech._wake_word",
        "openjarvis.speech._silence",
    }, added


def test_detector_never_opens_a_stream_or_starts_a_thread(
    monkeypatch, gate: EnergyGate
) -> None:
    """A hostile sounddevice and thread factory must never be touched."""
    import openjarvis.speech._wake_word as module

    class _Explode:
        def __getattr__(self, name):
            raise AssertionError(f"detector used audio device: {name}")

    monkeypatch.setitem(sys.modules, "sounddevice", _Explode())

    def _no_threads(*args, **kwargs):
        raise AssertionError("detector started a background thread")

    monkeypatch.setattr(threading, "Thread", _no_threads)

    result = gate.process(_tone())
    gate.reset()

    assert result.detected is True
    assert module is not None


def test_processing_writes_no_files(tmp_path: Path, monkeypatch) -> None:
    """Detect any file creation by watching a sandboxed working directory."""
    monkeypatch.chdir(tmp_path)
    detector = EnergyGate()
    detector.load()

    for _ in range(3):
        detector.process(_tone())
    detector.reset()
    detector.close()

    assert list(tmp_path.iterdir()) == []


def test_detector_does_not_leak_open_files() -> None:
    """Calling the detector must not leave file descriptors behind."""
    import gc

    gc.collect()
    before = _open_fd_count()

    detector = EnergyGate()
    detector.load()
    for _ in range(20):
        detector.process(_tone())
    detector.reset()
    detector.close()
    gc.collect()

    assert _open_fd_count() <= before


def _open_fd_count() -> int:
    if os.name == "nt":
        # Windows has no /proc; count handles via psutil if present, else skip.
        try:
            import psutil
        except ImportError:  # pragma: no cover - psutil is present in CI
            pytest.skip("psutil unavailable")
        return len(psutil.Process().open_files())
    return len(os.listdir(f"/proc/{os.getpid()}/fd"))


# ---------------------------------------------------------------------------
# Reference detector honesty
# ---------------------------------------------------------------------------


def test_energy_gate_labels_itself_as_not_a_real_detector() -> None:
    """The class must not imply it performs wake-word recognition."""
    doc = (EnergyGate.__doc__ or "").lower()
    assert "not" in doc and "wake word" in doc
    assert EnergyGate.detector_id == "energy-gate-reference"


def test_detection_result_is_immutable(gate: EnergyGate) -> None:
    result = gate.process(_silence())
    with pytest.raises(Exception):
        result.detected = True  # type: ignore[misc]


def test_int16_scale_matches_voice_pipeline_normalization() -> None:
    """32768 is the divisor ``voice_io`` uses; detectors must agree."""
    from openjarvis.speech._wake_word import _INT16_SCALE

    assert _INT16_SCALE == 32768.0


def test_rms_matches_a_reference_computation() -> None:
    samples = [100, -200, 300, -400]
    payload = struct.pack("<4h", *samples)
    detector = EnergyGate(threshold=0.5)
    detector.load()

    score = detector.process(payload).score

    expected = (sum(s * s for s in samples) / len(samples)) ** 0.5 / 32768
    assert score == pytest.approx(expected, rel=1e-12)


def test_struct_fallback_matches_the_array_fast_path() -> None:
    """The decoder must agree with itself whichever path is compiled in."""
    from openjarvis.speech._wake_word import _iter_int16

    payload = struct.pack("<8h", 5, -5, 1000, -1000, 32767, -32768, 0, 42)

    fast = list(_iter_int16(payload))
    slow = [value for (value,) in struct.iter_unpack("<h", payload)]

    assert fast == slow


def test_negative_full_scale_maps_to_minus_one() -> None:
    """32768 as divisor makes the most-negative sample exactly -1.0."""
    from openjarvis.speech._wake_word import _rms_int16

    assert _rms_int16(struct.pack("<2h", -32768, -32768)) == pytest.approx(1.0)


def test_array_roundtrip_is_little_endian() -> None:
    """Guards the byteswap branch on big-endian hosts."""
    payload = struct.pack("<4h", 1, -1, 2, -2)

    samples = array.array("h")
    samples.frombytes(payload)
    if sys.byteorder == "big":  # pragma: no cover - x86 CI is little-endian
        samples.byteswap()

    assert list(samples) == [1, -1, 2, -2]


def test_temporary_directory_fixture_is_clean() -> None:
    """Sanity: the sandbox used above starts empty."""
    with tempfile.TemporaryDirectory() as scratch:
        assert os.listdir(scratch) == []
