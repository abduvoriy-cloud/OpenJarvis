# Supervisor and Reliability Design

**Mission 14 — DESIGN ONLY. Status: DESIGN COMPLETE — IMPLEMENTATION NOT STARTED.**

No process supervision code, retry policy, timeout or configuration is changed
by this document. It specifies how the Unified Streaming Runtime (Mission 10)
is watched, recovered and shut down, and maps each rule to primitives that
already exist so implementation wraps rather than rewrites them.

Labels: **S** = source audit fact, **M** = measured evidence in this repo,
**P** = proposal/design target.

Related documents:

- `docs/architecture/UNIFIED_SESSION_CONTRACT.md` (events, cancellation scopes,
  leases, journal rules).
- `docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md` (actors, broker,
  admission, residency governor, snapshots).
- `docs/architecture/INTELLIGENCE_ROUTING_DESIGN.md` (model health, fallback).
- `docs/architecture/ACTION_RUNTIME_DESIGN.md` (action failure/retry/verify).
- `docs/architecture/OPENJARVIS_IMPLEMENTATION_ROADMAP.md` (P6 tasks).
- `docs/architecture/OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`.

---

## 1. Existing reliability primitives (S, source audit)

| Primitive | Location | Already guarantees | Gap for runtime supervision |
|---|---|---|---|
| Failure classification | `core/failures.py` | Categories `timeout`, `invalid_input`, `permission_denied`, `tool_unavailable`, `verification_mismatch`, `dependency_failed`, `process_interrupted`, `tool_error`, `unknown`; retry safety per tool with `READ_ONLY_TOOLS` / `WRITING_TOOLS`; `may_retry` only for explicitly safe+retryable; `retry_can_duplicate_effect` uses `_NO_EFFECT_CATEGORIES`; correlation IDs | No system-level failure classes (1–5) or escalation to user intervention; per-component handling |
| Coordinator recovery | `orchestration/coordinator.py` | Durable run/step rows; one bounded recovery attempt; timeout fallback to alternate model; confirmation denial treated as non-retryable decision; `RUN_CANCELLED`/`STEP_CANCELLED`; resume refuses cancelled runs; verification in outcome | No deadline budget shared with session/turn; no supervisor restart of failed runs; bounded retry only inside coordinator |
| `ToolExecutor.cancel()` | `tools/_stubs.py` (`429-445`) | Refuses every tool call not yet started; records blocked receipt; does not pretend in-flight calls stopped | In-flight cancellation left to tool-specific stop and orphan accounting |
| Wake-turn policy supervisor | `speech/_wake_supervisor.py` (`WakeSupervisor`, `RecoveryOutcome`); `speech/_assistant_loop.py` (`LocalResponder`, loop hooks) | Wait-loop bounded failure recovery (recoverable vs disarmed/fatal outcomes); `RecoveryOutcome` handling; pause/stop/resume idempotent; wake session disarmed state cannot be resurrected; no auto-rearm and no direct device acquisition; `LoopStats` failure counters | No cross-component supervisor; blocking inference/TTS not interruptible (2.0-71) |
| Wake session lock/state | `speech/_wake_runtime.py` | Cross-process lock (`wake-session.lock`) with live-owner check; stale heartbeat detection (`DEFAULT_STALE_AFTER_SECONDS=6.0`, heartbeat 1 s); JSON status file allowlisted fields (no audio/transcript/token); control commands pause/resume/stop; state terminal `stopped`/`disarmed` | Lease semantics partly duplicated with future runtime leases (M9b §5); must be adopted as the voice lease in P2 |
| Agent manager | `agents/manager.py` | `_STALE_TICK_SECONDS = 600`; stale `running` rows overtaken lazily; `clear_stale_running` on startup option; SQLite tick locks | 600 s is long relative to interactive deadlines; no notification/metric on overtake |
| Server shutdown | `server/app.py` | `_MANAGED_SHUTDOWN_GRACE_SECONDS = 0.25`, `_MANAGED_SHUTDOWN_DRAIN_SECONDS = 10.0`; scheduler/bridge/worker stop; MCP client close; history store close; background browser process cleanup; bounded second join with warning on survivors | No session leases released via contract; no drain of in-flight turns with cancellation propagation |
| Model health/residency | `intelligence/model_health.py` (registry), `engine/ollama.py` (`keep_alive` 30 m, swap 5 m, `prefer_model`), `engine/offload.py` (`MEASURED_OFFLOAD`) | Health tracking interface, residency probe described in roadmap (5 s TTL) | No failure recovery policy (model load failure, corrupt response, repeated timeout), no load queue |
| Memory service thread | `memory/service.py` | Background thread with TTL sweep, trust tiers, stop on close, catches extraction errors | Thread failure not supervised; queue unbounded behavior under pressure not defined |
| Audio backend | `speech/*` STT/TTS wrappers | Faster-Whisper falls back `cuda -> cpu` when CTranslate2 cannot run; Kokoro device selection with CPU fallback; half-duplex interlock | No supervised recovery from device disappearance (unplug/USB reset) or mid-turn audio error |
| Session expiry / daemon | `daemon/session_expiry.py`, `daemon/service.py`, `daemon/gateway.py` | Session expiry hook; daemon start/stop | No unified lifecycle across runtime components |

---

## 2. Supervisor scope and principles

The **Task Supervisor** is a supervision plane in the Unified Streaming
Runtime. It observes and acts on lifecycle, never on data flow: it does not
assemble prompts, route models, call tools or alter user content.

Principles:

1. **Detect, classify, then act** — no blind retry; every recovery action is
   selected by failure class and the affected component's budget.
2. **Bounded** — every retry loop, wait, queue and shutdown has a limit and a
   deadline; no unbounded sleep/retry.
3. **Honest** — never claim a component stopped, an action succeeded or a
   session recovered without verification evidence; record failure category and
   recovery outcome.
4. **Fail isolated** — one session/stage/tool failure cannot kill the runtime
   or other sessions; supervisors themselves must not crash the runtime on
   their own error.
5. **Leases over locks where cross-process** — voice microphone/speaker
   ownership continues to use the wake session lock/state; the runtime's
   session leases adopt it rather than creating a second competing lock.
6. **Frozen live path** — the current wake loop remains YELLOW — NOT READY;
   this design does not start, stop, modify or tune the live listener,
   thresholds, STT models, `MEASURED_OFFLOAD` or configuration.

---

## 3. Failure classes

Five runtime classes (design taxonomy; mapped to existing
`core/failures.py` categories so implementations do not need a parallel failure
model):

| Class | Name | Meaning | Existing category mapping (S) | Default action |
|---|---|---|---|---|
| **1** | **Recoverable** | Transient, local, no side effect or safely repeatable; component can continue after a bounded wait/retry | `timeout` (read-only/no-effect), `tool_unavailable` before effect, transient dependency/connection reset, STT/TTS one-shot failure, health probe unknown | Retry with policy; log count; verify recovery |
| **2** | **Retryable with re-verification** | Operation may have had an effect or state is uncertain; retry only after state check/idempotency key | `timeout`/`tool_error` on writing/state-changing action, `verification_mismatch`, `dependency_failed` after external call | Verify state first; retry only when proven no effect or idempotent and approved where required |
| **3** | **Non-retryable** | Decision, validation or deterministic failure; retrying wastes time and can be harmful | `invalid_input`, `permission_denied`, confirmation denied/expired, rate limited, tool unsupported, cancelled by user | No retry; report reason; fix input or ask user |
| **4** | **User intervention required** | Cannot proceed safely without a human decision or physical action | Repeated model load failure, audio device absent, persistent model/tool unavailable, approval pending with expiry, repeated crash of a user-visible component, disk/permission requiring choice | Notify user with specific action; hold or disarm cleanly; no silent fallback |
| **5** | **System integrity failure** | Corruption/inconsistency endangering data or security: journal/ledger/store integrity fails, audit chain broken, lease theft, cross-session state corruption, repeated supervisor-level crash loop | `integrity_report` failure (`HistoryStore`), audit `verify_chain` failure, corrupted session/action journal, two live voice owners | Fail closed for the affected store/session; stop accepting new writes to it; notify user; preserve evidence; require explicit restart/repair; never auto-delete |

Mapping rules:

- `may_retry` / `retry_can_duplicate_effect` from `core/failures.py` remain the
  gate for tool/action retries; the Supervisor classifies above that gate.
- A class 1 failure that persists past its retry budget escalates to class 4
  (user intervention) for interactive surfaces, or disables the component with
  a recorded reason for background services; never silently loops.
- A failure whose effect is unknown is class 2 until verified, never class 1.
- Class 5 overrides retry logic for the affected component.

---

## 4. Supervisor components

```mermaid
flowchart LR
    subgraph Plane["Supervision plane"]
        SUP["Task Supervisor<br/>(health, lifecycle, policy)"]
        REG["Component Registry<br/>(state, heartbeats, budgets)"]
        POL["Failure/Retry Policy<br/>(classes 1-5, deadlines)"]
        RES["Resource Monitor<br/>(RAM, VRAM probe, queues)"]
        ORPH["Orphan Accounting<br/>(in-flight non-interruptible work)"]
        SNAP["RuntimeSnapshot<br/>(privacy-safe state)"]
    end

    subgraph Runtime["Supervised components"]
        SA["SessionHandle + TurnRunner mailboxes"]
        BR["Event broker"]
        DO["Dialogue/Context"]
        RG["Residency Governor"]
        AR["Action Runtime"]
        ME["Memory Engine"]
        STT["STT/TTS/audio adapter"]
        BGD["Scheduler/daemon/background"]
    end

    SA -. heartbeat/state .-> REG
    BR -. heartbeat .-> REG
    DO -. heartbeat .-> REG
    RG -. heartbeat/health .-> REG
    AR -. receipts/state .-> REG
    ME -. heartbeat/queue .-> REG
    STT -. device/health .-> REG
    BGD -. heartbeat .-> REG
    REG --> SUP
    POL --> SUP
    RES --> SUP
    ORPH --> SUP
    SUP -- "restart / cancel / disable / notify" --> Runtime
    SUP --> SNAP
```

### 4.1 Component Registry

Each runtime component registers: `component_id`, kind, start/stop interface,
state (`starting/running/degraded/stopping/stopped/failed/disabled`), last
heartbeat, failure history (categories, counts, last time), active retry
budget, dependencies (e.g. model health -> engine; audio adapter -> device
lease), health check, and supervision policy reference.

Heartbeats are explicit, cheap, non-blocking; a stuck event loop must not
keep reporting healthy. Components report `degraded` with reason codes
(e.g. `model_not_loaded`, `device_reopening`, `queue_high_water`) rather than
only binary health.

**Mission 16 naming note (C-01/C-05):** the canonical per-session mailbox is
`SessionHandle` + `TurnRunner`; "session actor" in this document is a legacy
shorthand only. `WakeSupervisor` is the wake-turn policy in
`speech/_wake_supervisor.py`, registered under Task Supervisor; it is not the
global supervisor and does not live in `speech/_assistant_loop.py`.

### 4.2 Health monitoring

| Target | Signal | Interval / threshold (proposal, config) | On failure |
|---|---|---|---|
| SessionHandle/TurnRunner mailbox (legacy alias: Session actor) | Mailbox progress/heartbeat | Heartbeat 1 s; stalled > 5 s with queued work | Mark stalled; inspect current stage deadline; fence/orphan stuck stage; recreate mailbox if stateless loop; never drop user input silently |
| Broker subscriber | Delivery progress / queue high-water | High-water default 64; stall > 2× expected turn | Drop latency events for subscriber, flag snapshot required; disconnect unresponsive remote subscriber |
| Residency Governor | Probe result via existing registry/probe (unknown ≠ loaded) | Existing 5 s TTL probe; reuse | Mark model health unknown; attempt load with timeout; class 1/4 per retry policy |
| Action Runtime | Receipts/timeouts in flight | Per-action deadline; oldest in-flight > deadline | Mark action timed_out; orphan accounting; verification state reported honestly |
| Memory Engine | Queue depth + extraction failures | Queue high-water; consecutive failure count | Pause/skip extraction under pressure (never blocks request path); retry with backoff; degrade to retrieval-only |
| STT/TTS/audio adapter | Device open/read/write errors, wake runtime state | Existing wake heartbeat (1 s, stale 6 s); stream error events | Device recovery flow (§7); disarm if not recoverable; user notification |
| Server/daemon lifecycle | Start/stop completion | Shutdown grace 0.25 s / drain 10 s (S, existing) | Warn on surviving workers; bounded forced stop |
| Agent manager ticks | `running` row age | Existing stale threshold 600 s (S) | Overtake stale tick lazily (existing); record overtake metric; propose shorter interactive threshold separately with tests |
| Data integrity | `HistoryStore.integrity_report`, `AuditLogger.verify_chain` | Startup + periodic/low-priority | Class 5: fail closed for the affected store, preserve evidence, notify |

All monitoring signals are numeric/enumerated; no transcript, prompt, audio or
fact content.

### 4.3 Component lifecycle

- Ordered startup: data stores -> broker -> session registry -> residency
  governor -> memory extraction -> action runtime -> surface adapters (voice,
  server, CLI, channels) -> background daemons. A dependency failure leaves
  dependents `disabled` with reason, not crashing.
- Each component has `start()` (idempotent), `stop(grace)` (idempotent),
  `health()` and `snapshot()`.
- Restart policy is per component: stateless loops/services may be restarted
  with backoff and a crash-loop limit (e.g. max 3 restarts in 5 min then
  class 4 and stay disabled); stateful components (SessionHandle/TurnRunner
  mailbox, playback, broker) are recreated only from snapshot/lease state with fencing; an
  unknown old task is orphaned, not assumed dead.
- Disable vs stop: stop is requested user/administrative shutdown; disable is
  supervisor's automatic response after exhausted recovery, visible in
  `RuntimeSnapshot` and surfaced to the user.

### 4.4 Resource monitoring

- **RAM**: track process/working set and model residency; use measured
  headroom threshold (to be established while STT+TTS are loaded — open
  question). Before loading a model, Governor checks headroom; under pressure,
  evict non-preferred model or refuse escalation with typed error; never let
  OS paging thrash.
- **VRAM**: use existing Ollama residency probe (unknown ≠ assumed loaded);
  serialize loads; one large model resident at a time unless measurement says
  otherwise. `MEASURED_OFFLOAD` is read-only and unchanged.
- **CPU/thermals**: observed variance (Mission 9a vs Mission 6 4B GPU
  placement conflict; measured GPU clocks 5501/7001 MHz median, SW throttle
  bits) means latency budgets can be missed; record latency against budget and
  mark `degraded(thermal/latency)` rather than assuming healthy. Do not
  change thresholds/placement from thermal observation alone.
- **Queues/backpressure**: broker queues, inbound session queues, admission
  queue, memory extraction queue, audio segments; high-water triggers degrade
  and drop policy per Mission 10 §4.6, never unbounded growth.
- **Disk/store size**: fact cap, history prune, audit retention; high-water
  warn not silent delete.
- **Orphan accounting**: count stages/tool calls/inference requests that
  outlived cancel/deadline; expose count and age; never hold locks/leases for
  them beyond their fence; if a component crashes with orphans unresolved,
  journal marks them `interrupted/unknown` on recovery.

### 4.5 Deadlines and cancellation propagation

- Every turn/plan/action has `deadline_at` (M9b §4); every stage gets
  `min(stage_budget, remaining)`. Supervisor monitors deadlines and triggers
  cancellation at expiry (`TURN_FAILED(reason=deadline_exceeded)` or action
  `timed_out`).
- Cancellation flows through the M9b scopes: user stop/exit -> cancel turn ->
  cancel stages -> abort cooperative work; supersede fences earlier `turn_seq`;
  shutdown disarms further starts then cancels active turns within grace.
- Supervisor never claims an in-flight non-interruptible call stopped; it
  records orphan outcome and the turn ends as canceled/failed from the user's
  perspective with no late audio/output/action applied.
- Tool calls not yet started are refused by existing `ToolExecutor.cancel()`
  (S); dependent plan steps are skipped via coordinator cancel checks (S).

### 4.6 Retry policy

Global rules:

1. Only classes 1 and 2 are retryable; class 3 never; class 4 waits for the
   user; class 5 fails closed.
2. A retry uses the same failure classification and correlation IDs; retry
   history is appended to action/run outcomes (existing receipt pattern).
3. Retry budgets are small and explicit per component:
   - transient infrastructure/read-only operation: max 2 retries, exponential
     backoff (e.g. 200 ms, 800 ms), capped by remaining turn deadline;
   - model load: bounded attempts within the turn/action deadline; a failed
     load is class 1 while budget remains then class 4; do not retry by
     swapping to another model silently;
   - STT/TTS one-shot failure: limited in-turn retry (e.g. 1) within capture/
     playback budget; repeated failure -> class 4/disable audio component
     until device recovers;
   - memory extraction: background backoff, dropped oldest low-priority under
     pressure; never critical-path retry loops;
   - SessionHandle/TurnRunner mailbox restart: capped crash-loop policy.
4. No automatic retry when `retry_can_duplicate_effect` is true; verify state
   first (Mission 13 §4.6). Confirmation denial/expiry and user cancellation
   are never retried.
5. Every retry that is suppressed records the reason (budget exhausted,
   duplicate effect, class 3, deadline) so the user/model sees an honest
   failure rather than a silent hang.
6. Jittered/backoff loops yield and remain cancellable; no busy spin.

---

## 5. Failure matrix (runtime-level)

Each row: failure, detection, class, recovery, retry limit, timeout, user
notification, verification.

| # | Failure | Detection | Class | Recovery | Retry limit | Timeout | User notification | Verification |
|---|---|---|---|---|---|---|---|---|
| 1 | SessionHandle/TurnRunner mailbox stalls / raises | Heartbeat missed; exception at mailbox boundary | 1 (then 4 if repeats) | Catch at boundary, fence current stage, mark stage failed; rebuild mailbox from snapshot if state reconstructable; orphan stuck stage | 1 mailbox rebuild per turn; 3 per 5 min crash-loop cap | Heartbeat stall 5 s; stage deadlines remain authoritative | Only if turn cannot complete: honest failure/retry message | New mailbox reports state; snapshot shows session state; old stage fenced |
| 2 | Turn superseded / cancelled by user | New input or stop command | N/A (expected) | Cancel previous scope; fence `turn_seq`; drop late output/audio/actions | No retry | Cancel propagation target ≤ 1 s (design; unmeasured, 2.0-71) | Ack (stop/interrupted) | No output/action from superseded turn; orphan count if in-flight call |
| 3 | Turn/plan/action deadline exceeded | `deadline_at` timer | 1 if safe retry possible within remaining budget, else 3 for this turn | Cancel scope; mark `deadline_exceeded`/`timed_out`; action verified if effect possible | Per-operation policy; no extra blind retry after deadline | Per M9b budgets; interactive default ≤ 90 s p99 for plans | Result/error states timeout, partial if available | Terminal event exactly one; snapshot state; no late effects applied |
| 4 | Tool timeout (read-only, no effect) | Tool/turn timer; failure category `timeout` | 1 | Bounded retry per `may_retry` (safe) | ≤ 2 within deadline | Tool/timeout bound earliest wins | Honest timeout/retry outcome | Retry result or failure receipt |
| 5 | Tool timeout/error on writing action (effect uncertain) | Timeout/error with `retry_can_duplicate_effect` true | 2 | Verify state via read-back; retry only if state proves no effect and approval valid (new approval if consumed) | No auto retry; one corrective attempt only if verified absent + allowed | Action deadline | State what is known (`not verified` vs verified) | Read-back/verification receipt; honest status |
| 6 | Confirmation denied/expired | Broker status | 3 | No retry; blocked receipt with `confirmation_id` | 0 | Confirmation expiry | States declined/expired | Blocked receipt; no execution |
| 7 | Permission/capability/taint refusal | Gate result | 3 | No retry; security audit event | 0 | Immediate | Clear refusal; no data sent | Blocked receipt + audit chain |
| 8 | Model load failure / unavailable | Residency probe/load error | 1 then 4 | Retry load within budget; if unavailable, fallback chain only when not violating pinned model; if none, class 4 | Bounded attempts within deadline | Load counted against turn deadline | Explicit unavailable/load-timeout, not silent swap | Health probe shows not loaded; routing `applied`/reason recorded |
| 9 | Model returns malformed output or repeated tool-call failure | Validation/parse failure, verifier check, repeated failure count | 1 then 2 (retry at MAIN) | One bounded retry/recovery; route retry to MAIN if fast lane malformed; never fake success | ≤ 1 recovery attempt (existing coordinator pattern) | Step/turn deadline | If unresolved, explicit failure/partial | Outcome records recovery + verification |
| 10 | Residency swap thrash / memory pressure | RAM headroom probe, repeated load/evict counts | 1 -> 4 for escalation | Serialize loads; evict non-preferred; refuse escalation under pressure with typed error; never change `MEASURED_OFFLOAD` | No automatic model-placement retries | Load deadline | Escalation not granted reason | Residency snapshot; error category |
| 11 | STT/TTS transcribe/synthesise failure | Backend exception/timeout | 1 then 4 | One bounded in-turn retry within capture/playback budget; if persistent, disable voice turn with clear stage failure; existing `cuda -> cpu` fallback in STT remains | ≤ 1 per turn; consecutive limit then disable | Stage budget | Voice/UI states the stage failed (no transcript/reply fabricated) | Stage outcome + `LoopStats`/snapshot counters |
| 12 | Audio device disconnected/unavailable | Device open/read/write error; wake heartbeat/state | 1 -> 4 | Release device lease; stop capture/playback for active turn (cancel turn, no late audio); attempt reopen with bounded backoff; if device gone, disarm voice mode cleanly; never spin | Bounded reopen attempts (e.g. 2–3 with backoff), then class 4 | Reopen timeout (per attempt and total) | Clear message/status: microphone/speaker unavailable, voice disarmed; CLI `wake status` reflects state | Device health re-probe; no orphan playback; lease released; state file shows disarmed/reason |
| 13 | Broker subscriber slow/disconnected | Queue high-water, write error | 1 | Drop latency events, flag snapshot required; remote disconnect cleaned up | N/A | Subscriber stall bound | Client reconnects and sees snapshot | Terminal state preserved in session snapshot |
| 14 | Memory extraction failure/queue pressure | Worker exception, queue depth | 1 (background) | Backoff retry; drop oldest low-priority under pressure; request path unaffected | Bounded background retries | Background job timeout | None unless extraction disabled/persistent failure surfaced in diagnostics | Queue counts; no duplicate extraction (dedup by turn) |
| 15 | Server/worker shutdown with active work | Shutdown hook | N/A (expected) | Stop accepting; signal cancel to active turns; release leases; existing grace/drain bounds; force stop survivors and warn | N/A | Existing 0.25 s grace / 10 s drain (S); runtime grace configurable | Client sees disconnect/terminal error; no false completion | Leases released; no survivors (warn if any); journal marks in-flight interrupted |
| 16 | Process crash / kill mid-turn or mid-action | Startup recovery scan (journal, lease PID, stale lock, history) | 5 for corrupted journal/store; otherwise class 2 recovery of work | Clean dead leases (`WakeSessionRuntime` stale-lock path; runtime leases); mark in-flight turns interrupted; actions with possible effect require state verification before any new attempt; never auto-resume side effects | No automatic resume of side-effecting steps | Startup recovery bounded | On next interaction, honest report of interrupted work | Journal/receipt/verification consistency; integrity report |
| 17 | Stale agent tick lock | `updated_at` older than `_STALE_TICK_SECONDS` | 1 (existing behavior) | Overtake stale tick lock lazily; record metric; startup option clears stale running rows | Existing single overtake | 600 s existing; interactive threshold proposal separate | Diagnostics only unless agent result required | Agent status updated; no duplicate tick execution |
| 18 | Persisted data integrity failure (history DB, audit hash chain, memory file corrupt) | `integrity_report`, `verify_chain`, load error | 5 | Fail closed for that store; stop writes; preserve evidence; do not auto-delete/rewrite; notify user; explicit repair/restart path | 0 | N/A | Clear integrity failure with affected store | Integrity report after explicit repair; read-back |
| 19 | Cross-process duplicate voice owner / lease theft | Wake lock live-owner conflict; lease owner mismatch | 5 for ownership conflict; 3 for second starter | Second starter fails cleanly (existing behavior); runtime fence rejects events from non-owner; never kill a live owner automatically | 0 | Immediate | Starter told another session owns mic | Lock/state shows single live owner; fencing rejects stale session |
| 20 | Disk full / write failure on memory/action/journal | Write error / read-back fail | 4 (or 5 if journal/audit integrity affected) | Do not claim stored/succeeded; surface write failure; preserve in-memory state safely; no silent drop | 0–1 transient only | Immediate | Explicit "could not save/record" | Read-back failure recorded; user sees actual outcome |

---

## 6. Model failure recovery (detail)

- **Load failure**: count against turn deadline; retry within bounded budget;
  if it still fails, decision per routing policy: unavailable pinned model is
  an explicit error (no silent substitute); non-pinned uses documented
  fallback chain with `reason` recorded. Do not change placement/offload to
  "make it work".
- **Malformed output**: treat as failed output, not success; bounded retry at
  MAIN if fast lane produced malformed tool call/format; record category.
- **Generation hang / no token within deadline**: stage deadline cancels the
  request scope; in-flight engine call is fenced/orphaned with stream closed
  where the client supports it; turn fails honestly (no partial claimed as
  complete unless an explicit partial contract is defined).
- **Repeated step failure**: coordinator's existing one bounded recovery
  attempt/escalation remains; exhausted recovery yields an honest failure
  outcome with `recovery` details, not a fabricated final answer.
- **Health probe unknown**: treated as not warm; attempt with timeout; never
  assume loaded.
- **Model service restart** (Ollama): health probe fails -> class 1 within
  budget, then class 4/disable for interactive requests; no automatic
  start/kill of external services by this design; no touching the live
  `jarvis serve`/Ollama processes during implementation tests.

---

## 7. Audio device failure recovery (detail)

- Audio adapter owns capture/playback streams and reports device errors to
  the component registry. Detection includes open failure, stream read/write
  error, and wake session heartbeat staleness (existing 1 s heartbeat, 6 s
  stale threshold).
- On device error during a turn:
  1. Cancel/fail the affected stage/turn; no fabricated transcript, no
     late audio; stop playback immediately.
  2. Release the device lease (`WakeSessionRuntime` lock/state ownership) so a
     stale session cannot hold the mic; if the process exits, stale-lock
     handling already exists.
  3. Attempt bounded reopen with backoff only if the device is present;
     if not present, disarm voice mode cleanly and surface a clear message
     (class 4) with the reason.
  4. If the speaker fails mid-reply, stop TTS/playback and report "could not
     play audio"; do not claim the reply was heard; text surface may still
     display the reply where available.
- Half-duplex interlock and wake token FSM remain as-is; supervisor recovery
  must not resurrect a disarmed session (existing invariant).
- No threshold/STT/model/offload change on device failure. Physical
  verification of mic/speaker recovery is not claimed by this design; it
  requires the physical acceptance procedure.

---

## 8. Session recovery (detail)

- **Source of truth**: SessionHandle/TurnRunner state + journal; derived outputs
  (events, playback, deliveries) are not authority. Snapshot rebuild uses
  committed turns only.
- **Crash recovery**: startup scans leases/journal; dead-PID leases released;
  in-flight turns marked interrupted (`TURN_FAILED(reason=interrupted)` or
  equivalent); side-effecting actions marked unknown and require read-back
  verification before any new attempt; conversation context keeps only
  completed turns (no partial assistant text auto-committed).
- **Actor restart within process**: stateless broker subscribers/metrics
  restarted freely; stateful SessionHandle/TurnRunner mailbox recreated from snapshot with
  fencing; any old stage result arriving afterwards is rejected by
  `turn_seq`/session epoch check.
- **Voice sessions**: recovery must preserve the existing disarmed invariant:
  a session ended by stop/disarm/`jarvis wake stop` is not resurrected; a
  crash-recovered voice runtime requires explicit user re-arm (`wake assist`
  or equivalent), never automatic microphone takeover.
- **Cross-surface**: server/CLI session identity follows M9b contract; channel
  sender/session mapping preserved; conversation memory in the second channel
  store converges in P4 (not solved by supervisor).
- **User visibility**: when a session resumes or a previous turn was
  interrupted, the surface shows an explicit notice; no silent re-answer of
  an already-executed action.

---

## 9. Graceful shutdown (detail)

Ordered shutdown for runtime and host processes:

1. Stop admitting new work: surfaces reject new turns with a shutdown/busy
   error; scheduler/daemon stop scheduling.
2. Signal cancellation to active turns/actions/plans (M9b scopes) and stop
   starting dependent steps; confirmation pending records remain recorded as
   expired/blocked if not approved.
3. Stop background components: cancel/join inference workers within budget,
   close audio streams and release microphone/speaker lease, stop memory
   extraction (persist queue or drop per policy with counts), stop telemetry
   flush.
4. Join stage/components within grace; existing server timings
   `_MANAGED_SHUTDOWN_GRACE_SECONDS=0.25` (first quick stop) and
   `_MANAGED_SHUTDOWN_DRAIN_SECONDS=10.0` (drain) are respected and reused as
   defaults unless configured; after bounds, joined workers are reported
   (existing warning path) and remaining in-flight calls are orphaned, with
   their external tool processes/containers terminated where supported
   (existing container force-kill/cleanup).
5. Flush/close stores (history, session, memory) safely; do not claim a turn
   completed if it was canceled at shutdown; journal marks interrupted.
6. Release leases and write final lease/voice state (`stopped`); process
   exits with no background workers blocking forever (Daemon threads as
   today where applicable, but bounded join first).

Shutdown is idempotent and safe if invoked twice; repeating shutdown must not
error or corrupt stores. During this design mission, no live listener or
server is stopped; tests use fakes/subprocesses.

---

## 10. Stress scenarios and expected behavior

Each scenario must be written as a later repeatable test (fake engines/tools
where hardware isn't required); none is claimed tested here.

| Scenario | Behavior under design | Acceptance signal |
|---|---|---|
| **Long conversation** | Conversation memory bounded by Context Broker token budget; consolidation/compression or de-scoped per P4-3; memory extraction async with caps/TTL; no unbounded prompt growth; turn deadlines unchanged | Prompt tokens stay within budget; truncation digest counts; latency does not grow without bound across a long scripted session |
| **Repeated interruptions** | Latest-command-wins fencing; superseded turn yields no audio/output/action; not-started tools refused; in-flight non-interruptible work orphaned and counted; barge-in stops playback promptly; queues bounded (voice supersede policy) | Fault-injection: N rapid supersedes -> exactly one terminal completion for the latest turn, stale outputs dropped, orphan count matches non-interruptible calls |
| **Model loading failures** | Bounded load retry within deadline; health remains unknown/not-loaded; no silent model substitute for pinned; fallback chain recorded; class 4 after exhausted; no offload/config mutation | Fault-injected load failure -> typed error, routing reason recorded, `MEASURED_OFFLOAD` unchanged |
| **Memory pressure** | Admission concurrency enforced (default 1); load serialization; headroom check before load; evict non-preferred or refuse escalation; extraction drops low-priority; stalls/monitored queues degrade with snapshot warning | Simulated low-RAM probe -> refused escalation/load with typed error; no overlapping model loads; interactive turn still served or fails honestly |
| **Audio device disconnection** | Active turn canceled with no late audio; lease released; bounded reopen; if absent, voice disarmed cleanly; user notified; no resurrect of disarmed session | Fake device raising error -> turn canceled, playback stopped, lease released, state disarmed with reason; no orphan audio |
| **Concurrent requests** | Multiple sessions/turn actors; one mic/speaker lease; model admission queue with deadlines; broker per-session ordering; duplicate idempotency guard across turns; no global EventBus crosstalk | Concurrent scripted sessions -> each has correct session/turn outputs only (no cross-talk), admission concurrency respected, queue full returns typed busy/deadline, no interleaved session state corruption |
| **Tool timeouts** | Per-action deadline plus turn deadline; not-yet-started calls canceled; uncertain-effect writes verified before any retry; timeout reported honestly; dead subprocess/container cleaned where supported | Fake slow tool -> timed_out receipt, verification/unknown state recorded, no duplicate effect on retry, dependent steps skipped |
| **Application shutdown** | Stop admission, cancel active, stop audio/playback and release lease, bounded drain (0.25 s grace/10 s drain defaults), orphan survivors reported, stores closed, journal marks interrupted, idempotent | Shutdown during slow turn -> process exits within bound, lease released, no false TURN_COMPLETED, second shutdown safe, restart does not auto-resume side effects |
| **Broker slow consumer** | Bounded queues drop latency events, flag snapshot required; terminal state retained; producer never blocks | Slow fake subscriber -> producer latency unaffected, snapshot returns correct terminal state |
| **Crash mid-action** | Journal/lease scan on startup; dead leases cleaned; interrupted action requires verification; no auto retry of possible effect | Simulated kill/state files -> startup marks interrupted, action reported unknown until read-back, no duplicate execution |
| **Integrity failure** | Class 5 fail closed for affected store, evidence preserved, user notified | Corrupt history/audit fixture -> writes refused with integrity error, no silent deletion |

---

## 11. Comparison with existing implementation

| Concern | Existing (S) | Target (P) |
|---|---|---|
| Failure taxonomy | Tool/action focused categories (`core/failures.py`); coordinator recovery | Same categories plus five runtime classes mapped to them; supervisor selects action by class |
| Retry | Per-component: wake loop bounded, coordinator one recovery attempt, tool gates | One supervisor policy layer; budgets/deadlines recorded; no overlapping independent retry storms |
| Health/lifecycle | Wake heartbeat/lock, agent tick stale overtake, model health registry, no unified lifecycle | Component registry + heartbeats + ordered lifecycle + restart policy + snapshots |
| Resource monitoring | Ad hoc probes/known constraints (4 GB VRAM, 16 GB RAM) | Central headroom/queue/thermal degradation signals; read-only offload |
| Cancellation | Component-local; blocking calls not interrupted (2.0-71) | Supervisor enforces M9b deadlines/scopes and accounts orphans honestly |
| Shutdown | Server shutdown hook with 0.25 s/10 s bounds; wake lock release | Runtime-wide ordered shutdown reusing bounds + lease release + idempotence |
| Session recovery | Canonical session store; channel duplicate; no unified recovery | Snapshot/journal recovery from committed turns; no auto-resume side effects; disarmed invariant preserved |
| Audio recovery | Backend-level fallbacks (CTranslate2 cuda->cpu, TTS CPU fallback); device disappearance not centrally recovered | Device error -> cancel turn, release lease, bounded reopen, disarm + notify if absent |
| Observability | LoopStats/numeric telemetry, events, traces | RuntimeSnapshot + component health + orphan/retry/degrade counters, privacy-safe |

Dependencies (design order): P1 session contract/fencing/deadlines/leases;
P2 runtime actors/broker/admission + supervisor skeleton; P4 memory budgets and
residency; P5 action deadlines/idempotency/verification; P6 supervision, stress
and soak per roadmap. Nothing here changes current defaults or live processes.

---

## 12. Open questions

1. **Runtime grace/drain defaults**: keep existing 0.25 s / 10 s or configure
   per runtime host (desktop vs server)? Needs product decision.
2. **Interactive timeout thresholds**: current agent stale tick is 600 s;
   should interactive agent ticks/stages use shorter thresholds (e.g. matched
   to turn deadlines) with separate admin-tick handling? Requires tests and
   approval.
3. **Reopen policy for audio devices (F4 USER_APPROVED policy, 2026-12-18)**:
   during an active non-disarmed session, bounded recovery/reopen attempts are
   permitted; if recovery fails, disarm the relevant functionality and notify
   the user; never auto-rearm a disarmed session and require explicit user
   action to re-arm. Exact retry counts/backoff/timeouts remain
   measurement-dependent; implementation NOT AUTHORIZED; physical validation
   not performed.
4. **Actor failure recovery granularity**: which session state can be
   reconstructed purely from snapshot vs needs journal replay; decision affects
   how much work is discarded on actor crash.
5. **Background component disable policy**: after crash-loop limit, should the
   user be prompted to retry/re-enable or is restart on next explicit session
   start sufficient?
6. **Model service supervision (F3 USER_APPROVED policy, 2026-12-18)**: Jarvis
   may interact with Ollama via API, must not start/stop/restart the Ollama
   process by default, and must not modify OS/GPU settings; if the model
   service is unavailable, report the problem and require user intervention.
   Failure-class 4 reporting details and API load-request behavior remain open;
   implementation NOT AUTHORIZED.
7. **Memory headroom threshold**: exact RAM/VRAM headroom values while
   STT+TTS are resident — requires measurement, not guessed defaults.
8. **Retry budget numbers**: proposed values (§4.6) need fault-injection
   trial to avoid either slow hangs or premature failure; no defaults changed
   now.
9. **Orphan retention/audit**: how long orphan records are kept and whether
   they appear in `RuntimeSnapshot` permanently or only recent/relevant ones.
10. **Integrity repair flow**: user-facing repair/restore procedure for
    class 5 store corruption (no automatic rewrite proposed; explicit tooling
    needed later).

## 13. Risks

- **Supervision overhead/latency**: heartbeats/timers on a resource-constrained
  laptop could add CPU wakeups; keep them cheap and measure.
- **Retry storms**: multiple components retrying concurrently can thrash
  model/audio; central policy + admission required, not message-bus retries.
- **False recovery**: marking a component healthy on heartbeat while its
  dependencies are broken; health must include functional checks.
- **Cancellation assumptions**: treating threads as killable would recreate
  stale-audio/stale-action bugs; fencing/orphan accounting is mandatory and
  tested.
- **Over-eager auto-restart**: crash loops or auto-rearm of microphone after
  user disarm would violate user intent/privacy; disarmed invariant preserved.
- **Live-path interference**: tests or implementation touching the real wake
  listener/Ollama processes or changing thresholds/STT/offload without
  approval is explicitly out of bounds.
- **Privacy of supervisor state**: snapshot/telemetry must stay numeric/
  enumerated; no transcripts/prompts/audio/facts or device-identifying user
  content beyond what wake state already allowlists.
- **Unmeasured physical behavior**: device disconnect/reopen, barge-in timing
  and voice end-to-end recovery are not physically verified here; only the
  physical calibration procedure can claim them.

## 14. Acceptance criteria (later implementation)

- [ ] Component registry with lifecycle, heartbeats, health checks and
      privacy-safe `RuntimeSnapshot` exists; components start/stop in order and
      dependency failure disables dependents cleanly.
- [ ] Failure classes 1–5 are applied consistently; every retry/deadline/
      cancel path records class and outcome; no unbounded retry or wait.
- [ ] Failure matrix scenarios (§5) and stress scenarios (§10) pass with fake
      engines/tools/devices; no real hardware acceptance claimed from them.
- [ ] Cancellation/deadline propagation fences stale output; orphan accounting
      matches in-flight non-interruptible work; not-yet-started tools refused.
- [ ] Model failure recovery: load failures/timeouts/malformed output bounded
      and honest; pinned model never silently substituted; fallback recorded;
      `MEASURED_OFFLOAD` and thresholds unchanged; admission prevents swap
      thrash.
- [ ] Audio device failure: turn canceled without late audio, lease released,
      bounded reopen, disarm + notify when device absent; disarmed session
      cannot be resurrected; wake loop YELLOW — NOT READY constraints respected
      (no live listener modification).
- [ ] Graceful shutdown bounded and idempotent; active turns canceled
      honestly; stores closed; leases released; survivors reported; restart
      does not auto-resume side effects.
- [ ] Session crash recovery from journal/snapshot marks interrupted turns and
      unknown actions; read-back required before any new attempt; no partial
      assistant text committed as completed.
- [ ] Integrity failure fails closed with evidence preserved and no silent
      deletion/rewrite.
- [ ] Existing speech/server/channel/session/tool/security/history tests pass;
      new fault-injection tests cover each matrix row.
- [ ] No change to live processes, thresholds, STT models, model/offload
      defaults, or configuration in this design mission.
