# High-impact capability gaps

This snapshot focuses on vision, autonomous orchestration, computer control,
agent coordination, and action verification. It records what the repository
already provides and the next dependencies; it does not replace
`JARVIS_GAP_ANALYSIS.md` or the workflow roadmap owned by FreeCode.

## Capability status

| Area | Existing foundation | Missing or weak boundary | Dependencies and security implications | Status |
|---|---|---|---|---|
| Vision | `Message.images`, engine serialization, Ollama image payloads, `supports_vision` evidence, CLI image/screen capture, local `ModelRouter` requirement | No decode, dimensions, resize, structured OCR/regions, or visual action grounding. The CLI direct path now uses the validated local provider; explicit agent mode is rejected until image context can travel through orchestration. | Use existing engine/router and require positively confirmed local vision support. Add a vetted decoder before inspecting dimensions or resizing. Prevent unannounced cloud egress. | CLI validation, local-only Ollama routing, confirmed capability checks, and bounded fallback are implemented. Real inference is unverified. |
| Autonomous orchestration | `IntelligencePipeline`, heuristic understanding, structured `Plan`, coordinator step graph, per-step capability routing, health filtering, bounded recovery/reassignment, permission checks, memory context, verification receipts | The request-to-inference route was advisory; that integration is now applied by `JarvisAgent`. Provider-reported model identity is now included for answer/step inference when the provider returns it. Durable resume for a live coordinator run is not established by this change. | Keep one request route as coordinator base; retain step-level capability override. Recovery of side-effecting steps must continue to honor duplicate-effect checks and approval gates. Durable resume must use the separate workflow-state design, not an in-memory retry. | Router integration implemented; automated runtime verification blocked by the missing Python interpreter. Workflow durability remains with FreeCode's roadmap. |
| Computer control | Playwright browser navigation/extraction/click/type/screenshot tools; confirmation declarations on consequential click/type actions; browser evidence verifiers; scoped paths and operation receipts | Browser control is not general desktop/app control. Visual screenshots are not yet routed through the new vision provider for grounded UI target identification. | Keep approval bound to exact action arguments, use least-privilege tools, capture before/after state, and require independent verification. Do not turn visual model output directly into an unreviewed action. | Browser foundations exist; desktop control and visual grounding remain future work. |
| Agent coordination | Coordinator plans, selects specialists, shares bounded history/memory, detects conflicts, records health and recovery, and returns step receipts | Planning remains a model-produced plan validated by code; there is no evidence here of durable coordinator checkpoints across process restart. Cross-agent handoffs still need explicit result contracts and restart semantics. | Persist stable task/step IDs, inputs, approvals, idempotency state, model identities, and receipts together. Resume only steps whose side-effect state is known. | Existing coordinator is reused; persistence/resume is not changed here. |
| Tool execution verification | `ToolExecutor` gates calls, binds approvals, mints receipts, and invokes registered verifiers; coordinator uses receipts rather than prose to grade outcomes | Verification coverage varies by tool. A successful return alone is not proof of an external state change. Browser evidence does not generalize to filesystem, process, channels, or arbitrary desktop actions. | Add one narrowly scoped verifier per consequential tool and negative tests for false claims. Keep the receipt authority inside the executor and do not accept model-authored verification. | Existing controls preserved; broader tool verifier coverage remains separate work. |
| Cross-capability integration | CLI, server, memory providers, agent manager, coordinator, and tools have integration seams; `AgentContext` carries per-request state | Visual input works only through direct inference; task planning/tool workflows use `JarvisAgent`. Consequently an image cannot yet flow through one request that reasons, uses approved tools, and verifies the resulting action. | A future multimodal request context should carry validated image references/bytes, routing evidence, explicit privacy mode, and data-lifetime policy. Tool calls must stay behind current approvals and receipts. | Direct CLI path integrated; no end-to-end multimodal agent workflow claimed. |

## Recommended sequence

1. Restore the Python runtime, run the router and vision mock tests, then run
   the broader orchestration, engine, CLI, memory, and tool suites.
2. Integrate `LocalEngineVisionProvider` into the image CLI path only after
   adapting existing CLI contracts and ensuring cloud engines cannot receive
   image bytes under the local-only policy.
3. Choose and approve a small image decoder/preprocessor dependency or a vetted
   platform implementation. Enforce pixel-count limits before decoding and
   normalize orientation/metadata without retaining originals unnecessarily.
4. Connect browser screenshots to validated vision requests, but keep target
   choice advisory until a user approves the exact action; verify the browser
   state after acting.
5. Continue workflow resume work in its existing owner-controlled design. Make
   each action's approval and receipt durable before resuming a process that may
   have stopped after an external side effect.

## Hardware and runtime evidence

The target RTX 2050 has 4 GB VRAM and the host has 16 GB RAM. No vision model is
assumed to be installed or practical on that device. The provider selects only
models listed by the active engine whose local capability probe explicitly
confirms vision. During this sprint the local Ollama endpoint was unavailable,
so no installed-model inventory, load measurement, latency, or real visual
inference result is claimed. The mock tests do not require network access or
model downloads.
