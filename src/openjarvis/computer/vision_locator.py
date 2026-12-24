"""Vision-grounded screen coordinate location for Mission 15.

The locator reuses the real screen capture and ``VisionService`` pipeline:
one explicit screen capture, optional local OCR from the same capture round
trip, and a local Vision model response constrained to a small JSON object.
The response is validated against the captured image bounds and mapped back
to virtual-screen coordinates, then checked against the observed display
bounds.  Evidence is audit-safe: hashes, counts, coordinates and model name
only; never OCR text, the model's prose answer, or screenshot bytes.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Mapping, Optional

from openjarvis.tools.desktop import DesktopBackendError
from openjarvis.tools.desktop_safety import validate_point

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


class VisionLocatorError(RuntimeError):
    """A refused or failed Vision-grounded locate."""

    def __init__(self, message: str, *, code: str = "failed") -> None:
        super().__init__(message)
        self.code = code


def _sha256(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def parse_coordinate_response(answer: Any) -> dict[str, Any]:
    """Parse the bounded JSON coordinate contract from a model answer."""
    text = str(answer or "").strip()
    if not text:
        raise VisionLocatorError(
            "the vision model returned an empty answer", code="invalid_response"
        )
    # Strip optional markdown code fences.
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    payload: Any = None
    try:
        payload = json.loads(text)
    except ValueError:
        match = _JSON_OBJECT_RE.search(text)
        if match:
            try:
                payload = json.loads(match.group(0))
            except ValueError:
                payload = None
    if not isinstance(payload, Mapping):
        raise VisionLocatorError(
            "the vision model did not return a JSON coordinate object",
            code="invalid_response",
        )
    found_value = payload.get("found", True)
    if isinstance(found_value, str):
        found = found_value.strip().lower() not in {"false", "no", "0", "none"}
    else:
        found = bool(found_value)
    if not found:
        return {"found": False, "x": None, "y": None, "confidence": 0.0}
    try:
        x = float(payload.get("x"))
        y = float(payload.get("y"))
    except (TypeError, ValueError) as exc:
        raise VisionLocatorError(
            "the vision model returned non-numeric coordinates",
            code="invalid_response",
        ) from exc
    if not (x == x and y == y) or abs(x) > 1_000_000 or abs(y) > 1_000_000:
        raise VisionLocatorError(
            "the vision model returned invalid coordinates", code="invalid_response"
        )
    raw_confidence = payload.get("confidence", 0.5)
    try:
        confidence = float(raw_confidence)
    except (TypeError, ValueError):
        confidence = 0.5
    if 1.0 < confidence <= 100.0:
        confidence = confidence / 100.0
    confidence = max(0.0, min(confidence, 1.0))
    return {
        "found": True,
        "x": int(round(x)),
        "y": int(round(y)),
        "confidence": confidence,
    }


def _in_bounds(point: Mapping[str, Any] | None, label: str, x: int, y: int) -> bool:
    if not isinstance(point, Mapping):
        return False
    try:
        bounds = (
            point.get("bounds") if isinstance(point.get("bounds"), Mapping) else point
        )
        x0 = int(bounds.get("x", 0))
        y0 = int(bounds.get("y", 0))
        width = int(bounds.get("width", 0))
        height = int(bounds.get("height", 0))
    except (TypeError, ValueError):
        return False
    if width <= 0 or height <= 0:
        return False
    if not (x0 <= x <= x0 + width and y0 <= y <= y0 + height):
        return False
    needle = label.casefold().strip()
    element_name = str(
        (point.get("name") if isinstance(point, Mapping) else "")
        or (bounds.get("name") if isinstance(bounds, Mapping) else "")
        or ""
    ).casefold()
    if element_name:
        return needle in element_name or element_name in needle
    return True


def _corroborate(
    label: str,
    x: int,
    y: int,
    *,
    ocr: Mapping[str, Any] | None,
    uia_boxes: list[Mapping[str, Any]] | None,
) -> tuple[bool, str]:
    needle = label.casefold().strip()
    if not needle:
        return False, "none"
    if isinstance(ocr, Mapping):
        for line in ocr.get("lines") or []:
            if not isinstance(line, Mapping):
                continue
            text = str(line.get("text") or "").casefold()
            bounds = line.get("bounds")
            if needle not in text or not isinstance(bounds, Mapping):
                continue
            try:
                cx = float(bounds.get("x", 0)) + float(bounds.get("width", 0)) / 2.0
                cy = float(bounds.get("y", 0)) + float(bounds.get("height", 0)) / 2.0
                half_w = max(60.0, float(bounds.get("width", 0)) / 2.0 + 40.0)
                half_h = max(45.0, float(bounds.get("height", 0)) / 2.0 + 30.0)
            except (TypeError, ValueError):
                continue
            if abs(x - cx) <= half_w and abs(y - cy) <= half_h:
                return True, "ocr"
    for box in uia_boxes or []:
        if not isinstance(box, Mapping):
            continue
        bounds = box.get("bounds") if isinstance(box.get("bounds"), Mapping) else box
        try:
            x0 = int(bounds.get("x", 0))
            y0 = int(bounds.get("y", 0))
            width = int(bounds.get("width", 0))
            height = int(bounds.get("height", 0))
        except (TypeError, ValueError):
            continue
        pad = 24
        if (
            width > 0
            and height > 0
            and x0 - pad <= x <= x0 + width + pad
            and y0 - pad <= y <= y0 + height + pad
        ):
            return True, "uia"
    return False, "none"


def _resolve_local_runtime(config: Any) -> tuple[str, Any]:
    try:
        from openjarvis.engine import (
            EngineResolution,
            discover_engines,
            discover_models,
            resolve_engine,
        )
        from openjarvis.intelligence import (
            merge_discovered_models,
            register_builtin_models,
        )
    except Exception as exc:  # noqa: BLE001
        raise VisionLocatorError(
            f"Vision runtime is unavailable: {type(exc).__name__}",
            code="vision_unavailable",
        ) from exc
    try:
        register_builtin_models()
        intelligence = (
            getattr(config, "intelligence", None) if config is not None else None
        )
        preferred_engine = getattr(intelligence, "preferred_engine", None) or None
        selection_model = getattr(intelligence, "default_model", None) or None
        resolution = EngineResolution.coerce(
            resolve_engine(config, preferred_engine, model=selection_model)
        )
        if resolution.engine is None:
            raise VisionLocatorError(
                "no local inference engine is available for Vision grounding: "
                + str(resolution.reason or "start Ollama and try again"),
                code="vision_unavailable",
            )
        engine_name, engine = resolution.as_tuple()
        all_engines = discover_engines(config)
        all_models = discover_models(all_engines)
        for current_engine, model_ids in all_models.items():
            merge_discovered_models(current_engine, model_ids)
        return engine_name, engine
    except VisionLocatorError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise VisionLocatorError(
            f"could not resolve the local Vision runtime: {type(exc).__name__}",
            code="vision_unavailable",
        ) from exc


class VisionLocator:
    """Locate one label on the current screen using local screen + Vision."""

    def __init__(
        self,
        config: Any = None,
        *,
        provider: Any = None,
        runtime_resolver: Optional[Callable[[Any], tuple[str, Any]]] = None,
    ) -> None:
        self._config = config
        self._provider = provider
        self._runtime_resolver = runtime_resolver or _resolve_local_runtime

    def _captured_image(self, raw: Mapping[str, Any]) -> Any:
        from openjarvis.vision.capture import CapturedImage
        from openjarvis.vision.inputs import ImageInput

        png = raw.get("png")
        if not isinstance(png, (bytes, bytearray)) or not png:
            raise VisionLocatorError(
                "screen capture returned no image data", code="capture_failed"
            )
        try:
            image = ImageInput.from_bytes(bytes(png), source_name="screen.png")
        except Exception as exc:  # noqa: BLE001
            raise VisionLocatorError(
                f"screen capture image was invalid: {type(exc).__name__}",
                code="capture_failed",
            ) from exc
        out_width = int(raw.get("width") or 0)
        out_height = int(raw.get("height") or 0)
        source_width = int(raw.get("source_width") or out_width)
        source_height = int(raw.get("source_height") or out_height)
        if out_width <= 0 or out_height <= 0 or source_width <= 0 or source_height <= 0:
            raise VisionLocatorError(
                "screen capture returned invalid dimensions", code="capture_failed"
            )
        displays = raw.get("displays") if isinstance(raw.get("displays"), list) else []
        ocr = raw.get("ocr") if isinstance(raw.get("ocr"), Mapping) else {}
        metadata = {
            "backend": "computer-desktop-backend",
            "capture_sha256": str(raw.get("sha256") or ""),
            "width": out_width,
            "height": out_height,
            "source_width": source_width,
            "source_height": source_height,
            "scaled": bool(raw.get("scaled")),
            "virtual_x": int(raw.get("virtual_x") or 0),
            "virtual_y": int(raw.get("virtual_y") or 0),
            "displays": list(displays),
            "simulated": bool(raw.get("simulated", False)),
        }
        return CapturedImage(
            image=image,
            source="screen",
            width=out_width,
            height=out_height,
            ocr=dict(ocr),
            metadata=metadata,
        )

    def locate(
        self,
        label: str,
        *,
        capture_fn: Callable[..., Mapping[str, Any]],
        max_width: int,
        max_height: int,
        timeout: float,
        uia_boxes: list[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        label_text = str(label or "").strip()
        if not label_text:
            raise VisionLocatorError(
                "vision_locate requires a non-empty label", code="invalid_argument"
            )
        if len(label_text) > 200 or any(
            ord(ch) < 32 or ord(ch) == 127 for ch in label_text
        ):
            raise VisionLocatorError(
                "vision_locate label must be ordinary text up to 200 characters",
                code="invalid_argument",
            )
        try:
            raw = capture_fn(
                max_width=max_width,
                max_height=max_height,
                include_ocr=True,
                timeout=timeout,
            )
        except DesktopBackendError as exc:
            code = (
                "permission_denied"
                if str(exc.code) == "permission_denied"
                else "capture_failed"
            )
            raise VisionLocatorError(str(exc), code=code) from exc
        except VisionLocatorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VisionLocatorError(
                f"screen capture failed: {type(exc).__name__}: {exc}",
                code="capture_failed",
            ) from exc
        if not isinstance(raw, Mapping):
            raise VisionLocatorError(
                "screen capture returned an invalid payload", code="capture_failed"
            )
        captured = self._captured_image(raw)
        meta = captured.metadata
        out_width = int(meta["width"])
        out_height = int(meta["height"])
        source_width = int(meta["source_width"])
        source_height = int(meta["source_height"])
        virtual_x = int(meta["virtual_x"])
        virtual_y = int(meta["virtual_y"])

        prompt = (
            "Locate the requested UI label in the attached screenshot. "
            f"Target label: {json.dumps(label_text)}.\n"
            f"The attached image is {out_width} pixels wide and {out_height} pixels high. "
            "Return the centre point of the visible element whose text matches the target "
            "label as pixel coordinates relative to the top-left of the attached image.\n"
            "Respond with ONLY one compact JSON object and no other text:\n"
            '{"found": true, "x": 123, "y": 45, "confidence": 0.8}\n'
            'If the label is not visibly present, return {"found": false}.'
        )

        try:
            from openjarvis.vision.provider import (
                VisionInferenceError,
                VisionUnavailableError,
            )
            from openjarvis.vision.service import VisionService
        except Exception as exc:  # noqa: BLE001
            raise VisionLocatorError(
                f"Vision service is unavailable: {type(exc).__name__}",
                code="vision_unavailable",
            ) from exc

        provider = self._provider
        engine_name = ""
        engine = None
        if provider is None:
            engine_name, engine = self._runtime_resolver(self._config)
        try:
            service = VisionService(
                engine,
                engine_name,
                config=self._config,
                provider=provider,
                screen_capture=lambda **_kwargs: captured,
            )
            intelligence = (
                getattr(self._config, "intelligence", None)
                if self._config is not None
                else None
            )
            preferred_model = getattr(intelligence, "default_model", "") or ""
            result = service.analyze(
                question=prompt,
                source="screen",
                include_ocr=True,
                ocr_only=False,
                remember=False,
                research=False,
                preferred_model=str(preferred_model),
                strict_model=False,
                temperature=0.0,
                max_tokens=256,
                max_width=max_width,
                max_height=max_height,
            )
        except VisionLocatorError:
            raise
        except (VisionUnavailableError, VisionInferenceError) as exc:
            raise VisionLocatorError(
                f"Vision grounding model failed: {str(exc)[:240]}",
                code="vision_failed",
            ) from exc
        except Exception as exc:  # noqa: BLE001
            name = type(exc).__name__
            if "Capture" in name:
                raise VisionLocatorError(
                    f"screen capture failed: {str(exc)[:240]}", code="capture_failed"
                ) from exc
            raise VisionLocatorError(
                f"Vision grounding failed: {name}: {str(exc)[:240]}",
                code="vision_failed",
            ) from exc

        parsed = parse_coordinate_response(getattr(result, "answer", ""))
        if not parsed.get("found"):
            raise VisionLocatorError(
                "the vision model reported that the label is not visible on screen",
                code="not_found",
            )
        image_x = int(parsed["x"])
        image_y = int(parsed["y"])
        if not (0 <= image_x < out_width and 0 <= image_y < out_height):
            raise VisionLocatorError(
                "the vision model returned coordinates outside the captured image",
                code="outside_display",
            )
        scale_x = source_width / float(out_width)
        scale_y = source_height / float(out_height)
        screen_x = int(round(image_x * scale_x)) + virtual_x
        screen_y = int(round(image_y * scale_y)) + virtual_y
        point, reason = validate_point(screen_x, screen_y, raw.get("displays"))
        if point is None:
            raise VisionLocatorError(
                f"Vision coordinates are outside the observed display bounds: {reason}",
                code="outside_display",
            )
        screen_x, screen_y = int(point[0]), int(point[1])
        corroborated, corroboration_source = _corroborate(
            label_text,
            screen_x,
            screen_y,
            ocr=captured.ocr,
            uia_boxes=uia_boxes,
        )
        model_info = getattr(result, "model", {}) or {}
        actual_model = str(
            model_info.get("actual_model")
            or model_info.get("requested_model")
            or model_info.get("model")
            or ""
        )
        ocr_lines = (
            captured.ocr.get("lines")
            if isinstance(captured.ocr, Mapping)
            and isinstance(captured.ocr.get("lines"), list)
            else []
        )
        return {
            "found": True,
            "x": screen_x,
            "y": screen_y,
            "confidence": float(parsed.get("confidence") or 0.0),
            "coordinate_source": "vision_model",
            "corroborated": bool(corroborated),
            "corroboration_source": corroboration_source,
            "label_sha256": _sha256(label_text),
            "image_sha256": str(meta.get("capture_sha256") or ""),
            "model": actual_model[:120],
            "observation_id": str(getattr(result, "observation_id", "") or ""),
            "ocr_available": bool(captured.ocr.get("available")),
            "ocr_line_count": len(ocr_lines),
            "image_width": out_width,
            "image_height": out_height,
            "source_width": source_width,
            "source_height": source_height,
        }


__all__ = [
    "VisionLocator",
    "VisionLocatorError",
    "parse_coordinate_response",
]
