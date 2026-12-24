# OJ-P13-M02 — Final Acceptance Report

**Mission:** OJ-P13-M02 — Final product acceptance & release sign-off
**Phase:** Phase 13 · **Priority:** Critical · **Sana:** 2026-12-23
**Status:** **DONE**
**Yakuniy qaror:** **RELEASE ACCEPTED** (owner written authorization; FA-12 owner accepted-risk note bilan PASS)

**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`

---

## 1. Qaror qisqacha

OpenJarvis v1.0 **RELEASE ACCEPTED**. `OJ-P13-M02` mission scope’idagi barcha acceptance/sign-off tekshiruvlari bajarildi; 20/20 final checklist item PASS, 6/6 gate sharti PASS, ochiq blocker 0. Yakuniy qaror egasining yozma release ruxsati bilan tasdiqlandi.

Ikki halol nuqta yozma ravishda qayd etiladi:

1. **Barge-in root cause va fix:** real-mic’da “stop” echo bilan qo‘shilib Whisper merge/garbling bo‘lardi, `too_short` gate to‘sardi, internal stop ajratilmasdi va “to‘xta” matcherda yo‘q edi. Fix: barge STT hotwords (`Stop, toxta`), echo ichidagi stop span, `min_speech_seconds` 0.18 → 0.09 s, `to'xta`/`toxta`/`to'xtang`/`to'xtating`/`Stop, Jarvis`/`stopped` matcherlari (`src/openjarvis/speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar). Speech suite: **1315 passed / 1 skipped** (rc 0).
2. **FA-12 (Majburiy `Ha`) — `PASS` (owner accepted-risk note):** sintetik voice loop va `OJ-P8-M02` tarixiy owner-run diagnostikasi o‘zgartirilmagan holda amal qiladi. Post-fix real-mic diagnostika sessiyasi `e8767a1b`: 3 wake, **3/3 barge `stop`/`whole`**, 3 `stop_classification="stop"`, 3 `playback_status="interrupted"`, `failures=0`, `keep_awake=false`, `degraded=false`. Egasi yozma tasdig‘i: **“bularni bundan oldin qilganman faqat barge in muammosi bor edi bunni 5 marotaba sinadim hammasi ishladi release qilishing mumkin”** — avvalgi 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari bajarilganligi va barge **5/5** ishlaganligi qayd etildi. **Halol cheklov:** post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o‘lchanmadi (owner accepted-risk). Batafsil: `real_mic_acceptance.json`.

Blocker recovery natijasida avvalgi 7 full-suite failure root-cause qilib tuzatildi va barge fix’dan keyin fresh full suite yashil: **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total; 864.58 s pytest; driver 868.44 s / 00:14:28; **rc 0**), former failing 7 nodeid standalone rerun **7 passed / 0 failed**. `BLK-P13M02-01` (owner written accepted-risk + barge fix), `BLK-P13M02-02` (full suite) va `BLK-P13M02-03` (capability matrix doc sync) **resolved**. Live config/DB, runtime policy va model routing o‘zgartirilmadi.

## 2. Mission natijalari (scope ichida bajarilgan)

| Deliverable | Holat | Evidence |
|---|---|---|
| Pre-flight (dependency, git, config, routing, runtime, test inventari) | Bajarildi | `preflight.json` (routing invariants **10/10 true**, config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`, 932 test fayli, porcelain 718) |
| Read-only doctor / status | Bajarildi | `doctor.json` rc 0 (81 check: 16 ok / 62 warn / 3 info / **0 fail**); `status.json` rc 0 (`readonly=true`, `overall_status="unverified"`, komponentlar `unknown` — honest) |
| Blocker recovery (source/test fix) | Bajarildi | `core/registry.py` (`reload_preserving_identity`), `agents/tool_resolver.py`, `tools/approval_store.py` init lock, `tests/cli/_registry_reload.py`, `tests/tools/test_tool_contract_matrix.py`, `tests/integration/test_live_http_execution.py` (test-only), `tests/server/test_agent_manager_routes.py`, `tests/tools/test_tool_registration.py`, `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` |
| Barge-in fix (source/test) | Bajarildi | `src/openjarvis/speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py`; `tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py`; speech suite **1315 passed / 1 skipped** (`speech_pytest.log`, `speech_pytest_run.json`) |
| Real-mic acceptance (owner attestation + post-fix diagnostics) | Bajarildi (accepted-risk note bilan) | `real_mic_acceptance.json`; post-fix session `e8767a1b` 3 wake / 3/3 barge `stop`/`whole`; owner 5/5 attestation |
| Fresh full pytest | Bajarildi, gate PASS | `full_pytest.log`, `full_pytest_junit.xml`, `full_pytest_run.json` (**0 failed, 15,650 passed, 219 skipped, 0 error**, rc 0) |
| Former failing testlar standalone rerun | Bajarildi | `pytest_failed_rerun.txt`, `pytest_failed_rerun.json` (**7 passed, 0 failed**) |
| Skip tasnifi (219) | Bajarildi | `skip_classification.json` (platform/OS/symlink 140, optional dependency 48, credential/local config 22, expected env 5, collector skipped 4) |
| 22-bo‘lim traceability | Bajarildi | `traceability_22_sections.json` / `.md` (22/22; PASS 13, PASS_WITH_NOTES 9, BLOCKED 0; open sections `[]`) |
| Evidence cross-check | Bajarildi | `evidence_crosscheck.json` (29 mission, DONE 29, dependency issues `[]`, refs missing `[]`; tarixiy `OJ-P12-M02/20261222-214009` `final_validation.json` mismatch unchanged) |
| Post-state | Bajarildi | `post-state.json` (`live_config_unchanged=true`, `live_dbs_unchanged=true`, `live_db_snapshot_matches_p13m01=true`, wake PIDs `[9160, 19044]`, porcelain 718) |
| Final checklist | Bajarildi | `final_checklist.json` / `.md` (20 item: **20 PASS, 0 FAIL**; gate 6/6 PASS) |
| Blocker ro‘yxati | Bajarildi | `blockers.json` (0 open blocker; `BLK-P13M02-01`/`-02`/`-03` resolved) |
| Release notes / changelog | Bajarildi | `release_notes.md`, `changelog_entry.md`, `OPENJARVIS_MASTER_CHANGELOG.md` |
| Final acceptance report | Bajarildi | ushbu fayl |
| Mission status snapshot | Bajarildi | `mission_status_snapshot.json` |
| Rollback/tayyorlik tasdig‘i | Bajarildi | `OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md`; `OJ-P0-M03` evidence `20261222-200531`; `post-state.json` |
| Docs consistency + PDF render/validation + manifest fixed-point | Bajarildi | `docs_consistency.json`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json` |

## 3. FA-01..FA-20 acceptance mezonlari (yakuniy)

| ID | Mezon | Majburiy | Holat | Asos |
|---|---|---|---|---|
| FA-01 | 22 bo‘limli blueprint, 5 hamroh hujjat va PDF mavjud va mos | Ha | PASS | `docs_consistency.json`, `final_validation.json` |
| FA-02 | 14 phase, 29 mission, har biri 20 maydonli spec | Ha | PASS | `final_validation.json` (field_count 20, field_label_min_in_md 29) |
| FA-03 | `OJ-P10-M02` session API nuqsoni tuzatilgan | Ha | PASS | `OJ-P10-M02` evidence `20261222-201908` |
| FA-04 | Full regression 0 failed, 0 collection error; flaky tahlil | Ha | PASS | `OJ-P12-M02` rerun 0 failed; `OJ-P13-M02` fresh full suite **0 failed / 15,650 passed / 219 skipped / 0 error** (rc 0), 7/7 former failing nodeid standalone passed; speech suite 1315 passed / 1 skipped; flaky root causes tuzatildi |
| FA-05 | 4B CPU-only, 2B default-off, 9B explicit-only | Ha | PASS | `preflight.json` routing invariants **10/10 true**; config SHA-256 o‘zgarmagan |
| FA-06 | 91 tool ro‘yxati va enabled 28 tool contract matritsasi bilan | Ha | PASS | `OJ-P2-M02` evidence `20261223-083212`; `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props; `test_generated_matrix_document_is_in_sync` passed) |
| FA-07 | Approval/plan-hash boundary security testlari | Ha | PASS (asosiy; TTL/replay ochiq) | `OJ-P9-M01`, `OJ-P7-M02` evidence `20261223-105130` |
| FA-08 | Unknown computer primitive `BLOCKED`, `file_write` approval | Ha | PASS | `OJ-P4-M01`, `OJ-P6-M02` evidence `20261223-101840`, `OJ-P7-M02` |
| FA-09 | Desktop stale-ID recovery va bounded retry | Ha | PASS | `OJ-P4-M02` evidence `20261223-095831` |
| FA-10 | Browser Playwright live testlari | Ha | PASS | `OJ-P13-M01` C (real Chromium loopback fixture, 7/7); suite 330 |
| FA-11 | Vision/OCR testlari va latency budjeti | Ha | PASS (VLM live QA NOT VERIFIED) | `OJ-P5-M02` evidence `20261223-080609` |
| FA-12 | Voice sintetik sikl verified; real-mic acceptance | Ha | **PASS (owner accepted-risk note)** | Sintetik PASS; tarixiy owner-run 22/36/104 saqlanadi; barge fix offline + post-fix real-mic 3/3 diagnostika (`e8767a1b`) + egasi 5/5 yozma tasdig‘i; post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi; `real_mic_acceptance.json` |
| FA-13 | GUI 7 route 0 console/HTTP xato; session E2E | Ha | PASS | `OJ-P10-M01`, `OJ-P10-M02`, `OJ-P13-M01` F (8/8) |
| FA-14 | Runtime status publisher; doctor `UNKNOWN` asosli | Ha | PASS | `OJ-P9-M02` evidence `20261222-204047`; `OJ-P13-M02` read-only status honest `unverified` |
| FA-15 | Performance P95 baseline va regression gate | Ha | PASS | `OJ-P12-M01` evidence `20261222-211031` |
| FA-16 | A–G acceptance stsenariylari critical PASS | Ha | PASS | `OJ-P13-M01` A–G 7/7 PASS, 65/65 check; evidence `20261223-090317` |
| FA-17 | Rollback/backup va evidence retention mashqi | Ha | PASS | `OJ-P0-M03` evidence `20261222-200531` |
| FA-18 | Hujjat, tracker, changelog sammiti bir xil; secret yo‘q | Ha | PASS | `docs_consistency.json` (all true), secret scan 0 hit; PDF validation PASS; manifest fixed-point `True` |
| FA-19 | Tauri packaged desktop smoke va multi-device | Yo‘q (v1.0 scope’idan tashqari) | PLANNED / future | `TD-15`, `TD-16` |
| FA-20 | Release sign-off va known blockers ro‘yxati | Ha | **PASS** | Ushbu report + `blockers.json`; qaror `RELEASE ACCEPTED` (0 open blocker; owner written authorization) |

## 4. Barge-in fix, blocker recovery, Kokoro pythonw fix va full suite natijasi

### 4.0 Barge-in root cause va fix (real-mic)

- **Root cause:** muted stop-over-echo holatida “stop” so‘zi echo bilan Whisper merge/garbling bo‘lib ketardi; stop segment `too_short` gate bilan filtrlanardi; internal stop matndan ajratilmasdi; “to‘xta” iborasi stop matcherlarida yo‘q edi. Natijada real-mic’da “stop” javobni to‘xtatmasdi.
- **Fix:** `src/openjarvis/speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` — barge STT hotwords (`Stop, toxta`), echo ichidagi stop span, `min_speech_seconds` 0.18 → 0.09 s, `to'xta`/`toxta`/`to'xtang`/`to'xtating`/`Stop, Jarvis`/`stopped` matcherlari.
- **Testlar:** `tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py`; speech suite **1315 passed / 1 skipped / 0 failed** (43.41 s pytest, driver 46.66 s; rc 0).
- **Real-mic tekshiruv:** post-fix diagnostika sessiyasi `e8767a1b` — 3 wake, 3/3 barge `stop`/`whole`, `stop_classification="stop"`, `playback_status="interrupted"`, `failures=0`, `keep_awake=false`, `degraded=false`, holat `listening`. Egasi yozma tasdig‘i barge 5/5 ishlaganini qayd etadi (accepted-risk).

### 4.1 Follow-up: Kokoro TTS `pythonw` stdio fix

- **Root cause (hidden Startup launcher):** `OpenJarvis Wake.vbs` launches the listener with `pythonw.exe`, where `sys.stdout`/`sys.stderr` are `None`. `kokoro/__init__.py` registers a loguru sink on `sys.stderr` at import time and raised `TypeError: Cannot log to objects of type 'NoneType'`; `_import_kokoro()` caught only `ImportError`, so TTS warm-up and every reply synthesis failed.
- **Fix:** `src/openjarvis/speech/kokoro_tts.py` — `_DiscardStream` + `_guard_missing_stdio()` bind `None` stdout/stderr to a discard sink only while importing Kokoro, then restore them to `None`.
- **Regression test:** `tests/speech/test_tts_backends.py::test_kokoro_import_survives_missing_stdio_under_pythonw`.
- **Verification:** standalone `pythonw.exe` probe reports `health=True`, `warm=True`, synth 117,644 bytes / 2.450 s @ 24000 Hz. Owner restarted live listener to load the fix (PIDs `[9160, 19044]`).

### 4.2 Root cause va fix (avvalgi 7 failure)

1. **Registry reload class identity + browser session singleton:** `tool_resolver.ensure_registries_populated()` raw `importlib.reload` ishlatib, tool/channel class obyektlari va `browser._session` kabi singleton’larni buzardi. Fix: `src/openjarvis/core/registry.py` da `reload_preserving_identity`; `agents/tool_resolver.py` va `tests/cli/_registry_reload.py` unga o‘tkazildi.
2. **Module-scoped `live_matrix` fixture ordering:** `tests/tools/test_tool_contract_matrix.py::live_matrix` function-scoped `_clean_registries`’dan oldin qurilardi. Fix: fixture `build_matrix()` oldidan `ToolRegistry`/`ChannelRegistry`’ni tozalaydi.
3. **`approval_store` sqlite init lock:** xdist’da `database is locked`. Fix: `src/openjarvis/tools/approval_store.py` init serializatsiyasi (`_INIT_LOCK`, timeout 30 s, `check_same_thread=False`).
4. **Live HTTP execution receipt contract drift (test-only):** `tests/integration/test_live_http_execution.py` 2 testi P2-M02 contract’iga moslashtirildi; source o‘zgartirilmadi.
5. **Capability matrix doc sync:** `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props, 1 qator diff).

### 4.3 Yakuniy natija

| Tekshiruv | Natija |
|---|---|
| Fresh full suite (`pytest tests -n auto -q --tb=short --junitxml=...`) | **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total; 864.58 s pytest; driver 868.44 s / 00:14:28; **rc 0**) |
| Speech suite (`pytest tests/speech -q`) | **1315 passed, 1 skipped, 0 failed** (43.41 s; rc 0) |
| Former failing 7 nodeid standalone rerun (xdist’siz) | **7 passed, 0 failed** |
| Skip tasnifi (219) | platform/OS/symlink 140, optional dependency 48, credential/local config 22, expected env 5, collector skipped 4 |

### 4.4 Skip tasnifi (219)

| Guruh | Soni |
|---|---:|
| platform/OS/symlink | 140 |
| optional dependency | 48 |
| credential/local config | 22 |
| expected environment state | 5 |
| collector skipped | 4 |
| **Jami** | **219** |

## 5. Blocker’lar

| ID | Severity | Holat | Qarz / sabab | Majburiy FA | Yechim |
|---|---|---|---|---|---|
| **BLK-P13M02-01** | Critical | **RESOLVED** | FA-12 owner-run real-mic acceptance | FA-12 (Majburiy `Ha`) | Barge fix + post-fix diagnostics 3/3 + egasi yozma accepted-risk release ruxsati (`real_mic_acceptance.json`) |
| **BLK-P13M02-02** | Critical | **RESOLVED** | Avvalgi fresh full suite 7 failed | Full suite 0 failed; FA-04 | Fresh full suite 0 failed (15,650 passed / 219 skipped / rc 0); 7/7 former failing nodeid standalone passed |
| **BLK-P13M02-03** | High | **RESOLVED** | `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` drift | FA-06 / docs consistency | Matrix doc qayta generatsiya qilindi; `test_generated_matrix_document_is_in_sync` passed |

To‘liq tafsilot: `blockers.json`.

## 6. Rollback / recovery

- Release accepted; evidence in-place `20261223-161200/` ichida yangilandi.
- Source/test o‘zgarishlari: blocker recovery (`core/registry.py`, `agents/tool_resolver.py`, `tools/approval_store.py`, testlar, `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md`), Kokoro pythonw fix (`speech/kokoro_tts.py`) va barge fix (`speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py`, testlar). Ular alohida revert/korrektsiya qilinishi mumkin.
- Live config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) preflight = post-state; live `C:\Users\i7\.openjarvis` memory/sessions/approvals DB va status fayllariga yozilmadi (`post-state.json`: `live_dbs_unchanged=true`, `live_db_snapshot_matches_p13m01=true`).
- Evidence va docs o‘zgarishlari untracked `docs/` ichida. Destructive Git buyruqlari ishlatilmagan.
- Rollback runbook: `docs/master_blueprint_v1.0/OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md`; `OJ-P0-M03` evidence `20261222-200531`.

## 7. Progress va keyingi qadam

- Weighted progress **100.00%**; status taqsimoti **DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0**; P13 100.00% (M01 DONE=100, M02 DONE=100; weighted 5.00).
- Keyingi dependency-ready mission **yo‘q**; barcha 29 mission DONE.
- Release accepted; keyingi qadam — foydalanuvchi ishlatishi va ehtiyoj bo‘lsa yangi reja ochish.

## 8. Halol cheklovlar

- **Accepted-risk:** post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o‘lchanmadi; egasi ular avval bajarilganligini va barge 5/5 ishlaganini yozma tasdiqladi. Post-fix real-mic barge 3/3 diagnostika bilan tasdiqlangan.
- VLM live QA, credential-based integratsiyalar, Tauri packaged desktop smoke va multi-device `NOT VERIFIED`/`PLANNED` — oldingi mission’lardagi halol belgilar saqlanadi.
- `OJ-P12-M02` manifestidagi tarixiy `final_validation.json` hash mismatch o‘zgartirilmadi; `evidence_crosscheck.json` da halol qayd etilgan.
- Historical intermediate evidence `20261223-094337` (initial 7 failed) va `20261223-101940` (5 failed intermediate) o‘zgartirilmadi; yakuniy evidence `20261223-161200/`.
