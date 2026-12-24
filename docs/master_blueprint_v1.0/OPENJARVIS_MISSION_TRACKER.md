# OPENJARVIS — MISSION TRACKER

**Master Development Blueprint v1.0 hamroh hujjati**

| Maydon | Qiymat |
|---|---|
| Versiya | v1.0 |
| Sana | 2026-12-23 |
| Repository | `C:/Users/i7/AppData/Local/OpenJarvis/src` |
| Branch / HEAD | `main` / `debe666` |
| Baseline snapshot | 718 porcelain entry (343 modified, 375 untracked, 0 staged; blocker recovery, Kokoro pythonw TTS fix va barge-in fix doirasida minimal source/test o‘zgarishlari: `src/openjarvis/core/registry.py`, `src/openjarvis/agents/tool_resolver.py`, `src/openjarvis/tools/approval_store.py`, `src/openjarvis/speech/kokoro_tts.py`, `src/openjarvis/speech/_conversation.py`, `src/openjarvis/speech/_barge_in.py`, `src/openjarvis/speech/_voice_pipeline.py`, `src/openjarvis/speech/_assistant_loop.py`, testlar (`tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py`, `test_tts_backends.py`), `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md`; yangi untracked: `tests/speech/test_wake_live.py`, `src/openjarvis/speech/_wake_acceptance.py`, `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md`, `docs/architecture/OJ-P13-M01_FINAL_INTEGRATION_SCENARIOS_PROTOCOL.md`; evidence papkasi untracked `docs/master_blueprint_v1.0/` ichida; `OJ-P13-M01` evidence ham untracked `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/` ichida; `OJ-P13-M02` evidence ham untracked `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` ichida) |
| Jami mission | 29 |
| Jami phase | 14 (Phase 0–13) |
| Weighted progress | **100.00%** |
| Keyingi mission | **—** (`OJ-P13-M02` **DONE** — **RELEASE ACCEPTED** (egasi yozma ruxsati; FA-12 owner accepted-risk note bilan PASS); barcha 29 mission DONE) |

> Status faqat evidence bilan o‘zgartiriladi. Ushbu tracker joriy mission natijalarini aks ettiradi; har bir `DONE` yozuvi evidence yo‘liga tayangan.

## 1. Status ta’riflari

| Status | Ball | Ma’nosi |
|---|---:|---|
| DONE | 100 | Acceptance criteria bajarilgan, evidence mavjud |
| READY | 50 | Dependency/tayyorgarlik bor, implementation/acceptance qolgan |
| NEXT | 0 | Birinchi navbatdagi mission; hali boshlanmagan |
| PLANNED | 0 | Dependency yoki resurs kutilmoqda |
| BLOCKED | 0 | Tashqi sabab yoki owner qarori kerak |

## 2. Progress snapshot

| Phase | Nomi | Weight | Mission soni | Phase score | Weighted |
|---|---|---:|---:|---:|---:|
| P0 | Source baseline and project control | 6% | 3 | 100.00% | 6.00 |
| P1 | Core architecture and orchestration | 8% | 2 | 100.00% | 8.00 |
| P2 | Capability registry and tool contracts | 8% | 2 | 100.00% | 8.00 |
| P3 | Memory and context engine | 8% | 2 | 100.00% | 8.00 |
| P4 | Computer control engine | 8% | 2 | 100.00% | 8.00 |
| P5 | Vision and screen understanding | 7% | 2 | 100.00% | 7.00 |
| P6 | Browser, file and app automation | 7% | 2 | 100.00% | 7.00 |
| P7 | Planning and multi-step execution | 9% | 2 | 100.00% | 9.00 |
| P8 | Voice and natural interaction | 8% | 2 | 100.00% | 8.00 |
| P9 | Security and trust boundaries | 7% | 2 | 100.00% | 7.00 |
| P10 | GUI and unified UX | 7% | 2 | 100.00% | 7.00 |
| P11 | Integrations and extensibility | 6% | 2 | 100.00% | 6.00 |
| P12 | Performance, reliability and recovery | 6% | 2 | 100.00% | 6.00 |
| P13 | Final integration and product acceptance | 5% | 2 | 100.00% | 5.00 |
| **Jami** | **14 phase** | **100%** | **29** | — | **100.00%** |

Formula: `c_i = Σ mission_score / mission_count`; `P = Σ (w_i × c_i) / 100`.

Hozirgi status taqsimoti: **DONE** = 29, **BLOCKED** = 0, **NEXT** = 0, **PLANNED** = 0, **READY** = 0.

## 3. Mission board

| # | Mission ID | Title | Phase | Status | Priority | Dependencies |
|---:|---|---|---|---|---|---|
| 1 | `OJ-P0-M01` | Repository baseline, invariants & non-destructive snapshot | Phase 0 | **DONE** | Critical | — |
| 2 | `OJ-P0-M02` | Master Blueprint v1.0 documentation baseline | Phase 0 | **DONE** | Critical | OJ-P0-M01 |
| 3 | `OJ-P0-M03` | Rollback, backup & evidence retention rehearsal | Phase 0 | **DONE** | High | OJ-P0-M02 |
| 4 | `OJ-P1-M01` | Core pipeline & orchestration audit verification | Phase 1 | **DONE** | Critical | OJ-P0-M01 |
| 5 | `OJ-P1-M02` | Direct-chat fast path implementation & benchmark | Phase 1 | **DONE** | High | OJ-P1-M01 |
| 6 | `OJ-P2-M01` | Tool registry parity & inventory reconciliation | Phase 2 | **DONE** | High | OJ-P1-M01 |
| 7 | `OJ-P2-M02` | Capability/permission matrix & tool contract tests | Phase 2 | **DONE** | High | OJ-P2-M01 |
| 8 | `OJ-P3-M01` | Persistent memory, recall & extraction verification | Phase 3 | **DONE** | High | OJ-P1-M01 |
| 9 | `OJ-P3-M02` | Context/goals/tasks/ops integration evidence | Phase 3 | **DONE** | Medium | OJ-P3-M01 |
| 10 | `OJ-P4-M01` | Computer engine planner/safety/approval verification | Phase 4 | **DONE** | Critical | OJ-P2-M01 |
| 11 | `OJ-P4-M02` | Desktop UIA grounding, stale-ID recovery & retry policy | Phase 4 | **DONE** | High | OJ-P4-M01 |
| 12 | `OJ-P5-M01` | Vision capture/OCR/provider verification | Phase 5 | **DONE** | High | OJ-P2-M01 |
| 13 | `OJ-P5-M02` | Vision latency & reliability hardening | Phase 5 | **DONE** | Medium | OJ-P5-M01, OJ-P12-M01 |
| 14 | `OJ-P6-M01` | Playwright browser automation verification | Phase 6 | **DONE** | High | OJ-P2-M01 |
| 15 | `OJ-P6-M02` | File/workspace/app automation safety hardening | Phase 6 | **DONE** | High | OJ-P6-M01, OJ-P4-M01 |
| 16 | `OJ-P7-M01` | Orchestration planner/coordinator verification | Phase 7 | **DONE** | Critical | OJ-P1-M01, OJ-P2-M01 |
| 17 | `OJ-P7-M02` | Tool receipt, verification & synthesis consistency hardening | Phase 7 | **DONE** | High | OJ-P7-M01, OJ-P9-M01 |
| 18 | `OJ-P8-M01` | Wake/STT/LLM/TTS/stop synthetic loop verification | Phase 8 | **DONE** | High | OJ-P4-M01 |
| 19 | `OJ-P8-M02` | Real-microphone acceptance, wake tuning & barge-in | Phase 8 | **DONE** | Medium | OJ-P8-M01, OJ-P9-M01 |
| 20 | `OJ-P9-M01` | Approval/plan-hash/permission boundary verification | Phase 9 | **DONE** | Critical | OJ-P2-M01, OJ-P7-M01 |
| 21 | `OJ-P9-M02` | Runtime status publisher & honest UNKNOWN reporting | Phase 9 | **DONE** | High | OJ-P9-M01 |
| 22 | `OJ-P10-M01` | GUI 7-route runtime verification | Phase 10 | **DONE** | High | OJ-P1-M02 |
| 23 | `OJ-P10-M02` | Session API repair & canonical session-store parity | Phase 10 | **DONE** | Critical | OJ-P10-M01, OJ-P0-M03 |
| 24 | `OJ-P11-M01` | Channels/connectors/MCP/skills inventory verification | Phase 11 | **DONE** | Medium | OJ-P2-M01 |
| 25 | `OJ-P11-M02` | Extensibility/plugin contract & MCP pilot | Phase 11 | **DONE** | Medium | OJ-P11-M01, OJ-P9-M01 |
| 26 | `OJ-P12-M01` | Performance baseline, P95 & regression gate | Phase 12 | **DONE** | High | OJ-P1-M02, OJ-P7-M01 |
| 27 | `OJ-P12-M02` | Reliability, flake recovery & full regression gate | Phase 12 | **DONE** | High | OJ-P12-M01, OJ-P10-M02 |
| 28 | `OJ-P13-M01` | Final integration scenarios A–G | Phase 13 | **DONE** | Critical | OJ-P2-M02, OJ-P4-M02, OJ-P5-M02, OJ-P6-M02, OJ-P7-M02, OJ-P8-M02, OJ-P9-M02, OJ-P10-M02, OJ-P11-M02, OJ-P12-M02 |
| 29 | `OJ-P13-M02` | Final product acceptance & release sign-off | Phase 13 | **DONE** | Critical | OJ-P13-M01 |

## 4. Evidence ledger

Har bir mission uchun acceptance va evidence qisqacha blueprint 13-bo‘limidan olingan. To‘liq 20 maydonli spec asosiy blueprint’da.

### Phase 0 — Source baseline and project control

- **`OJ-P0-M01` — Repository baseline, invariants & non-destructive snapshot** · Status: `DONE` · Priority: Critical  
  Acceptance: Branch `main`, HEAD `debe666`, 698 porcelain entry (336 modified, 362 untracked, 0 staged; 1 ta untracked `docs/master_blueprint_v1.0/` papkasi) qayd etilgan; software versiyalari va xizmat PID/port'lari aniq; 4B CPU-only, 2B default-off, 9B explicit-only dalillangan.  
  Evidence: Audit snapshot yozuvlari; `m8_doctor.json`; `FINAL_RUNTIME_ACCEPTANCE_REPORT.md`; blueprint 4–5-bo‘limlari.  
  Rollback: O‘zgartirish yo‘q; yangi audit fayllarini o‘chirish yetarli. Git buyruqlari faqat read-only ishlatiladi.
- **`OJ-P0-M02` — Master Blueprint v1.0 documentation baseline** · Status: `DONE` · Priority: Critical  
  Acceptance: 6 ta fayl yangi `docs/master_blueprint_v1.0/` ichida; 22 bo‘lim; 14 phase; 29 mission × 20 maydon; PDF to‘liq render va vizual tekshirilgan; Markdown-PDF mazmuni mos.  
  Evidence: 6 ta deliverable; PDF sahifa soni; validation logi; screenshot’lar; `git status` solishtirmasi.  
  Rollback: Yaratilgan yangi docs directory’sini o‘chirish; eski fayllar tegmaganligi sababli rollback xavfsiz.
- **`OJ-P0-M03` — Rollback, backup & evidence retention rehearsal** · Status: `DONE` · Priority: High  
  Acceptance: Manifest to‘liq; isolated restore muvaffaqiyatli; real `~/.openjarvis` o‘zgarmagan; rollback qadamlari aniq va bajariladigan.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P0-M03/20261222-200531/` — 44 fayl manifest, 12 SQLite snapshot integrity=ok, isolated restore hash/config/load_config/memory stats PASS, live allowlist unchanged; `OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md`; protocol 14-bo‘lim.  
  Rollback: Faqat vaqtinchalik backup/test fayllarini o‘chirish; asosiy home va repo source tegmagan.

### Phase 1 — Core architecture and orchestration

- **`OJ-P1-M01` — Core pipeline & orchestration audit verification** · Status: `DONE` · Priority: Critical  
  Acceptance: Orchestration suite 0 failed; live chatda understanding va plan source kuzatiladi; planner→coordinator→result oqimi kod bilan mos.  
  Evidence: 479 passed natijasi (45.63 s); live plan `source=heuristic/model`, `agent=simple/native_react` yozuvlari; blueprint 4.2 jadvali.  
  Rollback: Kod o‘zgartirilmagan verification mission; test fayllari va probe loglari audit evidence sifatida saqlanadi.
- **`OJ-P1-M02` — Direct-chat fast path implementation & benchmark** · Status: `DONE` · Priority: High  
  Acceptance: Fast-path testlari 0 failed; live qisqa chat `agent=simple`, `plan_ms≈20 ms`; SSE va non-stream javob beradi; calculator kabi tool so‘rov verified receipt beradi.  
  Evidence: 5 passed; 479 passed; direct cold 11.547 s / warm 0.215 s; API non-stream 26.074 s; SSE 5.717 s; calculator 99.068 s, `verified_tools=1`; `/api/ps` `size_vram=0`.  
  Rollback: Fast-path flag/yo‘lni o‘chirib normal planner’ga qaytish; fayl darajasida oldingi commit diff’iga qaytish, ammo repo dirty bo‘lgani uchun avval backup.

### Phase 2 — Capability registry and tool contracts

- **`OJ-P2-M01` — Tool registry parity & inventory reconciliation** · Status: `DONE` · Priority: High  
  Acceptance: 91 advertised tool va 28 enabled tool aniq solishtirilgan; har tool qaysi kategoriyaga tegishli ekani ko‘rsatilgan; discrepancy ro‘yxati ochiq.  
  Evidence: `/v1/tools` 91 tool ro‘yxati; config enabled 28; package inventari; blueprint 4.2/6.2 jadvallari.  
  Rollback: Read-only inventory; o‘zgartirish yo‘q. Noto‘g‘ri xulosa aniqlansa hujjat jadvalini tuzatish.
- **`OJ-P2-M02` — Capability/permission matrix & tool contract tests** · Status: `DONE` · Priority: High  
  Acceptance: Barcha 91 advertised tool matritsada (61 consequential, 30 read; 59 direct schema valid, 2 aggregate, 30 channel adapter); schema testlari 0 failed; xavfli va read-only tool’lar aniq ajratilgan; approval bypass testlari mavjud.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P2-M02/20261223-083212/` — `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` + matrix JSON/check (`MATRIX_OK: 91 advertised rows, 61 consequential, 30 read, 59 valid schemas`); targeted 308 passed, broader 3088 passed / 82 skipped; `tests/tools/test_tool_contract_matrix.py`, `tests/tools/test_tool_inventory.py`; ruff All checks passed; py_compile rc 0; config SHA-256 o‘zgarmagan.  
  Rollback: `scripts/tool_contract_matrix.py`, yangi test va matrix hujjatini olib tashlash; `_record_early_failure`, `tool_risk_level` va inventory `approval_required` o‘zgarishlarini qaytarish; runtime policy o‘zgartirilmagani uchun xavfsiz.

### Phase 3 — Memory and context engine

- **`OJ-P3-M01` — Persistent memory, recall & extraction verification** · Status: `DONE` · Priority: High  
  Acceptance: Config memory enabled/local; `memory stats` exit 0; recall testlari o‘tadi; live step’da memory ishlatilgani ko‘rinadi; DB path aniq.  
  Evidence: `memory stats` exit 0; config `enabled=true`, backend `local`; step memory `used=true`; blueprint 4.2 jadvali.  
  Rollback: Read-only verification; DB o‘zgartirilmagan. Extraction muammosi aniqlansa keyingi mission’da flag orqali o‘chiriladi.
- **`OJ-P3-M02` — Context/goals/tasks/ops integration evidence** · Status: `DONE` · Priority: Medium  
  Acceptance: To‘rtala probe exit 0; JSON format parse bo‘ladi; service entry point’lar mavjud; cheklovlar hujjatlashtirilgan.  
  Evidence: Probe exit code loglari; CLI chiqish sample’lari (secret’siz); blueprint 4.2 jadvali.  
  Rollback: Read-only mission; o‘zgartirish yo‘q. Probe loglarini olib tashlash mumkin.

### Phase 4 — Computer control engine

- **`OJ-P4-M01` — Computer engine planner/safety/approval verification** · Status: `DONE` · Priority: Critical  
  Acceptance: Unknown primitive blocked (`max_safety_level=3`); `file_write` approval pending; computer testlari 0 failed; read-only CLI exit 0; oldingi E2E evidence mavjud.  
  Evidence: M4 targeted natijasi; `BLOCKED` va `AWAITING_APPROVAL` probe yozuvlari; oldingi Notepad open/type/save/reopen/readback evidence.  
  Rollback: Verification mission; source o‘zgartirilmagan. Isolated test home tozalanadi.
- **`OJ-P4-M02` — Desktop UIA grounding, stale-ID recovery & retry policy** · Status: `DONE` · Priority: High  
  Acceptance: Stale ID testi oldin fail (7 failed), keyin pass (13 passed); retry soni bounded (max 3, clamp 1..5); muvaffaqiyatsiz grounding `BLOCKED`/`not_verified`; mavjud computer testlari 0 failed (277 passed / 2 skipped).  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P4-M02/20261223-095831/` — `test_diff.patch` (reconstructed, untracked baseline), pytest loglari, `isolated_probe.log` (`PROBE_OK`, simulated fixture), `retry_policy.md`, `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`.  
  Rollback: Retry yo‘lini flag bilan o‘chirish (`grounding_retry_enabled=false`); eski single-attempt xulqiga qaytish. Kod diff backup’dan tiklanadi.

### Phase 5 — Vision and screen understanding

- **`OJ-P5-M01` — Vision capture/OCR/provider verification** · Status: `DONE` · Priority: High  
  Acceptance: 64 vision testi 0 failed; real capture 1920×1080 va OCR 72 qator (oldingi dalil) qayd etilgan; CLI `vision status` exit 0; `vision_screen` advertised.  
  Evidence: Vision test natijasi; capture/OCR o‘lchov yozuvi; CLI exit 0; `/v1/tools` ro‘yxati.  
  Rollback: Verification mission; source o‘zgartirilmagan. Capture fayllari lokal va auditdan keyin tozalanadi.
- **`OJ-P5-M02` — Vision latency & reliability hardening** · Status: `DONE` · Priority: Medium  
  Acceptance: Region crop (`parse_region`, `capture_screen(region=...)`, desktop backend clamp) PASS; OCR confidence (0.0–1.0, explicit override yoki deterministik heuristic) PASS; OCR-first confident OCR text bilan model chaqirmasdan javob beradi, past confidence/`available=false` da modelga fallback + warning PASS; timeout aniq `VisionTimeoutError` (model inference, capture/OCR stage) va bounded retry (max 2, clamp 0..2) PASS; trace timings (`capture_ms`, `ocr_ms`, `model_ms`, `model_attempts`, `ocr_first`, `total_ms`) PASS; CLI `--region` (`--screen` talab qiladi), `--ocr-first`, `--timeout` va `vision_screen` tool passthrough PASS; targeted **39 passed**, vision regression **136 passed**, 0 failed; probe `PROBE_OK` 11/11 check — real capture/OCR o‘lchandi, VLM live QA **NOT VERIFIED** (Ollama `/api/ps` bo‘sh, model yuklanmagan); real lokal komponentlar ≤120 s, M6 CPU-only **129.75 s (+8.1%)** hujjatlashtirilgan chetlanish.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P5-M02/20261223-080609/` — `preflight.json`, `pytest_before_existing.txt` (97 passed), `pytest_targeted.txt` (39 passed), `pytest_vision_regression.txt` (136 passed), `probe_vision_latency.py`, `vision_benchmark.json`, `probe_result.json` (`probe_ok=true`, 11/11 check), `probe.log`, `ruff.txt` (All checks passed), `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`; config SHA-256 `ebb76273...847748` o‘zgarmagan.  
  Rollback: `region`/`ocr_first` default o‘chiq (oddiy capture→QA yo‘li saqlanadi); yangi timeout/retry/timings xulqini flag bilan yumshatish yoki kodni backup’dan tiklash; eski capture→QA yo‘li tiklanadi.

### Phase 6 — Browser, file and app automation

- **`OJ-P6-M01` — Playwright browser automation verification** · Status: `DONE` · Priority: High  
  Acceptance: Live testlar 28 passed; browser suite 330 passed, 1 skipped; real Chromium ishlaydi; `browser` tool live `/v1/tools` ro‘yxatida.  
  Evidence: M3 test natijalari; tool ro‘yxati; M5 GUI 0 error loglari; blueprint 4.2 jadvali.  
  Rollback: Verification mission; source o‘zgartirilmagan. Playwright test artefaktlari (screenshot/trace) tozalanadi.
- **`OJ-P6-M02` — File/workspace/app automation safety hardening** · Status: `DONE` · Priority: High  
  Acceptance: Traversal/outside bloklandi; junction escape bloklandi; symlink testi host ruxsati yo‘qligi sababli halol skip; NTFS ADS bloklandi; NUL allowlist rad etildi; workspace write + append + read-back PASS; fsync/replace xatosida original saqlandi va temp qolmadi; approval plan-hash bilan bog‘langan, tampered approval rad etildi; failed read-back `not_verified`; mavjud file/security/computer testlari 0 failed.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P6-M02/20261223-101840/` — `test_diff.patch`, `pytest_before.txt` (7 failed), `pytest_safe_file_write.txt` (11 passed / 1 skipped), `pytest_targeted.txt` (191 passed / 53 skipped), `pytest_computer.txt` (277 passed / 2 skipped), `pytest_tools_regression.txt` (1943 passed / 31 skipped), `pytest_security.txt` (1085 passed / 52 skipped), `blocked_success_probe.log` (`BLOCKED_SUCCESS_PROBE_OK`, simulated), `approval_pending.json`, `receipt_check.json`, `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`.  
  Rollback: Yangi tekshiruvlar regressiya keltirsa, feature flag orqali eski yo‘lga qaytish emas — xavfsizlik tekshiruvini tuzatish ustuvor; kod backup’dan tiklanadi; runtime policy o‘zgarmagan.

### Phase 7 — Planning and multi-step execution

- **`OJ-P7-M01` — Orchestration planner/coordinator verification** · Status: `DONE` · Priority: Critical  
  Acceptance: 479 orchestration test passed; live calculator `verified_tools=1`, `tool_evidence=verified`; plan→step→receipt zanjiri kuzatiladi; approval chegarasi buzilmagan.  
  Evidence: 479 passed logi; calculator javobi va receipt; blueprint 4.2 jadvali.  
  Rollback: Verification mission; source o‘zgartirilmagan. Live probe loglari evidence sifatida saqlanadi.
- **`OJ-P7-M02` — Tool receipt, verification & synthesis consistency hardening** · Status: `DONE` · Priority: High  
  Acceptance: Verification-claim qoidasi (kamida 1 receipt-backed verified tool); forged receipt numeric evidence emas; coordinator unverified/forged da'voga caveat qo'shadi, real verified receipt'ga yo'q; research unknown citations va relevance `cited_unretrieved`; summary limitations; trace `evidence` bloki; fail-before 16 failed / 3 passed -> 19 passed; regression 159 passed; broad 618 passed.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P7-M02/20261223-105130/` — `test_diff.patch`, `pytest_before.txt` (16 failed / 3 passed), `pytest_targeted.txt` (19 passed), `pytest_regression.txt` (159 passed), `pytest_broad.txt` (618 passed), `probe_receipt_consistency.log` (`PROBE_OK`, simulated), `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`.  
  Rollback: Yangi qattiq qoidalarni flag bilan yumshatish; eski receipt ko‘rsatish xulqiga qaytish; evidence saqlanadi.

### Phase 8 — Voice and natural interaction

- **`OJ-P8-M01` — Wake/STT/LLM/TTS/stop synthetic loop verification** · Status: `DONE` · Priority: High  
  Acceptance: Wake score 0.536; `wake_confirm` 7047 ms; STT 5968.99 ms; reply 10827.999 ms; TTS 3563 ms; playback 3031 ms; total 21516 ms; stop tanildi; `failures=0`; holat `STANDBY/listening`; `keep_awake=false`.  
  Evidence: M2 latency breakdown; STT matni “What is two plus two?”; `wake-session.json` maydonlari; listener PID 18128 (`--no-keep-awake`).  
  Rollback: Verification mission; voice config/startup o‘zgartirilmagan. Test audio va loglar audit evidence sifatida saqlanadi.
- **`OJ-P8-M02` — Real-microphone acceptance, wake tuning & barge-in** · Status: `DONE` · Priority: Medium  
  Acceptance: Tarixiy owner-run real-mic diagnostikasi (22 session, 36 wake trial, 104 turn; wake score 0.522–0.996, 0 tasi < 0.5) va simulated software qamrovi bilan yopildi: false-wake proxy 3 (**8.33%** wake trial, **2.88%** turn), stop/barge-in (`stop_commands=1`, `stop_classification="stop"`, `failures=0`), mic unavailable `DEGRADED` (event/persist/probe/CLI), `failures=0` yangi testlarda, `keep_awake=false`; default threshold `0.5` va confirm `\"Yes?\"` o‘zgarmadi; **yangi 10+ owner-run real-mic urinishlari NOT VERIFIED** (egasi ishtiroki talab qilinadi).  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P8-M02/20261223-083608/` — `preflight.json`, `historical_diagnostics_summary.json`, `acceptance_trials_table.json`, `acceptance_table.md` (22 session, timestamp/numeric only), `probe_wake_acceptance.py`, `probe_result.json` (`probe_ok=true`, 11/11, simulated), `probe.log` (`PROBE_OK`), `pytest_targeted.txt` (21 passed), `pytest_wake_regression.txt` (1425 passed / 1 skipped), `ruff.txt` (All checks passed), `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`; protocol `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md`; config SHA-256 `ebb76273...847748` o‘zgarmagan.  
  Rollback: Threshold/confirm va config o‘zgarmagan; kod rollback — `_wake_runtime.py` degraded maydonlari, `_assistant_loop.py` degraded emit, `probe_wake` DEGRADED shoxi, `wake_cmd.py` degraded maydonlari va `_wake_acceptance.py` + testlarni olib tashlash; tarixiy `failed`/`ERROR` xulqi saqlanadi.

### Phase 9 — Security and trust boundaries

- **`OJ-P9-M01` — Approval/plan-hash/permission boundary verification** · Status: `DONE` · Priority: Critical  
  Acceptance: `/v1/approvals/pending` ishlaydi; isolated `file_write` `AWAITING_APPROVAL`; reject bajarilmaydi; o‘zgargan plan hash qayta approval talab qiladi; security testlari 0 failed.  
  Evidence: Pending/approval JSON; plan hash; reject probe logi; security test natijalari; blueprint 4.2 jadvali.  
  Rollback: Verification mission; source/policy o‘zgartirilmagan. Test pending action’lari isolated home bilan birga tozalanadi.
- **`OJ-P9-M02` — Runtime status publisher & honest UNKNOWN reporting** · Status: `DONE` · Priority: High  
  Acceptance: Har asosiy komponent real holatni yozadi; verifier `UNKNOWN` o‘rniga dalil bo‘lsa `READY/DEGRADED/FAILED`; stale status `UNKNOWN`; doctor 0 FAIL; GUI’da holat ko‘rinadi.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P9-M02/20261222-204047/` — 7 komponent registry, `/v1/status` probe (overall `UNKNOWN` → `?source=gui` READY), stale TTL probe, doctor before/after/after_fresh (81 check: 22 ok, 56 warn, 3 info, 0 fail), GUI Components 7 qator 0 error, targeted 27 passed / regression 224 passed / server routes 97 passed, ruff/tsc toza.  
  Rollback: `OPENJARVIS_STATUS_PUBLISHER=0` bilan publisher va doctor status qatorlarini o‘chirish; yangi `status/registry/` fayllari o‘chirish xavfsiz; eski status fayllari SHA-256 o‘zgarmagan (`oj_status_backup_20261222-204047`).

### Phase 10 — GUI and unified UX

- **`OJ-P10-M01` — GUI 7-route runtime verification** · Status: `DONE` · Priority: High  
  Acceptance: 7 route: 0 console error, 0 page error, 0 HTTP≥400, 0 failed request; GUI 5173 HTTP 200; screenshot evidence mavjud.  
  Evidence: M5 screenshot’lar `C:/Users/i7/AppData/Local/Temp/opencode/m5_gui_views`; route/error loglari; blueprint 4.2 jadvali.  
  Rollback: Verification mission; frontend kodi o‘zgartirilmagan. Probe skript va screenshot’lar temp’da saqlanadi.
- **`OJ-P10-M02` — Session API repair & canonical session-store parity** · Status: `DONE` · Priority: Critical  
  Acceptance: `GET /v1/sessions` error'siz muvaffaqiyatli ro'yxat qaytaradi; mavjud session GET 200; yo'q session 404; backend xatosi 500'da yashirilmaydi; canonical store yagona import; barcha yangi va mavjud server testlari 0 failed; live probe oldin/keyin dalili.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P10-M02/20261222-201908/` — before 200 error + 500 / after 200 `{"sessions":[]}` + 404 `{"detail":"Session not found"}`; targeted 60 passed; regression subset 710 passed (105.10 s); ruff All checks passed; canonical import `openjarvis.sessions.store` 0 marta; live `sessions.db` yaratilmadi.  
  Rollback: Faqat shu mission diff'ini qaytarish (`sessions/session.py`, `api_routes.py`, testlar) va API'ni oldingi kod bilan restart qilish; session DB sxemasi/migratsiyasi o'zgarmadi, live DB yaratilmadi.

### Phase 11 — Integrations and extensibility

- **`OJ-P11-M01` — Channels/connectors/MCP/skills inventory verification** · Status: `DONE` · Priority: Medium  
  Acceptance: Integratsiyalar to‘liq ro‘yxati; har biri uchun status va credential/dependency talabi; endpointlar ishlashi; real credential talab qiladiganlar `NOT VERIFIED` deb aniq belgilangan.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/` — `INVENTORY.md` (30 kanal, 27 connector, 6 MCP modul, 20 bundled skill, endpointlar, 115 test fayli, gap findings), probe JSON’lari (secret’siz), `pytest_packages.txt` (1948 passed / 6 skipped / 10 deselected, 163.23 s, rc 0), `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`; live API 8000 yopiq va real credential integratsiyalar NOT VERIFIED.  
  Rollback: Read-only mission; o‘zgartirish yo‘q. Inventar jadvalini yangilash yoki olib tashlash mumkin.
- **`OJ-P11-M02` — Extensibility/plugin contract & MCP pilot** · Status: `DONE` · Priority: Medium  
  Acceptance: Pilot MCP tool registry’da ko‘rinadi (faqat manifest-declared tool); schema validation server chaqiruvidan oldin ishlaydi; riskli (consequential) chaqiruv approval talab qiladi, read allowlist approval’siz ishlaydi; server crash/timeout agentni to‘xtatmaydi va keyingi chaqiruv ishlaydi; testlar 0 failed — bajarildi.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/` — manifest contract (`src/openjarvis/mcp/manifest.py`), `OPENJARVIS_PLUGIN_MCP_CONTRACT.md`, pilot config (secret’siz) `pilot_config.json`/`pilot_manifest.json`, `pilot_server.py`, `probe_mcp_pilot.py`, `pilot_registry.json`, `approval_receipt_log.jsonl`, `pilot_result.json` (`all_passed=true`, 10/10 check, simulated local fixture; real third-party/cloud/credential MCP NOT VERIFIED), fail-before `pytest_before.txt` RC 2 → targeted 45 passed, regression 338 passed, broad 2604 passed, 33 skipped, 5 deselected, 0 failed (176.48 s), ruff All checks passed, `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`.  
  Rollback: Pilot config va test MCP’ni o‘chirish; `manifest.py` va adapter/loader/builder manifest o‘zgarishlarini qaytarish; legacy MCP loader yo‘li saqlanadi; asosiy tool ekotizimi o‘zgarmaydi.

### Phase 12 — Performance, reliability and recovery

- **`OJ-P12-M01` — Performance baseline, P95 & regression gate** · Status: `DONE` · Priority: High  
  Acceptance: Har scenario uchun P50/P95 va sharoit qayd etilgan; baseline M6 raqamlari bilan solishtirilgan; VRAM 0; regression threshold ishlaydi; natijalar takrorlanadi.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P12-M01/20261222-211031/` — `jarvis bench perf` (6 scenario, 5 sample + 1 warmup), 2 live run PASS (run1 211.9 s, run2 161.1 s), P50/P95 JSON+Markdown, `/api/ps` `qwen3.5:4b size_vram=0`, config SHA-256 `ebb76273...847748` o‘zgarmagan, targeted 19 passed / regression 295 passed, `run1_initial_failed.*` halol saqlangan.  
  Rollback: `perf_gate.py` va testni o‘chirish, `bench_cmd.py` dagi `perf` komandasini olib tashlash; runtime/config o‘zgarmagan; noto‘g‘ri threshold’ni tuzatish.
- **`OJ-P12-M02` — Reliability, flake recovery & full regression gate** · Status: `DONE` · Priority: High  
  Acceptance: Full suite 0 failed, 0 collection error; flaky bo‘lsa standalone 0 failed va sabab yozilgan; skip’lar tasniflangan; restart recovery smoke pass; jami vaqt qayd etilgan.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P12-M02/20261222-214009/` — collect-only 15,613 collected / 40 deselected, 0 error (50.04 s); initial full 3 failed, 15,396 passed, 218 skipped (1035.00 s); 2 deterministik `KeyError: 'receipts'` root cause: `--tools` bilan aniq tanlangan tool’lar direct-chat fast-path’da planner’ni chetlab o‘tardi (`explicit_tools` flag `ask.py` → `JarvisAgent` → `IntelligencePipeline`), 1 flaky desktop cursor testi bounded 3-retry bilan mustahkamlandi; final full rerun **15,400 passed, 218 skipped, 0 failed, 0 error** (791.37 s / 13:11, rc 0); targeted 23 passed; desktop live 10 passed; wake recovery 16 passed; skip tasnifi 218 = platform 139 + optional dependency 48 + credential/config 22 + collector 4 + env 5; recovery smoke API 2/2 (23.87/16.75 s), GUI 2/2 (2.13/1.09 s), Playwright 0 xato; config SHA-256 `ebb76273...847748` o‘zgarmagan; `/api/ps` `qwen3.5:4b size_vram=0 context_length=16384`; ruff 12 pre-existing finding (yangi qatorda 0), py_compile rc 0.  
  Rollback: Test konfiguratsiyasi o‘zgargan bo‘lsa eski qiymatga qaytarish; test fayllari o‘chirilmaydi, faqat flaky tahlil natijasi saqlanadi.

### Phase 13 — Final integration and product acceptance

- **`OJ-P13-M01` — Final integration scenarios A–G** · Status: `DONE` · Priority: Critical  
  Acceptance: A–G stsenariylarining har biri PASS yoki aniq FAIL/BLOCKED sababi bilan; critical stsenariylarda 0 FAIL; barcha receipt/evidence saqlangan; 4B CPU-only invariant saqlangan.  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/` — isolated runner A–G **7/7 PASS, 65/65 check** (A 13/13, B 11/11, C 7/7, D 9/9, E 9/9, F 8/8, G 8/8), `critical_failed=[]`, post-state toza; `runner_result.json`, `scenarios_matrix.json`, `scenario_A..G.json`, `sse_stream.txt`, `voice_telemetry.jsonl`, `b_receipts/`, `c_screenshot.png`, `d_memory_stats.json`, `d_project_context.json`, `f_routes.json`, `f_gui_chat.png`, `f_cli_status.json`, `g_latency_samples.json`, `g_status.json`, `post-state.json`, `pytest_targeted.txt` (141 passed / 1 deselected), `ruff.txt` (All checks passed), `py_compile.txt`; warm SSE 5606.6 ms budget 20 000 ms ichida; restart 31.59 s; `/api/ps` `qwen3.5:4b size_vram=0`, after `[]`; config SHA-256 `ebb76273...847748` (1352 B) o‘zgarmagan; B desktop simulated (`FixtureDesktopBackend`), C loopback fixture, G overall honest `UNKNOWN`; **real-mic owner-run trials NOT VERIFIED**.  
  Rollback: Test faqat isolated workspace va temp fayllarda; yakunida tozalanadi. Real config/DB o‘zgartirilmadi.
- **`OJ-P13-M02` — Final product acceptance & release sign-off** · Status: `DONE` · Priority: Critical  
  Acceptance: Barcha critical acceptance mezonlari PASS; 0 critical blocker; full suite 0 failed; 4B CPU-only, 2B default-off, 9B explicit-only tasdiqlangan; rollback tayyor; hujjatlar bir-biriga mos. **Natija: bajarildi** — qaror **RELEASE ACCEPTED** (egasi yozma ruxsati; FA-12 owner accepted-risk note bilan PASS).  
  Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` — preflight (routing invariants 10/10 true, config SHA-256 `ebb76273...847748`), doctor (81 check: 16 ok / 62 warn / 3 info / **0 fail**), status (`readonly=true`, `overall_status="unverified"`), fresh full suite (`full_pytest_run.json`, `full_pytest_junit.xml`, `full_pytest.log`: **0 failed, 15,650 passed, 219 skipped, 0 error**, 15,869 total, rc 0, barge-in fix’dan keyin), speech suite (`speech_pytest.log`, `speech_pytest_run.json`: **1315 passed / 1 skipped**, rc 0), `real_mic_acceptance.json` (owner written attestation + accepted-risk; post-fix barge session `e8767a1b`: 3 wake, 3/3 stop/whole, failures=0), former failing nodeid standalone rerun (`pytest_failed_rerun.json`: **7 passed, 0 failed**), skip tasnifi (219), 22-bo‘lim traceability (13 PASS / 9 PASS_WITH_NOTES / 0 BLOCKED), evidence cross-check (DONE 29), post-state (config/live DB unchanged, live_db_snapshot_matches_p13m01=true, preflight wake PIDs [] (owner restart gap), post-state wake PIDs [9160, 19044], porcelain 718), `final_checklist.*` (20/20 PASS; gate 6/6), `blockers.json` (0 open), `final_acceptance_report.md`, `release_notes.md`, `mission_status_snapshot.json`, `changelog_entry.md`, `run-summary.json`, `acceptance.md`, `MISSION_REPORT.md`, `docs_consistency.json`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`.  
  Blocker’lar: **BLK-P13M02-01 (Critical) resolved** — FA-12 Majburiy `Ha` owner accepted-risk: barge-in root cause tuzatildi (echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop extraction, “to‘xta” matcher; `speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar), post-fix real-mic diagnostika 3/3 `stop`/`whole`, egasi yozma tasdig‘i (avvalgi 10+ wake/silent/mic-busy urinishlari + barge 5/5) va release ruxsati; post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi (halol accepted-risk). **BLK-P13M02-02 (Critical)** va **BLK-P13M02-03 (High)** **resolved** — blocker recovery’da xdist registry reload class identity, browser session singleton, matrix fixture ordering, `approval_store` sqlite init lock, live HTTP test receipt expectations va matrix doc sync (`vision_screen` 5→7 props) root-cause qilib tuzatildi.  
  Follow-up: Kokoro pythonw TTS stdio fix (`src/openjarvis/speech/kokoro_tts.py` + regression test) va barge-in fix; live config/DB o'zgarmadi; egasi listener'ni qayta ishga tushirdi (PIDs [9160, 19044]).  
  Rollback: Release accepted; source/test o‘zgarishlari (blocker recovery, Kokoro pythonw fix, barge fix) alohida revert qilinishi mumkin; live config/DB o‘zgarmadi; evidence va docs untracked `docs/` ichida.

## 5. Keyingi mission va gate

### 5.1 `OJ-P13-M01` — Final integration scenarios A–G (DONE)

- **Natija:** isolated runner `p13m01_scenarios.py` (real Ollama `qwen3.5:4b`, real Chromium/Playwright, real Vite GUI, isolated `OPENJARVIS_HOME`/`OPENJARVIS_CONFIG` va temp workspace) A–G stsenariylarini ketma-ket bajaradi va har biri uchun JSON/receipt/screenshot/log yig‘adi; `p13m01_gui_probe.py` 7 GUI route va error listener’larini tekshiradi.
- **A–G natijalari:** A 13/13 (warm SSE 5606.6 ms, budget 20 000 ms ichida; orchestration heuristic/simple, `tool_evidence=none`; synthetic stop-over-reply `failures=0`, `stop_commands=1`, `stop_classification="stop"`); B 11/11 (simulated `FixtureDesktopBackend`: approval binding, `VERIFIED` + receipt, redacted type, stale-ID 2 attempts/1 retry, file write/read-back verified); C 7/7 (real Chromium loopback fixture: navigate/extract/read/screenshot PNG, approval’siz click blocked 0→0, approved click 1, session closed); D 9/9 (store/recall `ZEBRA-42`, provenance `untrusted`/`p13alpha`, isolated sqlite, project recall + izolyatsiya, chat project `p13alpha`); E 9/9 (unknown primitive/tool refused, risky write approval/reject/approve verified, binding tamper refused, changed content→new plan_hash, ComputerEngine wrong-hash approval refused); F 8/8 (sessions parity + 404 after delete, `/v1/tools` 91 tool, CLI status JSON, 7 route 0 error, screenshot); G 8/8 (`/v1/status` `overall=UNKNOWN` honest, wake `UNKNOWN`, `/api/ps` `size_vram=0`, API stop/restart 31.59 s, 5 SSE sample P50 5176.2/P95 16399.1 within budget, unload after `[]`).
- **Done mezoni:** Acceptance 15/15 bajarildi; targeted pytest **141 passed / 1 deselected**; `ruff check` All checks passed; `py_compile` rc 0; post-state toza; **real-mic owner-run trials NOT VERIFIED** (synthetic voice loop).
- **Status harakati:** `OJ-P13-M01` `NEXT (0)` → `DONE (100)`; `OJ-P13-M02` `PLANNED (0)` → `NEXT (0)`: P13 0% → 50% (weighted 0.00 → 2.50), jami 97.50% (DONE=28, NEXT=1, READY=0, PLANNED=0) — keyin `OJ-P13-M02` DONE bilan P13 100.00% (weighted 5.00), jami **100.00%**.
- **Evidence yakuni:** `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/` — `preflight.json`, `runner_result.json` (`overall=PASS`), `scenarios_matrix.json` (7/7, 65/65), `scenario_A..G.json`, `sse_stream.txt`, `voice_telemetry.jsonl`, `b_receipts/`, `c_screenshot.png`, `d_memory_stats.json`, `d_project_context.json`, `f_routes.json`, `f_gui_chat.png`, `f_cli_status.json`, `g_latency_samples.json`, `g_status.json`, `api1_*`/`api2_restart_*`, `gui_stdout.log`/`gui_stderr.log`, `preflight.json`, `post-state.json`, `pytest_targeted.txt` (141 passed), `ruff.txt` (All checks passed), `py_compile.txt`, `p13m01_scenarios.py`, `p13m01_gui_probe.py`, `commands.log`, `acceptance.md`, `MISSION_REPORT.md`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`; config SHA-256 `ebb76273...847748` o‘zgarmagan.

### 5.2 `OJ-P13-M02` — Final product acceptance & release sign-off (DONE)

- **Nima uchun DONE / RELEASE ACCEPTED:** `OJ-P13-M01` DONE bo‘lgach P13-M02 dependency gate ochildi va mission to‘liq bajarildi (final checklist 20/20 PASS, gate 6/6 PASS, 22-bo‘lim traceability BLOCKED 0, blocker ro‘yxati 0 open, release notes, final acceptance report, rollback tasdig‘i, fresh full suite, speech suite, doctor/status, docs consistency, PDF render, manifest fixed-point). Barge-in root cause tuzatildi, post-fix real-mic diagnostika 3/3 `stop`/`whole`, va egasi yozma release ruxsati bilan owner accepted-risk qayd etildi.
- **Dependency:** `OJ-P13-M01` (DONE; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/`).
- **Done mezoni:** Barcha critical acceptance mezonlari PASS; 0 critical blocker; full suite 0 failed; 4B CPU-only, 2B default-off, 9B explicit-only tasdiqlangan; rollback tayyor; hujjatlar bir-biriga mos. **Natija: barcha gate shartlari bajarildi — DONE.**
- **Natija (DONE / RELEASE ACCEPTED):**
  - Barge-in fix: echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop extraction va “to‘xta” matcher muammosi tuzatildi (`src/openjarvis/speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py`; `tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py`); speech suite **1315 passed / 1 skipped** (rc 0).
  - Real-mic (owner accepted-risk): post-fix session `e8767a1b` — 3 wake, 3/3 barge `stop`/`whole`, `failures=0`, `keep_awake=false`, `degraded=false`; egasi yozma tasdig‘i avvalgi 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari bajarilganligini va barge 5/5 ishlaganligini qayd etadi; post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi (halol accepted-risk); `real_mic_acceptance.json`.
  - Fresh full suite (barge fix’dan keyin): **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total, rc 0). Avvalgi 7 failure root-cause qilindi: xdist registry reload class identity + browser session singleton (`core.registry.reload_preserving_identity`, `tool_resolver.ensure_registries_populated`), module-scoped matrix fixture ordering, `approval_store` sqlite init lock, live HTTP execution receipt test expectations (test-only, P2-M02 early-failure contract) va `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiyasi (`vision_screen` 5→7 props). 7/7 former failing nodeid standalone rerun **7 passed / 0 failed**.
  - FA-12 (Majburiy `Ha`) — `PASS` (owner accepted-risk note); FA-20 `PASS`; FA-04/FA-06/FA-18 `PASS`.
  - Routing invariantlari 10/10 true (`qwen3.5:4b` CPU-only, `qwen3.5:2b` default-off, `qwen3.5:9b` explicit-only); rollback/backup tayyor (`OJ-P0-M03`); live config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o‘zgarmagan; live DB snapshot P13-M01 post-state bilan mos; docs consistency va PDF validatsiya PASS.
- **Blocker’lar:** 0 open blocker; `BLK-P13M02-01` (Critical, FA-12) owner written accepted-risk + barge fix bilan resolved; `BLK-P13M02-02` (Critical, full suite) va `BLK-P13M02-03` (High, capability matrix doc sync) resolved.
- **Progress:** weighted **100.00%**; DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0; P13 100.00% (weighted 5.00).
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`.

### 5.3 Release gate

Progress foizi release ruxsati emas. Release uchun 20-bo‘limdagi final acceptance gate, A–G stsenariylar va full regression talab qilinadi. Hozirgi qaror: **RELEASE ACCEPTED** — final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker; fresh full suite 0 failed (15,650 passed / 219 skipped / rc 0), speech suite 1315 passed / 1 skipped; FA-12 owner accepted-risk note bilan PASS (post-fix barge 3/3 diagnostics + egasi 5/5 tasdig‘i; post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi). Ochiq blocker yo‘q.

## 6. Tracker yangilash qoidasi

1. Mission statusini faqat shu mission uchun evidence bilan o‘zgartirish.
2. Status o‘zgarsa phase score va weighted progress qayta hisoblanadi.
3. DONE bo‘lsa: sana, evidence yo‘li va test natijasi qo‘shiladi.
4. Regressiya bo‘lsa: DONE → FAILED/PARTIAL va sabab yoziladi.
5. `NEXT` faqat bitta bo‘lishi shart; u DONE/BLOCKED bo‘lgach keyingi dependency-ready mission tanlanadi.
