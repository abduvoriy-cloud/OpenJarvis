# Changelog entry — `[1.0.0+OJ-P13-M02]` (2026-12-23) — Final product acceptance & release sign-off (BLOCKED)

Ushbu yozuv `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_CHANGELOG.md` faylidagi `[1.0.0+OJ-P13-M02]` yozuvining evidence nusxasidir.

## Added

- `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-103322/` — `preflight.json` (routing invariants 10/10 true, config SHA-256 `ebb76273...847748`, 932 test fayli, porcelain 718 = 343 modified / 375 untracked / 0 staged), `doctor.json` (81 check: 16 ok / 62 warn / 3 info / 0 fail), `status.json` (`readonly=true`, `overall_status="unverified"`), `full_pytest.log` / `full_pytest_junit.xml` / `full_pytest_run.json` (**0 failed, 15,574 passed, 219 skipped, 0 error**; 15,793 total; 313.00 s pytest / 315.38 s driver; **rc 0**), `skip_classification.json` (219), `pytest_failed_rerun.txt` / `pytest_failed_rerun.json` (**7 passed, 0 failed**), `traceability_22_sections.json` / `.md` (22/22; 13 PASS, 8 PASS_WITH_NOTES, 1 BLOCKED §20), `evidence_crosscheck.json`, `post-state.json`, `final_checklist.json` / `.md` (18 PASS / 2 FAIL; gate 4/6), `blockers.json` (1 open: `BLK-P13M02-01`; `BLK-P13M02-02`/`-03` resolved), `final_acceptance_report.md`, `release_notes.md`, `mission_status_snapshot.json`, `changelog_entry.md`, `docs_consistency.json`, `commands.log`, `run-summary.json`, `acceptance.md`, `MISSION_REPORT.md`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`; helper skriptlar `p13m02_*.py`. Tarixiy `20261223-094337` va `20261223-101940` o‘zgartirilmadi.

## Changed

- **Blocker recovery (minimal source/test o‘zgarishlari):**
  - `src/openjarvis/core/registry.py` — `reload_preserving_identity` (eski class obyektlarini modul namespace va registry entry’larida tiklaydi; module-level singleton instance’larni `__class__` orqali qayta bog‘laydi).
  - `src/openjarvis/agents/tool_resolver.py` — `ensure_registries_populated()` raw `importlib.reload` o‘rniga `reload_preserving_identity`.
  - `src/openjarvis/tools/approval_store.py` — sqlite init serializatsiyasi (`_INIT_LOCK`, timeout 30 s, `check_same_thread=False`).
  - `tests/cli/_registry_reload.py` — source helper’ga delegatsiya.
  - `tests/tools/test_tool_contract_matrix.py` — `live_matrix` fixture registry’larni `build_matrix()` oldidan tozalaydi.
  - `tests/integration/test_live_http_execution.py` — 2 early-failure receipt testi P2-M02 contract’iga moslashtirildi (test-only).
  - `tests/server/test_agent_manager_routes.py`, `tests/tools/test_tool_registration.py` — reload helper’dan foydalanadi.
  - `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` — qayta generatsiya qilindi (`vision_screen` 5→7 props, 1 qator diff).
- `OPENJARVIS_MISSION_TRACKER.md` — baseline 718/343 + source/test change note; `OJ-P13-M02` **BLOCKED**; status DONE=28, BLOCKED=1, NEXT=0, READY=0, PLANNED=0; P13 50.00%; weighted progress **97.50%** o‘zgarmadi; keyingi mission —; §5.2/§5.3 blocker recovery natijasi.
- `OPENJARVIS_CURRENT_STATE.md` — baseline 718/343; Oxirgi mission natijasi; §6/§7 green full suite va 7/7 rerun; §8.12 blocker recovery; §10; §11 B-10 yangilandi, B-14 ochiq, B-15/B-16 resolved; §12 item 16 va yakuniy qaror `RELEASE ACCEPTED EMAS`.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` — header baseline 718/343, keyingi mission —, weighted distribution DONE=28 BLOCKED=1; §13 P13-M02 BLOCKED natijasi, blocker recovery, resolved blocker’lar, qayta topshirish sharti.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` — header, §1.2–1.4, §3.2 NFR-06 VERIFIED, §4.2 (Verification/receipts, Testing), §4.4–4.5, §12.3, §13.30, §14.4, §17.2–17.3, §18 (TD-21/TD-22 CLOSED, TD-09), FA-04/FA-06/FA-18/FA-20, §20.2–20.4, §22.8; PDF qayta render va validation.
- App runtime config, live `C:\Users\i7\.openjarvis` DB/config va model routing/voice/startup policy o‘zgartirilmadi.

## Verification

- Fresh full suite (`pytest tests -n auto -q --tb=short --junitxml=...`): **0 failed, 15,574 passed, 219 skipped, 0 error** (15,793 total; 313.00 s / 5:12 pytest; driver 315.38 s / 5:15; **rc 0**); default marker `not live and not cloud and not hub`.
- Former failing 7 nodeid standalone rerun (xdist’siz): **7 passed, 0 failed**.
- Preflight: routing invariantlari **10/10 true**; dependency `OJ-P13-M01` DONE; HEAD `debe66644223943788c843e1c5341b3e421c9f10`; porcelain 718 (343 modified, 375 untracked, 0 staged); ports API 8000 false / GUI 5173 false / Ollama 11434 true; `/api/ps` `models=[]`; wake PIDs `[4900, 26976]`.
- Doctor/status: `doctor.json` rc 0 (81 check: 16 ok / 62 warn / 3 info / **0 fail**); `status.json` rc 0, `readonly=true`, `overall_status="unverified"`, komponentlar `unknown`.
- 22-section traceability: 22/22 numbered H1; status counts PASS 13, PASS_WITH_NOTES 8, BLOCKED 1 (§20); open blocker sections `["20"]`.
- Evidence cross-check: 29 mission, dependency issues `[]`, tracker refs 15 / blueprint refs 14, missing `[]`; tarixiy `OJ-P12-M02/20261222-214009` `final_validation.json` hash mismatch unchanged.
- Post-state: config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) o‘zgarmagan; `live_dbs_unchanged=true`, `live_db_snapshot_matches_p13m01=true`; API/GUI portlari yopiq, Ollama ochiq, `/api/ps` `[]`; wake PIDs `[4900, 26976]`; porcelain 718.
- Final checklist: **18 PASS / 2 FAIL** (CHK-11/CHK-12 FA-12 sababli FAIL; gate 4/6: `full_suite_zero_failed=true`, `release_accepted=false`), qaror **BLOCKED / RELEASE ACCEPTED EMAS**; FA-04/FA-06/FA-18 `PASS`, FA-12 `PARTIAL`, FA-20 `BLOCKED`; 4B CPU-only / 2B default-off / 9B explicit-only tasdiqlangan; rollback tayyor; docs consistency va PDF validatsiya PASS; manifest fixed-point `True`.

## Risks / Rollback

- **BLK-P13M02-01 (Critical, OPEN):** FA-12 `PARTIAL` — yangi 10+ owner-run real-mic urinishlari `NOT VERIFIED`; `OJ-P8-M02` tarixiy owner-run diagnostikasi (22 session / 36 wake / 104 turn) o‘zgartirilmagan holda amal qiladi. Owner procedure: `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md` (egasi o‘zi boshlaydi/qayd etadi; mikrofon avtomatik ochilmadi; wake listener PIDs `[4900, 26976]` to‘xtatilmadi; sintetik natija real-mic evidence o‘rnini bosmaydi). Egasi ishtiroki yoki yozma accepted-risk kerak.
- **BLK-P13M02-02 (Critical, RESOLVED):** avvalgi 7 full-suite failure root-cause qilib tuzatildi; fresh full suite 0 failed (15,574 passed / 219 skipped / rc 0) va 7/7 former failing nodeid standalone passed.
- **BLK-P13M02-03 (High, RESOLVED):** `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props); `test_generated_matrix_document_is_in_sync` passed.
- Release qilinmaydi; oldingi barqaror holat saqlanadi. Rollback: blocker recovery minimal source/test o‘zgarishlari alohida revert; live config/DB’ga yozilmadi; evidence va docs untracked `docs/` ichida.
