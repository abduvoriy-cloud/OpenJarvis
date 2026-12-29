# OJ-P28 — Ultimate OpenJarvis Personal AI Ecosystem Upgrade

- **Mission:** OJ-P28 (post-v1.0 incremental mission under `Master Development Blueprint v1.0`; not a competing roadmap).
- **Date (UTC):** 2026-12-28
- **Repository baseline:** HEAD `ac90c996` on `main`; all work uncommitted and unpushed.
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P28/20261228-045425/`
- **Verdict:** Incremental, evidence-backed fixes and verification delivered. **OpenJarvis as a whole is not claimed Personal Production-Ready**; owner/hardware/legal/account blockers remain and are listed below. No completion percentage is invented; status is reported per subsystem and per acceptance scenario.

## Guardrails observed

- Live config `C:\Users\i7\.openjarvis\config.toml` unchanged: **3,358 bytes**, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` (rechecked before evidence generation; matches the start-of-session value).
- Routing/hardware invariants untouched: `qwen3.5:4b` blueprint main CPU-preferred, `qwen3.5:2b` fast lane default OFF, `qwen3.5:9b` explicit-only, measured offload 25/0/20 preserved; no silent model-routing change, no 9B preload.
- Voice/microphone/startup settings untouched; microphone not opened; listener not rearmed.
- No cloud/private data sent; no paid API calls; no external credentials requested or printed.
- Pre-existing dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` preserved untouched; no `npm run build`; no commit/push/reset/clean/restore.
- All probe state used isolated temp homes/databases/ports (8137/8138 only, processes terminated after probes).

## Pre-mission U upgrades (U1–U5)

Recorded in detail in `U_UPGRADES_REPORT.md` in this directory:

- **U1** — built-in SQLite backup `create/verify/list/restore` CLI (`core/backup.py`, `cli/backup_cmd.py`); live backup verify/list OK (6 `.bak` + manifest); isolated restore round-trip restored marker.
- **U2** — two-tier capture verifier in `tools/desktop.py` (exact SHA-256 first, then 32×32 luminance perceptual token with ≤2% difference).
- **U3** — skipped: doctor/health JSON diagnostics already existed; no duplicate work.
- **U4** — `/healthz`, `/api/version`, `/v1/info` now report version + uptime (verified live HTTP 200).
- **U5** — AdminPanel displays server/app version (`serverInfo?.version || __APP_VERSION__`).

## Phase 0 — Complete system audit (findings)

- Inspected repository/architecture, previous mission evidence, backend, frontend, orchestration, memory, vision, computer/browser tools, server, connectors and multi-device surfaces.
- Frontend scan found no obvious fabricated system metrics or decorative controls; prior P0 cleanup evidence stands.
- Existing real capabilities confirmed before changing anything: `/v1/feedback/stats` backed by trace store; SSE errors generic; session stores use SQLite WAL/FK/busy_timeout; task/approval/verification services exist.
- Real defects found and fixed (see "Code changes"):
  1. `jarvis ask` could select an embedding-only model (`nomic-embed-text`) for chat because routing/capability requirements did not require chat capability and candidates were not filtered by chat support.
  2. `jarvis serve` default-model fallback could pick `nomic-embed-text:latest` on a fresh/isolated config when Ollama listed the embedding model first.
  3. CLI startup imported `DigestStore` (and the heavy `agents`/hybrid/`openai` import chain) eagerly, adding seconds to every command.
  4. `jarvis ask --json` reported the requested model id at top level even when a missing model was requested and an eligible local model actually executed the step.

## Phase 1–13 — Subsystem status (honest)

| Phase | Area | Status | What was verified/changed this mission | Gaps / limitations |
|---|---|---|---|---|
| 1 | Intelligence engine 2.0 | PARTIAL | Existing orchestrator/planner ran real heuristic and model-planned executions (direct chat, 2-step dependent coding plan), real tool/step records and timing captured; embedding-model routing defect fixed. | No rewrite of NLU/intent/confidence components; no calibrated confidence estimator verified live; complex reasoning only sampled once. |
| 2 | Hybrid AI engine | PARTIAL | Local Ollama chat routing verified (`qwen3.5:4b` actually executed); embedding-only models excluded from chat routing, CLI candidate pools, managed-agent ticks and server default fallback; missing-model request falls back to a chat-capable local model. | Cloud providers not configured/authorized; no live model-health probing (health reports zero model observations); latency-aware/cost-aware routing not benchmarked. |
| 3 | Memory engine 2.0 | PASS (acceptance scope) | Isolated live: remember, duplicate detection, conflict quarantine (exit 3, "nothing was overwritten"), conflicts list, resolve discard, consolidate, separate-process recall with provenance, backup/restore round-trip. | Retrieval quality/ranking broadly benchmarked only by existing tests; no live TTL/expiry or document-index soak. |
| 4 | Voice engine 2.0 | NOT VERIFIED | Voice/microphone settings untouched; existing doctor/voice diagnostics remain. | Real microphone wake-word, barge-in, noise handling, continuous conversation and Uzbek/English/Russian live speech acceptance are owner-hardware actions not run here; TTS remains slow (~35 s observed earlier). |
| 5 | Vision engine 2.0 | PARTIAL / PASS for OCR+observation | Live `vision ask --ocr-only` on generated PNG returned exact `OPENJARVIS OCR TEST 42`; `vision status`: screen available (windows-powershell), OCR en-US/ru, cameras 0, visual memory 0; `computer observe --json` produced real (simulated=false) UIA+OCR observation with 14 windows / 1 display. | VLM interpretation not re-run this mission (prior OJ-P24 live VLM acceptance exists); camera hardware unavailable (0 devices); confidence estimation not broadly measured. |
| 6 | Computer control engine | PARTIAL | Real desktop backend available (windows-powershell, OCR yes); task approval boundary lives: sensitive `file_write` plan blocked until explicit approve, then executed+verified; observe schema `openjarvis.computer.observation.v1`; confirmation enforced=yes / default deny / single-use=yes. | No live mouse/keyboard/click/window-automation action executed this mission (owner-facing sensitive actions deliberately not performed); rollback/stop-on-unexpected paths covered by tests, not live. |
| 7 | Browser & research engine | PARTIAL | Playwright-only boundary intact (browser backend playwright, available=yes, initialized=no, real backend); live SSRF guard probe blocked `http://127.0.0.1:9/private` with `SSRF blocked: URL resolves to private IP: 127.0.0.1` and `failure_category=permission_denied`. | No outbound live page navigation/multi-source research/citation workflow run this mission (no external network action taken); search template not configured. |
| 8 | Multi-agent ecosystem | PARTIAL | Orchestration executed real steps with registered agents (`simple`, `native_react`); 2-step dependent model-planned plan completed with correct code answer; per-step models/timings recorded. | Hybrid/cloud bench agents unavailable without provider; no live parallel multi-agent/conflict-resolution scenario; managed-agent tick filtering unit-tested only. |
| 9 | Professional JARVIS interface | PARTIAL | Frontend suite `30 files / 174 tests passed`; `npx tsc --noEmit` exit 0; AdminPanel version display implemented using `__APP_VERSION__` fallback; prior P0 frontend cleanup evidence retained. | No live rendered GUI/Tauri visual acceptance or accessibility audit performed this mission; no screenshot-based GUI sign-off. |
| 10 | Multi-device ecosystem | NOT VERIFIED (this mission) | Existing A2A/IPhone LAN TLS acceptance from OJ-P23 (test CA, owner-operated) remains prior evidence. | No live iPhone/tablet/PWA pairing or task handoff run here; native mobile/store signing remains owner-owned. |
| 11 | Performance engine | PARTIAL | CLI startup improved 10.5 s → 4.1 s (`--version` 10.66 s → 4.33 s) by lazy-loading `DigestStore` inside the digest command; simple `jarvis ask` live wall 90.5 s (orchestration internal 11.9 s, steps 11.8 s); complex 2-step ask wall 266.5 s while concurrent with another live ask (internal 202.1 s; steps 167.3 s; plan 26.2 s; synthesis 8.6 s). | Ask/model-load latency still high and not optimized further; complex timing was concurrent, not an isolated benchmark; no memory/GPU/frontend perf measurements; no soak. |
| 12 | Security, privacy, reliability | PARTIAL | Re-verified: credentials status (backend none, none stored, keyring available, encryption available), SSRF block live, approval gate live, no secrets printed, config hash unchanged, no cloud calls; prior B1–B6/P0 API validation/rate-limit/error-sanitization/analytics fail-closed/DB backup evidence remains. | Legal/license review outstanding (LGPL/GPL/MPL, upstream NOTICE/trademark, Ollama/model terms, UNKNOWN attribution rows); public signing/notarization/update-channel keys absent (updater disabled); OS keyring backend not active (`none`); DB backups are plaintext (credential backups encrypted); Supabase RLS delete policy for leaderboard withdrawal not configured. No legal compliance claimed. |
| 13 | Self-monitoring & recovery | PARTIAL | `/healthz` 200 `{"status":"ok",...}`, `/api/version` 200, `/v1/info` 200 with version/engine/uptime; `doctor` 16 passed / 64 warnings / 0 failures; `reliability-status --json` reports `not_present`; no silent restart/service modification. | `health --json` overall `unverified`, `intervention_needed=true`: 27 unknown/unverified action outcomes and `model_availability=0` ("no model observations recorded"); full recovery verification not demonstrated. |

## Defects fixed (uncommitted)

1. **Chat-capability / embedding-model routing**
   - `src/openjarvis/orchestration/capabilities.py`: added `supports_chat`, `can_chat()`, `is_embedding_model_name()`, chat capability probing, `needs_chat` in requirement satisfaction, `to_dict()["supports_chat"]`.
   - `src/openjarvis/orchestration/router.py`: `TaskRequirements.needs_chat=True`; `route_from_ids` never falls back to a non-chat embedding model.
   - `src/openjarvis/orchestration/coordinator.py`: pinned chat requirements for coordinated steps.
   - `src/openjarvis/cli/ask.py`: candidate filtering excludes embedding-only models.
   - `src/openjarvis/agents/executor.py`: `_available_tick_models` filters embedding-only models.
2. **CLI startup performance**
   - `src/openjarvis/cli/digest_cmd.py`: removed top-level `DigestStore` import; import inside `digest()`.
3. **Truthful JSON model reporting**
   - `src/openjarvis/cli/ask.py`: reports the model that actually executed from orchestration steps/agent metadata; adds `actual_models` and `requested_model` on mismatch; preserves image `model_identity_source`.
4. **Server default model fallback**
   - `src/openjarvis/cli/serve.py`: `_resolve_server_model` filters embedding-only models from configured candidates, available models and auto fallback; explicit CLI `--model` remains authoritative.

## Regression tests added/updated

- `tests/orchestration/test_capabilities_router.py` (chat capability + embedding exclusion)
- `tests/agents/test_executor.py` (managed-agent tick model filtering)
- `tests/cli/test_ask_orchestration_surface.py` (`test_json_reports_the_model_that_actually_ran`)
- `tests/cli/test_digest_cmd.py` (`test_cli_import_does_not_eagerly_import_openai`)
- `tests/cli/test_serve_model_resolution.py` (`test_server_model_skips_embedding_models_in_auto_fallback`)

## Verification results

- Targeted regression after fixes: **84 passed** (`tests/cli/test_ask_orchestration_surface.py tests/cli/test_digest_cmd.py tests/orchestration/test_capabilities_router.py tests/agents/test_executor.py`); **4 passed** (`tests/cli/test_serve_model_resolution.py`).
- Broad backend regression (recorded in `backend_regression.txt`): `3840 passed, 4 skipped, 1026 warnings in 326.32s`, exit 0:
  `pytest tests/cli tests/orchestration tests/agents tests/tasks tests/server tests/core/test_backup.py tests/core/test_verifier_health.py tests/tools/test_desktop_intelligence.py -q`
- Frontend (recorded in `frontend_tests.txt`): `npm test -- --run` → **30 files / 174 tests passed**; `npx tsc --noEmit` exit 0.
- Earlier U-upgrade targeted run: **231 passed** (`tests/core/test_backup.py tests/tools/test_desktop_intelligence.py`); server U tests **4 passed**; earlier broad U run **1070 passed** (`upgrade-tests.txt`).
- **A unit test is not proof of end-to-end functionality**; live probes below are the end-to-end evidence, and unexecuted scenarios are marked NOT VERIFIED.

## Live probe evidence (sanitized)

| Probe | Result |
|---|---|
| Simple `jarvis ask --json "Reply with exactly: OK"` | exit 0; wall ~90.5 s; content `OK`; model `qwen3.5:4b`; turns 1; orchestration ok, total 11901.292 ms (steps 11812.673 ms); routing candidates `qwen3.5:2b/4b/9b`, no embedding model. |
| Complex/coding ask (define `rev`, run `rev('jarvis')`) | exit 0; wall 266.5 s (concurrent with another live ask); turns 2; model `qwen3.5:4b`; plan source `model`, 2 dependent `native_react` steps (114.2 s + 46.8 s); plan 26.2 s, steps 167.3 s, synthesis 8.6 s, total 202.1 s; answer correct (`s[::-1]`, `sviraj`). |
| Missing model probe (`-m missing-model:does-not-exist`) | exit 0; 131.9 s; content `OK`; step actually ran `qwen3.5:4b`; top-level JSON misreported requested id — fixed and unit-tested; live re-run not repeated. |
| Vision OCR | Generated PNG `OPENJARVIS OCR TEST 42`; `vision ask -i ... --ocr-only` exit 0 with exact text; status: screen available (windows-powershell), cameras 0 (HD Webcam enumerated), OCR en-US/ru, visual memory 0. |
| Computer observation | `computer observe --json` exit 0; schema `openjarvis.computer.observation.v1`; `simulated=false`; backend windows-powershell available=true; 14 windows, 1 display; duration 3018.79 ms; observed (UIA/OCR) and inferred sections present. |
| Browser SSRF guard | `BrowserOpenTool().execute(url='http://127.0.0.1:9/private')` → success False, `SSRF blocked: URL resolves to private IP: 127.0.0.1`, failure category `permission_denied`; real outbound navigation not run. |
| Memory isolated acceptance | remember ok; duplicate detected; conflict (different source) exit 3 with "nothing was overwritten"; conflicts listed; resolve discard exit 0; consolidate exit 0; separate-process recall returns active `db-user`, withheld 0, conflicts []. |
| Backup/restore round-trip | Isolated dir: backup create 1 `memory.db.bak`; verify ok=true; list count 1; restore overwrote memory.db; marker `roundtrip-marker-42` restored. Earlier backup verify/list in `jarvis-backup-upgrade`: 6 `.bak` + manifest verified OK. |
| Task CLI round-trip | `task plan 'calculate 6*7'` → APPROVED; run → COMPLETED/SUCCEEDED/verified preview `42.0`; duplicate run exit 1 refused. Explicit `file_write` plan → APPROVAL_REQUIRED; run before approval exit 1; approve → APPROVED; run after approval with `--allow-dir` → COMPLETED/verified, file exists with `approved-content-42`. |
| Server API smoke (isolated home, port 8138, terminated) | `/healthz` 200 `{"status":"ok","version":"1.0.5.dev371+gad50f18f.d20261225"}`; `/api/version` 200; `/v1/info` 200 `{"model":"qwen3.5:4b","agent":"jarvis","engine":"ollama","version":"1.0.5.dev371+gad50f18f.d20261225","uptime_seconds":4.398}`. First smoke (port 8137) exposed embedding fallback (`nomic-embed-text:latest`); fixed; second smoke confirms fix. Both processes terminated. |
| Status / diagnostics | `doctor`: 16 passed, 64 warnings, 0 failures. `health --json`: overall `unverified`, intervention_needed true (27 unknown/unverified action outcomes; model_availability 0 / no model observations). `reliability-status --json`: `not_present`. `credentials status`: backend none, none stored, encrypted at rest no, keyring available yes, encryption package available yes. |

## Phase 14 — Final personal acceptance scenarios

| # | Scenario | Expected | Actual | Status | Evidence | Performance | Known limitations |
|---|---|---|---|---|---|---|---|
| 1 | Natural conversation | Chat answer via local model | `jarvis ask` answered `OK` with `qwen3.5:4b`; orchestration ok | PASS | Live probe (ask JSON) | Wall ~90.5 s; orchestration 11.9 s | Wall dominated by non-orchestration startup/model-load overhead; single tiny prompt. |
| 2 | Complex reasoning | Multi-step reasoning answer | 2-step dependent coding/reasoning plan planned by model and answered correctly | PARTIAL | `ask-code.json` | Wall 266.5 s (concurrent); internal 202.1 s | One small task, concurrent timing, CPU-only; no breadth benchmark. |
| 3 | Multi-step task planning | Plan → approval gate → execute → verify | Calculator auto plan executed/verified `42.0`; file plan required approval, blocked unapproved run, executed+verified after approval; duplicate run refused | PASS | `oj-p28-task-rt/summary.json` | Sub-second CLI operations (not separately benchmarked) | Small scripted plans; no long multi-tool workflow. |
| 4 | Long-term memory retrieval | Cross-process remember/recall with conflicts/dedupe | Remembered, duplicate detected, conflict quarantined, discard resolved, consolidated, recalled in new process | PASS | `oj-p28-memory-rt-summary.json` | Fast CLI ops | No broad semantic retrieval quality benchmark. |
| 5 | Voice conversation | Live wake/STT/TTS conversation | Not run; microphone untouched; prior diagnostics only | NOT VERIFIED | `vision`/status; prior OJ-P19 | TTS ~35 s earlier | Requires owner hardware/live mic session. |
| 6 | Voice interruption (barge-in) | Interrupt streaming speech | Not run | NOT VERIFIED | — | — | Requires live audio hardware session. |
| 7 | Screen understanding | Screen capture + OCR/UIA observation | Exact OCR of generated PNG; real UIA+OCR observation, simulated=false | PASS | `vision-ocr.txt`, `computer-observe.json`, statuses | Observe 3.0 s | Synthetic OCR image; VLM not re-run (prior OJ-P24); camera 0. |
| 8 | Computer interaction | Execute authorized UI action + verify | Real backend/approval boundaries verified; no live mouse/keyboard UI action performed | PARTIAL | Computer status, task approval flow, SSRF guard | — | Sensitive live UI automation deliberately not run; desktop confirmation flags depend on tool. |
| 9 | Browser research | Multi-source research with citations | Playwright boundary present; SSRF blocked live; no outbound research run | PARTIAL | Status, SSRF probe | — | No live research/citation workflow; search template unconfigured; initialized=no. |
| 10 | Coding assistance | Write/execute code and verify result | Live 2-step coding task correct (`rev`, `sviraj`) | PASS | `ask-code.json` | 266.5 s concurrent | Small task, CPU-only, no test-suite generation task. |
| 11 | Multi-agent execution | Specialized agents cooperate | Orchestrator ran 2 dependent steps via `native_react`; managed hybrid agents unavailable without cloud | PARTIAL | `ask-code.json` orchestration steps/plan | Steps 114.2 s + 46.8 s | No parallel multi-agent/conflict scenario; cloud agents unavailable. |
| 12 | Gmail and connected integrations | Live connector actions | Not exercised; no accounts/credentials configured | NOT VERIFIED | B6 credentials note | — | Needs owner accounts/credentials; no live OAuth run here. |
| 13 | Backup and restore | Backup → verify → restore integrity | Create/verify/list/restore round-trip restored DB marker; earlier 6 backups verified | PASS | `oj-p28-backup-rt/summary.json`, U1 | CLI ops | DB backups are plaintext; credential backups encrypted separately. |
| 14 | iPhone task handoff | Paired device handoff | Not run this mission; prior OJ-P23 LAN TLS acceptance (test CA, owner-operated) | NOT VERIFIED | Prior `evidence/OJ-P23-M01` | — | Requires live device + LAN PKI; not re-verified now. |
| 15 | Error recovery | Failure detected and recovered | Missing model fell back to local chat model with correct answer; duplicate task refused; JSON reporting fixed | PARTIAL | Bad-model probe, task probe, health JSON | 131.9 s bad-model probe | Health still records 27 unknown/unverified action outcomes; recovery verification not run end-to-end. |
| 16 | Long-running stability | Sustained operation without degradation | Not run; only short server smoke (~4.4 s uptime) and CLI probes | NOT VERIFIED | — | — | Multi-hour soak/memory-leak test not performed. |
| 17 | Privacy and credential protection | Secrets protected; no unexpected exposure | No secrets printed; credentials none stored; keyring/encryption available; SSRF blocked; analytics fail-closed; config hash unchanged; no cloud calls | PARTIAL | Statuses, SSRF probe, config hash | — | Keyring backend `none` (not active); DB backups plaintext; legal/license review outstanding. |
| 18 | GUI functionality | Functional GUI controls with real data | Frontend tests/tsc pass; version display implemented | PARTIAL | `frontend_tests.txt`, AdminPanel | Tests 4.86 s | No live rendered GUI/Tauri visual acceptance or accessibility review. |

## Blockers and owner follow-ups (not completed)

1. **Legal/licensing:** qualified review of LGPL/GPL/MPL obligations, upstream NOTICE/trademark use, Ollama/model terms; unresolved `UNKNOWN` attribution rows. No legal compliance claimed.
2. **Release signing/update trust:** production Windows Authenticode/SignPath certificate/thumbprint, macOS Developer ID/notarization, owner-owned update channel and minisign key custody; Tauri updater stays disabled fail-closed.
3. **Leaderboard withdrawal backend:** Supabase project + RLS policy permitting anon-key DELETE by `anon_id`; UI/API withdrawal exists and reports failure honestly until configured.
4. **Live config drift:** `intelligence.default_model = "qwen3.5:2b"` vs blueprint main `qwen3.5:4b`; left untouched, requires owner decision (tiered routing currently selects `qwen3.5:4b`).
5. **Hardware/external:** real microphone wake/barge-in/hardware acceptance, camera hardware, publicly trusted PKI for A2A/server TLS, iPhone handoff live re-run, cloud provider keys (cloud spending disabled), Gmail/third-party credentials not configured.
6. **Quality/operations:** voice TTS latency (~35 s); `health` model observations empty; 27 unresolved action outcomes; no soak test; live GUI visual acceptance; PWA offline/install not re-verified; frontend Tauri signing/thumbprint unset.

## Final definition-of-done position

- Real fixes and live evidence exist for chat/routing correctness, CLI startup, truthful model reporting, memory lifecycle, task approval/verification, backup/restore, server health/version endpoints, OCR/observation, and SSRF protection.
- Core workflows for conversation, task planning, memory, backup/restore, and a small coding task pass live probes.
- Security/privacy controls verified within scope, with legal review, signing keys, keyring activation, plaintext DB backups and Supabase RLS still open.
- Voice, barge-in, Gmail/integrations, iPhone handoff live, long-running stability, and rendered GUI acceptance are **NOT VERIFIED** in this mission.
- Therefore the ecosystem is **not** declared Personal Production-Ready; remaining work is documented above without fabricated percentages.