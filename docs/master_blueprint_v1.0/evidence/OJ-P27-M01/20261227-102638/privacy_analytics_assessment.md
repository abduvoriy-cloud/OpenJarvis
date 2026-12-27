# OJ-P27-M01 — Privacy and analytics assessment

- **Date (UTC):** 2026-12-27
- **Method:** read-only inspection of `src/openjarvis/core/config.py`, `src/openjarvis/analytics/`,
  `src/openjarvis/server/analytics_routes.py`, `docs/telemetry.md`,
  `scripts/install/install.sh`, `frontend/src/lib/analytics.ts`,
  `frontend/src/lib/analytics-invitation.ts`, `frontend/src/lib/supabase.ts`,
  `frontend/src/components/OptInModal.tsx`, and `tests/install/test_analytics_consent.py`.
- **Safety:** the built-in PostHog ingestion key value is intentionally **not reproduced** here.
  No telemetry behavior was changed.

## 1. Observed configuration

| Item | Observed | Notes |
|---|---|---|
| Default analytics host | `DEFAULT_ANALYTICS_HOST = "https://34.231.106.201.sslip.io"` (`src/openjarvis/core/config.py:1295`) | Bare IP address with `sslip.io` wildcard DNS. TLS relies on the sslip.io hostname certificate. Host is not an OpenJarvis-owned domain; IP/host ownership and TLS/certificate lifecycle are external dependencies. Also used as default `ANALYTICS_HOST` in `scripts/install/install.sh:257`. |
| Built-in project key | `DEFAULT_ANALYTICS_PROJECT_KEY = "phc_…"` in `core/config.py:1296` | Public PostHog ingestion (write-only) key in source; value not reproduced. Comment and `docs/telemetry.md` state it can only write to that one project. It is a client-side identifier by design; abuse (event spam) is possible if misused. |
| Key/host binding | `AnalyticsConfig.resolved_key()` | Built-in key is returned only when host normalises to the built-in host. Custom host + unset key ⇒ empty key ⇒ analytics disabled (both backend and frontend). Custom host + custom key ⇒ events sent to custom project. Good guardrail. |
| Default enabled state | `enabled=False`, `choice_recorded=False` | Analytics is **opt-in and off by default** for runtime installs. |
| Installer default | `scripts/install/install.sh` `ANALYTICS_ENABLED=0`; install beacons gated on consent | Covered by `tests/install/test_analytics_consent.py` (not re-run in P27). |
| Consent UX | `OptInModal.tsx` + `analytics-invitation.ts`; `localStorage` marker `openjarvis-analytics-choice-seen`; backend `POST /v1/analytics/preference` | First-run invitation asks for an explicit yes/no; `saveAnalyticsPreference(false)` immediately stops capturing (`posthog.opt_out_capturing()`), persists choice via backend. The modal also hosts the separate leaderboard opt-in (display name + email), which requires a name and email and is gated on explicit join. |
| CLI flags | `--analytics` / `--no-analytics` (per P26/docs) | Present in docs; P27 did not re-execute CLI flows. |
| Anonymous ID | `~/.openjarvis/anon_id` (UUID v4, created when sharing first enabled) | Deleting it changes future events only; old events remain on receiver. In this environment `anon_id` does not exist (analytics never enabled). |

## 2. Data handling and redaction

- Backend: two filters before sending (`analytics/redaction.py` value-level PII regexes;
  `analytics/events.py` structural allowlist + type validator). Lists/dicts/sets are not sent as
  composite values; tests at `tests/analytics/test_redaction.py`. This is a stronger control.
- Frontend: `posthog-js` initialised with `autocapture: false`, `capture_pageview: false`,
  `capture_pageleave: false`, `disable_session_recording: true`, `advanced_disable_decide: true`,
  `person_profiles: 'never'`, `ip: false`; event names restricted to `KNOWN_EVENTS`; version and
  platform registered as super-properties (`frontend/src/lib/analytics.ts`).
- **Gap:** the frontend wrapper does **not** apply the backend property filters/allowlist; the SDK
  can attach browser/page metadata including the current URL (documented in `docs/telemetry.md`).
  Any PII placed in frontend event properties or URL would be sent directly.
- **IP collection:** `ip: false` disables SDK IP-geolocation enrichment, and docs state backend
  disables it too, but the receiving infrastructure (PostHog/self-hosted proxy/CDN) still observes
  source connection IPs and server logs. `docs/telemetry.md` explicitly notes a configured endpoint
  alone does not establish hosting provider or server logging settings.
- **Retention:** documented 365 days; enforced only on the receiving service, not by client code.
- **Transparency:** `docs/telemetry.md` is detailed (events, redaction, host/key rationale,
  retention, identity, how to inspect). Disclosure should also mention the bare-IP sslip.io host
  and receiving-side IP visibility; whether the default host is acceptable is an owner/operator
  decision.

## 3. Leaderboard / Supabase (separate feature)

- `frontend/src/lib/supabase.ts`: `SUPABASE_URL` defaults to a hardcoded Supabase project URL
  (`https://mtbtgpwzrbostweaanpr.supabase.co`); the anon key comes only from build-time
  `VITE_SUPABASE_ANON_KEY`; `LEADERBOARD_ENABLED = key.length > 0`. Without the key the leaderboard
  is disabled; the default project URL remains in the built frontend regardless.
- `OptInModal.tsx` collects display name + email for the leaderboard/contest; this is explicit
  opt-in (validated name 2–30 chars, profanity check, email regex). `.github/workflows/desktop.yml`
  passes `VITE_SUPABASE_ANON_KEY` from repo secrets.
- Public leaderboard submissions may include energy/savings data per docs. Stopping updates does
  not delete previously submitted entries; no deletion/withdrawal path was found in the inspected
  frontend code. **Owner decision / legal review** for privacy notice and deletion handling.

## 4. Disablement and control

- Runtime config `[analytics] enabled` (default false); `resolved_key()` prevents sending built-in
  key to a custom host; frontend treats empty key/disabled identity as "do not initialize".
- `saveAnalyticsPreference(false)` opts out immediately; sending stops before the persistence
  request completes.
- Installer: `ANALYTICS_ENABLED=0` default; explicit env/flags required for beacons.
- No evidence found that analytics is enabled in the live config (no `anon_id` file present in
  this environment); live config was not modified or printed in this inspection.

## 5. Findings and proposed options (no changes made; telemetry changes require approval)

| ID | Severity | Finding | Proposed option (for owner approval) |
|---|---|---|---|
| PA-01 | Medium | Default analytics host is a bare-IP `sslip.io` hostname, not an owned domain; privacy notice/operational control (TLS, server logs, IP visibility, retention enforcement) depends on this third-party DNS/service arrangement. | Move to an owned domain with valid TLS + documented operator/retention, or disable the built-in endpoint by default and require explicit opt-in configuration. Both are telemetry/distribution changes → **explicit owner approval**. |
| PA-02 | Medium | Public PostHog ingestion key is in source; documented as write-only `phc_` key. Exposure itself is expected for a client-side key, but it permits event injection/spam and ties installs to one external project. | Keep with clear docs (current) or switch to owned endpoint/project; confirm key rotation/ownership policy. Owner decision. |
| PA-03 | Low–Medium | Frontend `posthog-js` does not use backend property filters/allowlist; SDK may attach page URL and browser metadata. | Add frontend property allowlist/sanitizer (drop URL/referrer etc.) and test coverage. Telemetry behavior change → approval. |
| PA-04 | Low | IP observation and leaderboard deletion/withdrawal are not fully documented; leaderboard collects name+email without a visible deletion path. | Update disclosure + document/implement deletion request path; confirm retention. Owner/legal. |
| PA-05 | Low | `APP_VERSION` in analytics wrapper hardcoded `'0.1.0'` vs app version `1.0.1`. | Wire to build-time version. Safe small fix. |

## 6. Not verified

- No live traffic capture/proxy check of what a packaged build sends; no PostHog project settings
  access to confirm retention/geolocation settings; no installer execution in P27.
- Did not re-run `tests/install/test_analytics_consent.py` or frontend analytics tests in this
  inspection-only pass.