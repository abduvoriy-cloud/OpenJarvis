# OJ-MISSION-14 - PERSONAL GOALS & EXECUTION ENGINE - Final Report

Date: 2026-12-21
Status: implemented and verified in the working tree (uncommitted; no staging,
commit, push, reset, checkout, restore or user-config change was performed;
Missions 08-13 uncommitted work and `docs/architecture/OJ_MISSION_13_FINAL_REPORT.md`
were preserved).

## 1. Mission objective and result

OJ-MISSION-14 asked for a local, deterministic Personal Goals & Execution
Engine above the existing Mission 11 (verified tasks), Mission 12 (personal
context), Mission 13 (Operations Center) and Mission 16 (memory trust)
systems: persistent goal management, decomposition proposals requiring review,
transparent priorities, a daily planner, focus sessions, evidence-only progress,
daily/weekly/goal reviews, Operations Center integration, a CLI surface, tests,
a real isolated-CLI end-to-end demonstration and measured performance.

Implemented result:

- A new additive `openjarvis.goals` package:
  - `models.py`: goal/milestone/proposal/daily-plan/focus/progress constants,
    validation helpers, ISO-UTC timestamp formatting, stable id generation;
  - `store.py`: `GoalStore`, a durable JSON store (`goals.json`) with
    cross-process locking, atomic temp+`os.replace` writes, automatic previous
    version backup (`.bak`), corrupt-primary fallback to backup without
    overwriting the corrupt file, explicit/additive `migrate()` and backup;
  - `decomposition.py`: deterministic no-LLM outline template and validation
    (schema, unclear tasks, duplicate milestones/tasks, contradictory deadlines
    or dependencies, unknown tools, unrealistic plans/effort, no invented
    deadlines);
  - `priority.py`: deterministic, published-weight priority evaluation with
    separate importance and urgency, visible factors, and authoritative user
    overrides;
  - `progress.py`: evidence-only progress over Mission 11 verified receipts,
    completed milestones with evidence, explicit user-confirmed completions,
    user-reported notes and estimates; separate verified/user-reported/
    estimated/unknown classifications; no arbitrary percentages; trend only
    with at least two dated events;
  - `reviews.py`: deterministic, read-only daily, weekly and per-goal reviews
    with factual wording, evidence, constructive recommendations and no silent
    rewriting of approved goals/plans;
  - `service.py`: `GoalService` orchestrating goals, milestones, proposals,
    tasks links, priorities, daily plans, focus sessions, progress, reviews
    and the Mission 13 operations summary.
- A new CLI surface in `cli/goals_cmd.py`: `jarvis goals ...`
  (create/list/show/update/pause/resume/complete/archive/link-task/milestones/
  milestone-add/milestone-complete/plan/proposals/proposal/edit/accept/reject/
  priorities/priority-set/priority-clear/daily/daily-list/daily-show/
  daily-accept/daily-edit/review), `jarvis focus start|status|finish|history`
  and `jarvis progress overview|show|update`, with human-readable and `--json`
  output and clean errors.
- Integration with the existing stack, not a parallel system:
  - tasks, plans, approval state, receipts and verification remain owned by
    Mission 11 (`TaskService` / `tasks.db`); accepted proposals create only
    unexecuted Mission 11 drafts, and nothing is approved or run by goals;
  - context facts and project slugs remain owned by Mission 12 / Mission 16;
  - blocker/pending-approval findings and project status come from the
    existing Mission 13 `OperationsCenter`, which now optionally embeds the
    goals summary in `overview()` and `briefing()`;
  - the CLI accepts explicit `--goals-file`, `--db`, `--allow-dir` and
    `--scheduler-db` paths, so every test/E2E uses isolated stores.
- Verification (all exact results in sections 14-16):
  - new Mission 14 suite `tests/goals`: **153 passed, 1 warning in 34.08 s**
    (10 test modules plus `conftest.py`);
  - Mission 13 `tests/ops`: **49 passed, 1 warning in 19.29 s**;
  - Mission 11/12/16 + scheduler regressions (`tests/tasks tests/context
    tests/scheduler tests/memory`): **811 passed, 11 skipped, 2 warnings in
    63.86 s**;
  - broader regressions (`tests/security tests/cli tests/observability
    tests/intelligence tests/agents tests/orchestration tests/core
    tests/sessions tests/integration`): **4496 passed, 67 skipped, 7
    deselected, 2 failed, 131 warnings in 993.55 s**; the only 2 failures are
    the same pre-existing, unrelated failures recorded in the Mission 13
    report and left untouched (section 15);
  - real isolated-CLI E2E: **47 real `jarvis.exe` subprocess commands, 45 exit
    0, 1 expected exit 1 (duplicate active focus session) and 1 expected exit
    2 (self-declared `verified_progress` rejected by CLI choice), 139 checks
    passed, `E2E_OK`**; the real `C:\Users\i7\.openjarvis` profile was
    snapshotted before and after and was unchanged;
  - deterministic performance measured on an isolated 12-goal / 48-milestone /
    24-task dataset (no model calls); all reported timings are in section 14.

## 2. Architecture and integration map

```
User (CLI: jarvis goals / focus / progress / ops / task)
  |
  v
cli/goals_cmd.py  (clean Click errors; human + --json output)
  |
  v
openjarvis.goals.GoalService
  |-- GoalStore (goals.json: goals, milestones, proposals, daily_plans,
  |              progress_events, focus_sessions, task_overrides, audit)
  |-- decomposition.py  deterministic template + validation (no LLM)
  |-- priority.py       published weights + transparent factors
  |-- progress.py       evidence-only progress + trend
  |-- reviews.py        read-only daily/weekly/goal reviews
  |-- Mission 11 TaskService / tasks.db  (task existence, draft creation,
  |                                       verification, receipts, approvals)
  |-- Mission 13 OperationsCenter        (confirmed blockers / possible risks
  |                                       / pending approvals / verified outcomes)
  `-- Mission 12 ContextEngine / facts   (project facts and context refs)

Mission 13 OperationsCenter.overview()/briefing()
  `-- optional goals_summary() via GoalService.operations_summary()
      (goal counts/details, goal blockers, pending approvals, verified outcomes,
       daily plan today, active focus session, unknowns; project filter applied;
       read-only, no auto execution/modification)

Mission 11 TaskService (unchanged)
  `-- owns task state, approval gate, execution, verification, receipts
      (only jarvis task approve / jarvis task run execute anything)
```

Single sources of truth:

- Goals, milestones, decomposition proposals, daily plans, focus sessions,
  progress events and priority overrides live only in `goals.json`.
- Tasks, their plans, states, approvals, receipts and verification live only
  in Mission 11 `tasks.db`; goals reference task ids and never copy receipts
  into the goals file.
- Context facts, projects and conflicts live in the existing Mission 12/16
  stores; goals read them through `ContextEngine`/`OperationsCenter`.
- Mission 13 does not build a second dashboard: its `overview()` and
  `briefing()` embed the same goals summary returned by
  `GoalService.operations_summary()`.

## 3. Reused and new components

Reused unchanged in contract:

- Mission 11 `TaskService.plan()` for draft creation and planner validation,
  `TaskService.list_tasks()/get_task()` for task state and verification,
  `run_task()`/receipts as the only verified-execution evidence, and the
  existing approval mechanism (`APPROVAL_REQUIRED`).
- Mission 12/16 `ContextEngine`, `LocalFactStore`, `ProjectStore` and
  `normalize_slug` for project facts and slug normalization.
- Mission 13 `OperationsCenter` findings (`confirmed_blocker`,
  `possible_risk`, `pending_approval`), overview/briefing builders and
  project filtering.
- Mission 13 `jarvis ops` CLI options (`--db`, `--scheduler-db`, `--json`),
  extended additively with `--goals-file`.
- Existing `openjarvis.memory.store._cross_process_lock` for goals store
  locking.

New components:

- `openjarvis.goals.models`, `store`, `decomposition`, `priority`, `progress`,
  `reviews`, `service`, `__init__` (section 4).
- `openjarvis.cli.goals_cmd` (`goals`, `focus`, `progress` groups).
- `tests/goals/` suite (10 modules + `conftest.py`).

No model, router, scheduler, streaming or engine configuration was changed by
Mission 14; Qwen 4B default, disabled 2B fast lane and explicit-only 9B policy
are untouched.

## 4. Changed files

New files (Mission 14):

- `src/openjarvis/goals/__init__.py`
- `src/openjarvis/goals/models.py`
- `src/openjarvis/goals/store.py`
- `src/openjarvis/goals/decomposition.py`
- `src/openjarvis/goals/priority.py`
- `src/openjarvis/goals/progress.py`
- `src/openjarvis/goals/reviews.py`
- `src/openjarvis/goals/service.py`
- `src/openjarvis/cli/goals_cmd.py`
- `tests/goals/conftest.py`
- `tests/goals/test_goal_management.py`
- `tests/goals/test_decomposition.py`
- `tests/goals/test_priorities.py`
- `tests/goals/test_daily_plan.py`
- `tests/goals/test_focus.py`
- `tests/goals/test_progress.py`
- `tests/goals/test_reviews.py`
- `tests/goals/test_cli.py`
- `tests/goals/test_ops_integration.py`
- `tests/goals/test_store_security.py`
- `docs/architecture/OJ_MISSION_14_FINAL_REPORT.md` (this report)

Modified additively (these files were already new/untracked Mission 11-13 work
in the working tree; only the goals-related additions below belong to Mission
14):

- `src/openjarvis/cli/__init__.py`: imports
  `focus, goals, progress` from `openjarvis.cli.goals_cmd` and registers the
  three command groups.
- `src/openjarvis/ops/service.py`: optional `goal_service` /
  `goal_store_path` constructor and `from_config` parameters (default goals
  path `get_config_dir()/goals.json`), `goals_summary()`,
  `_filter_goals_for_project()`, goals embedding in `overview()` and
  `briefing()`/counts.
- `src/openjarvis/ops/briefing.py`: goals summary included in the briefing and
  goal counts/headline text when available.
- `src/openjarvis/cli/ops_cmd.py`: `--goals-file` option forwarded to
  `OperationsCenter.from_config(goal_store_path=...)`.

Preserved, not modified by Mission 14:

- `docs/architecture/OJ_MISSION_13_FINAL_REPORT.md` (still untracked and
  intact).
- All other Mission 08-13 uncommitted files and the real user profile
  `C:\Users\i7\.openjarvis` (verified byte/metadata snapshot unchanged by the
  E2E harness).

## 5. Storage and data flow

`GoalStore` (default `get_config_dir() / "goals.json"`; override via
`GoalStore(path)`, `GoalService(store_path=...)`, CLI `--goals-file` and
`OperationsCenter(goal_store_path=...)`):

- Schema version 1 document sections: `goals`, `milestones`, `proposals`,
  `daily_plans`, `progress_events`, `focus_sessions`, `task_overrides`,
  `audit`.
- Reads of a missing file return an empty in-memory document without creating
  a file; writes happen only inside `transaction()` (cross-process lock,
  temp file + `os.replace`, previous document bytes copied to `<path>.bak`).
- Corrupt primary JSON: if `<path>.bak` parses, reads recover from the backup
  **without overwriting the corrupt primary**; without a backup a
  `GoalStoreError` is raised and the corrupt file is left untouched.
- Migration is explicit/additive: unknown future sections and keys are
  preserved; missing sections receive empty defaults; an older
  `schema_version` is upgraded on explicit `migrate()` (or normal write after
  loading an older version), while a newer unknown version is preserved rather
  than downgraded.
- `backup(destination=None)` writes an explicit copy; default destination is a
  timestamped `goals.json.backup-*` file next to the store.
- Every mutation appends an audit entry (`audit` list) and uses stable ids
  (`goal_*`, `ms_*`, `prop_*`, `dp_*`, `focus_*`, `pe_*`), UTC epoch plus
  ISO-8601 `...Z` timestamps, and provenance fields.
- Referential integrity checks on write: parent goal exists/not archived/no
  cycles, duplicate active sibling titles rejected, task links require an
  existing Mission 11 task, milestone completion requires either a verified
  Mission 11 task or explicit user confirmation with note, and deleting via
  overwrite is never used (archive/status transitions only).

Data flow for a typical goal:

1. `create_goal` -> goal record (`source: "user_defined"`,
   `provenance: "user_provided"`, priority 1..5, optional explicit target date;
   no deadline is invented).
2. `propose_decomposition` -> proposal (`requires_review: True`,
   `auto_executed: False`, normalized outline + validation errors/warnings +
   Mission 12 context evidence); nothing else changes.
3. `accept_proposal` (only valid `proposed` proposals) -> milestone records +
   Mission 11 `TaskService.plan()` drafts (`execution: "NOT_EXECUTED"`,
   `auto_approved: False`; plan-less items stay `SUGGESTED_ONLY_NOT_A_TASK`);
   accepted/rejected proposals become immutable.
4. `propose_daily_plan` -> a proposed plan built from active goals/milestones/
   linked drafts/existing tasks, priority ranking, Mission 13 blockers and
   explicit availability; `proof_of_execution: False`,
   `auto_executed: False`; `accept_daily_plan` only marks the plan accepted.
5. `start_focus`/`finish_focus` -> focus records only; no task state, progress
   event or goal status is changed automatically.
6. `record_progress`/`complete_milestone` -> progress events and milestone
   evidence; `goal_progress` recomputes verified/user-reported/estimated
   views from stored evidence and Mission 11 receipts.
7. `goal_review`/`daily_review`/`weekly_review` -> pure read projections
   (`read_only: True`, `auto_modified: False`, `auto_executed: False`,
   `llm_used: False`).
8. `operations_summary` -> read-only summary embedded in Mission 13
   `overview()`/`briefing()`.

## 6. Goal management and decomposition

Goal records include: unique id, title, description, purpose, category,
priority (1 highest .. 5 lowest, default 3 with label), level
(`long_term`/`medium_term`/`short_term`), status
(`active`/`paused`/`completed`/`archived`), optional explicit target date
(serialized as ISO UTC `...Z`; no default deadline), optional parent goal id,
normalized related project slugs, linked Mission 11 task ids, timestamps and
provenance (`source`, `created_at(_iso)`, `updated_at(_iso)`).

Explicit lifecycle actions only: create, update/edit (title, description,
purpose, category, level, priority, target date set/clear, parent set/clear,
projects), pause (active -> paused, reason recorded), resume (paused ->
active), complete (explicit user action, note recorded; never auto-completed
by progress/milestones), archive (records `status_before_archive`; archived
goals are excluded from normal lists/daily plans and shown via
`--include-archived`/counts). Invalid transitions raise clean
`GoalValidationError`s (e.g. "Only active goals can be paused", "Only paused
goals can be resumed").

Duplicate detection normalizes title within the same parent among non-archived
goals; parent assignment rejects missing/archived parents and cycles. Project
slugs use the existing `normalize_slug` (e.g. `PersonalFinance` ->
`personalfinance`). Duplicate goal/task records are prevented by stable ids,
normalized-title checks and task linking by id only.

Decomposition (`decomposition.py`, `GoalService.propose_decomposition`):

- Default: `deterministic_outline()` produces 3 review-required milestones
  (clarify success criteria, complete core work, verify outcome) with one
  non-executable suggested task each, no dates, `source:
  "deterministic_template"`, `deadlines_invented: False`, `llm_used: False`.
- Mission 12 context evidence is attached (`context_evidence`) for
  transparency without fabricating facts.
- Custom outlines are validated before storage: milestone titles required,
  task titles/descriptions must be clear, tasks must belong to a real milestone
  and goal, dependency keys must reference real tasks in the same outline with
  no self/cycle/contradiction, explicit dates must be valid ISO dates and not
  contradict goal/parent constraints; flags include `no_milestones`,
  `missing_milestone_title`, `unclear_task`, `duplicate_milestone`,
  `duplicate_task`, `contradictory_deadline`, `invalid_dependency`,
  `contradictory_dependency`, `unknown_tool`, `invalid_plan`,
  `unrealistic_plan` (>40 tasks), `large_plan` warning (>20 tasks),
  `unrealistic_effort` warning (>24h in one milestone; >0 effort checks),
  `milestone_without_tasks` warning and `milestone_without_target_date`
  warning (dates never invented). Validation errors block acceptance.
- Proposals require explicit review/edit/accept/reject. Edit replaces the
  outline (`source: "user_edited"`) and re-validates; reject records reason
  and modifies no goal/milestone. Accept re-validates every planned Mission 11
  task through the existing planner before creating anything, creates
  milestones and draft tasks only, links drafts to the goal and their
  milestone, leaves plan-less items as suggestions, and returns
  `auto_executed: False`, `auto_approved: False`, `execution: "NOT_EXECUTED"`.
  Accepted/rejected proposals cannot be re-accepted/re-edited.

## 7. Priorities and daily plan

Priority calculation (`priority.py`, `GoalService.priorities`) is deterministic
(`deterministic: True`, `llm_used: False`, `ai_recommendation: None`) with
published weights (`user_priority` 10 per priority step, p1 = 50 .. p5 = 10;
`goal_alignment` 4 per goal-priority step, p1 = 20 .. p5 = 4;
`deadline_urgency` up to 40 from explicit deadlines only (e.g. 3 days =>
+20); `dependency_penalty` 15 when blocked or with unresolved dependencies;
`unlock_bonus` 3 per dependent item unlocked, capped at 3 unlocks (max 9);
`effort_fit` +5 when an explicit effort estimate fits available time, -10 when
it overflows). Ranking order: authoritative user priority first, then system
score, then earlier explicit deadline, then id.

Each item exposes:

- `user_defined_priority`/`user_priority` (value, label, source
  `user_defined`/`inherited_from_goal`/`user_override`, override reason);
- `system_calculated_priority` (score and factor list with contribution,
  explanation/rationale and source `user_defined`/`system_calculated`);
- separate `importance` (from user priority label) and `urgency` (from explicit
  deadline level, hours until deadline and ISO date);
- `ai_recommendation: None` (no fabricated AI recommendation);
- uncertainties for unknown effort/availability/blockers.

Task-level overlays are stored in `task_overrides` and are authoritative
(`source: "user_override"`); `priority-set` / `priority-clear` only change the
override record, never task or goal state.

Daily plan (`GoalService.propose_daily_plan`, `daily-*` commands):

- Inputs: active goals (optionally filtered by `--goal`), pending milestones,
  linked Mission 11 draft tasks and existing non-terminal tasks, dependencies,
  Mission 13 findings (confirmed blockers, pending approvals, possible risks),
  explicit availability minutes, and priority ranking.
- Each item records item id, kind, title/description, goal/milestone/task ids,
  rank, priority factors, estimated effort if known (otherwise it stays
  unknown and is listed as an uncertainty), dependencies with resolved state,
  expected outcome, blocker/uncertainty fields, defer reason when deferred.
- Behavior proven by tests and E2E: unresolved dependencies defer the item
  ("waiting on N unresolved dependency(ies): ..."); a confirmed blocker or
  pending Mission 11 approval defers affected items with the blocker reason
  and an uncertainty; when availability is known, an item whose explicit
  effort exceeds remaining minutes is deferred ("insufficient remaining
  available time: needs X min, Y min remaining") and `overload_prevented:
  True`; when availability is unknown, availability is explicitly reported
  unknown (`availability_known: False`) and never assumed.
- Accept/edit/remove/reorder/defer/restore are explicit user operations on the
  plan only (`daily-edit`, `daily-accept`). Editing records an audit entry
  noting goals/tasks were not changed. A plan is always labelled
  `proof_of_execution: False` and `auto_executed: False`; accepting it does
  not approve or run tasks.

## 8. Focus sessions

`GoalService.start_focus` / `focus_status` / `finish_focus` / `focus_history`
(CLI `jarvis focus start|status|finish|history`):

- A session must be associated with at least one of goal, milestone, task or
  project. Milestones must exist and agree with a supplied goal; linked tasks
  must exist in Mission 11; project slugs are normalized; archived/immutable
  goals are rejected.
- Only one active session may exist at a time. Starting a second raises
  `FocusSessionError` with the active session id and an explicit instruction
  to finish it (`--interrupted` supported); the CLI exits 1 with that message.
- `finish_focus` records end time, duration, outcome (user-reported, never
  verified by focus), optional notes, and `state:
  "completed"` or `"interrupted"` when `--interrupted` is supplied. It always
  reports `task_auto_completed: False`, `progress_recorded: False` and
  `outcome_is_verified: False`; it never completes tasks or records progress.
- Sessions are persisted in `focus_sessions`; an active session older than
  the configured stale threshold (default 12 h) is surfaced in status with
  `possibly_interrupted: True` rather than being silently closed, resumed or
  treated as completed.
- Status with no id returns the active session or a truthful "no active focus
  session" view; history supports limit/goal/task filters. In the E2E, a
  session on goal A / milestone 1 / task t1 was started and finished with an
  outcome; task t1 stayed unexecuted with no receipts and the outcome appeared
  only as user-reported in the daily review.

## 9. Evidence-based progress

`progress.py` and `GoalService.goal_progress` / `progress_overview` /
`record_progress` / `complete_milestone`:

- Classifications are always explicit: `verified_progress`,
  `user_reported_progress`, `estimated_progress`, `unknown_progress`.
- Verified task completion requires **both** Mission 11 state `COMPLETED`
  **and** a verified summary: verification status `verified`/`ok` with
  verified evidence, or verified receipt ids plus verified actions.
  `COMPLETED` alone is never trusted as proof; receipt ids and verified action
  counts are quoted in the progress statement/source reference.
- User-confirmed milestone completion (`complete_milestone(...,
  user_confirmed=True, note=...)`) records a milestone evidence entry and a
  progress event classified `user_reported_progress` (`verified: False`).
  A milestone completed with a Mission 11 verified task is classified
  `verified_progress`. Missing evidence and missing notes are rejected.
- `record_progress` accepts only `user_reported_progress` (default) or
  `estimated_progress` with a non-empty note and stores classification,
  provenance, milestone/task references and timestamp. Self-declared
  `verified_progress` is rejected by the service and is not even offered by
  the CLI choice (Click exits 2).
- Progress output includes: `progress_status` (`cannot_calculate_reliably`
  when there are no milestones, `in_progress`, `milestones_complete`, and
  explicit completed/archived/paused goal handling), `reliable`,
  `percent_calculated: False` (no arbitrary percentages anywhere),
  `milestones_total/completed`, `completed_milestones`,
  `remaining_milestones`, `current_milestone`, `verified_accomplishments`,
  `user_reported_progress`, `estimated_progress`, counts,
  `current_blockers`, `last_progress_update(_iso)`, `stale` /
  `stale_reason` (default 14 days without evidence), and `trend`.
- Trend is `available: False` with a reason until there are at least two
  progress events with distinct timestamps; otherwise it reports
  `recent_7d`, `previous_7d`, total events and direction
  (`improving`/`steady`/`slowing` or no-change) using dated events from
  verified tasks, milestone completions, explicit progress events and
  user-confirmed reports. A milestone completion and its matching
  `milestone_completed` progress event are de-duplicated so one completion is
  never counted twice in the trend.
- Completing all milestones yields `progress_status: "milestones_complete"`
  but never changes the goal status; explicit `complete_goal` is required.
  A goal with no milestones reports progress as unreliable/unknown rather
  than estimating a percentage or fabricating milestone state.
- `progress_overview` lists active goals with progress status, reliable flag,
  evidence classification, milestone counts, stale flag and counts
  (`goals`, `verified_only`, `estimated_only`, etc.) without inventing
  progress for goals lacking evidence.

## 10. Reviews

`reviews.py` and `GoalService.goal_review` / `daily_review` /
`weekly_review` (CLI `jarvis goals review [--goal ID | --weekly] [--date D]
[--end TS]`):

Every review is deterministic and read-only: `deterministic: True`,
`llm_used: False`, `read_only: True`, `auto_modified: False`,
`auto_executed: False`. The tests assert the stored goals document is
byte-equivalent before and after all three review types, that approved goals
and target dates are unchanged, and that banned guilt-based words ("lazy",
"shame", "guilt", "disappoint", "excuse", "undisciplined", "procrastinat")
never appear. Missed work is framed as planning information, not personal
failure.

Goal review:

- Includes goal summary, current progress, blockers (each with kind,
  classification, evidence, source and recommended next step) and a
  `review_blocker` recommendation for each blocker.
- `strategy_assessment.realistic`: `None` when the goal has no milestones or
  is stale ("no measurable milestones"/stale basis), `False` when an explicit
  target date has passed with incomplete milestones, `True` when complete or
  on track with explicit current/future target; basis text is factual.
- Missing information is reported, never filled in: `no_measurable_milestones`,
  `no_target_date`, `no_purpose_recorded`, plus no-progress-evidence findings.
- Detects stale goals (`stale_goal` finding + `refresh_plan` recommendation),
  repeated deferrals of plan items (`>= 2` recorded deferrals ->
  `repeatedly_deferred` + `split_or_reschedule`), blockers, passed explicit
  target dates (`explicit_target_date_passed` + `review_target_date`), and
  pending proposals whose validation has errors (`proposal_validation_issues`).
- Recommendations are typed with title, detail, rationale and evidence:
  `add_milestones`, `review_target_date`, `refresh_plan`,
  `split_or_reschedule`, `review_blocker`, `consider_complete`, etc.

Daily review (UTC day, explicit `--date` validated):

- Separates `planned`, `deferred`, `verified_completed` (from Mission 11
  verified receipts only, classified `verified_fact` with verification status
  and receipt ids), `user_reported_progress`, `estimated_progress`,
  `focus_sessions` (outcome marked user-reported), `planned_without_evidence`
  (planned items lacking evidence -> `status: "no_completion_evidence"`),
  `repeatedly_deferred`, `missing_information` (`no_daily_plan`,
  `availability_unknown` when a plan was generated without availability),
  blockers and recommendations (`reschedule_or_defer`, `split_deferred`).
- A proposed or accepted plan alone never counts as completed work.

Weekly review (7-day window ending at `--end`/now; explicit `end`
validated):

- Covers active, non-archived goals; reports per-goal progress, counts
  (`goals`, `active_goals`, `milestones_completed_in_window`,
  `verified_tasks_completed_in_window`, `daily_plans_in_window`,
  `planned_items_in_window`, `deferred_items_in_window`,
  `focus_sessions_in_window`, `focus_sessions_completed`,
  `priority_adjustments`, `stale_goals`), `milestone_movement` in the window,
  `stale_goals`, `missing_information` (`goal_without_milestones`,
  `goal_without_target_date`), repeated deferrals, and
  `priority_adjustments` including `task_priority_override`
  (`source: "user_override"`, priority, reason) and `goal_updated` entries.
- Recommendations include `repeatedly_deferred`, `stale_goal_review`,
  `decompose_goal`, and never silently rewrite approved goals/plans.

## 11. Mission 13 Operations Center integration

Additive integration inside the existing Mission 13 layer (no second
dashboard or store):

- `OperationsCenter(...)` accepts optional `goal_service` or
  `goal_store_path`; `from_config(...)` also accepts them and defaults the
  goal store to `get_config_dir()/goals.json` when available. A failure to
  resolve/read the goal store is reported truthfully (`available: False` with
  `error`), never hidden and never auto-repaired.
- `OperationsCenter.goals_summary()` delegates to
  `GoalService.operations_summary(moment=...)`, returning kind
  `goals_operations_summary`, `available`, `source: "goals_store"`,
  `read_only: True`, `auto_executed: False`, `auto_modified: False`,
  `counts`, `goals`, `pending_approvals`, `goal_blockers`,
  `verified_outcomes`, `daily_plan_today`, `active_focus_session`, `unknowns`
  and explanatory notes.
- Counts include goal totals/statuses/archived, milestone totals/pending/
  completed, pending proposals, proposed daily plans today, active focus
  sessions, pending task approvals, verified outcomes, goals without
  milestones, goals with verified progress, stale goals and goal blockers.
- Goal summaries include goal id/title/status/level/priority/project slugs,
  progress status/reliability/evidence classification, milestone counts,
  stale flag, blockers and blocker count, pending approvals, verified
  outcomes/accomplishments count, user-reported count, target date, trend and
  unknowns (including "No milestones recorded; progress cannot be calculated
  reliably." and "No explicit target date recorded; none was invented.").
- Pending Mission 11 approvals surface both as `pending_approvals` and as
  Mission 13 `confirmed_blocker` findings (`pending_approval`) in the
  Operations Center; goal-linked daily plans therefore defer affected items
  with the blocker reason/uncertainty instead of scheduling them.
- Evidence separation is preserved: verified outcomes come only from
  Mission 11 verified task evidence; user-confirmed milestones/user-reported
  notes are never presented as verified.
- `overview()` embeds the goals summary under `goals` and adds goal counts to
  top-level `counts` (`goals_total`, `active_goals`, `goals_available`, ...);
  `briefing()` embeds `goals`, adds counts and includes "N goal(s) (N active)"
  in the headline only when goals integration is available. A `project`
  filter restricts the embedded goals summary (goals matched by project slug
  or linked task project), recomputes counts and filters verified outcomes/
  pending approvals/blockers accordingly.
- Reads are side-effect free: tests verify `overview()`, `briefing()` and
  `goals_summary()` leave the goals store unchanged, and corrupted stores are
  reported unavailable without modifying the file. Existing Mission 13 tests
  (49) continue to pass, including centers constructed without goals.

## 12. CLI

`jarvis goals ...`, `jarvis focus ...`, `jarvis progress ...`
(`src/openjarvis/cli/goals_cmd.py`), registered in `cli/__init__.py`:

- Goals commands: `create`, `list`, `show`, `update`, `pause`, `resume`,
  `complete`, `archive`, `link-task`, `milestones`, `milestone-add`,
  `milestone-complete`, `plan`, `proposals`, `proposal`, `edit`, `accept`,
  `reject`, `priorities`, `priority-set`, `priority-clear`, `daily`,
  `daily-list`, `daily-show`, `daily-accept`, `daily-edit`, `review`.
- Focus commands: `start`, `status` (optional session id), `finish` (optional
  session id, `--outcome`, `--notes`, `--interrupted`), `history`
  (`--limit`, `--goal`, `--task`).
- Progress commands: `overview`, `show <goal>`, `update <goal> --note ...
  --classification ...` (plus milestone/task/title/evidence options).
- Common options `--goals-file`, `--db`, `--allow-dir`, `--json` are accepted
  on the goals group with parent fallback (before or after the subcommand).
  For `focus` and `progress` these are group-level, so they are placed before
  the subcommand (e.g. `jarvis focus --json --goals-file X start --goal Y`);
  `jarvis ops` options including `--goals-file` are placed after the
  subcommand (`jarvis ops overview --json --goals-file X --db ... 
  --scheduler-db ...`).
- Output is readable human text by default and deterministic JSON with
  `--json`; missing goals raise `GoalNotFoundError` converted to a clean
  Click error; validation/usage errors are clean Click errors without
  tracebacks; Click choice errors (e.g. `--classification verified_progress`)
  exit 2. No frontend was added.

## 13. Security, trust and model/runtime policy

Guarantees implemented and tested:

- No automatic task execution or approval: proposals/daily plans/focus
  sessions/reviews never call Mission 11 approve or run; accepted proposals
  create unexecuted Mission 11 drafts only (`NOT_EXECUTED`,
  `auto_approved: False`, `auto_executed: False`); plan-less items stay
  `SUGGESTED_ONLY_NOT_A_TASK`; approval-required tasks remain
  `APPROVAL_REQUIRED` until the user explicitly runs `jarvis task approve` /
  `jarvis task run`.
- No silent goal modification: all status/title/priority/target changes are
  explicit commands; reviews and ops reads are read-only (`auto_modified:
  False`); archived goals and accepted/rejected proposals are protected from
  silent edits.
- No fabricated progress, deadlines or motivations: target dates exist only
  when explicitly supplied (`deadlines_invented: False`); no percentages are
  calculated; progress requires evidence; unknown effort/availability/reliable
  states are reported as unknown; missing purpose is reported rather than
  invented.
- Unverified evidence is never reported as verified: verification requires
  Mission 11 COMPLETED plus verified summary/receipts; user-confirmed
  milestones, focus outcomes, user-reported notes and estimates keep their
  own classifications in progress, reviews and ops views.
- No hidden monitoring, keystrokes or screenshots: the goals engine reads only
  its own store, Mission 11 task records, Mission 12/16 context facts and
  Mission 13 findings; no capture or background process is introduced.
- No privilege/confirmation/security bypass and no automatic recovery or
  resumption: active focus sessions require explicit finish; corrupt goals
  stores raise/read-only fall back to backup without overwriting the primary;
  stale sessions are only flagged `possibly_interrupted`.
- Deterministic ordinary calculations: decomposition default, validation,
  priorities, daily planning, progress, reviews and ops summary are local
  rule-based code with `llm_used: False`; no model/cloud/network call occurs.
- Runtime policy unchanged: Qwen 4B remains the default, 2B fast lane remains
  disabled, 9B remains explicit-only, with no auto escalation or preload and
  no change to scheduling, routing, streaming or memory configuration.
- Storage safety: cross-process lock, atomic temp+`os.replace` writes,
  `.bak` previous-version copy, explicit additive migration preserving
  unknown/future keys, isolated test/E2E/perf stores via temp homes and
  explicit paths; the real `C:\Users\i7\.openjarvis` was never touched.

## 14. Performance measurements

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\oj_m14_perf.py`; result:
`C:\Users\i7\AppData\Local\Temp\opencode\oj-m14-perf-1797837841\perf_result.json`.
Isolated temp home/stores, no LLM, Python 3.12.10, Windows.

Dataset: 12 goals across 4 projects, 48 milestones (12 completed with verified
Mission 11 calculator tasks), 24 Mission 11 tasks (12 verified/completed,
12 planned drafts), 5 proposals (one pending), 1 daily plan, 16 progress
events, 1 focus session; goals file 252,903 bytes. `deterministic: True`,
`llm_used: False`, zero model calls.

Service calls (3 warmup then 30 timed iterations; mutating calls 2 warmup then
10 timed iterations; milliseconds):

| Method | Iterations | Mean | Median | p95 | Min | Max | Stdev |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `get_goal()` | 30 | 1066.354 | 1056.224 | 1170.589 | 970.984 | 1300.226 | 66.258 |
| `list_goals(with_progress=True)` | 30 | 1023.925 | 1023.381 | 1106.333 | 909.485 | 1133.172 | 52.617 |
| `goal_progress()` | 30 | 991.559 | 993.431 | 1074.564 | 865.134 | 1092.580 | 55.495 |
| `progress_overview()` | 30 | 962.648 | 959.975 | 1031.770 | 814.674 | 1087.712 | 53.818 |
| `priorities(available_minutes=90)` | 30 | 969.510 | 970.175 | 1076.180 | 835.737 | 1112.202 | 65.158 |
| `goal_review()` | 30 | 962.108 | 972.480 | 1038.516 | 826.532 | 1045.205 | 56.819 |
| `daily_review()` | 30 | 955.361 | 953.175 | 1063.643 | 855.604 | 1195.991 | 70.012 |
| `weekly_review()` | 30 | 967.312 | 964.898 | 1059.183 | 882.774 | 1080.613 | 54.943 |
| `operations_summary()` | 30 | 971.620 | 987.390 | 1050.934 | 780.298 | 1121.117 | 71.192 |
| `propose_daily_plan()` (mutating) | 10 | 1095.429 | 1090.402 | 1180.157 | 1024.263 | 1180.157 | 53.826 |
| `propose_decomposition()` (mutating) | 10 | 408.764 | 410.411 | 465.088 | 351.010 | 465.088 | 41.024 |

Peak memory (`tracemalloc`, one call after a warm call):

- `list_goals(with_progress=True)`: peak 8015.6 KB, retained 30.2 KB.
- `progress_overview()`: peak 8015.5 KB, retained 27.6 KB.
- `priorities()`: peak 8015.5 KB, retained 26.3 KB.
- `weekly_review()`: peak 8015.6 KB, retained 39.9 KB.
- `operations_summary()`: peak 8015.5 KB, retained 28.6 KB.

Cold CLI (fresh `jarvis.exe --quiet` subprocess, 3 runs each, includes
interpreter/CLI startup):

| Command | Runs (ms) | Mean (ms) | Min (ms) | Max (ms) |
| --- | --- | ---: | ---: | ---: |
| `jarvis goals list --json` | 5543.4, 5697.0, 6151.1 | 5797.2 | 5543.4 | 6151.1 |
| `jarvis goals review --goal <id> --json` | 6066.1, 6002.7, 5645.5 | 5904.8 | 5645.5 | 6066.1 |
| `jarvis ops overview --json` | 6749.0, 6201.2, 6271.3 | 6407.1 | 6201.2 | 6749.0 |

No model calls occurred during any measurement; no routing, offload,
scheduling or memory configuration was changed. Numbers are from one Windows
machine and one synthetic dataset, not a cross-platform guarantee. Mutating
propose measurements create a new proposal/plan per iteration.

## 15. Automated test results

Environment for all runs: `PYTHONPATH` pointing at the repository root and
`src`, `PYTHONDONTWRITEBYTECODE=1`, `HF_HUB_OFFLINE=1`, Windows 11, Python
3.12.10, `.venv\Scripts\python.exe -m pytest ... -q --no-header -p
no:cacheprovider --tb=short`.

| Suite | Result |
| --- | --- |
| `tests/goals` (new Mission 14 suite, 10 test modules + `conftest.py`) | **153 passed, 1 warning** in 34.08 s |
| `tests/ops` (Mission 13 regressions, re-run after Mission 14 integration) | **49 passed, 1 warning** in 19.29 s |
| `tests/tasks tests/context tests/scheduler tests/memory` | **811 passed, 11 skipped, 2 warnings** in 63.86 s |
| `tests/security tests/cli tests/observability tests/intelligence tests/agents tests/orchestration tests/core tests/sessions tests/integration` | **4496 passed, 67 skipped, 7 deselected, 2 failed, 131 warnings** in 993.55 s |

`tests/goals` per-module counts: `test_goal_management.py` 29,
`test_decomposition.py` 19, `test_store_security.py` 19, `test_progress.py`
15, `test_reviews.py` 21, `test_ops_integration.py` 12, `test_daily_plan.py`
11, `test_priorities.py` 10, `test_cli.py` 9, `test_focus.py` 8 (total 153).
The single warning is the shared pytest temp-root notice from
`tests/conftest.py`; the ops/scheduler warnings include that notice and the
existing Starlette `BlockingPortal` deprecation.

Coverage highlights:

- Goal management: create/show/list/update, explicit pause/resume/complete/
  archive transitions and invalid transitions, explicit target dates (no
  invention, clearable), parent/child validation and cycle rejection,
  duplicate detection, normalized project slugs, persistence/reload across
  new service/store instances, stable unique ids.
- Decomposition: default deterministic outline (no dates, review required,
  no LLM), Middle/other validation errors (unclear task, missing milestone
  title, duplicates, contradictory deadlines/dependencies, invalid dependency
  keys, unknown tool, invalid plan, unrealistic plan >40 tasks, large-plan and
  unrealistic-effort warnings, milestone without tasks), edit/reject/accept
  immutability, accepted proposal creates unexecuted Mission 11 drafts only,
  plan-less suggestions stay non-tasks, invalid plans create nothing,
  pre-validation of Mission 11 planner, goal state guarded.
- Priorities: published weights, user priority authoritative ordering,
  importance vs urgency separation, goal alignment, explicit deadline
  urgency, dependency/blocker penalty, unlock bonus cap, effort fit/overflow,
  rationale on every factor, no AI recommendation, user override/clear
  authority, project/goal filters, deterministic and LLM-free.
- Daily plan: active goals/milestones/drafts/existing tasks, rank and
  expected outcome/dependencies/estimates/uncertainties, unknown availability
  never assumed, capacity overflow prevention, unresolved dependency
  deferral, pending approval/confirmed blocker deferral, all explicit edit
  operations (accept/remove/reorder/defer/restore/availability clear/notes),
  proof-of-execution false, no task state change, invalid input rejection.
- Focus: start/status/finish/history, association validation, duplicate active
  prevention, interrupted/completed states, persistence, outcome unverified,
  no task completion or progress recording, invalid session/goal errors,
  stale active `possibly_interrupted` flag without auto-resume.
- Progress: verified-only gate (COMPLETED + verified summary/receipts),
  COMPLETED alone or unverified summaries not trusted, user-confirmed
  milestones as user-reported, self-declared verified rejected, notes
  required, no-milestone goals unreliable/unknown, `percent_calculated:
  False`, milestone counts/remaining/current, verified/user-reported/
  estimated separation, blockers, staleness, trend requires two distinct dated
  events and de-duplicates milestone/event pairs, all-milestones-complete
  without auto goal completion, progress overview.
- Reviews: goal review no-milestone/unknown, missing purpose, passed target
  date unrealistic, complete/current realistic, stale detection, repeated
  deferrals, blockers with recommendations, invalid pending proposals flagged
  not fixed, read-only byte-identical store, no guilt wording; daily review
  no plan/missing availability, planned-without-evidence, verified task
  counted only with real receipt, user-reported separate, repeated deferrals,
  focus outcome user-reported, bad date rejection; weekly review aggregation,
  milestone movement, priority adjustments (override source/reason),
  windowing, stale goals, archived exclusion, missing information, bad end
  rejection.
- Ops integration: overview/briefing embeddings and counts, goal without
  milestones visible as unreliable, pending approvals and verified outcomes
  separate and no approval/execution by reads, user-reported not verified,
  goal blockers linked, read-only store, project filter, unavailable/corrupt
  store reported truthfully, archived counted not listed, `goal_store_path`
  loading.
- Store/security: missing file reads empty without creating, isolated paths,
  default path follows `OPENJARVIS_HOME`, atomic transaction flush/no temp
  leftovers/abort on exception, previous document to `.bak`, explicit backup,
  corrupt primary recovers from backup without overwriting primary, corrupt
  without backup raises untouched, non-object JSON corrupt, additive
  migration preserves future keys and fills sections, explicit migrate
  persists, unknown newer schema preserved, concurrent transactions do not
  lose updates, referential integrity, stable/unique ids, no duplicate task
  records, invalid task link does not mutate goal.
- CLI: common option placement before/after subcommand, human and JSON
  outputs, clean error messages/exits, lifecycle and milestones, non-verified
  milestone completion evidence requirement, decomposition plan/proposal/
  reject/edit/accept errors, daily plan/edit/accept/list/show/review flows,
  priorities override/clear, focus start/duplicate/status/finish/history,
  progress update/show/overview and rejected self-declared verified choice,
  ops overview/briefing with `--goals-file`.

Pre-existing, unrelated failures (not in Mission 14 code; left untouched to
avoid unrelated changes to prior missions' uncommitted work), identical to
the Mission 13 baseline:

1. `tests/cli/test_chat_cmd.py::TestVoiceInput::test_tts_backend_is_cached_for_the_chat_session`
   - expects `backend.health()` to be called once, but existing speech
     discovery prefers a callable `candidate.available` probe; a `MagicMock`
     exposes a truthy callable `available`, so `health()` is never invoked.
2. `tests/observability/test_runtime_status.py::test_untrusted_fields_are_not_executed_or_followed`
   - `read_component_status` returns `available=False` with
     `reason='string_too_long'` for the injected long detector reason.

## 16. Real end-to-end acceptance demonstration

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\oj_m14_e2e.py`.
Run base (fresh temp directory):
`C:\Users\i7\AppData\Local\Temp\opencode\oj-m14-e2e-1797837554`.
Isolated `OPENJARVIS_HOME`/`HOME`/`USERPROFILE`: `<base>\home`; explicit
`--goals-file <base>\goals.json`, `--db <base>\tasks.db`, `--scheduler-db
<base>\scheduler.db`, `--allow-dir <base>\allowed`.
Transcript with every command, exit code and full output:
`C:\Users\i7\AppData\Local\Temp\opencode\oj-m14-e2e-1797837554\transcript.txt`.

Result: **47 real `jarvis.exe` subprocess commands: 45 exit 0, 1 expected
exit 1 and 1 expected exit 2; 139 assertions passed; final line `E2E_OK`**.
The real `C:\Users\i7\.openjarvis` snapshot (existence/size/mtime of
`goals.json`, `tasks.db`, `scheduler.db`, `projects.json`, `facts.jsonl`) was
identical before and after.

Exact steps (commands abbreviated with common paths; full lines in
transcript):

1. Create long-term goal A:
   `jarvis goals --json ... create "Launch the personal finance tracker"
   --description ... --purpose ... --category work --level long_term
   --priority 2 --target-date 2027-12-31 --project demo` -> exit 0,
   `id: goal_8e3d5cb00b5f`, `level: "long_term"`, `status: "active"`,
   `target_date: "2027-12-31T00:00:00Z"`, `project_slugs: ["demo"]`,
   `task_ids: []`; `goals milestones` count 0.
2. Decompose: `goals plan <goal>` default -> exit 0,
   `source: "deterministic_template"`, `requires_review: true`,
   `validation.valid: true`, `normalized.deadlines_invented: false`,
   `auto_executed: false`; `goals reject prop_84709a33c732 --reason ...` ->
   `status: "rejected"`, milestones still 0. `goals plan <goal> --outline
   <base>\outlines\launch_outline.json` -> `prop_4ba44d76d1d4`,
   `source: "user_supplied"`, `validation.valid: true`, 2 milestones,
   `deadlines_invented: false`, no milestones before accept.
3. Review/accept: `goals proposal prop_4ba44d76d1d4` -> proposed;
   `goals accept prop_4ba44d76d1d4` -> exit 0, `accepted: true`,
   `execution: "NOT_EXECUTED"`, `auto_executed: false`,
   `auto_approved: false`, 2 milestones (`ms_15d9c178ae32`,
   `ms_fb2c7c3e1956`), 3 draft task ids (`task_3ff696bfee464f91826f4d76bf00c01b`
   = t1 baseline, `task_18eefe394ed843798ffe41d8c54c2034` = t2 buffer,
   `task_fccc6072e43e45f784fd5e94f016e789` = t5 readiness). `task status t1`
   -> exit 0, state `APPROVED`/planned (unexecuted), `receipts: []`, no
   completion timestamp.
4. Goal B (admin): `goals create "Prepare launch admin packet" ... --level
   short_term --priority 3 --project admin` -> `goal_dd519cb13ab6`;
   `goals plan --outline admin_outline.json` -> `prop_8f913f54602e`;
   `goals accept` -> exit 0, 1 draft `task_2e01fdbf353c41848254d7a6bff914bd`
   (w1), 1 `suggested_only` item with
   `execution: "SUGGESTED_ONLY_NOT_A_TASK"`, `auto_executed: false`,
   `auto_approved: false`. `task status w1` -> `APPROVAL_REQUIRED`; no
   `allowed\launch_draft.txt` exists. `goals daily --goal <B>
   --available-minutes 60` -> `items: []`, w1 in `deferred` with
   `defer_reason` containing "approval pending" (from Mission 13 pending
   approval), proving no auto approval.
5. Daily plan goal A: `goals daily --goal <A> --available-minutes 20` ->
   `dp_dbbd942d71f5`, `items` = only t1 (fits 20 min), `deferred` contains
   t2 with "waiting on 1 unresolved dependency(ies): t1" and t5 with
   "insufficient remaining available time: needs 20 min, 5 min remaining",
   `overload_prevented: true`, `within_availability: true`,
   `proof_of_execution: false`, `auto_executed: false`; accepted with
   `daily-accept` -> `auto_executed: false`, `auto_approved: false`, status
   `accepted`.
6. Focus: `focus start --goal <A> --milestone ms_15d9c178ae32 --task
   <t1> --notes "Baseline work"` -> `focus_de7a74a1d19f`, `state: "active"`,
   `task_auto_completed: false`. Second `focus start --goal <A>` -> **exit
   1**, stderr:
   `Error: An active focus session already exists (focus_de7a74a1d19f, started
   2026-12-21T07:20:35Z). Finish it explicitly with jarvis focus finish ...`.
   `focus finish focus_de7a74a1d19f --outcome "Calculated the baseline budget
   on paper"` -> exit 0, `state: "completed"`, `task_auto_completed: false`,
   `progress_recorded: false`, `outcome_is_verified: false`. `task status
   t1` -> still planned/unexecuted with no receipts. `progress show <A>` ->
   `verified_accomplishments: []`, `percent_calculated: false`,
   `milestones_total: 2`, `milestones_completed: 0`.
7. User-reported progress and rejection of self-declared verification:
   `progress update <A> --note "Worked through the baseline numbers on paper"
   --classification user_reported_progress` -> `verified: false`,
   `evidence_classification: "user_reported_progress"`. `progress update <A>
   --note "trust me it is done" --classification verified_progress` -> **exit
   2**, `Error: Invalid value for '--classification': 'verified_progress' is
   not one of 'user_reported_progress', 'estimated_progress'.`
8. Real verified evidence: `task run <t1> --db ... --allow-dir ... --json`
   -> exit 0, `state: "COMPLETED"`; `task receipt <t1>` -> real receipt(s);
   `goals milestone-complete ms_15d9c178ae32 --task <t1> --note ...` -> exit
   0, `verified: true`, `evidence_classification: "verified_progress"`.
   `progress show <A>` -> exactly 1 verified accomplishment citing t1,
   `progress_status: "in_progress"`, `milestones_completed: 1`,
   `remaining_milestones` 1 item, `percent_calculated: false`,
   `user_reported_progress` still separate (1 note).
9. Transparent priorities and authoritative override: `goals priorities
   --available-minutes 90` -> `deterministic: true`, `llm_used: false`,
   t5 `user_priority.source: "inherited_from_goal"`, `ai_recommendation:
   null`, separate `importance`/`urgency`, factor list with explanation and
   factors `user_priority`/`goal_alignment`/`deadline_urgency` on tasks plus
   `dependency_penalty` and `effort_fit` on applicable candidates.
   `goals priority-set <t5> 1 --reason "User wants readiness total first"` ->
   `priority: 1`; `goals priorities --available-minutes 90` -> t5
   `user_priority.source: "user_override"`, `value: 1`, and t5 is ranked
   item 0 (ahead of its unresolved dependency chain), proving user priority
   is authoritative.
10. Reviews: `goals review --goal <A>` -> `goal_review`, `read_only: true`,
    `auto_modified: false`, `auto_executed: false`, `llm_used: false`,
    `strategy_assessment.realistic: true`, no guilt words; goal remains
    active with target unchanged. `goals review --goal <B>` -> blocker
    (pending approval) reported with `review_blocker` recommendation and no
    modification. `goals review` (daily) -> `planned_items >= 1`,
    `verified_completed >= 1`, `user_reported_progress_events >= 1`, focus
    session `focus_de7a74a1d19f` included with its user-reported outcome.
    `goals review --weekly` -> counts `goals: 2`,
    `milestones_completed_in_window >= 1`, `focus_sessions_in_window >= 1`,
    `priority_adjustments` includes `task_priority_override`.
11. Mission 13 view: `jarvis ops overview --json --goals-file <base>\
    goals.json --db <base>\tasks.db --scheduler-db <base>\scheduler.db` ->
    exit 0, `read_only: true`, `goals.available: true`,
    `goals.auto_executed: false`, `goals.auto_modified: false`,
    `goals.counts.goals_total: 2`, `pending_task_approvals: 1`,
    `goals.goals` lists both `goal_8e3d5cb00b5f` (active) and
    `goal_dd519cb13ab6`, `verified_outcomes` includes t1,
    `pending_approvals` includes w1, top-level `counts.goals_total: 2`,
    `daily_plan_today.proof_of_execution: false`. `jarvis ops briefing --json
    ...` -> `goals.available: true`, `summary.counts.goals_total: 2`,
    headline contains "goal(s)".
12. Final safety checks: `task status w1` still `APPROVAL_REQUIRED`;
    `launch_draft.txt` never created; `task status t2` and `t5` still planned
    with no receipts; `focus status` -> `active: false` ("No active focus
    session."); goal A active with 3 linked drafts, goal B with 1; `goals
    list` count 2 (no duplicates); real profile snapshot unchanged.

This proves in one real run: no auto task execution, focus sessions do not
auto-complete tasks, unverified work is never reported as verified,
self-declared verified progress is rejected, user priorities are
authoritative, evidence-backed progress is derived only from real Mission 11
receipts, reviews are read-only, and goals appear in the Mission 13
Operations Center view.

## 17. Limitations

- The goals engine is deterministic and rule-based. Default decomposition is
  a generic reviewable template (no LLM planning); real steps require a
  user-supplied custom outline. Validation flags unrealistic work but does not
  invent estimates, dates or dependencies.
- Effort-fit in priority ranking appears for candidates carrying an explicit
  `estimated_minutes` (milestones/suggested tasks with estimates). Mission 11
  draft tasks created from an accepted proposal do not themselves persist
  `estimated_minutes`, so those task candidates show `user_priority`,
  `goal_alignment`, `deadline_urgency` and (when applicable)
  `dependency_penalty` but no effort-fit factor unless effort metadata is
  present on the candidate.
- Progress is intentionally not a percentage. `reliable` and
  `progress_status` are evidence/milestone-based; trend requires at least two
  dated events and is unavailable otherwise. User-confirmed milestones and
  focus outcomes remain user-reported, never verified.
- Reviews are read-only advisory projections. Recommendations (splitting,
  rescheduling, refreshing targets, adding milestones) are not auto-applied.
  Repeated-deferral detection counts recorded deferrals of plan items, and
  staleness relies on the stored evidence timestamps with the default 14-day
  threshold (configurable on `GoalService`).
- A confirmed blocker or pending approval associated with a project/goal
  conservatively defers affected daily-plan items for that goal; resolving it
  requires explicit Mission 11 approval/task update or context change. In the
  E2E, goal B's pending approval deferred its own daily items by design.
- Each `propose_daily_plan` call records a new proposed plan (append-only
  history), and each proposal call records a new proposal; there is no
  automatic pruning. Failed focus sessions are only flagged
  `possibly_interrupted` after the stale threshold (default 12 h) and must be
  explicitly finished (optionally with `--interrupted`); no auto-close or
  auto-resume occurs.
- Mission 13 integration is additive and optional: if no goal service/store is
  configured, ops reports `goals.available: False`; a corrupt store reports
  unavailable with an error. The summary is a projection and does not replace
  Mission 11 or Mission 13 as the owners of tasks/approvals/findings.
- Performance numbers come from one Windows machine, one synthetic dataset
  and cold subprocess startup dominated by interpreter/import time; they are
  not a cross-platform guarantee.
- CLI common-option placement differs by group on purpose: goals accepts
  options before or after subcommands, focus/progress require group-level
  options before the subcommand, ops places its options after the subcommand.
- No frontend/GUI or notification/daemon was added (not requested). The only
  runtime artifact created by normal use is the goals JSON store at the
  configured path (default `<OpenJarvis home>/goals.json`).

## 18. Remaining work, rollback and preservation

Remaining work / possible follow-ups (not required by Mission 14 and not
started):

- Optional GUI/frontend views over the existing JSON outputs.
- Optional propagation of explicit task effort estimates from accepted
  proposals into task metadata so effort-fit can appear on draft-task
  priority candidates.
- Optional richer history/pruning controls for proposals/daily plans if a
  user accumulates many.

Safe rollback (no destructive git operation was used and none is needed):

- Runtime data: no existing database schema was modified. Mission 14 adds
  only `goals.json` (and its `.bak`/`.lock` siblings) at the configured goals
  path. Deleting that file removes Mission 14 state; Mission 11 `tasks.db`,
  Mission 12/16 stores and Mission 13 `scheduler.db` are untouched.
- Code rollback instructions (manual, non-destructive):
  1. delete `src/openjarvis/goals/`, `src/openjarvis/cli/goals_cmd.py` and
     `tests/goals/`;
  2. remove the `goals, focus, progress` import and the three
     `cli.add_command(...)` lines from `src/openjarvis/cli/__init__.py`;
  3. revert the additive Mission 14 blocks in the untracked Mission 13 files
     `src/openjarvis/ops/service.py` (`goal_service`/`goal_store_path`,
     `goals_summary`, `_filter_goals_for_project`, overview/briefing goals
     embedding), `src/openjarvis/ops/briefing.py` and
     `src/openjarvis/cli/ops_cmd.py` (`--goals-file`), or remove those files
     as part of a Mission 13 rollback;
  4. delete this report if the mission artifact is not wanted.
- Preservation: Mission 08-13 uncommitted/untracked work and
  `docs/architecture/OJ_MISSION_13_FINAL_REPORT.md` were preserved; no files
  were staged, committed, pushed, reset, checked out, restored or deleted
  outside the new Mission 14 files; the real `C:\Users\i7\.openjarvis` profile
  was never modified (verified by before/after snapshot in the E2E harness).

## 19. Exact PowerShell validation commands

Run from `C:\Users\i7\AppData\Local\OpenJarvis\src` in Windows PowerShell.

```powershell
# Shared test environment
$env:PYTHONPATH='C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:HF_HUB_OFFLINE='1'

# 1. New Mission 14 suite (expect: 153 passed, 1 warning)
.venv\Scripts\python.exe -m pytest tests\goals -q --no-header -p no:cacheprovider --tb=short

# 2. Mission 13 regressions (expect: 49 passed, 1 warning)
.venv\Scripts\python.exe -m pytest tests\ops -q --no-header -p no:cacheprovider --tb=short

# 3. Mission 11/12/16 + scheduler regressions (expect: 811 passed, 11 skipped)
.venv\Scripts\python.exe -m pytest tests\tasks tests\context tests\scheduler tests\memory -q --no-header -p no:cacheprovider --tb=short

# 4. Broader regressions (expect: 4496 passed, 67 skipped, 7 deselected,
#    2 pre-existing unrelated failures listed in section 15)
.venv\Scripts\python.exe -m pytest tests\security tests\cli tests\observability tests\intelligence tests\agents tests\orchestration tests\core tests\sessions tests\integration -q --no-header -p no:cacheprovider --tb=short

# 5. Re-run the real isolated-CLI E2E (expect exit 0; prints
#    "CHECKS PASSED: 139" and "E2E_OK" and writes a fresh transcript)
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\oj_m14_e2e.py

# 6. Re-run the deterministic performance harness (expect PERF_OK and perf_result.json)
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\oj_m14_perf.py

# 7. Verify report preservation and this report exist
Test-Path docs\architecture\OJ_MISSION_13_FINAL_REPORT.md
Test-Path docs\architecture\OJ_MISSION_14_FINAL_REPORT.md
```

Manual isolated smoke (optional; always use a fresh temp home and explicit
paths, never the real profile):

```powershell
$tmp = Join-Path $env:TEMP ("oj-m14-smoke-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
$env:OPENJARVIS_HOME = $tmp; $env:HOME = $tmp; $env:USERPROFILE = $tmp
$g = Join-Path $tmp 'goals.json'; $db = Join-Path $tmp 'tasks.db'; $sched = Join-Path $tmp 'scheduler.db'
.venv\Scripts\jarvis.exe goals --json --goals-file $g --db $db create "Smoke goal" --level long_term
.venv\Scripts\jarvis.exe goals --json --goals-file $g --db $db plan <GOAL_ID>
.venv\Scripts\jarvis.exe focus --json --goals-file $g --db $db start --goal <GOAL_ID>
.venv\Scripts\jarvis.exe focus --json --goals-file $g --db $db finish --outcome "note only"
.venv\Scripts\jarvis.exe progress --json --goals-file $g --db $db show <GOAL_ID>
.venv\Scripts\jarvis.exe ops overview --json --goals-file $g --db $db --scheduler-db $sched
```

Note: the automatic tests/harnesses ran with isolated temp homes and temp
stores; no claim above is made for any command that was not actually run
during this mission.

