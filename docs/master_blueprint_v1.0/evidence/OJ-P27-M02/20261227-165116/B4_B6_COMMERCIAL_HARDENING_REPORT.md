# OJ-P27-M02 — B4–B6 Commercial Foundation Hardening Report

- Date (local): 2026-12-27 (Asia/Tashkent)
- Scope: owner-approved **B4 licensing/attribution**, **B5 distribution/supply-chain/durability**, **B6 privacy/analytics/leaderboard withdrawal** for private/personal use
- Status: **IMPLEMENTED, UNCOMMITTED**
- Public-release verdict: **NOT RELEASE-READY** (legal review and owner signing/release credentials still required; no public release claimed)
- Baseline HEAD: `ac90c996` (no commit or push performed)
- Live config: unchanged (3,358 bytes, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`); routing/voice/startup invariants untouched (`qwen3.5:4b` blueprint main CPU-only, `qwen3.5:2b` fast lane default OFF, `qwen3.5:9b` explicit-only, offload 25/0/20)

## B4 — Licensing and third-party attribution

- License metadata aligned to root Apache-2.0: `frontend/package.json`, `frontend/src-tauri/Cargo.toml`, and Rust workspace crates (`rust/crates/*/Cargo.toml`).
- Added root `NOTICE` and generated `THIRD_PARTY_NOTICES.md` via `scripts/generate_third_party_notices.py`.
- Added `tests/deployment/test_license_metadata.py` to enforce metadata consistency and notice presence.
- Honest limit: local offline inventory cannot resolve licenses for uninstalled Python packages or uncached Rust crates; those rows remain `UNKNOWN` in `THIRD_PARTY_NOTICES.md`. No legal-clearance conclusion is claimed; upstream NOTICE/trademark permission, LGPL/GPL/MPL compatibility, and Ollama/model redistribution terms remain for legal review.

## B5 — Distribution defaults, supply-chain integrity, and local durability

- Ollama sidecar pinned to `v0.40.26` with SHA-256 checks on all download assets in `frontend/src-tauri/scripts/download-ollama.sh`, `deploy/windows/install.ps1`, and `scripts/install/install.sh`.
- Windows installer verifies the installer SHA-256 and Authenticode signature (graceful handling where signature policy is unavailable) and supports `-SkipModel`; fork install/update defaults point at the owner fork.
- Tauri updater disabled fail-closed in `frontend/src-tauri/tauri.conf.json` (`active: false`, empty `pubkey`, fork endpoint) until an owner-controlled release/update key exists.
- SQLite durability defaults added: WAL journal mode, `foreign_keys=ON`, `busy_timeout` in `src/openjarvis/sessions/session.py` and `src/openjarvis/server/session_store.py`.
- Added uninstall/backup documentation and `tests/deployment/test_supply_chain_integrity.py`; extended `tests/deployment/test_windows_arm64_desktop.py` with checksum rejection coverage.
- Honest limit: production Windows Authenticode/SignPath thumbprint or certificate, macOS Developer ID/notarization, owned release/update channel, and minisign key custody require owner credentials/infrastructure and were not fabricated.

## B6 — Privacy, fail-closed analytics, and leaderboard withdrawal

- Analytics ships with **no built-in endpoint or key**: `DEFAULT_ANALYTICS_HOST = ""` and `DEFAULT_ANALYTICS_PROJECT_KEY = ""` in `src/openjarvis/core/config.py`.
- `AnalyticsConfig.resolved_key()` / `is_configured()` require both a non-empty configured `host` and `key`; `src/openjarvis/analytics/client.py` refuses to create an anon ID or initialise the SDK otherwise. `enabled` remains the stored user choice.
- `src/openjarvis/server/analytics_routes.py`: identity returns empty `key`/`anon_id` unless configured; configure endpoint refuses unconfigured analytics.
- CLI prompt (`src/openjarvis/cli/_analytics_consent.py`) and `scripts/install/install.sh` state when analytics are not configured; the installer sends no beacon and skips the prompt unless both env host and key are explicitly set.
- Frontend `frontend/src/lib/analytics.ts` now mirrors the Python registry: per-event property allowlist, enum/type/hash validators, PII regex set, and 200-character string cap (`sanitizeProperties`, `looksLikePii`, `MAX_STR_LEN`); `track()` sends sanitized properties only. `APP_VERSION` comes from `frontend/package.json` through Vite `define` (`frontend/vite.config.ts`, `frontend/src/vite-env.d.ts`).
- Leaderboard: `frontend/src/lib/supabase.ts` no longer ships a default Supabase URL; `LEADERBOARD_ENABLED` requires both explicit `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY` at build time.
- Withdrawal: `deleteSavings(anonId)` in `frontend/src/lib/api.ts` issues a `DELETE` filtered by `anon_id`; `OptInModal.tsx` and `Desktop/SavingsDashboard.tsx` offer **Stop Updates** (local opt-out) and **Delete Entry / Delete leaderboard entry** with honest failure reporting. Actual deletion requires a configured Supabase project whose RLS policy permits anon-key delete by `anon_id`; there is no built-in server-side delete endpoint.
- `docs/telemetry.md` rewritten for fail-closed/no-default analytics, CIDR/IP and retention honesty (SDK IP geolocation disabled, not network-level logging; no client-enforced retention), frontend sanitizer, and leaderboard withdrawal behavior.
- Tests updated/added: `tests/analytics/test_project_key.py`, `test_opt_in.py`, `test_preferences.py`, `frontend/src/lib/analytics.test.ts`, `frontend/src/lib/api.leaderboard.test.ts`, `frontend/src/components/OptInModal.test.tsx`, `tests/deployment/test_supply_chain_integrity.py` (asserts no built-in analytics endpoint/key/Supabase URL).

## Verification evidence (recorded in this session)

| Check | Command / scope | Result |
|---|---|---|
| Focused backend | `pytest tests/analytics tests/install/test_analytics_consent.py tests/deployment/test_supply_chain_integrity.py tests/deployment/test_license_metadata.py -q` | 130 passed (after test scan-scope fix) |
| Analytics trio | `pytest tests/analytics/test_project_key.py tests/analytics/test_opt_in.py tests/analytics/test_preferences.py -q` | 42 passed |
| Frontend tests | `npm test` (frontend) | 30 files, 174 tests passed |
| Frontend types | `npx tsc --noEmit` (frontend) | exit 0 (no `npm run build`; pre-existing dirty `frontend/tsconfig.tsbuildinfo` untouched) |
| Broader backend regression | `pytest tests/server tests/security tests/connectors tests/deployment tests/install/test_windows_prerequisites.py -q` | 2541 passed, 66 skipped, 5 deselected |
| Hardcoded-value scan | Python scan of `src/`, `frontend/src/`, `scripts/install/install.sh`, `docs/telemetry.md` for `sslip.io`, old PostHog key, old Supabase URL | no hits |

## Live credential actions (secret-free)

- `jarvis credentials status`: storage backend `none`; credentials stored `no`; encrypted at rest `no`; OS keyring available `yes`; encryption package available `yes`.
- `jarvis credentials migrate --yes`: tool credentials `none`; 8 connector files checked, all stored in OS keyring (`gcalendar.json`, `gcontacts.json`, `gdrive.json`, `github.json`, `gmail.json`, `google.json`, `google_tasks.json`, `weather.json`); status unchanged.
- `jarvis credentials backup --yes <Temp>/opencode/jarvis-credentials-backup-20261227.enc`: backup and adjacent `.key` written; 0 tool credential sections, 0 connector credential files; OS keyring entries skipped by default (`--include-keyring` not passed, intentionally avoiding export of live secrets to Temp).
- No secret values were read, printed, or copied into evidence.

## Repository hygiene

- All changes remain uncommitted and unpushed on `main` at `ac90c996`.
- Pre-existing dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` were left untouched; no reset/clean/restore/delete/force operations were performed.
- No secret values, credentials, or tokens were written to any repository file.

## Remaining owner/legal blockers

1. Legal review of license compatibility and obligations (LGPL/GPL/MPL dependencies, upstream NOTICE/trademark, Ollama/model redistribution terms) and resolution of `UNKNOWN` attribution rows.
2. Production Windows Authenticode/SignPath certificate or thumbprint; macOS Developer ID + notarization; owner-controlled update/release channel and minisign key custody; updater stays intentionally disabled.
3. Live Supabase leaderboard project and RLS policy permitting anon-key `DELETE` by `anon_id` if leaderboard withdrawal is to delete remotely; no Supabase URL/key is built in.
4. Any public release still requires owner review and sign-off; current verdict remains NOT RELEASE-READY.
