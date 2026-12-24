# Production Routing: Three Qwen3.5 Tiers with Measured Offload

Phase 14. Turns the Phase 12 capability evidence and the Phase 13 GPU-offload
measurements into a working routing path in the product.

Two things ship together, and they are deliberately independent:

1. **Placement** — every Ollama request now carries the measured `num_gpu` for
   its model, applied by the engine itself.
2. **Selection** — a `tiered` router policy that sends work to 2B, 4B or 9B
   according to what each was measured to be good at.

Either can change without disturbing the other, which is what makes them
testable separately.

---

## What changed

| File | Change |
|---|---|
| `src/openjarvis/engine/offload.py` | **New.** Measured per-model layer profile + resolution rules |
| `src/openjarvis/engine/ollama.py` | `_ollama_request_options` now takes `model` and fills `num_gpu` from the profile |
| `src/openjarvis/learning/routing/tiered_policy.py` | **New.** `TieredRouterPolicy`, registered as `"tiered"` |
| `src/openjarvis/learning/__init__.py` | Registers the tiered policy alongside heuristic/learned |
| `src/openjarvis/core/config.py` | Documents `tiered` as a valid `learning.routing.policy` value |
| `tests/engine/test_offload_profile.py` | **New.** 17 profile/resolution tests |
| `tests/engine/test_ollama_runtime_options.py` | +4 tests that the profile reaches the request |
| `tests/learning/routing/test_tiered_policy.py` | **New.** 24 routing + stickiness tests |

No routing default was flipped. See [Activation](#activation).

---

## Placement: why it lives in the engine

The value of the Phase 13 measurement is that it applies to *every* request. A
call site that forgets to pass `num_gpu` silently falls back to Ollama's
auto-fit — the path measured at 12 tok/s instead of 33 on the 4B.

So resolution happens in `_ollama_request_options`, the one function every
Ollama request body is built through:

```
caller passes num_gpu   ->  used verbatim (nothing is overridden)
otherwise, model known  ->  measured value for that model
otherwise               ->  omitted, Ollama decides
```

An unknown model gets **no** value. The profile never invents a number for a
model it has no measurement for.

```python
MEASURED_OFFLOAD = {
    "qwen3.5:2b": 25,   # 46.4 tok/s, 3139 MB
    "qwen3.5:4b": 0,    # CPU-only since 2026-12-18 (Mission 6); see
                        # gpu-offload-optimization.md Addendum
    "qwen3.5:9b": 20,   # 10.4 tok/s, 3759 MB (cannot fit fully)
}
```

> **Correction (2026-12-18):** the Phase 14 routing document above this note
> originally showed `"qwen3.5:4b": 33` with the Phase 13 measurement comment.
> The production profile has been `0` (CPU-only) since the Mission 6
> re-measurement, recorded in the dated addendum of
> `gpu-offload-optimization.md`. No code changed here; this table now matches
> `src/openjarvis/engine/offload.py`.

Overrides, for a machine that is not the reference laptop:

| Variable | Effect |
|---|---|
| `JARVIS_NUM_GPU` | One value for every model (`all` = every layer) |
| `JARVIS_OFFLOAD_PROFILE` | `off` to disable, or `model=layers,model=layers` to replace |

### Verified end-to-end

Calling the production engine **without** passing `num_gpu` (Phase 14 snapshot,
2026-12-13):

```
qwen3.5:2b   profile= 25 log=25/25 vram=2.53/2.53 GB  10.4s  PASS
qwen3.5:4b   profile= 33 log=33/33 vram=3.32/3.32 GB  11.7s  PASS   <- historical
qwen3.5:9b   profile= 20 log=20/33 vram=3.85/6.69 GB  17.4s  PASS
```

`vram=used/total` from `/api/ps`: the 2B and 4B are 100 % resident, and the 9B
holds 20 of its 33 layers on the GPU exactly as measured. Layer counts come from
Ollama's own log (`offloaded N/M layers`), not from what was requested.

> **Current state (2026-12-18):** the 4B row above is the Phase 14 record from
> before the Mission 6 re-measurement. Since then the engine sends `num_gpu=0`
> for `qwen3.5:4b`, so it runs CPU-only (0 MB VRAM). The 2B (25) and 9B (20)
> rows are unchanged. See `gpu-offload-optimization.md` Addendum.

---

## Selection: the tiered policy

Registered in `RouterPolicyRegistry` as `"tiered"`, so it is selectable the same
way `heuristic` and `learned` are — no new plumbing in the CLI or server.

| Tier | Model | When |
|---|---|---|
| fast | `qwen3.5:2b` | urgency ≥ 0.80, **or** complexity ≤ 0.20 — and never for word problems or proofs |
| default | `qwen3.5:4b` | everything else |
| deep | `qwen3.5:9b` | only when explicitly requested |

Three rules carry all the measured judgement:

- **Difficulty never escalates by itself.** Phase 12 found the 9B was not more
  accurate than the 4B on any hard category while being 3× slower and 1–2 GB
  hungrier. So `complexity_score=0.95` still routes to the 4B. Escalation
  requires `metadata["escalate"]`, `metadata["allow_escalation"]`,
  `metadata["deep"]`, or `metadata["tier"] == "deep"`.
- **The 2B is never given multi-step arithmetic.** This is the single measured
  capability boundary: it got percentage problems wrong where the 4B and 9B got
  them right. Neither low complexity nor high urgency buys it back. Trivial
  arithmetic (`2+2`, complexity ≤ 0.20) is still allowed, because that is not the
  case it failed.
- **Missing tiers degrade downward, never upward.** With only the 4B installed,
  every request gets the 4B. Asking to escalate on a host without the 9B returns
  the 4B rather than pretending the escalation happened.

Size matching is tokenised, so a `qwen3.5:12b` model is never mistaken for the
`2b` tier.

### Escalation changes the model, not the tool protocol

Deep escalation picks a larger model; it does not give that model a new set of
tools, and it must not change how a tool call is read. A 9B asked an explanation
question still has no tool to call, and live it says so in the protocol's own
vocabulary: `Action: None`. That word is treated as *no call*, not as a tool
named `None` — one corrective observation is offered and then the answer is
taken. See `agents/tool_actions.py` and D10 in
[phase14-production-verification.md](phase14-production-verification.md).

The same applies inside a planned step: a specialist with no useful tool answers
in prose, and the step is graded on the tools it actually ran. A call that never
happened can neither fail a step nor contribute evidence.

### Stickiness

Routing is sticky **per session** (`metadata["session_id"]`). This is not a
nicety — a tier flip is expensive:

- a cold reload costs 4.4 s (2B) or 5.2 s (4B), measured in Phase 13; Phase 14
  re-measured a full 2B→4B switch at 9.5 s and 4B→9B at 14.5 s;
- the 4B at 33/33 left ~161 MB of VRAM (Phase 13); the current CPU-only 4B
  uses 0 MB VRAM but a GPU swap still evicts and re-stages (see the dated
  addendum in `gpu-offload-optimization.md`).

Without stickiness, a conversation alternating between "hi" and a hard question
would thrash between two models and pay both penalties. With it, the first
decision holds for the session, except that escalation may move it **up** — a
conversation that needed the 9B does not get dragged back down to a model that
already failed it. `forget_session()` releases the pin.

!!! warning "Not yet in effect in the shipped entry points"
    `RouterPolicyRegistry.create()` returns a new instance every call, and both
    `jarvis ask` and `AgentExecutor` create a policy per invocation or tick. The
    pin therefore has nothing to persist to. The behaviour is correct and tested
    for any caller that holds one policy instance (a multi-turn loop, a server
    that caches the instance), but today no shipped path does. Use
    `metadata["session_id"]` from such a caller; a durable store would be needed
    to make a one-shot CLI benefit.

This builds on machinery that already existed: the engine gives the preferred
model a 30-minute keep-alive and any swapped-in model a 5-minute one, so a
session's model is held resident while an excursion releases VRAM afterwards.

---

## Activation

The policy ships registered but **not** selected, because five tests in
`tests/core/test_config.py` and `tests/core/test_config_phase4.py` pin
`heuristic` as the default, including one named
`test_backward_compat_default_policy`. Changing it would rewrite a deliberate
backward-compatibility guarantee, which is not a decision this phase should make
silently.

To turn it on:

```bash
jarvis config set learning.routing.policy tiered
```

or per invocation with `--route tiered`. Naming a non-default policy *is* the
opt-in: it applies even when `[learning] enabled = false`, because that flag
gates the trace-driven learning loop, not routing. The default `heuristic` with
learning disabled still means "no routing", which is the guarantee above.

The offload profile, by contrast, is **already active** — it needs no opt-in,
because it cannot change which model runs.

See [phase14-production-verification.md](phase14-production-verification.md) for
the investigation that found the activation defect and the measured evidence
behind these rules.

---

## Evidence and limits

Test results on this change:

| Suite | Result |
|---|---|
| `tests/engine`, `tests/learning`, `tests/orchestration` | 1817 passed, 28 skipped |
| `tests/core`, `tests/cli/test_ask_router.py` | 513 passed, 3 skipped |
| New Phase 14 tests | 45 passed |

Where the evidence is thin, honestly:

- **The rule thresholds are calibrated to Phase 12 samples, not to a large
  labelled set.** `complexity_score ≤ 0.20` aligns with the existing
  `HeuristicRouter` low band so the two routers disagree about the same queries,
  which is deliberate — but it is a borrowed boundary, not a tuned one.
- **Stickiness assumes the caller supplies `session_id`.** Without it the policy
  is stateless per request, which reintroduces the swap cost. Nothing enforces
  that a caller passes one.
- **Two models resident at once was never measured** (Phase 13 forbade
  concurrency), so the interaction between a 9B escalation and a pinned 4B is
  reasoned about, not observed.
- **The 4B's 161 MB headroom is the fragile part of the whole design.** If
  anything else claims the card, the pinned 4B can fail to load; the documented
  fallback is `JARVIS_OFFLOAD_PROFILE="qwen3.5:4b=32"`.

---

## Artifacts

| Path | Contents |
|---|---|
| `src/openjarvis/engine/offload.py` | Profile and resolution |
| `src/openjarvis/learning/routing/tiered_policy.py` | Policy |
| `tests/engine/test_offload_profile.py` | Profile tests |
| `tests/learning/routing/test_tiered_policy.py` | Routing tests |
| scratch `p14_engine_offload_verify.py` | Live end-to-end verification |

Phase 12 and Phase 13 documents and artifacts are unmodified.
