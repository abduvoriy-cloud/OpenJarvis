"""Tests for ``jarvis wake``.

The critical guarantee: no subcommand opens the microphone. Every test asserts
the guard is untouched and that ``sounddevice`` was not imported.
"""

from __future__ import annotations

import json
import sys

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli


def _make_live_runtime():
    """Start a status/control runtime for a live-looking session."""
    import os

    from openjarvis.speech._wake_runtime import WakeSessionRuntime

    runtime = WakeSessionRuntime(
        start_heartbeat=False,
        session_id="live-session",
        pid=os.getpid(),
    )
    runtime.start()
    runtime.apply_event("ready", "listening")
    return runtime


def _live_guard():
    """The *current* process-wide guard.

    Resolved through the live module because another suite reloads
    ``_audio_device``, rebinding its classes and singleton.
    """
    from openjarvis.speech import _audio_device

    return _audio_device.microphone_guard


@pytest.fixture(autouse=True)
def _clean_guard():
    """Reset ownership around each test only.

    Deliberately not inside ``_run``: resetting there would wipe ownership a
    test acquired on purpose, hiding whether the CLI itself touches the guard.
    """
    guard = _live_guard()
    guard.reset()
    yield guard
    guard.reset()


def _run(*args):
    return CliRunner().invoke(cli, list(args))


def test_wake_group_is_registered() -> None:
    result = _run("wake", "--help")

    assert result.exit_code == 0
    assert "status" in result.output
    assert "listen" in result.output


def test_status_runs_and_reports_default_off() -> None:
    result = _run("wake", "status")

    assert result.exit_code == 0, result.output
    assert "disabled" in result.output.lower()


def test_status_reports_recognition_state() -> None:
    """Status must state whether recognition can run, without opening a device."""
    result = _run("wake", "status")

    assert result.exit_code == 0
    assert "Recognition:" in result.output
    assert ("available" in result.output) or ("unavailable" in result.output)


def test_status_json_is_parseable() -> None:
    result = _run("wake", "status", "--json")

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["enabled"] is False
    assert payload["armed"] is False
    assert isinstance(payload["recognition_available"], bool)
    assert isinstance(payload["detector"]["package_present"], bool)


def test_status_never_holds_the_microphone() -> None:
    _run("wake", "status")

    assert _live_guard().is_held is False


def test_status_does_not_import_sounddevice() -> None:
    """Status must stay cheap and device-free."""
    before = "sounddevice" in sys.modules
    _run("wake", "status", "--json")
    after = "sounddevice" in sys.modules

    assert before == after, "status imported sounddevice"


def test_status_shows_the_device_as_not_probed() -> None:
    """Status must not claim "unavailable" just because it did not look.

    It used to call ``build_health_report``, which imports ``sounddevice`` and
    enumerates PortAudio devices - contradicting its own "never opens a device"
    contract and failing the import test above.
    """
    result = _run("wake", "status", "--json")

    payload = json.loads(result.output)
    assert payload["audio_device_resolved"] is None
    assert "not probed" in _run("wake", "status").output


def test_probe_reports_package_and_assets() -> None:
    result = _run("wake", "probe")

    assert result.exit_code == 0
    assert "openwakeword package:" in result.output
    assert ("recognition: available" in result.output) or (
        "recognition: unavailable" in result.output
    )


def test_enable_does_not_start_listening() -> None:
    result = _run("wake", "enable")

    assert result.exit_code == 0
    assert "Nothing is listening" in result.output
    assert "wake listen" in result.output
    assert _live_guard().is_held is False


def test_disable_leaves_guard_alone(_clean_guard) -> None:
    guard = _clean_guard
    guard.try_acquire("push-to-talk")

    result = _run("wake", "disable")

    assert result.exit_code == 0
    # Disable must not steal ownership from another component.
    assert guard.owner == "push-to-talk"


def test_disable_warns_when_microphone_is_busy(_clean_guard) -> None:
    guard = _clean_guard
    guard.try_acquire("push-to-talk")

    result = _run("wake", "disable")

    assert "held by" in result.output


def test_listen_requires_explicit_invocation() -> None:
    """`listen` exists but is never armed implicitly by other commands."""
    result = _run("wake", "listen", "--help")

    assert result.exit_code == 0
    assert "--seconds" in result.output


def test_listen_refuses_when_microphone_is_busy(_clean_guard) -> None:
    guard = _clean_guard
    guard.try_acquire("push-to-talk")

    result = _run("wake", "listen", "--seconds", "1")

    assert result.exit_code == 1
    assert "in use by" in result.output
    # It must not have stolen ownership from the live owner.
    assert guard.owner == "push-to-talk"


@pytest.mark.parametrize(
    ("args", "param"),
    [
        (("--seconds", "0"), "--seconds"),
        (("--seconds", "-2"), "--seconds"),
        (("--threshold", "0"), "--threshold"),
        (("--threshold", "1.5"), "--threshold"),
    ],
)
def test_listen_rejects_bad_options(args, param) -> None:
    result = _run("wake", "listen", *args)

    assert result.exit_code != 0
    assert param in result.output


def _fake_sd(monkeypatch, stream_factory):
    """Install a fake ``sounddevice`` module with a fake RawInputStream."""
    import sys
    import types

    fake_sd = types.ModuleType("sounddevice")
    fake_sd.RawInputStream = stream_factory
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)


def _patch_detector(monkeypatch, factory):
    from openjarvis.speech import _openwakeword

    monkeypatch.setattr(_openwakeword, "OpenWakeWordDetector", factory)
    monkeypatch.setattr(
        _openwakeword,
        "probe_openwakeword",
        lambda **kw: _openwakeword.DetectorAvailability(
            available=True, package_present=True, model_paths=("x",)
        ),
    )
    return _openwakeword


def _result(*, detected: bool, score: float):
    from openjarvis.speech._wake_word import DetectionResult

    return DetectionResult(
        detected=detected, score=score, threshold=0.5, frame_index=1,
        duration_seconds=0.08,
    )


def _fixed_detector(*, detected: bool, score: float):
    """Build a detector class that always returns the same decision."""

    class FixedDetector:
        def __init__(self, **kwargs):
            self.closed = False

        def load(self):
            return None

        def process(self, frame):
            return _result(detected=detected, score=score)

        def close(self):
            self.closed = True

    return FixedDetector


def test_listen_reports_unavailable_model_without_opening_device(
    monkeypatch,
) -> None:
    """No assets -> honest failure, and the microphone is never claimed."""
    from openjarvis.speech import _openwakeword

    opened = {"n": 0}

    class BoomStream:
        def __init__(self, **kwargs):
            opened["n"] += 1

    _fake_sd(monkeypatch, BoomStream)
    monkeypatch.setattr(
        _openwakeword,
        "probe_openwakeword",
        lambda **kw: _openwakeword.DetectorAvailability(
            available=False,
            package_present=True,
            model_paths=(),
            reason="no models installed",
        ),
    )

    result = _run("wake", "listen", "--seconds", "1")

    assert result.exit_code == 1
    assert "cannot listen" in result.output
    assert opened["n"] == 0
    assert _live_guard().is_held is False


def test_listen_scores_frames_and_reports_detection(monkeypatch) -> None:
    """Fake device + fake detector wiring: detection is reported, not executed."""
    import numpy as np

    captured = {"opened": 0, "reads": 0}

    class FakeStream:
        def __init__(self, **kwargs):
            captured["kwargs"] = kwargs

        def __enter__(self):
            captured["opened"] += 1
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            captured["reads"] += 1
            return np.zeros(n, dtype=np.int16).tobytes(), False

    _fake_sd(monkeypatch, FakeStream)
    _patch_detector(monkeypatch, _fixed_detector(detected=True, score=0.93))

    result = _run("wake", "listen", "--seconds", "5")

    assert result.exit_code == 0, result.output
    assert "WAKE 'Hey Jarvis'" in result.output
    assert "0.9300" in result.output
    # Device format is the pipeline's 16 kHz mono int16 contract.
    assert captured["kwargs"]["samplerate"] == 16000
    assert captured["kwargs"]["channels"] == 1
    assert captured["kwargs"]["dtype"] == "int16"
    # Closing releases the guard.
    assert _live_guard().is_held is False


def test_listen_times_out_honestly(monkeypatch) -> None:
    """No detection within the window -> non-zero exit and a plain report."""
    import numpy as np

    class FakeStream:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            return np.zeros(n, dtype=np.int16).tobytes(), False

    _fake_sd(monkeypatch, FakeStream)
    _patch_detector(monkeypatch, _fixed_detector(detected=False, score=0.01))

    clock = {"t": 0.0}

    def fake_monotonic():
        clock["t"] += 0.5
        return clock["t"]

    monkeypatch.setattr("openjarvis.cli.wake_cmd.time.monotonic", fake_monotonic)

    result = _run("wake", "listen", "--seconds", "2")

    assert result.exit_code == 1
    assert "no wake word" in result.output
    # A missed wake must show how close the detector got, so a near miss can
    # be told apart from a detector that never scored above the floor.
    assert "highest score 0.0100" in result.output
    assert "threshold 0.55" in result.output
    assert _live_guard().is_held is False


def test_listen_drops_short_reads_instead_of_padding(monkeypatch) -> None:
    """A truncated block must be skipped, never scored as a fabricated frame."""
    import numpy as np

    class FakeStream:
        def __init__(self, **kwargs):
            self.first = True

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            if self.first:
                self.first = False
                return b"\x00" * 100, False
            return np.zeros(n, dtype=np.int16).tobytes(), False

    _fake_sd(monkeypatch, FakeStream)

    scored = []

    class FakeDetector:
        def __init__(self, **kwargs):
            pass

        def load(self):
            return None

        def process(self, frame):
            scored.append(len(frame))
            return _result(detected=True, score=0.9)

        def close(self):
            return None

    _patch_detector(monkeypatch, FakeDetector)

    result = _run("wake", "listen", "--seconds", "30")

    assert result.exit_code == 0, result.output
    assert scored and all(n == 2560 for n in scored)
    assert _live_guard().is_held is False


def test_listen_reports_input_gaps_instead_of_hiding_dropped_audio(
    monkeypatch,
) -> None:
    """A host that drops input must be named, not silently scored as silence."""
    import numpy as np

    class GappyStream:
        def __init__(self, **kwargs):
            self.reads = 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            self.reads += 1
            return np.zeros(n, dtype=np.int16).tobytes(), True

    _fake_sd(monkeypatch, GappyStream)
    _patch_detector(monkeypatch, _fixed_detector(detected=False, score=0.01))

    clock = {"t": 0.0}

    def fake_monotonic():
        clock["t"] += 0.5
        return clock["t"]

    monkeypatch.setattr("openjarvis.cli.wake_cmd.time.monotonic", fake_monotonic)

    result = _run("wake", "listen", "--seconds", "2")

    assert result.exit_code == 1
    assert "no wake word" in result.output
    assert "input gaps: 2" in result.output
    assert "2 device overflow" in result.output
    assert _live_guard().is_held is False


def test_listen_reports_a_short_read_as_scored_audio_loss(monkeypatch) -> None:
    """Skipping a truncated block is correct; not saying so was the defect."""
    import numpy as np

    class ShortFirst:
        def __init__(self, **kwargs):
            self.first = True

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            if self.first:
                self.first = False
                return b"\x00" * 100, False
            return np.zeros(n, dtype=np.int16).tobytes(), False

    _fake_sd(monkeypatch, ShortFirst)
    _patch_detector(monkeypatch, _fixed_detector(detected=True, score=0.91))

    result = _run("wake", "listen", "--seconds", "5")

    assert result.exit_code == 0, result.output
    assert "input gaps: 1" in result.output
    assert "1 short read" in result.output


def test_listen_separates_scored_audio_from_wall_clock(monkeypatch) -> None:
    """Frame count is audio consumed, not time spent listening.

    Reporting ``frames * 0.08`` as seconds is how a host that drops half the
    input makes a phrase spoken at 4 s look like one spoken at 8 s.
    """
    import numpy as np

    class FakeStream:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            return np.zeros(n, dtype=np.int16).tobytes(), False

    _fake_sd(monkeypatch, FakeStream)
    _patch_detector(monkeypatch, _fixed_detector(detected=True, score=0.93))

    clock = {"t": 0.0}

    def fake_monotonic():
        clock["t"] += 0.5
        return clock["t"]

    monkeypatch.setattr("openjarvis.cli.wake_cmd.time.monotonic", fake_monotonic)

    result = _run("wake", "listen", "--seconds", "5")

    assert result.exit_code == 0, result.output
    assert "0.08s of audio scored" in result.output
    assert "1.00s elapsed" in result.output
    assert "input gaps" not in result.output


def test_assist_exits_normally_on_a_stop_command(monkeypatch) -> None:
    """A spoken stop command must end ``wake run`` without Ctrl+C.

    The reported bug: the CLI printed "1 stop command" and then sat listening
    until the user pressed Ctrl+C. This drives the real command with a fake
    loop whose stop-phrase turn sets the very flag the fix added, and asserts
    the command returns on its own.
    """
    from openjarvis.cli import wake_cmd  # noqa: F401  (imported for patching side effects)
    from openjarvis.speech._assistant_loop import (
        AssistantLoop,
        wrap_with_stop_words_tracking,
    )
    from openjarvis.speech._voice_session import VoiceSessionConfig, VoiceSessionManager
    from openjarvis.speech._wake_listener import WakeListener
    from openjarvis.speech._wake_supervisor import SupervisorConfig, WakeSupervisor
    from openjarvis.speech._wake_word import DetectionResult

    class Detector:
        frame_bytes = 2560
        #: Fires exactly twice for the whole session, and ``reset`` deliberately
        #: does not re-arm it. Two fires matter: with the bug the loop answers
        #: the stop phrase, listens again, and racks up a second wake, so the
        #: "1 wake(s)" assertion below fails. Bounding it at two also means a
        #: regression fails fast instead of looping forever.
        def __init__(self, **kwargs):
            self.fires = 0
        def load(self): pass
        def process(self, frame):
            self.fires += 1
            return DetectionResult(
                detected=self.fires <= 2, score=0.9, threshold=0.5
            )
        def reset(self): pass
        def close(self): pass

    class Stream:
        def __init__(self, **kwargs):
            self.left = 10

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

        def read(self, n):
            self.left -= 1
            if self.left < 0:
                raise StopIteration("done")
            return b"\x00" * 2560, False

    class Capture:
        def capture(self, *, max_seconds):
            return b"RIFFx"

    class Stt:
        def transcribe(self, a, *, format="wav"):
            return type("R", (), {"text": "stop"})()

    class Tts:
        def speak(self, t):
            pass

        def wait_until_capturable(self, timeout=None):
            return True

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )

    # Patch the builder the command imports, not the module attribute: the
    # command imports it inside the function body.
    import openjarvis.speech._assistant_loop as loop_mod

    def build(**kwargs):
        det = Detector()
        session = VoiceSessionManager(
            detector=det, audio_input=Capture(), stt=Stt(), tts=Tts(),
            respond=lambda t: "answer",
            config=VoiceSessionConfig(cooldown_seconds=0.0))
        report = []
        session.replace_responder(
            wrap_with_stop_words_tracking(
                lambda t: "answer", on_stop=lambda: report.append(True)))
        listener = WakeListener(det, stream_factory=lambda n: Stream())
        return AssistantLoop(
            manager=session, listener=listener,
            supervisor=WakeSupervisor(
                manager=session, config=SupervisorConfig(max_attempts_per_turn=1)),
            confirm="", stop_requested=kwargs["stop_requested"],
            on_event=kwargs["on_event"], stop_word_source=report)

    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    assert not isinstance(result.exception, KeyboardInterrupt)
    assert "stopping..." not in result.output, "exit still required Ctrl+C"
    assert "stop command recognised" in result.output
    assert "Voice mode off." in result.output
    assert "1 stop command(s)" in result.output
    # The decisive assertion: exactly one wake means the loop stopped after the
    # stop phrase instead of listening again for a second one.
    assert "Session: 1 wake(s)" in result.output, result.output
    assert _live_guard().is_held is False



def test_assist_refuses_when_another_live_session_is_running(monkeypatch) -> None:
    """Mission 3: a second wake assist used to start and clobber the first."""
    from openjarvis.speech import _wake_runtime as runtime_mod
    from openjarvis.speech._wake_runtime import WakeSessionRuntime

    monkeypatch.setattr(
        runtime_mod, "_pid_alive", lambda pid: pid == 4242
    )
    owner = WakeSessionRuntime(
        start_heartbeat=False, session_id="owner-session", pid=4242
    )
    owner.start()
    owner.apply_event("ready", "listening")
    built = {"called": False}

    import openjarvis.speech._assistant_loop as loop_mod

    def should_not_build(**kwargs):
        built["called"] = True
        raise AssertionError("assist must not build a loop while another runs")

    monkeypatch.setattr(loop_mod, "build_assistant_loop", should_not_build)
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    try:
        result = CliRunner().invoke(cli, ["wake", "assist"])
        assert result.exit_code == 1, result.output
        assert "already running" in result.output
        assert "4242" in result.output
        assert built["called"] is False
        # The owner's status was not stolen or stopped.
        stored = runtime_mod.read_session_state()
        assert stored["session_id"] == "owner-session"
    finally:
        owner.finish(reason="test")


def test_assist_writes_privacy_safe_diagnostics(monkeypatch) -> None:
    from types import SimpleNamespace

    import openjarvis.speech._assistant_loop as loop_mod

    class FakeLoop:
        stats = SimpleNamespace(
            wakes=0,
            turns_completed=0,
            conversation_turns=0,
            stop_commands=0,
            exit_commands=0,
            failures=0,
            empty_captures=0,
            empty_transcriptions=0,
            input_gaps=0,
            last_timing={},
            last_answer_timing={},
        )

        def arm(self):
            pass

        def run(self):
            return self.stats

        def disarm(self, reason=""):
            pass

    captured = {}

    def fake_build(**kwargs):
        captured.update(kwargs)
        return FakeLoop()

    monkeypatch.setattr(loop_mod, "build_assistant_loop", fake_build)
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    import contextlib

    @contextlib.contextmanager
    def fake_keep(enabled):
        yield "not requested"

    import openjarvis.speech._wake_keep_awake as keep_mod

    monkeypatch.setattr(keep_mod, "keep_system_awake", fake_keep)

    result = CliRunner().invoke(cli, ["wake", "assist", "--no-keep-awake"])
    assert result.exit_code == 0, result.output
    assert "telemetry" in captured
    from openjarvis.speech._voice_telemetry import diagnostics_path

    path = diagnostics_path()
    assert path.exists()
    raw = path.read_text(encoding="utf-8")
    records = [json.loads(line) for line in raw.splitlines() if line.strip()]
    assert any(r["event"] == "session_stop" for r in records)
    assert all("ts" in r for r in records)
    assert "transcript" not in raw.replace("transcript_category", "")


def test_assist_announces_each_resume_and_names_the_device(monkeypatch) -> None:
    """The user must be able to tell "mic closed" from "phrase missed"."""
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    monkeypatch.setattr(
        "openjarvis.cli.wake_cmd._input_device_label",
        lambda device: "device 1 (Intel Smart Sound)",
    )

    from openjarvis.speech._assistant_loop import LoopStats

    stats = LoopStats(wakes=2, turns_completed=2)
    seen = {}

    class FakeLoop:
        def __init__(self, summary):
            self.stats = summary

        def arm(self):
            pass

        def run(self):
            for kind, message in (
                ("ready", "listening"),
                ("wake", "score 0.900"),
                ("listening", "listening again"),
                ("wake", "score 0.880"),
                ("stopped", "listener closed"),
            ):
                seen["on_event"](kind, message)
            return self.stats

        def disarm(self, reason=""):
            pass

    def build(**kwargs):
        seen["on_event"] = kwargs["on_event"]
        return FakeLoop(stats)

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    assert (
        "Listening for 'Hey Jarvis' or 'Jarvis' on device 1 (Intel Smart Sound)"
        in result.output
    )
    assert result.output.count("listening again...") == 1


def _assist_with_events(monkeypatch, events, stats):
    """Drive ``wake assist`` with a fake loop that replays *events*."""
    seen = {}

    class FakeLoop:
        def __init__(self):
            self.stats = stats

        def arm(self):
            pass

        def run(self):
            for kind, message in events:
                seen["on_event"](kind, message)
            return self.stats

        def disarm(self, reason=""):
            pass

    def build(**kwargs):
        seen["on_event"] = kwargs["on_event"]
        return FakeLoop()

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)
    return CliRunner().invoke(cli, ["wake", "assist"])


def test_assist_opens_hud_when_wake_word_is_heard(monkeypatch) -> None:
    """Saying "Jarvis" must bring the HUD up without breaking voice mode."""
    from openjarvis.speech._assistant_loop import LoopStats

    opened = []
    monkeypatch.setattr(
        "openjarvis.cli.hud_cmd.open_hud_on_wake",
        lambda: opened.append(True),
    )

    result = _assist_with_events(
        monkeypatch, [("wake", "hey jarvis")], LoopStats()
    )

    assert result.exit_code == 0, result.output
    assert opened == [True]


def test_assist_keeps_running_if_hud_launch_fails(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    def broken():
        raise RuntimeError("no browser")

    monkeypatch.setattr("openjarvis.cli.hud_cmd.open_hud_on_wake", broken)

    result = _assist_with_events(monkeypatch, [("wake", "jarvis")], LoopStats())

    assert result.exit_code == 0, result.output
    assert "wake detected" in result.output


def test_assist_uses_soft_stop_so_voice_mode_stays_on(monkeypatch) -> None:
    """``wake assist`` must tell the loop a spoken "stop" is not a process exit."""
    from openjarvis.speech._assistant_loop import LoopStats

    seen = {}

    class FakeLoop:
        def __init__(self, summary):
            self.stats = summary

        def arm(self):
            pass

        def run(self):
            return self.stats

        def disarm(self, reason=""):
            pass

    def build(**kwargs):
        seen.update(kwargs)
        return FakeLoop(LoopStats())

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    assert seen.get("stop_ends_session") is False


def test_assist_defaults_hf_hub_offline_for_cached_models(monkeypatch) -> None:
    """Direct ``wake assist`` must not stall on Hugging Face metadata requests."""
    import os

    from openjarvis.speech._assistant_loop import LoopStats

    seen: list[str | None] = []

    class FakeLoop:
        stats = LoopStats()

        def arm(self):
            pass

        def run(self):
            return self.stats

        def disarm(self, reason=""):
            pass

    def build(**kwargs):
        seen.append(os.environ.get("HF_HUB_OFFLINE"))
        return FakeLoop()

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)

    first = CliRunner().invoke(cli, ["wake", "assist"])
    assert first.exit_code == 0, first.output
    assert seen == ["1"]

    # An explicit user override (e.g. a first-time model download) is preserved.
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    second = CliRunner().invoke(cli, ["wake", "assist"])
    assert second.exit_code == 0, second.output
    assert seen == ["1", "0"]


def test_assist_echoes_soft_stop_without_claiming_voice_mode_exited(
    monkeypatch,
) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    result = _assist_with_events(
        monkeypatch,
        [
            ("ready", "listening"),
            ("wake", "score 0.900"),
            (
                "conversation",
                "up to 6 turns; say 'stop', 'goodbye' or 'that's all' to end",
            ),
            ("stop", "stop word recognised; returning to wake standby"),
            ("listening", "listening again"),
            ("stopped", "listener closed"),
        ],
        LoopStats(wakes=1, turns_completed=1, stop_commands=1),
    )

    assert result.exit_code == 0, result.output
    assert "returning to wake standby" in result.output
    assert "voice mode stays on" in result.output
    assert "leaving voice mode" not in result.output
    assert "say 'stop', 'goodbye' or 'that's all' to end" in result.output
    assert "listening again..." in result.output


def test_assist_makes_microphone_and_conversation_state_visible(monkeypatch) -> None:
    """Every mic transition must be visible: silent state is unreadable state."""
    from openjarvis.speech._assistant_loop import LoopStats

    stats = LoopStats(
        wakes=1,
        turns_completed=2,
        conversation_turns=1,
        exit_commands=1,
    )
    result = _assist_with_events(
        monkeypatch,
        [
            ("ready", "listening"),
            ("wake", "score 0.900"),
            ("mic_closed", "wake"),
            ("conversation", "up to 6 turns; say 'goodbye' or 'that's all' to end"),
            ("listening", "conversation"),
            ("exit", "conversation ended"),
            ("standby", "exit"),
            ("stopped", "listener closed"),
        ],
        stats,
    )

    assert result.exit_code == 0, result.output
    assert "microphone closed; answering" in result.output
    assert "conversation open: up to 6 turns" in result.output
    assert "listening for your next message..." in result.output
    assert "conversation ended; returning to wake standby" in result.output
    # The exit line already says it; the generic standby line must not repeat it.
    assert "back to wake standby" not in result.output


def test_assist_summary_distinguishes_exits_from_stops(monkeypatch) -> None:
    """An exit returns to standby; a stop leaves voice mode. Count both."""
    from openjarvis.speech._assistant_loop import LoopStats

    stats = LoopStats(
        wakes=2,
        turns_completed=3,
        conversation_turns=1,
        exit_commands=1,
        stop_commands=1,
    )
    result = _assist_with_events(
        monkeypatch,
        [
            ("ready", "listening"),
            ("wake", "score 0.900"),
            ("stop", "stop word recognised"),
            ("stopped", "listener closed"),
        ],
        stats,
    )

    assert result.exit_code == 0, result.output
    assert "1 stop command(s)" in result.output
    assert "1 conversation exit(s)" in result.output
    assert "1 follow-up(s)" in result.output
    assert "Session: 2 wake(s), 3 answer(s)" in result.output


def test_assist_names_why_the_conversation_closed(monkeypatch) -> None:
    """ "Why did it stop listening" must be answerable from the console."""
    from openjarvis.speech._assistant_loop import LoopStats

    result = _assist_with_events(
        monkeypatch,
        [
            ("ready", "listening"),
            ("wake", "score 0.900"),
            ("conversation", "up to 6 turns"),
            ("standby", "silence"),
            ("stopped", "listener closed"),
        ],
        LoopStats(wakes=1, turns_completed=1),
    )

    assert result.exit_code == 0, result.output
    assert "back to wake standby (silence)" in result.output
    assert "voice mode is still on" in result.output


def test_assist_turn_limit_message_says_voice_mode_stays_on(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    result = _assist_with_events(
        monkeypatch,
        [
            ("ready", "listening"),
            ("wake", "score 0.900"),
            ("conversation", "up to 20 turns"),
            ("standby", "turn limit"),
            ("stopped", "listener closed"),
        ],
        LoopStats(wakes=1, turns_completed=1),
    )

    assert result.exit_code == 0, result.output
    assert "back to wake standby (turn limit)" in result.output
    assert "voice mode is still on" in result.output


def test_assist_max_follow_ups_is_validated_and_forwarded(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats
    from openjarvis.speech._conversation import ConversationWindow

    seen: dict = {}

    class FakeLoop:
        stats = LoopStats()

        def arm(self):
            pass

        def run(self):
            return self.stats

        def disarm(self, reason=""):
            pass

    def build(**kwargs):
        seen.update(kwargs)
        return FakeLoop()

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)

    invalid = _run("wake", "assist", "--max-follow-ups", "0")
    assert invalid.exit_code != 0
    assert "at least 1" in invalid.output

    result = _run("wake", "assist", "--max-follow-ups", "35")
    assert result.exit_code == 0, result.output
    window = seen.get("conversation")
    assert isinstance(window, ConversationWindow)
    assert window.limits.max_turns == 35


def test_assist_reports_dropped_input_even_when_nothing_woke(monkeypatch) -> None:
    """A zero-wake session is exactly when a dropped phrase must be named."""
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )

    from openjarvis.speech._assistant_loop import LoopStats

    stats = LoopStats(input_gaps=4)

    class FakeLoop:
        def __init__(self):
            self.stats = stats

        def arm(self):
            pass

        def run(self):
            return self.stats

        def disarm(self, reason=""):
            pass

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", lambda **kw: FakeLoop())

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    assert "Input gaps: 4 read(s)" in result.output
    assert "Session:" not in result.output


def test_input_device_label_names_the_default_without_opening_a_stream(
    monkeypatch,
) -> None:
    """Naming the resolved device is read-only: no stream, no ownership."""
    import types

    from openjarvis.cli import wake_cmd

    module = types.ModuleType("sounddevice")
    module.query_devices = lambda *a, **kw: {"name": "Intel Smart Sound"}
    module.default = types.SimpleNamespace(device=(4, 5))
    monkeypatch.setitem(sys.modules, "sounddevice", module)

    assert wake_cmd._input_device_label(None) == "device 4 (Intel Smart Sound)"
    assert wake_cmd._input_device_label(2) == "device 2 (Intel Smart Sound)"
    assert _live_guard().is_held is False


def test_session_summary_reports_where_the_last_turn_spent_its_time(monkeypatch):
    """Voice latency is only actionable if the stage is named.

    A turn can be slow in STT, in the wait before the first audio, or in TTS,
    and the fix differs. The summary prints the measured breakdown so a slow
    session can be attributed without a profiler.
    """
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )

    from openjarvis.speech._assistant_loop import LoopStats

    stats = LoopStats(
        wakes=1,
        turns_completed=1,
        last_timing={
            "capture_ms": 2100.0,
            "stt_ms": 480.0,
            "first_audio_ms": 900.0,
            "tts_ms": 1500.0,
            "total_ms": 5100.0,
            "error_stage": "",
        },
    )

    class FakeLoop:
        def __init__(self, summary):
            self.stats = summary

        def arm(self):
            pass

        def run(self):
            return self.stats

        def disarm(self, reason=""):
            pass

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(
        loop_mod, "build_assistant_loop", lambda **kwargs: FakeLoop(stats)
    )

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    assert "Session: 1 wake(s)" in result.output
    assert "stt 480 ms" in result.output
    assert "first audio 900 ms" in result.output
    assert "tts 1500 ms" in result.output


def test_assist_renders_stage_lines_and_diagnostics(monkeypatch) -> None:
    """Every pipeline stage is visible without printing raw audio."""
    from openjarvis.speech._assistant_loop import LoopStats

    result = _assist_with_events(
        monkeypatch,
        [
            ("diagnostics", "mic=device 1, stt=faster-whisper/base, language=en"),
            ("ready", "listening"),
            ("audio", "audio captured"),
            ("speech", "speech detected"),
            ("stt", "transcription completed"),
            ("heard", "turn on the lights"),
            ("llm", "text passed to LLM"),
            ("response", "response generated"),
            ("reply", "Done."),
            ("tts", "TTS started"),
            ("playback", "completed"),
            ("capture_failed", "OSError: device removed"),
            ("stt_failed", "RuntimeError: model failed"),
            ("empty", "transcription returned nothing"),
            ("stopped", "listener closed"),
        ],
        LoopStats(wakes=1, turns_completed=1),
    )

    assert result.exit_code == 0, result.output
    out = result.output
    assert "diagnostics: mic=device 1, stt=faster-whisper/base, language=en" in out
    assert "audio captured" in out
    assert "speech detected" in out
    assert "transcription completed" in out
    assert "JARVIS heard: turn on the lights" in out
    assert "text passed to LLM" in out
    assert "response generated" in out
    assert "JARVIS: Done." in out
    assert "TTS started" in out
    assert "Voice output: completed" in out
    assert "capture failed: OSError: device removed" in out
    assert "transcription failed: RuntimeError: model failed" in out
    assert "transcription returned nothing; listening again" in out


def test_assist_hides_transcripts_when_configured(monkeypatch) -> None:
    from openjarvis.core.config import JarvisConfig
    from openjarvis.speech._assistant_loop import LoopStats

    config = JarvisConfig()
    config.speech.show_transcripts = False
    monkeypatch.setattr(
        "openjarvis.core.config.load_config", lambda *a, **k: config
    )

    result = _assist_with_events(
        monkeypatch,
        [
            ("ready", "listening"),
            ("heard", "my private question"),
            ("response", "response generated"),
            ("reply", "my private answer"),
            ("stopped", "listener closed"),
        ],
        LoopStats(wakes=1, turns_completed=1),
    )

    assert result.exit_code == 0, result.output
    assert "my private question" not in result.output
    assert "my private answer" not in result.output
    assert "response generated" in result.output


def test_assist_summary_includes_empty_and_failure_counts(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    result = _assist_with_events(
        monkeypatch,
        [("ready", "listening"), ("stopped", "listener closed")],
        LoopStats(
            wakes=4,
            turns_completed=1,
            empty_captures=2,
            empty_transcriptions=1,
            capture_failures=1,
            stt_failures=2,
            tts_failures=1,
        ),
    )

    assert result.exit_code == 0, result.output
    assert "2 empty capture(s)" in result.output
    assert "1 empty transcription(s)" in result.output
    assert "1 capture failure(s)" in result.output
    assert "2 STT failure(s)" in result.output
    assert "1 TTS failure(s)" in result.output


def test_assist_reports_unexpected_loop_error_without_traceback(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )

    class FakeLoop:
        def __init__(self):
            self.stats = LoopStats(wakes=1)

        def arm(self):
            pass

        def run(self):
            raise RuntimeError("speaker gone \x1b]8;;evil\x07")

        def disarm(self, reason=""):
            pass

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", lambda **kw: FakeLoop())

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    assert "\x1b]8;" not in result.output
    assert "voice session stopped after an unexpected error" in result.output
    assert "speaker gone" in result.output
    assert "Session: 1 wake(s)" in result.output


def test_assist_last_turn_annotates_empty_reason_and_playback(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    stats = LoopStats(
        wakes=1,
        turns_completed=0,
        last_timing={
            "capture_ms": 120.0,
            "stt_ms": 0.0,
            "first_audio_ms": 0.0,
            "tts_ms": 0.0,
            "total_ms": 200.0,
            "error_stage": "",
            "empty_reason": "capture",
            "playback_status": "skipped",
        },
    )

    class FakeLoop:
        def __init__(self, summary):
            self.stats = summary

        def arm(self):
            pass

        def run(self):
            return self.stats

        def disarm(self, reason=""):
            pass

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    monkeypatch.setattr(
        loop_mod, "build_assistant_loop", lambda **kw: FakeLoop(stats)
    )

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    assert "(empty: capture)" in result.output
    # "skipped" means nothing was spoken, so it must not be reported as a
    # completed or failed playback.
    assert "(playback: skipped)" not in result.output
    assert "(nothing spoken)" in result.output


def test_assist_summary_keeps_last_answer_visible_after_skipped_turn(monkeypatch):
    """A final stop/empty turn with honest 0 ms must not hide the last answer."""
    from openjarvis.speech._assistant_loop import LoopStats

    stats = LoopStats(
        wakes=3,
        turns_completed=1,
        stop_commands=1,
        last_timing={
            "capture_ms": 5172.0,
            "stt_ms": 609.0,
            "first_audio_ms": 0.0,
            "tts_ms": 0.0,
            "total_ms": 6172.0,
            "playback_status": "skipped",
        },
        last_answer_timing={
            "capture_ms": 2100.0,
            "stt_ms": 480.0,
            "first_audio_ms": 900.0,
            "tts_ms": 1500.0,
            "total_ms": 5100.0,
            "playback_status": "completed",
        },
    )

    class FakeLoop:
        def __init__(self, summary):
            self.stats = summary

        def arm(self):
            pass

        def run(self):
            return self.stats

        def disarm(self, reason=""):
            pass

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    monkeypatch.setattr(
        loop_mod, "build_assistant_loop", lambda **kw: FakeLoop(stats)
    )

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    out = result.output
    last_turn_line = next(
        line for line in out.splitlines() if line.startswith("Last turn:")
    )
    last_answer_line = next(
        line for line in out.splitlines() if line.startswith("Last answer:")
    )
    assert "first audio 0 ms" in last_turn_line
    assert "(nothing spoken)" in last_turn_line
    assert "first audio 900 ms" in last_answer_line
    assert "tts 1500 ms" in last_answer_line
    assert "(playback: completed)" in last_answer_line
    assert out.index("Last turn:") < out.index("Last answer:")


def test_assist_summary_omits_last_answer_when_it_matches_last_turn(monkeypatch):
    from openjarvis.speech._assistant_loop import LoopStats

    timing = {
        "capture_ms": 2100.0,
        "stt_ms": 480.0,
        "first_audio_ms": 900.0,
        "tts_ms": 1500.0,
        "total_ms": 5100.0,
        "playback_status": "completed",
    }
    stats = LoopStats(
        wakes=1,
        turns_completed=1,
        last_timing=dict(timing),
        last_answer_timing=dict(timing),
    )

    class FakeLoop:
        def __init__(self, summary):
            self.stats = summary

        def arm(self):
            pass

        def run(self):
            return self.stats

        def disarm(self, reason=""):
            pass

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    monkeypatch.setattr(
        loop_mod, "build_assistant_loop", lambda **kw: FakeLoop(stats)
    )

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    assert "Last turn: capture 2100 ms" in result.output
    assert "Last answer:" not in result.output


def test_status_reports_live_session_without_leaking_speech() -> None:
    runtime = _make_live_runtime()
    try:
        listening = _run("wake", "status", "--json")
        assert listening.exit_code == 0, listening.output
        listening_payload = json.loads(listening.output)
        assert listening_payload["microphone_owned"] is True
        assert listening_payload["microphone_owner"] == "wake-listener"
        assert "IN USE by wake-listener" in _run("wake", "status").output

        runtime.apply_event("heard", "my secret spoken words")
        runtime.apply_event("tts", "TTS started")
        result = _run("wake", "status", "--json")
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["enabled"] is True
        assert payload["armed"] is True
        assert payload["state"] == "speaking"
        assert payload["session"]["session_id"] == "live-session"
        assert "secret" not in result.output
        assert _live_guard().is_held is False
        text = _run("wake", "status").output
        assert "active (PID" in text
    finally:
        runtime.finish(reason="test")


def test_control_commands_require_a_live_session() -> None:
    runtime = _make_live_runtime()
    runtime.finish(reason="test")
    for command in ("pause", "resume", "stop"):
        result = _run("wake", command)
        assert result.exit_code == 1, result.output
        assert "no running wake session" in result.output


def test_pause_resume_stop_write_targeted_control_requests() -> None:
    import time

    runtime = _make_live_runtime()
    try:
        result = _run("wake", "pause")
        assert result.exit_code == 0, result.output
        assert "to pause" in result.output
        assert runtime.poll_control() == "pause"
        assert runtime.pause_requested() is True

        time.sleep(0.06)
        result = _run("wake", "resume")
        assert result.exit_code == 0, result.output
        assert runtime.poll_control() == "resume"
        assert runtime.pause_requested() is False

        time.sleep(0.06)
        result = _run("wake", "stop")
        assert result.exit_code == 0, result.output
        assert runtime.poll_control() == "stop"
        assert runtime.stop_is_requested is True
    finally:
        runtime.finish(reason="test")


def test_disable_stops_live_session_without_touching_guard(_clean_guard) -> None:
    guard = _clean_guard
    guard.try_acquire("push-to-talk")
    runtime = _make_live_runtime()
    try:
        result = _run("wake", "disable")
        assert result.exit_code == 0, result.output
        assert guard.owner == "push-to-talk"
        assert runtime.poll_control() == "stop"
        assert runtime.stop_is_requested is True
    finally:
        runtime.finish(reason="test")


def test_assist_prints_pause_and_resume_state(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    result = _assist_with_events(
        monkeypatch,
        [
            ("ready", "listening"),
            ("paused", "microphone closed"),
            ("resumed", "listening"),
            ("stopped", "listener closed"),
        ],
        LoopStats(wakes=1),
    )

    assert result.exit_code == 0, result.output
    assert "paused: microphone closed" in result.output
    assert "resumed; listening" in result.output


def test_install_startup_requires_hardware_confirmation(monkeypatch, tmp_path) -> None:
    import openjarvis.speech._wake_startup as startup_mod

    monkeypatch.setattr(startup_mod, "startup_dir", lambda: tmp_path)
    launcher = startup_mod.launcher_path()

    refused = _run("wake", "install-startup")
    assert refused.exit_code == 1, refused.output
    assert "confirm-hardware-accepted" in refused.output
    assert not launcher.exists()

    installed = _run("wake", "install-startup", "--confirm-hardware-accepted")
    assert installed.exit_code == 0, installed.output
    assert launcher.exists()
    content = launcher.read_text(encoding="utf-8")
    assert "wake assist" in content
    assert "--keep-awake" in content

    removed = _run("wake", "uninstall-startup")
    assert removed.exit_code == 0, removed.output
    assert not launcher.exists()


def test_assist_help_documents_keep_awake() -> None:
    result = _run("wake", "assist", "--help")
    assert result.exit_code == 0, result.output
    assert "--keep-awake" in result.output
    assert "--no-keep-awake" in result.output


# ---------------------------------------------------------------------------
# OJ-MISSION-08: always-ready CLI lifecycle
# ---------------------------------------------------------------------------


def test_status_exposes_runtime_state_and_startup_timings() -> None:
    runtime = _make_live_runtime()
    try:
        runtime.apply_event("wake", "score 0.900")
        runtime.update(
            startup_ms=2500.0,
            warmup_ms=900.0,
            tts_init_ms=700.0,
            model_init_ms=1500.0,
            greeting_spoken=True,
        )
        result = _run("wake", "status", "--json")
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["runtime_state"] == "LISTENING"
        assert payload["session"]["startup_ms"] == 2500.0
        assert payload["session"]["greeting_spoken"] is True

        text = _run("wake", "status").output
        assert "Runtime:     LISTENING" in text
        assert "Startup:     startup 2500 ms" in text
        assert "warm-up 900 ms" in text
        assert "Kokoro 700 ms" in text
        assert "model 1500 ms" in text
    finally:
        runtime.finish(reason="test")


def test_assist_reports_greeting_and_lifecycle_states_once(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    seen = {}

    class GreetingLoop:
        def __init__(self):
            self.stats = LoopStats(wakes=1, turns_completed=1)
            self.greeted: list[str] = []

        def wait_for_warmup(self, timeout=None):
            return True

        def warmup_snapshot(self):
            return {
                "done": True,
                "stages": {
                    "tts": {"status": "completed", "elapsed_ms": 120.0},
                    "stt": {"status": "completed", "elapsed_ms": 30.0},
                    "llm": {"status": "completed", "elapsed_ms": 450.0},
                },
            }

        def greet(self, text):
            self.greeted.append(text)
            seen["on_event"]("greeting", text)
            seen["on_event"]("tts", "startup greeting")
            seen["on_event"]("playback", "completed")
            return True

        def arm(self):
            pass

        def run(self):
            for kind, message in (
                ("ready", "listening"),
                ("wake", "score 0.950"),
                ("heard", "secret question"),
                ("playback", "completed"),
                ("standby", "closed"),
                ("stopped", "listener closed"),
            ):
                seen["on_event"](kind, message)
            return self.stats

        def disarm(self, reason=""):
            pass

    built = {}

    def build(**kwargs):
        seen["on_event"] = kwargs["on_event"]
        built["loop"] = GreetingLoop()
        return built["loop"]

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    out = result.output
    assert built["loop"].greeted, "startup greeting was not spoken"
    assert "JARVIS:" in out
    assert out.count("state: INITIALIZING") == 1
    assert out.count("state: READY") == 1
    assert out.count("state: STANDBY") >= 1
    assert out.count("state: LISTENING") >= 1
    assert "state: THINKING" in out
    assert "state: SPEAKING" in out
    assert "state: SHUTTING_DOWN" in out


def test_assist_publishes_loop_counters_while_still_running(
    monkeypatch, tmp_path
) -> None:
    """Live status must show turns/empties/failures before the session exits."""
    from openjarvis.speech import _wake_runtime as runtime_mod
    from openjarvis.speech._assistant_loop import LoopStats

    monkeypatch.setattr(runtime_mod, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )

    stats = LoopStats()
    seen: dict[str, object] = {}

    def snapshot() -> dict:
        return dict(runtime_mod.get_live_session(tmp_path) or {})

    class FakeLoop:
        def __init__(self):
            self.stats = stats

        def arm(self):
            pass

        def run(self):
            stats.wakes = 1
            seen["on_event"]("wake", "score 0.900")
            seen["after_wake"] = snapshot()

            stats.turns_completed = 1
            seen["on_event"]("playback", "completed")
            seen["after_turn"] = snapshot()

            stats.empty_captures = 1
            stats.empty_transcriptions = 1
            stats.failures = 1
            seen["on_event"]("empty", "no speech detected above threshold")
            seen["after_empty"] = snapshot()

            # A second event with the same absolute counters must not
            # double-count them.
            seen["on_event"]("empty", "no speech detected above threshold")
            seen["after_repeat"] = snapshot()

            stats.wakes = 2
            seen["on_event"]("wake", "score 0.910")
            seen["after_second_wake"] = snapshot()
            return self.stats

        def disarm(self, reason=""):
            pass

    def build(**kwargs):
        seen["on_event"] = kwargs["on_event"]
        return FakeLoop()

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    assert seen["after_wake"]["wakes"] == 1
    assert seen["after_wake"]["turns_completed"] == 0
    assert seen["after_turn"]["wakes"] == 1
    assert seen["after_turn"]["turns_completed"] == 1
    for key in ("empty_captures", "empty_transcriptions", "failures"):
        assert seen["after_empty"][key] == 1
        assert seen["after_repeat"][key] == 1, f"{key} was double-counted"
    assert seen["after_second_wake"]["wakes"] == 2
    assert runtime_mod.get_live_session(tmp_path) is None


def test_assist_keeps_model_ready_when_warmup_completes_before_mic_opens(
    monkeypatch, tmp_path
) -> None:
    from openjarvis.speech import _wake_runtime as runtime_mod
    from openjarvis.speech._assistant_loop import LoopStats

    monkeypatch.setattr(runtime_mod, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    seen: dict[str, object] = {}

    def snapshot() -> dict:
        return dict(runtime_mod.get_live_session(tmp_path) or {})

    class DeferredLoop:
        deferred_startup = True

        def __init__(self):
            self.stats = LoopStats()

        def wait_for_warmup(self, timeout=None):
            return True

        def warmup_snapshot(self):
            return {"done": True, "total_ms": 40.0, "stages": {}}

        def arm(self):
            pass

        def run(self):
            import time

            # Let the deferred warm-up thread publish its metrics.
            time.sleep(0.2)
            seen["before"] = snapshot()
            seen["on_event"]("listening_ready", "microphone open")
            seen["after"] = snapshot()
            return self.stats

        def disarm(self, reason=""):
            pass

    def build(**kwargs):
        seen["on_event"] = kwargs["on_event"]
        return DeferredLoop()

    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 0, result.output
    # The mic-open event must not downgrade the model state that the runtime
    # refines to MODEL_READY in the same observer call.
    assert seen["after"]["runtime_state"] == "MODEL_READY"
    assert seen["after"]["warmup_completed"] is True


def test_assist_switches_hud_to_full_system_on_spoken_phrase(monkeypatch) -> None:
    """Saying "run full system" must flip the open HUD to the control deck."""
    from openjarvis.speech._assistant_loop import LoopStats

    modes = []
    opened = []
    monkeypatch.setattr(
        "openjarvis.cli.hud_cmd.notify_hud_mode",
        lambda mode, **kw: modes.append(mode) or True,
    )
    monkeypatch.setattr(
        "openjarvis.cli.hud_cmd.open_hud_on_wake", lambda: opened.append(True)
    )

    result = _assist_with_events(
        monkeypatch, [("heard", "jarvis run full system")], LoopStats()
    )

    assert result.exit_code == 0, result.output
    assert modes == ["full"]
    assert opened == [True]


def test_assist_opens_hackless_on_spoken_phrase(monkeypatch) -> None:
    """Saying "run hackless" must open the HACKLESS workspace."""
    from openjarvis.speech._assistant_loop import LoopStats

    opened = []
    monkeypatch.setattr(
        "openjarvis.cli.hud_cmd.open_hackless", lambda: opened.append(True)
    )

    result = _assist_with_events(
        monkeypatch, [("heard", "jarvis run hackless")], LoopStats()
    )

    assert result.exit_code == 0, result.output
    assert opened == [True]


def test_assist_ignores_normal_commands_for_hackless(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    opened = []
    monkeypatch.setattr(
        "openjarvis.cli.hud_cmd.open_hackless", lambda: opened.append(True)
    )

    result = _assist_with_events(
        monkeypatch, [("heard", "what time is it")], LoopStats()
    )

    assert result.exit_code == 0, result.output
    assert opened == []


def test_assist_ignores_normal_commands_for_full_system(monkeypatch) -> None:
    from openjarvis.speech._assistant_loop import LoopStats

    modes = []
    opened = []
    monkeypatch.setattr(
        "openjarvis.cli.hud_cmd.notify_hud_mode",
        lambda mode, **kw: modes.append(mode) or True,
    )
    monkeypatch.setattr(
        "openjarvis.cli.hud_cmd.open_hud_on_wake", lambda: opened.append(True)
    )

    result = _assist_with_events(
        monkeypatch, [("heard", "what time is it")], LoopStats()
    )

    assert result.exit_code == 0, result.output
    assert modes == []
    assert opened == []


def test_assist_startup_failure_releases_session_and_reports_error(monkeypatch) -> None:
    from openjarvis.speech import _wake_runtime as runtime_mod

    def build(**kwargs):
        raise RuntimeError("kokoro model missing")

    monkeypatch.setattr(
        "openjarvis.speech._openwakeword.probe_openwakeword",
        lambda **kw: type("A", (), {"available": True})(),
    )
    import openjarvis.speech._assistant_loop as loop_mod

    monkeypatch.setattr(loop_mod, "build_assistant_loop", build)

    result = CliRunner().invoke(cli, ["wake", "assist"])

    assert result.exit_code == 1, result.output
    assert "cannot start voice mode" in result.output
    assert "state: INITIALIZING" in result.output
    assert "state: ERROR" in result.output
    assert "state: SHUTTING_DOWN" in result.output
    assert _live_guard().is_held is False
    assert runtime_mod.get_live_session() is None
