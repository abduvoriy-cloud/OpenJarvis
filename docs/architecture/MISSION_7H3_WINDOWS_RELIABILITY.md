# Mission 7H.3 — Windows Reliability Analysis and Future Failure-Injection Plan

**Final document status: DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED.
NO USER APPROVAL HAS BEEN ASSUMED.**

**Package status: CONDITIONALLY READY**

**Scope:** Windows-specific reliability analysis for the proposed per-component
atomic JSON runtime-status transport (Option A), separating verified repository
facts from Windows/Python assumptions that require future authorized runtime
experiments. No runtime code, tests, configuration, fault-injection harness,
publisher, reader, validator, lock, daemon, or transport was created or
modified.

**Evidence labels:** **VERIFIED IMPLEMENTED** = observed in the primary
repository `C:\Users\i7\AppData\Local\OpenJarvis\src`, branch `main`, HEAD
`debe66644223943788c843e1c5341b3e421c9f10`; **VERIFIED PRECEDENT (wake/daemon
specific)** = existing code behavior that is not a general runtime-status
guarantee; **PROPOSED** = design requiring approval, not implemented;
**REQUIRES RUNTIME VERIFICATION** = must be tested in a future authorized
mission on the target Windows environment; **NOT PRESENT** = no implementation.

Cross-references:
[`MISSION_7H3_DECISION_REGISTER.md`](MISSION_7H3_DECISION_REGISTER.md) (U-1, U-2,
U-5, U-6, U-7),
[`MISSION_7H3_TRANSPORT_DESIGN.md`](MISSION_7H3_TRANSPORT_DESIGN.md),
[`MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md`](MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md),
[`MISSION_7H3_SECURITY_THREAT_MODEL.md`](MISSION_7H3_SECURITY_THREAT_MODEL.md),
[`MISSION_7H3_PERFORMANCE_ENGINEERING.md`](MISSION_7H3_PERFORMANCE_ENGINEERING.md),
[`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md),
[`MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md`](MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md).
Prior unchanged docs:
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md) §4.6/§5,
[`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md) §2,
[`MISSION_7H2_IMPLEMENTATION_ROADMAP.md`](MISSION_7H2_IMPLEMENTATION_ROADMAP.md)
Phase 8. No Mission 7H.3 live experiment was run.

---

## 1. Verified repository facts versus assumptions

### 1.1 Verified repository facts

| Fact | Evidence | Relevance |
| --- | --- | --- |
| State root resolution rejects paths inside the OpenJarvis source tree; default is `~/.openjarvis` on Windows unless env override | `src/openjarvis/core/paths.py:82` (`get_config_dir`, `_reject_source_tree`) | Status storage under `<get_config_dir()>/runtime_status/v1/...` inherits per-user root policy and source-tree rejection; still requires reparse/junction containment checks. |
| Existing wake runtime writes JSON atomically via same-directory temp file and `os.replace` | `src/openjarvis/speech/_wake_runtime.py` (`_atomic_write_json` 124–129) | Proven repository precedent for the pattern, but only in wake-specific code and only under wake's own concurrency/lifecycle assumptions. |
| Existing wake runtime is cross-process, uses `STATE_FILENAME = "wake-session.json"`, `LOCK_FILENAME = "wake-session.lock"`, heartbeat constants (`DEFAULT_STALE_AFTER_SECONDS = 6.0`, `DEFAULT_HEARTBEAT_INTERVAL = 1.0`), lock with `O_CREAT|O_EXCL` and dead-PID reclaim, and stops/joins the heartbeat in `finish()` | `src/openjarvis/speech/_wake_runtime.py` (constants ~35–43, lock 452–517, finish 555–577) | Wake-specific single-microphone session policy. PID-based dead-lock reclaim has PID-reuse and permission caveats; it must not be copied blindly as the runtime-status writer-lock design. |
| Existing daemon command uses `msvcrt.locking` for a lock | `src/openjarvis/cli/daemon_cmd.py:194–210` (`import msvcrt`, `msvcrt.locking(..., msvcrt.LK_LOCK, 1)` / `LK_UNLCK`) | Proves a Windows file-lock primitive exists in the codebase; it does not by itself define runtime-status lock semantics, timeout behavior, or stale-lock safety. |
| Existing CLI health/diagnostics snapshots are read-only and do not create files | `src/openjarvis/cli/observability_cmd.py`; `observability/readonly.py`; tests `test_snapshot_is_read_only_and_does_not_create_or_modify_files` | Future reader must preserve the same read-only/no-creation guarantee for JSON status files. |
| Existing health/diagnostics commands are excluded from `_CHECK_COMMANDS` but not from `_should_skip_update_check` | `src/openjarvis/cli/__init__.py:30,73–88`; `cli/_version_check.py` | U-8 recommendation is a narrow skip exemption; no network/cache currently occurs for those names, but a thread/import is still spawned unless skipped. |
| No runtime-status schema/validator/publisher/reader/lock implementation exists | repository search; 7H.1/7H.2 are docs only | All runtime-status Windows behavior is PROPOSED or REQUIRES RUNTIME VERIFICATION. |

### 1.2 Environment facts and assumptions to verify

The current environment reports Windows (`win32`) with Windows-style paths and
the reference machine is a Windows 11 system, but no Windows kernel/filesystem
experiments were performed in this mission. The following are **assumptions**
until proven by an authorized experiment:

- Windows Python `os.replace` over an existing final file succeeds atomically
  when the destination is not held open without delete sharing by another
  process; behavior with antivirus/indexer/search, backup, Explorer preview, or
  other same-user readers is unknown here.
- Python `open(..., "rb")` on Windows shares read/write/delete by default in
  CPython runtime (`CreateFile` share flags are implementation-dependent and
  must be verified for the exact Python build) — a reader may or may not block
  a concurrent replace; conversely a writer's temp/close sequence may interact
  with AV scanning. Do not claim a specific sharing mode without experiment.
- `os.replace` preserves/handles destination ACLs or temp ACLs in a specific
  way on Windows; exact inherited/private ACL behavior requires verification.
- `time.monotonic()` is boot-relative and comparable across processes on the
  same boot; suspend/resume, fast startup, clock set, and rounding behavior
  require experiment.
- Reparse-point detection via Python standard APIs is not assumed sufficient;
  the exact Windows API/ctypes approach (if any) and failure behavior under
  permissions require verification and approval.
- Directory listing order and case behavior: NTFS is normally case-insensitive
  by default, but per-directory case sensitivity and Unicode normalization can
  vary; canonical lowercase UUID filenames minimize but do not eliminate this
  risk until tested.

---

## 2. Windows reliability requirements (PROPOSED, not implemented)

| ID | Requirement | Failure-closed behavior | Approval/verification |
| --- | --- | --- | --- |
| WR-1 | Same-directory, same-volume atomic replace; never write final path directly | On replace error, old final remains; skip publication; no spin retry | U-5/U-6; `REQUIRES RUNTIME VERIFICATION` for replace under sharing/AV |
| WR-2 | Complete bytes and restrictive permissions established on temp before replace; no partial final content visible | Reader sees old or new complete file; temp ignored as record | U-5; ACL creation path requires Windows verification |
| WR-3 | One-shot read-only reader; bounded listing/read; immediate `UNKNOWN` on sharing/access/IO error; no retry/poll/watch | Missing/denied/unsafe → `UNKNOWN`; never green | U-5/U-6; sharing-mode experiment required |
| WR-4 | Reject status root/component directory/final file/temp path that is symlink, junction, mount/reparse point, or resolves outside approved per-user root; never follow attacker-controlled links | `UNKNOWN`/write skip; reader never repairs/deletes/elevates | U-5; Windows API approach and permission behavior `REQUIRES RUNTIME VERIFICATION` |
| WR-5 | Restrictive current-user directory/file ACLs; inherited profile ACLs may include SYSTEM/Administrators; never Everyone/Authenticated Users write; reader verifies and fails closed; never repairs/chowns/elevates | Unsafe/unverifiable ACL → `UNKNOWN`/write skip | U-5; exact ACL checks/inheritance `REQUIRES RUNTIME VERIFICATION` |
| WR-6 | Writer lock/guard with approved bounded timeout; lock failure/timeout skips publication; no competing final writes; stale lock handling approved and Windows-verified | Prior final remains; no spin; never delete another instance's fresh record | U-6/U-7; lock primitive/stale handling `REQUIRES RUNTIME VERIFICATION`; wake lock is precedent only |
| WR-7 | Fresh UUID `instance_id`/nonce per process start; filename equals instance_id; sequence diagnostic only; multiple fresh/invalid candidates → `UNKNOWN`; never mtime/newest/PID | Ambiguity/tamper-prone state → `UNKNOWN` | U-6; verified by tests/experiments |
| WR-8 | Canonical lowercase UUID filenames avoid reserved names, case collisions, and long/odd path components; detect path length before access; handle Unicode roots per `get_config_dir()` without assuming normalization | Unsafe/overlong/inaccessible path → `UNKNOWN`/write skip | U-5; long/Unicode path experiment required |
| WR-9 | Orphan `.tmp-*` files ignored as records; bounded counts/caps fail closed; owner-only bounded cleanup (U-7); reader never deletes/repairs; cleanup never treats status as memory TTL | Over cap → `UNKNOWN`; temp never parsed; no user data deletion | U-5/U-7; cleanup under lock/race experiment required |
| WR-10 | Antivirus/indexer/backup interference is non-fatal: writer preserves prior final; reader `UNKNOWN` immediately; no spin/retry; no disabling/altering security software or ACLs | Bounded degradation only; never block inference/requests | `REQUIRES RUNTIME VERIFICATION`; no benchmark/AV guarantee claimed |
| WR-11 | Correct shutdown: stop/join optional heartbeat/worker within existing grace policy; release guard; best-effort own temp cleanup bounded and non-blocking | Shutdown not delayed indefinitely; stale record ages out; no false operational | U-2/U-7; shutdown experiment required |
| WR-12 | No status-path operation calls engine, loads/evicts models, initializes GPU, runs inference, probes endpoints, changes routing/scheduling, or accesses memory/session stores/security policy | Publication/read failure never changes model behavior or user data | Design invariant; test in Phase 9/10 |

---

## 3. Detailed Windows risk analysis

### 3.1 Atomic replace, sharing, and antivirus/indexer behavior

**Verified precedent:** wake runtime performs same-directory temp + `os.replace`
(`speech/_wake_runtime.py:124–129`). The wake file is a single fixed path with a
wake-specific lock, not multiple UUID records.

**Windows considerations (REQUIRES RUNTIME VERIFICATION):**

- Replace destination may fail with `PermissionError`/`OSError` (sharing
  violation) if another process holds the final or temp file open, or if AV/
  indexer temporarily scans/closes handles. Writer must treat this as a skipped
  publication (non-fatal, no spin loop); prior final stays and ages stale.
- Reader opening a final file while writer replaces: depending on actual sharing
  flags, read may fail or see old/new file. Both are acceptable if reader fails
  closed `UNKNOWN` on error and never reads beyond cap or retries. Avoid holding
  final handles longer than the capped read.
- Replace may not be durable against sudden power loss unless flush/fsync
  policy is chosen; filesystem/drive behavior differs. The design should choose
  an approved durability level and avoid claiming power-loss durability beyond
  what is tested. A torn/older final is still complete bytes at worst (replace
  atomicity contract); power-loss behavior needs experiment if claimed.
- Temp file existence during AV scan may delay replace or cause transient errors;
  cleanup must not spin/delete unrelated files. Windows Defender controlled
  folder access or enterprise EDR can deny writes under the user profile; treat
  as write skip/read `UNKNOWN`; never request elevation or change AV settings.

### 3.2 Permissions and ACL verification

- Required: status directories/files restricted to the current user (inherited
  profile ACLs may include SYSTEM and Administrators); no broad write access;
  reader checks ownership/readability and fails closed on unexpected write
  access; writer never modifies ACLs of existing unrelated directories; never
  repairs/elevates/takes ownership.
- Windows specifics requiring experiment: default inherited ACLs on
  `~/.openjarvis/runtime_status/v1/...`; behavior of `os.mkdir`/`open` under
  user profile and env overrides (`OPENJARVIS_HOME`, `XDG_DATA_HOME` pointing to
  another drive/share); exact ACL verification API available without
  `pywin32` (ctypes vs `os.stat` limitations); effect of `os.replace` on final
  file ACL/ownership (does destination retain temp ACL or inherit directory
  ACL?); SDDL/ACE parsing correctness; behavior when running as administrator
  vs standard user; permission-denied reading temp/final; read-only attribute
  on file (should fail replace safely, not force-remove).
- Design must not assume POSIX `chmod` semantics map cleanly to Windows;
  `os.chmod` on Windows has limited ACL effect and must not be treated as
  verified ACL restriction. Any claim of "restrictive permissions" requires
  Windows-specific implementation and test.

### 3.3 Reparse points, symlinks, junctions, and path canonicalization

- Threat: an attacker/accidental config places a junction/symlink at
  `<root>/runtime_status`, `<root>/runtime_status/v1`, `<component>`, or
  `<instance_id>.json` (or temp path) redirecting reads/writes elsewhere
  (user files, other drive, protected location). Reader could disclose file
  contents via parse errors? (parse only bounded bytes and redact; but still
  must not follow), writer could overwrite arbitrary same-user files.
- Requirement: before opening/creating/locking/replacing/cleaning, check path
  components for reparse/symlink, verify containment under canonical approved
  per-user root, open without following links where API permits; if safe open/
  check cannot be guaranteed, fail closed `UNKNOWN`/skip write. Reader and
  cleanup must never follow status fields as paths and must never repair/delete
  reparse points.
- Windows specifics: junctions can exist without elevated privilege; Python
  `Path.is_symlink()`/`is_junction()` availability depends on Python version;
  `realpath`/`resolve()` alone may not detect all reparse tags (mount points,
  cloud placeholders/OneDrive Files On-Demand, deduplicated/AppExecLink); exact
  check requires Windows API experiments and clear failure policy. Path
  components above the approved root (profile/`~/.openjarvis`) may themselves
  be managed/redirected by the OS/user; containment policy must define whether
  those are accepted profile realities or fail-closed. Do not overclaim
  protection beyond tested behavior.
- Source-tree rejection in `get_config_dir()` reduces accidental writes into
  the repository, but does not by itself prevent reparse redirection; both are
  needed.

### 3.4 Concurrent writers, locks, and PID reuse

- Multiple `jarvis serve` launches or concurrent processes are not prevented
  globally (verified: serve only enforces single worker per invocation;
  workers != 1 ignored, lines 251–255). Wake lock is wake-specific single
  microphone policy.
- Writer lock candidates: OS byte-range lock via `msvcrt.locking` (existing
  daemon precedent `cli/daemon_cmd.py:194–210`), separate lock file with
  exclusive create (wake precedent), named mutex (requires Windows API), or
  owner-level single-instance guard. Each has Windows races/crash-release/
  stale-lock/PID-reuse semantics that require approval and experiments. A lock
  file left by a crashed process must not be considered live merely because its
  PID exists (PID reuse), and reader never inspects locks/PIDs.
- Lock timeout proposed 250 ms (U-5) must be measured/validated; timeout means
  skip publication, not blocking request handling. New instance does not delete
  an old live instance's files; if both publish fresh, reader reports `UNKNOWN`
  ambiguity. Sequence is per-instance only; never a cross-instance merge key.
- Temp filename includes `<pid>-<random>`; random collision is negligible but
  exclusive creation and cleanup of only own prefix still required. Two
  processes with same PID at different times could collide on temp prefix only
  if random also collides; ownership prefix with instance_id prevents most.

### 3.5 Termination during writes and crash consistency

- Termination (`TerminateProcess`, power loss, debugger break, Ctrl+C/console
  close) before/after temp write, before replace, during replace, or after
  replace:
  - before replace: temp may be partial/orphan; final untouched; ignored temp.
  - replace call is atomic by OS contract on same volume; final must be old or
    new complete bytes, not partial; verify with real Windows experiment.
  - after replace: final complete but owner dead; freshness makes it stale
    eventually → `UNKNOWN`. If OS page cache lost data on sudden power loss,
    file may be truncated/absent; reader parse/size failure → `UNKNOWN` fail
    closed. No recovery execution triggered by stale/dead status.
- Shutdown ordering with FastAPI/uvicorn existing shutdown handlers must be
  integrated only by an approved hook; optional heartbeat/worker must join
  within grace policy (existing wake `finish()` shows joining pattern at
  `_wake_runtime.py:555–577`). If shutdown publication is attempted, bounded
  and non-fatal; otherwise let age handle staleness.

### 3.6 Unicode, case, reserved names, and long paths

- Windows paths can be case-insensitive (NTFS default) and may be
  case-sensitive per directory; reserved device names (CON, PRN, AUX, NUL, COM1,
  etc.), trailing dots/spaces, and path-length limits (classic MAX_PATH vs
  long-path opt-in/`\\?\`) are hazards. Using canonical lowercase UUID
  filenames and fixed component names avoids most user-controlled filename
  issues; directory paths still derive from user profile/env and may contain
  Unicode, spaces, and be long.
- Reader/writer must not assume filename case variants are distinct; match
  canonical lowercase UUID exactly after listing and reject name/document
  mismatch. On case-insensitive dirs, `.TMP-`/temp variants might alias; ignore
  `.tmp-` only and ensure final candidate pattern strict. Unicode normalization
  of `get_config_dir()` path (NFC/NFD) on Windows is generally UTF-16 native but
  Python/str conversions/env vars need experiment; do not silently normalize
  into a different directory. Long path errors → fail closed `UNKNOWN`/skip
  write, not retry with altered path.
- Temp random suffix and atomic replace in same directory keep path lengths
  bounded; check root path length before access so errors are predictable.

### 3.7 Orphan temporary files and retention

- Orphans accumulate after crashes. Reader ignores `.tmp-*` as records but
  counts/bounds entries; over cap → `UNKNOWN` fail closed. Owner cleanup (U-7)
  is bounded, instance-aware, never follows reparse, never deletes fresh/
  ambiguous/invalid final candidates, never touches other components/memory/
  sessions; reader never deletes. On Windows, deleting an open/scanned temp may
  fail transiently; cleanup failure is ignored/non-fatal, no retry loop.
- Proposed stale final horizon 24 h and per-run cleanup cap 64 require approval
  and Windows race tests. Cleanup must not be triggered by reader/CLI or tied
  to memory/session TTL (`ttl_days=0` unchanged).

### 3.8 Existing daemon/file-locking semantics caution

The existing daemon command's `msvcrt.locking` usage
(`cli/daemon_cmd.py:194–210`) is a daemon-instance lock precedent. The wake
runtime's lock requires dead-PID reclaim because it has a single fixed session
file. Runtime-status transport differs: multiple UUID files are permitted,
ambiguity is a valid fail-closed outcome, and reader never touches locks. The
approved design must explicitly choose whether writer serialization is per-
component or per-instance, what happens if a lock is orphaned on Windows after
forced termination, and whether OS locks auto-release on handle close/crash
(usually yes, but exact behavior must be verified). Do not copy either precedent
without explicit approval.

---

## 4. Future Windows failure-injection plan (design only; NOT implemented)

These experiments are future authorized work only. They complement the test
scenarios in
[`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md)
(section D/F/K). No experiments were run in Mission 7H.3, and no Windows
guarantee below is claimed until run and recorded with exact Windows/Python
build, filesystem, AV state, and results.

### 4.1 Environment matrix (to be recorded before experiments)

- Windows edition/build/architecture (e.g., Windows 11 x64 build), filesystem
  type (NTFS/ReFS/other), drive/volume type (local SSD/HDD, network/redirected
  profile if relevant), user privilege (standard vs elevated), AV/EDR/search
  state, Python version/implementation (CPython), locale/codepage and Unicode
  path root, long-path setting, OneDrive/cloud placeholder presence, and
  whether `OPENJARVIS_HOME` override is used.

### 4.2 Failure-injection cases (future)

| ID | Injection/experiment | Setup | Required observation | Pass criterion | Linked test IDs |
| --- | --- | --- | --- | --- | --- |
| FI-W01 | Replace over existing final with no other handles | Publisher writes sequence 1 | `os.replace` succeeds; file complete valid; no temp remains or own temp cleaned | Atomic complete record; prior final replaced | W01, C01 |
| FI-W02 | Reader holds final open with default Python read handle during writer replace | Writer attempts replace while reader reads | Whether replace succeeds/fails and what bytes reader sees; duration | Either old/new complete or write skipped; reader `UNKNOWN` on failure; no partial JSON; no retry loop | W02, C02 |
| FI-W03 | External process opens final without delete sharing | Use Windows API/handle to hold final; writer attempts replace | Replace fails with bounded error; previous final intact; writer skips non-fatally; requests unaffected | No partial final; no spin; prior record preserved | W03, C03 |
| FI-W04 | Antivirus/real-time scan or controlled-folder access denies write/rename under temp/status dir | Use test AV/Defender policy on test machine or test directory permission denial | Writer returns/skips non-fatally; prior final intact; reader returns `UNKNOWN` immediately on denied read | Bounded behavior, no elevation/ACL change/AV disable | W04, C04 |
| FI-W05 | Terminate process (and optionally kill) before/during/after temp write and during replace | Harness launches publisher process and terminates at each phase using event/barrier or repeated timing trials | Final/temp state; JSON completeness; orphan temp count; reader result | Final always old/new complete or absent; temp ignored; reader never operational from temp/stale; no partial final | W05–W07, C05 |
| FI-W06 | Power-loss/crash simulation if feasible in isolated test VM (optional; no production risk) | Test VM/volume; abrupt reset during publication window | Final file presence/bytes/freshness after boot | Reader never parses invalid as operational; fail-closed `UNKNOWN`; no data-loss claim beyond observed | W08, C06 |
| FI-W07 | Directory/file ACL inspection/inheritance | Create fresh test root under user profile and under override dir; inspect ACLs/owner with Windows tools; test writer-created dirs/files; test `os.replace` result ACL | Exact ACEs/owner/inheritance; whether broad write exists; whether `chmod` had effect | Only current user/approved SYSTEM/Administrators; reader fail-closed on injected broad write; no ACL modification of unrelated dirs | W09–W11 |
| FI-W08 | Reader permission denied / ACL denies read | Inject deny ACE on final/dir in test root | Reader returns `UNKNOWN` fast; no retry/repair/creation; no elevation attempt; no crash | Fail closed; detail redacted; no side effects | W12, S05 |
| FI-W09 | Reparse injection: symlink/junction/mount at status root/v1/component/final/temp; cloud placeholder if available | Create junction/symlink in test directory using Windows facilities; point outside approved root | Writer refuses/does not write outside; reader returns `UNKNOWN`; cleanup does not follow/delete target; no repair | All reparse cases fail closed; target untouched; no privilege use | W13–W16, S06 |
| FI-W10 | Long path and Unicode root paths | Create deeply nested/Unicode/space path via approved temp test root/override within Windows limits; test near/over limit | Creation/open/list behavior; errors; whether canonical path matches; no silent path rewrite outside override | Valid within supported limits works; overlong fails closed; no truncation/collision; Unicode handling verified | W17–W19 |
| FI-W11 | Case-insensitive/duplicate-looking names and reserved names | Place `.TMP-...`, uppercase UUID extension/name, `CON.json`-like, trailing dot variants in test component dir | Candidate/temp classification and fail-closed behavior | Only canonical lowercase UUID `.json` parsed; ambiguous/unexpected entries handled per approved policy; no parse of temp/unsafe names | W20–W22, A09 |
| FI-W12 | Concurrent writer lock contention, timeout, and stale lock after forced kill | Two test publisher processes/locks; hold lock > timeout; kill lock holder; PID reuse simulation if safe | Lock acquisition outcome, timeout bound, orphan lock handling, whether second writer writes final | No competing final corruption; timeout skips publication bounded; stale lock policy approved/verified; reader unaffected | W23–W26, C07 |
| FI-W13 | Multiple fresh instances/overlap plus crash cleanup race | Run two publishers different instance IDs; one crashes mid-cleanup; reader enumerates during overlap | Reader ambiguity `UNKNOWN`; cleanup deletes only own temps/approved stale finals; no fresh competitor deletion | Fail closed; no cross-instance deletion; cleanup bounded; no reader side effects | W27–W29, M05 |
| FI-W14 | Bounded limits under attack: 64 KiB, depth, strings, lists, dir entries 128, temp 64, candidates 16 | Generate boundary and over-bound fixtures | Reader result/time/memory bounded; over cap → `UNKNOWN`; no unbounded read; writer rejects over-limit export | All bounds enforced without unbounded work; redacted errors | W30–W33, L01–L06, P04 |
| FI-W15 | Clock changes / suspend-resume / optional anchor | Adjust test VM wall clock within approved test setup; suspend/resume; compare cross-process `time.monotonic()` and boot anchor; reboot if feasible | Freshness outcomes and anchor comparisons across processes/suspend/clock set/reboot | Fail closed on future beyond skew/anchor mismatch; no false fresh after rollback/reboot; exact tolerances verified if anchor approved | W34–W37, H01–H06 |
| FI-W16 | Sharing read/write failure via read-only directory/file attribute and disk-full simulation if safe | Set read-only attribute on test final/dir; use small test volume/quota for disk-full if feasible | Writer preserves prior final/skips; reader `UNKNOWN`; no force-remove/chmod/elevation/replace denial bypass | No destructive workaround; fail closed; non-fatal; no retry loop | W38–W39, R01–R03 |
| FI-W17 | Heartbeat/shutdown join under slow I/O | Enable optional test heartbeat in isolated harness with injected slow write/replace; trigger shutdown | Shutdown bounded within grace; thread joined/stopped; no hung request; prior final ages stale if missed | No indefinite shutdown; no request-path blocking; non-fatal write failure | W40–W41, E05–E06 |
| FI-W18 | Side-effect audit of status paths | Instrument file handles/child processes/engine/GPU/metrics during publish/read/health CLI | No model/GPU/network/process spawn (other than approved CLI own thread behavior), no memory/session/security store writes, no file creation by reader | All side-effect checks pass; no inference/loading/GPU init; no user-data deletion | W42–W44, P07, N03–N04 |

### 4.3 Failure-injection execution rules (future)

- Run only in isolated test roots via approved overrides/test fixtures; never
  against real user status/memory/session/config directories; never disable
  security software/elevate; record environment before each run; preserve
  artifacts on failure; do not claim universal Windows/AV guarantees from one
  machine; repeat timing trials where races are probabilistic; keep all tests
  offline/local and bounded.

---

## 5. Residual risks and approval needs

Residual risks after proposed mitigations (all dependent on future verified
implementation):

- Same-user compromised/malicious process can still spoof valid-shaped status;
  transport is not authentication (see security threat model).
- AV/EDR/enterprise policy may deny/rename/scan files unpredictably; behavior
  degrades to stale/`UNKNOWN` or skipped writes, not guaranteed availability.
- Wall-clock-only fallback (if optional monotonic/boot anchor is rejected) can
  misjudge age after clock rollback; fail-closed future/rollback handling is
  partial without anchor.
- Reboot, fast startup, suspend/resume, and cloud-backed profile paths may have
  OS-specific behavior not captured by single-host tests; results require exact
  environment verification before claiming guarantees.
- Orphan temp/final accumulation under repeated crashes can reach caps and
  produce `UNKNOWN` until approved owner cleanup runs; reader never cleans.
- Power-loss durability depends on filesystem/drive/write-flush policy; only
  claimed to the extent tested; atomic replace contract does not imply fsync
  durability.

**Mission 16 invariants preserved on Windows as everywhere:** no automatic
re-arm; no recovery execution; no resume of unknown outcomes; no memory
expiration changes (`ttl_days=0.0` unchanged; status freshness is never memory/
session TTL); no privilege escalation; no security-policy changes; no automatic
deletion of user data. Model routing/performance is also unchanged: 4B
default/main; 2B gated fast lane off by default; 9B explicit-only;
`MEASURED_OFFLOAD` `qwen3.5:2b=25`, `qwen3.5:4b=0`, `qwen3.5:9b=20`; CPU/GPU/
RAM/VRAM scheduling, streaming responsiveness, residency/swap behavior, and
interactive paths are not altered by status I/O.

Approvals required before implementation/experiments: U-1 clock/skew/anchor,
U-2 heartbeat/cadence, U-5 path/limits/ACL/lock timeout, U-6 single-owner/lock
policy, U-7 cleanup horizon/caps, U-3 owner, U-8 CLI exemption, and overall
Mission 7H implementation authorization. Experiments above are not authorized
now.

---

## 6. Completion statement

No Windows runtime experiment, failure injection, benchmark, code change, test
change, configuration change, daemon, publisher, reader, validator, cleanup,
or lock implementation was performed. `jarvis-phase16` was untouched.

**DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED. NO USER
APPROVAL HAS BEEN ASSUMED.**
