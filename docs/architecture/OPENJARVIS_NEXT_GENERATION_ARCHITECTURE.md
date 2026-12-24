# OpenJarvis Next-Generation Architecture (Mission 8, expanded brief)

**Date:** 2026-12-18
**Status:** design only; no implementation. This document is intentionally
independent of the current implementation: components, algorithms and
execution models are evaluated as replaceable. Estimates are labelled;
measured figures carry the evidence tags defined in
[OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md](OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md).

---

## 1. Design principles

1. **One runtime, many surfaces.** Voice, CLI, server, channels and schedulers
   must be clients of the same cognitive runtime, not separate applications
   that share a model server.
2. **Streaming is the default contract.** Audio in, partial transcript,
   planning events, tokens, audio out, tool events and cancellation are all
   events on one session bus. Blocking request/response survives only as a
   convenience adapter.
3. **Local-first, privacy by construction.** No transcript, prompt, reply or
   raw audio is persisted by the runtime; diagnostics carry counts, timings and
   identifiers only. Cloud models, if any, are explicit, opt-in, disclosed and
   cost-labelled per call.
4. **Truth over fluency.** Receipts and verification evidence gate claims;
   unverified is reported as unverified; degradation is disclosed in metadata.
5. **Hardware honesty.** The target host is an RTX 2050 4 GB, ~16 GB RAM,
   i5-12450H, Windows. No architecture is accepted unless its working set fits
   that host and its performance claims are measured there.
6. **Replaceable algorithms.** VAD, endpointing, STT, model selection, context
   budgeting and planning are strategies behind interfaces, selected by
   measurement rather than legacy.
7. **Cancellation and deadlines are first-class.** Every session and step has a
   deadline and a cancellation token that reaches the engine call and the tool.
8. **Bounded state.** Every queue, history, context block and background store
   has a token/size/time budget and an explicit overflow behaviour.

---

## 2. Public reference designs (facts vs. proposals)

Only public documentation and public repositories are cited. Nothing here
claims knowledge of any vendor's proprietary internals.

| Source (public) | Public fact | What we take, and what we do not assume |
|---|---|---|
| OpenAI Realtime API documentation — Realtime conversations (`developers.openai.com/api/docs/guides/realtime-conversations`) | A Realtime Session is a stateful, event-based interaction over WebRTC or WebSocket. Client events and server events drive it: audio is appended as chunks (`input_audio_buffer.append`), the server emits `input_audio_buffer.speech_started` / `speech_stopped` / `committed`, responses stream as `response.output_audio.delta` plus transcript deltas, and `response.create` / `response.cancel` control generation. Sessions have a maximum duration (60 minutes as documented). | Adopt: stateful session, event vocabulary, streaming audio deltas, explicit speech-start/stop events, cancel as a protocol operation. Do not assume: that these events imply any particular internal model or algorithm. |
| OpenAI Realtime API reference (`developers.openai.com/api/reference/resources/realtime`) | The API is described as "stateful, event-based"; "native speech-to-speech" skips an intermediate text format for lower latency; simultaneous text and audio output is supported; function calling is available; the WebSocket transport is `wss://api.openai.com/v1/realtime`. | Adopt: the *contract* (session events, native speech adapter possible, text/audio duality). We treat native speech-to-speech as an **optional engine strategy** behind the same session interface, not a requirement. |
| OpenAI voice WebSockets guide (`developers.openai.com/api/docs/guides/voice-websockets`) | Public guidance describes that GPT-Live's primary WebSocket sends output audio without timing fields or an output-audio-done event; applications track playback in their own audio queue and use transcript timestamps for captions and backend events for delegated work. | Adopt: explicit client-side playback queue and explicit event tracking for delegated work. This is a public interface note, not a claim about internals. |
| Hugging Face `speech-to-speech` (public GitHub README) | An open low-latency voice agent built from open models: a cascade of VAD → STT → LLM → TTS, "each running in its own thread and connected by queues"; the server speaks the OpenAI Realtime protocol over WebSocket and WebRTC; per-response STT, LLM, first TTS audio and speech-to-audio durations are logged; backends are swappable. | Adopt: stage isolation with bounded queues is proven and fits Python; per-stage first-audio timing must be logged; swappable backends. Do not assume: that a cascade alone achieves conversational latency — it does not remove LLM prefill/decode cost. |
| OpenSkydive public READMEs (`github.com/Nexting-ai/open-skydive`, `github.com/wr-web/openskydive`) | An open-source voice harness for coding/computer-use agents: streams speech (optionally live audio clips) into an agent session; supports interruption during work; one public variant describes "latest-command-wins" preemption, replacing the turn ID before cancelling the old task so late replies cannot update the current proposal; another describes continuous screen-frame + microphone streaming to a policy gateway and local-VAD/turn-taking options. | Adopt: **latest-command-wins** with explicit turn IDs/fencing, and validation of late results against the current turn before acting or speaking. Treat these repositories as community/public descriptions of user-facing behaviour, not as vendor internals. |
| Secondary press description of OpenAI Skydive (Habr article, 2026-12-16) | A third-party article describes continuous screen video and system audio streamed to a cloud backend over WebRTC, with the model producing batches of commands while the user is still speaking, and the client checking that a command is still current before executing it. | Treated as **secondary, unverified reporting**, used only as design inspiration for speculative/concurrent execution with validation. Not relied on as a specification. |

**Separation:** the table's "public fact" column is documentation/reporting;
everything in §3–§8 is our own proposal for OpenJarvis.

---

## 3. Evaluation criteria

Scores are design judgments on a 1–5 scale (5 best), not measurements:

- **Latency potential** — achievable time-to-first-audio and total turn time on
  this host.
- **Hardware fit** — fits 4 GB VRAM / 16 GB RAM / CPU-only 4B reality.
- **Capability depth** — memory, tools, orchestration, verification.
- **Reliability & verifiability** — deterministic recovery, receipts, honest
  degradation.
- **Privacy / local-first** — data never leaves the machine by default.
- **Incremental deliverability** — can be built in small verified milestones
  without a flag-day rewrite.
- **Future extensibility** — supports a native speech-to-speech or multimodal
  engine later without re-architecting.
- **Operating cost** — local power/time and optional cloud spend.

Weights: latency 20 %, hardware 20 %, capability 15 %, reliability 15 %,
privacy 10 %, deliverability 10 %, extensibility 5 %, cost 5 %.

---

## 4. Three architectural proposals

### Proposal A — Maximum Local Performance ("Warm Turn-Taking Cascade")

**Concept:** keep the current turn-taking voice paradigm but aggressively
optimise every stage for this exact machine. It is the smallest credible step
from today.

**Shape:**

```mermaid
flowchart LR
    MIC["Microphone (continuous frames)"] --> EP["Streaming endpointing<br/>(model VAD + energy fallback)"]
    EP --> STT["Streaming/partial STT<br/>(faster-whisper, CPU int8)"]
    STT --> FB["Fast Brain: qwen3.5:2b<br/>(resident, CPU or measured GPU)"]
    FB -->|simple/urgent turn| TTS["Kokoro TTS<br/>(sentence streaming)"]
    FB -->|complex turn| DB["Deep Brain: qwen3.5:4b<br/>(CPU, resident swap policy)"]
    DB --> TTS
    TTS --> PLAY["Playback queue + barge-in"]
    MEM["Memory facts (0.6 ms)"] --> FB
    TOOLS["Deterministic action fast paths<br/>(reminders, stop, lookup)"] --> TTS
```

**Changes relative to today:**

- One warm session process: wake model, STT, fast brain, TTS preloaded and
  kept alive; the 4B remains CPU-only (`num_gpu=0` preserved) and is warm for
  deep turns.
- Streaming endpointing and partial STT replace "record 11 s, then transcribe
  2.4 s".
- Explicit token-budgeted history (not turn count), hard spoken-length budget,
  and a first-sentence brevity contract to the model.
- Measured fast lane (`qwen3.5:2b`) with an explicit, disclosed routing
  decision; no silent model swap.
- Deterministic action fast path expanded only where it can be verified by
  tests; memory retrieval wired behind a strict size/trust budget.
- No new runtime abstraction beyond bounded stage queues and cancellation.

**Strengths:** fits 4 GB / 16 GB; lowest migration cost; preserves the
working Mission 3–7 recovery design and privacy telemetry; easy to verify.
**Weaknesses:** remains half-duplex-ish; still no tools in the conversation
loop unless added by hand; the voice path stays separate from the full
orchestration stack; latency improvement is bounded by CPU generation speed.
**Hardware fit:** high. **Complexity:** low–medium. **Prerequisites:** 2B CPU
vs GPU measurement, VAD/endpointing calibration, instrumentation fields,
user approval for threshold changes.

### Proposal B — Advanced Modular Intelligence ("Cognitive Runtime")

**Concept:** make JARVIS one event-driven cognitive runtime with a streaming
dialogue session as the primary interface, and turn the existing subsystems
(memory, tools, router, coordinator, scheduler, channels) into supervised
actors/services behind durable contracts. Voice, CLI, server and channels are
all clients.

**Shape:**

```mermaid
flowchart TB
    subgraph Clients["Clients (all equal)"]
        V["Voice client<br/>(mic/playback adapter)"]
        C["CLI / chat"]
        W["Server / web UI"]
        CH["Channels / scheduler"]
    end
    subgraph Runtime["Cognitive Runtime (single process, async core + bounded worker pools)"]
        BUS["Session Event Bus<br/>(priority, backpressure, persisted checkpoints)"]
        DIAL["Dialogue Actor<br/>(turn IDs, VAD, barge-in, latest-command-wins)"]
        CTX["Context Broker<br/>(token budget, memory trust filter, compression)"]
        PLAN["Planner / Orchestrator Actor<br/>(steps, deadlines, parallel groups)"]
        ROUTE["Model Router + Residency Governor<br/>(measured capabilities, swap policy)"]
        ACT["Action Actor<br/>(ToolExecutor, confirmations, receipts, verification)"]
        MEM["Memory Actor<br/>(fact store, extraction queue, trust/status)"]
        WATCH["Supervisor + Telemetry<br/>(deadlines, cancellation, traces, health)"]
    end
    subgraph Engines["Inference pool"]
        E1["Local engine sessions (2B/4B/9B, warm)"]
        E2["Optional native speech/multimodal adapter"]
        E3["Optional opt-in cloud adapter (cost-disclosed)"]
    end
    V --> DIAL
    C --> DIAL
    W --> DIAL
    CH --> DIAL
    DIAL <--> BUS
    BUS --> CTX --> PLAN --> ROUTE --> Engines
    PLAN --> ACT --> Engines
    BUS --> MEM
    WATCH -.-> BUS
    WATCH -.-> Engines
```

**Key properties:**

- **Session contract:** every client opens a session with events equivalent in
  spirit to the public Realtime vocabulary (`speech_started`, `speech_stopped`,
  partial/final transcript, text delta, audio delta, tool start/result,
  response done/cancelled, error). Adapters may be synchronous internally.
- **Turn identity and fencing:** each user command gets a turn ID; a newer
  command supersedes an older one; late results from cancelled turns are
  dropped before speaking or acting (latest-command-wins).
- **Deadlines and cancellation:** each turn and each plan step carries a
  deadline and token propagated to engine and tool calls; stop takes effect
  within the target window.
- **Residency Governor:** one component owns "what is loaded where" with
  measured VRAM/RAM, model swap budgets and keep-alive; parallel steps only
  when safe for the resident model.
- **Context Broker:** single place that assembles system prompt, token-bounded
  history, memory (trust/status filtered), summaries/compression and tool
  schemas; emits a context digest (counts/tokens) to telemetry.
- **Memory Actor:** retrieval stays synchronous and fast (0.6 ms measured);
  extraction stays asynchronous; voice gets memory context under the same
  privacy rules as every other surface.
- **Action Actor:** wraps the existing `ToolExecutor` contract (confirmation
  broker, receipts ledger, verification, rate limits) so voice and server share
  one action policy.
- **Supervision:** bounded queues, crash isolation per actor/thread, retries
  only where `core/failures.py` allows, and one telemetry schema for all
  surfaces.

**Strengths:** unifies the split brain; preserves the best existing algorithms
(receipts, trust tiers, failure taxonomy, residency measurement, honest
degradation); supports memory/tools/orchestration in voice without double
implementing them; prepares cleanly for a native speech engine or multimodal
streaming.
**Weaknesses:** a real refactor; concurrency correctness (fencing, deadlines,
backpressure) is work; must be delivered incrementally or it becomes a
flag-day rewrite; still bounded by local CPU model speed.
**Hardware fit:** high if the runtime remains async core with small worker
pools and one resident model at a time. **Complexity:** high.
**Prerequisites:** contracts and instrumentation first; one canonical event
schema; tests for cancellation and fencing; migration adapters that let the
current voice loop and CLI run on the new bus from day one.

### Proposal C — Real-Time Native Intelligence ("Continuous Multimodal Session")

**Concept:** replace the text-mediated cascade with a native real-time
speech/multimodal model session: continuous audio (and optionally screen)
streaming, model-side turn detection, direct audio output, concurrent
streaming execution of delegated tool work, and full barge-in.

**Shape:**

```mermaid
flowchart LR
    MIC["Continuous mic + optional screen frames"] --> SESS["Realtime session<br/>(WebRTC/WebSocket-style, turn IDs)"]
    SESS --> NATIVE["Native speech/omni model<br/>(local if a small quantized model fits;<br/>otherwise opt-in cloud adapter)"]
    NATIVE -->|audio deltas| PLAY["Playback queue (client-tracked)"]
    NATIVE -->|tool intents / delegated work| DELEG["Delegated work runtime<br/>(turns, deadlines, validation)"]
    DELEG --> TOOLS["Tools with receipts + confirmation"]
    TOOLS --> SESS
    PLAY -. barge-in .-> SESS
```

Public facts used: stateful event sessions with streamed audio input/output
and cancellation (OpenAI Realtime docs); client-side playback queue because
output audio may arrive without timing/done markers (OpenAI voice WebSockets
guide); continuous streaming and turn-ID validation (public OpenSkydive
descriptions); "batches of commands while speaking" only as secondary
reporting.

**Strengths:** the only proposal that can reach sub-second, natural turn
taking; hears tone/inflection if the model supports it (public claim for
native speech-to-speech APIs); dramatically simpler external latency model.
**Weaknesses on this host:** the target hardware (RTX 2050 4 GB, CPU-only 4B
today) does not currently have a verified local native speech-to-speech model;
relying on a cloud service breaks local-first and adds per-minute cost and
privacy exposure (must be optional, explicit, disclosed); native models still
need tools, memory, verification and policies — so the surrounding runtime
must exist anyway (which is Proposal B's work); export/observability of
tool work remains application-managed.
**Hardware fit:** low today (unverified). **Complexity:** high.
**Prerequisites:** Proposal B's session contract and delegated-work runtime;
an engine adapter; an explicit user decision on optional cloud usage and
budget; measurement of any candidate local model before adoption.

---

## 5. Comparative decision matrix

Design judgment, 1–5 (5 best), weighted. "Hybrid" is the recommended
combination described in §6 and is scored for comparison.

| Criterion (weight) | A Warm Cascade | B Cognitive Runtime | C Native Real-Time | Hybrid (B + A + C-ready) |
|---|---:|---:|---:|---:|
| Latency potential (20 %) | 3 | 3 | 5 | 4 |
| Hardware fit (20 %) | 5 | 4 | 2 | 4 |
| Capability depth (15 %) | 2 | 5 | 4 | 5 |
| Reliability / verifiability (15 %) | 4 | 5 | 3 | 5 |
| Privacy / local-first (10 %) | 5 | 4 | 3 | 4 |
| Incremental deliverability (10 %) | 5 | 3 | 2 | 4 |
| Future extensibility (5 %) | 2 | 5 | 5 | 5 |
| Operating cost (5 %) | 5 | 4 | 2 | 4 |
| **Weighted total** | **3.85** | **4.05** | **3.30** | **4.35** |

Reading the matrix:

- A is the cheapest and safest, but it cements the split brain and cannot
  support tools/memory/orchestration in voice without ad-hoc additions.
- B has the best capability/reliability foundation and is future-proof, but
  alone it does not by itself guarantee conversational latency.
- C offers the best theoretical experience but is not deliverable or
  local-first on this hardware today and still depends on B's contracts.
- The hybrid wins because it takes **A's latency tactics**, **B's unified
  runtime and contracts**, and keeps the **session interface ready for C**
  (a native adapter) without committing to unavailable hardware or the cloud.

---

## 6. Recommended target architecture

**Name:** *Unified Streaming Runtime — fast local path, full-stack brain,
native-ready session contract.*

```mermaid
flowchart TB
    subgraph Edge["Edge clients"]
        MIC["Microphone / speaker adapter"]
        CLI["CLI / chat"]
        WEB["Server + web UI"]
        CHN["Channels / scheduler"]
    end

    subgraph Session["Session layer (contract)"]
        SC["Session contract<br/>(events: speech, transcript, tokens, audio,<br/>tool, turn, cancel, error)"]
        FENCE["Turn registry + fencing<br/>(latest-command-wins, deadlines, cancel tokens)"]
        PB["Playback queue abstraction"]
    end

    subgraph Brain["Cognitive runtime"]
        DLG["Dialogue Orchestrator<br/>(fast path + deep path)"]
        CTX["Context Broker<br/>(token budget, memory, compression)"]
        ROUT["Model Router + Residency Governor<br/>(measured health, swap policy)"]
        ORCH["Action/Plan runtime<br/>(coordinator, tools, receipts, verification)"]
        MEMS["Memory service<br/>(trust/status, async extraction)"]
        SUP["Supervisor + telemetry<br/>(privacy-safe traces, health, budgets)"]
    end

    subgraph Pool["Engine pool"]
        FAST["Fast lane<br/>(qwen3.5:2b, measured location)"]
        DEEP["Deep lane<br/>(qwen3.5:4b CPU=0 layers; 9B background only)"]
        S2S["Native speech/multimodal adapter<br/>(future, optional)"]
        CLOUD["Opt-in cloud adapter<br/>(disclosed, cost-labelled)"]
    end

    MIC --> SC
    CLI --> SC
    WEB --> SC
    CHN --> SC
    SC --> FENCE --> DLG
    DLG --> CTX
    CTX --> ROUT --> FAST
    ROUT --> DEEP
    DLG --> ORCH
    ORCH --> ROUT
    ORCH --> MEMS
    SC --> PB
    DLG --> SUP
    ORCH --> SUP
    MEMS --> SUP
    SC -. optional .-> S2S
    S2S -. optional .-> CLOUD
```

**Design decisions:**

| Concern | Decision | What it replaces / preserves |
|---|---|---|
| Dialogue flow | One `Dialogue Orchestrator` per session that chooses fast vs deep path per turn from measured requirements | Preserves deterministic fast actions (`stop`, reminders) and the direct streaming sentence pipeline; replaces the hard split between `LocalResponder` and the pipeline |
| Session contract | Event-based, transport-independent, with turn IDs, deadlines, cancellation and playback queue | Replaces ad-hoc callbacks between loop, responder, TTS and barge-in; enables future native adapter |
| Context | Single `Context Broker` with token budgets, trust-filtered memory, and wired compression strategies | Fixes 2.0-64/65 and the unwired `[compression]`; keeps `RequestMemoryProvider` trust semantics |
| Actions | Voice and other surfaces share the existing Action runtime (`ToolExecutor`, confirmation, receipts, verification) | Preserves the strongest reliability mechanism; enables verified tools from voice |
| Latency | Fast lane + measured residency governor + streaming endpointing/STT + first-sentence budget | Extends existing streaming TTS; requires calibration evidence before threshold/STT changes |
| Concurrency | Async core with bounded worker pools; actor supervision; no synchronous event handlers on hot paths | Replaces scattered thread-per-run and polling threads where they touch sessions |
| Memory | Retrieval on request path (fast, budgeted); extraction async; no transcripts persisted | Preserves privacy telemetry and trust tiers |
| Models | Local-first with measured offload table (4B=0 preserved); router applies decisions with disclosure on the session fast path; 2B/9B roles by measurement | Replaces "advisory only + voice ignores router" with one explicit policy |
| Telemetry | One schema for all surfaces: first-audio, stage durations, model, prompt/completion tokens, cancellation cause, privacy-safe counts only | Fixes 2.0-63/68 |

**What is explicitly replaced or retired:** the separate `LocalResponder`
engine-call path as the *only* voice brain; `turn-count` history truncation;
the synchronous EventBus as a streaming backbone (it may remain for
telemetry); dead compression strategies or their unwired config claim; voice's
bypass of routing, memory and tools.

**What is explicitly preserved:** Mission 3 session lock and wake state
machine; Mission 4 privacy telemetry; Mission 6 `MEASURED_OFFLOAD["qwen3.5:4b"]
= 0`, 2B=25, 9B=20 until re-measured; Mission 7 recovery/fencing behaviours;
receipts ledger, trust tiers, failure taxonomy, residency probe, confirmation
policy, audit log.

---

## 7. Hardware and model strategy

### 7.1 Hardware reality (measured or documented)

- GPU: RTX 2050 4 GB (laptop, power/thermal capped; Mission 6 measured
  throttling and 4B on GPU at 3.4–3.9 tok/s vs 10.7 tok/s CPU-only).
- CPU: i5-12450H, 8 cores / 12 logical.
- RAM: ~16 GB.
- OS: Windows.
- Live today: `qwen3.5:4b` resident at 100 % CPU, context 16384, ~3.7 GB.
- Installed models: `qwen3.5:2b`, `qwen3.5:4b`, `qwen3.5:9b`.

### 7.2 Model roles (proposed; no change without measurement + approval)

| Role | Model | Placement | Rules |
|---|---|---|---|
| Fast lane / voice default | `qwen3.5:2b` | **Measure CPU-only vs current-state GPU first** (2.0-67). Do not assume 46.4 tok/s — that was an unthrottled historical number. | Only adopted if measured tok/s and quality beat the current 4B path on this host; decision recorded. |
| Deep lane / complex | `qwen3.5:4b` | CPU-only, `num_gpu=0` (preserved) | Resident for deep turns; no double-residency with 2B unless RAM evidence allows. |
| Heavy/offline | `qwen3.5:9b` | CPU only, background/optional | Not on the interactive critical path (307 s trace exists); batch/offline summarization at most. |
| STT | faster-whisper `small.en`, CPU int8, beam 5 | Existing | Keep until calibration shows a measured alternative; streaming/partial use is a contract change, not a model swap. |
| TTS | Kokoro, `bm_george` | Existing | Keep; measure first-chunk and playback separately. |
| Wake | OpenWakeWord | Existing | Threshold changes only with calibration evidence + approval. |
| Native speech / omni | none installed | Not on this host today | C-ready adapter only; adoption requires a measured local candidate. |
| Optional cloud | any provider | Off by default, explicit opt-in | Must be disclosed and labelled with provider pricing checked at the time; no transcripts sent by default; cost is the user's decision. |

### 7.3 Memory and VRAM budget (design targets, estimates)

- Keep one resident generative model at a time unless measured RAM headroom
  proves two context-16384 models fit without paging (16 GB RAM is shared with
  Windows, STT and TTS).
- Context size must be justified per role: voice turns do not need 16k context
  if token-budgeted history and memory fit in a smaller window; reducing
  context for the fast lane is a candidate win to test — **no change in
  Mission 8**.
- Keep-alive values (30 m / 5 m swap) exist; the Residency Governor should own
  them rather than each caller.
- Warmup policy: preload the models needed for the session at wake, bounded;
  avoid 84 s cold outliers on first user turn.

### 7.4 Measurement gates before any model/offload/threshold change

1. 2B CPU-only throughput and prompt prefill on this host.
2. 2B/4B current-power-state GPU vs CPU with release/fallback evidence.
3. Voice prompt-token count and prefill time per turn (with the new
   instrumentation).
4. STT endpointing and capture split; calibration script output reviewed.
5. Quality check of fast-lane answers vs deep lane on a fixed local prompt set
   (no transcript persistence).
Only after these and explicit approval may the offload table, VAD or model
defaults change.

---

## 8. Measurable performance and reliability targets

Current values are measured (see diagnostic). Targets are **estimates /
goals**, not promises, and each names its measurement method. No target
requires changing a threshold before calibration and approval.

### 8.1 Speed targets

| Metric | Current (measured) | Target (estimate) | How measured |
|---|---|---|---|
| Wake decision latency (frame → decision) | 1.72 ms/frame median; endpoint unmeasured (2.0-68) | ≤ 5 ms/frame; wake decision timestamped | New marks in wake diagnostics |
| Capture after speech ends | Capture median 11.36 s, split unknown | ≤ 1.2 s trailing silence (calibrated VAD/energy, approval required); speech onset separate | Split diagnostics: mic open → onset, last speech → stop |
| STT for a typical 3–6 s utterance | 2.36 s median | ≤ 1.0 s with streaming/partials; else keep measured baseline | Per-stage timings |
| First audio after speech ends | 2.13–4.78 s in probe; median total flow 36.73 s | p50 ≤ 1.5 s, p90 ≤ 2.5 s | First `audio` chunk start timestamp in diagnostics |
| First sentence token | Not separated (2.0-63) | p50 ≤ 1.0 s on the fast lane | Token timestamps + model/prompt-token record |
| Voice reply generation | 21.11 s median | p50 ≤ 6 s, p90 ≤ 12 s (fast lane, token-bounded history, brevity contract) | Reply stage timing |
| Full voice turn | 36.73 s median | p50 ≤ 10 s, p90 ≤ 18 s | Sum of instrumented stages |
| Barge-in to silence | Unmeasured | ≤ 350 ms from speech detection to playback stop (estimate) | Playback queue timestamps |
| Stop command cancellation | In-flight non-streaming LLM not aborted | ≤ 1 s to cancel token propagation at engine; UI/voice stops promptly | Cancellation event timestamp |
| Orchestrator trace tail | p90 87 s, max 435 s | Per-request deadline (default ≤ 90 s p99 for interactive) with explicit timeout answer; no unbounded runs | Traces with deadline/cancel cause |
| Warm start / first turn after wake | Cold wake 17.9 s; warmup 3.0–3.8 s TTS, 3.5 s LLM | Preloaded session; first response ≤ 5 s after wake ready | Startup marks |
| Memory retrieval on request path | 0.6 ms median | ≤ 50 ms p95 with real data and token budget | Traces/digest |

### 8.2 Reliability targets

| Property | Target | Verification |
|---|---|---|
| Session lock ownership | Never leaked on any exit path; `arm()` in `try/finally`; no stale lock after crash recovery | Mission 7 tests + soak |
| Privacy | Zero transcripts, prompts, replies or raw audio persisted in diagnostics/traces; counts and IDs only | Automated log scan + privacy tests |
| Truthfulness | Any unverified action reported as unverified; degradations recorded in metadata | Receipt/verification tests |
| Cancellation | Every turn/step has a deadline and cancel token reaching engine and tool | Fault-injection tests with simulated slow engine |
| Turn fencing | Late results from superseded turns never speak or act | Concurrency/fencing tests |
| Manual confirmation | Consequential tools never bypass the confirmation broker | Security tests |
| Checkpoint/resume | Durable orchestration can resume or cleanly fail; no duplicate side effects | Durable tests + retry-safety |
| Telemetry completeness | Every completed turn has model, prompt/completion tokens, first-audio, stage timings, cancel/timeout cause | Schema assertion test |
| Schedules | 60 s polling acceptable for background tasks; no interaction with voice session lock | Scheduler tests |
| Soak | 50-turn simulated session: no deadlock, no lock leak, no unbounded memory growth | Simulated-hardware harness (no physical mic claim) |

**Explicitly not claimed:** physical microphone/speaker verification, speaker
squeal fix (2.0-55) or latency re-test (2.0-56) — those remain pending user
runs. Voice loop status stays **YELLOW — NOT READY** until then.

---

## 9. Risks and unresolved questions

| # | Risk / question | Severity | Mitigation / next evidence |
|---:|---|---|---|
| 1 | 2B quality is insufficient for voice answers, or 2B CPU is slower than 4B CPU | High | Measure 2B CPU/GPU throughput and run a fixed local quality comparison before wiring a fast lane |
| 2 | Threshold/VAD changes without calibration could regress capture (empty transcriptions, 20 s ceiling) | High | Calibration script + user approval before any VAD/threshold change; keep split telemetry |
| 3 | A local native speech-to-speech model does not fit 4 GB VRAM / 16 GB RAM | High | Keep native support as an adapter under the session contract; do not block the roadmap on it; optional cloud is explicit and disclosed only if user opts in |
| 4 | `jarvis serve` process (PID 26612) and wake loop may contend for Ollama and RAM | Medium | Residency Governor / single warm session process; user runs long-lived processes deliberately |
| 5 | Actor/runtime rewrite becomes a flag-day change | Medium | Incremental strangler approach via the session contract; keep current voice loop working until parity tests pass |
| 6 | Fencing/cancellation bugs cause wrong actions (e.g., stale tool result applied) | High | Latest-command-wins with turn IDs, validation before acting/speaking, fault-injection tests |
| 7 | Memory wiring leaks private facts to diagnostics or the wrong surface | High | Privacy-safe digests (counts/IDs), trust/status filters, automated log scan; keep Mission 4 privacy telemetry intact |
| 8 | Long-tail orchestration remains unpredictable | Medium | Deadlines, step budgets, timeout answers, trace fields, cancel cause |
| 9 | Unwired compression / advisory routing keep misleading users and docs | Medium | Roadmap Phase 0 doc correction; then either wire with tests or remove/de-scope the claim |
| 10 | Verification coverage is partial (unknown tools `not_verified`) | Medium | Extend verifiers per tool family; keep honest reporting |
| 11 | Tool timeouts (up to 14 s) and 211 s generations violate interactive budgets | Medium | Per-tool and per-turn deadlines with explicit timeout results |
| 12 | Physical audio issues (squeal 2.0-55, latency re-test 2.0-56) may mask code-level gains | High | User physical acceptance run after instrumentation lands |
| 13 | Privacy policy for optional cloud adapters | Medium | Off by default, explicit per-session opt-in, disclosure and cost label; no default egress |
| 14 | Test suite is broad but end-to-end product signal is thin | Medium | Add simulated-hardware session acceptance tests and telemetry schema assertions |

**Open question for the user:** whether a cloud speech-to-speech fallback is
ever acceptable as an opt-in convenience, or whether the system must remain
strictly local (which makes Proposal C only a future local-model adapter).
**Open question for the user:** priority ordering between latency (voice
responsiveness) and capability (agents/tools in voice) if the first
milestones must choose.
