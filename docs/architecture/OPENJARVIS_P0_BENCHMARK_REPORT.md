# OpenJarvis P0 benchmark and evidence report (Mission 9a)

- **Date:** 2026-12-18
- **Scope:** P0 "Evidence, baseline and instrumentation" prerequisites for the
  Unified Streaming Runtime migration. No architectural migration, no
  production configuration change, no threshold/STT/model/offload change.
- **Overall P0 status: NOT COMPLETE.** Instrumentation, the sequential hardware
  benchmark and the stale-doc corrections are done and tested. The mandatory
  physical measurements (user calibration run, physical voice-turn latency
  baseline, physical wake/STT acceptance) are still unverified. The voice loop
  remains **YELLOW — NOT READY**.

Evidence classes used below: **M-synthetic** (unit tests with fake clock /
backend / audio frames), **M-host** (real Ollama on this laptop, scripted HTTP
client), **P-doc** (earlier measured record in a cited document),
**U** (unmeasured / physical-only).

---

## 1. Privacy-safe latency instrumentation (P0-1, P0-2, P0-3, P0-7)

Implemented as additive, numeric-only fields on the existing allow-listed
telemetry; no text, prompt, transcript, reply or audio buffer has a field.

| Field | Meaning | Clock / source |
|---|---|---|
| `wake_to_confirm_ms` | Wake detection → confirmation ("Yes?") finished | monotonic (`time.monotonic`) |
| `wake_to_capture_ms` | Wake detection → capture window open | monotonic |
| `capture_speech_onset_s` | Capture start → first frame of confirmed speech | audio frame time (from `SilenceTracker`) |
| `capture_speech_end_s` | Capture start → end of last speech frame | audio frame time |
| `capture_trailing_silence_s` | Last speech frame → capture stop decision | audio frame time |
| `prompt_tokens` | Estimated token count of the exact messages sent to the LLM | `estimate_prompt_tokens` (cache-agnostic estimate, not a tokenizer count) |
| `llm_ttft_ms` | LLM request start → first generated token (streaming); full wait on non-streaming fallback | monotonic |
| `tts_first_chunk_ms` | First reply chunk synthesis duration | monotonic |
| `player_start_ms` | Start of first-chunk render → audio player actually started (includes synthesis + player setup) | monotonic + `play_wav(on_started=...)` |
| `first_audible_est_ms` | `first_audio_ms + player_start_ms` — **estimate**; device output buffering is not observable locally | derived |

Where it is recorded:

- `wake_confirm` diagnostics event (only for real wake turns with confirmation;
  not for conversation follow-ups, not when `confirm=False`).
- `turn` diagnostics event, alongside the existing Mission 3–7 fields.
- `TurnTiming.to_dict()` for in-process diagnostics.

Privacy boundary:

- `SAFE_FIELDS` in `speech/_voice_telemetry.py` gained exactly these ten
  numeric fields; `_STRING_FIELDS` unchanged.
- `VoiceDiagnosticsLog.record()` still drops any non-allow-listed key, sanitises
  non-finite numbers, and the new tests assert that passing
  `transcript`/`prompt`/`reply`/`audio` never persists them.
- `ts` remains wall-clock `time.time()`; all new latency durations use
  monotonic or frame-derived clocks.

Regression protection preserved: Mission 3 session lock and telemetry allow-list,
Mission 4 privacy invariant, Mission 5 warm-up/stage metrics, Mission 6 CPU-only
4B profile, Mission 7 recovery. Recovery / loop tests that patch `_run_turn`
with the historical single-argument signature keep working because the wake mark
is carried on the loop instance, not as a new required argument.

### Tests (M-synthetic)

New file `tests/speech/test_mission9a_instrumentation.py` — 12 tests covering:

- allow-list membership + forbidden-text refusal;
- capture onset/endpoint/trailing split and no-speech zero case;
- TTS first-chunk synthesis and player start via injected player and
  `play_wav(on_started=...)`;
- streaming TTFT + prompt-token estimate; non-streaming fallback TTFT;
- wrapper `metrics_source` discovery;
- turn-record persistence without speech text; `wake_confirm` records with and
  without confirmation;
- session-manager assembly of all fields into `TurnTiming`/`to_dict()`.

Result: `12 passed`; full `tests/speech` suite green (see §5).

---

## 2. Sequential hardware benchmark (P0-6)

**Method (M-host).** Ollama 0.40.23 at `127.0.0.1:11434`, RTX 2050 4 GB,
~16 GB RAM. Each configuration was measured one at a time: all models unloaded
(`keep_alive: 0` + `/api/ps` drain), then one cold request
("Name three primary colours.", 64-token budget) and one warm request
("Explain how a refrigerator keeps food cold.", 96-token budget). Per-request
`options`: `num_gpu`, `num_ctx=16384`, `temperature=0.3`, `think=false`.
No config file, model or environment variable was modified; no download
occurred. GPU clocks/temperature/utilization/throttle-reason bitmask were
sampled every ~0.4 s during each configuration.

### Measured results (single sample per configuration, 2026-12-18)

| Model | `num_gpu` | Cold load | Cold TTFT | Warm TTFT | Warm decode tok/s | Warm eval tokens | Prompt tokens (warm) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `qwen3.5:2b` | 0 (CPU) | 5.72 s | 6.31 s | 564 ms | 12.20 | 96 | 31 |
| `qwen3.5:2b` | 25 (production) | 9.71 s | 9.96 s | 197 ms | 37.20 | 96 | 31 |
| `qwen3.5:4b` | 0 (production) | 9.95 s | 11.03 s | 746 ms | 8.94 | 96 | 31 |
| `qwen3.5:4b` | 33 | 9.71 s | 9.92 s | 381 ms | 33.80 | 96 | 31 |
| `qwen3.5:9b` | 0 (CPU) | 14.99 s | 16.36 s | 1.30 s | 5.26 | 96 | 31 |
| `qwen3.5:9b` | 20 (production) | 14.74 s | 15.59 s | 852 ms | 9.77 | 96 | 31 |

(Cold decode tok/s: 12.73 / 40.48 / 9.75 / 35.87 / 5.72 / 11.63 in the same
order; cold outputs were 7–8 tokens for the short "three colours" reply.)

### Host state during the runs

| Configuration | Memory clock min / median | Peak GPU clock | Max temp | Max util | Max power | Throttle bitmask values seen |
|---|---:|---:|---:|---:|---:|---|
| 2B CPU | 5501 / 5501 MHz | 1170 MHz | 59.0 °C | 0 % | 6.9 W | `0x1`, `0x24` |
| 2B GPU 25 | 5501 / 5501 MHz | 1717 MHz | 62.1 °C | 94 % | 29.9 W | `0x1`, `0x24`, `0x424` |
| 4B CPU | 5501 / 5501 MHz | 1170 MHz | 59.0 °C | 0 % | 7.0 W | `0x0`, `0x24` |
| 4B GPU 33 | 5501 / 7001 MHz | 1717 MHz | 62.6 °C | 95 % | 43.1 W | `0x0`, `0x1`, `0x4`, `0x24`, `0x400` |
| 9B CPU | 5501 / 5501 MHz | 1170 MHz | 59.4 °C | 0 % | 6.8 W | `0x0`, `0x24` |
| 9B GPU 20 | 810 / 5501 MHz | 1717 MHz | 61.3 °C | 49 % | 20.3 W | `0x0`, `0x1`, `0x24`, `0x424` |

Interpretation limits: the bitmask includes `0x4` (SW power cap) and `0x20`
(SW thermal slowdown) during the GPU runs, but the 810 MHz memory-clock cap
recorded in the Mission 6 addendum was **not** sustained here (4B GPU median
7001 MHz; the 810 MHz sample for the 9B was an idle-time minimum). These are
single samples per configuration; Phase 13/14 numbers are 3–4-run medians.

### Findings (evidence only — no profile changed)

1. **`qwen3.5:4b` GPU vs CPU contradicts Mission 6 in this session.** Warm
   decode at `num_gpu=33` was 33.80 tok/s vs 8.94 CPU-only (3.8×), whereas the
   Mission 6 addendum recorded 3.4–3.9 GPU vs 10.7 CPU. The GPU state differed
   between sessions, so neither session is the permanent host truth.
   `MEASURED_OFFLOAD["qwen3.5:4b"]` **remains `0`**; changing it requires
   repeat multi-cold-start measurements and explicit approval.
2. **2B GPU 25 remains faster than CPU-only in this session** (37.20 vs 12.20
   tok/s); the 2B CPU-only gap (2.0-67) now has a first measured value.
3. **9B GPU 20 remains faster than CPU-only** (9.77 vs 5.26 tok/s) and fits
   only partially, consistent with its profile.
4. **Cold load dominates cold TTFT** for every configuration (5.7–15.0 s load
   vs 197–1300 ms warm TTFT), reinforcing session stickiness/keep-warm choices.
5. Raw results: `C:\Users\i7\AppData\Local\Temp\opencode\m9a_bench_results.json`
   (scratch, not committed); harness `m9a_bench.py` in the same folder.

---

## 3. Documentation truth (P0-5)

Corrected stale 4B `num_gpu=33` claims while preserving the historical Phase
13/14 records, each now carrying a dated note:

- `docs/architecture/gpu-offload-optimization.md`: Phase 13 sweep/recommendation
  rows marked historical/superseded; current `qwen3.5:4b` row states
  `num_gpu=0`; new "Mission 9a re-measurement (2026-12-18)" addendum records the
  benchmark and the unresolved GPU-state contradiction.
- `docs/architecture/production-routing.md`: `MEASURED_OFFLOAD` block now shows
  `qwen3.5:4b: 0` with a correction note; Phase 14 verification output and
  stickiness text annotated as historical.
- `docs/architecture/phase14-production-verification.md`: placement table,
  throughput notes and acceptance row #1 annotated with the dated correction.
- `docs/architecture/jarvis-performance-architecture.md`: LLM table updated
  with Mission 9a measured rows; hardware section notes the unresolved 4B GPU
  observation; audit risk row records the doc correction as done.
- `src/openjarvis/engine/offload.py` untouched: 2B=25, 4B=0, 9B=20.

---

## 4. Physical calibration and remaining P0 requirements (P0-4, P0-8)

The reproducible procedure is in
[OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md](OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md).
It uses the existing `voice_calibrate.py` (Part 1: 6 wake trials with peak
scores; Part 2: 4 STT phrases with transcripts/timings), changes nothing, and
records results without claiming acceptance.

Still **U** / unverified:

- P0-4: the user's calibration run (wake scores + STT transcripts).
- P0-8: physical voice-turn latency baseline (`wake_to_confirm_ms`,
  capture onset/trailing, `prompt_tokens`, `llm_ttft_ms`, `tts_first_chunk_ms`,
  `player_start_ms`, `first_audible_est_ms`) from a real microphone/speaker
  session; only synthetic-turn population is verified.
- Physical acceptance items 2.0-55 / 2.0-56 (wake repeatability, transcript
  accuracy, audible reply quality, re-wake, startup, long-run).
- Wake endpoint latency (frame → decision) remains a calibration-script
  measurement, not yet a diagnostics field.
- STT candidate comparison (`base` vs `small.en`, beam/vad) and barge-in
  contention.

---

## 5. P0 checklist status

| Item | Requirement | Status | Evidence |
|---|---|---|---|
| P0-1 | Voice first-audio/per-stage/prompt-token instrumentation (2.0-63) | **Implemented, tested (synthetic)**; model name per turn not added (see note) | 10 allow-listed fields; 12 new tests; `tests/speech` green |
| P0-2 | Split capture timing (onset, end, trailing) (2.0-68 part) | **Implemented, tested (synthetic)** | `SilenceTracker`/`CaptureReport` + session assembly; physical sample pending |
| P0-3 | Wake endpoint timing marks | **Partial** — wake→confirm and wake→capture instrumented; frame→decision still in calibration script only | `wake_confirm` event; procedure doc |
| P0-4 | User calibration run | **Pending physical run** | Procedure prepared; no run performed |
| P0-5 | Correct stale offload/routing docs (2.0-66) | **Done** | Dated corrections in 4 docs; `offload.py` untouched |
| P0-6 | Measure 2B CPU and current-state GPU 2B/4B/9B (2.0-67) | **Done for this host session** (single sample each); 4B GPU vs CPU contradiction requires repeat measurement + approval before any profile change | §2 table + raw JSON |
| P0-7 | Telemetry schema assertion + privacy scan test | **Done (unit level)** — assertions in new tests; no raw diagnostics log scan from a physical run yet | `test_mission9a_instrumentation.py` |
| P0-8 | Re-baseline latency table (simulated where physical unavailable) | **Partial** — simulated turn populated and tested; physical turn baseline pending; LLM host baseline measured | §1, §2; physical gaps §4 |

Note on model name: the roadmap's P0-1 parenthetical mentions a per-turn model
name, but adding a new string field would widen the privacy schema; the
Mission 9a implementation deliberately kept telemetry numeric-only. The model
id is already available in session startup diagnostics; a model field requires
an explicit allow-list decision (enumerated/string), not a silent addition — it
is left as a follow-up rather than smuggled in.

**Gate P0:** instrumentation fields are populated on a simulated turn and the
privacy assertions pass; the calibration run and physical confirmation are
still required, so P0 is **not closed** and no P3 latency work should start on
physical claims.

---

## 6. Verification run for this mission

- New Mission 9a tests: `tests/speech/test_mission9a_instrumentation.py` —
  **12 passed**.
- `tests/speech` + `tests/docs` — **1143 passed, 1 skipped** (45.63 s).
- `tests/engine -k offload` — **17 passed** (profile untouched).
- Earlier affected loop/recovery run (`test_assistant_loop.py`,
  `test_half_duplex_handoff.py`, `test_stop_command_exit.py`,
  `test_wake_reliability.py`, `test_wake_pause_resume.py`) — **159 passed**.
- No config file, offload profile, threshold or model was changed; live
  `jarvis serve` and Ollama processes were not stopped or restarted.
