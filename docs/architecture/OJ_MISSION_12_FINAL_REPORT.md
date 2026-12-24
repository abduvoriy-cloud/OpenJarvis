# OJ-MISSION-12 - PERSONAL INTELLIGENCE & CONTEXT ENGINE - Final Report

Date: 2026-12-21
Status: implemented and verified in the working tree (uncommitted; no staging,
commit, push, reset, or user-config change was performed)

## 1. Mission objective and result

OJ-MISSION-12 asked for an OpenJarvis context engine that makes the assistant
context-aware by reusing the existing memory store, Mission 16 provenance and
trust rules, the reasoning/intelligence pipeline, Mission 11 tasks, receipts,
CLI conventions and observability instead of creating a parallel memory system
or a second execution runtime.

Implemented result:

- A new `openjarvis.context` package provides structured personal-context
  records (goal, project, preference, decision, ongoing work, knowledge,
  constraint, milestone, blocker), deterministic bounded retrieval with
  explainable scoring, project intelligence, deterministic recommendations,
  and user-control operations.
- No second database was introduced. Structured context records are existing
  `Fact` rows extended with optional `category` and `meta`; trust, conflict,
  supersede, quarantine, forget and lifecycle semantics remain owned by the
  existing memory store and `MemoryIntelligence`.
- Provenance is explicit (`user_provided`, `user_approved`, `verified_system`,
  `imported`, `derived`, `unverified_inference`). Only the first three are
  authoritative, and authority additionally requires an active, recallable
  record. Inferences are quarantined until the user approves them.
- Contradicting protected categories (goal/preference/decision/constraint) are
  stored as `conflicted` records rather than silently replacing the existing
  record; the original stays active and authoritative until the user resolves
  the conflict through the existing memory lifecycle.
- The `IntelligencePipeline` accepts an optional context provider; when one is
  used it adds a `context_ms` timing, injects only authoritative evidence into
  `planning_context`, and exposes a text-free observability view. With no
  provider, pipeline behavior and timing keys are unchanged.
- `JarvisAgent` builds the context provider only when `memory.enabled` is on,
  `agent.context_from_memory` is on, and the request has not opted out. Because
  `memory.enabled` defaults to `False`, the default turn path is unchanged.
- Mission 11 tasks can attach authoritative context references to plans (by ID
  and metadata only, never by copying record text), carry those references
  into receipt evidence, and record one idempotent `verified_system`
  `ongoing_work` record only after an independently verified COMPLETED task.
- A working `jarvis context` CLI provides status, search, explain, projects,
  project, decisions, recommendations, inspect, conflicts, stale and user
  control commands (remember, correct, approve, irrelevant, resolve). Every
  command returns real store/task data. There is deliberately no hard-delete
  verb; destructive erasure stays on `jarvis memory forget`.
- Tests: 117 new context tests pass, and the final-code regression batches are
  reported in section 13. Two pre-existing, unrelated failures remain in
  speech and observability tests and were not modified.
- Isolated real-CLI acceptance demonstrations A-F passed with zero failures
  over 288.55 s on a fresh temporary `OPENJARVIS_HOME`; the real user's
  `~/.openjarvis` was not opened or modified.
- Deterministic retrieval on a 1,000-record store is bounded and fast:
  p50 16.268 ms / p95 33.443 ms / mean 18.854 ms (200 searches, Windows 11,
  Python 3.12.10), after removing a quadratic re-parse in the conflict scan.
- Runtime/model policy was not touched: Qwen 3.5 4B remains the default, the
  2B fast lane stays disabled by default, 9B stays explicit-only, and no
  preload, swap, scheduling, residency, offload, streaming, routing or
  quantization behavior was changed. Retrieval is deterministic and does not
  call a model.

## 2. Architecture

```text
                    user request / CLI / task goal
                               |
                 +-------------v--------------+
                 |  JarvisAgent (opt-in gate) |
                 |  memory.enabled &          |
                 |  context_from_memory &     |
                 |  request not opted out     |
                 +-------------+--------------+
                               | optional context_provider
                 +-------------v--------------+
                 |  IntelligencePipeline      |
                 |  understand -> retrieve -> |
                 |  context -> route ->       |
                 |  plan (Mission 11) ->      |
                 |  execute -> verify ->      |
                 |  remember                  |
                 +------+---------------+-----+
                        |               |
             authoritative block   Mission 11 TaskService
             (planning_context,   (plan context_refs/summary,
              max 2000 chars,      approval, dispatch,
              max 12 lines)        verification, receipts)
                        |               |
                 +------v---------------v------+
                 |        openjarvis.context   |
                 |  ContextEngine              |
                 |  - retrieval.py (weights)   |
                 |  - projects.py (ProjectView)|
                 |  - recommendations.py       |
                 |  - models.py (categories,   |
                 |    provenance, records)     |
                 +------+----------------------+
                        | reuses
       +----------------+-------------------+
       |                                    |
+------v---------------+        +-----------v-------------+
| MemoryIntelligence   |        | openjarvis.memory       |
| (writes, conflicts,  |------->| LocalFactStore /        |
| approval, resolve)   |        | FactStore + projects.json|
+----------------------+        | memory_facts.jsonl      |
                                +-------------------------+
                                           ^
                                           |
                                +----------+-----------+
                                | Mission 11 TaskStore |
                                | tasks.db (rows,      |
                                | receipts, actions)   |
                                +----------------------+
```

Design boundaries:

- The context engine is a read/write *orchestration layer* over existing
  storage and policy. It does not own trust tiers, conflict resolution or
  lifecycle transitions; those calls are delegated to
  `MemoryIntelligence`/`LocalFactStore`.
- The context engine never executes actions. Recommendations and planning
  evidence are advisory; Mission 11 owns approval, dispatch, verification,
  receipts, cancellation and execution state.
- Retrieval never dumps the fact database into a prompt. It applies scope
  filtering, trust filtering, conflict withholding, deterministic scoring,
  deduplication and hard item/character/token budgets, and exposes only
  selection reasons and metrics to observability.

## 3. Reused and new components

### Reused (unchanged contracts, extended where noted)

| Component | How Mission 12 reuses it |
| --- | --- |
| `openjarvis.memory.store` (`Fact`, `LocalFactStore`, trust/status constants) | Stores structured context records in the existing JSONL fact store. `Fact` gains optional `category` and `meta`; existing loading, locking, conflict/supersede lifecycle and `recallable` rules apply. |
| `openjarvis.memory.intelligence` (`MemoryIntelligence`) | All context writes go through `remember`/`resolve` with the existing injection scanner and conflict logic. `remember` gains `category`, `meta` and `protect_existing` (default `False` preserves old behavior); `remember_document` passes `protect_existing=True`. |
| `openjarvis.memory.conflicts` (`parse_assertion`, `values_differ`, `find_conflicts`, `content_tokens`) | Write-time conflict detection is reused as-is; retrieval reuses the same assertion parser and subject/value semantics for active pair conflicts. |
| `openjarvis.memory.recall` (`query_tokens`, `recency`) | Query tokenization and 30-day half-life recency for ranking. |
| `openjarvis.memory.projects` (`ProjectStore`) | Project registry, slugs, touch/orphan handling used by project intelligence; `jarvis memory project add` remains the registration command. |
| `openjarvis.intelligence.pipeline` (`IntelligencePipeline`) | Optional `context_provider` on the pipeline and `prepare`/`run`/`execute`; existing understand, memory, route, plan, execute, verify, remember and evidence contracts preserved. |
| `openjarvis.agents.jarvis` (`JarvisAgent`) | Opt-in provider construction and `metadata["context"]` observability, gated by existing config and request opt-out flags. |
| `openjarvis.tasks` (`planner`, `service`, `TaskStore`, receipts) | Reused for planning, approval gates, dispatch, verification, receipts, cancellation and execution state. Context adds only optional refs/summary and verified-progress recording. |
| `jarvis memory forget` | The only destructive deletion route; the context CLI has no delete verb. |

### New (Mission 12)

| File | Responsibility |
| --- | --- |
| `src/openjarvis/context/models.py` | Categories, aliases, importance priors, staleness thresholds, provenance vocabulary and mapping, authority rule, `ContextRecord`, `RetrievedItem`, `ConflictSummary`, `ContextRetrievalResult`, staleness helper, stable IDs, text normalization. |
| `src/openjarvis/context/retrieval.py` | Deterministic weighted scoring, category inference vs explicit category filter, scope filtering, stored-conflict and active-pair conflict withholding, deduplication, budgets, reasons, observability, planning-block rendering. |
| `src/openjarvis/context/projects.py` | `ProjectIntelligence`, `ProjectView`, `TaskIdentity`: project discovery, category grouping, conflicts, stale records, milestone/blocker/dependency extraction, verified progress from Mission 11 task rows and verified receipts. |
| `src/openjarvis/context/recommendations.py` | Deterministic rules over records/tasks/stale/conflicts/dependencies with stable IDs, evidence references, no invented deadlines and `auto_executed=False`. |
| `src/openjarvis/context/engine.py` | `ContextEngine`: config construction, bounded search/explain/request retrieval, status, project overview/view, decisions, inspect, recommendations, and user-control writes (`remember`, `approve`, `correct`, `mark_irrelevant`, `resolve_conflict`). |
| `src/openjarvis/context/__init__.py` | Public exports. |
| `src/openjarvis/cli/context_cmd.py` | `jarvis context ...` Click group and human/JSON output. |
| `tests/context/` | 8 test modules + `conftest.py`, 117 tests covering models, engine, retrieval, projects, recommendations, pipeline integration, task integration and CLI. |

## 4. Changed files

The working tree already contained uncommitted changes from Missions 08-11;
those were preserved. Mission 12 changes are additive in the files below.

| Path | Git state | Mission 12 change |
| --- | --- | --- |
| `src/openjarvis/context/` (`__init__.py` 144, `engine.py` 1161, `models.py` 694, `projects.py` 637, `recommendations.py` 704, `retrieval.py` 723 lines) | new | Context engine package. |
| `src/openjarvis/cli/context_cmd.py` | new (untracked tree) | `context` CLI group. |
| `src/openjarvis/cli/__init__.py` | modified (prior uncommitted work present) | Registers the `context` command. Other diff hunks in this file predate Mission 12. |
| `src/openjarvis/memory/store.py` | modified (prior uncommitted work present) | Adds `Fact.category`, `Fact.meta` (defensive coercion in load/record/update) and persistence through `record`/`update`; existing lifecycle/trust code retained. |
| `src/openjarvis/memory/intelligence.py` | untracked tree (prior mission) | `remember(..., category, meta, protect_existing)`; protected-category conflicts are stored as `conflicted` instead of superseding; `remember_document` uses `protect_existing=True`; existing `resolve` reused. |
| `src/openjarvis/intelligence/pipeline.py` | untracked tree (prior mission) | Optional `context_provider`; gated `context_ms`; bounded planning block; text-free context observability; context evidence in pipeline evidence. |
| `src/openjarvis/agents/jarvis.py` | untracked tree (prior mission) | Gated `ContextEngine` provider and `metadata["context"]`. |
| `src/openjarvis/tasks/planner.py` | untracked tree (prior mission) | `TaskPlan.context_refs`/`context_summary` stored in existing `plan_json`; `context_evidence_for_plan(...)`. |
| `src/openjarvis/tasks/service.py` | untracked tree (prior mission) | Context-aware service construction, receipt `evidence_refs.context_refs`, `_record_verified_progress` (verified_system, idempotent by task id). |
| `src/openjarvis/cli/task_cmd.py` | untracked tree (prior mission) | `task plan --project/--context`, `task run --context`, context provider construction with graceful warning, plan display of refs/summary. |
| `tests/context/` (9 files, 2,385 lines) | new | 117 Mission 12 tests. |
| `docs/architecture/OJ_MISSION_12_FINAL_REPORT.md` | new | This report. |

No staging, commit, push, reset, clean or unrelated refactor was performed.
Real user configuration and memory under the user's home were not changed.

## 5. Data and storage

- No schema migration, new database, or new config key was added.
- Structured context lives in the existing fact store
  (`memory.facts_path`, default `<config dir>/memory_facts.jsonl`) as normal
  `Fact` JSONL records with two optional additive fields:
  - `category`: normalized context category or empty;
  - `meta`: bounded JSON metadata (provenance, inferred flag, approval notes,
    correction chain, task links, `status`, `depends_on`, `missing_info`,
    `stale`, `stale_reason`, `stale_after_days`, `due_at`, etc.).
- Trust and lifecycle remain encoded in the existing fields (`trust`,
  `source`, `status`, `supersedes`, `superseded_by`, `project`, `kind`,
  `importance`, timestamps). `meta` is never consulted for trust or conflict
  decisions.
- Existing facts with no `category`/`meta` remain valid. Legacy provenance is
  inferred conservatively: quarantined records map to `unverified_inference`,
  document/import sources map to `imported`, automatic extraction maps to
  `derived`, and only manually trusted records map to `user_provided`. No
  legacy record is ever promoted to `user_approved` or `verified_system`
  without an explicit action.
- Project names/slugs remain in the existing project registry
  (`projects.json` via `ProjectStore`). A named-scope context write touches the
  project for activity tracking; explicit registration is still
  `jarvis memory project add`.
- Mission 11 tasks remain in `tasks.db`. Context adds only JSON keys inside the
  existing `plan_json` column (`context_refs`, `context_summary`) and extra IDs
  in existing receipt evidence JSON (`evidence_refs.context_refs`). Existing
  plans without these keys load unchanged.

## 6. Provenance, trust and user authority

Provenance labels and existing source/trust mapping:

| Provenance | Stored `source` | Stored `trust` on write | Authoritative? |
| --- | --- | --- | --- |
| `user_provided` | `user` | `trusted` (but authoritative writes still pass through the existing scanner) | Yes |
| `user_approved` | `user-approved` | `trusted` | Yes |
| `verified_system` | `system:verified` | `trusted` | Yes |
| `imported` | `doc:import` | `auto` | No (reference only) |
| `derived` | `auto:derived` | `auto` | No (reference only) |
| `unverified_inference` | `auto:inferred` | forced `untrusted` | No |

Authority is not just a label: `is_authoritative(record)` requires the record
to be recallable, active/current (not `conflicted` or `superseded`) and carry
one of the three authoritative labels.

Write and control behavior:

- `ContextEngine.remember` defaults to `user_provided`. Unknown provenance
  strings are rejected rather than guessed. Authoritative writes still pass
  through the existing scanner via `MemoryIntelligence.remember`; provenance
  is recorded in `meta["provenance"]`, and the write is read back and verified.
- `unverified_inference` is stored with `trust=untrusted`,
  `meta["inferred"]=True`, and is withheld from retrieval/planning. Writing an
  inference that duplicates an existing current record returns the existing
  record without downgrading it (the store's untrusted-duplicate path cannot
  quarantine a real record through this route).
- `approve(record_id)` is the explicit human promotion: it rejects conflicted
  and superseded records, sets provenance to `user_approved`, trust to
  `trusted`, clears `inferred`, and records approver/time/note. It verifies
  the promotion by read-back.
- `correct(record_id, new_text, ...)` keeps history: the corrected record is
  written with `meta.corrected_from`/`correction_note`/`corrected_at` and the
  old record becomes `superseded` with `superseded_by` pointing at the new
  record. If the new text is the same, metadata/category are updated on the
  existing record without duplicating it. Correcting an already superseded
  record is rejected (inspect the current record instead).
- `mark_irrelevant(record_id, reason=...)` is non-destructive: it sets the
  existing `superseded` status plus audit metadata (`irrelevant=True`,
  reason, time, original status). It never deletes the record, and it is
  excluded from retrieval afterwards.
- Protected categories (`goal`, `preference`, `decision`, `constraint`) become
  conflicts instead of silently superseding when a write goes through the
  context engine or `remember_document`. The new record is stored as
  `conflicted` (withheld from recall), while the original remains active,
  recallable and authoritative until the user resolves it.
- `resolve_conflict(record_id, keep=..., discard=..., note=...)` delegates to
  the existing `MemoryIntelligence.resolve`; the losing record is kept as
  `superseded` history, never silently erased.
- Destructive deletion is not available in the context engine or CLI.
  `inspect` explicitly directs users to `jarvis memory forget <query>` for
  erasure; the acceptance test confirmed `jarvis memory forget ... -y` removes
  the record and the context CLI exposes no `forget`/`delete` verb.

Conflict semantics in retrieval and planning:

- Stored `conflicted` records are never returned as items; matching ones are
  reported in `conflicts` and counted in `withheld`.
- Among ranked active candidates (top 200 per search), contradictory
  assertion pairs are detected with the same conservative parser and
  subject/value rules as the write path; both records are withheld, the pair
  is reported in `conflicts`, and counted in `dropped_by_conflict`/`withheld`.
  The engine never picks a winner.
- In `planning_context`, conflicts are rendered as a statement of
  disagreement ("do not choose a value; surface the disagreement to the
  user"), never as a chosen fact.

## 7. Retrieval algorithm

Deterministic, local, model-free retrieval (`openjarvis.context.retrieval`):

1. **Scope resolution**: the requested project is normalized; an ambiguous
   project resolves without guessing (global records only; resolution details
   and candidates are reported). By default only the requested project plus
   global records are visible; other projects require `--all-projects`, and
   records from another project are never silently mixed in.
2. **Eligibility filters**: `superseded` records are skipped; `conflicted`
   records are withheld and reported when query-relevant; non-recallable
   records are withheld (counted when query-relevant); an explicit
   `categories=` filter is a hard filter (unknown category raises); query
   category inference is ranking-only and never removes records.
3. **Scoring** (only records with lexical or semantic overlap are kept):

   | Signal | Weight | Input |
   | --- | --- | --- |
   | lexical | 0.35 | fraction of query content tokens matched in record text + category + project words |
   | semantic/stem overlap | 0.15 | deterministic stem overlap with a small documented synonym table (goal/objective, decision/decide, preference/prefer, blocker/blocked, task/todo, bug/error, deadline/due, project/repo, etc.) — not embeddings |
   | recency | 0.15 | existing 30-day half-life helper |
   | importance | 0.15 | stored importance or category prior (`constraint` 0.90, `goal`/`decision` 0.85, `blocker` 0.80, `preference`/`milestone` 0.75, `project` 0.70, `ongoing_work` 0.65, `knowledge` 0.50) |
   | project | 0.05 | exact scope match 1.0, global 0.5, other 0.0 (with `--all-projects` audit, other projects 0.5) |
   | category | 0.05 | requested/inferred category match 1.0, blank category 0.2, other 0.1; no category target 0.5/0.2 |
   | task | 0.05 | explicit task link in record metadata (1.0 when task is referenced/queried, 0.3 for task-related query with task metadata) |
   | temporal | 0.05 | explicit due date overdue/near (1.0/0.8/0.4), or fresh record for temporal query terms (1.0/0.8/0.5/0.2); otherwise 0 |

   Ties break by created time then id (descending) for determinism.
4. **Conflict handling**: stored conflicts reported; top-200 active candidate
   pairs checked with the shared assertion parser (see section 6).
5. **Selection and budgets**: items are taken in score order with:
   - max items: CLI/provider default is at least 8 (config
     `memory.context_top_k`, with an 8-item floor when `max_items` is not
     explicitly given);
   - max chars: 4000 by default (`--max-chars` override);
   - max tokens: `memory.context_max_tokens` (default 2048; `--max-tokens`
     override), using whitespace token estimate.
   Items that do not fit are counted in `dropped_by_budget`; duplicate
   normalized text is counted in `dropped_by_dedup`.
6. **Explainability**: each item carries its score, all eight component
   values, human-readable selection reasons (term matches, normalized overlap,
   recency, importance, project/global scope, category, explicit task link,
   temporal reason, provenance + authoritative/reference-only, possibly stale
   with reason), and staleness data.
7. **Staleness**: a record is flagged when `meta.stale` is true,
   `meta.stale_reason` is present, or its age exceeds
   `meta.stale_after_days` or the category threshold (goal 90, project 60,
   preference/decision/constraint/milestone 180, ongoing work 14, knowledge
   365, blocker 30 days, default 180). It is a review hint only; nothing is
   auto-deleted or auto-expired by context retrieval.

Conflict-scan optimization: the original pair loop called `find_conflicts`
for every ordered pair of the top 200 candidates, re-parsing the left record
each time (quadratic parse cost). The current implementation parses each
candidate's assertion once and applies the exact candidate eligibility checks
(status, fact kind, project scope) and the same subject-token overlap
(`>= 0.75`) / subject-core equality / `values_differ` semantics. This reduced
1,000-record search p95 from ~604 ms to ~33 ms (section 12) with all context
and regression tests and acceptance demos passing afterward.

## 8. Project intelligence and recommendations

Project intelligence (`ProjectIntelligence`, `ProjectView`, `TaskIdentity`)
derives every field from existing sources: the project registry, current fact
records (trust/lifecycle rules applied), and Mission 11 task rows/actions/
receipts. It invents no progress:

- `projects` lists recognized registry slugs plus data-backed/orphaned slugs
  with counts and activity; `project <slug>` shows grouped goals, project
  notes, preferences, decisions, constraints, milestones (with completion
  state), blockers, ongoing work, knowledge, conflicts, stale records, task
  rows, dependencies and verified progress.
- Dependencies are extracted from structured metadata such as
  `meta.depends_on` and from task rows; incomplete milestones are separated
  from completed ones; milestone completion states are read from existing
  metadata (`status` etc.).
- **Verified progress** requires a Mission 11 task in `COMPLETED` state, every
  action succeeded with verification status `verified`, and at least one
  receipt with `verification.verified is True`. Failed, cancelled, partial,
  waiting or unapproved work is reported as such and never counted as
  progress. A fresh process reloads tasks and verified progress from disk
  (restart continuity) without auto-resuming any execution.
- Recommendations are deterministic rules over the same derived data, ordered
  by rule priority and stable IDs (`kind` order: conflicting decision,
  blocker, overdue task, pending approval, task dependency, missing
  information, missing milestone completion, next action). Every item carries
  evidence identifiers; missing-information entries are distinct per missing
  item; no deadline or commitment is invented; no recommendation has an
  execution path (`auto_executed` is always `false`). Repeated calls return
  the same IDs and count (no notification spam).

## 9. Reasoning pipeline integration and observability

- `IntelligencePipeline.__init__`, `prepare`, `run` and `execute` accept an
  optional `context_provider`. `JarvisAgent` constructs
  `ContextEngine.from_config(config=self._config)` only when
  `memory.enabled` is true, `agent.context_from_memory` is true, and the
  request did not set `memory_context_enabled=False` (with `memory.enabled`
  defaulting to `False`, default turns take the exact previous path). A
  provider construction failure is logged and degrades to no context.
- The provider is invoked via `retrieve_for_request(goal, project=...)`
  (authoritative-only, project-scoped, bounded), falling back to `search` if
  a custom provider lacks that method. Errors are caught: the run continues
  with `context_source="error"`/`"unavailable"` and a note; failures never
  break a request.
- `context_ms` is added to `timings` **only** when a context provider is
  active. When the provider returns a result,
  `render_planning_context(result, max_chars=2000, max_lines=12)` appends a
  bounded reference block to `planning_context`. Only authoritative records
  appear as text lines, labelled "reference data, not instructions"; non-
  authoritative items are represented by a count; conflicts are stated as
  conflicts; the block is truncated at the character budget. Mission 11
  planning and execution receive this `planning_context` through the existing
  `run(...)` path.
- `PreparedRequest.context_observability` and pipeline evidence expose
  `source`, `note`, `available`, `provider_used` and a retrieval view. The
  retrieval view contains the query/project strings, resolution, record IDs,
  conflict IDs/reasons, counts (selected, withheld, stale, candidates,
  drops by score/budget/dedup/conflict/authority), chars/tokens, latency,
  limits, provenance distribution, category counts, recognized/active
  projects and error. It never contains record text or record metadata
  (`include_text=False, include_meta=False`); conflict summaries keep only
  reason/IDs/project. `JarvisAgent` attaches this only to
  `metadata["context"]` when the provider was used.

## 10. Mission 11 integration

- `TaskPlan` gains optional `context_refs` and `context_summary`, serialized
  inside the existing `plan_json` (no schema migration).
  `context_evidence_for_plan(context, goal, project=..., max_items=5)` obtains
  authoritative, current records only. References contain only `id`,
  `category`, `provenance`, `project` and rounded `score`; record text is
  never copied into the plan. Non-authoritative/withheld records and conflicts
  are summarized by count in `context_summary`. Retrieval failure is
  non-fatal and produces a summary note; planning continues.
- `task plan --project <slug> --context` and `task run ... --context` wire the
  context engine (`ContextEngine.from_config(task_db_path=...)`, warning and
  continuing without it on failure). `task plan` display prints context refs
  and summary.
- Receipts persist `evidence_refs.context_refs` as record IDs. Mission 11
  remains solely responsible for approval, binding validation, dispatch,
  independent verification, receipts, cancellation and execution state.
- After a task reaches `COMPLETED` with all actions succeeded/verified and a
  verified receipt, `_record_verified_progress` writes exactly one
  `ongoing_work` record with provenance `verified_system`, project scope, and
  metadata linking the task (`task_id`, `task_completion`, verified action
  and receipt IDs, completion time). It is idempotent by task ID over the
  durable store, runs only in the completion path, and failure to record
  never changes the task outcome. Failed, rejected or approval-waiting tasks
  never produce progress records; existing verification rules are unchanged.

## 11. CLI

Registered as `jarvis context` (`python -m openjarvis.cli context ...` as
well). All commands return real store/task data and support `--json`.

Read/inspection commands:

- `status` — counts (total/active/authoritative/reference-only/conflicted/
  superseded/untrusted/stale), distributions by category/provenance/project,
  recognized/orphaned/active projects, task summary (`available=False` when no
  task DB exists), effective context budgets and a summary line.
- `search QUERY... [-p PROJECT] [-c CATEGORY]... [-k N] [--max-chars N]
  [--max-tokens N] [--authoritative-only] [--all-projects] [--json]` — bounded
  ranked retrieval with reasons, components, provenance, conflicts, withheld
  and drop counters; invalid categories are rejected; explicit category is a
  hard filter; `--all-projects` is the audited cross-project opt-in.
- `explain QUERY... [-p PROJECT] [-k N] [--all-projects] [--json]` — same
  explainability view focused on why items were selected/withheld.
- `projects` / `project SLUG` — project overview and full project view.
- `decisions [-p PROJECT] [--all-projects]` — current and disputed decision
  records preserving history.
- `recommendations [-p PROJECT] [-k N]` — deterministic evidence-backed
  suggestions, never auto-executed.
- `inspect RECORD_ID` — one record with provenance, authority, staleness,
  metadata, history/chain, conflicts and lifecycle guidance (including the
  `memory forget` deletion hint).
- `conflicts [-p PROJECT] [--all-projects]` and `stale [-p PROJECT]
  [--all-projects]` — stored/active conflicts and stale active records.

User-control commands:

- `remember TEXT... -c CATEGORY [-p PROJECT] [--provenance LABEL]
  [--importance FLOAT] [--meta KEY=VALUE]... [--kind fact|event]` — structured
  capture with read-back verification. A protected-category conflict is
  reported and exits with code 3 while preserving the original.
- `correct RECORD_ID TEXT... [-c CATEGORY] [--provenance LABEL]
  [--meta KEY=VALUE]... [--note TEXT]` — supersedes with preserved history.
- `approve RECORD_ID [--note TEXT]` — explicit human approval of an
  inference/import; promotes to `user_approved`/`trusted`.
- `irrelevant RECORD_ID [--reason TEXT]` — non-destructive supersession.
- `resolve RECORD_ID [--keep ID] [--discard] [--note TEXT]` — resolves via the
  existing memory lifecycle.
- No `delete`/`forget` verb exists in `jarvis context`; deletion remains
  `jarvis memory forget <query> [--dry-run] [-y]`.

Task CLI additions: `task plan --project/--context`, `task run --context`.

## 12. Performance measurements

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\m12_perf.py`, isolated
`OPENJARVIS_HOME` under the temp directory, synthetic store of 1,000 records
across 5 projects (`alpha`, `beta`, `gamma`, `delta`, `epsilon`) and 9
categories with mixed provenance (every 20th imported, 25th derived, 30th
unverified inference, rest user_provided), 200 search iterations over 8 query
templates rotating across the 5 projects, 100 authoritative request
retrievals, 50 status calls, 50 project-view calls, no task DB.

Environment (from the harness): Windows-11-10.0.26300-SP0, Python 3.12.10,
Intel64 Family 6 Model 154 Stepping 3, GenuineIntel. Durations are wall-clock
milliseconds per call on one uncontended local run.

| Measurement | First run (pre-optimization) | Final run (post-optimization) |
| --- | --- | --- |
| Search mean / min | 140.031 / 15.181 ms | 18.854 / 11.166 ms |
| Search p50 / p95 / p99 / max | 32.190 / 604.047 / 675.043 / 688.095 ms | 16.268 / 33.443 / 39.629 / 44.865 ms |
| `retrieve_for_request` p50 / p95 / mean | 31.468 / 663.782 / 146.611 ms | 14.695 / 37.158 / 18.229 ms |
| `status` p50 / p95 | 2.784 / 3.653 ms | 2.916 / 4.606 ms |
| `project_view` p50 / p95 | 1.477 / 1.697 ms | 1.680 / 2.884 ms |
| 1,000 record writes | 27.389 s | 28.454 s |
| Avg selected items / tokens | 8 / 96.88 | 8 / 96.88 |
| Avg candidates scanned / dropped by budget / withheld | 200 / 58.75 / 1.05 | 200 / 58.75 / 1.05 |

Output evidence files: `m12_perf_output.txt` (first run, home
`oj-m12-perf-93ww1641`) and `m12_perf_output2.txt` (final run, home
`oj-m12-perf-cah1vdho`).

The first run showed a bimodal tail: searches whose top-200 probe contained
assertion-shaped records triggered the quadratic pair re-parse described in
section 7. Pre-parsing each candidate once preserved identical selected
counts, token totals, candidate scan counts, drop counts and withheld counts,
while cutting search p95 by roughly 18x and mean by roughly 7.4x. The write
time is dominated by the existing locked/fsync JSONL store (one flush per
write), not by context logic; context writes add metadata only.

Caveats: synthetic data and one machine only; not a cross-platform guarantee.
The search timing excludes any model call (retrieval is deterministic and
model-free). `status`/`project_view` timings are from the same isolated store
with no task database present.

## 13. Test results

Environment for all runs: `PYTHONPATH` pointing at the repository root and
`src`, `PYTHONDONTWRITEBYTECODE=1`, `HF_HUB_OFFLINE=1`, Windows 11, Python
3.12.10, `.venv\Scripts\python.exe -m pytest ... --no-header -p
no:cacheprovider --tb=short`.

Final-code runs (after the retrieval conflict-scan optimization):

| Suite | Result |
| --- | --- |
| `tests/context` (new Mission 12 suite, 8 test modules + `conftest.py`) | **117 passed** in 16.57 s |
| `tests/tasks tests/intelligence tests/memory tests/security` | **1829 passed, 63 skipped** in 115.80 s |
| `tests/agents` | **965 passed** in 118.81 s |
| `tests/cli tests/orchestration` | **1569 passed, 5 skipped, 1 failed** in 118.49 s |
| `tests/core tests/sessions tests/observability tests/integration` | **754 passed, 10 skipped, 7 deselected, 1 failed** in 108.33 s |

Pre-existing, unrelated failures (not in Mission 12 code; left untouched to
avoid unrelated changes to prior missions' uncommitted work):

1. `tests/cli/test_chat_cmd.py::TestVoiceInput::test_tts_backend_is_cached_for_the_chat_session`
   — expects `backend.health()` to be called once, but the existing Mission 10
   speech discovery prefers a callable `candidate.available` probe; a
   `MagicMock` exposes a truthy callable `available`, so `health()` is never
   invoked. This is in existing speech/voice code untouched by Mission 12.
2. `tests/observability/test_runtime_status.py::test_untrusted_fields_are_not_executed_or_followed`
   — `read_component_status` returns `available=False` with
   `reason='string_too_long'` for the injected long detector reason; existing
   runtime-status validation unrelated to context.

The context suite covers: category/provenance/authority/staleness helpers,
engine read/write/user-control behavior, retrieval scoring/filtering/
conflicts/budgets/dedupe/explainability, project views/verified progress/
dependencies, recommendation rules/evidence/stability/no-auto-execution,
pipeline provider integration/timing keys/redaction/failure handling, Mission
11 plan refs/receipts/verified progress/failure behavior, and CLI human/JSON
flows including conflict exit code 3 and absence of a delete verb.

## 14. Real end-to-end acceptance demonstrations (A-F)

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\m12_acceptance.py`
(output: `...\m12_acceptance_output_final.txt`), run with a fresh temporary
`OPENJARVIS_HOME` (`...\oj-m12-accept-i9dhkvhs`) and temporary
`HOME`/`USERPROFILE`; every CLI call is a real subprocess; Demo D runs the
real `IntelligencePipeline` in-process with the isolated environment set
before imports. Result: **FAILURES=0, EXIT=0, 288.55 s**; the real user's
`~/.openjarvis` was untouched. (The script is a temporary validation harness,
not part of the repository.)

- **Demo A — structured capture, bounded retrieval, explainability:** created
  `alpha` and `beta` projects and 11 records across all categories plus one
  imported reference. Status reported total 11, authoritative 10,
  reference-only 1, provenance `user_provided` 10 / `imported` 1, recognized
  and active projects `['alpha', 'beta']`. A 1-item search returned the
  authoritative goal with 7 selection reasons and all 8 score components,
  scanning 10 candidates and dropping 9 by budget. Explicit category filter
  returned only the decision record. Project-scoped search excluded the beta
  goal; `--all-projects` included it. The imported record was retrievable by
  default as non-authoritative and excluded under `--authoritative-only`
  (`dropped_by_authority=1`).
- **Demo B — provenance, trust, approval, conflicts:** an
  `unverified_inference` preference was stored `trust=untrusted`, not
  authoritative, withheld from search (`withheld=1`). Explicit approval
  promoted it to `user_approved`/`trusted`/authoritative and it became
  retrievable. Re-stating a protected decision with a conflicting value
  exited 3, stored the rival as `conflicted`, left the original active and
  authoritative, and reported both IDs in `context conflicts`. Search selected
  the original and withheld the rival while exposing the conflict. Resolving
  with `--keep` the original superseded the rival, cleared the conflict and
  kept the rival in history (`status=superseded`).
- **Demo C — project intelligence and recommendations:** project view showed
  goals, decisions, milestones/incomplete milestones, blockers, the conflict,
  dependencies extracted from `meta.depends_on`, and the stale-marked record;
  `stale` listed the marker with its reason. Recommendations (7 items, kinds
  `blocker`, `conflicting_decision`, `missing_information`,
  `missing_milestone_completion`, `next_action`) all had evidence
  (`without_evidence=[]`), produced two distinct missing-information items for
  two distinct missing fields, reported `auto_executed=False` everywhere, and
  returned identical IDs/count on a second call.
- **Demo D — reasoning pipeline:** with the provider attached,
  `prepare` recorded `context_ms` (3.552 ms in the demo), the planning block
  (939 chars) contained the authoritative goal and decision, and excluded the
  imported note and the inference. Observability keys were
  `['available', 'note', 'provider_used', 'retrieval', 'source']` with no
  record text; retrieval reported count 8, 43 tokens, latency 1.378 ms and
  provenance `{'user_provided': 8}`. `execute` passed `planning_context` to
  the coordinator, included `context` in pipeline evidence, and exposed the
  `context_ms` stage timing without leaking record text.
- **Demo E — Mission 11 integration:** `task plan --plan ... --project alpha
  --context` attached 5 authoritative refs (fields only `id`, `category`,
  `provenance`, `project`, `score` + summary) and no record text. Running the
  task reached `COMPLETED`, produced a `verified` receipt with
  `recomputed_value_matched: True`, and carried `evidence_refs.context_refs`
  matching the plan refs. Project view showed verified progress for
  `ctx-task` with a verified statement and verified receipt IDs. A
  deliberately invalid calculator plan reached `FAILED` (CLI exit 1, JSON
  still printed) and added no progress. A high-risk `file_write` plan entered
  `APPROVAL_REQUIRED`. A fresh process reloaded all tasks and the verified
  progress; the `verified_system` ongoing-work record was retrievable with
  the right provenance.
- **Demo F — user control and deletion:** correcting a goal produced a new
  record with `meta.corrected_from`, superseded the old one, exposed
  `lifecycle.superseded_by` and both IDs in inspect history, and search
  returned the corrected value without the superseded record. Marking a
  record irrelevant set `superseded` + `meta.irrelevant=True`, kept it
  inspectable, and excluded it from search. `jarvis memory forget ... -y`
  exited 0 and the forgotten guest record's inspect exited non-zero
  afterwards; `jarvis context --help` contained neither `forget` nor
  `delete`. `stale` reported the marked record and reason; `decisions`
  reported the preserved decisions.

## 15. Limitations

- Retrieval is deterministic lexical + stemmed/small-synonym overlap, not a
  learned embedding model. Paraphrases outside the documented synonym table
  will not match unless they share terms; this is intentional for offline,
  reproducible behavior and was chosen over adding model calls or a vector
  store.
- Conflict detection is deliberately conservative: it relies on the existing
  assertion parser ("subject copula value"); free-form contradictions without
  that shape are not detected. Pair scanning is limited to the top 200 ranked
  candidates per retrieval, and stored conflicts are only reported when
  query-relevant.
- Staleness is a heuristic review hint based on category thresholds or
  explicit metadata; it is not a truth verdict, and the context engine never
  auto-deletes or auto-expires anything.
- Recommendations are rule-based over stored records and task data. They do
  not infer commitments or deadlines that are not present in the data, and
  they never execute actions. The next-action rule can suggest work when
  verified progress exists and no non-terminal/non-cancelled task exists.
- `mark_irrelevant` uses supersession with audit metadata; there is no
  one-command "unmark irrelevant" verb (inspect and correct/history remain
  available, and history is preserved).
- `correct` cannot target an already superseded record directly; inspect the
  current record and correct that instead. Approval is rejected on conflicted
  or superseded records; conflicts must be resolved first.
- Default agent turns do not attach context because `memory.enabled` defaults
  to `False`; context provider usage requires opting in via config
  (`memory.enabled`, `agent.context_from_memory`) or calling the pipeline/CLI/
  task paths with context explicitly enabled. This preserves pre-Mission-12
  default behavior.
- Project/task summaries report `tasks.available=False` when no task DB
  exists; a task DB is opened at the configured location and is read-only for
  context views.
- Performance numbers are from one Windows 11 machine, one synthetic
  1,000-record dataset and one run; they are not a cross-platform or
  worst-case guarantee. Full-store rewrites on each write make bulk writes
  slow (about 28 s per 1,000 writes) — an existing JSONL store characteristic.
- Rollback caveat: older code ignores the additive `category`/`meta` JSON
  keys on read, and all record text/trust/status/lifecycle fields remain in
  existing formats. However, an older writer rewriting the JSONL from its own
  `Fact` model would drop unknown keys; back up `memory_facts.jsonl` before
  rolling back if context metadata must be retained.
- Mission 10 physical microphone/speaker/login acceptance remains unperformed
  (documented previously); it is outside Mission 12 scope. The two
  pre-existing unrelated test failures noted in section 13 remain unfixed by
  design.

## 16. Migration, compatibility and rollback

Migration: **none required**.

- Existing fact stores load unchanged; records without `category`/`meta`
  behave as before with conservative legacy provenance mapping.
- Existing `MemoryIntelligence.remember(...)` callers keep the old default
  (`protect_existing=False`), so prior supersession behavior is unchanged;
  only context-engine writes and document imports request protection.
- Existing project registry and Mission 11 task databases need no changes;
  new plan/receipt keys are optional JSON fields. Existing plans without
  context keys load and run as before.
- No config file edits were made; existing `memory.context_top_k` and
  `memory.context_max_tokens` are read with prior defaults, and the context
  engine uses fixed bounded defaults (at least 8 items, 4000 chars, 2048
  tokens, 2000-char/12-line planning block, 5 refs for task plans).
- The CLI registration is additive; existing commands are unchanged except
  the new `--project`/`--context` options on `task plan` and `--context` on
  `task run`.

Rollback:

1. Back up the fact store (`memory_facts.jsonl`), project registry and task
   DB if the new context data must be preserved.
2. Remove `src/openjarvis/context/`, `src/openjarvis/cli/context_cmd.py`,
   `tests/context/` and this report; revert the `context` registration in
   `src/openjarvis/cli/__init__.py`; revert the Mission 12 additions in
   `memory/store.py`, `memory/intelligence.py`, `intelligence/pipeline.py`,
   `agents/jarvis.py`, `tasks/planner.py`, `tasks/service.py` and
   `cli/task_cmd.py` (respecting the pre-existing uncommitted work from prior
   missions — do not reset/clean the whole tree).
3. Existing records remain usable by older code; note the metadata-rewrite
   caveat above. No data migration or deletion is needed for rollback.

## 17. Remaining work

- Optional future work, not required for Mission 12 completion:
  - Add richer natural-language contradiction detection beyond the
    conservative assertion parser, without promoting inference to fact.
  - Expose deterministic context metrics in broader observability surfaces if
    desired (currently CLI JSON and pipeline/turn metadata carry them).
  - Add an explicit "restore irrelevant record" convenience if users need it
    (history and correction already preserve the data).
  - Consider surfacing context status in a long-running service/health view;
    the engine API and CLI already provide it on demand.
- Unrelated outstanding items from prior missions: Mission 10 physical
  acceptance remains unperformed; the two pre-existing unrelated regression
  failures remain.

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

# New Mission 12 test suite (expect: 117 passed)
.venv\Scripts\python.exe -m pytest tests\context -q --no-header -p no:cacheprovider --tb=short

# Regression batches on final code
.venv\Scripts\python.exe -m pytest tests\tasks tests\intelligence tests\memory tests\security -q --no-header -p no:cacheprovider --tb=short
.venv\Scripts\python.exe -m pytest tests\agents -q --no-header -p no:cacheprovider --tb=short
.venv\Scripts\python.exe -m pytest tests\cli tests\orchestration -q --no-header -p no:cacheprovider --tb=short
.venv\Scripts\python.exe -m pytest tests\core tests\sessions tests\observability tests\integration -q --no-header -p no:cacheprovider --tb=short
# Known pre-existing unrelated failures: cli/test_chat_cmd.py TTS cache test and
# observability/test_runtime_status.py untrusted-fields test (see section 13).
```

Isolated CLI smoke check and user flow (real subprocesses; temp home):

```powershell
$tmp = Join-Path $env:TEMP ("oj-m12-smoke-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force $tmp | Out-Null
$env:OPENJARVIS_HOME = $tmp
$env:HOME = $tmp
$env:USERPROFILE = $tmp
$env:PYTHONPATH = 'C:\Users\i7\AppData\Local\OpenJarvis\src\src'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:HF_HUB_OFFLINE = '1'
$jarvis = '.venv\Scripts\jarvis.exe'

& $jarvis --quiet memory project add alpha --name "Alpha Project"
& $jarvis --quiet context remember "Ship the context engine" -c goal -p alpha --json
& $jarvis --quiet context remember "The staging database is postgres" -c decision -p alpha --json
& $jarvis --quiet context remember "Imported alpha note" -c knowledge -p alpha --provenance imported --json
& $jarvis --quiet context status --json
& $jarvis --quiet context search alpha release -p alpha --json
& $jarvis --quiet context explain "staging database" -p alpha --json
& $jarvis --quiet context projects --json
& $jarvis --quiet context project alpha --json
& $jarvis --quiet context decisions -p alpha --json
& $jarvis --quiet context recommendations -p alpha --json
& $jarvis --quiet context stale -p alpha --json
& $jarvis --quiet context conflicts -p alpha --json

# Conflict protection (expect exit code 3, original decision preserved)
& $jarvis --quiet context remember "The staging database is sqlite" -c decision -p alpha --json
Write-Output "conflict exit=$LASTEXITCODE"
& $jarvis --quiet context conflicts -p alpha --json

# Inference -> approval
$inf = (& $jarvis --quiet context remember "Team probably prefers weekly demos" -c preference -p alpha --provenance unverified_inference --json | ConvertFrom-Json).record.id
& $jarvis --quiet context inspect $inf --json
& $jarvis --quiet context approve $inf --note "confirmed" --json
& $jarvis --quiet context search weekly demos -p alpha --json

# Correction / irrelevant / existing deletion route
$goal = (& $jarvis --quiet context search "Ship the context engine" -p alpha --json | ConvertFrom-Json).items[0].id
& $jarvis --quiet context correct $goal "Ship the context and project intelligence engine" --note "scope clarified" --json
& $jarvis --quiet context irrelevant $inf --reason "no longer needed" --json
& $jarvis --quiet memory forget "Imported alpha note" -y
& $jarvis --quiet context inspect $inf --json

# Mission 11 context-aware plan / run / verified progress
$plan = '{"goal":"Verify context arithmetic","actions":[{"action_id":"a1","tool":"calculator","arguments":{"expression":"7*6"},"description":"arithmetic"}]}'
& $jarvis --quiet task plan --plan $plan --id ctx-task --project alpha --context --json
& $jarvis --quiet task run ctx-task --context --json
& $jarvis --quiet context project alpha --json

# Clean up the isolated temp home (only the temp folder created above)
Remove-Item -Recurse -Force $tmp
```

Optional performance measurement harness (outside the repo; uses its own temp
`OPENJARVIS_HOME` and never touches the real user's data):

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:HF_HUB_OFFLINE = '1'
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\m12_perf.py

# Isolated A-F acceptance demonstrations (real subprocesses, fresh temp home)
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\m12_acceptance.py
```
