# OJ-P27-M02 — P0 personal-use hardening report

**Scope:** P0-1 API contract/placeholder endpoints; P0-2 residual error leaks; P0-3 doctor false-FAILs (desktop anchors + vision probe); P0-4 2026-12-03 security assessment P0/P1 re-audit & residual fixes; P0-5 frontend professional cleanup; P0-6 built-in DB backup/restore CLI; P0-7 final regression/live checks/evidence.
**Date:** 2026-12-27 (UTC)
**Status:** Implemented, uncommitted on `ac90c996`. Public-release verdict remains **NOT RELEASE-READY** pending legal review and owner signing/release credentials (unchanged from B4–B6).

## P0-1 — API contract / placeholder endpoints

- `server/models.py`: `ChatCompletionRequest.model` defaults to `""` with `max_length=200`. Blank/omitted model falls back to `app.state.model` in `server/routes.py`; when neither exists the request fails closed with HTTP 400 `"No model specified and no default model is configured."` No placeholder model name is fabricated.
- `server/api_routes.py`: real skills persistence — GET lists skill names safely, POST validates skill path/TOML and uses the safe skill loader, DELETE removes only validated skill paths.
- `optimize` POST now returns HTTP 501 with an explicit message: `"Optimization runs are not available over the API yet; use `jarvis optimize run` from the CLI."` (Previously a placeholder-looking success shape.)
- Tests: `tests/server/test_api_routes.py`, `tests/server/test_routes.py` updated. **138 passed.**

## P0-2 — Residual error leaks

- `server/channel_bridge.py`: generic exception path now reports `failure_reason = "internal error"` (exception type and message removed from the client-visible reason).
- `server/webhook_routes.py`: Twilio generic exception path now sends `reason="internal error"`.
- `tests/server/test_channel_bridge.py` asserts `"internal error"` and the absence of `RAW_SECRET_MARKER` / `RuntimeError` / `engine down`.
- Results: bridge/sendblue/channel_turn **45 passed**; webhook routes/validation **16 passed**.

## P0-3 — Doctor false-FAILs (desktop anchors + vision probe)

- `tools/desktop.py`: stable observation **anchors** added (`_anchor_token`, `_observation_anchors`, `_anchors_contain`) for read-back verification — displays, window identity/title/app/pid/class/foreground/minimized/window_id, and focused-control identity. OCR text, accessibility elements, bounds, and z-order deliberately stay out of the anchors. The full `_observation_digest` is unchanged and still drives change detection (`wait_for_change`, observer, state-change detection); only passive-evidence verification (`_verify_observation_result`, `_verify_state_change`) falls back to anchor containment when the full digest differs. Fresh observations may contain extra anchors (transient windows tolerated); a missing/altered anchor still fails as a real change.
- Passive evidence carries `observation_anchors` (screen/understand/context); click/type/scroll/activate evidence carries `state_anchors_before`/`state_anchors_after`.
- `observability/status_registry.py`: vision probe default timeout 4s → 15s (matches `ocr_languages`); READY result cached 300s, DEGRADED/UNKNOWN cached only 15s (`_VISION_NEGATIVE_CACHE_SECONDS`), so a slow-but-healthy first probe no longer pins a false DEGRADED state for five minutes.
- Tests: 3 new anchor tests in `tests/tools/test_desktop_intelligence.py` + `test_vision_probe_timeout_and_negative_cache_policy`. Focused run (desktop intelligence + observer + status registry): **254 passed**.

## P0-4 — Security assessment re-audit (2026-12-03) & residual fixes

Re-audit verdict: findings 3.1/3.2/3.4/3.5/3.6/3.8 and S-1..S-12 were already fixed in code before this session (receipt-based `resolve_tool_result_verification` in all five serialisers; Fernet/keyring credentials; Windows DACL in `security/file_utils.py`; vault graceful `cryptography` import; TraceStore WAL/FK/rollback; `create_app` calls `enforce_bind_safety`; `enforce_tool_confirmation` wired; channels CONNECTED honesty; WhatsApp `npm.cmd` handling; no hardcoded PostHog `phc_` default key). Two real residual gaps were fixed here:

- `tools/code_interpreter_docker.py`: spec now `requires_confirmation=True` (parity with `code_interpreter`; `required_capabilities=["code:execute"]` already present and in the canonical map `security/capabilities.py:350`).
- Trust-tier self-assertion removed (a caller could previously stamp `trust="trusted"` on ingested content):
  - `connectors/pipeline.py`: parent metadata is stamped with `classify_document_trust(doc.content)` after merging caller metadata, and attachment chunks stamp `classify_document_trust(extracted)` overriding any inherited parent tier.
  - `connectors/store.py::store`: caller metadata may only assert `untrusted`; scanner-clean content with any other/absent tier is recomputed to `TRUST_AUTO`. The previous missing-trust branch that let a forged `trusted` survive is gone. Flagged/error/malformed scans → `untrusted`.
  - Rule: `trusted` = user-vouched only; generic store callers/connectors may only downgrade to `untrusted` or receive a recomputed `auto`.
- Tests added: docker spec confirmation+capability, pipeline trust stamping (never self-asserted `trusted`), store downgrade of caller-asserted `trusted` → `auto`.
- Focused: docker/confirmation/pipeline/attachments/store/knowledge_search **96 passed**. Broad `tests/security tests/connectors tests/core/test_credentials.py tests/traces tests/core/test_verification.py`: **1849 passed, 48 skipped, 5 deselected**. Counts noted: 40 builtin verifier registrations across `src/openjarvis/tools/`; no `phc_` hardcoded PostHog defaults found.

## P0-5 — Frontend professional cleanup

- `frontend/src/components/OptInModal.tsx`: removed the "Win a Mac mini" giveaway copy. Icon `Trophy` → `Share2`; title → "Sharing choices"; subtitle → "Choose what to share: anonymous usage analytics, and optionally your savings on the public leaderboard." Buttons → "Enable analytics & join leaderboard" / "Join leaderboard only". Analytics opt-in, leaderboard join/withdraw, and `deleteSavings` behaviour are unchanged (the backend had no separate giveaway logic).
- `OptInModal.test.tsx` updated; asserts no `Mac mini`/`giveaway` copy remains. **2 passed.**

## P0-6 — Built-in DB backup/restore CLI

- New `src/openjarvis/core/backup.py`:
  - `backup_databases()` — SQLite online backup API (`Connection.backup`) from a read-only source, `secure_mkdir` output, refuses to overwrite existing `.bak`/manifest files, writes `backup.manifest.json` (format `openjarvis-sqlite-backup` v1) with per-file SHA-256/bytes/`integrity_ok` via `PRAGMA quick_check`; partial writes are cleaned up on failure.
  - `restore_databases()` — validates manifest format/version and bare `.bak` filenames only, SHA-256 verifies every file before any write, refuses existing targets without `overwrite=True`, stages to `.restore-tmp` + sanity check + atomic replace, removes `-wal`/`-shm` sidecars.
  - `KNOWN_DATABASES = memory.db, telemetry.db, traces.db, history.db, audit.db, sessions.db, optimize.db, agents.db`. Credentials are explicitly out of scope.
- New `src/openjarvis/cli/backup_cmd.py`: `jarvis backup create OUTPUT_DIR [--db ...] [--yes]` and `jarvis backup restore MANIFEST [--overwrite] [--yes]`; safe-fail messages, exit 1 on failure. Registered in `src/openjarvis/cli/__init__.py`.
- `tests/core/test_backup.py` **8 passed**: manifest/consistency, refuse-overwrite, missing-db, round-trip, no-overwrite refusal, tampered-hash rejection before any write, CLI create/restore, CLI safe refusal.
- Note: `jarvis` shim rebuild failed while a `jarvis.exe` process held the file locked (`os error 32`); the CLI was verified via `.venv\Scripts\python.exe -X utf8 -m openjarvis.cli backup --help` (create/restore help shown correctly).

## P0-7 — Final regression & live checks

- Broad backend (`tests/server tests/security tests/connectors tests/deployment tests/analytics`): **2638 passed, 66 skipped, 5 deselected** (186s).
- Frontend `npm test`: **30 files / 174 tests passed**. `npx tsc --noEmit`: exit **0** (no build performed, so the pre-existing dirty `frontend/tsconfig.tsbuildinfo` was not touched further).
- Verifier-health chronological merge fix: `core/verifier_health.py::_observed_records` now sorts each verifier's merged history by record timestamp `t` after merging snapshots + in-memory records (previously pid filename order decided `history[-1]`, so an old mismatch from a high-pid process could shadow a newer recovery). Focused `test_verifier_health + test_verifier_health_recording + test_backup`: **33 passed**.
- Live `jarvis doctor` (after fix + one fresh verified desktop-context run, see below): **20 passed, 61 warnings, 0 failures**. Earlier runs: `20 passed, 60 warnings, 1 failures` — the single failure was `desktop_context.observation_digest FAILING` from one stale mismatch record (pid 38768, 2026-12-27T03:24:46Z, ~11h old, the only in-window record; no newer verified `desktop_context` outcome existed in any snapshot). Root cause was the P0-3 volatile-digest false-FAIL, not an ordering artefact.
- Fresh live verification: executed `desktop_context` once via `ToolExecutor` (read-only, no confirmation required). Result: `success=True`; receipt verification `VerificationStatus.VERIFIED` (`evidence={'state_read_back_matched': True}`); verifier-health then `UNKNOWN verified=1 failed=0` (graduates to HEALTHY after ≥3 verified samples per `MIN_HEALTHY_SAMPLES=3`, but no longer FAILING). Re-run doctor: **0 failures**.
- Live `jarvis health` (read-only): Overall `UNVERIFIED` — supervisor/component status UNKNOWN (stale runtime publisher ~5–10h), no active task; historical failures listed (TTS timeouts, unknown tool `tool_call`, verification_mismatch entries 2026-12-25/26). This is pre-existing runtime state, not a code failure of this session.
- Live config unchanged: `C:\Users\i7\.openjarvis\config.toml` remains 3,358 bytes, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`. Routing invariants unchanged (`qwen3.5:4b` blueprint main CPU-only, `qwen3.5:2b` fast lane default OFF, `qwen3.5:9b` explicit-only, offload 25/0/20). HEAD `ac90c996`; all work remains uncommitted/unpushed. Pre-existing dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` preserved. No secrets printed at any point.

## Residuals / not claimed

- Public release remains **NOT RELEASE-READY**: legal review/obligations (LGPL/GPL/MPL, upstream NOTICE/trademark, Ollama/model terms), `UNKNOWN` dependency attribution rows, production Windows SignPath/Authenticode credentials, macOS Developer ID/notarization, owner update channel + minisign key custody (updater stays disabled), and a Supabase project + RLS policy for real leaderboard deletion are all owner/external items.
- Live config drift (`intelligence.default_model = "qwen3.5:2b"` vs blueprint 4b) left untouched; owner decision required.
- Capture verifier (`_verify_capture_result`) still compares exact PNG SHA-256; a live clock/animation frame can still false-FAIL. Not changed this session (residual).
- Verifier-health snapshots from dead processes remain on disk until retention pruning; within the 24h window they are correctly classified, and stale mismatches age out of the window.
- Doctor warnings (61) are mostly stale-status UNKNOWNs from the runtime publisher being down — expected, not failures.