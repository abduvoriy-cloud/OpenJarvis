# JARVIS — Implementation Phases

**Purpose.** Executable phase definitions. Each phase states scope, files, dependencies, steps, the four test classes required (unit / integration / security / regression), acceptance criteria, and the completion report to produce.

**Rules of engagement**

- A phase is **not complete** until its security tests pass — not just its functional tests.
- Every phase must leave the tree buildable and the subset it touches green.
- No phase may introduce a `verified` status that `resolve_verification` did not produce.
- Worktree hygiene: this assessment produced **zero** repository changes. Implementers should branch from `debe666` and commit atomically per phase.

---

## Phase 0 — Test baseline repair (prerequisite)

**Scope.** Make the suite actually run so later phases can prove anything.

| | |
|---|---|
| **Files** | `pyproject.toml` (dev extras already declare them), CI unchanged |
| **Deps** | none |
| **Steps** | 1. Install `respx`, `pytest-asyncio`, `pytest-xdist`, `pytest-cov`, `maturin` into the dev venv. 2. Set `asyncio_mode = "strict"` (or `auto`) in `[tool.pytest.ini_options]`. 3. Fix `tests/server/conftest.py:51` temp-dir permission assumption. 4. Re-run the full suite. |
| **Unit** | n/a |
| **Integration** | Full-suite run completes without hanging. |
| **Security** | Confirm async security tests (guardrails) actually execute and pass. |
| **Regression** | Document the honest failure count before/after. |
| **Acceptance** | 0 collection errors; async tests run; a defensible pass/fail total exists. |
| **Report** | Baseline table: collected / passed / failed / skipped, with environmental failures separated from product defects. |

---

## Phase 1 — Honest verification baseline

**Scope.** Stop over-claiming immediately, before building the receipt machinery.

| | |
|---|---|
| **Files** | `core/verification.py` (new `resolve_verification`), `cli/ask.py:52`, `tools/_stubs.py:670`, `server/routes.py:72`, `server/agent_manager_routes.py:901`, `workflow/engine.py:533` |
| **Deps** | Phase 0 |
| **Steps** | 1. Add `resolve_verification(result, *, receipt=None) -> VerificationResult` returning `not_verified` unless a trusted receipt is present. 2. Route all five serialisers through it. 3. Leave `file_write` producing its receipt (it already does). |
| **Unit** | Matrix over resolver: forged / honest / malformed / negative / wrong-typed / empty verifier / blank verifier. |
| **Integration** | Real `file_write` through `ToolExecutor` → resolvable if receipt wired; otherwise honest `not_verified`. |
| **Security** | `serializer_probe.py` equivalent: forged result → `not_verified` on **all five** surfaces. |
| **Regression** | Existing trace fixtures load; UI/API schemas unchanged in shape. |
| **Acceptance** | No surface emits `verified` for a constructed result. |
| **Report** | Before/after table of the five serialisers against the forged fixture. |

---

## Phase 2 — Executor-bound attestation

**Scope.** Make the event bus unable to attest work that did not happen.

| | |
|---|---|
| **Files** | `core/events.py:163-260`, `tools/_stubs.py::ToolExecutor.execute`, `traces/collector.py` |
| **Deps** | Phase 1 |
| **Steps** | 1. Mint a per-execution nonce in `ToolExecutor.execute`. 2. Include it in `TOOL_CALL_END`. 3. Collector rejects attested events lacking a valid nonce. 4. Clear the nonce after completion (already partially at `events.py:260`). |
| **Unit** | Forge via publisher (no nonce) → rejected. Honest path → accepted. Nonce replay → rejected. |
| **Integration** | End-to-end `file_write` trace still records `verified`. |
| **Security** | Re-run the C5 forgery probe: expect `not_verified`/rejected. |
| **Regression** | Trace replay of historical fixtures without nonces still loads (as `not_verified`). |
| **Acceptance** | C5 forgery no longer persists as `verified`; HMAC remains valid for honest events. |
| **Report** | Probe transcript showing forged vs honest outcomes. |

---

## Phase 3 — Secret storage

**Scope.** No plaintext secrets; real filesystem protection on Windows.

| | |
|---|---|
| **Files** | `core/credentials.py:141-175`, `security/file_utils.py`, `cli/vault_cmd.py:18-34` |
| **Deps** | independent of 1–2 |
| **Steps** | 1. Add an OS-backed protector (DPAPI via `ctypes` on Windows; Keychain/Secret Service elsewhere) with a documented fallback that **fails closed**. 2. Replace `os.chmod`-only with platform DACL application on Windows. 3. Migrate existing plaintext `credentials.toml` on first read. 4. Re-point `vault` at the same primitive. |
| **Unit** | save→read round-trip; ciphertext contains no secret; missing protector → explicit error. |
| **Integration** | `inject_credentials` populates env correctly from encrypted store. |
| **Security** | On-disk file does not contain the literal secret; `icacls` shows owner-only; migration preserves values. |
| **Regression** | Existing tests `test_credentials`, `test_file_permissions` pass **on Windows** (they fail today). |
| **Acceptance** | All three security checks pass on Windows and POSIX. |
| **Report** | `icacls` output + on-disk grep for the probe secret showing no match. |

---

## Phase 4 — Memory trust parity

**Scope.** Fix the writer, restore the documented workflow.

| | |
|---|---|
| **Files** | `cli/memory_cmd.py:99-123`, new shared writer helper, `tools/storage_tools.py:23-48` (reuse classifier), `connectors/pipeline.py:199-304` |
| **Deps** | independent |
| **Steps** | 1. Extract the trust classifier into a shared helper. 2. CLI and connector pipeline call it. 3. Add a backfill/re-index command for legacy docs. 4. C4: log, don't swallow, backend construction errors. |
| **Unit** | Classifier: clean → `TRUST_AUTO`; poisoned → `TRUST_UNTRUSTED`; exception → `TRUST_UNTRUSTED`. |
| **Integration** | `memory index` → retrieve → `filter_trusted_results` returns the chunk. Poisoned doc excluded. |
| **Security** | A document containing an injection payload is tagged untrusted and **not** injected. |
| **Regression** | Existing memory tests (269) still pass; `tests/cli/test_memory_cmd.py` strengthened to assert recallability. |
| **Acceptance** | `mem_trust3.py` probe: `hits after filter: 1`. |
| **Report** | Probe output + before/after injection check. |

---

## Phase 5 — Verification coverage

**Scope.** Expand from 1 to ≥8 consequential verified tools.

| | |
|---|---|
| **Files** | per tool; `core/verification.py` registration |
| **Deps** | Phase 2 |
| **Steps** | Ordered: `apply_patch`, `git_commit`, `shell_exec` (exit code + stdout digest), `http_request` (status + body digest), `browser_navigate`/`browser_extract` (DOM hash), `memory_store`/`memory_index` (read-back), `channel_send` (delivery receipt). |
| **Unit** | Per tool: affirmative + forced-failure. |
| **Integration** | Through `ToolExecutor` with receipt. |
| **Security** | A tool that fails silently must not verify; a tool returning success without evidence must not verify. |
| **Regression** | Tools with no verifier still honestly report `not_verified`. |
| **Acceptance** | `tool_verif.py` count ≥ 8; every new verifier has a negative test. |
| **Report** | Tool × verifier matrix with evidence keys. |

---

## Phase 6 — Voice truthfulness

| | |
|---|---|
| **Files** | `speech/faster_whisper.py:82-178`, `speech/_discovery.py:81`, `core/config.py` (`SpeechConfig.device`), `cli/doctor_cmd.py:320-352` |
| **Deps** | independent |
| **Steps** | 1. Try CUDA, fall back to CPU on missing libs. 2. `health()` does a probe transcribe (or checks lib presence). 3. `doctor` reports the actual device in use. |
| **Unit** | Device selection with CUDA reported but libs absent → CPU. |
| **Integration** | `transcribe(synthetic.wav)` succeeds on this machine. |
| **Security** | n/a (no boundary change) — but assert no audio leaves the device on the local path. |
| **Regression** | TTS/playback unaffected. |
| **Acceptance** | Voice loop works on the RTX 2050 box; `doctor` no longer says "ready" when it is not. |
| **Report** | Transcript of a synthetic WAV + `doctor` output. |

---

## Phase 7 — Channel honesty and webhook replies

| | |
|---|---|
| **Files** | `server/channel_bridge.py:266-286`, `cli/serve.py:769-775`, `channels/discord_channel.py:91`, `slack.py:70-83`, `whatsapp_baileys.py:128-154`, `.github/workflows/*` (bridge compile step) |
| **Deps** | independent |
| **Steps** | 1. Wire a real agent into `ChannelBridge`; add `on_message`. 2. Introduce `DEGRADED`/`SEND_ONLY` statuses and surface them in `jarvis channel status`. 3. Windows-safe npm invocation; CI compiles the Baileys bridge. |
| **Unit** | Status transitions: fake token → not `CONNECTED`. |
| **Integration** | Signed webhook → agent reply (not canned error). |
| **Security** | Re-confirm signature verification still fails closed after changes. |
| **Regression** | Telegram live path unchanged. |
| **Acceptance** | No channel reports `CONNECTED` without a live connection; webhook replies are agent-generated. |
| **Report** | Status matrix per channel + webhook reply transcript. |

---

## Phase 8 — Security hardening

| | |
|---|---|
| **Files** | `tools/code_interpreter.py`, `tools/docker_shell_exec.py:94`, `core/config.py:1444`, `security/subprocess_sandbox.py`, `server/app.py` (bind safety) |
| **Deps** | Phases 1–3 |
| **Steps** | 1. `requires_confirmation=True` on interpreter + docker. 2. Honour or remove `enforce_tool_confirmation`. 3. Platform guards on subprocess sandbox. 4. Move bind-safety into `create_app`. 5. Document the format-string hole and the Windows rlimit gap. |
| **Unit** | Non-interactive interpreter → refused. Off-host bind without key → refused at `create_app`. |
| **Integration** | Interactive confirm path still works. |
| **Security** | `sandbox_probe2.py` behaviour documented; no *new* escape path introduced. |
| **Regression** | Existing tool tests pass. |
| **Acceptance** | Confirmation enforced on all arbitrary-execution tools. |
| **Report** | Confirmation-gate matrix per tool. |

---

## Phase 9 — Documentation and DX

| | |
|---|---|
| **Files** | `docs/architecture/speech.md` (new), `docs/architecture/connectors.md` (new), `docs/architecture/memory.md` (correct), dev-bootstrap doc, remove `extractor.py.bak` |
| **Deps** | all prior |
| **Steps** | Write the two missing architecture docs; correct `memory.md` to reflect fact-extraction vs retrieval split; document dev setup; clean untracked artefacts (with user approval). |
| **Acceptance** | Every subsystem with ≥10 modules has an architecture doc; no doc describes a package it does not own. |
| **Report** | Doc coverage table. |

---

## Completion report template

Each phase closes with:

```markdown
## Phase N — <name>
Status: COMPLETE | PARTIAL | BLOCKED
Files changed: <list>
Tests: unit X/X · integration Y/Y · security Z/Z · regression regressions=none
Acceptance criteria: <each, met/unmet, evidence>
Probe transcript: <command + output>
Residual risk: <what remains>
Follow-ups: <new tasks>
```

---

## Dependency map

```
Phase 0 ── Phase 1 ── Phase 2 ── Phase 5
                 └─── Phase 8 (also needs 3)

Phase 3 ────────────── Phase 8       (independent start)
Phase 4 ────────────── Phase 9       (independent start)
Phase 6 ────────────── Phase 9       (independent start)
Phase 7 ────────────── Phase 9       (independent start)
```

Phases **3, 4, 6, 7** can start immediately and in parallel with Phase 1. Phase 9 must follow the documentation-relevant phases.
