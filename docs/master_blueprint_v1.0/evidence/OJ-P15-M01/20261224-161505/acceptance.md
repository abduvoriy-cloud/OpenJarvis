# OJ-P15-M01 — Incomplete capability hardening

- **Mission:** `OJ-P15-M01` (post-v1.0 hardening; no active v1.0 docs changed)
- **Status:** `DONE` — hardening acceptance PASS (with honest limits below)
- **Date (UTC):** 2026-12-24
- **Decision label:** `INCOMPLETE_CAPABILITY_HARDENING_ACCEPTED` (separate evidence directory; `OJ-P13-M02` manifest/fixed-point untouched)

## Objective

Close the major capabilities that were previously partial/incomplete in the
Jarvis runtime without weakening safety or claiming unverified behaviour:

1. real SSE token streaming (TD-07)
2. gateway daemon lifecycle/status/logs
3. A2A TLS wiring, persistent task store, device registry/pairing/revoke
4. approval replay/TTL/atomic check→execute and audit retention (TD-13)
5. browser CDP attach (TD-05)
6. microphone busy/unavailable hardening (voice)
7. installer smoke (TD-15) and optional dependency visibility in doctor

## Delivered

- **TD-07 SSE streaming**
  - `src/openjarvis/orchestration/coordinator.py`: real token synthesis stream
    (`_stream_synthesis`) with safe fallback to blocking synthesis.
  - `src/openjarvis/agents/jarvis.py`: `supports_token_streaming = True`,
    forwards `on_token` to the coordinator.
  - `src/openjarvis/server/routes.py`: SSE emits token chunks through an
    `asyncio.Queue` fed via `loop.call_soon_threadsafe`; falls back to final
    content when no token arrived.
- **Gateway daemon**
  - `src/openjarvis/daemon/gateway.py`: real `GatewayDaemon` lifecycle
    (channel connect/disconnect with per-channel error isolation, scheduler
    start/stop, serialisable status snapshot).
  - `src/openjarvis/cli/gateway_cmd.py`: `gateway start/stop/status --json/
    logs --lines/--install`, backed by the existing daemon lifecycle.
- **A2A hardening**
  - `src/openjarvis/a2a/store.py`: SQLite task persistence (`A2ATaskStore`).
  - `src/openjarvis/a2a/devices.py`: `DeviceRegistry` with SHA-256 token
    hashes (no plaintext tokens stored/listed), one-time pairing, authenticate,
    list, revoke.
  - `src/openjarvis/a2a/server.py`: persistent tasks + master/device bearer
    authentication with revocation enforcement.
  - `src/openjarvis/a2a/client.py`: `ca_cert` / `verify_tls` support.
  - `src/openjarvis/cli/a2a_cmd.py`: `--tls-cert/--tls-key`, `pair`, `devices`,
    `revoke`.
- **TD-13 approval hardening**
  - `src/openjarvis/tools/approval_store.py`: RLock, `approval_audit`
    table/indexes, `record_audit/list_audit/prune_audit` (default 90 days,
    env `OPENJARVIS_APPROVAL_AUDIT_RETENTION_DAYS`, prune on init), atomic
    `decide/claim_for_execution/mark_executed/release_execution/
    expire_action/mark_notification_sent`, `expire_stale` for pending+approved,
    expired actions not returned as approved.
  - `src/openjarvis/server/approval_routes.py`: replay/expired → HTTP 409,
    missing → 404.
  - `src/openjarvis/tools/proactive_tools.py`: replay denied, high-tier
    remember blocked, atomic claim→execute.
  - `src/openjarvis/cli/serve.py` and `src/openjarvis/agents/proactive_agent.py`:
    production paths use the atomic decide/claim/execute/expire API.
- **TD-05 browser CDP**
  - `src/openjarvis/tools/browser.py`: `OPENJARVIS_BROWSER_CDP_URL` attach via
    `connect_over_cdp`, existing tab reuse, `OPENJARVIS_BROWSER_HEADLESS`;
    user browser/tabs are not closed on CDP attach; `browser_capability()`
    reports transport/CDP configuration.
  - `src/openjarvis/cli/doctor_cmd.py`: Browser automation check reports CDP
    attach vs local Chromium install.
  - `docs/design/2026-12-11-browser-integration-boundary.md`: section 8
    documents CDP attach and the extension-bridge limitation.
- **Voice mic-busy hardening**
  - `src/openjarvis/speech/_audio_device.py`: reload-safe
    `is_transient_audio_open_error` (guard contention `REASON_HELD` fails
    fast; transient `REASON_UNAVAILABLE`/PortAudio busy errors retry),
    `open_raw_input_stream` bounded retry (3 attempts, exponential backoff).
  - `voice_io.record_until_silence_detailed`,
    `_voice_pipeline.GuardedMicrophoneCapture.capture` and
    `_wake_listener.WakeListener._open_stream` use the retry helper.
  - `_wake_listener.py`: implicit `AudioDeviceManager` format validation/
    fallback only when the real host API is available; transient reason
    classifier excludes detector/model failures.
  - `_wake_supervisor.py`: PortAudio busy/unavailable classified as transient.
  - `_assistant_loop.py`: bounded in-session listener retry (default 2 retries,
    0.25 s backoff) with unchanged token/no re-arm; exhaustion keeps the old
    DEGRADED + disarm behaviour.
- **TD-15 installer smoke + optional deps visibility**
  - `doctor_cmd._check_optional_deps`: added optional external executable
    checks for FFmpeg, Docker and cloudflared (warn with install hint, never
    error).
  - `tests/speech/test_mic_busy.py`, `tests/tools/test_browser_cdp.py`,
    `tests/tools/test_approval_store_hardening.py`,
    `tests/a2a/test_a2a_hardening.py`, `tests/daemon/test_gateway.py`: new
    regression coverage.

## Verification

| Check | Result | Evidence |
|---|---|---|
| `pytest tests/a2a tests/daemon tests/server tests/orchestration -q` | **1222 passed** | `pytest_regression_core.out` |
| `pytest tests/cli -q` | **1110 passed, 5 skipped** | `pytest_cli.out` |
| `pytest tests/speech -q` | **1324 passed, 1 skipped** | `pytest_speech.out` |
| `pytest` approval-related suites (8 files) | **110 passed** | `pytest_approval_suite.out` |
| `pytest` browser-related suites (6 files, no live browser) | **299 passed, 1 skipped** | `pytest_browser_suite.out` |
| Targeted hardening files (doctor, approval, browser CDP, mic-busy, proactive) | **99 passed** | `pytest_hardening_targeted.out` |
| `ruff check` new test files | rc 0 | `ruff_new_files.out` |
| `ruff check --select F,E9` all changed source files | rc 0 | `ruff_changed_select.out` |
| `py_compile` changed/new Python files | rc 0 | `py_compile.out` |
| Live probes (SSE, A2A, gateway, doctor/CDP) | **4/4 probe groups PASS** | `live_probes.json` |
| Installer smoke (MSI extract + NSIS temp install/uninstall) | **PASS** | `installer_smoke.json` |
| Optional modules/binaries probe | recorded; missing items are warnings | `optional_deps.json` |
| Docs consistency read-only | **41/41, all_consistent=true** | `docs_consistency.json`, `docs_consistency.out` |
| Fixed-point check | **FIXED_POINT=true, 41 files, 0 hash mismatches** | `fixed_point.out` |
| Mojibake fast scan | **3173 text files, 0 files with mojibake** | `mojibake_scan.out` |
| Live config SHA-256 | unchanged `ebb76273…8748` (1352 B) | `fixed_point.out`, `post_checks.json` |

Note: the single combined `pytest` invocation was interrupted at ~73% by the
shell/console environment with no test failure summary
(`pytest_regression_combined_partial.out`). The same suites were immediately
re-run split as core (1222 passed) and CLI (1110 passed, 5 skipped); both
completed rc 0.

### Live probes (`live_probes.json`, temp `OPENJARVIS_HOME`, no live data writes)

- **SSE real streaming** — FastAPI `TestClient` against `create_app` with a real
  `JarvisAgent` + `OllamaEngine` (`qwen3.5:2b`, Ollama 0.40.25):
  HTTP 200, `text/event-stream`, **9 token chunks**, 23 content chars, `[DONE]`
  present, 8,486 ms end-to-end. Token streaming is real, not a single buffered
  chunk.
- **A2A live** — separate `jarvis a2a serve` subprocess on loopback:
  CLI `a2a pair` → device token returned once; discovery name `Probe Node`;
  device token send/get echo match; master token send OK; wrong token → 401;
  server restarted → persisted task still returned same output; CLI `a2a revoke`
  → device token 401; `devices --json` shows `revoked=true` and never includes
  tokens.
- **Gateway lifecycle** — temp `OPENJARVIS_HOME`, ephemeral port:
  initial status `not_running`; `gateway start` rc 0; status reaches
  `running/ready`; `GET /v1/info` → 200 (`engine=ollama`, model present);
  `gateway logs` rc 0; `gateway stop` rc 0; final status `not_running`; port
  closed.
- **Doctor CDP + optional binaries** — `jarvis doctor --json` rc 0:
  Browser automation reports Playwright installed; with
  `OPENJARVIS_BROWSER_CDP_URL=http://127.0.0.1:9222` the message becomes
  "Playwright is installed (CDP attach)"; optional FFmpeg/Docker/cloudflared
  checks are present and warn with install hints.

### Installer smoke (`installer_smoke.json`)

- MSI: `msiexec /a OpenJarvis_1.0.1_x64_en-US.msi /qn TARGETDIR=temp` → rc 0;
  extracted `PFiles\OpenJarvis\openjarvis-desktop.exe` 22,392,832 B,
  ProductName `OpenJarvis`, FileVersion `1.0.1`, signature `NotSigned`.
- NSIS: `/S /D=temp` install rc 0 → `openjarvis-desktop.exe` + `uninstall.exe`;
  silent uninstall rc 0 and install dir removed.
- Built exe, MSI-extracted exe and NSIS-installed exe share size and version
  metadata; SHA-256 hashes differ across the three packaging/extraction passes
  (cause not independently verified; recorded in JSON). No GUI app was launched
  and Program Files was not modified.

## Not verified / limits

- **No real second physical device**; A2A acceptance is loopback on this
  machine. Device registry/pairing/revoke and persistence are verified locally.
- **TLS live handshake not probed**: `openssl`, `cryptography` and `trustme`
  are absent on this host, so no self-signed cert was generated; `--tls-cert/
  --tls-key` and client `--ca-cert` are unit/CLI tested only.
- **Chrome/Edge extension bridge does not exist in this repo**; CDP attach
  (`OPENJARVIS_BROWSER_CDP_URL`) is supported and documented as the boundary.
- **Real microphone busy device test requires the owner at the machine**;
  mic-busy hardening is verified with simulated hardware tests (190 speech
  tests in the earlier subset + full speech suite now 1324 passed, 1 skipped).
- **MSI was administratively extracted only**, not installed system-wide;
  NSIS was installed/uninstalled in a temp directory. Installers are unsigned.
- **Desktop/vision remains Windows-only; no mobile app**.
- **Optional external tools absent on this host**: `ffmpeg`, `docker`,
  `cloudflared`, `openssl` → related features cannot run here (doctor reports
  them as warnings). Optional Python modules (playwright, faster_whisper,
  openwakeword, kokoro, sounddevice, onnxruntime, torch) are present.
- Pre-existing `ruff` E501 line-length findings remain in unrelated old lines of
  touched files; changed/new lines pass `F,E9` and new files pass full ruff.
- Active v1.0 docs/tracker/state/blueprint and `OJ-P13-M02` evidence were left
  unchanged; fixed-point and 41/41 consistency checks still pass.

## Rollback / recovery

- No destructive git operations, staging, commits, or live-home writes were
  performed. All changes remain in the pre-existing dirty tree (0 staged,
  HEAD `debe66644223943788c843e1c5341b3e421c9f10`).
- New files: `tests/speech/test_mic_busy.py`,
  `tests/tools/test_browser_cdp.py`,
  `tests/tools/test_approval_store_hardening.py`,
  `tests/a2a/test_a2a_hardening.py`, `tests/daemon/test_gateway.py`,
  `src/openjarvis/a2a/store.py`, `src/openjarvis/a2a/devices.py`,
  this evidence directory.
- Modified source files are listed in `MISSION_REPORT.md`; revert individually
  with standard diff review if needed.
