"""Real-ONNX regression for the duplicate-wake cascade (P0).

This is the test the audit asked for, and the only one here that runs the
*installed* openWakeWord models. It opens **no microphone**: the listening stream
is a fake that serves a real "Hey Jarvis" clip and then digital silence, so the
whole ``WakeListener`` resume boundary is exercised against real inference.

Why a fake stream and not a fake detector
-----------------------------------------
The defect was in the *boundary* -- pausing to run a turn and resuming left the
detector's rolling buffer full of the utterance it had just fired on. A fake
detector agreeing to fire twice would only test the fake. Driving the real
``OpenWakeWordDetector`` means the retained-audio behaviour is upstream's own,
measured: without the reset, one clip produced ten detections one frame apart
(frames 10-19, scores 0.599 -> 0.633). With it, twelve silence frames after a
detection produce zero.

The clips are synthesized offline by the local Windows SAPI voice and are not
shipped with the repo, so this module skips (rather than fails) when they are
absent -- the same convention ``test_openwakeword.py`` uses for the model files.
"""

from __future__ import annotations

import wave
from pathlib import Path

import pytest

from openjarvis.speech._openwakeword import (
    OpenWakeWordDetector,
    probe_openwakeword,
)
from openjarvis.speech._wake_listener import WakeListener
from openjarvis.speech._wake_word import AudioFrame

MODEL_DIR = Path.home() / ".openjarvis" / "models" / "openwakeword"
CLIP_DIR = Path(r"C:\Users\i7\AppData\Local\Temp\opencode\jarvis-probe")
ZIRA = CLIP_DIR / "hj_MicrosoftZiraDesktop.wav"
DAVID = CLIP_DIR / "hj_MicrosoftDavidDesktop.wav"
JARVIS = CLIP_DIR / "j_MicrosoftZiraDesktop.wav"

#: openWakeWord scores 80 ms steps.
STEP = 1280  # int16 samples
FRAME_BYTES = STEP * 2
SILENT_FRAME = b"\x00" * FRAME_BYTES

real_assets = pytest.mark.skipif(
    not probe_openwakeword(model_dirs=(MODEL_DIR,)).available,
    reason="official openWakeWord assets are not installed locally",
)
needs_clips = pytest.mark.skipif(
    not (ZIRA.is_file() and DAVID.is_file()),
    reason="synthesized 'Hey Jarvis' clips are not available",
)

pytestmark = [real_assets, needs_clips]


# ---------------------------------------------------------------------------
# Audio helpers
# ---------------------------------------------------------------------------


def _resample_to_16k(path: Path, *, min_frames: int = 20) -> list[bytes]:
    """Read a clip and return 16 kHz mono ``int16`` frames of exactly 80 ms.

    The synthesized clips are 22.05 kHz; the detector's contract is 16 kHz, so
    they are resampled here with a plain linear interpolation. Nothing is
    normalized or trimmed -- the silence at the ends of the clip is part of
    what makes this a realistic "one utterance then quiet" sequence.
    """
    import numpy as np

    with wave.open(str(path), "rb") as wf:
        assert wf.getnchannels() == 1
        rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if rate != 16000:
        count = int(round(len(samples) * 16000 / rate))
        samples = np.interp(
            np.linspace(0.0, 1.0, count, endpoint=False),
            np.linspace(0.0, 1.0, len(samples), endpoint=False),
            samples,
        )
    pcm = np.clip(np.rint(samples), -32768, 32767).astype(np.int16)

    frames = [
        pcm[i : i + STEP].tobytes()
        for i in range(0, len(pcm) - STEP + 1, STEP)
    ]
    assert len(frames) >= min_frames, "clip too short to contain a wake phrase"
    return frames


class ClipThenSilence:
    """A listening stream: one clip, then digital silence forever.

    Mirrors ``sd.RawInputStream``: a context manager with ``read(n)``. Every
    read returns exactly one 80 ms frame, so the boundary between the clip and
    the silence is the real one the listener sees in production.
    """

    def __init__(self, clip_frames: list[bytes]) -> None:
        self._clip = list(clip_frames)
        self.opened = 0
        self.closed = 0
        self.reads = 0
        #: How many reads came from the clip (the rest were silence).
        self.clip_reads = 0

    def __enter__(self):
        self.opened += 1
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return None

    def read(self, n):
        assert n == STEP, f"listener asked for {n} samples, want {STEP}"
        self.reads += 1
        if self._clip:
            self.clip_reads += 1
            return self._clip.pop(0), False
        return SILENT_FRAME, False


def _listener(clip: list[bytes], *, reset_between_calls: bool = True):
    """A real detector behind the real listener, with a fake microphone."""
    detector = OpenWakeWordDetector(model_dir=MODEL_DIR)
    stream = ClipThenSilence(clip)
    listener = WakeListener(
        detector,
        stream_factory=lambda blocksize: stream,
        reset_between_calls=reset_between_calls,
    )
    return listener, detector, stream


def _bounded(frames: int):
    remaining = {"n": frames}

    def should_continue() -> bool:
        if remaining["n"] <= 0:
            return False
        remaining["n"] -= 1
        return True

    return should_continue


@pytest.fixture
def detector():
    det = OpenWakeWordDetector(model_dir=MODEL_DIR)
    det.load()
    yield det
    det.close()


# ---------------------------------------------------------------------------
# The regression
# ---------------------------------------------------------------------------


def test_real_model_one_clip_then_silence_yields_exactly_one_wake():
    """The headline assertion: one utterance, one wake -- then quiet.

    Two consecutive listening calls model the real cycle: detect, run a turn,
    resume listening. The second call sees only silence. If the detector's
    buffer is not cleared at the resume boundary, the tail of the *same* clip
    is still scoreable and the second call wakes again.
    """
    clip = _resample_to_16k(ZIRA)
    listener, detector, stream = _listener(clip)
    listener.prepare()
    try:
        first = listener.listen_until_detection(should_continue=_bounded(200))
        assert first is not None, "the installed model did not detect the clip"
        frames_after_first = listener.frames_scored

        # Resume: this is where the cascade used to start.
        second = listener.listen_until_detection(should_continue=_bounded(60))

        assert second is None, (
            "a second wake fired from silence after the clip finished "
            f"(score {getattr(second, 'score', 0.0):.3f}); the detector buffer "
            "was not cleared at the resume boundary"
        )
        assert stream.reads > frames_after_first, "the resume did not listen"
        assert stream.closed == 2, "each listen must close its own stream"
    finally:
        listener.close()


def test_real_model_does_not_wake_on_silence_alone():
    """Control: silence never fires, even with a warm detector."""
    listener, detector, _ = _listener([])  # no clip at all
    listener.prepare()
    try:
        result = listener.listen_until_detection(should_continue=_bounded(60))
        assert result is None
    finally:
        listener.close()


def test_real_model_repeated_independent_clips_still_detect():
    """Resetting must not cost detection: two separate utterances, two wakes.

    This guards the over-correction -- "never wake twice" would be satisfied by
    a detector that never wakes at all.
    """
    first_clip = _resample_to_16k(ZIRA)
    second_clip = _resample_to_16k(DAVID)

    listener, detector, stream = _listener(first_clip + second_clip)
    listener.prepare()
    try:
        wakes = []
        for _ in range(3):  # third call has no clip left; must stay quiet
            result = listener.listen_until_detection(should_continue=_bounded(200))
            wakes.append(result)
    finally:
        listener.close()

    assert wakes[0] is not None, "first clip did not wake"
    assert wakes[1] is not None, "second clip did not wake after a reset"
    assert wakes[2] is None, "silence after both clips must not wake"


def test_real_model_lacks_a_cascade_only_with_the_boundary():
    """Proof the boundary is the fix: without it, silence keeps firing.

    This is the failing behaviour reproduced on the installed model. It is the
    before/after in one test so the regression cannot quietly disappear.
    """
    clip = _resample_to_16k(ZIRA)

    leaky, _, _ = _listener(clip, reset_between_calls=False)
    leaky.prepare()
    try:
        assert leaky.listen_until_detection(should_continue=_bounded(200))
        # Same silence-only resume, but no reset: the stale buffer re-fires.
        # Each wake now needs 3 consecutive high frames, so the clip tail that
        # remains queued supports two more detections (6 high frames), not
        # three as it did before the false-wake confirmation window.
        extra = [
            leaky.listen_until_detection(should_continue=_bounded(20))
            for _ in range(2)
        ]
        assert all(r is not None for r in extra), (
            "expected the retained-audio cascade without a reset boundary"
        )
    finally:
        leaky.close()


@pytest.mark.skipif(
    not JARVIS.is_file(),
    reason="synthesized bare 'Jarvis' clip is not available",
)
def test_real_model_detects_bare_jarvis_as_a_wake_phrase():
    """The installed model already recognises "Jarvis" without "Hey".

    Same detector, same threshold: only the phrase is shorter. This guards the
    second wake phrase so it cannot silently regress to "Hey Jarvis" only.
    """
    clip = _resample_to_16k(JARVIS, min_frames=10) + [SILENT_FRAME] * 4
    listener, detector, _ = _listener(clip)
    listener.prepare()
    try:
        result = listener.listen_until_detection(should_continue=_bounded(200))
        assert result is not None, "the installed model did not detect bare 'Jarvis'"
        # Detection happens at the shipped runtime default (0.55 after the
        # OJ-P39 false-trigger fix), not a historical hard-coded 0.5.
        assert result.score >= detector.threshold
        assert detector.threshold == 0.55
    finally:
        listener.close()


def test_real_model_reset_keeps_the_session_loaded(detector):
    """The boundary must be cheap: reset reuses the ONNX sessions."""
    clip = _resample_to_16k(ZIRA)
    frames = [AudioFrame(payload=f) for f in clip]

    for frame in frames:
        detector.process(frame)

    before = detector._frames_seen  # noqa: SLF001 - documented diagnostic seam
    assert before > 0
    detector.reset()
    assert detector._frames_seen == 0  # noqa: SLF001

    # Still usable immediately, without a reload.
    result = detector.process(AudioFrame(payload=SILENT_FRAME))
    assert result.detected is False
