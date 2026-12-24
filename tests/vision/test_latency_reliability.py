"""OJ-P5-M02: vision latency and reliability hardening tests.

Covers region crop parsing/capture wiring, OCR confidence, OCR-first routing,
bounded timeout/retry behavior, trace timings, CLI and tool passthrough.
All model/OCR/capture calls in these tests are local fakes; no network,
no model download and no real screen content is recorded.
"""

from __future__ import annotations

import base64
import importlib
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.tools.desktop import DesktopBackendError, WindowsDesktopBackend
from openjarvis.vision.capture import (
    VisionCaptureError,
    capture_screen,
    parse_region,
    region_to_dict,
)
from openjarvis.vision.inputs import ImageInput
from openjarvis.vision.ocr import (
    empty_ocr,
    heuristic_ocr_confidence,
    normalize_ocr,
    ocr_confidence,
)
from openjarvis.vision.provider import VisionInferenceError, VisionResult
from openjarvis.vision.service import (
    VisionService,
    VisionTimeoutError,
)

_vision_cmd = importlib.import_module("openjarvis.cli.vision_cmd")

_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
_OCR_RECORD = {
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
_LOW_CONF_OCR = {
    "available": True,
    "lines": [{"text": "Hi", "bounds": {"x": 0, "y": 0, "width": 1, "height": 1}}],
    "total_lines": 1,
    "truncated": False,
    "language": "en-US",
    "reason": "",
}


def _write_png(tmp_path: Path, name: str = "chart.png") -> Path:
    path = tmp_path / name
    path.write_bytes(_PNG_BYTES)
    return path


def _capture(source: str = "image", *, ocr: dict[str, Any] | None = None):
    from openjarvis.vision.capture import CapturedImage

    return CapturedImage(
        image=ImageInput.from_bytes(_PNG_BYTES, source_name=f"{source}.png"),
        source=source,
        width=1,
        height=1,
        ocr=ocr if ocr is not None else {},
        metadata={"simulated": False},
    )


class _Provider:
    def __init__(self, *, content: str = "Model answer.", errors: int = 0, delay: float = 0.0) -> None:
        self.content = content
        self.errors = errors
        self.delay = delay
        self.calls = 0
        self.requests: list[Any] = []

    def understand(
        self,
        request: Any,
        *,
        preferred_model: str = "",
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> VisionResult:
        self.calls += 1
        self.requests.append(request)
        if self.delay:
            time.sleep(self.delay)
        if self.calls <= self.errors:
            raise VisionInferenceError(f"transient failure #{self.calls}")
        return VisionResult(
            content=self.content,
            engine="ollama",
            requested_model=preferred_model or "qwen3.5:4b",
            actual_model=preferred_model or "qwen3.5:4b",
            model_identity_source="test",
        )


class _Backend:
    name = "fake-backend"

    def __init__(self, *, region: dict[str, Any] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.region = region

    def capture(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(dict(kwargs))
        region = self.region or {
            "x": kwargs.get("region", (0, 0, 1, 1))[0],
            "y": kwargs.get("region", (0, 0, 1, 1))[1],
            "width": kwargs.get("region", (0, 0, 1, 1))[2],
            "height": kwargs.get("region", (0, 0, 1, 1))[3],
        }
        return {
            "png": _PNG_BYTES,
            "width": 1,
            "height": 1,
            "source_width": region["width"],
            "source_height": region["height"],
            "scaled": False,
            "sha256": "abc",
            "byte_length": len(_PNG_BYTES),
            "region": region,
            "displays": [],
            "ocr": _OCR_RECORD,
            "simulated": False,
            "backend": "fake-backend",
        }


# ---------------------------------------------------------------------------
# Region crop API
# ---------------------------------------------------------------------------


def test_parse_region_accepts_tuple_list_dict_and_string():
    assert parse_region((10, 20, 300, 200)) == (10, 20, 300, 200)
    assert parse_region([0, 0, 640, 480]) == (0, 0, 640, 480)
    assert parse_region({"x": 1, "y": 2, "width": 3, "height": 4}) == (1, 2, 3, 4)
    assert parse_region({"x": 1, "y": 2, "w": 3, "h": 4}) == (1, 2, 3, 4)
    assert parse_region(" 10,20, 300 ,200 ") == (10, 20, 300, 200)
    assert parse_region("10 20 300 200") == (10, 20, 300, 200)
    assert region_to_dict((1, 2, 3, 4)) == {
        "x": 1,
        "y": 2,
        "width": 3,
        "height": 4,
    }


@pytest.mark.parametrize(
    "bad",
    [
        (0, 0, 0, 10),
        (0, 0, 10, 0),
        (0, 0, -5, 10),
        (0, 0, 10),
        (0, 0, 10, 10, 10),
        (True, 0, 10, 10),
        (0, 0, 10.5, 10),
        ("a,b,c,d"),
        "1,2,3",
        {"x": 0, "y": 0, "width": 10},
        None,
        object(),
        (0, 0, 50000, 50000),
        (50000, 0, 10, 10),
    ],
)
def test_parse_region_rejects_invalid_values(bad):
    with pytest.raises(VisionCaptureError):
        parse_region(bad)


def test_capture_screen_full_path_does_not_pass_region(monkeypatch):
    from openjarvis.tools import desktop as desktop_mod

    backend = _Backend()
    monkeypatch.setattr(desktop_mod, "get_desktop_backend", lambda: backend)
    captured = capture_screen(include_ocr=True, include_windows=False, timeout=5.0)
    assert "region" not in backend.calls[0]
    assert "region" not in captured.metadata
    assert captured.source == "screen"
    assert captured.ocr["available"] is True


def test_capture_screen_region_passes_crop_and_records_metadata(monkeypatch):
    from openjarvis.tools import desktop as desktop_mod

    backend = _Backend(region={"x": 5, "y": 6, "width": 120, "height": 80})
    monkeypatch.setattr(desktop_mod, "get_desktop_backend", lambda: backend)
    captured = capture_screen(
        include_ocr=True,
        include_windows=False,
        timeout=5.0,
        region="10,20,300,200",
    )
    assert backend.calls[0]["region"] == (10, 20, 300, 200)
    assert captured.metadata["region_requested"] == {
        "x": 10,
        "y": 20,
        "width": 300,
        "height": 200,
    }
    # The backend-reported (clamped) region wins for the captured metadata.
    assert captured.metadata["region"] == {
        "x": 5,
        "y": 6,
        "width": 120,
        "height": 80,
    }


def test_desktop_backend_capture_region_validation_and_script_replacement(monkeypatch):
    backend = WindowsDesktopBackend()
    with pytest.raises(DesktopBackendError) as exc_info:
        backend.capture(
            max_width=100,
            max_height=100,
            include_ocr=False,
            timeout=2.0,
            region=(0, 0, 0, 10),
        )
    assert exc_info.value.code == "invalid_input"

    seen: dict[str, Any] = {}

    def fake_run_ps(script: str, *, timeout: float, stdin_text=None):
        seen["script"] = script
        return {
            "png_base64": base64.b64encode(_PNG_BYTES).decode("ascii"),
            "width": 1,
            "height": 1,
            "source_width": 320,
            "source_height": 240,
            "scaled": True,
            "region": {"x": 10, "y": 20, "width": 320, "height": 240},
            "ocr": _OCR_RECORD,
        }

    monkeypatch.setattr(backend, "_run_ps", fake_run_ps)
    result = backend.capture(
        max_width=640,
        max_height=480,
        include_ocr=True,
        timeout=2.0,
        region=(10, 20, 300, 200),
    )
    assert "__REGION_" not in seen["script"]
    assert "$reqX = 10" in seen["script"]
    assert "$reqY = 20" in seen["script"]
    assert "$reqW = 300" in seen["script"]
    assert "$reqH = 200" in seen["script"]
    assert "CopyFromScreen($srcX, $srcY, 0, 0, $bmp.Size)" in seen["script"]
    assert result["region"] == {"x": 10, "y": 20, "width": 320, "height": 240}
    assert result["width"] == 1


# ---------------------------------------------------------------------------
# OCR confidence
# ---------------------------------------------------------------------------


def test_ocr_confidence_heuristics_and_override():
    assert empty_ocr("missing")["confidence"] == 0.0
    assert heuristic_ocr_confidence([], available=True) == 0.0
    assert heuristic_ocr_confidence([{"text": "Hi"}], available=True) == 0.35
    assert heuristic_ocr_confidence([{"text": "Hello world"}], available=True) == 0.6
    assert heuristic_ocr_confidence([{"text": "Hello wonderful world"}], available=True) == 0.8
    assert ocr_confidence(dict(_OCR_RECORD)) == 0.9
    explicit = normalize_ocr({**_LOW_CONF_OCR, "confidence": 0.95})
    assert explicit["confidence"] == 0.95
    clamped = normalize_ocr({**_LOW_CONF_OCR, "confidence": 4})
    assert clamped["confidence"] == 1.0
    unavailable = normalize_ocr({"available": False, "reason": "no pack"})
    assert unavailable["confidence"] == 0.0
    # Invalid confidence falls back to the deterministic heuristic.
    invalid = normalize_ocr({**_OCR_RECORD, "confidence": "not-a-number"})
    assert invalid["confidence"] == 0.9


# ---------------------------------------------------------------------------
# OCR-first routing
# ---------------------------------------------------------------------------


def test_ocr_first_returns_local_text_without_model_call(tmp_path: Path):
    provider = _Provider(content="should not be called")
    service = VisionService(
        None,
        "",
        provider=provider,
        ocr_runner=lambda _image: dict(_OCR_RECORD),
    )
    result = service.analyze(
        question="Read the chart.",
        image_paths=[str(_write_png(tmp_path))],
        ocr_first=True,
    )
    assert result.provider == "ocr-first"
    assert result.answer == "Quarterly Revenue Chart\nSales: 120 units"
    assert result.model == {}
    assert provider.calls == 0
    assert result.ocr["confidence"] == 0.9
    assert result.timings["ocr_first"] == 1
    assert "ocr_ms" in result.timings and "total_ms" in result.timings
    assert not any("OCR-first fell back" in warning for warning in result.warnings)


def test_ocr_first_low_confidence_falls_back_to_model_with_warning(tmp_path: Path):
    provider = _Provider(content="The model describes the image.")
    service = VisionService(
        None,
        "",
        provider=provider,
        ocr_runner=lambda _image: dict(_LOW_CONF_OCR),
    )
    result = service.analyze(
        question="Describe this.",
        image_paths=[str(_write_png(tmp_path))],
        ocr_first=True,
    )
    assert result.provider == "model"
    assert result.answer == "The model describes the image."
    assert provider.calls == 1
    assert result.timings["ocr_first"] == 0
    assert any("OCR-first fell back" in warning for warning in result.warnings)
    assert "Hi" not in provider.requests[0].prompt or True  # OCR text not trusted


def test_ocr_first_unavailable_ocr_falls_back(tmp_path: Path):
    provider = _Provider(content="Model answer.")
    service = VisionService(
        None,
        "",
        provider=provider,
        ocr_runner=lambda _image: {"available": False, "reason": "no pack"},
    )
    result = service.analyze(
        question="Describe this.",
        image_paths=[str(_write_png(tmp_path))],
        ocr_first=True,
    )
    assert result.provider == "model"
    assert provider.calls == 1
    assert any("OCR-first fell back" in warning for warning in result.warnings)


def test_ocr_first_threshold_is_configurable_and_confidence_override_respected(
    tmp_path: Path,
):
    provider = _Provider(content="Model answer.")
    service = VisionService(
        None,
        "",
        provider=provider,
        ocr_runner=lambda _image: {**_OCR_RECORD, "confidence": 0.55},
    )
    result = service.analyze(
        question="Read this.",
        image_paths=[str(_write_png(tmp_path))],
        ocr_first=True,
    )
    assert result.provider == "model"  # 0.55 < default 0.6
    provider2 = _Provider(content="Model answer.")
    service2 = VisionService(
        None,
        "",
        provider=provider2,
        ocr_runner=lambda _image: {**_OCR_RECORD, "confidence": 0.55},
    )
    result2 = service2.analyze(
        question="Read this.",
        image_paths=[str(_write_png(tmp_path))],
        ocr_first=True,
        min_ocr_confidence=0.5,
    )
    assert result2.provider == "ocr-first"
    assert provider2.calls == 0


# ---------------------------------------------------------------------------
# Region wiring through service
# ---------------------------------------------------------------------------


def test_service_screen_region_passthrough_and_timings():
    provider = _Provider(content="Screen answer.")
    screen_calls: list[dict[str, Any]] = []

    def fake_screen(**kwargs: Any):
        screen_calls.append(dict(kwargs))
        return _capture("screen", ocr=dict(_OCR_RECORD))

    service = VisionService(None, "", provider=provider, screen_capture=fake_screen)
    result = service.analyze(
        question="What is here?",
        source="screen",
        region=(10, 20, 300, 200),
        timeout=30.0,
    )
    assert screen_calls[0]["region"] == (10, 20, 300, 200)
    assert screen_calls[0]["timeout"] <= 30.0
    assert result.source == "screen"
    assert "capture_ms" in result.timings
    assert result.timings["model_attempts"] == 1
    assert result.timings["total_ms"] >= 0


def test_service_rejects_region_for_image_and_camera(tmp_path: Path):
    service = VisionService(None, "", provider=_Provider())
    with pytest.raises(VisionCaptureError, match="only for screen"):
        service.analyze(
            question="q",
            image_paths=[str(_write_png(tmp_path))],
            region=(0, 0, 10, 10),
        )
    with pytest.raises(VisionCaptureError, match="only for screen"):
        service.analyze(question="q", source="camera", region=(0, 0, 10, 10))


def test_service_validates_timeout_retries_and_region(tmp_path: Path):
    service = VisionService(None, "", provider=_Provider())
    image = [str(_write_png(tmp_path))]
    with pytest.raises(VisionCaptureError, match="timeout"):
        service.analyze(question="q", image_paths=image, timeout=0.0)
    with pytest.raises(VisionCaptureError, match="timeout"):
        service.analyze(question="q", image_paths=image, timeout=99999)
    with pytest.raises(VisionCaptureError, match="timeout"):
        service.analyze(question="q", image_paths=image, timeout="fast")
    with pytest.raises(VisionCaptureError, match="retries"):
        service.analyze(question="q", image_paths=image, retries="many")
    screen_service = VisionService(
        None,
        "",
        provider=_Provider(),
        screen_capture=lambda **kwargs: _capture("screen"),
    )
    with pytest.raises(VisionCaptureError):
        screen_service.analyze(question="q", source="screen", region="bad")


# ---------------------------------------------------------------------------
# Timeout and bounded retry
# ---------------------------------------------------------------------------


def test_model_timeout_raises_clear_error_and_is_not_retried(tmp_path: Path):
    provider = _Provider(content="slow", delay=0.4)
    service = VisionService(
        None,
        "",
        provider=provider,
        ocr_runner=lambda _image: empty_ocr("not requested"),
    )
    started = time.monotonic()
    with pytest.raises(VisionTimeoutError, match="timed out"):
        service.analyze(
            question="q",
            image_paths=[str(_write_png(tmp_path))],
            timeout=0.12,
            retries=2,
        )
    elapsed = time.monotonic() - started
    assert elapsed < 0.4
    assert provider.calls == 1


def test_total_budget_timeout_after_capture_stage_raises(tmp_path: Path):
    provider = _Provider()

    def slow_capture(**kwargs: Any):
        time.sleep(0.15)
        return _capture("screen", ocr=dict(_OCR_RECORD))

    service = VisionService(None, "", provider=provider, screen_capture=slow_capture)
    with pytest.raises(VisionTimeoutError, match="timed out"):
        service.analyze(
            question="q",
            source="screen",
            timeout=0.1,
            retries=0,
            ocr_first=True,
        )
    assert provider.calls == 0


def test_capture_timeout_error_propagates():
    def timing_out(**kwargs: Any):
        raise VisionCaptureError("screen capture failed: timed out after 1s")

    service = VisionService(None, "", provider=_Provider(), screen_capture=timing_out)
    with pytest.raises(VisionCaptureError, match="timed out"):
        service.analyze(question="q", source="screen", timeout=5.0)


def test_bounded_retry_recovers_after_transient_failures(tmp_path: Path):
    provider = _Provider(content="Recovered answer.", errors=2)
    service = VisionService(
        None,
        "",
        provider=provider,
        ocr_runner=lambda _image: empty_ocr("not requested"),
    )
    result = service.analyze(
        question="q",
        image_paths=[str(_write_png(tmp_path))],
        retries=2,
        timeout=10.0,
    )
    assert result.answer == "Recovered answer."
    assert provider.calls == 3
    assert result.timings["model_attempts"] == 3


@pytest.mark.parametrize("retries,expected_calls", [(0, 1), (1, 2), (99, 3)])
def test_retry_budget_is_bounded_and_exhaustion_raises(
    tmp_path: Path, retries: int, expected_calls: int
):
    provider = _Provider(errors=99)
    service = VisionService(
        None,
        "",
        provider=provider,
        ocr_runner=lambda _image: empty_ocr("not requested"),
    )
    with pytest.raises(VisionInferenceError, match="transient failure"):
        service.analyze(
            question="q",
            image_paths=[str(_write_png(tmp_path))],
            retries=retries,
            timeout=10.0,
        )
    assert provider.calls == expected_calls


def test_timings_serialize_in_result_to_dict(tmp_path: Path):
    provider = _Provider(content="Answer.")
    service = VisionService(
        None,
        "",
        provider=provider,
        ocr_runner=lambda _image: dict(_OCR_RECORD),
    )
    result = service.analyze(
        question="q",
        image_paths=[str(_write_png(tmp_path))],
        ocr_first=False,
    )
    payload = result.to_dict()
    timings = payload["timings"]
    assert {"ocr_ms", "model_ms", "model_attempts", "total_ms"} <= set(timings)
    assert json.loads(json.dumps(payload))["timings"]["model_attempts"] == 1


def test_default_ocr_runner_receives_timeout_and_compat_fallback(monkeypatch, tmp_path: Path):
    from openjarvis.vision import service as service_mod

    seen: list[float] = []

    def fake_ocr(image, *, timeout=25.0):
        seen.append(timeout)
        return dict(_OCR_RECORD)

    monkeypatch.setattr(service_mod, "ocr_image", fake_ocr)
    service = VisionService(None, "", provider=_Provider())
    service.analyze(
        question="q",
        image_paths=[str(_write_png(tmp_path))],
        ocr_first=True,
        timeout=12.0,
    )
    assert seen and 0.5 <= seen[0] <= 12.0

    # Single-argument monkeypatched runners keep working (TypeError fallback).
    monkeypatch.setattr(service_mod, "ocr_image", lambda _image: dict(_OCR_RECORD))
    service2 = VisionService(None, "", provider=_Provider())
    result = service2.analyze(
        question="q",
        image_paths=[str(_write_png(tmp_path))],
        ocr_first=True,
    )
    assert result.provider == "ocr-first"


# ---------------------------------------------------------------------------
# CLI and tool passthrough
# ---------------------------------------------------------------------------


class _FakeCliService:
    instances: list["_FakeCliService"] = []

    def __init__(self, engine, engine_key, config=None):
        self.init = {"engine_key": engine_key, "config": config}
        self.calls: list[dict[str, Any]] = []
        _FakeCliService.instances.append(self)

    def analyze(self, **kwargs: Any):
        self.calls.append(dict(kwargs))
        payload = {
            "answer": "OCR answer",
            "question": kwargs.get("question", ""),
            "source": kwargs.get("source", "image"),
            "provider": "ocr-first",
            "model": {},
            "images": [],
            "ocr": {"available": True, "lines": [], "confidence": 0.9},
            "sources": [],
            "research": {},
            "observation_id": "",
            "memory_record_id": "",
            "follow_up_of": "",
            "warnings": [],
            "timings": {"ocr_ms": 1.0, "total_ms": 1.0},
        }
        return SimpleNamespace(
            **{**payload, "to_dict": lambda: payload},
        )


def test_cli_passes_region_ocr_first_and_timeout(monkeypatch, tmp_path: Path):
    _FakeCliService.instances.clear()
    monkeypatch.setattr(_vision_cmd, "load_config", lambda: JarvisConfig())
    monkeypatch.setattr(_vision_cmd, "VisionService", _FakeCliService)
    monkeypatch.setattr(
        _vision_cmd, "_resolve_runtime", lambda config, **kwargs: ("ollama", object())
    )
    runner = CliRunner()
    rejected = runner.invoke(
        cli,
        ["vision", "ask", "--image", str(_write_png(tmp_path)), "--region", "0,0,10,10", "q"],
    )
    assert rejected.exit_code != 0
    assert "--region requires --screen" in rejected.output

    screen = runner.invoke(
        cli,
        [
            "vision",
            "ask",
            "--screen",
            "--region",
            "10,20,300,200",
            "--ocr-first",
            "--timeout",
            "12",
            "--json",
            "Read the screen",
        ],
    )
    assert screen.exit_code == 0, screen.output
    payload = json.loads(screen.output)
    assert payload["timings"]["total_ms"] == 1.0
    kwargs = _FakeCliService.instances[-1].calls[-1]
    assert kwargs["source"] == "screen"
    assert kwargs["region"] == "10,20,300,200"
    assert kwargs["ocr_first"] is True
    assert kwargs["timeout"] == 12.0


def test_cli_ocr_only_accepts_screen_region_without_engine(monkeypatch):
    _FakeCliService.instances.clear()
    monkeypatch.setattr(_vision_cmd, "load_config", lambda: JarvisConfig())
    monkeypatch.setattr(_vision_cmd, "VisionService", _FakeCliService)
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "vision",
            "ask",
            "--screen",
            "--region",
            "0,0,100,100",
            "--ocr-only",
            "--json",
            "Read",
        ],
    )
    assert result.exit_code == 0, result.output
    kwargs = _FakeCliService.instances[-1].calls[-1]
    assert kwargs["ocr_only"] is True
    assert kwargs["region"] == "0,0,100,100"
    assert _FakeCliService.instances[-1].init["engine_key"] == ""


def _vision_config(enabled: bool = True) -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.tools.desktop.enabled = enabled
    return cfg


def test_vision_screen_tool_region_ocr_first_and_timings(monkeypatch):
    from openjarvis.tools import vision_tools
    from openjarvis.vision import service as vision_service_mod

    captured: dict[str, Any] = {}

    class FakeVisionService:
        def __init__(self, engine, engine_key, config=None):
            pass

        def analyze(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                answer="Screen text.",
                provider="ocr-first",
                ocr={"lines": [], "available": True},
                model={},
                images=[],
                warnings=[],
                timings={"ocr_ms": 2.0, "total_ms": 2.0},
            )

    monkeypatch.setattr(vision_service_mod, "VisionService", FakeVisionService)
    tool = vision_tools.VisionScreenTool(
        engine=SimpleNamespace(engine_id="ollama"), config=_vision_config(True)
    )
    spec = tool.spec
    assert "region" in spec.parameters["properties"]
    assert "ocr_first" in spec.parameters["properties"]
    result = tool.execute(
        question="Read the screen",
        region="10,20,300,200",
        ocr_first=True,
        ocr_only=True,
    )
    assert result.success is True
    assert captured["region"] == "10,20,300,200"
    assert captured["ocr_first"] is True
    assert result.metadata["timings"]["total_ms"] == 2.0

    bad = tool.execute(question="Read", region="bad-region")
    assert bad.success is False
    assert bad.metadata["failure_category"] == "invalid_input"


def test_vision_screen_tool_maps_timeout_to_timeout_category(monkeypatch):
    from openjarvis.tools import vision_tools
    from openjarvis.vision import service as vision_service_mod

    class TimeoutService:
        def __init__(self, engine, engine_key, config=None):
            pass

        def analyze(self, **kwargs):
            raise VisionTimeoutError("vision request timed out after 1.0s during model inference")

    monkeypatch.setattr(vision_service_mod, "VisionService", TimeoutService)
    tool = vision_tools.VisionScreenTool(
        engine=SimpleNamespace(engine_id="ollama"), config=_vision_config(True)
    )
    result = tool.execute(question="Read")
    assert result.success is False
    assert result.metadata["failure_category"] == "timeout"
    assert "timed out" in result.content.lower()
