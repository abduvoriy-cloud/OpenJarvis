# OJ-P27-M02 — B3 Credential Protection Implementation Report

- Date (local): 2026-12-27 (Asia/Tashkent)
- Scope: owner-approved **B3 credential protection** for private/personal use
- Status: **IMPLEMENTED, UNCOMMITTED** — B4–B6 remain not approved; public-release verdict remains **NOT RELEASE-READY**
- Baseline HEAD: `ac90c996` (no commit or push performed)

## Goal

Protect saved tool/channel credentials and connector OAuth tokens at rest without breaking existing connector/frontend integrations, while keeping migration and backup/restore safe, opt-in, read-back-verified, and secret-free in output.

## Implemented controls

### 1. Encrypted-by-default storage and backend selection

- Core dependencies now include `cryptography>=43` and `keyring>=25`; `uv.lock` updated. The legacy `security-signing` extra remains as a compatibility alias.
- New environment override in `openjarvis.core.credentials`:
  - `OPENJARVIS_CREDENTIAL_BACKEND=auto` (default): prefer OS keyring when usable, fall back to encrypted file.
  - `file`: force encrypted-file storage and never probe the OS keyring.
  - `keyring`: prefer OS keyring with encrypted-file fallback.
  - Unknown values fail safe to `file`.
- Tool/channel credential store (`credentials.toml`):
  - OS keyring service `OpenJarvis Credentials`, username `tool:<tool_name>`; each section stored as canonical JSON.
  - File fallback uses Fernet encryption plus adjacent `credentials.toml.key` with owner-only permissions.
  - Legacy plaintext files remain readable for migration compatibility.
  - Malformed legacy plaintext is preserved as `.corrupt-<timestamp>`; an unreadable encrypted store is never renamed or overwritten.
  - Keyring writes are read back before a legacy file is retired; failed writes roll back newly created entries.
- Connector credential JSON files:
  - Whitelist of 18 secret-bearing connector files (Google/Gmail/Drive/Calendar/Contacts/Tasks, Strava, Spotify, Dropbox, GitHub notifications, Oura, Weather, Slack, Notion, Granola, IMAP/Gmail IMAP, Outlook). Non-secret `news_rss.json` is excluded.
  - OS keyring username `secret:<sha256-of-normalized-path[:32]>`.
  - A non-secret marker file `{"storage":"os-keyring"}` preserves existing `Path.exists()` / credential-resolution semantics.
  - Keyring-only entries are also readable even if the marker file is absent.
  - Legacy plaintext or encrypted files are migrated opportunistically after read-back verification; conflicts or failures leave the existing file untouched and roll back newly created keyring entries.
- Shared helpers: `load_secret_json`, `save_secret_json`, `delete_secret_json`.
  - Delete verifies OS-keyring removal before deleting a marker/file; if file deletion fails, the previous keyring value is restored.
- Connector integrations updated to use the secure helpers: `oauth.py`, `strava.py`, `spotify.py`, `github_notifications.py`, `oura.py`, `weather.py`, `google_tasks.py`.
- Deep-research setup token detection now uses `load_secret_json`, so encrypted files, keyring markers, and keyring-only entries are recognized; the interactive prompt uses the same validity check.
- `credential_store_status` retains its previous fields and adds `backend`, `keyring_available`, and `stored`. Doctor/status output uses the expanded contract.

### 2. Migration safety

- `jarvis credentials migrate` requires confirmation unless `--yes` is passed.
- Migration is read-only-safe on errors: existing files are left untouched on keyring conflict/failure.
- Tool credentials move to OS keyring when usable; otherwise they are encrypted to file when cryptography is available.
- Connector files are handled individually; unreadable/conflicting files are reported without secret values and left untouched.
- Read-back verification is performed before retiring any old representation.

### 3. Backup and restore

- `jarvis credentials backup OUTPUT` writes an encrypted JSON backup with a freshly generated adjacent `OUTPUT.key`.
- Existing output or key files are never overwritten.
- OS keyring entries are excluded by default and reported as `skipped_keyring`; `--include-keyring` is required to include them.
- `jarvis credentials restore BACKUP` validates the whole backup before writing, refuses to overwrite unless `--overwrite` is passed, and verifies read-back.
- CLI output is secret-free; prompts default to no.

### 4. Documentation and diagnostics

- `docs/user-guide/security.md` documents default encryption, OS keyring/fallback selection, the environment override, connector marker semantics, migration/backup/restore commands, failure modes, and status fields.
- Doctor and credentials CLI diagnostics expose storage backend and availability without printing secrets.

## Verification evidence

All tests used synthetic credential values only. Tests force `OPENJARVIS_CREDENTIAL_BACKEND=file` through `tests/conftest.py`; keyring tests inject an in-memory fake backend. No real Windows Credential Manager/OS keyring writes were performed.

1. Focused credential, deep-research, doctor, docs, weather, and packaging tests:
   - Command: `.venv\Scripts\python.exe -X utf8 -m pytest tests/cli/test_deep_research_setup.py tests/core/test_credentials.py tests/cli/test_credentials_cmd.py tests/docs/test_credentials_encryption_doc.py tests/cli/test_doctor_cmd.py tests/tools/test_weather.py tests/deployment/test_packaging.py -q --tb=short`
   - Result: **208 passed, 2 warnings** in 30.52 s.
2. Broad server/security/connector regression:
   - Command: `.venv\Scripts\python.exe -X utf8 -m pytest tests/server tests/security tests/connectors -q --tb=short`
   - Result: **2440 passed, 48 skipped, 5 deselected, 975 warnings** in 131.31 s.
3. New regression coverage for deep-research setup:
   - Encrypted connector credential file detection (plaintext absent on disk).
   - Keyring marker and keyring-only entry detection.
   - Interactive prompt recognizes keyring-only credentials and does not ask to reconnect.

## Integrity and boundary checks

- Live config `C:\Users\i7\.openjarvis\config.toml`:
  - SHA-256: `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`
  - Size: **3,358 bytes**
  - Unchanged by B3 work.
- Routing invariants remain unchanged (no routing/offload/config source files modified by B3):
  - `qwen3.5:4b` remains the default/blueprint main tier (CPU-only offload 0).
  - `qwen3.5:2b` fast lane remains opt-in; `enable_fast_lane=False` by default.
  - `qwen3.5:9b` remains explicit-escalation only.
  - Measured offload map remains `qwen3.5:2b:25`, `qwen3.5:4b:0`, `qwen3.5:9b:20`.
- Pre-existing dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` were left untouched.
- No live migration, backup, or restore was run against owner credential files.
- All B3 changes remain uncommitted and unpushed.

## Limits and follow-ups

- B4 licensing/attribution requires legal review; B5 code signing/notarization/public PKI and B6 privacy/analytics remain unapproved/out of scope.
- Real OS-keyring interoperability is exercised only through an in-memory fake in the automated suite; the production default uses the local OS keyring when available and falls back to encrypted files. Actual behavior depends on the machine's keyring configuration.
- Encrypted-file storage security relies on protecting the adjacent `.key` sidecar and owner-only file permissions; backups rely on keeping the backup key separate/controlled.
- No absolute security guarantee is claimed.
