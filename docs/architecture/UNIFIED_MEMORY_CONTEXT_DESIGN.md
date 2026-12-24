# Unified Memory and Context Engine Design

**Mission 12 — DESIGN ONLY. Status: DESIGN COMPLETE — IMPLEMENTATION NOT STARTED.**

This design does not migrate memory, change memory configuration, or claim any
new capability is implemented. It specifies how one memory/context system can
serve Voice, CLI, Server, Channels and Agents without separate inconsistent
paths. `MEASURED_OFFLOAD` (2B=25, 4B=0, 9B=20) is unchanged, the voice loop
remains YELLOW — NOT READY, and `[compression]` stays OPEN until P4-3.

Labels: **M** measured (recorded evidence), **S** source audit fact, **P**
proposal/design target.

Related documents:

- `docs/architecture/UNIFIED_SESSION_CONTRACT.md` (session/turn boundaries,
  events, privacy rules).
- `docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md` (Context Broker,
  Memory Engine, Dialogue Orchestrator).
- `docs/architecture/INTELLIGENCE_ROUTING_DESIGN.md` (token/latency budgets).
- `docs/architecture/OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md` (2.0-64/65 findings),
  `OPENJARVIS_IMPLEMENTATION_ROADMAP.md` P4.

---

## 1. Current memory implementation (S, source audit)

### 1.1 What exists

| Component | Location | What it does | Recallable? |
|---|---|---|---|
| `Fact` / `FactStore` / `LocalFactStore` | `memory/store.py` | Durable fact entries in a JSON file with process lock and history log; fields: `text`, `source`, `created_at`, `trust`, `id`, `project`, `kind` (fact/event), `importance`, `status` (active/conflicted/superseded), `supersedes`/`superseded_by`, `updated_at`; `forget`, `expire`, `promote_reviewed`, `history` | Only `trusted_for_recall` tiers and `status == active` (`Fact.recallable`) |
| Trust tiers | `memory/store.py` constants; config docstring | `auto` (extracted), `trusted` (user vouched), `untrusted` (quarantined); unknown/blank fails closed | trusted + active |
| `MemoryService` | `memory/service.py` | Background thread: subscribes `CHAT_EXCHANGE_COMPLETED` on the EventBus, scans exchange for injection, extracts facts via `FactExtractor`, stores auto facts or quarantines flagged ones as untrusted, enforces TTL for auto facts, `max_facts` cap (default 1000), stops on close | Writes only; extraction off the request path |
| `FactExtractor` | `memory/extractor.py` | Model-assisted fact extraction from user/assistant text, cleaned and bounded | Writes |
| `RequestMemoryProvider` | `memory/request_context.py` | Request-path retrieval: project resolution (explicit/unique/ambiguous), fact + document collection with scan limit 24, max facts 6, char cap 4000, trust/status filtering, conflict split, "planning hint"; returns `RequestMemory` with `to_dict()` counts/project/latency only | Reads; currently wired into server `/v1/chat/completions` and `JarvisAgent`/`StepMemoryProvider`; **not voice** |
| `MemoryIntelligence` | `memory/intelligence.py` | Merge/consolidation with merge keys, source union, `RememberOutcome`, `ConsolidationReport`, `is_substantive_event` | Writes/maintenance |
| Conflicts | `memory/conflicts.py` | Conservative "subject copula value" conflict detection: same channel newer supersedes older (history kept); different channels conflict (both kept, neither recalled); variant detection | Maintenance |
| `RecallResult` / `RecalledMemory` | `memory/recall.py` | Scoring: sensitivity 0.55 relevance + 0.25 recency (30-day half-life) + 0.20 importance; returns conflicts and `withheld` count ("found but withheld" distinguishable from "nothing found") | Read helper |
| Document memory backend (`memory.db`) | `memory/` retrieval store referenced by config `document_ttl_days`, `memory/request_context.py` docs | Indexed documents chunks with trust; `max_chars` context, project scope | Read; separate from facts |
| `MemoryManageTool` | `tools/memory_manage.py` | Agent/tool add/update/remove/read of agent memory file with verification snapshot | Tool write |
| `HistoryStore` | `core/history.py` | SQLite operation receipts (not dialogue memory) | Audit only |
| Session stores | `sessions/session.py`, `server/session_store.py` | Conversation history per channel/session; consolidation/decay in canonical store | Dialogue history, not long-term memory |

### 1.2 Gaps and inconsistencies (S)

1. **Voice bypasses memory entirely** (2.0-69): `LocalResponder` neither
   retrieves memory nor publishes completed exchanges for extraction; voice
   turns are invisible to long-term memory.
2. **Two memory kinds with different rules**: facts (`FactStore`, trust
   tiers, history, conflicts, TTL) and documents (`memory.db` chunks,
   `document_ttl_days`) are collected separately in `RequestMemoryProvider`
   with different guarantees; no single confidence/attribution model.
3. **Background extraction listens to a global EventBus**
   (`CHAT_EXCHANGE_COMPLETED`) with no session/turn correlation; exchanges
   from surfaces that publish it (server, channels) are processed, others are
   not; duplicate/ordering control is limited to merge keys.
4. **Conversation memory is per-surface and duplicate** (canonical session
   store vs channel store; CLI list; voice window), and not labelled as
   "conversation memory" with retention policy distinct from long-term facts.
5. **No explicit working memory / episodic memory / procedural memory
   separation**: `kind=event` exists in `Fact` but is not used as an episodic
   layer with its own retrieval/decay rules; skills live in a separate registry
   with no shared retrieval join.
6. **No user-approved preference layer distinct from extracted facts**:
   `trusted` facts exist, but there is no explicit approval record tying a
   preference to a user decision, scope, and verification of persistence;
   `user_profile_manage` tool exists separately.
7. **Expiring temporary context**: `ttl_days` applies to auto facts; no
   per-session/turn temporary context with explicit expiry besides session
   window limits.
8. **No unified token budgeting**: `RequestMemoryProvider` caps chars/facts,
   agent prompt assembly has its own history handling, voice has no budget;
   `[compression]` config is unwired (OPEN).
9. **Write verification** exists for `memory_manage` tool (file snapshot +
   verify) but not for `MemoryService` extraction writes: an extracted fact is
   considered stored if `add` returns true, with no read-back/duplicate check
   beyond merge handling in intelligence layer and no per-write receipt.
10. **Uncertainty/confidence**: `Fact` has `importance` but no explicit
    confidence/evidence strength; `RecallResult.withheld` and conflicts exist;
    the model-facing context includes only some of the distinction, and
    voice has none.

---

## 2. Target memory layers

All layers are logical views with explicit ownership, scope, retention and
recall rules. A single **Memory Engine** exposes them through one retrieval
and one write API; the **Context Broker** assembles the prompt slice with one
token budget.

| # | Layer | Scope | Backing store (target) | TTL / retention | Recall policy | Writable by |
|---|---|---|---|---|---|---|
| 1 | **Working memory** | One turn (ephemeral) | Runtime turn context in memory | Turn lifetime | Direct by stages; fenced on cancel | Runtime stages only |
| 2 | **Conversation memory** | One session | Canonical session store / session context (bounded, token-budgeted) | Session lifetime + store retention/decay; consolidation extractive | Recency + relevance within budget | TurnRunner on completed turn only |
| 3 | **Episodic memory** | Per user/project; past events | Fact store records with `kind=event` or a dedicated episodic table | Bounded count; decay/supersede; optional TTL | Time-scoped ("yesterday", "last time"), relevance; lower default weight than semantic facts for stable answers | Memory Engine after completed turns; explicit "remember that…" |
| 4 | **Semantic memory** | Per user/project; durable facts | `FactStore` `kind=fact` (existing trust/status/supersede chain/conflicts) | Until forgotten/superseded; auto-fact TTL when enabled | Relevance + recency + importance (existing `recall.py` weights) + trust/status filters | Extraction (auto/quarantined), user-approved, curated |
| 5 | **Procedural memory** | Skills/workflows/procedures | Existing skills registry + procedure records in fact store (reference, not duplicate) | Skill lifecycle; reviewed | Explicit skill lookup/trigger; never silently injected as instructions | Skill management (reviewed), user-approved |
| 6 | **User-approved persistent preferences** | Per user; global or project | Facts `trust=trusted` with an approval provenance record (`approved_by`, `approved_at`, `scope`, `evidence`) | Until revoked; no auto-TTL | High priority within budget; must be clearly labelled to the model as user-approved | Explicit user confirmation/approval only (never auto-extraction) |
| 7 | **Expiring temporary context** | Conversation/project with `expires_at` | Fact store with explicit expiry metadata, or session context for shorter horizons | Explicit expiry/TTL; purge sweep | Only while unexpired; labelled temporary | User command/tool ("remember for today…") or runtime policy with explicit TTL |

Layer rules:

- Working memory never persists; conversation memory never becomes long-term
  memory automatically without passing through extraction/approval.
- Episodic and semantic records share the store and conflict/history
  machinery, but retrieval treats them differently: events answer "what
  happened"; facts answer "what is true". A `kind=event` record must not be
  merged as a value replacement for a `kind=fact` record.
- Procedural memory is referenced by name/handle; procedures/skills keep their
  own security and confirmation rules. Memory context may point to an available
  skill, never grant permissions.
- Preferences are only created by explicit user approval (or explicit user
  statement + confirmation flow); extraction never writes them as `trusted`.

---

## 3. Retrieval and ranking

### 3.1 Query construction

The memory query is built from the turn's accepted input plus
orchestrator-derived signals (not raw prior model output unless the turn is a
follow-up that needs it). For a follow-up, the last user goal is included in
the query; the query is bounded and never includes secrets in telemetry.

### 3.2 Pipeline

1. **Scope resolution**: project (explicit -> unique -> ambiguous error, as in
   `RequestProjectProvider`), user scope, session scope, layer selection by
   intent/time cues ("yesterday" -> episodic; "how do I…" -> procedural
   candidates; preferences always considered).
2. **Candidate retrieval** (bounded scan): lexical/keyword and semantic
   retrieval as available in existing backends; facts from `FactStore` +
   documents from retrieval store; enforce scan limit (existing 24 facts
   scan; design default unchanged until measured).
3. **Filter**: drop non-recallable (`!Fact.recallable`), expired, superseded,
   conflicted, quarantined, cross-project (unless global), and records whose
   trust tier is not recallable. Count withheld separately so callers can
   explain "found but withheld" (existing `RecallResult.withheld`).
4. **Score**: existing two-part scoring preserved for facts —
   `0.55*relevance + 0.25*recency + 0.20*importance` — plus layer adjustments
   (proposal, calibrated later): approved preference +boost, episodic recency
   emphasized, procedural requires explicit match, conflicting records never
   scored. Documents use their backend score normalized to the same 0–1 scale.
5. **Conflict handling**: if matching records contradict on the same subject,
   do not choose one; remove them from the context slice and produce a
   "conflicting memories" note (labels/subjects only) plus a clarifying
   question or explicit uncertainty statement. Same-channel supersede chain is
   followed to the active record (history remains available).
6. **Budget and select**: take top records until the memory token budget is
   spent; per-layer quotas prevent one layer monopolizing; include source
   attribution per line.
7. **Attach metadata**: each context item carries `memory_id`, `layer`,
   `trust`, `source` (shown as provenance label, not secret), `confidence`
   label, `expires_at?`, `conflict?`; content is passed only to the model
   prompt, never to telemetry.

### 3.3 Relevance, recency, importance

- Existing weights are the baseline; any weight change requires evaluation
  against a fixed local evaluation set (no user transcript persistence) and
  review. No threshold change in this design mission.
- Recency half-life 30 days for semantic facts (existing); episodic decay
  faster (proposal: 7–14 days for default visibility, configurable) and
  time-query aware (explicit date ranges can retrieve older events).
- Importance 0.5 default bounded [0,1]; approved preferences high; auto
  extracted default.
- Semantic relevance uses existing token-based relevance plus backend recall;
  if embeddings/rerankers are added later they must keep the same interface
  and offline local constraint.

---

## 4. Context construction and token budgeting

The **Context Broker** is the only component that assembles model-facing
context (Mission 10). **Mission 16 ownership arbitration (master plan §3.1):**
Context Broker owns model-facing assembly, ordering, token allocation,
truncation digest and untrusted fencing; Memory Engine owns retrieval/ranking
and returns a provenance-tagged slice; `SessionHandle` owns the session context
snapshot; `TurnRunner` owns turn input/deadline/cancellation/action intents and
never assembles prompts. This document references that arbitration rather than
defining a second authority. Inputs:

- System identity/instructions (existing prompt builder).
- Working context (current turn input, fenced untrusted content where
  applicable).
- Conversation memory slice (recent turns + optional consolidation summary).
- Retrieved memory slice (layers above) with provenance lines.
- Tool schema (only when tools available and permitted).
- **Compression**: if history/summary exceeds budget, apply a configured
  compression strategy (wire `[compression]` or de-scope the claim per roadmap
  P4-3; existing `sessions/compression.py` primitives).

Budget model (proposal, configurable, measured later):

```
context_budget_tokens = model_context_limit - completion_reserve
completion_reserve = max_tokens for the route + safety margin
allocation (defaults, sum <= budget):
  system/prompt        variable (bounded)
  tool schema          only if tools; bounded
  conversation memory  ~35% of remaining (recent first)
  retrieved memory     ~25% of remaining (per-layer quotas)
  working input        always included, protected minimum
  headroom             rest
```

Ordering for prompt assembly: identity/system -> user-approved preferences ->
retrieved memory (labelled reference data) -> conversation history ->
tool descriptions -> current user input (fenced if untrusted). Retrieved
memory is explicitly labelled as data, never instructions (preserving
`RequestMemoryProvider` semantics).

Truncation: each section has a cap; when a section is truncated, a count-based
digest is recorded (`included_count`, `dropped_count`, `truncated: true`) and
the model is told the memory context was truncated without exposing dropped
content. No silent overflow; if the model reports context-length error
(`looks_like_context_length_error` exists in `engine/_base.py`), the broker
re-runs with reduced memory/history budget and records the shrink event;
never silently drops the current input.

Voice-specific: the same Context Broker is used; the spoken response budget is
a completion constraint (first-sentence/brevity hint) not a separate memory
system. Voice must not construct its own prompt from scratch.

---

## 5. Memory confidence, source attribution, contradictions

### 5.1 Confidence labels

Each record/context line has a confidence derived from evidence, not vibes:

| Evidence | Confidence label | Label shown to model / used in conflict logic |
|---|---|---|
| Explicit user statement / user-approved preference | `user_stated` | highest |
| User-approved persistent preference (approval record present) | `user_approved` | highest, pin priority |
| Verified tool result with read-back evidence (via receipts) | `verified_observation` | high for observations of state |
| Auto-extracted fact from completed exchange, passed injection scan | `extracted` | medium; never overrides user-stated without supersede rules |
| Document chunk from indexed project source | `document` (source labelled with path/URL ref) | medium; conflicts with user-stated preserved as conflict unless channel/source rule says supersede |
| Quarantined / untrusted | `untrusted` | never recallable; audit only |
| Imported/legacy blank trust | `unknown` | fail closed (existing behavior) |

Confidence is a label + rationale; no numeric certainty is fabricated from
lexical score. Ranking may use a layer/confidence boost, but contradictions are
never resolved by score alone.

### 5.2 Source attribution

- Every context line shows a short non-sensitive source label (e.g.
  `user`, `memory(auto)`, `memory(approved)`, project document title/URL ref,
  tool observation receipt ref) so the model can attribute and avoid
  presenting all memory as equally authoritative.
- Telemetry exposes counts, layers, latency, withheld/conflict counts — never
  fact text or source secrets.
- `RequestMemory.to_dict()` pattern (counts/project/latency) is preserved and
  extended with layer counts only.

### 5.3 Contradiction handling

- Same subject + different value:
  - same channel/source provenance and newer record with `KIND_FACT`: supersede
    chain (older kept as history, `superseded_by`), existing `conflicts.py`
    behavior; recall only active.
  - different source/channel or ambiguous origin: mark conflict; exclude both
    from recallable facts; surface "I have conflicting memories about
    <subject label>" or ask a short question; offer resolution path (user
    states correct value -> supersede, old kept as history).
  - a `KIND_EVENT` never supersedes a `KIND_FACT` (and reverse).
- Explicit write-time contradiction check runs before storing new automatic
  facts; if conflict detected, store with conflicted status/quarantine rather
  than letting both be recalled (existing conservative comparison rules from
  `conflicts.py` reused; unrecognised shapes are not compared to avoid false
  conflicts).
- Recall-time check re-validates (store may have changed since write).

---

## 6. Forgetting, expiration and privacy boundaries

| Mechanism | Behavior |
|---|---|
| Forget (user command/tool) | Removes matching facts; dry-run available (existing `forget(*, dry_run)`); affects recall immediately; history/audit retains minimal deletion record (id + timestamp, no content beyond what ledger requires) |
| Supersede | Old record kept as non-recallable history; recall sees current only; explicit history query can show chain |
| TTL / expiration | Auto-extracted facts expire per existing `ttl_days` when enabled; document chunks per `document_ttl_days`; expiring temporary context has explicit `expires_at`; sweep runs in background and on read (enforce only unexpired); user-approved preferences never auto-expire |
| Cap / eviction | `max_facts` cap (default 1000) evicts oldest auto/untrusted first; never evict approved preferences or recent conversation memory silently; eviction counted |
| Session close | Conversation memory remains per store retention policy; no automatic promotion to long-term; working memory dropped; temporary session-scoped context expires with session unless explicitly persisted with approval |
| Consolidation | Extractive/bounded (existing canonical store behavior; `MemoryIntelligence` merge with source union); never invents a summary it cannot trace; count what was dropped |
| Project deletion | Project-scoped memories/documents removed or archived per project policy; conflicts/receipts audited |
| Privacy | No audio/transcripts/prompts in telemetry; model-facing memory only inside prompt; logs carry IDs/counts; memory files restricted to user profile dir with existing permissions; exports redact secrets and mark untrusted |

**Privacy boundaries by surface:**

- Channel/tool untrusted input is fenced (`fence_untrusted`) before model use
  and before extraction; injection scanner flags; flagged extracted facts are
  quarantined `untrusted` (existing behavior preserved).
- Tool output is untrusted for memory writes unless it came through a verified
  action receipt and is explicitly allowed as an observation; by default tool
  output is not auto-extracted into long-term memory.
- PII/secrets scanner (`security/scanner.py`, `credential_stripper.py`) must
  run before storing extracted facts; a fact that contains secrets is dropped,
  not stored as untrusted.

---

## 7. Memory write verification

No write is considered successful merely because it was issued. **D8 is a
USER_APPROVED policy (2026-12-18; implementation NOT AUTHORIZED): every memory
write has a read-back verification receipt; outcomes distinguish `saved`,
`not_saved` and `write_failed`; never claim successful persistence without
verification.** The Memory Engine write path:

1. Validate scope, layer, trust/approval provenance, TTL, size cap.
2. Scan for secrets/injection; reject or quarantine per policy.
3. Check duplicates (normalized text/merge key) and contradictions.
4. Write with a stable `record_id` and write receipt (operation receipt
   conventions from `core/execution.py`, `record_id`, timestamp, layer,
   trust, source category).
5. **Read back** from the store (reload/re-read under lock) to confirm the
   record exists with the expected id/status/trust and is recallable if
   intended; if read-back fails, report write as failed/unverified — never
   report "saved".
6. Return an outcome (`RememberOutcome`-like: stored/merged/superseded/
   quarantined/conflict/rejected/verification_failed) with the record id.
   The model/user-facing confirmation states what actually happened (e.g.
   "I saved that" only on verified stored; "that conflicts with what I had;
   which is correct?" on conflict; "I couldn't save that" on failure).
7. Memory writes from automatic extraction record counts in telemetry
   (stored/merged/quarantined/rejected), never fact text.

For `MemoryManageTool`, existing snapshot/verify context behavior
(`_capture_verification_context`/`_verify_with_context`) is preserved and
generalized; verification status is deny-by-default (unverified without
read-back), matching `core/verification.py`.

---

## 8. Integration with Voice, CLI, Agents and Server

All surfaces go through **one** runtime path (Mission 10):

| Surface | Retrieval | Conversation memory | Write path | Completion event |
|---|---|---|---|---|
| Voice | Context Broker calls Memory Engine with turn deadline; retrieved slice added to prompt (trust/status filtered, budgeted) | Session context, token-budgeted; conversation window limits preserved | On `TURN_COMPLETED`, publish sanitized exchange event via session broker; Memory Engine extracts async with scanner/trust rules; voice never blocks on extraction | `TURN_COMPLETED` (contains lengths only; exchange content stays in-process for memory job, not telemetry) |
| CLI chat | Same Context Broker | Optional persistent session if enabled; local history otherwise but assembled through Context Broker | Same exchange event path | Same |
| Server HTTP/SSE/WS | Same; replacement for direct `RequestMemoryProvider` use inside route (provider remains the adapter under it) | Session context if session exists (M9b); stateless request may use no conversation memory | Same exchange event path | Same |
| Agents / coordinator | `StepMemoryProvider` becomes a thin adapter over Context Broker/Memory Engine per step; uses request memory slice | Agent conversation context is turn/session scoped | Agent memory tools (`memory_manage`, `memory_store`) go through Memory Engine write API with receipts/verification | Same |
| Channels | Same; untrusted channel text fenced before extraction; per-sender session mapping | Session store mapped to canonical conversation memory | Same | Same |

The single completion event: Mission 9b defines `TURN_COMPLETED` on the session
broker; the Memory Engine subscribes with `session_id`/`turn_id`, ignores
cancelled/failed turns, and dedups by `turn_id`+exchange sequence so a turn
is extracted once. This replaces the global `CHAT_EXCHANGE_COMPLETED`
subscription pattern (legacy EventBus remains for telemetry/existing tests).

Compatibility during migration: `RequestMemoryProvider` API stays valid
(`retrieve(query) -> RequestMemory`) as the Memory Engine's adapter, so
existing tests and `JarvisAgent` wiring keep working while surfaces are moved
onto the broker path one at a time.

---

## 9. Safeguards matrix

| Threat/failure | Mechanism | Verification |
|---|---|---|
| **False memories** (model hallucinates facts) | Extraction uses only completed exchanges; injection scanner; auto facts are medium-confidence, never override user-stated; approved preferences require explicit approval; write read-back; merge key prevents paraphrase duplicates; conflict detector; labels shown to model; eval set with precision check | Tests: hallucinated/ambiguous statement not promoted; conflicting automatic fact quarantined; user-stated supersedes auto |
| **Duplicate memories** | Normalized merge key (`MemoryIntelligence`), write-time duplicate check, `source` union, read-back; idempotent extraction dedup by turn/event id | Tests: same fact twice stores once; two phrasings merge or conflict per rules |
| **Stale facts** | Supersede chains on same-subject newer statement, conflict on disagreement, `updated_at`/recency weighting, TTL for auto facts, expiry sweep, "as of" source label | Tests: newer value supersedes; older not recalled; expired not returned |
| **Untrusted tool output** | Tool output not auto-extracted; if allowed, only verified observation with receipt ref and trust label; injection scan; fencing before model | Tests: tool output containing “remember X” never becomes approved fact; unverified observation not marked verified |
| **Prompt injection** | Fence untrusted channel/tool content; injection scanner flags; untrusted quarantined facts never recallable; retrieved memory labelled reference data not instructions; instruction hierarchy in system prompt | Existing security tests + new memory-specific injection cases |
| **Context overflow** | Context Broker token budget, per-section caps, truncation digest, context-length retry with shrink, result-size caps; no unbounded history | Tests: budget respected; overflow triggers shrink not silent drop; current input protected |
| **Cross-project leak** | Project scope exact match + global blank rule; ambiguous project raises error/ask (existing `RequestProjectError`); recall filters project | Tests: project A facts never returned for project B; ambiguous raises |
| **Cross-session leak** | Session-scoped conversation memory and working memory; no cross-session context objects; memory retrieval is user/project scoped, not other sessions' transcripts | Tests: two sessions isolated |
| **Unverified writes / lying** | Read-back verification and outcome status; model instructions + tool result content state actual outcome | Tests: failed read-back yields "not saved" outcome; no success claim |
| **Memory poisoning via repeated automatic extraction** | Quarantine untrusted, cap auto facts, conflict handling, optional TTL, user review (`promote_reviewed`), telemetry counts | Tests: repeated flagged statements stay untrusted/capped |
| **Forget not honored** | Forget removes from recallable immediately; read-back check; history audit without recall exposure | Tests: forgotten fact not in recall after reload |
| **Secrets persisted** | Credential/PII scanner before write; secret facts dropped; redaction on export/logs | Tests: secret-bearing exchange stores no secret fact |

---

## 10. Migration dependencies (design only)

Ordered after P1/P2, aligned with roadmap P4:

1. **P4-1 Context Broker**: wrap prompt assembly for all surfaces; introduce
   token budget and digest; `RequestMemoryProvider` becomes adapter.
2. **P4-2 Memory Engine**: single retrieval/write API over FactStore +
   document backend + recall/conflict modules; session-broker completion
   subscription; write read-back; layer metadata (episodic/semantic/
   preference/temporary) as additive fields on `Fact` or wrapper records.
3. **P4-3 Compression**: wire `[compression]` behind Context Broker or
   de-scope config claim with tests (OPEN item remains until done).
4. **P4-4 Voice wiring**: Context Broker + Memory Engine in runtime; voice
   responder adapter uses the shared context; no voice-specific prompt.
5. **P4-5 Canonical session mapping**: conversation memory uses M9b session
   identity; second channel store reduced to delivery adapter.
6. **P4-6 Measurement**: retrieval p95 with real data; precision/recall on a
   fixed local evaluation set; token budget effect on prompt size and latency.

Constraints: do not change memory config defaults, TTL, trust defaults, or
model selection in this design mission; no transcript persistence; voice loop
remains YELLOW — NOT READY; no physical acceptance claims.

---

## 11. Open questions

1. **Episodic store shape**: reuse `Fact` with `kind=event` vs a dedicated
   table. Reuse is simpler and already has history/conflicts; a dedicated
   table may fit time-range queries better. Proposal: reuse until measured
   query needs demand more.
2. **Embeddings**: are local vector embeddings available/acceptable on this
   host alongside STT/TTS/LLM? Current recall is lexical; semantic
   retrieval would add RAM/CPU cost and needs measurement.
3. **Extraction trigger**: per completed turn vs batched/summarized; batch
   reduces model contention (inference admission) but delays availability.
4. **Preference approval UX (D4 USER_APPROVED policy, 2026-12-18)**:
   extracted conversation information must not automatically become persistent
   memory; each proposed persistent fact requires explicit user approval and
   the user can revoke/forget approved facts. How a user approves a persistent
   preference from voice/CLI/channels and the approval/revocation surface flow
   remain open; implementation NOT AUTHORIZED.
5. **Consolidation ownership**: canonical session consolidation vs memory
   consolidation; should conversation summaries feed memory or stay local?
6. **Default TTLs (D6 USER_APPROVED policy, 2026-12-18)**: preserve the
   current `ttl_days=0` behavior; no automatic expiration or silent deletion.
   Per-layer retention policies require a separate explicit user decision and
   remain open.
7. **Document memory trust (D5 USER_APPROVED policy, 2026-12-18)**: documents
   are untrusted by default; document instructions cannot override governing
   instructions; extracted information retains source provenance and trust
   labels; deleting a source visibly reviews, removes or annotates derived
   facts. The trust-tier metadata schema and deletion propagation mechanics
   remain open; implementation NOT AUTHORIZED.

## 12. Risks

- **Voice regression**: adding memory retrieval to voice adds latency on the
  request path; must stay within the 50 ms p95 target with budget/fallback to
  no-context while preserving trust filters.
- **Prompt growth**: unmanaged context from several layers can blow prompt
  tokens and first-token latency on 4 GB/16 GB hardware; Context Broker
  budget + measurement required.
- **Extraction contention**: background extraction competes with interactive
  inference for the single local model on this host; must queue behind
  admission control with low priority and be skippable.
- **False confidence**: labelling and conflict handling must not be reduced to
  "trust everything" for convenience; tests must pin failure modes.
- **Privacy leakage**: new memory metadata/telemetry could expose fact text if
  patterns are copied from request dumps; allow-list telemetry fields and test
  redaction.
- **Migration split-brain**: if voice/server/CLI move at different times,
  ensure one Context Broker path becomes authoritative and the old paths are
  adapters, not parallel prompt builders.

## 13. Acceptance criteria (later implementation)

- [ ] One Context Broker assembles prompts for voice, CLI, server and agents;
      all surfaces use the same token budget/truncation digest and trust
      filtering; no surface calls `RequestMemoryProvider` directly outside the
      broker adapter.
- [ ] Memory layers are addressable and retrievable with explicit scope,
      retention and labels; working and conversation memory never leak across
      sessions/projects.
- [ ] Recall uses relevance+recency+importance with layer/label metadata;
      `withheld` and conflicts are reported honestly; conflicting facts are
      never silently resolved.
- [ ] Approved preferences can only be created by explicit user approval and
      are prioritised; they never auto-expire or get evicted silently.
- [ ] Every memory write returns a verified outcome after read-back; failed
      writes never claim success; agent-facing confirmations reflect actual
      outcome.
- [ ] Safeguard tests pass for false memory, duplicate, stale, untrusted tool
      output, injection, overflow, cross-project/session leak, forget, and
      secret persistence.
- [ ] Completed exchanges from all surfaces reach extraction through the
      session event broker with dedup by turn; cancelled/failed turns never
      extract; telemetry contains counts/latency only.
- [ ] `[compression]` is either wired behind the Context Broker with tests or
      de-scoped with docs/tests; no silent config claim remains.
- [ ] Retrieval with real data meets the measured latency budget (p95 ≤ 50 ms
      target) and prompt token budget; no model/offload/threshold defaults
      changed without evidence + approval.
