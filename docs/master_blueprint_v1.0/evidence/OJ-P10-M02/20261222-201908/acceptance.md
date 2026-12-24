# Acceptance — OJ-P10-M02

**Mission:** `OJ-P10-M02` — Session API repair & canonical session-store parity
**Phase:** Phase 10 · **Status:** DONE · **Priority:** Critical
**Timestamp:** 2026-12-22 · `20261222-201908`
**Result:** **PASS**

| Acceptance criterion | Natija | Dalil |
|---|---|---|
| `GET /v1/sessions` error'siz muvaffaqiyatli ro'yxat qaytaradi | PASS — 200 `{"sessions":[]}` (live); bo'sh store, mavjud session va create/list roundtrip testlari | `probe.json` → `after.get_sessions`; `tests/server/test_api_routes.py::TestSessionRoutes` |
| Mavjud session `GET /v1/sessions/{id}` 200 | PASS — canonical store'dan seed qilingan session GET 200, messages/identity/to_dict to'g'ri | `test_canonical_session_roundtrip` |
| Yo'q session 404 | PASS — live 404 `{"detail":"Session not found"}`; testda ham 404 | `probe.json`; `test_missing_session_returns_404`; `test_create_get_delete_roundtrip` |
| Backend xatosi 500'da yashirilmaydi | PASS — `list_sessions` xatosi HTTP 500, `detail={"code":"session_store_error","message":"..."}`; 200 ichida `error` yo'q | `test_list_sessions_surfaces_backend_errors` |
| Canonical store yagona import | PASS — `api_routes.py` da `openjarvis.sessions.store` 0 marta; `openjarvis.sessions.session` import qilinadi; static + runtime import check | `probe.json` → `implementation`; `test_routes_use_canonical_store_import` |
| Barcha yangi va mavjud server testlari 0 failed | PASS — targeted 60 passed; regression subset (tests/server + tests/sessions + tests/cli/test_serve_channel_wiring.py) 710 passed | `test-output.txt` |
| Live probe oldin/keyin dalili | PASS — before 200 with error + 500; after 200 `{"sessions":[]}` + 404; API restartdan keyin | `probe.json`; `commands.log` |
| Qo'shimcha: create/delete contract | PASS — `POST /v1/sessions` va `DELETE /v1/sessions/{id}` roundtrip testlari | `test_create_get_delete_roundtrip` |
| Security/safety | PASS — stack trace chiqmaydi; testlar tmp_path store'da; live read-only probe `sessions.db` yaratmadi; config/routing/voice invariantlari o'zgarmadi | `probe.json` → `live_home_sessions_db` |

**Xulosa:** mission acceptance gate'i PASS. `OJ-P10-M02` DONE.
