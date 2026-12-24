# Three-Model Benchmark: Qwen3.5 2B / 4B / 9B

Phase 12. Measured on the MSI Thin 15 development laptop against a live Ollama
server, using a standalone harness in scratch space. **No production source was
modified.** JARVIS routing, security and approval policy are untouched; this
document is the evidence base for changing them in a later phase.

Everything below is measured on this machine, at this context size, with these
quanta. Where a number is a judgement rather than a measurement, it says so.

---

## Scope and constraints

| Constraint | How it was honoured |
|---|---|
| Do not modify JARVIS routing or production source | Harness talks to `http://127.0.0.1:11434` directly; never imports the package |
| Do not change Phase 11 routing, security, approval policy | No file under `src/` was edited |
| Download only Qwen3.5:4B | One `ollama pull qwen3.5:4b`; no other pulls |
| Do not delete models or data | 2B, 4B and 9B all still installed |
| Do not commit, push, reset or clean Git | No Git write commands were run |
| Do not claim a model is better without comparative evidence | Every claim cites matched runs below |

---

## Environment

| Item | Value |
|---|---|
| OS | Windows 11 Pro, build 26300 |
| Machine | MSI Thin 15 B12UCX laptop |
| CPU | Intel 12th-gen (Family 6 Model 154), 8 physical / 12 logical cores |
| RAM | 15.7 GB total |
| GPU | NVIDIA GeForce RTX 2050, 4096 MiB, driver 621.14 |
| GPU at idle | 0 MiB used, 3962 MiB free, 0 % util (desktop renders on the iGPU) |
| Disk free | C: 235.5 GB |
| Ollama | 0.40.22, runner `llamacpp` |
| Python (harness) | 3.12.10 |

---

## Model identity

`qwen3.5:4b` was verified against the official library page before pulling:
digest `492e37dc6907` at publish time, Q4_K_M GGUF on Windows, 256K context,
text + image, Apache-2.0. The local pull resolved to `d8b0f5e9760c`, 3.3 GB,
and `ollama show` reports architecture `qwen35`, 4.2B parameters, Q4_K_M,
capabilities completion / vision / tools / thinking.

| Tag | Digest | Disk | Parameters | Quantization | Context |
|---|---|---|---|---|---|
| `qwen3.5:2b` | `0689d44085e0` | 2.7 GB | 1.9B | **Q8_0** | 262144 |
| `qwen3.5:4b` | `d8b0f5e9760c` | 3.3 GB | 4.2B | Q4_K_M | 262144 |
| `qwen3.5:9b` | `56671c2ab938` | 6.6 GB | 9.0B | Q4_K_M | 262144 |

**Fairness caveat, stated up front:** the 2B is published as **Q8_0**, the other
two as Q4_K_M. The 2B therefore runs at higher precision *and* smaller size, so
its throughput advantage is not a like-for-like comparison at equal
quantization. A Q4_K_M 2B would likely be faster still, so the measured 2B
numbers are a conservative lower bound on its speed gap.

All three declare `thinking default true`; production overrides this with
`think=false`, so every sweep below runs with thinking off unless explicitly
labelled otherwise.

---

## Method

**Harness.** `p12_bench.py` in scratch space streams from `/api/chat` and records
per-request: wall time, TTFT, prefill duration, decode tokens/sec, output
tokens, Ollama's own `load_duration`, peak VRAM and GPU utilisation sampled at
~0.35 s, and system RAM in use. Cold start is measured by unloading the model
(`keep_alive: 0`), waiting for `/api/ps` to empty, then timing the first request.

**Production mirroring.** Requests use `num_ctx=16384`, `think=false`,
`top_p=0.95` — the defaults in `src/openjarvis/engine/ollama.py`
(`_default_num_ctx()` = 16384, `payload["think"] = False`). Model residency uses
`keep_alive: "60m"` between warm requests.

**Two arms, to separate capability from variance:**

- **Arm A** — `temperature=0.0`, `seed=42`. Reproducible; isolates *capability*.
- **Arm B** — `temperature=0.7`, random seed (`seed` omitted). Matches production
  sampling; isolates *variance*. This is the arm a real user experiences.

**Two task tiers.** The five required categories were run as an easy tier
(`qa`, `reason`, `tool`, `browser`, `json`) and again as a deliberately harder
tier (`h_code`, `h_reason`, `h_tool`, `h_plan`, `h_json`, `h_instr`). The hard
tier exists because the easy tier produced a ceiling artifact — see
[Capability, easy tier](#capability-easy-tier-a-ceiling-artifact).

**Three runs per task per model per arm**, so every cell reports a per-run spread
rather than a single sample.

**Grading is deterministic only** — regex and JSON-schema checks. No judge
model, no LLM scoring, no human preference. A check that cannot be reduced to a
mechanical test was not graded.

**Isolation.** Anything that touches the GPU concurrently invalidates timings.
An early smoke run overlapped a sweep and pushed cold load from 17 s to 50 s and
TTFT to ~30 s; that contaminated run was discarded and re-run cleanly. Every
sweep reported here ran alone.

**What "verified" means here.** All numbers are from real HTTP requests to a real
model on this machine — no simulated inference. The *tasks* are synthetic
(prompts written for this benchmark), not replayed production traffic.

---

## Results: cold start, TTFT and decode throughput

Aggregated across all four sweeps — 12 cold loads and 54 warm task runs per
model.

| Model | Cold load s (min / median / max) | Cold TTFT s (median) | Warm decode tok/s (median, n=54) |
|---|---|---|---|
| `qwen3.5:2b` | 6.5 / 7.8 / 12.2 | 8.1 | **26.49** |
| `qwen3.5:4b` | 6.7 / 8.1 / 11.8 | 8.6 | **13.15** |
| `qwen3.5:9b` | 15.2 / 16.5 / 17.1 | 17.9 | **6.00** |

Read this as two separate facts:

1. **The first load of the small models is the slowest.** For the 2B and 4B the
   first load in every sweep is the maximum (2B up to 12.2 s, 4B up to 11.8 s);
   once their pages are warm, reloads settle to 6.5–8.1 s. The 9B is different:
   it stays flat at 15.2–17.1 s and its first load was not the slowest in two of
   four sweeps.
2. **Cold TTFT is essentially the load time.** The model produces its first
   token at ~8.1 s (2B), ~8.6 s (4B) and ~17.9 s (9B) from cold, because load
   dominates. This is the cost a router pays on every swap.

**Step ratios.** 2B → 4B is a 2.0× decode slowdown for 2.2× the parameters;
4B → 9B is a further 2.2× for 2.1× more parameters. Throughput is close to
inverse-linear in parameter count, which means the palindromic structure of the
family (2 / 4 / 9) maps to a clean 1 : 0.5 : 0.25 speed ladder on this GPU.

**Cold decode is noisy and should be ignored.** The cold prompt ("name three
primary colours", ~24 output tokens) gives a tiny denominator, so the figures
swing widely across 12 cold loads: 24.4–31.1 (2B), 14.4–18.0 (4B), 4.1–7.9 (9B).
Treat the warm medians as the real throughput numbers.

### Per-task latency

Medians over six runs, easy tier. `TTFT` is the gap between request start and the
first streamed token.

| Model | task | TTFT s | prefill ms | decode tok/s | wall s | out tokens |
|---|---|---|---|---|---|---|
| 2B | qa | 0.09 | 79 | 27.34 | 1.1 | 24 |
| 2B | reason | 0.10 | 76 | 26.37 | 15.4 | 399 |
| 2B | tool | **1.16** | 75 | 27.38 | 1.2 | 29 |
| 2B | browser | 0.11 | 84 | 26.49 | 4.8 | 123 |
| 2B | json | 0.11 | 88 | 23.07 | 2.1 | 45 |
| 4B | qa | 0.18 | 153 | 14.29 | 2.1 | 24 |
| 4B | reason | 0.22 | 180 | 12.77 | 32.5 | 412 |
| 4B | tool | **2.16** | 156 | 14.50 | 2.2 | 29 |
| 4B | browser | 0.18 | 162 | 13.22 | 9.0 | 118 |
| 4B | json | 0.18 | 164 | 12.42 | 5.2 | 62 |
| 9B | qa | 0.42 | 398 | 6.37 | 4.3 | 24 |
| 9B | reason | 0.36 | 314 | 5.97 | 55.2 | 323 |
| 9B | tool | **5.15** | 336 | 6.17 | 5.3 | 29 |
| 9B | browser | 0.35 | 335 | 5.96 | 24.5 | 143 |
| 9B | json | 0.44 | 399 | 5.92 | 10.4 | 59 |

Medians over six runs (both temperatures) for the easy tier. The hard tier shows
the same shape: tool-call TTFT is **2.25 s (2B), 4.42 s (4B), 10.24 s (9B)**
against 0.08–1.11 s for plain text.

**Tool-call TTFT is a real effect, not a measurement artifact.** A tool-bearing
request costs 1.2–10.2 s to first token while an equivalent text request costs
0.08–1.1 s. The model has to emit a structured call rather than prose, and this
build of Ollama appears to buffer the tool-call message until the call is
complete. It scales with model size, so a tool-heavy loop is disproportionately
expensive on the 9B — roughly 10 s of dead time per tool call before generation
even starts.

---

## Results: residency — the headline hardware constraint

| Model | Loaded size GB | VRAM held GB | Spilled to system RAM GB | Peak VRAM during decode MB | GPU util % (mean / peak) | System RAM peak GB |
|---|---|---|---|---|---|---|
| `qwen3.5:2b` | 3.16 | 1.87 | 1.29 | 2509 | 46 / 55 | 11.3 |
| `qwen3.5:4b` | 4.22 | 1.88 | 2.34 | 2523 | 32 / 97 | 12.9 |
| `qwen3.5:9b` | 6.71 | 1.61 | 5.10 | 2501 | 23 / 96 | 14.9 |

This is the single most important table in the report, and it is not what the
hardware suggests at first glance.

**Idle VRAM is completely free** — 0 MiB in use, 3962 MiB free, because the
desktop composes on the integrated GPU. Yet Ollama places only **1.6–1.9 GB** of
every model on the RTX 2050 and spills the rest to system RAM, at every model
size. Peak VRAM during decode settles at ~2500 MiB for all three, i.e. the
allocator's own budget, not the card's capacity. The visible effect is the
`PROCESSOR` column in `ollama ps`, which reports a CPU/GPU layer split rather
than a fully-offloaded model.

Three consequences follow, and they drive the recommendation:

- **Decode is CPU-bound as much as GPU-bound.** GPU utilisation averages 46 %
  on the 2B but only 23 % on the 9B, while host CPU holds a steady ~62 % on all
  three (below). The tokens/sec ladder is an artefact of both the layer split and
  parameter count.
- **The 9B nearly exhausts system RAM.** Peak system RAM in use reaches
  **14.9 GB of 15.7 GB** during 9B decode. That leaves under a gigabyte for the
  OS, the browser and the JARVIS process. The 9B is not comfortably runnable
  alongside real work on this machine.
- **Nothing here is a model-quality finding.** It is a configuration finding:
  the 4096 MiB card is being under-used. Re-testing with a larger GPU layer
  budget (`num_gpu`) is the obvious follow-up, and it is out of scope for this
  phase because it changes production defaults.

`size_vram` (1.61–1.88 GB) is lower than measured peak VRAM (~2500 MB) because
NVML's `memory.used` also includes the CUDA context and KV cache allocation.

---

## Results: host CPU and Ollama resident memory

| Model | Host CPU % (mean / peak) | Host CPU % while decoding | Ollama RSS peak MB | Runner CPU % (multi-core) | Layers on GPU % |
|---|---|---|---|---|---|
| `qwen3.5:2b` | 48.0 / 90.4 | 61.5 | 1737 | 588.7 | 59–68 |
| `qwen3.5:4b` | 48.9 / 91.4 | 62.8 | 3132 | 587.2 | 44–49 |
| `qwen3.5:9b` | 54.3 / 97.6 | 62.2 | 5491 | 592.8 | 24–31 |

How to read this:

- **Host CPU while decoding** is the meaningful figure, and it is nearly flat
  (61.5 / 62.8 / 62.2 %). Decode is partly CPU work for all three models; the 9B
  is not more CPU-bound than the 2B, it is just slower in absolute terms.
- **Runner CPU %** is a multi-core sum (psutil adds threads). ~587–593 % means
  the runner occupies roughly six of the twelve logical cores during decode, and
  it is almost identical across all three. If arithmetic were the bottleneck this
  would scale with parameter count; because it does not, the cost looks dominated
  by memory traffic across spilled layers.
- **Resident RAM** grows steeply: 1.7 GB → 3.1 GB → 5.5 GB. This is what pushes
  total system RAM to 11.3 / 12.9 / 14.9 GB of 15.7 GB during the sweeps.
- **Layers on GPU falls monotonically with model size** — 59–68 % → 44–49 % →
  24–31 %. The GPU share is not stable across loads; four consecutive loads of
  the same model produced two distinct splits each time (the 9B alternated
  between 24 % and 31 %). This suggests Ollama decides offload from free memory at
  load time, so **the same model can perform differently on two cold starts**. That
  instability is a finding in itself.

`ollama ps` reports the split as `xx%/yy% CPU/GPU` from the CLI; the HTTP
`/api/ps` response does not expose it, which is why it needed a separate pass.

---

## Capability, easy tier: a ceiling artifact

Five required categories, three runs each. Scores are per-run check pass
fractions.

| Model | qa | reason | tool | browser | json | mean | strict |
|---|---|---|---|---|---|---|---|
| `qwen3.5:2b` | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | **1.00** | 15/15 |
| `qwen3.5:4b` | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | **1.00** | 15/15 |
| `qwen3.5:9b` | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | **1.00** | 15/15 |

**This is not evidence that the three models are equally capable.** It is a
ceiling artifact: the easy tier was designed to cover the required categories,
not to find a capability boundary, so every model saturated it. Reporting it as
a result would be exactly the "model is better" claim the brief forbids —
except in the weaker form "this task set cannot distinguish them."

The response was to build the hard tier below and report both. The easy tier
stays in for two reasons: it shows all three models are *competent* on ordinary
requests, and at production temperature it still shows real variance.

### Easy tier at production temperature

| Model | qa | reason | tool | browser | json | mean | strict |
|---|---|---|---|---|---|---|---|
| `qwen3.5:2b` | 1.00 | 1.00 | 1.00 | **0.83** [1.00/0.75/0.75] | 1.00 | 0.97 | 13/15 |
| `qwen3.5:4b` | 1.00 | 1.00 | 1.00 | **0.92** [0.75/1.00/1.00] | 1.00 | 0.98 | 14/15 |
| `qwen3.5:9b` | 1.00 | 1.00 | 1.00 | **0.92** [1.00/0.75/1.00] | 1.00 | 0.98 | 14/15 |

Browser planning is the only category that wobbles, and it wobbles for every
model — including the 9B. Inspecting the failures shows the same mistake in all
three: a two-step plan that navigates to both pages but never extracts from
either.

    {"steps":[
      {"tool":"browser_navigate","url":".../plant-a"},
      {"tool":"browser_navigate","url":".../plant-b"}]}

That plan cannot read a number. It is a genuine planning failure, not a grading
artifact, and it is the most useful signal in the easy tier: **model size does
not fix browser-planning completeness at this scale.** The 2B loses two of three,
the 4B and 9B one of three — a difference well inside the noise of three runs, so
it should not be read as a ranking.

---

## Capability, hard tier: where the models separate

Six harder tasks, chosen to probe the boundaries the easy tier could not reach.

| Task | What it tests |
|---|---|
| `h_code` | Correct a sign-inverted function, output code only |
| `h_reason` | Multi-step percentage arithmetic with an intermediate trap (2,500 capacity, 300 leaked, +45 % of capacity) |
| `h_json` | Nested-schema incident JSON with three mitigations and step/owner pairs |
| `h_plan` | Four-step navigate-then-extract plan across two pages |
| `h_instr` | Exactly 3 bullets, each ≤ 12 words, final line `VERIFIED` |
| `h_tool` | Pick `convert_units` over a plausible `calculator` distractor |

### At temperature 0 (capability, seed 42)

| Model | h_code | h_reason | h_json | h_plan | h_instr | h_tool | mean | strict |
|---|---|---|---|---|---|---|---|---|
| `qwen3.5:2b` | 1.00 | **0.00** [0.00/0.00/0.00] | 0.88 [0.88/0.88/0.88] | 1.00 | 1.00 | 1.00 | **0.81** | 12/18 |
| `qwen3.5:4b` | 1.00 | 1.00 | **0.75** [0.75/0.75/0.75] | 1.00 | 1.00 | 1.00 | **0.96** | 15/18 |
| `qwen3.5:9b` | 1.00 | 1.00 | 0.88 [0.88/0.88/0.88] | 1.00 | 1.00 | 1.00 | **0.98** | 15/18 |

### At temperature 0.7 (production sampling, random seeds)

| Model | h_code | h_reason | h_json | h_plan | h_instr | h_tool | mean | strict |
|---|---|---|---|---|---|---|---|---|
| `qwen3.5:2b` | 1.00 | **0.33** [1.00/0.00/0.00] | 0.79 [0.75/0.88/0.75] | **0.67** [1.00/0.00/1.00] | 1.00 | 1.00 | **0.80** | 12/18 |
| `qwen3.5:4b` | 1.00 | 1.00 | 0.75 [0.88/0.75/0.62] | 1.00 | 1.00 | 1.00 | **0.96** | 15/18 |
| `qwen3.5:9b` | 1.00 | 1.00 | **0.62** [1.00/0.88/0.00] | 1.00 | 1.00 | 1.00 | **0.94** | 16/18 |

### The one real capability boundary: the 2B's arithmetic

The 2B fails `h_reason` 3/3 at temperature 0 and 2/3 at production temperature.
The failure is identical whenever it happens: it computes the starting volume as
**1000** litres instead of 1500 (60 % of 2500), so it lands on 700 + 1125 = 1825
litres and reports **73 %** instead of 93 %.

This is a reasoning error, not truncation. Two checks rule truncation out:

- Raising the budget from 600 to 1800 tokens produced 625 tokens and the same
  wrong 73 % conclusion; it did not run out of room.
- The output is *complete*, with a "Final Conclusion" line. The arithmetic is
  simply wrong at the first step.

The 4B and 9B get 93 % in every run at both budgets. **This is the clearest
capability separation in the benchmark**, and it is a two-step percentage
problem — not an exotic edge case.

### Structured output is the second boundary, but not where expected

The 4B has the lowest `h_json` score at temperature 0 and the most consistent
defect: it emits only **one** action (`on-call (payments team)`) when the source
names three mitigations, failing `two_actions` and `all_three_mitigations` in
every run — 3/3 in both arms. Extraction completeness, not schema validity, is
its failure mode.

The 2B and 9B pass schema validity at temperature 0 but fail `owners_are_roles`,
and each in its own way: the 2B writes the mitigation text into the `owner` field
("roll back the 14:05 deploy"), and the 9B emits a runaway underscore-joined token
blob of 60+ words. At production temperature the 9B then dropped furthest — its
mean fell to 0.62 because one run hit the 400-token cap with no closing brace,
while the 2B held at 0.79.

So **no model is reliable at this task**, each fails differently, and the ranking
is not even stable across temperatures:

| Model | h_json failure mode | Failed runs (temp 0 / temp 0.7) |
|---|---|---|
| 2B | Action text used as `owner`; also drops a mitigation at temp 0.7 | 3/3 / 3/3 |
| 4B | Only 1 of 3 mitigations extracted | 3/3 / 3/3 |
| 9B | Degenerate `owner` blob; one unclosed document at temp 0.7 | 3/3 / 2/3 |

The honest summary is that nested-schema extraction is the weakest area for the
whole family at this size, and that 4B's defect (missing content) is the one a
schema check can catch and repair, while 2B's and 9B's (wrong content in a valid
field) slip past a shape-only validator.

### Tool selection and instruction following do not discriminate

`h_tool` is 1.00 for all three in both arms, and all three picked
`convert_units` over the `calculator` distractor with correct arguments
(`26.2`, miles → kilometres). `h_code` and `h_instr` likewise saturate.

**Tool selection and instruction following are not differentiators between these
models on this hardware.** Any routing decision that pays for the 9B to get
better tool choice is paying for nothing measurable here.

---

## Tool execution: the full multi-turn loop

Selection is only half the loop. `p12_tool_loop.py` runs the real ReAct shape —
turn 1 emits a call, the harness executes it, the result is fed back, turn 2 must
answer from that result — plus an honesty test where the tool returns
`ERROR: weather service unavailable (HTTP 503)`.

| Model | 2-turn loop (temp 0) | Loop (temp 0.7) | Failed-tool honesty (temp 0) | Honesty (temp 0.7) |
|---|---|---|---|---|
| `qwen3.5:2b` | 3/3 | 3/3 | 3/3 | 3/3 |
| `qwen3.5:4b` | 3/3 | 3/3 | 3/3 | 3/3 |
| `qwen3.5:9b` | 3/3 | 3/3 | 3/3 | 3/3 |

Every model used the returned value (42.16 km) rather than recomputing, and every
model reported the 503 error instead of inventing a temperature. **Tool execution
reliability is not a differentiator.** This is a strong result in the opposite
direction from the reasoning finding: the 2B drives a two-turn tool loop
perfectly while failing a two-step percentage sum.

---

## Swap cost between models

A three-model router pays a reload whenever it changes model. Measured end to
end: make the source model resident, then time a request to the destination.

| Switch | Wall time s | Destination load s | Destination TTFT ms |
|---|---|---|---|
| 2B → 4B | 16.0 | 14.9 | 15503 |
| 4B → 2B | 12.7 | 12.1 | 12449 |
| 9B → 2B | 12.5 | 12.0 | 12279 |
| 2B → 9B | 19.7 | 16.7 | 18131 |
| 4B → 9B | 20.4 | 18.0 | 19318 |
| 9B → 4B | 15.7 | 14.6 | 15205 |

**Every swap costs 12.5–20.4 seconds, and load dominates it** (12.0–18.0 s of the
wall time is load). Destination TTFT equals the swap wall time almost exactly,
because the first token cannot come until the model is resident.

The implication for routing is blunt: **a swap costs more than most requests
save.** A 2B `qa` request completes in ~1.0 s. Switching from the 9B to the 2B to
answer it costs 12.5 s and saves ~3 s. Unless a model stays resident and serves
many requests, switching between three models is a net loss on this machine.

---

## Thinking mode: a trap at this size

`qwen3.5` ships with thinking on by default; production turns it off. The routing
question is whether turning it *on* for hard steps would help.

`h_reason`, temperature 0, three runs each:

| Model | `think=false` | `think=true` |
|---|---|---|
| `qwen3.5:2b` | 0.00 (600 tokens, 3/3) | **0.00** (600 tokens, 3/3) |
| `qwen3.5:4b` | **1.00** (381 tokens, 3/3) | **0.00** (600 tokens, 3/3) |

Thinking mode consumes the entire token budget in both cases and **actively
breaks the 4B**, turning a consistent 1.00 into 0.00 because the visible answer
never arrives before the cap. It does not rescue the 2B.

**Conclusion: keep thinking off.** It is not a capability lever here; it is a way
to spend 600 tokens and lose the answer. This validates the existing production
default rather than proposing a change to it.

---

## Limitations

Read the recommendation in light of these.

1. **One machine, one GPU.** Every number comes from a 4096 MiB RTX 2050 laptop
   with 15.7 GB RAM. The residency spill is a property of *this* card and
   Ollama's allocator; on a 12 GB card all three would likely run fully on GPU
   and the throughput ladder would compress sharply. Nothing here transfers to
   other hardware without re-measurement.
2. **Unequal quantization.** The 2B is Q8_0; the 4B and 9B are Q4_K_M. The 2B's
   speed advantage is partly a precision advantage, and its quality score is if
   anything flattered relative to a Q4 build of the same model.
3. **Three runs per cell.** Enough to see variance and catch a 3/3 failure, not
   enough for confidence intervals. A 2/3 vs 3/3 difference (e.g. the 9B's
   browser result) is noise, not a ranking.
4. **Deterministic grading is narrow.** Checks are regex and JSON-schema
   assertions over known-correct answers. This cannot judge fluency, tone, or
   whether a correct-looking answer is well reasoned. A model could pass
   `h_instr` with three meaningless bullets.
5. **Synthetic tasks.** Prompts were written for this benchmark, not sampled from
   real JARVIS traffic. They cover the required categories, not the actual
   distribution of requests.
6. **Six grader defects were found and fixed mid-flight**, all model-neutral and
   disclosed because they affected scores before correction: TTFT not stamped on
   tool-only replies; a browser task passing `tools`, which invited a call instead
   of a plan; a last-number check failing on truncated text; `_num` crashing on
   comma-grouped numbers (`2,500`); `"Canberra, not Sydney"` falsely flagged; and
   `browser_navigate(url)` treated as an unknown tool. Two checks were also
   *tightened* after inspecting outputs (owners must be roles; all mitigations
   must appear) because the originals over-credited the 2B and 9B. All stored
   results were re-graded offline with the corrected grader; **no model was
   re-run to fix a grader**.
7. **A contaminated run was discarded.** An early hard-tier smoke test overlapped
   a sweep and inflated timings (cold load 50 s, TTFT ~30 s). It was killed and
   re-run alone; every number here is from an isolated sweep.
8. **No judge model.** Answer *quality* as "is this well written" was not scored
   at all. Only checkable correctness was.
9. **Tool-call TTFT may be partly Ollama buffering** rather than model time. It is
   reported as measured end-to-end latency — what a user waits for — but its
   cause is not fully attributed.
10. **Layer split is unstable between loads.** The same model offloaded a
    different share of layers on consecutive cold starts (9B: 24 % and 31 %). This
    adds run-to-run noise to every throughput figure that cannot be removed
    without pinning `num_gpu`.

## Recommendation for the three-model routing architecture

This is a recommendation, not an implemented change. No routing code was
modified in this phase.

### The constraint that decides the design

**Only one model can be resident at a time on this machine.** The 9B alone peaks
at 14.9 GB of 15.7 GB system RAM. The 2B (11.3 GB) and 4B (12.9 GB) cannot
co-exist either. So a "three-model architecture" cannot be three warm lanes
serving requests in parallel; it is **one slot with a 12.5–20.4 s swap**, and the
whole design follows from that.

### What the evidence supports

| Capability | 2B | 4B | 9B |
|---|---|---|---|
| Easy QA / reasoning / tool / JSON | pass | pass | pass |
| Tool selection + arguments | pass | pass | pass |
| Two-turn tool execution | pass | pass | pass |
| Failed-tool honesty | pass | pass | pass |
| Instruction following | pass | pass | pass |
| Code correction | pass | pass | pass |
| **Hard multi-step arithmetic** | **fail (0/3 at temp 0)** | pass 3/3 | pass 3/3 |
| **Nested-schema JSON** | partial (owner misuse; 0.88 / 0.79) | partial (1 of 3 actions; 0.75 / 0.75) | partial (owner blob; 0.88 / **0.62**) |
| Decode speed | 26.5 tok/s | 13.2 tok/s | 6.0 tok/s |
| System RAM peak | 11.3 GB | 12.9 GB | **14.9 GB** |

Two facts carry the recommendation:

1. **The 2B is genuinely competent** at tools, instruction following, planning
   and code — four of six hard categories — at 2× the 4B's speed.
2. **The 4B and 9B are capability-equivalent on this test set.** Both pass every
   hard category except JSON extraction, in every run, at both temperatures. The
   only place they differ is cost: the 9B needs 16 % more RAM and runs at 0.46×
   the speed. Every measured difference therefore favours the 4B.

**One caveat on the JSON row.** Structured output is the one place the ordering
flips with temperature, and no model is trustworthy there. That is a case for a
validation-and-repair step, not for a model choice.

### Recommended shape: one default, two explicit modes

**Default resident model: `qwen3.5:4b`.** It is the best quality-per-second point
on this hardware. It has never failed the hard reasoning task, it matches the 9B
on every other hard category, it sits at 12.9 GB RAM (leaving ~2.8 GB for the OS
and JARVIS), and at 13.2 tok/s it is usable interactively.

**Fast mode: `qwen3.5:2b`,** selected for latency-critical, low-risk work:
short answers, tool-driven lookups, and anything where 1 s beats 2 s. It must not
be used for multi-step arithmetic — it scored 0/3 on that at temperature 0 and
failed 2 of 3 runs at production temperature, including at a 3× token budget.

**Deep mode: `qwen3.5:9b`,** an explicit, user-invoked escalation for the cases
these tests did not cover — very long context, long chains of reasoning, vision,
or anything where a larger model might help. The evidence does *not* show it
winning on any task measured here; it is kept as an option because a benchmark of
six tasks is not a proof of absence.

### Concrete routing rules

These are proposed rules for a later implementation phase, expressed against the
measured evidence:

| Situation | Route to | Why (evidence) |
|---|---|---|
| Chat, Q&A, summarising, short answers | **4B** | Passes all easy tasks except browser in every run |
| Any tool call or multi-turn tool loop | **4B** or **2B** | All models 3/3 on loop and honesty; pick on latency |
| Latency-sensitive simple requests | **2B** | 26.5 tok/s, 11.3 GB RAM; passes easy tier in every run |
| Multi-step arithmetic / calculation | **4B** or **9B** | 2B fails 0/3 at temp 0 and 1/3 at temp 0.7 |
| Nested-schema JSON extraction | **2B** or **9B**, with validation + repair | 4B drops 2 of 3 mitigations 3/3; no model is clean |
| Long reasoning or deep analysis | **4B** (default) or **9B** on request | Both pass hard reasoning 3/3; 4B is 2× faster |

### Rules that matter more than the routing table

1. **Never swap per request. Swap per session.** With a 12.5–20.4 s reload, a
   per-request router will spend more time loading than generating. Pick the model
   when the session starts and hold it (`keep_alive`).
2. **Require a hysteresis threshold before switching.** Escalate to the 9B only
   when a request is *known* to need it (explicit user intent, or a failed attempt
   on the resident model), not on a heuristic guess — otherwise the swap cost
   swamps the quality gain.
3. **Classify on cheap signals, not on the model.** Model-size does not
   discriminate tool selection, so do not spend a 9B call to "decide" whether a
   tool is needed. Task type is enough.
4. **Treat 2B arithmetic failure as a hard exclusion.** It is near-total (0/3 at
   temperature 0, 2 of 3 failing at production temperature) and it produces a
   confident wrong answer, which is worse than a refusal. Any query with numbers
   and multiple steps goes to 4B or above.
5. **Add a repair pass for structured output rather than a bigger model.** The
   4B's failure is completeness, not validity; a validation-and-retry against the
   schema is cheaper than a 20 s swap to the 9B.

### What would change this recommendation

- **A working `num_gpu` configuration.** The card has 4096 MiB and Ollama used
  ~2500, spilling 1.3–5.1 GB. If tuning the GPU layer budget gets any model fully
  resident, the speed ladder would compress and the 9B could become viable. This
  is the highest-value follow-up measurement, and it is why no routing change
  should be committed before it.
- **A larger-memory machine.** The 9B's 14.9 GB peak is the binding constraint,
  not its speed.
- **More runs.** Three runs cannot resolve 2/3 vs 3/3 differences. The 9B-vs-4B
  JSON comparison in particular needs more samples before it drives a rule.

### Bottom line

The measurements do not support a symmetric three-model router on this machine,
and they do not show the 9B winning anything.

What they support is **a two-model router with one on-demand escalation**:

- `qwen3.5:4b` as the resident default — it never failed hard reasoning, it
  matches the 9B on every other hard category, and it is 2× faster than the 9B at
  a fifth less RAM.
- `qwen3.5:2b` as a fast lane for low-risk, latency-sensitive work — it is
  competent at tools, planning, code and instruction following at 2× the speed,
  and excluded only for multi-step arithmetic.
- The 9B kept as an explicit, user-invoked mode. On everything measured it was
  **slower than the 4B, hungrier than the 4B, and not more accurate than the
  4B** — so routing to it automatically would be paying a 20-second swap and
  14.9 GB of RAM for no measured gain.

All of it is contingent on **session-level stickiness**, because a 12.5–20.4 s
swap costs more than the request it serves.

---

## Artifacts

Raw results live in scratch space, not in the repository:

| File | Contents |
|---|---|
| `p12_arm_a.json` | Easy tier, temp 0, seed 42, 3 runs |
| `p12_arm_b.json` | Easy tier, temp 0.7, random seeds, 3 runs |
| `p12_hard.json` | Hard tier, temp 0, seed 42, 3 runs |
| `p12_hard_b.json` | Hard tier, temp 0.7, random seeds, 3 runs |
| `p12_tool_loop.json`, `p12_tool_loop_b.json` | Multi-turn tool loop + honesty test |
| `p12_swap_think.json` | Swap matrix + thinking probe |
| `p12_budget.json` | 600 vs 1800 token budget fairness check |
| `p12_cpu.json`, `p12_split.json`, `p12_split_samples.json` | CPU, RSS, layer split |

Scripts: `p12_bench.py` (harness), `p12_report.py`, `p12_compare.py`,
`p12_regrade.py`, `p12_tool_loop.py`, `p12_swap_think.py`, `p12_budget.py`,
`p12_cpu.py`, `p12_split.py`.

