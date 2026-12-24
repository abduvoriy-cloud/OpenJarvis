# OpenJarvis Full-System Diagnostic (Mission 8, expanded brief)

**Date:** 2026-12-18
**Status:** diagnosis only. No source, configuration, threshold, model or
offload value was changed in this mission. No dependency was installed and no
model was downloaded. Nothing was committed, reset or checked out. Every
number is either existing recorded telemetry (`M-physical` / `M-real`) or a
read-only measurement taken on this machine during the audit (`M-today`);
anything else is labelled **hypothesis** or **estimate**.

This diagnostic looks at the **entire OpenJarvis system**, not only the voice
module, against the JARVIS vision. It deliberately treats the current
architecture as replaceable: nothing below is preserved merely because it
exists.

Companion documents:

- [OpenJarvis Next-Generation Architecture](OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md)
- [OpenJarvis Implementation Roadmap](OPENJARVIS_IMPLEMENTATION_ROADMAP.md)
- [JARVIS Performance & Architecture Audit](jarvis-performance-architecture.md)
  (first Mission 8 pass: latency decomposition, dual-brain evaluation)

---

## 1. Method and evidence classes

| Tag | Meaning |
|---|---|
| **M-physical** | Measured on the real microphone/speaker path, from `~/.openjarvis/run/voice-diagnostics.jsonl`. Primary sample: session `336275e9` (2026-12-18, 10 completed turns). |
| **M-real** | Measured with the real local engine/STT/TTS models but no audio hardware (Mission 6 probe). |
| **M-today** | Read-only measurement or source inspection executed during this audit (no writes). |
| **P-doc** | Public, externally documented fact (vendor documentation or public repository README), cited in the next-generation architecture document. |
| **U** | Unresolved / not measured. |

What was inspected (all read-only): repository package inventory and line
counts, 838 test files, live configuration through `load_config()`, the voice
code path (`speech/_assistant_loop.py`, `_wake_runtime.py`, `_silence.py`,
`_barge_in.py`, `_voice_session.py`, `_voice_pipeline.py`, `faster_whisper.py`,
`kokoro_tts.py`), the full-system path (`system/`, `intelligence/pipeline.py`,
`agents/jarvis.py`, `agents/executor.py`, `orchestration/`,
`tools/_stubs.py`), memory, sessions, scheduler, channels, server, security and
telemetry packages, concurrency primitives across the tree, SQLite data
stores, trace aggregates, and live processes.

What was **not** done: no live microphone/speaker test, no model download, no
served request, no process kill, no config write. The live `jarvis serve`
python process and the user's Ollama server were left untouched.

---

## 2. Full-system diagnosis

### 2.1 What the system is (inventory)

OpenJarvis is a large, working framework, not a small voice assistant. The
tree under `src/openjarvis/` contains 34 Python packages (plus `__pycache__`).
Representative sizes (bytes / files, M-today):

| Package | Files | Bytes | Role |
|---|---:|---:|---|
| `agents` | 57 | 1,011,130 | Agent implementations, executor, manager, scheduler |
| `cli` | 61 | 792,969 | `jarvis` command surface (`ask`, `chat`, `serve`, `wake`, ...) |
| `tools` | 64+ | ~large | Tool implementations, executor stubs, confirmation broker |
| `speech` | 32 | ~0.7 MB | Wake word, capture, STT, TTS, assistant loop, voice session |
| `server` | — | — | FastAPI app, SSE/WS bridges, agent-manager routes |
| `channels` | 37 | 303,474 | Channel adapters and turn execution |
| `orchestration` | 13 | ~400 KB | Planner, router, residency probe, coordinator (168 KB), durable runs |
| `core` | 15 | 276,789 | Config, types, events, execution receipts, verification |
| `engine` | 19 | 245,124 | Ollama engine, async HTTP, offload table, discovery |
| `system` | 7 | ~70 KB | `SystemBuilder`, `JarvisSystem`, `QueryOrchestrator` |
| `intelligence` | — | — | Model catalog and `IntelligencePipeline` |
| `memory`, `sessions`, `scheduler`, `security`, `telemetry`, `traces`, `learning`, `workflow`, `mcp`, `skills`, `vision`, `connectors`, `a2a`, `daemon` | — | — | Supporting subsystems |

Entry points (`pyproject.toml`): `jarvis = openjarvis.cli:main` and
`openjarvis-eval = openjarvis.evals.cli:main`. Tests: 838 `test_*.py` files
across the repository.

**Diagnosis:** the repository already contains most of a full personal-agent
platform: agents, planning, routing, tools, memory, scheduler, channels,
server, security, telemetry, traces and a wake-word voice loop. The central
problem is not missing pieces; it is that **the pieces are not one system at
runtime**.

### 2.2 Runtime topology and process model

There is no single runtime. Depending on how JARVIS is started, different
subsets of the machinery are live:

| Entry path | What runs | What is absent |
|---|---|---|
| `jarvis wake` (voice loop) | Wake listener → `AssistantLoop` → capture → faster-whisper → `LocalResponder` → Ollama streaming → Kokoro TTS → playback; barge-in monitor during playback | `IntelligencePipeline`, `OrchestrationCoordinator`, tiered router, memory retrieval, tools (except deterministic reminder fast path and a small web helper), `RequestMemoryProvider`, session store, telemetry traces |
| `jarvis ask` / `jarvis chat` | `QueryOrchestrator` / `JarvisAgent` → `IntelligencePipeline` → coordinator → specialists → engines/tools → memory context, traces, receipts | Wake/voice audio path |
| `jarvis serve` | FastAPI app, `AgentStreamBridge` (SSE), WS bridge, `AgentManager`, tracked daemon workers, `TaskScheduler` (60 s poll thread), `AgentScheduler` (1 s tick thread), memory service worker; persistent `qwen3.5:4b` in Ollama | Voice loop (separate process) |
| channels | `run_channel_turn` with session fencing | Voice loop |
| scheduler / agents | `TaskScheduler` and `AgentScheduler` background threads; agent tasks stored in `agents.db` | Few or no tasks configured |

**Diagnosis — split brain.** The voice assistant and the full JARVIS
intelligence stack are two different applications that share a model server
and some source modules. `LocalResponder` in `speech/_assistant_loop.py`
explicitly calls the engine directly and refuses non-local engines; it never
constructs `IntelligencePipeline`, `JarvisAgent` or the coordinator. The
richest capabilities (memory, tools, routing, verification, orchestration) are
therefore unreachable by voice, while the most latency-critical path (voice)
gets none of the context or routing benefit that already exists. Even the
"full stack" has an advisory routing layer: `IntelligencePipeline._route`
computes a routing decision but records `"applied": False` and leaves switching
to the coordinator at the per-step level.

### 2.3 Concurrency model (M-today inventory)

| Primitive | Hits | Files |
|---|---:|---:|
| `threading.Thread` | 64 | 36 |
| `ThreadPoolExecutor` | 39 | 18 |
| `ProcessPoolExecutor` | 1 | 1 |
| `asyncio.create_task` | 18 | 7 |
| `asyncio.gather` | 8 | 6 |
| `multiprocessing` | 0 | 0 |
| `queue.Queue` | 6 | 6 |
| `subprocess.Popen` | 26 | 14 |
| `subprocess.run` | 106 | 47 |
| `run_in_executor` | 4 | 2 |
| `asyncio.run` | 17 | 10 |

**Diagnosis:** the system is thread-first with an async island at the server
edge. The voice path uses a single background loop runner plus an
`AsyncLoopRunner` for streaming; the coordinator uses a `ThreadPoolExecutor`
(copy-context) with `max_parallel = 2`; the server bridges sync agent threads
into an asyncio queue with `asyncio.to_thread`; background work is spread over
a memory-service queue worker, two scheduler threads and tracked daemon
workers. There is no shared event runtime, no single cancellation domain, and
no actor supervision: every subsystem owns its own threads, locks and timeouts.
That is workable at current scale but makes cross-cutting cancellation
(`control stop` while a non-streaming LLM call is in flight), backpressure and
unified streaming hard to guarantee.

### 2.4 Configuration actually loaded (M-today, `load_config()`)

| Setting | Value |
|---|---|
| `agent.default_agent` | `jarvis` |
| `agent.max_turns` | `10` |
| `agent.tools` / `default_tools` | `""` (defaults applied: calculator, think, file_read, web_search) |
| `agent.context_from_memory` | `true` |
| `memory.backend` / default | `local` (sqlite) |
| `memory.context_top_k` / `context_max_tokens` | `5` / `2048` |
| `memory.db_path` | `C:\Users\i7\.openjarvis\memory.db` |
| `learning.routing.policy` | `tiered` |
| `security.enforce_tool_confirmation` | `true` |
| `scheduler.poll_interval` | `60` s |
| `intelligence.default_model` | `""` |
| `intelligence.temperature` / `max_tokens` | `0.7` / `1024` |
| `engine.default` | `ollama` |
| `speech` | `faster-whisper` `small.en`, CPU, `int8`, beam 5, `vad_filter=true`, hotwords `Jarvis`, `silence_threshold=500`, TTS `kokoro` / `bm_george` |

Voice-specific responder defaults (source): `history_turns=6` in the wake
builder, `LocalResponder` defaults `temperature=0.3`, `max_tokens=512`,
`spoken_budget_chars=480`, `think=false`. At ~19 ms/char for the CPU TTS
backend, 480 chars is roughly 9 s of speech.

### 2.5 Live state snapshot (M-today, read-only)

Installed local models: `qwen3.5:2b` (2.7 GB), `qwen3.5:4b` (3.3 GB),
`qwen3.5:9b` (6.6 GB). `ollama ps`: `qwen3.5:4b` resident, **100 % CPU**,
context 16384 — consistent with the preserved Mission 6
`MEASURED_OFFLOAD["qwen3.5:4b"] = 0`.

Processes: Ollama (PID 30540) and one python process (PID 26612, started 13:08,
command line not retrievable) were left untouched. No wake-session lock is
held (last session ended 12:49 with `end_reason: control stop`); stale
`wake-control.json` and `wake-session.json` remain in
`~/.openjarvis/run/`.

SQLite stores (row counts, read-only):

| Store | Contents |
|---|---|
| `traces.db` | 111 traces; 528 `generate` steps, 125 `tool_call` steps, 111 `respond` steps |
| `agents.db` | 1 managed agent, 0 agent tasks, 0 tasks |
| `history.db` | 2 operation receipts |
| `memory.db` | 0 documents |
| `knowledge.db` | 0 knowledge chunks |
| `scheduler.db` | 0 scheduled tasks |
| `approvals.db` | 0 pending actions, 0 permission memory |
| `audit.db` | 256 security events |

Trace latency aggregates (M-today from `traces.db`):

| Agent / model | n | Median | p90 | Max |
|---|---:|---:|---:|---:|
| `orchestrator` / `qwen3.5:2b` | 103 | 12.39 s | 87.18 s | 434.71 s |
| `jarvis` / `qwen3.5:2b` | 2 | 3.48 s | 3.46 s | 3.51 s |
| `jarvis` / `qwen3.5:4b` | 1 | 6.65 s | 6.65 s | 6.65 s |
| `jarvis` / `qwen3.5:9b` | 1 | 307.11 s | 307.11 s | 307.11 s |
| `simple` / `qwen3.5:2b` | 3 | 10.32 s | 10.32 s | 14.21 s |

Step durations: `generate` median 2.54 s (max 211.47 s), `tool_call` median
0.5 ms (max 14.03 s). The long tail is real: a single 435 s trace and a 211 s
generation are in the store.

Voice measurements from the first Mission 8 pass (`M-physical`, session
`336275e9`, n=10): capture median **11.36 s** (3.90–19.97 s), STT median
**2.36 s**, first chunk to TTS **3.92 s**, first-chunk synthesis 1.14–1.27 s,
reply generation median **21.11 s**, playback median **9.55 s**, total turn
median **36.73 s**. Wake scoring 1.72 ms/frame (cold load 17.9 s). Memory
retrieval via `RequestMemoryProvider` 0.6 ms median on the current empty
document store with 58 facts.

**Diagnosis:** the data stores show almost all *features* were built and tested
but are barely used on this host: zero documents, zero scheduled tasks, zero
agent tasks, two receipts. The traces that exist are dominated by slow
orchestrator runs on the 2B model, with a long tail that exceeds the user's
patience by an order of magnitude. This is a system with a deep feature
inventory and almost no end-to-end product signal.

### 2.6 Assessment against the vision (17-point scorecard)

Short labels below condense the vision dimensions used in the expanded brief;
the brief's full wording remains authoritative. Verdicts: **GREEN**
(implemented and evidenced), **YELLOW** (implemented but incomplete/not
verified on this host), **RED** (missing or failing the intent), **N/A** (not
applicable locally).

| # | Vision dimension (short label) | Verdict | Evidence |
|---:|---|---|---|
| 1 | Local-first, private-by-default execution | YELLOW | Voice restricts to local engines; Ollama local. Cloud engines/tools exist and require explicit selection; no claim of full egress audit. |
| 2 | Hands-free wake word | YELLOW | OpenWakeWord listener, session lock, wake diagnostics; physical acceptance pending, last session ended by control stop. |
| 3 | Natural spoken answers | YELLOW | Cascade STT → LLM → Kokoro TTS with sentence streaming; robotic pacing (reply median 21 s), single startup model. |
| 4 | Low end-to-end latency | RED | Median turn 36.73 s; first audible 2.13–4.78 s in probe; generation dominates. |
| 5 | Barge-in / interruption | YELLOW | Playback-time barge-in monitor sharing the STT backend; `stop` handling; listener closed for the rest of the turn; no abort of in-flight non-streaming LLM. |
| 6 | Continuous/full-duplex listening | RED | Microphone reopened only between turns; half-duplex interlock. |
| 7 | Personal long-term memory | YELLOW | Fact store with trust tiers, conflict/supersession, request memory provider, background LLM extractor; **not wired to voice**, `memory.db` 0 docs, 58 facts. |
| 8 | Real actions / tools with consent | YELLOW | 64 tool files, `ToolExecutor` with confirmation broker, capability policy, receipts, rate limiting; not reachable from voice; 125 tool_call steps recorded; 0 pending approvals today. |
| 9 | Right model for each task | YELLOW | Tiered/learned/heuristic selection, health-filtered `ModelRouter`; advisory at request level (`applied: False`), step-level in coordinator; voice ignores it (2.0-62); 2B CPU unmeasured (2.0-67). |
| 10 | Planning and multi-specialist orchestration | YELLOW | `JarvisAgent` → coordinator (plan, dependencies, parallel groups ≤ 2, verify, recover, synthesize, durable option); only 2 `jarvis` traces; degrades to direct answer. |
| 11 | Proactivity and scheduling | YELLOW | `TaskScheduler` 60 s poll, `AgentScheduler` 1 s tick, cron/interval/once, managed agents; 0 scheduled tasks configured. |
| 12 | Many interfaces / channels | GREEN | CLI, FastAPI server with SSE/WS bridges, 37 channel files, channels tests (35 files), MCP, SDK, A2A. |
| 13 | Reliability and recovery | YELLOW | Mission 7 fixes and 16 simulated-hardware tests; pre-existing retry/escalation/timeout logic in coordinator; control-stop does not abort in-flight non-streaming LLM; no hard wall-clock wrapper. |
| 14 | Verification and truthfulness | GREEN | Execution receipt ledger, tool verification receipts, failure taxonomy, verification digests, honest degradation metadata. |
| 15 | Observability and measurement | YELLOW | Traces, telemetry DB, energy/GPU monitor, diagnostics JSONL; voice lacks first-audio/model/prompt-token instrumentation (2.0-63), capture/wake endpoints missing (2.0-68), no prompt-token logging. |
| 16 | Security, permissions and audit | GREEN | Guardrails wrapper, scanner, confirmation enforced, capability policy, audit DB (256 events), SSRF protection, credential store. |
| 17 | Extensibility, learning and persistence | YELLOW | Skills, workflows, MCP, learned routing, sessions with consolidation/decay, processed sessions; `[compression]` registry unwired (OPEN); stale routing/offload docs (2.0-66). |

**Overall:** the vision is **partially realized in breadth and not realized
in experience**. The platform-wide capabilities are unusually complete for a
local project; the user-facing real-time experience is far from the vision,
and the two are not connected.

---

## 3. Complete architecture map

### 3.1 Subsystem map

```mermaid
flowchart TB
    subgraph Entry["Entry points"]
        CLI["jarvis CLI<br/>(ask, chat, wake, serve)"]
        API["FastAPI server<br/>(REST, SSE, WS)"]
        CH["Channels<br/>(run_channel_turn)"]
        SCHED["Schedulers<br/>(TaskScheduler, AgentScheduler)"]
        SDK["SDK / MCP / A2A"]
    end

    subgraph Voice["Voice subsystem (separate runtime)"]
        WAKE["Wake listener + lock<br/>(OpenWakeWord)"]
        LOOP["AssistantLoop + turn state machine"]
        CAP["Capture<br/>(RMS energy gate)"]
        STT["faster-whisper small.en<br/>(batch, CPU int8)"]
        LR["LocalResponder<br/>(direct engine + history/budget)"]
        TTS["Kokoro TTS<br/>(sentence streaming)"]
        PLAY["Playback + barge-in monitor"]
    end

    subgraph Core["Core runtime"]
        SYS["SystemBuilder / JarvisSystem / QueryOrchestrator"]
        PIPE["IntelligencePipeline<br/>(understand → retrieve → route → execute → verify → remember)"]
        JARVIS["JarvisAgent"]
        COORD["OrchestrationCoordinator<br/>(planner → schedule → verify → recover → synthesize)"]
        ROUTER["ModelRouter + residency probe + capabilities"]
        EXEC["AgentExecutor + specialists"]
        TOOLS["ToolExecutor<br/>(confirmation, receipts, rate limit, verification)"]
        MEM["Memory backends + FactStore + RequestMemoryProvider + MemoryService"]
        SES["SessionStore<br/>(consolidation, decay, fencing)"]
        GF["Guardrails / capability policy / audit"]
    end

    subgraph Infra["Infrastructure"]
        ENG["Inference engines<br/>(Ollama native HTTP, async streaming)"]
        TEL["Telemetry + traces + EventBus"]
        STORE[("SQLite stores<br/>traces, agents, memory, knowledge,<br/>scheduler, approvals, audit, history")]
        BUS["Background threads/workers"]
    end

    CLI --> WAKE
    WAKE --> LOOP --> CAP --> STT --> LR --> TTS --> PLAY
    PLAY -. barge-in .-> STT
    CLI --> SYS
    API --> SYS
    CH --> SYS
    SDK --> SYS
    SYS --> PIPE --> JARVIS --> COORD
    COORD --> ROUTER
    COORD --> EXEC --> TOOLS
    PIPE --> MEM
    SYS --> SES
    EXEC --> GF
    COORD --> ENG
    LR --> ENG
    STT -. no routing .-> LR
    SYS --> TEL
    PIPE --> TEL
    TOOLS --> TEL
    TEL --> STORE
    MEM --> STORE
    SES --> STORE
    SCHED --> BUS --> EXEC
    BUS --> MEM
    API --> BUS
```

### 3.2 Component responsibilities and evidence

| Layer | Components | Responsibility | Verified state / gap |
|---|---|---|---|
| **Entry** | `cli/`, `server/`, `channels/`, `sdk.py`, `mcp/`, `a2a/` | Expose JARVIS through terminal, web API/SSE/WS, chat channels and programmatic clients | Working; `server/stream_bridge.py` bridges sync agent threads to asyncio via `to_thread` + queue; agent-manager routes track daemon workers under a lock. |
| **Assembly** | `system/builder.py`, `system/core.py`, `system/orchestrator.py` | Build `JarvisSystem`, resolve engines/tools/memory, route a query | In-process pink 20th-century object graph; voice does not use it. |
| **Intelligence** | `intelligence/pipeline.py`, `understanding.py`, `router`, `health` | Prepare request (understanding, retrieval), advisory routing, execute, verify, remember | Routing is advisory (`applied: False`) by explicit design; memory write gated on verification. |
| **Agents** | `agents/jarvis.py`, `executor.py`, specialists (`simple`, `orchestrator`, research, operative, proactive, openhands/opencode, monitor, native_react/rlm...) | `JarvisAgent` plans and dispatches; executor runs agents with tools/memory/retries and persists task/checkpoint state | `JarvisAgent` degrades to direct answer on failure; `AgentExecutor` has retry helpers and thread-local toolkit; `agents.db` holds 1 managed agent. Only 2 `jarvis` traces exist. |
| **Orchestration** | `orchestration/coordinator.py` (168 KB), `planner.py`, `router.py`, `residency.py`, `durable.py`, `capabilities.py`, `consistency.py`, `relevance.py`, `memory_context.py`, `summary.py`, `permissions.py`, `research.py` | Plan steps, dependencies, parallel groups (bounded), model selection per step, verification, bounded recovery, synthesis, optional durable runs | `max_parallel=2`; `ThreadPoolExecutor` + `copy_context`; `_parallel_safe` limits parallel steps when a shared resident model would thrash; VRAM/loaded-model residency probe TTL 5 s; durable orchestration behind env `JARVIS_DURABLE_ORCHESTRATION`. |
| **Tools** | 64 files including `_stubs.py` (63 KB) | `ToolExecutor` with confirmation broker, capability policy, rate limiter, bounded verification timeout, operation receipts | `security.enforce_tool_confirmation=true`; 125 `tool_call` steps in traces (median 0.5 ms, max 14.03 s); receipts ledger is authoritative. |
| **Memory** | `memory/store.py`, `request_context.py`, `service.py`, `extractor.py`, backends (SQLite/FTS5 default, FAISS, ColBERT, BM25, hybrid) | Fact store with trust tiers (`auto`/`trusted`/`untrusted`), status (`active`/`conflicted`/`superseded`), document retrieval, LLM-backed background extraction | `RequestMemoryProvider` retrieves in 0.6 ms median; trust tiers and conflict reporting exist; `memory.db` 0 documents; not wired to voice (2.0-65); no embedding model measured. |
| **Sessions** | `sessions/session.py`, `compression.py`, `store.py` | Cross-channel sessions, consolidation (extractive, loss-reporting), decay, fencing | Consolidation and decay implemented; compression strategies registry-only dead code (`[compression]` OPEN). |
| **Speech** | 32 files | Wake detection, session lock, capture, STT, TTS, assistant loop, voice pipeline/session, diagnostics, telemetry | Semi-dual: `_assistant_loop.py` (103 KB) runs wake mode; `_voice_session.py`/`_voice_pipeline.py` provide the older single-shot voice path. `LocalResponder` isolated from the core stack. |
| **Engines** | `engine/ollama.py`, `offload.py`, `_http_async.py`, discovery | Local model execution over Ollama native HTTP with async streaming, keep-alive (30 min / 5 min swap), `num_ctx=16384` | `MEASURED_OFFLOAD["qwen3.5:4b"]=0`, 2B=25, 9B=20 preserved; live 4B 100 % CPU; offload documented with dated addendum. |
| **Learning** | `learning/routing/` (tiered, learned, heuristic, selection) | Choose models by task/requirements/policy | Policy `tiered`; request-level pipeline decision advisory; coordinator routes per step with health filter. |
| **Scheduling & proactivity** | `scheduler/` (task scheduler, store, tools), `agents/scheduler.py`, agents manager | Cron/interval/once tasks; agent ticks; managed agent state with stale-lock overtake | 60 s poll thread, 1 s tick thread; 0 scheduled tasks today. |
| **Security** | `security/` (guardrails, scanner, confirmation, capability policy, audit) | Scan inputs/outputs, enforce confirmations, authorize capabilities, audit | Enforced; `audit.db` 256 events; confirmation broker in tool executor. |
| **Telemetry / traces** | `telemetry/`, `traces/`, `core/events.py` | Instrumented engine wrapper, SQLite store, energy/GPU monitor, trace collector/store/analyzer, thread-safe pub/sub bus | Truncated long tail present; EventBus subscribers run synchronously in the publishing thread; voice fields incomplete (2.0-63, 2.0-68). |
| **Config** | `core/config.py` | Dataclass config with TOML defaults | Live values in §2.4; `generate_default_toml` / config tests exist. |

### 3.3 Persistence map (M-today)

| File / store | Written by | Contents / notes |
|---|---|---|
| `traces.db` | TraceCollector, InstrumentedEngine | Traces, trace steps, token/usage, tool calls; 111 traces now |
| `agents.db` | `agents/manager.py` | Managed agents, tasks, checkpoints, messages, channel bindings; 1 agent |
| `history.db` | receipts ledger (`core/execution.py`) | Operation receipts; 2 rows |
| `memory.db` | SQLite memory backend | Documents/FTS; 0 rows (local backend) |
| `memory_facts.jsonl` | FactStore | 58 facts |
| `knowledge.db` | Knowledge tools | 0 chunks |
| `scheduler.db` | TaskScheduler store | 0 tasks |
| `approvals.db` | Approval store | 0 pending |
| `audit.db` | Security audit | 256 events |
| `sessions` (SQLite) | SessionStore | Sessions with consolidation/decay; fencing |
| `~/.openjarvis/run/voice-diagnostics.jsonl` | Voice diagnostics | Privacy-safe per-turn events; session `336275e9` |
| `~/.openjarvis/run/wake-session.lock` / `wake-session.json` / `wake-control.json` | Wake runtime | No lock currently; stale JSON files remain |

---

## 4. Critical bottlenecks

Ranked by user-visible impact, with evidence class and what the data can
actually support.

| Rank | Bottleneck | Evidence | Why it matters | Root cause (not just the slow component) |
|---:|---|---|---|---|
| 1 | **LLM generation takes 21.11 s median per voice turn** | M-physical (`336275e9`), 4B CPU-only | Exceeds the whole target for a conversational turn; reply is mostly spent waiting | Single 4B model on CPU at ~10.7 tok/s with verbosity (`max_tokens=512`, ~480-char speech budget), no fast lane, no time budget, history grows unattended (2.0-64) |
| 2 | **Capture adds 11.36 s median** | M-physical; 3/10 turns near 20 s ceiling | User waits in silence before STT even starts | RMS energy gate with trailing silence; no streaming endpointing; timing not split (2.0-68) |
| 3 | **Wake → turn loop is half-duplex** | Source inspection | Listener closed for the entire turn; follow-ups need wake again unless session kept; barge-in limited to playback monitor | Turn state machine treats a turn as one long critical section; no always-on streaming input session |
| 4 | **Two brains, one host: voice bypasses the full stack** | Source inspection; 0 voice memory usage | Memory, router, tools, verification, orchestration and traces are absent from the most important surface | `LocalResponder` calls the engine directly; no shared session/runtime contract |
| 5 | **Long tail: p90 87 s, max 435 s (orchestrator traces)** | M-today `traces.db` | Occasional requests are effectively hung; user loses trust | Multi-step planning + verification + slow 2B/9B generations + tool timeouts up to 14 s; no hard wall-clock budget or global cancellation path |
| 6 | **Single-resident model and thermal-throttled GPU** | Live `ollama ps` 4B 100 % CPU; Mission 6 measurements | Parallel orchestration, dual-brain split and "streaming multimodal" all compete for one CPU model and a 4 GB VRAM GPU that throttles | Hardware constraint plus `num_parallel=2` with `_parallel_safe` guards; offload values frozen by measurement |
| 7 | **Cold starts: wake model 17.9 s, TTS warmup 3.0–3.8 s, LLM warmup 3.5 s (84.2 s cold outlier)** | M-real / M-today | First interaction after idle feels broken | Models loaded lazily per process; no persistent inference session or supervised warm daemon |
| 8 | **Unwired subsystems (compression, advisory routing, doc drift)** | Source inspection; OPEN items | Capability inventory overstates behaviour; users cannot rely on configured options | Integration deferred after component build; no end-to-end contract tests for wiring |
| 9 | **Measurement gaps hide regressions** | 2.0-63, 2.0-68 | Cannot optimize first audio, endpointing or prompt cost; cannot attribute GPU vs CPU | Diagnostics lack prompt-token/model/first-audio/capture-split marks; 2B CPU unmeasured (2.0-67) |
| 10 | **Cancellation does not cross boundaries** | Source inspection | A "stop" during a non-streaming LLM call does not abort the call; threads keep holding resources | No cooperative cancellation token threaded through engine calls, coordinator steps and server bridge |

---

## 5. Algorithm-level findings

These are findings about *how* the system computes, not just where it is slow.

**F-1. Capture is an energy gate, not voice activity detection.**
`speech/_silence.py` uses raw int16 RMS thresholds (`DEFAULT_SILENCE_THRESHOLD=500`,
adaptive floor minimum 90). It cannot distinguish quiet speech from a loud
fan; a fixed threshold is calibrated to the room. The source comments
acknowledge this explicitly. **Hypothesis:** a model VAD (or WebRTC/Silero
class) beside or instead of the RMS gate would shorten trailing silence and
stabilize capture in noise, but threshold/VAD changes require calibration
evidence and approval. STT already enables faster-whisper `vad_filter=true`,
which runs *after* the expensive capture, too late to end the turn.

**F-2. STT is batch-after-capture, not streaming.**
`faster_whisper.py` loads a model and transcribes the completed utterance
(beam 5, CPU int8, hotwords). Measured STT 2.36 s median; the first pass's
probe reported STT RTF from 0.10 to 1.29. Partial transcripts are not produced
during capture. **Finding:** endpointing latency and transcription latency add
serially; streaming/partial decoding or incremental endpointing would overlap
them, but it is not a config change — it changes the capture contract.

**F-3. TTS sentence streaming with one-chunk lookahead is the right shape, but
the first sentence is long.**
`LocalResponder` streams tokens through `SentenceStream` into `stream_into`;
Kokoro synthesizes first chunks in 1.14–1.27 s. ReplyBudget only *stops* at
480 chars; it does not constrain the first sentence or ask the model for
brevity explicitly beyond the prompt. **Finding:** time-to-first-audio is
governed mainly by time-to-first-sentence from a slow CPU model; first-chunk
synthesis is a smaller share.

**F-4. Voice generation uses fixed one-model inference with turn-count
history.**
`LocalResponder(history_turns=6, max_tokens=512, temperature=0.3,
spoken_budget=480)`. History is truncated by turns, not tokens (2.0-64), and
prompt tokens are not logged (2.0-63). Outlier first-audio turns late in the
session (7.8–17.2 s) are consistent with growing prefill on CPU; unproven
until prompt tokens are recorded. **Finding:** the context policy is a
turn-count heuristic, not a token-budget algorithm with measured prefill cost.

**F-5. Request-level routing is intentionally advisory.**
`IntelligencePipeline._route` computes requirements, filters candidates by
measured model health, runs `ModelRouter.route_from_ids(..., fallback_model=
self.model)`, records the decision, and sets `"applied": False` because
silently changing the user's model is judged more surprising than a mismatch.
**Finding:** either routing must become an explicit, user-visible contract
(applied with disclosure) or the "tiered routing" claim should be scoped to
the coordinator's per-step routing. Keeping both stories is why voice
(2.0-62) and docs drift.

**F-6. Coordinator planning is serial per plan, bounded-parallel per group,
with residency-aware safety.**
`OrchestrationCoordinator` plans, builds dependencies, executes ready groups
with a `ThreadPoolExecutor(max_parallel=2)` and `copy_context`, only when
`_parallel_safe` allows (a shared resident model makes "parallel" mostly
in-flight I/O/tool work). It verifies against tool receipts, retries a failed
step once with retry-safety classification from `core/failures.py`, escalates
if the outcome is unfounded, and falls back when planning fails. Durable
orchestration is optional via env. **Finding:** the algorithm is sound in
shape, but every LLM step pays 2–10 s on CPU and plan/verify steps multiply
latency. There is no per-request deadline budget that cancels remaining steps
or downgrades to a fast answer; and trace evidence is thin (2 `jarvis` runs).
Tool timeouts up to 14 s and 211 s generate outliers.

**F-7. Memory retrieval is cheap and trust-gated; memory *extraction* is an
LLM job.**
`RequestMemoryProvider` selects recallable facts (trust `auto`/`trusted` and
status `active`; conflicted/superseded excluded) with `top_k=5`,
`context_max_tokens=2048`; measured 0.6 ms on 58 facts. The background
`MemoryService` runs one queue worker; `extractor.py` is LLM-backed, so
extraction fluency scales with whatever model is configured and is not on the
request path. Documents in `memory.db` are zero. **Finding:** memory is
architecturally ready for voice; the blocker is wiring plus a strict privacy
and size budget, not speed. The trust/status model is a genuine strength worth
keeping.

**F-8. Verification is receipt-based and centralized.**
Tools mint operation receipts; the ledger is the single source of truth;
verification receipts are joined by `verification_receipt_id`;
unknown tools stay `not_verified`. The calculator/file_read have verifiers;
orchestration grades failed vs unverified vs verified. **Finding:** this is
the best-designed reliability mechanism in the codebase and should anchor the
next architecture's truth contract. Its weakness is coverage: tools without
verifiers remain honestly `not_verified`, which limits automated recovery.

**F-9. Residency probing and offload decisions are measurement-driven.**
`residency.py` probes VRAM/loaded models with a 5 s TTL; `offload.py` holds
dated measured values (4B=0 CPU, 2B=25, 9B=20). **Finding:** this is the right
principle to keep — no speculative offload. The gap is measurement coverage
(2B CPU, current GPU state; 2.0-67) and stale docs (2.0-66).

**F-10. Failure taxonomy and bounded retry exist; cancellation does not.**
`core/failures.py` classifies failures (transient vs deterministic) and guards
retry safety. The coordinator attempts one bounded recovery. But stop/cancel
is not a first-class signal through engine calls. `serve` tracks daemon
workers and the CLI uses `try/finally` for arming; Mission 7 fixed disarm
paths. **Finding:** recovery is turn-level and robust; interruption is
component-level only.

**F-11. Scheduling is polling-based, not event-driven.**
`TaskScheduler` polls every 60 s; `AgentScheduler` ticks every 1 s;
`MemoryService` blocks on a queue. `core/events.py` is an in-process
synchronous pub/sub bus (subscribers run in the publisher's thread). **Finding:**
this is fine for background tasks but cannot serve as a real-time streaming
backbone: event handlers can block producers, and there is no persistence or
priority.

**F-12. Session consolidation is extractive and honest; compression is dead
code.**
`SessionStore` has no model, so consolidation preserves a bounded loss
reporting trace and decay runs from `get_or_create`. `sessions/compression.py`
strategies (SessionConsolidation, RuleBasedPrecompression, TieredSummaries)
are registry-only, and `[compression]` config is never read (OPEN). **Finding:**
the codebase contains a designed context-compression layer that no runtime
path calls; either wire it behind a contract or remove the claim.

**F-13. Server streaming bridges sync and async by paying a thread per run.**
`AgentStreamBridge` pushes EventBus callbacks into an `asyncio.Queue` via
`loop.call_soon_threadsafe` and runs the agent in `asyncio.to_thread`. Agent
manager routes spawn tracked daemon threads with copied caller context.
**Finding:** correct and careful, but thread usage scales with concurrent
clients; cancellation and backpressure are not end-to-end (a slow consumer does
not stop the agent thread).

**F-14. Voice cleanup treats `stop` words and reminders as deterministic fast
paths, everything else as one LLM call.**
`LocalResponder._try_action` handles reminders without the model; `is_stop_command`
handles stop. The design reason is documented (ReAct on this hardware costs
66–98 s). **Finding:** this deliberate constraint is correct for today's
hardware; the next architecture should keep deterministic fast paths and make
their coverage explicit rather than pretending voice has tools.

---

## 6. Code–documentation drift and hygiene

| Drift | Evidence | Impact |
|---|---|---|
| `production-routing.md` L56/L74, `phase14-production-verification.md` L447/L460, `gpu-offload-optimization.md` L128/L324 still show 4B `num_gpu=33` | Source vs doc grep; defect 2.0-66 | Reader assumes GPU offload that the dated addendum and code (`0`) contradict |
| `JARVIS_DEV_PROGRESS.md` and `JARVIS_DEFECT_REGISTRY.md` are large living ledgers | Size inspected | Fine, but each mission adds entries; cross-links must stay accurate |
| Tiny placeholder/stub files (`_stubs.py` modules of 2–4 KB in several packages) | Inventory | Not defects; engine/agent/tool "stubs" are interface bases, but naming confuses new readers |
| Test count is large (838 files) but live data shows near-zero product usage | M-today stores | Unit confidence is high; end-to-end acceptance signal is thin |

---

## 7. What this diagnostic does not claim

- No physical microphone/speaker acceptance was performed; the voice loop
  remains **YELLOW — NOT READY** until the pending physical checks and the
  user's calibration run are complete.
- No performance estimate in the companion documents is presented as
  measured unless tagged `M-physical` / `M-real` / `M-today`.
- No claim is made about proprietary internals of any external product; the
  next-generation architecture cites only public documentation and clearly
  marks its own proposals as proposals.
- The live `jarvis serve` process (PID 26612), Ollama (PID 30540), the wake
  session lock design, privacy telemetry and the Mission 6 offload table were
  not modified.
