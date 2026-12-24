# GPU Offload: Qwen3.5 2B / 4B / 9B on a 4 GB RTX 2050

Phase 13. Measured on the same MSI Thin 15 development laptop as Phase 12,
against the same live Ollama server, using a standalone harness in scratch space.
**No production source was modified, no routing changed, and no persistent Ollama
configuration was altered.** Every offload setting below was applied per request
and expired with the request.

This document answers one question from Phase 12: *does the spare VRAM on this
card actually buy speed, and can the 9B be stopped from eating system RAM?*

The short answer is yes to both, and the cause of the waste was not a VRAM limit
at all — it was a broken memory probe inside Ollama's auto-fit.

---

## Scope and constraints

| Constraint | How it was honoured |
|---|---|
| Do not modify production routing | Harness talks to `http://127.0.0.1:11434` directly; routing is untouched |
| Do not change persistent Ollama configuration | No `OLLAMA_*` variable set, no Modelfile written, no server restart |
| Use temporary/test-only settings | `num_gpu` passed in the request `options` only; expires with the request |
| Do not download models | No `ollama pull` was run |
| Do not delete models or data | 2B, 4B and 9B all still installed; Phase 12 artifacts untouched |
| Avoid exhausting system RAM | One model resident at a time; every run unloaded before the next |
| Do not run large models concurrently | `keep_alive: 0` + `/api/ps` polling between every measurement |
| Do not modify security or approval policy | No file under `src/` was edited |
| Do not commit, push, reset, clean or revert | No Git write command was run |
| Preserve Phase 12 results | All `p12_*.json` retain their original timestamps |

---

## 1. Root cause: the probe, not the card

Phase 12 saw ~2500 MB VRAM in use on a 4096 MB card while models spilled 1.3–5.1 GB
into system RAM, and the split moved between cold starts. The server log explains
both symptoms:

```
level=WARN msg="llama-server GPU discovery watchdog timed out" error="context deadline exceeded"
level=WARN msg="unable to refresh free memory, using old values"
common_params_fit_impl:   - CUDA0 (NVIDIA GeForce RTX 2050):  3 layers
```

Ollama's own GPU memory probe times out on this machine. Auto-fit then either
reuses a **stale** free-memory figure or gives up conservatively, and the layer
count it lands on is a product of that failure. The same model on the same card
produced 15/25 in one session and 3/33 in another.

So the under-allocation is **a measurement failure inside the fitter**, not a
capacity limit. Three independent facts confirm it:

- Full offload fits: 4B at 33/33 uses **3935 MB of 4096**, no OOM.
  *(Phase 13 measurement; for production the 4B is superseded by the
  2026-12-18 addendum and runs CPU-only, `num_gpu=0`.)*
- Idle VRAM is **0 MiB used / 3962 free** — the desktop renders on the iGPU, so
  the discrete card is almost entirely available.
- Setting the layer count explicitly never once failed across 42 cold starts.

---

## 2. Offload controls in this Ollama version (0.40.22)

| Control | Status | Verdict |
|---|---|---|
| `options.num_gpu` on `/api/chat` | Supported, verified | **Used for every experiment** |
| `PARAMETER num_gpu` in a Modelfile | Supported | Rejected — would write persistent state |
| `OLLAMA_NUM_GPU` server variable | **Absent** from this build's env config | Not available |
| Auto-fit (`common_fit_params`) | Present but its probe times out | Unreliable here |

The per-request option is what the "temporary/test-only" constraint asked for.
It is applied to the request and discarded, and each measurement begins with an
explicit unload so no setting leaks into the next.

The production engine already forwards this field —
`payload["options"]["num_gpu"]` is set whenever the caller passes `num_gpu`
(`src/openjarvis/engine/ollama.py`), and the chat CLI exposes `--num-gpu`. No
engine change is needed to *use* the results below; what is missing is a
per-model default, which is exactly the routing decision this phase does not make.

**Verified end-to-end, not just read from source.** Calling the unmodified
`OllamaEngine.generate(..., num_gpu=25)` on the 2B produced:

```
engine returned 22 chars in 10.3s
log layers: 25/25
api/ps: {'size_gb': 2.6, 'size_vram_gb': 2.6}
RESULT: PASS - engine request produced 25 layers, expected 25
```

`size_vram_gb` equal to `size_gb` means the model was **fully resident in VRAM**
through the production path. The recommendation is therefore actionable by passing
one existing keyword argument — the work that remains is deciding where the value
comes from, which is a routing design question, not an engine limitation.

---

## 3. Method

One shared decode prompt for every configuration, so only the layer count varies.

| Parameter | Value |
|---|---|
| Decode prompt | "Explain how a refrigerator keeps food cold" (300-token budget) |
| Cold prompt | "Name three primary colours" (40-token budget) |
| `num_ctx` | 16384 (production default) |
| `temperature` / `seed` | 0.0 / 42 |
| `think` | false (production default) |
| Cold starts per configuration | 3–4, each preceded by `keep_alive: 0` and a `/api/ps` drain |

Ground truth for the layer split is taken from Ollama's **own log**
(`offloaded N/M layers to GPU`), not from the value requested — an overshoot such
as `num_gpu=33` on a 25-layer model clamps to 25, and only the log shows that.

Configurations tested: **18** across the three models (3 `auto` plus 15 explicit
values), producing **42 cold starts** and **42 decode measurements**, with zero
errors.

---

## 4. Before and after

Phase 12 figures are historical context: they used `num_predict=400` and no fixed
seed. The same-session `auto` re-measurement is the fair control.

| Model | Phase 12 (auto) | Phase 13 auto, same session | Recommended | vs same-session auto |
|---|---|---|---|---|
| `qwen3.5:2b` | 27.01 tok/s | 26.27 tok/s (15/25) | **46.38 tok/s** (`num_gpu=25`) | **+77 %** |
| `qwen3.5:4b` | 16.70 tok/s | 11.56 tok/s (12/33) *range 8.93–14.04* | **33.45 tok/s** (`num_gpu=33`) *(Phase 13, historical — superseded 2026-12-18: production uses `num_gpu=0`, see Addendum)* | **+189 %** |
| `qwen3.5:9b` | 6.42 tok/s | 6.25 tok/s (3/33) | **10.36 tok/s** (`num_gpu=20`) | **+66 %** |

> **2026-12-18 note:** the `qwen3.5:4b` row is the Phase 13 GPU-state record.
> The production profile is `num_gpu=0` (CPU-only) since the Mission 6
> re-measurement; see **Addendum (2026-12-18)** below. The 2B and 9B rows are
> unchanged.

The 4B's auto control is the most damning single result: four cold starts at an
identical 12/33 split produced 8.93, 10.36, 12.77 and 14.04 tok/s. Leaving the
split to auto-fit does not just cost throughput, it makes latency unpredictable
by 57 % between runs.

Cold start and time-to-first-token improve with the same setting, because fewer
layers have to be staged into RAM before the first token:

| Model | Cold load, auto | Cold load, recommended | TTFT, auto | TTFT, recommended |
|---|---|---|---|---|
| 2B | 7.74 s | 4.41 s | 8.07 s | 4.56 s |
| 4B | 11.73 s | 5.15 s | 12.54 s | 5.32 s |
| 9B | 15.24 s | 13.34 s | 16.53 s | 14.02 s |

---

## 5. Every configuration tested

Decode is the median of all runs at that setting; VRAM and RAM are peaks.

| Model | Setting | Layers on GPU | Cold load s | TTFT s | Decode tok/s | VRAM MB | RAM GB | GPU % | CPU % |
|---|---|---|---|---|---|---|---|---|---|
| 2B | `auto` | 15/25 | 7.74 | 8.07 | 26.27 | 2507 | 12.03 | 42 | 69 |
| 2B | 12 | 12/25 | 4.97 | 5.29 | 23.99 | 1435 | 12.80 | 33 | 71 |
| 2B | 24 | 24/25 | 5.04 | 5.24 | 34.90 | 2223 | 12.08 | 76 | 75 |
| 2B | **25** | 25/25 | 4.41 | 4.56 | **46.38** | 3139 | 11.43 | 86 | 28 |
| 2B | 33 | 25/25 | 5.48 | 5.62 | 46.42 | 3139 | 11.26 | 84 | 28 |
| 4B | `auto` | 12/33 | 11.73 | 12.54 | 11.56 | 2521 | 13.36 | 32 | 80 |
| 4B | 24 | 24/33 | 5.62 | 5.99 | 19.64 | 2607 | 12.64 | 52 | 65 |
| 4B | 28 | 28/33 | 6.52 | 6.79 | 22.35 | 2893 | 12.32 | 65 | 63 |
| 4B | 31 | 31/33 | 4.08 | 4.30 | 24.66 | 3123 | 11.59 | 77 | 63 |
| 4B | 32 | 32/33 | 5.92 | 6.17 | 25.48 | 3191 | 12.73 | 82 | 66 |
| 4B | **33** † | 33/33 | 5.15 | 5.32 | **33.45** | 3935 | 12.08 | 86 | 26 |
| 9B | `auto` | 3/33 | 15.24 | 16.53 | 6.25 | 2497 | 15.52 | 26 | 65 |
| 9B | 12 | 12/33 | 13.97 | 14.88 | 7.86 | 2653 | 14.22 | 33 | 65 |
| 9B | 16 | 16/33 | 12.01 | 12.90 | 8.90 | 3209 | 13.55 | 34 | 68 |
| 9B | 18 | 18/33 | 12.37 | 13.13 | 9.98 | 3519 | 13.40 | 38 | 63 |
| 9B | **20** | 20/33 | 13.34 | 14.02 | **10.36** | 3759 | 13.58 | 42 | 66 |
| 9B | 21 | 21/33 | 12.75 | 13.56 | 10.50 | 3899 | 13.76 | 45 | 70 |
| 9B | 22 | 22/33 | 12.41 | 13.22 | 10.19 | 3931 | 13.74 | 46 | 74 |

† Phase 13 GPU-state sweep. The production `qwen3.5:4b` setting is `num_gpu=0`
since the 2026-12-18 Mission 6 re-measurement (see Addendum); the 4B rows in
this table remain the historical GPU sweep, not the current routing default.

`num_gpu=33` on the 2B is not a distinct configuration: the model has 25 layers
and Ollama clamps the request, so it repeats the 25 result (46.42 vs 46.38 tok/s
is run noise). Overshooting the layer count is safe, which is useful — a router
can send a single large value without knowing each model's depth.

---

## 6. The cliff at full offload

Speed does not scale evenly with layer count. On the 4B:

| Layers | 24 | 28 | 31 | 32 | 33 |
|---|---|---|---|---|---|
| tok/s | 19.64 | 22.35 | 24.66 | 25.48 | 33.45 |
| gain per layer | — | +0.68 | +0.77 | +0.82 | **+7.97** |

The last layer is worth roughly **ten** times the ones before it. The log shows
why: from the very first setting Ollama reports `offloading output layer to GPU`,
so the output projection is already on the card. When any transformer block
remains on the CPU, every token pays a host↔device round trip through that block,
and the whole decode loop is throttled to that hop rate. Move the last block and
the round trip disappears, so the entire pipeline runs at device speed.

The 2B shows the same step (+11.48 tok/s for its last layer). The 9B does not,
because at 20/33 eleven layers still live on the CPU — the round trip is there
regardless, and each additional layer only removes part of the work. That is why
its curve is smooth and its ceiling is low: **it cannot be made fully resident on
this card**, so it can never reach the cliff.

Consequence for tuning: on a model that fits, target full offload or accept the
penalty; intermediate values buy almost nothing near the top.

---

## 7. VRAM economics

Measured cost per resident layer, from the sweep points (least squares):

| Model | MB per layer | Fully resident | Headroom left |
|---|---|---|---|
| 2B (Q8_0) | ~131 | 3139 MB | 957 MB |
| 4B (Q4_K_M) | ~67 | 3935 MB | 161 MB |
| 9B (Q4_K_M) | ~78 | does not fit (21 max) | 197 MB at 21 |

The 2B's per-layer cost is high because it ships **Q8_0** — twice the bytes per
weight of the Q4_K_M 4B and 9B. Cross-model comparisons in this document are
therefore about placement, not quantization efficiency.

One measurement does not fit a per-layer model: the 4B jumps **744 MB** between
32/33 and 33/33, far more than one 67 MB layer. The fitter's own breakdown shows a
negative "unaccounted" column at the boundary, so the figure includes allocator
reserve rather than tensors alone. Reported as measured; the cause is not
established here.

---

## 8. System RAM: the 9B is the real problem

This was the Phase 12 safety question, and auto-fit is the worst possible answer.

| 9B setting | Layers | RAM peak GB | vs Phase 12 (14.8) | Decode tok/s |
|---|---|---|---|---|
| `auto` | 3/33 | **15.52** | **+0.72** | 6.25 |
| 12 | 12/33 | 14.22 | −0.58 | 7.86 |
| 16 | 16/33 | 13.55 | −1.25 | 8.90 |
| 18 | 18/33 | 13.40 | −1.40 | 9.98 |
| **20** | 20/33 | **13.58** | **−1.22** | **10.36** |
| 21 | 21/33 | 13.76 | −1.04 | 10.50 |
| 22 | 22/33 | 13.74 | −1.06 | 10.19 |

On a 15.7 GB machine, auto-fit's 9B reached **15.52 GB peak** — the machine's
entire usable RAM, and worse than Phase 12's already-alarming 14.8 GB. That is a
swapping configuration, not a slow one.

Setting 20 layers instead does three things at once: **1.94 GB less RAM**, 66 %
more throughput, and it leaves the layer count under our control instead of a
timed-out probe's. The 9B can be run on this laptop without RAM pressure, but
only if it is told how many layers to use.

---

## 9. Reproducibility

Every configuration pinned its VRAM to the same megabyte on every cold start, and
the recommended settings were tighter than auto-fit in both speed and stability.

| Model · setting | Cold starts | Layers each start | Decode tok/s | VRAM MB | RAM GB |
|---|---|---|---|---|---|
| 2B · auto | 4 | 15,15,15,15 | 25.48–27.55 | 2507 | 11.80–11.97 |
| 2B · 25 | 4 | 25,25,25,25 | **46.37–46.44** | 3139 | 11.23–11.35 |
| 4B · auto | 4 | 12,12,12,12 | **8.93–14.04** | 2521 | 12.87–13.27 |
| 4B · 32 | 4 | 32,32,32,32 | 25.39–25.66 | 3191 | 11.21–12.61 |
| 4B · 33 | 4 | 33,33,33,33 | 33.44–33.48 | 3935 | 11.42–11.94 |
| 9B · auto | 4 | 3,3,3,3 | 6.00–6.35 | 2497 | 14.39–15.52 |
| 9B · 18 | 4 | 18,18,18,18 | 9.51–10.07 | 3519 | 13.06–13.29 |
| 9B · 20 | 4 | 20,20,20,20 | 10.05–10.62 | 3759 | 12.82–13.15 |

Two things stand out. First, the layer split never varied **within** a setting —
all 42 loads landed on the requested count, so the instability Phase 12 saw comes
from auto-fit's decision, not from the runtime. Second, the 4B `auto` band
(8.93–14.04) is **57 % wide**, while 4B `33` is **0.1 % wide**.

The watchdog still fired during this phase — 1 of 4 `auto` loads for the 2B used
stale memory values, and 1 of 4 for 4B at 33/33. Explicit settings do not fix the
probe; they make its failure irrelevant, because the layer count is no longer its
decision.

---

## 10. Does more offload change the output?

Same prompt, `temperature 0`, `seed 42`, two runs per setting, so the comparison
distinguishes ordinary non-determinism from an offload effect.

The test compares each setting against itself as well as against auto, because
without the self-pair a difference cannot be attributed to offload.

| Model | Setting vs itself | auto vs recommended | Verdict |
|---|---|---|---|
| 2B | `25` identical; `auto` **differs at char 329** | differs at char 95 | Not usable — auto is not self-consistent |
| 4B | `auto` identical; `33` identical | differs at char 205 | Rephrasing of one clause, +3 tokens |
| 9B | `auto` identical; `20` identical | **identical**, 479 chars | Bit-identical |

What the divergences actually are:

- **9B**: the same 479-character answer, byte for byte, at 3/33 and 20/33.
- **4B**: "This fast transfer of energy **causes a stronger cooling sensation in
  your nerves**" becomes "This fast transfer of energy **triggers nerve endings
  that signal "cold" to your brain**". The clause changes, the explanation of
  thermal conductivity and perceived temperature does not.
- **2B**: auto and full offload phrase the opening differently ("allowing heat to
  transfer" vs "which causes heat to transfer"), but the 2B's **own auto setting
  is not reproducible run to run**, so no claim either way can rest on it.

No answer became wrong, and no answer changed its conclusion. That is the
expected result: offload moves the same weights to a different arithmetic unit,
and GPU and CPU kernels accumulate in a different order, which can send a greedy
decode down a different — but equally valid — token path. The practical lesson is
narrow: **exact-match regression tests are not a valid gate for this change**
except on the 9B. Where the setting matters, compare the answer's content.

---

## 11. Recommendation

**Never leave any of these three models on auto-fit.** It is the slowest option
for all three, it is erratic on the 4B, and on the 9B it chooses the one
configuration that exhausts system RAM.

| Model | Setting | Evidence | Result |
|---|---|---|---|
| `qwen3.5:2b` | **`num_gpu=25`** (all layers) | 4 cold starts, 46.37–46.44 tok/s | 3139 MB VRAM, 957 MB headroom, 11.4 GB RAM |
| `qwen3.5:4b` | **`num_gpu=0`** (CPU-only; changed 2026-12-18) | Phase 13 measured 33.44–33.48 tok/s at `num_gpu=33`; Mission 6 re-test: 3.4–3.9 GPU vs 10.7 CPU tok/s → CPU-only | 0 MB VRAM, 10.7 tok/s (Mission 6); Phase 13 `num_gpu=33` needed 3935 MB VRAM |
| `qwen3.5:9b` | **`num_gpu=20`** | 4 cold starts, 10.05–10.62 tok/s | 3759 MB VRAM, 337 MB headroom, 13.6 GB RAM |

> **2026-12-18 addendum:** the `qwen3.5:4b` row is superseded on the current
> machine state. Re-measurement found the GPU path at 3.4–3.9 tok/s versus
> 10.7 tok/s on CPU, so the production profile now uses `num_gpu=0` for the 4B.
> See "Addendum (2026-12-18)" below. The 2B and 9B rows are unchanged.

Reasoning for the three judgement calls:

- **2B = 25, not 24.** The last layer is +11.5 tok/s. There is no reason to sit
  below full offload when 957 MB stays free. `num_gpu=33` behaves identically
  because Ollama clamps, so either value works in a router.
- **4B = 33 with a documented fallback of 32.** *(Historical Phase 13 rule;
  superseded 2026-12-18 — production uses `num_gpu=0`, see Addendum.)* 161 MB of headroom is real on
  this machine – the dGPU drives nothing but Ollama, and idle use is 0 MiB – but
  it is the tightest setting measured. If anything else starts using the card
  (a browser with GPU acceleration, a game, an external monitor on the dGPU),
  drop to 32 and take 25.48 tok/s with 905 MB free rather than risk a failed load.
  The rule: **full offload when the card is exclusive, 32 when it is shared.**
- **9B = 20, not 21 or 22.** 21 reached 10.50 tok/s, but on a single run and its
  197 MB headroom is half of 20's. That 1.3 % sits inside 20's own run-to-run band
  (10.05–10.62), so it is not a real gain. 22 was measured and was *slower*
  (10.19) with only 165 MB free — the ceiling is real. 20 is the highest setting
  that is both repeatable and leaves usable headroom.

A note on what "best" means here: these are single-model configurations. Putting
the 4B at 33 consumes 96 % of the card, so **the three recommendations cannot be
resident at the same time** — which is consistent with Phase 12's finding that
the swap cost dominates, and is why routing must stay sticky per session. This
phase optimises the placement of one model at a time; it does not change that.

### What is still not established

- The 4B at 33/33 has been loaded 5 times without failure, but 161 MB headroom is
  thin enough that a long-context request could behave differently. It was only
  measured at `num_ctx=16384`.
- No test was run with two models resident, because the constraints forbid
  concurrent large models — so contention behaviour is unmeasured, not disproven.
- The 744 MB discontinuity at 4B 33/33 is reported, not explained.
- Only one prompt family was used for decode timing. Longer prompts shift the
  prefill/decode balance, which these numbers do not cover.

---

## Addendum (2026-12-18): `qwen3.5:4b` moves to CPU-only

Re-measured during the Mission 6 voice finalization work, on the same RTX 2050
(4 GB) laptop, against Ollama 0.40.23 using the newer `llama-server` runner.
**The Phase 13 numbers for the 4B no longer hold on this host state.**

| Configuration | Warm decode | Voice follow-up (Q2) |
|---|---|---|
| `num_gpu=33` (Phase 13 setting) | 3.4–3.9 tok/s | 4.0 s to first audio, 13.0 s total |
| `num_gpu=20` | 4.4 tok/s | not measured end-to-end |
| `num_gpu=0` (CPU-only) | **10.7 tok/s** | **2.1 s to first audio, 5.1 s total** |

Evidence for why the GPU path regressed rather than the model changing:

- `nvidia-smi` showed the GPU's memory clock capped at 810 MHz of 7001 max,
  with `SW Power Cap` and `SW Thermal Slowdown` active and a 25 W enforced
  limit (from the 35 W default).
- Ollama's own request log showed 33/33 layers "offloaded", but a ~497 MiB
  `CUDA_Host` model buffer stayed in host memory, and the server log repeated
  `llama-server GPU discovery watchdog timed out`.
- Ollama evicted the GPU-resident model between requests (`/api/ps` showed it
  gone and the next call paid a reload). CPU-only kept it resident and used
  0 MB of VRAM.
- `num_ctx` 2048/4096/8192/16384 made no difference (all ~3.6–3.9 tok/s).

Decision in production code (`src/openjarvis/engine/offload.py`):
`MEASURED_OFFLOAD["qwen3.5:4b"]` is now `0`. `JARVIS_NUM_GPU=33` (or
`JARVIS_OFFLOAD_PROFILE`) still overrides it for hosts where the GPU is healthy
and exclusive; the 2B (25) and 9B (20) entries are untouched. Tests pinned to
the old value were updated, and a regression test asserts the override path.

This addendum records a re-measurement, not a change to the Phase 13 record
above, which stays as measured at the time.

### Mission 9a re-measurement (2026-12-18)

Sequential, read-only benchmark run for the P0 evidence baseline
(`OPENJARVIS_P0_BENCHMARK_REPORT.md`). Same RTX 2050 (4 GB) laptop, Ollama
0.40.23, each configuration unloaded before measurement, per-request
`num_gpu` only, `num_ctx=16384`, `temperature=0.3`, `think=false`.
Cold = "Name three primary colours." (64-token budget); warm = "Explain how a
refrigerator keeps food cold." (96-token budget). One cold and one warm run per
configuration, so these are single-sample session values, not the 4-run medians
of Phase 13.

| Model | `num_gpu` | Cold load | Warm TTFT | Warm decode tok/s |
|---|---:|---:|---:|---:|
| `qwen3.5:2b` | 0 (CPU) | 5.72 s | 564 ms | 12.20 |
| `qwen3.5:2b` | 25 | 9.71 s | 197 ms | 37.20 |
| `qwen3.5:4b` | 0 (CPU) | 9.95 s | 746 ms | 8.94 |
| `qwen3.5:4b` | 33 | 9.71 s | 381 ms | **33.80** |
| `qwen3.5:9b` | 0 (CPU) | 14.99 s | 1.30 s | 5.26 |
| `qwen3.5:9b` | 20 | 14.74 s | 852 ms | 9.77 |

Host state sampled during the runs: 4B GPU memory clock median 7001 MHz (no
810 MHz cap), 2B GPU median 5501 MHz; peak GPU clock 1717 MHz, temperature up
to 62.6 °C, power up to 43 W; throttle-reason bitmasks included `0x4`
(SW power cap) and `0x20` (SW thermal slowdown) during GPU runs. The severe
memory-clock cap recorded in the Mission 6 addendum was **not** present in
this session.

**Finding, not a decision:** on this session's host state the 4B GPU path at
`num_gpu=33` was **3.8× faster** than CPU-only (33.8 vs 8.94 tok/s), the
opposite of the Mission 6 result (3.4–3.9 GPU vs 10.7 CPU). The GPU state
differed between the two sessions, so one of them cannot be treated as the
permanent host truth. The production profile is **not changed**:
`MEASURED_OFFLOAD["qwen3.5:4b"]` stays `0`. Re-measuring the 4B GPU path over
multiple cold starts and changing the profile requires new evidence and
explicit approval under the standing rule. The 2B (25) and 9B (20) entries are
consistent with this session's measurements (GPU faster than CPU for both) and
are untouched.

Raw results: `C:\Users\i7\AppData\Local\Temp\opencode\m9a_bench_results.json`
(scratch space, not committed).

---

## Artifacts

Raw results in scratch space, not the repository:

| File | Contents |
|---|---|
| `p13_calib.json`, `p13_calib2.json` | 2B calibration and ceiling |
| `p13_calib4b.json`, `p13_calib4b2.json` | 4B sweep and 31/32 boundary |
| `p13_calib9b*.json` | 9B sweep, 20/21/22 ceiling probes |
| `p13_stab_2b.json`, `p13_stab_4b.json`, `p13_stab_9b.json` | Multi-cold-start stability |
| `p13_quality.json` | Output-neutrality comparison |
| `p13_offload.py` | Sweep harness, log parsing, resource monitor |
| `p13_report.py` | Aggregation and table generation |
| `p13_quality.py` | Temperature-0 output comparison |
| `p13_engine_verify.py` | End-to-end check that the production engine forwards `num_gpu` |

Phase 12 artifacts (`p12_*.json`) and `three-model-benchmark.md` are unmodified.
