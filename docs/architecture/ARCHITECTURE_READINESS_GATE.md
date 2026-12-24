# Architecture Readiness Gate

**Mission 15 - read-only cross-document architecture audit.**

**Status: READINESS AUDIT COMPLETE - NOT READY FOR IMPLEMENTATION.**
**Design documents are complete as designs; this audit does not authorize implementation.**
**No production code, configuration, model placement, speech setting or live process was changed.**

Audit date: 2026-12-18. Evidence labels: **M** measured (recorded),
**S** source/document audit fact, **P** proposal/design recommendation,
**E** estimate/unverified assumption. A design statement is evidence that a
decision was proposed, not evidence that it works.

## 1. Executive verdict

**Verdict: NOT READY FOR IMPLEMENTATION.**

The architecture is substantially designed and the documents are usable as a
design baseline, but implementation is blocked by specific, verified issues:

1. The session contract is not internally consistent on the terminal event
   for cancellation (`TURN_FAILED(reason=canceled)` vs a future
   `TURN_CANCELLED`), and the same contract text mentions both.
2. The current source has two incompatible session stores and a broken
   `/v1/sessions` import; the design names a canonical store adapter but has
   no concrete data migration or rollback mapping.
3. Context ownership overlaps between the contract (`SessionHandle`/
   `TurnRunner`), Mission 10/12 (Context Broker), and the Memory Engine
   retrieval API. One ownership rule must be written before coding.
4. `WakeSupervisor` is attributed to `speech/_assistant_loop.py` in several
   design documents and ledgers; the class is actually in
   `speech/_wake_supervisor.py`. `LocalResponder` is the class in
   `_assistant_loop.py`.
5. Critical decisions A-F remain unresolved or unapproved. Several are
   measurement-dependent (inference concurrency, routing quality gates,
   swap/headroom numbers, retry budgets) and several require explicit user
   approval (high-impact confirmation override, external idempotency policy,
   audio reopen vs re-arm, durable action records, retention, language).
6. The migration sequence in the master plan has overlapping phase
   boundaries (admission in P1/P2/P3, Action Runtime in P2/P5, Context Broker
   in P2/P4, supervisor in P2/P6). This audit supplies a dependency-ordered
   sequence, but it is not yet approved.
7. GATE 0 is not passed: Mission 9a physical calibration, physical voice-turn
   latency baseline, physical wake/STT acceptance (2.0-55/2.0-56), STT
   candidate comparison, barge-in contention and the optional 4B GPU repeat
   are still pending. The voice loop is **YELLOW - NOT READY**.
8. No local evidence supports Uzbek speech support. STT can request a language
   or auto-detect, but Kokoro's language map has no Uzbek voice prefix and no
   Uzbek/mixed-language quality measurements exist.

Documentation existence and doc-guard tests do not pass a readiness gate.
The exact next mission is **Mission 16 - Architecture Remediation and Decision
Sign-Off** (documentation-only), with the Mission 9a physical run performed by
the user in parallel. No implementation mission is authorized until the exit
criteria in Section 10 are met.

## 2. Audit scope, baseline and method

- Repository: `C:\Users\i7\AppData\Local\OpenJarvis\src`, branch `main`, HEAD
  `debe66644223943788c843e1c5341b3e421c9f10`.
- Initial working tree (S): 573 changed/untracked paths - 327 modified,
  246 untracked, 0 other; no stashes. This tree was already dirty before
  Mission 15. No commit, reset, checkout, stash, revert or cleanup was run.
- Scope: read requirement/reference documents, all Mission 9b-14 design
  documents, master plan, Mission 9a P0 report, calibration procedure,
  production routing notes, performance architecture, voice audit, ledgers,
  and cited source interfaces. Source was read only.
- Not done: no model load/unload, no `MEASURED_OFFLOAD` edit, no STT/TTS/wake
  or audio configuration change, no downloads/installs, no listener/server/
  Ollama start/stop/restart, no Windows setting change, no physical hardware
  validation claim, no P0 closure, no implementation.
- Read-only source checks used: class/function locations via text search,
  constant/failure-category reads, shutdown hook reads, session-store and
  route reads, stream-bridge/channel/confirmation reads, speech language
  mapping reads.
- This audit does not have permission to approve product/security decisions
  on the user's behalf. Recommendations in
  [IMPLEMENTATION_DECISION_REGISTER.md](IMPLEMENTATION_DECISION_REGISTER.md)
  remain proposals until explicitly approved.

## 3. Document inventory

| Document | Mission / role | Audit result |
|---|---|---|
| `docs/architecture/UNIFIED_SESSION_CONTRACT.md` | Mission 9b session/event contract | Present; authoritative for identity, events, cancellation; internal terminal-event ambiguity |
| `docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md` | Mission 10 runtime | Present; overlaps context/action/supervisor boundaries and misattributes `WakeSupervisor` |
| `docs/architecture/INTELLIGENCE_ROUTING_DESIGN.md` | Mission 11 routing | Present; measurement gates are explicit; open thresholds and swap/headroom numbers |
| `docs/architecture/UNIFIED_MEMORY_CONTEXT_DESIGN.md` | Mission 12 memory/context | Present; ownership and open policy choices remain |
| `docs/architecture/ACTION_RUNTIME_DESIGN.md` | Mission 13 actions | Present; classification/approval/idempotency decisions are not approved |
| `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md` | Mission 14 supervisor | Present; reliable design baseline; stats/thresholds/open recovery policies remain |
| `docs/architecture/OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md` | Consolidation and roadmap | Present; status is architecture design complete, implementation not started; phase overlaps need resolution |
| `docs/architecture/OPENJARVIS_P0_BENCHMARK_REPORT.md` | Mission 9a P0 evidence | Present; physical items still open/unverified |
| `docs/architecture/OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md` | Physical calibration | Present; user participation required |
| `docs/architecture/production-routing.md` | Phase 14 routing/offload notes | Present; records `MEASURED_OFFLOAD` and sticky/explicit-escalation policy |
| `docs/architecture/jarvis-performance-architecture.md` | Mission 8 performance audit | Present; measured vs unmeasured gaps recorded |
| `docs/architecture/OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md`, `OPENJARVIS_IMPLEMENTATION_ROADMAP.md`, `OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md` | prior system audits/roadmap | Present |
| `JARVIS_VOICE_AUDIT.md` | Missions 4-8 voice audit | Present; overall verdict **YELLOW**; physical acceptance still required |
| `JARVIS_DEV_PROGRESS.md` | progress ledger | Present; additions through Mission 14 and master plan (paragraph 82) |
| `JARVIS_DEFECT_REGISTRY.md` | defect/architecture-finding registry | Present; 2.0-73 through 2.0-83 plus earlier P0 entries |
| Mission 9c architecture review documents | required "if present" | **ABSENT** - no Mission 9c review documents exist in `docs/architecture` or elsewhere; the only `9c` mention is the unrelated `P0-9c` verifier-health entry in the defect registry |

## 4. Cross-document traceability matrix (25 items)

Classification is about implementation readiness, not whether a design is
good. `REQUIRES MEASUREMENT`, `REQUIRES USER DECISION`, `CONFLICT` and
`MISSING` block implementation readiness until resolved. `PARTIALLY
CONSISTENT` means the target contract is usable but current implementation or
ownership wording must be finished before coding.

| # | Item | Authoritative doc(s) | Required interface / invariant | Owning component | Dependencies | Acceptance tests (later) | Current implementation status (S) | Verified conflicts / gaps | Classification |
|---|---|---|---|---|---|---|---|---|---|
| T01 | Session identity | 9b §2.1-2.2, §2.6; M10; Master | `SessionRegistry.create/resume/get/list/close/close_all`; opaque `session_id`; `scope_key_hash`; surface scope; states `ACTIVE/CLOSING/CLOSED` | Session Registry + canonical SessionStore adapter | T02; decision A-stateless; canonical-store migration; scope-key policy | Opaque ID has no PII; one registry entry per active scope; channel/webhook/server round-trip same session; `/v1/sessions` create/list/get/delete works | Voice token only; `server/session_store.py` and `sessions/session.py` both exist; `/v1/sessions` imports missing `openjarvis.sessions.store` (2.0-73/74) | C-03, C-04, C-05; decision A | **PARTIALLY CONSISTENT** |
| T02 | Turn identity and ordering | 9b §2.1, §2.3, §4.4; M10; M14 | `turn_id`, per-session monotonic `turn_seq`, `active_turn_id`; new turn cancels previous before work; `is_current(turn_id, turn_seq)` | SessionHandle + TurnRunner | T01; T04/T05; decision A terminal event | `turn_seq` reusable only monotonically; supersede cancels old turn first; exactly one terminal event; stale turn cannot append context or start action | `SessionToken`/`is_current` exist in `speech/_voice_session.py`; no turn ID across server/channel/CLI (2.0-78) | C-02, C-05 | **PARTIALLY CONSISTENT** |
| T03 | Event envelope and ordering | 9b §3.1-3.5; M10; Master | Envelope fields; 15 known events; broker-assigned per-session `seq`; validation; bounded subscriber queues; terminal dedup by `event_id` | Session Event Broker | T02; T23 privacy projection | Reject unknown/oversize/bad-enum events; per-session `seq` strict; stale `turn_seq` dropped; duplicate terminal dedup; concurrent SSE/WS isolation | Global `EventBus`; `AgentStreamBridge` subscribes by type with no request/session/turn filter (`server/stream_bridge.py`, 2.0-76); no broker | C-02 terminal vocabulary; C-08 EventBus privacy wording | **CONFLICT** |
| T04 | Cancellation scopes and propagation | 9b §4.1, §4.2, §4.6; M10 §4.3; M13; M14 | Hierarchical `CancellationScope(reason, requested_at, deadline)`; precedence shutdown > session > turn > interruption; stage hooks across capture/STT/LLM/TTS/playback/memory/tools | TurnRunner/CancellationScope + stage owners | T02; T05; voice/server/tool adapters | Precedence test; cancel at every stage; no transcript/audio/tool start after cancellation boundary; deadline vs cancel event distinction | Ad hoc `cancel_event`, voice token; no shared scoped cancellation | C-02 | **PARTIALLY CONSISTENT** |
| T05 | Fencing tokens | 9b §4.3-4.4; M13; M14 | Generation/turn fence checked before side-effect boundaries; late results dropped; permit charged until return/reap | TurnRunner + ResourceLeaseManager | T02, T04 | Stale result cannot mutate session, play audio, write memory, start an action or publish terminal event; orphan counted | Voice session-level token only | Aligned by design | **CONSISTENT** |
| T06 | Context ownership | 9b §2.4; M10 §2.1/§3; M12 §4 | Context Broker alone assembles model-facing prompt within token budget; SessionHandle owns snapshot; Memory Engine owns retrieval; TurnRunner owns turn context | Context Broker (assembly/budget), Memory Engine (retrieval), SessionHandle (session snapshot) | T02, T07, T08; decision D | No direct prompt builder outside adapter; budget and truncation digest; retrieved slice labelled untrusted; session snapshot isolation | Four prompt assembly sites (`agents/_stubs.py`, `server/routes.py`, `agents/jarvis.py`, `speech/_assistant_loop.py`); `RequestMemoryProvider` caps only; no shared budget (2.0-83) | C-04 ownership overlap | **CONFLICT** |
| T07 | Memory read/write authority | M12 §2-8; 9b §2.4, §4.2; M10 | `Memory Engine.retrieve/rank` and `write_receipt/read_back`; surfaces never write directly; completion extraction via broker `TURN_COMPLETED` dedup by `turn_id` | Memory Engine | T03, T06, T08 (background admission), T22 (shutdown flush); decision D | Layer isolation; explicit-approval-only preferences; read-back failure returns not-saved; duplicate turn ignored; trust/status filter; TTL/deletion honored | `FactStore`/service/recall/conflicts partial; extraction on `CHAT_EXCHANGE_COMPLETED` with no turn dedup/read-back; voice not wired (2.0-80) | Decision D open: episodic shape, embeddings, extraction trigger, approval UX, TTL, doc trust | **PARTIALLY CONSISTENT** |
| T08 | Inference admission | M10 §4.1/4.2/4.6; M11 §3.6; M14 §4.4; 9b §5 | `acquire(turn, model, deadline)` queue; bounded; running + orphan slots; default `max_inference_concurrency=1` until measured; deadline/BUSY | Residency Governor + admission queue | T02, T04, T05; measurement of concurrency and memory headroom | Concurrent turn with default 1 never overlaps generation; queue bounded; wait counts against deadline; orphan permit stays charged; typed BUSY | No admission queue; callers call engine directly; voice ignores router (2.0-79) | Decision C default and queue policy need measurement/approval | **REQUIRES MEASUREMENT** |
| T09 | Model residency | M11 §3.6; M10; M14 §6 | One large generative model resident; single load/evict queue; governor owns preferred model/keep-alive; probe TTL 5 s; unknown != loaded; memory-pressure refusal; `MEASURED_OFFLOAD` read-only | Residency Governor | T08; decision C/F model-service boundary | No parallel load/evict; no mid-turn swap; 9B never speculatively preloaded; RAM-pressure refusal; constant asserted 2B=25/4B=0/9B=20 | `prefer_model`/keep-alive caller-owned; `engine/offload.py` constant verified; health probe exists; no governor | Decision C; decision F model-service-control boundary | **CONSISTENT** |
| T10 | Routing decisions | M11 §3-5; Master; production-routing.md | Per-turn decision: `brain_role/model/reason_code/confidence/applied/escalation`; session pin; 2B hard-excluded from arithmetic/proof; 9B explicit only; fast lane off until measured gate | Dialogue Orchestrator + Residency Governor policy | T08, T09; fixed prompt-set quality measurements; decision C | `applied` reflects actual model; pinned-unavailable explicit error; arithmetic never 2B; 9B only on explicit escalation; disclosure fields recorded; fast-lane quality gate proven before enable | `IntelligencePipeline._route` advisory (`"applied": False`, `intelligence/pipeline.py:373-377`); `TieredRouterPolicy` exists; voice uses startup model | Missing 2B/4B fixed prompt-set quality, per-turn prefill, swap latency, 4B GPU repeat; decision C | **REQUIRES MEASUREMENT** |
| T11 | Action classification | M13 §3, §9 | Classifier returns `read_only/reversible/state_changing/high_impact`; unknown -> `state_changing`; runtime may raise but never lower tool minimum | Action Runtime | T14 capability/taint; decision E shell allowlist | Table-driven class tests; unknown tool state-changing; only allowlisted shell reads read-only; target sensitivity escalates; existing gates still run | Tool spec `requires_confirmation` and confirmation `risk_category` exist; no shared action taxonomy | Decision E: shell allowlist, verifier inventory, plan criteria | **REQUIRES USER DECISION** |
| T12 | ActionRecord lifecycle | M13 §2.1-2.2, §4; Master; 9b events | Authoritative `ActionRecord` (`action_id`, `objective`, class, permission state, execution state, deadline, evidence, verification, failure reason, confirmation ID); events join by `action_id`; execution != verification | Action Runtime | T02, T11, T14, T21; decision E durability/retention | Every action has a record; write-ahead before state-changing effect; execution success and verification are separate; crash leaves unknown/needs-verification state; no false spoken success | `OperationReceipt`/`HistoryStore`/`core/verification.py` partial; no ActionRecord (2.0-81) | Decision E: durability, verification coverage, retention, plan acceptance authorship, target locks | **REQUIRES USER DECISION** |
| T13 | Idempotency | M13 §6, §9 | Ledger key `(session, turn, step, tool, canonical_args)`; in-flight claim; target lock; external systems without idempotency key reported unknown/possibly executed | Action Runtime + idempotency ledger | T12, T14; decision E | Same key executes once; concurrent surfaces target-locked; ambiguous effect never auto-retried; retry only after read-back proves no effect and approval valid; provider idempotency key sent when available | `may_retry`/`retry_can_duplicate_effect` exist in `core/failures.py`; no idempotency ledger | Decision E external idempotency and retention | **REQUIRES USER DECISION** |
| T14 | Permission and confirmation | M13 §3, §4.3; Master; `security/confirmation.py` | Existing gate sequence preserved; ConfirmationRecord bound to tool + canonical args + exact target; expiry; high-impact requires per-action human approval; recognized voice text/command alone never authorizes high-impact | Action Runtime + ConfirmationBroker/security gates | T11, T12; decision E | Deny/expire blocks with receipt; changed args cannot reuse approval; duplicate consume fails; high-impact cannot be auto-approved or disabled by `enforce_tool_confirmation`; audit joins action/confirmation IDs; voice command text alone blocks high-impact | `ConfirmationBroker` TTL 300 s, canonical binding and capabilities/taint/audit exist; enforcement depends on tool flags and config; no high-impact class (2.0-81) | C-07; decision E high-impact flag override | **REQUIRES USER DECISION** |
| T15 | Audio device leases | 9b §5.1-5.4; M10; M14 §7, §9 | `ResourceLeaseManager.acquire/release/renew` for mic/speaker; owner/PID/heartbeat; wake lock reused as cross-process lease; typed RESOURCE_BUSY; no direct device opens | ResourceLeaseManager + Voice Engine adapter | T01, T04; decision F reopen policy | Two owners rejected; stale lock/heartbeat recovered safely; lease released on turn/session/shutdown/crash; CLI voice and wake cannot double-open mic; disarmed never auto-rearmed; barge-in releases speaker | Wake runtime has process lock/state; CLI `VoiceSession` opens mic outside lock (2.0-77); no shared lease | Decision F: reopen vs explicit re-arm | **PARTIALLY CONSISTENT** |
| T16 | Concurrency | M10 §4; M11 §3.6; M13 §6; M14; 9b §5 | Per-session serial turn admission; bounded queues; global limits; one inference admission policy; target locks for actions; no unbounded threads | SessionHandle (per-session), Residency Governor (inference), Action Runtime (target), Task Supervisor (limits) | T02, T08, T13; actor runtime measurement | Same session never runs two turns concurrently; queue caps visible; concurrent sessions stay within limit; action target lock; backpressure counted, no hidden queue growth | No central admission/turn/action limits; server/thread pools ad hoc | Actor runtime choice (`asyncio` vs threads) and pool sizing need measurement | **REQUIRES MEASUREMENT** |
| T17 | Deadlines | 9b §4.2, §4.6; M10 §6; M13 §4.4; M14 §4.5 | `deadline_at = min(surface, session, caller)`; stage timeout = `min(stage_budget, remaining)`; monotonic clock; check before and after awaits; no stage starts with remaining <= 0; bounded cleanup grace | TurnRunner + stage owners + Task Supervisor | T02, T04, T08 | Monotonic deadline test; each stage times out under remaining budget; stage with remaining <= 0 never starts; timeout emits `TURN_FAILED(reason=deadline_exceeded)` with stage; cleanup grace bounded; model load charged to deadline | Subprocess/coordinator timeouts exist, no shared deadline propagation | Concrete cleanup grace and per-stage defaults still config decisions | **PARTIALLY CONSISTENT** |
| T18 | Retry budgets | M14 §4.6; M13 §4.6; 9b §4.6; `core/failures.py` | Failure class/retry safety; bounded attempts/backoff; crash-loop cap; cancellation does not consume retry budget; effectful ambiguous failure no auto-retry; new turn for retry | Task Supervisor policy + Action Runtime/coordinator | T14, T17, T19; fault-injection timing | Safe read retries stop at budget; effectful timeout/write unknown never auto-retries; cancel does not charge budget; exhausted budget classifies and notifies; confirmation not reused | `classify_failure`, `may_retry`, `retry_can_duplicate_effect` and bounded coordinator recovery exist; runtime-wide budgets proposed only | Retry numbers need fault-injection/timing measurement (M14 open Q8) | **REQUIRES MEASUREMENT** |
| T19 | Orphan accounting | 9b §4.3; M14 §4.4; M13 §4.6 | Orphan record (`turn_id`, stage, start, deadline); inference permit/lease stays charged until return/reap; `orphan_hard_timeout`; late result discarded; numeric metrics; subprocess terminate where supported | Task Supervisor + Residency Governor permit accounting + Action Runtime | T05, T08, T18 | Blocking fake backend outlives cancel: permit stays charged; hard timeout releases accounting without claiming stopped; late token/audio/action result discarded; subprocess tree terminated where supported; snapshot shows orphan count | No orphan accounting; existing container cleanup only; no admission permits yet | `orphan_hard_timeout` value and retention policy open (C-09) | **PARTIALLY CONSISTENT** |
| T20 | Supervisor ownership | M14 §2, §4; M10 §2.1; Master | One Component Registry and lifecycle (`start/stop/health/snapshot`); supervisor observes/classifies/acts but does not become data-flow participant; no live process control assumed | Task Supervisor | T17, T18, T19, T25 | Single registry; dependency-ordered start; dependency failure disables dependents cleanly; idempotent stop; privacy-safe snapshot; no second lifecycle manager | No runtime supervisor; `WakeSupervisor` is wake-turn policy only (`speech/_wake_supervisor.py`); `agents/manager.py` stale tick; `server/app.py` shutdown local | C-01 misattribution; C-05 naming; C-06 phase overlap | **CONFLICT** |
| T21 | Recovery | M14 §6-8; M11 §3.7; M13 §4.6 | Failure classes 1-5 mapped to `core/failures.py` categories; model/audio/session recovery; class 5 fail-closed; no auto-resume of side effects; audio recovery disarms and notifies | Task Supervisor + component owners | T09, T12, T15, T20; decisions C/F | Failure-matrix fault injection with fakes; model load failure explicit not silent swap; audio loss disarms and never auto-rearms; actor rebuild from snapshot/journal without duplicate action; corrupted store fails closed preserves evidence | Per-component fallbacks exist (`faster_whisper` cuda->cpu, wake retry, stale tick overtake, coordinator); no unified recovery | Decision F: audio reopen, model-service control, integrity repair, disabled-component UX | **REQUIRES USER DECISION** |
| T22 | Shutdown | M14 §9; Master; `server/app.py` | Ordered shutdown: stop admission -> cancel active scopes -> stop/join background -> close audio/release leases -> flush stores -> final lease/voice state; idempotent; bounded grace 0.25 s / drain 10 s defaults; report survivors as orphaned | Task Supervisor + host/surface lifecycle | T15, T19, T20, T21 | Double shutdown safe; no new work admitted; active turns get terminal events; workers joined within bounds; survivors reported; stores consistent; no claim non-interruptible call stopped | `server/app.py` has `_MANAGED_SHUTDOWN_GRACE_SECONDS=0.25` and `_MANAGED_SHUTDOWN_DRAIN_SECONDS=10.0`; shutdown is server-local; daemon/voice not unified | Grace/drain configurability and runtime defaults open (M14 Q1) | **PARTIALLY CONSISTENT** |
| T23 | Telemetry and privacy | 9b §3.5, §6.3; M10 §4.8; M14; Mission 9a `SAFE_FIELDS` | Numeric/enumerated allowlist fields only; no transcript/audio/prompt/tool content/facts/secrets; `privacy_class` handling; legacy EventBus mirror sanitized, non-blocking; sensitive events not exported/persisted to telemetry | Telemetry + Session Event Broker | T03, T20 | Allowlist schema test; events/snapshots/telemetry contain no content/secrets; sensitive payload never mirrored; slow subscriber cannot block turn; redaction scan passes | Voice numeric diagnostics and telemetry exist; global EventBus carries legacy content-capable events and has no contract schema allowlist; new broker absent | C-08 mirror-wording ambiguity; existing EventBus must stay legacy-only | **PARTIALLY CONSISTENT** |
| T24 | Migration and rollback | Master §11-12; M10 §8; M12 §10; M13 §8; M14 §11 | Strangler behind off-by-default flag; parity old/new; one authority per state; additive data migrations; per-phase exit evidence; rollback to old path with no data loss; no `MEASURED_OFFLOAD`/default changes without evidence + approval | Architecture lead + each component owner | Gate 0; decisions A-F; all phase dependencies | Flag-off preserves existing behavior/tests; flag-on parity harness; rollback restores old path with no split state; each phase's acceptance tests pass; offload constant unchanged; no production default changed without approval | Nothing implemented; master plan gives P0-P7 order but overlapping phase scopes and no per-phase data rollback detail for dual session stores | C-06 phase overlap; C-03 session-store migration missing detail | **PARTIALLY CONSISTENT** |
| T25 | Component Registry and lifecycle ownership | M14 §4.1, §4.3; M10 §2.1; Master | Component record: `component_id`, kind, `start/stop/health/snapshot`, state, heartbeat, failure history, retry budget, dependencies, policy ref; duplicate registration rejected; disabled visible with reason | Task Supervisor | T20, T22 | Duplicate registration rejected; dependency order enforced; failed dependency leaves dependents disabled; snapshot stable; only one registry exists; no content fields | None; lifecycle ad hoc per component | C-05 duplicate names/ownership; C-06 skeleton ambiguity | **CONFLICT** |

## 5. Verified conflicts and ambiguities

Each item is a source/document audit fact unless marked otherwise. "Verified"
means reproduced in the current tree; it does not mean fixed.

### C-01 - `WakeSupervisor` source attribution is wrong (S) - CONFLICT
- **Actual source:** `class WakeSupervisor` and `class RecoveryOutcome` are in
  `src/openjarvis/speech/_wake_supervisor.py` (lines 36 and 90).
  `class LocalResponder` is in `src/openjarvis/speech/_assistant_loop.py`
  (line 1399).
- **Wrong citations:** `OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md` line
  537 says `speech/_assistant_loop.py` `WakeSupervisor`; the Mission 14
  progress entry (`JARVIS_DEV_PROGRESS.md` paragraph 81.1) and
  `JARVIS_DEFECT_REGISTRY.md` entry 2.0-82 cite the same wrong location.
  Mission 10/14 design wording also uses the wrong owner file in the wrap
  list.
- **Impact:** an implementer would modify or wrap the wrong file and miss the
  bounded-retry policy object in `_wake_supervisor.py` (which explicitly has
  no auto-rearm and no direct device acquisition).
- **Resolution:** correct citations in the master plan/ledger and record a
  documentation defect; implementation still targets `_wake_supervisor.py`.

### C-02 - Terminal event for cancellation is inconsistent (S) - CONFLICT
- `UNIFIED_SESSION_CONTRACT.md` §3.2 defines 15 events with terminal alphabet
  `{TURN_COMPLETED, TURN_FAILED}` and states cancellation maps to
  `TURN_FAILED(reason=canceled|deadline_exceeded)`.
- The `INTERRUPTED` row (same table, around line 480) says the terminal event
  is `TURN_FAILED`/`TURN_CANCELLED`; the ordering diagram (line 506) has only
  `TURN_COMPLETED | TURN_FAILED`.
- The `TURN_COMPLETED` row contains a stale wording "emit `TURN_FAILED`/
  `TURN_FAILED` reason canceled"; `TURN_CANCELLED` occurs in the open
  question and master plan lines 246/671 but is not one of the 15 events.
- Mission 14 F9 uses `TURN_FAILED(reason=shutdown/process_lost)` while the
  contract's reason examples list cancellation/deadline codes; reason codes
  need one closed enum.
- **Impact:** producers, broker validation, UI and tests cannot implement a
  single terminal-state machine until one vocabulary is chosen.
- **Resolution:** Decision A1 in the decision register. Recommendation:
  retain the 15-event schema and use `TURN_FAILED` with closed `reason`
  (`canceled`, `deadline_exceeded`, `shutdown`, `process_lost`, etc.) for the
  first implementation; add `TURN_CANCELLED` only as a versioned schema
  revision, never as an undocumented alias.

### C-03 - Current session state is split and `/v1/sessions` is broken (S) - CONFLICT
- Two independent stores exist: `src/openjarvis/server/session_store.py`
  (`SessionStore` for channel sessions, SQLite) and
  `src/openjarvis/sessions/session.py` (`SessionStore`, cross-channel
  persistent sessions with consolidation/decay).
- `src/openjarvis/server/api_routes.py` lines 608 and 622 import
  `openjarvis.sessions.store`, which does not exist; the routes catch broad
  exceptions and return empty/500-style results. Defect 2.0-73 records this;
  2.0-74 records the two-store split.
- The contract (9b §2.5, §6.1) says "SessionStore (canonical)" and "the second
  store must map to canonical session", and the master plan matrix has a row
  for it, but no concrete table/column mapping, migration, conflict rule or
  rollback is written.
- **Impact:** implementing Session Registry on top of the current stores would
  create three session identities or lose channel history/webhook session state.
- **Resolution:** Decision A + Phase M1 in the migration sequence: fix the
  route to the existing canonical store first, make the channel store an
  adapter or keyed projection of canonical `session_id`, and write an
  additive, backed-up migration with an off-by-default adapter flag.

### C-04 - Context ownership overlaps (S) - CONFLICT
- 9b §2.4 gives Session context (history, surface preference, permission
  posture, memory scope, channel destination) to `SessionHandle`/session store,
  and Turn context (input, fenced payload, "memory-retrieval slice", model/
  route, deadline, token, actions, pending confirmation) to TurnRunner.
- Mission 10 §2.1 says Context Broker owns "single assembly of system
  identity, session history, retrieved memory, summaries, tool schema; token
  budget and truncation digest; untrusted-content fencing".
- Mission 12 §4 says Context Broker is the only component assembling
  model-facing context and lists retrieved memory slice as an input; its
  retrieval section gives Memory Engine retrieval/ranking authority.
- 9b §4.2 describes a "Memory retrieval" stage inside turn execution.
- **Impact:** without one written arbitration, implementation will either put
  retrieval inside Context Broker (violating Memory Engine authority), let
  TurnRunner assemble prompts (duplicating 2.0-83), or duplicate budget logic.
- **Resolution (proposed, Decision D1):** Context Broker owns assembly,
  ordering, token allocation, truncation digest and untrusted fencing;
  Memory Engine owns retrieval/ranking and returns a provenance-tagged slice;
  SessionHandle owns the session context snapshot; TurnRunner passes turn
  input/deadline and never assembles prompts.

### C-05 - Component names and envelope scope are not mapped (S) - AMBIGUITY
- The contract names `SessionRegistry`, `SessionHandle`, `TurnRunner`,
  `CancellationScope`, `ResourceLeaseManager`, `SessionEventBroker`.
- Mission 10 calls the per-session serial execution unit "Session actor" and
  groups "Session Registry + TurnRunner"; Mission 14 adds "Task Supervisor +
  Telemetry" and "Component Registry". The master plan uses both naming
  styles.
- **Impact:** duplicate classes/ownership, especially a second "session
  actor" mailbox and a separate lifecycle manager beside TurnRunner/Task
  Supervisor.
- **Resolution (Decision F1):** one canonical name per responsibility in the
  decision register; "Session actor" is renamed to TurnRunner + SessionHandle
  mailbox; no separate session actor class is introduced.

### C-06 - Master-plan phase boundaries overlap (S) - CONFLICT
- Master plan P1-4 includes "inference admission queue" while P2 builds
  "admission" and a "Residency Governor skeleton", and P3 applies routing.
- P2 includes "Context Broker wrapping `RequestMemoryProvider`" while P4 is
  "Context Broker all surfaces with token budget".
- P2 includes "Action Runtime wrapping `ToolExecutor`" while P5 is "Action
  Runtime depth".
- P2 includes "supervisor skeleton" while P6 is "Supervisor full policy".
- **Impact:** parallel work can create two admission implementations, two
  brokers or a supervisor skeleton that is not the later supervisor, and P1
  may start admission before the fencing/permit design is settled.
- **Resolution:** use the dependency graph and phase definitions in
  [IMPLEMENTATION_MIGRATION_SEQUENCE.md](IMPLEMENTATION_MIGRATION_SEQUENCE.md)
  (Phases M0A-M9). Skeleton/wrapper code can exist early only behind an
  off-by-default flag and must be the same single component completed later;
  no duplicate interface.

### C-07 - High-impact approval can be disabled by existing config (S/P) - CONFLICT
- `ACTION_RUNTIME_DESIGN.md` §3 states existing
  `security.enforce_tool_confirmation` can turn confirmation off for
  `requires_confirmation` tools, while the Action Runtime high-impact class
  "may not be silently downgraded by that flag"; it calls this an open
  conflict (§9 Q1).
- `src/openjarvis/security/confirmation.py` implements an interactive
  confirmation broker with TTL (300 s) and tool+canonical-args binding, but
  enforcement is wired to tool flags/config rather than an independent
  high-impact class (2.0-81).
- **Impact:** voice/channel/tool flows could execute irreversible actions
  with confirmation disabled, or a recognized stop/command phrase could be
  mistaken for approval.
- **Resolution:** Decision E1 - user approval required. Recommendation:
  high-impact actions are exempt from the disable flag and always require
  per-action human approval bound to exact action+target; recognized voice
  text alone never authorizes high-impact.

### C-08 - Legacy EventBus mirror privacy wording is ambiguous (S) - AMBIGUITY
- 9b §3.5 says a mirrored event "must already be privacy-classified/sanitized
  and must never carry transcript text or audio"; 9b §6.3 says sensitive
  events are not exported to external analytics and limits payloads.
- Existing `core/events.py` bus event payloads are not the new contract
  envelope and some legacy events have content-capable fields; `EventBus` is
  kept for legacy telemetry and tests.
- **Impact:** a naive mirror that forwards `privacy_class=sensitive` payloads
  (even non-transcript) to legacy subscribers could leak data or block turns.
- **Resolution:** Decision A5 - mirror only allowlisted numeric/enumerated
  fields, never forward sensitive payloads, never block producer, and keep
  EventBus as legacy-only. Document the exact mirror field allowlist before
  coding.

### C-09 - Orphan hard timeout and retention have no value or owner (S) - MISSING
- 9b §4.3 defines `orphan_hard_timeout` behavior but no value; Mission 14
  §4.4 requires orphan accounting and open Q9 asks retention/audit visibility.
- **Impact:** admission permit release, snapshot size and memory use on the
  16 GB host are undefined; a timed-out detached thread may be reaped from
  accounting while still running.
- **Resolution:** Decision B5/C6: choose a measured default under fault
  injection, retain numeric orphan records for a bounded retention period,
  and never use accounting release as proof the backend stopped.

### C-10 - Missing Mission 9c review documents (S) - MISSING
- Required list says "Mission 9c architecture review documents, if present".
  Directory and content search found no Mission 9c architecture review
  document. The only `9c` hit is `P0-9c` in the defect registry (verifier
  health registration), unrelated to an architecture review.
- **Impact:** no 9c review evidence can be credited to Gate 1; absence is
  recorded rather than assumed.
- **Resolution:** record as missing in the gate evidence; do not fabricate or
  substitute a document.

### C-11 - P0 physical evidence is incomplete (S/M) - BLOCKER, not doc conflict
- `OPENJARVIS_P0_BENCHMARK_REPORT.md` states physical calibration, physical
  voice-turn baseline, and physical wake/STT acceptance (2.0-55/2.0-56) are
  unverified; `JARVIS_VOICE_AUDIT.md` overall verdict is **YELLOW**, and
  `jarvis-performance-architecture.md` marks several timings **U**.
- **Impact:** GATE 0 fails; no latency/wake/STT/audio recovery claim may be
  made from docs or synthetic tests.
- **Resolution:** user performs the calibration procedure and physical
  acceptance run; record measured results before GATE 0 is reconsidered.

### C-12 - Language support is unverified for Uzbek/mixed speech (S) - EVIDENCE GAP
- `SpeechConfig.language` supports configured language/empty auto-detect;
  `src/openjarvis/speech/faster_whisper.py` accepts `language` and passes it
  to transcription; `src/openjarvis/speech/kokoro_tts.py`
  `_VOICE_PREFIX_TO_LANG` covers only a, b, z, j, f, i, p, h, e (no Uzbek
  prefix/voice evidence).
- No source, test, or doc evidence demonstrates Uzbek STT quality, Uzbek TTS
  voice support, mixed Uzbek/English handling, or detection quality.
- **Impact:** an Uzbek product claim would be false; a default-on language
  switch could silently break TTS or produce low-quality answers.
- **Resolution:** Decision D/voice language gate: do not claim Uzbek support;
  keep auto-detect/config behavior unchanged; require a separate fixed
  Uzbek/mixed prompt set, STT candidate comparison, TTS voice validation and
  user acceptance before any language feature is enabled.

### C-13 - 2B/4B/9B routing lacks required measurements (S/E) - MEASUREMENT GAP
- `MEASURED_OFFLOAD` is verified in `src/openjarvis/engine/offload.py`:
  2B=25, 4B=0, 9B=20; `docs/architecture/production-routing.md` records the
  4B CPU-only state and the 2B arithmetic limitation.
- Mission 11 requires fixed prompt-set quality, prompt/prefill per voice turn,
  swap latency with STT/TTS resident, concurrency and memory headroom before
  changing defaults. Those measurements are absent from the tree.
- **Impact:** fast-lane default, concurrency > 1 and any model/routing change
  cannot be justified; only design values (default concurrency 1, fast lane
  gated, 9B explicit-only) are safe.
- **Resolution:** keep current model placement and routing defaults; measure
  in a separate physical/benchmark mission before any threshold/default
  proposal.

## 6. Critical decisions A-F summary

Full options, recommendations, affected components, dependencies, required
tests and approval status are in
[IMPLEMENTATION_DECISION_REGISTER.md](IMPLEMENTATION_DECISION_REGISTER.md).

| Decision | Topic | Recommendation summary (not approved) | Status | Blocking gate |
|---|---|---|---|---|
| A1-A6 | Terminal event, envelope/ordering, stateless HTTP, EventBus migration, channel completion vs delivery, webhook canonical mapping | Keep 15 events; cancellation as `TURN_FAILED(reason=canceled)` with closed reason enum; single broker; explicit ephemeral session for stateless HTTP with no persistence unless requested; sanitized numeric mirror only; channel delivery separate from turn terminal; webhook maps `(sender_id, channel_type)` to canonical session | **A1/A2/A4 technically resolvable - pending owner sign-off; A3/A5/A6 require user approval** | GATE 1, GATE 2 |
| B1-B7 | Async vs sync cancellation, executor/to_thread limits, fencing, orphan watchdog, deadlines, action point of no return, logical cancel vs backend termination | Logical cancel + fence first; bounded worker pool and permit accounting; stale result rejection at side-effect boundaries; `orphan_hard_timeout` by measurement; deadlines at every stage; irreversible action point of no return marked before execution; never claim backend stopped | **B1/B2/B4/B6/B7 technically resolvable; B3/B5 need measurement + user approval** | GATE 1, GATE 2, GATE 3 |
| C1-C9 | Inference concurrency, Residency Governor, session-pinned routing, swap policy, 2B fast lane, 4B CPU baseline, 9B explicit escalation, overload, offload constant | Default concurrency 1 until measured; governor owns load/keep-alive; session pin unless explicit escalation; no mid-turn swap; 2B excluded from arithmetic/proof and fast lane off until quality gate; 4B remains CPU baseline; 9B explicit only; bounded queue + typed BUSY; `MEASURED_OFFLOAD` unchanged | **C1/C2/C4/C7/C8 need measurement/approval; C3/C5/C6/C9 technically resolvable recommendations** | GATE 2, GATE 3 |
| D1-D8 | Context ownership, token budget, episodic storage, preference approval, document trust, retention/deletion, extraction/dedup, read-back verification | Context Broker assembles, Memory Engine retrieves/writes; versioned budget config with truncation digest; reuse `Fact kind=event` until query need; explicit approval/revocation flow; document trust labels + delete propagation; explicit TTL policy; extraction batched via admission with turn dedup; write receipt + read-back required | **D1/D3/D7 technically resolvable; D2/D4/D5/D6/D8 need user approval/measurement** | GATE 1, GATE 2, GATE 3, GATE 4 |
| E1-E7 | ActionRecord durability, idempotency ledger, external idempotency limits, shell/tool classification, high-impact confirmation, plan approval authorship, injection boundaries/untrusted content/capabilities | SQLite write-ahead ActionRecord; unique ledger key + target lock; external no-key actions reported possibly-executed, never auto-retried; allowlisted shell reads only, otherwise state-changing; high-impact exemption from disable flag + per-action human approval, never voice command alone; deterministic acceptance criteria authored by deterministic verifier owner (not self-graded); preserve security gates and fence untrusted content | **E1/E2/E3/E4/E5 need explicit user/security approval; E6/E7 technically resolvable with security review** | GATE 2, GATE 4 |
| F1-F7 | Component registry ownership, retry/deadline authority, model-service control boundaries, audio reopen vs re-arm, integrity repair, shutdown order, recovery without duplicate actions | Task Supervisor owns registry/retry/deadline policy (delegates stage timeouts); no model process control (report class 4 only unless user approves otherwise); audio recovery disarms + notifies, explicit re-arm; integrity fail-closed + explicit repair tool; ordered idempotent shutdown reusing 0.25 s/10 s; recovery via snapshot/journal + verification before retry; no duplicate side effects | **F1/F2/F5/F6/F7 technically resolvable; F3/F4 need user approval** | GATE 1, GATE 2, GATE 4 |

## 7. Hardware and language realism

### 7.1 Host constraints (S/M as recorded; no new physical measurements)
- Windows laptop, 16 GB RAM, RTX 2050 4 GB, Intel 12 logical CPUs, local
  Ollama. The GPU is shared with STT/TTS and the desktop; the 4B is CPU-only
  in the current profile (`production-routing.md`; `engine/offload.py`).
- Theoretical GPU throughput is **not** sustained throughput. Measured
  evidence includes cold-load delays (5.7-15 s per Mission 11 notes), a 9B
  model that cannot fully fit (20/33 layers; ~3.76 GB VRAM) and a 4B
  CPU-only baseline. Thermal/power throttling is recorded in the Mission 8
  performance audit.
- CPU contention is real: STT, TTS, LLM inference, orchestration, event
  delivery, memory extraction/consolidation, background daemons and browser/
  server work share 12 logical CPUs and 16 GB RAM. Admission/concurrency > 1
  is a measurement question, not a design assumption.
- Resource estimates for new components (actors, broker, SQLite records,
  embeddings) are unmeasured on this host. Local embeddings or extra resident
  models must not be enabled until GATE 3 evidence exists.
- No physical mic/speaker/wake acceptance is claimed by this audit or by the
  design docs. Tests use fakes/synthetic inputs only.

### 7.2 Language strategy (S/E - no Uzbek support claim)
- Current `SpeechConfig` defaults include `language=""` (auto-detect path) and
  `faster_whisper.py` passes an explicit language option when provided.
  `configs/openjarvis/config.toml` has no `[speech]` section (read-only
  check), so effective defaults come from config models.
- Kokoro TTS in `src/openjarvis/speech/kokoro_tts.py` maps voice prefixes
  a, b, z, j, f, i, p, h, e only; no Uzbek voice/language prefix is present.
- **English:** supported by current STT defaults and Kokoro English voices;
  this is the only language with a plausible existing path, but physical
  quality/latency acceptance is still pending.
- **Uzbek:** not demonstrated. Whisper-family auto-detect may attempt it, but
  there is no fixed Uzbek prompt set, no measured WER, no mixed-language
  handling test and no validated Uzbek TTS voice. Response quality and
  code-switching are unmeasured.
- **Mixed English/Uzbek:** no detection or routing policy; should be treated
  as unsupported/unmeasured, with no automatic switch.
- **Policy for implementation:** keep current language behavior unchanged;
  expose language in contract events only as a measured field; require a
  separate user-approved language evaluation (STT candidate comparison, TTS
  voice check, mixed-utterance set, fallback message) before claiming Uzbek.
  No cloud fallback is assumed.

## 8. Complexity and reuse audit

### 8.1 Existing components to reuse (do not rewrite or delete in Mission 15)
| Existing component | Reuse as | Constraint |
|---|---|---|
| `speech/_voice_session.py` token FSM, `speech/_wake_supervisor.py` bounded retry/disarmed invariant | Voice adapter state mapping + wake supervision reference | Map token/generation into `session_id`/`turn_seq`/`turn_id`; do not create a second wake policy |
| `speech/_wake_runtime.py` process lock/heartbeat/stale-lock handling | Cross-process audio lease primitive | ResourceLeaseManager consults/shares this lock; no direct bypass |
| `speech/_conversation.py`, `_barge_in.py` fast predicates | Deterministic fast path + barge-in scope triggers | Keep semantics; no duplicate intent engine |
| `tools/_stubs.py` ToolExecutor gates/`cancel()`, `security/confirmation.py` broker, capabilities/taint/boundary scanners, audit | Action Runtime execution path and permission layer | Wrap, preserve gate order, no gate duplication |
| `core/failures.py` categories/retry helpers, `orchestration/coordinator.py` bounded recovery, `core/verification.py`, `core/execution.py`, `core/history.py` | Failure classification, bounded recovery, receipts/verification/audit join | Action Runtime owns action ID; no parallel retry logic |
| `memory/store.py`, `memory/service.py`, `memory/recall.py`, `memory/conflicts.py`, `memory/intelligence.py`, `memory/request_context.py` | Memory layers, retrieval, trust/TTL/conflicts; provider as adapter | Add layer/approval/read-back metadata additively; no transcript persistence |
| `core/events.py` EventBus | Legacy telemetry mirror only | Not the session broker; sanitized/non-blocking; preserve existing tests |
| `server/app.py` shutdown grace/drain constants, `agents/manager.py` stale tick, `engine/offload.py` read-only constant, `intelligence/model_health.py` probe | Shutdown bounds, stale recovery, placement constraint, health probe | No live process control; no offload change; no threshold change |
| `sessions/session.py` canonical SessionStore, `channels/turn.py` fencing/confirmation helpers, `server/stream_bridge.py` stream path | Canonical session base, channel security boundary, server adapter target | Fix route/import and eliminate split state; filter bridge by session/turn |

### 8.2 Duplication and overlap found (do not delete/refactor now)
| Duplicate / overlap | Evidence | Required decision before implementation |
|---|---|---|
| Two `SessionStore` implementations | `server/session_store.py` channel store vs `sessions/session.py` cross-channel store | One canonical identity; other is adapter/projection; data migration + rollback (Decision A6, Phase M1) |
| `/v1/sessions` broken import | `server/api_routes.py` imports missing `openjarvis.sessions.store` (2.0-73) | Fix to existing canonical store as first migration step, with route test |
| Prompt assembly in four places | `agents/_stubs.py`/simple, `server/routes.py`, `agents/jarvis.py`, voice `LocalResponder`; plus `RequestMemoryProvider` caps | Context Broker single assembler; Memory Engine retrieval adapter (Decision D1) |
| Legacy EventBus and new session broker | `core/events.py` global pub/sub vs 9b broker | Broker for contract; EventBus legacy telemetry-only; no dual authority (Decision A4) |
| Agent/coordinator/tool loops and session-expiry daemon | coordinator, `agents/jarvis.py`, inline agent loops; `daemon/session_expiry.py` vs store decay | Deep Brain calls Action Runtime; one runtime turn path; no second lifecycle/session-expiry owner |
| Routing selection paths | `TieredRouterPolicy`, advisory `IntelligencePipeline._route`, voice startup model, `prefer_model` callers | Residency Governor + Dialogue Orchestrator single applied decision (Decision C3) |
| Model-health/probe and residency reset paths | `intelligence/model_health.py`, `engine/ollama.py`, Mission 14 supervisor | Governor wraps probe; supervisor only observes health/reports |
| Telemetry paths | voice `_voice_telemetry` numeric diagnostics, generic telemetry, EventBus listeners | One allowlisted schema for contract events/routing/supervisor fields; no content |
| Supervisor-like logic | `WakeSupervisor` (wake turns), `agents/manager.py` stale tick, `server/app.py` shutdown, daemon loops | Task Supervisor policy/component registry; existing primitives wrapped, not duplicated (Decision F1) |
| "Session actor" vs SessionHandle/TurnRunner | Contract §2.5 vs M10 §2.1 | One name/owner; no duplicate mailbox class (C-05) |

Unnecessary-abstraction check (P): every new component must have one unique
responsibility and an existing owner it wraps. Proposed new components:
- **Session Registry / SessionHandle / TurnRunner** - identity, serial turn
  admission, lifecycle, journal. Do not also create a separate "session actor"
  class; the serial mailbox is inside SessionHandle/TurnRunner.
- **Session Event Broker** - ordered bounded delivery and validation. Do not
  rebuild EventBus features beyond legacy mirror.
- **Dialogue Orchestrator** - per-turn strategy/classification/escalation
  decision record. Do not put device I/O or prompt text in it.
- **Context Broker** - model-facing assembly/budget/fencing. Do not store
  transcripts or own retrieval storage.
- **Residency Governor + Router** - model choice, admission, load/keep-alive,
  pressure checks. Do not become a second health-monitor or process manager.
- **Memory Engine layer API** - retrieval/ranking/write verification/layers.
  Do not reassemble prompts or own session history.
- **Action Runtime** - action record, classification, approval, idempotency,
  verification/audit join. Do not reimplement security scanners.
- **Task Supervisor + Component Registry** - lifecycle/health/failure classes/
  retries/orphans/shutdown. Do not participate in turn data flow or control
  live OS/Ollama processes by default.

Any component without a unique responsibility in this list should be merged
into an existing owner rather than added.

## 9. Migration dependency graph (summary)

Authoritative detail is in
[IMPLEMENTATION_MIGRATION_SEQUENCE.md](IMPLEMENTATION_MIGRATION_SEQUENCE.md).
Order is derived from dependencies, not from the numerical P0-P7 labels.

```text
GATE 0 / Mission 9a physical (user) --- independent baseline evidence
M0A remediation/decision sign-off (docs only)
   |---> M1 canonical session identity + /v1/sessions + store adapter
   |         |---> M2 contract core: turn fencing, cancel scopes, leases, event broker, stream bridge filter
   |         |         |---> M3 Context Broker + memory read path
   |         |         |---> M4 admission + Residency Governor (measurement gate C)
   |         |         |         |---> M5 applied session-pinned routing (measurement gates)
   |         |         |---> M6 Action Runtime core (needs M3 for context + decisions E; full voice confirmations later)
   |         |         |---> M7 Supervisor registry/policy/orphans/shutdown (needs M2, M4, M6; F decisions)
   |         |         |---> M8 surface migration + parity + soak (needs M1-M7 + M0B)
   |         |---> M3.5 Memory write path (needs M3 + M4 admission; can build parallel to M5)
   |---> M0B physical calibration run (parallel with M0A/M1 once user available)

Critical path: M0A -> M1 -> M2 -> M3 -> M4 -> M6 -> M7 -> M8 -> GATE 0/3/5 acceptance.
Parallelizable: M3 and M4 after M2; M3.5 and M5 after M3/M4 prerequisites; M0B (user) with M0A/M1; M6 core can start after M2 and decisions E while M4 is measured, but activation waits for M3/M4.
```

M0A has no code. M1-M9 are implementation phases only after their gates
pass; the sequence document defines compatibility, data migration, rollback,
resource impact, failure conditions and acceptance gate per phase.

## 10. Readiness gates

A gate passes only on evidence, not on document existence or doc tests. No
gate is passed in Mission 15.

| Gate | Purpose | Required evidence | Pass criteria | Fail criteria | Responsible component | Physical user participation | Status (Mission 15) |
|---|---|---|---|---|---|---|---|
| **GATE 0 - Physical baseline** | Establish measured host/voice baseline | Mission 9a report with measured table + telemetry fields; completed calibration procedure; physical voice-turn latency baseline (`wake_to_confirm_ms`, capture, STT, LLM, TTS, playback, end-to-end); wake/STT acceptance 2.0-55/2.0-56; STT candidate comparison; barge-in contention; optional 4B GPU repeat; privacy check | Measured values recorded with host/model/config/date; physical acceptance signed by user; P0 items closed with evidence or explicitly accepted; voice verdict no longer YELLOW for physical path | Any required physical item unrun/unverified; synthetic-only result; P0 items open; voice loop still YELLOW | Voice Engine + Mission 9a measurement owner | **Required** - mic/speaker/wake calibration and physical acceptance | **NOT PASSED** (Mission 9a physical items pending, P0 not closed, voice YELLOW) |
| **GATE 1 - Architecture consistency** | Resolve cross-document conflicts before coding | Approved C-01..C-12 dispositions; corrected citations; single terminal-event vocabulary; single context/memory/action/supervisor ownership table; canonical session store migration map; updated master plan/component names; doc tests re-run | No open CONFLICT/MISSING item affecting implementation; one owner per state/interface; dependency sequence approved; docs consistent with source citations | Any unresolved conflict on terminal events, context ownership, session split, component naming, phase boundaries or missing 9c evidence treated as passed | Architecture lead + doc owners + Task Supervisor owner | Not required (document review); user approves product/security decisions | **NOT PASSED** (C-02, C-03, C-04, C-05, C-06, C-07, C-10, etc. open) |
| **GATE 2 - Contract readiness** | Make interfaces implementable and testable | Decisions A-F statuses approved; frozen envelope/schema and reason enum; TurnRunner/cancellation/deadline/lease/admission/ActionRecord/confirmation interfaces; idempotency/external-effect policy; budget/compression decisions; failure/retry classes; contract/interface tests defined | Every critical decision is APPROVED (not awaiting measurement/user approval where required); interfaces have fields, owners and acceptance tests; no open question blocks first phase; schema version and compatibility rule set | Any A-F item still "open", unapproved where user approval is required, or lacking acceptance test; undefined external idempotency/approval semantics | Session/TurnRunner, Action Runtime, Memory Engine, Residency Governor, Task Supervisor owners | User/security approval for A3/A5/A6, C defaults, D policy, E1-E5, F3/F4 | **NOT PASSED** (all A-F recommendations unapproved; several measurement-dependent) |
| **GATE 3 - Resource readiness** | Prove the design fits the 16 GB / RTX 2050 4 GB host | Measured admission concurrency (1 vs 2), fixed prompt-set 2B/4B/9B quality, per-turn prompt/prefill, swap latency with STT/TTS resident, RAM/VRAM headroom, model-load timings, background memory/extraction cost, 4B GPU repeat if profile reconsidered; `MEASURED_OFFLOAD` assertion | Measurements support chosen concurrency/caps/fast-lane/headroom defaults; no reliance on theoretical throughput; background work cannot starve interactive turn; offload constant unchanged unless evidence + approval | Missing quality/swap/concurrency/headroom data; reliance on estimates; proposal changes offload or defaults without measurement/approval | Residency Governor + dialogue/memory/supervisor owners + Mission 9a measurement owner | **Required** for physical latency/memory/thermal measurements | **NOT PASSED** (missing M11 measurements; concurrency/headroom unknown) |
| **GATE 4 - Security readiness** | Ensure permission, confirmation, untrusted content and privacy are safe | Approved high-impact override/confirmation policy; shell classification allowlist; injection/untrusted-content policy; capability/taint/boundary gate tests; confirmation binding/replay/expiry tests; privacy allowlist tests (no transcript/audio/prompt/tool content/facts/secrets); retention/deletion policy; integrity repair procedure | High-impact cannot be auto-approved or voice-command-authorized; existing gates preserved for all classes; event/telemetry/snapshot content-free tests pass; untrusted content fenced; retention/deletion approved; class 5 fail-closed with explicit repair | Any high-impact path bypassable by config/phrase; content in telemetry/events; unapproved retention/deletion or repair; injection boundary unverified | Action Runtime + security/confirmation/capabilities/audit + Memory Engine + Telemetry | Required for any physical confirmation UX and data-deletion validation | **NOT PASSED** (E1-E5 decisions, retention, injection/voice confirmation tests not approved) |
| **GATE 5 - Migration readiness** | Prove safe incremental migration and rollback | Approved dependency-ordered M0A-M9 plan; per-phase compatibility/interface/data migration/rollback/resource impact/failure conditions/acceptance; parity harness design; dual-store migration/backup/rollback proof; flag-off/flag-on rollback tests; no dual authority per state; `MEASURED_OFFLOAD` preserved | Each phase has entry dependencies, exit acceptance tests, explicit failure/kill criteria and verified rollback; no phase requires deleting existing data; old path remains default until parity passes; all earlier gates passed before behavior changes | Overlapping phase ownership; missing data migration/rollback; new path enabled by default before parity; no rollback or kill criteria; phase starts before prerequisite gate | Architecture lead + each component owner | Physical acceptance for voice baseline and any user-visible migration | **NOT PASSED** (master plan overlaps; dual-store migration missing; M0A/M0B and GATE 0-4 incomplete) |

No gate is passed in Mission 15. `tests/docs` passing only guards document
structure.

## 11. Blockers and required next action

**Blocking implementation now (ordered by prerequisite):**

1. **GATE 0 / Mission 9a physical** - user calibration run, physical
   voice-turn latency baseline, wake/STT acceptance 2.0-55/2.0-56, STT
   candidate comparison, barge-in contention, repeat 4B GPU measurement if
   profile is reconsidered. No physical claim until measured.
2. **GATE 1 / documentation remediation** - fix C-01, settle C-02, write
   C-03 canonical-store data migration, arbitrate C-04, map names C-05,
   re-cut phases C-06, resolve C-07/C-08, choose C-09 value/retention, record
   C-10 missing review and C-12/C-13 evidence gaps.
3. **GATE 2 / decisions A-F** - obtain owner/user approval for all
   user-approval items; freeze interfaces; no phase begins while a required
   decision is only "recommended".
4. **GATE 3 / measurements** - M11 fixed prompt-set, swap/prefill/concurrency/
   headroom measurements before changing routing/concurrency defaults.
5. **GATE 4 / security** - approve high-impact confirmation override,
   shell allowlist, external idempotency policy, retention/deletion and
   integrity repair; prove no content leaks and voice text cannot authorize
   high impact.
6. **GATE 5 / migration** - approve the dependency sequence, per-phase
   rollback and dual-store migration; document and test kill criteria.

**Final verdict: NOT READY FOR IMPLEMENTATION.**

**Exact next mission: Mission 16 - Architecture Remediation and Decision
Sign-Off (documentation-only).** It must produce approved updates to the
contract/design docs and decision register, and record the user-performed
Mission 9a physical run. Mission 16 must not implement production code. After
Mission 16, re-run this readiness gate; only then may a specific implementation
phase (starting with M1 canonical session identity) be authorized.

## 12. Standing constraints preserved

- No production source/config changes in Mission 15; only documentation and
  doc-guard tests.
- `MEASURED_OFFLOAD`: 2B=25, 4B=0, 9B=20 - verified unchanged in
  `src/openjarvis/engine/offload.py`; no placement proposal approved.
- STT/TTS/wake/audio settings and language behavior unchanged; no Uzbek
  support claim.
- No cloud/paid dependency or download/install; no live listener, `jarvis
  serve`, Ollama or Windows-setting change.
- No P0 closure; P0 is not closed; no physical mic/speaker/wake acceptance
  claim; voice loop remains **YELLOW - NOT READY**; `[compression]` remains
  **OPEN**.
- No commit/reset/checkout/stash/revert; the pre-existing dirty tree is left
  as found.
- Mission 15 docs and ledgers are UTF-8 without BOM; doc-guard tests are
  structural only and do not constitute gate approval.
