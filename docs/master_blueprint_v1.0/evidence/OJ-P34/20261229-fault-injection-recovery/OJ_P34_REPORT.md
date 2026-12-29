# OJ-P34 — Error Recovery / Fault-Injection Verification (Scenario 16)

- **Date:** 2026-12-29 (UTC)
- **Status:** PASS (isolated / injected fault-injection and error-recovery scope)
- **Not verified:** live crash/kill/network/disk/host-pressure fault injection, live resource admission/policy tuning, live backup/recovery kit creation, and all prior owner-permission / external items. Whole-ecosystem Personal Production-Ready is NOT claimed; no completion percentage is invented.
- **Baseline:** uncommitted working tree on HEAD `ac90c99636d58c8103efd45b4e0274fc5a835dd7`, branch `main`, staged 0, dirty/untracked 195 preserved.
- **Scope:** isolated temporary `OPENJARVIS_HOME`, in-process FastAPI `TestClient`, deterministic workflow/computer stores, fake engines/agents and fixture desktop backends. No live config edit, no live Ollama/wake/Gmail/backup/EXE/user-data session, no external network calls.

## What was verified

### Defects found by the fault-injection probe and fixed

1. **HTTP non-streaming chat unexpected failures returned plain-text 500.**
   - `src/openjarvis/server/routes.py`: wrapped the `asyncio.to_thread` calls for `_handle_direct` and `_handle_agent` so `HTTPException` is re-raised, while generic exceptions are logged server-side via `internal_error_detail(500, exc, context="Chat completion failed")` and returned as `HTTPException(500, detail="Internal server error.")` (JSON `{"detail":"Internal server error."}`).
   - Result: direct and agent failures no longer leak backend exception text to clients, the server stays alive, and the next request succeeds (200).
2. **CLI `jarvis ask` escaped raw generic engine/agent exceptions (RuntimeError/traceback).**
   - `src/openjarvis/cli/ask.py`: added generic `except Exception` handlers in both the agent and direct paths (after existing `EngineConnectionError` / `EngineContextLengthError` / `ClickException` handling), printing sanitized `Engine error:` / `Agent error:` lines via `redact_text(..., max_length=400)`, recording the sanitized error for direct model health, and exiting with code 1.
   - Result: connection, context-length, and generic failures all exit 1 cleanly with no traceback; credential-shaped values are redacted (`api_key=[REDACTED]`).
3. **Computer execution receipts could retain credential-shaped exception text.**
   - `src/openjarvis/computer/engine.py`: `_execute_step` now applies `redact_text` (credential patterns) in addition to existing typed-input secret redaction to `failure_reason`, `verification.reason`, and result `message`/`error`/`reason`; the plan-level `failure_reason` and the generic outer action-exception branch are also redacted. Handler failures still become an honest FAILED action/plan receipt rather than crashing the run.
   - Result: a backend raising `RuntimeError("backend exploded api_key=sk-...")` yields FAILED action/plan with `api_key=[REDACTED]` and no raw token anywhere in the receipt JSON.

### Existing recovery behavior confirmed by the probe (8/8 scenarios `ok=true`)

- **Workflow stale RUNNING condition:** recovered as safely retryable, run SUCCEEDED, attempts 2, `recovery_count` 1.
- **Workflow stale RUNNING agent:** blocked as NEEDS_REVIEW with 0 execution calls; blank approval refused; explicit approval resumes once (attempts 2).
- **Workflow VERIFYING crash:** finalized from the persisted result without replay (0 calls, final output `public`, SUCCEEDED).
- **Workflow cancellation:** cancel during run stops subsequent steps; resume of a cancelled run is refused without re-execution (covered by regression test).
- **Computer interrupted EXECUTING plan:** marked UNVERIFIED with honest failure reason, not auto-resumed (0 actions); duplicate run refused.
- **Computer backend exception:** action/plan FAILED honestly, credential-shaped message redacted.
- **HTTP failures:** non-streaming direct/agent return sanitized JSON 500 and recover on the next request; streaming emits a generic error event + `[DONE]` without leaking details and recovers; memory submission failure does not fail the reply.
- **CLI error paths:** connection, context-length, and generic failures exit 1 cleanly without traceback; credential-shaped text redacted.
- **Backup integrity:** tampered ciphertext detected (`sha256 mismatch`), restore refused, live DB bytes intact; wrong/invalid key refused (`key file is not a valid Fernet key` / key_id mismatch).

## Files changed in P34

| File | Purpose |
| --- | --- |
| `src/openjarvis/server/routes.py` | Structured sanitized JSON 500 for unexpected non-streaming chat failures in direct and agent paths; `HTTPException` passthrough. |
| `src/openjarvis/cli/ask.py` | Generic exception handling with sanitized output and exit 1 in agent and direct `ask` paths. |
| `src/openjarvis/computer/engine.py` | Credential-pattern redaction for action/plan failure reasons, verification reasons, and result messages from backend exceptions. |
| `tests/integration/test_error_recovery_fault_injection.py` | New 13-test isolated fault-injection / recovery suite (workflow, computer, HTTP, CLI, backup). |

Files confirmed unchanged by the probe/regression suite: `src/openjarvis/workflow/engine.py`, `src/openjarvis/workflow/state.py`, `src/openjarvis/core/backup.py`, `src/openjarvis/observability/redaction.py`, and the 8 frozen OJ-P33 evidence files (hash-verified intact).

## Tests run

- **New P34 suite:** `tests/integration/test_error_recovery_fault_injection.py` — **13 passed, 29 warnings in 13.67 s** (`p34_tests.txt`).
- **Fault-injection probe:** `probe.py` → `probe_out.json` — **8/8 scenarios `ok=true`**; HTTP direct/agent first 500 JSON with no leak and second 200; CLI generic exit 1 with credential redaction; computer receipt `leaks_secret=false`, `credential_redacted=true`.
- **Affected targeted suite:** workflow, computer, recovery channels/speech, server routes/resource/team routes, orchestration scheduler/resource admission, backup/key recovery, CLI ask tests, executor/team resource admission, resource manager — **626 passed, 2 skipped, 581 warnings in 97.64 s** (`affected_tests.txt`).
- **Lint:** `ruff check` on the new test file passes after import sorting/unused-import cleanup; changed source regions introduced no new ruff findings (pre-existing line-length/import warnings remain elsewhere in the dirty tree).

## Regression / limitations

- Full backend suite was not re-run end-to-end in P34; P33's full-suite baseline before P34 fixes was 16,533 passed / 6 failed / 211 skipped, with the 5 stale tests/doc fixed in P33 and the environment-sensitive desktop live pointer test left unchanged. P34 changes are confined to the three source files and one new test file; 626 affected tests pass.
- The 2 skipped tests in the targeted run are pre-existing skips in the selected suites.
- Live fault injection (kill/crash/network outage/disk full/host pressure), live admission enforcement and policy tuning, live backup/recovery kit creation, real microphone/wake/barge-in, live Gmail/iPhone/cloud keys, Tauri EXE replacement/native visual acceptance, signing/update channel, legal/licensing, Supabase RLS, camera hardware (0 devices), public PKI, `default_model=qwen3.5:2b` drift, and live health unknown-outcome reduction remain NOT VERIFIED / owner-permission items.
- Direct chat / CLI resource admission extension remains outside P34 scope.

## Security implications

- Unexpected HTTP chat failures no longer expose backend exception text to clients; full traceback stays in server logs only.
- CLI generic failures surface a single redacted, length-bounded line and exit 1 instead of a traceback; credential-shaped values are stripped by the shared redaction helper.
- Computer receipts redact both typed-input secrets and credential patterns from exception-derived fields.
- No authentication, credential storage, live config, or user data was modified; tests use synthetic token `sk-abcdefghijklmnopqrstuvwx` only in memory.

## Guardrails

- Live config unchanged: 3,358 bytes, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`.
- Live Ollama PIDs `[13928, 36732]` and wake-related PIDs `[15880, 26680, 41132]` unchanged (read-only check).
- HEAD `ac90c99636d58c8103efd45b4e0274fc5a835dd7`, branch `main`, staged 0, dirty/untracked 195 preserved.
- No commit/push/stage/reset/clean/checkout/restore; no live services, credentials, backups, or user data touched.
- OJ-P33 evidence manifest verified: 8/8 files intact, 0 mismatches.

## Evidence

`docs/master_blueprint_v1.0/evidence/OJ-P34/20261229-fault-injection-recovery/`

- `OJ_P34_REPORT.md` — this report
- `acceptance_summary.json` — machine-readable summary
- `guard_checks.json` — guard/live-state/file hash checks
- `probe.py`, `probe_out.json` — fault-injection probe script and result
- `p34_tests.txt` — new P34 regression suite log
- `affected_tests.txt` — targeted affected-suite log
- `manifest.json` — evidence file sizes and SHA-256 hashes
