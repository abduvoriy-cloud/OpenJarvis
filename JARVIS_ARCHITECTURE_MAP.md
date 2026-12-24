# JARVIS — Architecture Map

**Purpose.** A navigational map of the codebase as it exists at `debe666`, linking each subsystem to its authoritative design document so this file does not duplicate them.

**Does not replace:** [`docs/architecture/overview.md`](docs/architecture/overview.md), [`docs/architecture/security.md`](docs/architecture/security.md), [`docs/development/roadmap.md`](docs/development/roadmap.md). Those are the canonical design documents. This map records **where the code actually lives** and **where the implementation diverges from the documentation**.

---

## 1. Layering

```
┌──────────────────────────────────────────────────────────────────────┐
│ Interfaces        cli/          server/          frontend/  desktop/ │
├──────────────────────────────────────────────────────────────────────┤
│ Composition       system/  (JarvisSystem, SystemBuilder, wiring)     │
├──────────────────────────────────────────────────────────────────────┤
│ Primitives        intelligence/  engine/  agents/  tools/  memory/   │
├──────────────────────────────────────────────────────────────────────┤
│ Trust             security/  traces/  telemetry/  sessions/          │
├──────────────────────────────────────────────────────────────────────┤
│ Integrations      channels/  connectors/  mcp/  a2a/  speech/        │
├──────────────────────────────────────────────────────────────────────┤
│ Runtime           rust/ (PyO3)  +  _rust_bridge                          │
└──────────────────────────────────────────────────────────────────────┘
```

Design intent for the five primitives is in [`docs/architecture/overview.md`](docs/architecture/overview.md); per-primitive detail in `docs/architecture/{intelligence,engine,agents,skills,memory,learning,channels,query-flow,design-principles}.md`. **Read those first** — they are accurate about intent.

---

## 2. Subsystem map

| Subsystem | Code | Canonical doc | Implementation reality |
|---|---|---|---|
| **Intelligence** (model catalog) | `intelligence/` | `docs/architecture/intelligence.md` | Catalog + `IntelligenceConfig`; real. |
| **Engine** (inference backends) | `engine/` | `docs/architecture/engine.md` | 15 registered backends. Shared OpenAI-compatible normaliser in `engine/_openai_compat.py`; discovery in `engine/_discovery.py`. |
| **Agents** | `agents/` | `docs/architecture/agents.md`, `AGENTS.md` | 22 registered. `ToolUsingAgent` base; `OrchestratorAgent` default. `SimpleAgent`, `NativeReActAgent`, `NativeOpenHandsAgent`, `RLMAgent` confirmed by runtime source read. |
| **Tools** | `tools/` | `docs/architecture/skills.md` (partial) | 56 registered, all instantiable. `ToolExecutor` in `tools/_stubs.py` is the single dispatch chokepoint. |
| **Memory (facts)** | `memory/` | `docs/architecture/memory.md` | **Doc/code mismatch:** `memory/` is *only* fact extraction (`store.py`, `service.py`, `extractor.py`). Retrieval backends live in `tools/storage/`. |
| **Storage / retrieval** | `tools/storage/` | `docs/architecture/memory.md` | Where SQLite/FTS5, BM25, dense, hybrid, knowledge actually are. Trust filtering in `tools/storage/context.py`. |
| **Skills** | `skills/` | `docs/architecture/skills.md` | Executor + tool adapter; YAML/template loading with a security-aware loader. |
| **Learning** | `learning/` | `docs/architecture/learning.md` | Trace→mine→evolve loop; `_stubs.py` is ABCs only. |
| **Speech** | `speech/` | *(no architecture doc)* | 13 modules; STT/TTS discovery, `voice_io` capture/playback, HTTP routes in `server/api_routes.py`. |
| **Channels** | `channels/` | `docs/architecture/channels.md` | 30 registered messaging adapters. |
| **Connectors** | `connectors/` | *(no architecture doc)* | 41 read-only ingestion adapters. **Distinct from channels** but duplicates platform work (see §5). |
| **Security** | `security/` | `docs/architecture/security.md` | Scanner pipeline, guardrails wrapper, capabilities, taint, SSRF, signing. Doc describes *design*; see `JARVIS_SECURITY_ASSESSMENT.md` for the gaps. |
| **Traces** | `traces/` | `docs/architecture/query-flow.md` (partial) | `collector.py` builds traces; `store.py` persists with HMAC provenance. |
| **Telemetry** | `telemetry/` | `docs/telemetry.md` | Local metrics + **opt-in** PostHog analytics. |
| **Server** | `server/` | `docs/deployment/api-server.md` | 70 routes; auth middleware exists but is opt-in. |
| **CLI** | `cli/` | *(user-guide only)* | ~60 commands; `jarvis` entry point. |
| **System** | `system/` | `docs/architecture/overview.md` | Composition only — **not** OS integration. |
| **Rust** | `rust/crates/` | *(none)* | PyO3 bridge; `SQLiteMemory`, BM25, hardware probes. |

---

## 3. Request path (verified)

```
jarvis ask "…"
  └─ cli/ask.py
       ├─ resolve engine            engine/_discovery.py::discover_engines
       ├─ resolve agent             core/registry.py::AgentRegistry.create
       ├─ resolve tools             tools/registry + config gates
       ├─ optional memory inject    tools/storage/context.py::inject_context
       │     └─ filter_trusted_results(allow_legacy=False)   ← trust gate
       └─ agent.run()
            └─ ToolUsingAgent
                 ├─ engine.generate(messages, tools=…)
                 │     └─ engine/_openai_compat.py  (flat tool_call normalise)
                 └─ ToolExecutor.execute(ToolCall)      ← single chokepoint
                      ├─ rate limit
                      ├─ boundary guard
                      ├─ capability check   (skipped when capabilities.enabled=False)
                      ├─ taint check
                      ├─ confirmation       (refuses if non-interactive)
                      ├─ tool.execute()
                      └─ publish TOOL_CALL_END (+ verification payload)
```

Trace collection wraps this via `traces/collector.py`, subscribing to `AGENT_TURN_*` / `TOOL_CALL_*` on the `EventBus`.

**Critical architectural fact:** `ToolExecutor.execute` is the only place that gates tool execution. Anything that bypasses it (e.g. publishing events directly, calling `tool.execute()` directly) escapes every gate. This is the root of the C5 forgery finding.

---

## 4. Trust boundaries

| Boundary | Enforced by | Status |
|---|---|---|
| Tool dispatch | `tools/_stubs.py::ToolExecutor.execute` | Real, ordered gate chain |
| Capabilities | `security/capabilities.py` | **Off by default** (`capabilities.enabled=False`) |
| Confirmation | `tools/_stubs.py:440-450` | Real; refuses when non-interactive |
| File access | `tools/_paths.py::resolve_allowed_dirs` | Fail-closed (`[]` = deny all) |
| HTTP auth | `server/auth_middleware.py::AuthMiddleware` | **Opt-in**; installed only if `api_key` set |
| Bind safety | `auth_middleware.py::enforce_bind_safety` / `check_bind_safety` | Real; refuses non-loopback without key at the CLI, `create_app` and `run_server` |
| Memory recall | `tools/storage/context.py::filter_trusted_results` | Real filter — but writers must tag `trust` |
| Verification | `core/verification.py` | Normaliser exists; **no central resolver** |
| Trace integrity | `traces/store.py` (HMAC provenance) | HMAC valid, but attests forged events |

---

## 5. Known duplication and drift

| Issue | Detail |
|---|---|
| **Channels vs connectors** | Same platforms integrated twice with different behaviour: WhatsApp (connector parses exported `.txt`; channel uses Baileys bridge), iMessage (`connectors/imessage.py` reads `chat.db`; `channels/imessage_daemon.py` polls), Slack (608-line connector vs channel + daemon), Gmail (586-line connector vs 259-line channel). Only connectors are reachable from `jarvis connect`. |
| **Two embedders** | `tools/storage/embeddings.py` (`/api/embed`, `input`) and `connectors/embeddings.py` (`/api/embeddings`, `prompt`). Different Ollama APIs, no shared interface. |
| **Two session stores** | `sessions/session.py` (conversation) and `server/session_store.py` (channel sessions). Neither shares retention logic; both have uncalled expiry methods. |
| **`memory/` naming** | Package name implies retrieval; it is fact extraction only. Retrieval is `tools/storage/`. This mismatch is the direct cause of the `memory index` trust bug (a CLI author reasonably assumed `memory/` owned the write path). |
| **Stale module docs** | `tools/storage/_stubs.py:3-4` says *"Phase 2 will provide concrete implementations"* while `sqlite.py` is fully Rust-backed. |

---

## 6. Where to look for what

| Question | File |
|---|---|
| How does a tool get executed? | `tools/_stubs.py` (`ToolExecutor.execute`) |
| How is verification claimed? | `core/verification.py`, `tools/file_write.py:262-320` |
| How are traces persisted? | `traces/store.py` (`save`, `_row_to_trace`, HMAC at `:89-141`) |
| How are events published? | `core/events.py` (`_tool_executor_event_publisher:163`) |
| How is memory recalled? | `tools/storage/context.py` (`filter_trusted_results:76`, `inject_context`) |
| How is memory written? | `tools/storage_tools.py:100,336` (tags trust) vs `cli/memory_cmd.py:99-123` (**does not**) |
| How is auth decided? | `server/auth_middleware.py` |
| How are credentials stored? | `core/credentials.py:141-175` |
| How is the app assembled? | `server/app.py::create_app`, `system/builder.py` |
| How do engines normalise responses? | `engine/_openai_compat.py:158-172` |

---

## 7. Documentation gaps to close

1. **No architecture doc for `speech/`** — despite 13 modules and a wired CLI path.
2. **No architecture doc for `connectors/`** — despite 41 modules and OAuth flows.
3. **`memory.md` describes the wrong package** — it documents retrieval, which lives in `tools/storage/`; `memory/` is fact extraction.
4. **`AGENTS.md` is a user-facing guide, not an implementation map** — it accurately describes intent but not the trust gaps.
5. **`REVIEW.md` is PR-review instructions** — it must not be mistaken for a product assessment (it was, in earlier review rounds).
