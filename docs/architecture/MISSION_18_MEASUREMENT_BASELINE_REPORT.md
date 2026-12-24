# Mission 18 — Measurement, Performance Baseline and Physical Acceptance Preparation Report

- **Date:** 2026-12-18
- **Scope:** Comprehensive read-only measurement and inspection baseline for
  OpenJarvis on the current host, plus user-operated physical acceptance
  preparation. No production change, configuration change, routing change,
  model placement change, threshold change, device change, install/download,
  service start/stop/restart, microphone/speaker ownership, or Git write.
- **Final verdict: `BASELINE PARTIALLY COMPLETE`**

`BASELINE PARTIALLY COMPLETE` means the read-only host, process, configuration,
repository, production-data, telemetry and action/recovery baseline has been
captured and inspected, and the physical acceptance procedure is prepared. It
does **not** mean performance is measured end to end: no live model benchmark,
no STT/TTS inference, no microphone/speaker test and no fault-injection trial
was run. No Mission 17 open-decision measurement requirement was closed.

Related Mission 18 deliverables:

- `MISSION_18_BENCHMARK_EVIDENCE.md` — raw baseline evidence, provenance,
  historical benchmark separation and script-safety assessment.
- `MISSION_18_OD_MEASUREMENT_MATRIX.md` — OD-01 to OD-41 measurement matrix.
- `MISSION_18_PHYSICAL_ACCEPTANCE_PROTOCOL.md` — staged user-operated
  procedures; not executed.

## 1. Evidence classes and state boundaries

| Class | Meaning in Mission 18 |
|---|---|
| **Measured read-only** | Directly observed on this host during Mission 18 using process/OS/GPU queries, read-only file/state counts, read-only SQLite (`mode=ro&immutable=1`) and Ollama HTTP `GET` only. |
| **Inspected** | Source, tests, configuration and documentation read without execution of the production path. Inspection is not a measurement of runtime behavior. |
| **Historical** | Previously recorded numbers from Mission 9a reports, source docstrings or pre-existing diagnostics. Not produced by Mission 18 and not merged with current claims. |
| **User-operated** | Physical procedure requiring the user's real audio hardware and explicit participation. Prepared only; **not executed**. |
| **Unverified / unavailable** | Not measured or not established. No capability is declared working from inspection or history. |

Mission 17 state carried unchanged into Mission 18: 16 user-approved policies
(A3, A5, B6, C5, C7, D4, D5, D6, D8, E1, E2, E3, E4, E5, F3, F4) out of 44
registered rows; 28 rows not approved; implementation authorization **NOT
GRANTED**; technical readiness **NOT ESTABLISHED**; measurements **INCOMPLETE**;
physical acceptance **NOT VERIFIED**; GATE 0–5 **NOT PASSED**; `[compression]`
remains **OPEN**; Mission 9c documentation is **ABSENT**; the voice loop remains
**YELLOW — NOT READY**; P0 is **not closed**.

## 2. Task A — Repository and Git baseline

Measured read-only at mission start:

- Repository: `C:\Users\i7\AppData\Local\OpenJarvis\src`
- Branch: `main`; HEAD: `debe66644223943788c843e1c5341b3e421c9f10`
- `git status --porcelain=v1`: 582 paths total = 327 modified + 255 untracked;
  0 staged; 0 other; 0 stashes.
- Repository working tree: 95,185 files, 4,329.8 MB (excluding nothing in the
  recursive file measure).
- Python for read-only inspection: `.venv\Scripts\python.exe`, Python 3.12.10.

No delete, reset, revert, clean, checkout, stash or commit was run. Mission 18
added the four new Mission 18 documents under `docs/architecture/` and did not
edit existing tracked files. Final Git comparison against the saved Mission 18
baseline: 586 paths = 582 baseline + 4 added; 0 removed; the added paths are
only the four new untracked Mission 18 documents.

## 3. Task B — Host hardware and OS baseline (measured read-only)

| Item | Measured value | Notes |
|---|---|---|
| CPU | 12th Gen Intel Core i5-12450H; 8 cores, 12 logical processors; max/current clock reported 2000 MHz | Clock fields are OS-reported values, not a sustained-load frequency measurement. |
| CPU utilization sample | 23.1%, 27.1%, 33.6% over three 1-second samples; average 27.9% | Idle-ish host sample; not a workload measurement. |
| RAM | 15.71 GB visible; 4.36 GB free at sample time | 2 x 8 GB DDR4-3200 modules detected. Free RAM varies with background activity. |
| Virtual memory | 31.71 GB total; 13.46 GB free | OS-reported page-file-backed figure. |
| OS | Windows 11 Pro, version 10.0.26300 | No OS/GPU/power setting changed. |
| Disk C | 250.12 GB used, 225.65 GB free | Snapshot only. |
| GPU | NVIDIA GeForce RTX 2050, 4096 MiB total; 0 MiB used, 3962 MiB free; 0% utilization; memory clock 7001 MHz; graphics clock 1170 MHz; 53.22 C; 6.23 W draw; power limit N/A | Idle, no resident model; `nvidia-smi` query only. |

## 4. Task C — Processes and Ollama service state (measured read-only)

- Jarvis/wake listener processes: **0 found** at baseline.
- Ollama processes present: `ollama` (PID 30540, ~30.5 MB working set) and
  `ollama app` (PID 23840, ~21.7 MB). They were already running and were not
  started, stopped, restarted or controlled.
- Ollama version: `0.40.23`.
- `GET /api/ps`: empty model list (**no models resident**).
- `GET /api/tags`: three installed models:
  - `qwen3.5:2b` — 2,683,396,812 bytes
  - `qwen3.5:4b` — 3,324,173,934 bytes (`4.2B`, `Q4_K_M`, `qwen35` family)
  - `qwen3.5:9b` — 6,550,825,550 bytes
- GPU compute apps reported by `nvidia-smi`: none at sample time.
- Model storage: `C:\Users\i7\.ollama\models` = 30 files, 11.70 GB;
  `%LOCALAPPDATA%\Ollama` = 18 files, 1.94 GB.

No model load, generation request, keep-alive request or unload request was
sent.

## 5. Task D — Configuration baseline (inspected read-only)

The active shell has `XDG_DATA_HOME=C:\Users\i7\.freecode\native\data`, so
`load_config()` resolved to
`C:\Users\i7\.freecode\native\data\openjarvis\config.toml`, which does not
exist; it therefore exposed defaults except where environment/path logic
applied. The user's actual persistent file
`C:\Users\i7\.openjarvis\config.toml` exists and differs. Both are recorded
without printing credentials or secrets.

| Setting | Active shell `load_config()` | User file `~/.openjarvis/config.toml` |
|---|---|---|
| Speech backend | `auto` | `faster-whisper` |
| Speech model | `base` | `small.en` |
| Speech language | empty (auto-detect) | `en` |
| Speech device | `auto` | `cpu` |
| Speech compute type | `float16` | `int8` |
| Speech beam size | `1` | `5` |
| Speech hotwords | empty | `Jarvis` |
| Speech VAD filter | `False` | `True` |
| Speech silence threshold | `500` | `500` |
| TTS backend / voice / speed | `kokoro` / `bm_george` / `1.0` (defaults) | unset (defaults apply) |
| Memory enabled | `False` (no XDG config file) | `True` |
| Memory backend | `local` | `local` |
| Memory TTL days / document TTL days | `0.0` / `0.0` | unset (defaults `0.0`) |
| Memory context `top_k` / max tokens | `5` / `2048` | unset (defaults) |
| Compression | enabled `True`, threshold `0.5`, strategy `session_consolidation` | unset (defaults); feature remains **OPEN/unwired** |
| Security | enabled, input/output scanning on, `enforce_tool_confirmation=True`, rate limit 60 rpm / burst 10, local bypass off | mostly unset (defaults apply) |
| Engine default | `ollama` | unset |
| Intelligence model overrides | empty | empty |

The environment/config was not changed. This mismatch matters for future
measurements: a benchmark or diagnostic launched from this shell without an
explicit home/config selection may load different defaults than the user's
persistent `~/.openjarvis` configuration.

### Model placement source profile (inspected, historical source evidence)

`src/openjarvis/engine/offload.py` contains the measured profile
`MEASURED_OFFLOAD = {"qwen3.5:2b": 25, "qwen3.5:4b": 0, "qwen3.5:9b": 20}`.
Its docstring records historical measurements (2B 46.4 tok/s at 3139 MB VRAM;
4B CPU 10.7 tok/s, with `num_gpu=33` slower at 3.4–3.9 tok/s under a capped
memory clock and partial host-resident tensors; 9B 10.4 tok/s at 3759 MB VRAM).
These are source-documented historical values, not Mission 18 measurements.
The profile was read only and not modified.

## 6. Task E — Repository and benchmark asset inventory

Historical/reference documents inspected or located:
`OPENJARVIS_P0_BENCHMARK_REPORT.md`, `three-model-benchmark.md`,
`OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`,
`PHYSICAL_ACCEPTANCE_CHECKLIST.md`, `MISSION_17_OPEN_DECISIONS.md`.

Existing scratch benchmark/calibration assets in
`C:\Users\i7\AppData\Local\Temp\opencode` include `m9a_bench.py`,
`m9a_bench_results.json` (6 historical result records), `p12_bench.py`,
`bench_stt.py`, `bench_tts.py`, `voice_calibrate.py` and several
`accept_voice*.py`/probe scripts. None was executed in Mission 18.

Why `m9a_bench.py` was not run unchanged:

1. It explicitly unloads models between configurations using
   `POST /api/generate` with `keep_alive: 0`, which controls live Ollama model
   residency and is outside Mission 18's read-only boundary.
2. Its configuration list includes `("qwen3.5:4b", 33)`, a non-production
   `num_gpu` value; the current production profile resolves 4B to CPU-only
   `num_gpu=0`.
3. It writes `m9a_bench_results.json`, overwriting the historical scratch
   evidence.

See `MISSION_18_BENCHMARK_EVIDENCE.md` for the full historical benchmark
separation and future safe-measurement proposal.

## 7. Task F — Voice/STT/TTS implementation and telemetry audit

Inspected (not executed):

- `speech/_voice_telemetry.py`: privacy-safe `SAFE_FIELDS` allowlist and JSONL
  diagnostics; no transcript, prompt, reply or audio-buffer field is present.
- `speech/_voice_session.py`: `TurnTiming` carries capture, STT, first-audio,
  TTS, reply, total and cancellation/error-stage fields; extended stage fields
  include capture RMS/threshold/reason/speech-detected, STT audio metrics,
  prompt tokens, LLM TTFT, TTS first chunk, player start and first-audible
  estimate.
- `speech/_voice_pipeline.py`: capture report, guarded microphone capture,
  TTS stage metrics (`synth_ms`, playback split) and player-start marker.
- `speech/_assistant_loop.py`: wake/turn/session telemetry records with
  turn/session IDs.
- `speech/faster_whisper.py`: supports language, beam size, hotwords, VAD
  filter and compute type; returns transcript/language/segments.
- `speech/kokoro_tts.py`: local Kokoro TTS, 24 kHz synthesis, voice IDs and
  warm-up/Speed handling.
- Existing pre-existing diagnostics at
  `C:\Users\i7\.openjarvis\run\voice-diagnostics.jsonl`: 45 events
  (`wake` 6, `turn` 18, `session_end` 6, `session_stop` 6, `warmup` 9),
  timestamps 2026-12-17 19:38:46 to 2026-12-18 12:49:13. Aggregate turn timing
  fields are present (for example `total_ms` on 18 turns, range 5,718–53,093 ms;
  `first_audio_ms` on 13/18 turns, range 0–17,203 ms; `stt_ms` 203–13,844 ms;
  `tts_ms` 0–24,343 ms). These are **pre-existing historical record**, not
  Mission 18 measurements, and not a physical acceptance result.

No voice session, microphone capture, speaker playback, TTS synthesis, STT
transcription or wake-listener process was started or interrupted.

### Language / Uzbek status

The user configuration selects English-only STT (`small.en`, language `en`,
hotwords `Jarvis`). No Uzbek dataset, fixed phrase set, transcript set or
evaluation result was found in the inspected workspace or production state.
Therefore **Uzbek STT support is NOT VERIFIED**; no claim of support or
accuracy is made either way. A separately approved evaluation protocol is
required before any language/model/config change.

## 8. Task G — Memory and production-data baseline (measured read-only)

Two candidate state homes were inspected read-only; no fact text was printed.

| State area | `C:\Users\i7\.openjarvis` | `C:\Users\i7\.freecode\native\data\openjarvis` (active XDG) |
|---|---|---|
| `memory_facts.jsonl` | 16,546 bytes, 58 JSONL lines | absent |
| `memory.db` | 45,056 bytes; `documents` 0, FTS 0, `memory_schema` 1 | 45,056 bytes; `documents` 0, FTS 0, `memory_schema` 1 |
| `history.db` (`operation_receipts`) | 2 rows | 7 rows |
| `audit.db` (`security_events`) | 256 rows | 50 rows |
| `agents.db` | empty table set | all 6 tables have 0 rows |
| `approvals.db` | empty table set | not present |
| `sessions.db` | not inspected/present listing not shown | 16,384 bytes; `channel_sessions` 2 rows |
| `workflow_state.db` | absent | absent |
| `run/` files | `voice-diagnostics.jsonl`, `wake-control.json`, `wake-session.json` | `wake-control.json`, `wake-session.json` |

Fact file aggregate shape (no text): 58 records; kind 57 `fact` / 1 `event`;
status 58 `active`; trust 58 `auto`; source 57 `auto` / 1 `coordinator`;
project all empty; 56 records have a blank id and 2 have distinct non-empty
ids. Document store contains 0 documents in both locations.

Memory/recall observations:

- No retrieval latency instrumentation (`perf_counter`/`monotonic`) was located
  in the inspected `memory/store.py` and `memory/service.py`; no memory
  retrieval benchmark was run.
- Current recall is documented as lexical in Mission 17; no embedding
  dependency or embedding benchmark was found or run.
- The 58 active, `auto`-trust, mostly `auto`-source facts are existing on-disk
  production state. They must not be modified by Mission 18. Their presence
  should be reconciled with the D4 approved policy (explicit approval before
  persistent extraction) in a later explicitly authorized implementation/
  audit, not by silent cleanup.

## 9. Task H — Action runtime, receipts and recovery audit

Inspected:

- `core/execution.py`: `OperationReceipt` records finished tool-call
  operations, verification join key (`verification_receipt_id`), requested
  action and target references; `blocked_receipt` records work that never ran.
  `ExecutionLedger` is a bounded in-memory thread-safe receipt collection
  (limit 4096).
- `core/history.py`: `HistoryStore` SQLite `operation_receipts` table with
  primary key `operation_id`, execution/verification status, payload,
  integrity report and pruning methods. It stores operation receipts; it is not
  a write-ahead ActionRecord transition log.
- `workflow/state.py`: durable workflow run/node state, `recovery_count`,
  idempotent cancellation, `recover_stale_steps`, interrupted/recovery-review
  states and recovery events.
- `orchestration/durable.py` and `orchestration/coordinator.py`: durable
  orchestration run save/load and bounded verification-based recovery of plan
  steps; recovery metadata records whether the tool was actually used.
- `security/confirmation.py`, `security/capabilities.py` and
  `tools/approval_store.py`: confirmation and pending-action infrastructure;
  `pending_actions` is a proactive-action approval store, distinct from the
  proposed E1/E2 ActionRecord/idempotency ledger.
- Existing tests found by filename include
  `tests/workflow/test_workflow_recovery.py`,
  `tests/agents/test_manager_recover.py`,
  `tests/speech/test_recovery_mission7.py`,
  `tests/security/test_confirmation_lifecycle.py`,
  `tests/security/test_enforce_tool_confirmation.py`,
  `tests/security/test_tool_confirmation.py`.

Not located in the inspected source:

- A durable SQLite write-ahead `ActionRecord` with append-only
  `requested -> permission/approval -> claimed -> executing` transitions and
  explicit unknown-after-crash state (E1 policy; implementation not
  authorized).
- A persistent idempotency ledger with unique action identity, pre-execution
  lookup and target-level locking (E2 policy; implementation not authorized).
- Orphan-execution accounting/hard-timeout records and bounded orphan snapshots
  (B4 policy; not approved).
- A unified per-tool cancellation/unknown-outcome representation (B6 mechanics)
  or the F4 audio reopen/disarm/re-arm recovery implementation verified by
  physical or fake-device trials.

Existing workflow recovery and operation receipts are related building blocks
but do not, on inspection, establish those unapproved Mission 17 designs.
No fake-tool or fault-injection trials were run.

## 10. Task I — Bottleneck map

| Layer | Current evidence | Classification |
|---|---|---|
| Host resources at idle | CPU sample avg 27.9%; free RAM 4.36/15.71 GB; GPU idle 0 MiB used, 3962 MiB free, 53.22 C, 6.23 W | **Measured** (idle snapshot only; no model/STT/TTS resident). |
| Model inference throughput/latency | Mission 9a single-sample historical values (e.g. 2B CPU 12.20 tok/s, 2B GPU25 37.20, 4B CPU 8.94, 4B GPU33 33.80, 9B CPU 5.26, 9B GPU20 9.77; cold load 5.72–14.99 s) and source-documented offload figures | **Historical only**; current warm/cold throughput and TTFT **unavailable**. |
| Model placement/swap and memory pressure | 9B cannot fit fully in source docstring; 4B production profile is CPU-only; no models resident now | **Historical/source + idle measurement**; STT+TTS+LLM residency headroom, swap cost and queue behavior **unmeasured**. |
| Voice stage latency | Instrumentation fields present; 18 pre-existing turn records (historical) include wide ranges in `total_ms`, `stt_ms`, `tts_ms`, `first_audio_ms` | **Historical recorded data**; no Mission 18 physical turn; current baseline **unavailable**. |
| STT/TTS quality and latency | Config inspected (CPU int8 small.en, beam 5, VAD on; Kokoro 24 kHz) | **Unmeasured** until user-operated protocol and approved model evaluation. |
| Memory/context growth | 58 active facts, 0 documents; compression config exists but feature OPEN/unwired; no tokenizer/budget benchmark | **Inspected + unmeasured**; compression/context overflow risk remains. |
| Action/reliability recovery | Checkpoint/workflow recovery and receipts exist; no E1/E2/B4/B6/F4 mechanics located; no fault injection | **Inspected; reliability timings and orphan behavior unmeasured.** |
| Physical wake/STT/barge-in/playback | No mic/speaker ownership taken; no physical run | **Unverified / user-operated.** |

Known probable or hypothesis-level contributors (not measured in Mission 18):
co-residency pressure on a 4 GB RTX 2050 and 16 GB RAM when LLM, STT and TTS
run together; TTS synthesis time scaling with reply length; model reload/swap
cost under concurrency; context/token budget growth; repair gaps around
write-ahead action records and unknown crash outcomes. These are hypotheses or
historical/inspection observations, never current measured claims.

## 11. Task J — Mission 17 open-decision measurement coverage

All 41 open decisions remain as recorded in Mission 17. Of these, 19 rows
explicitly require measurements (OD-07, 08, 09, 11, 12, 16, 19, 20, 21, 22, 27,
29, 30, 31, 33, 34, 35, 36, 37), 4 are partial-measurement rows (OD-03, 13,
25, 39) and 18 are structural/policy rows. Mission 18 measured only idle host
capacity/model inventory (relevant context for OD-07/08/30/31/36) and inspected
implementation/data/telemetry (relevant context for several rows). **No OD row
is closed or upgraded to measurement-verified**, and all implementation
authorization remains NOT GRANTED. Per-row detail is in
`MISSION_18_OD_MEASUREMENT_MATRIX.md`.

## 12. Task K — Production, live-service and Git status

- Production source/config/routing/Ollama models/STT/TTS/thresholds/devices/OS/
  GPU/power: **unchanged**.
- Install/download/delete/reset/revert/clean/checkout/stash/commit: **none**.
- Listener/Ollama start/stop/restart and model load/unload: **none**.
- Microphone/speaker ownership or live voice interruption: **none**.
- Ollama was observed running with no resident model; read-only `GET` probes
  only. No Jarvis/wake listener was running.
- Git: Mission 18 baseline 582 paths (327 modified, 255 untracked, 0 staged,
  0 stashes). Mission 18 added only the four new Mission 18 documents under
  `docs/architecture/`; no existing file was edited.

## 13. Task L — Verdict, unresolved items and next step

**Final verdict: `BASELINE PARTIALLY COMPLETE`**

Completed:

- Read-only host/OS/GPU/process/Ollama/repository baseline measured.
- Configuration, memory/data stores, voice telemetry, STT/TTS implementation,
  action/receipt/recovery implementation and historical benchmark assets
  inspected.
- Historical Mission 9a benchmark separated from current evidence and unsafe
  scratch benchmark execution documented.
- Physical acceptance protocol prepared for staged user operation.
- OD-01 to OD-41 measurement matrix completed with no false measurement claims.

Unresolved / not complete:

- Current inference TTFT/throughput, model load/reload/swap cost and
  concurrency 1-vs-2 behavior (OD-07/08/31/36/37) — **unmeasured**; requires a
  separately permitted measurement window and production-offload procedure.
- Tokenizer/context budget, memory retrieval/compression and embedding
  evaluation (OD-09/11/12/38) — **unmeasured**.
- Fault-injection trials for B3/B4/B5/F2/F4/F6/F7 and fake-Ollama class-4
  handling (OD-19/20/21/22/27/28/29/33/34/35) — **unmeasured**.
- 2B/9B quality and physical voice baseline (OD-30/31) — **unmeasured** and
  partly user-operated; 9B interactive use remains blocked; 2B remains
  disabled by default under C5 policy.
- All physical wake/STT/barge-in/playback/STT-candidate checks — **not
  executed**; see `MISSION_18_PHYSICAL_ACCEPTANCE_PROTOCOL.md`.
- Uzbek language behavior — **not verified**; no dataset/result exists.
- Any owner sign-off or implementation authorization — **not granted** by this
  report. Recommendations and protocols here are not approvals.

Recommended next step (not approval): the user runs the prepared physical
protocol on real audio hardware and records numeric/enumerated evidence
privately; then a later explicitly authorized measurement mission runs only
the safe model/context/fault-injection trials with production settings and
frozen evidence provenance. Implementation remains not authorized.
