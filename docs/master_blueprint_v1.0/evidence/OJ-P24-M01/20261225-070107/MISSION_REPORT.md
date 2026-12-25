# OJ-P24-M01 - Mission report

- **Mission:** `OJ-P24-M01` - live local VLM image QA and latency (post-v1.0)
- **Date (UTC):** 2026-12-25
- **Status:** `DONE` (live acceptance PASS)
- **Decision label:** `LOCAL_VLM_LIVE_QA_ACCEPTED`
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P24-M01/20261225-070107/`

## Summary

Closed the `NOT VERIFIED` VLM live QA item left by `OJ-P5-M02` on the real
local Ollama vision path. No live `~/.openjarvis` config, database, or
observation store was written.

1. **Runtime:** Ollama at `127.0.0.1:11434`; installed models `qwen3.5:4b`
   (4.2B, Q4_K_M), `qwen3.5:9b` (9.0B), `qwen3.5:2b` (1.9B); all three report
   capabilities `completion, vision, tools, thinking`. Production default
   `intelligence.default_model = qwen3.5:4b`; the probe used a temp
   `OPENJARVIS_HOME` with a copy of the live config and a temp observation
   store, and requested the model with `strict_model=True`.
2. **Inputs:** two synthetic PNG images generated in-process (320x240):
   `red_circle.png` and `blue_square.png`. These are synthetic drawings, not
   real screenshots or camera frames.
3. **Real inference path:** `VisionService.analyze` via the CLI runtime
   resolver (`_resolve_runtime`), `include_ocr=False` for image QA runs,
   `temperature=0.0`, `max_tokens=64`, `timeout=600.0`, `retries=0`.

## Live results

| Run | Question | Expected | Answer | Correct | Wall ms | Model ms | Notes |
|---|---|---|---:|---:|---:|---:|---|
| cold color | color of the circle | `red` | `red` | yes | 29250 | 20031 | includes cold model load (`load_ms=13993`, `prefill_ms=3748`, `decode_ms=107`) |
| warm color 1 | color of the circle | `red` | `red` | yes | 500 | 422 | `load_ms=15`, `prefill_ms=174`, `decode_ms=132` |
| warm color 2 | color of the circle | `red` | `red` | yes | 688 | 391 | `load_ms=14`, `prefill_ms=155`, `decode_ms=107` |
| warm color 3 | color of the circle | `red` | `red` | yes | 390 | 312 | `load_ms=11`, `prefill_ms=139`, `decode_ms=92` |
| shape blue | shape shown in blue | `square` | `square` | yes | 3938 | 3860 | `prefill_ms=3660`, `decode_ms=94` |
| ocr-first fallback | color of the circle | `red` | `red` | yes | 1187 | 406 | OCR `confidence=0.00`, `total_lines=0`; warning `OCR-first fell back to the vision model: OCR confidence 0.00 below threshold 0.99`; `timings.ocr_first=0`; `ocr_ms=688` |

Warm color latency (n=3): values `500, 688, 390` ms; P50 `500` ms;
conservative P95 = max observed `688` ms (same small-sample convention as the
OJ-P5-M02 benchmark).

- **Model identity:** `provider="model"`, `model.requested_model="qwen3.5:4b"`,
  `actual_model="qwen3.5:4b"`, `model_identity_source="provider"`,
  `model.engine="ollama"`, `fallback_events=[]`, `model_attempts=1`.
- **Ollama placement:** `/api/ps` before the runs was `{"models": []}`. After
  the cold run and after the final run it reported `qwen3.5:4b` loaded
  (`size=3661616904`, `context_length=16384`, `runner="llamacpp"`,
  `size_vram=0`). The live model therefore ran CPU-only with no GPU offload
  observed; GPU offload was not enabled or verified.
- **Config integrity:** live config SHA-256
  `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`
  before and after the probe (`config_sha256_before == config_sha256_after`).
- **Previous baseline context:** OJ-P5-M02 recorded VLM live QA as
  `NOT VERIFIED` because no model was loaded and the prior cold CPU QA was
  ~129.75 s. This run measured a cold wall time of 29.25 s and warm P50 of
  500 ms under the same CPU-only placement on this host.

## Limits

- Two synthetic images with two simple questions (color/shape); this is a live
  smoke/QA probe, not a broad VLM quality benchmark.
- Single host, single model, CPU-only (`size_vram=0`); GPU offload and other
  models (`qwen3.5:2b`, `qwen3.5:9b`) were not benchmarked.
- Warm sample size is 3 runs, so P95 is reported as the observed maximum.
- OCR-first fallback was verified with a no-text synthetic image and a high
  threshold (0.99); real screenshot OCR confidence behavior remains covered by
  the existing OCR/vision tests and OJ-P5-M02 evidence.

## Files in this repository changed by OJ-P24-M01

- `docs/master_blueprint_v1.0/evidence/OJ-P24-M01/20261225-070107/`:
  - `live_vlm_qa.json` - full probe output (answers, model identity, timings,
    `/api/ps` snapshots, log, config SHA before/after)
  - `probe_vlm_live.py` - probe script used for the run
  - `acceptance.md`
  - `MISSION_REPORT.md`
- `docs/architecture/vision.md` - replaced the stale "no local vision model or
  live inference was verified" boundary with the post-v1.0 live verification
  result.
- `docs/master_blueprint_v1.0/POST_V1_0_STATUS.md` - new post-v1.0 status
  summary (see below).

Active v1.0 blueprint/tracker/state/protocol, `OJ-P13-M02` fixed-point
evidence, live `~/.openjarvis` config/DB, and the dirty working-tree items
(`frontend/tsconfig.tsbuildinfo`, `uploads/`) were left unchanged.
