# JARVIS — Testing Strategy

**Purpose.** Define how each class of change is proven, what the current baseline actually is, and what must be true before a release can be called verified.

**Read alongside:** [`docs/testing/agent-qa-runbook.md`](docs/testing/agent-qa-runbook.md) (operational QA), `JARVIS_IMPLEMENTATION_PHASES.md` (per-phase test requirements), `JARVIS_FINAL_ACCEPTANCE_CRITERIA.md` (release gate).

---

## 1. Baseline reality (measured, not assumed)

| Metric | Value |
|---|---|
| Tests collected | **10,333** |
| Collection errors | **9** (all `respx` missing) |
| Full-suite completion | **not achieved** — hung at ~42 % (no `pytest-timeout`) |
| Core subset (`core/traces/tools/security`) | **2,232 passed, 72 failed, 72 skipped** |
| Feature subset (`agents/server/skills/workflow/memory/speech/sessions/prompt`) | **2,206 passed, 23 failed, 17 skipped** |
| Scheduler | **81 passed** |
| Memory | **269 passed, 14 skipped** |

### Failure triage — 95 apparent failures, ~8 real

| Cause | Count | Real defect? |
|---|---|---|
| `pytest-asyncio` missing → "async def functions are not natively supported" | ~71 | **No** — environment |
| Windows `chmod` inert | 6 | **Yes** — P0-5 |
| POSIX-only sandbox (`os.setsid`/`killpg`) on Windows | 7 | **Yes**, but low severity (P2-7) |
| No live inference engine | 4 | **No** — environment |
| Template loader `WinError 2` | 2 | **Yes** (P2) |
| Timeout harness without `pytest-timeout` | 1 | **No** — environment |
| Skill-catalog fixtures | 4 | Fixture, not product |

> **Consequence for planning.** Any statement like "the suite has 79 failures" is misleading. Phase 0 exists precisely to convert this into a trustworthy number.

---

## 2. Test classes and what each must prove

### 2.1 Unit tests

**Rule:** every new verifier, sanitiser, and gate must have a **negative** test. A verifier only tested on success is untested.

Required coverage for the verification chain:

| Case | Expected |
|---|---|
| Affirmative evidence, matching read-back | `verified` |
| `content_read_back_matched=False` | `verification_failed` |
| Empty evidence | `not_verified` |
| Unallowlisted / wrong-typed evidence key | `not_verified` |
| Blank verifier identity | `not_verified` |
| `execution_success=False` with affirmative evidence | `not_verified` |
| Malformed `VerificationResult` | `not_verified` (fail closed) |
| Property that raises on access | `not_verified` |
| Forged in-memory result at each serialiser | `not_verified` |
| Forged bus event without nonce | rejected |

The existing `tests/core/test_verification.py` (291 lines, 16 cases) already encodes most of this for the normaliser — extend it, do not replace it.

### 2.2 Integration tests

Must exercise the **real chokepoint** (`ToolExecutor.execute`) and the **real store** (`TraceStore`), not mocks:

- real `file_write` → trace → reload → `verified`
- `memory index` → retrieve → inject → content present in system prompt
- signed webhook → `ChannelBridge` → agent reply
- `create_app` with key → 401/401/200 matrix

### 2.3 Security tests

Non-negotiable, must run in CI on every PR touching `core/`, `security/`, `traces/`, `server/`:

| Test | Asserts |
|---|---|
| **C5 forgery** | publishing an attested `TOOL_CALL_END` outside `ToolExecutor` does **not** persist `verified` |
| **Serializer forgery** | forged `VerificationResult` → `not_verified` on all five surfaces |
| **Plaintext secret** | on-disk credential file does not contain the literal secret |
| **DACL** | secured file denies Everyone on Windows |
| **Injection→trust** | poisoned document tagged `TRUST_UNTRUSTED` and excluded from recall |
| **Webhook signature** | tampered signature rejected on all four providers |
| **Auth matrix** | keyed: absent/wrong → 401, correct → 200, `/health` → 200; off-host without key → refused |
| **Confirmation** | `shell_exec`, `code_interpreter`, `docker_shell_exec` refuse when non-interactive |

### 2.4 Regression tests

- Historical trace fixtures (pre-nonce) must still load, as `not_verified`.
- Existing memory, scheduler, channel, and agent suites must not lose passes.
- API response *shape* must not change when serialisers are re-routed (only the `status` value may honestly change).

---

## 3. Test infrastructure requirements

| Requirement | Reason |
|---|---|
| `pytest-asyncio` + `asyncio_mode` set | ~71 tests currently never execute |
| `respx` | 9 modules cannot import |
| `pytest-xdist` | CI uses `-n auto`; local parity matters |
| `pytest-timeout` **(add to dev extras)** | The full suite hangs without it; CI survives only because of xdist |
| `--basetemp` under a writable path | `tests/memory`, `tests/server` fail on default `%TEMP%` permissions |
| Marker discipline | `live`, `cloud`, `hub`, `docker`, `nvidia`, `apple`, `slow`, `modal` already declared — CI must keep `-m "not live and not cloud and not hub"` |

**Canonical invocation:**

```powershell
$env:PYTHONPATH="src"
.venv\Scripts\python.exe -m pytest <paths> -q -p no:cacheprovider `
  --basetemp="C:\Users\i7\AppData\Local\Temp\opencode\pt" `
  --ignore=tests/tools/test_http_request.py   # plus the 8 other respx modules until installed
```

---

## 4. Test pyramid for this codebase

```
        ┌──────────────────────────┐
        │  Live / credentialed     │  ~unverifiable here; CI gated by markers
        ├──────────────────────────┤
        │  Integration (real store │  ToolExecutor, TraceStore, create_app, CLI
        │  + real chokepoint)      │
        ├──────────────────────────┤
        │  Security (adversarial)  │  forgery, secrets, trust, auth
        ├──────────────────────────┤
        │  Unit (incl. negatives)  │  verifiers, sanitisers, classifiers
        └──────────────────────────┘
```

The project's weakness is not unit coverage (734 test files is substantial) — it is that **the security class is thin at the seams between components**. Every P0 in this assessment is an inter-component failure that each component's unit tests pass. Tests must be written at the **seam**.

---

## 5. What must be tested that currently is not

| Gap | Why it shipped |
|---|---|
| `memory index` → recallability | `tests/cli/test_memory_cmd.py` asserts only that the command succeeds |
| Forged bus event | No test publishes outside `ToolExecutor` |
| Serialiser forgery | Tests construct legitimate results only |
| Plaintext-at-rest | `test_credentials` asserts mode, not content, and only on POSIX semantics |
| `CONNECTED` truthfulness | Tests assert status setting, not that it reflects reality |
| Webhook reply content | Signature tested; reply path not |
| STT actual transcription | `health()` tested (returns True), not `transcribe()` |
| Async execution | Not executed at all |

**Principle for new tests:** assert the *observable outcome the user depends on*, not the internal flag that is supposed to produce it.

---

## 6. CI alignment

`ci.yml` already does the right things: ruff lint + format, maturin develop, `pytest -n auto -m "not live and not cloud and not hub"`, coverage upload, Python 3.11/3.12 matrix, separate Windows lane. `security-sast.yml` runs Bandit high/high, Python lock audit, `cargo audit`.

**Gaps to close in CI:**

1. Add the **C5 forgery** and **serialiser forgery** tests to the default lane (they are the highest-value security tests and currently do not exist).
2. Add a Windows security lane that asserts DACL (the current Windows lane covers hardware/CLI/daemon, not permissions).
3. Fail the build if `resolve_verification` is bypassed — e.g. a grep-based check that `VerificationStatus.VERIFIED` is only constructed inside `core/verification.py` and registered verifiers.

---

## 7. Definition of a trustworthy test result

A test result is trustworthy only when:

1. The suite **completes** (no hang).
2. Zero **collection errors**.
3. Zero tests **silently skipped** due to missing plugins (distinguish "skipped by marker" from "not executed").
4. Every failure is **classified** as product defect or environment, with evidence.
5. The security class is **non-empty and passing** for every phase that touched a trust boundary.

Until (1)–(5) hold, no release claim can be substantiated — which is exactly the standard this assessment applied to the code itself.
