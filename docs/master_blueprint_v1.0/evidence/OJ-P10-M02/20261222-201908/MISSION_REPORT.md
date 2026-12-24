# Mission Report — OJ-P10-M02

**Mission ID:** `OJ-P10-M02`
**Title:** Session API repair & canonical session-store parity
**Phase:** Phase 10
**Status:** **DONE**
**Priority:** Critical
**Date/time:** 2026-12-22 20:19:08 (local)
**Result:** **PASS**

## 1. Objective

`/v1/sessions` va `/v1/sessions/{id}` route'larini canonical `SessionStore` bilan ulash va xato yashirilishini bartaraf etish.

## 2. Pre-flight

- Repository: branch `main`, HEAD `debe666`; baseline dirty tree: 698 porcelain (336 modified, 362 untracked, 0 staged).
- Dependencies: `OJ-P10-M01` DONE; `OJ-P0-M03` DONE (backup/restore rehearsal PASS, evidence `evidence/OJ-P0-M03/20261222-200531/`).
- Live before probe:
  - `GET /v1/sessions` → 200 `{"sessions":[],"error":"No module named 'openjarvis.sessions.store'"}`.
  - `GET /v1/sessions/__probe_nonexistent__` → 500.
- Canonical store: `src/openjarvis/sessions/session.py` `SessionStore` (`get`/`delete`/`to_dict` yo'q edi; `list_sessions` mavjud edi).
- Frontend `/v1/sessions` iste'molchisi topilmadi (GUI session smoke not applicable).
- Live services: API `127.0.0.1:8000` (PIDs 27168/13844/23732), GUI 5173, Ollama 11434, wake listener running.

## 3. Implementation

1. Canonical `SessionStore` (`src/openjarvis/sessions/session.py`):
   - `Session.to_dict()` — public API representation (`session_id`, `user_id`, `display_name`, `channel_ids`, `messages`, `created_at`, `last_activity`, `metadata`).
   - `SessionStore.get(session_id)` — session + messages yoki `None`.
   - `SessionStore.delete(session_id)` — session va messages o'chirish, mavjud bo'lmasa `False`.
   - `SessionStore.list_sessions(..., include_messages=False)` — ixtiyoriy messages bilan ro'yxat.
2. Routes (`src/openjarvis/server/api_routes.py`):
   - `GET /v1/sessions` canonical store `list_sessions(limit=..., include_messages=True)`; DB fayli mavjud bo'lmasa `{"sessions": []}` (read-only listing DB yaratmaydi).
   - `POST /v1/sessions` (`user_id`, `channel`, `channel_user_id`, `display_name`) — canonical `get_or_create` orqali create/resume.
   - `GET /v1/sessions/{session_id}` — canonical `get`; yo'q bo'lsa 404 `Session not found`.
   - `DELETE /v1/sessions/{session_id}` — canonical `delete`; yo'q bo'lsa 404.
   - Backend xatolari 500 structured `{"detail":{"code":"session_store_error","message":...}}`; stack trace chiqmaydi; xato 200 ichida yashirilmaydi.
   - Store har requestda konfiguratsiyadagi `sessions.db_path` asosida ochiladi va `finally` da yopiladi.
   - `openjarvis.sessions.store` importi butunlay olib tashlandi.
3. Tests:
   - `tests/server/test_api_routes.py::TestSessionRoutes` — empty store error'siz; canonical store roundtrip (list + get); missing 404; create/get/delete roundtrip; backend error 500 structured; canonical import static check.
   - `tests/sessions/test_session.py` — `get` messages bilan/None; `list_sessions(include_messages=True)`; `delete` va messages cleanup; `to_dict` shakli.

## 4. Verification

| Tekshiruv | Natija |
|---|---|
| `pytest tests/server/test_api_routes.py tests/sessions -q` | **60 passed** (2 warnings) |
| `pytest tests/server tests/sessions tests/cli/test_serve_channel_wiring.py -q` | **710 passed** (842 warnings, 105.10 s) |
| `ruff check` changed python files | **All checks passed!** |
| `py_compile` changed python files | rc 0 |
| Live API restart | old PIDs 27168/13844/23732 stopped; new PIDs 27572/26888/27524; `/health` ok; `/v1/info` `qwen3.5:4b` / `jarvis` / `ollama` |
| Live after probe | `GET /v1/sessions` → 200 `{"sessions":[]}`; `GET /v1/sessions/__probe_nonexistent__` → 404 `{"detail":"Session not found"}` |
| Live home unchanged | `C:/Users/i7/.openjarvis/sessions.db` before=False after=False; config untouched |
| Ollama invariant | `/api/ps` → `{"models":[]}` (no model loaded; 4B default config intact) |
| Wake listener | still running (PID 28932/18128, `wake assist --no-keep-awake`) |

## 5. Files changed by this mission

Source/tests:
- `src/openjarvis/sessions/session.py`
- `src/openjarvis/server/api_routes.py`
- `tests/server/test_api_routes.py`
- `tests/sessions/test_session.py`

Docs/evidence:
- `docs/master_blueprint_v1.0/evidence/OJ-P10-M02/20261222-201908/*`
- `docs/master_blueprint_v1.0/OPENJARVIS_MISSION_TRACKER.md`
- `docs/master_blueprint_v1.0/OPENJARVIS_CURRENT_STATE.md`
- `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_CHANGELOG.md`
- `docs/master_blueprint_v1.0/OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`
- `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf`

Unrelated dirty files, live config, model routing, voice/wake/startup sozlamalari o'zgartirilmadi. Destructive Git buyruqlari ishlatilmadi.

## 6. Risks / rollback

- Route javob sxemasi avval real session qaytarmagan; yangi `to_dict` sxemasi hujjatlashtirilgan va canonical store bilan bir xil.
- Live API restart qilindi; API boshqa invariantlar (`/health`, `/v1/info`, `/api/ps`, wake) qayta tekshirildi.
- Rollback: mission diff'ini qaytarish (`sessions/session.py`, `api_routes.py`, testlar) va API'ni oldingi kod bilan restart qilish; `sessions.db` ga migratsiya qilinmadi, live DB yaratilmadi.

## 7. Keyingi mission

Keyingi dependency-ready mission: **`OJ-P9-M02`** — Runtime status publisher & honest UNKNOWN reporting (prerequisite `OJ-P9-M01` DONE).
