# Mission 7H — Persistent Runtime Status Proposal

**Status: PROPOSAL ONLY — transport not selected, nothing implemented**

This document prepares Mission 7H for later approval. It does not choose a
transport, modify runtime code, add persistent status storage, or change
Supervisor, Recovery, ModelHealthRegistry, routing, scheduling, GPU offload, or
performance behavior.

Related closure:
[`MISSION_7G3_AUDIT_CLOSURE_REPORT.md`](MISSION_7G3_AUDIT_CLOSURE_REPORT.md).

## 1. Problem and boundary

Mission 7G.3 established that the observability snapshot already accepts
read-only `supervisor_status`, `recovery_status`, and `unknown_outcomes`
providers (`src/openjarvis/observability/snapshot.py::HealthSnapshotBuilder`),
and consumes the measured, process-local `ModelHealthRegistry`
(`src/openjarvis/intelligence/model_health.py`). The primary repository does
not have a global Supervisor or a durable Recovery Engine, and the current CLI
commands do not pass those providers.

A CLI process cannot truthfully read another process's in-memory wake
`SupervisorStatus` (`src/openjarvis/speech/_wake_supervisor.py::WakeSupervisor`)
or another process's `ModelHealthRegistry` observations. Mission 7H asks
whether the owning runtime processes should publish bounded, read-only status
for other processes to read, and if so under what architecture constraints.

### Fixed constraints

- Missing Supervisor source remains UNKNOWN.
- Recovery component status remains UNKNOWN when no trustworthy status
  provider exists. Missing recovery-specific durable history remains
  NOT_PRESENT. Ordinary operation receipts must never be classified as
  recovery attempts.
- Model Runtime remains UNVERIFIED when no observations exist.
- No synthetic healthy status; stale, malformed, unavailable, or unreadable
  status is never reported as healthy.
- Health-check readers perform no polling and no inference. An owner process
  may optionally publish a low-frequency heartbeat only under a separate
  design decision requiring approval; a heartbeat must not trigger model
  loading or additional inference.
- Observability remains read-only: it never writes status, creates files or
  directories, invokes recovery, or changes TTL/memory-expiration policy.
- No automatic recovery re-arm or resume. Status is data only.
- No routing, scheduling, GPU offload, or performance-architecture change.
- Cross-process persistent storage requires later architecture approval.
- No files or implementations are copied from `jarvis-phase16`.

## 2. Candidate transport designs

Each option below is a possible way for an owning runtime component to publish
status and for an on-demand health reader to inspect it. All options must
preserve the same provider contract: the reader receives a bounded snapshot
with explicit status, ownership, and freshness metadata, or reports absence as
UNKNOWN/NOT_PRESENT.

### Option A — Per-component JSON status files

Owner processes atomically replace a small versioned JSON file (for example
under the existing user config/state directory, one file per component and
instance). Health readers read the file once on demand and validate it.

- **Strengths:** No daemon or listener; simple to inspect and support;
  cross-language friendly; each component owns its own file; on-demand reader
  is a single small read; easy to simulate missing/malformed/stale files in
  tests.
- **Weaknesses:** Freshness requires an owner-maintained timestamp and
  heartbeat or event-driven rewrite; orphan files remain after crashes and
  must be treated as stale; multiple files can be mutually inconsistent;
  readers must reject oversized input, bad schema, and reparse-point tricks.
- **Windows considerations:** Atomic replacement uses same-directory temporary
  file plus replace semantics; antivirus/indexers can briefly hold handles;
  permissions come from user-profile ACL inheritance. Windows file sharing and
  delete semantics matter if a reader or scanner opens the file during replace.
- **Performance:** Tiny event-driven or low-frequency writes on the owner;
  reader cost is one small file read with no polling. Synchronous writes on
  interactive request paths must be avoided or coalesced.
- **Failure behavior:** Missing -> UNKNOWN; invalid/schema mismatch -> UNKNOWN
  with source error detail; stale -> UNKNOWN (last-known values may be shown as
  historical metadata, not as current); partial component coverage -> that
  component remains UNKNOWN.

### Option B — Dedicated SQLite status database

Owner components write records into a dedicated small SQLite database (or
existing durable store) using normal write transactions; health reads with a
read-only connection and one bounded query.

- **Strengths:** Atomic per-record updates; supports several components and
  history fields in one consistent query; existing SQLite read-only helper
  patterns and tests already exist in `observability/readonly.py`; easier to
  enforce one schema/version table.
- **Weaknesses:** Introduces a persistent database file and schema to own and
  migrate; writer/reader concurrency and WAL side files interact with
  read-only opens; health checks must not create DB/WAL/SHM files; schema
  evolution and corruption handling add operational surface; cleanup of
  stale rows still needs a freshness rule.
- **Windows considerations:** SQLite locking and sharing behave differently
  from POSIX; antivirus/backup tools may open handles; a read-only open of a
  WAL database must not create or modify sidecar files or change journal mode.
  Path length and profile ACLs must be respected.
- **Performance:** Indexed lookup by component/instance is cheap and bounded;
  writes serialize and must not block request paths. Reader must apply
  `LIMIT` and avoid scans; no polling.
- **Failure behavior:** Missing DB/table -> NOT_PRESENT/UNKNOWN; unreadable or
  corrupt DB -> source error/UNKNOWN; stale rows -> UNKNOWN; no automatic
  repair or schema creation by observability.

### Option C — Local IPC: named pipes (Windows) / Unix domain sockets

Owner exposes a local-only status endpoint through OS IPC; the health command
connects once, requests a status snapshot, and closes.

- **Strengths:** Live data from the running owner with no stale file risk;
  avoids persistent storage; can be request/response and bounded by timeout;
  no network port.
- **Weaknesses:** Health checks fail whenever the owner is not running or the
  endpoint is not reachable; requires owner-side server/listener code and
  lifecycle management; protocol versioning, timeouts, and partial responses
  must be defined; harder to inspect offline; named-pipe security descriptors
  and namespace squatting need careful handling; platform-specific behavior.
- **Portability and Windows considerations:** Windows named pipes require ACL
  design to prevent other users or processes from connecting or squatting a
  name; handle inheritance and impersonation must be disabled. Windows named
  pipes do not require a filesystem socket path. Unix domain sockets may use a
  filesystem path for the socket; they are not a uniform Windows solution and
  are available only on newer Windows versions. Do not generalize
  socket-path behavior across platforms. Timeouts must handle suspended
  processes.
- **Performance:** No periodic disk writes; connection setup and owner thread
  responsiveness matter. The health reader must use a short bounded timeout
  and must not block interactive request handling; owner serving must be
  off the hot request path.
- **Failure behavior:** Owner down/not listening/timeout/protocol mismatch ->
  UNKNOWN/source unavailable; never cached as healthy. A live connection can
  improve freshness but cannot prove overall system health without the
  existing snapshot rules.

### Option D — Loopback HTTP status endpoint

An existing local daemon/server exposes a loopback-only status route that the
health CLI queries on demand.

- **Strengths:** Reuses an existing service if one is already running; easy
  cross-process and cross-language access during development; can return a
  structured snapshot with request timeouts.
- **Weaknesses:** Couples health to server availability and auth; opens a
  network listener surface; needs authentication/authorization even on
  loopback because local processes and browsers can reach it; lifecycle and
  port selection; potential firewall prompts or proxy interception; a CLI
  status query becomes an HTTP client dependency.
- **Windows considerations:** Bind explicitly to loopback only (not all
  interfaces); Windows Firewall and IPv4/IPv6 loopback behavior; browser-based
  local attacks and DNS-rebinding concerns require token/origin policy; server
  may be stopped while other runtime components still run.
- **Performance:** Request latency and server load; must not perform model
  inference or heavy aggregation in the handler; bounded timeout and no retry
  loop from the reader. Keeping the endpoint responsive must not block request
  paths.
- **Failure behavior:** Connection refused/timeout/non-2xx/auth failure/
  malformed response -> UNKNOWN/source error; never healthy. No credentials or
  secrets in URLs or logs; redact errors.

### Option E — Shared memory / memory-mapped status

Owner maps a fixed-layout shared-memory region; reader maps it read-only and
validates a sequence counter and checksum.

- **Strengths:** Very low latency and no disk persistence; owner can update
  frequently at negligible I/O cost; naturally disappears when the owner's
  lifetime ends if scoped to a session.
- **Weaknesses:** Highest implementation and portability complexity; layout
  versioning, torn reads, security descriptors, and crash recovery are subtle;
  no useful historical inspectability; hard to test deterministically; Windows
  section-object naming and ACLs require careful design; diagnostic output is
  binary rather than human-inspectable.
- **Windows considerations:** Named shared-memory objects require ACL and
  instance-scoping rules; stale objects can persist if handles leak; reader
  must not map writable; architecture/endianness layout must be fixed.
- **Performance:** Minimal data-copy cost, but any writer synchronization on
  the request path must be non-blocking; reader maps once per health command.
- **Failure behavior:** Missing mapping, validation failure, sequence mismatch,
  or unsupported layout -> UNKNOWN; do not infer live status from a stale
  mapping.

### Option F — Extend existing telemetry/event stores as the carrier

Reuse existing telemetry or diagnostic event storage instead of adding a new
transport, reading recent rows to derive status.

- **Strengths:** Reuses existing storage patterns and read-only query helpers;
  no new file format or listener; naturally bounded by the existing schema.
- **Weaknesses:** Telemetry/events describe past observations, not current
  ownership or intent; deriving current component state risks inventing
  semantics not recorded in the schema; distinguishing stale current state
  from historical evidence is difficult; would couple unrelated schemas and
  migrations; may not represent "never observed" versus "observed long ago"
  without new fields.
- **Windows considerations:** Same SQLite file-locking and read-only sidecar
  concerns as Option B; no extra network or IPC surface.
- **Performance:** Existing bounded queries are cheap, but adding status rows
  to hot telemetry could affect write volume; health checks must not add
  polling or aggregation. Only suitable if the owner already writes explicit
  status events with freshness metadata.
- **Failure behavior:** Missing/stale/ambiguous rows -> UNKNOWN; must not
  classify ordinary telemetry or operation receipts as Supervisor/Recovery
  status.

## 3. Stale-status handling (required for every option)

Freshness must be part of the provider contract, not inferred optimistically.

1. **Recorded time and identity.** Every published status includes at least:
   component name, schema version, owner process/instance identity, session or
   boot/instance nonce, sequence/generation where supported, `observed_at`
   timestamp, status value, reason/detail, and optional last-success/
   last-failure metadata. Wall-clock time is needed across processes; an
   instance nonce protects against PID reuse and reboot/sleep confusion.
2. **Freshness threshold is explicit.** Each component type has a documented
   maximum age appropriate to its update cadence. A timestamp in the future
   beyond a small tolerance, a clock change, a nonce mismatch after restart,
   or an age above the threshold makes the record stale.
3. **Stale is not current.** A stale record must produce UNKNOWN for the
   component (with an explicit "stale" detail and last-known age/status as
   historical context only). It must never be promoted to operational or
   healthy. If a policy later wants `degraded` for stale data, that requires a
   separate approved decision; the conservative default is UNKNOWN.
4. **No heartbeat or polling from the reader.** Freshness is maintained by the
   owner through event-driven updates where possible. An owner-side
   low-frequency heartbeat is optional and is a separate design decision
   requiring approval; it must not trigger model loading or additional
   inference. The health command does no polling, no inference, no retry loop,
   and no waiting for a fresh sample.
5. **Unknown is never healthy.** Missing, malformed, stale, unreadable,
   unsupported-schema, or partially available status all remain UNKNOWN or
   NOT_PRESENT and propagate through the existing fail-closed snapshot rules.
6. **Ownership of state transitions.** A stopped/crashed owner cannot claim a
   live state indefinitely. Explicit graceful shutdown may publish a stopped
   marker; after a crash the absent heartbeat eventually makes the record
   stale and therefore UNKNOWN.

## 4. Ownership model

- **Runtime owners write; Observability reads.** Each owning runtime
  component (Supervisor, Recovery, and Model Runtime status exporter) is the
  sole writer of its own status record. The observability CLI/provider layer
  never writes, repairs, creates directories, or deletes status artifacts.
- **One writer per component/instance.** Where multiple processes of a
  component can exist, each owns a distinct record keyed by stable user/
  instance identity; readers avoid mixing them and report ambiguous ownership
  as UNKNOWN. PID alone is insufficient due to reuse.
- **No central status daemon is assumed.** A new daemon would be an
  architecture change and is outside this proposal unless separately
  approved. Where an existing runtime process already owns the component, it
  is the natural writer.
- **Location and lifecycle.** Any on-disk location must use the existing
  per-user config/state location or another explicitly approved path, never
  privileged system locations by default. Owners handle creation and cleanup;
  readers must tolerate absent files without creating them.
- **Model Runtime special rule.** A status exporter may persist only facts
  already measured by `ModelHealthRegistry` from real call outcomes. It must
  not trigger inference, model loading/swapping, GPU initialization, or
  model-routing probes to populate status.
- **Recovery special rule.** A future durable Recovery source remains the
  authority for recovery attempts and unknown outcomes. Recovery component
  status remains UNKNOWN when no trustworthy status provider exists, and
  missing recovery-specific durable history remains NOT_PRESENT. A status
  transport cannot turn ordinary operation receipts into recovery history;
  ordinary operation receipts must never be classified as recovery attempts.
  Until an approved durable source exists, no recovery status or history is
  fabricated.

## 5. Failure behavior matrix

| Condition | Required health result |
| --- | --- |
| No provider configured | Supervisor/Recovery component status UNKNOWN; missing recovery-specific durable history NOT_PRESENT |
| Provider source absent / owner not running | UNKNOWN; detail explains absent source |
| Permission denied, I/O error, timeout | UNKNOWN with redacted source error |
| Malformed payload, oversized payload, wrong schema | UNKNOWN; reject safely without crash |
| Stale timestamp, nonce mismatch, sequence gap | UNKNOWN; last-known shown only as historical |
| Partial component status | Supplied components evaluated; missing remain UNKNOWN |
| Provider raises an exception | Isolated by existing snapshot/provider boundary; UNKNOWN/error, never healthy |
| Model registry empty or observation unverified | UNVERIFIED, never healthy |
| Recovery history source exists but has no attempts | NOT_PRESENT or explicit empty state; never fabricated attempts |

The existing `HealthSnapshotBuilder` provider isolation and normalization should
remain the single decision point. A transport adapter must translate its
payload into the existing provider shape rather than inventing new overall
health semantics.

## 6. Security considerations

- **Least data.** Status records contain only allowlisted health fields
  (component, status, timestamps, counts, reason codes, short redacted
  details). No prompts, transcripts, model inputs/outputs, API keys, tokens,
  credentials, raw exception bodies, user file contents, or memory contents.
- **Redaction.** Use the existing `observability/redaction.py` helpers at the
  reader boundary and avoid secrets in logs, URLs, pipe names, or error text.
- **Input validation.** Treat cross-process status as untrusted input: cap
  size and depth, validate schema/version, reject unknown formats, never
  `eval`/deserialize executable content, never follow status fields as
  commands or file paths. Use JSON or fixed SQLite columns, not pickle.
- **Filesystem safety.** Per-user permissions/ACL inheritance, no world-
  writable directories, reject symlink/reparse-point traversal where
  applicable, write temp files in the same directory with restrictive
  permissions and atomic replace. Do not print file contents into diagnostics
  on parse failure.
- **IPC/HTTP safety.** Named pipes require explicit current-user ACLs and
  anti-squatting checks. Loopback HTTP requires authentication and origin/
  host protections, loopback-only bind, short timeouts, no CORS expansion, and
  no secrets in URLs. Shared memory requires read-only mapping and ACLs.
- **Read-only guarantee.** The reader opens with read-only semantics, creates
  no files, does not alter journal modes, does not take long blocking locks,
  and has a bounded timeout. It never calls recovery actions, arms or resumes a
  session, changes TTL/expiration policy, alters model routing/scheduling, or
  starts/stops workloads.
- **Mission 16 preservation.** Security decisions around trust boundaries,
  tool permissions, credentials, and recovery safety remain unchanged. A
  status transport is passive telemetry, never a control channel.

## 7. Windows compatibility checklist

- Use existing per-user config/state directories (`core.paths.get_config_dir`)
  rather than system-wide paths unless a service architecture is approved.
- Choose file/IPC names that avoid reserved device names, long-path issues,
  and collisions across user sessions; include an instance-unique identifier.
- For files, rely on atomic same-volume replace semantics, handle transient
  sharing violations with a bounded single attempt (not a polling loop), and
  assume antivirus/indexers may briefly open files.
- For SQLite, verify read-only opens do not create or modify WAL/SHM sidecars;
  document behavior for a writer-active WAL database and use bounded queries.
- For named pipes, define Windows security descriptors, reject remote/other-user
  access, and avoid assuming Unix sockets are uniformly available.
- For loopback HTTP, bind explicitly to loopback, account for IPv4/IPv6 and
  firewall behavior, and require per-user authentication.
- Because wall-clock changes, sleep/resume, and PID reuse are normal on
  Windows clients, freshness must combine timestamps with instance/session
  nonces and conservative age checks.

## 8. Performance implications

- **No extra inference or model work.** Status checks must never invoke an
  engine, load or swap a model, initialize GPU offload, or run a model-quality
  probe. Model Runtime status is derived only from existing measured
  `ModelHealthRegistry` observations.
- **No reader polling or inference.** `jarvis health` and `jarvis diagnostics`
  read once on demand. They must not start a background poller, retry storm, or
  watch loop, and they must not perform inference.
- **No blocking of interactive request paths.** Owner status publication must
  be event-driven or coalesced off the hot path. An owner-side low-frequency
  heartbeat is optional and requires separate approval; it must be bounded and
  must not trigger model loading or additional inference. File/database/IPC/
  HTTP work must not add latency to user requests or model calls.
- **Bounded reads.** File reads have size limits; SQLite queries use indexes
  and `LIMIT`; IPC/HTTP calls have short timeouts; no full-table scans or
  unbounded payloads.
- **No architecture changes.** Routing, CPU/GPU/RAM/VRAM-aware scheduling,
  measured GPU offload profiles, residency decisions, and model health
  observation semantics stay as they are. Persisting a status copy must not
  alter what the router sees or when it sees it.

## 9. Trade-off summary

| Option | Freshness | Operational complexity | Windows fit | Read-only reader | Storage surface |
| --- | --- | --- | --- | --- | --- |
| A. JSON status files | Depends on owner updates; stale detection required | Low | Good with care | Single read | Small files |
| B. Dedicated SQLite | Good with owner updates; stale detection required | Medium | Requires WAL/read-only care | Bounded query | Database + sidecars |
| C. Local IPC | Live when owner runs; unavailable when down | Medium-high | Named-pipe ACL/namespace work; Unix domain sockets may use a filesystem path | Connect/read/timeout | No socket-path file for Windows named pipes; Unix domain sockets may use a filesystem path |
| D. Loopback HTTP | Live when server runs; unavailable when down | Medium-high | Firewall/loopback/auth work | HTTP client/timeout | No persistent file |
| E. Shared memory | Live while owner alive | High | Section ACL/layout work | Map/validate | No persistent file |
| F. Existing telemetry/event store | Historical, not inherently current | Medium | Existing SQLite concerns | Bounded query | Extends existing DB semantics |

## 10. Recommendation for later approval (not a selection)

No transport is selected by this proposal. For a later architecture decision,
the recommended candidate for evaluation is **Option A: per-component,
versioned JSON status snapshots, atomically replaced by the owning runtime
component and read on demand by Observability**, with an explicit
instance/session nonce and freshness threshold. It best matches the fixed
constraints: no new daemon or network listener, no database schema migration,
strictly read-only on-demand readers, clear per-component ownership, easy
audit and testability, and manageable Windows behavior.

That recommendation is conditional on approval of these unresolved points:

1. Which runtime process owns each status record (Supervisor, Recovery, Model
   Runtime) when multiple instances may exist.
2. Exact location, naming, permissions, schema versioning, size cap, and
   redaction allowlist.
3. Freshness threshold and heartbeat/update cadence per component, and whether
   stale must always be UNKNOWN or may be DEGRADED (default: UNKNOWN).
4. How Model Runtime observations are summarized without changing
   `ModelHealthRegistry` semantics or adding inference/loading.
5. Recovery component status remains UNKNOWN while no trustworthy status
   provider exists; missing recovery-specific durable history remains
   NOT_PRESENT, and ordinary operation receipts are never classified as
   recovery attempts.
6. Whether observability commands should also skip the existing CLI update
   check as a separate read-path hygiene change; that is outside this
   proposal's transport decision.

If later requirements favor a single consistent multi-component query or
history, Option B would warrant comparison against Option A, but only with a
read-only sidecar-safe access design and explicit schema ownership. Options C
and D are better suited to live owner interaction than offline diagnostics;
Option E carries the highest implementation and security complexity; Option F
should be considered only if explicit, freshness-tagged status records already
exist in those stores.

## 11. Proposed approval checklist for Mission 7H

Before any implementation is authorized, approve or reject:

- transport option and read/write contracts;
- owner processes and lifecycle/cleanup behavior;
- schema/versioning and validation limits;
- freshness thresholds and stale-state classification;
- permissions/ACL and Windows locking/replace behavior;
- security redaction and untrusted-input handling;
- failure behavior mapping to UNKNOWN / NOT_PRESENT / UNVERIFIED;
- proof that no inference, polling, model loading, routing, scheduling, GPU
  offload, TTL, recovery execution, or auto-rearm behavior changes;
- tests for stale status, unavailable sources, unknown outcomes, provider
  failures, corrupt/malformed data, read-only side effects, and Windows file/
  IPC behavior as applicable.

Until that approval exists, Mission 7G.3 closure decisions remain in force:
absent Supervisor and Recovery sources stay UNKNOWN / NOT_PRESENT, Model
Runtime with no observations stays UNVERIFIED, and no synthetic healthy state
is produced.
