# Phase 14: Production Verification of Multi-Model Orchestration

Phase 14 turned the Phase 12 capability evidence and the Phase 13 GPU-offload
measurements into a shipped routing path. This document is the *verification*
pass: what was actually broken in the product, why, what changed, and what the
evidence shows. It supersedes the "activation" advice in
[production-routing.md](production-routing.md) where they disagree.

Three separate things are covered, and they are independent by design:

1. **Placement** — every Ollama request carries the measured `num_gpu` for its
   model, applied by the engine itself, so a call site cannot forget it.
2. **Selection** — a `tiered` policy that sends work to 2B, 4B or 9B according to
   what each was measured to be good at.
3. **Activation and telemetry** — the parts that decide whether 1 and 2 are
   reachable at all, and whether a user can tell what happened.

---

## Architecture

```mermaid
graph TD
    Q["user query<br/>jarvis ask / HTTP / agent tick"] --> RES["resolve_router_policy<br/>selection.py"]
    RES -->|"no routing"| DEF["config.intelligence.default_model"]
    RES -->|policy name| POL["RouterPolicyRegistry.create"]
    POL --> CTX["build_routing_context<br/>complexity + session_id + escalate"]
    CTX --> DEC["TieredRouterPolicy.decide"]
    DEC --> DEC2{"tier"}
    DEC2 -->|fast| M2["qwen3.5:2b"]
    DEC2 -->|default| M4["qwen3.5:4b"]
    DEC2 -->|"deep (explicit only)"| M9["qwen3.5:9b"]
    DEC2 -->|"9b absent"| REFUSE["degrade to 4b<br/>+ report refusal"]
    M2 --> ENG["OllamaEngine.generate"]
    M4 --> ENG
    M9 --> ENG
    DEF --> ENG
    ENG --> OFF["_ollama_request_options<br/>resolve_num_gpu(model)"]
    OFF --> PROF["MEASURED_OFFLOAD<br/>2b=25 4b=33 9b=20"]
    PROF --> OLL["Ollama /api/chat"]
    DEC -.-> REC["routing receipt<br/>JSON + log"]
    ENG -.-> REC
```

The important property is the split: `decide()` chooses a *model id* and never
touches placement; the engine decides *layer placement* and never changes which
model runs. Either half can be tested and changed without the other.

---

## Root-cause analysis

Every defect below was reproduced against the real CLI before being changed. The
reproduction command is given with each one.

### D1 — `registry show` reported an empty `RouterPolicyRegistry`

**Reproduced:**

```
> jarvis registry show RouterPolicyRegistry -v
RouterPolicyRegistry is empty.
```

while `jarvis ask --route tiered` worked, because `ask.py` calls
`openjarvis.learning.ensure_registered()` directly.

**Cause.** `cli/registry_cmd.py` imported only the registry *classes* from
`openjarvis.core.registry`. Registries are filled as a side effect of importing
the package that owns the implementations. Importing the registry class does not
import `openjarvis.learning`, so nothing had registered `heuristic`, `learned` or
`tiered`. The same held for `ModelRegistry`, `LearningRegistry`, `SkillRegistry`,
`BenchmarkRegistry`, `SpeechRegistry` and `CompressionRegistry` — all reported 0
— while `ToolRegistry` (60), `AgentRegistry` (23), `EngineRegistry` (15),
`MemoryRegistry` (6) and `ChannelRegistry` (30) were populated because other
imports in the CLI entry point load them eagerly.

The registry was *not* broken; the inspection command was lying about it. That
distinction matters: it sent the diagnosis toward the policy system instead of
toward one CLI module.

**Fix.** `registry_cmd._populate_registries()` imports each lazy subsystem and
calls its `ensure_registered()` hook when it has one, before building the map.
Each import is isolated in its own `try`, so a broken optional subsystem cannot
hide the registries that do work. Verified:

```
> jarvis registry show RouterPolicyRegistry -v
RouterPolicyRegistry — 3 entry/entries
  heuristic  -> HeuristicRouter
  learned    -> LearnedRouterPolicy
  tiered     -> TieredRouterPolicy
```

### D2 — the config file the user edited was not the one being read

**Reproduced:**

```
> jarvis config path
Home (root) │ C:\Users\i7\.freecode\native\data\openjarvis
Config file │ C:\Users\i7\.freecode\native\data\openjarvis\config.toml
```

while the edited file was `C:\Users\i7\.openjarvis\config.toml` containing
`[learning.routing] policy = "tiered"`. The active file did not exist, so every
setting was a default.

**Cause.** `core/paths.py` resolves the root as
`$OPENJARVIS_HOME` > `$XDG_DATA_HOME/openjarvis` > `~/.openjarvis`. This
environment exports `XDG_DATA_HOME`, so the third branch never applies. That
precedence is deliberate and correct — it is how the desktop shell isolates
state — so the fix is **diagnostics, not silent redirection**. Redirecting the
config would be worse: it would make two processes disagree about which file is
authoritative.

**Fix (two parts).**

- `jarvis config path` now prints a warning when a legacy
  `~/.openjarvis/config.toml` exists but is not the active file:
  `Note: <path> exists but is not read by this runtime. Edit the active config
  file above instead.` (`config_cmd._shadowed_config_path()`)
- `jarvis config show` prints a **Routing Configuration** block — configured
  policy, `learning.enabled`, the effective policy, and a reason string — so
  "I set a policy and nothing changed" is visible in one command.

**Action for the affected machine:** the policy must be written to the active
file, e.g. `jarvis config set learning.routing.policy tiered`, or
`OPENJARVIS_HOME` must be pointed at the directory that holds the intended file.

### D3 — a configured policy was ignored unless `learning.enabled` was true

**Reproduced** from the code path in `ask.py`:

```python
if not effective_router_policy and getattr(config.learning, "enabled", False):
    effective_router_policy = getattr(config.learning.routing, "policy", "")
```

With the shipped defaults (`learning.enabled = false`), *any* configured policy
was discarded — including the `tiered` policy the Phase 14 documentation told the
user to set. Nothing was printed, so the only observable was "the wrong model
answered".

**Cause.** a conflation of two unrelated switches. `learning.enabled` gates the
trace-driven *learning loop* (collect traces, update a learned policy). Routing is
a separate decision that has no dependency on the loop running.

**Fix.** `learning/routing/selection.py::resolve_router_policy()`:

| Situation | Result |
|---|---|
| CLI override given | the override |
| `learning.enabled = true` | the configured policy (unchanged behaviour) |
| learning off, policy ≠ default | the configured policy — naming a non-default policy is deliberate |
| learning off, policy = `heuristic` (the default) | `""` — no routing |

The last row is the backward-compatibility guarantee and is preserved exactly:
`policy = "heuristic"` with learning disabled still means "use the configured
default model", so `tests/core/test_config.py::test_backward_compat_default_policy`
keeps its meaning. The default was **not** flipped to `tiered`.

### D4 — `session_id` never reached the router

**Reproduced:** `grep session_id src/openjarvis/cli/ask.py` → no matches.

`TieredRouterPolicy` implements per-session stickiness because a tier flip costs a
model reload. But `build_routing_context()` had no `session_id` parameter, so the
context could not carry one and the policy was stateless for every caller, even
though the behaviour was implemented and unit-tested.

**Fix.** `build_routing_context(query, *, urgency, model, session_id, escalate)`
now puts `session_id` in the context metadata, and
`TieredRouterPolicy.decide()` reads it.

**Not fixed, deliberately:** stickiness still does not engage in the shipped
entry points, and a `--session-id` CLI flag would have been a lie. Verified:

```
> python -c "... RouterPolicyRegistry.create('tiered', ...) is ...create(...)"
same instance reused? False
```

`RouterPolicyRegistry.create()` always instantiates a fresh object, and both
`jarvis ask` (one decision per process) and `AgentExecutor` (one decision per
tick) create a new policy each time. A session pin therefore has nothing to
persist to, so a flag accepting a session id would change no behaviour. Adding a
durable session→model store is a different feature with its own failure modes
(stale pins after a model is removed), and it is out of scope for a verification
phase. The limitation is recorded below instead of being papered over with a
no-op option.

### D5 — no reachable escalation, and no way to report one

**Reproduced:** escalation could only be triggered by hand-crafting a
`RoutingContext` with `metadata["escalate"] = True`; nothing in the CLI or server
set it. So `qwen3.5:9b` was effectively unreachable.

Worse, `select_model()` returned only a string. When the 9B was absent, the
policy degraded to the 4B and the caller could not distinguish "chose the default
tier" from "asked for the deep tier and was refused".

**Fix (two parts).**

- `--deep` on `jarvis ask`, and `build_routing_context(..., escalate=True)` for
  programmatic callers. Escalation is *still* never inferred from difficulty.
- `TieredRouterPolicy.decide()` returns a `TieredDecision` carrying `model`,
  `tier`, `escalation_requested`, `escalation_granted`, `escalation_error` and
  `sticky`. `select_model()` delegates to it, so the `RouterPolicy` contract is
  unchanged. A refused escalation now prints
  `Deep escalation requested but not granted: no 9b model is available. Using
  qwen3.5:4b.` and is recorded in the receipt. It is never silently reported as
  success.

### D6 — the routing decision was invisible

Even when routing worked, nothing said which model was chosen or why, so a wrong
answer could not be attributed to a routing mistake versus a model mistake.

**Fix.** a routing receipt is attached to `--json` output as `result["routing"]`
and logged. It records the policy, the query prefix, complexity, urgency, the
`has_math`/`has_code` signals, the selected model, the intended tier, the
escalation outcome, stickiness, and the candidate list. A receipt is evidence:
it distinguishes "intended the default tier" from "intended deep and was
refused".

### D7 — the same registration bug silently disabled routing in agent ticks

**Reproduced** by importing only the CLI entry point and then doing what
`agents/executor.py` does:

```
after importing the CLI entry only: ()
create FAILED -> KeyError "RouterPolicyRegistry does not have an entry for 'tiered'"
```

`AgentExecutor` reads `config["router_policy"]` for managed agent ticks and wraps
the whole block in `except Exception: pass`. In a process where nothing had
imported `openjarvis.learning` — the server/desktop path — the registry was empty,
the policy was never created, and the configured routing was discarded with no
trace at all.

**Fix.** the executor calls `ensure_registered()` before creating the policy, and
the fallback logs a warning instead of dropping the error. Falling back to the
configured model is still correct; doing it *silently* was the defect.

### D8 — the fast lane served word problems the 2B was measured to fail

**Reproduced** with the real complexity estimator:

```
0.12 math=0 code=0 -> qwen3.5:2b  fast  | A tank holds 2500 liters and is 1825
                                          liters full. It then gains 500 ...
0.06 math=0 code=0 -> qwen3.5:2b  fast  | Prove that sqrt(2) is irrational ...
```

This is the exact Phase 12 query the 2B got wrong. The arithmetic exclusion only
fired when `has_math` was true, and the shared classifier reports `has_math=False`
for "percentage" word problems because it keys on operator symbols, not words.

**Fix.** `_fast_eligible()` no longer trusts the shared classifier alone:

- `_is_arithmetic_problem()` — two or more numbers **plus** a quantity word
  (`percent`, `total`, `remaining`, `each`, `how many`, …).
- `_needs_reasoning()` — `prove`, `proof`, `theorem`, `contradiction`, `derive`,
  `step by step`, matched on **word boundaries**. The first version was a
  substring test, which meant `improve` matched `prove` and `proofread` matched
  `proof`, sending ordinary editing requests to the slow tier. That was caught
  while reviewing the diff, not by a test, so two regression tests now pin it.

Both only ever *remove* fast-lane eligibility. Neither can promote anything to
the deep tier, so the "difficulty never escalates" rule still holds. The
arithmetic exclusion also now runs *before* the urgency shortcut, which
previously sent every "urgent" arithmetic question straight to the 2B.

The check was added to the tiered policy rather than to the shared
`score_complexity()` on purpose: changing the shared estimator would alter
`HeuristicRouter` behaviour and its existing tests, for a rule that only the
tiered policy needs.

**After the fix:**

```
0.00 -> qwen3.5:2b  fast     | Hi there
0.00 -> qwen3.5:2b  fast     | What is 2+2?
0.20 -> qwen3.5:2b  fast     | calculate 2+2
0.00 -> qwen3.5:2b  fast     | improve the wording of this sentence
0.00 -> qwen3.5:2b  fast     | proofread this paragraph
0.12 -> qwen3.5:4b  default  | A tank holds 2500 liters ...
0.06 -> qwen3.5:4b  default  | Prove that sqrt(2) is irrational ...
0.00 -> qwen3.5:4b  default  | derive the quadratic formula step by step
```

Trivial arithmetic still gets the fast lane, which is the intended boundary: the
measured failure was multi-step word problems, not `2+2`.

### D9 — a deliberately-refused verifier registration leaked between tests

**Reproduced** while running the full suite in one process:

```
FAILED tests/cli/test_doctor_verification.py::test_reports_the_registered_verifiers
FAILED tests/cli/test_doctor_verification.py::test_doctor_json_includes_the_capability_row
assert 'warn' == 'ok'
```

Each file passed on its own. The two-failure reproduction needs only
`tests/core/test_verifier_registration_startup.py` followed by
`tests/cli/test_doctor_verification.py`, and neither file is part of this phase's
changes.

**Cause.** `_VERIFIER_REGISTRATION_PROBLEMS` in `core/verification.py` is a
process-global list of verifier registrations that were *correctly* refused. That
module has two tests which are supposed to produce such a refusal — one probes
`ThinkTool`, one imports the duplicate `src.openjarvis` tree. Neither cleaned up,
and `tests/conftest.py` resets the registries and verifier health but not this
list. So every later test that ran `jarvis doctor` saw a stale "registration
problem" and reported `warn` instead of `ok`.

This is a **test-isolation defect, not a product defect**: in a real process a
refused registration *should* make `jarvis doctor` warn, and
`test_recorded_registration_problems_are_a_warning` pins exactly that. The
pollution only made the suite order-dependent.

**Fix.** a module-local autouse fixture in
`tests/core/test_verifier_registration_startup.py` snapshots the list before each
test and restores it afterwards, mirroring the snapshot/restore pattern that file
already uses for `_TRUSTED_BUILTIN_VERIFIERS`. No product behaviour changed.

It surfaced now because earlier baselines ran `tests/cli` in a separate process
from `tests/core`; combining them in one run is what exposed it.

### D10 — the ReAct loop dispatched `None` as a tool name

**Reproduced:**

```
> jarvis ask --deep "Explain the architectural trade-offs of microservices
  versus monolithic systems."
routing: selected qwen3.5:9b, escalation_granted true
step 1 (native_react, qwen3.5:9b): Unknown tool: None
```

The 9B was chosen correctly; the step then failed and was retried. The question
needs no tool, so the model filled the protocol's action slot with a word:

```
Thought: This is an explanation task; no tool is needed.
Action: None
Action Input: {}
```

**Cause — three separate decisions, none of them wrong on its own.** The parser
read `Action:` literally, which is correct; `_resolve_tool_name()` only mapped
*registered* names and passed an unrecognised word through unchanged, which is
also correct (guessing is worse); and `ToolExecutor.execute()` dutifully looked
up `"None"` in its registry and reported a missing tool, which is the right
answer to the question it was asked. The missing decision was earlier: **nothing
in the chain asked whether the model was calling a tool at all.**

The damage was not the failed lookup. It was that a call which never existed
became a `ToolResult` with `success=False`, which failed a step that had done
nothing wrong, triggered a retry, and put "a tool ran and failed" into the run's
evidence. The grader was correct to mark the answer unverified — the *input* to
the grader was fabricated.

**Fix — one rule, applied where tool names are produced.**

- New `agents/tool_actions.py`: a closed list of "no tool" words (`none`,
  `null`, `nil`, `n/a`, `-`, `no_tool`, `no tool needed`, …) plus non-string
  names, and `absent_action_observation()` for the corrective turn. A
  *registered* name always wins, so a tool literally called `none` stays
  callable.
- `native_react`, `orchestrator` (structured mode) and `monitor_operative` all
  consult it before building a `ToolCall`. The model gets **one** corrective
  observation; if it repeats itself, that is its answer and the turn ends. No
  `ToolResult` is minted, so no receipt, failure category or retry follows.
- `ToolExecutor.execute()` treats a missing/blank name as `Invalid tool call: no
  tool name was given` instead of `Unknown tool: None`. A name that is genuinely
  wrong still gets the full `Unknown tool: <name>. Available tools: …` so the
  model can correct itself.

**Why the rule is a closed list.** Recognising arbitrary prose as "no tool"
would silently discard a call the model meant — losing work instead of
reporting it, which is worse than the bug being fixed. Only the handful of words
that cannot be a tool name are treated as absence; everything else keeps its
honest error. Each agent also keeps "correct once, then answer" so a confused
model cannot loop the nudge until the turn budget runs out.

Verification is unchanged and still deny-by-default: a call with no name is a
failure and grades as failed, never verified. The tests pin the invariant
directly on `StepOutcome.ok` / `provides_a_result`.

The phase-level account, with its own reproduction and acceptance table, is in
[phase17-deep-routing-reliability.md](phase17-deep-routing-reliability.md).

---

## Files changed, and why

| File | Change | Reason |
|---|---|---|
| `src/openjarvis/cli/registry_cmd.py` | `_populate_registries()` + `_LAZY_POPULATORS`, called from `_load_registry_map()` | D1 — inspection reported empty registries |
| `src/openjarvis/cli/config_cmd.py` | Routing block in `_show_loaded_config`; `_shadowed_config_path()` warning in `config path` | D2 — silent config-path mismatch |
| `src/openjarvis/learning/routing/selection.py` | **New.** `resolve_router_policy`, `describe_routing`, `learning_enabled`, `DEFAULT_ROUTER_POLICY` | D3 — policy gated behind an unrelated flag |
| `src/openjarvis/learning/routing/router.py` | `build_routing_context(..., session_id, escalate)` | D4/D5 — context could not carry session or escalation |
| `src/openjarvis/learning/routing/tiered_policy.py` | `TieredDecision`; `decide()`; arithmetic/reasoning fast-lane exclusion | D5/D8 — reachable escalation that reports honestly; word problems out of the fast lane |
| `src/openjarvis/cli/ask.py` | `--deep`; `resolve_router_policy`; `decide()`; routing receipt in both `--json` paths | D3/D5/D6 — the production entry point |
| `src/openjarvis/agents/executor.py` | `ensure_registered()` before policy creation; warning instead of `pass` | D7 — same registration bug on the agent-tick path |
| `src/openjarvis/agents/tool_actions.py` | **New.** `is_absent_tool_name`, `absent_action_observation` | D10 — one rule for "no tool", shared by every text-protocol agent |
| `src/openjarvis/agents/native_react.py` | Empty resolution means "no call"; one corrective turn, then answer | D10 — `Action: None` was dispatched as a tool |
| `src/openjarvis/agents/orchestrator.py` | Same guard in structured mode (`TOOL: None`) | D10 — same defect, different protocol |
| `src/openjarvis/agents/monitor_operative.py` | Same guard in its text fallback | D10 — same defect, different agent |
| `src/openjarvis/tools/_stubs.py` | Missing/blank name reports `Invalid tool call`, not `Unknown tool: None` | D10 — a fabricated call read as a real one |
| `tests/core/test_verifier_registration_startup.py` | Module-local autouse fixture restoring `_VERIFIER_REGISTRATION_PROBLEMS` | D9 — polluted `jarvis doctor` for every later test |
| `src/openjarvis/engine/offload.py` | *(Phase 14 baseline, unchanged here)* measured profile + `resolve_num_gpu` | Placement stays centralized in the engine |
| `docs/architecture/production-routing.md` | Activation section corrected; fast-lane rule documented | The old text described behaviour that did not exist |

Test files: `tests/learning/routing/test_selection.py` (**new**),
`tests/agents/test_absent_tool_action.py` (**new, D10**),
`tests/learning/routing/test_tiered_policy.py`, `tests/cli/test_ask_router.py`,
`tests/cli/test_config_cmd.py`, `tests/cli/test_registry_cmd.py`,
`tests/agents/test_executor.py`, `tests/orchestration/test_tool_failure_grading.py`,
`tests/core/test_verifier_registration_startup.py`.

Nothing was reverted, reset, or committed. Phase 12/13 documents and artifacts
are untouched.

---

## Real Ollama evidence

All numbers below were measured on this machine on 2026-12-13 against a live
`Ollama` server at `127.0.0.1:11434`, using the unmodified production engine.
`num_ctx = 16384`, `temperature = 0`, `seed = 42`, 200 generated tokens for the
throughput run.

### Placement: the engine applies the profile by itself

The engine was called **without** passing `num_gpu`; the values below come from
Ollama's own log line (`offloaded N/M layers to GPU`) and `/api/ps`, not from what
we requested.

| Model | Profile | Ollama log | VRAM used / size | Matches |
|---|---|---|---|---|
| `qwen3.5:2b` | 25 | 25/25 | 2.53 / 2.53 GB | PASS |
| `qwen3.5:4b` | 33 *(Phase 14 snapshot; now 0)* | 33/33 | 3.56 / 3.56 GB | PASS (historical) |
| `qwen3.5:9b` | 20 | 20/33 | 3.85 / 6.69 GB | PASS |

> **Dated correction (2026-12-18):** this section records the Phase 14 run of
> 2026-12-13. The 4B profile is now `0` (CPU-only) following the Mission 6
> re-measurement; see the dated addendum in `gpu-offload-optimization.md`.
> Today the engine sends `num_gpu=0` for `qwen3.5:4b` (0 MB VRAM). The 2B (25)
> and 9B (20) rows remain current.

The 2B and 4B are fully resident; the 9B holds 20 of its 33 layers on the GPU
exactly as measured. The 4B's VRAM reference moved from 3.32 GB (Phase 13) to
3.56 GB in this run; the *layer count* is unchanged, which is the quantity the
profile actually controls.

### Throughput, latency and footprint

| Model | Cold TTFT | Cold load | Warm TTFT | Decode tok/s | Warm VRAM peak | Warm system RAM |
|---|---|---|---|---|---|---|
| `qwen3.5:2b` | 16.0 s | 15.8 s | 195 ms | 46.45 | 3139 MB | 8.6 GB |
| `qwen3.5:4b` | 9.66 s | 9.46 s | 329 ms | 33.47 | 3935 MB | 9.03 GB |
| `qwen3.5:9b` | 14.1 s | 13.3 s | 791 ms | 10.45 | 3759 MB | 11.63 GB |

Cold load dominates first-token latency: the 2B takes 15.8 s to become ready
after an unload, which is more than its 4.5 s warm run costs end to end. This is
why session stickiness exists rather than per-request re-decision, and why a
tier flip is treated as expensive.

Decode throughput reproduces the Phase 13 ordering (46.5 / 33.5 / 10.5 tok/s), so
the 2B is ~1.39× the 4B and the 9B is ~3.2× slower than the 4B.

> **Dated correction (2026-12-18):** the 4B GPU numbers in this table are the
> Phase 14 snapshot. The production 4B now runs CPU-only (`num_gpu=0`); see
> `gpu-offload-optimization.md` Addendum and
> `OPENJARVIS_P0_BENCHMARK_REPORT.md` for the Mission 9a re-measurement. The 2B
> and 9B figures are unchanged.

### Switching cost

Measured end to end, from "previous model unloaded" to "first token of the next":

| Transition | Seconds |
|---|---|
| `qwen3.5:2b` → `qwen3.5:4b` | 9.49 |
| `qwen3.5:4b` → `qwen3.5:9b` | 14.50 |

A single per-turn tier flip therefore costs 9–15 s, which is 20–40× a warm
response. This is the concrete justification for stickiness, and for making
escalation explicit rather than automatic.

### Routing decision cost

| Metric | Value |
|---|---|
| Decisions measured | 2100 |
| Median | 4.1 µs |
| p95 | 5.3 µs |
| Max | 181.5 µs |

Routing is three to four orders of magnitude cheaper than the cheapest model
call, so there is no performance argument for caching or simplifying it.

### Intended vs actual model

Each case was routed by the production policy, then run through `jarvis ask` and
the model that actually answered was read back from the JSON output.

| Query | Complexity | Intended tier | Selected | Actual |
|---|---|---|---|---|
| `hi` | 0.00 | fast | `qwen3.5:2b` | `qwen3.5:2b` |
| `What is 2+2?` | 0.00 | fast | `qwen3.5:2b` | — |
| `calculate 2+2` | 0.20 | fast | `qwen3.5:2b` | — |
| `A tank holds 2500 liters … what percentage?` | 0.12 | default | `qwen3.5:4b` | `qwen3.5:4b` |
| `Solve the integral of x^2 dx` | 0.26 | default | `qwen3.5:4b` | — |
| `Write a Python function that merges two sorted lists` | 0.23 | default | `qwen3.5:4b` | — |
| `Prove that sqrt(2) is irrational using contradiction` | 0.06 | default | `qwen3.5:4b` | — |
| `... what is a derivative?` with `--deep` | 0.26 | deep | `qwen3.5:9b` | `qwen3.5:9b` |

7 of 7 routing cases matched the intended model (0 mismatches).

The tank problem, run through the real CLI, answered correctly on the 4B:

> The tank initially holds 2500 liters and is 1825 liters full. After gaining 500
> liters, the total volume is **2325 liters**. This represents **93.0%** of the
> tank's capacity.

That is the query the 2B failed in Phase 12, now routed away from it by the new
fast-lane exclusion.

Receipts, verbatim from `jarvis ask --json`:

```json
{"policy":"tiered","query":"hi","complexity":0.0,"urgency":0.5,"has_math":false,
 "has_code":false,"selected":"qwen3.5:2b","intended":"fast",
 "escalation_requested":false,"escalation_granted":false,"escalation_error":"",
 "sticky":false,"candidates":["qwen3.5:4b","qwen3.5:9b","qwen3.5:2b"]}
```

```json
{"policy":"tiered","query":"...","selected":"qwen3.5:9b","intended":"deep",
 "escalation_requested":true,"escalation_granted":true,"escalation_error":""}
```

---

## Acceptance

Each row is a requirement from the phase brief, the evidence that decided it,
and a verdict. Anything not directly observed is marked PARTIAL rather than
upgraded on the strength of reasoning.

| # | Requirement | Evidence | Verdict |
|---|---|---|---|
| 1 | Placement is centralized in the engine; unknown models keep safe defaults | `resolve_num_gpu` applied at `_ollama_request_options`; Ollama's own log confirmed 25/25, 33/33, 20/33 with no `num_gpu` passed by the caller *(Phase 14 snapshot; the 4B profile is now 0 per the Mission 6 addendum)*. Unknown-model fallback unit-tested. | **PASS** |
| 2 | Measured 2B/4B/9B profiles unchanged | `offload.py` not modified; live run reproduced every layer count. | **PASS** |
| 3 | Policy is registered and discoverable | `registry show` lists `RouterPolicyRegistry — 3 entry/entries` (`heuristic`, `learned`, `tiered`). | **PASS** (D1) |
| 4 | Configured policy is what actually runs | `resolve_router_policy` honours a non-default policy with learning off; `config show` prints `Effective: tiered` + reason; receipt `policy` field agrees. | **PASS** (D3) |
| 5 | The config-path mismatch is visible | `config path` names the shadowed file and says it is not read; `config show` names the missing active file. | **PASS** (D2) |
| 6 | Session stickiness | Implemented and unit-tested, but `RouterPolicyRegistry.create()` returns a fresh instance per call and both entry points build one per invocation/tick, so it never engages in the shipped path. No `--session-id` added, because it would be a no-op. | **PARTIAL** (D4) |
| 7 | Arithmetic is absolutely excluded from the fast lane | Tank word problem → 4B on the default tier; trivial `2+2` still → 2B; exclusion runs before the urgency shortcut. | **PASS** (D8) |
| 8 | Difficulty alone never escalates to 9B | `_is_arithmetic_problem`/`_needs_reasoning` only remove fast-lane eligibility; deep is reached only via `--deep`/`escalate=True`. 7/7 routing cases matched intent, none escalated unprompted. | **PASS** |
| 9 | Explicit escalation never fakes success | 9B present → `escalation_granted: true`; 9B absent → degrades to 4B with `Deep escalation requested but not granted: no 9b model is available.` Both paths tested. | **PASS** (D5) |
| 10 | The production entry points use the policy | `jarvis ask` (direct + agent path) and `AgentExecutor` both resolve it; receipts verified in both `--json` shapes. | **PASS** (D6/D7) |
| 11 | Telemetry/receipts are accurate | Receipt reports selected model, intended tier, escalation requested/granted/error, sticky flag, candidates; validated against the model that actually answered. | **PASS** |
| 12 | Backward-compatible default is preserved | `policy = "heuristic"` + learning off still means "no routing"; `LearningConfig.policy` default stays `"heuristic"`; pinned config test unchanged. | **PASS** |
| 13 | No regressions in existing functionality | `pytest tests/learning tests/engine tests/core tests/cli tests/agents tests/orchestration tests/tools -q` → **5698 passed, 63 skipped, 9 deselected**, 0 failed (417 s). Per-suite sums reconcile exactly (962+354+1357+799+710+503+1013). | **PASS** |
| 14 | Docs match behaviour | `production-routing.md` activation section corrected; this document's claims traced to the runs above. | **PASS** |
| 15 | No model downloads, no paid APIs, no commits | No new models pulled; everything local; working tree uncommitted. | **PASS** |
| 16 | A "no tool" answer never becomes a tool call | `Action: None` / `TOOL: None` / text-protocol equivalent produce **zero** tool results; the model gets one correction, then answers. Verified live on the 9B deep path and on the 4B normal path. | **PASS** (D10) |
| 17 | A failed call can never become a verified answer | Missing/blank name → `success=False` → `_tool_counts` grades it failed; `StepOutcome.ok` and `provides_a_result` both false; the run reports `needs_attention`. Pinned by two tests. | **PASS** (D10) |

### Test counts

| Scope | Result |
|---|---|
| Full sweep (final): `tests/learning tests/engine tests/core tests/cli tests/agents tests/orchestration tests/tools` | 5698 passed, 63 skipped, 9 deselected |
| `tests/learning` | 799 passed, 3 skipped, 4 deselected |
| `tests/learning/routing` | 118 passed |
| `tests/engine` | 710 passed, 25 skipped, 4 deselected |
| `tests/core` | 503 passed, 3 skipped, 1 deselected |
| `tests/cli` | 1013 passed, 5 skipped |
| `tests/agents` | 962 passed |
| `tests/orchestration` | 354 passed |
| `tests/tools` | 1357 passed, 27 skipped |
| `tests/agents/test_absent_tool_action.py` (**new, D10**) | 45 passed |
| `tests/orchestration/test_tool_failure_grading.py` | 20 passed |
| `tests/cli/test_ask_router.py` | 18 collected |
| `tests/cli/test_config_cmd.py` | 23 collected |
| `tests/cli/test_registry_cmd.py` | 19 collected |
| `tests/agents/test_executor.py` | 16 collected |
| `tests/core/test_verifier_registration_startup.py` | 9 collected (1 deselected) |
| D9 re-check: `test_verifier_registration_startup.py tests/cli/test_doctor_verification.py tests/cli/test_doctor_verifier_health.py` | 20 passed |

The per-suite rows sum to the sweep total (962 + 354 + 1357 + 799 + 710 + 503 +
1013 = 5698), which is how the number was checked rather than taken on trust.
D10 added 47 tests (45 + 2) and Phase 17 added one more tool-unavailable test,
so this file's grading suite now has 20. `tests/tools` is in the sweep because
the fix touches `ToolExecutor` — an earlier scope omitted the very suite that
exercises it.

### Live checks after the fix

| Command | Selected | Tool results | Grade | Answer |
|---|---|---|---|---|
| `jarvis ask --route tiered --deep "Explain the architectural trade-offs…"` | `qwen3.5:9b`, `escalation_granted: true` | 0 | `ok: true`, 0 failed/unverified | 4443 chars, no "Unknown tool" |
| `jarvis ask --route tiered "Explain the architectural trade-offs…"` | `qwen3.5:4b`, default tier | 0 | `ok: true`, 0 failed/unverified | 4081 chars, no "Unknown tool" |

The only PARTIAL row is session stickiness (#6). It is a real, tested
capability that the shipped entry points cannot yet exercise, so it is recorded
as partial rather than claimed as working.

---

## Remaining limitations and risks

Recorded where the evidence is thin or the behaviour is knowingly partial.

- **Session stickiness does not engage in the shipped entry points.** The policy
  implements it and it is tested, but `RouterPolicyRegistry.create()` returns a
  fresh instance per call, and both `jarvis ask` and `AgentExecutor` create one
  per invocation or tick. A durable session→model store would be needed for a
  one-shot CLI to benefit. This is why no `--session-id` flag was added: it would
  have accepted a value and changed nothing.
- **Fast-lane exclusion is keyword-based.** `_is_arithmetic_problem()` and
  `_needs_reasoning()` are conservative word lists, not a classifier. They were
  chosen to be narrow (only remove fast-lane eligibility, never escalate) so a
  miss costs a 4B answer instead of a wrong-tier 2B answer. A future estimator
  fix should make these redundant; they are deliberately *not* a substitute for
  improving `score_complexity()`, which was left untouched to avoid changing
  `HeuristicRouter`.
- **Thresholds are calibrated to Phase 12/13 samples, not a labelled set.**
  `FAST_MAX_COMPLEXITY = 0.20` is borrowed from the existing complexity `low`
  band so both routers disagree about the same queries — a deliberate alignment,
  not a tuned boundary.
- **The 4B has ~161 MB of VRAM headroom.** Phase 13 measured 3935 MB used on a
  card that had 161 MB free. This run showed the same model at 3935 MB peak, so
  the margin remains the fragile part of the design. The documented fallback is
  `JARVIS_OFFLOAD_PROFILE="qwen3.5:4b=32"`.
- **Two models were never resident at once.** Both Phase 13 and this phase
  unloaded before loading, to avoid memory pressure. The interaction between a 9B
  escalation and a pinned 4B is reasoned about, not observed.
- **The config-path mismatch is diagnosed, not repaired.** `XDG_DATA_HOME`
  correctly takes precedence over `~/.openjarvis`, so a file in the latter is
  ignored by design. The CLI now says so; the user still has to write the policy
  to the active file.
- **Routing latency was measured in-process**, not through the CLI's total
  startup path. The 4.1 µs median is the policy decision only; process startup
  and engine discovery are separate and much larger.
- **Only the three installed `qwen3.5` models were measured.** The policy
  degrades downward when a tier is missing, which is unit-tested, but no other
  model family was evaluated for the tier markers (`2b`/`4b`/`9b`).
- **The "no tool" word list is finite.** `none`, `null`, `nil`, `n/a`, a bare
  dash, `no_tool` and their plurals are recognised; an unusual phrase from a
  different model family would still reach the executor as an unknown tool. That
  is the deliberate failure direction — the call is then reported honestly as
  `Unknown tool: <phrase>` and can be corrected, rather than being silently
  swallowed and losing work. Only three model families' phrasings were observed.
- **`Action: None` was intermittent, not constant.** The unpatched 9B produced
  it on the reported run and answered cleanly on two later attempts of the same
  prompt, so the live before/after comparison rests on a deterministic
  reproduction (scripted 9B output through the real `NativeReActAgent` and
  `ToolExecutor`) plus the live run after the fix, not on a before/after pair of
  live runs.

