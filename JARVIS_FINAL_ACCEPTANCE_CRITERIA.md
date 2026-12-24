# JARVIS — Final Acceptance Criteria

**Purpose.** Define, in falsifiable terms, when JARVIS may be called *production-ready*, *shareable*, and *verified*. Each criterion is checkable by an independent reviewer without trusting the implementer.

**Two distinct gates.** *Local single-user* and *shared/multi-user* have different bars. Do not conflate them.

---

## 1. Release tiers

| Tier | Audience | Required gates |
|---|---|---|
| **R0 — Local preview** | Developer, own machine, loopback, local model | § 2 |
| **R1 — Local trusted** | Single user, real data, real credentials | § 2 + § 3 |
| **R2 — Shared** | Multiple users, LAN or hosted | § 2 + § 3 + § 4 |
| **R3 — Verified** | Any deployment advertising "verified execution" | § 2 + § 3 + § 4 + § 5 |

---

## 2. Functional gate (all tiers)

| # | Criterion | Verification method |
|---|---|---|
| F1 | `jarvis ask` returns a model response end-to-end with a real engine | manual + integration test |
| F2 | `OrchestratorAgent` executes ≥1 real tool and returns a final answer | `e2e_core2.py`-style probe |
| F3 | Traces persist and reload with identical step count | `TraceStore` round-trip |
| F4 | `jarvis doctor --json` returns structured results for every check | CLI invocation |
| F5 | Scheduler and digest suites pass | `pytest tests/scheduler` → 81+ |
| F6 | Memory suite passes | `pytest tests/memory` → 269+ |
| F7 | No import-time crash in any registered tool, agent, engine, channel | registry instantiation probe (56/22/15/30) |

**F-gate status today:** F1 unverified (no live engine here), **F2–F7 pass.**

---

## 3. Trust gate (R1+)

### 3.1 Verification integrity

| # | Criterion | Falsification test |
|---|---|---|
| T1 | A forged `TOOL_CALL_END` published outside `ToolExecutor` does **not** persist as `verified` | run C5 probe; expect `not_verified`/rejected |
| T2 | All five serialisers return `not_verified` for a constructed `VerificationResult` | run serializer probe; expect uniform `not_verified` |
| T3 | `resolve_verification` is the only producer of `VerificationStatus.VERIFIED` | static grep: `VERIFIED` constructed only in `core/verification.py` + registered verifiers |
| T4 | Every tool claiming a verifier has ≥1 negative test | test inventory per verifier |
| T5 | `execution_success=False` never yields `verified` | unit matrix |

### 3.2 Secret storage

| # | Criterion | Falsification test |
|---|---|---|
| S1 | No plaintext secret on disk after `save_credential` | grep the credential file for the literal value → no match |
| S2 | Secured files on Windows deny non-owner access | `icacls` shows owner-only, not `(I)(F)` for Everyone |
| S3 | Existing plaintext credentials migrate without loss | migrate then `get_credential` returns original |
| S4 | `jarvis vault set/get` round-trips | CLI command |
| S5 | Missing crypto/OS backend fails **closed** with an actionable error | simulate absence |

### 3.3 Memory trust

| # | Criterion | Falsification test |
|---|---|---|
| M1 | `jarvis memory index <doc>` → content is recalled and injected | `mem_trust3.py` probe: filtered hits ≥1 |
| M2 | A document containing an injection payload is tagged untrusted and excluded | poisoned-doc probe: filtered hits 0 for that doc |
| M3 | Every writer of chunk metadata sets `trust` | grep: no `metadata={` without `trust` on a document path |
| M4 | Backend construction failure warns; does not silently disable memory | misconfigure `default_backend` → visible warning |

### 3.4 Authentication boundary

| # | Criterion | Falsification test |
|---|---|---|
| A1 | Keyed server: absent token → 401, wrong → 401, correct → 200 | TestClient matrix |
| A2 | `/health` remains open when keyed | TestClient |
| A3 | Non-loopback bind without key is refused | `check_bind_safety` → SystemExit |
| A4 | Programmatic `create_app` also refuses off-host without a key | construct on `0.0.0.0`, expect refusal |
| A5 | Webhook signatures fail closed on all providers | tampered-signature tests |

### 3.5 Execution boundaries

| # | Criterion | Falsification test |
|---|---|---|
| E1 | `shell_exec`, `code_interpreter`, `docker_shell_exec` refuse when non-interactive | non-interactive `ToolExecutor` calls |
| E2 | `file_write`/`file_read` outside `allowed_dirs` denied | write to `%TEMP%` → denied |
| E3 | `enforce_tool_confirmation=false` has a defined, tested effect | toggle and observe |
| E4 | Documented limitations (no Windows rlimits, AST ≠ sandbox) are stated in the security doc | doc review |

**T/S/M/A/E status today:** T1 **fails**, T2 **fails**, T3 **fails** (no resolver), T4 partial (file_write only), T5 **passes**; S1 **fails**, S2 **fails**, S3 n/a, S4 **fails**, S5 unknown; M1 **fails**, M2 passes (trivially, because nothing is recalled), M3 **fails**, M4 **fails**; A1 **passes**, A2 **passes**, A3 **passes**, A4 **fails**, A5 **passes**; E1 **fails** (interpreter/docker), E2 **passes**, E3 **fails** (dead config), E4 **fails**.

---

## 4. Shared-deployment gate (R2)

| # | Criterion | Status |
|---|---|---|
| SH1 | Per-user/tenant memory scoping exists and is enforced | **missing** — schema change required |
| SH2 | Erasure by query/subject supported (not just by doc id) | **missing** |
| SH3 | TTL/retention enforced (not merely a count cap) | **missing** |
| SH4 | Independent security review completed for `core/verification.py`, `traces/store.py`, `core/credentials.py`, `server/auth_middleware.py`, `tools/code_interpreter.py` | **not done** |
| SH5 | Audit log tamper-evident under attempted forgery | **fails** (T1) |
| SH6 | Cloud-bound data paths warn **and** can be hard-blocked | warn only |

**R2 is currently unreachable.** SH1–SH3 need design work; SH4 needs external review.

---

## 5. "Verified execution" gate (R3)

May only be claimed when **all** hold simultaneously:

1. T1, T2, T3 pass — the resolver is the sole authority.
2. Verification coverage ≥ 8 consequential tools (filesystem, process, network, memory, messaging).
3. Every verifier has an affirmative **and** negative test in the default CI lane.
4. Trace writes are transactional (P0-8) — no partial audit records.
5. Evidence is exportable and independently re-checkable (signed receipt survives export).
6. A documented adversarial review has been performed against the resolver.

**Claiming R3 before these hold is a trust violation.** The current product claims verification for one tool, and that claim can be forged — so it does not meet R0 on the verification dimension.

---

## 6. Quality bar (all tiers)

| # | Criterion | Threshold |
|---|---|---|
| Q1 | Test suite completes | no hang, no timeout |
| Q2 | Collection errors | 0 |
| Q3 | Async tests actually execute | 100 % of collected async tests run |
| Q4 | Failures classified | 0 unclassified |
| Q5 | Real product failures | 0 |
| Q6 | `ruff check` / `ruff format --check` | clean |
| Q7 | Bandit high/high | clean |
| Q8 | Lock-file advisories | none unaccepted |
| Q9 | CI green on 3.11 + 3.12 + Windows lane | required |

**Q-gate status today:** Q1 **fails**, Q2 **fails** (9), Q3 **fails** (0 async executed), Q4 n/a, Q5 **unknown** (~8 suspected), Q6 unknown, Q7–Q9 unknown locally (CI configured; not observed green).

---

## 7. Documentation bar

| # | Criterion | Status |
|---|---|---|
| D1 | Every subsystem with ≥10 modules has an architecture doc | **missing** `speech/`, `connectors/` |
| D2 | `memory.md` describes the package that owns retrieval | **incorrect** |
| D3 | Security doc states actual limitations (Windows rlimits, AST ≠ sandbox, format-string hole) | **missing** |
| D4 | No doc claims verification the code cannot substantiate | **violated** while T1/T2 fail |

---

## 8. Sign-off checklist

An independent reviewer must be able to tick every item **from evidence**, not assertion:

```
[ ] F2–F7 reproduced on a clean venv
[ ] T1 reproduced (forgery rejected)
[ ] T2 reproduced (all 5 serialisers)
[ ] T3 grep-verified
[ ] S1 reproduced (grep for literal secret)
[ ] S2 reproduced (icacls)
[ ] M1 reproduced (filtered hits ≥1)
[ ] A1–A4 reproduced (status matrix)
[ ] E1–E4 reproduced
[ ] Q1–Q5 reproduced (full suite, classified)
[ ] Independent review sign-off (SH4)
```

**Verdict rule:** if any of T1, T2, S1, S2 fails, the release is **R0 at best** regardless of feature completeness.

---

## 9. Current verdict against these criteria

| Tier | Verdict |
|---|---|
| **R0 (local preview)** | **CONDITIONALLY ACCEPTABLE** — core loop works; but the verification claim is dishonest (T1/T2 fail), so any UI showing "verified" must be corrected or the tier is not met. |
| **R1 (local trusted)** | **NOT MET** — secrets plaintext (S1), permissions inert (S2). |
| **R2 (shared)** | **NOT MET** — no tenant isolation, no external review. |
| **R3 (verified)** | **NOT MET** — 1/56 coverage, forgeable, no resolver. |

The single highest-leverage change is **Phase 1** in `JARVIS_IMPLEMENTATION_PHASES.md`: route every surface through a resolver that, until receipts exist, returns `not_verified`. That alone converts an over-claiming product into an honest one — which is the minimum condition for any tier.
