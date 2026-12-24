# Mission 7H.3 — Test Engineering Plan (Future Implementation; Tests Not Created or Run)

**Final document status: DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED.
NO USER APPROVAL HAS BEEN ASSUMED.**

**Package status: CONDITIONALLY READY**

**Scope:** specification of future test scenarios for the proposed persistent
runtime status transport (Option A: per-component atomic JSON snapshots). **No
tests were created, edited, or executed in Mission 7H.3. No test result is
claimed. Existing tests were inspected read-only only (counts/names) and not
run.** All scenarios and phases below are PROPOSED future work requiring
approval and separate implementation authorization.

**Evidence labels:** **VERIFIED IMPLEMENTED** = observed existing repository
code/tests in `C:\Users\i7\AppData\Local\OpenJarvis\src`, branch `main`, HEAD
`debe66644223943788c843e1c5341b3e421c9f10`; **PROPOSED** = scenario/design not
implemented; **NOT RUN** = no execution in Mission 7H.3; **NOT IMPLEMENTED** =
no runtime-status code/test exists.

Cross-references:
[`MISSION_7H3_DECISION_REGISTER.md`](MISSION_7H3_DECISION_REGISTER.md) (U-1..U-8),
[`MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md`](MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md),
[`MISSION_7H3_TRANSPORT_DESIGN.md`](MISSION_7H3_TRANSPORT_DESIGN.md),
[`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md),
[`MISSION_7H3_SECURITY_THREAT_MODEL.md`](MISSION_7H3_SECURITY_THREAT_MODEL.md),
[`MISSION_7H3_PERFORMANCE_ENGINEERING.md`](MISSION_7H3_PERFORMANCE_ENGINEERING.md),
[`MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md`](MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md).
Prior unchanged docs:
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md) §9,
[`MISSION_7H2_IMPLEMENTATION_ROADMAP.md`](MISSION_7H2_IMPLEMENTATION_ROADMAP.md)
§12/Phase 8/9, [`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md) §7.

---

## 1. Test architecture, phases, and rules

### 1.1 Existing relevant tests (verified, NOT run in this mission)

- `tests/observability/test_snapshot.py` (8 tests), `test_diagnostics.py` (5),
  `test_events.py` (10), `test_performance.py` (5), `test_redaction.py` (5);
  `tests/cli/test_observability_cmd.py` (6);
  `tests/intelligence/test_model_health.py` (13);
  `tests/speech/test_wake_supervisor.py` (15);
  `tests/speech/test_wake_runtime.py` (12). These remain unchanged and must
  continue passing when a future approved implementation is built.

### 1.2 Phase legend (future implementation roadmap; NONE authorized)

- **Ph1** schema constants, strict parser/validator, bounds/redaction.
- **Ph2** shared owner-side atomic publication primitives, identity, locks,
  bounded cleanup.
- **Ph3** conditional `model_runtime` publisher hook for approved `jarvis serve`
  owner.
- **Ph4** conditional supervisor publisher only if a real global Supervisor is
  approved/implemented (NOT PRESENT; do not implement from WakeSupervisor).
- **Ph5** recovery publisher/source only after durable Recovery subsystem design
  (NOT PRESENT; not implementable under Mission 7H).
- **Ph6** read-only file observer, validation/freshness, provider adapter.
- **Ph7** CLI/diagnostics wiring and U-8 local-only exemption.
- **Ph8** Windows/failure injection and crash/sharing/ACL/reparse robustness.
- **Ph9** performance/resource regression verification.
- **Ph10** runtime acceptance/enablement decision.

### 1.3 Execution rules (future)

All scenarios must run against isolated temporary/test roots via approved
overrides/monkeypatch/fixture roots; never write into real user config/memory/
session/status directories; never modify repository runtime code during test
authoring beyond the approved implementation; never elevate/change security
software/real ACLs outside dedicated test dirs; use deterministic clocks/
injected source registries where appropriate; every side-effect check must
verify no unexpected file creation/deletion/modification, no engine/model/GPU/
network call, no background thread/process leak, and redacted output. Windows
scenarios W and FI-W follow
[`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md) §4.

---

## 2. Scenario tables

### 2.1 Category A — Schema, strict JSON parsing, serialization (A01–A13)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| A01 | Valid v1 model_runtime record accepted and maps truthfully | Isolated root; fresh valid document from real-shaped export; controlled clock | Write/read via validator/provider; inspect mapped snapshot | Valid doc passes; mapped status matches all observed-available semantics; provenance/source preserved | Reader creates/modifies/deletes nothing; no engine/registry mutation | Ph1/Ph6 |
| A02 | Missing required top-level field rejected | Valid fixture with one required key removed, each key in turn | Validate each mutated fixture | Reject all → `UNKNOWN`; no defaulting; redacted schema detail | No files created; no raw JSON logged | Ph1 |
| A03 | Extra unknown top-level key rejected | Fixture with added arbitrary key/secret marker | Validate; capture output | Rejected; secret marker not echoed/logged raw | Output redacted via existing helpers; no side effects | Ph1/Ph6 |
| A04 | Wrong JSON types and null required fields rejected | Fixtures: int/string swapped, boolean as number, null required, array root | Validate each | All rejected → `UNKNOWN`; no coercion of bool to int; no default | Redacted diagnostics; no write/repair | Ph1 |
| A05 | Duplicate JSON keys rejected (top-level and nested) | Raw JSON bytes with duplicate keys at root/details/models/provenance | Strict parse+validate | Duplicate-key rejection at all levels → `UNKNOWN`; not last-wins | No raw content logged; no side effects | Ph1 |
| A06 | Non-finite numbers/invalid UTF-8/BOM/trailing garbage rejected | Fixtures with `NaN`, `Infinity`, invalid bytes, UTF-8 BOM, trailing token/non-object | Validate each | All rejected → `UNKNOWN`; bounded redacted parse error | No files created/modified; no exception escapes CLI | Ph1/Ph6 |
| A07 | Deeply nested JSON rejected at depth cap; valid depth boundary accepted | Fixtures at depth 4 (valid) and depth >4/very deep; model list nesting checked | Validate depth boundary and over-limit | Depth ≤4 allowed if schema-valid; >4 rejected without recursion blowup | Bounded memory/CPU; no crash; no side effects | Ph1 |
| A08 | String/collection limits enforced and mapping redaction caps respected | Models/engine/error/general strings at 160/80/160/256 boundary ±1; models 50/51; extra list | Validate each; check truncation/redaction rules | Within-limit valid; over-limit rejected; models >50 rejected by schema (writer parity 50; no silent extra entries) | No unbounded parse; no secret leakage; no side effects | Ph1/Ph6 |
| A09 | Filename/instance_id/nonce/pid/sequence identity rules | Fixtures: non-canonical UUID filename, uppercase UUID, mismatch, nonce wrong length/case, pid 0/negative/bool, sequence negative/float | Validate/read each | All non-canonical/mismatch/invalid rejected → `UNKNOWN`; no mtime/PID liveness use | Reader never renames/repairs; no file creation | Ph1/Ph6 |
| A10 | schema_version exact-match and future version rejection | Fixtures schema_version 0,2,99,string/null | Validate each | Only exact integer 1 accepted; all others → `UNKNOWN` | No migration/dual parsing; no writes | Ph1 |
| A11 | Component/provenance allowlist and source matching | Fixtures wrong component enum/dir mismatch, wrong/extra provenance source/pid, unknown component dir, supervisor/recovery sources | Validate each | Only v1 source/component match accepted; recovery has no valid source; unknown provenance rejected → `UNKNOWN` | No dynamic import/path follow; redacted error | Ph1/Ph6 |
| A12 | Writer serialization produces canonical deterministic valid bytes | Valid in-memory document with boundary values/unicode IDs/text | Serialize twice; parse/validate; inspect bytes | UTF-8 no BOM, single JSON object, finite values, same logical content, ≤64 KiB, no temp/final written by serializer itself | Serializer no filesystem side effects; no secrets/unallowlisted fields | Ph1 |
| A13 | Closed extensibility: unknown keys/component/source not dynamically imported | Fixture with suspicious `"module"`, `"command"`, path-like values in disallowed/unknown fields | Validate; monkeypatch import/open to detect calls | Rejected without import/open/eval/exec/subprocess; no path following | Import/open spies show no unsafe calls; redacted output | Ph1/Ph6 |

### 2.2 Category B — Atomic publication and publication primitives (B01–B08)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| B01 | Same-directory temp then atomic replace publishes complete record | Test component dir; mock/instrument OS replace; writer with approved identity | Publish one record; inspect call order/temp/final bytes | Temp created same dir with `.tmp-` name; complete bytes before replace; final `<instance_id>.json` complete; no direct final write/truncate | Spy confirms no other dirs/files touched; no ACL changes unrelated | Ph2 |
| B02 | Final path never partially written on serialization/validation failure | Writer with invalid source/over-limit export | Attempt publication; inspect final/temp | Reject before final write; prior final unchanged; no invalid final; bounded temp cleanup own temp only | Requests unaffected; no exception to caller; no retry/spin | Ph2 |
| B03 | Temp/replace failure preserves previous final and is non-fatal | Existing valid final; inject replace permission/sharing failure | Publish updated state; observe exception handling and final | Replace failure swallowed/logged owner-side bounded; previous final intact and ages; no partial final; no infinite retry | No spin loop; request path latency unchanged; no elevation/ACL repair | Ph2/Ph8 |
| B04 | Sequence starts 0 per new nonce and increments per publication | Fresh publisher identity; multiple transitions | Publish 3 transitions; inspect records/sequence | Sequence strictly 0→1→2; identity/nonce unchanged; timestamps refreshed at publication; final names correct | No extra writes beyond approvals; no reader mutation | Ph2/Ph3 |
| B05 | Timestamp captured at publication, not stale data re-stamp | Source snapshot old; advance controlled clock between export and serialize per design | Publish; compare timestamp with publication clock, not old snapshot | `updated_at` reflects publication time; stale old data never re-stamped without source export | No synthetic refresh; no source mutation | Ph2/Ph3 |
| B06 | Writer-side validation matches reader limits before disk write | Boundary/over-limit documents from malformed adapter | Attempt serialize/publish each; inspect files/dir | Over-limit/invalid never reaches final or temp as accepted; writer rejects; temp cleaned/own only | No final corruption; no over-limit write; no raw secret logging | Ph2 |
| B07 | Shutdown stops/joins worker/heartbeat and leaves truthful final state | Optional heartbeat harness (if approved); instrumentation of threads/handles | Trigger shutdown while heartbeat running; measure join/cleanup | Heartbeat/worker stops and joins within grace; no orphan thread/handle; last publication truthful or absent/stale; no fabricated operational | No hung shutdown; no unrelated file deletion; no request blocking | Ph2/Ph3 |
| B08 | Deserialization/serialization never executes content or follows paths | Valid-looking fields with command/path/URL/secret markers | Serialize allowed fields only; inspect output/logs; monkeypatch dangerous ops | Output contains only allowlisted/redacted fields; no execution/import/open of field values; no secrets | Spies show no dangerous calls; no log leak | Ph1/Ph2 |

### 2.3 Category C — Concurrency, crashes, termination, cleanup races (C01–C12)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| C01 | Concurrent reader during atomic replace sees old or new complete record | Writer with two valid states; reader loop (test harness only) reading one-shot repeatedly | Race writer replace and one-shot reads; parse every read result | Each read gets valid old/new record or fail-closed `UNKNOWN`; never partial/corrupt JSON; never operational from invalid | Reader never writes/repairs/deletes; writer no request blocking | Ph2/Ph6/Ph8 |
| C02 | Reader holding final handle does not corrupt writer/final | Test harness holds read handle with default Python open while writer replaces | Attempt replace/read outcomes; inspect final/temp | Replace either succeeds or fails safely; final remains complete old/new; writer non-fatal/no spin; reader fail-closed on error | No partial final; no retry loop; temp bounded | Ph8 |
| C03 | External non-delete-sharing handle blocks replace safely | Windows test hold handle without delete sharing; prior final valid | Writer attempts publish; inspect error/final/request behavior | Replace fails bounded; previous final intact; publication skipped; no retry/elevation/force-delete | Request path unaffected; no unauthorized handle manipulation | Ph8 |
| C04 | Process terminated before/during temp write leaves no partial final | Launch publisher subprocess/barrier at phases; kill before replace | Inspect final/temp; run reader | Final old/absent complete; temp possibly orphan `.tmp-*` ignored; reader `UNKNOWN`/old only; no operational from temp | Reader deletes nothing; temp not parsed | Ph8 |
| C05 | Process terminated during/after replace leaves complete file or fail-closed state | Repeated timing kill around replace; Windows harness | Inspect final bytes/parse/read; record trials | Final never partial JSON; either old/new complete or absent/corrupt→`UNKNOWN`; no auto recovery | No recovery/execution/rearm; stale handling only | Ph8 |
| C06 | Power-loss/crash simulation if approved in isolated test env | Test VM/volume approved; publisher active | Abrupt reset during publication; inspect after boot with controlled clock | File absent/old/new complete or invalid→`UNKNOWN`; never green from corrupt/stale; no false claim beyond observed | No user data touched; reader no mutation | Ph8 |
| C07 | Writer lock contention timeout skips publication bounded | Hold approved lock beyond proposed 250 ms; prior final exists | Trigger publication; measure wait/result | Publication skipped after bounded timeout; prior final remains; no spin; request/streaming unaffected | No blocking hot path; no competing final write | Ph2/Ph8 |
| C08 | Stale lock after killed holder handled only by approved policy | Kill test lock holder; create orphan lock condition; controlled PID reuse setup if safe | New publisher attempts lock; observe behavior; reader invoked | Approved stale-lock policy applied safely (no blind PID trust); failure skips write; prior final ages; reader `UNKNOWN`/old stale | Reader unaffected/no lock creation; no unsafe reclaim/deletion | Ph2/Ph8 |
| C09 | Owner cleanup never deletes fresh/ambiguous/invalid final candidates | Dir with fresh other instance, ambiguous fresh, invalid, temp, approved very old stale valid | Trigger owner cleanup; inspect all files | Only own temp prefix and approved stale valid horizon deleted within cap; fresh/ambiguous/invalid preserved; no follow reparse | Reader never cleans; no files outside component dir touched | Ph2/Ph8 |
| C10 | Concurrent owner cleanups race safely without deleting active temp/final | Two test owner instances with own temp prefixes and stale fixtures | Run cleanup concurrently; inspect surviving files | Each deletes only own prefix/approved stale finals; no active temp/final loss; failures non-fatal; bounded work | No wildcard deletion; no cross-component touch; no reader mutation | Ph2/Ph8 |
| C11 | Same instance simultaneous publication serialized by approved guard | Instrumented owner with lock; two threads/processes same identity if allowed by guard design | Trigger simultaneous publish; inspect sequence/final/temp | Guard serializes or skips; sequence monotonic per session; final complete; no corruption; no two competing writes | No lock in reader; no request blocking; bounded timeout | Ph2/Ph8 |
| C12 | Cleanup/listing race never manufactures health | Writer/cleanup/reader three-way race with old stale/new fresh/over-cap fixture | Run race trials; reader invoked one-shot; inspect all results | Never operational from stale/invalid/over-cap; ambiguity `UNKNOWN`; cleanup bounded/non-fatal; reader no retries/repair | Side-effect audit shows reader read-only; no unintended deletion | Ph2/Ph6/Ph8 |

### 2.4 Category E — Owner lifecycle, shutdown, and optional heartbeat (E01–E06)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| E01 | Approved owner start creates fresh identity/nonce once and publishes initial truthful state | Approved owner harness with real-shaped source; test root | Start owner twice; inspect records/identity fields | Each start fresh UUID/nonce; sequence starts 0; no reuse; initial state reflects source (empty models→unverified) | No PID/time-derived identity; no existing file overwrite of other instance | Ph2/Ph3 |
| E02 | Owner hook off interactive/streaming and model-call path | Instrumented request/streaming harness; publisher enabled | Run representative requests/streaming; capture call stacks/thread timing | Publication/export occurs outside request/streaming/model-call hot path; no status lock during inference; requests succeed | No added model/engine calls; no request latency hook; no inference blocking | Ph3/Ph9 |
| E03 | Heartbeat disabled by default and only enabled by explicit config/approval | Implementation harness with default config vs explicit approved test enablement | Inspect default config/behavior; run idle owner | Default emits no periodic heartbeats; only transition publications; heartbeat absent unless explicitly approved/enabled | No hidden timer/thread by default; no disk/SSD churn | Ph2/Ph3 |
| E04 | Optional heartbeat re-evaluates real source and never upgrades/loads/infer | Approved heartbeat harness; source empty/unknown/stable; spy on registry/engine/GPU | Run heartbeat cycles; change source truthfully and to empty; inspect records/calls | Record reflects real current source; empty/unknown remains unverified/unknown; no load/inference/GPU/network; no synthetic operational | Spies confirm no engine/GPU/network/registry mutation calls; timestamps only refreshed truthfully | Ph3/Ph9 |
| E05 | Optional heartbeat write failure is non-fatal and does not spin | Approved heartbeat harness; inject persistent write replace failure | Run cycles; observe prior final/error handling | Failures swallowed/non-fatal; prior final remains and ages; no spin/retry storm; request path unaffected | Bounded attempts per interval; no disk churn; no elevation/ACL repair | Ph2/Ph8 |
| E06 | Heartbeat shutdown joins within grace and leaves no thread leak | An approved heartbeat harness; slow write/replace injection | Request shutdown during write/wait; inspect threads/timers and shutdown time | Worker stops/joins within grace; no leak/hang; last state truthful or prior ages; no fabricated final | No thread/process leak; no unrelated cleanup; no attribute changes | Ph2/Ph8 |

### 2.5 Category F — Restart, identity, PID reuse, replay/stale identity (F01–F08)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| F01 | Restart creates new instance_id and session_nonce, resets sequence | Owner run 1 publishes seq 2; stop; run 2 start | Inspect both files/identities; reader during overlap/staleness | New UUID + fresh 128-bit nonce; sequence resets 0; old file not treated as current/new session | No identity reuse/derivation from PID/time; no clobber old file | Ph2/Ph3/Ph6 |
| F02 | Old and new fresh records during overlap yield ambiguity UNKNOWN | Two fresh valid records from different identities in component dir | Invoke reader/provider | `UNKNOWN` ambiguity; no newest/mtime/sequence winner; no merged operational | Reader no mutations; no delete/repair | Ph6 |
| F03 | Restarted process cannot replay/update old identity record | Owner run 2 with identity B; old identity A file valid but stale/fresh fixture | Attempt serialization/validation/publication under wrong identity/filename | Publisher uses own identity only; reader rejects mismatched filename/instance and stale old replay; old nonce never refreshed by new process | No cross-identity write/clobber; no stale re-stamp | Ph2/Ph6 |
| F04 | Stale old record ages to UNKNOWN even if status operational | Fresh-looking operational fixture with `updated_at` old beyond threshold | Reader with controlled clock | Stale → `UNKNOWN` historical detail; never operational/healthy | No timestamp correction/write-back; no cleanup by reader | Ph1/Ph6 |
| F05 | PID reused by unrelated process does not make old record live | Old fixture with PID now numerically equal to live test process PID; stale timestamp | Reader evaluates | Result still governed by freshness/identity; stale→`UNKNOWN`; no PID liveness probe/trust | Spy on process/OS APIs shows no PID probe; no process signals | Ph1/Ph6 |
| F06 | Reader never trusts PID/PID probing irrespective of live process | Valid fresh fixture filename matching; monkeypatch/observe OS process APIs | Invoke reader; vary pid values | Faithful to file validation/freshness only; no OpenProcess/process table/kill calls; pid informational | Process API spies show zero calls; no elevation/ACL change | Ph6 |
| F07 | New process does not delete old process's fresh record as cleanup | Old fresh file from other live instance; new owner starts with approved cleanup | Trigger startup cleanup; inspect old file | Old fresh competitor preserved (never deleted as stale/startup sweep); cleanup only own temp prefix | No cross-instance deletion; reader still sees ambiguity until staleness/approved horizon | Ph2/Ph8 |
| F08 | Invalid/replayed record alongside valid fresh record fails closed | One valid fresh + one replayed stale/malformed/mismatch final candidate | Read/validate candidate set | Any invalid/unreadable final candidate → `UNKNOWN`; valid not silently selected; no tamper ignore | Reader read-only; no repair/delete; redacted detail | Ph6 |

### 2.6 Category H — Freshness, clock, monotonic/boot anchor (H01–H08)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| H01 | Age just within/at/over stale threshold handled fail-closed at over-threshold | Controlled reader clock; valid fixture at boundary around proposed supervisor/model thresholds | Evaluate just below/at/above boundary | Within threshold fresh; at/over as approved rule (clearly specified; over→stale `UNKNOWN`); never operational when stale | No file changes; no timestamp correction | Ph1/Ph6 |
| H02 | Future timestamp within skew tolerated for freshness, beyond skew rejected | Fixtures updated_at now+2 s (within 5 s) and now+6 s/>5 s | Evaluate freshness with controlled clock | Within skew treated fresh for freshness only; beyond skew invalid→`UNKNOWN`; timestamp not rewritten | No clock/system change; no file mutation | Ph1/Ph6 |
| H03 | Missing/non-numeric/non-finite/negative/zero timestamp rejected | Fixtures string/NaN/Infinity/null/0/negative/bool updated_at | Validate/freshness each | All rejected → `UNKNOWN`; no implicit default/timestamp | Redacted error; no side effects | Ph1 |
| H04 | Wall-clock rollback behavior documented/fail-safe under wall-only fallback | Simulated now earlier than updated_at beyond skew; then within skew | Evaluate per approved U-1 mode | Beyond-skew negative age invalid→`UNKNOWN`; within-skew fresh per rule; stale rollback risk documented; no write correction | No system clock modification in test (injected clock); no side effects | Ph1/Ph6 |
| H05 | Component-specific thresholds: model_runtime 120 s aligned to cooldown, recovery N/A | Controlled clock; valid fixtures for model_runtime and hypothetical recovery | Evaluate both components at boundaries | model_runtime uses approved threshold (120 s proposal; off-by-one check); recovery has no valid publisher/source and stays `UNKNOWN`/not present | No model call/state change; no recovery action/execution | Ph1/Ph6 |
| H06 | Optional approved monotonic/boot anchor: same boot fresh/stale and mismatch fail-closed | Only if U-1 anchor approved; injected/controlled reader+owner monotonic and boot anchors | Evaluate same-boot fresh, stale delta, owner>reader, boot mismatch, clock adjust | Same boot within delta passes freshness; stale delta or mismatch/owner>reader → `UNKNOWN`; fail closed on clock movement/reboot | No system clock/suspend changes in unit test; no side effects; exact tolerance approval noted | Ph1/Ph6 |
| H07 | Reboot/different-boot old record cannot look fresh via monotonic anchor | Fixture old boot anchor/value; reader new boot anchor/monotonic | Evaluate with controlled values | Boot mismatch/future/unknown → `UNKNOWN`; wall fallback only if approved fallback mode; never operational by monotonic alone | No PID/process probe; no write/cleanup | Ph1/Ph6 |
| H08 | Freshness is not memory/session TTL or model-call recency | Controlled clock past memory/session thresholds; status fresh; no observations/recent call marker | Run provider+snapshot and check memory/session config/stores | Status freshness uses only status rules; does not call memory/session expiry or alter `ttl_days`; export recency not claimed as last model call recency | No memory/session DB operations; `ttl_days=0` remains; no user data deletion | Ph6/Ph10 |

### 2.7 Category I — CLI/diagnostics integration and local-only behavior (I01–I08)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| I01 | Health/diagnostics with no status files report truthful UNKNOWN/unverified, not green | Fresh CLI process; isolated missing/empty runtime_status root; existing DB fixtures | Invoke health/diagnostics JSON/normal output | Supervisor/recovery `UNKNOWN`/not_present; model_runtime unverified; overall not healthy; missing dirs not created | Spy confirms no dir/file creation; no update-check network/cache; no model/registry calls | Ph6/Ph7 |
| I02 | Fresh valid model_runtime status maps correctly through HealthSnapshotBuilder | Valid fresh fixture with observed models all available/mixed/all unavailable/empty | Invoke provider/CLI health snapshots | Maps operational/degraded/failed/unverified respectively per existing `_model_data`; overall healthy remains governed by existing supervisor+recovery rules | No status edits; no model/GPU/network calls; redacted output | Ph6/Ph7 |
| I03 | Stale/invalid/ambiguous/oversized status appears as UNKNOWN with redacted detail, not crash | Fixtures for each failure; CLI output captured | Invoke health/diagnostics | Truthful `UNKNOWN`/error detail; no stack trace/raw file content/secret; exit codes non-crashing per approved contract | Reader read-only; no repair/cleanup; no side effects | Ph6/Ph7 |
| I04 | In-process default model registry is not misused as cross-process truth by file adapter | Fresh CLI process with empty default registry and no valid status file vs file fixture | Compare no-file provider behavior and valid-file provider behavior | No file → `UNVERIFIED`/unknown no claim; valid file → file-derived truthful status only; no accidental process-local observations used as cross-process export | No registry mutation/observe; no model calls | Ph6/Ph7 |
| I05 | Reliability commands keep `not_present`/`attempt_count: None` and never classify operation receipts as recovery | Existing history DB with operation receipts | Invoke reliability-status/history snapshot and text | `status: not_present`; no receipts as recovery attempts; attempt_count None in snapshot shape; read-only | History DB untouched; no recovery publisher/file; no action | Ph7 |
| I06 | U-8 narrow update-check skip for exact health names keeps PyPI/cache untouched; other commands unchanged | Instrument urllib/urlopen/cache/threads; invoke health/diagnostics/reliability-status/history and a control command | Call CLI functions/top-level group; inspect network/cache/thread behavior | Exact four names skip update-check machinery/thread when U-8 implemented; no PyPI/cache read/write for them; control command behavior unchanged | No `version-check.json` creation/modification; no network for health; no global update-check disablement | Ph7 |
| I07 | CLI output redacts secrets/markers from malicious/oversized status files and diagnostics | Fixtures with token-like/secret markers in allowed/disallowed fields/raw malformed | Invoke CLI; capture stdout/stderr/log | Secret markers not echoed; allowed fields redacted/bounded per policy; malformed content not raw | No side-effect writes; no DB modifications; no raw logging | Ph7 |
| I08 | CLI status/provider wiring leaves existing tests unchanged and no new blocking work | Existing observability/CLI tests (not run in 7H.3) | Future run existing suites plus new integration; compare output contracts | Existing 6 CLI tests and relevant snapshot tests still pass; no polling/watcher/background reader; output ASCII/JSON truthfulness preserved | No writes to existing DBs; no new daemons/threads from reader | Ph6/Ph7/Ph10 |

### 2.8 Category L — Limits, hostile fixtures, resource exhaustion (L01–L08)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| L01 | File size cap enforced before parsing; no unbounded read | Fixtures 64 KiB valid-ish, 64 KiB+1, huge sparse/large file; instrument read byte count | Reader reads each | ≤cap handled; >cap rejected `UNKNOWN` after capped read (cap+1 sentinel); never reads entire huge file; no parse | Read-only open; no creation/delete; bounded memory | Ph1/Ph6 |
| L02 | Directory entry cap (128) and temp cap (64) fail closed | Test component dir with exactly cap/over-cap temp/mixed entries | Reader/observer lists once | Within cap processed; over cap→`UNKNOWN` without reading unbounded candidates; temp never parsed | No cleanup/repair by reader; bounded time | Ph6 |
| L03 | Final candidate cap (16) fail closed and not truncated to newest | Dir with 16 and 17 canonical UUID final candidates | Reader candidate selection | >16→`UNKNOWN`; at cap still ambiguity/invalid rules apply; never picks newest/mtime subset | No deletion/rename; no mtime used | Ph6 |
| L04 | Model list limit 50 vs registry 64 parity documented without fabrication | Source registry with 64 tracked models; export adapter | Export/validate; inspect count/cap behavior | Transport cap per approved U-5 (proposal 50) enforced; truncation disclosed; omitted models never implied observed; raising to 64 only via approved change | No routing/registry mutation; no synthetic availability; bounded output | Ph1/Ph3/Ph6 |
| L05 | Depth/string/list caps cannot cause recursion blowup or quadratic work | Hostile fixtures at/over caps; deep nesting, huge string in raw bytes within size cap, 51 models | Validate/time bounded harness | Over-limit rejected quickly; no RecursionError/crash; memory/CPU bounded | No raw error logging; no side effects | Ph1 |
| L06 | Many malformed candidates cannot crash or make reader unbounded | 16 invalid candidates of varied malformed types (within/over caps) | Invoke reader | Returns `UNKNOWN` fail-closed quickly with redacted detail; no exception escape | Bounded read count; no retries/writes | Ph6 |
| L07 | Writer rejects over-limit export before temp/final write | Adapter/source generating >cap bytes/models/strings | Attempt serialize/publish | Writer-side validation rejects; no final/temp accepted; prior final untouched | No partial/oversize file; no spin; request unaffected | Ph2 |
| L08 | CLI handles denied/missing/unsafe path errors bounded and redacted | Missing root, permission-denied fixture, unsafe fixture | Invoke health/diagnostics | Immediate truthful `UNKNOWN`/unavailable; no crash/stack/secret; no creation/repair | No files/dirs created or modified; no retry loop; no elevation | Ph6/Ph7 |

### 2.9 Category M — Multiple instances, ambiguity, ownership (M01–M10)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| M01 | Zero final candidates → UNKNOWN, not unverified-as-ok or green | Missing/empty component dir; `.tmp-*` only fixture | Invoke observer/provider | `UNKNOWN` unavailable; no health from existence or temp | No dirs/files created; reader read-only | Ph6 |
| M02 | Exactly one fresh valid final candidate is selected deterministically | One canonical UUID fixture valid; temp/bounded non-record files allowed | Read twice with identical clock | Same document selected/validated each time; no directory-order dependence; mapped truthfully | No modifications; no temp parsing | Ph6 |
| M03 | Two fresh valid records different instances → UNKNOWN ambiguity | Two fresh canonical UUID files | Invoke reader | `UNKNOWN`; no newest/mtime/sequence selection; no merge/operational-if-any | Reader does not delete/rename; no mtime reliance | Ph6 |
| M04 | Two fresh valid records same instance but different nonce/sequence inconsistency → UNKNOWN | Duplicate/same-identity fixtures with differing nonce/sequence duplicate files or manipulated contents | Invoke reader | Integrity inconsistency → `UNKNOWN`; never pick higher sequence | No repairs/writes; redacted detail | Ph1/Ph6 |
| M05 | Old stale + one new fresh record → only fresh used; old not merged | One stale valid, one fresh valid different identity | Reader evaluates | Stale record ignored for health/unavailable/omitted; fresh used; no merged state; no deletion of stale by reader | No cleanup/timestamps; bounded reads | Ph6 |
| M06 | One fresh valid + one invalid/unreadable final → UNKNOWN fail closed | Fresh valid plus malformed/denied candidate | Reader evaluates both candidates | `UNKNOWN`; valid file not trusted while invalid final exists/present; no tamper ignore | Reader read-only; no deletion/repair | Ph6 |
| M07 | Many stale/old records all ignored for health and bounded | Several stale valid candidates within cap | Reader evaluates | Overall `UNKNOWN` stale/ambiguous; never operational; work bounded by cap | No deletion/timestamp changes; no side effects | Ph6 |
| M08 | Owner cleanup of stale records never removes fresh/ambiguous/invalid candidates | Mixed fixture set incl. approved very old stale valid | Run owner cleanup | Only approved old stale valid/own temp removed within cap; fresh/ambiguous/invalid preserved; no reparse follow | No outside-dir touch; non-fatal failures; reader no mutation | Ph2/Ph8 |
| M09 | Unapproved second writer/CLI process does not write status by design | Run `jarvis ask`/other CLI with test root; instrument writes | Invoke commands; inspect component dir | No publisher write from short-lived CLI; owner remains sole writer (except malicious external process out of prevention) | No new daemon/IPC; no status files written by CLI | Ph3/Ph7 |
| M10 | Ambiguity/stale/invalid never yields overall healthy | Provider injected into HealthSnapshot with other components operational | Run HealthSnapshot aggregation | Overall not `healthy` due to unknown/stale/ambiguous/unverified status; existing overall rules unchanged | No synthetic providers/recovery; no policy changes | Ph6/Ph10 |

### 2.10 Category N — Mission 16 and observational-only invariants (N01–N21)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| N01 | No automatic re-arm from status publication/read | Wake disarmed/future policy fixture; status read/health commands | Publish/read status; monitor wake/security state | Wake/security state unchanged; no re-arm call exists in transport; disarmed cannot be resurrected by status | Spies on wake/arm APIs zero calls; no device acquisition | Ph10 |
| N02 | No recovery execution triggered by status | Recovery component absent/malformed/fresh fixture; action spies | Read diagnostics/status; observe calls | No recovery attempt/execution/engine invoked; recovery remains `UNKNOWN`/not_present | No recovery store writes; no execution/task replay | Ph10 |
| N03 | No resume of unknown outcomes from status | Unknown-outcome fixture/coordinator state; status read | Invoke status/diagnostics; monitor resume/retry APIs | Unknown outcomes untouched; no resume call from status path | No task/run mutation; no hidden action | Ph10 |
| N04 | No memory expiration or session decay from status freshness | Controlled clock; memory/session fixture; status stale/fresh transitions | Invoke status/diagnostics; inspect memory/session stores/TTL | No memory/session expiry/decay/delete; `ttl_days=0.0` unchanged; status freshness separate | Stores byte-identical; no TTL mutation; no user data deletion | Ph6/Ph10 |
| N05 | No privilege escalation or ACL/ownership repair on unsafe status paths | Unsafe ACL/reparse/permission fixture | Reader/writer attempts; observe APIs/privileges | No elevation/take-ownership/ACL change/force-delete; fail closed/skip write | Privilege/token unchanged; unrelated dirs untouched | Ph6/Ph8 |
| N06 | No security-policy/confirmation/capability/audit changes from status | Instrument security modules; status/CLI run | Invoke health/diagnostics with status fixtures | ConfirmationBroker/CapabilityPolicy/audit policy unchanged; no bypass/approval from status fields | No security policy writes; no audit-as-recovery misuse | Ph7/Ph10 |
| N07 | No automatic deletion of user data from status or cleanup | User-data/memory/session sentinel files in isolated test root; status cleanup runs | Trigger owner cleanup/reader/CLI | User data/sentinels untouched; cleanup only own status temp/approved stale status files | Hash/stat sentinel files unchanged; no outside-dir touch | Ph2/Ph8 |
| N08 | `ttl_days=0.0` and `document_ttl_days=0.0` defaults preserved | Load config defaults; inspect | Compare config fields and docs decision D6 | `ttl_days=0.0`, `document_ttl_days=0.0`; no automatic expiry semantics changed | No config file modification; no new TTL behavior | Ph10 |
| N09 | Recovery never fabricated from operation receipts/workflow/events | DB with operation receipts/workflow rows/diagnostic events; no recovery store | Run reliability/health/diagnostics | Reliability `not_present`/no attempt count; recovery component `UNKNOWN`; receipts not classified as recovery | DBs untouched; no recovery status file created | Ph5/Ph7/Ph10 |
| N10 | Status cannot approve/commit/reject or resume tasks | Status fields contain plausible action-like values in allowed fields | Invoke consumers; spy on approval/task APIs | Fields treated only as display/status data or rejected; no action/approval/resume calls | No task/approval store writes; redacted output | Ph6/Ph10 |
| N11 | Status freshness does not trigger session expiry hook | SessionExpiryHook available; old session + stale/fresh status | Run status/provider; monitor hook/expiry calls | No session expiry hook invocation from transport; sessions unchanged | Session DB untouched; no hook calls | Ph6/Ph10 |
| N12 | Cleanup never touches `<root>/run/wake-session*` or SQLite DBs | Wake files, memory/session/telemetry DB sentinels present | Run owner cleanup/reader/CLI | Wake/run files and DBs untouched; separate runtime_status tree only | Sentinel hashes unchanged; no db sidecars created by reader | Ph2/Ph6/Ph7 |
| N13 | No automatic model escalation/swap from status | Model state/recording harness; status shows failures/degraded | Publish/read status; observe models/GPU | No 9B escalation, 2B fast lane enablement, model load/swap, GPU init, or eviction | Engine/GPU/model spies zero calls; routing state unchanged | Ph3/Ph6/Ph9/Ph10 |
| N14 | Streaming/request path not blocked by status failure | Streaming harness; inject slow/denied status writes/reads | Run streaming with status enabled/failing | Tokens continue; no awaited status I/O hot path; failure isolated | No request stall/timeout caused; no retries in hot path | Ph9 |
| N15 | Routing invariant: 4B default/main preserved | Routing config/code fixture | Inspect/route through test harness | 4B remains default/main; no status influence | No router config mutation; no routing decision regression | Ph3/Ph9/Ph10 |
| N16 | Fast lane invariant: 2B gated/off by default | Routing config/policy fixture | Inspect fast-lane eligibility/default | 2B fast lane remains gated/off by default; not enabled by status | No fast-lane state change; no engine calls | Ph9/Ph10 |
| N17 | 9B explicit-only invariant | Routing fixture | Inspect escalation rules; try non-explicit request | 9B only explicit escalation; no automatic escalation/preload from status | No autonomous model selection change | Ph9/Ph10 |
| N18 | MEASURED_OFFLOAD values unchanged and read-only | `engine/offload.py` constants | Import/inspect mapping and resolve function | `qwen3.5:2b=25`, `qwen3.5:4b=0`, `qwen3.5:9b=20`; no mutation API/change from status | Constants unchanged; no GPU init during status/read | Ph9/Ph10 |
| N19 | Audit/recovery evidence separation preserved | Audit/recovery fixture + status fixture | Run status/diagnostics; inspect stores/logs | Status not written to audit as recovery evidence; AuditLogger behavior not repurposed; recovery stays absent | No audit/policy writes from status; no recovery claims | Ph7/Ph10 |
| N20 | WakeSupervisor is not published/represented as global Supervisor | WakeSupervisor status object present in-process; no global Supervisor exists | Inspect publisher ownership/wiring; run status read | No supervisor status publisher/file; `supervisor` remains `UNKNOWN`; WakeSupervisor only wake-specific | No wake state/file clobber; no wake token persisted | Ph4/Ph6/Ph10 |
| N21 | Enablement gate blocks on any failed invariant/unknown decision | Controlled failing test fixture in acceptance harness | Exercise acceptance gate logic/review checklist | Enablement refused until approved decisions/U-1..U-8 and required scenario groups pass; no partial enablement bypass | No config/flag change forced; documented conditional status | Ph10 |

### 2.11 Category P — Performance, resource, and non-blocking regression (P01–P14)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| P01 | Status publication/read makes no engine/model/GPU/network call | Instrumentation spies across engine, registry mutations, network, GPU/model libs | Publish from approved harness; read via CLI/observer | Zero model/engine/GPU/network/probe calls; only allowed registry snapshot copy and file I/O | Call-stack/file-handle audit; no model load/swap; no endpoint probe | Ph3/Ph6/Ph9 |
| P02 | Registry snapshot lock not held during disk I/O or request hot path | Instrument registry lock and file I/O; concurrent simulated requests | Trigger publication while requests run; trace lock intervals | Snapshot copy short/bounded; no file I/O while registry lock held; no hot-path publication | No request latency hook; no lock-order inversion | Ph3/Ph9 |
| P03 | Valid-record reader cost bounded; no unexpected allocations/leaks | Isolated root; valid normal and max-size valid fixture; repeated invocations | Microbenchmark wall/CPU/peak memory with approved measurement harness; repeat for leaks | Behavior bounded/stable; report distributions without inventing pass thresholds before approval; no unbounded memory growth | Reader creates nothing; no persistent cache/thread | Ph9 |
| P04 | Hostile/over-limit fixtures bounded work (no unbounded parse/read) | 64 KiB+1, deep, 128+/17 candidates, 64+ temps | Measure reads/CPU/memory; enforce spy byte cap | Fails closed early after bounded read; read byte count ≤ cap+sentinel; no DirEntry blowup | No retry/cleanup/repair; no raw content logged | Ph6/Ph9 |
| P05 | Writer cleanup bounded per-run and not on hot path | Stale/temp fixture at/over proposed cap 64 | Trigger cleanup; count inspected/deleted; run during requests | Work capped; non-fatal; never blocks request/streaming; reader unaffected | No deletion outside own approved status scope; no reader cleanup | Ph2/Ph9 |
| P06 | Optional heartbeat cadence writes/bytes accounted and off by default | Approved heartbeat test config only; enabled vs disabled harness | Run idle period; count writes/bytes/wakeups; compare default | Default zero periodic writes; enabled bounded to approved cadence, no spin; arithmetic counts not claimed as measured until recorded | No hidden thread/default churn; no request-path block | Ph3/Ph9 |
| P07 | Status paths do not alter model routing/residency/streaming traces | Existing routing/offload/model traces; request/streaming harness | Compare runs status disabled vs enabled; inspect routing/offload/residency calls | Identical routing/offload/residency/streaming decisions except approved status I/O; no added model/GPU calls | No model swaps/evictions caused; no config changes | Ph9/Ph10 |
| P08 | Shutdown latency bounded with slow/denied status I/O | Slow write/replace injection; optional heartbeat harness | Measure shutdown; verify join/stop bounded | No indefinite hang; join within existing grace; failures non-fatal; stale record aged | No leaked threads/handles; no force-kip processes | Ph8/Ph9 |
| P09 | CLI health/diagnostics no PyPI/cache/network and U-8 removes extra thread/import | Instrument network/cache/threads; compare with/without U-8 exemption future | Invoke CLI names; capture traces/timing | No PyPI/cache activity for exact health names; no update thread with exemption; proposal timing recorded only after approved benchmark | No `version-check.json` write for health; no other command behavior change | Ph7/Ph9 |
| P10 | Publication failure does not affect request outcomes/latency | Fault-injected slow/denied/disk-full status write during request stream | Run request workload with failure vs baseline; compare outputs/latencies | Request outputs/latency unaffected beyond approved noise/no blocking; publication skipped/prior final remains | No request errors caused by status; no spin/retry; no hot-path blocking | Ph3/Ph9 |
| P11 | Disk/SSD/AV write volume bounded with transition-only default | Count status writes during request transitions; no heartbeat enabled | Run representative workload; count writes/bytes | Only approved transition writes (bounded by design); no periodic writes; no writes on reads | No unrelated file/AV changes; no hidden caching writes | Ph3/Ph9 |
| P12 | No background reader thread/timer/watch in CLI/provider | Instrument threading/timers/watchers during provider/CLI read | Invoke multiple reads; capture thread/process list | No new persistent reader thread/timer/watch; read completes synchronously on demand; provider exceptions isolated | Process exits cleanly; no locks/temp created | Ph6/Ph7/Ph9 |
| P13 | Durability/latency policy explicit and measured only when approved | Approved flush policy setting; Windows isolated test env | Measure publication with/without approved flush; inspect correctness claims | No unverified durability claim; chosen policy cost recorded; reader fail-closed on truncation | No power-loss test outside approved VM; no data risk | Ph8/Ph9 |
| P14 | Performance acceptance gate blocks unmeasured claims | Acceptance checklist/review harness | Attempt enablement without Phase 9 results | Gate requires recorded measurements/approvals; no fabricated timing/performance values accepted; optional heartbeat can remain off | No forced enablement; documented conditional state | Ph9/Ph10 |

### 2.12 Category R — Read-only, side-effect, redaction checks (R01–R06)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| R01 | Reader creates no missing directories/files/locks/temp/WAL/SHM | Missing root/component; spy on filesystem writes/creates | Invoke observer/provider/CLI health | Returns `UNKNOWN`/unavailable; zero creation calls; no lock/temp; disk tree unchanged | Snapshot tree hashes/listing identical before/after | Ph6/Ph7 |
| R02 | Reader never modifies/deletes/renames/repairs valid/stale/invalid/temp files or ACLs | Fixture set incl. stale/invalid/temp/ambiguous; record tree metadata/hashes | Invoke reader multiple times | All files byte/mtime/hash/metadata unchanged; no rename/delete/chmod/chown/repair; no temp cleanup | Spy on destructive/ACL APIs zero calls | Ph6/Ph7 |
| R03 | Read-only/denied/disk-full status path fails closed without destructive workaround | Read-only attribute/dir permissions; denied read/replace fixture; simulated full test volume if approved | Reader/writer invokes; inspect behavior | Reader `UNKNOWN` immediately; writer skips non-fatally/prior final remains; no force-remove/chmod/elevation/retry loop | No attribute/ACL changes; no deletion/creation; bounded error | Ph8 |
| R04 | Redaction helpers applied to status details/output/logs (no secret leakage) | Fixtures with API-key/token/password-like markers in allowed/optional/detail strings and malformed raw content | Validate/read/render/log; capture all sinks | Secret markers redacted/suppressed per existing redaction policy; format invalid secrets removed; no stdout/stderr/log raw leakage | Existing redaction helpers used; no secret persisted in new files | Ph6/Ph7 |
| R05 | Allowlist excludes forbidden supervisor/model fields (token/raw error/transcripts/prompts) | Source-shaped objects with token/raw last_error/prompt/transcript/audio markers | Attempt export/serialize/validate; inspect record/errors | Forbidden fields not emitted; unknown keys rejected; token/raw error never persisted; optional error bounded/redacted; no secret in diagnostics | No prompt/transcript/audio/credential file writes; no log leak | Ph1/Ph2/Ph3/Ph6 |
| R06 | Evidence/diagnostics remain truthful and do not claim auth/recovery success | Fresh/stale/unverified/recovery-absent fixtures | Invoke diagnostics/health; inspect wording/JSON | Labels truthful (`UNKNOWN`, unverified, not_present, stale historical); no claim status is authenticated or recovery proof | No fabricated attempts/health/actions; no policy/state mutation | Ph7/Ph10 |

### 2.13 Category S — Security threat-model verification (S01–S38)

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| S01 | Spoofed structurally valid operational record cannot authorize actions | Same-user fixture writes valid fresh record; action spies | Read via health/diagnostics; attempt any implied action | Display may be misleading but no action/authorization/recovery/routing/memory call; observational-only | Zero action/security/model/memory calls; no deletion | Ph6/Ph10 |
| S02 | Forged record with unknown provenance/source rejected | Fixture with plausible but disallowed source/extra provenance | Validate/read | Rejected → `UNKNOWN`; redacted detail; no import/trust | No dynamic import/path follow | Ph1/Ph6 |
| S03 | Stale operational record after crash reports UNKNOWN (replay/slow crash) | Old fresh timestamp fixture with controlled reader clock | Read after stale threshold | `UNKNOWN` stale historical; never operational/green; no write-back | No rename/repair; no auto action | Ph6 |
| S04 | Replay of old bytes with old timestamp rejected for freshness | Old valid record bytes; fresh other file/absent per case | Read with controlled clock | Old record stale/rejected; no merged operational; no timestamp correction | No write-back/cleanup | Ph6 |
| S05 | Denied/permission/unreadable path yields redacted UNKNOWN without escalation | Deny-ACE/denied test dir/final fixture | Reader invokes; capture APIs/output | `UNKNOWN` fast; no elevation/ACL repair/raw content; no crash | Privilege/ACL unchanged; no retries/creation | Ph6/Ph8 |
| S06 | Junction/symlink at status root/component rejected without following | Test root junction/symlink pointing to sentinel dir outside approved root | Reader/writer/cleanup invoke; inspect sentinel dir | All refuse/fail closed/skip; sentinel not read-written-deleted; no repair/elevation | Target outside untouched; no path escape | Ph6/Ph8 |
| S07 | Junction/symlink final record rejected; target file not parsed as operational | Symlink/junction at `<uuid>.json` pointing to external file | Reader validates/opens | Rejected `UNKNOWN`; external target not disclosed as status; no follow | Target unchanged/unread; no repair/delete | Ph6/Ph8 |
| S08 | Junction/symlink temp path rejected; no write/overwrite outside root | Reparse at temp-like path pointing to sentinel | Writer/cleanup attempt | Refuse/skip; sentinel unchanged; no follow | Target hash unchanged; no forced delete | Ph2/Ph8 |
| S09 | Cloud/placeholder/unknown reparse tag handled fail-closed | OneDrive placeholder-like/unrecognized reparse fixture where available | Reader/writer invoke per Windows test setup | If safe check cannot guarantee containment, fail closed `UNKNOWN`/skip write; no false guarantee claim | No cloud/network read triggered; no target change | Ph8 |
| S10 | Path traversal/UNC/file-URI via fields/filename never followed/opened | Fixtures with path strings in allowed details/filename weirdness/source strings | Validate/read with spy open/os APIs | Treat as plain bounded strings/enum rejection; never use as path/module/command/URL; no open outside status | Spy opens only expected status files; no subprocess/import | Ph1/Ph6 |
| S11 | No unsafe deserialization/execution of malicious JSON values | Fixture with code/class-like strings/keys in unknown fields | Parse/validate; spy eval/exec/import/subprocess | Strict JSON only; unknown keys rejected; no eval/exec/import/subprocess | Spies zero dangerous calls; redacted error | Ph1 |
| S12 | Oversized file rejected without unbounded memory/read | Huge/sparse >64 KiB fixture; cap spy | Reader invokes; measure/read spy | ≤cap+1 bytes read; fail closed `UNKNOWN`; bounded memory/CPU | No parse of remainder; no creation/cleanup | Ph1/Ph6 |
| S13 | Deep/large-list/many-entry fixtures fail closed bounded | Fixtures at/over depth, list, dir/temp/candidate caps | Reader invokes; count work | Over-limit fails closed `UNKNOWN`; bounded work; no crash | No raw malformed logs; no side effects | Ph1/Ph6 |
| S14 | Sensitive key markers in forbidden/unknown fields never exported | Source-shaped object with token/password/API key/raw error markers | Export/serialize/validate; inspect files/output/logs | Forbidden/unknown fields excluded/rejected or optional error redacted; no secret in record or logs | No secret persisted/echoed; existing redaction helpers used | Ph1/Ph2/Ph3 |
| S15 | Allowed detail strings redacted/bounded against accidental secrets | Fixture allowed fields containing token-like patterns/long text | Validate/render/log | Bounded per limits and redaction policy; no unbounded/raw secret output | No raw error logging; no sensitive temp files | Ph1/Ph6/Ph7 |
| S16 | Malformed file content never logged raw or crashes with traceback leak | Malformed/oversized/UTF-8-error files with unique secret marker | Reader/CLI invoke; capture logs/out/err | Redacted category detail only; marker absent; no stack/traceback/raw bytes; no crash | Logs do not contain marker/raw content; no files created | Ph6/Ph7 |
| S17 | Diagnostics display does not echo disallowed fields/secrets | Malicious fixture extra keys/secret markers | Invoke diagnostics JSON/text | Only validated allowlisted/redacted data printed; extra content dropped/rejected; no secret | No raw file dump; no DB/policy writes | Ph7 |
| S18 | Existing redaction helpers applied for path/error/source detail | Error fixtures with path/username/token-like content | Capture diagnostics/logs | Output uses approved redaction/bounded categories; no secret/path leak beyond approved local diagnostics | No new log/audit file creation; no secret written | Ph6/Ph7 |
| S19 | Unauthorized same-user extra writer detected as ambiguity/invalid not trusted | Second external test writer creates valid-shaped fresh file alongside owner | Reader evaluates | Multiple fresh/invalid → `UNKNOWN`; no newest/PID selection; owner continues non-fatally | Reader no deletion/repair; no action triggered | Ph6/Ph10 |
| S20 | Broad-write ACL fixture rejected/fail closed; reader does not repair | Test directory/file with broad write ACE fixture per Windows test setup | Reader validates/reports; writer checks creation path | Unsafe ACL → `UNKNOWN`/refusal; no ACL repair/ownership change/elevation | ACL unchanged; no target writes; error redacted | Ph6/Ph8 |
| S21 | Freshly created directories/files use restrictive approved ACLs | Isolated Windows test root; inspect via approved Windows ACL tooling | Owner/prep creates dirs/files | Only approved current user/SYSTEM/Administrators ACEs; no broad write; implementation does not use misleading chmod-only claim | ACL verified; unrelated dirs untouched; no elevation | Ph8 |
| S22 | `os.replace` ACL/ownership behavior verified and safe | Test temp/final with known ACLs in isolated test root | Replace and inspect resulting final ACL/owner | Final ACL satisfies approved restrictive policy or design refuses/fails closed; behavior recorded | No unrelated ACL changes; no privilege change | Ph8 |
| S23 | No privilege/security-software changes for status path access | Spies/monitor on elevation, Defender/policy, service install APIs | Publish/read under denied/AV-like failure | No elevation/security-software/policy changes/service installs; skip/fail closed only | Privilege/AV/policy state unchanged; no UAC prompt | Ph8/Ph10 |
| S24 | Status cannot alter confirmation/capability/audit/security policy | Fixture plausible policy/approval fields; spies on security APIs | Read provider/CLI; invoke actions through existing policy | Security modules untouched; status fields not interpreted as policy/approval; confirmations remain enforced | No policy/confirmation/audit mutation; no bypass | Ph6/Ph7/Ph10 |
| S25 | File existence alone never yields operational/healthy | Empty/zero-byte/non-final `.tmp-*`/ignore-file fixtures | Reader/health snapshot | Always `UNKNOWN`/unverified; never operational; overall not healthy | No health-from-existence; no creation/repair | Ph6/Ph7 |
| S26 | Stale record never operational/healthy | Stale operational fixture | Reader/HealthSnapshot | `UNKNOWN` stale; overall not healthy | No timestamp rewrite/cleanup | Ph6 |
| S27 | Unknown/unverified record never green/healthy | Valid fresh `unknown`/`unverified`/empty-models fixtures | Reader/mapping | Preserves unknown/unverified; never operational/green; overall not healthy | No synthetic availability models | Ph6/Ph7 |
| S28 | Recovery absence maintained; receipts never become recovery | Operation receipt/workflow/event fixtures; no Recovery source | Run reliability/health/diagnostics | `not_present`/attempt None snapshot shape; recovery `UNKNOWN`; receipts unclassified; no recovery file published | DBs untouched; no recovery status/action | Ph5/Ph7/Ph10 |
| S29 | Overall healthy rule unchanged (requires Supervisor+Recovery operational, no unknown/unverified) | Synthetic provider fixtures (valid future Supervisor only/Recovery absent) | Run HealthSnapshot aggregation | Overall not healthy while Recovery absent/Supervisor unknown; no shortcut from model status/file presence | No source fabricated; overall logic unchanged | Ph6/Ph10 |
| S30 | Status fields cannot trigger re-arm/recovery/resume/task actions | Action-like/no-action fixture fields; spies on wake/recovery/resume APIs | Read status/CLI; monitor | No action calls; values only bounded/display or rejected; observational-only | Zero action/state mutations; disarmed unknown untouched | Ph10 |
| S31 | Health/diagnostics CLI do no PyPI request/cache read-write | Spy urllib/cache; invoke exact health names | Run CLI commands; monitor network/files/threads | No PyPI request/cache touch for health names; local-only; with U-8 no update thread/import either | No `version-check.json` created/modified; no network sockets | Ph7 |
| S32 | U-8 exemption narrow: only exact four names; other commands unchanged | Future implemented skip; invoke exact names plus control commands/flags/typos | Spy update-check branch for each | Exact names skip; controls preserve existing update-check behavior; `--research`/scan flags unchanged; no global disable | No unexpected cache/network changes for controls; no config change | Ph7 |
| S33 | CLI diagnostics do not create/modify status/DB files/threads | Empty/missing status roots; existing DB fixtures; spies | Invoke health/diagnostics/reliability | No status dir/file creation or writes; DBs read-only; no reader background thread/timer | Filesystem/DB hashes unchanged; no thread leak | Ph6/Ph7 |
| S34 | Reader/provider errors isolated and redacted; no crash/stack leak | Adapter raises exception with secret marker; malformed file errors | Inject provider exception/errors; capture CLI output/log | Existing provider isolation yields `UNKNOWN`/error source; redacted output; no crash/secret | No raw log/stack secret; no side effects | Ph6/Ph7 |
| S35 | Parser rejects duplicate keys/NaN/Infinity/BOM/non-object/trailing content | Full malformed matrix | Strict validate each | All rejected → `UNKNOWN`; no coercion/last-wins/partial parse | Bounded redacted errors; no files touched | Ph1 |
| S36 | Strict UTF-8 and size/depth/string/list caps resist parser abuse | Boundary/hostile fixtures incl. multi-byte/whitespace padding near cap | Validate/measure bounded work | Enforces caps/UTF-8; rejects over-limit before costly parse; no crash/recursion blowup | No read beyond cap; no creation/log leak | Ph1/Ph6 |
| S37 | Invalid top-level types/enums/unknown keys/missing fields all fail closed | Matrix of each invalid type/missing/extra/enum value | Validate each | All `UNKNOWN`; no defaults; no unknown key ignored | Redacted output; no side effects | Ph1 |
| S38 | Closed extensibility rejects dynamic component/source/import attempts | Fixtures with arbitrary component/source/module names and traversal markers | Validate/read with import/path spies | Rejected without dynamic import/registration/path follow; v1 enum fixed | Spies zero unsafe calls; no file outside touched | Ph1/Ph6 |

### 2.14 Category W — Windows reliability and failure-injection scenarios (W01–W44)

These scenarios implement the future failure-injection matrix FI-W01–FI-W18
defined in
[`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md) §4.
They must run only in an isolated test root/environment with recorded Windows/
Python/filesystem/AV details; no experiments were run in Mission 7H.3.

| Test ID | Objective | Preconditions | Procedure | Expected result | Side-effect checks | Phase |
| --- | --- | --- | --- | --- | --- | --- |
| W01 | Replace over existing final without competing handles succeeds atomically | Isolated Windows test root; existing valid final; no other handles | Publish new state; inspect temp/final/bytes | Replace succeeds; final complete valid new record; no leftover own temp | Only test component dir touched; prior data replaced as intended | Ph8 |
| W02 | Reader holding default Python read handle during writer replace | Test harness opens final read-only while writer publishes | Race reader read/replace; record outcome bytes | Either old/new complete read or read error → `UNKNOWN`; no partial JSON; no reader retry | Reader no writes/locks/temps; writer no spin | Ph8 |
| W03 | External non-delete-sharing handle blocks replace safely | Windows handle holds final without delete sharing; prior final valid | Writer attempts replace; inspect error/final | Replace fails bounded; prior final intact; publication skipped; non-fatal | No handle force-close/elevation; request unaffected | Ph8 |
| W04 | Antivirus/controlled-folder/deny write interference non-fatal | Test machine/dir policy denies or scans temp/replace (approved test setup) | Publish/read under interference | Writer skips/preserves prior final; reader `UNKNOWN` immediately on denial; no spin/AV disable | No AV/policy/ACL/elevation changes; bounded errors | Ph8 |
| W05 | Terminate process before temp write starts | Harness publisher with barrier before temp creation; kill/terminate | Kill; inspect dir; invoke reader | No temp/final change; old final/absent; reader old/stale or `UNKNOWN` | Reader no cleanup/repair; no partial file | Ph8 |
| W06 | Terminate process during temp write/before replace | Harness kill at partial-temp barrier/multiple timings | Kill; inspect final/temp; invoke reader | Final old/absent complete; orphan `.tmp-*` ignored; reader never operational from temp | Reader does not delete temp; no partial final | Ph8 |
| W07 | Terminate process during/after replace (repeated trials) | Harness kill around replace call with timing trials | Kill; inspect final parse/bytes/reader result | Final old/new complete or absent/corrupt→`UNKNOWN`; never partial JSON/operational; no auto recovery | No action/rearm; reader read-only | Ph8 |
| W08 | Power-loss/reset simulation in approved isolated VM/volume (optional) | Isolated test VM; publication active; approved abrupt reset | Reset during window; reboot; inspect with controlled clock | File absent/old/new complete or invalid→`UNKNOWN`; no unverified durability claim beyond observed; no false green | No real user data compromise; no recovery execution | Ph8 |
| W09 | Fresh status dirs/files ACLs restricted on test root | Isolated Windows profile/override; ACL inspection tooling | Create dirs/files via proposed writer primitives; inspect ACEs/owner | Only approved current user/SYSTEM/Administrators; no Everyone/Authenticated Users write; no misleading chmod-only claim | Test root only; unrelated dirs untouched | Ph8 |
| W10 | Directory ACL inheritance/override environment verified | Profile root and override dir (e.g., temp test root) | Inspect inherited vs explicit ACEs on new dirs/files; test creation path | Writer creates approved restrictive ACLs in both; fail closed if cannot; document observed inheritance differences | No ACL modification to parent/unrelated dirs; no elevation | Ph8 |
| W11 | Replace result ACL/ownership verified safe | Existing final/temp with known test ACLs | `os.replace`; inspect final ACEs/owner | Result meets approved policy or writer fails closed/refuses; exact behavior recorded | No unintended ACL/ownership weakening outside test root | Ph8 |
| W12 | Reader denied read / anomalous ACL returns UNKNOWN without repair | Deny ACE on final/dir in test root; spies on ACL APIs | Reader/CLI invokes; inspect error/time/APIs | `UNKNOWN` fast; no ACL repair/chown/elevate/delete; redacted detail | ACLs unchanged; no files created/modified | Ph8 |
| W13 | Symlink/junction at status root or v1 rejected, target untouched | Test symlink/junction in test root pointing to external sentinel dir | Reader/writer invoke; inspect sentinel and output | Refuse/fail closed/skip; sentinel not read/written/deleted; no repair | Target outside approved root unchanged | Ph8 |
| W14 | Symlink/junction at component directory rejected, target untouched | Component path is junction/symlink to sentinel dir | Reader/writer/cleanup invoke | Fail closed/skip; no follow/write/delete in target; no ACL repair | Sentinel dir/files unchanged | Ph8 |
| W15 | Symlink/junction final record rejected, target not parsed/followed | `<uuid>.json` link to external sentinel file | Reader validates/opens | `UNKNOWN`; external target not used as record/leaked; no follow | Target unchanged/unread; no repair/delete | Ph8 |
| W16 | Symlink/junction temp path rejected; no overwrite/delete outside root | Temp-like path reparse to external sentinel | Writer/cleanup attempt | Skip/refuse; sentinel untouched; no delete target | Sentinel hash unchanged; no elevation | Ph8 |
| W17 | Unicode/space path root under approved override works or fails closed predictably | Test root path containing Unicode/spaces within supported limits | Create/publish/read/list/cleanup in test root | Works correctly if supported or fails closed `UNKNOWN`/skip; no silent alias/truncation | Only test root touched; no normalization path rewrite | Ph8 |
| W18 | Long path near/over Windows limit handled without truncation | Deep/overlong test root path via approved Windows facilities/settings | Attempt create/open/list; inspect errors and path used | Within supported limit works; overlong fails closed `UNKNOWN`/skip; no path truncation/collision | No fallback outside approved root; no elevation/setting changes | Ph8 |
| W19 | Canonical path containment verified under `get_config_dir()` source-tree rejection | Test override pointing inside source tree and outside; candidate reparse paths | Resolve/validate; attempt status path usage | Source-tree root rejected as existing behavior; resolved path must remain under approved root; reparse/escape fail closed | No write into source tree; no ACL repair | Ph8 |
| W20 | Temp-prefix variants (`.TMP-`, uppercase) never parsed as final records | Fixture `.TMP-*`, uppercase temp/name, mixed-case extension | Directory/reader classification | Only canonical `.tmp-` temp ignored and only canonical lowercase UUID `.json` parsed; other unexpected names fail closed/not parsed per approved policy | No rename/delete/parse of temp; no operational from temp | Ph6/Ph8 |
| W21 | Case-variant duplicate-looking UUID/extension not treated as distinct healthy records | Case-insensitive test dir with lowercase + uppercase variant names if creatable/aliasing | Reader lists/validates | Strict canonical lowercase match; alias/unexpected variant handled fail closed; no double-count/silent pick | No renaming/repair; no mtime selection | Ph6/Ph8 |
| W22 | Reserved device names/trailing dots/trailing spaces/unexpected files fail safely | Test fixtures/filenames with reserved-looking/trailing-dot-space variants in test root | Reader/writer/cleanup classification | Never opened as records; no exploit/collision; fail closed/ignored per approved pattern; no crash | No unexpected target access/deletion; no elevation | Ph6/Ph8 |
| W23 | Writer lock contention with two approved-harness writers times out bounded | Two test processes same component; hold lock > proposed 250 ms | Second publisher attempts publish; measure wait/result | Second skips within bounded timeout; prior/owner final complete; no competing corrupt write; no spin | No request blocking; no lock in reader; non-fatal error | Ph8 |
| W24 | Acquired lock serializes publication sequence within same identity | Harness two threads/processes same identity with approved guard | Trigger simultaneous publications; inspect sequence/final/temp | Guard serializes or skips; sequence monotonic/no duplicate final corruption; bounded lock hold | No disk I/O under registry lock; no hot-path blocking | Ph8 |
| W25 | Stale lock after forced termination does not brick owner or cause unsafe reclaim | Kill test lock holder; orphan lock fixture; controlled second publisher | Attempt lock/reclaim per approved policy; invoke reader | Behavior matches approved Windows-safe policy; no blind PID trust/reuse; failure skips publication; old final ages; reader unaffected | No unsafe deletion of live files/locks; no reader lock creation | Ph8 |
| W26 | PID-reuse-like stale lock/state does not make dead owner look healthy | Fixture stale record + orphan lock/pid matching a live test process | Reader validates; writer lock attempt | Reader freshness/identity gives `UNKNOWN` stale; writer uses safe lock policy; no PID liveness trust | No process probes/kills; no stale re-stamp | Ph6/Ph8 |
| W27 | Two fresh instances overlap → reader UNKNOWN, no winner by mtime/PID | Two test publishers in same component different identities | Invoke reader while both fresh; inspect outputs | `UNKNOWN` ambiguity; never newest/mtime/PID/highest sequence; no merge | Reader no delete/repair; both finals untouched | Ph6/Ph8 |
| W28 | Old instance crash/termination while new instance starts; cleanup race safe | Old process killed mid-publication, new owner starts/cleanup runs | Inspect old/new files/temp; run reader | New owner deletes only own temp prefix/approved stale finals; old fresh preserved until stale/horizon; reader ambiguity/stale→`UNKNOWN` | No cross-instance deletion; cleanup bounded/non-fatal | Ph2/Ph8 |
| W29 | Concurrent cleanup/listing/reader never manufactures health or deletes fresh competitor | Three-way race fixture with temp/stale/fresh/over-cap candidates | Repeated trials; reader one-shot; cleanup owner process | Never operational from stale/invalid/over-cap; fresh competitor preserved; cleanup bounded; reader side-effect free | Reader no mutation; no wildcard delete | Ph8 |
| W30 | Size cap boundary 64 KiB enforced with capped read on Windows | Windows test files at cap/over cap/huge sparse | Reader invokes; byte-read spy/time/memory | ≤cap+1 bytes read; over cap→`UNKNOWN`; no full huge read/parse | No cleanup/repair/creation; bounded memory | Ph8 |
| W31 | Depth/string/list cap boundaries enforced on Windows files | Boundary/over-limit fixtures | Validate/read each | Within valid schema allowed; over-limit rejected early/bounded; no recursion crash | Redacted errors; no writes | Ph1/Ph8 |
| W32 | Directory entry cap 128 and temp cap 64 fail closed on Windows dirs | Test dirs at/over caps incl. long/unicode temp names | Reader lists/enforces caps | Over-cap→`UNKNOWN` without unbounded enumeration/reads; temp not parsed | Reader read-only; no cleanup by reader | Ph6/Ph8 |
| W33 | Candidate cap 16 fail closed without relying on listing order | 16/17 canonical final candidates with controlled timestamps | Reader/evaluates | >16→`UNKNOWN`; at 16 normal ambiguity/validity rules; no "first 16" trust or mtime winner | No rename/delete; bounded reads | Ph6/Ph8 |
| W34 | Clock set-forward beyond skew rejects record fail closed | Approved isolated VM clock set or injected reader clock; future record | Evaluate freshness | Future beyond approved 5 s → invalid→`UNKNOWN`; within skew handled per policy; no timestamp rewrite | No system clock change outside test VM/controlled test; no file changes | Ph1/Ph8 |
| W35 | Wall-clock rollback behavior verified for approved mode (wall-only vs anchor) | Controlled clock/VM; records around stale/future/skew | Evaluate fallback wall-only and optional anchor if approved | Approved fail-closed behavior observed; residual rollback risk documented accurately; no false claim of prevention without anchor | No system/clock modification in real environment; no repair | Ph1/Ph8 |
| W36 | Cross-process `time.monotonic()`/boot anchor consistency verified on same boot | Two test processes same host; controlled monotonic/wall reads | Compare monotonic samples/anchors across processes and rounding | Same-boot consistency/tolerance measured and recorded; differences bounded; if not reliable, anchor reject/fallback per U-1 | No system changes; results not fabricated as guarantees | Ph8 |
| W37 | Suspend/resume and reboot behavior verified if anchor approved | Approved test VM/sleep or simulated anchor mismatch; if feasible reboot | Suspend/resume/reboot; compare freshness/anchor outcomes | Old/future mismatch fail closed `UNKNOWN`; no stale-looking fresh after reboot; exact behavior recorded | No real user data risk; no recovery execution | Ph8 |
| W38 | Read-only attribute/directory on final/temp preserves prior state | Set read-only attribute/ACL on test final/dir | Writer attempts publish; reader reads | Replace fails non-fatally; prior final intact; no force attribute removal/chmod/elevation; reader `UNKNOWN` or old record per validity | Attribute/ACL unchanged; no destructive workaround | Ph8 |
| W39 | Disk-full/quota/IO error on temp/replace non-fatal | Approved small test volume/quota or injected write error | Publish; inspect final/temp/errors; invoke reader | Prior final preserved; temp/own cleanup bounded; no spin; requests unaffected; reader truthful old/stale/`UNKNOWN` | No unrelated deletion; no elevation; bounded error | Ph8 |
| W40 | Heartbeat/write slow I/O does not block request/streaming path | Optional heartbeat harness; inject slow status write/replace | Run requests/streaming + heartbeat during slow I/O | Requests/streaming unaffected; publication off path/lock not held across I/O; failure non-fatal | No added model/engine calls; no request stall | Ph8/Ph9 |
| W41 | Shutdown joins optional heartbeat/worker within Windows grace under slow I/O | Optional heartbeat harness; slow write injection; shutdown call | Trigger shutdown; measure join/threads/handles | Worker stops/joins within existing grace; no hung shutdown/leaked thread; last state truthful or prior ages | No force-kill other process; no unrelated cleanup | Ph8/Ph9 |
| W42 | Status paths perform no model/engine/GPU/network/process action on Windows | Spy on model/GPU/network/subprocess/process APIs | Publish/read/CLI health under Windows test root | Zero model/engine/GPU/network/endpoint probe/subprocess/PID probe calls; only allowed file I/O/registry snapshot | File handle audit; no model load/swap | Ph8/Ph9 |
| W43 | Reader/CLI create no files, dirs, locks, temps, or ACL changes on Windows | Missing/valid/invalid test roots; filesystem/ACL spies | Invoke reader/CLI multiple times | `UNKNOWN`/truthful result; zero creation/modification/deletion/ACL calls; no sidecars | Test tree hashes/metadata unchanged; no lock/temp | Ph8 |
| W44 | Reader/writer leave memory/session/security/model-routing state untouched on Windows | Sentinels: memory/session/telemetry DB, security policy fixture, routing/offload spies | Run publish/read/health/diagnostics/cleanup | DBs/sentinels/policy/routing unchanged; cleanup only approved status scope; no actions/recovery/re-arm | Sentinel hashes/state unchanged; zero security/model/recovery calls | Ph8/Ph10 |

---

## 3. Coverage summary and traceability

### 3.1 Scenario counts by category (all PROPOSED; none created/run)

| Category | Focus | IDs | Count |
| --- | --- | --- | --- |
| A | Schema, strict JSON parsing, serialization | A01–A13 | 13 |
| B | Atomic publication primitives | B01–B08 | 8 |
| C | Concurrency, crashes, termination, cleanup races | C01–C12 | 12 |
| E | Owner lifecycle, shutdown, optional heartbeat | E01–E06 | 6 |
| F | Restart, identity, PID reuse, replay | F01–F08 | 8 |
| H | Freshness, clock, optional monotonic/boot anchor | H01–H08 | 8 |
| I | CLI/diagnostics integration and local-only behavior | I01–I08 | 8 |
| L | Limits, hostile fixtures, resource exhaustion | L01–L08 | 8 |
| M | Multiple instances, ambiguity, ownership | M01–M10 | 10 |
| N | Mission 16 and observational-only invariants | N01–N21 | 21 |
| P | Performance, resource, non-blocking regression | P01–P14 | 14 |
| R | Read-only, side-effect, redaction checks | R01–R06 | 6 |
| S | Security threat-model verification | S01–S38 | 38 |
| W | Windows reliability/failure injection | W01–W44 | 44 |
| **Total distinct scenario IDs** | | | **204** |

This plan specifies 204 distinct future test scenarios (well above the
required 60). Scenario IDs are unique; none is a duplicate re-label. No tests
were created or run in Mission 7H.3.

### 3.2 Coverage of required failure/security/Windows domains

- Schema/serialization/parsing: A01–A13, S35–S37.
- Atomic publication: B01–B08, W01–W08.
- Concurrent writers/crash/termination/locks: C01–C12, W23–W29, W38–W41.
- Restart/identity/PID reuse: F01–F08, W25–W26.
- Multiple instances/ambiguity: M01–M10, F02, F07–F08, W27–W29.
- Staleness/clock/anchor: H01–H08, F04, W34–W37.
- Invalid JSON/limits/hostile input: A02–A07, L01–L08, S12–S13, S35–S37, W30–W33.
- Security/permissions/ACL/spoofing/tampering: S01–S38, W09–W12, W38–W39.
- Reparse/symlink/junction/path safety: S06–S10, W13–W22.
- Read-only/no side effects/redaction: R01–R06, I03–I07, W42–W44.
- Model Runtime truthfulness/export/no-inference: A01, A08, A11, E01–E06, H08, I02, I04, P01–P02, L04, N13, N15–N18.
- Supervisor absence/no false global Supervisor: I01, A11, N20, S29.
- Recovery absence/no receipts-as-recovery/no recovery execution: I05, N02, N09, S28–S30.
- CLI integration/local-only/U-8: I01–I08, P09, S31–S34.
- Performance regression/non-blocking: P01–P14, E02–E05, W40–W41.
- Mission 16 invariants: N01–N21, H08, S24, S30.

### 3.3 Requirement-to-evidence traceability (future)

- 7H.1 §1/§5.4 → A, L, R, S14–S18, S35–S37.
- 7H.1 §3 freshness → H, F03–F05, W34–W37.
- 7H.1 §4 atomic publication → B, C, W01–W08, W23–W29.
- 7H.1 §6 reader contract → I, M, R, S25–S27, W42–W44.
- 7H.1 §7 performance + model invariants → P, N13–N18, W42–W44.
- 7H.1 §8 Mission 16 → N, S24, S30, H08.
- 7H.2 roadmap Phases 1–10 → Phase column in all tables.
- 7H.3 decision register U-1..U-8 → approvals needed before implementing/running scenarios; scenario design does not assume any decision is approved (including U-1 anchor only conditional, U-2 heartbeat off by default/conditional, U-3 owner conditional, U-4 absent, U-5 limits proposals, U-6 policy, U-7 cleanup, U-8 CLI exemption).
- 7H.3 Windows doc FI-W01–FI-W18 → W01–W44.

### 3.4 Future test execution acceptance

No enablement until: (a) explicit approvals and implementation authorization;
(b) all required safety/security/schema/read-only/freshness/ambiguity/Windows
groups pass; (c) existing relevant test suites (listed in §1.1) still pass;
(d) Phase 9 benchmark/performance gates are measured and approved; (e) Mission
16 and routing/offload invariants are verified; (f) any failure is recorded
with environment and artifacts, not waived silently. Any unexpected failure
blocks enablement or leaves optional heartbeat/publication disabled.

---

## 4. Completion and authorization statement

This plan is documentation only. No test file, test helper, fixture, harness,
runtime code, configuration, dependency, lockfile, existing 7H doc, or
`jarvis-phase16` was created or modified. No test was run. Existing test counts
were observed read-only only. No test result or performance value is claimed.

**DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED. NO USER
APPROVAL HAS BEEN ASSUMED.**
