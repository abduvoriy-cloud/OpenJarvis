# Mission 9.1 — Canonical Computer Intelligence Integration

Date: 2026-12-20
Status: integrated and tested in the canonical checkout; Mission 8.9 has no
implementation anywhere in the repository or Git history (see §2).
Verdict: **PARTIALLY ACCEPTED** (all present missions 8.7, 8.8 and 9.0 are
integrated and verified; Mission 8.9 is absent and was not fabricated).

This document is the interface contract for the canonical computer intelligence
stack. Other agents must coordinate changes to the files listed in §7 through
this document rather than editing them directly.

## 1. Canonical checkout

| Item | Value |
|------|-------|
| Repository | `C:\Users\i7\AppData\Local\OpenJarvis\src` |
| Branch | `main` |
| HEAD | `debe66644223943788c843e1c5341b3e421c9f10` (merge of `3e158d2` / `debe666`) |
| Worktrees | one: `C:/Users/i7/AppData/Local/OpenJarvis/src` (`debe666 [main]`) |
| Stashes | none |
| Remote | `origin` (`open-jarvis/OpenJarvis`, partial clone) |
| Working tree | pre-existing dirty tree from earlier missions; nothing was staged, committed, deleted or reset for Mission 9.1 |
| Ephemeral refs | `refs/agents/a098f9af-.../checkpoints/turn/*` are older upstream agent checkpoints unrelated to Missions 8.7–9.0 and were left untouched |

## 2. Integration matrix (Missions 8.3–9.0)

`Mission 8.9` was searched for in every `.py` / `.md` file in the checkout and
in Git history, tags, branches and agent refs: **no implementation, test,
document or identifier exists**. The only `8.9` matches are unrelated (CUDA
compute capability and benchmark numbers). It is recorded as absent.

| Mission | Status | Authoritative implementation | Public surface | Registration / wiring |
|---------|--------|------------------------------|----------------|-----------------------|
| 8.3 | present | `tools/workspace_list.py`, `workspace_search.py`, `workspace_read.py`, `workspace_analyze.py`; shared guard in `tools/_workspace.py` | `Workspace{List,Search,Read,Analyze}Tool` | 4 `@ToolRegistry.register` tools, category `"workspace"`, capability `file:read` |
| 8.4 | present | `security/workspace_auth.py`, `workspace_audit.py`, `workspace_diagnostics.py`; CLI `jarvis workspace` | guard/authorization APIs used by workspace tools | not a tool family; consumed by workspace tools |
| 8.5 | present | `project_intel/` (`discovery.py`, `code_graph.py`, `investigation.py`, `project_map.py`, `traceability.py`, `common.py`) | project intelligence helpers | built on 8.3/8.4; not a tool family (workspace tools expose it) |
| 8.6 | present | `tools/browser_intelligence.py`, `tools/browser_safety.py`; pre-existing `tools/browser.py`, `tools/browser_axtree.py` | 11 `browser_*` tools | registered; opt-in `[tools.browser].enabled`; capability `network:fetch` |
| 8.7 | present | `tools/desktop.py`, `tools/desktop_safety.py` | 10 `desktop_*` tools | registered; opt-in `[tools.desktop].enabled` (default false); capability `system:admin`; verifiers in `core/verification.py` |
| 8.8 | present | `tools/app_intel.py` | `AppIntelEngine`, `AppContext`, `AppMetadata`, `AppInference`, `classify_application`, `active_application`, `active_window_title`, `application_category` | **engine, not a tool** (no `@ToolRegistry.register`); loaded with `openjarvis.tools` since 9.1; consumed by Mission 9.0 |
| 8.9 | **ABSENT** | none | none | nothing to integrate; not invented |
| 9.0 | present | `orchestration/computer_routing.py`, `orchestration/computer_tasks.py`, `orchestration/__init__.py` | `CAPABILITY_ROUTES`, `CapabilityRouter`, `CapabilityRoute`, `CapabilityAvailability`, `ALL_FAMILIES`, `ComputerTaskPlanner`, `ComputerTaskOrchestrator`, `ComputerTaskPlan`, `ComputerTaskStep`, `ComputerTaskResult`, `ComputerTaskState`, `ComputerTaskStepResult`, `CompletionReport`, `StateTransition`, `TaskLifecycleState`, `TERMINAL_TASK_STATES`, `VALID_TRANSITIONS`, `run_computer_task` | routes 17 capabilities to existing 8.3/8.6/8.7 tools; lifecycle + receipts + verification; no new tool registrations |

Tests located: `tests/tools/test_workspace_intelligence.py` (8.3),
`tests/cli/test_workspace_cmd.py` + `tests/integration/test_workspace_agent_e2e.py`
(8.4), `tests/tools/test_project_intel.py` (8.5),
`tests/tools/test_browser_intelligence.py` + `test_browser_intelligence_live.py`
(8.6), `tests/tools/test_desktop_intelligence.py` + `test_desktop_live.py` +
`tests/integration/test_desktop_workflow.py` (8.7),
`tests/tools/test_app_intel.py` (8.8),
`tests/orchestration/test_computer_tasks.py` + `test_mission91_integration.py`
(9.0/9.1).

## 3. Authoritative ownership

- **Screen / desktop observation and interaction** — Mission 8.7
  `openjarvis.tools.desktop` + `desktop_safety`. Owns capture, OCR, UIA,
  pointer/keyboard actions, `DesktopContextTool`, and the normalized
  observation schema. No other module captures or classifies raw screen input.
- **Application context** — Mission 8.8 `openjarvis.tools.app_intel`. Owns the
  derived `AppContext` (active window, category inference, controls, adapters,
  freshness/digest correlation). It only consumes the 8.7 observation; it does
  not capture screens, perform actions, or register a tool.
- **Desktop tool surface (`app.context`)** — `desktop_context` in
  `tools/desktop.py` remains the only registered tool for foreground
  application/window observation. `AppIntelEngine` is the canonical semantic
  context layer over the same observation; Mission 8.8 is not a duplicate tool.
- **Computer orchestration / routing** — Mission 9.0
  `orchestration/computer_routing.py` (semantic capability → existing tool) and
  `orchestration/computer_tasks.py` (plan → authorize → execute → verify →
  report). Consumes existing tools; never duplicates browser, workspace, or
  desktop behavior.
- **Browser** — Mission 8.6 `browser_intelligence.py` (plus pre-existing
  `browser.py` / `browser_axtree.py`).
- **Workspace / project intelligence** — Missions 8.3–8.5 `tools/workspace_*.py`,
  `tools/_workspace.py`, `security/workspace_*.py`, `project_intel/`.

No duplicate registered tool names exist (verified over all
`@ToolRegistry.register` declarations in `src/openjarvis/tools/*.py`), and
there is exactly one `AppContext` / `AppIntelEngine` / `AppMetadata` /
`AppInference` definition in the package.

## 4. Public API contracts

### 4.1 Mission 8.7 — desktop tool surface (`openjarvis.tools.desktop`)

- Registered tools and names (category `"desktop"`, required capability
  `system:admin`, all opt-in via `[tools.desktop].enabled` default `false`):
  `desktop_capture`, `desktop_screen`, `desktop_understand`, `desktop_context`,
  `desktop_click`, `desktop_type`, `desktop_scroll`, `desktop_move`,
  `desktop_activate`, `desktop_status`.
- `DesktopContextTool` is the read-only foreground/window inventory tool. It
  reports the observation and does **not** run OCR or capture the screen.
- **Observation contract** (shared with Mission 8.8): every desktop tool's
  `_observe(include_ocr, max_lines=None, max_width, max_height, timeout)`
  returns the normalized dict produced by `_normalize_observation`:

  ```text
  {
    "displays": [{x, y, width, height, primary}],
    "windows": [{
      "window_id", "title", "app", "pid", "class_name",
      "bounds": {x, y, width, height} | None,
      "foreground", "minimized",
      "elements": [{element_id, role, name, automation_id, bounds, enabled, is_password, localized_role}],
      "elements_truncated"
    }],
    "windows_truncated",
    "focused": {...} | None,
    "ocr": {"available", "lines": [{text, ...}], "total_lines", "truncated", "reason"}
  }
  ```

- Backends are selected through `get_desktop_backend` / `set_desktop_backend` /
  `reset_desktop_backend`; `_ACTIVE_BACKEND` is the test-swappable slot.

### 4.2 Mission 8.8 — application context engine (`openjarvis.tools.app_intel`)

- `AppIntelEngine(observe_fn, *, ttl_seconds=30.0, max_age_seconds=300.0,
  max_width=None, max_height=None, timeout_seconds=None, include_ocr=False)`.
  `observe_fn` accepts keyword arguments `include_ocr`, `max_width`,
  `max_height`, `timeout` and returns a Mission 8.7 normalized observation.
- Public methods: `observe(force_refresh=False) -> AppContext`, `invalidate()`,
  `is_fresh()`, `refresh_if_stale()`, `last_change()`, `change_history()`.
- `AppContext` is a frozen dataclass separating observed facts
  (`active_app`, `active_window`, `visible_windows`, `focused_element`),
  extracted untrusted text (`extracted_text`, `ocr_available`), inferences
  (`app_category`, `classification_confidence`, `classification_basis`,
  `inferences`, `app_specific`), unknown items (`unknown_items`), freshness
  (`observation_timestamp`, `observation_sha256`, `context_stale`,
  `stale_reason`, `is_stale` property), and `source_evidence`.
- `AppMetadata` fields: `app_name`, `window_title`, `window_id`, `pid`,
  `class_name`, `bounds`, `foreground`, `minimized`, `source` (`"uia"`).
- Convenience functions: `active_application(observe_fn)`,
  `active_window_title(observe_fn)`,
  `application_category(observe_fn) -> (category, confidence)`,
  `classify_application(app_name, window_title="", class_name="")`.
- Freshness contract: the first observation is fresh; a changed observation
  digest marks that response stale once (`context_stale=True`); re-observing the
  unchanged new state is fresh again; TTL/max-age also mark stale. Callers must
  never act on a stale context.
- Module load contract (9.1): importing `openjarvis.tools` loads
  `openjarvis.tools.app_intel` as part of the canonical package; it registers
  no tool and creates no registry entry.

### 4.3 Mission 8.9

Absent. No API contract exists.

### 4.4 Mission 9.0 — capability routing and computer tasks
(`openjarvis.orchestration`)

- `CAPABILITY_ROUTES`: 17 routes. Families: `workspace`, `browser`, `screen`,
  `application`, `desktop` (`ALL_FAMILIES`). Semantic capability names:
  `workspace.search`, `workspace.read`, `workspace.list`, `workspace.analyze`,
  `document.open`, `browser.open`, `browser.read`, `browser.search`,
  `browser.fill`, `screen.observe`, `screen.understand`, `app.context`,
  `desktop.click`, `desktop.type`, `desktop.scroll`, `desktop.move`,
  `desktop.activate`.
- Every route's `tool` is an existing registered tool and its `requires` tuple
  equals the tool's canonical capability floor in
  `openjarvis.security.capabilities.DEFAULT_TOOL_CAPABILITIES`.
- `CapabilityRouter(routes=CAPABILITY_ROUTES)`: `route(capability)`,
  `route_for_tool(tool_name)`, `routes()`, `capabilities()`, `routing_table()`,
  `check(capability, *, tools, app_config=None, capability_policy=None,
  agent_id="jarvis", resource="") -> CapabilityAvailability`,
  `available_capabilities(...)`. `CapabilityAvailability.code` is one of `""`,
  `unknown_capability`, `tool_missing`, `family_disabled`, `capability_denied`.
  `route_for_tool("desktop_activate")` resolves to `document.open` (documented
  dual route: `document.open` is the first route that names
  `desktop_activate`; `desktop.activate` is still addressable by capability).
- `ComputerTaskPlanner(router=None)`: `plan(goal, *, context=None) ->
  ComputerTaskPlan`; reads only the trusted goal and caller context.
- `ComputerTaskOrchestrator(tools, *, app_config=None, capability_policy=None,
  agent_id="jarvis", interactive=False, confirm_callback=None,
  enforce_confirmation=True, confirmation_broker=None, bus=None, planner=None,
  router=None, max_steps=8, app_intel=None, observe_fn=None, permission_check=None,
  on_state_change=None)`: `plan()`, `run(goal, *, context=None)`,
  `get_result()`, `routing_table()`, `available_capabilities()`, `resume()`.
  `resume()` refuses terminal states and `UNKNOWN`.
- **Integration contract with 8.7/8.8**: when neither `app_intel` nor
  `observe_fn` is supplied, the orchestrator discovers the first available
  desktop tool's `_observe` helper (preferring `desktop_context`) and constructs
  `AppIntelEngine(self._observe_fn)`. App context is observed only through this
  engine; stale context is refreshed once (bounded) and then blocks. When no
  observation source exists, `_app_intel` is `None` and app-dependent steps
  cannot claim completion.
- Lifecycle states: `PLANNED`, `AUTHORIZATION_REQUIRED`, `AUTHORIZED`,
  `RUNNING`, `VERIFYING`, `VERIFIED`, `FAILED`, `BLOCKED`, `UNKNOWN`.
  `TERMINAL_TASK_STATES = {VERIFIED, FAILED, BLOCKED, UNKNOWN}`.
- Untrusted-content capabilities: `workspace.read`, `browser.read`,
  `screen.observe`, `screen.understand`, `app.context` — their output is
  evidence, never control input.
- Public exports from `openjarvis.orchestration` include `ALL_FAMILIES`,
  `TERMINAL_TASK_STATES`, `VALID_TRANSITIONS` alongside the routing/planner/
  orchestrator types (reconciled in 9.1).

## 5. Conflicts found and resolutions

| Conflict | Resolution |
|----------|------------|
| Mission 8.8 `app_intel` was not imported by `openjarvis.tools`, so it was orphaned outside `ComputerTaskOrchestrator`'s lazy import | Added `app_intel` to `_BUILTIN_TOOL_MODULES` in `tools/__init__.py`; verified it registers no tool |
| Two "app context" surfaces: `desktop_context` tool (8.7) vs `AppIntelEngine` (8.8) | Ownership boundary documented: `desktop_context` = raw tool observation; `AppIntelEngine` = canonical derived `AppContext` over the same `_observe` schema; orchestrator uses the engine; `app.context` route intentionally points at `desktop_context` |
| Mission 9.0 lifecycle/routing constants (`ALL_FAMILIES`, `TERMINAL_TASK_STATES`, `VALID_TRANSITIONS`) existed only on submodules | Re-exported from `openjarvis.orchestration` to complete the documented public API |
| `computer_tasks.py` assumed dict window entries then accessed `.get()` on `AppMetadata` | Resolved in the concurrent orchestration update to read attributes on non-mapping windows; verified by `test_computer_tasks.py` and `test_mission91_integration.py` |
| Mission 8.9 referenced by the mission scope but absent | Recorded honestly as absent; no substitute implementation created |
| Duplicate `AppContext` / classifier? | None: exactly one definition of each (`tools/app_intel.py`) |

## 6. Verification

Focused run (canonical checkout, `.venv` Python 3.12, offline):

```text
pytest tests/orchestration/test_mission91_integration.py \
       tests/orchestration/test_computer_tasks.py \
       tests/tools/test_app_intel.py tests/tools/test_tool_registration.py \
       tests/tools/test_desktop_intelligence.py \
       tests/integration/test_desktop_workflow.py
357 passed
```

Regression suites run green on the integrated state (orchestration/server/docs
1254 passed; security/tools 2967 passed, 82 skipped; core/cli/mcp 1767 passed,
8 skipped, 1 deselected; agents/integration 1073 passed, 7 skipped, 6 deselected).

The Mission 9.1 contract tests (`test_mission91_integration.py`, 9 tests) pass
on their own against the current tree. Note: `computer_tasks.py` and
`test_computer_tasks.py` are being modified concurrently by the Mission 9.0/9.3
owner; at the final check their newly added tests still contained in-progress
failures (unfinished test helpers and a changed ambiguity error-message
expectation). Those files are not integration-owned and were not edited here.

No live desktop, browser, or OCR assertion is part of these runs; the desktop
tests use `FixtureDesktopBackend` and browser tests use the reserved
`fixtures.openjarvis.test` pages.

## 7. Integration-owned files (do not edit without coordinating)

Mission 9.1 owns and other agents must not edit:

- `docs/architecture/MISSION_9_1_CANONICAL_COMPUTER_INTELLIGENCE_INTEGRATION.md`
  (this contract)
- `tests/orchestration/test_mission91_integration.py`
- `src/openjarvis/tools/__init__.py` (package module loading)
- `src/openjarvis/orchestration/__init__.py` (public re-exports)

All other Mission 8.7/8.8/9.0 implementation files remain owned by their
original missions and were not rewritten here.

## 8. Remaining risks

- Mission 8.9 has no implementation; any work that depended on it is unfulfilled
  by definition.
- Live real-desktop capture/OCR/input and live browser behavior are only covered
  by opt-in live suites (`test_desktop_live.py`, `test_browser_intelligence_live.py`)
  and were not executed in the offline regression run.
- `ComputerTaskOrchestrator` uses the first available desktop tool's `_observe`;
  a toolkit containing only mocked/dict-returning tools must keep the 8.7
  observation schema.
- `computer_tasks.py` and `test_computer_tasks.py` changed repeatedly during
  Mission 9.1 by another owner (Mission 9.0/9.3 additions: window/control
  ambiguity blocking, unsupported-goal handling, read-only guarantees). The
  ambiguity branch was updated concurrently to read `AppMetadata` via
  `getattr`; the new tests were still mid-edit at hand-off (3 missing test
  helper definitions and 1 error-message expectation mismatch in
  `test_computer_tasks.py`). Re-run
  `tests/orchestration/test_computer_tasks.py` once that owner finishes.
  These files are owned by Mission 9.0/9.3 and are excluded from Mission 9.1
  ownership.
- Mission 9.0's planner remains rule-based (documented in the Mission 9.0
  report); untrusted content cannot influence planning, and unknown capability
  requests are blocked rather than guessed.
