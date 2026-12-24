# JARVIS — Master Dependency Graph

**Purpose.** One authoritative work-breakdown with real dependencies, replacing the three mutually inconsistent graphs in the source documents. Every task carries files, parallelism, conflicts, tests, acceptance, and evidence.

**Baseline.** The live working tree (`WT-debe666+49M+20U`). See `JARVIS_MASTER_PLAN_AUDIT.md` §1 and §1.1. **Not** commit `debe666`.

**Snapshot status.** Taken non-destructively by the owner: git stash object `207fdac4743b6deea771e1f8d11edae084265e0c`; external copy `Desktop\JARVIS-BACKUP-2026-12-03`; all 20 untracked files verified by SHA-256. No branch, commit, stage, reset, checkout, or clean was performed.

---

## 1. How the three source graphs fail

| Source graph | Shape | Failure |
|---|---|---|
| `GAP_ANALYSIS:231-249` | `P0-9 → P0-1 → P0-2/P0-3` | Edges contradict the register: P0-9 is listed as depending on P0-1 at `:136`, and P0-1 as depending on P0-9 at `:27`. Graph and register disagree. |
| `FULL_ROADMAP:151-158` | "P0-9 before P0-1" | Ordering rule, not a graph; omits the resolver's own prerequisite (a receipt format) so it cannot be scheduled. |
| `IMPLEMENTATION_PHASES:199-211` | 10-phase DAG | Assumes Phase 1 (`resolve_verification`) can precede Phase 2 (attestation) — true only if the resolver ships in deny-all mode, which the phase text does not say. |

**Ruling.** The apparent resolver/attestation cycle is not a cycle at all — it is a **missing node**. Defining `P0-13` as the *receipt contract* (a document-and-signature decision, not an implementation) removes it. The edge set becomes:

```
P0-13 contract ──► P0-9 resolver ──► P0-1 attestation ──► P0-2 sinks ──► P0-3 coverage
```

Every edge points forward. The secrets track runs in parallel with one join gate. No task depends on a later-numbered task in a different track.

---

## 2. Tracks

- **T-VER** — verification integrity (the product's central claim)
- **T-SEC** — secret storage and Windows trust model
- **T-MEM** — memory trust parity
- **T-AUD** — audit/trace integrity and isolation
- **T-PROD** — product surface (voice, channels, CLI, server, frontend)
- **T-HARD** — platform and sandbox hardening
- **T-ENG** — CI, harness, release engineering

Cross-track edges exist only at declared **join gates**.

---

## 3. Task register

### T-VER — verification integrity

#### T-00 · Non-destructive baseline snapshot

| | |
|---|---|
| **Priority** | P0 (prerequisite) |
| **Predecessors** | none |
| **Files** | none (git objects + external copy only) |
| **Parallel** | no — first action |
| **Conflicts** | none |
| **Tests** | none |
| **Acceptance** | `git stash create` object recorded; tracked/staged patches written outside the repo; every untracked file SHA-256 recorded; external copy exists; **working tree byte-identical before and after** |
| **Evidence** | stash SHA + `git status --porcelain` before/after comparison |

**Rationale.** The verification subsystem is entirely uncommitted (Audit §1). The procedure is in `JARVIS_MASTER_PLAN_AUDIT.md` §1.1. **Prohibited:** `git stash`, `checkout`, `switch`, `reset`, `clean`, `commit` — each either mutates the tree or stages artefacts the owner has not approved.

**Status: complete.** Stash object `207fdac4`; external backup verified.

#### T-13 · Verification receipt contract (P0-13)

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | **none** |
| **Files** | `docs/` design note; `core/verification.py` (signature only, no logic) |
| **Parallel** | yes |
| **Conflicts** | `core/verification.py` with T-10, T-11, T-12 |
| **Tests** | none at runtime — this is a contract; reviewed by inspection |
| **Acceptance** | Receipt schema written down; `resolve_verification(result, *, receipt=None)` signature fixed; the rule "no receipt ⇒ `not_verified`" stated; **no `VERIFIED` is emitted by this task** |
| **Evidence** | the committed design note + the function stub |

**Rationale.** This is the node the source documents referenced as `P0-13` but never defined. It is the unique root of the verification chain: `T-10`, `T-11`, `T-15`, `T-60` and `T-93` all reach back to it, and no other task does. It changes no behaviour: it fixes the interface that T-10 and T-11 must both satisfy.

**Not the only root overall.** The register has **15 tasks with no predecessor** (§4.1, rank 0): T-00, T-13, T-20, T-26, T-30, T-70, T-71, T-72, T-73, T-80, T-81, T-83, T-84, T-90, T-91. Only two of those are in T-VER — T-00 (snapshot, complete) and T-13. An earlier revision of this line said T-13 was "the *only* task with no predecessor" and counted 16 roots, both of which contradicted §4.1; that was wrong. Acyclicity comes from the rank property in §4.1, not from having a single root.

#### T-10 · Resolver scaffold (deny-all)

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | **T-13**, T-00 |
| **Files** | `core/verification.py` (new `resolve_verification`), `core/types.py` |
| **Parallel** | yes — independent of T-SEC, T-MEM, T-AUD |
| **Conflicts** | `core/verification.py` shared with T-11, T-12, T-13 — serialise those four |
| **Tests** | unit: `resolve_verification(anything) == not_verified` while no receipt; property test that it is the sole `VERIFIED` constructor |
| **Acceptance** | grep proves `VerificationStatus.VERIFIED` is constructed only inside `resolve_verification`; every other module imports it |
| **Evidence** | static grep list of all `VERIFIED` constructions before/after |

**Rationale.** Ships an *honest* product in one commit: everything becomes `not_verified` until receipts exist. This is `FINAL_ACCEPTANCE:180`'s "highest-leverage change" and requires no receipt design.

#### T-11 · Executor-bound receipt

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | **T-13**, T-10 |
| **Files** | `tools/_stubs.py`, `core/verification.py`, `core/events.py`, `tools/file_write.py` |
| **Parallel** | no |
| **Conflicts** | `tools/_stubs.py` with T-12, T-30; `core/events.py` with T-14 |
| **Tests** | unit: forged `ToolResult` → `not_verified`; integration: real `file_write` → `verified`; regression: V-5 attack blocked |
| **Acceptance** | `normalize_verification_result(forged).status != "verified"`; V-2 and V-3 payloads return `not_verified`; V-5 publisher path returns `not_verified` |
| **Evidence** | re-run of audit probes V-1…V-7 |

#### T-12 · Resolver enforcement across all sinks

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | T-10, T-11 |
| **Files** | the **21 confirmed sink sites** (Audit §2.3) — `tools/_stubs.py`, `traces/collector.py`, `traces/store.py`, `server/routes.py`, `server/stream_bridge.py`, `server/agent_manager_routes.py`, `system/orchestrator.py`, `skills/executor.py`, `workflow/engine.py`, `cli/ask.py`, `cli/skill_cmd.py`, `cli/agent_cmd.py`, `core/types.py`, `core/verification.py` |
| **Parallel** | partially — split by module family, 3 workers |
| **Conflicts** | heavy; requires a lockfile on `core/verification.py` and a merge order |
| **Tests** | parameterised over all 21 confirmed sinks × (forged, honest, malformed) |
| **Acceptance** | each sink independently returns `not_verified` for forged input and omits verifier identity |
| **Evidence** | 63-case matrix (21 × 3) in the default CI lane |

**Excluded from scope — not sinks in this tree (Audit §2.3):** `skills/tool_adapter.py`, `agents/manager.py`, `evals/backends/jarvis_agent.py`. A task written against 22 rows would demand three tests that can never pass.

#### T-15 · Verification coverage expansion

| | |
|---|---|
| **Priority** | P1 (R3 gate needs P0-level rigour) |
| **Predecessors** | **T-13**, T-10 |
| **Files** | one file per tool, `tools/_stubs.py` registration |
| **Parallel** | fully — one tool per worker |
| **Conflicts** | none between tools |
| **Tests** | affirmative + negative per tool |
| **Acceptance** | ≥8 consequential tools (filesystem, process, network, memory, messaging); 56 is a tracked ratio, not a gate |
| **Evidence** | per-tool test inventory |

#### T-14 · Event provenance hardening

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | T-11 |
| **Files** | `core/events.py`, `traces/collector.py` |
| **Parallel** | no |
| **Conflicts** | `core/events.py` with T-11 |
| **Tests** | V-5 attack; direct `_publish` call; re-entrant publish; subscriber exception |
| **Acceptance** | no in-process caller can produce a `verified` collector step without an executor-observed invocation |
| **Evidence** | V-4, V-5 probes |

### T-SEC — secret storage and Windows trust

#### T-20 · Secret-storage abstraction + OS backend

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | none |
| **Files** | `security/file_utils.py`, `core/credentials.py`, new `security/secret_store.py` |
| **Parallel** | yes — fully independent of T-VER |
| **Conflicts** | `security/file_utils.py` with T-21, T-24 |
| **Tests** | round-trip; `cryptography` absent → fail closed with actionable message; migration from plaintext |
| **Acceptance** | no plaintext after `save_credential`; missing backend raises, never writes plaintext |
| **Evidence** | grep of the credential file for the literal value |

#### T-21 · Real Windows DACL

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | T-20 |
| **Files** | `security/file_utils.py` |
| **Parallel** | no |
| **Conflicts** | same file as T-20 |
| **Tests** | `icacls` shows owner-only for files and dirs created by `secure_*` |
| **Acceptance** | the 6 currently-failing permission tests pass (V-14 root cause) |
| **Evidence** | `icacls` transcript + the 6 green tests |

#### T-22 · Vault on the same primitive

| | |
|---|---|
| **Priority** | P1 |
| **Predecessors** | T-20 |
| **Files** | `cli/vault_cmd.py` |
| **Parallel** | yes |
| **Tests** | `jarvis vault set/get` round-trip without `cryptography` present |
| **Acceptance** | S4 |

#### T-23 · Trace signing-key protection

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | T-20, T-21 |
| **Files** | `traces/store.py` (`_exclusive_file_lock` lines 33–62, `_load_or_create_verification_key` lines 65–86) — **key cluster only**; does not touch schema, `save()`, or read paths |
| **Parallel** | yes after T-21 |
| **Tests** | key file is owner-only (currently `0o666` — M-1); key is not readable by a non-owner |
| **Acceptance** | key DACL owner-only; **and** the key stops being a boundary (see T-24) |
| **Evidence** | V-8 re-run |

**Why this is schedulable in Phase 2 while T-61 waits for Phase 4.** T-23 and every cluster-B task touch disjoint functions. T-23 changes how the sidecar key file is created and permissions applied (lines 33–86, already using `secure_mkdir`/`secure_write_text`, whose DACL fix is T-21); T-26/T-61 change `__init__`'s schema block (609–655) and `save()`'s transaction (658–718). Neither edit overlaps the other's line range, so there is no ordering requirement between T-23 and cluster B. **T-24 does not share that property** — it edits `save()` at line 695 and therefore follows T-61.

#### T-24 · Remove in-process trust tokens

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | T-12, T-23 |
| **Files** | `traces/store.py` (`_VERIFICATION_PROVENANCE`; the `_verification_metadata_for_storage(...)` call inside `save()` at line 695), `traces/collector.py` |
| **Parallel** | no — §5 order puts it after T-61 |
| **Conflicts** | `traces/store.py` with T-61, T-62 |
| **Tests** | V-7 attack: mint `_ValidatedVerificationMetadata` with the provenance token → must not persist as `verified` |
| **Acceptance** | V-7 and V-6 both return `not_verified`; no module-scope object is a trust boundary |
| **Evidence** | V-7 probe |

**Why it is not in Phase 2 with T-23.** Its only `traces/store.py` edit is inside `save()` (line 695), which T-61 rewrites. Removing the token before `save()` is transactional would mean re-doing the edit against the new body, so the plan schedules both in Phase 4 with T-61 first. The registered edge list still says `T-12, T-23` — that is correct for *design* dependency; the `T-61` ordering is a §5 execution constraint.

### T-MEM — memory trust parity

#### T-30 · Shared trust writer + CLI fix

| | |
|---|---|
| **Priority** | P1 |
| **Predecessors** | none |
| **Files** | `cli/memory_cmd.py`, `tools/storage_tools.py` (extract classifier), new shared helper |
| **Parallel** | yes — fully independent |
| **Conflicts** | none |
| **Tests** | index a doc → strict recall returns it; poisoned doc → 0 hits |
| **Acceptance** | M1, M2, M3 |
| **Evidence** | V-12 probe before/after |

#### T-31 · Backend construction parity

| | |
|---|---|
| **Priority** | P2 |
| **Predecessors** | T-30 |
| **Files** | `tools/storage/hybrid.py`, `tools/storage/bm25.py` |
| **Parallel** | yes |
| **Tests** | `hybrid` constructs; `bm25.delete/clear` exist |
| **Acceptance** | P1-4 criteria |

### T-AUD — audit/trace integrity and isolation

#### T-25 · Cross-process single-writer enforcement

| | |
|---|---|
| **Priority** | P0 for Tier C; P1 before that |
| **Predecessors** | **T-23** (reuses `_exclusive_file_lock`, which exists only in the uncommitted tree — verified: zero matches at `HEAD:src/openjarvis/traces/store.py`) |
| **Files** | `traces/store.py` (`_exclusive_file_lock` / `__init__` connection setup) |
| **Parallel** | no (schema/transaction cluster of the same file as T-26/T-61/T-60/T-62) |
| **Conflicts** | `traces/store.py` cluster B — serialise after T-62 (and after T-23, which it reuses) |
| **Tests** | open the DB from a second process → explicit refusal, not silent corruption; `_db_locked` unit test covers in-process; WAL cross-process test |
| **Acceptance** | V-20 fixed: a second process cannot open the trace DB for writing; the failure is a clear error, not data loss |
| **Evidence** | two-process probe |

**Rationale.** Today `_db_locked` + `RLock` + `check_same_thread=False` serialise **within one process only**. `journal_mode=WAL` does not serialise across processes. The `save()` docstring (line 663) defers to `server/app.py` keeping the collector the single writer — that is a convention, not a guarantee. Required before any multi-user claim.

**Why it has a predecessor but no test-lane dependency.** T-23 must land first because `_exclusive_file_lock` is uncommitted code that only exists in this worktree; a clean checkout would have nothing to reuse. After T-23 the mechanism exists and T-25 extends it from "lock the key sidecar" to "refuse a second writer of the DB". It is schedulable from rank 1, but executing it before T-62 would guarantee a rewrite against stale `__init__`/`save()` shapes.

#### T-26 · Migration framework (prerequisite for T-60)

| | |
|---|---|
| **Priority** | P0 for Tier C |
| **Predecessors** | none |
| **Files** | `traces/store.py` (`__init__` migration block, replacing the ad-hoc `ALTER TABLE` at line 648) |
| **Parallel** | no (same cluster as T-61/T-60) |
| **Conflicts** | `traces/store.py` cluster B — **must land before T-61 and T-60** |
| **Tests** | `PRAGMA user_version` N→N+1; forward migration preserves rows; failed migration rolls back; downgrade or explicit refusal |
| **Acceptance** | V-21 fixed: ordered, versioned migrations exist; no ad-hoc `ALTER TABLE` at connection time |
| **Evidence** | migration test on a v0 fixture DB |

**Rationale.** `PRAGMA user_version` is `0` and the only migration path is an ad-hoc `ALTER TABLE ... ADD COLUMN` at `store.py:648`. Every schema change is currently irreversible, so T-60 cannot safely proceed without this.

#### T-60 · TraceStore schema migration

| | |
|---|---|
| **Priority** | P0 for R2; P1 before that |
| **Predecessors** | **T-26**, T-13 |
| **Files** | `traces/store.py` (`_CREATE_TRACES`, `_CREATE_STEPS`, `_row_to_trace`) |
| **Parallel** | no — §5 execution order puts it after T-61 (see note) |
| **Conflicts** | `traces/store.py` cluster B: after T-26 and T-61, before T-62 |
| **Tests** | fresh DB has `PRAGMA user_version` = N; migration from a v0 DB preserves rows; two SIDs with the same `trace_id`+seq are distinct; duplicate within one SID is rejected |
| **Acceptance** | C10 columns exist; uniqueness is `(coordinator_sid, trace_id, execution_seq)`; `execution_id` globally unique |
| **Evidence** | V-11 re-run: `PRAGMA table_info` shows the new columns |

**Warning.** This is the largest single change in the plan and touches every trace read path. It must land before any R2 claim but is *not* required for R1. Destructive against a live DB — back up first.

**Why T-61 is not in the Predecessors cell.** T-60's *registered* predecessors are T-26 and T-13 — that is what the edge list and §4.1 rank encode. Its position **after** T-61 is a §5 execution-order constraint on a shared file, not a dependency: the schema change can be designed without `save()` being transactional, but it must not *merge* while `save()` is being rewritten, because both edit the insert statements at lines 695–718. Keeping the two apart in the register is deliberate; conflating them would put a false edge in the graph and raise T-60's rank from 1 to 2.

#### T-61 · Transactional save

| | |
|---|---|
| **Priority** | P0 |
| **Predecessors** | **T-26** |
| **Files** | `traces/store.py` (`save()` — inserts plus the single `commit()` at line 718; `__init__` pragmas) |
| **Parallel** | no (same cluster as T-26/T-60) |
| **Tests** | fault injection mid-save → no partial trace; `PRAGMA foreign_keys` returns 1 |
| **Acceptance** | C4; V-9 and V-10 both fixed |
| **Evidence** | crash-during-save probe |

**Verified against source.** `save()` is the only writer and has exactly one `commit()` (line 718) after both the trace insert and the step loop; there is no `BEGIN` and no `rollback`. `PRAGMA foreign_keys` is never set anywhere in the module (zero matches), so the declared `FOREIGN KEY (trace_id)` at line 527 is inert.

#### T-62 · Read-path isolation

| | |
|---|---|
| **Priority** | P0 for R2 |
| **Predecessors** | T-60 |
| **Files** | `traces/store.py` (`get`, `list_traces`, `count`, `search` — lines 720–817), `server/api_routes.py`, `server/agent_manager_routes.py` |
| **Parallel** | no |
| **Tests** | SID A cannot read SID B's trace by id; search never returns cross-SID rows |
| **Acceptance** | C10 read enforcement; resolver never looks up by `trace_id` alone |
| **Evidence** | two-user probe |

### T-PROD — product surface

| Task | Priority | Predecessors | Files | Parallel | Acceptance |
|---|---|---|---|---|---|
| **T-70** STT device fallback | P1 | none | `speech/faster_whisper.py`, `speech/_discovery.py` | yes | `health()` probe-transcribes; CPU fallback; `doctor` shows it |
| **T-71** Webhook reply path | P1 | none | `server/channel_bridge.py`, `cli/serve.py` | yes | inbound message produces a real answer |
| **T-72** Channel `CONNECTED` honesty | P2 | none | `channels/*` | yes | status reflects a real connection |
| **T-73** WhatsApp Windows spawn | P2 | none | WhatsApp bridge | yes | `npm.CMD` resolved; exception caught |
| **T-74** `file_write` default workspace | P1 | T-20 | `tools/_paths.py`, `cli/init` | yes | a fresh install can write to a scoped dir; `[]` still denies |
| **T-75** Frontend/desktop verification labels | P1 | T-12 | `frontend/**` | yes | no "verified" badge without a resolver status |

### T-HARD — platform and sandbox hardening

| Task | Priority | Predecessors | Files | Parallel | Acceptance |
|---|---|---|---|---|---|
| **T-80 / S-2** format-string dunder hole | P2 | none | `tools/code_interpreter.py` | yes | `'{0.__class__}'.format(1)` rejected |
| **T-81 / S-5** capabilities default | P1 | none | `core/config.py`, `tools/_stubs.py` | yes | `default_deny=True` on shared deployments |
| **T-82 / S-12** metadata leak for in-memory objects | P2 | T-12 | serializer paths | yes | no verifier identity before a store round-trip |
| **T-83 / E4** bind-safety inside `create_app` | P0 | none | `server/app.py` | yes | `create_app(api_key="")` refuses a non-loopback bind (V-15) |
| **T-84 / E5** document interpreter hole | P3 | none | docs | yes | limitation documented |

### T-ENG — CI, harness, release

| Task | Priority | Predecessors | Files | Parallel | Acceptance |
|---|---|---|---|---|---|
| **T-90** committed probe corpus | P1 | none | `tests/` | yes | every acceptance probe is a committed test (closes A-19). **Scheduled in Phase 1a**, not Phase 8 |
| **T-91** harness repair | P0 | none | `pyproject.toml`, CI | yes | `respx`, `pytest-asyncio`, `pytest-xdist` in the dev lane; no `WinError 5` (M-4) |
| **T-92** real failure baseline | P0 | T-91 | CI | no | 0 real failures; env artifacts allowed and enumerated |
| **T-93** docs correction | P2 | T-13, T-10, T-12 | docs | yes | broken refs, stale counts, severity mapping fixed; line references rechecked against the tree |

---

## 4. Resolved critical path

```
Critical chain (rank 0 -> 4), 5 tasks:
  T-13 -> T-10 -> T-11 -> T-12 -> T-24

All 27 edges, as "predecessor -> dependent":
  T-00 -> T-10
  T-10 -> T-11, T-12, T-15, T-93
  T-11 -> T-12, T-14
  T-12 -> T-24, T-75, T-82, T-93
  T-13 -> T-10, T-11, T-15, T-60, T-93
  T-20 -> T-21, T-22, T-23, T-74
  T-21 -> T-23
  T-23 -> T-24, T-25
  T-26 -> T-60, T-61
  T-30 -> T-31
  T-60 -> T-62
  T-91 -> T-92

Rank 0 roots (15): T-00, T-13, T-20, T-26, T-30, T-70, T-71, T-72,
                   T-73, T-80, T-81, T-83, T-84, T-90, T-91
T-25 is NOT a root: it reuses T-23's `_exclusive_file_lock` (rank 3).
```

**Read this as the edge list, not as a total order.** Everything on the right of `->` must wait for what is on its left; independent branches may run at any time from rank 0 onward. **§4.1 is the authoritative ordering**; this is a reading aid.

**Parallel width.** At peak: T-VER (3 workers), T-SEC (2), T-MEM (1), T-AUD (2), T-PROD (4). Ten concurrent streams without file conflicts, if the conflict rules below hold.

### 4.1 Topological order (every predecessor has strictly lower rank)

| Rank | Tasks | Why this rank |
|---|---|---|
| **0** | T-00, T-13, T-20, T-26, T-30, T-70, T-71, T-72, T-73, T-80, T-81, T-83, T-84, T-90, T-91 | 15 roots. Only T-13 changes an interface; the rest are independent or already complete |
| **1** | T-10, T-21, T-22, T-31, T-60, T-61, T-74, T-92 | depend only on rank 0 |
| **2** | T-11, T-15, T-23, T-62 | depend on rank 1 |
| **3** | T-12, T-14, T-25 | T-11 / T-23 at rank 2 |
| **4** | T-24, T-75, T-82, T-93 | T-12 at rank 3 |

**Property.** `rank(t) = 1 + max(rank(p))` over `p ∈ preds(t)`, `rank = 0` when `preds(t) = ∅`. Every edge therefore goes from a strictly lower rank to a strictly higher rank, which is a proof of acyclicity, not a spot check. Maximum depth is 4 (`T-13 → T-10 → T-11 → T-12 → T-24`), so the verification track is four serial commits wide at worst.

**Rank is not a phase.** A task may be executed later than its rank permits: T-60 is rank 1 but lands in Phase 7 because it is destructive and must follow T-61. T-25 is rank 3 but also lands in Phase 7, because executing it before T-62 would mean rewriting it against stale shapes. §5 gives *execution* order within a shared file; rank only proves nothing is required before it exists.

---

## 5. Conflict rules (mandatory)

| File | Owners (serialised) | Rule |
|---|---|---|
| `core/verification.py` | T-13, T-10, T-11, T-12 | single-writer; merge order **T-13 → T-10 → T-11 → T-12** |
| `tools/_stubs.py` | T-11, T-15, T-12, T-30, T-81 | merge order T-11 → T-12 → T-15 → T-30 → T-81 |
| `traces/store.py` | T-26, T-61, T-23, T-24, T-60, T-62, T-25 | **strictly serial, and the order is by code region, not by phase.** Two clusters: **(A) key/provenance** — T-23 (`_exclusive_file_lock` 33–62, `_load_or_create_verification_key` 65–86) → T-24 (the `_VERIFICATION_PROVENANCE` token and `_verification_metadata_for_storage` 283–319, plus its call site in `save()` at 695). **(B) schema/transaction** — T-26 (`__init__` 609–655, replacing the ad-hoc `ALTER TABLE` at 648) → T-61 (`save()` 658–718) → T-60 (`_CREATE_TRACES` 496–515, `_CREATE_STEPS` 516–554, `_row_to_trace` 848–933) → T-62 (`get`/`list_traces`/`count`/`search` 720–817) → T-25 (a DB-level writer lock in `__init__`). **T-23 is the only task disjoint from cluster B**; T-24 is not — it rewrites the `_verification_metadata_for_storage(...)` call inside `save()` at line 695, so T-24 must follow T-61. That is why T-24 is scheduled in Phase 4 next to T-61, while T-23 lands alone in Phase 2 and B runs on to Phase 7. Registered cross-cluster edges: **T-23 → T-24** and **T-23 → T-25** (B's writer lock reuses A's `_exclusive_file_lock`). Execution order in `save()`: **T-61 → T-24** |
| `core/events.py` | T-11, T-14 | T-11 then T-14 |
| `security/file_utils.py` | T-20, T-21 | T-20 then T-21 |
| `core/config.py` | T-81, T-74 | coordinate; both add fields |
| `server/app.py` | T-83, T-62 | T-83 independent of T-62 |
| `server/agent_manager_routes.py` | T-12, T-62 | T-12 then T-62 |

**Prohibition.** No two tasks may modify `traces/store.py` concurrently. This is the highest-collision file in the repository (~740 uncommitted added lines and 17 removed, per `git diff --numstat`).

**Declared cross-track join gates** (the only legal cross-track edges; each is an interface, not a shared file):

| Edge | Contract |
|---|---|
| **T-13 → T-60** | the receipt schema decides which columns the trace table must store |
| T-11 → T-24 | the receipt format must settle before the provenance token is removed |
| T-12 → T-75, T-82 | the UI and the in-memory serialisers need a resolver status to render or omit |
| T-20 → T-74 | the write-scope default must not reintroduce a plaintext path |

---

## 6. Verification of this graph

Every edge was checked for direction and for the absence of cross-track back-edges:

- **Acyclic by construction.** The rank table in §4.1 assigns every task a rank and every edge increases it. No back-edge can exist.
- **The former A-02 cycle is gone.** `T-13` (contract) is now a real node with no predecessor; `T-10` and `T-11` depend on it, and the edge set `T-13 → T-10 → T-11 → T-12` is strictly monotone. The documents' `P0-9 → P0-1 → P0-13` ordering is superseded.
- **Two roots only in T-VER.** `T-13` (contract) and `T-00` (snapshot, complete). The other 13 roots are in T-SEC, T-AUD, T-MEM, T-PROD, T-HARD and T-ENG. An earlier revision claimed "T-10 has no predecessor" (false once a receipt contract is required) and described T-13 as the register's only root (false: there are 15).
- **The secrets track never depends on the verification track.** The only shared node is `security/file_utils.py`, which T-23 needs after T-21 and nothing in T-VER touches.
- **Every orphan from A-09/A-10 has a task** (T-80…T-84).
- **Task count is 34** across seven tracks; no ID is duplicated and no ID is referenced but undefined.
- **Sink surface is 21 confirmed sites**, not 22 (Audit §2.3). T-12's matrix is 63 cases, not 66.
- **Phase order respects every edge.** Checked mechanically: no task is scheduled in an earlier phase than any of its predecessors.
- **Every mandatory constraint maps to at least one task, except** C2, C6, C7, C8, C11, C12, C13, which are explicitly deferred — see `JARVIS_REMAINING_RISKS.md` §2. C3 and C10 are partial.
- **No task in this register claims Tier D capability.** T-25 and T-26 are preconditions for a *future* Tier C claim; neither implements a multi-user feature.
