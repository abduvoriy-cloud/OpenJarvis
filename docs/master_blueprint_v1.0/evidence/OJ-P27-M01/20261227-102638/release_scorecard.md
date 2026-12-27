# OJ-P27-M01 — Updated release scorecard

- **Date (UTC):** 2026-12-27
- **Basis:** OJ-P26-M01 production readiness assessment + OJ-P27-M01 read-only commercial
  foundation inspection (licensing, credentials, API/error security, distribution, privacy).
- **No fixes implemented yet** — scores reflect confirmed open blockers, not proposed fixes.
- **Levels:** PASS / PASS WITH NOTES / PARTIAL / BLOCKED / NOT VERIFIED / FAIL.

## Scorecard

| # | Area | OJ-P26 status | OJ-P27 status | Evidence / notes |
|---|---|---|---|---|
| 1 | Backend (HTTP/WS API) | PASS WITH NOTES | PASS WITH NOTES | OJ-P25 full suite 16,212 passed / 0 failed; contract/placeholder gaps remain (`routes.py:259`, `/v1/skills`, `/v1/optimize/runs`, `/v1/feedback/stats`). |
| 2 | Frontend (web UI) | PASS WITH NOTES | PASS WITH NOTES | OJ-P25 29 files / 168 tests passed; analytics `APP_VERSION` drift (`analytics.ts`). |
| 3 | Desktop (Tauri shell/installer) | PARTIAL | PARTIAL | Signing unset, macOS ad-hoc, updater endpoint upstream, bundle license metadata missing. |
| 4 | PWA / mobile web client | PASS WITH NOTES | PASS WITH NOTES | Unchanged from P26. |
| 5 | Startup / shutdown | PASS WITH NOTES | PASS WITH NOTES | Unchanged from P26. |
| 6 | DB integrity / durability / backup | PARTIAL | PARTIAL | No built-in backup/restore; SQLite WAL/FK pragmas missing in sessions stores; no recovery simulation. |
| 7 | Memory persistence | PASS WITH NOTES | PASS WITH NOTES | Unchanged from P26. |
| 8 | Voice stability (wake/STT/VAD) | PARTIAL | PARTIAL | Real-mic owner-only; no P27 change. |
| 9 | TTS | PASS WITH NOTES | PASS WITH NOTES | Unchanged from P26. |
| 10 | Vision (OCR/VLM/camera) | PASS WITH NOTES | PASS WITH NOTES | Unchanged from P26. |
| 11 | Computer control | PARTIAL | PARTIAL | Racy doctor full-desktop digest false FAILs remain. |
| 12 | Browser automation | PASS WITH NOTES | PASS WITH NOTES | Unchanged from P26. |
| 13 | Agent orchestration & scheduling | PASS WITH NOTES | PASS WITH NOTES | Unchanged from P26. |
| 14 | Gmail / email integrations | PASS WITH NOTES | PASS WITH NOTES | Unchanged from P26. |
| 15 | Error handling | PARTIAL | **PARTIAL (worse-understood)** | Raw exception text confirmed in SSE (`routes.py:1019–1036,1356–1373`) and JSON routes (`agent_manager_routes.py`); no sanitizer found. |
| 16 | Security & permissions | PARTIAL | **PARTIAL** | Plaintext default credentials, SSE/JSON error leak, no HTTP ingress rate limit, 2026-12-03 security assessment P0s not re-audited; strengths: constant-time auth, bind safety, security headers, CORS guard. |
| 17 | Licensing / distribution readiness | FAIL | **FAIL** | License conflict (Apache-2.0 vs Tauri MIT), no NOTICE/attribution, Ollama/model licensing + checksum unverified, installer/updater source provenance mismatch. |
| 18 | Operational observability (doctor/status) | PARTIAL | PARTIAL | Unchanged from P26. |
| 19 | Credential protection | (in #16) | **FAIL** | Default install stores tool/channel credentials in plaintext TOML; OAuth tokens plaintext JSON; Python has no OS credential store; OS keyring only for desktop cloud keys. |
| 20 | API / error security | (in #15/#16) | **PARTIAL** | Sanitization, validation bounds, request-body size limit, HTTP rate limiting absent; auth opt-in/loopback-trust documented. |
| 21 | Privacy & analytics | (in #16) | **PARTIAL** | Opt-in default OFF + user consent + backend redaction good; bare-IP sslip.io host, public key in source, frontend lacks property filtering, IP visibility/disclosure, leaderboard deletion gap. |
| 22 | Distribution & update security | (in #3/#17) | **FAIL** | Production code signing absent (Windows thumbprint null, macOS ad-hoc), updater feed upstream/key custody undecided, sidecar/installers unpinned without checksums, uninstall/backup undocumented. |
| 23 | Release verification | — | **BLOCKED** | Fixes not yet implemented/approved; no post-fix regression run; full attribution inventory incomplete (155 Python + 81 Rust unknown). |
| — | **Overall release readiness** | **CONDITIONAL** | **NOT RELEASE-READY** | Single-user local use remains usable with caveats; **public distribution is blocked** by licensing/legal, credentials, error leak, signing/integrity, and privacy items in `remaining_blockers.md`. |

## Score movement vs OJ-P26

- No area improved (no changes were made).
- Two areas are now **explicit FAIL** for release: **Credential protection** (#19) and **Distribution
  & update security** (#22), alongside **Licensing** (#17).
- New dedicated rows added for credential protection, API/error security, privacy/analytics,
  distribution/update security, and release verification to track OJ-P27 deliverables.

## Exit criteria to move off NOT RELEASE-READY

1. All P0/open items in `remaining_blockers.md` §A–§E resolved or explicitly accepted by owner with
   documented rationale; legal review completed for licensing/attribution/branding.
2. Approved scoped fix batches implemented with focused + security regression + backend + frontend
   + installer checks recorded (see `fixed_issues_and_regression_evidence.md` §4).
3. Release evidence re-run and scorecard updated to PASS WITH NOTES/PASS per area before public
   release.