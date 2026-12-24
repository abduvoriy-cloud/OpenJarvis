# JARVIS — Final Voice Audit (Mission 4)

**Date:** 2026-12-17 · **Scope:** the two RED voice components from the prior
audit — STT reliability (live captures sometimes transcribe empty or "Stop.")
and TTS audio integrity / high-pitched squeal. No new features, no cloud
speech, no model swaps, no global audio/privacy/power changes.

**One-line verdict:** the capture-bloat root cause is confirmed and fixed and
the STT/TTS data paths are now measured and hardened; the TTS **playback**
squeal was not reproduced and a full live question→answer→spoken reply turn
was not run, so the voice loop as a whole is **YELLOW**, not GREEN.

---

## 1. Verdict by component

| Component | Status | Basis | Evidence class |
|---|---|---|---|
| Capture termination (stopping soon after speech ends) | **GREEN** | noise-floor EMA + 90-RMS gate; simulated on a real probe WAV (15.7 s → 3.8 s) and one live turn captured in 3.712 s | synthetic + 1 physical-mic turn |
| STT audio handoff (trim, sample rate, dtype, channels, payload) | **GREEN** | trim drops only leading/trailing silence; `_audio_payload` mixes multichannel, zeroes non-finite floats, centres uint8; boundary metrics tested | synthetic / unit |
| STT diagnostics (privacy-safe) | **GREEN** | allow-listed metrics persisted, no transcript or exception text | unit |
| STT transcription of a full spoken question | **YELLOW** | one live word ("Stop") transcribed successfully; the exact empty / "Stop." failures were not reproduced under instrumentation | 1 physical-mic turn |
| TTS synthesis → float/PCM → 24 kHz mono WAV | **GREEN** | sample-rate consistency, clipping/normalisation, channel layout, WAV framing all clean in tree and tests | synthetic / mocked |
| TTS playback integrity / high-pitched squeal | **YELLOW** | never reproduced; playback was **not** exercised in the live turn (stop command skips LLM and TTS) | none (unverified) |
| End-to-end wake → question → spoken answer | **YELLOW** | not run in this audit | none |

Overall: **YELLOW**. No open defect is confirmed in the parts that were
measured; two parts (TTS playback, full live Q&A) remain unverified and must
not be called GREEN.

---

## 2. Confirmed root causes and evidence

### 2.1 Capture bloat (root cause of the unreliable STT captures)

* **Confirmed by measurement:** the adaptive release gate had a fixed 60-RMS
  floor. That floor sat *inside* real room noise (frame median ≈ 58 RMS, bursts
  to ≈ 588), so every burst reset the trailing-silence timer. A 2.4 s question
  became a 19.2 s capture, which both filled the 20 s ceiling and fed Whisper a
  long mostly-noise recording — matching the reported empty / short hallucinated
  transcripts.
* **Fix** (`speech/_silence.py`): EMA noise floor (`_NOISE_FLOOR_ALPHA = 0.1`),
  minimum adaptive gate `_ADAPTIVE_MIN_THRESHOLD = 90.0`, the noise floor is
  updated on every sub-gate frame, and the release gate is never lowered below
  the onset gate. The configured `silence_threshold = 500` stays the ceiling.
* **Evidence:** simulated on the real probe WAV the capture ends at ~3.8 s
  (was 15.7 s); a synthetic room-noise case ends at 2.0 s (was the 20 s
  ceiling); quiet speech continuation is unchanged (still captured).
* **Live confirmation:** wake score 0.67, capture ended in **3.712 s** with
  reason `speech-then-silence`, effective threshold 90.0, ambient RMS 56.4,
  peak RMS 6249.8. The next session counters were `input_gaps=0`,
  `failures=0`, `empty_captures=0`, `empty_transcriptions=0`.

### 2.2 STT payload hardening

* `_audio_payload` (`speech/_voice_pipeline.py`) now mixes multi-channel
  arrays to mono, zeroes non-finite float samples, and centres uint8 on 128.
* Verified by `test_audio_payload_mixes_stereo_and_handles_integer_and_non_finite`
  and `test_audio_payload_flattens_column_audio_and_clips_large_floats`.

### 2.3 STT boundary diagnostics (privacy-safe)

* New `SttAudioMetrics` + `_stt_audio_metrics` measure the exact WAV bytes at
  the STT boundary: sample rate, channels, dtype, duration, peak, RMS,
  non-silent seconds, plus trim duration, inference ms, segment count,
  empty/non-empty category and a fixed error token from `classify_stt_error`.
* No transcript, audio, exception message or path is recorded. Stored in the
  allow-listed telemetry fields via `TurnTiming` and `_record_turn`.

### 2.4 TTS synthesis path — clean

Inspected and tested: no sample-rate inconsistency (Kokoro 24 kHz mono WAV at
speed 1.0), no clipping/normalisation defect, no channel-layout error, no
WAV-framing artifact. `test_kokoro_synthesize_keeps_consistent_24khz_mono_wav`
and the `voice_io` playback-wrapper tests pin this. **Boundary:** this is the
synthesis-to-WAV path only; actual sound-card playback was not tested, so the
squeal is not proven fixed.

---

## 3. Files changed in Mission 4

| File | Change |
|---|---|
| `src/openjarvis/speech/_silence.py` | EMA noise floor + 90-RMS adaptive gate; release gate never below onset gate |
| `src/openjarvis/speech/_voice_pipeline.py` | `SttAudioMetrics`, `_stt_audio_metrics`, instrumented `VoicePipelineStt`, `_audio_payload` hardening |
| `src/openjarvis/speech/_voice_session.py` | `classify_stt_error`, `TurnTiming` STT fields, turn wiring |
| `src/openjarvis/speech/_voice_telemetry.py` | allow-listed fields incl. `input_sample_rate`, `output_sample_rate`, `stt_*` |
| `src/openjarvis/speech/_assistant_loop.py` | `_record_turn` persists the new STT / rate fields |
| `tests/speech/test_silence.py`, `test_voice_pipeline.py`, `test_voice_session.py`, `test_voice_telemetry.py`, `test_voice_io.py`, `test_tts_backends.py` | Mission 4 regression tests (51 new) |

No model, dependency, config default or global Windows setting was changed.
Pre-existing uncommitted speech diffs in the tree were preserved; nothing was
committed, reset or cleaned.

---

## 4. Tests — exact results and evidence classes

Final consolidated run on 2026-12-17:

```
pytest tests/speech tests/cli/test_wake_cmd.py tests/cli/test_chat_cmd.py \
       tests/server/test_speech_routes.py tests/server/test_stream_audio_metadata.py \
       tests/tools/test_audio_tool.py tests/tools/test_text_to_speech.py -q
→ 1220 passed, 1 skipped, 3 warnings in 46.53s
```

| Batch | Passed | Skipped | Failed |
|---|---|---|---|
| `tests/speech` | 1065 | 1 | 0 |
| `tests/cli/test_wake_cmd.py`, `tests/cli/test_chat_cmd.py`, `tests/server/test_speech_routes.py`, `tests/server/test_stream_audio_metadata.py`, `tests/tools/test_audio_tool.py`, `tests/tools/test_text_to_speech.py` | 155 | 0 | 0 |
| **Consolidated voice run** | **1220** | **1** | **0** |

The one skip is legitimate and expected: `tests/speech/test_tts_backends.py:136`
— "kokoro installed (openjarvis[voice]); health() is True" (the test guards the
missing-dependency branch).

Mission 4 at the time of the change: focused suite **270 passed, 1 skipped**
(51 new tests). Coverage added: quiet/normal speech, leading/trailing silence,
short valid speech, empty audio, wrong header sample rate, mono/stereo, float
and int payloads, empty vs successful Whisper output, TTS sample-rate
consistency, clipping/normalisation, and WAV playback-wrapper integrity.

**Evidence classes**

| Class | What was run | Count |
|---|---|---|
| Synthetic / mocked (synthetic PCM and WAV, mocked backends, no audio device) | all 1220 tests above | 1220 passed, 1 skipped |
| Benchmark audio | none in this audit | 0 |
| Loopback (output captured back into input) | none in this audit | 0 |
| Physical microphone | one live `jarvis wake assist --no-keep-awake` turn | 1 turn |

**Category breakdown of the physical turn**

| Measurement | Value |
|---|---|
| Wake score | 0.67 |
| Capture duration | 3.712 s (`speech-then-silence`) |
| Configured threshold / effective gate | 500.0 / 90.0 |
| Ambient RMS / peak RMS | 56.4 / 6249.8 |
| Source | 16 kHz mono, 1 channel |
| STT audio duration / trimmed | 1.024 s / 2.688 s |
| STT WAV | 16 kHz mono int16, peak 20235, RMS 2072 |
| Non-silent speech | 0.64 s |
| Whisper segments / inference | 1 / 1871 ms |
| Transcript category / STT status / error | `successful` / `completed` / `""` |
| Outcome | "Stop" → `stop_classification=stop`, returned to wake standby |
| LLM / TTS / playback | `skipped` / `skipped` / `skipped` |
| Session counters | `input_gaps=0, failures=0, empty_captures=0, empty_transcriptions=0` |

Diagnostics source (privacy-safe, no transcript): `C:\Users\i7\.openjarvis\run\voice-diagnostics.jsonl`.

---

## 5. Remaining limitations (not verified / open)

1. **TTS playback squeal is unresolved as a question.** Synthesis/WAV tests are
   clean, but no audio was played during this audit, so the playback path
   (sound-card/sample-rate negotiation in the output device, concurrent
   playback) has no evidence either way. Keep as YELLOW until one live spoken
   reply is heard/captured.
2. **No live question turn.** The single live turn was "Stop", which by design
   skips LLM and TTS. A full wake → question → answer → spoken reply turn has
   not been measured.
3. **Exact empty-transcript and "Stop." hallucinations were not reproduced**
   under the new instrumentation; the capture-bloat fix removes the suspected
   cause but a longer live question is needed to confirm.
4. **No loopback and no benchmark-audio run** in this audit.
5. **Diagnostics store no audio or text by default** (privacy requirement), so
   the audit relies on synthetic fixtures for the exact waveform checks.
6. The pre-existing `[compression]` unwired item in `JARVIS_DEFECT_REGISTRY.md`
   is unrelated and still OPEN.

---

## 6. Physical acceptance test still required (by a person, mic + speakers)

1. Start `jarvis wake assist --no-keep-awake` and wait until it reports
   listening.
2. Say "Hey Jarvis", then ask one normal-length question (for example "What is
   the capital of France?").
3. Confirm: capture ends a few seconds after you stop speaking (check
   `capture_duration_s`), a transcript is produced (check
   `transcript_category=successful`, `stt_segment_count >= 1`), the reply is
   spoken **without** a high-pitched squeal, and later turns stay normal.
4. Optionally ask a follow-up and then say "Stop" to return to wake standby.
5. Run `jarvis wake stop` to free the microphone.

This closes items 1, 2 and 3 in §5. Until it is done the voice loop stays
YELLOW.

---

## 7. Live acceptance run — 2026-12-17 evening (physical microphone + speakers)

One `jarvis wake assist --no-keep-awake` session (PID 29892, session
`dc1d677c`), one wake, three captured turns, stopped with `jarvis wake stop`
(microphone free). Session counters: `wakes=1`, `turns_completed=2`,
`conversation_turns=1`, `stop_commands=1`, `empty_captures=0`,
`empty_transcriptions=0`, `input_gaps=0`, `failures=0`. Transcripts were never
written to the diagnostics file; the temporary stdout capture was deleted after
the run.

| Step | User did | Diagnostics (privacy-safe) | Result |
|---|---|---|---|
| Wake | "Hey Jarvis" | `wake_score=0.552` | GREEN |
| Q1 | "What is the capital of France?" | capture 4.608 s (`speech-then-silence`, gate 90.0, ambient 33.4, peak 4043.8); STT audio 2.88 s trimmed from 4.608 s (trim 1.728 s), 16 kHz mono int16, peak 11750, RMS 1400, non-silent 2.432 s; STT 2453 ms inference, 1 segment, `transcript_category=successful`; `reply_ms=16297`, `tts_ms=4469`, `playback_status=completed`; `total_ms=23985` | GREEN (heard by user; latency slow) |
| Follow-up | "And what is the capital of Germany?" — **no wake word** | capture 8.192 s (`speech-then-silence`, ambient 15.7, peak 3675); STT audio 6.72 s (trim 1.472 s), non-silent 4.48 s; STT 1640 ms, 1 segment, `successful`; `reply_ms=5750`, `tts_ms=4890`, `playback_status=completed`; `total_ms=16203` | GREEN (follow-up window works) |
| Standby | "Stop talking" | capture 3.520 s, STT 1578 ms, `stop_classification=stop`, `llm_status=skipped`, `tts_status=skipped`, `playback_status=skipped`, `total_ms=5718` | GREEN (returned to wake standby, process alive) |

### 7.1 Latency finding (slow answers)

`reply_ms` is measured from the start of the response stage to the last spoken
chunk, so it includes TTS. Subtracting `tts_ms` gives the time to the first
spoken chunk:

| Turn | Capture | STT | Time to first spoken chunk (reply_ms − tts_ms) | TTS + playback (`tts_ms`) | Total |
|---|---|---|---|---|---|
| Q1 (first request of the session) | 4.608 s | 2.453 s | **≈ 11.83 s** | 4.469 s | 23.985 s |
| Q2 (follow-up) | 8.192 s | 1.639 s | ≈ 0.86 s | 4.890 s | 16.203 s |

Confirmed contributing causes:

1. **LLM cold load on the first reply (~11.8 s).** Startup warms Kokoro and
   runs STT `health()` (`build_assistant_loop` → `_warm_speech`), but nothing
   touches the local engine. Ollama loads `qwen3.5:4b` (3.3 GB) on the first
   chat request. The second turn, same process, reaches first audio in ~0.86 s.
2. **TTS + playback ≈ 4.5–4.9 s for a one-sentence reply**, on every turn.
   `tts_ms` is an aggregate of synthesis and blocking playback; the split
   between synthesis and playback is not instrumented.
3. **Fixed capture tail of 1.5 s** of trailing silence is part of every
   capture (configured behaviour, not a defect).
4. The follow-up capture of 8.192 s had 4.48 s non-silent speech and 3.71 s of
   silence, so user pacing (a pause before speaking) added ~2.1 s on top of
   the 1.5 s tail.

### 7.2 Updated component status after the live run

| Component | Status | Evidence class |
|---|---|---|
| Wake word | **GREEN** | physical (1 wake, score 0.552) |
| Capture | **GREEN** | physical (3 captures, none at ceiling) |
| STT (short questions, both turns) | **GREEN** | physical (2/2 successful, 1 segment each) |
| STT (long questions / other accents / noisy room) | **YELLOW** | still only these 2 utterances |
| LLM answer generation | **GREEN** (correct answers) / **YELLOW** (latency) | physical: correct replies; first-turn cold load 11.8 s |
| Kokoro TTS synthesis | **GREEN** | physical (`tts_status=completed` 2/2) + synthetic tests |
| Playback chain / end-to-end loop | **GREEN** for functioning, **YELLOW** for latency | physical: `playback_status=completed`; audio quality is the user's report, not a logged measurement |
| High-pitched squeal absent | **USER-CONFIRMED** (not auto-verified) | user reported all steps worked; the app logs only `playback_status` |
| Follow-up without wake word | **GREEN** | physical (`conversation_turns=1`) |
| "Stop talking" → standby | **GREEN** | physical (`stop_classification=stop`, LLM/TTS skipped) |
| Session lock / single microphone owner | **GREEN** | physical (`microphone=IN USE by wake-listener`, one session) |

Overall: functionally the voice loop **worked end to end in one live session**.
Not READY yet because latency is clearly poor (first answer ~24 s, follow-up
~16 s) and the fix plan below has not been applied or re-tested.

### 7.3 Proposed root causes and minimal fix plan (not applied)

Ordered by measured impact; each is a separate minimal change and needs a
re-run of the same physical script plus the synthetic suites.

1. **Warm the local LLM at session start** (removes ~11 s from the first
   answer). In `build_assistant_loop`, the `_warm_speech` thread already warms
   TTS and STT off the critical path; add a tiny local-engine warm-up there
   (a 1-token completion through the same `LocalResponder` engine, guarded
   like the other warm-ups, skipped for cloud engines). Boundary: only helps
   the first turn / after Ollama evicts the model; the 30 min keep-alive
   already covers later turns.
2. **Instrument the TTS stage split** before changing it: record
   synthesis-ms and playback-ms separately (two allow-listed numeric fields)
   and the first-audio timestamp, so the 4.5–4.9 s can be attributed to
   synthesis versus blocking `sd.play`.
3. **Only if synthesis dominates:** cache or reuse the warm Kokoro pipeline
   per voice, or start synthesis of the first sentence before playback (check
   whether `speak_chunks` currently synthesizes the whole batch first).
4. **Not proposed:** lowering the 1.5 s trailing-silence window or changing
   `silence_threshold`, STT/TTS models, or the LLM model — these are
   configured user choices and were not the confirmed cause.



## 8. Mission 5 implementation - bounded local LLM warm-up + TTS synthesis/playback split (completed in tree, awaiting second physical acceptance)

Two approved changes only; wake thresholds, capture silence window, models,
voice, Windows audio, launcher, dependencies and TTS pipeline behaviour are
unchanged. Mission 3 session locking and Mission 4 privacy-safe diagnostics
are preserved.

### 8.1 Local LLM warm-up

* New module-level `_warm_local_engine(engine, engine_name, model, *, timeout=120.0)`
  in `speech/_assistant_loop.py`. Returns `(status, elapsed_ms)` with status
  `completed | failed | timeout | skipped`; never raises.
* One synchronous `engine.generate` call (same entry point as the
  non-streaming responder) with a single user message `"hi"`, `temperature=0.0`,
  `max_tokens=1`, the configured model. The result is discarded unread; it is
  never shown, logged, or added to conversation history/memory.
* Cloud engines (`is_cloud`) and non-local engine names are skipped and never
  contacted. An engine without `generate` is skipped.
* Runs on the existing `speech-warm` startup thread, after TTS warm-up and STT
  `health()`. Bounded by a 120 s daemon-thread join: a missing or wedged Ollama
  cannot block startup. Failures are logged at debug with the exception type
  name only.
* Each stage (tts, stt, llm) records a `warmup` telemetry event with
  `warmup_stage`, `warmup_status`, `warmup_ms` - no content.

### 8.2 TTS synthesis/playback split

* `VoicePipelineTts` (`speech/_voice_pipeline.py`) gained `TtsStageMetrics`
  (frozen: `synth_ms`, `playback_ms`, `synth_status`, `playback_status`),
  `reset_metrics()`, `last_metrics`, `last_error_stage` (`"synth"` |
  `"playback"` | `""`), and an injectable `clock` (default `time.monotonic`).
* `_render` times synthesis in its `finally` (failed synthesis included,
  lookahead renders accumulate); `_play` times only the player in its
  `finally` with status `completed | interrupted | failed`. `synth_ms` and
  `playback_ms` can sum to more than wall time because lookahead synthesis
  overlaps playback.
* `VoiceSessionManager.run_turn` (`speech/_voice_session.py`) resets the shim
  after the wake acknowledgement and before the LLM call, reads `last_metrics`
  in the turn epilogue, and on a TTS exception copies `last_error_stage` into
  `tts_error_stage`. Duck-typed TTS without these attributes yields zeros.
* `TurnTiming` gained `synth_ms`, `playback_ms`, `tts_error_stage`
  (serialised in `to_dict()`); `_record_turn` forwards `first_audio_ms`,
  `synth_ms`, `playback_ms`, `tts_error_stage`.
* Telemetry allow-list (`SAFE_FIELDS`) gained `first_audio_ms`, `synth_ms`,
  `playback_ms`, `tts_error_stage`, `warmup_stage`, `warmup_status`,
  `warmup_ms` (string-enum fields: `tts_error_stage`, `warmup_stage`,
  `warmup_status`). Transcripts, prompts, replies and raw audio remain
  impossible to persist.

### 8.3 Files changed (Mission 5)

* `src/openjarvis/speech/_assistant_loop.py`
* `src/openjarvis/speech/_voice_pipeline.py`
* `src/openjarvis/speech/_voice_session.py`
* `src/openjarvis/speech/_voice_telemetry.py`
* `tests/speech/test_llm_warmup.py` (new, 7 tests)
* `tests/speech/test_tts_stage_metrics.py` (new, 5 tests)
* `tests/speech/test_voice_session.py` (+3)
* `tests/speech/test_voice_telemetry.py` (+3)

### 8.4 Tests (synthetic only - no hardware claim)

* Focused (warm-up, stage metrics, telemetry, session, pipeline, assistant
  loop): 183 passed.
* Full `tests/speech`: 1083 passed, 1 skipped.
* Broader relevant suites (wake/chat CLI, speech routes, stream audio
  metadata, audio tool, text-to-speech tool, storage tools, docs, deployment):
  293 passed, 11 skipped.
* No failures.

### 8.5 Real-engine probe (not physical audio)

Against the running local Ollama with `qwen3.5:4b` already loaded,
`_warm_local_engine(OllamaEngine(...), "ollama", "qwen3.5:4b")` returned
`completed` in 407 ms (one token, result discarded). The model was already
loaded, so this is an already-warm request, not a cold-load measurement; cold
load was deliberately not forced by unloading the model. The cold-load
duration will be recorded as `warmup_ms` (`warmup_stage=llm`) on the next
physical startup.

### 8.6 Latency before / after (before = Mission 4 physical run; after = expected from the changes, to be measured)

| Metric | Before (physical, session `dc1d677c`) | After (implementation; physical numbers pending) |
|---|---|---|
| Cold model load | inside Q1: ~11.8 s to first chunk | moved to session startup (`warmup_ms`, llm); not removed |
| Q1 first spoken chunk | ~11.83 s | expected roughly Q2-like (~0.9 s to first LLM chunk + first TTS synth), pending physical run |
| Q2 first spoken chunk | ~0.86 s | unchanged (~0.86 s) |
| TTS + playback per reply | 4.47 s (Q1) / 4.89 s (Q2), unsplit | unchanged; now split into `synth_ms` + `playback_ms` |
| First-audio time | not recorded | `first_audio_ms` now recorded (LLM request start to first chunk) |

Total latency was not eliminated: the model load moves from the first answer
to session startup. TTS/playback optimisations were explicitly out of scope.

### 8.7 Component status

| Component | Status | Evidence class |
|---|---|---|
| Local LLM warm-up wiring / bounds / privacy | **GREEN** | synthetic tests + real-engine (already-loaded) probe |
| LLM first-answer latency improvement | **YELLOW** | expected from design; not yet measured physically |
| TTS synth/playback telemetry | **GREEN** | synthetic tests; real values pending next physical run |
| Wake word, capture, STT, stop command, session lock | **GREEN** (unchanged) | prior physical run |
| TTS synthesis / playback functioning | **GREEN** (synthetic) / **YELLOW** (physical, unchanged) | no TTS pipeline change |
| Voice loop overall | **YELLOW - not READY** | requires another physical acceptance test |

Do not mark the Voice Loop READY based only on automated tests. Remaining
bottlenecks: TTS+playback (~4.5 s per reply, split unknown until next run),
fixed 1.5 s capture tail, user pacing, and STT generalisation beyond two
utterances.

---

## 9. Mission 6 — latency root cause, real-engine probes, physical acceptance pending

**Date:** 2026-12-18 · **Scope:** finish Mission 5's open item (Q1/Q2 latency
measurement), verify the loop end-to-end without hardware, and collect the
physical acceptance evidence for Mission 6 Phase 8.

### 9.1 Measured root cause: `qwen3.5:4b` was being forced onto a throttled GPU

A no-hardware end-to-end probe (real `OllamaEngine` + real `KokoroTTSBackend`,
scripted player) reproduced slow answers on both turns. Ollama's own usage
breakdown showed `load_ms` ≈ 10–20 ms but decode at **~275 ms/token
(3.6 tok/s)** with `num_gpu=33`.

Follow-up measurements against the same Ollama (0.40.23, `llama-server`
runner):

| Setting (warm) | decode | voice Q2 first audio | voice Q2 total |
|---|---|---|---|
| `num_gpu=33`, `num_ctx` 2048–16384 | 3.4–3.9 tok/s | ~4.0 s | ~13.0 s |
| `num_gpu=20` | 4.4 tok/s | not measured end-to-end | — |
| `num_gpu=0` (CPU-only) | **10.7 tok/s** | **2.1 s** | **5.1 s** |

Host evidence: GPU memory clock capped at 810 MHz of 7001 max, `SW Power Cap`
and `SW Thermal Slowdown` active, enforced limit 25 W (default 35 W); Ollama
log repeated `llama-server GPU discovery watchdog timed out` and kept a
~497 MiB `CUDA_Host` model buffer; `/api/ps` showed the model being evicted
between requests. `num_ctx` made no difference.

**Fix applied in tree:** `MEASURED_OFFLOAD["qwen3.5:4b"] = 0` in
`src/openjarvis/engine/offload.py` (evidence recorded in the module
docstring). `JARVIS_NUM_GPU` / `JARVIS_OFFLOAD_PROFILE` still override for a
healthy GPU; 2B (25) and 9B (20) unchanged. Tests updated in
`tests/engine/test_offload_profile.py` and `tests/engine/test_ollama_runtime_options.py`.

### 9.2 Real-model / no-hardware evidence (not physical audio)

* E2E probe after the fix (real Ollama + real Kokoro `bm_george`, scripted
  player): Q1 "capital of France" first audio 4.78 s, total 7.78 s (prefill
  2.36 s, decode 0.62 s, synth 1.27 s, playback 3.00 s); Q2 follow-up first
  audio 2.13 s, total 5.08 s (prefill 0.57 s, decode 0.51 s, synth 1.14 s,
  playback 2.95 s). Both replies correct ("Paris", "Berlin").
* Real startup probe (`jarvis wake assist --no-keep-awake`, session
  `4b3eded06d0a46b0a91dd384d699bb19`): warm-up order tts → stt → llm;
  tts 3797 ms completed, stt 0.0 ms completed (model already loaded by
  `health()`), llm completed with a cold Ollama load; listener reached
  `listening`, mic open owner `wake-listener`; `jarvis wake stop` → stopped,
  mic closed, `end_reason=control stop`, lock removed. No transcripts or
  replies in `voice-diagnostics.jsonl`.
* STT edge probes (Kokoro → faster-whisper `small.en` int8, beam 5): 6/6
  phrases nearly verbatim; quiet −6…−30 dB correct; 15 dB and 6 dB SNR noise
  correct; 40 % truncated → partial text; silence / zero-frame WAV → `""`;
  empty bytes → handled `empty_audio`; forced failure then recovery OK;
  speed 1.15 OK. WAV 24 kHz mono 16-bit, peaks 0.31–0.41, no clipping.
* Test suites: `tests/engine` 712 passed / 25 skipped / 4 deselected;
  `tests/speech` 1083 passed / 1 skipped; broader relevant suites 196 passed.
  No failures.

### 9.3 Phase 8 physical acceptance — NOT YET RUN

The following still needs the user at the machine (cannot be done by the
agent):

1. Start one wake session (`jarvis wake assist`, or the startup launcher after
   sign-in).
2. Say "Hey Jarvis" → ask "What is the capital of France?" → wait for the
   reply → ask "And what is the capital of Germany?" without the wake word →
   wait for the reply → say "Stop talking".
3. Report whether the audio was clear (no squeal / distortion) and whether the
   wake, capture, replies, follow-up and stop all behaved.
4. Repeat once more to confirm re-wake and stop→standby reliability.

Then inspect `C:\Users\i7\.openjarvis\run\voice-diagnostics.jsonl` (new
records: `first_audio_ms`, `synth_ms`, `playback_ms`, `warmup_stage/status/ms`,
TTS statuses, STT boundary metrics, stop/end reason) and confirm still no
transcripts/prompts/replies/raw audio. Complete the 11-point Phase 8 table
after that.

### 9.4 Component status

| Component | Status | Evidence class |
|---|---|---|
| Local LLM offload profile / latency fix | **GREEN** | real Ollama measurements + unit tests |
| Warm-up at startup (tts/stt/llm telemetry) | **GREEN** | real startup probe + synthetic tests |
| End-to-end answer correctness (real model, no audio hardware) | **GREEN** | synthetic-input + real-model probe |
| STT transcription across quiet/noisy/truncated/silence inputs | **GREEN** (synthetic audio) | real-model probes |
| Capture, wake word, stop command, session lock | **YELLOW** | prior physical evidence; post-fix physical run pending |
| TTS playback audio quality | **YELLOW** | never verified by ear |
| Multi-turn physical follow-up, re-wake, stop→standby | **YELLOW** | pending physical run |
| Real sign-in startup, long-run stability | **YELLOW** | pending physical run |
| **Voice loop overall** | **YELLOW — NOT READY** | requires the physical acceptance in §9.3 |


---

## 10. Mission 7 — Voice reliability & recovery (2026-12-18)

Scope: audit the full wake -> capture -> STT -> LLM -> TTS -> playback ->
standby path (session lock, telemetry, timeouts, recovery) and fix justified
recovery gaps without touching the Mission 6 CPU profile, model selection,
offload/performance settings, thresholds, capture settings or launcher.

### 10.1 Audit result — already present and retained (not duplicated)

* **Empty capture / empty STT:** measured separately (`empty_reason`
  `capture` vs `stt`), silent buffers skip STT, turn returns to ARMED and
  telemetry increments `empty_captures` / `empty_transcriptions`.
* **Session lock / duplicate session:** `WakeSessionRuntime` owns an exclusive
  lock file; a second live process gets `WakeSessionExists` and exits with a
  clear message; a dead process's lock is reclaimed; only the owning session
  id may remove the lock; heartbeat thread is joined on `finish`.
* **Duplicate wake:** detector reset boundary + rolling buffer reset tests;
  `offer_frame` ignores frames outside ARMED; listener is closed during a
  turn so a second wake cannot open a second capture.
* **Bounded strikes:** `WakeSupervisor` keeps the same token, restores
  ARMED after a failure below `max_consecutive_failures` (3), then disarms and
  stops; no automatic re-arm.
* **TTS / playback failure:** `VoicePipelineTts` reports `synth` vs
  `playback` sub-stage, releases the half-duplex interlock in `finally`;
  turn records `playback_status=failed`; wake confirmation failure is only a
  warning and the turn continues.
* **Barge-in / stop command:** playback interruption returns to ARMED without
  a failure; spoken stop word / exit phrase / control-channel pause/stop were
  already covered; Ctrl+C during capture releases the microphone and drops the
  token (`abandon`).
* **Mic unavailable / occupied:** listener raises `ListenerUnavailable` with a
  clear reason; guard ownership released by context managers.
* **Privacy:** `voice-diagnostics.jsonl` uses a hard field allow-list (no
  transcript/prompt/reply/raw audio) and `TurnTiming.to_dict()` omits
  `transcript`.

### 10.2 Gaps found and fixed

1. **Whole-turn retry re-recorded audio after STT/LLM/TTS failures**
   (`speech/_wake_supervisor.py`). `TimeoutError`/`OSError` were classified
   transient and the supervisor retried `manager.run_turn`, which re-opened
   capture: after STT timed out, the user's already-captured audio was dropped
   and the assistant silently waited for a second utterance; an LLM timeout
   could ask the engine twice, and a TTS failure could replay after partial
   speech. Retry now applies only when capture itself failed
   (`error_stage == "audio"`); post-capture failures still recover to ARMED
   with the same token and count one bounded strike.
2. **LLM failure after the first streamed sentence was blamed on TTS**
   (`speech/_voice_session.py`). `stage` was set to `"tts"` in `speak_chunks`
   and never restored, so an engine error on a later token was recorded as
   `error_stage=tts` / `tts_failures` instead of `assistant` / LLM failure.
   `stage` is restored to `"assistant"` after a successful chunk and kept
   `"tts"` when synthesis/playback itself raises.
3. **Listener prepare failure and unexpected escapes leaked an armed token for
   non-CLI hosts** (`speech/_assistant_loop.py`). `listener.prepare()`
   raising `ListenerUnavailable` escaped as a generic error; now it is reported
   as a failed listen, disarms cleanly and returns stats. Any unexpected
   `BaseException` escaping `run()` disarms the session before re-raising
   (the CLI finally also disarms).
4. **Failure detail could be persisted into `wake-session.json`**
   (`speech/_wake_runtime.py`). Persisted `last_error` for `failed` /
   `disarmed` events now keeps only the leading reason before any colon, so
   exception text (paths, decoder output, engine replies) does not reach the
   status file; the live console still prints the full message. Also
   `wake_cmd.assist` now wraps `loop.arm()` inside the try/finally that calls
   `runtime.finish` and catches any setup exception to release the lock.

### 10.3 Automated tests added (all simulated hardware)

`tests/speech/test_recovery_mission7.py` (16 tests; fake capture, STT, TTS,
responder and listener; no audio device or model loaded):

* STT timeout recovers without re-capture/retry; repeated timeouts disarm
  after three strikes with one capture each; OSError in STT is not retried.
* LLM timeout and engine failure recover then next turn succeeds.
* LLM failure after first streamed chunk is attributed to `assistant`, not
  `tts`.
* TTS `synth` and `playback` failures recover without re-capture.
* Listener prepare failure stops cleanly and a fresh arm works; occupied
  microphone stops cleanly with guard free; unexpected listener exception
  disarms, drops token and closes listener.
* Confirmation TTS failure does not cost the turn.
* Interruption during response returns to ARMED without failure.
* Three consecutive wakes with a recovered STT failure in the middle.
* Telemetry log omits transcript and exception text; persisted status drops
  exception detail and lock is removed on finish.

### 10.4 Verification (2026-12-18)

* New recovery suite: 16 passed.
* Focused wake/session/loop suites: 237 passed (with the new suite: 238
  passed on re-run after one test assertion fix).
* `tests/speech`: 1099 passed, 1 skipped.
* `tests/engine`: 712 passed, 25 skipped, 4 deselected (unchanged baseline;
  Mission 6 CPU profile untouched).
* `tests/cli/test_wake_cmd.py`: 53 passed.
* Existing `voice-diagnostics.jsonl`: 32 records, no `transcript`, `prompt`,
  `reply_text`, `raw_audio` or `heard` keys; text-free.

### 10.5 Remaining defects / boundaries

* Physical acceptance is still pending: wake score for the user's
  pronunciation (wake needed ~6 attempts in the last live test), transcript
  accuracy for the user's voice, clean audible playback, re-wake, sign-in
  startup, long-run stability. Calibration helper:
  `C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py` (not yet run).
* Control-channel `jarvis wake stop` during the STT/LLM window (after capture
  closed, before TTS starts) stops playback once speaking starts but does not
  pre-empt an in-flight non-streaming generation; capture-stage skip and
  playback interruption work. Recorded as remaining.
* A wedged STT/LLM call still depends on the backend's own timeout/exception;
  no hard wall-clock wrapper thread is imposed (avoids orphaned worker
  threads and double-opened microphones).
* TTS playback squeal (2.0-55), latency pending physical re-test (2.0-56) and
  physical wake/STT mis-recognition remain open.
* **Voice loop overall stays YELLOW — NOT READY** until the physical script is
  run by the user.


## 11. Mission 8 - Performance & architecture audit (2026-12-18)

Scope: audit-only milestone. No source, test, configuration, model selection,
wake threshold, capture setting or Mission 6 offload value was changed; no
model was downloaded. Full document:
`docs/architecture/jarvis-performance-architecture.md`.

### 11.1 Evidence used (existing telemetry first)

* `~/.openjarvis/run/voice-diagnostics.jsonl`: 45 records - 18 `turn` events
  (12 with `llm_status=completed`), 6 `wake`, 6 `session_end`, 6
  `session_stop`, 9 `warmup`. Primary sample: session `336275e9` (10 completed
  turns).
* `~/.openjarvis/telemetry.db`: 367 inference rows (2026-11-28 -> 12-15,
  `qwen3.5:2b` 358, `qwen3.5:9b` 6, `qwen3.5:4b` 3); mix of pre-Mission-6 GPU
  configurations, shown as context only.
* `~/.openjarvis/traces.db`: 111 traces, 764 steps, 125 `tool_call` steps.
* `docs/architecture/three-model-benchmark.md`, `gpu-offload-optimization.md`
  (+ Mission 6 addendum), `production-routing.md`, `speech.md`.
* Read-only in-process measurements taken during the audit: wake detector
  per-frame score cost, memory retrieval via `RequestMemoryProvider`, hardware
  and Ollama state, loaded config, cached model inventory.

### 11.2 Measured latency snapshot

| Stage | Measured | Class |
|---|---|---|
| Wake scoring per 80 ms frame | median 1.72 ms (p90 2.15 ms); 2.1% of frame budget | measured today |
| Wake detector cold load | 17.9 s | measured today |
| Wake word -> detector decision | not instrumented | gap (2.0-68) |
| Capture (mic open -> stop) | median 11.36 s (3.90-19.97 s; 3/10 near 20 s ceiling) | physical |
| STT (faster-whisper `small.en`, CPU) | median 2.36 s (1.61-13.84 s); RTF median 0.45, max 1.29 | physical |
| LLM -> first chunk handed to TTS | median 3.92 s (1.75-17.20 s) | physical |
| First-chunk synthesis | 1.14-1.27 s (probe); ~19 ms/char | real-engine probe |
| First audible (probe) | Q1 4.78 s, Q2 2.13 s (includes synth) | real-engine probe |
| Whole-reply synthesis | median 4.00 s | physical |
| Playback | median 9.55 s | physical |
| Reply stage total | median 21.11 s | physical |
| Turn total | median 36.73 s; shares capture 31% / STT 6% / reply 57% | physical |
| Memory retrieval (`RequestMemoryProvider`, local SQLite, 58 facts, 0 docs) | median 0.6 ms (n=15) | measured today |
| Tools (agent path, traces.db) | calculator/think 0.4 ms; web_search 2.02 s median | existing telemetry |
| Warm-up at session start | TTS 3.0-3.8 s; STT 0 s; LLM 3.5 s warm / 84.2 s cold outlier | physical |

### 11.3 Bottleneck ranking and interpretation

1. Playback (inherent spoken length) and capture wait (user pacing + energy
   gate) dominate the median turn total; neither is a model-speed problem.
2. The LLM first-chunk gap (median 3.9 s, outliers 7.8-17.2 s late in a
   conversation) is the responsiveness target under software control. Voice
   history is bounded by turn count (`history_turns=6`) not tokens, and
   `first_audio_ms` excludes first-chunk synthesis; prompt tokens are not
   recorded (2.0-63, 2.0-64).
3. STT runs serially after capture (2.4 s median, RTF up to 1.29).
4. First-chunk TTS ~1.1-1.3 s on the critical path; later chunks already
   overlap playback.
5. Wake scoring per frame is negligible; cold load and endpoint latency
   remain unmeasured.

### 11.4 Dual-brain finding

Models installed: `qwen3.5:2b` (2.7 GB), `qwen3.5:4b` (3.3 GB),
`qwen3.5:9b` (6.6 GB). Phase 12 evidence: 4B matched 9B on measured hard
categories; 2B failed multi-step/percentage arithmetic; 9B is ~3x slower.
`TieredRouterPolicy` (policy `tiered`) already encodes this, but the voice
path never calls it - `LocalResponder` uses one model chosen at startup
(2.0-62). Measured model-swap cost (Phase 14) is 9.5 s (2B->4B) / 14.5 s
(4B->9B), so any voice tiering must be session-sticky. 2B CPU-only throughput
is unmeasured (2.0-67); the 46.4 tok/s figure is from an unthrottled GPU state
that no longer matches the Mission 6 host evidence.

### 11.5 Voice responsiveness compatibility

Already present and retained: streaming LLM (`iter_tokens` -> `SentenceStream`),
sentence-level TTS with early first chunk (30/90 chars), lookahead synthesis
overlapping playback, early playback, startup warm-up + 30 m keep-alive,
barge-in and stop-word interruption, Mission 7 recovery. Compatible low-risk
additions: history/prompt token budget, deterministic fast intents, session-
pinned tier routing (after measurement), memory retrieval (0.6 ms). Streaming
STT is absent and would need a new adapter + session-state changes - high
complexity, deferred. Control-channel stop during an in-flight non-streaming
LLM remains the Mission 7 residual (2.0-56-era notes).

### 11.6 Hardware verdict

Do not move `qwen3.5:4b` back to the GPU: Mission 6 measured 3.4-3.9 tok/s on
the throttled card vs 10.7 tok/s CPU-only. `MEASURED_OFFLOAD["qwen3.5:4b"]=0`
stays. Any GPU use for a 2B fast tier needs fresh measurement under current
power state. One large model resident at a time (RAM 15.7 GB). No cloud or paid
dependencies.

### 11.7 Proposed modular architecture

Six components (Voice Engine, Fast Brain, Deep Brain, Memory Engine, Action
Engine, Orchestration Engine) mapped onto existing code anchors in
`docs/architecture/jarvis-performance-architecture.md` §8; the Orchestration
Engine is a thin per-turn coordinator keeping the existing `str -> str` +
optional `stream_into` responder contract, session-sticky routing, and all
Mission 3-7 invariants (session lock, half-duplex, privacy-safe telemetry,
allow-listed fields, bounded recovery, local-only voice engine).

### 11.8 Defects / gaps opened by this audit (not fixed here)

`JARVIS_DEFECT_REGISTRY.md` 2.0-62 (voice ignores tiered router), 2.0-63
(first audio / prompt-token / model instrumentation gap), 2.0-64 (history not
token-budgeted; late-session first-chunk outliers), 2.0-65 (memory not wired
into voice), 2.0-66 (docs still list 4B `num_gpu=33`), 2.0-67 (2B CPU / current
GPU throughput unmeasured), 2.0-68 (capture split + wake endpoint latency
uninstrumented).

### 11.9 Non-changes and status

No code, config, threshold, model or offload change; no downloads; no live
session or `jarvis serve` started/stopped. Physical acceptance items from
Mission 6/7 remain outstanding. **Voice loop overall stays YELLOW - NOT READY.**
