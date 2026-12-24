# Mission 7H.3 — Transport Design (Owner to HealthSnapshot to CLI)

**Final document status: DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED.
NO USER APPROVAL HAS BEEN ASSUMED.**

**Package status: CONDITIONALLY READY**

**Design status: PROPOSED ONLY. NOT IMPLEMENTED.** No publisher, reader,
validator, serializer, observer, provider adapter, heartbeat, worker, daemon,
IPC, HTTP endpoint, migration, or runtime-code change was created or modified.
This document completes the transport design for Option A (per-component atomic
JSON snapshots) and ties it to the unresolved decisions U-1 through U-8 in
[`MISSION_7H3_DECISION_REGISTER.md`](MISSION_7H3_DECISION_REGISTER.md).

**Evidence labels:** **VERIFIED IMPLEMENTED** = observed in the primary
repository `C:\Users\i7\AppData\Local\OpenJarvis\src`, branch `main`, HEAD
`debe66644223943788c843e1c5341b3e421c9f10`; **PROPOSED** = design requiring
approval and not implemented; **REQUIRES RUNTIME VERIFICATION** = needs a future
authorized experiment; **NOT IMPLEMENTED** = absent.

Related unchanged prior documents:
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md),
[`MISSION_7H2_INTEGRATION_BLUEPRINT.md`](MISSION_7H2_INTEGRATION_BLUEPRINT.md),
[`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md),
[`MISSION_7H2_IMPLEMENTATION_ROADMAP.md`](MISSION_7H2_IMPLEMENTATION_ROADMAP.md).

Companion 7H.3 documents:
[`MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md`](MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md),
[`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md),
[`MISSION_7H3_SECURITY_THREAT_MODEL.md`](MISSION_7H3_SECURITY_THREAT_MODEL.md),
[`MISSION_7H3_PERFORMANCE_ENGINEERING.md`](MISSION_7H3_PERFORMANCE_ENGINEERING.md),
[`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md),
[`MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md`](MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md).

---

## 1. Verified starting point and boundaries

| Fact | Classification | Evidence |
| --- | --- | --- |
| Per-user state root is resolved by `get_config_dir()` and rejects source-tree paths | VERIFIED IMPLEMENTED | `src/openjarvis/core/paths.py:82` (`_reject_source_tree`) |
| Existing wake-session state uses JSON file, same-directory temp + `os.replace`, lock, heartbeat under `<root>/run/` | VERIFIED IMPLEMENTED (wake-specific precedent only) | `src/openjarvis/speech/_wake_runtime.py` (state/lock constants, `_atomic_write_json` 124–129, lock 452–517, finish 555–577) |
| Health snapshots are built from providers; absent supervisor/recovery providers become `UNKNOWN` with `source="unavailable"` | VERIFIED IMPLEMENTED | `src/openjarvis/observability/snapshot.py::_component_probe` (512), `HealthSnapshotBuilder` (457), `snapshot` (~867), `collect_health_snapshot` (1083) |
| `model_runtime` component derives from `ModelHealthRegistry.snapshot()` through `_model_availability_status`; no registry observations → `unknown`; mapped to `unverified` | VERIFIED IMPLEMENTED | `src/openjarvis/observability/performance.py:130`; `snapshot.py::_model_data` (819) |
| Existing health/diagnostics CLI passes history and telemetry DBs only; no supervisor/recovery/model provider | VERIFIED IMPLEMENTED | `src/openjarvis/cli/observability_cmd.py` (`health_status` 186, `diagnostics_status` 236) |
| `ModelHealthRegistry` is process-local and in-memory only; `JarvisAgent.run()` creates the pipeline per request; pipeline defaults to `get_default_registry()` | VERIFIED IMPLEMENTED | `src/openjarvis/agents/jarvis.py:152`; `intelligence/pipeline.py:205`; `intelligence/model_health.py:363-374` |
| No runtime-status schema module, validator, atomic publisher, file observer, provider adapter, or heartbeat exists | NOT IMPLEMENTED | repository search; 7H.1/7H.2 docs are design-only |
| No global Supervisor and no durable Recovery Engine exist | NOT PRESENT | `speech/_wake_supervisor.py` is wake-turn policy; `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md:3`; `MISSION_7C_OBSERVABILITY_REPORT.md:333/341` |

Option A remains strictly **observational**. A status record is evidence of what
an owner last claimed; it must never authorize execution, recovery, re-arm,
resume, task replay, memory expiry, privilege/security-policy change, model
routing change, or deletion of user data.

---

## 2. End-to-end transport overview

```text
[Owner process: approved long-lived runtime]
  real in-process source
    ├─ ModelHealthRegistry (model_runtime, U-3 candidate: jarvis serve)
    ├─ real global Supervisor status (supervisor: NOT PRESENT today)
    └─ durable Recovery Engine (recovery: NOT PRESENT today)
        │
        │  (1) read-only, allowlisted export copy (owner adapter)
        ▼
  RuntimeStatusDocument (in-memory fields per 7H.1 schema)
        │
        │  (2) strict serializer: UTF-8 JSON, finite numbers, bounded strings/lists
        ▼
  writer-side validated bytes (<= approved 64 KiB)
        │
        │  (3) same-component-directory temp file + restrictive creation
        ▼
  .tmp-<component>-<instance_id>-<pid>-<random>.json
        │
        │  (4) owner-side lock (single approved writer/instance), atomic replace
        ▼
  <get_config_dir()>/runtime_status/v1/<component>/<instance_id>.json
        │
        │  (5) one-shot, read-only observer in another process
        ▼
  bounded directory listing → candidate selection → capped byte read
        │
        │  (6) strict parse + schema/provenance/identity validation
        ▼
  validated document
        │
        │  (7) freshness evaluation (U-1; optional anchor only if approved)
        ▼
  fresh valid document OR UNKNOWN/absent/stale/invalid/ambiguous
        │
        │  (8) provider adapter returns truthful component value/status object
        ▼
  HealthSnapshotBuilder (existing) → _model_data / component normalization
        │
        │  (9) existing overall rules
        ▼
  HealthSnapshot → diagnostics / performance → jarvis health | diagnostics
```

No step uses HTTP, IPC, sockets, named pipes, a database, a daemon, model
inference, model loading/swapping, GPU initialization, endpoint probing, or
background reader polling. Steps (1)–(4) are owner-side; steps (5)–(9) are
reader-side and strictly read-only.

---

## 3. Responsibilities and boundary ownership

### 3.1 Responsibility table (PROPOSED module boundaries; no code exists)

| Layer | Responsibility | Must NOT do | Depends on approval |
| --- | --- | --- | --- |
| Owner source (`ModelHealthRegistry`, future Supervisor/Recovery state) | Own real in-process truth; expose a snapshot copy method | Persist itself; perform I/O; call inference/loading for export; mutate routing | Existing code unchanged |
| Owner export adapter (component-specific) | Map real source snapshot to schema-limited document fields (allowlist/redaction) | Invent fields, synthesize availability, include prompts/tokens/errors beyond allowlist, promote unknown to operational | U-3 owner, U-5 limits, schema v1 |
| Serializer | Encode one JSON object deterministically (UTF-8, no BOM, no NaN/Infinity, stable keys optional) | Include non-finite values, unbounded strings/lists, duplicate keys, unreviewed fields | Schema v1; limits U-5 |
| Publisher primitive | Identity/nonce generation per start, sequence, temp creation, lock/guard, atomic replace, bounded cleanup hook, non-fatal errors | Write final path directly; delete others' fresh records; block interactive requests; retry/spin; elevate/change ACLs of unrelated paths | U-2, U-3, U-5, U-6, U-7 |
| Status storage | Per-user `<get_config_dir()>/runtime_status/v1/<component>/` files | Store wake/session/memory data; use system-wide dirs; follow reparse points | U-5 |
| Observer / reader | One-shot bounded listing; read-only open of final record; ignore temp files; never modify/delete/repair/create | Poll, watch, retry loops, create missing dirs, clean files, probe PIDs, read beyond cap | U-5, U-6, U-1 |
| Validator | Strict UTF-8 JSON (duplicate keys rejected), depth/size/type/enum/allowlist/provenance/identity validation; redacted errors | Use eval/pickle/custom import; log raw malformed content; silently ignore invalid/unknown fields; default missing fields | Schema v1; limits U-5 |
| Freshness evaluator | Compute wall age; apply component threshold, skew tolerance, optional approved mono/boot anchor; stale/ambiguous → UNKNOWN | Use PID/mtime/file-existence as freshness; extend freshness via reader writes; treat stale as operational | U-1 |
| Provider adapter | Translate validated fresh record (or failure) into existing `HealthSnapshotBuilder` provider contract; isolate exceptions; preserve provenance/source info | Promote `unverified` to `operational`; hide ambiguity; call inference; mutate HealthSnapshot | Existing snapshot contract |
| CLI (`health`, `diagnostics`) | Call `collect_health_snapshot` read-only; print/redact; local-only behavior | Trigger update check/network/cache writes (see U-8); write status; execute recovery | U-8, U-3 wiring |

### 3.2 Data ownership

- Each component directory has exactly one approved owner process **at a time**
  (U-6). Owner writes only its own `instance_id` final file and its own temp
  files. No process writes another component's directory.
- The reader owns no files and performs no mutation. It may read only final
  candidate filenames whose stem is a canonical lowercase UUID; `.tmp-*` and
  non-matching entries are ignored as records (bounded listing; over limit →
  `UNKNOWN`).
- The status document is a copy, not a command or control channel. No field may
  be interpreted as a path, module to import, command to execute, PID to probe
  or kill, or action to perform.

---

## 4. Schema, identity, ordering, and versioning

### 4.1 Schema v1

The exact fields and limits are defined in
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md)
sections 1 and 5.4 and remain unchanged. Transport design relies on:

- top-level keys exactly `schema_version`, `component`, `instance_id`,
  `session_nonce`, `pid`, `status`, `updated_at`, `sequence`, `details`,
  `provenance`; no extra/missing keys;
- `schema_version == 1` exact;
- `component` in `{supervisor, recovery, model_runtime}` and equal to directory
  name;
- `status` in `{operational, degraded, failed, stopped, unknown, unverified}`;
- `provenance` exactly `{"source": <allowed identifier>, "pid": <same as top-level pid>}`;
  source values allowed in v1: `openjarvis.intelligence.model_health` for
  `model_runtime`; `openjarvis.speech.wake_supervisor` only if a Supervisor
  owner using that existing module is ever approved (no publisher authorized
  today); no source allowed for `recovery` in v1;
- component-specific `details` allowlist only; unknown keys/types/over-limit
  values invalidate the entire record.

### 4.2 Identity, nonce, and sequence

- **Fresh identity per owner process start:** random UUID `instance_id`
  (canonical lowercase 36 chars) and fresh 128-bit lowercase hex
  `session_nonce`. Never derived from PID, wall time, hostname, path, or prior
  files. No reuse across restarts.
- **Filename coupling:** final filename is `<instance_id>.json`; reader requires
  filename stem to equal document `instance_id`.
- **Sequence:** starts at `0` for each new `session_nonce`, increments by 1 per
  publication under the owner's single-writer guard. Sequence is a diagnostic
  ordering aid within one session; it never establishes freshness, liveness,
  or winner selection across instances. Duplicate/regressed sequence for the
  same identity is an integrity inconsistency → reader `UNKNOWN` (proposed).
- **PID:** informational only; must equal provenance pid; never used for
  liveness, lock ownership, or conflict resolution. PID reuse is neutralized by
  random nonce/identity and freshness/ambiguity rules.
- **Ordering:** multiple final records are never merged or ordered. Exactly one
  fresh valid final candidate (and no invalid/unreadable final candidate or
  over-limit condition) may be used; otherwise `UNKNOWN` (U-6).

### 4.3 Versioning and compatibility

- v1 is exact-match. Unknown `schema_version`, unknown keys, or new component
  names → `UNKNOWN`, not ignored or best-effort parsed.
- A future schema v2 requires an approved reader/writer change; v1 readers
  must never guess v2 semantics. No migration or dual-read/write is authorized.
- Component allowlist is closed in v1. Adding components (beyond transporter
  extensibility discussed below) requires explicit scope approval and schema
  revision.

### 4.4 Future component extensibility (without adding scope)

The fixed v1 architecture (`v1/<component>/`) is intentionally small. Future
components can use the same transport primitives only by an explicit approval
that: adds an approved component enum/directory and provenance source, defines
an allowlist/redaction schema for its details, designates one real owner/process
and lifecycle hook, defines a component-specific freshness threshold and optional
heartbeat, extends bounded limits and tests, and updates the validator. No
generic plugin imports, dynamic component discovery, or arbitrary JSON shapes
are permitted. This is a design extension point only; no new component is
authorized now.

---

## 5. Publication path and atomic replacement

### 5.1 Writer flow (PROPOSED)

1. Owner start creates identity/nonce and initializes `sequence = -1` (first
   publication becomes 0), obtains approved single-writer guard for the
   component.
2. On approved transition/event (and optional approved heartbeat), export a
   snapshot copy from the real in-process source, off interactive/streaming and
   model-call paths. Export must not trigger inference/loading/GPU init/network.
3. Map to allowlisted fields; reject export if anything cannot be represented
   truthfully (omit optional field or skip publication; never invent).
4. Capture `updated_at = time.time()` at serialization/publication time (not
   stale re-stamp of old data); increment sequence.
5. Serialize to UTF-8 JSON bytes; writer-side validation enforces schema/limits
   and finite numbers before any file write.
6. Acquire owner writer lock with approved bounded timeout (proposal 250 ms).
   Lock failure/timeout → skip this publication (no final write, no spin);
   prior final record remains and ages by freshness rules.
7. Create temp file in the same component directory with approved restrictive
   permissions, exclusive creation, temp name `.tmp-<component>-<instance_id>-
   <pid>-<random>.json`; write complete bytes; flush/close as required by
   approved durability policy; validate file bytes/size as applicable.
8. Atomically replace `<instance_id>.json` via same-volume same-directory
   replace (`os.replace` semantics as used by existing wake runtime precedent).
   Never open final path for direct write/truncate.
9. Release lock. On any temp/write/replace failure: best-effort remove own temp
   (bounded), keep previous final if present, never retry/spin, never raise into
   request path. Optional error detail is owner-side only; do not convert a
   failed publication into a synthetic operational record.
10. Shutdown: stop/join approved heartbeat/worker within grace policy; release
    guard; optional best-effort own-temp cleanup; optionally publish a truthful
    terminal status if the source supports one (must not fabricate). Do not
    delete other instances' records.

### 5.2 Crash and interruption semantics

- Write to temp is never visible as a final record; `.tmp-*` is ignored.
- Interrupted before replace: previous final remains (age grows) and temp may
  remain as orphan for owner cleanup (U-7); reader does not clean it.
- Interrupted during/after replace: filesystem replace is atomic by contract;
  result is either previous complete bytes or new complete bytes, not partial
  final content (Windows behavior requires verification; see Windows doc).
- Process crash after replace: final record remains and ages to stale →
  `UNKNOWN`. No automatic recovery/re-arm is triggered by status.
- No multi-file transaction; one snapshot is one file and one replace.

### 5.3 Shared publisher primitive and single-owner guard

- A single publisher primitive is proposed for all approved components so
  atomicity, limits, identity, errors, and cleanup are consistent; component
  adapters supply only export mapping and thresholds.
- Writer lock purpose is to serialize publication within the approved owner /
  prevent competing final writes for the same component by an unapproved second
  writer. Exact lock mechanism, acquisition semantics, stale-lock behavior on
  Windows, and whether a cross-process lock is required must be approved and
  verified; existing wake runtime's `O_CREAT|O_EXCL` + dead-PID reclaim is a
  wake-specific precedent, not automatically safe to copy for runtime status.
- Reader never takes/creates lock files. Multiple fresh valid final records from
  distinct instances are detected as ambiguity and return `UNKNOWN`, regardless
  of lock behavior.

---

## 6. Discovery and reader path

### 6.1 Discovery (PROPOSED)

1. Resolve root via existing `get_config_dir()` and component dir (no creation).
2. Verify root/status/v1/component path safety (no reparse/symlink/junction,
   containment in approved per-user root, no path escape). If root/dir missing
   → unavailable (`UNKNOWN`); do not create.
3. One bounded directory enumeration; if entries exceed approved cap (proposal
   128 including temps) or final candidates exceed cap (proposal 16) → fail
   closed `UNKNOWN` without reading unbounded entries.
4. Partition entries: `.tmp-*` ignored; canonical-UUID `.json` final candidates;
   unexpected final-looking entries? Proposed: any other non-temp `.json` in the
   component dir is not a valid candidate; to avoid ignoring tampered/rogue
   records, if its name otherwise resembles a record or directory exceeds
   expected patterns, reader may fail closed `UNKNOWN` (exact policy requires
   approval). At minimum, never parse or execute non-canonical names as records.
5. Read candidates one-shot read-only, capped at approved max bytes + 1 sentinel
   to detect oversize without unbounded read; no follow of reparse points.

### 6.2 Candidate decision table (U-6, PROPOSED)

| Observed state | Reader result |
| --- | --- |
| Root/component directory missing, unreadable, unsafe, denied | `UNKNOWN` (unavailable/failure detail) |
| Directory/candidate/temp caps exceeded | `UNKNOWN` fail closed |
| Zero final candidates | `UNKNOWN` |
| Exactly one final candidate; parse/validate/provenance/identity/freshness pass | Use document (then normalize; no status promotion) |
| Any final candidate unreadable (sharing/permission/IO), invalid JSON/size/depth/schema/allowlist, wrong component/filename/source/provenance, reparse, bad timestamp/future beyond skew, inconsistent sequence/duplicate | `UNKNOWN`; do not skip it and trust another |
| One bool two fresh valid records (or same nonce/instance inconsistency) | `UNKNOWN` ambiguous ownership; never pick newest/mtime/highest sequence |
| Only stale valid records | `UNKNOWN` stale; historical detail only, never operational |
| Valid fresh record whose status is `unknown`/`unverified`/`failed` etc. | Preserve truthful status through mapping; never upgrade |
| Valid fresh `model_runtime` record with empty models / no observations | `UNVERIFIED` (no claim), not `OPERATIONAL` |
| `.tmp-*` only / other ignored files | `UNKNOWN` (no final record) |

### 6.3 Read-only and no-polling guarantees

- One listing and one read per candidate per invocation; no retry/sleep/watch/
  polling thread in CLI/reader.
- Open read-only; no directory/file creation, temp, lock, WAL, ACL repair, or
  cleanup. Missing dirs stay missing. Failure returns immediately.
- No PID probing, process-table inspection, kill/signal, or OS mutex creation.
- No engine/registry mutation; reader never calls `get_default_registry()`
  mutations, `observe`, `filter` mutation, or model/GPU APIs. (A reader adapter
  must not accidentally treat its own empty process default registry as
  cross-process truth; existing snapshot fallback behavior remains only for
  existing non-file provider path.)
- Parse errors are redacted; raw malformed bytes/content are not logged.

---

## 7. Validation and error taxonomy

### 7.1 Validation order (PROPOSED; reject on first failure, bounded)

1. Path/safety and containment checks; reparse/symlink/junction refusal.
2. Size cap before parse; read capped bytes; strict UTF-8 without BOM.
3. JSON parse with duplicate-key rejection and depth bound; must be object.
4. Exact top-level key set/type/enums; `schema_version == 1`.
5. Identity fields: canonical UUID matches filename; nonce 32 lowercase hex;
   positive integer pid; non-negative integer sequence; finite positive
   `updated_at`.
6. Component/source match; recovery has no allowed source/no publisher in v1.
7. `details` per-component allowlist, types, lengths, list caps, finite
   non-negative metrics, redacted error length; reject unknown keys.
8. Freshness: wall age, future skew, optional monotonic/boot anchor if approved.
9. Candidate-set integrity: no invalid/unreadable final candidate; no multiple
   fresh valid records; cap checks.

### 7.2 Error mapping (PROPOSED; all fail closed to `UNKNOWN`)

| Failure | User-visible component/source result | Diagnostic detail (redacted) | Side effects |
| --- | --- | --- | --- |
| Missing/denied/unreadable/unsafe path | `UNKNOWN`, source unavailable/failure | bounded category (missing/unsafe/denied) | none |
| Oversize/depth/string/list/dir cap exceeded | `UNKNOWN` | "status record exceeds limit" category | none |
| Malformed JSON/UTF-8/duplicate/non-finite | `UNKNOWN` | parse/schema failure category | none; raw content not logged |
| Schema/version/key/type/enum mismatch | `UNKNOWN` | schema mismatch category | none |
| Provenance/component/filename mismatch | `UNKNOWN` | provenance/identity mismatch category | none |
| Stale/future beyond skew/anchor mismatch | `UNKNOWN` | stale/future/clock-mismatch; historical only for stale | none |
| Multiple fresh or invalid final candidate present | `UNKNOWN` | ambiguity/tampering-prone detail | none |
| Valid record truthfully `failed`/`degraded`/`stopped`/`unverified`/`unknown` | that status (existing mapping) | record detail | none |

Provider exceptions are isolated by the existing snapshot provider-call path
(`observability/snapshot.py::_call_provider`); they surface as `UNKNOWN`/error
source, never `OPERATIONAL`/healthy.

---

## 8. Freshness evaluation and mapping into HealthSnapshot

### 8.1 Freshness (U-1)

- Compute age once at read time: `reader_time - updated_at`.
- Future beyond approved skew from now (proposed 5 s) → invalid → `UNKNOWN`.
- Age > approved component stale threshold → stale → `UNKNOWN` with historical
  detail. Proposed: `supervisor` 90 s, `model_runtime` 120 s aligned with
  verified `DEFAULT_COOLDOWN_SECONDS = 120.0`; `recovery` N/A (no source). All
  values require approval and none are measured here.
- Optional approved monotonic/boot anchor (schema amendment) additionally
  detects clock rollback/reboot; mismatch/owner monotonic > reader monotonic →
  `UNKNOWN`. If rejected, document residual wall-clock rollback risk (fallback B).
- Freshness is export recency, not memory/session TTL, not model-call recency
  (registry snapshot has no last-ok timestamp), not recovery outcome verification.

### 8.2 Provider-to-snapshot mapping (PROPOSED; reuses existing semantics)

| Valid fresh status/document | Existing component mapping | Notes |
| --- | --- | --- |
| `model_runtime` details with observed models | Feed equivalent of registry snapshot into existing `_model_availability_status`/`_model_data` semantics: all observed available → operational; mixed → degraded; all unavailable → failed; no observations/no valid → unverified | Do not replicate/alter routing; list truncated at approved cap (proposal 50 to match existing view; registry tracks ≤64). Truncation never implies omitted models are observed. |
| `model_runtime` empty models or `status="unverified"`/`"unknown"` | unverified/unknown | Never operational |
| `model_runtime` status `degraded`/`failed`/`stopped` | preserve/mapped truthfully; no promotion | Details may be shown redacted |
| `supervisor` future record | Map truthfully to existing component status; overall rules still require supervisor + recovery operational for healthy | No publisher exists today |
| `recovery` | No valid record/source in v1 | Always provider absent → `UNKNOWN`; overall healthy unreachable through Recovery until a future approved subsystem exists |

Existing overall status rules (~`snapshot.py:990–1030`) must remain unchanged:
`healthy` requires supervisor and recovery operational and no unknown/unverified
components. Transport must not add a shortcut to `healthy`.

### 8.3 Existing `HealthSnapshotBuilder` integration proposal

A future approved provider adapter (Phase 6 in the roadmap) would be supplied
to `collect_health_snapshot` by CLI/server paths for the appropriate component;
it reads status files read-only, validates/freshens, and returns a truthful
provider value carrying source/detail. CLI `health`/`diagnostics` would pass
only approved adapters for components with real sources; absent source/provider
remains absent → current `UNKNOWN` behavior. No registry/models/GPU calls are
added. `health_status`/`diagnostics_status` call sites remain the only wiring
points; diagnostics rendering/answer semantics remain truthful about
`UNKNOWN`/`NOT_PRESENT` and never make unverified green.

---

## 9. Concurrency, races, and edge cases

| Race/condition | Handling (PROPOSED) | Guarantee |
| --- | --- | --- |
| Reader reads while writer replaces | Atomic same-directory replace means reader sees old complete file or new complete file, not partial | Reader validates whichever complete version it opened; always read-only |
| Writer crashes before replace | Temp `.tmp-*` remains, old final intact; temp ages/cleanup owner-only later | Final never partial; reader ignores temp |
| Writer crashes after replace | New complete final remains unchanged, ages stale | Eventually `UNKNOWN`; no auto-action |
| Two approved instances start concurrently | Each has own identity/filename; reader sees multiple fresh → `UNKNOWN`; lock must prevent same-path/temp clobber | Never select newest |
| Old instance stopping while new starts | Old fresh + new fresh → `UNKNOWN` until old stale/removed by owner policy; no forced deletion of fresh files | No false operational |
| Orphan temp accumulates | Ignored; bounded temp/dir caps fail closed `UNKNOWN`; approved owner cleanup only | Reader never deletes |
| Reader lists while files added/removed | One-shot listing may capture transient set; validation/ambiguity/freshness still applies; no retry loop; worst case `UNKNOWN` | Fail closed |
| Writer lock timeout/contention | Skip publication (bounded 250 ms proposal), preserve prior final, no spin | No blocking request path |
| Stale lock from crashed writer | Requires approved Windows-safe lock/reclaim semantics (not copied blindly from wake runtime); absence/failure → skip write; reader unaffected | No unsafe reclaim |
| PID reused by unrelated process | PID informational only; identity/nonce/freshness/ambiguity rules | No liveness false positive |
| Clock moved backward/forward | Future beyond skew → `UNKNOWN`; rollback can make age appear smaller under wall-only fallback; optional anchor rejects mismatch fail-closed; never rewrite/correct timestamps | Safe `UNKNOWN` preferred over false freshness |
| Malicious/invalid file added alongside valid | Any invalid/unreadable final candidate → `UNKNOWN` (don't ignore tampering) | No false operational |
| Sharing violation/AV/indexer lock on read or replace | Reader returns `UNKNOWN` immediately (no retry); writer replace fails non-fatally preserving prior final (no spin) | Bounded, no interference with inference |
| Reparse/junction inserted in path | Reject path/candidate fail closed; never follow; reader never repairs | No path escape |
| Disk full/permission denied/read-only FS | Writer skip/fail non-fatal, prior final remains; reader `UNKNOWN`; no ACL/permission repair | No elevation |
| Heartbeat source re-evaluation fails | Do not refresh stale timestamp as if healthy; omit/skip or publish truthful current unknown if allowed; never synthesize operational | No stale masking |
| Model registry empty/evicted | Export truthful empty/no-observation → `UNVERIFIED`; no synthetic models from offload constants | No fabricated availability |
| Record schema future version | v1 reader `UNKNOWN` | No speculative parsing |
| Same instance duplicate nonce/inconsistent sequence | Integrity inconsistency → `UNKNOWN` | No trust in tampered state |

No reader-side repair is allowed in any race.

---

## 10. Security boundaries and trust assumptions

- Trust boundary: same-user (and possibly administrator/SYSTEM) local processes
  can write under the user profile. This transport is **not authentication** and
  cannot stop a compromised same-user process from spoofing a valid-shaped
  file. It bounds damage: strict schema/allowlist/redaction, bounded parsing,
  read-only observer, fail-closed `UNKNOWN`, observational-only semantics, no
  execution/import/path-follow/command based on fields, no privileges/ACL repair.
- Directory/file ACLs must be restrictive/current-user; reader checks and fails
  closed; writer creates restrictive permissions without modifying unrelated
  dirs. Exact Windows ACL verification is REQUIRES RUNTIME VERIFICATION (see
  [`MISSION_7H3_SECURITY_THREAT_MODEL.md`](MISSION_7H3_SECURITY_THREAT_MODEL.md)
  and [`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md)).
- Data minimization: no prompts/outputs/transcripts/audio/credentials/tokens/
  raw exception bodies/free-form metadata; `supervisor` excludes `token`/raw
  `last_error`; `model_runtime` redacts model/engine/error bounded. Error
  logging uses existing redaction helpers.
- Recovery status is empty/absent; no operation receipts/workflow/event data
  may populate it.
- Status reads must never touch security policies, approvals/confirmations,
  capabilities/audit, credentials, memory/session stores, model routing, or
  task/run execution.

---

## 11. Decision traceability (U-1 through U-8)

| Decision | Transport realization in this design | Status |
| --- | --- | --- |
| U-1 | Section 8 wall freshness thresholds + skew + optional approved anchor; stale/future fail closed | PROPOSED; approval required; not implemented |
| U-2 | Owner-side transition publication mandatory; optional off-by-default heartbeat re-evaluating real source; reader never polls | PROPOSED; approval required; not implemented |
| U-3 | Owner = approved long-lived host with real source (`jarvis serve` candidate for `model_runtime`); no supervisor/recovery publisher; CLI reads only | PROPOSED; approval required; not implemented |
| U-4 | Empty/absent recovery source; `UNKNOWN`/`NOT_PRESENT` preserved; no receipts/workflow/events as recovery | PROPOSED; approval required; not implemented |
| U-5 | `<get_config_dir()>/runtime_status/v1/<component>/` layout and bounded limits/ACLs/locks/temp names | PROPOSED; approval required; not implemented |
| U-6 | Fresh UUID identity/nonce, sequence diagnostics only, strict single fresh valid final record rule, invalid candidate/multiple fresh → `UNKNOWN`, no mtime/PID | PROPOSED; approval required; not implemented |
| U-7 | Bounded owner-only instance-aware temp/stale-final cleanup; reader never deletes/repairs; no memory TTL link (`ttl_days=0`) | PROPOSED; approval required; not implemented |
| U-8 | CLI update-check exemption remains a separate narrow change; transport requires local-only reads regardless | PROPOSED; approval required; not implemented |

---

## 12. Preservation requirements (Mission 16 and model performance)

- No automatic re-arm; no recovery execution; no resume of unknown outcomes; no
  memory expiration changes; `ttl_days=0.0` unchanged (`core/config.py:990/2544`,
  `FINAL_ARCHITECTURE_DECISION_REGISTER.md` D6 USER_APPROVED). Status freshness
  is never memory/session TTL.
- No privilege escalation, no security-policy changes, no automatic deletion of
  user data, no ACL repair/elevation.
- Model routing/performance preserved: 4B default/main; 2B gated fast lane off
  by default; 9B explicit-only; `MEASURED_OFFLOAD` `qwen3.5:2b=25`,
  `qwen3.5:4b=0`, `qwen3.5:9b=20`; CPU/GPU/RAM/VRAM scheduling, streaming
  responsiveness, residency/swap behavior unchanged; no status path blocks
  interactive requests; no model loading/inference/GPU init/endpoint probing
  for status; no automatic escalation/swaps.

---

## 13. Completion and authorization statement

This document completes the transport design only. Existing Mission 7H.1/7H.2
documents were not modified. No runtime code, tests, configuration, publisher,
reader, validator, heartbeat worker, Supervisor, Recovery, daemon, IPC, HTTP,
or migration was implemented or changed. `jarvis-phase16` was untouched.

**DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED. NO USER
APPROVAL HAS BEEN ASSUMED.**
