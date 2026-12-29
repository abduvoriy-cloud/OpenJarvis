# OJ-P27-M02 — B1 + limited B2 implementation and B7 verification report

- **Mission:** OJ-P27 — Commercial Foundation Hardening (approved implementation slice B1 + limited B2, then B7 verification)
- **Date (UTC):** 2026-12-27
- **Branch / HEAD:** `main` at `ac90c996` (OJ-P27-M01 inspection evidence)
- **Working tree state:** B1/B2 source and test edits are **uncommitted** (owner approval required before commit/push). No commit or push was performed by the agent.
- **Evidence root:** `docs/master_blueprint_v1.0/evidence/OJ-P27-M02/20261227-133506/`
- **Scope:** B1 (API/error sanitization) + limited B2 (input validation/bounds, request body-size limit, sanitized 422 responses, HTTP ingress rate limiting).
- **Not in scope / not approved:** B3 credential migration, B4 licensing/attribution, B5 distribution/update hardening, B6 privacy/telemetry, changing model fallback behavior, deleting or altering placeholder endpoints, and changing model routing, voice, microphone, wake, or startup settings.

## 1. Summary

B1 and the limited B2 slice were implemented and verified. Raw exception/internal data is no longer echoed in SSE error events or JSON error payloads in the approved route surface; safe server-side diagnostic logging is preserved. Limited B2 adds environment-only ingress guards (body size limit and per-client-IP token-bucket rate limiting) and bounded request validation with sanitized 422 responses.

The overall OJ-P27 release gate is **not** closed by this slice: B3–B6 remain open and require explicit owner approval (legal review is required for licensing/attribution). Therefore the commercial release readiness verdict remains **NOT RELEASE-READY**; this report records verification of B1 + limited B2 only.

## 2. B1 — API/error sanitization

### 2.1 Shared helpers (new `src/openjarvis/server/error_utils.py`)

- `client_error_message(status_code)` returns static, credential-free messages per HTTP status (unknown 5xx -> `Internal server error.`).
- `log_server_exception(context, exc)` logs the full exception with traceback server-side.
- `internal_error_detail(status_code, exc, *, context, message=None)` logs the full exception and returns either an explicit safe message or the static status message.
- `safe_validation_message(value, *, max_length=300)` converts `BaseException` values via `str()`, then passes the text through `redact_text` (credential redaction + length bound), falling back to `Invalid request.`.
- Constants: `GENERIC_INTERNAL_ERROR`, `GENERIC_STREAM_ERROR`, `GENERIC_RESEARCH_ERROR`, `GENERIC_AGENT_STREAM_ERROR`.

### 2.2 Sanitized paths

| Area | File | Client behavior |
|---|---|---|
| Chat/agent SSE + JSON errors | `routes.py` | `event: error` payload uses static generic message; streamed error text uses generic message; Ollama pull/delete and cloud reload errors sanitized; project slug rejection uses a static validation message (server-side warning retained). |
| Stream bridge | `stream_bridge.py` | Error chunks use `The request failed. Check the server logs for details.` instead of raw `error_str`; context-length guidance preserved. |
| Research SSE | `research_router.py` | Setup failure and worker crash emit `Research failed. Check the server logs for details.`; `done` event shape preserved. |
| Agent manager | `agent_manager_routes.py` | Agent stream failure emits generic agent-stream message; raw exception not exposed. |
| API routes | `api_routes.py` | Trace list/get, telemetry stats/energy, memory store generic failures sanitized. Curated `MemoryBackendUnavailable` hint preserved (existing contract). |
| Connectors | `connectors_router.py` | Connect/disconnect/sync error payloads sanitized; OAuth callback `error` parameter HTML-escaped; token-exchange failure uses static text; sync checkpoint raw exception translated via `_translate_sync_error` before exposure; connector-provided `status.error` and `bg.get("error")` remain curated contract. |
| Digest routes | `digest_routes.py` | Generate and schedule-save failures use static messages. |
| HUD routes | `hud_routes.py` | Voice-save, wake-start, wake-command failures use static messages. |

### 2.3 Intentionally unchanged

- `live_status_routes.py` local live-status diagnostics (hardware/VRAM/voice/audio/wake probe details) intentionally remain unchanged; they are a curated local diagnostics surface, not raw route exception echoes.
- Speech `last_error`, `_translate_sync_error` known mappings, connector validation details (curated `ValueError` paths), OAuth headings, and memory backend hint kept as existing contracts.
- Raw `MemoryBackendUnavailable` message in `api_routes.py` (503 and memory status `detail`) is a curated, actionable contract message.

### 2.4 Known out-of-scope residual

- `src/openjarvis/server/channel_bridge.py` (lines ~484 and ~491) still places raw `str(exc)` / `type(exc).__name__` into a failure reason. This module was outside the approved B1 change set and is documented here for a follow-up owner decision.

## 3. Limited B2 — validation, body limit, 422 sanitization, HTTP rate limiting

### 3.1 Request validation and bounds (`models.py`)

| Field | Bounds |
|---|---|
| `ChatMessage.role` | required, 1–32 chars |
| `ChatMessage.content` | max 200,000 chars |
| `ChatMessage.name` | max 256 chars |
| `ChatMessage.tool_calls` | max 128 items |
| `ChatMessage.tool_call_id` | max 128 chars |
| `ChatCompletionRequest.model` | required, max 200 chars (fallback behavior unchanged) |
| `ChatCompletionRequest.messages` | max 200 items |
| `ChatCompletionRequest.temperature` | 0.0–2.0 |
| `ChatCompletionRequest.max_tokens` | 1–100,000 |
| `ChatCompletionRequest.tools` | max 128 items |
| `ChatCompletionRequest.project` | max 64 chars |
| `ChatCompletionRequest.user_id` | max 256 chars |

### 3.2 Ingress guards (new `src/openjarvis/server/request_guards.py`)

Environment-only settings (no config-file edits):

| Environment variable | Default |
|---|---|
| `OPENJARVIS_MAX_REQUEST_BODY_BYTES` | `33554432` (32 MiB) |
| `OPENJARVIS_HTTP_RATE_LIMIT_ENABLED` | `true` |
| `OPENJARVIS_HTTP_RATE_LIMIT_RPM` | `600` |
| `OPENJARVIS_HTTP_RATE_LIMIT_BURST` | `120` |

- `RequestSizeLimitMiddleware`: rejects oversized declared `Content-Length` and oversized chunked bodies with sanitized 413 `{"detail": "Request body too large."}`; buffers up to `limit + 1` bytes and replays the body so multipart/streaming handlers keep working; WebSocket bypass.
- `HttpRateLimitMiddleware`: per-client-IP token bucket, sanitized 429 `{"detail": "Too many requests. Please try again later."}` with `Retry-After`; exemptions `/health`, `/v1/health`, `/api/health`, and `OPTIONS`; bounded bucket eviction (`max_buckets=4096`); WebSocket bypass.
- Middleware order (Starlette add/reverse order): **CORS → RateLimit → BodyLimit → Auth → Timezone → SecurityHeaders → app**.

### 3.3 Sanitized 422 handler (`app.py`)

`RequestValidationError` responses return `{"detail": [{"type", "loc", "msg"}]}` only — `input`, `ctx`, and `url` are stripped; `msg`, `type`, and string `loc` parts pass through `safe_validation_message` (redaction + length bound).

## 4. Changed files

### Source (all under `src/openjarvis/server/`)

- New: `error_utils.py`, `request_guards.py`
- Modified: `app.py`, `models.py`, `routes.py`, `stream_bridge.py`, `research_router.py`, `agent_manager_routes.py`, `api_routes.py`, `connectors_router.py`, `digest_routes.py`, `hud_routes.py`

### Tests

- New: `tests/server/test_error_utils.py`, `tests/server/test_request_guards.py`
- Modified: `tests/server/test_model_management.py`, `tests/server/test_api_routes.py`, `tests/server/test_speech_routes.py`, `tests/server/test_websocket.py`, `tests/server/test_connectors_router.py`, `tests/server/test_research_planner.py`, `tests/server/test_agent_manager_routes.py`, `tests/server/test_digest_routes.py`, `tests/server/test_hud_routes.py`, `tests/server/test_stream_audio_metadata.py`, `tests/server/test_stream_bridge.py`, `tests/connectors/test_connectors_router_oauth.py`

### Deliberately untouched

- Live config `~/.openjarvis/config.toml` (SHA-256 unchanged, see §5).
- Pre-existing dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` (not modified by this work).
- No frontend source files changed; frontend SSE contract (`event: error` with `data.error.message`) is preserved.

## 5. Verification evidence

### 5.1 Test runs

| Check | Command | Result |
|---|---|---|
| New request guard tests | `.venv\\Scripts\\python.exe -X utf8 -m pytest -q tests/server/test_request_guards.py` | **40 passed** |
| New error helper tests | `.venv\\Scripts\\python.exe -X utf8 -m pytest -q tests/server/test_error_utils.py` | **10 passed** (covered in focused runs below) |
| Focused B1/B2 tests | `pytest -q tests/server/test_error_utils.py tests/connectors/test_connectors_router_oauth.py tests/server/test_stream_bridge.py tests/server/test_stream_audio_metadata.py tests/server/test_digest_routes.py tests/server/test_hud_routes.py tests/server/test_research_planner.py` | 96 passed after fixing one length-bound assertion (now 97 with added exception-instance test), 0 failed |
| Focused server/security/connectors | `.venv\\Scripts\\python.exe -X utf8 -m pytest -q tests/server tests/security tests/connectors` | **2440 passed, 48 skipped, 5 deselected** in 396.29 s |
| Frontend suite | `npm test` (vitest run) in `frontend/` | **29 test files / 168 tests passed** in 16.04 s; `npm run build` intentionally not run to avoid touching pre-existing dirty `frontend/tsconfig.tsbuildinfo` |
| Full backend suite | `.venv\\Scripts\\python.exe -X utf8 -m pytest -q tests` | **16283 passed, 210 skipped, 42 deselected, 1 failed** in 2646.73 s (44:06). The single failure was `tests/tools/test_desktop_live.py::TestLivePointerReadback::test_cursor_position_and_same_point_move_verify` (live pointer read-back shared with the real desktop session); the same test passed on immediate isolated rerun (`1 passed` in 4.85 s). |
| Python syntax compile | `py_compile` on modified source/test files | Passed |

Notes:
- Existing API rate-limiter tests (`tests/security/test_rate_limiter.py`, `tests/server/test_api_routes.py`) remain untouched and pass.
- The subset run deselects 5 tests and the full suite deselects 42 tests from the repository's default pytest configuration; these are pre-existing markers, not tests deselected by this change.
- The full-suite failure is in a live pointer test that depends on the shared desktop cursor; it is unrelated to B1/B2 and passed when re-run alone. No source files in `tests/tools/test_desktop_live.py` or the desktop tools were modified by this work.

### 5.2 Integrity and safety checks

| Check | Result |
|---|---|
| Live config SHA-256 | `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` (3,358 bytes) unchanged before/after |
| Routing invariants | Unchanged: `qwen3.5:4b` blueprint main CPU-only; `qwen3.5:2b` fast lane default OFF; `qwen3.5:9b` explicit-only; offload 25/0/20 |
| Config/credentials/user data | No config-file edits; no credential reads or changes; no user-data changes |
| Git | HEAD unchanged at `ac90c996`; no commit or push performed; pre-existing `frontend/tsconfig.tsbuildinfo` and `uploads/` untouched |

## 6. Residual risks and pending approvals

1. **B3 — Credential protection / migration:** not approved or implemented (encrypted credential store, keyring integration, migration/rollback).
2. **B4 — Licensing / attribution:** not approved or implemented; legal review required for copyleft/upstream/trademark questions and unknown licenses.
3. **B5 — Distribution / update security:** not approved or implemented; production code-signing certificate/SignPath thumbprint, macOS notarization, public PKI remain owner/external.
4. **B6 — Privacy / analytics:** not approved or implemented; telemetry behavior changes deferred.
5. **`channel_bridge.py` residual:** raw exception text/type still present in a failure reason outside the approved B1 scope.
6. **`live_status_routes.py` diagnostics:** intentionally unchanged curated local diagnostics; any future hardening requires an explicit owner decision because it is a diagnostic contract.
7. **Frontend production build:** not re-run in this slice to avoid touching the pre-existing dirty `frontend/tsconfig.tsbuildinfo`; `npm test` passed. A clean build check should be run when the dirty build-info file is handled by the owner.
8. **Real-world / installer acceptance:** not re-run for B1/B2 (no installer, signing, packaging, or live-config changes); server behavior was verified through the test suite and TestClient-based route/middleware tests.

## 7. B7 verdict

- **B1:** implemented and verified; approved raw-error leak paths sanitized; server-side diagnostics preserved; regression tests added and passing.
- **Limited B2:** implemented and verified; validation bounds, body-size limit, sanitized 422 responses, and HTTP ingress rate limiting are in place with env-only controls and passing tests.
- **B7 verification status:** **COMPLETE for B1 + limited B2**: focused/new tests, server/security/connectors subset, full backend suite, and frontend suite were run; the only full-suite failure is an environment-sensitive live desktop pointer test that passed on isolated rerun. No commit or push was performed.
- **Overall OJ-P27 commercial release status:** **NOT RELEASE-READY** — B3–B6 and external owner items remain open; this slice must not be interpreted as full commercial readiness.
