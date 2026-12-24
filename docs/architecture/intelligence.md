# Intelligence Primitive

The Intelligence primitive represents **the model** — its identity, weights, quantization format, fallback chain, and the catalog of well-known models with detailed metadata. It no longer contains routing logic; query analysis and model selection have moved to the [Learning primitive](learning.md).

---

## Purpose

The Intelligence primitive answers a single question: *what is the model?* It maintains a catalog of known models with metadata (parameter count, context length, VRAM requirements, supported engines) and provides helpers for registering built-in models and merging models discovered from running engines at runtime.

The primitive provides three key capabilities:

1. **Model catalog** -- a registry of well-known models with metadata (parameter count, context length, VRAM requirements, supported engines)
2. **Auto-discovery** -- merging models discovered from running engines into the catalog
3. **Model configuration** -- `IntelligenceConfig` captures the local model's identity, weight paths, quantization, and preferred engine

!!! info "Routing has moved"
    Query analysis (`build_routing_context`) and model selection (`HeuristicRouter`, `RouterPolicy` ABC) now live in the [Learning primitive](learning.md). Backward-compatible re-exports remain in `intelligence/_stubs.py` and `intelligence/router.py` so existing code continues to work.

---

## ModelSpec

Every model in the system is described by a `ModelSpec` dataclass, defined in `core/types.py`:

```python
@dataclass(slots=True)
class ModelSpec:
    model_id: str                              # Unique identifier (e.g., "qwen3:8b")
    name: str                                  # Human-readable name
    parameter_count_b: float                   # Total parameters in billions
    context_length: int                        # Maximum context window (tokens)
    active_parameter_count_b: Optional[float]  # MoE active params (None for dense)
    quantization: Quantization                 # Quantization format (none, fp8, int4, etc.)
    min_vram_gb: float                         # Minimum VRAM required
    supported_engines: Sequence[str]           # Which engines can run this model
    provider: str                              # Model provider (e.g., "alibaba", "meta")
    requires_api_key: bool                     # Whether cloud API key is needed
    metadata: Dict[str, Any]                   # Additional metadata (pricing, architecture)
```

Models are registered in the `ModelRegistry`:

```python
from openjarvis.core.registry import ModelRegistry

# Register a model
ModelRegistry.register_value("qwen3:8b", ModelSpec(
    model_id="qwen3:8b",
    name="Qwen3 8B",
    parameter_count_b=8.2,
    context_length=32768,
    supported_engines=("vllm", "ollama", "llamacpp", "sglang"),
    provider="alibaba",
))
```

---

## Model Catalog

The built-in model catalog is defined in `intelligence/model_catalog.py` as the `BUILTIN_MODELS` list. It includes models across three categories:

### Local Models -- Dense

| Model ID | Name | Parameters | Context | Supported Engines |
|----------|------|-----------|---------|-------------------|
| `qwen3:8b` | Qwen3 8B | 8.2B | 32K | vLLM, Ollama, llama.cpp, SGLang |
| `qwen3:32b` | Qwen3 32B | 32B | 32K | Ollama, vLLM |
| `llama3.3:70b` | Llama 3.3 70B | 70B | 128K | Ollama, vLLM |
| `llama3.2:3b` | Llama 3.2 3B | 3B | 128K | Ollama, vLLM, llama.cpp |
| `deepseek-coder-v2:16b` | DeepSeek Coder V2 16B | 16B | 128K | Ollama, vLLM |
| `mistral:7b` | Mistral 7B | 7B | 32K | Ollama, vLLM, llama.cpp |

### Local Models -- Mixture of Experts (MoE)

| Model ID | Name | Total / Active Params | Context | Min VRAM |
|----------|------|----------------------|---------|----------|
| `gpt-oss:120b` | GPT-OSS 120B | 117B / 5.1B | 128K | 12 GB |
| `glm-4.7-flash` | GLM 4.7 Flash | 30B / 3B | 128K | 8 GB |
| `trinity-mini` | Trinity Mini | 26B / 3B | 128K | 8 GB |

### Cloud Models

| Model ID | Provider | Context | Pricing (input/output per 1M tokens) |
|----------|----------|---------|--------------------------------------|
| `gpt-4o` | OpenAI | 128K | $2.50 / $10.00 |
| `gpt-4o-mini` | OpenAI | 128K | $0.15 / $0.60 |
| `gpt-5-mini` | OpenAI | 400K | $0.25 / $2.00 |
| `claude-sonnet-4-20250514` | Anthropic | 200K | $3.00 / $15.00 |
| `claude-opus-4-20250514` | Anthropic | 200K | $15.00 / $75.00 |
| `claude-opus-4-6` | Anthropic | 200K | $5.00 / $25.00 |
| `gemini-2.5-pro` | Google | 1M | $1.25 / $10.00 |
| `gemini-2.5-flash` | Google | 1M | $0.30 / $2.50 |

### Registering Built-in Models

The `register_builtin_models()` function populates the `ModelRegistry` with all built-in models. It skips models that are already registered, making it safe to call multiple times:

```python
from openjarvis.intelligence import register_builtin_models

register_builtin_models()
# All BUILTIN_MODELS are now in ModelRegistry
```

---

## Auto-Discovery: Merging Runtime Models

When engines are discovered at runtime, they report models that may not be in the built-in catalog. The `merge_discovered_models()` function creates minimal `ModelSpec` entries for these:

```python
from openjarvis.intelligence import merge_discovered_models

# Models reported by Ollama that aren't in the catalog
merge_discovered_models("ollama", ["phi3:3.8b", "codellama:7b"])
```

For each model ID not already in the registry, a `ModelSpec` is created with the model ID as both the `model_id` and `name`, with zero-value defaults for unknown fields. This ensures the routing system can still select from all available models, even ones it has no metadata for.

---

## IntelligenceConfig

The `IntelligenceConfig` dataclass (in `core/config.py`) captures the full identity of the model the system is configured to use, as well as the default sampling parameters for generation:

```python
@dataclass(slots=True)
class IntelligenceConfig:
    """The model — identity, paths, quantization, fallback chain, and generation defaults."""

    default_model: str = ""       # Primary model key (e.g., "qwen3:8b")
    fallback_model: str = ""      # Fallback when default is unavailable
    model_path: str = ""          # Local weights (HF repo, GGUF file, etc.)
    checkpoint_path: str = ""     # Checkpoint/adapter path (e.g., LoRA)
    quantization: str = "none"    # none, fp8, int8, int4, gguf_q4, gguf_q8
    preferred_engine: str = ""    # Override engine for this model (e.g., "vllm")
    provider: str = ""            # local, openai, anthropic, google
    # Generation defaults (overridable per-call)
    temperature: float = 0.7
    max_tokens: int = 1024
    top_p: float = 0.9
    top_k: int = 40
    repetition_penalty: float = 1.0
    stop_sequences: str = ""      # Comma-separated stop strings
```

### Model Identity Fields

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `default_model` | `str` | `""` | Primary model registry key. Resolved at startup; overrides any engine default. |
| `fallback_model` | `str` | `""` | Used when the default model is not available on any running engine. |
| `model_path` | `str` | `""` | Path or HuggingFace repo ID for local weights (e.g., `"./models/qwen3-8b.gguf"` or `"Qwen/Qwen3-8B"`). |
| `checkpoint_path` | `str` | `""` | Path to a fine-tuned checkpoint or LoRA adapter directory. |
| `quantization` | `str` | `"none"` | Quantization format. Accepted values: `none`, `fp8`, `int8`, `int4`, `gguf_q4`, `gguf_q8`. |
| `preferred_engine` | `str` | `""` | When set, `SystemBuilder`, `sdk.py`, and `cli/ask.py` use this engine key instead of `config.engine.default`. |
| `provider` | `str` | `""` | Model provider hint: `local`, `openai`, `anthropic`, `google`. Used by the Cloud engine backend to route API calls. |

### Generation Default Fields

These fields set the default sampling parameters for every inference call. Individual calls can override them by passing keyword arguments to `engine.generate()`.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `temperature` | `float` | `0.7` | Sampling temperature. Lower values produce more deterministic output; higher values increase diversity. |
| `max_tokens` | `int` | `1024` | Maximum number of tokens to generate per call. |
| `top_p` | `float` | `0.9` | Nucleus sampling probability mass. At each step, only tokens comprising the top-p probability mass are considered. |
| `top_k` | `int` | `40` | Top-k sampling: only consider the top-k most likely tokens at each step. |
| `repetition_penalty` | `float` | `1.0` | Penalize repeated token sequences. Values greater than 1.0 reduce repetition. |
| `stop_sequences` | `str` | `""` | Comma-separated stop strings. Generation halts when any stop string appears in the output. |

!!! note "Moved from Agent"
    Generation parameters (`temperature`, `max_tokens`) previously lived under `[agent]` in the config file. They now live under `[intelligence]`. Old configs with these fields under `[agent]` are automatically migrated at load time. See the [configuration migration guide](../getting-started/configuration.md#migration-guide) for details.

### TOML Configuration

```toml
[intelligence]
default_model = "qwen3:8b"
fallback_model = "llama3.2:3b"
temperature = 0.7
max_tokens = 1024
# top_p = 0.9
# top_k = 40
# repetition_penalty = 1.0
# stop_sequences = ""

# Local weight overrides (optional)
# model_path = "./models/qwen3-8b-instruct.gguf"
# checkpoint_path = "./checkpoints/my-lora"
# quantization = "gguf_q4"

# Engine selection for this model (takes priority over [engine].default)
# preferred_engine = "vllm"

# Provider for cloud models
# provider = "openai"
```

### Engine Selection Priority

When resolving which engine to use, `SystemBuilder`, `sdk.py`, and `cli/ask.py` check `config.intelligence.preferred_engine` before `config.engine.default`:

```
1. Explicit --engine CLI flag or engine_key= SDK parameter
2. config.intelligence.preferred_engine  ← new field
3. config.engine.default
4. First healthy engine discovered at runtime
```

This lets you pin a specific model to a specific engine without changing the global engine default. For example, a GGUF quantized model can be pinned to `llamacpp` while the global default remains `ollama`:

```toml
[engine]
default = "ollama"

[intelligence]
default_model = "llama3.2:3b"
model_path = "./models/llama-3.2-3b.Q4_K_M.gguf"
quantization = "gguf_q4"
preferred_engine = "llamacpp"
```

---

## Public API

`intelligence/__init__.py` exports exactly three names:

```python
from openjarvis.intelligence import (
    BUILTIN_MODELS,           # List[ModelSpec] — the full built-in catalog
    merge_discovered_models,  # (engine_key, model_ids) -> None
    register_builtin_models,  # () -> None
)
```

### Backward-Compatibility Shims

The following names are still importable from `openjarvis.intelligence` via shim modules, but their canonical locations have moved:

| Name | Old location | Canonical location |
|------|-------------|-------------------|
| `RouterPolicy` | `intelligence/_stubs.py` | `learning/_stubs.py` |
| `QueryAnalyzer` | `intelligence/_stubs.py` | `learning/_stubs.py` |
| `HeuristicRouter` | `intelligence/router.py` | `learning/router.py` |
| `build_routing_context` | `intelligence/router.py` | `learning/router.py` |
| `DefaultQueryAnalyzer` | `intelligence/router.py` | `learning/router.py` |

New code should import from the canonical `learning.*` locations. The shims in `intelligence/_stubs.py` and `intelligence/router.py` are retained for backward compatibility only.

---

## Integration with Learning

The Learning primitive consumes the model catalog to make routing decisions. The `HeuristicRouter` and `TraceDrivenPolicy` both read `ModelRegistry` to compare model sizes when selecting between candidates. See the [Learning & Traces](learning.md) documentation for full details on routing policies, the `RouterPolicy` ABC, and the trace-driven feedback loop.

---

## The Request Pipeline

The catalog above answers *what a model can do*. The pipeline answers *what this
request needs*, and records that decision so it can be audited afterwards.

`openjarvis.intelligence.pipeline.IntelligencePipeline` composes the stages that
already exist elsewhere in the codebase; it does not reimplement them:

```
understand -> retrieve -> route -> plan -> execute -> verify -> remember -> answer
```

| Stage | Module | Evidence it produces |
|---|---|---|
| understand | `intelligence.understanding` | intent, capabilities, constraints, resolved references, material ambiguities |
| retrieve | `memory.request_context` | fact/episode counts, conflicts, planning hint |
| route | `orchestration.router` + `intelligence.model_health` | candidate list, chosen model, rejected models with reasons |
| plan | `orchestration.planner` | `plan.source` (`model` or `fallback`), step count |
| execute | `orchestration.coordinator` | per-step outcomes, parallel groups, tool receipts |
| verify | `core.verification` | verified / failed / unverified tool counts |
| remember | `memory.request_context` | whether an episode was written, or the refusal reason |
| answer | synthesis in the coordinator | the model's text plus consistency caveats |

### Understanding is deterministic, and says so

`understand()` never calls a model. A 2B model asked to introspect its own
request returns a guess dressed as understanding, and the guess is not
falsifiable. Instead the stage uses explicit cue tables and labels its output
`source="heuristic"`.

Clarification is deliberately narrow: a request is only blocked when executing
it would mean guessing about something that matters — a dangling pronoun with no
antecedent, a file reference with no file, an unfilled placeholder, or a
read-only review with no target. An open-ended question is never blocked.

### Model health is measured, not assumed

`intelligence.model_health.ModelHealth` records real call outcomes: latency and
success. Availability is **tri-state**:

- `True` — worked since the last failure;
- `False` — failed within the cooldown window;
- `None` — no observation, or the cooldown elapsed and the model deserves a retry.

A single timeout cannot disable the only local model permanently. If filtering
would leave no candidate at all, the registry returns the original list and sets
`forced_through=True` in the record, because "JARVIS has no model" must only be
reported when it is true.

Measured latency also feeds the router: when `prefer="speed"` and a real sample
exists, the measurement outranks the parameter-count proxy, which otherwise gets
a small model on a busy host backwards.

### The evidence contract

Every pipeline run emits exactly one record under
`agent_result.metadata["intelligence"]`, identified by:

```python
EVIDENCE_CONTRACT_ID = "openjarvis.intelligence.v1"
```

It carries:

- `request` — goal, project, history message count, any clarification;
- `understanding` — the full `Understanding.to_dict()`;
- `routing` — requirements, candidates, health filter result, and the decision,
  including `applied: False` when request-level routing did not silently switch
  the user's model;
- `memory` — retrieval counts and the write decision with its reason;
- `plan`, `verification`, `stages` — the per-stage wall-clock timings;
- `provenance` — `heuristic` understanding, `capabilities+health` routing, the
  plan's own source, and whether the answer came from a model;
- `engine` — including `scripted: True` for deterministic test engines, so a
  scripted run is never quoted as autonomous reasoning.

`stages` is the measurement, not an estimate: `total_ms` is the sum of the
measured stages. There is no second stopwatch that could disagree with them.

### Enforced constraints

A stated constraint that the system can enforce is installed as a coordinator
`permission_check` before dispatch. `no_writes` and `no_deletes` are
enforceable; `no_network`, `local_only`, `no_installs`, `quick` and `thorough`
are recorded but marked `enforceable=False`, because pretending a tool-level
network gate exists would be a claim the code cannot back up. A refused step is
**blocked**, not failed: the agent never ran, so blaming it would be wrong.

### Memory writes are gated on verification

An episode is filed only for a run where the coordinator reported success, no
step failed, and the project scope is unambiguous. A chat turn with no verified
tool evidence is not a completed task. When a write is refused, the evidence
records the reason rather than omitting the stage.

### Conflicting remembered facts are shown as a conflict, not as facts

The write path marks a contradiction that came from different channels as
`conflicted`. Recall cannot rely on that mark alone: a row can enter the store
through `record`, an import, or a hand-edited file, and two active trusted rows
that disagree would otherwise both be injected as usable facts. Retrieval
therefore re-runs the same conservative "one subject, two values" parser the
write path uses, withholds that pair from the fact block, and shows both values
under an explicit *conflicting records* heading that tells the model to ask
which is current. Facts about different subjects are never treated as a
conflict: "plant-a is 42 MW" and "plant-b is 50 MW" both stay recallable.

### The benchmark contract

`openjarvis.intelligence.benchmark` measures the pipeline instead of describing
it. `BENCHMARK_CONTRACT_ID` versions the record, and every record states the
model id, whether the run was scripted, where the plan came from
(`model`/`single`/`fallback`), task complexity, plan and answer grades with
per-check detail, execution and verification counts, recovery classification,
memory usage, and latency split by stage. `dump_records` writes the evidence and
`summarize` aggregates it.

A record names both the configured model (`model.id`) and every model that
actually served the run (`model.used`), and each executed step carries its
routing decision. This matters on a mixed-model host: on the Phase 10 baseline
the coordinator routed research and code steps with `prefer="quality"`, so a
plan configured for a 2B model executed a step on a resident 9B and then
reloaded the 2B for synthesis. Measured there, that swap cost about 20 s of load
per step and dominated step latency, and the record attributed the time
correctly instead of blaming the 2B.

Each executed step also carries engine-measured `perf` and its `memory`
provenance, and the benchmark records whether the step's routing was a
cost-ranked decision or the configured-model pin (see *Performance* below).
`perf` is empty when the engine exposes no counters, which is reported rather
than filled in with zeros.

Two properties keep the number honest:

* a scripted engine is labelled `scripted: true` and is never counted as proof
  of autonomous reasoning - it exercises the pipeline, not the model;
* latency is separated into model load, TTFT, understanding, routing probe,
  planning, step inference, tool time, verification, synthesis, memory
  retrieval and total wall time, so a slow run can be attributed rather than
  guessed. `probe_local_model` loads the model once at the pipeline's own
  context size, because a probe with a different `num_ctx` forces Ollama to
  reload mid-run and doubles the measured time.

## Performance: residency, cost and the swap budget

Routing that compares models on capability alone answers "which model is
better". On a 4 GB card the question that decides latency is "which model is
better *per second I actually have*". Measured on the reference laptop
(`qwen3.5:2b`, 3.1 GB, spills ~1 GB; `qwen3.5:9b`, 6.7 GB, only 1.6 GB reaches
VRAM): the 2B decodes at ~32.9 tok/s, the 9B at ~6.4 tok/s, and every switch
between them costs a 13-21 s reload. Capability alone sent research and code
steps - the ones that use the most tokens - to the slowest option.

`orchestration.residency` supplies the missing measurements:

| Value | Source | Failure mode |
|---|---|---|
| `VramState` | `nvidia-smi` | `unknown` (no driver, sandbox, no NVIDIA GPU) |
| `ResidentModel` | Ollama `/api/ps` (`size` vs `size_vram`) | `unknown` |
| `InferenceCost` | `ModelHealth` load/decode averages | omitted |

`ResidencyProbe.snapshot()` caches for `DEFAULT_TTL_S` (5 s) because
`nvidia-smi` alone costs 150-400 ms, too much inside a per-step decision, and
caches a failure as unknown for the same window so a down server is not polled
in a loop. It never raises.

Two rules keep the numbers honest:

* **Unmeasured is not free.** `costs_from` emits no entry for a model with no
  measurement; the router then falls back to capability-only scoring and sets
  `quality_limited=False`, rather than ranking a measured model against an
  unmeasured one (which silently rewards the unknown).
* **A tag is a file.** `qwen3.5:2b` and `qwen3.5:9b` are different resident
  models; only a *missing* tag normalises to `:latest`. Mistaking one for the
  other would price a call as warm when it pays a reload.

### Cost-aware routing

`ModelRouter.route(..., costs=...)` keeps capability as the **eligibility gate**
and lets measured cost decide among the eligible. A step below the measured
floor is still rejected with the reason that excluded it, so "the 2B cannot do
this" never becomes "the 2B was slower".

* `prefer="speed"` minimises predicted wall time, reload included. That is why
  a resident model can beat a model that decodes faster: 20 s of load buys more
  than the decode difference over a 160-token step.
* `prefer="quality"` maximises capability *per second*. A model that is 8 % more
  capable and nine times slower does not win a step the smaller model can serve.
  When this happens the decision carries `quality_limited: true` and
  `limited_from: <model>`, so a cheaper route is recorded as a deliberate
  trade, never as an equivalent choice.

The floor itself is measured, not chosen: an A/B on the reference laptop left
`return a - b` untouched on the 2B (which claimed success without calling a
tool) and fixed it on the 9B. `_KIND_REQUIREMENTS["code"]` therefore requires
`min_parameters_b=3.0`, just above the model that failed.

### Model residency and the configured model

A run stays on the configured model whenever that model satisfies the step
(`pin_configured_model=True`). On a small GPU the swap is the single most
expensive thing routing can choose, so "avoid a 20 s reload" outranks marginal
capability. When the configured model *cannot* satisfy a step, routing goes
elsewhere and records why - a pin that silently keeps a model that cannot do
the work is a quality downgrade, not a saving. `pin_configured_model=False`
exists so a measuring run exercises the router instead of the shortcut.

The pin is a **speed/answer-quality trade, not a free win**, and it is recorded
as such. It keeps the smaller configured model on steps the bigger one would
answer better, so:

* an explicit constructor argument always decides;
* `JARVIS_ROUTING_PIN_CONFIGURED_MODEL=0` (`false`, `no`, `off`) turns the
  default off for a run that would rather prefer capability and pay the reload;
* a pinned step's routing record carries `cost: {"pinned": true}`, which is
  distinguishable from a cost-ranked decision, and it does not claim
  `quality_limited` — pinning is a deliberate choice, not a measured
  near-tie.

Keep-alive completes the policy. The configured model keeps the long window
(`JARVIS_OLLAMA_KEEP_ALIVE`, 30 min by default) so the next request does not
re-pay the load. A model swapped in for one step gets the short window
(`JARVIS_OLLAMA_SWAP_KEEP_ALIVE`, 5 min) so it releases VRAM back to the
configured model instead of camping there for half an hour. An explicit
`keep_alive=` from the caller still wins over both.

### A step that did no work is redone, not accepted

Pinning the configured model is the largest speed win in the system, and it was
measured to cost reliability on two specific failure modes of the 2B. The
answer is not to route every tool step to the slow model — that reverses the
whole phase — but to notice the two cases where the step provably produced
nothing and redo **that step** on the strongest eligible model:

* **It claims a tool it never called.** The prose says "successfully used
  `browser_navigate`" while the step holds zero tool results, so the answer the
  user reads is built on nothing.
* **It "recovers" by dropping the tool.** The first call fails harmlessly, the
  retry answers in prose with no tool at all, and the step reports
  `recovered: true` while verifying nothing.

`_escalate_if_unfounded` allows escalation only when the step has **no tool
effect of its own to duplicate**: no verified, failed or unverified call, or (in
the second case) a failure `retry_can_duplicate_effect` already judges
effect-free. A step that really did something is never replayed on another
model, however odd its prose looks — a timeout might already have written the
file, and re-running it on the 9B would write it twice.

The second case also requires that the failed call was to a tool **this run
offers**. A step that invented `skill_web_search` did not abandon a working tool;
it guessed a name, and the bigger model gets the same tool list. Escalating that
spent a full 1024-token 9B pass on L5 and changed nothing, on a step whose
retrieved memory had already answered the question.

The record says what happened: `escalated_from` / `escalated_to`, a
`recovery.escalation` block with the reason, and the step's `routing` is rewritten
to name the model that actually ran it (the original decision's `cost.pinned`
becomes `false` with `escalated_by` naming the model it moved away from). The
benchmark's per-step evidence carries `recovery`, `escalated_from`,
`escalated_to`, `claimed_tools`, `abandoned_tool` and `tool_error`, so a report
can show *why* a step used the larger model instead of inferring it from a
timing. When no stronger model is installed, the step is left alone and the
existing claimed-tool audit reports the false claim; no recovery is invented.

Escalating on "the step's *instruction* names a tool" was measured and
**rejected**: every tool step names one, so it swapped models for all of them,
turning L2 into 280 s against the 213 s baseline for the same answer.

### An answer cannot deny evidence the run has

The synthesiser is asked to open with what the successful steps established and
never to omit a verified result because another step failed. The 2B still did
exactly that: on L4 the unreachable primary failed, the fallback fetched the page
and its reading was independently verified, and the answer said "no alternative
source was provided in the results" — contradicting its own receipt.

`_add_evidence_caveat` refuses that. It fires only when both halves hold: the
answer denies the run's evidence ("no alternative source", "none of the
results", …) **and** some step verified a call whose content can be quoted. The
model's sentence is kept; one machine-generated correction beneath it states what
was actually retrieved. A denial scoped to one call ("no data was retrieved from
that URL") is true and is left untouched, and a run with nothing verified has
nothing to correct.

### A remembered fact is an answer, not an absence of one

The request memory block is attached to the step when the step's own retrieval
finds nothing, so the same trust-filtered, project-scoped fact the planner saw is
available to the work that needs it. The 2B still went hunting for a tool: on L5
the request had retrieved "the atlas staging database is PostgreSQL 16", the step
spent its turn explaining that no such tool existed, and the delivered answer was
"no direct answer can be given… there are no verified values". The system held
the answer and told the user it had none.

`_add_memory_caveat` answers from memory in that exact case. It fires only when
the request carried a memory block and **no** step verified a tool call (a tool
result outranks memory). The quoted fact is taken from the block's own
`(fact, source: …)` lines and labelled as remembered data rather than a tool
result. An answer that already says something is never second-guessed.

The opposite failure is covered by the same guard. Re-run live, the block reached
the step and the 2B answered "The Atlas staging environment typically uses Amazon
Aurora Postgres" — a guess with no tool behind it, contradicting the memory it
had just been handed. So a second, narrower case fires: nothing verified, the
answer shares at least two subject terms with a remembered fact (so it is
*talking about* that fact, not merely asked in the same project), and it leaves
out a term the fact holds. The model's sentence is kept and one correction names
what memory records. A question in the same project about something else shares
no such terms and is untouched.

### A step is told which tools it can actually call

A plan step often names the tool it intends to use ("Open ... with
`http_request`"), and the plan is written before the run knows which subset of
tools it was given. Measured live, a step asked for `http_request` while the run
offered only browser tools: the 9B substituted a real tool and passed, the 2B
invented a tool named `None` and produced an unverified answer.

`_unavailable_tool_note` compares the tool names a step mentions (backticked, or
introduced by "with"/"using"/"via"/"tool"/"call") against the tools this run
actually provides, and appends one sentence naming the real ones when any are
missing. It is silent in the common case where the step's own tool exists, and
it deliberately does not match bare snake_case prose (`read_only`) or URL paths,
so ordinary goals are never rewritten.

### A fallback is not blocked by the failure it exists to handle

The planner prompt says an alternative route must not depend on the primary it
replaces. Measured live, the 2B planner still wrote `depends_on: [1]` for
"Read X; if it is unreachable, get the same report from Y" — so the failed
primary blocked the fallback and the run answered "the goal could not be
achieved" without ever trying the user's remedy. The Phase 10 baseline planned
those steps independently and the fallback ran.

`_fallback_relaxation` therefore lets a step run when **all** of its
dependencies are broken and its goal is phrased as handling that failure
("alternative", "fallback", "otherwise", "instead", "if it is unreachable").
It is deliberately narrow: a step that still consumes another step's output
keeps waiting or stays blocked, and a step without remedy phrasing keeps the
strict rule. The relaxation is not silent — the step carries
`relaxed_dependencies`, the run records that a backup path was taken, and the
failed step's prose is not offered to it as an input.

### A step knows why it failed, and what it still learned
`_declared_failure_category` reads the failing `ToolResult`'s own
`failure_category` and uses it as the classification hint, ahead of guessing
from the error prose. Measured live: `browser_navigate` returned "No URL
provided." with `failure_category: invalid_input`; the text matched no
invalid-input phrase, so the call classified as a generic tool error on a
*writing* tool, the retry gate refused, and the step ended unverified — even
though the tool had already said it never navigated anywhere. A declared
category that this module does not recognise is ignored rather than trusted.

The mirror case is a step that runs out of turns: its agent returns the stock
"Maximum turns reached without a final answer.", which is true but hides work
that succeeded. Measured live, such a step had made three verified browser calls
that read "42 megawatts", and synthesis — which only sees step content —
reported the page as unread and dropped the reading from the answer. When the
placeholder is the content and the step has successful tool results, the
coordinator quotes those results instead, prefixed with "The step ran out of
turns before writing a final answer, but its completed tool calls returned this
evidence". No evidence, no substitution: the placeholder stands.

A **retry keeps the request's retrieved memory**. The retry is the same step for
the same request, so it needs the same facts; the retry and the agent-takeover
paths used to re-run without them. Measured live on the memory scenario: the
first attempt named an unavailable tool, the retry then ran without the
remembered fact, and the 2B invented a database name — while its step record
showed `memory: {}` even though the request had retrieved a fact. Both paths now
pass `request_memory` through, so a recovered step still reports
`source: request_memory`.

### A person's "no" is an answer, not a failure

A confirmation refusal is a decision. Retrying the step afterwards asks the same
person the same question again and, if they are not watching, may run something
*else* in place of the action they stopped. `_human_refusal` reads the failing
tool result's own `refusal` metadata and makes it terminal: the step ends with
`retry_blocked`, `retryable: false`, and a message saying the decision stands.

This closed a real hole. Declaring `failure_category: permission_denied` made a
user's "no" look like an ordinary retryable policy failure, so a declined
`browser_type` re-ran and "recovered" by screenshotting the page — the run
reported a clean exit code for an action the user had refused. A policy denial
with no human decision (a scoped query refused by `allowed_dirs`, say) is still
retried, because the agent can correct its own request.

### Parallelism that does not thrash the card

Independent steps still run concurrently, but a group is run **serially** when
it would need more than one model, or when the one model it needs spills to
system RAM (two contexts multiplying PCIe traffic is slower than one at a time).
`parallel_groups` is only recorded when concurrency actually happened, so the
evidence never claims a parallel run that the guard prevented.

Each step also reports engine-measured `perf`: `load_ms` (the worst reload in
the step), token-weighted `decode_ms_per_token`, summed `prefill_ms` and
`total_ms`, and `calls`. A ReAct step makes several calls, so a single tiny call
cannot flatter the step's rate.

### Voice stage timing

`VoiceSessionManager.last_turn_timing` splits a turn into capture, STT, first
audio, TTS, reply and total, and is written on the failure path too
(`error_stage` names the stage that raised). `first_audio_ms` is the number that
matches "JARVIS feels slow": it is the delay from the end of STT to the first
chunk handed to the speaker, not the time to the full reply. TTS and STT are
both warmed in the background thread that starts with voice mode, because the
first transcription otherwise pays the Whisper load *after* the user has spoken.

### A timed-out model falls back, not re-runs

When a step fails with a classified `timeout` and produced **no tool results
and no tool error**, retrying the same model tends to time out the same way.
`_timeout_fallback` routes the step once to another eligible local model: the
timed-out model is excluded, and `requirements_for_step` plus local-only
routing still decide eligibility, so a timeout never sends work to a model that
cannot do the step. The step record carries
`recovery.timeout_fallback {"from", "to", "reason"}` and the routing reasons
include `timeout fallback from <model>`; a successful retry is marked
`recovered: true` with the timeout failure preserved as `initial_failure`.

A timeout after any tool call returned is **not** replayed on another model:
its effect is unknown, so it keeps the existing `retry_blocked` report. The
same rule applies to a human refusal (terminal, `retryable: false`).

### Durable orchestration and cancellation

Orchestrated runs can checkpoint each step in the shared workflow state store
(`JARVIS_DURABLE_ORCHESTRATION=1` opts JarvisAgent in; `openjarvis.workflow`
uses it by default when given a store). A cancelled run is terminal:
`RUN_CANCELLED` / `STEP_CANCELLED` are persisted, the execution loop checks for
cancellation before starting the next step, synthesis is skipped with an
explicit "Run cancelled after N of M step(s)" answer, and `resume()` refuses a
cancelled run. Cancellation is stored in SQLite so a separate process can stop
a run:

```bash
jarvis workflow cancel RUN_ID --reason "operator cancelled"
jarvis workflow show RUN_ID     # lists run_cancelled / step_cancelled events
```

Cancelled steps are reported distinctly from blocked dependency failures:
`StepOutcome.cancelled`, `progress.cancelled` in the orchestration summary, and
a `cancelled:` line in the `jarvis ask` X-Ray footer. `cancel_run` is
idempotent, lock-aware (it does not overwrite a step that is running under the
execution lock; that process records its real outcome and stops), and refuses
an already succeeded run. Cancelled runs can never be resumed or later
overwritten as succeeded.
