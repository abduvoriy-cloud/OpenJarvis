# OPENJARVIS — CURRENT STATE

**Master Development Blueprint v1.0 hamroh hujjati — audit snapshot**

| Maydon | Qiymat |
|---|---|
| Snapshot sanasi | 2026-12-23 |
| Repository | `C:/Users/i7/AppData/Local/OpenJarvis/src` |
| Branch / HEAD | `main` / `debe666` |
| Git baseline | Audit baseline 698 porcelain; `OJ-P13-M02` blocker recovery yakuni bo'yicha joriy 718 porcelain entry: 343 modified, 375 untracked, 0 staged (blocker recovery doirasida minimal source/test o‘zgarishlari: `src/openjarvis/core/registry.py`, `src/openjarvis/agents/tool_resolver.py`, `src/openjarvis/tools/approval_store.py`, testlar, `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md`, `src/openjarvis/speech/kokoro_tts.py` TTS pythonw fixi + regression test, barge-in fix: `src/openjarvis/speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + `tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py`) (qo'shimcha yangi untracked: `docs/architecture/OJ-P13-M01_FINAL_INTEGRATION_SCENARIOS_PROTOCOL.md`; avvalgi yangi untracked: `tests/speech/test_wake_live.py`, `src/openjarvis/speech/_wake_acceptance.py`, `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md`; P8-M02 teggan untracked source fayllar: `src/openjarvis/speech/_wake_runtime.py`, `src/openjarvis/speech/_assistant_loop.py`, `src/openjarvis/observability/status_registry.py`, `src/openjarvis/cli/wake_cmd.py`; evidence papkasi untracked `docs/master_blueprint_v1.0/` ichida; `OJ-P13-M02` evidence ham untracked `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` ichida; destructive Git buyruqlari ishlatilmagan) |
| Live config | `C:/Users/i7/.openjarvis/config.toml` (o'qildi, o'zgartirilmadi; SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`) |
| Weighted progress | **100.00%** (29 mission, 14 phase; DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0) |
| Keyingi implementation mission | **—** (barcha 29 mission DONE; `OJ-P13-M02` **DONE** — **RELEASE ACCEPTED**) |
| Oxirgi mission natijasi | `OJ-P13-M02` **DONE** — final product acceptance & release sign-off: qaror **RELEASE ACCEPTED** (egasi yozma ruxsati; FA-12 owner accepted-risk note bilan PASS). 22-bo‘lim traceability 22/22 (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED); barge-in fix: echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop extraction, “to‘xta” matcher (`speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar); speech suite **1315 passed / 1 skipped**; post-fix real-mic diagnostika `e8767a1b`: 3 wake, 3/3 barge `stop`/`whole`, failures=0; egasi yozma tasdig‘i avvalgi 10+ wake/silent/mic-busy urinishlari va barge 5/5 ishlaganini qayd etadi (post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi — halol accepted-risk); fresh full suite **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total, rc 0) va 7/7 former failing nodeid standalone rerun passed; `BLK-P13M02-01`/`-02`/`-03` resolved, 0 open blocker; doctor 81 check (16 ok / 62 warn / 3 info / 0 fail); status `readonly=true`, `overall_status="unverified"`; routing invariantlari 10/10 true; rollback tayyor; post-state config/live DB unchanged (`live_db_snapshot_matches_p13m01=true`); evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` (`real_mic_acceptance.json`) |
| Oldingi mission natijasi | `OJ-P13-M01` DONE - final integration scenarios A–G: isolated runner (real Ollama `qwen3.5:4b`, Chromium, Vite) A–G **7/7 PASS, 65/65 check** (A 13/13 chat/voice synthetic; B 11/11 desktop simulated `FixtureDesktopBackend` + file; C 7/7 real Chromium loopback fixture; D 9/9 memory/context; E 9/9 security/approval; F 8/8 GUI/API/CLI parity; G 8/8 recovery/performance/status), `critical_failed=[]`, post-state toza (config SHA-256 `ebb76273...847748` o‘zgarmagan, live DB o‘zgarmagan, `/api/ps` after `[]`); warm SSE 5606.6 ms budget 20 000 ms ichida; API restart 31.59 s; `/v1/status` overall honest `UNKNOWN` (isolated home’da wake session record yo‘q); targeted pytest 141 passed / 1 deselected; ruff All checks passed; **real-mic owner-run trials NOT VERIFIED**; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/` |

> Bu hujjat “hozir nima tekshirilgan” snapshot’idir. Kelajakdagi mission natijalari bu yerga qo‘shiladi; eski da’vo evidence’siz o‘zgartirilmaydi.

## 1. Hardware va runtime muhiti

| Parametr | Qiymat |
|---|---|
| Qurilma | MSI Thin 15 B12UCX |
| CPU | 12th Gen Intel Core i5-12450H, 12 logical CPU |
| RAM | 15.7 GB |
| GPU | NVIDIA GeForce RTX 2050, 4 GB VRAM + Intel UHD Graphics |
| Python | 3.12.10 (`.venv/Scripts/python.exe`) |
| uv | 0.13.10 |
| Node.js | v26.13.1 |
| Ollama endpoint | `http://127.0.0.1:11434` |
| API endpoint | `http://127.0.0.1:8000` |
| GUI endpoint | `http://127.0.0.1:5173` |

## 2. Model routing invariantlari (VERIFIED)

| Model | Rol | Holat / dalil |
|---|---|---|
| `qwen3.5:4b` | Asosiy kundalik model | Config `[intelligence] default_model="qwen3.5:4b"`; `/v1/info` model `qwen3.5:4b`; Ollama `/api/ps` `size_vram=0`, `context_length=16384` — CPU-only |
| `qwen3.5:2b` | Fast lane | `core/config.py` `enable_fast_lane=False`; default OFF; `selection.py` `filter_fast_lane_candidates`; config’da yoqilmagan |
| `qwen3.5:9b` | Og‘ir model | Explicit-only; `selection.py` `allow_deep` default `False`; avtomatik preload yo‘q; `engine/offload.py` 9B=20 (lekin hozir yuklanmagan) |

**Qat’iy invariantlar:**

- Ollama local HTTP API ishlatiladi; cloud inference majburiy dependency emas.
- 4B CPU-only (`num_gpu=0`, `/api/ps` `size_vram=0`).
- 2B fast lane default OFF.
- 9B faqat explicit tanlovda.
- Wake listener `--no-keep-awake` bilan ishlaydi.
- Voice `voice_id="bm_george"`, STT backend `faster-whisper`, model `small.en`.

## 3. Live config (secret’siz muhim maydonlar)

| Bo‘lim | Qiymat |
|---|---|
| `[intelligence]` | `default_model="qwen3.5:4b"` |
| `[speech]` | `backend="faster-whisper"`, `model="small.en"`, `language="en"`, `device="cpu"`, `compute_type="int8"`, `voice_id="bm_george"`, `hotwords="Jarvis"`, `vad_filter=true` |
| `[memory]` | `enabled=true`, `backend="local"` |
| `[agent]` | `context_from_memory=true`, system prompt ingliz tilida javob berishni talab qiladi |
| `[learning.routing]` | `policy="tiered"` |
| `[security]` | `profile="personal"` |
| `[tools]` | 28 ta enabled tool |
| `[server]` | `127.0.0.1:8000`, `agent="jarvis"` |

> Config’dagi credential/token/secret maydonlari auditda redacted qilindi; ularning qiymati hech qayerda chop etilmadi.

## 4. Live xizmatlar (audit paytida)

| Xizmat | PID / port | Holat | Dalil |
|---|---|---|---|
| OpenJarvis API (`serve`) | recovery smoke uchun vaqtincha 2 marta ishga tushirildi (`127.0.0.1:8000`); `OJ-P12-M02` smoke’dan keyin to‘xtatildi | STOPPED (port yopiq) | Smoke paytida `/health` 200, `/v1/info` 200, `/v1/status` 200; to‘xtatilgach 8000 port yopiq |
| GUI / Vite | recovery smoke uchun vaqtincha 2 marta ishga tushirildi (`127.0.0.1:5173`); smoke’dan keyin to‘xtatildi | STOPPED (port yopiq) | Playwright title `OpenJarvis`, 0 console/page/failed request; to‘xtatilgach 5173 port yopiq |
| Ollama | `127.0.0.1:11434` | RUNNING | `/api/ps` post-state: `qwen3.5:4b`, `size_vram=0`, `context_length=16384`, runner llamacpp — CPU-only |
| Wake listener | `python.exe` PID 19044 (child 9160), console launch (egasi TTS fix yuklash uchun qayta ishga tushirgan; preflight restart oralig'ida `wake_processes=[]`) | RUNNING | Command: `-m openjarvis.cli wake assist --no-keep-awake`; post-state live PIDs `[9160, 19044]`; `keep_awake=false`; agent listener'ni to'xtatmadi, mikrofon egallanmadi |

PID’lar snapshot vaqtidagi qiymatlar; keyingi tekshiruvda o‘zgarishi mumkin. Muhimi — command line, port va health holati. API/GUI faqat probe uchun vaqtincha ishga tushirildi va to‘xtatildi; Ollama va wake listener tegmadi.

## 5. Live API tekshiruvi

| Endpoint | Natija |
|---|---|
| `GET /health` | 200 `{"status":"ok"}` |
| `GET /v1/info` | 200 `{"model":"qwen3.5:4b","agent":"jarvis","engine":"ollama"}` |
| `GET /v1/tools` | 200; **91 tool** |
| `GET /v1/approvals/pending` | 200; `count=0` |
| `GET /v1/speech/health` | 200; faster-whisper |
| `GET /v1/speech/tts/health` | 200; Kokoro, `bm_george` |
| `GET /openapi.json` | **98 path** |
| `GET /v1/sessions` | 200 `{"sessions":[]}` (P10-M02; avvalgi 200+error nuqsoni yopildi) |
| `GET /v1/sessions/{nonexistent}` | 404 `{"detail":"Session not found"}` (P10-M02; avvalgi 500 yopildi) |
| `GET /v1/status` | 200 snapshot; api heartbeat, throttled probes, stale TTL → `UNKNOWN` (P9-M02; probe paytida overall `UNKNOWN`, gui heartbeat’siz) |
| `GET /v1/status?source=gui` | 200; `gui` READY heartbeat 30s TTL, barcha 7 fresh bo‘lsa overall `READY` (P9-M02) |

### Session API holati (OJ-P10-M02 natijasi)

- `src/openjarvis/server/api_routes.py` route’lari canonical `src/openjarvis/sessions/session.py` `SessionStore` bilan ulangan; `openjarvis.sessions.store` importi 0 marta uchraydi.
- `GET /v1/sessions`, `POST /v1/sessions`, `GET /v1/sessions/{id}`, `DELETE /v1/sessions/{id}` contract; mavjud bo‘lmagan session 404; backend xatosi structured 500 (`session_store_error`); xato 200 ichida yashirilmaydi.
- Testlar: targeted 60 passed; regression subset (`tests/server`, `tests/sessions`, `tests/cli/test_serve_channel_wiring.py`) 710 passed; live probe before/after PASS; live `sessions.db` yaratilmadi.
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P10-M02/20261222-201908/`.
- Keyingi qadam: **`OJ-P13-M02` DONE — RELEASE ACCEPTED**; barcha 29 mission DONE, release ruxsat etildi.

### Plugin/MCP contract holati (OJ-P11-M02 natijasi)

- Yangi `src/openjarvis/mcp/manifest.py` manifest contract (`PluginManifest`, `ToolDeclaration`, `ToolPolicy`, `load_manifest`, `parse_manifest`, `validate_tool_arguments`); untrusted default `consequential`, `allow_read_only` faqat declared `read` tool, `$ref` rad, schema depth 8 / manifest 64 KB / timeout 0.1–600 s.
- `src/openjarvis/tools/mcp_adapter.py`: `MCPToolAdapter.is_local=False`, metadata `untrusted`/`mcp_server`/`plugin`/`plugin_version`/`risk`, schema validation server chaqiruvidan oldin (`schema_validation_failed=True`), crash/timeout isolation (`mcp_error=True`, `failure_category=timeout`), `MCPToolProvider(manifest=...)` undeclared tool'ni rad etadi; `mcp/loader.py` va `system/builder.py` manifest (inline yoki `config_dir` nisbiy path) integratsiyasi, invalid manifest warning bilan skip, legacy loader yo'li saqlanadi.
- Contract hujjati `docs/master_blueprint_v1.0/OPENJARVIS_PLUGIN_MCP_CONTRACT.md`.
- Testlar: targeted 45 passed; regression 338 passed; broad 2604 passed / 33 skipped / 5 deselected / 0 failed (176.48 s); ruff All checks passed; py_compile rc 0.
- Real stdio lokal pilot probe (`probe_mcp_pilot.py`, isolated temp `OPENJARVIS_HOME`, simulated fixture): `PROBE_OK`, 10/10 check — registry allowlist, untrusted metadata, schema validation, approval/deny, receipt `status=used`, crash isolation, timeout isolation, capability gate; real third-party/cloud/credential MCP **NOT VERIFIED**.
- Config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o'zgarmagan; evidence `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/`.

### Vision latency holati (OJ-P5-M02 natijasi)

- `src/openjarvis/vision/capture.py`: `parse_region` (tuple/list/dict/`"x,y,w,h"` string; noto‘g‘ri qiymat, bool/float, bo‘sh o‘lcham yoki `>20000` rad etiladi), `capture_screen(region=...)` faqat so‘ralgan minimal crop’ni capture qiladi, metadata `region_requested` va backend-reported/clamped `region`.
- `src/openjarvis/tools/desktop.py`: `DesktopBackend.capture(..., region=None)`; `WindowsDesktopBackend` virtual bounds clamp, `CopyFromScreen($srcX, $srcY, ...)`, OCR bounds offseti va `region` payload.
- `src/openjarvis/vision/ocr.py`: OCR confidence (0.0–1.0) — explicit override clamp qilinadi, NaN/non-numeric deterministik heuristic’ga qaytadi; `heuristic_ocr_confidence` va `ocr_confidence`.
- `src/openjarvis/vision/service.py`: `VisionTimeoutError`, umumiy deadline (`timeout` 0.1–1800 s), `_call_provider_with_timeout` (ThreadPoolExecutor), bounded retry (`retries` clamp 0..2; timeout retry qilinmaydi), OCR-first (`min_ocr_confidence` default 0.6; past confidence yoki `available=false` da modelga fallback + warning), `VisionObservationResult.timings` (`capture_ms`, `ocr_ms`, `model_ms`, `model_attempts`, `ocr_first`, `total_ms`); region faqat screen source uchun.
- CLI `jarvis vision ask --region X,Y,W,H` (faqat `--screen`), `--ocr-first`, `--timeout`; `vision_screen` tool `region`/`ocr_first`, invalid region → `invalid_input`, timeout → `failure_category=timeout`, metadata `timings`.
- Testlar: yangi `tests/vision/test_latency_reliability.py` targeted **39 passed**; vision regression **136 passed**, 0 failed; mavjud vision testlari baseline 97 passed; ruff `All checks passed!` (`--ignore E501`, loyiha konvensiyasi); py_compile rc 0.
- Probe (`probe_vision_latency.py`): **PROBE_OK 11/11 check** — real `capture_screen` full vs 640×480 region (timing only; screenshot/text saqlanmadi), real OCR confidence 0.9 / 15 qator (matn saqlanmadi), simulyatsiya qilingan OCR-first (model calls=0), timeout (0.4 s slow provider / 0.12 s budget → 140 ms, calls=1), bounded retry (recovered calls=3, exhausted calls=3).
- P95/chetlanish: real lokal komponentlar 120 s budjetda; P12-M01 vision component P50/P95 1298.8/1523.5 ms; M6 CPU-only VLM baseline **129750 ms (+8.1% chetlanish)** hujjatlashtirilgan; VLM live QA **NOT VERIFIED** (Ollama `/api/ps` `{"models":[]}`, model yuklanmagan).
- Config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o'zgarmagan; evidence `docs/master_blueprint_v1.0/evidence/OJ-P5-M02/20261223-080609/`.

### Voice real-mic acceptance holati (OJ-P8-M02 natijasi)

- `src/openjarvis/speech/_wake_runtime.py`: `degraded` maydoni (`ALLOWED_FIELDS`), initial `degraded=False`; `degraded` event → `state="degraded"`, `runtime_state="DEGRADED"`, `microphone="closed"`, `last_error=_status_reason(message)` (colon'dan keyingi detail tashlanadi); `ready`/`listening_ready` flag'ni tozalaydi; `stopped`/`finish()` flag'ni saqlaydi (post-exit DEGRADED).
- `src/openjarvis/speech/_assistant_loop.py`: `ListenerUnavailable` (`prepare()` yoki `listen_until_detection()`) → `failed` + `degraded` event, `stats.failures` o'zgarmaydi, disarming saqlanadi.
- `src/openjarvis/observability/status_registry.py::probe_wake`: persisted `degraded` yoki `runtime_state/state=DEGRADED` pid liveness'dan oldin `DEGRADED` qaytaradi; reason sanitizatsiya (printable, ≤120); `details.degraded`/`degraded_reason`; `FAILED`/`READY`/`STANDBY` mantiq saqlangan.
- `src/openjarvis/cli/wake_cmd.py`: `wake status --json` `degraded`/`degraded_reason`, matnda `Degraded:` qatori.
- `src/openjarvis/speech/_wake_acceptance.py` (yangi): stdlib-only privacy-safe `load_wake_diagnostics`, `threshold_sensitivity`, `summarize_wake_diagnostics`; faqat numeric/enumerated maydonlar, transcript/reply/audio/session_id qaytarmaydi.
- `tests/speech/test_wake_live.py` (yangi): 21 test — DEGRADED event/persist/probe/readiness/CLI, silent capture, stop-over-reply (session end + telemetry + interrupted-without-stop), keep-awake disabled, privacy-safe aggregate/load/empty, `_status_reason` (simulated edges; real mikrofon ochilmadi).
- Tarixiy real-mic diagnostikasi (read-only): 22 session, 36 wake trial (score 0.522–0.996, 0 tasi < 0.5), 104 turn; false-wake proxy (speech_detected=false + empty_reason="capture") 3 = **8.33%** wake trial / **2.88%** turn; `stop_classification` none 90 / stop 6 / exit 8; `wake_confirm` n=30 (median 3258 ms); `session_end` 15 (2 tasida failures>0, jami 5). Threshold sezgirligi: 0.55→11.11% miss, 0.60→16.67%, 0.65→22.22%, 0.70→33.33% — default 0.5 saqlangan.
- Verifikatsiya: targeted **21 passed**, regression `tests/speech tests/observability tests/cli/test_wake_cmd.py` **1425 passed / 1 skipped**, probe **11/11** (`PROBE_OK`, simulated), ruff `All checks passed!`, py_compile rc 0. **Yangi 10+ owner-run real-mic urinishlari NOT VERIFIED** — protocol `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md` egasi uchun tayyor; live wake listener (PID 4900/26976, `--no-keep-awake`, `keep_awake=false`) read-only kuzatildi va to'xtatilmadi.
- Config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o'zgarmagan; evidence `docs/master_blueprint_v1.0/evidence/OJ-P8-M02/20261223-083608/`.

### Performance baseline holati (OJ-P12-M01 natijasi)

- Yangi `src/openjarvis/bench/perf_gate.py` va `jarvis bench perf` CLI (`src/openjarvis/cli/bench_cmd.py`).
- 6 scenario (`direct`, `sse`, `planner_tool`, `voice_synthetic`, `browser`, `vision`), 5 sample + 1 warmup, P50/P95/mean/min/max, prompt/completion token (mavjud bo‘lsa), conditions, RAM, config SHA-256/mtime, git HEAD, `/api/ps` before/after.
- 2 live run (API PID 6416, `qwen3.5:4b`, CPU-only): run1 211.9 s, run2 161.1 s; ikkalasi 6/6 PASS, 0 errors, gate PASS.
- P95 run1/run2 (ms): direct 14734.6/10866.9, sse 16108.0/5207.9, planner_tool 0.086/0.104, voice_synthetic 612.9/683.3, browser 39.7/34.1, vision 1523.5/1603.5. Default P95 budget: 30000/20000/180000/60000/15000/180000 ms.
- Gate FAIL shartlari: errors/no samples, missing scenario, P95 > budget, `/api/ps` `size_vram != 0` (`vram_offload_detected`); subset run `partial: true` bilan belgilanadi; simulated mode `simulated: true`.
- `/api/ps` run’lardan keyin: `qwen3.5:4b`, `size_vram=0`, `all_cpu_only=true`; config SHA-256 o‘zgarmagan.
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P12-M01/20261222-211031/` (`run1.json`, `run2.json`, `run_comparison.json`, `preflight.json`, `post_stop.json`, `run1_initial_failed.*` halol saqlangan).

### Reliability va recovery holati (OJ-P12-M02 natijasi)

- Full regression: collect-only 15,613 collected / 40 deselected / 0 error (50.04 s); initial full `-n auto` 3 failed / 15,396 passed / 218 skipped (1035.00 s); final rerun (`junit-rerun.xml`) **15,400 passed, 218 skipped, 0 failed, 0 error** (791.37 s / 13:11, driver 801.15 s, rc 0).
- 2 deterministik failure (`KeyError: 'receipts'`) root cause: `--tools` bilan aniq tanlangan tool’lar direct-chat fast-path’da planner’ni chetlab o‘tardi; tuzatish `explicit_tools` flag (`ask.py` → `JarvisAgent` → `IntelligencePipeline` → `_direct_chat_eligible`) va regressiya testi `test_explicit_tools_keep_the_model_planner`.
- 1 xdist flaky (`test_cursor_position_and_same_point_move_verify`): standalone 3/3 PASS (4.23/5.23/4.48 s); sabab real OS pointer’ni tashqi jarayon o‘zgartirishi; test bounded 3 urinish bilan mustahkamlandi, desktop live 10/10 PASS.
- Skip tasnifi (218): platform/OS/symlink 139, optional dependency 48, credential/lokal config 22, collector skipped 4, kutilgan muhit 5.
- Recovery smoke: API 2/2 start/stop (ready 23.87 s / 16.75 s), GUI/Vite 2/2 start/stop (ready 2.13 s / 1.09 s), Playwright 2/2 cycle 0 xato; `/v1/status` 200 overall `UNKNOWN` (gui heartbeat yo‘q; 4 READY / 2 STANDBY / 1 UNKNOWN); `tests/speech/test_recovery_mission7.py` 16 passed.
- Config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` preflight = post-state; `/api/ps` `qwen3.5:4b size_vram=0 context_length=16384`; ruff 12 oldindan mavjud E501/I001 (yangi qatorda 0), py_compile rc 0.
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P12-M02/20261222-214009/`.

### Tool capability contract holati (OJ-P2-M02 natijasi)

- `scripts/tool_contract_matrix.py` va generatsiya qilingan `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md`: 91 advertised row (`build_tools_list()` + live registries) — 59 direct ToolSpec schema valid, 2 aggregate surface (`browser`, `desktop`), 30 channel adapter; 61 consequential / 30 read; `--check` natijasi `MATRIX_OK: 91 advertised rows, 61 consequential, 30 read, 59 valid schemas`.
- `src/openjarvis/security/capabilities.py`: `READ_ONLY_CAPABILITIES` (`file:read`, `memory:read`, `network:fetch`), `tool_risk_level()`, `ADVERTISED_SURFACE_CAPABILITIES` (browser→`network:fetch`, desktop→`system:admin`, 30 channel→`channel:send`); `scripts/tool_inventory.py` endi `approval_required` maydonini beradi.
- `src/openjarvis/tools/_stubs.py`: `ToolExecutor.execute` early-validation failed receipt yozadi — noma'lum/bo'sh tool (`tool_unavailable`) va invalid JSON/non-object arguments, boundary-guard scalar rewrite ham (`invalid_input`); mavjud content/success xulqi saqlangan.
- Testlar: `tests/tools/test_tool_contract_matrix.py` va `tests/tools/test_tool_inventory.py` (matrix completeness/partition/canonical agreement/schema/doc sync/CLI, unknown/blank/invalid arguments receipts, approval bypass: callback yo'q, non-interactive, denied, raising callback, changed-argument preapproval, replay, capability denial, `enforce_confirmation=False` skipped record); targeted 308 passed, broader 3088 passed / 82 skipped, ruff All checks passed, py_compile rc 0.
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P2-M02/20261223-083212/`.

### Runtime status holati (OJ-P9-M02 natijasi)

- Yangi `src/openjarvis/observability/status_registry.py`: states `READY/STANDBY/DEGRADED/FAILED/UNKNOWN`; 7 komponent (`api`, `ollama`, `gui`, `wake`, `memory`, `browser`, `vision`); atomik per-component JSON `<OPENJARVIS_HOME>/status/registry/<name>.json`; `DEFAULT_TTL=120`, `HEARTBEAT_TTL=30`; stale/malformed/oversized/future → `UNKNOWN`; reason/details `redact_text` bilan sanitized.
- Feature flag `OPENJARVIS_STATUS_PUBLISHER=0/false/off/no/disabled/none` barcha yozuvlarni va doctor status qatorlarini o‘chiradi. Read-only snapshot/doctor directory yaratmaydi.
- `GET /v1/status` (`source=gui`, `refresh`): `api` heartbeat har so‘rovda, `?source=gui` `gui` heartbeat; snapshot xatosi 500 emas, 200 honest `overall:"UNKNOWN"`.
- Doctor: `Status: <name>` qatorlari (`READY→ok`, `FAILED→fail`, qolgani `warn`) va verifier details’ida fresh registry evidence.
- GUI: `SystemPanel.tsx` `Components` bo‘limi overall + 7 qator state/reason, 3s polling.
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P9-M02/20261222-204047/`.

## 6. Doctor va diagnostics

- `openjarvis.cli doctor --json` exit code **0**.
- Fresh live holat: jami **81 check**: **22 OK**, **56 WARN**, **3 INFO**, **0 FAIL** (5 status READY ok, wake/browser STANDBY warn).
- Stale holat (API/GUI to‘xtagach 36s+): **81 check**: **20 OK**, **58 WARN**, **3 INFO**, **0 FAIL** — `Status: api`/`gui` `UNKNOWN - stale ... ttl 30s`.
- WARN sabablari: optional engine’lar mavjud emas/sozlanmagan, wake/browser STANDBY va boshqa optional konfiguratsiya; runtime status endi dalil bo‘lsa `READY/DEGRADED/FAILED`, dalil yo‘q/stale bo‘lsa `UNKNOWN` ko‘rsatadi.
- Doctor JSON nusxalari: `evidence/OJ-P9-M02/20261222-204047/doctor_before.json`, `doctor_after.json`, `doctor_after_fresh.json`.
- `OJ-P13-M02` read-only doctor (evidence `evidence/OJ-P13-M02/20261223-161200/doctor.json`, rc 0): **81 check — 16 OK, 62 WARN, 3 INFO, 0 FAIL**; `status.json` (rc 0, `readonly=true`) `overall_status="unverified"`, barcha komponentlar `unknown` (live `status/` directory yo‘q — honest UNKNOWN).
- “0 FAIL” “hammasi tayyor” degani emas: 56–62 WARN ochiq.

## 7. Test evidence

| Test to‘plami | Natija | Sana / izoh |
|---|---|---|
| Test fayllari inventari | **932** `test_*.py` fayl | `OJ-P13-M02` preflight (P13-M02 missionlar davomida qo'shilgan testlar; `OJ-P12-M02` preflightda 926, P2-M02 yakunida 927 edi) |
| Full canonical suite (oldingi) | **15,264 passed**, 2 xdist flaky (standalone passed), **218 skipped**, 288 s | Oldingi runtime acceptance |
| Orchestration suite | **479 passed**, 45.63 s | M6 |
| Direct-chat fast-path | **5 passed** | M6 |
| Browser live | **28 passed**, 47.69 s | M3 |
| Browser suite | **330 passed, 1 skipped**, 67.92 s | M3 |
| M4 targeted suite | **1,368 passed, 13 skipped** | M4 |
| Desktop/everyday integration | **14 passed** | M4 |
| Voice suite (oldingi) | 1,299 passed, 1 skipped | Oldingi acceptance |
| Vision suite (oldingi) | 64 passed | Oldingi acceptance |
| M7 full pytest run (eski) | TO‘XTATILGAN (6% da) — endi superseded | `OJ-P12-M02` final rerun: **15,400 passed, 218 skipped, 0 failed, 0 error** (13:11) |
| Doctor | exit 0; 81 check (fresh: 22 ok / 56 warn / 3 info / 0 fail) | OJ-P9-M02 |
| Status registry targeted (`tests/observability/test_status_registry.py`, `tests/server/test_status_routes.py`, `tests/cli/test_doctor_status.py`) | **27 passed** | OJ-P9-M02 |
| Status doctor/observability regression subset | **224 passed** | OJ-P9-M02 |
| `tests/server/test_routes.py` | **97 passed** | OJ-P9-M02 |
| Frontend `tsc --noEmit` | rc 0 | OJ-P9-M02 |
| Performance gate targeted (`tests/bench/test_perf_gate.py`) | **19 passed** | OJ-P12-M01 |
| Performance + bench/CLI/observability/server regression subset | **295 passed** (27.36 s) | OJ-P12-M01 |
| `ruff check` performance changed files | All checks passed | OJ-P12-M01 |
| Full suite collect-only | **15,613 collected, 40 deselected, 0 error** (50.04 s) | OJ-P12-M02 |
| Full suite initial `-n auto` | 3 failed, 15,396 passed, 218 skipped (1035.00 s) | OJ-P12-M02 (halol saqlangan) |
| Full suite final rerun `-n auto` | **15,400 passed, 218 skipped, 0 failed, 0 error** (791.37 s / 13:11, rc 0) | OJ-P12-M02 |
| Targeted regression (`test_direct_chat_fast_path`, browser & desktop workflow) | **23 passed** (22.22 s) | OJ-P12-M02 |
| Desktop live (`tests/tools/test_desktop_live.py`) | **10 passed** (16.01 s) | OJ-P12-M02 |
| Wake recovery (`tests/speech/test_recovery_mission7.py`) | **16 passed** (1.73 s) | OJ-P12-M02 |
| Tool contract targeted (`test_tool_contract_matrix.py`, `test_tool_inventory.py`, `test_stubs.py`, security confirmation, permissions, receipts) | **308 passed, 2 warnings** | OJ-P2-M02 |
| Tool/security broader regression (`tests/tools`, `tests/security`, permissions, receipts, absent tool action) | **3088 passed, 82 skipped** | OJ-P2-M02 |
| Contract matrix check (`scripts/tool_contract_matrix.py --check`) | `MATRIX_OK: 91 advertised rows, 61 consequential, 30 read, 59 valid schemas` | OJ-P2-M02 |
| `ruff check` P2-M02 changed files | All checks passed; py_compile rc 0 | OJ-P2-M02 |
| Voice acceptance targeted (`tests/speech/test_wake_live.py`) | **21 passed** | OJ-P8-M02 (simulated edges) |
| Voice/wake regression (`tests/speech tests/observability tests/cli/test_wake_cmd.py`) | **1425 passed, 1 skipped** | OJ-P8-M02 |
| Voice acceptance probe (`probe_wake_acceptance.py`) | **PROBE_OK 11/11** (simulated; real mic ochilmadi) | OJ-P8-M02 |
| Fresh full suite (`pytest tests -n auto -q --tb=short`, JUnit) | **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total, rc 0) | OJ-P13-M02 (barge fix’dan keyin; release gate yashil) |
| Speech suite (`pytest tests/speech -q --tb=short`) | **1315 passed, 1 skipped, 0 failed** (43.41 s pytest / 46.66 s driver; rc 0) | OJ-P13-M02 (`speech_pytest.log`, `speech_pytest_run.json`; barge fix + Kokoro pythonw fix) |
| Former failing nodeid standalone rerun (xdist’siz) | **7 passed, 0 failed** | OJ-P13-M02 (`pytest_failed_rerun.json`; root-cause fixlardan keyin) |
| Skip tasnifi (219) | platform/OS/symlink 140, optional dependency 48, credential/local config 22, expected env 5, collector skipped 4 | OJ-P13-M02 (`skip_classification.json`) |
| Doctor / status (read-only) | doctor rc 0: 81 check (16 ok / 62 warn / 3 info / 0 fail); status rc 0: `readonly=true`, `overall_status="unverified"` | OJ-P13-M02 |

## 8. Runtime va acceptance dalillari

### 8.1 Direct-chat fast path (M6)

- `Reply with only: ok`: direct Ollama cold **11.547 s**, warm **0.215 s**.
- API non-stream trivial: **26.074 s**; `plan_ms≈20.656 ms`; `agent=simple`.
- API SSE trivial: **5.717 s** total; first content **5.716 s** (bitta chunk).
- API calculator tool: **99.068 s**; prompt 9,287 token; `verified_tools=1`; `tool_evidence=verified`.
- Oldingi latency: 19.4–34.7 s; fast path qisqa chatda planner overhead’ni kamaytirdi.

### 8.2 Voice synthetic loop (M2)

| Bosqich | Natija |
|---|---|
| Wake score | 0.536 |
| `wake_confirm` | 7,047 ms |
| STT | “What is two plus two?” — 5,968.99 ms |
| LLM reply | 10,827.999 ms |
| Kokoro TTS (`bm_george`) | 3,563 ms |
| Playback | 3,031 ms |
| Total | **21,516 ms** |
| Stop command | Tanildi |
| Yakuniy holat | `failures=0`, `STANDBY/listening`, `keep_awake=false` |

`OJ-P8-M02` (DONE): tarixiy owner-run real-mic diagnostikasi (22 session, 36 wake trial, 104 turn; false-wake proxy 3 = 8.33%) va simulated software qamrovi (DEGRADED, silent capture, stop-over-reply, keep-awake, privacy-safe aggregate; probe `PROBE_OK` 11/11) mavjud. **Yangi 10+ owner-run real-mic urinishlari NOT VERIFIED** — egasi ishtiroki talab qilinadi (`docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md`).

### 8.3 GUI (M5)

- 7 route: `/`, `/dashboard`, `/data-sources`, `/agents`, `/logs`, `/settings`, `/get-started`.
- Natija: **0 console error**, **0 page error**, **0 HTTP≥400**, **0 failed request**.
- Screenshot’lar: `C:/Users/i7/AppData/Local/Temp/opencode/m5_gui_views`.
- GUI Vite server 5173 HTTP 200.

### 8.4 Computer / safety (M4)

- Read-only CLI probe’lari exit 0.
- Isolated plan probe: unknown primitive → **`BLOCKED`** (`max_safety_level=3`).
- `file_write` → **`AWAITING_APPROVAL`** (plan hash bilan).
- Oldingi Notepad E2E: open → type → save → reopen → read-back verified.
- Yopilgan muammo: interaktiv UIA grounding stale element ID bilan beqarorligi `OJ-P4-M02` da yopildi — cache invalidation, `stale_element_id` ajratilishi, exact-target recovery, identity guard, bounded re-observe/retry (max 3, clamp 1..5) va fokus precheck; exhausted stale grounding `BLOCKED`/`not_verified`; evidence `evidence/OJ-P4-M02/20261223-095831/`.

### 8.5 Browser (M3)

- Playwright Chromium real backend: navigate/read/click/type/fill/extract/screenshot/search.
- Live testlar: 28 passed; browser suite: 330 passed, 1 skipped.
- Browser extension bridge mavjud emas — bu mahsulot chegarasi, yashirin nuqson emas.

### 8.6 Vision (oldingi acceptance + OJ-P5-M02)

- 64 test passed (oldingi); 1920×1080 capture; OCR 72 qator.
- CLI `vision status` exit 0; `vision_screen` tool `/v1/tools` ro‘yxatida.
- `OJ-P5-M02` yakunlandi: region crop, OCR confidence, OCR-first fallback, bounded timeout/retry (max 2), trace timings; targeted 39 passed, vision regression 136 passed, probe `PROBE_OK` 11/11 check (real capture/OCR + simulated model; VLM live QA NOT VERIFIED).
- Screen model QA sekinligi saqlanadi: M6 CPU-only baseline ~129.75 s (+8.1% 120 s budjetdan) hujjatlashtirilgan chetlanish; OCR-first text-heavy ekranlarda model chaqiruvsiz ishlaydi; evidence `evidence/OJ-P5-M02/20261223-080609/`.

### 8.7 CLI / Goals / Tasks / Ops / Memory

- Read-only probe’lar: `context status`, `goals --json list`, `task list`, `ops status`, `computer status/windows`, `vision status`, `memory stats` — exit code 0.
- `memory` config enabled/local; live step memory `used=true`; SQLite DB `C:/Users/i7/.openjarvis/memory.db`.

### 8.8 Runtime status (OJ-P9-M02)

- Live `/v1/status` (API probe, PID 5340): overall `UNKNOWN` — api/ollama/memory/vision `READY`, wake/browser `STANDBY`, gui `UNKNOWN` (heartbeat yo‘q).
- Live `/v1/status?source=gui`: overall `READY` — 7 komponent fresh (5 READY, 2 STANDBY, 0 UNKNOWN).
- Stale TTL probe (isolated home): `READY` ttl 0.2s → 0.35s keyin `UNKNOWN` (`stale: true`).
- Doctor fresh: 81 check (22 ok, 56 warn, 3 info, 0 fail); status 7 qator (5 READY ok, 2 STANDBY warn).
- GUI Playwright: Components bo‘limi overall + 7 qator; 0 console/page error, 0 failed request; screenshot `gui_status_panel.png`.
- Eski status fayllari (`status/browser_automation.json`, `status/computer_intelligence.json`) SHA-256 before/after bir xil; yangi registry 7 fayl `status/registry/` ichida. API/GUI to‘xtagach `api`/`gui` 30s TTL bilan honest `UNKNOWN` bo‘ladi.

### 8.9 Performance baseline (OJ-P12-M01)

| Scenario | Run1 P50 / P95 (ms) | Run2 P50 / P95 (ms) | Budget (ms) | M6 baseline (ms) | Status |
|---|---:|---:|---:|---:|---|
| direct | 12151.8 / 14734.6 | 10151.4 / 10866.9 | 30000 | 215 | PASS |
| sse | 5173.5 / 16108.0 | 3634.5 / 5207.9 | 20000 | 5717 | PASS |
| planner_tool | 0.018 / 0.086 | 0.037 / 0.104 | 180000 | 99068 | PASS |
| voice_synthetic | 544.1 / 612.9 | 594.2 / 683.3 | 60000 | 21516 | PASS |
| browser | 29.3 / 39.7 | 30.1 / 34.1 | 15000 | — | PASS |
| vision | 1298.8 / 1523.5 | 1342.0 / 1603.5 | 180000 | 129750 | PASS |

- Run1 211.9 s, run2 161.1 s; ikkalasi gate PASS, 0 errors; `planner_tool`/`voice_synthetic`/`browser`/`vision` komponent-darajasida (`conditions` da aniq yozilgan), `direct`/`sse` real model chaqiruvi.
- `sse` run1 P95 16108 ms budget 20000 ms ning ~80% i; CPU-only 4B variansiga sezgir (run2 5207.9 ms).
- Birinchi live urinish assertion xatosi (`'42.0'` vs `'42'`) sababli FAIL bo‘ldi; `run1_initial_failed.*` da saqlangan, keyin tuzatilib qayta ishga tushirilgan.
- `/api/ps` run’lardan keyin: `qwen3.5:4b`, `size_vram=0`, `size=3661616904`, `all_cpu_only=true`; post-stop `context_length=16384`.
- Config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`, mtime `2026-12-22T12:13:39.933544+00:00` — preflight/after bir xil.
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P12-M01/20261222-211031/`.

### 8.10 Voice real-mic acceptance (OJ-P8-M02)

- Tarixiy real-mic (owner-run, read-only): 22 session, 36 wake trial, 104 turn; wake score min/median/max 0.522/0.765/0.996 (0 < 0.5); false-wake proxy 3 (8.33% wake trials, 2.88% turns); stop/exit 6/8; `wake_confirm` n=30; `session_end` 15 (2 failures>0, jami 5).
- Threshold/confirm: default 0.5 va `"Yes?"` o'zgarmadi; sensitivity 0.55/0.60/0.65/0.70 → 4/6/8/12 miss (11.11/16.67/22.22/33.33%).
- Software: `DEGRADED` (failed+degraded, `failures=0`), silent capture empty-capture, stop-over-reply clean session end, keep-awake false, privacy-safe aggregate; probe `PROBE_OK` 11/11.
- **Yangi 10+ owner-run real-mic trials NOT VERIFIED**; evidence `docs/master_blueprint_v1.0/evidence/OJ-P8-M02/20261223-083608/`; protocol `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md`.

### 8.11 Reliability, flake recovery & full regression (OJ-P12-M02)

- Final full rerun: **15,400 passed, 218 skipped, 0 failed, 0 error** (13:11); initial run'dagi 3 failure sababi bilan ajratildi (2 deterministik fast-path regression, 1 xdist flaky desktop cursor); standalone 3/3 PASS.
- Recovery smoke: API start/stop 2/2, GUI/Vite start/stop 2/2, Playwright title `OpenJarvis` 0 xato; wake recovery testlari 16 passed; live wake listener smoke paytida yo'q edi (21:45:24 lokalda `stop_commands=1` bilan tabiiy tugagan), final full rerun paytida 08:11:11 lokalda `pythonw ... wake assist --no-keep-awake` qayta ishga tushgan (post-state PID 26976/4900, `keep_awake=false`).
- Post-state: Ollama `qwen3.5:4b`, `size_vram=0`, `context_length=16384`; config SHA-256 o'zgarmagan; git porcelain 705 (339 modified, 366 untracked, 0 staged); wake listener `--no-keep-awake` bilan ishlayapti.
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P12-M02/20261222-214009/`.

### 8.12 Final product acceptance va release sign-off (OJ-P13-M02 — DONE)

- **Qaror: `RELEASE ACCEPTED` — `OJ-P13-M02` DONE (egasi yozma ruxsati).** Mission scope’idagi barcha tekshiruvlar bajarildi: final checklist 20/20 PASS, 6/6 gate PASS, 22-bo‘lim traceability (22/22; 13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED), blocker ro‘yxati (0 open), release notes/changelog, final acceptance report, rollback tasdig‘i, fresh full suite va speech suite yashil; FA-12 owner accepted-risk note bilan PASS, FA-20 PASS.
- **Barge-in fix (real-mic):** root cause — echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop ajratilmasligi va “to‘xta” matcherda yo‘qligi. Fix: `src/openjarvis/speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` (barge STT hotwords `Stop, toxta`, echo ichidagi stop span, `min_speech_seconds` 0.18 → 0.09 s, `to'xta`/`toxta`/`to'xtang`/`to'xtating`/`Stop, Jarvis`/`stopped` matcherlari); testlar `tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py`; speech suite **1315 passed / 1 skipped / 0 failed** (43.41 s; rc 0).
- **Real-mic acceptance (owner accepted-risk):** post-fix diagnostika sessiyasi `e8767a1b` — 3 wake, 3/3 barge `stop`/`whole`, `stop_classification="stop"`, `playback_status="interrupted"`, `failures=0`, `keep_awake=false`, `degraded=false`, holat `listening`. Egasi yozma tasdig‘i barge 5/5 ishlaganini va avvalgi 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari bajarilganligini qayd etadi hamda release ruxsat beradi. **Halol cheklov:** post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi. Batafsil: `real_mic_acceptance.json`.
- **Blocker recovery (avvalgi 7 full-suite failure root-cause va fix):** `ensure_registries_populated()` raw `importlib.reload` class identity/singleton’larni buzardi (`DesktopBackendError`, `browser._session`); shared `reload_preserving_identity` `src/openjarvis/core/registry.py` da qo‘shildi, `tool_resolver` va `tests/cli/_registry_reload.py` unga o‘tkazildi; `live_matrix` fixture registry’larni tozalaydi; `approval_store.py` init lock/timeout (`database is locked` flake); `tests/integration/test_live_http_execution.py` early-failure receipt contract’ga moslashtirildi (test-only); `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props).
- **Follow-up Kokoro TTS `pythonw` stdio fix:** hidden Startup listener (`pythonw.exe`, `sys.stdout`/`sys.stderr=None`) da Kokoro importida loguru `TypeError: Cannot log to objects of type 'NoneType'` berardi; `src/openjarvis/speech/kokoro_tts.py` da `_DiscardStream` + `_guard_missing_stdio()` import paytida qo'llanildi; regression test `tests/speech/test_tts_backends.py::test_kokoro_import_survives_missing_stdio_under_pythonw`; `pythonw.exe` probe `health=True`, `warm=True`, synth 117,644 bytes / 2.450 s @ 24000 Hz. Egasi listener'ni qayta ishga tushirdi (PIDs `[9160, 19044]`).
- **Fresh full suite** (`pytest tests -n auto -q --tb=short --junitxml=...`, barge fix’dan keyin): **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total, rc 0). Former failing 7 nodeid standalone rerun: **7 passed / 0 failed**. `BLK-P13M02-01`/`-02`/`-03` **resolved**.
- **Skip tasnifi (219)**: platform/OS/symlink 140, optional dependency 48, credential/local config 22, expected env 5, collector skipped 4.
- **FA-12 (Majburiy `Ha`) — `PASS` (owner accepted-risk note)**: sintetik voice loop va tarixiy owner-run real-mic diagnostikasi (22 session / 36 wake trial / 104 turn) o‘zgartirilmagan holda amal qiladi; post-fix real-mic barge diagnostics 3/3 + egasi 5/5 yozma tasdig‘i; post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o‘lchanmadi (owner attested earlier).
- **TOP tasdiqlar**: routing invariantlari **10/10 true** (`qwen3.5:4b` CPU-only, `qwen3.5:2b` default-off, `qwen3.5:9b` explicit-only); config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) o‘zgarmagan; live DB snapshot P13-M01 post-state bilan mos (`live_db_snapshot_matches_p13m01=true`); API 8000 / GUI 5173 yopiq, Ollama 11434 ochiq, `/api/ps` `qwen3.5:4b` (`size_vram=0`), wake PIDs `[9160, 19044]`; rollback/backup tayyor (`OJ-P0-M03`); docs consistency PASS; manifest fixed-point `True`.
- **Blocker’lar**: 0 open blocker; `BLK-P13M02-01` (Critical, FA-12) owner written accepted-risk + barge fix bilan resolved; `BLK-P13M02-02` (Critical, avvalgi full suite failure’lari) va `BLK-P13M02-03` (High, capability matrix doc sync) resolved. Source/test o‘zgarishlari: blocker recovery, Kokoro pythonw fix, barge fix; live app config/DB o‘zgarmadi.
- **Progress:** weighted **100.00%**; DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0; P13 100.00% (weighted 5.00).
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`.

## 9. Repository tuzilmasi (qisqa)

- **Backend:** 40+ package `src/openjarvis/` ichida; asosiy: `agents`, `intelligence`, `orchestration`, `engine`, `tools`, `computer`, `vision`, `speech`, `memory`, `context`, `goals`, `tasks`, `ops`, `security`, `server`, `sessions`, `traces`, `telemetry`, `learning`, `channels`, `connectors`, `mcp`, `skills`, `workflow`, `system`, `evals`, `cli`.
- **Frontend:** React 19.3, Vite 8.3, TypeScript 7.0, Tailwind 4.3, React Router 8.5, Tauri 2.12, Vitest 5.1; nomi `openjarvis-chat` 1.0.1.
- **CLI:** 69 fayl, Typer; `python -m openjarvis.cli --help` command ro‘yxati ishlaydi.
- **Tests:** 932 test fayli (`OJ-P13-M02` preflight; `OJ-P12-M02` preflightda 926 edi); default pytest marker `not live and not cloud and not hub`.
- **Oldingi hujjatlar:** root’dagi `JARVIS_*.md` (o‘zgartirilmadi); `src.zip` eski arxiv va source-of-truth emas.

## 10. Hal qilingan eski ziddiyatlar

| Eski da’vo | Audit xulosasi |
|---|---|
| `src.zip` da Computer Engine, Vision, wake yo‘q | `src.zip` eski arxiv; faol repo’da `computer/` 11 fayl, `vision/` 7 fayl, `speech/_wake_*.py` mavjud va test/runtime dalillari bor |
| Voice live wake NOT VERIFIED | 2026-12-22 sintetik live sikl verified; 2026-12-23 owner written attestation + post-fix barge diagnostics 3/3 (accepted-risk note: post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi) |
| Browser bridge disconnected | Extension bridge repo’da yo‘q; Playwright real backend va live testlari mavjud |
| 15,266 passed, 0 failed | Aniq oldingi natija: 15,264 passed, 2 xdist flaky (standalone passed), 218 skipped |
| Doctor hammasi yashil | 81 check: 0 FAIL, lekin 56 WARN (optional engine/konfiguratsiya + STANDBY komponentlar); runtime status endi dalilga asoslangan |
| `/v1/sessions` ishlaydi | Auditda nuqson tasdiqlangan edi; `OJ-P10-M02` da canonical store bilan tuzatildi (before/after evidence `evidence/OJ-P10-M02/20261222-201908/`) |
| Runtime status doim `UNKNOWN` | `OJ-P9-M02` dan keyin har komponent real holatni yozadi; dalil bo‘lsa `READY/STANDBY/DEGRADED/FAILED`, dalil yo‘q/stale bo‘lsa `UNKNOWN` (evidence `evidence/OJ-P9-M02/20261222-204047/`) |
| P95 va performance regression gate yo‘q | `OJ-P12-M01` da `jarvis bench perf` (6 scenario, 2 live run gate PASS) va `/api/ps` `size_vram=0` tekshiruvi qo‘shildi (evidence `evidence/OJ-P12-M01/20261222-211031/`) |
| Full regression ishonchsiz (xdist flaky) | `OJ-P12-M02` da final rerun 15,400 passed / 218 skipped / 0 failed / 0 error; 2 deterministik fast-path bug va 1 flaky desktop cursor tuzatildi (evidence `evidence/OJ-P12-M02/20261222-214009/`). `OJ-P13-M02` barge fix’dan keyin fresh full suite **0 failed / 15,650 passed / 219 skipped / 0 error** (15,869 total, rc 0; 7/7 former failing nodeid standalone passed; speech suite 1315 passed / 1 skipped; evidence `evidence/OJ-P13-M02/20261223-161200/`); release accepted |

## 11. Hozirgi blocker va ochiq ishlar

| ID | Ochiq ish | Mission | Ta’sir |
|---|---|---|---|
| B-01 | `/v1/sessions` canonical store parity | `OJ-P10-M02` (DONE — evidence `evidence/OJ-P10-M02/20261222-201908/`) | Yopildi; session API canonical store bilan ishlaydi |
| B-02 | Backup/rollback rehearsal | `OJ-P0-M03` (DONE — evidence `evidence/OJ-P0-M03/20261222-200531/`) | Yopildi; `OJ-P10-M02` dependency gate ochildi |
| B-03 | Runtime status publisher yo'q; `UNKNOWN` ko'p | `OJ-P9-M02` (DONE — evidence `evidence/OJ-P9-M02/20261222-204047/`) | Yopildi; 7 komponent registry, doctor/GUI/API honest status |
| B-04 | Full regression current run yakunlanmagan | `OJ-P12-M02` (DONE — evidence `evidence/OJ-P12-M02/20261222-214009/`) | Yopildi; 15,400 passed / 218 skipped / 0 failed / 0 error (13:11), recovery smoke PASS |
| B-05 | P95 va performance regression gate yo‘q | `OJ-P12-M01` (DONE — evidence `evidence/OJ-P12-M01/20261222-211031/`) | Yopildi; 6 scenario P50/P95, 2 run gate PASS, `size_vram=0` |
| B-06 | Desktop stale-ID recovery | `OJ-P4-M02` (DONE — evidence `evidence/OJ-P4-M02/20261223-095831/`) | Yopildi; stale-ID recovery, bounded retry, identity guard va fokus precheck mavjud; targeted 13 passed, computer 277 passed / 2 skipped |
| B-07 | Tool capability contract matritsasi | `OJ-P2-M02` (DONE - evidence `evidence/OJ-P2-M02/20261223-083212/`) | Yopildi; 91 advertised tool matritsasi, risk/approval ajratildi, schema va approval bypass testlari mavjud |
| B-08 | Receipt/synthesis consistency hardening | `OJ-P7-M02` (DONE — evidence `evidence/OJ-P7-M02/20261223-105130/`) | Yopildi; verification-claim qoidasi, coordinator caveat, research unknown citations, relevance `cited_unretrieved`, summary limitations va trace `evidence` bloki; fail-before 16 failed -> 19 passed, regression 159 passed, broad 618 passed, probe `PROBE_OK` (simulated) |
| B-09 | Channels/connectors/MCP inventari | `OJ-P11-M01` (DONE — evidence `evidence/OJ-P11-M01/20261223-111412/`) | Yopildi; read-only inventar: 30 kanal, 27 connector, 6 MCP modul, 20 bundled skill; in-process endpointlar 200; suite 1948 passed / 6 skipped / 10 deselected; hech bir integratsiya sozlanmagan; real credential talab qiladiganlar NOT VERIFIED; live API 8000 yopiq edi |
| B-10 | Final A–G va release sign-off | `OJ-P13-M01` (DONE — evidence `evidence/OJ-P13-M01/20261223-090317/`; A–G 7/7 PASS, 65/65 check), `OJ-P13-M02` (**DONE** — evidence `evidence/OJ-P13-M02/20261223-161200/`; FA-12 PASS owner accepted-risk note bilan; fresh full suite 0 failed; qaror **RELEASE ACCEPTED**) | A–G va release sign-off yopildi; 0 open blocker |
| B-14 | FA-12 owner-run real-mic trials | `OJ-P13-M02` **resolved** (`BLK-P13M02-01` resolved) | Barge fix + post-fix real-mic diagnostics 3/3 `stop`/`whole` (`e8767a1b`) + egasi 5/5 yozma tasdig‘i va release ruxsati (accepted-risk); post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi; `real_mic_acceptance.json`; agent did not stop wake listener (owner restarted for TTS fix: PIDs `[9160, 19044]`) |
| B-15 | Fresh full suite 0 failed | `OJ-P13-M02` **resolved** (`BLK-P13M02-02`, Critical) | Barge fix’dan keyin **0 failed / 15,650 passed / 219 skipped / 0 error** (15,869 total, rc 0); speech suite 1315 passed / 1 skipped; 7/7 former failing nodeid standalone passed; root causes: registry reload class identity + browser singleton, matrix fixture ordering, `approval_store` sqlite init lock, live HTTP test expectations |
| B-16 | Tool capability matrix doc sync | `OJ-P13-M02` **resolved** (`BLK-P13M02-03`, High) | `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props); `test_generated_matrix_document_is_in_sync` passed |
| B-13 | Vision latency & reliability hardening | `OJ-P5-M02` (DONE — evidence `evidence/OJ-P5-M02/20261223-080609/`) | Yopildi; region crop, OCR confidence, OCR-first fallback, bounded timeout/retry, trace timings; targeted 39 passed, vision regression 136 passed; probe `PROBE_OK` 11/11 (real capture/OCR + simulated model); VLM live QA NOT VERIFIED, M6 129.75 s chetlanish hujjatlashtirilgan |
| B-12 | Extensibility/plugin contract & MCP pilot | `OJ-P11-M02` (DONE — evidence `evidence/OJ-P11-M02/20261223-115919/`) | Yopildi; manifest contract, untrusted adapter, schema validation, approval/allowlist, crash/timeout isolation; targeted 45 passed, regression 338 passed, broad 2604 passed / 33 skipped / 0 failed; probe `PROBE_OK` (simulated local fixture, 10/10 check); real third-party/cloud/credential MCP NOT VERIFIED |
| B-11 | File/workspace automation safety hardening | `OJ-P6-M02` (DONE — evidence `evidence/OJ-P6-M02/20261223-101840/`) | Yopildi; atomic write, traversal/junction/ADS blocked, approval plan-hash binding va failed read-back `not_verified`; targeted 191 passed / 53 skipped, computer 277 passed / 2 skipped, tools 1943 passed / 31 skipped, security 1085 passed / 52 skipped; probe `BLOCKED_SUCCESS_PROBE_OK` (simulated) |

## 12. Keyingi qadam

1. Hujjatlarni qabul qilish (ushbu to‘plam).
2. `OJ-P0-M03` rollback/backup rehearsali bajarildi (PASS; evidence `evidence/OJ-P0-M03/20261222-200531/`).
3. `OJ-P10-M02` session API repair bajarildi (PASS; evidence `evidence/OJ-P10-M02/20261222-201908/`).
4. `OJ-P9-M02` runtime status publisher va honest `UNKNOWN` reporting bajarildi (PASS; evidence `evidence/OJ-P9-M02/20261222-204047/`).
5. `OJ-P12-M01` performance baseline, P95 va regression gate bajarildi (PASS; evidence `evidence/OJ-P12-M01/20261222-211031/`).
6. `OJ-P12-M02` reliability, flake recovery va full regression gate bajarildi (PASS; final rerun 15,400 passed / 218 skipped / 0 failed, recovery smoke 2/2 + 2/2, wake recovery 16 passed; evidence `evidence/OJ-P12-M02/20261222-214009/`).
7. `OJ-P2-M02` capability/permission matrix va tool contract tests bajarildi (PASS; 91 advertised row / 61 consequential / 30 read / 59 valid schema; targeted 308 passed, broader 3088 passed / 82 skipped; evidence `evidence/OJ-P2-M02/20261223-083212/`).
8. `OJ-P4-M02` desktop UIA grounding, stale-ID recovery va retry policy bajarildi (PASS; fail-before 7 failed -> targeted 13 passed, computer 277 passed / 2 skipped, desktop tools 236 passed, `tests/tools` 1932 passed / 30 skipped, probe PROBE_OK; evidence `evidence/OJ-P4-M02/20261223-095831/`).
9. `OJ-P6-M02` file/workspace/app automation safety hardening bajarildi (PASS; fail-before 7 failed -> 11 passed / 1 skipped, targeted 191 passed / 53 skipped, computer 277 passed / 2 skipped, tools 1943 passed / 31 skipped, security 1085 passed / 52 skipped, probe `BLOCKED_SUCCESS_PROBE_OK` simulated; evidence `evidence/OJ-P6-M02/20261223-101840/`).
10. `OJ-P7-M02` tool receipt, verification va synthesis consistency hardening bajarildi (PASS; fail-before 16 failed / 3 passed -> 19 passed, regression 159 passed, `tests/orchestration tests/traces` 618 passed, probe `PROBE_OK` simulated; evidence `evidence/OJ-P7-M02/20261223-105130/`).
11. `OJ-P11-M01` channels/connectors/MCP/skills inventory verification bajarildi (PASS; read-only: 30 kanal, 27 connector, 6 MCP modul, 20 bundled skill; in-process endpointlar 200; suite 1948 passed / 6 skipped / 10 deselected; live API 8000 va real credential integratsiyalar NOT VERIFIED; evidence `evidence/OJ-P11-M01/20261223-111412/`).
12. `OJ-P11-M02` extensibility/plugin contract & MCP pilot bajarildi (PASS; fail-before RC 2 -> targeted 45 passed, regression 338 passed, broad 2604 passed / 33 skipped / 5 deselected / 0 failed; real stdio lokal pilot probe `PROBE_OK` 10/10 check (simulated fixture); contract `OPENJARVIS_PLUGIN_MCP_CONTRACT.md`; evidence `evidence/OJ-P11-M02/20261223-115919/`).
13. `OJ-P5-M02` vision latency & reliability hardening bajarildi (PASS; region crop, OCR confidence, OCR-first fallback, bounded timeout/retry, trace timings; targeted 39 passed, vision regression 136 passed, probe `PROBE_OK` 11/11 check - real capture/OCR + simulated model; VLM live QA NOT VERIFIED; evidence `evidence/OJ-P5-M02/20261223-080609/`).
14. `OJ-P8-M02` real-microphone acceptance, wake tuning & barge-in bajarildi (PASS software + tarixiy real-mic: 22 session, 36 wake trial, 104 turn; false-wake proxy 3 = 8.33%; DEGRADED, silent capture, stop-over-reply, keep-awake false, privacy-safe aggregate; targeted 21 passed, regression 1425 passed / 1 skipped, probe `PROBE_OK` 11/11 simulated; **yangi 10+ owner-run real-mic trials NOT VERIFIED**; evidence `evidence/OJ-P8-M02/20261223-083608/`; protocol `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md`).
15. `OJ-P13-M01` final integration scenarios A–G bajarildi (PASS; A–G 7/7 PASS, 65/65 check; targeted 141 passed / 1 deselected; warm SSE 5606.6 ms budget ichida, restart 31.59 s, `/api/ps` `size_vram=0`; post-state toza; **real-mic owner-run trials NOT VERIFIED**; evidence `evidence/OJ-P13-M01/20261223-090317/`).
16. `OJ-P13-M02` final product acceptance va release sign-off — barge fix’dan keyin fresh full suite **0 failed / 15,650 passed / 219 skipped / 0 error** (15,869 total, rc 0; 7/7 former failing nodeid standalone passed; `BLK-P13M02-01`/`-02`/`-03` resolved) va speech suite **1315 passed / 1 skipped**; **DONE — RELEASE ACCEPTED** (egasi yozma ruxsati; FA-12 owner accepted-risk note bilan PASS, FA-20 PASS); final checklist 20/20 PASS, gate 6/6 PASS; 22-bo‘lim traceability 22/22 (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED); routing invariantlari 10/10; rollback tayyor; evidence `evidence/OJ-P13-M02/20261223-161200/`).

**Hozirgi qaror:** joriy weighted progress **100.00%** (DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0); mahsulot **RELEASE ACCEPTED** — `OJ-P13-M02` **DONE** (FA-12 owner accepted-risk note bilan PASS; post-fix real-mic barge 3/3 diagnostics + egasi 5/5 tasdig‘i; fresh full suite 0 failed / 15,650 passed / 219 skipped, speech suite 1315 passed / 1 skipped; 0 open blocker). Barcha 29 mission DONE.
