# OpenJarvis v1.0 — Release Notes (OJ-P13-M02 acceptance)

**Sana:** 2026-12-23
**Holat:** **RELEASE ACCEPTED EMAS** — `OJ-P13-M02` **BLOCKED**
**Mission:** OJ-P13-M02 — Final product acceptance & release sign-off (Phase 13, Critical)
**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-103322/`

## 1. Release holati

Bu hujjat v1.0 release sign-off urinishining natijasidir. **Release qilinmaydi**: 1 critical blocker ochiq (`BLK-P13M02-01` — FA-12 owner-run real-mic). Blocker recovery’dan keyin full suite yashil va boshqa blocker’lar yopildi.

| Blocker | Severity | Holat | Qisqacha |
|---|---|---|---|
| `BLK-P13M02-01` | Critical | **OPEN** | FA-12 `PARTIAL` — yangi 10+ owner-run real-mic trials `NOT VERIFIED` |
| `BLK-P13M02-02` | Critical | **RESOLVED** | Avvalgi fresh full suite 7 failed root-cause qilindi; endi **0 failed / 15,574 passed / 219 skipped / 0 error** (rc 0) |
| `BLK-P13M02-03` | High | **RESOLVED** | `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props) |

## 2. Blocker recovery (source/test o‘zgarishlari)

- `src/openjarvis/core/registry.py` — yangi `reload_preserving_identity` helper (eski class obyektlarini modul namespace va registry entry’larida tiklaydi; module-level singleton instance’larni `__class__` orqali qayta bog‘laydi).
- `src/openjarvis/agents/tool_resolver.py` — `ensure_registries_populated()` raw `importlib.reload` o‘rniga `reload_preserving_identity` ishlatadi.
- `src/openjarvis/tools/approval_store.py` — sqlite init serializatsiyasi (`_INIT_LOCK`, timeout 30 s, `check_same_thread=False`) — xdist `database is locked` flake tuzatildi.
- `tests/cli/_registry_reload.py` — source helper’ga delegatsiya.
- `tests/tools/test_tool_contract_matrix.py` — `live_matrix` fixture registry’larni `build_matrix()` oldidan tozalaydi.
- `tests/integration/test_live_http_execution.py` — 2 early-failure receipt testi P2-M02 contract’iga moslashtirildi (test-only).
- `tests/server/test_agent_manager_routes.py`, `tests/tools/test_tool_registration.py` — reload helper’dan foydalanadi.
- `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` — qayta generatsiya qilindi (`vision_screen` 5→7 props, 1 qator diff).

## 3. Nima o‘zgarmadi (config/runtime)

- Live config `C:\Users\i7\.openjarvis\config.toml` SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) preflight = post-state.
- Routing invariantlari **10/10 true**: `qwen3.5:4b` CPU-only default, `qwen3.5:2b` default-off, `qwen3.5:9b` explicit-only, Ollama `localhost:11434`, voice `bm_george`, wake `--no-keep-awake`.
- Live DB (`memory.db`, `sessions.db`, `approvals.db`) o‘zgarmadi; wake listener PIDs `[4900, 26976]` to‘xtatilmadi; mikrofon avtomatik ochilmadi.

## 4. Nima o‘zgardi (docs/evidence)

- `OPENJARVIS_MISSION_TRACKER.md`: `OJ-P13-M02` **BLOCKED**; status DONE=28, BLOCKED=1, NEXT=0, READY=0, PLANNED=0; weighted **97.50%** o‘zgarmadi; keyingi mission —; baseline 718 (343 modified, 375 untracked, 0 staged) + source/test change note; §5.2/§5.3 blocker recovery natijasi.
- `OPENJARVIS_CURRENT_STATE.md`: baseline 718/343, Oxirgi mission natijasi, §6/§7 green full suite va 7/7 rerun, §8.12 blocker recovery, §10, §11 B-10 yangilandi, B-15/B-16 **resolved**, §12 item 16 va yakuniy qaror `RELEASE ACCEPTED EMAS`.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`: header keyingi mission —, weighted distribution; §13 P13-M02 BLOCKED natijasi, blocker recovery, resolved blocker’lar, qayta topshirish sharti.
- `OPENJARVIS_MASTER_CHANGELOG.md`: `[1.0.0+OJ-P13-M02]` yozuvi (Added/Changed/Verification/Risks/Rollback) blocker recovery bilan yangilandi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf`: header, §1.2–1.4, §3.2 NFR-06 VERIFIED, §4.2 (Verification/receipts, Testing), §4.4–4.5, §12.3, §13.30, §14.4, §17.2–17.3, §18 (TD-09, TD-21/TD-22 CLOSED), FA-04/FA-06/FA-18/FA-20, §20.2–20.4, §22.8; PDF qayta render va validation.
- Yangi evidence: `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-103322/` (preflight, doctor, status, full pytest log/JUnit/run, skip classification, failed rerun, traceability, cross-check, post-state, checklist, blockers, final acceptance report, release notes, snapshot, changelog entry, docs consistency, render checks, final validation, manifest). Tarixiy `20261223-094337` va `20261223-101940` o‘zgartirilmadi.

## 5. Tasdiqlangan natijalar

- **Fresh full suite:** **0 failed, 15,574 passed, 219 skipped, 0 error** (15,793 total; 313.00 s / 5:12 pytest; driver 315.38 s / 5:15; **rc 0**); former failing 7 nodeid standalone rerun **7 passed / 0 failed**.
- **Routing:** 4B CPU-only (`size_vram=0`, `num_gpu=0`), 2B default-off, 9B explicit-only — **10/10 true**.
- **Rollback:** tayyor (`OJ-P0-M03` evidence `20261222-200531`; runbook mavjud); blocker recovery source/test o‘zgarishlari hujjatlashtirilgan; live config/DB o‘zgarmagan.
- **Docs consistency:** PASS (`docs_consistency.json`, 37/37); secret scan 0 hit.
- **PDF render/validation:** PASS (`bp_render_checks.json`, `final_validation.json`).
- **Manifest fixed-point:** PASS (`manifest_hash_mismatches=[]`, `FIXED_POINT=True`).
- **22-bo‘lim traceability:** 22/22 (PASS 13, PASS_WITH_NOTES 8, BLOCKED 1 §20).
- **Doctor/status:** doctor 81 check (16 ok / 62 warn / 3 info / 0 fail); status `readonly=true`, `overall_status="unverified"` (honest).
- **Evidence cross-check:** 29 mission, dependency issues `[]`, refs missing `[]`; tarixiy `OJ-P12-M02` manifest mismatch o‘zgartirilmadi.
- **Final checklist:** 18 PASS / 2 FAIL (CHK-11/CHK-12); gate 4/6 PASS.

## 6. Ochiq bloker tafsiloti

### BLK-P13M02-01 (Critical, OPEN) — FA-12 owner-run real-mic

- Sintetik voice loop PASS (`OJ-P13-M01` A synthetic stop-over-reply).
- `OJ-P8-M02` tarixiy owner-run diagnostikasi (22 session / 36 wake trial / 104 turn; false-wake proxy 3 = 8.33%) o‘zgartirilmagan holda amal qiladi.
- **Yangi 10+ owner-run real-mic trials `NOT VERIFIED`** — egasi ishtiroki yoki yozma accepted-risk talab qilinadi. Owner procedure: `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md` (egasi real-mic trial’larni o‘zi boshlaydi/qayd etadi; mikrofon avtomatik ochilmadi; wake listener PIDs `[4900, 26976]` to‘xtatilmadi; sintetik natija real-mic evidence o‘rnini bosmaydi).

## 7. Qayta topshirish sharti

1. Egasi bilan yangi 10+ owner-run real-mic trials bajarilib, natijalar `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md` bo‘yicha qayd etiladi yoki egasi yozma accepted-risk beradi.
2. `OJ-P13-M02` qayta ishga tushirilib, qaror yangilanadi.

## 8. Halol cheklovlar

- Real-mic owner-run 10+ trials `NOT VERIFIED`; VLM live QA `NOT VERIFIED`; credential-based integratsiyalar `NOT VERIFIED`; Tauri packaged desktop smoke `NOT VERIFIED`; multi-device `PLANNED`.
- `OJ-P12-M02` tarixiy `final_validation.json` hash mismatch o‘zgartirilmadi.
- Release qilinmaydi; oldingi barqaror holat saqlanadi.
