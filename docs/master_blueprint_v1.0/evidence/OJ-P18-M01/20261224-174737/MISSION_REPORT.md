# OJ-P18-M01 - Mission report

- **Mission:** `OJ-P18-M01` - Persisted operator heartbeat (post-v1.0)
- **Date (UTC):** 2026-12-24
- **Status:** `DONE` (local acceptance PASS)
- **Decision label:** `OPERATOR_RUNTIME_PERSISTENCE_ACCEPTED`
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P18-M01/20261224-174737/`

## Summary

Closed the in-memory operator heartbeat limitation left by OJ-P16-M01. Operator
runtime counters and last-error/last-success state now persist in the scheduler
SQLite database (`operator_runtime` table) and are restored across fresh
processes, so `degraded`/`healthy` health classifications survive restarts.
Legacy stores and persistence errors degrade gracefully to in-memory behavior.

## Files changed in this repository

- `src/openjarvis/scheduler/store.py` - `operator_runtime` schema and
  save/get/list/delete methods with defensive coercion.
- `src/openjarvis/operators/manager.py` - load persisted runtime on register /
  lazy read, persist on `record_tick`, normalize malformed rows, status/health
  use restored state.
- `tests/operators/test_operator_runtime_persistence.py` - 9 new tests.
- `docs/master_blueprint_v1.0/evidence/OJ-P18-M01/20261224-174737/`:
  - `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`
  - `live_probe.json`
  - `pytest_hardening.out`, `pytest_operators_scheduler_recipes.out`,
    `pytest_cli.out`
  - `ruff_full.out`, `ruff_select_FE9.out`, `py_compile.out`
  - `docs_consistency.json`, `docs_consistency.out`, `fixed_point.out`,
    `mojibake_scan.out`, `post_checks.json`

Active v1.0 blueprint/tracker/state/protocol and OJ-P13-M02 evidence were not
modified.

## Probe script (not committed; approved temp directory)

- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p18-probes\run_p18_probe.py`
- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p18-probes\p18_post.py`

Ollama was briefly started solely for `SystemBuilder` engine resolution during
the live probe (`llm_called=false`) and stopped afterwards; no leftover probe
processes or temp directories remain.

## Verification checklist

| Check | Result |
|---|---|
| Targeted hardening + persistence tests | 33 passed |
| `tests/operators tests/scheduler tests/recipes` | 214 passed |
| `tests/cli` | 1110 passed, 5 skipped |
| ruff full / `F,E9` on changed files | All checks passed |
| `py_compile` changed files | rc 0 |
| Live probe (fresh processes + CLI) | 8/8 PASS |
| Docs consistency | 41/41 all true |
| Fixed-point | TRUE, 41 files, 0 mismatches |
| Mojibake scan | 0 / 3191 files |
| Post checks | HEAD unchanged, 0 staged, live config SHA unchanged, 0 leftovers |
