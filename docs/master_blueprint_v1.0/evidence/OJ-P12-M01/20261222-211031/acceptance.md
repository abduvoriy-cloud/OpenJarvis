# Acceptance - OJ-P12-M01

**Mission:** `OJ-P12-M01` - Performance baseline, P95 & regression gate
**Phase:** Phase 12 · **Status:** DONE · **Priority:** High
**Timestamp:** 2026-12-22 · `20261222-211031`
**Result:** **PASS**

| Acceptance criterion | Natija | Dalil |
|---|---|---|
| Har scenario uchun P50/P95 va sharoit qayd etilgan | PASS - 6 scenario (`direct`, `sse`, `planner_tool`, `voice_synthetic`, `browser`, `vision`), har biri 5 sample + 1 warmup; P50/P95/mean/min/max, prompt/completion token (mavjud bo'lsa), component/conditions, RAM, config SHA-256/mtime, git HEAD, `/api/ps` before/after | `run1.json`; `run2.json`; `run1.md`; `run2.md` |
| Baseline M6 raqamlari bilan solishtirilgan | PASS - `baseline_m6_ms` har scenarioda saqlanadi: direct 215, sse 5717, planner_tool 99068, voice_synthetic 21516, browser `null` (M6 yo'q), vision 129750; farq va scenario ta'riflari `MISSION_REPORT.md` 4-bo'limda halol izohlangan | `run1.json`; `run2.json`; `run_comparison.json` |
| VRAM 0 (`size_vram=0`) | PASS - run1/run2 dan keyin `/api/ps`: `qwen3.5:4b`, `size_vram=0`, `all_cpu_only=true`; gate `size_vram != 0` bo'lsa `vram_offload_detected` bilan FAIL bo'ladi | `run_comparison.json`; `post_stop.json`; `test_vram_offload_fails_gate` |
| Regression threshold ishlaydi | PASS - default P95 budget'lar (30000/20000/180000/60000/15000/180000 ms) va `--thresholds` JSON; P95 over budget, errors/no samples, missing scenario, VRAM offload -> gate FAIL va CLI exit 1 | `test_threshold_failure_exits_nonzero`; `test_fails_on_p95_over_budget`; `test_vram_offload_fails_gate`; `thresholds.json` |
| Natijalar takrorlanadi | PASS - 2 live run ketma-ket: run1 211.9 s, run2 161.1 s, ikkalasi gate PASS, 0 errors; P95 farqlari: direct -26.2%, sse -67.7%, planner_tool +20.9% (sub-ms), voice_synthetic +11.5%, browser -14.1%, vision +5.2% | `run1.json`; `run2.json`; `run_comparison.json` |
| JSON + Markdown natija | PASS - `--output` JSON, `--markdown` summary; schema `schema_version=1`, `mission=OJ-P12-M01`; simulated mode `simulated: true` bilan aniq belgilanadi | `run1.json`; `run1.md`; `run2.json`; `run2.md`; `test_write_json_and_markdown` |
| Config timestamp/hash va invariantlar | PASS - config SHA-256 `ebb76273...847748` va mtime `2026-12-22T12:13:39.933544+00:00` preflight/after bir xil; `qwen3.5:4b`, `bm_george`, `faster-whisper`, memory enabled o'zgarmagan | `preflight.json`; `run_comparison.json`; `post_stop.json` |
| Testlar 0 failed | PASS - targeted 19 passed; regression subset (bench + CLI bench + observability + server routes) 295 passed; `ruff` All checks passed; `py_compile` rc 0 | `test-output-targeted.txt`; `test-output-regression.txt`; `ruff.txt` |
| Honest reporting | PASS - birinchi live urinish benchmark assertion xatosi (`'42.0'` vs `'42'`) sababli FAIL bo'ldi va `run1_initial_failed.*` sifatida saqlangan; komponent-darajasidagi scenario'lar (planner/voice/browser/vision) end-to-end deb ko'rsatilmagan | `run1_initial_failed.json`; `run1_initial_failed.md`; `run1_initial_failed_console.txt`; `MISSION_REPORT.md` |
| Runtime tozaligi | PASS - vaqtinchalik API PID 6416 to'xtatildi, port 8000/5173 yopiq; Ollama 21076 va wake 28932 (`--no-keep-awake`) ishlashda; `config.toml` o'zgarmagan | `preflight.json`; `post_stop.json` |

**Xulosa:** mission acceptance gate'i PASS. `OJ-P12-M01` DONE.
