# OJ-P5-M02 - Mission Report (Vision latency & reliability hardening)

**Mission ID:** OJ-P5-M02 · **Phase:** Phase 5 · **Status:** DONE · **Sana:** 2026-12-23

**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P5-M02/20261223-080609/`

## 1. Pre-flight va dependency

- Dependencies: `OJ-P5-M01` DONE (tracker/blueprint; alohida evidence papkasi `docs/master_blueprint_v1.0/evidence/` da mavjud emas — halol qayd), `OJ-P12-M01` DONE (`docs/master_blueprint_v1.0/evidence/OJ-P12-M01/20261222-211031/`, vision component P50/P95 1298.8/1523.5 ms, M6 baseline 129750 ms).
- Oldingi mission: `OJ-P11-M02` DONE (`evidence/OJ-P11-M02/20261223-115919/`).
- Git preflight: branch `main`, HEAD `debe66644223943788c843e1c5341b3e421c9f10`, 712 porcelain entry (341 modified, 371 untracked, 0 staged); mission yakunida 712 (341 modified, 371 untracked, 0 staged): +6 modified (`tools/desktop.py`, `vision/capture.py`, `vision/ocr.py`, `vision/service.py`, `tools/vision_tools.py`, `cli/vision_cmd.py`), +1 untracked test (`tests/vision/test_latency_reliability.py`) va evidence papkasi; destructive Git buyruqlari ishlatilmadi.
- Config SHA-256: `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bayt, o'zgarmagan); Ollama `/api/ps` → `{"models":[]}` (model yuklanmagan, yangi model yuklanmadi); credential o'qilmadi/chiqarilmadi.
- Preflight topilmalari (`preflight.json`): `capture_screen()` da region/crop yo'q; OCR normalization'da confidence yo'q; `VisionService.analyze()` da timeout/retry yo'q; natijada latency trace timings yo'q; CLI/tool'da `--region`/`--ocr-first`/`--timeout` yo'q.

## 2. Bajarilgan ishlar

1. **Region crop API:** `src/openjarvis/vision/capture.py` — `parse_region` (tuple/list/dict/`"x,y,w,h"` string; bool/float, bo'sh o'lcham va `>20000` rad), `region_to_dict`, `MAX_REGION_DIMENSION=20000`, `capture_screen(region=...)` faqat so'ralgan minimal maydonni capture qiladi, metadata `region_requested` va backend-reported/clamped `region`. `src/openjarvis/tools/desktop.py` — `DesktopBackend.capture(..., region=None)`, `WindowsDesktopBackend` virtual bounds clamp, `CopyFromScreen($srcX, $srcY, ...)`, OCR bounds offseti, payload `region`; invalid input → `DesktopBackendError("invalid_input", ...)`.
2. **OCR confidence:** `src/openjarvis/vision/ocr.py` — `heuristic_ocr_confidence` (≥24 belgi va ≥2 qator → 0.9; ≥12 → 0.8; ≥4 → 0.6; aks holda 0.35; bo'sh → 0.0), `normalize_ocr` `confidence` maydoni (0.0–1.0 clamp, NaN/non-numeric fallback, explicit override), `ocr_confidence`.
3. **OCR-first, timeout va bounded retry:** `src/openjarvis/vision/service.py` — `VisionTimeoutError`; `DEFAULT_TIMEOUT_SECONDS=180.0`, `MAX_TIMEOUT_SECONDS=1800.0`, `timeout` 0.1–1800 s; `DEFAULT_MIN_OCR_CONFIDENCE=0.6`; `MAX_RETRIES=2`, `retries` clamp 0..2; `_call_provider_with_timeout` (ThreadPoolExecutor); umumiy deadline (`remaining(stage)` capture'dan keyin ham tekshiriladi); OCR-first — confidence yetarli bo'lsa model chaqirilmaydi, past confidence yoki `available=false` da modelga fallback + warning; retry faqat `VisionInferenceError` uchun (timeout qayta urinilmaydi); `VisionObservationResult.timings` (`capture_ms`, `ocr_ms`, `model_ms`, `model_attempts`, `ocr_first`, `total_ms`).
4. **CLI va tool wiring:** `src/openjarvis/cli/vision_cmd.py` — `--region` (faqat `--screen`), `--ocr-first`, `--timeout`; `src/openjarvis/tools/vision_tools.py` — `region`/`ocr_first`, invalid region → `failure_category="invalid_input"`, timeout → `failure_category="timeout"`, metadata `timings`.
5. **Testlar:** yangi `tests/vision/test_latency_reliability.py` — 39 test (region parse/validation va backend script wiring, OCR confidence heuristic/override, OCR-first routing/fallback warning, timeout error model va capture stage, bounded retry, timings, CLI/tool passthrough/error category).
6. **Probe:** `probe_vision_latency.py` — real `capture_screen` full vs 640×480 region (timing/metadata only; screenshot/OCR matni saqlanmadi), real OCR confidence/lines, simulyatsiya qilingan OCR-first/timeout/bounded-retry provider; natijalar `vision_benchmark.json`, `probe_result.json`, `probe.log`.

## 3. Acceptance natijasi

| # | Criterion | Natija |
|---:|---|---|
| 1 | Region crop + validation + clamp | PASS (real 640×480 capture; invalid rad) |
| 2 | OCR confidence 0.0–1.0 | PASS (real 0.9 / 15 lines; override/heuristic) |
| 3 | OCR-first model chaqirmasdan + fallback warning | PASS (simulated provider calls=0; fallback) |
| 4 | Timeout aniq error + bounded retry (max 2) | PASS (simulated; 140 ms / calls=1; retry 3 calls) |
| 5 | Trace timings | PASS |
| 6 | CLI/tool passthrough | PASS |
| 7 | Testlar 0 failed | PASS (39 targeted, 136 regression, 97 baseline; ruff/py_compile) |
| 8 | Latency budjeti / chetlanish | PASS (real lokal komponentlar ≤120 s; M6 129.75 s +8.13% hujjatlashtirilgan; VLM live QA NOT VERIFIED) |
| 9 | Probe 11/11 check | PASS (`PROBE_OK`) |
| 10 | Config preserved | PASS (SHA-256 o'zgarmagan) |
| 11 | Docs/tracker/PDF | PASS (91.00%, PDF 74 sahifa) |

Batafsil: `acceptance.md`, `probe_result.json` (`probe_ok=true`, 11/11 check), `vision_benchmark.json`.

## 4. Test va probe natijalari

- Existing vision baseline: **97 passed** (14.75 s, `pytest_before_existing.txt`).
- **No fail-before:** yangi testlar implementation bilan birga yozilgan; red→green bosqichi alohida evidence qilinmagan (halol qayd).
- Targeted (`tests/vision/test_latency_reliability.py`): **39 passed** (10.94 s, `pytest_targeted.txt`).
- Vision regression (`tests/vision tests/test_vision_system.py tests/cli/test_ask_vision.py tests/tools/test_open_app_and_screen_vision.py tests/speech/test_vision_intent.py tests/test_vision.py`): **136 passed** (25.92 s, `pytest_vision_regression.txt`).
- Ruff (touched files, `--ignore E501` — loyiha konvensiyasi, embedded PowerShell/CLI help stringlari uchun): `All checks passed!`; `py_compile` rc 0.
- Probe (`probe_vision_latency.py`): **PROBE_OK 11/11 check** —
  - real full virtual desktop capture runs `[3016.0, 1859.0, 1891.0]` ms (P50 1891.0, P95 3016.0);
  - real 640×480 region runs `[2219.0, 1140.0, 1485.0]` ms (P50 1485.0, P95 2219.0), metadata `region_requested == region == {x:0,y:0,width:640,height:480}`, `byte_length=749869`;
  - real OCR: `confidence=0.9`, `lines=15`, `language=en-US`, `text_persisted=false`;
  - simulated OCR-first: `provider="ocr-first"`, `provider_calls=0`, `timings.ocr_first=1`;
  - simulated slow provider (0.4 s delay, 0.12 s budget): `VisionTimeoutError`, elapsed 140 ms, `calls=1` (timeout retry qilinmaydi);
  - simulated bounded retry: recovered `calls=3` / `model_attempts=3`; exhausted `calls=3` despite `retries=99`.
- Target/chetlanish: CPU-only P95 budjet ≤120 s; real lokal komponentlar PASS; P12-M01 vision component P50/P95 1298.8/1523.5 ms; M6 baseline 129750.0 ms = **+8.13% (+9750 ms) hujjatlashtirilgan chetlanish**; VLM live QA **NOT VERIFIED** (Ollama `/api/ps` `{"models":[]}`).

## 5. Docs yangilanishi

- Blueprint: header keyingi mission `OJ-P8-M02`; §1.3 91.00% (90%), Phase 5 VERIFIED; §1.4; §4.2 Vision / OCR qatori; §12.1 P5 100% / 7.00, jami 91.00%; §12.2/§12.3; §13.1 P5-M02 DONE, P8-M02 NEXT; §13.14 P5-M02 DONE + verification/evidence; §13.20 P8-M02 NEXT; §14.3–14.5; §17.2 P5 100% / 7.00, jami 91.00%; §17.3 impact `91.00 + (8 × (100 − 50) / 100) = 95.00%`; §18 TD-11 (MITIGATED); §20.3–20.4; §22.8; FA-11.
- Tracker: P5-M02 DONE, P8-M02 NEXT; P5 100.00% / 7.00; jami **91.00%**; DONE=26, NEXT=1, READY=0, PLANNED=2; board, Phase 5/8 ledger, §5.1–5.2.
- Current State: weighted 91.00%, keyingi mission `OJ-P8-M02`, oxirgi mission P5-M02, git baseline 712 (341/371/0), "Vision latency holati (OJ-P5-M02 natijasi)" bo'limi, §8.6, B-13 yopildi, §12 qadamlar.
- Protocol: keyingi mission `OJ-P8-M02`, weighted 91.00% (DONE=26, NEXT=1, READY=0, PLANNED=2), §13 eslatmasi.
- Changelog: `## [1.0.0+OJ-P5-M02]` yozuvi qo'shildi.
- PDF qayta render (74 sahifa) va validate qilindi (`bp_render_checks.json`, `final_validation.json`).

## 6. Progress harakati

- P5: 50% → 100% (weighted 3.50 → 7.00); jami weighted **87.50% → 91.00%**.
- DONE 25 → 26, NEXT 1 (`OJ-P11-M02` → `OJ-P5-M02` → `OJ-P8-M02`), READY 0, PLANNED 3 → 2.
- Keyingi dependency-ready mission: `OJ-P8-M02` (Real-microphone acceptance, wake tuning & barge-in; `OJ-P8-M01`, `OJ-P9-M01` DONE; real mikrofon faqat egasi roziligi bilan).

## 7. Halol cheklovlar

- **VLM live QA NOT VERIFIED:** Ollama modeli yuklanmagan; model inference latency va OCR-first'ning real VLM bilan fallback'i live o'lchanmadi (simulyatsiya qilingan provider).
- **M6 CPU-only 129.75 s (+8.13%)** 120 s budjetdan hujjatlashtirilgan chetlanish; yangi model/GPU offload scope'dan tashqarida.
- Real capture/OCR kichik namuna (3+3+1 run), P95 = maksimum (konservativ); screenshot/OCR matni saqlanmadi.
- No fail-before; OCR confidence — deterministik heuristic yoki explicit override (kalibrlangan ehtimollik emas).
- `OJ-P5-M01` alohida evidence papkasi docs tree'da mavjud emas (oldingi missiondan meros).

## 8. Rollback

- `region` va `ocr_first` default o'chiq — oddiy capture→OCR→model yo'li saqlanadi.
- Kerak bo'lsa `src/openjarvis/vision/capture.py`, `ocr.py`, `service.py`, `tools/desktop.py`, `tools/vision_tools.py`, `cli/vision_cmd.py` o'zgarishlarini backup'dan tiklash va `tests/vision/test_latency_reliability.py` ni olib tashlash; config SHA-256 o'zgarmaganligi sababli runtime sozlamalari rollback talab qilmaydi.
