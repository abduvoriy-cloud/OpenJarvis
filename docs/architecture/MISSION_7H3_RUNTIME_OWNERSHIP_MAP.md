# Mission 7H.3 — Runtime Ownership Map and Repository Architecture Investigation

**Final document status: DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED.
NO USER APPROVAL HAS BEEN ASSUMED.**

**Package status: CONDITIONALLY READY**

**Scope:** repository-wide architecture investigation, runtime ownership and
process-boundary mapping, Model Runtime deep integration review, and future
global Supervisor/Recovery integration-point analysis. This is documentation
and read-only investigation only. No runtime code, tests, configuration,
publisher, reader, daemon, schema validator, or transport was created or
modified.

**Primary repository:** `C:\Users\i7\AppData\Local\OpenJarvis\src`, branch
`main`, HEAD `debe66644223943788c843e1c5341b3e421c9f10`. `jarvis-phase16` was
not modified.

**Evidence labels:** **VERIFIED IMPLEMENTED** = directly observed runtime code;
**VERIFIED PARTIALLY IMPLEMENTED** = some pieces exist but the full subsystem
does not; **DOCUMENTED BUT NOT IMPLEMENTED** = design/decision docs only;
**NOT PRESENT** = no implementation found; **REQUIRES RUNTIME VERIFICATION** =
must be confirmed by a future authorized live experiment.

Cross-references:
[`MISSION_7H3_DECISION_REGISTER.md`](MISSION_7H3_DECISION_REGISTER.md),
[`MISSION_7H3_TRANSPORT_DESIGN.md`](MISSION_7H3_TRANSPORT_DESIGN.md),
[`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md),
[`MISSION_7H3_SECURITY_THREAT_MODEL.md`](MISSION_7H3_SECURITY_THREAT_MODEL.md),
[`MISSION_7H3_PERFORMANCE_ENGINEERING.md`](MISSION_7H3_PERFORMANCE_ENGINEERING.md),
[`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md),
[`MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md`](MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md).

Prior unchanged Mission 7H documents cross-referenced by this map:
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md),
[`MISSION_7H2_INTEGRATION_BLUEPRINT.md`](MISSION_7H2_INTEGRATION_BLUEPRINT.md),
[`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md),
[`MISSION_7H2_IMPLEMENTATION_ROADMAP.md`](MISSION_7H2_IMPLEMENTATION_ROADMAP.md).
Decisions **U-1 through U-8** are resolved as recommendations requiring explicit
user approval in
[`MISSION_7H3_DECISION_REGISTER.md`](MISSION_7H3_DECISION_REGISTER.md); no
approval is assumed by this ownership map (including U-1 freshness, U-2
heartbeat, U-3 ownership, U-4 Recovery, U-5 paths/limits, U-6 multiple
instances, U-7 cleanup, and U-8 CLI update-check).

---

## 1. Repository-wide classification

### 1.1 VERIFIED IMPLEMENTED (primary repository)

| Area | Exact file / class / function | Verified behavior |
| --- | --- | --- |
| Per-user state root | `src/openjarvis/core/paths.py::get_config_dir` (line 82) | Precedence `$OPENJARVIS_HOME` > `$XDG_DATA_HOME/openjarvis` > `~/.openjarvis`; absolute path; rejects paths inside OpenJarvis source tree (`_reject_source_tree`). |
| System container | `src/openjarvis/system/core.py::JarvisSystem` (line 53), `close` (line 413) | Holds assembled runtime (engine, tools, scheduler, telemetry, memory, sessions, channels, workflow, MCP); closes resources; `__enter__`/`__exit__` lines 437–440. |
| System assembly | `src/openjarvis/system/builder.py::SystemBuilder` (line 33), `build` (153), `_build` (180), `_resolve_engine` (445), `_setup_telemetry` (499), `_setup_sessions` (767) | Constructs engine/model/tools/bus/stores/system in the caller's process; no persistent status publisher. |
| Single-process HTTP server | `src/openjarvis/cli/serve.py` and `src/openjarvis/server/daemon.py::DaemonServer` (line 14), `run_server` (line 32) | `serve` ignores configured `server.workers != 1` (lines 251–255), builds engine/tools/`JarvisSystem`/`create_app` in one process and calls `run_server` (lines 899–901). |
| FastAPI app lifecycle | `src/openjarvis/server/app.py::create_app` (line 163) | Builds API app; shutdown handlers at lines 361, 520, 549, 556 (managed runtime shutdown, history store shutdown, analytics shutdown, memory service shutdown). |
| Gateway daemon | `src/openjarvis/daemon/gateway.py::GatewayDaemon` (line 6) | Composes channels/sessions/agents/scheduler; `start`/`stop` set `_running`; no HTTP status publisher. |
| Session expiry hook | `src/openjarvis/daemon/session_expiry.py::SessionExpiryHook` (line 8), `on_session_expiry` | Proactive memory flush before session reset; runs an ephemeral agent with memory/skill tools for conversations with enough turns. Not a status/recovery component. |
| Session store | `src/openjarvis/sessions/session.py::SessionIdentity` (52), `Session` (75), `SessionStore` (97), `maybe_decay` (145), `decay` (409), `close` (503) | SQLite session persistence with `max_age_hours` default 24.0; session decay deletes expired session rows; this is session data, not runtime-status freshness and not recovery. |
| Event bus | `src/openjarvis/core/events.py::EventType` (38), `Event` (102), `EventBus` (124), `subscribe` (141), `publish` (157), `get_event_bus` (312) | Thread-safe publish/subscribe; subscribers called synchronously in the publishing thread (lines 127–128). |
| Telemetry store | `src/openjarvis/telemetry/store.py::TelemetryStore` (164), `record` (260), `flush` (339), `list_recent` (369), `subscribe_to_bus` (387), `close` (407) | SQLite persistence; WAL journal mode (208), `busy_timeout=5000` (210), flush thread, bounded list recent. Not runtime status. |
| Operation receipts | `src/openjarvis/core/history.py::HistoryStore` (104) and `operation_receipts` table (48) | Normal execution history with query/prune/integrity helpers; NOT recovery attempts and not a Recovery Engine. |
| Confirmation/approval systems | `src/openjarvis/security/confirmation.py::ConfirmationBroker` (234), `current_broker` (468); `security/audit.py::AuditLogger` (34); `security/capabilities.py::CapabilityPolicy` (65) | Existing security policy/confirmation/audit machinery; runtime status transport must not alter or bypass these. |
| Model health registry | `src/openjarvis/intelligence/model_health.py::ModelHealth` (46), `ModelHealthRegistry` (124), `observe` (140), `snapshot` (261), `filter` (273), `observe_outcomes` (314), `get_default_registry` (363) | Process-local measured-observation registry, thread-safe, bounded to `MAX_TRACKED_MODELS = 64` (35), `DEFAULT_COOLDOWN_SECONDS = 120.0` (33), `LATENCY_EWMA_ALPHA = 0.3` (38); lazy process-wide `_DEFAULT`; no persistence/cross-process sharing. |
| Intelligence pipeline | `src/openjarvis/intelligence/pipeline.py::IntelligencePipeline` (constructor around 188–206; `self.health` default `get_default_registry()` line 205) | Per-request pipeline composition; uses injected or default process registry; prepares routing using health filter/latencies/snapshot (health snapshot fields around 365–366). |
| Model orchestration | `src/openjarvis/orchestration/coordinator.py::OrchestrationCoordinator` (model_health constructor lines 907/939) | `_model_costs` (~1080), `_route` (~1110), result model health (~2659), records outcomes via `observe_outcomes` (~2899). Routing/residency behavior must remain unchanged. |
| Jarvis agent | `src/openjarvis/agents/jarvis.py::JarvisAgent` (24), `run` | Creates `IntelligencePipeline` per request (line 152); passes `model_health=pipeline.health` to coordinator (line 212); includes model health in result (line 334). |
| Measured offload profile | `src/openjarvis/engine/offload.py` `MEASURED_OFFLOAD` (lines 51–57), `resolve_num_gpu` (101) | Read-only measured profile: `qwen3.5:2b: 25`, `qwen3.5:4b: 0`, `qwen3.5:9b: 20`; comments/table lines 16–18; no mutation API. |
| Tiered routing policy | `src/openjarvis/learning/routing/tiered_policy.py` | Documents 4B as resident default (10), 2B fast lane (13), 9B explicit escalation only (16); fast-lane eligibility (240–250); must remain unchanged. |
| Wake runtime (existing status precedent) | `src/openjarvis/speech/_wake_runtime.py` | Cross-process wake-session status/control under `<get_config_dir()>/run/`; `ALLOWED_FIELDS` privacy boundary (lines ~55–83); `STATE_FILENAME = "wake-session.json"`, `LOCK_FILENAME = "wake-session.lock"`; `_atomic_write_json` same-dir temp + `os.replace` (124–129); `DEFAULT_STALE_AFTER_SECONDS=6.0` / `HEARTBEAT_INTERVAL=1.0` (42–43); `WakeSessionRuntime` (384) lock via `O_CREAT|O_EXCL` (469–471) and dead-PID lock reclaim; heartbeat thread joined at `finish()` (555–577). Wake-specific, not global component status. |
| Wake policy supervisor | `src/openjarvis/speech/_wake_supervisor.py::RecoveryOutcome` (36), `SupervisorConfig` (46), `SupervisorStatus` (57), `as_dict` (73), `WakeSupervisor` (90), `status` (143), `run_turn` (168), `is_given_up` (286), `last_outcome` (296) | In-process wake-turn policy object; `status()` read-only (never touches audio); `SupervisorStatus` fields include `state`, `armed`, `token`, detector/microphone/TTS/error/counter fields. Token/raw errors must never be persisted by runtime status. Not a global Supervisor. |
| Observability snapshot | `src/openjarvis/observability/snapshot.py` | Status constants lines 52–57; `_normalize_status` 64; `_call_provider` 219; `_component_from_value` 233; `HealthSnapshotBuilder.__init__` 457; `_component_probe` 512 (absent provider → `UNKNOWN`, `source="unavailable"`); `_resolve_model_registry` 810; `_model_data` 819; `snapshot` around 867; overall status rules ~990–1030 (`healthy` only when supervisor+recovery operational and no unknown/unverified components); `collect_health_snapshot` 1083. |
| Observability performance | `src/openjarvis/observability/performance.py::_model_availability_status` (130), `PerformanceSummary` (251), `build_performance_summary` (293) | Reads up to 50 models, redacts model 160/engine 80, returns available/degraded/unavailable/unknown; no observations → `unknown`; `HealthSnapshotBuilder._model_data` maps available→operational, degraded→degraded, unavailable→failed, unknown→unverified. |
| Diagnostics/events/readonly/redaction | `observability/diagnostics.py` answer/format functions (39, 58, 76, 101, 147, 174, 196, 268, 362); `observability/events.py` `DiagnosticEventType`/`DiagnosticEventLog`/`EventBusDiagnosticAdapter`; `observability/readonly.py` (`READONLY_STATUS_*`, `readonly_query` with `mode=ro`); `observability/redaction.py` (`redact_text`, `redact_value`, `json_safe`, `_is_sensitive_key`) | Existing read-only/redacted diagnostics already exist; no runtime-status file reader exists. |
| CLI observability commands | `src/openjarvis/cli/observability_cmd.py` (`_USE_SNAPSHOT_API`; `health_status` 186; `diagnostics_status` 236; reliability snapshot-shape not_present around 288/431; `register_observability_cli` tail) | Registers `health`, `diagnostics`, `reliability-status`, `reliability-history`; `health`/`diagnostics` call `collect_health_snapshot(history_db=..., telemetry_db=...)` with NO supervisor/recovery/components/unknown-outcomes providers. Reliability returns `not_present`, `attempt_count: None`, no receipts-as-recovery classification. |
| CLI update-check plumbing | `src/openjarvis/cli/__init__.py::_should_skip_update_check` (30), update-thread lines 73–88; `src/openjarvis/cli/_version_check.py` | Skip set only `--research` and `scan --data-boundaries`; daemon thread check spawned for non-quiet subcommands; `_CHECK_COMMANDS` excludes health/diagnostics/reliability names, so no PyPI poll/cache for them today. |
| Config/memory TTL | `src/openjarvis/core/config.py` (`StorageConfig` around 954; `ttl_days = 0.0` lines 990, 2544; `document_ttl_days = 0.0` lines 975, 2533) | Memory fact TTL defaults to 0.0 = never expire; Mission 16 preserves this and no automatic deletion/expiry. |

### 1.2 VERIFIED PARTIALLY IMPLEMENTED

| Area | Verified pieces | Verified missing |
| --- | --- | --- |
| Supervision | `WakeSupervisor` wake-turn bounded policy; wake runtime cross-process state/lock/heartbeat; coordinator bounded retry/recovery helpers; `daemon/gateway.py` start/stop; server shutdown hooks | No global Task/Process Supervisor, no component registry lifecycle plane, no heartbeat/dependency/retry plane across components, no durable status publisher. |
| Recovery | `DiagnosticEventType.RECOVERY_ATTEMPT` event vocabulary; coordinator local retry/abandoned-tool helpers; reliability CLI truthful `not_present` responses; doc designs | No durable Recovery Engine/store, no `recovery_attempts`, no `read_recovery_history`, no recovery status provider/publisher. |
| Observability | Snapshot/performance/diagnostics/readonly/redaction/events/CLI exist; tests exist | No persistent runtime-status JSON schema/validator/publisher/observer; CLI supplies no supervisor/recovery provider and no cross-process model registry. |
| Update-check exemption | `--research` and `scan --data-boundaries` skip | Observability commands are not in skip set (though their names are absent from `_CHECK_COMMANDS`). |

### 1.3 DOCUMENTED BUT NOT IMPLEMENTED

- `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md` line 3: "**DESIGN ONLY.
  Status: DESIGN COMPLETE - IMPLEMENTATION NOT STARTED.**" Describes a future
  Task Supervisor, component registry, health monitoring, lifecycle,
  recovery plane. It explicitly notes `WakeSupervisor` is wake-turn policy, not
  the global supervisor (lines 152–154). Existing reliability primitives table
  lists coordinator recovery, wake-turn policy, wake session lock/state, model
  health/residency, audio backend (lines 31–39) but "No failure recovery
  policy" for models and no cross-component supervisor.
- `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md` F1 line 131:
  "**PROPOSED FINAL - PENDING OWNER SIGN-OFF**" for Task Supervisor component
  registry/lifecycle; D6 lines 111/205 record USER_APPROVED `ttl_days=0` /
  no automatic expiry.
- `docs/architecture/IMPLEMENTATION_DECISION_REGISTER.md` F1 line 171
  "TECHNICALLY RESOLVABLE - PENDING OWNER SIGN-OFF"; D6 line 131 user approval
  required for retention defaults beyond current behavior.
- `docs/architecture/MISSION_7C_OBSERVABILITY_REPORT.md` lines 25, 333, 341:
  strict exclusions for Supervisor Core / Recovery Engine / ActionRecord; "No
  live Supervisor Core or Recovery Engine integration exists in the tree."
- `docs/architecture/MISSION_7G3_AUDIT_CLOSURE_REPORT.md` lines 81, 91:
  `WakeSupervisor.status()` `SupervisorStatus`; no durable Recovery Engine /
  `recovery_attempts`.
- Mission 7H.1/7H.2 documents are architecture/specification/roadmap only;
  they explicitly state not implemented and have not been modified by 7H.3.

### 1.4 NOT PRESENT

- No global Task/Process Supervisor; no component-registry runtime.
- No durable Recovery Engine, `recovery_attempts`, `read_recovery_history`,
  `session_lifecycle`, `action_records` recovery store, or trustworthy recovery
  provider.
- No persistent runtime-status directory, JSON schema module, validator,
  serializer, atomic publisher, read-only file observer, heartbeat for
  component status, or runtime-status integration in CLI/server.
- No cross-process `ModelHealthRegistry` export/persistence; no runtime status
  publisher inside `jarvis serve` or agent pipeline.
- No new daemon or service for runtime status.

### 1.5 REQUIRES RUNTIME VERIFICATION

- Actual Windows 11 64-bit behavior of `os.replace` under sharing handles,
  antivirus/indexer interference, reparse-point checks, long/Unicode paths,
  and ACL inheritance/verification.
- Actual cross-process `time.monotonic()`/boot-anchor consistency and
  suspend/resume/clock-change behavior.
- Actual observed call traffic in a running server (whether registry has
  observations at a given time, and how often models are observed).
- Actual publication/serialization/reader overhead and resource usage on the
  reference machine (no 7H.3 benchmarks were run).
- Whether any given user has multiple `jarvis serve`/CLI processes active and
  profile ACL specifics.

---

## 2. Process architecture and ownership map

### 2.1 Process/entrypoint mapping (verified)

```text
jarvis serve (one Python process per invocation; workers != 1 ignored)
  ├─ load_config(), engine/model/tools/security setup
  ├─ SystemBuilder for channels/tools; JarvisSystem instance(s)
  ├─ create_app(...) FastAPI app with shutdown handlers
  ├─ run_server(app) -> uvicorn/DaemonServer (same process)
  └─ request handling: agent.run() -> JarvisAgent.run()
        └─ creates IntelligencePipeline per request (line 152)
              └─ pipeline.health = get_default_registry() (process-wide _DEFAULT)
                    └─ OrchestrationCoordinator(model_health=pipeline.health)
                          └─ observe_outcomes() after real model calls
        (observations survive only for this serve process lifetime)

jarvis ask (separate short-lived CLI process)
  ├─ load_config(); build agent/engine; agent.run()
  │     └─ pipeline.health = this process's get_default_registry() (starts empty)
  └─ exits; registry lost; cannot see serve's registry

jarvis health / diagnostics (separate short-lived CLI process)
  ├─ collects HealthSnapshotBuilder
  │     ├─ supervisor_status=None -> UNKNOWN
  │     ├─ recovery_status=None -> UNKNOWN
  │     └─ model_health_registry=None -> resolves THIS process's empty default
  │           -> performance unknown -> model_runtime UNVERIFIED
  └─ no registry from serve/ask; no status file read exists today

other CLI commands (scheduler/workflow/operators/compose etc.)
  └─ each invocation builds its own SystemBuilder/JarvisSystem in-process;
     separate process and separate model-health registry; short-lived or
     command-specific

jarvis wake assist (separate wake process; speech runtime)
  └─ WakeSessionRuntime publishes <home>/run/wake-session.json with lock and
     heartbeat; WakeSupervisor in-process wake policy; wake-specific only
```

### 2.2 Direct answers to U-3 investigation questions

| Question | Verified answer | Evidence |
| --- | --- | --- |
| Which process initializes the intelligence pipeline? | The process running `JarvisAgent.run()` initializes `IntelligencePipeline` per request. In `jarvis serve`, that is the server process; in `jarvis ask`, the CLI ask process. | `agents/jarvis.py:152`, `cli/serve.py` app/system wiring, `cli/ask.py` agent execution |
| Which process owns `ModelHealthRegistry`? | The process that called `get_default_registry()` first; `_DEFAULT` is a module-global lazy singleton per process (`_DEFAULT_LOCK`). Injected registries are caller-owned instances. No cross-process owner today. | `intelligence/model_health.py:363-370`, `pipeline.py:205` |
| Which process owns system lifecycle? | The process constructing `JarvisSystem`/`SystemBuilder` (serve for server; each command for its own invocation); `JarvisSystem.close()` in that process. Server shutdown handlers run in the FastAPI/uvicorn process. | `system/core.py:53,413`, `system/builder.py:153`, `server/app.py` shutdown handlers |
| Is there a genuine global Supervisor? | NO. Only in-process `WakeSupervisor` (wake-turn policy), wake runtime state/lock, local coordinator retry helpers. A global Task Supervisor is design-only. | `speech/_wake_supervisor.py`, `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md:3`, `FINAL_ARCHITECTURE_DECISION_REGISTER.md:131`, `MISSION_7C_OBSERVABILITY_REPORT.md:333` |
| Does CLI run in same process or separate? | Separate process for normal invocations (`jarvis ask`, `jarvis health`, etc.). `JarvisSystem`/registry objects created inside a CLI command are local to that process; none share memory with a running server. | CLI entrypoints; process-local `_DEFAULT`; no IPC/export found |
| Do server, daemon, and interactive CLI share runtime state? | In-memory model-health/registry state: NO. Persistent state (config dir, SQLite DBs, wake `run/` files under user root): shared on disk only if they open the same files. No runtime-status sharing exists. | `core/paths.py`, `observability/readonly.py`, `intelligence/model_health.py`, no status publisher |
| Are multiple instances possible? | YES. Concurrent CLI commands, multiple `jarvis serve` launches on different ports/instances, CLI plus server, etc., are not globally prevented. Wake runtime specifically prevents duplicate live wake sessions via `wake-session.lock`; that lock is wake-specific. | `speech/_wake_runtime.py` lock; `cli/serve.py:251-255` only enforces single worker per invocation, not one server instance system-wide |

### 2.3 Minimum architectural integration proposal (U-3 recommendation)

**Do not create a new daemon.** The minimum integration is:

1. **`model_runtime` owner = approved existing `jarvis serve` process
   (PROPOSED, requires U-3 approval).** It is the natural single-process,
   long-lived host that already owns the real process-wide
   `ModelHealthRegistry` used by request pipelines and has shutdown hooks.
   Add (future approved phase) a lifecycle-owned publisher hook in serve that:
   - owns a fresh `instance_id`/`session_nonce` per server process start;
   - builds `model_runtime` details only from a read-only snapshot copy of the
     existing default registry (or another real registry actually used by
     that process);
   - publishes on approved events/cadence off interactive/streaming and
     model-call paths via atomic publisher primitive; optional heartbeat only
     under U-2;
   - stops/joins cleanly during shutdown; failure non-fatal; no engine calls,
     no model loading/swapping, no GPU init, no routing/scheduling changes.
2. **`supervisor`: no publisher now.** Keep `UNKNOWN`. `WakeSupervisor` is not
   a global Supervisor; do not register it under `supervisor` status unless the
   user explicitly approves a future component-model decision that distinguishes
   wake-policy components from a global Supervisor. A future global Task
   Supervisor (design-only today) would become the owner when implemented and
   approved.
3. **`recovery`: no publisher (U-4).** Keep `UNKNOWN`/`NOT_PRESENT`.
4. **CLI processes (`ask`, `health`, `diagnostics`, etc.) do not publish.**
   They read status files only; their empty/transient registries remain
   `UNVERIFIED` for model runtime when no fresh file exists.
5. **Single-owner guard:** if multiple serve instances or other approved owners
   publish for the same component, U-6 makes multiple fresh records ambiguous →
   `UNKNOWN`; a lock/single-owner guard must be approved to prevent competing
   writes. Never choose a "newest" server.

**Why not other owners:** see
[`MISSION_7H3_DECISION_REGISTER.md`](MISSION_7H3_DECISION_REGISTER.md) U-3
alternatives (dedicated daemon adds lifecycle/IPC/resource/security risk;
short-lived CLI asks create immediate staleness and multiple owners; HTTP/IPC
introduces network/auth/delay; registry persistence changes protected
model-health/routing code).

---

## 3. Model Runtime deep integration review

### 3.1 Registry lifecycle trace

1. **Creation:** `IntelligencePipeline.__init__` sets
   `self.health = health if health is not None else get_default_registry()`
   (`intelligence/pipeline.py:205`). `get_default_registry()` creates
   `_DEFAULT = ModelHealthRegistry()` lazily under `_DEFAULT_LOCK` in the
   calling process (`intelligence/model_health.py:363-370`). `HealthSnapshotBuilder`
   also calls the same process-local default when no registry is injected
   (`observability/snapshot.py:808-817`). `reset_default_registry()` clears the
   default (`model_health.py:372-374`, tests/operator resets).
2. **Singleton or instance-based:** Both. `ModelHealthRegistry` is an ordinary
   class (line 124); callers may inject an instance (pipeline `health=` arg,
   tests); `_DEFAULT` is a lazily created process-wide singleton only. It is
   not global across processes and not persistent.
3. **Where observations are recorded:** Real call outcomes through
   `ModelHealthRegistry.observe(...)` (line 140), gathering `latency_ms`, `ok`,
   `error` (truncated to 300 chars in `observe`), optional engine `load_ms` and
   `decode_ms_per_token`. `observe_outcomes(...)` (line 314) maps coordinator
   outcomes to `observe`; coordinator calls it after model calls (around
   `orchestration/coordinator.py:2899`). `JarvisAgent.run()` creates the
   pipeline and passes `model_health=pipeline.health` into
   `OrchestrationCoordinator` (`agents/jarvis.py:212`). Pipeline/coordinator
   read `filter()`/`latencies()`/snapshot for routing and reporting.
4. **Cooldown behavior:** `DEFAULT_COOLDOWN_SECONDS = 120.0` (line 33);
   registry clamps `cooldown_seconds` to `max(1.0, float(...))` (lines
   127–135). `ModelHealth.availability(now, cooldown)` (line 74):
   - last success at or after last failure → `True`;
   - otherwise last failure within cooldown → `False`;
   - otherwise → `None` (no positive or negative claim).
   Important verified property: a success (`last_ok_at >= last_failure_at`)
   stays `True` indefinitely until a later failure or registry reset; failure
   expires to `None` after cooldown, not to `True`. `filter()` drops only
   positively-unavailable models and forces candidates through if all would be
   dropped (lines 273–312).
5. **Measured actual results:** YES. The registry records actual observed call
   outcomes and engine counters only; no synthetic availability. `to_dict()`
   (lines 84–108) emits fields: `model`, `engine`, `available` (tri-state),
   `samples`, `successes`, `failures`, `last_latency_ms`, `avg_latency_ms`,
   `last_load_ms`, `avg_load_ms`, `last_decode_ms_per_token`,
   `avg_decode_ms_per_token`, `last_error`. Note: it does **not** include
   `last_ok_at`/`last_failure_at`; export freshness proves publisher recency,
   not recency of the last successful model call. `snapshot()` (lines 261–272)
   returns `{"cooldown_seconds": ..., "models": [sorted to_dict entries]}`;
   sorted by model, bounded by `MAX_TRACKED_MODELS = 64`.
6. **Survive process termination?** NO. Registry is in-memory only; process
   exit loses observations; a new process starts empty. No serialization exists
   today.
7. **Can CLI access same registry?** NO. `jarvis health` runs in a separate
   process; its `HealthSnapshotBuilder` resolves its own empty default registry
   (or receives none) and `_model_availability_status` reports `unknown`; the
   snapshot maps model_runtime to `UNVERIFIED`. It cannot read the server/ask
   process's memory.
8. **Can owner-side publisher read without blocking inference?** YES, with
   strict conditions (PROPOSED, not implemented): `snapshot()` acquires the
   registry `threading.Lock`, builds `to_dict()` copies for at most 64 entries,
   releases the lock; no I/O, engine call, or inference occurs inside the lock.
   A publisher must call `snapshot()` off the interactive/request path and off
   synchronous model-call paths (e.g., owner lifecycle/timer/worker with
   bounded work, or coalesced after request completion), then serialize/write
   outside the lock. Holding the registry lock for the copy can briefly contend
   with `observe()`/`filter()`/`latencies()` on the request path; therefore
   cadence and execution context need approval and Phase 9 measurement. Do not
   call `snapshot()` on the hot inference path, do not run periodic model
   probes, and never let publication failure affect a request.

### 3.2 Minimal export contract (PROPOSED; no code implemented)

The transport should define a pure read-only export view (owner-side adapter):

| Item | Contract |
| --- | --- |
| Input | Existing real `ModelHealthRegistry` in an approved owner process only. No mock/synthetic source in production. |
| Read method | Existing registry `snapshot()` copy (bounded ≤64 entries) plus registry `cooldown_seconds`; no new registry persistence or routing methods. |
| Allowed detail fields | `cooldown_seconds`; `models[]` each limited to allowlisted fields `model` (redacted ≤160), `engine` (redacted ≤80), `available` (bool/null), `successes`, `failures`, measured latency/load/decode values, optional redacted `last_error` ≤160. Mirrors existing `to_dict()`/snapshot fields and existing redaction. |
| Disallowed | Prompts, outputs, transcripts, credentials, tokens, raw exception bodies beyond redacted bounded error; unmeasured estimates; arbitrary extra fields. |
| Model list bound | Keep existing observability parity: existing `_model_availability_status` slices `raw_models[:50]` (`performance.py`); registry tracks up to 64 (`MAX_TRACKED_MODELS`). Transport list cap proposed 50 for parity; raising to 64 requires U-5 decision. Document truncation in owner/reader diagnostics; never imply omitted models are observed. |
| Status derivation | Must remain consistent with existing mapping: evaluate observed `available` values — all true → `available`/operational; any false and not all → `degraded`; all false → `unavailable`/failed; no observations or mixed/unknown without positive evidence → `unknown`/unverified. Exact normalization delegated to existing `HealthSnapshotBuilder._model_data`; transport carries truthful model data and status, reader validation never promotes. A valid record with empty models → `unverified`. |
| Identity/time | Fresh `instance_id`, `session_nonce`, `updated_at`, `sequence`, `provenance` per schema; no synthetic availability from defaults or offload constants. |
| Side effects | Read-only copy only; no `observe`, `clear`, `filter` mutation of routing, no model load/swap, no inference, no GPU initialization, no endpoint probe, no network. |
| Failure | Export/publication failure non-fatal to requests; previous snapshot preserved and ages stale. |

**Preserved invariants for Model Runtime:** 4B default/main; 2B fast lane
gated/off by default; 9B explicit-only (no automatic escalation); measured
offload profile `2b=25`, `4b=0`, `9b=20` unchanged; CPU/GPU/RAM/VRAM-aware
scheduling/residency unchanged; no unnecessary swaps; streaming responsiveness
unchanged; no request-path blocking from publication.

---

## 4. Global Supervisor and Recovery future architecture

### 4.1 Existing natural integration points (candidates, not selected)

| Candidate surface | Verified hook | Suitability for future global Supervisor status ownership |
| --- | --- | --- |
| `JarvisSystem` (`system/core.py:53`, `close():413`) | Long-lived container created by `SystemBuilder`; explicit close; used by serve/system commands | Natural owner of a future system-level supervisor if a Supervisor is implemented as part of system lifecycle. However `JarvisSystem` is created in many processes, including short-lived CLI commands; owner selection must still be one approved long-lived process. |
| `SystemBuilder` (`system/builder.py:33,153`) | Builds system and resolves engine/tools/stores | Good place to construct/register a future supervisor component **when** implemented; not an owner by itself; no global supervisor exists now. |
| Server app lifecycle (`server/app.py:163` shutdown handlers) | App owns request runtime, executors, scheduler/session state; shutdown hooks | Natural long-lived server lifecycle to host a future supervisor publisher for served runtime, with bounded shutdown publication. Not a supervisor implementation. |
| Daemon `GatewayDaemon` (`daemon/gateway.py:6`) | Composes channels/sessions/agents/scheduler; start/stop | Candidate for channel/daemon-side supervision if a daemon runtime exists; no current supervisor; `start`/`stop` only toggle `_running`. |
| Session management (`sessions/session.py`, `daemon/session_expiry.py`) | Session store lifecycle and expiry hook | Not a Supervisor owner; session expiry/deletion must remain separate from status freshness and recovery. Risk of conflating session decay with component health. |
| Wake runtime (`speech/_wake_runtime.py`) | Existing single-owner lock/status/heartbeat for wake session | Proves multi-process wake status/control pattern; wake-specific and terminal-state/lease semantics for microphone ownership; must not be promoted to global Supervisor or component runtime status without separate approval. |
| EventBus/Telemetry (`core/events.py`, `telemetry/store.py`) | Synchronous bus; SQLite telemetry | Can carry diagnostic events in future but publication must not block synchronous subscribers/request path; telemetry DB is not runtime-status transport. |

**Safest future location for global Supervisor status ownership:** when a
global Task Supervisor is actually implemented and approved (design in
`SUPERVISOR_RELIABILITY_DESIGN.md`), its owning process should publish from the
Supervisor's own in-process component state through the same approved atomic
JSON transport, using the existing server/system lifecycle for startup/shutdown
ownership if the Supervisor lives there. Until then, `supervisor` status stays
`UNKNOWN`; `WakeSupervisor` is not a global Supervisor and must not be
misrepresented as one.

### 4.2 Recovery prerequisites and alternatives

- No trustworthy Recovery Engine identified; preserve `UNKNOWN` component and
  `NOT_PRESENT` recovery-specific history. Never use `operation_receipts`
  (`core/history.py`), workflow rows, or diagnostic RECOVERY_ATTEMPT event type
  as recovery status.
- A future Recovery subsystem requires: approved domain model/attempt semantics;
  durable integrity-checked store owned by the Recovery Engine at event time;
  real owner/process/lifecycle (likely future Task Supervisor/host runtime);
  schema/allowlist/redaction revision; read-only CLI/observer integration that
  never executes recovery/resumes unknown outcomes or changes TTL/security
  policy; and extensive fault/crash/no-auto-action tests.
- Design docs `SUPERVISOR_RELIABILITY_DESIGN.md` and related architecture
  registers are **DOCUMENTED BUT NOT IMPLEMENTED**; they do not authorize
  Recovery status publication.

---

## 5. Exact source reference index for ownership claims

- `src/openjarvis/agents/jarvis.py:152,212,334`
- `src/openjarvis/intelligence/pipeline.py:205` (constructor around 188–206)
- `src/openjarvis/intelligence/model_health.py:33,35,38,46,74,84,124,127-135,140,228,237,246,252,261,273,314,363-374`
- `src/openjarvis/orchestration/coordinator.py:907,939,1080,1110,2659,2899`
- `src/openjarvis/observability/snapshot.py:52-57,64,219,233,457,512,810,819,867,990-1030,1083`
- `src/openjarvis/observability/performance.py:130-200`
- `src/openjarvis/observability/diagnostics.py:39,58,76,101,147,174,196,268,362`
- `src/openjarvis/observability/readonly.py`, `redaction.py`, `events.py`
- `src/openjarvis/cli/observability_cmd.py` (health_status 186, diagnostics_status 236, registration tail)
- `src/openjarvis/cli/__init__.py:30,73-88`; `cli/_version_check.py`
- `src/openjarvis/cli/serve.py:251-255,542,589,735,849,899-901`
- `src/openjarvis/server/app.py:163,361,520,549,556`
- `src/openjarvis/server/daemon.py:14,32`
- `src/openjarvis/system/core.py:53,413`
- `src/openjarvis/system/builder.py:33,153,180,445,499,767`
- `src/openjarvis/core/paths.py:82`
- `src/openjarvis/core/config.py:954,975,990,2533,2544`
- `src/openjarvis/core/events.py:38,102,124,141,157,312`
- `src/openjarvis/core/history.py:48,104`
- `src/openjarvis/telemetry/store.py:164,208,210,260,339,369,387,407`
- `src/openjarvis/sessions/session.py:52,75,97,145,409,503`
- `src/openjarvis/daemon/session_expiry.py:8`; `daemon/gateway.py:6`
- `src/openjarvis/speech/_wake_supervisor.py:36,46,57,73,90,143,168,286,296`
- `src/openjarvis/speech/_wake_runtime.py` (runtime_dir 95–97; atomic write 124–129; heartbeat constants 39–43; lock 452–517; finish 555–577)
- `src/openjarvis/engine/offload.py:16-18,51-57,101`
- `src/openjarvis/learning/routing/tiered_policy.py:10-16,240-250`
- `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md:3,31-39,152-154`
- `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md:111,131,205`
- `docs/architecture/IMPLEMENTATION_DECISION_REGISTER.md:131,171`
- `docs/architecture/MISSION_7C_OBSERVABILITY_REPORT.md:25,333,341`
- `docs/architecture/MISSION_7G3_AUDIT_CLOSURE_REPORT.md:81,91`
- Existing test inventory (not run in this mission): `tests/observability/test_snapshot.py` 8, `test_diagnostics.py` 5, `test_events.py` 10, `test_performance.py` 5, `test_redaction.py` 5, `tests/cli/test_observability_cmd.py` 6, `tests/intelligence/test_model_health.py` 13, `tests/speech/test_wake_supervisor.py` 15, `tests/speech/test_wake_runtime.py` 12.

**End of runtime ownership map. Documentation only; no runtime implementation,
test, configuration, publisher, reader, schema validator, daemon, or transport
was created or modified. No user approval has been assumed.**
