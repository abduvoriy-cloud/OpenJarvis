# Mission 7H.2 — Failure-Mode Analysis and Security/Performance Assessment

**Final status: READY FOR IMPLEMENTATION REVIEW — DOCUMENTATION ONLY — NOT IMPLEMENTED**

**Approved architecture direction:** Option A, per-component atomic JSON status
snapshots. This is architecture direction approval only. Mission 7H
implementation remains **NOT APPROVED**. This document creates no runtime
code, tests, schema, publisher, reader, configuration, or transport.

This analysis is grounded in:
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md) and
[`MISSION_7H2_INTEGRATION_BLUEPRINT.md`](MISSION_7H2_INTEGRATION_BLUEPRINT.md).
Numeric thresholds and limits referenced here are proposals marked
approval-required, not approved constants.

---

## 1. Safety model and evidence labels

- **VERIFIED** means observed in primary repository
  `C:\Users\i7\AppData\Local\OpenJarvis\src` on `main`, HEAD
  `debe66644223943788c843e1c5341b3e421c9f10`.
- **PROPOSED** means future Option A architecture; it does not exist today.
- Failure containment rests on one invariant: **a reader must fail closed to
  an unavailable/`UNKNOWN` observation whenever validity, identity, freshness,
  or atomic completeness cannot be established.** File existence, filename
  plausibility, mtime, directory listing, PID presence, or prior health are
  never evidence of current health.
- A valid status record proves only that an owner truthfully published a
  schema-valid record at `updated_at`. It never by itself proves that the
  process is alive or that overall Jarvis is healthy. Existing
  `HealthSnapshotBuilder` overall-health rules remain authoritative, including
  the requirement that Supervisor and Recovery be operational for overall
  `healthy`.
- Reader behavior is demand-driven and read-only. Reader-side recovery,
  repair, cleanup, polling, and synthetic availability are prohibited.

---

## 2. Failure-mode table

The columns match the required analysis format. `UNKNOWN` in the reader column
means the component observation fails closed through the existing optional
provider path; it is never normalized to `OPERATIONAL`/`healthy`.

| Failure | Detection | Safe interpretation | Reader behavior | Owner behavior |
| --- | --- | --- | --- | --- |
| Process crash during publication | No fresh committed record may exist; a `.tmp-*` orphan or previous final file may remain. | The last committed file is only last-known data and ages to stale; uncommitted temp bytes are not a snapshot. | Ignore `.tmp-*` entirely; never repair/delete. Read previous final file once if present and apply schema/freshness/identity rules; stale/invalid becomes `UNKNOWN`. | On restart, new `instance_id` + new `session_nonce` + sequence 0; optionally clean only its own bounded `.tmp-*` prefix. No direct write to final path. |
| Interrupted atomic replacement | Crash/power loss before or after replace is not directly observable from a complete final JSON; temp leftover may be visible. | Before replace, prior final is intact; after replace, new final is complete; there is no valid half-written final record state. | Parse only complete bounded final records; malformed content fails closed to `UNKNOWN`; ignore temp files. | Write complete bytes to same-directory temp, close, then atomic replace under writer lock. On replace failure leave previous final intact and report non-fatal publication failure. |
| Concurrent writers | Two writers hold/attempt the component lock; or directory shows overlapping publication activity. | Concurrent publication of one component record is a contract violation; an unguarded mixed/competing state is untrustworthy. | Stateless validation: multiple fresh valid final records for one component are ambiguous -> `UNKNOWN`; never merge or pick by mtime. | One approved writer per component instance; in-process lock plus approved OS-scoped cross-process lock with bounded timeout. Lock failure skips publication; never write unguarded competing final files. |
| Duplicate instance identity | Same canonical UUID `instance_id` appears from a new process, or duplicate fresh records claim the same identity/nonce. | Identity collision/reuse makes ownership ambiguous; a reused UUID cannot be trusted as the same process. | Multiple fresh valid records or nonce/identity inconsistency -> `UNKNOWN`; never use PID to break tie. | Generate fresh random UUID and fresh 128-bit nonce per process start; never copy identity from disk/config/another instance. |
| PID reuse | New process has same `pid` as an old snapshot, but old nonce/instance/age differs; or multiple fresh records exist. | PID is informational only; reused PID does not make old status current and does not prove liveness. | Rely on `session_nonce`, `instance_id`, freshness, and duplicate-record ambiguity; never inspect process tables or signal processes; invalid/ambiguous -> `UNKNOWN`. | Generate new identity/nonce every start; never reuse prior sequence/nonce; never use PID as sole writer identity. |
| Clock skew (future timestamp) | `updated_at` exceeds reader wall clock by more than approved skew tolerance; non-finite/invalid timestamp also detected by validation. | Record ordering is untrustworthy; the snapshot cannot be considered current. | Fail closed to `UNKNOWN`; no retry/poll; no clock correction or rewriting. | Emit UTC Unix epoch seconds from the same host OS clock; never write future-dated records. Tolerance value is approval-required (U-1). |
| Clock rollback / negative apparent age | Reader wall clock moved backward after publication, making a record look ahead/future or inconsistent. | Currentness cannot be established when clocks disagree beyond tolerance. | Treat as future-stamp/invalid -> `UNKNOWN`; last-known values are historical only. | No automatic file rewrite or clock manipulation; future approved publication simply stamps the current clock when the source updates. |
| Stale snapshots | `now - updated_at` exceeds component's approved `stale_after_seconds`; or no fresh observations. | Stale status is historical only and never operational or healthy, regardless of the file's `status` field. | Map stale to `UNKNOWN` with stale/historical-only detail; never upgrade to `OPERATIONAL`; never poll to refresh. | Optional heartbeat only if approved (U-2); otherwise event-driven publication means idle status legitimately ages to stale. Heartbeat never loads models or runs inference. |
| Malformed JSON | Strict UTF-8 JSON parse fails; non-object root, BOM, truncated bytes, control/invalid encoding, non-finite tokens detected. | File is not a trustworthy snapshot; content is untrusted. | Read at most approved byte cap, parse strictly once, fail closed to `UNKNOWN`; log/display only redacted error summaries via existing redaction helpers; never print raw body. | Never write malformed bytes; validate before serialization; atomic replace only validated complete payloads. |
| Duplicate JSON keys | Document parsed with `object_pairs_hook` rejects repeated keys at any object level. | Ambiguous field value; attacker or corruption could influence which duplicate wins. | Reject as malformed -> `UNKNOWN`; no last-wins/first-wins acceptance. | Serializer emits each required/allowed key exactly once; validator rejects duplicates before publication. |
| Unsupported schema versions | `schema_version` missing, non-integer, `< 1`, or `> 1` (or unknown fields in v1). | Record was not written for a schema this reader understands; version 1 is exact-match and additive fields are not accepted. | Fail closed to `UNKNOWN`; never upgrade/downgrade/rewrite or interpret unknown fields. | Publish only approved schema version 1; a future schema change requires separate versioned reader/writer approval. |
| Permission failures | Reader receives access denied, ACL/ownership check failure, or cannot validate safe path; owner receives access denied on temp/dir/replace. | Status cannot be read/written safely; absence of readable valid content is not health. | One failed read -> `UNKNOWN` with redacted error source; never create directories/files, change ACLs, take ownership, or retry continuously. | Do not elevate. Publication failure is non-fatal and leaves previous snapshot intact; owner may report bounded failure but cannot broaden ACLs of unrelated paths or alter security policy. |
| Reparse points / symlinks / junctions | Path validation detects any root, component directory, candidate file, or temp path that is a symlink/junction/mount reparse point or resolves outside approved root. | Filesystem redirection could expose or substitute untrusted content; containment is unproven. | Fail closed to `UNKNOWN`; do not follow links or open outside the approved per-user root; perform safe open where platform allows. | Create only real directories under the approved root; refuse publication through reparse-pointed paths; never follow status data as a filesystem path. |
| Antivirus / indexer / backup / sharing interference | On Windows, open/replace/read fails with sharing violation, transient lock, or denied access due to another handle. | The snapshot may be intact but unavailable for this single observation/publication attempt; cannot assume freshness or success. | Read on demand once; on sharing violation fail closed to `UNKNOWN` for this observation; no sleep-retry loop, watcher, or background retry. | Replacement fails while preserving previous final; previous snapshot stays authoritative until stale. Retry only on a future approved publication event with bounded lock/attempt policy, never in a spin loop. |
| Oversized records | Size exceeds approved file cap (proposed 64 KiB), string/list/depth exceeds approved limits, or directory candidate count exceeds cap. | Content is outside safe parsing/resource bounds and is untrusted; cannot be partially trusted or truncated into validity. | Check size before full parse; read capped bytes only; reject as `UNKNOWN` without unbounded allocation; over-limit directory listing fails closed. | Validate serialized byte size, depth, string, and collection limits before atomic publication; omit optional data or decline publication rather than emit oversized record. |
| Partial runtime initialization | Component owner is starting and lacks a fully initialized real source; no approved real status exists yet. | Absence of a trustworthy source is not `operational`; default status must remain `UNKNOWN`/provider unavailable. | If no valid fresh record exists, component is `UNKNOWN` (model runtime with explicit no observations maps to `UNVERIFIED` per existing semantics). | Do not publish a synthetic `operational` placeholder. Publish nothing until the real source supports truthful status; never infer health from construction progress. |
| Shutdown without final publication | Process exits/crashes before publishing stopped/current final state; last file may be fresh briefly. | Missing final state is normal failure; last-known fresh snapshot may reflect pre-shutdown only within freshness rules; no file-based liveness proof. | Apply freshness/schema rules; file does not prove process is alive. When stale, report `UNKNOWN` historical-only. | Best-effort shutdown publication of truthful stopped/current state if safe and bounded; shutdown correctness must not depend on it. Never delay shutdown or fail user operations because publication failed. |
| Orphaned `.tmp-*` files | Directory contains names starting `.tmp-` that never became final. | Uncommitted partial data; not a snapshot and not evidence of health or failure of a committed record. | Ignore `.tmp-*` completely; never parse, rename, delete, or clean; if final record valid, orphan does not make it invalid (subject to directory cap). | Opportunistic startup/shutdown/post-replace cleanup limited to own component/process prefix and bounded scan; never clean unknown/other-user files. Policy requires approval (U-7). |
| Multiple active instances | Multiple owner processes for the same component each publish a fresh valid file, or same target is contended. | Ownership is ambiguous; cannot choose one as healthy or merge states. | Detect multiple fresh valid records for the component -> `UNKNOWN`, no mtime/newest/sequence tie-break. | Enforce approved single-owner policy and locks; if an extra instance cannot acquire ownership, it must not publish a competing final file. Aggregation/stable-owner policy requires approval (U-6). |
| Missing root, component directory, or status file | Filesystem lookup reports not present (including on fresh installs). | No observation exists; never `operational`/healthy. | Return unavailable/`UNKNOWN`; create no directories/files/temp/lock/sidecars; do not treat as a reason to alter other components. | Create directory only when a publisher is authorized and actually publishing; absence is acceptable for components without an owner (for example `recovery`). |
| Wrong component or provenance mismatch | `component` differs from directory/owner; `provenance.source` not allowlisted; provenance `pid` differs from top-level `pid`. | Record does not establish the claimed component's status; potential misrouting or spoofing. | Reject -> `UNKNOWN`; never route a record from one component directory to another or trust arbitrary source paths/module names. | Emit exact component enum, canonical directory, allowlisted source identifier, matching PID; reject before write if mismatch. |
| Invalid status, missing fields, wrong field types, unknown keys | Strict schema validation catches required-field absence, null required fields, wrong type, invalid status enum, non-finite numbers, disallowed extra fields. | The file is not a valid v1 snapshot; no partial field can be trusted. | Fail closed to `UNKNOWN` with redacted detail; no silent defaults, coercion, or partial acceptance. | Validate complete document before write; never default required fields at serialization time. |
| Provider/adapter exception while observing | Observer or provider raises an exception, or existing `_call_provider`/snapshot catches an error from a probe. | An error is not health; exception content may contain sensitive details. | Isolated by existing provider handling; component becomes `UNKNOWN`/error source with redacted error; CLI must not crash or report green. | No owner action required; reader never retries/writes. Publisher must still avoid leaking secrets in records. |
| Valid model-runtime record with no observations | Fresh schema-valid record explicitly reports empty observation set. | No model claim has been measured; existing semantics are `UNVERIFIED`, not operational. | Map to `UNVERIFIED` via existing `HealthSnapshotBuilder._model_data`; never synthesize availability from routing defaults or offload profile. | Publish only truthful empty/unverified state when the real registry has no observations; never run inference/loading/GPU init to fill it. |

---

## 3. Failure-state mapping summary

| Condition | Component result | Overall-health effect |
| --- | --- | --- |
| Missing provider/root/file, unreadable, malformed, oversized, unsupported version, wrong identity/provenance, reparse refusal | `UNKNOWN` with unavailable/error detail | Cannot be overall `healthy`; existing snapshot rules apply. |
| Stale/future-beyond-skew snapshot | `UNKNOWN` with stale/historical-only detail | Never operational/healthy; no reader refresh. |
| Multiple fresh valid records for one component | `UNKNOWN` ambiguous ownership | Cannot be healthy; no merge/tie-break. |
| Valid fresh record with truthful non-operational status | Existing normalization (`degraded`, `failed`, `stopped`, `unknown`) | Existing overall rules; never upgraded. |
| Valid fresh model runtime record with no observations | `UNVERIFIED` | Cannot be healthy under existing rules. |
| No Recovery provider (today) | `UNKNOWN`; recovery-specific history `NOT_PRESENT` | Overall `healthy` remains impossible through missing Recovery; ordinary receipts never recovery attempts. |
| Valid fresh truthfully operational record for all required components with no unknown/unverified components | Passing component observations | Only then can existing `HealthSnapshotBuilder` overall rules yield healthy; record existence alone never does. |

---

## 4. Security threat model

### 4.1 Assets, actors, and trust boundaries

**Assets:** integrity and confidentiality of runtime status and diagnostics;
availability/responsiveness of interactive model requests; model routing,
offload, and scheduling decisions; Mission 16 recovery/memory safety
invariants; user-profile files and credentials; trustworthiness of CLI health
output.

**Actors / trust zones:**

1. **Approved owner runtime process (publisher):** trusted only for its own
   component source and own status file. It must still bound and validate
   output; its source data may contain secrets and is untrusted for
   persistence until allowlisted/redacted.
2. **Storage directory under the per-user OpenJarvis root:** shared
   same-user filesystem zone. Same-user processes, malware running as the
   user, or tools with user profile access can potentially read/replace files.
   This transport is *not* an authenticated control channel and cannot prevent
   a compromised same-user process from fabricating plausible records.
3. **Status file contents:** untrusted external input from the reader's
   perspective. No field may be executed, imported, used as a path/command, or
   trusted without strict schema/identity/freshness checks.
4. **Read-only observer/CLI process:** must remain read-only, bounded,
   non-executing, non-polling, and fail-closed. It must never write, repair,
   delete, modify ACLs, or trigger inference/loading/recovery.
5. **OS/user profile security boundary:** current-user ACLs, Windows reparse
   point semantics, and no elevation. The transport never crosses into a
   privileged service or other user's profile.

### 4.2 Threat analysis and mitigations

| Threat | Example | Mitigation | Residual risk / decision |
| --- | --- | --- | --- |
| Unauthorized file modification by another user | Another local account writes a fake status file. | Store under per-user profile root from `get_config_dir()`, create directories/files with restrictive current-user ACLs; reject broad write ACLs; reader verifies ownership/containment and fails closed. | OS ACL behavior and exact validation rules must be implemented/tested on Windows 11; U-5 path confirmation. |
| Same-user process spoofing | Malware or script running as the user writes a syntactically valid fake `operational` file with allowlisted provenance. | Strict schema/limits/freshness/identity/ambiguity checks limit malformed/fake input; status is observational only and cannot invoke commands, recovery, model loads, or privilege actions. | **Cannot be fully prevented** by an unauthenticated same-user file transport. Do not claim authenticity against a compromised same-user process. This is acceptable only for observational health, never for security decisions. |
| Provenance spoofing | Record claims `openjarvis.intelligence.model_health` but came from another source, or provenance PID differs. | Required `provenance.source` allowlist tied to component, matching top-level PID, component-directory match, strict schema v1. | Same-user actor can still copy allowed strings; trust is limited to schema/consistency, not cryptographic authenticity. |
| Path traversal / escaping approved root | Malicious symlink, junction, filename, or crafted path attempts to escape status root. | Fixed `get_config_dir()/runtime_status/v1/<component>/<uuid>.json` layout, canonical UUID filenames only, containment checks, reject reparse points/symlinks/junctions, never interpret JSON fields as filesystem paths. | Platform-specific safe-open details require implementation review/tests. |
| Malicious / hostile JSON | Deep nesting, huge arrays/strings, duplicate keys, `NaN`/`Infinity`, non-UTF-8/BOM, control content, exception text injection. | 64 KiB / depth 4 / string 256 (model 160, engine 80) / list 50 / candidate cap (proposed, U-5); strict UTF-8 JSON parser with duplicate-key rejection, finite numbers, exact keys/types; redacted error summaries. | Limits remain unapproved; implementation must fail closed without allocating unbounded memory. |
| Sensitive data leakage | Supervisor `token`, raw error/exception text, prompts, transcripts, credentials, file contents written to status or echoed in errors. | Per-component details allowlists; explicitly forbid `SupervisorStatus.token` and raw errors; model details mirror only existing measured fields; redact via `observability/redaction.py`; never log raw malformed bodies. | Owner must audit any future allowlist additions; schema changes require approval. |
| Oversized/unbounded read (DoS) | Attacker places huge file or many files to slow health CLI. | Check size before read, read capped bytes; bound depth/list/strings, directory candidate cap, one-shot read only, no polling/loops/background work. | Exact caps require approval; no new benchmarks yet. |
| Interrupted/torn read observability | Reader opens while owner replaces file on Windows. | Same-directory atomic replace means final path is previous or new complete content; reader holds handle briefly and fails closed on sharing violation once. | Windows sharing/antivirus interplay must be tested; no repair/retry loop. |
| Temporary file tampering / cleanup abuse | Attacker pre-creates `.tmp-*` or owner cleanup deletes wrong file. | Readers ignore `.tmp-*`; owner cleanup limited to own component/process prefix and bounded scan; never follow reparse points; no reader deletion. | Cleanup policy approval (U-7). |
| Identity/PID confusion | PID reuse or stale file causes false ownership/health. | Fresh random UUID `instance_id` + 128-bit `session_nonce` per start, sequence reset, freshness, duplicate ambiguity -> `UNKNOWN`; PID informational only; no process-table probing. | No cryptographic process attestation; spoofing by same-user process remains residual. |
| Permission/ACL manipulation | Publisher/reader tries to broaden access, take ownership, or elevate to read/write. | No elevation, no ACL repair of existing paths, current-user restrictive ACLs, fail closed on denied/unexpected ACL. | Implementation must avoid any privileged fallback. |
| Code execution through deserialization | File content interpreted as pickle/import/command/path. | Standard strict JSON only; never `pickle`, `eval`, `exec`, dynamic import, shell, or following values as paths. | Pure parser tests required. |
| Trust-boundary violation via CLI side effects | `jarvis health` creates files/dirs, mutates model registry/engine, triggers update check, or exposes secrets. | Reader read-only; no creation/cleanup/repair; no inference/loading/GPU init/registry mutation; redaction; existing read-only tests remain. Update-check skipping is separate U-8 decision. | Update-check behavior currently still occurs; whether to change is unresolved and outside transport. |
| Routing/security-policy manipulation | Status file feeds router/scheduler or changes offload/security settings. | Status transport is observational only; no router/scheduler/cost/offload changes; measured offload constants and fast-lane policy untouched; no privilege/security policy change. | Future integration review must reject any consumer that feeds status into decisions. |
| Recovery-safety violation | Health check triggers re-arm/resume/recovery, or ordinary operation receipts become recovery attempts/deletion/TTL changes. | Mission 16 invariants enforced in reader/publisher/CLI; recovery has no publisher; no automatic actions; freshness is unrelated to memory TTL/expiry. | No durable Recovery Engine exists; future recovery source requires separate approval. |

### 4.3 Security acceptance requirements (future implementation)

- Current-user Windows ACL validation and denial of broad write access.
- Verified no-elevation behavior and no ACL repair.
- Symlink/junction/reparse/path-escape refusal.
- Strict parser fuzzing/boundary tests and redaction/no-secret-leak checks.
- Confirmation status is never used as an authenticated control channel and
  never drives privileged or recovery actions.

---

## 5. Performance and resource impact

### 5.1 Measured/verified facts (no Mission 7H.2 benchmark was run)

- **Existing test inventory (not run and not reported as passing here):**
  33 observability tests (`tests/observability/*`: snapshot 8, diagnostics 5,
  events 10, performance 5, redaction 5), 6 CLI observability tests
  (`tests/cli/test_observability_cmd.py`), 13 ModelHealth tests
  (`tests/intelligence/test_model_health.py`), and 15 wake-supervisor tests
  (`tests/speech/test_wake_supervisor.py`).
- **Existing behavior:** `health_status` and `diagnostics_status` call
  `collect_health_snapshot(...)` on demand with no Supervisor/Recovery/
  component providers. A fresh CLI process's default `ModelHealthRegistry` is
  empty, so supervisor/recovery are `UNKNOWN` and model runtime is
  `UNVERIFIED`.
- **Existing ModelHealth:** `DEFAULT_COOLDOWN_SECONDS = 120.0`; tri-state
  availability; process-local default registry; empty observations report
  unknown/no claim; `pipeline.py` and `coordinator.py` use registry
  latencies/health in request preparation/routing; `observe_outcomes` records
  real outcomes. Those paths already perform measured health work without
  persistent status.
- **Existing routing/offload:** `engine/offload.py::MEASURED_OFFLOAD` is
  `qwen3.5:2b` = 25, `qwen3.5:4b` = 0, `qwen3.5:9b` = 20. Safety-preserved
  policy is 4B default/main, 2B gated fast lane off by default, 9B
  explicit-only, concurrency/residency aware scheduling unchanged.
- **Existing event/telemetry behavior:** `EventBus.publish` calls subscribers
  synchronously in the publishing thread; `TelemetryStore` writes SQLite from
  event-bus subscription. Status publication is not allowed to add blocking
  work on this or any interactive path.
- **Existing reader behavior:** SQLite observability queries use `mode=ro`;
  missing databases are not created; tests verify unknown never healthy and
  no file creation/modification on read-only snapshot paths.
- **Existing CLI behavior:** observability commands can still pass through
  the normal update-check path (only `--research` and
  `scan --data-boundaries` skip it today). This is existing behavior, not a
  measured Mission 7H transport cost.
- **No Mission 7H.2 performance benchmark, load test, latency measurement, or
  resource profile was executed.** No new benchmark figures are claimed.

### 5.2 Architectural estimates (PROPOSED; unmeasured, require Phase 9 verification)

| Area | Expected bounded cost | Why it is not a benchmark / constraint |
| --- | --- | --- |
| Publisher serialization | One in-memory validated JSON document plus same-directory temp file write and atomic replace per approved publication event. Normal record is expected well under the proposed 64 KiB cap; actual serialization/write time is unmeasured. | Must run off the interactive request path and off synchronous model-call paths; no blocking request handling. Publication failure is non-fatal. |
| Publisher frequency | Event-driven updates; optional heartbeat cadence, if approved (U-2), is low-frequency and bounded, never triggering model loading/inference. No default frequency approved. | No continuous writing or polling. Event-only publication lets idle status become stale by design. |
| Locking/concurrency | Bounded in-process lock plus approved OS-scoped writer mutex acquisition timeout; contention leads to skip publication, not unbounded waiting. | Exact timeout/lock primitive approval and regression testing required. |
| Reader per CLI request | One bounded directory listing and at most one bounded final-file read/parse per configured component; validation bounded by file/depth/string/list caps. | Read on demand only; no background threads/timers, no polling, no telemetry aggregation in the reader. One-shot failure. |
| Memory/CPU bounds | Reader memory/parsing bounded by approved 64 KiB, depth 4, list 50, and candidate cap (all proposed/U-5). Publisher details limited similarly. | No actual RSS/CPU numbers claimed before implementation measurement. |
| Disk footprint | At most one final record per component instance plus bounded temporary/orphan files; obsolete-record retention requires policy approval (U-7). | No reader creation/cleanup; no unbounded accumulation assumed without owner retention policy. |
| Request-path/interactive impact | Architectural requirement: zero added synchronous work on streaming/model request paths; no model loads, swaps, inference, GPU init, or routing/scheduling feedback from status. | Must be proven by regression/isolation tests and profile in Phase 9; not assumed from design alone. |
| CLI end-to-end latency | Dominated by existing `collect_health_snapshot` work; added delta from bounded JSON read expected to be small but **not measured**. | Acceptance requires a before/after measurement plan without inventing thresholds. |

**Performance non-regression requirements (future tests):**

1. Existing 4B/2B/9B routing policy and measured offload constants remain
   unchanged; status code never feeds router/scheduler/admission/residency.
2. Reader/writer introduce no engine calls, model loads/swaps, inference, GPU
   initialization, or registry mutation during health/status work.
3. Publisher does not block interactive response/streaming paths; publication
   is event-driven or coalesced off those paths.
4. Reader performs one bounded read with no polling, watcher, retry loop, or
   extra persistent thread/timer, and does not create/modify files.
5. Bounded file/directory limits enforce worst-case inputs; failure paths
   return `UNKNOWN` quickly and do not crash the CLI.
6. Before/after measurements are taken only during authorized implementation;
   no numeric regression threshold is asserted by this documentation mission.

---

## 6. Mission 16 invariants and freshness-versus-TTL distinction

The status transport, observer, CLI, and any future tests must preserve:

- **No automatic re-arm.** Status publication/reading never changes
  `WakeSupervisor` armed state or calls turn/re-arm logic.
- **No automatic resume.** Readers never resume sessions, listeners, tasks, or
  model calls.
- **No automatic recovery execution.** Health checks and status reads never
  execute recovery or create recovery attempts; Recovery stays without a
  publisher/durable source today, and ordinary operation receipts/workflows
  are never classified as recovery attempts.
- **No memory TTL changes.** Status freshness is not memory expiration. A
  status file going stale does not expire, delete, summarize, or rewrite user
  memory; memory `ttl_days=0`/existing policy remains unchanged.
- **No automatic deletion or expiry.** Readers never delete/expire user data,
  status files, temporary files, or sessions. Owner cleanup of its own orphan
  temp files is limited and separate approval (U-7). Status staleness only
  affects the health observation (`UNKNOWN`).
- **No privilege escalation or security-policy change.** No elevation, ACL
  broadening, ownership change, policy rewriting, or privileged fallback.

**Freshness versus expiration:** `updated_at` and `stale_after_seconds` are
purely observation-freshness concepts. Age beyond threshold degrades only the
reader's trust in the component record. It never expires a session, memory,
model, task, lock, file credential, or recovery option. `sequence` is
diagnostic ordering only and confers no liveness/expiry guarantee.

---

## 7. Failure-mode test obligations (future implementation; none created now)

Before acceptance, authorized implementation must add tests for every row of
Section 2, including at minimum:

- crash before/after atomic replace, interrupted writes, orphan `.tmp-*`
  ignored and never deleted by readers, failed share/replace preserving prior
  final;
- concurrent thread/process writers, lock timeout skip, duplicate/multiple
  fresh records -> `UNKNOWN`;
- process restart with new UUID/nonce/sequence reset, PID reuse, stale/future
  timestamp beyond skew, clock rollback;
- malformed JSON, duplicate keys, invalid/unsupported schema versions, wrong
  component/provenance, missing/wrong fields, non-finite numbers, malformed
  UTF-8/BOM, oversized file/depth/string/list/directory cap;
- Windows current-user ACL checks, denied permissions, symlink/junction/
  reparse-point refusal, path escape, sharing violations without retry loops;
- read-only guarantee: no directories/files/temp/lock/sidecars created or
  modified by CLI/observer on success or failure; no ACL changes; no polling;
- provider exception isolation -> `UNKNOWN`, redacted error, no CLI crash;
- Supervisor source absent -> `UNKNOWN`; no token/raw-error leak; no synthetic
  global Supervisor; no re-arm;
- Recovery absent -> `UNKNOWN`/`NOT_PRESENT`; ordinary operation receipts not
  recovery attempts; no recovery execution/synthetic events;
- Model Runtime empty observations -> `UNVERIFIED`; measured status mapping
  preserved; no inference/model loading/GPU init/registry mutation during
  status observation; routing/offload/performance regression checks;
- existing observability/CLI test suites remain green when run in an
  authorized implementation phase.

**End of failure-mode analysis. No implementation, test creation, runtime
change, or transport activation is authorized by this document.**
