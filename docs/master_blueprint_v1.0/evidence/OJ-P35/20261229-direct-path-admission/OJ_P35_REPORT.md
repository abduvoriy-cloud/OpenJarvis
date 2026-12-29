# OJ-P35 — Resource Admission for Direct HTTP Chat and CLI `jarvis ask`

**Mission:** OJ-P35 (post-v1.0)
**Date:** 2026-12-29
**Status / verdict:** **PASS** (isolated/injected resource-admission scope on direct HTTP chat and CLI `jarvis ask`; live host-pressure admission, live policy tuning, and owner-permission/external items **NOT VERIFIED**).

## Scope and guardrails

- Work performed on the uncommitted working tree, HEAD `ac90c99636d58c8103efd45b4e0274fc5a835dd7`, branch `main`, staged count 0. No commit, push, stage, reset, clean, checkout, or restore was performed; pre-existing dirty/untracked work was preserved.
- Live `C:\Users\i7\.openjarvis\config.toml` was only read for a guard hash check and remained 3,358 bytes, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`.
- No live service, Ollama process, wake listener, credential store, backup, account, Tauri EXE, microphone, or user data was started, stopped, modified, or opened. Tests/probes used isolated temp `OPENJARVIS_HOME`, in-process FastAPI `TestClient`, fake engines/agents, and injected `ResourceManager` fake probes; no external network calls were made.
- OJ-P33 evidence (8 files) and OJ-P34 evidence (7 files) were hash-verified intact and left untouched.

## Implementation summary

### 1. HTTP chat route (`src/openjarvis/server/routes.py`)

- Added `_CHAT_RESOURCE_TIMEOUT_S = 5.0` and `_chat_resource_manager(request)`:
  - `app.state.resource_manager is False` opts out (returns `None`);
  - an injected non-`None` manager is used directly;
  - otherwise the process-wide `get_resource_manager()` is used, and manager resolution failure degrades to no admission (best effort).
- Added `_is_resource_admission_error` and `_resource_admission_detail`; refusal detail is credential-redacted via `redact_text(max_length=240)` and returns `"Resource temporarily unavailable: <sanitized message>"`.
- Non-streaming `/v1/chat/completions` (direct `_handle_direct` and agent `_handle_agent` worker-thread calls) now executes inside one admission slot via `_run_with_resource_admission(manager, timeout_s, fn, ...)`. Admission refusals return HTTP 503 JSON `{"detail": "Resource temporarily unavailable: ..."}`; `HTTPException` passes through; other failures keep the P34 structured credential-free JSON 500 behavior.
- Streaming chat (`stream: true`: direct, agent, and client-supplied-tools paths) now acquires the admission slot before returning the SSE response; refusal returns HTTP 503 JSON before the stream generator runs. On success the response is wrapped in `_AdmissionGatedStreamingResponse`, a `StreamingResponse` subclass that releases the slot exactly once in `finally` on normal completion, cancellation, send failure, or early pre-body failure. Inner headers and background are preserved.

### 2. CLI `jarvis ask` (`src/openjarvis/cli/ask.py`)

- Added `RESOURCE_ADMISSION_TIMEOUT_S = 5.0`, `_resolve_ask_resource_manager()` (monkeypatchable resolver around `get_resource_manager()`, degrading to `None` on failure), `_ask_resource_admission()` context manager, `_is_resource_admission_error()`, `_RESOURCE_BUSY_GUIDANCE`, and `_print_resource_refusal(exc, console)`.
- Agent path: `_run_agent(...)` and its `browser_session_scope()` now execute inside `_ask_resource_admission()`. An admission refusal prints redacted `Resource error:` plus the busy/retry guidance and exits 1, without invoking `_run_agent`, without recording a model-health failure, and without printing the misleading `hint_no_engine()` hint.
- Direct path: the `console.status("Generating...")` vision/direct-generation block now executes inside `_ask_resource_admission()`. An admission refusal prints redacted `Resource error:` plus guidance and exits 1 without calling `engine.generate`, without recording a direct model-health failure, and without the unreachable-engine hint.
- Preexisting connection/context/`ClickException` and P34 generic-error handling remain intact; resource refusals are detected before the generic `Engine error:`/`Agent error:` path.

### 3. New tests (`tests/integration/test_resource_admission_direct_paths.py`)

16 isolated tests covering:
- non-streaming direct and agent low-memory refusal (503, engine/agent not called, active slots 0);
- recovery after refusal with slot release;
- busy timeout (503) using a held slot and monkeypatched timeout;
- streaming direct refusal (stream not started, slots 0) and success (`data: [DONE]`, slots released);
- streaming client-tools refusal and admitted success; streaming agent refusal and success;
- release when the streaming response fails before body iteration / client disconnect;
- `app.state.resource_manager = False` opt-out and redaction of injected credential-shaped refusal details;
- CLI direct and agent low-memory refusal (exit 1, `Resource error:`, no engine/agent call, no unreachable-engine hint, slots 0);
- CLI direct and agent admitted success with slot release; CLI busy timeout refusal.

## Probe / verification

Isolated probe `probe.py` executed against the working tree and produced `probe_out.json` with **7/7 scenarios `ok=true`**:

| Scenario | Result |
|---|---|
| HTTP non-streaming direct low memory | 503, engine calls 0, active slots 0 |
| HTTP non-streaming agent low memory | 503, agent calls 0, active slots 0 |
| HTTP refusal then recovery | first 503, active 0; second 200 `recovered`, engine calls 1, active 0 |
| HTTP streaming success | 200 SSE with `[DONE]`, stream calls 1, active 0 |
| CLI direct refusal | exit 1, `Resource error:` visible, no misleading engine hint, engine calls 0, active 0 |
| CLI agent refusal | exit 1, `Resource error:` visible, agent calls 0, active 0 |
| CLI recovery success | exit 0, `pong`, engine calls 1, active 0 |

## Tests run and results

1. **New focused suite:** `pytest tests/integration/test_resource_admission_direct_paths.py -q` → **16 passed, 75 warnings in 13.61 s** (`p35_tests.txt`).
2. **Affected targeted regression:** new suite + P34 fault-injection suite + server routes/resource/team-resource routes + CLI ask agent/model-health/context/memory tests + orchestration dependency-scheduler/resource-admission tests + executor/team resource-admission tests + resource-manager tests → **251 passed, 653 warnings in 78.02 s** (`affected_tests.txt`).
3. **Broader server + remaining CLI ask regression:** `pytest tests/cli/test_ask_e2e.py tests/cli/test_ask_orchestration_surface.py tests/cli/test_ask_research_model.py tests/cli/test_ask_router.py tests/cli/test_ask_vision.py tests/server -q` → **881 passed, 1 failed, 993 warnings in 274.78 s** (`server_cli_tests.txt`).
   - The single failure is `tests/server/test_live_status_routes.py::test_speech_section_handles_missing_config` (`assert section["tts"]["available"] is False` observed `True`). It reproduces alone, is caused by this host now discovering an available TTS backend from `_tts_probe("")`, and is unrelated to P35's admission changes; it was not modified in this mission to avoid scope creep. It is recorded as an environment-sensitive pre-existing test failure alongside the previously accepted desktop pointer test.
4. **Static checks:** `py_compile` passed for changed source and the new test file; `ruff check tests/integration/test_resource_admission_direct_paths.py` passed clean. Existing pre-existing ruff findings (long lines/import ordering) elsewhere in `routes.py`/`ask.py` were not introduced by this mission.

## Changed files

| File | Bytes | SHA-256 |
|---|---:|---|
| `src/openjarvis/server/routes.py` | 85768 | `c2720cad5f11d89c25242b3a05ab15d5c2cfd645bc439fc210e051d2becffae4` |
| `src/openjarvis/cli/ask.py` | 93764 | `872cc0b784e48db8c179f3ed6de664cd6a33473c0be738d7b04f31c7d07bc7f6` |
| `tests/integration/test_resource_admission_direct_paths.py` | 16192 | `bc75a2b565f928f27ff20956ca8e2bc2808c84e6cd2715a150e07707e69f5bfe` |

Also appended an OJ-P35 section to `docs/master_blueprint_v1.0/POST_V1_0_STATUS.md` and wrote this evidence directory. P34 files `src/openjarvis/computer/engine.py` and `tests/integration/test_error_recovery_fault_injection.py` were unchanged by P35.

## Security implications

- Resource-refusal messages returned to HTTP clients and printed by CLI are credential-redacted and length-bounded; raw backend exception text is not exposed.
- Admission refusal is distinct from engine failure: HTTP returns 503 JSON (not generic 500) and CLI exits 1 with `Resource error:` without a misleading unreachable-engine hint or a false model-health failure.
- Streaming admission is released on every exit path including pre-body send failure/cancellation, preventing slot leaks under client disconnects.
- No authentication, credential, authorization, live configuration, network, or user-data behavior was changed.

## Limitations / NOT VERIFIED

- Live host-pressure enforcement and live resource-policy tuning remain **NOT VERIFIED**; deterministic refusals use injected `ResourceManager` fake probes.
- CLI `--research` mode and non-chat server routes/WebSockets were not wrapped in P35 (outside the direct chat/CLI ask direct+agent scope).
- Full backend suite was not re-run end-to-end in P35; P33 baseline before P34/P35 fixes was 16,533 passed / 6 failed / 211 skipped (5 stale P33 tests/doc fixed, desktop live pointer test unchanged). P35 ran 251 affected tests plus 882 server/CLI tests as logged above.
- Prior owner-permission/external blockers remain NOT VERIFIED: live Tauri EXE replacement/native visual acceptance; live backup/recovery kit creation; real mic/wake/barge-in/live voice latency; live Gmail/calendar; live iPhone/Android/tablet LAN/TLS handoff; real cloud keys/providers; real-LLM multi-role team latency/residency; live OS notifications/scheduler daemon; live health unknown-outcome reduction; legal/licensing, signing/update channel, Supabase RLS, camera hardware 0, public PKI, `default_model=qwen3.5:2b` drift, stale live Tauri EXE.
- Environment-sensitive test failures observed but not modified: desktop live pointer test (accepted unchanged prior baseline) and `test_live_status_routes.py::test_speech_section_handles_missing_config` (host TTS backend discovery).

## Guard checks (at capture)

- Live config unchanged: 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`.
- Read-only process snapshot: Ollama PIDs `[13928, 36732]`, wake-related PIDs `[15880, 26680, 41132]`.
- Git: HEAD `ac90c99636d58c8103efd45b4e0274fc5a835dd7`, branch `main`, staged 0, dirty/untracked count recorded in `guard_checks.json`.
- OJ-P33 evidence: 8/8 manifest files intact; OJ-P34 evidence: 7/7 manifest files intact.

## Evidence index

`docs/master_blueprint_v1.0/evidence/OJ-P35/20261229-direct-path-admission/`:
`OJ_P35_REPORT.md`, `acceptance_summary.json`, `guard_checks.json`, `probe.py`, `probe_out.json`, `p35_tests.txt`, `affected_tests.txt`, `server_cli_tests.txt`, `manifest.json`.
