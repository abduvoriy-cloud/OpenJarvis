# OPENJARVIS — MASTER CHANGELOG

Ushbu fayl OpenJarvis loyihasidagi muhim o‘zgarishlar, hujjat versiyalari va acceptance evidence’larini xronologik qayd etadi. Format Keep a Changelog tamoyiliga yaqin; sana `YYYY-MM-DD`.

## [1.0.0+OJ-P13-M02] - 2026-12-23 - Final product acceptance & release sign-off (DONE — RELEASE ACCEPTED)

### Added

- `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` (yakuniy release evidence, in-place yangilangan) - `preflight.json` (routing invariantlari 10/10 true, config SHA-256 `ebb76273...847748`, test inventory 932 `test_*.py`, porcelain 718 = 343 modified / 375 untracked / 0 staged), `doctor.json` (81 check: 16 ok / 62 warn / 3 info / 0 fail), `status.json` (`readonly=true`, `overall_status="unverified"`), `full_pytest.log` / `full_pytest_junit.xml` / `full_pytest_run.json` (**0 failed, 15,650 passed, 219 skipped, 0 error**; 15,869 total; 864.58 s pytest / 868.44 s driver, `00:14:28`; **rc 0**; started `2026-12-23T17:32:05.596655+00:00`, finished `2026-12-23T17:46:34.027076+00:00`), `speech_pytest.log` / `speech_pytest_run.json` (**1315 passed, 1 skipped, 0 failed**; 43.41 s pytest / 46.66 s driver; **rc 0**), `real_mic_acceptance.json` (owner written attestation + accepted-risk closeout + post-fix real-mic diagnostics session `e8767a1b`: 3 wake, 3/3 barge `stop`/`whole`, `stop_classification="stop"`, `playback_status="interrupted"`, `failures=0`, `keep_awake=false`, `degraded=false`, `state="listening"`, config SHA unchanged; aggregate: 6 sessions, 22 wake events, 65 turns, 11 false-wake-proxy turns, 0 degraded rows), `skip_classification.json` (219: platform/OS/symlink 140, optional dependency 48, credential/local config 22, expected env 5, collector skipped 4), `pytest_failed_rerun.txt` / `pytest_failed_rerun.json` (former failing 7 nodeid standalone rerun: **7 passed, 0 failed**), `traceability_22_sections.json` / `.md` (22/22; 13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED; open sections `[]`), `evidence_crosscheck.json` (29 mission, DONE=29; dependency issues `[]`), `post-state.json` (config SHA-256 o'zgarmagan, DB'lar o'zgarmagan, wake PIDs `[9160, 19044]`, `/api/ps` `qwen3.5:4b` `size_vram=0`), `final_checklist.json` / `.md` (**20/20 PASS**; gate **6/6 PASS**; qaror **RELEASE ACCEPTED**), `blockers.json` (**0 open blocker**; `BLK-P13M02-01`/`-02`/`-03` resolved), `final_acceptance_report.md`, `release_notes.md`, `mission_status_snapshot.json`, `changelog_entry.md`, `docs_consistency.json`, `commands.log`, `run-summary.json`, `acceptance.md`, `MISSION_REPORT.md`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`; helper skriptlar `p13m02_*.py`. Follow-up Kokoro pythonw TTS stdio fix (`src/openjarvis/speech/kokoro_tts.py` + regression test) va barge-in fix fresh suite'da yashil; preflight wake PIDs `[]` (owner restart gap), post-state `[9160, 19044]`.
- Barge-in real-mic fix: `src/openjarvis/speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar `tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py` — echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop extraction va "to'xta" matcher muammosi tuzatildi; wake ikkala "Jarvis" va "Hey Jarvis" iboralarini qo'llab-quvvatlaydi; "stop" mid-reply playback'ni to'xtatadi; "France" -> "friends" regressiyasi yo'q.
- Tarixiy intermediate evidence papkalar o'zgartirilmadi: `20261223-094337` (initial BLOCKED, 7 failed) va `20261223-101940` (5 failed intermediate).

### Changed

- **Final decision: `OJ-P13-M02` DONE — RELEASE ACCEPTED** (egasi yozma release ruxsati bilan): final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker; FA-12 (Majburiy `Ha`) PASS owner accepted-risk note bilan (post-fix barge 3/3 diagnostika + egasi 5/5 yozma tasdig'i; post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o'lchanmadi — egasi ular avval bajarilganini yozma qayd etdi); FA-20 PASS; 22-bo'lim traceability 22/22 (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED); weighted progress **100.00%**, status taqsimoti DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0. `BLK-P13M02-01` (Critical, FA-12) owner written accepted-risk + barge fix bilan resolved; `BLK-P13M02-02` (Critical, full suite) va `BLK-P13M02-03` (High, matrix doc sync) resolved.
- **Blocker recovery (minimal source/test o'zgarishlari, release evidence'da saqlangan):**
  - `src/openjarvis/core/registry.py` - yangi `reload_preserving_identity` (eski class obyektlarini modul namespace va registry entry'larida tiklaydi, module-level singleton instance'larni `__class__` orqali qayta bog'laydi); `__all__` ga eksport qilindi.
  - `src/openjarvis/agents/tool_resolver.py` - `ensure_registries_populated()` raw `importlib.reload` o'rniga `reload_preserving_identity` ishlatadi (class identity `DesktopBackendError` va `browser._session` singleton buzilmaydi).
  - `src/openjarvis/tools/approval_store.py` - sqlite init serializatsiyasi (`_INIT_LOCK`, timeout 30 s, `check_same_thread=False`) — xdist'da `database is locked` flake tuzatildi.
  - `tests/cli/_registry_reload.py` - source helper'ga delegatsiya qiladi.
  - `tests/tools/test_tool_contract_matrix.py` - module-scoped `live_matrix` fixture registry'larni `build_matrix()` oldidan tozalaydi.
  - `tests/integration/test_live_http_execution.py` - 2 early-failure receipt testi P2-M02 contract'iga moslashtirildi (test-only; `orchestration/summary.py` + `tools/_stubs.py` o'zgartirilmadi).
  - `tests/server/test_agent_manager_routes.py`, `tests/tools/test_tool_registration.py` - reload helper'dan foydalanadi.
  - `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` - `scripts/tool_contract_matrix.py --markdown` bilan qayta generatsiya qilindi (`vision_screen` 5→7 props, 1 qator diff).
- **Follow-up Kokoro TTS `pythonw` stdio fix:** `src/openjarvis/speech/kokoro_tts.py` - `_DiscardStream` + `_guard_missing_stdio()` `_import_kokoro` atrofida (hidden Startup listener `pythonw.exe` da `sys.stdout`/`sys.stderr=None` sababli Kokoro importida loguru `TypeError: Cannot log to objects of type 'NoneType'` berardi); regression test `tests/speech/test_tts_backends.py::test_kokoro_import_survives_missing_stdio_under_pythonw`; `pythonw.exe` probe `health=True`, `warm=True`, synth 117,644 bytes / 2.450 s @ 24000 Hz.
- `OPENJARVIS_MISSION_TRACKER.md` - baseline 718 (343 modified, 375 untracked, 0 staged) + source/test change note; `OJ-P13-M02` **DONE — RELEASE ACCEPTED**; status DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0; P13 100.00% (weighted 5.00); weighted progress **100.00%**; keyingi mission —; board row 29 DONE; §5.2 (DONE) va §5.3 release accepted.
- `OPENJARVIS_CURRENT_STATE.md` - baseline 718/343; Oxirgi mission natijasi DONE/RELEASE ACCEPTED; §8.12 DONE (barge fix, blocker recovery, owner accepted-risk, fresh suite/speech suite, 0 blocker); §6/§7 doctor/status + green full suite + 7/7 rerun; §10; §11 B-10 yangilandi, B-14/B-15/B-16 **resolved**; §12 item 16 va yakuniy qaror `RELEASE ACCEPTED`.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - header baseline 718/343, next mission `—`, distribution DONE=29 BLOCKED=0; §13 P13-M02 DONE / RELEASE ACCEPTED (barge fix, owner accepted-risk, fresh suite, 0 open blocker).
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - header, §1.2-1.4, §3.2 FR-13/NFR-06, §4.2, §4.4-4.5, §8.1.4, §12.1-12.3, §13.1 row 29 DONE, §13.30 DONE — RELEASE ACCEPTED (evidence `real_mic_acceptance.json`, `speech_pytest_run.json`), §14.3-14.5, §17.2-17.3 100.00%, §18 TD-12 accepted-risk resolved / TD-19 100.00%, §20.2 FA-04/FA-12/FA-18/FA-20, §20.3-20.5, §22.8; PDF qayta render va validation.
- `OPENJARVIS_DAILY_REPORT_2026-12-23.md` - yakuniy holat: 29 DONE, weighted 100.00%, RELEASE ACCEPTED, barge fix + owner accepted-risk, fresh suite/speech suite natijalari.
- App runtime config, live `C:\Users\i7\.openjarvis` DB/config va model routing/voice/startup policy o'zgartirilmadi.

### Verification

- Fresh full suite (`pytest tests -n auto -q --tb=short --junitxml=...`, barge fix'dan keyin): **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total), 864.58 s pytest / 868.44 s driver (`00:14:28`), **rc 0**; default marker `not live and not cloud and not hub`; JUnit attrs `tests=15869, failures=0, errors=0, skipped=219, time=863.594`.
- Speech suite (`pytest tests/speech -q --tb=short`, barge fix + Kokoro pythonw fix bilan): **1315 passed, 1 skipped, 0 failed** (43.41 s pytest / 46.66 s driver, **rc 0**); `speech_pytest_run.json`.
- Former failing 7 nodeid standalone rerun (xdist'siz, JUnit): **7 passed, 0 failed**. Avvalgi root cause'lar: xdist registry reload class identity + browser session singleton; module-scoped matrix fixture ordering; `approval_store` sqlite init `database is locked`; live HTTP execution early-failure receipt expectations (test-only, P2-M02 xulqi); capability matrix doc sync (`vision_screen` 5→7 props).
- Real-mic acceptance (owner written attestation + accepted-risk): `real_mic_acceptance.json` - post-fix diagnostics session `e8767a1b`: 3 wake, 3/3 barge `stop`/`whole`, `stop_classification="stop"`, `playback_status="interrupted"`, `failures=0`, `keep_awake=false`, `degraded=false`, `state="listening"`; egasi yozma tasdig'i: avvalgi 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari bajarilgan, barge 5/5 muvaffaqiyatli, release ruxsat etilgan; **halol cheklov:** post-fix 10+ wake/silent/mic-busy alohida qayta o'lchanmadi (`accepted_risk_closeout`).
- Preflight: routing invariantlari **10/10 true** (`qwen3.5:4b` CPU-only, `qwen3.5:2b` default-off, `qwen3.5:9b` explicit-only); dependency `OJ-P13-M01` DONE; HEAD `debe66644223943788c843e1c5341b3e421c9f10`; porcelain 718 (343 modified, 375 untracked, 0 staged); ports API 8000 false / GUI 5173 false / Ollama 11434 true; `/api/ps` `qwen3.5:4b` (`size_vram=0`); preflight wake PIDs `[]` (owner restart gap), post-state wake PIDs `[9160, 19044]`.
- Doctor/status: `doctor.json` rc 0 (81 check: 16 ok / 62 warn / 3 info / **0 fail**); `status.json` rc 0, `readonly=true`, `overall_status="unverified"`, komponentlar `unknown` (status dir yo'q — honest).
- 22-section traceability: 22/22 numbered H1; status counts PASS 13, PASS_WITH_NOTES 9, BLOCKED 0; open blocker sections `[]`.
- Evidence cross-check: 29 mission, status counts `{"DONE": 29}`, dependency issues `[]`, tracker refs / blueprint refs missing `[]`; tarixiy `OJ-P12-M02/20261222-214009` `final_validation.json` hash mismatch o'zgartirilmadi (halol qayd etildi); historical intermediate `OJ-P13-M02/20261223-101940` evidence/acceptance/manifest quirk saqlangan.
- Post-state: config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) o'zgarmagan; `live_dbs_unchanged=true`, `live_db_snapshot_matches_p13m01=true`; API/GUI portlari yopiq, Ollama ochiq, `/api/ps` `qwen3.5:4b` (`size_vram=0`); wake PIDs `[9160, 19044]`; porcelain 718.
- Final checklist: **20/20 PASS** (gate 6/6 PASS: `critical_acceptance_criteria_all_pass=true`, `zero_critical_blockers=true`, `full_suite_zero_failed=true`, `routing_invariants_verified=true`, `rollback_ready=true`, `docs_consistent=true`, `release_accepted=true`), qaror **RELEASE ACCEPTED**; FA-04 PASS (green suite + flaky root-caused), FA-06 PASS (matrix synced), FA-12 **PASS (owner accepted-risk note)**, FA-18 PASS (docs consistency, secret 0 hit), FA-20 **PASS**; 4B CPU-only / 2B default-off / 9B explicit-only tasdiqlangan; rollback tayyor; docs consistency PASS; PDF validation PASS; manifest fixed-point `True`.

### Risks / Rollback

- **Owner accepted-risk (FA-12 / `BLK-P13M02-01`, Critical, RESOLVED):** post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o'lchanmadi; egasi ular avval bajarilganligini va barge 5/5 ishlaganini yozma tasdiqladi hamda release ruxsatini berdi (`real_mic_acceptance.json`). Barge-in root cause tuzatildi va post-fix real-mic diagnostikada 3/3 `stop`/`whole` tasdiqlandi. `OJ-P8-M02` tarixiy owner-run diagnostikasi (22 session / 36 wake / 104 turn; false-wake proxy 3 = 8.33%) o'zgartirilmagan holda amal qiladi.
- **BLK-P13M02-02 (Critical, RESOLVED):** avvalgi 7 full-suite failure root-cause qilib tuzatildi; fresh full suite 0 failed (15,650 passed / 219 skipped / rc 0) va 7/7 former failing nodeid standalone passed.
- **BLK-P13M02-03 (High, RESOLVED):** `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props); `test_generated_matrix_document_is_in_sync` passed.
- Release accepted (egasi yozma ruxsati). Rollback: blocker recovery minimal source/test o'zgarishlari (registry reload identity, tool resolver, approval store init lock, testlar, matrix doc), Kokoro pythonw stdio fix va barge-in fix (speech `_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar) — kerak bo'lsa alohida revert; live config/DB'ga yozilmadi; evidence va docs untracked `docs/` ichida.

## [1.0.0+OJ-P13-M01] - 2026-12-23 - Final integration scenarios A–G

### Added

- `docs/architecture/OJ-P13-M01_FINAL_INTEGRATION_SCENARIOS_PROTOCOL.md` - A–G oldindan shartlari, kutilgan natijalar, isolated muhit, simulated vs real jadvali, E executor `failed/not_verified`, C screenshot `allowed_dirs` + tor loopback SSRF patch, G `overall/state` va wake honest `UNKNOWN`, real-mic NOT VERIFIED.
- `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/` - `preflight.json`, `p13m01_scenarios.py`, `p13m01_gui_probe.py`, `runner_result.json` (`overall=PASS`), `scenarios_matrix.json` (7/7, 65/65 check), `scenario_A..G.json`, `sse_stream.txt`, `voice_telemetry.jsonl`, `b_receipts/`, `c_screenshot.png`, `d_memory_stats.json`, `d_project_context.json`, `f_routes.json`, `f_gui_chat.png`, `f_cli_status.json`, `g_latency_samples.json`, `g_status.json`, API/GUI loglari, `post-state.json`, `pytest_targeted.txt`, `ruff.txt`, `py_compile.txt`, `commands.log`, `acceptance.md`, `MISSION_REPORT.md`, `run-summary.json`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`.

### Changed

- App source code, config va runtime policy o'zgartirilmadi (acceptance/integration mission).
- `OPENJARVIS_MISSION_TRACKER.md` - `OJ-P13-M01` NEXT -> DONE; `OJ-P13-M02` PLANNED -> NEXT; P13 0% -> 50% (weighted 0.00 -> 2.50); weighted progress 95.00% -> **97.50%**; status DONE=28, NEXT=1, READY=0, PLANNED=0.
- `OPENJARVIS_CURRENT_STATE.md`, `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - P13-M01 natijalari, keyingi mission `OJ-P13-M02`, weighted 97.50%.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - header, §1.2-1.4, §12.1-12.3, §13.1/§13.29/§13.30, §14.3-14.5, §17.2-17.3, §20.2-20.4, §22.8; PDF qayta render va validation.

### Verification

- Isolated integration runner (`p13m01_scenarios.py`; real Ollama `qwen3.5:4b`, real Chromium, real Vite, isolated `OPENJARVIS_HOME`/`OPENJARVIS_CONFIG` + temp workspace): **A–G 7/7 PASS, 65/65 check** — A 13/13, B 11/11, C 7/7, D 9/9, E 9/9, F 8/8, G 8/8; `critical_failed=[]`; `post_state_ok` barchasi true.
- A: `/v1/info` 4b/jarvis/ollama; warm SSE 5606.6 ms (budget 20 000 ms, within), answer `ok`, `tool_evidence=none`, heuristic/simple, plan_ms 53.961, total_ms 3435.593; in-process `JarvisAgent` `ok`; synthetic voice stop-over-reply `failures=0`, `stop_commands=1`, `stop_classification="stop"`, `playback_status="interrupted"`, `llm_status="completed"`.
- B (simulated `FixtureDesktopBackend`): plan `AWAITING_APPROVAL`, pre-approval refused, approval `plan_hash`/`binding`, run `VERIFIED` + receipt persist, type redacted, stale-ID 2 attempts/1 retry `bounded_reobserve`, file write approval -> `COMPLETED` verified read-back, `FileWriteTool` read-back.
- C (real Chromium + loopback fixture): navigate/extract/read/screenshot PNG, approval'siz click blocked (0->0), approved click 1, session closed; fixture fact/click hits 2/1.
- D: memory store/recall `ZEBRA-42`, provenance `untrusted`/`p13alpha`, isolated sqlite entries 1, project recall + izolyatsiya, API chat project `p13alpha` `ok` 7.649 s.
- E: unknown primitive/tool refused (`failed`/`not_verified`), risky write approval/reject/approve verified, binding tamper refused before/after, changed content -> new plan_hash, ComputerEngine wrong-hash approval refused (reloaded `AWAITING_APPROVAL`, approval `None`, actions `[]`).
- F: sessions create/list/get/delete parity (404 after delete), `/v1/tools` 91 tool (`calculator/think/file_read/browser/desktop`), CLI status JSON exit 0 readonly, Vite ready, 7 route 0 HTTP/console/page error, screenshot.
- G: `/v1/status?source=gui&refresh=true` `overall=UNKNOWN` honest (READY 5/STANDBY 1/UNKNOWN 1, wake `UNKNOWN`), `/api/ps` `qwen3.5:4b size_vram=0`, API stop port closed, restart 31.59 s, 5 SSE sample `[16399.1, 3482.3, 3654.2, 5176.2, 5949.0]` P50 5176.2/P95 16399.1 within 20 000 ms, unload after `[]`.
- Targeted pytest: **141 passed, 1 deselected, 9 warnings in 97.07 s**; `ruff check` runner + GUI probe **All checks passed!**; `py_compile` rc 0.
- Post-state: config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) preflight = post; live `memory.db`/`approvals.db` size+mtime o'zgarmadi; API 8000 / GUI 5173 yopiq; Ollama 11434 ochiq; live wake listener PIDs `[4900, 26976]`; isolated home o'chirildi.

### Risks / Rollback

- **Real-mic owner-run trials NOT VERIFIED:** A/G voice sintetik fakes bilan (`simulated=true`); mikrofon ochilmadi, live wake listener to'xtatilmadi; `OJ-P8-M02` tarixiy owner-run diagnostikasi (22 session / 36 wake / 104 turn) o'zgartirilmagan holda amal qiladi.
- B desktop backend simulated (`FixtureDesktopBackend`), C lokal loopback fixture (tashqi sayt emas, tor SSRF patch `finally`da tiklandi), D isolated memory, G `overall=UNKNOWN` honest (isolated home'da wake session record yo'q).
- No fail-before: acceptance/integration mission; dastlabki runner skript/field mosligi muammolari app-code'ni o'zgartirmasdan runner'da tuzatildi va yakuniy skript bilan qayta ishga tushirildi.
- Rollback: app code/config o'zgarmagan; evidence, protocol va docs untracked `docs/` ichida, kerak bo'lsa o'chiriladi; runner isolated home/workspace ishlatib, yakunida tozaladi.

## [1.0.0+OJ-P8-M02] - 2026-12-23 - Real-microphone acceptance, wake tuning & barge-in

### Added

- `src/openjarvis/speech/_wake_acceptance.py` - stdlib-only privacy-safe diagnostics aggregator: `DEFAULT_WAKE_THRESHOLD=0.5`, `CANDIDATE_THRESHOLDS`, `FALSE_WAKE_DEFINITION`, `load_wake_diagnostics`, `threshold_sensitivity`, `summarize_wake_diagnostics`; faqat numeric/enumerated maydonlar (transcript/reply/audio/session_id qaytarmaydi).
- `tests/speech/test_wake_live.py` - 21 test (simulated hardware): DEGRADED event/persist/probe/readiness/CLI, silent capture empty-capture, stop-over-reply (clean session end + telemetry + interrupted-without-stop), keep-awake false disabled, privacy-safe aggregate/load/empty, `_status_reason`.
- `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md` - owner-run 10+ trial protokoli: invariantlar, timestampli jadval, false-wake proxy formulasi, threshold/confirm siyosati, barge-in/mic-busy/silent qadamlari, privacy, rollback, tarixiy vs yangi farqi.
- `docs/master_blueprint_v1.0/evidence/OJ-P8-M02/20261223-083608/` - `preflight.json`, `historical_diagnostics_summary.json`, `acceptance_trials_table.json`, `acceptance_table.md` (22 session, timestamp/numeric only), `probe_wake_acceptance.py`, `probe_result.json` (`probe_ok=true`, 11/11), `probe.log` (`PROBE_OK`), `pytest_targeted.txt` (21 passed), `pytest_wake_regression.txt` (1425 passed / 1 skipped), `ruff.txt`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`.

### Changed

- `src/openjarvis/speech/_wake_runtime.py` - `ALLOWED_FIELDS` + `degraded`; initial `degraded=False`; `runtime_state_for_event("degraded") -> "DEGRADED"`; `_event_state_fields("degraded", ...)` -> `state="degraded"`, `degraded=True`, mic closed, `last_error` colon'dan keyingi detail'siz; `ready`/`listening_ready` flag'ni tozalaydi; `stopped`/`finish()` flag'ni saqlaydi; dead `existing_session` olib tashlandi (ruff F841).
- `src/openjarvis/speech/_assistant_loop.py` - ikkala `ListenerUnavailable` handler `failed` + `degraded` emit qiladi; `stats.failures` o'zgarmaydi; disarming saqlanadi.
- `src/openjarvis/observability/status_registry.py` - `probe_wake`: persisted `degraded` / `runtime_state=DEGRADED` / `state=degraded` pid liveness'dan oldin `DEGRADED`, reason sanitizatsiya (printable, ≤120), `details.degraded`/`degraded_reason`; FAILED/READY/STANDBY mantiq saqlangan.
- `src/openjarvis/cli/wake_cmd.py` - `wake status --json` `degraded`/`degraded_reason` (sanitized), matnda `Degraded:` qatori.
- `OPENJARVIS_MISSION_TRACKER.md` - `OJ-P8-M02` NEXT -> DONE; `OJ-P13-M01` PLANNED -> NEXT; P8 50% -> 100% (weighted 4.00 -> 8.00); weighted progress 91.00% -> **95.00%**; status DONE=27, NEXT=1, READY=0, PLANNED=1.
- `OPENJARVIS_CURRENT_STATE.md`, `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - P8-M02 natijalari, keyingi mission `OJ-P13-M01`, weighted 95.00%.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - header, §1.3/§1.4, §3.1, §4.2, §8.1.4, §12.1-12.3, §13.1/§13.20/§13.29, §14.3-14.5, §17.2-17.3, §18 TD-12, §20.2-20.4, §22.8; PDF qayta render va validation.

### Verification

- Targeted: `pytest tests/speech/test_wake_live.py -q` -> **21 passed** (8.76 s); regression `pytest tests/speech tests/observability tests/cli/test_wake_cmd.py -q` -> **1425 passed, 1 skipped** (86.66 s); ruff `--ignore E501` 6 touched files -> `All checks passed!`; py_compile 6 files rc 0.
- Probe (`probe_wake_acceptance.py`, simulated listener/capture/TTS only): **PROBE_OK**, 11/11 check - mic unavailable -> failed+degraded (`failures=0`), persisted degraded survives finish, `probe_wake=DEGRADED`, prepare failure, ready clears degraded, silent capture empty-not-failure, stop-over-reply clean end + telemetry, keep-awake false disabled, degraded reason sanitized + CLI, historical privacy-safe summary, aggregator never copies private text.
- Historical real-mic (owner-run, read-only): 22 session, 36 wake trial (score 0.522-0.996, 0 < 0.5), 104 turn; false-wake proxy (`speech_detected=false` + `empty_reason="capture"`) 3 = **8.33%** wake trials / **2.88%** turns; stop/exit 6/8; `wake_confirm` n=30 (median 3258 ms); `session_end` 15 (2 failures>0, jami 5). Threshold sensitivity 0.55/0.60/0.65/0.70 -> 4/6/8/12 miss (11.11/16.67/22.22/33.33%); default `0.5` va confirm `"Yes?"` o'zgarmadi.
- Config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bytes) preflight = post; live wake listener (PID 4900/26976, `--no-keep-awake`, `keep_awake=false`) read-only kuzatildi, to'xtatilmadi; **yangi 10+ owner-run real-mic trials NOT VERIFIED** (owner-consent gate).

### Risks / Rollback

- Yangi 10+ owner-run real-mic urinishlari bajarilmadi (egasi ishtiroki talab qilinadi); acceptance dalili tarixiy owner-run diagnostika + simulated software probe. False-wake proxy jim qolgan foydalanuvchini haqiqiy false trigger'dan ajratmaydi. Mic busy/stop-over-reply real qurilmada emas, fake edges bilan tekshirildi.
- Rollback: threshold/confirm va config o'zgarmagan; `_wake_runtime.py` degraded maydonlari, `_assistant_loop.py` degraded emit, `probe_wake` DEGRADED shoxi, `wake_cmd.py` degraded maydonlari hamda `_wake_acceptance.py` + yangi testlarni olib tashlash; tarixiy `failed`/`ERROR` xulqi saqlanadi. Evidence papkasi untracked, kerak bo'lsa o'chiriladi.

## [1.0.0+OJ-P5-M02] - 2026-12-23 - Vision latency & reliability hardening

### Added

- `tests/vision/test_latency_reliability.py` - 39 test: region parsing/validation va desktop backend script wiring, OCR confidence heuristic/override, OCR-first routing va fallback warning, timeout aniq error (model + capture stage), bounded retry (0..2, timeout retry qilinmaydi), trace timings, CLI `--region/--ocr-first/--timeout` va `vision_screen` tool passthrough/error category.
- Region crop API: `vision/capture.py` `parse_region`, `region_to_dict`, `capture_screen(region=...)`; `tools/desktop.py` `DesktopBackend.capture(..., region=None)` va `WindowsDesktopBackend` virtual bounds clamp + OCR offset.
- OCR confidence: `vision/ocr.py` `heuristic_ocr_confidence`, `ocr_confidence`, `normalize_ocr` `confidence` maydoni (0..1, explicit override clamp, NaN/type fallback).
- Reliability: `vision/service.py` `VisionTimeoutError`, umumiy deadline `timeout` (0.1–1800 s), `_call_provider_with_timeout`, `retries` (clamp 0..2), OCR-first (`min_ocr_confidence` default 0.6), `VisionObservationResult.timings` (`capture_ms`, `ocr_ms`, `model_ms`, `model_attempts`, `ocr_first`, `total_ms`).
- CLI `jarvis vision ask --region X,Y,W,H` (faqat `--screen`), `--ocr-first`, `--timeout`; `vision_screen` tool `region`/`ocr_first`, invalid region -> `invalid_input`, timeout -> `failure_category="timeout"`, metadata `timings`.
- `docs/master_blueprint_v1.0/evidence/OJ-P5-M02/20261223-080609/` - `preflight.json`, `pytest_before_existing.txt` (97 passed), `pytest_targeted.txt` (39 passed), `pytest_vision_regression.txt` (136 passed), `probe_vision_latency.py`, `vision_benchmark.json`, `probe_result.json` (`probe_ok=true`, 11/11 check), `probe.log`, `ruff.txt`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`.

### Changed

- `OPENJARVIS_MISSION_TRACKER.md` - `OJ-P5-M02` NEXT -> DONE; `OJ-P8-M02` PLANNED -> NEXT; P5 50% -> 100% (weighted 3.50 -> 7.00); weighted progress 87.50% -> **91.00%**; status DONE=26, NEXT=1, READY=0, PLANNED=2.
- `OPENJARVIS_CURRENT_STATE.md`, `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - P5-M02 natijalari, keyingi mission `OJ-P8-M02`, weighted 91.00%.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - header, §1.3/§1.4, §4.2, §12.1–12.3, §13.1/§13.14/§13.20, §14.3–14.5, §17.2–17.3, §18 TD-11, §20.2–20.4, §22.8; PDF qayta render va validation.

### Verification

- Existing vision baseline: 97 passed; targeted (`tests/vision/test_latency_reliability.py`) **39 passed**; vision regression (`tests/vision`, `tests/test_vision_system.py`, `tests/cli/test_ask_vision.py`, `tests/tools/test_open_app_and_screen_vision.py`, `tests/speech/test_vision_intent.py`, `tests/test_vision.py`) **136 passed**, 0 failed; ruff `All checks passed!` (`--ignore E501`); py_compile rc 0.
- Probe (`probe_vision_latency.py`): `PROBE_OK` 11/11 check - real `capture_screen` full vs 640×480 region, real OCR confidence 0.9 / 15 lines (text saqlanmadi), simulated OCR-first (model calls=0), slow-provider timeout (140 ms, calls=1), bounded retry (recovered 3 calls, exhausted 3 calls).
- Latency/acceptance: real lokal komponentlar ≤120 s; P12-M01 vision component 1298.8/1523.5 ms; M6 CPU-only VLM baseline 129750 ms (+8.1%) hujjatlashtirilgan chetlanish; VLM live QA **NOT VERIFIED** (Ollama `/api/ps` bo‘sh, model yuklanmagan); config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o'zgarmagan.

## [1.0.0+OJ-P11-M02] - 2026-12-23 - Extensibility/plugin contract & MCP pilot

### Added

- `src/openjarvis/mcp/manifest.py` - plugin/MCP manifest contract: `PluginManifest`, `ToolDeclaration`, `ToolPolicy`, `ManifestError`, `load_manifest`, `parse_manifest`, `validate_tool_arguments`; untrusted default `consequential`, `allow_read_only` faqat declared `read` tool'lar, `$ref` rad, schema depth 8 / manifest 64 KB / timeout 0.1–600 s chegaralari.
- `tests/mcp/test_plugin_contract.py` - 45 test: manifest validatsiyasi, schema validation subset, untrusted metadata, approval/allowlist, denial, capability gate, crash/timeout isolation, loader va builder manifest integratsiyasi.
- `docs/master_blueprint_v1.0/OPENJARVIS_PLUGIN_MCP_CONTRACT.md` - manifest contract, approval/risk model, schema subset, loader/builder integratsiyasi, timeout/crash, pilot va halol cheklovlar.
- `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/` - `pilot_manifest.json`, `pilot_config.json`, `pilot_server.py`, `probe_mcp_pilot.py`, `pilot_registry.json`, `approval_receipt_log.jsonl`, `pilot_result.json` (`all_passed=true`, 10/10 check; simulated local fixture), `probe_mcp_pilot.log`, `probe_run.txt`, `pytest_before.txt` (RC 2), `pytest_targeted.txt` (45 passed), `pytest_regression.txt` (338 passed), `pytest_broad.txt` (2604 passed / 33 skipped / 5 deselected / 0 failed), `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`.

### Changed

- `src/openjarvis/tools/mcp_adapter.py` - `MCPToolAdapter.is_local = False` (untrusted), manifest/policy metadata (`untrusted`, `mcp_server`, `plugin`, `plugin_version`, `risk`), schema validation server chaqiruvidan oldin (`schema_validation_failed`), crash/timeout -> `mcp_error`/`failure_category="timeout"`, `MCPToolProvider(client, manifest=..., server_name=...)` undeclared tool'ni rad etadi.
- `src/openjarvis/mcp/loader.py` - server config `manifest` (inline yoki `config_dir` nisbiy JSON path); invalid manifest warning bilan server skip; manifest bo'lsa transport timeout kwargs; legacy xatti-harakat saqlanadi.
- `src/openjarvis/system/builder.py` - `_discover_external_mcp` manifest integratsiyasi; import order ruff tuzatishi.
- `OPENJARVIS_MISSION_TRACKER.md` - `OJ-P11-M02` NEXT -> DONE; `OJ-P5-M02` PLANNED -> NEXT; P11 50% -> 100% (weighted 3.00 -> 6.00); weighted progress 84.50% -> **87.50%**; status DONE=25, NEXT=1, READY=0, PLANNED=3.
- `OPENJARVIS_CURRENT_STATE.md`, `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - P11-M02 natijalari, keyingi mission `OJ-P5-M02`, weighted 87.50%.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - header, §1.3/§1.4, §4.2, §12.1–12.3, §13.1/§13.14/§13.26, §14.3–14.5, §17.2–17.3, §20.3, §22.8; PDF qayta render va validation.

### Verification

- Fail-before: `pytest tests/mcp/test_plugin_contract.py -q` -> RC 2 (`ModuleNotFoundError: No module named 'openjarvis.mcp.manifest'`).
- Targeted: 45 passed; regression (`tests/mcp`, `tests/sdk/test_builder_mcp_cleanup.py`, `tests/server/test_mcp_tools_cache.py`, `tests/tools/test_mcp_adapter.py`, `tests/security/test_capabilities.py`) 338 passed; broad (`tests/mcp tests/tools tests/skills tests/server/test_mcp_tools_cache.py tests/sdk/test_builder_mcp_cleanup.py tests/security/test_capabilities.py`) **2604 passed, 33 skipped, 5 deselected, 0 failed** (176.48 s, rc 0); ruff All checks passed; py_compile rc 0.
- Real stdio pilot probe (isolated temp `OPENJARVIS_HOME`, lokal simulated fixture): `PROBE_OK`, 10/10 check (registry allowlist, untrusted metadata, schema validation, approval/deny, receipt `status=used`, crash isolation, timeout isolation, capability gate).
- Config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o'zgarmagan; real third-party/cloud/credential MCP **NOT VERIFIED**; secret scan PASS.

## [1.0.0+OJ-P11-M01] - 2026-12-23 - Channels/connectors/MCP/skills inventory verification

### Added

- `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/INVENTORY.md` - read-only inventar: channels 42 fayl / 30 kanal (27 credential env var talab qiladi, 3 env'siz; barchasi `disconnected`), connectors 41 fayl / 27 connector (local 8, filesystem 2, oauth 14, token 3), 6 MCP modul, 20 bundled skill (`discover_skills` 20/20), in-process endpoint javoblari, test inventari (115 fayl), gap findings.
- `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/` - `preflight.json`, `channels_inventory.json`, `connectors_inventory.json`, `mcp_inventory.json`, `skills_inventory.json`, `endpoints.json`, `endpoints_agent_manager.json`, `config_summary.json`, `tests_inventory.json`, `probe_summary.json`, `pytest_packages.txt` (1948 passed, 6 skipped, 10 deselected, 163.23 s, rc 0), `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`.

### Changed

- `OPENJARVIS_MISSION_TRACKER.md` - `OJ-P11-M01` NEXT -> DONE; `OJ-P11-M02` PLANNED -> NEXT; P11 0% -> 50% (weighted 0.00 -> 3.00); weighted progress 81.50% -> **84.50%**; status DONE=24, NEXT=1, READY=0, PLANNED=4.
- `OPENJARVIS_CURRENT_STATE.md` - `OJ-P11-M01` natijalari, B-09 yopilishi, keyingi mission `OJ-P11-M02`, git baseline 708 (339 modified, 369 untracked, 0 staged; read-only mission), config hash saqlangan.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - keyingi mission `OJ-P11-M02` eslatmasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - status, progress, roadmap, 4.2 Channels/connectors qatori, TD-14 yopilishi, §13.25/§13.26 va §17.3 impact yangilandi (PDF qayta render va validation bilan).

### Verification

- Read-only probe (isolated temp HOME; `DEFAULT_CONFIG_DIR` redirected; real user DB/credential papkasi ochilmadi): channels 30, connectors 27, MCP 6 modul, skills 20 bundled; endpointlar in-process 200 (27/27 connector detail); `agent_manager` bilan `/v1/templates` 4, `/v1/tools` 89.
- `pytest tests/channels tests/connectors tests/mcp tests/skills -q -p no:cacheprovider` -> rc 0; **1948 passed, 6 skipped, 10 deselected** (163.23 s) - `pytest_packages.txt`; skipped/deselected live/credential testlar NOT VERIFIED.
- Live API `http://127.0.0.1:8000` connection refused - **NOT VERIFIED**; real credential integratsiyalar, OAuth oqimlari, MCP server ulanishi va skills live execution **NOT VERIFIED** (read-only scope).
- Source kodi o'zgartirilmagan; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o'zgarmagan; porcelain 708 (339 modified, 369 untracked, 0 staged); secret scan PASS.

## [1.0.0+OJ-P7-M02] - 2026-12-23 - Tool receipt, verification & synthesis consistency hardening

### Added

- `src/openjarvis/core/verification.py` - `_receipt_count()`, `verification_claim_allowed()` (kamida bitta receipt-backed verified tool bo'lmasa verification da'vosi ruxsat etilmaydi) va `verification_status_label()`.
- `src/openjarvis/orchestration/consistency.py` - `_VERIFICATION_CLAIM`, `_NEGATED_VERIFICATION`, `_MACHINE_NOTICE_PREFIXES`, `verification_claims_in()`, `VerificationClaimCheck`, `check_verification_claims()`; negatsiya va machine notice istisnolari; `__all__` yangilandi.
- `src/openjarvis/orchestration/research.py` - `ResearchCheck.unknown_citations` (run provenance'da umuman yo'q, javobda keltirilgan URL'lar); `to_dict` va caveat yangilandi.
- `src/openjarvis/orchestration/relevance.py` - `attach_claims` noma'lum URL'ni `cited_unretrieved` claim sifatida qayd etadi (aloqasiz manba bilan "supported" qilinmaydi).
- `src/openjarvis/orchestration/coordinator.py` - `OrchestrationResult.verification_claims` + `to_dict`; `_add_verification_claim_caveat()` final zanjirda `_add_memory_caveat` dan keyin; caveat matni: "Note: no tool call in this run was independently verified, so any claim above that a result was verified is the model's own text, not a tool result."
- `src/openjarvis/orchestration/summary.py` - `_count()`, `verification_claims` bloki (faqat claims bo'lsa), research blokida `unknown_citations`, limitation'lar: "some cited URLs never appeared in the run's research results" va "the answer claims verification but no tool call was independently verified".
- `src/openjarvis/agents/jarvis.py` - orchestration metadata'ga `verification_claims`.
- `src/openjarvis/traces/collector.py` - `_count()`, `_evidence_metadata()` shared `summarise_orchestration` orqali; `Trace(metadata={"evidence": evidence})` sanitize'dan oldin; bounded `tool_evidence`/`synthesis`/`research`/`verification_claims` bloklari.
- `tests/orchestration/test_receipts.py` - 19 ta yangi test: verification claim qoidasi, negatsiya/machine notice istisnosi, forged receipt numeric evidence emasligi, coordinator caveat (unverified/forged/real receipt), summary bloki va limitation, research `unknown_citations`, relevance `cited_unretrieved`, trace `evidence` bloki va persisted metadata parity.
- `docs/master_blueprint_v1.0/evidence/OJ-P7-M02/20261223-105130/` - `preflight.json`, `pytest_before.txt` (16 failed, 3 passed), `pytest_targeted.txt` (19 passed), `pytest_regression.txt` (159 passed), `pytest_broad.txt` (618 passed), `probe_receipt_consistency.py` + `.log` (`PROBE_OK`, simulated), `test_diff.patch`, `ruff.txt`, `py_compile.txt`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`.

### Changed

- `OPENJARVIS_MISSION_TRACKER.md` - `OJ-P7-M02` NEXT -> DONE; `OJ-P11-M01` READY -> NEXT; P7 50% -> 100% (weighted 4.50 -> 9.00); P11 25% -> 0% (weighted 1.50 -> 0.00); weighted progress 78.50% -> **81.50%** (`OJ-P7-M02` yakuni bo'yicha 83.00%, keyingi NEXT belgilanishi bilan 81.50%); status DONE=23, NEXT=1, READY=0, PLANNED=5.
- `OPENJARVIS_CURRENT_STATE.md` - `OJ-P7-M02` natijalari, B-08 yopilishi, B-09 `OJ-P11-M01` NEXT, git baseline 708 (339 modified, 369 untracked, 0 staged), config hash va keyingi mission `OJ-P11-M01` yangilandi.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - keyingi mission `OJ-P11-M01` eslatmasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - status, progress, roadmap, dependency graph, verification/receipts qatori va FA-08 yangilandi (PDF qayta render va validation bilan).

### Verification

- Fail-before: `pytest tests/orchestration/test_receipts.py -q` -> rc 1; **16 failed, 3 passed** (9.52 s) - `pytest_before.txt`.
- Yangi testlar: `pytest tests/orchestration/test_receipts.py -q` -> rc 0; **19 passed** (9.00 s).
- Regression: subset (9 fayl) -> **159 passed** (16.90 s); `pytest tests/orchestration tests/traces -q` -> **618 passed** (94.38 s).
- Isolated probe (simulated fixture): unverified/forged verification da'vosi -> caveat + `consistent=false`, `verified_tools=0`; real verified receipt -> caveat yo'q, `consistent=true`, `verified_tools=1`; summary limitation; trace evidence unverified/verified va persisted metadata teng -> `PROBE_OK`.
- `ruff check --ignore E501` 9 touched files + probe -> `All checks passed!`; `py_compile` 9 touched files rc 0; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o'zgarmagan; porcelain 708 (339 modified, 369 untracked, 0 staged).

## [1.0.0+OJ-P6-M02] - 2026-12-23 - File/workspace/app automation safety hardening

### Added

- `src/openjarvis/tools/_safe_file_write.py` - `atomic_write_contained()`: same-directory temp fayl `open_contained_file` orqali, append uchun mavjud stream nusxasi, flush+`fsync`, destination qayta tekshiruvi, `os.replace`, xatoda temp faylni tozalash va originalni saqlash; Windows NTFS alternate data stream (`:`) va symlink/reparse-point/hardlink destination tekshiruvlari; `_validate_requested_path_shape()`, `_reject_link_components()`, `_validate_atomic_destination()`.
- `src/openjarvis/tools/_workspace.py` - `_has_windows_alternate_data_stream()`; ADS yo‘llari `AccessDenied` (`invalid_path`) bilan rad etiladi.
- `src/openjarvis/tools/_paths.py` - `validate_allowed_dirs` NUL byte (`\x00`) va blank yozuvlarni rad etadi.
- `src/openjarvis/tools/file_write.py` - write yo‘li `atomic_write_contained` ga o‘tkazildi; read-back/preview/verifier mantiq saqlangan.
- `src/openjarvis/computer/files.py` - `SafeFileService.write` atomik write’ga o‘tkazildi; append prefix raw-byte hisobi va katta fayl tekshiruvi tuzatildi; `verify_write` binary read, fayl identity (`_verification_file_identity`), raw prefix SHA-256 va UTF-8 suffix tekshiruvi.
- `tests/tools/test_safe_file_write.py` - 12 ta safety/contract testi: traversal/outside bloklash, workspace write+append read-back, symlink target bloklash (host’da skip), directory link (junction) escape bloklash, Windows NTFS ADS bloklash, NUL allowlist rad etish, `FileWriteTool`/`SafeFileService` fsync va replace xatosida original saqlash, approval plan-hash binding/tamper/fresh approval, failed read-back `UNVERIFIED`/`not_verified`.
- `docs/master_blueprint_v1.0/evidence/OJ-P6-M02/20261223-101840/` - `preflight.json`, `pytest_before.txt` (7 failed, 4 passed, 1 skipped), `pytest_safe_file_write.txt` (11 passed, 1 skipped), `pytest_targeted.txt` (191 passed, 53 skipped), `pytest_computer.txt` (277 passed, 2 skipped), `pytest_tools_regression.txt` (1943 passed, 31 skipped), `pytest_security.txt` (1085 passed, 52 skipped), `probe_blocked_success.py` + `blocked_success_probe.log` (`BLOCKED_SUCCESS_PROBE_OK`, simulated), `approval_pending.json`, `receipt_check.json`, `test_diff.patch`, `ruff.txt`, `py_compile.txt`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`.

### Changed

- `OPENJARVIS_MISSION_TRACKER.md` - `OJ-P6-M02` NEXT -> DONE; `OJ-P7-M02` READY -> NEXT; P6 50% -> 100% (weighted 3.50 -> 7.00); P7 75% -> 50% (weighted 6.75 -> 4.50); weighted progress 77.25% -> **78.50%** (`OJ-P6-M02` yakuni bo‘yicha 80.75%, keyingi NEXT belgilanishi bilan 78.50%); status DONE=22, NEXT=1, READY=1, PLANNED=5.
- `OPENJARVIS_CURRENT_STATE.md` - `OJ-P6-M02` natijalari, B-11 yopilishi, B-08 `OJ-P7-M02` NEXT, git baseline 708 (339 modified, 369 untracked, 0 staged), config hash va keyingi mission `OJ-P7-M02` yangilandi.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - keyingi mission `OJ-P7-M02` eslatmasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - status, progress, roadmap, dependency graph, file/workspace safety qatori va FA-08 yangilandi (PDF qayta render va validation bilan).

### Verification

- Fail-before: `pytest tests/tools/test_safe_file_write.py -q` -> rc 1; **7 failed, 4 passed, 1 skipped** (2.89 s) — `pytest_before.txt`.
- Yangi testlar: `pytest tests/tools/test_safe_file_write.py -q` -> rc 0; **11 passed, 1 skipped** (2.11 s; Windows symlink creation host ruxsati yo‘qligi sababli halol skip; junction va ADS live Windows’da tekshirildi).
- Targeted: file/workspace subset (12 fayl) -> **191 passed, 53 skipped** (38.14 s); `pytest tests/computer -q` -> **277 passed, 2 skipped** (28.11 s); `pytest tests/tools -q` -> **1943 passed, 31 skipped** (286.93 s); `pytest tests/security -q` -> **1085 passed, 52 skipped** (95.44 s).
- Isolated probe (simulated fixture): traversal bloklandi, junction escape bloklandi, NTFS ADS bloklandi, workspace write/append read-back OK, simulyatsiyalangan fsync xatosida original saqlandi va temp qolmadi, approval’siz run bloklandi, receipt VERIFIED / content receipt’da yo‘q / desktop backend action 0 -> `BLOCKED_SUCCESS_PROBE_OK`.
- `ruff check --ignore E501` 6 touched files -> `All checks passed!`; `py_compile` 6 touched files rc 0; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o‘zgarmagan; porcelain 708 (339 modified, 369 untracked, 0 staged).

## [1.0.0+OJ-P4-M02] - 2026-12-23 - Desktop UIA grounding, stale-ID recovery & retry policy

### Added

- `src/openjarvis/computer/observer.py` - observation-content grounding cache (`_raw_observation_cache_key`), `invalidate_observation_cache()` + `cache_epoch`, `ground_element_with_retry()`, `stale_element_id` error code (element-ID missing yoki identity mismatch), `matched_by`/`stale_element_id`/`recovered_from_element_id` grounding maydonlari; toraytirilgan oynada yagona exact-target bo'lsa xavfsiz tiklash (`exact_target_recovered_from_stale_id`), fuzzy/blind click yo'q. Sozlamalar: `grounding_retry_enabled` (default `true`), `grounding_max_attempts` (default `3`, clamp `1..5`), `RETRYABLE_GROUNDING_CODES={stale_element_id}`, `GROUNDING_RETRY_POLICY="bounded_reobserve"`.
- `src/openjarvis/computer/engine.py` - action-darajasidagi yagona bounded retry budjeti (`stale_element_id` grounding va xavfsiz pre-action tool `not_found` + `"No action was taken."` refusal), retry oldidan re-observe, grounded identity'ni tool'ga uzatish, receipt/trace retry metadata (`attempts`, `retries`, `max_attempts`, `retry_enabled`, `retry_policy`, `retry_reasons` `{attempt, code, stage, reason, action, cache_epoch, observation_sha256}`, `reobserved`, `cache_epoch`). Exhausted stale grounding: `BLOCKED`, `result.executed=false`, postconditions `not_verified`; plan hash o'zgarmaydi. Focused type precheck: `focus_lost` bounded retry, `password_field`/`not_typeable` `BLOCKED`, hech qanday matn yuborilmaydi.
- `src/openjarvis/tools/desktop.py` - `_find_element_matches` identity guard: `element_id` va `target` berilganda id boshqa control'ga ko'rsa `[]` qaytaradi va tool `not_found` + `"No action was taken."` bilan to'xtaydi.
- `tests/computer/test_observer.py` - `test_ground_element_stale_id_is_distinct_from_missing_target`, `test_ground_element_never_acts_on_reindexed_wrong_identity`, `test_ground_element_with_retry_recovers_and_is_bounded`.
- `tests/computer/test_engine.py` - `_StaleOnceBackend`, `_AlwaysStaleBackend`, `_ReorderedFirstBackend`, `_FocusLostOnceBackend`, `_NoFocusedBackend` va 5 ta stale-ID/reindexed/BLOCKED/focus-precheck testi.
- `docs/master_blueprint_v1.0/evidence/OJ-P4-M02/20261223-095831/` - `preflight.json`, `pytest_before.txt` (7 failed), `pytest_computer.txt` (277 passed / 2 skipped), `pytest_desktop_tools.txt` (236 passed), `pytest_tools_regression.txt` (1932 passed / 30 skipped), `probe_fail_recover.py` + `isolated_probe.log` (`PROBE_OK`, simulated fixture), `retry_policy.md`, `test_diff.patch` (untracked baseline uchun rekonstruksiya qilingan), `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`.

### Changed

- `OPENJARVIS_MISSION_TRACKER.md` - `OJ-P4-M02` NEXT -> DONE; `OJ-P6-M02` READY -> NEXT; P4 50% -> 100% (weighted 4.00 -> 8.00); P6 75% -> 50% (weighted 5.25 -> 3.50); weighted progress 75.00% -> **77.25%** (`OJ-P4-M02` yakuni bo'yicha 79.00%, keyingi NEXT belgilanishi bilan 77.25%); status DONE=21, NEXT=1, READY=2, PLANNED=5.
- `OPENJARVIS_CURRENT_STATE.md` - `OJ-P4-M02` natijalari, B-06 yopilishi, 8.4 stale-ID muammosi yopilishi, config hash va keyingi mission `OJ-P6-M02` yangilandi.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - keyingi mission `OJ-P6-M02` eslatmasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - status, progress, roadmap, dependency graph, TD-04 va FA-09 yangilandi (PDF qayta render va validation bilan).

### Verification

- Fail-before: `pytest tests/computer/test_observer.py tests/computer/test_engine.py -q -k "stale or reindexed or focus_precheck or focused_type_precheck or never_acts"` -> rc 1; **7 failed, 46 deselected** (1.30 s) — `pytest_before.txt`.
- Targeted: observer/engine stale-ID/reindexed/focus subset -> **13 passed, 40 deselected** (1.08 s); `pytest tests/computer/test_observer.py tests/computer/test_engine.py -q` -> **53 passed**.
- Regression: `pytest tests/computer -q` -> **277 passed, 2 skipped** (19.23 s); desktop tools (`test_desktop_intelligence.py`, `test_desktop_live.py`, `test_desktop_backend_scripts.py`) -> **236 passed** (20.02 s); `pytest tests/tools -q` -> **1932 passed, 30 skipped** (163.74 s).
- Isolated probe (simulated `FixtureDesktopBackend`): fail `stale_element_id` -> recover attempts 2 / retries 1 point (240,115); bounded exhaustion attempts 3 / retries 2; `PROBE_OK`.
- `ruff check --ignore E501` touched files -> `All checks passed!` (repo-wide E501 pre-existing, embedded PowerShell); `py_compile` touched files rc 0; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o'zgarmagan; porcelain 707 (339 modified, 368 untracked, 0 staged).

## [1.0.0+OJ-P2-M02] - 2026-12-23 - Capability/permission matrix & tool contract tests

### Added

- `scripts/tool_contract_matrix.py` - `build_tools_list()` + live registries asosida 91 advertised tool contract matrix generatori (`--json`, `--markdown`, `--output`, `--check`): direct ToolSpec row'lar (canonical capability floor + structural JSON-schema validation), aggregate surface row'lar (`browser`, `desktop`), 30 channel adapter row; natija `MATRIX_OK: 91 advertised rows, 61 consequential, 30 read, 59 valid schemas`.
- `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` - generatsiya qilingan matrix hujjati.
- `tests/tools/test_tool_contract_matrix.py` - matrix completeness/partition/canonical agreement/schema validity/doc sync/CLI testlari; unknown/blank/invalid JSON/non-object/boundary-guard arguments receipt'lari; approval bypass testlari (callback yo'q, non-interactive, denied, raising callback, changed-argument preapproval, replay, capability denial, `enforce_confirmation=False` skipped record).
- `docs/master_blueprint_v1.0/evidence/OJ-P2-M02/20261223-083212/` - to'liq evidence: `preflight.json`, `advertised-tools-before/after.json`, `tool-inventory.json`, `tool-contract-matrix.json/.md/.check.md`, matrix/inventory loglari, `pytest-targeted.stdout.txt`, `pytest-broader.txt`, `ruff.stdout.txt`, `py_compile.*`, `run-summary.json`, `post-state.json`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`.

### Changed

- `src/openjarvis/security/capabilities.py` - `READ_ONLY_CAPABILITIES` (`file:read`, `memory:read`, `network:fetch`), `capability_values`, `tool_risk_level` (confirmation yoki read-only/unknown'dan tashqari capability -> `consequential`; aks holda `read`), `ADVERTISED_SURFACE_CAPABILITIES` (`browser` -> `network:fetch`, `desktop` -> `system:admin`, 30 channels -> `channel:send`); barcha helperlar `__all__` da.
- `scripts/tool_inventory.py` - `tool_risk_level` qo'llanildi va JSON/table chiqishiga `approval_required` qo'shildi (eski `confirmation` saqlangan); 3 pre-existing uzun qator formatlandi.
- `src/openjarvis/tools/_stubs.py` - `ToolExecutor.execute` early validation failed receipt yozadi (`_record_early_failure`): noma'lum/bo'sh tool (`tool_unavailable`), invalid JSON/non-object arguments va boundary-guard scalar rewrite (`invalid_input`); mavjud content/success xulqi saqlangan.
- `tests/tools/test_tool_inventory.py` - `test_inventory_risk_reflects_capability_reach_and_approval` qo'shildi.
- `docs/user-guide/tools.md` - "Capability, Risk & Contract Matrix" bo'limi.
- `OPENJARVIS_MISSION_TRACKER.md` - `OJ-P2-M02` NEXT -> DONE; `OJ-P4-M02` READY -> NEXT; P2 50% -> 100% (weighted 4.00 -> 8.00); P4 75% -> 50% (weighted 6.00 -> 4.00); weighted progress 73.00% -> **75.00%** (`OJ-P2-M02` yakuni bo'yicha 77.00%, keyingi NEXT belgilanishi bilan 75.00%); status DONE=20, NEXT=1, READY=3, PLANNED=5.
- `OPENJARVIS_CURRENT_STATE.md` - `OJ-P2-M02` natijalari, tool capability contract holati, test evidence, config hash va keyingi mission `OJ-P4-M02` yangilandi; B-07 yopildi, B-06 NEXT.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` - keyingi mission `OJ-P4-M02` eslatmasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` - status, progress, roadmap, dependency graph, TD-18 va FA-06/FA-09 yangilandi (PDF qayta render va validation bilan).

### Verification

- Targeted: `pytest tests/tools/test_tool_contract_matrix.py tests/tools/test_tool_inventory.py tests/tools/test_stubs.py tests/security/test_capabilities.py tests/security/test_tool_confirmation.py tests/security/test_enforce_tool_confirmation.py tests/orchestration/test_permissions.py tests/core/test_execution_receipts.py -q` -> rc 0; **308 passed, 2 warnings** (9.49 s).
- Broader regression: `pytest tests/tools tests/security tests/orchestration/test_permissions.py tests/core/test_execution_receipts.py tests/agents/test_absent_tool_action.py -q` -> rc 0; **3088 passed, 82 skipped, 15 warnings** (240.16 s; driver 244.30 s).
- Matrix: `python scripts/tool_contract_matrix.py --check` -> rc 0; `MATRIX_OK: 91 advertised rows, 61 consequential, 30 read, 59 valid schemas` (schema_invalid_total 0; approval_required 6 direct tool: browser, code_interpreter, desktop, docker_shell_exec, git_commit, shell_exec).
- Inventory: `python scripts/tool_inventory.py --check` -> rc 0; 81 tools, no structural defects.
- `ruff check` 6 o'zgargan fayl -> All checks passed; `py_compile` 6 fayl -> rc 0.
- Post-state: config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bytes) o'zgarmagan; git porcelain 707 (339 modified, 368 untracked, 0 staged); HEAD `debe666`.

### Risks / Rollback

- Aggregate `browser`/`desktop` row'lari alohida ToolSpec egasi emas (approval child tool'lardan meros, schema `aggregate_no_tool_spec`); channel adapterlar `not_applicable_channel_adapter`. Matrix registry o'zgarganda eskirishi mumkin - `--check` va sync testi ushlaydi. Optional dependency/credential availability ochiq (TD-18); live credential bilan test qilinmadi.
- Rollback: yangi matrix script/test/hujjat va docs bo'limini olib tashlash; `capabilities.py`, `tool_inventory.py`, `_stubs.py` o'zgarishlarini qaytarish; runtime policy/config o'zgartirilmagani uchun xavfsiz.

---

## [1.0.0+OJ-P12-M02] - 2026-12-23 - Reliability, flake recovery & full regression gate

### Added

- `docs/master_blueprint_v1.0/evidence/OJ-P12-M02/20261222-214009/` — to‘liq evidence: `preflight.json`, `collect-only.txt` (15,613 collected / 40 deselected / 0 error), `full-run.json` + `junit.xml` + `test-output-full.txt` (initial rerun 3 failed / 15,396 passed / 218 skipped, 1035.00 s), `full-run-rerun.json` + `junit-rerun.xml` + `test-output-full-rerun.txt` (final rerun 15,400 passed / 218 skipped / 0 failed / 0 error, 791.37 s), `test-output-standalone-rerun.txt`, `test-output-regression-fix.txt`, `test-output-desktop-cursor-run1..3.txt`, `test-output-desktop-live-after-fix.txt`, `test-output-wake-recovery.txt`, `recovery-smoke.json`, API/GUI cycle loglari, `gui_cycle1/2.png`, `post-state.json`, `skip-classification.json`, `ruff.txt`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`.
- Regressiya testi `tests/orchestration/test_direct_chat_fast_path.py::test_explicit_tools_keep_the_model_planner` — `--tools` bilan aniq tanlangan tool’lar model planner’ni saqlashi tekshiriladi.

### Changed

- `src/openjarvis/cli/ask.py` — `_run_agent(..., explicit_tools=False)`; CLI `--tools` berilganda `explicit_tools=bool(tool_names)` agentga uzatiladi.
- `src/openjarvis/agents/jarvis.py` — `JarvisAgent.__init__(..., explicit_tools=False)` va `IntelligencePipeline(..., explicit_tools=...)`.
- `src/openjarvis/intelligence/pipeline.py` — `IntelligencePipeline(..., explicit_tools=False)`; `_direct_chat_eligible(..., explicit_tools=False)` aniq tool tanlangan turn’da fast-path’ni o‘chirib, planner’ni saqlaydi. Bu initial full run’dagi 2 deterministik `KeyError: 'receipts'` failure’ini tuzatdi (`--tools` bilan browser/desktop workflow planner’ni chetlab o‘tardi).
- `tests/tools/test_desktop_live.py` — `test_cursor_position_and_same_point_move_verify` real OS pointer tashqi o‘zgarishiga qarshi bounded 3 urinishli re-sample bilan mustahkamlandi (xdist flaky; standalone 3/3 PASS); coverage pasaymagan.
- `OPENJARVIS_MISSION_TRACKER.md` — `OJ-P12-M02` NEXT → DONE; `OJ-P2-M02` READY → NEXT; P12 50% → 100% (weighted 3.00 → 6.00); P2 75% → 50% (weighted 6.00 → 4.00); weighted progress 72.00% → **73.00%** (`OJ-P12-M02` yakuni bo‘yicha 75.00%, keyingi NEXT belgilanishi bilan 73.00%); status DONE=19, NEXT=1, READY=4, PLANNED=5.
- `OPENJARVIS_CURRENT_STATE.md` — `OJ-P12-M02` natijalari, final full rerun, recovery smoke, skip tasnifi, config hash, `size_vram=0`, test evidence va keyingi mission `OJ-P2-M02` yangilandi; B-04 yopildi, B-07 NEXT.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` — keyingi mission `OJ-P2-M02` eslatmasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` — status, progress, roadmap, dependency graph, known debt (TD-08) va FA mission spec statuslari yangilandi (PDF qayta render va validation bilan).

### Verification

- Full suite final rerun: `pytest tests -n auto -q --tb=short --junitxml=junit-rerun.xml` → rc 0; **15,400 passed, 218 skipped, 0 failed, 0 error**, 1,014 warnings, 791.37 s (13:11); junit tests_total 15,618, failures 0, errors 0.
- Targeted regression (`test_direct_chat_fast_path.py`, `test_browser_intelligence_workflow.py`, `test_desktop_workflow.py`) → **23 passed** (22.22 s); desktop live → **10 passed** (16.01 s); wake recovery (`test_recovery_mission7.py`) → **16 passed** (1.73 s).
- Recovery smoke: API start/stop 2/2 (ready 23.87 s / 16.75 s), GUI/Vite start/stop 2/2 (ready 2.13 s / 1.09 s), Playwright 2/2 cycle title `OpenJarvis` 0 console/page/failed request; `/v1/status` 200 overall `UNKNOWN` (gui heartbeat yo‘q; 4 READY / 2 STANDBY / 1 UNKNOWN).
- Skip tasnifi (218): platform/OS/symlink 139, optional dependency 48, credential/lokal config 22, collector skipped 4, kutilgan muhit 5.
- Post-state: Ollama `qwen3.5:4b`, `size_vram=0`, `context_length=16384`; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o‘zgarmagan; ports 8000/5173 yopiq; git porcelain 705 (339 modified, 366 untracked, 0 staged); ruff 12 oldindan mavjud E501/I001 (yangi qatorda 0), py_compile rc 0.
- Live wake listener recovery smoke paytida yo‘q edi (21:45:24 lokalda `stop_commands=1` bilan tabiiy tugagan; mission o‘ldirmagan); final full rerun paytida 08:11:11 lokalda 2 ta `pythonw ... wake assist --no-keep-awake` jarayoni qayta ishga tushgan (post-state PID 26976/4900; live `wake status`: `enabled=true`, `armed=true`, `runtime_state=MODEL_READY`, `microphone_owned=true`, `keep_awake=false`).

### Risks / Rollback

- Initial full run va standalone failure natijalari o‘chirilmagan; `full-run.json` / `test-output-full.txt` halol saqlangan. `ruff` 12 pre-existing finding ochiq qayd etilgan. Wake live restart smoke qilinmadi (real mikrofon scope’dan tashqari; simulyatsiya recovery testlari 16/16 PASS).
- Rollback: `explicit_tools` uzatilishi va gate’ini olib tashlash (fast-path avvalgi holatiga qaytadi, lekin `--tools` regressioni qaytadi); desktop cursor retry loop’ni original bir urinishli testga qaytarish; yangi regressiya testini olib tashlash; evidence/doc o‘zgarishlarini P12-M01 holatiga qaytarish.

---

## [1.0.0+OJ-P12-M01] — 2026-12-22 — Performance baseline, P95 & regression gate

### Added

- `src/openjarvis/bench/perf_gate.py` — 6 scenario (`direct`, `sse`, `planner_tool`, `voice_synthetic`, `browser`, `vision`) uchun takrorlanadigan benchmark: warmup + samples, P50/P95/mean/min/max, prompt/completion token (mavjud bo‘lsa), conditions, RAM, config SHA-256/mtime (content emas), git HEAD, `/api/ps` before/after; `M6_BASELINE_MS`, `DEFAULT_THRESHOLDS_MS` (30000/20000/180000/60000/15000/180000 ms), `load_thresholds()`, `evaluate_gate()` (errors/no samples, missing, P95 over budget, VRAM `size_vram != 0` -> FAIL; subset `partial: true`), `render_markdown()`, `write_artifacts()`. Live runners real Ollama `/api/generate` (`num_gpu: 0`), API SSE `/v1/chat/completions`, `parse_plan` + `CalculatorTool`, Kokoro TTS `bm_george`, Playwright Chromium lokal fixture, real `capture_screen(include_ocr=True)`; simulated mode aniq `simulated: true`.
- `jarvis bench perf` CLI (`src/openjarvis/cli/bench_cmd.py`) — `--mode live|simulated`, `--samples`, `--warmup`, `--scenarios`, `--model`, `--api-base`, `--ollama-base`, `--thresholds`, `--output`, `--markdown`, `--json`; gate FAIL bo‘lsa exit code 1.
- 19 ta yangi test: `tests/bench/test_perf_gate.py` (stats/errors, gate pass/fail/partial/VRAM offload, thresholds validation, JSON/Markdown artifacts, planner runner, honest `/api/ps` failure, CLI JSON/table/threshold exit).
- `docs/master_blueprint_v1.0/evidence/OJ-P12-M01/20261222-211031/` — `preflight.json`, `run1.json/.md`, `run2.json/.md`, `run1_initial_failed.*` (birinchi assertion xatosi halol saqlangan), `run_comparison.json`, `post_stop.json`, `thresholds.json`, test/ruff natijalari, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`.

### Changed

- `OPENJARVIS_MISSION_TRACKER.md` — `OJ-P12-M01` NEXT → DONE; `OJ-P12-M02` READY → NEXT; P12 25% → 50% (weighted 1.50 → 3.00); weighted progress 70.50% → **72.00%** (`OJ-P12-M01` yakuni bo‘yicha 73.50%, keyingi NEXT belgilanishi bilan 72.00%); status DONE=18, NEXT=1, READY=5, PLANNED=5.
- `OPENJARVIS_CURRENT_STATE.md` — performance baseline holati, 2 run natijalari, `/api/ps` `size_vram=0`, config hash, testlar va keyingi mission yangilandi; B-05 yopildi, B-04 NEXT.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` — keyingi mission `OJ-P12-M02` eslatmasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` — status, progress, roadmap, dependency graph, known debt/FA va mission spec statuslari yangilandi (PDF qayta render va validation bilan).

### Verification

- Live benchmark 2 run (`--mode live --samples 5 --warmup 1 --model qwen3.5:4b`, API PID 6416): run1 211.9 s, run2 161.1 s; ikkalasi 6/6 PASS, 0 errors, gate PASS.
- P95 run1/run2 (ms): direct 14734.6/10866.9; sse 16108.0/5207.9; planner_tool 0.086/0.104; voice_synthetic 612.9/683.3; browser 39.7/34.1; vision 1523.5/1603.5.
- `/api/ps` run’lardan keyin: `qwen3.5:4b`, `size_vram=0`, `all_cpu_only=true`; post-stop `context_length=16384`. Config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` preflight/after bir xil.
- Targeted tests: `pytest tests/bench/test_perf_gate.py -q` → **19 passed**.
- Regression subset: `pytest tests/bench tests/cli/test_bench_cmd.py tests/cli/test_bench_skills_command.py tests/observability tests/server/test_routes.py -q` → **295 passed**.
- `ruff check` changed files → All checks passed; `py_compile` rc 0.
- Temporary API (PID 6416) to‘xtatildi; 8000/5173 yopiq; Ollama 21076 va wake 28932 (`--no-keep-awake`) ishlashda.

### Risks / Rollback

- `planner_tool`/`voice_synthetic`/`browser`/`vision` komponent-darajasidagi o‘lchovlar (end-to-end emas, conditions’da yozilgan); `voice_synthetic` warm TTS (cold yuklash warmup’da ~53–87 s); `sse` run1 P95 budget’ning ~80% ida (CPU variansiga sezgir); browser tool SSRF guard loopback’ni bloklagani uchun Playwright to‘g‘ridan-to‘g‘ri ishlatilgan.
- Rollback: `perf_gate.py` va `tests/bench/test_perf_gate.py` ni o‘chirish, `bench_cmd.py` dagi `perf` komandasini olib tashlash; evidence fayllarini o‘chirish xavfsiz; runtime/config o‘zgarishlari yo‘q.

---

## [1.0.0+OJ-P9-M02] — 2026-12-22 — Runtime status publisher & honest UNKNOWN reporting

### Added

- `src/openjarvis/observability/status_registry.py` — yagona runtime status registry: states `READY/STANDBY/DEGRADED/FAILED/UNKNOWN`; 7 komponent (`api`, `ollama`, `gui`, `wake`, `memory`, `browser`, `vision`); atomik per-component JSON `<OPENJARVIS_HOME>/status/registry/<name>.json`; TTL (`DEFAULT_TTL=120`, `HEARTBEAT_TTL=30`); stale/malformed/oversized/future → `UNKNOWN`; reason/details `redact_text` bilan sanitized; probes (Ollama loopback `/api/version`, memory config, browser capability, vision OCR languages, wake session/PID) va throttled refresh.
- `GET /v1/status` (`source=gui`, `refresh`) — API/GUI heartbeat, throttled probes va honest snapshot (`overall`, `summary`, `components`); snapshot xatosida 500 emas, 200 `overall:"UNKNOWN"`.
- Doctor `Status: <name>` qatorlari va verifier details’ida fresh registry evidence; `SystemPanel.tsx` Components bo‘limida overall + 7 qator state/reason (3s polling).
- 27 ta yangi test: `tests/observability/test_status_registry.py`, `tests/server/test_status_routes.py`, `tests/cli/test_doctor_status.py`.
- `docs/master_blueprint_v1.0/evidence/OJ-P9-M02/20261222-204047/` — `status_probe_1.json`, `status_probe_gui.json`, `stale_ttl_probe.json`, doctor before/after/after_fresh JSON, `gui_probe.json`, `gui_status_panel.png`, status backup/registry manifest, test/ruff/tsc natijalari, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`.

### Changed

- `src/openjarvis/server/routes.py`, `src/openjarvis/cli/doctor_cmd.py`, `frontend/src/components/Chat/SystemPanel.tsx` — status endpoint, doctor status qatorlari/verifier evidence va GUI Components ko‘rinishi.
- `OPENJARVIS_MISSION_TRACKER.md` — `OJ-P9-M02` NEXT → DONE; `OJ-P12-M01` READY → NEXT; P9 50% → 100%, P12 50% → 25%; weighted progress 68.50% → **70.50%** (`OJ-P9-M02` yakuni bo‘yicha 72.00%, keyingi NEXT belgilanishi bilan 70.50%); status DONE=17, NEXT=1, READY=6, PLANNED=5.
- `OPENJARVIS_CURRENT_STATE.md` — runtime status holati, doctor 81 check, live services va keyingi mission yangilandi; B-03 yopildi.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` — keyingi mission `OJ-P12-M01` eslatmasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` — status, roadmap, dependency graph, progress, endpoint/observability va acceptance bo‘limlari yangilandi (PDF qayta render va validation bilan).

### Verification

- Targeted tests: `pytest tests/observability/test_status_registry.py tests/server/test_status_routes.py tests/cli/test_doctor_status.py -q` → **27 passed**.
- Regression subset: `pytest tests/observability tests/cli/test_doctor_cmd.py tests/cli/test_doctor_labels.py tests/cli/test_doctor_verification.py tests/cli/test_doctor_verifier_health.py tests/cli/test_doctor_status.py tests/server/test_status_routes.py tests/server/test_api_routes.py -q` → **224 passed**.
- `pytest tests/server/test_routes.py -q` → **97 passed**; `ruff check` changed files → All checks passed (pre-existing `doctor_cmd.py:467` E501 mustasno); `py_compile` rc 0; frontend `tsc --noEmit` rc 0.
- Live API probe: `/v1/status` overall `UNKNOWN` (api/ollama/memory/vision READY, wake/browser STANDBY, gui UNKNOWN); `/v1/status?source=gui` overall `READY` (7 fresh). Stale TTL probe: READY → UNKNOWN (`stale=true`).
- Live doctor: before 81 check 16 ok/62 warn/3 info/0 fail; stale 20 ok/58 warn/3 info/0 fail; fresh 22 ok/56 warn/3 info/0 fail. GUI Playwright Components 7 qator, 0 console/page error, 0 failed request.
- Eski `status/browser_automation.json` va `status/computer_intelligence.json` SHA-256 o‘zgarmadi; config/model routing/voice/wake invariantlari saqlangan; probe API/GUI to‘xtatilgan (8000/5173 yopiq), Ollama 21076 va wake 28932/18128 ishlashda.

### Risks / Rollback

- Status request/probe-driven (alohida monitoring serveri yo‘q); GUI yopilganda `gui` 30s TTL bilan honest `UNKNOWN` bo‘ladi. Live registry’da `api`/`gui` fayllari qoladi va TTL bilan stale `UNKNOWN` bo‘ladi.
- Rollback: `OPENJARVIS_STATUS_PUBLISHER=0/false/off/no/disabled/none` bilan barcha yozuv va doctor status qatorlarini darhol o‘chirish; yoki mission diff’ini qaytarish. Yangi `status/registry/` fayllarini o‘chirish xavfsiz; eski status fayllari backup manifest bilan tasdiqlangan holda tegilmagan (`oj_status_backup_20261222-204047`).

---

## [1.0.0+OJ-P10-M02] — 2026-12-22 — Session API repair & canonical session-store parity

### Added

- `SessionStore.get(session_id)`, `SessionStore.delete(session_id)`, `Session.to_dict()` va `list_sessions(include_messages=False)` — canonical `src/openjarvis/sessions/session.py` store API’si.
- `POST /v1/sessions` va `DELETE /v1/sessions/{session_id}` contract’i; backend xatosi uchun structured HTTP 500 `{"detail":{"code":"session_store_error","message":...}}`.
- 10 ta yangi test: `tests/server/test_api_routes.py` (6) va `tests/sessions/test_session.py` (4).
- `docs/master_blueprint_v1.0/evidence/OJ-P10-M02/20261222-201908/` — `probe.json`, `test-output.txt`, `commands.log`, `acceptance.md`, `MISSION_REPORT.md`.

### Changed

- `src/openjarvis/server/api_routes.py` — `/v1/sessions` route’lari canonical `SessionStore`’ga ulandi; `openjarvis.sessions.store` importi 0 ta; read-only listing mavjud bo‘lmagan DB faylini yaratmaydi; yo‘q session 404.
- `OPENJARVIS_MISSION_TRACKER.md` — `OJ-P10-M02` NEXT → DONE; `OJ-P9-M02` READY → NEXT; P10 50% → 100%, P9 75% → 50%; weighted progress 66.75% → **68.50%** (P10-M02 yakuni bo‘yicha 70.25%); status DONE=16, NEXT=1, READY=7, PLANNED=5.
- `OPENJARVIS_CURRENT_STATE.md` — session API holati tuzatildi, B-01 yopildi, API PID va keyingi mission yangilandi.
- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` — keyingi mission `OJ-P9-M02` eslatmasi.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` — status, roadmap, dependency graph, progress va acceptance bo‘limlari yangilandi (PDF qayta render va validation bilan).

### Verification

- Targeted tests: `pytest tests/server/test_api_routes.py tests/sessions` → **60 passed**.
- Regression subset: `pytest tests/server tests/sessions tests/cli/test_serve_channel_wiring.py` → **710 passed** (105.10 s).
- `ruff check` changed files → All checks passed; `py_compile` rc 0.
- Live before: `GET /v1/sessions` → 200 with `error: "No module named 'openjarvis.sessions.store'"`; nonexistent id → 500.
- Live after (API restarted): `GET /v1/sessions` → 200 `{"sessions":[]}`; nonexistent id → 404 `{"detail":"Session not found"}`; `/health` ok; `/v1/info` `qwen3.5:4b`/`jarvis`/`ollama`; `/api/ps` `{"models":[]}`; `C:/Users/i7/.openjarvis/sessions.db` before/after mavjud emas.
- Wake listener `wake assist --no-keep-awake` ishlashda davom etdi; config/voice/routing o‘zgartirilmadi.

### Risks / Rollback

- `to_dict()` javob sxemasi hujjatlashtirildi; frontend’da `/v1/sessions` iste’molchisi topilmadi, GUI session E2E smoke alohida talab qilinadi.
- Rollback: mission diff’ini (`sessions/session.py`, `api_routes.py`, testlar) qaytarish va API’ni oldingi kod bilan restart qilish; session DB migratsiyasi qilinmadi, live DB yaratilmadi.

---

## [1.0.0+OJ-P0-M03] — 2026-12-22 — Rollback, backup & evidence retention rehearsal

### Added

- `docs/master_blueprint_v1.0/OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md` — backup allowlist/exclusions, manifest sxemasi, isolated restore tartibi, rollback checklist, ACL/security va evidence retention qoidalari.
- `docs/master_blueprint_v1.0/evidence/OJ-P0-M03/20261222-200531/` — `manifest.json`, `runtime-probe.json`, `test-output.txt`, `commands.log`, `acceptance.md`, `MISSION_REPORT.md`.
- Temp backup archive (repo tashqarisida, user-only ACL): `openjarvis_home_backup_20261222-200531.zip` — 251,049 bytes; SHA-256 short `c41df876c9345cba`; 44 allowlisted fayl.

### Changed

- `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` — 14-bo‘lim: backup, isolated restore, evidence retention va rollback qoidalari; `OJ-P10-M02` precondition `OJ-P0-M03 DONE`.
- `OPENJARVIS_MISSION_TRACKER.md` — `OJ-P0-M03` READY → DONE; P0 phase score 83.33% → 100%; weighted progress 65.75% → **66.75%**; status DONE=15, READY=8, NEXT=1, PLANNED=5.
- `OPENJARVIS_CURRENT_STATE.md` — B-02 yopildi; progress 66.75%.
- `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf` — P0-M03 status/evidence va progress yangilandi (yangi PDF render va validation bilan).

### Verification

- Backup manifest: 44 allowlisted fayl; 12 SQLite DB read-only backup API orqali snapshot, barchasi `PRAGMA integrity_check=ok`.
- Isolated restore: barcha fayl SHA-256 mos; config safe fields `qwen3.5:4b`, `faster-whisper`, `bm_george`, memory enabled, 28 enabled tools, fast-lane false; `load_config()` rc 0; `memory stats` rc 0.
- Live `C:/Users/i7/.openjarvis` allowlist hash tekshiruvi: changed=0, new=0.
- Archive ACL `icacls` current-user-only: PASS.

### Risks / Rollback

- Backup archive config/DB nusxalarini saqlaydi — repo’ga kiritilmadi, ACL restricted, 30 kun retention.
- Rehearsal rollback: faqat temp backup/restore/snapshot fayllarini o‘chirish; live home va repo source o‘zgarmadi.

---

## [1.0.0] — 2026-12-22 — Master Development Blueprint documentation baseline

### Added

- `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` — 22 bo‘limli asosiy blueprint:
  - Executive summary, vision, requirements, verified state, hardware, existing/target architecture;
  - component specifications, interfaces/data flow, security, performance;
  - 14 phase va 29 mission roadmap;
  - har biri 20 majburiy maydonli 29 mission specification;
  - dependency graph, acceptance/testing framework, agent operating protocol, progress calculation;
  - technical debt, risks/recovery, final product acceptance, glossary, repository map.
- `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.pdf` — A4 PDF render (Playwright Chromium orqali; `pypdf` va vizual screenshot bilan tekshirilgan).
- `docs/master_blueprint_v1.0/OPENJARVIS_MISSION_TRACKER.md` — 29 mission statusi, phase weight, dependency, acceptance/evidence ledger va keyingi mission.
- `docs/master_blueprint_v1.0/OPENJARVIS_CURRENT_STATE.md` — 2026-12-22 audit snapshot: hardware, config (secret’siz), live services, API, tests, runtime evidence, known defects.
- `docs/master_blueprint_v1.0/OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` — agentlar uchun majburiy qoidalar, pre-flight, stop conditions, evidence va report standarti.
- `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_CHANGELOG.md` — ushbu changelog.

### Recorded baseline (o‘zgartirilmagan, faqat audit)

- Repository: branch `main`, HEAD `debe666`, 697 porcelain entry (336 modified, 361 untracked, 0 staged) — barchasi ushbu hujjat mission’idan oldin mavjud.
- Hardware: MSI Thin 15 B12UCX; 15.7 GB RAM; i5-12450H 12 logical CPU; RTX 2050 4 GB + Intel UHD; Python 3.12.10; uv 0.13.10; Node v26.13.1.
- Routing invariants: `qwen3.5:4b` default CPU-only (`size_vram=0`, `context_length=16384`); `qwen3.5:2b` fast lane default-off; `qwen3.5:9b` explicit-only; Ollama local `localhost:11434`.
- Live services: API `127.0.0.1:8000`; GUI/Vite `127.0.0.1:5173`; Ollama `127.0.0.1:11434`; wake listener `wake assist --no-keep-awake`, `STANDBY/listening`.
- Live API: `/health` 200; `/v1/info` 200; `/v1/tools` 91 tool; `/v1/approvals/pending` 200; `/v1/speech/health` va `/v1/speech/tts/health`; OpenAPI 98 path.
- Known defect confirmed: `GET /v1/sessions` → HTTP 200 with `error: "No module named 'openjarvis.sessions.store'"`; `GET /v1/sessions/{id}` → HTTP 500. Canonical store: `src/openjarvis/sessions/session.py`.
- Doctor: exit 0; 75 check: 19 OK, 53 WARN, 3 INFO, 0 FAIL (optional engine + UNKNOWN verifiers).
- Test evidence: oldingi full canonical suite 15,264 passed / 2 xdist flaky (standalone passed) / 218 skipped / 288 s; orchestration 479 passed; direct-chat fast path 5 passed; browser live 28 passed; browser suite 330 passed, 1 skipped; M4 targeted 1,368 passed, 13 skipped; desktop/everyday integration 14 passed.
- Runtime evidence: direct chat cold 11.547 s / warm 0.215 s; API non-stream 26.074 s; SSE 5.717 s; calculator tool 99.068 s with `verified_tools=1`; voice synthetic total 21.516 s (`bm_george`, `failures=0`); GUI 7 route 0 error.
- M7 current full pytest run was deliberately stopped at 6% to free CPU for this documentation mission; no pytest process remains. Full rerun is `OJ-P12-M02` gate.

### Not changed by this documentation mission

- `src/openjarvis/` source code — o‘zgartirilmadi.
- Live config `C:/Users/i7/.openjarvis/config.toml`, memory DB, session data — o‘zgartirilmadi.
- Model routing, voice (`bm_george`), wake (`--no-keep-awake`), Windows startup VBS — o‘zgartirilmadi.
- Dependencies, package lock, `.venv` — o‘rnatilmadi/o‘zgartirilmadi.
- Git tree: destructive Git buyruqlari ishlatilmadi; staging/commit qilinmadi. Yangi docs directory’si untracked qo‘shildi.
- Oldingi root `JARVIS_*.md` hujjatlari va `src.zip` — o‘zgartirilmadi.

### Pre-existing working-tree changes observed (not authored by this docs mission)

Quyidagilar audit vaqtida allaqachon dirty working tree’da mavjud edi; ushbu hujjat mission’i ularni yaratmagan va o‘zgartirmagan:

- M6 direct-chat fast path bilan bog‘liq o‘zgarishlar: `intelligence/pipeline.py`, `orchestration/coordinator.py`, `orchestration/planner.py`, `tests/orchestration/test_jarvis_agent.py`, `tests/orchestration/test_direct_chat_fast_path.py` (ba’zilari HEAD’ga nisbatan untracked).
- Jami 697 porcelain entry (336 modified, 361 untracked, 0 staged). Bu raqam keyingi missionlarda review/commit strategiyasini talab qiladi, lekin ushbu mission doirasida Git tarixiga aralashilmadi.

### Progress snapshot

- Mission status: **DONE 14**, **READY 9**, **PLANNED 5**, **NEXT 1** (jami 29).
- Weighted progress: **65.75%** (14 phase, weight yig‘indisi 100).
- Keyingi implementation mission: **`OJ-P10-M02` — Session API repair & canonical session-store parity**.
- Release holati: **RELEASE ACCEPTED EMAS** — final acceptance gate `OJ-P13-M01/M02` va ochiq hardening mission’lari talab qilinadi.

---

## [Unreleased] — Keyingi implementation ishlari

### Planned / Next

- **`OJ-P10-M02`** — Session API repair: `openjarvis.sessions.store` importini canonical `sessions/session.py` `SessionStore` bilan almashtirish; list/get/404/structured error; testlarni kuchaytirish; live probe.
- `OJ-P0-M03` — Rollback, backup & evidence retention rehearsal.
- `OJ-P9-M02` — Runtime status publisher & honest `UNKNOWN` reporting.
- `OJ-P12-M01` — Performance baseline, P50/P95 & regression gate.
- `OJ-P12-M02` — Reliability, flake recovery & full regression gate.
- Hardening: `OJ-P2-M02`, `OJ-P4-M02`, `OJ-P6-M02`, `OJ-P7-M02`, `OJ-P8-M02`, `OJ-P11-M02`.
- Scale/quality: `OJ-P5-M02`, `OJ-P11-M02`, `OJ-P13-M01`.
- Release: `OJ-P13-M02`.

### Change entry template

```markdown
## [<version>] — <YYYY-MM-DD> — <qisqa nom>

### Added / Changed / Fixed / Removed
- <mission ID>: <nima o‘zgardi>

### Verification
- Test: <buyruq va natija>
- Runtime: <probe/API/CLI natijasi>
- Evidence: <path>

### Risks / Rollback
- <ochiq risk>
- <rollback yo‘li>
```

## Versiya tarixi qoidasi

1. Hujjat versiyasi va mahsulot release versiyasi alohida yuritiladi; bu faylda ikkalasi ham sana bilan yoziladi.
2. Har bir implementation mission yozuvi mission ID’siz kiritilmaydi.
3. “Fixed” faqat test/runtime evidence bilan yoziladi.
4. O‘chirilgan yoki qaytarilgan o‘zgarish `Removed`/`Reverted` bo‘limida sabab bilan qayd etiladi.
5. Secret yoki foydalanuvchi PII changelog’ga yozilmaydi.
