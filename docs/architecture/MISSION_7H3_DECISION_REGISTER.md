# Mission 7H.3 — Architecture Decision Register (U-1 through U-8)

**Final document status: DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED.
NO USER APPROVAL HAS BEEN ASSUMED.**

**Package status: CONDITIONALLY READY**

This register resolves the eight open Mission 7H.1 decisions as
**recommendations for user approval**. It does not approve them, does not
modify existing Mission 7H.1/7H.2 documents, and does not authorize runtime
code, tests, configuration, publishers, readers, schema validators, heartbeat
workers, daemons, or transport implementation.

Companion Mission 7H.3 documents:

- [`MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md`](MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md)
- [`MISSION_7H3_TRANSPORT_DESIGN.md`](MISSION_7H3_TRANSPORT_DESIGN.md)
- [`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md)
- [`MISSION_7H3_SECURITY_THREAT_MODEL.md`](MISSION_7H3_SECURITY_THREAT_MODEL.md)
- [`MISSION_7H3_PERFORMANCE_ENGINEERING.md`](MISSION_7H3_PERFORMANCE_ENGINEERING.md)
- [`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md)
- [`MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md`](MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md)

Prior package (unchanged):

- [`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md)
- [`MISSION_7H2_INTEGRATION_BLUEPRINT.md`](MISSION_7H2_INTEGRATION_BLUEPRINT.md)
- [`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md)
- [`MISSION_7H2_IMPLEMENTATION_ROADMAP.md`](MISSION_7H2_IMPLEMENTATION_ROADMAP.md)

**Evidence labels used throughout:** **VERIFIED** = directly observed in the
primary repository `C:\Users\i7\AppData\Local\OpenJarvis\src` on branch `main`,
HEAD `debe66644223943788c843e1c5341b3e421c9f10`; **PROPOSED** = recommendation
requiring user approval and not implemented; **UNVERIFIED** = requires a future
runtime experiment; **NOT IMPLEMENTED** = absent from runtime code.

---

## 0. Decision summary matrix

| ID | Subject | Recommendation | Approval | Implementation status |
| --- | --- | --- | --- | --- |
| U-1 | Freshness and clock skew | Component-specific wall-clock thresholds with fail-closed future/stale rules; optional approved monotonic/boot anchor; proposed supervisor 90 s, model_runtime 120 s, skew 5 s | **REQUIRED** | NOT IMPLEMENTED |
| U-2 | Owner-side heartbeat | Hybrid: transition/event publication always; optional approval-gated low-frequency heartbeat off by default; reader polling forbidden | **REQUIRED** | NOT IMPLEMENTED |
| U-3 | Runtime ownership | `model_runtime` owner = approved existing long-lived `jarvis serve` process (single process); no publisher for `supervisor` until a real global Supervisor exists; no new daemon; CLI processes do not publish | **REQUIRED** | NOT IMPLEMENTED |
| U-4 | Recovery architecture | Preserve `UNKNOWN` / `NOT_PRESENT`; no publisher; durable Recovery Engine/source is a prerequisite | **REQUIRED** for any future work | NOT IMPLEMENTED |
| U-5 | Storage limits and paths | `<get_config_dir()>/runtime_status/v1/<component>/` with bounded proposed defaults and current-user ACLs; keep separate from `run/wake-session.json` | **REQUIRED** | NOT IMPLEMENTED |
| U-6 | Multiple instances | Strict single-owner; reader uses one fresh valid final record only; multiple fresh or any invalid/unreadable final candidate → `UNKNOWN`; never newest/mtime | **REQUIRED** | NOT IMPLEMENTED |
| U-7 | Retention and cleanup | Owner-side bounded, instance-aware cleanup of status/temp files only; reader never deletes/repairs; no automatic memory expiration; `ttl_days=0` unchanged | **REQUIRED** | NOT IMPLEMENTED |
| U-8 | CLI update-check | Narrow exemption in `_should_skip_update_check` for `health`, `diagnostics`, `reliability-status`, `reliability-history`; no change to other commands | **REQUIRED** | NOT IMPLEMENTED |

Additional package-wide approvals: overall Mission 7H implementation
authorization; schema amendment approval if the monotonic/boot anchor is
accepted; approval of the exact proposed file paths/owner module touchpoints.

---

## 1. U-1 — Freshness and clock skew

### 1.1 Actual technical problem

A persisted status record can outlive the state it describes. The reader runs
in a different process (typically a new CLI process) and cannot observe the
owner's liveness, thread state, or in-memory source. The only evidence is the
file content, including `updated_at` (Unix epoch seconds, proposal from
Mission 7H.1). Wall clocks can move forward or backward, can be set, and can
differ in interpretation across restart; timestamps can be delayed writes,
corrupted, missing, or far in the future. A reader must decide whether a
record is currently trustworthy without polling and without trusting file
existence or process names.

**Verified facts:**

- Existing snapshot timestamps are wall-clock `time.time()` values
  (`observability/snapshot.py::HealthSnapshotBuilder.snapshot` builds
  `timestamp = time.time()`; `snapshot.py` line 867 area).
- Existing `ModelHealthRegistry` uses an injectable `clock` defaulting to
  `time.time` (`intelligence/model_health.py::ModelHealthRegistry.__init__`
  lines 127–135) and `DEFAULT_COOLDOWN_SECONDS = 120.0` (line 33).
- Existing wake runtime uses wall-clock heartbeat:
  `DEFAULT_STALE_AFTER_SECONDS = 6.0`, `DEFAULT_HEARTBEAT_INTERVAL = 1.0`
  (`speech/_wake_runtime.py` lines 39–43) and `live_session_from_state` checks
  `updated_at <= 0.0` or age beyond stale (lines 192–215). That file is
  wake-stage state, not a component runtime-status transport.
- `observability/snapshot.py` has no runtime-status freshness logic today.
- No monotonic or boot-identity field exists in the 7H.1 draft schema.

### 1.2 Alternatives evaluated

| Alternative | Advantages | Disadvantages | Windows behavior | Crash behavior | Security | Performance | Complexity / dependencies |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A. One universal wall-clock stale threshold | Simplest; one constant; no clock-domain comparison | Wake, model, and future components change at very different cadences; one value either over-trusts stale model data or makes supervisor status stale too often; no clock-rollback defense | Same host wall clock; rollback/set-forward problems remain; list traversal and DST irrelevant for UTC epoch but clock changes still matter | A record remains trusted until the single threshold; no distinction between idle component and dead process | Timestamp manipulation by same-user actor remains possible regardless | Low evaluation cost; higher false-stale/over-trust risk due to bad threshold | Low complexity; requires approval of one magic number that fits no component well |
| B. Component-specific wall-clock thresholds only | Fits different component cadences; straightforward; matches existing schema; no schema amendment; easy to audit | Still vulnerable to clock rollback/set-back making a stale record appear fresh (if wall clock moves backward, computed age shrinks); reboot could theoretically make old file appear fresh if clock returns to similar value? Wall-clock age continues roughly across reboot, but clock rollback can break it | Works with normal Windows UTC epoch; rollback/clock set requires fail-closed detection for future stamps, negative/odd ages; Windows clock changes can create future mtimes/timestamps | Process crash yields stale record eventually; crash immediately after future-dated write would be rejected as future beyond skew | Fail-closed to `UNKNOWN` on invalid/future/stale; same-user tampering not preventable | Minimal | Medium-low; component thresholds must be approved; no new clock-domain fields |
| C. Monotonic clock only | Immune to wall-clock changes; same-host cross-process comparable on the same boot | Not persistent across reboot or comparable across boots; Python monotonic origin is boot-relative and unspecified across processes/platforms until verified; can look "fresh" after reboot if old uptime value is less than new uptime and difference is within threshold; cannot alone identify a record's wall time for human diagnostics | Windows `time.monotonic()` is boot-relative in CPython, but cross-process consistency/rounding requires experiment; suspend/resume behavior needs experiment | After crash/reboot, old monotonic value cannot establish wall age; new boot may still produce a small apparent monotonic delta | Better against wall-clock rollback; reboot ambiguity remains | Minimal | Medium; requires schema fields and tests; does not replace wall `updated_at` |
| D. Wall-clock plus optional same-boot monotonic/boot anchor (recommended) | Retains persistent wall time and human-readable age; detects clock movement and reboot mismatch fail-closed; keeps schema backward-compatible if anchor is optional in approved revision | More fields and validation; requires Windows cross-process experiment; clock change can cause `UNKNOWN` until owner republishes (safe but noisier) | Must verify `time.monotonic()` comparability across processes and `boot_anchor` formula (`now_wall - monotonic` rounded) on Windows 11; suspend/resume and clock set behavior require experiments | Same-boot monotonic delta detects stale faster and is immune to rollback; boot-anchor mismatch or owner monotonic > reader monotonic → fail closed `UNKNOWN`; delayed writes simply have larger age | Does not authenticate against same-user forgery (actor can forge fields); validator rejects non-finite/wrong types; fail-closed on mismatch | One or two extra bounded numeric checks per record; negligible relative to JSON parse | High-medium: schema amendment approval, careful rounding/tolerance, tests for same-boot/reboot/clock set; all numeric tolerances require approval |
| E. OS/process liveness probe (OpenProcess / PID / mtime) | Appears to confirm owner liveness; existing wake runtime does a PID check | Cross-process PID reuse/race; permissions/access errors; violates read-only/no-probing simplicity; not portable to future remote owner; PID liveness does not prove source freshness; encourages trusting process existence | `OpenProcess`/`time.monotonic`-based PID checks are not identity; PID reuse can falsely mark live; probing other processes can fail under ACL/security software | Crashed process's PID may be reused by unrelated process; false live | Weak identity; same-user can spoof PID; process probing expands attack surface | Extra OS calls per read | Medium-high; rejected for the transport; Mission 7H.1 already forbids PID-based liveness inference |

### 1.3 Recommendation

**Recommended: D, implemented as component-specific wall-clock freshness
(thresholds below) plus a proposed optional monotonic/boot anchor in
`provenance`.** The anchor requires an explicit amendment to the 7H.1 draft
schema and user approval; nothing here is implemented. If the user rejects the
schema amendment, fall back to **B** with explicit documented residual risk
that wall-clock rollback can make a stale record appear fresh until its
`updated_at` ages out or is replaced.

Rigorous freshness rules (all PROPOSED, requiring approval):

1. `updated_at` is required, finite, positive Unix epoch seconds UTC; never an
   ISO string. Missing, non-numeric, non-finite, boolean, or null is invalid →
   `UNKNOWN`.
2. Reader computes `age = reader_wall_time - updated_at` once, at read time.
3. If `age < 0` (record timestamp in the future) and `abs(age)` exceeds the
   approved clock-skew tolerance, reject as invalid/future → `UNKNOWN`.
   Proposed tolerance: **5 s** (same host, same OS clock; absorbs rounding and
   scheduling jitter while rejecting clock set-forward records).
4. If `age > component.stale_after_seconds`, the record is stale → `UNKNOWN`
   with a "historical only" detail; it never becomes `OPERATIONAL` or
   `healthy` regardless of its `status` field.
5. Negative age within tolerance is treated as fresh only for the freshness
   check; it does not correct or rewrite the timestamp.
6. Stale thresholds are **component-specific**, not universal:
   - `supervisor`: proposed **90 s** with optional approved **30 s** heartbeat
     (U-2); rationale: human-interaction cadence and wake supervisor state can
     idle between transitions, and 3 missed 30 s updates is a conservative
     bound. No measured value.
   - `model_runtime`: proposed **120 s**, aligned with verified
     `DEFAULT_COOLDOWN_SECONDS = 120.0`. Note: freshness here measures export
     recency only; it does not make the model registry cooldown semantics
     change. Proposed value, not approved/measured.
   - `recovery`: **not applicable yet**; no durable Recovery source exists and
     no publisher is authorized. Do not approve a threshold until U-4 exists.
7. Monotonic/boot anchor (proposal, schema amendment):
   - `provenance.boot_anchor`: coarse boot-time identity derived on the same
     host as `wall_time - monotonic_seconds` (rounded within an approved
     tolerance); `provenance.monotonic_seconds`: finite non-negative number
     captured at publication from `time.monotonic()`.
   - Reader computes its own boot anchor and current monotonic value. If the
     owner monotonic is greater than the reader monotonic (beyond a small
     tolerance), reject as `UNKNOWN` (different boot or future). If boot
     anchors differ beyond tolerance, reject as `UNKNOWN` (reboot or clock
     movement). If same boot and anchor agree within tolerance, require
     `reader_monotonic - owner_monotonic <= stale_after_seconds` in addition
     to wall freshness.
   - Because clock adjustments change the derived boot anchor, the safe
     outcome is `UNKNOWN` until the owner republishes; this is intentional
     fail-closed behavior. Exact rounding/tolerance values and Windows
     suspend/resume behavior are **REQUIRES RUNTIME VERIFICATION** and
     **USER APPROVAL**.
8. Process restart: new owner generates new `instance_id` and `session_nonce`;
   old record is never refreshed and must not be treated as current. Old
   records age to stale; reboot without valid boot-anchor match fails closed.
9. Delayed writes: a write that completes late gets a later `updated_at` when
   serialized; reader only sees committed atomic content and computes age at
   read time. A stale allowlisted payload must not be re-stamped without
   re-reading the real source.
10. Unknown timestamps or ambiguous freshness → provider unavailable/`UNKNOWN`.
    For `model_runtime`, a valid fresh record explicitly reporting no
    observations maps to `UNVERIFIED`, not `OPERATIONAL`.

**Why weaker:** A (universal threshold) is either too permissive for model
evidence or too aggressive for supervisor state and has no clock-rollback
defense. B is simplest but leaves rollback risk; it is the approved fallback
only if monotonic anchors are rejected. C alone cannot persist wall time or
identify reboot. E violates the read-only/no-PID-liveness boundary and adds
process-probing risk. D preserves human-readable wall time while closing the
clock-rollback/reboot gap fail-closed, at the cost of a schema amendment and
Windows verification.

**User approval required:** YES — stale thresholds, skew tolerance, whether
the monotonic/boot anchor is accepted, and its exact rounding/tolerance.
**Implementation complexity:** medium (validator/freshness evaluator only;
no owner actions). **Dependencies:** U-2 heartbeat cadence, U-5 schema limits,
Windows experiments in `MISSION_7H3_WINDOWS_RELIABILITY.md`, test plan section
H.

---

## 2. U-2 — Owner-side heartbeat

### 2.1 Actual technical problem

Event-driven publication means an idle but genuinely operational component's
record ages to stale and becomes `UNKNOWN` at read time. A heartbeat can keep
an idle-but-live record fresh, but adds periodic writes, CPU/disk/SSD and
antivirus/indexer activity, and risks implying liveness where the underlying
source has not changed. Reader polling is forbidden, so refresh must be
owner-side if it exists at all.

**Verified facts:**

- Existing WakeSessionRuntime uses a daemon heartbeat thread with
  `DEFAULT_HEARTBEAT_INTERVAL = 1.0` and `DEFAULT_STALE_AFTER_SECONDS = 6.0`,
  rewriting one status file and joining the thread at `finish()`
  (`speech/_wake_runtime.py` lines 39–43, 384–417, 535–613).
- Existing `WakeSupervisor` has no heartbeat and its status is computed
  in-process (`speech/_wake_supervisor.py::status` line 143).
- Existing `ModelHealthRegistry` has no background thread; observations occur
  only on real calls (`intelligence/model_health.py`).
- `HealthSnapshotBuilder` readers are on-demand; no polling exists in
  `cli/observability_cmd.py`.

### 2.2 Alternatives evaluated

| Alternative | Advantages | Disadvantages | Windows/crash | Security | Performance/disk/SSD | Complexity |
| --- | --- | --- | --- | --- | --- | --- |
| A. No heartbeat (transition-only publication) | No background thread/writes; simplest; no extra CPU/SSD/AV load; no liveness implication beyond last transition | Idle operational components become stale/`UNKNOWN` by design; diagnostics can be unhelpful between events; only transitions refresh | Crash leaves last transition to age out; Windows sharing only on transitions | Fewest persistent writes; less stale data | Minimal writes; zero periodic disk/AV churn; lower SSD wear | Low |
| A'. State-transition-only publication (same as A but explicit contract) | Truthful event semantics; no imagic liveness; owner only publishes when source changes | Same staleness trade-off as A; requires source hooks at every transition; missing a transition hook leaves wrong last status until next event | A crash during idle leaves old status to expire; recovery after restart uses new identity | Good data minimization | Very low | Low-medium; needs complete transition coverage in approved owner |
| B. Owner-side periodic heartbeat always | Keeps live idle snapshot fresh; simple stale detection; continuous proof writer is alive | Periodic file write/atomic replace forever; AV/indexers scan continuously; SSD wear; possibility of "operational forever" heartbeat masking a hung real source if not re-evaluated | Thread crashes with process; missed heartbeats→stale; Windows replace failures need non-fatal handling | More file churn; heartbeat is not authentication; still spoofable by same-user | High relative to on-demand: 1 s = 86,400 writes/day/component; 10 s = 8,640/day; 30 s = 2,880/day (arithmetic examples, not measured benchmarks) | Medium: scheduling, coalescing, shutdown join, failure handling |
| C. Hybrid: transition/event publication always + optional low-frequency heartbeat | Fresh during idle when needed, zero/low writes when disabled; configurable per component; preserves truthful source re-evaluation | More implementation surface; must prove heartbeat never triggers inference/loading and never upgrades status; needs cadence approval and shutdown join | Daemon thread must join on shutdown; failed heartbeat writes preserve prior snapshot and are non-fatal; crash leaves stale age-out | Heartbeat only refreshes timestamp/sequence for re-evaluated real source; no auth improvement; hidden thread risk | Low with 30 s cadence: 2,880 writes/day/component (computed example); negligible CPU expected but unmeasured; fewer than 1 s wake pattern | Medium-high |

### 2.3 Recommendation

**Recommended: C — hybrid publication.** Transition/event-driven publication
is mandatory. An owner-side heartbeat is **optional, off by default, and only
enabled by explicit approval** for a component with an approved owner/source.
If approved, proposed low-frequency cadences are **30 s for `supervisor` and
30–60 s for `model_runtime`** (all proposals), with stale thresholds from U-1.
For `recovery` there is no heartbeat because there is no owner/source.

Heartbeat contract (PROPOSED):

1. Runs only inside an approved owner process, as a bounded, coalesced,
   low-priority/daemonized owner task; joined/stopped on shutdown within the
   existing shutdown grace policy; never delays request handling or shutdown.
2. Re-evaluates the real in-process source before writing; it may refresh
   `updated_at`/`sequence` only for truthful current state. It must never turn
   a non-operational/empty/unknown source into `OPERATIONAL`, must never invoke
   inference, model loading/swapping, GPU initialization, endpoint probing,
   recovery execution, re-arm, or resume.
3. Serializes/writes atomically via the same publisher primitive and lock as
   event-driven publication, off interactive/streaming and model-call paths.
4. Failure to write is non-fatal; previous final record remains and ages by
   freshness rules. Heartbeat does not retry in a spin loop.
5. Reader behavior changes none: on-demand, read-only, no polling/watchers,
   no retry loops.
6. For `model_runtime`, heartbeat reuses the existing registry snapshot
   semantics; if the registry has no observations, record remains
   `UNVERIFIED`/no claim; never runs a probe call to populate status.
7. Cadence, disable-by-default, and thread ownership require approval.

**Why weaker:** A/A' minimizes cost and is acceptable but makes idle
operational state report `UNDERMINED`/`UNKNOWN` frequently and offers no way to
keep a genuinely live idle owner fresh. B gives freshness but causes needless
constant disk/AV/SSD churn (1 s wake-runtime cadence is intentionally avoided
for global component status) and risks stale-source re-stamping without
re-evaluation. C provides bounded freshness only when approved and keeps
failure costs low, with explicit no-inference/no-loading constraints.

**User approval required:** YES (whether heartbeat exists, per-component
cadence, enablement default). **Complexity:** medium for owner lifecycle and
thread coordination. **Dependencies:** U-1 thresholds, U-3 approved owner,
U-5 publication limits, U-7 cleanup, performance/phase 9 benchmarks.

---

## 3. U-3 — Runtime ownership

### 3.1 Actual technical problem

To publish a truthful status, an owner process must hold the real source
(`ModelHealthRegistry` or a real Supervisor status object) and have a lifecycle
long enough to matter. The question is which existing process qualifies without
inventing a daemon. See
[`MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md`](MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md)
for full evidence and classification.

### 3.2 Verified process findings

- **VERIFIED IMPLEMENTED:** `jarvis serve` runs as a single process;
  `cli/serve.py` ignores configured `server.workers != 1` (lines 251–255),
  constructs engine/tools/`JarvisSystem`/`create_app` in that process
  (lines 542, 589, 735, 849), and calls `run_server(app, ...)` in the same
  process (lines 899–901). `server/app.py::create_app` line 163 builds the
  FastAPI app and registers shutdown handlers (lines 361, 520, 549, 556).
- **VERIFIED IMPLEMENTED:** each `JarvisAgent.run()` constructs one
  `IntelligencePipeline` per request (`agents/jarvis.py` line 152). The
  pipeline defaults `self.health` to `get_default_registry()`
  (`intelligence/pipeline.py` line 205; registry lazy singleton at
  `intelligence/model_health.py` lines 363–370). Requests in the server process
  therefore accumulate observations in that process's registry only.
- **VERIFIED IMPLEMENTED:** CLI `jarvis ask` is a separate short-lived process;
  it loads config and instantiates the agent (`cli/ask.py` around lines
  1338, 867) and exits after the command. Its default registry is empty at
  start and disappears at exit. A CLI process cannot see the server process's
  registry.
- **VERIFIED IMPLEMENTED:** `ModelHealthRegistry` is an ordinary class with a
  process-wide lazily created `_DEFAULT` (not cross-process, not persistent);
  `snapshot.py::_resolve_model_registry` (lines 808–817) falls back to the
  calling process's default registry.
- **VERIFIED IMPLEMENTED:** `JarvisSystem` (`system/core.py` line 53) is a
  long-lived container built by `SystemBuilder` (`system/builder.py` line 33),
  used by serve/channel/scheduler/workflow/operator/compose paths; each CLI
  invocation builds its own instances. `close()` is at `system/core.py` line
  413.
- **VERIFIED IMPLEMENTED:** Wake session runtime (`speech/_wake_runtime.py`)
  already owns cross-process wake-stage status/control under
  `<get_config_dir()>/run/` with a lock and heartbeat. It is wake-specific,
  not a global Supervisor or component runtime-status transport.
- **VERIFIED IMPLEMENTED:** `WakeSupervisor` (`speech/_wake_supervisor.py`) is
  in-process wake-turn policy; no global Task/Process Supervisor exists.
- **DOCUMENTED BUT NOT IMPLEMENTED:** a global Task Supervisor and streaming
  runtime supervision plane are described in
  `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md` (line 3: "DESIGN
  COMPLETE - IMPLEMENTATION NOT STARTED") and
  `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md` F1 (line 131:
  "PROPOSED FINAL - PENDING OWNER SIGN-OFF"); Mission 7C observability report
  (lines 333/341) also states no live Supervisor Core/Recovery Engine
  integration exists.
- **NOT PRESENT:** no Recovery Engine or durable recovery store.
- **REQUIRES RUNTIME VERIFICATION:** whether any given running server has
  active model observations at a particular moment (depends on actual traffic
  and engine calls); multiple `jarvis serve` processes/ports or concurrent
  `jarvis ask` processes can coexist because nothing prevents multiple
  launches; actual ACL/OS permissions on the user profile.

### 3.3 Alternatives evaluated

| Alternative | Advantages | Disadvantages | Crash/restart | Security | Performance | Complexity |
| --- | --- | --- | --- | --- | --- | --- |
| A. Create a dedicated status daemon/service | Always-running single owner; could publish whether or not inference runs; central coordinator | Requires new lifecycle, service install, IPC/control, resource cost, and creates a second source of truth; violates "do not create a new daemon simply to make status publication easier" | Extra process can crash/hang; daemon discovery/liveness complexity; duplicate identity issues | Larger attack surface, new privileged/service boundary risk; must not read other process memory | Extra idle resource footprint; must not load models or touch GPU | High; no natural existing implementation point |
| B. Publish from the existing long-lived served host process (recommended for `model_runtime`) | Owns real process-wide registry and engine/tool lifecycle; single process enforced by serve; shutdown hooks exist; no new daemon | Only valid while `jarvis serve` is running and has observed calls; CLI-only usage sees no export (`UNVERIFIED`); requires owner hook/approval and lock | Server crash leaves last snapshot to age stale; restart new identity; no cross-process registry sharing | Reuses existing user process, no new service; still same-user file spoofable | Registry snapshot is bounded copy (≤64 tracked, existing 50-list view); publication off request path; no engine calls | Medium: hook into serve/lifecycle, publisher primitive, tests |
| C. Publish from short-lived CLI processes (e.g., each `jarvis ask`) | Every CLI invocation can export its own immediately observed outcomes | Extremely short-lived; status becomes stale immediately; multiple concurrent CLI asks create multiple fresh records → ambiguity/`UNKNOWN`; repeated start/exit identity churn and orphan cleanup | Process exits immediately after request; crash window; multiple writers likely | Multiple owners increase spoof/race surface; no single owner | Many short writes; no benefit after exit | Medium-high and low value |
| D. Cross-process query to the server (HTTP/IPC/socket) | CLI asks server directly for current registry | Requires server running, authentication, network/port/IPC, new endpoint, failure/latency modes; violates read-only local file design; not approved | Server down → no data; timeout handling; CLI delays | Expands network/local API attack surface and auth requirements | CLI network latency/blocking risk; couples diagnostics to server health | High; out of Option A direction |
| E. Add persistence inside `ModelHealthRegistry`/engines (SQLite/DB) | Direct retention of observations in every process | Changes model-health/routing code and storage schema; multiple SQLite writers; risks affecting routing performance; migrations; not approved | DB locks/corruption; cross-process contention | More persistent sensitive operational data; migration/ACL scope | Adds synchronous write cost near inference path unless carefully queued; could impact latency | High and touches protected routing/model code |

### 3.4 Recommendation

**Recommended: B for `model_runtime`; no publisher for `supervisor` today;
never A/D/E.** The minimum architectural integration is:

- **Owner candidate for `model_runtime`:** the existing single-process
  `jarvis serve` host, only after explicit U-3 approval. The server already
  owns the process-wide registry used by request pipelines; a publisher hook
  would be lifecycle-owned by serve (start/stop alongside the app), event-driven
  or optionally heartbeat-gated (U-2), and would export only
  `ModelHealthRegistry.snapshot()` copies. No new daemon, no IPC/HTTP, no
  registry persistence change, no routing change.
- **`jarvis ask` and other short-lived CLI processes:** do not publish
  component status. They are separate processes with empty/transient registries
  and no durable ownership. Their health CLI reads only.
- **`supervisor`:** no owner/publisher today. `WakeSupervisor` is wake policy,
  not a global Supervisor; publishing it under `supervisor` would misrepresent
  the component. Keep `UNKNOWN` until an approved global Task Supervisor
  exists and is implemented.
- **`recovery`:** no owner/publisher (U-4).
- **Multiple live server processes:** if more than one approved host process
  publishes for the same component, the reader reports ambiguity `UNKNOWN`
  (U-6). The single-owner lock/acknowledgement policy must be approved; a
  second process must not be assumed to be the "newest correct" one.
- Any owner hook must be off the interactive/streaming request path, must not
  add engine/model/GPU calls, must fail non-fatally, and must preserve Mission
  16 invariants.

**Why weaker:** A adds a daemon and new trust/identity/resource problems with
no existing source in that process. C creates transient multi-instance
ambiguity and writes of little lasting value. D adds network/IPC and auth
burden outside approved Option A and delays diagnostics. E mutates model-health
storage/routing semantics and could slow or corrupt the inference path.

**User approval required:** YES — explicit approval of `jarvis serve` as the
`model_runtime` owner; explicit decision that `supervisor` has no publisher
until a real global Supervisor is approved; confirmation that CLI processes do
not publish. **Complexity:** medium (owner lifecycle hook, publisher,
read-only observer). **Dependencies:** U-1, U-2, U-5, U-6, U-7, and phases in
the dependency graph.

---

## 4. U-4 — Recovery architecture

### 4.1 Actual technical problem

A Recovery status record is only trustworthy if a real durable Recovery
Engine/source records actual recovery attempts/outcomes with integrity. The
repository has none. Ordinary operation history cannot substitute: it records
normal tool/workflow execution, not recovery attempts.

**Verified facts:**

- `core/history.py::HistoryStore` / `operation_receipts` (table line 48,
  class line 104) is ordinary execution history, not a recovery store.
- `cli/observability_cmd.py` snapshot-shape reliability commands report
  `status: "not_present"`, say no recovery-specific history source exists, and
  do not classify operation receipts as recovery attempts (lines around 288 and
  431; tests in `tests/cli/test_observability_cmd.py`).
- `observability/snapshot.py::_component_probe` returns `UNKNOWN` when no
  recovery provider is supplied; `health_status`/`diagnostics_status` supply
  none.
- `observability/events.py` has `DiagnosticEventType.RECOVERY_ATTEMPT`, but
  an event type alone is not a durable Recovery Engine.
- `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md` is design-only and
  describes a future Task Supervisor/Recovery plane; `FINAL_ARCHITECTURE_DECISION_REGISTER.md`
  F1 is proposed/pending. `MISSION_7C_OBSERVABILITY_REPORT.md` states no live
  Supervisor Core or Recovery Engine integration exists (lines 333/341).
- Coordinator helpers named recovery (bounded retry/abandoned tool recovery)
  are local orchestration behavior, not a recovery attempt store/provider.

### 4.2 Alternatives evaluated

| Alternative | Advantages | Disadvantages | Decision |
| --- | --- | --- | --- |
| A. Keep `UNKNOWN` / `NOT_PRESENT`, no publisher (recommended) | Truthful; preserves Mission 16; no fabricated recovery health; existing CLI/tests already assert absence behavior | Recovery component stays unknown, so overall `healthy` is not reachable through existing rules; expected fail-closed | **Recommended** |
| B. Derive recovery status from `operation_receipts` / workflow rows | Existing data; could show failed operations | Conflates ordinary receipts with recovery attempts; explicitly forbidden; misleading history/attempt counts; could drive unsafe assumptions | Rejected |
| C. Derive recovery from diagnostic `RECOVERY_ATTEMPT` events | Existing event type; lightweight | Events are in-process/bounded log data, not durable recovery source; can be synthetic/missing; no verification/attempt integrity; would imply a Recovery Engine that does not exist | Rejected for status |
| D. Build a minimal durable Recovery store + engine solely for status | Would provide real source | Large new subsystem; needs lifecycle, integrity, ownership, schema, security, tests, user approval; outside Mission 7H.3 documentation-only scope | Future prerequisite only, not authorized |
| E. Publish a static `operational` or `stopped` recovery file | Makes health look complete | Fabrication; directly violates no invented sources/status; unsafe | Rejected |

### 4.3 Recommendation and prerequisites for a future subsystem

**Recommended: A.** Preserve `recovery` component `UNKNOWN` and
recovery-specific history `NOT_PRESENT`; no `recovery` status directory/file;
no publisher; no new recovery events on status reads. Never classify
`operation_receipts`, workflow rows, speech outcomes, or coordinator helpers as
recovery attempts.

Prerequisites before any future trustworthy Recovery status (not implemented):
1. An approved Recovery Engine/domain model defining what counts as a recovery
   attempt, outcome, verification, retry boundary, and failure classification.
2. A durable integrity-checked store (tables/records) owned by the Recovery
   Engine at the moment attempts actually occur, with defined retention that
   does not silently delete user/audit evidence or change memory TTL.
3. A real owner process/lifecycle identified (likely the future Task
   Supervisor/host runtime, design-only today) and an approved U-3-style
   ownership decision.
4. A recovery-specific schema revision/allowlist and redaction review, plus
   proof that reads never execute recovery or resume unknown outcomes.
5. Fault-injection, crash-consistency, no-auto-action, and receipt-vs-recovery
   separation tests.

**Why weaker:** B/C fabricate/relabel data and are explicitly unsafe; D is
unapproved subsystem work; E is fabrication. A is the only honest state.
**User approval required:** YES before any future Recovery work; no Recovery
publisher may be built under Mission 7H.3. **Complexity:** N/A now; future
subsystem high. **Dependencies:** future global Supervisor/Recovery design
approval and schema work.

---

## 5. U-5 — Storage limits and paths

### 5.1 Actual technical problem

Status files need a per-user location, bounded sizes/counts, atomic publication,
permission and reparse safety, and resistance to antivirus/file-sharing
interference. Unbounded files/directories or broad ACLs create DoS,
information-disclosure, and permission risks.

**Verified facts:**

- `core/paths.py::get_config_dir` line 82 resolves
  `$OPENJARVIS_HOME` > `$XDG_DATA_HOME/openjarvis` > `~/.openjarvis`, returns
  absolute path, and rejects paths inside the source tree (`_reject_source_tree`).
- Existing wake runtime stores files under `<get_config_dir()>/run/`
  (`speech/_wake_runtime.py::runtime_dir` lines 95–97: `wake-session.json`,
  `wake-control.json`, `wake-session.lock`) and uses same-directory temp +
  `os.replace` (`_atomic_write_json` lines 124–129).
- Existing observability readers open SQLite read-only (`mode=ro`) and do not
  create missing databases; tests assert read-only behavior
  (`tests/observability/test_snapshot.py::test_snapshot_is_read_only_and_does_not_create_or_modify_files`,
  `tests/cli/test_observability_cmd.py::test_missing_database_exit_codes_and_no_creation`).
- Existing observability serialization is bounded/redacted (`observability/redaction.py`,
  `test_redaction.py`).
- `ModelHealthRegistry` tracks at most `MAX_TRACKED_MODELS = 64`
  (`intelligence/model_health.py` line 35); existing
  `performance.py::_model_availability_status` reads `raw_models[:50]` and
  redacts model strings to 160, engine to 80.
- No runtime_status directory or schema validator exists.

### 5.2 Alternatives evaluated

| Alternative | Advantages | Disadvantages | Decision |
| --- | --- | --- | --- |
| A. Dedicated subtree under `get_config_dir()/runtime_status/v1/<component>/` (recommended) | Reuses per-user root and existing source-tree rejection; separates status from `run/` wake files and SQLite DBs; per-component dirs match ownership | Requires new directories/ACL checks; directory cap/cleanup policy needed | **Recommended** |
| B. Reuse `run/` alongside wake-session.json | Existing directory precedent; fewer dirs | Mixes wake control/session state with component runtime status; ownership/cleanup/lock names collide; wake files are single-owner wake-specific | Rejected |
| C. Store in SQLite database | Transactions/queries; existing readonly helper | New migration/schema, writers contend, reader might create/need WAL/SHM sidecars (violates read-only no-file-creation), changes storage model; not the approved Option A | Rejected for Option A |
| D. Store under temp/OS app data or system location | Possible OS conventions | `get_config_dir()` already centralizes per-user state; system-wide needs elevation and breaks least privilege; temp is ephemeral/untrusted | Rejected |

### 5.3 Recommendation

**Recommended: A.** Paths (PROPOSED, not implemented):

```text
<get_config_dir()>/runtime_status/v1/<component>/<instance_id>.json
<get_config_dir()>/runtime_status/v1/<component>/.tmp-<component>-<instance_id>-<pid>-<random>.json
```

`<component>` is exactly `supervisor`, `recovery`, or `model_runtime`.
`<instance_id>` is a canonical lowercase UUID. Component directories are fixed
three; no arbitrary user-supplied component names. Default Windows path is
under the user profile (`~/.openjarvis` when no env override); overrides remain
governed by existing `get_config_dir()` which rejects source-tree paths. Keep
separate from `<root>/run/wake-session*`.

Proposed bounded defaults **ALL REQUIRE U-5 APPROVAL** (not measured):

| Limit | Proposed default | Rationale |
| --- | --- | --- |
| Max file size | 65,536 bytes (64 KiB) | Normal record well under 8 KiB; bounds memory/parse; leaves room for existing 50-model view |
| Max JSON depth | 4 | Schema is shallow; deeper payloads add parser/aliasing risk |
| Max string length | 256 chars general; model 160; engine 80 | Consistent with existing redaction/model limits |
| Max collection length | 50 models (matches existing `_model_availability_status` slice; registry tracks up to 64, so transport parity is 50; raising to 64 requires U-5 decision) | Bounded parse/result; avoid uncontrolled list |
| Final record candidates per component dir | 16 | Allows a few restarts/old records before cleanup; more fresh records already ambiguity |
| Total directory entries scanned | 128 (final + temp) | Bounded one-shot listing; over-limit fails closed |
| Temp files count | 64 | Bounds orphan accumulation; over-limit fails closed |
| Writer lock acquisition timeout | 250 ms (proposal) | Bounded blocking; timeout skips publication and preserves prior snapshot |
| Directory ACL | Current user owner; inherited profile ACLs may include SYSTEM/Administrators; no Everyone/Authenticated Users write; reader never repairs/changes ACLs | Least privilege on Windows profile |

Atomic replacement: same-directory temp file, complete validated bytes,
restrictive current-user permissions, close, lock, atomic replace
(`os.replace`/equivalent same-volume semantics); never write final path
directly. Windows file sharing/AV: reader one-shot read-only open, fail closed
to `UNKNOWN` on sharing/access error, no retry/poll; writer replace failure
preserves previous final and is non-fatal, no spin retry. Orphan `.tmp-*` are
ignored as records; reader never deletes/repairs; owner cleanup only under
U-7. Reparse points/symlinks/junctions/path escapes rejected fail-closed;
canonical UUID filenames avoid reserved/long/case-collision issues; Unicode
paths remain UTF-8 under existing user root; long paths must be detected
before access.

**Why weaker:** B mixes ownership and cleanup and risks clobbering wake files;
C needs schema/migration/sidecar files and violates the read-only no-creation
philosophy; D needs privileges or loses persistence. A uses the existing
per-user root and clean ownership boundaries.

**User approval required:** YES for path confirmation and every limit.
**Complexity:** medium; limits are pure validator/list bounds plus writer
atomic primitive. **Dependencies:** U-1, U-2, U-6, U-7, Windows reliability
experiments.

---

## 6. U-6 — Multiple instances

### 6.1 Actual technical problem

Multiple processes can exist (concurrent CLI asks, multiple server launches,
old process shutting down while new starts, PID reuse, stale files). The
reader must deterministically decide which record (if any) describes the
component without being tricked by timestamps, PIDs, mtimes, or count of files.

**Verified facts:**

- `ModelHealthRegistry` default is process-local (`get_default_registry`
  lines 363–370); separate `jarvis serve` launches each have independent
  registry state. `jarvis serve` ignores `server.workers != 1` and runs one
  process per invocation (`cli/serve.py` lines 251–255, 899–901); multiple
  invocations are not prevented.
- Wake runtime prevents two live wake sessions sharing its wake files via a
  lock file with `O_CREAT|O_EXCL` and stale dead-PID reclaim
  (`speech/_wake_runtime.py` lines 452–517; tests
  `test_second_live_session_is_refused_and_cannot_clobber_owner`,
  `test_lock_left_by_dead_process_is_reclaimed`). That is a wake-specific
  single-microphone policy, not runtime-status identity proof.
- No runtime-status lock or multi-instance rule exists today.

### 6.2 Alternatives evaluated

| Alternative | Advantages | Disadvantages | Decision |
| --- | --- | --- | --- |
| A. Strict single-owner per component + reader: exactly one fresh valid final record, else `UNKNOWN`; multiple fresh or any invalid/unreadable final candidate → `UNKNOWN` (recommended) | Deterministic; fail-closed; never trusts newest/mtime/PID; tampering/malformed state never yields false health; compatible with restart by aging old record stale | Can report `UNKNOWN` while old and new processes overlap or bad file remains; requires cleanup policy for old files; health degraded rather than choosing winner (safe) | **Recommended** |
| B. Newest `updated_at`/mtime/sequence wins | Always returns some status; handles old+new files | Clock skew/rollback, filesystem mtime manipulation, spoofing, and sequence reset per session make newest untrustworthy; masks malicious/malformed file; explicitly rejected by U-6 brief | Rejected |
| C. Merge/aggregate states across instances (e.g., operational if any operational) | Never ambiguous; may show activity | Misleading: another instance's state does not prove this instance/component operational; hides conflicts; violates owner-specific truth | Rejected |
| D. Fixed singleton file overwritten by whichever owner starts | Simple path; no multiple files | Concurrent writers race/corrupt; stale process can clobber new owner; lock/PID-reuse problems; loses instance identity | Rejected |
| E. Reader probes PID/process table or uses OS mutex to choose owner | Could identify running process | Reader must never probe/kill/require privileges; PID reuse; platform-specific; violates read-only/no-side-effect contract | Rejected |

### 6.3 Recommendation

Identity and discovery rules (PROPOSED):

1. Each owner process start generates fresh random UUID `instance_id` and fresh
   128-bit `session_nonce`; sequence starts at 0 and increments per publication
   for that identity. Never reuse identity/nonce/sequence across restarts; never
   derive from PID, wall time, or persisted state.
2. `pid` is informational only for diagnostics; reader never uses it for
   liveness/ownership decisions.
3. Discovery for component directory: bounded list of final `.json` records
   matching canonical UUID filenames only; ignore `.tmp-*` prefix files.
4. Decision table:
   - zero final candidates → `UNKNOWN` (unavailable).
   - exactly one final candidate, parse/validate/identity/freshness all valid,
     and no other final candidate invalid/unreadable → use it (mapped through
     existing snapshot rules).
   - any final candidate parse/validate/identity/freshness-invalid or
     unreadable, or unsupported schema → `UNKNOWN` (fail closed; do not ignore
     tampering).
   - two or more fresh valid records (same or different instance IDs/nonces)
     → `UNKNOWN` ambiguous ownership; never pick newest/largest sequence.
   - old stale valid record(s) with no fresh valid record → `UNKNOWN` stale;
     never operational.
   - same `instance_id`/different nonce or duplicate nonce inconsistency →
     `UNKNOWN`.
   - over directory/candidate cap → `UNKNOWN`.
5. Restart while old process still terminating: new and old may both have
   fresh records → reader `UNKNOWN` until old stops and ages stale or cleans
   up within its owner policy; new process must not delete/clobber old file or
   assume it is the only active instance from timestamp ordering.
6. Concurrent publication: single approved owner per component/instance; lock
   primitive or owner-level single-instance guard (proposed; exact lock
   primitive requires approval/Windows tests). Lock failure → skip publication,
   do not write competing final path. Different instance files never clobber
   each other; ambiguity is detected by reader until resolved by staleness/
   cleanup. No reader deletion/repair.
7. PID reuse cannot make an old record fresh because identity/nonce/freshness
   and ambiguity checks govern; no process-table inspection.

**Why weaker:** B lets untrusted timestamps/mtimes choose health and can hide
malformed/tampered files; C/H/I conflate instances or allow clobbering;
E breaks the read-only contract and still fails under PID reuse. A is
deterministic and fail-closed.

**User approval required:** YES (ownership policy, invalid-candidate
fail-closed treatment, lock primitive/timeouts). **Complexity:** medium in
validation/locking; low in reader semantics. **Dependencies:** U-5 path/caps,
U-1 freshness, U-3 single-owner selection, Windows tests.

---

## 7. U-7 — Retention and cleanup

### 7.1 Actual technical problem

Restarted processes use new UUID filenames, so old final records and crashed
temp files accumulate unless cleaned. Directory caps make accumulation fail
closed (`UNKNOWN`). Cleanup must not let readers modify files, must not delete
user data/memory, must not follow reparse points, and must not remove fresh or
ambiguous files in a way that manufactures health.

**Verified facts:**

- Wake runtime uses a single fixed state filename and a lock file; `finish()`
  stops heartbeat, writes final state, releases lock; dead-process lock reclaim
  exists (`speech/_wake_runtime.py` lines 452–517, 555–577). It is wake-specific.
- Reader-side cleanup/repair is forbidden by Mission 7H.1/7H.2 and 7H.3.
- Memory TTL default is `ttl_days = 0.0` in `core/config.py` lines 990/2544;
  D6 in `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md` lines
  111/205 is USER_APPROVED to preserve `ttl_days=0` / no automatic expiry.
- `cli/memory_cmd.py` and `memory/service.py` implement explicit/memory TTL
  operations; runtime-status freshness must never call or alter them.

### 7.2 Alternatives evaluated

| Alternative | Advantages | Disadvantages | Decision |
| --- | --- | --- | --- |
| A. No cleanup | No deletion risk; simplest | Stale files/temp accumulate; directory cap eventually makes reader `UNKNOWN`; disk clutter | Not recommended alone |
| B. Owner-side bounded instance-aware cleanup (recommended) | Only status files; bounded scan; removes own temp files and very old stale final records; no reader changes; preserves fresh/ambiguous/invalid for diagnosis; low cost | Requires retention horizon/limits approval; must be careful with concurrency and reparse; new process cleanup could race old process cleanup | **Recommended, subject to approval** |
| C. Age-based cleanup by any process/CLI | Simple disk bound; predictable | Clock rollback/forward issues; could delete fresh/evidence files; allowing CLI/reader to delete violates read-only; age threshold needs approval and could resemble auto-expiry | Rejected for readers; folded into bounded owner rule with long horizon only |
| D. Instance-aware cleanup only of own `instance_id` files on shutdown | No risk to other instances; simple | Crashed processes never run shutdown, leaving orphan final/temp files; accumulation; PID/nonce unavailable to later process | Incomplete alone |
| E. Startup cleanup of everything in component directory | Cleans prior crashes quickly; single owner simple | Would delete a still-live other instance's fresh record/evidence; unsafe under multiple instances; could mask tampering/conflict | Rejected |
| F. Explicit maintenance command only (manual) | User-controlled; no background deletion | Disk can grow between maintenance; directory cap → health `UNKNOWN`; user burden; not automatic | Optional maintenance complement, not default |

### 7.3 Recommendation

**Recommended: B + optional explicit maintenance complement.** Rules (all
PROPOSED, requiring approval):

- Readers never create, delete, rename, repair, chmod/ACL-change, or clean
  anything. CLI health/diagnostics is reader-only.
- Only an approved owner process may clean within its own component directory.
- Startup: remove only its own `.tmp-<component>-<instance_id>-...` prefix
  files (and bounded stale temp files matching the component's own temp naming
  policy? Recommend only its own prefix unless user approves broader stale-temp
  policy), within a bounded per-run count/time, never following reparse
  points, never outside approved component directory.
- Post-replace: remove its own just-succeeded temp path if any remains.
- Shutdown: best-effort remove its own leftover temp prefix; never required
  for correctness, never delays shutdown.
- Final records: recommended retention horizon for other stale final records
  in the same component directory, **proposed 24 hours** after `updated_at`
  (approval required), only when the record is validly parsed as stale beyond
  the horizon and clearly not fresh; never delete fresh, ambiguous-fresh,
  malformed, unreadable, unsupported-version, or symlink/reparse candidates
  (leave for diagnosis/manual maintenance). New process does not delete an old
  process's fresh record even if older than its own `updated_at`.
- Cap cleanup work (e.g., maximum entries inspected/deleted per run, proposal
  64); failures ignored/non-fatal; never elevate; never change ACLs.
- Optional explicit maintenance command (future, separate approval) may clean
  stale status files only in the fixed component dirs; never user memory or
  sessions.
- **Never** tie cleanup to memory TTL/expiry; `ttl_days=0` remains unchanged;
  no automatic deletion of user data/sessions/memories.

**Why weaker:** A leaves accumulation; C gives readers write side effects and
clock hazards; D misses crash orphans; E can destroy a live competitor's
evidence/status; F alone permits unbounded growth. B is bounded, owner-scoped,
and preserves reader read-only guarantees.

**User approval required:** YES (horizon, temp cleanup scope, per-run caps,
lock coordination). **Complexity:** medium (bounded, careful filesystem walk).
**Dependencies:** U-5 caps/path, U-6 identity/ambiguity, Windows reparse/lock
tests, owner lifecycle (U-3).

---

## 8. U-8 — CLI update-check behavior

### 8.1 Actual technical problem and verified flow

Health/diagnostics commands should remain local, read-only, and fast. The CLI
top-level group may perform an update check on invoked subcommands; the question
is whether health commands trigger network/cache activity or delay.

**Verified facts:**

- `cli/__init__.py::_should_skip_update_check` (line 30) returns True only for
  `--research` in argv or `invoked_subcommand == "scan"` with
  `--data-boundaries`. Otherwise, when not `--quiet` and a subcommand is
  invoked and not skipped, it imports `_version_check` and starts a daemon
  thread running `check_for_updates(ctx.invoked_subcommand)`
  (`cli/__init__.py` lines 73–88). The comment verifies the PyPI poll is
  moved off hot path because on cache miss it can do a blocking `urlopen` up to
  3 s (notably for `serve` startup, issue #263).
- `cli/_version_check.py::_CHECK_COMMANDS` is a fixed set: `ask`, `chat`,
  `serve`, `doctor`, `init`, `quickstart`, `model`, `agents`, `skill`,
  `memory`, `bench`, `telemetry`, `config`, `eval`, `optimize`. Observability
  commands registered by `register_observability_cli` (`cli/observability_cmd.py`
  tail lines) are named `health`, `diagnostics`, `reliability-status`, and
  `reliability-history`. They are **not** in `_CHECK_COMMANDS`.
- `check_for_updates(command_name)` returns immediately if name not in
  `_CHECK_COMMANDS` or `_check_disabled()`; therefore `health`, `diagnostics`,
  `reliability-status`, `reliability-history` do **not** perform the PyPI poll
  and do **not** read/write `version-check.json` through this path.
- `_version_check` module import computes `_CACHE_PATH = get_config_dir() /
  "version-check.json"` (paths only; no file creation at import). Cache TTL is
  86,400 s; PyPI URL uses `urllib.request.urlopen(..., timeout=3)`; cache
  directory creation/write happens only if a fetch returns a latest version.
  Opt-outs: `OPENJARVIS_NO_UPDATE_CHECK` truthy, `CI` truthy, or config
  `[updates] auto_update = false` (malformed config conservatively disables).
- Top-level CLI still spawns a daemon thread and imports `_version_check` for
  health commands unless `--quiet`, because only `--research` and
  `scan --data-boundaries` are skipped. The thread quickly returns for
  observability names. There is no cache read, no network, and no blocking of
  the command by this thread; the impact is a tiny unnecessary thread/import
  and `get_config_dir()` resolution on import.
- Existing tests `tests/cli/test_observability_cmd.py` check registration,
  read-only/no-secret behavior, reliability not classifying operation receipts,
  missing DBs not created, unknown never healthy.

### 8.2 Alternatives evaluated

| Alternative | Advantages | Disadvantages | Decision |
| --- | --- | --- | --- |
| A. Leave unchanged | Zero code change; verified no network/cache/long delay for health names because not in `_CHECK_COMMANDS`; `--quiet`/env opt-outs exist | Still spawns an unnecessary daemon thread/import for non-quiet health commands; future addition of a name to `_CHECK_COMMANDS` could silently introduce network/cache touches into diagnostics; not guaranteed local-only by construction | Acceptable fallback |
| B. Narrow exemption in `_should_skip_update_check` for exact observability command names (recommended) | Minimal, explicit, local-only guarantee; avoids thread/import for health/diagnostics/reliability; does not alter other commands, update checking, network, cache behavior for `ask`/`serve`/etc.; easy test | One small runtime change to `cli/__init__.py`; requires U-8 approval and test updates; must ensure `ctx.invoked_subcommand` exact names and `--research` behavior unchanged | **Recommended** |
| C. Remove/disable update checks globally or add health to `_CHECK_COMMANDS` | Global simpler/no checks | Global change alters all CLI behavior and removes user update nudge; adding health would cause actual PyPI network/cache activity for diagnostics (wrong direction) | Rejected |
| D. Require users to set `OPENJARVIS_NO_UPDATE_CHECK=1` | No code change | Not default; diagnostics still spawn thread; user burden; inconsistent | Rejected as default |

### 8.3 Recommendation

**Recommended: B.** Before or independently of transport implementation (but
still requiring explicit U-8 approval and normal implementation authorization),
extend `_should_skip_update_check` so that `ctx.invoked_subcommand` in the
exact set `{"health", "diagnostics", "reliability-status",
"reliability-history"}` returns True. This is a narrow exemption in
`src/openjarvis/cli/__init__.py` only; no change to `_version_check.py`, no
global disabling, no change for `ask`/`serve`/etc.

Technically appropriate because:
- Health/diagnostics are local read-only diagnostics and should not start
  update-check machinery (even if current name filtering already prevents the
  PyPI/cache work). The update check is explicitly designed as an interactive
  command nudge and already exempts local-only scan diagnostics; observability
  commands fit the same principle.
- A narrow name-based skip avoids coupling future `_CHECK_COMMANDS` edits to
  health-read side effects and prevents unnecessary thread creation/imports on
  every diagnostics call.
- The change is minimal and testable without touching transport code.
- Performance impact is tiny and only removes work; no benchmark result is
  claimed.

**Not implemented here.** No CLI change made. **User approval required:** YES
(U-8 is explicitly unresolved). **Complexity:** very low. **Dependencies:**
independent of publisher/observer phases; can be done as a separate approved
small CLI task; tests must confirm exact command names remain local-only and
other commands keep existing behavior.

---

## 9. Consolidated approval list and recommended sequencing

| Approval | Needed before | Notes |
| --- | --- | --- |
| Overall Mission 7H implementation authorization | Any code/test/config edit | Documentation completion is not approval |
| U-1 freshness/skew/anchor policy | Schema/validator implementation; freshness tests | Includes whether optional monotonic/boot anchor is approved |
| U-2 heartbeat decision | Any owner heartbeat implementation | Off by default until approved; reader polling always forbidden |
| U-3 owner selection (`jarvis serve` for `model_runtime`; no Supervisor publisher; CLI not publisher) | Publisher/lifecycle integration | No new daemon |
| U-4 Recovery source/engine (future) | Any Recovery publisher | None exists; keep `UNKNOWN`/`NOT_PRESENT` |
| U-5 storage path/limits/ACL/lock timeouts | Writer/validator/reader implementation | All numeric limits proposals |
| U-6 single-owner/ambiguity/invalid-candidate policy | Writer lock/reader discovery | Never newest/mtime/PID |
| U-7 retention/cleanup policy | Owner cleanup, temp cleanup | Reader never cleans; no memory TTL link |
| U-8 CLI update-check exemption | CLI edit | Separate narrow change |

Recommended decision order: U-3 + U-5 + U-6 first (they determine interfaces
and paths); U-1 + U-2 next (freshness/heartbeat); U-7 then U-8 independently;
U-4 deferred until a future durable Recovery subsystem is designed. Full
dependency graph is in
[`MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md`](MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md).

**End of decision register. No user approval has been assumed. No runtime code,
tests, configuration, transport, publisher, reader, or heartbeat was
implemented or modified.**
