# Mission 7H.3 — Implementation Dependency Graph, Critical Path, and Approval Gates

**Final document status: DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED.
NO USER APPROVAL HAS BEEN ASSUMED.**

**Package status: CONDITIONALLY READY**

**Scope:** dependency graph, critical path, blockers, independent tasks,
optional/deferred components, interfaces, approval gates, and risk-ranked
implementation order for the proposed persistent runtime status transport
(Option A). This is a planning document only; no runtime code, tests,
configuration, dependency, lockfile, publisher, reader, validator, heartbeat,
Supervisor, Recovery, daemon, IPC, HTTP, or migration was created or modified.
No phase below is authorized for execution.

**Evidence labels:** **VERIFIED IMPLEMENTED** = observed existing repository
code in `C:\Users\i7\AppData\Local\OpenJarvis\src`, branch `main`, HEAD
`debe66644223943788c843e1c5341b3e421c9f10`; **PROPOSED** = planned future work
requiring approval; **NOT IMPLEMENTED** = absent; **NOT PRESENT** = underlying
subsystem absent; **REQUIRES RUNTIME VERIFICATION** = future experiment.

Cross-references:
[`MISSION_7H3_DECISION_REGISTER.md`](MISSION_7H3_DECISION_REGISTER.md) (U-1..U-8),
[`MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md`](MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md),
[`MISSION_7H3_TRANSPORT_DESIGN.md`](MISSION_7H3_TRANSPORT_DESIGN.md),
[`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md),
[`MISSION_7H3_SECURITY_THREAT_MODEL.md`](MISSION_7H3_SECURITY_THREAT_MODEL.md),
[`MISSION_7H3_PERFORMANCE_ENGINEERING.md`](MISSION_7H3_PERFORMANCE_ENGINEERING.md),
[`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md).
Prior unchanged docs:
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md),
[`MISSION_7H2_IMPLEMENTATION_ROADMAP.md`](MISSION_7H2_IMPLEMENTATION_ROADMAP.md),
[`MISSION_7H2_INTEGRATION_BLUEPRINT.md`](MISSION_7H2_INTEGRATION_BLUEPRINT.md),
[`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md).

---

## 1. Starting state and authorization gate

The Mission 7H.3 documentation package is `CONDITIONALLY READY`: architecture
decisions are reasoned and documented, but U-1 through U-8, overall
implementation authorization, and owner/schema/path/limit decisions remain
unapproved. There is no runtime-status implementation today (schema module,
validator, serializer, atomic publisher, file observer, provider adapter,
heartbeat, lock, CLI wiring, or failure-injection harness all NOT IMPLEMENTED).
Existing observability, model health, wake runtime, and guardrails are verified
existing components that must be preserved.

Nothing in this graph may start until **G0** is explicitly approved. No
approval is assumed by documenting the graph.

### Gate G0 — Overall authorization and decision sign-off (blocks all phases)

Required before ANY code/test/config change:

1. Explicit user/owner authorization of Mission 7H implementation scope.
2. Explicit resolution of **U-3** ownership: approve `jarvis serve` as the
   `model_runtime` owner candidate, confirm CLI processes do not publish, and
   confirm `supervisor` has no publisher until a genuine global Supervisor is
   implemented/approved.
3. Explicit resolution of **U-5** paths/limits/ACL/lock timeout (including
   whether model list parity is 50 or 64).
4. Explicit resolution of **U-6** single-owner rule, invalid-candidate
   fail-closed policy, ambiguity policy, and lock approach.
5. Explicit resolution of **U-1** stale thresholds/skew and whether the optional
   monotonic/boot anchor schema amendment is accepted (fallback B if rejected).
6. Explicit resolution of **U-2** heartbeat decision (off by default; whether
   enabled at all and exact approved cadence).
7. Explicit resolution of **U-7** cleanup horizon/scope/caps.
8. Explicit resolution of **U-4** preservation of `UNKNOWN`/`NOT_PRESENT`
   (or separate future Recovery subsystem approval, not in this scope).
9. Explicit resolution of **U-8** narrow CLI update-check exemption, if CLI work
   is to be included.
10. Approval of exact runtime touchpoints/module boundaries and test scope.

If any required decision is rejected/deferred, dependent phases are blocked or
must use the approved fallback; they must not assume the rejected option.

---

## 2. Phase dependency graph (PROPOSED; none authorized)

### 2.1 ASCII graph

```text
G0: explicit approvals (U-1..U-8, overall authorization, touchpoints)
 │
 ├── U-8 independent small CLI task (T8: update-check skip exemption)
 │      depends only on G0/U-8; no transport dependency
 │
 ├── T1: schema constants + strict validator/serializer/limits/redaction
 │      depends G0 (U-5/U-1 schema decision, optional anchor)
 │      │
 │      ├── T2: shared owner-side publisher primitives
 │      │      (identity/nonce/sequence, temp+atomic replace, lock/guard,
 │      │       non-fatal failures, bounded cleanup hook)
 │      │      depends G0 (U-5/U-6/U-7) + T1
 │      │      │
 │      │      ├── T3: conditional model_runtime owner hook in approved
 │      │      │      `jarvis serve` (off hot path, real registry snapshot,
 │      │      │      optional heartbeat only after separate U-2 approval)
 │      │      │      depends G0 (U-3) + T1 + T2
 │      │      │
 │      │      ├── T4: supervisor publisher — BLOCKED / not startable
 │      │      │      (no genuine global Supervisor; WakeSupervisor is not it)
 │      │      │      depends on future approved Supervisor implementation
 │      │      │
 │      │      └── T5: recovery publisher/source — BLOCKED / not startable
 │      │             (no durable Recovery Engine; U-4)
 │      │             depends on future approved Recovery subsystem
 │      │
 │      └── T6: read-only observer/validator/freshness + provider adapter
 │             depends T1 + G0 (U-1/U-5/U-6) and Windows path/ACL/reparse
 │             approach approved; can be built before/parallel with T2/T3
 │             using fixtures; integration with real owner waits T3/T6
 │             │
 │             └── T7: CLI/diagnostics wiring of approved provider adapters
 │                    (read-only, local-only; depends T6; U-8 may be separate)
 │
 ├── T8: U-8 narrow update-check skip (independent of T1–T7; G0/U-8 only)
 │
 ├── T9: failure injection / Windows robustness verification
 │      depends T1 + T2 + T6 (+T3 if model publisher enabled)
 │      (and optionally T8 for CLI local-only checks); uses test plan W/C/etc
 │
 ├── T10: performance/resource regression verification
 │      depends T1/T2/T3/T6/T7 (+T8 if applicable) and implemented transport
 │
 └── T11: runtime acceptance/enablement decision
        depends T1–T3/T6–T10 as applicable + all required gates/tests pass
        (T4/T5 remain blocked/deferred; enablement must not wait on or fake them)
```

### 2.2 Parallelism and independence

- **Independent:** T8 (U-8 CLI exemption) is independent of transport phases
  and may proceed as a separate small approved change while other work is
  blocked, but only after G0/U-8 and implementation authorization.
- **Can proceed concurrently once T1 exists:** T2 (publisher primitives, if
  owner/limits approved) and T6 (read-only observer/provider against fixtures)
  can be developed/tested in parallel after schema/validator contract is fixed.
- **Conditional/owner-dependent:** T3 only after U-3 approval; optional
  heartbeat sub-task only after separate U-2 cadence/enablement approval; if
  heartbeat is not approved, transition-only publication is the shipped path.
- **Blocked/deferred:** T4 and T5 cannot start because their real sources do not
  exist. Do not create a fake source/daemon or repurpose `WakeSupervisor`,
  operation receipts, workflow rows, or diagnostic events.
- **Sequential (critical):** approvals → T1 → (T2 ∥ T6) → T3 owner integration
  → T7 CLI/provider integration → T9 failure/Windows verification → T10
  performance verification → T11 acceptance. Integration tests needing real
  publisher require T3; T6 can be verified against fixtures earlier but end-to-
  end acceptance waits T3.
- **Not required to execute for enablement of limited scope:** T4/T5 (no
  source), optional heartbeat (off by default), optional explicit maintenance
  command (not approved/not required; owner bounded cleanup still requires
  U-7 approval), future components (not authorized). If any of these are not
  approved, they remain absent and the corresponding component stays `UNKNOWN`.

---

## 3. Interfaces and contract dependencies

These interfaces must be agreed/approved before dependent work; all are
PROPOSED and none exist yet. Names are illustrative boundaries, not mandated
module names (exact touchpoints require G0 approval).

| Interface | Producer → Consumer | Contract | Depends on | Must NOT do |
| --- | --- | --- | --- | --- |
| `RuntimeStatusDocument` (schema v1) | Owner adapter → Serializer/Validator/Reader | Exact 7H.1 v1 fields/limits/allowlist; optional approved provenance anchor if U-1 amended; no unknown fields | T1; U-1/U-5 | Add fields silently, default missing values, include secrets/forbidden fields |
| Export snapshot copy | Real source → Owner adapter | Read-only bounded copy from existing `ModelHealthRegistry.snapshot()`; truthful status; no engine/model/GPU/network calls | Existing source + T3/U-3 | Mutate registry/routing, trigger inference/loading/GPU/probe, synthesize availability |
| Publisher primitive | Owner adapter → status storage | Fresh identity/nonce/sequence, owner-only temp+atomic replace, bounded lock/timeout, non-fatal failures, optional cleanup hook | T2; U-5/U-6/U-7 | Direct final writes, retry/spin, clobber other instances, ACL repair/elevation, block hot path |
| Status file layout | Publisher/Observer ↔ Windows filesystem | `<get_config_dir()>/runtime_status/v1/<component>/<instance_id>.json` + `.tmp-*`; separate from `run/`; per-user ACL/reparse safety | G0/U-5; Windows checks | System-wide/elevated path, reuse wake files, arbitrary component names |
| Reader/validator result | Observer → Provider adapter | Validated fresh document or fail-closed `UNKNOWN`/stale/invalid/ambiguous with redacted detail; no partial/best-effort | T1+T6; U-1/U-6 | Return operational from existence/unknown/unverified, probe PIDs, poll/retry, create/delete/repair |
| Provider adapter | Observer → `HealthSnapshotBuilder`/CLI | Truthful component provider value/source/detail compatible with existing snapshot mapping; exceptions isolated; overall rules unchanged | T6+T7 | Promote status or alter overall `healthy` rules; call inference/registry mutations; fabricate Recovery |
| CLI local-only behavior | CLI group → observability commands | Health/diagnostics/reliability names skip update-check machinery when U-8 approved; no network/cache/write/background reader | U-8 + T8 (may be independent) | Disable update check globally, alter other commands, create/modify files |
| Optional heartbeat control | Optional approved owner worker → Publisher primitive | Off by default; re-evaluates real source truthfully; low cadence; non-fatal; join within grace; no inference/load/GPU | U-2 + T2/T3 | Run without approval/default, spin/retry, upgrade stale/unknown, block request/shutdown |
| Owner cleanup | Owner lifecycle → status storage | Bounded owner-only deletion own temp prefix + approved very old valid stale finals (24 h proposal/cap 64); never reparse/fresh/ambiguous/invalid/other dirs; non-fatal | U-7 + T2/T3 | Reader/CLI deletion, wildcard removal, follow reparse, tie to memory/session TTL |

---

## 4. Detailed phase/task dependencies (aligned with 7H.2 roadmap phases)

| Task/Phase | Scope | Explicit dependencies | Blocking decisions/gates | Entry criteria | Exit criteria | Status |
| --- | --- | --- | --- | --- | --- | --- |
| **G0** | Overall approval and U-1..U-8 resolution | None | All decisions | Documentation review complete (`CONDITIONALLY READY`) | Written user/owner approvals on record; no assumed defaults | BLOCKED (approval required) |
| **T1 / Ph1** | Schema constants, strict parser/validator/serializer, limits/redaction/allowlists, versions | G0; U-1 schema/anchor decision; U-5 limits | U-1, U-5; fallback if anchor rejected | Decisions approved; existing code untouched/read-only reviewed | Pure boundary functions pass A/L/R/S schema tests; no runtime wiring; no filesystem side effects | NOT IMPLEMENTED; not authorized |
| **T2 / Ph2** | Shared publisher primitives: identity/nonce/sequence, temp+replace, lock/guard, non-fatal error policy, bounded cleanup hook | G0; U-3/U-5/U-6/U-7; T1 | U-3, U-5, U-6, U-7 (U-2 only if heartbeat later) | T1 validator/serializer available; Windows failure plan approved | Unit/integration tests B/C/E/F/M partial pass in isolated roots; no runtime owner wired yet; no side effects outside test dirs | NOT IMPLEMENTED; not authorized |
| **T3 / Ph3** | Conditional `model_runtime` publisher hook in approved `jarvis serve` owner: lifecycle start/stop, off-path registry export, transition publish, optional heartbeat only if separately approved | G0/U-3; T1; T2; U-2 if heartbeat | U-3 explicit owner approval; U-2 if heartbeat; touchpoint approval | Owner approved; exact hook location/lifecycle approved; registry snapshot read-only contract fixed | Publisher exports real registry truthfully; request/streaming/model path unaffected; failure non-fatal; tests E/P/N model sections pass; optional heartbeat off by default unless approved | NOT IMPLEMENTED; not authorized |
| **T4 / Ph4** | Supervisor publisher | Future approved genuine global Supervisor implementation exists and owner/touchpoint approved; T1/T2 | No current source; U-3 no publisher; WakeSupervisor not global | Not satisfiable today | Must NOT start | **BLOCKED / DEFERRED** (source NOT PRESENT) |
| **T5 / Ph5** | Recovery publisher/source | Future approved durable Recovery Engine/store/domain/schema/owner; T1/T2 | U-4; no source; no receipts/workflow/events as recovery | Not satisfiable today | Must NOT start | **BLOCKED / DEFERRED** (source NOT PRESENT) |
| **T6 / Ph6** | Read-only file observer (bounded listing/read/validation/freshness/path/ACL checks) + provider adapter; fixture-driven | G0; T1; U-1, U-5, U-6; approved Windows path/ACL/reparse approach | U-1, U-5, U-6; Windows experiment authorization for checks | T1 validator contract; test fixture harness plan approved | A/F/H/L/M/R/S reader tests pass on fixtures; zero creation/modification/deletion/PID/engine/model calls; no background reader; `UNKNOWN`/unverified mapping truthful | NOT IMPLEMENTED; not authorized |
| **T7 / Ph7** | CLI/diagnostics wiring: pass approved providers to `collect_health_snapshot`; preserve output/truthfulness/read-only; U-8 may be separate but local-only checks tied here | T6; G0; U-3/U-4 provider policy; U-8 for exemption if included | U-8; touchpoint approval; provider scope approval | T6 provider available; existing CLI behavior understood | I/P-CLI/R/S CLI tests pass; no status/DB/network/cache writes; no green from unknown/absent; T8 behavior if approved verified | NOT IMPLEMENTED; not authorized |
| **T8 / U-8** | Narrow `_should_skip_update_check` exemption for exact `health`, `diagnostics`, `reliability-status`, `reliability-history` names | G0/U-8 and implementation authorization only (independent of transport) | U-8 | U-8 approved and CLI change authorized | Tests I06/S31–S33 confirm exact names skip; other commands unchanged; no global update-check disablement; existing CLI tests still pass | NOT IMPLEMENTED; not authorized |
| **T9 / Ph8** | Failure injection / Windows robustness verification: atomic replace sharing, crash/kill, locks/stale, AV/denied, ACL, reparse, Unicode/long/reserved/case paths, cleanup races, heartbeat shutdown | T1+T2+T6 (+T3 for real owner; T7/T8 for CLI checks); approved Windows test environment/experiments | U-5/U-6/U-7 Windows policies; experiment authorization; FI-W plan approval | Implementation phases ready; isolated Windows test env/recorded environment; test fixtures ready | W01–W44, C, F, M cleanup, E shutdown experiments pass; failures non-fatal/fail closed/no elevation/ACL repair; results recorded honestly; no unverified claims | NOT IMPLEMENTED; not authorized |
| **T10 / Ph9** | Performance/resource regression verification: publication/reader/CLI costs, memory, heartbeat cadence if enabled, cleanup boundedness, no hot-path/model/GPU/network/registry lock I/O | Implemented T1/T2/T3/T6/T7 (+T8 if applicable); approved performance benchmark plan/targets | U-2 cadence; U-5 limits; approved measurement method; PF acceptance | Transport implemented in isolated branch/worktree per future approval; benchmark harness approved | PF-1..PF-10 measured with recorded environment/approvals; no unmeasured performance claims; no routing/offload/streaming regression; acceptable or optional features remain disabled | NOT IMPLEMENTED; not authorized |
| **T11 / Ph10** | Runtime acceptance and enablement decision: verify all required tests/gates/approvals; decide enable/disable | T1–T3, T6–T10 as applicable; all required approvals/tests; T4/T5 not required if no source/keep UNKNOWN | G0 approvals; final user acceptance; outstanding risks accepted | All required gates passed; documentation/tests/results reviewed; no unresolved blocker for enabled scope | Explicit written enablement decision; limited scope/rollback/disable plan; Mission 16/routing invariants verified; any deferred/absent component remains `UNKNOWN` | NOT AUTHORIZED |

---

## 5. Approval gates along the graph

| Gate | When required | Blocking approvals/evidence | What must not proceed before gate |
| --- | --- | --- | --- |
| **G0** | Before any implementation/test/config change | Overall authorization + U-1..U-8 resolution (except decisions truly irrelevant to chosen scope, but no defaults assumed) + touchpoints | All tasks T1–T11 |
| **G1** | Before Ph1 code/tests | U-1 (thresholds/skew/anchor or approved fallback), U-5 (limits/schema caps) | T1 schema/validator/serializer implementation |
| **G2** | Before Ph2 publisher primitives | U-5 (path/limits/ACL/lock timeout), U-6 (single-owner/invalid/ambiguity/lock), U-7 (cleanup) | T2 implementation and any temp/final/cleanup behavior |
| **G3** | Before Ph3 owner hook | U-3 explicit owner approval; approved touchpoint/lifecycle; U-2 only for any optional heartbeat | T3 publisher hook / heartbeat |
| **G4** | Before Ph6 observer/provider and Ph7 CLI wiring | U-1/U-5/U-6; approved Windows path/ACL/reparse checks; U-3/U-4 provider scope; U-8 if CLI exemption included | T6/T7 code and wiring; U-8 only after G0/U-8 (can be separate) |
| **G5** | Before Ph8 experiments | Approved isolated Windows test environment/failure-injection plan; no AV/ACL elevation outside test scope | T9 experiments/fixtures |
| **G6** | Before Ph9 benchmarks | Approved measurement method/targets and environment; no fabricated values | T10 claims/budgets/enablement |
| **G7** | Before Ph10 enablement | All required tests/experiments/benchmarks passed and recorded; required safety/security/Mission-16/routing checks; explicit user/owner enablement acceptance | Any production enablement/default change |
| **G8** | Before any future T4/T5 or new component | Separate approved global Supervisor or durable Recovery subsystem design/implementation/owner/schema; schema extension approval; new tests | T4/T5/new components (currently blocked/not in scope) |

Rejected/deferred decisions stop dependent work; they do not default silently.
If optional heartbeat is not approved, no heartbeat is implemented/enabled and
transition publication + stale aging is the design. If anchor is not approved,
wall-only fallback with documented residual risk is used. If U-8 is not
approved, transport implementation continues only as separately approved; health
commands currently perform no PyPI/cache work by name filtering but still spawn
the top-level update thread unless skipped.

---

## 6. Risk-ranked recommended implementation sequence (future, if approved)

1. **Settle G0 decisions and schema/limits (T1/Ph1):** highest leverage; wrong
   schema/limits/path/identity contract propagates everywhere. Build strict
   validator/serializer/redaction/limits first with pure tests; no runtime
   wiring.
2. **U-8 independent CLI exemption (T8):** very low risk, narrow, independently
   testable; can be done in parallel/earlier once approved. No transport
   dependency.
3. **Read-only observer/provider against fixtures (T6/Ph6):** read-only, no
   owner/runtime mutation risk; validate fail-closed behavior, bounds, freshness
   (wall fallback or anchor per approval), ambiguity, read-only/redaction/path
   checks. Can run in parallel with T2 after T1.
4. **Publisher primitives (T2/Ph2):** isolated-file atomic/lock/identity/
   cleanup primitives with extensive crash/concurrency/Windows tests; no owner
   integration until safe. Risk: atomic replace/sharing/locks/ACL/reparse;
   mitigate with fail-closed/non-fatal and experiments.
5. **Approved `jarvis serve` model_runtime hook (T3/Ph3):** only after owner/
   touchpoint approval and primitives/observer proven; off hot path, no engine/
   GPU/network, failure non-fatal; optional heartbeat untouched unless separately
   approved (off by default).
6. **CLI/diagnostics provider wiring (T7/Ph7):** consumes observer/provider;
   preserve read-only/local-only/truthful output and overall `healthy` rules.
7. **Windows failure-injection verification (T9/Ph8):** validate sharing/AV/
   crash/kill/locks/ACL/reparse/Unicode/long paths/cleanup/shutdown; fix only
   within approved scope, never weaken security.
8. **Performance/resource verification (T10/Ph9):** measure off-hot-path cost,
   reader bounds, CLI local-only behavior, registry contention, optional
   heartbeat write volume, cleanup boundedness, routing/residency invariants;
   no fabricated claims or hot-path blocking.
9. **Enablement/acceptance decision (T11/Ph10):** explicit limited-scope
   acceptance with rollback/disable plan; leave absent sources (`supervisor`,
   `recovery`) `UNKNOWN`; keep optional/deferred features off/absent.
10. **Deferred/blocked:** Recovery (T5) only after a real durable Recovery
    Engine/store/domain/owner/schema is separately designed/approved; global
    Supervisor publisher (T4) only after a real global Supervisor is
    implemented/approved; new components only via approved schema/extensibility
    amendment. Do not execute these under 7H.3.

---

## 7. What can be implemented independently (when/if authorized) vs blocked

| Item | Can be implemented independently? | Conditions | Notes |
| --- | --- | --- | --- |
| T8 U-8 narrow CLI skip | YES, independent of transport | G0/U-8 approval + implementation authorization | Small CLI-only change; tests exact names/other commands unchanged |
| T1 schema/validator/serializer | YES after G0/U-1/U-5 | Pure module + tests; no runtime integration | Foundation for all transport |
| T6 observer/provider against fixtures | YES after T1/G0/U-1/U-5/U-6 | Read-only; test fixtures; Windows checks approach approved | Can parallel T2; no owner/CLI changes required for fixture tests |
| T2 publisher primitives | YES after T1/G0/U-5/U-6/U-7 | Isolated tests; owner not wired; cleanup policy approved | Can parallel T6; no runtime entrypoint change yet |
| T3 model_runtime owner hook | NO until U-3/G0 approval | Depends T1/T2; approved serve lifecycle touchpoint; optional U-2 only if heartbeat | Actual serve integration conditional |
| T7 CLI provider wiring | NO until provider/T6 and touchpoint approval | U-3/U-4 scope; U-8 only if exemption included | Must preserve existing CLI behavior/read-only |
| T9 Windows experiments | Conditional after implementation phases | Approved isolated test environment/plan | Cannot meaningfully validate absent implementation; some environment pre-studies possible only if approved |
| T10 performance benchmarks | Conditional after implemented transport/T3/T7 | Approved methodology/targets | Do not fabricate results; can benchmark pure T1/T6/T2 components earlier within approved scope |
| T4 Supervisor publisher | **NO / BLOCKED** | Requires real global Supervisor implementation/approval, nonexistent | Not WakeSupervisor; supervisor stays `UNKNOWN` |
| T5 Recovery publisher | **NO / BLOCKED** | Requires approved durable Recovery subsystem/store/owner/schema | Recovery stays `UNKNOWN`/`NOT_PRESENT`; never use receipts/workflow/events |
| Optional heartbeat | Optional; implement only after separate approval | U-2; off by default; re-evaluate real source; join within grace | Can ship without heartbeat (transition-only) if approved |
| Explicit maintenance command | Optional/deferred; not required | Separate approval/design | Never a substitute for reader read-only or tied to memory TTL |
| Future new components/schema v2 | Deferred/not authorized | New scope/schema approval + owners + allowlists/tests | Extensibility design only; no generic plugin/dynamic import |

---

## 8. Decision-to-task dependency trace (U-1 through U-8)

| Decision | Blocks/affects tasks | Critical dependency consequences |
| --- | --- | --- |
| U-1 freshness/skew/anchor | T1 validator, T6 observer/freshness, T9/H/W tests, T10 performance | Thresholds/anchor amendment must be approved before T1/T6 finalization; fallback wall-only documented if anchor rejected |
| U-2 heartbeat | Optional part of T2/T3; T9 shutdown/Windows; T10 cadence/performance | Not required for core transport if off/not approved; must remain off by default and reader never polls |
| U-3 ownership | T2/T3 owner hook, T6/T7 provider scope; G0/G3 | `model_runtime` owner conditional on serve approval; CLI never publishes; no Supervisor publisher; no new daemon |
| U-4 Recovery | T5 (blocked), T7 provider scope, T11 acceptance | Recovery stays `UNKNOWN`/`NOT_PRESENT`; no publisher; overall healthy remains unreachable via Recovery unless future subsystem approved |
| U-5 storage limits/paths/ACL/lock timeout | T1/T2/T6/T9/T10 | Paths/limits/ACL/lock policy block primitives/validator/observer; all values require approval |
| U-6 multiple instances/identity | T2/T6/T9/T10 | Identity/nonce/sequence, ambiguity/invalid fail-closed, no mtime/PID; lock approach requires Windows approval/tests |
| U-7 retention/cleanup | T2 owner cleanup, T9/T10 | Owner-only bounded cleanup after approval; reader never deletes; no memory TTL link |
| U-8 CLI update-check | T8; T7/T9/T10 CLI checks optional | Independent narrow task; without approval current no-PyPI-by-name behavior remains but thread/import not skipped; don't assume implemented |

---

## 9. Preservation requirements across all phases (non-negotiable)

- **Mission 16:** no automatic re-arm; no recovery execution; no resume of
  unknown outcomes; no memory expiration changes; `ttl_days=0.0` unchanged; no
  privilege escalation; no security-policy changes; no automatic deletion of
  user data; status freshness is never memory/session TTL.
- **Recovery honesty:** preserve `UNKNOWN`/`NOT_PRESENT`; never classify
  `operation_receipts`/workflow/events as recovery attempts (U-4).
- **Truthful health:** no health from existence; invalid/stale/ambiguous/
  oversized/denied/unknown/unverified never operational/green; overall
  `healthy` rules unchanged; real Supervisor/Recovery absent.
- **Model/routing/performance:** 4B default/main; 2B gated fast lane off by
  default; 9B explicit-only; `MEASURED_OFFLOAD` `qwen3.5:2b=25`,
  `qwen3.5:4b=0`, `qwen3.5:9b=20`; CPU/GPU/RAM/VRAM scheduling, streaming
  responsiveness, residency/swap behavior unchanged; no status path blocks
  interactive path; no model loading/inference/GPU init/endpoint probing/auto
  escalation/swaps; optional heartbeat off by default and low cadence if ever
  approved.
- **Scope discipline:** documentation only now; no runtime/tests/config/
  dependencies/lockfiles/prior 7H docs/`jarvis-phase16` changes; no
  staging/commit/reset/clean/restore/checkout/deletion.

---

## 10. Completion statement

This dependency graph is a planning document. The package remains
`CONDITIONALLY READY`; every implementation task is unauthorized/blocked
pending explicit approvals. No runtime code, tests, configuration, publisher,
reader, validator, heartbeat, worker, Supervisor, Recovery, daemon, IPC, HTTP,
or migration was implemented or changed. `jarvis-phase16` was untouched.

**DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED. NO USER
APPROVAL HAS BEEN ASSUMED.**
