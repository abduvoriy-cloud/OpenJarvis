# OJ-P29 — Ultimate Personal JARVIS Full-System Upgrade

- **Mission:** OJ-P29 (post-v1.0 incremental mission under `Master Development Blueprint v1.0`; not a competing roadmap).
- **Date (UTC):** 2026-12-28
- **Repository baseline:** HEAD `ac90c996` on `main`; all work uncommitted and unpushed.
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P29/20261228-055712/`
- **Verdict:** Real, evidence-backed security/observability fixes and verification delivered (encrypted DB backups, restore-target safety, cross-process model-health persistence with error redaction, direct-ask observability fix). **OpenJarvis as a whole is not claimed Personal Production-Ready**; owner/hardware/legal/account blockers remain and are listed below. No completion percentage is invented.

## Guardrails observed

- Live config `C:\Users\i7\.openjarvis\config.toml` unchanged: **3,358 bytes**, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` (rechecked before evidence generation).
- Routing/hardware invariants untouched: `qwen3.5:4b` blueprint main CPU-preferred, `qwen3.5:2b` fast lane default OFF, `qwen3.5:9b` explicit-only, measured offload 25/0/20 preserved; no silent model-routing change, no 9B preload.
- Voice/microphone/startup settings untouched; microphone not opened; listener not rearmed.
- No cloud/private data sent; no paid API calls; no external credentials requested or printed.
- Pre-existing dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` preserved untouched; no `npm run build`; no commit/push/reset/clean/restore.
- All probe state used isolated temp homes and databases; no server left running; no live-home database written.

## Phase 0 — Complete system audit (findings)

- Audited `core/backup.py`, `cli/backup_cmd.py`, `intelligence/model_health.py`, `cli/ask.py`, `observability/*`, `orchestration/*`, `security/rate_limiter.py`, `tools/desktop.py` and related docs/tests for security weaknesses, observability gaps and accidental stubs.
- Stub scan: `stage_router.py`, `workspace_audit.py`, `memory/store.py` contain only abstract/interface `NotImplementedError`; `reliability-status` `not_present` is intentional (no runtime status publisher); `credential_store_status` backend `none` is expected when nothing is stored. No accidental stubs found.
- Resource-management audit: existing components are `security/rate_limiter.py` (HTTP ingress rate limiting), `orchestration/residency.py` (model residency guard) and `observability/performance.py` (measurement); blueprint §11 performance baseline exists. No dedicated unified resource manager was found — scenario 20 is assessed honestly below.
- Security weaknesses found and fixed:
  1. Database backups were plaintext (and copy-based), exposing database contents at rest.
  2. Restore used the manifest-recorded `config_dir` as a write target, letting a moved/foreign manifest direct writes outside the active home.
  3. Model health observations were in-memory only, so `jarvis health --json` in another process reported "no model observations recorded".
  4. Persisted model-health snapshots needed bounded, redacted error text so credentials in error strings could not leak to disk.
  5. Direct CLI `jarvis ask --agent ''` never recorded model outcomes (bypasses the coordinator), leaving health at zero observations.
- Documentation gap found and fixed: user docs did not describe encrypted backups, key location or refusal behavior.

## Defects fixed (uncommitted)

1. **Encrypted database backups (default)**
   - `src/openjarvis/core/backup.py`: `backup_databases(..., encrypt=True)` writes manifest **version 2** (`encrypted: true`, `encryption: "fernet"`, non-secret `key_id`) with Fernet-encrypted `.bak` files (owner-only `secure_write_text`), per-record ciphertext `sha256` plus `plaintext_sha256`/`plaintext_bytes`. The plaintext SQLite image is built in memory (`src.backup(mem)` + `VACUUM` + `serialize()`), validated in memory and with `PRAGMA quick_check`.
   - Fernet key lives at `<config_dir>/backup.key` (default `<OPENJARVIS_HOME>/backup.key`), NOT in the backup folder; an existing key is never overwritten (invalid key is a hard error); explicit `key_path` is supported.
   - Legacy plaintext v1 manifests and `encrypt=False` (`--no-encrypt`) remain verify/restore-compatible; a v1 manifest forged with `encrypted: true` is rejected.
   - `src/openjarvis/cli/backup_cmd.py`: `create`/`restore`/`verify` gained `--key-file`; `create` gained `--no-encrypt`.
2. **Restore target safety**
   - `restore_databases()` ignores `payload["config_dir"]` as a write target; it uses the explicit `config_dir` or active `get_config_dir()` (portable restore into a fresh home). Key resolution checks explicit key file → active home → manifest `config_dir/backup.key` → backup dir `backup.key` (read-only).
3. **Cross-process model-health persistence**
   - `src/openjarvis/intelligence/model_health.py`: default registry uses `ModelHealthRegistry(persist=True)` and mirrors observations to `<OPENJARVIS_HOME>/model_health/<pid>.json` atomically, bounded to 64 files / 7 days; validates records and ignores malformed entries or future timestamps; reads skip own-pid file and merge other processes' snapshots (`health`, `status`, `latencies`, `snapshot`, `filter`); explicitly injected registries stay in-memory (`persist=False`). `reset_default_registry(*, remove_snapshots=False)` clears memory (and own snapshot only when requested; tests call with `remove_snapshots=True` via `tests/conftest.py`).
4. **Persisted error redaction**
   - `_safe_error()` bounds error text to 300 characters and runs `openjarvis.observability.redaction.redact_text`; applied in `observe()` and snapshot cleaning so persisted snapshots never hold raw credentials from error strings.
5. **Direct CLI ask model observability**
   - `src/openjarvis/cli/ask.py`: `_observe_direct_model_call()` records a measured observation on success (actual model, engine, latency) and on `EngineConnectionError` (`ok=False`, error string); best effort, never fails `ask`.
6. **Docs**
   - `docs/user-guide/security.md` (`## Database backups`), `docs/getting-started/install.md`, `docs/user-guide/cli.md` (`## jarvis backup`) document encrypted default, key location, `--key-file`, `--no-encrypt`, refusals before writing, active-home restore and never copying the key.

## Security fixes (OJ-P29)

- Database backups encrypted at rest by default (Fernet), with owner-only key file stored outside the backup directory; `key_id` is a non-secret hash and wrong-key/tampered backups are refused before any write.
- Restore writes are confined to the active/explicit OpenJarvis home; a foreign/moved manifest cannot redirect writes.
- Persisted model-health observations redact and bound error strings; snapshots are bounded in count and age and ignore malformed data.
- Verified credentials status reports no stored credentials, keyring available, encryption available; no secrets printed; SSRF guard blocks private-IP URLs; live config unchanged; no cloud calls.
- Remaining security limits: OS keyring backend is `none` on the live home (nothing stored); legacy plaintext backups are still readable by design; legal/licensing review and release signing are owner blockers.

## Observability fix — `health --json` model observations

- Before: direct `jarvis ask --agent ''` ran the local model successfully but `jarvis health --json` in another process reported `model_availability: unknown`, count 0, "no model observations recorded" (probe #1).
- After: the direct ask records the outcome to the persisted model-health snapshot; separate-process `jarvis health --json` reports `model_availability.status = "available"`, count 1 (`qwen3.5:2b`, engine `ollama`, 1 success, 0 failures, `avg_latency_ms = 2499.382`), `active_components = ["model_runtime"]`, `unknown_outcome_count = 0`, `intervention_needed = false` (probe #2).
- Overall live `health --json` status remains `unverified` because of pre-existing unresolved action outcomes on the live home; this mission did not clear those and does not claim full recovery.

## Regression tests added/updated

- `tests/core/test_backup.py` (19 tests): encrypted manifest/hashes/consistency, refuse-overwrite, explicit missing DB, restore round-trip, active-home restore target (ignores manifest dir), restore without overwrite, tamper rejection before writing, CLI round-trips, verify/list, plaintext hiding/restore, wrong/missing key refusal, Fernet tamper detection, plaintext v1 compatibility, invalid key not overwritten, missing cryptography package, CLI explicit `--key-file`, CLI `--no-encrypt`.
- `tests/intelligence/test_model_health.py` (18 tests): existing health semantics plus cross-process persistence, own snapshot write/reset, snapshot merge/malformed-ignore, persisted observations reach performance summary, persisted failure errors redacted.
- `tests/cli/test_ask_model_health.py` (2 tests): direct ask success recorded in snapshot for other processes; connection failure recorded as failure with `last_error`.
- `tests/docs/test_backup_docs.py` (4 tests): security/install/CLI docs state encrypted default, key location, refusals and CLI help options.
- `tests/conftest.py`: autouse reset `reset_default_registry(remove_snapshots=True)` so tests leave no snapshot files.

## Verification results

- Targeted OJ-P29 suite (`tests/core/test_backup.py tests/intelligence/test_model_health.py tests/cli/test_ask_model_health.py tests/docs/test_backup_docs.py tests/core/test_credentials.py tests/cli/test_credentials_cmd.py tests/observability/test_snapshot.py tests/observability/test_runtime_status.py tests/observability/test_performance.py`): **181 passed**, 0 failed, 1 warning (pytest temp-root fallback), **20.69 s**.
- Earlier targeted ask suite (`tests/cli/test_ask_model_health.py tests/cli/test_ask_agent.py tests/cli/test_ask_memory_write.py tests/cli/test_ask_orchestration_surface.py`): **76 passed**, **35.13 s**.
- Broad backend regression (recorded in `backend_regression.txt`): `5301 passed, 49 skipped, 1037 warnings in 790.27s (0:13:10)` — **790.27 s**.
  Command: `pytest tests/cli tests/orchestration tests/agents tests/tasks tests/server tests/core/test_backup.py tests/core/test_credentials.py tests/core/test_verifier_health.py tests/intelligence/test_model_health.py tests/observability tests/docs tests/security tests/tools/test_desktop_intelligence.py -q --no-header -p no:cacheprovider`
- Frontend (recorded in `frontend_tests.txt`): `npm test -- --run` → **30 files / 174 tests passed** (13.62 s); `npx tsc --noEmit` exit 0.
- **A unit test is not proof of end-to-end functionality**; live probes below are the end-to-end evidence, and unexecuted scenarios are marked NOT VERIFIED.

## Live probe evidence (sanitized)

All probes ran in isolated `OPENJARVIS_HOME` paths with `OPENJARVIS_CREDENTIAL_BACKEND=file`; no server was left running and the live home was not touched. Raw probe outputs and logs live outside the repository under the session temp directory; sanitized summaries are in `probe_evidence.json`.

| Probe | Result |
|---|---|
| Encrypted backup/restore (probe #1) | Seeded marker `p29-probe-marker-7f3a` in isolated `memory.db`; `backup create` produced ciphertext `.bak` with the key in the home, not the backup dir; plaintext marker absent from ciphertext; `verify` ok; `list` ok; marker removed then `restore` restored it; wrong-key verify and restore refused with marker intact; tampered verify and restore refused with marker intact; fresh-home restore ok; legacy plaintext v1 verify ok. All 15 backup/credential checks true. |
| Direct ask → health (probe #1, before fix) | `jarvis ask` exit 0, output `pong`; no model-health snapshot written; separate-process `health --json` had `model_availability = unknown`, count 0 ("no model observations recorded"). Root cause identified: direct CLI path bypassed coordinator observation recording. |
| Direct ask → health (probe #2, after fix) | `jarvis ask -m qwen3.5:2b --no-stream --no-context --agent '' "Reply with the single word: pong"` exit 0, output `pong`, 18.825 s; snapshot `model_health/32252.json`; separate-process `jarvis health --json` exit 0: `model_availability.status = "available"`, count 1, model `qwen3.5:2b` / `ollama`, successes 1, failures 0, `avg_latency_ms = 2499.382`, `active_components = ["model_runtime"]`, overall `unverified`, `intervention_needed = false`, `unknown_outcome_count = 0`. |
| Credentials status | `jarvis credentials status` exit 0 in isolated home; no secrets printed. |

## Phase 1–13 — Subsystem status (honest)

| Phase | Area | Status | What was verified/changed this mission | Gaps / limitations |
|---|---|---|---|---|
| 1 | Intelligence engine 2.0 | PARTIAL | Cross-process model-health persistence and direct-ask observation fixed and live-verified; prior OJ-P28 orchestrated ask evidence retained. | No new reasoning benchmark/eval; direct probe used a small local model. |
| 2 | Hybrid AI engine | PARTIAL | Per-model observed availability/latency now persists across processes for routing (`filter`, `latencies`); error strings redacted; embedding-only exclusion from OJ-P28 retained; routing invariants untouched. | No cloud/hybrid provider exercised; no live routing-change benchmark. |
| 3 | Memory engine 2.0 | PASS (acceptance scope) | Prior OJ-P28 isolated live lifecycle evidence (remember, duplicate, conflict quarantine/resolve, consolidate, separate-process recall) remains; regression suite green. | Not re-run this mission. |
| 4 | Voice engine 2.0 | NOT VERIFIED | Voice/microphone settings untouched; no listener changes. | Real mic wake-word, barge-in, noise handling, continuous conversation, Uzbek/English/Russian live speech not run. |
| 5 | Vision engine 2.0 | PARTIAL / PASS for OCR+observation | Prior OJ-P28 live OCR exact and real observation evidence retained; `vision status` enumerated cameras 0. | No camera hardware; VLM QA not re-run. |
| 6 | Computer control engine | PARTIAL | Prior live evidence: real desktop backend, approval gate blocks sensitive `file_write` plan until approve, then executes+verifies; observation `simulated=false`. | No live mouse/keyboard UI automation performed. |
| 7 | Browser & research engine | PARTIAL | Playwright-only boundary intact; prior live SSRF guard blocked private-IP URL with `permission_denied`. | No outbound multi-source research/citations run; search template unconfigured. |
| 8 | Multi-agent ecosystem | PARTIAL | Prior live 2-step dependent model-planned `native_react` orchestration with per-step models/timings. | No new multi-agent run; cloud managed hybrid agents unavailable without credentials. |
| 9 | Professional JARVIS interface | PARTIAL | Frontend suite **30 files / 174 tests passed**; `npx tsc --noEmit` exit 0; prior AdminPanel version display retained. | No live rendered GUI/Tauri visual or accessibility acceptance; PWA offline/install not re-verified. |
| 10 | Multi-device ecosystem | NOT VERIFIED (this mission) | Prior OJ-P23 LAN TLS A2A acceptance (test CA, owner-operated) remains prior evidence. | No live iPhone/tablet pairing or handoff run here; public PKI not configured. |
| 11 | Performance engine | PARTIAL | No new performance changes; prior CLI startup improvement retained; performance/residency/rate-limiter modules audited and covered by regression suite. | No new latency benchmark or unified resource manager; live resource limits not measured. |
| 12 | Security, privacy, reliability | PARTIAL | Encrypted DB backups by default, restore-target confinement, persisted error redaction, credentials status, SSRF guard, unchanged config hash, no cloud calls. | Keyring backend `none` on live home; legacy plaintext backups remain; legal/licensing review and release signing pending owner. |
| 13 | Self-monitoring & recovery | PARTIAL | `health --json` now surfaces cross-process direct-ask model observation (live-verified); bounded/validated persisted snapshots; `reliability-status`/doctor unchanged. | Live home `health --json` still `unverified` (pre-existing unresolved action outcomes); no soak/auto-recovery live test; `reliability-status` `not_present`. |

## Phase 14 — Final personal acceptance scenarios (20)

| # | Scenario | Expected | Actual | Status | Evidence | Performance | Known limitations |
|---|---|---|---|---|---|---|---|
| 1 | Natural conversation | Chat answer via local model | Isolated live direct `jarvis ask --agent ''` answered `pong` (18.825 s); prior OJ-P28 orchestrated ask answered `OK` with `qwen3.5:4b`. | PASS | `probe_evidence.json`, OJ-P28 ask | 18.8 s direct (2b); OJ-P28 90.5 s | New live ask used direct mode, not orchestration; prior orchestrated evidence retained. |
| 2 | Complex reasoning | Multi-step reasoning answer | Prior OJ-P28: 2-step dependent coding/reasoning plan planned by model and answered correctly; not re-run here. | PARTIAL | OJ-P28 `ask-code.json` | 266.5 s concurrent (internal 202.1 s) | Not re-verified in OJ-P29; no new reasoning eval. |
| 3 | Multi-step task planning | Plan → approval gate → execute → verify | Prior OJ-P28 live task CLI: calculator auto plan executed/verified `42.0`; explicit file plan blocked before approval, executed+verified after approve; duplicate run refused. | PASS | OJ-P28 task round-trip | CLI ops | Prior-mission evidence; not re-run here. |
| 4 | Long-term memory | Cross-process remember/recall with dedupe/conflict | Prior OJ-P28 isolated live: remember, duplicate detected, conflict quarantined (exit 3, "nothing was overwritten"), resolve discard, consolidate, separate-process recall with provenance. | PASS | OJ-P28 `oj-p28-memory-rt-summary.json` | — | Not re-run this mission. |
| 5 | Voice interaction | Live wake/STT/TTS conversation | Not run; microphone/voice settings untouched. | NOT VERIFIED | — | — | Requires owner hardware/live mic session; TTS ~35 s earlier. |
| 6 | Voice interruption (barge-in) | Interrupt streaming speech | Not run. | NOT VERIFIED | — | — | Requires live audio hardware session. |
| 7 | Desktop understanding | Screen capture + OCR/UIA observation | Prior OJ-P28 live: exact OCR `OPENJARVIS OCR TEST 42`; `computer observe` real (`simulated=false`, windows-powershell, 14 windows, 1 display, 3018.79 ms). | PASS | OJ-P28 probe evidence | Observe 3018.79 ms | Synthetic OCR image; VLM QA not re-run. |
| 8 | Camera | Camera capture/understanding where available | `vision status` enumerated 0 cameras; no camera device. | NOT VERIFIED | OJ-P28 vision status | — | BLOCKED: no camera hardware available. |
| 9 | Computer interaction | Execute authorized UI action + verify | Prior OJ-P28: real desktop backend available; sensitive `file_write` plan required approval, then executed+verified; no live mouse/keyboard UI action performed. | PARTIAL | OJ-P28 task probe, computer status | — | Live UI automation not executed. |
| 10 | Browser research | Multi-source research with citations | Playwright-only boundary intact; live SSRF guard blocked `http://127.0.0.1:9/private` (`SSRF blocked`, `permission_denied`); no outbound multi-source research run. | PARTIAL | OJ-P28 browser SSRF probe | — | No live citation workflow; search template unconfigured. |
| 11 | Coding assistance | Write/execute code and verify result | Prior OJ-P28 live 2-step coding task (`rev('jarvis')`) correct. | PASS | OJ-P28 `ask-code.json` | 266.5 s concurrent | Not re-run this mission; CPU-only small task. |
| 12 | Multi-agent execution | Specialized agents cooperate | Prior OJ-P28: orchestrator ran 2 dependent steps via `native_react`; cloud managed hybrid agents unavailable. | PARTIAL | OJ-P28 orchestration steps | Steps 114.2 s + 46.8 s | No new multi-agent run; cloud/hybrid requires credentials. |
| 13 | Gmail integration | Live connector actions | Not exercised; no accounts/credentials configured. | NOT VERIFIED | — | — | Requires owner accounts/OAuth; not run here. |
| 14 | iPhone handoff | Paired device handoff | Not run this mission; prior OJ-P23 LAN TLS A2A acceptance (test CA, owner-operated) remains prior evidence. | NOT VERIFIED | Prior `evidence/OJ-P23-M01` | — | Requires live device + LAN PKI; not re-verified now. |
| 15 | Backup & restore | Backup → verify → restore integrity | OJ-P29 isolated live: encrypted v2 create (ciphertext, key in home not backup dir), verify ok, list ok, restore restored marker; wrong-key verify/restore refused with marker intact; tampered verify/restore refused with marker intact; fresh-home restore ok; legacy plaintext v1 verify ok. | PASS | `probe_evidence.json` (probe #1) | CLI ops | New backups encrypted by default; legacy plaintext backups remain plaintext. |
| 16 | Error recovery | Failure detected and recovered | OJ-P29: wrong key/tamper refused without data loss; restore ignores manifest-directed write target; direct-ask connection failure recorded in health; prior OJ-P28 missing-model fell back to local chat model with correct answer. | PARTIAL | Probe evidence, OJ-P28 bad-model probe | — | No comprehensive fault-injection or recovery soak test. |
| 17 | Security & privacy | Secrets protected; no unexpected exposure | OJ-P29: Fernet-encrypted DB backups by default with owner-only key outside backup dir, per-record ciphertext/plaintext hashes, forged-encrypted v1 rejected, restore write target confined to active/explicit home, persisted model-health error text redacted/bounded; credentials status exit 0; SSRF blocked; analytics fail-closed; config hash unchanged; no cloud calls. | PASS WITH NOTES | `probe_evidence.json`, targeted tests | — | Keyring backend `none` (no stored creds); legacy plaintext backups; legal/licensing review pending owner. |
| 18 | GUI functionality | Functional GUI controls with real data | Frontend `npm test -- --run` **30 files / 174 tests passed**; `npx tsc --noEmit` exit 0; prior AdminPanel version display retained. | PARTIAL | `frontend_tests.txt` | 13.62 s | No live rendered GUI/Tauri visual acceptance; PWA offline/install not re-verified. |
| 19 | Long-running stability | Sustained operation without degradation | Not run; only short CLI probes and regression suites. | NOT VERIFIED | — | — | Multi-hour soak/memory-leak test not performed. |
| 20 | Resource management | Bounded CPU/RAM/VRAM and concurrency | Existing rate limiter (`security/rate_limiter.py`), orchestration residency guard (`orchestration/residency.py`) and performance metrics (`observability/performance.py`) audited and covered by regression suites; no dedicated unified resource manager found. | PARTIAL | Audit + regression results | — | No unified resource manager; live resource-limit and soak measurement not performed. |

## Blockers and owner follow-ups (not completed)

1. **Legal/licensing:** qualified review of LGPL/GPL/MPL obligations, upstream NOTICE/trademark use, Ollama/model terms; unresolved `UNKNOWN` attribution rows. No legal compliance claimed.
2. **Release signing/update trust:** production Windows Authenticode/SignPath certificate/thumbprint, macOS Developer ID/notarization, owner-owned update channel and minisign key custody; Tauri updater stays disabled fail-closed.
3. **Leaderboard withdrawal backend:** Supabase project + RLS policy permitting anon-key DELETE by `anon_id`; UI/API withdrawal reports failure honestly until configured.
4. **Live config drift:** `intelligence.default_model = "qwen3.5:2b"` vs blueprint main `qwen3.5:4b`; left untouched, requires owner decision (tiered routing currently selects `qwen3.5:4b`).
5. **Hardware/external:** real microphone wake/barge-in/hardware acceptance, camera hardware (0 devices), publicly trusted PKI for A2A/TLS, live iPhone handoff re-run, cloud provider keys (cloud spending disabled), Gmail/third-party credentials/accounts.
6. **Quality/operations:** `health --json` overall still `unverified` on the live home (pre-existing unresolved action outcomes; the 27 unknown-outcomes backlog is not cleared by this mission); `reliability-status` `not_present`; keyring backend `none` on live; legacy plaintext DB backups; TTS latency (~35 s); no soak test; no live rendered GUI/Tauri visual acceptance; PWA offline/install not re-verified; no dedicated unified resource manager.

## Final definition-of-done position

- Real fixes and live evidence exist for encrypted DB backups with key separation, restore recovery/tamper refusal and restore-target safety, cross-process model-health persistence with redaction, and the direct-CLI-ask observability gap.
- Backup/restore and security/privacy controls improved and verified live within scope; unit/regression suites and frontend checks pass.
- Core conversation, task planning, memory, backup/restore and small coding tasks have prior or current live evidence; scenario 15 is newly verified this mission.
- Voice, barge-in, camera, Gmail/integrations, iPhone handoff live, long-running stability, and rendered GUI acceptance remain **NOT VERIFIED**; complex reasoning, computer interaction, browser research, multi-agent, error recovery, GUI and resource management remain **PARTIAL**.
- Therefore the ecosystem is **not** declared Personal Production-Ready; remaining work is documented above without fabricated percentages.