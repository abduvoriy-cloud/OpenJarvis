# OpenJarvis v1.0 — Release Notes (OJ-P13-M02 acceptance)

**Sana:** 2026-12-23
**Holat:** **RELEASE ACCEPTED** — `OJ-P13-M02` **DONE** (owner written authorization; FA-12 owner accepted-risk note bilan PASS)
**Mission:** OJ-P13-M02 — Final product acceptance & release sign-off (Phase 13, Critical)
**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`

## 1. Release holati

OpenJarvis v1.0 **RELEASE ACCEPTED**. `OJ-P13-M02` DONE; final checklist 20/20 PASS, gate 6/6 PASS, ochiq blocker 0. Barcha 29 mission DONE, weighted progress **100.00%**. Release qarori egasining yozma ruxsati bilan imzolandi.

| Blocker | Severity | Holat | Qisqacha |
|---|---|---|---|
| `BLK-P13M02-01` | Critical | **RESOLVED** | FA-12 owner accepted-risk + barge fix + post-fix diagnostics 3/3 + egasi 5/5 yozma tasdig‘i |
| `BLK-P13M02-02` | Critical | **RESOLVED** | Avvalgi fresh full suite 7 failed root-cause qilindi; endi **0 failed / 15,650 passed / 219 skipped / 0 error** (rc 0) |
| `BLK-P13M02-03` | High | **RESOLVED** | `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props) |

## 2. Barge-in fix (real-mic)

- **Root cause:** echo-over-stop holatida “stop” Whisper’da echo bilan qo‘shilib buzilardi; `too_short` gate stop segmentni to‘sardi; internal stop matndan ajratilmasdi; “to‘xta” stop matcherlari orasida yo‘q edi.
- **Fix:** `src/openjarvis/speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` — barge STT hotwords (`Stop, toxta`), echo ichidagi stop span, `min_speech_seconds` 0.18 → 0.09 s, `to'xta`/`toxta`/`to'xtang`/`to'xtating`/`Stop, Jarvis`/`stopped` matcherlari.
- **Testlar:** `tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py`; speech suite **1315 passed / 1 skipped / 0 failed** (43.41 s pytest / 46.66 s driver; rc 0).
- **Real-mic:** post-fix diagnostika sessiyasi `e8767a1b` — 3 wake, 3/3 barge `stop`/`whole`, `stop_classification="stop"`, `playback_status="interrupted"`, `failures=0`, `keep_awake=false`, `degraded=false`. Egasi yozma tasdig‘i barge **5/5** ishlaganini qayd etadi (`real_mic_acceptance.json`).

## 2.1 Blocker recovery (source/test o‘zgarishlari)

- `src/openjarvis/core/registry.py` — `reload_preserving_identity` helper.
- `src/openjarvis/agents/tool_resolver.py` — identity-preserving reload.
- `src/openjarvis/tools/approval_store.py` — sqlite init serializatsiyasi (`_INIT_LOCK`, timeout 30 s, `check_same_thread=False`).
- `tests/cli/_registry_reload.py`, `tests/tools/test_tool_contract_matrix.py`, `tests/integration/test_live_http_execution.py` (test-only), `tests/server/test_agent_manager_routes.py`, `tests/tools/test_tool_registration.py`.
- `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` — qayta generatsiya (`vision_screen` 5→7 props).

## 2.2 Follow-up Kokoro TTS `pythonw` stdio fix

- **Root cause:** hidden Startup listener runs under `pythonw.exe` with `sys.stdout`/`sys.stderr` = `None`; Kokoro's loguru sink registration raised `TypeError: Cannot log to objects of type 'NoneType'`, breaking TTS warm-up and reply synthesis.
- **Fix:** `src/openjarvis/speech/kokoro_tts.py` — `_DiscardStream` + `_guard_missing_stdio()` around `_import_kokoro`; regression test `test_kokoro_import_survives_missing_stdio_under_pythonw` in `tests/speech/test_tts_backends.py`.
- **Verification:** `pythonw.exe` probe `health=True`, `warm=True`, synth 117,644 bytes / 2.450 s @ 24000 Hz; speech suite 1315 passed / 1 skipped; fresh full suite green. Live config/DB unchanged; owner restarted listener (PIDs `[9160, 19044]`).

## 3. Nima o‘zgarmadi (config/runtime)

- Live config `C:\Users\i7\.openjarvis\config.toml` SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) preflight = post-state.
- Routing invariantlari **10/10 true**: `qwen3.5:4b` CPU-only default, `qwen3.5:2b` default-off, `qwen3.5:9b` explicit-only, Ollama `localhost:11434`, voice `bm_george`, wake `--no-keep-awake`.
- Live DB (`memory.db`, `sessions.db`, `approvals.db`) o‘zgarmadi; agent tomonidan wake listener to‘xtatilmadi va mikrofon avtomatik ochilmadi; egasi TTS fix yuklashi uchun listener'ni qayta ishga tushirdi (yangi PIDs `[9160, 19044]`).

## 4. Nima o‘zgardi (docs/evidence)

- `OPENJARVIS_MISSION_TRACKER.md`: `OJ-P13-M02` **DONE**; status DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0; weighted **100.00%**; keyingi mission —; baseline 718 (343 modified, 375 untracked, 0 staged) + source/test change note; §5.2/§5.3 RELEASE ACCEPTED.
- `OPENJARVIS_CURRENT_STATE.md`: baseline 718/343, oxirgi mission natijasi DONE/RELEASE ACCEPTED, §6/§7 green full suite + speech suite + 7/7 rerun, §8.12 barge fix + accepted-risk, §10, §11, §12 item 16 va yakuniy qaror `RELEASE ACCEPTED`.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`: header keyingi mission —, weighted distribution; §13 P13-M02 DONE/RELEASE ACCEPTED natijasi.
- `OPENJARVIS_MASTER_CHANGELOG.md`: `[1.0.0+OJ-P13-M02]` yozuvi (Added/Changed/Verification/Risks/Rollback) barge fix, owner attestation va yangi suite raqamlari bilan.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf`: header, §1.2–1.4, §3.2, §4.2, §4.4–4.5, §12.3, §13.30, §14.3–14.5, §17.2–17.3, §18, FA-04/FA-12/FA-18/FA-20, §20.2–20.5, §22.8; PDF qayta render va validation.
- `OPENJARVIS_DAILY_REPORT_2026-12-23.md`: yakuniy holat 29 DONE / 100.00% / RELEASE ACCEPTED.
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` (preflight, doctor, status, full pytest log/JUnit/run, speech pytest log/run, real_mic_acceptance, skip classification, failed rerun, traceability, cross-check, post-state, checklist, blockers, final acceptance report, release notes, snapshot, changelog entry, acceptance, mission report, docs consistency, render checks, final validation, manifest). Tarixiy `20261223-094337` va `20261223-101940` o‘zgartirilmadi.

## 5. Tasdiqlangan natijalar

- **Fresh full suite:** **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total; 864.58 s pytest; driver 868.44 s / 00:14:28; **rc 0**); former failing 7 nodeid standalone rerun **7 passed / 0 failed**.
- **Speech suite:** **1315 passed, 1 skipped, 0 failed** (43.41 s; rc 0).
- **Real-mic acceptance:** post-fix session `e8767a1b` — 3 wake, 3/3 barge `stop`/`whole`, 0 failures; owner written attestation (earlier 10+ wake/silent/mic-busy trials + barge 5/5) — accepted-risk note.
- **Routing:** 4B CPU-only (`size_vram=0`, `num_gpu=0`), 2B default-off, 9B explicit-only — **10/10 true**.
- **Rollback:** tayyor (`OJ-P0-M03` evidence `20261222-200531`; runbook mavjud); source/test o‘zgarishlari hujjatlashtirilgan; live config/DB o‘zgarmagan.
- **Docs consistency:** PASS (`docs_consistency.json`); secret scan 0 hit.
- **PDF render/validation:** PASS (`bp_render_checks.json`, `final_validation.json`).
- **Manifest fixed-point:** PASS (`manifest_hash_mismatches=[]`, `FIXED_POINT=True`).
- **22-bo‘lim traceability:** 22/22 (PASS 13, PASS_WITH_NOTES 9, BLOCKED 0).
- **Doctor/status:** doctor 81 check (16 ok / 62 warn / 3 info / 0 fail); status `readonly=true`, `overall_status="unverified"` (honest).
- **Evidence cross-check:** 29 mission, DONE 29, dependency issues `[]`, refs missing `[]`; tarixiy `OJ-P12-M02` manifest mismatch o‘zgartirilmadi.
- **Final checklist:** 20/20 PASS; gate 6/6 PASS.

## 6. Halol cheklovlar

- **Accepted-risk:** post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o‘lchanmadi; egasi ular avval bajarilganligini va barge 5/5 ishlaganini yozma tasdiqladi. Post-fix real-mic barge 3/3 diagnostika bilan tasdiqlangan.
- VLM live QA `NOT VERIFIED`; credential-based integratsiyalar `NOT VERIFIED`; Tauri packaged desktop smoke `NOT VERIFIED` (TD-15); multi-device `PLANNED` (FA-19).
- `OJ-P12-M02` tarixiy `final_validation.json` hash mismatch o‘zgartirilmadi.
