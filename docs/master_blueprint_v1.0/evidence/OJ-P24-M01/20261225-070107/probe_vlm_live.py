"""Live VLM QA / latency probe for the local Ollama vision path.

Uses a temp OPENJARVIS_HOME copied from the live config (the live home is never
written). Generates two synthetic PNG images (red circle, blue square), then
runs the real VisionService with the production default model qwen3.5:4b:

* cold image QA (includes any model load time),
* 3 warm image QA runs (latency statistics),
* a real OCR-first fallback (high threshold forces the model path),
* /api/ps snapshots before/after to record the observed CPU/GPU placement.

No live config, DB, or vision store is touched; images/answers are synthetic.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import statistics
import struct
import sys
import time
import urllib.request
import zlib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
WORK = Path(r"C:\Users\i7\AppData\Local\Temp\opencode\oj-vlm-qa")
HOME = WORK / "home"
LIVE_CONFIG = Path.home() / ".openjarvis" / "config.toml"
MODEL = "qwen3.5:4b"

# Prepare the temp home before importing openjarvis so every runtime path
# resolves there.
WORK.mkdir(parents=True, exist_ok=True)
HOME.mkdir(parents=True, exist_ok=True)
shutil.copyfile(LIVE_CONFIG, HOME / "config.toml")
os.environ["OPENJARVIS_HOME"] = str(HOME)

from openjarvis.cli.vision_cmd import _resolve_runtime  # noqa: E402
from openjarvis.core.config import load_config  # noqa: E402
from openjarvis.vision.observations import VisualObservationStore  # noqa: E402
from openjarvis.vision.service import VisionService  # noqa: E402


def write_png(path: Path, width: int, height: int, pixel_fn) -> None:
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend(pixel_fn(x, y))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )


def make_images() -> tuple[Path, Path]:
    circle = WORK / "red_circle.png"
    square = WORK / "blue_square.png"

    def circle_px(x: int, y: int) -> tuple[int, int, int]:
        dx, dy = x - 160, y - 120
        if dx * dx + dy * dy <= 70 * 70:
            return (220, 20, 20)
        return (255, 255, 255)

    def square_px(x: int, y: int) -> tuple[int, int, int]:
        if 90 <= x <= 230 and 70 <= y <= 190:
            return (20, 60, 220)
        return (255, 255, 255)

    write_png(circle, 320, 240, circle_px)
    write_png(square, 320, 240, square_px)
    return circle, square


def ps_snapshot() -> dict:
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:11434/api/ps", timeout=5
        ) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def tags_snapshot() -> list[dict]:
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:11434/api/tags", timeout=5
        ) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [
            {
                "name": m.get("name"),
                "parameter_size": (m.get("details") or {}).get("parameter_size"),
                "capabilities": m.get("capabilities"),
            }
            for m in data.get("models", [])
        ]
    except Exception as exc:  # noqa: BLE001
        return [{"error": f"{type(exc).__name__}: {exc}"}]


def p50(values: list[float]) -> float:
    return round(statistics.median(values), 1)


def p95_small(values: list[float]) -> float:
    # Conservative small-sample P95: maximum observed (same convention as P5-M02).
    return round(max(values), 1)


def summarize(result, wall_ms: float) -> dict:
    payload = result.to_dict()
    return {
        "answer": payload["answer"].strip(),
        "provider": payload["provider"],
        "model": payload.get("model"),
        "warnings": payload.get("warnings"),
        "timings": payload.get("timings"),
        "wall_ms": round(wall_ms, 1),
        "images": [
            {k: v for k, v in item.items() if k in ("source", "width", "height", "byte_length", "simulated")}
            for item in payload.get("images", [])
        ],
    }


def main() -> int:
    config_sha_before = hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest()
    config = load_config()
    engine_name, engine = _resolve_runtime(
        config, engine_key=None, model_name=MODEL
    )
    service = VisionService(
        engine,
        engine_name,
        config=config,
        store=VisualObservationStore(root=WORK / "vision-store"),
    )
    circle, square = make_images()
    questions = [
        (
            "color",
            circle,
            "What color is the circle in this image? Answer with exactly one word.",
            "red",
        ),
        (
            "shape",
            square,
            "What shape is shown in blue in this image? Answer with exactly one word.",
            "square",
        ),
    ]
    out: dict = {
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment": sys.version.split()[0],
        "config_sha256_before": config_sha_before,
        "temp_home": str(HOME),
        "model": MODEL,
        "engine": engine_name,
        "ps_before": ps_snapshot(),
        "ollama_models": tags_snapshot(),
        "runs": {},
        "ocr_first_fallback": {},
    }
    log = []

    def emit(msg: str) -> None:
        line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        log.append(line)

    # Cold run: first color question includes any model load.
    warm_values = []
    try:
        emit("cold color question")
        start = time.monotonic()
        result = service.analyze(
            question=questions[0][2],
            image_paths=[str(circle)],
            source="image",
            include_ocr=False,
            remember=False,
            preferred_model=MODEL,
            strict_model=True,
            temperature=0.0,
            max_tokens=64,
            timeout=600.0,
            retries=0,
        )
        wall = (time.monotonic() - start) * 1000.0
        cold = summarize(result, wall)
        cold["expected_contains"] = questions[0][3]
        cold["correct"] = questions[0][3] in cold["answer"].lower()
        out["runs"]["cold_color"] = cold
        emit(f"cold color -> {cold['answer']!r} wall_ms={cold['wall_ms']}")
        out["ps_after_cold"] = ps_snapshot()

        # Warm color runs.
        out["runs"]["warm_color"] = []
        for index in range(3):
            emit(f"warm color run {index + 1}")
            start = time.monotonic()
            result = service.analyze(
                question=questions[0][2],
                image_paths=[str(circle)],
                source="image",
                include_ocr=False,
                remember=False,
                preferred_model=MODEL,
                strict_model=True,
                temperature=0.0,
                max_tokens=64,
                timeout=600.0,
                retries=0,
            )
            wall = (time.monotonic() - start) * 1000.0
            item = summarize(result, wall)
            item["expected_contains"] = questions[0][3]
            item["correct"] = questions[0][3] in item["answer"].lower()
            out["runs"]["warm_color"].append(item)
            warm_values.append(item["wall_ms"])
            emit(f"warm color {index + 1} -> {item['answer']!r} wall_ms={item['wall_ms']}")

        # Second image/question (shape/color).
        emit("shape question")
        start = time.monotonic()
        result = service.analyze(
            question=questions[1][2],
            image_paths=[str(square)],
            source="image",
            include_ocr=False,
            remember=False,
            preferred_model=MODEL,
            strict_model=True,
            temperature=0.0,
            max_tokens=64,
            timeout=600.0,
            retries=0,
        )
        wall = (time.monotonic() - start) * 1000.0
        shape = summarize(result, wall)
        shape["expected_contains"] = questions[1][3]
        shape["correct"] = questions[1][3] in shape["answer"].lower()
        out["runs"]["shape_blue"] = shape
        emit(f"shape blue -> {shape['answer']!r} wall_ms={shape['wall_ms']}")

        # Real OCR-first fallback: a synthetic image has no confident OCR text,
        # so OCR-first must fall back to the real VLM.
        emit("ocr-first fallback question")
        start = time.monotonic()
        result = service.analyze(
            question=questions[0][2],
            image_paths=[str(circle)],
            source="image",
            include_ocr=True,
            ocr_first=True,
            min_ocr_confidence=0.99,
            remember=False,
            preferred_model=MODEL,
            strict_model=True,
            temperature=0.0,
            max_tokens=64,
            timeout=600.0,
            retries=0,
        )
        wall = (time.monotonic() - start) * 1000.0
        fallback = summarize(result, wall)
        fallback["ocr"] = {
            k: v for k, v in result.to_dict().get("ocr", {}).items()
            if k in ("available", "confidence", "total_lines", "reason")
        }
        fallback["expected_contains"] = questions[0][3]
        fallback["correct"] = questions[0][3] in fallback["answer"].lower()
        fallback["ocr_first_flag"] = fallback["timings"].get("ocr_first")
        fallback["warned"] = any(
            "OCR-first fell back" in w for w in fallback["warnings"]
        )
        out["ocr_first_fallback"] = fallback
        emit(f"ocr-first -> {fallback['answer']!r} warnings={fallback['warnings']}")
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
        emit(f"ERROR {type(exc).__name__}: {exc}")

    out["ps_after"] = ps_snapshot()
    out["config_sha256_after"] = hashlib.sha256(LIVE_CONFIG.read_bytes()).hexdigest()
    if warm_values:
        out["warm_stats_ms"] = {
            "n": len(warm_values),
            "values": warm_values,
            "p50": p50(warm_values),
            "p95_conservative_max": p95_small(warm_values),
        }
    out["log"] = log
    (WORK / "live_vlm_qa.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print("WROTE", WORK / "live_vlm_qa.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
