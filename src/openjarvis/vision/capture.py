"""Real visual capture backends for screen, camera, and image files.

Screen capture and screen OCR reuse the existing Windows desktop backend. Camera
enumeration and single-frame capture use WinRT ``MediaCapture`` through
PowerShell, which needs no third-party Python packages and never records video.
Captured images stay in memory; camera capture uses a short-lived temp file only
because WinRT's photo API requires a ``StorageFile`` target.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openjarvis.vision.inputs import (
    MAX_IMAGE_BYTES,
    MAX_IMAGES_PER_REQUEST,
    MAX_REQUEST_IMAGE_BYTES,
    ImageInput,
    VisionInputError,
)

# Match the desktop subsystem's default bounds so a 1536x864 or 1920x1080
# display is captured at native resolution; downscaling small UI text hurts OCR.
DEFAULT_MAX_WIDTH = 1920
DEFAULT_MAX_HEIGHT = 1080
MAX_WINDOW_SUMMARIES = 15


class VisionCaptureError(RuntimeError):
    """A camera or screen capture could not be performed on this host."""


MAX_REGION_DIMENSION = 20000


def parse_region(region: Any) -> tuple[int, int, int, int]:
    """Parse a screen crop region into ``(x, y, width, height)``.

    Accepts a 4-item sequence, a mapping with x/y/width/height keys, or a
    comma-separated string like ``"0,0,640,480"``. Width and height must be
    positive; coordinates are virtual-screen pixels and may be negative on
    multi-monitor layouts. Raises :class:`VisionCaptureError` for bad input.
    """
    if isinstance(region, str):
        parts = [item.strip() for item in region.replace(" ", ",").split(",") if item.strip()]
        if len(parts) != 4:
            raise VisionCaptureError(
                "region must be four integers: x,y,width,height"
            )
        raw: Any = parts
    elif isinstance(region, dict):
        raw = [
            region.get("x"),
            region.get("y"),
            region.get("width", region.get("w")),
            region.get("height", region.get("h")),
        ]
    elif isinstance(region, (tuple, list)):
        raw = list(region)
    else:
        raise VisionCaptureError("region must be a tuple, list, dict, or 'x,y,w,h' string")
    if len(raw) != 4:
        raise VisionCaptureError("region must contain exactly four values: x,y,width,height")
    values: list[int] = []
    for item in raw:
        if isinstance(item, bool):
            raise VisionCaptureError("region values must be integers, not booleans")
        try:
            value = int(item)
        except (TypeError, ValueError) as exc:
            raise VisionCaptureError("region values must be integers") from exc
        if isinstance(item, float) and not item.is_integer():
            raise VisionCaptureError("region values must be whole pixels")
        values.append(value)
    x, y, width, height = values
    if width <= 0 or height <= 0:
        raise VisionCaptureError("region width and height must be positive")
    if width > MAX_REGION_DIMENSION or height > MAX_REGION_DIMENSION:
        raise VisionCaptureError(
            f"region dimensions must not exceed {MAX_REGION_DIMENSION} pixels"
        )
    if abs(x) > MAX_REGION_DIMENSION or abs(y) > MAX_REGION_DIMENSION:
        raise VisionCaptureError("region coordinates are out of range")
    return x, y, width, height


def region_to_dict(region: tuple[int, int, int, int]) -> dict[str, int]:
    x, y, width, height = region
    return {"x": int(x), "y": int(y), "width": int(width), "height": int(height)}


@dataclass(frozen=True, slots=True)
class CameraInfo:
    """One enumerated video-capture device."""

    index: int
    name: str
    device_id: str
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "device_id": self.device_id,
            "enabled": self.enabled,
        }


@dataclass(frozen=True, slots=True)
class CapturedImage:
    """A validated image plus non-persistent capture metadata."""

    image: ImageInput
    source: str
    width: int = 0
    height: int = 0
    ocr: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "mime_type": self.image.mime_type,
            "size_bytes": self.image.size_bytes,
            "source_name": self.image.source_name,
            "width": self.width,
            "height": self.height,
            "ocr": self.ocr,
            "metadata": self.metadata,
        }


def _clip(value: Any, limit: int) -> str:
    text = str(value if value is not None else "")
    if len(text) > limit:
        return text[: limit - 1] + "\u2026"
    return text


def _escape_ps_single(value: str) -> str:
    return value.replace("'", "''")


def _powershell_executable() -> str:
    if os.name != "nt":
        raise VisionCaptureError(
            "screen and camera capture are available only on Windows"
        )
    found = shutil.which("powershell")
    if found:
        return found
    root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = os.path.join(
        root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"
    )
    if os.path.exists(candidate):
        return candidate
    raise VisionCaptureError("Windows PowerShell is not available")


def _run_powershell_json(script: str, *, timeout: float) -> dict[str, Any]:
    executable = _powershell_executable()
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [
                executable,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1.0, float(timeout)),
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired as exc:
        raise VisionCaptureError(
            f"camera backend timed out after {float(timeout):.0f}s"
        ) from exc
    except OSError as exc:
        raise VisionCaptureError(f"PowerShell could not be started: {exc}") from exc
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0:
        detail = stderr or stdout or f"PowerShell exited with status {proc.returncode}"
        raise VisionCaptureError(_clip(detail, 400))
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if not lines:
        raise VisionCaptureError("camera backend returned no output")
    try:
        payload = json.loads(lines[-1])
    except ValueError as exc:
        raise VisionCaptureError(
            "camera backend returned unreadable output"
            + (f": {_clip(stderr, 160)}" if stderr else "")
        ) from exc
    if not isinstance(payload, dict):
        raise VisionCaptureError("camera backend returned invalid data")
    return payload


# One WinRT helper for enumeration and still-photo capture. The target JPEG is
# pre-created by Python because ``StorageFile.GetFileFromPathAsync`` is the
# reliable path from Windows PowerShell 5.1.
_PS_CAMERA = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Devices.Enumeration.DeviceInformation, Windows.Devices.Enumeration, ContentType = WindowsRuntime]
$null = [Windows.Media.Capture.MediaCapture, Windows.Media.Capture, ContentType = WindowsRuntime]
$null = [Windows.Media.Capture.MediaCaptureInitializationSettings, Windows.Media.Capture, ContentType = WindowsRuntime]
$null = [Windows.Media.MediaProperties.ImageEncodingProperties, Windows.Media.MediaProperties, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$asTaskAction = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
# Every WinRT await shares one budget so a stuck MediaCapture.InitializeAsync
# returns a clean timeout error instead of hanging until Python kills us.
$deadline = [DateTime]::UtcNow.AddMilliseconds(__BUDGET_MS__)
function WaitTask($t) {
  try {
    $ms = [int]($deadline - [DateTime]::UtcNow).TotalMilliseconds
    if ($ms -lt 1) { $ms = 1 }
    if (-not $t.Wait($ms)) { throw 'camera backend operation timed out' }
  } catch {
    if ($_.Exception -is [System.TimeoutException] -or $_.Exception.Message -eq 'camera backend operation timed out') { throw }
    $inner = $_.Exception.InnerException
    if ($null -ne $inner) { throw $inner } else { throw }
  }
}
function Await($op, $type) {
  $m = $asTaskGeneric.MakeGenericMethod($type)
  $t = $m.Invoke($null, @($op))
  WaitTask $t
  $t.Result
}
function AwaitAction($op) {
  $t = $asTaskAction.Invoke($null, @($op))
  WaitTask $t
}
$ok = $false
$errorCode = ''
$errorMessage = ''
$items = @()
$selected = $null
$cam = $null
$mode = '__MODE__'
try {
  $collection = Await ([Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync([Windows.Devices.Enumeration.DeviceClass]::VideoCapture)) ([Windows.Devices.Enumeration.DeviceInformationCollection])
  $i = 0
  foreach ($d in $collection) {
    $items += @{ index = $i; name = [string]$d.Name; device_id = [string]$d.Id; enabled = [bool]$d.IsEnabled }
    $i++
  }
  if ($mode -eq 'list') {
    $ok = $true
  } else {
    $wanted = '__DEVICE_ID__'
    foreach ($item in $items) {
      if ([string]$item.device_id -eq $wanted) { $selected = $item; break }
    }
    if ($null -eq $selected) {
      $errorCode = 'device_not_found'
      $errorMessage = 'the selected camera is no longer available'
    } else {
      $cam = New-Object Windows.Media.Capture.MediaCapture
      $settings = New-Object Windows.Media.Capture.MediaCaptureInitializationSettings
      $settings.VideoDeviceId = [string]$selected.device_id
      $settings.StreamingCaptureMode = [Windows.Media.Capture.StreamingCaptureMode]::Video
      $settings.PhotoCaptureSource = [Windows.Media.Capture.PhotoCaptureSource]::VideoPreview
      AwaitAction ($cam.InitializeAsync($settings))
      $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('__CAPTURE_PATH__')) ([Windows.Storage.StorageFile])
      $props = [Windows.Media.MediaProperties.ImageEncodingProperties]::CreateJpeg()
      AwaitAction ($cam.CapturePhotoToStorageFileAsync($props, $file))
      $ok = $true
    }
  }
} catch {
  $errorMessage = [string]$_.Exception.Message
  if ($errorMessage -match 'timed out') { $errorCode = 'timeout' } else { $errorCode = 'capture_failed' }
} finally {
  if ($null -ne $cam) {
    try { $cam.Dispose() } catch { }
  }
}
$payload = @{
  ok = $ok
  backend = 'windows-winrt'
  cameras = @($items)
  device = $selected
  error_code = $errorCode
  message = $errorMessage
}
Write-Output ($payload | ConvertTo-Json -Depth 8 -Compress)
"""


def _camera_script(
    *,
    mode: str,
    device_id: str = "",
    capture_path: str = "",
    budget_ms: int = 15000,
) -> str:
    return (
        _PS_CAMERA.replace("__MODE__", mode)
        .replace("__DEVICE_ID__", _escape_ps_single(device_id))
        .replace("__CAPTURE_PATH__", _escape_ps_single(capture_path))
        .replace("__BUDGET_MS__", str(max(1000, int(budget_ms))))
    )


def _parse_cameras(raw: Any) -> list[CameraInfo]:
    cameras: list[CameraInfo] = []
    if not isinstance(raw, list):
        return cameras
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index", len(cameras)))
        except (TypeError, ValueError):
            index = len(cameras)
        cameras.append(
            CameraInfo(
                index=max(0, index),
                name=_clip(item.get("name") or "", 160),
                device_id=_clip(item.get("device_id") or "", 600),
                enabled=bool(item.get("enabled", True)),
            )
        )
    return cameras


def list_cameras(*, timeout: float = 15.0) -> list[CameraInfo]:
    """Enumerate Windows video-capture devices without opening the camera."""
    budget = max(1.0, float(timeout))
    payload = _run_powershell_json(
        _camera_script(mode="list", budget_ms=int(budget * 1000)),
        # Give the PowerShell helper a small grace period to report its own
        # timed-out result instead of being killed mid-await.
        timeout=budget + 1.5,
    )
    if not payload.get("ok"):
        raise VisionCaptureError(
            _clip(payload.get("message") or "camera enumeration failed", 400)
        )
    return _parse_cameras(payload.get("cameras"))


def select_camera(
    cameras: list[CameraInfo], device: int | str | None = None
) -> CameraInfo:
    """Pick a camera by index, exact id, or case-insensitive name/id substring."""
    if not cameras:
        raise VisionCaptureError("no camera device is available on this system")
    if device is None or (isinstance(device, str) and not device.strip()):
        enabled = [item for item in cameras if item.enabled]
        return (enabled or cameras)[0]
    if isinstance(device, int):
        for item in cameras:
            if item.index == device:
                return item
        raise VisionCaptureError(f"camera index {device} was not found")
    token = str(device).strip()
    if token.isdigit():
        index = int(token)
        for item in cameras:
            if item.index == index:
                return item
        raise VisionCaptureError(f"camera index {index} was not found")
    lowered = token.lower()
    for item in cameras:
        if item.device_id.lower() == lowered:
            return item
    matches = [
        item
        for item in cameras
        if lowered in item.name.lower() or lowered in item.device_id.lower()
    ]
    if not matches:
        raise VisionCaptureError(f"no camera matches {token!r}")
    enabled = [item for item in matches if item.enabled]
    return (enabled or matches)[0]


def capture_camera(
    device: int | str | None = None,
    *,
    timeout: float = 30.0,
) -> CapturedImage:
    """Capture one JPEG frame from a real Windows camera into memory."""
    total_budget = max(1.0, float(timeout))
    deadline = time.monotonic() + total_budget
    # Enumeration is the cheaper stage; cap it so the capture stage always
    # keeps a usable share of the caller's timeout budget.
    list_budget = max(1.0, min(15.0, total_budget * 0.5))
    cameras = list_cameras(timeout=list_budget)
    chosen = select_camera(cameras, device)
    capture_budget = deadline - time.monotonic()
    if capture_budget <= 0.5:
        raise VisionCaptureError(
            f"camera backend timed out after {total_budget:.0f}s"
        )
    fd, temp_path = tempfile.mkstemp(prefix="oj_camera_", suffix=".jpg")
    os.close(fd)
    try:
        payload = _run_powershell_json(
            _camera_script(
                mode="capture",
                device_id=chosen.device_id,
                capture_path=os.path.abspath(temp_path),
                budget_ms=int(capture_budget * 1000),
            ),
            timeout=capture_budget + 1.5,
        )
        if not payload.get("ok"):
            message = _clip(
                payload.get("message") or "camera capture failed",
                400,
            )
            if payload.get("error_code"):
                message = f"{payload.get('error_code')}: {message}"
            raise VisionCaptureError(message)
        try:
            data = Path(temp_path).read_bytes()
        except OSError as exc:
            raise VisionCaptureError(f"camera capture file could not be read: {exc}")
        if not data:
            raise VisionCaptureError("camera capture returned an empty image")
        if len(data) > MAX_IMAGE_BYTES:
            raise VisionCaptureError("camera capture exceeded the image size limit")
        try:
            image = ImageInput.from_bytes(data, source_name=chosen.name or "camera.jpg")
        except VisionInputError as exc:
            raise VisionCaptureError(f"camera capture was not a valid image: {exc}")
        raw_device = payload.get("device")
        device_meta = raw_device if isinstance(raw_device, dict) else chosen.to_dict()
        selected_meta = {
            "index": _safe_int(device_meta.get("index"), chosen.index),
            "name": _clip(device_meta.get("name") or chosen.name, 160),
            "device_id": _clip(device_meta.get("device_id") or chosen.device_id, 600),
            "enabled": bool(device_meta.get("enabled", chosen.enabled)),
        }
        width, height = image_dimensions(data, image.mime_type)
        return CapturedImage(
            image=image,
            source="camera",
            width=width,
            height=height,
            metadata={
                "backend": _clip(payload.get("backend") or "windows-winrt", 60),
                "device": selected_meta,
                "sha256": _sha256(data),
                "byte_length": len(data),
                "simulated": False,
            },
        )
    finally:
        try:
            os.unlink(temp_path)
        except OSError:
            pass


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def image_dimensions(data: bytes, mime_type: str = "") -> tuple[int, int]:
    """Read basic image dimensions from headers without an imaging library."""
    try:
        if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
            width, height = struct.unpack(">II", data[16:24])
            return int(width), int(height)
        if data.startswith((b"GIF87a", b"GIF89a")) and len(data) >= 10:
            width, height = struct.unpack("<HH", data[6:10])
            return int(width), int(height)
        if data.startswith(b"BM") and len(data) >= 26:
            width, height = struct.unpack("<ii", data[18:26])
            return abs(int(width)), abs(int(height))
        if data.startswith(b"\xff\xd8"):
            index = 2
            size = len(data)
            sof_markers = {
                0xC0,
                0xC1,
                0xC2,
                0xC3,
                0xC5,
                0xC6,
                0xC7,
                0xC9,
                0xCA,
                0xCB,
                0xCD,
                0xCE,
                0xCF,
            }
            while index + 9 <= size:
                if data[index] != 0xFF:
                    index += 1
                    continue
                marker = data[index + 1]
                if marker == 0xFF:
                    index += 1
                    continue
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    index += 2
                    continue
                if marker == 0xDA:
                    break
                segment_length = struct.unpack(">H", data[index + 2 : index + 4])[0]
                if segment_length < 2:
                    break
                if marker in sof_markers and index + 9 <= size:
                    height, width = struct.unpack(">HH", data[index + 5 : index + 9])
                    return int(width), int(height)
                index += 2 + segment_length
    except (struct.error, ValueError, IndexError):
        return 0, 0
    return 0, 0


def _window_summaries(observation: dict[str, Any]) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    raw_windows = observation.get("windows")
    if not isinstance(raw_windows, list):
        return windows
    for item in raw_windows[:MAX_WINDOW_SUMMARIES]:
        if not isinstance(item, dict):
            continue
        elements = (
            item.get("elements") if isinstance(item.get("elements"), list) else []
        )
        windows.append(
            {
                "window_id": _clip(item.get("window_id") or "", 120),
                "title": _clip(item.get("title") or "", 180),
                "app": _clip(item.get("app") or "", 80),
                "foreground": bool(item.get("foreground")),
                "minimized": bool(item.get("minimized")),
                "element_count": len(elements),
                "elements_truncated": bool(item.get("elements_truncated")),
            }
        )
    return windows


def get_screen_capability() -> dict[str, Any]:
    """Report desk capture availability without taking a screenshot."""
    try:
        from openjarvis.tools.desktop import get_desktop_backend

        return dict(get_desktop_backend().capability())
    except Exception as exc:  # noqa: BLE001 - status must stay honest
        return {
            "backend": "",
            "platform": sys.platform,
            "available": False,
            "simulated": False,
            "ocr_available": False,
            "reason": _clip(exc, 240),
        }


def capture_screen(
    *,
    max_width: int = DEFAULT_MAX_WIDTH,
    max_height: int = DEFAULT_MAX_HEIGHT,
    include_ocr: bool = True,
    include_windows: bool = True,
    timeout: float = 25.0,
    region: Any = None,
) -> CapturedImage:
    """Capture the current virtual desktop (or an optional crop region) in memory.

    ``region`` limits the capture to a minimal ``(x, y, width, height)`` screen
    rectangle (see :func:`parse_region`). This is a privacy/latency feature:
    only the requested region is captured, scaled, kept in memory and OCR'd.
    Passing ``None`` captures the full virtual desktop as before.
    This reads the screen only when called explicitly by a CLI/service request.
    It does not inspect or enable the desktop tool permission gate.
    """
    parsed_region = parse_region(region) if region is not None else None
    try:
        from openjarvis.tools.desktop import DesktopBackendError, get_desktop_backend
    except Exception as exc:  # noqa: BLE001
        raise VisionCaptureError(f"desktop capture is unavailable: {exc}") from exc
    backend = get_desktop_backend()
    capture_kwargs: dict[str, Any] = {
        "max_width": max_width,
        "max_height": max_height,
        "include_ocr": include_ocr,
        "timeout": timeout,
    }
    if parsed_region is not None:
        capture_kwargs["region"] = parsed_region
    try:
        raw = backend.capture(**capture_kwargs)
    except DesktopBackendError as exc:
        raise VisionCaptureError(
            f"screen capture failed: {getattr(exc, 'message', str(exc))}"
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise VisionCaptureError(f"screen capture failed: {exc}") from exc
    png = raw.get("png") if isinstance(raw, dict) else None
    if not isinstance(png, (bytes, bytearray)) or not png:
        raise VisionCaptureError("screen capture returned no image data")
    try:
        image = ImageInput.from_bytes(bytes(png), source_name="screen.png")
    except VisionInputError as exc:
        raise VisionCaptureError(f"screen capture was not a valid image: {exc}")
    windows: list[dict[str, Any]] = []
    if include_windows:
        try:
            observation = backend.observe(
                include_ocr=False,
                max_width=max_width,
                max_height=max_height,
                timeout=min(float(timeout), 12.0),
            )
            if isinstance(observation, dict):
                windows = _window_summaries(observation)
        except Exception:  # noqa: BLE001 - window metadata is optional context
            windows = []
    metadata: dict[str, Any] = {
        "backend": _clip(raw.get("backend") or getattr(backend, "name", ""), 60),
        "sha256": _clip(raw.get("sha256") or _sha256(bytes(png)), 80),
        "byte_length": len(png),
        "scaled": bool(raw.get("scaled")),
        "displays": raw.get("displays")
        if isinstance(raw.get("displays"), list)
        else [],
        "windows": windows,
        "simulated": False,
    }
    if parsed_region is not None:
        raw_region = raw.get("region") if isinstance(raw, dict) else None
        if isinstance(raw_region, dict):
            captured_region = {
                "x": _safe_int(raw_region.get("x"), parsed_region[0]),
                "y": _safe_int(raw_region.get("y"), parsed_region[1]),
                "width": max(1, _safe_int(raw_region.get("width"), parsed_region[2])),
                "height": max(1, _safe_int(raw_region.get("height"), parsed_region[3])),
            }
        else:
            captured_region = region_to_dict(parsed_region)
        metadata["region_requested"] = region_to_dict(parsed_region)
        metadata["region"] = captured_region
    return CapturedImage(
        image=image,
        source="screen",
        width=_safe_int(raw.get("width")),
        height=_safe_int(raw.get("height")),
        ocr=raw.get("ocr") if isinstance(raw.get("ocr"), dict) else {},
        metadata=metadata,
    )


def load_image_file(path: str | os.PathLike[str]) -> CapturedImage:
    """Read and validate one local image file without writing temp copies."""
    source_path = Path(path)
    try:
        with source_path.open("rb") as handle:
            data = handle.read(MAX_IMAGE_BYTES + 1)
    except OSError as exc:
        raise VisionCaptureError(f"could not read image {source_path}: {exc}") from exc
    if len(data) > MAX_IMAGE_BYTES:
        raise VisionCaptureError(
            f"image {source_path.name} exceeds {MAX_IMAGE_BYTES} byte limit"
        )
    try:
        image = ImageInput.from_bytes(data, source_name=source_path.name)
    except VisionInputError as exc:
        raise VisionCaptureError(
            f"unsupported image {source_path.name}: {exc}"
        ) from exc
    width, height = image_dimensions(data, image.mime_type)
    return CapturedImage(
        image=image,
        source="image",
        width=width,
        height=height,
        metadata={
            "source_name": source_path.name,
            "sha256": _sha256(data),
            "byte_length": len(data),
            "simulated": False,
        },
    )


def check_image_batch(images: list[ImageInput]) -> None:
    """Enforce the same bounded batch limits used by ``VisionRequest``."""
    if len(images) > MAX_IMAGES_PER_REQUEST:
        raise VisionCaptureError(
            f"at most {MAX_IMAGES_PER_REQUEST} images may be sent per request"
        )
    if sum(item.size_bytes for item in images) > MAX_REQUEST_IMAGE_BYTES:
        raise VisionCaptureError(
            f"combined images exceed {MAX_REQUEST_IMAGE_BYTES} byte limit"
        )


__all__ = [
    "CameraInfo",
    "CapturedImage",
    "DEFAULT_MAX_HEIGHT",
    "DEFAULT_MAX_WIDTH",
    "MAX_REGION_DIMENSION",
    "VisionCaptureError",
    "capture_camera",
    "capture_screen",
    "check_image_batch",
    "get_screen_capability",
    "list_cameras",
    "load_image_file",
    "parse_region",
    "region_to_dict",
    "select_camera",
]
