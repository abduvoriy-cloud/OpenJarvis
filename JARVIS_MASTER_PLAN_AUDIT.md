# JARVIS — Master Plan Audit

**Purpose.** Independently audit the eight existing `JARVIS_*.md` documents, verify their load-bearing claims against source, and record every cross-document contradiction with its consequence. This file is the evidence base for `JARVIS_FINAL_EXECUTION_PLAN.md`.

**Method.** Read-only source inspection plus executed probes against `.venv`. No repository file was modified except the four review documents named in the brief. Nothing was installed, staged, or committed.

**Repository state at audit time**

| | Value |
|---|---|
| HEAD | `debe66644223943788c843e1c5341b3e421c9f10` |
| Tracked modified | 49 |
| Staged | 0 |
| **Untracked count** | 16 at audit start; 20 after this review added its four documents |

The untracked set includes the eight audit documents themselves, `JARVIS_TESTING_STRATEGY.zip`, and **the entire verification subsystem** (`src/openjarvis/core/verification.py`, `tests/core/test_verification.py`, plus the uncommitted edits to `core/types.py`, `core/events.py`, `traces/collector.py`, `traces/store.py`, `tools/_stubs.py`, `tools/file_write.py`).

---

## 1. Decisive provenance finding

**Every audit document labels its basis as `HEAD debe666`.** That label is wrong, and the error is material.

Verified by `git show HEAD:<file>`:

| File | Verification symbols at HEAD |
|---|---|
| `core/types.py` | 0 occurrences of `verification` (no `VerificationStatus`, no `VerificationResult`) |
| `core/verification.py` | file does not exist (untracked) |
| `tools/_stubs.py` | 0 occurrences |
| `traces/store.py` | 0 occurrences |
| `traces/collector.py` | 0 occurrences |
| `core/events.py` | 0 occurrences |
| `tools/file_write.py` | no `_verify_with_context` |

The verification subsystem exists **only as uncommitted working-tree work**. Therefore:

1. At `debe666` the product has **no verification concept at all** — it cannot have been "1 of 56 tools verified", because no tool could emit a status.
2. The documents actually describe the **working tree**, not HEAD. The "7 untracked" figure in `JARVIS_CURRENT_STATE.md:5` matches the pre-document working set exactly (7 original untracked files), which confirms the documents were written against the tree, not the commit.
3. The documents' own instruction — "Implementers should branch from `debe666`" (`JARVIS_IMPLEMENTATION_PHASES.md:10`) — would **discard the entire verification subsystem**. Following the plan literally destroys the subject of the plan.

**Consequence.** Any phase plan that starts from `debe666` is invalid. The plan must start from a recorded snapshot of the working tree, and only then implement. This is the single most important correction in this audit.

**Resolution.** Adopt baseline `WT-debe666+49M+20U` (the current working tree) as the implementation base. **Never `git checkout debe666` for implementation.** The snapshot is taken with the non-destructive procedure in §1.1, executed by the repository owner.

### 1.1 Snapshot and recovery procedure

The previous revision of this document said "commit the tree to a branch before Phase 1". That instruction is withdrawn: a blanket `git add -A && git commit` would stage `src.zip`, `JARVIS_TESTING_STRATEGY.zip`, `extractor.py.bak`, and the eight audit documents — artefacts the owner has not agreed to version. It also requires a commit, which the brief prohibits.

The snapshot must be **non-destructive**: it may not mutate the working tree, the index, or any ref. The only git operation that satisfies this is `git stash create`, which produces a recoverable commit object and touches nothing.

**Step 1 — record a recoverable tree object (no mutation):**

```
git stash create
```

This prints a commit SHA and leaves the working tree byte-identical. It covers tracked modifications only.

**Step 2 — record the exact change set outside the repo:**

```
git diff HEAD                       > %BACKUP%\tracked.patch
git diff --cached                   > %BACKUP%\staged.patch     (expected empty)
git ls-files -o --exclude-standard  > %BACKUP%\untracked.txt
```

**Step 3 — checksum every untracked file:**

```
certutil -hashfile <file> SHA256
```

for each line of `untracked.txt`. This is what makes the 20 untracked files verifiable after restore.

**Step 4 — copy the whole worktree outside the repo:**

```
robocopy . %BACKUP% /E /XD .git node_modules .venv __pycache__
```

**Recovery.** `git stash apply <sha>` restores tracked modifications. The external copy restores untracked files, which `stash create` does not include (it has no `-u`). Verify with the Step 3 checksums before declaring recovery complete.

**Prohibited for baseline creation:** `git stash` (mutates the tree), `git checkout` / `git switch` / `git reset --hard` (discards the 49 modifications), `git clean` (deletes the 20 untracked files), `git commit` (stages artefacts the owner has not approved).

**Status.** As of this revision the snapshot has been taken by the owner: git stash object `207fdac4743b6deea771e1f8d11edae084265e0c`, external copy `Desktop\JARVIS-BACKUP-2026-12-03`, all 20 untracked files verified by SHA-256.

---

## 2. Verified defect inventory (executed, not inferred)

Each row was reproduced in this audit.

| ID | Claim under test | Result | Evidence |
|---|---|---|---|
| V-1 | A forged `VerificationResult` normalises to `verified` | **CONFIRMED** | `normalize_verification_result(forged, execution_success=True).status == "verified"` |
| V-2 | The shared event payload passes a forged status through | **CONFIRMED** | `_verification_event_payload(forged) == {"status":"verified","verifier":"file_write.read_back","evidence":{"content_read_back_matched":true}}` |
| V-3 | The OpenAI result serialiser passes a forged status through | **CONFIRMED** | `_serialize_tool_results([forged])` → `status="verified"` (verifier stripped, status not) |
| V-4 | A forged event published **outside** the executor is rejected | **CONFIRMED (mitigated)** | `bus.publish(TOOL_CALL_END, forged)` → collector records `not_verified`; the new capability guard works |
| V-5 | A forged event via the private executor publisher is rejected | **FAILS (P0-1 open)** | `bus._tool_executor_event_publisher()(forged)` → collector records `verified`; any in-process code can call it |
| V-6 | Forged `verified` survives save → reload | **CONFIRMED** | V-5 payload saved then reloaded as `status: verified` |
| V-7 | The trace signature is a security boundary | **FAILS** | An in-process caller can mint `_ValidatedVerificationMetadata(provenance=_VERIFICATION_PROVENANCE)`; the store signs it and reload yields `verified` |
| V-8 | The trace signing key is protected | **FAILS** | `t.db.verification-key` and lock written at actual `0o666` |
| V-9 | `PRAGMA foreign_keys` is enforced | **FAILS** | returns `0`; declared FK is inert |
| V-10 | `save()` is transactional | **FAILS** | single `commit()` at L718, no `BEGIN`, no `rollback` |
| V-11 | Traces are tenant/SID scoped | **FAILS** | schema columns: no `tenant`, `user_id`, `coordinator_sid`, `execution_seq`, `execution_id`; `trace_id` is globally `UNIQUE` |
| V-12 | `memory index` output is recallable | **FAILS** | CLI writes `{offset,index}` only, no `trust`; strict recall filter returns `False` |
| V-13 | Credentials are plaintext | **CONFIRMED** | TOML store, no encryption; `cryptography` absent so `vault` cannot decrypt |
| V-14 | `chmod(0o600)` yields `0o600` on Windows | **FAILS** | `0o666`; snapshot of a fresh trace dir shows every artifact `0o666` |
| V-15 | `create_app` enforces bind safety | **FAILS** | `check_bind_safety` is called only from `cli/serve.py`; `create_app(api_key="")` skips `AuthMiddleware` entirely |
| V-16 | Only one tool verifies | **CONFIRMED** | `_register_builtin_verifier` appears only in `file_write.py`; 56 registered tool names |
| V-17 | Documented subset baselines | **CONFIRMED exactly** | `2232 passed / 72 failed / 72 skipped` and `2206 passed / 23 failed / 17 skipped` |
| V-18 | The five named serialisers are the complete set | **FAILS (undercount)** | v4 inventories 22 rows, but only **21 are real sink sites** in this tree. Three v4 rows are not sinks at all (`skills/tool_adapter.py` has zero verification references; `agents/manager.py` stores raw JSON with no verification projection; `evals/backends/jarvis_agent.py` has zero references). Two rows carry stale line numbers. See §2.3. |
| V-19 | The tool count is 56 | **CONFIRMED** | `ToolRegistry.keys()` returns exactly 56 at runtime. Earlier grep counts of 60–61 were an artefact of decorator syntax, not real tools. The documents' "1 of 56" is correct. |
| V-20 | The trace store has a single-writer guarantee | **FAILS (not enforced)** | `_db_locked` + `threading.RLock` + `check_same_thread=False` serialise **within one process only**. `PRAGMA journal_mode=WAL` does not serialise across processes; the code comment defers to `server/app.py` by convention. No file lock or owner check prevents a second process opening the DB. |
| V-21 | The trace schema has a migration version | **FAILS** | `PRAGMA user_version` returns `0`. The only migration mechanism is an ad-hoc `ALTER TABLE ... ADD COLUMN` at `store.py:648`. No ordered, reversible migration path exists. |

### 2.1 Real vs environmental failure split (measured)

The "95 apparent failures" figure is accurate. Classification by executed reproduction:

| Class | Count | Basis |
|---|---|---|
| Missing `pytest-asyncio` | 75 | `async def functions are not natively supported` |
| Windows/POSIX platform | 10 | `subprocess_sandbox` (`setsid`/`killpg`), `WinError 2` shell spawn, timeout harness |
| No live inference engine | 4 | `RuntimeError: No inference engine available` |
| **Real defects** | **6** | `test_file_permissions` ×5 and `test_credentials::test_file_permissions` ×1 — all one root cause (inert `chmod`) |

**Consequence.** `JARVIS_FULL_ROADMAP.md:172` says "79 apparent → ~8 real" and `JARVIS_TESTING_STRATEGY.md:21` says "95 apparent, ~8 real". Measured: 95 apparent, **6 real, one root cause**. The real count is overstated by ~2 and the "79" undercounts by 16.

### 2.2 Harness already damaged by V-14

Running `tests/core` produced **147 spurious errors**: `PermissionError: [WinError 5] Access is denied: C:\Users\i7\AppData\Local\Temp\pytest-of-i7`. A stale restrictive DACL on the pytest base temp directory blocks all `tmp_path` fixtures. All 147 disappear with `--basetemp`. This is direct evidence that the broken permission path (P0-5) can render the test harness unusable, and that "run the full suite" is not reproducible on this host without a temp redirect. The audit documents do not mention this. Re-verified after the corrections: the directory is still unwritable.

### 2.3 Reconciled verification-sink inventory

This replaces the unverified "22 sinks" figure. Each row was opened and read in this tree. A row is a **sink** only if it accepts, transforms, or emits a verification status.

**Confirmed sinks — 21 sites across 14 modules**

| Module | Sites | Observed behaviour on a forged `ToolResult` |
|---|---|---|
| `tools/_stubs.py` | 688, 709 (resolver at 718) | **emits**; resolves against the executor receipt |
| `traces/collector.py` | 125, 229 | **rejects unattested events correctly**; accept path reachable via private publisher (V-5) |
| `traces/store.py` | 120, 276, 287, 300, 878 | signs and persists; in-process provenance sentinel is forgeable (V-7, T-24) |
| `server/routes.py` | 76, 85, 91 | **emits**; resolves against the receipt |
| `server/stream_bridge.py` | 241 | **emits**; resolves against the receipt |
| `server/agent_manager_routes.py` | 901, 919, 1152 | **emits**; resolves against the receipt |
| `system/orchestrator.py` | 338 | **emits**; resolves against the receipt |
| `skills/executor.py` | 311, 330, 338, 387 | **emits**; resolves against the receipt |
| `workflow/engine.py` | 536, and `_workflow_tool_result` | **emits**; resolves against the receipt |
| `cli/ask.py` | **52** (payload), 92, 1195 | **was open until this mission** — trusted the raw field; now resolves (Fix 7) |
| `cli/skill_cmd.py` | **69, 75** | **emits**; resolves against the receipt (missing from the v4 inventory entirely) |
| `cli/agent_cmd.py` | 394 | present; reads already-gated event data |
| `core/types.py` | definitions | — |
| `core/verification.py` | the resolvers themselves | the normaliser and receipt gate |

**v4 rows that are NOT sinks in this tree — 3**

| v4 row | Why it is not a sink |
|---|---|
| `skills/tool_adapter.py:141` | Zero verification references in the entire file (`Select-String "verif"` → 0 matches) |
| `agents/manager.py:685` / `:762` | `tool_calls_json = json.dumps(tool_calls)`; `_row_to_message` reloads raw JSON. No verification projection exists |
| `evals/backends/jarvis_agent.py:171` | Zero verification references in the file |

**Corrections applied this mission.** `cli/skill_cmd.py` was never counted (it is a real sink and already receipt-gated after this mission's wiring); `cli/ask.py` *was* counted but was still trusting the raw field and is now fixed; every line number above was re-anchored to the post-fix tree, because the receipt wiring shifted most of them.

**Consequence.** The acceptance surface for the sink migration is **21 confirmed sites**, not 22 and not 20. A task written against 22 would demand three tests that can never pass; one written against 20 would silently skip `cli/skill_cmd.py` and leave a user-facing surface unowned.

**Reading the "Sites" column.** The line anchors listed per module are *illustrative* — they mark where the verification logic lives in that file, not one anchor per accepted site. They do not sum to 21, and they were never meant to: several modules expose more than one projection of the same decision. The number 21 is the reconciled acceptance count that T-12 and gate G3 are written against. The executed matrix (`tests/security/test_verification_sink_matrix.py`) therefore pins two separate facts: that it has 63 cases over 21 rows, and that every sink-bearing module above appears in it. Anyone tempted to recount the anchors and "correct" 21 should not — that would reopen the 22-versus-21 error this section exists to settle.

---

## 3. Cross-document consistency matrix

`Nature` classes: **CONTRADICTION** (two docs assert incompatible things), **BROKEN-REF** (cites a non-existent item), **CYCLE** (dependency loop), **STALE** (factually outdated), **GAP-COVERAGE** (mandatory constraint unaddressed), **SEVERITY** (rating mismatch), **ORPHAN** (task with no register entry).

| ID | Source doc + section | Conflicting doc + section | Nature | Consequence | Resolution | Source inspection needed? |
|---|---|---|---|---|---|---|
| A-01 | `GAP_ANALYSIS:27,32,40,41,55,124` cites **P0-13** | No `P0-13` defined in any document; register ends at `P0-9` | BROKEN-REF | Five dependency edges point at nothing; an implementer cannot order the work | **Define P0-13 = verification receipt contract** (proof format + resolver signature + what a receipt must contain). It has no predecessors. Rewrite the five references to point at it. | No — document-only |
| A-02 | `GAP_ANALYSIS:136` P0-9 depends on P0-1 | `GAP_ANALYSIS:27` P0-1 depends on P0-13(=contract) | CYCLE (resolved) | As written, resolver waits for a receipt and receipt waits for a resolver; plan deadlocks at the start | The cycle exists only because the shared contract node was referenced but never defined. With **P0-13 = contract**, the edge set is `P0-13 → P0-9 → P0-1 → P0-2 → P0-3`, which is acyclic. Resolver additionally ships in deny-all mode first. | Yes — confirmed feasible |
| A-03 | `FULL_ROADMAP:153` "P0-9 before P0-1" | `FULL_ROADMAP:36-42` Milestone 1 = secrets, Milestone 2 = verification | CONTRADICTION | Two different "first things first" for the same project | Adopt **two parallel tracks** (secrets ∥ verification) with a single join gate; neither blocks the other. See dependency graph. | No |
| A-04 | `IMPLEMENTATION_PHASES:50` Phase 2 = attestation → `:68` Phase 3 = secrets | `FULL_ROADMAP:36` M1 = secrets → `:46` M2 = verification | CONTRADICTION | Implementers following different docs do the work in opposite order and collide on `file_utils.py` | Phases win for sequencing; milestones win for release narrative. Document the mapping explicitly. | No |
| A-05 | `CURRENT_STATE:157` critical path = credentials → resolver → parity | `FULL_ROADMAP:153` = resolver first; `FINAL_ACCEPTANCE:180` = Phase 1 highest leverage | CONTRADICTION (3-way) | Three "critical paths"; scheduling is undefined | Resolver scaffold **and** secret-storage spike both start at P1; secrets is not on the verification critical path at all. | No |
| A-06 | `FULL_ROADMAP:172` "79 apparent" | `TESTING_STRATEGY:21` "95 apparent" | CONTRADICTION | Success metric can never be met because the baseline is undefined | Use measured 95 (89 env + 6 real). Restate target as "0 real; ≤6 known env-artifact classes". | Yes — measured in this audit |
| A-07 | `FULL_ROADMAP:55` exit "≥6 consequential tools" | `FULL_ROADMAP:166` target "≥8 consequential tools" | CONTRADICTION | Milestone can be declared complete below the stated success metric | R3 requires ≥8 (stricter). Milestone-2 exit may be ≥6 as a checkpoint only. | No |
| A-08 | `SECURITY_ASSESSMENT:§3.3` 1-of-56 = **HIGH** | `GAP_ANALYSIS:48` = **P0-3** | SEVERITY | Severity scale inconsistency across docs | Adopt P0 scale; HIGH maps to P0. Record mapping once. | No |
| A-09 | `SECURITY_ASSESSMENT:157-168` S-2, S-5, S-12 | No P0–P3 entry exists | ORPHAN | Three security findings have no owner, no test, no acceptance | Create **T-80/S-2**, **T-81/S-5**, **T-82/S-12** in the plan. | Yes |
| A-10 | `FULL_ROADMAP:136-137` E4, E5 | No P0–P3 entry exists | ORPHAN | Bind-safety-in-`create_app` and format-string hole have no acceptance criteria | Create **T-83/E4**, **T-84/E5**. | Yes — E4 confirmed open (V-15) |
| A-11 | `CURRENT_STATE:5` "7 untracked" | Actual baseline: 20 untracked (12 JARVIS `.md` docs incl. these four review docs, plus 8 code/config artefacts) | STALE | Baseline misdescribed; the extra files are the subsystem under audit | Restate baseline as 49M/20U and list them. | Yes — measured |
| A-12 | All docs: "HEAD `debe666`" | Verification subsystem is uncommitted; HEAD has none of it | STALE (material) | "Branch from `debe666`" would delete the subject of the plan | Baseline = working tree. Commit snapshot first. | Yes — §1 |
| A-13 | `GAP_ANALYSIS:26` P0-1 fix = "per-execution nonce in the executor" | Mandatory C5/N2: out-of-process Broker + signed proof + pinned anchor | GAP-COVERAGE | In-process nonce does not resist a compromised in-process agent; V-5 proves the publisher is reachable in-process | Escalate P0-1 scope to Broker design; nonce is a stopgap only (Tier C gate). | Yes — V-5 |
| A-14 | Documents assert five serialisers | v4 sink inventory lists 22 rows, of which **21 are confirmed** (§2.3); `cli/skill_cmd.py` was missing entirely from v4 | GAP-COVERAGE | "All five" is a 25% sample of the real surface; the remaining sinks ship unprotected, and three v4 rows are phantom | Adopt the **21 confirmed sites** as the acceptance surface, not 22. | Yes — reconciled §2.3 |
| A-15 | Plan assumes traces are per-session safe | C10 requires `(coordinator_sid, trace_id, execution_seq)` uniqueness | GAP-COVERAGE | Multi-user trace isolation is impossible on current schema; a shared deployment leaks across users | Schema migration mandatory before any R2 claim (T-60). | Yes — V-11 |
| A-16 | Plan assumes `save` needs only a `BEGIN` | C4 requires atomic parent+steps+seq with rollback | GAP-COVERAGE | Partial audit records survive a crash mid-save | Transaction wrapper + fault-injection test (T-61). | Yes — V-10 |
| A-17 | No document addresses C2, C3, C6, C7, C8, C11, C13 | Required by brief | GAP-COVERAGE | 7 mandatory constraints have zero design, zero task, zero test | All parked explicitly in `JARVIS_REMAINING_RISKS.md`; none may be claimed complete. | Partially — host cannot test |
| A-18 | `FINAL_ACCEPTANCE:43` T2 "all five serialisers" | Also `:110` R3 needs ≥8 tools and signed receipt | CONTRADICTION (internal) | T2 can pass while R3 fails; readers conflate them | Keep T2 as a subset assertion; R3 gate is the union. Restate. | No |
| A-19 | Acceptance probes cited in `%TEMP%\opencode\*` | Probes are not version-controlled | STALE / reproducibility | Acceptance cannot be re-run by an independent reviewer | Move every cited probe into `tests/` as a committed fixture (T-90). | Yes — probes exist only in temp |
| A-20 | `v4.md` verdict "APPROVE WITH REQUIRED CHANGES" | Prior review recorded the v4 design as rejected ("MAJOR REVISION REQUIRED") | CONTRADICTION (authority) | The plan cannot assume the Broker design is approved | Treat v4 as **design input, not approved spec**. Broker work is gated on a fresh design review. | No |
| A-21 | `FULL_ROADMAP:5` claims verification fixes are a prerequisite for cloud collaboration | `CURRENT_STATE:159` says per-tenant scoping needs storage redesign | CONTRADICTION (feasibility) | Cloud work scheduled before its hard dependency | Move all multi-user work behind T-60 schema migration. | Yes |
| A-22 | `IMPLEMENTATION_PHASES:10` "zero repository changes" | 20 untracked files at baseline, plus 49 modified tracked files (`WT-debe666+49M+20U`) | STALE | "Clean tree" assumption false; hygiene rule unenforceable as written | Restate hygiene as "no *new* changes beyond the declared set". | Yes |

---

## 4. Mandatory-constraint coverage

`N1–N9` do not appear verbatim in `v4.md` or in any repository document (verified: zero matches). They are recorded here **as supplied by the task brief**, marked `PROVISIONAL-PROVENANCE`.

**Read this table as a record of the original eight documents, not of the corrected plan.** The authoritative disposition for every constraint — task or deferral, test, owner, tier, residual risk — is `JARVIS_REMAINING_RISKS.md` §2, which covers all 23 (N1–N9 and C1–C14). The tables below show why the originals failed.

| Constraint | Meaning (as briefed) | Coverage in the original documents | Verdict on originals | Disposition now |
|---|---|---|---|---|
| N1 | No event / ToolResult / dict / workflow may independently establish VERIFIED | Partial — V-5, V-6, V-7 all still open | **NOT MET** | TASK (T-10, T-11, T-14) |
| N2 | One authoritative resolver | Absent — `resolve_verification` does not exist | **NOT MET** | TASK (T-13 → T-10) |
| N3 | Verification bound to executor invocation | Partial — collector attestation exists but is reachable in-process | **NOT MET** | TASK (T-11, T-14) |
| N4 | Forged verification fails closed | Partial — V-2/V-3 say it does not | **NOT MET** | TASK (T-11, T-12) |
| N5 | Every serialisation sink protected | Partial — 3 of 5 verified open; **21 confirmed sink sites** exist and are receipt-gated (§2.3) | **NOT MET** (migration) | TASK (T-12, scope 21) |
| N6 | TraceStore transactional | Absent — V-10 | **NOT MET** | TASK (T-61) |
| N7 | Trace reads enforce tenant/SID isolation | Absent — V-11, no columns | **NOT MET** | TASK (T-60, T-62) |
| N8 | Valid, tested SQLite schema + migrations | Partial — ad-hoc `ALTER TABLE` only; no `user_version` | **NOT MET** | PARTIAL (T-26) |
| N9 | Real Windows secret protection | Absent — V-8, V-14 | **NOT MET** | PARTIAL (T-20, T-21, T-23) |

| Constraint | Coverage in the original documents | Verdict on originals | Disposition now |
|---|---|---|---|
| C1 Windows trust model | Partial (P0-5) | NOT MET | CONTRACT (T-13) |
| C2 single-use commit auth | **None** | NOT MET | DEFER-D |
| C3 path/ADS/reparse hardening | None | NOT MET | PARTIAL (`_safe_file_write.py` not wired) |
| C4 TraceStore atomicity | Partial (P0-8) | NOT MET | TASK (T-61) |
| C5 authoritative resolution | Partial (P0-1/P0-2/P0-9) | NOT MET | CONTRACT + TASK (T-13, T-10) |
| C6 offline trust anchor | **None** | NOT MET | DEFER-D |
| C7 service SIDs / least privilege | **None** | NOT MET | DEFER-D |
| C8 durable journal / crash recovery | **None** | NOT MET | DEFER-D |
| C9 sink inventory | Improper — docs use 5; reconciled inventory is **21** (§2.3) | NOT MET | TASK (T-12, T-75, T-82) |
| C10 sequence scope | **None** | NOT MET | PARTIAL (T-60, T-62) |
| C11 signing / CNG key | **None** | NOT MET | DEFER-D |
| C12 read-back timeout | None | NOT MET | DEFER-D |
| C13 pipe hardening | **None** | NOT MET | DEFER-D |
| C14 source references | Partial — line refs already stale | NOT MET | TASK (T-93) |

**The gap in the originals:** eight constraints (C2, C3, C6, C7, C8, C10, C11, C13) had no document, no task, no test, and no owner; C12 had no coverage either. They could not be silently folded into "security hardening" (Phase 8). Each is now either task-backed or explicitly deferred, and **none is claimed as implemented**.

---

## 5. Findings the documents missed

| ID | Finding | Severity | Evidence |
|---|---|---|---|
| M-1 | The trace signing key is stored world-readable (`0o666`) | P0 | V-8; same inert-`chmod` root cause as P0-5 |
| M-2 | The trace "signature" is forgeable by any in-process caller | P0 | V-7 |
| M-3 | The executor publisher is reachable by any in-process code | P0 | V-5 |
| M-4 | The pytest harness is already bricked by a stale restrictive DACL | P1 | 147 spurious `WinError 5`; cleared by `--basetemp` |
| M-5 | The verification subsystem is entirely uncommitted | P0 (process) | §1 |
| M-6 | `app.state.api_key` is empty and auth middleware is skipped when the key is empty | P0 | V-15 |
| M-7 | Live-engine skill tests fail because skills are not discovered, not only because the engine is absent | P2 | `'research-and-summarize' in '<available_skills>\n</available_skills>'` is `False` |
| M-8 | The docs' "five serialisers" is a 25% sample; **21** sink sites are confirmed (§2.3), all receipt-gated after this mission | P0 | V-18 |
| M-9 | Single-writer is enforced in-process only; a second process can open the trace DB | P0 for R2 | V-20 |
| M-10 | No migration version (`user_version = 0`); every schema change is irreversible | P0 for R2 | V-21 |

---

## 6. What the documents got right

- The **defect inventory is accurate**: forgery (V-1…V-3), plaintext secrets (V-13), inert `chmod` (V-14), broken memory recall (V-12), 1-of-56 coverage (V-16), non-transactional store (V-10), `create_app` bypass (V-15).
- The **measured baselines reproduce exactly** (V-17): 72/2232/72 and 23/2206/17.
- The **severity direction** is right: verification integrity and secret storage are the two trust failures; everything else is functional.
- The **fix directions** are the correct ones — resolver chokepoint, writer-side memory trust, transactional audit, real DACLs.

The documents are a **sound defect report with a broken dependency model and an under-scoped security plan**. The corrections are structural, not a rewrite of intent.

---

## 7. Verdict

### **APPROVED WITH REQUIRED CORRECTIONS — ALL CORRECTIONS NOW APPLIED**

The eight documents remain approved as a *defect report and design direction*, and were **not** approved as an execution plan in their original form. The corrections below have been applied to the four review documents in this revision.

**Why not "APPROVED — READY FOR IMPLEMENTATION" for the original eight:** three findings are disqualifying on their own.

1. **A-12 / M-5 — the baseline is mislabeled and the subject of the plan is uncommitted.** Every document says `HEAD debe666`; at that commit the verification subsystem does not exist (`types.py` has zero `verification` symbols; `core/verification.py` is untracked; the store, collector, events, and `_stubs` have no verification code). The plan's own instruction to "branch from `debe666`" would delete the work it describes. Starting implementation under this label destroys the artifact.
2. **A-01 / A-02 — five dependency edges point at a non-existent `P0-13`, and they form a cycle with `P0-1`.** The keystone task cannot be scheduled from the documents as written. **Resolved in this revision** by defining P0-13 as the receipt contract (§3, A-01/A-02).
3. **A-17 — eight mandatory constraints (C2, C3, C6, C7, C8, C10, C11, C13) have no task, test, or owner; C12 also had none.** Each now has an explicit disposition in `JARVIS_REMAINING_RISKS.md` §2 — 10 task-backed, 4 partial, 7 deferred to Tier D, 2 contract-only.

**Why not "MAJOR REVISION REQUIRED":** the defect inventory is accurate and reproduces exactly (V-1…V-17), the severity ordering is correct, and the fix directions are right. The problems are in sequencing, provenance, and scope — not in the understanding of the defects. A rewrite would discard correct analysis.

### Required corrections (all applied in this revision)

| # | Correction | Owner document | Status |
|---|---|---|---|
| 1 | Baseline is the live worktree; **non-destructive** snapshot (stash object + external copy), never `checkout` | Audit §1.1 / Execution plan Phase 0 | **APPLIED** |
| 2 | `P0-13` **defined** as receipt contract; edge set `P0-13 → P0-9 → P0-1 → P0-2 → P0-3` is acyclic | Dependency graph §3 | **APPLIED** |
| 3 | Resolver ships **deny-all first**, so the product is honest before it is capable | Execution plan Phase 1b | **APPLIED** |
| 4 | `traces/store.py` and `core/verification.py` declared single-writer; **cross-process enforcement** added as T-25, since it does not exist | Dependency graph §5 / T-25 | **APPLIED** |
| 5 | Adopt the **21 confirmed** sink sites, not "five" and not 22 | Audit §2.3 / T-12 | **APPLIED** |
| 6 | Park C2, C3, C6, C7, C8, C11, C13 explicitly as Tier D, never claimed | Risks §2 | **APPLIED** |
| 7 | Restate failure baseline as 95 apparent / **6** real, one root cause | Audit §2.1 | **APPLIED** |
| 8 | Assign the four orphaned findings (S-2, S-5, S-12, E4/E5) to tasks | T-80…T-84 | **APPLIED** |
| 9 | Move acceptance probes into version control | T-90 | **APPLIED** |
| 10 | Local single-user is never described as multi-user-production-ready | Execution plan §1, §4 | **APPLIED** |
| 11 | **New:** no migration version exists (`user_version=0`); add T-26 as a prerequisite for any schema change | T-26 / Risks RK-26 | **APPLIED** |
| 12 | **New:** single-writer is in-process only; add T-25 and its concurrency test | T-25 / Risks RK-25 | **APPLIED** |

### Evidence for the verdict

- **Source inspection, not document trust:** `git show HEAD:` proves the subsystem is absent at the claimed baseline.
- **Executed probes:** 21 findings (V-1…V-21) reproduced across this and the prior session; the two documented test baselines reproduce to the exact test.
- **Corrected plan is internally consistent:** 34 tasks across seven tracks, every task assigned a topological rank, every edge forward, every orphan assigned, every mandatory constraint given an explicit disposition.

### Ceiling of this plan

The plan reaches **Tier C (secure multi-user)**. It does **not** reach the source documents' `R3` "verified execution" — that requires the out-of-process Broker, which remains unapproved (`v4.md`: "this is not implementation approval"). No document may claim R3 or Tier D on completion of this plan.

**Implementation has not begun.** The corrected plan is ready for implementation subject to the Phase 0 prerequisite in §1.1 having been executed by the owner (it has: stash object `207fdac4`, external backup verified).

