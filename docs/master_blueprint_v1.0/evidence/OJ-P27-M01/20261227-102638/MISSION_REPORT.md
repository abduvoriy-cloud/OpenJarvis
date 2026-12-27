# OJ-P27-M01 — Commercial Foundation Hardening (inspection phase)

- **Date (UTC):** 2026-12-27
- **Mission:** OJ-P27 — Commercial Foundation Hardening (licensing, credential security,
  API/error security, distribution security, privacy/analytics, release verification).
- **Phase:** **READ-ONLY INSPECTION ONLY.** No code, config, routing, voice, credential,
  telemetry or distribution-default changes were made. All fixes await explicit owner approval.
- **Convention:** evidence artifacts in English; OJ-P26-M01 committed baseline `c2270084`.
- **Evidence root:** `docs/master_blueprint_v1.0/evidence/OJ-P27-M01/20261227-102638/`

## Summary

OJ-P27 inspected the critical commercial/release blockers from OJ-P26-M01 and produced the required
deliverables. Findings confirm the P26 verdict: OpenJarvis is usable for single-user local use with
caveats but is **not release-ready for public distribution**. No item was fixed in this phase
because the mission requires explicit owner approval before changes involving licensing, credential
migration, telemetry behavior, or distribution defaults (and explicit scope approval for code
changes generally).

Key confirmed findings:

1. **Licensing is not distribution-ready (FAIL):** root `LICENSE` is Apache-2.0 with copyright
   "2025 The OpenJarvis Authors", but the Tauri desktop crate declares `license = "MIT"`
   (`frontend/src-tauri/Cargo.toml:6`); 17 `rust/crates/*` crates have no license field; no
   `NOTICE`/`THIRD_PARTY` file exists; no license/attribution text is bundled for the Ollama sidecar
   or model weights; Ollama sidecar/installers are downloaded unpinned without checksums; the fork's
   installers clone and its updater points to the **upstream** `open-jarvis/OpenJarvis` repository.
   Copyleft-flagged dependencies were identified (notably `python-telegram-bot` LGPL-3.0-only as a
   **core** dependency, `piper-tts` GPL-3.0-or-later in the optional voice extra, `phonemizer-fork`
   GPL-3.0 metadata, `num2words` LGPL, MPL-2.0 packages, Rust `r-efi`). Legal review is required;
   no legal conclusions are made. 155 Python packages and 81 Rust registry crates remain
   license-unknown from local data.
2. **Credential protection (FAIL by default install):** `src/openjarvis/core/credentials.py` uses
   Fernet only when optional `cryptography` is installed; `cryptography>=43` is only in the
   optional `security-signing` extra (`pyproject.toml:193`), so default installs store credentials
   in plaintext TOML (owner-only ACL/0o600). The Fernet key lives next to the store. Python does
   not use an OS credential store (`keyring` not installed/depended on); the Rust desktop uses
   `keyring` v3 (`Secure Key Service "OpenJarvis Cloud Keys"`) only for cloud inference keys.
   Connector OAuth tokens are plaintext JSON with owner-only permissions. No secret values were
   read or printed; the audit env has no `credentials.toml` file.
3. **API/error security (PARTIAL):** SSE chat errors leak raw exception text to clients
   (`server/routes.py:1019–1036,1356–1373`), as do JSON routes via `detail=str(exc)` /
   `message: str(exc)` (`agent_manager_routes.py:1992,2395,2486,2522`; `routes.py:1613`). No
   global error sanitizer found. API contract/validation gaps: HTTP `model` required while WS
   falls back; unbounded `temperature`/`max_tokens`/messages; no body-size limit or
   `RequestValidationError` handler found; placeholder endpoints remain. RateLimiter exists for
   tool/agent/webhook execution but no HTTP ingress rate-limit middleware was found. Strengths:
   constant-time Bearer compare, fail-closed non-loopback bind check, security headers/CSP,
   CORS wildcard-with-credentials refusal.
4. **Distribution security (FAIL):** Windows `certificateThumbprint: null`, CI SignPath production
   gating/pause, macOS `signingIdentity: "-"` (no notarization); updater active with minisign
   pubkey but endpoint points to upstream releases and `createUpdaterArtifacts: false`; sidecar and
   Ollama installer downloads have no checksum/pin; no uninstall or built-in backup/restore
   implementation found; P26 SQLite WAL/FK gap remains.
5. **Privacy/analytics (PARTIAL):** opt-in default OFF with first-run consent, CLI flags,
   installer default `ANALYTICS_ENABLED=0`, backend redaction + allowlist, frontend SDK
   autocapture/pageview/session-recording disabled, `person_profiles: 'never'`, `ip: false`.
   Concerns: default host is bare-IP `https://34.231.106.201.sslip.io` (external sslip.io DNS/
   dependency); public PostHog ingestion key in source (documented write-only; value not reproduced
   in this report); frontend wrapper does not apply backend property filters and SDK may attach URL
   metadata; receiving infrastructure sees connection IPs; 365-day retention enforced receiver-side;
   leaderboard Supabase default URL in source with name/email collection and no deletion path found;
   analytics `APP_VERSION` hardcoded `0.1.0` vs app `1.0.1`.
6. **Fixed issues / regression evidence:** none fixed in this phase; prior baseline is OJ-P25 full
   backend suite `16,212 passed / 211 skipped / 0 failed` and frontend 29 files / 168 tests.
7. **Remaining blockers:** see `remaining_blockers.md` (licensing/legal, credentials, API/error,
   distribution/signing/integrity, privacy, verification gate).
8. **Updated release scorecard:** see `release_scorecard.md` — overall **NOT RELEASE-READY**;
   Licensing, Credential protection, and Distribution/update security are FAIL; Release
   verification is BLOCKED pending approved fixes.

## Deliverables index

| # | Deliverable | File |
|---|---|---|
| 1 | Licensing compliance report | `licensing_compliance_report.md` |
| 2 | Dependency attribution inventory | `dependency_attribution_inventory.md` + `dependency_inventory.json` (full package rows) |
| 3 | Security findings (API/error/auth/validation/rate-limit/privacy summary) | `security_findings.md` |
| 4 | Credential protection assessment | `credential_protection_assessment.md` |
| 5 | Distribution readiness assessment | `distribution_readiness_assessment.md` |
| 6 | Fixed issues and regression evidence | `fixed_issues_and_regression_evidence.md` |
| 7 | Remaining blockers | `remaining_blockers.md` |
| 8 | Updated release scorecard | `release_scorecard.md` |
| — | Privacy & analytics detail | `privacy_analytics_assessment.md` |
| — | Manifest (sizes + SHA-256) | `manifest.json` |

## 1. Licensing compliance report (key points)

See `licensing_compliance_report.md` for full detail. In short:

- Root Apache-2.0 vs desktop crate MIT; 17 first-party Rust crates missing `license`; frontend
  package `private` with no license; bundle config has no license/licenseFile metadata; no NOTICE
  or third-party attribution file.
- Upstream lineage: origin fork `abduvoriy-cloud/OpenJarvis`, upstream
  `open-jarvis/OpenJarvis`; README/assets carry OpenJarvis branding; install scripts and updater
  point to upstream. Upstream NOTICE/trademark policy not fetched in this local-only inspection.
- Ollama sidecar/installer downloads are unpinned and unchecked; model `qwen3.5:2b` auto-pulled
  without documented license/notice.
- **LEGAL REVIEW flags:** license conflict/dual licensing; NOTICE and redistribution obligations;
  GPL/LGPL/MPL dependency compatibility (especially core LGPL `python-telegram-bot` and optional
  voice GPL packages); Ollama/model terms; upstream fork/branding/trademark permission; unknown
  dependency licenses.

## 2. Dependency attribution inventory (key points)

See `dependency_attribution_inventory.md` and `dependency_inventory.json`.

- Python: 326 lock entries; 171 with local metadata; 152 not installed + 3 installed UNKNOWN = 155
  unknown here. Core deps all locally licensed (one LGPL-3.0-only: `python-telegram-bot`).
  Copyleft flags: `certifi` MPL-2.0, `tqdm` MPL-2.0 AND MIT, `num2words` LGPL,
  `phonemizer-fork` GPL-3.0 metadata, `piper-tts` GPL-3.0-or-later (optional voice), plus
  `python-telegram-bot` LGPL-3.0-only.
- Frontend: 666 entries, 0 missing license fields; MPL-2.0 flags: 12 `lightningcss*`, `dompurify`
  (MPL-2.0 OR Apache-2.0).
- Rust: 907 lock rows (758 unique); 98 unique unknown (81 registry crates not in local cache + 17
  workspace crates without license field); copyleft flags `r-efi` (tri-license incl.
  LGPL-2.1-or-later), `cssparser-macros`/`dtoa-short`/`option-ext` MPL-2.0.
- No license compliance claim is made; unknown entries must be resolved with proper tooling.

## 3. Security findings (key points)

See `security_findings.md`.

| ID | Severity | Summary |
|---|---|---|
| SF-01 | High | SSE raw exception leak (`routes.py:1019–1036,1356–1373`) |
| SF-02 | High | JSON routes echo `str(exc)` (`agent_manager_routes.py:1992,2395,2486,2522`; `routes.py:1613`) |
| SF-03 | Medium | API contract/validation gaps (model required, unbounded params/messages, no body limit/validation handler) |
| SF-04 | Medium | Placeholder/hardcoded endpoints (`/v1/skills`, `/v1/optimize/runs`, `/v1/feedback/stats`) |
| SF-05 | Medium | No HTTP ingress rate limit on API routes (RateLimiter is tool/agent/webhook-scoped) |
| SF-06 | Medium | API auth opt-in (key unset on loopback by default); loopback trusted — documented boundary |
| SF-07 | Low | Broad Tauri CSP `connect-src` + inline allowances |
| SF-08 | Low | `/health` open; docs/openapi/metrics gated only when key set |
| SF-09 | Info | Strengths: constant-time auth, bind safety, security headers, CORS guard, redaction primitives |

Not re-verified in this pass: `JARVIS_SECURITY_ASSESSMENT.md` (2026-12-03) P0/P1 list, live
exploit testing, full route/log redaction coverage.

## 4. Credential protection assessment (key points)

See `credential_protection_assessment.md`.

- Current: Fernet only when `cryptography` present (optional extra `security-signing`); default
  install = plaintext TOML with owner-only DACL/0o600. Adjacent key file means at-rest encryption
  does not resist same-user/directory-copy access. Unreadable encrypted stores are never
  overwritten/renamed; plaintext malformed stores are renamed `.corrupt-<ts>`.
- OAuth tokens: plaintext JSON owner-only (`connectors/oauth.py` → `secure_write_json`).
- Desktop Rust: OS store via `keyring` v3 (`OpenJarvis Cloud Keys`, `lib.rs:2173–2294`) for cloud
  inference credentials only; Python has no keyring integration.
- No existing credential file in audit env; `cryptography` installed, `keyring` not installed in
  Python. No secrets read/printed.
- Proposed (approval required): make `cryptography` (and/or Python `keyring`) default; OS store
  migration with safe in-memory write/verify/retire flow and no secret output; OAuth token
  protection; redaction on error paths; backup/restore guidance/tooling; synthetic-secret tests.

## 5. Distribution readiness assessment (key points)

See `distribution_readiness_assessment.md`.

- Windows signing: `certificateThumbprint: null`; SignPath production cert/thumbprint not in repo;
  stable Windows releases paused; test-cert pipeline only (pinned cert SHA `D7456CD6…`).
- macOS: `signingIdentity: "-"`, no notarization config found.
- Updater: active with minisign pubkey, endpoint upstream releases; `createUpdaterArtifacts: false`;
  fork release/key custody undecided.
- Installer integrity: Ollama sidecar (`releases/latest`, no checksum), Windows `OllamaSetup.exe`
  (no checksum/Authenticode check, run `/S`), Bash `curl … | sh`; installers clone upstream repo by
  default; Windows auto-pulls `qwen3.5:2b`; install requires Python/Git/Rust compile.
- Uninstall: no implementation/doc found; residual data retention unverified.
- Backup/recovery: no built-in backup/restore; SQLite WAL/FK pragma gaps in sessions stores remain.
- Proposed (distribution defaults require approval): pin + checksum sidecar, align repo/updater
  provenance, configure owner signing certs, backup/uninstall design, integrity checks in CI.

## 6. Fixed issues and regression evidence

See `fixed_issues_and_regression_evidence.md`. Fixed issues: **none** (inspection phase). Baseline
from OJ-P25: 16,212 passed / 211 skipped / 0 failed; frontend 168 tests passed. No suites were re-run
in OJ-P27 because no code changed. The planned regression matrix (focused, security regression,
backend, frontend, installer/real-world) is defined there for execution after approval.

## 7. Remaining blockers

See `remaining_blockers.md` for the full ID-based table (L/C/A/D/P/V). Minimum release gate
checklist is included there.

## 8. Updated release scorecard

See `release_scorecard.md`: overall **NOT RELEASE-READY** (single-user local use remains
conditional). FAIL areas: Licensing (#17), Credential protection (#19), Distribution & update
security (#22). BLOCKED: Release verification (#23). PARTIAL: Desktop, DB/backup, voice, computer
control, error handling, security & permissions, API/error security, privacy/analytics,
observability.

## 9. Method, evidence, and what was not changed

- **Method:** read-only local file inspection (`Select-String`/PowerShell/Python), lockfile +
  installed metadata + local Cargo cache extraction, status-only credential probe. No network
  calls, no live API calls, no installer/build execution, no test suite run, no credential access.
- **Safety compliance:** live config unchanged (SHA-256 `7c60d21c…`, 3,358 bytes, before/after);
  dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` preserved and excluded from the
  evidence commit; no routing/voice/model-routing defaults changed; no secrets printed; no
  purchases; no push.
- **Unverified areas:** upstream repository license/NOTICE/trademark policy; actual packaged
  bundle contents; 152 uninstalled Python packages + 81 uncached Rust crates' licenses; live
  runtime/exploit testing; installer/uninstaller execution; desktop OS keyring runtime behavior;
  `JARVIS_SECURITY_ASSESSMENT.md` P0 re-audit; real hardware/accounts.

## 10. Approval request — proposed scoped fixes (nothing implemented yet)

Per mission rules, please explicitly approve which batches to implement. **Approval gates** mark
changes involving licensing, credential migration, telemetry behavior, or distribution defaults.

| Batch | Scope | Approval gate |
|---|---|---|
| **B1 — API/error hardening** | Sanitize SSE + JSON client errors (log details server-side, return generic message + error id); add regression tests. | Scope approval requested |
| **B2 — API contract/validation/rate-limit** | Add bounded validation (`temperature`, `max_tokens`, message length), request-body size limit, sanitized validation errors, per-client HTTP rate limiting; decide HTTP `model` fallback and placeholder endpoints. | Scope/owner decision |
| **B3 — Credential security** | Make encryption/OS store the default (`cryptography` core and/or Python `keyring`); safe non-destructive migration (no secret output); protect OAuth tokens; redaction on error paths; synthetic-secret tests. | **Explicit approval required (credential migration/default security)** |
| **B4 — Licensing/attribution** | Align license metadata (root/Tauri/workspace crates); generate NOTICE/third-party attribution bundle after legal guidance; pin + checksum Ollama sidecar/installer; add license/attribution for Ollama/model as advised. | **Explicit approval + legal review required** |
| **B5 — Distribution defaults/integrity** | Pin/checksum sidecar downloads; align install/update repo URLs & updater key/endpoint ownership; integrate owner SignPath thumbprint; macOS notarization docs; uninstall/backup/WAL hardening; CI integrity checks. | **Explicit approval required (distribution defaults)** |
| **B6 — Privacy/analytics** | Decide default analytics host (owned domain vs disabled-by-default), frontend property allowlist/URL filtering, IP/retention disclosure, leaderboard deletion/notice, analytics `APP_VERSION` fix. | **Explicit approval required (telemetry behavior)** |
| **B7 — Verification** | After approved fixes: focused tests, security regression tests, full backend suite, frontend suite, installer checks where available, relevant real-world acceptance; update scorecard and evidence. | Execute only after B1–B6 scope is approved |

Items explicitly **not** proposed for agent action without owner input: purchasing certificates or
paid services; changing model routing/voice settings; rewriting upstream branding; determining
legal compliance.