# Mission 9.9.1 — Safe Baseline Consolidation Preparation

Date: 2026-12-20
Canonical repository: `C:\Users\i7\AppData\Local\OpenJarvis\src`
Mode: **preparation and verification only — NOT a commit mission.**
This report was the only file created during the mission. It is itself an
untracked document; all pre-existing working-tree entries were preserved.

---

## 1. Verified repository baseline

Captured before creating this report with read-only Git commands:

| Item | Value |
|---|---|
| Branch | `main` |
| HEAD | `debe66644223943788c843e1c5341b3e421c9f10` |
| Staged | **0** |
| Modified (tracked, ` M`) | **332** |
| Untracked porcelain entries (`??`, directories collapsed) | **315** |
| Total porcelain entries | **647** |
| Untracked files expanded (`git status --porcelain -uall`) | **390** |
| Total expanded entries (332 modified + 390 untracked files) | **722** |
| Deleted / renamed entries | 0 / 0 |
| Worktrees | 1 (`C:/Users/i7/AppData/Local/OpenJarvis/src`) |
| Stashes | none |
| Remote | `origin` = `https://github.com/open-jarvis/OpenJarvis.git` (partial clone) |

Note on the 647 vs 722 numbers: default `git status --porcelain` collapses
untracked directories into one `??` entry (315 entries); `-uall` expands them to
390 untracked files (722 total entries). This report uses the expanded 722-file
inventory for classification so every file has an owner group; the 647
porcelain figure requested by the mission is also recorded above.

### Diff statistics (tracked modified files only; untracked files are not in `git diff`)

```text
332 files changed, 33936 insertions(+), 2268 deletions(-)
```

Largest tracked diffs (by added+deleted lines):

| Added | Deleted | File |
|---:|---:|---|
| 1160 | 81 | `src/openjarvis/tools/browser.py` |
| 914 | 182 | `src/openjarvis/cli/ask.py` |
| 941 | 51 | `src/openjarvis/tools/_stubs.py` |
| 944 | 4 | `src/openjarvis/cli/memory_cmd.py` |
| 841 | 90 | `src/openjarvis/workflow/engine.py` |
| 779 | 18 | `src/openjarvis/traces/store.py` |
| 723 | 1 | `tests/workflow/test_workflow.py` |
| 704 | 18 | `tests/traces/test_collector.py` |
| 688 | 1 | `tests/traces/test_store.py` |
| 557 | 2 | `tests/skills/test_skills.py` |

### Baseline absence from HEAD (why this matters)

`git cat-file -e HEAD:<path>` fails (exit 128) for:

- `src/openjarvis/orchestration` — 0 tracked, 15 files on disk
- `src/openjarvis/observability` — 0 tracked, 8 files on disk
- `src/openjarvis/project_intel` — 0 tracked, 7 files on disk
- `src/openjarvis/vision` — 0 tracked, 3 files on disk
- `src/openjarvis/tools/desktop.py`, `src/openjarvis/cli/computer_cmd.py`

Tracked HEAD therefore does not contain whole packages that other modified
files already import. The current working tree is the only complete copy in
this repository.

---

## 2. Ownership classification (all 722 expanded entries)

Path-based classification; modified/untracked counts per group:

| Group | Total | Modified | Untracked | Scope |
|---|---:|---:|---:|---|
| tests | 332 | 122 | 210 | `tests/**` (all subsystems and mission tests) |
| documentation | 89 | 15 | 74 | `docs/**`, root `JARVIS_*.md`, `mkdocs.yml` |
| unknown_or_conflicting | 84 | 70 | 14 | channels, connectors, engine, intelligence, learning, workflow, skills, scheduler, system, traces, telemetry, evals, mcp, sessions, sdk, analytics, bench, rust, deploy, CI, scripts, `pyproject.toml`, `uv.lock` — no confirmed single owner |
| tools_desktop_security | 70 | 49 | 21 | `src/openjarvis/tools/**`, `src/openjarvis/security/**` |
| observability_and_cli | 35 | 22 | 13 | `src/openjarvis/observability/**`, `src/openjarvis/cli/**` |
| agents_server | 31 | 28 | 3 | `src/openjarvis/agents/**`, `src/openjarvis/server/**` |
| voice | 25 | 6 | 19 | `src/openjarvis/speech/**` |
| core_config | 16 | 10 | 6 | `src/openjarvis/core/**`, `configs/openjarvis/config.toml`, `pyproject.toml`, `uv.lock`, `.gitignore` |
| orchestration | 15 | 0 | 15 | `src/openjarvis/orchestration/**` (entire package untracked) |
| other_unassigned | 10 | 0 | 10 | `src/openjarvis/project_intel/**` (7), `src/openjarvis/vision/**` (3) |
| memory | 8 | 3 | 5 | `src/openjarvis/memory/**` |
| frontend | 7 | 7 | 0 | `frontend/**` |
| **Total** | **722** | **332** | **390** | |

Group notes:

- **tests (332)** — includes all untracked mission test suites: `tests/orchestration/` (23 files), `tests/observability/` (7), `tests/tools/test_desktop_intelligence.py`, `test_desktop_live.py`, `desktop_fixtures.py`, `test_app_intel.py`, `test_browser_intelligence*.py`, `test_workspace_intelligence.py`, `test_project_intel.py`, and CLI/security/integration tests.
- **observability_and_cli (35)** — 8 untracked `observability/*.py`; untracked CLI files `computer_cmd.py`, `observability_cmd.py`, `workspace_cmd.py`, `wake_cmd.py`, `reminder_cmd.py`; 22 modified CLI files including `cli/__init__.py` and `cli/tool_cmd.py`.
- **tools_desktop_security (70)** — untracked computer/workspace files (`desktop.py`, `desktop_safety.py`, `app_intel.py`, `browser_intelligence.py`, `browser_safety.py`, `workspace_*.py`, `_workspace.py`, `security/confirmation.py`, `security/workspace_*.py`); modified shared files (`tools/_stubs.py`, `tools/__init__.py`, `tools/browser.py`, `security/capabilities.py`, `security/audit.py`).
- **core_config (16)** — untracked `execution.py`, `verification.py`, `failures.py`, `history.py`, `verifier_health.py`, `npm.py`; modified `core/config.py` (287 lines), `core/types.py` (+80), `core/events.py` (+147), `core/__init__.py` (+4 exports).
- **orchestration (15)** — all untracked: `__init__`, `capabilities`, `computer_routing`, `computer_tasks`, `consistency`, `coordinator`, `durable`, `memory_context`, `permissions`, `planner`, `relevance`, `research`, `residency`, `router`, `summary`.
- **unknown_or_conflicting (84)** — includes 30+ modified channel files, `engine/*`, `learning/routing/*`, `intelligence/*` (4 untracked), `workflow/*`, `skills/*`, `system/*`, `traces/*`, `security` excluded here, `scripts/*` (3 untracked), `rust/.../storage.rs`, `deploy/windows/install.ps1`, `.github/workflows/ci.yml`, `pyproject.toml`, `uv.lock`.
- **memory (8)** — untracked `conflicts.py`, `intelligence.py`, `projects.py`, `recall.py`, `request_context.py`; modified `extractor.py`, `service.py`, `store.py`.
- **voice (25)** — 19 untracked `speech/*.py`; modified `_discovery.py`, `_stubs.py`, `faster_whisper.py`, `kokoro_tts.py`, `tts.py`, `voice_io.py`.
- **frontend (7)** — all modified: `package-lock.json`, `InputArea.tsx`, `XRayFooter.tsx`, `SettingsPage.tsx`, `types/index.ts`, `src-tauri/src/lib.rs`, `tsconfig.tsbuildinfo`.

Complete annotated inventory: **Appendix A** (all 722 entries, with group and M/UNTRACKED).

---

## 3. Dependency map (verified from imports and wiring)

```text
stdlib + tracked packages
  └─ core/types.py, core/events.py, core/paths.py, core/config.py [M]
       ├─ core/execution.py [??] ──> core/verification.py [??] ──> core/types.py
       │     ├─ core/history.py [??]  (receipts/history.db)
       │     ├─ observability/snapshot.py [??] ──> observability/{performance,readonly,redaction}
       │     ├─ observability/computer_experience.py [??]
       │     ├─ cli/observability_cmd.py [??]
       │     └─ orchestration/computer_tasks.py [??]
       ├─ core/failures.py [??], core/verifier_health.py [??]
       ├─ tools/_stubs.py [M] ──> core/verification.py + security/confirmation + security/capabilities
       │     └─ every registered tool + orchestration/computer_tasks.py
       ├─ security/capabilities.py [M], security/confirmation.py [??], security/audit.py [M]
       │     └─ tools inventory: browser_*/desktop_*/workspace_* capability floors
       ├─ tools/__init__.py [M, Mission 9.1 integration-owned]
       │     ├─ browser.py [M] + browser_axtree.py [M] + browser_intelligence.py [??] + browser_safety.py [??]
       │     ├─ desktop.py [??] + desktop_safety.py [??]
       │     ├─ app_intel.py [??] (engine, no tool)
       │     ├─ workspace_*.py [??] + _workspace.py [??] ──> security/workspace_* [??]
       │     └─ project_intel/* [??]
       ├─ orchestration/ [?? all 15 files]
       │     ├─ router.py, capabilities.py ──> imported by intelligence/{pipeline,understanding,model_health} [??] and agents
       │     ├─ coordinator.py, durable.py, memory_context.py ──> imported by agents/jarvis.py [??]
       │     ├─ summary.py ──> imported by server/routes.py [M]
       │     ├─ computer_routing.py + computer_tasks.py ──> core/execution, core/verification, tools/_stubs, security
       │     └─ orchestration/__init__.py [??, Mission 9.1 integration-owned] imports computer_* (9.0/9.3 owned)
       ├─ cli/__init__.py [M] ──> cli/computer_cmd.py, observability_cmd.py, workspace_cmd.py, wake_cmd.py, reminder_cmd.py, existing commands
       │     └─ computer_cmd.py ──> observability/computer_experience.py, core/config.py (create_dir=False)
       ├─ server/routes.py [M], agent_manager_routes.py [M], models.py [M]
       └─ agents/jarvis.py [??] ──> orchestration.coordinator/durable/memory_context
```

Observed boundaries / gaps:

- **No production caller of `ComputerTaskOrchestrator` or `run_computer_task` outside `orchestration/computer_tasks.py`** (confirmed with workspace-wide search of `src/openjarvis`). `cli/computer_cmd.py` only renders status/task/receipts read-only; it never runs tasks.
- `orchestration/computer_tasks.py` is the only consumer of `orchestration/computer_routing.py`.
- `observability/__init__.py` does not export `computer_experience`; that module is reached only by `cli/computer_cmd.py` and tests.
- `observability/snapshot.py` imports `core.execution` (untracked), so the observability package cannot be committed independently of the core execution/verification slice.
- `tools/__init__.py` imports `browser`, `browser_axtree`, `browser_intelligence`, `desktop`, `app_intel`; missing these untracked modules would fail tool registration.
- `cli/observability_cmd.py` contains a compatibility shape check for the `jarvis-phase16` layout (`observability.health` vs `observability.snapshot`) — cross-repository coupling in source.
- Frontend `XRayFooter.tsx` and `types/index.ts` consume generic `orchestration.receipts` / `receipts_summary` from agent results; no frontend reference to computer-task specific types was found.
- Voice (`speech/**`) and memory (`memory/**`) have no direct imports of the computer stack found; memory storage context is imported by `orchestration/memory_context.py`.
- Test coupling: all 7 `tests/observability/*.py`, all 23 `tests/orchestration/*.py`, and 21 other untracked test files import untracked modules (`observability`, `orchestration`, `tools.desktop/app_intel/browser_intelligence`, etc.).

---

## 4. Ownership conflicts and multi-mission files

Files that must not be edited/staged independently without owner sign-off:

### Mission 9.1 integration-owned (do not modify without Agent 1 coordination)

| File | State | Conflict |
|---|---|---|
| `docs/architecture/MISSION_9_1_CANONICAL_COMPUTER_INTELLIGENCE_INTEGRATION.md` | ?? | Mission 9.1 contract; other missions must not edit |
| `tests/orchestration/test_mission91_integration.py` | ?? | Mission 9.1 contract tests |
| `src/openjarvis/tools/__init__.py` | M (+10 lines) | Adds workspace/browser/desktop/app_intel modules; shared by 8.3/8.6/8.7/8.8/9.1 |
| `src/openjarvis/orchestration/__init__.py` | ?? | Re-exports 9.0 types; shared 9.0/9.1 ownership |

### Mission 9.0/9.3 concurrent owner (avoid edits)

- `src/openjarvis/orchestration/computer_tasks.py` (??)
- `tests/orchestration/test_computer_tasks.py` (??)
- Mission 9.1 report notes these changed during Mission 9.1 and at hand-off still contained in-progress test helper/expectation issues. Do not stage or edit until that owner confirms.

### Mission 9.4 / 9.4.1 (read-only computer presentation)

- `src/openjarvis/observability/computer_experience.py` (??)
- `src/openjarvis/cli/computer_cmd.py` (??)
- `src/openjarvis/cli/__init__.py` (M, +11 lines: registers computer, observability, reminder, wake, workspace)
- `src/openjarvis/cli/tool_cmd.py` (M, +66 lines: capability/confirmation/config-gate display)
- `src/openjarvis/core/config.py` (M, 287 lines; 9.4.1 added `load_config(create_dir=False)` — mixed with desktop/browser/security/other config additions)
- `tests/observability/test_mission94_computer_experience.py` (??), `tests/observability/test_mission941_readonly_status.py` (??)
- `docs/architecture/MISSION_9_4_*.md`, `MISSION_9_4_1_*.md` (??)

### Shared high-contention files (multiple missions)

| File | State | Evidence of mixed ownership |
|---|---|---|
| `src/openjarvis/core/types.py` | M (+80) | VerificationStatus/VerificationResult/evidence keys added (Slice 1) but also ToolResult fields |
| `src/openjarvis/core/events.py` | M (+147) | Executor-attested receipt fields/methods; EventBus changes |
| `src/openjarvis/core/config.py` | M (+287) | Browser/Desktop config classes, security, 9.4.1 `create_dir`, etc. |
| `src/openjarvis/tools/_stubs.py` | M (+941/-51) | Verification receipt plumbing, tool executor hardening, tool schema changes |
| `src/openjarvis/security/capabilities.py` | M | Capability inventory for browser_*/desktop_*/workspace_* tools across 8.3/8.6/8.7/9.0 |
| `src/openjarvis/security/audit.py`, `data_boundary_audit.py` | M | Security audit work + capability/verification integration |
| `src/openjarvis/traces/collector.py`, `traces/store.py` | M | JARVIS_MASTER_PLAN_AUDIT identifies these as part of the uncommitted verification subsystem |
| `src/openjarvis/agents/jarvis.py` | ?? | Imports orchestration coordinator/durable/memory_context; agent routing + orchestration |
| `src/openjarvis/server/routes.py` | M (+308/-78) | Imports orchestration.summary; server/agent integration |
| `src/openjarvis/agents/executor.py`, `orchestrator.py`, `native_react.py` | M | Multiple agent/tool-execution changes |
| `src/openjarvis/tools/browser.py`, `browser_axtree.py` | M | Pre-existing browser tools + 8.6 changes |
| `src/openjarvis/tools/desktop.py` | ?? | Exists in both repos with **different contents** (SHA256 `BBED64EBE0D6...` src vs `AC4D8548357B...` phase16) |
| `src/openjarvis/cli/observability_cmd.py` | ?? | Contains phase16-compatibility detection; owner unconfirmed |
| `src/openjarvis/memory/service.py`, `store.py`, `extractor.py` | M | Memory missions; may overlap orchestration memory context |
| `src/openjarvis/speech/**` | M/?? | Voice missions 4/7.x and Mission 9A instrumentation (`tests/speech/test_mission9a_instrumentation.py` untracked) |

### Other ambiguous files

- `src/openjarvis/core/npm.py` (??) — no obvious mission association.
- `src/openjarvis/server/bridge_factory.py` (??), `src/openjarvis/agents/tool_actions.py` (??) — untracked, likely server/agent orchestration integration.
- Entire `unknown_or_conflicting` group (see Appendix A) — requires subsystem owners to confirm before staging.

---

## 5. Comparison with `jarvis-phase16` (no copy/merge)

| Property | `src` (canonical) | `jarvis-phase16` |
|---|---|---|
| Git dir | `.../src/.git` | `.../jarvis-phase16/.git` (separate repo, not a worktree) |
| Branch | `main` | `phase16-long-term-memory` |
| HEAD | `debe6664…` | `debe6664…` (same hash) |
| Remote | GitHub `open-jarvis/OpenJarvis.git` | local path `C:\Users\i7\AppData\Local\OpenJarvis\src` |
| Porcelain status | 332 M + 315 ?? = 647 | 307 M + 247 ?? = 554 |
| Expanded status entries | 722 | 608 |
| Shared changed/untracked paths | — | 549 |
| Only in `src` | 173 | — |
| Only in `jarvis-phase16` | — | 59 |
| Mission 9.1 / 9.4 / 9.4.1 files | present (all untracked) | **absent** |
| `orchestration/` | 15 files (computer_routing, computer_tasks present) | 13 files (no `computer_*`, no `durable`?) |
| `project_intel/`, `vision/` | present (untracked) | absent |
| Phase-16-only source | — | `core/action_record.py`, `recovery_engine.py`, `recovery_event_integration.py`, `session_lifecycle.py`, `supervisor.py`, `observability/health.py`, `observability/recovery.py`, `tools/fx_macro.py`, `pdf_tool.py`, `weather.py`, plus Mission 6/7/Phase 3.5/5 docs and `tests/tools/test_desktop.py` |
| Key file content | — | **different hashes**: `tools/desktop.py`, `tools/browser.py`, `tools/__init__.py`, `core/config.py` all differ between copies |

Conclusion: identical HEAD does **not** mean identical working trees. Nothing was
copied or merged between the copies. `jarvis-phase16` is not a backup of the
canonical uncommitted state (it lacks Mission 9 files and differs in shared
files), and the canonical repo lacks phase-16-only source/docs.

---

## 6. Proposed integration order (slices)

Each slice is intended to be staged/committed separately **in a future,
separately approved mission**, using exact path staging (`git add <paths>`,
never `git add -A`), with a focused test run before commit. No slice was
implemented or staged here.

### Slice 1 — Core execution & verification foundation (**recommended first slice**)

- **Files (new/untracked):**
  - `src/openjarvis/core/execution.py`
  - `src/openjarvis/core/verification.py`
  - `src/openjarvis/core/failures.py`
  - `src/openjarvis/core/history.py`
  - `src/openjarvis/core/verifier_health.py`
- **Files (modified):**
  - `src/openjarvis/core/types.py` — verification enum/result/evidence keys (+80 lines; hunk headers show only verification additions)
  - `src/openjarvis/core/events.py` — receipt/attestation fields and verification hook (+147 lines)
  - `src/openjarvis/core/__init__.py` — only exports `VerificationResult`/`VerificationStatus` (+4 lines; verified by diff)
- **Tests (new/modified):**
  - `tests/core/test_verification.py` (??)
  - `tests/core/test_verification_receipt.py` (??)
  - `tests/core/test_failures.py` (??)
  - `tests/core/test_history_store.py` (??)
  - `tests/core/test_verifier_health.py` (??)
  - `tests/core/test_verifier_registration_startup.py` (??)
  - `tests/core/test_events.py` (M)
- **Responsible subsystem:** core (verification/execution).
- **Dependencies:** Python stdlib + tracked `core/types.py`, `core/events.py`, `core/paths.py`; no dependency on untracked orchestration, tools, security, or CLI. `core/execution.py` imports only `core.types` and `core.verification`; `core/verification.py` only `core.types`; `core/history.py` only `core.execution`.
- **Excluded from this slice:** `tests/core/test_execution_hardening.py` and `tests/core/test_execution_receipts.py` import `openjarvis.tools._stubs` (modified/contended) and belong with Slice 4; `tests/core/test_config*.py` belong with the config slice.
- **Tests required (must be executed when the slice is actually integrated; NOT run in this mission):**
  - `pytest tests/core/test_verification.py tests/core/test_verification_receipt.py tests/core/test_failures.py tests/core/test_history_store.py tests/core/test_verifier_health.py tests/core/test_verifier_registration_startup.py tests/core/test_events.py`
  - then full `pytest tests/core` regression.
- **Risks:** modifies shared tracked `core/types.py`/`core/events.py`; other missions may also rely on those files. Untracked new modules are isolated. If `test_events.py` has other non-verification expectations, separate hunks carefully.
- **Rollback:** before commit, `git reset HEAD -- <exact files>` (unstage only, worktree changes preserved; never `git checkout`/`git restore` the worktree); after commit, `git revert <commit>` (does not affect remaining dirty files).

### Slice 2 — Observability core package

- **Files:** `src/openjarvis/observability/__init__.py`, `diagnostics.py`, `events.py`, `performance.py`, `readonly.py`, `redaction.py`, `snapshot.py` (all untracked).
- **Tests:** `tests/observability/test_diagnostics.py`, `test_events.py`, `test_performance.py`, `test_redaction.py`, `test_snapshot.py` (all untracked).
- **Dependencies:** Slice 1 (`core.execution` imported by `snapshot.py`), tracked `core.events`, `core.paths`, `security.credential_stripper`.
- **Tests required:** the five files above, then `tests/observability` (will fail for `test_mission94*` until Slices 6/8/9 are in place — run the five explicitly before those tests exist in HEAD).
- **Risks:** `snapshot.py` imports untracked `core.execution`; `performance.py` reads config dir read-only. `computer_experience.py` and its two mission tests are deliberately excluded (depend on orchestration/tools/CLI/config changes).
- **Rollback:** `git reset HEAD -- <exact files>` pre-commit; `git revert` post-commit.

### Slice 3 — Core configuration and config CLI

- **Files:** `src/openjarvis/core/config.py` (M), `configs/openjarvis/config.toml` (M), `src/openjarvis/cli/config_cmd.py` (M), `tests/core/test_config.py` (M), `tests/core/test_config_phase3.py` (M), `tests/core/test_config_document_ttl.py` (??), `tests/cli/test_config_cmd.py` (M).
- **Dependencies:** Slice 1 (`core/__init__` exports) and tracked core; config additions consumed by tools/CLI slices.
- **Tests required:** the config test files above + `tests/cli/test_config_set.py` (tracked-clean) + `tests/security/test_capabilities.py`.
- **Risks:** 287-line config diff mixes desktop/browser/security/9.4.1 `create_dir` fields; cannot be split safely by hunk without subsystem owners. Stage the whole file only after reviewing all hunks. `pyproject.toml`, `uv.lock`, `.gitignore` are separate (see Slice 11).
- **Rollback:** `git reset HEAD -- <files>` pre-commit; `git revert` post-commit.

### Slice 4 — Tool execution plumbing & security gates

- **Files:** `src/openjarvis/tools/_stubs.py` (M), `src/openjarvis/tools/_paths.py` (M), `src/openjarvis/tools/apply_patch.py` (M), `src/openjarvis/security/confirmation.py` (??), `src/openjarvis/security/capabilities.py` (M), `src/openjarvis/security/audit.py` (M), `src/openjarvis/security/types.py` (M), `src/openjarvis/security/runtime.py` (M), `src/openjarvis/security/data_boundary_audit.py` (M), `src/openjarvis/security/file_utils.py` (M).
- **Tests:** `tests/core/test_execution_hardening.py`, `tests/core/test_execution_receipts.py`, `tests/tools/test_stubs.py` (M), `tests/tools/test_apply_patch.py` (M), `tests/tools/test_allowed_dirs_config.py` (M), `tests/security/test_capabilities.py`, `tests/security/test_audit.py`, `tests/security/test_merkle_audit.py` (M), `tests/security/test_data_boundary_audit.py` (M), `tests/security/test_file_permissions.py` (M).
- **Dependencies:** Slices 1 and 3; `tools/_stubs.py` imports `core.verification` and confirmation/capabilities.
- **Tests required:** the listed test files, then `tests/tools/test_stubs.py` and `tests/security` subsets.
- **Risks:** `_stubs.py` is the single largest shared tool hub (941+ lines changed); `security/capabilities.py` inventory is referenced by 8.3/8.6/8.7/9.0 routes; partial capability inventory may cause `DEFAULT_TOOL_CAPABILITIES` consistency failures. Requires security + tool-owner sign-off.
- **Rollback:** unstage exact paths; revert commit post-commit.

### Slice 5 — Orchestration core & computer task stack (conditional/blocked)

- **Files:** `src/openjarvis/orchestration/__init__.py`, `capabilities.py`, `consistency.py`, `coordinator.py`, `durable.py`, `memory_context.py`, `permissions.py`, `planner.py`, `relevance.py`, `research.py`, `residency.py`, `router.py`, `summary.py`, `computer_routing.py`, `computer_tasks.py` (all ??).
- **Tests:** `tests/orchestration/` (23 files, all ??, including `test_computer_tasks.py`, `test_mission91_integration.py`).
- **Dependencies:** Slices 1, 3, 4; `computer_tasks.py` imports `core.execution`, `core.verification`, `orchestration.computer_routing`, `tools._stubs`; `agents/jarvis.py`, `server/routes.py`, `intelligence/*` import orchestration.
- **Blocked until:** Mission 9.1 owner approves `orchestration/__init__.py` + `test_mission91_integration.py`; Mission 9.0/9.3 owner confirms `computer_tasks.py` + `test_computer_tasks.py` (hand-off noted unfinished test helpers/expectation mismatch); full orchestration tests re-run.
- **Tests required:** `tests/orchestration/test_mission91_integration.py`, `tests/orchestration/test_computer_tasks.py`, then `tests/orchestration`.
- **Risks:** highest fan-in package; all files untracked; concurrent owner changes; tests in working tree may currently fail (reported at 9.1 hand-off).
- **Rollback:** unstage exact paths; revert post-commit.

### Slice 6 — Workspace tools + project intelligence + workspace security

- **Files:** `src/openjarvis/tools/_workspace.py`, `workspace_list.py`, `workspace_search.py`, `workspace_read.py`, `workspace_analyze.py`; `src/openjarvis/security/workspace_auth.py`, `workspace_audit.py`, `workspace_diagnostics.py`; `src/openjarvis/project_intel/{__init__,common,discovery,code_graph,investigation,project_map,traceability}.py`; `src/openjarvis/cli/workspace_cmd.py`; `src/openjarvis/tools/__init__.py` (coordinate 9.1 owner), `src/openjarvis/cli/__init__.py` (coordinate), `src/openjarvis/security/capabilities.py` (already in S4).
- **Tests:** `tests/tools/test_workspace_intelligence.py`, `tests/tools/test_project_intel.py`, `tests/cli/test_workspace_cmd.py`, `tests/security/test_workspace_security_cross_platform.py`, `tests/integration/test_workspace_agent_e2e.py` (all ??).
- **Dependencies:** Slices 1, 3, 4; `tools/__init__.py` integration ownership.
- **Tests required:** listed tests + `tests/tools/test_tool_registration.py`.
- **Risks:** `tools/__init__.py` and `cli/__init__.py` contain changes for multiple slices; staging the file once registers all modules (browser/desktop/workspace) — cannot stage partial lines. Stage only after all module names in the file are approved or coordinate a single CLI/registration slice.
- **Rollback:** unstage exact paths; revert post-commit.

### Slice 7 — Browser tools (Mission 8.6)

- **Files:** `src/openjarvis/tools/browser_intelligence.py`, `browser_safety.py` (??); `src/openjarvis/tools/browser.py`, `browser_axtree.py` (M); browser capability rows in `security/capabilities.py` (already in S4); `src/openjarvis/tools/__init__.py` (already includes browser modules, coordinate).
- **Tests:** `tests/tools/browser_fixtures.py`, `test_browser_fixtures.py`, `test_browser_boundary.py`, `test_browser_intelligence.py`, `test_browser_intelligence_live.py` (??), `tests/tools/test_browser.py`, `test_browser_axtree.py` (M), `tests/integration/test_browser_intelligence_workflow.py` (??), `tests/integration/test_phase6_browser_workflow.py` (??).
- **Dependencies:** Slices 1, 3, 4.
- **Risks:** live browser tests require fixtures/network; keep live suite separate from offline gate; `browser.py` has the largest diff (+1160).
- **Rollback:** unstage exact paths; revert.

### Slice 8 — Desktop tools + application context (Missions 8.7/8.8)

- **Files:** `src/openjarvis/tools/desktop.py`, `desktop_safety.py`, `app_intel.py` (??).
- **Tests:** `tests/tools/desktop_fixtures.py`, `test_desktop_intelligence.py`, `test_desktop_live.py`, `test_app_intel.py` (??), `tests/integration/test_desktop_workflow.py` (??).
- **Dependencies:** Slices 1, 3, 4; `orchestration/computer_tasks.py` lazy-imports `app_intel`/desktop `_observe`.
- **Risks:** Windows backend real capture/OCR/input is hardware-dependent; offline tests use `FixtureDesktopBackend`; live suite not hardware-verified in this audit; `desktop.py` differs from phase16 copy (do not merge).
- **Rollback:** unstage exact paths; revert.

### Slice 9 — Computer experience presentation + CLI wiring (Missions 9.4/9.4.1)

- **Files:** `src/openjarvis/observability/computer_experience.py` (??), `src/openjarvis/cli/computer_cmd.py` (??), `src/openjarvis/cli/__init__.py` (M — registers computer, observability, reminder, wake, workspace), `src/openjarvis/cli/tool_cmd.py` (M).
- **Tests:** `tests/observability/test_mission94_computer_experience.py`, `test_mission941_readonly_status.py` (??); `tests/cli/test_config_cmd.py`, `test_config_set.py` (config dependency).
- **Dependencies:** Slices 1, 2, 3, 4, 5, 6, 7, 8 (computer_experience probes desktop/browser tools, imports orchestration states in tests, and uses `load_config(create_dir=False)` from S3); `cli/__init__.py` must be staged as a whole file, so it drags in all command registrations — coordinate with CLI owner.
- **Tests required:** focused 67-test combination from Mission 9.4.1 report (re-run; prior counts not re-verified here), plus live subprocess fresh-home `jarvis computer status --json`.
- **Risks:** `cli/__init__.py` imports untracked `computer_cmd`, `observability_cmd`, `workspace_cmd`, `wake_cmd`, `reminder_cmd`; committing it before those modules exist would break CLI import. Must be last among CLI slices or include all imported command modules.
- **Rollback:** unstage exact paths; revert.

### Slice 10 — Agents/server/frontend integration

- **Files:** `src/openjarvis/agents/jarvis.py`, `tool_actions.py` (??); modified agents/server files; `frontend/src/components/Chat/XRayFooter.tsx`, `types/index.ts`, `InputArea.tsx`, `SettingsPage.tsx`, `package-lock.json`, `frontend/src-tauri/src/lib.rs`, `tsconfig.tsbuildinfo`.
- **Dependencies:** Slices 1, 4, 5 (orchestration imports in `agents/jarvis.py`, `server/routes.py`); server imports `orchestration.summary`; frontend consumes generic receipts.
- **Tests required:** agents/server/frontend test suites (not run here); note frontend build/test environment not executed.
- **Risks:** high; requires separate ownership and verification. `frontend/tsconfig.tsbuildinfo` likely build artifact — decide whether to commit or ignore; `package-lock.json` lockfile churn.
- **Rollback:** unstage exact paths; revert.

### Slice 11 — Remaining subsystem slices (one per owner, not yet approved)

- Memory (`src/openjarvis/memory/**`, tests/memory).
- Voice (`src/openjarvis/speech/**`, cli wake/reminder + `tools/reminder_tools.py`, tests/speech).
- Channels/connectors (unknown group), engine, intelligence, learning/routing, traces/telemetry, workflow, skills, scheduler/system/sessions, vision, evals, rust/pyproject/uv.lock/docs, root `JARVIS_*.md`.

Each must be split by owner and verified separately; none should be included in the first slice.

### Slice dependencies summary

```text
S1 core execution/verification
 ├─ S2 observability core
 ├─ S3 core config
 │    └─ S4 tool executor + security gates
 │         ├─ S6 workspace/project_intel
 │         ├─ S7 browser
 │         ├─ S8 desktop/app_intel
 │         └─ S5 orchestration (conditional; blocked on owner sign-off)
 └─ S9 computer CLI presentation (needs S1,S2,S3,S4,S5,S6,S7,S8 + CLI owner)
      └─ S10 agents/server/frontend integration
S11 remaining subsystems by owner
```

---

## 7. Exact first safe integration slice

**Slice 1 — Core execution & verification foundation.**

Exact source paths to stage in the future (only after human approval):

```text
src/openjarvis/core/execution.py            (untracked, new)
src/openjarvis/core/verification.py         (untracked, new)
src/openjarvis/core/failures.py             (untracked, new)
src/openjarvis/core/history.py              (untracked, new)
src/openjarvis/core/verifier_health.py      (untracked, new)
src/openjarvis/core/types.py                (modified: verification types)
src/openjarvis/core/events.py               (modified: receipt/attestation)
src/openjarvis/core/__init__.py             (modified: VerificationResult/Status exports)
```

Exact test paths:

```text
tests/core/test_verification.py             (untracked)
tests/core/test_verification_receipt.py     (untracked)
tests/core/test_failures.py                 (untracked)
tests/core/test_history_store.py            (untracked)
tests/core/test_verifier_health.py          (untracked)
tests/core/test_verifier_registration_startup.py (untracked)
tests/core/test_events.py                   (modified)
```

Why it is safe and independently verifiable:

1. It is the lowest dependency layer of the untracked computer/verification stack: `observability/snapshot.py`, `tools/_stubs.py`, and `orchestration/computer_tasks.py` all import `core.execution` / `core.verification`.
2. Its modules import only Python stdlib and `core.types` / `core.verification` / `core.execution`; no untracked tool, orchestration, security or CLI modules.
3. The tracked-file edits are narrow and verified by diff: `core/types.py` adds verification types/tool result fields; `core/events.py` adds receipt/attestation support; `core/__init__.py` adds only the two verification exports.
4. The tests selected depend only on `openjarvis.core.*` (verified: no `tools._stubs` import). Two execution tests that do need `tools._stubs` are deliberately delayed to Slice 4.
5. It does not touch any Mission 9.1 integration-owned file, Mission 9.0/9.3 file, `core/config.py`, `tools/__init__.py`, or `cli/__init__.py`.

Acceptance criteria for the future execution of Slice 1:

- `git diff --cached --name-only` equals exactly the 8 paths above (plus 7 test paths when run with tests); no other file staged.
- The 7 listed test files pass with the project `.venv` Python and an external temp basetemp.
- `tests/core` regression passes (or any failure is documented as pre-existing/out-of-slice).
- No `git add -A`, no worktree restore/clean.

If the human prefers an even narrower first step with **zero modified tracked files**,
the alternative is a documentation-only inventory commit (e.g., this report),
but that does not unblock code integration. The recommended first code slice
remains Slice 1 above.

---

## 8. Changes that must remain untouched until owner/scope confirmation

- Mission 9.1 integration-owned: `docs/architecture/MISSION_9_1_...md`, `tests/orchestration/test_mission91_integration.py`, `src/openjarvis/tools/__init__.py`, `src/openjarvis/orchestration/__init__.py`.
- Mission 9.0/9.3 owned: `src/openjarvis/orchestration/computer_tasks.py`, `tests/orchestration/test_computer_tasks.py`.
- Mission 9.4/9.4.1 files listed in §4 until Slices 3/9 are approved (especially `core/config.py`, `cli/__init__.py`, `cli/tool_cmd.py`).
- All `unknown_or_conflicting` files (84 entries; channels, connectors, engine, intelligence, learning, workflow, skills, system, traces, telemetry, evals, mcp, sessions, sdk, scripts, rust, deploy, CI, `pyproject.toml`, `uv.lock`) until their subsystem owners confirm.
- `jarvis-phase16` working tree and its `tools/desktop.py` / shared-file variants: no copy, merge, or overwrite without explicit diff review.
- `frontend/tsconfig.tsbuildinfo`, `frontend/package-lock.json`, `uv.lock`, `pyproject.toml`, `.gitignore`, `.github/workflows/ci.yml`, `deploy/windows/install.ps1`: build/tooling metadata; confirm whether changes are intentional before staging.
- Root `JARVIS_*.md` audit documents (untracked): documentation owner confirmation only; not code.

---

## 9. Actions NOT performed

- No file was deleted, reset, restored, cleaned, checked out, stashed, staged, committed, or pushed.
- No source file was modified.
- No entry from the existing 332 modified + 315 untracked porcelain entries (647 total; 722 expanded) was altered; only this new report document was added.
- Nothing was copied or merged from `jarvis-phase16`.
- No architecture, routing, model configuration, performance, security or orchestration behavior was changed.
- No integration slice was implemented.
- No tests were executed in this mission; no test pass is claimed. (Mission 9.9 test collection previously reported 632 tests collected; not re-run here.)

---

## Appendix A — Complete classified inventory (722 expanded entries)

Format: `GROUP | STATE | PATH` where STATE is `MODIFIED` (` M`) or `UNTRACKED` (`??`).
Generated from `git status --porcelain -uall` before this report was created.

```text
agents_server | MODIFIED | src/openjarvis/agents/__init__.py
agents_server | MODIFIED | src/openjarvis/agents/_stubs.py
agents_server | MODIFIED | src/openjarvis/agents/claude_code.py
agents_server | MODIFIED | src/openjarvis/agents/executor.py
agents_server | MODIFIED | src/openjarvis/agents/hybrid/_base.py
agents_server | MODIFIED | src/openjarvis/agents/hybrid/mini_swe_agent.py
agents_server | MODIFIED | src/openjarvis/agents/hybrid/runner.py
agents_server | MODIFIED | src/openjarvis/agents/hybrid/skillorchestra/stage_router.py
agents_server | UNTRACKED | src/openjarvis/agents/jarvis.py
agents_server | MODIFIED | src/openjarvis/agents/loop_guard.py
agents_server | MODIFIED | src/openjarvis/agents/manager.py
agents_server | MODIFIED | src/openjarvis/agents/monitor_operative.py
agents_server | MODIFIED | src/openjarvis/agents/native_react.py
agents_server | MODIFIED | src/openjarvis/agents/opencode.py
agents_server | MODIFIED | src/openjarvis/agents/openhands.py
agents_server | MODIFIED | src/openjarvis/agents/orchestrator.py
agents_server | MODIFIED | src/openjarvis/agents/proactive_agent.py
agents_server | UNTRACKED | src/openjarvis/agents/tool_actions.py
agents_server | MODIFIED | src/openjarvis/agents/tool_resolver.py
agents_server | MODIFIED | src/openjarvis/server/agent_manager_routes.py
agents_server | MODIFIED | src/openjarvis/server/analytics_routes.py
agents_server | MODIFIED | src/openjarvis/server/app.py
agents_server | MODIFIED | src/openjarvis/server/auth_middleware.py
agents_server | UNTRACKED | src/openjarvis/server/bridge_factory.py
agents_server | MODIFIED | src/openjarvis/server/channel_bridge.py
agents_server | MODIFIED | src/openjarvis/server/daemon.py
agents_server | MODIFIED | src/openjarvis/server/models.py
agents_server | MODIFIED | src/openjarvis/server/routes.py
agents_server | MODIFIED | src/openjarvis/server/session_store.py
agents_server | MODIFIED | src/openjarvis/server/stream_bridge.py
agents_server | MODIFIED | src/openjarvis/server/webhook_routes.py
core_config | MODIFIED | .gitignore
core_config | MODIFIED | configs/openjarvis/config.toml
core_config | MODIFIED | pyproject.toml
core_config | MODIFIED | src/openjarvis/core/__init__.py
core_config | MODIFIED | src/openjarvis/core/config.py
core_config | MODIFIED | src/openjarvis/core/credentials.py
core_config | MODIFIED | src/openjarvis/core/events.py
core_config | UNTRACKED | src/openjarvis/core/execution.py
core_config | UNTRACKED | src/openjarvis/core/failures.py
core_config | UNTRACKED | src/openjarvis/core/history.py
core_config | UNTRACKED | src/openjarvis/core/npm.py
core_config | MODIFIED | src/openjarvis/core/types.py
core_config | MODIFIED | src/openjarvis/core/utils.py
core_config | UNTRACKED | src/openjarvis/core/verification.py
core_config | UNTRACKED | src/openjarvis/core/verifier_health.py
core_config | MODIFIED | uv.lock
documentation | UNTRACKED | docs/architecture/ACTION_RUNTIME_DESIGN.md
documentation | UNTRACKED | docs/architecture/ARCHITECTURE_READINESS_GATE.md
documentation | UNTRACKED | docs/architecture/ARCHITECTURE_REMEDIATION_REPORT.md
documentation | MODIFIED | docs/architecture/channels.md
documentation | UNTRACKED | docs/architecture/connectors.md
documentation | UNTRACKED | docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md
documentation | UNTRACKED | docs/architecture/gpu-offload-optimization.md
documentation | UNTRACKED | docs/architecture/high-impact-capability-gaps.md
documentation | UNTRACKED | docs/architecture/IMPLEMENTATION_DECISION_REGISTER.md
documentation | UNTRACKED | docs/architecture/IMPLEMENTATION_MIGRATION_SEQUENCE.md
documentation | MODIFIED | docs/architecture/intelligence.md
documentation | UNTRACKED | docs/architecture/INTELLIGENCE_ROUTING_DESIGN.md
documentation | UNTRACKED | docs/architecture/jarvis-performance-architecture.md
documentation | MODIFIED | docs/architecture/memory.md
documentation | UNTRACKED | docs/architecture/MISSION_17_DECISION_FORMALIZATION_REPORT.md
documentation | UNTRACKED | docs/architecture/MISSION_17_OPEN_DECISIONS.md
documentation | UNTRACKED | docs/architecture/MISSION_18_BENCHMARK_EVIDENCE.md
documentation | UNTRACKED | docs/architecture/MISSION_18_MEASUREMENT_BASELINE_REPORT.md
documentation | UNTRACKED | docs/architecture/MISSION_18_OD_MEASUREMENT_MATRIX.md
documentation | UNTRACKED | docs/architecture/MISSION_18_PHYSICAL_ACCEPTANCE_PROTOCOL.md
documentation | UNTRACKED | docs/architecture/MISSION_7C_OBSERVABILITY_REPORT.md
documentation | UNTRACKED | docs/architecture/MISSION_7G3_AUDIT_CLOSURE_REPORT.md
documentation | UNTRACKED | docs/architecture/MISSION_7H_PERSISTENT_RUNTIME_STATUS_PROPOSAL.md
documentation | UNTRACKED | docs/architecture/MISSION_7H1_STATUS_SPECIFICATION.md
documentation | UNTRACKED | docs/architecture/MISSION_7H2_FAILURE_MODE_ANALYSIS.md
documentation | UNTRACKED | docs/architecture/MISSION_7H2_IMPLEMENTATION_ROADMAP.md
documentation | UNTRACKED | docs/architecture/MISSION_7H2_INTEGRATION_BLUEPRINT.md
documentation | UNTRACKED | docs/architecture/MISSION_7H3_DECISION_REGISTER.md
documentation | UNTRACKED | docs/architecture/MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md
documentation | UNTRACKED | docs/architecture/MISSION_7H3_PERFORMANCE_ENGINEERING.md
documentation | UNTRACKED | docs/architecture/MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md
documentation | UNTRACKED | docs/architecture/MISSION_7H3_SECURITY_THREAT_MODEL.md
documentation | UNTRACKED | docs/architecture/MISSION_7H3_TEST_ENGINEERING_PLAN.md
documentation | UNTRACKED | docs/architecture/MISSION_7H3_TRANSPORT_DESIGN.md
documentation | UNTRACKED | docs/architecture/MISSION_7H3_WINDOWS_RELIABILITY.md
documentation | UNTRACKED | docs/architecture/MISSION_9_1_CANONICAL_COMPUTER_INTELLIGENCE_INTEGRATION.md
documentation | UNTRACKED | docs/architecture/MISSION_9_4_1_READONLY_STATUS_HARDENING.md
documentation | UNTRACKED | docs/architecture/MISSION_9_4_COMPUTER_EXPERIENCE_OPERATIONAL_INTELLIGENCE.md
documentation | UNTRACKED | docs/architecture/OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md
documentation | UNTRACKED | docs/architecture/OPENJARVIS_IMPLEMENTATION_ROADMAP.md
documentation | UNTRACKED | docs/architecture/OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md
documentation | UNTRACKED | docs/architecture/OPENJARVIS_P0_BENCHMARK_REPORT.md
documentation | UNTRACKED | docs/architecture/OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md
documentation | UNTRACKED | docs/architecture/OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md
documentation | UNTRACKED | docs/architecture/phase14-production-verification.md
documentation | UNTRACKED | docs/architecture/phase16-long-term-memory.md
documentation | UNTRACKED | docs/architecture/phase17-deep-routing-reliability.md
documentation | UNTRACKED | docs/architecture/PHYSICAL_ACCEPTANCE_CHECKLIST.md
documentation | UNTRACKED | docs/architecture/production-routing.md
documentation | MODIFIED | docs/architecture/security.md
documentation | UNTRACKED | docs/architecture/speech.md
documentation | UNTRACKED | docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md
documentation | UNTRACKED | docs/architecture/three-model-benchmark.md
documentation | UNTRACKED | docs/architecture/UNIFIED_MEMORY_CONTEXT_DESIGN.md
documentation | UNTRACKED | docs/architecture/UNIFIED_SESSION_CONTRACT.md
documentation | UNTRACKED | docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md
documentation | UNTRACKED | docs/architecture/USER_APPROVAL_REQUIRED.md
documentation | UNTRACKED | docs/architecture/vision.md
documentation | UNTRACKED | docs/design/2026-12-11-browser-integration-boundary.md
documentation | UNTRACKED | docs/design/2026-12-12-specialist-inventory.md
documentation | MODIFIED | docs/getting-started/configuration.md
documentation | MODIFIED | docs/telemetry.md
documentation | UNTRACKED | docs/testing/everyday-acceptance.md
documentation | MODIFIED | docs/user-guide/agents.md
documentation | MODIFIED | docs/user-guide/channels.md
documentation | MODIFIED | docs/user-guide/cli.md
documentation | MODIFIED | docs/user-guide/evaluations.md
documentation | MODIFIED | docs/user-guide/memory.md
documentation | MODIFIED | docs/user-guide/security.md
documentation | MODIFIED | docs/user-guide/system-access.md
documentation | MODIFIED | docs/user-guide/tools.md
documentation | UNTRACKED | JARVIS_ARCHITECTURE_MAP.md
documentation | UNTRACKED | JARVIS_CAPABILITY_INVENTORY.md
documentation | UNTRACKED | JARVIS_COMPLETE_REVIEW.md
documentation | UNTRACKED | JARVIS_CURRENT_STATE.md
documentation | UNTRACKED | JARVIS_DEFECT_REGISTRY.md
documentation | UNTRACKED | JARVIS_DEV_PROGRESS.md
documentation | UNTRACKED | JARVIS_FINAL_ACCEPTANCE_CRITERIA.md
documentation | UNTRACKED | JARVIS_FINAL_EXECUTION_PLAN.md
documentation | UNTRACKED | JARVIS_FULL_ROADMAP.md
documentation | UNTRACKED | JARVIS_GAP_ANALYSIS.md
documentation | UNTRACKED | JARVIS_IMPLEMENTATION_PHASES.md
documentation | UNTRACKED | JARVIS_MASTER_DEPENDENCY_GRAPH.md
documentation | UNTRACKED | JARVIS_MASTER_PLAN_AUDIT.md
documentation | UNTRACKED | JARVIS_REMAINING_RISKS.md
documentation | UNTRACKED | JARVIS_SECURITY_ASSESSMENT.md
documentation | UNTRACKED | JARVIS_TESTING_STRATEGY.md
documentation | UNTRACKED | JARVIS_VOICE_AUDIT.md
documentation | MODIFIED | mkdocs.yml
frontend | MODIFIED | frontend/package-lock.json
frontend | MODIFIED | frontend/src/components/Chat/InputArea.tsx
frontend | MODIFIED | frontend/src/components/Chat/XRayFooter.tsx
frontend | MODIFIED | frontend/src/pages/SettingsPage.tsx
frontend | MODIFIED | frontend/src/types/index.ts
frontend | MODIFIED | frontend/src-tauri/src/lib.rs
frontend | MODIFIED | frontend/tsconfig.tsbuildinfo
memory | UNTRACKED | src/openjarvis/memory/conflicts.py
memory | MODIFIED | src/openjarvis/memory/extractor.py
memory | UNTRACKED | src/openjarvis/memory/intelligence.py
memory | UNTRACKED | src/openjarvis/memory/projects.py
memory | UNTRACKED | src/openjarvis/memory/recall.py
memory | UNTRACKED | src/openjarvis/memory/request_context.py
memory | MODIFIED | src/openjarvis/memory/service.py
memory | MODIFIED | src/openjarvis/memory/store.py
observability_and_cli | MODIFIED | src/openjarvis/cli/__init__.py
observability_and_cli | MODIFIED | src/openjarvis/cli/_tool_names.py
observability_and_cli | MODIFIED | src/openjarvis/cli/_voice_chat.py
observability_and_cli | MODIFIED | src/openjarvis/cli/agent_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/ask.py
observability_and_cli | MODIFIED | src/openjarvis/cli/auth_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/bench_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/channel_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/chat_cmd.py
observability_and_cli | UNTRACKED | src/openjarvis/cli/computer_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/config_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/deep_research_setup_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/doctor_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/gui_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/memory_cmd.py
observability_and_cli | UNTRACKED | src/openjarvis/cli/observability_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/registry_cmd.py
observability_and_cli | UNTRACKED | src/openjarvis/cli/reminder_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/scan_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/scheduler_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/serve.py
observability_and_cli | MODIFIED | src/openjarvis/cli/skill_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/tool_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/vault_cmd.py
observability_and_cli | UNTRACKED | src/openjarvis/cli/wake_cmd.py
observability_and_cli | MODIFIED | src/openjarvis/cli/workflow_cmd.py
observability_and_cli | UNTRACKED | src/openjarvis/cli/workspace_cmd.py
observability_and_cli | UNTRACKED | src/openjarvis/observability/__init__.py
observability_and_cli | UNTRACKED | src/openjarvis/observability/computer_experience.py
observability_and_cli | UNTRACKED | src/openjarvis/observability/diagnostics.py
observability_and_cli | UNTRACKED | src/openjarvis/observability/events.py
observability_and_cli | UNTRACKED | src/openjarvis/observability/performance.py
observability_and_cli | UNTRACKED | src/openjarvis/observability/readonly.py
observability_and_cli | UNTRACKED | src/openjarvis/observability/redaction.py
observability_and_cli | UNTRACKED | src/openjarvis/observability/snapshot.py
orchestration | UNTRACKED | src/openjarvis/orchestration/__init__.py
orchestration | UNTRACKED | src/openjarvis/orchestration/capabilities.py
orchestration | UNTRACKED | src/openjarvis/orchestration/computer_routing.py
orchestration | UNTRACKED | src/openjarvis/orchestration/computer_tasks.py
orchestration | UNTRACKED | src/openjarvis/orchestration/consistency.py
orchestration | UNTRACKED | src/openjarvis/orchestration/coordinator.py
orchestration | UNTRACKED | src/openjarvis/orchestration/durable.py
orchestration | UNTRACKED | src/openjarvis/orchestration/memory_context.py
orchestration | UNTRACKED | src/openjarvis/orchestration/permissions.py
orchestration | UNTRACKED | src/openjarvis/orchestration/planner.py
orchestration | UNTRACKED | src/openjarvis/orchestration/relevance.py
orchestration | UNTRACKED | src/openjarvis/orchestration/research.py
orchestration | UNTRACKED | src/openjarvis/orchestration/residency.py
orchestration | UNTRACKED | src/openjarvis/orchestration/router.py
orchestration | UNTRACKED | src/openjarvis/orchestration/summary.py
other_unassigned | UNTRACKED | src/openjarvis/project_intel/__init__.py
other_unassigned | UNTRACKED | src/openjarvis/project_intel/code_graph.py
other_unassigned | UNTRACKED | src/openjarvis/project_intel/common.py
other_unassigned | UNTRACKED | src/openjarvis/project_intel/discovery.py
other_unassigned | UNTRACKED | src/openjarvis/project_intel/investigation.py
other_unassigned | UNTRACKED | src/openjarvis/project_intel/project_map.py
other_unassigned | UNTRACKED | src/openjarvis/project_intel/traceability.py
other_unassigned | UNTRACKED | src/openjarvis/vision/__init__.py
other_unassigned | UNTRACKED | src/openjarvis/vision/inputs.py
other_unassigned | UNTRACKED | src/openjarvis/vision/provider.py
tests | UNTRACKED | tests/_pytest_temproot.py
tests | UNTRACKED | tests/agents/test_absent_tool_action.py
tests | UNTRACKED | tests/agents/test_action_input_repair.py
tests | MODIFIED | tests/agents/test_base_agent.py
tests | MODIFIED | tests/agents/test_executor.py
tests | MODIFIED | tests/agents/test_loop_guard.py
tests | MODIFIED | tests/agents/test_manager.py
tests | UNTRACKED | tests/agents/test_native_react_action_input.py
tests | UNTRACKED | tests/agents/test_native_react_tool_call_repair.py
tests | MODIFIED | tests/agents/test_orchestrator.py
tests | MODIFIED | tests/agents/test_proactive_agent.py
tests | MODIFIED | tests/agents/test_trace_recording.py
tests | UNTRACKED | tests/analytics/test_project_key.py
tests | UNTRACKED | tests/channels/test_channel_approvals.py
tests | MODIFIED | tests/channels/test_channel_contract.py
tests | UNTRACKED | tests/channels/test_channel_turn.py
tests | MODIFIED | tests/channels/test_channels_phase21.py
tests | MODIFIED | tests/channels/test_discord_channel.py
tests | MODIFIED | tests/channels/test_email_channel.py
tests | UNTRACKED | tests/channels/test_registry_recovery.py
tests | MODIFIED | tests/channels/test_sendblue.py
tests | MODIFIED | tests/channels/test_slack_messaging.py
tests | MODIFIED | tests/channels/test_stubs.py
tests | MODIFIED | tests/channels/test_twilio_sms.py
tests | MODIFIED | tests/channels/test_webhook.py
tests | MODIFIED | tests/channels/test_whatsapp_baileys.py
tests | UNTRACKED | tests/channels/test_whatsapp_baileys_bridge.py
tests | UNTRACKED | tests/channels/test_wire_channel_approvals.py
tests | UNTRACKED | tests/cli/_registry_reload.py
tests | MODIFIED | tests/cli/test_agent_cmd.py
tests | MODIFIED | tests/cli/test_ask_agent.py
tests | MODIFIED | tests/cli/test_ask_e2e.py
tests | UNTRACKED | tests/cli/test_ask_memory_write.py
tests | UNTRACKED | tests/cli/test_ask_orchestration_surface.py
tests | MODIFIED | tests/cli/test_ask_router.py
tests | MODIFIED | tests/cli/test_ask_vision.py
tests | MODIFIED | tests/cli/test_bench_cmd.py
tests | MODIFIED | tests/cli/test_channel_cmd.py
tests | MODIFIED | tests/cli/test_chat_cmd.py
tests | MODIFIED | tests/cli/test_cli_picker_integration.py
tests | MODIFIED | tests/cli/test_config_cmd.py
tests | MODIFIED | tests/cli/test_daemon_cmd.py
tests | MODIFIED | tests/cli/test_daemon_identity.py
tests | MODIFIED | tests/cli/test_deep_research_setup.py
tests | MODIFIED | tests/cli/test_doctor_cmd.py
tests | UNTRACKED | tests/cli/test_doctor_verification.py
tests | UNTRACKED | tests/cli/test_doctor_verifier_health.py
tests | MODIFIED | tests/cli/test_init_host.py
tests | MODIFIED | tests/cli/test_memory_cmd.py
tests | UNTRACKED | tests/cli/test_memory_docs_cmd.py
tests | UNTRACKED | tests/cli/test_memory_intelligence_cmd.py
tests | MODIFIED | tests/cli/test_model_convert.py
tests | UNTRACKED | tests/cli/test_observability_cmd.py
tests | MODIFIED | tests/cli/test_registry_cmd.py
tests | UNTRACKED | tests/cli/test_registry_reload.py
tests | UNTRACKED | tests/cli/test_reminder_cmd.py
tests | MODIFIED | tests/cli/test_scan.py
tests | UNTRACKED | tests/cli/test_serve_channel_bridge_system.py
tests | MODIFIED | tests/cli/test_serve_channel_wiring.py
tests | MODIFIED | tests/cli/test_serve_persona.py
tests | MODIFIED | tests/cli/test_serve_single_build.py
tests | MODIFIED | tests/cli/test_serve_tools.py
tests | MODIFIED | tests/cli/test_skill_run_security.py
tests | MODIFIED | tests/cli/test_vault_cmd.py
tests | UNTRACKED | tests/cli/test_wake_cmd.py
tests | MODIFIED | tests/cli/test_workflow_cmd.py
tests | UNTRACKED | tests/cli/test_workspace_cmd.py
tests | MODIFIED | tests/conftest.py
tests | MODIFIED | tests/connectors/test_apple_calendar.py
tests | UNTRACKED | tests/connectors/test_connectors_architecture_doc.py
tests | MODIFIED | tests/connectors/test_live_smoke.py
tests | MODIFIED | tests/core/test_config.py
tests | UNTRACKED | tests/core/test_config_document_ttl.py
tests | MODIFIED | tests/core/test_config_phase3.py
tests | MODIFIED | tests/core/test_credentials.py
tests | MODIFIED | tests/core/test_events.py
tests | UNTRACKED | tests/core/test_execution_hardening.py
tests | UNTRACKED | tests/core/test_execution_receipts.py
tests | UNTRACKED | tests/core/test_failures.py
tests | UNTRACKED | tests/core/test_file_permissions_windows.py
tests | UNTRACKED | tests/core/test_history_store.py
tests | UNTRACKED | tests/core/test_process_teardown.py
tests | UNTRACKED | tests/core/test_project_memory_integration.py
tests | UNTRACKED | tests/core/test_verification.py
tests | UNTRACKED | tests/core/test_verification_receipt.py
tests | UNTRACKED | tests/core/test_verifier_health.py
tests | UNTRACKED | tests/core/test_verifier_registration_startup.py
tests | MODIFIED | tests/deploy/test_render_blueprint.py
tests | MODIFIED | tests/deployment/test_desktop_notarization_preflight.py
tests | MODIFIED | tests/deployment/test_desktop_release_publish.py
tests | MODIFIED | tests/deployment/test_packaging.py
tests | UNTRACKED | tests/deployment/test_repo_artifacts.py
tests | MODIFIED | tests/deployment/test_windows_arm64_desktop.py
tests | UNTRACKED | tests/docs/test_architecture_queue_docs.py
tests | UNTRACKED | tests/docs/test_architecture_readiness_gate_docs.py
tests | UNTRACKED | tests/docs/test_architecture_remediation_docs.py
tests | UNTRACKED | tests/docs/test_configuration_memory_fields.py
tests | UNTRACKED | tests/docs/test_credentials_encryption_doc.py
tests | UNTRACKED | tests/docs/test_document_lifecycle_doc.py
tests | UNTRACKED | tests/docs/test_execution_doc.py
tests | UNTRACKED | tests/docs/test_mission17_decision_formalization_docs.py
tests | UNTRACKED | tests/docs/test_security_config_doc.py
tests | UNTRACKED | tests/docs/test_unified_session_contract_doc.py
tests | UNTRACKED | tests/engine/test_async_loop.py
tests | MODIFIED | tests/engine/test_discovery.py
tests | MODIFIED | tests/engine/test_engine_wrappers.py
tests | MODIFIED | tests/engine/test_nim.py
tests | UNTRACKED | tests/engine/test_offload_profile.py
tests | UNTRACKED | tests/engine/test_ollama_keep_alive.py
tests | MODIFIED | tests/engine/test_ollama_runtime_options.py
tests | UNTRACKED | tests/evals/test_unattended_execution.py
tests | UNTRACKED | tests/integration/test_browser_intelligence_workflow.py
tests | UNTRACKED | tests/integration/test_cli_http_parity.py
tests | UNTRACKED | tests/integration/test_desktop_workflow.py
tests | UNTRACKED | tests/integration/test_everyday_acceptance.py
tests | MODIFIED | tests/integration/test_integration.py
tests | MODIFIED | tests/integration/test_integration_extended.py
tests | UNTRACKED | tests/integration/test_live_http_execution.py
tests | UNTRACKED | tests/integration/test_orchestration_live.py
tests | UNTRACKED | tests/integration/test_phase10_benchmark.py
tests | UNTRACKED | tests/integration/test_phase6_browser_workflow.py
tests | UNTRACKED | tests/integration/test_phase6_cli_workflow.py
tests | UNTRACKED | tests/integration/test_phase6_research_workflow.py
tests | UNTRACKED | tests/integration/test_phase9_intelligence_e2e.py
tests | UNTRACKED | tests/integration/test_workspace_agent_e2e.py
tests | UNTRACKED | tests/intelligence/test_benchmark_contract.py
tests | UNTRACKED | tests/intelligence/test_model_health.py
tests | UNTRACKED | tests/intelligence/test_pipeline.py
tests | UNTRACKED | tests/intelligence/test_understanding.py
tests | UNTRACKED | tests/learning/routing/test_selection.py
tests | UNTRACKED | tests/learning/routing/test_tiered_policy.py
tests | MODIFIED | tests/learning/spec_search/test_paths.py
tests | MODIFIED | tests/learning/test_device_selection.py
tests | MODIFIED | tests/mcp/test_discovery.py
tests | MODIFIED | tests/memory/test_bm25.py
tests | MODIFIED | tests/memory/test_context.py
tests | UNTRACKED | tests/memory/test_document_lifecycle.py
tests | UNTRACKED | tests/memory/test_embeddings_ollama.py
tests | MODIFIED | tests/memory/test_fact_extractor.py
tests | MODIFIED | tests/memory/test_fact_store.py
tests | UNTRACKED | tests/memory/test_memory_architecture_doc.py
tests | UNTRACKED | tests/memory/test_memory_contracts.py
tests | UNTRACKED | tests/memory/test_memory_lifecycle.py
tests | MODIFIED | tests/memory/test_memory_service.py
tests | UNTRACKED | tests/memory/test_persistent_intelligence.py
tests | UNTRACKED | tests/memory/test_query_prep.py
tests | UNTRACKED | tests/memory/test_request_context.py
tests | MODIFIED | tests/memory/test_sqlite.py
tests | MODIFIED | tests/memory/test_storage_suite.py
tests | UNTRACKED | tests/memory/test_user_guide_memory_doc.py
tests | UNTRACKED | tests/observability/test_diagnostics.py
tests | UNTRACKED | tests/observability/test_events.py
tests | UNTRACKED | tests/observability/test_mission94_computer_experience.py
tests | UNTRACKED | tests/observability/test_mission941_readonly_status.py
tests | UNTRACKED | tests/observability/test_performance.py
tests | UNTRACKED | tests/observability/test_redaction.py
tests | UNTRACKED | tests/observability/test_snapshot.py
tests | UNTRACKED | tests/orchestration/test_capabilities_router.py
tests | UNTRACKED | tests/orchestration/test_computer_tasks.py
tests | UNTRACKED | tests/orchestration/test_consistency.py
tests | UNTRACKED | tests/orchestration/test_coordinator.py
tests | UNTRACKED | tests/orchestration/test_dependency_scheduler.py
tests | UNTRACKED | tests/orchestration/test_durable_orchestration.py
tests | UNTRACKED | tests/orchestration/test_execution_visibility.py
tests | UNTRACKED | tests/orchestration/test_jarvis_agent.py
tests | UNTRACKED | tests/orchestration/test_jarvis_pipeline.py
tests | UNTRACKED | tests/orchestration/test_mission91_integration.py
tests | UNTRACKED | tests/orchestration/test_permissions.py
tests | UNTRACKED | tests/orchestration/test_phase11_performance.py
tests | UNTRACKED | tests/orchestration/test_planner.py
tests | UNTRACKED | tests/orchestration/test_research_provenance.py
tests | UNTRACKED | tests/orchestration/test_research_quality_surface.py
tests | UNTRACKED | tests/orchestration/test_research_relevance.py
tests | UNTRACKED | tests/orchestration/test_specialist_availability.py
tests | UNTRACKED | tests/orchestration/test_specialist_inventory.py
tests | UNTRACKED | tests/orchestration/test_step_memory.py
tests | UNTRACKED | tests/orchestration/test_summary.py
tests | UNTRACKED | tests/orchestration/test_tool_claims.py
tests | UNTRACKED | tests/orchestration/test_tool_failure_grading.py
tests | UNTRACKED | tests/orchestration/test_verification_grading.py
tests | MODIFIED | tests/pearl/test_model_converter.py
tests | MODIFIED | tests/scheduler/test_scheduler.py
tests | UNTRACKED | tests/scheduler/test_scheduler_reminder_notify.py
tests | UNTRACKED | tests/scheduler/test_scheduler_wiring.py
tests | UNTRACKED | tests/sdk/test_builder_tools_and_channels.py
tests | MODIFIED | tests/sdk/test_sdk.py
tests | MODIFIED | tests/sdk/test_system.py
tests | UNTRACKED | tests/security/test_confirmation_lifecycle.py
tests | MODIFIED | tests/security/test_data_boundary_audit.py
tests | UNTRACKED | tests/security/test_enforce_tool_confirmation.py
tests | UNTRACKED | tests/security/test_engine_boundary.py
tests | MODIFIED | tests/security/test_file_permissions.py
tests | MODIFIED | tests/security/test_merkle_audit.py
tests | UNTRACKED | tests/security/test_pairing.py
tests | UNTRACKED | tests/security/test_prompt_injection_boundaries.py
tests | UNTRACKED | tests/security/test_rk29_storage_metadata_forgery.py
tests | UNTRACKED | tests/security/test_ssrf_protection_setting.py
tests | MODIFIED | tests/security/test_subprocess_sandbox.py
tests | MODIFIED | tests/security/test_taint_propagation.py
tests | UNTRACKED | tests/security/test_verification_sink_matrix.py
tests | UNTRACKED | tests/security/test_workspace_audit.py
tests | UNTRACKED | tests/security/test_workspace_auth_diagnostics.py
tests | UNTRACKED | tests/security/test_workspace_blocked_receipts.py
tests | UNTRACKED | tests/security/test_workspace_receipt_matrix.py
tests | UNTRACKED | tests/security/test_workspace_security_cross_platform.py
tests | MODIFIED | tests/server/conftest.py
tests | MODIFIED | tests/server/test_agent_manager_routes.py
tests | UNTRACKED | tests/server/test_bind_safety.py
tests | UNTRACKED | tests/server/test_bridge_factory.py
tests | MODIFIED | tests/server/test_channel_bridge.py
tests | UNTRACKED | tests/server/test_channel_bridge_approvals.py
tests | UNTRACKED | tests/server/test_channel_bridge_real_agent.py
tests | MODIFIED | tests/server/test_channel_routes.py
tests | MODIFIED | tests/server/test_deep_research_tools_wiring.py
tests | MODIFIED | tests/server/test_managed_agent_resolved_tools.py
tests | UNTRACKED | tests/server/test_orchestration_response.py
tests | MODIFIED | tests/server/test_routes.py
tests | MODIFIED | tests/server/test_session_store.py
tests | MODIFIED | tests/server/test_stream_bridge.py
tests | UNTRACKED | tests/server/test_webhook_agent_reply_live.py
tests | MODIFIED | tests/server/test_webhook_routes.py
tests | MODIFIED | tests/sessions/test_session.py
tests | MODIFIED | tests/skills/test_skills.py
tests | UNTRACKED | tests/skills/test_sources_git_hardening.py
tests | UNTRACKED | tests/speech/test_assistant_loop.py
tests | UNTRACKED | tests/speech/test_audio_device.py
tests | UNTRACKED | tests/speech/test_barge_in.py
tests | UNTRACKED | tests/speech/test_conversation.py
tests | UNTRACKED | tests/speech/test_device_consistency.py
tests | UNTRACKED | tests/speech/test_duplicate_wake_real_model.py
tests | MODIFIED | tests/speech/test_faster_whisper.py
tests | UNTRACKED | tests/speech/test_faster_whisper_cuda_fallback.py
tests | UNTRACKED | tests/speech/test_half_duplex_handoff.py
tests | UNTRACKED | tests/speech/test_half_duplex_handoff.py.phase18-backup
tests | UNTRACKED | tests/speech/test_llm_warmup.py
tests | UNTRACKED | tests/speech/test_local_only_discovery.py
tests | UNTRACKED | tests/speech/test_mission9a_instrumentation.py
tests | UNTRACKED | tests/speech/test_openwakeword.py
tests | UNTRACKED | tests/speech/test_openwakeword.py.phase18-backup
tests | UNTRACKED | tests/speech/test_recovery_mission7.py
tests | UNTRACKED | tests/speech/test_reminder_intent.py
tests | UNTRACKED | tests/speech/test_reply_budget.py
tests | UNTRACKED | tests/speech/test_sentence_chunks.py
tests | UNTRACKED | tests/speech/test_silence.py
tests | UNTRACKED | tests/speech/test_speech_architecture_doc.py
tests | UNTRACKED | tests/speech/test_stop_command_exit.py
tests | MODIFIED | tests/speech/test_tts_backends.py
tests | UNTRACKED | tests/speech/test_tts_cache.py
tests | UNTRACKED | tests/speech/test_tts_stage_metrics.py
tests | UNTRACKED | tests/speech/test_tts_warm.py
tests | UNTRACKED | tests/speech/test_voice_dependencies.py
tests | UNTRACKED | tests/speech/test_voice_integration.py
tests | MODIFIED | tests/speech/test_voice_io.py
tests | UNTRACKED | tests/speech/test_voice_pipeline.py
tests | UNTRACKED | tests/speech/test_voice_reply_loop.py
tests | MODIFIED | tests/speech/test_voice_selection.py
tests | UNTRACKED | tests/speech/test_voice_session.py
tests | MODIFIED | tests/speech/test_voice_streaming.py
tests | UNTRACKED | tests/speech/test_voice_streaming_integration.py
tests | UNTRACKED | tests/speech/test_voice_telemetry.py
tests | UNTRACKED | tests/speech/test_wake_pause_resume.py
tests | UNTRACKED | tests/speech/test_wake_reliability.py
tests | UNTRACKED | tests/speech/test_wake_runtime.py
tests | UNTRACKED | tests/speech/test_wake_supervisor.py
tests | UNTRACKED | tests/speech/test_wake_word.py
tests | UNTRACKED | tests/speech/test_web_lookup.py
tests | UNTRACKED | tests/speech/test_whisper_beam_size.py
tests | MODIFIED | tests/telemetry/test_energy_wiring.py
tests | MODIFIED | tests/telemetry/test_store.py
tests | UNTRACKED | tests/test_pytest_temproot.py
tests | MODIFIED | tests/test_query_orchestrator.py
tests | UNTRACKED | tests/tools/browser_fixtures.py
tests | UNTRACKED | tests/tools/desktop_fixtures.py
tests | UNTRACKED | tests/tools/fixtures/browser/content.html
tests | UNTRACKED | tests/tools/fixtures/browser/empty.html
tests | UNTRACKED | tests/tools/fixtures/browser/forms.html
tests | UNTRACKED | tests/tools/fixtures/browser/injection.html
tests | UNTRACKED | tests/tools/fixtures/browser/links.html
tests | UNTRACKED | tests/tools/fixtures/browser/malformed.html
tests | UNTRACKED | tests/tools/fixtures/browser/search.html
tests | UNTRACKED | tests/tools/fixtures/browser/simple.html
tests | UNTRACKED | tests/tools/fixtures/browser/table.html
tests | UNTRACKED | tests/tools/storage/test_resolve.py
tests | MODIFIED | tests/tools/test_agent_tools.py
tests | MODIFIED | tests/tools/test_allowed_dirs_config.py
tests | UNTRACKED | tests/tools/test_app_intel.py
tests | MODIFIED | tests/tools/test_apply_patch.py
tests | MODIFIED | tests/tools/test_audio_tool.py
tests | MODIFIED | tests/tools/test_browser.py
tests | MODIFIED | tests/tools/test_browser_axtree.py
tests | UNTRACKED | tests/tools/test_browser_boundary.py
tests | UNTRACKED | tests/tools/test_browser_fixtures.py
tests | UNTRACKED | tests/tools/test_browser_intelligence.py
tests | UNTRACKED | tests/tools/test_browser_intelligence_live.py
tests | UNTRACKED | tests/tools/test_browser_live.py
tests | MODIFIED | tests/tools/test_calculator.py
tests | UNTRACKED | tests/tools/test_calculator_verifier.py
tests | UNTRACKED | tests/tools/test_code_exec_confirmation.py
tests | MODIFIED | tests/tools/test_code_interpreter.py
tests | MODIFIED | tests/tools/test_code_interpreter_ast.py
tests | UNTRACKED | tests/tools/test_desktop_intelligence.py
tests | UNTRACKED | tests/tools/test_desktop_live.py
tests | MODIFIED | tests/tools/test_file_read.py
tests | UNTRACKED | tests/tools/test_file_read_verifier.py
tests | MODIFIED | tests/tools/test_file_write.py
tests | MODIFIED | tests/tools/test_http_request.py
tests | MODIFIED | tests/tools/test_image_tool.py
tests | UNTRACKED | tests/tools/test_memory_manage_verifier.py
tests | UNTRACKED | tests/tools/test_project_intel.py
tests | UNTRACKED | tests/tools/test_reminder_tools.py
tests | MODIFIED | tests/tools/test_retrieval.py
tests | MODIFIED | tests/tools/test_storage_tools.py
tests | MODIFIED | tests/tools/test_stubs.py
tests | UNTRACKED | tests/tools/test_tool_inventory.py
tests | MODIFIED | tests/tools/test_tool_registration.py
tests | MODIFIED | tests/tools/test_tool_timeout.py
tests | UNTRACKED | tests/tools/test_verifier_health_recording.py
tests | UNTRACKED | tests/tools/test_verifier_read_back.py
tests | UNTRACKED | tests/tools/test_verifier_timeout.py
tests | MODIFIED | tests/tools/test_web_search.py
tests | UNTRACKED | tests/tools/test_web_search_cache.py
tests | UNTRACKED | tests/tools/test_workspace_intelligence.py
tests | MODIFIED | tests/traces/test_collector.py
tests | UNTRACKED | tests/traces/test_skill_metadata_privacy.py
tests | MODIFIED | tests/traces/test_store.py
tests | UNTRACKED | tests/traces/test_verification_persistence.py
tests | UNTRACKED | tests/vision/test_execution_paths.py
tests | UNTRACKED | tests/vision/test_provider.py
tests | UNTRACKED | tests/workflow/test_durable_state.py
tests | UNTRACKED | tests/workflow/test_loader.py
tests | MODIFIED | tests/workflow/test_workflow.py
tests | UNTRACKED | tests/workflow/test_workflow_recovery.py
tools_desktop_security | MODIFIED | src/openjarvis/security/audit.py
tools_desktop_security | MODIFIED | src/openjarvis/security/capabilities.py
tools_desktop_security | UNTRACKED | src/openjarvis/security/confirmation.py
tools_desktop_security | MODIFIED | src/openjarvis/security/data_boundary_audit.py
tools_desktop_security | MODIFIED | src/openjarvis/security/file_utils.py
tools_desktop_security | UNTRACKED | src/openjarvis/security/pairing.py
tools_desktop_security | MODIFIED | src/openjarvis/security/runtime.py
tools_desktop_security | MODIFIED | src/openjarvis/security/subprocess_sandbox.py
tools_desktop_security | MODIFIED | src/openjarvis/security/types.py
tools_desktop_security | UNTRACKED | src/openjarvis/security/workspace_audit.py
tools_desktop_security | UNTRACKED | src/openjarvis/security/workspace_auth.py
tools_desktop_security | UNTRACKED | src/openjarvis/security/workspace_diagnostics.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/__init__.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/_diff_preview.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/_paths.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/_safe_file_write.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/_stubs.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/_workspace.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/app_intel.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/apply_patch.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/audio_tool.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/browser.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/browser_axtree.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/browser_intelligence.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/browser_safety.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/calculator.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/channel_tools.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/code_interpreter.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/code_interpreter_docker.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/desktop.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/desktop_safety.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/digest_collect.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/docker_shell_exec.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/file_read.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/file_write.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/git_tool.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/http_request.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/image_tool.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/knowledge_search.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/knowledge_sql.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/knowledge_tools.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/llm_tool.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/memory_manage.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/proactive_tools.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/reminder_tools.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/repl.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/retrieval.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/scan_chunks.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/shell_exec.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/skill_manage.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/storage/_query.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/storage/_stubs.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/storage/bm25.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/storage/colbert_backend.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/storage/context.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/storage/embeddings.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/storage/hybrid.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/storage/lifecycle.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/storage/resolve.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/storage/sqlite.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/storage_tools.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/templates/loader.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/text_to_speech.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/think.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/user_profile_manage.py
tools_desktop_security | MODIFIED | src/openjarvis/tools/web_search.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/workspace_analyze.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/workspace_list.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/workspace_read.py
tools_desktop_security | UNTRACKED | src/openjarvis/tools/workspace_search.py
unknown_or_conflicting | MODIFIED | .github/workflows/ci.yml
unknown_or_conflicting | MODIFIED | deploy/windows/install.ps1
unknown_or_conflicting | MODIFIED | rust/crates/openjarvis-python/src/storage.rs
unknown_or_conflicting | UNTRACKED | scripts/browser_demo.py
unknown_or_conflicting | UNTRACKED | scripts/declare_floor_capabilities.py
unknown_or_conflicting | UNTRACKED | scripts/tool_inventory.py
unknown_or_conflicting | MODIFIED | src/openjarvis/analytics/client.py
unknown_or_conflicting | MODIFIED | src/openjarvis/bench/latency.py
unknown_or_conflicting | MODIFIED | src/openjarvis/bench/throughput.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/_stubs.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/channels/approvals.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/bluebubbles.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/discord_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/email_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/feishu.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/gmail.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/google_chat.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/channels/inbound.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/irc_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/line_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/mastodon_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/matrix_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/mattermost.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/messenger_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/nostr_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/reddit_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/rocketchat_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/sendblue.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/signal_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/slack.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/teams.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/telegram.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/channels/turn.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/twilio_sms.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/twitch_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/twitter_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/viber_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/webhook.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/whatsapp.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/whatsapp_baileys.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/whatsapp_baileys_bridge/src/bridge.ts
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/xmpp_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/channels/zulip_channel.py
unknown_or_conflicting | MODIFIED | src/openjarvis/connectors/apple_calendar.py
unknown_or_conflicting | MODIFIED | src/openjarvis/connectors/attachment_store.py
unknown_or_conflicting | MODIFIED | src/openjarvis/engine/__init__.py
unknown_or_conflicting | MODIFIED | src/openjarvis/engine/_async_loop.py
unknown_or_conflicting | MODIFIED | src/openjarvis/engine/_discovery.py
unknown_or_conflicting | MODIFIED | src/openjarvis/engine/multi.py
unknown_or_conflicting | MODIFIED | src/openjarvis/engine/nim.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/engine/offload.py
unknown_or_conflicting | MODIFIED | src/openjarvis/engine/ollama.py
unknown_or_conflicting | MODIFIED | src/openjarvis/evals/backends/jarvis_agent.py
unknown_or_conflicting | MODIFIED | src/openjarvis/evals/scorers/swebench_harness.py
unknown_or_conflicting | MODIFIED | src/openjarvis/evals/tests/test_backends.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/intelligence/benchmark.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/intelligence/model_health.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/intelligence/pipeline.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/intelligence/understanding.py
unknown_or_conflicting | MODIFIED | src/openjarvis/learning/__init__.py
unknown_or_conflicting | MODIFIED | src/openjarvis/learning/routing/router.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/learning/routing/selection.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/learning/routing/tiered_policy.py
unknown_or_conflicting | MODIFIED | src/openjarvis/mcp/server.py
unknown_or_conflicting | MODIFIED | src/openjarvis/scheduler/scheduler.py
unknown_or_conflicting | MODIFIED | src/openjarvis/sdk.py
unknown_or_conflicting | MODIFIED | src/openjarvis/sessions/session.py
unknown_or_conflicting | MODIFIED | src/openjarvis/skills/executor.py
unknown_or_conflicting | MODIFIED | src/openjarvis/skills/sources/base.py
unknown_or_conflicting | MODIFIED | src/openjarvis/skills/sources/github.py
unknown_or_conflicting | MODIFIED | src/openjarvis/skills/sources/hermes.py
unknown_or_conflicting | MODIFIED | src/openjarvis/skills/sources/openclaw.py
unknown_or_conflicting | MODIFIED | src/openjarvis/skills/tool_adapter.py
unknown_or_conflicting | MODIFIED | src/openjarvis/system/builder.py
unknown_or_conflicting | MODIFIED | src/openjarvis/system/core.py
unknown_or_conflicting | MODIFIED | src/openjarvis/system/orchestrator.py
unknown_or_conflicting | MODIFIED | src/openjarvis/telemetry/store.py
unknown_or_conflicting | MODIFIED | src/openjarvis/traces/collector.py
unknown_or_conflicting | MODIFIED | src/openjarvis/traces/store.py
unknown_or_conflicting | MODIFIED | src/openjarvis/workflow/__init__.py
unknown_or_conflicting | MODIFIED | src/openjarvis/workflow/engine.py
unknown_or_conflicting | MODIFIED | src/openjarvis/workflow/loader.py
unknown_or_conflicting | UNTRACKED | src/openjarvis/workflow/state.py
unknown_or_conflicting | MODIFIED | src/openjarvis/workflow/types.py
voice | UNTRACKED | src/openjarvis/speech/_assistant_loop.py
voice | UNTRACKED | src/openjarvis/speech/_audio_device.py
voice | UNTRACKED | src/openjarvis/speech/_barge_in.py
voice | UNTRACKED | src/openjarvis/speech/_conversation.py
voice | MODIFIED | src/openjarvis/speech/_discovery.py
voice | UNTRACKED | src/openjarvis/speech/_openwakeword.py
voice | UNTRACKED | src/openjarvis/speech/_reminder_intent.py
voice | UNTRACKED | src/openjarvis/speech/_sentence_chunks.py
voice | UNTRACKED | src/openjarvis/speech/_silence.py
voice | MODIFIED | src/openjarvis/speech/_stubs.py
voice | UNTRACKED | src/openjarvis/speech/_voice_diagnostics.py
voice | UNTRACKED | src/openjarvis/speech/_voice_pipeline.py
voice | UNTRACKED | src/openjarvis/speech/_voice_session.py
voice | UNTRACKED | src/openjarvis/speech/_voice_telemetry.py
voice | UNTRACKED | src/openjarvis/speech/_wake_keep_awake.py
voice | UNTRACKED | src/openjarvis/speech/_wake_listener.py
voice | UNTRACKED | src/openjarvis/speech/_wake_runtime.py
voice | UNTRACKED | src/openjarvis/speech/_wake_startup.py
voice | UNTRACKED | src/openjarvis/speech/_wake_supervisor.py
voice | UNTRACKED | src/openjarvis/speech/_wake_word.py
voice | UNTRACKED | src/openjarvis/speech/_web_lookup.py
voice | MODIFIED | src/openjarvis/speech/faster_whisper.py
voice | MODIFIED | src/openjarvis/speech/kokoro_tts.py
voice | MODIFIED | src/openjarvis/speech/tts.py
voice | MODIFIED | src/openjarvis/speech/voice_io.py
```
