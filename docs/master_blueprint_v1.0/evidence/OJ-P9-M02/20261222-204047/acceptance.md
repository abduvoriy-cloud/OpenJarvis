# Acceptance - OJ-P9-M02

**Mission:** `OJ-P9-M02` - Runtime status publisher & honest UNKNOWN reporting
**Phase:** Phase 9 · **Status:** DONE · **Priority:** High
**Timestamp:** 2026-12-22 · `20261222-204047`
**Result:** **PASS**

| Acceptance criterion | Natija | Dalil |
|---|---|---|
| Har asosiy komponent real holatni yozadi | PASS - `api`, `ollama`, `gui`, `wake`, `memory`, `browser`, `vision` uchun alohida atomik JSON yoziladi; `api`/`gui` heartbeat, qolganlari real probe | `status_probe_1.json`; `status_probe_gui.json`; `status_registry_manifest_after.json`; `tests/observability/test_status_registry.py` |
| Verifier `UNKNOWN` o'rniga dalil bo'lsa `READY/DEGRADED/FAILED` | PASS - doctor verifier details'iga fresh registry evidence qo'shiladi; real status qatorlari READY/STANDBY/FAILED ni to'g'ri aks ettiradi; `UNKNOWN` faqat dalil yo'q/stale bo'lganda | `doctor_after_fresh.json`; `test_verifier_rows_include_status_registry_evidence`; `test_status_rows_reflect_published_states` |
| Stale status `UNKNOWN` | PASS - TTL 30s heartbeat va 120s probe; 36s o'tgach `api`/`gui` `UNKNOWN - stale...`; isolated TTL probe READY -> UNKNOWN (`stale=true`) | `doctor_after.json`; `stale_ttl_probe.json`; `test_ttl_expiry_reports_unknown_stale` |
| Doctor 0 FAIL | PASS - fresh live doctor 81 check: 22 ok, 56 warn, 3 info, 0 fail; `Status:` 7 qator (5 ok, 2 STANDBY warn) | `doctor_after_fresh.json`; `doctor_before.json` (0 fail) |
| GUI'da holat ko'rinadi | PASS - Components bo'limi overall + 7 qator state/reason bilan; 0 console error, 0 page error, 0 failed request | `gui_probe.json`; `gui_status_panel.png` |
| Testlar 0 failed | PASS - targeted 27 passed; regression 224 passed; server routes 97 passed; `ruff` changed files toza (pre-existing doctor E501 bundan mustasno); `py_compile` rc 0; frontend `tsc` rc 0 | `test-output-targeted.txt`; `test-output-regression.txt`; `test-output-server-routes.txt`; `ruff.txt`; `tsc.txt` |
| Feature flag bilan o'chirish/rollback | PASS - `OPENJARVIS_STATUS_PUBLISHER=0` barcha yozuv va doctor status qatorlarini o'chiradi; eski `status/browser_automation.json` va `status/computer_intelligence.json` SHA-256 o'zgarmadi | `test_publisher_flag_disables_writes`; `test_status_rows_omitted_when_publisher_disabled`; `status_backup_manifest.json`; `status_registry_manifest_after.json` |
| Honest `UNKNOWN` overall | PASS - gui heartbeat'siz overall `UNKNOWN`; `?source=gui` bilan barcha 7 fresh bo'lganda overall `READY`; snapshot exception 500 emas, 200 honest `UNKNOWN` | `status_probe_1.json`; `status_probe_gui.json`; `test_status_snapshot_failure_returns_unknown_not_500` |
| Security/safety | PASS - reason/details `redact_text` bilan sanitized, secret detail key'lari tashlanadi, fayl hajmi/TTL/name validatsiyasi; read-only snapshot/doctor directory yaratmaydi; probe failure isolation | `test_reasons_and_details_are_sanitized`; `test_malformed_and_oversized_records_fail_closed`; `test_missing_record_is_unknown_and_read_is_read_only`; `test_probe_failure_is_isolated_and_published_as_unknown` |

**Xulosa:** mission acceptance gate'i PASS. `OJ-P9-M02` DONE.
