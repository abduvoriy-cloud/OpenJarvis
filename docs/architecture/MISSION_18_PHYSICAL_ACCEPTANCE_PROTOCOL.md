# Mission 18 — Physical Acceptance Protocol (Prepared, Not Executed)

- **Date:** 2026-12-18
- **Status:** **PREPARED — NOT EXECUTED. ALL PHYSICAL ITEMS PENDING.**
- **Owner:** User-operated on the user's real laptop audio hardware.
- **Boundary:** No threshold, capture setting, STT/TTS/wake model, audio
  device, routing, config or production state may be changed by these
  procedures. Mission 18 did not touch the microphone, speaker, wake listener,
  TTS/STT runtime or Ollama model state.

This protocol prepares staged physical procedures for later user execution. It
does not accept wake/STT/voice behavior, does not validate or change threshold
`0.5`, does not close defects 2.0-55/2.0-56, and does not close P0/GATE 0–5.
The voice loop remains **YELLOW — NOT READY**. Any numeric limits below are
either the existing product threshold used as observation context or are
explicitly unapproved proposals; no new acceptance threshold is approved.

## 1. Non-negotiable rules for the user-operated run

1. **User participation required for every item.** An agent, automated test or
   document edit cannot substitute for real hardware behavior or user
   acceptance.
2. **No configuration changes during the run.** Do not edit `config.toml`,
   thresholds, `silence_threshold`, `beam_size`, `hotwords`, `vad_filter`,
   models, voice, audio devices, power plan or GPU settings. Record the
   settings that are already in use.
3. **No production-data mutation.** Do not write test facts, documents or
   messages into production memory/history. Calibration WAVs and transcripts
   stay in a private temporary folder outside tracked docs.
4. **Privacy.** Never paste transcripts, audio, prompts, replies or private
   paths/files into tracked documentation, defects, telemetry or commits.
   Tracked evidence is limited to numeric values, enumerated outcomes,
   timestamps, counts, config snapshots and private offline references (for
   example "private WAV set held at `<private location>`").
5. **Stop audio users first.** For the calibration script, stop the wake
   listener, voice loop and any `jarvis serve` process first. The script
   refuses to run with exit code 2 if a listener/voice/server process is
   active. Mission 18 did not stop or start any service; if the user chooses to
   run this stage later, that service stop is user-performed.
6. **Offline model mode.** For the calibration script set
   `HF_HUB_OFFLINE=1` in the shell that runs it so the STT model cannot attempt
   a download. Do not download or install anything as part of this protocol.
7. **One stage at a time.** Record the Date, host, OS, audio device IDs/names,
   config snapshot, model IDs and stage outcome before moving to the next
   stage. Keep each stage's raw run output private; copy only numeric/enumerated
   fields to the evidence template.
8. **Failure handling.** If a stage fails (permission denied, device busy,
   script safety refusal, timeout, crash, wrong transcript, audible artifact),
   record the failure stage/error category and stop. Do not "fix" it by editing
   config, thresholds, models or devices in this protocol. Bring the evidence
   to the owner for a later decision.
9. **No acceptance by inference.** A successful calibration, a clean
   transcript or a good listening impression is evidence for a later owner
   decision, not acceptance by itself.

## 2. Stage 0 — Pre-run inventory and staging (user)

Record:

- Date/time, Windows version, CPU/RAM/GPU as observed, whether laptop is on AC
  or battery, and input/output device names selected in the OS and in
  OpenJarvis (device names may be recorded; no secrets).
- Config snapshot fields only: speech backend/model/language/device/
  compute_type/beam_size/hotwords/vad_filter/silence_threshold; TTS
  backend/voice/speed; engine default; model routing/override (expected none);
  whether any `JARVIS_NUM_GPU`/`JARVIS_OFFLOAD_PROFILE` environment override is
  set. Do not change them.
- Process check: whether wake listener/voice loop/`jarvis serve` are running
  (expected stopped for calibration); Ollama service status; whether any model
  is resident (`GET /api/ps` read-only if user wishes). Do not start/stop Ollama
  as part of measurement unless a later explicit instruction says so.
- Private test folder prepared outside the repository for WAVs/transcripts.
- Confirm microphone and speaker are connected and OS permissions are granted.
  Mission 18 assumed neither permission nor device availability.

**Evidence outcome:** configuration/device snapshot + preconditions met or
blocked (with reason). No acceptance claim.

## 3. Stage 1 — Wake score calibration (six trials; user-operated)

Reference:
`docs/architecture/OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md` Part 1 and
the existing calibration script at
`C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py` (script path is
host-specific scratch; do not modify it without a separate task).

Procedure (user executes):

1. Confirm wake listener/voice loop/server are stopped and `HF_HUB_OFFLINE=1`
   is set for the script's shell. The script's exit-code-2 safety refusal is
   not a measurement result.
2. Run Part 1 score-only calibration. Speak each prompted phrase in its 5 s
   window: `"Hey Jarvis"` x3, `"Jarvis"` x2, and the user's own wording x1.
3. Do not apply or change any product threshold in the script. The current
   product wake threshold `0.5` is used **only as an observation flag**
   (`score >= 0.5`); it is **not re-approved or changed** by this run.
4. Record whether the run was quiet/noisy as an enumerated label if desired.

Evidence to record (numeric/enumerated only):

| Trial | Prompt category (Hey Jarvis / Jarvis / own wording) | 5 s window observed? | Peak wake score | Score >= 0.5? (observation only) | Notes/outcome |
|---|---|---|---|---|---|
| 1–6 | as above | yes/no | numeric | yes/no | not run / missed / script error |

Also record: script exit status (must not be the exit-2 refusal), date/host/
config summary, private WAV references. **Do not paste transcripts/audio.**

Prohibited conclusions: that wake detection is accepted/calibrated, that 0.5
is validated or should change, that false-accept/false-reject rates are
acceptable from six trials, or that this stage closes P0/defects.

## 4. Stage 2 — Four-phrase English STT calibration (user-operated)

Reference: `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md` Part 2 and
`PHYSICAL_ACCEPTANCE_CHECKLIST.md` items 3–5 (checklist is historical pending
status).

Procedure (user executes):

1. Keep the same stopped-listener/offline prerequisites as Stage 1.
2. Use the existing guard microphone capture and configured STT path. Speak
   the four fixed phrases:
   - `"What is the capital of France?"`
   - `"And what is the capital of Germany?"`
   - `"Hey Jarvis, what is the capital of France?"`
   - `"Stop talking"`
3. Keep the temporary WAVs private. Do not edit the STT model/settings.

Evidence to record per phrase (no transcript text in tracked docs):

| Phrase # | Heard / not heard or aggregate word-match summary | Capture duration s | Peak RMS | Capture stop reason | STT ms | STT status | Private WAV reference |
|---|---|---|---|---|---|---|---|
| 1–4 | as above | numeric | numeric | enumerated | numeric | enumerated | private only |

Also record the config snapshot (backend/model/language/device/compute_type/
beam_size/hotwords/vad_filter/silence_threshold). A hear/no-hear summary or
word-match count is sufficient in tracked evidence; keep full transcripts
private.

Prohibited conclusions: that four phrases prove STT accuracy generally, that
partial success closes 2.0-55/2.0-56, or that the STT model/settings can be
changed without separate evidence and explicit approval.

## 5. Stage 3 — Normal physical voice-turn baseline (user-operated)

Reference: `PHYSICAL_ACCEPTANCE_CHECKLIST.md` item 4 and Mission 9a timing
definitions in `OPENJARVIS_P0_BENCHMARK_REPORT.md`.

This is a real voice turn through the **normal voice path** (configured wake or
push-to-talk path), not the calibration script. Run at least three consecutive
turns in quiet conditions; optionally repeat up to three turns in the user's
normal ambient condition (record the condition label). Do not change model,
routing, placement, threshold or config between turns.

For each turn, record from normal voice diagnostics (numeric/enumerated only):

| Field | Per turn |
|---|---|
| Date/time, turn/session ID present? | yes/no + private/local IDs |
| Input/output device labels | enumerated/name |
| Wake score (if wake path used) | numeric |
| Capture duration s / peak RMS / threshold / speech_detected / capture reason | numeric/enumerated |
| STT ms / STT status / STT audio duration s | numeric/enumerated |
| Prompt tokens (if present) | numeric |
| LLM TTFT ms / LLM status | numeric/enumerated |
| TTS first chunk ms / synth ms / playback ms / TTS/playback status | numeric/enumerated |
| Player start ms / first audible estimate ms / first_audio_ms | numeric |
| wake_to_confirm_ms / wake_to_capture_ms (if present) | numeric |
| total_ms / reply_ms | numeric |
| Outcome (completed / cancelled / error stage) | enumerated |

Rules:

- Keep raw transcripts/replies/audio private; do not paste them into tracked
  docs.
- If `first_audio_ms` is absent or `0`, record it as absent/zero plus the
  outcome; do not reinterpret it as instant audio.
- Report the exact count of turns captured and how many had each field; do not
  aggregate away missing fields.
- Do not mix these Mission 18+ runs with the pre-existing 45-event/18-turn
  diagnostics from 2026-12-17/18; label runs by timestamp and provenance.
- No latency target is approved; record observations for later owner decision.
  Any eventual target must be proposed separately and explicitly approved.

Prohibited conclusions: that a single run is a statistically valid baseline,
that latency targets are met, or that the loop is ready/YELLOW-to-GREEN.

## 6. Stage 4 — Physical barge-in and audio contention (user-operated)

Reference: `PHYSICAL_ACCEPTANCE_CHECKLIST.md` item 6; `JARVIS_VOICE_AUDIT.md`
historical findings.

Procedure (user executes; use a short harmless question so TTS produces a
reply; no device/config changes):

1. Start a normal voice turn that produces spoken output.
2. While TTS/playback is active, speak a short interruption (or use the
   configured stop/barge path if that is the intended interaction) once.
3. Observe whether playback stops, whether any late audio is heard after the
   stop/interruption, and whether the next capture works normally.
4. Optionally repeat once to see whether the outcome is reproducible.

Record: date/host/config; interrupted stage (TTS/playback/capture); user
observation (stopped promptly / delayed / did not stop / other); numeric late-
audio count heard (0, 1, ...); approximate time from interruption to stop if
observable; whether wake/capture recovered or a lease/device error appeared;
terminal/outcome stage from diagnostics; any error category. Keep audio/
transcripts private.

Prohibited conclusions: that barge-in/contention is fixed or accepted from
design, that late audio is impossible, or that one trial proves device-lease
behavior generally.

## 7. Stage 5 — User listening assessment of playback (user-operated)

Reference: `PHYSICAL_ACCEPTANCE_CHECKLIST.md` item 7.

After at least one complete normal voice reply, record an enumerated user
assessment on the actual output device: clarity, volume, dropouts, squeal/
distortion, start/stop behavior, full-reply completion; note any artifact and
whether it repeats. Record output device/volume/config snapshot and date. No
audio/transcript in tracked docs.

This is a subjective user observation only; it is not a claim that playback
quality is accepted or artifact-free. Earlier reports are historical and are
not a Mission 18 result.

## 8. Stage 6 — F4 audio reopen / explicit re-arm observation (user-operated, optional)

Reference: OD-29 / F4 policy (USER_APPROVED policy only; implementation NOT
AUTHORIZED); `tests/speech/test_recovery_mission7.py` presence inspected but
not executed.

This stage is a **prepared observation**, not an accepted recovery design. It
must not be run if it would disturb production or if the user prefers to defer.

Suggested user procedure (no installation/config edits):

1. During an active non-disarmed session (or the closest currently available
   state), simulate a harmless audio-device interruption using the OS's normal
   user-facing action (for example disconnect/reconnect a headset or disable/
   enable the input device in Windows sound settings) while watching the
   voice loop.
2. Observe whether the session reopens/re-arms, how many retries/notifications
   appear, and whether recovery fails into a disarmed state.
3. If disarmed, note the exact visible notification text category and whether
   the system stays disarmed until an explicit user action (no auto-rearm).
4. Re-enable the device to a known good state afterward.

Record: date/host/device, action performed, observed retry count/time (if
visible), whether playback/capture resumed, whether a disarm notification
appeared, whether re-arm required explicit user action, and any diagnostic
outcome fields. If the OS action is not safe/available, mark stage **not run**
without substituting a fabricated result.

Prohibited conclusions: that F4 timeout/retry values are frozen, that auto-
recovery is approved, or that a single observation is physical acceptance.

## 9. Stage 7 — Uzbek and multilingual STT evaluation (NOT VERIFIED; separate approval needed)

Current state: configured STT is English-only (`small.en`, language `en`). No
Uzbek dataset/results exist; **Uzbek support is NOT VERIFIED**.

If the user wants a future evaluation (without changing production config in
this protocol):

1. Prepare a private fixed set of short Uzbek voice commands/phrases with
   written reference transcripts; record speaker/condition/environment labels
   and consent; keep all WAVs/transcripts private.
2. Evaluate only offline/private copies against a candidate STT configuration
   in a separately approved mission; record per-candidate model/backend/
   language settings, phrase count, aggregate word-match/WER-style accuracy
   and latency, and failures.
3. Do not change the configured `en`/`small.en` model, hotwords, beam or VAD as
   part of this run. Any production language/model change requires separate
   evidence and explicit user approval.
4. Until such evidence exists, no claim of Uzbek support or accuracy is
   permitted.

## 10. Stage 8 — STT candidate offline comparison (user-operated + later analysis)

Reference: `PHYSICAL_ACCEPTANCE_CHECKLIST.md` item 8. Using the private WAVs
from Stage 2 or a separately recorded fixed phrase set, a later approved
session may compare STT candidates offline without changing production config.
Record candidate model/version/settings, phrase count, aggregate accuracy/
word-match and latency; keep private transcripts/WAVs out of tracked docs. Any
candidate change requires separate evidence and explicit user approval.

## 11. Stage 9 — Explicit user acceptance (user-owned decision)

Only after Stages 1–5 (and the user's chosen applicable items) have recorded
evidence may the user state whether wake/STT/voice behavior is acceptable.
The acceptance record must include date, host/device/config snapshot, evidence
references, exact behavior accepted, any remaining defect, and the user's
explicit words/decision (or decline). A decline leaves the item open/not
accepted. No agent may record user acceptance on the user's behalf.

Only a later explicitly authorized mission may update defect 2.0-55/2.0-56 or
any gate status after that user acceptance and evidence exist.

## 12. Evidence summary template (fill after a real user run)

```text
Run date/time:
Host/OS/CPU/RAM/GPU (as observed):
Audio input device:
Audio output device:
Config snapshot (snapshot only, no secrets):
  speech backend/model/language/device/compute_type/beam_size/
  hotwords/vad_filter/silence_threshold:
  TTS backend/voice/speed:
  engine/model/routing/offload overrides:
Processes before/after (listener/voice/server/Ollama):
  before:
  after:
Service/model state change by protocol? (must be no, except user-stopped
  listener/voice/server as a prerequisite and restored afterward):
Stage outcomes:
  Stage 1 wake (6 trials): scores = [...], >=0.5 count = ..., exit status =
  Stage 2 STT (4 phrases): heard count = ..., ms = [...], statuses = [...]
  Stage 3 normal turns (n): field coverage = ..., ranges/missing = ...,
    outcomes = [...]
  Stage 4 barge-in (n): late audio count = ..., stop observed = ...,
    lease/device outcome = ...
  Stage 5 playback listening (enumerated):
  Stage 6 F4 reopen (optional): attempted? outcome/retry/disarm/re-arm =
  Stage 7 Uzbek: not verified / dataset ref / results ref =
  Stage 8 offline STT candidates (if run): refs =
Physical acceptance claimed by user? yes/no/declined (explicit statement):
Defects still open: 2.0-55, 2.0-56 unless separately accepted
Private artifact locations (offline, not in repo):
Known limitations / anomalies:
```

## 13. What would count as evidence later (and what would not)

- Counts as evidence: numeric per-trial scores/timings, enumerated outcomes,
  config/device snapshot, timestamps, user's explicit acceptance/decline, and
  private artifact references that can be checked offline.
- Does not count: agent-run fake-audio tests as physical evidence, historical
  numbers relabeled as current, a clean single run presented as proof of
  general accuracy, calibration script output presented as normal voice-turn
  latency, any transcript/audio copied into tracked docs, or any acceptance
  inferred by an agent.

Prepared by Mission 18; not executed. Nothing in this protocol changes any
threshold, model, config, device, service or production state.
