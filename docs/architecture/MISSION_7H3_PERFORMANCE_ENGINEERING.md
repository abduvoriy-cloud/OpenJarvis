# Mission 7H.3 — Performance and Resource Engineering Assessment

**Final document status: DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED.
NO USER APPROVAL HAS BEEN ASSUMED.**

**Package status: CONDITIONALLY READY**

**Scope:** performance/resource assessment for the proposed persistent runtime
status transport (Option A: per-component atomic JSON snapshots), including
publication serialization, atomic disk writes, directory enumeration, JSON
parsing/validation, freshness checks, CLI startup/update-check behavior,
multi-record/cleanup costs, and preserving model routing/residency/streaming
responsiveness. **No performance benchmark, profiler run, microbenchmark, or
live experiment was executed in Mission 7H.3. No numeric result in this
document is a measured Mission 7H.3 result unless explicitly labeled VERIFIED
from existing repository code. No performance values have been fabricated.**

**Evidence labels:** **VERIFIED IMPLEMENTED (existing repository fact)** =
observed source behavior in `C:\Users\i7\AppData\Local\OpenJarvis\src`, branch
`main`, HEAD `debe66644223943788c843e1c5341b3e421c9f10`; **ARITHMETIC EXAMPLE** =
computed from stated assumptions, not a benchmark; **THEORETICAL ASSESSMENT** =
engineering reasoning without live measurement; **UNVERIFIED ASSUMPTION** =
requires future benchmark/experiment; **PROPOSED** = design/acceptance target
requiring approval; **NOT IMPLEMENTED** = absent.

Cross-references:
[`MISSION_7H3_DECISION_REGISTER.md`](MISSION_7H3_DECISION_REGISTER.md) (U-1, U-2,
U-5, U-6, U-7, U-8),
[`MISSION_7H3_TRANSPORT_DESIGN.md`](MISSION_7H3_TRANSPORT_DESIGN.md),
[`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md),
[`MISSION_7H3_SECURITY_THREAT_MODEL.md`](MISSION_7H3_SECURITY_THREAT_MODEL.md),
[`MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md`](MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md),
[`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md),
[`MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md`](MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md).
Prior unchanged docs:
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md) §7,
[`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md) §5,
[`MISSION_7H2_IMPLEMENTATION_ROADMAP.md`](MISSION_7H2_IMPLEMENTATION_ROADMAP.md)
Phase 9.

---

## 1. Verified repository facts relevant to cost (no new measurements)

| Verified fact | Evidence | Implication (not a benchmark) |
| --- | --- | --- |
| `ModelHealthRegistry` caps tracked models at `MAX_TRACKED_MODELS = 64`, cooldown default `DEFAULT_COOLDOWN_SECONDS = 120.0`, EWMA `LATENCY_EWMA_ALPHA = 0.3` | `src/openjarvis/intelligence/model_health.py:33,35,38` | Owner export copy is inherently bounded (≤64 entries; transport view proposal ≤50 matching existing observability slice). |
| `ModelHealthRegistry.snapshot()` builds copies under registry lock; `observe()`/`filter()`/`latencies()` also use the registry lock | `intelligence/model_health.py` (`ModelHealthRegistry` 124, `observe` 140, `snapshot` 261, `filter` 273, `observe_outcomes` 314) | Calling `snapshot()` off the hot request path avoids adding lock contention to model calls. Exact contention/cost unmeasured. |
| Existing observability model view reads at most `raw_models[:50]`, redacts model to 160 and engine to 80 chars | `src/openjarvis/observability/performance.py:130`; `intelligence/model_health.py` error truncation in `observe` (~300 chars before later redaction) | Normal exported record is bounded tightly by schema limits; existing model/engine string lengths already restricted. |
| Existing wake runtime (wake-specific precedent only) uses heartbeat interval 1.0 s and stale threshold 6.0 s, same-dir temp + `os.replace`, thread joined at `finish()` | `src/openjarvis/speech/_wake_runtime.py:39–43,124–129,555–577` | 1 s heartbeat is NOT proposed for component runtime status; it is a wake-specific precedent. Optional proposed cadence is much lower (30 s / 30–60 s, U-2). |
| Existing health/diagnostics CLI reads SQLite read-only and supplies no supervisor/recovery/model registry provider; health names are not in `_CHECK_COMMANDS` but top-level CLI still spawns update-check daemon thread unless skipped | `cli/observability_cmd.py`; `cli/__init__.py:30,73–88`; `cli/_version_check.py` | JSON runtime-status reads add bounded local file I/O; U-8 would remove an unnecessary thread/import for local-only commands. No end-to-end startup timing measured here. |
| `serve` ignores configured `server.workers != 1` and runs one process per invocation; `JarvisAgent.run()` builds pipeline per request, defaulting to process-wide registry | `cli/serve.py:251–255,899–901`; `agents/jarvis.py:152`; `intelligence/pipeline.py:205` | One publication owner writes; request path currently only observes outcomes. Publisher must remain off request path and have no engine/GPU calls. |
| Measured offload profile and routing policy are read-only constants/docs | `engine/offload.py:51–57` (`qwen3.5:2b=25`, `4b=0`, `9b=20`); `learning/routing/tiered_policy.py:10–16,240–250` | Status transport must not alter routing, model selection, fast-lane gating, offload, swaps/residency, or streaming. |
| No runtime-status publisher/reader/validator/heartbeat exists | repository search; 7H.1/7H.2 docs only | All transport costs below are theoretical/unverified until implemented and benchmarked in Phase 9. |

---

## 2. Proposed performance constraints and acceptance framework

All numeric targets below are **PROPOSED for user approval**, not measured and
not yet enforceable. They are written to prevent future implementation from
regressing interactive behavior or claiming unverified speed.

| ID | Constraint/acceptance area | Proposed acceptance criterion (future, approval required) | Measurement method (future) | Status |
| --- | --- | --- | --- | --- |
| PF-1 | No blocking of interactive/model path | No model/engine/GPU/network call occurs from publisher/reader; publication executes off request/streaming/model-call path; no lock held across file I/O; registry snapshot copy duration and frequency must not add observable request latency in before/after benchmark | Instrumented benchmark of representative `ask`/`serve` request and streaming flows with status publisher disabled vs enabled; profile lock hold times; audit call stacks | PROPOSED; UNVERIFIED |
| PF-2 | Transition publication cost | Single publication (export+serialize+validate+temp write+replace) bounded and small relative to request cost; no unbounded retry/spin; proposed owner-side budget target to be set after baseline measurement rather than guessed now | Repeated publication microbenchmark in isolated test root (warm/cold cache), measure p50/p95/max CPU and wall time; separate serialization vs disk | PROPOSED; no target numbers claimed |
| PF-3 | Reader/CLI cost | One bounded directory listing + at most one capped final record read/parse/validate per provider invocation; no retry/poll; total bounded by caps even under hostile fixtures (64 KiB, depth 4, 50 models, 128 dir entries, 16 candidates) | Microbenchmark valid record, max-size valid record, over-limit/invalid/denied/many-temp/16-candidate fixtures; measure wall time, CPU, peak allocation | PROPOSED; UNVERIFIED |
| PF-4 | Memory | Reader memory bounded by file cap (64 KiB) + JSON object expansion bounded by depth/string/list caps; writer/reader must not retain unbounded lists/caches; no background reader state | `tracemalloc`/process memory sampling under max-size and over-limit fixtures; repeated invocation leak check | PROPOSED; UNVERIFIED |
| PF-5 | Disk/SSD/AV write volume | Optional heartbeat off by default; approved low-frequency cadence (proposed 30 s / 30–60 s) only; transition-only publication preferred; writer failure no spin; bounded cleanup work | Count writes/bytes per hour and per component at proposed cadences; inspect AV/indexer impact in Windows experiment (FI-W04, FI-W17) | PROPOSED; UNVERIFIED; cadence approval U-2 |
| PF-6 | Shutdown | Optional heartbeat/worker joined/stopped within existing shutdown grace policy; shutdown not delayed by status I/O; non-fatal publication failure | Measure startup/shutdown latency with heartbeat enabled/disabled and with injected slow/denied writes; verify join/timeout | PROPOSED; UNVERIFIED |
| PF-7 | CLI startup/local-only behavior | Health/diagnostics commands perform no PyPI request/cache read/write; U-8 narrow skip avoids unnecessary update-check thread/import; no benchmark speed claim until measured | Trace network/file/thread creation and compare CLI wall time with/without U-8; verify no `version-check.json` creation/access | PROPOSED; UNVERIFIED; U-8 approval |
| PF-8 | Multiple records/cleanup | Reader bounded by caps (no unbounded scan); owner cleanup bounded per run (proposal 64 entries) and non-blocking/non-fatal; cleanup off request path | Populate directories at/beyond caps and stale/temp fixtures; measure listing/validation time and cleanup duration; verify fail-closed over cap | PROPOSED; UNVERIFIED |
| PF-9 | Model-routing/residency invariance | No change to 4B default/main, 2B gated fast lane off by default, 9B explicit-only, `MEASURED_OFFLOAD` (2b=25/4b=0/9b=20), CPU/GPU/RAM/VRAM scheduling, streaming responsiveness, no unnecessary swaps/evictions/auto escalation | Diff/invariant tests plus before/after model selection/offload/routing traces; verify no engine/GPU/model call in transport path; run existing model/routing/offload tests unchanged | PROPOSED; must pass future phases |
| PF-10 | Power/durability honesty | No fsync/power-loss durability claim unless Windows experiment validates chosen policy; write cost includes whatever approved flush policy requires | Phase 8/9 experiment with approved flush/durability setting; document measured behavior and limits | PROPOSED; UNVERIFIED |

---

## 3. Cost breakdown (theoretical, not benchmarked)

### 3.1 Owner-side publication

1. **Owner export copy:** reads `ModelHealthRegistry.snapshot()` (bounded ≤64
   models, observability view proposal ≤50); creates small Python objects/dicts;
   holds registry lock briefly. Cost is proportional to observed model count
   (≤64), not prompt size or user data. `observe()` already records error text
   with 300-char truncation before redaction; export redacts/bounds. **UNVERIFIED
   ASSUMPTION:** copy of ≤50 small model dicts is small compared with model
   inference; exact lock hold/contention unmeasured. Must be called off request/
   call path; never inside inference streaming loop.
2. **Mapping/allowlist validation:** fixed-size checks per allowed field; rejects
   unknown/over-limit; no network/engine/GPU calls. Theoretical CPU cost small
   relative to inference; unmeasured.
3. **JSON serialization/encoding:** Unicode/UTF-8 encoding of a bounded object;
   output must be ≤64 KiB cap (normal expected much smaller; exact typical size
   must be measured from real snapshots, not claimed here). Encoding cost linear
   in bytes; upper bounded by cap. No custom object default serializers that
   expose raw error bodies.
4. **Temp file write + replace:** creates same-dir unique temp, writes bounded
   bytes, flushes/closes per approved policy, calls `os.replace`. Disk/AV/SSD and
   filesystem metadata costs dominate versus CPU; Windows replace can fail under
   sharing/AV and must be non-fatal/no-spin. No benchmark run. Durability/flush
   choice affects latency and must be approved/measured.
5. **Lock acquisition:** proposed bounded timeout 250 ms; uncontended path is
   small; contention means skip publication rather than wait/block long. Exact
   Windows lock primitive/cost unverified.
6. **Heartbeat (if separately approved):** each heartbeat must re-evaluate real
   source and write only when truthful/current; disabled by default. Arithmetic
   examples at various cadences per component (assuming 24 h continuous run, one
   write per interval; **ARITHMETIC EXAMPLES, NOT BENCHMARKS/COUNTS MEASURED**):

   | Interval | Writes/day/component (arithmetic) | Notes |
   | --- | --- | --- |
   | 1 s (wake precedent, NOT proposed for global status) | 86,400 | High disk/AV/SSD churn; avoided for component status |
   | 10 s | 8,640 | Not the recommended cadence |
   | 30 s (proposed supervisor / lower bound for model_runtime) | 2,880 | Optional, off by default, approval required |
   | 60 s (proposed upper model_runtime cadence) | 1,440 | Optional, off by default, approval required |

   These counts are arithmetic only; actual wakeups, write failures, coalescing,
   and bytes/disk impact require Phase 9 measurement. Transition-only publication
   with heartbeat disabled is the lowest-cost default.

### 3.2 Reader/observer side

- **Directory enumeration:** one bounded listing per provider invocation; caps
  proposed 128 entries, 16 candidates, 64 temps; over-limit fail closed without
  unbounded work. Cost depends on directory size and filesystem/AV state; normal
  directory expected to hold only a few files but accumulation at cap is bounded.
  No measurement claimed.
- **Path safety/ACL/reparse checks:** may require OS calls per component/file;
  exact API and cost unverified; bounded by candidate/entry caps. Fail closed if
  check unavailable.
- **Read bytes:** capped at 64 KiB + sentinel; normal records are much smaller
  (exact typical size requires later measurement). Read-only one-shot open; on
  sharing/denial returns `UNKNOWN` immediately, no retry/backoff.
- **Strict JSON parse + duplicate-key hook:** linear in read bytes; bounded by
  64 KiB and depth 4; parser must avoid quadratic/recursion abuse; over-limit
  rejected. Cost bounded by design, exact microseconds/milliseconds unverified.
- **Schema/allowlist/identity/freshness validation:** loops bounded by list cap
  50 and fixed keys; cheap relative to parsing; optional anchor adds constant
  arithmetic. Exact cost unverified.
- **HealthSnapshotBuilder/CLI rendering:** existing diagnostics work unchanged
  except one provider read; no extra SQLite/network/model calls added by
  transport. CLI process startup dominates fixed Python/Click startup in typical
  CLI runs; U-8 removes unnecessary update-check import/thread when approved, but
  no speed value is claimed.

### 3.3 Cleanup (optional owner-only, U-7)

- Bounded scan/delete work (proposal max 64 entries per run), same component
  directory only, no reparse follow, never reader-triggered, non-fatal failures.
  Cost bounded; Windows deletion of open/scanned temp may fail transiently and
  is ignored/no-retry. No benchmark values; future Phase 9/8 verification.

### 3.4 Memory/parser/resource safety

- Reader must not read > cap into memory; pre-size checks; no unbounded
  recursion; depth/collection/string caps; errors redacted. Multiple candidates
  limited (≤16) but invalid/over-limit/dir over cap fail closed early so hostile
  fixtures cannot force unbounded work. One CLI invocation is short-lived; no
  background reader cache/thread.
- Writer serialization copies bounded source; never copies prompts/outputs/
  transcripts/raw exceptions. No accumulating in-memory status history.

---

## 4. Performance risks and mitigations (PROPOSED)

| Risk | Mechanism | Proposed mitigation | Verification |
| --- | --- | --- | --- |
| Publisher blocks request path | Calling export/serialize/write/lock during synchronous inference or streaming callbacks | Lifecycle-owned publisher hook/timer/off-path transition worker; snapshot copy only off hot path; no engine/GPU/network calls; publication failure non-fatal; never hold registry lock during disk I/O | PF-1/PF-2; code audit + latency benchmark + stack/call audit |
| Registry lock contention | Frequent `snapshot()`/`observe()`/`filter()` contention under concurrent requests | Low-frequency/transition-only off-path calls; bounded ≤50–64 copy; no reader/publisher `observe`/mutations; optional heartbeat off by default | PF-1/PF-2; concurrency profile with/without publisher |
| Disk/SSD/AV churn | High-frequency heartbeat/temp churn/rapid failed replaces | Heartbeat off by default and low cadence only if approved; transition-only default; single temp+replace; failure non-fatal/no spin; avoid wake's 1 s cadence for global status | PF-5; write-count instrumentation; FI-W04/FI-W17 |
| CLI diagnostics slowdown | Extra file I/O/reparse/ACL checks/candidate validation + existing update-check thread/import | Bounded caps/one-shot reads; normal dir small; U-8 skip update-check thread for exact health names; no polling/retry; missing dir fast `UNKNOWN` | PF-3/PF-7; timing/trace benchmark; S31–S33 tests |
| Hostile file/resource exhaustion | Oversized/deep/many files slow parse/listing | Pre-parse size cap; capped read; depth/list/string/dir/candidate/temp caps; fail closed early; redacted errors | PF-3/PF-4/PF-8; L01–L08, S12–S13 tests |
| Shutdown hang/leak | Non-daemon thread or slow I/O during close | Optional heartbeat/worker stop/join within existing grace; non-blocking bounded shutdown; non-fatal last publication or skip and age stale | PF-6; E05–E06/W40–W41 experiments |
| Cleanup blocking runtime/SSD | Large stale/temp cleanup on startup/shutdown/hot path | Bounded per-run cap (64), own component only, owner-only, off hot path, non-fatal; no reader cleanup | PF-8; cleanup fixtures/Windows race tests |
| Durability vs latency tradeoff | Aggressive fsync on every write could add latency; no fsync risks power-loss truncation | Choose/approve explicit flush policy; benchmark actual cost; never claim durability not tested; reader always fail-closed on truncation/parse error | PF-10; Windows power-loss experiment FI-W06 optional/approved |
| Model routing/residency regression | Transport accidentally calls model/engine/GPU or status consumed by router | Pure read-only copy, no inference/loading/GPU/init/endpoint probe; router unchanged; invariant tests; offload constants unchanged | PF-9; N15–N18/P01–P09 tests |

---

## 5. Preservation of model routing, offload, and interactive performance

**Mission 16 invariants remain unchanged:** no automatic re-arm, no recovery
execution, no resume of unknown outcomes, no memory expiration changes
(`ttl_days=0.0` unchanged; status freshness is never memory/session TTL), no
privilege escalation, no security-policy changes, no automatic deletion of user
data. Status changes must never be used as a performance shortcut or
authorization to load/infer/evict models or schedule work.

This design changes none of the following verified behavior; future
implementation must prove invariance:

- **Default/main model:** 4B (`qwen3.5:4b`) remains default/main.
- **Fast lane:** 2B (`qwen3.5:2b`) remains gated and off by default; never
  enabled as a side effect of status or diagnostics.
- **Explicit-only:** 9B (`qwen3.5:9b`) remains explicit escalation only; no
  automatic escalation, speculative preload, or status-driven upgrade.
- **Measured GPU offload:** `engine/offload.py::MEASURED_OFFLOAD` remains
  `qwen3.5:2b=25`, `qwen3.5:4b=0`, `qwen3.5:9b=20`; no runtime mutation API and
  no profile change from status publication.
- **Scheduling/residency:** CPU/GPU/RAM/VRAM-aware scheduling and residency
  behavior unchanged; no extra model load/unload/swap, no GPU initialization, no
  endpoint probe, no status-triggered eviction.
- **Streaming responsiveness:** status publication/read must never execute on
  the token streaming path or block event loop/request handler; no synchronous
  status file I/O inside inference callbacks.
- **No blocking interactive path:** status is on-demand read-only diagnostics
  and off-path owner publication; failures skip/return `UNKNOWN` without
  affecting chat/ask/serve requests or model outcomes.

---

## 6. What must be measured in a future authorized Phase 9

Until measured, do not state any 7H.3 timing, CPU, memory, disk, startup, or
latency number as fact. Future benchmark plan must record exact hardware/OS/
Python/filesystem/AV state and report distributions (not only averages),
separating:

1. Owner export/serialize/validate vs temp write vs replace vs lock time; with
   real ModelHealthRegistry populated ≤50/64 models; confirm off-hot-path.
2. Request/streaming latency and routing/model-selection diffs with transport
   disabled vs enabled (and optional heartbeat disabled/enabled if approved).
3. Reader valid/invalid/oversize/over-cap/denied/many-candidate fixtures:
   wall/CPU/peak memory; confirm one-shot/no-retry/no-creation.
4. CLI health/diagnostics end-to-end startup and read cost, plus update-check
   thread/network/cache trace with/without U-8 exemption.
5. Heartbeat cadence write counts/bytes and shutdown join timing; Windows AV/
   sharing behavior with approved experiments.
6. Cleanup duration at cap and under handle contention; no hot-path execution.
7. Verify no engine/model/GPU calls and unchanged offload/routing invariants via
   call/stack instrumentation and existing tests unchanged.

Only after these measurements and explicit user/owner acceptance may proposed
budgets be finalized; any failure should block enablement or lead to disabling
optional heartbeat/publication rather than adding request-path blocking.

---

## 7. Approval and completion statement

All acceptance criteria, caps, cadences, and limits referenced here are
PROPOSED and require approval (U-1, U-2, U-5, U-6, U-7, U-8, overall
implementation authorization). No performance value was fabricated, no benchmark
was run, and no code/test/config was changed. Existing routing/offload behavior
is documented from verified repository facts and must remain unchanged.
`jarvis-phase16` was untouched.

**DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED. NO USER
APPROVAL HAS BEEN ASSUMED.**
