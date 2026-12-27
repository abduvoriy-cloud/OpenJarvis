# OJ-P26-M01 — Local model benchmark comparison

- **Date (UTC):** 2026-12-27, run window 10:01:43–10:06:15 (~272 s)
- **Raw data:** `model_benchmark.json` (full responses, metrics, resources per run), `benchmark.log`
- **Method:** Ollama local HTTP (`127.0.0.1:11434`), `think=false`, `num_ctx=16384`, `temperature=0.0`,
  one prompt per model cold, 3 warm performance runs (same prompt: "Why is the sky blue?"),
  then the 11-item quality suite, then `keep_alive: 0` unload; `/api/ps` confirmed empty after each model.
- **Host:** 12th Gen Intel Core i5-12450H (12 logical threads), 16.87 GB RAM (~4.3 GB free at run time),
  NVIDIA GeForce RTX 2050 4 GB. **Single host, small n (3 warm runs), one prompt for perf** — not a
  statistically robust benchmark.
- **Offload profile (unchanged):** `qwen3.5:2b` num_gpu=25, `qwen3.5:4b` num_gpu=0 (CPU-only),
  `qwen3.5:9b` num_gpu=20.

## 1. Performance and resources (warm runs unless noted)

| Model | Offload | Cold load → TTFT → total | Warm TTFT | Decode | Peak RSS | VRAM (GPU mem) | GPU util | Power | Quality (auto) |
|---|---|---|---|---|---|---|---|---|---|
| `qwen3.5:2b` (Q8_0) | GPU 25 layers | 9.24 s → 9.62 s → 9.62 s | 0.12–0.29 s | 37.4–41.4 tok/s | 1.22–1.30 GB | 3155 MB (3.08 GiB) | 92–94 % | 30.3–36.8 W | 8 / 10 |
| `qwen3.5:4b` (Q4_K_M) | CPU-only (0) | 7.64 s → 8.02 s → 8.13 s | 0.28–0.64 s | 10.2–10.4 tok/s | 4.26–4.48 GB | 0 MB | 0 % | 7.1–7.4 W | 10 / 10 (heuristic; 9 / 10 substantive) |
| `qwen3.5:9b` (Q4_K_M) | GPU 20 layers | 13.90 s → 14.56 s → 14.67 s | 0.28–0.89 s | 9.7–9.8 tok/s | 4.28–4.50 GB | 3755 MB (3.59 GiB) | 42–44 % | 20.8–21.4 W | 10 / 10 |

Notes:
- Cold load = `load_duration` reported by Ollama; cold TTFT includes prompt prefill; total = wall time of the
  first request. Warm perf = runs 2–4 of the perf prompt (3 runs).
- 2b fits fully on the 4 GB GPU and decodes ~4x faster than 4b/9b. 9b leaves only ~290 MB VRAM headroom on the
  4 GB RTX 2050 — no OOM occurred at `num_ctx=16384` for these short prompts, but concurrent GPU consumers
  (browser/desktop compositor, another model) are an unverified OOM risk.
- 4b (CPU-only per blueprint invariant) has the slowest prefill: long-context TTFT 25.65 s (36x slower than 2b,
  ~7.7x slower than 9b), which dominates interactive latency for RAG/long prompts.
- GPU util 0 % for 4b confirms CPU-only; power ~7 W (idle-ish CPU bound). 9b GPU util is lower because the
  layer split leaves part of the work on CPU and memory bandwidth-bound decode.

## 2. Quality suite (11 items)

| Item | What it checks | 2b | 4b | 9b |
|---|---|---|---|---|
| `reasoning_math` | Tank 1825 L → 2500 L, +500 L/h, leak 125 L/h → 1.8 h | **FAIL** (cut at 256 tok, `done_reason=length`, 6.83 s) | PASS (21.01 s, 203 tok) | PASS (17.90 s, 169 tok) |
| `reasoning_logic` | Bridge-engineer syllogism → YES | PASS (0.52 s) | PASS (3.21 s) | PASS (2.96 s) |
| `coding` | `second_largest(nums)` | PASS (1.99 s) | PASS (6.27 s) | PASS (7.26 s) |
| `instruction_following` | Exact 3 lines ALPHA / 42 / OMEGA | PASS (0.37 s) | PASS (1.63 s) | PASS (1.50 s) |
| `multilingual_uz` | Answer "42" only | PASS (0.20 s) | PASS (0.95 s) | PASS (0.78 s) |
| `multilingual_ru` | Explain blue sky in Russian | PASS (0.70 s) | PASS (2.94 s) | PASS (5.54 s) |
| `multilingual_translate_uz` | "The cat is sleeping on the sofa." → Uzbek | **FAIL** ("Katta qo'ng'iyoq yashirin sofa ustida.") | PASS heuristic only ("Itizod divanda uyqoqda." — **not a valid translation**) | PASS ("Mushuk divanda uxlayapti.") |
| `tool_call_weather` | Emit `get_weather` tool call | PASS (0.80 s) | PASS (7.01 s) | PASS (3.71 s) |
| `tool_call_no_tool` | "2+2" direct answer, no tool | PASS (0.32 s) | PASS (4.32 s) | PASS (0.96 s) |
| `long_context_needle` | Retrieve code 8471 from long context | PASS (0.70 s total, TTFT 0.62 s) | PASS (26.02 s total, TTFT 25.65 s) | PASS (3.72 s total, TTFT 3.31 s) |
| `everyday_conversation_uz` | Qualitative everyday Uzbek chat | 128 tok cap, cut off (`length`) | 128 tok cap, cut off (`length`), starts "Walaikum alaykum! …" | 50 tok, complete, coherent answer |

Score qualification:
- The auto-grader is keyword-based. 4b's translation matched the heuristic (`divan`/`uxla`) but the text
  ("Itizod divanda uyqoqda.") is not a correct Uzbek translation of "The cat is sleeping on the sofa." — treat
  4b's substantive score as **9 / 10** and the heuristic as a known weak oracle.
- 2b's `reasoning_math` failure is a **truncation** at the 256-token generation cap (it reached 675/37…), not a
  proved reasoning error; `everyday_conversation_uz` hit the 128-token cap too. With a larger output budget the
  result is unverified.
- All three models returned the right long-context needle (8471) and correct tool-call selection.

## 3. Interpretation (task-aware, not size-ordered)

**A larger model is not automatically better.** In this run:
- `qwen3.5:2b` is the only model that is fast enough for low-latency voice/HUD interaction (37–41 tok/s,
  0.12–0.29 s warm TTFT) but is the weakest on hard reasoning and Uzbek translation, and its everyday-Uzbek
  chat truncated at 128 tokens.
- `qwen3.5:4b` (blueprint's main CPU-only model) wins quality on paper (10/10) but its translation is actually
  wrong, and CPU-only prefill makes long prompts (RAG, long email digests) very slow (25.65 s TTFT for the
  needle, 21 s for the math problem, 13.5 s everyday chat).
- `qwen3.5:9b` gives the best quality in this suite (correct Uzbek translation, complete answers, 3.31 s
  long-context TTFT) and fits in 4 GB VRAM at `num_gpu=20` under this workload — but it is still ~9.7 tok/s
  decode, cold load 13.9 s, and leaves ~290 MB VRAM headroom. It should stay explicit-only per the routing
  invariants, not become the default.

Practical model-role recommendation (proposal only; no routing changed):
- `qwen3.5:2b`: fast lane (explicit), short conversational/voice replies, simple tool selection, classification;
  keep `enable_fast_lane=False` default. Give a generous `max_tokens` for math.
- `qwen3.5:4b`: default/main model per blueprint, CPU-only; acceptable for typical short chat; long-context/RAG
  latency is its main weakness; translation quality should be evaluated better (not by keyword heuristic).
- `qwen3.5:9b`: explicit deep-reasoning/translation escalation; do not auto-preload; monitor VRAM headroom.
- Cloud (unmeasured — no API keys/cost approval in this audit): candidate for complex reasoning/long-context
  tasks when the user opts into HYBRID/CLOUD mode; quality/latency/cost must be measured with owner keys.
