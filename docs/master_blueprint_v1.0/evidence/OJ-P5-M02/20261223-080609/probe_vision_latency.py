"""OJ-P5-M02 isolated latency/reliability probe.

Real local measurements:
  * capture_screen() full virtual desktop vs 640x480 region crop (timing only;
    no screenshot bytes or OCR text are persisted),
  * capture_screen(include_ocr=True) real local OCR confidence/lines count,

Deterministic simulated measurements:
  * OCR-first pipeline with a fake provider (no model call),
  * slow-provider timeout and bounded retry with fake providers.

NOT verified live: VLM model inference latency (Ollama has no loaded model and
a cold qwen3.5:4b CPU QA takes ~130 s per P12-M01). That part is labelled
simulated/not_verified in vision_benchmark.json.
"""

from __future__ import annotations

import base64
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from openjarvis.vision.capture import CapturedImage, capture_screen
from openjarvis.vision.inputs import ImageInput
from openjarvis.vision.ocr import empty_ocr, heuristic_ocr_confidence, normalize_ocr
from openjarvis.vision.provider import VisionInferenceError, VisionResult
from openjarvis.vision.service import VisionService, VisionTimeoutError

EV = Path(__file__).resolve().parent
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
OCR_RECORD = {
    "available": True,
    "lines": [
        {"text": "Quarterly Revenue Chart", "bounds": {"x": 1, "y": 2, "width": 3, "height": 4}},
        {"text": "Sales: 120 units", "bounds": {"x": 1, "y": 8, "width": 3, "height": 4}},
    ],
    "total_lines": 2,
    "truncated": False,
    "language": "en-US",
    "reason": "",
}
log_lines: list[str] = []


def log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}"
    print(line)
    log_lines.append(line)


class FakeProvider:
    def __init__(self, *, content: str = "simulated model answer", errors: int = 0, delay: float = 0.0):
        self.content = content
        self.errors = errors
        self.delay = delay
        self.calls = 0

    def understand(self, request, *, preferred_model="", temperature=0.2, max_tokens=1024):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.calls <= self.errors:
            raise VisionInferenceError(f"simulated transient failure #{self.calls}")
        return VisionResult(
            content=self.content,
            engine="simulated",
            requested_model=preferred_model or "qwen3.5:4b",
            actual_model=preferred_model or "qwen3.5:4b",
            model_identity_source="simulated",
        )


def fake_capture() -> CapturedImage:
    return CapturedImage(
        image=ImageInput.from_bytes(PNG, source_name="simulated.png"),
        source="screen",
        width=1,
        height=1,
        ocr=dict(OCR_RECORD),
        metadata={"simulated": True},
    )


def timed(fn, runs: int = 3) -> list[float]:
    times: list[float] = []
    for _ in range(runs):
        start = time.monotonic()
        fn()
        times.append(round((time.monotonic() - start) * 1000, 2))
    return times


def p95(samples: list[float]) -> float:
    # Small-sample conservative P95: maximum observed (documented in report).
    return max(samples)


def main() -> int:
    checks: dict[str, bool] = {}
    benchmark: dict = {
        "mission": "OJ-P5-M02",
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment": sys.version.split()[0],
        "baseline_p12_m01": {
            "vision_component": "vision_capture_screen",
            "p50_ms": 1298.846,
            "p95_ms": 1523.511,
            "baseline_m6_ms": 129750.0,
        },
    }

    # 1) Real screen capture: full vs region (timing + metadata only).
    log("real capture: full virtual desktop (3 runs)")
    full_runs = []
    full_meta: dict = {}
    for _ in range(3):
        start = time.monotonic()
        cap = capture_screen(max_width=1280, max_height=800, include_ocr=False, include_windows=False, timeout=15.0)
        ms = round((time.monotonic() - start) * 1000, 2)
        full_runs.append(ms)
        full_meta = {
            "width": cap.width,
            "height": cap.height,
            "byte_length": cap.image.size_bytes,
            "scaled": bool(cap.metadata.get("scaled")),
            "simulated": bool(cap.metadata.get("simulated")),
        }
    checks["real_full_capture"] = full_meta.get("simulated") is False and full_meta["width"] > 0

    log("real capture: 640x480 region (3 runs)")
    region_runs = []
    region_meta: dict = {}
    for _ in range(3):
        start = time.monotonic()
        cap = capture_screen(
            max_width=1280, max_height=800, include_ocr=False, include_windows=False, timeout=15.0,
            region=(0, 0, 640, 480),
        )
        ms = round((time.monotonic() - start) * 1000, 2)
        region_runs.append(ms)
        region_meta = {
            "width": cap.width,
            "height": cap.height,
            "byte_length": cap.image.size_bytes,
            "scaled": bool(cap.metadata.get("scaled")),
            "region": cap.metadata.get("region"),
            "region_requested": cap.metadata.get("region_requested"),
            "simulated": bool(cap.metadata.get("simulated")),
        }
    checks["real_region_capture"] = (
        region_meta.get("simulated") is False
        and region_meta.get("region_requested") == {"x": 0, "y": 0, "width": 640, "height": 480}
        and isinstance(region_meta.get("region"), dict)
        and region_meta["width"] > 0
    )

    log("real OCR capture (1 run; text not persisted)")
    ocr_cap = capture_screen(max_width=1280, max_height=800, include_ocr=True, include_windows=False, timeout=25.0)
    ocr_norm = normalize_ocr(ocr_cap.ocr)
    heuristic_conf = heuristic_ocr_confidence(ocr_norm["lines"], available=bool(ocr_norm["available"]))
    ocr_meta = {
        "available": bool(ocr_norm["available"]),
        "lines": len(ocr_norm["lines"]),
        "total_lines": int(ocr_norm["total_lines"]),
        "truncated": bool(ocr_norm["truncated"]),
        "language": ocr_norm.get("language") or "",
        "reason": ocr_norm.get("reason") or "",
        "confidence": float(ocr_norm.get("confidence") or 0.0),
        "heuristic_confidence": heuristic_conf,
        "text_persisted": False,
    }
    checks["real_ocr_confidence"] = 0.0 <= ocr_meta["confidence"] <= 1.0 and "confidence" in ocr_norm

    # 2) OCR-first deterministic pipeline (simulated provider must not be called).
    log("simulated OCR-first pipeline")
    provider = FakeProvider()
    service = VisionService(None, "", provider=provider, screen_capture=lambda **_: fake_capture())
    start = time.monotonic()
    ocr_first_result = service.analyze(question="Read the chart.", source="screen", ocr_first=True, timeout=30.0)
    ocr_first_ms = round((time.monotonic() - start) * 1000, 2)
    ocr_first_payload = {
        "simulated": True,
        "provider": ocr_first_result.provider,
        "provider_calls": provider.calls,
        "answer_lines": len(ocr_first_result.answer.splitlines()),
        "ocr_confidence": ocr_first_result.ocr.get("confidence"),
        "timings": dict(ocr_first_result.timings),
        "wall_ms": ocr_first_ms,
    }
    checks["ocr_first_skips_model"] = (
        ocr_first_result.provider == "ocr-first"
        and provider.calls == 0
        and ocr_first_result.timings.get("ocr_first") == 1
    )

    # 3) Timeout: slow provider must fail fast and never retry.
    log("simulated slow-provider timeout")
    slow = FakeProvider(delay=0.4)
    slow_service = VisionService(
        None, "", provider=slow, screen_capture=lambda **_: fake_capture()
    )
    timeout_error = ""
    slow_elapsed = 0.0
    start = time.monotonic()
    try:
        slow_service.analyze(
            question="q", source="screen", include_ocr=True, ocr_only=False,
            ocr_first=False, timeout=0.12, retries=2,
        )
    except VisionTimeoutError as exc:
        timeout_error = str(exc)
    slow_elapsed = round((time.monotonic() - start) * 1000, 2)
    timeout_payload = {
        "simulated": True,
        "raised": bool(timeout_error),
        "message": timeout_error,
        "elapsed_ms": slow_elapsed,
        "provider_calls": slow.calls,
        "retries_requested": 2,
    }
    checks["timeout_clear_error"] = bool(timeout_error) and "timed out" in timeout_error
    checks["timeout_not_retried"] = slow.calls == 1
    checks["timeout_fast"] = slow_elapsed < 400

    # 4) Bounded retry: transient failures then recovery; exhaustion bounded at 3.
    log("simulated bounded retry")
    flaky = FakeProvider(errors=2)
    flaky_service = VisionService(
        None, "", provider=flaky, screen_capture=lambda **_: fake_capture()
    )
    flaky_result = flaky_service.analyze(
        question="q", source="screen", ocr_first=False, timeout=10.0, retries=2
    )
    exhausted = FakeProvider(errors=99)
    exhausted_service = VisionService(
        None, "", provider=exhausted, screen_capture=lambda **_: fake_capture()
    )
    exhausted_error = ""
    try:
        exhausted_service.analyze(
            question="q", source="screen", ocr_first=False, timeout=10.0, retries=99
        )
    except VisionInferenceError as exc:
        exhausted_error = str(exc)
    retry_payload = {
        "simulated": True,
        "recovered_answer": flaky_result.answer,
        "recovered_calls": flaky.calls,
        "recovered_attempts": flaky_result.timings.get("model_attempts"),
        "retries_requested": 2,
        "exhausted_calls": exhausted.calls,
        "exhausted_error": exhausted_error,
        "max_retries_constant": 2,
    }
    checks["retry_recovers"] = flaky.calls == 3 and flaky_result.answer == "simulated model answer"
    checks["retry_bounded"] = exhausted.calls == 3 and bool(exhausted_error)

    # 5) Region API validation and non-screen rejection (pure function).
    from openjarvis.vision.capture import VisionCaptureError, parse_region

    checks["region_reject_zero"] = False
    try:
        parse_region((0, 0, 0, 10))
    except VisionCaptureError:
        checks["region_reject_zero"] = True
    service_region_rejected = False
    try:
        service.analyze(question="q", image_paths=[], region=(0, 0, 10, 10))
    except VisionCaptureError:
        service_region_rejected = True
    checks["region_non_screen_rejected"] = service_region_rejected

    benchmark["real_components"] = {
        "screen_capture_full": {
            "runs_ms": full_runs,
            "p50_ms": round(sorted(full_runs)[len(full_runs) // 2], 2),
            "p95_ms": p95(full_runs),
            "meta": full_meta,
        },
        "screen_capture_region_640x480": {
            "runs_ms": region_runs,
            "p50_ms": round(sorted(region_runs)[len(region_runs) // 2], 2),
            "p95_ms": p95(region_runs),
            "meta": region_meta,
        },
        "screen_capture_ocr": ocr_meta,
    }
    benchmark["simulated_components"] = {
        "ocr_first_pipeline": ocr_first_payload,
        "timeout": timeout_payload,
        "bounded_retry": retry_payload,
    }
    benchmark["targets"] = {
        "cpu_p95_target_ms": 120000.0,
        "p95_method": "max of 3 real runs for deterministic small sample; VLM model path not run live",
        "vlm_live_qa": {
            "verified": False,
            "reason": (
                "Ollama /api/ps reported no loaded model and cold qwen3.5:4b CPU QA "
                "takes ~130 s (P12-M01 baseline_m6_ms=129750.0)."
            ),
        },
    }
    real_p95 = max(benchmark["real_components"]["screen_capture_full"]["p95_ms"],
                   benchmark["real_components"]["screen_capture_region_640x480"]["p95_ms"])
    benchmark["targets"]["real_local_component_p95_ms"] = real_p95
    benchmark["targets"]["real_local_p95_within_120s"] = real_p95 <= 120000.0
    benchmark["targets"]["baseline_m6_within_120s"] = 129750.0 <= 120000.0
    benchmark["targets"]["baseline_m6_deviation_ms"] = round(129750.0 - 120000.0, 1)
    benchmark["targets"]["baseline_m6_deviation_pct"] = round((129750.0 / 120000.0 - 1) * 100, 2)

    result = {
        "mission": "OJ-P5-M02",
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "probe_ok": all(checks.values()),
        "checks": checks,
        "checks_passed": sum(1 for v in checks.values() if v),
        "checks_total": len(checks),
        "benchmark_file": "vision_benchmark.json",
    }
    (EV / "vision_benchmark.json").write_text(json.dumps(benchmark, ensure_ascii=False, indent=2), encoding="utf-8")
    (EV / "probe_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"checks {result['checks_passed']}/{result['checks_total']} probe_ok={result['probe_ok']}")
    log(f"real full runs ms={full_runs}; region runs ms={region_runs}; ocr confidence={ocr_meta['confidence']} lines={ocr_meta['lines']}")
    log(f"ocr-first simulated wall={ocr_first_ms}ms provider_calls={provider.calls}")
    log(f"timeout elapsed={slow_elapsed}ms calls={slow.calls}; retry recovered={flaky.calls} exhausted={exhausted.calls}")
    (EV / "probe.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    return 0 if result["probe_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
