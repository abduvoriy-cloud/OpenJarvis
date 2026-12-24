# Mission OJ-MASTER-READY-02 — Final Report

**Hardware Validation & Operational Completion**
Date: 2026-12-20
Updated: 2026-12-20 — added user-reported manual voice verification (A/B/C) and read-only routing/latency follow-up findings
Repository: `C:\Users\i7\AppData\Local\OpenJarvis\src`
Prior mission: `MISSION_OJ_MASTER_READY_01_FINAL_REPORT.md`

---

## 1. Executive Summary

Mission OJ-MASTER-READY-02 validated the OpenJarvis subsystems on the real target machine (MSI Thin 15 B12UCX, 12 logical CPUs, 16.9 GB RAM, NVIDIA GeForce RTX 2050 4096 MiB, Windows 11, Ollama 0.40.24) instead of relying on tests alone. Every validation below is based on real execution on this machine unless explicitly marked as simulated, synthesized, or user-reported.

**Validated on real hardware:**

- **Windows desktop**: real screen observation, PNG capture, pointer move/click/scroll, window activation, keyboard typing, cursor restoration, and UI Automation value read-back. Two real-hardware defects were found and fixed in `src/openjarvis/tools/desktop.py` (UIA Int32 window-handle bug; CLIXML error decoding).
- **OCR**: Windows OCR (`en-US`, max image dimension 10000) recognized known text from both a generated PNG and a live temporary window captured through the production capture path.
- **Voice stack**: real microphone capture, real openWakeWord ONNX detection regression, real Faster-Whisper `small.en` transcription with production settings, real Kokoro TTS synthesis and round-trip transcription, real speaker playback, and real interruption via stop event.
- **Live human voice (user-reported)**: manual checks A/B/C in a normal terminal all passed — live wake detected on the third attempt (score `0.836`), full wake → microphone capture → STT → LLM → TTS → speaker turn with continuous conversation and "Goodbye" returning to standby, and wake-word-free `jarvis chat --voice` answering the Uzbekistan question with completed TTS/speaker output. Notes: one first-question mistranscription, a slow-feeling response, and a CLI `qwen3.5:4b` vs execution-plan `native_react @ qwen3.5:2b` discrepancy; details in Section 15.
- **Live models**: Qwen 3.5 4B answered through `jarvis ask` and through `OllamaEngine` streaming/generate; explicit 2B fast-lane switch, GPU residency, warm latency, and failure/recovery paths were measured. Qwen 3.5 9B was **never** invoked or loaded.
- **End-to-end workflows**: memory provenance/conflict/resolution, workspace computer task with verified receipts, confirmation-gated desktop activation (deny vs approve), read-only health/status surfaces, and fail-closed workspace denial.

**Still blocked / not fully READY:**

1. **Mission 7H runtime-status publisher**: decisions U-1..U-8 have no approval record in the repository. No publisher was implemented, by design; 7H status remains `unknown`/`unverified`.
2. **Qwen 3.5 9B**: installed but never loaded or invoked; it remains explicit-only and requires separate user authorization.

Physical voice confirmation is no longer an open blocker: the user's manual A/B/C results are recorded in Sections 7.7 and 15.1. The remaining observations (third-attempt wake, one mistranscription, slow-feeling response, and the 4B→2B plan discrepancy) are documented in Section 15.2–15.3 as read-only findings; no routing, offload, wake, or memory settings were changed.

No tests were weakened, no architectural gates were bypassed, no wake thresholds/rearm policies were changed, and no model routing/offload constants were changed.

---

## 2. Initial Git Baseline

| Field | Value |
|---|---|
| Branch | `main` |
| HEAD | `debe66644223943788c843e1c5341b3e421c9f10` |
| Staged | 0 |
| Modified (tracked) | 332 |
| Untracked | 318 |
| Deleted | 0 |
| Total entries | 650 |

The working tree already contained extensive uncommitted Mission 01 / prior-mission work. No destructive Git command (reset, clean, checkout, mass-stage, commit, push) was run.

**Machine baseline**

| Item | Value |
|---|---|
| Machine | MSI Thin 15 B12UCX (Windows 11, win32) |
| CPU | 12 logical CPUs |
| RAM | 16.9 GB |
| GPU | NVIDIA GeForce RTX 2050, 4096 MiB, driver 621.14 |
| Disk | 225.4 GB free on `C:` |
| Ollama | 0.40.24, `C:\Users\i7\AppData\Local\Programs\Ollama\ollama.exe` |
| Installed models | `qwen3.5:4b`, `qwen3.5:2b`, `qwen3.5:9b` (none loaded at start) |
| Display | 1536 × 864 |
| Config home note | FreeCode shell sets `XDG_DATA_HOME=~/.freecode/native/data`, so the default config dir resolves to `C:\Users\i7\.freecode\native\data\openjarvis`. Production validation explicitly sets `OPENJARVIS_HOME=C:\Users\i7\.openjarvis`, where the real non-secret `config.toml` lives. |

---

## 3. Final Git Baseline

| Field | Value |
|---|---|
| Branch | `main` (unchanged) |
| HEAD | `debe66644223943788c843e1c5341b3e421c9f10` (unchanged) |
| Staged | 0 |
| Modified (tracked) | 332 |
| Untracked | 320 |
| Deleted | 0 |
| Total entries | 652 |

Changes made by this mission in the working tree (uncommitted, unstaged):

- Modified `src/openjarvis/tools/desktop.py` (file is untracked in Git; two fixes described in Section 4).
- Added untracked `tests/tools/test_desktop_backend_scripts.py`.
- Modified `tests/conftest.py` (added `reset_default_registry()` to `_clean_registries`; the file already carried prior uncommitted changes).
- Added this report `docs/architecture/MISSION_OJ_MASTER_READY_02_FINAL_REPORT.md` (untracked).

No commit, stage, or push was performed.

---

## 4. Implemented Changes

### 4.1 Real-hardware fix: UIA window-handle type (`src/openjarvis/tools/desktop.py`)

`_PS_READ_VALUE` previously did:

```powershell
$handle = [int64]$wid.Substring(5)
```

On real Windows, UI Automation's `AutomationElementIdentifiers.NativeWindowHandleProperty` requires `Int32`. The `PropertyCondition` constructor failed with:

> `PropertyCondition value for property 'AutomationElementIdentifiers.NativeWindowHandleProperty' must be 'Int32'.`

This made window-scoped `desktop_read_value` fail on real hardware. The fix:

- parses the handle with `[int32]0` + `[int32]::TryParse(...)`;
- returns a fail-closed JSON payload `{ available: false, reason: "invalid window handle" }` for malformed handles;
- wraps the condition/find in a try/catch so a missing window yields `element not found` instead of crashing.

### 4.2 Real-hardware fix: PowerShell CLIXML error decoding (`src/openjarvis/tools/desktop.py`)

Non-interactive Windows PowerShell 5.1 serializes stderr errors as CLIXML (`#< CLIXML` / `<Objs> ... <S S="Error">fragment</S>`). `_extract_ps_error` previously returned a bare `#`, hiding the real error. The fix reassembles `<S S="Error">` fragments, decodes `_x000D__x000A_` newlines and XML entities, and returns the first meaningful line; existing marker errors (`CAPTURE_FAILED: …`) are still preserved.

### 4.3 Regression tests (`tests/tools/test_desktop_backend_scripts.py`)

Three tests:

1. `test_extract_ps_error_decodes_clixml_error_fragments` — CLIXML error fragments decoded, not `#`.
2. `test_extract_ps_error_keeps_marker_messages` — `CAPTURE_FAILED:` marker preserved.
3. `test_read_value_script_uses_int32_window_handle` — script uses `[int32]` + `TryParse`, never `[int64]$wid.Substring(5)`.

### 4.4 Test isolation fix (`tests/conftest.py`)

The autouse `_clean_registries` fixture now calls `openjarvis.intelligence.model_health.reset_default_registry()`. Previously, running `tests/integration/test_desktop_workflow.py` before `tests/observability/test_snapshot.py::test_default_snapshot_is_unverified_never_misleading_green` left a global model-health observation behind, making the snapshot test fail order-dependently (`active_components == ('model_runtime',)` instead of `()`). The fix makes the suite order-independent.

### 4.5 Not changed (by design)

- No changes to Mission 7H schema, limits, reader, validator, or writer.
- No runtime-status publisher added.
- No changes to `MEASURED_OFFLOAD`, model routing, model catalog tiers, or keep-alive behavior.
- No changes to wake thresholds, rearm policy, or wake listener behavior.
- No changes to production user configuration (`C:\Users\i7\.openjarvis\config.toml` was only read).

---

## 5. Mission 7H Publisher Status

**Status: BLOCKED BY MISSING APPROVALS — no publisher implemented.**

- Document search across `docs/` found **no approval record** for U-1..U-8 (thresholds, heartbeat cadence, publisher ownership U-3, recovery source/publisher U-4, size/entry limits U-5, multi-instance policy U-6, retention U-7, CLI update-check U-8). All approval gates (G0–G3) remain unresolved in `MISSION_7H1_STATUS_SPECIFICATION.md` and `MISSION_7H2_IMPLEMENTATION_ROADMAP.md`.
- Per mission rules, missing approvals were not guessed and no recovery publisher was introduced.
- The existing read-only surfaces behave as designed:
  - `jarvis health --json` (production home, exit 0, `readonly: true`): `overall_status: "unverified"`, `jarvis_running: "unknown"`.
    - `supervisor` → `unknown` (`runtime_status`): "runtime status directory is not present (status unknown)".
    - `recovery` → `unknown` (`runtime_status`): "no runtime status publisher is authorized for recovery in v1".
    - `model_runtime` → `unverified` (`model_health`): "no model observations recorded".
    - All 7 sources reported `ok` (`supervisor_probe`, `recovery_probe`, `model_health`, `telemetry`, `history`, `approvals`, `audit`).
  - `jarvis reliability-status --json`: exit 1, `readonly: true`, status `not_present`, detail "no recovery-specific history source is available".
- Mission 01's explicit-only atomic writer helper and validator/reader remain intact and tested. **7H remains intentionally unknown/unverified until the owner approves U-1..U-8 and authorizes a publisher owner.**

---

## 6. Desktop & OCR Validation Results

All operations targeted the real Windows desktop and/or temporary windows created by this mission; no user documents were edited and no broad process kills were used. The pointer was restored to its original position after each input run.

### 6.1 Capability and read-only observation (real)

| Check | Result |
|---|---|
| Backend | `windows-powershell`, platform `win32`, `powershell.EXE` |
| `available` | `true` |
| `ocr_available` | `true` |
| `simulated` | `false` |
| Display | `1536 × 864` |
| `observe(include_ocr=False)` | 2.17 s, 8 windows observed; OCR correctly reported `available: false, reason: "not requested"` |
| `capture(include_ocr=True)` | 3.17 s, 1536×864, `scaled: false`, PNG 2,195,838 bytes, sha256 `0267c27a88e06dd712a57382118c3269028f5b24a7f63c1d9c2039e8612220e1`, valid PNG signature, `simulated: false` |
| `cursor_position` | returned `{'x': 874, 'y': 713}` |
| OCR on that fullscreen capture | `available: true`, language `en-US`, 0 lines — **correct**, because the screenshot was a fullscreen video with no text |

### 6.2 OCR (real Windows OCR engine)

| Test | Result |
|---|---|
| Engine | Windows Media OCR, language `en-US`, `MaxImageDimension = 10000` |
| Known-text PNG (1200×400, drawn locally: `OPENJARVIS OCR TEST 2026` / `Hello Jarvis - Line Two 42`) | Exact lines `["OPENJARVIS OCR TEST 2026", "Hello Jarvis - Line Two 42"]` |
| Temporary window (`OpenJarvis OCR Validation`) captured through production `WindowsDesktopBackend.capture(include_ocr=True)` | 3.18 s; OCR `available: true`, 3 lines: `["OpenJarvis OCR Validation", "OPENJARVIS OCR TEST 2026", "Hello Jarvis Second Line 42"]`; all expected checks `true` |
| Same capture without OCR | 1.72 s (OCR adds ~1.4 s) |
| OCR of typed text in temporary input window | Recognized the typed string `Jarvis desktop input test 42` as words `Jarvis desktop input test 42` |

### 6.3 Real desktop input (harmless, reversible, own temporary window)

Harness: a locally launched WinForms window titled `OpenJarvis Input Validation` with a label `OPENJARVIS INPUT TEST 2026` and an empty textbox; window auto-closes after 45 s and the process was force-closed at probe end.

| Operation | Evidence |
|---|---|
| `activate_window` | `window_id: hwnd:8588466` (and `hwnd:1772262`, `hwnd:3014952` in repeat runs), `activated: true`, `foreground` matched target, ~0.61–0.63 s |
| `move` | cursor moved to requested point (e.g. `(330, 413)`), read-back matched, ~1.17–1.23 s |
| `click` | left click delivered, ~0.75–0.80 s |
| `type_text` | 28 characters delivered (`Jarvis desktop input test 42`), ~0.67–0.69 s |
| `scroll` | 1 notch down delivered (`delta: -120`), ~0.66 s |
| Cursor restore | restored to original coordinates in every run (e.g. `(874, 713)`, `(938, 850)`) |
| OCR read-back | captured screen OCR recognized typed `Jarvis desktop input test 42` and label `OPENJARVIS OCR TEST 2026` |
| UIA `read_value` (real Notepad Document) | after the Int32 fix, returned the focused editor value. **Caveat:** the probe launched Notepad and found an existing restored Notepad window; activation did not take foreground, no Notepad text/files were edited, and only the newly launched Notepad process was terminated. Notepad was not used again. |
| UIA `read_value` on temporary WinForms textbox | the PowerShell-hosted WinForms textbox was exposed by UIA only as a generic `Pane` with no automation id, so window-scoped lookup returned `element not found` (harness limitation, not a product failure); read-back was therefore validated via OCR. |

Real hardware bug found here: the original `read_value` crashed with the CLIXML/Int32 error (fixed; see Section 4).

---

## 7. Voice Validation Results

### 7.1 Installed components and voices

- Python packages present in `.venv`: `torch`, `spacy`, `misaki`, `soundfile`, `kokoro`, `onnxruntime`, `faster_whisper`, `openwakeword`.
- Installed SAPI voices: `Microsoft Irina Desktop` (ru-RU), `Microsoft Zira Desktop` (en-US), `Microsoft David Desktop` (en-US).
- OpenWakeWord models: `~/.openjarvis/models/openwakeword/{embedding_model.onnx, hey_jarvis_v0.1.onnx, melspectrogram.onnx}`. The app's `OpenWakeWordDetector` wrapper passes these shared feature models to openWakeWord; a raw `openwakeword.Model()` call failed because the package's bundled `resources/models` is incomplete on this install. This is expected and the app path works.
- HuggingFace cache note: the FreeCode validation shell resolved `HF_HUB_CACHE` to `C:\Users\i7\.freecode\native\desktop\cache\huggingface\hub`, containing `models--hexgrad--Kokoro-82M` (313.1 MB), `models--Systran--faster-whisper-small.en` (463.6 MB), `models--Systran--faster-whisper-base` (141.0 MB). The user's normal terminal uses the default `C:\Users\i7\.cache\huggingface\hub`, where `models--hexgrad--Kokoro-82M` still had seven 0-byte placeholder files (0.0 MB total) at follow-up. That stale default cache explains the Hub fetch/unauthenticated warning and first-response delay in the normal terminal (Section 15.3).

### 7.2 Real microphone capture

| Test | Result |
|---|---|
| Direct `sounddevice` capture | default input device `"Набор микрофонов …"` (default array microphone), 16000 Hz mono, 2.0 s / 32,000 frames, rms `0.000872`, peak `0.0097`, −61.2 dBFS, **not all-zero** (ambient signal detected) |
| Production `record_until_silence_detailed` | returned in 0.576 s, reason `startup-timeout`, `ambient_rms` 61.3, no speech captured (ambient only) |

### 7.3 Wake-word detector (real ONNX model)

- `tests/speech/test_duplicate_wake_real_model.py`: **6 passed in 5.93 s** against installed OpenWakeWord models. Covers: one wake per "Hey Jarvis" clip (no duplicate-wake cascade across pause/resume), silence produces zero detections, bare "Jarvis" is detected, and the rolling buffer is reset correctly. The stream is a fake audio stream serving synthesized clips through the **real** detector; no microphone was opened by the tests.

### 7.4 Speech-to-text (real Faster-Whisper `small.en`)

Production settings: `model_size=small.en`, `device=cpu`, `compute_type=int8`, `beam_size=5`, `hotwords="Jarvis"`, `vad_filter=true`, `language=en`.

Input: SAPI Zira-generated WAV (7.02 s, 309,778 bytes, 22,050 Hz mono) saying "OpenJarvis voice validation test forty two. Please confirm the microphone and speaker are working."

| Measurement | Result |
|---|---|
| Cold transcription | 5.97 s |
| Warm transcription | 2.0 s |
| Transcript | `"Open Jarvis Voice Validation Test 42 Please confirm the microphone and speaker are working"` |
| Checks | openjarvis / validation / forty two / microphone / speaker all `true` |
| Warm repeat text match | `true` |

> Note: synthesized speech (not a human microphone utterance) was used as the deterministic STT input. Live human speech into the microphone through the full voice turn was subsequently verified by the user (Sections 7.7 and 15.1); the synthesized input here remains the deterministic component test.

### 7.5 Text-to-speech (real Kokoro)

| Measurement | Result |
|---|---|
| First `health()` (cold, downloaded real files to HF cache) | 54.85 s, health `True` |
| First synthesis | 7.02 s → 3.02 s WAV, 145,244 bytes, 24 kHz |
| Fresh-process `health()` after cache populated | 11.74 s |
| Warm synthesis | 2.29 s → 1.93 s audio |
| Whisper round-trip of Kokoro output | `"Open Jarvis Voice Validation Complete"` (exact) |

### 7.6 Speaker playback and interruption (real output device)

| Test | Result |
|---|---|
| `play_wav` (Kokoro WAV 3.02 s) | `on_started` fired, completed `True` in 3.21 s; default output was the Realtek speaker device |
| Interruption | started playback in a thread, set `stop_event` after 0.5 s; `play_wav` returned `False` at ~1.77 s (stopped early), thread joined |

**Audible confirmation** (that the user actually heard sound from the speakers) was not possible for an automated agent; it was verified manually by the user in check C (Sections 7.7 and 15.1).

### 7.7 Live human voice verification (user-reported)

The user ran the Section 16 procedures in a normal terminal against `C:\Users\i7\.openjarvis` on 2026-12-20. All three functional checks passed:

- **A — live wake**: detector initialized; real microphone detected "Hey Jarvis" on the third attempt, score `0.836`.
- **B — full live turn**: wake → microphone capture → STT → LLM → TTS → speaker worked; continuous conversation worked without another wake word; "What is 2 plus 2?" was correctly transcribed and answered; "Goodbye" ended the conversation and returned to wake standby. The first attempted question was mistranscribed as "What is Tuke List 2?".
- **C — voice chat without wake word**: "What is the capital of Uzbekistan?" was correctly transcribed and answered "The capital of Uzbekistan is Tashkent."; TTS completed and speaker output completed.

Recorded observations: the response felt too slow; the CLI session showed `qwen3.5:4b` while the execution plan showed `native_react @ qwen3.5:2b`; shutdown printed "Memory service worker is still stopping."; Hugging Face Hub unauthenticated and TTS initialization warnings appeared. Detailed results and read-only investigations are in Section 15.

---

## 8. Live Model Validation Results

Only `qwen3.5:4b` (primary) and explicitly requested `qwen3.5:2b` (gated fast lane) were exercised. `qwen3.5:9b` was never loaded or invoked.

### 8.1 CLI (`jarvis ask`, streaming, explicit model)

Command: `jarvis ask -m qwen3.5:4b -e ollama --agent="" --max-tokens 48 "Reply with exactly: LIVE MODEL CHECK OK"`

| Measurement | Result |
|---|---|
| Cold wall time | 22.25 s |
| Reply | `LIVE MODEL CHECK OK` (exact) |
| `ollama ps` after | `qwen3.5:4b 3.7 GB 100% CPU 16384 llamacpp` (keep-alive resident) |
| GPU after | 0 MiB used (CPU-only, matches measured offload) |
| `llama-server` runner WS | 3635–3642 MB |

### 8.2 `OllamaEngine` streaming / generate (Qwen 4B)

| Call | TTFT | Total | Output | Tokens / timings |
|---|---|---|---|---|
| `stream` warm, "Count from 1 to 8…" | 1.197 s | 2.56 s | `1 2 3 4 5 6 7 8` (8 chunks) | prompt 29, completion 16; prefill 477.9 ms; decode 1360.8 ms; **85.05 ms/token**; load 13.9 ms; `size_vram: 0` |
| `generate` non-stream, "SECOND CHECK OK" | — | 2.74 s wall | `SECOND CHECK OK` (exact) | prompt 19, completion 4; internal total_ms 697.0; decode 277.9 ms; **69.48 ms/token**; load 11.0 ms |

### 8.3 Explicit 2B fast-lane switch and back

| Transition | Measurement |
|---|---|
| Switch 4B → 2B (load) | first TTFT 12.061 s, total 12.17 s, output `FAST LANE CHECK OK`; `size_vram: 2,289,796,381` (~2.29 GB VRAM); `nvidia-smi` 2267 MiB used |
| 2B warm | TTFT 0.334 s, total 0.47 s, **18.64 ms/token** |
| Switch back 2B → 4B | reload 7.12 s, TTFT 8.11 s; both 4B (CPU) and 2B (GPU) remained loaded in Ollama |
| 4B warm after switch | TTFT 0.682 s, total 1.41 s, **80.79 ms/token** |
| Final `ollama ps` | only `qwen3.5:4b` + `qwen3.5:2b`; **no 9B** |

### 8.4 Failure and recovery

- Unreachable host `http://127.0.0.1:9` (`timeout=3.0`): raised `EngineConnectionError` in 2.05 s with a clear message starting "Ollama not reachable…" — no hang, no fake success.
- The real engine immediately answered `RECOVERY OK` afterward through the original `OllamaEngine` instance.

### 8.5 Routing / offload invariants

- Tiers remain as configured: `qwen3.5:4b` primary on this 16 GB machine; `qwen3.5:2b` is the gated fast lane (switched explicitly for this validation); `qwen3.5:9b` is explicit-only via `--deep` ("Explicitly request the deep tier (qwen3.5:9b). Difficulty alone never escalates"). No automatic escalation path to 9B was added or triggered.
- `src/openjarvis/engine/offload.py` `MEASURED_OFFLOAD` was **not modified**: 2b = 25 GPU layers / ~3139 MB; 4b = 0 (CPU); 9b = 20 (cannot fit fully). Observed behavior matched: 4B ran 100% CPU with 0 MiB VRAM; 2B used ~2.29 GB VRAM on the 4 GB RTX 2050.
- 9B absent from `ollama ps` at every measurement point.
- Follow-up observation (Section 15.2): `jarvis chat` with the default `JarvisAgent` performs request-level routing and can select `qwen3.5:2b` for simple chat even when `-m qwen3.5:4b` was passed and the CLI still displays 4B. This is existing, tested fast-lane behavior, not 9B escalation; no routing settings were changed.

---

## 9. GPU, VRAM & Offload Results

| Model | Layers on GPU (measured profile) | Observed VRAM | Runner RAM | Notes |
|---|---|---|---|---|
| `qwen3.5:4b` | 0 (CPU) | 0 MiB (`size_vram: 0`) | ~3.6 GB (`llama-server` WS 3635–3642 MB) | cold load ~8–12 s; warm TTFT 0.68–1.20 s; decode ~69–85 ms/token on CPU |
| `qwen3.5:2b` | 25 (all) | 2,289,796,381 bytes (~2.29 GB); `nvidia-smi` 2267 MiB | runner shared GPU | explicit switch only; warm TTFT 0.334 s; decode 18.64 ms/token |
| `qwen3.5:9b` | 20 (cannot fit fully) | **not loaded** | — | never invoked |

GPU idle state before/after: `NVIDIA GeForce RTX 2050, 4096 MiB total, 0 MiB used, 3962 MiB free, 0% util`; after 4B-only run still `0 MiB`. After 2B: `2267 MiB`. This matches the documented measured offload profile; no offload/scheduling constants were changed.

---

## 10. End-to-End Workflow Results

All E2E tests ran against isolated `OPENJARVIS_HOME` directories under `C:\Users\i7\AppData\Local\Temp\opencode\` unless noted; the production config was only read.

### 10.1 Memory: provenance, conflict withholding, explicit resolution

| Step | Evidence |
|---|---|
| Store trusted fact | `jarvis memory remember "The calibration code is AMBER-42." --source e2e-test --kind fact --trust trusted` → id `86b4262cb923` (global, fact, trusted, source `e2e-test`) |
| Store conflicting fact | `"The calibration code is BLUE-17." --source e2e-test-2` → **withheld**, nothing overwritten; message offered explicit resolve options with new id `ea1ee2d3cb4d` |
| Recall before resolution (`--json`) | `withheld: 1`; active memory AMBER-42 with source/trust/score; `conflicts: [{"id":"ea1ee2d3cb4d","text":"…BLUE-17.","source":"e2e-test-2"}]` |
| Resolve | `jarvis memory resolve ea1ee2d3cb4d --keep 86b4262cb923` → "Decision recorded." |
| History/show | `memory show 86b4262cb923` → `1. The calibration code is AMBER-42. (global + fact + e2e-test + …) current` |
| Recall after resolution | `withheld: 0`, only AMBER-42, `conflicts: []` |

Provenance, conflict withholding, and explicit resolution work end-to-end through the real CLI and store.

### 10.2 Computer task: workspace search/read with verified receipts

Isolated home `ojmr02_computer_home` with BOM-free TOML:

```toml
[security]
allowed_dirs = ["C:\\Users\\i7\\AppData\\Local\\Temp\\opencode\\ojmr02_ws"]
[tools.desktop]
enabled = true
```

Workspace contained `report_q3.md`.

- `jarvis computer run "Jarvis, find the report I was working on." --json` → exit 0.
- `task_id: 7438724d256f42748a5dc431e2b158e7`, `state: "VERIFIED"`, `verified: true`.
- 2/2 steps verified: `workspace_search.matches_read_back`, `workspace_read.read_back`.
- Receipts persisted in `history.db` and readable via `jarvis computer receipts --json`; `computer run --plan-only` for a desktop goal produced a plan without execution.

### 10.3 Desktop confirmation gating (live, temporary window)

Target: temporary window `OpenJarvis Input Validation`.

| Mode | Result |
|---|---|
| `--non-interactive` | exit 1, `state: BLOCKED`, `verified: false`, error `confirmation_unavailable: Tool 'desktop_activate' requires confirmation but no confirmation callback is available.` — no activation executed |
| Interactive, piped `y` | Prompt shown on stderr: `Allow execution of tool 'desktop_activate' with args {'target': 'OpenJarvis Input Validation'}? (confirmation cfm_…, expires in 300s) [y/N]`. Exit 0, `state: VERIFIED`, `verified: true`, step `VERIFIED`, verifier `desktop_activate.state_digest`, `execution_status: succeeded`, `verification_status: verified`, confirmation `{"confirmation_id":"cfm_0e66024c","status":"used"}`, receipt `operation_id: 40535d4907f348e7a0a37c8ad42fc1f8` (`requested_action: desktop_activate`, `presentation_state: verified`) |

Confirmation was not bypassed; deny/without-callback fails closed; approval is single-use and recorded.

### 10.4 Read-only status surfaces (production home)

`OPENJARVIS_HOME=C:\Users\i7\.openjarvis`:

- `jarvis computer status --json`: exit 0, `readonly: true`, config `C:\Users\i7\.openjarvis\config.toml` `present: true`, `status: loaded`; `desktop_enabled: false` (user's config keeps desktop opt-in off by default); backend `windows-powershell`, `available: true`, `ocr_available: true`, `simulated: false`.
- `jarvis health --json`: exit 0, `readonly: true`, `overall_status: "unverified"`, `jarvis_running: "unknown"`, components as listed in Section 5, all sources `ok`.
- `jarvis reliability-status --json`: exit 1, `readonly: true`, status `not_present`, detail "no recovery-specific history source is available".

### 10.5 Fail-closed workspace authorization

Isolated home `ojmr02_deny_home` with desktop enabled but **no** `allowed_dirs`:

- `jarvis computer run "Jarvis, find the report I was working on." --json` → exit 1, `state: BLOCKED`, `verified: false`, error/blocked_reason `workspace_access_denied: Access denied: no workspace directories are authorized. Add at least one directory to [security] allowed_dirs.`

---

## 11. Regression Test Results

Environment: `.venv` Python, `PYTHONDONTWRITEBYTECODE=1`, `pytest -p no:cacheprovider`, isolated `--basetemp` per run, `-X utf8`.

| Run | Targets | Result |
|---|---|---|
| Baseline slice A | `tests/observability` + `tests/cli/test_computer_run.py` | **120 passed** |
| Baseline slice B | `tests/orchestration/test_computer_tasks.py` + `tests/cli/test_observability_cmd.py` + `tests/tools/test_desktop_intelligence.py` + `tests/tools/test_desktop_live.py` | **317 passed** |
| Desktop after fix | `test_desktop_intelligence.py` + `test_desktop_live.py` + `tests/integration/test_desktop_workflow.py` | **237 passed** |
| Real wake model | `tests/speech/test_duplicate_wake_real_model.py` | **6 passed** |
| **Order-fix verification** | `test_desktop_workflow.py` then `test_snapshot.py::test_default_snapshot_is_unverified_never_misleading_green` | **11 passed** (previously failed order-dependently) |
| **Regression batch 1** | `test_desktop_backend_scripts.py`, `test_desktop_intelligence.py`, `test_desktop_live.py`, `tests/integration/test_desktop_workflow.py`, `tests/cli/test_computer_run.py`, `tests/cli/test_observability_cmd.py`, `tests/observability`, `tests/orchestration/test_computer_tasks.py` | **450 passed** in 36.71 s |
| **Regression batch 2** | `tests/speech/{test_openwakeword,test_faster_whisper,test_voice_io,test_tts_backends,test_duplicate_wake_real_model,test_voice_pipeline,test_voice_session,test_config}.py`, `tests/engine/{test_ollama,test_ollama_keep_alive,test_offload_profile}.py`, `tests/security/{test_confirmation_lifecycle,test_enforce_tool_confirmation,test_tool_confirmation,test_workspace_blocked_receipts}.py` | **349 passed, 1 skipped** in 31.28 s |
| **Regression batch 3** | `tests/cli/test_ask_{router,agent,context,vision,e2e,memory_write,orchestration_surface}.py`, `tests/orchestration/{test_jarvis_pipeline,test_jarvis_agent,test_computer_tasks}.py` | **189 passed** in 35.42 s |
| **Frontend** | `frontend` `npx vitest run` | **27 files, 159 tests passed** in 4.27 s |

- The single skip in batch 2 is `tests/speech/test_tts_backends.py:136`: `kokoro installed (openjarvis[voice]); health() is True` — an intentional conditional skip when the real Kokoro backend is installed and healthy.
- Batch 1/2/3 overlap on `test_computer_tasks.py` (149 tests total across the three batches without dedup: 988 passed, 1 skipped; unique would be slightly lower). Baseline slices A/B overlap with batch 1 and are listed separately as the Phase A revalidation result.
- No failures remain. The only earlier failure was the order-dependent observability snapshot test, fixed by the `tests/conftest.py` cleanup (Section 4.4).

---

## 12. Security Validation Results

| Invariant | Evidence |
|---|---|
| Desktop tools deny-by-default | Production `computer status` shows `desktop_enabled: false`; desktop tools are omitted from the toolkit unless `[tools.desktop].enabled = true` |
| Confirmation never bypassed | `--non-interactive` produced `BLOCKED` / `confirmation_unavailable` and did not execute; interactive approval required explicit `[y/N]` and was recorded as `used` |
| Fail-closed workspace authorization | Task without `allowed_dirs` → `BLOCKED`, exit 1, `workspace_access_denied` |
| No automatic retry after uncertain outcomes | Desktop probes wrapped in try/finally with cursor restore; no auto-retry loops; single-shot activation |
| No destructive/user-app operations | Only own temporary WinForms windows were targeted; cursor always restored; Notepad incident documented (no files edited, only new process closed). User config untouched. |
| Read-only status surfaces | `health`, `computer status`, `reliability-status` all report `readonly: true` |
| 7H read-only reader/validator constraints | Existing tests pass (`tests/observability`, `tests/cli/test_observability_cmd.py`, etc.); no publisher added without U-3/U-4 approval |
| Confirmation / workspace security suites | 349-test batch 2 includes confirmation lifecycle, enforce-tool-confirmation, tool-confirmation, and blocked-receipt tests — all passed |
| Privilege / provenance / quarantine / memory TTL invariants | Memory provenance/conflict tests and CLI E2E pass; no code changed in memory/security policy |

---

## 13. Performance Results

Measured on this machine (single run values; ambient Windows desktop, Ollama keep-alive warm unless noted):

| Path | Cold | Warm |
|---|---|---|
| Qwen 3.5 4B CPU — CLI `jarvis ask` | 22.25 s (includes process/banner, model load) | — |
| Qwen 3.5 4B CPU — `OllamaEngine.stream` TTFT / total | load 7.12 s when reloaded | TTFT 1.197 s / 2.56 s (16 tokens, 85.05 ms/token); after 2B switch TTFT 0.682 s / 1.41 s (80.79 ms/token) |
| Qwen 3.5 4B CPU — `generate` (short reply) | — | 2.74 s wall (internal 0.697 s, 69.48 ms/token) |
| Qwen 3.5 2B GPU — load / warm | 12.06 s TTFT | TTFT 0.334 s / 0.47 s (18.64 ms/token) |
| Faster-Whisper `small.en` CPU int8 (7.02 s audio) | 5.97 s | 2.0 s |
| Kokoro TTS init | 54.85 s first (one-time download) | 11.74 s fresh process; synth 7.02 s cold → 2.29 s warm (1.93 s audio) |
| Speaker playback (3.02 s WAV) | — | 3.21 s to completion; interruption latency ~1.8 s total from 0.5 s stop trigger |
| Desktop observe / capture / capture+OCR | — | 2.17 s / 1.72 s / 3.17–3.18 s |
| Desktop input per-op | — | activate 0.61–0.63 s; move 1.17–1.23 s; click 0.75–0.80 s; type 28 chars 0.67–0.69 s; scroll 0.66 s |
| Workspace computer task | — | VERIFIED in ~0.1 s (mostly orchestration overhead) |
| Frontend tests | — | 159 tests in 4.27 s |

Notes:
- 4B CPU-only performance is consistent with the recorded `MEASURED_OFFLOAD` rationale (CPU decode ~10–14 tok/s effective; measured 69–85 ms/token here during short prompts includes prefill variance).
- First-run network downloads for Kokoro account for the 54.85 s cold init; once cached, fresh-process init is 11.74 s. In the user's normal terminal, the default HuggingFace cache still holds seven 0-byte Kokoro placeholders, so Kokoro attempts a Hub fetch at init (unauthenticated warning plus first-response delay). See Section 15.3.
- The user reported that a voice-chat response felt too slow. Read-only analysis attributes this to the synchronous non-streamed voice turn (full `agent.run()` before TTS), multiple LLM calls (planning plus `native_react` specialist), possible cold model load, STT/TTS warm-up, and Kokoro cache fetch on the default cache path. No performance code was changed.

---

## 14. Remaining Approval Blockers

| Blocker | Status | Required action |
|---|---|---|
| Mission 7H decisions U-1..U-8 (freshness/thresholds, heartbeat cadence, U-3 publisher owner, U-4 recovery status source/publisher, U-5 limits, U-6 multi-instance policy, U-7 retention, U-8 CLI update-check) | **Unapproved** — no approval record found in repo | Owner must record explicit approvals; then Phase B/G1–G3 can implement a publisher within the approved limits |
| Runtime status publisher | **Not implemented** (by design) | Requires U-3/U-4 owner decision first; recovery must remain non-executing and no automatic recovery publisher |
| 7H status surfaces | Remain `unknown`/`unverified` | Expected until an authorized publisher exists; do not treat as failure but do not claim operations-ready |
| Qwen 3.5 9B authorization | **Not requested/approved** | Requires explicit separate user authorization before any 9B invocation; 9B is installed but was not loaded |

---

## 15. Manual Voice Verification Results & Follow-up Findings

### 15.1 User-reported manual voice verification (2026-12-20)

The user ran the Section 16 procedures in a normal terminal against the production `C:\Users\i7\.openjarvis` configuration. The results below are user-reported real-hardware observations (not agent-simulated):

| Check | Result | User-reported evidence |
|---|---|---|
| A — Live "Hey Jarvis" wake detection | **PASS (with note)** | Wake detector initialized successfully; real microphone detected "Hey Jarvis"; detection occurred on the **third attempt**; detection score `0.836`. |
| B — Full live voice turn | **PASS (with note)** | Wake → microphone capture → STT → LLM → TTS → speaker completed; continuous conversation worked without another wake word; "What is 2 plus 2?" was correctly transcribed and answered; "Goodbye" ended the conversation and returned to wake standby. The first attempted question was mistranscribed as "What is Tuke List 2?". |
| C — Voice chat without wake word | **PASS** | Real microphone transcription worked; "What is the capital of Uzbekistan?" was correctly transcribed; correct answer: "The capital of Uzbekistan is Tashkent."; TTS completed and speaker output completed. |
| C — Performance observation | **Issue noted (not a functional failure)** | User reported the response felt too slow. |
| C — Model-selection observation | **Explained (existing intended routing; Section 15.2)** | CLI session showed `qwen3.5:4b`, while the execution plan showed `native_react @ qwen3.5:2b`. |
| C — Warnings | **Informational / explained (Section 15.3)** | Shutdown printed "Memory service worker is still stopping."; Hugging Face Hub unauthenticated and TTS initialization warnings appeared. |

Interpretation and caveats:

- All three functional manual voice checks passed, including live wake, the full wake-to-speaker turn, continuous conversation, "Goodbye" returning to wake standby, and wake-word-free voice chat. This closes the previously open live-human-voice verification item.
- Wake detection succeeded with a strong score (`0.836`) but required three attempts. This is recorded as an observed sensitivity/timing note; no wake threshold or rearm policy was changed, and none is authorized without explicit approval.
- One mistranscription occurred on the first question in B ("What is Tuke List 2?"); subsequent utterances including "What is 2 plus 2?" and the C question were transcribed and answered correctly. This is recorded as an observed STT/audio edge case, not a verified functional failure.
- Audible speaker output and microphone quality in the user's actual voice/room are now user-verified by checks B and C.
- The remaining hardware/user items are non-blocking scope notes: OCR/desktop behavior on other monitors or display scaling was not validated (only the current 1536×864 session), and the ComfyUI/GUI/front-end interactive desktop flow was out of scope (frontend unit tests pass).
- No changes were made to model routing, offload settings, wake thresholds, or memory architecture as part of this follow-up.

### 15.2 Why the CLI showed `qwen3.5:4b` but the plan showed `native_react @ qwen3.5:2b` (read-only investigation)

This is existing request-level routing behavior, not a configuration bug and not 9B escalation:

1. `jarvis chat` uses the default agent `jarvis` (`JarvisAgent`) unless overridden.
2. `JarvisAgent.run` invokes `IntelligencePipeline.prepare()` (`src/openjarvis/intelligence/pipeline.py`). The pipeline runs the request-level `ModelRouter` (`_route`) with the `Understanding.requirements` produced by `_requirements_for` in `src/openjarvis/intelligence/understanding.py`. For short, tool-free conversation (`simple_chat` or a quick constraint), those requirements set `prefer="speed"`; `ModelRouter.route_from_ids` then weighs measured model costs/health and local residency and can choose `qwen3.5:2b` over `qwen3.5:4b`.
3. `JarvisAgent` applies the routed model as `selected_model` for inference (`src/openjarvis/agents/jarvis.py`), and the coordinator pins step execution to that selected model when `JARVIS_ROUTING_PIN_CONFIGURED_MODEL` is at its default (`_pinned_decision` in `src/openjarvis/orchestration/coordinator.py`). The CLI `/model` display still reports the originally configured `-m qwen3.5:4b`, which is why the plan and CLI display disagree.
4. The plan's `native_react` agent is the coordinator's default specialist (`_default_specialist()`), used when a plan step does not name its own agent (for example a single-step fallback plan).
5. This is explicitly covered by the existing test `tests/orchestration/test_jarvis_pipeline.py::test_simple_chat_uses_selected_lightweight_model_for_inference`: a `JarvisAgent` configured with `qwen3.5:4b` and a simple "Hi Jarvis" request performs inference on `qwen3.5:2b` with routing applied.

Clarifications:

- `[learning.routing] policy = "tiered"` in `~/.openjarvis/config.toml` is the three-tier policy (4B resident default, 2B low-risk latency fast lane, 9B explicit-only). On the direct `jarvis ask` path, `RouterPolicyRegistry` is consulted only when `-m` is omitted; an explicit `-m` bypasses the learning policy there. On `jarvis chat` with `JarvisAgent`, `-m` sets the initial/configured model, but `JarvisAgent`'s request-level route can still select the simple-chat fast lane.
- `JARVIS_ROUTING_PIN_CONFIGURED_MODEL` (default true) controls pinning at the coordinator after request-level selection; it does not prevent request-level routing from selecting 2B.
- 9B was not selected, loaded, or invoked. The request-level selection chose 2B among installed local candidates for a simple chat request; the explicit-only rule for 9B remains intact.
- Observation only (no behavior changed): `jarvis chat -a simple` uses `SimpleAgent` and direct generation with the CLI model, and an explicit `jarvis ask -m qwen3.5:4b ...` path also uses the specified model. There is no discovered environment flag that forces `-m` to override the `JarvisAgent` request-level route for simple chat.

### 15.3 Voice response latency and warning investigation (read-only)

**Why the response felt slow.** Contributing factors, without changing any setting:

1. **Synchronous, non-streamed voice turn**: in `src/openjarvis/cli/chat_cmd.py`, a voice utterance calls `agent.run(...)` and waits for the entire turn (memory retrieval/injection, model capability probing, health filtering, routing, planning and specialist calls, optional synthesis) to finish before `speak(content, ...)` begins. TTS then synthesizes and plays the final text; playback is not incremental streaming, so perceived wait is the full turn time plus TTS/playback.
2. **Multiple LLM calls per turn**: the `JarvisAgent`/coordinator path can make a planning call plus a `native_react` specialist call (and possibly a synthesis call), unlike a single direct chat completion. This is existing orchestration behavior, not a failure.
3. **Startup warm-up and STT/TTS costs**: `VoiceSession.warm_up()` loads STT and synthesizes a short prompt in a background thread at startup, but the first reply can contend with that initialization. Measured components: Faster-Whisper `small.en` cold 5.97 s / warm 2.0 s; speaker playback 3.21 s for a 3.02 s WAV; Kokoro warm synthesis 2.29 s for 1.93 s audio. Voice capture also adds pause/silence-detection time before the request is sent.
4. **Kokoro cache fetch in the normal terminal**: the FreeCode validation shell used the populated HF cache at `C:\Users\i7\.freecode\native\desktop\cache\huggingface\hub` (`models--hexgrad--Kokoro-82M` 313.1 MB) and measured Kokoro health at 54.85 s on the first cold download, 11.74 s in a fresh process, and 2.29 s warm synthesis. The user's normal terminal uses the default cache `C:\Users\i7\.cache\huggingface\hub`, where the Kokoro snapshot still contained seven 0-byte placeholder files (0.0 MB total; e.g. `config.json`, `kokoro-v1_0.pth`, voice tensors). Kokoro therefore attempts a Hub fetch at init, explaining both the slow first response and the Hugging Face unauthenticated warning. This is a host cache condition, not a code issue introduced by this mission; no cache or model file was modified during this investigation.
5. **Local model warmth and CPU-only 4B**: 4B runs CPU-only by design (0 GPU layers, ~3.7 GB RAM, 0 MiB VRAM), with warm TTFT measured at 0.68–1.20 s and ~69–85 ms/token during short prompts; a cold load can add ~8–12 s. The 2B fast lane measured a warm TTFT of 0.334 s and total 0.47 s, with ~12 s cold load.

**Warnings observed:**

- **Hugging Face Hub unauthenticated warning**: emitted by the Hub client when fetching public Kokoro files without a token. It is triggered here by the stale default-cache placeholders described above; it indicates network fetch, not a failed authentication of a private resource, and no credentials were requested or stored.
- **TTS initialization warnings**: library/deprecation warnings from the Kokoro/Torch stack (for example `torch.jit`/`weight_norm` deprecations and LSTM dropout warnings). They appeared during successful initialization; TTS synthesis and speaker output completed in check C.
- **"Memory service worker is still stopping."**: emitted by `MemoryService.stop(timeout=2.0)` in `src/openjarvis/memory/service.py` when the daemon `memory-service` thread does not finish its join within 2 seconds at shutdown (for example while a background extraction pass is draining). Shutdown remains best-effort and non-blocking; no evidence of memory corruption was observed. The memory architecture was not changed.

**No code, configuration, routing, offload, wake, or memory settings were changed by this investigation.**

---

## 16. Manual Verification Steps (Exact Minimal Procedure)

Run these from the repo root in a normal user terminal (not the FreeCode shell) where `OPENJARVIS_HOME` is unset or set to `C:\Users\i7\.openjarvis` so the real user config is used. The speaker and microphone must not be muted; close other microphone-using apps. These are the procedures the user ran on 2026-12-20; recorded results are summarized below and in Section 15.1.

**A. Live "Hey Jarvis" detection (one-shot, no assistant turn)**

```powershell
$env:OPENJARVIS_HOME = "C:\Users\i7\.openjarvis"
.\.venv\Scripts\jarvis.exe wake probe
.\.venv\Scripts\jarvis.exe wake listen --seconds 20
```

- Expected: `wake probe` reports detector available using `~/.openjarvis/models/openwakeword`.
- Say **"Hey Jarvis"** clearly within 20 seconds.
- Pass: command reports a detection (score above threshold) and exits; silence produces no detection.
- Recorded status: **COMPLETED BY USER — PASS (with note)**. Detector initialized; real microphone detected "Hey Jarvis" on the third attempt, score `0.836`.

**B. Full live voice turn (wake → question → spoken answer)**

```powershell
$env:OPENJARVIS_HOME = "C:\Users\i7\.openjarvis"
.\.venv\Scripts\jarvis.exe wake assist
```

- Say **"Hey Jarvis"**, wait for the cue, then ask e.g. *"What is two plus two?"*
- Pass: your question is transcribed, Jarvis answers, and you hear the answer from the speakers. Note: `qwen3.5:4b` is the configured primary tier on this 16 GB machine and runs CPU-only by design; for simple chat the default `JarvisAgent` may route the step to the `qwen3.5:2b` fast lane (see Section 15.2), while `qwen3.5:9b` is never selected automatically.
- End the conversation with **"stop"** / **"goodbye"** / **"that's all"**, or press `Ctrl+C` (or run `jarvis wake stop` from another terminal).
- Do **not** add `--deep`: that explicitly requests `qwen3.5:9b` and is not part of this verification.
- Recorded status: **COMPLETED BY USER — PASS (with note)**. Wake → capture → STT → LLM → TTS → speaker worked; continuous conversation worked without another wake word; "What is 2 plus 2?" was correctly transcribed and answered; "Goodbye" ended the conversation and returned to wake standby. First attempted question was mistranscribed as "What is Tuke List 2?".

**C. Simpler voice I/O without wake word (optional)**

```powershell
$env:OPENJARVIS_HOME = "C:\Users\i7\.openjarvis"
.\.venv\Scripts\jarvis.exe chat --voice -m qwen3.5:4b -e ollama
```

- Speak when recording starts; `Ctrl+C` or `/quit` to exit.
- Pass: your spoken request is transcribed and the reply is played aloud.
- Recorded status: **COMPLETED BY USER — PASS**. "What is the capital of Uzbekistan?" was correctly transcribed and answered "The capital of Uzbekistan is Tashkent."; TTS completed and speaker output completed. Observed: response felt too slow; CLI showed `qwen3.5:4b` while the plan showed `native_react @ qwen3.5:2b` (Section 15.2); shutdown printed "Memory service worker is still stopping." plus Hugging Face/TTS warnings (Section 15.3).

If live wake ever fails while `wake listen --seconds 20` with the installed model regression passes, capture the ambient RMS and detection scores before changing any threshold; threshold/rearm changes are not authorized by this mission.

---

## 17. Readiness Matrix & Final Verdict

### Readiness matrix

| Subsystem / Gate | Status | Evidence basis |
|---|---|---|
| Windows desktop observation & capture | **READY (verified)** | Real backend `available: true, simulated: false`; 2.17 s observe; 3.17 s capture; valid PNG sha256 verified |
| Windows OCR | **READY (verified)** | Known-text PNG exact; live window capture exact; 3 lines with all expected checks true |
| Desktop input (activate/move/click/type/scroll/restore) | **READY (verified)** | Real temp window; OCR read-back matched typed text; cursor restored every run |
| Desktop UIA element read (`read_value`) | **READY after fix (verified)** | Int32 handle fix verified; real Notepad Document read worked; WinForms harness exposed only generic Pane so OCR used for read-back. Caveat: Notepad probe touched a restored user window (no edits) |
| Desktop confirmation gating | **READY (verified)** | Non-interactive `BLOCKED`; interactive `[y/N]` prompt → `VERIFIED`, confirmation `used`, receipt verified |
| Fail-closed workspace security | **READY (verified)** | No `allowed_dirs` → `BLOCKED` `workspace_access_denied` |
| Real microphone capture | **READY (verified, ambient only)** | 32,000 frames, non-zero ambient RMS −61.2 dBFS; production capture path returns `startup-timeout` |
| Wake-word ONNX models | **READY (verified; live wake user-passed)** | Real-model regression 6/6 (one wake per clip, no cascade, silence quiet); manual check A detected "Hey Jarvis" on the third attempt, score `0.836` |
| Faster-Whisper STT `small.en` | **READY (verified; live voice user-passed)** | Exact transcript of SAPI WAV (cold 5.97 s / warm 2.0 s); manual B/C live speech transcribed correctly, with one first-question mistranscription ("What is Tuke List 2?") noted |
| Kokoro TTS | **READY (verified; live TTS user-passed)** | 54.85 s first download, 11.74 s fresh init, warm synth 2.29 s; round-trip exact; manual B/C TTS completed. Caveat: normal-terminal default HF cache still has stale 0-byte Kokoro files, causing a Hub fetch/warning and slower first init (Section 15.3) |
| Speaker playback & interruption | **READY (verified; audible output user-confirmed)** | `play_wav` completed in 3.21 s; interrupted at ~1.77 s returning False; manual B/C audible speaker output completed |
| Live Qwen 3.5 4B (primary, CPU) | **READY (verified)** | CLI exact reply; streaming TTFT 1.197 s / warm 0.68 s; 0 MiB VRAM; matches `MEASURED_OFFLOAD` |
| Qwen 3.5 2B fast lane (gated) | **READY (verified; explicit-switch and simple-chat route)** | 2.29 GB VRAM, warm TTFT 0.334 s; switches back without unloading; default `JarvisAgent` selected 2B for simple chat (`native_react @ qwen3.5:2b`, Section 15.2); offload/gating unchanged |
| Qwen 3.5 9B (explicit-only) | **NOT EXERCISED (by rule)** | Never loaded/invoked; requires explicit authorization; routing unchanged |
| Failure handling & recovery | **READY (verified)** | Unreachable host → `EngineConnectionError` in 2.05 s; real engine answered `RECOVERY OK` |
| Memory provenance/conflicts | **READY (verified E2E)** | Trusted store, conflict withheld, explicit resolve, history current, recall clean |
| Computer workspace task + receipts | **READY (verified E2E)** | `VERIFIED`, 2/2 verified steps, task_id recorded, receipts readable |
| Mission 7H runtime-status publisher | **BLOCKED — approvals missing** | U-1..U-8 unapproved; no publisher; status surfaces correctly `unknown`/`unverified` |
| Live human voice verification (wake, full turn, continuous chat, wake-free voice chat) | **READY (user-verified)** | Manual A/B/C all PASS (Sections 7.7 and 15.1); wake on third attempt score 0.836; one first-question mistranscription; "Goodbye" returned to standby; Uzbekistan answer exact with audio output |
| Voice latency / warnings / model-display discrepancy | **Observed — non-blocking; explained read-only** | Slow-feeling turn attributed to synchronous non-streamed agent path, multi-call orchestration, warm-up/cold load, and stale default Kokoro cache; 4B→2B is intended request-level simple-chat routing; shutdown/HF/TTS warnings explained (Sections 15.2–15.3) |
| Frontend tests | **PASS** | 159/159 passed |
| Regression suite (relevant) | **PASS** | 450 + (349 passed, 1 skipped) + 189 passed; order-dependent failure fixed |

### Final verdict

**OPERATIONAL VALIDATION COMPLETE FOR ALL AUTONOMOUSLY TESTABLE SUBSYSTEMS AND LIVE HUMAN VOICE CHECKS PASSED; NOT YET FULLY READY.**

- Real hardware validation succeeded for desktop control, OCR, microphone capture, wake-word models, STT, TTS, speaker playback, live Qwen 4B/2B inference, GPU/offload behavior, memory E2E, workspace task E2E, confirmation gating, read-only status surfaces, and fail-closed security. Two real desktop defects were found and fixed with regression tests, and one test-isolation leak was fixed.
- The user's manual live human voice checks A/B/C all passed (Section 15.1), closing the live wake, live voice turn, continuous conversation, and audible speaker confirmation items. The third-attempt wake, one first-question mistranscription, and slow-feeling response are documented as non-blocking observations with read-only explanations (Sections 15.2–15.3); no routing, offload, wake, or memory settings were changed.
- The system is **not** declared fully READY because two gates remain outside autonomous control:
  1. **Mission 7H U-1..U-8 approvals are missing**, so no runtime-status publisher exists and 7H status stays `unknown`/`unverified` by design.
  2. **Qwen 3.5 9B** requires explicit separate user authorization before any invocation; it was never loaded or invoked, preserving the explicit-only rule.

Nothing was committed, staged, or pushed; the working tree remains at `main` / `debe66644223943788c843e1c5341b3e421c9f10` with the mission's uncommitted changes ready for owner review.
