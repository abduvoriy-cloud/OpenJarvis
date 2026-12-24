# OJ-P16-M01 — Operator runtime hardening (post-v1.0 acceptance)

- **Mission:** `OJ-P16-M01` (post-v1.0, continuous operators / FR-14 hardening)
- **Status:** `DONE` — local acceptance PASS (no release docs changed)
- **Date (UTC):** 2026-12-24
- **Decision label:** `OPERATOR_RUNTIME_HARDENING_ACCEPTED`
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P16-M01/20261224-170605/`

## Objective

Close the remaining operator-runtime gaps that the roadmap listed as Ready and
that the pre-existing code exposed: `required_capabilities` was loaded from
manifests but never enforced against the RBAC `CapabilityPolicy`, operators had
no per-operator tick throttling, `OperatorManager.status()` had no liveness or
heartbeat classification, and the operator CLI had broken/absent observability
(`logs` called a non-existent store method; no `status`/`metrics` command;
metrics aggregation looked for an attribute a real `JarvisSystem` does not
expose). Active v1.0 docs and all 29 v1.0 mission statuses were left
untouched.

## Delivered

- `src/openjarvis/operators/manager.py`
  - `OperatorCapabilityError`, `OperatorRateLimited`, `operator_agent_id`
    (`operator:<id>`), `resolve_tool_capabilities` (unknown tool fails closed
    as `system:admin`).
  - `OperatorManager.evaluate_capabilities` / `authorize` / `authorize_tick`:
    - every declared `required_capabilities` entry must pass
      `CapabilityPolicy.check("operator:<id>", cap)` when a policy is attached;
    - every declared tool's canonical capability floor must be a subset of the
      manifest's declared capabilities when the manifest declares any
      (under-declared manifests are rejected);
    - every tool capability must pass the policy for resource `<tool>`;
    - activation and every scheduled tick fail closed with a recorded error.
  - `check_rate_limit` using the existing `RateLimiter`/`RateLimitConfig`,
    with per-operator overrides in `[operator.settings]`
    (`rate_limit_enabled`, `rate_limit_rpm`, `rate_limit_burst`) layered over
    `[operators]` config. Throttled ticks do not call `system.ask`.
  - `record_tick` / `runtime_state` / `health()` and enriched `status()`:
    `health` is one of `registered`, `pending`, `healthy`, `degraded`,
    `stalled`, `paused`, `cancelled`, `completed`; includes
    `consecutive_failures`, `total_ticks`, `total_failures`,
    `last_success_at`, `last_error`. Staleness uses the manifest's
    `heartbeat_timeout_seconds` or `2 × interval` interval fallback (min 60 s).
  - `collect_metrics` now falls back to opening `TelemetryAggregator` from the
    configured telemetry DB path (or `telemetry_store._db_path`) when the
    system has no `.telemetry` aggregator attribute.
  - `run_once` authorizes, throttles, records tick success/failure/duration.
- `src/openjarvis/scheduler/scheduler.py`
  - Scheduled operator ticks pass through `authorize_tick` and
    `check_rate_limit` when the attached manager is a real `OperatorManager`,
    and record success/failure heartbeat after the run log is committed.
  - Fixed a real defect found by the live probe: `JarvisSystem.ask` returns a
    result dict, which previously reached `SchedulerStore.log_run` and raised
    `sqlite3.ProgrammingError`; scheduler now stores the textual `content`.
- `src/openjarvis/core/config.py`
  - `OperatorsConfig` gains `rate_limit_enabled` (True),
    `rate_limit_rpm` (30), `rate_limit_burst` (3),
    `heartbeat_timeout_seconds` (3600), `unhealthy_after_failures` (3).
- `src/openjarvis/cli/operators_cmd.py`
  - New `jarvis operators status` (lifecycle + health + last/next run +
    failures + last error) and `jarvis operators metrics <id>` (JSON).
  - `jarvis operators logs` fixed to call `SchedulerStore.get_run_logs`
    (was calling non-existent `get_runs`).
  - `jarvis operators info` shows required capabilities and rate-limit /
    heartbeat settings.
- `tests/operators/test_operator_hardening.py` (24 tests) covering policy
  denial/grant, undeclared tool capability, scheduler fail-closed unregistered
  operator, rate-limit burst/disable/throttle-before-ask, heartbeat/health
  transitions, dict-result logging, metrics selection + DB fallback, CLI
  status/logs/metrics, config defaults.

## Verification

| Check | Result | Evidence |
|---|---|---|
| `pytest tests/operators/test_operator_hardening.py -q` | **24 passed** | `pytest_hardening.out` |
| `pytest tests/operators tests/scheduler tests/recipes -q` | **205 passed** | `pytest_operators_scheduler_recipes.out` |
| `pytest tests/cli -q` | **1110 passed, 5 skipped** | `pytest_cli.out` |
| `ruff check` changed files | All checks passed | `ruff.out` |
| `ruff check --select F,E9` changed sources | All checks passed | `ruff.out` |
| `py_compile` changed files | rc 0 | `py_compile.out` |
| live probe (temp `OPENJARVIS_HOME`) | **18/18 checks PASS** | `live_probe.json` |
| docs consistency | 41/41, `all_consistent: true` | `docs_consistency.json` |
| fixed-point | `FIXED_POINT=True`, 41 manifest files, 0 mismatches | `fixed_point.out` |
| mojibake scan | 3175 files scanned, 0 with mojibake | `mojibake_scan.out` |
| post checks | HEAD unchanged, 0 staged, live config SHA unchanged | `post_checks.json` |

### Live probe details (`live_probe.json`)

Isolated temporary `OPENJARVIS_HOME`; real `SystemBuilder` with real scheduler
store, capability policy, operator manager, and fresh CLI subprocesses against
the same temp home. Tick execution used a locally stubbed `system.ask` (no LLM
inference); this is recorded in `simulated_components`. Checks:

- manifests discovered (`denied_op`, `probe_op`, `sched_op`)
- policy-denied `denied_op` activation raises `OperatorCapabilityError` and
  creates no scheduler task
- allowed `probe_op` activation persists `operator:probe_op`
- `run_once` tick returns stub result; heartbeat counts and `healthy` status
- second tick with `rate_limit_burst=1` raises `OperatorRateLimited`
  (`wait=1.00s`) and does not call `ask`
- scheduler tick for `sched_op` logs success and records heartbeat; status
  `healthy`
- `collect_metrics("probe_op")` returns `{"total_calls": 0}`
- CLI `operators list|info|status|logs|metrics` all rc 0 with expected output
  (`info` shows `memory:read` and `rate_limit_burst=1`; `status` shows
  `sched_op` healthy; `logs` shows `probe-tick`; `metrics` prints JSON)

## Honest limitations

- Heartbeat counters (`consecutive_failures`, `total_ticks`, `last_error`) are
  in-memory per process; across restarts health falls back to the persisted
  scheduler `last_run` timestamp (a recent run reads as healthy, old as
  stalled) while failure counters reset. No new persisted heartbeat table was
  added.
- Live probe did not run a real LLM tick (tick execution stubbed; no
  transcripts/wav/secrets stored). Scheduler/manager wiring was exercised
  end-to-end against the real SQLite scheduler store.
- No external policy JSON file was exercised live; policy grants/denies were
  configured programmatically (covered by unit tests and the live probe).
- Previously deferred constraints from OJ-P15-M01 remain deferred per user
  instruction: second device, TLS live handshake, extension bridge, real
  mic-busy owner test, MSI system install, unsigned installers, missing host
  binaries (ffmpeg/docker/cloudflared/openssl).
- The combined single-invocation pytest run was intentionally not used (known
  console-environment interruption); suites were run split.
- Active v1.0 docs remain unchanged; no official next mission exists in active
  v1.0 docs, so evidence lives in a separate post-v1.0 folder.
