"""Part B: barge-in -- interrupting TTS by speaking.

Everything here uses mocked devices and a scripted stream. **No test in this
file demonstrates real microphone, wake-word, STT or TTS behaviour**; those
require the optional voice extras and a live device, and are reported separately.

The recognition path is exercised through ``BargeInMonitor.listen_once``, which
composes the same ``_read_frames`` + ``_judge`` steps the worker uses; only the
device-guard scoping differs, and that is pinned by its own test. Only the
lifecycle tests use a thread, and they join it.
"""

from __future__ import annotations

import io
import sys
import threading
import time
import types
import wave
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from openjarvis.speech._barge_in import BARGE_IN_OWNER, BargeInMonitor
from openjarvis.speech._voice_pipeline import (
    GuardedMicrophoneCapture,
    HalfDuplexController,
    PlaybackInProgress,
    VoicePipelineTts,
)
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeBackend:
    backend_id = "fake"

    def __init__(self, audio: bytes = b"RIFFchunk") -> None:
        self.audio = audio
        self.calls: list[str] = []

    def synthesize(self, text: str) -> bytes:
        self.calls.append(text)
        return self.audio


class RecordingPlayer:
    """Blocking player that can fire a hook per playback."""

    def __init__(self) -> None:
        self.played: list[bytes] = []
        self.hooks: list = []

    def __call__(self, audio: bytes) -> None:
        index = len(self.played)
        self.played.append(audio)
        if index < len(self.hooks):
            self.hooks[index]()


class FakeMonitor:
    """Stand-in for the real monitor, with no thread and no device."""

    def __init__(self, *, fire: bool = False, start_ok: bool = True) -> None:
        self.fire = fire
        self.start_ok = start_ok
        self.starts = 0
        self.stops = 0

    def start(self, *, on_interrupt=None) -> bool:
        self.starts += 1
        if self.fire and on_interrupt is not None:
            on_interrupt()
        return self.start_ok

    def stop(self) -> None:
        self.stops += 1


class ScriptedStream:
    """Context-manager stream that replays scripted reads then returns nothing."""

    def __init__(self, frames) -> None:
        self._frames = list(frames)
        self.reads = 0
        self.entered = 0
        self.exited = 0

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, *exc_info) -> None:
        self.exited += 1

    def read(self, size):
        self.reads += 1
        if not self._frames:
            return b"", None
        return self._frames.pop(0), None


class FailingStream:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def __enter__(self):
        return self

    def __exit__(self, *exc_info) -> None:
        return None

    def read(self, size):
        raise self.error


class FakeGuard:
    """Records ownership, exactly like ``microphone_guard`` does."""

    def __init__(self) -> None:
        self.owner = None
        self.holds = 0

    @contextmanager
    def hold(self, owner: str, timeout=None):
        self.holds += 1
        self.owner = owner
        try:
            yield
        finally:
            self.owner = None


class FakeStt:
    def __init__(self, text: str = "stop", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.received: list[bytes] = []

    def transcribe(self, audio, *, format="wav"):  # noqa: ANN001, A002
        self.received.append(audio)
        if self.error is not None:
            raise self.error
        return self.text


#: int16 payloads used by ``SilenceTracker``: rms 1200 is above the 500 default.
def _loud(frames: int = 256) -> bytes:
    return (1200).to_bytes(2, "little", signed=True) * frames


def _quiet(frames: int = 256) -> bytes:
    return b"\x00\x00" * frames


def _level(rms: int, frames: int = 256) -> bytes:
    """A constant-amplitude int16 payload at raw RMS *rms*."""
    return int(rms).to_bytes(2, "little", signed=True) * frames


def _utterance() -> list[bytes]:
    """~256 ms of speech (above the 180 ms minimum) then enough silence to end."""
    return [_loud()] * 8 + [_quiet()] * 40


def _monitor(stt=None, **kwargs) -> BargeInMonitor:
    monitor = BargeInMonitor(stt or FakeStt(), guard=FakeGuard(), **kwargs)
    monitor._running.set()
    return monitor


# ---------------------------------------------------------------------------
# Playback cancellation
# ---------------------------------------------------------------------------


def test_stop_during_playback_ends_the_reply() -> None:
    controller = HalfDuplexController(tail_seconds=0.35)
    backend = FakeBackend()
    player = RecordingPlayer()
    tts = VoicePipelineTts(backend, half_duplex=controller, player=player)
    seen = {}

    def stop_it() -> None:
        seen["was_speaking"] = controller.is_speaking
        seen["stopped"] = tts.request_stop()

    player.hooks = [stop_it]

    tts.speak_chunks(["one.", "two.", "three."])

    assert player.played == [b"RIFFchunk"]
    assert seen == {"was_speaking": True, "stopped": True}
    assert tts.stop_requested is True
    assert controller.is_speaking is False


def test_buffered_audio_is_never_played_after_a_stop() -> None:
    """Lookahead may have rendered chunk 2; it must not reach the speaker."""
    backend = FakeBackend()
    player = RecordingPlayer()
    tts = VoicePipelineTts(backend, player=player)
    player.hooks = [lambda: tts.request_stop()]

    tts.speak_chunks(["alpha.", "beta.", "gamma."])

    assert len(player.played) == 1
    # The stop happened mid-sequence, so synthesis for the next chunk had
    # already been queued -- that is exactly the buffered audio being dropped.
    assert len(backend.calls) >= 2


def test_stop_during_streamed_tts_drops_the_rest() -> None:
    backend = FakeBackend()
    player = RecordingPlayer()
    tts = VoicePipelineTts(backend, player=player)

    with tts.speech_window():
        tts.synthesize_and_play("first sentence")
        tts.request_stop()
        tts.synthesize_and_play("second sentence")

    assert player.played == [b"RIFFchunk"]
    assert tts.stop_requested is True


def test_repeated_interruption_requests_are_idempotent() -> None:
    controller = HalfDuplexController(tail_seconds=0.0)
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), half_duplex=controller, player=player)

    assert tts.request_stop() is False  # nothing playing yet
    tts.request_stop()
    tts.request_stop()

    # A new utterance clears the previous stop and plays in full.
    tts.speak_chunks(["only chunk"])

    assert player.played == [b"RIFFchunk"]
    assert tts.stop_requested is False


def test_stop_request_after_playback_is_ignored() -> None:
    """A late transcription must not retroactively cancel a spoken reply."""
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), player=player)

    tts.speak_chunks(["a full reply."])

    assert tts.stop_requested is False
    assert tts.request_stop() is False
    assert tts.stop_requested is False


def test_interrupted_playback_arms_the_reverberation_tail() -> None:
    """An utterance cut mid-word must not let the mic open on its own decay."""
    clock = FakeClock()
    controller = HalfDuplexController(tail_seconds=0.35, clock=clock)
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), half_duplex=controller, player=player)
    player.hooks = [lambda: tts.request_stop()]

    tts.speak_chunks(["one.", "two."])

    assert controller.may_capture() is False
    clock.advance(0.4)
    assert controller.may_capture() is True


# ---------------------------------------------------------------------------
# Monitor lifecycle inside the speech window
# ---------------------------------------------------------------------------


def test_monitor_starts_and_stops_with_the_window() -> None:
    monitor = FakeMonitor()
    tts = VoicePipelineTts(FakeBackend(), player=RecordingPlayer())
    tts.attach_barge_in(monitor)

    tts.speak_chunks(["hello."])

    assert (monitor.starts, monitor.stops) == (1, 1)


def test_fixed_acknowledgement_does_not_open_the_microphone() -> None:
    monitor = FakeMonitor()
    tts = VoicePipelineTts(FakeBackend(), player=RecordingPlayer())
    tts.attach_barge_in(monitor)

    tts.speak_fixed("Yes?")

    assert monitor.starts == 0


def test_unavailable_monitor_does_not_block_playback() -> None:
    monitor = FakeMonitor(start_ok=False)
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), player=player)
    tts.attach_barge_in(monitor)

    tts.speak_chunks(["still spoken."])

    assert player.played == [b"RIFFchunk"]
    assert monitor.stops == 0  # never started, so never stopped
    assert tts.stop_requested is False


def test_monitor_interrupt_cancels_playback_from_inside_the_window() -> None:
    monitor = FakeMonitor(fire=True)
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), player=player)
    tts.attach_barge_in(monitor)

    tts.speak_chunks(["one.", "two."])

    assert player.played == []
    assert tts.stop_requested is True


# ---------------------------------------------------------------------------
# Recognition
# ---------------------------------------------------------------------------


def test_spoken_stop_phrase_sets_the_interrupt_flag() -> None:
    stt = FakeStt("Stop.")
    monitor = _monitor(stt, spoken_text=lambda: "")

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is True
    assert monitor.last_transcript == "Stop."
    assert stt.received and stt.received[0].startswith(b"RIFF")


def test_callback_runs_once_on_detection() -> None:
    calls: list[int] = []
    monitor = _monitor(FakeStt("never mind"), spoken_text=lambda: "")
    # ``start()`` is what installs the callback in production; the thread is
    # what this test avoids, so the same attribute is set directly.
    monitor._on_interrupt = lambda: calls.append(1)

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted
    assert calls == [1]


def test_non_stop_speech_is_not_an_interruption() -> None:
    monitor = _monitor(FakeStt("what is the weather"), spoken_text=lambda: "")

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is False


def test_jarvis_own_words_are_not_an_interruption() -> None:
    """Speaker leakage is real without AEC; a substring of the reply is ignored."""
    monitor = _monitor(
        FakeStt("stop"),
        spoken_text=lambda: "I cannot stop the timer without a value.",
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is False


@pytest.mark.parametrize(
    "text",
    [
        "Jarvis, stop",
        "Hey Jarvis, stop.",
        "friend stop",
        "Hey friend, stop",
        "Jarvis, never mind",
    ],
)
def test_stop_with_wake_word_or_misheard_name_still_interrupts(text: str) -> None:
    """The user often says the name with "stop"; STT may hear it as "friend"."""
    monitor = _monitor(FakeStt(text), spoken_text=lambda: "")

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is True
    assert monitor.last_transcript == text


def test_mixed_echo_and_stop_interrupts() -> None:
    """With no AEC, Whisper returns the reply and the user's "stop" together."""
    spoken = "I cannot stop the timer without a value."
    monitor = _monitor(
        FakeStt(f"{spoken} Stop."),
        spoken_text=lambda: spoken,
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is True
    assert monitor.last_interrupt_text == "stop"


def test_a_quiet_stop_over_playback_uses_the_adaptive_gate() -> None:
    """A 150-RMS "stop" used to be discarded by the fixed 500 gate.

    Command capture already uses the ambient-calibrated gate; barge-in must
    match it or a soft phrase over playback never reaches Whisper.
    """
    stt = FakeStt("stop")
    monitor = _monitor(stt, spoken_text=lambda: "")
    frames = [_quiet()] * 6 + [_level(150)] * 8 + [_quiet()] * 40

    monitor.listen_once(ScriptedStream(frames))

    assert stt.received
    assert monitor.interrupted is True


def test_unpunctuated_echo_and_stop_interrupts_and_keeps_the_stop_phrase() -> None:
    spoken = "I cannot stop the timer without a value."
    monitor = _monitor(
        FakeStt(f"{spoken} stop"),
        spoken_text=lambda: spoken,
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is True
    assert monitor.last_transcript == f"{spoken} stop"
    assert monitor.last_interrupt_text == "stop"


def test_stop_inside_unpunctuated_echo_interrupts() -> None:
    """The capture window can start and end mid-reply, leaving "stop" internal."""
    spoken = (
        "Once upon a time there was a small robot who loved to read books "
        "in the garden every morning."
    )
    monitor = _monitor(
        FakeStt("upon a time stop it was just"),
        spoken_text=lambda: spoken,
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is True
    assert monitor.last_interrupt_text == "stop it"


@pytest.mark.parametrize(
    "text", ["Stop, Jarvis", "Stop it, Jarvis", "to'xta", "To'xtang", "toxta"]
)
def test_stop_variants_and_uzbek_stop_interrupt(text: str) -> None:
    monitor = _monitor(FakeStt(text), spoken_text=lambda: "")

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is True
    assert monitor.last_interrupt_text == text


def test_unpunctuated_leading_stop_and_echo_interrupts() -> None:
    spoken = "I cannot stop the timer without a value."
    monitor = _monitor(
        FakeStt(f"stop {spoken}"),
        spoken_text=lambda: spoken,
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is True
    assert monitor.last_interrupt_text == "stop"


def test_partial_pure_echo_is_not_an_interruption() -> None:
    """An echo fragment that happens to end in the word "stop" is still echo."""
    spoken = "I cannot stop the timer without a value."
    monitor = _monitor(
        FakeStt("I cannot stop"),
        spoken_text=lambda: spoken,
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is False


def test_punctuated_pure_echo_with_a_stop_clause_is_not_an_interruption() -> None:
    spoken = "Stop. The timer is still running."
    monitor = _monitor(
        FakeStt("Stop. The timer is still running."),
        spoken_text=lambda: spoken,
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is False


def test_barge_in_writes_only_privacy_safe_diagnostics(tmp_path) -> None:
    from openjarvis.speech._voice_telemetry import (
        SAFE_FIELDS,
        VoiceDiagnosticsLog,
        diagnostics_path,
    )

    spoken = "I cannot stop the timer without a value."
    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-barge")
    monitor = _monitor(
        FakeStt(f"{spoken} stop"),
        spoken_text=lambda: spoken,
        diagnostics=log,
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    lines = diagnostics_path(tmp_path).read_text(encoding="utf-8").splitlines()
    records = [__import__("json").loads(line) for line in lines]
    assert records
    for record in records:
        assert record["event"] == "barge_in"
        assert set(record) <= SAFE_FIELDS
        assert "transcript" not in record
    match = [r for r in records if r.get("barge_stage") == "match"]
    assert match
    assert match[-1]["barge_status"] == "stop"
    assert match[-1]["barge_match_reason"] == "stop_over_echo"
    assert match[-1]["barge_transcript_category"] == "other"
    raw = "\n".join(lines)
    assert "cannot" not in raw and "timer" not in raw


def test_echo_only_is_not_an_interruption() -> None:
    """Speaker leakage without a user stop phrase must never interrupt."""
    spoken = "I cannot stop the timer without a value."
    monitor = _monitor(FakeStt(spoken), spoken_text=lambda: spoken)

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is False


def test_echo_plus_an_ordinary_command_is_not_a_stop() -> None:
    """A non-stop clause that is not echo must not be treated as a stop."""
    spoken = "I cannot stop the timer without a value."
    monitor = _monitor(
        FakeStt(f"{spoken} stop the music"),
        spoken_text=lambda: spoken,
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is False


def test_silence_is_never_transcribed() -> None:
    stt = FakeStt("stop")
    monitor = _monitor(stt, spoken_text=lambda: "")

    monitor.listen_once(ScriptedStream([_quiet()] * 40))

    assert stt.received == []
    assert monitor.interrupted is False


def test_a_short_click_is_not_transcribed_as_a_stop_phrase() -> None:
    """Two loud frames (~64 ms) plus a long buffered tail is not speech.

    Trailing silence used to count towards the minimum duration, so a click or
    door slam always passed the guard and reached Whisper.
    """
    stt = FakeStt("stop")
    monitor = _monitor(stt, spoken_text=lambda: "")

    monitor.listen_once(ScriptedStream([_loud()] * 2 + [_quiet()] * 40))

    assert stt.received == []
    assert monitor.interrupted is False


def test_fast_one_syllable_stop_is_not_rejected_as_too_short() -> None:
    """Real trials had loud 0.13-0.16 s attempts dropped by the old 0.18 s gate."""
    stt = FakeStt("stop")
    monitor = _monitor(stt, spoken_text=lambda: "")

    # Four loud frames = ~128 ms, above the 90 ms default but below the old
    # 180 ms threshold.
    monitor.listen_once(ScriptedStream([_loud()] * 4 + [_quiet()] * 40))

    assert stt.received
    assert monitor.interrupted is True


def test_minimum_speech_is_measured_on_loud_frames_only() -> None:
    # Three loud frames = 96 ms, below an explicitly requested 180 ms minimum
    # even though the buffered utterance is ~1.3 s with trailing silence.
    stt = FakeStt("stop")
    monitor = _monitor(stt, spoken_text=lambda: "", min_speech_seconds=0.18)
    monitor.listen_once(ScriptedStream([_loud()] * 3 + [_quiet()] * 40))
    assert stt.received == []

    # The same utterance passes under the 90 ms default, proving the guard is
    # on measured speech, not a fixed frame count or total buffer length.
    stt2 = FakeStt("stop")
    monitor2 = _monitor(stt2, spoken_text=lambda: "")
    monitor2.listen_once(ScriptedStream([_loud()] * 3 + [_quiet()] * 40))
    assert stt2.received
    assert monitor2.interrupted is True


def test_a_short_spoken_word_meets_the_minimum_duration() -> None:
    """A one-word stop ("stop") is ~250 ms; the guard must not reject it."""
    stt = FakeStt("stop")
    monitor = _monitor(stt, spoken_text=lambda: "")

    monitor.listen_once(ScriptedStream([_loud()] * 8 + [_quiet()] * 40))

    assert stt.received
    assert monitor.interrupted is True


def test_transcription_failure_is_reported_not_raised() -> None:
    monitor = _monitor(
        FakeStt(error=RuntimeError("whisper exploded")), spoken_text=lambda: ""
    )

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is False
    assert "whisper exploded" in monitor.last_error


def test_device_error_during_interruption_is_recorded() -> None:
    monitor = _monitor(FakeStt("stop"), spoken_text=lambda: "")

    monitor.listen_once(FailingStream(OSError("device lost")))

    assert monitor.interrupted is False
    assert "device lost" in monitor.last_error


def test_goodbye_over_the_reply_is_recorded_for_the_conversation_exit() -> None:
    """Barge-in recognises "goodbye" through the stop matcher and keeps the text.

    ``AssistantLoop`` reads ``last_transcript`` to tell "close the conversation"
    apart from "end the session" (see ``_interrupted_with_exit``).
    """
    from openjarvis.speech._conversation import is_conversation_exit

    monitor = _monitor(FakeStt("Goodbye."), spoken_text=lambda: "")

    monitor.listen_once(ScriptedStream(_utterance()))

    assert monitor.interrupted is True
    assert monitor.last_transcript == "Goodbye."
    assert monitor.last_interrupt_text == "Goodbye."
    assert is_conversation_exit(monitor.last_interrupt_text)


def test_unavailable_barge_in_device_is_recorded_and_not_raised(monkeypatch) -> None:
    """A missing microphone must not block playback or crash the monitor."""
    fake_sd = types.ModuleType("sounddevice")

    def must_not_open(**_kwargs):
        raise AssertionError("unresolved device was opened")

    fake_sd.RawInputStream = must_not_open
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    manager = SimpleNamespace(
        describe=lambda: SimpleNamespace(resolved=False, error="unplugged")
    )
    monitor = BargeInMonitor(
        FakeStt("stop"),
        guard=FakeGuard(),
        device_manager=manager,
        spoken_text=lambda: "",
    )

    assert monitor.start() is True
    deadline = time.monotonic() + 2.0
    while not monitor.last_error and monitor.active and time.monotonic() < deadline:
        time.sleep(0.005)
    monitor.stop()

    assert "microphone unavailable" in monitor.last_error
    assert "unplugged" in monitor.last_error
    assert monitor.interrupted is False


def test_barge_in_resamples_a_native_rate_stereo_device(monkeypatch) -> None:
    """The monitor opens the format the device accepted and feeds 16 kHz mono."""
    opened: list[dict] = []

    # 1536 stereo int16 frames at 48 kHz -> 512 mono samples at 16 kHz per read.
    native_loud = (1200).to_bytes(2, "little", signed=True) * (1536 * 2)
    native_quiet = b"\x00\x00" * (1536 * 2)
    native_stream = ScriptedStream([native_loud] * 8 + [native_quiet] * 40)

    class FakeRawInputStream:
        def __init__(self, **kwargs):
            opened.append(kwargs)

        def __enter__(self):
            native_stream.__enter__()
            return self

        def __exit__(self, *exc_info):
            return native_stream.__exit__(*exc_info)

        def read(self, size):
            return native_stream.read(size)

    fake_sd = types.ModuleType("sounddevice")
    fake_sd.RawInputStream = FakeRawInputStream
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

    manager = SimpleNamespace(
        describe=lambda: SimpleNamespace(
            resolved=True,
            capture_sample_rate=48000.0,
            capture_channels=2,
        )
    )
    stt = FakeStt("stop")
    monitor = BargeInMonitor(
        stt,
        guard=FakeGuard(),
        device_manager=manager,
        spoken_text=lambda: "",
    )
    monitor._running.set()  # noqa: SLF001 - same seam as _monitor()

    stream = monitor._open_reader()  # noqa: SLF001
    with stream as reader:
        frames = monitor._read_frames(reader)  # noqa: SLF001
    monitor._judge(frames)  # noqa: SLF001

    assert opened[0]["samplerate"] == 48000.0
    assert opened[0]["channels"] == 2
    assert opened[0]["blocksize"] == 1536
    assert monitor.interrupted is True
    assert stt.received
    with wave.open(io.BytesIO(stt.received[0]), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getframerate() == 16000
        assert handle.getnframes() >= 8 * 512


# ---------------------------------------------------------------------------
# Thread lifecycle, guard ownership, microphone handoff
# ---------------------------------------------------------------------------


class _SlowStream(ScriptedStream):
    def read(self, size):
        time.sleep(0.005)
        return _quiet(), None


def test_start_and_stop_release_the_microphone() -> None:
    guard = FakeGuard()
    monitor = BargeInMonitor(
        FakeStt(), guard=guard, reader=lambda n: _SlowStream([]), spoken_text=lambda: ""
    )

    assert monitor.start() is True
    assert monitor.active is True
    deadline = time.monotonic() + 1.0
    while guard.owner != BARGE_IN_OWNER and time.monotonic() < deadline:
        time.sleep(0.005)
    assert guard.owner == BARGE_IN_OWNER

    monitor.stop()

    assert monitor.active is False
    assert guard.owner is None
    assert monitor.stops == 1


def test_microphone_is_released_before_transcription() -> None:
    """STT must not hold the guard: ``acquire`` fails at once when busy.

    A slow Whisper load would otherwise collide with the wake listener, which
    opens its own stream immediately after a turn.
    """
    guard = FakeGuard()
    owners: list = []
    transcribed = threading.Event()

    class GuardObservingStt(FakeStt):
        def transcribe(self, audio, *, format="wav"):  # noqa: ANN001, A002
            owners.append(guard.owner)
            transcribed.set()
            return "stop"

    monitor = BargeInMonitor(
        GuardObservingStt(),
        guard=guard,
        reader=lambda _size: ScriptedStream(_utterance()),
        spoken_text=lambda: "",
    )

    assert monitor.start() is True
    assert transcribed.wait(2.0), "barge-in never transcribed the utterance"
    monitor.stop()

    assert owners == [None]  # the device was free when STT ran
    assert monitor.interrupted is True


def test_monitor_without_a_transcriber_refuses_to_start() -> None:
    monitor = BargeInMonitor(None, guard=FakeGuard())

    assert monitor.available is False
    assert monitor.start() is False
    assert "transcriber" in monitor.last_error


def test_stop_is_safe_when_never_started() -> None:
    monitor = BargeInMonitor(FakeStt(), guard=FakeGuard())
    monitor.stop()
    monitor.stop()
    assert monitor.stops == 2


def test_monitor_keeps_listening_after_startup_silence() -> None:
    """The confirmed hardware failure: the worker died after one silent cycle.

    ``_read_frames`` stops after ``startup_seconds`` with no speech. Returning
    from the worker at that point left a reply with no listener, so "Stop!"
    said a second into playback was never heard.
    """
    # Enough quiet frames to hit the 1 s startup timeout, then the utterance.
    stream = ScriptedStream([_quiet()] * 40 + _utterance())
    monitor = BargeInMonitor(
        FakeStt("Stop!"),
        guard=FakeGuard(),
        reader=lambda _size: stream,
        spoken_text=lambda: "",
    )

    assert monitor.start() is True
    deadline = time.monotonic() + 2.0
    while not monitor.interrupted and time.monotonic() < deadline:
        time.sleep(0.005)
    monitor.stop()

    assert monitor.interrupted is True
    assert monitor.last_transcript == "Stop!"


class _GateAfterStream(ScriptedStream):
    """Hold reads after *after* until *gate* is set, keeping the worker alive."""

    def __init__(self, frames, gate, after: int) -> None:
        super().__init__(frames)
        self._gate = gate
        self._after = after

    def read(self, size):
        if self.reads >= self._after:
            self._gate.wait(2.0)
        return super().read(size)


def test_spoken_stop_after_startup_silence_cancels_active_playback() -> None:
    """A stop said later in a long reply stops the current chunk immediately.

    The gated stream lets the first startup-timeout cycle complete, then waits
    until playback is actually running before delivering the utterance. The
    player polls ``stop_requested`` like ``play_wav`` does, so the second and
    third queued chunks must never reach it.
    """
    playing = threading.Event()
    stream = _GateAfterStream([_quiet()] * 40 + _utterance(), playing, after=5)
    monitor = BargeInMonitor(
        FakeStt("Stop!"),
        guard=FakeGuard(),
        reader=lambda _size: stream,
        spoken_text=lambda: "",
    )
    played: list[bytes] = []

    def player(audio: bytes) -> None:
        played.append(audio)
        playing.set()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not tts.stop_requested:
            time.sleep(0.005)

    tts = VoicePipelineTts(FakeBackend(), player=player)
    tts.attach_barge_in(monitor)

    tts.speak_chunks(["first sentence.", "second sentence.", "third sentence."])

    assert playing.is_set()
    assert len(played) == 1
    assert tts.stop_requested is True
    assert tts.last_metrics.playback_status == "interrupted"


# ---------------------------------------------------------------------------
# Session integration
# ---------------------------------------------------------------------------


class FakeAudio:
    def __init__(self, audio: bytes = b"RIFFfake") -> None:
        self.audio = audio

    def capture(self, *, max_seconds: float) -> bytes:
        return self.audio


def _session(tts, respond):
    return VoiceSessionManager(
        detector=None,
        audio_input=FakeAudio(),
        stt=FakeStt("how tall is everest"),
        tts=tts,
        respond=respond,
        config=VoiceSessionConfig(cooldown_seconds=0.0, max_capture_seconds=1.0),
        sleeper=lambda _seconds: None,
    )


def test_interrupted_turn_returns_to_armed_without_an_error() -> None:
    controller = HalfDuplexController(tail_seconds=0.0)
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), half_duplex=controller, player=player)
    tts.attach_barge_in(FakeMonitor(fire=True))

    manager = _session(tts, respond=lambda text: "A long answer that gets cut off.")
    token = manager.arm()

    reply = manager.run_turn(token=token)

    assert reply == ""
    assert manager.state is WakeState.ARMED
    assert manager.last_turn_timing is not None
    assert manager.last_turn_timing.cancelled is True
    assert player.played == []
    assert tts.stop_requested is False  # cleared on the way out


# ---------------------------------------------------------------------------
# Reply-level window and stale transcription generation
# ---------------------------------------------------------------------------


def test_reply_window_keeps_one_monitor_across_streamed_batches() -> None:
    """Between streamed batches no audio plays, but the reply is still live."""
    monitor = FakeMonitor()
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), player=player)
    tts.attach_barge_in(monitor)

    with tts.reply_window():
        with tts.speech_window():
            tts.synthesize_and_play("first sentence")
        assert monitor.starts == 1 and monitor.stops == 0
        # A stop recognised while the next sentence is generated must still
        # reach the reply: the outer window is open even though the inner
        # batch window has closed.
        assert tts.request_stop(reason="barge-in") is True
        with tts.speech_window():
            tts.synthesize_and_play("second sentence")

    assert player.played == [b"RIFFchunk"]
    assert monitor.starts == 1
    assert monitor.stops == 1
    assert tts.stop_requested is True


def test_nested_batch_window_does_not_clear_stop_or_restart_monitor() -> None:
    monitor = FakeMonitor()
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), player=player)
    tts.attach_barge_in(monitor)

    with tts.reply_window():
        tts.speak_chunks(["first sentence."])
        assert tts.request_stop(reason="barge-in") is True
        tts.speak_chunks(["second sentence."])

    assert player.played == [b"RIFFchunk"]
    assert monitor.starts == 1
    assert monitor.stops == 1


class _RecordingDiagnostics:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def record(self, event: str, **fields) -> None:
        self.events.append((event, fields))


def test_stale_generation_is_discarded_before_transcription() -> None:
    diagnostics = _RecordingDiagnostics()
    stt = FakeStt("stop")
    monitor = _monitor(stt, spoken_text=lambda: "", diagnostics=diagnostics)
    called: list[bool] = []
    monitor._on_interrupt = lambda: called.append(True) or True
    stale_epoch = monitor._epoch
    monitor._epoch += 1  # a newer window started while this one was in flight

    monitor._judge([_loud()] * 8, epoch=stale_epoch, spoken_snapshot="")

    assert monitor.interrupted is False
    assert called == []
    assert stt.received == [], "stale audio must not spend Whisper time"
    assert any(
        fields.get("barge_stage") == "stale"
        and fields.get("barge_status") == "discarded"
        for event, fields in diagnostics.events
        if event == "barge_in"
    )


def test_epoch_advancing_during_transcription_discards_the_result() -> None:
    diagnostics = _RecordingDiagnostics()
    holder: dict[str, BargeInMonitor] = {}

    class EpochChangingStt:
        def transcribe(self, audio, *, format="wav"):  # noqa: ANN001, A002
            holder["monitor"]._epoch += 1
            return "stop"

    monitor = BargeInMonitor(
        EpochChangingStt(),
        guard=FakeGuard(),
        spoken_text=lambda: "",
        diagnostics=diagnostics,
    )
    holder["monitor"] = monitor
    monitor._on_interrupt = lambda: True

    monitor._judge([_loud()] * 8, epoch=monitor._epoch, spoken_snapshot="")

    assert monitor.interrupted is False
    assert any(
        fields.get("barge_stage") == "stale"
        and fields.get("barge_status") == "discarded"
        for event, fields in diagnostics.events
        if event == "barge_in"
    )


def test_echo_matching_uses_the_spoken_snapshot_from_capture_end() -> None:
    """The reply moves on during slow STT; echo is judged against capture time."""
    current = {"text": "I cannot stop the timer."}
    stt = FakeStt("I cannot stop the timer. stop")
    monitor = _monitor(stt, spoken_text=lambda: current["text"])
    interrupts: list[bool] = []
    monitor._on_interrupt = lambda: interrupts.append(True) or True

    frames = monitor._read_frames(ScriptedStream(_utterance()))
    # By judge time the reply has advanced to an unrelated sentence.
    current["text"] = "The weather tomorrow is sunny."
    monitor._judge(frames, spoken_snapshot=monitor._pending_spoken_text)

    assert interrupts == [True]
    assert monitor.interrupted is True
    assert monitor.last_interrupt_text == "stop"


def test_uninterrupted_turn_still_speaks_and_counts_as_completed() -> None:
    controller = HalfDuplexController(tail_seconds=0.0)
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), half_duplex=controller, player=player)
    tts.attach_barge_in(FakeMonitor())

    manager = _session(tts, respond=lambda text: "Everest is 8849 m.")
    token = manager.arm()

    reply = manager.run_turn(token=token)

    assert reply == "Everest is 8849 m."
    assert player.played
    assert manager.state is WakeState.ARMED
    assert manager.last_turn_timing.cancelled is False


def test_capture_is_still_refused_while_playback_holds_the_path() -> None:
    """The safety interlock barge-in relies on is not weakened."""
    controller = HalfDuplexController(tail_seconds=0.0)
    capture = GuardedMicrophoneCapture(half_duplex=controller)

    controller.begin_speaking()
    with pytest.raises(PlaybackInProgress):
        capture.capture(max_seconds=1.0)


def test_microphone_handoff_after_interruption() -> None:
    clock = FakeClock()
    controller = HalfDuplexController(tail_seconds=0.35, clock=clock)
    player = RecordingPlayer()
    tts = VoicePipelineTts(FakeBackend(), half_duplex=controller, player=player)
    player.hooks = [lambda: tts.request_stop()]

    tts.speak_chunks(["one.", "two."])

    assert controller.is_speaking is False
    assert tts.wait_until_capturable(timeout=0.0) is False  # still in the tail
    clock.advance(0.4)
    assert tts.wait_until_capturable() is True
