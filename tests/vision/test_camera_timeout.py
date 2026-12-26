"""Camera capture timeout propagation and bounded PowerShell budget tests."""

from __future__ import annotations

import base64
import re
import subprocess
from types import SimpleNamespace
from typing import Any

import pytest

from openjarvis.vision import capture as capture_module
from openjarvis.vision.capture import (
    CameraInfo,
    CapturedImage,
    VisionCaptureError,
    capture_camera,
)
from openjarvis.vision.inputs import ImageInput
from openjarvis.vision.observations import VisualObservationStore
from openjarvis.vision.ocr import empty_ocr
from openjarvis.vision.service import VisionService

_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _budget_ms(script: str) -> int:
    match = re.search(r"AddMilliseconds\((\d+)\)", script)
    assert match is not None, "camera script has no deadline budget"
    return int(match.group(1))


def test_run_powershell_json_reports_timeout(monkeypatch) -> None:
    def fake_run(*args: Any, **kwargs: Any):
        raise subprocess.TimeoutExpired(cmd="powershell", timeout=kwargs.get("timeout"))

    monkeypatch.setattr(capture_module.subprocess, "run", fake_run)

    with pytest.raises(VisionCaptureError, match="camera backend timed out after 2s"):
        capture_module._run_powershell_json("Write-Output '{}'", timeout=2.0)


def test_capture_camera_bounds_both_stages_and_keeps_internal_timeout(
    monkeypatch,
) -> None:
    calls: list[tuple[str, float]] = []

    def fake_run(script: str, *, timeout: float) -> dict[str, Any]:
        calls.append((script, timeout))
        if "$mode = 'list'" in script:
            return {
                "ok": True,
                "cameras": [
                    {"index": 0, "name": "Cam", "device_id": "id-0", "enabled": True}
                ],
            }
        return {
            "ok": False,
            "error_code": "timeout",
            "message": "camera backend operation timed out",
        }

    monkeypatch.setattr(capture_module, "_run_powershell_json", fake_run)

    with pytest.raises(
        VisionCaptureError, match="timeout: camera backend operation timed out"
    ):
        capture_camera(timeout=10.0)

    assert len(calls) == 2
    list_script, list_timeout = calls[0]
    capture_script, capture_timeout = calls[1]
    # Enumeration takes at most half the total budget (capped at 15 s).
    assert _budget_ms(list_script) == 5000
    assert list_timeout <= 5000 / 1000 + 1.5 + 1e-6
    # Capture keeps the rest of the caller's budget.
    assert 1000 <= _budget_ms(capture_script) <= 10000
    assert capture_timeout <= 10000 / 1000 + 1.5 + 1e-6


def test_capture_camera_refuses_when_enumeration_consumes_budget(
    monkeypatch,
) -> None:
    clock = {"t": 100.0}

    def fake_list(*, timeout: float):
        clock["t"] += 5.0
        return [CameraInfo(index=0, name="Cam", device_id="id-0", enabled=True)]

    monkeypatch.setattr(
        capture_module, "time", SimpleNamespace(monotonic=lambda: clock["t"])
    )
    monkeypatch.setattr(capture_module, "list_cameras", fake_list)

    with pytest.raises(VisionCaptureError, match="camera backend timed out after 4s"):
        capture_camera(timeout=4.0)


def test_vision_service_forwards_timeout_to_camera_capture(tmp_path) -> None:
    seen: list[tuple[Any, Any]] = []

    def fake_camera(
        device: Any = None, *, timeout: float | None = None
    ) -> CapturedImage:
        seen.append((device, timeout))
        return CapturedImage(
            image=ImageInput.from_bytes(_PNG_BYTES, source_name="cam.png"),
            source="camera",
            width=1,
            height=1,
            metadata={"simulated": False},
        )

    service = VisionService(
        None,
        "",
        store=VisualObservationStore(tmp_path / "vision"),
        camera_capture=fake_camera,
        ocr_runner=lambda _image: empty_ocr(),
    )

    result = service.analyze(
        question="What is this?",
        source="camera",
        ocr_only=True,
        timeout=30.0,
    )

    assert result.source == "camera"
    assert len(seen) == 1
    assert seen[0][0] is None
    assert seen[0][1] is not None
    assert 0.5 <= seen[0][1] <= 30.0
