# OJ-P27-M01 — Remaining blockers

- **Date (UTC):** 2026-12-27
- **Status:** open blockers after read-only inspection; none resolved in this phase.
- **Verdict:** OpenJarvis is **not release-ready for public distribution**. Single-user local use
  remains conditional as in OJ-P26-M01.

## A. Licensing / legal (owner + legal review required)

| ID | Blocker | Owner / gate |
|---|---|---|
| L-1 | License metadata conflict: root Apache-2.0 vs `frontend/src-tauri/Cargo.toml:6` MIT; 17 `rust/crates/*` lack `license` | Owner decision + legal review |
| L-2 | No `NOTICE` / third-party attribution bundle for desktop installer/wheels; Apache-2.0 §4 obligations not evidenced | Legal review; then implementation |
| L-3 | Copyleft dependencies requiring review: `python-telegram-bot` LGPL-3.0-only (core), `piper-tts` GPL-3.0-or-later (`voice` extra), `phonemizer-fork` GPL-3.0 metadata, `num2words` LGPL, `certifi`/`tqdm` MPL-2.0, Rust `r-efi`/MPL crates, frontend `lightningcss`/`dompurify` | Legal review |
| L-4 | Ollama sidecar/installer redistribution terms and model weights (`qwen3.5:2b`) license/notice not verified | Legal review; owner decision |
| L-5 | Unresolved dependency licenses: 155 Python packages (152 not installed + 3 `UNKNOWN`), 81 Rust registry crates not in local cache | Agent can resolve inventory with tooling after approval (no legal conclusion) |
| L-6 | Upstream fork obligations (upstream LICENSE/NOTICE, modified-file notices) and trademark/branding permission for OpenJarvis name/logo; install/update scripts point to upstream repo | Legal review; owner decision |

## B. Credential security (explicit approval required for migration)

| ID | Blocker | Owner / gate |
|---|---|---|
| C-1 | Default install stores tool/channel credentials in plaintext TOML (`cryptography` only in optional `security-signing` extra) | **Approval required** (packaging/default security change) |
| C-2 | Python credential store uses adjacent key file, not OS credential store; `keyring` not a Python dependency; Rust desktop OS keyring covers only cloud inference keys | **Approval required** (credential migration) |
| C-3 | Connector OAuth tokens are plaintext JSON (owner-only ACL, not encrypted) | **Approval required** (credential migration) |
| C-4 | No secure backup/restore guidance/tooling for `~/.openjarvis` (ciphertext + key adjacent; OAuth plaintext) | Owner approval for scope |

## C. API and error security (normal implementation, explicit approval requested)

| ID | Blocker | Owner / gate |
|---|---|---|
| A-1 | SSE chat error paths leak raw exception text to clients (`routes.py:1019–1036,1356–1373`) | Approve scoped fix |
| A-2 | JSON routes echo `str(exc)` (`agent_manager_routes.py:1992,2395,2486,2522`; `routes.py:1613`) | Approve scoped fix |
| A-3 | API contract/validation gaps: HTTP `model` required vs WS fallback; unbounded `temperature`/`max_tokens`/messages; no body-size limit found; default 422 may echo input; placeholder `/v1/skills`, `/v1/optimize/runs`, hardcoded `/v1/feedback/stats` | Approve contract/validation decisions |
| A-4 | No HTTP ingress rate limiting on API routes (tool/agent RateLimiter exists) | Approve new middleware/defaults |
| A-5 | Security posture of 2026-12-03 `JARVIS_SECURITY_ASSESSMENT.md` P0/P1 list not re-audited; loopback API unauthenticated when no key; Tauri CSP broad `connect-src` | Re-audit/verify after approval |

## D. Distribution security (explicit approval required for defaults)

| ID | Blocker | Owner / gate |
|---|---|---|
| D-1 | Windows production code-signing certificate/SignPath thumbprint unset (`certificateThumbprint: null`); stable Windows builds paused | **Owner-owned** certificate/account |
| D-2 | macOS ad-hoc signing (`signingIdentity: "-"`), no notarization | **Owner-owned** Apple Developer identity |
| D-3 | Updater endpoint points to upstream `open-jarvis/OpenJarvis` release channel; `createUpdaterArtifacts: false`; updater key custody/provenance undecided | Owner decision |
| D-4 | Ollama sidecar/installer downloads unpinned without checksum (`download-ollama.sh:76`, `install.ps1:418–441`, `install.sh:642`); no license bundled | Approve integrity fix |
| D-5 | Fork installers clone upstream repo by default (`install.ps1:284–287`, `install.sh:16,233`) | Owner decision |
| D-6 | Uninstallation behavior undocumented/unverified; no built-in backup/restore; SQLite WAL/FK pragmas missing in sessions stores | Approve implementation scope |
| D-7 | Desktop bundle lacks license metadata/attribution; default Windows install executes unverified installer + compiles from source | Owner/legal review + approval |

## E. Privacy and analytics (explicit approval required for telemetry changes)

| ID | Blocker | Owner / gate |
|---|---|---|
| P-1 | Default analytics host bare-IP `https://34.231.106.201.sslip.io`; TLS/log/IP/retention control depends on external sslip.io/PostHog arrangement | **Approval required** (telemetry/distribution default) |
| P-2 | Built-in PostHog public ingestion key in source (documented write-only; value not reproduced); event-injection/ownership policy | Owner decision |
| P-3 | Frontend `posthog-js` lacks backend property allowlist; SDK may attach URL/browser metadata; receiving infra sees IPs; 365-day retention only receiving-side | **Approval required** (telemetry behavior) |
| P-4 | Leaderboard Supabase default URL in source + optional anon key; name/email collection; deletion/withdrawal path absent | Owner decision + privacy notice review |
| P-5 | `APP_VERSION` hardcoded `0.1.0` vs app `1.0.1` in frontend analytics | Normal small fix after approval |

## F. Verification / approval gate

| ID | Blocker | Owner / gate |
|---|---|---|
| V-1 | No scoped fix implemented yet; regression evidence not generated for fixes | Awaiting explicit owner approval |
| V-2 | Real-hardware/live acceptance items remain external (microphone, public PKI, production cert, cloud keys/budget) | Owner hardware/accounts |
| V-3 | Full attribution inventory requires resolving 155 Python + 81 Rust unknown licenses | Agent after approval |

## Minimum release gate checklist (before public distribution)

1. License metadata consistent; NOTICE/third-party attribution bundle generated and legally reviewed.
2. Credential storage secure by default (encrypted and/or OS store), migration safe and tested.
3. Error responses sanitized; API validation/contract consistent; HTTP rate limit in place.
4. Production code signing (Windows + macOS) and verified installer/updater integrity, pinned sidecars.
5. Analytics endpoint/consent/redaction choices approved; disclosure accurate; IP/retention addressed.
6. Backup/restore + uninstall documented/tested; WAL/FK pragmas applied.
7. Focused + security regression + backend + frontend + installer checks green with evidence.