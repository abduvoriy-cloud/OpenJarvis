# OJ-P26-M01 — Daily-use acceptance results

Source of truth: `daily_use_acceptance.json`. Status levels: PASS / PASS WITH NOTES / PARTIAL / BLOCKED / NOT VERIFIED / FAIL.
Benchmark numbers come from `model_benchmark.json` (real local Ollama; see `model_benchmark.md`); live acceptance
comes from OJ-P25-M01 / OJ-P24-M01 / OJ-P19-M01 evidence. Nothing here was re-run against cloud providers or real
microphone/camera hardware in OJ-P26.

| Scenario | Status | Real vs mocked | Key evidence | Main caveat |
|---|---|---|---|---|
| General conversation (UZ/EN) | PASS WITH NOTES | real local models | benchmark `everyday_conversation_uz`, `multilingual_uz`, `instruction_following` | 2b and 4b truncated at 128-token cap; 9b complete (5.5 s) |
| Complex reasoning | PASS WITH NOTES | real local models | benchmark `reasoning_math`, `reasoning_logic`, `multilingual_translate_uz` | 2b math truncated at 256 tokens; 4b translation wrong though heuristic passed; 4b math 21 s |
| Coding | PASS WITH NOTES | real local models | benchmark `coding` (second_largest) | One small function, not executed; no repo-scale task |
| Research | NOT VERIFIED | — | browser doctor STANDBY; OJ-P17 boundary only | No live search/fetch/synthesis scenario run |
| Email summarization | PASS WITH NOTES | real Gmail (OJ-P25 live) | P25 EN 67.5 s / UZ 46.0 s → `digest_collect` → real messages; digest history latest 2026-12-27T08:11:35; scheduler digest success | OAuth Testing token ~7-day expiry; token file plaintext; channels `not_configured`; not re-run in P26 |
| Memory retrieval | NOT VERIFIED | — | P25 `/v1/memory/*` sqlite available; `memory/store.py` tenant scope; `memory_cmd.py` trust metadata | No live store → restart → chat recall scenario in P26 |
| Voice | PARTIAL | real mic degraded/unavailable (P19), real wake ONNX, faster-whisper OK, real Kokoro TTS (P25) | OJ-P19 acceptance, P25 speech health, doctor wake STANDBY | Live wake/barge-in not re-verified; RMS VAD; TTS 35.2 s |
| Desktop understanding | PARTIAL | real VLM QA on synthetic images (P24, CPU-only); live verifier snapshots | P24 cold 29.25 s, warm 500/688/390 ms, OCR fallback 1187 ms; doctor 2 FAIL observation_digest | Synthetic images only; racy desktop digest produces doctor FAILs; no live desktop understanding in P26 |
| Multi-step task execution | NOT VERIFIED | single scheduled digest job (live scheduler.db) | scheduler digest success 2026-12-26/27; `/v1/agents/health` idle:1; managed agent "JARVIS EXP" | No live plan → tools → verify → answer multi-step scenario run |

## Model resource summary (warm, single host, n=3)

| Model | Offload | Warm TTFT | Decode | RSS | VRAM | GPU util | Power | Auto quality |
|---|---|---|---|---|---|---|---|---|
| `qwen3.5:2b` | GPU 25 | 0.12–0.29 s | 37.4–41.4 tok/s | 1.22–1.30 GB | 3155 MB | 92–94 % | 30–37 W | 8/10 |
| `qwen3.5:4b` | CPU-only | 0.28–0.64 s | 10.2–10.4 tok/s | 4.26–4.48 GB | 0 | 0 % | 7 W | 10/10 heuristic (9/10 substantive) |
| `qwen3.5:9b` | GPU 20 | 0.28–0.89 s | 9.7–9.8 tok/s | 4.28–4.50 GB | 3755 MB | 42–44 % | 21 W | 10/10 |

Limitations: single host (i5-12450H, 16.87 GB RAM, RTX 2050 4 GB, ~4.3 GB free RAM), short prompts,
`num_ctx=16384`, `think=false`, `temperature=0.0`, 3 warm runs on one prompt. Cloud providers were not
benchmarked (no API keys / no cost approval) and are listed only as integration options in the report.
