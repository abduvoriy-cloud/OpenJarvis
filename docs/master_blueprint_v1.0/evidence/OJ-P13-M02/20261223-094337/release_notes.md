# OpenJarvis v1.0 — Release Notes (OJ-P13-M02 acceptance)

**Sana:** 2026-12-23
**Holat:** **RELEASE ACCEPTED EMAS** — `OJ-P13-M02` **BLOCKED**
**Mission:** OJ-P13-M02 — Final product acceptance & release sign-off (Phase 13, Critical)
**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-094337/`

## 1. Release holati

Bu hujjat v1.0 release sign-off urinishining natijasidir. **Release qilinmaydi**: 2 critical blocker ochiq va 1 high blocker ochiq.

| Blocker | Severity | Qisqacha |
|---|---|---|
| `BLK-P13M02-01` | Critical | FA-12 `PARTIAL` — yangi 10+ owner-run real-mic trials `NOT VERIFIED` |
| `BLK-P13M02-02` | Critical | Fresh full suite 0 failed emas — 7 failed (3 deterministik + 4 xdist flaky) |
| `BLK-P13M02-03` | High | `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` `vision_screen` 5 vs 7 props |

## 2. Nima o‘zgarmadi (kod/config)

- App source code, testlar, config va runtime policy **o‘zgartirilmadi** (acceptance/sign-off mission; yangi implementation out-of-scope).
- Live config `C:\Users\i7\.openjarvis\config.toml` SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) preflight = post-state.
- Routing invariantlari **10/10 true**: `qwen3.5:4b` CPU-only default, `qwen3.5:2b` default-off, `qwen3.5:9b` explicit-only, Ollama `localhost:11434`, voice `bm_george`, wake `--no-keep-awake`.
- Live DB (`memory.db`, `sessions.db`, `approvals.db`) o‘zgarmadi; wake listener PIDs `[4900, 26976]` to‘xtatilmadi.

## 3. Nima o‘zgardi (docs/evidence)

- `OPENJARVIS_MISSION_TRACKER.md`: `OJ-P13-M02` NEXT → **BLOCKED**; status DONE=28, BLOCKED=1, NEXT=0, READY=0, PLANNED=0; weighted **97.50%** o‘zgarmadi; keyingi mission —; §5.2 BLOCKED natija; §5.3 release gate.
- `OPENJARVIS_CURRENT_STATE.md`: P13-M02 natijalari (§8.12), 932 test fayli, §11 B-10/B-14/B-15/B-16, yakuniy qaror `RELEASE ACCEPTED EMAS`.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`: header keyingi mission —, weighted distribution; §13 P13-M02 BLOCKED natijasi.
- `OPENJARVIS_MASTER_CHANGELOG.md`: `[1.0.0+OJ-P13-M02]` yozuvi (Added/Changed/Verification/Risks/Rollback).
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf`: §1.2–1.4, §3.2 NFR-05/06, §4.2, §4.4–4.5, §12.2–12.3, §13.1/§13.30, §14.3–14.5, §17.2–17.3, §18 (TD-09, TD-12, TD-19, TD-21, TD-22), §20.2–20.5, §22.8; PDF qayta render.
- Yangi evidence: `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-094337/` (preflight, doctor, status, full pytest log/JUnit/run, skip classification, failed rerun, traceability, cross-check, post-state, checklist, blockers, final acceptance report, release notes, snapshot, changelog entry, docs consistency, render checks, final validation, manifest).

## 4. Tasdiqlangan natijalar

- **Routing:** 4B CPU-only (`size_vram=0`, `num_gpu=0`), 2B default-off, 9B explicit-only — **10/10 true**.
- **Rollback:** tayyor (`OJ-P0-M03` evidence `20261222-200531`; runbook mavjud); app code/config o‘zgarmagan.
- **Docs consistency:** PASS (`docs_consistency.json`); secret scan 0 hit.
- **PDF render/validation:** PASS (`bp_render_checks.json`, `final_validation.json`).
- **Manifest fixed-point:** PASS (`manifest_hash_mismatches=[]`, `FIXED_POINT=True`).
- **22-bo‘lim traceability:** 22/22 (PASS 12, PASS_WITH_NOTES 8, PARTIAL 1 §15, BLOCKED 1 §20).
- **Doctor/status:** doctor 81 check (16 ok / 62 warn / 3 info / 0 fail); status `readonly=true`, `overall_status="unverified"` (honest).
- **Evidence cross-check:** 29 mission, dependency issues `[]`, refs missing `[]`; tarixiy `OJ-P12-M02` manifest mismatch o‘zgartirilmadi.

## 5. Ochiq blokerlar tafsiloti

### BLK-P13M02-01 (Critical) — FA-12 owner-run real-mic

- Sintetik voice loop PASS (`OJ-P13-M01` A synthetic stop-over-reply).
- `OJ-P8-M02` tarixiy owner-run diagnostikasi (22 session / 36 wake trial / 104 turn; false-wake proxy 3 = 8.33%) o‘zgartirilmagan holda amal qiladi.
- **Yangi 10+ owner-run real-mic trials `NOT VERIFIED`** — egasi ishtiroki yoki yozma accepted-risk talab qilinadi.

### BLK-P13M02-02 (Critical) — fresh full suite

- `pytest tests -n auto -q --tb=short --junitxml=...`: **7 failed, 15,567 passed, 219 skipped, 0 error** (15,793 total; 285.65 s / 4:45 pytest; driver 288.38 s / 4:48; rc 1).
- Standalone rerun (xdist’siz): 4 passed (flaky: `test_confirm_callback_waits_for_gui_approval`, `test_pilot_tools_visible_in_registry_and_undeclared_rejected`, `test_engine_is_callable_and_returns_context`, `test_desktop_backend_capture_region_validation_and_script_replacement`), **3 deterministik failed**:
  1. `tests/integration/test_live_http_execution.py::test_live_http_reports_a_tool_failure_instead_of_hiding_it` (`assert "receipts" not in orch`).
  2. `tests/integration/test_live_http_execution.py::test_live_http_blocked_step_is_reported_with_a_blocked_receipt` (`{"failed": 2, "blocked": 1}` vs `{"blocked": 1}`).
  3. `tests/tools/test_tool_contract_matrix.py::test_generated_matrix_document_is_in_sync` (`vision_screen` 5 vs 7 props).

### BLK-P13M02-03 (High) — capability matrix doc sync

- `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` `vision_screen` 5 props; live registry 7 props (`region`/`ocr_first` P5-M02 qo‘shgan). Hujjat qayta generatsiya qilinmagan.

## 6. Qayta topshirish sharti

1. Egasi bilan yangi 10+ owner-run real-mic trials bajarilib, natijalar protokol bo‘yicha qayd etiladi yoki egasi yozma accepted-risk beradi.
2. 3 deterministik failure alohida remediation mission’da tuzatiladi (P13-M02 scope’ida kod/test o‘zgartirilmadi).
3. Fresh full suite 0 failed (yoki flaky’lar standalone pass + deterministik 0 failure).
4. `OJ-P13-M02` qayta ishga tushirilib, qaror yangilanadi.

## 7. Halol cheklovlar

- Real-mic owner-run 10+ trials `NOT VERIFIED`; VLM live QA `NOT VERIFIED`; credential-based integratsiyalar `NOT VERIFIED`; Tauri packaged desktop smoke `NOT VERIFIED`; multi-device `PLANNED`.
- `OJ-P12-M02` tarixiy `final_validation.json` hash mismatch o‘zgartirilmadi.
- Release qilinmaydi; oldingi barqaror holat saqlanadi.
