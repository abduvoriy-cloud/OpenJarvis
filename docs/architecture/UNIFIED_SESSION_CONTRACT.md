# Unified Session Contract

**Status: DESIGN COMPLETE — IMPLEMENTATION NOT STARTED.**

**Mission 17 status: A3 and A5 policies are USER_APPROVED (2026-12-18) in
`FINAL_ARCHITECTURE_DECISION_REGISTER.md` §5; implementation authorization is
NOT GRANTED and technical readiness is NOT ESTABLISHED. See
`MISSION_17_DECISION_FORMALIZATION_REPORT.md`.**

This document is an architecture and design deliverable. It describes the
contract that Voice, CLI, Server and Channels should share. No production code
or configuration has been changed for this mission, and nothing described here
is claimed to be implemented or operational.

Related documents:

- `docs/architecture/OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md` (Mission 8
  target architecture; recommendation: Unified Streaming Runtime).
- `docs/architecture/OPENJARVIS_IMPLEMENTATION_ROADMAP.md` (P0-P6 items,
  including P1 session contract and P6 event/session broker).
- `docs/architecture/OPENJARVIS_P0_BENCHMARK_REPORT.md` (Mission 9a evidence
  and numeric-only telemetry fields).
- `docs/architecture/speech.md` (voice state machine and backend inventory).
- `docs/architecture/channels.md`, `docs/architecture/security.md`.

---

## 1. Current-state findings

### 1.1 Inventory: there is no single session abstraction

The word "session" currently names at least seven independent constructs with
different owners, lifetimes, identifiers and persistence rules.

| # | Construct | Location | Identifier | Scope / lifetime | Persistence |
|---|---|---|---|---|---|
| 1 | Cross-channel `SessionStore` | `src/openjarvis/sessions/session.py` | `session_id = uuid4().hex[:16]` | Per `(channel, channel_user_id)` -> `user_id`; consolidates and decays | SQLite `sessions.db` (`sessions`, `session_messages`) |
| 2 | Channel bridge `SessionStore` | `src/openjarvis/server/session_store.py` | `(sender_id, channel_type)` composite key | Per sender+channel; bounded 20-turn history; pending `/more` response; notification prefs; `last_active_seq` | SQLite `channel_sessions`, `channel_sessions_meta` |
| 3 | Broken `/v1/sessions` API | `src/openjarvis/server/api_routes.py:608,622` | `session_id` path arg | HTTP read-only listing | Imports non-existent `openjarvis.sessions.store` |
| 4 | Voice `VoiceSessionManager` | `src/openjarvis/speech/_voice_session.py` | `SessionToken.value` (random, per arm) | One armed wake/listen/respond loop: `DISABLED/ARMED/CAPTURING/PROCESSING/SPEAKING/COOLDOWN/...`; turns tracked by `TurnTiming` | In-memory only; process runtime files via wake runtime |
| 5 | Wake runtime | `src/openjarvis/speech/_wake_runtime.py` | File lock `wake-session.lock` + `wake-session.json` keyed by PID | Process-level exclusive voice owner; heartbeat (1 s), stale after 6 s; pause/resume/stop control files | Files under runtime directory |
| 6 | CLI `VoiceSession` | `src/openjarvis/cli/_voice_chat.py` | Object per interactive chat process | Caches STT/TTS backends and synthesis lock for one terminal session | In-memory only |
| 7 | Telemetry `TelemetrySession` | `src/openjarvis/telemetry/session.py` | none | Background GPU/CPU sampler | Ring buffer, not a dialogue session |
| 8 | Orchestration run | `src/openjarvis/orchestration/coordinator.py`, `durable.py` | `run_id`, `step_id`, `task_id` | Workflow run/step execution and durable cancellation | Workflow/state store |
| 9 | `OperationContext` / `task_id` | `src/openjarvis/core/execution.py` | `new_task_id()` | Per tool execution chain (`ContextVar`) | Receipt ledger |

In addition, `JarvisSystem.session_store` (the canonical store) is wired into
`system/core.py:302` and `system/core.py:368` for channel-adapter turns,
`cli/serve.py:694` for scheduler-ingested turns, and `builder.py:774`; the
webhook `ChannelBridge` uses the **second** store
(`server/channel_bridge.py:28`); the CLI chat loop (`cli/chat_cmd.py`) keeps
history only in a local `List[Message]`; the server `/v1/chat/completions`
route (`server/routes.py:253`) has no session concept at all; and the voice
loop has its own token model.

### 1.2 Session ownership and lifecycle (current)

| Surface | Who creates the session | Who ends it | Session context stored where |
|---|---|---|---|
| Voice | `VoiceSessionManager.arm()` mints `SessionToken`; wake runtime owns process lock | `disarm()`, explicit stop word, Ctrl+C, `jarvis wake stop` | `ConversationWindow` + responder history in memory; runtime JSON status only |
| CLI chat | Process start (`chat_cmd.py`) creates local history and optional `VoiceSession` | `/quit`, `/exit`, process exit | Local `history` list; no store persistence |
| Server HTTP/WS | None; each request is stateless | After each request | Request messages only; memory retrieval is per-request |
| Channels (adapter) | `system/core.py:302` `session_store.get_or_create(...)` | Session expiry/decay in store | Canonical `SessionStore` (`sessions.db`) |
| Channels (webhook) | `channel_bridge.py:271` second store `get_or_create(sender_id, channel_type)` | `expire_sessions(max_age_hours=24)` | `channel_sessions` in a separate DB |
| Orchestration | `coordinator` creates durable run | Run completion/cancel | Durable state store |

Consequences:

- There is no authoritative answer to "what is the active session on this
  machine?" Voice has a token, the server has no session, CLI has a list, and
  channels have two incompatible stores.
- Voice lifetime is bounded by arming and the wake runtime lock, not by an
  explicit session record.
- Two stores can both claim to be "the" channel session for the same sender
  depending on whether the message arrived through an adapter or a webhook.

### 1.3 Turn IDs and correlation IDs (current)

- `VoiceSessionManager` has a per-session `SessionToken` and rejects stale
  tokens via `is_current()`/`_advance()`, which prevents a turn from a previous
  session from advancing the new session. There is **no turn identifier** and no
  per-turn sequence number. `TurnTiming` is a per-turn record
  (`speech/_voice_session.py:211`) but contains no correlated ID.
- `channels/turn.py` calls `run_channel_turn()` -> `operation_context(task_id=new_task_id())`,
  so tool calls within one channel turn share a task id, but that id is not
  returned to or recorded by the session, and the turn itself has no ID.
- `core/events.py` `Event` fields are `event_type`, `timestamp`, `data`, and a
  private attestation. There is no `session_id`, `turn_id`, `event_id` or
  `seq`. `EventType` contains only `SESSION_START`/`SESSION_END` for session
  lifecycle (and no turn events); neither is published by any production path
  found in this investigation (only the analytics bridge subscribes to
  `SESSION_END`).
- `AgentStreamBridge` subscribes to the global bus for every SSE request
  (`server/stream_bridge.py:109-112`) and pushes any matching event into its
  queue; it does not filter by request, run or session. Concurrent streams in
  one process can therefore cross-talk.
- Server WebSocket chat (`server/api_routes.py:778`) streams directly from
  `engine.stream`/`engine.generate`; no IDs are attached to chunks and
  disconnecting has nothing to cancel.

### 1.4 Event propagation (current)

- `EventBus` (`core/events.py:124`) calls subscribers synchronously in
  registration order in the publishing thread. One failing observer is logged
  and does not stop the publisher (`events.py:278-285`).
- It has no filtering, no correlation, no ordering field, no backpressure, no
  persistence and no async delivery.
- `AgentStreamBridge` bridges `EventBus` to an `asyncio.Queue` via
  `loop.call_soon_threadsafe` and runs the synchronous agent in
  `asyncio.to_thread` (`stream_bridge.py:171`). On cancellation it calls
  `agent_task.cancel()` (`stream_bridge.py:328`), which does not interrupt the
  worker thread.
- `VoiceSessionManager._emit(kind, message)` is an in-process stage observer,
  not the EventBus. The `AssistantLoop` emits string event kinds (`wake`,
  `interrupted`, `stop`, `session_end`, ...), and the CLI passes them to a
  privacy-safe numeric telemetry recorder (`speech/_voice_telemetry.py`).
- `analytics/bridge.py` maps analytics events onto the bus and listens for
  `SESSION_END`; no producer publishes it in source.

### 1.5 Cancellation behavior (current)

| Path | Mechanism | What actually stops | What does not stop |
|---|---|---|---|
| Voice turn | Control-channel pause/stop cancels capture; playback interruption via `_interrupted`/`Cancel` support in voice pipeline | Capture loop, chunk synthesis before starting, playback where TTS supports stop | In-flight synchronous LLM/TTS calls; "stop" during a blocking LLM call cannot abort the call (also registry 2.0-71) |
| Voice session | `disarm()`, `abandon()`, `_TurnCancelled`, token invalidation | State transitions and capture | A blocking backend already executing in the loop thread |
| Channel turn | Synchronous `run_channel_turn`; `ChannelTurnError` on failure | Nothing mid-flight; no cancel entry point | Tool/LLM work in progress |
| Orchestration | Durable `cancel_run` sets `RUN_CANCELLED`; `is_cancelled()` checked between steps/states | Future steps and post-step transitions | In-flight `ThreadPoolExecutor` step work (`coordinator.py:1717`) |
| Server SSE | `agent_task.cancel()` | The asyncio wrapper/queue consumer | The `to_thread` worker still computing |
| Server WebSocket | None | Nothing; client disconnect is caught and logged | The sync generator/stream in `_iterate_sync_stream` is closed on cancellation, but the upstream model call may continue |
| Managed agent stream | `_stream_managed_agent` async generator with `finally` blocks | Stream closure on disconnect (best effort) | Underlying engine/socket work depending on backend |

### 1.6 Deadlines and timeouts (current)

- Voice capture has its own `startup-timeout`/`max-duration` silence policy
  (`speech/_silence.py`, `_conversation.py`) and the wake runtime has stale
  heartbeats (6 s); there is no end-to-end turn deadline.
- Tool calls have per-tool timeouts and `TOOL_TIMEOUT` events; orchestration
  steps have `CATEGORY_TIMEOUT`, step timeouts and timeout fallback
  (`coordinator.py:1125-1190, 1832-1901`).
- Server requests have no turn deadline or queue limit; `_iterate_sync_stream`
  awaits a worker item per chunk with no total budget.
- `AgentStreamBridge` has an SSE timeout on nothing; managed-agent progress
  wait uses `timeout=600` (`agent_manager_routes.py:1268`).
- Voice has no wall-clock wrapper around the whole turn (`2.0-71`).

### 1.7 Concurrency and resource ownership (current)

- **Microphone**: Voice acquires the microphone process-locally in the wake
  listener and publishes ownership through `wake-session.lock` +
  `wake-session.json`; `WakeSessionExists` rejects a second live wake process.
  CLI voice mode (`cli/chat_cmd.py` + `_voice_chat.py`) opens the microphone
  through `record_voice` with **no wake runtime lock**, so a CLI chat voice
  session and a `jarvis wake` session can both open capture devices. The
  server speech transcribe route accepts uploaded audio, not the microphone,
  but any future server-side capture has no lease.
- **Speaker**: TTS playback has an in-process half-duplex interlock inside the
  voice loop (`_barge_in`/interlock state) and a `_synthesis_lock` in CLI
  `VoiceSession`; no process-level or cross-session speaker lease.
- **Model inference**: `OllamaClient`/engine calls are made directly from
  voice responder, server routes, channel bridge and orchestration with no
  shared admission control. On a 4 GB RTX 2050, concurrent model loads and
  generation can contend for VRAM and evict each other.
- **Session locks**: `VoiceSessionManager._lock` is an `RLock` guarding state
  reads/transitions. `server/session_store.py` serializes DB access with a
  per-instance `_db_lock`. `AgentStreamBridge` has no lock and no filtering.
  Coordinator runs steps on a `ThreadPoolExecutor(max_workers=limit)`
  (`coordinator.py:1717`), losing `ContextVar` propagation
  (`coordinator.py:1655` notes this).
- **Concurrent limits**: channel bridge handles turns synchronously on the
  inbound callback thread; server accepts unbounded concurrent requests; voice
  allows one turn at a time per armed token; no global session/turn limit.

### 1.8 Recovery after partial failures (current)

- Voice: a failed turn moves the manager to `ERROR` and does not kill the
  session; only an explicit `arm()` leaves `ERROR`
  (`_voice_session.py:502-514, 633-652`). `AssistantLoop` restores state after
  transient failures with the same token. Playback partial failure is reported
  via a `TurnTiming` playback result.
- Channels: `run_channel_turn` catches/wraps failures in `ChannelTurnError`;
  adapter path replies with `channel_failure_reply`; failed exchanges are not
  written to long-term memory (`system/core.py:354-362`), but the session
  store may still hold the user message depending on error ordering.
- Orchestration: durable run/step state with checkpoint/restore, `STEP_CANCELLED`,
  blocked/dependency handling, resume refuses cancelled runs
  (`coordinator.py:3207,3238`).
- Server: a stream failure emits an error frame; there is no turn record of
  what was partially executed, and `_record_completed_exchange` may or may not
  run depending on where the generator failed.
- Session stores: canonical store consolidates extractively at threshold and
  decays by `max_age_hours`; second store expires pending responses and rows
  after 24 h.

### 1.9 Cleanup and resource ownership (current)

- `JarvisSystem.close()` closes store, engine, memory, trace, telemetry,
  scheduler, channel bridge, manager, MCP clients (`system/core.py:390-426`).
- Voice wake runtime joins its heartbeat thread in `finish()` and releases
  the lock only if it owns the PID (`_wake_runtime.py:500-535`).
- Voice session manager has no explicit shutdown for backends; CLI
  `VoiceSession` caches loaded STT/TTS for process lifetime with no unload
  hook.
- `AgentStreamBridge` unsubscribes from the bus in `finally`
  (`stream_bridge.py:331`) but cannot stop the worker thread.
- Orphaned worker work after cancellation has no owner and no reaper.

### 1.10 Duplicated logic, conflicting contracts and architectural gaps

**Defects confirmed in current source (evidence, not fixed):**

1. **Broken `/v1/sessions` routes** — `server/api_routes.py:608,622` import
   `openjarvis.sessions.store`, which does not exist (only
   `sessions/session.py`, `sessions/compression.py`, `sessions/__init__.py`).
   Both routes always hit their `except` and return an error payload instead of
   sessions. The route contract implies a `SessionStore.recent()`/`get()`
   shape that the canonical store does not have.
2. **Two incompatible `SessionStore` classes** both named `SessionStore`
   (`openjarvis.sessions.session.SessionStore` vs
   `openjarvis.server.session_store.SessionStore`). Different keys, schemas,
   expiry semantics and APIs (`get_or_create(channel,...)` vs
   `get_or_create(sender_id, channel_type)`). A sender can have two different
   histories on two delivery paths.
3. **EventBus carries no correlation** — no `session_id`/`turn_id`/`event_id`/
   sequence; `SESSION_START`/`SESSION_END` are never published by production
   paths; the 15 session events in this mission do not exist as contract types.
4. **Global EventBus subscription in `AgentStreamBridge`** — every streaming
   request receives every matching `EventBus` event in the process; concurrent
   sessions can see each other's inference/tool events. No request filter.
5. **Uninterruptible execution paths** — `asyncio.to_thread` agent run in
   `stream_bridge.py`, `ThreadPoolExecutor` steps in `coordinator.py`,
   synchronous channel turns, and blocking engine calls in
   `VoiceSessionManager.run_turn` cannot be aborted; cancellation only stops
   wrappers and future steps (`2.0-71`).
6. **No turn identity or fencing for server/CLI/channels** — a superseded
   server stream or channel turn has no generation to fence late results; only
   voice has a `SessionToken` fence.
7. **No shared audio-device lease** — CLI voice chat does not consult the wake
   runtime lock; a second surface can compete for the exclusive microphone /
   speaker while a wake session is live.
8. **No inference admission control** — concurrent surfaces can issue model
   calls simultaneously with no queue/owner, risking VRAM contention/eviction
   on the target hardware.
9. **`ContextVar` correlation lost across thread pools** —
   `OperationContext` does not propagate into coordinator worker threads
   (acknowledged in `coordinator.py:1655`), so tool receipts can lose their
   parent task id.
10. **CLI chat has no session record** — history exists only in a local list;
    `/clear` resets it; nothing correlates it to the canonical store or
    `SESSION_*` events.

**Conflicts with existing architecture:**

| Existing behavior | Conflict with unified contract | Resolution direction (design) |
|---|---|---|
| Synchronous EventBus used for streaming telemetry | Session events need filtering, ordering and bounded delivery | Keep EventBus as best-effort telemetry only; add a session event broker with correlation and per-session sequence (P6-4) |
| Two channel `SessionStore`s | One session identity across adapter and webhook | Canonical store becomes the dialogue-session source; second store becomes a thin channel-delivery adapter keyed by canonical `session_id` |
| Voice token-only fence | Other surfaces have no turn fence | Generalized `(session_id, turn_seq, turn_id)` + generation fence; voice token becomes an alias for session generation |
| Synchronous handler/worker execution | True cancellation and deadlines | Cooperative cancellation tokens checked at stage boundaries + orphan rules for non-interruptible calls |
| Per-process wake lock only | Server/CLI/session registry need ownership views | Process-level exclusive lease for exclusive devices, surfaced in a shared ownership record |
| Existing tests patch `_run_turn(token)` with the old signature | New parameters must not break current loop tests | Additive fields on the manager/loop, turn context passed via attributes or optional keyword-only args |

---

## 2. Target session architecture

### 2.1 Model

A **session** is an ordered sequence of turns within one surface scope. A
**turn** is one user/system request and all work performed to satisfy it.

```text
Session (session_id, surface, owner_scope, generation, context)
  |-- turn_seq 1: Turn (turn_id, status, deadline, cancellation scope)
  |     |-- stage: capture/input -> transcript -> memory -> inference -> actions -> output
  |-- turn_seq 2: Turn ...
  |-- session context (bounded, surface-scoped, isolation boundary)
  `-- resource leases (audio, inference permit, store handles)
```

Identifiers:

| Identifier | Format | Sensitivity | Lifetime | Purpose |
|---|---|---|---|---|
| `session_id` | `sess_` + 128-bit random hex | Opaque, no PII | Session lifetime | Session isolation key |
| `turn_id` | `turn_` + 128-bit random hex | Opaque, no PII | Turn lifetime | Turn identity and correlation |
| `turn_seq` | Monotonic integer per session starting at 1 | Non-sensitive | Session lifetime | Ordering and stale-turn fencing |
| `event_id` | `evt_` + 128-bit random hex | Opaque | Event lifetime | Idempotency/dedup |
| `request_id` | Opaque caller id (server/HTTP) | Opaque | Request | External correlation |
| `task_id` | Existing `new_task_id()` | Opaque | Tool chain | Join to `OperationReceipt` |
| `parent_turn_id` | `turn_id` or empty | Opaque | Child work | Tool/action/step correlation |

Rules:

- IDs are generated with a CSPRNG and never derived from user text, emails,
  phone numbers, channel IDs, file paths or transcript content.
- Logs and telemetry may carry IDs only as opaque correlation tags; they never
  replace a redaction boundary for content.

### 2.2 Session lifecycle states

```text
                  +-------------+
                  |  CREATED    |
                  +------+------+
                         | start (bind surface, acquire context)
                         v
                  +-------------+
                  |   ACTIVE    |<-------------+
                  +------+------+              |
             idle/limit |                     | resume
                         v                     |
                  +-------------+              |
                  |   IDLE      |--------------+
                  +------+------+
                         | close / timeout / canceled
                         v
                  +-------------+
                  |   CLOSING   |  (no new turns; drain/cancel active)
                  +------+------+
                         | resources released
                         v
                  +-------------+
                  |   CLOSED    |
                  +-------------+
```

- `CANCELLED` is a terminal reason recorded on a session that closes by
  explicit cancellation, not a state that skips cleanup.
- A session in `CLOSING` rejects new turns with `SESSION_CLOSING`.
- Multiple independent sessions may exist concurrently in one process when
  they do not conflict on exclusive resources (e.g., two HTTP sessions, a
  channel session per sender, a CLI session and a server session). Exclusive
  surfaces (microphone, speaker, wake runtime) are governed by leases
  (Section 5).

### 2.3 Turn lifecycle states

```text
 QUEUED -> RUNNING -> { COMPLETED | FAILED | CANCELLED | TIMED_OUT }
```

A turn records `turn_id`, `turn_seq`, `session_id`, `surface`, `state`,
`cancel_reason`, `deadline_at`, `started_at`, `ended_at`, `task_id`, and
references to at most one awake `ACTION_*` set per action id. A turn in a
terminal state never transitions again; late results from that turn are
dropped by the fence (Section 4.4).

Turn state is local to the session runtime and may be journaled for recovery
(Section 7). Only the session runtime mutates `turn_seq`/`state`; producers
only publish events.

### 2.4 Session-scoped context vs turn-scoped execution

| Layer | Scope | Contents | Notes |
|---|---|---|---|
| Session context | Session | Bounded dialogue history, surface preference, permission/approval posture, session isolation key, channel destination, memory scope/project | Survives turns within session; cleared/closed with session; never shared across sessions |
| Turn context | Turn | Input transcript/message, fenced untrusted payload, memory-retrieval slice, model/route choice, deadline, cancellation token, action intents, pending confirmation | Discarded at turn end; never leaks into the next turn except via explicit session context append |
| Action context | Turn/step | `OperationContext(task_id)` + parent turn; tool receipts | Parent `task_id` propagates into worker threads explicitly |
| Execution scope | Turn/step | Engine call, tool call, stream | Checks cancellation token and deadline at stage boundaries |

Context rules:

- A turn reads a snapshot of session context at start and appends to session
  context only at completion, under the session lock. This prevents partial
  turns from corrupting history.
- Cancelled/failed turns append nothing to session dialogue history unless an
  explicit partial-result policy says so (default: append only the user input
  on successful input acceptance if the surface requires transcript retention;
  design default for channels: record exchange only on success, matching
  current memory rule).
- Session context is the only shared state between turns; there are no
  module-level globals or cross-session caches for dialogue data.
- Mission 16 ownership arbitration (master plan §3.1): `SessionHandle` owns the
  session context snapshot; `TurnRunner` owns turn input, deadline, cancellation
  and action intents and never assembles prompts; Context Broker owns
  model-facing assembly, ordering, token allocation, truncation digest and
  untrusted fencing; Memory Engine owns retrieval/ranking and returns a
  provenance-tagged slice.

### 2.5 Components

```text
Surface adapters            Session runtime                    Infrastructure
----------------            ---------------                    --------------
Voice loop       ---->  SessionRegistry (in-process)  ---->  SessionStore (canonical)
CLI chat         ---->  SessionHandle                  ---->  Channel delivery adapter
HTTP/SSE         ---->  TurnRunner + CancellationScope  ---->  Event broker (telemetry + session events)
WebSocket        ---->  ResourceLeaseManager            ---->  Engine admission queue
Channel adapter  ---->  SessionEventBroker              ---->  Wake runtime lock (process lease)
```

- **SessionRegistry**: one per process; maps `session_id` -> `SessionHandle`;
  enforces limits; owns lifecycle. Public operations:
  `create(surface, scope_key, context)`, `get`, `list`, `close`,
  `close_all(reason)`, `open_turn(session_id, ...)`.
- **SessionHandle**: serializes turn admission and context mutation; guards
  monotonic `turn_seq` and session generation; rejects operations from closed
  sessions or stale generations.
- **TurnRunner**: executes one turn as stages; checks cancellation/deadline;
  publishes events; journals state; owns cleanup of turn resources in
  `finally`.
- **CancellationScope**: hierarchical cancellation (session -> turn -> stage)
  with a reason enum and deadline.
- **ResourceLeaseManager**: exclusive device leases (mic/speaker) and
  inference permits with queue/limit policies.
- **SessionEventBroker**: validates envelopes and delivers session events to
  subscribers using bounded queues and per-session ordering; different from
  the legacy `EventBus`.
- **Canonical `SessionStore`**: `sessions/session.py` is authoritative;
  `server/session_store.py` is a channel adapter/projection keyed by canonical
  `session_id`. Migration mapping, conflict rule, backup and rollback are in
  the master plan §4.1.

### 2.6 Authority model

| Surface | Creates session | Opens turns | Ends turn | Ends session |
|---|---|---|---|---|
| Voice | On explicit arm (token maps to session) | On confirmed wake | On completion/failure/interruption | Stop word / disarm / shutdown |
| CLI chat | Process start or first message | Each user input | Reply complete or Ctrl+C | `/quit`, `/exit`, shutdown |
| Server HTTP/SSE | First request with a client-provided or server-minted `session_id` (optional) | Each request | Stream completion, client disconnect, deadline | Explicit DELETE/close or expiry |
| WebSocket | Connection accept (one session per socket) | Each `message` frame | Response completion, new message (supersedes old turn), disconnect | Disconnect |
| Channels | Adapter mapping `(channel, channel_user_id)` -> session; webhook by `(sender_id, channel_type)` if no mapping | Each inbound message | Reply/notification completion | Expiry/idle timeout |

Turn replacement rule: a new turn for the same session increments `turn_seq`
and immediately cancels any active previous turn (`active_turn_id` changes).
Surfaces that require queueing (channel messages arriving while busy) either
queue in a bounded per-session queue or supersede per surface policy; the
default for voice and WebSocket is supersede; the default for channels is
serialize with a bounded queue (one active + bounded pending).

---

## 3. Event schema

### 3.1 Envelope

Every session event is transported as an envelope. Legacy `EventBus` has no
envelope; new session events use this shape and may be mirrored to legacy
`EventBus` only as a best-effort telemetry projection.

| Field | Type | Required | Description |
|---|---|---|---|
| `event_id` | string | yes | Unique; used for dedup/audit join |
| `event_type` | enum (15 below) | yes | One of the contract events |
| `schema_version` | int | yes | Starts at 1 |
| `occurred_at` | float (monotonic-derived wall clock) | yes | Producer clock |
| `session_id` | string | yes | Owning session |
| `turn_id` | string | conditional | Required for all turn-scoped events (`WAKE_DETECTED` through `TURN_FAILED`); omitted/empty for event types that are session-scoped only where allowed below |
| `turn_seq` | int | conditional | Required with `turn_id` |
| `seq` | int | yes | Strictly increasing per session (broker-assigned at delivery; producer may leave 0) |
| `producer` | string | yes | Component id (`voice.loop`, `server.ws`, `channel.bridge`, `cli.chat`, `runtime`) |
| `cancel_reason` | string enum | event-specific | See cancellation reasons |
| `payload` | object | yes | Type-specific; may be empty |
| `privacy_class` | enum `public\|internal\|sensitive` | yes | `sensitive` payloads are never persisted to telemetry |

Envelope invariants:

- `event_type` must be one of the 15 known values; unknown types are rejected
  by the broker with a validation error event/metric, never forwarded.
- `payload` is a JSON-like mapping with a declared per-event schema; unknown
  keys are rejected in strict mode (or stripped into an `extensions` field if
  explicitly allowed; default reject).
- Every payload is size-bounded (design limit: 64 KiB per event; base64 audio
  is never allowed in an event — only BCP-47 language, audio length, or a
  handle to a non-event storage location). Reject oversize payloads.
- Ordering: broker assigns per-session `seq` under the session lock. Consumers
  must drop events whose `turn_seq` is older than the session's current
  `turn_seq` for display/state purposes, and must never use an event from a
  superseded turn to mutate session state or deliver output to a device.
- Delivery semantics: at-most-once for latency-sensitive UI/audio events
  (no replay), at-least-once acceptable only for terminal journal events
  (`TURN_COMPLETED`, `TURN_FAILED`, `SESSION_ENDED`) if durable audit is
  enabled; consumers dedup by `event_id`.
- Producer failure: a producer that cannot publish must still complete its
  state transition; events are observability/control signals, not state.

### 3.2 The 15 events

Legend: payload fields are illustrative contract names. "Required" fields
must be present (non-empty unless marked nullable); optional are omitted when
unknown. Every event also carries the envelope fields above; the table lists
only the `payload` fields.

| Event | Producer | Consumers | Required payload | Optional payload | Ordering guarantees | Cancellation behavior | Error behavior | Privacy restrictions |
|---|---|---|---|---|---|---|---|---|
| `SESSION_STARTED` | `SessionRegistry` (any surface) | Session event broker, telemetry projection, UI, resource manager | `surface` (enum voice/cli/server/ws/channel), `scope_key_hash` (opaque hash) | `client_version`, `device_label_class`, `resumed_from` (session id) | First event for session; `seq` 1; precedes all other events for session | If start fails validation, no session exists and no event is emitted | Emit only after session handle is created; failure raises to caller, no partial session | No user identifiers in clear (scope hash only); no transcript/audio |
| `WAKE_DETECTED` | Voice loop / wake detector | Voice loop, session broker, UI, telemetry | `score` (number), `detector` (enum), `latency_ms` optional-coerced number | `frame_index`, `model_id` | Only for voice; after `SESSION_STARTED`, before confirmation/speech events of that wake; may occur multiple times per session | A wake superseded by disarm/stop is dropped (no further turn); no event after cancel fence accepted | Detection backend failure emits `TURN_FAILED`/stage error via voice error path, not this event | Numeric score only; no raw audio; no wake-word transcript content |
| `SPEECH_STARTED` | Audio capture stage (voice/video input) | Turn runner, UI, metrics | `capture_started_at`, `sample_rate_hz`, `channels` | `device_class`, `vad_active` | After `WAKE_DETECTED`/turn start and before `SPEECH_ENDED` for the same turn; one active capture per turn | On cancellation during capture, capture stops; emit `SPEECH_ENDED` only if it actually started, else omitted | Capture failure -> turn fails; emit `TURN_FAILED` with `stage=capture`; no audio data in event | No audio bytes; device class not serial number; no environment audio |
| `SPEECH_ENDED` | Audio capture/silence stage | STT stage, turn runner, metrics | `reason` (`silence`, `max_duration`, `barge_in`, `canceled`, `error`), `duration_ms` | `speech_onset_ms`, `speech_end_ms`, `trailing_silence_ms` | After matching `SPEECH_STARTED`; before `TRANSCRIPT_READY`; exactly once per started capture | Emitted on cancellation with `reason=canceled` if capture stops normally; no further STT for that turn unless policy keeps partial audio (default discard) | Reason `error` followed by `TURN_FAILED`; never blocks turn cleanup | Numeric durations only |
| `TRANSCRIPT_READY` | STT stage | Turn runner, LLM/memory stages, UI | `text_length` (int), `language` (BCP-47), `is_final` (bool), `stt_backend` | `confidence` (number), `segment_count`, `latency_ms` | After `SPEECH_ENDED`; before `THINKING_STARTED`; once per final transcript (partials not contract events) | If turn cancelled before STT completes, discard transcript and emit none; late transcript dropped by fence | STT failure -> `TURN_FAILED` with `stage=stt`; empty transcript handled by turn policy (no event or `TURN_FAILED` reason `empty_transcript` per producer) | **Sensitive**: transcript text itself is never placed in event payload or telemetry; text remains in turn memory / session store boundary; events carry only length, language, confidence, backend |
| `THINKING_STARTED` | Turn runner before LLM planning/inference | UI, telemetry, metrics | `model_id`, `route_class`, `turn_deadline_ms` | `prompt_token_count`, `tool_plan_count`, `context_token_estimate` | After `TRANSCRIPT_READY`/input accepted; before `FIRST_TOKEN`; once per turn unless retried (retry emits another only with same turn id and reason) | Cancellation before inference removes queued work; cancellation during emits no further LLM events beyond terminal failure | If planning/routing fails before inference -> `TURN_FAILED` stage `planning`; no `FIRST_TOKEN` | No prompt text; token counts only; model id is not secret but keep internal |
| `FIRST_TOKEN` | LLM/inference stream | Turn runner, TTS/streaming UI, latency metrics | `latency_ms` (from turn/inference start), `token_index=1` (int) | `provider_class`, `model_id`, `finish_reason_hint` | After `THINKING_STARTED`; before `TTS_STARTED`/further token events; at most once per inference attempt | If canceled before first token, no `FIRST_TOKEN`; late token from orphaned backend dropped | Inference failure before token -> `TURN_FAILED` stage `inference`; timeout -> `TIMEOUT` path | Token content never in event; numeric latency only |
| `TTS_STARTED` | TTS stage | Playback stage, UI, metrics | `backend`, `voice_class` (not raw voice id if sensitive), `text_length` | `first_chunk_ms` (emitted as estimate when known), `language`, `chunk_count` | After `FIRST_TOKEN` (or directly after input for non-LLM prompt), before `AUDIO_STARTED`; once per turn (or per chunk group if streaming, then only first carries `TTS_STARTED`) | If cancelled before synthesis, skip; if in-flight backend finishes, mark orphaned and suppress `AUDIO_STARTED`/playback for it | TTS failure -> `TURN_FAILED` stage `tts` or degraded text-only only if surface policy allows (then `TURN_COMPLETED` with `degraded=true` optional) | No synthesized text or audio; backend name and lengths only |
| `AUDIO_STARTED` | Playback stage | Session broker, UI, barge-in monitor, metrics | `output_device_class`, `estimated_duration_ms` | `sample_rate_hz`, `player_start_ms` | After `TTS_STARTED`; before `TURN_COMPLETED`; one active playback per session/turn | Cancellation or barge-in stops playback; if playback already began, emit `INTERRUPTED` with reason; no further chunks played | Playback failure -> `TURN_FAILED` stage `playback` (or `INTERRUPTED` then terminal failure per policy) | No audio; device identifiers only as class |
| `INTERRUPTED` | Voice loop / playback interlock / cancellation coordinator | Turn runner, TTS/playback stage, UI, metrics | `reason` (`barge_in`, `user_stop`, `new_turn`, `session_cancel`, `shutdown`, `deadline`), `stage` (enum playback/capture/inference/tool/stt/tts/memory) | `transcript_length`, `interrupt_latency_ms` | Optional non-terminal event emitted at the moment a running turn's output/input is being interrupted and before the terminal event (`TURN_FAILED` or next turn start); no `TURN_COMPLETED` after it for that turn; no `TURN_CANCELLED` in schema version 1 | Propagates cancellation scope downward; producer must ensure no further audio frames are played from the interrupted turn | If interruption mechanism cannot stop a non-interruptible backend immediately, emit `INTERRUPTED` immediately with `stage` and rely on orphan suppression; terminal event after cleanup boundary | Never include interrupting transcript text; length only; no audio |
| `ACTION_REQUESTED` | Tool/action stage (turn runner or agent) | Policy/approval layer, tool executor, UI, audit | `action_id`, `tool_name`, `operation_type`, `task_id`, `requires_confirmation` (bool) | `input_refs` (safe identifiers only), `deadline_ms`, `parent_action_id` | After `THINKING_STARTED` (or input acceptance for direct tool turns); each request precedes its `ACTION_COMPLETED`/failure; deterministic order by action sequence | Cancelling during confirmation/queue prevents execution if not yet started; if execution started, token checked before effect where tool supports it; orphan rule otherwise | Tool denial/timeout/error emits `ACTION_COMPLETED` with `status=denied|timeout|failed` or `TURN_FAILED` depending on policy; never emit completion without requested | **Sensitive**: no raw arguments/file contents; only `_safe_ref` identifiers (`path`, `url`, `query`, `command` kind) per `core/execution.py` rules; no secrets |
| `ACTION_COMPLETED` | Tool/action stage / executor | Turn runner, UI/audit, memory/episode writer | `action_id`, `task_id`, `status` (`succeeded`, `failed`, `denied`, `timeout`, `canceled`), `execution_status`, `verification_status` | `output_refs` (safe identifiers), `duration_ms`, `receipt_id`, `error_category` | After matching `ACTION_REQUESTED`; before `TURN_COMPLETED`/`TURN_FAILED`; one per request (idempotent on action_id) | A cancelled action reports `canceled` if executor observed cancel; if backend continues as orphan, its late result is not emitted under a stale turn_seq and is logged as orphan metric only | Error details are category/code, not raw exception payload with secrets; verification status is deny-by-default per execution receipt | No tool output content; only refs/hashes/counts; no prompt |
| `TURN_COMPLETED` | Turn runner | Session handle (append context), broker, UI, telemetry, channel delivery | `status=completed`, `duration_ms`, `output_length`, `turn_seq` | `first_token_ms`, `first_audio_ms`, `action_count`, `degraded`, `trace_id` | Terminal event for turn; after all response/audio/action terminal events; strictly before next turn's first event or `SESSION_ENDED` for session; no events for that turn after it | Never emitted for a cancelled/timed-out turn; if cancellation arrived before commit, emit `TURN_FAILED(reason=canceled)` instead | If delivery to channel fails after turn completion, the turn is already completed locally; delivery failure is a separate adapter retry/notification path and must not rewrite the turn terminal state or emit `TURN_FAILED` | No transcript, prompt, completion text; lengths/timings/ids only |
| `TURN_FAILED` | Turn runner | Session handle, broker, UI, telemetry, channel delivery | `stage` (enum input/capture/stt/planning/inference/tts/playback/memory/action/delivery), `reason` (closed enum: `canceled`, `deadline_exceeded`, `shutdown`, `process_lost`, `empty_transcript`), `error_category`, `duration_ms` | `retryable` (bool), `turn_seq`, `degraded`, `trace_id` | Terminal event for turn; mutually exclusive with `TURN_COMPLETED`; after `INTERRUPTED` if interrupted; before next turn/`SESSION_ENDED` | Sole terminal for cancellation/timeout/shutdown/process loss; `stage` identifies where it stopped; no dedicated `TURN_CANCELLED` in schema version 1 | Must not swallow original category; emits exactly once; cleanup must run even if error handler fails | No raw exception text if it could contain prompts/secrets; category/code only; no transcript/audio |
| `SESSION_ENDED` | Session handle / registry | Broker, telemetry projection, lease manager, UI, wake runtime status | `reason` (`user_exit`, `stop_command`, `idle_timeout`, `session_cancel`, `shutdown`, `error`), `duration_ms`, `turn_count` | `last_turn_seq`, `cleanup_complete` (bool), `session_kind` | Last event for session; `seq` greater than all prior session events; all active turns terminal (or cancelled and terminal event emitted before/at close) before emitting | On session cancel/shutdown, active turns are cancelled first; `SESSION_ENDED` is emitted after lease release decisions begin and after turn terminals; no events after it for that session id | If cleanup fails, emit `SESSION_ENDED` with `cleanup_complete=false` and record category; lease manager must reclaim; never leave session active | No identifiers/user content; counts/reasons only |

Notes on `TURN_FAILED` vs cancellation (C-02 remediated in Mission 16): this
contract treats cancellation, deadline expiry, shutdown and process loss as
terminal failures of a turn for the single terminal alphabet
`{TURN_COMPLETED, TURN_FAILED}` on the existing 15-event list. Schema version 1
uses `TURN_FAILED.reason` in the closed enum `{canceled, deadline_exceeded,
shutdown, process_lost, empty_transcript}` and `stage` for where it stopped; a
directed `TURN_CANCELLED` is deferred to a later versioned schema revision and
must never be emitted as an unversioned alias. `INTERRUPTED` is optional and
non-terminal. Decision A1 is technically resolved and pending owner sign-off in
Mission 16; it is not user-approved.

### 3.3 Ordering guarantees (summary)

Per session, the broker delivers events in increasing `seq`. Per turn:

```text
(session-scoped) SESSION_STARTED
  WAKE_DETECTED?  (voice only)
  SPEECH_STARTED? -> SPEECH_ENDED? -> TRANSCRIPT_READY?   (speech surfaces)
  THINKING_STARTED -> FIRST_TOKEN? -> TTS_STARTED? -> AUDIO_STARTED?
  ACTION_REQUESTED* -> (ACTION_COMPLETED* interleaved per action)
  INTERRUPTED?  (only if interrupted)
  TURN_COMPLETED | TURN_FAILED   (exactly one terminal)
SESSION_ENDED
```

Optional stages are omitted when the surface does not have them (e.g. CLI
typed input has no `SPEECH_*`; a non-voice turn has no `TTS_*`). Interleaving
of multiple actions is allowed; per-action `REQUESTED` precedes `COMPLETED`.
No event from a lower `turn_seq` may be delivered after an event from a higher
`turn_seq` within the same session; the broker drops late events and counts
them.

### 3.4 Event validation

- Validate envelope on publish and on consume: known type/schema version,
  required IDs, ID format/prefix, enum values, numeric ranges, payload size,
  allowed payload keys.
- Reject events with `turn_id` missing when turn-scoped; reject events for a
  `session_id` not in `ACTIVE`/`CLOSING` when the event is not `SESSION_ENDED`.
- Consumers treat payloads as untrusted data: never execute, interpolate into
  shell/SQL/prompts without the existing fencing rules, and never log raw
  payload for `privacy_class=sensitive`.
- Validation failure: drop event, increment a numeric counter, optionally emit
  a security/telemetry signal with event type and reason only (no payload).

### 3.5 Relationship to existing `EventBus`

- Keep `core/events.py` `EventBus` for existing best-effort telemetry and its
  existing tests. Do not overload it with guaranteed ordering or contract
  authority.
- Session contract events are published through the session event broker, not
  `EventBus`.
- `EventBus` mirror allowlist (C-08 remediated in Mission 16): the mirror is
  observational, non-blocking (bounded drop queue) and may forward only
  `event_type` (enum), `schema_version` (int), `seq` (int), `turn_seq` (int),
  `occurred_at_ms` (int), `privacy_class` (`public` or `internal` only),
  `producer` (enum), `session_id_hash`/`turn_id_hash` (opaque hashes), `stage`,
  `reason`, `status`, `error_category` (enums), and explicitly enumerated
  numeric counters/durations. It never forwards free-form strings, transcript,
  audio, prompts, facts, tool arguments/outputs, secrets, or `sensitive`
  payloads; slow subscribers cannot block or delay the turn.
- `EventType.SESSION_START`/`SESSION_END` become deprecated/legacy aliases for
  the two session-scoped contract events in the mirror; no production code
  currently publishes them, so migration can remove assumptions safely.

---

## 4. Cancellation and deadline design

### 4.1 Cancellation scopes

| Scope | Initiator | Reason enum | Effect | Terminal event |
|---|---|---|---|---|
| User interruption | User barge-in / stop word / "stop talking" / UI stop | `barge_in`, `user_stop` | Cancels current turn's output/input work where interruptible; conversation may continue; on stop word session may end | `INTERRUPTED` then `TURN_FAILED(reason=canceled)`; `SESSION_ENDED(reason=stop_command)` if stop |
| Turn cancellation | Surface policy (new turn supersedes old, explicit cancel API, client disconnect) | `superseded`, `client_disconnect`, `turn_cancel` | Cancels exactly one turn; session stays active; old turn fenced | `INTERRUPTED(stage=...)` if partial output, then `TURN_FAILED(reason=canceled)` |
| Session cancellation | Explicit session close/cancel, idle expiry | `session_cancel`, `idle_timeout` | Cancels all active turns, stops admitting turns, releases session resources | `TURN_FAILED` for active turns then `SESSION_ENDED(reason=...)` |
| System shutdown | Process signal, CLI exit, server shutdown | `shutdown` | Graceful: stop admitting, cancel active per deadline budget, wait bounded drain, force close | `SESSION_ENDED(reason=shutdown, cleanup_complete=...)` for every session; process exits |

Precedence: shutdown > session cancel > turn cancel > user interruption if
multiple arrive. A cancellation scope has `(reason, requested_at, deadline)`;
once set it is immutable. A parent cancellation propagates to all children
(scopes are hierarchical: session -> turn -> stage).

### 4.2 Propagation across stages

| Stage | Cancel hook | Deadline handling | Non-interruptible fallback |
|---|---|---|---|
| Audio capture | Capture loop polls `cancel_event` and closes/aborts stream; wake runtime pause/stop injected into capture as today | `capture_max_duration`, plus overall turn deadline | Blocking device read: close device from another thread if supported; otherwise stop at next frame boundary and mark orphan input; never emit transcript |
| STT | Check token before call; pass cancel/abort if backend supports; discard result if token invalid after | Per-stage budget; on expiry kill/cancel request where possible; else drop result | Local STT may run to completion; orphan result discarded by `turn_id`/generation fence; no session mutation |
| LLM inference | Check token before request; stream: stop iterating and close the stream/socket; non-streaming: set HTTP client timeout from deadline; abort connection if supported | Deadline propagated into request timeout (bounded) and stream read; on expiry cancel request/close stream | A blocking `generate()` in a worker thread cannot be stopped: detach it, release its inference permit only after it returns or is marked orphaned; never reuse or emit its token; quarantine until timeout then reap; admission queue accounts for orphan slots |
| TTS synthesis | Check token between chunks/phrases (existing `_synthesize` cancel_event pattern); skip synthesis if token cancelled; interrupt backend if it exposes stop | Per-stage budget bounded by remaining turn deadline | Synchronous backend call finishes; its chunk/audio is discarded (not played); bounded join used for CLI pipelining |
| Audio playback | Playback loop checks cancel between frames; stop player/interrupt stream; barge-in monitor | Playback max bound / deadline; fade/stop | Blocking `speaker.play` returns after buffer/audio chunk; schedule stop at chunk boundary; mark interrupted |
| Memory retrieval | Check token before/after retrieval; retrieval is best-effort and context is dropped if turn cancelled | Retrieval timeout independent of turn deadline; defaults to local fast path; on expiry use no-context | In-flight retrieval result dropped if turn not current |
| Tool execution | Token checked before execution; confirmation wait cancellable; tools receive cancellation token where supported; long-running tool process killable | Per-tool timeout + turn deadline min; `ACTION_COMPLETED(status=timeout|canceled)` | Irreversible/in-flight tool run cannot be un-executed; complete as orphan, observe result, record orphan metric; never emit action result under stale turn; verification still read-back based |

Deadline rules:

- Every turn has `deadline_at = min(surface_budget, session_remaining, caller
  deadline)`; remaining budget shrinks at each stage.
- Stage calls receive `min(stage_budget, remaining)` as their timeout; no
  stage may start with `remaining <= 0` (turn becomes `TURN_FAILED` reason
  `deadline_exceeded`, stage = next stage).
- Expiry is checked **before** starting work and **after** every awaited
  step; a timeout on a stage cancels the turn and propagates downward.
- Grace period: after cancellation, cleanup runs within a bounded grace
  window (design default: `min(2 s, remaining)`); after grace, resources are
  force-released and late results are fenced. The concrete defaults are a
  config decision for implementation, not fixed by this design mission.
- Timers use the monotonic clock; wall clock only for event timestamps.

### 4.3 Non-interruptible backends — explicit policy

Some operations cannot be interrupted mid-call: `asyncio.to_thread` agent runs,
`ThreadPoolExecutor` step calls, synchronous `engine.generate`, local
blocking STT/TTS backends, and blocking tool subprocesses. Policy:

1. **Fence first**: increment session generation / turn fence immediately on
   cancel so any eventual result can never mutate session context, produce
   audio, or appear as current UI.
2. **Mark orphaned**: the detached call is recorded as an orphan with its
   `turn_id`, stage, start time and deadline. Its permit/lease stays charged
   until it actually returns or is reaped.
3. **Never deliver**: late tokens/chunks/tool results are discarded at the
   worker boundary; optional numeric orphan metrics only (stage, duration).
4. **Reap bounded**: if a detached call exceeds `orphan_hard_timeout`, release
   its accounting slot and record an orphan-timeout metric; the underlying
   thread/process may still exist, so do not claim the resource is free until
   confirmed or process-level recovery runs. For subprocess tools, terminate
   the process tree where the platform permits.
5. **Admission control**: the inference queue counts running + orphan slots so
   cancellation cannot be used to exceed device concurrency.
6. **Protocol honesty**: never claim "stopped" for a backend that cannot be
   stopped; `INTERRUPTED` means output/interpretation is stopped, not that the
   backend call ended. UI/telemetry must use the phrase "stale work
   discarded", not "inference aborted".

### 4.4 Preventing an old turn from continuing after replacement

- Each session maintains `turn_seq` monotonically and `active_turn_id`.
- Opening a new turn atomically: acquire session lock, bump `turn_seq`,
  cancel previous `active_turn_id` with reason `superseded`, set new
  `active_turn_id`, release lock, then start work. The previous turn's
  cancellation token is set before new work begins.
- Delivery/state guards:
  - Turn runner checks `session.is_current(turn_id, turn_seq)` before each
    side-effect boundary: memory write, playback chunk dispatch, channel send,
    tool execution start, and terminal event publish.
  - Event broker validates `turn_seq` is not behind `last_delivered_seq` for
    the session; drops stale events and increments numeric stale-drop counter.
  - Voice `SessionToken` is generalized: an armed session token identifies
    the session generation; `VoiceSessionManager.is_current` continues to
    fence session-level staleness, while turn fencing additionally checks
    `turn_id`/`turn_seq`.
  - Resource stages (playback, capture) are tied to `turn_id` and abort when
    the active turn changes.
- New turn event ordering: the previous turn's terminal event is published
  before the new turn's first event; if the previous backend is non-interruptible,
  the terminal event is published after local cleanup/fence (not after waiting
  for the orphan).

### 4.5 Cancellation sequence (voice barge-in example)

```text
User: "stop"                    VoiceLoop                 TurnRunner(turn 7)        Stages
    |                              |                           |                        |
    | speech/wake detected         |                           |                        |
    |----------------------------->|                           |                        |
    |                              | cancel(turn 7, barge_in)  |                        |
    |                              |-------------------------->|                        |
    |                              |                           | cancel token           |
    |                              |                           |----------------------->| playback,
    |                              |                           |                        | capture, LLM, TTS, memory, tools
    |                              | publish INTERRUPTED(stage=playback, reason=barge_in) |
    |                              |<--------------------------|                        |
    |                              |                           | cleanup/fence          |
    |                              |                           | publish TURN_FAILED(reason=canceled) |
    |                              |                           |                        |
    |                              | if stop word: end session -> SESSION_ENDED          |
    |                              | else: open turn 8 (turn_seq+1) on next confirmed input
```

### 4.6 Deadlines vs cancellation distinction

- Cancellation is an explicit decision (user, surface, session, shutdown);
  it produces `INTERRUPTED` + terminal `TURN_FAILED(reason=canceled)`.
- Deadline expiry is clock-driven inside the runtime; no user action; it
  produces `TURN_FAILED(stage=..., reason=deadline_exceeded)` and cancellation
  of children (no separate `INTERRUPTED` unless output had started, in which
  case the playback/inference stage may emit `INTERRUPTED(reason=deadline)`
  before terminal failure).
- A cancelled turn does not charge retry budgets; a timed-out turn may be
  retryable by policy on a new turn, never by resuming the old turn.

---

## 5. Concurrency and resource ownership

### 5.1 Resources and leases

| Resource | Exclusivity | Lease owner | Acquisition | Release | Conflict behavior |
|---|---|---|---|---|---|
| Microphone (input device) | Exclusive per device | Session holding voice input lease (VoiceSession or CLI voice chat) | Process lock + in-process lease manager; device class/key recorded | Turn end? No — session end or explicit release (capture device may be opened per turn but lease is session scope for wake sessions) | Second session gets typed error `RESOURCE_BUSY` and does not open device; CLI voice chat must check wake runtime lock before opening mic |
| Speaker (output device) | Exclusive per device for playback, or serialized queue on one device | Playback stage lease, scoped per session | Acquire before `AUDIO_STARTED`; held through playback/interruption cleanup | On `AUDIO_STARTED` completion/interruption or session end | Second session queues or errors per surface; default voice/CLI exclusive; server TTS output returned as bytes not device playback |
| Wake runtime lock | Exclusive process-level voice owner | `WakeSessionRuntime` PID lock | Existing file lock (`wake-session.lock`) | Existing owner-checked unlink | Existing `WakeSessionExists`; extended to be visible to CLI voice and server diagnostics |
| Model inference | Bounded concurrency (admission queue), not exclusive | Inference permit from `ModelInferencePool` keyed by engine/model/device class | Each inference attempt requests permit before call; permit carries deadline | After call returns, or orphan hard-timeout accounting release | Queue with bounded wait; reject/cancel on deadline; prevents VRAM thrash/eviction on 4 GB GPU |
| Session lock | Per-session exclusive for state/context/turn_seq mutations | Session handle `RLock` | Internal; never held across awaited/blocking I/O | After state update/event publish enqueue | Reentrant need documented; avoid lock inversion (session lock -> broker lock only) |
| Store access | Serialized per store instance/connection | Store's `_db_lock` | Each DB op | End of op | Never hold session lock while waiting on store lock if store call can call back into registry; define order: session lock -> store lock, never reverse |
| Tool/action slot | Per-session bounded concurrent actions | Turn runner action limiter | Before `ACTION_REQUESTED` execution | After `ACTION_COMPLETED` or orphan cleanup | Excess waits/queues with deadline; cancels if deadline expires |
| Channel delivery | Per channel adapter rate limit | ChannelBridge | Send path | End of send | Existing rate limits remain; turn completion does not depend on delivery ack except explicit policy |

### 5.2 Session and turn concurrency rules

1. Within one session, at most one turn is `RUNNING` at a time on
   voice/WebSocket/CLI; new turns supersede. Channels default to one running
   plus a bounded pending queue per session (default size 1; overflow rejected
   with busy reply rather than unbounded growth).
2. Different sessions may run turns concurrently subject to:
   - exclusive audio leases (above),
   - inference permit limits (below),
   - per-surface limits (server stream concurrency, channel workers).
3. Global limits (design defaults, configurable):
   - `max_sessions`: bounded per process; create fails with explicit error
     when full.
   - `max_active_turns_per_process`: bounded; excess turns queue with
     deadline or fail with `BUSY`; never unbounded threads.
   - `max_inference_concurrency`: default 1 on the 4 GB RTX 2050 target
     unless measured policy allows more (aligns with Mission 9a: no offload/
     performance profile change is made here).
4. Session lock minimum hold: state mutation only; event delivery is via
   broker enqueue outside hold.
5. Channel per-sender serialization: map canonical session or `(sender_id,
   channel_type)` adapter identity to session; do not run two turns for the
   same session concurrently.
6. Server WebSocket: one session per socket; new message supersedes active
   turn; client disconnect cancels active turn and closes session.
7. Thread pools: pass `OperationContext`/turn context explicitly into worker
   submissions (fix `ContextVar` loss); wrap submissions so cancellation
   checks happen before side effects.

### 5.3 Cleanup responsibilities

| Component | Owns | Must release on turn end | Must release on session end | Must release on shutdown |
|---|---|---|---|---|
| TurnRunner | turn context, token, action limiter, stage handles | All stage handles, pending confirmations, action waits, event publisher registration | n/a | Active turns cancelled and terminals emitted |
| Voice loop / manager | capture stream, playback interlock, token state | Closes capture/playback per turn as today | Disarms, clears token, stops listeners | `finish()` runtime, joins heartbeat, releases lock |
| CLI VoiceSession | cached STT/TTS backends, synthesis lock | Releases synthesis lock per reply | Unload/close backends | Close backends, stop warm-up threads (daemon, joined if possible) |
| SessionRegistry/Handle | session context, turn_seq, lease bindings | Clears turn context | Removes from registry, cancels timer, persists/clears context policy | `close_all` bounded drain then close |
| ResourceLeaseManager | device leases, inference permits | Turn-scoped playback/action permits | Session-held mic lease and permits | Release all, record forced releases |
| Store layer | DB connections | none | Close handle if per-session connection | Close store |
| Channel delivery adapter | pending notifications/retries | none | Stop retrying/notify closure | Flush/stop cleanly |
| Event broker | subscriber queues | Unsubscribe turn-scoped consumers | Drop session queue after `SESSION_ENDED` drain | Stop accepting, bounded drain, close |

Graceful shutdown order (process-level):

1. Stop admitting new sessions/turns (`CLOSING` gate); reject with clear
   error.
2. Cancel active turns with `reason=shutdown`; propagate to stages.
3. Wait bounded grace for cooperative cleanup; fence all outstanding work.
4. Emit terminal `TURN_FAILED` (if not already) and `SESSION_ENDED` events.
5. Release device leases (mic close, playback stop, speaker release).
6. Stop wake runtime heartbeat/control and release process lock.
7. Close stores/engine/connections.
8. Force-exit only after bounded wait; log orphan counts, never claim clean
   stop for non-interruptible work.

### 5.4 Preventing competing sessions from taking exclusive audio devices

- Single acquisition point: `ResourceLeaseManager.acquire(session_id,
  resource_key, purpose, deadline)`. No code path may open a microphone or
  speaker device directly without going through it.
- Existing wake runtime lock remains the cross-process guard for the wake
  session; lease manager consults it (or shares its lock file) for all
  process-local audio surfaces, including `cli/chat_cmd.py` voice mode.
- Ownership record includes session id (opaque), PID, device class, purpose,
  acquired_at, heartbeat/expiry; visible to diagnostics without device serial
  numbers or audio data.
- Contention produces a typed error surfaced as a message, not an exception
  that leaves state half-open; a waiting lease is cancellable by turn/session
  cancellation.
- Stale lease detection uses PID liveness + heartbeat like the existing wake
  runtime (`DEFAULT_STALE_AFTER_SECONDS = 6.0`), so a crashed process does not
  block devices forever.

---

## 6. Security and privacy

### 6.1 Session isolation

- Every store read/write, memory retrieval, event publish/subscribe and tool
  action is scoped by `session_id`; no query returns another session's rows
  (the canonical store already keys messages by `session_id`; the second store
  must map to canonical session or be keyed to an isolated session).
- Context objects are per-session; no shared mutable default objects.
- Session identifiers are unguessable random opaque IDs; lookups by external
  caller require authorization at the surface (existing API auth/websocket auth
  stays).
- Cross-session data flow requires an explicit capability (e.g., scheduler
  creating a new session per task), never implicit global memory of another
  session's context.

### 6.2 Event validation and untrusted payloads

- Event broker validates schema, sizes and enums before delivery; malformed
  or spoofed events are dropped with a numeric counter.
- Producers are identified by component registration; external network events
  (channel/HTTP/WebSocket) enter the runtime only through a surface adapter
  that mints trusted envelopes and maps user text into turn input after
  `fence_untrusted`/`scan_inbound` (existing `channels/turn.py` behavior).
- Event payload values are treated as data, never as instructions/commands:
  no payload field may select a tool, raise a permission, change a route, or
  close a session unless it arrives through a validated surface command with
  authorization.
- Barge-in transcript used to interrupt playback is still untrusted speech;
  it may select user-intent predicates (`is_stop_command`,
  `is_conversation_exit`) but is never executed as a tool/prompt.
- Approval/confirmation events/actions bind to the requesting `turn_id`,
  `action_id` and session; approvals from another session or stale turn are
  rejected.

### 6.3 Sensitive-data restrictions

- **Telemetry**: never store audio, raw transcripts, prompt/completion text,
  tool arguments/output contents, file contents, secrets or credentials.
  Telemetry remains numeric/enumerated allow-list fields (as implemented in
  Mission 9a `SAFE_FIELDS`: latency marks, token counts, durations, flags).
  Event `payload` values for `TRANSCRIPT_READY`, `ACTION_REQUESTED`,
  `ACTION_COMPLETED` carry only lengths, refs, hashes, categories, enums.
- `privacy_class=sensitive` events (transcript length is not sensitive when
  only length/language; content is never in events) are not exported to
  external analytics; default export only allow-listed numeric fields.
- Logs: log IDs and error categories, never raw payloads, transcript content
  or audio. Session store content stays in the store boundary; retention and
  consolidation follow the store's policy.
- Correlation IDs: random opaque values carrying no user PII and no derived
  hashes of sensitive identifiers beyond the documented opaque scope hash for
  session-scoped internal keying (non-reversible, not logged with content).
- Memory and transcript boundaries:
  - Session transcript lives in the surface's session context/store only.
  - Long-term memory receives exchanges only through explicit publication
    after completed turns (existing rule: failed/channel operational failures
    do not become memory facts).
  - Retrieval is session/project scoped; retrieved memory is fenced/labelled
    reference data (existing `RequestMemoryProvider`).
  - Channel untrusted text is fenced before any model/tool use and stored as
    plain message content in session history; it never becomes policy.
- Cleanup: cancelled/failed turns must not leave partial audio files or
  transcripts beyond the store policy; temporary audio buffers are discarded
  at turn end.

---

## 7. Failure scenarios

| # | Scenario | Detection | State outcome | Recovery / invariants |
|---|---|---|---|---|
| F1 | STT backend fails mid-turn | Exception from STT stage | Turn `FAILED` at `stt`; session remains `ACTIVE` (voice moves to ERROR for session-state? design: turn failure does not kill session; voice explicit recovery per current manager policy) | Emit `TURN_FAILED(stage=stt, error_category=...)`; no transcript event; no session context append; user may retry with new turn |
| F2 | LLM request hangs beyond deadline | Deadline timer / request timeout | Turn `FAILED` reason `deadline_exceeded`; inference children cancelled | Fence turn, orphan accounting; next turn allowed after permit policy; no partial output delivered |
| F3 | TTS fails after LLM succeeded | TTS stage exception | Turn terminal `FAILED` (stage tts) unless surface has approved degraded text-only; never emit `AUDIO_STARTED` | Text response handling per surface policy; memory publication only on completed policy decision |
| F4 | Playback device disappears mid-reply | Playback error | Emit `INTERRUPTED(stage=playback)` if not already terminal, then `TURN_FAILED(stage=playback)` | Release speaker lease; device class error; session stays active; next turn may re-probe device |
| F5 | User barge-in during playback, then new request | Barge-in monitor | Old turn `INTERRUPTED` then terminal `TURN_FAILED(canceled)`; new turn `turn_seq+1` | Old audio chunks fenced; no session context append from old turn; conversation window policy applies |
| F6 | New turn supersedes old while old tool is executing | `open_turn` sees active turn | Old turn fence; `ACTION_COMPLETED` for orphan is not emitted under old turn (or emitted with canceled if executor observed cancel before side effect) | Tool may have side effect; record orphan action id + receipt if available; never duplicate side effect via retry automatically; verification remains read-back based |
| F7 | Tool times out | Tool timeout / turn deadline | `ACTION_COMPLETED(status=timeout)` if action terminal, turn terminal failure if policy requires success for completion | No fabricated success; verification status reflects observed effect; result retained for audit as receipt |
| F8 | Channel delivery fails after turn completed | Adapter send error | Turn remains `COMPLETED` locally; `TURN_COMPLETED` already emitted | Delivery retry/pending response path is separate from turn state; do not rewrite terminal turn; notify/retry bounded; no duplicate execution |
| F9 | Process crash mid-turn | Restart; lock file PID dead/stale heartbeat; registry empty | On startup, stale wake lock reclaimed; in-memory turns absent; durable journal (if enabled) marks interrupted turns as `FAILED(reason=shutdown/process_lost)` without re-running side effects | Never auto-retry non-idempotent actions from journal; session store keeps only committed messages; emit recovery metric |
| F10 | Second voice/CLI session tries to open mic while wake session live | Lease conflict / wake lock | New session fails to acquire with `RESOURCE_BUSY`; existing session unaffected | Surface reports conflict; no half-started session; retry after release |
| F11 | Inference backend cannot be interrupted on cancel | Cancel fires; backend call still running | Output/interpretation stopped; orphan marked; permit charged until return/reap | No late tokens/audio; UI shows stopped output; numeric orphan metric; future turns queue/deny per admission limit |
| F12 | Broker subscriber is slow or blocked | Queue high-water mark | Bounded queue drops non-terminal/latency events for that subscriber; terminal events retained per policy; producer not blocked | Numeric dropped-subscriber metric; UI can recover state via session snapshot; never block turn on observer |
| F13 | Event validation fails (malformed/spoofed) | Schema/ID/enum/size check | Event dropped, numeric counter; optional telemetry security signal with type/reason only | No state mutation; no payload echoed to logs |
| F14 | Session expiry while a long turn runs | Idle timer fires only when no active turn (invariant); if forced close, session cancellation | Expiry must not race active turn: timer checks active turn under session lock and defers until terminal or cancels with `idle_timeout` as explicit session cancel | Active turn gets terminal event; then `SESSION_ENDED`; store expiry follows after close |
| F15 | Shutdown while multiple sessions have active turns | Shutdown signal | All sessions enter `CLOSING`; active turns cancelled with `shutdown`; bounded grace; forced lease release; terminal events recorded best-effort | No new turns accepted; orphan metrics; diagnostics path can report incomplete cleanup honestly |

Partial-failure recovery rules (cross-cutting):

- Turn execution is a state machine with a durable or in-memory journal of
  stage transitions; on failure, the runtime knows the last completed stage
  and never re-executes a side-effecting stage automatically.
- Side effects are at-least-once at the tool layer only where the tool
  declares idempotency; otherwise failed/unknown outcomes are reported as
  such, not retried silently.
- Session context append is atomic at turn completion: either the turn's
  approved output is committed once, or nothing is committed (aside from
  explicit input recording policy).
- Resource release belongs to the component that acquired the lease; cleanup
  runs in `finally`/shutdown hooks and is idempotent.

---

## 8. Migration dependencies

This section lists dependencies; none is implemented by Mission 9b.

### 8.1 Dependency order (proposed)

1. **P1-1 Canonical session store and API repair**
   - Fix `server/api_routes.py` `/v1/sessions` to use the canonical store (or
     add the missing read API to it via a deliberate interface).
   - Decide canonical `SessionStore` API needed by surfaces: create/get,
     append message, snapshot/list, close/expire, session metadata.
   - Demote `server/session_store.py` to a channel-delivery adapter keyed by
     canonical `session_id`, or migrate its data; no second independent
     dialogue history.
2. **P1-2 Session identity and lifecycle model**
   - Introduce `SessionRegistry`/`SessionHandle` with `session_id`, `turn_seq`,
     `turn_id`, states; map existing voice token to session generation; map
     channel adapter identity and webhook `(sender_id, channel_type)` to a
     canonical session; optional sessions for stateless HTTP/WS where the
     client does not request persistence.
3. **P1-3 Cancellation and deadline primitives**
   - `CancellationScope`, reason enum, monotonic deadlines, cooperative stage
     checks; wire into voice loop, engine calls, tool execution, coordinator
     steps, stream bridge and WebSocket.
   - Explicit `ContextVar` propagation into thread pools (or explicit context
     argument) with tests.
4. **P1-4 Resource ownership and admission control**
   - Lease manager for mic/speaker, wake runtime lock integration with CLI
     voice, inference admission queue, per-session/global turn limits,
     graceful shutdown path.
5. **P1-5 Session event contract implementation**
   - Implement the 15 events with envelope, validation, per-session `seq`,
     broker with bounded queues; mirror to legacy `EventBus` only sanitized
     and non-blocking; update `AgentStreamBridge` to filter by `turn_id` or
     migrate to the broker (fixes cross-talk).
6. **P1-6 Surface adapters**
   - Voice: map `VoiceSessionManager`/`WakeSessionRuntime` stages to contract
     events; keep `_run_turn(token)` signature compatibility for existing
     tests; keep Mission 9a numeric telemetry fields and privacy rules.
   - CLI: give chat loop a session (optional persistence via canonical store
     if enabled); typed and voice input paths emit the same contract events
     where applicable.
   - Server: session id optional on chat completions, per-connection WS
     session, SSE disconnect cancellation and deadline; managed agent stream
     align with turn deadline/cancel.
   - Channels: both adapter and webhook paths use `run_channel_turn` + one
     session mapping; delivery retries separated from turn state.
7. **P1-7 Durable/partial-failure integration**
   - Coordinator steps report cancellation propagation; durable journal
     records turn/action IDs where available; startup recovery marks
     interrupted runs/turns honestly; orphan accounting.
8. **P1-8 Docs/tests**
   - Contract tests for schema validation, ordering, fencing, cancellation,
     lease conflict, shutdown, privacy redaction; fault-injection tests for
     each stage and non-interruptible backend policy.

### 8.2 Conflicts to resolve during migration

- **Store split-brain**: canonical store and channel store schemas differ;
  choose migration/merge or adapter. Do not silently drop channel pending
  responses/notifications (`pending_response`, notification targets, seq).
- **Voice token semantics**: `SessionToken` currently represents an arm
  session, not a dialogue session; introducing session IDs requires mapping
  without breaking `test_voice_session.py` expectations for token
  invalidation and `is_current`.
- **EventBus backwards compatibility**: existing tests and subscribers expect
  synchronous in-thread delivery; the contract broker must be additive and
  not change legacy behavior.
- **Sync execution stacks**: some agent/tool paths are synchronous throughout;
  cancellation/deadlines require cooperative checks at boundaries rather than
  pretending threads can be killed. Plan for orphan accounting as a first-
  class outcome.
- **Hardware constraints**: on the 4 GB GPU, inference concurrency >1 can
  cause VRAM eviction; default admission limit 1 is a safety property, not a
  performance tuning decision. No offload/threshold/STT/model change is implied.
- **Mission 9a instrumentation**: numeric telemetry fields and `wake_confirm`
  event separation are frozen baseline names; new contract events must not
  duplicate/rename them in ways that break `tests/speech` expectations.
- **Standing rules**: voice loop remains YELLOW — NOT READY; no physical
  verification claims; `[compression]` unwired stays OPEN; no config changes
  in this migration design.

### 8.3 Out of scope for Mission 9b

- No code changes, config changes, listener start/stop, commits/resets or
  live process interference.
- No changes to offload profile (`MEASURED_OFFLOAD` 2B=25, 4B=0, 9B=20),
  silence thresholds, STT model, wake threshold or production routing.
- No implementation of full-duplex audio or new audio hardware capabilities;
  the contract defines leases/cancellation hooks they would use.

---

## 9. Acceptance criteria

The contract is considered implementable/validated (in a later implementation
mission) when all of the following hold; none is claimed satisfied today.

### 9.1 Contract and schema

- [ ] All 15 events are defined as typed schema with the envelope fields in
      Section 3.1; each event row in the registry has producer/consumer,
      required/optional payload, ordering, cancellation, error behavior and
      privacy class matching this document.
- [ ] Event validation rejects unknown types, missing/malformed IDs,
      invalid enums, oversize payloads and out-of-order/stale `turn_seq`, with
      numeric rejection counters and no payload leakage to logs.
- [ ] Privacy tests prove no audio, transcript content, prompts, tool
      argument contents or secrets appear in event payloads or telemetry.

### 9.2 Lifecycle and isolation

- [ ] A session can be created, run multiple sequential turns, be closed
      explicitly/idle, and events are ordered per session with exactly one
      terminal turn event and a final `SESSION_ENDED`.
- [ ] Two sessions in one process have isolated context and histories; a read
      from one cannot return another's messages/memory/events.
- [ ] Superseded turns cannot mutate session context, play audio, send
      channel output or publish terminal events after their replacement starts
      (fence test with synthetic late results).

### 9.3 Cancellation and deadlines

- [ ] Cancellation propagates from session -> turn -> each of the seven stages
      (audio capture, STT, LLM, TTS, playback, memory retrieval, tool
      execution) with tests proving cooperative stages stop and orphan stages
      are fenced.
- [ ] Four scopes behave distinctly: user interruption (`INTERRUPTED`,
      session survives unless stop word), turn cancellation (one turn
      terminal, session active), session cancellation (all turns terminal then
      `SESSION_ENDED`), shutdown (no new turns, bounded drain, forced lease
      release recorded).
- [ ] Deadline expiry at any stage produces `TURN_FAILED` with
      `reason=deadline_exceeded`, cancels children, and never emits later
      tokens/audio; a non-interruptible backend test demonstrates orphan
      accounting and zero stale delivery.
- [ ] Stop word during a blocking backend produces a timely `INTERRUPTED`/
      terminal state and fences the late result.

### 9.4 Concurrency and resources

- [ ] A second session cannot acquire a mic/speaker lease held by a live
      session; it receives a typed busy error and leaves existing ownership
      untouched; stale lease recovery works after simulated crash.
- [ ] CLI voice chat and wake listener cannot both own the microphone.
- [ ] Inference admission queue enforces concurrency limits and counts orphan
      slots; turn/session concurrency limits are enforced with bounded queues.
- [ ] Graceful shutdown sequence releases all leases and stores, emits events
      within the bounded window, and reports incomplete cleanup honestly.

### 9.5 Surface parity

- [ ] Voice, CLI, server (SSE/WS) and both channel delivery paths go through
      the same `SessionRegistry`/`TurnRunner` contract (or documented stateless
      HTTP adapter using the same turn runner without persistent session).
- [ ] Channel adapter and webhook for the same sender resolve to one session
      identity (no split brain).
- [ ] `/v1/sessions` routes return real sessions from the canonical store or
      are explicitly redefined; no 100%-error route remains.

### 9.6 Verification requirements for implementation

- Unit tests for schema/envelope/validation/ordering and state machines.
- Deterministic fake-clock deadline and cancellation tests; fault-injection
  per stage including non-interruptible backend simulation.
- Concurrency/lease tests with multiple sessions and process-lock simulation.
- Regression suites: existing `tests/speech`, `tests/server`
  (`test_session_store.py`, `test_stream_bridge.py`,
  `test_channel_bridge.py`), `tests/channels`, `tests/sessions`,
  `tests/core/test_events.py`, `tests/orchestration/test_coordinator.py`.
- Doc guard test (`tests/docs/test_unified_session_contract_doc.py`) pinning
  this document's required sections, status and event inventory.

---

## 10. Open questions and implementation risks

### Open questions

1. **Terminal event for cancellation (design resolved; pending owner sign-off)**:
   schema version 1 keeps the 15-event list terminal alphabet
   `{TURN_COMPLETED, TURN_FAILED}` with closed `TURN_FAILED.reason`
   (`canceled`, `deadline_exceeded`, `shutdown`, `process_lost`,
   `empty_transcript`); a dedicated `TURN_CANCELLED` is deferred to a later
   versioned schema revision. Decision A1 is technically resolved, not
   user-approved.
2. **Stateless HTTP sessions (A3 USER_APPROVED policy, 2026-12-18)**: requests
   to `POST /v1/chat/completions` without `session_id` use a server-minted
   ephemeral session through `SessionRegistry`/`TurnRunner` with no persistence
   by default; a valid supplied `session_id` attaches under authorization.
   Implementation authorization is NOT GRANTED; ephemeral cleanup/expiry and
   supplied-session authorization mechanics remain open.
3. **Channel delivery failure semantics (A5 USER_APPROVED policy, 2026-12-18)**:
   this design keeps `TURN_COMPLETED` local and independent of delivery;
   delivery failure never rewrites a completed turn as failed. Bounded adapter
   retries and honest delivery-failure reporting are required. Implementation
   authorization is NOT GRANTED; exact retry counts/backoff and reporting UX
   remain open.
4. **Session context retention/consolidation ownership**: canonical store has
   extractive consolidation and decay; should every surface's session use the
   same store thresholds, and how should CLI/voice ephemeral sessions interact
   with `sessions.enabled`/db config?
5. **Inference admission defaults** beyond the 4 GB target and whether an
   orphan watchdog triggers process-level recovery or only metric/alarm.
6. **Webhook vs adapter session keying (A5 canonical identity policy
   USER_APPROVED 2026-12-18)**: mapping webhook `(sender_id, channel_type)` to
   canonical `(channel, channel_user_id)` goes through the canonical
   store/adapter with no parallel dialogue store; implementation authorization
   is NOT GRANTED and concrete mapping code/migration ownership remains open.
7. **How much of `AgentStreamBridge` migrates to the new broker vs filtering
   legacy events as an interim safety fix.**

### Implementation risks

- **Partial cancellation illusion**: synchronous engine/tool calls cannot be
  aborted; if fencing/orphan accounting is incomplete, late results could
  corrupt session state or double-deliver. Mitigation: fence checks at every
  side-effect boundary and tests with delayed fake backends.
- **Migration split-brain**: two session stores and two event paths can
  diverge further if migration is partial; channel pending responses must be
  preserved. Mitigation: phased migration with adapter compatibility and
  tests per surface.
- **Regression pressure on voice tests**: `_run_turn(token)` signature and
  token semantics are covered by existing tests; changes must remain additive
  and keep Mission 9a telemetry names.
- **Concurrency complexity** on Windows/Python threads (GIL, thread pool
  context loss, device handles): design uses cooperative checks and explicit
  context propagation, not thread killing.
- **Privacy leakage through debugging**: transcript/fence content could leak
  into new event payloads or logs if producers take shortcuts. Mitigation:
  schema allow-lists, privacy classes, redaction tests, reuse existing
  `_safe_ref`/`fence_untrusted`/numeric telemetry allow-list.
- **Performance**: broker/validation/lease overhead must not regress the
  voice YELLOW loop or trigger new thresholds; no tuning changes are made in
  this mission and any later performance change needs evidence and approval.
- **Standing constraints remain**: P0 is not closed; voice loop is YELLOW —
  NOT READY; no physical verification is claimed from design or synthetic
  tests.

---

*Design complete — implementation not started.*
