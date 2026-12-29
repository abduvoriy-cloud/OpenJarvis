# OJ-P36 - Resource Admission for WebSocket Chat, Research SSE, and CLI --research

**Mission:** OJ-P36 (post-v1.0)
**Date:** 2026-12-29
**Status / verdict:** **PASS** (isolated/injected resource-admission scope for WebSocket `/v1/chat/stream`, research SSE `/api/research`, and CLI `jarvis ask --research`; live host-pressure admission, live policy tuning, and owner-permission/external items **NOT VERIFIED**).

## Scope and guardrails

- Work performed on the uncommitted working tree, HEAD `ac90c99636d58c8103efd45b4e0274fc5a835dd7`, branch `main`, staged count 0. No commit, push, stage, reset, clean, checkout, or restore was performed; pre-existing dirty/untracked work was preserved.
- Live `C:\Users\i7\.openjarvis\config.toml` was only read for a guard hash check and remained 3,358 bytes, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`.
- No live service, Ollama process, wake listener, credential store, backup, account, Tauri EXE, microphone, or user data was started, stopped, modified, or opened. Tests/probes used isolated temp `OPENJARVIS_HOME`, in-process FastAPI `TestClient`, Click `CliRunner`, fake engines, and injected `ResourceManager` fake probes; no external network calls were made.
- OJ-P33 evidence (8 files), OJ-P34 evidence (7 files), and OJ-P35 evidence (8 files) were hash-verified intact and left untouched.

## Implementation summary

### 1. Shared admission helper (`src/openjarvis/server/resource_admission.py`)

- Added `RESOURCE_ADMISSION_TIMEOUT_S = 5.0`, `resolve_resource_manager(app_state)`, `is_resource_admission_error(exc)`, `resource_admission_detail(exc)`, `run_with_admission(manager, timeout_s, fn, ...)`, `admit_slot(manager, timeout_s)`, `AdmissionGatedStreamingResponse`, and `admit_streaming_response(response, manager, timeout_s, *, context=...)`.
- Manager resolution keeps admission optional: `app.state.resource_manager is False` opts out, an injected non-`None` manager is used directly, and otherwise the process-wide `get_resource_manager()` is used with best-effort degradation to `None` on resolution failure.
- `resource_admission_detail` credential-redacts and length-bounds refusal text via `redact_text(..., max_length=240)` and prefixes `Resource temporarily unavailable:`.
- `admit_slot` acquires the slot off the event loop via `asyncio.to_thread(cm.__enter__)` and returns an idempotent release callback; release errors are logged at debug level and do not mask request completion.
- `AdmissionGatedStreamingResponse` preserves the inner response body iterator, status code, media type, background, and raw headers, and releases the slot exactly once in `finally` on normal completion, cancellation, send failure, or early pre-body failure.
- `admit_streaming_response` acquires admission before returning a streaming response. Admission errors raise HTTP 503 JSON with redacted detail; other admission-manager errors raise a credential-free generic HTTP 500; successful responses are wrapped so the slot is held for the stream lifetime.

### 2. HTTP chat helper refactor (`src/openjarvis/server/routes.py`)

- Replaced duplicated P35 admission helpers with aliases/wrappers around the shared module: `_chat_resource_manager` wraps `resolve_resource_manager`; `_is_resource_admission_error`, `_resource_admission_detail`, `_run_with_resource_admission`, and `_AdmissionGatedStreamingResponse` remain available under their existing private names.
- Preserved `_CHAT_RESOURCE_TIMEOUT_S` monkeypatch behavior and the `_admit_streaming_response(inner, manager, timeout_s)` signature by delegating to the shared helper with context `"Chat resource admission failed"`.
- Import order in `routes.py` was cleaned; existing HTTP direct/agent/stream admission behavior and tests remain intact.

### 3. WebSocket chat (`src/openjarvis/server/api_routes.py`)

- Added `WS_CHAT_RESOURCE_TIMEOUT_S = 5.0` and imported the shared admission helpers.
- On each `/v1/chat/stream` message, after validation and engine availability checks, resolves the optional manager and acquires a slot with `await admit_slot(resource_manager, WS_CHAT_RESOURCE_TIMEOUT_S)` before streaming/generating.
- Admission refusal sends a redacted JSON frame `{"type":"error","detail":"Resource temporarily unavailable: ..."}` and continues the same WebSocket connection so a later message can succeed after resources recover.
- Non-admission admission-manager failures log server-side and send the existing generic `client_error_message(500)` frame, also preserving the connection.
- The slot is held through streaming or generate fallback and trace recording and is always released in the per-message `finally` block, including `WebSocketDisconnect` and engine exceptions. Existing stream/generate fallback and trace behavior is preserved.

### 4. Research SSE route (`src/openjarvis/server/research_router.py`)

- Added `RESOURCE_ADMISSION_TIMEOUT_S = 5.0` and imported `admit_streaming_response` and `resolve_resource_manager`.
- `research()` builds the existing `StreamingResponse` and returns `await admit_streaming_response(response, resolve_resource_manager(request.app.state), RESOURCE_ADMISSION_TIMEOUT_S, context="Research resource admission failed")`.
- Refusal happens before returning the stream (HTTP 503 JSON, stream generator not started); on success the slot is held for the stream lifetime and released by the gated response wrapper.

### 5. CLI `jarvis ask --research` (`src/openjarvis/cli/ask.py`)

- Wrapped `_run_research(...)` in the `research_mode` branch with the existing `_ask_resource_admission()` context manager.
- On admission refusal, prints the redacted `Resource error:` line plus busy/retry guidance via `_print_resource_refusal` and exits 1 without calling `_run_research`. Non-resource exceptions are re-raised unchanged.
- Existing P35 direct-chat and agent admission paths were not changed.

### 6. Tests

- Added `tests/integration/test_resource_admission_remaining_paths.py` with 14 isolated tests:
  - WebSocket: low-memory refusal then same-connection recovery; generate-only engine slot hold; busy-timeout refusal preserving connection; redacted refusal; `resource_manager=False` opt-out; generic engine error sanitized with slot release.
  - Research SSE: low-memory refusal before stream starts; success holding the slot during streaming and releasing afterward; busy-timeout refusal without starting the stream; redacted refusal; `resource_manager=False` opt-out.
  - CLI `--research`: low-memory refusal exiting 1 without running research; success holding the slot during the call and releasing afterward; redacted refusal detail.
- Updated `tests/server/test_research_planner.py` route test state with `resource_manager=False` so that pre-existing planner test remains isolated from host resource discovery.

## Probe / verification

Isolated probe `probe.py` executed against the working tree and produced `probe_out.json` with **8/8 scenarios `ok=true`**:

| Scenario | Result |
|---|---|
| WebSocket stream low-memory refusal | error frame with `Resource temporarily unavailable`, stream calls 0, active slots 0 |
| WebSocket refusal then same-connection recovery | first error, second `done` with streamed content, stream calls 1, active slot 1 during stream, final 0 |
| WebSocket generate-only success | `done` with generated reply, generate calls 1, active slot 1 during call, final 0 |
| WebSocket redacted refusal | error frame, `[REDACTED]` present, injected secret not leaked, stream calls 0 |
| Research low-memory refusal | HTTP 503 JSON, stream not started, active slots 0 |
| Research success | HTTP 200 SSE `done` event, stream started, active slot 1 during stream, final 0 |
| CLI research refusal | exit 1, `Resource error:` visible, research calls 0, active slots 0 |
| CLI research success | exit 0, query passed, active slot 1 during call, final 0 |

## Tests run and results

1. **New focused suite:** `pytest tests/integration/test_resource_admission_remaining_paths.py -q` -> **14 passed, 3 warnings in 11.89 s** (`p36_tests.txt`).
2. **Affected targeted regression:** new suite + P35 direct-path suite + P34 fault-injection suite + WebSocket/WebSocket-auth + research-planner + server routes/resource/team-resource + CLI ask agent/model-health/context/memory/research/e2e + orchestration scheduler/resource-admission + executor/team resource-admission + resource-manager tests -> **326 passed, 653 warnings in 95.00 s** (`affected_tests.txt`).
3. **Broader server + remaining CLI ask regression:** `pytest tests/cli/test_ask_e2e.py tests/cli/test_ask_orchestration_surface.py tests/cli/test_ask_research_model.py tests/cli/test_ask_router.py tests/cli/test_ask_vision.py tests/server -q` -> **1 failed, 881 passed, 993 warnings in 324.84 s** (`server_cli_tests.txt`).
   - The single failure is `tests/server/test_live_status_routes.py::test_speech_section_handles_missing_config` (`assert section["tts"]["available"] is False` observed `True`). It reproduces alone, is caused by this host discovering an available TTS backend from `_tts_probe("")`, matches the P35 accepted environment-sensitive failure, is unrelated to P36 admission changes, and was not modified in this mission.
4. **Static checks:** `py_compile` passed for changed source and the new test file; `ruff check` passed clean for `resource_admission.py`, `test_resource_admission_remaining_paths.py`, `research_router.py`, `routes.py`, and `test_research_planner.py`. Pre-existing ruff findings remain elsewhere in `ask.py` and `api_routes.py` outside the P36-changed regions.

## Changed files

| File | Bytes | SHA-256 |
|---|---:|---|
| `src/openjarvis/server/resource_admission.py` | 4867 | `c3689081c610e60e19b0da44e364cad6bd11e2cbb1715ddd31a232c5cd89e17c` |
| `src/openjarvis/server/routes.py` | 83811 | `78e79a0c48b269cd94b8508678cc70b9ab74d20f317eb04c283271d44668d60d` |
| `src/openjarvis/server/api_routes.py` | 62446 | `84d96c10804d9b303c6dcc567608d1c0268143d608db1a6e4099a990a85657d3` |
| `src/openjarvis/server/research_router.py` | 23749 | `2d4f932782efd77852b7e93e7a8047e66c5ebfb5844df97097836af2b792808f` |
| `src/openjarvis/cli/ask.py` | 94128 | `81e16f10a2491736036bc66c0c7715ce0fc5038a29edd75f95fa017cd0bfae0e` |
| `tests/integration/test_resource_admission_remaining_paths.py` | 16969 | `3620072db17bbae3e4856fd0e5bf3fd2481e4f1e37157a547b29fa17d68354d3` |
| `tests/server/test_research_planner.py` | 11439 | `8fb316f02cfcf4410fe9fa9fbdf7f88b36d9e5843402ac2c5b80238215873724` |

Also appended an OJ-P36 section to `docs/master_blueprint_v1.0/POST_V1_0_STATUS.md` and wrote this evidence directory. P34 files `src/openjarvis/computer/engine.py` and `tests/integration/test_error_recovery_fault_injection.py` were unchanged by P36. OJ-P35 evidence directory was unchanged by P36.

## Security implications

- Resource-refusal messages sent over WebSocket, research HTTP responses, and CLI output are credential-redacted and length-bounded; raw backend exception text is not exposed to clients.
- WebSocket admission refusal is a per-message error frame that preserves the connection, while non-admission manager failures return a generic internal-error frame without detail leakage.
- Streaming admission slots are released exactly once on every exit path, including cancellation, send failure, pre-body failure, and WebSocket disconnect, preventing slot leaks.
- Research SSE admission refusal occurs before the research stream starts, preventing work from starting when resources are unavailable.
- CLI `--research` admission refusal exits 1 with redacted `Resource error:` guidance and does not invoke research or print a misleading unreachable-engine hint.
- No authentication, credential, authorization, live configuration, network, or user-data behavior was changed.

## Limitations / NOT VERIFIED

- Live host-pressure enforcement and live resource-policy tuning remain **NOT VERIFIED**; deterministic refusals use injected `ResourceManager` fake probes.
- Managed-agent streaming/background inference paths in `agent_manager_routes.py` and channel/webhook/iMessage inference paths remain unwrapped after P36; extending admission to those paths is deferred to the next mission (OJ-P37).
- Full backend suite was not re-run end-to-end in P36; P33 baseline before P34/P35/P36 fixes was 16,533 passed / 6 failed / 211 skipped (5 stale P33 tests/doc fixed, desktop live pointer test unchanged). P36 ran 14 focused, 326 affected targeted tests, and 882 broader server/CLI tests as logged above.
- Environment-sensitive test failures observed but not modified: desktop live pointer test (accepted unchanged prior baseline) and `test_live_status_routes.py::test_speech_section_handles_missing_config` (host TTS backend discovery; same as P35).
- Prior owner-permission/external blockers remain **NOT VERIFIED**: live Tauri EXE replacement/native visual acceptance; live backup/recovery kit creation; real mic/wake/barge-in/live voice latency; live Gmail/calendar; live iPhone/Android/tablet LAN/TLS handoff; real cloud keys/providers; real-LLM multi-role team latency/residency; live OS notifications/scheduler daemon; live health unknown-outcome reduction; legal/licensing, signing/update channel, Supabase RLS, camera hardware 0, public PKI, `default_model=qwen3.5:2b` drift, stale live Tauri EXE.

## Guard checks (at capture)

- Live config unchanged: 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`.
- Read-only process snapshot: Ollama PIDs `[13928, 36732]`, wake-related PIDs `[15880, 26680, 41132]`.
- Git: HEAD `ac90c99636d58c8103efd45b4e0274fc5a835dd7`, branch `main`, staged 0, dirty/untracked count 200 recorded in `guard_checks.json`.
- OJ-P33 evidence: 8/8 manifest files intact; OJ-P34 evidence: 7/7 manifest files intact; OJ-P35 evidence: 8/8 manifest files intact.

## Evidence index

`docs/master_blueprint_v1.0/evidence/OJ-P36/20261229-remaining-path-admission/`:
`OJ_P36_REPORT.md`, `acceptance_summary.json`, `guard_checks.json`, `probe.py`, `probe_out.json`, `p36_tests.txt`, `affected_tests.txt`, `server_cli_tests.txt`, `manifest.json`.
