# OJ-P33 — Resource Manager Integration into Execution Paths

- **Mission:** OJ-P33 (post-v1.0, first mission after OJ-P32; uncommitted/unpushed on HEAD `ac90c996`, branch `main`)
- **Date:** 2026-12-29
- **Verdict:** **PASS (isolated/injected admission scope)** — live enforcement under real host pressure and live resource policy tuning are **NOT VERIFIED**. Whole-ecosystem Personal Production-Ready is **not claimed**; no completion percentage is invented.
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P33/20261229-resource-manager-integration/`

## 1. Scope

Integrate the unified Resource Manager (added in OJ-P32 M07, `src/openjarvis/system/resource_manager.py`) into the orchestration/agent execution paths: apply admission (bounded concurrency + RAM headroom + finite timeout) around real execution, make policy limits effective, classify refusals honestly, and test timeouts/limits plus cross-module integration. No live services/config/user data touched; all verification isolated/injected.

## 2. Files changed

### Product code

| File | Change |
|---|---|
| `src/openjarvis/core/failures.py` | Added `CATEGORY_RESOURCE_EXHAUSTED`, resource admission error patterns, human message, and no-effect retry classification so resource refusals are non-retryable. |
| `src/openjarvis/orchestration/coordinator.py` | Added `_resolve_resource_manager`, `_admission`, policy-clamped `_max_parallel`. Coordinator defaults to process-managed `get_resource_manager()` unless `resource_manager=False`; injected manager overrides. Step/role/verifier execution wrapped with `admit(timeout=...)`. Admission rejection yields a blocked step with structured `resource_exhausted` failure and **no retry, reassignment, or timeout fallback**; failure category mapping added. |
| `src/openjarvis/agents/executor.py` | Executor defaults to global manager unless `resource_manager=False`; added `_admission`; wrapped `run_ephemeral` (via `_run_ephemeral_impl`) and `_invoke_agent`. |
| `src/openjarvis/agents/errors.py` | `classify_error` maps resource admission failures to non-retryable `FatalError`; `suggest_action` text explains capacity refusal. |
| `src/openjarvis/agents/team_presets.py` | `run_team(..., resource_manager=None, resource_timeout_s=5.0)` opt-in admission (preserves existing 3-role barrier parallel test); supplied manager clamps worker count by policy and wraps role/verifier calls; admission-failed roles carry `metadata={"failure_category": "resource_exhausted", "retryable": False}`. |
| `src/openjarvis/server/agent_manager_routes.py` | Team run route `POST /v1/agents/team/presets/{preset_id}/run` passes `app.state.resource_manager` or global manager with `resource_timeout_s=5.0`. |
| `src/openjarvis/system/resource_manager.py` | Pre-existing P32 M07 primitive, unchanged in P33 (bytes 16,229, SHA-256 `02ef0e7e...e3b6e480`); consumed by the admission paths. |

### Tests added (P33)

- `tests/orchestration/test_resource_admission.py` (5 tests): coordinator admission, injected manager, blocked/no-retry, policy clamp, timeout/rejection behavior.
- `tests/agents/test_executor_resource_admission.py` (6 including parametrized): executor admission wrapping ephemeral and agent invocation, injected manager opt-out, classify error behavior.
- `tests/agents/test_team_resource_admission.py` (3 tests): team worker clamp, role/verifier admission wrapping, failed-role metadata.
- `tests/server/test_team_resource_route.py` (2 tests): HTTP route wiring to app-state/global manager.

### Stale-test/doc fixes discovered by full regression

- `tests/tools/test_optional_import_logging.py`: removed speech backends from eager package-init parametrization (P32 M06 lazy loading); added lazy failure logging tests for `ensure_stt_backend`/`ensure_tts_backend` and lazy package reload test.
- `tests/vision/test_execution_paths.py`, `tests/vision/test_provider.py`: updated stale `TaskRequirements.describe()` expectations to include `chat, ` prefix (`needs_chat` defaults True).
- `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md`: regenerated with `scripts/tool_contract_matrix.py --markdown --output` to sync the `code_interpreter_docker` approval row (approval-required rows 6 -> 7).

File hashes for all 15 files are in `acceptance_summary.json`.

## 3. Implementation summary

- **Admission primitive:** `ResourceManager.admit(timeout=...)` bounds concurrency (policy `max_parallel` default 2; env overrides), rejects low measured free RAM (RAM floor), and raises `ResourceBusy` on timeout or `ResourceExhausted` on policy/memory refusal. Safe degradation keeps unknown pressure non-blocking for VRAM.
- **Coordinator:** default manager is global; injected fake manager overrides; `resource_manager=False` disables. Effective parallelism is clamped to the manager's policy. Refusal notifies the user honestly and blocks the step without burning retries.
- **Executor:** admission wraps the lowest common execution points (`_run_ephemeral_impl` and `_invoke_agent`), and `classify_error` makes capacity refusals fatal for that tick.
- **Team presets:** direct Python `run_team` stays opt-in to avoid changing existing parallelism semantics; HTTP route always supplies the manager with a finite 5.0 s timeout.
- **Timeout discipline:** `admit(timeout=None)` can block indefinitely; every P33 caller uses a finite timeout (5.0 s default, 0.05 s in tests, 5.0 s in the route).

## 4. Tests and results

| Check | Command / suite | Result |
|---|---|---|
| P33 focused | `pytest tests/orchestration/test_resource_admission.py tests/agents/test_executor_resource_admission.py tests/agents/test_team_resource_admission.py tests/server/test_team_resource_route.py -q` | **16 passed, 3 warnings in 11.22 s** (`p33_tests.txt`) |
| Affected + P33 after fixes | 5 fixed stale tests + 4 P33 files | **25 passed, 3 warnings in 4.72 s** |
| Targeted pre-full regression | resource_manager, dependency_scheduler, executor, executor_ephemeral, team_presets, agent_team_routes | **82 passed in 97.63 s** |
| Full backend regression | `pytest tests -q` | **16,533 passed, 6 failed, 211 skipped, 42 deselected, 1,167 warnings in 5,058.54 s (1:24:18)** (`backend_regression.txt`) |
| Cross-module integration | Voice + Memory + Vision + Computer + Browser + Multi-Agent suites listed in `acceptance_summary.json` | **713 passed, 1 skipped, 9 warnings in 63.62 s** (`integration_tests.txt`) |
| Frontend unit tests | `npm test` in `frontend` | **31 files / 186 tests passed in 6.89 s** (`frontend_tests.txt`) |
| Frontend TypeScript | `npx tsc -b --pretty false` in `frontend` | **exit 0, no output** (`frontend_tsc.txt`) |

### Full-suite failure triage (6 failures)

1. `tests/tools/test_desktop_live.py::TestLivePointerReadback::test_cursor_position_and_same_point_move_verify` — **left unchanged**. Live pointer is shared with the real desktop; a standalone probe showed the cursor changed externally between reads (`{'x': 1919, 'y': 673}` -> `{'x': 1430, 'y': 871}`). Environment-sensitive, not a P33 regression.
2. `tests/tools/test_optional_import_logging.py` x2 — stale expectation after P32 M06 lazy speech backend loading; **fixed test**.
3. `tests/tools/test_tool_contract_matrix.py::test_generated_matrix_document_is_in_sync` — stale generated matrix doc from earlier dirty-tree changes; **regenerated doc**.
4. `tests/vision/test_execution_paths.py` and `tests/vision/test_provider.py` — stale `TaskRequirements.describe()` expectations (`needs_chat` prefix); **fixed tests**.

Post-fix affected/P33 tests passed (25 passed). Full 84-minute suite was **not** re-run end-to-end after the fixes; only affected tests were re-run. See evidence logs for raw output.

## 5. Limitations / NOT VERIFIED

- **Live enforcement and live policy tuning NOT VERIFIED.** No real host-pressure admission test; deterministic refusals were exercised with injected fake probes.
- Full backend suite was not re-run after the 5 stale-test/doc fixes (targeted 25-test re-run passed instead); the desktop live pointer failure remains environment-sensitive.
- Direct chat/CLI `jarvis ask` paths and other non-coordinator/executor/team paths are not wrapped by ResourceManager admission in P33.
- No live Tauri EXE, native visual click-through, real microphone/wake/barge-in, Gmail/calendar, iPhone/Android/tablet LAN/TLS handoff, cloud provider keys, real-LLM multi-role residency/latency, live backups/recovery kit, or signing/update channel work in this mission.
- Existing owner-permission/external blockers from P29–P32 remain NOT VERIFIED and are unchanged.

## 6. Security implications

- No new network listeners or external calls; admission checks are local read-only resource probes plus bounded concurrency.
- Refusals fail fast as non-retryable `resource_exhausted` / `FatalError` so an exhausted host does not hold agent locks through retries.
- `admit(timeout=None)` can block indefinitely; P33 callers use finite timeouts.
- Preserved guardrails: live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live Ollama PIDs `[13928, 36732]` and wake-related PIDs `[15880, 26680, 41132]` unchanged; HEAD `ac90c996`, branch `main`, staged 0; 192 dirty/untracked entries preserved; no commit/push/reset/clean; no credential/keyring/live-backup/user-data access.

## 7. Evidence files

- `OJ_P33_REPORT.md` (this file)
- `acceptance_summary.json` — verdict, file changes/hashes, test commands/results, triage, limitations
- `guard_checks.json` — live config/git/process guard snapshot
- `p33_tests.txt`, `integration_tests.txt`, `backend_regression.txt`, `frontend_tests.txt`, `frontend_tsc.txt`
- `manifest.json` — bytes + SHA-256 for every evidence file
