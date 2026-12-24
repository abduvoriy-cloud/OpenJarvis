"""Mission 3: privacy-safe structured voice diagnostics."""

from __future__ import annotations

import json
from types import SimpleNamespace

from openjarvis.speech._voice_telemetry import (
    SAFE_FIELDS,
    VoiceDiagnosticsLog,
    diagnostics_path,
)


def test_log_records_only_allow_listed_fields_and_never_speech(tmp_path) -> None:
    log = VoiceDiagnosticsLog(
        directory=tmp_path, session_id="sess-1", clock=lambda: 1234.5
    )
    payload = log.record(
        "turn",
        transcript="my private question",
        reply="my private answer",
        audio=b"\x00\x01",
        wake_score=0.874,
        capture_duration_s=1.234,
        capture_peak_rms=900.0,
        capture_ambient_rms=40.0,
        capture_sample_rate=16000,
        capture_channels=1,
        speech_detected=True,
        transcript_category="successful",
        stop_classification="none",
        llm_status="completed",
        tts_status="completed",
    )

    assert payload is not None
    assert payload["ts"] == 1234.5
    assert payload["session_id"] == "sess-1"
    assert payload["wake_score"] == 0.874
    assert payload["speech_detected"] is True
    assert "transcript" not in payload
    assert "reply" not in payload
    assert "audio" not in payload
    assert set(payload) <= SAFE_FIELDS

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert "private" not in raw
    line = json.loads(raw.strip())
    assert line == payload


def test_log_rotates_when_bounded_size_is_reached(tmp_path) -> None:
    log = VoiceDiagnosticsLog(
        directory=tmp_path, session_id="s", max_bytes=1024, clock=lambda: 1.0
    )
    for index in range(100):
        log.record("turn", turn_id=index, total_ms=float(index))
    files = sorted(p.name for p in tmp_path.iterdir())
    assert "voice-diagnostics.jsonl" in files
    assert "voice-diagnostics.jsonl.1" in files
    assert diagnostics_path(tmp_path).stat().st_size <= 2048


def test_loop_turn_record_has_measurements_but_no_transcript(tmp_path) -> None:
    from openjarvis.speech._assistant_loop import AssistantLoop
    from openjarvis.speech._voice_session import TurnTiming

    log = VoiceDiagnosticsLog(
        directory=tmp_path, session_id="sess-loop", clock=lambda: 2000.0
    )
    loop = AssistantLoop(
        manager=SimpleNamespace(),
        listener=SimpleNamespace(),
        supervisor=SimpleNamespace(),
        telemetry=log,
    )
    timing = TurnTiming(
        capture_ms=1500.0,
        stt_ms=420.0,
        tts_ms=800.0,
        total_ms=3100.0,
        capture_heard_speech=True,
        capture_reason="speech-then-silence",
        capture_duration_s=1.7,
        capture_peak_rms=1200.0,
        capture_ambient_rms=35.0,
        capture_sample_rate=16000,
        capture_channels=1,
        capture_source_sample_rate=44100,
        capture_source_channels=4,
        capture_threshold=500.0,
        capture_effective_threshold=90.0,
        transcript_category="successful",
        playback_status="completed",
        transcript="my private question",
    )
    loop._last_stop_classification = "none"  # noqa: SLF001
    loop._record_turn(timing)  # noqa: SLF001

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert "private" not in raw
    record = json.loads(raw.strip())
    assert record["event"] == "turn"
    assert record["ts"] == 2000.0
    assert record["speech_detected"] is True
    assert record["capture_reason"] == "speech-then-silence"
    assert record["capture_duration_s"] == 1.7
    assert record["capture_source_sample_rate"] == 44100
    assert record["capture_source_channels"] == 4
    assert record["capture_effective_threshold"] == 90.0
    assert record["stt_ms"] == 420.0
    assert record["transcript_category"] == "successful"
    assert record["stt_status"] == "completed"
    assert record["llm_status"] == "completed"
    assert record["tts_status"] == "completed"
    assert record["stop_classification"] == "none"
    assert "transcript" not in record


def test_loop_turn_record_classifies_stop_and_failures(tmp_path) -> None:
    from openjarvis.speech._assistant_loop import AssistantLoop
    from openjarvis.speech._voice_session import TurnTiming

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-loop")
    loop = AssistantLoop(
        manager=SimpleNamespace(),
        listener=SimpleNamespace(),
        supervisor=SimpleNamespace(),
        telemetry=log,
    )
    loop._last_stop_classification = "stop"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            transcript="stop",
            transcript_category="successful",
            playback_status="skipped",
        )
    )
    loop._last_stop_classification = "none"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            transcript="",
            transcript_category="error",
            error_stage="stt",
            playback_status="skipped",
        )
    )
    records = [
        json.loads(line)
        for line in diagnostics_path(tmp_path)
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    stop, failed = records
    assert stop["stop_classification"] == "stop"
    assert stop["llm_status"] == "skipped"
    assert failed["transcript_category"] == "error"
    assert failed["stt_status"] == "failed"
    assert failed["error_stage"] == "stt"
    assert failed["llm_status"] == "skipped"


def test_barge_in_stop_over_reply_reports_llm_completed(tmp_path) -> None:
    """Stop/exit over a reply ran the LLM; only a captured control phrase skips it.

    Real diagnostics recorded ``llm_status=skipped`` for interrupted reply
    turns because every ``stop_classification != "none"`` turn was collapsed
    into "control phrase". A barge-in stop/exit arrives after the model ran and
    playback was cut off, so the LLM stage completed.
    """
    from openjarvis.speech._assistant_loop import AssistantLoop
    from openjarvis.speech._voice_session import TurnTiming

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-barge")
    loop = AssistantLoop(
        manager=SimpleNamespace(),
        listener=SimpleNamespace(),
        supervisor=SimpleNamespace(),
        telemetry=log,
    )
    loop._last_stop_classification = "stop"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            transcript="what is the weather",
            transcript_category="successful",
            playback_status="interrupted",
            reply_ms=11312.0,
            prompt_tokens=240,
            llm_ttft_ms=984.0,
            synth_ms=400.0,
            playback_ms=4734.0,
        )
    )
    loop._last_stop_classification = "exit"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            transcript="that's all",
            transcript_category="successful",
            playback_status="interrupted",
            reply_ms=17469.0,
            prompt_tokens=179,
            llm_ttft_ms=3515.0,
            synth_ms=500.0,
            playback_ms=6844.0,
        )
    )
    # Duck-typed responders without metrics still ran when audio was spoken.
    loop._last_stop_classification = "stop"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            transcript="question",
            transcript_category="successful",
            playback_status="interrupted",
        )
    )
    loop._last_stop_classification = "stop"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            transcript="stop",
            transcript_category="successful",
            playback_status="skipped",
        )
    )
    loop._last_stop_classification = "none"  # noqa: SLF001
    records = [
        json.loads(line)
        for line in diagnostics_path(tmp_path)
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    stop_over_reply, exit_over_reply, no_metrics, control = records
    assert stop_over_reply["llm_status"] == "completed"
    assert stop_over_reply["stop_classification"] == "stop"
    assert exit_over_reply["llm_status"] == "completed"
    assert exit_over_reply["stop_classification"] == "exit"
    assert no_metrics["llm_status"] == "completed"
    assert control["llm_status"] == "skipped"


def test_turn_record_persists_stt_boundary_diagnostics_without_text(tmp_path) -> None:
    """Mission 4: STT audio facts are logged; speech text is still refused."""
    from openjarvis.speech._assistant_loop import AssistantLoop
    from openjarvis.speech._voice_session import TurnTiming

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-m4")
    loop = AssistantLoop(
        manager=SimpleNamespace(),
        listener=SimpleNamespace(),
        supervisor=SimpleNamespace(),
        telemetry=log,
    )
    loop._last_stop_classification = "none"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            capture_heard_speech=True,
            capture_reason="speech-then-silence",
            capture_duration_s=1.5,
            capture_peak_rms=800.0,
            capture_ambient_rms=30.0,
            capture_sample_rate=16000,
            capture_channels=1,
            capture_source_sample_rate=44100,
            capture_source_channels=4,
            stt_audio_sample_rate=16000,
            stt_audio_channels=1,
            stt_audio_dtype="int16",
            stt_audio_duration_s=1.012,
            stt_audio_peak=800.0,
            stt_audio_rms=569.0,
            stt_audio_non_silent_s=0.512,
            stt_trim_duration_s=0.488,
            stt_segment_count=2,
            stt_inference_ms=420.0,
            stt_error_category="",
            transcript_category="successful",
            playback_status="completed",
            transcript="my private spoken sentence",
        )
    )

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert "private" not in raw
    record = json.loads(raw.strip())
    assert record["input_sample_rate"] == 44100
    assert record["output_sample_rate"] == 16000
    assert record["stt_audio_sample_rate"] == 16000
    assert record["stt_audio_channels"] == 1
    assert record["stt_audio_dtype"] == "int16"
    assert record["stt_audio_duration_s"] == 1.012
    assert record["stt_audio_peak"] == 800.0
    assert record["stt_audio_rms"] == 569.0
    assert record["stt_audio_non_silent_s"] == 0.512
    assert record["stt_trim_duration_s"] == 0.488
    assert record["stt_segment_count"] == 2
    assert record["stt_inference_ms"] == 420.0
    assert record["stt_error_category"] == ""
    assert "transcript" not in record
    assert set(record) <= SAFE_FIELDS


def test_turn_record_persists_tts_stage_split_and_first_audio_without_text(
    tmp_path,
) -> None:
    """Mission 5: first_audio + synth/playback split are logged; speech is not."""
    from openjarvis.speech._assistant_loop import AssistantLoop
    from openjarvis.speech._voice_session import TurnTiming

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-m5")
    loop = AssistantLoop(
        manager=SimpleNamespace(),
        listener=SimpleNamespace(),
        supervisor=SimpleNamespace(),
        telemetry=log,
    )
    loop._last_stop_classification = "none"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            first_audio_ms=860.0,
            tts_ms=4350.0,
            synth_ms=950.0,
            playback_ms=3400.0,
            tts_error_stage="",
            transcript_category="successful",
            playback_status="completed",
            reply_chars=37,
            transcript="my private answered question",
        )
    )

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert "private" not in raw
    record = json.loads(raw.strip())
    assert record["first_audio_ms"] == 860.0
    assert record["synth_ms"] == 950.0
    assert record["playback_ms"] == 3400.0
    assert record["tts_ms"] == 4350.0
    assert record["tts_error_stage"] == ""
    assert record["tts_status"] == "completed"
    assert record["playback_status"] == "completed"
    assert "transcript" not in record
    assert set(record) <= SAFE_FIELDS


def test_turn_record_persists_tts_error_substage(tmp_path) -> None:
    from openjarvis.speech._assistant_loop import AssistantLoop
    from openjarvis.speech._voice_session import TurnTiming

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-m5-err")
    loop = AssistantLoop(
        manager=SimpleNamespace(),
        listener=SimpleNamespace(),
        supervisor=SimpleNamespace(),
        telemetry=log,
    )
    loop._last_stop_classification = "none"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            error_stage="tts",
            tts_error_stage="synth",
            transcript_category="successful",
            playback_status="failed",
            transcript="my private spoken sentence",
        )
    )

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert "private" not in raw
    record = json.loads(raw.strip())
    assert record["error_stage"] == "tts"
    assert record["tts_error_stage"] == "synth"
    assert record["tts_status"] == "failed"
    assert record["playback_status"] == "failed"
    assert "transcript" not in record


def test_turn_record_persists_empty_reason_without_text(tmp_path) -> None:
    """Empty turns keep their measured cause so capture vs STT is diagnosable."""
    from openjarvis.speech._assistant_loop import AssistantLoop
    from openjarvis.speech._voice_session import TurnTiming

    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-empty")
    loop = AssistantLoop(
        manager=SimpleNamespace(),
        listener=SimpleNamespace(),
        supervisor=SimpleNamespace(),
        telemetry=log,
    )
    loop._last_stop_classification = "none"  # noqa: SLF001
    loop._record_turn(  # noqa: SLF001
        TurnTiming(
            capture_heard_speech=False,
            capture_reason="startup-timeout",
            empty_reason="capture",
            transcript_category="empty",
            playback_status="skipped",
            transcript="private words",
        )
    )

    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert "private" not in raw
    record = json.loads(raw.strip())
    assert record["empty_reason"] == "capture"
    assert record["speech_detected"] is False
    assert record["capture_reason"] == "startup-timeout"
    assert record["transcript_category"] == "empty"
    assert record["stt_status"] == "skipped"
    assert record["llm_status"] == "skipped"
    assert record["tts_status"] == "skipped"
    assert "transcript" not in record
    assert set(record) <= SAFE_FIELDS


def test_barge_hint_and_wake_miss_fields_are_allow_listed(tmp_path) -> None:
    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-new")
    barge = log.record(
        "barge_in",
        barge_stage="match",
        barge_status="stop",
        barge_transcript_hint="stop_over_echo",
        barge_transcript_tokens=4,
        barge_echo_overlap=0.5,
        barge_stop_applied=True,
    )
    miss = log.record("wake_miss", wake_peak_score=0.37)

    assert barge is not None and barge["barge_transcript_hint"] == "stop_over_echo"
    assert barge["barge_transcript_tokens"] == 4
    assert barge["barge_echo_overlap"] == 0.5
    assert barge["barge_stop_applied"] is True
    assert miss is not None and miss["wake_peak_score"] == 0.37
    assert set(barge) <= SAFE_FIELDS
    assert set(miss) <= SAFE_FIELDS


def test_warmup_record_keeps_durations_and_refuses_free_text(tmp_path) -> None:
    log = VoiceDiagnosticsLog(directory=tmp_path, session_id="sess-warm")
    payload = log.record(
        "warmup",
        warmup_stage="llm",
        warmup_status="completed",
        warmup_ms=11234.5,
        transcript="private question",
        prompt="private prompt",
        reply="private reply",
        audio=b"\x00\x01",
    )

    assert payload is not None
    assert payload["event"] == "warmup"
    assert payload["warmup_stage"] == "llm"
    assert payload["warmup_status"] == "completed"
    assert payload["warmup_ms"] == 11234.5
    for forbidden in ("transcript", "prompt", "reply", "audio"):
        assert forbidden not in payload
    assert set(payload) <= SAFE_FIELDS
    raw = diagnostics_path(tmp_path).read_text(encoding="utf-8")
    assert "private" not in raw
