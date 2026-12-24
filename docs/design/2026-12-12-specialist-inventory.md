# Specialist inventory and orchestration readiness (Phase 5 J)

Date: 2026-12-12
Status: implemented and tested in this workspace; no agent was added.

The coordinator does not keep a private list of specialists. `OrchestrationCoordinator.specialist_keys()`
walks `AgentRegistry` and asks each class `is_delegable()` whether it can serve an orchestrated step
*here*. That makes the offered set a measurement of the code, not a wish list: an agent is advertised
only if its own module says it can run.

## How the offered set is built

1. `jarvis` (the coordinator itself), `orchestrator`, `manager`, `scheduler`, `monitor_operative` and
   `baseline_cloud` are excluded by name: they either wrap other agents or need infrastructure the
   coordinator does not inject.
2. Every remaining registered class is asked `is_delegable()`. A class that raises, or returns a
   non-empty reason, is withheld and the reason is kept in `unavailable_specialists()`.
3. Two registry names that resolve to the same class are one responsibility. The backward-compatible
   `react` alias is dropped in favour of the concrete `native_react` implementation.
4. `_default_specialist()` prefers `native_react`, then `react`, then `simple`, but only among agents
   that are actually offered.

## Live inventory in this workspace

Measured by instantiating the registry (23 agents registered, 7 offered).

| specialist | implementation | tools | responsibility |
| --- | --- | --- | --- |
| `simple` | `agents/simple.py` | no | single-turn answer with no tool loop; honest fallback when nothing else fits |
| `native_react` | `agents/native_react.py` | yes | Thought-Action-Observation loop over the granted tools; the default step executor |
| `native_openhands` | `agents/native_openhands.py` | yes | code-execution-centric loop for repository work |
| `rlm` | `agents/rlm.py` | yes | recursive decomposition through a persistent REPL, for problems that need sub-goals |
| `operative` | `agents/operative.py` | yes | persistent/scheduled autonomous operation over time |
| `deep_research` | `agents/deep_research.py` | yes (knowledge DB when present) | multi-hop retrieval with cited reports |
| `morning_digest` | `agents/morning_digest.py` | yes | daily briefing synthesised from configured connectors |

Every one of these is an existing component. The plan kinds that reference them are
`general`/`write` (simple or native_react), `code` (native_react, native_openhands, rlm) and
`research` (deep_research, native_react). No new agent class was introduced to raise the count.

## Withheld agents and the reason they give

| agent | reason |
| --- | --- |
| `advisors`, `archon`, `baseline_cloud`, `baseline_local`, `conductor`, `mini_swe_agent`, `minions`, `skillorchestra`, `toolorchestra` | hybrid local+cloud bench harness; needs a cloud provider |
| `claude_code` | the `@anthropic-ai/claude-agent-sdk` package is not installed |
| `opencode` | the `opencode` CLI is not on PATH |
| `openhands` | the `openhands-sdk` package is not installed |
| `jarvis`, `orchestrator`, `monitor_operative` | excluded by role: the coordinator wraps or schedules other agents |

## Defects found and fixed

**`openhands` advertised a capability it could not run.** `OpenHandsAgent` inherits the default
`is_delegable()` (`True`), but its `run()` imports `openhands.sdk` lazily and raises `ImportError`
when the optional package is absent. The coordinator therefore put `openhands` in a user-visible
plan and failed the step after the user had waited for it. The class now probes for the SDK and
returns the missing package as its reason. `tests/orchestration/test_specialist_inventory.py`
pins both directions: offered when the SDK exists, withheld with a reason when it does not.

**`react` and `native_react` were offered as two specialists.** `openjarvis.agents.__init__`
registers `react` as a backward-compatible alias of the same class object. Offering both gave the
planner two names for one capability, so the same step could route to "two" different agents that
were the same implementation. `specialist_keys()` now de-duplicates by class identity and keeps the
concrete name. The alias still resolves for callers that ask for it directly.

## What this does not claim

- Playwright is not installed here, so `browser_*` tools remain mocked-interface tested only; no
  browser runtime was exercised.
- Cloud bench-harness and external-CLI agents are withheld, not fixed. Installing their runtimes is a
  deployment decision, not an orchestration gap.
- No paid API, model download or live configuration change was made to make any of the above true.
