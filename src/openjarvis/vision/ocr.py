"""Local OCR for validated image inputs using Windows.Media.Ocr (WinRT).

The screen path already gets OCR from the desktop backend in the same PowerShell
round trip. This module covers camera frames, image files, and documents. It
uses a short-lived temp file only because WinRT's storage APIs take a file path;
the file is removed in ``finally``. Failure is represented as an unavailable OCR
record with a reason so visual analysis can still proceed without OCR.
"""

from __future__ import annotations

import base64
import binascii
import os
import tempfile
from typing import Any

from openjarvis.vision.capture import VisionCaptureError, _run_powershell_json
from openjarvis.vision.inputs import ImageInput

MAX_OCR_LINES = 250
MAX_OCR_LINE_CHARS = 500

_EMPTY_OCR: dict[str, Any] = {
    "available": False,
    "lines": [],
    "total_lines": 0,
    "truncated": False,
    "language": "",
    "reason": "",
    "confidence": 0.0,
}


def heuristic_ocr_confidence(lines: list[dict[str, Any]], *, available: bool) -> float:
    """Deterministic OCR confidence proxy from bounded line text volume.

    Windows.Media.Ocr does not expose word confidence, so this heuristic only
    estimates whether OCR produced enough recognizable text to trust an
    OCR-first answer. It is not an engine probability; callers can supply an
    explicit ``confidence`` value in the OCR record to override it.
    """
    if not available or not lines:
        return 0.0
    chars = sum(
        len("".join(str(item.get("text") or "").split()))
        for item in lines
        if isinstance(item, dict)
    )
    if chars >= 24 and len(lines) >= 2:
        return 0.9
    if chars >= 12:
        return 0.8
    if chars >= 4:
        return 0.6
    return 0.35


def _raw_confidence(raw: Any, default: float) -> float:
    if isinstance(raw, bool):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    if value != value:  # NaN
        return default
    return round(max(0.0, min(1.0, value)), 3)


def _clip(value: Any, limit: int) -> str:
    text = str(value if value is not None else "")
    if len(text) > limit:
        return text[: limit - 1] + "\u2026"
    return text


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def empty_ocr(reason: str = "") -> dict[str, Any]:
    record = dict(_EMPTY_OCR)
    record["lines"] = []
    record["reason"] = _clip(reason, 200)
    return record


def normalize_ocr(raw: Any) -> dict[str, Any]:
    """Bound and normalize OCR output to the desktop backend's schema."""
    if not isinstance(raw, dict):
        return empty_ocr("OCR backend returned invalid data")
    lines: list[dict[str, Any]] = []
    for item in raw.get("lines") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        bounds = item.get("bounds") if isinstance(item.get("bounds"), dict) else {}
        lines.append(
            {
                "text": _clip(text, MAX_OCR_LINE_CHARS),
                "bounds": {
                    "x": _safe_int(bounds.get("x")),
                    "y": _safe_int(bounds.get("y")),
                    "width": max(1, _safe_int(bounds.get("width"), 1)),
                    "height": max(1, _safe_int(bounds.get("height"), 1)),
                },
            }
        )
        if len(lines) >= MAX_OCR_LINES:
            break
    total = _safe_int(raw.get("total_lines"), len(lines))
    available = bool(raw.get("available"))
    heuristic = heuristic_ocr_confidence(lines, available=available)
    confidence = _raw_confidence(raw.get("confidence"), heuristic) if available else 0.0
    return {
        "available": available,
        "lines": lines,
        "total_lines": max(total, len(lines)),
        "truncated": bool(raw.get("truncated")) or total > len(lines),
        "language": _clip(raw.get("language") or "", 40),
        "reason": _clip(raw.get("reason") or "", 200),
        "confidence": confidence,
    }


def ocr_confidence(record: Any) -> float:
    """Return the normalized confidence (0.0-1.0) for an OCR record."""
    if not isinstance(record, dict):
        return 0.0
    return normalize_ocr(record).get("confidence", 0.0)


def _escape_ps_single(value: str) -> str:
    return value.replace("'", "''")


_PS_OCR = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) {
  $m = $asTaskGeneric.MakeGenericMethod($type)
  $t = $m.Invoke($null, @($op))
  try { $t.Wait(-1) | Out-Null } catch { throw $_.Exception.InnerException }
  $t.Result
}
$ok = $false
$reason = ''
$lines = @()
$total = 0
$language = ''
$bm = $null
$stream = $null
try {
  $path = '__IMAGE_PATH__'
  $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
  $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bm = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $engine = $null
  $wanted = '__LANGUAGE__'
  if ($wanted -ne '') {
    try {
      $lang = New-Object Windows.Globalization.Language($wanted)
      $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    } catch { $engine = $null }
  }
  if ($null -eq $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
  }
  if ($null -eq $engine) {
    throw 'no OCR language pack is installed'
  }
  $result = Await ($engine.RecognizeAsync($bm)) ([Windows.Media.Ocr.OcrResult])
  foreach ($line in $result.Lines) {
    $total++
    if ($lines.Count -ge 250) { continue }
    $minX = [double]::PositiveInfinity
    $minY = [double]::PositiveInfinity
    $maxX = 0.0
    $maxY = 0.0
    foreach ($word in $line.Words) {
      $r = $word.BoundingRect
      if ($r.X -lt $minX) { $minX = $r.X }
      if ($r.Y -lt $minY) { $minY = $r.Y }
      if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
      if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
    }
    if ([double]::IsInfinity($minX) -or [double]::IsInfinity($minY)) { continue }
    $lines += @{
      text = [string]$line.Text
      bounds = @{
        x = [int][math]::Round($minX)
        y = [int][math]::Round($minY)
        width = [int][math]::Max(1, [math]::Round($maxX - $minX))
        height = [int][math]::Max(1, [math]::Round($maxY - $minY))
      }
    }
  }
  $language = [string]$engine.RecognizerLanguage.LanguageTag
  $ok = $true
} catch {
  $reason = [string]$_.Exception.Message
} finally {
  if ($null -ne $bm) { try { $bm.Dispose() } catch { } }
  if ($null -ne $stream) { try { $stream.Dispose() } catch { } }
}
$payload = @{
  available = $ok
  lines = @($lines)
  total_lines = $total
  truncated = ($total -gt $lines.Count)
  language = $language
  reason = $reason
}
Write-Output ($payload | ConvertTo-Json -Depth 8 -Compress)
"""


_PS_OCR_LANGUAGES = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$languages = @()
$maxDimension = 0
$ok = $false
$reason = ''
try {
  $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
  foreach ($l in [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages) {
    $languages += @{ tag = [string]$l.LanguageTag; name = [string]$l.DisplayName }
  }
  $maxDimension = [int][Windows.Media.Ocr.OcrEngine]::MaxImageDimension
  $ok = ($languages.Count -gt 0)
  if (-not $ok) { $reason = 'no OCR language pack is installed' }
} catch {
  $reason = [string]$_.Exception.Message
}
$payload = @{
  available = $ok
  languages = @($languages)
  max_image_dimension = $maxDimension
  reason = $reason
}
Write-Output ($payload | ConvertTo-Json -Depth 6 -Compress)
"""


def ocr_languages(*, timeout: float = 15.0) -> dict[str, Any]:
    """Return installed Windows OCR recognizer languages."""
    try:
        payload = _run_powershell_json(_PS_OCR_LANGUAGES, timeout=timeout)
    except VisionCaptureError as exc:
        return {
            "available": False,
            "languages": [],
            "max_image_dimension": 0,
            "reason": _clip(exc, 200),
        }
    languages = []
    for item in payload.get("languages") or []:
        if not isinstance(item, dict):
            continue
        languages.append(
            {
                "tag": _clip(item.get("tag") or "", 40),
                "name": _clip(item.get("name") or "", 120),
            }
        )
    return {
        "available": bool(payload.get("available")),
        "languages": languages,
        "max_image_dimension": _safe_int(payload.get("max_image_dimension")),
        "reason": _clip(payload.get("reason") or "", 200),
    }


def _suffix_for_mime(mime_type: str) -> str:
    return {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/gif": ".gif",
        "image/bmp": ".bmp",
        "image/webp": ".webp",
    }.get(mime_type, ".img")


def ocr_image_bytes(
    data: bytes,
    *,
    mime_type: str = "image/png",
    language: str = "",
    timeout: float = 25.0,
) -> dict[str, Any]:
    """Run local Windows OCR on image bytes and return a bounded record."""
    if os.name != "nt":
        return empty_ocr("local OCR is available only on Windows")
    if not data:
        return empty_ocr("image is empty")
    fd, temp_path = tempfile.mkstemp(
        prefix="oj_ocr_", suffix=_suffix_for_mime(mime_type)
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        script = _PS_OCR.replace(
            "__IMAGE_PATH__", _escape_ps_single(os.path.abspath(temp_path))
        ).replace("__LANGUAGE__", _escape_ps_single(language.strip()))
        try:
            payload = _run_powershell_json(script, timeout=timeout)
        except VisionCaptureError as exc:
            return empty_ocr(str(exc))
        normalized = normalize_ocr(payload)
        if not normalized["available"] and not normalized["reason"]:
            normalized["reason"] = "OCR did not recognize any text"
        return normalized
    finally:
        try:
            os.unlink(temp_path)
        except OSError:
            pass


def ocr_image(
    image: ImageInput,
    *,
    language: str = "",
    timeout: float = 25.0,
) -> dict[str, Any]:
    """Run local OCR on a validated :class:`ImageInput`."""
    try:
        data = base64.b64decode(image.data_base64, validate=True)
    except (binascii.Error, ValueError):
        return empty_ocr("image is not valid base64")
    return ocr_image_bytes(
        data,
        mime_type=image.mime_type,
        language=language,
        timeout=timeout,
    )


def ocr_text(ocr: dict[str, Any], *, max_chars: int = 8000) -> str:
    """Flatten OCR lines into prompt context, bounded by *max_chars*."""
    if not isinstance(ocr, dict) or not ocr.get("available"):
        return ""
    lines = ocr.get("lines") if isinstance(ocr.get("lines"), list) else []
    rendered = "\n".join(
        str(line.get("text") or "").strip()
        for line in lines
        if isinstance(line, dict) and str(line.get("text") or "").strip()
    )
    if len(rendered) > max_chars:
        rendered = rendered[: max_chars - 1] + "\u2026"
    return rendered


__all__ = [
    "MAX_OCR_LINES",
    "empty_ocr",
    "heuristic_ocr_confidence",
    "normalize_ocr",
    "ocr_confidence",
    "ocr_image",
    "ocr_image_bytes",
    "ocr_languages",
    "ocr_text",
]
