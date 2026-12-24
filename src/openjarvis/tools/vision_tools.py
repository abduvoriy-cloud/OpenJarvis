"""Explicit local screen-vision tool for chat and agents.

The tool captures one screen frame on request, runs local OCR and asks the
local vision model (Ollama) about it. It never captures in the background and
never sends the frame to a cloud service. Screen access is gated on the same
``[tools.desktop].enabled = true`` opt-in as the desktop tools.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

_DEFAULT_QUESTION = (
    "Describe what is visible on the screen, including the active window and "
    "any important text."
)
_DEFAULT_WIDTH = 1280
_DEFAULT_HEIGHT = 720
_MAX_WIDTH = 1920
_MAX_HEIGHT = 1080


def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(parsed, maximum))


def _engine_key(engine: Any) -> str:
    try:
        from openjarvis.orchestration.capabilities import unwrap_engine

        base = unwrap_engine(engine)
    except Exception:  # noqa: BLE001 - capability helper is optional here
        base = engine
    key = str(getattr(base, "engine_id", "") or "").strip().lower()
    if not key:
        key = type(base).__name__.replace("Engine", "").strip().lower()
    if "ollama" in key:
        return "ollama"
    return key


@ToolRegistry.register("vision_screen")
class VisionScreenTool(BaseTool):
    """Look at the current screen and answer a question about it locally."""

    tool_id = "vision_screen"
    # Screen contents are untrusted visible text, so the executor fences the
    # output for the model just like the desktop observation tools.
    is_local = False

    def __init__(
        self,
        *,
        engine: Any = None,
        model: str = "",
        config: Any = None,
    ) -> None:
        self._engine = engine
        self._model = str(model or "")
        self._config = config

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="vision_screen",
            description=(
                "Look at the current screen on explicit request and answer a"
                " question about what is visible, using local OCR and the local"
                " vision model (Ollama). Use this when the user asks what is on"
                " their screen, to read the screen, or to explain a visible"
                " error or window. Captures one frame in memory only; never"
                " records continuously or uses a cloud vision API."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": (
                            "What to answer about the screen, e.g. 'what"
                            " application is open?' or 'read the error message'."
                        ),
                    },
                    "ocr_only": {
                        "type": "boolean",
                        "description": (
                            "Return only the locally OCR-extracted screen text"
                            " (fast, no vision model call). Default: false."
                        ),
                    },
                    "max_width": {
                        "type": "integer",
                        "description": (
                            "Maximum capture width in pixels (64-1920)."
                            f" Default: {_DEFAULT_WIDTH}."
                        ),
                    },
                    "max_height": {
                        "type": "integer",
                        "description": (
                            "Maximum capture height in pixels (64-1080)."
                            f" Default: {_DEFAULT_HEIGHT}."
                        ),
                    },
                    "max_tokens": {
                        "type": "integer",
                        "description": (
                            "Maximum answer tokens for the vision model"
                            " (32-1024). Default: 384."
                        ),
                    },
                    "region": {
                        "type": "string",
                        "description": (
                            "Optional screen crop region as 'X,Y,Width,Height'"
                            " in screen pixels; captures only that rectangle."
                        ),
                    },
                    "ocr_first": {
                        "type": "boolean",
                        "description": (
                            "Answer from confident local OCR text first and"
                            " fall back to the vision model otherwise. Default: false."
                        ),
                    },
                },
            },
            category="vision",
            required_capabilities=["system:admin"],
            requires_confirmation=False,
            timeout_seconds=180.0,
        )

    def _active_config(self) -> Any:
        if self._config is not None:
            return self._config
        from openjarvis.core.config import load_config

        return load_config()

    def _failure(self, message: str, category: str, **metadata: Any) -> ToolResult:
        return ToolResult(
            tool_name=self.tool_id,
            content=message,
            success=False,
            metadata={**metadata, "failure_category": category},
        )

    def execute(self, **params: Any) -> ToolResult:
        from openjarvis.tools.desktop_safety import desktop_tools_enabled

        try:
            config = self._active_config()
        except Exception as exc:  # noqa: BLE001 - tools report, never raise
            return self._failure(
                f"Screen vision failed: configuration could not be loaded"
                f" ({type(exc).__name__}).",
                "tool_error",
            )
        if not desktop_tools_enabled(config):
            return self._failure(
                "Screen vision blocked: desktop access is disabled. Enable"
                " [tools.desktop].enabled = true in the OpenJarvis"
                " configuration before asking about the screen.",
                "permission_denied",
                blocked=True,
                refusal="desktop_access_disabled",
            )
        if self._engine is None:
            return self._failure(
                "Screen vision is unavailable: no local inference engine is"
                " attached to this tool.",
                "tool_unavailable",
            )

        question = str(params.get("question") or "").strip()
        if not question:
            question = _DEFAULT_QUESTION
        width = _bounded_int(
            params.get("max_width"), _DEFAULT_WIDTH, 64, _MAX_WIDTH
        )
        height = _bounded_int(
            params.get("max_height"), _DEFAULT_HEIGHT, 64, _MAX_HEIGHT
        )
        max_tokens = _bounded_int(params.get("max_tokens"), 384, 32, 1024)
        ocr_only = bool(params.get("ocr_only", False))
        ocr_first = bool(params.get("ocr_first", False))
        region = str(params.get("region") or "").strip() or None
        if region is not None:
            try:
                from openjarvis.vision.capture import parse_region

                parse_region(region)
            except Exception as exc:  # noqa: BLE001 - tool reports, never raises
                return self._failure(
                    f"Screen vision failed: invalid region ({exc}).",
                    "invalid_input",
                )

        try:
            from openjarvis.vision.service import VisionService

            service = VisionService(
                self._engine,
                _engine_key(self._engine),
                config=config,
            )
            result = service.analyze(
                question=question,
                source="screen",
                include_ocr=True,
                ocr_only=ocr_only,
                ocr_first=ocr_first,
                remember=False,
                preferred_model=self._model,
                temperature=0.2,
                max_tokens=max_tokens,
                max_width=width,
                max_height=height,
                region=region,
            )
        except Exception as exc:  # noqa: BLE001 - tools report, never raise
            name = type(exc).__name__
            message = re.sub(r"\s+", " ", str(exc)).strip()[:300]
            logger.info("vision_screen failed: %s: %s", name, message)
            if "timeout" in name.lower() or "timed out" in message.lower():
                category = "timeout"
            elif "unavailable" in name.lower() or "disabled" in message.lower():
                category = "permission_denied"
            else:
                category = "tool_error"
            return self._failure(
                f"Screen vision failed: {name}"
                + (f": {message}" if message else "")
                + ".",
                category,
            )

        answer = str(getattr(result, "answer", "") or "").strip()
        if not answer:
            answer = (
                "OCR returned no text for the current screen."
                if ocr_only
                else "The local vision model did not return an answer."
            )
        ocr = getattr(result, "ocr", {}) or {}
        ocr_lines = ocr.get("lines") if isinstance(ocr, dict) else None
        warnings = list(getattr(result, "warnings", []) or [])
        model_info = (
            dict(getattr(result, "model", {}) or {})
            if isinstance(getattr(result, "model", None), dict)
            else {}
        )
        images = list(getattr(result, "images", []) or [])
        content = answer
        if warnings:
            content += "\nWarnings: " + "; ".join(str(w) for w in warnings[:3])
        return ToolResult(
            tool_name=self.tool_id,
            content=content,
            success=True,
            metadata={
                "question": question,
                "source": "screen",
                "provider": getattr(result, "provider", "model"),
                "ocr_only": ocr_only,
                "ocr_line_count": len(ocr_lines) if isinstance(ocr_lines, list) else 0,
                "model": {
                    key: model_info.get(key)
                    for key in (
                        "model",
                        "engine",
                        "requested_model",
                        "actual_model",
                        "usage",
                    )
                    if key in model_info
                },
                "images": images,
                "warnings": warnings,
                "timings": (
                    dict(getattr(result, "timings", {}) or {})
                    if isinstance(getattr(result, "timings", None), dict)
                    else {}
                ),
            },
        )


__all__ = ["VisionScreenTool"]
