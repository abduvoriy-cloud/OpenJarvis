# OJ-P15-M01 — Mission Report

## Summary

**Mission:** OJ-P15-M01 — Incomplete capability hardening
**Status:** DONE
**Decision:** `INCOMPLETE_CAPABILITY_HARDENING_ACCEPTED`
**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P15-M01/20261224-161505/`

All eight planned hardening areas were completed and verified with automated
tests and live probes:

1. **TD-07 SSE** — real token streaming end-to-end; live probe produced 9 SSE
   token chunks for a real `qwen3.5:2b` answer through `JarvisAgent`.
2. **Gateway daemon** — real channel/scheduler lifecycle with error isolation
   and status; live probe start → HTTP 200 → logs → stop → port closed.
3. **A2A hardening** — persistent SQLite tasks, hashed one-time device pairing,
   master/device bearer auth, revoke; live probe verified persistence across
   server restart and 401 after revoke.
4. **TD-13 approvals** — atomic state transitions, replay/TTL rejection, audit
   table/retention, expired filtering; approval-related suites 110 passed.
5. **TD-05 browser** — CDP attach via env with existing-tab reuse; live doctor
   probe shows CDP attach state; 299 browser-suite tests passed (1 skipped).
6. **Voice mic-busy** — bounded retry on transient PortAudio busy/unavailable
   errors across push-to-talk, wake capture and listener, supervisor
   classification, loop retry without re-arm; full speech suite 1324 passed,
   1 skipped.
7. **TD-15 installer smoke** — MSI administrative extraction (rc 0) and NSIS
   temp install/uninstall (rc 0), version 1.0.1 metadata consistent; unsigned
   noted.
8. **Optional deps visibility** — doctor now lists FFmpeg/Docker/cloudflared
   warnings with install hints alongside optional Python packages.

## Final regression

- core (`tests/a2a tests/daemon tests/server tests/orchestration`): **1222 passed**
- CLI (`tests/cli`): **1110 passed, 5 skipped**
- speech (`tests/speech`): **1324 passed, 1 skipped**
- approval suites: **110 passed**
- browser suites: **299 passed, 1 skipped**
- targeted hardening files: **99 passed**
- ruff new files + `F,E9` changed sources: rc 0
- py_compile: rc 0

## Live / runtime evidence

- `live_probes.json`: SSE, A2A, gateway lifecycle and doctor/CDP/optional probes
  all PASS under temporary `OPENJARVIS_HOME`; no tokens or transcripts stored.
- `installer_smoke.json`: MSI extract + NSIS temp install/uninstall PASS.
- `optional_deps.json`: module/binary inventory.
- `docs_consistency.json`: 41/41 all_consistent true.
- `fixed_point.out`: `FIXED_POINT=True`, 41 manifest files, 0 hash mismatches,
  live config SHA unchanged.
- `mojibake_scan.out`: 3173 text files scanned, 0 with mojibake.
- `post_checks.json`: HEAD unchanged, 0 staged, porcelain summary.

## Modified source files (uncommitted; pre-existing dirty tree)

- `src/openjarvis/orchestration/coordinator.py`
- `src/openjarvis/agents/jarvis.py`
- `src/openjarvis/server/routes.py`
- `src/openjarvis/daemon/gateway.py`
- `src/openjarvis/cli/gateway_cmd.py`
- `src/openjarvis/a2a/store.py` (new)
- `src/openjarvis/a2a/devices.py` (new)
- `src/openjarvis/a2a/server.py`
- `src/openjarvis/a2a/client.py`
- `src/openjarvis/cli/a2a_cmd.py`
- `src/openjarvis/tools/approval_store.py`
- `src/openjarvis/tools/proactive_tools.py`
- `src/openjarvis/server/approval_routes.py`
- `src/openjarvis/cli/serve.py`
- `src/openjarvis/agents/proactive_agent.py`
- `src/openjarvis/tools/browser.py`
- `src/openjarvis/cli/doctor_cmd.py`
- `src/openjarvis/speech/_audio_device.py`
- `src/openjarvis/speech/voice_io.py`
- `src/openjarvis/speech/_voice_pipeline.py`
- `src/openjarvis/speech/_wake_listener.py`
- `src/openjarvis/speech/_wake_supervisor.py`
- `src/openjarvis/speech/_assistant_loop.py`
- `docs/design/2026-12-11-browser-integration-boundary.md`
- Tests: `tests/speech/test_mic_busy.py` (new),
  `tests/tools/test_browser_cdp.py` (new),
  `tests/tools/test_approval_store_hardening.py` (new),
  `tests/a2a/test_a2a_hardening.py` (new),
  `tests/daemon/test_gateway.py` (new), plus existing test adjustments where
  present in the dirty tree.

## Honest limitations

- No real second device; A2A verified on loopback.
- TLS live probe not run (no openssl/cryptography/trustme on host); TLS config
  paths are unit/CLI tested.
- Chrome/Edge extension bridge absent; CDP attach is the supported path.
- Real microphone-busy device test needs the owner at the machine; simulated
  hardware tests cover the retry/classification policy.
- MSI was extracted administratively, not installed system-wide; NSIS temp
  install/uninstall only; installers unsigned.
- Desktop/vision is Windows-only; no mobile app.
- ffmpeg/docker/cloudflared/openssl are not installed on this host; doctor
  reports them as warnings.
- Combined single pytest invocation was interrupted by the console environment
  at ~73% with no failure summary; the same suites were rerun split and both
  passed (1222 + 1110 passed, 5 skipped).
