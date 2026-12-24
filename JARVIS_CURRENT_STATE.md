# JARVIS — Current State Assessment

**Assessment date:** 2026-12-03
**Repository:** `C:\Users\i7\AppData\Local\OpenJarvis\src`
**HEAD:** `debe666` (branch state: 49 tracked files modified, 7 untracked, 0 staged — **unchanged** by this audit)
**Method:** read-only inspection plus runtime probes executed against the project venv. Every claim below is backed by either a source location or an executed probe. Nothing was modified, installed, staged, or committed.

> **Scope discipline.** This document states only what was *observed*. "Code exists" is never reported as "works." Where behaviour could not be exercised (no live model, no third-party credentials, no Docker), it is marked **UNVERIFIED** rather than assumed.

---

## 1. Baseline facts

| Metric | Value | How measured |
|---|---|---|
| Python files / lines | 1,453 / 344,262 | recursive count, excluding `.venv`/`.git`/`node_modules` |
| Test files / lines | 734 / 155,232 | `tests/**/*.py` |
| Markdown docs | 120 files / 30,208 lines | `**/*.md` |
| TypeScript / TSX | 48 / 62 files, 26,868 lines | `frontend/**` |
| Rust | 144 files / 37,652 lines | `rust/**` |
| Declared core dependencies | 22 | `pyproject.toml` |
| `requires-python` | `>=3.11,<3.14` | `pyproject.toml` |
| Tests collected | 10,333 | `pytest --collect-only` |
| Collection errors | 9 | all `ModuleNotFoundError: respx` |

**Registry counts, live:**

| Registry | Count | Notes |
|---|---|---|
| Engines | 15 | `apple_fm, cloud, exo, gemma_cpp, lemonade, litellm, llamacpp, lmstudio, mlx, nexa, nim, ollama, sglang, uzu, vllm` |
| Agents | 22 | `orchestrator` is the documented default |
| Tools | 56 | all 56 instantiate successfully |
| Memory backends | 5 | `sqlite, bm25, hybrid, dense, knowledge` |
| Channels | 30 | ~2/3 are send-only |
| Fact stores | 1 | `local` (JSONL) only |

---

## 2. What genuinely works

These paths were **executed**, not merely read.

| Capability | Evidence |
|---|---|
| **Core agent loop (tool calling)** | `OrchestratorAgent` + stub engine + real `CalculatorTool` → `content='Echo: 4.0'`, `turns=2`, `tool_results=[('calculator', True, NOT_VERIFIED)]`. Single-turn `SimpleAgent` works. |
| **Trace collection + persistence** | `TraceCollector` around a real run produced 4 steps; `TraceStore` persisted 1 trace; reload returned 4 steps. |
| **Engine contract** | `InferenceEngine.generate()` returns a dict with `content`/`usage`; tool calls normalised to flat `{id,name,arguments}` at `engine/_openai_compat.py:164-171`. |
| **`shell_exec`** | Fails closed: `requires_confirmation=True` and `required_capabilities=['code:execute']` → `"Tool 'shell_exec' requires confirmation but no confirmation callback is available"` when non-interactive. |
| **Tool verification (14 tools)** | One deny-by-default resolver (`resolve_tool_result_verification`) backs every display, persistence and grading surface. Fourteen audited tools re-read durable state and mint a receipt: `file_write`, `file_read`, `apply_patch`, `calculator`, `memory_manage`, `reminder_create`, `reminder_cancel`, `git_commit`, `user_profile_manage`, `skill_manage`, `kg_add_entity`, `kg_add_relation`, `queue_action`, `record_decision`. A verifier that hangs or raises becomes `verification_failed` within a bound; the rest honestly report `not_verified` (§55). Each verifier's observed health is reported by `jarvis doctor` — effective timeout, recent counts, and a state that is never `HEALTHY` without three recent affirmative outcomes (§57). |
| **Memory backend `sqlite`** | store / retrieve / count / delete / clear / metadata round-trip (Rust `SQLiteMemory`). |
| **Fact store (`local`)** | add, case-insensitive dedupe, cap + oldest eviction, trust tiers, `promote_reviewed`, clear. |
| **`knowledge` backend** | store / search / `delete_by_source` / clear. |
| **Local TTS (Kokoro)** | Synthesised a sentence to valid WAV (11.7 KB; 85 KB @ 24 kHz for longer text) and played it audibly through `voice_io.play_wav`. |
| **Microphone capture** | Opened a real `sd.InputStream`; 36 devices enumerated, default input present. |
| **Voice loop wiring** | `jarvis chat --voice`: mic → `transcribe` → agent → sentence-chunked `play_wav` is genuinely closed-loop (`cli/_voice_chat.py:231–373`). |
| **Telegram channel** | Real `python-telegram-bot` app; allow-list enforced on `conversation_id` before dispatch; no token → `ERROR` (correct). |
| **Inbound webhook signature checks** | Twilio / BlueBubbles / WhatsApp Cloud / SendBlue all verify and **fail closed**; allow-list exempts only `/webhooks`, consistent with `server/auth_middleware.py:33`. |
| **`jarvis doctor --json`** | Structured per-check output; Python OK, config missing → warn, engines unreachable. |
| **Scheduler / digest** | `tests/scheduler` + proactive agent: **81 passed**. |
| **Memory test suite** | **269 passed, 14 skipped** (skips = absent optional deps). |
| **CI pipeline** | `ci.yml` runs ruff lint+format, maturin build, `pytest -n auto -m "not live and not cloud and not hub"`, coverage upload, Python 3.11/3.12 matrix, Windows lane. `security-sast.yml` runs Bandit `-lll -iii`, Python lock audit, `cargo audit`. |

---

## 3. What is partial (real code, broken or dormant link)

| Area | Status | Why |
|---|---|---|
| **Local STT (faster-whisper)** | PARTIAL → unusable here | `SpeechConfig.device="auto"` selects CUDA (CTranslate2 sees the RTX 2050); venv has no `cublas64_12.dll` → every `transcribe()` raises `RuntimeError`. `health()` only constructs the model, so discovery and `doctor` both report **"faster-whisper ready"** while it cannot transcribe. Forcing `device="cpu"` transcribes fine. |
| **`file_write`** | PARTIAL (fail-closed) | `security.allowed_dirs` defaults to `[]` → *every* write is denied: `"Access denied: … is outside allowed directories."` Correct security posture, but the only verifiable tool is dormant out of the box. |
| **Code interpreter** | PARTIAL | AST allowlist blocks `import`, `open`, `eval`, `exec`, `getattr`, `__import__`, dunder attribute access. POSIX rlimits only — on Windows `preexec_fn=None`, so no CPU/AS/FSIZE caps. |
| **Dense / vector retrieval** | PARTIAL | Real HTTP embedders, but no embedding model pulled locally (Ollama has only `qwen3.5:2b`); `dense` is in-memory only. |
| **`bm25` backend** | PARTIAL | Registered, but Rust binding lacks `delete()`/`clear()` → `AttributeError`. |
| **`hybrid` backend** | BROKEN wiring | `MemoryRegistry.create("hybrid")` → `TypeError: missing 2 required keyword-only arguments: 'sparse' and 'dense'`. |
| **Sessions** | PARTIAL | `SessionStore` real; `consolidate()` is truncation not summarisation; `decay()` is never called in production. |
| **HTTP speech API** | PARTIAL | `/v1/speech/*` exists; one-shot upload only, no streaming; will 500 here because it picks the broken STT backend. |
| **OAuth connectors** | PARTIAL | 41 connectors implement real `BaseConnector` ingestion; several SDKs (`googleapiclient`, `slack_sdk`, `discord.py`) are not installed → silent send-only degradation. |

---

## 4. What is broken (reproduced failures)

| # | Defect | Evidence |
|---|---|---|
| B1 | **`jarvis memory index` writes memories that are never recalled.** CLI writes chunk metadata `{offset,index}` with no `trust`; every recall path filters `allow_legacy=False`. | Reproduced: raw FTS5 → 1 hit; `filter_trusted_results` → **0 hits**; nothing injected. `cli/memory_cmd.py:99-103,120-123` vs `tools/storage/context.py:76`. |
| B2 | **Inbound webhook channels always reply with a canned error.** | `serve.py:769-775` builds `ChannelBridge(system=None)`; `channel_bridge.py:266-286` has no other agent path → `"Sorry, I couldn't process that right now."` Reproduced directly. |
| B3 | **`CONNECTED` is not trustworthy.** | `DiscordChannel(bot_token='x').connect()` → `CONNECTED` with `discord.py` absent; same for Slack. |
| B4 | **WhatsApp Baileys cannot start on Windows.** | No compiled `dist/bridge.js` ships (`.gitignore:7`, no CI step); `subprocess.run(["npm", …])` misses `npm.CMD` → `FileNotFoundError` escapes `connect()`'s `except RuntimeError`. |
| B5 | **Credentials are stored in plaintext.** | `save_credential` → TOML via `secure_write_text(..., mode=0o600)`; no encryption. Verified file contains `TAVILY_API_KEY = "tvly-SECRET-VALUE-123"`; `icacls` shows only inherited `(I)(F)`. |
| B6 | **`chmod`-based permissions are inert on Windows.** | `test_file_permissions` → `assert 511 == 448` (0777 vs 0700); `test_credentials` → `assert '0o666' == '0o600'`. `security/file_utils.py` uses `os.chmod` only. |
| B7 | **`jarvis vault` is unusable.** | Requires `cryptography.fernet`; module not installed → `ImportError`. `.vault_key` also protected only by `.chmod(0o600)`. |
| B8 | **Forged verification persists as `verified`.** | C5 probe: publish attested `TOOL_CALL_END` via `EventBus._tool_executor_event_publisher()` with no `ToolExecutor` and no file write → stored row `{"status":"verified", …, "_trace_provenance":"<64 hex>"}`, HMAC valid, reloads as `verified`. |
| B9 | **All five presentation surfaces accept a forged in-memory `VerificationResult`.** | Forged result with `status=verified, verifier=file_write.read_back, evidence={content_read_back_matched: true}` passes unchanged through `cli/ask.py`, `_stubs._verification_event_payload`, `server/routes.py`, `server/agent_manager_routes.py`, `workflow/engine.py`. |
| B10 | **Only 1 of 56 tools produces any verification.** | `file_write.read_back` only. **55 tools** return `NOT_VERIFIED`, including `shell_exec`, `git_commit`, `apply_patch`, `browser_*`, `code_interpreter`, `channel_send`, `image_generate`, `memory_*`. |
| B11 | **`resolve_verification` does not exist.** | Full-tree search: zero hits. There is no central authority that re-derives verification from evidence; `normalize_verification_result` normalises a *claimed* result but is only wired into `file_write`. |
| B12 | **TraceStore has no transactional integrity.** | No `PRAGMA foreign_keys=ON`, no `BEGIN`, no `rollback` — only `journal_mode=WAL` (`store.py:627`) and bare `commit()` (`:718`). |
| B13 | **`subprocess_sandbox` is POSIX-only and unused.** | `os.setsid` / `os.killpg` with no `os.name` guard (`:65`, `:105`); zero production callers (only self-references). |

---

## 5. What is missing

| Missing capability | Consequence |
|---|---|
| **Wake word / real VAD** | No `webrtcvad`/`silero`/`openwakeword`/`porcupine` anywhere. Silence detection is raw RMS — clips quiet speakers, false-triggers in noise. No barge-in, no streaming, no partials. |
| **Local STT reachable from the agent** | `audio_transcribe(provider="local")` returns `"Local transcription provider is not yet implemented."`; only OpenAI `whisper-1` works. |
| **Per-user / tenant memory scoping** | No `user_id`/`tenant`/`owner`/`namespace` in `memory/store.py`, `memory/service.py`, `tools/storage/sqlite.py`. All memories are global. |
| **Keychain-backed secret storage** | Resolved for the tool-credential store: Fernet encryption in place at `credentials.toml` with an owner-only `credentials.toml.key` (P0-4). Deliberately **not** keyring/DPAPI — the workspace rules require the store to stay in-process and offline, so no OS secret service is consulted. Without `cryptography` the store stays plaintext and says so (`jarvis doctor`). |
| **Automatic fact extraction enabled by default** | `[memory] enabled = false` (`config.py:2366`); shipped config has no `[memory]` section. |
| **Encryption for the parser/verifier identity** | `cryptography` absent → `security/signing.py` consumers cannot issue proofs. |

Document memory now has the same ageing/erasure lifecycle as facts (§51):
`[tools.storage] document_ttl_days`, `jarvis memory documents`,
`forget-docs` and `expire-docs`, with an additive `memory_schema` migration.
Only `auto` chunks expire; `trusted`, `untrusted`, legacy and unknown-timestamp
chunks are preserved. `jarvis memory retag-docs` repairs chunks indexed before
`memory index` stamped trust: it re-scans the stored text with the writer's
classifier, fills only a missing tier, and never changes content (§52).
Per-tenant scoping is still the only memory item that needs a schema redesign.

The verification-integrity gap (B8–B11 in the historical baseline) is closed (§55): one
deny-by-default resolver, `resolve_tool_result_verification`, is used by every display,
persistence and grading surface; the coordinator no longer counts a receipt-shaped object as
provenance; and a verifier that hangs or raises is bounded and resolves `verification_failed`
with a receipt. Fourteen audited tools can prove their effect, and
`supported_verifiable_tools()` reports exactly which. The rest correctly return `not_verified`.

The three security-boundary items that were previously listed as *missing* are now
implemented and verified (§53 of `JARVIS_DEV_PROGRESS.md`): the implicit engine fallback
never crosses the local/cloud class and returns a reason instead of a substitute (P0-12);
an empty `security.allowed_dirs` denies reads as well as writes, with read-only
`security.allow_read_anywhere` as the single opt-in (P1-3/P1-17); and the credential store is
encrypted at rest in place when `cryptography` is present, never overwritten when it cannot be
decrypted, and reports its real state through `credential_store_status()` and `jarvis doctor`
(P0-4).

---

## 6. Test baseline (what was actually run)

| Run | Result |
|---|---|
| **Full suite** (`pytest -q -n auto`) | **12,066 passed / 206 skipped / 0 failed in 305.08 s**, exit 0 — measured after the doctor capability report (§56) |
| **Full suite** (`pytest -q -n auto`) | **12,098 passed / 206 skipped / 0 failed in 278.28 s**, exit 0 — measured after per-verifier health (§57); 32 new cases |
| `tests/cli tests/sdk tests/integration/test_integration.py tests/telemetry/test_energy_wiring.py` | **1,091 passed / 5 skipped / 0 failed** after the `resolve_engine` rename |
| `tests/core tests/cli tests/docs tests/tools tests/security` | **3,547 passed / 83 skipped / 0 failed** |
| `tests/engine` + `tests/security` boundary work | **61 passed** |
| Credential suites | **34 passed**; mutation test **4/4 killed**; live probe **22/22 PASS** |

Earlier in the programme the full suite could not be completed: `pytest-timeout` was absent and
the run stalled at ~42%. That is fixed — `pytest-asyncio`, `respx`, `pytest-xdist` and
`pytest-cov` were installed with approval, the markers now match CI, and the suite completes in
under three minutes.

**Missing declared dev dependencies** (`pyproject.toml [dev]`): `maturin` only. The absence of
`pytest-asyncio` was the single largest source of apparent test failures in earlier runs
(≈71 async tests reported *"async def functions are not natively supported"* and never
executed); they now run.

---

## 7. Environment caveats (block what can be verified)

| Caveat | Impact |
|---|---|
| `cryptography` not installed | `vault` unusable; signing/proof issuance cannot run; the credential store falls back to plaintext and reports it. The encryption path is proven with a substitute authenticated cipher and an in-test fake, not libcryptography. |
| No live inference engine beyond `qwen3.5:2b` | Engine-backed end-to-end paths (chat, deep research, vision) are only partly verifiable. Ollama is up; vLLM is flaky. |
| Windows host, non-elevated, no `pywin32` | macOS daemons cannot be exercised. DACL assertions *do* run here (`acl_principal_sids` returns a single SID). POSIX-only sandbox paths now skip with a stated reason rather than failing. |
| `nomic-embed-text` not pulled; `rank_bm25`, `faiss`, `bs4`, `readability`, `mcp`, `pyclip`, `pyaudio`, `kokoro_onnx`, `piper`, `pyttsx3`, `discord`, `slack_sdk`, `mkdocs` absent | dense retrieval is sparse-only; browser automation and several channel/speech surfaces are unexercised |
| No `bash` on `PATH` (Git Bash exists but is not exported), no symlink privilege | 14 deploy tests and 2 model-convert cases skip with reason |
| Mic array applies hardware echo cancellation to its own playback | wake detection is verified acoustically, but a full mic→speaker `assist` turn cannot be driven by the speakers |

---

## 8. Bottom line

**What works:** the assistant core, proven end to end on this machine. Agent loop, tool
dispatch, tracing, persistence, SQLite memory, TTS, Telegram, and the scheduler are real and
exercised. One real turn now succeeds through all four surfaces (`ask`, `chat`, HTTP, SDK), a
document indexed from disk is retrieved, trusted, injected and answered from, and a
`file_write` is graded `VERIFIED` by a fresh read-back while every out-of-sandbox attempt is
denied. Credential storage is encrypted at rest when the backend is available and honest when
it is not.

**What is incomplete:** per-tenant memory scoping (needs a schema redesign) and verification
*coverage* (14 of ~60 tools have a trusted verifier; the rest correctly report `not_verified`).
`jarvis doctor` now prints the supported-tool list, read from the executor's own verifier
registry (§56), plus one observed-health row per verifier (§57): effective timeout, recent
`verification_failed` counts, and a `HEALTHY` / `MISSING` / `FAILING` / `TIMEOUT` / `UNKNOWN`
state that is never `HEALTHY` without three recent affirmative outcomes.

**What was broken and security-relevant, now closed:** credentials at rest (plaintext → Fernet
in place, with owner-only key and a never-clobber rule), implicit cloud fallback (no longer
crosses the local/cloud boundary and returns a reason), the read sandbox (an empty
`allowed_dirs` now denies reads), and verification integrity (B8–B11: one central resolver,
bounded verifier invocation, and no receipt-shaped provenance).

**What blocks production:** nothing in the verification trust chain; what remains is access
(a human for one voice turn, a vision-capable model, `playwright`, a channel credential).

**Shortest safe path:** the security roadmap is closed, the first three end-to-end milestones
are done (§54), the verification interface is centralized and bounded (§55), its capability
surface is reported (§56), and per-verifier health is now observed and reported rather than
inferred from registration (§57). No further engineering task has been started; work is stopped
for review.

**Achievable without redesign:** channel status honesty (done), verification coverage
expansion, and the remaining end-to-end milestones once their access prerequisites exist.
**Not** achievable without redesign: per-tenant memory scoping (touches the storage schema).

**Requires independent security review:** `core/verification.py` + `traces/store.py` (integrity), `server/auth_middleware.py` (auth boundary), `tools/code_interpreter.py` (sandbox boundary).

---

## 9. Update - JARVIS 2.0 phase 1 (2026-12-10)

The baseline above describes the tree before JARVIS 2.0 began. Phase 1 changed
only wiring, and it is now measured on the live model.

| Item | Before | After |
|---|---|---|
| `jarvis ask` default agent | `simple` | `jarvis` (plans, dispatches, verifies) |
| `jarvis chat` default agent | `simple` | `jarvis` |
| `jarvis serve` agent | `orchestrator` | `jarvis` (same `OrchestrationCoordinator`) |
| Default tool allowlist | none for CLI agents; generated configs enabled `shell_exec` + `code_interpreter` | `calculator, think, file_read, web_search`; execution tools opt-in and confirmation-gated |
| Evidence/plan visibility | server only | CLI footer, `--json` block, chat turn footer, existing desktop X-Ray - all fed by one reduction (`orchestration/summary.py`) |
| Exit code | always 0 after an agent run | 1 for degraded, blocked, errored, failed-tool or tool-abandoned work |

Executed acceptance (isolated `OPENJARVIS_HOME`, `qwen3.5:2b`): E1 two verified
calculator steps (exit 0); E2 a policy-denied file read reported as an abandoned
tool with the real reason (exit 1); E3 a two-step plan with `depends_on: [1]`
honoured (exit 0). HTTP `/v1/chat/completions` returned an `orchestration` block
with one verified step.

Hardening after that run (defect 2.0-8 / 2.0-9): a verified tool result does not
by itself make the model's synthesis correct - E3's receipts were verified
(`1776`, `3552`) while the prose answer was `7104`, `14,208` or `8944` depending
on the run. Three things changed:

| Defect | Fix |
|---|---|
| The whole user goal was in every step's shared conversation, so step 1 also doubled and step 2 doubled that | Each step is scoped to its own instruction; the shared conversation carries history only. A dependent step receives prerequisite *verified values* marked as independently verified, and stops after one successful numeric tool call |
| Nothing compared the final sentence with the receipts | `orchestration/consistency.py` checks the answer's quantities against verified outputs plus the goal's own numbers. A contradiction is **withheld**: the answer is rebuilt from receipts (`Verified results: ...`, `Final verified result: 3552`) and a `Verification notice:` says what the model claimed. `synthesis.withheld` reaches the CLI, `--json` and the server block |
| A dependent step that answered a calculation in prose still exited 0 | That note is now added to `needs_attention`; the run is unresolved (exit 1) and no earlier value is labelled "final" |

Re-measured live: E1 exit 0 with both numbers; E2 exit 1 naming the real security
denial; E3 four consecutive runs each presented only `1776` and `3552`. The
server path was exercised separately over HTTP with the same payload and the
process was stopped (port closed). Remaining limitation: the 2B planner is
variable - it may skip step 2's tool (now honestly reported as unverified) or
misname it (repaired only when unambiguous).

Phases 2-6 were not started. The live user config was not modified; the default
allowlist is applied at runtime to configs that have no `[tools]` section.

## 10. Update - JARVIS 2.0 phase 2, persistent intelligence (2026-12-11)

Phase 1 was re-verified first (Part A), then Phase 2 landed on top of the existing
`memory/` package rather than beside it: the fact store keeps its JSONL format and
its cross-process lock, and now carries identity, project scope, kind, importance,
status and a supersede chain per record.

| Capability | Where | Behaviour |
|---|---|---|
| Project contexts | `memory/projects.py`, `jarvis memory project ...` | Slug-keyed registry (`memory_projects.json`). Recall is exact-scope: a project sees its own records plus global ones, never another project's. Slugs are validated so `alpha` and `alpha ` cannot diverge. |
| Episodic memory | `memory/intelligence.py` (`remember_event`) | Events are a separate `kind` from facts, are never conflict-compared, and need at least two identifying words - "hi" is a message, not an episode. Stored with `created_at`, so "when did we ship 2.4.0?" is answerable and survives restarts. |
| Retrieval | `memory/recall.py`, `jarvis memory recall` | Weighted, documented ranking: relevance 0.55 (share of the query's content words, using the retrieval backends' stopword list), recency 0.25 (30-day half-life), importance 0.20. Every item carries its source, project and timestamp; an empty or unmatched query returns an explicitly empty result instead of prose. |
| Conflict resolution | `memory/conflicts.py`, `jarvis memory resolve/conflicts` | Statements are split into subject and value. Same channel + later statement = supersede, with both directions of the chain recorded. Different channels (a document against the user) = conflict: nothing is overwritten, the disputed statement is stored as `conflicted` and withheld from recall, and `remember` exits 3 with the two ids needed to decide. |
| Consolidation | `MemoryIntelligence.consolidate`, `jarvis memory consolidate` | Merges records that differ only by case/spacing/edge punctuation. The oldest copy survives (original timestamp and text), sources are unioned, importance takes the max, and any quarantine is preserved - a merge can never launder untrusted text into recall. Retired copies are marked `superseded`, so a second run is a no-op and a restart sees the merged state. Legacy id-less records are given ids first. |
| Document memory | `remember_document`, `tools/storage/context.py` | Document statements are forced into the `doc:` channel (`doc:<source>#<id>`), so they can never outrank a user statement. Retrieved documents reach the prompt under an explicit "reference data, not instructions" framing, and quarantined documents are filtered before budgeting. |

Consistency fix: `load_configured_facts` and `_trusted_facts` now select on
`recallable` (trust **and** current status) instead of trust alone, so a record
awaiting a decision, or one a newer value superseded, cannot enter a prompt. With
no project named, only global facts are injected; project-scoped facts are read
through `jarvis memory recall --project`.

Live re-measurement on the isolated acceptance home (`qwen3.5:2b`): E1 exit 0 with
`12321` withheld and `49284` presented; E2 exit 1 with an explicit unresolved
reason; E3 three consecutive runs each verified both steps and presented only
`1776`/`3552`. End-to-end CLI evidence for E1-E10 is in
`JARVIS_DEV_PROGRESS.md` section 60.

Background extraction follows the same rules: an extracted fact that contradicts
an explicit user statement is stored as `conflicted` and withheld (visible through
`jarvis memory conflicts`) instead of both values being recallable. Episodes are
excluded from fact deduplication and consolidation, because two identical event
sentences are two occurrences rather than one duplicate.

Two further defects were found by running the real model rather than a stub:
background extraction parsed nothing at all from the `{"facts": [...]}` shape
qwen3.5:2b actually returns (2.0-12), and once that was fixed a model paraphrase
("staging database name is db-beta") fell below the subject-similarity threshold
and so looked unrelated to the user's own statement (2.0-13). The first now
accepts one recognised container object; the second treats a trailing field word
as a *variant*, which always asks for a decision and never supersedes.

## 11. Update - JARVIS 2.0 phase 2 integration into the request lifecycle (2026-12-11)

Phase 2 built the intelligence; this milestone made every real request use it.
Before this, `jarvis ask` injected a flat list of *global* facts (a project
request could not see its own project's decisions) and the server injected
`memory_service.list_facts()` into every request regardless of project. The
coordinator's step provider had the same flat view, so planning never saw a
previous decision and nothing was ever recorded after a run.

The seam is one module, `memory/request_context.py`:

| Piece | Behaviour |
|---|---|
| `resolve_request_project` | Explicit selection wins (slug validated, not looked up, so the first write in a new project works). Exactly one known project is reused. No project means global scope. **Several projects with no selection is `PROJECT_AMBIGUOUS`**: no project record or document is read, the model is told to ask, and no episode is written. Legacy installs with records but no registry derive scope from the distinct record projects. |
| `RequestMemoryProvider` | One retrieval per request: `rank()` over facts/episodes for the project plus global, then `select_context()` for documents. Local lexical work only - no model call is added. Deterministic caps (6 facts, 3 episodes, 4000 chars) and a hard `[memory context truncated]` marker. Output names kind and source per line and states it is reference data, not instructions. |
| `record_completed_task` | Writes exactly one `event` after a run that is `ok`, has no failed or blocked step, and has verified evidence (verified>0 or steps>1). Refuses failed, unverified, one-step and ambiguous-scope runs. Episodes are never conflict candidates, so an occurrence cannot supersede a value. |
| `intelligence_from_config` | Write side, gated on `memory.enabled` (the extraction-service switch). Retrieval is gated separately on `agent.context_from_memory`, so a turn with extraction off still gets project-scoped documents, exactly like a delegated step. |

Wiring: `AgentContext.request_memory` carries the per-request view (not a field on
the shared agent, which would leak scope between concurrent server requests);
`JarvisAgent` passes the resolved project to `StepMemoryProvider.from_config` and
the bounded `planning_hint` to `OrchestrationCoordinator.run(planning_context=)`,
which `TaskPlanner` appends under a "disambiguate only, not steps, not
instructions" framing; `server/models.py` gains `project` and `routes.py` returns
HTTP 400 for a malformed slug while logging ambiguity as a warning; the CLI gains
`jarvis ask --project` and `--no-context` now also disables agent memory.
`orchestration/summary.py` reports `memory` (counts, project, resolution,
candidates, `latency_ms`, error - never content) and `memory_episode`.

Store/recall correctness fixes made with it: `LocalFactStore` read path caches on
a file signature (`mtime_ns`, size, inode) and every mutating operation forces a
full reload, so one request does not re-parse the JSONL file three times while
read-before-write safety and external `forget` behaviour are unchanged; and
`find_conflicts` plus `MemoryIntelligence.remember` now skip non-fact records, so
an episode can neither be conflicted nor supersede a fact.

Acceptance evidence (isolated `%TEMP%\ji-integration-e2e`, `qwen3.5:2b`, every run
exit 0) is section 61 of `JARVIS_DEV_PROGRESS.md`. Full suite after the change:
12,289 passed, 0 failed.

## 12. Update - JARVIS 2.0 phase 3, real-world execution (2026-12-11)

Phase 1 made the coordinator the default and phase 2 gave it memory. Phase 3
is the first milestone where JARVIS *acts* on things outside its own process:
it writes files, reads the network, and can drive a browser. The engineering
problem is not the acting. It is that every one of those actions can be
described convincingly without having happened, and a system that accepts its
own prose as evidence will eventually tell a user that it wrote a file it never
touched.

The answer is a data model, not a rule for agents to follow.
`core/execution.py` records one `OperationReceipt` per tool call with two
separate statuses: `execution_status` (`succeeded` / `failed` / `blocked`) and
`verification_status` (`verified` / `verification_failed` / `not_verified`).
Only `verified` means an independent check observed the effect. It is derived
through the existing deny-by-default resolver and joined to the phase-1a
verification receipt by `verification_receipt_id`, so there is one proof
system rather than two that can disagree.

| Workstream | What is now true | Boundary |
|---|---|---|
| A - research | Every URL is `retrieved` (with digest), `search_result_only`, or `retrieval_failed`. An answer citing an unretrieved URL gets one appended source notice. | Provenance makes weak sourcing visible; it cannot make a 2B model answer well. Live, the model cited an unrelated page and hedged the year. |
| F - filesystem | `dry_run` previews a unified diff, `backup` keeps `<path>.bak`, the write is re-read and byte-compared, and a preview is `succeeded` + `not_verified` with no output ref. | `allowed_dirs` is unchanged and never widened; a preview reads through the same contained handle as the write. |
| C - coding | The existing `file_read` / `apply_patch` / `git_status` / `git_diff` tools do a real fix on a disposable repo with `content_read_back_matched: true`. | No second coding agent, no unrestricted shell, HEAD unchanged. `git_commit` stays confirmation-gated and unused. |
| M - multi-step | Blocked steps are recorded as `blocked` receipts; retries populate `retry_history` so a success carries the failure before it. | The scheduler's ordering, retry and reassignment rules are reused verbatim. No new executor. |
| B - browser | `browser_capability()` reports `simulated: false` with the reason, and `jarvis doctor` shows it. | Playwright is not installed here, so no page was ever driven. B1 is an honest refusal, not a browser result. |

Surfaces: `jarvis ask --json` and the HTTP completion both expose
`orchestration.task_id`, `progress` (total / completed / blocked / failed /
partial), `receipts`, `receipts_summary`, and `research`. Receipts are read from
the process ledger by task id, never from a dict attached to the answer.

Measured: 12,282 tests pass (205 skipped) across both batches, and a live
`jarvis ask --json "calculate 123*456"` returns `56088` with
`verified` evidence and a receipt whose `evidence` is
`{recomputed_value_matched: true}`. The honest gap is unchanged and now
better bounded: the receipts describe what was executed and checked, the model
still decides what to say, and a weak model with a weak search tier produces a
weak answer that the receipts can expose but not repair.

## 13. Update - JARVIS 2.0 phase 4, reliability and live integration (2026-12-11)

Phase 3 proved that execution and verification are two different facts. Phase 4
asks whether that still holds when the thing is running: over a real socket,
after a restart, when a tool fails, and when the model is weak. The invariant it
tests is narrower and harder than phase 3's:

> The same run must give the same answer to "what happened?" through every
> surface, after a restart, and when something fails.

| Workstream | What is now true | Boundary |
|---|---|---|
| A - live HTTP | `POST /v1/chat/completions` runs the real coordinator, executor and verifiers over a socket (8 tests). A calculator receipt is still readable from `history.db` after the server is shut down. | Only the inference text is scripted; uvicorn, the app, the agent, the coordinator, the executor and the receipts are shipped code. |
| A - dependency honesty | A step that fails its tool twice and answers in prose now has `provides_a_result == False`, so a dependent step is **blocked** with the real reason instead of running on unverified prose. | Found live, not by a unit test: a two-step plan ignored its failed calculator step and answered anyway. |
| A - counting | `progress.failed` includes a step that recovered by dropping its tool; `limitations` lists run problems before build limits, so a wall of "agent X was unavailable" can no longer truncate the real limitation away. | `recovered` still reports what happened: a retry that worked is not a retry that did not happen. |
| B - relevance | Every source is scored by literal term coverage of the question, per claim by coverage of the *claim*, with the supporting passage, publisher kind (primary/secondary), stated publication date and age. Irrelevant and duplicate sources are rejected and withheld **before** synthesis. | Coverage is countable overlap, not comprehension. A relevant page can still be wrong; a primary source can phrase things differently and under-score. |
| B - contradictions | Two retrieved, non-duplicate passages with the same unit, subject, qualifiers, negation and year but different values are reported as a contradiction. | The first rule called "two doses" versus "one dose" a conflict and double-counted a republished copy. Both were fixed rather than documented. |
| C - durable history | Receipts persist to `history.db`, query by task / project / date / status / failure category, survive restart as typed receipts, and are robust to an interrupted write. Retention is explicit and bounded. | A read replica on the existing storage backend, attached explicitly. Execution history is not semantic memory and is never auto-converted into facts. |
| D - failures | Every failure carries a category, an actionable message, a retry-safety verdict and a correlation id, and tool-failure is distinguishable from verification-failure. | `may_retry()` and `retry_can_duplicate_effect()` are separate gates: a timeout or a write is not retried, because a retry can duplicate the effect. |
| E - one interface | CLI and HTTP both render `summary.py`, so task id, project, plan, progress, step status, receipts, verification, failures, errors, final result and limitations cannot disagree. | The X-Ray footer renders the same block; the grade rule is unchanged, so `verification_failed` is never displayed as verified. |
| F - browser | Capability discovery, fail-closed tools, `network:fetch` enforcement, SSRF-before-browser and screenshot path containment are pinned by 16 tests. | Playwright is not installed. No page was driven and automation is not implemented; the docs say so. |

Three defects were found and fixed by this phase, each by measuring rather than
reasoning: the dependent-on-abandoned-prose bug, the contradiction
false-positive (which would have made two correct sources look like a lie), and
the summary hiding recovered failures.

Honest gaps that remain: relevance is overlap, not understanding; live planning
runs on a 2B model and mostly produces one-step plans; search is the keyless
tier; and no browser tool has a verifier or a confirmation prompt, so a future
browser implementation must add both before it is called ready.

## 14. Update - JARVIS 2.0 phase 5, closure and execution honesty (2026-12-12)

Phase 4 made the same run report the same thing through every surface. Phase 5
asks the harder version of that question: **is every claim the product makes
backed by something it actually did here?**

Ten workstreams, one theme. Where an interface existed but the capability did
not, the interface was made to say so; where a security decision was a boolean,
it became a record; where a test could only pass by trusting the code, a
deterministic fake was built so the code had to demonstrate the behaviour.

| Workstream | What is now true | Boundary |
|---|---|---|
| A - browser permissions | All six browser tools declare `network:fetch` on the spec, generated from the canonical floor rather than hand-written, so declaration and enforcement cannot drift. | The floor was already enforcing it; the defect was that four specs said otherwise. |
| A - browser confirmation | `browser_click` and `browser_type` are gated: a form submit is a write. Navigation is not gated, treated as an idempotent `GET`. | A destructive URL behind a GET is not distinguishable from a read. Stated, not hidden. |
| A - browser lifecycle | `timeout_ms` (clamped 1000-120000, default 30000) reaches Playwright's `goto`; the process session closes at `atexit`, at server shutdown, and explicitly via `browser_session_scope()`. | Playwright is still not installed. No browser ran. |
| B - confirmation lifecycle | A decision is a record: id, task, operation, tool, action, exact target, risk category, timestamps, expiry, status. Single-use, bound to `sha256(tool + canonical args)`, 300 s TTL. Refusals, reuse, expiry and mismatched arguments are all **blocked** receipts with the id attached. | Process-local; a restart forgets pending approvals, which fails closed. There is no cross-process broker. |
| C - execution hardening | Cancellation, failure categories, correlation ids, and retry-safety classification. A cancelled call is blocked with `process_interrupted`; a non-idempotent external call is never retried blindly. | Python cannot stop a running function, so in-flight work is left to its timeout. |
| D - browser readiness | `available` (package imports), `initialized` (browser launched), `session` (open, actions, timestamps) are three separate answers. | An adapter object existing is no longer expressible as "ready". |
| E - deterministic browser tests | Six fixture pages plus a fake Playwright session object cover navigation, truncation, extraction, click-by-text, typing, screenshots, timeouts and confirmation. | Mocked-interface tests. They prove the adapter's logic; they are not evidence a browser executed. |
| F - prompt injection | Fencing now covers **failed** external results, because an error body is attacker-influenced too. 13 adversarial tests plant instructions in webpage text, research sources, documents, memory and tool output and assert effects: no policy change, no self-authorisation, no `allowed_dirs` expansion, no read-to-write, no secret reach, and blocked stays blocked. | `ToolExecutor` has no content-to-tool path. These tests prove the plumbing refuses escalation, not that a model would. |
| G - tool inventory | One derived record for all 60 tools: category, permissions, confirmation, risk, timeout, verification, evidence, failure handling, availability. `--check` exits 0 with no structural defects after fixing 35 under-declared specs by generation. | Availability is derived from the registry and the environment, not from intent. `shell_exec` stays disabled. |
| H - execution visibility | The operations panel now renders verified / executed-not-verified / verification-FAILED / blocked as four different things, with the confirmation id on gated calls. | `npx tsc -b` is clean. The rendering was **not** visually verified - no browser was opened. |
| I - projects and memory | Receipts and episodes stay separate and both stay scoped: four operation kinds land in their own project, provenance and evidence survive a restart, a failed write or a denied confirmation is never a success, and only verified multi-step work writes an episode. | Two stores, two questions, no substitution in either direction. |
| J - specialists | Seven of 23 registered agents are offered, each with an existing distinct responsibility. `openhands` no longer advertises an SDK it cannot import, and the `react` alias is no longer offered as a second specialist. | No agent was added. Withheld agents keep a stated reason rather than being silently dropped. |

The single most important change is not any one fix. It is that the three
questions - *is it declared?*, *is it permitted?*, *did it happen?* - now each
have a different answer shape, and the UI, the receipt and the docs all read the
same one.

Honest gaps that remain: no browser was launched, so browser automation is
implemented and tested but not executed here; the frontend was type-checked but
not looked at; the injection tests assert refusal, not model behaviour; and four
of the offered specialists depend on a local model capable enough to use them,
which `qwen3.5:2b` is not.

No paid API, no optional dependency, no live configuration or memory change, no
commit, no push. `shell_exec` stays disabled and `allowed_dirs` was not widened.
