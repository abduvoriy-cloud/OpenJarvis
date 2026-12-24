# JARVIS Performance & Architecture Audit (Mission 8)

**Date:** 2026-12-18
**Status:** audit and design only. No source, configuration, wake threshold,
capture setting, model choice or Mission 6 offload value was changed. No model
was downloaded. Every number below is either already recorded telemetry or a
read-only measurement executed on this machine during the audit; estimates are
labelled as estimates.

This document answers four questions:

1. Where does the time go in the current local voice assistant?
2. What would a FAST BRAIN / DEEP BRAIN split buy, given the models already
   installed, and how much does the existing routing machinery already provide?
3. Which responsiveness techniques are already present, which are compatible
   with the current architecture, and which need new components?
4. What modular target architecture should Missions 9+ build toward without
   breaking the existing Mission 3-7 guarantees?

---

## 1. Evidence classes and sources

Every claim in this document is tagged with one of these:

| Tag | Meaning |
|---|---|
| **M-physical** | Measured on the real microphone/speaker path, from `~/.openjarvis/run/voice-diagnostics.jsonl`. Primary sample: session `336275e9` (2026-12-18, 10 completed turns, 3 wakes, 2 empty transcriptions). A second, earlier session contributes 2 completed turns to the "all turns" count. |
| **M-real** | Measured with the real local engine/STT/TTS model but no audio hardware (Mission 6 e2e probe, real startup probe). |
| **M-today** | Read-only measurement executed during this audit on this machine (no files or config written). |
| **P-doc** | Published Phase 12/13/14 measurement already in `docs/architecture/` and the JARVIS docs. |
| **E** | Estimate or proposal, derived from the measured numbers. Not observed. |
| **U** | Not measured; listed as a gap so it is not mistaken for data. |

Sources used, in the order the brief asked for:

- `~/.openjarvis/run/voice-diagnostics.jsonl` (45 records, 18 `turn` events, 12
  with `llm_status=completed`; 6 `wake` events; warm-up records).
- `~/.openjarvis/telemetry.db` (367 inference rows, 2026-11-28 to 2026-12-15;
  `qwen3.5:2b` n=358, `qwen3.5:9b` n=6, `qwen3.5:4b` n=3). Note: these predate
  the Mission 6 CPU-only 4B change and mix GPU configurations; they are shown
  as context, not as the current speed.
- `~/.openjarvis/traces.db` (111 traces, 764 steps; 125 `tool_call` steps).
- `docs/architecture/three-model-benchmark.md` (Phase 12),
  `gpu-offload-optimization.md` (Phase 13 + Mission 6 addendum),
  `production-routing.md` (Phase 14), `speech.md`.
- `JARVIS_VOICE_AUDIT.md` sections 9-10 (Mission 6-7).
- Source: `speech/_assistant_loop.py`, `speech/_voice_session.py`,
  `speech/_voice_pipeline.py`, `speech/_sentence_chunks.py`,
  `speech/_openwakeword.py`, `speech/_wake_listener.py`, `speech/_barge_in.py`,
  `speech/_voice_telemetry.py`, `engine/offload.py`, `engine/ollama.py`,
  `learning/routing/tiered_policy.py`, `memory/request_context.py`.
- Live host state: `ollama list`, `ollama ps`, Windows hardware query, loaded
  config, installed HuggingFace model caches.

---

## 2. System snapshot

### 2.1 Hardware (queried live)

| Item | Value |
|---|---|
| CPU | 12th Gen Intel Core i5-12450H, 8 physical / 12 logical cores, 2000 MHz base |
| RAM | 15.7 GB |
| GPU | NVIDIA GeForce RTX 2050, 4096 MiB (plus Intel UHD iGPU driving the desktop) |
| Ollama | local server, `qwen3.5:4b` currently resident with `100% CPU`, context 16384 |
| Ollama models installed | `qwen3.5:2b` (2.7 GB, Q8_0), `qwen3.5:4b` (3.3 GB, Q4_K_M), `qwen3.5:9b` (6.6 GB, Q4_K_M) |
| Speech models installed | openWakeWord `hey_jarvis_v0.1` + feature models; faster-whisper `small.en` (also `base` cached); Kokoro-82M (`bm_george`) |

### 2.2 Active configuration (read live; unchanged)

| Area | Current value |
|---|---|
| STT | faster-whisper `small.en`, en, `cpu`, int8, `beam_size=5`, `vad_filter=true`, `hotwords="Jarvis"` |
| TTS | kokoro, `bm_george`, speed 1.0 |
| Capture | `silence_threshold=500`, ceiling 20 s, 15 s startup timeout, 0.4 s cooldown, 0.35 s half-duplex tail |
| Wake | `openwakeword-hey-jarvis`, threshold 0.4 (accepts both "Jarvis" and "Hey Jarvis"), sustained 2×0.3 low-score acceptance, 16-frame silence priming after reset, 80 ms frame step |
| LLM (voice) | Ollama **`qwen3.5:4b` on CPU** (`MEASURED_OFFLOAD["qwen3.5:4b"]=0`, Mission 6) |
| Offload profile | 2B→25 layers, 4B→0 (CPU), 9B→20 layers; env overrides preserved |
| Routing | `learning.routing.policy = "tiered"` in user config |
| Memory | `[memory] enabled=true backend="local"`; `[agent] context_from_memory=true` |
| Sampling | engine default `think=false`, `num_ctx=16384`, keep-alive 30 m |

### 2.3 What the voice path actually uses today (source audit)

| Capability | Voice path (`jarvis wake assist`) | Evidence |
|---|---|---|
| Model choice | One model picked once at startup by `_select_model`: configured default or the first `engine.list_models()` entry; the live Ollama process holds `qwen3.5:4b` | M-today + source |
| Tiered router / 2B fast lane | **Not used.** `LocalResponder` calls `engine.generate`/`engine.stream` directly with `self._model` | source |
| Conversation history | `history_turns=6` (up to 12 messages) held in memory by `LocalResponder`; feedback-workflow context is not included | source |
| Streaming LLM | Present: `iter_tokens` → `SentenceStream` → `stream_into`; `think=false`, `max_tokens=512`, `temperature=0.3` | source |
| Sentence-level TTS | Present: `SentenceStream` + `EARLY_CHUNK_CHARS=30`, `EARLY_FALLBACK_CHARS=90`, `MIN_CHUNK_CHARS=24`, `MAX_CHUNK_CHARS=220` | source |
| Overlapped synthesis/playback | Present: `VoicePipelineTts.speak_chunks` keeps one chunk of lookahead on a 1-worker render pool | source |
| Memory retrieval | **Not used.** `LocalResponder` has no memory call; `context_from_memory` applies to `ask`/`chat`/executor, not the voice loop | source |
| Action/tool loop | **Not used.** Only the deterministic reminder intent (`_try_action` → `ReminderCreateTool`) bypasses the model | source |
| Reply budget | 480 spoken characters (`DEFAULT_SPOKEN_BUDGET`) | source |
| Barge-in | Present: `BargeInMonitor` runs for the whole streamed reply (`reply_window()`) with the same STT backend; stale-generation results are discarded and echo is matched against the capture-end spoken snapshot; stop returns to ARMED | source |
| Warm-up at start | Present: background thread warms TTS, STT, then the local engine (1 token) | source |

---

## 3. Full performance audit — current measured latency

### 3.1 Per-turn decomposition (real microphone session `336275e9`, n=10 completed turns)

| Metric | Median | Min | Max | Source |
|---|---:|---:|---:|---|
| Capture duration (`capture_duration_s`) | **11.36 s** | 3.90 s | 19.97 s | M-physical |
| STT (`stt_ms`) | **2.36 s** | 1.61 s | 13.84 s | M-physical |
| Audio handed to STT (`stt_audio_duration_s`) | 9.95 s | 2.62 s | 19.71 s | M-physical |
| STT real-time factor (infer / audio) | **0.45** | 0.10 | 1.29 | M-physical (derived) |
| LLM request → first chunk handed to speaker (`first_audio_ms`) | **3.92 s** | 1.75 s | 17.20 s | M-physical |
| Reply stage total (`reply_ms`, generation + synth + playback) | **21.11 s** | 6.16 s | 26.47 s | M-physical |
| TTS synthesis total (`synth_ms`, all chunks) | 4.00 s | 1.11 s | 6.39 s | M-physical |
| TTS stage total (`tts_ms`, synth + playback per chunk) | 13.69 s | 4.36 s | 24.34 s | M-physical |
| Playback (`playback_ms`) | **9.55 s** | 3.25 s | 16.56 s | M-physical |
| Turn total (`total_ms`) | **36.73 s** | 14.39 s | 53.09 s | M-physical |

Median share of the median turn total: capture **31%**, STT **6%**, reply **57%**
(the three describe ~95% of `total_ms`; the rest is loop overhead/cooldown).
All 12 completed turns in the log give similar medians (capture 9.57 s, STT
2.25 s, first chunk 3.92 s, reply 20.01 s, total 33.34 s).

**Important timing caveat:** `first_audio_ms` is recorded *when the first
generated sentence chunk is handed to the TTS stage*, before that chunk is
synthesized or played. The first audible sound is therefore later by the
first chunk's synthesis time plus player start. The Mission 6 e2e probe
measures the audible path including synthesis (see 3.2). Per-turn
first-chunk synthesis is not separately recorded (`synth_ms` sums all chunks).

### 3.2 Component measurements

#### Wake detection

| Metric | Value | Source |
|---|---|---:|
| Frame step / step size | 80 ms (1280 samples, 16 kHz mono int16, 2560 bytes) | source |
| Per-frame scoring cost (wake detector, loaded model) | median **1.72 ms**, p90 2.15 ms, max 2.45 ms (n=50) | M-today |
| Scoring cost as share of the 80 ms frame budget | 2.1% | M-today (derived) |
| Detector cold load (includes model construction) | **17.9 s** | M-today |
| Wake scores recorded in diagnostics | 0.552, 0.629, 0.670, 0.785, 0.877, 0.965 | M-physical |
| End-to-end "spoken word → confirmed wake" latency | **U** — not instrumented | gap |

Scoring is cheap relative to the frame step; latency is dominated by the
80 ms quantisation and openWakeWord's internal rolling buffer/feature window
(up to 10 s of raw audio retained per the listener's reset-boundary comment),
not by CPU cost per frame. A real "wake word finished → detector fires"
measurement needs the detector's confidence timeline from the calibration
script. The 17.9 s cold load is a startup delay before listening can begin,
not per-frame latency (it includes in-process ONNX/package import; the
`jarvis wake assist` startup path loads this once).

#### Audio capture

- Capture ends on an RMS energy gate (`silence_threshold=500` in raw int16
  RMS; adaptive effective threshold floored at 60), with 0.25 s preroll and
  0.3 s tail kept for STT. It is an energy gate, not a model VAD.
- The 11.36 s median includes the user's think/speak time and the trailing
  silence window. Diagnostics record only the total; the split into
  "mic open → speech onset" vs "last speech → stop" is **U**. (The existing
  `stt_trim_duration_s` = capture minus STT audio does expose leading+trailing
  silence that was trimmed, but not how much was the wait-to-speak vs the
  trailing stop rule.)
- 3 of 10 turns hit 18.7–20 s, i.e. near the 20 s ceiling.

#### STT (faster-whisper small.en, CPU, int8, beam 5, vad_filter, hotwords)

- Median 2.36 s for 9.95 s of audio; range 1.61–13.84 s. RTF spans
  0.10–1.29, so it is roughly real-time on this CPU and does not keep up with
  the audio on every turn (the 13.84 s case was 17.3 s of audio).
- STT runs strictly after capture closes. The keyboard user waits capture +
  STT serially.
- `base` is also cached locally (code comment records measured RTF
  1.10 → 0.49 on 3 s audio when switching; the comment is about faster-whisper
  tuning), but `small.en` was chosen for accented-speech accuracy. No change
  is proposed without headings being measured against the calibration run.
- Per-turn STT failure/empty cases are already separated (`empty_reason =
  capture | stt`) from Mission 3/7.

#### LLM (Ollama, local only)

Voice currently runs `qwen3.5:4b` with the Mission 6 CPU-only profile. Measured
numbers available:

| Model / setting | Decode tok/s | Where measured | Source |
|---|---:|---|---|
| `qwen3.5:2b` auto (15/25 layers) | 26.27–26.49 | Phase 12/13 GPU, hot state | P-doc |
| `qwen3.5:2b` `num_gpu=25` | **46.38** (range 46.37–46.44) | Phase 13, 4 cold starts | P-doc |
| `qwen3.5:4b` auto (12/33) | 11.56 (8.93–14.04) | Phase 13 GPU | P-doc |
| `qwen3.5:4b` Phase 12 GPU | 13.15 median | Phase 12 | P-doc |
| `qwen3.5:4b` `num_gpu=33` | 33.45 (33.44–33.48) | Phase 13, before the throttled re-test | P-doc |
| `qwen3.5:4b` `num_gpu=33` re-test | 3.4–3.9 | Mission 6, throttled GPU (`SW Power Cap`, 25 W limit, 810 MHz memory cap) | P-doc + Mission 6 |
| `qwen3.5:4b` `num_gpu=0` (CPU) | **10.7** | Mission 6, same day as the physical run | P-doc |
| `qwen3.5:9b` auto (3/33) | 6.25–6.42 | Phase 12/13 | P-doc |
| `qwen3.5:9b` `num_gpu=20` | **10.36** (range 10.05–10.62) | Phase 13 | P-doc |
| `qwen3.5:2b` CPU-only | **12.20** | Mission 9a, 2026-12-18 session (warm, single sample) | P-doc |
| `qwen3.5:2b` `num_gpu=25`, current state | **37.20** | Mission 9a, 2026-12-18 session | P-doc |
| `qwen3.5:4b` `num_gpu=0` (CPU), current state | **8.94** | Mission 9a, 2026-12-18 session | P-doc |
| `qwen3.5:4b` `num_gpu=33`, current state | **33.80** | Mission 9a, 2026-12-18 session — GPU state differed from Mission 6; profile unchanged (`0`) pending re-measurement + approval | P-doc |
| `qwen3.5:9b` CPU-only | **5.26** | Mission 9a, 2026-12-18 session | P-doc |
| `qwen3.5:9b` `num_gpu=20`, current state | **9.77** | Mission 9a, 2026-12-18 session | P-doc |
| `qwen3.5:2b` in older telemetry.db | 16.1 tok/s median (n=358) | 2026-11-28 → 12-15, mixed GPU configs, long prompts | context only |
| `qwen3.5:4b` in telemetry.db | 19.5 tok/s median (n=3) | 2026-12-13, pre-CPU profile | context only |
| `qwen3.5:9b` in telemetry.db | 9.4 tok/s median (n=6) | 2026-12-13 | context only |

TTFT and first-audio evidence for the voice path:

- Mission 6 e2e probe (real Ollama 4B CPU + real Kokoro, scripted player):
  Q1 "capital of France" first audio **4.78 s** (prefill 2.36 s, decode 0.62 s,
  synth 1.27 s); Q2 follow-up first audio **2.13 s** (prefill 0.57 s, decode
  0.51 s, synth 1.14 s). Replies were correct. (M-real)
- Phase 13 cold TTFT with GPU offload (for scale): 2B 4.56 s, 4B 5.32 s,
  9B 14.02 s including cold load. (P-doc)
- Physical `first_audio_ms` median 3.92 s, max **17.20 s** (turn 12 of the
  last session), also 12.72 s (turn 4), 8.27 s (turn 9), 7.78 s (turn 8).
  (M-physical)
- Runtime layout: prompt = system prompt (~180 words) + up to 6 history turns
  (12 messages) + user text; `max_tokens=512`, `think=false`, `num_ctx=16384`.
  The outliers appear late in a long conversation. This is consistent with
  CPU prefill cost growing with history (no prompt-token field is in the
  diagnostics, so token-level attribution is **U**; see 4 and 9.8).
- Cold/warm load: one recorded LLM warm-up was 3.52–3.66 s against a warm
  server, and one recorded **84.2 s** outlier on a cold load
  (session `4b3eded0`); `_warm_local_engine` docstring cites ~11.8 s for a
  cold 4B. Keep-alive is 30 m for the preferred model, 5 m for a swapped-in
  model.

#### TTS (Kokoro, `bm_george`, CPU)

| Metric | Value | Source |
|---|---|---:|
| Synthesis cost constant | ~19 ms/char | P-doc (code constant comment) |
| TTS stage warm-up | 3.03–3.80 s (3 sessions) | M-physical |
| Whole-reply synthesis (`synth_ms`) | median 4.00 s (1.11–6.39 s) | M-physical |
| First-chunk synthesis (in probe) | 1.14–1.27 s | M-real |
| Lookahead overlap | 1 chunk of lookahead; a measured 3-chunk reply took 19.94 s sequential (5.45 s synth + 14.30 s playback) and becomes playback-bound when overlapped (~5 s saved) | P-doc (code docstring measurement) |
| Max spoken reply | 480 chars ≈ ~9 s synthesis worst case | source + P-doc |

The first sentence is the only chunk on the critical path for time-to-first-
sound; synthesis of later chunks runs while the previous one plays.

#### Audio playback

- `playback_ms` median 9.55 s (3.25–16.56 s) is the duration of the spoken
  answer, not a startup cost. Playback is the longest single phase of a reply,
  and it is inherently bounded by how much text is spoken (~480 char budget).
- Player start latency (audio open → first sample) is **U** in diagnostics.
- Barge-in monitor runs during the window and shares the STT backend + CPU;
  its interference with synthesis/playback timing is **U**.

#### Memory retrieval

Measured today with the same provider `ask` uses
(`RequestMemoryProvider.from_config(cfg, mem)`), read-only:

| Query class | Latency median (n=15) | Result |
|---|---:|---|
| `provider.retrieve(query)` against local SQLite (`memory.db`, 0 documents, 58 facts in `memory_facts.jsonl`) | **0.6 ms** (range 0.5–1.2 ms) | 2 of 5 queries returned a context message |
| SQLite backend construction | 48.2 ms | one-off per process |

This is effectively free on the current data size. It is **not wired into the
voice path at all** (see 2.3), so it contributes zero milliseconds to voice
turns today — that is an architecture gap, not a performance win already
banked.

#### Tool execution

From `traces.db` (`step_type='tool_call'`, n=125; agent path, no voice loop):

| Tool | Calls | Median | p90 | Max |
|---|---:|---:|---:|---:|
| `calculator` | 78 | **0.4 ms** | 1 ms | 23 ms |
| `think` | 18 | **0.4 ms** | 1 ms | 7 ms |
| `web_search` | 29 | **2.02 s** | 9.35 s | 14.03 s |

Tool loop is not used by the voice turn. The code records that a ReAct loop
on this hardware costs **66–98 s** per voice-shaped question, which is why the
voice loop is deliberately a single generation call. The one action fast path
(reminder create) bypasses the LLM and returns a fixed sentence; its measured
latency is not in telemetry but is a single local SQLite write + parse.

### 3.3 End-to-end latency as the user experiences it

```
wake (≤80 ms frame quantisation, score 1.7 ms)
  -> acknowledgement spoken ("Yes?" etc.; not measured in diagnostics)
  -> capture [median 11.4 s; ends on silence or 20 s ceiling]
  -> STT [median 2.36 s]
  -> LLM to first chunk [median 3.92 s, max 17.2 s]   <- "thinking" gap
  -> first-chunk synthesis [probe: 1.14-1.27 s]        <- excludes per-turn data
  -> first audible sound
  -> rest of reply [reply stage median 21.1 s incl. synth + playback]
  -> cooldown 0.4 s -> wake standby
```

The Mission 6 physical re-test item (2.0-56) and the remaining physical items
should be judged against this decomposition, not just `total_ms`.

---

## 4. Bottleneck ranking

Ranked by contribution to the median physical turn (36.7 s), with the nature
of each cost stated so it is not confused with something a model can fix.

| Rank | Bottleneck | Measured contribution | What kind of cost is it? | Can software change it? |
|---|---|---|---|---|
| 1 | **Reply playback** | `playback_ms` median 9.55 s (part of reply 21.11 s) | Inherent duration of spoken text | Only by speaking less (reply budget, shorter first chunk) — already bounded to 480 chars |
| 2 | **Capture wait incl. trailing silence** | `capture_duration_s` median 11.36 s = **31%** of total | User think/speak time + energy-gate stop rule | Partly: finer onset/stop telemetry first; threshold/stop settings need calibration + approval |
| 3 | **LLM first-chunk gap** | `first_audio_ms` median 3.92 s, max 17.2 s; reply stage 21.11 s includes generation | 4B on CPU ~10.7 tok/s; CPU prefill grows with context; history not token-budgeted; no fast-tier routing | Yes: route simple turns to 2B (after CPU measurement), trim prompt/history, deterministic fast paths |
| 4 | **STT after capture** | 2.36 s median, max 13.84 s; RTF 0.45 median / 1.29 max on CPU | Serial batch transcription of the whole utterance | Yes: streaming/partial STT is a new component; config tuning only with measured evidence |
| 5 | **TTS first-chunk synthesis** | ~1.1–1.3 s on the critical path (probe); 19 ms/char; later chunks overlapped | CPU neural TTS linear in chars | Yes: smaller first chunk (already 30/90 char early chunk policy), faster warm state; later chunks already overlapped |
| 6 | **Wake detection** | 1.72 ms per 80 ms frame (2.1% of frame budget); detector cold load 17.9 s at startup | Quantisation + openWakeWord window; cold model load | Per-frame cost is negligible; cold load and time-to-listen are startup concerns; endpoint latency not measured |
| 7 | **Memory retrieval** | 0.6 ms today; **not in voice path** | Not on the path | Wiring it costs ~1 ms on current data |
| 8 | **Tool execution** | calculator/think <1 ms; web_search 2 s median; ReAct loop 66–98 s | Only in agent path | Keep tool loop out of the voice fast path; deterministic action intents |

**Dominant finding:** the two biggest numbers are not model speed at all.
Capture duration (user + silence gate) and playback duration (how much JARVIS
says) dominate `total_ms`; the LLM/TTS first-chunk gap is the real "it feels
slow" metric, and it is the part mostly under software control.

---

## 5. Dual-Brain architecture evaluation

### 5.1 Models already installed (no downloads needed)

| Tier candidate | Model | Disk | Quant | Capability evidence (P-doc, Phase 12) | Speed evidence |
|---|---|---:|---|---|---|
| FAST | `qwen3.5:2b` | 2.7 GB | Q8_0 | Correct on simple Q&A; **got percentage/multi-step arithmetic wrong** where 4B and 9B were right; never auto-escalate reasoning to it | 46.4 tok/s with `num_gpu=25` (Phase 13); GPU auto 26.3; **CPU-only U** |
| DEFAULT / DEEP_1 | `qwen3.5:4b` | 3.3 GB | Q4_K_M | Matched the 9B on every hard category, never failed hard reasoning; resident voice model today | **10.7 tok/s CPU-only (current, measured Mission 6)**; 33.5 GPU only under the unthrottled Phase 13 state; 3.4–3.9 under throttled GPU |
| DEEP | `qwen3.5:9b` | 6.6 GB | Q4_K_M | Not more accurate than 4B on any measured hard category; 3× slower; 13.6 GB RAM at 20 layers | 10.36 tok/s with `num_gpu=20`; 6.0 auto |

The Phase 12 benchmark is the evidence base: the 9B's only measured advantage
is nothing on hard categories, while its cost is large. The measured
capability boundary for the 2B is multi-step arithmetic/proofs. Both findings
are already encoded in `TieredRouterPolicy` (`FAST_MAX_COMPLEXITY=0.20`,
`FAST_MIN_URGENCY=0.80`, arithmetic guard, escalation only on explicit keys;
missing tiers degrade downward).

### 5.2 What already exists vs what is missing

**Already exists and is tested:**

- `learning/routing/tiered_policy.py`: fast = 2B, default = 4B, deep = 9B;
  measured thresholds; session stickiness; "escalation changes the model, not
  the tool protocol".
- Engine-side placement of per-model `num_gpu` (`engine/offload.py`); the
  voice model is on CPU per Mission 6.
- Keep-alive policy in `OllamaEngine` (30 m preferred, 5 m swap).
- A second, simpler policy (`heuristic`) remains the default in code; the
  user config already selects `tiered` (P-doc activation note + live config).

**Missing for a real voice dual-brain:**

1. **The voice path never calls the router.** `build_assistant_loop` resolves
   one `model` string at startup (`_select_model`) and passes it to
   `LocalResponder`; every turn goes to that model. So a "fast brain" does
   not exist in voice today, even though the policy is configured.
2. **Stickiness has no persistent caller.** `production-routing.md` warns
   that `RouterPolicyRegistry.create()` returns a new policy per call and
   `jarvis ask` creates one per invocation, so the in-memory pin is lost. The
   voice loop is the natural owner of a long-lived policy instance (one per
   session).
3. **Swap cost is large and measured.** Phase 14: full 2B→4B switch 9.5 s,
   4B→9B 14.5 s. A per-turn router that swaps models would make short turns
   slower, not faster. Routed tiers must be session-sticky (or intent-driven
   without a swap).
4. **The fast lane's CPU speed is unmeasured.** 2B GPU numbers are strong, but
   the Mission 6 state shows the GPU throttled (4B GPU 3.4–3.9 tok/s vs 10.7
   CPU). Until 2B is measured on this host in the current power state, "2B is
   faster" is not a current measurement for voice.
5. **2B Q8_0 vs Q4_K_M fairness caveat** (Phase 12): the 2B is at higher
   precision than the other two; its throughput numbers are a conservative
   lower bound, not a like-for-like comparison.

### 5.3 Recommended dual-brain shape for voice

| Brain | Model / mechanism | When it serves | Residency |
|---|---|---|---|
| **Fast Brain — tier 0** | Deterministic intent/router code (no LLM): stop/exit words (exists), reminder fast path (exists), plus future time/date, volume, timers, "what time is it"-style fixed commands | Commands with a fixed shape | Always |
| **Fast Brain — tier 1** | `qwen3.5:2b` | Short, low-risk, simple questions and acknowledgements where the arithmetic/reasoning guard says it is safe — **only after Mission 9 measures 2B on this host in the current GPU/CPU states** | Sticky for the whole voice session once chosen; start on 2B only if measured faster than the 4B on the same prompt class |
| **Default Brain** | `qwen3.5:4b` **CPU-only (Mission 6, unchanged)** | Everything else; the safe fallback if the fast tier is unavailable or unmeasured | Current resident |
| **Deep Brain** | `qwen3.5:9b` (`num_gpu=20`) | Explicit escalation only (user asks for deep reasoning, or the agent/code path requests it); never on complexity alone | Paid swap cost (~14.5 s), so only when the user explicitly trades latency for depth; one large model resident at a time |

Constraints this design honours: no downloads, no cloud, Mission 6 4B CPU
profile untouched, no default policy flip without approval, one resident model
at a time (Phase 13 forbade concurrency; RAM/VRAM cannot hold 4B CPU + 9B or
two models safely), and the existing rule that the 2B must never be given
multi-step arithmetic.

Also: for a voice assistant on this hardware, **most turns should not touch a
"deep brain" at all.** The measured cost of a ReAct loop (66–98 s) and the
measured 9B/4B capability parity mean the deep tier is for explicit
"think hard about this / plan / code" requests, not for ordinary questions.

---

## 6. Voice responsiveness — compatibility with the existing architecture

| Technique | Current state | Measured basis | Compatible with current architecture? | Expected gain (E unless noted) | Complexity | Risk |
|---|---|---|---|---|---|---|
| **Streaming LLM responses** | **Present**: `LocalResponder.iter_tokens` → queue → `SentenceStream`; Ollama async stream | first_audio_ms median 3.92 s, reply 21.1 s | Yes — already wired | Keep; fix what feeds it (model tier, context size) | — | Low if untouched |
| **Sentence-level TTS** | **Present**: `SentenceStream`, early first chunk (30/90 chars), max 220 | synth 19 ms/char; chunking code measured ~5 s synthesis saved over a 3-chunk reply when overlapped | Yes — already wired | Keep | — | Low |
| **Early audio playback** | **Present**: first chunk played as soon as it is synthesized | first chunk synthesis 1.14–1.27 s (probe) | Yes — already wired | Shorten first-chunk latency by reducing LLM prefill and first chunk size only with measurement | Low | Medium if chunk too small (fragmented prosody) |
| **Parallel processing** | **Partly present**: LLM producer thread overlaps playback; TTS render-pool lookahead overlaps next-chunk synthesis with current playback | 3-chunk measured 19.94 s sequential → playback-bound; docstring | Yes for keep/measure; extending parallel STT (below) is not free | TTS overlap already realized; STT parallelism would need streaming STT | — | Low for status quo |
| **Warm model sessions** | **Present**: startup background warm (TTS 3.0–3.8 s, STT 0 s, LLM 3.5 s warm), keep-alive 30 m, Kokoro pipeline warm, TTS lookahead pool | warm-up records; 84.2 s cold outlier | Yes; **gap**: voice never uses per-session tier selection; no "which model is warm" decision | Avoids the 11.8 s cold 4B load already; routing decisions must respect swap cost | Low | Medium (swap cost 9.5–14.5 s if not sticky) |
| **Cancellation and interruption** | **Present**: barge-in monitor during playback, stop word/exit, `_TurnCancelled` closes the engine stream, half-duplex interlock, Ctrl+C cleanup (Mission 7) | recovery tests; physical "Stop talking" turn | Yes; **gap**: control-channel stop during an in-flight non-streaming STT/LLM call does not abort generation (Mission 7, remaining) | Perceived responsiveness for "stop" during long LLM waits | Medium | Medium (thread/cleanup; Mission 7 deliberately avoided wrapper threads) |
| **Streaming STT** | **Absent**: whole capture is sent to faster-whisper after the silence gate | STT median 2.36 s, max 13.84 s; RTF up to 1.29 | **Not directly compatible** — needs a streaming STT adapter + `VoiceSessionManager` support (capture currently returns `bytes` after the gate) and new abort/partial-transcript semantics | E: hides ~1.6–2.4 s typical STT behind capture; more on long captures | High | High (session state machine, privacy telemetry, barge-in contention) |
| **Prompt/history budgeting** | **Absent for voice**: `history_turns=6` counts turns, not tokens; no token budget before generation | first_audio outliers 17.2 s, 12.7 s, 8.3 s late in a 7-turn conversation (inferred link; prompt tokens U) | Yes — a `LocalResponder`-local change | E: removes the long-context prefill tail on CPU; expected to matter most on turn ≥ 5 | Low–Medium | Low (keep last N messages/characters; preserve context quality) |
| **Deterministic fast intents** | **Partly present**: stop/exit/wake prefix and reminder create; no other commands | reminder `_try_action`; calculator/think <1 ms tool costs | Yes — extend `_try_action` style handlers | E: removes LLM latency entirely for fixed-shape commands (time, timers, notes, etc.) | Low–Medium | Low–Medium (each handler needs tests + verification; keep strict parse so ordinary questions still reach the model) |

**Verdict:** streaming LLM, sentence-level TTS, early playback, TTS lookahead,
warm sessions and barge-in are already present and should be preserved, not
rebuilt. The compatible high-value additions are tier routing + prompt/history
budgeting + deterministic intents. Streaming STT is the only item that needs a
new subsystem and should be judged separately once the cheap wins are measured.

---

## 7. Hardware optimization — what the measurements actually support

1. **Do not move the 4B back to the GPU.** Mission 6 measured 3.4–3.9 tok/s
   with `num_gpu=33` on the throttled card versus 10.7 tok/s CPU-only, and
   the voice e2e probe improved from 4.0 s / 13.0 s to 2.1 s / 5.1 s.
   `MEASURED_OFFLOAD["qwen3.5:4b"]=0` stays as-is.
   *Mission 9a note (2026-12-18):* the sequential P0 re-measurement on this host
   session found `num_gpu=33` at 33.80 tok/s warm vs 8.94 CPU-only, with the GPU
   memory clock not capped at 810 MHz — the opposite of Mission 6. This is
   recorded as evidence only in `OPENJARVIS_P0_BENCHMARK_REPORT.md`; the
   production profile stays `0` until repeat multi-cold-start measurements and
   explicit approval.
2. **The GPU state is not stable across sessions.** Host evidence recorded
   during Mission 6: memory clock capped at 810 MHz of 7001, `SW Power Cap`
   and `SW Thermal Slowdown` active, 25 W enforced limit vs 35 W default,
   GPU discovery watchdog timeouts. Any use of the GPU for the 2B fast tier
   (`num_gpu=25`, Phase 13 46.4 tok/s) must be re-measured under the same
   conditions that produced the Mission 6 numbers; the Phase 13 figure is
   from an unthrottled state and must not be assumed today.
3. **One large model resident at a time.** 9B at 20 layers uses ~3.76 GB VRAM
   and ~13.6 GB RAM; 4B at 33 layers needed 12.08 GB RAM; the machine has
   15.7 GB. Phase 13 explicitly forbade concurrency; no concurrent
   two-model measurement exists.
4. **STT is a CPU workload already.** faster-whisper `small.en` int8 is
   CPU-bound (RTF 0.10–1.29). The GPU is not a free win here either; CUDA
   runtime support on this host was already checked by the speech module's
   existing CUDA-fallback logic. If STT speed becomes the target, measure
   `base` vs `small.en` (both cached) and beam/vad trade-offs in Mission 9
   rather than assuming.
5. **No paid cloud.** Every option in this report is local. `LocalResponder`
   already refuses non-local engines; that invariant must stay.

---

## 8. Modular architecture design

### 8.1 Principles

- **Seams, not rewrites.** Every component below maps onto code that already
  exists; the design adds narrow interfaces and one long-lived coordinator, it
  does not move the working voice loop.
- **Preserve the Mission 3-7 invariants:** strict session state machine with
  tokens; exclusive session lock; half-duplex interlock; mic guard ownership;
  privacy-safe allow-listed telemetry; privacy-safe persisted status; bounded
  three-strike recovery with no automatic re-arm; CPU-only 4B profile; local
  engine only in voice mode; no automatic downloads.
- **Measure before changing behaviour.** No threshold, capture, STT model or
  offload value changes in this milestone or without the calibration/approval
  evidence the standing rules require.

### 8.2 Target component diagram

```mermaid
graph TB
    subgraph VE["Voice Engine (speech/)"]
        WL["WakeListener<br/>80 ms frames"] --> SM["VoiceSessionManager<br/>state machine + tokens"]
        SM --> CAP["GuardedMicrophoneCapture<br/>energy gate + trim"]
        CAP --> STT["STT adapter<br/>(batch today; streaming later)"]
        STT --> LOOP["AssistantLoop<br/>turn cycle + recovery"]
        LOOP --> TTS["VoicePipelineTts<br/>sentence stream + lookahead"]
        TTS --> PLAY["Player + barge-in<br/>half-duplex interlock"]
    end

    subgraph OE["Orchestration Engine (new, thin)"]
        ORCH["Turn coordinator<br/>intent -> tier -> budget"]
        POL["Session policy<br/>(tiered router, sticky per session)"]
        RES["Residency bookkeeping<br/>which model is warm"]
        ORCH --> POL
        ORCH --> RES
    end

    subgraph FB["Fast Brain"]
        INT["Deterministic intents<br/>stop/reminder/... (no LLM)"]
        FAST["qwen3.5:2b<br/>(fast tier, session-sticky,<br/>measured before use)"]
    end

    subgraph DB["Deep Brain"]
        DEF["qwen3.5:4b CPU-only<br/>(resident default)"]
        DEEP["qwen3.5:9b<br/>explicit escalation"]
    end

    subgraph ME["Memory Engine (existing)"]
        MEM["RequestMemoryProvider<br/>+ SQLite/Facts"]
    end

    subgraph AE["Action Engine (existing tools)"]
        TOOLS["ToolExecutor + tools<br/>verified receipts"]
    end

    LOOP --> ORCH
    ORCH --> INT
    ORCH --> FAST
    ORCH --> DEF
    ORCH -.->|explicit escalation| DEEP
    ORCH --> MEM
    ORCH --> TOOLS
    INT --> TTS
    FAST --> TTS
    DEF --> TTS
    DEEP --> TTS
```

### 8.3 Component responsibilities and existing anchors

| Component | Responsibility | Existing code anchor | Gap to close (future missions) |
|---|---|---|---|
| **Voice Engine** | Own the microphone, wake detection, capture, STT, TTS, playback, barge-in, session state machine, lock, runtime status and privacy-safe telemetry | `speech/_wake_listener.py`, `_voice_session.py`, `_voice_pipeline.py`, `_assistant_loop.py`, `_wake_runtime.py`, `_voice_telemetry.py`, `_conversation.py` | Add finer latency marks (see 9.8); optional streaming-STT adapter; keep all existing interfaces |
| **Fast Brain** | Answer simple/fixed-shape requests quickly with the smallest correct mechanism | `LocalResponder._try_action` (reminder), stop/exit matchers; `learning/routing/tiered_policy.py` fast tier | Extend deterministic intents; wire 2B tier through a per-session policy only if measured faster on this host |
| **Deep Brain** | The capable local models for what the fast brain should not take | `engine/ollama.py`, `engine/offload.py`, `TieredRouterPolicy` default/deep tiers | Session-pinned default 4B (current) + explicit 9B escalation path; never swap per turn |
| **Memory Engine** | Retrieve relevant facts/documents and inject bounded, trusted context into prompts | `tools/storage/*`, `memory/request_context.py` (`RequestMemoryProvider`), `agent.context_from_memory` (agent path only) | Inject into voice with a strict size/trust budget and local-only rule; measured 0.6 ms today |
| **Action Engine** | Execute real actions with receipts/verification, never claim unverified success | `tools/` (`ReminderCreateTool` etc.), `ToolExecutor`/verified receipt machinery, `agents/executor.py` | Deterministic voice intents that call verified tools; keep the ReAct loop out of voice |
| **Orchestration Engine** | One per-turn decision: deterministic intent? fast tier? default? deep escalation? memory context? action? plus budgets and stage-instrumented outcomes | New thin coordinator built from `TieredRouterPolicy` + `RequestMemoryProvider` + existing responder contract (`str -> str` + optional `stream_into`) | Must hold one policy instance for the voice session (stickiness); must not add latency to simple turns; preserve fallback to current `LocalResponder` behaviour |

### 8.4 Contract preservation

- The voice loop still calls a `respond` callable with the single `str -> str`
  contract plus an optional `stream_into(text, on_chunks=...)`. Anything the
  Orchestration Engine becomes must keep that shape so `VoiceSessionManager`,
  recovery, conversation window, stop words and streaming continue unchanged.
- The microphone is still owned by exactly one component at a time and the
  listener is still closed during a turn.
- Telemetry remains allow-listed: a new timing field must be added to
  `SAFE_FIELDS` explicitly, and no transcript/prompt/reply/model output text
  may ever be persisted.
- The Orchestration Engine must not call a cloud engine from voice; the
  existing `_is_local_engine_name` check stays authoritative.
- No automatic re-arm, same-token recovery and the 3-strike disarm stay in
  `WakeSupervisor`; the Orchestration Engine never touches the microphone.

---

## 9. Benchmark report

### 9.1 Current measured latency (summary)

| Stage | Measured now | Evidence class |
|---|---|---|
| Wake scoring per 80 ms frame | 1.72 ms median | M-today |
| Wake detector cold load | 17.9 s | M-today |
| Wake → confirmation (end-to-end) | U (instrumented in Mission 9a: `wake_confirm` / `wake_to_confirm_ms`, `wake_to_capture_ms`; no physical sample yet) | gap |
| Capture (mic open → stop) | 11.36 s median (session `336275e9`) | M-physical |
| STT | 2.36 s median (RTF 0.45) | M-physical |
| LLM first chunk handed to TTS | 3.92 s median (max 17.2 s) (Mission 9a adds `prompt_tokens`, `llm_ttft_ms`, `tts_first_chunk_ms`, `player_start_ms`, `first_audible_est_ms`; no physical sample yet) | M-physical |
| LLM first audible (probe, includes synth) | Q1 4.78 s, Q2 2.13 s | M-real |
| First-chunk synthesis | 1.14–1.27 s | M-real |
| Whole-reply synthesis | 4.00 s median | M-physical |
| Playback | 9.55 s median | M-physical |
| Reply stage total | 21.11 s median | M-physical |
| Turn total | 36.73 s median | M-physical |
| Memory retrieval (local, 58 facts, 0 docs) | 0.6 ms median | M-today |
| Tools (agent path) | calculator/think 0.4 ms; web_search 2.02 s median | traces.db |
| Warm-up at session start | TTS 3.0–3.8 s; STT 0 s; LLM 3.5 s warm / 84.2 s cold outlier | M-physical |

### 9.2 Bottleneck ranking

1. Playback duration (inherent) and capture duration (user + silence gate) —
   together ~55% of the median turn; neither is a model-speed problem.
2. LLM first-chunk gap (median 3.9 s, up to 17.2 s) — the real responsiveness
   target: CPU prefill growth with history, no fast-tier routing, no token
   budget on history.
3. STT after capture (2.4 s median, up to 13.8 s) — serial batch design.
4. First-chunk TTS latency (~1.1–1.3 s) — linear in chars; chunking already
   reduces it.
5. Wake detection (negligible per frame; cold load/startup and unmeasured
   endpoint latency).
6. Memory and tools are not on the voice path at all — their measured costs
   are millisecond-scale (memory) to seconds (web search) once wired.

### 9.3 Proposed target latency (ESTIMATES — not measured)

Assumptions stated here explicitly; these are goals for Mission 9-10, not
claims about current behaviour.

| Metric | Current measured | Proposed target | Basis for the estimate |
|---|---:|---:|---|
| First chunk handed to TTS, simple voice question, warm 4B/2B | 3.92 s median | **≤ 2.0 s** | Mission 6 Q2 probe reached 2.13 s to first audible with 0.57 s prefill + 0.51 s decode + 1.14 s synth on a short prompt; history/token budgeting + a measured-fast tier should get under 2 s. |
| First audible sound, simple question | ~5 s (3.92 s + ~1.1–1.3 s) | **≤ 3.0 s** | Same basis; target allows 1.5 s first-chunk synth. |
| Voice STT (≤ 5 s utterance) | ~1.6–2.4 s | **≤ 1.5 s** | RTF 0.10–0.29 was observed on 2.6–9.6 s clips; the median RTF is 0.45. A streaming or better-tuned STT (not changed yet) would hide it; target is a budget, not a promise. |
| Turn total for a 1-sentence reply after speech ends | ~9–14 s (STT 2.4 + first chunk 3.9 + synth/play ~4–7) | **≤ 6 s** | First-chunk + synth + playback estimates; requires measured-fast tier and prompt budget. |
| Capture wait-to-stop after the user stops speaking | part of 11.36 s median; trailing remainder unmeasured | **measure first**, then target ≤ 0.8 s | Current trailing rule keeps 0.3 s tail but stop detection uses energy frames; exact trailing time is U. Do not change `silence_threshold` without calibration/approval. |
| Wake scoring | 1.72 ms/frame | keep < 5 ms/frame | Already 2.1% of the 80 ms frame budget. |
| Memory retrieval in voice | not wired | **≤ 10 ms** | Measured 0.6 ms today; leaves room for facts + docs growth. |

### 9.4 Expected improvements (estimates)

| Change | Mechanism | Expected gain | Confidence |
|---|---|---|---|
| Token/char budget on voice history (e.g. cap prompt tokens, keep last N turns) | Removes the growing CPU prefill tail; directly addresses 12.7–17.2 s `first_audio` outliers | Removes seconds on late-conversation turns; no gain on turn 1 | Medium — the link is inferred from `history_turns=6` + outliers; prompt tokens are not logged yet |
| Route short/low-risk voice turns to the 2B fast tier **if** it is measured faster in the current state | Measured 46.4 tok/s GPU vs 10.7 CPU 4B is not comparable (different model, different device state); must re-measure CPU-only 2B and current-state GPU 2B | Could halve decode time on simple turns; **0 gain** if 2B CPU turns out not faster | Low until measured |
| Deterministic intents for fixed-shape commands (time, timers, reminders) | No LLM, no TTS synthesis beyond a fixed sentence (could cache) | 2–10 s saved per matched command (removes the entire LLM first-chunk gap) | High (measured tool costs <1 ms; reminder path already proves the pattern) |
| Wire Memory Engine retrieval (0.6 ms) | Adds relevant context to prompts | ~1 ms latency cost; quality benefit | High for cost, quality U |
| Reduce first chunk size further (below current 30/90-char policy) | Synthesis linear in chars (19 ms/char) | E: ~0.3–0.6 s earlier sound per 20–30 chars; risk of choppy speech | Medium — needs listening test |
| Streaming STT | Overlaps transcription with capture | Hides up to ~2.4 s typical, more on long captures | Medium–High gain, high effort/risk |
| Deep brain (9B) explicit escalation | Uses 9B when asked | No accuracy gain measured over 4B on hard tasks (Phase 12), cost 3× slower and a 14.5 s swap — expect **negative** speed impact, justified only by explicit user request/depth | High that it is slower; accuracy benefit U |
| Fast Brain 2B swap per turn without stickiness | Model swap cost 9.5 s (2B→4B) | **Worse** latency; avoid | High (measured Phase 14) |

### 9.5 Hardware limitations

- **CPU**: 4B Q4_K_M on CPU is ~10.7 tok/s (Mission 6); a 40-token spoken
  sentence's decode alone is ~3.7 s. Prefill on CPU is the dominant cost for
  long prompts/history. STT is concurrently CPU-bound (RTF 0.45 median) and
  Kokoro synthesis is CPU-bound (~19 ms/char) — the three contend for the
  same 8 physical cores.
- **GPU**: 4 GB RTX 2050; currently thermally/power throttled (Mission 6 host
  evidence). Phase 13's unthrottled numbers cannot be assumed valid today;
  any GPU use needs a fresh measurement. 9B cannot fit fully (max 21 layers);
  only one large model at a time.
- **RAM**: 15.7 GB; 9B at 20 layers ~13.6 GB, 4B at 33 layers 12.08 GB,
  2B at 25 layers 11.4 GB — model memory is a real limiting factor for any
  concurrent or deep-brain design.
- **No cloud/paid fallbacks**: all design options are local; no downloads
  proposed; only the three installed Qwen models and two cached Whisper
  models are candidates.

### 9.6 Implementation complexity (relative)

| Item | Complexity | Why |
|---|---|---|
| Latency telemetry fields (prompt tokens, first-chunk synth, capture onset/trail, wake timestamp) | Low | Additive to `SAFE_FIELDS` + one or two timestamps; no behaviour change |
| History/prompt budget in `LocalResponder` | Low–Medium | Local to one class; needs tests for follow-up quality |
| Deterministic voice intents | Low–Medium | Pattern already exists (reminder path); each handler is small + verified test |
| Session-pinned tier routing in voice | Medium | Needs a long-lived policy instance + residency awareness + fallbacks; must avoid swapping per turn |
| Memory context in voice | Medium | Retrieval is cheap; privacy/size/trust/notice handling and tests are the real work |
| Control-channel stop during non-streaming LLM | Medium | Mission 7 deliberately avoided wrapper threads; needs a safe cancellation seam |
| Streaming STT | High | New adapter + state-machine/telemetry/barge-in implications |
| Deep-brain escalation UX | Medium–High | Swap cost 14.5 s; needs explicit user intent, progress feedback, one-resident rule |

### 9.7 Regression risks

| Risk | Mitigation |
|---|---|
| Tier routing thrash makes turns slower (9.5–14.5 s swap) | Session-sticky policy; default is the resident 4B; fast tier only when both installed and measured faster; explicit fallback |
| 2B fast lane given a reasoning/arithmetic question (measured capability boundary) | Reuse `TieredRouterPolicy` arithmetic/reasoning guards; never auto-escalate deep, never route proofs to 2B |
| A fast tier loading evicts the 4B and next turn pays a 4B cold load | One-resident rule + residency bookkeeping; default to resident model; only swap when the user session has opted in |
| Memory injection leaks private context or bloats prompts | Local-only; strict top-k/char budget; trust/project filters from `RequestMemoryProvider`; tests like the agent path |
| Deterministic intents swallow ordinary questions | Keep the strict parse discipline of `_try_action`; fall through to the model whenever parsing is not exact |
| Voice history budgeting loses follow-up context | Keep the last turns intact with a hard token/char cap; test multi-turn follow-ups ("and the second one?") |
| Latency telemetry adds privacy risk | Only numeric/enumerated fields in the allow-list; never transcript/prompt/reply text |
| Changes disturb Mission 6 CPU profile or Mission 7 recovery | Offload profile and retry policy untouched; keep the full `tests/speech` + `tests/engine` baseline gates |
| Streaming STT breaks barge-in/half-duplex or microphone ownership | Separate design after the cheap wins; never open a second capture path; keep guard/half-duplex tests mandatory |
| The documented production-routing values drift from code (`production-routing.md` still says 4B=33; `offload.py` has 0) | **Corrected in Mission 9a** (2026-12-18): `production-routing.md`, `phase14-production-verification.md` and `gpu-offload-optimization.md` now carry dated corrections pointing at the Mission 6 addendum; `offload.py` untouched (still 0) |

### 9.8 Measurement gaps to close first (no behaviour change)

These are the things this audit could not measure from existing telemetry and
that Mission 9 should instrument before optimizing. **Status after Mission 9a
(2026-12-18):** the telemetry fields for items 1–3 and 6 are implemented and
unit-tested (allow-listed numeric fields; no text/audio persisted); LLM
throughput for item 5 was measured on this session's host
(`OPENJARVIS_P0_BENCHMARK_REPORT.md`); wake endpoint timing (item 4) is still
sampled only inside the calibration script, and every item still needs a
physical session to produce real microphone/speaker values.

1. **LLM TTFT vs first-chunk synthesis vs player start**, separately. Today
   `first_audio_ms` excludes first-chunk synthesis and there is no prompt-token
   count in the diagnostics.
2. **Prompt size (tokens) per voice turn** and the model id actually used –
   to evidence the history/prefill link and any routing change.
3. **Capture split:** mic-open → speech onset, last speech → capture stop.
4. **Wake endpoint latency:** time from the last wake-word audio frame to the
   detector decision (the calibration script is the natural place to record
   the score timeline; the 80 ms frame step alone is not a latency answer).
5. **CPU-only 2B** and current-power-state GPU 2B/4B/9B throughput; a
   swap-cost re-check (2B↔4B) if dual-brain is pursued.
6. **First-audible latency and player start** in physical diagnostics.
7. **Barge-in contention:** whether the monitor's STT during playback changes
   `synth_ms`/`playback_ms`.
8. **STT candidate comparison** (`base` vs `small.en`, beam/vad) on the same
   audio clips, since both models are already cached.
9. **Physical acceptance still outstanding** from Mission 6/7 (wake
   repeatability, transcript accuracy, audible playback quality, re-wake,
   sign-in startup, long-run) — performance claims must be re-checked against
   a real success rate, not only latency.

---

## 10. Recommended implementation sequence (Mission 9 onward)

Order chosen so each mission has measurable exit criteria, preserves the
working voice loop, and does not touch restricted settings without approval.

| Mission | Goal | Concrete scope | Exit criteria (evidence) |
|---|---|---|---|
| **Mission 9 — instrument & re-baseline** | Make every latency decision evidence-based; no behaviour change | Add allow-listed numeric fields: per-turn `model`, prompt tokens, LLM TTFT, first-chunk synth ms, player-start ms, capture onset/trailing split, wake-to-confirm; measure CPU-only 2B vs 4B and current-state GPU 2B/9B; run the user's calibration/wake transcripts; re-test physical 2.0-55/2.0-56; fix stale `production-routing.md` values (docs only) | One physical session with the new fields; documented per-stage medians; a measured answer to "is 2B faster on this host today?"; calibration results shared before any threshold/STT change |
| **Mission 10 — cheap responsiveness wins** | Cut the user-perceived thinking gap without changing the mic/audio stack | Token/char budget on `LocalResponder` history; deterministic fast intents (time/timer/notes/reminders) on the existing `_try_action` seam; optional session-pinned tier routing through a long-lived `TieredRouterPolicy` instance, hardened by the Mission 9 measurements; keep 4B CPU as default and one-resident rule | Focused tests + full `tests/speech`/`tests/engine`; re-measured first-chunk and turn-total medians on physical turns; regression budget met |
| **Mission 11 — memory & actions in voice (opt-in)** | Make JARVIS useful as a personal assistant, not just a Q&A model | Wire `RequestMemoryProvider` into the Orchestration Engine with a strict size/trust budget; add deterministic verified action intents reusing the ToolExecutor + receipts; no ReAct loop in voice; privacy tests (no memory in logs) | Measured grep confirms retrieval ≤ 10 ms; no transcript/memory text in diagnostics; action tests show verified receipts / truthful failure |
| **Mission 12 — voice engine latency deep dive** | Attack the two remaining serial costs (STT and capture stop) safely | Evaluate streaming/partial STT adapter behind the existing STT protocol; evaluate capture timing/stop tuning using calibration data; STT candidate comparison (`base` vs `small.en`, beam/vad) using already-cached models; first-chunk size listening test | Measured STT/turn impact and physical listening acceptance; threshold/capture changes only after calibration evidence + explicit approval; state-machine/barge-in/half-duplex tests stay green |
| **Mission 13 — deep brain escalation & physical acceptance** | Turn the 9B into an explicit "think hard" mode and close the physical readiness gate | Explicit deep-escalation request path (user phrase/flag) with a single-resident manager, swap-cost progress messaging and fallback; then full physical acceptance (wake repeatability, transcript accuracy, clear audio, re-wake, sign-in startup, long-run) and the benchmark report re-run | Physical acceptance table complete; performance targets 9.3 re-measured; voice loop readiness status updated honestly (not before evidence) |

Not in this sequence (rejected on evidence): moving the 4B back to the GPU
without a new throttling measurement; automatic complexity-driven deep
escalation (9B not more accurate than 4B on measured hard tasks); per-turn
model switching without stickiness; cloud fallbacks; downloads.

---

## 11. Out of scope / explicit non-changes in Mission 8

- No source code changed, no tests changed, no configuration changed.
- No change to `MEASURED_OFFLOAD` (`qwen3.5:4b = 0` preserved), model
  selection, routing policy setting, sampling, context size, keep-alive,
  wake threshold, capture threshold, STT/TTS settings, or the startup launcher.
- No model downloaded; no packages installed; no user data deleted.
- No `jarvis serve` or live wake session was started or stopped; only
  read-only queries and in-process detector/memory timings were executed.
- No physical microphone/speaker verification claimed; the physical
  acceptance items from Mission 6/7 remain open and the voice loop overall
  remains **YELLOW — NOT READY**.

---

## 12. References

- `docs/architecture/three-model-benchmark.md` — Phase 12 capability and latency.
- `docs/architecture/gpu-offload-optimization.md` — Phase 13 offload sweep +
  Mission 6 addendum (`qwen3.5:4b` CPU-only).
- `docs/architecture/production-routing.md` — Phase 14 tiered policy
  (placement + selection; note the stale 4B=33 table flagged in 9.7).
- `docs/architecture/speech.md` — voice architecture, state machine, capture,
  half-duplex, recovery, CLI.
- `JARVIS_VOICE_AUDIT.md` §9–§10 — Mission 6-7 real-engine probes and recovery.
- `JARVIS_DEFECT_REGISTRY.md` entries 2.0-56, 2.0-57, 2.0-62..2.0-68.
- `JARVIS_DEV_PROGRESS.md` §71, §72, §73.
