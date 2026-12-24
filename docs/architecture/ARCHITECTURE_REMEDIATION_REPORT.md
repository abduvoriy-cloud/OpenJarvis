# Architecture Remediation Report (Mission 16)

**Mission 16 — documentation-only remediation and decision sign-off package.**
**Final verdict: REMEDIATION COMPLETE — AWAITING USER APPROVAL.**
**Implementation remains blocked: no user approval, measurement, physical
acceptance or gate pass is claimed.**

Date: 2026-12-18. Evidence labels follow the Mission 15 package: **S**
source/document fact, **M** measured/recorded, **P** proposal/recommendation,
**E** estimate/unverified, **U** unresolved by measurement or approval.

This report records the cross-document remediation of the 13 verified Mission 15
conflicts (C-01–C-13), the proposed final treatment of the 44 decisions
(A1–F7; Mission 16 prose below that says "25" is a count error preserved as
historical wording), the unresolved measurement and user-approval blockers, and
the physical acceptance checklist. It does not implement production code, change
configuration, change model/STT/TTS/offload/threshold values, run hardware
tests, or fabricate approval.

**Mission 17 note (2026-12-18):** this Mission 16 report remains historical.
Mission 17 registers 16 explicit user policy approvals in
`FINAL_ARCHITECTURE_DECISION_REGISTER.md` §5 and records the current
consistency audit, B4/C5 investigation, unresolved decisions and tests in
`MISSION_17_DECISION_FORMALIZATION_REPORT.md`. Mission 16 status statements
below (including "no user approval recorded" and "awaiting user approval") are
preserved as the Mission 16 record; technical readiness is NOT ESTABLISHED,
measurements are INCOMPLETE, implementation authorization is NOT GRANTED, and
GATE 0–5 remain NOT PASSED.

---

## 1. Git status (initial and final)

| State | Branch / HEAD | Working tree |
|---|---|---|
| Initial Mission 16 baseline (before any Mission 16 edit) | `main`, `debe66644223943788c843e1c5341b3e421c9f10` | 576 paths: 327 modified, 249 untracked, 0 other, no stashes |
| Final Mission 16 state (after deliverables, edits, tests) | `main`, `debe66644223943788c843e1c5341b3e421c9f10` | 580 paths: 327 modified, 253 untracked, 0 other, no stashes. Existing uncommitted work preserved; Mission 16 added files and edited docs/tests appear as untracked/modified paths. No commit, reset, checkout, revert, stash, delete of existing work or destructive Git operation was performed. |

Mission 15 baseline files were already untracked in the initial tree; Mission 16
did not commit them or clean the workspace. The repository was not assumed
clean and no history was rewritten.

## 2. Conflicts resolved (C-01–C-13)

Every C-01–C-13 item from `ARCHITECTURE_READINESS_GATE.md` has an explicit
disposition. "Resolved in docs" means the architecture documents now state one
consistent contract; it does **not** mean the production implementation is
corrected, approved, measured or physically accepted.

| ID | Original conflict | Evidence | Resolution / disposition | Documents affected | Compatibility impact | Required tests / evidence | Still requires user approval or measurement? |
|---|---|---|---|---|---|---|---|
| **C-01** | `WakeSupervisor` misattributed to `speech/_assistant_loop.py` in master plan, Mission 10/14 wording and ledger references. | Actual `WakeSupervisor`/`RecoveryOutcome` in `src/openjarvis/speech/_wake_supervisor.py:36,90`; `LocalResponder` in `src/openjarvis/speech/_assistant_loop.py:1399`. | Corrected citations in master plan §1/§3/§8/§12, Mission 10 component table, Mission 14 §1/§4 and the defect registry note. `WakeSupervisor` is a registered wake-turn policy component, not the global supervisor. | Master plan; `UNIFIED_STREAMING_RUNTIME_DESIGN.md`; `SUPERVISOR_RELIABILITY_DESIGN.md`; `JARVIS_DEV_PROGRESS.md` correction; defect 2.0-82/2.0-84 notes. | Design wording only; no runtime change. Implementation later targets `_wake_supervisor.py`; tests targeting `_assistant_loop.py` would hit `LocalResponder` instead. | Citation grep/guard; wake-policy no-auto-rearm and no-direct-device-acquisition tests later. | No user approval for citation correction; implementation remains unapproved. |
| **C-02** | Terminal cancellation event inconsistent: 15-event alphabet `{TURN_COMPLETED, TURN_FAILED}` vs `TURN_CANCELLED` wording; reason enum not closed; Mission 14 F9 uses `shutdown`/`process_lost`. | `UNIFIED_SESSION_CONTRACT.md` §3.2 rows/notes; master plan old §4/§14; `SUPERVISOR_RELIABILITY_DESIGN.md` failure matrix; Mission 15 C-02. | Retain schema version 1 with 15 events and terminal alphabet `{TURN_COMPLETED, TURN_FAILED}`. Closed `TURN_FAILED.reason` enum: `canceled`, `deadline_exceeded`, `shutdown`, `process_lost`, `empty_transcript`; `stage` carries where it stopped; `INTERRUPTED` optional/non-terminal. No unversioned `TURN_CANCELLED`; later schema revision only. Proposed final A1, pending owner sign-off. | Master plan §3.1/§4; `UNIFIED_SESSION_CONTRACT.md` §3.2/§3.3/§10; `UNIFIED_STREAMING_RUNTIME_DESIGN.md` mapping; Mission 14 failure matrix wording. | Event producers/broker/UI/tests must accept only the closed enum; any existing draft mentioning `TURN_CANCELLED` must map to `TURN_FAILED(reason=canceled|shutdown|process_lost)`. No production event code changed here. | Broker/schema validation: reject unknown reason; exactly one terminal per turn; cancellation/deadline/shutdown/process-lost mapping; `INTERRUPTED` never terminal. | A1 technically resolved, awaiting contract owner sign-off; not user-approved. |
| **C-03** | Two `SessionStore` classes; `/v1/sessions` imports missing `openjarvis.sessions.store`; no concrete mapping/migration/rollback. | `src/openjarvis/sessions/session.py` vs `src/openjarvis/server/session_store.py`; `src/openjarvis/server/api_routes.py:608,622`; defects 2.0-73/2.0-74. | Canonical store is `sessions/session.py`. `server/session_store.py` becomes a channel adapter/projection keyed by canonical `session_id`. Master plan §4.1 defines additive mapping `(channel_type, sender_id) -> canonical_session_id`, dry-run/conflict rule, backup, off-by-default adapter flag, old-store fallback, rollback and route fix to canonical API. Proposed final A6, pending owner sign-off/data review. | Master plan §4.1; `UNIFIED_SESSION_CONTRACT.md` §2.4/§2.5; migration matrix rows for stores and `/v1/sessions`; `IMPLEMENTATION_MIGRATION_SEQUENCE.md` M1 remains authoritative. | Migration is additive/backed-up/flag-off; old store retained for rollback; existing response shapes preserved where possible. `/v1/sessions` remains broken until M1 implementation; no data migration executed now. | Route import/CRUD; same session webhook/channel; conflict report; migration dry-run/apply on a copy; idempotent rerun; flag-off rollback; no split dialogue state. | A6 technically resolved pending owner sign-off; data migration review required; A5 user approval still pending. |
| **C-04** | Context ownership overlap among SessionHandle/TurnRunner, Context Broker, Memory Engine retrieval and four prompt builders. | Mission 9b §2.4/§4.2; Mission 10 §2.1; Mission 12 §4; prompt builders in `agents/_stubs.py`/simple, `server/routes.py`, `agents/jarvis.py`, `speech/_assistant_loop.py`; defect 2.0-83. | Master plan §3.1 arbitration: Context Broker owns model-facing assembly/order/token allocation/truncation digest/untrusted fencing; Memory Engine owns retrieval/ranking and returns provenance-tagged slice; SessionHandle owns session snapshot; TurnRunner owns turn input/deadline/cancel/action intents and never assembles prompts. Proposed final D1, pending owner sign-off. | Master plan §3.1/§3; `UNIFIED_SESSION_CONTRACT.md` §2.4; `UNIFIED_MEMORY_CONTEXT_DESIGN.md` reference to arbitration; streaming runtime component wording. | All surfaces must converge on Context Broker and the Memory Engine adapter; direct prompt/provider paths are a compatibility phase-out, not a second authority. No prompt code changed now. | Only Context Broker builds prompts; Memory Engine retrieval API; session snapshot immutable during turn; no direct `RequestMemoryProvider` outside adapter; content-free telemetry. | D1 technically resolved pending owner sign-off; D2 budget measurement pending. |
| **C-05** | Naming overlap: `Session actor` vs `SessionHandle`/`TurnRunner`; Mission 10/14/component names differ; `Task Supervisor + Telemetry` ambiguity. | Mission 10 §2.1/§3.1; Mission 14 §4; master plan component table; Mission 15 C-05. | Master plan §3.2 canonical component-name registry: `SessionRegistry`, `SessionHandle`, `TurnRunner`, `SessionEventBroker`, canonical `SessionStore`, Context Broker, Memory Engine, Residency Governor + Router, Action Runtime, Task Supervisor, Component Registry, `WakeSupervisor`, Telemetry. "Session actor" is a deprecated shorthand for the `SessionHandle`/`TurnRunner` mailbox; no separate class. Task Supervisor and Telemetry are separate canonical components. | Master plan §3.2; `UNIFIED_STREAMING_RUNTIME_DESIGN.md` §2.1/§3; `SUPERVISOR_RELIABILITY_DESIGN.md` §4 naming note and labels. | Existing design text uses aliases; implementation must not create a second session actor, lifecycle manager or merged telemetry/supervisor authority. No code rename executed. | Duplicate `component_id`/class rejection; single registry; terminology/doc guards; mapping of old labels to canonical owners. | F1 technically resolved pending owner sign-off. |
| **C-06** | Master-plan phases overlap on admission, Context Broker, Action Runtime and supervisor skeleton. | Master plan old §11 P1–P6; Mission 15 C-06; `IMPLEMENTATION_MIGRATION_SEQUENCE.md` M0A–M9. | Master plan §11 now states `IMPLEMENTATION_MIGRATION_SEQUENCE.md` M0A–M9 are authoritative; P0–P7 rows are communication aliases only. P2 is wiring/parity adapters using single owners (M2/M3/M4/M7/M8), not a second skeleton implementation; admission/CB/action/supervisor boundaries map to M4/M3/M7/M8. | Master plan §11/§12/§13; Mission 10 §8 phase wording. | Roadmap labels preserved for existing references, but no parallel work may start before M dependencies/gates. No phase was started or implemented. | Doc guard checks phase mapping; later implementation must pass single-owner/duplicate-component tests. | Sequence decision + per-phase approvals remain pending; no implementation authorized. |
| **C-07** | High-impact confirmation can be disabled by `security.enforce_tool_confirmation`; recognized voice phrase risk. | `ACTION_RUNTIME_DESIGN.md` §3/§9 Q1; `src/openjarvis/security/confirmation.py` TTL 300 s and exact tool+canonical-args binding; defect 2.0-81. | Master plan §3.1/§7/§9 and Action Runtime §3 state proposed final E5: high-impact always requires explicit per-action human approval bound to exact action/target/arguments; `enforce_tool_confirmation` cannot disable/downgrade high-impact; recognized voice or message text alone never authorizes high-impact; retry needs new approval + verification. Marked pending explicit user/security approval; implementation blocked. | Master plan §3.1/§7/§9/§12; `ACTION_RUNTIME_DESIGN.md` §3/§9 Q1/§11; Mission 9b §6 security reference; master plan §13 P5 acceptance. | Existing config behavior preserved only for non-high-impact; high-impact enforcement would be stricter than current code. No config/security code changed. | Deny/expiry/arg-change/replay tests; `enforce_tool_confirmation=false` still blocks high-impact; voice/channel text alone never executes high-impact; audit join by action+confirmation. | **E5 user/security approval required**; not approved. |
| **C-08** | Legacy EventBus mirror privacy wording ambiguous; global pub/sub and cross-talk risk. | `UNIFIED_SESSION_CONTRACT.md` §3.5/§6.3; `src/openjarvis/core/events.py`; `AgentStreamBridge` cross-talk defect 2.0-76. | Master plan §3.1/§4 and 9b §3.5 define strict EventBus mirror allowlist (enums, ints, opaque hashes, `public`/`internal` only), never free-form/transcript/audio/prompt/fact/tool content/secrets/`sensitive`; bounded non-blocking mirror; EventBus legacy telemetry only; broker is authority. Proposed final A4, pending owner sign-off. | Master plan §3.1/§4; `UNIFIED_SESSION_CONTRACT.md` §3.5; `UNIFIED_STREAMING_RUNTIME_DESIGN.md` broker/mirror wording; migration matrix EventBus row. | Legacy EventBus subscribers/tests retained; new mirror projection is narrower; any subscriber depending on content-capable legacy events stays on legacy path until migration. No event code changed. | Allowlist schema test; slow subscriber non-blocking; sensitive payload never mirrored; stream bridge session/turn filter; legacy EventBus tests pass. | A4 technically resolved pending owner sign-off; A5 delivery behavior user approval pending. |
| **C-09** | `orphan_hard_timeout` value and orphan retention undefined. | Mission 9b §4.3; Mission 14 §4.4/§12 Q9; Mission 15 C-09. | Master plan §4/§8 and decision register record policy without inventing a number: permit/lease stays charged until return/reap; hard timeout releases accounting and records metric but never claims backend stopped; late results discarded; bounded numeric orphan records. Numeric timeout/retention remain measurement/user-review values under B4 protocol; no default guessed. | Master plan §4/§8; `UNIFIED_SESSION_CONTRACT.md` §4.3 reference; `SUPERVISOR_RELIABILITY_DESIGN.md` resource/orphan wording; decision register B4 protocol. | No runtime value changed; implementation cannot freeze timeout/retention until fault-injection measurement and owner review. | Blocking fake backend outlives cancel; permit charged; hard-timeout accounting release counted; late result dropped; subprocess killed where supported; snapshot bounded; no false "stopped" wording. | **B4 measurement + owner sign-off required**; B5 deadline/grace values measurement required. |
| **C-10** | Mission 9c architecture review documents absent. | Tree/directory search found no Mission 9c architecture review; only unrelated `P0-9c` verifier-health entry in `JARVIS_DEFECT_REGISTRY.md`. | Recorded as **ABSENT** in readiness gate and master plan standing constraints; no document fabricated or substituted; not credited to Gate 1. | `ARCHITECTURE_READINESS_GATE.md` (already recorded); master plan standing constraints; this report. | No replacement design supplied; Gate 1 evidence remains missing that 9c input. If a 9c document later appears, it must be reviewed separately. | Evidence inventory check; doc guard asserts absence record rather than fabricated 9c document. | No user approval; evidence gap remains open/broader GATE 1 cannot pass without required evidence. |
| **C-11** | P0 physical evidence incomplete. | `OPENJARVIS_P0_BENCHMARK_REPORT.md`; `JARVIS_VOICE_AUDIT.md` overall YELLOW; mission 9a physical items pending; defects 2.0-55/2.0-56. | Created `PHYSICAL_ACCEPTANCE_CHECKLIST.md` with every outstanding item, exact evidence fields, existing calibration procedure/script, user participation and prohibited claims. Master plan standing constraints/P0 row and §14/§15 keep P0 not closed and voice YELLOW — NOT READY. No tests executed. | New `PHYSICAL_ACCEPTANCE_CHECKLIST.md`; master plan §0/§11/§14/§15; reference from P0 report/procedure remains; voice audit status unchanged. | No code/config/device/model change; physical acceptance cannot be inferred from docs/tests; voice loop remains YELLOW. | User-run calibration and physical acceptance evidence; each checklist item's recorded measurements and user sign-off; separate real voice-turn/session. | **User physical participation required**; all items pending. |
| **C-12** | Uzbek/mixed-language support unverified. | `SpeechConfig.language=""` auto-detect; `src/openjarvis/speech/faster_whisper.py` passes language; `src/openjarvis/speech/kokoro_tts.py` `_VOICE_PREFIX_TO_LANG` covers a,b,z,j,f,i,p,h,e only (no Uzbek); `configs/openjarvis/config.toml` no `[speech]` section. | No Uzbek or mixed-language capability claim. Master plan §10 records language boundary; decision register defines additional language validation protocol (fixed Uzbek/mixed prompt set, STT candidate comparison, TTS voice validation, user acceptance) before any language feature change. Auto-detect/config behavior unchanged. | Master plan §10/§14; `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md`; decision C-12 disposition in this report. | No STT/TTS/language config or model changed; English remains only plausible existing path and still needs physical acceptance. Enabling Uzbek/mixed support is blocked until evidence + approval. | Fixed Uzbek/mixed prompt set; STT WER/transcript comparison; TTS voice listening validation; user acceptance; no claim from docs. | Measurement + user approval required before any language feature. |
| **C-13** | 2B/4B/9B routing lacks required measurements. | `src/openjarvis/engine/offload.py` `MEASURED_OFFLOAD` 2B=25, 4B=0, 9B=20; `docs/architecture/production-routing.md`; missing fixed prompt-set quality, prompt/prefill, swap latency, concurrency, memory headroom, 4B GPU repeat, warm-up/84 s outlier. | Master plan §5/§10 and decision register define protocols and leave values unresolved; defaults remain 2B fast lane gated/off, 4B CPU baseline, 9B explicit only, concurrency 1, `MEASURED_OFFLOAD` read-only. No profile/routing default changed. | Master plan §5/§10/§14; `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md` measurement protocols C1/C4/C5/C8/D2/C13; C-13 disposition here. | No model placement/threshold/routing config changed. Any future change needs recorded measurement + explicit user approval. | Protocol-defined benchmarks/runs recorded with host/config/date/model context; offload constant assertion; routing disclosure tests. | **Measurement required**; C5/C7 also user approval; C1/C4/C8 values unresolved. |

**Conflict disposition summary:** C-01–C-09 are resolved in architecture text with
named proposed decisions and truthful implementation status; C-10 is recorded as
missing evidence; C-11 is operationalized in the physical checklist with all
items still pending; C-12 is recorded as an explicit language capability/evidence
boundary with a validation protocol; C-13 is recorded as a measurement gap with
protocols and unchanged defaults. No C-item is silently approved, measured or
declared already fixed in production.

## 3. Conflicts still open

There is no unresolved **architecture-text conflict** left as "resolved by
assumption" among C-01–C-13: each has a written disposition and an owning
decision/protocol. The following blockers remain open and prevent any gate pass
or implementation authorization:

1. **C-10 evidence gap:** Mission 9c architecture review documents are ABSENT.
2. **C-11 physical gap:** all Mission 9a physical items are pending; P0 is not
   closed; voice loop remains YELLOW — NOT READY.
3. **C-12 evidence gap:** no Uzbek/mixed-language STT/TTS evidence; no claim.
4. **C-13 and measurement gaps:** B3, B4, B5, C1, C4, C5, C8, D2 values remain
   unresolved by measurement. Protocols are defined; no values were invented.
5. **User approval gap:** all 16 user-approval decisions are pending; no decision
   is approved by this report or by documentation tests.
6. **Implementation defects remain OPEN:** existing production issues recorded in
   `JARVIS_DEFECT_REGISTRY.md` (including 2.0-73/2.0-74 dual-store/broken route,
   2.0-76 cross-talk, 2.0-78 turn identity, 2.0-79 admission, 2.0-80 memory
   read-back, 2.0-81 action ledger, 2.0-82 supervisor, 2.0-83 prompt assembly,
   and physical 2.0-55/2.0-56) are **not fixed by documentation remediation**.
7. **GATE 0–5 remain NOT PASSED** until separate evidence/approval and a
   readiness re-run; Mission 16 does not pass a gate.

## 4. Decisions technically finalized (proposed final, pending owner sign-off)

The 22 Mission 15 technically resolvable decisions were reviewed for technical
soundness and cross-document contradictions. Their proposed final decisions,
owners, required tests and cross-references are recorded in
`FINAL_ARCHITECTURE_DECISION_REGISTER.md`; none is marked user-approved.

| Decision | Proposed final technical decision (summary) | Owner | Status |
|---|---|---|---|
| A1 | 15-event schema version 1; terminal `{TURN_COMPLETED, TURN_FAILED}`; closed `TURN_FAILED.reason` enum; `INTERRUPTED` non-terminal; no unversioned `TURN_CANCELLED`. | Session contract owner | TECHNICALLY RESOLVED — PENDING OWNER SIGN-OFF |
| A2 | Freeze envelope/ordering: strict per-session `seq`, `turn_seq` stale drop, terminal dedup by `event_id`, 64 KiB cap, no content fields; streaming partials later versioned extension. | Session contract + broker owner | same |
| A4 | EventBus legacy-only; strict numeric/enumerated mirror allowlist; never mirror sensitive; non-blocking bounded drop queue. | Broker + telemetry owner | same |
| A6 | `sessions/session.py` canonical; channel store adapter/projection; additive mapping/backup/conflict report/off-by-default flag/rollback; fix `/v1/sessions` to canonical API. | Session store/data owner | same |
| B1 | Hybrid asyncio orchestration + explicit bounded worker pool; explicit `OperationContext`/turn context per worker; no unbounded `to_thread`. | Runtime owner | same |
| B2 | One runtime-owned bounded worker pool (or explicitly named bounded pools by blocking class); conservative default; sizing measurement-backed; queue deadline-aware. | Runtime owner | same |
| B4 | Orphan record + permit stays charged; hard-timeout watchdog releases accounting and records metric without claiming backend stopped; bounded numeric retention; subprocess tree terminated where supported. Numeric timeout/retention measurement pending. | Supervisor + Residency Governor | TECHNICALLY RESOLVED; numeric value requires B4 measurement + owner sign-off |
| B7 | Logical cancel stops interpretation/output and fences immediately; never claim backend termination; UI wording distinguishes stopped output vs stale discarded vs backend stopped. | Runtime + UI/telemetry owner | TECHNICALLY RESOLVED — PENDING OWNER SIGN-OFF |
| C2 | Residency Governor owns resident set, single load/evict queue, keep-alive, warm set, wrapped health probe (`unknown != loaded`), pressure refusal and permits; wraps existing `prefer_model`/probe. | Residency Governor owner | same |
| C3 | Hybrid session-pinned routing; no silent mid-turn swap; explicit escalation/fallback recorded with `brain_role/model/reason/confidence/applied`; per-turn switching not default. | Routing/Governor owner | same |
| C6 | Keep 4B CPU baseline (offload 0) and MAIN default; any 4B GPU change requires repeat measurement + explicit approval. | Residency Governor owner | same |
| C9 | `MEASURED_OFFLOAD` read-only: 2B=25, 4B=0, 9B=20; Governor cannot mutate; change requires new measurement + explicit approval. | Engine/Governor owner | same |
| D1 | Context Broker owns assembly/budget/fencing; Memory Engine retrieval/ranking; SessionHandle snapshot; TurnRunner turn input/deadline/cancel and never assembles prompts. | Context/Memory owner | same |
| D3 | Reuse `Fact kind=event` with additive time-range/layer metadata until measured query need proves dedicated table; no destructive schema migration. | Memory owner | same |
| D7 | Extraction off request path, bounded background queue, triggered by broker `TURN_COMPLETED` deduped by `(session_id, turn_id)`, background admission priority, failed/cancelled turns ignored. | Memory + broker owner | same |
| E6 | Plan step success criteria authored by deterministic verifier registry/human/planner policy, not model self-grading; unregistered criteria → `not_verifiable`; high-impact plan steps follow E5. | Action Runtime + verification owner | TECHNICALLY RESOLVED; security review pending |
| E7 | Preserve/centralize gate sequence under Action Runtime; untrusted transcript/channel/doc/memory/tool/web/event content fenced and never instructions; cannot alter route/permission/confirmation/session closure; capabilities/taint/SSRF/file policy unchanged. | Action Runtime + security owner | TECHNICALLY RESOLVED; security owner sign-off pending |
| F1 | Task Supervisor owns single Component Registry/lifecycle; per-component start/stop/health/snapshot; no second lifecycle manager; `WakeSupervisor` is a registered wake-turn policy in `_wake_supervisor.py`. | Task Supervisor owner | TECHNICALLY RESOLVED — PENDING OWNER SIGN-OFF |
| F2 | Task Supervisor owns retry/deadline policy, budgets, backoff/crash-loop caps, failure-class mapping; TurnRunner/stage owners execute deadlines; no component extends budget/deadline. Numeric B5 values separate. | Task Supervisor owner | same |
| F5 | Class 5 integrity fail-closed for affected store: stop writes, preserve evidence, notify, no auto rewrite/delete; explicit repair/backup-restore procedure with operator approval and read-back verification before re-enable. | Supervisor + store owner | same; repair procedure user-reviewed |
| F6 | Ordered idempotent shutdown; reuse existing server grace/drain (0.25 s/10 s) as provisional defaults; survivors reported orphaned; no false stopped claim. | Supervisor + host lifecycle owner | same; grace/drain measurement later |
| F7 | Recover from snapshot/journal/lease; old unknown work orphaned; in-flight turns terminal on startup; effect-possible actions verify before new attempt and never auto-resume; fresh approval where required; disarmed voice stays disarmed. | Supervisor + action/session owners | same |

## 5. Decisions awaiting measurements (values unresolved)

The following measurement-dependent decisions have explicit protocols in
`FINAL_ARCHITECTURE_DECISION_REGISTER.md`; no numeric default or threshold is
invented here. C5 is both measurement and user-approval dependent. B4 is included
because C-09 requires an orphan timeout/retention value. Additional evidence
protocols cover C-12 language validation and C-13 routing measurements.

| Decision | Unresolved value / question | Protocol location | Owner | Release condition |
|---|---|---|---|---|
| B3 | Fence latency target and verification at every side-effect boundary | Final decision register §3.1 B3 | TurnRunner + test owner | Fault-injection measurement recorded across LLM/STT/TTS/tool/memory/channel boundaries; stale results never mutate/play/write/start/emit terminal; owner sign-off |
| B4 | `orphan_hard_timeout` value, orphan record retention, permit release timing | Final decision register §3.1 B4 | Supervisor + Residency Governor | Fake blocking backend outlives cancel; permit stays charged until return/reap; hard timeout accounting release counted; late result dropped; subprocess killed where supported; snapshot bounded; measurement + owner sign-off |
| B5 | Stage deadlines, cleanup grace, timer rules and concrete defaults | Final decision register §3.1 B5 | Runtime/TurnRunner owner | Monotonic clock and expiry tests at each stage; no expired stage starts; bounded cleanup grace; load counted against deadline; measured defaults + owner sign-off |
| C1 | `max_inference_concurrency` default (1 vs 2 vs other) | Final decision register §3.1 C1 | Residency Governor owner | 1 vs 2 comparison with STT/TTS loaded, queue wait, p95 latency, RAM/VRAM headroom, no thrash; owner sign-off; user approval for default change |
| C4 | Swap/keep-alive/headroom thresholds and warm definition | Final decision register §3.1 C4 | Residency Governor owner | Swap latency with STT/TTS loaded; single load queue; no mid-turn swap; pressure refusal; measured thresholds + owner sign-off |
| C5 | 2B fixed prompt-set quality gate and voice-baseline comparison | Final decision register §3.1 C5 and §4 C-13 | Routing + evaluation owner | Fixed local prompt set 2B vs 4B (with 9B where relevant), zero arithmetic/proof routing, fast-lane decline recorded, physical voice baseline input; then **user approval** |
| C8 | Bounded queue depth and deadline-aware wait thresholds | Final decision register §3.1 C8 | Residency Governor owner | Queue cap test; typed busy/deadline at full/timeout; no hidden thread growth; counters numeric; no swap/retry storm; measured thresholds + owner sign-off |
| D2 | Tokenizer choice/counting mismatch, section allocation and budget defaults | Final decision register §3.1 D2 | Context Broker owner | Tokenizer vs conservative estimator measurement; sum ≤ budget; current input protected; truncation digest; shrink retry; measured defaults + owner sign-off |

The measurement protocol rule is: record host/OS, date, model IDs, `MEASURED_OFFLOAD`
values, STT/TTS residency, GPU/RAM state, exact command/config, sample count,
raw results and aggregate metrics; tests use fakes unless the protocol names the
user physical run; never record transcript/audio content in tracked docs; no
measurement result is fabricated.

## 6. Decisions awaiting user approval (not approved)

All 16 user-approval decisions remain pending; exact entries with options,
recommendation, alternatives, advantages/risks, impact, reversibility and
consequence of remaining pending are in `USER_APPROVAL_REQUIRED.md`:

**A3, A5, B6, C5, C7, D4, D5, D6, D8, E1, E2, E3, E4, E5, F3, F4.**

No row is marked approved. The Mission 15 decision register's unapproved status
remains true; Mission 16 only records proposed technical resolutions and pending
approval entries. In particular, E5 (high-impact non-bypass) is a proposed rule
awaiting explicit user/security approval; silence, doc tests or a recognized
voice phrase cannot approve it.

## 7. Physical acceptance checklist (summary; all pending)

`docs/architecture/PHYSICAL_ACCEPTANCE_CHECKLIST.md` contains the full
user-run checklist. All items are **PENDING — NOT RUN IN MISSION 16**:

1. Wake calibration (procedure and script; six wake trials as part of run).
2. Six wake trials (`Hey Jarvis` ×3, `Jarvis` ×2, own wording ×1; 5 s each;
   threshold 0.5 score evidence only).
3. Four STT phrases (exact phrases from the procedure; transcripts/WAVs private).
4. Physical voice-turn baseline (real voice turn/session; Mission 9a timing
   fields from normal voice diagnostics, not the calibration script).
5. Wake/STT acceptance (defects 2.0-55/2.0-56; user acceptance with recorded
   evidence).
6. Barge-in contention (playback/capture contention and late-audio suppression;
   numeric measurement fields).
7. Playback quality (user listening assessment; squeal/dropout/quality claims
   prohibited until user report and evidence).
8. STT candidate comparison (offline comparison on temp WAVs; aggregate
   accuracy/latency evidence, no private transcripts pasted into tracked docs).
9. Optional repeated 4B GPU measurement (only if profile is reconsidered;
   separate approval; no config change).

The existing script is
`C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py` and the temporary
recordings directory is
`C:\Users\i7\AppData\Local\Temp\opencode\voice_calib\`, as described in
`OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`. Mission 16 did not execute the
script, touch the microphone/speaker, change thresholds/models/config, or close
P0/2.0-55/2.0-56. Calibration scores are evidence only and do not by themselves
close the physical gate; no physical acceptance claim is made.

## 8. Documents changed

New Mission 16 deliverables:

- `docs/architecture/ARCHITECTURE_REMEDIATION_REPORT.md` (this report).
- `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md`.
- `docs/architecture/USER_APPROVAL_REQUIRED.md`.
- `docs/architecture/PHYSICAL_ACCEPTANCE_CHECKLIST.md`.
- `tests/docs/test_architecture_remediation_docs.py` (focused doc guards).

Existing architecture documents updated for one consistent contract:

- `docs/architecture/OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md`: Mission 16
  status and pointers; corrected `WakeSupervisor` citations; authoritative
  shared-contract arbitration; canonical component names; terminal event/reason
  enum; EventBus mirror allowlist; orphan policy; canonical session-store
  migration/rollback; high-impact non-bypass; language boundary and measurement
  pointers; non-overlapping P0–P7 alias mapping to M0A–M9; corrected migration
  matrix rows; consolidated decision/open-item status; final remediation verdict.
- `docs/architecture/UNIFIED_SESSION_CONTRACT.md`: context ownership arbitration
  reference; canonical `SessionStore` reference; `INTERRUPTED`/`TURN_COMPLETED`/
  `TURN_FAILED` rows and notes; EventBus strict mirror allowlist; open question 1
  resolved in design pending sign-off.
- `docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md`: corrected
  `WakeSupervisor` source; canonical `SessionHandle`/`TurnRunner` mailbox naming;
  Task Supervisor/Telemetry split; non-overlapping phase mapping and P2 wiring;
  stateless HTTP/A3 and actor runtime/B1 status.
- `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md`: corrected wake policy
  source; canonical mailbox naming and legacy alias note.
- `docs/architecture/ACTION_RUNTIME_DESIGN.md`: C-07/E5 proposed high-impact
  non-bypass rule and §9 Q1 status.

Ledgers and evidence records:

- `JARVIS_DEV_PROGRESS.md`: Mission 16 entry appended; prior §81.1 citation
  corrected with an explicit remediation note.
- `JARVIS_DEFECT_REGISTRY.md`: Mission 16 remediation dispositions for 2.0-84,
  2.0-85, 2.0-86 and a correction note on 2.0-82; production defects remain
  OPEN; no defect was falsely closed without verified evidence.

Unchanged production/configuration scope: no production source file, runtime
config, model/STT/TTS/threshold/offload value, device setting, listener, service
or Ollama process was modified or operated.

## 9. Tests and exact results

Mission 16 focused documentation tests were run in the repository virtual
environment with offline/cleared XDG environment:

```text
$env:HF_HUB_OFFLINE='1'
(clear XDG_DATA_HOME, XDG_CONFIG_HOME, XDG_CACHE_HOME, XDG_STATE_HOME)
.venv\Scripts\python.exe -m pytest tests/docs -p no:cacheprovider -q
```

Exact result: **112 passed, 1 warning** (pytest temp-root warning),
2026-12-18; Mission 15 baseline was `92 passed, 1 warning`. The 20 new
remediation guards are in `tests/docs/test_architecture_remediation_docs.py`.
A UTF-8/no-BOM check is performed on every Mission 16 deliverable and on
edited docs. The focused guard
suite checks: every C-01–C-13 has a disposition; no fabricated user approvals or
measurements; one authoritative shared-contract definition; all physical
requirements visible; no implementation authorization while blockers remain;
migration dependencies and rollback explicit.

## 10. Remaining blockers

1. **User approval (16 decisions):** A3, A5, B6, C5, C7, D4, D5, D6, D8, E1,
   E2, E3, E4, E5, F3, F4. None approved.
2. **Measurements (values unresolved):** B3, B4, B5, C1, C4, C5, C8, D2 and the
   C-13 routing/quality set; no numeric defaults invented.
3. **Physical Mission 9a baseline:** all items in
   `PHYSICAL_ACCEPTANCE_CHECKLIST.md` pending; P0 not closed; voice loop
   YELLOW — NOT READY; 2.0-55/2.0-56 not closed.
4. **Evidence gaps:** Mission 9c architecture review documents ABSENT; no
   Uzbek/mixed-language STT/TTS/mixed evidence.
5. **Production defects remain OPEN:** documentation remediation did not change
   production code/config; defects such as 2.0-73/74/76/78/79/80/81/82/83 remain
   for later implementation phases.
6. **Readiness gates:** GATE 0–5 remain **NOT PASSED**; implementation is not
   authorized while these blockers remain.

## 11. Exact next action

1. User reviews `USER_APPROVAL_REQUIRED.md` and records explicit decisions (or
   declines) for the 16 approval entries; no implied approval is assumed.
2. User performs the Mission 9a physical baseline using
   `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md` and
   `PHYSICAL_ACCEPTANCE_CHECKLIST.md`, recording exact evidence privately and
   reporting only allowed numeric/enumerated results into tracked docs.
3. For B3/B4/B5/C1/C4/C5/C8/D2 and C-13/C-12 protocols, run the named
   measurement/validation protocol and record results; keep values unresolved
   until recorded.
4. Re-run the architecture readiness gate (separate Mission 17/readiness rerun)
   after approvals/measurements/physical evidence exist; only then may a gate
   and implementation phase be considered. Mission 16 does not authorize
   implementation and does not pass any gate.
