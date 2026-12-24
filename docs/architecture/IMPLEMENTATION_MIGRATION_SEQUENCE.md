# Implementation Migration Sequence

**Mission 15 - dependency-derived implementation sequence (design only).**
**Status: PROPOSED SEQUENCE - NOT APPROVED - NO IMPLEMENTATION STARTED.**
**Mission 15 changes no production code or configuration.**

Date: 2026-12-18. This document resolves conflict C-06 (overlapping master-plan
phase boundaries) with a dependency graph. Order is derived from
dependencies, not from the numerical P0-P7 labels in the master plan. The
master plan remains the design consolidation until Mission 16 updates it.

**Mission 17 note (2026-12-18):** 16 user policy approvals are registered in
`FINAL_ARCHITECTURE_DECISION_REGISTER.md` §5 (A3, A5, B6, C5, C7, D4, D5, D6,
D8, E1, E2, E3, E4, E5, F3, F4) with implementation authorization **NOT
GRANTED**. Every other decision row, including A6, D3 and E6/E7, remains not
user-approved; measurements are incomplete and GATE 0–5 remain **NOT PASSED**.
This proposed sequence stays **NOT APPROVED / NO IMPLEMENTATION STARTED**: no
phase is authorized by the Mission 17 policy approvals alone, and each phase
still needs its remaining dependencies, measurement evidence, entry gate and
separate implementation authorization.

## 1. Rules for using this sequence

1. **No phase starts before its declared dependencies and entry gate pass.**
   Phase numbers are labels, not permission to start in order.
2. **Default off:** every migrated behavior stays behind an off-by-default
   flag until parity, rollback and phase acceptance tests pass.
3. **One authority per state:** a phase may wrap an existing primitive, but
   must not create a second session store, event bus, admission queue,
   ActionRecord store, prompt builder, supervisor or lifecycle owner.
4. **Data is preserved:** data migrations are additive and backed up; no
   phase deletes or rewrites user data without an approved retention/migration
   policy and a tested restore path.
5. **Standing constraints:** `MEASURED_OFFLOAD` 2B=25/4B=0/9B=20 stays
   read-only; no STT/TTS/wake/audio/language default change without evidence
   and explicit approval; no cloud/paid dependencies; no live listener,
   server, Ollama or OS setting changes in tests.
6. **Gates are evidence-based:** no gate passes because a document or doc
   test exists. Physical voice/audio acceptance is separate and user-run.
7. **Rollback is per phase:** each phase names the old path, the switch and
   the proof that old data/behavior remains intact.
8. **Kill criteria are explicit:** a phase is stopped or rolled back when its
   failure condition is observed; it is not "finished later" while enabled.

## 2. Dependency graph

```text
M0A docs remediation + decision sign-off (Gate 1, Gate 2 inputs)
M0B user physical baseline (Gate 0)  [independent; can run parallel with M0A/M1]

M0A ---> M1 canonical session identity + /v1/sessions + store adapter
             |
             +---> M2 contract core: session/turn fencing, cancellation scopes,
             |         leases, event broker, stream-bridge filter
             |         |
             |         +---> M3 Context Broker + memory read path
             |         |         |
             |         |         +---> M6 memory write path + safeguards
             |         |         |         ^
             |         |         |         | (background admission)
             |         |         +---------+----> M7 Action Runtime core
             |         |         |                   (needs M3 context + M4 admission + E approvals)
             |         |         |
             |         +---> M4 admission + Residency Governor
             |                   |
             |                   +---> M5 applied session-pinned routing
             |                   |         (measurement gates + C approvals)
             |                   |
             |                   +-----------> M7 (planning/admission)
             |                   |
             |                   +-----------> M8 supervisor full policy/recovery/shutdown
             |                                   (also needs M2 leases/fencing, M6, M7, F approvals)
             |                                              |
             +----------------------------------------------+---> M9 surface migration,
                                                                   parity, soak, rollout
                                                                   (needs M1-M8 + M0B)

M0B ---> M5 (physical baseline input) and M9 (physical acceptance)
```

Repository anchors for the phases (read-only references): canonical store
`src/openjarvis/sessions/session.py`; channel store
`src/openjarvis/server/session_store.py`; session routes
`src/openjarvis/server/api_routes.py`; stream bridge
`src/openjarvis/server/stream_bridge.py`; offload constant
`src/openjarvis/engine/offload.py`; confirmation broker
`src/openjarvis/security/confirmation.py`; tool executor
`src/openjarvis/tools/_stubs.py`; wake supervisor
`src/openjarvis/speech/_wake_supervisor.py`.

**Critical path:** M0A -> M1 -> M2 -> M3 -> M4 -> M7 -> M8 -> M9 ->
final gates (with M6 before M8 and M5 after M4 measurements).

**Parallelizable work:**
- M0A (doc remediation/decisions) and M0B (user physical baseline) are
  independent; user availability controls M0B.
- M3 (Context Broker/read path) and M4 (admission/Governor) can run in
  parallel after M2, provided they do not both create a lifecycle owner.
- M5 (routing) and M6 (memory write path) can be built in parallel after M3
  and the M4 admission interface exist; M5 activation waits for measurements
  and C approvals, M6 activation waits for D/E approvals and Gate 4.
- M7 core can begin after M2 and E approvals, but full activation waits for
  M3 (context/fencing) and M4 (planning admission).
- M8 policy can be designed alongside M6/M7, but its exit tests require them.

**Not parallelizable as separate implementations:**
- Admission queue: owned once by M4; M1/M2 may define lease/permit
  interfaces but must not implement a second queue.
- Context Broker: owned once by M3; M7/M9 must use it, not build a prompt
  path.
- Action Runtime: owned once by M7; M9 only adds surface adapters.
- Supervisor/Component Registry: owned once by M8; M2/M4 may implement local
  primitives but must not create a competing registry.

## 3. Phase overview

| Phase | Depends on | Primary affected components | Entry gate | Exit acceptance gate | Default state |
|---|---|---|---|---|---|
| **M0A** Architecture Remediation and Decision Sign-Off | Gate 1 conflict list; decision register | All Mission 9b-14 design docs, master plan, ledgers, decision register | Readiness audit complete | GATE 1 + GATE 2 approvals; approved decision records; docs/tests consistent | Docs only |
| **M0B** Mission 9a Physical Baseline | User available; calibration procedure | Voice Engine, P0 report, telemetry/diagnostics, STT/TTS/wake | Procedure reviewed; no live-process change required outside user run | GATE 0 pass; Gate 3 physical inputs recorded | No code change |
| **M1** Canonical Session Identity and API | M0A (A3/A5/A6); existing stores | `sessions/session.py`, `server/session_store.py`, `server/api_routes.py`, channel/webhook adapters, `channels/turn.py` | GATE 1 + A3/A5/A6 approved | M1 tests pass; no split session state; rollback tested; GATE 5 subset | Off-by-default adapter, old route/store preserved |
| **M2** Contract Core: TurnRunner, Fencing, Cancellation, Leases, Broker | M1; M0A (A1/A2/A4, B1/B2/B7, F1/F6 interface) | New Session Registry/TurnRunner/CancellationScope/ResourceLeaseManager/SessionEventBroker; `speech/_voice_session.py`, `_wake_runtime.py`, `server/stream_bridge.py`, `server/api_routes.py` WS, `core/events.py` mirror, `channels/turn.py` | M1 accepted; contract/interfaces signed off | Contract tests, fault-injection cancel/deadline/lease tests, no cross-talk; GATE 1/2 subset | Runtime path off by default; voice behavior unchanged; legacy path default |
| **M3** Context Broker and Memory Read Path | M2; M0A (D1); D2 budget measurement for final values | New Context Broker; `memory/request_context.py` adapter; prompt sites in `agents/_stubs.py`, `agents/simple.py`, `server/routes.py`, `agents/jarvis.py`, `speech/_assistant_loop.py` | M2 accepted; D1 signed off | Budget/truncation/fencing tests; no direct prompt builders outside adapter; parity old/new prompts where intended | Broker behind flag; old builder fallback |
| **M4** Inference Admission and Residency Governor | M2; M0A (C1/C2/C4/C6/C9, F3 boundary); measurement hooks | New Residency Governor/admission; `engine/ollama.py` (`prefer_model`, keep-alive), `engine/offload.py` read-only assertion, `intelligence/model_health.py`, `intelligence/model_catalog.py`, `learning/routing/tiered_policy.py` | M2 accepted; concurrency default 1 confirmed; F3 boundary approved | Single load queue, no mid-turn swap, pressure refusal, probe unknown, offload constant assertion; GATE 3 measurement plan | Governor behind flag; existing callers path default |
| **M5** Applied Session-Pinned Routing and Measurement Gates | M3, M4, M0B physical baseline; M0A (C3/C5/C7/C8 approvals) | Dialogue Orchestrator; `intelligence/pipeline.py`; `learning/routing/tiered_policy.py`; voice model selection; config/disclosure fields | M3/M4 accepted; measurements complete; C5/C7 approved | `applied` decision fields, stickiness, 2B arithmetic exclusion, 9B explicit-only, fast lane gated off until gate, pinned-unavailable error; GATE 3 | Routing change behind flag; 2B fast lane off default |
| **M6** Memory Write Path and Safeguards | M3, M4 (background admission); M2 (TURN_COMPLETED broker); M0A (D3-D8 approvals) | `memory/store.py`, `service.py`, `extractor.py`, `recall.py`, `conflicts.py`, `intelligence.py`; broker completion consumer; voice/channel extraction wiring | M3/M4 accepted; D approvals recorded | Layer isolation, approval-only preferences, read-back failure, dedup by turn, TTL/deletion, trust labels, background priority; GATE 4 + GATE 3 | New write path behind flag; old extraction path preserved/disabled only after parity |
| **M7** Action Runtime Core | M2, M3, M4; M0A (E1-E5 approvals, E6/E7 security review) | `tools/_stubs.py`, `agents/executor.py`, `agents/jarvis.py`, `orchestration/coordinator.py`, `security/confirmation.py`, `security/capabilities.py`, `core/execution.py`, `core/verification.py`, `core/history.py`, `core/failures.py`, channel/voice confirmation adapters | M2/M3/M4 accepted; E approvals recorded | Classification, ActionRecord write-ahead, idempotency, confirmation binding, high-impact approval, honest verification, failure matrix, plan criteria tests; GATE 4 + GATE 2 | Wrapper behind flag; existing ToolExecutor gates default until parity |
| **M8** Task Supervisor Full Policy, Recovery and Shutdown | M2, M4, M6, M7; M0A (F1-F7 approvals) | New Task Supervisor/Component Registry; `speech/_wake_supervisor.py` registration, `speech/_wake_runtime.py`, `speech/_assistant_loop.py` audio hooks, `agents/manager.py` stale tick, `server/app.py` shutdown, daemon components, integrity/audit/memory stores | M2/M4/M6/M7 accepted; F approvals recorded; C-01 citations corrected | Failure matrix, stress/soak with fakes, orphan accounting, audio recovery/disarm, shutdown bounds/idempotence, crash recovery without duplicate actions, fail-closed integrity; GATE 4 + GATE 5 | Supervisor policy behind flag; existing per-component behavior is fallback |
| **M9** Surface Migration, Parity, Soak and Controlled Rollout | M1-M8, M0B; all decisions approved | Voice loop/manager, CLI chat/voice, server HTTP/SSE/WS, channels/webhook, scheduler/daemon, telemetry, all adapters | M1-M8 accepted; GATE 0 pass; per-surface rollback plan reviewed | Parity old/new per surface, concurrent isolation, stress/soak, no cross-talk/no duplicate actions, privacy allowlist, bounded shutdown, rollback test per surface; physical acceptance user-run; all gates pass | Each surface flag off by default until its parity test passes; rollout one surface at a time |

## 4. Phase details

Each phase lists all required planning fields. Tests are future
implementation/fault-injection tests with fakes unless physical user
participation is named; none run in Mission 15.

### M0A - Architecture Remediation and Decision Sign-Off (documentation only)
- **Dependencies:** Mission 15 audit; Gate 1 conflict register C-01..C-12;
  decision register A1-F7.
- **Affected components/documents:** all Mission 9b-14 design docs, master
  plan, `ARCHITECTURE_READINESS_GATE.md`, `IMPLEMENTATION_DECISION_REGISTER.md`,
  this sequence, ledger/registry; no production source/config.
- **Compatibility:** no runtime change; existing design documents retain
  prior versions for comparison; decision records supersede conflicting
  wording only after approval.
- **Interface changes:** freeze names (SessionHandle/TurnRunner, Session Event
  Broker, Context Broker, Residency Governor, Action Runtime, Task Supervisor,
  Component Registry); freeze terminal event/reason enum; freeze context
  ownership and per-phase entry interfaces.
- **Data migration:** none.
- **Tests/evidence:** doc-guard tests; citation re-check; decision approval
  record with approver/date/evidence; explicit dispositions for C-01..C-12;
  updated conflict/traceability matrix.
- **Rollback:** documentation revision control; no data/runtime rollback
  needed; never erase the prior audit record.
- **Resource impact:** documentation/CPU only; no live services.
- **Failure conditions:** any conflict left open as "resolved by assumption";
  any user-approval decision marked approved without explicit user record;
  missing 9c treated as present; master plan/ledgers still contain known
  wrong citations.
- **Acceptance/gate:** GATE 1 and GATE 2 approval record; decisions needed by
  later phases marked APPROVED or phase remains blocked; Mission 16 re-runs
  readiness audit.

### M0B - Mission 9a Physical Baseline (user-run; no implementation)
- **Dependencies:** user availability; calibration procedure reviewed; M0A
  can proceed in parallel.
- **Affected components:** Voice Engine/current speech pipeline only as
  exercised by the user's physical run; P0 report, diagnostics/telemetry,
  voice audit/defect registry, calibration procedure.
- **Compatibility:** no code/model/config change; current STT/TTS/wake/audio
  defaults preserved; results recorded as evidence only.
- **Interface changes:** none to production; telemetry/measurement fields
  recorded per Mission 9a (`SAFE_FIELDS`) for later gates.
- **Data migration:** none; diagnostics are new measured records.
- **Tests/evidence:** actual calibration run; physical voice-turn latency
  baseline (`wake_to_confirm_ms`, capture, STT, LLM, TTS, playback, end-to-end);
  wake/STT acceptance 2.0-55/2.0-56; STT candidate comparison; barge-in
  contention; optional repeat 4B GPU measurement if profile reconsidered;
  numeric privacy check.
- **Rollback:** no production change to roll back; stop the user-run
  procedure and leave recorded evidence as-is.
- **Resource impact:** real mic/speaker/GPU/CPU and user time; no synthetic
  claim substitutes for it.
- **Failure conditions:** device unavailable, run incomplete, any physical
  item left unverified, voice loop remains YELLOW, or results recorded
  without host/config/date/model context.
- **Acceptance/gate:** GATE 0 passes only with completed measured evidence
  and user sign-off; GATE 3 gets physical input values.

### M1 - Canonical Session Identity and API
- **Dependencies:** M0A (A3 and A5 USER_APPROVED policies 2026-12-18; A6 not user-approved; canonical store choice; implementation NOT AUTHORIZED), Gate 1.
- **Affected components:** `sessions/session.py` canonical store;
  `server/session_store.py` channel adapter/projection; `server/api_routes.py`
  sessions routes; channel bridge/webhook identity mapping; `channels/turn.py`
  identity handoff; session expiry/decay path.
- **Compatibility:** existing channel store and route field shapes preserved
  behind an adapter flag where possible; old `/v1/sessions` behavior fixed to
  work, not silently changing response schema beyond documented fields.
- **Interface changes:** canonical `session_id` mapping for
  `(channel_type, sender_id)` and webhook; SessionStore adapter methods;
  `/v1/sessions` list/get/create/delete/close against canonical store;
  ephemeral-session policy hook (A3) exposed but persistence off by default.
- **Data migration:** back up store files; additive mapping/identity table
  and any session columns; dry-run row-count/conflict report; existing
  channel rows remain readable; no destructive rename/drop; no forced
  promotion of old channel rows to persistent canonical sessions without a
  documented mapping rule; old store retained for rollback.
- **Tests:** route import/CRUD; channel/webhook resolve same session;
  duplicate mapping/conflict report; migration dry-run/apply on a copy;
  rollback flag-off reads old store; no split dialogue state; auth/isolation
  tests; expiry/decay consistency.
- **Rollback:** turn adapter flag off; restore old store path/backup; new
  mapping rows ignored by old code; verify channel history and webhook
  mapping unchanged.
- **Resource impact:** low CPU/disk (SQLite, mapping table, backup copy);
  migration time proportional to row count; no model/audio cost.
- **Failure conditions:** duplicate session IDs across stores; lost channel
  history; webhook and channel disagree; route still returns empty due to
  missing import; rollback requires destructive edit; migration cannot be
  re-run idempotently.
- **Acceptance/gate:** M1 tests + migration/rollback report; GATE 5 subset;
  no production default switched until M2 parity.

### M2 - Contract Core: TurnRunner, Fencing, Cancellation, Leases and Broker
- **Dependencies:** M1 accepted; M0A (A1, A2, A4, B1, B2, B7, and F1/F6
  interface naming) approved; Gate 1 terminal vocabulary frozen.
- **Affected components:** new Session Registry/SessionHandle/TurnRunner/
  CancellationScope/ResourceLeaseManager/SessionEventBroker modules;
  `speech/_voice_session.py` and `_assistant_loop.py` voice adapter;
  `speech/_wake_runtime.py` process lease integration; `server/stream_bridge.py`
  and `server/api_routes.py` WS; `core/events.py` legacy mirror projection;
  `channels/turn.py`; server/channel adapters.
- **Compatibility:** old EventBus/AgentStreamBridge path remains default
  behind runtime flag; voice behavior and wake loop preserved for parity;
  existing `_run_turn(token)` token tests still pass; no model/prompt/action
  behavior change in this phase.
- **Interface changes:** `SessionRegistry.create/get/list/close/close_all/
  open_turn`; `SessionHandle` serial turn admission/context append;
  `TurnRunner` stage execution and terminal event; `CancellationScope`
  hierarchy/reason enum; `ResourceLeaseManager.acquire/release` mic/speaker/
  permit; broker envelope validation/per-session `seq`/bounded queues;
  legacy EventBus sanitized numeric mirror; stream bridge session/turn filter.
- **Data migration:** optional journal/event tables additive (if enabled);
  no rewrite of session history; broker in-memory by default; no existing
  event rows migrated.
- **Tests:** envelope/schema validation; exactly one terminal; monotonic
  `turn_seq`; supersede-before-start; stale-`turn_seq` drop; cancel at each
  stage with late result suppressed; deadline propagation; reservation
  lease conflict (CLI voice vs wake); stream bridge concurrent cross-talk
  test; double event delivery dedup; EventBus slow subscriber non-blocking;
  legacy tests unchanged.
- **Rollback:** flag off returns to current EventBus/stream bridge and voice
  path; leases release via existing wake lock; no session context migration
  to undo; journal tables remain unused/read-only.
- **Resource impact:** actor/queue locks, bounded worker pool and broker
  memory; low-to-moderate CPU; thread count measured against B2; no GPU/model
  load; no audio hardware changes.
- **Failure conditions:** cross-talk persists; stale output/action after
  cancel; terminal event emitted twice or cancel mapped inconsistently;
  broker subscriber blocks producer; lease deadlock or second owner; existing
  speech/server/channel tests regress; any `ContextVar`/context loss in
  worker; EventBus legacy tests fail.
- **Acceptance/gate:** M2 contract/fault-injection test suite; parity old/new
  for voice/server/channel event flows; GATE 1 contract consistency and
  GATE 2 interface tests pass for this scope; T01-T05/T15/T17 partial.

### M3 - Context Broker and Memory Read Path
- **Dependencies:** M2; M0A D1 approved; D2 tokenizer/budget measurement for
  final defaults (provisional budget config allowed only behind flag).
- **Affected components:** new Context Broker; `memory/request_context.py`
  (`RequestMemoryProvider`) adapter; prompt assembly in `agents/_stubs.py`,
  `agents/simple.py`, `server/routes.py`, `agents/jarvis.py`,
  `speech/_assistant_loop.py` (`LocalResponder`); memory retrieval adapter
  from `memory/recall.py`/service.
- **Compatibility:** old prompt builders remain default behind flag;
  RequestMemoryProvider behavior (trust/status/conflict filtering, char/fact
  caps) preserved through adapter; existing agent/server/speech tests pass.
- **Interface changes:** `ContextBroker.assemble(turn_context,
  session_context, tools, route, budget) -> messages + budget/truncation
  metadata`; Memory Engine `retrieve(query, scope, deadline) -> provenance-
  tagged slice`; tokenizer/estimator interface; untrusted-content fence hook.
- **Data migration:** none (read path); no memory writes changed; no prompt
  logs added.
- **Tests:** budget sum <= limit; protected current input never dropped;
  truncation digest counts; context-length error shrink/retry; retrieved
  slice treated as data and provenance-labelled; session snapshot isolation;
  legacy RequestMemoryProvider tests pass; no direct provider calls outside
  adapter; no transcript/prompt content in telemetry.
- **Rollback:** flag off returns to existing prompt builders and provider
  path; broker produces no durable data to undo.
- **Resource impact:** tokenizer CPU/RAM (model tokenizer may add load; use
  cached/estimator until measured); retrieval latency; no GPU model change.
- **Failure conditions:** prompt budget overflow; current input dropped;
  memory/prompt content leaks to telemetry; surface still assembles its own
  prompt when flag on; voice memory/context differs unbudgeted; parity
  regression on existing tests.
- **Acceptance/gate:** M3 budget/fencing/parity tests; T06 consistent;
  GATE 2 contract portion; GATE 3 tokenizer/cost measurement input.

### M4 - Inference Admission and Residency Governor
- **Dependencies:** M2 accepted; M0A C1/C2/C4/C6/C9 and F3 default boundary
  approved; measurement hooks from M0B/M11 plan; no routing default change.
- **Affected components:** new Residency Governor/admission queue;
  `engine/ollama.py` (`prefer_model`, keep-alive); `engine/offload.py`
  read-only assertion; `intelligence/model_health.py`;
  `intelligence/model_catalog.py`; `learning/routing/tiered_policy.py`
  policy interface; server/voice/channel/coordinator engine callers via
  adapter.
- **Compatibility:** wraps existing prefer-model/keep-alive/probe; callers
  keep legacy direct path behind flag until parity; `MEASURED_OFFLOAD`
  unchanged; 4B CPU-only and 9B explicit policy unchanged; default
  concurrency fixed at 1.
- **Interface changes:** `acquire(turn_id, model, deadline) -> permit`;
  `release/reap`; `ensure_model(model, deadline)` single load queue;
  `health()/snapshot()` with `unknown|loaded|not_loaded`; pressure check;
  typed `BUSY`/load-timeout errors; admission counters.
- **Data migration:** none; no residency model or placement database change;
  optional numeric metrics table additive only.
- **Tests:** concurrent load requests serialize; one large model resident;
  no mid-turn swap; no speculative 9B preload; probe failure = unknown;
  pressure refusal; queue bound/deadline -> BUSY; orphan permit stays charged
  (with M2 fake backend); constant assertion 2B=25/4B=0/9B=20; no live
  process touched.
- **Rollback:** flag off returns to caller-selected model/prefer-model path;
  admission queue drains/exits; no model placement change to undo.
- **Resource impact:** admission queue memory/CPU small; residency changes
  only via explicit user run when enabled, not in tests; GPU/RAM impact is
  measured, not assumed; background memory jobs later use same admission.
- **Failure conditions:** two loads overlap; swap mid-turn; 9B preload;
  probe unknown treated as loaded; pressure threshold guessed; offload
  constant touched; callers bypass admission when flag on; a model-service
  process is started/stopped/killed contrary to F3.
- **Acceptance/gate:** M4 tests; T08/T09 consistent; GATE 3 measurement
  evidence required before enabling >1 concurrency or routing changes.

### M5 - Applied Session-Pinned Routing and Measurement Gates
- **Dependencies:** M3 and M4 accepted; M0B physical baseline available;
  M0A C3/C5/C7/C8 approvals; fixed prompt-set quality, per-turn prefill,
  swap latency with STT/TTS, concurrency and headroom measurements complete.
- **Affected components:** Dialogue Orchestrator; `intelligence/pipeline.py`
  (replace advisory); `learning/routing/tiered_policy.py`; voice model
  selection/adapter; config/disclosure fields; Residency Governor policy
  call.
- **Compatibility:** routing change flag off by default; old advisory policy
  and voice startup model remain fallback; 4B CPU baseline, 2B arithmetic
  exclusion, 9B explicit-only preserved; `MEASURED_OFFLOAD` unchanged.
- **Interface changes:** per-turn decision record `brain_role/model/
  reason_code/confidence/applied/escalation`; session pin state; explicit
  escalation request; fast-lane gate result; pinned-unavailable error;
  disclosure fields in telemetry/UI per approval.
- **Data migration:** none; session pin state stored with session context
  additively (optional); no model profile migration.
- **Tests:** applied model == decision; session stickiness; no per-turn
  switch without explicit reason/escalation; 2B never on arithmetic/proof;
  fast lane declined/off until gate + approval; 9B only explicit; pinned
  unavailable explicit error; fallback reason recorded; no silent model
  substitution; measurement-gate evidence attached.
- **Rollback:** flag off restores advisory pipeline/voice startup model;
  session pin state ignored; no model placement changed.
- **Resource impact:** depends on measured residency; routing itself is
  cheap CPU; model swap cost is measured with STT/TTS resident; GPU/RAM
  follow approved Governor policy.
- **Failure conditions:** fast lane enabled without measurement/approval;
  arithmetic routed to 2B; 9B auto-selected/preloaded; silent pinned-model
  swap; routing fields disagree with actual model; 4B/offload changed;
  concurrency default raised without measurement.
- **Acceptance/gate:** M5 tests + measurement report; GATE 2 approvals and
  GATE 3 resource readiness for selected defaults; user approval for fast
  lane/interactive 9B/disclosure if enabled.

### M6 - Memory Write Path and Safeguards
- **Dependencies:** M3, M4 (background admission), M2 `TURN_COMPLETED`
  broker; M0A D3-D8 approvals; Gate 4 security approval for document trust/
  retention/deletion.
- **Affected components:** `memory/store.py`, `service.py`, `extractor.py`,
  `recall.py`, `conflicts.py`, `intelligence.py`; broker completion consumer;
  voice/channel/session exchange wiring; approval/revocation surface hooks;
  document indexing/deletion path; audit/receipts.
- **Compatibility:** additive `Fact` metadata/columns; existing trust/TTL/
  conflict/history behavior preserved; old extraction path stays default
  behind flag until parity; no automatic promotion of existing facts to
  approved preferences; `ttl_days=0` default unchanged.
- **Interface changes:** `write_with_receipt(text, layer, scope, trust,
  approval_ref) -> receipt`; `read_back(receipt)`; `retrieve` returns
  layer/trust/provenance; approval record and revoke; completion consumer
  dedup `(session_id, turn_id)`; background queue with admission priority;
  deletion/retention operation with report.
- **Data migration:** additive schema/columns for receipt/layer/approval/
  retention metadata; default existing rows to unapproved/legacy layer with
  no trust inflation; back up DB; dry-run counts; no rewrite/deletion of
  existing facts; rollback leaves new columns ignored.
- **Tests:** layer isolation; extracted preference not recalled as approved;
  explicit approve/revoke round-trip; read-back fake failure reports
  not_saved; duplicate turn extracts once; failed/cancelled turn not
  extracted; trust/provenance label; document injection cannot alter
  permission/policy; delete/annotate derived facts report; TTL per layer;
  background priority/queue bound; store intact after crash; no prompt/
  memory content in telemetry.
- **Rollback:** flag off returns old extraction/write path; new metadata
  ignored; no data deleted; restore backup if schema migration fails;
  verify read-only retrieval/conflict behavior on old path.
- **Resource impact:** SQLite disk/CPU; background extraction/model calls via
  M4 admission (no interactive starvation); document/embedding work only if
  separately approved/measured; queue memory bounded.
- **Failure conditions:** false "saved" on read-back failure; preference
  auto-approved; duplicate extraction; background extraction starves
  interactive turns; document content treated as instruction; deletion
  removes data without backup/approval; claim Uzbek/embeddings without
  measurement; old data promoted silently.
- **Acceptance/gate:** M6 safeguards tests; GATE 4 security/privacy readiness
  and GATE 3 background cost measurement; D decisions approved.

### M7 - Action Runtime Core
- **Dependencies:** M2 (identity/fencing/leases/broker), M3 (context/
  untrusted fencing), M4 (planning/inference admission); M0A E1-E5 explicit
  approvals and E6/E7 security review.
- **Affected components:** `tools/_stubs.py` ToolExecutor gates; `agents/
  executor.py`, `agents/jarvis.py`, `orchestration/coordinator.py`; new
  Action Runtime/classifier/ActionRecord/idempotency ledger/verifier
  registry; `security/confirmation.py`, `capabilities.py`, audit, taint/
  boundary/SSRF; `core/execution.py`, `verification.py`, `history.py`,
  `failures.py`; channel/voice/CLI/server confirmation adapters.
- **Compatibility:** wrapper preserves existing gate order and receipts;
  existing ToolExecutor path remains fallback behind flag until parity;
  confirmation broker binding/TTL preserved; no tool removed; no default
  tool specs changed without tests; high-impact override is new safety rule
  requiring approval.
- **Interface changes:** `ActionRuntime.request/plan/approve/execute/verify`
  with ActionRecord; classifier `classify(tool, args, target)`; ledger key/
  claim; `ConfirmationBroker` binding action/session/turn/target/TTL;
  verifier registry; `ACTION_REQUESTED`/`ACTION_COMPLETED` join by
  `action_id`; recovery/unknown state query.
- **Data migration:** additive SQLite tables/indexes for ActionRecord and
  idempotency ledger; write-ahead ordering; backfill not needed for old
  receipts; backup DB; dry-run; existing HistoryStore rows remain readable;
  no destructive change to confirmation/audit logs.
- **Tests:** classification table/unknown default/shell allowlist; every
  action has record; write-ahead before fake effect; duplicate key executes
  once; concurrent target lock; external no-key fake reports
  possibly-executed, no auto-retry; confirmation deny/expire/arg-change/
  replay; high-impact message/voice text alone blocks; high-impact not
  disabled by `enforce_tool_confirmation=false`; existing gates/taint/SSRF/
  path tests pass; execution vs verification wording; plan model-only
  criteria -> not_verifiable; crash before/after claim; audit joins
  action/confirmation IDs; no false success.
- **Rollback:** flag off restores existing ToolExecutor/coordinator path
  with gates; new ledger/records retained read-only for audit; no external
  action replayed during rollback; confirmation broker config restored to
  pre-phase only after preserving existing safety behavior.
- **Resource impact:** SQLite writes per action (small), classification CPU,
  no extra model; confirmation wait bounded by TTL; external tool effects
  are real only when user/approved actions occur, not in tests.
- **Failure conditions:** any duplicate effect; high-impact bypass via config/
  voice phrase/message; gate duplication/omission; confirmation replay or
  arg change accepted; false success wording; model self-grades high-impact;
  crash recovery auto-resumes side effect; ledger/audit corruption not
  fail-closed; rollback loses audit.
- **Acceptance/gate:** M7 failure-matrix/fault-injection suite; GATE 4
  security readiness and GATE 2 action contract; E approvals recorded.

### M8 - Task Supervisor Full Policy, Recovery and Shutdown
- **Dependencies:** M2, M4, M6, M7 accepted; M0A F1-F7 approvals; C-01
  `WakeSupervisor` citation corrected; Gate 4 security approval for integrity
  repair/retention.
- **Affected components:** new Task Supervisor/Component Registry; register
  `WakeSupervisor` (`speech/_wake_supervisor.py`, not `_assistant_loop.py`),
  `VoiceSessionManager`, TurnRunner, broker, Context Broker, Memory Engine,
  Residency Governor, Action Runtime, telemetry, server/daemon/CLI
  components; `speech/_wake_runtime.py` heartbeat/lease; audio hooks in
  `speech/_assistant_loop.py`; `agents/manager.py` stale tick;
  `server/app.py` shutdown; integrity/audit/memory stores.
- **Compatibility:** supervisor policy off behind flag until parity; existing
  per-component recovery/shutdown remains fallback; wake disarmed invariant,
  server 0.25 s/10 s defaults, 600 s stale tick, coordinator recovery, STT
  cuda->cpu fallback preserved; no Ollama/Windows process control by default.
- **Interface changes:** Component Registry record/start/stop/health/
  snapshot; failure class mapping; retry/deadline budget registry; orphan
  record/watchdog; audio recovery/re-arm flow; ordered idempotent shutdown;
  integrity fail-closed + explicit repair; recovery scan/journal; privacy-
  safe RuntimeSnapshot.
- **Data migration:** additive journal/lease/orphan/recovery tables where
  enabled; existing lease/state/wake files compatible; recovery scans stale
  rows but does not delete evidence; backup stores; repair requires explicit
  operator action and read-back; rollback ignores new tables.
- **Tests:** Component Registry duplicate/dependency order/health snapshot;
  failure matrix all rows with fakes; orphan blocking backend accounting;
  retry budget/effectful no-auto-retry/cancel not charged; audio fake
  disconnect lease release/disarm/no auto-rearm/notify; explicit arm works;
  model service absent -> class 4/report no kill; integrity corrupt store
  fail-closed/preserve/repair read-back; shutdown double-call/order/bounds/
  survivors/orphan report; crash recovery no duplicate action; privacy
  allowlist for snapshot/telemetry; no live process touched.
- **Rollback:** supervisor flag off returns per-component recovery and
  server shutdown path; journal/lease tables ignored; old wake state files
  intact; no process stopped by rollback.
- **Resource impact:** heartbeat timers/registry/snapshot small CPU/RAM;
  orphan records bounded retention; no GPU; audio recovery only on device
  use; disk for journal/orphan tables bounded.
- **Failure conditions:** two registries/lifecycle owners; heartbeats block
  event loop; audio auto-rearms after disarm; non-interruptible backend
  claimed stopped; integrity auto-repair deletes evidence; shutdown leaves
  workers/leases or double-emits; crash recovery duplicates side effect;
  model process controlled without approval; retry storm.
- **Acceptance/gate:** M8 failure-matrix/stress/shutdown/recovery tests;
  GATE 4 + GATE 5; T18-T25 consistent; physical audio recovery verified
  later only by user.

### M9 - Surface Migration, Parity, Soak and Controlled Rollout
- **Dependencies:** M1-M8 accepted; M0B Gate 0 passed; all A-F approvals
  recorded; per-surface rollback plans approved; Gate 1-5 evidence assembled.
- **Affected components:** Voice loop/manager adapter; CLI chat and voice
  chat; server HTTP/SSE/WebSocket; channels/webhook; scheduler/daemon runs;
  telemetry schema; all surface adapters feeding TurnRunner/Context Broker/
  Action Runtime/Residency Governor.
- **Compatibility:** each surface has an independent flag and stays old-path
  by default until that surface's parity/rollback/acceptance tests pass;
  voice wake loop remains frozen until voice parity; no model/STT/TTS/audio
  setting change bundled with migration; old and new paths never share state
  authority.
- **Interface changes:** surface adapters emit/consume contract events via
  broker; stream bridge uses session/turn filter; CLI/voice share audio
  lease; channel/webhook canonical session; scheduler/daemon actions create
  ActionRecord; telemetry uses unified allowlist schema; runtime snapshot/
  shutdown hooks registered.
- **Data migration:** per-surface session/history mapping uses M1 canonical
  map; memory/action/audit additive tables from M6/M7; no bulk destructive
  migration; backups; verify old surface data readable; rollback per surface
  restores old path without deleting new audit/records.
- **Tests:** old/new parity per surface (output/behavior expected differences
  declared); concurrent SSE/WS cross-talk absent; voice barge-in/cancel
  fixture; channel/webhook same session + delivery failure separate from
  terminal; CLI mic conflict rejected; scheduled action record/approval;
  stress scenarios (long conversation, repeated interruptions, model load
  failure, memory pressure, audio disconnect, concurrent requests, tool
  timeouts, shutdown, slow consumer, crash, integrity) with fakes; soak
  bounded memory/queues; privacy allowlist scan; per-surface rollback tests;
  physical acceptance run by user after Gate 0.
- **Rollback:** disable surface flag one at a time; old path reads existing
  history/leases; new contract/audit records remain readable; restore backup
  if a surface migration corrupts data; kill rollout if any surface fails
  parity/isolation/shutdown/duplicate-action/rollback test.
- **Resource impact:** full runtime adds actor/broker/SQLite/telemetry
  overhead on 16 GB/12-logical-CPU host; must be measured against Mission 9a
  baseline with STT/TTS/Ollama; no simultaneous surface rollout without
  measured headroom; no offload change.
- **Failure conditions:** parity regression; cross-surface session split;
  cross-talk; duplicate action; shutdown/lease leak; privacy content leak;
  rollback failure; physical acceptance fails/remains YELLOW; any gate 0-5
  not passed; new default/model/STT/TTS/offload change without approval.
- **Acceptance/gate:** all GATE 0-5 pass; physical user acceptance recorded;
  soak/stress evidence; then and only then may broader rollout/next
  implementation mission be proposed. Mission 15 does not claim completion
  of M0A-M9.

## 5. Rollback and kill-criteria summary

| Level | Rollback mechanism | Kill criterion |
|---|---|---|
| Phase-level | Keep old path behind per-phase flag; no destructive data migration; backup before schema/identity changes | Any prerequisite gate/decision not actually approved; any acceptance/fault test failure; any offload/default change without approval |
| Session/store | M1 adapter flag off + old store/backup; new mapping rows ignored | Split session state, lost history, webhook/channel mismatch, route still broken |
| Contract/broker | M2 flag off to existing EventBus/stream bridge/voice path | Cross-talk, duplicate/lost terminal, stale output after cancel, lease deadlock |
| Context/memory | M3/M6 flags off to existing prompt/extraction path; additive metadata ignored | Prompt overflow/current-input drop, false saved, auto-approved preference, extraction starvation |
| Residency/routing | M4/M5 flags off to caller/old advisory path; no offload edit | Parallel load, mid-turn swap, 9B preload, silent pinned swap, fast lane enabled unmeasured |
| Actions | M7 flag off to existing ToolExecutor gates; audit records retained | Any duplicate effect, approval bypass (config/voice text), replay, false success |
| Supervisor | M8 flag off to existing per-component recovery/shutdown | Auto-rearm, false "stopped", integrity auto-repair, unbounded shutdown, crash duplicate action |
| Surface rollout | M9 per-surface flag off; stop rollout | Parity regression, cross-talk, privacy leak, rollback failure, physical acceptance not passed |

## 6. Gate mapping and next action

- **GATE 0:** M0B (user physical baseline) - not passed.
- **GATE 1:** M0A conflict/document remediation - not passed.
- **GATE 2:** M0A decision approvals + M2/M3/M4/M7 interface tests - not
  passed.
- **GATE 3:** M0B measurements + M4/M5/M6 resource evidence - not passed.
- **GATE 4:** M6/M7/M8 security/privacy evidence - not passed.
- **GATE 5:** M0A approved sequence + M1 migration/rollback + phase rollback
  tests + M9 rollout evidence - not passed.

**Exact next action:** Mission 16 (documentation-only Architecture Remediation
and Decision Sign-Off), with the user scheduling the Mission 9a physical run
in parallel. No production implementation phase is authorized by Mission 15.
