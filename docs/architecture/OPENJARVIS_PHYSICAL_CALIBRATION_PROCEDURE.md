# OpenJarvis physical voice calibration procedure (Mission 9a)

Reproducible procedure for the P0-4 calibration run using the existing
`voice_calibrate.py` script. This document describes **how to measure**; it
does not change any threshold, capture setting, STT/TTS model or audio device
configuration, and it does not claim a physical acceptance result.

## What the procedure produces

| Output | Meaning |
|---|---|
| Peak wake score for six attempts | Evidence for the wake-word detector under the user's real microphone and voice (product threshold 0.5) |
| Frame and input-gap counts per attempt | Detector stability signal (dropped/overlapping frames) |
| Transcript + timing for four phrases | Evidence for STT accuracy, capture duration and STT latency on the real microphone |
| Timestamped measurement marks on the console | Capture duration, peak RMS, capture stop reason, audio duration and STT milliseconds |
| WAV copies in a temporary folder | Optional offline re-comparison with other STT settings; temporary test data only |

## Script location and behaviour (read-only inspection)

- Script: `C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py`
  (scratch location, not part of the repository).
- Temporary recordings: `C:\Users\i7\AppData\Local\Temp\opencode\voice_calib\`
  (delete the folder after the run).
- Part 1 — wake scores: `WakeListener` + `OpenWakeWordDetector(threshold=1.0)`
  (score-only; the product threshold of 0.5 is **not** applied in the script,
  it only prints `OK`/`miss` against 0.5). Six prompts: "Hey Jarvis" ×3,
  "Jarvis" ×2, and one attempt with the user's own wording. Each attempt
  listens for 5 seconds.
- Part 2 — STT: `GuardedMicrophoneCapture` (configured `silence_threshold`,
  `max_seconds=20`) + `VoicePipelineStt` using the configured speech backend
  and model. Four phrases: "What is the capital of France?", "And what is the
  capital of Germany?", "Hey Jarvis, what is the capital of France?",
  "Stop talking". The script prints `HEARD: <transcript>` for each.
- Safety guard: the script refuses to run (exit code 2) if
  `<home>\.openjarvis\run\wake-session.json` shows an active wake session. It
  never edits configuration and never downloads a model (`HF_HUB_OFFLINE=1` is
  set by the script itself).

## Before the run

1. Stop any active wake session or voice CLI (`jarvis wake stop` in a terminal,
   wait ~2 s). Do not leave `jarvis serve` holding the microphone.
2. Close other applications that may use the microphone.
3. Use a quiet room; sit a normal distance from the microphone (roughly
   0.5–1 m) and speak at normal conversational volume.
4. Confirm the script exists (PowerShell, repo root):

```powershell
Test-Path C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py
```

## Run

From the repository root:

```powershell
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py
```

The script runs sequentially and is interactive:

- Part 1 — six attempts. Press Enter when prompted, then say the displayed
  wake phrase once within the 5-second listening window. Wait for the printed
  `peak score` line before continuing.
- Part 2 — four phrases. Press Enter, wait for `CAPTURING (speak now)`,
  speak the phrase once, then stop and stay quiet so the capture's silence
  gate can end the recording (hard limit 20 s). Wait for the printed
  duration/audio/stt line and the `HEARD:` line before continuing.

Do not change any setting during the run. If a capture hangs or the wrong
audio device is selected, stop and record the error instead of retrying with
edited thresholds.

## What to keep from the run

- The full console output, especially every `peak score ... [OK|miss]` line
  and every `HEARD: ...` line, plus the printed `settings:` line
  (backend/model/language/beam/hotwords/vad/silence threshold).
- Note the approximate room noise and microphone name if known.
- The WAV files in `C:\Users\i7\AppData\Local\Temp\opencode\voice_calib` are
  temporary; keep them until the offline comparison is agreed, then delete the
  folder.

## Evidence rules after the run

- Scores are evidence for a future threshold decision only; **no threshold,
  STT model, capture rule or audio setting is changed** without calibration
  evidence and explicit user approval.
- Transcripts and WAVs are private test data: do not paste them into tracked
  repository documents or telemetry. Report pass/fail counts and timings in
  the acceptance record; keep any quoted words in the private conversation
  only.
- A calibration run alone does not close the physical acceptance gate. The
  voice loop remains **YELLOW — NOT READY** until the full physical acceptance
  checks (wake repeatability, transcript accuracy, audible reply quality,
  re-wake, startup, long-run) are completed and recorded.
- The new Mission 9a fields (`wake_to_confirm_ms`, `wake_to_capture_ms`,
  `capture_speech_onset_s`, `capture_speech_end_s`, `capture_trailing_silence_s`,
  `prompt_tokens`, `llm_ttft_ms`, `tts_first_chunk_ms`, `player_start_ms`,
  `first_audible_est_ms`) are written by the normal voice turn diagnostics;
  they are not printed by this script. A separate real voice turn/session is
  needed to populate the physical latency baseline.
