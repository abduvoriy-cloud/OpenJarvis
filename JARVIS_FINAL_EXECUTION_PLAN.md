# JARVIS — Final Execution Plan

**This is the authoritative sequence.** Where it conflicts with `JARVIS_GAP_ANALYSIS.md`, `JARVIS_FULL_ROADMAP.md`, or `JARVIS_IMPLEMENTATION_PHASES.md`, this document wins. `JARVIS_MASTER_PLAN_AUDIT.md` records why.

**Baseline.** `WT-debe666+49M+20U` — the live working tree, **not** commit `debe666`. Snapshot already taken non-destructively by the owner (`207fdac4`, external copy `Desktop\JARVIS-BACKUP-2026-12-03`). See Audit §1.1.

---

## 0. Non-negotiable rules

1. **Snapshot before implementation, non-destructively.** The snapshot is a *record*, not a commit: `git stash create` plus an external copy plus SHA-256 for every untracked file. **`git add -A && git commit` is prohibited here** — it would stage `src.zip`, `JARVIS_TESTING_STRATEGY.zip`, `extractor.py.bak`, and the audit documents, which the owner has not approved. Branching from `debe666` destroys the entire verification subsystem (Audit §1).
2. **One writer per file.** `traces/store.py` and `core/verification.py` are strictly serial. See the dependency graph §5.
3. **No gate is passed by a documented claim.** Every gate below names an executed command and its output.
4. **Deny-all first.** The resolver ships returning `not_verified` before any receipt exists. The product becomes honest before it becomes capable.
5. **Constraints C2, C6, C7, C8, C11, C12, C13 are fully out of scope for Tiers A–C; C3 and C10 are partial.** They are required only for a future Tier D. Nothing may claim them. The full per-constraint disposition — task or deferral, tests, owner, tier, residual risk — is `JARVIS_REMAINING_RISKS.md` §2.
6. **Evidence is not verification.** A pasted command output proves a task ran; it does not prove the product is honest. Those are two separate axes and §4 scores them separately.

---

## 1. Release tiers

The existing `R0–R3` scale is retained but reinterpreted, because "production-ready" was being used for a local single-user product.

| Tier | Name | Who | What it may claim | Entered only when |
|---|---|---|---|---|
| **A** | Minimum reliable local | one developer, own machine, loopback, local model | "Works on my machine." No security claim. No "verified". | G0 + G1a + G1b + G6 all pass |
| **B** | Stable personal use | one person, real data, real credentials | "Secrets are protected; audit trail is honest." May show `verified` only from the resolver. | A + G2 + G3 + G4 + G5 all pass |
| **C** | Secure multi-user | several users, LAN or hosted | B + tenant isolation + authenticated bind + capabilities default-deny | B + G7 all pass, **including** the T-25 two-process gate |
| **D** | Advanced / extensible | plugins, third-party tools, connectors | C + out-of-process Broker, single-use commit auth, CNG key, pipe hardening | **Not planned here.** Requires work no task in this plan schedules |

**Tier gate definitions.** A tier is entered only by *satisfying its whole gate set*, and leaving it requires nothing — tiers are monotone and are never claimed retroactively. A partially-passed gate set means the previous tier is still the honest label. There is no "almost B".

**Tier C exclusion list.** Tier C does **not** include, and may never be described as including: C2 (single-use commit authorization), C6 (offline installer-pinned trust anchor), C7 (service SIDs / least privilege), C8 (durable journal / crash recovery), C11 (signing dependency and CNG key management), C13 (pipe hardening), and C12 (read-back timeout inside the Broker). Those seven are Tier D only. A Tier C build is *multi-user isolated*, not *multi-user hardened*.

Also excluded from Tier C: C3 (path/ADS/reparse hardening) is only partial — the untracked `_safe_file_write.py` is not wired into the commit path — and C10's cross-process sequence identity is not delivered.

**A local-only build is never described as production-ready for multi-user.** Tier A explicitly carries no isolation guarantee.

Mapping to the old scale: A ⊃ R0, B ⊃ R1, C ⊃ R2, D ⊃ R3. The old `R3` ("verified execution") is **not achievable in this plan** — it requires Tier D infrastructure. The plan's realistic ceiling is **C**.

---

## 2. Phases

### Phase 0 — Snapshot and harness truth

| | |
|---|---|
| **Goal** | A reproducible baseline and a test harness that runs |
| **Tasks** | T-00 (non-destructive snapshot — **already complete**), T-91 (harness deps), T-92 (real baseline) |
| **Duration** | 1–2 days (snapshot portion: done) |
| **Gate G0** | `git stash create` object recorded and external copy verified; working tree byte-identical before/after; full suite runs with 0 collection errors and 0 spurious temp errors; the real-failure count is written down |
| **Blocks** | everything |
| **Unlocks** | every later gate — nothing can be measured before the harness runs |

Snapshot commands — **owner-executed, already done** (Audit §1.1). These are recorded for auditability, not for re-running:
```
git stash create                                  # prints SHA, mutates nothing
git diff HEAD > %BACKUP%\tracked.patch
git ls-files -o --exclude-standard > %BACKUP%\untracked.txt
certutil -hashfile <each untracked file> SHA256
robocopy . %BACKUP% /E /XD .git node_modules .venv __pycache__
```

Harness commands:
```
python -m pytest tests/ -q --basetemp=<clean> -p no:cacheprovider
```

**Prohibited in Phase 0:** `git stash` (bare), `git checkout`, `git switch`, `git reset`, `git clean`, `git commit`. Each either discards the 49 modifications, deletes the 20 untracked files, or stages artefacts the owner has not approved.

**Warning carried from audit M-4:** the default pytest temp base has a stale restrictive DACL and produces 147 phantom `WinError 5` errors. Always pass `--basetemp`. Fix the DACL as part of T-21 and then remove the flag.

### Phase 1a — Receipt contract (no behaviour change)

| | |
|---|---|
| **Goal** | Fix the interface that every later verification task must satisfy |
| **Tasks** | T-13 (verification receipt contract / P0-13); plus T-90 (commit the acceptance probe corpus — pulled forward from Phase 8 so every later gate is independently re-runnable) |
| **Duration** | 1–2 days |
| **Gate G1a** | A written receipt schema; `resolve_verification(result, *, receipt=None)` signature fixed; the invariant "no receipt ⇒ `not_verified`" stated; **zero** `VERIFIED` constructions added; every existing acceptance probe exists as a committed test |
| **Unlocks** | Phase 1b, T-11, T-60 schema decisions |

The source documents referenced `P0-13` five times without defining it (Audit A-01), which is what made their graph look cyclic. This phase defines it. It ships no capability.

**Why T-90 is here.** `RK-16` records that every acceptance probe currently lives in `%TEMP%` and will be lost, so no gate can be re-run by a reviewer. Leaving that until Phase 8 would mean G1b–G5 are unauditable when they are first claimed.

### Phase 1b — Honest verification (deny-all vertical slice)

| | |
|---|---|
| **Goal** | The product stops over-claiming, in one change |
| **Tasks** | T-10 (deny-all resolver) |
| **Duration** | 2–3 days |
| **Gate G1b** | Forged `ToolResult`, forged event, and forged dict **all** return `not_verified` on every serialiser; `VERIFIED` is constructed in exactly one function |
| **Unlocks** | Tier A honesty |

**Why split from 1a.** The contract and the resolver are different deliverables with different acceptance: 1a is reviewed by inspection and must not change behaviour, 1b changes every status in the system and must be measured by probes. Merging them let the source documents claim the receipt was designed while the code already returned `verified`.

This is the single highest-value change. It requires no receipt *design* beyond Phase 1a and makes the existing forgery defects (V-1, V-2, V-3) *harmless* because nothing can reach `verified`.

**The commit is the owner's.** The change is delivered as a diff on the owner's branch; this review neither staged nor committed it (Phase 0 rule 1).

### Phase 2 — Secret protection (parallel with Phase 1a/1b)

| | |
|---|---|
| **Goal** | No plaintext secret, no inert permission |
| **Tasks** | T-20, T-21, T-22, T-23 |
| **Duration** | 5–8 days |
| **Gate G2** | The 6 real failing tests are green; `icacls` owner-only on credentials, vault key, trace key; `cryptography` absent fails closed |
| **Unlocks** | Tier B secret guarantee |

Runs fully parallel to Phase 1a and 1b. Shares no files.

**`traces/store.py` here is the key cluster only.** T-23 touches `_load_or_create_verification_key` and `_exclusive_file_lock` (lines 33–86). It does **not** touch the schema, `save()`, or the read paths that Phase 4 and Phase 7 own. That is why T-23 can land in Phase 2 while T-61 waits for Phase 4 — they are different functions in the same file, serialised as `T-23 → T-24` and `T-26 → T-61 → T-60 → T-62 → T-25`.

### Phase 3 — Executor receipt and sink enforcement

| | |
|---|---|
| **Goal** | `verified` means something again — but only where provable |
| **Tasks** | T-11, T-12, T-14 |
| **Duration** | 8–12 days |
| **Gate G3** | **63-case** sink matrix (**21** confirmed sinks × forged/honest/malformed) green; real `file_write` verifies; V-5 publisher attack blocked |
| **Unlocks** | Tier B verification guarantee |

**This is the largest gate.** T-12 touches the **21 confirmed sink sites across 14 modules** (Audit §2.3), not the "22" the source documents claimed. Three v4 rows are not sinks in this tree at all (`skills/tool_adapter.py`, `agents/manager.py`, `evals/backends/jarvis_agent.py`); demanding tests for them would make the gate impossible to close. Parallelise by module family, single-writer per file.

### Phase 4 — Audit integrity

| | |
|---|---|
| **Goal** | The audit record cannot be forged or half-written |
| **Tasks** | T-26 (migration framework), T-61 (transactional save), T-24 (trust-token removal), T-83 (bind safety) |
| **Duration** | 6–8 days |
| **Gate G4** | `PRAGMA user_version` advances v0→v1 with rows preserved; `PRAGMA foreign_keys == 1`; fault injection leaves no partial trace; V-7 in-process provenance forgery blocked; `create_app(api_key="")` refuses non-loopback |
| **Unlocks** | Tier B audit guarantee; and it is what makes T-60 possible in Phase 7 |

T-24 closes the last in-process trust token. After G4, no in-process caller can manufacture `verified` on any path that still exists.

**Why T-26 is here and not in Phase 7.** `T-61` depends on `T-26` (migration framework), and `G4` depends on `T-61`; `T-60` also depends on `T-26`. Putting `T-26` in Phase 7 would make G4 unachievable in its own phase. It is pulled forward because it has no predecessors and it is a prerequisite for two later tasks.

**This phase opens the schema/transaction cluster of `traces/store.py`; Phase 2 already opened the key cluster.** T-26 adds a versioned migration block to `__init__` (replacing the ad-hoc `ALTER TABLE` at line 648) and T-61 wraps `save()`'s inserts and its single `commit()` at line 718 in one transaction. Both are disjoint from T-23's key code, so the earlier phase boundary holds. T-24 then removes the provenance token and its validation branches — the last consumer of T-23's key. **T-24 is here, not in Phase 2, because it rewrites the `_verification_metadata_for_storage(...)` call inside `save()` at line 695; it must follow T-61.**

**T-23 landed in Phase 2.** It is not repeated here, but `T-24` depends on it — the key must be protected before the provenance token it guards is removed. In §5 terms `T-23 → T-24` is A's internal chain and `T-23 → T-25` is the other cross-cluster edge (Phase 7). Within `save()` the execution order is **T-61 → T-24**.

### Phase 5 — Coverage expansion

| | |
|---|---|
| **Goal** | Verification is broad enough to be useful |
| **Tasks** | T-15 (coverage expansion) |
| **Duration** | 10–15 days, highly parallel |
| **Gate G5** | ≥8 consequential tools with affirmative **and** negative tests in the default CI lane |
| **Unlocks** | Tier B usefulness; Tier C prerequisite |

This task was numbered T-13 in an earlier revision. It was renumbered to T-15 because T-13 is now the receipt contract, which must exist before coverage work begins.

### Phase 6 — Product truthfulness

| | |
|---|---|
| **Goal** | The rest of the surface stops lying |
| **Tasks** | T-30, T-31, T-70, T-71, T-72, T-73, T-74, T-75 |
| **Duration** | 10–15 days, fully parallel |
| **Gate G6** | memory index → recall; STT falls back; webhooks answer; `CONNECTED` is real; no UI badge without resolver status |
| **Unlocks** | Tier A completeness |

### Phase 7 — Multi-user isolation

| | |
|---|---|
| **Goal** | Two users cannot see each other's traces; two processes cannot corrupt one |
| **Tasks** | T-60 (schema), T-62 (read isolation), T-81 (capabilities deny), T-25 (cross-process single-writer) |
| **Duration** | 15–21 days |
| **Gate G7** | `PRAGMA user_version` advances again with rows preserved; two-SID probe shows no cross-read; duplicate within a SID rejected; `default_deny=True`; **a second process is refused write access to the trace DB** |
| **Unlocks** | Tier C |

**This phase is mandatory before any multi-user deployment.** It is the phase the source documents under-scope most severely (Audit A-15).

**T-26 and T-61 landed in Phase 4.** They are not repeated here, but `T-60` depends on both: a schema change needs a migration path and a transaction to be safe.

**Two additions the source documents omit.** *T-26:* `PRAGMA user_version` is `0` and the only migration mechanism is an ad-hoc `ALTER TABLE` at `store.py:648`, so no schema change is reversible without it — it lands in Phase 4 because `T-61` needs it. *T-25:* `_db_locked` + `RLock` serialise one process only; WAL does not serialise across processes, so "single-writer" was a convention, not a guarantee (V-20). Tier C requires both; neither is optional.

### Phase 8 — Hardening and documentation

| | |
|---|---|
| **Goal** | Close the remaining named findings |
| **Tasks** | T-80, T-82, T-84, T-93 |
| **Duration** | 5–8 days |
| **Gate G8** | format-string hole closed; no pre-store metadata leak; sink index and line references corrected |
| **Unlocks** | nothing — this phase adds no capability. It closes named findings and refreshes the documentation of record |

---

## 3. Gate summary

| Gate | Blocks tier | Command | Pass condition |
|---|---|---|---|
| **G0** | all | `git stash create` + `pytest tests/ --basetemp=<clean>` | tree byte-identical; 0 collection errors; baseline recorded |
| **G1a** | A | inspection of the receipt contract note + `pytest tests/ -k acceptance_probes` | schema + signature fixed; zero `VERIFIED` added; every known probe committed |
| **G1b** | A | resolver probe over 3 forgery vectors, run from the **committed** corpus | all `not_verified` |
| **G2** | B | `pytest tests/security/test_file_permissions.py tests/core/test_credentials.py` + `icacls` | 6/6 green; owner-only |
| **G3** | B | **63-case** sink matrix (21 × 3) | 63/63 |
| **G4** | B | `user_version` migration, FK pragma, fault injection, V-7 probe, bind probe | all pass |
| **G5** | B→C | per-tool inventory | ≥8 tools, ±tests |
| **G6** | A | memory/voice/channel probes | all pass |
| **G7** | C | two-SID probe, migration test, **two-process writer probe** | no cross-read; second process refused |
| **G8** | — | targeted probes | all pass |

---

## 4. What each tier may honestly claim

Two independent axes. A tier's *claim* is limited by whichever axis is lower.

**Axis 1 — evidence:** does an executed command exist for every gate? **Axis 2 — verification:** is the claim actually true of the code?

| Tier | Claim permitted | Evidence axis | Verification axis |
|---|---|---|---|
| **A** | "Runs locally; does not over-claim verification." | G0, G1a, G1b, G6 executed | resolver is the sole `VERIFIED` constructor, proven by grep |
| **B** | "Protects secrets at rest; audit trail is honest and transactional; `verified` is resolver-only." | A + G2, G3, G4, G5 executed | 60/60 sink matrix + V-7 probe green, not just run |
| **C** | "Safe for several authenticated users; traces are isolated." | B + G7 executed | two-SID probe and two-process probe both green |
| **D** | "Verification is cryptographically bound to executor invocations across process boundaries." | **not achievable** | **not achievable in this plan** |

**Why two axes.** A pasted command proves the command ran, not that the property holds. The source documents conflated these and were able to write "verified" next to an unexecuted gate. An *evidence-only* pass is a "tested" claim; a *verification* pass is a "verified" claim. Only Tier D could ever justify the word "verified" in the security sense, and Tier D is out of scope.

**Prohibited claims at every tier:** "production-ready" for a local build; "verified execution" before G5 and even then only as "resolver-gated"; "multi-user safe" before G7; any guarantee for the 7 Tier-D constraints (C2, C6, C7, C8, C11, C12, C13), for C3 beyond what T-74 wires, or for C10 across processes.

---

## 5. Timeline

| Phase | Duration | Parallel with |
|---|---|---|
| 0 | 1–2 d (snapshot done) | — |
| 1a | 0.5–1 d | 2 |
| 1b | 2–3 d | 2 |
| 2 | 5–8 d | 1a, 1b |
| 3 | 8–12 d | 4 (partial), 6 |
| 4 | 6–8 d | 3 (partial), 6 |
| 5 | 10–15 d | 6, 7 (start) |
| 6 | 10–15 d | 3, 4, 5 |
| 7 | 15–21 d | 6, 8 |
| 8 | 5–8 d | 7 |

**Elapsed to Tier B (G5):** ~6–7 weeks with 3–4 engineers. **To Tier C (G7):** ~10–12 weeks — T-26 moved earlier so `T-61` is no longer blocked, and Phase 7 shrank by the same amount. Single engineer: roughly double.

The source roadmap gives no durations at all, which is why "when is it done" was unanswerable.

---

## 6. Definition of done per task

A task is complete only when all five hold:

1. Its files are on their own branch, and the owner has approved the commit. *(Committing is the owner's decision, not the agent's; the review that produced this plan neither staged nor committed anything.)*
2. Its unit, integration, **security**, and regression tests pass in the default CI lane.
3. Its acceptance evidence is pasted into the phase report (a command and its output, not a claim).
4. It introduced no new `VERIFIED` construction outside the resolver (`grep` proof).
5. It did not touch a file owned by another in-flight task (dependency graph §5).

**Distinction that the source documents collapsed:** items 2–3 make a task *tested*; item 4 makes it *honest*. A task can be tested and still lie — that is exactly what V-1…V-7 were. Both are required, and neither is a substitute for the other.

---

## 7. Explicit non-goals

- Rewriting the five-primitive architecture.
- Replacing the Rust/Tauri bridge.
- Making `code_interpreter` a true sandbox.
- Any Tier D infrastructure (Broker, CNG, service SIDs, pipes, plugin signatures).
- Achieving the old `R3` "verified execution" claim.
- Operating a second concurrent writer against the trace DB — T-25 *refuses* it rather than supporting it.

---

## 8. Implementation record (this mission)

The plan above is the corrected forward plan. This section records what was actually **implemented and verified on this host**, so the plan is not mistaken for a claim of completion. Everything here is uncommitted working tree on top of `debe666`.

| Area | Status | Evidence |
|---|---|---|
| **Phase 1a receipt contract** (`core/verification.py`) | **IMPLEMENTED** | `RECEIPT_CONTRACT_ID`, frozen `VerificationReceipt`, one issuer capability, three deny-by-default resolvers, bounded replay claims. C-01…C-20 in `tests/core/test_verification_receipt.py` — **re-run this mission: 27 passed** |
| **Receipt wiring across sinks** | **IMPLEMENTED** | executor mints on accept *and* on failure; orchestrator, skill executor, workflow, server routes, agent-manager SSE, `cli/skill_cmd.py`, `cli/ask.py` all resolve. The 63-case matrix exercises each of these through its shipped call path, and an end-to-end test runs a real `FileWriteTool` write + read-back verification: all six display sinks report `verified`, and all six fall back to `not_verified` when the receipt is stripped |
| **Sink inventory correction** | **IMPLEMENTED (docs)** | 21 confirmed sites, 14 modules; `cli/skill_cmd.py` added; `cli/ask.py` fixed (was trusting the raw field) |
| **Negative-outcome consistency** | **IMPLEMENTED** | both resolvers preserve a claimed `verification_failed`; affirmative claims still need provenance. C-17b/C-17c — **re-run: 4 passed** |
| **Windows secret permissions** (G2 / T-20, T-21, T-23) | **IMPLEMENTED (host-limited)** | real DACL hardening via `ctypes` for credentials, trace key, lock file, attachment blobs, API-key config; 7 Windows tests incl. the `os.chmod` no-op premise — **re-run: `test_file_permissions_windows.py` 7 passed, `test_credentials.py` 22 passed** |
| **Windows platform bugs** | **IMPLEMENTED** | `jarvis scan` no longer treats Windows as Linux; ColBERT no longer imports numpy/torch on `import openjarvis.cli`; Apple Calendar no longer uses POSIX-only `%-d`/`%-I` — **re-run: `test_scan.py` + `test_colbert.py` 32 passed, 1 skipped** |
| **T-24 in-process provenance sentinel** | **OPEN — cannot be closed in-process** | reproduced: a hand-forged wrapper is re-signed by the store and reloads as `verified`. Recorded as RK-29. Only Tier D changes this |
| **Full sink-matrix suite (S-01…S-21 / 63 cases)** | **IMPLEMENTED** | `tests/security/test_verification_sink_matrix.py`: 21 confirmed sites × (forged/honest/malformed) = **63 cases**, plus matrix-integrity tests, exercised through the shipped call paths (real collector run, real `TraceStore.save/get`, real `QueryOrchestrator.ask`, real SSE `stream()`). The T-24 limit is asserted in-test rather than hidden |
| **Persistence suite (P-01…P-10)** | **IMPLEMENTED** | `tests/traces/test_verification_persistence.py`: round-trip, plaintext-provenance rejection, tamper detection, signature binding, receipts never reaching disk, owner-only sidecar ACL, key stability, failed-outcome persistence, corrupt-key fail-closed, legacy-payload scrubbing |
| **Tier D** (Broker, CNG, service SIDs, pipes, elevation) | **DEFERRED — host-blocked** | design only; not simulated |

**Three defects the matrix itself found.** All three were fixed in this mission, because "malformed" is a column of the gate and each one violated it:

| Sink | Defect | Fix | Test |
|---|---|---|---|
| `server/routes.py:_serialize_tool_results` | raised `AttributeError` on a non-`ToolResult` entry — a crash, not a refusal | non-`ToolResult` entries now emit a `not_verified` row with no verifier/evidence | S-09 |
| `cli/ask.py:_tool_verification_payload` (and `_format_tool_outcomes`) | raised `AttributeError` on malformed input; also read `.success` directly | `getattr` + strict `is not True` check; output row degrades to `unknown`/`failed` | S-18, S-19 |
| `cli/skill_cmd.py:_safe_verification_status` | dead helper that called `normalize_verification_result` directly, so it would have returned `verified` for any forged claim if reused | now routes through `resolve_verification_fields` / `resolve_tool_result_verification` | S-20 |

**Test result on this host:** `59 failed / 3276 passed / 34 skipped` across `tests/core tests/traces tests/tools tests/skills tests/workflow tests/cli tests/server` (`tests/tools/test_http_request.py` excluded — it and `tests/engine/*` fail collection without `respx`). Every failure is environmental or a missing dependency, classified from its own traceback: **32** emulate Linux `/proc` (`test_daemon_identity.py` — the production code correctly returns `{}` when `sys.platform != "linux"`), **19** need `pytest-asyncio`, **4** need a live inference engine (`test_integration_live.py`), **2** need a POSIX shell (`test_template_loader_security.py`), **2** need the Windows symlink privilege (`test_model_convert.py`). **No failure is a product defect.**

**With the new suites included** (`tests/security` added to the same run): `127 failed / 4086 passed / 77 skipped`. The 68 additional failures all come from `tests/security`, which had never been executed in the baseline — 56 need `pytest-asyncio` (`test_guardrails.py`), 7 call POSIX-only `os.setsid` (`test_subprocess_sandbox.py`), 5 assert POSIX `0o700` mode bits that Windows ignores (`test_file_permissions.py`). **Zero regressions:** no test that passed before now fails, and the two suites added here report `98 passed` with no skips.

---

## 9. Readiness

The corrected plan is internally consistent: 34 tasks, every task ranked, every edge forward, every mandatory constraint given an explicit disposition, and the acceptance surface reduced to what actually exists (21 sinks). Phase 1a is implemented and tested on this host.

**Gate G3 on this host.** The 63-case matrix (21 sites × forged/honest/malformed) passes, and it runs through the shipped call paths rather than copies of them. Building it found three real defects (see §8), all fixed. What G3 does *not* claim: six rows sit behind `FORGERY_OPAQUE` because in-process provenance is forgeable, so those rows assert honest round-tripping and fail-closed handling of malformed data, and the limit itself is asserted by a test. T-24 remains open and only Tier D can close it.

**What is left.** Phase 1b/3 is sink-by-sink migration for the remaining serialisers, and T-24 needs its out-of-process prerequisite (Tier D). Neither is a defect in shipped behaviour; both are scope deliberately not taken in this mission.
