# OJ-MISSION-08 — JARVIS ALWAYS-READY CORE — Final Report

**Date:** 2026-12-20  
**Workspace:** `C:\Users\i7\AppData\Local\OpenJarvis\src`  
**Mission mode:** BUILD, INTEGRATE, TEST, DEMONSTRATE  
**Status:** Implemented and verified at software/simulated-component level; physical audio-hardware verification remains pending because the current Python environment lacks the optional voice dependencies.

> **Evidence labels used in this report**
> - **Automated (synthetic)** — pytest with fake audio/STT/TTS/listener/loop or fake timings; no microphone or speaker.
> - **Real local engine** — actual local Ollama request through `_warm_local_engine`; no audio hardware.
> - **Simulated hardware/components** — real `AlwaysReadyRuntime`, `AssistantLoop`, `VoiceSessionManager` and persisted status code driven with simulated component timings.
> - **Physical hardware** — not validated in this environment (see §7).

---

## 1. Mission objective and result

OJ-MISSION-08 required turning the existing OpenJarvis voice/wake experience into one persistent always-ready runtime: launch once, initialize and warm up once, speak a startup greeting, enter wake standby, handle “Hey Jarvis” conversations with multiple turns, return to standby, reactivate without restarting, expose truthful states, measure timings, and shut down cleanly.

The implementation adds a lifecycle controller over the existing `jarvis wake assist` / `AssistantLoop` / `VoiceSessionManager` / `VoiceRuntimeTts` / Kokoro / `WakeListener` stack. No second daemon or service was created. The runtime is built once per process and reuses the same TTS backend, model, listener and session across conversations.

**Result:** all required lifecycle behavior is implemented and covered by automated tests. Real voice-hardware validation could not be completed on this host because `sounddevice`, `soundfile`, `scipy`, `kokoro`, `openwakeword`, `faster_whisper` and `onnxruntime` are not installed in the current Python environment. The real local Ollama model warm-up path was measured successfully.

---

## 2. Exact files changed for OJ-MISSION-08

These files were added or modified by this mission. They are currently untracked/modified in the working tree; **nothing was staged, committed, or pushed**.

| File | Change |
|---|---|
| `src/openjarvis/speech/_always_ready.py` | **New.** `AlwaysReadyRuntime`, `RuntimeState`, `RuntimeAlreadyStarted`, `DEFAULT_STARTUP_GREETING`; single-start lifecycle, awaited warm-up, greeting, state bridge, latency/reactivation metrics, idempotent shutdown. |
| `src/openjarvis/speech/_assistant_loop.py` | Added `StartupWarmupTracker`, warm-up stage recording/wait/snapshot in `build_assistant_loop`, and `AssistantLoop.wait_for_warmup()`, `warmup_snapshot()`, `greet()`. |
| `src/openjarvis/speech/_wake_runtime.py` | Added lifecycle `runtime_state`, timing fields to `ALLOWED_FIELDS` and persisted state, `runtime_state_for_event()` event mapping, initial `INITIALIZING` and final `SHUTTING_DOWN`. |
| `src/openjarvis/cli/wake_cmd.py` | Integrated `AlwaysReadyRuntime` into `wake assist`; awaited warm-up/greeting before standby; deduplicated state output; startup failure/interrupt cleanup; `wake status` runtime state and startup timing summary. |
| `tests/speech/test_always_ready.py` | **New.** Mission lifecycle, metrics, event mapping, status fields, warm-up tracker, real-loop integration, multi-turn/TTS/listener reuse, repeated wake cycles, shutdown tests. |
| `tests/cli/test_wake_cmd.py` | Added tests for `wake status` runtime/timing output, `wake assist` greeting/state output, and startup-failure cleanup. |

Pre-existing modified/untracked files from earlier missions (including A1/A2/A3/B1 model-selection/offline-voice work and other workspace files) were left untouched. No unrelated file was deleted, reset, restored, or overwritten.

---

## 3. Architecture and capabilities

### 3.1 One runtime around the existing loop

`AlwaysReadyRuntime` is a thin lifecycle controller around a loop factory. In production the factory is `build_assistant_loop`; tests inject a fake loop or a real `AssistantLoop` with fake components.

```text
jarvis wake assist
  └─ AlwaysReadyRuntime(factory=build_assistant_loop)
       ├─ INITIALIZING : build engine / STT / TTS / listener / loop once
       │                 (start background warm-up tracker)
       ├─ await wait_for_warmup(timeout)
       ├─ READY        : warm-up measured/awaited
       ├─ greet(...)   : one-time startup greeting on the built TTS
       │                 (never enters conversation history or LLM)
       └─ STANDBY      : wake standby; microphone not opened yet

explicit arm() + run()
  └─ AssistantLoop.run()
       ├─ wake → LISTENING → TRANSCRIBING → THINKING → SPEAKING
       ├─ multi-turn ConversationWindow without a second wake
       ├─ approved exit/“stop” returns to STANDBY (session stays armed)
       ├─ next “Hey Jarvis” reactivates without restart or re-init
       └─ shutdown() → SHUTTING_DOWN + disarm; idempotent
```

### 3.2 Truthful states

`RuntimeState` defines the mission vocabulary:

`INITIALIZING`, `READY`, `STANDBY`, `LISTENING`, `TRANSCRIBING`, `THINKING`, `SPEAKING`, `ERROR`, `SHUTTING_DOWN`.

- The same vocabulary is persisted as `runtime_state` in the existing wake status file.
- The legacy lowercase `state` field remains for backward compatibility.
- States change only on real lifecycle or loop events, not on timers or decorative animation.
- `wake status` prints `Runtime: <STATE>` and a `Startup:` line with measured startup, warm-up, Kokoro and model values when available.
- `wake assist` prints each state transition once (`  state: <STATE>`) and prints the greeting as `  JARVIS: <greeting>`.

### 3.3 One-time warm-up and startup greeting

- `build_assistant_loop` already warmed Kokoro, STT and the local LLM in a background `speech-warm` thread. The mission adds `StartupWarmupTracker` to record per-stage status and elapsed milliseconds and signal completion from the warm-up thread’s `finally`.
- `AlwaysReadyRuntime.start()` waits on the tracker (bounded timeout, default 150 s) before announcing `READY`. A warm-up timeout/failure is non-fatal but is truthfully reported (`warmup_completed: false`, stage statuses retained).
- `AssistantLoop.greet(text)` speaks through the existing built TTS using `speak_fixed`/`speak`, waits for the existing half-duplex tail so the greeting is not picked up as a wake command, and emits `greeting`, `tts`, `playback`. It never calls the LLM and never enters conversation history. A greeting failure emits a warning and does not prevent standby.
- `DEFAULT_STARTUP_GREETING = "Hello. Jarvis is ready. Say Hey Jarvis when you need me."`

### 3.4 Component reuse and wake ownership

- The factory is called at most once per runtime; a second `start()` raises `RuntimeAlreadyStarted`.
- One `VoicePipelineTts`/Kokoro backend is built once and reused for the greeting and every later reply.
- One `WakeListener` is prepared once per `run()`; the listener is closed once on exit. Follow-up turns use the existing conversation capture path without a second wake listener; repeated wake cycles call the same listener instance.
- The microphone guard/handoff, wake thresholds and `WakeListener` behavior were not changed.
- Conversation turns use the existing `ConversationWindow`; with `stop_ends_session=False` in `wake assist`, an approved spoken “stop”/exit closes the conversation and returns to wake standby instead of killing wake mode.

### 3.5 Startup and shutdown failure behavior

- Factory/build failure: runtime records `ERROR`, stores init/startup timing, re-raises; `wake assist` calls `finish()` so the session lock/status are released and exits non-zero with `cannot start voice mode: ...`.
- `KeyboardInterrupt` during startup: runtime shutdown/finish run; CLI prints `stopped during startup.` and returns cleanly.
- Greeting failure: non-fatal; runtime still enters `STANDBY`.
- Loop run failure: runtime records `ERROR`, re-raises for the CLI summary path.
- `shutdown()` is idempotent: first call enters `SHUTTING_DOWN` and disarms once; subsequent calls are no-ops.

### 3.6 Preserved mission invariants

- **Model/performance architecture preserved:** no change to the Qwen3.5 4B main default, 2B fast-lane-off/explicit-only policy, 9B explicit-only policy, routing/offload/streaming behavior, or wake thresholds.
- **Mission 16 memory/trust invariants preserved:** no changes to memory lifecycle/trust code, no automatic recovery/resume, no confirmation bypass/privilege escalation, provenance/quarantine behavior unchanged, `ttl_days=0.0` behavior unchanged.
- **Status privacy preserved:** new status fields are enumerated state tokens, booleans, counts or durations only. No transcript/prompt/reply/audio field was added. The existing event echo to the local terminal is unchanged; the status file remains privacy-safe.
- **Import safety preserved:** `_always_ready.py` imports only stdlib (`threading`, `time`, `enum`, `typing`) and opens no device.

---

## 4. Measurements

### 4.1 Real local model warm-up (real local engine, no audio hardware)

Measured with `OllamaEngine` against the local Ollama server (`qwen3.5:4b`) using the actual `_warm_local_engine` one-token path:

| Run | Status | Warm-up time | Wall time |
|---|---|---:|---:|
| 1 (cold/unloaded model) | `completed` | **10,625.0 ms** | 10,625.0 ms |
| 2 (warm model) | `completed` | **157.0 ms** | 157.0 ms |

This confirms why the mission awaits the one-time warm-up before greeting/standby: the first real turn should not pay a ~10.6 s cold model load after the user speaks.

### 4.2 Before vs after

**Before (documented baseline from `docs/architecture/jarvis-performance-architecture.md` and pre-mission code):**

- Warm-up ran in a background `speech-warm` thread and was not awaited by the voice CLI; there was no startup greeting and no `READY`/`STANDBY` lifecycle vocabulary.
- Status reported legacy stages (`starting`, `listening`, `speaking`, etc.) without explicit always-ready states or startup/response timing summary.
- Documented baseline voice timings on the target host (physical/real-model evidence in that document, not re-measured here):
  - Kokoro TTS stage warm-up: 3.03–3.80 s.
  - LLM warm-up: 3.52–3.66 s warm; ~11.8 s cold cited in code; one 84.2 s cold outlier recorded.
  - Mission 6 real-model e2e first audio: 4.78 s; follow-up first audio: 2.13 s.
  - Wake detector cold load: 17.9 s at startup.

**After (implemented instrumentation + software-level demonstration):**

| Measurement | Value | Evidence |
|---|---:|---|
| Component build / factory (`init_ms`) | 250 ms simulated | Simulated hardware/components |
| One-time warm-up (`warmup_ms`) | 2,250 ms simulated | Simulated; stages = Kokoro 700 ms, STT 50 ms, model 1,500 ms |
| Startup through greeting + standby (`startup_ms`) | 3,500 ms simulated (includes 1,000 ms greeting) | Simulated; measured by runtime clock |
| First response (`first_response_ms`, from `heard` to `playback completed`) | 4,180 ms simulated | Simulated |
| Subsequent response (`subsequent_response_ms`) | 1,900 ms simulated | Simulated |
| Standby reactivation (`reactivation_latencies_ms`) | 800 ms and 1,500 ms simulated | Simulated; two wake cycles |
| Real local model warm-up | 10,625 ms cold / 157 ms warm | **Real local Ollama** |
| TTS/Kokoro, STT, audio greeting, audible reply, physical reactivation | Not re-measured | **Physical hardware unavailable in this environment** |

The simulated timings above validate the *measurement plumbing and lifecycle order* only; they are not claims about physical Kokoro/STT/hardware latency on this run. The real local Ollama measurement is the only real-component timing captured in this environment.

**Trade-off introduced:** because startup now awaits warm-up before greeting/standby, time-to-standby can be longer than the previous background warm-up behavior (bounded by the warm-up timeout). The benefit is truthful readiness and avoiding a cold model/Kokoro load on the first user question. Physical measurement of this trade-off remains a user verification item.

**Metric definitions implemented:**
- `init_ms`: time inside the loop factory.
- `tts_init_ms`, `stt_init_ms`, `model_init_ms`: the respective warm-up stage durations reported by the loop tracker.
- `warmup_ms`: elapsed time waiting for the tracker.
- `startup_ms`: total from `start()` start through greeting and entering standby.
- `first_response_ms`: elapsed from the first conversation `heard` event to `playback completed`; greeting playback is explicitly excluded.
- `subsequent_response_ms`: most recent later conversation response duration; all durations are also kept in `response_latencies_ms`.
- `standby_reactivation_ms`: most recent elapsed time from entering standby to the next `wake`; all samples are kept in `reactivation_latencies_ms`.
- `response_count`, `greeting_spoken`, `warmup_completed`: truthful completion/count flags.

---

## 5. Test results (exact)

All commands were run with `PYTHONDONTWRITEBYTECODE=1`, `PYTHONPATH=C:\Users\i7\AppData\Local\OpenJarvis\src\src`, and `python -B -m pytest` so imports resolve to the current workspace rather than the pre-existing editable install elsewhere.

### 5.1 Mission-targeted suite — PASS

Command:

```powershell
$env:PYTHONPATH="C:\Users\i7\AppData\Local\OpenJarvis\src\src"
python -B -m pytest tests/speech/test_always_ready.py tests/speech/test_wake_runtime.py tests/speech/test_llm_warmup.py tests/cli/test_wake_cmd.py -q
```

**Result: `96 passed, 2 warnings in 22.81s`**

Covers: lifecycle state order; awaited warm-up before greeting; greeting non-fatal failure; single-start guard; factory failure `ERROR`; warm-up timeout/failure handling; shutdown idempotence/disarm; truthful event-to-state mapping; response/reactivation metrics; persisted `runtime_state` and timing fields; privacy rejection of extra fields; `StartupWarmupTracker`; real `AssistantLoop` multi-turn conversation reusing one TTS and one listener; repeated wake→conversation→standby cycles without restart; CLI status/assist output and startup-failure cleanup.

### 5.2 Focused voice regression suite — PASS

Command:

```powershell
python -B -m pytest tests/speech/test_always_ready.py tests/speech/test_wake_runtime.py tests/speech/test_llm_warmup.py tests/cli/test_wake_cmd.py tests/speech/test_voice_reply_loop.py tests/speech/test_stop_command_exit.py tests/speech/test_voice_session.py -q
```

**Result: `200 passed, 2 warnings in 23.71s`**

### 5.3 Memory, confirmation and model-routing invariant tests — PASS

Command:

```powershell
python -B -m pytest tests/memory/test_memory_lifecycle.py tests/memory/test_fact_store.py tests/cli/test_ask_memory_write.py tests/security/test_confirmation_lifecycle.py tests/security/test_enforce_tool_confirmation.py tests/security/test_tool_confirmation.py tests/core/test_intent_routing.py tests/core/test_recommend_model.py -q
```

**Result: `162 passed, 2 warnings in 16.84s`**

### 5.4 Broader speech + wake CLI sweep — pre-existing environment failures only

Command:

```powershell
python -B -m pytest tests/speech tests/cli/test_wake_cmd.py -q
```

**Result: `1188 passed, 12 skipped, 5 failed in 41.59s`**

The 5 failures are outside this mission’s changed files and are environment/pre-existing issues:

| Failing test | Cause |
|---|---|
| `tests/speech/test_device_consistency.py::test_downsampling_suppresses_aliases_above_the_new_nyquist` | `scipy` is not installed; `_to_pipeline_format` falls back to linear interpolation, so the anti-aliasing assertion fails. |
| `tests/speech/test_tts_backends.py::test_kokoro_synthesize_keeps_consistent_24khz_mono_wav` | `soundfile` is not installed (`ModuleNotFoundError: No module named 'soundfile'`). |
| `tests/speech/test_voice_io.py::test_play_wav_decodes_a_wav_and_preserves_header_rate_and_signal` | `soundfile` is not installed. |
| `tests/speech/test_voice_io.py::test_play_wav_keeps_stereo_channels_intact` | `soundfile` is not installed. |
| `tests/speech/test_wake_word.py::test_module_does_not_import_audio_or_network_libraries` | Pre-existing untracked `_wake_word`/`_silence` module set adds stdlib `array`; not modified by this mission. |

An additional attempted run including `tests/memory/test_memory_contracts.py` reported `9 failed, 162 passed` in that combined set; all 9 failures were `ModuleNotFoundError: No module named 'openjarvis_rust'` in the missing compiled Rust extension. The 162 non-Rust-extension tests in that combined run passed (same invariant coverage as §5.3).

The only warnings were the environment’s existing pytest cache/temp-directory permission notices.

---

## 6. Software-level demonstration transcript

The demonstration drives the real `AlwaysReadyRuntime`, real `AssistantLoop`, real `VoiceSessionManager`, real `ConversationWindow`, real `WakeSessionRuntime` status file and real TTS/listener interfaces, with **simulated component timings** injected through a fake clock/TTS/STT/audio/listener. It is not a physical microphone/speaker run.

```text
=== OJ-MISSION-08 software-level demonstration (simulated audio/STT/TTS/model timings) ===
Launch: jarvis wake assist (demo invokes AlwaysReadyRuntime with the same wiring)
  state: INITIALIZING
  [warm-up] tts 700 ms, stt 50 ms, llm 1500 ms (simulated)
  state: READY
  state: SPEAKING
  state: STANDBY
  [standby] waiting for 'Hey Jarvis'
  state: LISTENING
  state: TRANSCRIBING
  state: THINKING
  state: SPEAKING
  state: LISTENING
  state: TRANSCRIBING
  state: THINKING
  state: SPEAKING
  state: STANDBY
  [standby] waiting for 'Hey Jarvis'
  state: LISTENING
  state: TRANSCRIBING
  state: THINKING
  state: SPEAKING
  state: LISTENING
  state: TRANSCRIBING
  state: THINKING
  state: STANDBY
  [standby] waiting for 'Hey Jarvis'
  state: SHUTTING_DOWN

=== dialogue/event transcript ===
  event greeting: Hello. Jarvis is ready. Say Hey Jarvis when you need me.
  event playback: completed
  event wake: score 0.960
  event heard: What is the capital of France?
  event response: response generated
  event playback: completed
  event conversation: up to 1 turns; say 'stop', 'goodbye' or 'that's all' to end
  event heard: And its river?
  event response: response generated
  event playback: completed
  event standby: turn limit
  event wake: score 0.960
  event heard: Thank you
  event response: response generated
  event playback: completed
  event conversation: up to 1 turns; say 'stop', 'goodbye' or 'that's all' to end
  event heard: That's all.
  event standby: exit
  event stopped: listener closed

=== responses spoken ===
  greeting: Hello. Jarvis is ready. Say Hey Jarvis when you need me.
  reply: Simulated answer to: What is the capital of France?
  reply: Simulated answer to: And its river?
  reply: Simulated answer to: Thank you

=== measured runtime metrics (simulated component delays, real lifecycle measurement) ===
{
  "first_response_ms": 4180.0,
  "greeting_spoken": true,
  "init_ms": 250.0,
  "model_init_ms": 1500.0,
  "reactivation_latencies_ms": [800.0, 1500.0],
  "response_count": 3,
  "response_latencies_ms": [4180.0, 1900.0, 1900.0],
  "standby_reactivation_ms": 1500.0,
  "startup_ms": 3500.0,
  "stt_init_ms": 50.0,
  "subsequent_response_ms": 1900.0,
  "tts_init_ms": 700.0,
  "warmup_completed": true,
  "warmup_ms": 2250.0
}

=== persisted status snapshot (privacy-safe fields at shutdown) ===
{
  "first_response_ms": 4180.0,
  "greeting_spoken": true,
  "init_ms": 250.0,
  "model_init_ms": 1500.0,
  "response_count": 3,
  "runtime_state": "SHUTTING_DOWN",
  "standby_reactivation_ms": 1500.0,
  "startup_ms": 3500.0,
  "state": "stopped",
  "stt_init_ms": 50.0,
  "subsequent_response_ms": 1900.0,
  "tts_init_ms": 700.0,
  "warmup_completed": true,
  "warmup_ms": 2250.0
}
```

This transcript shows: one startup greeting; first wake with a multi-turn conversation; return to standby; second wake without restart; approved “That’s all.” exit back to standby; clean shutdown; one TTS instance reused for greeting and all three replies; timing metrics recorded with the greeting excluded from response counts.

---

## 7. Real hardware validation

### 7.1 What was actually checked on this host

Environment probe in the current Python environment:

```text
numpy: available
scipy: missing
soundfile: missing
sounddevice: missing
kokoro: missing
openwakeword: missing
faster_whisper: missing
onnxruntime: missing

Ollama: reachable at 127.0.0.1:11434
Models reported: qwen3.5:4b, qwen3.5:9b, qwen3.5:2b

jarvis wake status --json:
  enabled: false
  runtime_state: "DISABLED"
  recognition_available: false
  detector_reason: "model file present but the openwakeword package is not installed; recognition is unavailable"
  microphone_owned: false
```

Real local Ollama warm-up through `_warm_local_engine` succeeded twice: 10,625.0 ms cold and 157.0 ms warm (see §4.1).

### 7.2 What was NOT validated on hardware

The following were **not** run because the required packages/audio stack are missing in this environment, and no claim is made that they passed physically:

- Physical microphone capture and wake-word detection (“Hey Jarvis”).
- Physical speaker playback/audibility of the startup greeting.
- Real Kokoro TTS initialization, synthesis and reuse across real replies.
- Real faster-whisper transcription.
- Physical standby reactivation and spoken stop/goodbye interaction.
- Real wall-clock startup/Kokoro/text-to-speech/first-response timings.

### 7.3 Remaining user verification steps

1. In an environment with the project’s voice dependencies installed (including `sounddevice`, `numpy`, `soundfile`, `scipy`, `kokoro`, `openwakeword`, `faster_whisper`, `onnxruntime`) and a working microphone/speaker, launch the runtime using the commands in §8.
2. Wait for `READY`, hear the startup greeting, and confirm the terminal reaches `STANDBY`.
3. Say “Hey Jarvis”, ask a question, then ask a follow-up without repeating the wake phrase; confirm both answers are spoken.
4. Say “That’s all”, “goodbye”, or “stop”; confirm it returns to standby without exiting voice mode. Say “Hey Jarvis” again and confirm reactivation without restarting.
5. From a second terminal run `wake status --json` while active to verify `runtime_state` and measured timing fields; then stop with Ctrl+C or `jarvis wake stop` and confirm clean `SHUTTING_DOWN` and released microphone ownership.
6. Compare physical startup/Kokoro/first-response timings with the documented baseline and record any host-specific variance.

---

## 8. Exact launch and use commands

From the current workspace with the workspace package on `PYTHONPATH`:

```powershell
$env:PYTHONPATH="C:\Users\i7\AppData\Local\OpenJarvis\src\src"
$env:PYTHONDONTWRITEBYTECODE="1"

# Launch the persistent always-ready runtime
python -B -m openjarvis.cli wake assist

# In another terminal: inspect truthful state and startup timings
python -B -m openjarvis.cli wake status
python -B -m openjarvis.cli wake status --json

# Optional controls while running
python -B -m openjarvis.cli wake pause
python -B -m openjarvis.cli wake resume
python -B -m openjarvis.cli wake stop
```

If the package is installed with its console entry point, the equivalent commands are:

```powershell
jarvis wake assist
jarvis wake status
jarvis wake status --json
jarvis wake pause
jarvis wake resume
jarvis wake stop
```

Usage while running:

1. Launch once and wait for the greeting and `STANDBY`.
2. Say “Hey Jarvis” or “Jarvis”.
3. Ask multiple questions in the opened conversation; follow-ups do not need a second wake word.
4. Say “That’s all” / “goodbye” / “stop” to return to wake standby (voice mode stays on).
5. Say “Hey Jarvis” again to reactivate without restarting.
6. End voice mode with Ctrl+C or `wake stop`; the runtime enters `SHUTTING_DOWN` and disarms cleanly.

---

## 9. Limitations and risks

- **No physical voice validation in this environment:** missing optional packages prevent real audio/wake/STT/TTS execution; only the real local Ollama warm-up path could be exercised with real components.
- **Simulated timing demo:** startup/response/reactivation numbers in §4.2 and §6 come from injected component delays; they validate lifecycle measurement and ordering, not physical performance.
- **Awaited warm-up trade-off:** time-to-standby now includes warm-up wait before the greeting; it is bounded (150 s default, configurable in `AlwaysReadyRuntime`) and reports timeout/failure truthfully, but physical standby latency still needs measurement.
- **Greeting is a fixed phrase:** the runtime speaks one default greeting and does not personalize or store greeting text.
- **Status lifecycle is event-driven:** a session that is force-killed may leave `runtime_state` at its last persisted value until the existing stale-session handling treats it as non-live; this mission did not add a new recovery mechanism or automatic re-arm.
- **Broader test sweep failures:** five speech tests fail in this environment due to missing `scipy`/`soundfile` and one pre-existing import-set assertion; memory contract tests needing compiled `openjarvis_rust` also fail in this environment. None are in files changed by OJ-MISSION-08.
- **No staging/commit:** all mission changes remain in the working tree as requested.
