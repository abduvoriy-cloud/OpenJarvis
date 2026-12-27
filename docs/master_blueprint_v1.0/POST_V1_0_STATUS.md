# Post-v1.0 status (informational)

- **Updated (UTC):** 2026-12-27
- **Applies to:** the `abduvoriy-cloud/OpenJarvis` fork after the v1.0
  release acceptance (`OJ-P13-M02`, decision `RELEASE ACCEPTED`, 100.00%).
- **Relationship to active v1.0 docs:** this file is an informational summary
  of work done *after* v1.0. The active v1.0 blueprint, mission tracker,
  current-state, operating-protocol, changelog, and `OJ-P13-M02` fixed-point
  evidence remain authoritative for v1.0 and were not edited by post-v1.0
  work. The tracker still shows the 29/29 v1.0 missions `DONE`.

## Post-v1.0 missions (evidence set)

All missions below are recorded as separate post-v1.0 evidence directories
under `docs/master_blueprint_v1.0/evidence/`.

| Mission | Topic | Status / decision | Evidence directory |
|---|---|---|---|
| `OJ-P14-M01` | Multi-device expansion runtime acceptance (A2A HTTP remote node, bearer auth, client, `jarvis a2a` CLI/SDK) | DONE - `REMOTE_NODE_RUNTIME_ACCEPTED` | `evidence/OJ-P14-M01/20261224-132833/` |
| `OJ-P15-M01` | Incomplete capability hardening (eight planned areas, including real SSE streaming) | DONE - `INCOMPLETE_CAPABILITY_HARDENING_ACCEPTED` | `evidence/OJ-P15-M01/20261224-161505/` |
| `OJ-P16-M01` | Operator runtime hardening (RBAC capability enforcement, fail-closed activation/ticks) | DONE - `OPERATOR_RUNTIME_HARDENING_ACCEPTED` | `evidence/OJ-P16-M01/20261224-170605/` |
| `OJ-P17-M01` | Deferred constraint closure (A2A TLS live, browser CDP boundary, optional binaries; remaining owner items recorded) | DONE - `DEFERRED_CONSTRAINT_CLOSURE_ACCEPTED` | `evidence/OJ-P17-M01/20261224-172417/` |
| `OJ-P18-M01` | Persisted operator heartbeat (`operator_runtime` table survives restarts) | DONE - `OPERATOR_RUNTIME_PERSISTENCE_ACCEPTED` | `evidence/OJ-P18-M01/20261224-174737/` |
| `OJ-P19-M01` | Real microphone unavailable/degraded acceptance (owner-run live) | DONE - `REAL_MIC_UNAVAILABLE_DEGRADED_ACCEPTANCE` | `evidence/OJ-P19-M01/20261224-183228/` |
| `OJ-P20-M01` | Docker optional dependency (owner-installed Docker Desktop + WSL2, doctor `ok`) | DONE - `DOCKER_OPTIONAL_DEPENDENCY_ACCEPTED` | `evidence/OJ-P20-M01/20261224-202629/` |
| `OJ-P21-M01` | MSI system-wide install (owner-elevated install + verify + clean uninstall) | DONE - `MSI_SYSTEM_INSTALL_ACCEPTED` | `evidence/OJ-P21-M01/20261224-205736/` |
| `OJ-P22-M01` | Installer signing pipeline with a self-signed test certificate | DONE (pipeline) - `SELF_SIGNED_INSTALLER_SIGNING_PIPELINE_VERIFIED`; public trust is an owner follow-up | `evidence/OJ-P22-M01/20261224-211743/` |
| `OJ-P23-M01` | Real second physical device (iPhone) over LAN TLS A2A (owner-operated) | DONE - `IPHONE_LAN_TLS_A2A_ACCEPTED` (test CA, LAN) | `evidence/OJ-P23-M01/20261224-212428/` |
| `OJ-P24-M01` | Live local VLM image QA and latency on the production default model (`qwen3.5:4b`, Ollama, CPU-only) | DONE - `LOCAL_VLM_LIVE_QA_ACCEPTED` | `evidence/OJ-P24-M01/20261225-070107/` |
| `OJ-P25-M01` | Final pre-release acceptance & regression campaign (live probes, doctor, full backend/frontend regression, failure triage and fixes) | DONE - `PRE_RELEASE_ACCEPTANCE_ACCEPTED` | `evidence/OJ-P25-M01/20261227-091123/` |
| `OJ-P26-M01` | Production readiness & hybrid intelligence assessment (read-only audit, local model benchmark 2b/4b/9b, readiness scorecard, hybrid routing proposal) | DONE - `PRODUCTION_READINESS_ASSESSED_CONDITIONAL` | `evidence/OJ-P26-M01/20261227-101331/` |
| `OJ-P27-M01` | Commercial foundation hardening (read-only inspection: licensing, dependency attribution, credential protection, API/error security, distribution, privacy/analytics) | IN PROGRESS - `INSPECTION_COMPLETE_FIXES_AWAIT_APPROVAL` | `evidence/OJ-P27-M01/20261227-102638/` |

## Post-v1.0 code commits on the fork branch

| Commit | Change | Targeted verification recorded |
|---|---|---|
| `bcbc66fa` | Repo-local Windows code-signing helper and documentation | signing helper tests / docs consistency |
| `24e03045` | Per-user tenant scoping for durable memory (`Fact.user_id`, scope-aware dedupe/list) | memory + CLI + core + channels: 660 passed / 11 skipped |
| `d4489d5e` | `jarvis connect --sync` through the real `KnowledgeStore` + `IngestionPipeline` + `SyncEngine` with checkpoints and `--path` | connect/doc: 34 passed |
| `365e7eae` | Windows support for `jarvis scan` (BitLocker, `tasklist`, `netstat`, DNS, quick checks) | scan: 50 passed |
| `e29b02bd` | Installable mobile PWA client for the A2A node (`/`, manifest, service worker, icons, CLI `--no-web`; token stays in localStorage; `/a2a/` and `/.well-known/` not cached) | A2A: 56 passed |
| `feee0626` | Real `LORA_FINETUNE` applier (`lora_finetune.py`; `lora_stub.py` kept as backward-compat alias) and real full fine-tuning mode (`LoRATrainer(use_lora=False)`); manual-tier loop still skips without explicit dispatch | learning: 846 passed / 1 skipped / 4 deselected |
| `d36e72c9` | Route email/inbox questions (EN + UZ) to `digest_collect` in chat | live both languages returned real Gmail; targeted server/agent tests 191+118+174 passed |
| `c88a59c0` | Fix TTS route re-resolve regression (track discovered preference in `app.state.tts_preferred`), add 2 regression tests, raise digest subprocess test timeout to 120 s, regenerate tool capability matrix doc | speech routes 25 passed; speech+hud+matrix 79 passed; full suite 16212 passed / 0 failed |

## Pre-release acceptance campaign (OJ-P25-M01)

- Live probes (2026-12-27): `/health`, /v1/info (`qwen3.5:2b`, `jarvis`, `ollama`),
  HUD (`/hud`, `/hud/full`), real Kokoro TTS WAV (142,844 B), faster-whisper
  health, digest API/schedule/history, memory sqlite, tools/agents/models,
  PWA manifest/service worker, traces, feedback/channels/agents health.
- Doctor: 25 ok / 54 warn / 3 info / 2 fail. The 2 fails are historical
  desktop verifier-health `observation_digest` mismatches (real desktop state
  changed between observation and verification), recorded not cleared; vision
  `DEGRADED` during full-suite CPU load was transient (direct OCR probe
  0.44–0.52 s, available=true afterwards).
- Full backend suite run 1: 16,200 passed / 10 failed / 211 skipped
  (20:37). Triage: 7 TTS route test failures caused by the `111e787e`
  re-resolve check discarding injected/mock backends (fixed in `c88a59c0`);
  1 digest subprocess timeout under xdist load (timeout 30 → 120 s; passes
  standalone); 1 wake-word import subprocess timeout (passes standalone
  unchanged); 1 tool matrix doc drift from `d36e72c9` (regenerated).
- Full backend suite run 2 (final): **16,212 passed / 0 failed / 211 skipped**
  (882.32 s). Frontend: 29 files / 168 tests passed; build OK with
  non-blocking warnings.
- Observed, not changed: upstream web UI opt-in "Win a Mac mini"
  giveaway/analytics modal (PostHog/Supabase, opt-out available) — owner
  product decision. A2A node remains a separate process (`jarvis a2a serve`).
- Evidence: `evidence/OJ-P25-M01/20261227-091123/` (probe JSON, doctor JSON,
  frontend outputs, HUD/web screenshots, both full-run logs/XML,
  `MISSION_REPORT.md`, `manifest.json`).

## Production readiness & hybrid intelligence assessment (OJ-P26-M01)

- Read-only audit (no code/config/routing/user-data changes; no paid cloud calls). Verdict:
  **CONDITIONAL** — usable for single-user local daily use with caveats, **not release-ready for
  distribution or shared/multi-user deployment**.
- Scorecard (18 areas): 10 PASS WITH NOTES, 4 PARTIAL (desktop, DB durability, voice, computer control),
  1 FAIL (licensing/distribution), plus partial error handling / security / observability; overall
  CONDITIONAL. See `capability_scorecard.md`.
- Local model benchmark (2026-12-27, 10:01–10:06, i5-12450H / 16.87 GB RAM / RTX 2050 4 GB,
  `think=false`, `num_ctx=16384`, `temperature=0.0`, 3 warm runs, unloaded after):
  `qwen3.5:2b` GPU 25: cold load 9.24 s, warm TTFT 0.12–0.29 s, 37.4–41.4 tok/s, RSS 1.22–1.30 GB,
  VRAM 3155 MB, GPU 92–94 %, power 30–37 W, quality 8/10 (math truncated at 256 tok; Uzbek translation wrong).
  `qwen3.5:4b` CPU-only: cold 7.64 s, warm TTFT 0.28–0.64 s, 10.2–10.4 tok/s, RSS 4.26–4.48 GB,
  VRAM 0, power ~7 W, quality 10/10 heuristic but translation actually wrong ("Itizod divanda uyqoqda.")
  and long-context TTFT 25.65 s; `qwen3.5:9b` GPU 20: cold 13.90 s, warm TTFT 0.28–0.89 s, 9.7–9.8 tok/s,
  RSS 4.28–4.50 GB, VRAM 3755 MB (~290 MB headroom), GPU 42–44 %, power ~21 W, quality 10/10 (correct
  translation "Mushuk divanda uxlayapti.", long-context TTFT 3.31 s). Larger model is not automatically
  better; routing must stay task/cost/latency-aware.
- Daily-use scenarios (9): 4 PASS WITH NOTES (general conversation, complex reasoning, coding, email
  summarization via real Gmail from P25), 2 PARTIAL (voice, desktop understanding), 3 NOT VERIFIED
  (research, live memory retrieval, multi-step task execution); see `daily_use_acceptance.md/.json`.
- Critical release blockers found: licensing/redistribution (MIT vs Apache-2.0 in
  `frontend/src-tauri/Cargo.toml:6`, no NOTICE/third-party licenses, unpinned Ollama sidecar with no
  license bundle); default-install plaintext credential storage (`cryptography` only in optional
  `security-signing` extra); SSE raw exception leak (`server/routes.py:1019–1036,1356–1373`); doctor
  false FAILs from racy full-desktop `observation_digest` (38768.json / 28540.json); vision probe 4 s
  timeout + 300 s negative cache vs 15 s OCR; security-assessment (2026-12-03) P0s not re-verified;
  production code-signing thumbprint unset; API contract mismatch (`/v1/chat/completions` model required
  vs WS fallback) and placeholder routes; analytics built-in bare-IP sslip.io host + PostHog key in source
  (opt-in default off); DB WAL/FK/backup gaps; live config drift (`default_model="qwen3.5:2b"` vs
  blueprint 4b; config SHA `7c60d21c…` vs P25 `ebb76273…`, unchanged by this audit).
- Hybrid intelligence proposal (design only, nothing implemented): reuse `model_catalog.py`,
  `model_health.py`, `engine/cloud.py`, `engine/multi.py`, `server/cloud_router.py`,
  `engine/_discovery.py`, `learning/routing/`, and `INTELLIGENCE_ROUTING_DESIGN.md`; add user-selectable
  LOCAL/HYBRID/CLOUD modes (default LOCAL), task/cost/latency/health-aware routing with fallback and
  cooldown, routing metadata/disclosure, privacy gate and budget guardrails; preserve all §5.2 routing
  invariants. Complexity estimate: P0/P1 fixes ~8–15 dev-days + external signing; security re-audit
  ~5–10+ dev-days; hybrid phases A–D ~10–18 dev-days; cloud benchmark blocked on owner keys/cost approval.
- Evidence: `evidence/OJ-P26-M01/20261227-101331/` (`MISSION_REPORT.md` with 9 sections,
  `capability_scorecard.md`, `model_benchmark.json/.md`, `benchmark.log`,
  `daily_use_acceptance.json/.md`, `manifest.json`).

## Commercial foundation hardening (OJ-P27-M01, inspection phase)

- Read-only inspection of the P26 commercial/release blockers: licensing, credential protection,
  API/error security, distribution security, privacy/analytics. **No code/config/routing/credential/
  telemetry/distribution-default changes**; all fixes await explicit owner approval. Live config
  SHA-256 unchanged (`7c60d21c…`); no secrets read or printed.
- **Verdict: NOT RELEASE-READY** for public distribution (single-user local use remains conditional).
  FAIL areas: Licensing, Credential protection, Distribution & update security; Release verification
  BLOCKED pending approved fixes. See `release_scorecard.md`.
- Licensing: root Apache-2.0 vs `frontend/src-tauri/Cargo.toml:6` MIT; 17 `rust/crates/*` crates lack
  `license`; no `NOTICE`/third-party attribution; no Ollama/model license bundle; sidecar/installers
  unpinned and unchecked; install/update URLs point to upstream `open-jarvis/OpenJarvis`; legal review
  flags recorded (LGPL `python-telegram-bot` core dep, optional GPL voice packages, MPL/Rust `r-efi`,
  upstream/trademark). Lineage/trademark verified from local files only.
- Dependency inventory from local data only: Python 326 entries (155 license-unknown here: 152 not
  installed + 3 `UNKNOWN`), frontend 666 entries (0 missing license metadata; `lightningcss*`/
  `dompurify` MPL-2.0 flags), Rust 907 rows/758 unique (98 unknown: 81 registry crates not in local
  cache + 17 workspace crates without license); full rows in `dependency_inventory.json`.
- Credentials: default install still stores tool/channel credentials in plaintext TOML
  (`cryptography` only in optional `security-signing` extra; adjacent key file); OAuth tokens plaintext
  JSON (owner-only ACL); Python has no OS credential store (`keyring` not installed/depended on);
  Rust desktop uses `keyring` v3 (`OpenJarvis Cloud Keys`, `lib.rs:2173–2294`) for cloud inference keys
  only. No `credentials.toml` exists in this environment; status probe only. OS-store migration
  design proposed and gated on explicit approval.
- API/error security confirmed: SSE raw exception leak (`server/routes.py:1019–1036,1356–1373`) and
  JSON `detail=str(exc)` (`agent_manager_routes.py:1992,2395,2486,2522`; `routes.py:1613`); validation/
  body-size/contract gaps; placeholder routes; no HTTP ingress rate-limit middleware (tool/agent
  `RateLimiter` only). Strengths: constant-time auth, bind safety, security headers/CSP, CORS guard,
  redaction primitives. 2026-12-03 security assessment P0s not re-audited.
- Distribution: Windows `certificateThumbprint: null` + SignPath production gate/pause; macOS
  `signingIdentity: "-"` (no notarization); updater endpoint upstream with minisign key and
  `createUpdaterArtifacts: false`; Ollama sidecar/installers without checksum/pin; no uninstall or
  built-in backup/restore; SQLite WAL/FK gap remains.
- Privacy/analytics: opt-in default OFF, first-run consent, installer default `ANALYTICS_ENABLED=0`,
  backend redaction + allowlist, frontend autocapture/pageviews/session-recording disabled and
  `person_profiles: 'never'`, `ip: false`; concerns: bare-IP `https://34.231.106.201.sslip.io` host,
  public PostHog `phc_` ingestion key in source (value not reproduced), frontend lacks backend
  property filtering/URL metadata, receiving-side IP observation/365-day retention, leaderboard
  Supabase default URL + name/email without deletion path, `APP_VERSION` drift `0.1.0` vs `1.0.1`.
- Fixed issues: none yet (inspection phase). Baseline remains OJ-P25 full suite `16212 passed /
  211 skipped / 0 failed`, frontend 29 files / 168 tests. No suites re-run in P27 (no code changed).
- Proposed scoped fix batches B1–B7 (API sanitization/validation/rate-limit; credential OS-store
  migration [approval]; licensing/attribution [approval + legal]; distribution defaults/integrity
  [approval]; privacy/analytics [approval]; post-fix verification) are in `MISSION_REPORT.md` §10 and
  await explicit owner approval.
- Evidence: `evidence/OJ-P27-M01/20261227-102638/` (10 markdown reports incl. `MISSION_REPORT.md`,
  `licensing_compliance_report.md`, `dependency_attribution_inventory.md`,
  `security_findings.md`, `credential_protection_assessment.md`,
  `distribution_readiness_assessment.md`, `privacy_analytics_assessment.md`,
  `fixed_issues_and_regression_evidence.md`, `remaining_blockers.md`, `release_scorecard.md`,
  `dependency_inventory.json`, `manifest.json`).

## Vision live QA (OJ-P24-M01)

- Model `qwen3.5:4b` on Ollama at `127.0.0.1:11434`; temp `OPENJARVIS_HOME`
  copied from live config; synthetic red-circle / blue-square PNGs.
- Correct answers on all real model runs (`red`, `red` x3, `square`,
  OCR-first fallback `red`); `provider="model"`, `actual_model="qwen3.5:4b"`,
  `model_identity_source="provider"`.
- Cold wall `29.25` s (provider load `13.99` s + prefill `3.75` s + decode
  `0.11` s inside `model_ms=20.03` s); warm color wall `500/688/390` ms
  (P50 `500` ms, observed max `688` ms); shape run `3938` ms.
- OCR-first low-confidence (`0.00 < 0.99`) fallback to the VLM produced the
  expected warning and a correct answer (`1187` ms total).
- `/api/ps`: model loaded with `size_vram=0` (CPU-only, no GPU offload
  observed); before the run `/api/ps` was empty.
- Live config SHA-256 unchanged before/after:
  `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`.
- Limits: synthetic images, two simple questions, single host, n=3 warm runs,
  CPU-only; not a broad VLM benchmark.
- `docs/architecture/vision.md` was updated to replace the stale "no local
  vision model or live inference was verified" boundary statement.

## Owner-required / external follow-ups (not done by the agent)

These items need the owner's hardware, identity, accounts, or a publicly
trusted CA/issuer and are intentionally not claimed as completed:

1. **Publicly trusted code-signing certificate** for the Windows installer /
   binaries (OJ-P22 verified the pipeline with a self-signed test certificate
   only; CSR / production certificate or SignPath thumbprint is owner-owned).
2. **Publicly trusted production PKI / CA** for A2A/TLS and any production
   server certificates (OJ-P17 and OJ-P23 used test CAs; P23 was LAN-only).
3. **Real microphone wake-word / live interaction re-run** on owner hardware
   beyond the OJ-P19 unavailable/degraded + recovery acceptance (the agent does
   not open or operate the microphone).
4. **Real third-party accounts and credentials** (cloud/LLM provider keys,
   OJ pool v2 credentials, any account-bound integrations).
5. **Native mobile app signing** (Apple Developer signing / Android keystore)
   for a store-installable native client; the shipped mobile client is the
   installable PWA in `e29b02bd`.
6. **Optional host tuning:** enabling/validating GPU offload for local VLM
   inference (OJ-P24 ran CPU-only with `size_vram=0`).

## Verification baseline

- Active v1.0 docs consistency: `41/41` checks, `all_consistent=true`.
- Fixed-point check (`OJ-P13-M02/20261223-161200`): `FIXED_POINT: true`,
  41 files, 0 hash/byte mismatches.
- Live config SHA-256:
  `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`
  (1352 bytes).
- Full test suite after post-v1.0 hardening and test alignment
  (`3403c63e`, 2026-12-25): `15986 passed, 227 skipped, 40 deselected,
  0 failed` (1365.35 s). The test alignment commit covered the OJ-P15-P18
  changes: working-bash detection for bash-gated deployment/teardown tests,
  MCP confirmation approval in the boundary-guard test, TTY-simulated refusal
  in the browser confirmation test, privacy-consistent collector assertions,
  and first-wins multi-engine routing in the model-delete test.
- Full test suite after the OJ-P25-M01 fixes (`c88a59c0`, 2026-12-27):
  `16212 passed, 211 skipped, 0 failed` (882.32 s). Frontend: `29` test
  files / `168` tests passed; `npm run build` succeeded.
- Post-v1.0 commit history on the branch: merge `6715fabb`, then
  `bcbc66fa`, `24e03045`, `d4489d5e`, `365e7eae`, `e29b02bd`, `feee0626`,
  `b86d3e18` (post-v1.0 docs + OJ-P24-M01 evidence), `3403c63e` (test
  alignment), then `d36e72c9` (email/inbox chat routing) and `c88a59c0`
  (TTS re-resolve fix + tool matrix sync) and the OJ-P25-M01 evidence commit.
  Earlier post-v1.0 mission evidence commits (`0a264f03` through
  `38b75492`) precede the merge. Push to the remote is done by the owner from
  GitHub Desktop when credentials are not available in this shell.
