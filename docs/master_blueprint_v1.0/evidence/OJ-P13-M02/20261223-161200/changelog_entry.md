# Changelog entry — `[1.0.0+OJ-P13-M02]` (2026-12-23) — Final product acceptance & release sign-off (RELEASE ACCEPTED)

Ushbu yozuv `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_CHANGELOG.md` faylidagi `[1.0.0+OJ-P13-M02]` yozuvining evidence nusxasidir.

## Added

- `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` — `preflight.json` (routing invariants 10/10 true, config SHA-256 `ebb76273...847748`, 932 test fayli, porcelain 718 = 343 modified / 375 untracked / 0 staged), `doctor.json` (81 check: 16 ok / 62 warn / 3 info / 0 fail), `status.json` (`readonly=true`, `overall_status="unverified"`), `full_pytest.log` / `full_pytest_junit.xml` / `full_pytest_run.json` (**0 failed, 15,650 passed, 219 skipped, 0 error**; 15,869 total; 864.58 s pytest / 868.44 s driver; **rc 0**), `speech_pytest.log` / `speech_pytest_run.json` (**1315 passed, 1 skipped, 0 failed**; 43.41 s; rc 0), `real_mic_acceptance.json` (owner written attestation + accepted-risk; post-fix barge session `e8767a1b` 3 wake / 3/3 stop/whole / 0 failures), `skip_classification.json` (219), `pytest_failed_rerun.txt` / `pytest_failed_rerun.json` (**7 passed, 0 failed**), `traceability_22_sections.json` / `.md` (22/22; 13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED), `evidence_crosscheck.json` (DONE 29), `post-state.json`, `final_checklist.json` / `.md` (**20 PASS / 0 FAIL**; gate 6/6), `blockers.json` (0 open; `BLK-P13M02-01`/`-02`/`-03` resolved), `final_acceptance_report.md`, `release_notes.md`, `mission_status_snapshot.json`, `changelog_entry.md`, `docs_consistency.json`, `commands.log`, `run-summary.json`, `acceptance.md`, `MISSION_REPORT.md`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`; helper skriptlar `p13m02_*.py`. Tarixiy `20261223-094337` va `20261223-101940` o‘zgartirilmadi.

## Changed

- **Barge-in fix (real-mic, `src/openjarvis/speech/`):**
  - `_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` — barge STT hotwords (`Stop, toxta`), echo ichidagi stop span, `min_speech_seconds` 0.18 → 0.09 s, `to'xta`/`toxta`/`to'xtang`/`to'xtating`/`Stop, Jarvis`/`stopped` matcherlari.
  - `tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py` — barge fix testlari; speech suite **1315 passed / 1 skipped**.
- **Blocker recovery (minimal source/test o‘zgarishlari):**
  - `src/openjarvis/core/registry.py` — `reload_preserving_identity`.
  - `src/openjarvis/agents/tool_resolver.py` — identity-preserving reload.
  - `src/openjarvis/tools/approval_store.py` — sqlite init serializatsiyasi (`_INIT_LOCK`, timeout 30 s, `check_same_thread=False`).
  - `tests/cli/_registry_reload.py`, `tests/tools/test_tool_contract_matrix.py`, `tests/integration/test_live_http_execution.py` (test-only), `tests/server/test_agent_manager_routes.py`, `tests/tools/test_tool_registration.py`.
  - `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` — qayta generatsiya (`vision_screen` 5→7 props).
- **Kokoro TTS `pythonw` stdio fix:** `src/openjarvis/speech/kokoro_tts.py` (`_DiscardStream` + `_guard_missing_stdio()`), regression test `test_kokoro_import_survives_missing_stdio_under_pythonw`.
- `OPENJARVIS_MISSION_TRACKER.md` — baseline 718/343 + source/test change note; `OJ-P13-M02` **DONE**; status DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0; P13 100.00%; weighted progress **100.00%**; keyingi mission —; §5.2/§5.3 RELEASE ACCEPTED.
- `OPENJARVIS_CURRENT_STATE.md` — baseline 718/343; oxirgi mission natijasi DONE/RELEASE ACCEPTED; §6/§7 green full suite + speech suite + 7/7 rerun; §8.12 barge fix + owner accepted-risk; §10; §11; §12 item 16 va yakuniy qaror `RELEASE ACCEPTED`.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` — header baseline 718/343, keyingi mission —, weighted distribution DONE=29 BLOCKED=0; §13 P13-M02 DONE/RELEASE ACCEPTED natijasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` — header, §1.2–1.4, §3.2 FR-13/NFR-06, §4.2, §4.4–4.5, §12.3, §13.30 DONE, §14.3–14.5, §17.2–17.3 100.00%, §18, FA-04/FA-12/FA-18/FA-20, §20.2–20.5, §22.8; PDF qayta render va validation.
- `OPENJARVIS_DAILY_REPORT_2026-12-23.md` — yakuniy holat 29 DONE / 100.00% / RELEASE ACCEPTED.
- App runtime config, live `C:\Users\i7\.openjarvis` DB/config va model routing/voice/startup policy o‘zgartirilmadi.

## Verification

- Fresh full suite (`pytest tests -n auto -q --tb=short --junitxml=...`): **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total; 864.58 s pytest; driver 868.44 s / 00:14:28; **rc 0**); default marker `not live and not cloud and not hub`.
- Speech suite (`pytest tests/speech -q --tb=short`): **1315 passed, 1 skipped, 0 failed** (43.41 s pytest / 46.66 s driver; rc 0).
- Real-mic: post-fix diagnostics session `e8767a1b` — 3 wake, 3/3 barge `stop`/`whole`, `stop_classification="stop"`, `playback_status="interrupted"`, `failures=0`, `keep_awake=false`, `degraded=false`; owner written attestation — earlier 10+ wake / silent-capture / mic-busy-DEGRADED trials + barge 5/5 (accepted-risk; post-fix 10+ wake/silent/mic-busy not separately re-measured).
- Former failing 7 nodeid standalone rerun (xdist’siz): **7 passed, 0 failed**.
- Preflight: routing invariantlari **10/10 true**; dependency `OJ-P13-M01` DONE; HEAD `debe66644223943788c843e1c5341b3e421c9f10`; porcelain 718 (343 modified, 375 untracked, 0 staged); ports API 8000 false / GUI 5173 false / Ollama 11434 true; `/api/ps` `qwen3.5:4b` yuklangan (`size_vram=0`); preflight wake PIDs `[]`, post-state wake PIDs `[9160, 19044]`.
- Doctor/status: `doctor.json` rc 0 (81 check: 16 ok / 62 warn / 3 info / **0 fail**); `status.json` rc 0, `readonly=true`, `overall_status="unverified"`, komponentlar `unknown`.
- 22-section traceability: 22/22 numbered H1; status counts PASS 13, PASS_WITH_NOTES 9, BLOCKED 0; open blocker sections `[]`.
- Evidence cross-check: 29 mission, DONE 29, dependency issues `[]`, tracker refs 15 / blueprint refs 14, missing `[]`; tarixiy `OJ-P12-M02/20261222-214009` `final_validation.json` hash mismatch unchanged.
- Post-state: config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) o‘zgarmagan; `live_dbs_unchanged=true`, `live_db_snapshot_matches_p13m01=true`; wake PIDs `[9160, 19044]`; porcelain 718.
- Final checklist: **20 PASS / 0 FAIL** (gate 6/6: `release_accepted=true`), qaror **RELEASE ACCEPTED**; FA-04/FA-06/FA-18 `PASS`, FA-12 `PASS` owner accepted-risk note bilan, FA-20 `PASS`; 4B CPU-only / 2B default-off / 9B explicit-only tasdiqlangan; rollback tayyor; docs consistency va PDF validatsiya PASS; manifest fixed-point `True`.

## Risks / Rollback

- **FA-12 owner accepted-risk (yopilgan):** post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o‘lchanmadi; egasi ular avval bajarilganligini va barge 5/5 ishlaganini yozma tasdiqladi. Post-fix real-mic barge 3/3 diagnostika bilan tasdiqlangan. `BLK-P13M02-01` egasi yozma release ruxsati bilan resolved.
- **BLK-P13M02-02 (Critical, RESOLVED):** avvalgi 7 full-suite failure root-cause qilib tuzatildi; fresh full suite 0 failed (15,650 passed / 219 skipped / rc 0) va 7/7 former failing nodeid standalone passed.
- **BLK-P13M02-03 (High, RESOLVED):** `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi; `test_generated_matrix_document_is_in_sync` passed.
- Release accepted; evidence in-place `20261223-161200/` ichida yangilandi. Rollback: blocker recovery, Kokoro pythonw fix va barge fix source/test o‘zgarishlari alohida revert qilinadi; live config/DB’ga yozilmadi; evidence va docs untracked `docs/` ichida.
