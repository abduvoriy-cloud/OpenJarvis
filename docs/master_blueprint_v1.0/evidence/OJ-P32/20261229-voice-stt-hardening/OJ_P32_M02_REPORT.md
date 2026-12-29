# OJ-P32-M02 — Language-aware TTS fallback + VAD-empty STT retry cost guard

- **Date:** 2026-12-29
- **Verdict:** **PASS** (isolated config/audio probes; real microphone NOT VERIFIED)
- **Scope:** uncommitted changes on HEAD `ac90c996`, branch `main`. Live config, EXE, credentials and wake/Ollama services untouched.

## 1. Language-aware TTS backend resolution

**Problem:** live config sets `speech.tts_backend = "kokoro"`, `voice_id = "bm_george"` (English) with `language = "uz"`. Kokoro has no Uzbek/Russian G2P pipeline, while the local Piper Uzbek voice `uz_UZ-cv30fd02-medium` is installed.

**Change:** `src/openjarvis/speech/_tts_discovery.py`
- Added `KOKORO_LANGUAGES` (`en, zh, ja, fr, it, pt, hi, es`) and `_normalize_language` (`uz_UZ` -> `uz`).
- `voice_preferences(config)` now switches to `("piper", <installed matching voice>, speed)` when the configured backend is Kokoro/auto, `speech.language` is outside Kokoro support, the Piper package is importable, and a voice whose ID starts with `<lang>_` / `<lang>-` is installed. Explicit `piper`, OpenAI, Cartesia and ElevenLabs settings are preserved.
- Tolerates `voice_speed = None` (defaults to 1.0) without rewriting an explicit `0.0`.
- All consumers (`announce`, `_voice_chat`, `api_routes`, `hud_routes`, `_assistant_loop`) already resolve through `voice_preferences`, so warm-up and synthesis both follow the matched voice.
- New tests in `tests/speech/test_tts_language.py` (17 tests): Uzbek/Russian fallback, region tags, supported languages stay on Kokoro, missing voice/package, explicit Piper/cloud preserved, announce integration, speed handling.

**Isolated probe** (`p2_probe.py`, temp `OPENJARVIS_HOME`, config copied values kokoro/bm_george/uz, `OPENJARVIS_PIPER_DIR` read-only live voices):
- resolved `('piper', 'uz_UZ-cv30fd02-medium', 1.0)`, discovery 3.5 ms;
- cold synthesis 5,142.8 ms, 171,564 B WAV, 22,050 Hz, voice `uz_UZ-cv30fd02-medium` (`tts_fallback_uz.wav`).
- Reading the live config with `voice_preferences` (no write) resolves the same Piper fallback.

## 2. STT VAD-empty retry cost guard

**Root cause found:** `FasterWhisperBackend._transcribe_serialized` retried every VAD-empty transcript without VAD. On a 1 s 220 Hz test tone the VAD-filtered pass returned empty in **2.07 s**, but the un-VAD pass took **106.75 s** (112.54 s total) spinning through Whisper's temperature fallbacks and still returning zero segments.

**Change:** `src/openjarvis/speech/faster_whisper.py`
- Added `_speech_activity_evidence(audio, fmt)`: decodes with `faster_whisper.audio.decode_audio`, runs the bundled Silero VAD model, and returns `False` unless max speech probability ≥ 0.25 and ≥ 15% of 512-sample windows are active. Undecodable/unsupported audio returns `None`, preserving the historical retry for mocks/other containers.
- The retry is skipped when evidence is `False` (logged at INFO).
- When the retry does run, it passes a duration-bound `max_new_tokens` (clamp 32–256, default 64) to prevent runaway decoding; older faster-whisper versions without the kwarg are detected via `_accepts_kwarg`.
- New tests in `tests/speech/test_faster_whisper_retry_gate.py` (8 tests) cover skip, retry + token budget, undecodable fallback, VAD evidence thresholds.

**Probe results** (`stt_retry_ablation.json`, `p2_probe.json`):
- 1 s test tone: transcribe **1,642.1 ms**, empty text (was 84,853.5 ms in OJ-P31).
- Piper Uzbek speech WAV (`stt_input_piper_uz.wav`, 3.99 s): **6,927.1 ms**, 56 chars decoded — speech path still works.
- Raw ablation: VAD pass 2,072 ms; plain un-VAD pass 106,746 ms; full pre-fix 112,539 ms.

## 3. Tests

`pytest tests/speech/test_tts_language.py tests/speech/test_voice_selection.py tests/speech/test_announce.py tests/speech/test_faster_whisper.py tests/speech/test_faster_whisper_retry_gate.py tests/server/test_speech_routes.py tests/server/test_live_status_routes.py tests/server/test_hud_routes.py -q`
→ **139 passed, 3 warnings in 35.26 s** (`p2_tests.txt`).

## 4. Guard checks

- Live `C:\Users\i7\.openjarvis\config.toml`: 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` (unchanged).
- Live EXE not replaced; live wake/Ollama untouched; no live microphone/wake session started; isolated temp files only.
- No staging/commit/push/reset/clean.

## 5. Remaining / honest limits

- Live config still names Kokoro/bm_george; the runtime fallback now handles it, but the owner may explicitly set `tts_backend = "piper"`, `voice_id = "uz_UZ-cv30fd02-medium"` when convenient (not edited here).
- TTS cold-start heavy imports remain (Piper model load ~5 s; Kokoro path was ~17–55 s); not eliminated.
- Real-microphone wake/barge-in and live latency remain **NOT VERIFIED**; thresholds are heuristic and tested on tone vs synthetic speech, not a live noise corpus.
- Wider voice suite (`tests/speech -q`, 1381+ tests) not re-run in full for this milestone; focused 139 passed.
