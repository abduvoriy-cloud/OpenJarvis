# Visual understanding architecture

## Existing path

`Message.images` carries base64 image bytes through `messages_to_dicts()` to the
Ollama chat payload. `jarvis ask --image` and `--screen` currently read bytes and
attach them to a direct engine request. The engine registry and orchestration
capability probe already expose evidence-backed `supports_vision`; the existing
`ModelRouter` rejects models without confirmed vision support when a request
requires vision.

The CLI now validates image signatures and bounded sizes, then calls the
provider below. It rejects remote engines and local engines without a validated
image transport/capability path before inference. Explicit `--agent` plus image
input fails clearly because the coordinator does not yet carry image content.

## New safe foundation

```text
bytes/base64
  → ImageInput (signature + encoded-data validation, bounded size)
  → VisionRequest (bounded image count/aggregate size, text-only history)
  → LocalEngineVisionProvider
      → available_models (installed models only)
      → ModelRouter (needs_vision, local-only)
      → existing InferenceEngine.generate(Message.images)
  → VisionResult (content, requested model, provider-reported model, fallback events)
```

The adapter reuses `available_models`, `ModelCapabilities`, `ModelRouter`,
`Message.images`, and `InferenceEngine`; it adds no registry or third-party
image library. It currently accepts Ollama only because the repository's proven
image serialization uses Ollama's `images` message field. It permits one
bounded retry on a different eligible local vision model. If no installed model
has positively reported vision support, it fails before inference rather than
guessing. A response's `actual_model` is populated only when the engine reports
it; otherwise `model_identity_source` is `unreported`.

## Boundaries and remaining work

- The input layer checks a supported file signature, base64 validity, and size.
  It does not fully decode image files, inspect dimensions, strip metadata, or
  resize; those need a vetted image decoder and explicit dependency decision.
- Image bytes remain in memory only for the inference call. `source_name` is
  reduced to a basename and is not sent to the model.
- The provider is local-only. It does not start Ollama, pull models, or use a
  cloud fallback.
- The CLI's direct `--image`/`--screen` path uses this provider and preserves
  text-only memory context plus instrumented inference. Image requests with
  `--agent` are rejected until the coordinator can carry validated image
  content without dropping it.
- The provider returns structured metadata around textual model output. OCR
  heuristics and the OCR-first fallback live in `vision/ocr.py` and
  `vision/service.py`; bounding boxes, UI element grounding, image
  preprocessing, and visual action verification are not implemented.
- Live local vision inference was verified post-v1.0 (OJ-P24-M01) with the
  production default model `qwen3.5:4b` on Ollama, CPU-only (`size_vram=0`):
  synthetic color/shape QA answers were correct, warm P50 was 500 ms (max
  688 ms over 3 runs), cold load+QA was 29.25 s, and the OCR-first
  low-confidence fallback warning path was exercised. See
  `docs/master_blueprint_v1.0/evidence/OJ-P24-M01/20261225-070107/`.
