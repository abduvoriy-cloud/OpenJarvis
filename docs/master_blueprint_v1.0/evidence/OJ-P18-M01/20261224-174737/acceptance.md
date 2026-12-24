# OJ-P18-M01 - Persisted operator heartbeat (post-v1.0 acceptance)

- **Mission:** `OJ-P18-M01` (post-v1.0; closes the in-memory heartbeat limitation
  documented by `OJ-P16-M01`)
- **Status:** `DONE` - local acceptance PASS
- **Date (UTC):** 2026-12-24
- **Decision label:** `OPERATOR_RUNTIME_PERSISTENCE_ACCEPTED`
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P18-M01/20261224-174737/`

## Objective

`OJ-P16-M01` added operator capabilities, rate limiting, heartbeat and health
classification, but the runtime counters (`consecutive_failures`, `total_ticks`,
`total_failures`, `last_success_at`, `last_error`, `last_tick_at`,
`last_duration_ms`) lived only in process memory. A restart reset failure
counters to zero, so a repeatedly failing operator could look fresh after every
process start. This mission persists that runtime state in the scheduler SQLite
database and restores it across manager/scheduler/process restarts.

## Delivered

- `src/openjarvis/scheduler/store.py`
  - New `operator_runtime` table created with `CREATE TABLE IF NOT EXISTS` on
    store init (safe migration for existing scheduler DBs).
  - `save_operator_runtime(operator_id, state)` (INSERT OR REPLACE with defensive
    int/float coercion so malformed inputs do not raise),
    `get_operator_runtime(operator_id)`, `list_operator_runtime()`,
    `delete_operator_runtime(operator_id)`.
- `src/openjarvis/operators/manager.py`
  - `register()` loads persisted runtime state for a newly registered operator
    (falls back to empty state).
  - `record_tick()` updates in-memory state and persists it through the
    scheduler store; persistence errors are logged and never fail the tick.
  - `runtime_state()` lazily loads from the store even before `register()` and
    normalizes malformed rows (negative/unknown values, string error text,
    invalid durations).
  - `_compute_health()` / `status()` use the restored runtime state, so
    `degraded`/`healthy` classification survives restarts.
  - Graceful fallback to in-memory only when the attached store lacks the
    runtime methods (legacy/fake stores).
- `tests/operators/test_operator_runtime_persistence.py` (9 new tests):
  - store roundtrip / update / delete / list;
  - lazy `operator_runtime` table creation on a legacy DB;
  - failures + `degraded` health restored after restart;
  - success resets `consecutive_failures` and persists;
  - runtime state readable without `register()`;
  - persistence exception does not fail the tick;
  - legacy store without runtime methods falls back to memory;
  - malformed persisted row normalization;
  - real scheduler `_execute_task` failure persists through the real store.

No active v1.0 docs were changed. No CLI command or config field was added.

## Verification

| Check | Result | Evidence |
|---|---|---|
| `pytest tests/operators/test_operator_runtime_persistence.py tests/operators/test_operator_hardening.py -q` | **33 passed** | `pytest_hardening.out` |
| `pytest tests/operators tests/scheduler tests/recipes -q` | **214 passed** | `pytest_operators_scheduler_recipes.out` |
| `pytest tests/cli -q` | **1110 passed, 5 skipped** | `pytest_cli.out` |
| `ruff check` changed/new files | All checks passed | `ruff_full.out` |
| `ruff check --select F,E9` changed/new files | All checks passed | `ruff_select_FE9.out` |
| `py_compile` changed/new files | rc 0 | `py_compile.out` |
| Live probe (fresh processes, temp `OPENJARVIS_HOME`, real store + CLI) | **8/8 checks PASS** | `live_probe.json` |
| Docs consistency read-only | **41/41, `all_consistent=true`** | `docs_consistency.json`, `docs_consistency.out` |
| Fixed-point check | `FIXED_POINT=true`, 41 manifest files, 0 mismatches | `fixed_point.out` |
| Mojibake fast scan | 3191 text files scanned, 0 with mojibake | `mojibake_scan.out` |
| Post checks | HEAD unchanged, 0 staged, live config SHA unchanged, no probe leftovers | `post_checks.json` |

### Live probe details (`live_probe.json`)

Isolated temp `OPENJARVIS_HOME` with a probe operator manifest. Real
`SystemBuilder().scheduler(True).sessions(True).build()`, `OperatorManager`,
persistent `SchedulerStore`, and fresh Python subprocesses per phase; final
check ran the real `jarvis operators status` CLI against the same temp home.
The probe did not call the LLM: tick outcomes were recorded directly through
`OperatorManager.record_tick` (`llm_called=false`,
`simulated_components` recorded). Ollama was briefly running only so
`SystemBuilder` could resolve a local engine; it was stopped after the probe.

Checks:
1. Phase 1 persists two failed ticks (`total_ticks=2`, `total_failures=2`,
   `consecutive_failures=2`, store row present); status `active`/`degraded`.
2. Fresh process (phase 2) restores all counters and last error from SQLite;
   health remains `degraded`.
3. Fresh process (phase 3) records a success: `total_ticks=3`,
   `total_failures=2`, `consecutive_failures=0`, `last_error=""`,
   `last_success_at` set, `last_duration_ms=250.0`.
4. Fresh process (phase 4) restores success state; health `healthy`.
5. CLI `jarvis operators status` shows the restored operator, `healthy`, and
   `0/2` failures.

## Honest limitations

- Rate-limit token buckets remain in process memory by design; only heartbeat
  runtime state is persisted.
- For backward compatibility a persistence failure is logged and the tick does
  not fail; the in-memory state still updates, but that tick's write is lost if
  SQLite is unavailable.
- The live probe recorded tick outcomes directly (no LLM inference); a real
  scheduled LLM tick was not run. Scheduler execution path is covered by unit
  tests (`test_scheduler_tick_persists_failure_through_real_store` and the
  existing scheduler/operator suites).
- No schema version bump was introduced; the table is created idempotently on
  existing scheduler databases.
- `delete_operator_runtime` exists at the store layer but no CLI reset command
  was added in this mission.
- Pre-existing `fixed_point_check` output mentions two historical protocol
  files not present in the release evidence directory (unchanged from prior
  missions; active fixed-point manifest still 41/41 with 0 mismatches).

## Rollback / recovery

- No destructive git operations, staging, commits, or live-home writes were
  performed. HEAD remains `debe66644223943788c843e1c5341b3e421c9f10`, 0 staged.
- Code changes: `src/openjarvis/scheduler/store.py`,
  `src/openjarvis/operators/manager.py`, new
  `tests/operators/test_operator_runtime_persistence.py`, and this evidence
  directory.
- Reverting the code leaves any newly created `operator_runtime` table in an
  existing scheduler DB harmlessly unused (no destructive migration needed).
- Live probe temp home and Ollama probe process were cleaned up/stopped;
  verified in `post_checks.json`.
