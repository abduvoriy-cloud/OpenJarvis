# User Approval Required (Mission 16)

**Mission 16 — decision sign-off register.**
**Status: ALL 16 ENTRIES UNANSWERED — NO USER APPROVAL RECORDED.**
**A recommendation in this document is not an approval.**

Date: 2026-12-18. This register lists every decision that requires explicit
user/product/security approval before implementation or a default change may
proceed. It is the authoritative pending-approval list for Mission 16. No entry
is approved by silence, by a documentation test, by a design document, by a
recommended option, or by a recognized voice phrase/message text. The Mission 15
`IMPLEMENTATION_DECISION_REGISTER.md` status of every decision remains
unapproved; this document restates and expands the pending user choices without
recording a decision.

**Mission 17 historical note (2026-12-18):** this file remains the historical
Mission 16 pending register. On 2026-12-18 the user gave explicit confirmations
for 16 policies (A3, A5, B6, C5, C7, D4, D5, D6, D8, E1, E2, E3, E4, E5, F3,
F4). Those approvals are registered individually in the single canonical
Mission 17 approval register, `FINAL_ARCHITECTURE_DECISION_REGISTER.md` §5,
with implementation authorization **NOT GRANTED**. The 16 entries below are not
edited, were `PENDING — NOT APPROVED` in Mission 16, and remain the Mission 16
historical record; no duplicate approval register is created here.

How to use this register:

1. Read the exact decision and recommended option.
2. Choose one option (or write a modified option in the user's own words) for
   each numbered entry, or explicitly decline/defer it.
3. Record the approver, date, chosen option, conditions and any evidence
   reference in `FINAL_ARCHITECTURE_DECISION_REGISTER.md` §4 approval template
   and update the status only then.
4. Do not infer approval from this document, from tests, from a physical
   calibration run, or from a recognized phrase.

Legend: **Pending** = no answer recorded; **Recommended** = proposal only;
**Reversibility** describes how costly the decision is to undo after
implementation, not whether it may be implemented now. All entries are
**PENDING — NOT APPROVED**.

---

## 1. Chat / channel surface policy

### 1. A3 — Stateless HTTP session behavior

- **Exact decision:** When `POST /v1/chat/completions` is called without
  `session_id`, choose whether the server (a) creates an ephemeral session
  through `SessionRegistry`/`TurnRunner` with `session_kind=ephemeral` and no
  persistence by default, (b) creates a persistent server-side session, or (c)
  bypasses the runtime session path.
- **Recommended option:** (a) ephemeral session through the single runtime
  path, no persistence by default; a supplied valid `session_id` attaches under
  authorization. The same request must still obey fencing, admission, Context
  Broker and Action Runtime.
- **Alternatives:** (b) persistent-by-default server sessions (different
  privacy/retention profile, requires storage/retention policy); (c) direct
  bypass of runtime (rejected as unsafe: second prompt/routing/action path and
  cross-talk risk).
- **Advantages/risks:** (a) keeps stateless API semantics, isolates concurrent
  requests, and removes the second orchestration path; risk is clients that
  expected implicit history get none unless they pass a session id. (b) gives
  implicit history but creates retention/identity questions. (c) least work now
  but violates the single-authority contract and 2.0-76 cross-talk finding.
- **Impact:** server HTTP route/orchestration, session registry, admission,
  privacy/retention docs and tests.
- **Reversibility:** High for (a)/(b) before implementation; after
  implementation, switching default persistence changes stored user data and
  needs migration/retention handling.
- **Consequence if pending:** server implementation must keep current behavior
  and cannot unify stateless HTTP onto the runtime; GATE/phase work that
  touches `/v1/chat/completions` remains blocked.

### 2. A5 — Channel delivery failure semantics and canonical channel identity

- **Exact decision:** Confirm that turn terminal state is decided locally and
  is never rewritten by channel delivery failure (`TURN_COMPLETED` is emitted
  before/independent of adapter delivery), with bounded delivery retry and
  pending-response metrics; and that channel/webhook identity maps
  `(channel_type, sender_id)` to the canonical `session_id` via the canonical
  store adapter, not a parallel dialogue store. Includes the delivery
  retry/notification behavior visible to the user.
- **Recommended option:** Local terminal state, bounded adapter delivery retry,
  no rewrite of `TURN_COMPLETED`; canonical identity via the adapter. User sees
  an honest delivery-failure notice/metric rather than a rewritten turn state.
- **Alternatives:** (a) emit `TURN_COMPLETED` only after delivery succeeds
  (makes turn completion depend on external channel availability and can hide
  completed local work); (b) no delivery retry/notification (silent loss);
  (c) keep a separate channel dialogue store (rejected by C-03/A6).
- **Advantages/risks:** Local terminality keeps session state deterministic and
  testable; risk is users/operators expecting "completed" to mean "delivered",
  so UI/labels must distinguish local completion from delivery. Waiting for
  delivery improves end-to-end meaning but couples turn state to network
  failures and retries.
- **Impact:** 9b `TURN_COMPLETED` semantics, channel adapter, webhook/session
  mapping, delivery metrics, user-visible wording, canonical store migration.
- **Reversibility:** Medium — changing terminal semantics later changes event
  consumers/UI and possibly stored session history; identity mapping rollback is
  flag-off (master plan §4.1), terminal wording change is broader.
- **Consequence if pending:** channel delivery and canonical channel identity
  work cannot be finalized; `A6` mapping may be implemented in a copy but cannot
  be enabled with ambiguous terminal semantics.

## 2. Cancellation boundaries and fast-lane policy

### 3. B6 — In-flight action cancellation / point-of-no-return policy

- **Exact decision:** Confirm the explicit action-state boundary: cancellation
  before `claimed` prevents execution; once an effectful tool is
  `claimed`/executing, cancellation marks the work interrupted/unknown, prevents
  further side effects only where the tool supports a cancellation token, records
  orphan state, and requires read-back verification and new approval before any
  retry. Irreversible actions are marked at `claimed`.
- **Recommended option:** Explicit `requested -> permission/approval -> claimed
  -> executing` state machine with the `claimed` boundary as point of no return
  for un-tokenized effects; honest unknown/interrupted outcome, no blind retry.
- **Alternatives:** (a) allow best-effort cancellation after `claimed` and
  report success if the tool returns (risks hidden partial effects and duplicate
  retries); (b) block all effectful actions from ever being canceled (simpler
  but leaves users unable to stop long effects and still needs orphan
  handling); (c) auto-retry after interruption (rejected: duplicate effects).
- **Advantages/risks:** Recommended makes point-of-no-return testable and
  protects users from duplicate effects; risk is users expecting "Stop" to undo
  an already-claimed action will instead see an honest interrupted/unknown
  state and may need verification/manual confirmation.
- **Impact:** Action Runtime state machine, confirmation/approval flow, action
  terminal wording, audit, supervisor orphan accounting, tests.
- **Reversibility:** High in design; after implementation, changing
  point-of-no-return/retry semantics changes safety guarantees and audit
  evidence, requiring a policy revision.
- **Consequence if pending:** effectful-action execution/cancel implementation
  and voice-action confirmation cannot proceed; only read-only design work may
  continue.

### 4. E5 — High-impact authorization non-bypass rule

- **Exact decision:** Adopt the rule that every high-impact action requires
  explicit per-action human approval bound to the exact action, target and
  arguments; `security.enforce_tool_confirmation` may disable/downgrade
  confirmation only for non-high-impact tools and must not weaken high-impact
  actions; a recognized voice phrase or message text alone never authorizes a
  high-impact action; retries require new approval plus read-back verification.
- **Recommended option:** Adopt the non-bypass rule as a safety override of the
  existing config flag for high-impact only; keep existing non-high-impact
  confirmation behavior unchanged.
- **Alternatives:** (a) preserve the current flag semantics for all tools
  (rejected: a config switch can disable high-impact confirmation); (b) let a
  recognized voice confirmation phrase authorize high-impact (rejected: spoofable
  text/audio and no exact binding); (c) permanently pre-approve selected tool
  families (rejected: violates per-action exact binding).
- **Advantages/risks:** Strongest protection for destructive/security-sensitive
  actions and consistent with existing confirmation broker's exact binding/TTL;
  risk is a stricter behavior change for users who previously relied on
  `enforce_tool_confirmation=false` for high-impact tools, and voice users need
  an interactive approval flow. Requires explicit security-owner review.
- **Impact:** `ACTION_RUNTIME_DESIGN.md` §3/§9/§11, master plan §3.1/§7/§9,
  `security/confirmation.py` consumer behavior, `enforce_tool_confirmation`
  tests, voice confirmation broker path, ActionRecord audit.
- **Reversibility:** Low after implementation — weakening a safety boundary
  requires a new explicit security decision and re-testing; before
  implementation, easily changed in docs.
- **Consequence if pending:** high-impact action confirmation cannot be
  implemented or changed; any implementation retaining the flag bypass is not
  authorized by this architecture package.

### 5. C5 — 2B fast-lane quality gate and voice default

- **Exact decision:** Decide, after the fixed prompt-set quality and physical
  voice-baseline measurements exist, whether the 2B fast lane may ever be
  enabled for voice/implementation, with what quality threshold, and whether it
  is default-on or opt-in; also confirm 2B stays hard-excluded from
  arithmetic/word problems/proofs regardless, and that enabling a default or
  threshold requires this approval.
- **Recommended option:** Keep 2B fast lane gated and **off by default** for
  now; hard-exclude 2B from arithmetic/proofs; if quality evidence later meets
  an owner-agreed threshold, propose opt-in first and require another explicit
  user approval before any default-on.
- **Alternatives:** (a) enable 2B by default after threshold (needs strong
  quality + voice latency evidence; risk of arithmetic/proof failures and voice
  baseline regression); (b) opt-in fast lane (retains user control; more
  configuration/UX); (c) drop 2B from routing entirely (simpler but loses
  potential latency benefit; must re-evaluate routing table).
- **Advantages/risks:** Recommended protects voice quality and correctness while
  preserving optionality; risk is slower turns than a default-on fast lane would
  give. Enabling early risks 2B arithmetic degradation (2.0-79) and
  unmeasured voice regression.
- **Impact:** Routing defaults/weights, `INTELLIGENCE_ROUTING_DESIGN.md`,
  Mission 11 measurement gates, `MEASURED_OFFLOAD` unchanged, voice turn
  latency expectations.
- **Reversibility:** Medium — a default change affects user-visible latency
  quality and routing disclosure; can be reverted but requires new evidence and
  re-testing.
- **Consequence if pending:** fast lane stays off/gated; routing implementation
  cannot enable or tune it; C1/C4/C8/C13 measurements remain the evidence gate.

## 3. Memory ownership, trust, retention and verification

### 6. D4 — User-approved preferences

- **Exact decision:** Require explicit per-item user approval (showing exact
  text, surface flow, approval record) before any extracted fact is promoted
  to a persistent preference; extracted facts never become approved preferences
  without approval; approval is separate from general action confirmation and
  never inferred from silence or a recognized command alone. Define approval
  record and revocation/forget command.
- **Recommended option:** Explicit approve/revoke flow on every surface; store
  approval metadata (who/when/source/scope); revocation removes the preference
  from future retrieval.
- **Alternatives:** (a) auto-promote recurring extracted facts (faster personalization
  but privacy/safety risk and false memory); (b) manual only via CLI/UI and no
  voice approval (simpler for voice safety but less convenient); (c) treat any
  user statement "remember that..." as approval (spoofable/ambiguous; rejected).
- **Advantages/risks:** Recommended avoids silently storing preferences from
  untrusted or ambiguous text and gives revocation; risk is extra user friction
  and need for consent UX across surfaces. Auto-promotion risks wrong or
  sensitive preferences being recalled as approved.
- **Impact:** Memory Engine preference layer, Context Broker assembly,
  approval/revocation surface, telemetry/privacy, tests.
- **Reversibility:** High for future preferences; already-stored unapproved
  data would need deletion/backfill if rules change.
- **Consequence if pending:** preference approval/promotion and voice memory
  wiring cannot be implemented; memory architecture remains partial.

### 7. D5 — Document trust tiers and deletion effect

- **Exact decision:** Decide that indexed documents carry an explicit trust
  tier + source label, their content is untrusted reference data (fenced, never
  instructions), and deleting a source marks/removes derived facts per an
  approved policy with provenance/read-back; no silent trust escalation.
- **Recommended option:** Every document untrusted by default with explicit
  label; deletion removes/annotates derived facts and reports what was removed;
  trust changes only by explicit user action.
- **Alternatives:** (a) treat local user documents as trusted instructions
  (rejected: prompt injection can escalate policy/permissions); (b) leave
  derived facts after source deletion (privacy/staleness risk, simpler);
  (c) hard-delete all document vectors/facts immediately without report (fast
  but less auditable).
- **Advantages/risks:** Recommended limits injection escalation and keeps
  provenance; risk is extra labels/UX and some document Q&A may be more
  conservative. Trusting local docs risks injection-driven actions.
- **Impact:** Memory Engine trust/layer metadata, Context Broker fencing,
  injection boundaries (E7), deletion workflows, privacy docs.
- **Reversibility:** Medium — trust labels/deletion behavior affect stored data
  and user expectations; policy change requires new approval.
- **Consequence if pending:** document ingestion trust policy and deletion
  semantics cannot be implemented; document/memory features remain blocked.

### 8. D6 — Memory retention / TTL policy

- **Exact decision:** Keep existing `ttl_days=0` (never expire) semantics
  unchanged until an explicit retention policy is approved; define default TTLs
  separately for ephemeral/temporary context, episodes, preferences and
  extracted facts; ensure deletion is verifiable/documented and user data is not
  auto-deleted without approval.
- **Recommended option:** Preserve current no-expiry default for existing data;
  introduce per-layer TTL policy only after user chooses values and visibility,
  with deletion reports/backups and no silent auto-delete.
- **Alternatives:** (a) set finite default TTLs now (privacy storage limit but
  can delete data users expect to keep); (b) keep everything forever (no
  automatic deletion; storage/privacy growth); (c) user-configured per-layer
  TTLs only (flexible but more configuration and requires backups/rollback).
- **Advantages/risks:** Recommended is non-destructive and avoids surprise data
  loss; risk is unbounded data growth and privacy exposure unless the user
  chooses TTLs. Finite defaults risk deleting user data without consent.
- **Impact:** Memory Engine TTL/expiry, backup/rollback, privacy docs,
  retention tests, user data lifecycle.
- **Reversibility:** Low after data is auto-deleted — deletion is destructive;
  before implementation it is easy to change.
- **Consequence if pending:** no changes to retention/TTL defaults; memory
  expiry work cannot implement automatic deletion.

### 9. D8 — Memory write read-back and success wording

- **Exact decision:** Require every memory write to return/store a receipt with
  read-back outcome (confirm persisted row/text/scope/trust/expiry); `add=true`
  is not enough; failure reports `not_saved`/`write_failed` and never reports
  saved; duplicate/conflict resolution recorded separately from extraction
  output.
- **Recommended option:** Mandatory read-back receipt joined to turn/action ID
  and explicit not-saved failure; conflict/dedup recorded in receipt.
- **Alternatives:** (a) trust store return value as success (current risk
  2.0-80 false-saved wording; faster but dishonest); (b) read-back only for
  high-impact writes (simpler but memory correctness gap for normal writes);
  (c) asynchronous verification after reporting saved (misleading interim
  claim; rejected).
- **Advantages/risks:** Recommended gives honest memory state and testability;
  risk is extra read-back latency and stricter error handling, plus store APIs
  must support scope/trust/expiry verification.
- **Impact:** Memory Engine write path, Context Broker/user wording, tests,
  defect 2.0-80 path, receipt/audit schema.
- **Reversibility:** High — wording/verification can be strengthened later;
  weakening an implemented read-back contract would reduce safety.
- **Consequence if pending:** read-back write verification cannot be
  implemented; memory write reporting remains unapproved and 2.0-80 remains
  open.

## 4. Action durability, idempotency, external effects and shell policy

### 10. E1 — ActionRecord durability and retention

- **Exact decision:** Persist ActionRecord to SQLite (or existing HistoryStore
  DB) with a write-ahead record before any state-changing/high-impact
  execution, append-only transitions; on restart in-flight effect-possible
  actions are marked unknown/needs verification and never auto-resumed or
  auto-retried; choose retention/pruning policy; allow in-memory records only
  for read-only actions if retention policy permits.
- **Recommended option:** Durable SQLite write-ahead ActionRecord for all
  state-changing/high-impact actions, append-only transitions, unknown state on
  crash, explicit retention/pruning with audit/backup, read-only in-memory
  allowed.
- **Alternatives:** (a) in-memory ActionRecord only (fast/simple but crash
  loses action state and audit; rejected for effectful actions); (b) durable
  only for high-impact, memory for state-changing (reduces overhead but misses
  crash ambiguity for state-changing effects); (c) external database (adds
  dependency beyond local SQLite; not needed now).
- **Advantages/risks:** Recommended makes crash recovery/audit honest; risk is
  write latency/storage and schema migration for the action store, plus user
  must choose retention. In-memory risks duplicate effects after crash.
- **Impact:** Action Runtime, HistoryStore/AuditLogger, recovery/supervisor,
  idempotency ledger, retention/privacy docs, tests.
- **Reversibility:** Medium — once durable records exist, changing store
  schema/retention needs migration; audit history is valuable and not trivially
  undone.
- **Consequence if pending:** durable ActionRecord and crash-recovery contract
  cannot be implemented; Action Runtime remains design-only.

### 11. E2 — Idempotency ledger and target-level locking

- **Exact decision:** Use ledger key
  `(session_id, turn_id, step_id, tool_name, canonical_args_digest)` plus
  optional provider idempotency key, states
  `claimed/executing/succeeded/failed/unknown`, claim before execution,
  duplicate in-flight/terminal returns the existing record (no second
  execution), with a target-level lock for shared resources across surfaces;
  persisted with ActionRecord; decide lifecycle/retention.
- **Recommended option:** Persistent idempotency ledger co-located with
  ActionRecord, canonical-arg digest + target lock, duplicate returns existing
  record, retention tied to ActionRecord policy.
- **Alternatives:** (a) per-turn in-memory dedup only (no cross-restart/surface
  protection; risks duplicate effects); (b) provider idempotency keys only
  (unavailable for local tools/files/shell); (c) no target lock (concurrent
  voice/channel actions can race). All alternatives are weaker for shared
  targets.
- **Advantages/risks:** Recommended prevents duplicate side effects and races;
  risk is lock contention/deadlock handling, canonicalization bugs and extra
  storage. Over-broad locks can block unrelated actions; under-broad keys can
  miss duplicates.
- **Impact:** Action Runtime, ToolExecutor wrapper, target locks, ActionRecord,
  coordinator/agent planning, async concurrency, tests.
- **Reversibility:** Medium — ledger schema/key format changes after actions
  are recorded require migration; behavior change affects safety guarantees.
- **Consequence if pending:** idempotency/target locking cannot be implemented;
  concurrent action execution and retry flows remain blocked.

### 12. E3 — External-effect idempotency limits

- **Exact decision:** When an external API supports an idempotency key, send
  it; when unsupported, record `external_idempotency=unsupported` and report
  outcome honestly (`sent` only with delivery evidence, otherwise
  `possibly_executed`/`unknown`), never auto-retry ambiguous external effects,
  and require a new user approval + state verification before another attempt;
  no exactly-once promise.
- **Recommended option:** Honest outcome classification + no automatic retry of
  ambiguous external effects; provider key when available, recorded
  unsupported otherwise; read-back/verification where available.
- **Alternatives:** (a) retry ambiguous external calls automatically (risk
  duplicate messages/posts/orders; rejected); (b) require provider keys for all
  external tools (many APIs lack them; would disable useful integrations);
  (c) assume success on timeout (dishonest, can hide failure).
- **Advantages/risks:** Recommended avoids duplicate external effects and
  overclaiming; risk is more `possibly_executed/unknown` outcomes requiring user
  verification/manual action, and some workflows become slower.
- **Impact:** Action Runtime external adapters, channel send behavior,
  user-facing wording, audit, approval flows.
- **Reversibility:** High — the honesty rules can be refined with evidence;
  auto-retry once allowed would create real external side effects and is hard
  to undo.
- **Consequence if pending:** external actions and channel sends cannot adopt
  the idempotency/reporting contract; ambiguous external outcomes stay
  unhandled in architecture implementation.

### 13. E4 — Shell command classification policy

- **Exact decision:** Adopt a conservative shell classification: do not trust
  arbitrary shell parsing; only an explicit allowlist of read-only commands/
  forms may classify read-only; compound commands/redirects/unknown shell/env
  changes/network/container/system operations are at least state-changing;
  system/credential/destructive targets are high-impact; runtime may raise a
  tool's spec minimum class but never lower it.
- **Recommended option:** Small curated read-only allowlist; everything else
  defaults to state-changing or high-impact as above; runtime may escalate only.
- **Alternatives:** (a) use a shell parser/AST classifier (complex,
  shell-dependent, security bypass risk; not recommended as sole authority);
  (b) classify all shell calls high-impact (safest but heavy friction for safe
  read-only commands); (c) trust model-supplied risk labels (rejected: model
  output is untrusted).
- **Advantages/risks:** Recommended is simple and secure-by-default; risk is
  false state-changing/high-impact classification of safe commands, adding
  approval friction. Over-broad parser trust risks bypasses.
- **Impact:** Action Runtime classification metadata, security policy,
  confirmation flow (E5), tool specs, tests/allowlist docs.
- **Reversibility:** High in design; after implementation, changing class
  policy changes approval friction/safety; allowlist can be expanded with tests.
- **Consequence if pending:** shell/tool action classification cannot be
  implemented; high-impact confirmation cannot be fully enforced for shell.

## 5. Supervisor, model service, and device recovery policy

### 14. F3 — Model-service process control scope

- **Exact decision:** Confirm the runtime/Residency Governor may request model
  loads via the Ollama API and use existing keep-alive/prefer-model/probe, but
  does not start/stop/kill/restart the Ollama process or change OS/GPU settings
  by default; absence/unavailability is failure class 4 (user intervention
  required); stronger process control needs separate user approval/security
  review.
- **Recommended option:** API-only supervision/report/load-request; never
  control the Ollama process/OS/GPU settings; unavailable → class 4 report.
- **Alternatives:** (a) allow runtime to start/stop/restart Ollama (recovers
  automatically but violates live-process safety, can kill active models/users,
  needs OS permissions); (b) allow restart only on explicit admin action
  (still needs approval/security review and process ownership); (c) allow
  changing GPU settings (high risk; not recommended).
- **Advantages/risks:** Recommended preserves process/hardware boundary and
  avoids surprising service control; risk is automation cannot recover a dead
  Ollama process and needs user intervention. Auto-restart risks disrupting
  other model users/process state.
- **Impact:** Residency Governor, Task Supervisor, health/failure class 4,
  startup/shutdown docs, tests with fake Ollama.
- **Reversibility:** Low once the runtime can kill/restart shared OS services —
  process control is high-consequence; before implementation, easy to change.
- **Consequence if pending:** model-service supervision remains report/load
  request only; no process-control implementation authorized.

### 15. F4 — Audio device failure reopen / user re-arm policy

- **Exact decision:** On microphone/speaker open/read/write failure, decide:
  cancel affected turn, release lease, fence late audio, attempt a bounded
  reopen only for the active non-disarmed session if policy allows with
  backoff; if reopen fails, disarm cleanly, notify the user and require explicit
  user re-arm; never auto-rearm a disarmed wake session and never busy-spin.
  Choose reopen attempts/timeout policy (measured with fake devices then
  physically validated).
- **Recommended option:** Bounded reopen for active non-disarmed session only;
  failure → disarm + notify + explicit user re-arm; never auto-rearm disarmed;
  no spin.
- **Alternatives:** (a) no reopen attempt at all → immediate disarm+notify
  (simpler/safer but worse transient USB/device hiccup recovery); (b) unlimited
  or aggressive reopen retries (risk busy-spin, device contention, resurrecting
  user-disarmed mic; rejected); (c) auto-rearm after failure (violates disarmed
  invariant/user safety; rejected).
- **Advantages/risks:** Recommended recovers transient failures without
  violating disarmed safety; risk is policy complexity and need to tune bounded
  attempts/timeout with fake and physical tests; user may need to re-arm after a
  real failure.
- **Impact:** Voice Engine device lease, `_wake_supervisor.py` disarmed
  invariant, `_wake_runtime.py` lock/state, supervisor failure matrix,
  audio/device tests.
- **Reversibility:** High in design; after implementation, reopen/re-arm
  behavior affects user privacy/mic ownership and needs re-validation.
- **Consequence if pending:** audio device recovery implementation is blocked;
  voice loop remains YELLOW — NOT READY and disarmed invariant must be
  preserved without change.

### 16. C7 — 9B interactive escalation policy

- **Exact decision:** Confirm 9B is permitted only on explicit user/agent
  escalation with clear notice, never automatic and never speculative preload;
  if unavailable/pressure/timeout, degrade honestly to MAIN with
  `escalation_error`/reason and no silent substitution; decide whether 9B is
  interactive-capable at all (blocked on measurements + product approval) and
  the escalation UX.
- **Recommended option:** Explicit-only 9B escalation with notice; no auto-
  escalation from complexity; honest fallback to MAIN with recorded reason;
  interactive 9B remains blocked until measurement + product approval.
- **Alternatives:** (a) automatic complexity-based 9B escalation (latency/memory
  risk, no user notice; rejected now); (b) background-only 9B (safer latency but
  limits deep-answer interactivity); (c) disable 9B completely (simpler but
  loses explicit deep reasoning path).
- **Advantages/risks:** Recommended keeps interactive latency predictable and
  user informed; risk is slower/fewer deep answers unless user explicitly
  escalates, and 9B fit/speed on the laptop remains limited. Auto-escalation
  risks swapping/thrash and surprising latency.
- **Impact:** Routing/Governor escalation path, model residency/swap,
  user-visible wording, routing disclosure fields, Mission 11 measurement
  gates.
- **Reversibility:** High — escalation default/UX can be changed; any change to
  automatic escalation affects latency/memory and needs new approval.
- **Consequence if pending:** 9B escalation implementation/UX cannot proceed;
  default remains explicit-only and interactive 9B blocked.

---

## 6. Approval ledger (all PENDING)

| # | Decision | Recommended option | Status | Approved option / date (leave blank until decided) |
|---|---|---|---|---|
| 1 | A3 | Ephemeral runtime session, no persistence by default | **PENDING — NOT APPROVED** | |
| 2 | A5 | Local terminal + bounded delivery retry; canonical channel identity | **PENDING — NOT APPROVED** | |
| 3 | B6 | Explicit claimed boundary, honest interrupted/unknown, no blind retry | **PENDING — NOT APPROVED** | |
| 4 | E5 | High-impact non-bypass; exact per-action approval; voice text never authorizes | **PENDING — NOT APPROVED** | |
| 5 | C5 | 2B fast lane off/gated, hard-excluded from arithmetic/proofs | **PENDING — NOT APPROVED** | |
| 6 | D4 | Explicit per-item preference approval + revocation | **PENDING — NOT APPROVED** | |
| 7 | D5 | Untrusted document tier + provenance-aware deletion | **PENDING — NOT APPROVED** | |
| 8 | D6 | Keep no-expiry default until TTL policy approved | **PENDING — NOT APPROVED** | |
| 9 | D8 | Mandatory read-back receipt and honest not-saved wording | **PENDING — NOT APPROVED** | |
| 10 | E1 | Durable write-ahead ActionRecord for effectful actions | **PENDING — NOT APPROVED** | |
| 11 | E2 | Persistent idempotency ledger + target locks | **PENDING — NOT APPROVED** | |
| 12 | E3 | Honest external-effect status; no auto-retry of ambiguous effects | **PENDING — NOT APPROVED** | |
| 13 | E4 | Curated read-only shell allowlist; secure-by-default classes | **PENDING — NOT APPROVED** | |
| 14 | F3 | API-only model service; no process/OS/GPU control | **PENDING — NOT APPROVED** | |
| 15 | F4 | Bounded reopen for active non-disarmed session; explicit re-arm on failure | **PENDING — NOT APPROVED** | |
| 16 | C7 | Explicit-only 9B escalation with honest fallback; no auto-escalation | **PENDING — NOT APPROVED** | |

**No entry above is approved.** Any future approval must be recorded in the
user's/owner's own words against the exact option; a doc test or the presence of
this table cannot satisfy approval.
