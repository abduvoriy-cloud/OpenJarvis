# OJ-P19-M01 - Real microphone unavailable/degraded acceptance (owner-run)

- **Mission:** `OJ-P19-M01` (closes the owner-dependent real mic band deferred by
  `OJ-P17-M01`; same area as `OJ-P8-M02` mic-busy acceptance)
- **Status:** `DONE` - owner-operated live acceptance PASS (limits below)
- **Date (UTC):** 2026-12-24
- **Decision label:** `REAL_MIC_UNAVAILABLE_DEGRADED_ACCEPTANCE`
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P19-M01/20261224-183228/`
- **Owner:** user (microphone owner ran every live step; agent did not open,
  reconfigure, start or stop any microphone/listener)

## Objective

Verify on real hardware that the wake listener handles an unavailable
microphone cleanly and recovers:

1. baseline wake/runtime state and diagnostics offset;
2. real unavailable input device -> listener fails cleanly, persists
   `degraded`, does not increment `failures`, releases the microphone;
3. device restored -> a fresh `wake assist --no-keep-awake` session clears
   `degraded` and exits normally;
4. config unchanged (SHA-256 before/after), no active v1.0 doc edits.

## Method (owner-operated)

1. Baseline captured by the agent read-only:
   `mic_baseline.json` - 724 diagnostics records, 24 wake trials baseline
   summary, 6 session_end records, `failures_total=0`, wake `state=disabled`,
   `microphone_owned=false`, config SHA
   `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`.
2. Owner disabled/unavailable'd the default input device (Windows privacy /
   device access), then ran `jarvis wake assist --no-keep-awake`.
   Output: `state: ERROR`, `PortAudioError: Error opening RawInputStream:
   Unanticipated host error [PaErrorCode -9999] ... [MME error 1]`, then
   `state: SHUTTING_DOWN`, `Voice mode off.` (clean exit, no hang).
3. Agent collected read-only state: `mic_unavailable.json` and
   `jarvis wake status`:
   `degraded: true`, `degraded_reason: "PortAudioError"`,
   `runtime_state: "DISABLED"`, `state: "disabled"`,
   `microphone_owned: false`, `microphone_owner: null`, `keep_awake: false`;
   text status showed `Degraded: PortAudioError`, `Microphone: free`.
   Diagnostics delta: 8 records, 2 `session_end` records, `failures_total: 0`.
4. Owner restored the device and ran `jarvis wake assist --no-keep-awake`
   again until standby, then `Ctrl+C`. Agent collected
   `mic_recovery.json` / `wake status --json`:
   `degraded: false`, `degraded_reason: ""`, `runtime_state: "DISABLED"`,
   `microphone_owned: false`; new session id present in diagnostics with
   `session_end failures: 0`; `wake-session.json`:
   `degraded: false`, `last_error: ""`, `failures: 0`, `keep_awake: false`.

## Acceptance matrix

| Criterion | Expected | Observed | Result |
|---|---|---|---|
| Unavailable microphone classified transiently | listener `failed` + `degraded`, no hang | `PortAudioError` (MME error 1), clean `SHUTTING_DOWN`, `Voice mode off.` | PASS |
| Degraded state persisted/reported | `degraded: true`, `degraded_reason` non-empty | `degraded=true`, `degraded_reason="PortAudioError"`; text `Degraded: PortAudioError` | PASS |
| `failures` not incremented by unavailability | `failures=0` | `session_end failures=0`, `failures_total=0` in delta | PASS |
| Microphone released | `microphone_owned=false` | `microphone_owned=false`, `microphone_owner=null`, `Microphone: free` | PASS |
| `keep_awake` stays off | `keep_awake=false` | `keep_awake=false` (status and session) | PASS |
| Recovery after device restored | fresh session clears degraded | `degraded=false`, `degraded_reason=""`, new `session_end failures=0` | PASS |
| Config unchanged | same SHA-256 | `ebb76273...847748` unchanged (`config_sha_unchanged=true`) | PASS |
| Simulated-hardware busy/unavailable regression suite | all pass | `pytest tests/speech/test_mic_busy.py` -> **9 passed** | PASS |
| Active v1.0 docs / fixed point | untouched | docs consistency 41/41, FIXED_POINT=true, 41 manifest files, 0 mismatches | PASS |

## Verification

| Check | Result | Evidence |
|---|---|---|
| Owner live unavailable run | PASS (see matrix) | `mic_unavailable.json` |
| Owner live recovery run | PASS (see matrix) | `mic_recovery.json` |
| Baseline snapshot | recorded | `mic_baseline.json` |
| `pytest tests/speech/test_mic_busy.py -q` | 9 passed | `pytest_mic_busy.out` |
| Docs consistency read-only | 41/41, `all_consistent=true` | `docs_consistency.json`, `docs_consistency.out` |
| Fixed-point check | TRUE, 41 files, 0 mismatches | `fixed_point.out` |
| Mojibake fast scan | 3202 files scanned, 0 mojibake | `mojibake_scan.out` |
| Owner runbook | recorded | `owner_runbook_mic.md` |

## Honest limits

- The live failure was a **real unavailable input device** (MME error 1,
  PortAudioError), not an exclusive-mode "busy" contention produced by another
  recording application. Windows shared-mode capture usually does not fail when
  another app records, so the explicit "held/exclusive busy" branch remains
  covered by simulated-hardware tests (`tests/speech/test_mic_busy.py`,
  `REASON_HELD` / `REASON_UNAVAILABLE` / transient retry paths), not by a second
  live run.
- The 10-wake / stop-barge-in owner protocol from
  `OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md` was not re-run here; this mission
  only targets the mic-busy/unavailable deferral.
- No active v1.0 docs were modified; the `OJ-P17-M01` evidence folder was left
  untouched (its manifest stays valid). This mission is additive evidence.
- Diagnostics contain only numeric/enumerated fields; no transcript, audio,
  prompt, reply or private path was copied into evidence.

## Follow-up

- Remaining `OJ-P17-M01` deferrals: Docker (admin/WSL2), elevated MSI install,
  installer code-signing, real second physical device.
- Optional: after Docker installation, re-run `jarvis doctor` and record the
  Docker optional check as `ok`.
