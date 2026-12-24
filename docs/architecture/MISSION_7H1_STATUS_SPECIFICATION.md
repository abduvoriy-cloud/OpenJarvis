# Mission 7H.1 — Persistent Runtime Status Technical Specification

**Final status: SPECIFICATION READY FOR REVIEW — NOT IMPLEMENTED**

**Architecture decision:** Option A — per-component atomic JSON status snapshots
has been approved as the architectural direction only. This approval does not
authorize implementation. No runtime code, tests, transport, publisher, or
provider is created or changed by this specification.

Related documents:

- [`MISSION_7H_PERSISTENT_RUNTIME_STATUS_PROPOSAL.md`](MISSION_7H_PERSISTENT_RUNTIME_STATUS_PROPOSAL.md)
- [`MISSION_7G3_AUDIT_CLOSURE_REPORT.md`](MISSION_7G3_AUDIT_CLOSURE_REPORT.md)

## 0. Repository facts and non-negotiable boundary

The specification is grounded in the primary repository only:

- `src/openjarvis/core/paths.py::get_config_dir()` resolves the per-user
  OpenJarvis root as `$OPENJARVIS_HOME` > `$XDG_DATA_HOME/openjarvis` >
  `~/.openjarvis`, and rejects paths inside the source tree.
- `src/openjarvis/observability/snapshot.py::HealthSnapshotBuilder` already
  accepts optional `supervisor_status` and `recovery_status` providers and
  returns `status=unknown`, `source="unavailable"` when a provider is absent.
  Its `_normalize_status()` maps boolean/status-like values into the common
  component statuses.
- `src/openjarvis/observability/performance.py::_model_availability_status`
  reads a `ModelHealthRegistry.snapshot()` and reports no observations as
  `unknown`; `HealthSnapshotBuilder._model_data` maps that to
  `unverified`.
- `src/openjarvis/intelligence/model_health.py::ModelHealthRegistry` is an
  in-process, thread-safe registry populated only by measured real call
  outcomes. `ModelHealth.to_dict()` exposes tri-state `available`
  (`True`/`False`/`None`) and measured latency/load fields.
- `src/openjarvis/speech/_wake_supervisor.py::WakeSupervisor.status()` returns
  `SupervisorStatus` for the in-process wake-word policy object. It is not a
  global Supervisor and has no durable/cross-process status surface.
- The primary repository has no durable Recovery Engine or recovery-status
  source. Ordinary operation receipts and workflow records are not recovery
  attempts.
- `src/openjarvis/engine/offload.py::MEASURED_OFFLOAD` is the read-only
  measured profile: `qwen3.5:2b` = 25 layers, `qwen3.5:4b` = 0 (CPU), and
  `qwen3.5:9b` = 20 layers. Existing routing policy is 4B default/main, 2B
  fast lane gated/off by default, 9B explicit-only, concurrency 1 by default,
  and no model-routing, scheduling, GPU-offload, or residency changes.

**Ownership absence rule:** this specification defines record formats for the
three existing observability component identifiers (`supervisor`, `recovery`,
`model_runtime`). It does not invent a global Supervisor, a Recovery Engine, a
new status daemon, or a status source. A component may publish only when an
approved owner process actually holds a trustworthy existing source.

**Presence-is-not-health rule:** the existence of a valid JSON file proves only
that the owner published a record. It never proves that the owning process is
alive, that the component is healthy, or that Jarvis overall is healthy.
Readers validate freshness, ownership identity, schema, and status before using
a record, and the existing `HealthSnapshot` rules remain the only overall-health
decision point.

---

## 1. JSON status schema

### 1.1 Proposed schema version 1

Every snapshot file is one UTF-8 JSON object. Unknown top-level keys are
rejected. `details` is the only open-shaped object and is restricted by the
per-component allowlist in Section 5.4.

```json
{
  "schema_version": 1,
  "component": "model_runtime",
  "instance_id": "3f2a7c1e-7d8a-4f7c-9d2e-1a4b6c8d0e2f",
  "session_nonce": "9f86d081884c7d659a2feaa0c55ad015",
  "pid": 48216,
  "status": "operational",
  "updated_at": 1797654321.25,
  "sequence": 42,
  "details": {
    "cooldown_seconds": 120.0,
    "models": [
      {
        "model": "qwen3.5:4b",
        "engine": "ollama",
        "available": true,
        "successes": 12,
        "failures": 0,
        "last_latency_ms": 842.1,
        "avg_latency_ms": 910.4,
        "last_load_ms": 0.0,
        "avg_load_ms": 0.0,
        "last_decode_ms_per_token": 93.5,
        "avg_decode_ms_per_token": 91.2
      }
    ]
  },
  "provenance": {
    "source": "openjarvis.intelligence.model_health",
    "pid": 48216
  }
}
```

### 1.2 Required and optional fields

| Field | Required | Type | Validation |
| --- | --- | --- | --- |
| `schema_version` | Yes | integer | Exactly `1`. Any other value is unsupported and yields `UNKNOWN` until an approved reader version exists. |
| `component` | Yes | string enum | One of `supervisor`, `recovery`, `model_runtime`. Must match the directory name and owning publisher. No other component is accepted. |
| `instance_id` | Yes | string UUID | Canonical lowercase UUID string (36 characters). New random UUID per owner process start; used in filename and restart/identity detection. |
| `session_nonce` | Yes | string | 32 lowercase hexadecimal characters (128 random bits), generated fresh per owner process start; never derived from PID, wall clock, or persisted state. |
| `pid` | Yes | integer | Positive integer reported by the owner process. Never used alone to prove liveness or ownership because PID reuse is possible. |
| `status` | Yes | string enum | `operational`, `degraded`, `failed`, `stopped`, `unknown`, or `unverified` (the existing `snapshot.py` component constants). |
| `updated_at` | Yes | finite JSON number | Unix epoch seconds UTC with sub-second precision, as used by existing snapshot timestamps. Must be positive, finite, and not an ISO string. |
| `sequence` | Yes | integer | Non-negative integer, starting at `0` for each new `session_nonce` and incrementing by 1 for each owner publication. Reader rejects negative/non-integer values. |
| `details` | Yes | JSON object | Component-specific allowlist only (Section 5.4). May be `{}` when no detail is authorized. Unknown keys, wrong types, and over-limit values invalidate the record. |
| `provenance` | Yes | JSON object | Required allowlisted keys `source` (string identifier of the existing owner module) and `pid` (must equal top-level `pid`). No arbitrary paths, secrets, or free-form metadata. Additional provenance keys are rejected in schema version 1. |

No field is silently defaulted. Missing required fields, wrong JSON types,
`null` for required fields, non-finite numbers (`NaN`, `Infinity`), duplicate
JSON keys, non-object top-level JSON, or a non-UTF-8/byte-order-marked file
invalidate the record and produce `UNKNOWN`.

### 1.3 Limits and validation

The following are **proposed normative .v1 limits — approval required before
implementation** (Section 10, U-5):

- Maximum file size: **65,536 bytes (64 KiB)**. The reader must not read more
  than this limit. Rationale: a normal record is well under 8 KiB; 64 KiB
  bounds memory and parse time while leaving room for the existing 50-model
  snapshot cap.
- Maximum JSON nesting depth: **4** levels (`root` → `details` → list item →
  scalar object field). Rationale: the schema is shallow; deeper payloads add
  parser/aliasing risk.
- Maximum string length: **256 characters** for any single `details` or
  provenance string, except `model` identifiers capped at 160 and `engine`
  at 80 consistent with existing snapshot redaction limits. Total serialized
  record is independently bounded by the 64 KiB file limit.
- Maximum collection length: **50** entries per list (`models` matching the
  existing `performance.py` limit that samples at most 50 entries) and no
  collections elsewhere.
- Filename `instance_id` must be a canonical UUID; temporary files must begin
  with `.tmp-` and are never parsed as records.

The reader uses strict JSON parsing (`json` decoding plus an object-pairs hook
to reject duplicate keys), never `pickle`, `eval`, `exec`, or custom object
deserialization. No JSON field may be interpreted as a command, path to open,
module name to import, or file to follow.

### 1.4 Version compatibility

- Schema version 1 is exact-match. A record with `schema_version > 1` or `< 1`
  is ignored as unsupported and produces `UNKNOWN`.
- Additive fields are not accepted in version 1; adding a field requires a
  new schema version and an approved reader update that supports both old and
  new versions deliberately.
- A reader never rewrites, upgrades, or downgrades a record. It validates the
  version it understands or fails closed.
- The status file format is independent of the existing SQLite observability
  schemas; no database migration is part of this specification.

---

## 2. Component ownership

Each component owns only its own record directory and file. No component may
write another component's record, and Observability must never write any
record.

### 2.1 Ownership matrix

| Component | Existing trustworthy source today | Authorized owner/publisher for this spec | What the publisher may report | What remains absent / NOT authorized |
| --- | --- | --- | --- | --- |
| `supervisor` | In-process `WakeSupervisor.status()` → `SupervisorStatus` in `speech/_wake_supervisor.py`; no global Supervisor exists | Only an approved owner process that already holds an actual supervisor status object; no such cross-process owner exists today | Status derived from the real `SupervisorStatus` (state, armed, detector/microphone/TTS facts, bounded counters); `operational` only when that source supports it | No global Supervisor publisher, no process-liveness inference, no `token`, no auto re-arm/resume |
| `recovery` | No durable Recovery Engine or recovery-status source exists in primary repo | **No publisher is authorized by this specification** | Nothing today. The component identifier is reserved for the existing snapshot slot and future approved durable source | No recovery status file, no recovery attempts from operation receipts/workflows, no recovery execution during health checks; missing durable history remains `NOT_PRESENT` |
| `model_runtime` | In-process `ModelHealthRegistry` with measured call outcomes (`ModelHealth.to_dict()`, `snapshot()`); default registry is process-local | Only an approved owner process that already holds the real `ModelHealthRegistry` observations; no cross-process publisher exists today | Only measured observations already recorded from real call outcomes; tri-state availability and measured counters/latencies; `unverified` when no models have observations | No inference/model loading/GPU init to populate status, no synthetic availability, no routing/scheduling/offload changes |

### 2.2 Ownership rules

1. Each runtime component is the sole writer of its own component directory and
   records. The Observability CLI/adapters are readers only.
2. `component` in the record must equal the directory component and the
   publisher's identity. A record claiming another component is invalid.
3. A publisher must have a real existing status object in its process; if the
   source is unavailable, it must not publish an `operational` record. No
   placeholder/empty synthetic record is permitted other than an explicit
   `unverified`/`unknown` record whose source actually reports that state.
4. `supervisor` details may mirror only real fields from `SupervisorStatus`
   excluding secrets. `SupervisorStatus.token` is never written to status.
5. `recovery` has no publisher and no details allowlist until an approved
   durable Recovery source and a new approved schema decision exist. A future
   Recovery publisher must not derive status from `operation_receipts`,
   workflow rows, or other ordinary history.
6. `model_runtime` details may mirror only fields already exposed by
   `ModelHealth.to_dict()`/`ModelHealthRegistry.snapshot()`, bounded and
   redacted. No prompts, model inputs/outputs, transcripts, or unmeasured
   estimates may be included.
7. One writer per component instance. Multiple live instances of the same
   component must not race on one record; see Section 4.4 and Section 10
   U-8.

---

## 3. Freshness policy

### 3.1 Fixed semantics (not threshold values)

1. **Timestamp validation.** `updated_at` must be a finite Unix epoch number
   in seconds. It must not be in the future beyond the approved clock-skew
   tolerance. A record with missing/invalid timestamp, negative age beyond
   tolerance, or timestamp in future beyond tolerance is invalid/stale →
   `UNKNOWN`.
2. **Stale is never operational.** Any record older than its component's
   approved `stale_after_seconds` is stale → `UNKNOWN`, with a detail that
   the status is stale and its last-known values are historical only. Stale
   status must never become `OPERATIONAL` or `healthy`, regardless of the
   `status` field inside the file.
3. **No freshness inference from file existence.** File presence, mtime,
   directory listing, or process name does not establish current status. Only
   a syntactically valid, identity-valid, schema-valid, non-stale record may
   be normalized through the existing provider contract.
4. **Clock skew.** Readers compare `updated_at` against the reader's wall
   clock (same host, shared OS clock); the tolerance for legitimate small
   ordering differences and clock changes is approved separately. A future
   timestamp beyond tolerance is invalid/stale. Wall-clock rollback may make a
   record appear stale; fail closed to `UNKNOWN`.
5. **Process restart handling.** A new owner process generates a new
   `instance_id` and a new 128-bit `session_nonce`, starts `sequence` at 0,
   and publishes a new complete snapshot. It must not reuse an old nonce or
   continue an old sequence. Any previous record whose nonce/instance differs
   and is not refreshed becomes stale by age and is never treated as current.
6. **PID reuse protection.** `pid` is informational and never used alone to
   identify a live owner. Reuse is handled by the random `session_nonce`,
   fresh `instance_id`, `updated_at` freshness window, and the rule that
   multiple fresh records for one component are ambiguous → `UNKNOWN`.
   Readers do not call `OpenProcess`, signal processes, or inspect process
   tables to guess liveness.
7. **Missing or malformed behavior.** Missing source/file/directory, unreadable
   permission, invalid JSON, schema mismatch, wrong component/provenance,
   invalid status, oversized file, unknown fields, non-finite values, or
   stale record all produce `UNKNOWN` from the provider path. For
   `model_runtime`, a **valid** record with no observations is `unverified`
   per existing model availability semantics, not operational. No health
   check repairs, creates, deletes, or rewrites anything.

### 3.2 Thresholds and rationale (values require approval)

No threshold value is approved by this specification. The following are
proposed starting points for the approval decision, with explicit rationale;
they must be recorded in the ADR approval before implementation:

| Parameter | Proposed value | Rationale (not approval) | Status |
| --- | --- | --- | --- |
| Shared future clock-skew tolerance | `5 s` | All readers/writers are on the same Windows host using the same OS clock; 5 seconds absorbs tiny ordering/rounding differences while rejecting clocks set into the future. | **UNRESOLVED — REQUIRES APPROVAL** |
| `supervisor` `stale_after_seconds` | `90 s` with optional `30 s` owner heartbeat | Wake/supervisor states change at human-interaction cadence. Without an approved heartbeat, event-only publication cannot prove current liveness for an idle process; 3 missed 30 s updates is a conservative bound. Heartbeat itself requires approval (U-2). | **UNRESOLVED — REQUIRES APPROVAL** |
| `recovery` `stale_after_seconds` | Not applicable yet | No durable Recovery source exists and no publisher is authorized. Do not set a threshold until an approved Recovery engine/status source exists. | **UNRESOLVED — REQUIRES APPROVAL** |
| `model_runtime` `stale_after_seconds` | `120 s` export freshness when owner publishes on observations | Existing `ModelHealthRegistry` cooldown is `120.0 s` (`DEFAULT_COOLDOWN_SECONDS`); aligning export freshness with that avoids declaring a model snapshot current after the registry itself treats old evidence as `None`. No reader polling or inference is added. | **UNRESOLVED — REQUIRES APPROVAL** |
| Future tolerance relative to `updated_at` | finite number, non-NaN | Reject non-finite and oversized numeric values before arithmetic. | **UNRESOLVED — value part of U-1** |
| Heartbeat cadence per component | None approved | An optional owner-side low-frequency heartbeat is a separate design decision requiring approval; it must never trigger model loading or inference. The reader never polls. | **UNRESOLVED — REQUIRES APPROVAL** |

If a component has no approved heartbeat/update cadence, an old `operational`
snapshot will eventually become stale and report `UNKNOWN`. That is the
intended fail-closed behavior and must not be “fixed” by assuming health from
file existence.

---

## 4. Atomic publication

### 4.1 Temporary file creation

The owner creates a temporary file in the **same directory** as the final
record, on the same Windows volume, with a name such as:

```text
.tmp-<component>-<instance_id>-<pid>-<random>.json
```

The temporary file is written with restrictive current-user permissions,
contains the complete validated JSON bytes, then is closed after flush to OS
buffers (and `fsync`/flush best effort where supported). The final filename is
`<instance_id>.json` under the component directory. Temporary files never match
the final `.json` record pattern used by readers (they start with `.tmp-`).

### 4.2 Same-directory atomic replacement

- Publication uses atomic replace/rename operated by the owner, replacing the
  final path only after the complete temporary file is closed and valid.
- On Windows, replacement is subject to file-sharing handles. The writer uses
  same-directory replacement semantics; if replacement fails because another
  handle/antivirus holds the target, the previous snapshot remains intact and
  publication reports failure. It must not truncate or partially overwrite
  the live file.
- The owner must not write directly to the final path.

### 4.3 Interrupted-write behavior

- Crash before replace: only a `.tmp-*` orphan may remain; the previous final
  file is unchanged and remains the last complete snapshot (then subject to
  freshness rules).
- Crash after replace: the new complete snapshot is visible atomically; there
  is no half-written JSON state.
- Crash between multiple files: each component file is independent; there is
  no cross-component atomic transaction. Readers evaluate components
  independently and never infer one component's health from another's file.
- Power loss may lose the temporary file; the final file is either previous or
  new complete content. Directory entry durability is best effort on Windows.

### 4.4 Concurrent writer protection

- **Single writer contract:** one approved owner instance per component
  directory/instance record. Multiple live instances of the same component are
  not permitted to write the same file.
- In-process publication is protected by a lock; cross-process owner
  coordination uses an OS primitive (for example a Windows named mutex scoped
  to the user/component, with a bounded acquisition timeout). Lock acquisition
  failure means skip publication and keep the previous snapshot; never write
  an unguarded competing file.
- `sequence` increments monotonically under the writer lock from 0 per session.
  The reader is stateless and uses the schema, identity, freshness, and
  duplicate-record rules; `sequence` is diagnostic and conflates no liveness
  guarantee.
- If two distinct fresh records for one component exist (for example from two
  owner processes), the reader treats the component as ambiguous → `UNKNOWN`.
  It does not pick the newest, merge them, or assume one is healthy.

### 4.5 Orphan temporary file handling

- Readers ignore `.tmp-*` files entirely; they never parse, delete, rename, or
  clean them.
- Owners may remove their own old `.tmp-*` files opportunistically at startup,
  shutdown, or after a successful replace, using a bounded directory scan and
  only names matching their own component/process prefix. Owners do not clean
  other users' or unknown files.
- Orphan `.tmp-*` files are never evidence of health and must not make the
  reader fail if final records are valid; however a directory listing over the
  approved bounded limit makes observation fail closed to `UNKNOWN` (U-5).

### 4.6 Windows 11 file-sharing considerations

- Use per-user profile storage with inherited/validated current-user ACLs; do
  not require elevation.
- Readers open files read-only, with sharing semantics that do not block owner
  replacement where the platform helper supports it, and hold the handle for
  the shortest possible time. If a sharing violation or access denial occurs,
  the read fails once → `UNKNOWN`; no retry loop/polling.
- Antivirus/indexers/backup tools may briefly hold handles. The owner treats a
  sharing failure as a bounded publication failure (previous snapshot intact);
  it may retry only on a future approved publication event, not in a spin loop.
- Handle reserved device names, long paths, reparse points/junctions, and
  case-insensitive collisions; use canonical UUID filenames and fixed layout.

---

## 5. Security

### 5.1 Storage location

- Root is the existing per-user OpenJarvis state root from
  `core.paths.get_config_dir()`; no new system-wide path and no privileged
  location.
- Status layout is:

```text
<get_config_dir()>/runtime_status/v1/<component>/<instance_id>.json
<get_config_dir()>/runtime_status/v1/<component>/.tmp-<component>-<instance_id>-<pid>-<random>.json
```

- The default Windows path is under the user's profile (`~/.openjarvis` when
  no override); `OPENJARVIS_HOME`/`XDG_DATA_HOME` overrides remain governed by
  existing `get_config_dir()` validation, which rejects the source tree.
- Readers must tolerate the root/status directories not existing and return
  `UNKNOWN` without creating them.

### 5.2 ACL requirements

- Owner-created directories/files are restricted to the current Windows user;
  inherited profile ACLs may also include `SYSTEM` and `Administrators`.
  `Everyone`, `Authenticated Users`, or broad write/modify access is
  unacceptable for status directories.
- The publisher creates directories with restrictive permissions and verifies
  ownership; it never modifies ACLs of existing unrelated directories.
- The reader checks path ownership/reparse safety and readable permissions,
  fails closed on unexpected ACL/write access, and **never repairs ACLs** or
  takes ownership. Any check needing privileges it lacks becomes `UNKNOWN`.
- Same-user processes can still alter files; this transport is not an
  authenticated control channel and cannot prevent a compromised same-user
  process from spoofing data. Consumers must validate every field and redact
  details.

### 5.3 Reparse-point / symlink handling

- Reject any status root, component directory, final file, or temporary path
  that is a symlink, junction, mount reparse point, or resolves outside the
  approved per-user root. Resolve canonical paths and verify containment
  without following attacker-controlled links.
- Open final records without following reparse points where Windows/API
  allows; if safe open cannot be guaranteed, fail closed to `UNKNOWN`.
- Never follow a status field as a filesystem path.

### 5.4 Redaction allowlist and untrusted input validation

**Top-level strings:** `component`, `status`, `provenance.source` are bounded
identifier/enum strings. `provenance.source` allowed values in v1:
`openjarvis.speech.wake_supervisor` (supervisor) and
`openjarvis.intelligence.model_health` (model_runtime); no source is allowed
for `recovery` in v1. Any other source is invalid unless a future schema
version explicitly adds it.

**`supervisor` details allowlist (bounded/redacted):**

- `state` — short state string from actual supervisor state (≤64 chars)
- `armed` — boolean
- `detector_available` — boolean
- `detector_reason` — redacted string ≤160 chars
- `microphone_owned` — boolean
- `microphone_owner` — redacted string ≤80 chars
- `tts_active` — boolean
- `last_error_category` — short category string ≤80 chars
- `consecutive_failures` — non-negative integer
- `completed_turns` — non-negative integer

**Never allowed from SupervisorStatus:** `token`, raw `last_error` text,
credentials, transcript/audio data, free-form exception bodies. If the owner
cannot provide an allowlisted field truthfully, omit it rather than inventing
a value.

**`recovery` details allowlist:** empty in v1. No fields are authorized until
an approved durable Recovery source exists and a later schema revision
defines them. Ordinary operation receipts/workflow records are never permitted
here.

**`model_runtime` details allowlist:**

- `cooldown_seconds` — non-negative finite number
- `models` — array ≤50 entries; each entry only:
  - `model` — redacted model identifier ≤160 chars
  - `engine` — redacted engine key ≤80 chars
  - `available` — boolean or `null` (tri-state; never inferred)
  - `successes`, `failures` — non-negative integers
  - `last_latency_ms`, `avg_latency_ms`, `last_load_ms`, `avg_load_ms`,
    `last_decode_ms_per_token`, `avg_decode_ms_per_token` — finite non-negative
    numbers
  - `last_error` — optional redacted string ≤160 chars (already redacted by
    existing snapshot behavior); no raw exception bodies

**Validation rules:**

- Reject files >64 KiB before parsing; stream/read capped bytes only.
- Strict UTF-8 JSON object, depth ≤4, duplicate keys rejected, finite numbers
  only, no unknown keys, no missing required fields, no defaulted fields.
- Treat all cross-process content as untrusted input; never execute, import,
  or follow any value. Do not log raw malformed content; error details are
  redacted via existing `observability/redaction.py` helpers (`redact_text`,
  `redact_value`, `json_safe`).
- No credentials/tokens/prompts/transcripts/user file contents/memory contents
  in status. Unknown extra fields cause rejection rather than being ignored.

---

## 6. Reader contract

The `jarvis health` / `jarvis diagnostics` path (and any future
`HealthSnapshotBuilder` provider adapter) must:

1. **Read once on demand.** One bounded directory listing and at most one read
   per candidate final file; no background thread, timer, watch, polling loop,
   or continuous retry.
2. **Open read-only.** Use read-only file access; never create, truncate,
   write, rename, delete, repair, or chmod/chown/change ACLs. Never create
   missing directories or files, temporary files, lock files, or WAL/SHM
   sidecars.
3. **Never poll or retry continuously.** A missing/denied/sharing/parse error
   returns failure for this observation. It must not sleep-and-retry or loop.
4. **Never modify status.** No write-back, no cleanup of stale/temp files, no
   sequence bump, no “fix invalid JSON”, no status normalization persisted.
5. **Never trigger inference or model loading.** No engine call, model
   load/swap, GPU initialization, health probe inference, or registry
   mutation may occur; read existing file bytes only.
6. **Fail closed to `UNKNOWN`:** missing root/component directory, no fresh
   valid record, unreadable file, invalid JSON/schema, oversized file, wrong
   component/provenance, reparse/symlink refusal, stale timestamp/nonce
   mismatch/ambiguity all return `UNKNOWN` (or provider absent) and never
   `OPERATIONAL`/`healthy`. A valid `model_runtime` record explicitly
   reporting no observations maps to `UNVERIFIED`.
7. **No health from existence.** A file merely existing never produces
   `operational`; validation and freshness are mandatory. Overall `healthy`
   still requires existing `HealthSnapshot` rules including Supervisor and
   Recovery operational, which means valid Recovery status cannot be produced
   until an approved provider exists.
8. **Bounded work.** Directory scan, number of candidate records, file size,
   depth, collection sizes, and string lengths are bounded by approved limits.
   Exceeding a bound fails closed to `UNKNOWN` without unbounded reads.
9. **Provider isolation.** Adapter exceptions are isolated by existing
   `_call_provider`/snapshot logic and surface as `UNKNOWN`/error source,
   never green.

Reader selection rule for directory layout: for each component directory:

- zero valid `.json` records → no provider/fresh status → `UNKNOWN`;
- exactly one fresh, schema-valid, identity-valid record → use it through the
  existing provider contract;
- multiple fresh valid records (same or different instance IDs) → ambiguous
  ownership → `UNKNOWN`; do not merge or choose by mtime;
- only stale/invalid/unsupported records → `UNKNOWN`;
- `.tmp-*` files are ignored as records; over-limit directory listings fail
  closed to `UNKNOWN`.

---

## 7. Performance constraints

- **Preserve model routing:** 4B default/main, 2B fast lane remains
  gated/off by default and excluded from arithmetic/proofs, 9B explicit-only
  with no automatic escalation or speculative preload. This specification
  changes none of these.
- **Preserve measured GPU offload:** `engine/offload.py::MEASURED_OFFLOAD`
  stays `qwen3.5:2b=25`, `qwen3.5:4b=0`, `qwen3.5:9b=20`; no runtime mutation
  API and no profile change from status publishing.
- **Preserve streaming responsiveness and scheduling:** CPU/GPU/RAM/VRAM-aware
  residency/scheduling, concurrency=1 default, measured profiles, and model
  routing decisions are unchanged.
- **No unnecessary model loading or swapping:** status publication/reading
  never invokes an engine, loads/swaps models, initializes GPU offload, or
  probes a model endpoint.
- **No interactive hot-path blocking:** owner status publication is event-driven
  or coalesced off interactive request paths and off synchronous model-call
  paths; any approved optional heartbeat must be bounded, low-frequency,
  separate-approval-only, and must not trigger model loading or inference.
- **Reader overhead:** one small bounded read on demand only (no polling), no
  aggregation over telemetry, no new thread/timer, and no additional work on
  the request path. JSON validation is bounded by the approved size/depth
  limits.
- **Status copy is observational only:** files do not feed the router,
  scheduler, admission, residency, or model-health filtering; no routing
  feedback loop or model choice change is introduced.

---

## 8. Mission 16 invariants

The status transport and its observers must never:

- automatically re-arm or resume a session, wake listener, or recovery;
- execute any recovery action or cause recovery execution during a health
  check or status publication;
- change memory TTL or expiration policy;
- automatically delete or expire user memory or other user data (orphan temp
  cleanup is limited to owner-created temporary files; reader deletes
  nothing);
- escalate privilege, acquire privileges, edit ACL ownership of unrelated
  paths, or run system-level operations;
- change trust boundaries, tool permissions, credential handling, or recovery
  safety decisions.

A status record is passive telemetry/data only, never a command channel.
Missing Recovery remains `UNKNOWN` component status; missing recovery durable
history remains `NOT_PRESENT`; ordinary operation receipts must never be
classified as recovery attempts.

---

## 9. Testing strategy (future implementation; no tests created now)

Before implementation is accepted, tests must cover at minimum:

**Schema and validation**

1. Valid records for each authorized publisher (supervisor from real
   `SupervisorStatus` selection excluding token; model_runtime from real
   `ModelHealthRegistry.snapshot()` observations; recovery no publisher).
2. Missing required fields, wrong types, unknown keys, duplicate keys, NaN/
   Infinity, wrong component/enum, provenance mismatch, component-directory
   mismatch → `UNKNOWN`.
3. Schema version `0`, `2`, non-integer, unsupported future version →
   `UNKNOWN`; version 1 added unknown field rejected.
4. Oversized file >64 KiB, string >256, collection >50, depth >4, malformed
   UTF-8/BOM, non-object JSON → rejected safely without crash.
5. Redaction: forbidden `token`, raw error, secret-like strings, and unknown
   fields never surface; malformed file contents never printed unredacted.

**Freshness and lifecycle**

6. Fresh valid record maps through existing status semantics; stale record
   (age above approved threshold) → `UNKNOWN`, never `OPERATIONAL`/healthy.
7. Future timestamp beyond approved skew tolerance → `UNKNOWN`; clock
   rollback/negative age handling; `updated_at` missing/invalid.
8. Process restart: new `instance_id` + `session_nonce` + sequence reset;
   previous record becomes stale/ignored, not treated as current; no nonce
   reuse.
9. PID reuse: record with reused PID but old nonce/instance/age cannot become
   operational; multiple fresh records → ambiguous `UNKNOWN`.

**Atomic publication and concurrency**

10. Temp file written only in same directory; crash before replace leaves
    previous complete snapshot; crash after replace leaves complete new
    snapshot; no partial JSON observed.
11. Concurrent threads/processes publishing same component: writer lock
    prevents interleaving; failed lock acquisition does not corrupt file;
    multiple live instances yield reader ambiguity `UNKNOWN`.
12. Orphan `.tmp-*` files ignored by reader and never deleted by reader;
    owner cleanup limited to own temp prefix; interrupted temp cleanup test.
13. Windows sharing/antivirus-style handle held during replace: prior snapshot
    remains intact; reader sharing violation fails closed once with no retry
    loop.

**Reader/CLI read-only guarantees**

14. `jarvis health` / `jarvis diagnostics` with missing status root creates
    no directory/file; with existing records changes no bytes/mtime/ACL; no
    temp/lock/sidecar files created; no writes on provider failure.
15. Reader does no polling/retry loop, no background thread/timer, no
    inference/model engine/registry mutation; mock engine/registry asserts not
    called during health read.
16. Unknown/unverified/stale/malformed never overall `healthy`; presence of a
    valid operational file alone cannot make overall healthy without other
    snapshot rules; missing recovery remains `NOT_PRESENT`/`UNKNOWN`.
17. Provider failure isolation: unreadable/permission-denied/exception adapter
    yields `UNKNOWN` with redacted error and no CLI crash.

**Windows/permissions and security**

18. Windows 11 current-user ACL creation/validation; broader ACL rejected or
    flagged fail-closed; reader never modifies ACLs; no elevation.
19. Symlink/junction/reparse-point root/component/file rejected; path outside
    approved root rejected; reserved device/long-path/case-collision filenames
    rejected; canonical UUID filenames only.
20. Untrusted JSON fields cannot be executed, imported, used as path/command,
    or expanded beyond strict parser limits.

**Compatibility and performance**

21. Existing `tests/observability/test_snapshot.py`,
    `tests/observability/test_diagnostics.py`, and
    `tests/cli/test_observability_cmd.py` remain green (33 observability tests
    and 6 CLI tests currently exist); unknown never reported as healthy and
    existing reliability tests unchanged.
22. `MEASURED_OFFLOAD` unchanged assertion and routing-policy regression
    checks; status code path adds no engine calls/model loads/model swaps,
    no request-path work, and bounded reader cost (file size/directory cap).

---

## 10. Final Architecture Decision Record (ADR) — specification draft

**Status:** approved architecture direction = Option A (per-component atomic
JSON snapshots). **Mission 7H implementation remains NOT APPROVED until the
user explicitly approves implementation and unresolved decisions below.**

### 10.1 Exact proposed schema

Schema version 1 as defined in Section 1. Required top-level keys:
`schema_version`, `component`, `instance_id`, `session_nonce`, `pid`, `status`,
`updated_at`, `sequence`, `details`, `provenance` with `source` and `pid`.
Allowed components: `supervisor`, `recovery`, `model_runtime`. Allowed statuses:
`operational`, `degraded`, `failed`, `stopped`, `unknown`, `unverified`.
Proposed limits: 64 KiB, depth 4, string 256 (model 160/engine 80), list 50,
directory candidate cap (U-5).

### 10.2 Directory layout

```text
<get_config_dir()>/runtime_status/v1/<component>/<instance_id>.json
<get_config_dir()>/runtime_status/v1/<component>/.tmp-<component>-<instance_id>-<pid>-<random>.json
```

`<component>` is exactly `supervisor`, `recovery`, or `model_runtime`.
`get_config_dir()` is the existing per-user root; no other locations are
authorized in this draft.

### 10.3 Ownership matrix

| Component | Owner today | Permission in this draft |
| --- | --- | --- |
| `supervisor` | `WakeSupervisor.status()` is in-process only; no global owner exists | Only future approved owner of an actual supervisor source; no publisher authorized now; token never persisted |
| `recovery` | No durable Recovery Engine/source exists | No publisher authorized; reserved component identifier only; missing recovery status stays `UNKNOWN`, durable history stays `NOT_PRESENT` |
| `model_runtime` | `ModelHealthRegistry` in-process measured observations | Only future approved owner exporting existing observations; no inference/loading; empty observations → `unverified` |

Observability is reader-only and never writes, repairs, or cleans.

### 10.4 Freshness policy summary

- `updated_at` Unix seconds required and validated; future beyond approved
  skew = invalid/stale.
- Age beyond approved component `stale_after_seconds` = stale → `UNKNOWN`
  (never `OPERATIONAL`); last-known values are historical only.
- New process = new `instance_id` + new 128-bit `session_nonce` + sequence
  reset for v1 record identity/restart detection; PID alone never proves
  liveness.
- Missing/malformed/ambiguous/oversized/unsupported = `UNKNOWN`; valid
  `model_runtime` with no observations = `UNVERIFIED`.
- All numeric thresholds and heartbeat cadence remain **UNRESOLVED — REQUIRE
  APPROVAL**.

### 10.5 Failure-state mapping

| Observed condition | Snapshot result |
| --- | --- |
| No provider / no record / directory absent | Component `UNKNOWN` (provider unavailable detail); missing recovery history `NOT_PRESENT` |
| Valid fresh supervisor/model record with allowed status | Map status through existing `HealthSnapshotBuilder` normalization; `operational` only if record says operational and valid/fresh |
| Valid fresh model record with no observations | `UNVERIFIED` |
| Valid fresh record status unknown/degraded/failed/stopped | Existing normalization (`unknown`/`degraded`/`failed`/`stopped`); never upgraded |
| Stale record | `UNKNOWN` with stale detail; never operational/healthy |
| Malformed/oversized/invalid schema/wrong component/provenance/reparse/permission/error | `UNKNOWN`, redacted source error, no crash |
| Multiple fresh valid records for same component | Ambiguous ownership → `UNKNOWN` |
| Missing recovery-specific durable history | `NOT_PRESENT`; ordinary receipts never recovery attempts |
| Existing overall rules | Overall `healthy` only when existing snapshot conditions including Supervisor+Recovery operational and no unknown/unverified components; file presence never sufficient |

### 10.6 Unresolved decisions requiring user approval

| ID | Decision | State |
| --- | --- | --- |
| U-1 | Approved `stale_after_seconds` per component and future clock-skew tolerance. Proposed illustrative values: supervisor 90 s / 30 s heartbeat, model_runtime 120 s aligned with `DEFAULT_COOLDOWN_SECONDS`, skew 5 s; all **not approved**. | **REQUIRES APPROVAL** |
| U-2 | Whether an optional owner-side low-frequency heartbeat is allowed at all, cadence, and proof it never triggers model loading/inference. Reader polling remains forbidden. | **REQUIRES APPROVAL** |
| U-3 | Which actual runtime process becomes publisher for `supervisor` and `model_runtime`, given both sources are in-process only today. No owner has been authorized by this spec. | **REQUIRES APPROVAL** |
| U-4 | Recovery publisher and durable Recovery source. None exists in primary repo; no recovery file may be produced until an approved engine/source + schema revision exist. | **REQUIRES APPROVAL** |
| U-5 | Exact numeric limits/directory cap (proposed 64 KiB file, depth 4, string 256/model 160/engine 80, list 50, candidate-record bound) and directory path root (`get_config_dir()/runtime_status/v1/...`). | **REQUIRES APPROVAL** |
| U-6 | Multiple live same-component instance policy: current draft fails closed as `UNKNOWN`; whether a single stable owner path or explicit aggregation is ever allowed requires separate decision. | **REQUIRES APPROVAL** |
| U-7 | Owner-side cleanup policy/retention for obsolete records and orphan `.tmp-*` files; reader never deletes/repairs. | **REQUIRES APPROVAL** |
| U-8 | Whether observability CLI update-check skipping is adopted separately; outside this transport specification. | **REQUIRES APPROVAL** |

### 10.7 Implementation phases (not authorized yet)

- **Phase 0 — Approval record:** resolve U-1 through U-8, record exact schema
  version, limits, thresholds, publisher processes, and security/ACL rules.
  No code before explicit approval.
- **Phase 1 — Pure validation/adapter design:** future implementation of strict
  schema validator, bounded file reader, redaction allowlist, and mapping into
  existing optional provider values; no publisher and no CLI activation yet.
- **Phase 2 — Approved owner publishers:** implement only for actual existing
  owners authorized in Phase 0; model runtime may only export already-measured
  observations; Supervisor only from real status object; Recovery remains
  absent unless U-4 approved. Publication off interactive hot path with
  atomic writer/lock.
- **Phase 3 — Read-only integration:** pass provider adapter into
  `health_status`/`diagnostics_status` `collect_health_snapshot(...)` and keep
  fail-closed behavior; no changes to routing/scheduling/GPU offload.
- **Phase 4 — Verification:** implement tests in Section 9, including Windows
  permissions/reparse/sharing fault injection, stale/restart/PID-reuse,
  interrupted writes, read-only guarantees, schema compatibility, and
  performance/routing regressions.

**End of specification. No implementation, runtime change, test creation, or
transport activation is authorized by this document.**
