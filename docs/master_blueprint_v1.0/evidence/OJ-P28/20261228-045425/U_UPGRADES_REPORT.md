# Post-v1.0 reliability upgrades U1–U5

- **Recorded:** 2026-12-28 (UTC), consolidated into evidence after implementation; work was done before the OJ-P28 mission on the same uncommitted baseline HEAD `ac90c996`.
- **Scope:** incremental post-v1.0 hardening within the existing `Master Development Blueprint v1.0`; no competing roadmap, no live config/routing/voice/startup changes.
- **Live config:** unchanged 3,358 bytes, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; pre-existing dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` preserved.

## U1 — Backup verify/list + restore

- Built-in SQLite backup CLI in `src/openjarvis/core/backup.py` and `src/openjarvis/cli/backup_cmd.py` with commands `create`, `verify`, `list`, `restore`.
- `verify` checks manifest hashes + SQLite integrity without restoring; `restore` restores databases from a backup manifest (with explicit overwrite handling).
- Live evidence: backup created and verified in `C:\Users\i7\AppData\Local\Temp\opencode\jarvis-backup-upgrade` (6 `.bak` databases + manifest, all verified OK); isolated round-trip in `oj-p28-backup-rt`: 1 backup created (`memory.db.bak`), verify ok=true, list count 1, restore overwrote `memory.db`, marker `roundtrip-marker-42` read back successfully.
- Regression tests: `tests/core/test_backup.py` (plus `tests/cli/test_backup_cmd.py` coverage where present in the suite).

## U2 — Two-tier screen capture verifier

- Implemented in `src/openjarvis/tools/desktop.py`:
  - Tier 1: exact SHA-256 match of the captured PNG.
  - Tier 2: local perceptual token — PNG decoded with std-lib `zlib`/`struct`, luminance downscaled to a 32×32 grid, quantized gray-level hash compared with ≤2% difference tolerance, so volatile pixels (caret, clock) do not cause false verification failures.
- Regression tests: `tests/tools/test_desktop_intelligence.py`.

## U3 — Doctor/health JSON

- **Skipped** intentionally: doctor/health JSON diagnostics already existed in the baseline; no duplicate implementation was added.

## U4 — Server version/uptime endpoints

- Added real endpoints (no placeholders):
  - `GET /healthz` → `{"status":"ok","version":"..."}`
  - `GET /api/version` → `{"version":"...","name":"openjarvis"}`
  - `GET /v1/info` → model, agent, engine, version, `uptime_seconds`
- Implemented in `src/openjarvis/server/routes.py` (healthz/version) and server info wiring.
- Live smoke (isolated `OPENJARVIS_HOME`, port 8138, process terminated after probe): `/healthz` 200, `/api/version` 200, `/v1/info` 200 with `model:"qwen3.5:4b"`, `engine:"ollama"`, `version:"1.0.5.dev371+gad50f18f.d20261225"`, `uptime_seconds:4.398`.
- Note: the first smoke on port 8137 exposed the pre-existing default-model fallback selecting `nomic-embed-text:latest`; fixed under OJ-P28 (`_resolve_server_model` filters embedding-only models) and verified by the second smoke.
- Regression tests: server route tests (4 passed in the U run).

## U5 — AdminPanel version display

- `frontend/src/components/Desktop/AdminPanel.tsx` displays `serverInfo?.version || __APP_VERSION__`, populated from `package.json` via Vite `define`.
- Frontend verification: `npm test -- --run` → 30 files / 174 tests passed; `npx tsc --noEmit` exit 0 (also re-run for OJ-P28).

## Verification summary for U work

- `pytest tests/core/test_backup.py tests/tools/test_desktop_intelligence.py` → **231 passed** (U run).
- Server U tests → **4 passed**.
- Earlier broader U regression → **1070 passed** (`upgrade-tests.txt` in temp evidence).
- Frontend → **30 files / 174 tests passed**; `tsc --noEmit` exit 0.
- Live doctor: 16 passed, 64 warnings, 0 failures.
- No unit test is treated as full end-to-end proof; live checks above are explicitly listed and any unverified areas remain documented in the OJ-P28 report.