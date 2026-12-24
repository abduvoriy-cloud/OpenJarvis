# OJ-P13-M02 — Acceptance

**Mission:** OJ-P13-M02 — Final product acceptance & release sign-off
**Phase:** Phase 13 · **Priority:** Critical · **Sana:** 2026-12-23
**Status:** **DONE**
**Yakuniy qaror:** **RELEASE ACCEPTED** (owner written authorization; FA-12 owner accepted-risk note bilan PASS)
**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`

## 1. Mission spec (20 maydon)

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P13-M02 |
| **Title** | Final product acceptance & release sign-off |
| **Phase** | Phase 13 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | Barcha acceptance mezonlari, hujjatlar, evidence va recovery rejasi asosida v1.0 mahsulotni rasman qabul qilish yoki aniq bloklovchilar bilan rad etish. |
| **User / product value** | “Ishlaydi” degan da’voni imzolanadigan, tekshiriladigan qaror bilan yakunlash. |
| **In scope** | Final checklist; 22 blueprint bo‘limi bo‘yicha traceability; blocker ro‘yxati; release notes/changelog; final acceptance report; rollback/tayyorlik tasdig‘i. |
| **Out of scope** | Blocker’larni yashirish; acceptance’siz release e’lon qilish; foydalanuvchi ma’lumotlarini o‘chirish; real-mic trial’larni avtomatik boshlash. |
| **Dependencies** | OJ-P13-M01 |
| **Inputs / existing evidence** | A–G matrix; full regression logi; performance report; security/approval evidence; doctor/status; barcha mission tracker statuslari; owner-run real-mic protokoli. |
| **Likely files / modules** | `OPENJARVIS_MISSION_TRACKER.md`; `OPENJARVIS_CURRENT_STATE.md`; `OPENJARVIS_MASTER_CHANGELOG.md`; final acceptance report; blocker-recovery `core/registry.py`, `agents/tool_resolver.py`, `tools/approval_store.py`; barge fix `speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` va testlar. |
| **Technical tasks** | Har phase gate’ini tekshirish; blocker va risklarni tasniflash; 20 maydonli mission evidence’larini solishtirish; fresh full suite’ni yashil qilish; final checklistni to‘ldirish; qaror: ACCEPTED yoki REJECTED/BLOCKED; keyingi release rejasini yozish. |
| **Interfaces / contracts** | Mission tracker status; acceptance report; changelog; rollback runbook; release checklist; owner-run real-mic protocol. |
| **Security / safety constraints** | Final hisobotda secret yo‘q; foydalanuvchi ma’lumotlari sanitized; ochiq blocker’lar halol ko‘rsatiladi; live config/DB’ga yozilmaydi; mikrofon avtomatik ochilmaydi. |
| **Acceptance criteria** | Barcha critical acceptance mezonlari PASS; 0 critical blocker; full suite 0 failed; 4B CPU-only, 2B default-off, 9B explicit-only tasdiqlangan; rollback tayyor; hujjatlar bir-biriga mos. |
| **Verification / tests** | Checklist review; evidence cross-check; fresh full pytest log; speech suite; standalone failed rerun; skip tasnifi; 22-bo‘lim traceability; `/api/ps`; doctor/status; docs consistency skripti; PDF render/validation; manifest fixed-point. |
| **Required evidence / artifacts** | Signed-off acceptance report; final checklist; mission status snapshot; changelog entry; release notes; blockers; traceability; cross-check; validation; manifest; real_mic_acceptance. |
| **Risks & mitigation** | Ochiq risklarni “critical emas” deb yengillashtirish; evidence eskirishi; blocker’larni yashirish. Mitigation: timestamp, mustaqil cross-check, blocker’lar alohida ID bilan, owner accepted-risk yozma qayd etiladi. |
| **Rollback / recovery** | Source/test o‘zgarishlari (blocker recovery, Kokoro pythonw fix, barge fix) alohida revert qilinadi; live config/DB o‘zgarmadi; rollback runbook mavjud. |

## 2. Acceptance natijasi

### 2.1 Bajarilgan (mission scope)

- Blocker recovery: avvalgi 7 full-suite failure root-cause qilib tuzatildi — xdist registry reload class identity + browser session singleton (`src/openjarvis/core/registry.py::reload_preserving_identity`, `agents/tool_resolver.py`), module-scoped `live_matrix` fixture ordering, `tools/approval_store.py` sqlite init lock, `tests/integration/test_live_http_execution.py` early-failure receipt test expectations (test-only, P2-M02 xulqi) va `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiyasi. `BLK-P13M02-02` va `BLK-P13M02-03` **resolved**.
- Barge-in fix: echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop extraction va “to‘xta” matcher muammosi tuzatildi (`speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar); speech suite **1315 passed / 1 skipped / 0 failed** (43.41 s; rc 0).
- Real-mic acceptance (owner accepted-risk): post-fix session `e8767a1b` — 3 wake, 3/3 barge `stop`/`whole`, `stop_classification="stop"`, `playback_status="interrupted"`, `failures=0`; egasi yozma tasdig‘i barge 5/5 ishlaganini va avvalgi 10+ wake/silent/mic-busy urinishlari bajarilganligini qayd etadi; post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi (`real_mic_acceptance.json`). `BLK-P13M02-01` **resolved**.
- Pre-flight: routing invariantlari **10/10 true**; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B); HEAD `debe66644223943788c843e1c5341b3e421c9f10`; porcelain 718 (343 modified, 375 untracked, 0 staged); 932 `test_*.py`; ports API 8000 false / GUI 5173 false / Ollama 11434 true; `/api/ps` `qwen3.5:4b` yuklangan (`size_vram=0`); preflight wake PIDs `[]`, post-state wake PIDs `[9160, 19044]`.
- Doctor/status: doctor rc 0 — 81 check (16 ok / 62 warn / 3 info / **0 fail**); status rc 0 — `readonly=true`, `overall_status="unverified"`, komponentlar `unknown` (status dir yo‘q — honest).
- Fresh full suite: **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total; 864.58 s pytest; driver 868.44 s / 00:14:28; **rc 0**).
- Former failing 7 nodeid standalone rerun: **7 passed, 0 failed**.
- Skip tasnifi (219): platform/OS/symlink 140, optional dependency 48, credential/local config 22, expected env 5, collector skipped 4.
- 22-bo‘lim traceability: **22/22** (PASS 13, PASS_WITH_NOTES 9, BLOCKED 0; open sections `[]`).
- Evidence cross-check: 29 mission, DONE 29, dependency issues `[]`, refs missing `[]`; tarixiy `OJ-P12-M02` manifest mismatch o‘zgartirilmadi.
- Post-state: config/live DB unchanged, `live_db_snapshot_matches_p13m01=true`, wake PIDs `[9160, 19044]`, porcelain 718.
- Final checklist: 20 item — **20 PASS, 0 FAIL**; gate 6/6 PASS.
- Blocker ro‘yxati: 0 open blocker; 3 resolved (`BLK-P13M02-01`, `BLK-P13M02-02`, `BLK-P13M02-03`).
- Release notes/changelog, final acceptance report, snapshot, docs consistency, PDF render/validation, manifest fixed-point.

### 2.1.1 Follow-up Kokoro TTS `pythonw` fix

- Startup launcher `pythonw.exe` da `sys.stdout`/`sys.stderr` `None` bo‘lgani uchun Kokoro importida loguru `TypeError` berardi va TTS warmup/har reply synth fail bo‘lardi.
- Fix: `src/openjarvis/speech/kokoro_tts.py` (`_DiscardStream` + `_guard_missing_stdio()` import paytida); regression test `test_kokoro_import_survives_missing_stdio_under_pythonw`; `pythonw.exe` probe `health=True`, `warm=True`, synth 117,644 bytes / 2.450 s @ 24000 Hz. Live config/DB o‘zgarmadi; egasi listener'ni qayta ishga tushirdi (yangi PIDs `[9160, 19044]`).

### 2.2 Gate shartlari (6/6 PASS)

| Shart | Natija | Asos |
|---|---|---|
| Barcha critical acceptance mezonlari PASS | PASS | FA-12 `PASS` (owner accepted-risk note), FA-20 `PASS` |
| 0 critical blocker | PASS | 0 open; `BLK-P13M02-01` resolved |
| Full suite 0 failed | PASS | 0 failed / 15,650 passed / 219 skipped / 0 error (rc 0) |
| 4B CPU-only, 2B default-off, 9B explicit-only | PASS | 10/10 true |
| Rollback tayyor | PASS | `OJ-P0-M03`; live config/DB unchanged |
| Hujjatlar bir-biriga mos | PASS | `docs_consistency.json`; PDF validation |

## 3. Yakuniy qaror

**`RELEASE ACCEPTED`; `OJ-P13-M02` DONE.**

- Progress: weighted **100.00%** (DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0); P13 100.00% (M01 DONE=100, M02 DONE=100; weighted 5.00).
- Barcha 29 mission DONE; keyingi dependency-ready mission yo‘q.
- Halol accepted-risk: post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o‘lchanmadi (owner attested earlier); post-fix real-mic barge 3/3 diagnostika + owner 5/5 tasdig‘i.

## 4. Blocker’lar

| ID | Severity | Holat | Qisqacha |
|---|---|---|---|
| `BLK-P13M02-01` | Critical | **RESOLVED** | FA-12 — barge fix + post-fix diagnostics 3/3 + egasi 5/5 yozma tasdig‘i + accepted-risk release ruxsati |
| `BLK-P13M02-02` | Critical | **RESOLVED** | Avvalgi 7 full-suite failure root-cause qilindi; fresh full suite 0 failed (15,650 passed / 219 skipped / rc 0); 7/7 former failing nodeid standalone passed |
| `BLK-P13M02-03` | High | **RESOLVED** | `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi; `test_generated_matrix_document_is_in_sync` passed |

To‘liq tafsilot: `blockers.json`, `final_acceptance_report.md`.

## 5. Not verified (halol cheklovlar)

- Post-fix 10+ wake / silent-capture / mic-busy-DEGRADED trials alohida qayta o‘lchanmadi — owner attested earlier (accepted-risk).
- VLM live QA — `NOT VERIFIED`.
- Credential-based channels/connectors/integrations — `NOT VERIFIED`.
- Tauri packaged desktop smoke — `NOT VERIFIED` (`TD-15`).
- Multi-device expansion — `PLANNED` (`FA-19`, v1.0 scope’idan tashqari).

## 6. Evidence indeksi

`preflight.json`, `doctor.json`, `status.json`, `full_pytest.log`, `full_pytest_junit.xml`, `full_pytest_run.json`, `speech_pytest.log`, `speech_pytest_run.json`, `real_mic_acceptance.json`, `skip_classification.json`, `pytest_failed_rerun.txt`, `pytest_failed_rerun.json`, `traceability_22_sections.json`, `traceability_22_sections.md`, `evidence_crosscheck.json`, `post-state.json`, `final_checklist.json`, `final_checklist.md`, `blockers.json`, `final_acceptance_report.md`, `release_notes.md`, `mission_status_snapshot.json`, `changelog_entry.md`, `acceptance.md`, `MISSION_REPORT.md`, `docs_consistency.json`, `commands.log`, `run-summary.json`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`, helper skriptlar `p13m02_*.py`.
