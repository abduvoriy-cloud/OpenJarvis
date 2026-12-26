"""OJ-P8-M02: real-microphone acceptance support tests (SIMULATED hardware).

Every microphone, STT, TTS, LLM and listener edge in this file is a fake: no
audio device is opened and no model is loaded. These tests pin the software
half of the real-microphone acceptance protocol:

* a microphone that is busy / missing / denied (or a detector that will not
  load) is reported as ``DEGRADED`` -- never as a failed turn, with
  ``failures == 0`` and a persisted status reason that carries no exception
  detail or transcript;
* a silent capture (wake fired, capture opened, no speech crossed the gate)
  is counted as an empty capture, not a failure;
* a spoken "stop" over a reply cancels playback and ends the session cleanly;
* the keep-awake path is opt-in and ``--no-keep-awake`` stays ``disabled``;
* the diagnostics aggregator computes false-wake proxy and threshold
  sensitivity from numbers and enumerated tokens only -- never text.

A real 10+ trial microphone run still requires the owner at the machine; this
file does not replace it.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.observability import status_registry as registry
from openjarvis.speech import _wake_acceptance as acceptance
from openjarvis.speech import _wake_keep_awake as keep_mod
from openjarvis.speech._assistant_loop import AssistantLoop
from openjarvis.speech._voice_session import (
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._voice_telemetry import VoiceDiagnosticsLog
from openjarvis.speech._wake_listener import ListenerUnavailable
from openjarvis.speech._wake_runtime import (
    WakeSessionRuntime,
    read_session_state,
)
from openjarvis.speech._wake_supervisor import SupervisorConfig, WakeSupervisor
from openjarvis.speech._wake_word import DetectionResult

# ---------------------------------------------------------------------------
# Simulated edges
# ---------------------------------------------------------------------------


class QuietDetector:
    def process(self, frame):
        return DetectionResult(detected=False, score=0.0, threshold=0.5)

    def close(self) -> None:
        pass


class SilentCapture:
    """A capture that measured no speech above the VAD threshold."""

    def __init__(self, reason: str = "startup-timeout") -> None:
        self.calls = 0
        self.last_report = SimpleNamespace(
            speech_detected=False,
            reason=reason,
            duration_seconds=3.0,
        )

    def capture(self, *, max_seconds: float) -> bytes:
        self.calls += 1
        return b"RIFF-quiet"


class ScriptedAudio:
    def __init__(self, parts: "Parts") -> None:
        self._parts = parts
        self.last_report = SimpleNamespace(
            speech_detected=True,
            reason="speech-then-silence",
            duration_seconds=2.0,
        )

    def capture(self, *, max_seconds: float) -> bytes:
        self._parts.capture_calls += 1
        return b"RIFF-simulated"


class ScriptedStt:
    def __init__(self, parts: "Parts") -> None:
        self._parts = parts

    def transcribe(self, audio, *, format: str = "wav"):  # noqa: A002
        self._parts.stt_calls += 1
        return SimpleNamespace(text=self._parts.stt_text)


class ScriptedTts:
    def __init__(self, parts: "Parts") -> None:
        self._parts = parts
        self._stop = False

    @property
    def stop_requested(self) -> bool:
        return self._stop

    def clear_stop(self) -> None:
        self._stop = False

    def speak(self, text: str) -> None:
        self._parts.spoken.append(text)

    def wait_until_capturable(self, timeout=None) -> bool:
        return True


class StoppingTts(ScriptedTts):
    """Playback that reports a barge-in stop while speaking the reply."""

    def speak(self, text: str) -> None:
        self._parts.spoken.append(text)
        self._stop = True


class Parts:
    def __init__(self) -> None:
        self.capture_calls = 0
        self.stt_calls = 0
        self.stt_text = "hello"
        self.respond_calls = 0
        self.reply = "answer"
        self.spoken: list[str] = []

    def respond(self, text: str) -> str:
        self.respond_calls += 1
        return self.reply


class ScriptedListener:
    def __init__(
        self,
        *,
        detections: int = 0,
        prepare_error: BaseException | None = None,
        listen_error: BaseException | None = None,
    ) -> None:
        self.remaining = detections
        self.prepare_error = prepare_error
        self.listen_error = listen_error
        self.prepared = 0
        self.closed = 0
        self.audio_gaps = 0

    def prepare(self) -> None:
        self.prepared += 1
        if self.prepare_error is not None:
            raise self.prepare_error

    def listen_until_detection(self, *, should_continue, on_frame=None):
        if not should_continue():
            return None
        if self.listen_error is not None:
            raise self.listen_error
        if self.remaining <= 0:
            return None
        self.remaining -= 1
        return DetectionResult(detected=True, score=0.82, threshold=0.5)

    def close(self) -> None:
        self.closed += 1


def _manager(parts: Parts, *, audio=None, tts=None) -> VoiceSessionManager:
    return VoiceSessionManager(
        detector=QuietDetector(),
        audio_input=audio if audio is not None else ScriptedAudio(parts),
        stt=ScriptedStt(parts),
        tts=tts if tts is not None else ScriptedTts(parts),
        respond=parts.respond,
        config=VoiceSessionConfig(cooldown_seconds=0.0),
        sleeper=lambda seconds: None,
    )


def _loop(
    parts: Parts,
    listener,
    *,
    audio=None,
    tts=None,
    events=None,
    interrupt_source=None,
    telemetry=None,
    on_event=None,
) -> tuple[AssistantLoop, VoiceSessionManager]:
    manager = _manager(parts, audio=audio, tts=tts)
    supervisor = WakeSupervisor(
        manager=manager,
        config=SupervisorConfig(
            max_attempts_per_turn=2, max_consecutive_failures=3
        ),
        sleeper=lambda seconds: None,
    )

    def emit(kind, message):
        if events is not None:
            events.append((kind, message))
        if on_event is not None:
            on_event(kind, message)

    loop = AssistantLoop(
        manager=manager,
        listener=listener,
        supervisor=supervisor,
        confirm="",
        stop_requested=lambda: False,
        interrupt_source=interrupt_source,
        telemetry=telemetry,
        on_event=emit,
    )
    return loop, manager


# ---------------------------------------------------------------------------
# DEGRADED: busy / missing microphone and unavailable detector
# ---------------------------------------------------------------------------


def test_busy_microphone_listen_error_is_degraded_not_failed(tmp_path) -> None:
    """A busy mic mid-session must end as DEGRADED with failures == 0."""
    parts = Parts()
    events: list[tuple[str, str]] = []
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        start_heartbeat=False,
        session_id="sess-degraded",
        pid=os.getpid(),
    )
    runtime.start()
    try:
        listener = ScriptedListener(
            listen_error=ListenerUnavailable(
                "microphone unavailable: device busy (detail secret)"
            )
        )
        loop, manager = _loop(
            parts,
            listener,
            events=events,
            on_event=runtime.apply_event,
        )
        loop.arm()

        stats = loop.run()

        assert stats.failures == 0
        assert stats.last_error.startswith("microphone unavailable")
        kinds = [kind for kind, _ in events]
        assert "failed" in kinds, "existing listeners still see the failure"
        assert "degraded" in kinds
        assert kinds.index("degraded") < kinds.index("stopped")
        assert manager.state is WakeState.DISARMED

        stored = read_session_state(tmp_path)
        assert stored is not None
        assert stored["degraded"] is True
        assert stored["runtime_state"] in {"DEGRADED", "SHUTTING_DOWN"}
        assert stored["last_error"] == "microphone unavailable"

        raw = (tmp_path / "wake-session.json").read_text(encoding="utf-8")
        assert "secret" not in raw
    finally:
        runtime.finish(reason="test")

    # The flag survives ``stopped``/``finish`` so a status probe can explain
    # why the listener is no longer listening.
    final_stored = read_session_state(tmp_path)
    assert final_stored is not None
    assert final_stored["degraded"] is True
    assert final_stored["state"] == "stopped"
    status, reason, details = registry.probe_wake(
        state_path=tmp_path / "wake-session.json"
    )
    assert status == registry.DEGRADED
    assert "microphone unavailable" in reason
    assert details["degraded"] is True
    assert details["degraded_reason"] == "microphone unavailable"


def test_prepare_failure_emits_degraded_and_keeps_failures_zero() -> None:
    parts = Parts()
    events: list[tuple[str, str]] = []
    listener = ScriptedListener(
        prepare_error=ListenerUnavailable("detector model missing")
    )
    loop, manager = _loop(parts, listener, events=events)
    loop.arm()

    stats = loop.run()

    assert stats.failures == 0
    assert stats.last_error == "detector model missing"
    assert ("failed", "detector model missing") in events
    assert ("degraded", "detector model missing") in events
    assert manager.state is WakeState.DISARMED
    assert listener.closed == 1


def test_degraded_status_clears_when_listening_becomes_ready(tmp_path) -> None:
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        start_heartbeat=False,
        session_id="sess-recover",
        pid=os.getpid(),
    )
    runtime.start()
    try:
        runtime.apply_event("degraded", "microphone unavailable: denied")
        stored = read_session_state(tmp_path)
        assert stored["degraded"] is True
        assert stored["runtime_state"] == "DEGRADED"
        assert stored["state"] == "degraded"
        assert stored["microphone"] == "closed"

        runtime.apply_event("ready", "listening")
        stored = read_session_state(tmp_path)
        assert stored["degraded"] is False
        assert stored["runtime_state"] == "STANDBY"
        assert stored["state"] == "listening"
        assert stored["microphone"] == "open"
    finally:
        runtime.finish(reason="test")


def test_degraded_event_mapping_is_truthful() -> None:
    from openjarvis.speech._wake_runtime import (
        _event_state_fields,
        runtime_state_for_event,
    )

    fields = _event_state_fields(
        "degraded", "microphone unavailable: PortAudio error secret"
    )
    assert fields["state"] == "degraded"
    assert fields["degraded"] is True
    assert fields["microphone"] == "closed"
    assert fields["microphone_owner"] == ""
    assert fields["last_event"] == "degraded"
    assert fields["last_error"] == "microphone unavailable"
    assert runtime_state_for_event("degraded", "x") == "DEGRADED"


# ---------------------------------------------------------------------------
# probe_wake: degraded before liveness, existing states unchanged
# ---------------------------------------------------------------------------


def _write_record(path, record) -> None:
    path.write_text(json.dumps(record), encoding="utf-8")


def test_probe_wake_reports_live_degraded_session(tmp_path) -> None:
    path = tmp_path / "wake-session.json"
    _write_record(
        path,
        {
            "pid": os.getpid(),
            "state": "degraded",
            "runtime_state": "DEGRADED",
            "degraded": True,
            "last_error": "microphone unavailable",
        },
    )

    status, reason, details = registry.probe_wake(state_path=path)

    assert status == registry.DEGRADED
    assert reason == "wake listener is degraded (microphone unavailable)"
    assert details["degraded"] is True
    assert details["degraded_reason"] == "microphone unavailable"


def test_probe_wake_reports_degraded_even_after_process_is_gone(tmp_path) -> None:
    path = tmp_path / "wake-session.json"
    _write_record(
        path,
        {
            "pid": 999999999,
            "state": "stopped",
            "runtime_state": "SHUTTING_DOWN",
            "degraded": True,
            "last_error": "microphone unavailable",
        },
    )

    status, reason, details = registry.probe_wake(state_path=path)

    assert status == registry.DEGRADED
    assert "microphone unavailable" in reason
    assert details["degraded"] is True


def test_probe_wake_sanitises_degraded_reason(tmp_path) -> None:
    path = tmp_path / "wake-session.json"
    _write_record(
        path,
        {
            "pid": os.getpid(),
            "state": "degraded",
            "runtime_state": "DEGRADED",
            "degraded": True,
            "last_error": "microphone unavailable\x00\x07\nsecond line",
        },
    )

    _, reason, details = registry.probe_wake(state_path=path)

    assert "\x00" not in reason
    assert "\n" not in reason
    assert details["degraded_reason"].startswith("microphone unavailable")
    assert "\x00" not in details["degraded_reason"]
    assert "\n" not in details["degraded_reason"]
    assert len(details["degraded_reason"]) <= 120


def test_probe_wake_keeps_failed_and_standby_for_records_without_flag(
    tmp_path,
) -> None:
    path = tmp_path / "wake-session.json"
    _write_record(
        path,
        {
            "pid": os.getpid(),
            "state": "error",
            "runtime_state": "ERROR",
        },
    )
    assert registry.probe_wake(state_path=path)[0] == registry.FAILED

    _write_record(
        path,
        {
            "pid": 999999999,
            "state": "listening",
            "runtime_state": "STANDBY",
        },
    )
    status, reason, details = registry.probe_wake(state_path=path)
    assert status == registry.STANDBY
    assert details["degraded"] is False

    _write_record(
        path,
        {
            "pid": os.getpid(),
            "state": "listening",
            "runtime_state": "READY",
        },
    )
    assert registry.probe_wake(state_path=path)[0] == registry.READY


# ---------------------------------------------------------------------------
# wake status CLI surfaces degraded
# ---------------------------------------------------------------------------


def test_wake_status_json_and_text_show_degraded(tmp_path, monkeypatch) -> None:
    _write_record(
        tmp_path / "wake-session.json",
        {
            "pid": os.getpid(),
            "state": "stopped",
            "runtime_state": "SHUTTING_DOWN",
            "degraded": True,
            "last_error": "microphone unavailable",
        },
    )
    monkeypatch.setattr(
        "openjarvis.speech._wake_runtime.runtime_dir",
        lambda: tmp_path,
    )

    payload_result = CliRunner().invoke(cli, ["wake", "status", "--json"])
    assert payload_result.exit_code == 0, payload_result.output
    payload = json.loads(payload_result.output)
    assert payload["degraded"] is True
    assert payload["degraded_reason"] == "microphone unavailable"

    text_result = CliRunner().invoke(cli, ["wake", "status"])
    assert text_result.exit_code == 0, text_result.output
    assert "Degraded:" in text_result.output
    assert "microphone unavailable" in text_result.output


# ---------------------------------------------------------------------------
# Silent capture: wake fired, nothing crossed the gate
# ---------------------------------------------------------------------------


def test_silent_capture_counts_empty_capture_not_failure(tmp_path) -> None:
    parts = Parts()
    events: list[tuple[str, str]] = []
    capture = SilentCapture("startup-timeout")
    telemetry = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-silent")
    loop, manager = _loop(
        parts,
        ScriptedListener(detections=1),
        audio=capture,
        events=events,
        telemetry=telemetry,
    )
    loop.arm()

    stats = loop.run()

    assert stats.wakes == 1
    assert stats.failures == 0
    assert stats.turns_completed == 0
    assert stats.empty_captures == 1
    assert parts.stt_calls == 0, "silent audio must not be sent to STT"
    assert parts.respond_calls == 0
    assert ("empty", "no speech detected") in events
    timing = manager.last_turn_timing
    assert timing is not None
    assert timing.empty_reason == "capture"
    assert timing.capture_heard_speech is False
    assert manager.state is WakeState.ARMED

    records = [
        json.loads(line)
        for line in telemetry.path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    turns = [r for r in records if r.get("event") == "turn"]
    assert len(turns) == 1
    assert turns[0]["speech_detected"] is False
    assert turns[0]["empty_reason"] == "capture"
    assert turns[0]["capture_reason"] == "startup-timeout"
    assert turns[0]["transcript_category"] == "empty"
    assert turns[0]["stt_status"] == "skipped"


# ---------------------------------------------------------------------------
# Barge-in / stop over reply
# ---------------------------------------------------------------------------


def test_spoken_stop_over_reply_cancels_playback_and_ends_session() -> None:
    parts = Parts()
    events: list[tuple[str, str]] = []
    loop, manager = _loop(
        parts,
        ScriptedListener(detections=1),
        tts=StoppingTts(parts),
        events=events,
        interrupt_source=lambda: "stop",
    )
    loop.arm()

    stats = loop.run()

    assert stats.failures == 0
    assert stats.stop_commands == 1
    assert stats.turns_completed == 0
    assert parts.spoken == ["answer"]
    assert any(kind == "stop" for kind, _ in events)
    assert ("interrupted", "playback interrupted") not in events
    assert loop._last_stop_classification == "stop"  # noqa: SLF001
    assert manager.state is WakeState.DISARMED


def test_barge_in_stop_over_reply_telemetry_records_stop_classification(
    tmp_path,
) -> None:
    parts = Parts()
    telemetry = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-stop")
    loop, _ = _loop(
        parts,
        ScriptedListener(detections=1),
        tts=StoppingTts(parts),
        telemetry=telemetry,
        interrupt_source=lambda: "stop",
    )
    loop.arm()

    stats = loop.run()

    assert stats.failures == 0
    assert stats.stop_commands == 1
    records = [
        json.loads(line)
        for line in telemetry.path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    turns = [r for r in records if r.get("event") == "turn"]
    assert len(turns) == 1
    assert turns[0]["stop_classification"] == "stop"
    assert turns[0]["playback_status"] == "interrupted"
    assert turns[0]["tts_status"] == "interrupted"
    assert turns[0]["llm_status"] == "completed"
    ends = [r for r in records if r.get("event") == "session_end"]
    assert len(ends) == 1
    assert ends[0]["stop_commands"] == 1
    assert ends[0]["failures"] == 0


def test_interrupted_reply_without_stop_word_stays_armed() -> None:
    parts = Parts()
    events: list[tuple[str, str]] = []
    loop, manager = _loop(
        parts,
        ScriptedListener(detections=1),
        tts=StoppingTts(parts),
        events=events,
    )
    loop.arm()
    token = manager.token

    stats = loop.run()

    assert stats.failures == 0
    assert stats.stop_commands == 0
    assert stats.turns_completed == 0
    assert ("interrupted", "playback interrupted") in events
    assert manager.state is WakeState.ARMED
    assert manager.token is token


# ---------------------------------------------------------------------------
# Keep-awake contract stays opt-in
# ---------------------------------------------------------------------------


def test_keep_awake_false_is_disabled_and_requests_nothing(monkeypatch) -> None:
    calls: list[int] = []

    def fail(flags):
        calls.append(flags)
        raise AssertionError("keep-awake requested while disabled")

    monkeypatch.setattr(keep_mod, "_set_execution_state", fail)
    monkeypatch.setattr(keep_mod, "_acquire_power_request", fail)

    with keep_mod.keep_system_awake(False) as note:
        assert note == "disabled"
    assert calls == []


# ---------------------------------------------------------------------------
# Privacy-safe acceptance statistics
# ---------------------------------------------------------------------------


def _synthetic_records() -> list[dict]:
    return [
        {
            "event": "wake",
            "session_id": "sess-a",
            "wake_score": 0.52,
            "transcript": "SECRET wake words",
        },
        {
            "event": "wake",
            "session_id": "sess-a",
            "wake_score": 0.90,
        },
        {
            "event": "wake_confirm",
            "session_id": "sess-a",
            "wake_to_confirm_ms": 200.0,
            "wake_to_capture_ms": 400.0,
        },
        {
            "event": "turn",
            "session_id": "sess-a",
            "speech_detected": True,
            "empty_reason": "",
            "capture_reason": "speech-then-silence",
            "stop_classification": "none",
            "transcript_category": "successful",
            "transcript": "SECRET question",
        },
        {
            "event": "turn",
            "session_id": "sess-a",
            "speech_detected": False,
            "empty_reason": "capture",
            "capture_reason": "startup-timeout",
            "stop_classification": "none",
            "transcript_category": "empty",
            "reply": "SECRET answer",
        },
        {
            "event": "turn",
            "session_id": "sess-b",
            "speech_detected": True,
            "empty_reason": "",
            "stop_classification": "stop",
            "playback_status": "interrupted",
            "transcript_category": "successful",
        },
        {
            "event": "session_end",
            "session_id": "sess-a",
            "failures": 0,
            "wakes": 2,
        },
        {
            "event": "session_end",
            "session_id": "sess-b",
            "failures": 2,
        },
    ]


def test_summarize_reports_false_wake_proxy_and_threshold_sensitivity() -> None:
    summary = acceptance.summarize_wake_diagnostics(_synthetic_records())

    assert summary["sessions"] == 2
    assert summary["events"]["wake"] == 2
    assert summary["events"]["turn"] == 3
    assert summary["wake_trials"] == 2
    assert summary["wake_scores"]["min"] == 0.52
    assert summary["wake_scores"]["max"] == 0.9
    assert summary["wake_scores"]["median"] == 0.71
    assert summary["wake_scores"]["below_default_threshold"] == 0

    proxy = summary["false_wake_proxy"]
    assert proxy["count"] == 1
    assert proxy["rate_of_wake_trials"] == 0.5
    assert proxy["pct_of_wake_trials"] == 50.0
    assert proxy["rate_of_turns"] == round(1 / 3, 4)
    assert "speech_detected is False" in proxy["definition"]

    rows = {row["threshold"]: row for row in summary["threshold_sensitivity"]}
    assert list(rows) == list(acceptance.CANDIDATE_THRESHOLDS)
    assert rows[0.5]["would_miss"] == 0
    assert rows[0.55]["would_miss"] == 1
    assert rows[0.6]["would_miss"] == 1
    assert rows[0.7]["would_miss"] == 1

    assert summary["stop_commands"] == 1
    assert summary["turns"]["interrupted_turns"] == 1
    assert summary["session_end"]["with_failures"] == 1
    assert summary["session_end"]["failures_total"] == 2

    confirm = summary["wake_confirm"]
    assert confirm["wake_to_confirm_ms"]["min"] == 200.0
    assert confirm["wake_to_capture_ms"]["max"] == 400.0


def test_summary_never_copies_transcript_or_reply_text() -> None:
    summary = acceptance.summarize_wake_diagnostics(_synthetic_records())
    dumped = json.dumps(summary, sort_keys=True).lower()
    assert "secret" not in dumped
    assert "sess-a" not in dumped
    assert "sess-b" not in dumped


def test_load_wake_diagnostics_skips_malformed_lines(tmp_path) -> None:
    path = tmp_path / "voice-diagnostics.jsonl"
    path.write_text(
        "\n".join(
            [
                json.dumps({"event": "wake", "wake_score": 0.8}),
                "",
                "{not json",
                json.dumps([1, 2, 3]),
                json.dumps({"event": "turn", "speech_detected": True}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    records, malformed = acceptance.load_wake_diagnostics(path)

    assert len(records) == 2
    assert malformed == 2
    assert acceptance.load_wake_diagnostics(tmp_path / "missing.jsonl") == (
        [],
        0,
    )


def test_empty_records_produce_zero_counts_and_null_rates() -> None:
    summary = acceptance.summarize_wake_diagnostics([])
    assert summary["wake_trials"] == 0
    assert summary["false_wake_proxy"]["rate_of_wake_trials"] is None
    assert summary["false_wake_proxy"]["pct_of_wake_trials"] is None
    assert summary["wake_scores"]["min"] is None
    assert all(
        row["would_miss_pct"] is None for row in summary["threshold_sensitivity"]
    )


@pytest.mark.parametrize(
    "message, expected",
    [
        ("microphone unavailable: PortAudio error", "microphone unavailable"),
        ("detector model missing", "detector model missing"),
        ("", ""),
    ],
)
def test_wake_runtime_status_reason_strips_detail(message: str, expected: str) -> None:
    from openjarvis.speech._wake_runtime import _status_reason

    assert _status_reason(message) == expected


@pytest.mark.parametrize(
    "runtime_state",
    ["INITIALIZING", "LISTENING_READY", "MODEL_READY", "LISTENING", "THINKING", "SPEAKING"],
)
def test_probe_wake_reports_live_phase_states_as_ready(tmp_path, runtime_state) -> None:
    """A live listener warming up / listening must not read as STANDBY."""
    path = tmp_path / "wake-session.json"
    _write_record(
        path,
        {
            "pid": os.getpid(),
            "state": "listening",
            "runtime_state": runtime_state,
        },
    )

    status, reason, details = registry.probe_wake(state_path=path)

    assert status == registry.READY
    assert "wake listener is running" in reason
    assert details["runtime_state"] == runtime_state


def test_probe_wake_keeps_alive_idle_session_as_standby(tmp_path) -> None:
    path = tmp_path / "wake-session.json"
    _write_record(
        path,
        {
            "pid": os.getpid(),
            "state": "listening",
            "runtime_state": "STANDBY",
        },
    )

    status, reason, _ = registry.probe_wake(state_path=path)

    assert status == registry.STANDBY
    assert "STANDBY" in reason
