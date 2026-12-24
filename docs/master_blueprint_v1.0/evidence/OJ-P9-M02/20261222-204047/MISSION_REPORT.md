# Mission Report - OJ-P9-M02

**Mission ID:** `OJ-P9-M02`
**Title:** Runtime status publisher & honest UNKNOWN reporting
**Phase:** Phase 9
**Status:** **DONE**
**Priority:** High
**Date/time:** 2026-12-22 20:40:47 (local)
**Result:** **PASS**

## 1. Objective

Komponentlar real holatini yagona status registry'ga yozadigan publisher joriy etish va doctor/GUI'da `UNKNOWN`ni to'g'ri ko'rsatish.

## 2. Pre-flight

- Repository: branch `main`, HEAD `debe666`; baseline dirty tree: 700 porcelain (338 modified, 362 untracked, 0 staged; 1 ta untracked `docs/master_blueprint_v1.0/` papkasi).
- Dependencies: `OJ-P9-M01` DONE (approval/plan-hash/permission boundary). Phase 9 oldingi mission yopilgan.
- Mavjud `observability/runtime_status.py` (Mission 7H read-only transport) va `observability/snapshot.py` o'qildi; ular o'zgartirilmadi va import qilinmadi.
- Live before: doctor 81 check - 16 ok, 62 warn, 3 info, 0 fail; status registry mavjud emas, verifier'lar `UNKNOWN`.
- Live status papkasida eski `status/browser_automation.json` va `status/computer_intelligence.json` bor edi (backup qilindi, keyin hash o'zgarmadi).
- Live services: Ollama PID 21076 (`/api/ps` `{"models":[]}`), wake listener PID 28932/18128 (`--no-keep-awake`, `STANDBY/listening`). API/GUI probe uchun vaqtincha ishga tushirildi va yakunda to'xtatildi.

## 3. Implementation

1. Yangi `src/openjarvis/observability/status_registry.py`:
   - States: `READY`, `STANDBY`, `DEGRADED`, `FAILED`, `UNKNOWN`.
   - Canonical components: `api`, `ollama`, `gui`, `wake`, `memory`, `browser`, `vision`.
   - `ComponentStatus {name, state, reason, updated_at, ttl, details, stale}`.
   - Atomik per-component JSON: `<OPENJARVIS_HOME>/status/registry/<name>.json`; `DEFAULT_TTL=120`, `HEARTBEAT_TTL=30`.
   - TTL expiry -> `UNKNOWN` (`stale: ...`); malformed, oversized (>32 KiB), future timestamp, schema/name mismatch -> `UNKNOWN` (fail closed).
   - Reason/details `redact_text` bilan sanitized va bounded; secret detail key'lari tashlanadi; yozuv I/O failure publish'da swallowed/None.
   - Feature flag `OPENJARVIS_STATUS_PUBLISHER=0/false/off/no/disabled/none` barcha yozuvlarni o'chiradi.
   - Probes: `probe_ollama` (loopback-only `/api/version`, timeout 0.8s), `probe_memory` (config enabled -> READY, disabled -> STANDBY), `probe_browser` (`browser_capability()` READY/STANDBY/DEGRADED), `probe_vision` (`ocr_languages`, 300s cache), `probe_wake` (`run/wake-session.json` + Windows PID alive tekshiruvi).
   - `refresh_runtime_status` 5s throttle va per-probe failure isolation; xato probe `UNKNOWN` evidence bo'ladi.
   - `status_snapshot`/`collect_statuses` read-only (directory yaratmaydi); `overall_state` conservative (FAILED > DEGRADED > UNKNOWN > READY/STANDBY; UNKNOWN bo'lsa overall UNKNOWN).
2. `src/openjarvis/server/routes.py` - `GET /v1/status` (`source=gui`, `refresh`):
   - Har so'rov `api` READY heartbeat yozadi; `?source=gui` `gui` READY heartbeat yozadi (30s TTL).
   - Throttled `refresh_runtime_status`; snapshot qaytaradi `{schema_version, generated_at, publisher_enabled, overall, summary, components}`.
   - Snapshot xatosida 500 emas: 200 honest `overall:"UNKNOWN"`, `components:[]`, `error:"status_snapshot_unavailable"`.
3. `src/openjarvis/cli/doctor_cmd.py`:
   - `_runtime_status_evidence` verifier rows details'iga fresh registry evidence qo'shadi (message/state o'zgarmaydi).
   - `_check_status_registry` har komponent uchun `Status: <name>` qator (`READY->ok`, `FAILED->fail`, qolgani `warn`); `_run_all_checks` oxirida qo'shiladi; doctor read-only.
4. `frontend/src/components/Chat/SystemPanel.tsx`:
   - `/v1/status?source=gui` fetch (3s polling); Components bo'limida overall + 7 qator state/reason badge; `componentStateColor` helper.
5. Yangi testlar:
   - `tests/observability/test_status_registry.py` - publish/read, validation, TTL, stale, malformed/oversized, redaction, flag, overall aggregation, refresh throttle/failure isolation, probes.
   - `tests/server/test_status_routes.py` - components/overall, GUI heartbeat, disabled flag, snapshot failure 200 UNKNOWN.
   - `tests/cli/test_doctor_status.py` - state mapping, stale UNKNOWN, disabled flag, verifier evidence, doctor JSON read-only.

## 4. Verification

| Tekshiruv | Natija |
|---|---|
| `pytest tests/observability/test_status_registry.py tests/server/test_status_routes.py tests/cli/test_doctor_status.py -q` | **27 passed** (14.53 s) |
| `pytest tests/observability tests/cli/test_doctor_cmd.py tests/cli/test_doctor_labels.py tests/cli/test_doctor_verification.py tests/cli/test_doctor_verifier_health.py tests/cli/test_doctor_status.py tests/server/test_status_routes.py tests/server/test_api_routes.py -q` | **224 passed** (33.34 s) |
| `pytest tests/server/test_routes.py -q` | **97 passed** (18.08 s) |
| `ruff check` changed files (pre-existing `doctor_cmd.py:467` E501 mustasno) | **All checks passed!** |
| `py_compile` changed python files | rc 0 |
| Frontend `tsc --noEmit -p tsconfig.json` | rc 0 |
| Live API probe (PID 5340, port 8000) | `/v1/status` overall `UNKNOWN` (api/ollama/memory/vision READY, wake/browser STANDBY, gui UNKNOWN); `/v1/status?source=gui` overall `READY` (7 fresh) |
| Stale TTL live simulation (isolated home) | publish READY ttl=0.2s; 0.35s keyin `UNKNOWN` (`stale: ...`, `stale=true`) |
| Live doctor after stale | 81 check: 20 ok, 58 warn, 3 info, 0 fail; `Status: api`/`gui` `UNKNOWN - stale ... ttl 30s`; ollama/memory/vision READY; wake/browser STANDBY |
| Live doctor fresh | 81 check: 22 ok, 56 warn, 3 info, 0 fail; 5 status READY (ok), 2 STANDBY (warn) |
| GUI Playwright probe (Vite PID 28044, port 5173) | Components bo'limi 7 qator, overall READY; 0 console error, 0 page error, 0 failed request; `gui_status_panel.png` |
| Eski status fayllari | `browser_automation.json` va `computer_intelligence.json` SHA-256 before/after bir xil |
| Model routing/voice/wake | Config o'zgartirilmadi; `/api/ps` `{"models":[]}`; wake `STANDBY/listening`, `--no-keep-awake` |

## 5. Files changed by this mission

Source/frontend/tests:
- `src/openjarvis/observability/status_registry.py` (yangi)
- `src/openjarvis/server/routes.py`
- `src/openjarvis/cli/doctor_cmd.py`
- `frontend/src/components/Chat/SystemPanel.tsx`
- `tests/observability/test_status_registry.py` (yangi)
- `tests/server/test_status_routes.py` (yangi)
- `tests/cli/test_doctor_status.py` (yangi)

Docs/evidence:
- `docs/master_blueprint_v1.0/evidence/OJ-P9-M02/20261222-204047/*`
- `docs/master_blueprint_v1.0/OPENJARVIS_MISSION_TRACKER.md`
- `docs/master_blueprint_v1.0/OPENJARVIS_CURRENT_STATE.md`
- `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_CHANGELOG.md`
- `docs/master_blueprint_v1.0/OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`
- `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf`

Unrelated dirty files, live config, model routing, voice/wake/startup sozlamalari o'zgartirilmadi. Destructive Git buyruqlari ishlatilmadi.

## 6. Risks / rollback

- Live probe API/GUI vaqtincha ishga tushirildi; yakunda to'xtatildi (8000/5173 yopiq). Live registry'da api/gui fayllari qoldi, ular 30s TTL bilan `UNKNOWN` (stale) bo'ladi - bu kutilgan honest xatti-harakat.
- Status qiymatlari request/probe-driven; alohida monitoring serveri yo'q (scope bo'yicha). GUI yopilganda `gui` heartbeat TTL bilan `UNKNOWN`ga aylanadi.
- Rollback: `OPENJARVIS_STATUS_PUBLISHER=0` bilan publisher'ni darhol o'chirish va doctor status qatorlarini olib tashlash; yoki mission diff'ini qaytarish. Yangi `status/registry/` fayllarini o'chirish xavfsiz; eski status fayllari backup manifest bilan tasdiqlangan holda tegilmagan.
- Evidence backup: `C:/Users/i7/AppData/Local/Temp/opencode/oj_status_backup_20261222-204047`.
