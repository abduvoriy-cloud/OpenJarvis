# OJ-MISSION-13 - JARVIS AUTONOMOUS OPERATIONS CENTER - Final Report

Date: 2026-12-21
Status: implemented and verified in the working tree (uncommitted; no staging,
commit, push, reset, or user-config change was performed; Mission 08-12
uncommitted work preserved)

## 1. Mission objective and result

OJ-MISSION-13 asked for a real, local operational coordination layer above the
existing Mission 11 (verified tasks), Mission 12 (personal context / project
intelligence) and Mission 16 (memory trust and lifecycle) systems: a unified
Operations Center, deterministic project monitoring and blocker detection, an
Approval Center that delegates to Mission 11, unexecuted draft task
preparation, a deterministic daily briefing, opt-in scheduling over the
existing scheduler, a CLI surface, tests and a real end-to-end demonstration.

Implemented result:

- A new additive `openjarvis.ops` package provides:
  - deterministic project monitoring and blocker/risk/warning classification
    (`ops/monitor.py`);
  - the `OperationsCenter` orchestration layer (`ops/service.py`) for
    overview/status, project views, blockers, Approval Center views,
    approve/reject delegation, draft preparation, recommendations, daily
    briefing and schedule control;
  - the deterministic briefing builder (`ops/briefing.py`);
  - the opt-in schedule manager and the local scheduled-briefing handler
    (`ops/schedule.py`).
- A new `jarvis ops` CLI group (`cli/ops_cmd.py`) exposes `status`/`overview`,
  `projects`, `project`, `blockers`, `approvals`, `approve`, `reject`,
  `prepare`, `recommendations`, `briefing`, and `schedule
  status|enable|disable|run`, with human-readable and `--json` output.
- Integrated with the existing stack, not a parallel system:
  - context records and project views come from the existing Mission 12
    `ContextEngine` / Mission 16 fact store (`memory_facts.jsonl`,
    `projects.json`);
  - tasks, plans, approval state and receipts come from the existing Mission 11
    `TaskService` / `TaskStore` (`tasks.db`);
  - approvals are read from and delegated to the existing Mission 11
    `TaskService.approve` only;
  - drafts are created by the existing `TaskService.plan(..., context=...)`;
  - scheduling stores rows in the existing `scheduler.db` (no second database)
    and a minimal additive branch in `TaskScheduler._execute_task` runs due
    `ops_daily_briefing` rows through the deterministic local handler without
    calling a language model;
  - no `config.toml` edit, no Windows Startup change, no Mission 10 / voice
    change, no paid or cloud dependency.
- Verification:
  - new Mission 13 suite `tests/ops`: **49 passed, 1 warning in 15.88 s**
    (7 test modules plus `conftest.py` / `_helpers.py`);
  - Mission 11/12/16 + scheduler regressions: **811 passed, 11 skipped,
    2 warnings in 59.97 s**;
  - security, CLI, observability, intelligence, agents, orchestration, core,
    sessions, integration: **4496 passed, 67 skipped, 7 deselected, 2 failed,
    131 warnings in 403.64 s**; the only 2 failures are pre-existing and
    unrelated (section 14);
  - real isolated-CLI E2E: **36 real `jarvis.exe` subprocess commands**,
    **34 exit 0** and **2 expected exit 1** (the deliberate failing-task
    evidence run and the deliberate duplicate-schedule rejection); all
    assertions passed;
  - deterministic performance measured on an isolated 10-project / 210-record /
    30-task dataset (`ops.overview` mean 679.372 ms, `ops.briefing` mean
    683.778 ms, no model calls).

## 2. Architecture and integration map

```
                    +-------------------------------------------+
                    |              jarvis ops CLI               |
                    |   cli/ops_cmd.py (status, projects,      |
                    |   blockers, approvals, approve/reject,   |
                    |   prepare, recommendations, briefing,    |
                    |   schedule status|enable|disable|run)    |
                    +---------------------+---------------------+
                                          |
                                          v
+-----------------------------------------------------------------------+
|                       openjarvis.ops.OperationsCenter                |
|  ops/service.py                                                       |
|  overview/status | projects | blockers | approvals | approve/reject  |
|  prepare_draft | recommendations | briefing | schedule_*              |
+--------------+--------------------+--------------------+--------------+
               |                    |                    |
               v                    v                    v
   +----------------------+ +------------------+ +-----------------------+
   | ops/monitor.py       | | ops/briefing.py  | | ops/schedule.py       |
   | deterministic        | | deterministic    | | OpsScheduleManager    |
   | BlockerFinding rules | | labelled daily   | | + execute_scheduled_  |
   | project status       | | briefing builder | |   briefing handler    |
   | verified progress    | | (no LLM)         | | (no LLM, local only)  |
   | deadlines / unknowns | |                  | |                       |
   +----------+-----------+ +--------+---------+ +-----------+-----------+
              |                      |                       |
              v                      v                       v
   +----------------------+  +------------------+   +----------------------+
   | Mission 12 Context   |  | Mission 11       |   | Existing scheduler   |
   | Engine + Mission 16  |  | TaskService /    |   | TaskScheduler /      |
   | fact/project stores  |  | TaskStore +      |   | SchedulerStore       |
   | (facts.jsonl,        |  | Confirmation-    |   | (scheduler.db; rows  |
   |  projects.json)      |  | Broker, receipts |   | metadata.kind ==     |
   |                      |  | (tasks.db)       |   | "ops_daily_briefing")|
   +----------------------+  +------------------+   +----------------------+
```

Integration points (all existing code, minimal additive edits):

- `src/openjarvis/cli/__init__.py`: registers `ops` (one import line and one
  `cli.add_command(ops, "ops")` line; the other diff lines in this file belong
  to earlier uncommitted Missions 08-12).
- `src/openjarvis/scheduler/scheduler.py`: inside `TaskScheduler._execute_task`
  an additive `is_ops_briefing` branch (metadata `kind ==
  "ops_daily_briefing"`) lazily imports and calls
  `openjarvis.ops.schedule.execute_scheduled_briefing(task.metadata or {})`,
  marks the run successful and writes the normal run log. It is checked before
  the `self._system` branch, so due ops briefings never call `system.ask` or
  any language model. (Other diff lines in this file - reminder handling and
  `set_system` - are from earlier uncommitted missions, not Mission 13.)

No existing store schema was changed; no second database or config file was
introduced.

## 3. Reused and new components

New components:

| Component | Path | Lines | Role |
| --- | --- | ---: | --- |
| `openjarvis.ops` package | `src/openjarvis/ops/__init__.py` | 52 | Public exports |
| Deterministic monitoring | `src/openjarvis/ops/monitor.py` | 1123 | Blocker/risk/warning rules, severity, evidence, project status classification, verified progress, explicit deadlines, unknowns |
| Operations Center service | `src/openjarvis/ops/service.py` | 1088 | Overview, projects, blockers, Approval Center, approve/reject delegation, draft preparation, recommendations, briefing, schedule control |
| Daily briefing builder | `src/openjarvis/ops/briefing.py` | 186 | Deterministic, labelled briefing (facts vs recommendations vs risks vs unknowns) |
| Opt-in schedule manager | `src/openjarvis/ops/schedule.py` | 333 | Explicit enable/disable/status/run, cron/timezone validation via existing scheduler deps, duplicate protection, bounded run logs, local scheduled-briefing handler |
| `jarvis ops` CLI | `src/openjarvis/cli/ops_cmd.py` | 826 | Human and JSON commands; `--db`, `--scheduler-db`, `--project` where applicable |
| Mission 13 tests | `tests/ops/*` | 1936 total incl. helpers | 49 tests across 7 modules + `conftest.py` / `_helpers.py` |

Reused components (unchanged contracts):

- Mission 12 `ContextEngine`, `ProjectView`, project store and Mission 16 fact
  store (provenance, trust, authority, quarantine, conflicts, supersession,
  staleness, retention `ttl_days=0.0` preserved).
- Mission 11 `TaskService` / `TaskStore` / `ConfirmationBroker` / receipts:
  task bundles, action bindings, approval state, verification, execution.
- Existing `scheduler.db` schema (`SchedulerStore`, `ScheduledTask`,
  `TaskScheduler`) and cron/timezone dependencies.
- Existing CLI conventions (`click`, `--json`, exit codes) and observability
  behaviour.

## 4. Changed files

New files (untracked, additive):

- `src/openjarvis/ops/__init__.py`
- `src/openjarvis/ops/monitor.py`
- `src/openjarvis/ops/service.py`
- `src/openjarvis/ops/briefing.py`
- `src/openjarvis/ops/schedule.py`
- `src/openjarvis/cli/ops_cmd.py`
- `tests/ops/__init__.py`
- `tests/ops/conftest.py`
- `tests/ops/_helpers.py`
- `tests/ops/test_monitor.py` (13 tests)
- `tests/ops/test_ops_center.py` (6 tests)
- `tests/ops/test_approvals.py` (6 tests)
- `tests/ops/test_draft_prep.py` (4 tests)
- `tests/ops/test_briefing.py` (4 tests)
- `tests/ops/test_schedule.py` (9 tests)
- `tests/ops/test_cli.py` (7 tests)
- `docs/architecture/OJ_MISSION_13_FINAL_REPORT.md` (this report)

Modified existing files (Mission 13-only changes):

- `src/openjarvis/cli/__init__.py`: added `from openjarvis.cli.ops_cmd import
  ops` and `cli.add_command(ops, "ops")`.
- `src/openjarvis/scheduler/scheduler.py`: additive `is_ops_briefing` branch
  in `_execute_task` (lazy local handler call, no LLM).
  `git diff --stat` for this file shows 58 insertions / 3 deletions only
  because it also contains earlier uncommitted reminder/`set_system` work from
  prior missions; the Mission 13 delta is the `is_ops_briefing` block only.

No unrelated files, real user configuration (`C:\Users\i7\.openjarvis`), or
memory data were modified. Everything remains uncommitted and unstaged;
Missions 08-12 working-tree changes are intact.

## 5. Storage and data flow

Read path (default read-only for status/monitoring/briefing):

- Context facts: existing Mission 16 local fact store
  (`memory_facts.jsonl` under the configured OpenJarvis home) via
  `ContextEngine.from_config()` / injected engine.
- Projects: existing Mission 12 project store (`projects.json`).
- Tasks/approvals/receipts: existing Mission 11 `tasks.db` (default
  `<openjarvis home>/tasks.db`, or explicit `--db`).
- Scheduler state: existing `scheduler.db` (default
  `<openjarvis home>/scheduler.db`, or explicit `--scheduler-db`). Read-only
  status never creates the database if absent (`available: false`).

Write paths (explicit user actions only):

- `ops approve` / `ops reject` -> `TaskService.approve(...)` in the Mission 11
  `tasks.db` (records the decision in the existing task bundle; no execution).
- `ops prepare` -> `TaskService.plan(...)` in `tasks.db` (stores draft task,
  actions, plan context refs; never approves or runs).
- `ops schedule enable|disable` -> rows in existing `scheduler.db` with
  `metadata.kind = "ops_daily_briefing"` and `metadata` fields `local: true`,
  `no_llm: true`, `notifications: false`, `created_by:
  "explicit_user_enable"`, `timezone`, `project`. Duplicate enable is rejected
  unless `--replace`; disable marks rows `cancelled` (never deletes); the
  stored prompt is a fixed local instruction, and run logs store only a
  bounded summary payload (`<= _MAX_FINDINGS_FOR_LOG = 8` findings;
  status returns at most 20 run logs overall and 5 per schedule).
- `ops schedule run` -> computes a deterministic briefing in memory and
  returns it; it does not create a schedule, does not start background
  activity, and does not notify.
- No `config.toml` edit, no startup registration, no notification delivery.

Data flow: `OperationsCenter` builds Mission 12 `ProjectView`s, maps Mission
11 task bundles to lightweight `TaskIdentity` records, runs deterministic
`detect_project_blockers` over both, and derives project/overall status,
counts, recommendations, briefing sections and schedule status purely from
those inputs. Merged views are never persisted.

## 6. Monitoring and blocker detection

Deterministic rules run before any model and never call a model:

- Confirmed blockers (`confirmed_blocker`):
  - `pending_approval`: an action is in `APPROVAL_REQUIRED`/pending approval
    state (from the Mission 11 bundle/action approval state);
  - `failed_task`: task state `FAILED` or failed/blocked actions (includes
    the real action error evidence);
  - `blocker_record`: an active Mission 12 `blocker` record whose metadata
    does not mark it resolved/completed/done/cancelled/closed; resolution
    precedence: `meta.resolved is True` or `meta.status`/`meta.state` in the
    resolved set overrides the store-level `active` status (bug found and
    fixed during testing);
  - `unresolved_dependency`: declared dependency in a bad state, or a
    dependency on an action that is missing/not completed;
  - `overdue_work`: only when an explicit structured deadline
    (`due_at`/`deadline_at`) exists and is in the past; deadlines are never
    invented.
- Possible risks (`possible_risk`, inference, not confirmed failure):
  - `stale_task` / `stale_project_update` (age-based review hints from
    record/task timestamps or explicit stale metadata);
  - `stale_record`;
  - `missing_information` (explicit `meta.missing_information` on a record);
  - `unresolved_conflict` (Mission 12/Mission 16 recorded conflict state).
- Informational warnings (`warning`):
  - `incomplete_milestone`, orphaned/unregistered project hints, and other
    non-blocking observations.

Every `BlockerFinding` carries: stable id, classification, kind, severity
(`critical|high|medium|low|info`), project, task id/action id where relevant,
title, reason, recommended next step, evidence list, evidence source/ref,
and ISO-UTC `detected_at` timestamp. Sections stay separate: confirmed
blockers, possible risks, warnings; an absence of data is reported as
`Unknown`, never as confirmed failure and never as progress.

Project status priority (deterministic):

1. `Unknown` - no records and no tasks for the project;
2. `Blocked` - at least one core confirmed blocker (blocker record, failed
   task, pending approval, unresolved dependency, overdue work);
3. `Needs attention` - pending approvals / non-stale possible risks;
4. `Stale` - only stale risks present;
5. `Needs attention` - informational warnings present;
6. `Healthy` - evidence exists and none of the above.

Each project summary includes `status_reason`, rationale and evidence source;
overall status follows the same logic (e.g. `Blocked` when any project has a
confirmed blocker).

Verified progress is derived only from Mission 11 completed tasks with
verified receipts (`verification_status == "verified"`); no progress is
claimed from drafts, pending actions or inference.

## 7. Approval Center

`OperationsCenter.approvals()` is a read-only projection over real Mission 11
task bundles (`tasks.db`). For each proposed action it exposes:

- proposed action description, tool and exact arguments, action id and
  binding;
- task id / goal / project / task state and approval state
  (`pending|approved|rejected`);
- risk level and risk reason from Mission 11's risk classification;
- reason approval is required;
- evidence entries (task, action binding, plan context refs);
- flags `auto_approved: false`, `auto_executed: false`;
- top-level `auto_approve_enabled: false`, `auto_execute_enabled: false`.

Grouping: `pending`, `approved`, `rejected` with exact counts. `approve` and
`reject` delegate exclusively to `TaskService.approve(task_id, action_id=...,
approved=..., reason=..., approver=...)` - the existing Mission 11
confirmation mechanism. They record the decision only and return
`execution: "NOT_EXECUTED"`, `auto_executed: false`, `requires_user_authorization:
true`, plus the task state; no execution runtime is invoked. A rejection
transitions the task to `FAILED` per existing Mission 11 semantics; an
approval transitions to `APPROVED` and still requires an explicit
`jarvis task run` to execute. Error paths (unknown task, already-decided
action) exit non-zero.

## 8. Task preparation (draft proposals)

`OperationsCenter.prepare_draft(goal, project=..., plan_data=..., rationale=...,
source_recommendation=...)` / `jarvis ops prepare`:

- delegates planning to the existing `TaskService.plan(..., context=
  self.context_engine)` so Mission 12 context retrieval, provenance/authority
  filtering and Mission 11 action binding/risk classification are reused;
- returns a draft result containing: `task_id`, `prepared: true`, `draft:
  true`, state (`APPROVAL_REQUIRED` for risky actions; low-risk Mission 11
  plans keep the existing Mission 11 `APPROVED` contract), `execution:
  "NOT_EXECUTED"`, `auto_executed: false`, `auto_approved: false`,
  `requires_user_authorization: true`, `llm_used: false`, `project`,
  `rationale`, `source_recommendation`, `context_refs` / `context_evidence`
  (ids, categories, provenance, project - not raw record text), `dependencies`
  (declared action `depends_on` links with `declared_in_plan: true`), `risks`
  per action and `highest_risk`, and pending approval details for
  approval-required actions;
- never approves, never executes, never resumes anything; a draft file target
  does not exist until the user explicitly approves and runs it through
  Mission 11.

Input validation: empty goal and malformed `--plan` JSON exit non-zero without
creating tasks.

## 9. Daily briefing

`OperationsCenter.briefing(project=...)` / `jarvis ops briefing` is fully
deterministic (`deterministic: true`, `llm_used: false`, `read_only: true`)
built from the same real monitoring data. Sections:

- `summary`: generated_at, overall status + reason, counts;
- `verified_progress` (labelled `verified_fact`): only verified Mission 11
  completion records with progress statement, verified action/receipt counts,
  source and timestamp; empty list when nothing verified (`[]`, displayed as
  `- none recorded`);
- `active_projects` (`verified_fact`): registered/known projects with status,
  status reason, task counts, pending approvals, verified progress count, last
  activity;
- `pending_approvals` (`verified_fact`, `approval_state=pending`): task,
  proposed action, exact arguments, risk, reason approval required, binding,
  evidence;
- `confirmed_blockers` (`verified_fact`): blockers with project/task ref,
  reason, evidence source, timestamp, severity, recommended next step;
- `possible_risks` (inference, `classification: "inference"` where
  applicable) and `warnings`;
- `deadlines`: only explicit structured `due_at`/`deadline_at` values, with
  overdue flag; no inferred deadlines;
- `recommended_next_actions` (`classification: "recommendation"`): each has
  title, rationale, evidence list, `auto_executed: false`, `llm_used: false`;
- `unknowns`: missing/unverified items (`classification: "unknown"`), listed
  rather than filled by inference;
- `project_filter` when scoped.

Human output prints labelled headers including `VERIFIED PROGRESS
(verified_fact)`, `PENDING APPROVALS`, `CONFIRMED BLOCKERS (verified_fact)`,
`RECOMMENDED NEXT ACTIONS`, `UNKNOWNS (not filled in by inference)` and
`Deterministic/local: True (llm_used=False)`.

## 10. Opt-in scheduling

`OpsScheduleManager` (`ops/schedule.py`) and `jarvis ops schedule ...`:

- Disabled by default; `status` reports `enabled: false`, `active: false`,
  `available: false` before any schedule exists and never creates
  `scheduler.db`.
- `enable` is the only opt-in action: validates the cron expression and IANA
  timezone (via existing `croniter`/`zoneinfo` dependencies), uses the existing
  `scheduler.db` row schema with `metadata.kind = "ops_daily_briefing"`, local
  handler (`local_handler: true`), `no_llm: true`, notifications disabled,
  default cron `0 8 * * *`, UTC default timezone; optional project scope.
- Duplicate protection: enabling again while an active ops schedule exists
  raises/exits non-zero with the exact message `an ops daily briefing schedule
  already exists (<id>); use --replace to explicitly replace it`; `--replace`
  cancels the old row and creates a new one (verified across manager
  instances/restarts).
- `disable` cancels active schedule rows (`status: "cancelled"`) rather than
  deleting them; status then reports `enabled: false`, `active_count: 0`,
  `cancelled_count: 1`.
- `run` executes the deterministic briefing immediately and returns it with
  schedule status; no LLM, no notifications.
- Restart safety: a new manager instance reads the same persisted schedule,
  next_run, timezone and project from `scheduler.db`.
- Scheduler handler: `TaskScheduler._execute_task` routes due
  `ops_daily_briefing` tasks to `execute_scheduled_briefing(metadata)` (local,
  no system/LLM call); the run log stores a bounded summary payload
  (`kind: "daily_briefing_run"`, `llm_used: false`, `overall_status`, counts,
  `project_filter`, `full_briefing_command: "jarvis ops briefing"`), never the
  full briefing or record text. Status bounds run logs (`<= 20` overall,
  `<= 5` per schedule).
- No background polling daemon is started by any ops command; no Windows
  Startup entry; no notifications are emitted unless separately configured by
  the user (none are added here).

## 11. CLI

Registered as `jarvis ops` in `src/openjarvis/cli/__init__.py`. Commands:

| Command | Purpose |
| --- | --- |
| `jarvis ops status` / `jarvis ops overview` | Deterministic Operations Center snapshot (projects, overall status, counts, pending approvals, blockers/risks/warnings, verified progress, deadlines, unknowns, recommendations, scheduler status); alias commands produce identical data |
| `jarvis ops projects` | Project list with status and counts |
| `jarvis ops project <slug>` | One project's detail: records summary, tasks, blockers/risks/warnings, verified progress, deadlines, recommendations |
| `jarvis ops blockers [--project]` | Confirmed blockers, possible risks, warnings with counts and evidence |
| `jarvis ops approvals [--project]` | Read-only Approval Center grouped pending/approved/rejected |
| `jarvis ops approve <task_id> --action <action_id> [--reason] [--approver]` | Delegates to Mission 11 `TaskService.approve`; returns `NOT_EXECUTED`, no execution |
| `jarvis ops reject <task_id> --action <action_id> [--reason] [--approver]` | Delegates rejection to Mission 11; returns `NOT_EXECUTED` |
| `jarvis ops prepare <goal> [--project] [--plan file.json] [--rationale] [--source-recommendation]` | Prepares an unexecuted draft via Mission 11 planning + Mission 12 context |
| `jarvis ops recommendations [--project] [--max-items]` | Deterministic recommended next actions with rationale/evidence, `auto_executed: false` |
| `jarvis ops briefing [--project]` | Deterministic labelled daily briefing |
| `jarvis ops schedule status` | Schedule status (`enabled`, active/cancelled counts, schedules, bounded run logs, controls) |
| `jarvis ops schedule enable [--cron] [--timezone] [--project] [--replace]` | Explicit opt-in schedule creation in `scheduler.db` |
| `jarvis ops schedule disable` | Cancels active ops schedules |
| `jarvis ops schedule run [--project]` | Runs the deterministic briefing now |

Global options on ops commands: `--json`, `--db <tasks.db>`,
`--scheduler-db <scheduler.db>`; `--project` where applicable. Help confirms
no auto-approve/auto-execute verbs. Errors (unknown task, invalid cron/timezone,
malformed plan, duplicate schedule) exit non-zero with clear messages.

## 12. Security, trust and model/runtime policy

- Read-only monitoring by default: `ops status`, `projects`, `project`,
  `blockers`, `approvals`, `recommendations`, `briefing`, `schedule status`
  create nothing, execute nothing and do not open/create `scheduler.db` when
  absent.
- No auto-approval, no auto-execution, no automatic bypass, escalation,
  recovery, retry or resumption: approve/reject only record Mission 11
  decisions; prepared drafts stay unexecuted; rejected tasks are not retried;
  the E2E confirmed a file target stayed absent after `ops approve` and only
  appeared after an explicit `jarvis task run --allow-dir`.
- Mission 16 provenance/trust/quarantine/retention preserved: ops reads
  context through the existing engine/project views, adds no bypass of
  provenance or authority filtering, and changes nothing in the fact store.
  Retention (`ttl_days=0.0`, disabled auto-expiry) is untouched.
- No unauthorized filesystem access: ops code only reads the existing stores
  and writes only through explicit user actions to the existing task/scheduler
  stores; it never writes to arbitrary paths (execution still requires the
  existing Mission 11 `--allow-dir` authorization at `task run`).
- No silent configuration changes: `config.toml` is never read or written by
  the schedule manager; E2E asserted no `config.toml` was created in the
  isolated home before/after schedule enable/disable.
- No paid/cloud services, no network calls.
- Sensitive data: briefings/status expose IDs, reasons, evidence refs, exact
  proposed action arguments (required for approval), but not raw context record
  bodies beyond bounded titles/reasons; scheduler run logs store only bounded
  summaries; `context_refs` in drafts contain ids/categories/provenance, not
  record text.
- Model/runtime policy unchanged: no LLM calls anywhere in ops (deterministic
  flags `llm_used: false`); Qwen 4B default, 2B fast lane disabled default, 9B
  explicit-only, no auto 9B escalation/preload; existing CPU/GPU/RAM/VRAM
  scheduling/offload/residency/swaps/routing/streaming untouched. No
  performance-behaviour change to existing paths was made; the only existing
  code touched is a new scheduler branch for a new metadata kind plus CLI
  registration, both inert for existing task kinds/configurations.

## 13. Performance measurements

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\oj_m13_perf.py`; result:
`C:\Users\i7\AppData\Local\Temp\opencode\oj-m13-perf-1797832898\perf_result.json`.
Isolated temp home/dbs, no LLM, Python 3.12.10, Windows.

Dataset: 10 projects (`proj0`..`proj9`), 210 context records (21 per project
across 9 categories, mixed resolved blockers / open milestones /
missing-information metadata), 30 Mission 11 tasks (10 completed verified via
calculator, 10 pending high-risk `file_write` approvals, 10 genuinely failed
`file_read` tasks on missing files). Resulting overview counts: projects 10,
all `Blocked` 10, tasks 30, verified_progress 10, pending_approvals 10,
confirmed_blockers 40, possible_risks 10, warnings 20, recommendations 25,
deadlines 0, unknowns 10; briefing counts matched (verified_progress 10,
pending_approvals 10, confirmed_blockers 40, possible_risks 10, warnings 20,
recommended_next_actions 25, unknowns 10). Serialized JSON: overview 164,341
bytes, briefing 126,149 bytes. `deterministic: true`, `llm_used: false`.

Service calls (3 warmup iterations, then 30 timed iterations each, ms):

| Method | Mean | Median | p95 | Min | Max | Stdev |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `overview()` | 679.372 | 659.940 | 789.854 | 595.228 | 857.614 | 63.204 |
| `briefing()` | 683.778 | 670.962 | 805.516 | 584.855 | 857.711 | 62.974 |
| `blockers()` | 352.194 | 354.119 | 404.734 | 289.512 | 428.391 | 33.445 |
| `approvals()` | 237.778 | 232.029 | 294.293 | 197.122 | 296.691 | 24.965 |

Peak memory (`tracemalloc`, single call):
- `overview()`: peak 1344.8 KB, retained current 306.0 KB.
- `briefing()`: peak 1345.0 KB, retained current 252.4 KB.

Cold CLI (fresh `jarvis.exe --quiet` subprocess, 3 runs each, includes
interpreter/CLI startup):

| Command | Runs (ms) | Mean (ms) | Min (ms) | Max (ms) |
| --- | --- | ---: | ---: | ---: |
| `jarvis ops status --json` | 5784.7, 4767.7, 5639.2 | 5397.2 | 4767.7 | 5784.7 |
| `jarvis ops briefing --json` | 5030.8, 5214.2, 4671.0 | 4972.0 | 4671.0 | 5214.2 |

No model calls occurred during any measurement; no existing runtime routing,
offload or memory configuration was changed. Numbers are from one Windows
machine and one synthetic dataset, not a cross-platform guarantee.

## 14. Automated test results

Environment for all runs: `PYTHONPATH` pointing at the repository root and
`src`, `PYTHONDONTWRITEBYTECODE=1`, `HF_HUB_OFFLINE=1`, Windows 11, Python
3.12.10, `.venv\Scripts\python.exe -m pytest ... -q --no-header -p
no:cacheprovider --tb=short`.

| Suite | Result |
| --- | --- |
| `tests/ops` (new Mission 13 suite, 7 test modules + `conftest.py` / `_helpers.py`) | **49 passed, 1 warning** in 15.88 s |
| `tests/tasks tests/context tests/scheduler tests/memory` | **811 passed, 11 skipped, 2 warnings** in 59.97 s |
| `tests/security tests/cli tests/observability tests/intelligence tests/agents tests/orchestration tests/core tests/sessions tests/integration` | **4496 passed, 67 skipped, 7 deselected, 2 failed, 131 warnings** in 403.64 s |

`tests/ops` per-module counts: `test_monitor.py` 13, `test_ops_center.py` 6,
`test_approvals.py` 6, `test_draft_prep.py` 4, `test_briefing.py` 4,
`test_schedule.py` 9, `test_cli.py` 7 (total 49).

Coverage of the Mission 13 suite:

- Operations Center: empty stores (Unknown, no scheduler.db/config created),
  multi-project data, tasks (pending/approved/rejected/completed/failed),
  completed verified progress, unknown/stale states, provenance fields;
- monitoring: healthy/blocked/risk/missing-info/stale classification, resolved
  blocker precedence, no false blockers without evidence, no invented
  deadlines/dependencies, evidence/source/timestamp/severity/next-step fields;
- Approval Center: pending/approved/rejected views, exact arguments/binding/
  risk/reason/evidence, Mission 11 `TaskService` integration, approve/reject
  never execute, error exits;
- draft preparation: Mission 12 context refs, rationale, declared dependencies,
  risks, pending approvals, low-risk draft unexecuted, no auto execution,
  validation errors;
- briefing: verified progress, pending approvals, confirmed blockers, explicit
  deadlines, fact vs inference vs recommendation vs unknown labels, rationale
  and evidence on every recommendation, project filter, no fabrication,
  deterministic no-LLM;
- scheduling: disabled default and no DB creation, explicit enable persisted in
  existing `scheduler.db` metadata, restart safety, timezone/cron validation,
  duplicate protection and `--replace`, bounded run logs, `cron`/timezone
  handling, local scheduled handler never calls system/LLM, `run_now`
  deterministic without creating a schedule;
- CLI: command help and registration, truthful empty status/schedule status,
  full real-record workflow (remember -> task plan -> status/projects/project/
  blockers/approvals -> human/JSON briefing -> recommendations -> prepare draft
  -> approve -> run -> reject), schedule enable/duplicate/replace/status/run/
  disable, validation errors.

Pre-existing, unrelated failures (not in Mission 13 code; left untouched to
avoid unrelated changes to prior missions' uncommitted work):

1. `tests/cli/test_chat_cmd.py::TestVoiceInput::test_tts_backend_is_cached_for_the_chat_session`
   - expects `backend.health()` to be called once, but existing speech
   discovery prefers a callable `candidate.available` probe; a `MagicMock`
   exposes a truthy callable `available`, so `health()` is never invoked. Not
   touched by Mission 13.
2. `tests/observability/test_runtime_status.py::test_untrusted_fields_are_not_executed_or_followed`
   - `read_component_status` returns `available=False` with
   `reason='string_too_long'` for the injected long detector reason; existing
   runtime-status validation unrelated to ops.

## 15. Real end-to-end acceptance demonstration

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\oj_m13_e2e.py` (a
temporary validation harness, not part of the repository). Latest run base:
`C:\Users\i7\AppData\Local\Temp\opencode\oj-m13-e2e-1797832696`; full
transcript `...\transcript.txt` (8,537 lines, 321,031 bytes) and
`...\summary.json`. Each step is a real `jarvis.exe --quiet` subprocess with a
fresh isolated `OPENJARVIS_HOME`/`HOME`/`USERPROFILE` under the temp base and
explicit `--db`/`--scheduler-db`/`--allow-dir`; the real user
`C:\Users\i7\.openjarvis` was never touched, and no `config.toml` was created
in the isolated home. Result: all assertions passed; **36 real CLI commands,
34 exited 0, 2 exited 1 by design** (the failed-task evidence run and the
duplicate-schedule rejection).

What was executed and observed (exact commands/outputs/exits are in
`transcript.txt`):

1. Real Mission 12/Mission 16 context records created via `jarvis context
   remember --json` (all exit 0): alpha goal `Ship alpha release`, alpha
   blocker `Waiting on legal review for alpha`, alpha project record with
   `missing_information=release owner is unknown`, beta blocker `Blocked on
   vendor contract`, alpha milestone `Ship alpha v1 milestone` with explicit
   `due_at=2027-01-15T00:00:00Z`.
2. Real Mission 11 pending approval task `alpha-approval` planned with
   `--context` and a high-risk `file_write` plan (`state=APPROVAL_REQUIRED`,
   file absent).
3. Real failed task `alpha-failed` (`file_read` of a missing file) planned and
   run; exit 1 (expected) produced genuine `FAILED` evidence with the file
   path in the action error.
4. `jarvis ops status --json` (exit 0) reported `deterministic: true`,
   `llm_used: false`, `read_only: true`, overall `Blocked`, both projects
   `Blocked`, counts pending_approvals 1, verified_progress 0,
   confirmed_blockers 4, possible_risks 1, warnings 2, unknowns 3, tasks_total
   3, deadlines 1; confirmed blocker kinds `['blocker_record', 'failed_task',
   'pending_approval']`, risk kinds `['missing_information']`, warning kinds
   `['incomplete_milestone']`; scheduler `enabled: false`, `available: false`,
   and `scheduler.db` did not exist.
5. `ops projects`, `ops project alpha`, `ops blockers` (exit 0): real project
   detail with recommendations all `auto_executed: false`, explicit deadline
   listed, blocker counts matching list lengths.
6. `ops approvals --json` (exit 0): counts `{pending: 1, approved: 0,
   rejected: 0, total: 1}`; pending item task `alpha-approval`, action `a1`,
   exact arguments `{"path": "<allowed>\\alpha-release-notes.txt", "content":
   "alpha release notes"}`, high risk with reason `state-changing,
   external-effect or unclassified tool requires explicit approval`, action
   binding matching the planned binding, evidence, `auto_approved: false`,
   `auto_executed: false`. Human `ops approvals` output showed `PENDING (1)`,
   exact arguments, binding and evidence.
7. `ops briefing --json` and human (exit 0): `deterministic: true`, `llm_used:
   false`, `read_only: true`; overall `Blocked`; `verified_progress: []`;
   1 pending approval; confirmed blocker kinds include
   `pending_approval`/`failed_task`/`blocker_record`; possible risk
   `missing_information`; explicit deadline `Ship alpha v1 milestone` listed;
   recommendations all `classification: "recommendation"` with non-empty
   rationale and evidence and `auto_executed: false`; unknowns listed. Human
   briefing printed the labelled sections (`VERIFIED PROGRESS
   (verified_fact)`, `PENDING APPROVALS`, `CONFIRMED BLOCKERS
   (verified_fact)`, `RECOMMENDED NEXT ACTIONS`, `UNKNOWNS (not filled in by
   inference)`).
8. `ops recommendations --project alpha --json` (exit 0): deterministic
   recommendations with `llm_used: false`, `auto_executed: false`.
9. `ops prepare "Prepare alpha release checklist" --project alpha --plan ...
   --rationale ... --source-recommendation <rec>` (exit 0): draft
   `task_aa8a0cf2d5af4c15816015ba5ee2c586`, `state=APPROVAL_REQUIRED`,
   `execution="NOT_EXECUTED"`, `auto_executed: false`, `auto_approved:
   false`, `requires_user_authorization: true`, `llm_used: false`, 4 context
   refs including the alpha goal id, declared dependency
   `write -> [sum]` (`declared_in_plan: true`), risks per action,
   `highest_risk: "high"`, pending approval for action `write` with exact
   arguments, and the target file did **not** exist. A second low-risk
   `ops prepare "calculate 3+4"` produced draft
   `task_86f76bc50a9d4182ab78d2bf86e3749d`, unexecuted (`state=APPROVED`,
   Mission 11's low-risk contract; no approval required).
10. After draft preparation `ops approvals` showed `pending: 2` (the two
    high-risk actions).
11. `ops approve task_aa8a0cf2d5af4c15816015ba5ee2c586 --action write --reason
    "E2E explicit approval" --json` (exit 0): `decision: "approved"`,
    `execution: "NOT_EXECUTED"`, `auto_executed: false`, task state
    `APPROVED`, receipts empty, target file still absent. `ops status` showed
    `approval_counts {approved: 1, pending: 1, rejected: 0, total: 2}`.
12. Explicit `jarvis task run task_aa8a0cf2d5af4c15816015ba5ee2c586
    --allow-dir <allowed> --json` (exit 0): `state: "COMPLETED"`, target file
    created with content `alpha checklist body`.
13. `ops reject alpha-approval --action a1 --reason "not needed in E2E"
    --json` (exit 0): `decision: "rejected"`, `execution: "NOT_EXECUTED"`,
    `auto_executed: false`, task state `FAILED`, `alpha-release-notes.txt`
    still absent.
14. Final `ops status --json` (exit 0): overall `Blocked`; approval_counts
    `{approved: 1, pending: 0, rejected: 1, total: 2}`; verified_progress 1
    with task `task_aa8a0cf2d5af4c15816015ba5ee2c586`, project alpha,
    `classification: "verified_fact"`, `verification_status: "verified"`,
    `verified_actions: 2`, progress statement `Verified completion of task
    'task_aa8a0cf2d5af4c15816015ba5ee2c586' (2 verified action(s), 2 verified
    receipt(s)).`; pending_approval_tasks `[]`. Final `ops briefing --json`:
    verified progress includes the completed draft, pending approvals `[]`,
    summary counts verified_progress 1.
15. Scheduling:
    - `ops schedule status --json` (exit 0): `enabled: false`, `active:
      false`, `available: false`, schedules `[]`, and `scheduler.db` absent.
    - `ops schedule enable --cron "0 8 * * *" --timezone Europe/Berlin
      --project alpha --json` (exit 0): `created: true`, `enabled: true`,
      schedule id `36914b8ce91b4f47`, `next_run:
      "2026-12-21T07:00:00+00:00"`, project alpha, status active;
      `scheduler.db` created; isolated `config.toml` still absent.
    - Duplicate `ops schedule enable --cron "0 9 * * *" --timezone UTC`
      (exit 1, expected): `Error: an ops daily briefing schedule already exists
      (36914b8ce91b4f47); use --replace to explicitly replace it`.
    - `ops schedule status --json` (exit 0): `enabled: true`, `active_count:
      1`, same schedule id, `local_handler: true`.
    - `ops schedule run --project alpha --json` (exit 0): `kind:
      "daily_briefing"` (deterministic schedule-run variant),
      `deterministic: true`, `llm_used: false`, real data (alpha Blocked,
      counts verified_progress 1, pending 0, approved 1/rejected 1/2 total,
      confirmed blockers/risks, schedule `enabled: true`).
    - `ops schedule disable --json` (exit 0): `disabled: true`,
      `cancelled_ids: ["36914b8ce91b4f47"]`; final `ops schedule status
      --json`: `enabled: false`, `active_count: 0`, `cancelled_count: 1`,
      schedule status `cancelled`, `next_run: null`; `config.toml` still
      absent.

Every value in the final status/briefing reflects the actual workflow state
changes: the pending approval disappeared after explicit decision, verified
progress appeared only after explicit `task run`, and no draft file was ever
created by ops itself.

## 16. Limitations

- Monitoring, blocker rules, recommendations and briefings are deterministic
  rule-based projections over stored Mission 11/12/16 data. They do not infer
  external facts, deadlines or dependencies that are not recorded; free-form
  statements without structured metadata (for example `due_at`,
  `depends_on`, `missing_information`) are not turned into deadlines,
  dependencies or risks.
- Staleness uses age thresholds / explicit metadata and is a review hint, not
  a truth verdict; it never mutates or expires records. Retention remains owned
  by Mission 16 (`ttl_days=0.0` untouched).
- Blocker resolution relies on explicit record/task state (`meta.status/
  state/resolved`, task state, approval state); a blocker resolved only in
  prose will still be reported until the record is updated.
- Draft preparation requires the caller to supply goal and (optionally) a
  plan JSON; ops does not synthesize executable action plans with a model in
  this mission. Recommendations are advisory and never auto-create or
  auto-execute drafts.
- Low-risk Mission 11 plans prepared through `ops prepare` are stored in
  Mission 11's existing `APPROVED` state (no approval required) but are still
  unexecuted until an explicit `jarvis task run`; this is the existing
  Mission 11 contract, not auto-execution by ops.
- Scheduling adds no new daemon or notifier: due tasks are run by the existing
  scheduler when a user runs the scheduler with a system attached; `ops
  schedule run` is the explicit on-demand path. There is no Windows Startup
  registration and no notification delivery.
- For projects containing a confirmed blocker (as in the E2E alpha/beta
  projects), overall status stays `Blocked` even after all approvals are
  resolved, because recorded blocker/failed-task evidence remains. This is
  intentional (no false "Healthy") and resolves only when the underlying
  evidence is updated/resolved.
- Performance numbers come from one Windows machine and one synthetic
  10-project dataset; they are not a cross-platform or worst-case guarantee.
  The dominant cost of `overview()`/`briefing()` is reading existing Mission
  12 project views and Mission 11 task bundles; no caching was added.
- The two pre-existing unrelated test failures noted in section 14 remain
  unfixed by design. Mission 10 physical microphone/speaker/login acceptance
  remains unperformed and outside Mission 13 scope.

## 17. Remaining work, rollback and preservation of user changes

Remaining work (optional future increments, not required for this mission):

- Optional richer draft planning assistance (e.g. user-invoked planning that
  turns a recommendation into a proposed action plan) while preserving the
  no-auto-execution rule.
- Optional UI surfacing of the same deterministic overview/briefing payloads
  (the JSON contracts are ready).
- Optional explicit notification configuration for scheduled briefings (left
  disabled by default with no implementation added here).
- Adding a dedicated test for scheduler restart across concurrent processes
  beyond the current new-manager-instance test.

Rollback:

- All Mission 13 code is additive: new `src/openjarvis/ops/` package, new
  `src/openjarvis/cli/ops_cmd.py`, new `tests/ops/`, plus two-line CLI
  registration (`from openjarvis.cli.ops_cmd import ops`,
  `cli.add_command(ops, "ops")`) and the additive `is_ops_briefing` block in
  `TaskScheduler._execute_task`.
- To roll back Mission 13 without touching Missions 08-12: remove the new
  `ops/` package, `ops_cmd.py`, `tests/ops/`, and this report, and revert only
  the two Mission 13 lines in `src/openjarvis/cli/__init__.py` and the
  `is_ops_briefing` block in `src/openjarvis/scheduler/scheduler.py`
  (preserving the earlier reminder/`set_system` changes in that file).
- Data rollback: Mission 13 writes only Mission 11 task records (explicit
  approve/reject/prepare) and `ops_daily_briefing` rows in the existing
  `scheduler.db`. If desired, delete those task rows/schedules through existing
  Mission 11/scheduler tools or restore a backup of `tasks.db` /
  `scheduler.db`; no context/memory store format was changed. Removing the
  scheduler rows or disabling schedules leaves no background activity.
- No git reset/clean/checkout/restore, staging, commit or push was performed;
  Missions 08-12 uncommitted work is preserved in place.

Preservation confirmation:

- The real user directory `C:\Users\i7\.openjarvis` was never read for writes
  or modified; all tests/CLI runs used isolated temp `OPENJARVIS_HOME` +
  `HOME`/`USERPROFILE` and explicit `--db`/`--scheduler-db`.
- No repository configuration (`config.toml`), startup entry, voice/Mission 10
  setting, or model/runtime setting was changed.

## 18. Exact PowerShell validation commands

Run from the repository root
(`C:\Users\i7\AppData\Local\OpenJarvis\src`). Always use a fresh isolated
`OPENJARVIS_HOME` for CLI/store checks so the real user's `~/.openjarvis` is
never touched.

```powershell
# Shared test environment
$env:PYTHONPATH = 'C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:HF_HUB_OFFLINE = '1'

# 1. New Mission 13 suite (expect: 49 passed, 1 warning)
.venv\Scripts\python.exe -m pytest tests\ops -q --no-header -p no:cacheprovider --tb=short

# 2. Mission 11/12/16 + scheduler regressions (expect: 811 passed, 11 skipped)
.venv\Scripts\python.exe -m pytest tests\tasks tests\context tests\scheduler tests\memory -q --no-header -p no:cacheprovider --tb=short

# 3. Broader regressions (expect: 4496 passed, 67 skipped, 7 deselected;
#    2 pre-existing unrelated failures listed in section 14)
.venv\Scripts\python.exe -m pytest tests\security tests\cli tests\observability tests\intelligence tests\agents tests\orchestration tests\core tests\sessions tests\integration -q --no-header -p no:cacheprovider --tb=short

# 4. Re-run the real isolated-CLI E2E (expect exit 0; harness prints
#    "E2E ASSERTIONS PASSED" and writes a fresh transcript/summary)
$env:PYTHONPATH = 'C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src'
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\oj_m13_e2e.py

# 5. Re-run the deterministic performance harness (expect perf_result.json)
$env:PYTHONPATH = 'C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src'
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\oj_m13_perf.py

# 6. Isolated manual smoke flow (fresh temp home; never touches the real profile)
$root = Join-Path $env:TEMP ("oj-m13-smoke-" + [guid]::NewGuid().ToString("N"))
$home = Join-Path $root "home"; New-Item -ItemType Directory -Force -Path $home | Out-Null
$env:OPENJARVIS_HOME = $home; $env:HOME = $home; $env:USERPROFILE = $home
$db = Join-Path $root "tasks.db"; $sdb = Join-Path $root "scheduler.db"
.venv\Scripts\jarvis.exe --quiet ops status --json --db $db --scheduler-db $sdb
.venv\Scripts\jarvis.exe --quiet ops schedule status --json --db $db --scheduler-db $sdb   # enabled:false, no scheduler.db created
.venv\Scripts\jarvis.exe --quiet ops schedule enable --cron "0 8 * * *" --timezone Europe/Berlin --json --db $db --scheduler-db $sdb
.venv\Scripts\jarvis.exe --quiet ops schedule enable --cron "0 9 * * *" --timezone UTC --db $db --scheduler-db $sdb   # expect exit 1 (duplicate)
.venv\Scripts\jarvis.exe --quiet ops schedule run --json --db $db --scheduler-db $sdb
.venv\Scripts\jarvis.exe --quiet ops schedule disable --json --db $db --scheduler-db $sdb
Test-Path (Join-Path $home "config.toml")   # expect False
Remove-Item -Recurse -Force $root
```
