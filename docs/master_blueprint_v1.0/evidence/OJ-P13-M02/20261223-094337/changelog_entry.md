# Changelog entry — `[1.0.0+OJ-P13-M02]` (2026-12-23) — Final product acceptance & release sign-off (BLOCKED)

Ushbu yozuv `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_CHANGELOG.md` fayliga qo‘shilgan `[1.0.0+OJ-P13-M02]` yozuvining evidence nusxasidir.

## Added

- `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-094337/` — `preflight.json` (routing invariants 10/10 true, config SHA-256 `ebb76273...847748`, 932 test fayli), `doctor.json` (81 check: 16 ok / 62 warn / 3 info / 0 fail), `status.json` (`readonly=true`, `overall_status="unverified"`), `full_pytest.log` / `full_pytest_junit.xml` / `full_pytest_run.json` (7 failed, 15,567 passed, 219 skipped, 0 error; 285.65 s; rc 1), `skip_classification.json` (219), `pytest_failed_rerun.txt` / `pytest_failed_rerun.json` (4 passed, 3 deterministik failed), `traceability_22_sections.json` / `.md` (22/22; 12 PASS, 8 PASS_WITH_NOTES, 1 PARTIAL §15, 1 BLOCKED §20), `evidence_crosscheck.json`, `post-state.json`, `final_checklist.json` / `.md`, `blockers.json`, `final_acceptance_report.md`, `release_notes.md`, `mission_status_snapshot.json`, `changelog_entry.md`, `docs_consistency.json`, `commands.log`, `run-summary.json`, `acceptance.md`, `MISSION_REPORT.md`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`; helper skriptlar `p13m02_*.py`.

## Changed

- App source code, testlar, config va runtime policy o‘zgartirilmadi (acceptance/sign-off mission; yangi implementation out-of-scope).
- `OPENJARVIS_MISSION_TRACKER.md` — `OJ-P13-M02` NEXT → **BLOCKED**; status DONE=28, BLOCKED=1, NEXT=0, READY=0, PLANNED=0; P13 50.00% (M01 DONE=100, M02 BLOCKED=0); weighted progress **97.50%** o‘zgarmadi; keyingi mission —; §5.2 BLOCKED natija/blocker/qayta topshirish sharti; §5.3 release gate `BLOCKED / RELEASE ACCEPTED EMAS`.
- `OPENJARVIS_CURRENT_STATE.md` — P13-M02 natijalari; test fayllari 927 → **932**; §8.12 qo‘shildi; B-10 yangilandi + B-14/B-15/B-16; yakuniy qaror `RELEASE ACCEPTED EMAS`.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` — header keyingi mission —, weighted distribution DONE=28 BLOCKED=1; §13 P13-M02 BLOCKED natijasi, blocker’lar va qayta topshirish sharti.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` — header, §1.2–1.4, §3.2 NFR-05/06, §4.2 (Desktop UIA, Verification/receipts, Doctor, Testing, Observability), §4.4–4.5, §12.2–12.3, §13.1/§13.30, §14.3–14.5, §17.2–17.3, §18 (TD-09, TD-12, TD-19, TD-21, TD-22), §20.2–20.5, §22.8; PDF qayta render va validation.

## Verification

- Fresh full suite (`pytest tests -n auto -q --tb=short --junitxml=...`): **7 failed, 15,567 passed, 219 skipped, 0 error** (285.65 s / 4:45 pytest; driver 288.38 s / 4:48; rc 1; 15,793 total); default marker `not live and not cloud and not hub`.
- Standalone rerun (xdist’siz): **4 passed** (xdist/shared-state flaky), **3 deterministik failed**: `test_live_http_reports_a_tool_failure_instead_of_hiding_it`, `test_live_http_blocked_step_is_reported_with_a_blocked_receipt`, `test_generated_matrix_document_is_in_sync`.
- Preflight: routing invariantlari **10/10 true**; dependency `OJ-P13-M01` DONE; HEAD `debe66644223943788c843e1c5341b3e421c9f10`; porcelain 716 (341 modified, 375 untracked, 0 staged); ports API 8000 false / GUI 5173 false / Ollama 11434 true; `/api/ps` `models=[]`; wake PIDs `[4900, 26976]`.
- Doctor/status: `doctor.json` rc 0 (81 check: 16 ok / 62 warn / 3 info / **0 fail**); `status.json` rc 0, `readonly=true`, `overall_status="unverified"`, komponentlar `unknown`.
- 22-section traceability: 22/22 numbered H1; status counts PASS 12, PASS_WITH_NOTES 8, PARTIAL 1 (§15), BLOCKED 1 (§20); open blocker sections `["15","20"]`.
- Evidence cross-check: 29 mission, dependency issues `[]`, tracker refs 15 / blueprint refs 14, missing `[]`; tarixiy `OJ-P12-M02/20261222-214009` `final_validation.json` hash mismatch unchanged; `evidence_without_manifest` faqat tarixiy `OJ-P10-M02`, `OJ-P12-M01`, `OJ-P9-M02`.
- Post-state: config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) o‘zgarmagan; `live_dbs_unchanged=true`, `live_db_snapshot_matches_p13m01=true`; API/GUI portlari yopiq, Ollama ochiq, `/api/ps` `[]`; wake PIDs `[4900, 26976]`; porcelain 716.
- Final checklist: **BLOCKED / RELEASE ACCEPTED EMAS** — FA-12 (Majburiy `Ha`) `PARTIAL`; FA-04 `PARTIAL`; FA-18 `PARTIAL/BLOCKED`; FA-20 `BLOCKED`; 4B CPU-only / 2B default-off / 9B explicit-only tasdiqlangan; rollback tayyor; docs consistency va PDF validatsiya PASS; manifest fixed-point `True`.

## Risks / Rollback

- **BLK-P13M02-01 (Critical):** FA-12 `PARTIAL` — yangi 10+ owner-run real-mic urinishlari `NOT VERIFIED`; `OJ-P8-M02` tarixiy owner-run diagnostikasi (22 session / 36 wake / 104 turn) o‘zgartirilmagan holda amal qiladi. Egasi ishtiroki yoki yozma accepted-risk kerak.
- **BLK-P13M02-02 (Critical):** fresh full suite 0 failed emas — 3 deterministik failure (2 live HTTP receipt contract drift + 1 matrix doc sync) va 4 xdist flaky. P13-M02 scope’ida kod/test tuzatilmadi; alohida remediation mission kerak.
- **BLK-P13M02-03 (High):** `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` `vision_screen` 5 vs 7 props (P5-M02 `region`/`ocr_first` qo‘shgan, hujjat qayta generatsiya qilinmagan).
- Release qilinmaydi; oldingi barqaror holat saqlanadi. Rollback: app code/config o‘zgarmagan; evidence va docs untracked `docs/` ichida, kerak bo‘lsa o‘chiriladi; live config/DB’ga yozilmadi.
