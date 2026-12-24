# Phase 17: Deep Routing Reliability

Phase 17 hardens one thing: what happens when a deep-routed model is asked a
question that needs no tool. It fixes the reported `Unknown tool: None` failure
without touching model selection, escalation, permissions or the verification
boundary.

The defect is recorded as **D10** in
[phase14-production-verification.md](phase14-production-verification.md); this
document is the phase-level account, with its own reproduction and its own
evidence.

---

## The report

```
> jarvis ask --deep "Explain the architectural trade-offs of microservices
  versus monolithic systems."
```

- `qwen3.5:9b` was selected correctly, and escalation was granted.
- Agent execution reported `Unknown tool: None`.
- The run recovered without a tool and marked the answer unverified.

The question is an explanation task. It genuinely needs no tool.

---

## Reproduction

The defect is **intermittent**, which matters for how it can be evidenced. The
unpatched 9B produced `Action: None` on the reported run and answered cleanly on
two later attempts of the same prompt, so a second live run of the unpatched
build does not reliably fail.

Two consequences:

1. The **live** check below is a run of the current (fixed) build, and it is
   clean — that is the outcome being demonstrated, not a re-failure.
2. The **before/after** comparison is made deterministically, by replaying the
   exact model text the 9B was observed to emit through the real
   `NativeReActAgent` and `ToolExecutor`.

### Deterministic reproduction, isolating the one rule

Same agent, same model id, same tool, same scripted generation. The only
difference is whether the Phase 17 rule is active:

```
Thought: This is an explanation task; no tool is needed.
Action: None
Action Input: {}
```

| Variant | Turns | Tool results | Recorded |
|---|---|---|---|
| With the guard (current code) | 2 | **0** | nothing |
| Guard disabled (pre-fix behaviour) | 2 | **1** | `name='None' success=False` → `Unknown tool: None. Available tools: think` |

That single toggle reproduces the reported failure exactly, and removing it is
the only difference between the two.

---

## Root cause

Four links, each individually defensible, plus one missing question.

1. **The model writes a word where a name goes.** Asked an explanation question,
   `qwen3.5:9b` still emits the protocol skeleton and fills the action slot:
   `Action: None`.
2. **`_parse_response` reads `Action:` literally** → `"None"`. Correct: inferring
   intent here would corrupt the many valid cases.
3. **`_resolve_tool_name` passes unrecognised words through unchanged.** Also
   correct — guessing which tool was meant is worse than reporting the miss.
4. **`ToolExecutor.execute()` looks up `"None"`** and reports
   `Unknown tool: None. Available tools: …`. The right answer to the question it
   was asked.

The missing decision was upstream of all four: **nothing in the chain asked
whether the model was calling a tool at all.**

### The plan layer is not responsible

The report described the execution plan as assigning `None`. That hypothesis was
tested directly against `parse_plan` and is wrong:

| Plan value | Result |
|---|---|
| `"tool": null` | no tool, no note |
| `"tool": "None"` | no tool, note `step 1: ignored unknown tool 'None'` |
| `"tool": "null"` | no tool, note `step 1: ignored unknown tool 'null'` |
| `"tool": "think"` | tool attached to the step goal |

`_parse_tool_hint()` already drops null and empty hints and already refuses
unregistered names. The planner never emits a `None` tool, and it was not
modified.

### What the defect actually damaged

Not the failed lookup — a lookup that returns "no such tool" is honest. The
damage was that **a call which never existed became a `ToolResult`**:

- a step that had done nothing wrong was marked failed and retried;
- the run's evidence contained "a tool ran and failed", which is fabricated;
- the grader then correctly marked the answer unverified — the *input* to the
  grader was the fabricated part.

---

## The fix

One rule, in one place, consulted wherever a tool name is produced.

### `agents/tool_actions.py` (new)

| Function | Behaviour |
|---|---|
| `is_absent_tool_name(action, known)` | True for a closed list of "no tool" words (`none`, `null`, `nil`, `n/a`, `-`, `--`, `no_tool`, `no tool needed`, …) and for non-string names. A *registered* name always wins, so a tool literally called `none` stays callable. |
| `absent_action_observation(phrase)` | The single corrective turn. Phrased as an observation, so no receipt, verification status or failure category is ever minted for a call that did not happen. |

### Call sites

| Module | Protocol | Change |
|---|---|---|
| `agents/native_react.py` | `Action:` / `Action Input:` | `_resolve_tool_name` returns `""` for an absent word; the loop answers with one correction, then takes the model's answer. |
| `agents/orchestrator.py` | `TOOL:` / `INPUT:` (structured mode) | Same guard before the `ToolCall` is constructed. |
| `agents/monitor_operative.py` | text fallback | Same guard before dispatch; one correction, then `_check_continuation`. |
| `tools/_stubs.py` | executor choke point | Missing/blank name → `Invalid tool call: no tool name was given.` instead of `Unknown tool: None`. A genuinely wrong name still gets `Unknown tool: <name>. Available tools: …`. |

### Design constraints, deliberately

- **The word list is closed.** Recognising arbitrary prose as "no tool" would
  silently discard a call the model meant — losing work instead of reporting it,
  which is worse than the defect being fixed. Anything not on the list still
  reaches the executor and keeps its honest error and a chance to correct.
- **One correction, then answer.** A confused model cannot loop the nudge until
  the turn budget is exhausted.
- **A registered name always wins**, so the rule can never shadow a tool.
- **Verification is untouched.** A call with a missing name remains
  `success=False`, so it grades as *failed* — never *verified*, never
  *unverified*.

---

## Boundaries preserved

| Boundary | Status |
|---|---|
| Routing / escalation | Unchanged. `tests/learning/routing` — 118 passed. The live `--deep` run below still selects the 9B and reports `escalation_granted: true`. |
| Permissions | Unchanged. No permission check was moved, relaxed or bypassed; absent-tool detection happens before a `ToolCall` exists, so a denied call is still denied and still recorded. `tests/orchestration/test_permissions.py` and `test_verification_grading.py`: 19 passed. |
| Verification | Unchanged and still deny-by-default. Pinned by `StepOutcome.ok` / `provides_a_result` assertions. |
| Phase 16 memory | Not modified. No Phase 16 path appears in `git status`. |

---

## Evidence

### Live run, `--deep` (current code)

```
> jarvis ask --route tiered --deep --json "Explain the architectural trade-offs ..."
```

| Field | Value |
|---|---|
| Selected model | `qwen3.5:9b` (`intended: deep`, `escalation_granted: true`) |
| Steps | 1 × `native_react` on `qwen3.5:9b` |
| Duration | 102 074 ms |
| Tool results | **0** |
| verified / unverified / failed | **0 / 0 / 0** |
| `ok` | `true`, `needs_attention: []` |
| Answer | 4 370 chars, no `Unknown tool` anywhere |

### Live run, default routing

| Field | Value |
|---|---|
| Selected model | `qwen3.5:4b` (default tier, no escalation) |
| Tool results | 0 |
| verified / unverified / failed | 0 / 0 / 0 |
| `ok` | `true` |
| Answer | 4 081 chars, no `Unknown tool` |

### Tool-unavailable recovery (task 6)

Path: a step goal names a tool the run cannot call →
`_unavailable_tool_note()` appends the real tool list to the step instruction →
the model either substitutes a real tool or answers in prose.

`test_a_step_naming_an_absent_tool_is_told_the_real_ones` drives the real
coordinator with a step goal naming `http_request` while only `think` is offered,
and asserts:

- the step instruction names `` `http_request` `` as unavailable, lists `think`,
  and says "do not invent a tool name";
- with a prose answer and no call, the step records **0 verified, 0 failed,
  0 unverified**, `ok is True`, and `needs_attention == []`.

So an unavailable tool produces a *briefing*, not a fabricated failure — and a
model that then declines to call anything is graded on the tools that actually
ran (none), never on a call that was never possible.

### Tests

| Suite | Result |
|---|---|
| `tests/agents/test_absent_tool_action.py` (new) | **45 passed** |
| `tests/orchestration/test_tool_failure_grading.py` | **20 passed** (was 19; +1 tool-unavailable) |
| `tests/learning/routing` | 118 passed |
| `tests/tools` | 1 357 passed, 27 skipped |
| Full sweep (7 suites, final code) | **5698 passed, 63 skipped, 9 deselected, 0 failed** |

Per-suite breakdown of that sweep, which sums to the total exactly:

| Suite | Result |
|---|---|
| `tests/agents` | 962 passed |
| `tests/orchestration` | 354 passed |
| `tests/tools` | 1 357 passed, 27 skipped |
| `tests/learning` | 799 passed, 3 skipped, 4 deselected |
| `tests/engine` | 710 passed, 25 skipped, 4 deselected |
| `tests/core` | 503 passed, 3 skipped, 1 deselected |
| `tests/cli` | 1 013 passed, 5 skipped |

`tests/tools` is in the sweep on purpose: the fix touches `ToolExecutor`, and an
earlier scope that omitted it would not have exercised the choke point at all.

`test_absent_tool_action.py` covers: every word in the list, non-string names,
real and prose actions not being swallowed, a registered `none` staying callable,
the ReAct end-to-end path, the repeated-nudge bound, the structured orchestrator,
the operative text protocol, and the executor choke point.

`test_tool_failure_grading.py` pins that a failed or missing-name call grades
`(0 verified, ≥1 failed, 0 unverified)` with `StepOutcome.ok is False` and
`provides_a_result is False`, and that the run reports `needs_attention` — the
requirement that a failed call can never become a verified answer.

---

## Acceptance

| # | Requirement | Evidence | Verdict |
|---|---|---|---|
| 1 | Reproduce the failure | Deterministic replay of the observed 9B text through the real agent + executor produces `Unknown tool: None` with the rule disabled; the live fixed run is clean. The defect is intermittent live, stated below. | **PASS** |
| 2 | Trace the exact source of the `None` selection | Four links traced (`_parse_response` → `_resolve_tool_name` → `ToolExecutor.execute`); plan layer exonerated by direct `parse_plan` probes. | **PASS** |
| 3 | Fix the root cause | `agents/tool_actions.py` + three call sites; one rule, closed list, registered name wins. | **PASS** |
| 4 | Preserve routing / escalation | `tests/learning/routing` 118 passed; live `--deep` still selects 9B with `escalation_granted: true`. | **PASS** |
| 5 | Preserve permissions | No permission path touched; the guard runs before a `ToolCall` exists, so denied calls remain denied. `tests/orchestration/test_permissions.py` + `test_verification_grading.py`: 19 passed. | **PASS** |
| 6 | Preserve verification (do not weaken) | Missing-name call → `success=False` → graded *failed*; `ok` and `provides_a_result` both false; run reports `needs_attention`. Two tests pin it. | **PASS** |
| 7 | Regression tests | 45 new agent-level tests + 2 grading tests + 1 tool-unavailable test. | **PASS** |
| 8 | Test normal routing | 4B default tier, `ok: true`, 0 tool results, no `Unknown tool`. | **PASS** |
| 9 | Test `--deep` routing | 9B, escalation granted, `ok: true`, 0 tool results, no `Unknown tool`. | **PASS** |
| 10 | Test tool-unavailable recovery | `test_a_step_naming_an_absent_tool_is_told_the_real_ones` — briefing present, no fabricated failure, no false verification. | **PASS** |
| 11 | Run relevant suites | 5 698 passed, 63 skipped, 9 deselected, 0 failed; per-suite sums reconcile. | **PASS** |
| 12 | No Phase 16 changes | `phase16-long-term-memory.md` unmodified; no Phase 16 path in `git status`. | **PASS** |
| 13 | No unrestricted shell, no paid APIs, no downloads | Local Ollama only; three installed `qwen3.5` models; no new pulls. | **PASS** |
| 14 | No commit / push / reset / clean / revert | Working tree uncommitted; branch `main` at `debe666`. | **PASS** |

---

## Remaining limitations

- **The defect is intermittent, not deterministic in the wild.** The unpatched
  9B produced `Action: None` on the reported run and answered cleanly on repeat
  attempts, so the live evidence is "clean after the fix" rather than a
  before/after pair of live runs. The before/after comes from the deterministic
  isolation above.
- **The word list is finite.** `none`, `null`, `nil`, `n/a`, a bare dash,
  `no_tool` and their plurals are recognised. An unusual phrase from another
  model family would still reach the executor and be reported as
  `Unknown tool: <phrase>` — the deliberate failure direction, since that is
  recoverable and a silently swallowed call is not.
- **Only three `qwen3.5` models were observed.** The phrasings of other model
  families were not measured.
- **`Action: null` inside a JSON ReAct envelope is still a parse error.** The
  text protocol path treats `Action: None` as absence; the JSON envelope path
  keeps its existing `parse_error` behaviour, which an existing test pins. That
  inconsistency is intentional: the JSON path has an explicit "no action" form
  (`final_answer`) and changing it would alter error reporting that other code
  depends on.
