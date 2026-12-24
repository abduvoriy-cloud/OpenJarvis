# JARVIS — Full Roadmap

**Companion to:** [`docs/development/roadmap.md`](docs/development/roadmap.md) (product workstreams — Operators, Messaging, Cloud Collaboration, Tutorials, Hardware) and `JARVIS_GAP_ANALYSIS.md` (task register with P0–P3 detail).

> **Relationship to the existing roadmap.** `docs/development/roadmap.md` describes *features the project intends to build*. This document describes *work required to make what already exists trustworthy*. They are complementary: this roadmap is a prerequisite for several of those workstreams (especially "Secure Cloud Collaboration" and "Mobile & Messaging Clients", both of which depend on the verification and secret-storage fixes below).

---

## 1. Guiding principles

1. **Trust before features.** A feature that claims verification it cannot substantiate is worse than one that admits `NOT_VERIFIED`.
2. **Fix the writer, not the reader.** The memory bug is a writer bug; patching the reader would silently admit untrusted content.
3. **Fail closed, loudly.** Denials are acceptable; silent success is not.
4. **One chokepoint per guarantee.** Tool execution already has one (`ToolExecutor`); verification must too (`resolve_verification`).
5. **Ship the honest state first.** Until the verification chain is sound, the UI should say `NOT_VERIFIED` rather than lie.

---

## 2. The shortest safe path to a trustworthy release

### Milestone 0 — Honest baseline (no new capability)

**Goal:** the product never over-claims.

| Task | Why first | Status |
|---|---|---|
| P0-2 (all serialisers route through a single resolver that, *today*, returns `not_verified` for anything without a trusted receipt) | Removes the forged badge immediately without needing the full receipt design | done |
| P0-7 (CLI writes `trust`) | Restores the documented memory workflow; independent | done |
| P1-1 (STT device fallback) | Makes voice work on the actual hardware; independent | done |
| P1-3 (sane `allowed_dirs` default) | Makes `file_write` usable; independent | **resolved the other way**: writes stay fail-closed; reads now agree with them (P1-17) |

**Exit criterion:** no surface displays `verified` for a result that was not produced by `file_write.read_back` through `ToolExecutor`. `jarvis memory index` → `jarvis ask` returns the indexed content.

> Milestone 0 is achievable **without redesign** and delivers the largest trust improvement per unit of work. It should ship before anything else.

### Milestone 1 — Secret protection — **DONE**

| Task | Depends on | Status |
|---|---|---|
| P0-4 encrypt credentials at rest | — | **done** — Fernet in place, owner-only key, never-clobber fail-safe |
| P0-5 real DACLs on Windows | P0-4 (same files) | **done** — `restrict_to_current_user`, single-SID DACL verified live |
| P0-6 working `vault` on the same storage primitive | P0-4 | done for the credential store; the separate `vault.enc` store is unaffected |

**Deviation, deliberate:** no OS keyring or DPAPI. This workspace requires the store to stay
in-process and offline, so the key is a generated Fernet key beside the store rather than an
OS-held secret. Measured gap: `cryptography` is not installed here, so the store stays
plaintext on this host and `jarvis doctor` says so. Enabling encryption needs the package
installed (approval required).

**Exit criterion met:** no plaintext secret is written when the backend is present, the
conversion happens in place with no replica, and an unreadable store is never overwritten.

### Milestone 2 — Verifiable execution

| Task | Depends on | Status |
|---|---|---|
| P0-9 `resolve_verification` + signed executor receipt | Milestone 0 | **done** — one resolver used by every surface; verifier calls bounded; coordinator no longer accepts receipt-shaped provenance (§55) |
| P0-1 attestation bound to executor invocation | P0-9 | done (pre-existing) |
| P0-8 transactional trace writes | P0-1 (shared path) | done |
| P0-3 coverage expansion (per tool, parallel) | P0-9 | **14 of 60** tools now have a trusted, read-back verifier; the rest report `not_verified` |

**Exit criterion:** forged events rejected; honest `file_write` verified; ≥6 consequential tools verified with negative tests. *All three are met.*

### Milestone 3 — Honest integrations

| Task | Depends on |
|---|---|
| P1-2 webhook reply path | — |
| P2-1 real `CONNECTED` semantics | — |
| P2-2 WhatsApp Windows/compile | — |
| P2-3/P2-4 confirmation on interpreter/docker | — |
| P2-5 honour or remove `enforce_tool_confirmation` | — |

**Exit criterion:** `jarvis channel status` distinguishes live from send-only; a signed webhook gets a real reply.

### Milestone 4 — Hardening and scale

Per-tenant memory scoping (requires schema change — the one item needing genuine redesign), TTL/erasure, VAD, Windows sandbox, architecture docs for `speech/` and `connectors/`.

**Done so far:** TTL/ageing and forget-by-query for **facts**
(`[memory] ttl_days`, `jarvis memory forget|expire`, §50) and for **documents**
(`[tools.storage] document_ttl_days`, `jarvis memory documents|forget-docs|
expire-docs`, additive `memory_schema` migration, §51), plus a trust backfill for
chunks indexed before provenance was stamped (`jarvis memory retag-docs`, §52);
VAD hardening for silence detection; Windows sandbox primitives; and the
`speech/` + `connectors/` architecture pages. **Still open:** per-tenant memory
scoping, the one memory item that needs a schema redesign.

---

## 3. What is achievable without redesign

| Achievable incrementally | Requires redesign |
|---|---|
| Verification resolver + receipt | Per-tenant memory namespacing (schema-wide) |
| Credential encryption | True cross-platform sandbox for `code_interpreter` |
| Memory writer trust parity | Unified channel/connector abstraction (currently duplicated) |
| STT fallback, channel honesty | Streaming/barge-in voice (needs a different audio architecture) |
| Verification coverage per tool | End-to-end signed evidence chain (needs receipt + storage + export) |
| Trace transactionality | |

---

## 4. Sequenced workstreams

### WS-A · Verification integrity (critical path)

```
A1  P0-9 resolve_verification skeleton, returns not_verified for all
A2  P0-2 route 5 serialisers through it           (ships honest baseline)
A3  P0-1 executor-bound receipt + nonce
A4  P0-9 wire receipt → verified
A5  P0-8 transactional store
A6  P0-3 per-tool verifiers (parallel fan-out)
```

**Risk:** A1–A2 change user-visible output (everything becomes `not_verified`). This is *correct* and must be communicated as a fix, not a regression.

### WS-B · Secrets (parallel to WS-A) — **DONE**

```
B1  P0-4 encrypted credential store + in-place conversion   [done, §53]
B2  P0-5 DACL on Windows                                     [done]
B3  P0-6 vault on the same primitive                         [done]
```

### WS-C · Memory correctness (parallel)

```
C1  P0-7 shared writer helper, CLI tags trust
C2  backfill/re-index path for legacy docs   [done, §52: `memory retag-docs`]
C3  P1-4 hybrid/bm25 contract
C4  P2-11 surface backend construction errors
C5  fact lifecycle: ttl_days expiry + forget-by-query   [done, §50]
C6  document lifecycle: document_ttl_days + forget-docs/expire-docs + additive schema   [done, §51]
```

### WS-D · Voice and channels (parallel)

```
D1  P1-1 STT device fallback + honest health()
D2  P1-2 webhook reply wiring
D3  P2-1 CONNECTED semantics
D4  P2-2 WhatsApp build + Windows npm
D5  P2-6 local STT from agent
```

### WS-E · Security hardening (after WS-A/WS-B)

```
E1  P2-3/P2-4 confirmation on interpreter + docker        [done]
E2  P2-5 enforce_tool_confirmation                        [done]
E3  P2-7 subprocess_sandbox platform guards               [done]
E4  bind-safety inside create_app                       [done, §65]
E5  code_interpreter: document/close format-string hole   [done, §66]
E6  P0-12 never cross the local/cloud boundary implicitly  [done, §53]
E7  P1-17 empty allowed_dirs denies reads                  [done, §53]
E8  security.ssrf_protection wired; dead config fields cleaned [done, §68]
```

### WS-F · Documentation and DX (continuous) — **DONE**

```
F1  architecture docs for speech/ and connectors/   [done]
F2  correct memory.md                               [done]
F3  dev-bootstrap doc (respx/pytest-asyncio/xdist)  [done]
F4  remove extractor.py.bak; decide configs/default.toml, src.zip  [done: .bak deleted]
```

---

## 5. Ordering constraints (hard)

1. `P0-9` before `P0-1`, `P0-2`, `P0-3` — no resolver, no trustworthy `verified`.
2. `P0-4` before `P0-5`/`P0-6` — DACLs on plaintext secrets add little.
3. `P0-1` before `P0-8` — same write path; merging avoids conflicts.
4. Milestone 0 before any user-facing "verified" feature — do not ship a badge before the badge is earned.

Everything else is parallelisable.

---

## 6. Success metrics

| Metric | Was | Now | Target |
|---|---|---|---|
| Tools with verification | 1 / 56 | **14 / 60** | ≥ 8 consequential tools |
| Forged verification survives | yes | no (unit + integration) | no |
| Plaintext secrets on disk | yes | **no when `cryptography` is present; reported when absent** | none |
| Secured-file DACL on Windows | Everyone-Full | **owner-only (single SID, verified)** | owner-only |
| `memory index` → recall | 0 hits | **all trusted chunks (legacy repaired through `retag-docs`)** | all trusted chunks |
| Implicit local→cloud fallback | possible | **refused with a reason** | refused |
| Empty `allowed_dirs` read access | anywhere | **denied** | denied |
| Async tests actually executed | 0 | **all** | full suite |
| Test failures | 79 apparent → ~8 real | **0 failed (12,066 passed / 206 skipped)** | 0 real |
| Channels with honest status | ~1/3 | 100% (`CONNECTED` means an inbound path is live) | 100% |

---

## 7. Explicit non-goals

- Rewriting the five-primitive architecture (it is sound).
- Replacing the Rust bridge (it works).
- Redesigning the CLI surface (breadth is a feature).
- Making `code_interpreter` a true sandbox in this cycle (document the limitation instead; use `code_interpreter_docker` for isolation).

---

## 8. End-to-end product verification — **milestones 1–3 done**

The security roadmap is closed. The next phase was not another defect hunt — it was proving the
product *as a product*, on this machine, one capability at a time, with each result recorded as
observed rather than assumed. Three of the six were completed (§54 of `JARVIS_DEV_PROGRESS.md`).

| # | Milestone | Result |
|---|---|---|
| 1 | **One real assistant turn per surface** — `jarvis ask`, `jarvis chat`, HTTP `/v1/chat/completions`, SDK | **done** — all four answered the same instruction: `JARVIS ONLINE`, `CHAT SURFACE OK`, `HTTP SURFACE OK` (8.01 s, with `usage`), `SDK SURFACE OK` (`turns=1`) |
| 2 | **Memory end-to-end** — index → recall → fact → forget | **done** — 11/11: indexed a codename that exists nowhere else, retrieved it (`trust=auto`), answered from it, forgot it, proved it was gone |
| 3 | **Tool execution with verification** — write, read back, show the real grade | **done** — 13/13: `VERIFIED` by `file_write.read_back` from a fresh read; out-of-sandbox write, traversal and out-of-sandbox read all denied with no file created |
| 4 | **Voice turn** — wake → listen → STT → reply → TTS | open — needs a person (`jarvis wake assist`); hardware echo cancellation suppresses an injected phrase |
| 5 | **Vision** | open — only `qwen3.5:2b` is pulled |
| 6 | **Browser / channel surfaces** | open — `playwright` absent; no channel credentials |

What remains is not a defect list. It is access: a human voice, one vision-capable model, one
browser engine, one channel account. Each is a single, stated prerequisite rather than an
unknown.

### The verification interface is complete (§55, surfaced in §56, observed in §57)

The central `resolve_verification` already existed; §55 closed the two places that bypassed it
and bounded the verifier call. The coordinator no longer counts a receipt-shaped object as
provenance, and a hung or raising verifier resolves `verification_failed` with a receipt rather
than blocking the executor. `supported_verifiable_tools()` is the single answer to "which tools
can prove their effect", and `jarvis doctor` prints it, with an empty registry failing rather
than passing silently (§56).

§57 turns that capability list into an observed health report. Each audited verifier gets its own
row: the effective timeout (observed or default), recent `verified` / `verification_failed` counts
broken out by mismatch, error and timeout, and one of five states — `HEALTHY`, `MISSING`,
`FAILING`, `TIMEOUT`, `UNKNOWN`. Registration is not evidence: `HEALTHY` requires three recent
affirmative outcomes, so an unused verifier honestly reads `UNKNOWN`. Outcomes are recorded after
the tool result is final, into a bounded in-memory list flushed to a per-process snapshot at most
once every five seconds; `jarvis doctor` merges those snapshots across processes and treats each
record as untrusted input, so a forged file cannot manufacture a pass. "No verifier" and "a
verifier that keeps disagreeing" are now distinguishable, and neither is inferred from a list.

---

## 9. JARVIS 2.0 implementation phases

Phase 1 was approved and completed on 2026-12-10. It was deliberately wiring, not
re-architecture: the machinery already existed and the defect was that the common
request path did not use it.

| Phase | Scope | Status |
|---|---|---|
| **1** | Make `OrchestrationCoordinator` the default for ask/chat/serve; safe default tools; `jarvis init` template; surface plan, per-step status, `needs_attention` and evidence; non-zero exit for unresolved work; blocked != failed; no weakening of confirmation or `allowed_dirs` | **done - verified live** (E1/E2/E3 on `qwen3.5:2b`, HTTP independently) |
| **2** | Persistent intelligence: project contexts, episodic memory, ranked project-aware retrieval, conflict detection and human resolution, idempotent consolidation, document-memory trust boundary | **done - verified live through the CLI** (E1-E10, isolated home) and now **integrated into the request lifecycle** (A1-A8); see sections 60 and 61 of `JARVIS_DEV_PROGRESS.md` |
| **3** | Real-world execution: source-verified research, safe filesystem workflows, repository-aware coding, multi-step dependency execution, browser boundary, unified execution receipts | **done - verified live** where the environment allows (A/F/C/M verified; B verified as an honest refusal because Playwright is not installed); see section 62 of `JARVIS_DEV_PROGRESS.md` |
| **4** | Reliability, persistence and live integration: a real HTTP end-to-end run, per-source and per-claim research relevance, durable execution history that survives restart, a structured failure taxonomy with retry safety, one shared CLI/HTTP reduction, and a browser readiness boundary | **done - verified** (8 live HTTP tests against the real coordinator/executor/verifiers, 27 relevance tests, 11 history tests, 18 failure tests, 8 CLI/HTTP parity tests, 16 browser-boundary tests; Playwright still not installed, so F is a boundary and a contract, not automation); see section 63 of `JARVIS_DEV_PROGRESS.md` |
| **5** | Closure: browser permissions/confirmation/lifecycle, a confirmation lifecycle bound to the exact call, execution hardening (cancellation, categories, retry safety), a deterministic browser test environment, adversarial prompt-injection boundaries, a derived inventory of all 60 tools, frontend visibility for verified/blocked/failed, project+memory integration proof, and a measured specialist set | **done - verified** (111 new phase-5 tests across 8 suites; `tool_inventory --check` exit 0 on 60 tools with no structural defects; regression batches green). Browser automation is implemented and tested against a fake page object but **not executed here** (Playwright still absent), and the frontend was type-checked but not visually verified; see section 64 of `JARVIS_DEV_PROGRESS.md` |
| 6 | Not started, per instruction | not started |

Phase 1's honest boundary was originally: the evidence grade is about tool calls,
not the synthesised sentence. E3 measured a verified calculator chain followed by
a wrong prose answer. That gap is now closed inside phase 1 (defects 2.0-8 and
2.0-9): the synthesis is checked against the receipts, and a contradicting
sentence is withheld and replaced with the verified values, so the delivered
answer is grounded. What remains is planner variability on a 2B model, which is
reported honestly rather than papered over. The full record is section 58 of
`JARVIS_DEV_PROGRESS.md`; defects are 2.0-1 to 2.0-9 in
`JARVIS_DEFECT_REGISTRY.md`.

Phase 2 landed on 2026-12-11 as an extension of the existing `memory/` package:
the JSONL fact store, its cross-process lock and the injection-scanner trust tiers
are unchanged, and records now carry identity, project scope, kind, importance,
status and a supersede chain. New modules are `memory/projects.py`,
`memory/conflicts.py`, `memory/recall.py` and `memory/intelligence.py`; the CLI
gains `memory project|remember|recall|show|conflicts|resolve|consolidate`. The
honest boundary for phase 2 is that episodes are recorded explicitly (CLI/API),
not inferred from every chat turn. Background extraction now goes through the
same conflict detection as an explicit statement (`source="auto"`), so an
extraction can no longer silently contradict something the user stated: the
disputed extraction is stored as `conflicted` and withheld until the user
decides. Extraction still writes to the global scope, since a chat turn does not
name a project.

Phase 2's integration milestone (also 2026-12-11) closed the remaining gap between
"memory works when you call it" and "every request uses it". `memory/request_context.py`
is the seam: `resolve_request_project` decides scope (explicit > single known
project > global; several projects with no selection is `ambiguous` and reads no
project record), `RequestMemoryProvider` performs one bounded ranked retrieval per
request with no extra model call, and `record_completed_task` files a single
episode only after a completed, verified run. `AgentContext.request_memory` carries
the view per request so a shared server agent cannot leak one request's scope into
another, and `jarvis ask --project` / the `project` request field select it. The
honest boundary here: an episode is still only filed for runs with real evidence,
so a one-question chat turn records nothing; and retrieval remains lexical, so a
question phrased with no shared content word retrieves nothing rather than
guessing. Measured retrieval cost was 0.1-1.2 ms per request. Acceptance evidence
(A1-A8) is section 61 of `JARVIS_DEV_PROGRESS.md`.
