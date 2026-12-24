# Physical Acceptance Checklist (Mission 16)

**Mission 16 — pending Mission 9a physical acceptance checklist.**
**Status: ALL ITEMS PENDING — NOT RUN IN MISSION 16.**
**No physical acceptance, wake/STT acceptance, latency, barge-in or playback
claim is made. Voice loop remains YELLOW — NOT READY; P0 is not closed;
defects 2.0-55 and 2.0-56 remain OPEN.**

Date: 2026-12-18. This checklist covers the outstanding Mission 9a physical
items recorded in `OPENJARVIS_P0_BENCHMARK_REPORT.md`,
`OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`, `JARVIS_VOICE_AUDIT.md` and
`JARVIS_DEFECT_REGISTRY.md` (2.0-55, 2.0-56). It records what evidence is
needed, which existing procedure/script applies, whether user participation is
required, and which claims are prohibited until evidence exists. Mission 16
did not execute any test, touch the microphone/speaker, or change thresholds,
models, config or devices.

Rules for every item:

- **User participation required:** every item below is user-run/performed on
  the user's real laptop audio hardware; an agent/test cannot perform or
  fabricate these acceptance results.
- **Private data:** transcripts and WAV recordings are private test data. Do
  not paste them into tracked docs, telemetry, defects or commits. Record only
  aggregate/numeric/enumerated results and private references held offline.
- **No config changes:** the run must not edit thresholds, capture settings,
  STT/TTS models, wake words, audio devices or config files. `HF_HUB_OFFLINE=1`
  and stopped wake/voice/serve processes are prerequisites for the calibration
  script.
- **Safety guard:** the calibration script refuses to run (exit code 2) if the
  wake/voice/server process is active; stop wake listener, voice loop and
  `jarvis serve` first, and keep the console output and temporary WAVs.
- **Evidence-only calibration:** calibration scores are evidence for a future
  threshold decision only; a calibration run alone does not close the physical
  acceptance gate or P0.
- **A separate real voice turn/session is required:** Mission 9a timing fields
  come from normal voice diagnostics for a real voice turn/session, not from
  the calibration script.

Existing procedure and script:

- Procedure: `docs/architecture/OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`.
- Calibration script:
  `C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py`.
- Temporary recordings directory:
  `C:\Users\i7\AppData\Local\Temp\opencode\voice_calib\`.
- Baseline/report references: `docs/architecture/OPENJARVIS_P0_BENCHMARK_REPORT.md`,
  `JARVIS_VOICE_AUDIT.md`, `JARVIS_DEFECT_REGISTRY.md`.

---

## 1. Wake calibration (score run)

- **Status:** **PENDING — NOT RUN IN MISSION 16**; no evidence recorded.
- **What is required:** Run the existing physical calibration procedure Part 1
  (score-only wake detection) using the script above, with the wake listener
  and other audio users stopped, `HF_HUB_OFFLINE=1`, and the safety lock active.
  Record the six peak wake scores for the six scripted attempts (see item 2)
  against the product threshold 0.5 as **evidence only**.
- **Exact evidence:** Procedure run date/host/device/STT-TTS-wake config and
  model ids; six peak wake scores (numeric) and whether each attempt printed
  `OK`/`miss` against 0.5; script exit status (must not be the exit-2 safety
  refusal); private WAV references kept off tracked docs. Do not paste
  transcripts/audio.
- **Existing procedure/script:**
  `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md` §"Script location and
  behaviour" and `C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py`.
- **User participation required:** **Yes.**
- **Prohibited claims:** that wake detection is accepted/calibrated/approved;
  that threshold 0.5 is validated or changed; that a calibration run closes P0,
  GATE 0 or defects 2.0-55/2.0-56; any claim derived from unrecorded/fabricated
  scores.

## 2. Six wake trials

- **Status:** **PENDING — NOT RUN IN MISSION 16**; no evidence recorded.
- **What is required:** Six wake attempts in Part 1 of the calibration
  procedure: `"Hey Jarvis"` ×3, `"Jarvis"` ×2, and the user's own wording ×1;
  5 seconds per attempt; product threshold 0.5 is not applied by the script
  (score evidence only). The six peak scores (item 1) are the per-trial
  evidence.
- **Exact evidence:** Per-trial prompt category (Hey Jarvis/Jarvis/own
  wording), numeric peak score, 5 s window observation, OK/miss at 0.5 flag;
  user-confirmed run conditions (quiet/noisy? if recorded, as enumerated
  context only); aggregate count of scores at/above 0.5. Keep private
  transcript/audio out of tracked docs.
- **Existing procedure/script:** Part 1 of
  `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`;
  `C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py`.
- **User participation required:** **Yes.**
- **Prohibited claims:** that wake false-accept/false-reject rates are
  acceptable; that six trials prove wake accuracy generally; that threshold may
  change without separate evidence + explicit user approval; that the script's
  `OK`/`miss` is a product acceptance result.

## 3. Four STT phrases

- **Status:** **PENDING — NOT RUN IN MISSION 16**; no evidence recorded.
- **What is required:** Part 2 of the calibration procedure using
  `GuardedMicrophoneCapture` and the configured STT path to speak the four
  phrases: `"What is the capital of France?"`, `"And what is the capital of
  Germany?"`, `"Hey Jarvis, what is the capital of France?"`, and
  `"Stop talking"`. The script prints `HEARD: <transcript>` for each phrase.
  Use the temporary WAVs in `C:\Users\i7\AppData\Local\Temp\opencode\voice_calib\`.
- **Exact evidence:** Four phrase entries with numeric/aggregate results
  (heard/not-heard or word-match summary, score/latency fields as produced);
  backend/model/language/beam/hotwords/VAD/silence-threshold config snapshot;
  private transcripts/WAVs kept off tracked docs. Do not paste the actual
  transcripts into tracked docs.
- **Existing procedure/script:** Part 2 of
  `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`;
  `C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py`.
- **User participation required:** **Yes.**
- **Prohibited claims:** that STT accuracy/acceptance is proven by four
  phrases; that STT model/threshold may change; that transcripts are safe to
  paste into tracked docs/telemetry; that partial phrase success closes
  2.0-55/2.0-56.

## 4. Physical voice-turn baseline

- **Status:** **PENDING — NOT RUN IN MISSION 16**; no evidence recorded.
- **What is required:** One or more real physical voice turns through the
  normal voice path (wake or press-to-talk as configured, STT, inference, TTS,
  playback) with Mission 9a numeric timing fields captured from normal voice
  diagnostics, **not** from the calibration script. The calibration script
  cannot substitute for a real voice-turn/session. Record the measured
  wake→speech-end→transcript→first-token→first-audio→playback timing baseline
  and the model/route used (`MEASURED_OFFLOAD` remains read-only).
- **Exact evidence:** Date/host/device/config/model/offload snapshot; per-turn
  numeric stage timings from normal diagnostics; success/failure outcome and
  stage; whether a real session/turn id was produced; ambient condition as
  enumerated label. No transcript text or audio in tracked docs.
- **Existing procedure/script:** `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`
  and `OPENJARVIS_P0_BENCHMARK_REPORT.md` Mission 9a timing-field definitions;
  normal voice diagnostics path (not the calibration script).
- **User participation required:** **Yes.**
- **Prohibited claims:** that voice-turn latency targets are met; that a
  single run is a statistically valid baseline; that calibration-script scores
  equal voice-turn timings; that the voice loop is YELLOW-to-GREEN without
  recorded evidence.

## 5. Wake/STT acceptance (defects 2.0-55 and 2.0-56)

- **Status:** **PENDING — NOT RUN IN MISSION 16**; both defects remain **OPEN**.
- **What is required:** User-performed acceptance of wake detection and STT on
  real hardware using the recorded calibration evidence (items 1–3) and a real
  voice turn (item 4), with the user explicitly judging whether wake/STT
  behavior is acceptable. This requires recorded evidence and explicit user
  acceptance; no code/config/threshold change is part of this checklist.
- **Exact evidence:** Evidence references to items 1–4 in this checklist;
  explicit user acceptance statement (or decline) with date, exact behavior
  observed, and whether any follow-up/defect remains; defect 2.0-55/2.0-56
  status updated only when the user acceptance and evidence exist.
- **Existing procedure/script:**
  `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md` evidence rules;
  `JARVIS_DEFECT_REGISTRY.md` entries for 2.0-55 and 2.0-56.
- **User participation required:** **Yes.**
- **Prohibited claims:** that 2.0-55/2.0-56 are closed without user acceptance
  evidence; that calibration scores alone accept wake/STT; that agent-run tests
  or doc changes close physical defects.

## 6. Barge-in and audio contention

- **Status:** **PENDING — NOT RUN IN MISSION 16**; no evidence recorded.
- **What is required:** Perform a real physical barge-in/contention test:
  interrupt TTS/playback with speech (or the configured stop/barge path) during
  a response and verify no late audio is played, the active turn is fenced/
  cancelled, the playback/capture interlock behaves correctly, and the device
  lease does not allow conflicting owners. Capture numeric contention/latency
  and late-audio counts from normal diagnostics.
- **Exact evidence:** Date/host/device/config; interrupted stage (TTS/playback/
  capture); whether late audio occurred (numeric count, not content); time to
  interrupt/stop; lease conflict outcome; terminal event/stage mapping; user
  observation of whether barge-in worked. No audio/transcript pasted into
  tracked docs.
- **Existing procedure/script:** `JARVIS_VOICE_AUDIT.md` contention/barge-in
  findings and Mission 14 F4/voice interlock acceptance criteria; normal voice
  diagnostics (no dedicated barge-in script exists in Mission 16; record exact
  manual steps/commands used).
- **User participation required:** **Yes.**
- **Prohibited claims:** that barge-in contention is fixed/accepted without
  recorded physical evidence; that late audio is impossible based on design;
  that design/doc tests prove the half-duplex interlock physically works.

## 7. Playback quality

- **Status:** **PENDING — NOT RUN IN MISSION 16**; no evidence recorded. (User
  previously reported playback steps worked and squeal was absent, but this
  checklist records no fresh Mission 16 acceptance and no full quality claim.)
- **What is required:** User listening assessment of real TTS playback on the
  laptop speaker/headphones: clarity, volume, dropouts, squeal/distortion,
  start/stop behavior, and full live Q&A playback continuity. Record the
  observation and environment/device/config.
- **Exact evidence:** Date/host/output device/volume/config/model; numeric or
  enumerated user assessment for each quality dimension; any artifact reported
  and whether reproducible; private audio references kept off tracked docs.
- **Existing procedure/script:** `JARVIS_VOICE_AUDIT.md` playback/TTS findings
  (including previous squeal report); normal voice playback path; no dedicated
  playback-quality script exists in Mission 16.
- **User participation required:** **Yes.**
- **Prohibited claims:** that playback quality is accepted/artifact-free from
  memory or a single earlier report; that TTS squeal/distortion is fixed in
  production; that audio-quality claims can be made without user listening
  evidence.

## 8. STT candidate comparison

- **Status:** **PENDING — NOT RUN IN MISSION 16**; no evidence recorded.
- **What is required:** Compare STT candidate models/settings **offline on the
  temporary WAVs** produced by the physical run (or a separate privately
  recorded fixed phrase set), using aggregate accuracy/latency metrics per
  candidate; do not change the configured STT model/config as part of the
  comparison. Any candidate change requires separate evidence + explicit user
  approval.
- **Exact evidence:** Candidate list with model/backend/version/settings;
  phrase count; per-candidate aggregate WER/word-match/accuracy and latency;
  notes on private WAV set location/time; no private transcripts in tracked
  docs; explicit recommendation/decision by user before any config change.
- **Existing procedure/script:** `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`
  Part 2 output/WAV rules and evidence rules; `JARVIS_VOICE_AUDIT.md` STT
  candidate notes; no dedicated comparison script is supplied — record exact
  commands/offline procedure used and keep outputs private.
- **User participation required:** **Yes** for recording the fixed phrase set
  and for approving any later configured-model change (offline batch scoring
  itself can be run by the user or an authorized local run; no agent executes
  it in Mission 16).
- **Prohibited claims:** that a candidate is better/accepted globally from a
  small temp set; that the configured STT model may change without approval;
  that Uzbek/mixed-language support is validated by this comparison (see C-12
  protocol in `FINAL_ARCHITECTURE_DECISION_REGISTER.md`).

## 9. Optional repeated 4B GPU measurement

- **Status:** **PENDING — NOT RUN IN MISSION 16**; optional, only if the user
  reconsiders the 4B GPU profile. No profile/config change is made by running or
  recording it.
- **What is required:** If the profile is reconsidered, repeat the historical
  33-layer 4B GPU measurement (cold/warm load, tokens/s, latency, RAM/VRAM,
  swap/thrash, STT/TTS residency) on the target laptop with the configured
  offload unchanged (`MEASURED_OFFLOAD`: 2B=25, 4B=0, 9B=20 is read-only;
  no profile change unless measured + explicit user approval). The default
  remains 4B CPU baseline (offload 0).
- **Exact evidence:** Date/host/GPU/VRAM/model placement actually used (explicit
  measurement-only flag if a temporary layer count was tested and reverted);
  load/token/latency/headroom metrics; sample count and variance; user
  observation/decision. No production config change.
- **Existing procedure/script:** `OPENJARVIS_P0_BENCHMARK_REPORT.md` and
  `docs/architecture/gpu-offload-optimization.md` measurement context; Mission
  11 C4/C6/C13 measurement protocol in
  `FINAL_ARCHITECTURE_DECISION_REGISTER.md`; no dedicated repeat script is
  supplied in Mission 16 — record exact commands/conditions.
- **User participation required:** **Yes** (run/approve the measurement and any
  later profile change).
- **Prohibited claims:** that 4B GPU is faster/acceptable from historical
  numbers alone; that `MEASURED_OFFLOAD` changed; that a repeat measurement
  itself changes the default; that optional measurement is required to keep the
  current 4B CPU baseline.

---

## Summary ledger (all PENDING)

| # | Item | Evidence required (summary) | Script/procedure | User participation | Status |
|---|---|---|---|---|---|
| 1 | Wake calibration | Six peak wake scores at 0.5 evidence only; run/config snapshot | `voice_calibrate.py` Part 1; calibration procedure | Yes | **PENDING** |
| 2 | Six wake trials | Hey Jarvis ×3, Jarvis ×2, own wording ×1, 5 s each; per-trial scores/flags | `voice_calibrate.py` Part 1 | Yes | **PENDING** |
| 3 | Four STT phrases | Four fixed phrases; aggregate results + private transcripts/WAVs off docs | `voice_calibrate.py` Part 2 | Yes | **PENDING** |
| 4 | Physical voice-turn baseline | Real voice turn/session numeric diagnostics timings (not calibration) | Calibration procedure + normal voice diagnostics | Yes | **PENDING** |
| 5 | Wake/STT acceptance (2.0-55/2.0-56) | Evidence + explicit user acceptance; defects open until then | Calibration procedure evidence rules; defect registry | Yes | **PENDING** |
| 6 | Barge-in contention | Interrupt/late-audio/lease numeric evidence | Voice audit/interlock acceptance; manual steps | Yes | **PENDING** |
| 7 | Playback quality | User listening assessment per quality dimension | Normal playback path; voice audit | Yes | **PENDING** |
| 8 | STT candidate comparison | Offline aggregate accuracy/latency per candidate on temp WAVs | Calibration procedure WAV/evidence rules | Yes (recording + approval) | **PENDING** |
| 9 | Optional 4B GPU repeat | Repeat measured metrics if profile reconsidered; offload unchanged | Mission 11 measurement protocol; P0 benchmark context | Yes | **PENDING (optional)** |

**Mission 16 did not execute any item above.** P0 is not closed; the voice loop
is still **YELLOW — NOT READY**; defects 2.0-55 and 2.0-56 are still **OPEN**.
