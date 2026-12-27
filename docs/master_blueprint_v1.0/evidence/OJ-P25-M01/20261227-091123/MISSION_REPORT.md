# OJ-P25-M01 — Mission report

- **Mission:** `OJ-P25-M01` — final pre-release acceptance & regression campaign (post-v1.0)
- **Date (UTC):** 2026-12-27
- **Status:** `DONE` (acceptance/regression PASS)
- **Decision label:** `PRE_RELEASE_ACCEPTANCE_ACCEPTED`
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P25-M01/20261227-091123/`

## Summary

Ran the end-to-end pre-release acceptance pass on the live local stack
(`jarvis serve`, HUD, speech, digest, memory, channels, tools, agents,
PWA/manifest) plus a full backend and frontend regression, triaged every
failure, fixed the real regressions, and re-verified.

Live config (`C:\Users\i7\.openjarvis\config.toml`) and its model routing
invariants were not modified by this campaign: `intelligence.default_model =
"qwen3.5:2b"`, live server `--engine ollama --model qwen3.5:2b`, 2B fast lane
default OFF, 4B preferred CPU-only, 9B explicit-only with no preload and no
automatic GPU routing. The live config was only changed by the earlier email
routing fix (adding `digest_collect` to `tools.enabled`), which is part of the
same pre-release work.

## 1. Live acceptance probes (2026-12-27, `live_acceptance.json`)

- `/health` 200; `/v1/info` → `qwen3.5:2b` / `jarvis` / `ollama`.
- `/v1/status?source=gui`: READY at 08:56; during the full-suite CPU load the
  vision probe reported `DEGRADED - camera backend timed out after 4s`. Direct
  `ocr_languages(timeout=4.0)` after the load returned in 0.44–0.52 s with
  `available=True` (en-US, ru). Treated as a transient load artifact, not a
  regression.
- Speech: `/v1/speech/tts/health` 200 (`kokoro`/`bm_george`);
  `POST /v1/speech/synthesize` 200 `audio/wav` 142,844 B (35.2 s, real Kokoro
  synthesis); `/v1/speech/health` 200 `faster-whisper`.
- Digest: `/api/digest` 200 (`text/sections/sources_used/generated_at/model_used/voice_used/audio_available`),
  `/api/digest/schedule` `{"enabled":true,"cron":"0 5 * * *"}`,
  `/api/digest/history` 2 entries (latest 2026-12-27T08:11:35, `bm_george`).
- Chat routing (commit `d36e72c9`): "Check my emails" (67.5 s) and
  "Emaillarimni tekshir" (46.0 s) both invoked `digest_collect` and returned
  real Gmail messages (Meta, Instagram, Grammarly, OpenRouter).
- HUD: `/hud` 200 (37,847 B), `/hud/full` 200 (72,076 B); screenshots
  `hud_full_live.png` (LINK ACTIVE, 3/7 READY, wake STANDBY, TTS kokoro,
  upcoming digest job) and `web_app_live.png`.
- API surface: `/openapi.json` 103 paths; `/metrics` 200; `/v1/tools` 200
  (38,014 B); `/v1/agents` 200; `/v1/models` 3 models; `/v1/skills` empty;
  `/v1/memory/*` sqlite available; `/v1/feedback/stats` `{"total":0,"mean_score":0.0}`;
  `/v1/channels/status` `not_configured`; `/v1/agents/health` `idle:1`;
  `/v1/managed-agents` 1 ("JARVIS EXP"); `/v1/traces?limit=3` latest query
  "Emaillarimni tekshir"; `/v1/live-status` 200 (RTX 2050 reported);
  `/manifest.webmanifest` 200; `/sw.js` 200.
- `/a2a/` and `/.well-known/agent.json` on the `jarvis serve` port return the
  SPA catch-all HTML by design: the A2A node is a separate process
  (`jarvis a2a serve`, covered by OJ-P14-M01/OJ-P23-M01) — not a bug.
- `GET /v1/security/scan` timed out (route is not a GET endpoint); not scored.

## 2. Doctor (`doctor.json`, 2026-12-27)

84 checks: **25 ok / 54 warn / 3 info / 2 fail**.

- OK highlights: config file/parse, Models: ollama (2b/4b/9b + embed),
  Default model `qwen3.5:2b`, Speech faster-whisper ready, Voice capabilities
  ready, Security profile personal, Credential storage, Tool verification
  (40 tools can prove effect), Status api/ollama/gui/memory READY.
- WARN: wake STANDBY (listener running), browser STANDBY (Playwright
  installed, no session), vision DEGRADED (transient load timeout above),
  optional engines/verifiers.
- FAIL (2, historical): `desktop_context.observation_digest` and
  `desktop_screen.observation_digest` verifier-health mismatches recorded
  earlier (one-off 2026-12-26/27 snapshots), caused by real desktop state
  changing between observation and verification. Left unchanged and reported
  honestly; not caused by this campaign.

## 3. Full backend regression

- **Run 1** (2026-12-27, `full_pytest_run1.log/.xml`): `16200 passed, 10 failed,
  211 skipped, 1125 warnings in 1237.47 s`. A first attempt stalled in worker
  teardown (leftover test-spawned node WhatsApp bridge processes); it was
  cleaned up and the suite re-run with `-v --junitxml`.
- Triage of the 10 failures:
  1. `tests/server/test_speech_routes.py` — 7 tests. Root cause: commit
     `111e787e` compared the cached backend's `backend_id` against the live
     config `voice_preferences` on every call and discarded a backend injected
     directly on `app.state` (mock in tests) when it differed from live config
     (`kokoro`), re-running real discovery. **Fix:** record the preference the
     server itself discovered in `app.state.tts_preferred` and only re-resolve
     when that recorded preference changes; injected backends are returned
     as-is. HUD voice-switch hot reload still works. Added 2 regression tests
     (re-resolve on preference change; injected backend untouched).
  2. `tests/cli/test_digest_cmd.py::test_digest_process_does_not_exit_before_playback_finishes`
     — `subprocess.TimeoutExpired` at 30 s under xdist CPU load (cold
     `openjarvis.cli` import in a fresh interpreter); passed standalone.
     **Fix:** raise the subprocess timeout to 120 s (matches other subprocess
     tests); the playback-completion assertion is unchanged.
  3. `tests/speech/test_wake_word.py::test_module_does_not_import_audio_or_network_libraries`
     — subprocess probe timeout under xdist load; passed standalone unchanged
     (no test/code change).
  4. `tests/tools/test_tool_contract_matrix.py::test_generated_matrix_document_is_in_sync`
     — matrix doc lacked the commit `d36e72c9` `digest_collect` email/calendar
     description. **Fix:** regenerated
     `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` with
     `scripts/tool_contract_matrix.py --markdown --check` (MATRIX_OK: 94
     advertised rows, 64 consequential, 30 read, 62 valid schemas).
- Targeted re-verification after fixes: speech routes 25 passed; digest + wake
  + matrix doc sync passed; tool matrix + HUD routes + speech routes 79 passed;
  ruff clean on changed files.
- **Run 2** (final, `full_pytest_final.log/.xml`): `16212 passed, 211 skipped,
  0 failed, 1126 warnings in 882.32 s (0:14:42)`. The +2 passed count over run 1
  is the two new TTS re-resolve regression tests; all 10 run-1 failures are
  resolved and no new failure appeared.

## 4. Frontend

- `npm test`: **29 files / 168 tests passed** (`frontend_vitest.txt`).
- `npm run build`: success (`frontend_build.txt`); non-blocking warnings
  (chunk >500 kB, ineffective dynamic import in `analytics.ts`).
- Observation (not changed): the upstream web UI shows an opt-in "Win a Mac
  mini" giveaway/analytics modal (PostHog/Supabase, opt-out "Continue without
  sharing" available). Removing it is an owner product decision.

## 5. Limits & owner follow-ups

- Physical microphone/speaker/camera acceptance on owner hardware was not
  re-run; OJ-P19 unavailable/degraded acceptance remains the latest real-mic
  evidence. Wake listener was STANDBY during probes.
- Publicly trusted code signing, public CA/PKI, and native mobile store signing
  remain owner/external follow-ups (unchanged from OJ-P22/OJ-P23).
- Real third-party credentials remain owner-owned; the Gmail Testing OAuth
  refresh token may expire in ~7 days (re-run `jarvis connect gmail`).
- Historical desktop verifier-health mismatch (2 doctor FAILs) is recorded,
  not silently cleared.
- The full-suite teardown hang seen on the first attempt can recur if
  test-spawned node bridge processes survive; run with `-v` and a process-tree
  cleanup fallback.

## 6. Files changed by OJ-P25-M01

- `src/openjarvis/server/api_routes.py` — `_resolve_tts_backend` tracked
  preference re-resolve fix (+ import order).
- `tests/server/test_speech_routes.py` — 2 new regression tests.
- `tests/cli/test_digest_cmd.py` — subprocess timeout 30 s → 120 s.
- `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` —
  regenerated (email/calendar description for `digest_collect`).
- `docs/master_blueprint_v1.0/evidence/OJ-P25-M01/20261227-091123/` — this
  report, `manifest.json`, `doctor.json`, `live_acceptance.json`,
  `frontend_vitest.txt`, `frontend_build.txt`, `hud_full_live.png`,
  `web_app_live.png`, `full_pytest_run1.log/.xml`,
  `full_pytest_final.log/.xml`.
- `docs/master_blueprint_v1.0/POST_V1_0_STATUS.md` — OJ-P25-M01 row, commit
  table entries, verification baseline.

Dirty pre-existing working-tree items (`frontend/tsconfig.tsbuildinfo`,
`uploads/`) were not included. Live `C:\Users\i7\.openjarvis` data/DB was
not overwritten. Master blueprint/tracker/current-state/protocol and the
OJ-P13-M02 fixed-point evidence were not edited.
