# OJ-P12-M01 — Performance Baseline & P95 Regression Gate

- Generated: `2026-12-22T16:15:12.695652+00:00`
- Mode: `live`
- Model: `qwen3.5:4b`
- Samples: 5 (+1 warmup)
- Gate: **FAIL**
- Config SHA-256: `258981bb641ca377d500aec3ab98428087ea1391ddee1206636f93dae93ff1cb`
- Config mtime (UTC): `2026-12-22T10:33:33.359980+00:00`
- Git: `main` @ `debe666`
- RAM used/total (MB): `13347.8` / `16087.7`

| Scenario | Samples | Errors | P50 (ms) | P95 (ms) | Budget (ms) | M6 baseline (ms) | Status |
|---|---:|---:|---:|---:|---:|---:|---|
| `direct` | 5 | 0 | 12989.8 | 17592.2 | 30000.0 | 215.0 | PASS |
| `sse` | 5 | 0 | 3747.4 | 14797.2 | 20000.0 | 5717.0 | PASS |
| `planner_tool` | 0 | 5 | — | — | 180000.0 | 99068.0 | ERROR |
| `voice_synthetic` | 5 | 0 | 649.4 | 690.9 | 60000.0 | 21516.0 | PASS |
| `browser` | 5 | 0 | 30.2 | 31.5 | 15000.0 | — | PASS |
| `vision` | 5 | 0 | 1267.5 | 1316.7 | 180000.0 | 129750.0 | PASS |

## Ollama `/api/ps` (after run)

- `qwen3.5:4b` — `size_vram=0`
- all_cpu_only: `True`; total size_vram: `0`

## Scenario conditions

- `direct`: `{"component": "ollama_http_generate", "endpoint": "/api/generate", "prompt": "Reply with only: ok", "num_gpu": 0, "warm_state": "warm_after_warmup"}`
- `sse`: `{"component": "openjarvis_api_sse", "endpoint": "/v1/chat/completions", "stream": true, "prompt": "Reply with only: ok", "warm_state": "warm_after_warmup"}`
- `planner_tool`: `{"component": "planner_parse+calculator_tool", "model_invoked": false, "expression": "6*7"}`
- `voice_synthetic`: `{"component": "kokoro_tts_synthesize", "voice_id": "bm_george", "phrase": "Okay."}`
- `browser`: `{"component": "playwright_chromium_fixture", "fixture_url": "http://127.0.0.1:<ephemeral>/", "wait_for": "load", "measure": "page.goto+inner_text", "browser": "chromium_headless", "note": "Playwright driven directly; the browser tool's SSRF guard is not bypassed"}`
- `vision`: `{"component": "vision_capture_screen", "include_ocr": true, "include_windows": false}`

## Gate result

- FAIL `planner_tool`: `errors_or_no_samples` `{"samples": 0, "errors": 5, "error_samples": ["RuntimeError: calculator returned '42.0'", "RuntimeError: calculator returned '42.0'", "RuntimeError: calculator returned '42.0'"]}`
