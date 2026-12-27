# OJ-P27-M01 — Security findings (API and error security)

- **Date (UTC):** 2026-12-27
- **Method:** read-only code inspection of `src/openjarvis/server/`, `src/openjarvis/security/`,
  `frontend/src-tauri/`; no runtime penetration test, no exploit attempts against the live server,
  no code changes.
- **Status:** findings only; none fixed yet. Severity is a working triage label, not a formal CVSS score.
- **Related reports:** `credential_protection_assessment.md`, `privacy_analytics_assessment.md`,
  `distribution_readiness_assessment.md`, `remaining_blockers.md`.

## 1. Findings table

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| SF-01 | High | **SSE chat error path leaks raw exception text to clients** in both the content chunk and the `event: error` JSON payload (and the legacy/generation SSE path). Internal errors, filesystem paths, upstream URLs, or upstream-provider error bodies could be disclosed to any client that can reach the API. | `src/openjarvis/server/routes.py:1019–1036` (`content=f"Sorry, an error occurred: {exc}"`, `{"error": {"message": str(exc), ...}}`), `routes.py:1356–1373` (`Error during generation: {exc}`, `str(exc)`). |
| SF-02 | High | **JSON route error responses echo raw exception text** via `HTTPException(detail=str(exc))` / `{"message": str(exc)}` in agent-manager and cloud-switch routes. No global exception handler or error sanitizer was found. | `src/openjarvis/server/agent_manager_routes.py:1992, 2395, 2486, 2522` (and similar `detail=str(exc)` uses); `routes.py:1613` `{"status": "error", "message": str(exc)}`. |
| SF-03 | Medium | **API contract inconsistencies / thin request validation.** `POST /v1/chat/completions` requires `model: str` (`routes.py:259`) while the WebSocket path falls back to the configured default model; `temperature`/`max_tokens` and message content have no explicit bounds (`server/models.py:27–28`); no request-body size limit or custom `RequestValidationError` handler was found, so FastAPI/Pydantic default 422 responses may echo submitted input values. | `routes.py:259`; `server/models.py:27–28`; grep for `Content-Length`/body limit/`RequestValidationError` returned no matches in `server/`. |
| SF-04 | Medium | **Placeholder / hardcoded endpoints remain in the public API surface**: `/v1/skills` POST/DELETE and `/v1/optimize/runs` are placeholders returning not-implemented style responses; `/v1/feedback/stats` returns hardcoded data. These can mislead clients and integrations and are an API-contract risk. | Prior P26 references and current `server/routes.py` inspection (routes present; no full live re-test in P27). |
| SF-05 | Medium | **No HTTP ingress rate limiting on the API routes.** A `RateLimiter` primitive exists (`security/rate_limiter.py`, default 60 req/min) and is wired into agent/tool/webhook execution via `app.state.rate_limiter` (`app.py:257–273,346`), but no rate-limit middleware applies to `/v1/chat/completions` or other HTTP endpoints (`routes.py` has no rate-limit check). A local process or any LAN client (when exposed with a key) can issue unbounded requests. | `security/rate_limiter.py:14–17,63–98`; `security/__init__.py:108`; `app.py:257–273,346`; no matches in `routes.py`. |
| SF-06 | Medium | **Auth is opt-in (key set) and loopback is trusted by default.** `AuthMiddleware` is only added when `OPENJARVIS_API_KEY` is non-empty (`app.py:598–604`); on loopback the API is unauthenticated by design. Non-loopback binds safely refuse without a key (`enforce_bind_safety`), which is good, but any local process/user on the same machine can call the API. Browser CORS defaults are restricted to localhost/Vite and Tauri origins and literal `*` is rejected with credentials enabled (good). | `auth_middleware.py:30–58,131–152`; `app.py:296–317,598–604,610–616`. |
| SF-07 | Low | **Desktop webview CSP is broad for network egress**: `connect-src 'self' http: https: ws: wss:` and `script-src 'self' 'unsafe-inline'`, `style-src 'self' 'unsafe-inline'`. Broad `connect-src` permits exfiltration to any host if script injection ever occurs; inline allowances weaken CSP. | `frontend/src-tauri/tauri.conf.json:25–27`. |
| SF-08 | Low | **`/health` is unauthenticated** and `/metrics`, `/openapi.json`, `/docs`, `/redoc` are gated only when an API key is configured. This is intentional for the local single-user setup, but must be documented for exposed deployments. | `auth_middleware.py` route gating; P26 notes. |
| SF-09 | Info | **Strengths found:** constant-time Bearer key comparison (`_api_keys_match`, `auth_middleware.py:20`); bind-safety fail-closed for non-loopback (`auth_middleware.py:104–152`); security headers + CSP + `Permissions-Policy` middleware (`server/middleware.py:33+`); CORS wildcard-with-credentials refusal (`app.py:316–317`); redaction primitives in `observability/redaction.py`, `analytics/redaction.py`, `security/credential_stripper.py` with tests (`tests/observability/test_redaction.py`, `tests/security/test_credential_stripper.py`, `tests/analytics/test_redaction.py`). | source paths above |

## 2. Sensitive data exposure review

- Normal credential-store contents are not returned by the API routes inspected; credentials are
  injected server-side via `inject_credentials()` / `get_tool_credential()` in
  `core/credentials.py` and environment fallback.
- The main server-side disclosure risk identified in this pass is **SF-01/SF-02** (raw exception
  text forwarded to clients), which bypasses the existing redaction primitives because the raw
  `exc` string is formatted directly instead of passing through redaction/sanitization.
- The desktop `keyring` usage stores cloud inference credentials in the OS store
  (`frontend/src-tauri/src/lib.rs:2173–2294`), separate from the Python tool/channel credential store.
- **Not exhaustively verified in this pass:** every route's response fields, SSE tool-result payloads,
  trace/memory API outputs, OAuth callback parameters, or whether logs at all levels are redacted.
  The 2026-12-03 `JARVIS_SECURITY_ASSESSMENT.md` P0/P1 list was **not re-audited** in OJ-P27; its
  closure status remains unverified (see `remaining_blockers.md`).

## 3. Privacy and analytics (summary)

Detailed assessment: `privacy_analytics_assessment.md`.

- Built-in analytics endpoint is a bare-IP `sslip.io` hostname (`https://34.231.106.201.sslip.io`,
  `core/config.py`), and a public PostHog ingestion key (`phc_…`) is present in source as
  `DEFAULT_ANALYTICS_PROJECT_KEY` (value intentionally **not** reproduced in this report).
  `AnalyticsConfig.key` defaults empty and `resolved_key()` only pairs the built-in key with the
  built-in host.
- Analytics is **opt-in, default OFF** (`AnalyticsConfig.enabled=False`, `choice_recorded=False`),
  with a first-run consent prompt (`OptInModal.tsx`, `analytics-invitation.ts`) and
  `--analytics`/`--no-analytics`; `scripts/install/install.sh` defaults `ANALYTICS_ENABLED=0` and
  gates installer beacons on explicit consent (tests: `tests/install/test_analytics_consent.py`).
- Backend events pass redaction + structural allowlist (`analytics/redaction.py`,
  `analytics/events.py`); frontend `posthog-js` wrapper disables autocapture, pageviews and session
  recording and sets `person_profiles: 'never'`, `ip: false`, but does **not** apply backend
  property filters and the SDK may attach browser/page metadata including current URL
  (`docs/telemetry.md`).
- Receiving infrastructure can still observe connection IPs; 365-day retention is documented but
  enforced only on the receiving side; deleting `~/.openjarvis/anon_id` does not delete remote
  events. Leaderboard/Supabase opt-in is separate (display name + email) and disabled unless
  `VITE_SUPABASE_ANON_KEY` is set at build time; a default Supabase project URL is hardcoded in
  `frontend/src/lib/supabase.ts`.
- Minor: `frontend/src/lib/analytics.ts` hardcodes `APP_VERSION = '0.1.0'` while package/tauri
  version is `1.0.1`.

## 4. Recommended fixes (proposed; require explicit owner approval where noted)

| Finding | Proposed scoped fix | Approval needed? |
|---|---|---|
| SF-01, SF-02 | Sanitize all client-facing error payloads: log full exception server-side, return a stable generic message + correlation/error id. Add regression tests for SSE and JSON routes. | No special gate (standard fix), but request explicit approval per mission rule before code changes. |
| SF-03 | Define validation bounds (`temperature` 0–2, `max_tokens` positive bounded, message length limit), request-body size limit, sanitized validation error handler, and align HTTP model fallback with WS (owner decision on contract). | Yes for contract change semantics. |
| SF-04 | Either implement or explicitly gate/remove placeholder routes; decide feedback stats behavior. | Owner product decision. |
| SF-05 | Add per-client HTTP rate limiting middleware for API endpoints (configurable, loopback-aware); keep tool/agent RateLimiter unchanged. | Approval for new default limits. |
| SF-06 | Document loopback trust boundary; optionally require API key for non-loopback already enforced; no change to default loopback behavior recommended unless owner wants auth-by-default. | Owner decision. |
| SF-07 | Tighten Tauri CSP after verifying vite/tauri dev/prod requirements. | Verify against desktop build before merging. |
| Privacy | Decide analytics endpoint/key strategy and whether to add URL/property filtering on frontend; document IP observation. | **Explicit approval required** (telemetry behavior). |

## 5. What was not verified

- No live HTTP exploit/penetration test was run; no requests were sent to the live server.
- No runtime verification of error payloads under induced engine failures (static code inspection only).
- Full `JARVIS_SECURITY_ASSESSMENT.md` re-audit, auth/RBAC live tests, A2A TLS defaults, webhook
  signature paths, and multi-user isolation remain out of scope of this pass.