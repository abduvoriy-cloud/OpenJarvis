# OJ-P32-M06 — Lazy speech backend loading + VAD retry-gate synthetic corpus (isolated)

- **Date:** 2026-12-29
- **Verdict:** **PASS** (isolated fresh-interpreter probes and synthetic audio corpus; live mic/TTS session NOT VERIFIED)
- **Scope:** uncommitted changes on HEAD `ac90c996`, branch `main`. Fresh subprocess import measurements, in-memory synthetic WAVs, read-only live config hash. No live services, network listeners, microphone, or config/credential edits.

## 1. What changed

**Lazy speech backend registration**
- `src/openjarvis/speech/__init__.py`: previously imported all 3 STT and 5 TTS backend modules at package import (so importing any `openjarvis.speech.*` module pulled `httpx`, and the STT module pulled `faster_whisper`/`ctranslate2`/`numpy`). Now it exposes `ensure_stt_backend(key)` / `ensure_tts_backend(key)` and imports only the requested backend module via `importlib.import_module` (idempotent, optional-dependency `ImportError` still logged at debug).
- `src/openjarvis/speech/_discovery.py`: `_create_backend()` and `get_local_speech_backend()` call `ensure_stt_backend(key)` per key instead of `import openjarvis.speech` for eager registration.
- `src/openjarvis/speech/_tts_discovery.py`: removed the top-level `elevenlabs_tts` import (which pulled `httpx`) by keeping the default voice ID as a literal (parity test added); `get_tts_backend()` calls `ensure_tts_backend(key)` for each candidate key it actually tries.
- `src/openjarvis/tools/text_to_speech.py`: tool calls `ensure_tts_backend(backend_key)` only for the resolved backend before checking `TTSRegistry`.
- `src/openjarvis/speech/faster_whisper.py`: `faster_whisper` and `ctranslate2` runtime imports are deferred to first model load through `_get_whisper_model()` / `_get_ctranslate2()`; the module attributes remain patchable for tests/mocks. The VAD retry gate constants/arithmetic were **not** changed.

**Tests**
- New `tests/speech/test_lazy_backend_loading.py` (fresh subprocess probes): package import loads no heavy modules/backends and leaves built-in registries empty; TTS discovery import pulls no httpx/elevenlabs; `ensure_tts_backend("piper")` loads only piper_tts; `ensure_stt_backend("faster-whisper")` loads only the module with no `faster_whisper`/`numpy`/`httpx`; unknown key is a no-op; discovery/tool call `ensure_*` on demand; ElevenLabs default voice parity.
- `tests/speech/test_faster_whisper_retry_gate.py`: added 10-profile threshold corpus (silence/noise/boundary/spike/sustained), too-short audio, empty probs, `None` decoded audio.
- `tests/speech/test_wake_word.py`: import-purity probe asserts the package import itself loads no backend/heavy module, then `_wake_word` adds only allowed stdlib/shared modules.
- `tests/speech/test_tts_backends.py`: four backend registration tests made registry-clear safe (register only if absent) since backend modules are no longer pre-imported at collection.

## 2. Cold-start import measurement (`m6_probe.py`)

Median of 3 fresh Python subprocess runs (perf_counter around imports, ms):

| Scenario | Median ms | Runs ms | Heavy modules loaded | Backend modules loaded |
|---|---:|---|---|---|
| Eager emulation: import all 8 backend modules | 2255.4 | 2710.33 / 1756.37 / 2255.4 | httpx, openai | all 8 |
| `import openjarvis.speech` | 99.71 | 114.18 / 94.44 / 99.71 | none | none |
| `import openjarvis.speech._tts_discovery` | 97.44 | 103.68 / 92.9 / 97.44 | none | none |
| `import openjarvis.speech._discovery` | 109.12 | 124.4 / 109.12 / 100.58 | none | none |
| `ensure_tts_backend("piper")` | 181.78 | 181.78 / 217.6 / 166.46 | none | piper_tts only |
| `ensure_stt_backend("faster-whisper")` | 143.56 | 145.93 / 143.56 / 129.0 | none | faster_whisper module only |

The eager emulation imports all 8 backend modules on the **current** code; because faster_whisper runtime imports are now deferred, it understates the pre-fix eager cost (which also loaded the faster_whisper/ctranslate2/numpy/PIL stack).

## 3. VAD retry-gate synthetic corpus (`m6_probe.py`)

Thresholds unchanged: probability floor **0.25**, active fraction **>= 0.15**. Real local model: faster-whisper 1.2.1 bundled Silero VAD v6 ONNX (local asset, no network).

- **28/28 corpus cases passed**: 21 non-speech cases rejected (silence 1s/3s, 440 Hz tones 1s/3s, impulse click, 12 white-noise cases across amplitude 0.02/0.1/0.3 and duration 0.5/1/2/4s) and 7 speech cases accepted (Piper-generated Uzbek speech original, padded with 0.2/0.5/1/2 s silence, noise-added 0.01/0.05/0.15, and 0.5/1/2 s lead slices). Speech max probability 0.967–0.995; noise/tone/silence max probability <= 0.332 with active fraction <= 0.016.
- **Undecodable audio** returns `None` (historical retry kept).
- **Boundary profiles 8/8 passed** with a deterministic fake VAD (restored afterward): 0.24 all below floor -> False; 0.25 all -> True; 3/20 active (exactly 15%) -> True; 2/20 -> False; brief spike -> False; 14/100 -> False; 15/100 -> True; sustained 0.4 -> True.
- **Probe verdict:** PASS, 22/22 checks true, no errors; live config unchanged before/after (3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`).

## 4. Regression tests

`pytest tests/speech tests/tools/test_text_to_speech.py tests/tools/test_audio_tool.py tests/cli/test_wake_cmd.py tests/cli/test_chat_cmd.py tests/server/test_speech_routes.py tests/server/test_live_status_routes.py -q` -> **1608 passed, 1 skipped, 3 warnings in 90.67 s** (`m6_regression_tests.txt`).

## 5. Guard checks

- Live config unchanged; no live EXE/wake/Ollama/Gmail/iPhone/backup session; no live credentials/keys read or edited; no network listener bound.
- No staging/commit/push/reset/clean; dirty/untracked work preserved.

## 6. Honest limits

- Import timings are isolated fresh-interpreter measurements, not a live voice-session cold start; real-mic/TTS live latency remains **NOT VERIFIED**.
- Cloud TTS backend modules still import httpx when that specific backend is requested; only unrequested backends are avoided.
- VAD corpus uses synthetic noise/silence/tone/click plus Piper-generated synthetic speech; real microphone noise, accents, and languages were not recorded or tested.
- The active-fraction gate is conservative for clips that are mostly silence or very brief speech; very short speech onsets may skip the un-VAD retry to avoid 85–112 s decode spins (unit boundary tests pin the exact thresholds).
