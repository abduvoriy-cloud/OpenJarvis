# JARVIS — Remaining Risks

**Scope.** Risks that survive the corrected plan in `JARVIS_FINAL_EXECUTION_PLAN.md`. A risk here is one the plan does **not** close. If it were closed by a phase, it would be a task, not a risk.

Each risk states what is exposed, who is affected, the mitigation that exists, and the residual exposure that remains after the plan.

---

## 1. Risks the plan accepts (Tier A/B only)

### RK-1 · In-process code can still forge `verified` — by design of the platform

| | |
|---|---|
| **Exposure** | Any Python code executing in the JARVIS process can call `bus._tool_executor_event_publisher()` and, before T-24, mint provenance tokens. |
| **Affected** | Tier A/B users who install third-party tools, plugins, or skills. |
| **Mitigation in plan** | T-11, T-12, T-14, T-24 close every *known* in-process path. |
| **Residual** | Python has no in-process security boundary. A determined plugin author can always introspect. **Only Tier D (out-of-process Broker) actually solves this.** |
| **Honest statement** | "Verified means the executor observed the invocation. It does not mean the process is trusted." |

This is the most important residual risk. It must appear in the security documentation verbatim.

### RK-2 · "Verified" is a point-in-time claim

| | |
|---|---|
| **Exposure** | A file verified at write time can be modified afterwards. |
| **Affected** | Any user who treats a stored `verified` as current truth. |
| **Mitigation** | C1 requires "point-in-time final result only". T-15 negative tests. |
| **Residual** | Time-of-check/time-of-use on user-owned ordinary files is unsolvable without kernel-level controls. |

### RK-3 · Local single-user has no isolation

| | |
|---|---|
| **Exposure** | Tier A/B runs as one OS user; any process of that user can read the trace DB, the key, and the credentials. |
| **Mitigation** | G2 makes files owner-only. That stops *other* users, not *the same* user. |
| **Residual** | A compromised process running as the user wins. Accepted for Tier A/B; unacceptable for C. |

---

## 2. Constraint disposition matrix (N1–N9 and C1–C14)

Every mandatory constraint must appear here exactly once with an explicit disposition. This replaces the earlier "eight deferred constraints" prose, which was incomplete: it omitted C3, C4, C5, C9, C10, C12, C14 and all of N1–N9, leaving a reader unable to tell a handled constraint from a forgotten one.

**Disposition vocabulary.** `TASK` = a task in `JARVIS_MASTER_DEPENDENCY_GRAPH.md` delivers it. `PARTIAL` = some of it is delivered, the rest is explicitly deferred. `DEFER-D` = deferred to Tier D, no task, not claimed. `CONTRACT` = satisfied by design decision, verified by inspection, not by runtime test.

### 2.1 Hard constraints N1–N9

| ID | Requirement | Disposition | Task / mechanism | Test | Owner | Tier | Residual risk |
|---|---|---|---|---|---|---|---|
| **N1** | No event / `ToolResult` / dict / workflow may independently establish `VERIFIED` | **TASK** | T-10 (sole constructor), T-11, T-14 | 3 forgery vectors → `not_verified` (G1b) | T-VER | A | RK-1 (in-process introspection) |
| **N2** | One authoritative resolver | **TASK** | T-13 contract → T-10 scaffold | grep: `VERIFIED` constructed only in `resolve_verification` | T-VER | A | — |
| **N3** | Verification bound to an executor invocation | **TASK** | T-11, T-14 | V-5 publisher attack blocked (G3) | T-VER | B | RK-1 |
| **N4** | Forged verification fails closed | **TASK** | T-11, T-12 | V-2/V-3 → `not_verified`; 63-case matrix | T-VER | B | RK-1 |
| **N5** | Every serialisation sink protected | **TASK** (scope corrected) | T-12 over **21 confirmed sites**, not 5 or 22 | 63-case matrix (G3) | T-VER | B | RK-27 |
| **N6** | `TraceStore` transactional | **TASK** | T-61 (+ T-26 as prerequisite) | fault injection leaves no partial trace (G4) | T-AUD | B | — |
| **N7** | Trace reads enforce tenant/SID isolation | **TASK** | T-60, T-62 | two-SID probe (G7) | T-AUD | C | RK-12a |
| **N8** | Valid, tested SQLite schema with migrations | **PARTIAL** | T-26 introduces versioned migrations; T-60 uses them | `user_version` N→N+1, rows preserved | T-AUD | C | RK-26 |
| **N9** | Real Windows secret protection | **PARTIAL** | T-20 (OS backend), T-21 (DACL), T-23 (key) | `icacls` owner-only (G2) | T-SEC | B | RK-3 (same-user access) |

### 2.2 Product constraints C1–C14

| ID | Constraint | Disposition | Task / mechanism | Test | Owner | Tier | Residual risk |
|---|---|---|---|---|---|---|---|
| **C1** | Windows filesystem trust model; `VERIFIED` is point-in-time | **CONTRACT** | T-13 fixes "point-in-time only"; T-15 negative tests | stale-file probe | T-VER | B | RK-2 |
| **C2** | Single-use commit authorization + nonce ledger | **DEFER-D** | none — requires the Broker | not testable on this host | — | D | RK-4 |
| **C3** | Path / ADS / reparse-point hardening | **PARTIAL** | untracked `_safe_file_write.py` exists but is **not wired into the commit path**; T-74 scopes the write root | junction/ADS probe on the wired path | T-HARD | B→D | RK-5 |
| **C4** | `TraceStore` atomicity, FKs, one transaction per trace | **TASK** | T-61 | FK pragma + crash probe (G4) | T-AUD | B | — |
| **C5** | Authoritative resolution from signed proof only | **CONTRACT + TASK** | T-13 design; T-10 enforces the only path | grep + forgery probes | T-VER | A | RK-1 |
| **C6** | Offline, installer-pinned trust anchor | **DEFER-D** | none — needs installer work outside this repo | not testable | — | D | RK-6 |
| **C7** | Service SIDs / least privilege | **DEFER-D** | none — needs a Windows service install | not testable (non-elevated host) | — | D | RK-7 |
| **C8** | Durable journal / crash recovery across states | **DEFER-D** | none — depends on C2 | not testable | — | D | RK-8 |
| **C9** | Every sink uses resolver projections; no public verifier identity | **TASK** | T-12 (21 sites), T-82 (in-memory leak), T-75 (UI labels) | 63-case matrix + serializer probe | T-VER | B | RK-28 |
| **C10** | Sequence scope: `UNIQUE(coordinator_sid, trace_id, exec_seq)` | **PARTIAL** | T-60 delivers in-process SID scoping | two-SID probe (G7) | T-AUD | C | RK-12a, RK-12b |
| **C11** | Signing dependency + CNG key management | **DEFER-D** | none — `cryptography` absent, not a default dep | not testable | — | D | RK-9 |
| **C12** | Read-back timeout / ticket expiry | **DEFER-D** | none — meaningful only inside the Broker | not testable | — | D | RK-10 |
| **C13** | Pipe hardening (remote-client reject + DACL) | **DEFER-D** | none — depends on C7 | not testable | — | D | RK-11 |
| **C14** | Source-checked sink index stays current | **TASK** | T-93 (docs), plus Audit §2.3 as the index of record | line-number recheck | T-ENG | A | line drift recurs |

**Counts.** 23 rows total (N1–N9 = 9, C1–C14 = 14).

| Disposition | Count | IDs |
|---|---|---|
| `TASK` | 10 | N1, N2, N3, N4, N5, N6, N7, C4, C9, C14 |
| `CONTRACT` (design-only) | 1 | C1 |
| `CONTRACT + TASK` (design plus enforcement) | 1 | C5 |
| `PARTIAL` | 4 | N8, N9, C3, C10 |
| `DEFER-D` | 7 | C2, C6, C7, C8, C11, C12, C13 |

**10 + 1 + 1 + 4 + 7 = 23.** No constraint is unaccounted for, and no constraint is marked delivered that has no task. C5 is counted once in each category because T-13 fixes the design and T-10 enforces it; it is not two constraints.

### 2.3 Residual risks attached to the deferred constraints

These are the same exposures the earlier revision listed as RK-4…RK-11, retained under the same IDs so cross-references stay valid.

| ID | Constraint | What is missing | Why deferred | Consequence if ignored |
|---|---|---|---|---|
| **RK-4** | **C2** single-use commit authorization | No nonce ledger, no signed authorization, no replay protection, no durable commit-ID consumption | Requires the Broker process that Tier D introduces | A replay can commit twice; a captured authorization is reusable |
| **RK-5** | **C3** path / ADS / reparse hardening | No handle-relative opens for the commit path, no ADS or junction traversal defence | Partially mitigated by the untracked `_safe_file_write.py`, which is **not wired into the commit path** | Symlink/junction and ADS traversal can escape the managed root |
| **RK-6** | **C6** offline trust anchor | No installer-pinned anchor; the config dir resolves to `C:\Users\i7\.freecode\native\data\openjarvis` (externally controlled, per `CURRENT_STATE:143`) | Needs installer work outside this repo | An attacker who controls the config dir controls the trust root |
| **RK-7** | **C7** service SIDs / least privilege | No separate identity, no privilege drop, no `SeImpersonatePrivilege` check | Needs a Windows service install | The verifier runs with the user's full rights |
| **RK-8** | **C8** durable journal / crash recovery | No journal states, no acknowledgement-loss recovery | Depends on C2 | A crash between commit and acknowledgement loses or duplicates the record |
| **RK-9** | **C11** CNG key / signing dependency | `cryptography` is not installed and not a default dependency | Tier D packaging decision | Proof feature silently unavailable; the vault cannot run at all |
| **RK-10** | **C12** read-back timeout | No bounded read-back; a hung filesystem blocks verification indefinitely | Small, and only meaningful inside the Broker | A slow network share can wedge the executor |
| **RK-11** | **C13** pipe hardening | No pipe ACL, no framing limits, no client token validation | Depends on C7 | The Broker IPC surface is unprotected |

### 2.4 C10 splits into two risks — the retired `RK-12`

The retired `RK-12` merged two different exposures with different severities and different fixes. They are now separate, and `RK-12` is no longer a live ID anywhere in this register.

| ID | Exposure | Tier | Fix | Residual |
|---|---|---|---|---|
| **RK-12a** | **No cross-SID isolation today.** `traces.trace_id` is globally `UNIQUE` and there are no `coordinator_sid` / `execution_seq` columns, so two users cannot even be represented. | C | T-60 + T-62 | Closed at Tier C within one process |
| **RK-12b** | **No cross-process sequence identity.** Even after T-60/T-62, `execution_seq` is allocated in-process. Two coordinators in two processes can still collide, and T-25 only *refuses* the second writer rather than assigning it identity. | D | Coordinator + Broker (not planned) | Tier C is safe within one process, not across processes |

This split matters because RK-12a is a *defect with a task* and RK-12b is a *design gap with no task*. Keeping them in one row let the plan look as if T-60 closed both.

### 2.5 Why 7 constraints are deferred rather than planned

C2, C6, C7, C8, C11, C12, C13 all depend on a component that does not exist — the out-of-process Broker — or on machine capabilities this host does not have: an elevated service install, a CNG key store, a second identity. Writing tasks for them would produce gates that can never be executed, which is precisely the defect this audit was created to remove (Audit A-17).

**Verification honesty.** These 7 constraints **cannot be tested on this host**. It is a non-elevated Windows workstation with no service install, no CNG provisioning, and no second identity. Any claim that they work would be unverifiable and therefore false.

**Tier gate.** Tier D is entered only when all 7 DEFER-D rows have tasks, tests, and executed evidence, plus a fresh Broker design review (RK-22). No task in this plan schedules that work.

---

## 3. Risks created by the plan itself

### RK-13 · The schema migration (T-60) can destroy existing traces

| | |
|---|---|
| **Exposure** | `traces` currently has `trace_id UNIQUE` and no SID columns. A naive migration that adds `coordinator_sid` and changes uniqueness must rebuild the table. |
| **Affected** | Every existing user's audit history. |
| **Mitigation** | T-26 (versioned migrations) before T-60; migration test from a v0 DB; back up before migrate. |
| **Residual** | See **RK-26**: no migration framework exists today, so this mitigation is itself new work. |

**This is destructive.** Confirm with the user before running any migration against a real trace DB.

### RK-25 · "Single-writer" was a convention, not an invariant

| | |
|---|---|
| **Exposure** | `TraceStore` serialises with `_db_locked` + `threading.RLock` + `check_same_thread=False`. That is **in-process only**. `PRAGMA journal_mode=WAL` lets a second process open the same file. Nothing enforces the code comment's deferral to `server/app.py`. |
| **Affected** | Tier B users who run the CLI and the server at once — an ordinary workflow, and the one that silently corrupts traces. |
| **Mitigation in plan** | T-25 adds cross-process enforcement that *refuses* the second writer rather than sharing it. |
| **Residual** | Until T-25 lands, every claim of "single-writer" in the source documents is unsupported. After T-25, a second writer is a hard error rather than a feature — acceptable for Tier C, not for a multi-process Tier D design. |

**Why this was missed.** The documents derived "single-writer" from observing an `RLock` and a WAL pragma. Neither is a cross-process lock. This is V-20.

### RK-26 · No migration framework exists, so T-60 is currently irreversible

| | |
|---|---|
| **Exposure** | `PRAGMA user_version` is `0`. The only schema-change mechanism is an ad-hoc `ALTER TABLE ... ADD COLUMN` executed at connection time (`store.py:648`). There is no ordered, versioned, reversible path. |
| **Affected** | Anyone who runs a schema change against a real trace DB. |
| **Mitigation in plan** | T-26 introduces versioned migrations and must land **before** T-60. |
| **Residual** | T-26 is new, untested infrastructure. A buggy first migration on a populated DB has no rollback other than a file restore. |

**Consequence for sequencing.** T-60 cannot be scheduled as "can start immediately" as the earlier revision said. Its predecessors are **T-26** (migration framework) and **T-13** (the receipt contract that decides which schema columns C10 needs). In `traces/store.py` it also sits after **T-61** in cluster B, because a schema change must not straddle an untransacted `save()`. It is rank 1 in §4.1 and executes in Phase 7.

### RK-27 · Three v4 sink rows are phantom; the inventory missed one real sink

| | |
|---|---|
| **Exposure** | The v4 inventory lists 22 sinks. Three are not sinks at all in this tree: `skills/tool_adapter.py` (zero verification references), `agents/manager.py` (raw `json.dumps`, no verification projection), `evals/backends/jarvis_agent.py` (zero references). Conversely `cli/skill_cmd.py` is a real sink that v4 never listed, and `cli/ask.py` was listed but still trusted the raw `verification` field. Line references drifted once the receipt wiring shifted them. |
| **Affected** | Any implementer working from v4 directly. |
| **Mitigation in plan** | Audit §2.3 is the reconciled index of record (**21 sites, 14 modules**); T-12 and G3 target 21; T-93 keeps it current (C14). `cli/ask.py` is fixed in this mission; `cli/skill_cmd.py` was added and is receipt-gated. |
| **Residual** | Line numbers drift again on the next large refactor. The count (21) is stable; the offsets are not. |

**Why it matters.** A gate written against 22 demands three tests that can never pass, so the gate can never close — and the owner cannot tell whether the failure is real. A gate written against 20 silently skips a user-facing surface. This is the failure mode the audit exists to prevent.

### RK-29 · The trace-provenance sentinel is forgeable in-process (T-24, open)

| | |
|---|---|
| **Exposure** | `traces/store.py` trusts `_ValidatedVerificationMetadata(provenance=_VERIFICATION_PROVENANCE)`. Both names are module-level and importable, and any in-process code can construct the wrapper by hand. `TraceStore.save()` then sees "trusted" provenance, signs the record with the real HMAC key, and `get()` reloads it as `verified`. Reproduced this mission: a hand-built wrapper with `status="verified"` round-trips through the store as `verified`. |
| **Affected** | Tier A/B users who install third-party tools, plugins, or skills. |
| **Mitigation in plan** | None that is honest. T-24 as originally written cannot close this: Python has no in-process security boundary, so any token this process can check, this process can mint. The *escalation* path is closed at the executor (`resolve_verification` ignores the raw field and requires an executor-minted receipt), so the only path to a forged `verified` needs code already running inside the process — which could equally call `ToolExecutor` directly. |
| **Residual** | In-process forgery remains possible **by construction**, not by oversight. Only Tier D (out-of-process Broker, where the key is never in the tool's process) actually solves it. |

**Honest statement.** "Verified means the executor observed the invocation. It does not mean the process is trusted." This is the same limit as RK-1 and must be documented verbatim wherever `verified` is presented as a security property.

### RK-30 · Resolvers disagreed on unprovenanced negative outcomes (fixed)

| | |
|---|---|
| **Exposure** | `resolve_verification` discarded a claimed `verification_failed` when no receipt was present, while `resolve_verification_fields` preserved it. The same result therefore printed `verification_failed` in one surface and `not_verified` in another. |
| **Affected** | Any consumer comparing CLI and API output; a hidden failure could read as "unknown" rather than "failed". |
| **Mitigation in plan** | Fixed in this mission: both resolvers now preserve a negative claim, and only affirmative claims require provenance. A valid receipt still outranks a forged negative, so the escalation path is unchanged (verified by probe). Pinned by C-17b/C-17c. |
| **Residual** | None functionally; the rule is now stated in one place and tested from both entry points. |

### RK-31 · Three sinks crashed or trusted raw input on malformed data (fixed)

| | |
|---|---|
| **Exposure** | Building the 63-case matrix surfaced three sinks that violated its "malformed" column. `server/routes.py:_serialize_tool_results` and `cli/ask.py:_tool_verification_payload` both raised `AttributeError` when handed a non-`ToolResult` (a deserialiser or plugin boundary can do this) — a crash is not a refusal, and on a request path it is a 500 rather than a `not_verified` answer. Separately `cli/skill_cmd.py:_safe_verification_status` was dead code that called `normalize_verification_result` directly, so it would have reported `verified` for any caller-supplied claim if a future caller reused it. |
| **Affected** | Any consumer that serialises or formats tool outcomes, including the HTTP API and both CLI surfaces. |
| **Mitigation in plan** | All three fixed in this mission. Non-`ToolResult` entries now emit a `not_verified`/`unknown` row with empty verifier and evidence; `ask` uses `getattr` and a strict `is not True` success check; the `skill_cmd` helper now routes `ToolResult` → `resolve_tool_result_verification`, `SkillStepOutcome` → `resolve_verification_fields`, `VerificationResult` → unattributable, else `NOT_VERIFIED`. Pinned by matrix rows S-09, S-18, S-19, S-20. |
| **Residual** | None functional. The failure mode is general though: every new display surface needs the same two rules (no direct `.success`, no trusting a bare claim), which C14's sink-index recheck is meant to catch. |

**Why this is worth recording.** These were found by writing the gate, not by reading the code: each sink looked correct when handed a well-formed `ToolResult`. That is the argument for the matrix existing as an executable artifact rather than a checklist.

### RK-28 · Verifier identity can leak before a store round-trip

| | |
|---|---|
| **Exposure** | In-memory objects carry verifier metadata that the resolver has not yet projected; serialising them early exposes verifier identity (v4 C9, finding S-12). |
| **Affected** | Tier B users whose traces are relayed to a UI or an external consumer. |
| **Mitigation in plan** | T-82 strips metadata on the serializer paths; T-12 keeps sinks resolver-only; T-75 removes pre-resolver UI badges. |
| **Residual** | Any new serializer added after T-12 re-opens the leak. C14 requires the sink index to be rechecked at each implementation review — a process control, not an enforced one. |

### RK-14 · `traces/store.py` is a collision hotspot

| | |
|---|---|
| **Exposure** | The file carries 740 uncommitted added lines and 17 removed (`git diff --numstat`). **Seven** tasks need it. They form two clusters — key/provenance (`T-23` → `T-24`) and schema/transaction (`T-26` → `T-61` → `T-60` → `T-62` → `T-25`) — but only **T-23 is cleanly disjoint** (lines 33–86). `T-24` rewrites the `_verification_metadata_for_storage(...)` call inside `save()` at line 695, so it overlaps T-61. |
| **Mitigation** | Serial ordering per dependency graph §5, and `T-24` is scheduled beside `T-61` in Phase 4 rather than with `T-23` in Phase 2. T-23 can run early precisely because nothing else edits lines 33–86. |
| **Residual** | Only T-23 is safely parallel with the schema work. The other six conflict pairwise through `save()` and `__init__`, so any parallelism among them produces a merge conflict in the most security-sensitive file in the repo. |

### RK-15 · The 6 "real" failures may mask more

| | |
|---|---|
| **Exposure** | 75 of 95 failures are `pytest-asyncio` artifacts. Once the plugin is installed, those 75 execute for the first time — and some may fail. |
| **Mitigation** | G0 requires a fresh baseline *after* installing the plugin. |
| **Residual** | The real-failure count is unknown until T-91 lands. The plan budgets one week of surprise here. |

### RK-16 · Probe corpus is not version-controlled

| | |
|---|---|
| **Exposure** | Every acceptance claim in the source documents cites `%TEMP%\opencode\*.py`. Those files are outside the repo and will be lost. |
| **Mitigation** | T-90 commits them as tests. **Moved to Phase 1a** so G1b–G5 are auditable when first claimed. |
| **Residual** | Closed by T-90, with one caveat: probes written *after* T-90 must be committed with the task that adds them, or the gap reopens. That is a process control, not an enforced one. |

---

## 4. Product risks not addressed by the trust work

| ID | Risk | Tier affected | Note |
|---|---|---|---|
| **RK-17** | `code_interpreter` is not a sandbox; the format-string dunder hole (S-2) leaks class reprs | A/B/C | T-80 closes the specific hole; the interpreter remains unsandboxed. Use `code_interpreter_docker`. |
| **RK-18** | Capabilities off by default means the policy engine never runs | A/B | T-81 turns it on for C. For A/B it stays off by design. |
| **RK-19** | Connectors (Apple Calendar/Contacts/Health/Music/Notes) report state without a live check | A/B | Only channels are fixed (T-72); connectors are out of scope. |
| **RK-20** | No live inference engine in this environment means engine-backed paths stay unverified | A/B | Cannot be closed on this host. Every chat/deep-research claim remains UNVERIFIED. |
| **RK-21** | Frontend/desktop ships its own "verified" wording independent of the resolver | A | T-75 fixes the label; the Tauri bundle must be rebuilt to take effect. |

---

## 5. Governance risks

### RK-22 · The v4 Broker design is not approved

`v4.md` ends "APPROVE WITH REQUIRED CHANGES — this is not implementation approval." A prior review recorded it as **MAJOR REVISION REQUIRED**. Any Tier D work must begin with a fresh design review, not with code.

### RK-23 · Document authority is undefined

Three documents each claim to define the order of work with incompatible results (Audit A-03, A-04, A-05). This plan asserts primacy, but nothing in the repo enforces it.

**Decision: the original eight documents are not modified and are not marked superseded.** The brief for this review forbids editing them, and a banner would have changed the artefact under audit. Authority therefore rests on three conventions instead: `JARVIS_FINAL_EXECUTION_PLAN.md` §0 declares itself authoritative, `JARVIS_MASTER_PLAN_AUDIT.md` §3 records each contradiction with the document that wins, and `JARVIS_MASTER_DEPENDENCY_GRAPH.md` is the only task register.

**Residual:** a reader who opens only `JARVIS_IMPLEMENTATION_PHASES.md` will still follow the wrong order. Nothing in the repo prevents that. This risk stays open by design.

### RK-24 · Baseline mislabeling will recur

Every document says `HEAD debe666` while describing the working tree. Anyone who trusts the label will branch from the wrong commit and lose the subsystem. The non-destructive snapshot (Phase 0, already taken: stash object `207fdac4` plus an external copy) is the recovery mechanism; **pinning the label in the corrected documents is the only durable fix**, and it lasts only until the next document repeats the error.

---

## 6. Residual risk summary by tier

| Tier | Residual risks that remain after the plan |
|---|---|
| **A** | RK-1, RK-2, RK-3, RK-17, RK-18, RK-19, RK-20, RK-21, RK-24 |
| **B** | RK-1, RK-2, RK-3, RK-13, RK-15, RK-17, RK-19, RK-20, RK-25 (before T-25 lands), RK-28 |
| **C** | RK-1, RK-2, RK-3, RK-5, RK-12b, RK-13, RK-22, RK-25, RK-27, RK-28, and every DEFER-D constraint (RK-4, RK-6…RK-11) |
| **D** | Only what a fresh design review finds; nothing in this plan claims D |

**No tier in this plan reaches zero residual risk.** Tier B is the realistic near-term target and still accepts RK-1 (in-process forgery by a trusted plugin), which is a genuine, documented limitation rather than a defect. Tier C removes the *isolation* gaps but keeps every *hardening* gap, because those are Tier D by definition (§2.5).

---

## 7. Risks that are actually bugs and must not be filed here

These were almost left as "risks" but are fixable and are tracked as tasks. Listing them prevents them drifting back into this register:

- Trace signing key at `0o666` → **T-23**
- `PRAGMA foreign_keys` off → **T-61**
- `create_app(api_key="")` bypass → **T-83**
- CLI memory chunks unrecallable → **T-30**
- `chmod` inert on Windows → **T-21**
- Executor publisher reachable in-process → **T-14**
- Stale pytest DACL → **T-91**

---

## 8. Retired risk IDs

| Retired ID | Replaced by | Why |
|---|---|---|
| `RK-12` | `RK-12a` (no cross-SID isolation, closed by T-60/T-62) and `RK-12b` (no cross-process sequence identity, Tier D) | One row let the plan appear to close both with T-60. Any remaining `RK-12` mention in this document is historical and refers to neither live risk. |
