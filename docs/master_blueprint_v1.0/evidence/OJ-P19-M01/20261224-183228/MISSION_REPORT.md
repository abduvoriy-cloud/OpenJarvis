# OJ-P19-M01 - Mission report

- **Mission:** `OJ-P19-M01` - Real microphone unavailable/degraded acceptance
  (owner-run, post-v1.0)
- **Date (UTC):** 2026-12-24
- **Status:** `DONE` (owner-operated live acceptance PASS; limits in acceptance)
- **Decision label:** `REAL_MIC_UNAVAILABLE_DEGRADED_ACCEPTANCE`
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P19-M01/20261224-183228/`

## Summary

Closed the real-microphone deferral from `OJ-P17-M01` with an owner-operated
live test on the real host microphone:

1. **Baseline** captured read-only before any test.
2. **Unavailable device:** owner made the input device unavailable and ran
   `jarvis wake assist --no-keep-awake`. The listener failed cleanly with
   `PortAudioError` (MME error 1), exited without hanging, persisted
   `degraded=true` / `degraded_reason="PortAudioError"`, kept
   `failures=0`, released the microphone (`microphone_owned=false`), and kept
   `keep_awake=false`.
3. **Recovery:** after the owner restored the device, a fresh
   `wake assist --no-keep-awake` session completed with `session_end
   failures=0` and `wake status` returned `degraded=false` /
   `degraded_reason=""`.
4. Config SHA-256 unchanged; docs consistency 41/41 and fixed-point true;
   `pytest tests/speech/test_mic_busy.py` 9 passed.

The agent did not open, reconfigure, start or stop any microphone or listener
at any point; only the owner ran the live commands and `collect_mic_acceptance.py`
read numeric/enumerated diagnostics.

## Files in this evidence directory

- `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`
- `owner_runbook_mic.md` - step-by-step owner procedure and pass criteria
- `mic_baseline.json` - pre-run snapshot (diagnostics offset + summary + status)
- `mic_unavailable.json` - post-failure snapshot (delta summary + status)
- `mic_recovery.json` - post-recovery snapshot (delta summary + status)
- `pytest_mic_busy.out` - simulated-hardware regression suite (9 passed)
- `docs_consistency.json`, `docs_consistency.out`
- `fixed_point.out`, `mojibake_scan.out`

## Host-side changes

- The owner toggled Windows microphone device availability/privacy twice
  (unavailable -> restored). The final state is restored/allow; no system
  setting was changed by the agent.
- No live-home data was edited by the agent; `voice-diagnostics.jsonl` and
  `wake-session.json` were only read, and the owner's own `jarvis wake`
  sessions appended their normal diagnostic records.

## Probe / collector script (not committed; approved temp directory)

- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p19-probes\collect_mic_acceptance.py`
  (modes: `baseline <dir>`, `collect <dir>`)

## Verification checklist

| Check | Result |
|---|---|
| Owner live unavailable test | PASS (degraded persisted, failures=0, mic released) |
| Owner live recovery test | PASS (degraded cleared, failures=0) |
| `pytest tests/speech/test_mic_busy.py -q` | 9 passed |
| Docs consistency | 41/41 all true |
| Fixed-point | TRUE, 41 files, 0 mismatches |
| Mojibake scan | 0 / 3202 files |
| Config SHA-256 | unchanged (`ebb76273...847748`) |

## Remaining owner/admin deferrals (from OJ-P17-M01)

- Docker (requires admin/WSL2; not installed)
- Elevated MSI system-wide install (requires admin)
- Installer code-signing (requires certificate + signtool)
- Real second physical device (requires second machine)
