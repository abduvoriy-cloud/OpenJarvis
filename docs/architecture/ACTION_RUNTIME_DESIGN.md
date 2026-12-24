# Action and Computer Interaction Engine Design

**Mission 13 — DESIGN ONLY. Status: DESIGN COMPLETE — IMPLEMENTATION NOT STARTED.**

No real actions are executed, no tool/security configuration is changed, and
nothing in this document is implemented. This design builds on existing
reliability primitives that already exist and must be preserved, not replaced.

Labels: **S** source audit fact, **M** measured evidence, **P** proposal.
`MEASURED_OFFLOAD` (2B=25, 4B=0, 9B=20) is unchanged; the voice loop remains
YELLOW — NOT READY; no threshold, STT model or offload change is made here.

Related: `UNIFIED_SESSION_CONTRACT.md` (events `ACTION_REQUESTED` /
`ACTION_COMPLETED`, cancellation), `UNIFIED_STREAMING_RUNTIME_DESIGN.md`
(Action Runtime component), `UNIFIED_MEMORY_CONTEXT_DESIGN.md`,
`OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md`, `docs/architecture/security.md`,
`docs/architecture/agents.md`.

---

## 1. Current action implementation (S, source audit)

### 1.1 What exists today

| Primitive | Location | What it already guarantees |
|---|---|---|
| `ToolExecutor` | `tools/_stubs.py` | One gate sequence per call: mint an `operation_id` *before* every gate, rate limiter (`RateLimiter`, `RATE_LIMITED`), injection scan, capability/RBAC (`CapabilityPolicy`, `CAPABILITY_DENIED`), taint flow control (`TaintSet`, sink policy), taint/boundary checks, confirmation gate for `spec.requires_confirmation` tools, execution timing, `TOOL_CALL_START/END` events, `ToolResult` with metadata, blocked results recorded as receipts |
| `ToolExecutor.cancel()` / `.cancelled` | `tools/_stubs.py:429-445` | Refuses every tool call that has **not started yet**; a cancelled result says nothing ran and records a blocked operation receipt; already-started calls are not stopped |
| Confirmation `ConfirmationBroker` / `ConfirmationRecord` | `security/confirmation.py` | Opens a pending confirmation for one exact action + target with expiry; statuses pending/approved/denied/expired; decision is recorded; `consume()` returns the record and refuses not-approved/expired; channel approval layer can supply a `preapproved` record; denial is a decision, not a fault (coordinator treats as non-retryable) |
| Capability policy | `security/capabilities.py` | `Capability` enum (`file:read`, `file:write`, `network:fetch`, `code:execute`, `memory:read`, `memory:write`, `channel:send`, `tool:invoke`, `schedule:create`, `system:admin`), per-agent grants/deny with resource patterns; open-by-default unless `default_deny` |
| Taint / boundary | `security/taint.py`, `security/boundary.py` | Taint labels PII/SECRET/USER_PRIVATE/EXTERNAL; `SINK_POLICY` forbids tainted data to egress tools (web_search, http_request, channel, code_interpreter, file_write); `TaintSet` immutable union; boundary scan outbound; session taint seeded from conversation (`begin_session`) |
| Injection scanner | `security/injection_scanner.py` | Scans untrusted inbound/channel text; findings do not echo matched text |
| Sandbox/subprocess | `security/subprocess_sandbox.py`, `tools/shell_exec.py`, `docker_shell_exec.py`, `orchestration` sandbox | Subprocess/container execution with controlled environment, timeouts, cleanup |
| `OperationReceipt` / `op context` | `core/execution.py` | Frozen receipt: `contract_id`, `operation_id`, `parent_task_id` (from `OperationContext` `ContextVar`, task id per chain), `project`, `operation_type`, `requested_action`, `execution_status`, `verification_status`, `verification_receipt_id`, `timestamp`, `responsible`, `tool_call_id`, `confirmation_id`, `input_refs`/`output_refs` (safe identifiers only), `evidence`, `error`, `retry_history`, `source_provenance`; `verified` true only when execution succeeded **and** verification verified |
| Verification receipts | `core/verification.py` | Only the tool executor may issue a `VerificationReceipt` (capability-guarded); `VerificationStatus` verified/verification_failed/not_verified; receipts snapshot evidence; deny-by-default display resolution |
| Failure classification | `core/failures.py` | Categories (timeout, invalid_input, permission_denied, tool_unavailable, verification_mismatch, dependency_failed, process_interrupted, tool_error, unknown), retry safety per tool (`READ_ONLY_TOOLS`, `WRITING_TOOLS`), `may_retry`, `retry_can_duplicate_effect`, `classify_failure`/`classify_receipt`, correlation IDs |
| Tool inventory | `tools/` (46 modules) | Read: `file_read`, `browser`, `web_search`, `knowledge_search`, `db_query`, `git_tool`, `pdf_tool`, `image_tool`, `weather`, `memory_manage` (read action), `retrieval`, `calculator`, `think`, etc. Write/act: `file_write`, `apply_patch`, `shell_exec`, `docker_shell_exec`, `code_interpreter`, `code_interpreter_docker`, `repl`, `browser` (clicks/forms), `http_request`, `channel_tools`/`channel_send`, `reminder_tools`, `memory_manage`, `skill_manage`, `user_profile_manage`, `text_to_speech`, `audio_tool`, `apple_calendar`, `fx_macro`, `agent_tools`, `mcp_adapter`, `storage_tools`, etc. |
| Coordinator | `orchestration/coordinator.py` | Plans steps, executes per step with model, `PlanStep`/`StepOutcome` with verification, `recovered`, `recovery` details, `blocked_retry` on confirmation denial, timeout fallback, durable run/step state, `RUN_CANCELLED`/`STEP_CANCELLED`, resume refuses cancelled runs |
| Audit | `security/audit.py` | `AuditLogger` append/hash-chained security event log, subscribes to security/tool events; `query`, `verify_chain` |
| History | `core/history.py` | `HistoryStore` SQLite receipts: `for_task`, `for_project`, `failed`, `blocked`, `between`, `recent`, `integrity_report`, `prune` |
| Channel approvals | `server/channel_bridge.py`, `channels/` | Channel-side confirmation handler/broker; pending approvals surfaced; channel turn can be blocked awaiting human approval |

### 1.2 What is missing (S/P)

- **No action classification taxonomy** shared across tools/plans: retry
  safety has read/write sets (`core/failures.py`) and tools have
  `requires_confirmation`, but there is no explicit `read_only / reversible /
  state-changing / high_impact` class that drives approval and
  duplicate/retry policy uniformly.
- **No durable action ledger keyed by action ID across surfaces**: receipts
  live in process ledger (`ExecutionLedger` bounded) and `HistoryStore`, and
  the coordinator has durable run/step rows, but there is no single action
  record joined by `action_id` that all surfaces and the runtime consult for
  duplicate prevention.
- **No idempotency keys**: the same tool call can be issued twice by retries,
  agent loops, or channel + voice at once; only failure classification and
  read-back verification limit retry risk.
- **Planning is coordinator-only**: voice has no tool access (2.0-69); plan
  steps are not expressed as action intents with objectives and acceptance
  checks before execution.
- **Intent recognition**: orchestration intents/tool-call parsing is inside
  agents; there is no explicit step from user intent to proposed action with
  the user-visible objective.
- **Verification coverage**: registered verifiers exist for some tools, but
  many state-changing tools have no independent read-back verifier; unverified
  is the default and honest, yet the model can still phrase "done" loosely.
  Action Runtime must define the verification requirement per action class and
  how unverifiable actions are reported.
- **Computer interaction surface**: browser tools exist (Playwright-like
  session with timeouts, ax-tree), shell/docker/code interpreter exist, but
  there is no unified "application/computer operation" action adapter with
  the same permission/confirmation/verification/audit contract (e.g. desktop
  app control). Future capability must plug into the same action record, not
  bypass it.
- **Deadlines/cancellation**: coordinator checks cancel between steps;
  `ToolExecutor` cancels not-yet-started calls; in-flight tools cannot be
  aborted generically (some like browsers/subprocess have their own timeouts
  and container force-kill). No uniform per-action deadline/orphan accounting.

---

## 2. Action Runtime target architecture

The Action Runtime is the single execution path for every side effect across
Voice, CLI, Server, Channels and scheduled jobs. It wraps the existing
`ToolExecutor`, confirmation, security, receipt, verification and history
components; it does not re-implement their gates.

```
User / agent / schedule / channel intent
        |
        v
[Intent & Plan Adapter]  -- explicit objective, action class, target, acceptance check
        |
        v
[Action Runtime] -- ActionRecord lifecycle (authoritative)
  1. Validate intent/arguments        6. Execute (guarded ToolExecutor)
  2. Classify + permission check      7. Observe + verify (read-back)
  3. Approval (if required)           8. Complete / fail / block
  4. Duplicate/idempotency check      9. Audit + receipt + history
  5. Queue/deadline/cancel check
        |
        v
[Tools / computer adapters]  (file, shell, browser, docker, code, channels, calendar, ...)
```

### 2.1 Core objects (design)

**ActionRecord** — authoritative state of one requested action (in-memory
during execution, durable journal + receipt/history):

| Field | Required | Notes |
|---|---|---|
| `action_id` | yes | Unique opaque ID minted at request (before gates); joins to `operation_id`/receipt |
| `session_id`, `turn_id`, `turn_seq` | yes when session-scoped | M9b correlation |
| `task_id`, `parent_action_id` | optional | `OperationContext` chain; child actions reference parent |
| `objective` | yes | Human-readable intended outcome (explicit, from user/plan; not just tool name) |
| `intent_source` | yes | `user_voice`, `user_cli`, `channel`, `agent_plan`, `schedule`, `system` |
| `tool_name`, `operation_type` | yes | From tool spec / `operation_type_for` |
| `action_class` | yes | `read_only`, `reversible`, `state_changing`, `high_impact` |
| `target` / `input_refs` | yes where applicable | Safe identifiers only per `core/execution.py` rules (path/url/query/command/repo); never file contents/secrets |
| `execution_state` | yes | `proposed -> awaiting_approval -> approved -> running -> {succeeded, failed, blocked, cancelled, timed_out}` |
| `permission_state` | yes | `allowed`, `denied(capability)`, `awaiting_approval`, `approved(confirmation_id)`, `denied(user)`, `expired` |
| `deadline_at` | yes | `min(action budget, turn remaining deadline)` |
| `idempotency_key` | yes for idempotent/reversible classes | `(session, turn, step, tool, canonical arg fingerprint)` |
| `attempt` / `retry_history` | yes | Attempt count and retry reasons |
| `result_evidence` | on completion | `output_refs` (safe), observed state snapshot summary (bounded, no secrets), tool output size/category |
| `verification_result` | on completion | `verified` / `verification_failed` / `not_verified` / `not_verifiable` with `verification_receipt_id` when issued |
| `failure_reason` | on non-success | Failure category + reason code (no raw exception content with secrets) |
| `timestamps` | yes | requested/approved/started/completed |
| `confirmation_id` | when approval required | Joins to `ConfirmationRecord` |

`execution_state` transitions are enforced by the Action Runtime; tools cannot
mutate it. `ACTION_REQUESTED` is emitted when the record is created for
execution (after validation/classification; approval pending is represented
inside the action record, not as a fake completion). `ACTION_COMPLETED` is the
terminal event with final `execution_status` and verification outcome.

### 2.2 Lifecycle

```
proposed
  -> validate (input schema, scope, target allowed by file policy/SSRF/etc.)
  -> classify (action class, capability requirements, idempotency)
  -> permission check (capability policy, default deny if configured, taint/boundary)
  -> duplicate check (idempotency ledger)
  -> if confirmation required: awaiting_approval -> approved | denied | expired
  -> approved -> running (ToolExecutor gates repeated: rate limit, injection, taint, confirmation consume)
  -> observe+verify (registered verifier read-back where available; otherwise mark not_verifiable)
  -> succeeded (execution ok) + verification status
   | failed (tool error/timeout) + failure category
   | blocked (denied/expired confirmation/capability/cancel before start)
   | cancelled (user/turn/session/shutdown before start)
   | timed_out (deadline exceeded)
  -> audit + history receipt + memory of outcome only per policy
```

"Blocked" is not success. "Succeeded" is not "verified": the record keeps
both fields separate (matching `OperationReceipt.execution_status` vs
`verification_status`).

---

## 3. Action classification and approval requirements

| Class | Definition | Examples (S) | Default approval | Retry/duplicate rule | Verification requirement |
|---|---|---|---|---|---|
| **Read-only** | No persistent state change; idempotent reads | `file_read`, `web_search`, `knowledge_search`, `db_query` (SELECT-only per tool), `git_tool` read ops, `weather`, `calculator`, `think`, `retrieval`, `memory_manage` read, browser navigate/read snapshot | Automatic if capability/taint allow; no confirmation | Safe to retry when failure category allows (`READ_ONLY_TOOLS`); duplicate harmless | None needed; optional evidence of what was read |
| **Reversible** | Creates/changes state that can be undone or overwritten with bounded loss; low blast radius | `file_write` with backup/dry-run and path allowed, `apply_patch`, `reminder_tools` create/cancel, creating notes/profile entries, `text_to_speech`, channel reply send? (messages are hard to unsend → state-changing), memory add/update (with history/forget) | Existing tool `requires_confirmation` policy decides; high-impact targets may escalate | Retry only when previous attempt had no effect or idempotency key dedups; read-back before retry | Read-back where verifier exists (file content/hash, reminder store entry); otherwise `not_verifiable` with explicit evidence |
| **State-changing** | Modifies external or shared state with side effects beyond a single reversible artifact | `shell_exec` commands that write, `docker_shell_exec`, `code_interpreter`/`repl` execution, `http_request` POST/PUT/DELETE, `channel_tools` send, `git_tool` commit/push, `db_query` writes (if any), browser clicks/forms, `mcp_adapter` mutating calls, calendar create | Confirmation required (`requires_confirmation` + runtime class gate, even if a tool spec forgot the flag for this class); pending approval must expire | Never auto-retry on ambiguous failure; verify state/read-back; new confirmation for retry when original approval consumed | Read-back verification required where verifier registered; otherwise `not_verifiable` must be surfaced honestly, never spoken as "done and checked" |
| **High-impact** | Irreversible, destructive, security-sensitive, broad blast radius, money/credentials/system changes | deleting files (if tool), `system:admin` operations, shell commands touching system config/credentials/network, external posting/deletion via channels, docker/container management, overwriting outside allowed roots, changing security policy, account/auth actions | **Explicit per-action human approval** with exact action + target displayed; never batched/preapproved implicitly; deny-by-default for `system:admin` unless granted; may require stronger confirmation (typed/exact) per surface where available | No automatic retry; retry requires new approval + state verification | Independent read-back verification mandatory; if the action is not verifiable, it must be labelled not-verifiable and never treated as verified success |

Classification rules:

- Classification is derived from tool spec metadata + capability needs +
  argument inspection (e.g. shell command analysis, path scope, HTTP method,
  target sensitivity). A tool can declare a minimum class; runtime can raise
  but never lower it for an argument set.
- Unknown/unclassifiable tools default to **state-changing** with
  confirmation required (fail safe), never read-only.
- Existing `security.enforce_tool_confirmation` config behavior (S: can turn
  confirmation off for `requires_confirmation` tools) is preserved for
  non-high-impact compatibility only. **Mission 16 C-07 / E5 rule
  (USER_APPROVED policy, 2026-12-18; implementation NOT AUTHORIZED)**: the
  high-impact class is never disabled or downgraded by that flag; every
  high-impact action requires explicit per-action human approval bound to the
  exact action, target and arguments; a recognized voice phrase or message text
  alone never authorizes a high-impact action, and retry requires a new approval
  plus verification. Security review and tests remain required before
  implementation.
- Taint/boundary/capability/rate-limit checks remain enforced regardless of
  class; classification only adds approval/verification policy.

### 3.1 Safe boundaries

- File operations constrained by existing boundary/file policy (`security/file_policy.py`,
  `_safe_file_write`, allowed dirs); no writes outside allowed roots without
  explicit approval and boundary check.
- Network: SSRF protection (`security/ssrf.py`), taint sink policy prevents
  sending PII/SECRET to `http_request`/web/channel sinks; `http_request`
  writing methods are state-changing.
- Code/subprocess: sandbox/container path with timeouts, network disabled
  where sandbox supports it, mount allowlist, orphan cleanup
  (`ContainerRunner.cleanup_orphans`), subprocess sandbox.
- Browser: existing domain/session controls; clicks/forms/state changes are
  state-changing actions; destructive/irreversible UI actions high-impact.
- Computer/application control (future): must come through an adapter that
  declares target application/window, allowed operations, screenshot/read-back
  verification per action class, and the same approval/audit gate; no
  alternate side channel.

---

## 4. End-to-end flow

### 4.1 Intent recognition

- **Deterministic fast intents** (voice/CLI): existing predicates
  (`_reminder_intent.py`, stop/exit predicates) produce an action intent
  directly without a model when confident; still go through Action Runtime.
- **Model/agent intents**: agents emit tool calls; the planner/coordinator
  proposes plan steps whose tool invocations become action intents. In the
  target runtime, Dialogue Orchestrator passes proposed intents to Action
  Runtime instead of the agent executing tools inline.
- **Scheduled/channel intents**: produced with explicit objective and context
  by the originating component.
- Intent record: objective (user-facing verb phrase), tool + args, target,
  class guess, requested by, session/turn, deadline. Ambiguous or
  underspecified intents must ask a clarifying question or fail validation
  before creating an action record; never guess destructive targets.

### 4.2 Action planning

- Multi-step plans are coordinator plans: each step declares its goal,
  dependencies, tool requirement, and (design addition) success/acceptance
  check and action class.
- Planning is proposal only; Action Runtime owns execution state, approval
  and verification. Plan steps whose predecessors failed/blocked/cancelled
  do not execute (existing coordinator dependency/blocked logic).
- Independent actions within a plan may run in bounded parallel only if they
  touch disjoint targets and have no ordering dependency; dependent and
  shared-target actions remain sequential. Duplicate target + write class
  is serialized by the idempotency ledger keyed by target+fingerprint.

### 4.3 Permission checking

Order of gates (all existing gates retained; Action Runtime adds record
fields and class rules):

1. Input/schema validation (`invalid_input`).
2. Scope/target validation (path allowlist, SSRF, project, file policy).
3. Rate limit (`RATE_LIMITED`).
4. Injection scan and untrusted-content policy.
5. Capability/RBAC check (`CAPABILITY_DENIED`), honoring `default_deny`.
6. Taint/boundary sink policy (`TAINT_VIOLATION` / outbound scan).
7. Action-class approval requirement: if class requires confirmation or tool
   `requires_confirmation`, open/consume `ConfirmationBroker` record. A
   cancelled/expired/denied confirmation blocks execution; preapproved
   records only accepted from the authorized approval layer for the exact
   action+target.
8. Cancellation/deadline check immediately before execution and passed into
   the tool where supported.

Permission state is recorded on the ActionRecord; a block is recorded as a
blocked receipt with category (permission_denied / confirmation denied /
expired / cancelled / invalid_input), never as success.

### 4.4 Execution

- Runs through the existing `ToolExecutor` gate sequence (no second copy of
  the checks); Action Runtime sets `operation_context(task_id=...)` and the
  action ID, invokes, captures `ToolResult`, elapsed time, receipt and
  verification receipt.
- Deadline: per-action budget = min(class budget, turn remaining). The
  executor's bounded runner/worker and tool's own timeout (`browser` 30 s
  etc., `docker_shell_exec` default 60 s max 600 s, `code_interpreter`
  configured) are respected; the earliest bound applies. Tools receive no
  permission to exceed the turn deadline.
- Cancellation (B6 USER_APPROVED policy, 2026-12-18; implementation NOT
  AUTHORIZED): unstarted work may be cancelled; once execution begins, cancel
  where possible and honestly report interruption or uncertain outcome. Unknown
  outcome is never success and no blind retry follows an uncertain outcome; the
  lifecycle `requested -> permission/approval -> claimed -> executing` and the
  distinction between cancellation and confirmed execution outcome are
  preserved. Before start -> blocked/cancelled with no effect. During execution
  -> cooperative tools may abort; non-interruptible calls are fenced/orphaned
  (M9b §4.3), their late result cannot become success for the turn;
  subprocess/container tools are terminated where the tool supports it.
- Output capture: full result may be used by the model in-turn; the action
  record retains bounded safe evidence (`output_refs`, hashes, counts,
  category), never file contents/secrets by default.
- Duplicate-action protection: see §6.

### 4.5 Result verification

**Core principle: JARVIS must never claim an action succeeded merely because
it issued a command. It must verify the resulting state.**

- Every action record separates `execution_state` from
  `verification_result`.
- Verification means an **independent** read-back through a registered
  verifier: re-open the file and compare content/hash, re-query the store to
  see the reminder/record, read page/DOM/state after browser action, inspect
  process/container status, read back calendar/memory entry.
- The `core/verification.py` receipt model is preserved: only the executor
  may issue a `VerificationReceipt`; evidence is snapshotted and bounded;
  `verified` requires `execution_status=succeeded` and
  `verification_status=verified` (deny-by-default otherwise).
- If no verifier exists for the tool/action: result is `not_verifiable`
  (`verification_status=not_verified`). The Action Runtime must not upgrade
  it to verified, and the model/system prompt must state the action's outcome
  honestly ("the command ran; I could not confirm the result" vs "done").
- Verification mismatch is a failure category (`verification_mismatch`); it
  is not retried blindly when a retry could duplicate effect; recovery
  follows the failure class rules below.
- Evidence snapshot reflects what was actually observed; if the tool claims
  success without producing verifiable evidence, the record says so.

### 4.6 Recovery and retry

| Outcome | Retry? | Rule (aligned with `core/failures.py`) |
|---|---|---|
| `invalid_input`, `permission_denied`, confirmation denied/expired | No | Decision/validation problem; fix input or ask user. Confirmation denial never auto-retried |
| `tool_unavailable` before any effect | Yes (bounded, e.g. 1) | No side effect occurred (`_NO_EFFECT_CATEGORIES` includes this) |
| `timeout` / `tool_error` with no effect provable (read-only tools) | Yes (bounded) | `may_retry` + `retry_can_duplicate_effect` false |
| `timeout`/`tool_error` on a class that may have had an effect | No automatic retry | First verify state (read-back) to determine whether effect happened; if not, a new attempt may require new approval (state-changing/high-impact) |
| `verification_mismatch` | Conditional | If read-back proves the intended state absent and tool class is safely retryable/reversible, one corrective retry may be considered with approval as required; otherwise report failure and observed state |
| `process_interrupted` / cancelled / deadline | No automatic retry | New user turn/action; never resume silently |
| Recovery via model re-planning (existing coordinator one bounded recovery attempt) | Allowed for read-only/plan steps | Must not replan around a denied confirmation or bypass capability/taint; no duplicate effect |

Recovery must preserve the original objective/target and failure history
(coordinator already appends retry notes, never substitutes the goal).

### 4.7 Audit trail

- Every action yields:
  - an `ActionRecord` (authority),
  - an `OperationReceipt` in the ledger and `HistoryStore` (durable SQLite:
    `for_task`, `for_project`, `failed`, `blocked`, `integrity_report`,
    `prune`),
  - a `VerificationReceipt` when verification ran,
  - a `ConfirmationRecord` when approval was involved,
  - a hash-chained `AuditLogger` event for security-relevant gates
    (`CAPABILITY_DENIED`, taint, confirmation decisions, tool events),
  - contract events `ACTION_REQUESTED` / `ACTION_COMPLETED` (no raw args or
    outputs; refs/counts only).
- Audit records are queryable by action ID, task ID, project, time, failure
  category, verification status. Integrity verification (`verify_chain`,
  `integrity_report`) remains available. Pruning/retention is bounded by
  history settings; security audit retention is not silently deleted.
- Audit content respects privacy: identifiers, categories, refs, hashes;
  no prompts/transcripts/audio/secrets in telemetry; logs never echo matched
  injection/secret content.

---

## 5. Computer interaction extension (future-facing design)

The action contract is general enough for desktop/application operations
without changing the model:

- An **application adapter** registers tools/actions with: target descriptor
  (app/window/document, no raw sensitive content), supported operations,
  action class, required capability, verifier (state/read-back via app API or
  screenshot/DOM/accessibility tree), timeout, cancellation support.
- Read-only observation (screenshot/accessibility snapshot) is read-only
  class; clicking/typing/state changes are state-changing; deleting/installing/
  permission changes are high-impact requiring explicit approval.
- Verification: screenshot/DOM/ax-tree read-back compared against the
  objective's acceptance check; if verification can't be done, result is
  not-verifiable.
- No adapter may execute without Action Runtime; all gates apply uniformly
  (including taint: screen content with PII/SECRET must not flow to egress
  tools).

---

## 6. Idempotency and duplicate-action protection

1. **Single action registry**: per process/runtime, a thread-safe ledger maps
   `action_id` and `idempotency_key` to active/terminal records; durable
   history stores receipts for cross-restart audit.
2. **Key derivation**: for actions declared idempotent/reversible,
   `idempotency_key = hash(session_id, turn_id, step_id, tool_name,
   canonicalized(args))`. Canonicalization normalizes path separators/case
   where appropriate, URL normalization, sorted JSON args; excludes volatile
   values (timestamps) only when tool semantics allow.
3. **In-flight guard**: a second request with the same key while the first is
   running is rejected/joined with `duplicate_inflight` (no second execution);
   if the first completed with same key and arguments for an idempotent
   action, return its receipt/evidence instead of re-executing (dedup).
4. **Every-attempt ID**: the gate sequence still mints a fresh `operation_id`
   per attempted call (S); for deduped requests the runtime emits no new
   execution—it reports the prior action ID/receipt.
5. **Non-idempotent actions**: no automatic dedup across turns; within one
   turn, a duplicate tool call with identical args to a state-changing tool
   is blocked as `duplicate_action` unless the agent explicitly explains a
   new intent (new action ID with `reason=repeat_explicit`) and confirmation
   rules are satisfied.
6. **Stale results**: results arriving for an action whose turn is no longer
   current are fenced and recorded as orphan outcomes, not applied to session
   state, not spoken, not emitted as current completion.
7. **Coordinator integration**: plan step rows and receipts join by action ID;
   resume after partial failure refuses cancelled runs (S) and for
   side-effecting actions checks prior receipt/verification before re-issuing.

---

## 7. Failure matrix (action-level)

| Failure | Detection | Action record outcome | Retry | Notification |
|---|---|---|---|---|
| Invalid arguments | Schema validation | blocked/failed `invalid_input`, no execution | No (fix input) | Model/user told what was invalid (safe field names) |
| Capability denied | `CapabilityPolicy.check` | blocked `permission_denied`, receipt with refusal | No | Clear refusal, no silent fallback tool |
| Taint/boundary violation | Taint/sink or outbound scan | blocked, security event | No | Refused; no data sent |
| Confirmation denied | `ConfirmationBroker` decision | blocked `denied`, receipt with `confirmation_id` | No (decision) | Reply states user declined |
| Confirmation expired / never approved | Broker consume/expiry | blocked `expired`/`not_approved` | New confirmation if user asks | Honest "not run—approval expired" |
| Rate limited | RateLimiter | blocked `rate_limited`, retry-after | No immediate retry loop | Backoff/refusal message |
| Tool timeout | Tool/turn deadline | failed `timeout`; verify whether effect occurred when class may write | Read-only: bounded retry; writing: verify first | Explicit timeout + unknown/verified state |
| Tool error | Exception/tool failure | failed `tool_error` with category | Per §4.6 | Explicit error category, not "done" |
| Verification mismatch | Read-back disagrees | final `verification_failed` even if tool reported success | Conditional verify-then-recover | State observed vs expected, honest wording; never claim success |
| Not verifiable | No verifier registered | execution status as returned; verification `not_verified`/`not_verifiable` | N/A | "Ran; result not independently verified" |
| Cancelled before start | Token/deadline check | blocked `cancelled`, nothing executed | No | Turn terminal; no tool ran |
| Cancelled during execution | Fence/orphan | orphan or cancelled if tool observed cancel | No | Output stopped; state maybe changed — verify if safe |
| Duplicate in-flight/detected | Idempotency ledger | blocked `duplicate_action`/dedup reference | No | Report prior result |
| Process crash mid-action | Startup journal/receipt scan | unknown/interrupted; no auto retry | Verify state before any new attempt | On next interaction, report interrupted action honestly |

---

## 8. Comparison with existing implementation and migration dependencies

| Area | Existing | Target change | Dependency |
|---|---|---|---|
| Tool gates | In `ToolExecutor`, complete sequence | Retained; wrapped by Action Runtime, no duplicated gates | P2-4, P5-2 |
| Classification | `requires_confirmation` + read/write tool sets | Add explicit four-class metadata and runtime derivation; existing flags respected | Mission 13 design; needs security review |
| Receipts/verification | `OperationReceipt`, `VerificationReceipt`, `HistoryStore`, `AuditLogger` | Join all by `action_id`; ActionRecord as authoritative state; add idempotency ledger | P5-1/P5-2 |
| Planning | Coordinator plan steps with goal/kind and recovery | Add explicit objective/class/acceptance metadata and route tool calls through Action Runtime | P2-2, P5-1 |
| Voice actions | None (voice bypasses tools); confirmation never available in voice | Dialogue Orchestrator proposes intents to Action Runtime; confirmation via voice/surface broker with expiry; no bypass | P1, P2, P5-2 (roadmap) |
| Timeouts/cancel | Per-tool timeouts, coordinator step checks, `ToolExecutor.cancel()` | Uniform action deadline + orphan accounting; tool-cooperative cancellation where supported | P1-3, P5-1/P5-4 |
| Computer interaction | Browser/shell/docker/code tools with own controls | Adapter contract for app/computer actions with class/verification/approval | Future mission after P5; no new capability claimed now |

Constraints: no change to security config defaults (`enforce_tool_confirmation`,
`default_deny`, capability policies) or tool schemas in this design mission;
existing security tests must pass; no real actions executed.

---

## 9. Open questions

1. **Confirmation enforcement flag vs high-impact class (E5 USER_APPROVED
   policy, 2026-12-18; implementation NOT AUTHORIZED)**: high-impact actions
   are always exempt from `security.enforce_tool_confirmation` and require
   explicit per-action human approval bound to exact action, target and
   arguments; recognized voice/message text alone never authorizes them.
   Security review and tests remain required before implementation.
2. **Verification coverage**: which current tools have registered verifiers?
   Need an inventory; priority list for adding read-back verifiers (file
   write/patch, reminders, memory manage already snapshot; shell/browser/
   docker need stronger read-back).
3. **Shell command classification (E4 USER_APPROVED policy, 2026-12-18)**:
   use a small explicitly curated read-only shell allowlist; unknown commands
   are not automatically safe; file modifications, deletions, redirects,
   environment changes, network/system changes and compound commands are
   state-changing or high-impact and require explicit approval. Exact allowlist
   entries and implementation remain open; implementation NOT AUTHORIZED.
4. **Plan acceptance checks**: who authors per-step success criteria — model,
   planner, or deterministic verifier registry? Risk of model grading itself.
5. **Action record durability (E1 USER_APPROVED policy, 2026-12-18)**: important
   state-changing and high-impact actions require a durable SQLite write-ahead
   ActionRecord with append-only transitions written before execution; after a
   crash unfinished actions are treated as unknown and never auto-resumed or
   retried. Retention/pruning policy remains UNRESOLVED; implementation NOT
   AUTHORIZED.
6. **Idempotency for external systems (E3 USER_APPROVED policy, 2026-12-18)**:
   never claim an external action was successfully sent without delivery
   evidence; use provider idempotency keys when supported; unknown external
   outcomes must not auto-retry and retry requires fresh user approval plus
   verification. "May have sent" state must be reported honestly; no
   exactly-once promise.
7. **Retention (E1/E2 retention UNRESOLVED)**: how long receipts/audit/action
   records and the idempotency ledger are kept (`HistoryStore.prune` exists);
   security audit retention separate. No retention policy is approved.
8. **Multi-surface simultaneous actions (E2 USER_APPROVED policy, 2026-12-18)**:
   voice + channel + scheduler targeting the same resource must not execute
   conflicting actions concurrently; a persistent idempotency ledger with
   unique action identity and target-level locking is required. Ledger
   retention/lifecycle remains UNRESOLVED; implementation NOT AUTHORIZED.

## 10. Risks

- **False success language**: even with records, model phrasing can overstate
  verification; system prompt/tool result content must force honest status
  wording; tests should check spoken/text confirmation reflects
  `verification_status`.
- **Gate duplication divergence**: wrapping `ToolExecutor` must not skip or
  reorder gates; single sequence, tested at each gate.
- **Over-blocking**: class-derived confirmation could make routine actions
  annoying; defaults should rely on measured tool spec classification, and
  changes need UX review; do not lower safety for convenience.
- **Approval fatigue**: batching or implicit preapproval defeats the purpose;
  keep exact action+target binding and expiry.
- **Cancellation illusion**: in-flight shell/browser/docker actions may
  complete after cancel; verify-before-retry and honest reporting are
  mandatory.
- **Idempotency false confidence**: identical arguments do not always mean
  identical intent (e.g. "type hello again"); flagging duplicate may block a
  legitimate repeat; requires explicit repeat path.
- **Performance**: per-action journaling/verification adds latency to simple
  actions; read-only fast paths should not incur write-ahead fsync unless
  required.

## 11. Acceptance criteria (later implementation)

- [ ] Every side effect from voice, CLI, server, channels and scheduler goes
      through Action Runtime; no tool executes inline outside it; existing
      gates, confirmations, taint, capability and rate limits still pass
      existing tests.
- [ ] Every action has a unique action ID, explicit objective, execution
      state, permission state, result evidence, verification result and
      failure reason recorded and queryable.
- [ ] Action classes drive approval requirements; unknown tools default to
      state-changing; high-impact actions always require explicit approval and
      cannot be silently downgraded.
- [ ] Read-back verification is invoked where a verifier exists; unverified/
      not-verifiable actions are reported honestly; success is never claimed
      from command issuance alone (test spoken/text output).
- [ ] Idempotency ledger prevents duplicate in-flight and duplicate
      idempotent execution; non-idempotent writing tools are never auto-retried
      when effect is possible; retries verify state first.
- [ ] Cancellation/deadline blocks not-yet-started actions, fences in-flight
      results, terminates subprocess/container tools where supported, and
      records orphan outcomes without applying stale results.
- [ ] Audit trail: receipt/history/confirmation/verification/security audit
      entries join by action ID; integrity checks pass; no content/secret
      leakage in telemetry or logs.
- [ ] Failure matrix scenarios pass with fault-injection (fake tools):
      denial, expiry, taint, capability, timeout, verification mismatch,
      tool error, duplicate, cancel, crash recovery.
- [ ] Voice confirmation path works without bypassing the broker and respects
      expiry; no new computer-interaction capability is claimed until an
      adapter with the same contract exists.
