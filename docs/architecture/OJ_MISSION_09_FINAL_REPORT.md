# OJ-MISSION-09 — VOICE RELIABILITY & QUALITY — Final Report

**Date:** 2026-12-21
**Workspace:** `C:\Users\i7\AppData\Local\OpenJarvis\src`
**Mission mode:** INVESTIGATE, FIX VERIFIED DEFECTS ONLY, TEST, DOCUMENT
**Status:** Minimal verified fixes implemented and tested at software/simulated-component level. Physical microphone/speaker validation remains pending because the current Python environment lacks the optional voice dependencies.

> **Evidence labels used in this report**
> - **Automated (synthetic)** — pytest with fake audio/STT/TTS/listener/loop or fake device streams; no microphone or speaker.
> - **Real runtime diagnostics** — existing privacy-safe records in `~/.openjarvis/run/wake-session.json` and `~/.openjarvis/run/voice-diagnostics.jsonl` from live session `b53f9a75da8940dea5fae5852f7f1308` (PID 21924).
> - **Physical hardware** — not validated in this environment (see §7).

---

## 1. Mission objective and result

OJ-MISSION-09 required confirming the root causes of seven observed voice issues separately, fixing only verified root causes, adding regression coverage, running voice and invariant tests, and documenting remaining hardware validation.

Two concrete code defects were confirmed and fixed:

1. **Live status counters (issue #5)** — `wake status` updated `response_count` live but left `turns_completed` (and empty/failure counters) at zero until shutdown.
2. **No-speech capture handling and diagnostics (issue #6-adjacent)** — a capture that measured `speech_detected=False` still reached STT when its stop reason was outside the two enumerated cases, and `empty_reason` was dropped from privacy-safe turn diagnostics.

Issues #1, #2, #3, #4 and #7 were classified separately. No speculative playback rewrite, threshold change, model change, routing change, quantization change, offload change or hardware-scheduling change was made.

---

## 2. Root-cause classification and evidence

| # | Observed issue | Classification | Root cause | Fix |
|---|---|---|---|---|
| 1 | “Andijan” heard as “Andy John” / “Andesone” | **Model / configuration** (vocabulary bias; not a code defect) | faster-whisper decodes with the configured `hotwords` hint. The backend forwards the hint and forces `vad_filter=True` when hotwords are set, but the user config only supplies `hotwords = "Jarvis"`. “Andijan” is therefore not biased in decoding. | No code change. Documented the opt-in config change: include the proper noun in `hotwords`. |
| 2 | TTS crackling / noise | **Hardware / environment — unconfirmed** | Not reproduced without a physical speaker; playback path is per-chunk/per-sentence through `VoicePipelineTts` → `play_wav`, and device-boundary behavior cannot be judged by synthetic unit tests. | No audio rewrite without evidence. Documented physical validation requirement. |
| 3 | ~20.8 s first response | **Measurement / expected pipeline cost, not a single code defect** | Persisted `first_response_ms` measures `heard` → playback **completion**, including capture, STT, LLM, TTS and playback. It is not time-to-first-audio. | No model/routing/offload change. Documented decomposition and truthfulness of the metric. |
| 4 | ~28.5 s subsequent response | **Measurement / expected pipeline cost, not a single code defect** | Same completion metric; subsequent turn had longer capture, a 568-token prompt and higher LLM TTFT and TTS/playback time. | No model/routing/offload change. Documented decomposition. |
| 5 | `response_count = 8` with `turns_completed = 0` | **Code defect** (live status publishing bug) | `cli/wake_cmd.py::on_event` published event state but `_publish_stats(runtime, stats)` ran only in the shutdown `finally`. `response_count` was published live by lifecycle metrics, while `turns_completed` and empty/failure counters stayed stale until exit. Turns were not lost. | Publish authoritative absolute loop counters on every event. |
| 6 | Occasional empty transcriptions | **Code/component disagreement + observability gap** (energy gate vs Whisper VAD) | Adaptive energy threshold at its 90-RMS floor admitted low-level non-speech / brief audio with `speech_detected=True`, then Whisper with `vad_filter=True` returned zero segments. Capture-empty skipping only recognized two stop reasons, and `empty_reason` was not persisted. | Any `speech_detected=False` capture now skips STT regardless of stop reason; `empty_reason` is persisted in privacy-safe diagnostics. Threshold defaults unchanged, no speech fabricated. |
| 7 | Conversation reactivation / microphone ownership reliability | **Software/simulated behavior correct; physical validation pending** | Guard is held only while a stream is open; listener releases before a turn; capture owns/releases via context managers; half-duplex interlock blocks capture during playback; repeated cycles reuse the runtime/session. No concrete defect found. | No code change. Added repeated-cycle fake-device ownership coverage; retained existing reactivation tests. |

### 2.1 Issue #1 — exact code path and evidence

- Code path: `speech/faster_whisper.py` forwards `hotwords` to faster-whisper and forces `vad_filter=True` when hotwords are present.
- User config (`C:\Users\i7\.openjarvis\config.toml`): `backend="faster-whisper"`, `model="small.en"`, `language="en"`, `device="cpu"`, `compute_type="int8"`, `beam_size=5`, `vad_filter=true`, `hotwords="Jarvis"`.
- Existing tests already cover opt-in “Andijan” hotwords; the observed miss is consistent with a decoding vocabulary limitation rather than a forwarding bug.
- Optional user-side mitigation (not applied to user config by this mission):
  `hotwords = "Jarvis, Andijan"`.

### 2.2 Issue #2 — exact code path and evidence

- Code path: `speech/_voice_pipeline.py` `VoicePipelineTts.speak_chunks` synthesizes sentence chunks and plays each through the configured player; `speech/voice_io.py::play_wav` handles WAV decoding and output-device playback.
- The current environment lacks `sounddevice`, `soundfile`, `scipy`, `kokoro`, `openwakeword`, `faster_whisper` and `onnxruntime`. Playback WAV-integrity tests fail here only because `soundfile` is missing.
- No crackling reproduction exists in logs or tests; no speculative audio/device rewrite was made.

### 2.3 Issues #3 and #4 — exact code path and evidence

- Code path: `speech/_always_ready.py` measures response latency from `heard` to `playback` completion; `speech/_wake_runtime.py` persists `first_response_ms` / `subsequent_response_ms`; `speech/_voice_session.py` and `speech/_voice_telemetry.py` retain per-stage timings.

Real runtime evidence from `wake-session.json` and `voice-diagnostics.jsonl` (session `b53f9a75da8940dea5fae5852f7f1308`):

| Stage | First response | Subsequent response |
|---|---:|---:|
| Capture | 8.256 s | 11.840 s |
| STT | 2.032 s | 1.969 s |
| Prompt tokens | — | 568 |
| LLM TTFT | 3.375 s | 6.719 s |
| `first_audio_ms` | 5.375 s | 8.453 s |
| TTS total | 14.891 s | 19.454 s |
| Playback | 10.469 s | 12.548 s |
| `first_audible_est_ms` | 8.422 s | — |
| `reply_ms` | 20.360 s | 28.000 s |
| Persisted `first_response_ms` / `subsequent_response_ms` | 20,812.0 ms | 28,453.0 ms |

The persisted values are full heard-to-playback-completion durations. They are not time-to-first-sound, and the stage split shows multiple ordinary contributors (capture, STT, model TTFT, TTS/playback) rather than one code delay.

### 2.4 Issue #5 — exact code path, evidence and fix

- Before: `cli/wake_cmd.py::on_event` called `runtime.apply_event(kind, message)` and printed output, while `_publish_stats(runtime, stats)` ran only in the `finally` block. `runtime.apply_event` increments only event-based counters (`wake` → `wakes`, `stop` → `stop_commands`, `exit` → `exit_commands`); `turns_completed`, empty and failure counters come from `LoopStats`. `AlwaysReadyRuntime` lifecycle metrics published `response_count` live, producing `response_count = 8` with `turns_completed = 0`.
- After: `on_event` calls `_publish_stats(runtime, getattr(loop, "stats", None))` after each event. The published values are absolute counters, so repeated events cannot double-count.
- Regression test: `tests/cli/test_wake_cmd.py::test_assist_publishes_loop_counters_while_still_running` reads the live state mid-run and verifies `wakes`, `turns_completed`, `empty_captures`, `empty_transcriptions` and `failures` update and remain stable across repeated events.

### 2.5 Issue #6 — exact code path, evidence and fix

Real diagnostics evidence (session `b53f9a75da8940dea5fae5852f7f1308`, 16 rows, 11 turn records), empty turns:

| Turn | Capture peak RMS | Ambient RMS | Effective threshold | Threshold | Reason | `speech_detected` | STT duration | STT RMS | STT peak | Segments | STT status |
|---:|---:|---:|---:|---:|---|---|---:|---:|---:|---:|---|
| 1 | 326.05 | 12.22 | 90.0 | 500.0 | speech-then-silence | true | 3.008 s | 224.85 | 1441 | 0 | empty |
| 6 | 1689.49 | 39.06 | 90.0 | 500.0 | speech-then-silence | true | 1.024 s | 597.76 | 6143 | 0 | empty |

- Code path: `speech/_silence.py` adaptive energy gate (floor 90 RMS) → `speech/_voice_session.py` `capture_empty` decision and STT call → `speech/faster_whisper.py` with `vad_filter=True` → `speech/_assistant_loop.py::_record_turn` → `speech/_voice_telemetry.py` allow-list.
- Fix A: `capture_empty = report is not None and capture_heard_speech is False`. Any capture report measuring no speech above threshold skips STT regardless of stop reason, including non-enumerated reasons such as caller-ended. This prevents latent STT cost and hallucinated text; no transcript is fabricated.
- Fix B: `empty_reason` (`"capture"` or `"stt"`) is added to `SAFE_FIELDS` / string fields and persisted by `_record_turn`, distinguishing energy-gate emptiness from STT emptiness without storing speech.
- Not changed: approved `silence_threshold` default (500), adaptive floor (90), model, routing, offload or `vad_filter` defaults. Legacy duplicated `empty_transcripts` / `empty_transcriptions` counters were left intact for compatibility.

### 2.6 Issue #7 — exact code path and evidence

- Code path: `speech/_assistant_loop.py` releases the listener guard before a turn and captures through `GuardedMicrophoneCapture`; `speech/_voice_pipeline.py` holds the process/device guard only while opening/reading/closing the stream; `speech/_always_ready.py` reuses one loop/runtime across wake → conversation → standby cycles; `speech/_wake_runtime.py` persists ownership status.
- Existing coverage verifies guard acquisition/release, repeated cycles leak nothing, repeated wake/conversation/standby cycles reuse one runtime and listener, and full wake/capture/STT/TTS cycles leave ownership free.
- Added coverage: `tests/speech/test_half_duplex_handoff.py::test_repeated_wake_cycles_release_and_reacquire_microphone` verifies two consecutive wake cycles each open and close their own fake stream, the guard is held during each stream and free afterward, and the session returns to `ARMED`.

---

## 3. Exact files changed for OJ-MISSION-09

Source:

- `src/openjarvis/cli/wake_cmd.py` — publish absolute loop counters on every event in `on_event`.
- `src/openjarvis/speech/_voice_session.py` — decide capture-empty from measured `speech_detected` for any stop reason; removed now-unused `StopDecision` import.
- `src/openjarvis/speech/_voice_telemetry.py` — allow-list `empty_reason`.
- `src/openjarvis/speech/_assistant_loop.py` — include `empty_reason` in turn diagnostics.

Tests:

- `tests/cli/test_wake_cmd.py` — live status counter regression test.
- `tests/speech/test_voice_session.py` — silent capture skips STT for any stop reason.
- `tests/speech/test_voice_telemetry.py` — `empty_reason` persisted without transcript text.
- `tests/speech/test_half_duplex_handoff.py` — repeated wake cycles release/reacquire microphone ownership.

Documentation:

- `docs/architecture/speech.md` — live counters, completion-vs-first-audio timing truth, `empty_reason` and no-speech skip behavior, hotwords limitation, playback physical-validation note.
- `docs/architecture/OJ_MISSION_09_FINAL_REPORT.md` — this report.

Not changed / preserved:

- Qwen3.5 4B default model; 2B fast lane disabled/explicit-only; 9B explicit-only.
- Existing CPU/GPU/RAM/VRAM scheduling, streaming/model-residency optimizations.
- Mission 16 security, memory and confirmation invariants.
- Wake/conversation behavior and approved threshold/model/routing/quantization/offload defaults.
- No staging, commit, push, reset, checkout or destructive restore was performed.

---

## 4. Test results (exact)

All commands used:

```powershell
$env:PYTHONPATH="C:\Users\i7\AppData\Local\OpenJarvis\src\src"
$env:PYTHONDONTWRITEBYTECODE="1"
python -B -m pytest ...
```

### 4.1 Mission-targeted focused suite — PASS

Command:

```powershell
python -B -m pytest tests/speech/test_voice_session.py tests/speech/test_voice_telemetry.py tests/cli/test_wake_cmd.py tests/speech/test_half_duplex_handoff.py tests/speech/test_always_ready.py -q
```

**Result: `175 passed, 2 warnings in 23.48s`**

### 4.2 Full speech + wake CLI suite — pre-existing environment failures only

Command:

```powershell
python -B -m pytest tests/speech tests/cli/test_wake_cmd.py -q
```

**Result: `1194 passed, 12 skipped, 5 failed in 45.72s`**

The 5 failures are unchanged environment/pre-existing failures outside this mission’s edits:

| Failing test | Cause |
|---|---|
| `tests/speech/test_device_consistency.py::test_downsampling_suppresses_aliases_above_the_new_nyquist` | `scipy` is not installed; downsampling falls back to linear interpolation, so anti-aliasing assertion fails. |
| `tests/speech/test_tts_backends.py::test_kokoro_synthesize_keeps_consistent_24khz_mono_wav` | `soundfile` is not installed. |
| `tests/speech/test_voice_io.py::test_play_wav_decodes_a_wav_and_preserves_header_rate_and_signal` | `soundfile` is not installed. |
| `tests/speech/test_voice_io.py::test_play_wav_keeps_stereo_channels_intact` | `soundfile` is not installed. |
| `tests/speech/test_wake_word.py::test_module_does_not_import_audio_or_network_libraries` | Pre-existing `_wake_word`/`_silence` import set includes stdlib `array`; not modified by this mission. |

### 4.3 Memory, confirmation and model-routing invariants — PASS

Command:

```powershell
python -B -m pytest tests/memory/test_memory_lifecycle.py tests/memory/test_fact_store.py tests/cli/test_ask_memory_write.py tests/security/test_confirmation_lifecycle.py tests/security/test_enforce_tool_confirmation.py tests/security/test_tool_confirmation.py tests/core/test_intent_routing.py tests/core/test_recommend_model.py -q
```

**Result: `162 passed, 2 warnings in 19.49s`**

### 4.4 Additional observability/security/memory sweep — 167 passed, 1 unrelated failure

Command:

```powershell
python -B -m pytest tests/observability/test_runtime_status.py tests/security/test_confirmation_lifecycle.py tests/security/test_tool_confirmation.py tests/security/test_enforce_tool_confirmation.py tests/memory/test_memory_service.py tests/memory/test_memory_lifecycle.py -q
```

**Result: `167 passed, 1 failed in 5.88s`**

The single failure is `tests/observability/test_runtime_status.py::test_untrusted_fields_are_not_executed_or_followed` (`string_too_long` in runtime-status read validation), unrelated to the Mission 09 changed files.

### 4.5 Blocked test suite

`tests/memory/test_memory_contracts.py` remains blocked in this environment by the missing compiled `openjarvis_rust` extension (as reported in Mission 08).

---

## 5. Evidence boundaries

- **Automated tests:** exercise lifecycle, status persistence, live counters, diagnostics allow-list, capture/STT empty handling, half-duplex interlock, guard ownership and repeated wake cycles with fakes.
- **Simulated audio tests:** fake streams/payloads and fake capture reports; no real microphone.
- **Real microphone tests:** none could be run in this environment; required audio packages are missing.
- **Real speaker tests:** none could be run; crackling and physical audibility remain unverified.
- **Real runtime diagnostics:** existing persisted session data was inspected for issues #3/#4/#6; no new physical session was run.

---

## 6. How to try the fixes

In an environment with voice dependencies installed:

```powershell
$env:PYTHONPATH="C:\Users\i7\AppData\Local\OpenJarvis\src\src"
$env:PYTHONDONTWRITEBYTECODE="1"

python -B -m openjarvis.cli wake assist

# In another terminal while it is running:
python -B -m openjarvis.cli wake status --json
```

Confirm that while a session is still live, `turns_completed`, `empty_captures`, `empty_transcriptions` and `failures` update along with `response_count`, rather than staying at zero until exit.

Inspect latest diagnostics under `~/.openjarvis/run/voice-diagnostics.jsonl`; empty turns now carry `empty_reason` (`capture` or `stt`) without transcript text.

---

## 7. Remaining physical hardware validation

The current Python environment has `numpy` but lacks `sounddevice`, `soundfile`, `scipy`, `kokoro`, `openwakeword`, `faster_whisper` and `onnxruntime`. Ollama is reachable at `127.0.0.1:11434` with `qwen3.5:4b`, `qwen3.5:9b` and `qwen3.5:2b`.

Still required on a real microphone/speaker host:

1. **Issue #1:** Say “Andijan” with and without `hotwords` containing `Andijan`; confirm improved recognition. This is a config/model-vocabulary test, not a code-path fix claim.
2. **Issue #2:** Listen to spoken replies through the real output device, including multi-sentence/chunked replies and device selection; determine whether crackling occurs at chunk boundaries, output device changes, or Kokoro synthesis. Capture audio output if possible before considering any audio-path change.
3. **Issues #3/#4:** Run a real `wake assist` session with physical timings and compare `first_audio_ms` / `first_audible_est_ms` against full reply completion; do not compare only `first_response_ms` when discussing time-to-first-sound. Any latency optimization beyond verified fixes needs fresh measurements and approval before changing models, routing, quantization, offload or scheduling.
4. **Issue #5:** While a session is live, read `wake status --json` mid-conversation and confirm counters advance before shutdown; confirm the final summary matches.
5. **Issue #6:** Exercise quiet-room and normal-speech turns; verify `empty_reason` distinguishes capture-empty from STT-empty. If low-level environmental audio still triggers `speech_detected=True` and Whisper returns zero segments, collect fresh RMS/VAD measurements before changing the adaptive floor or `silence_threshold` defaults (those defaults were intentionally untouched).
6. **Issue #7:** Repeatedly wake, ask, return to standby, and wake again; verify microphone ownership is released after each turn, no second device owner appears, and reactivation works without restarting the process. Also test pause/resume during an in-flight capture and confirm guard release.

---

## 8. Limitations and risks

- **No physical validation in this environment:** missing optional packages prevent real audio/wake/STT/Kokoro playback runs.
- **Playback crackling unconfirmed:** no change was made to playback, per-chunk synthesis or output-device handling because the symptom was not reproduced or measured.
- **Empty transcription trade-off:** skipping STT for `speech_detected=False` reduces wasted recognition and hallucination risk but may drop extremely quiet speech that never crossed the energy gate; threshold tuning remains a measured, approved change, not a speculative patch.
- **Latency unchanged:** the observed response times include legitimate capture, STT, model and TTS/playback work; no approved-default change was made.
- **Working tree state:** all Mission 09 changes are uncommitted alongside pre-existing Mission 08 and earlier uncommitted work, as requested.
