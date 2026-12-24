# Intelligence Routing Design

**Mission 11 — DESIGN ONLY. Status: DESIGN COMPLETE — IMPLEMENTATION NOT STARTED.**

No production configuration is changed. `MEASURED_OFFLOAD` stays
`{"qwen3.5:2b": 25, "qwen3.5:4b": 0, "qwen3.5:9b": 20}`.

Labels: **M** = measured in this repository's recorded evidence (Mission 6/9a
and Phase 12/13 docs); **E** = estimate/proposal; **S** = source audit fact.

Related documents:

- `docs/architecture/UNIFIED_SESSION_CONTRACT.md` (session/turn contract).
- `docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md` (runtime components,
  admission, residency governor).
- `docs/architecture/OPENJARVIS_P0_BENCHMARK_REPORT.md` (Mission 9a results).
- `docs/architecture/gpu-offload-optimization.md`, `production-routing.md`
  (historical Phase 13/14 evidence and dated Mission 9a corrections).
- `docs/architecture/OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md` §7.

---

## 1. Hardware and model inventory (M/S)

| Item | Value | Class |
|---|---|---|
| GPU | RTX 2050, 4 GB VRAM (laptop, power/thermal capped) | M/documented |
| CPU | Intel i5-12450H, 8 cores / 12 logical | M/documented |
| RAM | ~16 GB, shared with Windows, STT and TTS | M/documented |
| Engine | Ollama 0.40.23, local | M |
| Models installed | `qwen3.5:2b`, `qwen3.5:4b`, `qwen3.5:9b` | M |
| Current measured offload profile | 2B=25, 4B=0, 9B=20 (`engine/offload.py` `MEASURED_OFFLOAD`) | S/M |
| Default keep-alive | 30 m; swap keep-alive 5 m (`engine/ollama.py`) | S |
| Existing voice path | `LocalResponder` calls the engine directly; model fixed at voice start | S |

### 1.1 Recorded benchmark evidence

**Mission 9a sequential benchmark (M, 2026-12-18, same session):**

| Model | Offload | Cold load | Warm TTFT | Warm decode |
|---|---|---|---|---|
| `qwen3.5:2b` | 0 (CPU) | 5.72 s | 564 ms | 12.20 tok/s |
| `qwen3.5:2b` | 25 | 9.71 s | 197 ms | 37.20 tok/s |
| `qwen3.5:4b` | 0 (CPU) | 9.95 s | 746 ms | 8.94 tok/s |
| `qwen3.5:4b` | 33 (GPU) | 9.71 s | 381 ms | 33.80 tok/s |
| `qwen3.5:9b` | 0 (CPU) | 14.99 s | 1.30 s | 5.26 tok/s |
| `qwen3.5:9b` | 20 | 14.74 s | 852 ms | 9.77 tok/s |

Host state during that run: 4B GPU memory clock median 7001 MHz (no 810 MHz
cap), 2B GPU median 5501 MHz; peak 1717 MHz, max 62.6 C, max 43 W; SW
power/thermal throttle bits present. The 4B GPU run was 3.8× faster than CPU
in this session, opposite to Mission 6's throttled 3.4–3.9 tok/s GPU vs
10.7 tok/s CPU.

**Historical Phase 12/13 evidence cited in `tiered_policy.py` (M, older):**
4B fully offloaded 33.5 tok/s; 2B ~46.4 tok/s (1.4× 4B), competent at tools,
planning, code, instruction-following, excluded for arithmetic; 9B 10.4 tok/s
and not more accurate than 4B on measured hard categories — explicit
escalation only.

**Conflict to preserve honestly:** Mission 6 and Mission 9a disagree on 4B GPU
placement (throttled 3.4–3.9 vs 33.8 tok/s). Neither changes the profile:
4B=0 stays, and any change requires repeat multi-cold-start measurement and
explicit user approval (Mission 9a decision). The router must work under
either outcome because it selects *which* model, while `engine/offload.py`
selects *placement*.

**Missing measurements (must not be assumed):**

- 2B quality on real voice-style prompts vs 4B on a fixed local prompt set
  (task accuracy, instruction following, tool-call correctness, brevity).
- Per-turn prompt/prefill cost on this host (voice prompt token counts are
  not yet separated beyond Mission 9a fields).
- Load latency when swapping between a warm 4B and a fast lane model while
  STT/TTS are loaded (RAM pressure).
- Concurrency behavior (two requests in flight) on GPU and CPU.
- Voice end-to-end latency for a 2B fast lane with real memory context.
- Whether model warm-up at wake reliably avoids the 84 s cold outlier seen in
  traces.

---

## 2. Existing routing implementation (S)

### 2.1 `TieredRouterPolicy` (`learning/routing/tiered_policy.py`)

- Registered as RouterPolicy `"tiered"`; markers: fast `2b`, default `4b`,
  deep `9b` matched on size token (not substring).
- Rules: deep only when caller metadata explicitly requests
  (`escalate`/`allow_escalation`/`deep`); fast eligible when complexity ≤ 0.20
  and urgency ≥ 0.80, except arithmetic word problems and proof/reasoning
  keywords exclude fast absolutely; fast lane excluded if `has_math` and
  complexity > 0.20.
- Sticky per session: once a session chose a model, non-escalating turns keep
  that model until it becomes unavailable (avoids swap cost; bounded sticky
  map).
- Escalation moves the session up (`_remember(session, deep)`); degradation is
  reported in `TieredDecision.escalation_error`, never implied.
- Availability: missing tier model falls back gracefully to next tier;
  escalation missing deep model degrades to default with explicit error.
- `decide()` returns `TieredDecision` (`tier`, `model`,
  `escalation_requested/granted/error`, `sticky`) for honest disclosure.

### 2.2 Other selection paths

- `IntelligencePipeline._route` (`intelligence/pipeline.py:298-377`): builds
  requirements and asks the router; request-level routing result is marked
  **advisory** (`"applied": False`); the coordinator routes each *step*.
- `OrchestrationCoordinator`: per-step model choice from registered candidate
  models, timeout fallback to an alternate model, escalation after failed
  recovery (`coordinator.py:1125-1190`, `1832-1901`).
- Voice `LocalResponder`: single startup model, no router use (2.0-69).
- `intelligence/model_catalog.py` + `model_health.py`: model metadata and
  residency/health probe (reported 5 s TTL probe in roadmap; source audit
  confirms module existence).
- `OllamaClient`: applies `resolve_num_gpu(model)` per request; `prefer_model`
  sets which model keeps the default keep-alive vs swap keep-alive; no central
  load/evict queue.

Gaps: two routers (heuristic/tiered) plus step-level coordinator choice;
request-level routing advisory; voice ignores all of it; no admission control;
no cross-session residency owner; no quality/confidence-based escalation at
runtime beyond explicit metadata and failed-step recovery.

---

## 3. Target design: three brain roles

The role names are product-level; they do not require changing installed
models. Each role maps to a model chosen by measured evidence and the
availability/placement rules.

### 3.1 Roles

| Role | Purpose | Default candidate (proposal, subject to gates) | Latency budget (E) | Capability gate |
|---|---|---|---|---|
| **FAST BRAIN** | Deterministic commands and lightweight tasks: stop/exit, reminders, time/clock, short factual/casual replies, simple formatting/extraction, trivial arithmetic | `qwen3.5:2b` (fast lane) when measurement gate passes; otherwise `qwen3.5:4b` on the same path | First token ≤ 1.0 s; full reply ≤ 3 s (E) | 2B must pass the fixed prompt-set quality gate for the task classes routed to it; arithmetic/proof excluded absolutely (measured) |
| **MAIN BRAIN** | Ordinary reasoning and conversation, tool use, multi-step tasks that need reliable instruction following | `qwen3.5:4b` (default; CPU-only per current profile) | First token ≤ 2.0 s; p50 reply ≤ 6 s (E) | Baseline quality; no measured capability failure |
| **DEEP BRAIN** | Difficult reasoning, long planning, complex multi-constraint tasks, explicit model escalation, coordinator escalation after a failed step | `qwen3.5:9b` (explicit escalation only); or `qwen3.5:4b` when 9B unavailable/over RAM budget | First token ≤ 5 s (E); background/async acceptable | Never chosen automatically without an explicit escalation trigger; 9B measured not more accurate than 4B on measured hard categories, so value is limited to explicit requests/failed-step recovery |

**Explicit non-assumption:** 2B is not treated as a general "fast brain" for
every simple-looking task. It is excluded for arithmetic and proof-style
reasoning (measured), and any additional exclusion comes from the quality gate
(§5). If the fast lane declines, the turn runs MAIN BRAIN.

### 3.2 Task classification (design)

Two-stage, explainable classification producing a `TaskProfile`:

1. **Hard rules (always applied first)**:
   - Deterministic command/action path (no model) when recognised.
   - Explicit escalation metadata (`deep`, `escalate`, `allow_escalation`,
     model pin) wins.
   - Arithmetic word problems / proof-style reasoning never FAST.
   - Actions requiring confirmation/tools that fail capability on fast lane
     (measured 2B tool competence is positive, but the quality gate decides)
     are routed MAIN unless the prompt-set gate certifies the class.
2. **Feature score**: complexity score (existing estimator), query length,
   number of clauses/constraints, tool requirement, conversation length,
   retrieved-memory volume, presence of code/math, urgency hint.
3. **Confidence**: classifier returns `(tier_suggestion, confidence)` where
   confidence comes from margin between scores/rules. Low confidence
   (`< threshold`) defaults up to MAIN, never down.

Output recorded on the turn: `brain_role`, `model`, `reason_code`,
`confidence`, `applied: true`, `escalation` fields; surfaced in telemetry
(no content) and where the surface can show it, disclosed to the user.

### 3.3 Confidence thresholds (provisional, to be calibrated)

| Decision | Rule (proposal) | Status |
|---|---|---|
| FAST allowed | complexity ≤ 0.20 AND not excluded AND confidence ≥ 0.70 AND quality gate passed for task class AND latency budget sufficient | E; calibrate with prompt set |
| Escalate FAST -> MAIN | complexity > 0.20 OR excluded OR confidence < 0.70 OR fast reply fails verification/quality retry OR fast model unavailable | E |
| MAIN -> DEEP | Explicit escalation OR step-level recovery exhausted (coordinator existing behavior) OR user-selected deep model OR task requires plan length > configured limit | E; keep explicit/user path primary |
| DEEP decline | 9B unavailable or RAM pressure above threshold -> report escalation error and run MAIN; never silently claim escalation | S/P |

Thresholds are named configuration candidates, not defaults changed in this
mission. Changing any default requires the measurement gate in Mission 8 §7.4.

### 3.4 Escalation conditions and behavior

- Escalation is explicit and recorded: `escalation_requested`,
  `escalation_granted`, `escalation_error`, `reason`.
- A session that escalates stays sticky on the escalated model for that
  session unless the user resets; a later simple turn does not drag a hard
  conversation down (existing `TieredRouterPolicy` behavior, preserved).
- Escalation within a turn: if the fast model produces an answer that fails
  a deterministic check (e.g. arithmetic rule should have excluded it,
  schema/format violation, tool-call parse failure), do not retry the same
  fast model blindly; route the retry to MAIN with disclosure.
- Escalation cost: loading 9B is expensive (Mission 9a cold load ~15 s; old
  trace up to 307 s for a 9B-heavy run). Deep work must respect turn/plan
  deadlines and may be offered as "continue in background" only if a surface
  supports async responses; voice must return an honest partial/answer, not
  wait unbounded.

### 3.5 Session-pinned routing

- Every session stores `pinned_model` (if the user/API pinned one),
  `sticky_model` (last chosen, for swap avoidance), `escalated` flag and
  `allowed_roles`.
- Default: sticky model per session (avoid swapping 2B <-> 4B on every turn
  because swap costs cold-ish reloads; measured cold loads 9.7–15 s in
  Mission 9a).
- Pinned model wins over routing for that session; if pinned model is not
  installed/unavailable, fail explicitly with the routing error rather than
  silently substituting a different model (current `TieredDecision` reports
  this; runtime must surface it).
- Session pin ends with session close; no cross-session stickiness.

### 3.6 Model residency and memory pressure protection

The Residency Governor (Mission 10) owns:

- **Resident set**: at most one large generative model resident at a time on
  this hardware unless measurement proves two fit; 16 GB RAM shared with
  Windows, STT and TTS (E/M context). STT and TTS residency is separate from
  LLM residency but shares RAM.
- **Load/unload serialization**: single load queue; no two loads/evictions in
  parallel; admission permits include loading time against the turn deadline.
- **Keep-alive**: use existing Ollama keep-alive mechanism (30 m default, 5 m
  swap) via `prefer_model`; the governor, not each caller, decides preferred
  model changes; user config/env overrides remain respected.
- **Warm-up**: bounded preload of the session's anticipated default model at
  wake/session start if memory headroom allows; never preload 9B speculatively.
- **Health probe**: wrap existing residency probe (TTL 5 s) to know which
  models are loaded; treat probe failure as unknown, not as loaded.
- **Memory pressure triggers**: before loading a model, check available RAM
  estimate/health; if below headroom threshold, evict the non-preferred model
  or refuse escalation with a clear error; never trigger OS paging thrash.
- **Concurrent inference**: admission permits (default concurrency 1 on
  target; config), queue bounded with deadline; no new turn starts an
  overlapping generation that would force model swap mid-turn.

### 3.7 Fallback behavior

| Failure | Fallback | Disclosure |
|---|---|---|
| Fast model not installed/unavailable | Route MAIN; record reason | `reason=fast_unavailable`; no silent claim fast lane applied |
| Deep model not installed | Degrade to MAIN with `escalation_error` | User sees escalation not granted |
| Default model unavailable | Try next available candidate (fallback chain: default -> other installed tier -> none) | Error if none |
| Timeout on a step | Coordinator timeout fallback to another model (existing) if deadline remains; otherwise step fails honestly | Step metadata `timeout_fallback`; turn terminal failure/timeout as appropriate |
| Model returns malformed tool call / repeated failure | Bounded retry/recovery; route retry to MAIN or report failure | Failure category; no fake success |
| Inference admission queue full | Wait within turn deadline or fail `BUSY` | Typed busy error; no hidden queue growth |
| Health probe unknown | Treat as not-yet-warm; attempt load with timeout; report load failure cleanly | Error category |

No fallback may silently violate user's pinned model or escalate to a model
the user excluded.

### 3.8 Latency budgets

| Stage/role | Budget (E) | Notes |
|---|---|---|
| Deterministic fast path | ≤ 50 ms code + action time | No LLM |
| FAST first token | ≤ 1.0 s (warm) | Includes context assembly and admission wait |
| FAST reply | ≤ 3 s typical | Spoken brevity contract to bound generation |
| MAIN first token | ≤ 2.0 s (warm) | Voice/chat target |
| MAIN reply | p50 ≤ 6 s, p90 ≤ 12 s | Aligns Mission 8 §8.1 |
| DEEP interactive deadline | default ≤ 90 s p99 per request; no unbounded run | Aligns coordinator tail target; user can be offered async where supported |
| Model load | counted against turn deadline; if timeout, fail with explicit load-timeout | Cold loads measured 5.7–15 s (M) |
| Turn deadline | Per M9b contract: min(surface, session, caller); each stage gets min(stage, remaining) | No unbounded stages |

All budgets are goals requiring measurement with the Mission 9a fields plus
the proposed routing fields; none is claimed achieved.

---

## 4. Comparison: one model per session vs per-turn switching vs hybrid

Scores: 1 (poor) to 5 (excellent) for this hardware and evidence base.
Weighted criteria (weights total 1.0):

| Criterion (weight) | A: One model per session | B: Per-turn switching | C: Hybrid session-pinned |
|---|---|---|---|
| Latency / swap cost (0.22) | 4 — one load, no swaps; latency bounded by chosen model | 1 — every tier flip risks a cold-ish reload (measured 5.7–15 s cold; swap keep-alive helps only within 5 m) | 4 — sticky avoids most swaps; escalation is explicit and bounded |
| Task fit / quality (0.20) | 3 — simple turns pay deep latency; deep turns fit; user must choose well | 5 — theoretically best per turn | 4 — fast for eligible lightweight turns, MAIN for ordinary, DEEP explicit; arithmetic excluded |
| Memory/VRAM safety (0.15) | 5 — one resident model | 1 — frequent eviction/load contention on 4 GB GPU/16 GB RAM | 4 — bounded sticky resident set; escalation only on demand |
| Complexity / predictability (0.10) | 5 — trivial to reason about | 2 — hard to predict, hard to debug | 3 — explainable decisions, more rules to maintain |
| User control / disclosure (0.10) | 4 — user picks model | 2 — silent swaps unless disclosed | 5 — pinned model honored; escalation reported |
| Evidence support (0.13) | 3 — measured default 4B works | 2 — depends on missing 2B quality measurements | 4 — matches existing TieredRouterPolicy design and measured arithmetic exclusion; still gated on missing quality data |
| Failure tolerance (0.10) | 4 — one failure domain, fallback manual | 2 — failure mid-turn during swap worsens deadlines | 4 — explicit fallback chain, no silent downgrade |
| **Weighted score** | **3.85** | **2.09** | **3.94** |

Decision (proposal): **C — Hybrid session-pinned routing** implemented in the
runtime's Residency Governor + Dialogue Orchestrator using `TieredRouterPolicy`
semantics as the starting policy, gated on the missing measurements. A is the
fallback behavior if routing evidence is not approved (session keeps one
chosen model); B is rejected for this hardware because swap cost and VRAM/RAM
pressure make per-turn switching unreliable and it conflicts with honest
disclosure.

---

## 5. Measurement gates before any routing default change

1. Fixed local prompt set (held in repo/test data, not transcripts): classes =
   arithmetic/word problems, proof/reasoning, factual QA, casual chat,
   reminders/commands, tool selection/arguments, formatting/extraction.
   Compare 2B vs 4B vs 9B for accuracy and format validity at a fixed
   context. No user data in the set.
2. Voice-shaped prompt with the Context Broker token budget; measure
   prompt tokens, TTFT, decode tok/s for each candidate placement
   (CPU/GPU) under warm and cold start, using the Mission 9a harness.
3. Repeat 4B GPU vs CPU multi-cold-start measurement to resolve the Mission 6
   vs 9a discrepancy; report both; do not change `MEASURED_OFFLOAD` without
   explicit approval.
4. Swap-cost measurement: 4B -> 2B and back with STT/TTS loaded; record time
   and RAM high-water.
5. Concurrency check: two turns under admission limit 1 vs 2; measure tail
   latency and any model reloads.
6. Escalation/fallback fault-injection with fake engine (model missing,
   load timeout, malformed tool call).

Only after review + explicit approval may default roles, thresholds, or
offload profiles change. Until then the runtime runs the current default
model choice with routing disclosure but without changing model/placement
defaults.

---

## 6. Open questions

1. **(C5 USER_APPROVED policy, 2026-12-18; measurement gate open)** Qwen 2B
   remains gated and disabled by default, excluded from performance arithmetic
   and architectural proof; quality measurements precede enablement, and
   enabling 2B as default requires another explicit user approval. Whether the
   fast lane is opt-in or default after measurement, and the physical voice
   baseline, remain open. Implementation NOT AUTHORIZED.
2. **(C5 measurement unresolved)** What is the exact quality threshold for
   "passes" (e.g. ≥ 95% exact on arithmetic-free deterministic classes, zero
   format failures on tool calls)? Needs the fixed prompt-set measurement and a
   local policy decision.
3. **(C7 USER_APPROVED policy, 2026-12-18; interactive use blocked)** 9B
   escalation is explicit-only with no automatic escalation or automatic
   preload; the user is notified before explicit escalation; if 9B is
   unavailable, fall back to the main model and record the reason. Interactive
   9B use remains blocked until required measurements and further product
   approval exist; implementation NOT AUTHORIZED.
4. How should fallback from a pinned model behave when the user explicitly
   pinned a model that is unavailable: hard error vs explicit prompt?
5. Should model choice disclosure be user-visible in voice (spoken/UI) or
   only telemetry/API metadata?
6. Exact memory pressure thresholds for refusing escalation (needs RAM
   headroom measurement while STT+TTS are resident).

## 7. Risks

- **Quality regression**: enabling 2B on a class it has not been measured on
  produces confident wrong answers; the hard exclusion rules plus quality gate
  mitigate; low confidence routes up.
- **Thermal/power variance**: the same placement measured 3.4–3.9 vs 33.8
  tok/s on different days; latency budgets may be missed under throttling;
  never claim targets without re-measurement.
- **Swap thrash**: sticky routing reduces swaps; an aggressive escalation
  policy could still evict the model and blow the turn deadline on 16 GB RAM.
- **Silent swap perception**: failing to record/disclose `applied`, `model`,
  `reason` repeats defect 2.0-62; every turn record must carry these.
- **Routing/placement coupling**: router must not assume a placement; only
  `engine/offload.py` applies `MEASURED_OFFLOAD`; `JARVIS_NUM_GPU` override
  remains honored.
- **Doc/test drift**: `tiered_policy.py` docstring cites historical throughput
  figures; new docs must label them historical vs Mission 9a, not rewrite
  history.

## 8. Acceptance criteria (for later implementation)

- [ ] Every turn records `brain_role`, `model`, `reason_code`, `confidence`,
      `applied`, and escalation fields in numeric/enumerated telemetry only.
- [ ] Pinned model is never substituted silently; missing model produces an
      explicit error.
- [ ] Deterministic fast paths bypass model calls; arithmetic/proof queries
      never route to the fast tier.
- [ ] Session stickiness prevents unnecessary swaps; escalation sticks for the
      session and is disclosed.
- [ ] Residency Governor serializes loads, respects keep-alive/preferred
      model, enforces admission concurrency, and refuses loads under memory
      pressure with a typed error.
- [ ] Fallback chain works for unavailable/timeout/malformed outputs and never
      claims a successful escalation or routed tier when it did not apply.
- [ ] Measurement gates are recorded with raw results; `MEASURED_OFFLOAD`
      unchanged absent explicit approval.
- [ ] Tests cover classification rules, sticky behavior, fallback, missing
      models, admission, timeout/deadline interaction, and telemetry privacy
      (no prompt/transcript content).
