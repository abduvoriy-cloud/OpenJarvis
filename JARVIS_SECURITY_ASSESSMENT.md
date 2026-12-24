# JARVIS — Security Assessment

**Date:** 2026-12-03 · **HEAD:** `debe666` · **Method:** source inspection + executed probes
**Read alongside:** [`docs/architecture/security.md`](docs/architecture/security.md) (describes intended design) and `JARVIS_GAP_ANALYSIS.md` (task register).

> This assessment records what the code **actually does**, including where it diverges from the documented design. All probes ran under `%TEMP%\opencode\`; nothing in the repository was modified.

---

## 1. Executive summary

The security architecture is **thoughtfully designed but unevenly enforced**. The scanner pipeline, guardrails wrapper, taint tracking, capability model, and SSRF protection are real and, where tested, behave correctly. The weaknesses are not in the design but at the **trust boundaries where design intent is not wired to execution**:

1. **Verification can be forged, and nothing re-derives truth.** A forged `TOOL_CALL_END` persists as `verified` with a valid HMAC, and all five presentation surfaces pass a forged in-memory result through unchanged. There is no `resolve_verification`. **This is the most serious finding.**
2. **Secrets are stored in plaintext** behind a `chmod` that does nothing on Windows.
3. **Memory trust is correct at read time but violated at write time by the documented CLI**, so the safety filter silently discards all CLI-indexed content.
4. **Default posture is fail-open in one dimension and fail-closed in another, inconsistently** — capabilities off by default, but file writes denied; confirmation correctly on, but `code_interpreter`/`docker_shell_exec` opt out.

The auth model is **better than it first appears**: loopback-only bind by default, a real `AuthMiddleware` that correctly returns 401 for absent/wrong tokens when a key is configured, and a bind-safety guard that refuses non-loopback without a key. The caveat is that auth is **opt-in** — a keyless loopback server is unauthenticated by design, which is defensible locally but must never be reached off-host.

---

## 2. What is genuinely well-built

| Control | Evidence |
|---|---|
| **Scanner pipeline** | `security/scanner.py`, `injection_scanner.py`, `guardrails.py` real; `GuardrailsEngine` wraps generate/stream post-hoc. |
| **Confirmation gate** | `tools/_stubs.py:440-450` refuses `requires_confirmation` tools when non-interactive. Verified with `shell_exec`. |
| **Auth when keyed** | `AuthMiddleware` → no header **401**, wrong token **401**, correct **200**. `/health` open. Docs/`/metrics`/`/v1`/`/api` gated. |
| **Bind safety** | `check_bind_safety` refuses `0.0.0.0` with empty key (`SystemExit`); allows loopback. Verified. |
| **Webhook signature verification** | Twilio, BlueBubbles, WhatsApp Cloud (`X-Hub-Signature-256`), SendBlue all fail closed; Twilio SDK absent → rejects rather than trusting. |
| **File-access policy** | `resolve_allowed_dirs` treats `[]` as deny-all. Verified: every write outside the allowlist is refused. |
| **Injection→trust classifier** | `tools/storage_tools.py:23-48` fails closed (exception → `TRUST_UNTRUSTED`). |
| **Verification normaliser** | `core/verification.py::normalize_verification_result` correctly downgrades negative evidence and never upgrades `NOT_VERIFIED`. Unit-tested (291 lines). |
| **Trace export sanitisation** | After a real store round-trip, the traces API and analyzer export strip `verifier` and `_trace_provenance`. |
| **Guardrails default** | `security.enabled=True`, `scan_input`/`scan_output` on, mode `redact`. |
| **Analytics default** | `AnalyticsConfig.enabled=False` (opt-in). Correct. |
| **SAST in CI** | Bandit `-lll -iii`, Python lock audit, `cargo audit`, gated on a completed security audit. |

---

## 3. P0 findings

### 3.1 Verification forgery survives to disk — **CRITICAL**

**Attack.** Code running inside a trace calls `EventBus._tool_executor_event_publisher()` and publishes `TOOL_CALL_START` + an attested `TOOL_CALL_END` claiming `file_write` verified with `content_read_back_matched: true`. No `ToolExecutor`, no file written.

**Result (reproduced):**

```
persisted trace_id: 6edb74a9352f47e6
  step verification: {'status': 'verified', 'evidence': {'content_read_back_matched': True}}
  DB row metadata  : {... "verifier": "file_write.read_back",
                      "_trace_provenance": "3f16ffb8…2aa62e" }
  DB row is HMAC signed: True
Did any file get written anywhere? NO
Does the stored trace assert file_write was VERIFIED? True
```

**Why it matters.** The HMAC proves *the event came from this process's bus*, not that *the tool ran*. Provenance and authenticity are conflated. Any agent, skill, or plugin with in-process code execution — which is the normal case — can manufacture an arbitrary audit trail. This defeats the entire verification feature.

**Root cause.** `core/events.py:163` exposes the publisher without binding it to a specific `ToolExecutor.execute` invocation, and `traces/collector.py` trusts event fields instead of deriving verification from a signed executor receipt.

**Fix.** P0-1 + P0-9: per-execution nonce minted in the executor; collector rejects events without it; single `resolve_verification` is the only path to `verified`.

---

### 3.2 All five serialisers pass a forged result through — **CRITICAL**

Forged `VerificationResult(status=verified, verifier="file_write.read_back", evidence={content_read_back_matched: True})` given to each surface:

| Surface | Output |
|---|---|
| `cli/ask.py::_tool_verification_payload` | `{"status":"verified","verifier":"file_write.read_back","evidence":{"content_read_back_matched":true}}` |
| `tools/_stubs.py::ToolExecutor._verification_event_payload` | identical |
| `server/routes.py::_serialize_tool_results` | `status: verified`, evidence intact |
| `server/agent_manager_routes.py::_managed_tool_outcome_summary` | `verification.status: verified` |
| `workflow/engine.py::_workflow_tool_result` | `verification_status=VERIFIED, verifier='file_write.read_back'` |

The serialisers *do* filter evidence to declared `bool` keys and blank the verifier when status is `NOT_VERIFIED` — good hygiene — but they never verify the claim's **origin**. An attacker who reaches any of these functions with a constructed `ToolResult` gets a `verified` badge in the UI, the API, the workflow engine, and the CLI.

**Fix.** P0-2: route all five through `resolve_verification`.

---

### 3.3 Verification coverage is 1 of 56 tools — **HIGH**

`inspect.getsource` over every registered tool: exactly one contains verification logic.

```
TOOLS THAT TOUCH VERIFICATION: 1
   file_write   verifiers=['file_write.read_back']
TOOLS WITH NO VERIFICATION CODE: 55
```

Consequence: `shell_exec`, `git_commit`, `apply_patch`, `browser_*`, `code_interpreter`, `channel_send`, `image_generate`, `memory_*` — every consequential action — is **unverifiable by construction**, even in a world with a perfect resolver. The verified surface of the product is currently one tool, and that tool is denied by default (`allowed_dirs=[]`).

---

### 3.4 Credentials at rest are plaintext — **HIGH**

`core/credentials.py:141-175` writes TOML with no encryption. Verified:

```
[web_search]
TAVILY_API_KEY = "tvly-SECRET-VALUE-123"
```

`icacls` shows only inherited `(I)(F)` ACEs for Everyone / Users / SYSTEM. There is no keyring, DPAPI, or Fernet. The `0o600` mode is a no-op on Windows (see 3.5). Default path is `C:\Users\i7\.freecode\native\data\openjarvis\credentials.toml` — an **externally influenced** directory, which also undermines any installer-pinned trust anchor.

---

### 3.5 `chmod`-based permissions are inert on Windows — **HIGH**

```
tests/security/test_file_permissions.py  assert 511 == 448      # 0777 vs 0700
tests/core/test_credentials.py           assert '0o666' == '0o600'
```

`security/file_utils.py` calls `os.chmod` and nothing else. On Windows this sets read-only, not a DACL. Every "secure" file — credentials, `.vault_key`, audit DB — is actually owner+Everyone readable.

---

### 3.6 `jarvis vault` cannot run — **MEDIUM-HIGH**

`cli/vault_cmd.py` imports `cryptography.fernet`; the module is not installed → `ImportError`. Even if installed, `.vault_key` is protected only by `.chmod(0o600)` (inert). So there is currently **no working encrypted secret store** in the product.

---

### 3.7 Memory trust gate discards all CLI-indexed content — **HIGH (availability + integrity)**

Writers that tag trust: `tools/storage_tools.py:100,336`, `agents/state_memory.py:46`.
Writers that do **not**: `cli/memory_cmd.py:99-123`, `connectors/pipeline.py:199,246,275,304`.

All readers filter `allow_legacy=False` (`context.py:76`). Reproduced:

```
A. raw retrieve('codename') → hits: 1  metadata: {'index': 0, 'offset': 0}
B. after filter_trusted_results → hits after filter: 0
VERDICT: SILENTLY DROPPED -> zero context injected
```

This is fail-closed (safe direction — no untrusted content is injected) but it fails **silently**, so the documented knowledge-base workflow appears to work and quietly does nothing. The security property is intact; the product promise is not.

---

### 3.8 TraceStore has no transactional integrity — **MEDIUM**

No `PRAGMA foreign_keys=ON`, no `BEGIN`, no `rollback`. A failure mid-save can leave a partial trace — which in an audit system means an incomplete record that still loads.

---

## 4. P1 / P2 findings

| ID | Finding | Severity | Evidence |
|---|---|---|---|
| S-1 | `code_interpreter` skips confirmation; declares `required_capabilities=[]` | **HIGH** | `spec.required_capabilities == []`, `requires_confirmation == False` |
| S-2 | Format-string dunder access evades AST validator | **MEDIUM** | `'{0.__class__.__base__.__subclasses__}'.format(1)` succeeds, prints the bound method. `mro()`, `dir()`, `type()`, `object()`, `format_map` allowed. **No RCE achieved** — the hole leaks class names/reprs but cannot chain to a callable via `format`. |
| S-3 | No CPU/AS/FSIZE rlimits on Windows for code interpreter | **MEDIUM** | `preexec_fn=_child_limits if os.name == "posix" else None` |
| S-4 | `docker_shell_exec` skips confirmation | **MEDIUM** | `requires_confirmation=False` |
| S-5 | Capabilities off by default → policy check skipped entirely | **MEDIUM** | `capabilities.enabled=False`, `default_deny=False`; `_stubs.py:378` skipped |
| S-6 | `enforce_tool_confirmation` is dead config | **MEDIUM** | defined `config.py:1444`, templated `:2484`, never read |
| S-7 | `CONNECTED` reported with fake token / absent SDK | **MEDIUM** | Discord & Slack `connect()` → `CONNECTED` |
| S-8 | WhatsApp bridge `npm` invocation fails on Windows; exception escapes | **LOW-MEDIUM** | `FileNotFoundError` (npm vs npm.CMD) not caught by `except RuntimeError` |
| S-9 | `subprocess_sandbox` POSIX-only, unreferenced | **LOW** | `os.setsid`/`killpg`, no `os.name` guard, zero production callers |
| S-10 | Hardcoded PostHog key + IP host in defaults | **LOW** | `config.py:1226-1227`; analytics disabled by default |
| S-11 | `_get_memory_backend` swallows all errors | **LOW** | silent memory loss on misconfiguration |
| S-12 | Audit/verification metadata leaks for in-memory objects | **LOW** | stripped only after a store round-trip |

---

## 5. Auth model — corrected assessment

An earlier reading concluded the API was "fully open by default". That is **inaccurate** and is corrected here.

**Actual behaviour**

| Condition | Result |
|---|---|
| `api_key=""` (default), bind `127.0.0.1` (default) | No auth middleware. All endpoints 200. **By design** — local single-user. |
| `api_key=""`, bind anything non-loopback | `check_bind_safety` → `SystemExit` at CLI startup. **Refused.** |
| `api_key` set | `AuthMiddleware` installed. `/v1`, `/api`, `/metrics`, `/openapi.json`, `/docs` require `Bearer`. |
| `api_key` set, no/wrong token | **401** |
| `api_key` set, correct token | **200** |
| `/health` | Always open (liveness) |
| `/webhooks/*` | Exempt from middleware, protected by per-channel signature verification |

**Residual risk.** Auth is opt-in, and `create_app(api_key="")` used **programmatically** (not via `jarvis serve`) bypasses `check_bind_safety` entirely — an embedder can construct a server on `0.0.0.0` with no key. Recommendation: move the bind-safety assertion into `create_app` (or `uvicorn` startup) so it cannot be bypassed by skipping the CLI. This is a **P1 hardening**, not a P0 breach.

---

## 6. Privacy posture

| Aspect | Finding |
|---|---|
| **Analytics** | `enabled=False` by default — correct. But `posthog` is a **core** dependency and the host/key ship in defaults. Consent gate exists (`_analytics_consent.py`). |
| **Cloud leakage warning** | `security/data_boundary_audit.py:854-889` warns when `context_from_memory` + cloud provider. Advisable, not enforced. |
| **Memory contents to cloud** | Facts are injected into system prompts; if the engine is cloud, memories leave the device. Warning exists; no hard block. |
| **Per-user isolation** | **Absent.** No `user_id`/`tenant`/`owner`/`namespace` in the fact store, service, or SQLite backend. All memories are global to the install. |
| **Erasure** | `delete(doc_id)`/`clear()` only — no forget-by-query, no TTL. |
| **Config dir** | `C:\Users\i7\.freecode\native\data\openjarvis` — externally influenced; conflicts with a pinned trust anchor. |

---

## 7. Components requiring independent security review

| Component | Why |
|---|---|
| `core/verification.py` + `traces/store.py` | Integrity chain; the C5 forgery lives across both. A local fix is not sufficient — the receipt design needs external review. |
| `core/credentials.py` + `security/file_utils.py` | Secret storage and OS permission model; platform-specific correctness cannot be self-certified. |
| `server/auth_middleware.py` | Auth boundary; needs review of the opt-in model and programmatic `create_app` bypass. |
| `tools/code_interpreter.py` | Executes model-authored code; the format-string hole shows the AST validator is not a security boundary. Treat as "no sandbox on Windows" until reviewed. |
| `security/subprocess_sandbox.py` | Claims isolation, does not provide it on Windows. |
| `channels/*` webhook verifiers | Signature verification is correct today; any change is high-risk. |

---

## 8. Security verdict

**Not production-ready for shared or multi-user deployment.** Three independent trust failures (forged verification, plaintext secrets, inert file permissions) each individually justify blocking. For **single-user, loopback-only, local-model** use, the posture is defensible: file writes are denied by default, shell requires confirmation, capabilities can be enabled, and the auth model correctly refuses off-host binding without a key.

**Remediation order:** `P0-4 → P0-5 → P0-6` (secrets, independently testable) in parallel with `P0-9 → P0-1 → P0-2` (verification, sequential). `P0-7` (memory trust) is independent and high-value. Do not ship a "verified" badge to users until P0-9, P0-1, and P0-2 have landed together — a partially-fixed verification chain is more dangerous than an honest `NOT_VERIFIED`, because it invites trust it has not earned.
