# Mission 7G.3 — Audit Closure Report

**Status: CLOSED — read-only architecture audit complete**

**Verdict from the audit: PARTIALLY READY for live provider integration**

This closure records the findings of the Mission 7G.3 read-only architecture
audit in the primary repository
(`C:\Users\i7\AppData\Local\OpenJarvis\src`, branch `main`, HEAD
`debe66644223943788c843e1c5341b3e421c9f10`). It is documentation only. No
runtime code, public contract, routing rule, scheduler, GPU offload profile,
model health observation, or persistent status transport is changed by this
mission.

Companion proposal:
[`MISSION_7H_PERSISTENT_RUNTIME_STATUS_PROPOSAL.md`](MISSION_7H_PERSISTENT_RUNTIME_STATUS_PROPOSAL.md).

## 1. Scope and safety

- The audit was read-only. No files were modified or created during the audit.
- This closure task adds only this report and the Mission 7H proposal. Every
  pre-existing modified or untracked file is left untouched.
- No destructive Git command, staging, commit, reset, clean, restore, checkout,
  or deletion was performed.
- No files were copied from the sibling `jarvis-phase16` checkout.
- No design was selected for cross-process persistent status, and none was
  implemented.

## 2. Verified audit summary

### 2.1 Existing observability architecture

- `src/openjarvis/observability/snapshot.py` defines `ComponentStatus`,
  `HealthSnapshot`, `HealthSnapshotBuilder`, and `collect_health_snapshot`.
  Status constants are `operational`, `degraded`, `failed`, `stopped`,
  `unknown`, and `unverified` (`snapshot.py` lines 52–57).
- `HealthSnapshotBuilder.__init__` already accepts optional providers:
  `supervisor_status`, `recovery_status`, `components`, `active_tasks`,
  `unknown_outcomes`, `orphan_operations`, `recent_errors`, `resource_probe`,
  `model_health_registry`, and `event_log` (`snapshot.py` lines 454–497).
  `collect_health_snapshot` is a thin wrapper around that builder.
- `HealthSnapshotBuilder.snapshot()` probes `supervisor` and `recovery` with
  defaults `"no supervisor status provider (status not verified)"` and
  `"no recovery status provider (status not verified)"` (`snapshot.py`
  lines 868–883).
- The snapshot aggregates existing read-only signals: `history.db`,
  `approvals.db`, `audit.db`, telemetry-backed performance summaries, the
  model health registry, and optional diagnostic event logs. Database reads use
  read-only access and do not create files or directories.
- `src/openjarvis/observability/diagnostics.py` provides the plain-language
  answers used by `jarvis health` and `jarvis diagnostics`.
- `src/openjarvis/observability/performance.py::_model_availability_status`
  maps a registry snapshot to a model availability status. A missing or empty
  registry snapshot, or an unobserved tri-state value, is `"unknown"` with
  detail such as `"no model observations recorded"` or
  `"model availability has not been observed yet"`.
- `src/openjarvis/cli/observability_cmd.py::health_status` and
  `diagnostics_status` detect the snapshot API via `_USE_SNAPSHOT_API` and call
  `collect_health_snapshot(history_db=..., telemetry_db=...)` without passing
  any supervisor, recovery, component, or unknown-outcome provider
  (`observability_cmd.py` lines 186–204 and 236–254).
- In the snapshot shape, `reliability_status` and `reliability_history`
  intentionally report `status: "not_present"`, detail
  `"no recovery-specific history source is available"`, and
  `attempt_count: None` (`observability_cmd.py` lines 295–300 and 438–443).
- Tests in the primary repository cover this contract:
  `tests/observability/test_snapshot.py`, `test_diagnostics.py`,
  `test_events.py`, `test_performance.py`, `test_redaction.py` (33 tests), and
  `tests/cli/test_observability_cmd.py` (6 tests). The CLI tests include
  missing-database handling, unknown/unverified never reported healthy,
  redaction, read-only behavior, and the rule that ordinary
  `operation_receipts` are not classified as recovery attempts.

### 2.2 Supervisor status source

- There is no global task Supervisor or process Supervisor interface in
  `src/openjarvis`: no `current_supervisor`, `attach_supervisor`, or global
  `Supervisor.get_status()` surface was found.
- The only Supervisor implementation is the speech wake-word policy object
  `src/openjarvis/speech/_wake_supervisor.py::WakeSupervisor`. Its
  `status()` (line 143) returns `SupervisorStatus` (`as_dict()` serializes it).
  The module states that it is a policy object, not a thread, and that it does
  not automatically re-arm (`_wake_supervisor.py` lines 6–15).
- `src/openjarvis/speech/_assistant_loop.py` constructs the wake supervisor for
  an in-process voice loop.
- `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md` is explicitly design
  only: "DESIGN COMPLETE — IMPLEMENTATION NOT STARTED" (lines 1–8).

### 2.3 Recovery status source

- The primary repository has no durable Recovery Engine, `recovery_attempts`
  table, `RecoveryAttemptStore`, `recovery_engine_state`, `session_lifecycle`,
  or `action_records` implementation. There is therefore no durable
  recovery-specific read-only source for a `recovery_status` provider.
- The observability layer already has recovery concepts:
  `snapshot.py` accepts `recovery_status` and `unknown_outcomes` providers, and
  `src/openjarvis/observability/events.py` defines
  `DiagnosticEventType.RECOVERY_ATTEMPT` and `UNKNOWN_OUTCOME`.
- The existing reliability CLI behavior correctly reports absence as
  `not_present` rather than inferring recovery activity from unrelated rows.

### 2.4 Model Runtime health source

- `src/openjarvis/intelligence/model_health.py` defines `ModelHealth` and
  `ModelHealthRegistry`, with `get_default_registry()` (line 363),
  `observe(...)` (line 140), and `snapshot()` (line 261).
- Availability is tri-state: `True` (worked since the last failure), `False`
  (failed recently and not recovered), and `None` (no evidence or cooldown
  elapsed). `DEFAULT_COOLDOWN_SECONDS = 120.0` (line 33).
- Observations come only from measured real call outcomes. The registry itself
  performs no inference and no health-check probing for observability.
- `src/openjarvis/intelligence/pipeline.py` exposes the health registry and its
  snapshot in pipeline results. `src/openjarvis/orchestration/coordinator.py`
  consumes the registry for existing routing and residency decisions, and
  `src/openjarvis/agents/jarvis.py` passes the pipeline health registry into
  orchestration.
- The default registry is process-local and in-memory. A fresh CLI process has
  no recorded model calls and therefore no observations.

### 2.5 Exact reasons current health output is UNKNOWN / UNVERIFIED

1. **Supervisor is UNKNOWN** because `health_status` and `diagnostics_status`
   do not pass a `supervisor_status` provider. With no provider,
   `HealthSnapshotBuilder` returns `ComponentStatus` with
   `status=unknown` and source `unavailable`. No global trustworthy source
   exists in the primary repository anyway.
2. **Recovery is UNKNOWN** for the same reason: no `recovery_status` provider
   is passed, and no durable Recovery source exists in the primary repository.
   Recovery-specific history is correctly `not_present`.
3. **Model Runtime is UNVERIFIED** because the CLI process's default
   `ModelHealthRegistry` has no observations. `_model_availability_status`
   returns `"unknown"`/`"no model observations recorded"`, and the snapshot
   maps that to `unverified` rather than healthy.
4. **Overall health is not healthy** because the snapshot only reports healthy
   when Supervisor and Recovery are operational and no unknown or unverified
   components remain. This is the intended fail-closed behavior.

## 3. Closure decisions

The following decisions are now fixed for Mission 7G.3 and must be preserved by
Mission 7H and later work:

1. **Missing Supervisor source remains UNKNOWN.** No fallback status, default
   operational state, or inferred state from speech/wake activity is allowed.
2. **Missing Recovery source remains UNKNOWN / NOT_PRESENT.** Recovery
   component status remains `UNKNOWN` when no trustworthy status provider
   exists. Missing recovery-specific durable history remains `NOT_PRESENT`.
   Ordinary operation receipts and workflow records must never be classified
   as recovery attempts. `reliability-status` and `reliability-history` remain
   `not_present` until a real durable recovery source exists.
3. **Model Runtime remains UNVERIFIED when no observations exist.** No
   synthetic availability, optimistic default, or inference-based probe is
   allowed. Only measured call outcomes may establish availability through
   `ModelHealthRegistry`.
4. **No synthetic healthy status.** Neither the snapshot builder nor any
   provider, CLI, adapter, or future status transport may turn missing,
   unavailable, stale, malformed, or unknown data into `healthy` or
   `operational`.
5. **No inference, polling, or model loading for health checks.** Health and
   diagnostics remain on-demand, read-only reads. They must not call a model,
   load or swap a model, initialize GPU offload work, or add background polling
   to interactive request paths.
6. **Cross-process persistent status requires a separate architecture
   decision.** The current in-process provider hooks are sufficient for
   truthfully supplied in-process status only. Any persistent, cross-process
   status source (files, SQLite, local IPC, HTTP, shared memory, or similar)
   needs explicit review and approval covering ownership, freshness, failure,
   security, Windows behavior, and performance. The Mission 7H proposal is the
   input to that decision; it does not choose a design.

## 4. Integration boundary carried into Mission 7H

The smallest safe integration remains limited to passing read-only providers
through the existing `HealthSnapshotBuilder` / `collect_health_snapshot`
arguments from `health_status` and `diagnostics_status` when a trustworthy
source actually exists. In the primary repository, no such durable Supervisor
or Recovery source exists yet. Therefore:

- in-process truthful status may be supplied only by an owner that actually
  holds it;
- absent sources remain absent or `None`, producing UNKNOWN/NOT_PRESENT;
- provider failures remain isolated and redacted by the existing fail-closed
  snapshot logic;
- no provider may arm/resume/re-arm recovery, execute recovery actions, modify
  TTL or memory-expiration policy, or write through the observability layer;
- Model Runtime uses `ModelHealthRegistry` as its observation source without
  routing, scheduling, GPU offload, or model-loading changes.

Mission 7H must decide whether and how cross-process status should be produced,
and if approved, implement only a read-only consumer path in Observability.

## 5. Verification baseline for this closure

- Before this task, all working-tree entries were pre-existing modified or
  untracked work; the expanded `git status --porcelain=v1 --untracked-files=all`
  count was 651.
- This task creates only:
  - `docs/architecture/MISSION_7G3_AUDIT_CLOSURE_REPORT.md`
  - `docs/architecture/MISSION_7H_PERSISTENT_RUNTIME_STATUS_PROPOSAL.md`
- After creating those two documents:
  - Expanded output (`git status --porcelain=v1 --untracked-files=all`):
    **653 entries = 328 modified tracked paths + 325 untracked paths**.
  - Default output (`git status --porcelain=v1`): **594 entries = 328
    modified tracked paths + 266 collapsed untracked entries** (Git collapses
    untracked directories into a single entry in this mode).
  - Staged, deleted, renamed, copied, conflicted, and other porcelain
    categories: **0 each**.
- `git diff --check` result is recorded in the task response.
- Existing user modifications and untracked files are preserved unchanged.
