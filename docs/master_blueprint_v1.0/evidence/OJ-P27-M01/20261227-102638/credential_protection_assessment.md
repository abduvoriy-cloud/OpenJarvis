# OJ-P27-M01 — Credential protection assessment

- **Date (UTC):** 2026-12-27
- **Method:** read-only inspection of `src/openjarvis/core/credentials.py`,
  `src/openjarvis/security/file_utils.py`, `src/openjarvis/connectors/oauth.py`,
  `src/openjarvis/cli/doctor_cmd.py`, `src/openjarvis/observability/redaction.py`,
  `src/openjarvis/analytics/redaction.py`, `src/openjarvis/security/credential_stripper.py`,
  `frontend/src-tauri/Cargo.toml`, `frontend/src-tauri/src/lib.rs`, `pyproject.toml`, and a
  status-only call to `credential_store_status()`.
- **Safety:** no credential value was read, printed, copied, or modified. The audit environment
  has no `credentials.toml` or `credentials.toml.key` file; the status probe only reported
  presence/booleans. No migration was performed.

## 1. Current credential storage design

| Store | Location | Protection | Encryption at rest | Notes |
|---|---|---|---|---|
| Tool / channel credentials (Python) | `~/.openjarvis/credentials.toml` | Owner-only permissions: real Windows DACL via `security/file_utils.py::restrict_to_current_user`; `0o600` on POSIX | **Only when optional `cryptography` is installed** — file becomes a Fernet token with adjacent key `credentials.toml.key` (also owner-only). Otherwise plaintext TOML. | Same path for both formats; reading is format-agnostic (Fernet token decrypted with key; otherwise parsed as TOML and encrypted on next save). |
| OAuth connector tokens | via `connectors/oauth.py` `save_tokens` → `secure_write_json` | Owner-only permissions | **No** — plaintext JSON with owner-only ACL/mode, not Fernet and not OS keyring | Separate from `credentials.toml`. |
| Desktop cloud inference credentials (Rust/Tauri) | OS credential store via `keyring` v3 (`frontend/src-tauri/Cargo.toml` target deps: `apple-native`, `windows-native`, `sync-secret-service`+`crypto-rust`); service name `OpenJarvis Cloud Keys` (`frontend/src-tauri/src/lib.rs:2173`) | OS-managed (Windows Credential Manager / macOS Keychain / Linux Secret Service) | OS store | `get`/`delete_credential`/`set_password` wrappers at `lib.rs:2255–2294`. Only for desktop cloud inference credential flow; Python tool/channel store does not use it. |
| CLI vault (separate) | `vault.enc` / `.vault_key` | Separate encrypted store for ad-hoc secrets (documented in `docs/user-guide/security.md`) | Own key file | Not the store read by `inject_credentials()` / Settings UI. |

## 2. Default install security (the key gap)

- `cryptography>=43` is declared **only** in the optional extra `security-signing`
  (`pyproject.toml:193`). It is not in `[project].dependencies`, `server`, `desktop`, or `voice`
  extras. Therefore a default `pip install` / `uv sync` without that extra writes tool and channel
  credentials in **plaintext TOML** (albeit owner-only ACL/mode).
- The code is honest about this: `credential_store_status()` reports `encrypted: False` with
  `crypto_available: False`, and `jarvis doctor` (`cli/doctor_cmd.py:482+`) reports
  "Stored in plaintext"; `_CRYPTO_MISSING` guidance tells the user `uv sync --extra security-signing`.
- `_load_writable` refuses to overwrite an unreadable/undecryptable store; malformed plaintext is
  renamed to `.corrupt-<timestamp>` (safety against destroying the only copy). Encrypted stores
  that cannot be decrypted are never renamed or overwritten.
- Observed in the audit environment: `cryptography` installed (`crypto_available=True`),
  `keyring` **not** installed in Python; no `credentials.toml`/`.key` exists; status
  `encrypted=False` (no store yet). No live plaintext secret file was found here, but that does not
  change the default-install packaging gap.
- Python credential writes are thread-locked and set `os.environ` on save for immediate effect;
  `get_tool_credential` / `inject_credentials` also fall back to environment variables.

## 3. Encryption-at-rest caveat

- The Fernet key is stored **next to** the encrypted store (`credentials.toml.key`) with the same
  owner-only permissions. That protects against casual plaintext exposure and accidental plaintext
  in backups/screenshots, but **not** against a process/user running as the same account or a copy
  of the whole `~/.openjarvis` directory (both ciphertext and key travel together). It is not
  equivalent to an OS-backed credential store or hardware-backed key store.
- Therefore moving secrets to the OS credential store is the stronger design, especially for
  Windows desktop distribution (the Rust side already has `keyring` for cloud credentials).

## 4. Secret redaction in logs and errors

- Redaction helpers exist: `observability/redaction.py`, `analytics/redaction.py`,
  `security/credential_stripper.py`, with tests (`tests/observability/test_redaction.py`,
  `tests/analytics/test_redaction.py`, `tests/security/test_credential_stripper.py`).
- **Gap:** server error paths forward raw exception strings directly to clients
  (`server/routes.py:1019–1036,1356–1373`; `agent_manager_routes.py` `detail=str(exc)`), bypassing
  any redaction. If an exception message contains a secret or credential-bearing URL, it would be
  disclosed (see `security_findings.md` SF-01/SF-02).
- Coverage of logging redaction across all modules (e.g. whether every logger applies
  redaction, or whether third-party library logs can include tokens) was **not exhaustively
  verified** in this pass.

## 5. Credential access boundaries

- HTTP API auth: `AuthMiddleware` (constant-time Bearer comparison) only when
  `OPENJARVIS_API_KEY` is set; loopback default is unauthenticated. Non-loopback bind requires a
  key (`enforce_bind_safety`). Any local same-user/local-machine caller can reach an unkeyed
  loopback API.
- Credential store files are not returned by inspected API routes; credentials are injected into
  tool/channel execution server-side and via environment variables. API responses that echo
  credentials or full config were **not** exhaustively audited in this pass.
- Desktop OS-store boundary (`keyring`) is separate from the Python store; a single-user desktop
  flow may have two credential locations (OS keyring for cloud inference keys, file store for
  tool/channel keys). That is a UX/consistency and attack-surface consideration.

## 6. Backup and restore security

- No generic/automated backup implementation was found in `src/`, `deploy/`, or `scripts/`
  (only manual runbook references; P26 noted same). `docs/user-guide/data-boundary-scan.md` lists
  local stores including `credentials.toml`.
- Because the Fernet key is stored alongside the encrypted file, a plain directory backup of
  `~/.openjarvis` copies both ciphertext and key and preserves neither protection if the backup
  is stored elsewhere. Backups must rely on OS/user ACLs or be separately encrypted; no tooling
  enforces this today.
- Restore behaviour (partial file restore, key/ciphertext mismatch, corrupt store handling) has
  safety guards in `credentials.py` for unreadable stores, but no user-facing backup/restore
  workflow was verified.
- OAuth token JSON is copied in plaintext in any directory backup.

## 7. Proposed scoped fixes (NOT implemented; explicit owner approval required)

Per mission rules, changes involving **credential migration** need explicit approval before any
implementation. No secrets will ever be printed during migration.

1. **Make encryption the default for new installs:** move `cryptography` from optional
   `security-signing` to core/default dependencies (or bundle it in desktop/server extras) so
   default installs get Fernet-at-rest; keep plaintext compatibility read path and honest doctor
   reporting. (Packaging/licensing review needed — cryptography is Apache-2.0 OR BSD-3-Clause per
   metadata.)
2. **OS credential store integration (Python):** add `keyring` as a Python dependency and use the
   OS store (Windows Credential Manager, macOS Keychain, Linux Secret Service) for tool/channel
   credentials and connector OAuth tokens where available, with encrypted-file fallback and
   environment override preserved. Note: `keyring` is not currently installed in the Python env.
3. **One-time safe migration:** on opt-in or first use after upgrade, read the existing store
   in memory, write entries to the OS store, verify read-back, and only then remove/retire the old
   file/plaintext; never log or print secret values; no partial destructive delete on failure; keep
   `.corrupt-*` safety semantics. Design must be reviewed and approved before coding.
4. **Sanitize error surfaces:** together with SF-01/SF-02, ensure exception strings are redacted
   before any client/log emission.
5. **Backup/restore documentation + tooling:** document secure backup of `~/.openjarvis`
   (including key/ciphertext coupling and OS-store backup semantics), and add a safe backup/restore
   command or documented procedure.
6. **Tests:** migration/rollback/redaction tests must use synthetic secrets only; run focused
   credential tests + full backend suite after implementation.

## 8. Not verified

- No migration or secret read was performed; no existing credential files were opened.
- No end-to-end Windows Credential Manager call was exercised (Rust `keyring` code inspected only).
- No live API auth matrix test, no full logging review, no backup/restore rehearsal.