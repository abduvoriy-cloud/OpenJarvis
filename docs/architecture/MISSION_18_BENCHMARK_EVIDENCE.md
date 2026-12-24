# Mission 18 — Benchmark Evidence and Provenance Record

- **Date:** 2026-12-18
- **Scope:** Evidence record for the Mission 18 read-only performance/resource
  baseline. No production change, model load/unload, benchmark execution,
  listener/Ollama start/stop, audio ownership or config update.
- **Verdict context:** Mission 18 final verdict is `BASELINE PARTIALLY COMPLETE`.
  This file records measured read-only host values, inspected/historical
  assets, and explicitly unmeasured gaps; it does not claim a current inference
  or voice performance baseline.

## 1. Evidence provenance classes

| Class | Source in Mission 18 | Allowed use |
|---|---|---|
| **M-host (Mission 18 read-only)** | Direct OS/PowerShell/`nvidia-smi` queries, `GET /api/ps` and `GET /api/tags`, Git read commands, read-only file/state counts, SQLite `mode=ro&immutable=1`, Python `load_config()`/TOML read-only inspection. | Current host state on 2026-12-18 only; not a loaded-workload benchmark. |
| **H-doc (historical)** | `docs/architecture/OPENJARVIS_P0_BENCHMARK_REPORT.md` (Mission 9a), `three-model-benchmark.md`, source docstrings (`engine/offload.py`), pre-existing diagnostics. | Historical evidence only; must not be merged with M-host or presented as current. |
| **I (inspected)** | Source/tests/scripts/config/docs read without executing the production path. | Audit context; not runtime measurement. |
| **U (unavailable/unmeasured)** | Not executed due to read-only/no-service-control/no-physical-test boundary. | Must stay unverified. |

## 2. Read-only operations actually performed

No `POST` request was sent to Ollama or any OpenJarvis service; no script in
the scratch benchmark directory was executed; no microphone/speaker API was
opened; no model was loaded or unloaded; no config/environment variable was
changed.

Performed read-only probes:

- `git branch --show-current`, `git rev-parse HEAD`, `git status
  --porcelain=v1`, `git stash list`; saved initial status to a temp baseline
  file.
- PowerShell `Get-CimInstance` for CPU, OS, physical memory modules; `Get-
  PSDrive C`; `Get-Process` for relevant processes; `Get-Counter` three 1 s
  CPU samples; `Get-ChildItem` recursive file/size counts; `Get-Command`/
  `--version` for Ollama; `nvidia-smi` GPU query and compute-app query.
- HTTP `GET http://127.0.0.1:11434/api/ps` and `/api/tags`.
- Python 3.12.10 from `.venv`: `load_config()` value inspection and read-only
  `tomllib` parse of `C:\Users\i7\.openjarvis\config.toml` (no secrets
  printed); read-only SQLite `sqlite3` connection with URI
  `mode=ro&immutable=1` for table row counts; JSONL aggregate counts over
  memory facts and existing voice diagnostics (no fact text, transcript,
  prompt, reply or audio printed).

## 3. Measured host baseline (M-host, 2026-12-18)

### 3.1 Hardware, OS, disk

| Measurement | Value |
|---|---|
| CPU | 12th Gen Intel Core i5-12450H; 8 cores, 12 logical processors; max/current clock reported 2000 MHz |
| CPU utilization (3 x 1 s samples) | 23.1%, 27.1%, 33.6%; average 27.9% |
| RAM visible / free at sample | 15.71 GB / 4.36 GB |
| RAM modules | 2 x 8 GB DDR4-3200 (Kingston and manufacturer `0x0000`) |
| Virtual memory total / free | 31.71 GB / 13.46 GB |
| OS | Windows 11 Pro, 10.0.26300 |
| Disk C | 250.12 GB used; 225.65 GB free |
| GPU (`nvidia-smi`) | NVIDIA GeForce RTX 2050; 4096 MiB total, 0 MiB used, 3962 MiB free; utilization 0%; memory clock 7001 MHz; graphics clock 1170 MHz; temperature 53.22 C; power draw 6.23 W; power limit N/A |
| GPU compute apps | none reported |
| Repository tree | 95,185 files, 4,329.8 MB |
| `~\.ollama\models` | 30 files, 11.70 GB |
| `%LOCALAPPDATA%\Ollama` | 18 files, 1.94 GB |

Caveats: this is one idle-ish snapshot, not a sustained-load benchmark. The
reported CPU clock (2000 MHz max/current) is an OS value; actual boosted or
sustained frequency was not measured. GPU free 3962 MiB vs total 4096 MiB
reflects driver/Host reporting and must not be treated as exact allocatable
headroom. Free RAM changes with background activity.

### 3.2 Git and repository state

- Branch `main`; HEAD `debe66644223943788c843e1c5341b3e421c9f10`.
- Initial status: 582 paths = 327 modified + 255 untracked; 0 staged; 0 other;
  0 stashes. Baseline file:
  `C:\Users\i7\AppData\Local\Temp\opencode\mission18_baseline_status.txt`.
- Mission 18 added the four new docs under `docs/architecture/` only; no
  existing file edited.

### 3.3 Processes and Ollama state

- Jarvis/wake listeners: none found.
- Ollama processes: `ollama` PID 30540 (~30.5 MB WS), `ollama app` PID 23840
  (~21.7 MB WS); both pre-existing and untouched.
- `GET /api/ps`: `{"models":[]}` — no model resident at probe time.
- `ollama --version`: `ollama version is 0.40.23`.
- `GET /api/tags` installed models:

| Model | Size (bytes) | Notes |
|---|---:|---|
| `qwen3.5:2b` | 2,683,396,812 | Profile `num_gpu=25` (source, not applied in Mission 18) |
| `qwen3.5:4b` | 3,324,173,934 | `4.2B`, `Q4_K_M`, family `qwen35`, context length 262144 reported in tag details; digest `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`; production profile `num_gpu=0` |
| `qwen3.5:9b` | 6,550,825,550 | Profile `num_gpu=20` (source, not applied in Mission 18) |

No model load/generate/keep-alive request was issued; the installed-model
inventory is not a performance measurement.

### 3.4 Configuration snapshot

Active shell: `XDG_DATA_HOME=C:\Users\i7\.freecode\native\data`,
`XDG_CONFIG_HOME=C:\Users\i7\.freecode\native\desktop\config`,
`OPENJARVIS_HOME` unset, `OPENJARVIS_CONFIG` unset, `HF_HUB_OFFLINE` unset,
`OLLAMA_HOST` unset. `load_config()` therefore resolved
`C:\Users\i7\.freecode\native\data\openjarvis\config.toml` (not present),
while the user's persistent `C:\Users\i7\.openjarvis\config.toml` exists.

| Field | Active shell `load_config()` | User file `~/.openjarvis/config.toml` |
|---|---|---|
| speech.backend | `auto` | `faster-whisper` |
| speech.model | `base` | `small.en` |
| speech.language | `""` | `en` |
| speech.device | `auto` | `cpu` |
| speech.compute_type | `float16` | `int8` |
| speech.beam_size | `1` | `5` |
| speech.hotwords | `""` | `Jarvis` |
| speech.vad_filter | `False` | `True` |
| speech.silence_threshold | `500` | `500` |
| speech.tts_backend / voice_id / voice_speed | `kokoro` / `bm_george` / `1.0` defaults | unset |
| speech.show_transcripts | `True` | unset |
| memory.enabled | `False` (absent XDG config) | `True` |
| memory.backend | `local` | `local` |
| memory.extraction_model | `""` | unset |
| memory.facts_path | `C:\Users\i7\.freecode\native\data\openjarvis\memory_facts.jsonl` | unset (default under resolved home) |
| memory.max_facts | `1000` | unset |
| memory.ttl_days / document_ttl_days | `0.0` / `0.0` | unset |
| memory.db_path | XDG `...\openjarvis\memory.db` | unset |
| memory.context_top_k / context_max_tokens | `5` / `2048` | unset |
| compression.enabled / threshold / strategy | `True` / `0.5` / `session_consolidation` | unset (feature remains OPEN/unwired) |
| security.enabled / scanning / enforce_tool_confirmation | `True` / input+output on / `True` | unset |
| security.rate_limit rpm / burst / bypass | `60` / `10` / off | unset |
| engine.default | `ollama` | unset |
| intelligence defaults/overrides | all empty | all empty |

Configuration was not changed. Any future measurement must explicitly state
which home/config it used; this shell's redirect is not the user's persistent
config.

## 4. Measured production-state counts (M-host, no text printed)

| State home | Store/table | Count / bytes |
|---|---|---|
| `C:\Users\i7\.openjarvis` | `memory_facts.jsonl` | 16,546 bytes; 58 lines |
| | `memory.db` | 45,056 bytes; `documents` 0; FTS 0; `memory_schema` 1 |
| | `history.db` / `operation_receipts` | 28,672 bytes; 2 rows |
| | `agents.db` | 4,096 bytes; tables `{}` |
| | `approvals.db` | 4,096 bytes; tables `{}` |
| | `audit.db` / `security_events` | 65,536 bytes; 256 rows |
| | `run/voice-diagnostics.jsonl` | 25,205 bytes; 45 lines |
| `C:\Users\i7\.freecode\native\data\openjarvis` | `memory.db` | 45,056 bytes; `documents` 0; `memory_schema` 1 |
| | `history.db` / `operation_receipts` | 36,864 bytes; 7 rows |
| | `sessions.db` / `channel_sessions` | 16,384 bytes; 2 rows |
| | `agents.db` (6 tables) | 53,248 bytes; all 0 rows |
| | `audit.db` / `security_events` | 20,480 bytes; 50 rows |
| | `memory_facts.jsonl` | absent |

Fact-file aggregate: 58 records; kind 57 `fact` / 1 `event`; status all
`active`; trust all `auto`; source 57 `auto` / 1 `coordinator`; all project
empty; 56 records have blank id and 2 have distinct non-empty ids. No fact text
was read into documentation or printed in the session. `workflow_state.db` was
absent from both homes.

## 5. Historical benchmark evidence (H-doc — NOT current)

### 5.1 Mission 9a single-sample host benchmark

Source: `docs/architecture/OPENJARVIS_P0_BENCHMARK_REPORT.md` §2 (Mission 9a,
2026-12-18); raw scratch list
`C:\Users\i7\AppData\Local\Temp\opencode\m9a_bench_results.json` (8,800 bytes,
6 result objects; keys per object: `cold`, `gpu_before`, `gpu_during`,
`host_after`, `measured_at`, `model`, `num_gpu`, `ollama_version`,
`resident_during`, `warm`). The report itself states P0 is NOT COMPLETE and
the physical measurements are unverified.

Reported sequential single-sample warm decode figures:

| Model | `num_gpu` | Warm decode tok/s (historical) |
|---|---|---:|
| `qwen3.5:2b` | 0 (CPU) | 12.20 |
| `qwen3.5:2b` | 25 | 37.20 |
| `qwen3.5:4b` | 0 (CPU) | 8.94 |
| `qwen3.5:4b` | 33 | 33.80 |
| `qwen3.5:9b` | 0 (CPU) | 5.26 |
| `qwen3.5:9b` | 20 | 9.77 |

Reported cold load range: 5.72–14.99 s. These are historical single-sample
scratch values, not Mission 18 measurements, and the `4B num_gpu=33` figure is
not the current production placement.

### 5.2 Source-documented offload profile measurements

Source: `src/openjarvis/engine/offload.py` module docstring (Phase 13 and
2026-12-18 4B re-measurement; source read-only, not re-run):

| Model | `num_gpu` | Decode tok/s (source-documented historical) | VRAM | Note |
|---|---|---:|---:|---|
| `qwen3.5:2b` | 25 (all) | 46.4 | 3139 MB | 957 MB headroom |
| `qwen3.5:4b` | 0 (CPU) | 10.7 | 0 MB | Re-measured 2026-12-18; `num_gpu=33` was worse (3.4–3.9 tok/s) with capped memory clock and ~497 MiB host-resident tensors |
| `qwen3.5:9b` | 20 | 10.4 | 3759 MB | Cannot fit fully |

Production `MEASURED_OFFLOAD` values read from source: 2B=25, 4B=0, 9B=20.
The discrepancy between Mission 9a historical single-sample numbers and these
source-documented numbers illustrates why historical values must not be mixed
or presented as one current baseline.

### 5.3 Pre-existing voice diagnostics aggregate

Source: `C:\Users\i7\.openjarvis\run\voice-diagnostics.jsonl` read-only
aggregate (pre-existing before Mission 18; timestamps 2026-12-17 19:38:46 to
2026-12-18 12:49:13). Event counts: `wake` 6, `turn` 18, `session_end` 6,
`session_stop` 6, `warmup` 9 (45 total). Safe fields include `wake_score`,
capture duration/RMS/threshold/reason/speech_detected, STT duration/status/audio
metrics, `first_audio_ms`, `tts_ms`, `reply_ms`, `total_ms`, playback fields;
no transcript/prompt/reply/audio field.

Turn aggregate (historical/pre-existing, not Mission 18 output):

| Field | Turns with numeric value | Min | Max |
|---|---:|---:|---:|
| `total_ms` | 18/18 | 5,718 | 53,093 |
| `first_audio_ms` | 13/18 | 0 | 17,203 |
| `stt_ms` | 18/18 | 203 | 13,844 |
| `tts_ms` | 18/18 | 0 | 24,343 |
| `reply_ms` | 18/18 | 0 | 26,468 |

Caveats: run conditions, model routing/placement, turn outcomes and whether all
turns were normal completed turns are not established by this aggregate; 5
turns lack `first_audio_ms` and one numeric value is 0.0. These records must
not be used as a current accepted baseline or physical acceptance result.

## 6. Scratch benchmark/calibration assets and safety assessment

All located in `C:\Users\i7\AppData\Local\Temp\opencode`; none executed in
Mission 18:

| Asset | Purpose / risk on inspection | Mission 18 action |
|---|---|---|
| `m9a_bench.py` (7,539 bytes) | Sends per-request `num_gpu`; `unload_all()` unloads models using `POST /api/generate` with `keep_alive: 0`; configs include non-production `qwen3.5:4b num_gpu=33`; `NUM_CTX=16384`; writes `m9a_bench_results.json`. | **Not run** — model residency control, non-production placement and output overwrite violate read-only boundary. |
| `m9a_bench_results.json` (8,800 bytes) | Historical raw results list (6 objects). | Read-only structure check only; retained unchanged. |
| `p12_bench.py` | Existing scratch probe; not executed. | Not run; no current evidence. |
| `bench_stt.py` (967 bytes), `bench_tts.py` (1,555 bytes) | Existing scratch STT/TTS probes; would exercise model/audio components. | Not run under read-only/no-audio boundary. |
| `voice_calibrate.py` | Live microphone score/STT calibration; expects stopped wake/voice/server and `HF_HUB_OFFLINE=1`; refuses with exit 2 if listeners active. | Not run; user-operated procedure prepared (Stages 1–2). |
| `accept_voice*.py`, `m6_*probe*`, `cap_probe.py`, `agent_kwargs_probe.py` | Existing scratch probes/acceptance scripts; not audited for side effects or run. | Not run; no evidence used. |

## 7. Why no current model/inference benchmark was run

- Mission 18 explicitly forbids model/STT/TTS/routing/Ollama state changes,
  downloads/installs and listener/Ollama start/stop/restart. Loading a model for
  a benchmark changes Ollama residency and may evict/reload models; the
  existing `m9a_bench.py` additionally issues explicit unloads (`keep_alive: 0`).
- `m9a_bench.py` uses a non-production `4B num_gpu=33` configuration; running
  it unchanged would also misrepresent production placement and overwrite
  historical scratch evidence.
- No audio/microphone/speaker ownership was taken; permission and device
  availability were not assumed.
- Therefore current warm/cold decode tok/s, TTFT, first-token/first-audio
  latency, model load/reload/swap timing, concurrency behavior and resident
  STT+TTS+LLM headroom remain **unavailable**.

## 8. Proposed future safe measurement procedure (not approval)

A later explicitly authorized measurement mission should:

1. Freeze provenance before each run: date/time, host/OS/GPU, process list,
   config home/values, model tags/digests, `MEASURED_OFFLOAD`, and whether any
   override env var is set; state whether the run uses the user's persistent
   `~/.openjarvis` config or an isolated test home.
2. Use production placement via `resolve_num_gpu()` unless the owner explicitly
   approves a different experiment; do not copy `num_gpu=33`.
3. Avoid explicit `keep_alive: 0` unloads unless the owner approves a bounded
   measurement window that includes model residency control.
4. Run sequential, labelled cold/warm trials with fixed prompts, fixed output
   limits and per-request wall/TTFT/prefill/decode/output-token counts plus
   host RAM/VRAM and GPU clock/temperature samples; write results only to a
   private non-production temp path and never overwrite historical evidence.
5. Keep benchmark runs separate from physical voice procedures; label any
   historical comparison as separate and never merge it into the new baseline.
6. For concurrency/headroom/fault-injection rows (OD-07/08/19–22/33–37), use
   fake backends/fake Ollama/fake devices where possible to avoid real service
   control and side effects.
7. For physical voice items, follow
   `MISSION_18_PHYSICAL_ACCEPTANCE_PROTOCOL.md` with user participation and
   private transcripts/WAVs.

## 9. Unavailable measurements checklist

- Current model warm/cold decode tok/s, prefill/TTFT, cold load and reload
  times (all models; production placement).
- Concurrency 1 vs 2 tail latency and reload counts under admission limits.
- RAM/VRAM headroom, swap/reload timing and queue behavior while STT+TTS+LLM
  are resident together; 9B swap/headroom.
- Tokenizer availability and context-budget/token allocation measurements.
- Memory retrieval latency, context growth, compression behavior and embedding
  cost (embeddings not installed/measured).
- STT latency/accuracy (including Uzbek) and TTS first-chunk/synthesis/playback
  latency under real workload.
- Wake scores, normal voice-turn stage baseline, barge-in late-audio count and
  playback quality on real hardware.
- Fault-injection timings for B3/B4/B5/F2/F4/F6/F7, retry budgets, orphan
  accounting/retention, shutdown/recovery and class-4 Ollama handling.

All remain **unmeasured/unverified** after Mission 18.
