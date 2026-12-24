# JARVIS — Gap Analysis

**Scope.** Every gap found in this assessment, with severity, evidence, the change required, dependencies, and how to verify the fix. Tasks are classified **P0–P3**.

**Severity scale**

| Level | Meaning |
|---|---|
| **P0** | Trust failure or silent data/privacy breach. Blocks any production or shared deployment. |
| **P1** | Core documented feature is broken or unusable out of the box. Blocks the primary use case. |
| **P2** | Feature incomplete, misleading, or platform-broken. Degrades but does not block. |
| **P3** | Polish, documentation, or developer-experience gap. |

**This file is the task register.** The phased execution plan is in `JARVIS_IMPLEMENTATION_PHASES.md`; the ordered narrative is in `JARVIS_FULL_ROADMAP.md`.

---

## P0 — Trust failures

### P0-1 · Auditic verification can be forged (C5)

| Field | Detail |
|---|---|
| **Module / file** | `core/events.py:163` (`_tool_executor_event_publisher`), `traces/store.py`, `traces/collector.py` |
| **Current state** | Any code running inside a trace can call the event publisher and emit an attested `TOOL_CALL_END` with a valid provenance HMAC. No `ToolExecutor`, no actual work. Persists and reloads as `verified`. |
| **Required change** | Make attestation a capability of `ToolExecutor` only — e.g. a per-execution nonce minted in the executor and echoed in the event, rejected by the collector if absent. Alternatively, have the collector *derive* verification from a signed executor receipt rather than trusting event fields. |
| **Dependencies** | Must land with P0-13 (central resolver). |
| **Risks** | Changing the event schema breaks trace replay; needs a migration path for existing traces. |
| **Acceptance criteria** | A forged `TOOL_CALL_END` published outside `ToolExecutor.execute` is rejected or recorded as `NOT_VERIFIED`; an honest one still records `verified`. |
| **Tests** | Unit: forge via publisher → expect rejection. Integration: real `file_write` still verifies. Regression: existing trace fixtures still load. |
| **Verification** | Re-run the C5 probe (`%TEMP%\opencode\v4_c5c.py`); expect `status != verified`. |
| **Independently developable?** | No — shares `core/verification.py` with P0-13. |

### P0-2 · Five serialisers accept a forged `VerificationResult`

| Field | Detail |
|---|---|
| **Module / file** | `server/routes.py:72`, `tools/_stubs.py:670`, `cli/ask.py:52`, `server/agent_manager_routes.py:901`, `workflow/engine.py:533` |
| **Current state** | All five pass `status`/`verifier`/`evidence` through from a constructed `ToolResult` unchanged. Probe confirms a forged `verified` + `file_write.read_back` survives every surface. Evidence filtering to bools is present but does not validate *authenticity*. |
| **Required change** | Route every surface through one `resolve_verification(result) -> VerificationResult` that only returns `verified` when backed by a trusted receipt (P0-13). Serialisers must never trust the incoming object. |
| **Dependencies** | P0-1, P0-13. |
| **Risks** | Over-strict resolution could downgrade legitimate `file_write` verifications; covered by tests. |
| **Acceptance criteria** | Forged in-memory result → `not_verified` on all five surfaces. Real `file_write` → `verified` on all five. |
| **Tests** | Parameterised unit test over the five serialisers with (a) forged, (b) legitimate, (c) malformed input. |
| **Verification** | Re-run `%TEMP%\opencode\serializer_probe.py`; expect `not_verified` throughout. |
| **Independently developable?** | After P0-13. |

### P0-3 · Verification coverage is 1 of 56 tools

| Field | Detail |
|---|---|
| **Module / file** | `tools/` (55 tools), `core/verification.py` |
| **Current state** | Only `file_write` declares a verifier (`file_write.read_back`). `shell_exec`, `git_commit`, `apply_patch`, `browser_*`, `code_interpreter`, `channel_send`, `image_generate`, `memory_*` all return `NOT_VERIFIED`. |
| **Required change** | Add per-tool read-back/observation verifiers with explicit evidence keys, in dependency order: filesystem (`file_write` ✔, `apply_patch`, `git_commit`), process (`shell_exec` exit code + output digest), network (`http_request`, `browser_*`), memory (`memory_store`, `memory_index`). Each registers via `_register_builtin_verifier`. |
| **Dependencies** | P0-13 (resolver) for the gate; each tool independent. |
| **Risks** | Bad verifiers are worse than none — a verifier that returns true without evidence creates false confidence. Every one needs a negative test. |
| **Acceptance criteria** | Each newly verified tool has ≥1 affirmative and ≥1 negative test; failure or absent evidence yields `verification_failed`/`not_verified`, never `verified`. |
| **Tests** | Unit per tool (success + forced failure). Integration through `ToolExecutor`. |
| **Verification** | Re-run `%TEMP%\opencode\tool_verif.py`; count rises with each task. |
| **Independently developable?** | Yes — one tool per task, fully parallel. |

### P0-4 · Credentials stored in plaintext

| Field | Detail |
|---|---|
| **Module / file** | `core/credentials.py:141-175`, `security/file_utils.py` |
| **Current state** | TOML written via `secure_write_text(..., mode=0o600)`; no encryption. Verified plaintext `TAVILY_API_KEY`. `icacls` shows only inherited ACEs. |
| **Required change** | Encrypt at rest (DPAPI on Windows via `ctypes`/`CryptProtectData`, Keychain on macOS, Secret Service on Linux), or delegate to the OS keyring. If encryption is unavailable, **fail closed** rather than silently writing plaintext. |
| **Dependencies** | None — independently developable. |
| **Risks** | Migration of existing plaintext files; must not lose keys. Needs a documented migration that re-encrypts in place. |
| **Acceptance criteria** | No plaintext secret on disk after save; existing files migrate; `get_credential` still returns the value; missing-backend → explicit error, not plaintext. |
| **Tests** | Unit: save→read round-trip; assert bytes on disk do not contain the secret. Integration: `inject_credentials` into env still works. |
| **Verification** | Save a probe credential, `Select-String` the file for the literal secret → expect no match. |
| **Independently developable?** | Yes — highest-priority standalone task. |

### P0-5 · `chmod`-based permissions are inert on Windows

| Field | Detail |
|---|---|
| **Module / file** | `security/file_utils.py` (`secure_mkdir`, `secure_create`, `secure_write_text`) |
| **Current state** | Uses `os.chmod` exclusively. On Windows this does not set a DACL; a file intended `0600` is `0666`. Reproduced: `assert 511 == 448`, `assert '0o666' == '0o600'`. |
| **Required change** | On Windows, apply an explicit restrictive DACL (owner-only) via `ctypes`/`pywin32`; keep `chmod` for POSIX. Document the platform split. |
| **Dependencies** | P0-4 (same files) — sequence together. |
| **Risks** | Incorrect DACL can lock the user out of their own config; needs a safe fallback and a test that reopens the file. |
| **Acceptance criteria** | On Windows, secured files deny non-owner access; the owning user can still read/write; POSIX behaviour unchanged. |
| **Tests** | Windows-only test asserting DACL, converting the currently failing `test_file_permissions`/`test_credentials` into passing tests. |
| **Verification** | `icacls` on a secured file shows owner-only, not `(I)(F)` for Everyone. |
| **Independently developable?** | Yes. |

### P0-6 · `jarvis vault` unusable; key protected only by inert chmod

| Field | Detail |
|---|---|
| **Module / file** | `cli/vault_cmd.py:18-34` |
| **Current state** | Requires `cryptography.fernet`; module not installed → `ImportError`. `.vault_key` written then protected by `.chmod(0o600)` (inert on Windows). |
| **Required change** | Either make `cryptography` a hard dependency of the vault command with a clear failure, or route the vault key through the same OS-backed protection as P0-4. Never store the key beside the ciphertext with only a chmod. |
| **Dependencies** | P0-4 (shared secret-storage decision). |
| **Acceptance criteria** | `jarvis vault set/get/list` works; key is OS-protected; absence of the crypto backend produces an actionable error, not a traceback. |
| **Tests** | CLI round-trip test; failure-path test with backend absent. |
| **Verification** | `jarvis vault set k v && jarvis vault get k` returns `v`. |
| **Independently developable?** | After P0-4. |

### P0-7 · `jarvis memory index` produces memories that are never recalled

| Field | Detail |
|---|---|
| **Module / file** | `cli/memory_cmd.py:99-103,120-123`; consumer `tools/storage/context.py:76` |
| **Current state** | CLI writes chunk metadata `{offset,index}` with no `trust`; every recall path filters `allow_legacy=False`. Reproduced: raw 1 hit → filtered 0. The documented "index then ask" workflow silently returns nothing. |
| **Required change** | Have the CLI write `trust` using the same classifier as `tools/storage_tools.py:23-48` (`TRUST_AUTO` when the injection scan is clean, else `TRUST_UNTRUSTED`). Add a shared writer helper so CLI and tools cannot diverge again. |
| **Dependencies** | None — independently developable, high value. |
| **Risks** | Legacy indexed data still lacks `trust`; needs a re-index path or a one-time backfill. |
| **Acceptance criteria** | After `jarvis memory index <file>`, `jarvis ask` retrieves and injects the content; a poisoned document is tagged untrusted and excluded. |
| **Tests** | CLI test asserting the indexed doc is **recallable** (the current test only asserts the command succeeds — this is why the bug shipped). |
| **Verification** | Re-run `%TEMP%\opencode\mem_trust3.py`; expect `hits after filter: 1`. |
| **Independently developable?** | Yes. |

### P0-8 · TraceStore lacks transactional integrity

| Field | Detail |
|---|---|
| **Module / file** | `traces/store.py:627,718` |
| **Current state** | `journal_mode=WAL` only. No `PRAGMA foreign_keys=ON`, no explicit `BEGIN`, no `rollback`. A multi-statement save can leave a partial trace. |
| **Required change** | Enable FK enforcement; wrap `save` in an explicit transaction with rollback on failure; add integrity tests. |
| **Dependencies** | P0-1/P0-13 (same write path) — coordinate. |
| **Acceptance criteria** | A forced mid-save failure leaves zero partial rows; FK violations are rejected. |
| **Tests** | Inject an exception between step inserts; assert atomicity. |
| **Independently developable?** | Yes, but merge conflicts with P0-1 → sequence. |

### P0-9 · No central `resolve_verification`

| Field | Detail |
|---|---|
| **Module / file** | *(absent)* — should live in `core/verification.py` |
| **Current state** | Full-tree search: zero hits. `normalize_verification_result` normalises a *claimed* result, but nothing re-derives truth from evidence, and it is wired only into `file_write`. |
| **Required change** | Add `resolve_verification(result, *, receipt=None)` that is the **only** path to `verified`. Every producer and consumer calls it. This is the keystone task. |
| **Dependencies** | P0-1 (needs a trustworthy receipt). |
| **Acceptance criteria** | `verified` is unreachable except through `resolve_verification` with a valid receipt; static check or test enforces it. |
| **Tests** | Unit matrix: forged / honest / malformed / negative evidence / wrong type / empty verifier. |
| **Verification** | Grep: no code path sets `VerificationStatus.VERIFIED` outside the resolver and registered verifiers. |
| **Independently developable?** | **No — critical path.** Blocks P0-1, P0-2, P0-3. |

---

## P1 — Core feature broken out of the box

### P1-1 · Local STT selects a backend it cannot run

| Field | Detail |
|---|---|
| **Module / file** | `speech/faster_whisper.py:82-178`, `core/config.py` (`SpeechConfig.device="auto"`), `speech/_discovery.py:81` |
| **Current state** | `device="auto"` → CUDA (RTX 2050 visible); no `cublas64_12.dll` → every `transcribe()` raises. `health()` only constructs the model, so discovery and `doctor` report ready. CPU works. |
| **Required change** | Probe-transcribe in `health()` (or attempt CUDA then fall back to CPU automatically); default `device` to a value that works when CUDA libs are absent; surface the fallback in `doctor`. |
| **Dependencies** | None. |
| **Acceptance criteria** | On a CUDA-capable box without CUDA runtime, STT transcribes on CPU; `doctor` reflects reality. |
| **Tests** | Unit: force device selection with CUDA reported but libs absent → CPU chosen. Integration: transcribe a synthetic WAV. |
| **Verification** | `get_speech_backend(cfg).transcribe(wav)` succeeds on this machine. |
| **Independently developable?** | Yes. |

### P1-2 · Inbound webhook channels always reply with an error

| Field | Detail |
|---|---|
| **Module / file** | `server/channel_bridge.py:266-286`, `cli/serve.py:769-775` |
| **Current state** | `ChannelBridge(system=None)`; no other agent path → `"Sorry, I couldn't process that right now."` Reproduced. Signature verification is correct, so messages are authenticated then discarded. |
| **Required change** | Wire a real agent/system into the bridge at construction, or give `ChannelBridge` an agent fallback. Also give it `on_message` so post-wrap routing works. |
| **Dependencies** | None. |
| **Acceptance criteria** | A valid inbound webhook produces an agent-generated reply, not the canned error. |
| **Tests** | Integration: post a signed payload → assert reply text is not the canned error. |
| **Verification** | Direct `ChannelBridge.handle_incoming` probe with a stub agent returns agent output. |
| **Independently developable?** | Yes. |

### P1-3 · `file_write` denies all paths by default

| Field | Detail |
|---|---|
| **Module / file** | `tools/_paths.py:31-41`, `core/config.py:1455` |
| **Current state** | `security.allowed_dirs=[]` → every write denied. Fail-closed is correct, but the product is unusable without config and the sole verifiable tool never runs. |
| **Required change** | Ship a sane default (a scoped workspace dir) or make `jarvis init` prompt for one; keep `[]` meaning deny. Document it prominently. |
| **Dependencies** | None. |
| **Acceptance criteria** | Fresh install with an initialised config can write inside the workspace; outside remains denied. |
| **Tests** | Allowlist hit/miss; default-init behaviour. |
| **Independently developable?** | Yes. |

### P1-4 · `hybrid` memory backend cannot be constructed; `bm25` violates the contract

| Field | Detail |
|---|---|
| **Module / file** | `tools/storage/hybrid.py:70`, `tools/storage/bm25.py:21` |
| **Current state** | `MemoryRegistry.create("hybrid")` → `TypeError: missing 'sparse' and 'dense'`. `bm25.delete()/clear()` → `AttributeError`. |
| **Required change** | Give `hybrid` a factory that builds its sub-backends from config; add `delete`/`clear` to the BM25 binding or degrade explicitly. |
| **Dependencies** | None. |
| **Acceptance criteria** | `hybrid` constructs and retrieves; `bm25` satisfies `MemoryBackend`. |
| **Tests** | Contract test run against every registered backend. |
| **Independently developable?** | Yes. |

---

## P2 — Incomplete, misleading, or platform-broken

| ID | Issue | File | Required change |
|---|---|---|---|
| P2-1 | `CONNECTED` returned with fake token and missing SDK | `channels/discord_channel.py:91`, `slack.py:70-83` | Distinguish `CONNECTED` (live socket) from `SEND_ONLY`/`DEGRADED`; surface in `jarvis channel status` |
| P2-2 | WhatsApp Baileys cannot start on Windows; no `dist/` ships | `channels/whatsapp_baileys.py:128-154`, bridge dir | Add a CI compile step; use `npm.cmd` on Windows; catch `OSError` not just `RuntimeError` |
| P2-3 | `code_interpreter` skips confirmation and POSIX rlimits on Windows | `tools/code_interpreter.py:105-114,193-194` | Add `requires_confirmation`; document reduced isolation on Windows or use Job Objects |
| P2-4 | `docker_shell_exec` skips confirmation | `tools/docker_shell_exec.py:94` | Set `requires_confirmation=True` |
| P2-5 | `security.enforce_tool_confirmation` is dead config | `core/config.py:1444` | Either honour it or remove it; dead security knobs erode trust |
| P2-6 | Local STT unreachable from the agent | `tools/audio_tool.py:107-121` | Route `provider="local"` to `get_speech_backend` |
| P2-7 | `subprocess_sandbox` POSIX-only, unused | `security/subprocess_sandbox.py:65,105` | Add `os.name` guards and a Windows path, or mark unsupported and remove claims |
| P2-8 | Sessions: `consolidate` truncates, `decay` never called | `sessions/session.py:237-287`, `server/session_store.py:177` | Implement real summarisation or document truncation; wire or delete `decay`/`expire_sessions` |
| P2-9 | No wake word / real VAD | `speech/voice_io.py` | Add VAD (silero) or document RMS limitation |
| P2-10 | `system/builder.py` builds no tools and never wires channels | `system/builder.py:490-507,207` | Wire channels and default tools for library/SDK use |
| P2-11 | `_get_memory_backend` swallows all errors → silent memory loss | `cli/ask.py:345-347` | Warn on construction failure instead of returning `None` |
| P2-12 | `tests/memory` cannot run without `--basetemp` | test harness | Fix temp-dir permission assumptions |

---

## P3 — Polish and developer experience

| ID | Issue | Required change |
|---|---|---|
| P3-1 | 5 declared dev deps not installed → 9 collection errors, ~71 phantom failures | Document or vendor a bootstrap; CI already installs them — **closed**: `[dependency-groups].dev` aligned with the `dev` extra, drift guarded by `tests/deployment/test_packaging.py` |
| P3-2 | No architecture docs for `speech/`, `connectors/` | Add them — **closed**: `docs/architecture/speech.md`, `docs/architecture/connectors.md`, nav entries, 51 guard tests |
| P3-3 | `memory.md` documents retrieval but `memory/` is fact extraction | Correct or rename — **closed** |
| P3-4 | `extractor.py.bak` untracked in tree | Delete |
| P3-5 | `configs/default.toml`, `src.zip` untracked | Decide: commit or ignore — **closed**: ignored via root-anchored `/*.zip`, `*.bak`, `/configs/default.toml`, with 19 guard tests; nothing deleted |
| P3-6 | Errors `asyncio` test hygiene | `pytest-asyncio` in dev extras + explicit `asyncio_mode` — **closed**: `[dependency-groups].dev` now matches the `dev` extra, `asyncio_mode = "strict"` declared, drift guarded by `tests/deployment/test_packaging.py` |
| P3-7 | Hardcoded PostHog key in defaults | Move to build-time constant; document — **closed**: `DEFAULT_ANALYTICS_PROJECT_KEY`, `AnalyticsConfig.resolved_key()` host-bound (fail closed), `tests/analytics/test_project_key.py`, `docs/telemetry.md` |

**P3 status:** every item is closed except **P3-4** (`extractor.py.bak`
deletion), which is approval-gated — the file is now git-ignored via P3-5, and it
is byte-identical to commit `d97ddf7` apart from CRLF endings, so deleting it is
provably lossless and is a one-line action once authorised.

---

## Dependency graph (critical path)

```
P0-9 resolve_verification
   ├── P0-1 attestation can't be forged
   ├── P0-2 serialisers reject forgeries
   └── P0-3 coverage expansion  (per-tool, parallel after P0-9)

P0-4 encrypted credentials
   ├── P0-5 real DACLs
   └── P0-6 vault

Independent: P0-7 (memory trust), P0-8 (transactions),
             P1-1 (STT), P1-2 (webhooks), P1-3 (allowed_dirs),
             P1-4 (backends), all P2, all P3
```

**Parallelisable now (no dependencies):** P0-4, P0-7, P1-1, P1-2, P1-3, P1-4, all P2, all P3.
**Must be sequential:** P0-9 → P0-1 → P0-2 / P0-3; P0-4 → P0-5 → P0-6.
