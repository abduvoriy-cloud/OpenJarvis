# OpenJarvis Implementation Roadmap (Mission 8, expanded brief)

**Date:** 2026-12-18
**Status:** design only. This roadmap orders work by **architectural
prerequisite**, not by feature appeal. Nothing here is authorised for
implementation until its gate is satisfied. Existing defects, the Mission 3
session lock, Mission 4 privacy telemetry, Mission 6 measured offload values
and Mission 7 recovery behaviours are preserved constraints.

Companion documents:
[OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md](OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md)
and [OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md](OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md).

---

## 1. Sequencing principle

An architecture change is only safe once three things exist:

1. **Evidence** — the current behaviour can be measured and attributed
   (instrumentation, calibration, trace fields).
2. **Contracts** — a stable interface exists that both the old and new
   implementations can honour (session events, turn IDs, deadlines,
   cancellation, context budget, action receipts).
3. **Parity gates** — the old path keeps working until the new path passes
   automated, simulated-hardware tests, and any behaviour change to thresholds,
   STT or models is approved.

Therefore the roadmap starts with **measurement and truth** (no behaviour
change), then **contracts**, then **one runtime**, then **latency tactics**,
then **capability wiring**, then **scale**, and only last the **native
real-time adapter**. Every phase is independently shippable and reversible.

---

## 2. Phase overview

| Phase | Mission | Theme | Primary proposal | Behaviour change? | Exit gate |
|---|---|---|---|---|---|
| P0 | Mission 9a | Evidence, baseline, doc truth | prerequisite to all | No | New instrumentation + baseline + calibration run + doc corrections |
| P1 | Mission 9b | Session contract and turn lifecycle | B | No (adapter over current loop) | Contract tests; old voice loop runs through adapter unchanged |
| P2 | Mission 10 | Unified cognitive runtime skeleton | B | Partial (voice becomes a client) | Voice + CLI + server share one session runtime; parity tests pass |
| P3 | Mission 11 | Fast local path — endpointing, STT streaming, budgets, fast lane | A | Yes, gated | Calibrated capture; instrumented p50/p90; approval for any threshold/model change |
| P4 | Mission 12 | Context Broker: memory, compression, routing application | B + A | Yes, gated | Memory in voice under privacy budget; compression wired or claim removed; routing applied with disclosure |
| P5 | Mission 13 | Actions, tools, planning, deadlines, cancellation | B | Yes, gated | Verified tool use from voice; deadlines enforced; cancel latency target met |
| P6 | Mission 14 | Supervision, soak, proactive and channel scale | B | Internal | 50-turn soak; scheduler/channel/agent tests; no lock leaks |
| P7 | Mission 15 | Native real-time / multimodal adapter and optional cloud policy | C-ready | Only if adopted | Local candidate measured or explicit user opt-in; adapter passes same session contract tests |

---

## 3. Detailed phases and tasks

### P0 — Mission 9a: Evidence, baseline and truth (no behaviour change)

**Why first:** 2.0-62..68 cannot be resolved or measured without attribution
fields; 2.0-66 misleads readers; 2.0-67 leaves the fast-lane decision
unmeasurable; the user's calibration script has not been run.

| Task | Deliverable | Acceptance evidence |
|---|---|---|
| P0-1 | Instrument voice first-audio, per-stage timings, model name, prompt/completion tokens, `first_sentence_ms`, `player_start_ms` (fix 2.0-63) | Unit tests; diagnostics record contains fields with no content text |
| P0-2 | Split capture timing: mic-open → first speech frame; last speech → stop decision (fix 2.0-68) | Simulated audio tests + real calibration run |
| P0-3 | Wake endpoint timing marks (frame → decision) | Diagnostics fields; no threshold change |
| P0-4 | Run the user's `voice_calibrate.py` (with explicit user session) and record calibration output | Calibration report; no threshold edit |
| P0-5 | Correct stale offload/routing docs to CPU-only 4B with link to Mission 6 addendum (fix 2.0-66) | Docs diff only; offload table untouched |
| P0-6 | Measure `qwen3.5:2b` CPU-only and current-power-state GPU 2B/4B; record environment, throttling notes (fix 2.0-67) | Measurement note; no default changed |
| P0-7 | Add telemetry schema assertion test; verify privacy scan has no transcripts/prompts/raw audio | Tests pass; log scan clean |
| P0-8 | Re-baseline latency table on this machine (simulated audio only where physical unavailable) | Baseline document; every number tagged |

**Gate P0:** instrumentation fields populated on a simulated turn; calibration
evidence exists; doc correction done; 2B measurements recorded; no threshold,
STT, model or offload value changed. **Voice loop remains YELLOW — NOT READY**
until physical acceptance.

**Do not start P3 before P0 ships.** All latency work without attribution
would be guesswork.

---

### P1 — Mission 9b: Session contract and turn lifecycle (no behaviour change)

**Why second:** every later change (fast lane, memory, tools, cancellation,
native adapter) depends on one event vocabulary and turn identity.

| Task | Deliverable | Acceptance evidence |
|---|---|---|
| P1-1 | Define `Session`/`Turn` contract: events `speech_started`, `speech_stopped`, partial/final transcript, text delta, audio delta, tool start/result, response done/cancelled, error; fields for turn ID, deadline, cancel cause | Interface + schema docs; contract tests |
| P1-2 | Turn registry with fencing ("latest-command-wins") and deadlines | Unit tests: late results from superseded turns are dropped before speaking/acting |
| P1-3 | Cancellation token propagation through current engine calls (including streaming) and `stop` command; hard wall-clock wrapper per turn | Fault-injection tests with a fake slow engine; stop during in-flight call aborts within target |
| P1-4 | Playback queue abstraction with explicit client tracking (no assumption of vendor timing events) | Tests with simulated player |
| P1-5 | Adapter: run the current `AssistantLoop`/`LocalResponder` as a client of the contract without changing its behaviour | Existing speech tests pass unchanged; parity logs match |

**Gate P1:** old voice loop emits contract events; turn fencing/cancel tests
pass; no change in user-visible answers or thresholds.

---

### P2 — Mission 10: Unified cognitive runtime skeleton (Proposal B foundation)

**Why third:** removes the split brain structurally, while keeping the old
loop alive behind the adapter.

| Task | Deliverable | Acceptance evidence |
|---|---|---|
| P2-1 | Runtime core: async session broker with bounded queues, worker pools and supervision; EventBus retained for telemetry only | Load test; no handler blocks the producer |
| P2-2 | Dialogue Orchestrator chooses direct fast action vs LLM turn (via strategy), delegating to existing `JarvisAgent`/pipeline for full path | Tests: reminder/stop fast path; normal turn streams text/audio; complex turn reaches coordinator |
| P2-3 | Memory Actor wrapping `RequestMemoryProvider` + `MemoryService` (retrieval on request path, extraction async) | Mock retrieval tests; no posting of transcripts/audio; privacy fields only |
| P2-4 | Action Actor wrapping existing `ToolExecutor` (confirmations, receipts, rate limit, verification) | Existing tool/security tests pass; action policy shared by voice and CLI |
| P2-5 | Residency Governor owns warm model set/swap policy and exposes measured health; wraps existing residency probe (5 s TTL) | Tests with fake probe; no change to `MEASURED_OFFLOAD` |
| P2-6 | Strangler flag/env: old voice path and new runtime both runnable; default unchanged | Parity tests comparing responses/timings; rollback documented |

**Gate P2:** voice, CLI and server are clients of one runtime in test mode;
all existing tests pass; no model/threshold changed.

---

### P3 — Mission 11: Fast local path (Proposal A tactics; gated changes)

**Why after P0–P2:** needs instrumentation, cancellation and the runtime to
cut latency safely and measure it.

| Task | Deliverable | Acceptance evidence | Approval required |
|---|---|---|---|
| P3-1 | Model VAD strategy beside energy gate; trailing-silence policy with fallback to energy; no default change until P0-4 evidence | Simulated audio suite: onset, trailing silence, noise; old gate remains default until approved | Yes (threshold/VAD) |
| P3-2 | Streaming/partial STT decoding or incremental endpointing over the streaming contract | First-partial and final transcript timings; quality tests | Yes (if model/beam settings change) |
| P3-3 | Token-budgeted history (replace turn-count truncation, 2.0-64) + first-sentence brevity contract + hard spoken budget | Tests for follow-up retention and prefill bounds; outlier re-test | No (within current behaviour budgets) |
| P3-4 | Fast lane decision: `qwen3.5:2b` vs `4b` using P0-6 measurements; router decision explicit and disclosed | Trace shows `applied: true` with reason, or explicitly stays 4B; no silent swap | Yes (model default/offload) |
| P3-5 | Warm session preload bounded; first-turn latency target measured | Startup timing marks; no 84 s cold outlier in simulated warm test | Yes if keep-alive conventions change |
| P3-6 | Barge-in measurement and improvement within existing monitor, then streaming input if contract allows | Stop-to-silence measurement; simulated tests | Yes for UX policy change |

**Gate P3:** captured/turn metrics meet or beat targets in simulated harness
and (where available) a user physical run; calibration reviewed; no unapproved
threshold/model/offload change. Voice stays YELLOW until physical items clear.

---

### P4 — Mission 12: Context Broker, memory and routing truth

| Task | Deliverable | Acceptance evidence |
|---|---|---|
| P4-1 | Context Broker assembles system prompt, token-bounded history, memory, summaries and tool schema with one budget and digest | Unit tests: budget respected; digest contains counts/tokens only |
| P4-2 | Wire memory into voice under trust/status filter and size cap (2.0-65) | Tests: conflicted/superseded/untrusted excluded; diagnostics contain no fact text; retrieval p95 target |
| P4-3 | Wire `[compression]` strategies behind Context Broker **or** remove/de-scope the config claim with tests (OPEN item) | Config test proves `enabled`, `threshold`, `strategy` change observable behaviour; or docs/config deprecate it |
| P4-4 | Apply routing at request level with explicit disclosure (or scope tiered routing claim to step level) — closes 2.0-62 | Runtime decision traced; no silent user-model swap; tests |
| P4-5 | Make routing/health/offload docs match code with dated links | Doc tests / grep check |

---

### P5 — Mission 13: Actions, planning, deadlines and verification from voice

| Task | Deliverable | Acceptance evidence |
|---|---|---|
| P5-1 | Deadline + cancellation per plan step in coordinator; cooperative cancellation in engine/tools | Fault-injection: deadline yields explicit timeout answer; no orphan threads blocking session |
| P5-2 | Voice access to verified actions through Action Actor with confirmation broker (no bypass) | Simulated voice test: tool requires confirmation; receipt minted; unverified reported unverified |
| P5-3 | Expand deterministic fast paths only with tests; keep action confirmation policy | Security tests pass |
| P5-4 | Tool timeout bounds tuned with measurement (max 14 s observed); tool failure graded and surfaced honestly | Timeout tests; trace fields |
| P5-5 | Orchestrator long-tail budget: interactive deadline, downgrade/fallback path when exceeded | Trace p99 target; deadline/cancel cause recorded |

---

### P6 — Mission 14: Supervision, soak, proactivity and scale

| Task | Deliverable | Acceptance evidence |
|---|---|---|
| P6-1 | Supervisor: actor health, restart isolation, bounded queues, backpressure on server SSE/WS | Kill/restart tests; slow-consumer tests |
| P6-2 | 50-turn simulated-hardware soak across wake, turn, barge-in, cancel, confirmation, crash recovery | Zero lock leaks, zero deadlocks, bounded memory; reports labelled simulated |
| P6-3 | Agent/server concurrency hardening: tracked workers, cancellation of long agent runs, no duplicate side effects | Server/agent tests |
| P6-4 | Scheduler/channel integration with the runtime (event-driven dispatch where useful; keep polling only for background tasks) | Scheduler tests; no interaction with voice session lock |
| P6-5 | Reliability telemetry dashboard/query (local reports) with privacy-safe fields | Report generation tests |

---

### P7 — Mission 15: Native real-time / multimodal adapter (Proposal C, conditional)

**Preconditions:** P1 contract stable; P2–P6 complete; an explicit user
decision on local-only vs opt-in cloud.

| Task | Deliverable | Acceptance evidence |
|---|---|---|
| P7-1 | Measure any candidate local native speech-to-speech/multimodal model on this host; if none fits, do not adopt | Measurement note with hardware fit verdict |
| P7-2 | Implement native adapter behind the same `Session` contract (audio in/out deltas, VAD events, cancel, tool intents, playback queue) | Contract tests identical to cascade adapter |
| P7-3 | Turn-ID validation for delegated work; latest-command-wins across surfaces | Fencing tests |
| P7-4 | Optional cloud adapter: off by default, explicit opt-in per session, provider pricing checked and displayed, privacy disclosure, no default egress | Security/privacy tests; config defaults prove off |
| P7-5 | Remove or keep old cascade as fallback per measurement | Comparison report; user decision |

---

## 4. Dependency map (architectural prerequisites)

```mermaid
flowchart LR
    P0["P0 Evidence &amp; doc truth<br/>(M9a)"] --> P1["P1 Session contract<br/>(M9b)"]
    P0 --> P3["P3 Fast local path<br/>(M11)"]
    P1 --> P2["P2 Unified runtime<br/>(M10)"]
    P1 --> P5["P5 Deadlines &amp; actions<br/>(M13)"]
    P2 --> P3
    P2 --> P4["P4 Context/memory/routing<br/>(M12)"]
    P2 --> P6["P6 Supervision &amp; soak<br/>(M14)"]
    P4 --> P5
    P5 --> P6
    P6 --> P7["P7 Native adapter<br/>(M15, conditional)"]
    P3 --> P5
```

Hard prerequisites:

- **No latency work (P3) before P0** — unmeasured changes are prohibited.
- **No memory/tools in voice (P4/P5) before P1–P2** — otherwise the split
  brain gets a second ad-hoc path.
- **No native adapter (P7) before the session contract and delegated-work
  fencing (P1/P5)**.
- **Any threshold/VAD/STT/model/offload change** needs P0 calibration &
  measurement evidence **plus explicit approval**; Mission 6
  `MEASURED_OFFLOAD["qwen3.5:4b"]=0` stays untouched until then.

---

## 5. Mapping to existing defects (OPEN items)

| Defect | Closed by | Notes |
|---|---|---|
| 2.0-55 playback squeal | User physical run (not a code task here) | Remains pending; do not claim fixed |
| 2.0-56 latency pending physical re-test | P0/P3 + user physical run | Keep YELLOW until done |
| 2.0-62 voice ignores tiered router | P4-4 (with P2 runtime) | Explicit disclosed decision or scoped claim |
| 2.0-63 first-audio/prompt-token/model instrumentation gap | P0-1 | Prerequisite to all latency work |
| 2.0-64 turn-count history & late-session outliers | P3-3 | Token budget + measurement |
| 2.0-65 memory not wired to voice | P4-2 | Trust/size/privacy gates |
| 2.0-66 stale 4B num_gpu=33 docs | P0-5 | Doc-only |
| 2.0-67 2B CPU / current GPU unmeasured | P0-6 | Gate for P3-4 |
| 2.0-68 capture split & wake endpoint uninstrumented | P0-2/P0-3 | Prerequisite to capture/VAD work |
| OPEN `[compression]` unwired | P4-3 | Wire with tests or de-scope claim |
| New: split-brain voice vs full stack (2.0-69) | P1–P2 | Architectural |
| New: half-duplex turn loop / closed listener during turn (2.0-70) | P1-4, P2, P3-6 | Full-duplex is a contract capability; bounded delivery |
| New: cancellation not propagated / no hard wall-clock wrapper (2.0-71) | P1-3, P5-1, P6-3 | Needed for stop and deadlines |
| New: scheduling/background threads and sync EventBus not suitable as streaming backbone (2.0-72) | P2-1, P6-4 | Keep EventBus for telemetry |

---

## 6. Milestone acceptance summary (what "done" means)

| Phase | Automated evidence required | User-in-the-loop required | Behaviour change allowed? |
|---|---|---|---|
| P0 | Instrumentation tests, schema assertion, privacy scan, doc check | Calibration run; confirm measurements | No |
| P1 | Contract, fencing, cancel fault-injection, parity tests | No | No |
| P2 | Runtime load/parity tests; existing suites pass | Optional trial | No default change |
| P3 | Simulated audio suite, latency measurements, outlier re-test | Physical voice run; approval for threshold/STT/model | Only approved items |
| P4 | Context budget tests, privacy tests, config wiring tests | Optional | Yes (approved) |
| P5 | Fault-injection deadlines, tool confirmation/receipts, long-tail reports | Optional | Yes (approved) |
| P6 | 50-turn soak, supervision tests, scheduler/channel tests | No | Internal |
| P7 | Contract tests for native adapter, opt-in/off-by-default tests | Explicit local-vs-cloud decision; physical test if available | Conditional |

---

## 7. Risks, rollbacks and explicit non-goals

**Rollback:** every phase ships behind a runtime flag/adapter; the old voice
loop and CLI path remain runnable until the parity gate for the next phase
passes. No phase rewrites data stores destructively; schema changes require
migration tests (existing migrations conventions).

**Risks:** see the next-generation document §9. The two that most affect
ordering are (a) 2B quality/throughput not yet known — which is why P0-6 gates
P3-4, and (b) physical audio acceptance still pending — which is why no
document may mark the voice loop READY in the meantime.

**Explicit non-goals in this roadmap:** no commits/resets/checkouts; no
killing the user's live wake session or `jarvis serve`; no persistence of
transcripts, prompts, replies or raw audio; no change to the Mission 3 session
lock or Mission 4 privacy telemetry without their own tests; no change to
`MEASURED_OFFLOAD` values without measurement + approval; no claim of physical
microphone/speaker verification; no cloud service enabled by default; no
proprietary-internals claims about any vendor product.

**Immediate next action (P0):** ship the instrumentation fields and doc
correction, arrange the user's calibration run, and record the 2B CPU /
current-state GPU measurement. Only then is P3 latency work legitimate.
