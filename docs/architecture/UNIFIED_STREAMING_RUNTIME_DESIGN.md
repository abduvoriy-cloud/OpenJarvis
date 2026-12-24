# Unified Streaming Runtime Design

**Mission 10 — DESIGN ONLY. Status: DESIGN COMPLETE — IMPLEMENTATION NOT STARTED.**

No migration, production code or configuration change is made by this design.
It builds on:

- `docs/architecture/UNIFIED_SESSION_CONTRACT.md` (Mission 9b: session/turn
  identity, 15-event schema, cancellation scopes, resource leases).
- `docs/architecture/OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md` (Mission 8
  recommended architecture: Unified Streaming Runtime; weighted matrix
  A 3.85, B 4.05, C 3.30, Hybrid 4.35).
- `docs/architecture/OPENJARVIS_IMPLEMENTATION_ROADMAP.md` (P1-P7 tasks).
- `docs/architecture/OPENJARVIS_P0_BENCHMARK_REPORT.md` (Mission 9a measured
  evidence and numeric-only telemetry fields).
- `docs/architecture/OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md` (current state,
  bottlenecks, concurrency inventory).

Labels used below: **M** = measured evidence from Mission 8/9a; **S** = source
audit fact; **P** = proposal / design target (not implemented).

---

## 1. What the existing implementation does (S, source audit)

The current system is not one runtime. It is several execution paths that
share a few libraries:

| Path | Entry | Brain | Memory | Tools/actions | Telemetry | Cancellation |
|---|---|---|---|---|---|---|
| Voice | `speech/_assistant_loop.py` `AssistantLoop` -> `VoiceSessionManager.run_turn` -> `LocalResponder` | Direct `engine.generate/stream` with one model | None (voice bypasses `RequestMemoryProvider`; 2.0-69) | None | Numeric `_voice_telemetry` + `_emit` string kinds | Capture/playback cancel; blocking LLM/TTS not interrupted (2.0-71) |
| CLI chat | `cli/chat_cmd.py` | Agent selected in process; streaming `engine.stream` for voice or chat | Optional memory service | Tools available if selected | EventBus + telemetry | Process/Ctrl+C only |
| Server HTTP/SSE/WS | `server/routes.py` `/v1/chat/completions`; `server/api_routes.py` WS; `server/stream_bridge.py` | Direct engine, `JarvisAgent`, or managed agent | `RequestMemoryProvider` per request | `ToolExecutor` via agent | `EventBus`, `TelemetryStore`, `TraceCollector` | `AgentStreamBridge` cancels asyncio wrapper only; WS disconnect does not stop sync worker |
| Channels | `net: system/core.py` adapter `run_channel_turn`; `server/channel_bridge.py` webhook | `system.ask()` / channel agent | Canonical vs second session store (2.0-74) | `ToolExecutor` through agent, confirmation broker | EventBus + session/notification stores | None mid-turn |
| Scheduler/daemon | `scheduler/scheduler.py`, `daemon/*` | ephemeral agent runs | receipt history | tools | EventBus | polling loops |
| Management/learning | `learning/spec_search`, `optimization`, `evals` | own sessions | own stores | evals | own | own |

Shared primitives that already exist and should be reused rather than
rewritten (S):

- `IntelligencePipeline` (`intelligence/pipeline.py`): `prepare` reads goal,
  `_route` builds requirements/router decision but marks request-level routing
  **advisory** (`"applied": False`, L373-377); `execute`/`run` calls the
  coordinator, records memory, builds evidence digest. Planning is step-level.
- `JarvisAgent` (`agents/jarvis.py`): tool-using agent that wires
  `StepMemoryProvider`, `RequestMemory`, coordinator, and emits
  `AGENT_TURN_START/END`.
- `OrchestrationCoordinator` (`orchestration/coordinator.py`): plan steps,
  model routing per step, `ThreadPoolExecutor(max_workers=limit)` execution,
  bounded single recovery attempt, timeout fallback, durable run/step state,
  `cancel_run`/`is_cancelled` checked between steps (2.0-71), receipts and
  verification in outcomes.
- `ToolExecutor` (`tools/_stubs.py`): capability policy, rate limiter,
  injection scan, taint, confirmation broker, cancellation of not-yet-started
  calls (`cancel()`/`cancelled`), execution receipts, verification receipt
  issuance (`core/verification.py`).
- `MemoryService` (`memory/service.py`): background extraction thread with
  TTL, trust tiers, injection quarantine; `RequestMemoryProvider`
  (`memory/request_context.py`): request-path retrieval with project
  resolution, conflicts, bounded chars (default 4000) and facts (default 6).
- `EventBus` (`core/events.py`): synchronous in-thread pub/sub; telemetry only
  per Mission 8/9b.
- `InstrumentedEngine`, `TelemetryStore`, `TraceCollector`, numeric
  `_voice_telemetry` (Mission 9a `SAFE_FIELDS`).
- `OllamaClient` residency controls (`engine/ollama.py`: `keep_alive=30m`,
  swap `5m`, `prefer_model`, `resolve_num_gpu` from `MEASURED_OFFLOAD` 2B=25 /
  4B=0 / 9B=20), residency probe in `intelligence/model_health.py`.
- Speech: capture -> STT -> responder -> TTS->playback in `AssistantLoop`,
  half-duplex interlock, wake runtime lock (`speech/_wake_runtime.py`),
  `WakeSupervisor` bounded retry, `VoiceSessionManager` token FSM.

What is missing (S/P):

- No shared runtime object or event broker with session/turn correlation.
- No single context assembly point (prompts, history, memory, tool schema are
  assembled in at least four places: `BaseAgent._build_messages`,
  `routes.py` identity/memory injection, `JarvisAgent` step memory, voice
  `LocalResponder`).
- No cross-surface cancellation/deadline propagation.
- No backpressure or bounded queues for sessions; server accepts unbounded
  concurrent requests; voice and server compete for model capacity.
- No task-level supervision: failures are handled per component (voice
  `WakeSupervisor`, coordinator recovery, agent retry, server error frames).
- No unified execution state view: state is spread across `WakeState`,
  `TurnTiming`, trace rows, coordinator durable rows, receipts and session
  stores.

---

## 2. Target runtime: components and responsibilities

**Name:** Unified Streaming Runtime (USR). It is an event-driven, session-aware
coordinator built over existing primitives, not a rewrite of them.

```mermaid
flowchart TB
    subgraph Surfaces["Surface adapters"]
        V["Voice Engine adapter<br/>(capture, wake, STT, TTS, playback)"]
        C["CLI adapter"]
        S["Server adapter (HTTP/SSE/WS)"]
        CH["Channel adapter"]
    end

    subgraph Runtime["Unified Streaming Runtime"]
        SR["Session Registry + TurnRunner<br/>(M9b contract, turn_seq fencing)"]
        EB["Session Event Broker<br/>(ordered, bounded, validated)"]
        DO["Dialogue Orchestrator<br/>(strategy: fast path vs full path)"]
        CB["Context Broker<br/>(single prompt/context assembly, token budget)"]
        FR["Fast Brain<br/>(deterministic paths + fast lane policy)"]
        DR["Deep Brain<br/>(agent + coordinator + tools)"]
        AR["Action Runtime<br/>(ToolExecutor gates, confirmation, receipts)"]
        ME["Memory Engine<br/>(retrieve on request, extract async)"]
        RG["Residency Governor + Router<br/>(model health, keep-alive, admission)"]
        TS["Task Supervisor + Telemetry<br/>(lifecycle, retries, deadlines, budgets)"]
    end

    subgraph Engines["Engine pool"]
        OLL["Ollama local models<br/>(2B/4B/9B, MEASURED_OFFLOAD unchanged)"]
        STT["STT backend"]
        TTS["TTS backend"]
    end

    V --> SR
    C --> SR
    S --> SR
    CH --> SR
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
    V --> STT
    V --> TTS
    AR --> EB
    ME --> EB
    TS -. supervises .-> SR
    TS -. supervises .-> DO
    TS -. supervises .-> DR
    TS -. supervises .-> AR
    TS -. supervises .-> RG
    EB --> V
    EB --> S
    EB --> C
    EB --> CH
```

### 2.1 Component responsibilities

| Component | Owns | Must not do | Existing code to wrap |
|---|---|---|---|
| **Voice Engine** | Audio capture, wake, STT, TTS synthesis, playback queue, half-duplex interlock, device leases (M9b §5) | Assemble prompts, call engine directly, choose models, write memory | `speech/_voice_session.py`, `_assistant_loop.py`, `_voice_pipeline.py`, `_barge_in.py`, `_conversation.py`, `_wake_runtime.py` |
| **Dialogue Orchestrator** | Per-turn strategy: classify turn, choose fast deterministic action vs model turn, select fast/deep brain, manage conversation window, produce/emit contract events via TurnRunner | Perform device I/O, bypass action confirmation, hold user data outside session context | New; strategy interface inspired by coordinator `Plan`/classifier, `learning/routing` |
| **Context Broker** | Single assembly of system identity, session history, retrieved memory, summaries, tool schema; token budget and truncation digest; untrusted-content fencing | Retrieve without trust/status filter; store transcripts; expose memory text in telemetry | `memory/request_context.py` (`RequestMemoryProvider`), `memory/request_context.py` conflict filtering, `sessions/compression.py` (targets the unwired `[compression]`), agent prompt assembly |
| **Fast Brain** | Deterministic command/action paths (stop, reminders, exits, short lookups) and the low-complexity fast lane decision (subject to Mission 11 gates) | Assume 2B is adequate for all "simple" tasks; run arithmetic/proof tasks on 2B | Fast-path predicates in `speech/_conversation.py`, `_reminder_intent.py`; `TieredRouterPolicy` |
| **Deep Brain** | Agent + orchestration path for ordinary/deep reasoning, multi-step plans, tools | Re-implement tool gates; ignore deadlines | `agents/jarvis.py`, `orchestration/coordinator.py`, `intelligence/pipeline.py`, agents registry |
| **Action Runtime** | Tool/action execution with capability/taint/rate/confirmation/verification gates, action IDs, idempotency and verification evidence | Claim success without evidence; execute after cancel | `tools/_stubs.py` `ToolExecutor`, `security/*`, `core/execution.py`, `core/verification.py`, `core/failures.py` |
| **Memory Engine** | Memory retrieval adapter, async extraction/consolidation job, trust tiers, TTL, write verification, receipt store | Persist transcripts; mix working/session context with long-term facts | `memory/service.py`, `memory/store.py`, `memory/intelligence.py`, `memory/extractor.py` |
| **Residency Governor + Router** | Model choice (Mission 11), warm set, keep-alive/swap policy, load/evict coordination, inference admission permits | Change `MEASURED_OFFLOAD` without evidence + approval; allow concurrent model loads to thrash 4 GB VRAM | `engine/ollama.py` (`prefer_model`, keep-alive), `engine/offload.py` (read-only), `intelligence/model_health.py`, `intelligence/model_catalog.py`, `learning/routing/tiered_policy.py` |
| **Task Supervisor** and **Telemetry** (two canonical components; Mission 14 heading "Task Supervisor + Telemetry" is a shorthand) | Task Supervisor: turn/task lifecycle tracking, deadlines, retry policy, failure classes, orphan accounting, health probes, runtime state snapshot. Telemetry: privacy-safe numeric/enumerated metrics only. | Cancel non-interruptible work by pretending it stopped; log content; merge Telemetry into the lifecycle owner | `core/failures.py`, `speech/_wake_supervisor.py` `WakeSupervisor`/`RecoveryOutcome`, `speech/_assistant_loop.py` `LocalResponder`, `engine/_residency` probe, `telemetry/*`, Mission 9a numeric fields |
| **Session Registry + TurnRunner** | M9b session/turn identity, fencing, context snapshots, leases, turn state machine, event validation | Let surfaces mutate session state directly or emit unvalidated events | New; wraps existing surfaces via adapters |
| **Session Event Broker** | Per-session ordered delivery, bounded per-subscriber queues, validation, mirror to legacy `EventBus` (sanitized, non-blocking) | Carry transcript/audio/prompt content | New; `core/events.py` retained for telemetry |

---

## 3. Event-driven execution model

### 3.1 Runtime objects

- **Runtime** — process singleton owning the Session Registry, broker,
  worker pools, model admission, supervisor; start/stop with the host surface
  (CLI process, server app, daemon).
- **SessionHandle + TurnRunner mailbox** — the serial per-session mailbox (one
  asyncio task or a dedicated worker with a bounded queue) owned by
  `SessionHandle` and executed by `TurnRunner`. "Session actor" is a deprecated
  shorthand for this mailbox, not a separate class. All turn starts/ends/context
  mutations for a session are serialized through it. Slow work (inference,
  tools, STT) runs in child tasks/threads and reports back via messages; the
  mailbox never blocks on them.
- **Stage task** — a child task for one stage of a turn (capture, STT,
  context, inference, TTS, playback, action, memory), carrying the turn's
  cancellation scope and deadline.
- **Broker** — receives contract events from TurnRunner and fans them out to
  subscribers (SSE/WS clients, UI, telemetry projection, playback controller)
  with bounded per-subscriber queues; slow consumers drop latency events and
  receive a state snapshot instead.

### 3.2 Turn flow (normal text turn, streamed)

```
Surface adapter
  -> SessionHandle/TurnRunner: open_turn(session_id, input, deadline)
       -> TurnRunner assigns turn_id, turn_seq; fences previous active turn
       -> publishes TURN event start (internal; THINKING_STARTED when LLM work starts)
  -> Dialogue Orchestrator.strategy(turn_input, session_context)
       -> deterministic fast path?  -> Fast Brain (may be instant)
       -> else                       -> Context Broker -> Deep Brain (agent/coordinator)
  -> Inference runs in worker; streaming chunks arrive as internal token events
       -> on first token: FIRST_TOKEN; sentence splitter feeds TTS as available
       -> TTS chunk -> AUDIO_STARTED -> playback queue -> speaker task
       -> text delta -> surface text stream
  -> tool intents -> Action Runtime (guarded) -> ACTION_REQUESTED/COMPLETED
  -> all stage tasks finish -> TURN_COMPLETED | TURN_FAILED (exactly one)
  -> SessionHandle appends approved output to session context
```

Key properties:

- **Streaming in/out**: STT may emit partials (contract currently only has
  final `TRANSCRIPT_READY`; partials are internal/extension until schema
  revision); LLM tokens stream from the engine; sentence/segment boundaries
  feed TTS incrementally; audio chunks play while later text is generated.
- **Incremental processing**: the Dialogue Orchestrator can start context
  retrieval and model admission while speech is still ending (endpointing
  events), but must not commit a turn's input until final transcript/input is
  accepted. Retrieval results are tagged with `turn_id` and discarded if the
  turn is superseded.
- **Session-aware**: every event, context access, memory call, action and
  model request carries `(session_id, turn_id, turn_seq, task_id)`.
- **Single source of truth**: `SessionHandle` + `TurnRunner` hold the
  authoritative `SessionState` and `TurnState` (`QUEUED/RUNNING/terminal`). Everything else
  (events, playback, deliveries, receipts, traces) is derived or evidence,
  never authority. Consumers render a snapshot obtained from the runtime if
  they miss events.

### 3.3 Fast path vs deep path (Dialogue Orchestrator)

| Strategy | Trigger (design) | Path | Target latency |
|---|---|---|---|
| Deterministic fast path | Recognised stop/exit/wake commands, reminders, simple time/clock queries, exact small calculations marked deterministic | In-process handler; no LLM; may still use Action Runtime for side effects (confirmation rules unchanged) | Immediate (< 50 ms code path; build facts M) |
| Fast Brain model turn | Low-complexity conversation/simple question; Mission 11 policy allows fast lane and admission is available | Small model lane (if measurement gate passes; otherwise current default model) with tight token budget | First token p50 ≤ 1.0 s (estimate target from Mission 8) |
| Deep Brain turn | Everything else, or fast lane declined/over budget | Agent/coordinator with tools, verification, multi-step | First token p50 ≤ 2 s, full p50 ≤ 6 s / p90 ≤ 12 s (estimates; to be measured) |
| Clarification | Context Broker/classifier detects ambiguous project/input | Ask a short question; no model call | Immediate |

The strategy is explicit and recorded on the turn for disclosure; it never
silently downgrades a user-selected model or escalation (aligns with Mission 11
and defect 2.0-62).

### 3.4 Speaker/playback decoupling

Playback is its own actor with a queue of bounded segments (`segment_id`,
`turn_id`, `turn_seq`). The TTS stage enqueues; the playback actor checks
`is_current(turn_id)` before each segment and stops on `INTERRUPTED`. Barge-in
monitor emits an interruption event; TurnRunner cancels the turn; the
playback actor drops queued segments of that turn immediately. This replaces
the implicit coupling where synthesizer threads and playback live in the voice
loop's call stack (S).

---

## 4. Concurrency model

### 4.1 What runs concurrently

- Multiple **sessions** (subject to leases: one microphone/speaker owner,
  inference admission permits; M9b §5).
- Within a turn: **context retrieval** (memory) in parallel with **model
  admission** and, where already available, early **STT partials**; **tool
  calls** that the plan declares independent can run in the bounded action
  pool; **TTS synthesis** overlaps **LLM token generation** and **playback**
  overlaps both (pipelining).
- **Background components** always run concurrently with turns: memory
  extraction queue, telemetry/sampling, health probes, scheduler/daemon ticks,
  session expiry sweeps.
- **Supervisor** watches all of the above and never participates in data flow.

### 4.2 What must remain sequential

| Sequence | Why | Enforcement |
|---|---|---|
| Session context read snapshot -> turn start -> context append | Prevent partial turns corrupting history | SessionHandle/TurnRunner mailbox |
| Turn supersede: cancel old -> fence -> start new | Latest-command-wins | SessionHandle/TurnRunner + `turn_seq` |
| Tool call ordering for dependent actions in one plan | Side-effect ordering and verification | Coordinator plan dependency graph; action runtime does not parallelize dependent steps |
| Confirmation wait before execution | Human decision is a state transition | Confirmation broker record; no execution without consumed approved record |
| Model residency swap / load | 4 GB GPU and RAM cannot load multiple large models safely | Residency Governor single load queue, admission permits |
| Event delivery per session | Ordering by `seq` | Broker per-session lane |
| Audio playback on one speaker device | Exclusive device lease | Playback actor |

### 4.3 What can be cancelled

All cooperative stages from Mission 9b §4.2: capture, STT, LLM streaming,
TTS synthesis (between segments/chunks), playback (chunk boundary or player
stop), memory retrieval (result discarded), tool execution before it starts
(ToolExecutor `cancel()` already blocks not-yet-started calls; S), and
coordinator steps not yet started. In-flight non-interruptible calls are
fenced/orphaned per M9b §4.3, never claimed stopped.

### 4.4 What can be retried

| Work | Retry? | Rule |
|---|---|---|
| Transient infrastructure error before side effect (model temporarily unavailable, connection reset, timeout with no tool call returned) | Yes, bounded | Use `core/failures.py` `may_retry` / `retry_can_duplicate_effect`; coordinator already encodes "one bounded recovery attempt" (S) |
| STT/LLM inference (no side effect) | Yes, bounded | New turn attempt or same turn with same `turn_id` marked retry; user-visible answer must not duplicate audio |
| Memory extraction job | Yes | Async queue with backoff; idempotent merge key in `MemoryIntelligence` (S) |
| Tool call that may have had an effect | Only when `retry_can_duplicate_effect` is false (e.g. read-only tools, known no-effect failures like invalid input/permission denied/tool unavailable — S) | Otherwise verify state first, then decide; never auto-retry a writing tool without read-back/idempotency key |
| Confirmation denial/expiry | No | A decision, not a fault (S coordinator) |
| Cancelled by user/session/shutdown | No | New turn required |

### 4.5 Duplicate action prevention

- **One action ID per attempt** minted before every gate (`ToolExecutor` already
  mints `operation_id` before gates, S). Action Runtime extends this to a
  durable action record.
- **Idempotency key**: `(session_id, turn_id, step_id, tool_name, normalized
  argument fingerprint)` for actions classified idempotent; action runtime
  keeps an in-flight/completed ledger and refuses a second execution with the
  same key while the first is unresolved.
- **Receipts and verification**: `OperationReceipt` records `task_id`,
  `parent_task_id`, requested action, refs, `execution_status`,
  `verification_status`; only verified evidence can support "done".
- **Retry gate**: retries consult action classification (read-only / reversible
  / state-changing / high-impact per Mission 13) and failure category; if the
  previous attempt could have had an effect, the retry must first read state.
- **Confirmation binding**: approval records bind exact action + target and
  expire; a retry needs a fresh decision for state-changing actions if the
  original approval was consumed.

### 4.6 Backpressure

- Per-session inbound queue bounded (default 1 active + 1 pending; overflow
  policy per surface: reject with busy error for channels, supersede for voice
  and WS).
- Broker subscriber queues bounded (default 64 events); on high-water mark,
  drop non-terminal events for that subscriber and flag `snapshot_required`.
- Inference admission queue bounded by `max_inference_concurrency` (default 1
  on target hardware until measurement says otherwise) + `max_queue`;
  excess turns wait with deadline or fail with `BUSY`.
- Memory extraction queue bounded; drop oldest low-priority jobs under
  pressure (never blocks the request path).
- Audio queues bounded by segments; drop segments of non-current turns.
- Slow surfaces (SSE/WS client not reading) cannot block producers: its queue
  overflows, latency events drop, terminal state remains in session snapshot.

### 4.7 Failure isolation and recovery

- Every actor/stage boundary catches its own errors, converts them to typed
  failure categories (`core/failures.py`), and reports via events +
  TurnRunner. A failing stage cannot kill the runtime loop or other sessions.
- Actor supervision: restart a failed actor if it is stateless (broker
  subscriber, metrics exporter); stateful actors (session, playback) are
  recreated from snapshot/lease state only with fencing; unresolved old tasks
  are marked orphaned.
- Recovery after partial failure uses the Mission 9b journal rules: committed
  stages are recorded; side-effecting stages are never auto-replayed unless
  classified idempotent; read-back verification decides retry for actions.
- The runtime's own startup recovery cleans leases whose PID is dead and marks
  journaled in-flight turns as interrupted (no silent resurrection).

### 4.8 Observable execution state

- `RuntimeSnapshot` (read-only, privacy-safe): runtime id, sessions
  (`session_id`, surface, state, active_turn_id, turn_seq, lease summary),
  queue depths, active/orphan inference permits, model residency/health
  summary, supervisor health/restart counters, recent error categories.
- `SessionSnapshot` / `TurnSnapshot`: state, stage, deadline remaining,
  cancellation reason, action IDs/status, verification outcomes (categories
  only), event `seq` watermark.
- Existing telemetry remains numeric/enumerated (`SAFE_FIELDS`); content never
  enters snapshots or telemetry.
- Runtime exposes the snapshot via an in-process API and an authenticated
  local diagnostics surface; no transcript/prompt/audio fields exist.

---

## 5. Event-driven orchestration vs. existing polling/callbacks

| Concern | Current (S) | Target (P) |
|---|---|---|
| Session event delivery | Global synchronous `EventBus`; `AgentStreamBridge` subscribes globally; voice uses callback `_emit` | Session broker with `session_id`/`turn_id`/`seq`, per-session lanes, bounded queues, validation; legacy `EventBus` mirrored only for telemetry |
| Streaming bridge | `asyncio.to_thread` agent + EventBus->queue push | TurnRunner stage tasks; agent adapters run as supervised workers; events tagged and filtered by turn |
| Tool calls | Synchronous inside agent loop | Action Runtime requests from orchestrator; confirmation wait async with deadline; independent calls bounded-parallel |
| Memory | Per-request provider in server/agent; background `MemoryService` via EventBus subscription | Context Broker calls retrieval adapter (same provider) with turn deadline; Memory Engine consumes completion events from broker |
| Model residency | Each caller passes model; Ollama keep-alive env; no admission | Residency Governor admission queue + keep-alive/swap policy + health probe; routing decision explicit per turn |
| Cancellation | Per-component | Unified CancellationScope propagated across all stage tasks (M9b §4) |
| Telemetry | Trace/EventBus + voice numeric recorder | One schema for all surfaces: M9a voice fields + server/CLI stage fields; numeric/enumerated only |

---

## 6. Token/context and latency budget (design targets, estimates)

These are goals, not measurements. Only Mission 9a numbers are measured.

| Metric | Measured today (M) | Design target (P) | Measurement method |
|---|---|---|---|
| First audio after speech ends | 2.13–4.78 s probe; median total flow 36.73 s (M) | p50 ≤ 1.5 s, p90 ≤ 2.5 s | Instrumented stage timestamps |
| First token (fast lane) | not separated (2.0-63) | p50 ≤ 1.0 s | `FIRST_TOKEN` latency |
| Voice reply generation | 21.11 s median (M) | p50 ≤ 6 s, p90 ≤ 12 s | Turn timing |
| Full voice turn | 36.73 s median (M) | p50 ≤ 10 s, p90 ≤ 18 s | Sum of stages |
| Barge-in to silence | unmeasured | ≤ 350 ms (estimate) | Playback/interrupt timestamps |
| Stop during in-flight LLM | not aborted (2.0-71) | ≤ 1 s to cancel propagation at engine/stream boundary; output stops promptly | `INTERRUPTED` -> fence timestamps + orphan metric |
| Orchestrator tail | p90 87 s, max 435 s (M) | interactive deadline default ≤ 90 s p99; no unbounded runs | Trace deadline/cause fields |
| Context prompt tokens | not budgeted centrally | explicit per-route budget in Context Broker; truncation digest counts only | Context digest |
| Memory retrieval p95 | 0.6 ms median probe (M) | ≤ 50 ms p95 with real data | Retrieval timing |

---

## 7. Comparison with the existing implementation

| Capability | Existing | Target difference | Blocking prerequisite |
|---|---|---|---|
| Voice intelligence | Direct engine call, one model, no memory/tools/traces (2.0-69) | Voice becomes a surface client of Dialogue Orchestrator/Context Broker/Action Runtime | P1 session contract, P2 runtime, P4 routing/memory |
| Server/CLI/channels | Separate paths, storage and event semantics | Share runtime/session contract; stateless HTTP remains a documented adapter option | P1 contract, P2 adapters |
| Tool/action reliability | Strong `ToolExecutor` gates, receipts/verification, confirmation, retries constrained | Preserved and made the single Action Runtime for every surface, including voice | P2-4, P5-2 |
| Memory | Split: server/agent `RequestMemoryProvider`; background `MemoryService`; voice none | Context Broker unifies retrieval for every surface; trust filtering preserved; trusted TTS-safe summaries for voice | P4-1/P4-2 |
| Routing | `TieredRouterPolicy` exists and is sticky per session but request-level routing is advisory in `IntelligencePipeline` (`applied: False`); voice ignores it | Explicit per-turn routing with disclosure, admission control, residency governor; no silent model swap | P3-4, P4-4, Mission 11 design approval |
| Compression | `[compression]` config unwired (OPEN) | Context Broker owns token budgeting and either wires a strategy or the claim is de-scoped with tests | P4-3 |
| Events/telemetry | Synchronous global bus; trace rows; separate voice numeric recorder | One contract broker + unified numeric telemetry schema; legacy bus retained for telemetry | P1, P2 |
| Failure recovery | Per-component retries/recovery; coordinator bounded recovery; no runtime-level supervision | Task Supervisor with failure classes, deadlines, orphan accounting, health, graceful shutdown | P2, P6, Mission 14 |
| Wake/live path | Mission 3/Mission 7/9a voice loop and wake lock stay YELLOW — NOT READY | Unchanged by design; runtime must not start/stop/alter live listener or thresholds; adapter runs current loop | P1-5 parity gate |

---

## 8. Implementation boundaries and migration route (design only)

The runtime is introduced as a **strangler** behind an explicit off-by-default
flag so the current loop can keep running (P2-6). Mission 16 C-06 resolution:
the authoritative dependency order is `IMPLEMENTATION_MIGRATION_SEQUENCE.md`
M0A–M9; the P labels below are roadmap aliases only and must not create a
second broker, admission queue, Context Broker, Action Runtime or Task
Supervisor skeleton.

1. **P1/M1–M2 (Mission 9b)**: canonical session identity and `/v1/sessions`
   repair plus session/turn contract, Session Event Broker, fencing,
   cancellation scopes and leases. Voice loop adapter emits contract events
   without behavior change.
2. **P2 wiring**: use the single M2 core and the interfaces owned by M3/M4/M7/M8;
   Dialogue Orchestrator with direct strategy delegating to current
   `JarvisAgent`/pipeline; parity adapters only, no duplicate skeleton
   implementation. Old voice path and runtime both runnable; parity tests.
3. **P3 (Mission 11)**: routing policy and residency decisions applied per
   turn after measurement gates; fast-path tuning only with evidence/approval.
4. **P4 (Mission 12)**: memory/context layers, compression wiring, unified
   retrieval.
5. **P5 (Mission 13)**: action runtime depth, planning, verification from
   voice.
6. **P6 (Mission 14)**: supervision, stress/soak, concurrency hardening.

Explicit non-goals for this design: no code migration, no model/threshold/
offload change, no full-duplex audio claim, no native speech-to-speech
adoption, no cloud dependency, no changes to live configurations.

---

## 9. Open questions

1. **Partial STT and token events**: the M9b 15-event contract has final
   `TRANSCRIPT_READY` and `FIRST_TOKEN` only. Streaming partials and per-token
   deltas need schema extension (e.g. `TRANSCRIPT_PARTIAL`, `TOKEN_DELTA`) or
   an internal adapter channel; decide before P2 streaming work.
2. **Concurrency default**: should `max_inference_concurrency` remain 1 on the
   RTX 2050 after measurement, or allow 2 when a batch/offline job is not
   running? Needs measurement; default design value is 1.
3. **Stateless HTTP (A3 USER_APPROVED policy, 2026-12-18)**: requests without
   a supplied `session_id` use an ephemeral session through
   SessionRegistry/TurnRunner with no persistence by default; a valid supplied
   `session_id` attaches under authorization. Registered in
   `FINAL_ARCHITECTURE_DECISION_REGISTER.md` §5. Implementation authorization is
   NOT GRANTED; ephemeral cleanup/expiry and supplied-session authorization
   mechanics remain open.
4. **Dialogue strategy ownership**: where classification lives (fast-path
   predicates vs complexity estimator + Mission 11 classifier) and how a
   fast-lane decline is surfaced (`degraded`/disclosure fields).
5. **Context Broker tokenization**: exact token counting (model tokenizer vs
   estimate) and budget allocation between history, memory, tools, prompt.
6. **Compression**: wire `[compression]` behind the Context Broker or retire
   the config claim (roadmap P4-3).
7. **Actor runtime choice (B1 proposed final, pending owner sign-off)**: use
   asyncio tasks/timers/bounded queues for orchestration and an explicit bounded
   worker pool for synchronous calls; pass explicit `OperationContext`/turn
   context into workers instead of relying on `ContextVar` surviving threads.
8. **How voice summarises long answers**: spoken brevity contract vs
   full-text channel; policy needs product decision (design assumes a
   first-sentence/spoken-budget hint to the model with full text where the
   surface can show it).

---

## 10. Risks

- **Dual-path drift** during strangler migration: two brains answering
  differently; mitigate with parity tests, explicit flags, and one source of
  truth for session state.
- **Over-engineering latency**: actor/broker hops could add overhead on a
  resource-constrained laptop; keep hot path synchronous where safe and measure
  per-stage deltas against Mission 9a baseline.
- **Thread/GIL and blocking backends**: most engine/tool calls are sync; the
  runtime must rely on cooperative checks and orphan accounting rather than
  assuming threads can be killed.
- **Cancellation illusion** could leak stale audio/actions; fence checks at
  every side-effect boundary and fault-injection tests are mandatory.
- **Memory/context privacy**: new runtime telemetry/state must stay numeric;
  snapshot APIs must be reviewed for leakage.
- **Unsynchronized model residency**: without admission control, concurrent
  sessions can reload/evict models and cause 84 s cold outliers (2.0-63/67);
  admission is the safety mechanism, not a tuning guess.
- **Regressions in voice/wake**: `_run_turn(token)` signature, wake token FSM
  and Mission 9a telemetry names are frozen for existing tests; adapters must
  be additive.
- **Unresolved benchmark conflict**: Mission 6 4B GPU 3.4–3.9 tok/s vs Mission
  9a 4B GPU 33.80 tok/s; routing/residency must not choose placements until
  repeat measurement and approval.

---

## 11. Acceptance criteria (for later implementation)

- [ ] Voice, CLI, Server and Channel surfaces create sessions/turns through
      `SessionRegistry` and can run concurrently under one runtime; no surface
      calls the engine without admission and routing disclosure.
- [ ] A turn flows through streaming stages with M9b contract events, ordered
      per-session, validated, with no transcript/audio/prompt in events or
      telemetry.
- [ ] Cancellation/deadline propagation works from every surface to all seven
      stages; a superseded turn cannot play audio, send output, mutate context
      or execute a not-yet-started action; non-interruptible calls are fenced
      and accounted as orphans.
- [ ] Actions execute only through Action Runtime with existing gates and
      receipts; duplicate action prevention and verification read-back tests
      pass; voice cannot bypass confirmation.
- [ ] Memory retrieval on the request path is trust/status-filtered and token
      budgeted by Context Broker; async extraction remains off the critical
      path; no transcript persistence in telemetry.
- [ ] Model admission enforces configured concurrency; residency/keep-alive
      decisions are owned by one governor; `MEASURED_OFFLOAD` unchanged.
- [ ] Backpressure: bounded queues preserve terminal state under slow
      consumers; no producer blocks; runtime snapshot accurately reports state.
- [ ] Supervisor detection/recovery for actor failure, model failure, audio
      device failure, shutdown; graceful shutdown bounded with leases released.
- [ ] Existing speech/server/channel/session/tool/security tests pass
      unchanged; parity tests compare old vs new path under the flag; no
      threshold, STT model, offload or config change without approval.
- [ ] Runtime state is observable via privacy-safe snapshots; doc/test guards
      exist for this design.
