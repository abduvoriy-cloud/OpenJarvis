# Mission Report - OJ-P12-M01

**Mission ID:** `OJ-P12-M01`
**Title:** Performance baseline, P95 & regression gate
**Phase:** Phase 12
**Status:** **DONE**
**Priority:** High
**Date/time:** 2026-12-22 21:10:31 (local)
**Result:** **PASS**

## 1. Objective

Direct, SSE, planner tool, voice sintetik, browser va vision scenario'lari uchun takrorlanadigan benchmark, P50/P95 statistikasi va CI-friendly regression gate yaratish; M6 baseline bilan solishtirish, CPU-only (`size_vram=0`) invariantini tekshirish va natijalarni JSON/Markdown evidence sifatida saqlash.

## 2. Pre-flight

- Repository: branch `main`, HEAD `debe666`; mission boshida porcelain 703 (339 modified, 364 untracked, 0 staged; 1 ta untracked `docs/master_blueprint_v1.0/` papkasi).
- Dependencies: `OJ-P1-M02` (direct-chat fast path) DONE, `OJ-P7-M01` (orchestration planner/coordinator) DONE.
- Oldingi mission `OJ-P9-M02` DONE; evidence `docs/master_blueprint_v1.0/evidence/OJ-P9-M02/20261222-204047/`.
- Mavjud `openjarvis/bench/*` (`_stats.compute_stats`, latency/throughput/energy), `cli/bench_cmd.py`, `observability/performance.py`, `orchestration/planner.py`, `tools/calculator.py`, `tools/browser.py`, `vision/capture.py`, `speech/kokoro_tts.py` o'qildi.
- Live before: API/GUI o'chirilgan; Ollama PID 21076 `/api/ps` `{"models":[]}`; wake PID 28932/17048 `openjarvis.cli wake assist --no-keep-awake`; config invariantlari `qwen3.5:4b`, `bm_george`, `faster-whisper`, memory enabled.
- Component probe: Kokoro TTS cold ~87.4 s (68444 bytes, `bm_george`); `capture_screen(include_ocr=True)` ~2.6 s (449332 bytes, OCR available, 53 qator); Playwright Chromium headless launch ~0.58 s.
- SSRF guard loopback'ni bloklashi sababli browser scenario `browser_navigate` tool'idan emas, Playwright Chromium'dan to'g'ridan-to'g'ri foydalanadi (SSRF guard chetlab o'tilmadi).

## 3. Implementation

1. Yangi `src/openjarvis/bench/perf_gate.py`:
   - `SCENARIOS = (direct, sse, planner_tool, voice_synthetic, browser, vision)`, `MISSION_ID="OJ-P12-M01"`, `SCHEMA_VERSION=1`.
   - `M6_BASELINE_MS`: direct 215, sse 5717, planner_tool 99068, voice_synthetic 21516, browser `None`, vision 129750 ms.
   - `DEFAULT_THRESHOLDS_MS` (P95 budget): direct 30000, sse 20000, planner_tool 180000, voice_synthetic 60000, browser 15000, vision 180000 ms; `load_thresholds()` JSON mapping yoki `{"thresholds": {...}}`, noto'g'ri qiymatlarda `ValueError`.
   - `measure_callable(fn, samples, warmup)`: `time.perf_counter`, warmup alohida, xatolar yashirilmaydi (`errors`, `warmup_errors`), prompt/completion token yig'iladi.
   - `_latency_stats`: P50/P95 (linear interpolation), mean/min/max.
   - `evaluate_gate(results, thresholds, scenarios=...)`: errors/no samples, missing scenario, P95 > budget -> failure; subset run `partial: true` va `evaluated_scenarios` bilan belgilanadi.
   - `probe_ollama_ps(base_url)`: read-only `/api/ps`; unreachable bo'lsa honest `reachable: false, error, all_cpu_only: null`.
   - `run_benchmark`: conditions (mode, model, host/platform/python, cpu_count, RAM, config SHA-256/mtime — content emas, git branch/HEAD, `/api/ps` before/after); `/api/ps` dagi model `size_vram != 0` bo'lsa gate `vram_offload_detected` bilan FAIL (CPU-only invariant).
   - Live runners:
     - `direct`: real Ollama `POST /api/generate` (`qwen3.5:4b`, `num_gpu: 0`, prompt `Reply with only: ok`, stream false).
     - `sse`: real API `POST /v1/chat/completions` (`stream: true`), SSE chunk'lari oxirigacha o'qiladi.
     - `planner_tool`: `parse_plan` (calculator step) + `CalculatorTool().execute(expression="6*7")` -> 42.0; model chaqirilmaydi (`model_invoked: false`).
     - `voice_synthetic`: Kokoro TTS `bm_george` `"Okay."` sintezi; warmup cold model yuklashni qamraydi.
     - `browser`: Playwright Chromium headless, lokal fixture HTTP server (127.0.0.1 ephemeral) `page.goto(..., wait_until="load")` + `inner_text("body")`; browser bir marta ishga tushiriladi (warmup), keyin sahifa navigatsiyasi o'lchanadi.
     - `vision`: real `capture_screen(include_ocr=True, include_windows=False)`; `simulated` bo'lsa xato.
   - Simulated runners: deterministik mahalliy ish yuki, har bir natijada `simulated: true` va conditions'da model/browser/OCR/TTS chaqirilmagani yozilgan.
   - `render_markdown` va `write_artifacts(result, json_path, markdown_path)`; xato matnlari `redact_text` bilan sanitized.
2. `src/openjarvis/cli/bench_cmd.py` - `jarvis bench perf`:
   - Optionlar: `--mode live|simulated` (default live), `--samples` (1..100, default 5), `--warmup` (0..100, default 1), `--scenarios`, `--model` (config default, fallback `qwen3.5:4b`), `--api-base`, `--ollama-base`, `--thresholds`, `-o/--output`, `--markdown`, `--json`.
   - Rich summary table yoki `--json`; gate PASS bo'lmasa exit code 1.
3. Yangi `tests/bench/test_perf_gate.py` (19 test): measure_callable, evaluate_gate (pass/over-budget/errors/missing), simulated schema + partial subset + budget failure + VRAM offload guard + invalid args, thresholds loading/validation, artifacts JSON/Markdown, live planner runner, honest `/api/ps` failure, CLI JSON/table/threshold exit 1. Testlarda `/api/ps` stub qilingan (tezlik uchun), faqat probe testi real unreachable portni tekshiradi.

## 4. Verification

### 4.1 Live benchmark (2 runs, API PID 6416 vaqtincha, port 8000)

Command:
```text
.venv\Scripts\python.exe -X utf8 -m openjarvis.cli bench perf --mode live --samples 5 --warmup 1 \
  --model qwen3.5:4b --api-base http://127.0.0.1:8000 --ollama-base http://127.0.0.1:11434 \
  --output <ev>\run{N}.json --markdown <ev>\run{N}.md
```

| Scenario | Run1 P50 / P95 (ms) | Run2 P50 / P95 (ms) | ΔP95 | Budget (ms) | M6 baseline (ms) | Status |
|---|---:|---:|---:|---:|---:|---|
| direct | 12151.8 / 14734.6 | 10151.4 / 10866.9 | -26.2% | 30000 | 215 | PASS |
| sse | 5173.5 / 16108.0 | 3634.5 / 5207.9 | -67.7% | 20000 | 5717 | PASS |
| planner_tool | 0.018 / 0.086 | 0.037 / 0.104 | +20.9% | 180000 | 99068 | PASS |
| voice_synthetic | 544.1 / 612.9 | 594.2 / 683.3 | +11.5% | 60000 | 21516 | PASS |
| browser | 29.3 / 39.7 | 30.1 / 34.1 | -14.1% | 15000 | — (M6 yo'q) | PASS |
| vision | 1298.8 / 1523.5 | 1342.0 / 1603.5 | +5.2% | 180000 | 129750 | PASS |

- Run duration: run1 **211.9 s**, run2 **161.1 s**; ikkala run: 0 errors, 6/6 PASS, gate **PASS**.
- Warmup (cold) ms: run1 direct 17005, sse 27415, planner 8.5, voice 53274.5, browser 1532.4, vision 1595.9.
- Tokens: direct prompt 15 / completion 143; sse API SSE chunk'larida usage bermagani uchun 0/0 (o'lchanmagan); qolgan komponent scenario'larda model yo'q (`null`).

### 4.2 M6 baseline bilan halol taqqoslash

- `direct` M6 215 ms — M6'dagi qisqa fast-path o'lchovi; ushbu benchmark to'liq CPU-only Ollama `/api/generate` (production context 16384, `num_gpu: 0`) ni o'lchaydi, shuning uchun P95 ~10.9–14.7 s. Budget 30 s cold/CPU xatti-harakatini hisobga oladi.
- `sse` M6 5.717 s API SSE trivial bilan bir xil shaklda; run1 P95 16.1 s (budget 20 s ning 80%) CPU model javob vaqtidagi varians tufayli; run2 5.2 s.
- `planner_tool` M6 99.068 s to'liq API calculator tool (model + plan) o'lchovi; ushbu scenario faqat `parse_plan` + `CalculatorTool` komponentini o'lchaydi (model chaqirilmaydi), shuning uchun sub-ms.
- `voice_synthetic` M6 21.516 s to'liq wake+STT+LLM+TTS+playback loop; ushbu scenario Kokoro TTS (`bm_george`) warm sintezini o'lchaydi (cold yuklash warmup'da ~53 s).
- `browser` M6'da latency baseline yo'q (`null`); scenario Playwright Chromium bilan lokal fixture sahifaga warm navigatsiyani o'lchaydi (~30 ms; cold launch warmup'da ~1.5 s).
- `vision` M6 129.75 s screen VLM QA (sekin CPU); ushbu scenario real screen capture + OCR komponentini o'lchaydi (~1.3–1.6 s), VLM tahlilini emas.

### 4.3 Gate va CPU-only invariant

- `/api/ps` run1 va run2 dan keyin: `{"name":"qwen3.5:4b","size_vram":0,"size":3661616904}`, `all_cpu_only: true`, `size_vram: 0`; post-stop: `context_length: 16384`, `size_vram: 0`.
- Config `C:\Users\i7\.openjarvis\config.toml` SHA-256 preflight = after runs = `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`; mtime `2026-12-22T12:13:39.933544+00:00`; bytes 1352.
- Gate FAIL shartlari testlangan: P95 > budget, errors/no samples, missing scenario (full evaluation), `/api/ps` `size_vram != 0`, CLI exit 1.

### 4.4 Test va lint

| Tekshiruv | Natija |
|---|---|
| `pytest tests/bench/test_perf_gate.py -q` | **19 passed** (6.98 s) |
| `pytest tests/bench tests/cli/test_bench_cmd.py tests/cli/test_bench_skills_command.py tests/observability tests/server/test_routes.py -q` | **295 passed** (27.36 s) |
| `ruff check src/openjarvis/bench/perf_gate.py src/openjarvis/cli/bench_cmd.py tests/bench/test_perf_gate.py` | **All checks passed!** |
| `py_compile` changed python files | rc 0 |

### 4.5 Halol chetlanishlar / risklar

- Birinchi live urinish (`run1_initial_failed.*`) FAIL bo'ldi: benchmark assertion `calculator.content == "42"` deb kutgan, tool `"42.0"` qaytargan. Assertion `float(value) == 42.0` ga tuzatildi va regression test qo'shildi (`test_planner_tool_runner_executes_plan_and_calculator`). Muvaffaqiyatsiz urinish o'chirilmadi, evidence'da saqlangan.
- Scenario'larning bir qismi komponent-darajasida (planner_tool, voice_synthetic, browser, vision) — end-to-end model loop emas; conditions'da aniq yozilgan.
- `voice_synthetic` warm o'lchovi TTS model yuklangandan keyin; cold yuklash (~53–87 s) warmup'da qayd etiladi va budget'ga kirmaydi.
- `sse` run1 P95 16.1 s budget 20 s ning 80% ida; CPU-only 4B model variansiga sezgir, kelajakda CI reproducibility uchun kuzatish kerak.
- Runlar orasida Ollama modeli yuklangan holda qoldi (`size_vram=0`, CPU-only); bu config invariantini buzmaydi.

## 5. Files changed by this mission

Source/tests:
- `src/openjarvis/bench/perf_gate.py` (yangi)
- `src/openjarvis/cli/bench_cmd.py` (`bench perf` qo'shildi)
- `tests/bench/test_perf_gate.py` (yangi)

Docs/evidence:
- `docs/master_blueprint_v1.0/evidence/OJ-P12-M01/20261222-211031/` — `preflight.json`, `run1.json`, `run1.md`, `run1_console.txt`, `run2.json`, `run2.md`, `run2_console.txt`, `run1_initial_failed.json/.md/_console.txt`, `run_comparison.json`, `post_stop.json`, `thresholds.json`, `test-output-targeted.txt`, `test-output-regression.txt`, `ruff.txt`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `final_validation.json`, `bp_render_checks.json`.
- `docs/master_blueprint_v1.0/OPENJARVIS_MISSION_TRACKER.md`, `OPENJARVIS_CURRENT_STATE.md`, `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`, `OPENJARVIS_MASTER_CHANGELOG.md`, `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md`, `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.pdf`.

## 6. Runtime va rollback

- Vaqtinchalik API (PID 6416) to'xtatildi; 8000/5173 portlar yopiq; Ollama PID 21076 va wake PID 28932 (`--no-keep-awake`) ishlashda; config o'zgarmagan.
- Git: staged 0; yangi 2 ta untracked fayl qo'shildi (`perf_gate.py`, `test_perf_gate.py`), porcelain 703 -> 705; destructive Git buyruqlari ishlatilmadi.
- Rollback: `src/openjarvis/bench/perf_gate.py` va `tests/bench/test_perf_gate.py` ni o'chirish, `bench_cmd.py` dagi `perf` komandasini olib tashlash; evidence fayllarini o'chirish xavfsiz; runtime/config o'zgarishlari yo'q.
