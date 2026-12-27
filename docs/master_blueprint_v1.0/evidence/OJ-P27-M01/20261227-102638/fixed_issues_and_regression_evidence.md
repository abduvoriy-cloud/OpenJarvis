# OJ-P27-M01 — Fixed issues and regression evidence

- **Date (UTC):** 2026-12-27
- **Phase:** inspection only. This mission phase made **no code, config, routing, credential,
  telemetry, or distribution-default changes**. Therefore there are no fixed issues or new
  regression runs to report yet.

## 1. Fixed issues in this phase

**None.** All findings in `security_findings.md`, `credential_protection_assessment.md`,
`distribution_readiness_assessment.md`, `privacy_analytics_assessment.md`, and
`licensing_compliance_report.md` are **open** and await explicit owner approval of the scoped
fix plan (`MISSION_REPORT.md` §10).

## 2. Read-only checks performed in OJ-P27-M01

| Check | Result |
|---|---|
| Git working tree before/after inspection | Only pre-existing dirty `frontend/tsconfig.tsbuildinfo` (M) and untracked `uploads/`; no unrelated files touched. |
| Live config integrity | SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` (3,358 bytes) unchanged before/after inspection; no routing/voice settings changed. |
| Credential status probe | Status-only call: `crypto_available=True`, `keyring` not installed in Python, `encrypted=False`, no `credentials.toml`/`credentials.toml.key` present; no secret values read or printed. |
| Analytics state probe | `~/.openjarvis/anon_id` absent; live config untouched; no telemetry change. |
| Dependency inventory | Generated from local lockfiles/installed metadata/local Cargo cache only (326 Python, 666 frontend, 907 Rust rows). |
| Test suites | **Not run** in this inspection phase because no code changed. No new evidence than prior baseline below. |

## 3. Baseline regression evidence (carried forward, not re-run)

- Full backend suite after OJ-P25 fixes (`c88a59c0`, 2026-12-27): **16,212 passed / 211 skipped /
  0 failed** (882.32 s), recorded in `docs/master_blueprint_v1.0/evidence/OJ-P25-M01/20261227-091123/`.
- Frontend: 29 test files / **168 tests passed**; `npm run build` succeeded (OJ-P25).
- OJ-P26-M01 was a read-only assessment; no code changes, no new test run.
- Existing security/analytics test files relevant to planned fixes:
  - `tests/core/test_credentials.py`, `tests/docs/test_credentials_encryption_doc.py`
  - `tests/analytics/test_redaction.py`, `tests/install/test_analytics_consent.py`
  - `tests/security/test_rate_limiter.py`, `tests/security/test_credential_stripper.py`,
    `tests/security/test_signing.py`, `tests/observability/test_redaction.py`
  - `tests/server/test_routes.py`, `tests/server/` route/auth tests
  - `frontend/src/components/OptInModal.test.tsx`, `frontend/src/lib/analytics.test.ts`,
    `frontend/src/lib/analytics-invitation.test.ts`, `frontend/src/lib/api.auth.test.ts`

## 4. Planned regression evidence after approved fixes

| Fix batch | Focused tests | Security regression | Full suites | Installer/real-world checks |
|---|---|---|---|---|
| API/error sanitization + validation + rate limit + contract | `tests/server/` focused route tests (new SSE/JSON sanitization tests, validation-bound tests, rate-limit middleware tests) | adversarial exception payload (secret-like string) must not appear in SSE/JSON; 401/429 behaviour; body-size rejection | Backend full pytest; frontend vitest + build if client-visible changes | Live local probe on loopback only; no changes to live config; verify error message clarity |
| Credential hardening (approval required) | `tests/core/test_credentials.py` + new migration/rollback/keyring-mocked tests (synthetic secrets only) + doctor tests | no secret in test output/logs; unreadable-store non-destructive behavior; owner-only ACL assertions | Backend full pytest; frontend suite if Settings UI changes | Migration rehearsal on a disposable temp `HOME`/store, never on live secrets; verify OS store round-trip where available |
| Licensing/attribution (approval + legal review) | scripted inventory/attribution generation tests or CI check (if added); SPDX metadata checks | not applicable | existing suite unaffected | verify generated NOTICE/license files present in bundle artifacts (if build available) |
| Distribution hardening (approval required) | checksum-verification tests for download scripts; installer script lint/tests where available | signing/pipeline tests (`tests/security/test_signing.py`); updater config validation | backend suite unaffected; build checks where available | signed installer verification only if owner-provided cert/SignPath vars exist; otherwise record blocked |
| Privacy/analytics (approval required) | `tests/install/test_analytics_consent.py`, backend analytics tests, frontend analytics tests | confirm opt-out stops capture and built-in key not sent to custom host | Backend + frontend suites | no live traffic capture against third-party endpoint without explicit approval |

**Current gate:** no fix has been implemented; regression matrix above becomes executable only
after explicit approval per batch.