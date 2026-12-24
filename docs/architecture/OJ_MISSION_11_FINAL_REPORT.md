# OJ-MISSION-11 - VERIFIED ACTION SYSTEM - Final Report

## 1. Mission objective and result

OJ-MISSION-11 asked for a truthful verified action system on top of the existing
Jarvis architecture: real planning, approval-gated execution, independent
verification, structured receipts and history, truthful observability, and a
working CLI workflow. Planning must never execute itself, consequential actions
must require explicit per-action approval, and execution must reuse the existing
tool executor, confirmation, verification, receipt and persistence contracts
instead of creating a parallel runtime.

Implemented result:

- A new `openjarvis.tasks` package implements the durable task lifecycle,
  deterministic/structured planning, risk classification, per-action approval,
  dependency-aware parallel execution, cancellation, recovery and receipts.
- A working `jarvis task` CLI provides `plan`, `approve`, `run`, `status`,
  `history`/`list`, `receipt` and `cancel`.
- Every executed action goes through the existing `ToolExecutor` with
  confirmation enforcement enabled. High-risk actions require an explicit
  persisted approval bound to the exact tool and arguments, then a single-use
  process-local `ConfirmationBroker` record redeemed by the executor.
- Every action outcome is persisted as a structured
  `openjarvis.task_receipt.v1` receipt. Execution success and verification are
  separate fields; an unverified effect is reported as `UNVERIFIED`, never as
  verified.
- Tasks, actions, lifecycle events and receipts are persisted in a dedicated
  SQLite database (`<openjarvis home>/tasks.db` by default, or `--db PATH`).
  History and receipt lookup work from fresh processes. Task databases contain
  no memory facts and do not write into the memory system.
- The default task CLI tool set is intentionally limited to existing real local
  tools. Shell, browser, desktop, channel, MCP, HTTP and web-search tools are
  not auto-enabled. Mission 10 routing/model defaults and Mission 16
  trust/provenance/quarantine behaviour were not changed.
- The complete workflow was demonstrated with the real `.venv` `jarvis.exe` in
  an isolated temporary home/workspace: calculation, approved verified file
  write and read-back, multi-step dependency execution, rejection and partial
  completion, cancellation, duplicate-run refusal, persisted history and
  receipt lookup.

All Mission 11 changes remain uncommitted and unstaged. The pre-existing dirty
tree from earlier missions was preserved; no reset, clean, restore, staging,
commit, push or real user configuration change was performed.

## 2. Architecture discovered

The existing repository already contained the execution and safety primitives
needed for a verified action system. Mission 11 was built as a task layer over
those contracts:

- `src/openjarvis/tools/_stubs.py`
  - `BaseTool` / `ToolSpec` provide tool identity, description, argument schema,
    category, permission/capability metadata, `requires_confirmation`, and
    execution/verification methods.
  - `ToolExecutor` performs the real tool dispatch, schema handling, timeouts,
    confirmation enforcement, blocked-result handling, executor-minted
    operation receipts and verification-result integration.
- `src/openjarvis/security/confirmation.py`
  - `ConfirmationBroker` issues process-local, bounded, TTL, single-use
    confirmation records.
  - `confirmation_binding(tool, arguments)` binds a confirmation to the exact
    tool name and canonical argument payload. `confirmation_target(arguments)`
    produces a safe argument-name/redacted target summary.
  - `ToolExecutor.execute(..., preapproved=...)` redeems an approved record; a
    record cannot be reused and does not authorize different arguments.
- `src/openjarvis/core/execution.py`
  - `OperationReceipt`, `build_operation_receipt`, `record_operation`,
    `operation_context`, `OperationContext`, execution status constants and
    verification constants already separate execution outcome from verified
    outcome and carry `source_provenance`, evidence references, input/output
    refs, error and limitation fields.
- `src/openjarvis/core/verification.py`
  - Existing built-in verifier registration/allowlisting and
    `resolve_tool_result_verification` provide the trusted verification result
    and receipt attached to a tool result.
- `src/openjarvis/core/types.py`
  - Existing `ToolCall`, `ToolResult`, `VerificationResult` and
    `VerificationStatus` are used unchanged.
- Existing real tools reused without adding a separate tool framework:
  - `CalculatorTool`, `ThinkTool`, `FileReadTool`, `FileWriteTool`,
    `ApplyPatchTool`, workspace list/search/read/analyze tools, and reminder
    create/list/cancel/due tools.
  - The tools keep their existing permissions, path allow-list enforcement,
    execution behaviour, verifier implementations and error handling.
- Existing persistence and CLI patterns:
  - SQLite with short-lived connections and explicit transactions, following
    the repository's storage conventions.
  - Click command groups registered in `src/openjarvis/cli/__init__.py`.
  - JSON output and human-readable output modes, with explicit non-zero exit
    codes for refused or unsuccessful operations.

The task layer does not replace or reimplement these components. It records
plans and decisions, validates and claims actions, calls the existing executor,
and persists the resulting executor/verifier receipts.

## 3. Reused components and deliberately unchanged behaviour

Reused as-is:

- Tool identity, schemas, permissions and verifier implementations from the
  existing tools package.
- `ToolExecutor` dispatch, confirmation gate, timeout and receipt handling.
- `ConfirmationBroker` exact binding, single-use record and TTL semantics.
- `OperationReceipt`, `operation_context`, `build_operation_receipt`,
  `resolve_tool_result_verification` and existing `VERIFIED` /
  `VERIFICATION_FAILED` / `UNVERIFIED` vocabulary.
- Existing file path allow-list checks; the CLI never silently writes an
  allow-list into user configuration.
- Existing Mission 10 model/routing defaults and speech startup work.
- Existing Mission 16 memory trust, provenance, lifecycle and quarantine rules.

Intentionally not modified:

- Default model `qwen3.5:4b`, 2B fast lane disabled by default, explicit-only
  9B, scheduling, residency, streaming, quantization and routing policy.
- Real user `C:\Users\i7\.openjarvis\config.toml`.
- Existing live voice runtime or Mission 10 Startup installation state.
- Memory databases, memory extraction or memory lifecycle code.
- Existing tools' execution/verification contracts. No new shell/desktop/browser
  execution primitive was introduced.

## 4. Implemented functionality

### 4.1 Task lifecycle and state machine

`src/openjarvis/tasks/models.py` defines:

- Task states:
  `REQUEST_RECEIVED -> UNDERSTANDING -> PLAN_CREATED -> APPROVAL_REQUIRED ->
  APPROVED -> EXECUTING -> VERIFYING -> COMPLETED / PARTIALLY_COMPLETED /
  FAILED`, plus `CANCELLED`.
- Terminal task states: `COMPLETED`, `PARTIALLY_COMPLETED`, `FAILED`,
  `CANCELLED`.
- Action statuses: `PENDING`, `AWAITING_APPROVAL`, `APPROVED`, `REJECTED`,
  `EXECUTING`, `SUCCEEDED`, `FAILED`, `VERIFICATION_FAILED`, `BLOCKED`,
  `CANCELLED`.
- `RiskAssessment` with `level` (`low` / `moderate` / `high`),
  `consequential`, `requires_approval` and a human-readable `reason`.

Truthful transition behaviour:

- `plan()` records `REQUEST_RECEIVED`, `UNDERSTANDING`, `PLAN_CREATED`, then
  either `APPROVAL_REQUIRED` (any action needs approval) or `APPROVED`
  (all actions are low/moderate and no action needs approval). Planning never
  calls a tool.
- A malformed or unsupported plan marks the task `FAILED` with a recorded
  failure reason and no actions or receipts. It does not execute anything.
- `approve()` records one decision for one exact pending action. Rejecting all
  approval-required actions marks the task `FAILED` without executing anything.
  If at least one runnable action remains and all approval decisions are
  complete, the task moves to `APPROVED`.
- `run_task()` accepts only an `APPROVED` task, atomically claims it for
  execution (observable as `EXECUTING`), dispatches runnable actions, and then
  always records the `EXECUTING -> VERIFYING` phase before settling the task
  from actual receipts.
- Terminal state selection:
  - all actions `SUCCEEDED` with no cancelled/failed actions -> `COMPLETED`;
  - at least one `SUCCEEDED` and at least one failed/rejected/blocked/cancelled
    or verification-failed action -> `PARTIALLY_COMPLETED`;
  - no successful action -> `FAILED`.
  - a cancellation request during execution cancels unstarted actions and
    settles the task `CANCELLED`, while an already in-flight action keeps its
    real outcome and receipt.
- A terminal task cannot be run or approved again. Sequential and concurrent
  duplicate runs are refused; the database claim is the authority.
- Every task/action transition and execution milestone is recorded in
  `task_events` (for example `request_received`, `understanding_started`,
  `plan_created`, `approval_required`, `approval_recorded`,
  `approvals_complete`, `execution_started`, `action_started`,
  `action_finished`, `verification_started`, `task_completed`,
  `task_partially_completed`, `task_failed`, `task_cancel_requested`,
  `action_cancelled`, `task_cancelled`).

### 4.2 Planning and validation

`src/openjarvis/tasks/planner.py` provides:

- Deterministic intent planning with no LLM for supported goals:
  - `calculate <expression>` / `calc` / `compute` -> `calculator`;
  - `write <path> with content: <text>` -> `file_write` (newlines preserved,
    `create_dirs: true`);
  - `read <path>` / `show [file] <path>` -> `file_read`;
  - `remind me to <text> in <time>` / tomorrow / at / on ->
    `reminder_create`.
- Structured JSON plans (`--plan` as a JSON string, a JSON file path, or `-`
  for stdin) with actions, optional `id`/`action_id`, optional `depends_on`,
  tool names, arguments and descriptions.
- Validation against the live `ToolSpec`:
  - at least one action and a non-empty goal;
  - maximum 32 actions;
  - unique non-empty action ids, max 64 characters;
  - tool must be available in the task tool map;
  - arguments must be a JSON object, required arguments must be present, and
    declared property types are checked;
  - dependencies must be a list of known action ids, no self-dependency, and no
    cycles.
- Deterministic plan hash (SHA-256 over canonical goal/actions/tool/arguments/
  dependencies) for provenance and plan comparison.
- Per-action immutable binding computed with
  `confirmation_binding(tool, arguments)`.
- Risk policy derived from the tool contract and arguments, not from a model:
  - `low`: local read-only/computation tools (calculator, think, file_read,
    workspace read/list/search/analyze, reminder list/due, read-only
    retrieval/knowledge/git status/diff/log as applicable);
  - `moderate`: read-only external lookup or a declared dry-run/preview that
    writes nothing;
  - `high`: tools declaring `requires_confirmation`, write/patch tools without
    `dry_run`, state-changing HTTP methods (`POST`/`PUT`/`PATCH`/`DELETE`),
    and any unclassified tool. High risk requires approval.

Planning does not call `ToolExecutor` or any tool's `execute` method. Tests
explicitly verify that planning a tool action leaves the tool call count at
zero.

### 4.3 Approval security

`TaskService.approve()` is a durable decision only; it does not execute the
action. A task approval:

- is recorded per action with a unique `approval_id` (`apr_...`), approver,
  decision time, reason, status and exact binding;
- is refused if the stored action arguments no longer match the immutable
  binding computed at plan time;
- cannot be granted for an action that does not require approval;
- cannot be changed after a decision or after the task is terminal;
- requires `--action` when more than one action is pending (single pending
  action may be selected automatically);
- never grants blanket approval for sibling actions or future scope.

At execution time `_execute_one()` rechecks:

1. the action's stored arguments still match its immutable binding;
2. the tool is available to the task runtime;
3. the action's approval status is `approved` and its approval binding matches
   the action binding;
4. a single-use `ConfirmationBroker` record is created for the exact
   tool/arguments and approved; the resulting record is passed to
   `ToolExecutor.execute(..., preapproved=record)`.

`ToolExecutor` remains constructed with `enforce_confirmation=True`. Therefore:

- a tool that declares `requires_confirmation` is still protected by the
  executor's original gate when called directly without a redeemed approval;
- a high-risk action approved at task level only runs when the executor
  redeems the matching single-use confirmation record;
- tampered arguments are refused before execution and recorded as a blocked
  action/receipt, never executed;
- high-risk tools without a persisted approval never run;
- an expired, missing or mismatched confirmation record fails closed.

`confirmation_id` in a task receipt is copied only from the executor's own
operation receipt or returned result metadata. It is never invented from a task
approval id, so the receipt only claims a redeemed executor confirmation when
one actually occurred.

### 4.4 Dependency-aware execution, parallelism and failure handling

`TaskService._execute()` uses a bounded `ThreadPoolExecutor` (default 4
workers, clamp 1-8) and repeatedly:

- takes a heartbeat for the running task;
- checks for an external cancellation request;
- propagates blocked status to actions whose dependencies failed, were
  rejected, were blocked, failed verification or were cancelled, recording
  `dependency_failed: ...`;
- selects only actions whose dependencies have status `SUCCEEDED`;
- atomically claims ready actions up to available capacity and submits them;
- records each result as it arrives.

Independent ready actions can run in parallel. A dependent action does not
start until all dependencies have succeeded. Failed tools, exceptions,
blocked gates, verification failures and rejected approvals never trigger
automatic retries. A failed dependency makes dependent actions `BLOCKED`, and
the task ends `FAILED` or `PARTIALLY_COMPLETED` according to actual action
outcomes.

Cancellation:

- cancelling before execution marks the task and its unstarted actions
  `CANCELLED`; `run` is refused afterwards;
- cancelling before approval also prevents later approval;
- cancelling a running task marks unstarted actions `CANCELLED` and stops
  scheduling future actions, while an already in-flight action is allowed to
  finish and keeps its real receipt and status;
- cancelling a terminal task is stable and does not rewrite records;
- cancellation reasons are preserved on task/action records.

### 4.5 Verification and truthfulness

Verification is resolved from the actual tool result and its executor/
verification contracts:

- a trusted verifier can produce `VERIFIED` plus evidence and a verification
  receipt id;
- a verifier failure produces `VERIFICATION_FAILED`, action status
  `VERIFICATION_FAILED`, and does not count as a successful action;
- no verifier (or no evidence available) produces `UNVERIFIED` while leaving
  execution success distinct. The receipt includes an explicit limitation such
  as "No independent verifier confirmed the effect; execution is UNVERIFIED."
- task and action summaries report counts and aggregate verification status;
  no progress percentage is fabricated;
- task receipts preserve the underlying executor operation receipt when
  available, or build a fallback receipt with a recorded limitation when the
  executor did not attach one.

For example, the real `file_write` tool's existing read-back verifier returned
`verified` with evidence `{"content_read_back_matched": true}` in the
demonstration.

### 4.6 Persistence, duplicate prevention and recovery

`src/openjarvis/tasks/store.py` uses a dedicated SQLite schema with tables:

- `tasks`: task id, goal, project, state, plan hash/JSON, summary JSON,
  cancellation request fields, runner pid, heartbeat, failure reason,
  timestamps and state version;
- `task_actions`: task/action identity, ordinal, tool, description, arguments
  JSON, dependencies JSON, risk fields, binding, approval fields,
  status, timing, operation id, verification status and error;
- `task_events`: ordered lifecycle/action event log with state transitions and
  detail JSON;
- `task_receipts`: operation receipt id (primary key), task id, action id,
  tool, full receipt payload JSON and creation time.

Every operation opens a short-lived connection, so another CLI process can see
status or request cancellation while execution runs. State transitions and
action claims use guarded `BEGIN IMMEDIATE` transactions. This provides:

- unique task/action identity and duplicate task-id prevention;
- duplicate execution prevention (only one runner can transition an
  `APPROVED` task to `EXECUTING`; only one runner can claim an action);
- receipt lookup by task, by task+action, or by operation id;
- recent history with optional exact-state filter and limit;
- `is_terminal` distinction in every task bundle;
- restart recovery without silent re-execution.

`recover_interrupted()` on start-up:

- treats `APPROVAL_REQUIRED`, `APPROVED`, `PLAN_CREATED`, etc. as resumable
  durable states;
- marks an interrupted `EXECUTING`/`VERIFYING` task whose heartbeat is stale
  (default 60 seconds) as `FAILED`; its in-flight `EXECUTING` action becomes
  `FAILED` with an `interrupted_by_restart` / unknown-effect reason, and no
  automatic retry occurs;
- does not touch a fresh, still-heartbeating running task;
- is idempotent on already settled tasks;
- persists receipts and history across fresh `TaskService`/`TaskStore`
  instances.

### 4.7 Observability surface

`TaskService._bundle()` returns the authoritative task state, plan metadata,
actions with exact arguments and approval details, pending approvals, summary
counts, verification aggregate, receipts, failure reason, `is_terminal`,
creation/update timestamps and ordered events. `list_tasks()` returns recent
tasks with state filters and distinguishes terminal states.

The CLI exposes this as human-readable output and `--json` for automation.
There are no optimistic "probably succeeded" states and no synthetic percentage
progress. External processes can inspect durable status; cancellation requests
are persisted and observed by the running executor loop.

## 5. Changed files for OJ-MISSION-11

New product code:

- `src/openjarvis/tasks/__init__.py`
- `src/openjarvis/tasks/models.py`
- `src/openjarvis/tasks/planner.py`
- `src/openjarvis/tasks/store.py`
- `src/openjarvis/tasks/service.py`
- `src/openjarvis/cli/task_cmd.py`

Modified product code (Mission 11 portion only):

- `src/openjarvis/cli/__init__.py` - imports and registers the `task` command
  group. This file was already modified before Mission 11; only the `task`
  import/registration was added for this mission.

New tests:

- `tests/tasks/__init__.py`
- `tests/tasks/_helpers.py`
- `tests/tasks/test_planner.py`
- `tests/tasks/test_task_service.py`
- `tests/tasks/test_task_cli.py`
- `tests/tasks/test_task_invariants.py`

New documentation:

- `docs/architecture/OJ_MISSION_11_FINAL_REPORT.md` (this report)

No other file was intentionally changed for Mission 11. The existing
modifications and untracked files from earlier missions remain in place and
uncommitted.

## 6. CLI workflow and examples

All commands below are run from the repository root with the existing virtual
environment. `--allow-dir` authorizes one directory for file tools for that CLI
invocation only; it never edits configuration. `--db` selects the task database
so a demonstration can avoid the default user-home database.

CLI surface:

```text
jarvis task plan <goal> [--plan JSON|FILE|-] [--id TASK_ID] [--db PATH] [--allow-dir DIR] [--json]
jarvis task approve <TASK_ID> [--action ACTION_ID] [--reject] [--reason TEXT] [--db PATH] [--json]
jarvis task run <TASK_ID> [--max-workers N] [--db PATH] [--allow-dir DIR] [--json]
jarvis task status <TASK_ID> [--db PATH] [--json]
jarvis task history [--status STATE] [--limit N] [--db PATH] [--json]
jarvis task list [--status STATE] [--limit N] [--db PATH] [--json]
jarvis task receipt [TASK_ID] [--action ACTION_ID] [--operation OPERATION_ID] [--db PATH] [--json]
jarvis task cancel <TASK_ID> [--reason TEXT] [--db PATH] [--json]
```

Exit codes for `jarvis task run`:

- `0`: `COMPLETED`;
- `3`: `PARTIALLY_COMPLETED`;
- `1`: `FAILED`, `CANCELLED`, refused/awaiting approval, duplicate execution, or
  other CLI error.

Other commands use `0` for a completed read/decision and non-zero with an
explicit error message for missing tasks, invalid plans, illegal transitions
or refused operations.

Example: calculation (no approval needed, verified by the calculator verifier):

```powershell
.venv\Scripts\jarvis.exe --quiet task plan "calculate 2+3*4" --id demo-calc --db "$env:TEMP\oj-tasks.db" --json
.venv\Scripts\jarvis.exe --quiet task run demo-calc --db "$env:TEMP\oj-tasks.db" --json
.venv\Scripts\jarvis.exe --quiet task receipt demo-calc --action a1 --db "$env:TEMP\oj-tasks.db" --json
```

Example: consequential file write (plan shows exact proposed arguments and
binding; nothing exists until explicit approval and `run`):

```powershell
$ws = Join-Path $env:TEMP "oj-task-workspace"
New-Item -ItemType Directory -Force $ws | Out-Null
$target = Join-Path $ws "note.txt"
$db = Join-Path $env:TEMP "oj-tasks.db"

.venv\Scripts\jarvis.exe --quiet task plan "write $target with content: verified write" --id demo-write --db $db --json
# Expected: APPROVAL_REQUIRED; file must not exist.
.venv\Scripts\jarvis.exe --quiet task run demo-write --db $db --allow-dir $ws --json
# Expected: non-zero, "awaiting approval"; file must not exist.
.venv\Scripts\jarvis.exe --quiet task approve demo-write --action a1 --reason "I approve this exact write" --db $db --json
# Expected: APPROVED; file still must not exist.
.venv\Scripts\jarvis.exe --quiet task run demo-write --db $db --allow-dir $ws --json
# Expected: COMPLETED; file exists with the exact content; verification=verified.
.venv\Scripts\jarvis.exe --quiet task receipt demo-write --action a1 --db $db --json
.venv\Scripts\jarvis.exe --quiet task run demo-write --db $db --allow-dir $ws --json
# Expected: non-zero, "duplicate execution refused".
.venv\Scripts\jarvis.exe --quiet task history --db $db
.venv\Scripts\jarvis.exe --quiet task status demo-write --db $db
```

Example: structured multi-step plan with a dependency (write then read back):

```json
{
  "goal": "write then read back",
  "actions": [
    {
      "id": "write_file",
      "tool": "file_write",
      "description": "Write the multi-step file",
      "arguments": {
        "path": "C:\\Users\\i7\\AppData\\Local\\Temp\\oj-task-workspace\\multi-step.txt",
        "content": "line-one\nline-two\n",
        "create_dirs": true
      }
    },
    {
      "id": "read_back",
      "tool": "file_read",
      "description": "Read the file back after the write",
      "arguments": {
        "path": "C:\\Users\\i7\\AppData\\Local\\Temp\\oj-task-workspace\\multi-step.txt"
      },
      "depends_on": ["write_file"]
    }
  ]
}
```

```powershell
.venv\Scripts\jarvis.exe --quiet task plan --plan .\plan.json --id demo-multi --db $db --json
# Expected: only write_file is waiting approval; read_back is low-risk APPROVED.
.venv\Scripts\jarvis.exe --quiet task approve demo-multi --action write_file --reason "I approve this exact write" --db $db --json
.venv\Scripts\jarvis.exe --quiet task run demo-multi --db $db --allow-dir $ws --json
# Expected: COMPLETED; write_file runs first, read_back runs only after it succeeds.
```

For a realistic local smoke test, use an isolated `OPENJARVIS_HOME` as shown in
section 9 so the real user home/configuration is not touched.

## 7. Receipt format

Each executed or blocked action gets one receipt with schema
`openjarvis.task_receipt.v1`:

```json
{
  "schema": "openjarvis.task_receipt.v1",
  "task_id": "demo-write",
  "action_id": "a1",
  "tool": "file_write",
  "requested_operation": "Write 'verified write' to the requested file [file_write ...]",
  "target": "...",
  "arguments_binding": "<sha256 binding>",
  "risk": "high",
  "risk_reason": "state-changing, external-effect or unclassified tool requires explicit approval",
  "started_at": 0.0,
  "finished_at": 0.0,
  "duration_ms": 0.0,
  "approval": {
    "required": true,
    "status": "approved",
    "approval_id": "apr_...",
    "decided_at": 0.0,
    "approved_by": "operator",
    "reason": "I approve this exact write",
    "binding": "<sha256 binding>",
    "confirmation_id": "cfm_..."
  },
  "execution": {
    "status": "succeeded",
    "action_status": "SUCCEEDED",
    "success": true,
    "error": "",
    "result_preview": "...",
    "result_truncated": false,
    "operation_receipt": { "...existing executor receipt..." }
  },
  "verification": {
    "status": "verified",
    "receipt_id": "vr_...",
    "evidence": { "content_read_back_matched": true },
    "verified": true
  },
  "errors": [],
  "limitations": [],
  "evidence_refs": {
    "operation_id": "op_...",
    "verification_receipt_id": "vr_...",
    "input_refs": ["..."],
    "output_refs": ["..."]
  },
  "source_provenance": ["..."]
}
```

Key semantics:

- `requested_operation` is a description plus the tool and redacted argument
  names/target summary; argument values are not echoed wholesale in that field.
- `approval.confirmation_id` is populated only when the executor's operation
  receipt or result metadata contains a redeemed confirmation id. It is blank
  when no executor confirmation was actually redeemed.
- `execution.success` reflects action success, not an optimistic claim:
  verification failure, blocked execution and failure are all `false`.
- `verification.status` is `verified`, `verification_failed` or `not_verified`;
  `verified` is true only for the trusted `verified` status.
- `evidence_refs` links the task receipt to the executor operation id and
  verification receipt id. Evidence is never fabricated; unavailable evidence
  is reported via `UNVERIFIED` and limitations.
- `source_provenance` is copied from the executor operation receipt when
  present.
- `errors` and `limitations` explain failed, blocked, fallback-receipt and
  unverified outcomes.

## 8. Actual successful demonstrations

The following were run with the real workspace executable
`.venv\Scripts\jarvis.exe --quiet task` as separate fresh processes, with:

- isolated `OPENJARVIS_HOME`:
  `C:\Users\i7\AppData\Local\Temp\oj-mission11-demo\home`;
- task database:
  `C:\Users\i7\AppData\Local\Temp\oj-mission11-demo\tasks.db`;
- explicitly allowed workspace:
  `C:\Users\i7\AppData\Local\Temp\oj-mission11-demo\workspace`;
- `--db` and `--allow-dir` passed explicitly; real user config/home untouched.

All 19 command invocations produced the expected exit codes. Results:

1. **Single calculation**
   - `calculate 2+3*4` planned as `APPROVED` with a low-risk `calculator`
     action.
   - `run` returned exit `0`, state `COMPLETED`, result `14.0`, verification
     `verified`.

2. **Approval-gated verified file write**
   - Plan returned `APPROVAL_REQUIRED`; target file absent.
   - Unapproved `run` was refused with exit `1` (`awaiting approval`); target
     absent.
   - `approve --action a1` recorded `APPROVED`; target still absent.
   - `run --allow-dir` returned exit `0`, state `COMPLETED`; file content
     exactly `Mission 11 verified write`; approval id
     `apr_a6f9c46bc9e94ed9afbc8daa4f88e600`; binding
     `49da8b649c782d754a03c85b6242e230`; verification `verified` with evidence
     `{"content_read_back_matched": true}`.
   - Duplicate `run` was refused with exit `1`
     (`duplicate execution refused`).

3. **Multi-step plan with dependency**
   - JSON plan: `write_file` followed by dependent `read_back`.
   - Plan returned `APPROVAL_REQUIRED` with only `write_file` pending approval;
     `read_back` was low-risk `APPROVED`.
   - After approving `write_file`, `run` returned exit `0` and state
     `COMPLETED`; both actions were `SUCCEEDED` and `verified`; the read-back
     result preview was `line-one\r\nline-two\r\n`.

4. **Rejection and partial completion**
   - Plan with low-risk `calc_ok` and high-risk `write_no`.
   - `write_no` was rejected with a reason; task moved to `APPROVED` because
     `calc_ok` remained runnable.
   - `run` returned exit `3` and state `PARTIALLY_COMPLETED`; `calc_ok` was
     `SUCCEEDED`, `write_no` was `REJECTED`, rejected file was absent, and one
     receipt existed (for the executed action).

5. **Cancellation before execution**
   - Planned high-risk write then cancelled with reason `changed my mind`.
   - Result state `CANCELLED`; action `CANCELLED`; error/reason preserved.
   - Attempted `run` was refused with exit `1`
     (`duplicate execution refused`); target file absent.

6. **Fresh-process history and receipt lookup**
   - `history --json` in a new process showed all five tasks with states:
     `demo-calc` `COMPLETED`, `demo-write` `COMPLETED`, `demo-multi`
     `COMPLETED`, `demo-partial` `PARTIALLY_COMPLETED`, `demo-cancel`
     `CANCELLED`.
   - Receipt lookup by operation id returned the `demo-write` receipt.
   - Human `status demo-multi` reported `Task demo-multi: COMPLETED`.

Demo summary file:
`C:\Users\i7\AppData\Local\Temp\oj-mission11-demo\demo-summary.json`.

## 9. Verification and test results

Environment used for the test commands:

- repository: `C:\Users\i7\AppData\Local\OpenJarvis\src`;
- `PYTHONPATH` includes the repository root and repository `src`;
- `PYTHONDONTWRITEBYTECODE=1`, `HF_HUB_OFFLINE=1`;
- `.venv\Scripts\python.exe` (Python 3.12 virtual environment).

Actual local results:

| Suite | Result |
|---|---|
| `tests/tasks` (Mission 11 focused suite) | **67 passed** |
| Focused existing regression group (confirmation lifecycle, execution receipts, execution hardening, workflow CLI, memory contracts, tiered policy, legacy routers, verifier read-back) | **154 passed** |
| Mission 10 final startup/wake runtime/config | **24 passed** |
| Full `tests/memory` | **554 passed, 11 skipped** |
| Full `tests/security` | **1084 passed, 52 skipped** |

The pytest runs emitted only the existing environment warning that the default
pytest temp root is not writable for this account and a fallback temp root is
used; tests passed.

What the Mission 11 tests cover:

- `test_planner.py`: low/moderate/high risk classification, declared
  confirmation floor, dry-run and HTTP method handling, unclassified tool
  fail-closed approval, deterministic intents, newline content preservation,
  unsupported goal rejection, plan hash stability, structured plan validation
  (missing/duplicate/unknown tools, argument requirements/types, action limit,
  non-JSON arguments, dependency errors/cycles), and planning never executing a
  tool.
- `test_task_service.py`: single-action plan/run/receipt/history, unverified
  reporting, duplicate sequential execution refusal, approval-required flow
  and no execution before run, rejection, binding tamper before and after
  approval, multiple pending decisions requiring per-action choice, executor
  confirmation gate remaining active, partial completion and blocked
  dependents, failed tool and exception receipts, verification failure,
  parallel barrier-proven independent execution and dependency ordering,
  plan validation failure persisted as failed, cancellation before approval and
  before execution, cancellation during run with future actions cancelled and
  in-flight real receipt preserved, concurrent duplicate-run exactly-once,
  stale interruption recovery with no retry, fresh running task preservation,
  restart-resumable pending approvals, persisted history/receipts across fresh
  service instances, task-id duplicate prevention, default tool exclusions,
  untrusted file content treated as data, and task DB containing no memory
  fact tables.
- `test_task_cli.py`: command group/help surface, plan/run/status/history/list/
  receipt JSON and human outputs, approval exact-argument display, write only
  after approve+run, rejection/cancel paths, plan from file/stdin, invalid JSON
  and invalid plan errors, partial-completion exit code 3 and history filter,
  missing-task non-zero errors.
- `test_task_invariants.py`: AST import boundary forbidding engine/system/
  agents/server/learning/memory/network imports in the task package; monkeypatch
  proof that deterministic task workflow does not initialize SystemBuilder,
  EngineRegistry, ModelRegistry or TieredRouterPolicy; Mission 10 routing
  defaults remain unchanged (4B default, fast lane disabled by default, 9B
  explicit-only, 2B only when explicitly enabled).

The existing regression runs specifically exercised the reused contracts:
confirmation lifecycle, operation receipts, execution hardening, workflow CLI,
memory contracts, tiered routing, legacy router behaviour, verifier read-back,
Mission 10 startup/wake runtime/config, full memory suite, and full security
suite. Mission 11 did not modify those modules' source except registering the
new CLI command.

## 10. Limitations and known constraints

- **In-flight cancellation is not immediate abort**: cancelling a running task
  stops scheduling future actions and preserves the real outcome of an
  already-running tool call. A single long-running tool call is not forcibly
  interrupted because the task runtime does not wire a cooperative executor
  cancel event per in-flight action.
- **Stale-recovery window**: a crashed/interrupted running task is recognized
  as stale only after the default 60-second heartbeat threshold (configurable
  in `TaskService`). Immediately after a crash, status can still read
  `EXECUTING` until recovery considers it stale. Interrupted actions are never
  automatically retried and are marked failed with an unknown-effect reason.
- **Verification depends on tool verifiers**: tools without a trusted verifier
  report succeeded-but-`UNVERIFIED`, and verifier failures fail the action.
  Arbitrary custom verifier registration remains subject to the existing
  verification allowlist; Mission 11 does not weaken that boundary.
- **No dynamic replanning or automatic retries**: failed/rejected/blocked/
  cancelled actions do not retry automatically; dependent actions are blocked.
  A new task/plan is required for a new attempt.
- **Deterministic planner scope**: the built-in no-LLM intent parser supports
  the documented calculate/write/read/reminder forms only. Other task goals
  require an explicit JSON plan (`--plan`). No model is called to invent a plan
  in this mission.
- **Real reminder execution not demonstrated end-to-end**: `reminder_create`
  planning and risk classification are covered by tests using the existing
  reminder tool contract, but the live CLI demo did not create/trigger a real
  scheduled reminder.
- **No physical hardware validation**: Mission 11 is a deterministic task/
  execution feature and does not validate microphone, speaker, wake accuracy,
  login autostart or TTS playback. The Mission 10 physical acceptance items
  remain unperformed.
- **Task runtime is not yet wired into conversational surfaces**: the working
  surface delivered here is the CLI and `TaskService` API. Wiring this task
  workflow into `jarvis ask`/chat/voice conversational planning is future work.
- **Process-local confirmation broker**: the broker's pending records remain
  process-local by design. Persisted task approvals can be resumed after
  restart because the task approval and exact binding are durable, and a fresh
  single-use confirmation record is minted and validated only when that
  approved action is actually run.

## 11. Remaining work

- Commit the Mission 10 and Mission 11 work when the user chooses; this session
  did not stage, commit or push anything.
- Physical Mission 10 acceptance (microphone wake, speaker/TTS quality, login
  launcher visibility, real duplicate-start at login) remains outstanding.
- Optional future improvement: wire a cooperative cancellation event into the
  executor for immediate abort of long-running in-flight actions.
- Optional future improvement: integrate `TaskService` with conversational/
  voice intent handling or observability dashboards while preserving the same
  approval and verification gates.
- Optional future improvement: user-facing notification for pending approvals
  beyond `jarvis task status`/`history`; the current CLI already reports exact
  pending actions and bindings.
- No additional Mission 11 blocking work was identified for the requested
  CLI-first verified action workflow.

## 12. Exact user test commands

Run from the repository root. These commands isolate the task database and
workspace under `%TEMP%` and keep the real user configuration untouched.

### 12.1 Run the Mission 11 test suite

```powershell
Set-Location "C:\Users\i7\AppData\Local\OpenJarvis\src"
$env:PYTHONPATH = "C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:HF_HUB_OFFLINE = "1"
.venv\Scripts\python.exe -m pytest tests\tasks -q --no-header -p no:cacheprovider
```

Expected: `67 passed`.

### 12.2 Run the focused existing regression group

```powershell
Set-Location "C:\Users\i7\AppData\Local\OpenJarvis\src"
$env:PYTHONPATH = "C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:HF_HUB_OFFLINE = "1"
.venv\Scripts\python.exe -m pytest tests\security\test_confirmation_lifecycle.py tests\core\test_execution_receipts.py tests\core\test_execution_hardening.py tests\cli\test_workflow_cmd.py tests\memory\test_memory_contracts.py tests\learning\routing\test_tiered_policy.py tests\intelligence\test_router.py tests\intelligence\test_routing_models.py tests\tools\test_verifier_read_back.py -q --no-header -p no:cacheprovider
```

Expected: `154 passed`.

### 12.3 Run the Mission 10 startup check

```powershell
Set-Location "C:\Users\i7\AppData\Local\OpenJarvis\src"
$env:PYTHONPATH = "C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:HF_HUB_OFFLINE = "1"
.venv\Scripts\python.exe -m pytest tests\speech\test_final_startup.py tests\speech\test_wake_runtime.py tests\speech\test_config.py -q --no-header -p no:cacheprovider
```

Expected: `24 passed`.

### 12.4 Run the full memory and security suites

```powershell
Set-Location "C:\Users\i7\AppData\Local\OpenJarvis\src"
$env:PYTHONPATH = "C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:HF_HUB_OFFLINE = "1"
.venv\Scripts\python.exe -m pytest tests\memory -q --no-header -p no:cacheprovider
.venv\Scripts\python.exe -m pytest tests\security -q --no-header -p no:cacheprovider
```

Expected: `554 passed, 11 skipped` for memory and `1084 passed, 52 skipped` for
security.

### 12.5 Run an isolated end-to-end CLI workflow

```powershell
Set-Location "C:\Users\i7\AppData\Local\OpenJarvis\src"
$root = Join-Path $env:TEMP "oj-mission11-user-check"
if (Test-Path $root) { Remove-Item -Recurse -Force $root }
$home = Join-Path $root "home"
$ws = Join-Path $root "workspace"
$db = Join-Path $root "tasks.db"
New-Item -ItemType Directory -Force $home, $ws | Out-Null
$env:OPENJARVIS_HOME = $home
$env:PYTHONPATH = "C:\Users\i7\AppData\Local\OpenJarvis\src\src"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:HF_HUB_OFFLINE = "1"

# 1. Calculation: plan, run, live receipt.
.venv\Scripts\jarvis.exe --quiet task plan "calculate 2+3*4" --id user-calc --db $db --json
.venv\Scripts\jarvis.exe --quiet task run user-calc --db $db --json
.venv\Scripts\jarvis.exe --quiet task receipt user-calc --action a1 --db $db --json

# 2. Approval-gated file write.
$target = Join-Path $ws "note.txt"
.venv\Scripts\jarvis.exe --quiet task plan "write $target with content: verified by user" --id user-write --db $db --json
# The next command must fail (exit 1) and note.txt must not exist.
.venv\Scripts\jarvis.exe --quiet task run user-write --db $db --allow-dir $ws --json
.venv\Scripts\jarvis.exe --quiet task approve user-write --action a1 --reason "I approve this exact write" --db $db --json
.venv\Scripts\jarvis.exe --quiet task run user-write --db $db --allow-dir $ws --json
.venv\Scripts\jarvis.exe --quiet task receipt user-write --action a1 --db $db --json
# Duplicate execution must fail (exit 1).
.venv\Scripts\jarvis.exe --quiet task run user-write --db $db --allow-dir $ws --json

# 3. Inspect persisted status and history from fresh processes.
.venv\Scripts\jarvis.exe --quiet task status user-write --db $db
.venv\Scripts\jarvis.exe --quiet task history --db $db
Get-Content $target
```

Expected:

- calculation task exits `0`, reports `COMPLETED`, result contains `14`, and
  receipt verification is `verified`;
- write task initially is `APPROVAL_REQUIRED` and `note.txt` is absent; the
  unapproved run exits `1`;
- after approval the task is `APPROVED` and `note.txt` is still absent;
- after `run --allow-dir`, `note.txt` contains `verified by user`, the task is
  `COMPLETED`, and receipt verification is `verified` with
  `content_read_back_matched: true`;
- the duplicate run exits `1` with `duplicate execution refused`;
- `status` and `history` in new processes show the persisted task/receipt data.
