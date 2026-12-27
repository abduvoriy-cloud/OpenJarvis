# OJ-P26-M01 — Production readiness & hybrid intelligence assessment

- **Mission:** `OJ-P26-M01` — production readiness & hybrid intelligence assessment (read-only audit, post-v1.0)
- **Date (UTC):** 2026-12-27
- **Status:** `DONE` — assessment report delivered; **no source code, config, routing, or user data was modified**
- **Decision label:** `PRODUCTION_READINESS_ASSESSED_CONDITIONAL`
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P26-M01/20261227-101331/`
- **Supporting files:** `capability_scorecard.md`, `model_benchmark.json`, `model_benchmark.md`,
  `benchmark.log`, `daily_use_acceptance.json`, `daily_use_acceptance.md`, `manifest.json`

## Summary

This mission is an evidence-based, read-only production-readiness and hybrid-intelligence assessment of the
OpenJarvis fork at HEAD `2f52c7ac`. It combined (a) a fresh local model benchmark of `qwen3.5:2b`,
`qwen3.5:4b` and `qwen3.5:9b` on the owner's hardware, (b) a capability review across the required
production axes, (c) reconciliation of existing mission evidence (OJ-P19/P24/P25), and (d) a hybrid
routing architecture proposal built only on components that already exist in the repository.

**Bottom line:** OpenJarvis is **conditionally suitable for single-user local daily use** (personal security
profile, local Ollama models, all 16,212 backend tests and 168 frontend tests passing in OJ-P25), but it is
**not release-ready for distribution or shared / multi-user deployment**. A successful test suite is not the
same as a production-ready product: the audit found licensing/redistribution non-compliance, default
plaintext credential storage, an SSE exception-information leak, racy desktop verifier FAILs on healthy
machines, an under-sized vision probe timeout, unset production code signing, and security-assessment P0s
that have not been re-verified as closed.

Routing invariants were preserved and not changed: `qwen3.5:4b` is the blueprint's main daily model,
`qwen3.5:2b` fast lane is default OFF (explicit only), `qwen3.5:9b` is explicit-only with no automatic
preload, offload profile is `{"qwen3.5:2b":25,"qwen3.5:4b":0,"qwen3.5:9b":20}`, Ollama is local HTTP and
cloud is optional. Two observations are recorded but untouched: live `intelligence.default_model` is
`qwen3.5:2b` (not the blueprint's 4b), and the live config SHA-256 (`7c60d21c…`) differs from the OJ-P25
baseline (`ebb76273…`) for an unexplained reason.

---

## 1. Production readiness scorecard

Full evidence table: `capability_scorecard.md`. Condensed view:

| Area | Status | One-line reason |
|---|---|---|
| Backend (API/server) | PASS WITH NOTES | 16,212 tests passed (P25), live API OK; model field required vs WS fallback, placeholder endpoints, SSE leak |
| Frontend (web UI) | PASS WITH NOTES | 168 tests + build OK; upstream analytics/giveaway modal retained |
| Desktop (Tauri shell/installer) | PARTIAL | No live shell run; signing thumbprint unset; license metadata conflict |
| PWA / mobile web client | PASS WITH NOTES | Manifest + service worker 200 (P25); no fresh install/offline test |
| Startup / shutdown | PASS WITH NOTES | Live server + scheduler + wake running; digest job success; no whole-app timing |
| DB integrity / durability | PARTIAL | No WAL/FK pragmas in session stores; no periodic backup; no corruption/recovery test |
| Memory persistence | PASS WITH NOTES | user-scoped facts + trust metadata; live cross-restart recall not re-run |
| Voice stability | PARTIAL | Real ONNX wake, faster-whisper OK, P19 degraded+recovery; RMS VAD; live wake/barge-in not re-verified |
| TTS | PASS WITH NOTES | Real Kokoro WAV 142,844 B (P25); 35.2 s slow |
| Vision (OCR/VLM/camera) | PASS WITH NOTES | P24 live VLM QA + OCR probe 0.44–0.52 s; 4 s probe/300 s cache → transient DEGRADED; camera unverified |
| Computer control (desktop) | PARTIAL | Tools + verification exist; 2 doctor FAILs from racy full-desktop digest; no live session |
| Browser automation | PASS WITH NOTES | Playwright installed, CDP boundary accepted (P17); no live session in P26 |
| Agent orchestration & scheduling | PASS WITH NOTES | Scheduler digest runs daily; agents healthy; multi-step live not tested; /v1/skills placeholder |
| Gmail / email integrations | PASS WITH NOTES | Real Gmail digest live (P25 67.5 s / 46.0 s); OAuth Testing token expiry risk; channels not_configured |
| Error handling | PARTIAL | SSE raw exception text leaked to client; placeholders; hardcoded feedback stats |
| Security & permissions | PARTIAL | Personal profile OK, RBAC/pairing/audit present; default-install plaintext creds; P0 re-audit pending; A2A TLS optional |
| Licensing / distribution | FAIL | MIT vs Apache-2.0 conflict; no NOTICE/third-party licenses; Ollama sidecar unpinned/no license |
| Observability (doctor/status) | PARTIAL | 25 ok / 54 warn / 3 info / 2 fail (P25); 2 fails are false-positive racy digests; vision probe flaky |
| **Overall** | **CONDITIONAL** | Single-user local daily use with caveats; NOT release-ready for distribution/shared deployment |

---

## 2. Existing capability inventory

Everything below is present in the repository / live environment as audited; nothing was added or changed.

**Inference & engines**
- Local Ollama HTTP (`127.0.0.1:11434`) with installed models `qwen3.5:2b` (Q8_0, 2.68 GB),
  `qwen3.5:4b` (Q4_K_M, 3.32 GB), `qwen3.5:9b` (Q4_K_M, 6.55 GB), `nomic-embed-text:latest` (F16, 0.27 GB);
  all Qwen models report `completion, vision, tools, thinking`, context 262,144; benchmark ran at `num_ctx=16384`.
- GPU-offload profile in `engine/offload.py`: 2b=25, 4b=0 (CPU-only), 9b=20.
- `engine/cloud.py` `CloudEngine` supports OpenAI, Anthropic, Google, OpenRouter, AtlasCloud, MiniMax,
  DeepSeek, Codex providers; `engine/multi.py` `MultiEngine` (first-wins `_engine_for`, `duplicate_models`);
  `server/cloud_router.py` `get_provider`/`is_cloud_model` reads `OPENAI_*`, `ANTHROPIC_*`, `GEMINI_*`,
  `OPENROUTER_*` env keys; `engine/_discovery.py` probes engines in parallel; `cli/serve.py:449–536` wires
  CloudEngine + MultiEngine. **No cloud provider key is configured; cloud was not benchmarked.**

**Intelligence & routing**
- `intelligence/model_catalog.py`: local + cloud `ModelSpec` with `pricing_input`/`pricing_output`,
  `requires_api_key`, `min_vram_gb` (cloud entries include GPT-4o, GPT-4o-mini, GPT-5-mini and others).
- `intelligence/model_health.py`: `ModelHealthRegistry` (observe, cooldown, filter, latencies, snapshot),
  integrated with `intelligence/pipeline.py`.
- `learning/routing/{tiered_policy,selection,router,complexity}.py`: current tiered routing policy and
  complexity heuristics.
- `docs/architecture/INTELLIGENCE_ROUTING_DESIGN.md`: fast/main/deep-brain roles, escalation thresholds,
  residency governor — **design complete, implementation not started**.
- Live config: `intelligence.default_model = "qwen3.5:2b"` (drift from blueprint §5.2); fast lane
  `core/config.py:646 enable_fast_lane=False`.

**Server, API, security**
- FastAPI app: live `/openapi.json` 103 paths (P25); `/health`, `/v1/info`, `/v1/status`, `/v1/models`,
  `/v1/tools`, `/v1/agents`, `/v1/memory/*`, `/v1/speech/*`, `/api/digest*`, `/hud`, `/hud/full`,
  `/metrics`, `/v1/traces`, `/v1/live-status`, `/v1/channels/status`, PWA `/manifest.webmanifest`, `/sw.js`.
- OpenAI-compatible `/v1/chat/completions` (JSON + SSE) and WebSocket chat; `/v1/skills` (POST/DELETE) and
  `/v1/optimize/runs` are `not_implemented`/placeholder; `/v1/feedback/stats` hardcoded 0.
- Auth middleware (Bearer, signed WS subprotocol), bind safety (`enforce_bind_safety`), CORS allow-list,
  security profiles `personal | shared | server` (`core/config.py:1627–1710`), GuardrailsEngine scanners,
  rate limiter, audit logger, capability RBAC (`security/capabilities.py`), pairing store
  (`security/pairing.py`), approval store (`tools/approval_store.py`), data-boundary audit
  (`security/data_boundary_audit.py`), MCP manifests untrusted-by-default, A2A server/client with optional
  bearer token + TLS, code-interpreter AST filter + hardened subprocess (**not a sandbox**).

**Agents, tools, memory**
- Agents: ReAct / native agent builders, morning digest, proactive agent, managed agents (`/v1/managed-agents` 1
  "JARVIS EXP"), operator runtime with RBAC (disabled by default), TaskScheduler started by `jarvis serve`
  (`cli/serve.py:316`, call at 983; live `scheduler.db` proves the cron digest runs).
- Tools: capability matrix (P25) 94 advertised rows, 64 consequential, 30 read, 62 valid schemas; 40 tools can
  prove their effect; `enforce_tool_confirmation` used in 23 places; desktop tools, Playwright browser tools,
  vision tools, `digest_collect`, knowledge search, code interpreter.
- Memory: `memory/store.py` (955 lines) with `Fact.user_id` + user-scope filtering, trust metadata written
  by `cli/memory_cmd.py:110,132`; knowledge store + ingestion/sync pipeline (`jarvis connect --sync`).

**Speech & vision**
- STT: faster-whisper ready (doctor/P25 `/v1/speech/health`). Wake word: openWakeWord real ONNX model.
  VAD: RMS-energy (no Silero/WebRTC). TTS: Kokoro real synthesis (P25 35.2 s WAV 142,844 B), Piper backend path.
- Vision: Windows OCR via PowerShell WinRT (`vision/ocr.py`, default 25 s, probe 4 s, 15 s languages probe),
  VLM through provider (P24 live QA on `qwen3.5:4b` CPU-only), camera capture via WinRT PowerShell
  (`vision/capture.py`, shared deadline in `vision/service.py`).

**Connectors, channels, desktop, PWA**
- ~27 connectors auto-imported best-effort (`connectors/__init__.py`); missing optional deps silently present as
  "not configured". 30 channel modules with an honest `ChannelStatus` lifecycle (CONNECTED only after verified
  live inbound; DEGRADED with reason; DISCONNECTED). Live: Gmail worked (P25); `/v1/channels/status`
  `not_configured`. Cloud/Google SDK libs (`googleapiclient`, `google.auth`, `discord`, `slack_sdk`, `faiss`,
  `sentence_transformers`, `rank_bm25`) are not installed in the audit venv; `cryptography` is installed.
- Desktop: Tauri shell, updater (active, minisign pubkey), Ollama sidecar download script; Windows signing
  thumbprint unset, macOS ad-hoc `-`; `frontend/src-tauri/Cargo.toml` says MIT.
- PWA: installable mobile client (`e29b02bd`) with manifest + service worker; A2A node is a separate process.

---

## 3. Model benchmark comparison

Full details and per-test table: `model_benchmark.md` / `model_benchmark.json`. Run: 2026-12-27
10:01:43–10:06:15 (~272 s), host i5-12450H (12 threads), 16.87 GB RAM (~4.3 GB free), RTX 2050 4 GB,
`think=false`, `num_ctx=16384`, `temperature=0.0`, 3 warm perf runs, `keep_alive:0` unload verified
(`/api/ps` empty after each model).

| Model | Offload | Cold load → warm TTFT | Decode | RSS | VRAM | GPU util | Power | Quality (auto) |
|---|---|---|---|---|---|---|---|---|
| `qwen3.5:2b` | GPU 25 | 9.24 s → 0.12–0.29 s | 37.4–41.4 tok/s | 1.22–1.30 GB | 3155 MB | 92–94 % | 30–37 W | 8/10 |
| `qwen3.5:4b` | CPU-only | 7.64 s → 0.28–0.64 s | 10.2–10.4 tok/s | 4.26–4.48 GB | 0 | 0 % | 7 W | 10/10 heuristic (9/10 substantive) |
| `qwen3.5:9b` | GPU 20 | 13.90 s → 0.28–0.89 s | 9.7–9.8 tok/s | 4.28–4.50 GB | 3755 MB | 42–44 % | 21 W | 10/10 |

Quality highlights: all models passed logic, coding, instruction-following, multilingual_ru, tool-call
selection and long-context needle (8471). 2b failed `reasoning_math` only because it hit the 256-token cap
(`done_reason=length`) and failed Uzbek translation. 4b passed the keyword heuristic on translation but its
output ("Itizod divanda uyqoqda.") is a wrong translation; its CPU-only long-context TTFT was 25.65 s.
9b produced the correct translation ("Mushuk divanda uxlayapti."), complete everyday Uzbek reply, and the
fastest long-context prefill (3.31 s) — but fits with only ~290 MB VRAM headroom and stays explicit-only.

**"A larger model is automatically better" is not supported by the data**: 2b is 4x faster decode and is the
only low-latency interactive option but weakest on math/translation; 4b (default) has better reasoning but
slow prefill and a translation quality problem; 9b is highest quality here but heavy. Model choice must be
task-, cost- and latency-aware, not size-ordered. Cloud models were not benchmarked (no keys/cost approval).

---

## 4. Daily-use acceptance results

Full table: `daily_use_acceptance.md` / `daily_use_acceptance.json` (9 required scenarios).

- PASS WITH NOTES: general conversation, complex reasoning, coding, email summarization (real Gmail in P25).
- PARTIAL: voice (P19 degraded+recovery, live wake/barge-in not re-verified, RMS VAD, TTS 35 s), desktop
  understanding (P24 synthetic VLM QA only, racy doctor digest FAILs).
- NOT VERIFIED: research, memory retrieval (live recall), multi-step task execution (live agent loop).
- Resources: measured only for the 3 local models on one host (table above); cloud resources unknown.
- Mocked vs real: benchmark and P25 Gmail/TTS/HUD were real; the VLM QA used synthetic images; desktop/browser
  verifier evidence is from real snapshots; no fake-provider result is counted as a pass.

---

## 5. Hybrid architecture proposal (design only; nothing implemented)

This proposal reuses existing components and preserves blueprint §5.2 invariants. It does not change the
current default routing (local only, 4b main, 2b fast lane off, 9b explicit-only, offload 25/0/20).

### 5.1 Existing building blocks (already in repo)

| Need | Existing component |
|---|---|
| Model registry + cloud pricing/API-key metadata + VRAM requirement | `intelligence/model_catalog.py` (`ModelSpec`, `pricing_input`, `pricing_output`, `requires_api_key`, `min_vram_gb`) |
| Health monitoring, cooldown, latency snapshots | `intelligence/model_health.py` (`ModelHealthRegistry`), wired into `intelligence/pipeline.py`; `engine/_discovery.py` parallel probes |
| Cloud provider engines | `engine/cloud.py` (`CloudEngine`: OpenAI/Anthropic/Google/OpenRouter/AtlasCloud/MiniMax/DeepSeek/Codex) |
| Multi-engine routing / failover base | `engine/multi.py` (`MultiEngine`, first-wins `_engine_for`, `duplicate_models`), wired in `cli/serve.py:449–536` |
| Provider/key detection | `server/cloud_router.py` (`get_provider`, `is_cloud_model`, env keys) |
| Task complexity / tiered policy | `learning/routing/{complexity,tiered_policy,selection,router}.py` |
| Design for fast/main/deep roles + residency governor | `docs/architecture/INTELLIGENCE_ROUTING_DESIGN.md` (design complete, implementation not started) |
| Privacy/egress boundary checks | `security/data_boundary_audit.py` |
| Routing invariants / fast-lane default | `core/config.py:646 enable_fast_lane=False`, `engine/offload.py`, blueprint §5.2 |

### 5.2 Gaps to close

1. No user-selectable **mode** (`LOCAL` / `HYBRID` / `CLOUD`) in config, API or UI; today routing is local
   default + explicit model.
2. No single routing decision that weighs task complexity, observed latency, model health, price and privacy,
   and no per-request explanation.
3. Cloud credentials and health probing are not integrated into the same health/cooldown registry as local
   models; cloud fallback chains are not policy-driven.
4. No cost guardrails/budget caps and no cloud-call disclosure to the user (provider/model/cost) in API
   responses, traces or UI.
5. Memory/context egress to cloud is audited statically (`data_boundary_audit.py`) but not enforced by a
   per-request privacy gate.

### 5.3 Proposed modes and routing decision

- `intelligence.mode` config enum, default **`local`**:
  - **LOCAL**: only local Ollama models; zero cloud egress regardless of query.
  - **HYBRID**: local default; cloud escalation allowed only when (a) mode set by user, (b) provider key
    present, (c) complexity/privacy policy allows, (d) budget allows. Cloud use is disclosed in the response.
  - **CLOUD**: cloud-first for tasks with a configured provider; local fallback if cloud is unhealthy/over budget.
- Decision order (highest priority first): explicit request `model` → explicit user mode → task class
  (existing `complexity.py`) → health/filter (`ModelHealthRegistry`) → cost vs budget (`pricing_*` from
  `model_catalog.py`) → latency class (observed registry stats) → privacy gate → fallback chain.
- Candidate tiers mirror the design doc's fast/main/deep roles: fast = 2b (explicit only, never default),
  main = 4b (CPU-only default), deep = 9b (explicit) or cloud model (only in HYBRID/CLOUD with a key).
- Residency governor: keep at most one heavy local model resident on the 4 GB GPU; never auto-preload 9b;
  reuse `/api/ps` + offload profile; if VRAM headroom is insufficient, route to 4b CPU-only instead of OOM.

### 5.4 Health, fallback, disclosure, privacy

- **Health monitoring:** extend `ModelHealthRegistry` to record cloud provider outcomes (success/latency/
  rate-limit) with cooldown; reuse `_discovery` for local and lightweight key/model-list checks for cloud
  (no paid generation calls without user request). Health snapshots exposed in `/v1/info` / traces.
- **Fallback chain:** primary candidate → ordered fallbacks (same-tier local then cloud only if allowed);
  failure/cooldown advances the chain; local fallback is always available in HYBRID/CLOUD.
- **Disclosure/observability:** add routing metadata to chat responses/traces: `{mode, provider, model,
  reason, fallback_used, estimated_input_cost, estimated_output_cost}`; UI badge when a request left the
  machine; audit log entry for every cloud egress.
- **Privacy boundary:** before any cloud call, check data class (memory/context/attachments/tool outputs);
  default-bind cloud calls to "no memory/context injection" unless the user enables it in HYBRID/CLOUD;
  reuse `data_boundary_audit.py` checks and fail closed. Keep `no_context` honoured.
- **Cost guardrails:** per-day/per-month budget config, hard cap, pre-call estimate from catalog pricing,
  metrics in traces; no paid calls in default/test paths.
- **Invariants preserved:** `qwen3.5:4b` main daily CPU-only; 2b fast lane OFF by default; 9b explicit-only
  no auto-preload; offload 25/0/20; Ollama local HTTP; cloud optional. Default mode remains LOCAL.

### 5.5 Phases

A (S): add mode enum + guard + expose in `/v1/info`; docs/tests. B (M): unify health/candidates + fallback
chain + routing metadata. C (M/L): task/cost/latency policy on existing complexity + catalog pricing + budget
caps + UI mode/disclosure. D (M): privacy gate + audit logging + egress disclosure. E (external, blocked):
real cloud provider benchmark and acceptance with owner keys/cost approval. Estimates in §8.

## 6. Critical release blockers (verified in this audit)

Severity = release blocker unless marked "should fix". Every line is based on code or live evidence, not on
stale subagent claims; earlier findings already fixed in current code (TaskScheduler in `jarvis serve`,
CLI memory trust metadata, camera timeout handling) are **not** listed as blockers.

### 6.1 Must fix before any distribution / shared deployment

| # | Blocker | Evidence |
|---|---|---|
| B1 | **Licensing / redistribution non-compliance.** Root is Apache-2.0, but the Tauri crate declares MIT, 14 Rust crates declare no license, there is no `NOTICE` or third-party license bundle, and the desktop installer downloads the Ollama sidecar from `latest` with no checksum pinning and no bundled Ollama (MIT) license text. | `LICENSE` (line 178); `pyproject.toml` `license = {text = "Apache-2.0"}`; `frontend/src-tauri/Cargo.toml:6` `license = "MIT"`; `rust/*/Cargo.toml`; `frontend/src-tauri/scripts/download-ollama.sh`; `.github/workflows/desktop.yml:194–235` |
| B2 | **Default installs store credentials in plaintext.** Fernet encryption requires `cryptography`, which is only in the optional `security-signing` extra; `credential_store_status()` reports `encrypted: False` and doctor FAILs on plaintext. Live venv happens to have `cryptography` installed and no stored credentials yet, but the shipped default is plaintext. Connector OAuth token files are plaintext JSON (0o600). | `core/credentials.py`; `pyproject.toml:193`; `cli/doctor_cmd.py:472`; `connectors/oauth.py`, `connectors/google_auth.py` |
| B3 | **SSE error path leaks raw exception text to the client** in both the content chunk and the `event: error` payload (can expose local paths, provider responses, SQL/stack details). | `server/routes.py:1019–1036` and `1356–1373` |
| B4 | **Doctor FAILs on healthy machines.** `desktop_context.observation_digest` and `desktop_screen.observation_digest` compare a full-desktop digest that includes every window/element and all OCR text; clock minute ticks, caret blink, animations or notifications flip it to mismatch. Live snapshots confirm both FAILs. | `tools/desktop.py:271–319` (`_observation_digest` includes OCR lines), `2426–2455` (`_verify_observation_result`); `C:\\Users\\i7\\.openjarvis\\verifier_health\\38768.json`, `28540.json`; OJ-P25 doctor 2 FAIL |
| B5 | **Vision status probe is too short and caches failure.** Probe timeout 4.0 s with 300 s cache (including failures), while real OCR timeout is 15 s (languages) / 25 s (image). Cold WinRT OCR under CPU load >4 s → UNKNOWN/DEGRADED for 5 minutes (observed in OJ-P25). | `observability/status_registry.py:91,585–630`; `vision/ocr.py:261–290` |
| B6 | **Security-assessment P0s not re-verified as closed.** The 2026-12-03 `JARVIS_SECURITY_ASSESSMENT.md` verdict is "Not production-ready for shared or multi-user deployment" with P0s: forged verification via event publisher/serialisers, verification coverage 1/56 tools, plaintext credentials, inert chmod on Windows, vault ImportError, memory trust gate dropping CLI-indexed content, TraceStore without transaction. Only partial remediation was observed; a fresh re-audit against HEAD is required before claiming closure. | `JARVIS_SECURITY_ASSESSMENT.md`; `core/verification.py`; `security/file_utils.py`; `traces/collector.py` |
| B7 | **Production code signing is unset.** `certificateThumbprint: null` on Windows, macOS `signingIdentity: "-"`; per `docs/architecture/WINDOWS_CODE_SIGNING.md`, stable Windows release builds are not published until the production thumbprint is configured; self-signed certs are not SmartScreen-trusted. | `frontend/src-tauri/tauri.conf.json`; `docs/architecture/WINDOWS_CODE_SIGNING.md`; OJ-P22-M01 |
| B8 | **API contract inconsistencies / placeholders.** `/v1/chat/completions` requires `model` (`model: str`, no default; `routes.py:259`) while the WS path falls back to `app.state.model`; `/v1/skills` POST/DELETE and `/v1/optimize/runs` are placeholder/not-implemented; `/v1/feedback/stats` is hardcoded. | `server/models.py` (`ChatCompletionRequest`), `server/routes.py:259` and placeholder handlers |
| B9 | **Analytics endpoint/key posture.** Default is opt-in (`enabled: False`) and live is disabled, but the built-in endpoint is a bare-IP `sslip.io` host and a built-in PostHog project key ships in source; `posthog>=3.0` is a core dependency. Needs explicit documentation/disclosure and supply-chain review. | `core/config.py:1296` (`DEFAULT_ANALYTICS_HOST`), `AnalyticsConfig`; `docs/telemetry.md`; `pyproject.toml` |

### 6.2 Should fix before release

| # | Finding | Evidence |
|---|---|---|
| B10 | **DB durability/backup gap.** Session stores do not set WAL/FK pragmas; no generic/periodic backup (manual runbook only); no corruption/restore test. | `sessions/session.py`; `server/session_store.py` |
| B11 | **Live config drift + unexplained config hash change.** Live `intelligence.default_model = "qwen3.5:2b"` vs blueprint §5.2 `qwen3.5:4b`; live config SHA-256 now `7c60d21c…` vs OJ-P25 baseline `ebb76273…`. Not changed by this audit. | `C:\\Users\\i7\\.openjarvis\\config.toml`; OJ-P25 report |
| B12 | **Repo hygiene / release artifact contamination.** Stray untracked `Usersi7AppDataLocalTempopenjarvis-final-bb4e539d2fae4f1b9a96e2f4ba8a8a5365\\` (35 `test.db`), dirty `frontend/tsconfig.tsbuildinfo`, untracked `uploads/`, `wake-assist.log`; risk of shipping temp artifacts. | repo root listing; `git status` |
| B13 | **A2A / network defaults.** A2A disabled by default, loopback default, token required unless loopback `--allow-unauthenticated`; TLS only via explicit `--tls-cert/--tls-key` (HTTP default). `data_boundary_audit` flags `a2a-enabled-without-auth-token` as FAIL. Review before enabling on shared networks. | `a2a/server.py`; `cli/a2a_cmd.py:116,151–152,186–191,237–239`; `security/data_boundary_audit.py:1415` |
| B14 | **Integration dependency honesty.** ~27 connectors auto-imported with best-effort `ImportError` swallowing, so missing optional deps appear as "not connected/not configured"; in the audit venv Google SDKs, Discord, Slack SDK, FAISS, sentence-transformers, BM25 are absent. Gmail OAuth Testing token (~7-day expiry) risk; token files plaintext. | `connectors/__init__.py`; `server/connectors_router.py:53–75,149–250`; live venv import check |
| B15 | **Performance/latency outliers.** `qwen3.5:4b` CPU-only long-context TTFT 25.65 s; Kokoro TTS 35.2 s for a short reply; 9b leaves ~290 MB VRAM headroom on a 4 GB GPU (OOM risk with concurrent GPU use). | `model_benchmark.json`; OJ-P25 report |

---

## 7. Recommended fixes (prioritized; NOT implemented in this audit)

Priority: **P0** = release blocker for distribution/shared use; **P1** = should fix before release or before
enabling hybrid; **P2** = improvement. All changes require explicit owner approval before implementation.

| Priority | Fix | Concrete action | Ref |
|---|---|---|---|
| P0 | SSE error leak | Send only a generic message + error id to the client; log full exception server-side; add tests asserting `str(exc)` never appears in SSE body. | B3 |
| P0 | Credential encryption default | Move `cryptography` into core dependencies (or fail closed and document), encrypt connector OAuth token JSON with Fernet, keep Windows DACL; add default-install doctor test. | B2 |
| P0 | Licensing | Change `frontend/src-tauri/Cargo.toml` license to Apache-2.0, add license fields to Rust crates, add `NOTICE` + third-party licenses (Ollama MIT, model/voice notices), pin Ollama sidecar version + SHA-256 in `download-ollama.sh`/desktop workflow and bundle license text. | B1 |
| P0 | Desktop verifier false FAIL | Make the observation digest stable: exclude volatile fields (clock, caret, animations, transient notifications) or verify only the action-relevant region; keep real mismatch as FAIL; add regression test; re-run doctor. | B4 |
| P0 | Vision probe flakiness | Raise probe timeout to match OCR (e.g. 10–15 s or configurable), shorten negative-result cache TTL or invalidate on successful probe; test with slow PowerShell cold start. | B5 |
| P0 | Security P0 re-audit | Re-audit each `JARVIS_SECURITY_ASSESSMENT.md` P0 against HEAD; fix forged verification (publisher/serialisers), verification coverage, Windows file permissions, vault import, memory trust gate, TraceStore transaction; add tests; update assessment doc with evidence. | B6 |
| P0 | Code signing | Owner supplies production certificate / SignPath thumbprint; set in `tauri.conf.json`; add release-gate check; document macOS signing. | B7 |
| P1 | API consistency | Make HTTP and WS consistent on missing `model` (fallback to `app.state.model` or clear 422); implement or explicitly 501 placeholder routes; compute feedback stats from the store. | B8 |
| P1 | Analytics disclosure/hardening | Document endpoint and data fields (`docs/telemetry.md`), consider a named HTTPS host/proxy instead of bare-IP sslip.io, move PostHog key policy to explicit config, keep opt-in default off and consider making `posthog` optional. | B9 |
| P1 | DB durability/backup | Enable WAL + `foreign_keys` in session stores; add periodic SQLite backup with retention and a restore test; surface backup status in doctor. | B10 |
| P1 | Config drift | Owner decides default model (blueprint 4b vs live 2b); reset/record live config SHA baseline; add doctor warning when default model deviates from blueprint or no fast-lane/9b guard. | B11 |
| P1 | Repo hygiene | Add stray temp-dir pattern and `wake-assist.log` to `.gitignore`; remove stray artifact directory with owner confirmation; exclude tsbuildinfo/uploads/wake-assist from release packaging. | B12 |
| P1 | Hybrid modes (phases A–D) | Implement only after approval: mode enum + guard (A), unified health/fallback + routing metadata (B), task/cost/latency policy + budget + UI disclosure (C), privacy gate + audit logging (D); preserve §5.2 invariants and default LOCAL. | §5.5 |
| P1 | A2A defaults review | Require token for any non-loopback A2A; require TLS for non-loopback; document `--allow-unauthenticated` as loopback-only. | B13 |
| P2 | Integration diagnostics | Surface which optional dependency is missing per connector in doctor/status instead of silent "not configured"; add connector import health report. | B14 |
| P2 | Gmail OAuth reliability | Check OAuth publishing/Testing status and token refresh; monitor expiry; document re-auth flow; keep token encrypted (after P0). | B14 |
| P2 | Latency/VRAM guards | Document 9b VRAM headroom guard (`/api/ps` check before 9b load) and consider TTS caching/streaming to cut 35 s latency. | B15 |
| P2 | Voice VAD | Optional Silero/WebRTC VAD with RMS fallback; re-run live wake/barge-in acceptance on owner hardware. | §1 row 8 |

---

## 8. Estimated implementation complexity

Rough engineering estimates (one developer familiar with the codebase); not commitments. "External" means the
owner/third party must act (certificate, keys, accounts, hardware). No implementation was performed in OJ-P26.

| Work item | Size | Rough estimate | Risk / dependency |
|---|---|---|---|
| SSE error leak fix | S | 0.5–1 day | Low; needs test assertions |
| Credential encryption as default | S–M | 1–2 days | Packaging change + connector token encryption; migration for existing plaintext files |
| Licensing / NOTICE / sidecar checksum | M | 1–2 days (+ owner/legal review) | Needs confirmation of project license intent (MIT line in Cargo.toml) |
| Desktop verifier digest stability | M | 2–3 days | Must not mask real desktop failures; needs live desktop test |
| Vision probe timeout/cache fix | S | 0.5 day | Low; re-test under CPU load |
| Security P0 re-audit + fixes | L | 5–10+ days (scope unknown until re-audit) | Highest uncertainty; spans verification, security, traces, memory |
| Production code signing | S (dev) + external | 0.5–1 day dev; CA/SignPath lead time | **Blocked on owner/external** |
| API consistency + placeholders + feedback stats | S | 1 day | Low; contract tests |
| DB WAL/FK + periodic backup + restore test | S–M | 1–2 days | Needs backup location/retention decision |
| Analytics disclosure/host hardening | S | 1 day (+ compliance review) | External policy decision |
| Repo hygiene / .gitignore / packaging checks | S | 0.5 day | Owner confirmation before deleting stray dir |
| Config drift decision + doctor guard | S | 0.5 day | Owner decision on default model |
| Hybrid phase A (mode enum, guard, /v1/info) | S | 1–2 days | Must keep default LOCAL and invariants |
| Hybrid phase B (unified health, fallback chain, routing metadata) | M | 3–5 days | Touches `model_health`, `multi.py`, routes |
| Hybrid phase C (task/cost/latency policy, budgets, UI disclosure) | M–L | 4–7 days | Cost estimates depend on catalog pricing; cloud calls need owner keys |
| Hybrid phase D (privacy gate + audit logging + docs) | M | 2–4 days | Must fail closed; aligns with `data_boundary_audit.py` |
| Hybrid phase E (cloud provider live benchmark/acceptance) | External | Blocked | **No API keys / no paid cost approval** |
| A2A non-loopback defaults | S | 0.5 day | Compatibility with P14/P23 flows |
| Connector dependency diagnostics | S–M | 1–2 days | Touches ~27 connector registrations |
| TTS latency investigation | M | 2–4 days | Needs profiling; may be model-bound |
| VAD upgrade (optional) | M | 2–4 days | Hardware/audio re-acceptance required |

Indicative totals: release blockers P0/P1 (excluding security re-audit and hybrid) ≈ **8–15 dev-days** plus
external signing/certificate lead time; security P0 re-audit/fix **5–10+ days**; hybrid phases A–D
**10–18 dev-days**; phase E external/blocked.

---

## 9. Explicitly unverified areas

These were **not** verified and must not be claimed as production-ready:

1. **Cloud models** — latency, TTFT, tok/s, quality, cost, and provider auth for OpenAI / Anthropic / Google /
   OpenRouter / AtlasCloud / MiniMax / DeepSeek / Codex. No API keys configured and no paid calls approved;
   cloud benchmark is blocked. Only the integration code path was read (`engine/cloud.py`,
   `server/cloud_router.py`, `engine/multi.py`, `model_catalog.py`).
2. **Multi-provider fallback / hybrid routing** — design only; `INTELLIGENCE_ROUTING_DESIGN.md` is
   "design complete — implementation not started"; no mode switch or cost-aware routing exists yet.
3. **Real microphone wake-word / barge-in / speaker loop** — OJ-P19 covered unavailable/degraded + recovery;
   live wake interaction on owner hardware was not re-run (agent does not operate the microphone).
4. **Camera live capture** — timeout logic exists in code (`vision/capture.py`, `vision/service.py`) but no
   hardware capture acceptance was run; camera has no registered tool in `vision_tools.py`.
5. **Local VLM GPU offload** — OJ-P24 ran `qwen3.5:4b` with `size_vram=0` (CPU-only) on synthetic images;
   GPU-offloaded VLM, real desktop screenshots, and broader image QA are unverified.
6. **Desktop shell live run / installer launch / auto-update** — no live Tauri app, MSI/NSIS install, or
   updater run in OJ-P26; production code signing unset.
7. **Research / web browsing** — no live web research scenario (search, fetch, synthesis) was run.
8. **Memory retrieval live** — no store → restart → chat recall scenario; only endpoint availability and
   unit tests (plus tenant-scope/trust code inspection).
9. **Multi-step task execution** — single scheduled digest job success is not an interactive multi-step
   agent loop; no live plan → tool → verify → answer scenario.
10. **Shared / multi-user security posture** — no re-test of forged verification, verification coverage,
    RBAC in live shared/server profile, A2A with a real public CA, or P0 closure.
11. **DB backup/restore/corruption recovery** — no backup/restore or corruption simulation; session-store
    WAL/FK pragmas absent.
12. **Long-run stability / soak / concurrency** — no multi-hour soak, no memory-leak profiling, no concurrent
    user load; 9b OOM risk with other GPU consumers untested.
13. **Other connectors and retrieval backends** — Discord, Slack, Google Drive/Calendar/Contacts/Tasks, Notion,
    Obsidian, Outlook/IMAP (non-Gmail), FAISS, sentence-transformers, BM25/ColBERT not installed/tested live.
14. **Other OS / hardware** — only this Windows host (i5-12450H, 16.87 GB RAM, RTX 2050 4 GB) was audited;
    macOS/Linux desktop, AMD/Intel GPUs, Windows 10, and low-RAM machines are unverified.
15. **Benchmark statistical validity** — single host, n=3 warm runs, one performance prompt, temperature 0,
    `think=false`, short prompts at `num_ctx=16384`; keyword-based quality oracle (4b translation false
    positive), 2b truncation failures not retested with larger `max_tokens`, `everyday_conversation_uz` qualitative.
16. **Frontend runtime in OJ-P26** — no live browser UI session in this audit; frontend evidence is OJ-P25
    tests/build and live endpoints only. Browser automation was not live-exercised.
17. **Gmail OAuth durability** — Testing-mode token (~7-day expiry) refresh/expiry behavior and re-auth flow
    not monitored live; digest worked on 2026-12-27.

---

## Method, evidence, and what was not changed

- **Read-only:** no source files, config, routing, credentials or user data were modified; live server, wake
  process and Ollama service were not restarted or killed. Benchmark models were unloaded via
  `keep_alive: 0` and `/api/ps` confirmed empty.
- **Benchmark:** `C:\\Users\\i7\\AppData\\Local\\Temp\\opencode\\ojp26_bench.py` (scratch, outside repo);
  outputs copied to `model_benchmark.json` (`benchmark.log`). Settings: `think=false`, `num_ctx=16384`,
  `temperature=0.0`, 3 warm perf runs, 11 quality items, 1 cold start per model.
- **Reconciliation:** older subagent findings that current code already fixed (TaskScheduler in
  `jarvis serve`, CLI memory trust metadata, camera timeout handling, `enforce_tool_confirmation` wiring in
  23 places) were re-checked in code/live data and excluded from blockers.
- **Live state at audit:** HEAD `2f52c7ac`, branch `main`; dirty only `frontend/tsconfig.tsbuildinfo` and
  untracked `uploads/`; live config SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`;
  doctor (OJ-P25 baseline) 25 ok / 54 warn / 3 info / 2 fail.
- **Re-run:** benchmark can be repeated with the scratch script; live probes/doctor via OJ-P25 commands;
  no paid calls were made.
- **Limits:** this is a static + evidence-reconciliation audit with one benchmark run; it does not substitute
  for a security re-audit, a cloud benchmark, or real hardware acceptance. Final principle:
  **“A successful test suite is not the same as a production-ready product.”**

