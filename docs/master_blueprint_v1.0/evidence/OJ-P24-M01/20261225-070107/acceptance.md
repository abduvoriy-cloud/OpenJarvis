# OJ-P24-M01 - Acceptance (live local VLM image QA and latency)

- **Mission:** `OJ-P24-M01` (post-v1.0)
- **Date (UTC):** 2026-12-25
- **Status:** `DONE` - live acceptance PASS
- **Decision label:** `LOCAL_VLM_LIVE_QA_ACCEPTED`
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P24-M01/20261225-070107/`

**Scope:** real local vision-model inference through `VisionService` on the
production default local model `qwen3.5:4b` (Ollama), using a temp
`OPENJARVIS_HOME` and temp observation store. Synthetic images only; no live
home writes, no model pull, no config change.

| # | Acceptance criterion | Expected | Observed | Result | Evidence |
|---:|---|---|---|---|---|
| 1 | Local vision model available and positively capability-verified | installed model with `vision` capability | `qwen3.5:4b` (4.2B, Q4_K_M) reports `completion, vision, tools, thinking` | PASS | `live_vlm_qa.json` -> `ollama_models` |
| 2 | Real model call through `VisionService` (not simulated/OCR-only) | `provider="model"`, `model_attempts>=1` | `provider="model"`, `model_attempts=1`, `fallback_events=[]` on every model run | PASS | `live_vlm_qa.json` -> `runs.*` |
| 3 | Transparent model identity | `actual_model` from provider | `requested_model="qwen3.5:4b"`, `actual_model="qwen3.5:4b"`, `model_identity_source="provider"` | PASS | `live_vlm_qa.json` -> `runs.cold_color.model` |
| 4 | Cold color QA correct | answer contains `red` | `red`, wall `29250` ms (`model_ms=20031`, `load_ms=13993`) | PASS | `live_vlm_qa.json` -> `runs.cold_color` |
| 5 | Warm color QA correct and measured | answer contains `red`, 3 runs | `red`, `red`, `red`; wall `500/688/390` ms; P50 `500`, max `688` | PASS | `live_vlm_qa.json` -> `runs.warm_color`, `warm_stats_ms` |
| 6 | Second image/question correct (shape) | answer contains `square` | `square`, wall `3938` ms (`model_ms=3860`) | PASS | `live_vlm_qa.json` -> `runs.shape_blue` |
| 7 | Real OCR-first fallback to VLM with warning | OCR low confidence -> fallback warning + model answer | OCR `confidence=0.00` (`total_lines=0`), warning `OCR-first fell back to the vision model: OCR confidence 0.00 below threshold 0.99`, `timings.ocr_first=0`, answer `red`, wall `1187` ms (`ocr_ms=688`, `model_ms=406`) | PASS | `live_vlm_qa.json` -> `ocr_first_fallback` |
| 8 | Model placement recorded | `/api/ps` before/after snapshots | before `{"models": []}`; after `qwen3.5:4b` loaded, `size=3661616904`, `size_vram=0` (CPU-only, no GPU offload) | PASS | `live_vlm_qa.json` -> `ps_before`, `ps_after_cold`, `ps_after` |
| 9 | Live config untouched | SHA-256 unchanged | `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` before and after | PASS | `live_vlm_qa.json` -> `config_sha256_before/after` |
| 10 | Evidence is honest about limits | limits recorded | synthetic images, 2 simple questions, n=3 warm runs, single host, CPU-only; no GPU/other model benchmark | PASS | `MISSION_REPORT.md` -> Limits |

## Notes

- The `OJ-P5-M02` evidence and active v1.0 documents were not modified; this
  mission adds post-v1.0 evidence only.
- `docs/architecture/vision.md` was updated to replace the stale "no live
  vision inference was verified" boundary bullet with this result.
- The probe script is kept in the evidence directory for reproducibility; it
  uses a temp home copy and never writes the live `~/.openjarvis` tree.
