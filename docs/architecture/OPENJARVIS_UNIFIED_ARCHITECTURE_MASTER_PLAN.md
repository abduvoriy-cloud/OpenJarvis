# OpenJarvis Unified Architecture — Master Plan

**Status: ARCHITECTURE DESIGN COMPLETE — IMPLEMENTATION NOT STARTED.**

**Mission 16 remediation verdict (historical): REMEDIATION COMPLETE — AWAITING USER APPROVAL.**
**Mission 17 decision formalization verdict: DOCUMENTATION COMPLETE — 16 USER_APPROVED POLICIES; TECHNICAL READINESS NOT ESTABLISHED; MEASUREMENTS INCOMPLETE; IMPLEMENTATION AUTHORIZATION NOT GRANTED.**
No production code, configuration, gate pass or implementation authorization is
claimed. Mission 17 records 16 policy approvals in the canonical register §5;
technical readiness is not established and no implementation is authorized.
GATE 0–5 remain **NOT PASSED**; see
`docs/architecture/MISSION_17_DECISION_FORMALIZATION_REPORT.md`,
`docs/architecture/MISSION_17_OPEN_DECISIONS.md`,
`docs/architecture/ARCHITECTURE_REMEDIATION_REPORT.md`,
`docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md`,
`docs/architecture/USER_APPROVAL_REQUIRED.md` and
`docs/architecture/PHYSICAL_ACCEPTANCE_CHECKLIST.md`.

This document consolidates the Mission 8 audit and target architecture with the
Mission 9b–14 designs into one reference. It is **architecture design only**:
no production code, configuration, model placement, threshold, STT model,
live voice listener or service has been changed, migrated or restarted.

Standing constraints that remain in force:

- `MEASURED_OFFLOAD` is unchanged: `qwen3.5:2b` → 25, `qwen3.5:4b` → 0,
  `qwen3.5:9b` → 20 (`src/openjarvis/engine/offload.py`).
- No threshold, STT model or offload change without calibration evidence and
  explicit user approval.
- Voice loop remains **YELLOW — NOT READY**; no physical microphone/speaker,
  wake or latency acceptance is claimed.
- `[compression]` config remains unwired and **OPEN** until P4-3 wires or
  de-scopes it.
- Mission 9a physical items remain pending; P0 is not closed.
- No paid APIs, cloud dependencies or model downloads are introduced.
- Sessions/actions/memory designs do not migrate or rewrite user data.
- Mission 16 reconciles the Mission 15 conflicts C-01–C-13 in documentation only;
  no user approval, measurement or physical acceptance is implied.
- Mission 17 registers 16 explicit user policy approvals in
  `FINAL_ARCHITECTURE_DECISION_REGISTER.md` §5 only. Policy approval is not
  technical readiness, measurement evidence, implementation authorization or
  physical acceptance. The other 28 decision rows remain not user-approved; B4
  is not user-approved; C5's measurement gate and future enablement approval
  remain open.
- Mission 9c architecture review documents are **ABSENT**; absence is recorded,
  not substituted.

Evidence labels used across the mission documents: **M** measured (recorded
repository evidence), **S** source audit fact, **P** proposal/design target
(not implemented), **E** estimate. Missing measurements are labeled and never
presented as known.

Source mission deliverables:

- `docs/architecture/UNIFIED_SESSION_CONTRACT.md` — Mission 9b, session/turn
  contract and 15-event schema.
- `docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md` — Mission 10,
  Unified Streaming Runtime.
- `docs/architecture/INTELLIGENCE_ROUTING_DESIGN.md` — Mission 11, FAST/MAIN/
  DEEP routing and residency.
- `docs/architecture/UNIFIED_MEMORY_CONTEXT_DESIGN.md` — Mission 12, memory
  layers, Context Broker, safeguards.
- `docs/architecture/ACTION_RUNTIME_DESIGN.md` — Mission 13, action runtime,
  classification, verification, idempotency.
- `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md` — Mission 14,
  supervision, failure classes/matrix, recovery, shutdown.

Supporting Mission 8/9a documents: `OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md`,
`OPENJARVIS_IMPLEMENTATION_ROADMAP.md`, `OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md`,
`OPENJARVIS_P0_BENCHMARK_REPORT.md`, `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`.

---

## 1. Existing architecture (as audited, S)

OpenJarvis is a local-first assistant with a shared library layer and several
parallel execution paths:

| Surface/path | Entry (S) | Characteristics |
|---|---|---|
| Voice | `speech/_assistant_loop.py` (`AssistantLoop`) → `VoiceSessionManager` → `LocalResponder` | Pre-wake, capture, speech-end detection, STT, direct engine call, TTS, playback; single model chosen at start; no memory retrieval, no router, no tools, numeric-only telemetry; cancellation does not reach blocking LLM/TTS (2.0-69, 2.0-71) |
| CLI chat | `cli/chat_cmd.py`, `cli/_voice_chat.py` | In-process agent or direct engine; optional memory; history mostly in memory; voice chat has no shared mic lease with wake runtime (2.0-77) |
| Server HTTP/SSE/WS | `server/routes.py`, `server/api_routes.py`, `server/stream_bridge.py` | Direct engine / `JarvisAgent` / managed agent; per-request `RequestMemoryProvider`; global `EventBus` subscription in `AgentStreamBridge` risks cross-talk (2.0-76); WS disconnect does not stop sync worker |
| Channels | `channels/turn.py`, `server/channel_bridge.py` | `run_channel_turn` through channel agent; second `SessionStore` (`server/session_store.py`) split from canonical `sessions/session.py` (2.0-74); confirmation broker supported |
| Scheduler/daemon | `daemon/service.py`, `daemon/gateway.py`, `daemon/session_expiry.py`, `scheduler` | Ephemeral agent runs, receipt history, expiry hook, polling loops |
| Management/learning | `learning/`, `evals/`, `optimization/` | Separate sessions/stores for eval/spec search |

Shared primitives that already provide real guarantees and are **retained**:

- `ToolExecutor` (`tools/_stubs.py`): per-call operation ID minted before all
  gates; rate limit, injection scan, capability/RBAC (`security/capabilities.py`),
  taint/sink policy (`security/taint.py`, `security/boundary.py`), confirmation
  (`security/confirmation.py`), cancellation of not-yet-started calls,
  execution receipts, verification receipt issuance (`core/verification.py`).
- `OperationReceipt` / `HistoryStore` (`core/execution.py`, `core/history.py`):
  immutable receipt fields (`operation_id`, `parent_task_id`, execution and
  verification status, refs, evidence, retry history, source provenance),
  SQLite durable history and integrity report.
- Failure classification (`core/failures.py`): categories, `may_retry`,
  `retry_can_duplicate_effect` with no-effect categories.
- Coordinator (`orchestration/coordinator.py`): plan steps, per-step model
  routing, bounded thread pool, one bounded recovery attempt, timeout fallback,
  durable run/step state, cancel checks between steps, receipts/verification.
- `IntelligencePipeline` (`intelligence/pipeline.py`): prepare/route/execute,
  but request-level routing is advisory (`"applied": False`).
- `TieredRouterPolicy` (`learning/routing/tiered_policy.py`): sticky session
  model, 9B explicit-only escalation, 2B fast lane with arithmetic/proof
  exclusion, availability fallback with explicit escalation error.
- Memory: `Fact`/`LocalFactStore`/`FactStore` with trust tiers, status,
  supersede chains, history, TTL; `MemoryService` background extraction via
  EventBus with injection quarantine and caps; `RequestMemoryProvider` with
  project scope, trust/status filter, conflicts, char/fact caps; `RecallResult`
  scoring; `conflicts.py` conservative conflict rules; `MemoryIntelligence`
  merge keys.
- Ollama client (`engine/ollama.py`) keep-alive/preferred model and
  `resolve_num_gpu` from `MEASURED_OFFLOAD`; `intelligence/model_health.py`
  health registry.
- Speech runtime safety: wake session cross-process lock/status allowlist and
  heartbeat (`speech/_wake_runtime.py`); `WakeSupervisor`/`RecoveryOutcome`
  bounded wake-turn recovery and disarmed policy in
  `speech/_wake_supervisor.py`; `AssistantLoop`/`LocalResponder` in
  `speech/_assistant_loop.py`; voice session token FSM
  (`speech/_voice_session.py`), half-duplex interlock.

Structural gaps (S/M): several independent "session" stores and turn lifecycles;
no shared event envelope (`core/events.py` is synchronous global pub/sub with
no session/turn correlation); voice bypasses memory/routing/tools; duplicate
prompt assembly; no inference admission or load serialization; no runtime-level
supervision; no action classification/idempotency ledger; `[compression]`
unwired; backend blocking calls cannot be killed; `ContextVar` correlation is
lost across thread pools.

Measured baseline highlights (M, Mission 9a/P0 report and Mission 8 diagnostic):

- Voice flow: capture median 11.36 s, STT 2.36 s, first audio 2.13–4.78 s
  probe, total median 36.73 s; wake cold load 17.9 s; 84 s cold outlier.
- Model benchmark (sequential, same session): 2B CPU 12.20 tok/s (TTFT 564 ms,
  cold 5.72 s); 2B offload 25 → 37.20 tok/s (197 ms, 9.71 s); 4B CPU 8.94
  (746 ms, 9.95 s); 4B GPU 33 → 33.80 (381 ms, 9.71 s); 9B CPU 5.26 (1.30 s,
  14.99 s); 9B offload 20 → 9.77 (852 ms, 14.74 s). 4B GPU vs CPU (3.8×
  faster) conflicts with Mission 6's throttled 3.4–3.9 GPU vs 10.7 CPU tok/s;
  profile unchanged without repeat measurement and approval.
- Orchestrator tail p90 87 s, max 435 s; 307 s 9B-heavy trace.
- Memory retrieval probe 0.6 ms median.

---

## 2. Target architecture (P)

**Unified Streaming Runtime — fast local path, full-stack brain, native-ready
session contract** (Mission 8 recommended; matrix A 3.85, B 4.05, C 3.30,
Hybrid 4.35).

```mermaid
flowchart TB
    subgraph Surfaces["Surface adapters"]
        V["Voice Engine adapter<br/>capture/wake/STT/TTS/playback"]
        C["CLI adapter"]
        S["Server adapter<br/>HTTP/SSE/WS"]
        CH["Channel adapter"]
    end

    subgraph Contract["Session contract (Mission 9b)"]
        SR["Session Registry + TurnRunner<br/>session_id / turn_id / turn_seq fencing"]
        LEASE["Leases<br/>audio device, inference admission, leases"]
        EB["Session Event Broker<br/>ordered, bounded, validated, privacy-safe"]
    end

    subgraph Brain["Cognitive runtime"]
        DO["Dialogue Orchestrator<br/>deterministic / fast / deep strategy"]
        CB["Context Broker<br/>one prompt assembly + token budget"]
        FR["Fast Brain<br/>deterministic paths + gated fast lane"]
        DR["Deep Brain<br/>agent + coordinator + tools"]
        RG["Residency Governor + Router<br/>model health, admission, keep-alive"]
    end

    subgraph Support["Supporting runtimes"]
        ME["Memory Engine<br/>layers, retrieval, extraction, verification"]
        AR["Action Runtime<br/>guards, ActionRecord, verification, idempotency"]
        TS["Task Supervisor<br/>lifecycle, failures, deadlines, orphans, snapshot"]
        TEL["Telemetry<br/>numeric/enumerated only"]
    end

    subgraph Stores["Local stores / engines"]
        OLL["Ollama local models<br/>2B/4B/9B; MEASURED_OFFLOAD unchanged"]
        AUD["STT / TTS backends + audio devices"]
        STORES["FactStore / documents / session stores / HistoryStore / AuditLogger"]
    end

    V --> SR
    C --> SR
    S --> SR
    CH --> SR
    SR --> LEASE
    SR --> EB
    SR --> DO
    DO --> CB
    CB --> ME
    DO --> FR
    DO --> DR
    FR --> RG
    DR --> RG
    DR --> AR
    DR --> ME
    RG --> OLL
    V --> AUD
    AR --> EB
    ME --> EB
    EB --> Surfaces
    ME --> STORES
    AR --> STORES
    TS -. supervises .-> SR
    TS -. supervises .-> DO
    TS -. supervises .-> DR
    TS -. supervises .-> AR
    TS -. supervises .-> RG
    TS -. supervises .-> ME
    TS -. supervises .-> AUD
    EB --> TEL
```

Design properties:

- **One runtime, multiple surfaces**: all surfaces become adapters over one
  session/turn contract; each can run concurrently subject to leases.
- **One source of truth per scope**: `SessionHandle` + `TurnRunner` own
  session/turn state (`Session actor` is only a deprecated shorthand, not a
  separate component); ActionRecord owns action state; Context Broker owns
  prompt assembly; Residency Governor owns model residency/admission; Task
  Supervisor owns lifecycle.
- **Events derive, never command**: contract events are ordered per session,
  validated, privacy-safe; legacy `EventBus` is mirrored only for telemetry.
- **Strangler introduction**: runtime and old paths coexist behind an
  off-by-default flag with parity tests; voice wake loop stays current until
  adapters pass P1-5 parity.
- **Retain working primitives**: tool gates, receipts, verification, coordinator,
  memory store/trust/conflicts, wake lock/lease, security scanners are wrapped,
  not replaced.

---

## 3. Component responsibilities (summary)

| Component | Owns | Must not do | Primary design reference |
|---|---|---|---|
| **Voice Engine** | Audio capture, wake, STT, TTS synthesis, playback queue, half-duplex interlock, device leases | Prompt assembly, engine calls, model choice, memory writes | Mission 10 §2.1, 9b §5 |
| **SessionRegistry + SessionHandle + TurnRunner** | Canonical session identity, serial per-session mailbox, turn identity (`turn_id`, `turn_seq`), fencing, state machine, journal, context snapshot | Let surfaces mutate session state or emit unvalidated events; create a second `Session actor` class | Mission 9b |
| **Session Event Broker** | Per-session ordered delivery, bounded queues, validation, legacy EventBus telemetry mirror | Carry transcript/audio/prompt content; block producers | Mission 10 §3-4, 9b §3 |
| **Dialogue Orchestrator** | Per-turn strategy (deterministic/fast/deep/clarify), classifier, escalation, conversation window | Device I/O, bypass confirmation, own memory storage | Mission 10 §3.3, Mission 11 |
| **Context Broker** | Single prompt/context assembly: identity, history, memory slice, tool schema, token budget, truncation digest, untrusted fencing | Unfiltered retrieval, transcript persistence, content telemetry | Mission 12 §4 |
| **Fast Brain** | Deterministic commands/actions and gated low-complexity fast lane | Assume 2B is generally adequate; arithmetic/proof | Mission 11 §3 |
| **Deep Brain** | Agent + coordinator path, multi-step plans, tools | Re-implement gate sequence; ignore deadlines | Mission 10 §2.1, 13 |
| **Residency Governor + Router** | Brain role/model decisions, warm set, keep-alive/swap, single load queue, admission permits, memory-pressure checks | Change `MEASURED_OFFLOAD` without evidence+approval; allow load thrash; silently swap pinned model | Mission 11 §3.5-3.8 |
| **Memory Engine** | Layer metadata, retrieval/ranking, conflicts, extraction queue, write verification, trust/TTL | Persist transcripts; mix working context with long-term facts; trust tool output | Mission 12 §2-8 |
| **Action Runtime** | ActionRecord authority, classification (read-only/reversible/state-changing/high-impact), permission, approval gating, idempotency ledger, deadline/cancel, evidence/verification, audit join | Claim success without evidence; execute after cancel; duplicate effects; skip existing gates | Mission 13 |
| **Task Supervisor** | Single Component Registry/lifecycle, health, failure classes 1–5, retry policy/budgets, deadlines, orphan accounting, resource monitoring, recovery, shutdown, privacy-safe snapshot | Data-flow participation; touching live voice/Ollama processes by default; claiming stopped non-interruptible work; registering `WakeSupervisor` as the global supervisor | Mission 14 |
| **Telemetry** | Numeric/enumerated stage timings, routing fields, counts, failure categories, orphan/retry metrics | Content (transcript, prompt, audio, fact text, secrets) | Mission 9a, 10 §4.8 |

### 3.1 Ownership arbitration — authoritative shared contracts (Mission 16)

This table is the single arbitration point for shared contracts. Other design
documents must reference these definitions rather than create a second authority.

| Shared contract | Single authoritative definition | Owning component | Rule / status |
|---|---|---|---|
| Session identity | Opaque `session_id` owned by canonical `SessionStore` (`sessions/session.py`); channel `server/session_store.py` is an adapter/projection keyed by canonical `session_id`; stateless HTTP uses a server-minted ephemeral session per user-approved A3 policy (USER_APPROVED 2026-12-18; implementation NOT AUTHORIZED) | SessionRegistry + canonical `SessionStore` | One dialogue identity per session; no parallel dialogue store; `/v1/sessions` repaired to canonical API in M1 |
| Turn identity and sequence | `(session_id, turn_id, turn_seq)`; `turn_seq` strictly monotonic per session; supersede-before-start; exactly one active turn per session unless an approved surface policy queues bounded pending turns | SessionHandle + TurnRunner | Every event/context/memory/action/model call carries turn identity; stale `turn_seq` dropped and counted |
| Event schema | Schema version 1: the 15-event envelope in `docs/architecture/UNIFIED_SESSION_CONTRACT.md` §3; strict validation, 64 KiB cap, per-session `seq`, terminal dedup by `event_id`, no content fields | Session Event Broker | `EventBus` is legacy telemetry only and never an authority; streaming partials remain a later versioned extension |
| Cancellation | Four hierarchical scopes (user interruption, turn, session, system shutdown) over seven stages; reason maps to closed `TURN_FAILED.reason` enum `canceled`, `deadline_exceeded`, `shutdown`, `process_lost`, `empty_transcript`; `INTERRUPTED` is optional and non-terminal | TurnRunner + CancellationScope | Terminal alphabet is `{TURN_COMPLETED, TURN_FAILED}`; no `TURN_CANCELLED` in schema version 1 (A1 proposed final, pending owner sign-off) |
| Fencing | Session generation/token plus turn fence checked at every side-effect boundary (playback chunk, memory write, channel send, action start, terminal publish, context append); late result dropped and counted | TurnRunner / ResourceLeaseManager | Cancellation is logical first; backend termination is never assumed; fence latency protocol is B3 (measurement pending) |
| Resource ownership | `ResourceLeaseManager` is sole lease authority for exclusive microphone, speaker and inference permits; existing wake lock/state is adopted as the voice lease | ResourceLeaseManager | No second lock owner; stale lock reclaimed only with dead PID/stale heartbeat; disarmed state is never resurrected |
| Audio leases | One microphone/speaker owner per device; reservation conflict denies the second owner; wake lock/state files remain the voice lease anchor | ResourceLeaseManager + Voice Engine | Device error cancels the turn and fences late audio; F4 reopen/re-arm policy is USER_APPROVED (2026-12-18); exact attempts/timeouts remain measurement-dependent; implementation NOT AUTHORIZED |
| Inference admission | Residency Governor owns the single bounded, deadline-aware admission queue and permits; default `max_inference_concurrency=1` until C1 measurement proves otherwise | Residency Governor | No duplicate admission queue; full/expired request returns typed busy/deadline error; queue thresholds measured under C8 |
| Model residency | Residency Governor owns the resident set, single load/evict queue, warm set, keep-alive/preferred model, health probe (`unknown != loaded`), memory-pressure refusal and permits; wraps existing `prefer_model`/probe | Residency Governor | One large model resident unless measured otherwise; no mid-turn swap; `MEASURED_OFFLOAD` is read-only (`2B=25, 4B=0, 9B=20`) |
| Context ownership | Context Broker owns model-facing assembly, ordering, token allocation, truncation digest and untrusted fencing; Memory Engine owns retrieval/ranking and returns a provenance-tagged slice; SessionHandle owns the session context snapshot; TurnRunner owns turn input/deadline/cancel/action intents and never assembles prompts | Context Broker | Current four prompt builders must collapse behind the broker; direct `RequestMemoryProvider` calls outside the adapter are forbidden (D1 proposed final) |
| Memory lifecycle | Memory Engine owns layer metadata, retrieval/ranking, conflicts, extraction queue, write verification and trust/TTL; completion extraction consumes broker `TURN_COMPLETED` deduped by `(session_id, turn_id)`; cancelled/failed turns never extract | Memory Engine | No transcript persistence in memory layers; no promotion to approved preferences without explicit user approval (D4 USER_APPROVED 2026-12-18; implementation NOT AUTHORIZED); D6 preserves `ttl_days=0`; per-layer retention requires separate approval |
| ActionRecord | Action Runtime owns the authoritative record (`action_id`, objective, class, permission, evidence, verification, failure reason); SQLite write-ahead durability is USER_APPROVED policy (E1, 2026-12-18); retention/pruning remains UNRESOLVED; implementation NOT AUTHORIZED | Action Runtime | Execution success and verification remain separate; unknown tools default state-changing; no success claim without evidence/read-back |
| Idempotency | Action Runtime ledger key `(session_id, turn_id, step_id, tool_name, canonical_args_digest)` plus optional provider key; target-level lock for shared targets; duplicate in-flight/terminal returns existing record | Action Runtime | E2 and E3 policies are USER_APPROVED (2026-12-18); ledger lifecycle/retention remains UNRESOLVED; implementation NOT AUTHORIZED; external systems without provider keys are reported honestly and never auto-retried |
| High-impact authorization | Action Runtime confirmation: every high-impact action requires explicit per-action human approval bound to exact action, target and arguments; `security.enforce_tool_confirmation` may not disable it; recognized voice phrase/message text alone never authorizes it | Action Runtime + security owner | E5 rule is USER_APPROVED policy (2026-12-18); security review and tests remain required before implementation; implementation NOT AUTHORIZED; confirmation broker TTL/binding reused; high-impact retry needs new approval |
| Supervisor | Task Supervisor owns the single Component Registry, lifecycle, health, retry/deadline policy, orphan accounting, recovery and privacy-safe snapshot; it never participates in data flow; `WakeSupervisor` is a wake-turn policy component in `speech/_wake_supervisor.py`, not the runtime supervisor | Task Supervisor | No second lifecycle manager; model-service process control is report-only by default per user-approved F3 policy (2026-12-18); implementation NOT AUTHORIZED |
| Recovery | Snapshot/journal/lease state; old unknown work is orphaned not assumed dead; in-flight turns receive terminal state on startup; effect-possible actions require read-back before any new attempt and never auto-resume; disarmed voice stays disarmed | Task Supervisor + component owners | Crash/restart recovery never duplicates an effect; fresh approval where required (F7 proposed final) |
| Shutdown | Stop admission -> cancel active scopes -> stop/join background and inference workers -> close audio/release leases -> flush/close stores -> final lease/voice state; reuse server grace 0.25 s / drain 10 s as provisional defaults | Task Supervisor + host lifecycle | Idempotent, bounded; survivors reported as orphaned; never claim a non-interruptible call stopped (F6 proposed final; numeric grace/drain measurement-backed) |
| Telemetry privacy | Numeric/enumerated allowlist only (`SAFE_FIELDS` plus stage/routing/supervisor counters); no transcript/audio/prompt/fact/tool content/secrets; EventBus mirror allowlist is strict, non-blocking and never forwards `privacy_class=sensitive` | Telemetry + Session Event Broker | Events/snapshots/telemetry content-free; legacy `core/events.py` remains legacy-only |

### 3.2 Canonical component names (C-05)

| Canonical name | Definition | Legacy/alias handling |
|---|---|---|
| `SessionRegistry` | Process-wide map `session_id -> SessionHandle`, lifecycle/limits | None |
| `SessionHandle` | Per-session serial mailbox, context snapshot, generation guard | "Session actor" is a deprecated shorthand for this mailbox plus `TurnRunner`; do not create a separate class |
| `TurnRunner` | Per-turn stage executor, fence, terminal event, cleanup | Formerly grouped with "Session actor" in Mission 10 |
| Canonical `SessionStore` | `sessions/session.py` conversation/session store | `server/session_store.py` is the channel adapter/projection, not a co-equal dialogue store |
| `SessionEventBroker` | Ordered, bounded, validated contract-event broker | Master-plan shorthand "Session Event Broker" is the same component |
| `Context Broker` | Single prompt/context assembly and budget owner | No alias; replaces four prompt builders |
| `Memory Engine` | Retrieval/ranking, extraction queue, write verification, trust/TTL | Mission 10/12 wording refers to the same component |
| `Residency Governor + Router` | Model residency, admission permits, session-pinned routing | Router policy is part of this component's decision path; no second authority |
| `Action Runtime` | Single side-effect execution/approval/idempotency authority | Wraps `ToolExecutor`; does not replace gates |
| `Task Supervisor` | Supervision plane and single Component Registry | Mission 10 heading "Task Supervisor + Telemetry" means these two canonical components, not a merged lifecycle owner |
| `Component Registry` | Registry data owned by Task Supervisor | Not a separate lifecycle manager |
| `WakeSupervisor` | Wake-turn bounded retry/disarmed policy in `speech/_wake_supervisor.py` | Registered component under Task Supervisor; not the global supervisor and not in `speech/_assistant_loop.py` (`LocalResponder` is there) |
| `Telemetry` | Observation/metrics projection | Never participates in control or lifecycle |

---

## 4. Session and event contract (Mission 9b)

- **Identity**: opaque `session_id`, `turn_id`, monotonic `turn_seq`; every
  event, context access, memory call, action and model request carries them.
- **15-event envelope**: `event_id`, `event_type`, `schema_version`,
  `occurred_at`, `session_id`, `turn_id`, `turn_seq`, `seq`, `producer`,
  `cancel_reason`, `payload`, `privacy_class`.
- **Events**: `SESSION_STARTED`, `WAKE_DETECTED`, `SPEECH_STARTED`,
  `SPEECH_ENDED`, `TRANSCRIPT_READY`, `THINKING_STARTED`, `FIRST_TOKEN`,
  `TTS_STARTED`, `AUDIO_STARTED`, `INTERRUPTED`, `ACTION_REQUESTED`,
  `ACTION_COMPLETED`, `TURN_COMPLETED`, `TURN_FAILED`, `SESSION_ENDED`.
- **Turn terminality**: schema version 1 has exactly one terminal event per
  turn: `TURN_COMPLETED` or `TURN_FAILED`. `TURN_FAILED.reason` is a closed
  enum: `canceled`, `deadline_exceeded`, `shutdown`, `process_lost`,
  `empty_transcript`; `stage` carries where it stopped. `INTERRUPTED` is
  optional and non-terminal. A dedicated `TURN_CANCELLED` is deferred to a
  later versioned schema revision and is never an unversioned alias (A1
  proposed final, pending owner sign-off; C-02 resolved in design).
- **Four cancellation scopes** (user interruption, turn cancellation, session
  cancellation, system shutdown) propagate over seven stages (audio capture,
  STT, LLM inference, TTS synthesis, audio playback, memory retrieval, tool
  execution); non-interruptible in-flight work is fenced/orphaned, never
  claimed stopped.
- **Leases**: one microphone/speaker owner reusing the existing wake lock/state
  mechanism; inference admission permits; voice-only turn fencing (2.0-78) is
  generalized.
- **Privacy**: events carry identifiers, counts, categories and refs only — no
  transcript/audio/prompt/fact content; telemetry allowlist follows Mission 9a
  `SAFE_FIELDS`. `privacy_class=sensitive` payloads are never exported,
  persisted to telemetry or mirrored.
- **Legacy EventBus mirror allowlist (C-08, proposed final A4)**: `core/events.py`
  `EventBus` is legacy telemetry only. The mirror may forward only `event_type`
  (enum), `schema_version` (int), `seq` (int), `turn_seq` (int),
  `occurred_at_ms` (int), `privacy_class` (`public` or `internal` only),
  `producer` (enum), `session_id_hash`/`turn_id_hash` (opaque hashes), `stage`,
  `reason`, `status`, `error_category` (enums), and explicitly enumerated
  numeric counters/durations. It never forwards free-form strings, transcript,
  audio, prompts, facts, tool arguments/outputs, or `sensitive` payloads; the
  mirror is a bounded drop queue and must never block the producer/turn.
- **Orphan hard timeout (C-09)**: `orphan_hard_timeout` value and orphan-record
  retention are unresolved measurement/user-review values (B4 protocol in
  `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md`); no numeric
  default is invented here. A permit/lease stays charged until return/reap;
  hard-timeout accounting release never proves the backend stopped; late
  results are discarded and numeric orphan metrics retained.
- **Open contract extension**: streaming partials/token deltas need schema
  extension or internal channel before P2 streaming work (Mission 10 §9.1).

### 4.1 Canonical session store, migration and rollback (C-03 / A6)

- **Authority**: `sessions/session.py` `SessionStore` is the canonical
  conversation/session store. `server/session_store.py` becomes a channel
  adapter/projection keyed by canonical `session_id` and must not hold a second
  dialogue authority. `/v1/sessions` (`server/api_routes.py:608,622`) currently
  imports the missing `openjarvis.sessions.store` (defects 2.0-73/2.0-74); M1
  fixes the route to the canonical store API, not a new store.
- **Mapping**: an additive adapter mapping table keyed by
  `(channel_type, sender_id)` -> `canonical_session_id` with migration state
  and timestamps, plus any additive foreign-key columns needed by channel
  metadata. No existing table is renamed, dropped or rewritten. Channel
  message history is projected by canonical `session_id` with source tag.
- **Conflict rule**: dry-run first reports row counts and every multi-row/
  unmapped/conflicting key. Conflicting or unmapped rows remain readable in
  the old store and are not guessed into a session; the owner resolves them
  explicitly. Migration is idempotent and re-runnable.
- **Backup and rollout**: copy/backup both SQLite stores before apply; adapter
  flag (`session_store_adapter`) is off by default; parity and migration
  dry-run/apply tests must pass on a copy before enabling. Old store remains
  read-only fallback behind the flag.
- **Rollback**: turn the adapter flag off, restore/keep the old store path and
  backup, ignore additive mapping rows; verify channel history, webhook
  mapping, pending responses and session list are unchanged. No destructive
  rollback step is permitted.
- **Required tests**: route import/CRUD; same session from webhook/channel;
  duplicate/conflict report; migration dry-run/apply on a copy; idempotent
  rerun; flag-off rollback with no data loss; no dual dialogue state.

---

## 5. Intelligence routing (Mission 11)

- **Roles** (proposal; models unchanged until gates pass):
  - **FAST**: deterministic paths + low-complexity turns; candidate 2B when a
    fixed prompt-set quality gate passes; 2B hard-excluded from arithmetic and
    proof (measured); if declined → MAIN.
  - **MAIN**: ordinary reasoning, conversation, tool use; candidate 4B
    (current default; CPU-only per profile).
  - **DEEP**: difficult reasoning/planning, explicit escalation, exhausted
    coordinator recovery; candidate 9B explicit-only, with honest degradation
    to MAIN if unavailable.
- **Decision comparison**: Hybrid session-pinned routing scored 3.94 vs
  one-model-per-session 3.85 vs per-turn switching 2.09; decision C with A as
  fallback if routing evidence is not approved.
- **Per-turn record**: `brain_role`, `model`, `reason_code`, `confidence`,
  `applied`, escalation requested/granted/error; pinned model never silently
  substituted; fallback chain recorded.
- **Stickiness**: session sticky model avoids cold-ish swaps (measured cold
  loads 5.7–15 s); escalation sticks for the session; session pin ends at
  session close.
- **Residency**: single load queue; one large model resident unless measurement
  proves more fit; RAM headroom checks with STT/TTS resident; admission
  concurrency default 1 pending measurement; Ollama keep-alive preferred via
  governor; `MEASURED_OFFLOAD` read-only.
- **Latency budgets (E, targets only)**: deterministic ≤ 50 ms; FAST TTFT
  ≤ 1.0 s, reply ≤ 3 s; MAIN TTFT ≤ 2.0 s, p50 ≤ 6 s/p90 ≤ 12 s; DEEP
  interactive default ≤ 90 s p99; loads counted against turn deadline.
- **Missing measurements** (labeled gates in the mission doc): 2B vs 4B quality
  on fixed local prompts, voice-shaped token/prefill per turn, swap cost with
  STT/TTS loaded, concurrency behavior, 4B GPU repeat run, warm-up vs 84 s
  outlier.

---

## 6. Memory and context (Mission 12)

- **Seven layers** with explicit scope/retention/recall: working (turn),
  conversation (session), episodic (`kind=event`-style, time-aware), semantic
  (durable facts with trust/supersede/conflicts), procedural (skills registry
  reference, no permission grant), user-approved persistent preferences
  (explicit approval only, pin priority, never auto-expire/evict), expiring
  temporary context (`expires_at`).
- **One Context Broker** replaces four prompt-assembly sites; allocation model
  with per-section caps, truncation digest (counts only), current-input
  protection, context-length retry with shrink; retrieved memory labelled data,
  never instructions; compression wired or de-scoped (P4-3, OPEN).
- **Retrieval/ranking**: scope resolution → bounded candidates → filter
  (`Fact.recallable`, expired, superseded, conflicted, trust, project) → score
  (existing 0.55 relevance + 0.25 recency + 0.20 importance, plus layer
  adjustments proposed) → conflict handling (never resolve by score) → budget
  → metadata (`memory_id`, layer, trust, source, confidence, expiry, conflict).
  `withheld` distinguishes "found but withheld" from "nothing found".
- **Confidence labels**: `user_stated`, `user_approved`, `verified_observation`,
  `extracted`, `document`, `untrusted`, `unknown` (fail closed).
- **Contradictions**: same-source newer fact supersedes with history; differing
  channel/source → conflict, both excluded from recall, surfaced/asked; event
  never supersedes fact.
- **Forgetting/expiry**: forget (dry-run available), supersede chain, TTL for
  auto facts/documents, explicit expiry for temporary context, cap eviction
  favoring auto/untrusted, session-close isolation, no silent promotion to
  long-term. **D6 USER_APPROVED policy (2026-12-18; implementation NOT
  AUTHORIZED): preserve current `ttl_days=0` behavior; no automatic expiration
  or silent deletion; per-layer retention requires a separate explicit user
  decision.**
- **Write verification**: validate → scan secrets/injection → duplicate/conflict
  check → write with stable id + receipt → **read back** → outcome
  (stored/merged/superseded/quarantined/conflict/rejected/verification_failed);
  never report saved on failed read-back. **D8 USER_APPROVED policy
  (2026-12-18; implementation NOT AUTHORIZED): every memory write has a
  read-back verification receipt; distinguish `saved`, `not_saved` and
  `write_failed`; never claim successful persistence without verification.**
- **Completion extraction**: session broker `TURN_COMPLETED` (not global
  `CHAT_EXCHANGE_COMPLETED`), dedup by turn, cancelled/failed turns ignored,
  async off the request path, bounded queue.
- **Safeguards matrix**: false memory, duplicate, stale, untrusted tool output,
  prompt injection, context overflow, cross-project/session leak, unverified
  writes, poisoning via repetition, forget not honored, secrets persisted.
- **No memory migration** in this design.

---

## 7. Actions and computer interaction (Mission 13)

- **ActionRecord is authoritative**: unique `action_id`, explicit `objective`,
  `intent_source`, tool/operation, `action_class`, target/input refs (safe),
  `execution_state`, `permission_state`, `deadline_at`, `idempotency_key`,
  attempts/retry history, `result_evidence`, `verification_result`,
  `failure_reason`, timestamps, `confirmation_id`.
- **Classes**: read-only / reversible / state-changing / high-impact with
  default approval and verification rules; runtime may raise class, never
  lower; unknown tools default to state-changing with confirmation.
- **Shell classification (E4 USER_APPROVED policy, 2026-12-18; implementation
  NOT AUTHORIZED)**: only a small explicitly curated read-only shell allowlist
  may classify read-only; unknown commands are not automatically safe; file
  modifications, deletions, redirects, environment changes, network/system
  changes and compound commands are state-changing or high-impact and require
  explicit approval. Allowlist contents/implementation remain open.
- **Action cancellation / point of no return (B6 USER_APPROVED policy,
  2026-12-18; implementation NOT AUTHORIZED)**: preserve the lifecycle
  `requested -> permission/approval -> claimed -> executing`; unstarted work may
  be cancelled; once execution begins attempt cancellation where possible and
  honestly report interruption or uncertain outcome; unknown is never success
  and no blind retry follows an uncertain outcome; keep cancellation distinct
  from a confirmed execution outcome.
- **High-impact non-bypass (C-07 / E5 USER_APPROVED policy, 2026-12-18)**:
  every high-impact action requires explicit per-action human approval bound to
  the exact action, target and arguments; `security.enforce_tool_confirmation`
  may disable confirmation only for non-high-impact tools and may not downgrade
  high-impact; a recognized voice phrase or message text alone never authorizes
  high-impact; retries need new approval and read-back verification. Security
  review and tests remain required before implementation; implementation NOT
  AUTHORIZED.
- **Gate order**: validation → scope/target (file policy, SSRF) → rate limit →
  injection scan → capability/RBAC → taint/boundary → approval (if required) →
  cancel/deadline check → execute via wrapped `ToolExecutor`. Existing gates
  retained exactly once.
- **Never claim success from command issuance**: execution state and
  verification state are separate; independent read-back via registered
  verifier is mandatory where it exists; otherwise honest `not_verifiable` /
  `not_verified`; spoken/text output must reflect actual verification status.
- **Recovery**: decisions (`invalid_input`, `permission_denied`, confirmation
  denied/expired) never retried; no-effect failures bounded; effect-possible
  failures require read-back before retry; high-impact retry needs new
  approval; verification mismatch conditional.
- **Idempotency**: key `(session, turn, step, tool, canonical args)` for
  idempotent/reversible actions; in-flight guard; duplicate dedup returns
  prior receipt; non-idempotent writes never auto-retried; stale results
  fenced/orphaned.
- **Audit trail**: ActionRecord + `OperationReceipt` in ledger/`HistoryStore` +
  `VerificationReceipt` + `ConfirmationRecord` + hash-chained `AuditLogger` +
  `ACTION_REQUESTED/COMPLETED` events; join by action ID; integrity checks
  retained; content-free telemetry.
- **Computer interaction extension**: future application/desktop adapters must
  plug into the same class/approval/verification/audit contract; no new
  capability claimed now.

---

## 8. Supervisor and reliability (Mission 14)

- **Five failure classes** mapped onto existing `core/failures.py` categories:
  1 Recoverable; 2 Retryable with re-verification; 3 Non-retryable;
  4 User intervention required; 5 System integrity failure (fail closed,
  preserve evidence, no silent rewrite).
- **Supervision plane**: Component Registry (state, heartbeats, budgets,
  dependencies), health monitoring, lifecycle (ordered startup, per-component
  restart/disable policy, crash-loop cap), resource monitoring (RAM/VRAM
  headroom, queues, thermal degradation labels, orphan accounting),
  `RuntimeSnapshot` (privacy-safe).
- **Deadlines/cancellation**: supervisor triggers M9b scopes at expiry; never
  assumes threads are killable; orphan accounting for non-interruptible work.
  `orphan_hard_timeout` and retention stay unresolved measurement values (B4);
  accounting release never claims a backend stopped.
- **Wake policy boundary (C-01 / C-05)**: `WakeSupervisor` and `RecoveryOutcome`
  live in `speech/_wake_supervisor.py`; `LocalResponder` lives in
  `speech/_assistant_loop.py`. `WakeSupervisor` is registered as a wake-turn
  policy component under Task Supervisor with no auto-rearm and no direct
  device acquisition.
- **Retry policy**: classes 1/2 only; small explicit budgets with backoff
  capped by turn deadline; never retry confirmation denial/cancel/class 3;
  effect-possible actions verify first; suppressed retries record reason.
- **Failure matrix** covers 20 scenarios including actor stall, supersede,
  deadlines, tool timeout read-only vs writing, confirmation/capability/taint
  refusals, model load failure, malformed output, residency thrash, STT/TTS
  failure, audio device disconnection, slow broker, memory extraction,
  shutdown, crash recovery, stale agent tick (`_STALE_TICK_SECONDS = 600`),
  data integrity failure, duplicate voice owner, disk/write failure.
- **Model failure recovery**: bounded load retry, no silent pinned-model
  substitute, no placement/config mutation, malformed output bounded
  retry/MAIN escalation, honest failure on exhausted recovery.
- **Audio device recovery (F4 USER_APPROVED policy, 2026-12-18)**: cancel
  affected turn with no late audio, release lease, bounded reopen only for the
  active non-disarmed session if policy allows, disarm cleanly + notify if
  reopen fails, require explicit user re-arm, preserve disarmed invariant (no
  auto microphone takeover). Exact retry counts/timeouts remain
  measurement-dependent; implementation NOT AUTHORIZED; physical validation not
  performed.
- **Session recovery**: committed-turn snapshots; dead leases cleaned on
  startup; in-flight turns marked interrupted; side-effecting actions require
  read-back; no auto-resume of effects; interrupted work disclosed.
- **Graceful shutdown**: stop admission → cancel active → stop background/audio
  and release lease → bounded drain (existing 0.25 s grace / 10 s drain reused
  as defaults) → orphan survivors reported → stores closed → final lease state
  `stopped`; idempotent.
- **Stress scenarios** (fake-engine tests later): long conversation, repeated
  interruptions, model loading failures, memory pressure, audio device
  disconnection, concurrent requests, tool timeouts, application shutdown,
  slow consumer, crash mid-action, integrity failure.

---

## 9. Security and privacy boundaries

| Boundary | Existing primitive (S) | Target rule (P) |
|---|---|---|
| Untrusted inbound text (channels/tools/web/documents) | `security/injection_scanner.py`, `fence_untrusted` | Scanned and fenced before model/memory extraction; flagged facts quarantined `untrusted` and never recallable; retrieved memory labelled reference data, not instructions. **D5 USER_APPROVED policy (2026-12-18; implementation NOT AUTHORIZED)**: documents are untrusted by default and their instructions cannot override governing instructions; extracted information keeps source provenance/trust labels; deleting a source visibly reviews, removes or annotates derived facts; no silent trust escalation |
| Capability / RBAC | `security/capabilities.py` (`Capability` enum, per-agent grants/deny, `default_deny`) | Enforced unchanged in Action Runtime wrapper; high-impact actions require explicit approval; no silent downgrade |
| Taint / egress | `security/taint.py` labels (PII/SECRET/USER_PRIVATE/EXTERNAL), `SINK_POLICY`; `security/boundary.py` outbound scan | Preserved on every tool/computer adapter; screen/tool data with PII/SECRET cannot flow to egress |
| Confirmation | `security/confirmation.py` pending/approved/denied/expired, exact action+target, consume, expiry; channel approvals | Exact action + target + arguments binding; expiry; denied/expired is decision not fault; voice confirmations use broker, never bypass; high-impact always explicit per-action human approval regardless of `enforce_tool_confirmation`; recognized voice text alone never authorizes high-impact (E5 USER_APPROVED policy, 2026-12-18; implementation NOT AUTHORIZED) |
| File/network | `security/file_policy.py`, `security/ssrf.py`, sandbox/container subprocess controls | No writes outside allowed roots without approval; SSRF protection retained; sandbox network disabled where supported |
| Secrets/credentials | `core/credentials.py` encrypted/owner-only; credential stripper/scanner | Secrets never stored as facts, never echoed in telemetry/logs/snapshots/events; memory writes scanned before storage |
| Verification integrity | `core/verification.py` executor-only receipts; capability-gated `TOOL_CALL_END` snapshot | Only executor issues verification receipts; forged results resolve not-verified; evidence bounded and snapshotted |
| Audit | `security/audit.py` hash-chained `AuditLogger`; `HistoryStore.integrity_report` | All gates/decisions joinable by action ID; integrity failure is class 5; no silent deletion |
| Telemetry/privacy | Mission 9a `SAFE_FIELDS` numeric fields; wake status file allowlist | One numeric/enumerated telemetry schema for all surfaces; snapshots/events/telemetry contain no transcript/prompt/audio/fact text/secrets |
| Cross-project/session isolation | `RequestProjectProvider` exact scope + ambiguity error; session stores | Working/conversation/temporary memory never cross sessions/projects; retrieval filters project scope; ambiguous raises/clarifies |

Physical/hardware trust boundary: the live wake listener and voice loop are not
modified by design work; model placement stays per `MEASURED_OFFLOAD`; all
security tests must pass unchanged through the migration.

---

## 10. Hardware limitations and performance objectives

**Hardware (M/documented):** RTX 2050 with 4 GB VRAM (laptop, shared with
Windows/display, power/thermal capped), Intel i5-12450H (8 cores/12 logical),
~16 GB RAM shared with Windows/STT/TTS, Windows, Ollama 0.40.23, installed
`qwen3.5:2b`/`4b`/`9b`.

Consequences (E, based on measured evidence):

- One large generative model resident at a time unless measured otherwise;
  cold loads 5.7–15 s and evictions cost the turn budget.
- STT (Faster-Whisper, CUDA with CPU fallback) and TTS (Kokoro) contend for RAM
  with the LLM; simultaneous STT+TTS+4B/9B residency needs measurement before
  headroom thresholds are fixed.
- 4B placement is disputed between Mission 6 (throttled 3.4–3.9 tok/s GPU) and
  Mission 9a (33.80 tok/s GPU); profile stays CPU-only (`0`) until repeat
  measurement + explicit approval.
- Blocking sync engines/tools cannot be forced to stop; reliability relies on
  deadlines, fencing and orphan accounting rather than thread termination.
- Thermal/power variance can invalidate latency targets; record actuals against
  budgets and mark degraded rather than assuming.
- **Language boundary (C-12)**: no Uzbek or mixed-language support claim is
  made. Kokoro `_VOICE_PREFIX_TO_LANG` has no Uzbek prefix and `configs/openjarvis/config.toml`
  has no `[speech]` section; `SpeechConfig.language=""` auto-detect remains
  unchanged. Before any language feature is enabled, run a fixed Uzbek/mixed
  prompt set, STT candidate comparison, TTS voice validation and user
  acceptance (protocol in `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md`).
- **Measurement protocol (C-13)**: 2B/4B quality, voice-shaped prompt/prefill,
  swap latency with STT/TTS resident, concurrency, RAM/VRAM headroom, 4B GPU
  repeat and warm-up/84 s outlier measurements remain outstanding; protocols
  and unresolved values are recorded in
  `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md`.

**Performance objectives (design targets; NOT measured achievements):**

| Metric | Current measured (M) | Target (E) | Measurement path |
|---|---|---|---|
| Voice first audio after speech end | 2.13–4.78 s probe | p50 ≤ 1.5 s, p90 ≤ 2.5 s | Instrumented stage timestamps |
| Fast lane first token | not separated (2.0-63) | p50 ≤ 1.0 s | `FIRST_TOKEN` latency |
| Voice reply generation | 21.11 s median | p50 ≤ 6 s, p90 ≤ 12 s | Turn timing |
| Full voice turn | 36.73 s median | p50 ≤ 10 s, p90 ≤ 18 s | Stage sum |
| Barge-in to silence | unmeasured | ≤ 350 ms | Playback/interrupt timestamps |
| Stop during in-flight LLM | not aborted (2.0-71) | cancel propagation ≤ 1 s at engine/stream boundary; output stops promptly | `INTERRUPTED` → fence timestamps + orphan count |
| Orchestrator tail | p90 87 s, max 435 s | interactive default ≤ 90 s p99; no unbounded runs | Trace deadline/cause |
| Context prompt size | unbudgeted centrally | explicit per-route token budget + truncation digest | Context digest |
| Memory retrieval p95 | 0.6 ms median probe | ≤ 50 ms p95 with real data | Retrieval timing |
| Model cold load | 5.72–14.99 s (M) | counted in turn deadline; honest load-timeout | Load timing |
| Concurrent sessions | unbounded/uncontrolled | admission concurrency 1 default pending measurement; bounded queues | Admission/queue metrics |

---

## 11. Migration dependencies and implementation sequence (design roadmap)

Phases follow `OPENJARVIS_IMPLEMENTATION_ROADMAP.md`; each phase has entry
dependencies and acceptance evidence before the next behavior change.

**C-06 resolution:** `IMPLEMENTATION_MIGRATION_SEQUENCE.md` phases **M0A–M9**
are the authoritative dependency-derived start order and single-owner map.
The P0–P7 rows below are communication aliases only; they do not authorize
work and must not create a second admission queue, broker, JSONL/state store,
supervisor or prompt builder. A skeleton/wrapper may exist only as the same
single component completed in its owning M phase, behind an off-by-default
flag.

| Phase | Mission | Work (summary) | Depends on | Exit evidence |
|---|---|---|---|---|
| **P0** | 9a | Physical baseline (M0B): calibration, six wake trials, four STT phrases, physical voice-turn baseline, wake/STT acceptance, barge-in contention, playback quality, STT candidate comparison, optional 4B GPU repeat | — | `PHYSICAL_ACCEPTANCE_CHECKLIST.md`; physical items still pending — P0 not closed |
| **P1** | 9b | M1 canonical session identity + `/v1/sessions` + channel-store adapter migration; M2 Contract Core: `SessionHandle`/`TurnRunner`, fencing, cancellation scopes, leases, Session Event Broker, legacy EventBus mirror filter | P0 findings; M0A decision sign-off | M1/M2 tests: contract, fault injection, migration/rollback; default behavior unchanged |
| **P2** | 10 | Horizontal runtime wiring and parity adapters only: one `SessionHandle`/`TurnRunner` mailbox, one broker, and interfaces owned by M3/M4/M7/M8; Dialogue Orchestrator delegates to current agent/pipeline. No separate admission/Context Broker/Action Runtime/supervisor skeleton implementation. | P1; M2 accepted; off-by-default flag | Runtime parity old vs new; existing speech/server/channel/tool tests pass; interfaces point to single owners |
| **P3** | 11 | M5 applied session-pinned routing/residency after measurement gates; fast-lane tuning only with evidence + approval; 4B CPU baseline; 9B explicit only | P2; M4; §5 measurement gates | Fixed prompt-set results, swap/concurrency measurements, routing disclosure tests; `MEASURED_OFFLOAD` unchanged absent approval |
| **P4** | 12 | M3 Context Broker + M6 Memory Engine read/write layers: token budget, retrieval/ranking, write verification, completion via broker, preference approval, compression wired or de-scoped, voice memory wiring | P2/M3/M4 interfaces; D approvals/measurements | Safeguard matrix tests; retrieval p95/budget measurement; `[compression]` closed or de-scoped |
| **P5** | 13 | M7 Action Runtime core/depth: classification, ActionRecord write-ahead, planning objectives/acceptance, idempotency ledger, verification coverage, high-impact non-bypass confirmation, voice confirmations, deadlines/orphans | P2/P4; M3/M4; E approvals/security review | Action failure-matrix fault-injection; honest verification wording tests; audit joins by action ID |
| **P6** | 14 | M8 Task Supervisor full policy, single Component Registry, recovery, stress/soak, shutdown hardening | P2–P5; M2/M4/M6/M7; F approvals | Failure matrix + stress scenario tests; soak; graceful shutdown bounds; no live-process interference |
| **P7** | 15 (conditional) / M9 | M9 surface migration, parity, soak and controlled rollout; native real-time/multimodal adapter only with separate measured need and hardware-support approval | P6; M1–M8; M0B; all decisions | One-surface-at-a-time parity/rollback; physical acceptance user-run; separate native approval; not part of this design |

Cross-cutting dependency rules:

- Session/turn identity (M1/M2) is a prerequisite for routing disclosure,
  context attribution, action verification from voice, and supervisor orphan accounting.
- Admission/residency (M4/M5) is a prerequisite for memory extraction
  background jobs and concurrency claims; otherwise extraction contends with
  interactive inference on the single local model.
- Context budget/read path (M3) is a prerequisite for voice memory and long
  conversation reliability; `[compression]` is resolved (wired or de-scoped)
  at P4-3/M6.
- Action classification/idempotency (M7) depends on receipts/verification
  generalization and feeds supervisor failure classes (M8).
- Physical voice acceptance remains a separate gate using
  `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md` and
  `PHYSICAL_ACCEPTANCE_CHECKLIST.md`; no design phase claims it.
- Each phase preserves existing tests and defaults; no phase changes
  `MEASURED_OFFLOAD`, thresholds, STT models or the live wake loop without
  evidence + explicit approval.

---

## 12. Migration matrix

`CURRENT COMPONENT → TARGET COMPONENT → REQUIRED CHANGES → DEPENDENCIES → ACCEPTANCE TEST`

| Current component (S) | Target component | Required changes (P) | Dependencies | Acceptance test (later implementation) |
|---|---|---|---|---|
| `speech/_assistant_loop.py` `AssistantLoop` + `LocalResponder` (direct engine, no memory/tools/router) | Voice Engine adapter + Dialogue Orchestrator/Context Broker/Action Runtime/Residency Governor | Adapter emits contract events and stage inputs; remove direct engine call from responder; route intent through runtime; keep wake loop behavior frozen for parity | P1 contract/fencing/leases; P2 runtime; P3 routing; P4 memory; P5 actions | Parity harness: existing voice tests still pass; runtime-enabled turn uses contract events, context/memory, admission, actions; cancel during blocking LLM ends turn with no late audio; voice loop remains YELLOW until physical run |
| `speech/_voice_session.py` `VoiceSessionManager` token FSM + turn fencing | Session Registry/TurnRunner (voice adapter scope) | Map token/turn FSM to `turn_id`/`turn_seq`/session states and contract terminal events; preserve token API used by tests (`_run_turn(token)`) | P1 | FSM/token unit tests pass; stale token cannot start turn or play audio; supersede fences previous turn; terminal event exactly one |
| `speech/_wake_runtime.py` wake lock/state files | Runtime lease manager (voice lease) | Adopt wake lock/state as the voice audio lease; runtime lease registry references owner/PID; release on shutdown/recovery; no second lock | P1 leases; P2 supervisor | Two live owners rejected; stale lock/heartbeat recovery works; lease released on normal/crash shutdown; disarmed state never resurrected |
| `speech/_conversation.py` / `_barge_in.py` fast-path predicates and interrupt handling | Dialogue Orchestrator deterministic fast path + cancellation scopes | Reuse predicates under strategy interface; barge-in emits `INTERRUPTED`, cancels turn scope, drops queued playback segments | P1 cancel; P2 orchestrator/playback actor | Deterministic commands bypass model; barge-in stops playback within target (fixture-based) and late segments dropped |
| `server/routes.py` `/v1/chat/completions`, `server/api_routes.py` WS, `server/stream_bridge.py` `AgentStreamBridge` | Server adapter + TurnRunner + Session Event Broker | Route requests through SessionRegistry/TurnRunner; replace global EventBus subscription with per-session broker lane; stream mapped to contract events; disconnect cancels scope | P1 contract; P2 runtime/broker | Concurrent SSE/WS requests get only their own events (no cross-talk test); disconnect propagates cancel; parity with direct engine path; A3 ephemeral-session policy USER_APPROVED (2026-12-18); implementation NOT AUTHORIZED |
| `server/channel_bridge.py`, `channels/turn.py`, `system/core.py` `run_channel_turn` | Channel adapter + canonical session + runtime | Map sender/session to canonical ID; route through runtime; webhook path uses canonical session store; keep delivery/confirmation adapter | P1; P2; P4-5 canonical mapping | Channel turn emits contract events, resumes session correctly across store paths; confirmation denials block; existing channel tests pass |
| `server/session_store.py` second `SessionStore`; `sessions/session.py` canonical store | Canonical session store + channel adapter/projection | Reduce second store to delivery/channel adapter keyed by canonical `session_id`; additive `(channel_type, sender_id)` mapping table, backup, conflict report, off-by-default adapter flag, rollback; no parallel dialogue state | M1 (P1) | Migration dry-run/apply on copy; channel adapter/webhook same session; rollback flag-off; no data loss or split-brain |
| `/v1/sessions` route import (`openjarvis.sessions.store` missing, 2.0-73) | Session API over canonical store/runtime | Fix/route to existing canonical `sessions/session.py` API as part of session unification (currently broken import) | M1 (P1) | Route import test; session list/create/delete against canonical store |
| `core/events.py` `EventBus` global pub/sub; `AgentStreamBridge` subscription | Session Event Broker + strict allowlisted telemetry mirror | Add/implement session broker with envelope/ordering/bounded queues; mirror only strict numeric/enumerated allowlist fields, never sensitive payloads, non-blocking; stream bridge filters session/turn; keep existing subscribers/tests | M2 (P1) | Broker ordering/validation/bounded-drop tests; mirror allowlist test; session/turn filter prevents cross-talk; no transcript in events |
| `IntelligencePipeline._route` (`applied: False` advisory) | Dialogue Orchestrator + Residency Governor decision | Apply routing per turn with recorded `brain_role/model/reason/confidence/applied/escalation`; pinned model honored | P2 runtime; P3 measurement gates | Routing disclosure tests; no silent swap; pinned unavailable → explicit error; advisory flag replaced by applied decision |
| `learning/routing/tiered_policy.py` `TieredRouterPolicy` | Router policy behind Residency Governor | Retain sticky/explicit-escalation/arithmetic-exclusion semantics; expose decisions to governor/runtime; evaluate thresholds only after measurement | P3 gates | Policy unit tests unchanged; session stickiness; escalation error reporting; 2B never on arithmetic/proof |
| `engine/offload.py` `MEASURED_OFFLOAD`; `engine/ollama.py` keep-alive/`prefer_model`; `intelligence/model_health.py` probe | Residency Governor | Read-only profile; single load queue; admission permits; central preferred-model keep-alive; health unknown≠loaded; memory pressure refusal | P2; P3; measurement gates | Admission concurrency test; no parallel loads; RAM-pressure refusal; `MEASURED_OFFLOAD` constant asserted unchanged; 4B GPU repeat run recorded before any proposal |
| `memory/request_context.py` `RequestMemoryProvider`; four prompt-assembly sites (`BaseAgent`, routes, `JarvisAgent`, voice) | Context Broker + Memory Engine retrieval adapter | Wrap provider as adapter; Context Broker owns all model-facing assembly/budget/truncation/fencing; Memory Engine owns retrieval/ranking; TurnRunner never assembles prompts; voice uses it | M3 (P4-1) | Prompt budget tests; all surfaces use broker; no direct provider calls outside adapter; ownership arbitration test; truncation counts |
| `memory/store.py` `Fact`/`FactStore`; `memory/service.py`; `memory/extractor.py`; `memory/recall.py`; `memory/conflicts.py`; `memory/intelligence.py` | Memory Engine layers + write verification | Add layer/approval/expiry/confidence metadata additively; single retrieval/ranking API; write read-back outcome; completion via broker `TURN_COMPLETED` with turn dedup; keep trust/TTL/conflict rules | P4-2 | Layer retrieval/ranking tests; approval-only preferences; read-back failure yields not-saved; safeguards matrix tests; off-request extraction |
| `sessions/compression.py` + `[compression]` config (unwired) | Context Broker compression strategy | Wire behind Context Broker using existing primitives or formally de-scope config claim with docs/tests | P4-1, P4-3 | Compression integration test or de-scope test/docs; OPEN item closed explicitly |
| `tools/_stubs.py` `ToolExecutor` gates/`cancel()`; `agents/executor.py`; inline agent tool loops (`JarvisAgent`, coordinator) | Action Runtime wrapper over `ToolExecutor` | Keep one gate sequence; add ActionRecord (action ID, objective, class, permission state, evidence, verification, failure reason); route all tool calls via Action Runtime; deadline/cancel/orphan accounting; no gate duplication | P2-4; P5-1/2 | Gate-by-gate parity tests; every side effect has ActionRecord; unknown tool defaults state-changing; cancel blocks not-started calls |
| `security/confirmation.py` `ConfirmationBroker`; `security/capabilities.py`, taint, boundary, injection, audit, file policy, SSRF | Action Runtime permission/approval/audit (unchanged gates) | Consume broker records with exact action+target+args; high-impact always requires explicit per-action human approval regardless of `enforce_tool_confirmation` (E5 USER_APPROVED policy, 2026-12-18; implementation NOT AUTHORIZED); recognized voice text alone never authorizes; persist/join confirmation IDs; audit events join action ID | M7 (P5-2); E5 security review + implementation authorization | Denied/expired/arg-change block with receipt; `enforce_tool_confirmation=false` still blocks high-impact; voice command alone never executes high-impact; taint/capability/audit tests pass unchanged |
| `core/verification.py` receipts; `core/failures.py`; `core/execution.py` `OperationReceipt`; `core/history.py` `HistoryStore` | Action Runtime verification/retry/audit joins | Join ActionRecord to operation/verification receipt/confirmation/audit; keep executor-only receipt issuance; map failure categories to retry rules and supervisor classes | P5-1/3 | Verification wording tests (execution succeeded ≠ verified); retry gate tests; receipt/history joins by action ID; integrity report |
| `orchestration/coordinator.py` plans/recovery; `agents/jarvis.py` | Deep Brain plan adapter + Action Runtime | Add explicit objective/class/acceptance metadata to steps; tool calls through Action Runtime; deadlines shared with turn; keep bounded recovery/timeout fallback/cancel checks | P1 deadlines; P2; P5 | Plan step publishes ACTION events; blocked/cancelled dependency steps skipped; recovery never bypasses confirmation/capability; deadline ends run honestly |
| `speech/_wake_supervisor.py` `WakeSupervisor`/`RecoveryOutcome` wake-turn policy; `speech/_assistant_loop.py` `LocalResponder`; `agents/manager.py` stale tick; `server/app.py` shutdown; `daemon/*` | Task Supervisor + Component Registry | Register `WakeSupervisor` as a wake-turn policy component; wrap per-component recovery; unify failure classes 1–5/budgets/deadlines; central lifecycle; reuse shutdown grace/drain (0.25 s/10 s); reap stale ticks; orphan accounting; integrity fail-closed | M8 (P6) | Failure matrix/stress scenarios pass with fakes; graceful shutdown bounded/idempotent; stale tick overtake metric; WakeSupervisor no auto-rearm; no live process touched |
| `speech/*` STT/TTS backends + audio device streams; `speech/_wake_runtime.py` heartbeat | Voice Engine adapter + Supervisor audio device recovery | Detect device errors; cancel affected turn with no late audio; release lease; bounded reopen; disarm+notify if absent; preserve backend cuda→cpu CPU fallback | P1 leases; P2 adapter; P6 | Fake-device fault tests; lease released; disarmed invariant preserved; no auto-rearm; physical verification still separate |
| `cli/chat_cmd.py`, `cli/_voice_chat.py` | CLI adapter over runtime | CLI chat goes through SessionRegistry/Context Broker/Action Runtime; voice chat uses shared audio lease; in-memory history either opt-in persistent session or explicit ephemeral session | P1; P2; P4; P5 | CLI tests; no mic conflict with wake runtime; session identity/events; parity output |
| `telemetry/*` + voice numeric `_voice_telemetry` | Unified numeric/enumerated telemetry | One schema: Mission 9a `SAFE_FIELDS` + stage/routing/supervisor counters; assert no content fields; privacy allowlist | P1; P2; P6 | Schema allowlist tests; snapshots/events/telemetry content-free; routing/failure/orphan counters present |
| Scheduler/daemon runs (`scheduler/`, `daemon/service.py`, `daemon/gateway.py`) | Runtime scheduled/channel turn source | Produce explicit action intents with objective; use shared runtime when enabled; no parallel side-effect path | P2; P5; P6 | Scheduled action has ActionRecord/approval rules; failure/shutdown behavior bounded; no duplicate execution on restart |

---

## 13. Acceptance test plan (design; to be implemented later)

Tests are grouped by dependency phase; unit/fault-injection tests use fake
engines/tools/devices and must not start/stop live listeners, servers or Ollama
processes. Physical/hardware acceptance is separate and uses
`OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`.

**P1 — Session contract and turn lifecycle**
- Envelope validation, ordering (`seq`), 15-event schema and privacy class
  tests; exactly one terminal event per turn.
- Fencing tests: superseded turn cannot emit output, play audio, mutate context
  or start an action; late results dropped.
- Cancellation/deadline propagation across all seven stages with fake slow
  engine/tool; non-interruptible calls fenced/orphaned and counted; stop
  during in-flight call within target.
- Lease tests: single mic/speaker owner across surfaces; stale lock recovery;
  disarmed invariant; existing wake/session tests pass.
- Existing session/channel/event tests unchanged.

**P2 — Unified Streaming Runtime wiring and parity**
- `SessionHandle`/`TurnRunner` mailbox serializes state; broker bounded
  per-subscriber queues, slow consumer drops latency events but terminal state
  preserved; ordering.
- Admission concurrency default (1) enforced; concurrent sessions isolated;
  queue-full returns typed busy/deadline.
- Wiring uses the single component owners from M2/M3/M4/M7/M8; no duplicate
  admission, Context Broker, Action Runtime or Task Supervisor skeleton;
  parity tests old vs new path behind off-by-default flag.
- Existing speech/server/channel/session/tool/security tests pass; snapshots
  privacy-safe.

**P3 — Routing/residency**
- Fixed local prompt-set evaluation (2B vs 4B vs 9B) recorded with raw results;
  arithmetic/proof never FAST; low-confidence routes up.
- Routing record fields on every turn; pinned model never silently substituted;
  fallback chain honesty; escalation error/grant recorded.
- Sticky session behavior/swap avoidance; load serialization; RAM headroom
  refusal; repeat 4B GPU vs CPU measurement recorded;
  `MEASURED_OFFLOAD` asserted unchanged absent explicit approval.

**P4 — Memory/context**
- Layered retrieval/ranking with metadata; approved preferences only by
  explicit approval, never auto-expire/evict; conflicts never resolved by
  score; `withheld` reported.
- Write read-back outcome tests: failed read-back → not saved; duplicate merge;
  secret/injection scan; tool output not auto-extracted; forget honored;
  cross-project/session isolation.
- Context budget/truncation digest; overflow shrink retry; current input
  protected; `[compression]` wired with tests or de-scoped with docs/tests.
- Completion extraction via broker `TURN_COMPLETED` dedup by turn; cancelled/
  failed turns ignored; retrieval p95/budget measured with real data.

**P5 — Action runtime**
- Every side effect from voice/CLI/server/channels/scheduler has ActionRecord
  with action ID, objective, class, permission state, evidence, verification,
  failure reason; unknown tool defaults state-changing.
- Gate sequence unchanged (capability, taint, rate, injection, boundary,
  confirmation, cancel/deadline); confirmation denied/expired blocks; high-impact
  always explicit approval.
- Read-back verification where verifier exists; not-verifiable honest wording
  in model/spoken/text output; execution success ≠ verified.
- Idempotency ledger: duplicate in-flight/duplicate idempotent dedup; writing
  action never auto-retried when effect possible; verify-before-retry.
- Audit/receipt/history/confirmation joins by action ID; integrity checks;
  no content leakage.

**P6 — Supervisor/reliability**
- Failure classes 1–5 mapping tests; retry budgets/backoff bounded and
  cancellable; suppressed retry reasons recorded.
- Failure matrix rows (20) with fault-injected components: actor stall,
  supersede, deadlines, tool timeout read/write, confirmation/capability/taint,
  model load failure, malformed output, residency pressure, STT/TTS failure,
  audio device disconnection, slow broker, memory extraction, shutdown, crash
  recovery, stale tick, integrity failure, duplicate voice owner, disk write
  failure.
- Stress scenarios: long conversation, repeated interruptions, model loading
  failures, memory pressure, audio device disconnection, concurrent requests,
  tool timeouts, application shutdown.
- Graceful shutdown bounded/idempotent; lease release; stores closed; restart
  does not auto-resume side effects; disarmed invariant preserved.
- Full existing suite (speech, server, channels, sessions, tools, security,
  history) passes unchanged.

**Documentation guards** (already present for this queue):
- Each mission design document is UTF-8 without BOM, declares DESIGN COMPLETE —
  IMPLEMENTATION NOT STARTED, contains required sections, key terms/events,
  and only cites repository files that exist.
- Master plan declares `ARCHITECTURE DESIGN COMPLETE — IMPLEMENTATION NOT
  STARTED`, contains the migration matrix columns, standing constraints and
  phase/mission references.

---

## 14. Decisions, open questions and risks (consolidated)

**Decisions (proposed final technical designs; 16 policies USER_APPROVED in Mission 17; 28 decision rows remain not user-approved):**

1. Recommended runtime: Unified Streaming Runtime as strangler behind an
   off-by-default flag (Mission 8/10), retaining tool gates, receipts,
   coordinator, memory store, security scanners, wake lock/lease.
2. Session contract: 15-event schema version 1 with session/turn identity,
   closed `TURN_FAILED.reason` enum, four cancellation scopes, orphan/fence
   policy, leases, privacy classes; `EventBus` legacy-only with strict mirror
   allowlist (Mission 9b, remediated Mission 16).
3. Routing: hybrid session-pinned (weighted 3.94) with 2B hard-excluded from
   arithmetic/proof, fast lane gated on missing quality measurements, 9B
   explicit escalation only, no silent pinned-model substitution; every turn
   records role/model/reason/confidence/applied/escalation.
4. Memory: seven explicit layers, one Context Broker with token budget,
   user-approved preferences only by explicit approval, conflict handling not
   by score, read-back write verification, completion extraction via broker
   with turn dedup.
5. Actions: ActionRecord authoritative with unique action ID, objective,
   four-class taxonomy (unknown → state-changing), execution separate from
   verification, read-back where verifier exists, idempotency ledger keyed by
   session/turn/step/tool/canonical args, no automatic effect-duplicating
   retries, audit joins, high-impact non-bypass.
6. Supervision: failure classes 1–5 mapped to existing categories, bounded
   retry/deadlines, component registry/lifecycle, honest orphan accounting,
   device recovery with disarmed invariant, ordered/idempotent shutdown reusing
   existing grace/drain bounds, integrity fail-closed.
7. Standing constraints preserved: `MEASURED_OFFLOAD` 2B=25/4B=0/9B=20;
   voice loop YELLOW — NOT READY; `[compression]` OPEN until P4-3; no
   threshold/STT/model/offload changes without evidence + approval; no cloud or
   paid dependencies; no physical acceptance claims.

Full proposed decisions, owners and acceptance tests are in
`docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md` (44 decision rows
A1–F7). Mission 17 records explicit user policy approvals for 16 of them (A3,
A5, B6, C5, C7, D4, D5, D6, D8, E1, E2, E3, E4, E5, F3, F4) in §5. The
remaining 28 decision rows remain **not user-approved**. Policy approval does
not establish technical readiness, complete measurements or authorize
implementation; see `MISSION_17_DECISION_FORMALIZATION_REPORT.md` and
`MISSION_17_OPEN_DECISIONS.md`. `USER_APPROVAL_REQUIRED.md` remains the
historical Mission 16 pending register.

**Unresolved items (approval, measurement or physical evidence only):**

- Measurement values/protocols: B3 fence latency, B4 orphan timeout/retention,
  B5 deadline/cleanup values, C1 concurrency, C4 swap/headroom thresholds, C5
  2B quality gate, C8 queue/wait thresholds, D2 tokenizer/budget. Values are
  intentionally unresolved; no numeric default is invented (protocols in
  `FINAL_ARCHITECTURE_DECISION_REGISTER.md`).
- Open technical/approval items: the remaining 28 decision rows and any separate
  future approval (including C5 enablement, D6 TTL values, E1/E2 retention and
  C7 interactive 9B); no recommendation is approved by a doc test, silence or
  existence of a design document. See `MISSION_17_OPEN_DECISIONS.md`.
- Evidence gaps: Mission 9c architecture review documents are ABSENT (C-10);
  Uzbek/mixed-language support has no local evidence and no Uzbek
  claim is made (C-12; English is the only plausible existing path and still
  needs physical acceptance); routing measurements are missing (C-13).
- Mission 9a physical pending items (all pending; see
  `docs/architecture/PHYSICAL_ACCEPTANCE_CHECKLIST.md`): calibration run, six
  wake trials, four STT phrases, physical voice-turn latency baseline,
  wake/STT acceptance 2.0-55/2.0-56, barge-in contention, playback quality,
  STT candidate comparison, optional 4B GPU repeat, and the remaining
  outstanding items in that checklist.
- Schema extensions (streaming partials/token deltas), `[compression]`
  wire-vs-de-scope, spoken-brevity policy and disabled-component re-enable UX
  are product/implementation choices to be approved with the relevant decision
  or later mission; they do not reopen the Mission 15 architecture conflicts.

**Risks (summary):**

- Dual-path drift during strangler migration; mitigate with parity tests,
  explicit flags, single authority per state.
- Actor/broker overhead and thread/GIL blocking on a constrained laptop;
  measure per-stage deltas.
- Cancellation illusion for non-interruptible backends; fence/orphan and
  fault-injection mandatory.
- Model swap thrash/thermal variance on 4 GB/16 GB hardware; admission,
  sticky routing, measured gates, no offload change without approval.
- Memory/context prompt growth, false/duplicate/stale memories, injection,
  data leaks; safeguards matrix and privacy allowlists.
- Action gate duplication, approval fatigue, false-success language,
  idempotency false confidence; wrapper preserves gate sequence, exact binding,
  honest verification wording.
- Supervisor retry storms, auto-rearm privacy violation, live-path
  interference; bounded central policy, disarmed invariant, no live process
  changes in design/tests.
- Unmeasured physical behavior; only the physical calibration procedure can
  claim microphone/speaker/voice acceptance.
- P0 physical items remain open; design completion does not close P0,
  implement any phase, or change standing state.

---

## 15. Final status

**ARCHITECTURE DESIGN COMPLETE — IMPLEMENTATION NOT STARTED.**

**Mission 16 remediation verdict (historical): REMEDIATION COMPLETE — AWAITING USER APPROVAL.**

**Mission 17 decision formalization verdict: DOCUMENTATION COMPLETE — 16 USER_APPROVED POLICIES; TECHNICAL READINESS NOT ESTABLISHED; MEASUREMENTS INCOMPLETE; IMPLEMENTATION AUTHORIZATION NOT GRANTED.**

All design-queue missions (9b unified session contract and Missions 10–14:
streaming runtime, intelligence routing, memory/context, action runtime,
supervisor/reliability) are documented with findings, decisions, unresolved
questions and acceptance criteria, and the Mission 15 conflicts C-01–C-13 are
remediated in documentation as recorded in
`docs/architecture/ARCHITECTURE_REMEDIATION_REPORT.md`. Mission 17 registers 16
explicit user policy approvals in the canonical register §5; 28 decision rows
remain not user-approved and technical readiness is not established. No
implementation, migration, configuration change, live-process action or
physical acceptance claim has been made. No gate passes; GATE 0–5 remain **NOT
PASSED**; implementation is not authorized while technical readiness,
measurement and physical blockers remain. Exact next action: user/owner reviews
`MISSION_17_DECISION_FORMALIZATION_REPORT.md` and
`MISSION_17_OPEN_DECISIONS.md`, performs the Mission 9a physical baseline in
`PHYSICAL_ACCEPTANCE_CHECKLIST.md`, and records measurement results before the
readiness gate is re-run.
