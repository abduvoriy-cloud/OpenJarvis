# Mission 7H.2 — Integration Blueprint for Persistent Runtime Status

**Final status: READY FOR IMPLEMENTATION REVIEW — DOCUMENTATION ONLY — NOT IMPLEMENTED**

**Approved architecture direction:** Option A, per-component atomic JSON status
snapshots. Architecture approval is not implementation approval. Mission 7H
implementation remains **NOT APPROVED** until the user resolves the open
decisions and explicitly authorizes implementation.

Companion documents:

- [`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md)
- [`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md)
- [`MISSION_7H2_IMPLEMENTATION_ROADMAP.md`](MISSION_7H2_IMPLEMENTATION_ROADMAP.md)
- [`MISSION_7H_PERSISTENT_RUNTIME_STATUS_PROPOSAL.md`](MISSION_7H_PERSISTENT_RUNTIME_STATUS_PROPOSAL.md)
- [`MISSION_7G3_AUDIT_CLOSURE_REPORT.md`](MISSION_7G3_AUDIT_CLOSURE_REPORT.md)

**Evidence standard used in this blueprint**

- **VERIFIED** means directly observed in the primary repository
  `C:\Users\i7\AppData\Local\OpenJarvis\src` on branch `main`, HEAD
  `debe66644223943788c843e1c5341b3e421c9f10`.
- **PROPOSED** means future architecture described for review. It does not
  exist in the primary repository and is not implemented or authorized by
  this document.
- The sibling `jarvis-phase16` repository was not used as an implementation
  basis and was not modified.
- This mission adds documentation only. It does not add runtime code, tests,
  configuration, dependencies, schema validators, publishers, readers, or a
  JSON transport.

---

## 1. Verified architecture inventory

### 1.1 Runtime lifecycle and state-ownership anchors

These are the existing primary-repository surfaces that determine where an
owner process can live, when it starts and stops, and how it may publish
without blocking interactive work.

| Surface | Verified location | Verified behavior | Runtime-status implication |
| --- | --- | --- | --- |
| Per-user OpenJarvis root | `src/openjarvis/core/paths.py::get_config_dir` (line 82) | Resolves `$OPENJARVIS_HOME` > `$XDG_DATA_HOME/openjarvis` > `~/.openjarvis`, returns an absolute path, and rejects locations inside the OpenJarvis source tree. | PROPOSED status files belong under this existing per-user root, not a new system-wide location. |
| System container | `src/openjarvis/system/core.py::JarvisSystem` (line 53), `close()` (line 413) | Holds the assembled long-lived runtime and has an explicit close path. | A future publisher, if authorized here, must be lifecycle-owned and must not extend shutdown indefinitely. |
| System assembly | `src/openjarvis/system/builder.py::SystemBuilder` (line 33) | `build()` constructs runtime components and calls engine health around line 454. | Status publication must not add engine calls, inference, model loading, or GPU initialization to assembly. |
| HTTP/API runtime | `src/openjarvis/server/app.py::create_app` (line 163) | Creates the FastAPI app with shutdown handlers at lines 361, 520, 549, and 556. | Shutdown publication, if any, is best effort; it must not be required for correctness or safety. |
| Server process wrapper | `src/openjarvis/server/daemon.py::DaemonServer` (line 14) | Existing server daemon lifecycle wrapper. | A possible host-process candidate only; it is not currently a status publisher. |
| Gateway daemon | `src/openjarvis/daemon/gateway.py::GatewayDaemon` (line 6) | Existing gateway daemon. | A possible host-process candidate only; it is not currently a status publisher. |
| Session expiry | `src/openjarvis/daemon/session_expiry.py::SessionExpiryHook` (line 8) | Existing session-expiry hook. | Status freshness and TTL must never be wired into expiry or deletion policy. |
| Session storage/lifecycle | `src/openjarvis/sessions/session.py::SessionIdentity`, `Session`, `SessionStore` (close at line 503) | Stores sessions and has a close path. | Sessions are not recovery attempts or component status snapshots. |
| Event bus | `src/openjarvis/core/events.py::EventBus` (line 124; `subscribe` line 141, `publish` line 157, `get_event_bus` line 312) | Synchronous in-process publish/subscribe; subscribers execute in the publishing thread. | A publisher must not be attached synchronously to latency-sensitive interactive paths without an approved non-blocking design. |
| Telemetry store | `src/openjarvis/telemetry/store.py::TelemetryStore` (line 164; `record` line 260, `flush` line 339, `list_recent` line 369, `subscribe_to_bus` line 387, `close` line 407) | Existing SQLite-backed telemetry/event persistence. | Runtime status is not a telemetry table and does not reuse operation receipts as component status. |
| Wake CLI status | `src/openjarvis/cli/wake_cmd.py` (`_status_payload` line 29, `status` line 93) | Reads wake-stage state for the wake command. | This is wake-stage state, not a global Supervisor or Recovery status source. |

No verified surface currently publishes a per-component runtime-status JSON
snapshot.

### 1.2 Existing status producers and their real limits

| Component identifier | Verified source today | Process boundary | What is actually known | What does not exist |
| --- | --- | --- | --- | --- |
| `supervisor` | `src/openjarvis/speech/_wake_supervisor.py::WakeSupervisor.status()` returning `SupervisorStatus`; assembled/used by `speech/_assistant_loop.py` | In-process, wake-listener-scoped object | Wake-word policy state, armed/token state, detector, microphone, TTS fields, error text, bounded counters; `SupervisorStatus.as_dict()` exists (line 73). | No global Task/Process Supervisor and no durable cross-process Supervisor status publisher. `SupervisorStatus.token` must never be persisted. |
| `recovery` | None | None | Recovery component status is absent. Existing snapshot provider default is `UNKNOWN`. | No durable Recovery Engine, no `recovery_attempts`, no `read_recovery_history`, no `session_lifecycle` or `action_records` recovery store, and no trustworthy recovery provider. |
| `model_runtime` | `src/openjarvis/intelligence/model_health.py::ModelHealthRegistry` | In-process, thread-safe measured-observation registry; default registry from `get_default_registry()` (line 363) | Only real call outcomes observed in that process. Tri-state `ModelHealth.availability()` can be `True`, `False`, or `None`; `to_dict()` and registry `snapshot()` expose measured fields. | No persistent registry, no cross-process publisher, and no default-registry observations in a fresh CLI process. Empty observations must remain no-claim. |

Verified ModelHealth consumers that remain unchanged by this blueprint:

- `src/openjarvis/intelligence/pipeline.py` uses injected health or
  `get_default_registry()` (lines 195 and 205), and reads registry
  filter/latency/snapshot data while preparing a request (including
  `health_snapshot` around lines 365–366).
- `src/openjarvis/orchestration/coordinator.py` accepts `model_health`
  (constructor around lines 907 and 939), computes model costs from residency
  and health data (`_model_costs` around line 1080), routes using measured
  health latencies/costs (`_route` around line 1110), filters candidates and
  reports `result.model_health` (around line 2659), and records call outcomes
  through `observe_outcomes` (around line 2899).
- `src/openjarvis/agents/jarvis.py` passes `model_health=pipeline.health`
  (line 212) and includes the model-health dictionary in its result (line 334).

These are routing/health-decision consumers. The persistent status transport
is observational output only and does not feed them.

### 1.3 Verified observability reader and health-snapshot pipeline

All of these APIs already exist in the primary repository:

| Surface | Verified anchors | Behavior relevant to runtime status |
| --- | --- | --- |
| Component and snapshot model | `src/openjarvis/observability/snapshot.py`: status constants lines 52–57; `_normalize_status` line 64; `_call_provider` line 219; `_component_from_value` line 233; `HealthSnapshotBuilder.__init__` line 457; `_component_probe` line 512; `_model_data` line 819 | Status constants are `operational`, `degraded`, `failed`, `stopped`, `unknown`, and `unverified`. A missing provider returns `unknown` with source unavailable. Existing overall-health rules do not label a snapshot healthy unless the required conditions hold, including Supervisor and Recovery operational and no unknown/unverified components. |
| Provider inputs | `snapshot.py::HealthSnapshotBuilder.__init__` | Accepts optional `supervisor_status`, `recovery_status`, `components`, `active_tasks`, `unknown_outcomes`, `orphan_operations`, `recent_errors`, `resource_probe`, `model_health_registry`, `event_log`, and related limits plus read-only database paths. | The provider contract needed by a future file observer already exists; no new health-decision model is required. |
| Model availability summary | `src/openjarvis/observability/performance.py::_model_availability_status` (line 130), `PerformanceSummary` (line 251), `build_performance_summary` (line 293) | Missing, empty, or unobserved registry information is reported as `unknown` details, not availability. | A fresh process with an empty registry must not claim model health. |
| Plain-language diagnostics | `src/openjarvis/observability/diagnostics.py`: `answer_is_jarvis_running` line 39, `answer_operational_components` line 58, `answer_active_task` line 76, `answer_what_failed` line 101, `answer_recovery` line 147, `answer_unknown_outcomes` line 174, `answer_intervention` line 196, `format_health_snapshot` line 268, `format_diagnostic_event` line 362 | Formats a `HealthSnapshot` into answers/lines without executing actions. | CLI and diagnostic wording must preserve unknown/unverified distinctions and must not infer health from file presence. |
| Read-only SQLite helper | `src/openjarvis/observability/readonly.py`: `READONLY_STATUS_OK`, `READONLY_STATUS_NOT_PRESENT`, `READONLY_STATUS_ERROR`, `readonly_query` using `mode=ro` | Opens existing data read-only and reports missing state without creating databases. | The future JSON file observer follows the same one-shot, no-creation, fail-closed philosophy for files. |
| Redaction | `src/openjarvis/observability/redaction.py`: `redact_text`, `redact_value`, `json_safe`, `_is_sensitive_key` | Provides existing redaction helpers for diagnostic values and errors. | Malformed external content and provider errors must be redacted; secrets/tokens must never enter snapshots. |
| Diagnostic events | `src/openjarvis/observability/events.py`: `DiagnosticEventType` (including `RECOVERY_ATTEMPT` and `UNKNOWN_OUTCOME`), `DiagnosticEventLog`, `EventBusDiagnosticAdapter` | Existing event vocabulary and log adapter. | A status-record read failure is not a recovery attempt, and status publication must not fabricate recovery events. |

### 1.4 Verified CLI wiring

- `src/openjarvis/cli/observability_cmd.py` detects the snapshot API through
  `_USE_SNAPSHOT_API`.
- `health_status` (line 186) and `diagnostics_status` (line 236) call
  `collect_health_snapshot(history_db=..., telemetry_db=...)` with **no**
  supervisor, recovery, component, or unknown-outcome providers.
- Therefore, in a fresh CLI process today, Supervisor and Recovery remain
  `UNKNOWN`, while Model Runtime remains `UNVERIFIED` because the default
  `ModelHealthRegistry` is empty in that process.
- Snapshot-shape `reliability_status` and `reliability_history` return
  `status: "not_present"`, with detail that no recovery-specific history
  source is available and `attempt_count: None`; they do not classify ordinary
  `operation_receipts` as recovery attempts.
- `src/openjarvis/cli/__init__.py::_should_skip_update_check` (line 30) only
  skips the update-check path for `--research` and `scan --data-boundaries`;
  observability commands can still trigger the normal update-check path.
  Whether observability commands should skip update checks is a separate
  decision (U-8) and is not part of this transport.

### 1.5 Existing test inventory relevant to integration

These tests exist in the primary repository. **They were not run for Mission
7H.2 and are not claimed to have passed in this mission.**

- `tests/observability/test_snapshot.py`: 8 tests, including default snapshot
  unverified/not misleadingly green, read-only/no file creation, and probe
  errors becoming unknown/error source not green.
- `tests/observability/test_diagnostics.py`: 5 tests.
- `tests/observability/test_events.py`: 10 tests.
- `tests/observability/test_performance.py`: 5 tests.
- `tests/observability/test_redaction.py`: 5 tests.
- `tests/cli/test_observability_cmd.py`: 6 tests, including read-only and
  no-secret-leak behavior, reliability not classifying operation receipts,
  missing databases not created, and unknown never healthy.
- `tests/intelligence/test_model_health.py`: 13 tests covering no-observation
  claims, measured success/failure, cooldown, filtering, `observe_outcomes`,
  snapshot shape, empty IDs, router preference by measured speed, and
  resetting the default registry.
- `tests/speech/test_wake_supervisor.py`: 15 tests, including never re-arming.

Observability total: 33 tests. CLI observability: 6 tests. Model health: 13.
Wake supervisor: 15. These counts are inventory facts only, not test results.

### 1.6 Verified missing dependencies

1. No global Task/Process Supervisor exists. `WakeSupervisor` is a wake-word
   policy object, not a global Supervisor.
2. No durable Recovery Engine or recovery-status source exists.
3. No persistent runtime-status schema, publisher, reader adapter, directory,
   or JSON transport exists.
4. No cross-process ModelHealth state exists. `ModelHealthRegistry` is
   process-local, and the default registry in a fresh CLI process contains no
   observations.
5. No owner process has been approved to publish `supervisor` or
   `model_runtime` status (U-3).
6. All freshness thresholds, heartbeats, limits, storage-path approval, and
   cleanup policies remain approval-required under Mission 7H.1 U-1 through
   U-8.

---

## 2. End-to-end proposed data flow

This is the **PROPOSED** data flow. None of the new publisher, file observer,
or transport components exists yet.

```text
Runtime Component (owner process; real in-process source only)
    |
    |  measured/existing state only; no inference, loading, or polling
    v
Owner-side Publisher (PROPOSED; only for an approved owner)
    |
    |  validate schema + allowlist + redaction; assign instance_id,
    |  session_nonce, sequence, updated_at; write same-directory temp file;
    |  atomic replace <instance_id>.json; bounded writer lock
    v
Atomic JSON Snapshot under get_config_dir()/runtime_status/v1/<component>/
    |
    |  READ ONCE ON DEMAND; read-only open; no create/repair/cleanup;
    |  no polling; bounded size/depth/list; no following reparse points
    v
Read-only Observer (PROPOSED adapter returning existing provider values)
    |
    |  validate component/provenance/freshness/identity; fail closed;
    |  ambiguous or invalid -> UNKNOWN / provider absent
    v
HealthSnapshot (existing HealthSnapshotBuilder rules)
    |
    |  existing normalization, model mapping, overall-health rules
    v
CLI (`jarvis health`, `jarvis diagnostics`, reliability views)
```

### 2.1 Publisher-to-file contract

A future approved owner publisher must, in this order:

1. Read only an actual in-process source owned by that process:
   `SupervisorStatus` for `supervisor` if an approved owner exists, or
   `ModelHealthRegistry.snapshot()`/`ModelHealth.to_dict()` measured data for
   `model_runtime` if an approved owner exists. Never synthesize availability
   or infer state from process existence.
2. Build `details` exclusively from the schema version 1 component allowlist.
   Omit unavailable optional facts rather than inventing values. Never include
   `SupervisorStatus.token`, raw exception bodies, prompts, transcripts,
   credentials, or free-form user content.
3. Detect a new process start and generate a fresh UUID `instance_id`, a fresh
   128-bit `session_nonce`, and `sequence = 0`. A process never reuses a prior
   nonce or continues a prior sequence.
4. Validate the complete document before publication: exact schema version 1,
   exact component enum, finite numeric fields, approved size/depth/string/list
   limits, provenance source allowlist, and component-specific details.
5. Serialize deterministic UTF-8 JSON bytes into a same-directory temporary
   file named with the approved `.tmp-<component>-<instance_id>-<pid>-<random>.json`
   pattern, with current-user permissions. Close the temporary file after the
   complete bytes are written; flush behavior follows the approved platform
   implementation.
6. Acquire the approved bounded writer lock for the component, then atomically
   replace the final path
   `<get_config_dir()>/runtime_status/v1/<component>/<instance_id>.json`.
   Lock acquisition failure skips publication and leaves the previous snapshot
   intact. Direct writes to the final path are forbidden.
7. Publish only on owner events or explicitly approved cadence, off the
   interactive request path and off synchronous model-call paths. A future
   heartbeat requires separate approval (U-2) and must never trigger model
   loading or inference.
8. Treat publication failure as non-fatal to the runtime component: keep the
   previous complete snapshot (subject to freshness) and do not block request
   handling, shutdown, recovery safety, or memory policy.

### 2.2 Reader-to-HealthSnapshot contract

A future read-only observer, invoked once when a CLI asks for a health
snapshot, must:

1. Resolve the existing per-user root through `get_config_dir()` and inspect
   only `runtime_status/v1/<component>/` for the required component.
2. Fail closed to absent/`UNKNOWN` if the root or component directory does not
   exist; create nothing.
3. Perform one bounded directory listing. Ignore `.tmp-*` names. Apply the
   approved candidate-file cap. Multiple fresh valid final records for one
   component are ambiguous and yield `UNKNOWN`, not a newest-file pick.
4. Open the single candidate read-only, without following reparse
   points/symlinks and without modifying bytes, timestamps, ACLs, or directory
   entries. Read at most the approved byte cap. A sharing/access error is a
   single observation failure, not a retry loop.
5. Strictly parse UTF-8 JSON: reject duplicate keys, non-object roots,
   non-finite numbers, unknown fields, missing required fields, schema version
   other than 1, wrong component/provenance, and disallowed details.
6. Validate timestamp: finite Unix seconds, no future time beyond approved
   clock-skew tolerance, and age not beyond the component's approved
   `stale_after_seconds`. Stale or invalid records are `UNKNOWN` with redacted
   historical-only detail; they can never become `OPERATIONAL`.
7. Return a provider value using the existing optional provider contract:
   - `supervisor` only when an approved future publisher and valid fresh record
     exist; otherwise `None`/absent provider path remains `UNKNOWN`.
   - `recovery` remains absent/`UNKNOWN` until a real durable Recovery source
     and publisher are separately approved; no file is expected in v1.
   - `model_runtime` only from a valid fresh record; a valid explicit
     no-observations state maps through existing model mapping to `UNVERIFIED`.
8. Never call an engine, load/swap a model, initialize GPU offload, probe a
   model endpoint, mutate `ModelHealthRegistry`, execute recovery, trigger
   re-arm/resume, or alter session/memory expiry.
9. Let `HealthSnapshotBuilder` apply the existing normalization and
   overall-health rules. The observer does not compute a competing notion of
   overall health, and file presence alone is never sufficient for
   `operational` or `healthy`.

### 2.3 Lifecycle event matrix (PROPOSED behavior)

| Event | Owner-side action | Reader-side result |
| --- | --- | --- |
| First owner start with an approved real source | Generate new `instance_id`/`session_nonce`, publish first complete snapshot at sequence 0 when safe and non-blocking. | If fresh/valid, normalize actual status; otherwise component remains `UNKNOWN`. |
| State transition in the real source | Rebuild allowlisted details, increment sequence, atomically replace same instance file off the interactive path. | Reads latest complete file once; status cannot improve beyond what the document truthfully states. |
| Optional approved heartbeat (U-2) | Bounded low-frequency refresh of `updated_at`/sequence without inference or loading. | Keeps a genuinely current observation fresh; missed heartbeats eventually become stale `UNKNOWN`. |
| Clean shutdown | Best-effort final publication of a truthful stopped/current state if that accurately reflects the source; never required for correctness. | Fresh stopped record stays stopped; absence/stale becomes `UNKNOWN`, never healthy. |
| Crash before replace | Only an ignored `.tmp-*` orphan may remain; prior final file is unchanged but subject to freshness. | Prior complete record is used only until stale; orphan ignored; never repaired/deleted. |
| Crash after replace | New complete snapshot is atomically visible. | Fresh valid record may be used by schema/freshness rules; record is not proof the process is still alive. |
| Process restart | New identity and nonce, sequence reset; old record is not refreshed and becomes stale. | Ambiguity if multiple fresh records exist; otherwise old record ages to `UNKNOWN`; no nonce/PID reuse trust. |
| Snapshot becomes stale | No required owner action; heartbeat is optional and approval-gated. | `UNKNOWN` with historical-only detail; never `OPERATIONAL`. |
| Multiple live instances or duplicate fresh records | Publishers must not race on one record; lock/approval policy governs writer behavior. | Ambiguous ownership -> `UNKNOWN`; no merge, no mtime choice. |
| Malformed/oversized/unsupported/schema-wrong file | No reader repair; owner publication may later replace its own file atomically. | `UNKNOWN` with redacted detail; no crash and no health. |

### 2.4 No-polling and no-file-existence-health rules

- The reader is demand-driven only. There is no watcher, polling loop, timer,
  retry-until-success behavior, or background refresh in the CLI or observer.
- `updated_at` is validated before any status field is trusted. A file's mere
  existence, size, mtime, directory entry, or process name is not health.
- Stale status never upgrades to `OPERATIONAL`. Missing Recovery means overall
  `healthy` is not achievable through the existing snapshot rules until an
  approved real Recovery provider exists; this is intentional fail-closed
  behavior, not a bug to paper over.
- No part of this flow feeds the model router, residency/scheduler, admission
  control, model-health filtering, or request path.

---

## 3. Component-specific integration findings

### 3.1 Supervisor

**Verified facts**

- `WakeSupervisor` in `src/openjarvis/speech/_wake_supervisor.py` is the only
  supervisor-named runtime policy object. `SupervisorConfig` defines bounded
  wake-turn recovery policy; `SupervisorStatus` (line 57) and `as_dict()`
  (line 73) expose current wake policy state, including `state`, `armed`,
  `token`, detector/microphone/TTS-related fields, errors, and counters.
- `WakeSupervisor.status()` (line 143) is read-only and does not touch audio.
  `run_turn()` (line 168) drives wake turns, with `is_given_up` (line 286) and
  `last_outcome` (line 296). Tests confirm it never re-arms on its own.
- `speech/_assistant_loop.py` constructs it in-process and uses its turns.
- There is no global Task/Process Supervisor and no persistent supervisor
  status surface.

**Integration decision for review**

- Preserve the `supervisor` component as `UNKNOWN` today. Do not create a
  publisher derived from `WakeSupervisor` unless the user approves a concrete
  owner process and clarifies that this wake object is the intended
  `supervisor` component meaning under U-3.
- A future approved publisher may copy only the allowlisted, redacted facts
  from a real `SupervisorStatus`. `token` and raw `last_error` text are
  forbidden. If the actual source cannot support an `operational` claim, the
  publisher must not claim it.
- The status transport must never call `run_turn`, re-arm, resume a wake
  listener, or change bounded recovery behavior.

### 3.2 Recovery

**Verified facts**

- No durable Recovery Engine exists in the primary repo. Searches find only
  speech/workflow/channel tests and localized helper names, not a durable
  recovery store or engine.
- There is no `recovery_attempts` table, no `read_recovery_history` function,
  no durable `session_lifecycle` or `action_records` recovery store.
- `health_status` and `diagnostics_status` pass no recovery provider, so
  component Recovery is `UNKNOWN`.
- Snapshot-shape reliability commands report `status: "not_present"`, detail
  that no recovery-specific history source is available, and
  `attempt_count: None`. They do not treat ordinary `operation_receipts` as
  recovery attempts.

**Integration decision for review**

- Keep `recovery` as `UNKNOWN` with no publisher and no status file in v1.
  Recovery-specific durable history remains `NOT_PRESENT`.
- Do not schedule a Recovery publisher as implementation-ready. It becomes
  implementable only if a real durable Recovery source/engine is designed and
  approved, then assigned an owner and schema allowlist (U-4).
- Publication, observation, or CLI health must never execute recovery, create
  synthetic `RECOVERY_ATTEMPT` events, or reclassify operation receipts and
  workflow rows as recovery attempts.

### 3.3 Model Runtime

**Verified facts**

- `src/openjarvis/intelligence/model_health.py` defines
  `DEFAULT_COOLDOWN_SECONDS = 120.0` (line 33), `ModelHealth` (line 46) with
  tri-state `availability()` and `to_dict()`, and `ModelHealthRegistry` (line
  124) with `observe` (line 140), `clear` (line 228), `health` (line 237),
  `status` (line 246), `latencies` (line 252), `snapshot` (line 261), `filter`
  (line 273), and `observe_outcomes` (line 314).
- `get_default_registry()` (line 363) is process-local.
- `pipeline.py` and `coordinator.py` consume the registry for health-aware
  filtering, latency/cost routing, and reporting; `observe_outcomes` records
  real call outcomes. `jarvis.py` passes and reports the pipeline health data.
- `performance.py::_model_availability_status` reports no observations as
  `unknown`; `snapshot.py::_model_data` maps `available` -> `operational`,
  `degraded` -> `degraded`, `unavailable` -> `failed`, and `unknown` ->
  `unverified`.
- The default registry in a fresh CLI process has no observations; therefore a
  CLI health read must not claim model availability from another process's
  memory.
- `src/openjarvis/engine/offload.py::MEASURED_OFFLOAD` is a read-only measured
  profile: `qwen3.5:2b` = 25, `qwen3.5:4b` = 0 (CPU), `qwen3.5:9b` = 20. It is
  not a status source and must not be mutated by status code.

**Cross-process problem that must be solved before publisher work**

The only real Model Runtime status source is in the process that observed
calls. A CLI process cannot see another process's default registry, and the
registry itself has no persistence or inter-process export. Therefore a
future `model_runtime` publisher must run inside an approved long-lived owner
process that actually holds the real registry (or receive an approved real
registry instance in that owner) and export only already-measured
observations. This owner selection is unresolved under U-3. Without an
approved owner, no `model_runtime` file is produced and the CLI process
remains `UNVERIFIED` for model runtime.

**Integration constraints**

- Publish only measured observations and their existing counters/latencies.
  Never synthesize availability, run trial inference, load models, initialize
  GPUs, or probe endpoints to populate status.
- Empty observations remain `UNVERIFIED`; measured failures/degradation remain
  failed/degraded subject to freshness and existing normalization.
- Export freshness proposed in 7H.1 is aligned to `DEFAULT_COOLDOWN_SECONDS =
  120.0` seconds as an approval-required starting point, not an approved
  constant.
- Status files are observational only: they must not change the 4B default,
  gated 2B fast lane, explicit-only 9B behavior, CPU/GPU/RAM/VRAM-aware
  scheduling, residency/cost calculations, routing, or model swaps.
- Export must happen off interactive request paths and off the call-outcome
  observation path's critical latency portion, with bounded work and no
  request-path blocking.

### 3.4 Shared integration boundary (PROPOSED module responsibilities)

No files below exist today; names are illustrative for implementation review,
not authorization to create them.

| Proposed responsibility | Boundary rule |
| --- | --- |
| Strict schema constants and validator | Pure validation of untrusted JSON bytes/objects against schema v1; no filesystem writes, no engine imports, no recovery execution. |
| Atomic publisher primitive | Owner-side same-directory temp write, lock, atomic replace, optional owner-only temp cleanup; accepts only already-built validated records; exposes failure without crashing the owner. |
| Read-only file observer | One-shot, bounded, read-only discovery/validation for one component; returns existing provider-compatible values or unavailable/unknown; never writes/repairs/cleans/polls. |
| Provider adapter wiring | Future integration into `collect_health_snapshot(...)` for CLI health/diagnostics only; preserves existing optional-provider and overall-health rules. |
| Owner integration | Only in an approved owner process with a real source; event-driven/coalesced publication off the interactive path; no router/scheduler/offload changes. |

### 3.5 Proposed integration touchpoints (future, not yet authorized)

- Reader adapter integration point: the optional `supervisor_status`,
  `recovery_status`, and model-health/model-data provider inputs accepted by
  `HealthSnapshotBuilder` and wired through `collect_health_snapshot(...)` in
  `cli/observability_cmd.py::health_status` and `diagnostics_status`.
- Publisher integration point: only an approved owner lifecycle surface (for
  example, an approved server/system owner), after U-3 selects the owner and
  the source ownership is proven. Existing lifecycle anchors listed in Section
  1.1 are candidates for review, not selected owners.
- No changes are proposed to `pipeline.py`, `coordinator.py`,
  `model_health.py` routing semantics, `offload.py`, speech supervisor policy,
  recovery behavior, session expiry, memory TTL, or model routing.
- No schema/publisher/reader/transport implementation is authorized by this
  blueprint.

---

## 4. Provenance, directory, and trust boundary summary

**VERIFIED:** `get_config_dir()` resolves the existing per-user root and
rejects source-tree locations. Existing observability readers are read-only
for SQLite (`mode=ro`), and redaction helpers exist. Existing `HealthSnapshot`
provider defaults are fail-closed for absent providers.

**PROPOSED, REQUIRES APPROVAL (U-5, U-1, U-2, U-6, U-7):**

```text
<get_config_dir()>/runtime_status/v1/<component>/<instance_id>.json
<get_config_dir()>/runtime_status/v1/<component>/.tmp-<component>-<instance_id>-<pid>-<random>.json
```

- `<component>` is one of `supervisor`, `recovery`, `model_runtime`.
- `<instance_id>` is a canonical lowercase UUID.
- Current-user ACLs only (inherited profile/system/admin ACLs may apply);
  broader write access is unacceptable. Readers never repair ACLs and never
  elevate.
- Reparse points, symlinks, junctions, and paths resolving outside the
  approved root are rejected fail-closed.
- Provenance sources in schema v1 are limited to an allowlist tied to the
  component; arbitrary paths, module imports, commands, or free-form metadata
  are invalid.
- Status payload limits and freshness thresholds remain approval-required as
  recorded in Mission 7H.1; the failure analysis and roadmap carry the same
  values as proposed-only.

---

## 5. Preserved Mission 16 and performance/routing invariants

The integration blueprint must not introduce any behavior that performs or
permits:

- automatic re-arm, automatic resume, or automatic recovery execution;
- memory TTL changes, automatic expiry/deletion of user data, or tying status
  freshness to memory/session expiry;
- privilege escalation or security-policy changes;
- model inference, loading, swapping, GPU initialization, or endpoint probes
  for status production/consumption;
- changes to the 4B default/main model, 2B gated fast lane (off by default),
  9B explicit-only behavior, measured offload profile (`2b=25`, `4b=0`,
  `9b=20`), CPU/GPU/RAM/VRAM-aware scheduling, concurrency policy, streaming
  responsiveness, or routing/cost logic;
- blocking the interactive request path for snapshot publication or health
  reading;
- reader-side polling, continuous retries, file creation, cleanup, repair, or
  synthetic availability.

A status record is passive observational data, never a command channel and
never proof of liveness or health by itself.

---

## 6. Source reference index

Verified primary-repository references used by this blueprint:

- `src/openjarvis/core/paths.py::get_config_dir` (line 82)
- `src/openjarvis/core/events.py::EventBus` (lines 124, 141, 157, 312)
- `src/openjarvis/telemetry/store.py::TelemetryStore` (lines 164, 260, 339,
  369, 387, 407)
- `src/openjarvis/system/core.py::JarvisSystem` (lines 53, 413)
- `src/openjarvis/system/builder.py::SystemBuilder` (lines 33, 454)
- `src/openjarvis/server/app.py::create_app` (lines 163, 361, 520, 549, 556)
- `src/openjarvis/server/daemon.py::DaemonServer` (line 14)
- `src/openjarvis/daemon/gateway.py::GatewayDaemon` (line 6)
- `src/openjarvis/daemon/session_expiry.py::SessionExpiryHook` (line 8)
- `src/openjarvis/sessions/session.py::SessionStore` (close line 503)
- `src/openjarvis/speech/_wake_supervisor.py::WakeSupervisor`,
  `SupervisorConfig`, `SupervisorStatus` (status/as_dict lines 57, 73, 143;
  run_turn line 168)
- `src/openjarvis/cli/wake_cmd.py::_status_payload` (line 29),
  `status` (line 93)
- `src/openjarvis/cli/observability_cmd.py::health_status` (line 186),
  `diagnostics_status` (line 236), snapshot-shape reliability responses
  (around lines 288 and 431)
- `src/openjarvis/cli/__init__.py::_should_skip_update_check` (line 30)
- `src/openjarvis/observability/snapshot.py` (status constants lines 52–57;
  normalization line 64; provider helper lines 219, 233; builder line 457;
  component probe line 512; model mapping line 819; overall-status rules)
- `src/openjarvis/observability/performance.py::_model_availability_status`
  (line 130), `PerformanceSummary` (line 251), `build_performance_summary`
  (line 293)
- `src/openjarvis/observability/diagnostics.py` answer/format functions (lines
  39, 58, 76, 101, 147, 174, 196, 268, 362)
- `src/openjarvis/observability/readonly.py::readonly_query` and status
  constants
- `src/openjarvis/observability/redaction.py` redaction helpers
- `src/openjarvis/observability/events.py` diagnostic event types/log/adapter
- `src/openjarvis/intelligence/model_health.py::DEFAULT_COOLDOWN_SECONDS`
  (line 33), `ModelHealth` (line 46), `ModelHealthRegistry` (line 124),
  API methods (lines 140, 228, 237, 246, 252, 261, 273, 314),
  `get_default_registry` (line 363), `reset_default_registry` (line 372)
- `src/openjarvis/intelligence/pipeline.py` (lines 195, 205, 365–366)
- `src/openjarvis/orchestration/coordinator.py` (lines 907, 939, 1080, 1110,
  2659, 2899)
- `src/openjarvis/agents/jarvis.py` (lines 212, 334)
- `src/openjarvis/engine/offload.py::MEASURED_OFFLOAD` (`qwen3.5:2b` 25,
  `qwen3.5:4b` 0, `qwen3.5:9b` 20)

**End of integration blueprint. No runtime code, tests, configuration,
transport, publisher, or reader implementation was added or modified.**
