"""OJ-P8-M02 acceptance probe: read-only historical summary + simulated checks.

No microphone is opened and no model is loaded. Every listener, capture, STT,
TTS and responder edge below is a fake. The real 10+ owner-operated microphone
trials are NOT VERIFIED here; they require the owner at the machine.

Run:
    .venv\\Scripts\\python.exe docs\\master_blueprint_v1.0\\evidence\\
        OJ-P8-M02\\20261223-083608\\probe_wake_acceptance.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "src"))

from click.testing import CliRunner  # noqa: E402

from openjarvis.cli import cli  # noqa: E402
from openjarvis.observability import status_registry as registry  # noqa: E402
from openjarvis.speech import _wake_acceptance as acceptance  # noqa: E402
from openjarvis.speech import _wake_keep_awake as keep_mod  # noqa: E402
from openjarvis.speech._assistant_loop import AssistantLoop  # noqa: E402
from openjarvis.speech._voice_session import (  # noqa: E402
    VoiceSessionConfig,
    VoiceSessionManager,
    WakeState,
)
from openjarvis.speech._voice_telemetry import VoiceDiagnosticsLog  # noqa: E402
from openjarvis.speech._wake_listener import ListenerUnavailable  # noqa: E402
from openjarvis.speech._wake_runtime import (  # noqa: E402
    WakeSessionRuntime,
    _status_reason,
    read_session_state,
)
from openjarvis.speech._wake_supervisor import (  # noqa: E402
    SupervisorConfig,
    WakeSupervisor,
)
from openjarvis.speech._wake_word import DetectionResult  # noqa: E402

HERE = Path(__file__).resolve().parent
HISTORICAL_PATH = Path(r"C:\Users\i7\.openjarvis\run\voice-diagnostics.jsonl")

CHECKS: list[dict] = []


def check(name: str, ok: bool, detail: dict | None = None) -> None:
    CHECKS.append({"name": name, "ok": bool(ok), "detail": detail or {}})


class QuietDetector:
    def process(self, frame):
        return DetectionResult(detected=False, score=0.0, threshold=0.5)

    def close(self) -> None:
        pass


class Parts:
    def __init__(self) -> None:
        self.capture_calls = 0
        self.stt_calls = 0
        self.respond_calls = 0
        self.stt_text = "hello"
        self.reply = "answer"
        self.spoken: list[str] = []

    def respond(self, text: str) -> str:
        self.respond_calls += 1
        return self.reply


class Audio:
    def __init__(self, parts: Parts, *, speech: bool = True) -> None:
        self.parts = parts
        self.last_report = SimpleNamespace(
            speech_detected=speech,
            reason="speech-then-silence" if speech else "startup-timeout",
            duration_seconds=3.0,
        )

    def capture(self, *, max_seconds: float) -> bytes:
        self.parts.capture_calls += 1
        return b"RIFF-probe"


class Stt:
    def __init__(self, parts: Parts) -> None:
        self.parts = parts

    def transcribe(self, audio, *, format: str = "wav"):  # noqa: A002
        self.parts.stt_calls += 1
        return SimpleNamespace(text=self.parts.stt_text)


class Tts:
    def __init__(self, parts: Parts, *, stop_on_speak: bool = False) -> None:
        self.parts = parts
        self.stop_on_speak = stop_on_speak
        self._stop = False

    @property
    def stop_requested(self) -> bool:
        return self._stop

    def clear_stop(self) -> None:
        self._stop = False

    def speak(self, text: str) -> None:
        self.parts.spoken.append(text)
        if self.stop_on_speak:
            self._stop = True

    def wait_until_capturable(self, timeout=None) -> bool:
        return True


class Listener:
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
        self.closed = 0
        self.audio_gaps = 0

    def prepare(self) -> None:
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


def build_loop(
    parts: Parts,
    listener,
    *,
    audio=None,
    tts=None,
    events=None,
    interrupt_source=None,
    telemetry=None,
    on_event=None,
):
    manager = VoiceSessionManager(
        detector=QuietDetector(),
        audio_input=audio if audio is not None else Audio(parts),
        stt=Stt(parts),
        tts=tts if tts is not None else Tts(parts),
        respond=parts.respond,
        config=VoiceSessionConfig(cooldown_seconds=0.0),
        sleeper=lambda seconds: None,
    )
    supervisor = WakeSupervisor(
        manager=manager,
        config=SupervisorConfig(max_attempts_per_turn=2, max_consecutive_failures=3),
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


def probe_degraded_mic():
    with tempfile.TemporaryDirectory(prefix="oj-p8m02-degraded-") as tmp:
        base = Path(tmp)
        runtime = WakeSessionRuntime(
            directory=base,
            start_heartbeat=False,
            session_id="probe-sess",
            pid=os.getpid(),
        )
        runtime.start()
        try:
            parts = Parts()
            events: list[tuple[str, str]] = []
            loop, manager = build_loop(
                parts,
                Listener(
                    listen_error=ListenerUnavailable(
                        "microphone unavailable: busy (private detail)"
                    )
                ),
                events=events,
                on_event=runtime.apply_event,
            )
            loop.arm()
            stats = loop.run()
            kinds = [kind for kind, _ in events]
            stored = read_session_state(base) or {}
            check(
                "mic_unavailable_degraded_event",
                "failed" in kinds
                and "degraded" in kinds
                and kinds.index("degraded") < kinds.index("stopped")
                and stats.failures == 0
                and manager.state is WakeState.DISARMED,
                {
                    "events": sorted(set(kinds)),
                    "failures": stats.failures,
                    "disarmed": manager.state is WakeState.DISARMED,
                },
            )
            check(
                "mic_unavailable_runtime_persisted",
                stored.get("degraded") is True
                and stored.get("runtime_state") in {"DEGRADED", "SHUTTING_DOWN"}
                and stored.get("last_error") == "microphone unavailable",
                {
                    "degraded": stored.get("degraded"),
                    "runtime_state": stored.get("runtime_state"),
                    "last_error": stored.get("last_error"),
                },
            )
        finally:
            runtime.finish(reason="probe")
        final = read_session_state(base) or {}
        status, reason, details = registry.probe_wake(
            state_path=base / "wake-session.json"
        )
        check(
            "probe_wake_degraded_after_finish",
            status == registry.DEGRADED
            and final.get("degraded") is True
            and final.get("state") == "stopped"
            and details.get("degraded_reason") == "microphone unavailable",
            {
                "status": status,
                "final_state": final.get("state"),
                "final_degraded": final.get("degraded"),
                "degraded_reason": details.get("degraded_reason"),
                "reason_has_no_detail": "private detail" not in reason,
            },
        )


def probe_prepare_failure():
    parts = Parts()
    events: list[tuple[str, str]] = []
    loop, manager = build_loop(
        parts,
        Listener(prepare_error=ListenerUnavailable("detector model missing")),
        events=events,
    )
    loop.arm()
    stats = loop.run()
    check(
        "prepare_failure_degrades",
        stats.failures == 0
        and ("degraded", "detector model missing") in events
        and manager.state is WakeState.DISARMED,
        {"failures": stats.failures, "disarmed": manager.state is WakeState.DISARMED},
    )


def probe_ready_clears_degraded():
    with tempfile.TemporaryDirectory(prefix="oj-p8m02-recover-") as tmp:
        base = Path(tmp)
        runtime = WakeSessionRuntime(
            directory=base,
            start_heartbeat=False,
            session_id="probe-recover",
            pid=os.getpid(),
        )
        runtime.start()
        try:
            runtime.apply_event("degraded", "microphone unavailable: denied")
            before = read_session_state(base) or {}
            runtime.apply_event("ready", "listening")
            after = read_session_state(base) or {}
            check(
                "ready_clears_degraded",
                before.get("degraded") is True
                and after.get("degraded") is False
                and after.get("runtime_state") == "STANDBY",
                {
                    "before_degraded": before.get("degraded"),
                    "after_degraded": after.get("degraded"),
                    "after_runtime_state": after.get("runtime_state"),
                },
            )
        finally:
            runtime.finish(reason="probe")


def probe_silent_capture():
    with tempfile.TemporaryDirectory(prefix="oj-p8m02-silent-") as tmp:
        base = Path(tmp)
        parts = Parts()
        events: list[tuple[str, str]] = []
        telemetry = VoiceDiagnosticsLog(directory=base, session_id="probe-silent")
        loop, manager = build_loop(
            parts,
            Listener(detections=1),
            audio=Audio(parts, speech=False),
            events=events,
            telemetry=telemetry,
        )
        loop.arm()
        stats = loop.run()
        turns = [
            json.loads(line)
            for line in telemetry.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        turn = next((r for r in turns if r.get("event") == "turn"), {})
        timing = manager.last_turn_timing
        check(
            "silent_capture_empty_not_failure",
            stats.wakes == 1
            and stats.failures == 0
            and stats.empty_captures == 1
            and stats.empty_transcriptions == 0
            and parts.stt_calls == 0
            and parts.respond_calls == 0
            and ("empty", "no speech detected") in events
            and timing is not None
            and timing.empty_reason == "capture"
            and turn.get("speech_detected") is False
            and turn.get("empty_reason") == "capture"
            and turn.get("capture_reason") == "startup-timeout"
            and turn.get("stt_status") == "skipped",
            {
                "wakes": stats.wakes,
                "failures": stats.failures,
                "empty_captures": stats.empty_captures,
                "stt_calls": parts.stt_calls,
                "speech_detected": turn.get("speech_detected"),
                "empty_reason": turn.get("empty_reason"),
                "capture_reason": turn.get("capture_reason"),
            },
        )


def probe_stop_over_reply():
    with tempfile.TemporaryDirectory(prefix="oj-p8m02-stop-") as tmp:
        base = Path(tmp)
        parts = Parts()
        events: list[tuple[str, str]] = []
        telemetry = VoiceDiagnosticsLog(directory=base, session_id="probe-stop")
        loop, manager = build_loop(
            parts,
            Listener(detections=1),
            tts=Tts(parts, stop_on_speak=True),
            events=events,
            interrupt_source=lambda: "stop",
            telemetry=telemetry,
        )
        loop.arm()
        stats = loop.run()
        records = [
            json.loads(line)
            for line in telemetry.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        turn = next((r for r in records if r.get("event") == "turn"), {})
        end = next((r for r in records if r.get("event") == "session_end"), {})
        check(
            "stop_over_reply_cancels_and_ends",
            stats.failures == 0
            and stats.stop_commands == 1
            and stats.turns_completed == 0
            and parts.spoken == ["answer"]
            and ("interrupted", "playback interrupted") not in events
            and manager.state is WakeState.DISARMED
            and turn.get("stop_classification") == "stop"
            and turn.get("playback_status") == "interrupted"
            and turn.get("llm_status") == "completed"
            and end.get("failures") == 0
            and end.get("stop_commands") == 1,
            {
                "failures": stats.failures,
                "stop_commands": stats.stop_commands,
                "turns_completed": stats.turns_completed,
                "stop_classification": turn.get("stop_classification"),
                "playback_status": turn.get("playback_status"),
                "llm_status": turn.get("llm_status"),
                "session_end_failures": end.get("failures"),
            },
        )


def probe_keep_awake():
    calls: list[int] = []

    def fail(flags):
        calls.append(flags)
        raise AssertionError("keep-awake requested while disabled")

    original_set = keep_mod._set_execution_state
    original_acquire = keep_mod._acquire_power_request
    keep_mod._set_execution_state = fail
    keep_mod._acquire_power_request = fail
    try:
        with keep_mod.keep_system_awake(False) as note:
            text = note
    finally:
        keep_mod._set_execution_state = original_set
        keep_mod._acquire_power_request = original_acquire
    check(
        "keep_awake_false_disabled",
        text == "disabled" and calls == [],
        {"note": text, "power_calls": len(calls)},
    )


def probe_degraded_reason_and_cli():
    with tempfile.TemporaryDirectory(prefix="oj-p8m02-cli-") as tmp:
        base = Path(tmp)
        record = {
            "pid": os.getpid(),
            "state": "stopped",
            "runtime_state": "SHUTTING_DOWN",
            "degraded": True,
            "last_error": "microphone unavailable\x00\nsecond",
        }
        (base / "wake-session.json").write_text(
            json.dumps(record), encoding="utf-8"
        )
        status, reason, details = registry.probe_wake(
            state_path=base / "wake-session.json"
        )
        sanitised = (
            status == registry.DEGRADED
            and "\x00" not in reason
            and "\n" not in reason
            and len(details.get("degraded_reason", "")) <= 120
            and _status_reason("microphone unavailable: Traceback secret")
            == "microphone unavailable"
        )
        import openjarvis.speech._wake_runtime as runtime_mod

        original = runtime_mod.runtime_dir
        runtime_mod.runtime_dir = lambda: base
        try:
            runner = CliRunner()
            json_result = runner.invoke(cli, ["wake", "status", "--json"])
            text_result = runner.invoke(cli, ["wake", "status"])
        finally:
            runtime_mod.runtime_dir = original
        payload = (
            json.loads(json_result.output)
            if json_result.exit_code == 0
            else {}
        )
        check(
            "degraded_reason_sanitised_and_cli_surfaces",
            sanitised
            and json_result.exit_code == 0
            and payload.get("degraded") is True
            and payload.get("degraded_reason") == "microphone unavailablesecond"
            and text_result.exit_code == 0
            and "Degraded:" in text_result.output
            and "microphone" in text_result.output,
            {
                "degraded_reason": details.get("degraded_reason"),
                "cli_json_degraded": payload.get("degraded"),
                "cli_text_has_degraded": "Degraded:" in text_result.output,
            },
        )


def probe_historical():
    records, malformed = acceptance.load_wake_diagnostics(HISTORICAL_PATH)
    summary = acceptance.summarize_wake_diagnostics(records)
    (HERE / "historical_diagnostics_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    def all_keys(value):
        keys = set()
        if isinstance(value, dict):
            for key, item in value.items():
                keys.add(str(key))
                keys |= all_keys(item)
        elif isinstance(value, list):
            for item in value:
                keys |= all_keys(item)
        return keys

    forbidden = all_keys(summary) & {
        "transcript",
        "reply",
        "text",
        "prompt",
        "audio",
        "session_id",
    }
    proxy = summary["false_wake_proxy"]
    sensitivity = summary["threshold_sensitivity"]
    check(
        "historical_summary_privacy_safe",
        malformed == 0
        and summary["wake_trials"] == 36
        and proxy["count"] == 3
        and proxy["rate_of_wake_trials"] == round(3 / 36, 4)
        and not forbidden
        and len(sensitivity) == 5
        and sensitivity[0]["threshold"] == 0.5,
        {
            "malformed": malformed,
            "sessions": summary["sessions"],
            "wake_trials": summary["wake_trials"],
            "wake_score_min": summary["wake_scores"]["min"],
            "wake_score_max": summary["wake_scores"]["max"],
            "false_wake_proxy": proxy["count"],
            "false_wake_pct_of_wake_trials": proxy["pct_of_wake_trials"],
            "threshold_0_55_would_miss": sensitivity[1]["would_miss"],
            "threshold_0_70_would_miss": sensitivity[4]["would_miss"],
        },
    )
    synthetic = [
        {"event": "wake", "session_id": "s", "wake_score": 0.52, "transcript": "SECRET"},
        {
            "event": "turn",
            "session_id": "s",
            "speech_detected": False,
            "empty_reason": "capture",
            "reply": "SECRET",
        },
        {"event": "session_end", "session_id": "s", "failures": 0},
    ]
    s2 = acceptance.summarize_wake_diagnostics(synthetic)
    check(
        "aggregator_never_copies_private_text",
        "secret" not in json.dumps(s2).lower()
        and "\"s\"" not in json.dumps(s2)
        and s2["sessions"] == 1
        and s2["false_wake_proxy"]["count"] == 1,
        {
            "sessions": s2["sessions"],
            "events": s2["events"],
            "false_wake_proxy": s2["false_wake_proxy"]["count"],
        },
    )


def main() -> int:
    probe_degraded_mic()
    probe_prepare_failure()
    probe_ready_clears_degraded()
    probe_silent_capture()
    probe_stop_over_reply()
    probe_keep_awake()
    probe_degraded_reason_and_cli()
    probe_historical()

    passed = sum(1 for c in CHECKS if c["ok"])
    total = len(CHECKS)
    result = {
        "mission": "OJ-P8-M02",
        "probe_ok": passed == total,
        "checks_passed": passed,
        "checks_total": total,
        "simulated_hardware": True,
        "real_microphone_opened": False,
        "owner_run_10_plus_trials": "NOT VERIFIED",
        "checks": CHECKS,
    }
    (HERE / "probe_result.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    lines = [
        f"{'PASS' if c['ok'] else 'FAIL'} {c['name']}"
        for c in CHECKS
    ]
    lines.append("PROBE_OK" if result["probe_ok"] else "PROBE_FAILED")
    lines.append(
        "NOTE: simulated listener/capture/TTS edges only; real-mic 10+ owner "
        "trials NOT VERIFIED."
    )
    log_text = "\n".join(lines) + "\n"
    (HERE / "probe.log").write_text(log_text, encoding="utf-8")
    print(log_text, end="")
    return 0 if result["probe_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
