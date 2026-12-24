# Mission 17 — User Decision Formalization Report

**Mission 17 — documentation-only decision formalization, architecture consistency audit and documentation integrity.**
**Final verdict: DOCUMENTATION COMPLETE**
**Date: 2026-12-18.**
**16 policies are USER_APPROVED; remaining decision rows are not user-approved. Technical readiness is NOT ESTABLISHED; measurements are INCOMPLETE; implementation authorization is NOT GRANTED; implementation completion is NOT APPLICABLE; physical acceptance is NOT VERIFIED; GATE 0–5 remain NOT PASSED.**

This report records the documentation-only registration of 16 explicit user
policy approvals from the Mission 16 conversation, the cross-document
consistency audit, the B4/C5 investigation, the open-decision register, the
authorization boundary and the verification evidence. It changes no production
source, configuration, routing, model/STT/TTS/offload, microphone, speaker,
wake, listener, Ollama, Windows or GPU setting, runs no downloads/installs and
performs no hardware or live-service test.

## 1. Objective

Formalize the 16 explicit user-approved policies without changing their
meaning, combining decisions, marking unresolved technical details as approved,
inventing B4 approval, altering C5 policy or inferring approval for any other
choice; audit architecture documents for consistency; distinguish
user-approved policy from technical readiness, measurement evidence,
implementation authorization, implementation completion and physical
acceptance; and verify documentation integrity against the initial Git
baseline.

## 2. Baseline (Task 1 — captured before Mission 17 documentation edits)

| Item | Baseline |
|---|---|
| Repository path | `C:\Users\i7\AppData\Local\OpenJarvis\src` |
| Branch | `main` |
| HEAD | `debe66644223943788c843e1c5341b3e421c9f10` |
| `git status --porcelain=v1` total paths | 580 |
| Modified (` M`) | 327 (pre-existing uncommitted work, preserved) |
| Untracked (`??`) | 253 (pre-existing Mission 16 docs/ledgers/tests plus earlier work, preserved) |
| Other / staged-only / deleted | 0 |
| Stashes | 0 |
| Baseline capture | saved outside the repo at `C:\Users\i7\AppData\Local\Temp\opencode\mission17_baseline_status.txt` |

Mission 16 documents confirmed as pre-existing untracked files: canonical
decision register, Mission 16 remediation report, approval register, master
plan, subsystem design docs, `JARVIS_DEV_PROGRESS.md` and `tests/docs/`.
No commit, reset, checkout, revert, clean, stash or delete was performed.

## 3. The 16 registered user approvals

All 16 are registered separately in the single canonical approval register,
`docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md` §5. Every entry has:
status **USER_APPROVED** (policy-level only), source **explicit user
confirmation in the Mission 16 conversation**, date **2026-12-18**,
implementation authorization **NOT GRANTED**. No duplicate competing register
was created; `USER_APPROVAL_REQUIRED.md` remains the historical Mission 16
pending register with a Mission 17 pointer note.

| ID | Full title | User-approved policy (summary) | Scope / limitations | Unresolved technical details |
|---|---|---|---|---|
| **A3** | Stateless HTTP session behavior | Requests to `/v1/chat/completions` without a supplied `session_id` use an ephemeral session through canonical `SessionRegistry`/`TurnRunner` with no persistence by default; a valid supplied `session_id` attaches under authorization; no persistent-by-default HTTP sessions. | Stateless HTTP only; supplied-session attachment subject to authorization; does not bypass fencing, admission, Context Broker or Action Runtime. | Ephemeral expiry/cleanup mechanics, disconnect-cancellation behavior, supplied-session authorization mechanics, tests. |
| **A5** | Channel delivery failure semantics and canonical channel identity | Turn completion is decided locally and independently of channel delivery; delivery failure never rewrites a completed turn as failed; adapter retries are bounded; delivery failures reported honestly; canonical session identity resolved through adapter/store using channel identity, no parallel dialogue store. | Channel delivery and canonical identity policy only; bounded retries do not promise delivery; identity migration remains separately governed (A6 not approved). | Exact retry counts/backoff, delivery-failure reporting UX, canonical identity mapping implementation and rollback details. |
| **B6** | In-flight action cancellation / point-of-no-return policy | Unstarted work may be cancelled; once execution begins attempt cancellation where possible and honestly report interruption or uncertain outcome; unknown outcome is never success; no blind retry after an uncertain outcome; preserve `requested -> permission/approval -> claimed -> executing` and the distinction between cancellation and confirmed execution outcome. | Action cancellation/point-of-no-return policy only; tools lacking cancellation support may continue as orphans and must be reported honestly. | Per-tool cancellation token support, interrupted/unknown result representation, orphan handling and verification wording before retry. |
| **E5** | High-impact authorization non-bypass rule | Every high-impact action requires explicit human approval specific to that action, bound to exact action/target/arguments; voice recognition or generic spoken confirmation alone is not authorization; no config flag can bypass mandatory high-impact approval; retry requires fresh approval and verification. | High-impact actions only; non-high-impact confirmation unchanged; no preapproval/batching; security review and tests required before implementation. | Surface-specific approval UX, exact confirmation binding/TTL details, audit join schema, verifier coverage and tests. |
| **C5** | 2B fast-lane quality gate and voice default | Qwen 2B remains gated and disabled by default; excluded from performance arithmetic and architectural proof; quality measurements precede enablement; enabling as default requires another explicit user approval; this approval does not enable 2B. | Policy-level approval of the gate, off-by-default rule and exclusion only; quality measurements, threshold and future default/opt-in enablement remain open. | Fixed prompt-set 2B vs 4B quality results, physical voice baseline, quality threshold, opt-in/default decision and routing implementation. |
| **D4** | User-approved preferences | Extracted conversation information must not automatically become persistent memory; each proposed persistent fact requires explicit user approval; the user can revoke or forget approved facts. | Persistent-memory promotion and revocation policy only; per-item approval required; approval does not make extracted facts automatically trusted. | Approval/revocation UX per surface, approval record schema, promotion implementation, dedup/conflict behavior and tests. |
| **D5** | Document trust tiers and deletion effect | Documents are untrusted by default; document instructions cannot override governing instructions; extracted information retains source provenance and trust labels; deleting a source visibly reviews, removes or annotates derived facts. | Document ingestion, provenance, trust and deletion policy only; no silent trust escalation. | Trust-tier metadata schema, deletion propagation mechanics, visible report format and prompt-injection/security tests. |
| **D6** | Memory retention / TTL policy | Preserve current `ttl_days=0` behavior; no automatic expiration or silent deletion; per-layer retention policies require a separate explicit user decision. | Preserves current no-expiry default; does not approve any per-layer TTL value, automatic expiry or deletion policy. | Per-layer TTL values and visibility, deletion reports/backups, audit/action-record retention interactions and tests. |
| **D8** | Memory write read-back and success wording | Every memory write has a read-back verification receipt; distinguish `saved`, `not_saved` and `write_failed`; never claim successful persistence without verification. | Memory write verification and user-facing success/failure wording only. | Receipt schema and turn/action join, read-back checks for scope/trust/expiry, failure/retry UX, duplicate/conflict recording and tests. |
| **E1** | ActionRecord durability and retention | Important state-changing and high-impact actions require a durable SQLite write-ahead ActionRecord; transitions append-only; record written before execution; after a crash unfinished actions are treated as unknown; no automatic resume or retry of uncertain actions; retention/pruning remains UNRESOLVED. | Durability and crash-recovery policy only; retention/pruning is not approved and not inferred. | SQLite schema/store placement, migration, retention/pruning policy, crash-recovery tests and read-back verification. |
| **E2** | Idempotency ledger and target-level locking | Persistent idempotency ledger with unique action identity; check previous execution before repeating; duplicates return/reference existing state rather than blind re-execution; conflicting actions on the same resource must not execute concurrently; proposed identity `(session_id, turn_id, step_id, tool_name, canonical_args_digest)`; ledger retention/lifecycle remains UNRESOLVED. | Idempotency and target-lock policy only; retention/lifecycle not approved; identity remains labelled proposed until technical validation. | Ledger schema/migration, canonicalization implementation, target-lock ownership/deadlock behavior, retention/lifecycle and crash recovery. |
| **E3** | External-effect idempotency limits | Never claim an external action was successfully sent without delivery evidence; use provider idempotency keys when supported; unknown external outcomes must not auto-retry; retry requires fresh user approval and verification; report uncertain outcomes honestly. | External-effect reporting and idempotency policy only; no exactly-once promise; provider capabilities vary. | Per-provider idempotency support, delivery-evidence/read-back mechanisms, status vocabulary and approval/verification flow. |
| **E4** | Shell command classification policy | Small explicitly curated read-only shell allowlist; unknown commands not automatically safe; file modifications, deletions, redirects, environment changes, network/system changes and compound commands treated as state-changing or high-impact requiring explicit approval. | Shell classification policy only; allowlist contents and implementation remain open. | Exact allowlist entries, classifier/parser implementation, tool-spec minimums, verifier inventory and tests. |
| **F3** | Model-service process control scope | Jarvis may interact with Ollama via API; must not start/stop/restart the Ollama process by default; must not modify OS/GPU settings; if the model service is unavailable, report the problem and require user intervention. | Default model-service boundary only; stronger process control requires separate user approval and security review. | Failure-class 4 reporting details, health/probe handling, API load-request behavior and fake-Ollama tests. |
| **F4** | Audio device failure reopen / user re-arm policy | During an active non-disarmed session, bounded recovery/reopen attempts are permitted; if recovery fails, disarm the relevant functionality and notify the user; never auto-rearm a disarmed session; explicit user action required to re-arm; exact retry counts/timeouts are measurement-dependent. | Reopen and explicit re-arm policy only; exact attempts/timeouts not approved; physical validation required and not performed. | Exact retry counts/backoff/timeouts, lease/notification behavior, fake-device tests and physical validation. |
| **C7** | 9B interactive escalation policy | 9B escalation is explicit-only; no automatic escalation and no automatic preload; notify the user before explicit escalation; interactive 9B use blocked until required measurements and further product approval; if unavailable fall back to the main model and record the reason. | Escalation policy only; interactive 9B remains blocked; no auto-escalation or preload. | Exact notice UX, fallback-reason schema, swap/headroom measurements, further product approval for interactive use and acceptance tests. |

**Approval totals:** 16 policies USER_APPROVED (policy-level only). The canonical
register contains 44 unique decision rows A1–F7; the other 28 rows are not
user-approved. Every decision — including all 16 approved policies — has
implementation authorization **NOT GRANTED**.

## 4. Cross-document consistency matrix (Task 3)

Scope audited: Missions 9b–16 architecture documents, canonical decision
register, Mission 16 remediation report, `USER_APPROVAL_REQUIRED.md`, master
plan, `IMPLEMENTATION_MIGRATION_SEQUENCE.md`, Mission 17 open-decisions
register and the living design docs. Status vocabulary used exactly:
`CONSISTENT`, `MISSING`, `CONFLICT`, `PARTIALLY_DOCUMENTED`,
`NOT_APPLICABLE`, `REQUIRES_CLARIFICATION`.

| Approved decision | Canonical register §5 | Master plan | Relevant design doc(s) | Migration sequence / other | Overall status | Evidence / note |
|---|---|---|---|---|---|---|
| A3 | Present, USER_APPROVED, implementation NOT GRANTED | §3.1 Session identity; §16 server row | `UNIFIED_SESSION_CONTRACT.md` header/Q2/Q6; `UNIFIED_STREAMING_RUNTIME_DESIGN.md` Q3 | `IMPLEMENTATION_MIGRATION_SEQUENCE.md` Mission 17 note + M1 dependency corrected | **CONSISTENT** | All living docs state identical ephemeral-session policy and NOT AUTHORIZED; historical Mission 16 pending register remains historical only (NOT_APPLICABLE as historical). |
| A5 | Present, USER_APPROVED, implementation NOT GRANTED | §3.1 Session identity | `UNIFIED_SESSION_CONTRACT.md` header/Q3/Q6 | Migration sequence note + M1 | **CONSISTENT** | Local completion independent of delivery and canonical channel identity align; retry bounds recorded as open. |
| B6 | Present, USER_APPROVED, implementation NOT GRANTED | §7 cancellation bullet (added Mission 17) | `ACTION_RUNTIME_DESIGN.md` cancellation + open questions; session/supervisor cross-refs | Open decisions OD-22/OD-27 | **CONSISTENT** | Lifecycle, no-blind-retry and unknown-is-never-success wording match; per-tool mechanics left open. |
| E5 | Present, USER_APPROVED, implementation NOT GRANTED | §3.1 High-impact authorization; §7; §9 Confirmation | `ACTION_RUNTIME_DESIGN.md` class rule + Q1 | Open decisions OD-18 | **CONSISTENT** | Config flag cannot bypass high-impact approval; voice/generic spoken text alone invalid; security review/tests still required. |
| C5 | Present, USER_APPROVED (policy only; measurement required), implementation NOT GRANTED | §5/§14 routing decision context | `INTELLIGENCE_ROUTING_DESIGN.md` Q1–Q2 and §5 measurement gates | Open decisions OD-30 | **CONSISTENT** | 2B disabled by default and excluded from arithmetic/architectural proof; future enablement explicitly requires separate approval; no measurement exists. |
| D4 | Present, USER_APPROVED, implementation NOT GRANTED | §3.1 Memory lifecycle; §6 | `UNIFIED_MEMORY_CONTEXT_DESIGN.md` Q4 and layer rules | Open decisions OD-13 | **CONSISTENT** | No automatic persistent-memory promotion; per-item approval + revocation policy aligned. |
| D5 | Present, USER_APPROVED, implementation NOT GRANTED | §9 Untrusted inbound text row updated; §3.1 Memory lifecycle | `UNIFIED_MEMORY_CONTEXT_DESIGN.md` Q7 and safeguards | Open decisions OD-24 | **CONSISTENT** | Documents untrusted by default, provenance/trust labels, visible review/remove/annotate on source deletion. |
| D6 | Present, USER_APPROVED, implementation NOT GRANTED | §3.1 Memory lifecycle; §6 Forgetting/expiry updated | `UNIFIED_MEMORY_CONTEXT_DESIGN.md` Q6 | Open decisions OD-32 | **CONSISTENT** | Preserve `ttl_days=0`, no automatic expiration or silent deletion; per-layer TTL remains separate future decision. |
| D8 | Present, USER_APPROVED, implementation NOT GRANTED | §3.1 Memory lifecycle; §6 Write verification updated | `UNIFIED_MEMORY_CONTEXT_DESIGN.md` §7 write verification | Open decisions OD-25 | **CONSISTENT** | Read-back receipt, `saved`/`not_saved`/`write_failed`, never claim saved without verification. |
| E1 | Present, USER_APPROVED (retention unresolved), implementation NOT GRANTED | §3.1 ActionRecord; §7 audit trail | `ACTION_RUNTIME_DESIGN.md` Q5 | Open decisions OD-14; supervisor cross-ref | **CONSISTENT** | Durable write-ahead SQLite ActionRecord, append-only, crash leaves unknown, no auto-resume; retention explicitly UNRESOLVED. |
| E2 | Present, USER_APPROVED (retention unresolved), implementation NOT GRANTED | §3.1 Idempotency; §7 Idempotency | `ACTION_RUNTIME_DESIGN.md` Q8 | Open decisions OD-15 | **CONSISTENT** | Ledger, duplicate return, target lock and proposed key match; retention/lifecycle explicitly UNRESOLVED. |
| E3 | Present, USER_APPROVED, implementation NOT GRANTED | §3.1 Idempotency; §7 | `ACTION_RUNTIME_DESIGN.md` Q6 | Open decisions OD-16 | **CONSISTENT** | No success claim without delivery evidence, provider key when supported, no auto-retry of unknown outcome, fresh approval before retry. |
| E4 | Present, USER_APPROVED, implementation NOT GRANTED | §7 Shell classification bullet (added Mission 17) | `ACTION_RUNTIME_DESIGN.md` Q3 | Open decisions OD-17 | **CONSISTENT** | Curated read-only allowlist, unknown not safe, state-changing/high-impact classes require explicit approval; contents open. |
| F3 | Present, USER_APPROVED, implementation NOT GRANTED | §3.1 Supervisor; §8 | `SUPERVISOR_RELIABILITY_DESIGN.md` Q6 | Open decisions OD-28 | **CONSISTENT** | Ollama API interaction permitted; no process control or OS/GPU setting changes by default; unavailable service reported for user intervention. |
| F4 | Present, USER_APPROVED (timings measurement-dependent), implementation NOT GRANTED | §3.1 Audio leases; §8 | `SUPERVISOR_RELIABILITY_DESIGN.md` Q3 | Open decisions OD-29 | **CONSISTENT** | Bounded reopen during active non-disarmed session, disarm+notify on failure, no auto-rearm; timings measurement-dependent, physical validation not performed. |
| C7 | Present, USER_APPROVED (interactive enablement blocked), implementation NOT GRANTED | §3.1 Model residency context; §14 decision summary | `INTELLIGENCE_ROUTING_DESIGN.md` Q3 | Open decisions OD-31 | **CONSISTENT** | Explicit-only 9B escalation, no auto-escalation/preload, notice before escalation, blocked until measurements + further approval, fallback to main with recorded reason. |

**Audit findings and corrections:**

1. **Decision count error (corrected with historical note):** Mission 16 master
   plan and report prose said "25 decisions"; the canonical register actually
   contains 44 unique rows A1–F7. Mission 17 corrected living master-plan
   counts to 44 rows / 16 approved / 28 not approved and annotated the
   Mission 16 report count as a preserved historical wording error rather than
   rewriting its history.
2. **B4/C5 category overlap:** see §5. Resolved in documentation without
   inventing B4 approval or altering C5 policy.
3. **Living-doc pending wording:** Mission 9b–14 design docs still described
   A3/A5/B6/C5/C7/D4/D5/D6/D8/E1/E2/E3/E4/F3/F4 as pending/awaiting user
   approval. Mission 17 updated those open-question/status references to
   USER_APPROVED policy with implementation NOT AUTHORIZED, leaving unresolved
   mechanics open and preserving historical Mission 16 registers/report as
   historical records.
4. **Historical register conflict check:** `USER_APPROVAL_REQUIRED.md` still
   says all 16 entries were unanswered in Mission 16 by design; a Mission 17
   pointer note directs readers to canonical register §5 and forbids treating
   the historical file as a competing current register. This is intentional
   historical preservation, not an unresolved conflict.
5. **No hidden conflicts remain for the 16 approved policies:** every living
   document checked agrees on policy meaning and on implementation
   authorization NOT GRANTED. No unapproved decision was marked
   USER_APPROVED. B4 remains not user-approved.

## 5. B4/C5 investigation (Task 4)

### B4 — Orphan timeout and retention

- **What B4 is:** the orphan-execution policy and its numeric measurement
  protocol. Canceled non-interruptible backends create orphan records; the
  inference permit/lease stays charged until return/reap; a hard-timeout
  watchdog releases accounting and records a metric without claiming the
  backend stopped; late results are dropped; orphan records are bounded.
  `orphan_hard_timeout` and orphan-record retention are the unresolved numeric
  values (canonical register §3.1 B4; Mission 15 C-09; `IMPLEMENTATION_DECISION_REGISTER.md`
  B4 says MEASUREMENT REQUIRED; `ARCHITECTURE_READINESS_GATE.md` T19/S
  partially consistent and `ARCHITECTURE_REMEDIATION_REPORT.md` §5 lists B4
  under measurement protocols).
- **Measurement/approval evidence:** none. No `orphan_hard_timeout` value or
  retention policy exists in the repository documentation; no Mission 17 or
  earlier measurement result is attached; B4 is not among the 16 explicit user
  approvals.
- **Why Mission 16 listed B4 under technically finalized and under
  measurement-dependent:** the B4 row is a proposed technical policy (what the
  watchdog does) plus measurement-dependent numeric values (timeout length and
  retention). Mission 16's `TECHNICALLY_RESOLVED_IDS` included B4 while its
  `MEASUREMENT_IDS` also included B4; this double categorization caused the
  appearance of contradiction. The canonical register now labels B4
  `PROPOSED FINAL — POLICY NOT USER-APPROVED; PENDING OWNER SIGN-OFF; NUMERIC
  VALUE MEASUREMENT REQUIRED` and preserves the Mission 16 historical status
  parenthetically. Disposition: **UNRESOLVED / measurement required; not user
  approved; policy-level mechanics are proposed only** (no invented approval
  or value).
- **Correction to Mission 16 report:** not rewritten; annotated as historical
  and the clarification is recorded in this report, canonical register and
  `MISSION_17_OPEN_DECISIONS.md` OD-22/OD-33.

### C5 — 2B quality gate and voice default

- **What C5 is:** the 2B fast-lane policy (gated and disabled by default,
  hard-excluded from arithmetic/proofs, no "fast applied" claim, fixed
  prompt-set quality gate and physical voice baseline before enablement,
  default/threshold change requires user approval) plus measurement-dependent
  values (quality threshold, fixed prompt-set results, voice baseline, and
  future opt-in/default decision).
- **What changed on 2026-12-18:** the user explicitly approved the *policy*
  (2B remains gated/disabled by default; excluded from performance arithmetic
  and architectural proof; quality measurements precede enablement; default
  enablement needs another explicit user approval). The approval does **not**
  enable 2B and does **not** supply any quality measurement or threshold.
- **Was C5 status misrepresented?** Mission 16 showed C5 as "MEASUREMENT
  REQUIRED + USER APPROVAL — NOT APPROVED" because both gates were open then.
  That was accurate for Mission 16. Mission 17 must not present C5 as fully
  measured or enabled: canonical register row and §5 now say `USER_APPROVED
  (policy only; measurement gate remains open)` / `USER_APPROVED —
  IMPLEMENTATION NOT AUTHORIZED; MEASUREMENT REQUIRED`, with historical
  Mission 16 status preserved. `INTELLIGENCE_ROUTING_DESIGN.md` Q1–Q2 and open
  decisions OD-30 record measurement and future enablement as open.
- **Disposition:** C5 policy **USER_APPROVED**; measurements **INCOMPLETE /
  unresolved**; 2B stays disabled by default; no enablement authorization.
  This distinction is now consistent in the canonical register, routing design
  and this report.

## 6. Remaining unresolved decisions (Task 5)

Full open register: `docs/architecture/MISSION_17_OPEN_DECISIONS.md` (OD-01
through OD-41, each with plain-language description, technical impact,
dependencies, user-approval requirement, measurement requirement,
implementation blocker and recommended next investigation). It covers at
minimum:

- terminal/cancellation schema: TURN_CANCELLED vs TURN_FAILED (OD-01), terminal
  event/envelope schema (OD-02), partial STT/token event schema (OD-03);
- sessions/events: SessionStore migration/rollback (OD-04), EventBus
  identity/sequencing (OD-05), Context ownership (OD-06);
- inference/model: inference concurrency (OD-07), model residency/admission
  (OD-08), tokenizer/context budgeting (OD-09);
- memory: compression (OD-10), episodic memory storage (OD-11), embedding
  strategy (OD-12), memory extraction/promotion (OD-13), per-layer retention
  (OD-32), D5 trust/deletion schema (OD-24), D8 receipt schema (OD-25);
- actions: ActionRecord retention (OD-14), idempotency ledger retention
  (OD-15), external provider idempotency (OD-16), shell allowlist
  implementation (OD-17), action approval interface (OD-18),
  verifier/success-criteria ownership (OD-40), gate centralization/security
  review (OD-41), per-tool cancellation/unknown representation (OD-27);
- supervision/recovery: supervisor retry limits (OD-19), recovery timeouts
  (OD-20), shutdown ordering (OD-21), orphan execution handling (OD-22),
  privacy-safe telemetry (OD-23), F3 class-4 reporting (OD-28), F4 retry
  timings + physical validation (OD-29), C5 measurement threshold/voice
  baseline (OD-30), C7 interactive 9B enablement (OD-31), B4 timeout/retention
  (OD-33), B3 fence latency (OD-34), B5 deadlines/grace (OD-35), C4
  headroom/swap (OD-36), C8 overload queue (OD-37), remaining structural rows
  (OD-38), A5 retry bounds/reporting UX (OD-39).

Recommendations in the open register are investigations only, not approvals.
No recommendation was promoted to an approved decision.

## 7. State distinctions and authorization boundary (Task 6)

| State | Mission 17 status |
|---|---|
| **A — User-approved policy** | 16 policies explicitly approved on 2026-12-18 and registered separately in canonical register §5. |
| **B — Technically resolved design** | Proposed final technical designs exist for many rows, but **technical readiness is NOT ESTABLISHED**; no implementation authorization follows and owner sign-off where required is not recorded. |
| **C — Measurement-verified design** | **Measurements INCOMPLETE.** No Mission 17 measurement protocol was executed; B3/B4/B5/C1/C4/C5/C8/D2 etc. remain unmeasured; B4 has no numeric value. |
| **D — Implementation authorized** | **Implementation authorization NOT GRANTED** for every decision and every phase; production implementation is NOT AUTHORIZED. |
| **E — Implementation complete** | **NOT APPLICABLE** — no production implementation occurred in Mission 17; design documents are not implemented. |
| **F — Physically accepted** | **NOT VERIFIED** — all Mission 9a physical checklist items remain PENDING; no hardware/listener/Ollama/STT/TTS/mic/speaker/GPU operation was performed; voice loop remains YELLOW — NOT READY; P0 not closed; GATE 0–5 remain NOT PASSED. |

Standing constraints unchanged: `MEASURED_OFFLOAD` 2B=25, 4B=0, 9B=20;
`[compression]` OPEN; Mission 9c architecture review documents ABSENT;
production/physical defects remain OPEN. Mission 16 final verdict
`REMEDIATION COMPLETE — AWAITING USER APPROVAL` and its documents remain
historical records; Mission 17 does not claim Mission 16 or 17 implementation
readiness.

## 8. Documentation changes (Task 7)

- `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md`: header/status
  vocabulary updated with `USER_APPROVED — IMPLEMENTATION NOT AUTHORIZED` and
  Mission 17 status; mission 17 §5 canonical approval register added with 16
  separate rows (title, policy, scope/limitations, unresolved details, related
  docs, source, date, implementation authorization NOT GRANTED); all 44 rows
  retained; 16 statuses updated with historical Mission 16 status preserved;
  C5 measurement caveat; B4 clarified as not user-approved/measurement
  required; next action replaced with Mission 17 next action.
- `docs/architecture/MISSION_17_OPEN_DECISIONS.md` (new): OD-01–OD-41 open
  technical decision register; recommendations not approvals.
- `docs/architecture/MISSION_17_DECISION_FORMALIZATION_REPORT.md` (new): this
  report.
- `docs/architecture/OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md`: Mission
  17 verdict/status, 16 approved vs 28 not approved, B4/C5 notes, links to
  Mission 17 docs; §3.1 and §6/§7/§9 status references for all 16 policies;
  count corrected from "all 25 decisions" to 44 rows/16 approved/28
  unapproved; Mission 16 verdict preserved as historical.
- `docs/architecture/UNIFIED_SESSION_CONTRACT.md`: Mission 17 header status;
  A3/A5 open-question status updates keeping mechanics open.
- `docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md`: A3 open-question
  status update.
- `docs/architecture/ACTION_RUNTIME_DESIGN.md`: B6, E5, E4, E1, E2, E3 status
  updates keeping unresolved mechanics open.
- `docs/architecture/INTELLIGENCE_ROUTING_DESIGN.md`: C5/C7 open-question
  status updates; measurements/interactive 9B still blocked/open.
- `docs/architecture/UNIFIED_MEMORY_CONTEXT_DESIGN.md`: D4/D5/D6 open-question
  and D8 write-verification status updates; schema/UX still open.
- `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md`: F3/F4 open-question
  status updates; failure-class details/timings still open.
- `docs/architecture/IMPLEMENTATION_MIGRATION_SEQUENCE.md`: Mission 17 note
  that policy approvals are not implementation authorization; M1 dependency
  corrected (A3/A5 policies approved; A6 not; implementation NOT AUTHORIZED).
- `docs/architecture/USER_APPROVAL_REQUIRED.md`: Mission 17 historical pointer
  note only; Mission 16 entries unchanged.
- `docs/architecture/ARCHITECTURE_REMEDIATION_REPORT.md`: Mission 17
  historical note and count-error annotation; Mission 16 verdict/body
  preserved.
- `JARVIS_DEV_PROGRESS.md`: Mission 17 progress entry (documentation changes
  and ledger/test summary).
- `tests/docs/test_architecture_remediation_docs.py`: minimally adjusted
  guards for Mission 17 status while preserving Mission 16 historical checks.
- `tests/docs/test_mission17_decision_formalization_docs.py` (new): Mission 17
  documentation guards.

No production source/config/routing/Ollama/STT/TTS/mic/speaker/wake file was
edited; no downloads, installs, commits, resets, cleanups, deletions or
listener/Ollama/GPU operations were performed.

## 9. Tests and exact results (Task 8)

Documentation-only tests were run after edits with `HF_HUB_OFFLINE=1` and XDG
environment variables cleared, command:
`.venv\Scripts\python.exe -m pytest tests/docs -p no:cacheprovider -q`.
No hardware, production-service, listener, Ollama or GPU tests were run.

**Exact result (2026-12-18): `132 passed, 1 warning` — 0 failed, 0 errors,
0 skipped.** The single warning is the pre-existing `tests/conftest.py:105`
pytest temp-root notice (`pytest-of-i7` not writable; temp dirs created under
`C:\Users\i7\AppData\Local\Temp\openjarvis-pytest-temproot\pytest-of-i7`);
it is environmental and unrelated to Mission 17 documentation. The earlier
Mission 17 guard failures (forbidden-claim substring, decision-row count
across §3+§5, wording/status markers, section token mismatch) were
test-authoring issues fixed in `tests/docs/test_mission17_decision_formalization_docs.py`;
the documentation content was not weakened to satisfy guards.

Hardware/production tests: **NOT PERFORMED** (out of scope; explicitly not
executed). Physical acceptance items: **PENDING** (not run).

## 10. Final Git integrity (Task 9)

**Final status: VERIFIED against baseline — 582 paths = 327 modified, 255
untracked, 0 other, 0 stashes; branch `main`; HEAD
`debe66644223943788c843e1c5341b3e421c9f10`.**

- Compared to the saved 580-path baseline (`327 modified, 253 untracked, 0
  other, 0 stashes`), the only status delta is two new untracked Mission 17
  deliverables: `docs/architecture/MISSION_17_DECISION_FORMALIZATION_REPORT.md`
  and `docs/architecture/MISSION_17_OPEN_DECISIONS.md`.
- All other edited Mission 16/17 documentation files and the two docs-test
  files were already untracked in the baseline, so their status paths are
  unchanged; their content edits are confined to documentation and docs tests.
- No unexpected status changes; no production source, configuration, routing,
  Ollama, STT/TTS, microphone, speaker or wake file was edited or added.
- No commit, reset, checkout, revert, clean, stash or delete was performed;
  pre-existing uncommitted/untracked work was preserved.
- UTF-8 without BOM verified for all 16 edited/new documentation and test files
  (all `bom=False`).

## 11. Verdict and next action

**MISSION 17 — FINAL VERDICT: DOCUMENTATION COMPLETE**

All 16 explicit user policy approvals are registered separately and correctly;
no unapproved decision was marked USER_APPROVED and no implementation
authorization was implied; the consistency matrix, B4/C5 disposition, open
decisions register and authorization boundary are recorded; Mission 16 history
is preserved; only documentation and documentation guards changed. Technical
readiness remains NOT ESTABLISHED, measurements INCOMPLETE, implementation
authorization NOT GRANTED, implementation completion NOT APPLICABLE and
physical acceptance NOT VERIFIED.

**Exact next action:** user/owner reviews this report and
`MISSION_17_OPEN_DECISIONS.md`, performs the Mission 9a physical baseline in
`PHYSICAL_ACCEPTANCE_CHECKLIST.md`, and runs the named measurement protocols;
technical readiness and any implementation authorization require a separate
mission and explicit decision. Mission 17 does not authorize implementation.
