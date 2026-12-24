# Mission 7H.2 — Implementation Roadmap and Test Architecture

**Final status: READY FOR IMPLEMENTATION REVIEW — DOCUMENTATION ONLY — NOT IMPLEMENTED**

**Approved architecture direction:** Option A, per-component atomic JSON status
snapshots. Architecture direction approval is not implementation approval.
Mission 7H implementation remains **NOT APPROVED**. No phase below may begin
without the explicit approval gate recorded for that phase, beginning with
overall implementation authorization and resolution of approval-required
decisions.

Sources:
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md),
[`MISSION_7H2_INTEGRATION_BLUEPRINT.md`](MISSION_7H2_INTEGRATION_BLUEPRINT.md),
and
[`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md).

**PROPOSED paths:** All new source/test/doc paths named below do not exist in
the primary repository today. They are proposed implementation locations for
review, not created files or authorization to create them. Existing paths are
verified primary-repository surfaces; modifying them requires the phase gate.

**Evidence boundary:** This roadmap adds documentation only. No runtime code,
tests, configuration, dependencies, schema validator, publisher, reader, or
JSON transport was implemented. No test was run for Mission 7H.2.

---

## 1. Global gates and sequencing rules

### 1.1 Mandatory approval gates

| Gate | Required before | Approval content |
| --- | --- | --- |
| G0 — Implementation authorization | Any code/test/config phase | User explicitly approves Mission 7H implementation scope and approves these documents for implementation. Architecture approval alone is not sufficient. |
| G1 — Schema, limits, thresholds, storage | Phase 1 finalization / Phase 2 start | Record exact schema v1 decisions, U-1 freshness/skew, U-5 limits/path, U-2 heartbeat, U-6 multi-instance policy, U-7 cleanup/retention, and U-8 CLI update-check decision (separate if rejected). |
| G2 — Approved owner selection | Phase 3 and Phase 4 start | U-3: identify an actual owner process holding a real source and approve its ownership boundary. |
| G3 — Recovery source decision | Phase 5 start | U-4: a real durable Recovery Engine/source must exist and be approved, with an owner and schema details. Without it Phase 5 is not implementable. |
| G4 — CLI activation | Phase 7 start | Approve wiring observer providers into CLI health/diagnostics while preserving fail-closed behavior and all Mission 16/perf constraints. |
| G5 — Release acceptance | Phase 10 / enabling feature | Review Phase 8 fault-injection and Phase 9 performance evidence; approve enablement. Status remains observational only. |

If a gate is unresolved or rejected, dependent phases do not start. A blocked
phase is not silently skipped by inventing a source, aggregating history, or
labeling the component operational.

### 1.2 Dependency graph

```text
G0/G1
  -> Phase 1 (schema/validation)
       -> Phase 2 (shared publication primitives)
            -> Phase 3 (model_runtime publisher; requires G2/U-3)
            -> Phase 4 (supervisor publisher only if real source/owner G2)
            -> Phase 5 (recovery publisher only if G3/U-4; otherwise N/A)
       -> Phase 6 (read-only observer; depends on Phase 1, not on any publisher)
            -> Phase 7 (CLI/diagnostics wiring; requires G4)
  -> Phases 3/4/6 feed Phase 8 (failure injection)
  -> Phases 3/4/6/7 feed Phase 9 (performance/resource regression)
  -> Phases 7/8/9 feed Phase 10 (runtime acceptance)
```

Phase 5 is intentionally **not on the critical path** because no durable
Recovery Engine/source exists in the primary repository. Phase 6 may be
developed after Phase 1 independently of publisher availability. Phase 7 must
keep missing providers failing closed. No phase changes model routing,
residency/scheduling, offload constants, recovery behavior, memory TTL, or
security policy.

---

## 2. Phase 1 — Schema constants and strict validation

**Status:** NOT AUTHORIZED. Starts only after G0/G1.

**Scope**

- Encode the approved schema version 1 field set, enum values, required/optional
  distinction, limits, component detail allowlists, provenance allowlist,
  status constants matching `observability/snapshot.py`, and strict parsing
  rules.
- Implement a pure validator for untrusted decoded JSON data and a strict
  bounded byte parser using standard JSON only (duplicate-key rejection,
  UTF-8/BOM policy, finite-number check, depth/size/string/list caps, unknown
  key rejection, no `pickle`/`eval`/import/path following).
- Implement a pure serializer for owner producers from already-validated
  component detail data, deterministic and limit-enforcing. No filesystem I/O,
  no engine imports, no runtime source access, no recovery execution.
- Expose validation errors as bounded categories/summaries suitable for
  redacted diagnostics; never return raw untrusted body in errors.

**Expected files (PROPOSED, absent today)**

- `src/openjarvis/observability/runtime_status/__init__.py`
- `src/openjarvis/observability/runtime_status/schema.py`
- `tests/observability/test_runtime_status_schema.py`

**Dependencies**

- G0 explicit implementation approval.
- G1 decisions for schema exactness, limits, allowlists, and version policy.
- Existing constants in `observability/snapshot.py` and redaction helpers in
  `observability/redaction.py`.

**Acceptance criteria**

- Valid v1 documents for authorized shapes pass; every invalid case fails
  closed with a typed/categorized error.
- Exact version 1 only; unsupported versions and unknown/additive fields
  rejected; duplicate keys rejected; non-finite values and wrong types
  rejected; `token` and raw error fields disallowed.
- Validator/serializer import no engine/model/recovery/CLI side effects and
  perform no filesystem writes.
- Limits match the approved G1 values; no unapproved defaults hardcoded.

**Required tests (future)**

Valid/minimal/maximal authorized records; missing fields; null required
fields; wrong types/enums; component-directory mismatch modeling; provenance
mismatch/disallowed source; duplicate keys at every object level; malformed
UTF-8/BOM; non-object root; non-finite numbers; schema versions 0/2/future;
unknown keys; oversized file/string/list/depth; forbidden supervisor token/raw
errors; unknown/malformed content never echoed unredacted.

**Rollback**

Revert/remove only the Phase 1 new module and test files. No migrations,
persistent data, runtime wiring, or configuration changes exist.

**Approval gate**

G0 + G1 before code. Review and approve validator/serializer contract before
Phase 2.

---

## 3. Phase 2 — Shared owner-side atomic publication primitives

**Status:** NOT AUTHORIZED.

**Scope**

- Implement same-directory temp-file creation with approved naming prefix
  `.tmp-<component>-<instance_id>-<pid>-<random>.json`, restrictive
  current-user permissions, write/close, and validated JSON bytes.
- Implement atomic replacement of the final
  `<instance_id>.json` path using platform-appropriate same-directory replace
  semantics, never direct truncation/write of the final path.
- Implement bounded writer locking (in-process plus approved OS-scoped
  cross-process primitive), lock-failure skip-publication behavior, bounded
  publication failure handling, and sequence/timestamp/identity input
  requirements. Lock acquisition failure must preserve the prior snapshot.
- Implement safe path checks: approved root containment, reparse-point/symlink/
  junction refusal, canonical component/UUID filename validation, no path
  following from content.
- Implement optional bounded owner-only orphan temp cleanup hook if U-7
  approves it; readers have no cleanup capability in this or any phase.
- Provide an injectable filesystem/platform seam so failure paths (sharing
  violation, permission denied, replace failure) can be tested without
  weakening production behavior.

**Expected files (PROPOSED, absent today)**

- `src/openjarvis/observability/runtime_status/writer.py`
- `src/openjarvis/observability/runtime_status/paths.py`
- `src/openjarvis/observability/runtime_status/locking.py`
- `tests/observability/test_runtime_status_writer.py`
- `tests/observability/test_runtime_status_windows.py`

**Dependencies**

- Phase 1 complete and approved.
- G1 approval of storage path, temp naming, limits, cleanup policy, lock
  semantics/timeouts, Windows ACL approach.
- Existing `core/paths.py::get_config_dir()` per-user root semantics.

**Acceptance criteria**

- Only same-directory temp then atomic replace reaches final; crash before
  replace leaves prior final untouched; crash after replace leaves complete
  new final; no partial final content.
- Concurrent writers are serialized or publication is skipped on lock failure;
  no interleaved/competing final writes. Single-owner contract is enforced.
- Temp files are ignored as records; cleanup (if approved) is bounded and
  limited to the owner's component/process prefix and never follows links or
  deletes unknown files.
- Permission/sharing failures are non-fatal to callers and preserve previous
  snapshot; no elevation or ACL broadening.
- No reader/CLI code is added in this phase.

**Required tests (future)**

Same-directory temp creation and no direct-write behavior; atomic replace
simulation; interrupted/crash before/after replace; failed replace preserving
prior final; lock contention/lock failure skip; in-process thread concurrent
publication; cross-process concurrent publication; Windows file-sharing handle
during replace/read; permission denial; reparse/symlink/junction root and file;
path escape/reserved names/long paths/case collisions; orphan temp bounded
cleanup only if approved; no deletion outside own prefix.

**Rollback**

Remove/revert the Phase 2 module/tests and any approved feature wiring. No
persistent schema migration; any test status directory is under test temp
ownership. Runtime components are still not publishing through it unless a
later phase is enabled.

**Approval gate**

G1 and Phase 1 review, including Windows locking/ACL/reparse design, before
owner publishers or reader integration use this primitive.

---

## 4. Phase 3 — Model Runtime publisher (conditional on approved owner)

**Status:** CONDITIONAL / NOT AUTHORIZED. Requires G2/U-3. If no approved
owner process exists that holds the real `ModelHealthRegistry`, this phase
cannot start and Model Runtime stays `UNVERIFIED` in CLI observations.

**Scope**

- Integrate the publication primitive into exactly one approved long-lived
  owner process that actually owns a real `ModelHealthRegistry` with measured
  observations. Do not invent a daemon, background model probe, or status-only
  model process.
- Build `model_runtime` details solely from existing measured
  `ModelHealth.to_dict()`/`ModelHealthRegistry.snapshot()` fields within the
  approved allowlist (model, engine, tri-state available, successes/failures,
  measured latency/load fields), bounded to 50 models and redacted.
- Export `unverified`/empty observation state truthfully when no observations
  exist; never synthesize availability from defaults, offload constants, or
  routing policy.
- Publish on approved events or coalesced off the interactive request path and
  off model-call latency-critical paths. If an owner-side heartbeat is approved
  under U-2, keep it bounded/low-frequency and prove it never triggers model
  loading/inference. Otherwise event-only publication ages to stale normally.
- Assign fresh `instance_id`/`session_nonce` per owner process start and
  monotonic `sequence` under writer ownership. Use existing
  `observability/redaction.py` for any error detail.
- Touch only the approved owner lifecycle file for hook wiring; no changes to
  `intelligence/model_health.py` routing semantics, `pipeline.py`,
  `orchestration/coordinator.py`, `agents/jarvis.py`, `engine/offload.py`, or
  model selection/scheduling logic.

**Expected files (PROPOSED, absent today; final owner path depends on U-3)**

- `src/openjarvis/observability/runtime_status/model_runtime.py` (export
  builder/content mapping with no engine calls)
- One approved owner integration module, for example a future
  `src/openjarvis/server/runtime_status_publisher.py` only if the server
  process is the approved owner; lifecycle hook in the corresponding approved
  existing owner file. No owner is preselected here.
- `tests/observability/test_runtime_status_model_runtime.py`
- Owner-level lifecycle tests in a future approved test file.

**Dependencies**

- Phases 1 and 2 complete/approved.
- G2/U-3 owner selection and explicit real source ownership confirmation.
- U-2 heartbeat decision and U-5 limits/U-7 retention decisions.
- Verified existing source: `ModelHealthRegistry` in `model_health.py` and its
  consumers in `pipeline.py`/`coordinator.py`.

**Acceptance criteria**

- A record is produced only inside the approved owner holding real measured
  observations; absent owner/empty registry produces no false availability
  (fresh explicit empty record maps to `UNVERIFIED`; no record yields
  unavailable/`UNKNOWN` in CLI provider path).
- No inference, model loading/swapping, GPU initialization, endpoint probing,
  registry mutation, or extra model calls occur during publication. No routing,
  scheduling, residency, or offload behavior changes.
- Publication is off interactive/streaming paths; failure is non-fatal and
  preserves prior snapshot; new process identity/sequence behavior matches
  spec.
- Token/secret/prompt/transcript/raw-exception content cannot enter details;
  models list/strings/bytes respect approved caps.
- 4B default, gated 2B fast lane off by default, explicit-only 9B, and
  `MEASURED_OFFLOAD` (`2b=25`, `4b=0`, `9b=20`) remain unchanged with
  regression evidence.

**Required tests (future)**

Model mapping from real `ModelHealth.to_dict()`/snapshot fields; empty
observations -> `UNVERIFIED`; measured success/failure/degraded/unknown
mapping and cooldown freshness aligned per approval; 50-model and string caps;
redaction/disallowed fields; no engine/registry mutation/import side effects;
publication off interactive path; failed lock/write non-fatal; restart
identity/sequence; missing owner remains unverified/unknown; routing/offload
regression assertions; existing `tests/intelligence/test_model_health.py`
remains green when run.

**Rollback**

Disable/remove owner hook wiring first so the component stops publishing;
then revert Phase 3 module/tests. Existing status files become ignored/stale
and can never report operational once stale; no data migration occurs and no
reader cleanup is added. Model health/runtime behavior returns to its previous
pre-publisher behavior.

**Approval gate**

G2 before any owner hook. Phase 8 fault tests and Phase 9 perf review before
Phase 10 enablement.

---

## 5. Phase 4 — Supervisor publisher (only if a real source/owner is approved)

**Status:** CONDITIONAL / NOT IMPLEMENTABLE AS A GLOBAL SUPERVISOR. Requires
G2/U-3 and explicit clarification that an approved owner holds the real
supervisor status source. Today the only source is in-process
`WakeSupervisor.status()` (wake-word policy), not a global Supervisor.

**Scope**

- If, and only if, G2 approves an owner and the `supervisor` component mapping
  to a real existing source (for example an approved owner holding
  `SupervisorStatus` from `WakeSupervisor.status()`), build allowlisted
  redacted details from that actual status object.
- Permit only fields explicitly approved in schema v1 details allowlist
  (`state`, `armed`, detector/microphone fields, TTS-active, error category,
  bounded counters, etc.). `SupervisorStatus.token` and raw `last_error` are
  forbidden.
- Do not publish synthetic `operational` from process existence, startup
  progress, or a placeholder. If no trustworthy source/status exists, publish
  nothing and keep component `UNKNOWN`.
- Keep publication off the wake-turn/interactive audio path; never call
  `run_turn`, re-arm, resume, modify `SupervisorConfig` behavior, or execute
  recovery. Never add a global supervisor concept through status work.
- If G2 does not approve a source/owner, record this phase as **NOT
  APPLICABLE / BLOCKED**; Supervisor remains `UNKNOWN` and no status file is
  created. That is an acceptable review outcome, not a defect to fill with
  synthesized state.

**Expected files (PROPOSED, absent today; conditional on G2)**

- `src/openjarvis/observability/runtime_status/supervisor.py` (allowlisted
  content mapping only if authorized)
- One approved owner lifecycle hook in an approved existing owner module
  selected under G2; no global supervisor module is proposed.
- `tests/observability/test_runtime_status_supervisor.py` (only if authorized)

**Dependencies**

- Phases 1 and 2 complete/approved.
- G2/U-3 real owner/source decision.
- G1 allowlists, freshness, heartbeat decision.
- Existing `speech/_wake_supervisor.py` (`SupervisorConfig`,
  `SupervisorStatus`, `WakeSupervisor.status`, `run_turn`, `is_given_up`,
  `last_outcome`) and `tests/speech/test_wake_supervisor.py` invariants.

**Acceptance criteria**

- Status details derive only from an actual approved `SupervisorStatus`-like
  source; no token/raw errors/secrets; no global Supervisor invented.
- No re-arm, resume, turn execution, recovery execution, or policy change from
  publication or health reads.
- No publication blocks wake/assistant/interactive paths; failures are
  non-fatal and identity/freshness semantics match spec.
- If G2 denies source/owner, no publisher/file exists and Supervisor correctly
  remains `UNKNOWN`.

**Required tests (future, if authorized)**

Allowlist mapping from real status; token/raw error exclusion; missing source
-> no operational claim; no `run_turn`/re-arm/resume side effects; lifecycle
startup/shutdown/restart/sequence; failed write non-fatal; freshness/stale ->
`UNKNOWN`; existing wake-supervisor tests remain green (including never
re-arms); no global Supervisor inferred.

**Rollback**

Disable/remove owner hook first, then revert Phase 4 module/tests. Status ages
to stale/ignored; no recovery/wake policy change to undo; no data migration.

**Approval gate**

G2 explicit source/owner approval before code. If denied, close phase as not
applicable and preserve `UNKNOWN`.

---

## 6. Phase 5 — Recovery publisher/source (not implementable today)

**Status:** BLOCKED / NOT APPLICABLE until a real durable Recovery Engine or
source exists and is approved. No recovery publisher is authorized by Mission
7H.2.

**Scope (conditional future only)**

- Prerequisite design and approval of a durable Recovery Engine/source with a
  genuinely trustworthy recovery status and recovery history provider.
- Only after G3/U-4: assign an owner, define recovery-specific schema v1
  details allowlist in a new approved revision (or explicit version decision),
  and implement publication from the real durable source only.
- Until then: keep Recovery component `UNKNOWN`, recovery-specific durable
  history `NOT_PRESENT`, and no `recovery` status file. Ordinary operation
  receipts, workflow rows, speech turn outcomes, channel records, or generic
  helper names are never recovery attempts/status.
- Never execute recovery, create synthetic `RECOVERY_ATTEMPT` events, alter
  recovery safety policy, or infer recovery health from files/PIDs.

**Expected files (PROPOSED only after G3; none now)**

- No implementation files authorized today.
- Future conditional files would require separate approval and schema/allowlist
  revision; they are intentionally not named as ready-to-create paths.

**Dependencies**

- G0/G1; phases 1–2; new durable Recovery Engine/source and owner approved
  under G3/U-4; recovery-specific schema decision.

**Acceptance criteria (only if G3 exists)**

- Only a real durable recovery status source can publish; no recovery actions
  execute on publication/observation/health; ordinary receipts not classified
  as recovery attempts; `recovery_attempts`-style data invented nowhere.
- Until G3 is approved: Recovery stays `UNKNOWN`, history stays `NOT_PRESENT`,
  no recovery files/events are created, and existing reliability CLI behavior
  remains unchanged.

**Required tests (future)**

If G3 approved: real-source-only mapping, owner lifecycle, allowlist/redaction,
no recovery execution/re-arm/resume, freshness/failure/atomic semantics,
receipt/workflow non-classification. Until then: tests assert absence of
recovery status file, `UNKNOWN`/`NOT_PRESENT`, no synthetic recovery attempts
and no recovery side effects.

**Rollback**

Not applicable until a real implementation is approved; if later implemented,
disable publisher wiring first and revert that phase, preserving `UNKNOWN` /
`NOT_PRESENT` fail-closed behavior and never triggering recovery.

**Approval gate**

G3 mandatory. Without it, this phase remains blocked and does not block
read-only observer work for existing components.

---

## 7. Phase 6 — Read-only file observer and provider adapter

**Status:** NOT AUTHORIZED. Depends on Phase 1 and G1; can proceed without
approved publishers because absence must fail closed.

**Scope**

- Implement one-shot bounded discovery for `runtime_status/v1/<component>/`
  under `get_config_dir()`: directory absence -> unavailable/`UNKNOWN`, ignore
  `.tmp-*`, candidate cap, reject multiple fresh valid records as ambiguous,
  reject reparse/symlink/junction/escape, strict schema validation, timestamp
  freshness/skew validation, provenance/component/identity checks.
- Open final files read-only; read at most approved bytes; no create/write/
  rename/delete/cleanup/ACL modification/take-ownership/elevation; no polling,
  retry loop, background thread/timer/watcher. One-shot errors are `UNKNOWN`.
- Return provider-compatible values for the existing optional provider inputs
  of `HealthSnapshotBuilder`: supervisor status value/absent, recovery
  absent (`UNKNOWN`), model runtime data/registry or explicit model-data
  mapping consistent with existing `_model_data`/performance semantics. A
  valid model record with no observations maps to `UNVERIFIED`, never
  operational.
- Isolate adapter exceptions with existing `_call_provider`/snapshot error
  behavior; redact errors via existing `observability/redaction.py`; never
  print/log raw malformed content.
- Do not compute competing overall health; `HealthSnapshotBuilder` existing
  rules remain the only overall decision point. No router/scheduler/engine/
  model loading/GPU init/registry mutation/recovery execution from reads.
- Do not wire the CLI in this phase beyond what is needed for unit adapter
  tests; Phase 7 owns CLI activation under G4.

**Expected files (PROPOSED, absent today)**

- `src/openjarvis/observability/runtime_status/reader.py`
- `src/openjarvis/observability/runtime_status/adapter.py`
- `tests/observability/test_runtime_status_reader.py`
- `tests/observability/test_runtime_status_readonly.py`

**Dependencies**

- Phase 1 strict schema/validator and G1 limits/freshness approvals.
- Existing `observability/snapshot.py` provider/mapping/overall rules,
  `observability/performance.py`, `observability/readonly.py` read-only
  philosophy, `observability/redaction.py`, and `core/paths.py`.
- No publisher required for fail-closed acceptance.

**Acceptance criteria**

- Valid fresh authorized records map correctly; stale/future-beyond-skew,
  malformed/oversized/unsupported/wrong-identity/multiple-fresh/permission/
  reparse/sharing errors all yield `UNKNOWN` (or unavailable) with no crash
  and never operational/healthy from file presence.
- Valid empty model observations -> `UNVERIFIED`; missing Recovery remains
  absent/`UNKNOWN`.
- Read-only guarantee on success and all failures: no directory/file/temp/
  lock/sidecar creation or modification, no ACL changes, no deletion, no
  polling, no retry loop, no background timer/thread.
- No engine/model/GPU/registry/recovery side effects; mock assertions prove
  these surfaces are never called during observation.
- Provider exception becomes `UNKNOWN`/error source, redacted; existing
  overall-health tests remain valid.

**Required tests (future)**

Zero/one/multiple fresh valid records; missing root/component/file; mixed
valid+invalid/stale records fail closed safely; malformed/duplicate keys/
unsupported schema/oversized/depth/string/list/directory caps; wrong
component/provenance/pid mismatch; stale/future/skew/clock rollback; PID reuse
and identity/nonce ambiguity; reparse/symlink/junction/path escape; permission
denied/sharing violation one-shot; `.tmp-*` ignored and not deleted; read-only
filesystem snapshots before/after; no engine/registry/recovery calls; valid
empty model -> `UNVERIFIED`; adapter exception redaction; existing 33
observability tests remain green when run.

**Rollback**

Remove/revert Phase 6 module/tests. No runtime component is publishing through
new wiring unless later phases exist; CLI wiring is Phase 7 and can remain
unwired. No persistent data migration.

**Approval gate**

G1 + Phase 1 review. G4 is required before Phase 7 exposes this adapter via
CLI.

---

## 8. Phase 7 — CLI and diagnostics wiring

**Status:** NOT AUTHORIZED. Requires G4 in addition to Phase 6.

**Scope**

- Wire read-only observer results into `health_status` and
  `diagnostics_status` calls to `collect_health_snapshot(...)` in
  `src/openjarvis/cli/observability_cmd.py`, preserving all other inputs
  (`history_db`, `telemetry_db`, limits) and existing optional-provider
  behavior.
- Preserve absent provider semantics: no approved publisher/file ->
  Supervisor/Recovery `UNKNOWN`; fresh CLI process Model Runtime empty ->
  `UNVERIFIED`; valid observed records normalize through existing snapshot
  rules. No synthetic availability, no file-existence health.
- Preserve reliability `not_present` behavior: no `recovery` history/provider
  fabricated, `attempt_count: None`, ordinary operation receipts never
  recovery attempts. No new history source unless separately approved later.
- Preserve read-only CLI guarantees (no file/dir creation or modification, no
  secrets/raw malformed content, unknown never healthy) and diagnostics answer
  wording for stale/historical-only/ambiguous/unverified states.
- Do not change update-check behavior unless U-8 is separately approved; do
  not alter unrelated CLI commands or model/routing behavior. No Mission 16
  actions or recovery execution/re-arm/resume from CLI health.
- No config/flag enabling discovery beyond approved read-only path semantics
  is required unless separately approved; no writer controls exposed in CLI.

**Expected files (PROPOSED touches; existing files are verified)**

- Modify `src/openjarvis/cli/observability_cmd.py` only for adapter provider
  wiring/read-only output as approved.
- Possibly modify `src/openjarvis/observability/runtime_status/adapter.py` or
  existing diagnostics formatting only if required and approved for truthful
  unknown/stale/unverified wording; avoid unrelated formatting changes.
- Update future tests in `tests/cli/test_observability_cmd.py` and/or new
  `tests/cli/test_observability_runtime_status.py` (PROPOSED future tests; not
  created now).

**Dependencies**

- Phase 6 complete and approved.
- G4 CLI activation approval.
- U-8 separate decision if any update-check behavior change is desired.
- Existing `cli/observability_cmd.py` snapshot/reliability behavior and
  `tests/cli/test_observability_cmd.py` guarantees.

**Acceptance criteria**

- `jarvis health`/`jarvis diagnostics` read on demand, create nothing,
  modify nothing, poll never, leak no secrets, and never report unknown/stale/
  malformed/unverified/ambiguous as healthy.
- With no status files, output remains fail-closed (`UNKNOWN` missing
  Supervisor/Recovery; `UNVERIFIED` Model Runtime in fresh CLI). With valid
  fresh approved records (test fixtures), output maps through existing
  `HealthSnapshotBuilder` rules only.
- Reliability views still `not_present`, `attempt_count: None`, no receipt
  classification change.
- No engine/model/GPU/recovery/routing side effects; no new background work;
  existing CLI observability tests remain green when run.

**Required tests (future)**

CLI with missing status root no creation; existing fixture record unchanged
bytes/mtime/ACL after commands; malformed/oversized/stale/ambiguous permission
error -> redacted `UNKNOWN` and no crash; valid supervisor/model mappings;
empty model -> `UNVERIFIED`; recovery absent/NOT_PRESENT; no token/secret/
raw-body leakage in human and JSON output; unknown never healthy; no engine/
registry/recovery calls; update-check behavior unchanged unless U-8 approved;
existing reliability tests unchanged; existing 6 CLI observability tests
remain green when run.

**Rollback**

First remove observer provider arguments from CLI wiring to restore previous
lookup behavior, then revert Phase 7 code/tests. Status files, if any, are
ignored by the reverted CLI; no data migration/deletion needed. Do not modify
or delete user status files as part of rollback.

**Approval gate**

G4 explicit approval before CLI wiring. Phase 8/9 acceptance before Phase 10
enablement.

---

## 9. Phase 8 — Failure injection and Windows robustness verification

**Status:** NOT AUTHORIZED. Depends on applicable implemented surfaces from
Phases 2–7 (publisher phases may be absent/not applicable; reader and
primitive paths still testable).

**Scope**

- Implement automated fault-injection tests for every relevant failure mode
  in `MISSION_7H2_FAILURE_MODE_ANALYSIS.md`: interrupted publication/replace,
  lock contention, permission/sharing denial, reparse/symlink/junction/path
  escape, malformed/oversized/duplicate-key/unsupported/corrupt records,
  stale/future/skew, restart/PID reuse/identity collision, orphan temps,
  multiple instances/ambiguous records, provider exceptions, read-only
  violations, redaction and no-secret-leak.
- Exercise Windows 11 current-user ACL creation/validation and no-elevation
  behavior in an environment approved for testing; test injection seams must
  not weaken production validation or require privileged user changes outside
  test-owned temp locations.
- Verify Mission 16 invariants under faults: no re-arm/resume/recovery
  execution, no memory TTL/expiry/deletion changes, no privilege/security
  policy change, no model loading/inference/GPU init/registry mutation from
  status paths, no polling/repair/cleanup by readers.
- Document any test-only temporary directory usage under approved test temp
  locations, not the user's real OpenJarvis root. Do not touch real user state.

**Expected files (PROPOSED, absent today)**

- `tests/observability/test_runtime_status_failures.py`
- `tests/observability/test_runtime_status_windows.py` (extend Phase 2 tests)
- `tests/observability/test_runtime_status_mission16.py`
- Only if actual code defects emerge, minimal fixes within approved phase
  scope with explicit review; no scope expansion into routing/recovery/auth.

**Dependencies**

- Applicable implementation phases complete; G1/G2/G4 decisions as relevant.
- Approved Windows test environment/permissions without elevation.
- Failure table and Mission 16 invariant list.

**Acceptance criteria**

- Every failure row has at least one deterministic failing-path test proving
  fail-closed behavior and resource bounds.
- All read-only checks confirm zero file/dir/ACL changes and no retry/polling
  or side-effect calls.
- Windows ACL/reparse/sharing tests pass in authorized environment; any
  environment limitation is reported honestly, not masked.
- No Mission 16 or routing/offload invariant regression.
- Test failures are fixed only within authorized phase scope; unresolved
  blockers are reported rather than weakening tests/fail-closed behavior.

**Required tests (future)**

All failure-mode rows and security/read-only/side-effect checks listed in
`MISSION_7H2_FAILURE_MODE_ANALYSIS.md` Sections 2, 4, 6, and 7. No specific
test run is claimed by this documentation.

**Rollback**

Revert fault-injection test additions and any scoped fixes if rejected; no
runtime data migration. Rollback must not revert unrelated pre-existing
working-tree changes in the repository.

**Approval gate**

Test scope approved under G0/G4; results reviewed at G5 before acceptance.

---

## 10. Phase 9 — Performance and resource regression verification

**Status:** NOT AUTHORIZED. Depends on Phases 3/4 (if applicable), 6, and 7.

**Scope**

- Design and run before/after measurements on an approved representative
  environment for: interactive request/streaming responsiveness with status
  publisher enabled; publication cost/failure behavior off request path; CLI
  health/diagnostics added cost and memory with 0/1/max-size/malformed records;
  parse/directory bounds; no extra persistent threads/timers/polling.
- Regression-verify routing/offload invariants: 4B default/main, 2B fast lane
  gated/off by default, 9B explicit-only, `MEASURED_OFFLOAD` `2b=25`, `4b=0`,
  `9b=20`, no routing-residency-scheduling-cost changes, no model
  loading/swapping/inference/GPU init added by status paths.
- Establish acceptance thresholds/deltas only in the authorized implementation
  approval; this Mission 7H.2 document invents no benchmark numbers and claims
  no measurements.
- Ensure measurements do not mutate user data/status files outside approved
  test temp state and do not perform inference just to populate status.

**Expected files (PROPOSED, absent today)**

- `tests/observability/test_runtime_status_performance.py` for structural/
  bounded-cost and routing/offload preservation assertions.
- An approved measurement/report artifact path defined during implementation
  approval; results reported from actual runs only.

**Dependencies**

- Applicable publisher/observer/CLI phases complete.
- G4/G5; approved benchmark environment and thresholds.
- Verified existing routing/offload policy and test inventory.

**Acceptance criteria**

- No unbounded resource growth from malformed/oversized/capped inputs or
  repeated CLI invocations; caps enforced pre-allocation where required by
  approved design.
- No added blocking work on interactive/streaming/model call paths; optional
  heartbeat (if approved) demonstrably does not trigger model loading or
  inference.
- No engine calls/model loads/swaps/GPU init/registry mutation from status
  read/write paths; routing/offload/scheduling behavior unchanged.
- Before/after measurements documented honestly with environment/method; no
  invented numbers; any regression blocks Phase 10.

**Required tests (future)**

Bounded reader cost at cap boundaries; directory candidate cap; malformed/
oversized rejection without large allocation; read-only CLI invocations no
side effects; no engine/registry side-effect mocks; publisher off-hot-path
structural/isolation verification; routing policy and `MEASURED_OFFLOAD`
constant assertions; before/after latency/CPU/RSS measurement report from an
authorized run.

**Rollback**

Revert measurement/test additions and any code changes if performance
acceptance fails; feature remains not enabled/unwired; no data cleanup
required beyond approved test-owned temp files.

**Approval gate**

G5 review of actual measurement evidence and thresholds before Phase 10.
No benchmark figures are asserted or fabricated by this roadmap.

---

## 11. Phase 10 — Runtime acceptance and enablement decision

**Status:** NOT AUTHORIZED. Final phase depends on successful Phase 8 and
Phase 9 evidence and all applicable gates.

**Scope**

- Produce an acceptance record based on actual authorized implementation and
  test results (not this mission), covering approved schema/owner scope,
  failure behavior, security/read-only guarantees, Mission 16 invariants,
  performance/routing preservation, and documentation/operator behavior.
- Verify CLI reports truthful `UNKNOWN`/`UNVERIFIED`/stale/historical states
  and never file-existence health; verify no missing component (especially
  Recovery) is misrepresented.
- Obtain explicit user approval to enable/merge/roll out. If G2/G3 are not
  approved, accept that Supervisor/Recovery remain `UNKNOWN` and no publisher
  exists for them; do not treat missing features as temporary bugs to patch
  with fake data.
- Define operational rollback/disable instructions (disable publisher wiring,
  keep readers fail-closed, leave user files untouched) and monitoring-free
  observational scope; no new daemon/service or background maintenance agent.

**Expected files (future acceptance artifacts; not created now)**

- Future implementation acceptance record/report under `docs/architecture/`
  with a name approved at implementation time.
- No runtime file changes beyond already approved phases; no new config or
  dependencies.

**Dependencies**

- Any approved implementation phases complete; Phase 8 fault tests and Phase
  9 performance review complete with real results.
- G5 explicit release acceptance and user enablement approval.

**Acceptance criteria**

- Actual test/measurement results recorded and verified; unresolved
  environment limitations disclosed; no documentation-only claim treated as
  implementation evidence.
- All Mission 16, security, read-only, schema, failure, performance, routing,
  and offload requirements satisfied for the approved scope.
- Feature is observational only; no route/scheduler/model/recovery/memory/
  security-policy change.
- Explicit decision recorded for each unresolved item U-1 through U-8 and for
  each conditional phase (3, 4, 5). Missing owner/source outcomes are recorded
  as not implemented/fail-closed, not waived.

**Required tests**

Complete regression run of existing observability (currently 33), CLI
observability (currently 6), model health (currently 13), wake supervisor
(currently 15), plus all newly authorized runtime-status schema, publisher,
reader, CLI, Windows permission/reparse, failure-injection, Mission 16,
read-only, and performance tests. Results must come from actual authorized
runs; this roadmap does not claim they ran or passed.

**Rollback**

Disable/remove publisher hook wiring first; revert CLI provider wiring to
restore prior fail-closed behavior; then revert new runtime-status modules/
tests per approved change control. Do not delete or modify user status/memory/
session files as rollback; stale/ignored state ages out by freshness rules.
Preserve all pre-existing working-tree modifications/untracked files.

**Approval gate**

G5 final acceptance and explicit user enablement approval. Documentation
readiness is not permission to enable implementation.

---

## 12. Comprehensive test architecture (future; none created now)

### 12.1 Test layers

| Layer | Purpose | Proposed/Existing test locations |
| --- | --- | --- |
| Unit schema/validation | Strict field/type/enum/allowlist/limits/version/redaction behavior without I/O side effects | Future `tests/observability/test_runtime_status_schema.py` |
| Publisher primitives | Temp-write/atomic replace/lock/cleanup/reparse/permissions/injected faults | Future `tests/observability/test_runtime_status_writer.py`, `..._windows.py` |
| Component content builders | Real-source-only mapping, empty/unverified semantics, allowlist/no-secret, no side effects | Future `tests/observability/test_runtime_status_model_runtime.py`, `..._supervisor.py` (only if authorized) |
| Read-only observer | One-shot bounded discovery/validation/freshness/ambiguity/read-only/no-poll/no-side-effect | Future `tests/observability/test_runtime_status_reader.py`, `..._readonly.py` |
| CLI integration | Wiring, fail-closed output, no creation/modification/secrets, reliability unchanged | Existing `tests/cli/test_observability_cmd.py` plus future `tests/cli/test_observability_runtime_status.py` |
| Failure injection | All failure-table rows, Windows sharing/permission/reparse, Mission 16 invariants | Future `tests/observability/test_runtime_status_failures.py`, `..._mission16.py` |
| Performance/regression | Bounds, no request-path work/engine calls, routing/offload preservation, actual measurement report | Future `tests/observability/test_runtime_status_performance.py` + approved measurement report |
| Existing regression | Existing snapshot/diagnostics/events/performance/redaction/CLI/model-health/wake-supervisor behavior | Existing tests inventoried in blueprint Section 1.5 (not run here) |

### 12.2 Requirement-to-test matrix

| Requirement area | Minimum future coverage | Phase |
| --- | --- | --- |
| Valid/invalid JSON, duplicates, non-UTF-8/BOM, non-finite values | Strict parser/validator accept/reject tests for every field/type/enum | 1 |
| Schema compatibility | Version 0/2/non-integer/future, additive/unknown field rejection in v1, no rewrite | 1 |
| Component ownership/allowlists | Supervisor token/raw-error exclusion; model measured fields only; Recovery no publisher/details | 1, 3, 4, 5 |
| Limits/resource bounds | Oversized file/string/list/depth, candidate cap, rejection before unbounded allocation | 1, 6, 8, 9 |
| Atomic publication/interrupted writes | Crash before/after replace, failed replace, prior snapshot intact, no torn final | 2, 8 |
| Concurrent writers/duplicate identity/PID reuse/restart | Lock contention/skip, thread/process races, fresh nonce/UUID/sequence reset, ambiguity/PID reuse -> `UNKNOWN` | 2, 6, 8 |
| Freshness/clock skew/stale | Fresh mapping, stale -> `UNKNOWN`, future-beyond-skew/rollback invalid, historical-only detail | 6, 7, 8 |
| Windows permissions/ACL/no elevation | Current-user ACLs, broad ACL denied, permission failure non-fatal, no ACL repair/elevation | 2, 6, 8 |
| Reparse/path safety | Symlink/junction/reparse root/dir/file, path escape, reserved/long/case-collision names | 2, 6, 8 |
| Antivirus/file-lock/sharing | Held handle/replace/read failure preserves prior/returns `UNKNOWN` once, no retry loop | 2, 6, 8 |
| Orphan temp files | Ignored by reader, never deleted by reader, owner cleanup bounded/own-prefix only if approved | 2, 6, 8 |
| Multiple active instances | Ambiguity -> `UNKNOWN`, no mtime merge/tie-break; single-owner lock enforced | 2, 6, 8 |
| Read-only guarantees | Missing root creates nothing; records unchanged bytes/mtime/ACL; no temp/lock/sidecars; no cleanup | 6, 7, 8 |
| No polling/background/side effects | No extra timer/thread/retry loop; no engine/model/GPU/registry/recovery calls | 6, 7, 8, 9 |
| Redaction/security | No token/secret/raw-body leak in record, log, human/JSON CLI error; untrusted JSON never executed/followed | 1, 3, 4, 6, 7, 8 |
| Provider failure isolation | Adapter exception/error -> `UNKNOWN`/error source, redacted, no CLI crash, not green | 6, 7, 8 |
| Recovery absence | `UNKNOWN` component, `NOT_PRESENT` history, `attempt_count: None`, no synthetic events/recovery execution, receipts not attempts | 5, 6, 7, 8 |
| Supervisor absence/real source | Missing owner -> no operational claim; only approved real status mapped; token never persisted; no re-arm/run_turn/resume | 4, 6, 7, 8 |
| Model Runtime empty/measured | Empty observations -> `UNVERIFIED`; measured mapping; no inference/loading/GPU init/registry mutation; freshness alignment | 3, 6, 7, 8 |
| Mission 16 invariants | No re-arm/resume/recovery execution/TTL-expiry-deletion/privilege/security-policy changes; freshness unrelated to TTL | 8 |
| Performance/routing preservation | 4B default, 2B gated fast lane off by default, 9B explicit-only, `MEASURED_OFFLOAD` `2b=25`/`4b=0`/`9b=20`, no hot-path block/model swaps, bounded reader cost | 3, 6, 7, 8, 9 |
| Existing suite regression | Existing 33 observability + 6 CLI + 13 model health + 15 wake supervisor tests remain green when actually run in implementation | 8, 9, 10 |

### 12.3 Test execution policy for future implementation

- Run only in an authorized implementation phase on approved environments;
  report actual results including failures/limitations.
- Windows ACL/reparse/sharing tests require an appropriate Windows 11 test
  environment; do not require elevation or alter real user ACLs/profile state.
- Use isolated test-owned temp directories for status roots; never point tests
  at real user status/memory/session data.
- Do not install new browser/test tooling or dependencies unless separately
  approved in implementation scope.
- No Mission 7H.2 test results are claimed.

---

## 13. Unresolved decisions carried from Mission 7H.1

All remain **REQUIRES APPROVAL**; none is approved by this roadmap.

| ID | Decision | Blocks |
| --- | --- | --- |
| U-1 | Exact `stale_after_seconds` per component and future clock-skew tolerance. Proposed illustrative values: supervisor 90 s with optional 30 s heartbeat, model_runtime 120 s aligned to `DEFAULT_COOLDOWN_SECONDS`, skew 5 s; all unapproved. | Phases 1/2/6 finalization; freshness acceptance |
| U-2 | Whether an optional owner-side low-frequency heartbeat is allowed at all, cadence, and proof it never triggers model loading/inference. Reader polling remains forbidden regardless. | Phases 3/4 owner cadence; freshness acceptance |
| U-3 | Actual approved owner process for `supervisor` and `model_runtime` publishers, given both real sources are in-process only today. No owner selected or authorized. | Phases 3 and 4 start |
| U-4 | Recovery publisher and durable Recovery source/engine. None exists in primary repo; no recovery file may be produced until separately approved with source/owner/schema details. | Phase 5; recovery remains `UNKNOWN`/`NOT_PRESENT` |
| U-5 | Exact numeric limits/directory candidate cap (proposed 64 KiB file, depth 4, string 256 / model 160 / engine 80, list 50, candidate-record bound) and final storage path confirmation (`get_config_dir()/runtime_status/v1/...`). | Phases 1, 2, 6 validation/bounds |
| U-6 | Multiple live same-component instance policy. Current draft fails closed as `UNKNOWN`; whether a single stable owner path or explicit aggregation is ever allowed requires separate decision. | Phases 2, 6 ambiguity handling |
| U-7 | Owner-side cleanup/retention policy for obsolete records and orphan `.tmp-*` files; reader never deletes/repairs. | Phase 2 cleanup hook and disk footprint acceptance |
| U-8 | Whether observability CLI update-check skipping is adopted separately; outside this transport. Existing update-check path still occurs. | Separate CLI change only if approved; not part of status transport |

Additional explicit decisions required before implementation:

- Overall Mission 7H implementation authorization (architecture approval does
  not authorize code).
- Confirmation that status is strictly observational and must never be an
  authentication/control channel or health-decision input.
- Approval of the exact proposed future file names/owner module edits for the
  implementation scope, or revision of them during implementation review.

---

## 14. Roadmap completion criteria for review

The documentation set is ready for implementation review because it:
identifies verified architecture and missing sources; defines end-to-end
proposed data flow with preserved existing status semantics; specifies
failure/security/performance analysis and test obligations; and sequences ten
phases with explicit dependencies, acceptance, tests, rollback, and approval
gates without inventing owners or benchmarks.

**Mission 7H.2 makes no implementation authorization claim. Implementation
requires G0 explicit approval and the unresolved decisions/gates above. No
runtime code, tests, configuration, dependencies, or transport were added or
modified by this mission.**

**End of roadmap.**
