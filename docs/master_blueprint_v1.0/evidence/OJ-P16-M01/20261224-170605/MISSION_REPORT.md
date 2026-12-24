# OJ-P16-M01 — Mission Report

## Summary

**Mission:** OJ-P16-M01 — Operator runtime hardening (post-v1.0)
**Status:** DONE
**Decision:** `OPERATOR_RUNTIME_HARDENING_ACCEPTED`
**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P16-M01/20261224-170605/`

Delivered operator runtime hardening:

1. **Capability policy enforcement** — manifest `required_capabilities` and
   tool capability floors are checked against RBAC `CapabilityPolicy` for
   `operator:<id>`; activation and scheduled ticks fail closed; unregistered
   operator tasks are refused.
2. **Per-operator tick rate limiting** — token-bucket throttling with
   `[operators]` defaults and `[operator.settings]` overrides; throttled ticks
   never call `system.ask`.
3. **Health / heartbeat** — tick outcomes, consecutive failures, last error,
   last success, duration; `status()` and `health()` classify
   registered/pending/healthy/degraded/stalled/paused/cancelled/completed.
4. **Scheduler integration** — operator ticks authorize, throttle, and record
   heartbeat; fixed dict `ask` results crashing run-log SQLite binding.
5. **Observability** — `jarvis operators status` and `metrics`, fixed `logs`
   store call, `info` shows capabilities/settings; metrics collector opens
   `TelemetryAggregator` from the configured telemetry DB path.
6. **Config** — `OperatorsConfig` rate-limit and heartbeat fields.

## Verification

- hardening tests: **24 passed**
- operators + scheduler + recipes: **205 passed**
- CLI suite: **1110 passed, 5 skipped**
- ruff (changed files) + `F,E9`: All checks passed
- py_compile: rc 0
- live probe: **18/18 checks PASS** under temp `OPENJARVIS_HOME`
- docs consistency: 41/41 `all_consistent: true`
- fixed-point: `FIXED_POINT=True`, 0 hash mismatches
- mojibake scan: 3175 files, 0 mojibake
- post checks: HEAD unchanged, 0 staged, live config SHA unchanged,
  no leftover `openjarvis` serve processes

## Modified / added files (uncommitted; pre-existing dirty tree)

- `src/openjarvis/operators/manager.py`
- `src/openjarvis/scheduler/scheduler.py`
- `src/openjarvis/core/config.py`
- `src/openjarvis/cli/operators_cmd.py`
- `tests/operators/test_operator_hardening.py` (new)
- `docs/master_blueprint_v1.0/evidence/OJ-P16-M01/20261224-170605/*` (new)

## Honest limitations

- Heartbeat failure counters are in-memory per process; cross-process health
  uses persisted scheduler run timestamps; no new heartbeat table.
- Live probe stubs `system.ask` (no LLM inference); everything else uses the
  real system/scheduler store and fresh CLI subprocesses.
- Previously deferred constraints (second device, TLS live, extension bridge,
  real mic-busy, MSI system install, unsigned installers, missing host
  binaries) remain deferred.
- Active v1.0 docs untouched; no official next mission in active docs.
