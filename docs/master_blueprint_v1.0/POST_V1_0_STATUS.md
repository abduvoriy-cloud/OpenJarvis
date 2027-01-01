# Post-v1.0 status (informational)

- **Updated (UTC):** 2026-12-29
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
| `OJ-P27-M02` | Commercial foundation hardening (B1 API/error sanitization + limited B2 validation/body limit/422 sanitization/HTTP ingress rate limiting + B3 credential protection; B7 verification; B4 licensing/attribution + B5 distribution/supply-chain/durability + B6 privacy/analytics/leaderboard withdrawal; P0-1 API contract + P0-2 error leaks + P0-3 doctor false-FAILs + P0-4 security re-audit + P0-5 frontend cleanup + P0-6 DB backup/restore CLI + P0-7 final regression/live checks) | IN PROGRESS - `B1_B6_P0_IMPLEMENTED` (committed in `f20382be` and pushed to origin/main (2026-12-29); public-release verdict remains **NOT RELEASE-READY** pending legal review and owner signing/release credentials) | `evidence/OJ-P27-M02/20261227-133506/` (B7), `evidence/OJ-P27-M02/20261227-150535/` (B3), `evidence/OJ-P27-M02/20261227-165116/` (B4-B6), `evidence/OJ-P27-M02/20261227-142917/` (P0-1..P0-7) |
| `OJ-P28` | Ultimate OpenJarvis personal AI ecosystem upgrade (post-v1.0 U1–U5 upgrades: backup verify/list, two-tier capture verifier, healthz/version/info endpoints, AdminPanel version; Phase 0 audit; chat-capability/embedding routing fixes; CLI lazy DigestStore import; truthful `ask --json` model reporting; server embedding fallback fix; live end-to-end probes and 18-scenario acceptance status) | IN PROGRESS - `OJ_P28_INCREMENTAL_UPGRADES_VERIFIED` (committed in `f20382be` and pushed to origin/main (2026-12-29); ecosystem **NOT** claimed Personal Production-Ready — legal, signing, hardware, account and live GUI/voice/stability items remain) | `evidence/OJ-P28/20261228-045425/` (report, U report, acceptance summary, regression logs, manifest) |
| `OJ-P29` | Ultimate Personal JARVIS full-system upgrade (audit-first security/observability hardening: Fernet-encrypted DB backups by default with key outside backup dir + legacy v1 compatibility, restore-target confinement, cross-process model-health persistence with bounded/redacted snapshots, direct-CLI-ask model-health observation fix, backup docs, regression tests, isolated live probes, 20-scenario acceptance status) | IN PROGRESS - `OJ_P29_SECURITY_OBSERVABILITY_UPGRADES_VERIFIED` (committed in `f20382be` and pushed to origin/main (2026-12-29); ecosystem **NOT** claimed Personal Production-Ready — legal, signing, hardware, account, soak and live GUI/voice items remain) | `evidence/OJ-P29/20261228-055712/` (report, acceptance summary, probe evidence, regression logs, manifest) |
| `OJ-P30` | Real-world acceptance and production verification (backup/key security and restore refusals, Windows keyring credential clarification, wake/STT/TTS/mic/barge-in live diagnostics + unit tests, GUI routes/controls/chat and Tauri launch-risk audit with screenshots, Gmail/iPhone handoff status, health 27 unknown-outcome explanation and model-health probe, 8-minute stability/resource soak) | IN PROGRESS - `OJ_P30_ACCEPTANCE_VERIFIED_WITH_PARTIALS` (committed in `f20382be` and pushed to origin/main (2026-12-29); ecosystem **NOT** claimed Personal Production-Ready ? real Tauri launch, real-mic acceptance, live Gmail/iPhone recheck, long soak and prior legal/signing/hardware blockers remain) | `evidence/OJ-P30/20261228-062549/` (report, acceptance summary, probes, GUI screenshots, soak logs, manifest) |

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
| `f20382be` | Complete OJ-P27-M02 through OJ-P36 post-v1.0 hardening (403 files) | backend targeted 1555 passed; admission/fault suites 212 passed; frontend 186 passed + build OK |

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


## Commercial foundation hardening (OJ-P27-M02, B1 + limited B2 + B3 implementation / B7 verification)

- Owner-approved slice implemented: **B1** API/error sanitization, **limited B2** input
  validation/bounds, request body-size limit, sanitized 422 responses, and HTTP ingress rate
  limiting, plus **B3** credential protection for private/personal use. (At the time of that
  slice, B4-B6 were not yet approved; they were subsequently approved and implemented — see
  the B4-B6 section below.) Legal review remains required for licensing/attribution.
  **Verdict remains NOT RELEASE-READY** for public distribution.
- B1: new `server/error_utils.py` (static client messages, full server-side exception logging,
  redacted/bounded validation messages). Sanitized SSE/JSON error paths in `routes.py`,
  `stream_bridge.py`, `research_router.py`, `agent_manager_routes.py`, `api_routes.py`,
  `connectors_router.py` (incl. OAuth HTML escaping and checkpoint error translation),
  `digest_routes.py`, `hud_routes.py`. Curated contracts preserved (`_translate_sync_error`
  mappings, connector validation messages, memory backend hint, OAuth headings, speech
  `last_error`, live-status diagnostics). Residual outside approved scope:
  `channel_bridge.py` raw exception/type in failure reason.
- Limited B2: new `server/request_guards.py` (env-only settings: `OPENJARVIS_MAX_REQUEST_BODY_BYTES`
  default 32 MiB, `OPENJARVIS_HTTP_RATE_LIMIT_ENABLED` default true,
  `OPENJARVIS_HTTP_RATE_LIMIT_RPM` default 600, `OPENJARVIS_HTTP_RATE_LIMIT_BURST` default 120).
  `RequestSizeLimitMiddleware` (sanitized 413, Content-Length precheck + chunked max+1 buffering,
  body replay, WS bypass) and `HttpRateLimitMiddleware` (per-client-IP token bucket, sanitized 429 +
  `Retry-After`, health/OPTIONS exemptions, bounded bucket eviction, WS bypass). Middleware order:
  CORS -> RateLimit -> BodyLimit -> Auth -> Timezone -> SecurityHeaders -> app. Sanitized 422 handler
  strips `input`/`ctx`/`url`. `models.py` adds bounded chat request/message fields. Model
  fallback behavior and placeholder endpoints unchanged.
- B3 (owner-approved, personal-use hardening): core deps add `cryptography>=43` and
  `keyring>=25` (compatibility `security-signing` extra retained). `core/credentials.py` adds
  encrypted-by-default storage with `OPENJARVIS_CREDENTIAL_BACKEND` selection (`auto` default,
  `file` force encrypted file, `keyring` prefer OS keyring with encrypted-file fallback, unknown
  fails safe to `file`), OS-keyring tool/connector credential storage, encrypted-file fallback
  with adjacent key sidecar, legacy plaintext read compatibility, `.corrupt-*` preservation,
  read-back-verified migration/rollback, secure connector marker files preserving `Path.exists()`
  semantics, and delete verification/restoration. Connector integrations (`oauth`, Strava,
  Spotify, GitHub notifications, Oura, Weather, Google Tasks) and deep-research token detection
  use the secure helpers. New `jarvis credentials status|migrate|backup|restore` CLI
  (`cli/credentials_cmd.py`); backup is encrypted with adjacent key, refuses overwrite, skips
  keyring entries unless `--include-keyring`; restore validates before writing and verifies
  read-back; output is secret-free. `credential_store_status` adds `backend`,
  `keyring_available`, `stored`; doctor/docs updated. No live migration/backup/restore was run
  against owner data; tests use synthetic secrets only, force the file backend, and inject an
  in-memory fake keyring.
- Tests: new `tests/server/test_request_guards.py` (40 passed) and
  `tests/server/test_error_utils.py` (10 passed), new/updated credential and CLI tests
  (`tests/core/test_credentials.py`, `tests/cli/test_credentials_cmd.py`,
  `tests/cli/test_doctor_cmd.py`, `tests/docs/test_credentials_encryption_doc.py`), plus B3
  deep-research detection tests and B1/B2/B3 regression tests across server/connector suites.
  Latest focused credential/deep-research/doctor/docs/weather/packaging run: **208 passed**
  (30.52 s). Latest combined `tests/server tests/security tests/connectors`: **2440 passed,
  48 skipped, 5 deselected** (131.31 s). Frontend `npm test`: **29 files / 168 tests passed**;
  `npm run build` not run to avoid the pre-existing dirty `frontend/tsconfig.tsbuildinfo`. Full
  backend suite from B7 (pre-B3, not rerun after B3): **16283 passed, 210 skipped, 42 deselected,
  1 failed** (2646.73 s); the single failure was the environment-sensitive live desktop pointer
  test `tests/tools/test_desktop_live.py::TestLivePointerReadback::test_cursor_position_and_same_point_move_verify`,
  which passed on immediate isolated rerun (`1 passed`, 4.85 s) and is unrelated to B1/B2.
- Integrity: live config SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`
  (3,358 bytes) unchanged after B3; routing/voice/startup settings unchanged (blueprint main
  `qwen3.5:4b` CPU-only, `qwen3.5:2b` fast lane default off, `qwen3.5:9b` explicit-only,
  offload 25/0/20); pre-existing dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/`
  untouched; no commit or push performed at that time (HEAD was `ac90c996` then; this work was later committed in `f20382be` and pushed to origin/main (2026-12-29)).
- Evidence: `evidence/OJ-P27-M02/20261227-133506/B7_VERIFICATION_REPORT.md` and manifest;
  `evidence/OJ-P27-M02/20261227-150535/B3_CREDENTIAL_PROTECTION_REPORT.md` and manifest.

## Commercial foundation hardening (OJ-P27-M02, B4 + B5 + B6 implementation)

- Owner-approved **B4–B6** implemented for private/personal use and committed in `f20382be` and pushed to origin/main (2026-12-29); no public
  release is claimed. **Verdict remains NOT RELEASE-READY** (legal review and owner
  signing/release credentials outstanding). Live config unchanged (3,358 bytes, SHA-256
  `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`); routing/voice/startup
  invariants untouched.
- **B4 licensing/attribution:** license metadata aligned to Apache-2.0 across `frontend/package.json`,
  `frontend/src-tauri/Cargo.toml`, and Rust workspace crates; added `NOTICE`, generated
  `THIRD_PARTY_NOTICES.md` via `scripts/generate_third_party_notices.py`, and
  `tests/deployment/test_license_metadata.py`. Offline-unresolvable dependency rows remain `UNKNOWN`
  and no legal-clearance conclusion is made.
- **B5 distribution/supply-chain/durability:** Ollama pinned to `v0.40.26` with SHA-256 checks on all
  download assets (macOS/Linux/Tauri script, Windows installer, POSIX installer); Windows installer
  SHA-256 + Authenticode verification, `-SkipModel`, fork defaults; Tauri updater disabled
  fail-closed (`active: false`, empty `pubkey`, fork endpoint) until an owner key exists; SQLite
  WAL/FK/busy_timeout defaults in session stores; uninstall/backup docs; integrity tests
  (`tests/deployment/test_supply_chain_integrity.py`, `test_windows_arm64_desktop.py`). Production
  Windows SignPath/Authenticode cert, macOS notarization, owned release channel and minisign key
  custody remain owner actions.
- **B6 privacy/analytics/leaderboard:** analytics ships no built-in host/key (empty defaults);
  sending fails closed unless both explicit `[analytics] host` and `key` are configured
  (`AnalyticsConfig.is_configured()`/`resolved_key()`); identity returns empty key/anon ID, no anon
  ID file or SDK init without config; installer sends no beacon/no prompt unless env host+key set;
  frontend mirrors Python property allowlist + PII sanitizer and reads app version from
  `package.json` via Vite `define`; Supabase URL default removed and leaderboard disabled unless
  both explicit env values set; leaderboard withdrawal via `deleteSavings(anonId)` DELETE plus UI
  **Stop Updates** / **Delete Entry** with honest failure reporting (actual delete requires configured
  Supabase RLS allowing anon-key delete by `anon_id`); `docs/telemetry.md` rewritten for
  fail-closed/no-default analytics, CIDR/IP and retention honesty, and withdrawal.
- Tests: focused backend analytics/install/deployment run **130 passed**; analytics trio **42 passed**;
  frontend `npm test` **30 files / 174 tests passed**; `npx tsc --noEmit` exit 0; broader
  server/security/connectors/deployment/windows-prereq run **2541 passed, 66 skipped, 5 deselected**;
  scan found no `sslip.io`, old PostHog key, or old Supabase URL in shipped code/installer/telemetry doc.
- Live credential actions (secret-free): `credentials status` shows backend `none`, no stored
  credentials, keyring and encryption available; `credentials migrate --yes` no-op (8 connector files
  already in OS keyring); encrypted backup written to
  `C:/Users/i7/AppData/Local/Temp/opencode/jarvis-credentials-backup-20261227.enc` (+ `.key`)
  with 0 tool sections / 0 connector
  files; keyring entries skipped by default (`--include-keyring` not passed).
- Hygiene: all work committed in `f20382be` and pushed to origin/main (2026-12-29); pre-existing dirty
  `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` untouched; no secrets printed or written.
- Evidence: `evidence/OJ-P27-M02/20261227-165116/B4_B6_COMMERCIAL_HARDENING_REPORT.md` and manifest.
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

## OJ-P28 — Ultimate OpenJarvis Personal AI Ecosystem Upgrade (post-v1.0, 2026-12-28)

- **Status:** IN PROGRESS — incremental real fixes and live evidence delivered, committed in `f20382be` and pushed to origin/main (2026-12-29). Whole-ecosystem **Personal Production-Ready is NOT claimed**; no completion
  percentage is invented. Evidence: `evidence/OJ-P28/20261228-045425/OJ_P28_REPORT.md`,
  `U_UPGRADES_REPORT.md`, `acceptance_summary.json`, `backend_regression.txt`,
  `frontend_tests.txt`, `manifest.json`.
- **U upgrades consolidated (pre-OJ-P28):** U1 backup `create/verify/list/restore` CLI (live 6-backup
  verify/list OK + isolated restore marker); U2 two-tier screen-capture verifier (exact SHA-256 then
  32x32 luminance perceptual token <=2%); U3 skipped (doctor/health JSON already existed); U4
  `/healthz`, `/api/version`, `/v1/info` version+uptime (live HTTP 200); U5 AdminPanel version display.
- **Defects fixed:** (1) chat-capability requirement + embedding-model filtering across orchestration
  capabilities/router/coordinator, `cli/ask.py`, `agents/executor.py`, and `cli/serve.py` default
  fallback (fresh-config server no longer advertises/routes `nomic-embed-text:latest`); (2) CLI
  startup lazy-loads `DigestStore` inside digest command (10.5 s -> 4.1 s; `--version` 10.66 s ->
  4.33 s); (3) `ask --json` reports the model that actually executed plus `actual_models` and
  `requested_model` on mismatch. Regression tests added in `tests/orchestration/test_capabilities_router.py`,
  `tests/agents/test_executor.py`, `tests/cli/test_ask_orchestration_surface.py`,
  `tests/cli/test_digest_cmd.py`, `tests/cli/test_serve_model_resolution.py`.
- **Tests:** broad backend `3840 passed, 4 skipped, 0 failed` (326.32 s) across `tests/cli`,
  `tests/orchestration`, `tests/agents`, `tests/tasks`, `tests/server`, `tests/core/test_backup.py`,
  `tests/core/test_verifier_health.py`, `tests/tools/test_desktop_intelligence.py`; targeted post-fix
  **84 passed** + server model resolution **4 passed**; frontend `npm test -- --run` **30 files / 174
  tests passed**, `npx tsc --noEmit` exit 0; earlier U runs 231 + 4 passed / broad 1070 passed; `doctor`
  16 passed, 64 warnings, 0 failures.
- **Live probes:** `jarvis ask` simple OK (`qwen3.5:4b`, wall ~90.5 s, orchestration 11.9 s, no
  embedding model in routing); complex 2-step coding ask correct (`qwen3.5:4b`, wall 266.5 s concurrent,
  internal 202.1 s); missing-model request ran `qwen3.5:4b` and JSON reporting fixed; vision OCR exact
  on generated PNG (`OPENJARVIS OCR TEST 42`); `computer observe` real (`simulated=false`, 3018.79 ms);
  browser SSRF blocked `127.0.0.1` with `permission_denied`; isolated memory lifecycle (duplicate,
  conflict exit 3 + resolve discard + consolidate + separate-process recall) passed; backup/restore
  round-trip marker restored; task plan/run/approval/verification + duplicate refusal passed; isolated
  server smoke `/healthz`, `/api/version`, `/v1/info` 200 with `qwen3.5:4b` and uptime 4.398 s (process
  terminated).
- **Phase 14 status (18 scenarios):** PASS 1, 3, 4, 7, 10, 13; PARTIAL 2, 8, 9, 11, 15, 17, 18;
  NOT VERIFIED 5, 6, 12, 14, 16. Details per scenario in `OJ_P28_REPORT.md`.
- **Live config/guardrails:** config unchanged 3,358 bytes SHA-256
  `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; routing/offload/voice/startup
  invariants untouched; no cloud calls/secrets; dirty `frontend/tsconfig.tsbuildinfo` and `uploads/`
  preserved; no commit/push/reset/clean at that time (later committed in `f20382be` and pushed to origin/main (2026-12-29)).
- **Open blockers:** legal/licensing review and `UNKNOWN` attribution rows; production signing
  (Windows Authenticode/SignPath, macOS notarization) and owner update channel/minisign key custody
  (updater disabled); Supabase project + RLS anon delete policy; live config drift
  `intelligence.default_model = "qwen3.5:2b"` vs blueprint 4b left untouched; real microphone/barge-in
  hardware acceptance, camera, public PKI, iPhone live handoff, cloud/Gmail credentials; `health --json`
  remains `unverified` (27 unknown action outcomes, zero model observations); `reliability-status`
  `not_present`; keyring backend `none`; DB backups plaintext; TTS ~35 s; no soak/live GUI visual
  acceptance; PWA offline/install not re-verified.
## OJ-P29 — Ultimate Personal JARVIS Full-System Upgrade (post-v1.0, 2026-12-28)

- **Status:** IN PROGRESS — audit-first security/observability fixes and live evidence delivered,
  committed in `f20382be` and pushed to origin/main (2026-12-29). Whole-ecosystem **Personal Production-Ready is NOT claimed**;
  no completion percentage is invented. Evidence: `evidence/OJ-P29/20261228-055712/OJ_P29_REPORT.md`,
  `acceptance_summary.json`, `probe_evidence.json`, `backend_regression.txt`, `frontend_tests.txt`,
  `manifest.json`.
- **Audit findings:** stub scan found no accidental stubs (`stage_router.py`, `workspace_audit.py`,
  `memory/store.py` only abstract/interface `NotImplementedError`; `reliability-status` `not_present`
  intentional; credential backend `none` expected when nothing stored). Existing resource components:
  `security/rate_limiter.py`, `orchestration/residency.py`, `observability/performance.py`; no dedicated
  unified resource manager found (scenario 20 assessed PARTIAL, not claimed complete).
- **Defects fixed:** (1) plaintext DB backups replaced by Fernet-encrypted manifest v2 by default
  (`core/backup.py`, `cli/backup_cmd.py`): owner-only key at `<OPENJARVIS_HOME>/backup.key` (outside
  the backup dir, never overwritten, invalid key is a hard error), per-record ciphertext `sha256` plus
  `plaintext_sha256`/`plaintext_bytes`, in-memory SQLite image (`VACUUM` + `serialize`) validated with
  `PRAGMA quick_check`, wrong-key/tampered backups refused before writing, `--key-file`/`--no-encrypt`,
  legacy plaintext v1 verify/restore compatible, forged v1 `encrypted: true` rejected; (2) restore now
  ignores the manifest-recorded `config_dir` as a write target and uses explicit/active
  `get_config_dir()` (portable fresh-home restore; moved/foreign manifest cannot redirect writes);
  (3) default `ModelHealthRegistry(persist=True)` mirrors observations to
  `<OPENJARVIS_HOME>/model_health/<pid>.json` atomically (bounded 64 files/7 days, validates records,
  ignores malformed/future entries, merges other processes on reads; injected registries in-memory);
  persisted error strings bounded to 300 chars and redacted via `redact_text`; (4) direct CLI
  `jarvis ask --agent ''` now records measured success/`EngineConnectionError` outcomes via
  `_observe_direct_model_call` so `health --json` sees direct-mode calls.
- **Docs:** encrypted backup guidance added to `docs/user-guide/security.md` (`## Database backups`),
  `docs/getting-started/install.md`, and `docs/user-guide/cli.md` (`## jarvis backup`);
  `tests/docs/test_backup_docs.py` (4 tests) guards docs and CLI `--help`.
- **Tests:** targeted OJ-P29 suite (backup, model health, direct ask health, backup docs, credentials,
  snapshot/runtime status/performance) **181 passed** (20.69 s); ask suite **76 passed** (35.13 s);
  broad backend **5301 passed, 49 skipped, 0 failed, 1037 warnings** (790.27 s, exit 0) across
  `tests/cli`, `tests/orchestration`, `tests/agents`, `tests/tasks`, `tests/server`,
  `tests/core/test_backup.py`, `tests/core/test_credentials.py`, `tests/core/test_verifier_health.py`,
  `tests/intelligence/test_model_health.py`, `tests/observability`, `tests/docs`, `tests/security`,
  `tests/tools/test_desktop_intelligence.py`; frontend `npm test -- --run` **30 files / 174 tests
  passed**, `npx tsc --noEmit` exit 0.
- **Live probes (isolated homes, no live-home writes):** probe #1 all 15 backup/credential checks true
  — ciphertext `.bak`, key in home not backup dir, plaintext marker absent from ciphertext, verify/list
  ok, restore restored marker, wrong-key and tampered verify/restore refused with marker intact,
  fresh-home restore ok, legacy plaintext v1 verify ok. Probe #1 found direct ask wrote no snapshot;
  fixed. Probe #2 after fix: `jarvis ask -m qwen3.5:2b --no-stream --no-context --agent ''` exit 0
  output `pong` (18.825 s); snapshot written; separate-process `health --json` exit 0 with
  `model_availability.status = "available"`, count 1 (`qwen3.5:2b`/`ollama`, 1 success, 0 failures,
  `avg_latency_ms = 2499.382`), `active_components = ["model_runtime"]`,
  `unknown_outcome_count = 0`, `intervention_needed = false` (overall still `unverified`).
- **Phase 14 status (20 scenarios):** PASS 1, 3, 4, 7, 11, 15; PASS WITH NOTES 17; PARTIAL 2, 9, 10,
  12, 16, 18, 20; NOT VERIFIED 5, 6, 8 (BLOCKED: 0 cameras), 13, 14, 19. Details in `OJ_P29_REPORT.md`.
- **Live config/guardrails:** config unchanged 3,358 bytes SHA-256
  `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; routing/offload/voice/startup
  invariants untouched; no cloud calls/secrets; dirty `frontend/tsconfig.tsbuildinfo` and `uploads/`
  preserved; no commit/push/reset/clean at that time (later committed in `f20382be` and pushed to origin/main (2026-12-29)).
- **Open blockers:** legal/licensing review and `UNKNOWN` attribution rows; production signing
  (Windows Authenticode/SignPath, macOS notarization) and owner update channel/minisign key custody
  (updater disabled); Supabase project + RLS anon delete policy; live config drift
  `intelligence.default_model = "qwen3.5:2b"` vs blueprint 4b left untouched; real microphone/barge-in
  hardware acceptance, camera hardware, public PKI, iPhone live handoff, cloud/Gmail credentials;
  live-home `health --json` overall remains `unverified` (pre-existing unresolved action outcomes);
  `reliability-status` `not_present`; keyring backend `none`; legacy plaintext DB backups; TTS ~35 s;
  no soak/live GUI visual acceptance; PWA offline/install not re-verified; no unified resource manager.

## OJ-P30 ? Real-World Acceptance & Production Verification (post-v1.0, 2026-12-28)

- **Status:** IN PROGRESS ? local-only real-machine acceptance evidence delivered, committed in `f20382be` and pushed to origin/main (2026-12-29); no product code/config/user-data changed. Whole-ecosystem **Personal
  Production-Ready is NOT claimed**; no completion percentage is invented. Evidence:
  `evidence/OJ-P30/20261228-062549/OJ_P30_REPORT.md`, `acceptance_summary.json`, probe JSONs,
  `screenshots/` (11 PNGs), soak JSON/JSONL, `manifest.json` (32 files, hashes verified).
- **Checks and verdicts:** (1) Backup **PASS** ? isolated Fernet-encrypted backup for synthetic DBs,
  ciphertext `.bak` starts `gAAAAAB?`, key at `<home>/backup.key` outside backup dir with Windows
  DACL owner-only `DESKTOP-7FD5FBN\i7:(F)`, verify/restore fresh-home OK, no-overwrite/wrong-key/
  tampered/missing-key refused exit 1, custom `--key-file` and legacy plaintext OK; key-loss risk HIGH
  (co-located, unrecoverable, no escrow/rotation); live home has no backup yet. (2) Credentials
  **PASS (clarified)** ? keyring 25.7.0, active `WinVaultKeyring` (priority 5), preference `auto`,
  keyring/crypto available; `credential_store_status()` reports `backend=none` only because it inspects
  `credentials.toml`/tool credential sections (absent in live home); `cmdkey /list` has 9 OpenJarvis
  generic targets + 8 connector secret targets and all 8 connector markers (25-byte
  `{"storage":"os-keyring"}`) match; no secrets read/printed, no migration. (3) Voice **PARTIAL** ?
  startup `OpenJarvis Wake.vbs` present, listener PID 45752/21012 running, live state enabled/armed/
  listening, mic owner `wake-listener`, mic open, degraded false, wakes 3, turns 1, failures 0,
  first_response_ms 34532, tts_init_ms 104047; diagnostics barge_in 643 (9 stop-applied, gate/no_speech
  522, match/no_match 13, stale 3 with STT ms 1625/456172/350328), TTS 38 completed/9 interrupted/60
  skipped, STT 58 completed/19 empty/30 skipped, 4 error-ish records; unit tests
  `tests/speech/test_barge_in.py tests/cli/test_wake_cmd.py tests/server/test_speech_routes.py -q`
  **145 passed in 38.34 s**; real-mic acceptance not performed. (4) GUI/Tauri **PARTIAL** ? prebuilt
  `openjarvis-desktop.exe` (22,400,736 bytes, 2026-12-25T06:30:08Z, SHA-256 `ae72116d?01e9c`) is stale
  vs static index (2026-12-27T03:46:16Z) and was **not launched** (Rust resolves live `~/.openjarvis`,
  live `inference.json` would auto-start backend on 8000, startup writes Credential Manager); browser
  verification via Vite dev + Playwright against isolated temp backend: all 7 routes render with 0 page/
  console/HTTP>=400 errors, nav clicks, Ctrl+K, Light/Dark/System toggle, chat `qwen3.5:4b` reply ?ok?
  in 12.53 s wall (UI 11.8 s); mutating controls untouched; 11 screenshots. (5) Gmail/iPhone **PARTIAL**
  ? Gmail keyring marker matches Credential Manager, 14 `tool:digest_collect` succeeded/not_verified
  history receipts (last 1798430359.13), no live fetch re-run; prior iPhone `IPHONE_LAN_TLS_A2A_ACCEPTED`
  (OJ-P23-M01, 2026-12-25) not re-verified live; ports 8080/8443/8765 closed, credentials/devices
  untouched. (6) Health **PASS (investigation)** ? live `health --json` exit 0, `unknown_outcome_count=27`
  = succeeded+not_verified DB receipts by design of `observability/snapshot.py::_history_data` lines
  711-716 (`digest_collect` 14, `text_to_speech` 5, `web_search` 3, `desktop_status` 2, `agent_list` 2,
  `desktop_open_app` 1; DB 46 receipts), not data loss; live `model_availability.count=0, status=unknown`
  truthful (no live `model_health` dir); isolated direct ask (`qwen3.5:2b`, exit 0, 55.31 s) wrote
  `model_health/20704.json` and isolated health reported available, 1 success/0 failures,
  `avg_latency_ms=13232.477`, `unknown_outcome_count=0`, overall still `unverified`. (7) Stability
  **PARTIAL** ? 8-minute soak (06:20:19?06:28:19 UTC): 47 samples, health 47/47, 0 chat/server errors;
  CPU mean 31.63% (max 43.2), RAM used mean 12949.44 MB (max 13572.4), RAM avail min 2515.3 MB of
  16087.7; GPU 3002/4096 MB constant, util 1?17%, temp 45.47?53.31 ?C; server RSS 105.1?150.7 MB;
  wake listener RSS 51.9?53.5 MB, CPU mean 21.57%; chat 9.407 s cold then 0.391/0.561/0.518/0.497 s
  warm; `ollama ps` 100% GPU ? 35%/65% CPU/GPU; only 8 min, not long-term.
- **Clarifications (no false PASS found):** ?keyring backend none? wording clarified; model-health zero
  in live home is truthful, not a broken collector; OJ-P29 owner-only key claim reproduced via Windows
  DACL. No product changes made; narrowing the 27 unknowns requires separate permission/semantics change.
- **Cleanup/guardrails:** isolated probe server (PIDs 20180/20696) and GPU sampler stopped; live wake
  listener untouched; config unchanged 3,358 bytes SHA-256
  `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; dirty `frontend/tsconfig.tsbuildinfo`
  and `uploads/` plus prior work preserved (later committed in `f20382be` and pushed to origin/main (2026-12-29)); no commit/push/reset/clean/checkout at that time.
- **Open blockers:** real Tauri exe launch/native path (needs separate permission + rebuild + isolated
  launch), real-mic wake/barge-in acceptance + slow TTS/STT anomalies, live Gmail/iPhone re-verification,
  live `health` overall `unverified`, live API server down with stale `server.pid` 36236, no live
  encrypted backup/key escrow yet, long soak, plus prior legal/licensing, signing/update channel,
  Supabase RLS, camera hardware (0 devices), public PKI, and live config drift (`default_model=qwen3.5:2b`).

## OJ-P31 — Critical Gap Closure & Real Acceptance Preparation (post-v1.0, 2026-12-28)

- **Status:** COMPLETE for this mission (committed in `f20382be` and pushed to origin/main (2026-12-29)); P31 work adds backup key recovery tooling, STT concurrency fix, docs/tests and evidence; live config/keys/backups/credentials untouched. Whole-ecosystem **Personal Production-Ready is NOT claimed**; no completion percentage is invented. Evidence: `evidence/OJ-P31/20261228-145005/OJ_P31_REPORT.md`, `acceptance_summary.json`, probe JSONs, `screenshots/` (27 PNGs), soak JSON/JSONL + aborted runs, `manifest.json` (64 files, hashes verified).
- **Checks and verdicts:** (1) Backup **PASS** — recovery kit `openjarvis-backup-key-kit` v1 (scrypt+Fernet, min 12-char passphrase, owner-only, no overwrite), key status, recover with wrong-passphrase/malformed/out-of-range-KDF/existing-different-key refusals unless overwrite, rotation archives old key to `backup.keys/<key_id>.key` and archived-key fallback verifies/restores old backups; `pytest tests/core/test_backup.py tests/core/test_backup_key_recovery.py tests/docs/test_backup_docs.py -q` **30 passed in 11.88 s**; isolated CLI probe passed; live home still has no encrypted backup/recovery kit. (2) Voice **PARTIAL** — isolated fresh-process stages: wake import 17,781.7 ms + load 5,110.6 ms; STT import 21,796.4 ms + load 8,455.7 ms + 1 s sine transcribe 84,853.5 ms (VAD-empty two decodes); LLM one-token 612.4 ms; TTS import 17,142.5 ms + warm 24,574.0 ms + synth 2,386.0 ms; earlier first Kokoro import 55.73 s; no duplicate Kokoro load found; shared `WhisperModel` serialized with per-instance `RLock` + concurrency test; `pytest tests/speech -q` **1381 passed, 1 skipped in 398.24 s**; real-mic/barge-in **NOT VERIFIED**, live latency not re-measured, 84.9 s VAD-empty STT anomaly remains. (3) Tauri/GUI **PARTIAL** — `npm run build:tauri` exit 0; isolated cargo release rebuild exit 0 in 3m47s → temp `openjarvis-desktop.exe` 22,927,872 B SHA-256 `24440b517c94c827ed8b2beffd3c9afaec8a8a0c622d4ee7cee0d9ba21168ea0`; live stale exe untouched 22,400,736 B SHA-256 `ae72116d6b5c4bab962f6e931ffaaf865894c30f8862c8b80686e74ba0d01e9c`; native launch/invoke **NOT VERIFIED** (startup `secure_store_set(PENDING_INFERENCE_API_KEY, "")` writes Windows Credential Manager even with isolated HOME); web-path acceptance on Vite+Playwright against isolated backend: 7/7 routes, 7/7 nav, 0 console/page/HTTP≥400 errors, 43 navigation-aborted fetches, theme/memory toggle/agents modal/system panel/Data Sources tabs/Settings sections, chat `qwen3.5:2b` preload 11.99 s + send total 14.44 s reply `ok`, 27 screenshots; mutating controls not clicked. (4) Gmail/iPhone **PARTIAL** — Gmail marker `storage: os-keyring`, live `history.db` 14 `digest_collect` succeeded/not_verified receipts; prior iPhone OJ-P23-M01 evidence 10 files hashed, decision `IPHONE_LAN_TLS_A2A_ACCEPTED`, task `1292d4d67f6542eb`, output `echo:salom iphone`, 2026-12-25; no live fetch/handoff, auth/devices untouched. (5) Stability **PARTIAL** — v3 2026-12-28T11:54:05Z→2026-12-28T12:55:06Z UTC, 3660.2 s (61 min), 363 samples, last t=3650 s, max gap 20 s, health 355/363, errors_n=8, server-log errors=0, Kernel-Power 506/507 Modern Standby events 0; CPU mean 39.95% (max 92.7%), RAM used mean 13,294.77 MB (max 14,949.8 MB), avail min 1137.8 MB, GPU max 3161 MB, wake RSS 45.8–1867 MB CPU mean 35.01%, backend RSS 89.8–94.2 MB; chat 41/41 OK, response OK 41/41, latency min/mean/max/p95 3.34/7.31/16.25/14.49 s, first 14.489 s cold then warm 3.343–16.254 s; v3 used Power Request SystemRequired+DisplayRequired; v1/v2 Modern-Standby-affected runs archived under `aborted_runs/`; scope is isolated temp-home backend + live local Ollama, not native Tauri WebView or multi-hour thermal test.
- **Cleanup/guardrails:** isolated backend server PIDs 25084/26400/31652 and Vite stopped; soak PIDs exited; live wake listener PIDs 45752/21012 and live Ollama PIDs 14244/45180 untouched; live config unchanged 3,358 bytes SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live stale exe untouched; dirty `frontend/tsconfig.tsbuildinfo`, untracked `uploads/` and prior OJ-P27..P30 work preserved (later committed in `f20382be` and pushed to origin/main (2026-12-29)); no commit/push/reset/clean/checkout at that time, no live backup/key/credential access or migration.
- **Open blockers:** native Tauri exe launch/invoke path and stale live exe replacement (need permission + safe Credential Manager mechanism); real-microphone wake/barge-in acceptance; TTS cold init and 84.9 s VAD-empty STT decode anomaly; live Gmail fetch/digest and live iPhone handoff (need separate permission); live-home encrypted backup + recovery kit creation; long-term/multi-hour thermal soak and native WebView soak; prior blockers remain: legal/licensing, signing/update channel, Supabase RLS, camera hardware (0 devices), public PKI, live config drift `default_model=qwen3.5:2b`, live health overall `unverified`.

## OJ-P32 — Partial Closure, Voice Hardening & Full Ecosystem Upgrade (post-v1.0, 2026-12-29)

- **Status:** PARTIAL — isolated milestones M01–M07 PASS; live owner-permission items NOT VERIFIED (committed in `f20382be` and pushed to origin/main (2026-12-29)); live config/keys/backups/credentials/live EXE untouched. Whole-ecosystem **Personal Production-Ready is NOT claimed**; no completion percentage is invented.
- **M01 Native Tauri isolation + safe startup + native WebView — PASS (isolated scope).** Rust `openjarvis_home()` now honors `OPENJARVIS_HOME` (default `~/.openjarvis`) for `inference.json`, `config.toml`, `cloud-keys.env`, `overlay-conversation.json`; isolated mode stores keys in `<OPENJARVIS_HOME>/isolated-cloud-keys.json` and never opens the OS keyring (startup pending-key cleanup no longer writes Windows Credential Manager); child backend processes receive `OPENJARVIS_HOME`; `parse_configured_inference_config` tolerates UTF-8 BOM. 4 new Rust unit tests, `cargo test --lib` **54 passed; 0 failed**. Isolated temp rebuild `openjarvis-desktop.exe` 22,841,344 B SHA-256 `4ea6713b56f4e14c68e037b8c9e63c769987dc9967c2500ae57126819b544aaf`; native launch window **OpenJarvis**, WebView2 `http://tauri.localhost/`, 0 console/page errors, System Panel API/Ollama/GUI/Vision READY, chat `Reply with exactly: ok` → `ok` in 17.5 s (Requests 1, Output Tokens 2); isolated cloud keys file `{}`; live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live EXE not replaced. Evidence: `evidence/OJ-P32/20261229-native-tauri/OJ_P32_M01_REPORT.md`, `acceptance_summary.json`, `manifest.json`, `rust_unit_tests.txt`, `native_ui.json`, 4 screenshots, `isolated_inference.json`, `isolated_config_after.toml`, `isolated_cloud_keys_after.json`.
  - **Note:** native WebView2 profile is shared per app identifier, so client-side localStorage may show earlier chat titles even with an isolated backend home; global shortcut registration warning occurs because the live wake stack owns Ctrl/Cmd+Shift+Space in this session.
- **M02 Language-aware TTS fallback + VAD-empty STT retry cost guard — PASS (isolated config/audio probes).** `voice_preferences()` now resolves Kokoro/auto to an installed Piper voice matching `speech.language` when the language is outside `KOKORO_LANGUAGES` (en, zh, ja, fr, it, pt, hi, es); explicit Piper/cloud settings are preserved and `voice_speed=None` defaults to 1.0. Read-only live config resolves to `('piper', 'uz_UZ-cv30fd02-medium', 1.0)`; isolated cold synthesis 5,142.8 ms, 171,564 B WAV at 22,050 Hz. STT root cause confirmed by ablation: un-VAD retry on a 1 s test tone took 106.7 s (112.5 s total, zero segments). `_speech_activity_evidence()` now gates the retry on sustained Silero VAD activity (floor 0.25, active fraction >= 0.15; undecodable audio keeps historical retry) and bounds retry `max_new_tokens` to clamp(int(duration*10)+16, 32, 256). After fix: 1 s tone transcribe 1,642.1 ms (was 84,853.5 ms in P31), empty text; Piper Uzbek speech 6,927.1 ms, 56 chars. New tests `tests/speech/test_tts_language.py` (17) and `tests/speech/test_faster_whisper_retry_gate.py` (8); focused suite **139 passed, 3 warnings in 35.26 s**. Live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live EXE/wake/Ollama untouched; no live microphone/wake session. Evidence: `evidence/OJ-P32/20261229-voice-stt-hardening/OJ_P32_M02_REPORT.md`, `acceptance_summary.json`, `manifest.json`, `p2_probe.json`, `p2_tests.txt`, `stt_retry_ablation.json`, `tts_fallback_uz.wav`, `stt_input_piper_uz.wav`.
- **M03 Agent Center 10-role team presets + parallel cross-check — PASS (isolated scope; fake engine/injected executors).** New `src/openjarvis/agents/team_presets.py` defines 10 specialist roles (`main`, `research`, `coding`, `browser`, `computer`, `memory`, `planning`, `security`, `monitoring`, `knowledge`) mapping all 16 built-in agent templates, and 5 presets (`full-ecosystem`, `research-squad`, `engineering-squad`, `operations-squad`, `personal-assistant`). `run_team()` runs roles in a `ThreadPoolExecutor` (default `max_parallel=2`, clamped 1–8), isolates role exceptions, records `wall_ms`/`sum_role_ms`/`parallel_groups`/`overlap_observed`, verifies with a structural cross-check or an optional independent verifier executor (strict JSON verdict), and sets receipt status `passed` only when all roles completed and verification passed (`partial`/`failed` otherwise). `instantiate_team_preset()` validates templates and archives partial agents on failure. New routes on existing `global_router`: `GET /v1/agents/team/catalog|roles|presets|presets/{id}`, `POST /v1/agents/team/presets/{id}/plan|instantiate|run` (503 without engine/model; role/verifier errors become failed receipts/partial status). Agents page has an “Agent Teams” panel (preset selector, role chips/verifier marker, task input, Run check, Create agents, created-team notice, latest receipt with verification summary/issues/role outputs). Probe: 10 roles, 5 presets, all 16 templates mapped; parallel receipt wall 82.91 ms vs sum 244.23 ms, 3 worker threads, `overlap_observed=true`; independent verifier `kind=executor, independent=true, passed`; API catalog/plan/instantiate/run all 200 (3 agents created, run `passed`, 4 fake-engine calls); frontend `tsc --noEmit` exit 0 and `npm run build` exit 0 in 4.70 s, bundle `index-qzTh_Fg_.js` contains `Agent Teams`/`Run check`/`Create agents`/team API path. New tests `tests/agents/test_team_presets.py` (15) and `tests/server/test_agent_team_routes.py` (8); combined Agent/template/manager suite **130 passed, 3 warnings in 30.28 s**. Live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live EXE/services untouched. Evidence: `evidence/OJ-P32/20261229-agent-center/OJ_P32_M03_REPORT.md`, `acceptance_summary.json`, `manifest.json`, `p3_probe.json`, `p3_probe.py`, `p3_tests.txt`, `p3_frontend_build.txt`.
- **M04 Control Center read-only operations view + CSP data-URI fix — PASS (isolated browser probe; stub engine/seeded state).** New route `/control-center` with sidebar button **Control Center** and `ControlCenterPage.tsx` exposes 9 read-only sections wired only to existing real endpoints: System Monitoring (`/v1/status?source=gui`, `/v1/live-status`), Voice Control (live-status, `/v1/hud/mode`, `/v1/hud/voice`, wake component), Computer Control (`/v1/tools`, `/v1/approvals/pending`), Vision Center (vision component/tools), Browser & Research (browser component/tools, filtered traces), Task Manager (live-status jobs/agents, `/v1/agents/health`, `/v1/agents/errors`), Integrations (`/v1/connectors`, `/v1/channels/status`), Security Center (`/v1/security/scan`, approvals, failed/degraded components), Activity History (`/v1/traces?limit=50`). Manual Refresh + mount fetch via `Promise.allSettled` (no auto-poll), honest empty/error states, explicit read-only note, no fake indicators. Browser probe found real CSP console errors for bundled `data:font/woff2` and `data:image/svg+xml`; fixed in `src/openjarvis/server/middleware.py` by adding `img-src 'self' data: blob:; font-src 'self' data:` to both runtime middleware and `SECURITY_HEADERS` (scripts stay same-origin) with regression test. Probe (temp `OPENJARVIS_HOME`, real `create_app`, stub engine `isolated-probe-model`, real `AgentManager` seeded 2 agents, real `TraceStore` seeded 2 traces, headless Chromium): verdict PASS; 9/9 sections `aria-selected=true` with screenshots; 0 console/page/HTTP/failed-request errors; 41 API responses covering all 12 expected endpoints 200 (`/v1/status?source=gui` observed; Refresh issued 14 calls); direct `/control-center` load served SPA index 200; sidebar button present; fresh-profile optional analytics "Sharing choices" dialog dismissed without enabling analytics; no placeholder tokens; live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`. Tests: `ControlCenterPage.test.tsx` (12) + `LiveStatusPanel.test.tsx` (5) -> **17 passed**; `pytest tests/server/test_middleware.py -q` -> **9 passed, 3 warnings in 3.23 s**; `tsc --noEmit` exit 0; `npm run build` exit 0 in 3.24 s; rebuilt bundle `index-7ltWKB26.js` 1,242,238 B SHA-256 `00e4cf32e16f412a7e075d8ca1f991d3149451948480d5d2d9da44966235077b` contains `Control Center`/`System Monitoring`/`Activity History`; PWA precache 20 entries (2797.48 KiB). Runtime overall stayed UNKNOWN (wake UNKNOWN in isolated home; ollama READY via read-only local status probe). Native Tauri/WebView visual click-through and real-LLM live behavior NOT VERIFIED; view is read-only by design. Evidence: `evidence/OJ-P32/20261229-control-center/OJ_P32_M04_REPORT.md`, `acceptance_summary.json`, `manifest.json` (20 files), `p4_probe.json`, `p4_probe.py`, `p4_server.py`, `p4_vitest.json`, `p4_middleware_tests.txt`, `p4_frontend_build.txt`, `screenshots/` (9 PNGs), `control-center.png`.
- **M05 Privacy routing hardening + reminder delivery + A2A pairing/PWA handoff — PASS (isolated in-process probe; fake system/TestClient).** `src/openjarvis/intelligence/understanding.py`: `TaskRequirements.allow_cloud` now requires an explicit cloud request AND no `local_only`, `no_network`, or `sensitive_data` constraints; secret-like prompt material (private key PEM blocks, `sk-`/`rk-` API keys, GitHub/AWS/Slack/Google tokens, Bearer tokens, `password=`/`api_key=` assignments) is detected and recorded as a `sensitive_data` constraint whose evidence is only the label (secret redacted from evidence/signals/`to_dict()`). Before this, "use the cloud" combined with "local only" or a pasted secret could still route to cloud; now the pipeline rejects `cloud-big` ("cloud model while local-only") and selects local `qwen3.5:2b`. Added tests: `tests/intelligence/test_understanding.py` (+12) and `tests/intelligence/test_pipeline.py` (+3). Focused suite `pytest tests/intelligence/test_understanding.py tests/intelligence/test_pipeline.py tests/intelligence/test_router.py tests/intelligence/test_routing_models.py tests/orchestration/test_capabilities_router.py tests/scheduler tests/a2a -q` -> **232 passed, 3 warnings in 54.07 s**; regression `pytest tests/intelligence tests/orchestration -q` -> **656 passed, 2 warnings in 131.82 s**. Probe (temp SQLite, in-process TestClient, no live services/network listeners): 35/35 checks true — all 8 secret labels redacted, plain cloud allowed, local-only/no-network blocked; reminder callback delivered and logged `success=1`/`completed` and persisted across store reopen while ordinary task ran via fake system without reminder callback; A2A `DeviceRegistry` pair returns 43-char token once, stores only SHA-256 hash (not in DB/WAL), authenticates, rejects wrong/revoked tokens; PWA `/`, manifest (`standalone`, start `/`, icons 192/512/any), service worker (shell cache, skips `/a2a/`, no Authorization/token), 192 PNG icon, agent card all 200; `POST /a2a/tasks` 401 without token and 200 `completed` `echo:salom` with paired bearer token. Live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`. Limits: secret detection is heuristic/conservative; reminder probe skips live OS notifications/scheduler daemon; device probe is in-process echo, not live iPhone/Android LAN/TLS handoff; no real cloud API key calls. Evidence: `evidence/OJ-P32/20261229-p5-privacy-automation-devices/OJ_P32_M05_REPORT.md`, `acceptance_summary.json`, `manifest.json` (6 files), `p5_probe.json`, `p5_probe.py`, `p5_tests.txt`, `p5_regression_tests.txt`.
- **M06 Lazy speech backend loading + VAD retry-gate synthetic corpus — PASS (isolated fresh-interpreter probes; live mic/TTS session NOT VERIFIED).** `src/openjarvis/speech/__init__.py` no longer imports all 3 STT + 5 TTS backends eagerly: new `ensure_stt_backend(key)`/`ensure_tts_backend(key)` load only the requested module (unknown key no-op); `_discovery.py`, `_tts_discovery.py`, and `tools/text_to_speech.py` call them on demand; `_tts_discovery.py` no longer imports `elevenlabs_tts`/httpx at module import (default voice literal with parity test); `faster_whisper.py` defers `faster_whisper`/`ctranslate2` runtime imports to first model load via patchable `_get_whisper_model()`/`_get_ctranslate2()` (VAD thresholds unchanged). Cold-start median of 3 fresh subprocess imports: eager-all-8-backends emulation **2,255.4 ms** vs `import openjarvis.speech` **99.71 ms**, `_tts_discovery` **97.44 ms**, `_discovery` **109.12 ms**, `ensure_tts_backend('piper')` **181.78 ms** (piper_tts only), `ensure_stt_backend('faster-whisper')` **143.56 ms** (module only); lazy scenarios load zero heavy modules (`httpx`/`numpy`/`faster_whisper`/`onnxruntime`/`openai`/etc.) and only requested backend (eager emulation loaded httpx/openai + all 8; note it understates pre-fix cost because faster_whisper runtime imports are now deferred). VAD gate validated with bundled Silero VAD v6 (local asset, no network) on synthetic corpus: **28/28** cases passed — 21 non-speech rejected (silence 1s/3s, 440 Hz tones 1s/3s, impulse click, 12 white-noise amp 0.02/0.1/0.3 × 0.5/1/2/4s) and 7 speech accepted (Piper-generated Uzbek speech original, padded 0.2/0.5/1/2 s silence, noise 0.01/0.05/0.15, 0.5/1/2 s lead slices); undecodable returns `None` (retry kept); 8/8 deterministic boundary profiles passed (0.25 floor, 15% fraction, brief spike, 14% vs 15% burst). New `tests/speech/test_lazy_backend_loading.py` (10), retry-gate +8 tests, wake-word probe updated, 4 registration tests made registry-clear safe. Focused/regression suite `pytest tests/speech tests/tools/test_text_to_speech.py tests/tools/test_audio_tool.py tests/cli/test_wake_cmd.py tests/cli/test_chat_cmd.py tests/server/test_speech_routes.py tests/server/test_live_status_routes.py -q` -> **1608 passed, 1 skipped, 3 warnings in 90.67 s**. Probe **22/22** checks true, no errors; live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`. Limits: import timing is isolated not live voice-session; cloud backend still imports httpx when specifically requested; corpus synthetic (no real-mic noise/accents); gate conservative for mostly-silence/very-short speech clips. Evidence: `evidence/OJ-P32/20261229-speech-cold-start-vad/OJ_P32_M06_REPORT.md`, `acceptance_summary.json`, `manifest.json` (5 files), `m6_probe.py`, `m6_probe.json`, `m6_regression_tests.txt`.
- **M07 Isolated soak, resource audit and unified resource manager — PASS (isolated soak/read-only probes/TestClient; live enforcement/policy tuning NOT VERIFIED).** New `src/openjarvis/system/resource_manager.py` aggregates CPU/RAM/VRAM (read-only existing `read_vram()`), reports pressure bands with safe `unknown` degradation, bounds concurrency (`max_parallel=2` default; env overrides `OPENJARVIS_RESOURCE_MAX_PARALLEL`, `OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB`, `OPENJARVIS_RESOURCE_TARGET_FREE_RAM_MB`), rejects low measured free RAM, and times out with `ResourceBusy`; new read-only `GET /v1/resources?refresh=false` in `src/openjarvis/server/routes.py`. It is an isolated primitive: coordinator/team/HTTP paths are **not wired** to admission by default and live enforcement/policy tuning are NOT VERIFIED. Security scan hardening in `src/openjarvis/cli/scan_cmd.py`: Windows process checks use one `psutil.process_iter` snapshot (~15 ms) with `tasklist` loop fallback; non-elevated Windows returns immediate BitLocker `skip` instead of ~6–9 s PowerShell `Access denied`; `run_all()` stays sequential after a parallel-subprocess experiment caused a 214 s stall (reverted). Warm `run_all()` **1006.4 / 737.4 / 780.9 ms** (baseline ~17.7–18.9 s); soak `/v1/security/scan` 9/9 HTTP 200, max 995.45 ms. Isolated soak (temp `OPENJARVIS_HOME`, real `create_app`, stub engine, 127.0.0.1 ephemeral port): **PASS 14/14 checks**, 302.18 s requested 300 s, 151 samples, health **151/151**, stub chat **16/16**, all 151 rotating endpoint calls 200, 0 errors; main interpreter RSS first 134.83/min 125.20/median 169.37/max 170.58/last 125.68 MB (delta -9.15 MB), tree RSS max 181.45 MB; main threads 9→max 12→last 10 (bounded, tail stable); live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live-related Ollama PIDs `[13928, 36732]` and wake PIDs `[15880, 26680, 41132]` unchanged. Resource probe **PASS 15/15**: CPU 35.4%/12 cores, RAM 16,087.7 MB total/2,641.2 MB available/headroom `ok`, VRAM 4,096 MB free but `used_mb=null`→pressure `unknown` (source `nvidia-smi`), admission observed max 2/peak 2/active after 0, timeout busy, low-memory reject, probe-failure safe, `GET /v1/resources` 200 and refresh 200. New tests `tests/system/test_resource_manager.py`, `tests/server/test_resource_routes.py` and updated `tests/cli/test_scan.py`; targeted regression **192 passed, 555 warnings in 24.92 s**. Limits: 5-minute isolated stub-engine soak is not 24 h/live inference; VRAM pressure unknown on this host; elevated Windows BitLocker check can still take several seconds. Evidence: `evidence/OJ-P32/20261229-isolated-soak-resource-audit/OJ_P32_M07_REPORT.md`, `acceptance_summary.json`, `manifest.json`, `m7_soak.json`, `m7_soak.samples.jsonl`, `m7_soak.server.log`, `m7_soak_probe.py`, `m7_soak_server.py`, `m7_resource_probe.json`, `m7_resource_probe.py`, `m7_tests.txt`.
- **Open P32 items (owner-permission or external prerequisites, NOT VERIFIED):** live iPhone/Android/tablet pairing + TLS + shared memory/task handoff, live Gmail/calendar integration, real cloud provider keys/fallback/latency, live encrypted backup + recovery kit creation, signing/update channel, live admission wiring/enforcement and policy tuning for the isolated resource manager, live health unknown-outcome reduction, and native Tauri/WebView visual click-through. Real-LLM multi-role team latency/residency and click-through visual verification of the Agent Teams panel NOT VERIFIED (tests/probe use fake engine); default `max_parallel=2` conservative. Real-mic wake/barge-in acceptance and live voice-session latency NOT VERIFIED (VAD gate validated on synthetic corpus only); live config still names kokoro/bm_george (runtime fallback now handles it; owner may explicitly set piper/Uzbek voice); prior blockers remain (legal/licensing, signing/update channel, Supabase RLS, camera hardware 0 devices, public PKI, config drift `default_model=qwen3.5:2b`, live health overall `unverified`, stale live Tauri EXE).

## OJ-P33 — Resource Manager Integration into Execution Paths (post-v1.0, 2026-12-29)

- **Status:** PASS (isolated/injected admission scope) — live enforcement and live policy tuning NOT VERIFIED (committed in `f20382be` and pushed to origin/main (2026-12-29)); live config/credentials/backups/services/live EXE untouched. Whole-ecosystem **Personal Production-Ready is NOT claimed**; no completion percentage is invented.
- **Implementation:** unified Resource Manager (from P32 M07) is now wired into execution paths with optional/injectable managers and finite admission timeouts. `core/failures.py`: new `CATEGORY_RESOURCE_EXHAUSTED`, message, non-retryable/no-effect classification. `orchestration/coordinator.py`: `_resolve_resource_manager`, `_admission`, policy-clamped `_max_parallel`; defaults to process-managed `get_resource_manager()` unless `resource_manager=False`; injected manager overrides; step/role/verifier execution wrapped with `admit(timeout=...)`; admission rejection yields a blocked step with structured `resource_exhausted` failure and no retry/reassignment/timeout fallback. `agents/executor.py`: executor manager resolution and `_admission` wrapping `run_ephemeral` (via `_run_ephemeral_impl`) and `_invoke_agent`. `agents/errors.py`: resource admission failures classify as non-retryable `FatalError` with capacity `suggest_action`. `agents/team_presets.py`: `run_team(..., resource_manager=None, resource_timeout_s=5.0)` opt-in admission preserving existing parallel-barrier behavior; supplied manager clamps workers and wraps role/verifier calls; failed roles carry `failure_category=resource_exhausted`, `retryable=False`. `server/agent_manager_routes.py`: team run route passes `app.state.resource_manager` or global manager with `resource_timeout_s=5.0`.
- **Tests:** new P33 tests `tests/orchestration/test_resource_admission.py` (5), `tests/agents/test_executor_resource_admission.py` (6 incl. parametrized), `tests/agents/test_team_resource_admission.py` (3), `tests/server/test_team_resource_route.py` (2) — **16 passed, 3 warnings in 11.22 s**. Targeted pre-full regression (resource manager, dependency scheduler, executor, executor ephemeral, team presets, agent team routes) **82 passed in 97.63 s**. Full backend `pytest tests -q` **16,533 passed, 6 failed, 211 skipped, 42 deselected, 1,167 warnings in 5,058.54 s (1:24:18)**. Triage: 5 failures were pre-existing stale expectations/docs from earlier dirty-tree changes — fixed `tests/tools/test_optional_import_logging.py` (lazy speech backends after P32 M06 + new lazy failure/reload tests), `tests/vision/test_execution_paths.py` and `tests/vision/test_provider.py` (`chat, ` prefix in `TaskRequirements.describe()`), and regenerated `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` (`code_interpreter_docker` approval row); 1 failure `tests/tools/test_desktop_live.py::TestLivePointerReadback::test_cursor_position_and_same_point_move_verify` is environment-sensitive (external pointer movement; standalone probe showed cursor changed between reads) and left unchanged. Post-fix affected + P33 tests **25 passed in 4.72 s**; full suite not re-run after fixes. Cross-module isolated integration (Voice, Memory, Vision, Computer, Browser, Multi-Agent) **713 passed, 1 skipped in 63.62 s**. Frontend `npm test` **31 files / 186 tests passed**, `npx tsc -b --pretty false` exit 0.
- **Guardrails:** live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live Ollama PIDs `[13928, 36732]` and wake-related PIDs `[15880, 26680, 41132]` unchanged; HEAD `ac90c996` at submission time, branch `main`, staged 0 then (later committed in `f20382be` and pushed to origin/main (2026-12-29)); pre-existing dirty/untracked work preserved; no commit/push/reset/clean at that time; no live credential/keyring/backup/user-data access.
- **Limitations / NOT VERIFIED:** live admission enforcement under real host pressure and live resource policy tuning NOT VERIFIED (deterministic refusals use injected fake probes); direct chat/CLI `jarvis ask` and other non-coordinator/executor/team paths not wrapped yet; full backend suite not re-run end-to-end after the 5 stale-test/doc fixes; desktop live pointer test remains environment-sensitive; prior owner-permission/external blockers unchanged (live Tauri EXE/native visual click-through, real mic/wake/barge-in, live Gmail/calendar, live iPhone/Android/tablet LAN/TLS, cloud keys, real-LLM team residency/latency, live backup/recovery kit, signing/update channel, legal/licensing, Supabase RLS, camera 0 devices, public PKI, `default_model=qwen3.5:2b` drift, live health unknown-outcome reduction).
- **Evidence:** `evidence/OJ-P33/20261229-resource-manager-integration/` — `OJ_P33_REPORT.md`, `acceptance_summary.json`, `guard_checks.json`, `p33_tests.txt`, `integration_tests.txt`, `backend_regression.txt`, `frontend_tests.txt`, `frontend_tsc.txt`, `manifest.json` (8 files, hashes verified).

## OJ-P34 — Error Recovery / Fault-Injection Verification (Scenario 16) (post-v1.0, 2026-12-29)

- **Status:** PASS (isolated/injected fault-injection and error-recovery scope; live fault conditions, live admission/policy tuning, and owner-permission items NOT VERIFIED; committed in `f20382be` and pushed to origin/main (2026-12-29); live config/keys/backups/credentials/EXE untouched). Whole-ecosystem **Personal Production-Ready is NOT claimed**; no completion percentage is invented.
- **Defects found by probe and fixed:** (1) **HTTP non-streaming chat** unexpected direct-engine/agent exceptions returned plain-text 500; `server/routes.py` now wraps the `_handle_direct`/`_handle_agent` thread calls, re-raises `HTTPException`, logs the real error via `internal_error_detail(500, ...)`, and returns JSON `{"detail":"Internal server error."}` while the next request succeeds; (2) **CLI `jarvis ask`** generic engine/agent exceptions escaped as RuntimeError/traceback; `cli/ask.py` now catches generic exceptions in both direct and agent paths, prints credential-redacted length-bounded `Engine error:`/`Agent error:` lines via `redact_text(max_length=400)`, records sanitized direct model-health failure, and exits 1 (specific connection/context/ClickException handling preserved); (3) **computer execution receipts** could retain credential-shaped exception text; `computer/engine.py` `_execute_step` now applies credential-pattern redaction plus typed-secret redaction to `failure_reason`, `verification.reason`, and result `message`/`error`/`reason`, and to plan-level/outer-exception failure reasons (FAILED action/plan receipt still honest, e.g. `api_key=[REDACTED]`, no raw token).
- **Recovery behavior confirmed (isolated probe 8/8 `ok=true` + new tests):** workflow stale RUNNING condition retried (`SUCCEEDED`, attempts 2, `recovery_count=1`); stale RUNNING agent blocked as `NEEDS_REVIEW` with 0 calls, blank approval refused, explicit approval resumes once (attempts 2); `VERIFYING` finalized from persisted result without replay (0 calls, output `public`); cancelled workflow resume refused without re-execution; computer interrupted `EXECUTING` marked `UNVERIFIED` and not auto-resumed (0 actions), duplicate run refused; computer backend exception → FAILED action/plan with credential redaction; HTTP stream failure emits generic error event + `[DONE]` without leak and server recovers; memory submit failure does not fail the reply; CLI connection/context/generic errors exit 1 cleanly with redaction; backup tamper detected (`sha256 mismatch`), restore refused with live DB bytes intact, wrong/invalid key refused.
- **Tests:** new `tests/integration/test_error_recovery_fault_injection.py` (13 tests, isolated temp home/TestClient/fakes) **13 passed, 29 warnings in 13.67 s**; affected targeted suite (workflow, computer, channels/speech recovery, server routes/resource/team routes, orchestration scheduler/resource admission, backup/key recovery, CLI ask tests, executor/team resource admission, resource manager) **626 passed, 2 skipped, 581 warnings in 97.64 s**; ruff on new test file clean after 10 import/unused fixes; changed source regions add no new ruff findings. Full backend suite not re-run end-to-end in P34 (P33 baseline before P34 fixes: 16,533 passed / 6 failed / 211 skipped; 5 stale P33 tests/doc fixed, environment-sensitive desktop live pointer test unchanged).
- **Security implications:** HTTP clients no longer see backend exception text (full traceback server-log only); CLI generic failures are redacted/bounded and exit 1; computer receipts no longer carry credential-shaped backend exception text; no auth/credential/live-config/user-data changes; synthetic token only in test memory.
- **Limitations / NOT VERIFIED:** live crash/kill/network/disk-full/host-pressure fault injection NOT performed (isolated temp dirs, in-process TestClient, fakes/fixture backends only); live resource admission enforcement/policy tuning NOT VERIFIED; direct chat/CLI resource admission extension remains outside P34; prior owner-permission/external blockers unchanged (live Tauri EXE/native visual click-through, real mic/wake/barge-in, live Gmail/calendar, live iPhone/Android/tablet LAN/TLS, cloud keys, real-LLM team residency/latency, live backup/recovery kit, signing/update channel, legal/licensing, Supabase RLS, camera 0 devices, public PKI, `default_model=qwen3.5:2b` drift, live health unknown-outcome reduction).
- **Guardrails:** live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live Ollama PIDs `[13928, 36732]` and wake-related PIDs `[15880, 26680, 41132]` unchanged (read-only check); HEAD `ac90c996` at submission time, branch `main`, staged 0 then (later committed in `f20382be` and pushed to origin/main (2026-12-29)), dirty/untracked 195 preserved; OJ-P33 evidence 8/8 files hash-verified intact; no commit/push/stage/reset/clean/restore at that time; no live service/credential/backup/user-data access.
- **Evidence:** `evidence/OJ-P34/20261229-fault-injection-recovery/` — `OJ_P34_REPORT.md`, `acceptance_summary.json`, `guard_checks.json`, `probe.py`, `probe_out.json`, `p34_tests.txt`, `affected_tests.txt`, `manifest.json` (hashes verified).

## OJ-P35 — Resource Admission for Direct HTTP Chat and CLI `jarvis ask` (post-v1.0, 2026-12-29)

- **Status:** PASS (isolated/injected direct HTTP chat and CLI `jarvis ask` admission scope; live host-pressure enforcement, live policy tuning, and owner-permission/external items NOT VERIFIED; committed in `f20382be` and pushed to origin/main (2026-12-29); live config/keys/backups/credentials/EXE untouched). Whole-ecosystem **Personal Production-Ready is NOT claimed**; no completion percentage is invented.
- **Implementation:** `server/routes.py` resolves `app.state.resource_manager` (`False` opts out; explicit manager used; else process-wide `get_resource_manager()`) and admits non-streaming direct/agent worker-thread chat calls (5.0 s timeout) inside one slot; admission refusal returns HTTP 503 JSON with redacted `Resource temporarily unavailable: ...` detail while `HTTPException` passes through and other failures keep P34's credential-free JSON 500. Streaming direct/agent/client-tools SSE responses acquire admission before returning (503 before generator starts) and use `_AdmissionGatedStreamingResponse` to release the slot exactly once on completion, cancellation, send failure, or pre-body failure. `cli/ask.py` adds monkeypatchable `_resolve_ask_resource_manager()`, `_ask_resource_admission()` context manager, and redacted `Resource error:` handling: agent path wraps `browser_session_scope()` + `_run_agent`, direct path wraps generation, and refusal exits 1 without engine/agent call, model-health failure, or misleading `hint_no_engine` output. P34 connection/context/generic error handling preserved.
- **Tests:** new `tests/integration/test_resource_admission_direct_paths.py` (16 isolated tests) **16 passed, 75 warnings in 13.61 s**; affected targeted suite (new suite + P34 fault suite + server routes/resource/team-resource + CLI ask agent/model-health/context/memory + orchestration scheduler/resource admission + executor/team admission + resource manager) **251 passed, 653 warnings in 78.02 s**; broader server + remaining CLI ask suite **881 passed, 1 failed, 993 warnings in 274.78 s** — the failure is environment-sensitive `tests/server/test_live_status_routes.py::test_speech_section_handles_missing_config` (host discovers available TTS backend; reproduces isolated; unrelated to P35, not modified in this mission). Isolated probe **7/7 `ok=true`** (low-memory direct/agent HTTP 503 with zero calls/slots, HTTP recovery 503→200, streaming success with slot release, CLI direct/agent refusal exit 1 with redacted `Resource error:` and no misleading hint, CLI recovery success). `py_compile` passed; ruff on new test clean; no new ruff findings in changed regions.
- **Security implications:** Refusal details/output are credential-redacted and length-bounded; HTTP 503 is distinct from generic 500; CLI refusal avoids model-health failure and unreachable-engine hint; streaming admission cannot leak a slot on disconnect/pre-body failure; no auth/credential/live-config/network/user-data changes.
- **Limitations / NOT VERIFIED:** live host-pressure admission/policy tuning NOT VERIFIED (fake probes/injected managers); CLI `--research` and non-chat server routes/WebSockets not wrapped (outside P35 scope); full backend suite not re-run end-to-end in P35 (P33 baseline before P34/P35: 16,533 passed / 6 failed / 211 skipped; 5 stale P33 tests/doc fixed; desktop live pointer test unchanged); prior owner-permission/external blockers unchanged (live Tauri EXE/native visual click-through, live backup/recovery kit, real mic/wake/barge-in, live Gmail/calendar, live iPhone/Android/tablet LAN/TLS, cloud keys, real-LLM team residency/latency, live OS notifications/scheduler daemon, live health unknown-outcome reduction, legal/licensing, signing/update channel, Supabase RLS, camera 0 devices, public PKI, `default_model=qwen3.5:2b` drift, stale live Tauri EXE).
- **Guardrails:** live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live Ollama PIDs `[13928, 36732]` and wake PIDs `[15880, 26680, 41132]` unchanged (read-only); HEAD `ac90c996` at submission time, branch `main`, staged 0 then (later committed in `f20382be` and pushed to origin/main (2026-12-29)); OJ-P33 evidence 8/8 and OJ-P34 evidence 7/7 hash-verified intact; no commit/push/stage/reset/clean/restore at that time; no live service/credential/backup/user-data access.
- **Evidence:** `evidence/OJ-P35/20261229-direct-path-admission/` — `OJ_P35_REPORT.md`, `acceptance_summary.json`, `guard_checks.json`, `probe.py`, `probe_out.json`, `p35_tests.txt`, `affected_tests.txt`, `server_cli_tests.txt`, `manifest.json` (hashes verified).

## OJ-P36 — Resource Admission for WebSocket Chat, Research SSE, and CLI `--research` (post-v1.0, 2026-12-29)

- **Status:** PASS (isolated/injected WebSocket `/v1/chat/stream`, research SSE `/api/research`, and CLI `jarvis ask --research` admission scope; live host-pressure enforcement, live policy tuning, and owner-permission/external items NOT VERIFIED; committed in `f20382be` and pushed to origin/main (2026-12-29); live config/keys/backups/credentials/EXE untouched). Whole-ecosystem **Personal Production-Ready is NOT claimed**; no completion percentage is invented.
- **Implementation:** new `server/resource_admission.py` centralizes optional manager resolution (`False` opt-out/injected/global), redacted refusal detail, sync `run_with_admission`, async `admit_slot` with idempotent release, `AdmissionGatedStreamingResponse`, and `admit_streaming_response` (503 redacted refusal or generic 500 on manager failure). `server/routes.py` P35 HTTP chat helpers now delegate to the shared module while preserving `_CHAT_RESOURCE_TIMEOUT_S` and `_admit_streaming_response(inner, manager, timeout_s)` behavior/tests. WebSocket `/v1/chat/stream` (`server/api_routes.py`) adds `WS_CHAT_RESOURCE_TIMEOUT_S = 5.0` and per-message admission after validation/engine check; admission refusal sends redacted JSON error frame and preserves the connection for recovery, non-admission manager failure sends generic internal-error frame, and the slot is held through stream/generate/trace and released in `finally` including `WebSocketDisconnect`. Research SSE `/api/research` (`server/research_router.py`, `RESOURCE_ADMISSION_TIMEOUT_S = 5.0`) admits before returning the `StreamingResponse` (503 JSON before stream start) and holds the slot for the stream lifetime. CLI `ask.py` wraps `_run_research` in `_ask_resource_admission()`; refusal prints redacted `Resource error:` plus busy guidance and exits 1 without running research; other exceptions re-raised. `tests/server/test_research_planner.py` route test sets `resource_manager=False` for host isolation.
- **Tests:** new `tests/integration/test_resource_admission_remaining_paths.py` (14 isolated tests) **14 passed, 3 warnings in 11.89 s**; affected targeted suite **326 passed, 653 warnings in 95.00 s**; broader server + remaining CLI ask suite **881 passed, 1 failed, 993 warnings in 324.84 s** — failure is the same environment-sensitive `tests/server/test_live_status_routes.py::test_speech_section_handles_missing_config` (host discovers available TTS backend; reproduces isolated; unrelated to P36, not modified). Isolated probe **8/8 `ok=true`** (WS low-memory refusal with zero calls/slots, WS same-connection recovery with slot held during stream, generate-only success/slot release, redacted refusal with no secret leak, research 503 before stream/200 stream with lifetime slot, CLI research refusal exit 1 with redacted `Resource error:` and no research call, CLI success/slot release). `py_compile` passed; ruff clean on new/changed helper, route, and test files (pre-existing findings remain elsewhere in `ask.py`/`api_routes.py`).
- **Security implications:** Refusal details/output are credential-redacted and length-bounded; WebSocket refusal keeps the connection usable after recovery; streaming/WebSocket admission slots release once on completion/cancel/send failure/pre-body failure/disconnect; research refusal precedes stream start; no auth/credential/live-config/network/user-data changes.
- **Limitations / NOT VERIFIED:** live host-pressure admission/policy tuning NOT VERIFIED (fake probes/injected managers); managed-agent streaming/background inference paths (`agent_manager_routes.py`) and channel/webhook/iMessage inference paths remain unwrapped (deferred to OJ-P37); full backend suite not re-run end-to-end in P36 (P33 baseline before P34/P35/P36 fixes: 16,533 passed / 6 failed / 211 skipped; 5 stale P33 tests/doc fixed; desktop live pointer test unchanged); prior owner-permission/external blockers unchanged (live Tauri EXE/native visual click-through, live backup/recovery kit, real mic/wake/barge-in, live Gmail/calendar, live iPhone/Android/tablet LAN/TLS, cloud keys, real-LLM team residency/latency, live OS notifications/scheduler daemon, live health unknown-outcome reduction, legal/licensing, signing/update channel, Supabase RLS, camera 0 devices, public PKI, `default_model=qwen3.5:2b` drift, stale live Tauri EXE).
- **Guardrails:** live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`; live Ollama PIDs `[13928, 36732]` and wake PIDs `[15880, 26680, 41132]` unchanged (read-only); HEAD `ac90c996` at submission time, branch `main`, staged 0 then (later committed in `f20382be` and pushed to origin/main (2026-12-29)), dirty/untracked 200; OJ-P33 evidence 8/8, OJ-P34 evidence 7/7, and OJ-P35 evidence 8/8 hash-verified intact; no commit/push/stage/reset/clean/restore at that time; no live service/credential/backup/user-data access.
- **Evidence:** `evidence/OJ-P36/20261229-remaining-path-admission/` — `OJ_P36_REPORT.md`, `acceptance_summary.json`, `guard_checks.json`, `probe.py`, `probe_out.json`, `p36_tests.txt`, `affected_tests.txt`, `server_cli_tests.txt`, `manifest.json` (hashes verified).

## OJ-P38 / OJ-P39 — Modern UI, fast voice path, wake false-trigger fix (post-v1.0, 2026-12-30)

- **Status:** PASS (committed `72eef3d0` OJ-P38 and `33fbf7df` OJ-P39, pushed to origin/main; live exe rebuilt and relaunched, chat verified, wake LISTENING_READY).
- **OJ-P38:** glass/aurora UI layer (frontend CSS + Layout/Sidebar), Piper TTS process-wide cache + short-phrase synthesis cache (repeat phrase in 0.0 ms vs ~3.2 s cold), clear-articulation Piper defaults (noise 0.45/0.55, sentence silence 0.35) wired to config, live STT `beam_size` 5->1, Uzbek voice `uz_UZ-cv30fd02-medium` @ speed 0.87. Speech tests 1429 passed (2 cache-scope regressions fixed by caching only Piper), frontend 186 passed + build OK, Tauri exe rebuilt (SHA-256 `77D1EABA...D187D`).
- **OJ-P39:** wake false self-triggering (owner report: assistant woke without the wake word) fixed by raising the detector default threshold 0.4 -> 0.55 (CLI `listen`/`assist`, `_openwakeword`, `_wake_acceptance`) and hardening the sustained low-score path: confirm threshold 0.3 -> 0.45 and confirm frames 2 -> 3. Soft 0.50-0.54 wakes still fire via the confirm path; room/TV noise no longer self-triggers. Tests: `test_openwakeword` + `test_wake_live` 75 passed.
- **Live verification (2026-12-30):** exe launched clean, overall READY (api/ollama/gui/memory/vision READY, browser STANDBY, wake READY after restart), chat `ok` verified (warm ~4-6 s; one transient 503 during wake LLM-warmup collision, retry OK), 5 team presets + 10-role catalog live, Gmail/Calendar/Drive/Contacts/Tasks/GitHub connectors connected=true, Gmail sync started (chunks growing from 0), wake `LISTENING_READY` at threshold 0.55. NOT VERIFIED: spoken wake/barge-in conversation with owner present, iPhone LAN/TLS (no device), Gmail chat answer quality after full sync.


## HACKLESS — AI Cybersecurity Platform (lab-only, 2027-01-01)

- **Status:** PASS (core + 11 engines + remediation, scope-guarded; live localhost assessment complete, errorsiz; API `/v1/hackless/*`; GUI `/hackless`; docs `docs/hackless/`; 9 pytest + frontend 186 passed, build OK).
- **Boundary:** lab-only — empty scope = refusal, public hosts refused, passive scans confined to workspace root, remediation requires approval token + backup for `config_patch`; evidence metadata-only JSONL (`~/.openjarvis/hackless/evidence.jsonl`).
- **Live run:** `http://127.0.0.1:8000/` + workspace root, full cycle DISCOVER->REPORT, 8 findings (4 high secret-pattern in docs, 2 medium email PII, 2 low loopback ports 8000/11434), 48 evidence records; approve-siz apply 403 bilan rad etildi, verify persisting=1 to'g'ri xabar berdi.
- **OSS:** HexStrike/Shannon/Maigret/Holehe/Shodan/Wazuh/Suricata/Trivy/Semgrep/YARA/ZAP/MITRE — baholandi, hech biri o'rnatilmadi; adapterlar `shutil.which` probe, yo'q bo'lsa native minimal tekshiruv (qarang `docs/hackless/OSS_EVALUATION.md`).
- **NOT VERIFIED:** header_add jonli apply (jarvisning o'zida header yo'q edi), config_patch jonli qo'llash, og'ir tashqi vositalar (nmap/zap/trivy) o'rnatilgan muhit, iPhone LAN TLS.

## HACKLESS v2 — chuqurlashtirilgan engine'lar + real remediation (2027-01-01)

- **Status:** PASS (18 pytest hackless, frontend 186, tsc OK, ruff clean; jonli E2E: 14 findings, 127 evidence, ~23s, err empty).
- **Engine'lar chuqurlashtirildi:** Attack banner+service names+nmap adapter; Defense psutil listener inventari (sezgir portlar HIGH); Vulnerability secret_redact kind + manifest audit (stale CWE-1104, unpinned); WebApi bounded GET cookie-flags + Server disclosure + TLS expiry; Network reverse-DNS/nslookup; Malware entropy+magic+script-loader heuristikasi HIGH CWE-506; AI-Security kengaytirilgan probalar; ThreatIntel CAPEC/ATT&CK; Research CWE/OWASP. Barcha tashqi vositalar faqat mavjud `security.subprocess_sandbox.run_sandboxed` orqali, token-validatsiya bilan, hech biri auto-install qilinmaydi.
- **Remediation real:** `secret_redact` (`.hackless-bak` backup), `config_patch` (exact-match + backup), `header_add` (record + jonli HEAD re-probe, honest `present_now`), yangi `rollback` endpoint (`rollback:{fp}` token, backupdan tiklash); `GET /assessments` history.
- **Jonli remediation sikli:** approve-siz apply 403; secret_redact apply -> backup yaratildi; verify `verified=true, persisting=0`; rollback faylni asl holiga qaytardi.
- **GUI:** engine toggle chips, assessment history, evidence trail paneli, per-finding Plan/Approve/Apply/Verify/Rollback.
- **NOT VERIFIED:** nmap/trivy/semgrep/yara/clamscan/zap ushbu hostda yo'q (adapterlar dormant, falsely claim qilinmaydi); iPhone LAN TLS (qurilma yo'q); config_patch jonli qo'llash (faqat testlarda).

## HACKLESS v3 — spec bo'yicha to'liq platforma (2027-01-01)

- **Status:** PASS (hackless 32 pytest, frontend 186 + tsc OK, ruff toza).
- **Ruxsat modeli:** 5 ruxsat (network.active/passive, filesystem.read/write, tools.execute); Scope derived yoki explicit allow-list; orchestrator ruxsat yetmasa engine'ni ishga tushirmaydi (scope_refused, permission denied); sayt/fayl yozish alohida filesystem.write talab qiladi.
- **12 engine:** OrchestratorEngine qo'shildi (VALIDATE fazasi: severlik/correlation, compound risk, confidence, auto/manual readiness, evidence chain). run_cycle haqiqiy 7 faza yozadi (phase_history).
- **Evidence Engine:** SHA-256 hash-zanjir (prev_hash/record_hash, genesis); verify_evidence_chain buzilish joyini qaytaradi; API /evidence/verify.
- **Verification Engine:** applydan keyin owning engine re-scan + backup_valid + evidence_chain_valid; remediation_log (approve/apply/rollback/verify) yoziladi.
- **Report:** build_report JSON/MD; GET /assessments/{id}/report?format=md|json.
- **Persistence:** assessmentlar <config>/hackless/assessments/<id>.json; owner_confirmation matni saqlanmaydi; startupda load_persisted.
- **Plugin arxitekturasi:** <config>/hackless/plugins; AST discovery kod ochmaydi; explicit enable; reserved id/undeclared permission rad; pluginlar scope/evidence ostida; API /plugins.
- **GUI:** 12 engine toggle (ruxsat ko'rsatilgan), plugins paneli, phase pipeline + orchestrator summary, MD report eksport, evidence chain tekshiruvi.
- **NOT VERIFIED:** real tashqi tool adapterlar (nmap/trivy/semgrep/yara/zap hostda yo'q); iPhone LAN TLS (qurilma yo'q); real-mic wake.

## HACKLESS v3 — Complete Open-Source Integration Audit (2027-01-01)

- **Status:** AUDIT COMPLETE (yangi kod yozilmadi, hech qanday OSS o'rnatilmadi).
- **Hujjat:** docs/hackless/OSS_AUDIT_v3.md; OSS_EVALUATION.md litsenziyalari tuzatildi (Holehe GPL-3.0, Shannon AGPL-3.0, HexStrike MIT, Wazuh GPL-2.0+AGPL engine).
- **Kod inventarizatsiyasi:** real integration faqat network (OS nslookup); dormant adapterlar: attack/nmap, vulnerability/trivy+semgrep+pip-audit, web_api/zap.sh, malware_forensics/yara+clamscan, osint/maigret+holehe (policy off). DefenseEngine'dagi suricata+wazuh-agent — listed-only (ishga tushiruvchi kod yo'q). Absent: Gideon, Strix, Vigil, SpiderFoot, AgentSec, MISP, Gitleaks, HexStrike, Shannon.
- **Host probe:** mavjud faqat nslookup, curl, docker, git; barcha security binarylar va Python modullar yo'q.
- **Repo/litsenziya:** Wazuh GPL-2.0+AGPL-3.0; Gideon MIT; Strix Apache-2.0; SpiderFoot MIT; MISP AGPL-3.0; HexStrike MIT; Trivy Apache-2.0; Semgrep LGPL-2.1 (CE); Gitleaks MIT; YARA BSD-3; ZAP Apache-2.0; Shannon AGPL-3.0; Maigret MIT; Holehe GPL-3.0; Suricata GPL-2.0. Vigil/AgentSec nomlari noaniq (bir nechta repo).
- **Xulosa:** HACKLESS v3 100% tayyor emas va barcha OSS loyihalarni birlashtirgan emas; MSI Thin 15 uchun Tier 1 (Gitleaks, YARA, pip-audit, Semgrep CE on-demand) tavsiya etildi, og'ir residentlar (Wazuh, Suricata, MISP, SpiderFoot, HexStrike, Shannon, Strix) defer.
- **Keyingi qadam:** foydalanuvchi roziligidan keyin Tier 1 integratsiyasi + DefenseEngine listed-only tuzatish.

## HACKLESS v3 — Tier 1 OSS integratsiyasi (2027-01-01)

- Status: PASS (hackless 41 passed, ruff toza). Foydalanuvchi auditdan keyin rozilik berdi.
- O'rnatildi: Gitleaks 8.30.1 (MIT, ~/.openjarvis/tools/gitleaks), yara-python 4.5.4 (BSD-3), pip-audit 2.10.1 (Apache-2.0), Semgrep CE 1.190.0 (LGPL-2.1) venv'da.
- Kod: engines.py — _resolve_tool (PATH/venv/~/.openjarvis/tools), Gitleaks adapteri (redacted JSON, secret_redact, dedupe), Semgrep adapteri (workspace bo'yicha bir marta, JSON), pip-audit (pinned requirements, --no-deps, dedupe, unpinned skip), YARA built-in 4 qoida yara-python orqali, DefenseEngine listed-only suricata/wazuh olib tashlandi.
- Xavfsizlik: tools.execute permission gate, HACKLESS_DISABLE_EXTERNAL_TOOLS env kill-switch, _quote_arg Windows-safe quoting.
- Real smoke: Semgrep 1 match (~12s), pip-audit 5 unikal vuln, Gitleaks redacted secret, YARA 3 match.
- Testlar: tests/hackless/test_tier1_adapters.py (9 test); eski testlar conftest bilan izolyatsiya qilingan.
- NOT VERIFIED: exe qayta qurilib jonli E2E hali tekshirilmagan (keyingi qadam).

## HACKLESS v3 — Tier 2 / Tier 3 bosqichi (2027-01-01)

- **Status:** PASS (hackless 51 passed, ruff toza). Foydalanuvchi "hammasi tierlarni o'zin bilib boshla" dedi.
- **O'rnatildi:** Trivy 0.77.0 (Apache-2.0, ~/.openjarvis/tools/trivy, ~181 MB), nmap 7.92 portable (NPSL/GPL-2.0, ~/.openjarvis/tools/nmap, Npcap yo'q -> connect mode), OWASP ZAP 2.17.1 (Apache-2.0) + Temurin JRE 17.0.21.1 (~/.openjarvis/tools/zap, java), ClamAV 1.5.5 (GPL-2.0, ~/.openjarvis/tools/clamav, freshclam DB ~113 MB).
- **Kod:** engines.py — Trivy workspace bo'yicha bir marta JSON parse/dedupe/CWE-1395; nmap connect scan XML parse + permission gate; ZAP loopback daemon API baseline (spider+passive, random API key, -Xmx768m, har safar shutdown); ClamAV --database + infected output -> HIGH CWE-506 + resolver alias; web_api curl va osint maigret/holehe listed-only olib tashlandi. DefenseEngine'dagi listed-only muammo avvalgi bosqichda tuzatilgan.
- **Jonli E2E (exe server):** workspace assessment 50.0s -> Trivy 9, pip-audit 9, Semgrep 1, Gitleaks, YARA 3, clamscan ok infected=0; web/attack assessment http://127.0.0.1:8000 100.9s -> ZAP alerts=20 findings=16 informational=4, nmap open=[8000,11434], evidence chain valid (25 yozuv).
- **Tier 3/4 defer:** Wazuh, Suricata, MISP, SpiderFoot, HexStrike, Shannon, Strix, Gideon, Vigil/AgentSec o'rnatilmadi (resident og'ir / Docker+LLM / tashqi API kalit / loyiha nomi noaniq) — OSS_AUDIT_v3.md 11-bo'lim.
- **NOT VERIFIED:** ClamAV real malware (EICAR) hostda Windows Defender faylni bloklashi sababli tasdiqlanmadi; infected output parser unit test bilan qoplangan, benign fayl skani rc=0.
- **Testlar:** test_tier2_adapters.py (10 test) + conftest tashqi vositalar izolyatsiyasi (ZAP ham).

## Yakuniy yopilish — to'liq regressiya va release holati (2027-01-01)

- **Status:** PASS — full backend suite **16,671 passed, 188 skipped, 0 failed, 0 error** (428.67 s, `-n 4`); frontend `vitest` **186 passed** (31 fayl), `tsc -b` toza; hackless 51 passed.
- **Tuzatilgan regressiyalar:**
  - Rust `openjarvis_rust` extension eskirgan edi (BM25Memory'da `delete`/`clear` yo'q) — `maturin develop` bilan qayta qurildi; memory testlari (7) yashil.
  - OJ-P39 wake threshold 0.55 ga ko'targan, 2 test 0.4 ni kutayotgan edi (`tests/cli/test_wake_cmd.py`, `tests/speech/test_duplicate_wake_real_model.py`) — 0.55 ga moslashtirildi.
  - P33 resource admission RAM floor (1024 MB) parallel test muhitida host RAM kamayganda ask/agent/channel testlarini yiqitardi (110 failure) — `tests/conftest.py` test muhitida `OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB=0` qiladi; `test_resource_routes.py` shipped default 1024 ni alohida env bilan tekshiradi.
  - `tests/cli/test_wake_cmd.py` dagi 2 ta eski ruff xatosi (unused import, E501) tuzatildi; ruff o'zgargan fayllarda toza.
- **Tozalash:** repo ildizidagi ignored test-artefakt papkasi (`Usersi7AppDataLocalTempopenjarvis-final-*`) va vaqtinchalik HACKLESS skan fayllari o'chirildi.
- **Halol NOT VERIFIED (o'zgarmagan):** real-mic wake/barge-in alohida qayta o'lchovi (owner accepted-risk), iPhone LAN TLS (qurilma yo'q), Gmail to'liq sync javob sifati, Chrome DevTools ulanishi, ClamAV EICAR (Windows Defender bloklaydi).
- **Holat:** Mission tracker 29/29 DONE, HACKLESS Tier 1–3 integratsiyalangan, HACKLESS Tier 3/4 og'irlari hujjatlashtirilgan holda defer; loyiha yopish uchun to'liq regressiyadan o'tdi.


## HACKLESS — dedicated UI workspace A–H (2027-01-01)

- **Status:** PASS — frontend **203 passed** (35 fayl), `tsc -b` toza, `npm run build` muvaffaqiyatli; backend HACKLESS **56 passed**, `ruff check` toza; full backend suite **16,676 passed, 188 skipped, 0 failed** (510.40 s, `-n 4`); Tauri production build `openjarvis-desktop.exe` + MSI + NSIS qurildi; yangi exe ishga tushirildi (pid 25936, `/health` ok, `/v1/hackless/engines` 200).
- **Yangi UI:** alohida `/hackless/*` workspace (OpenJarvis Layout'idan tashqarida, grafit/cyan), A–H bo'limlari — Command Center, AI Security Brain, Security Engines, Security Operations, Remediation Center, Security Tools Center, Plugin Center, Evidence & Reports; Sidebar'da “Run HACKLESS”, Dashboard'da real “HACKLESS Lab Security” kartasi.
- **Backend UI-support API'lari:** `POST /v1/hackless/scope/validate`, `GET /v1/hackless/tools?refresh=`, enriched `GET /v1/hackless/assessments` (severity/engines/evidence_head), plugin `directory`/`diagnostics`/`file_name`/`sha256`; `ScopeEntry.matches_url()` `url_prefix` xatosi tuzatildi (host/port/path-prefix chegarasi; sibling path va boshqa port rad etiladi) + regressiya testlari.
- **Jonli headless Chrome click-through:** barcha A–H yuklandi; scope validate `scope active` + `target in scope` (owner confirmation localStorage'ga yozilmadi); Evidence 46 finding / 53 evidence, chain verify `valid`, Markdown preview 19,568 belgi, baseline comparison, finding detail; Remediation plan + audit log; Tools 10/11 (`dig` unavailable); Plugins halol bo'sh holat; Engines 12; Brain jonli model javobi `HACKLESS_OK` (3.4s); konsol xatolari/exceptions yo'q. Skrinshotlar `artifacts/hackless-ui/`.
- **Tauri artefaktlari:** `frontend/src-tauri/target/release/openjarvis-desktop.exe` (22,878,208 B, SHA-256 `6F5BC2C1...D66167`); MSI 9,699,328 B (`C8B58E47...E47FD0`); NSIS 7,206,951 B (`1967B224...D6411`).
- **Bog'liqlik tuzatishi:** venv'dagi `openjarvis_rust` eski BM25 extension sababli 7 memory testi yiqilgan edi; `maturin develop --release` (openjarvis-python) bilan qayta qurildi, full suite yashil.
- **Halol NOT VERIFIED:** assessment cancel endpoint yo'q; ZAP faqat passive baseline; ClamAV EICAR (Windows Defender bloklaydi); Docker daemon yo'q; Tier 3/4 og'ir vositalar o'rnatilmagan; `dig` yo'q; plugin o'rnatilmagan; real-mic wake/barge-in qayta o'lchovi; iPhone LAN TLS (qurilma yo'q); Gmail to'liq sync javob sifati.
- **Holat:** barcha o'zgarishlar **commit qilinmagan** (foydalanuvchi ruxsatisiz commit/push qilinmadi); HEAD `24171686`.
