"""Safe-interaction rules and explicit desktop access policy.

Desktop tools are opt-in and deny-by-default (``tools.desktop.enabled``).  On
top of that gate, every action is checked before any pointer/keyboard input is
sent:

* clicks/activations on payment, destructive, account, CAPTCHA, security-control
  or executable targets are refused before any input reaches the desktop;
* typing into credential/payment/one-time-code fields is refused, as is typing
  text that is plainly a credential, payment number or private key;
* audit metadata is derived from tool/action/target/outcome only - never OCR
  text, window contents, typed values or screenshots.

The helpers here are dependency-free and reuse the browser safe-interaction
rules where the same forbidden-action vocabulary applies.
"""

from __future__ import annotations

import math
import re
from typing import Any, Optional

from openjarvis.tools.browser_safety import (
    _looks_sensitive,
    check_click_target,
    check_click_target_static,
    check_fill_target,
    check_fill_target_static,
    is_sensitive_field_descriptor,
    sanitize_target_for_audit,
)

#: Every built-in desktop tool. Kept in one place so access gating, capability
#: inventory and audit classification cannot drift apart.
DESKTOP_TOOL_NAMES = frozenset(
    {
        "desktop_activate",
        "desktop_capture",
        "desktop_click",
        "desktop_context",
        "desktop_move",
        "desktop_open_app",
        "desktop_screen",
        "desktop_scroll",
        "desktop_status",
        "desktop_type",
        "desktop_understand",
    }
)


def is_desktop_tool_name(name: Any) -> bool:
    text = str(name or "").strip().lower()
    if text in DESKTOP_TOOL_NAMES:
        return True
    return text.startswith("desktop_")


def desktop_tools_enabled(config: Any) -> bool:
    """Return True only when desktop access was explicitly enabled.

    Missing config, a missing section or any non-``True`` value is a deny.
    Calling a desktop tool object directly in unit tests does not consult this
    switch; agent/CLI/MCP tool selection does.
    """
    if config is None:
        return False
    tools = getattr(config, "tools", None)
    desktop = getattr(tools, "desktop", None)
    return getattr(desktop, "enabled", False) is True


def desktop_setting(config: Any, name: str, default: Any) -> Any:
    """Read one ``[tools.desktop]`` setting without requiring a full config."""
    if config is None:
        return default
    tools = getattr(config, "tools", None)
    desktop = getattr(tools, "desktop", None)
    return getattr(desktop, name, default)


def desktop_tool_kwargs(name: Any, config: Any = None) -> dict[str, Any]:
    """Bind a desktop tool to the caller's configured bounds when supplied.

    Only recognized desktop tools receive settings; other names get ``{}`` so
    callers can share one instantiation path with file/browser tools.
    """
    if not is_desktop_tool_name(name) or config is None:
        return {}
    width, height = clamp_capture_dimensions(
        desktop_setting(config, "max_width", DEFAULT_MAX_WIDTH),
        desktop_setting(config, "max_height", DEFAULT_MAX_HEIGHT),
    )
    return {
        "max_width": width,
        "max_height": height,
        "timeout_seconds": clamp_timeout(
            desktop_setting(config, "timeout_seconds", DEFAULT_CAPTURE_TIMEOUT)
        ),
        "allow_ocr": bool(desktop_setting(config, "allow_ocr", True)),
    }


# ---------------------------------------------------------------------------
# Bounds and coordinates
# ---------------------------------------------------------------------------

MIN_CAPTURE_DIMENSION = 64
MAX_CAPTURE_WIDTH = 4096
MAX_CAPTURE_HEIGHT = 2160
DEFAULT_MAX_WIDTH = 1920
DEFAULT_MAX_HEIGHT = 1080
MIN_CAPTURE_TIMEOUT = 1.0
MAX_CAPTURE_TIMEOUT = 60.0
DEFAULT_CAPTURE_TIMEOUT = 15.0


def clamp_capture_dimensions(
    max_width: Any,
    max_height: Any,
) -> tuple[int, int]:
    """Clamp requested capture bounds to the supported resolution limits."""
    try:
        width = int(max_width)
    except (TypeError, ValueError):
        width = DEFAULT_MAX_WIDTH
    try:
        height = int(max_height)
    except (TypeError, ValueError):
        height = DEFAULT_MAX_HEIGHT
    width = max(MIN_CAPTURE_DIMENSION, min(width, MAX_CAPTURE_WIDTH))
    height = max(MIN_CAPTURE_DIMENSION, min(height, MAX_CAPTURE_HEIGHT))
    return width, height


def clamp_timeout(value: Any) -> float:
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        timeout = DEFAULT_CAPTURE_TIMEOUT
    if not math.isfinite(timeout):
        timeout = DEFAULT_CAPTURE_TIMEOUT
    return max(MIN_CAPTURE_TIMEOUT, min(timeout, MAX_CAPTURE_TIMEOUT))


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return int(round(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = float(text)
        except ValueError:
            return None
        if not math.isfinite(parsed):
            return None
        return int(round(parsed))
    return None


def normalize_bounds(raw: Any) -> Optional[dict[str, int]]:
    """Validate an ``x/y/width/height`` rectangle, rejecting infinite values."""
    if not isinstance(raw, dict):
        return None
    x = _as_int(raw.get("x"))
    y = _as_int(raw.get("y"))
    width = _as_int(raw.get("width"))
    height = _as_int(raw.get("height"))
    if None in (x, y, width, height):
        return None
    if width is None or height is None or width <= 0 or height <= 0:
        return None
    # A rectangle larger than any plausible virtual desktop is a UIA sentinel.
    if abs(x) > 100000 or abs(y) > 100000 or width > 100000 or height > 100000:
        return None
    return {"x": int(x), "y": int(y), "width": int(width), "height": int(height)}


def display_bounds(displays: Any) -> list[dict[str, int]]:
    """Normalize a list of display rectangles."""
    out: list[dict[str, int]] = []
    if not isinstance(displays, list):
        return out
    for item in displays:
        bounds = normalize_bounds(item)
        if bounds is not None:
            out.append(bounds)
    return out


def validate_point(
    x: Any,
    y: Any,
    displays: Any,
) -> tuple[Optional[tuple[int, int]], Optional[str]]:
    """Validate a screen point against the observed display bounds.

    Returns ``((x, y), None)`` when valid or ``(None, reason)`` when the point
    is malformed or outside every observed display.  No point is accepted
    without observed display bounds: the backend must be able to say where the
    screen actually is.
    """
    px = _as_int(x)
    py = _as_int(y)
    if px is None or py is None:
        return None, "coordinates must be finite integers"
    bounds = display_bounds(displays)
    if not bounds:
        return None, "no display bounds were observed to validate the point"
    for rect in bounds:
        if (
            rect["x"] <= px < rect["x"] + rect["width"]
            and rect["y"] <= py < rect["y"] + rect["height"]
        ):
            return (px, py), None
    return None, "point is outside the observed display bounds"


def point_in_bounds(x: int, y: int, bounds: Any) -> bool:
    rect = normalize_bounds(bounds)
    if rect is None:
        return False
    return (
        rect["x"] <= x < rect["x"] + rect["width"]
        and rect["y"] <= y < rect["y"] + rect["height"]
    )


def bounds_center(bounds: Any) -> Optional[tuple[int, int]]:
    rect = normalize_bounds(bounds)
    if rect is None:
        return None
    return (
        rect["x"] + max(1, rect["width"] // 2),
        rect["y"] + max(1, rect["height"] // 2),
    )


# ---------------------------------------------------------------------------
# Safe interaction rules
# ---------------------------------------------------------------------------

_FORBIDDEN_DESKTOP_CLICK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "security-control or access-control action",
        re.compile(
            r"\b(?:run\s+as\s+administrator|user\s+account\s+control|"
            r"\buac(?:\s*prompt\b|\b)|"
            r"disable\s+(?:antivirus|firewall|defender|security)|"
            r"turn\s+off\s+(?:antivirus|firewall|defender|security)|"
            r"windows\s+security|credential\s+manager|registry\s+editor|regedit|"
            r"task\s+manager|change\s+security\s+settings|allow\s+access)\b",
            re.I,
        ),
    ),
    (
        "destructive system or irreversible action",
        re.compile(
            r"\b(?:format\s+(?:disk|drive)|shut\s*down|restart\s+(?:computer|pc|system)|"
            r"sign\s+out|log\s+off|reset\s+(?:this\s+pc|password)|factory\s+reset|"
            r"empty\s+recycle\s+bin|open\s+(?:terminal|powershell|cmd|command\s+prompt))\b",
            re.I,
        ),
    ),
    (
        "CAPTCHA or access-control bypass",
        re.compile(
            r"\b(?:captcha|recaptcha|hcaptcha|turnstile|i'?m\s+not\s+a\s+robot|"
            r"verify\s+you\s+are\s+human|bypass\s+(?:login|paywall|auth\w*))\b",
            re.I,
        ),
    ),
)

_FORBIDDEN_ACTIVATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "security-control window",
        re.compile(
            r"\b(?:user\s+account\s+control|windows\s+security|credential\s+manager|"
            r"registry\s+editor|regedit|windows\s+defender|antivirus|firewall)\b",
            re.I,
        ),
    ),
)

#: Text that is plainly a credential/payment value rather than ordinary text.
#: The value itself is never echoed back.
_SECRET_TEXT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bpass(?:word|wd|phrase|code)\s*[:=]\s*\S+"),
    re.compile(r"(?i)\b(?:api[_\s-]?key|secret|token|private[_\s-]?key)\s*[:=]\s*\S+"),
    re.compile(r"-----BEGIN\s+[A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:\d[ -]?){13,19}\b"),  # card-like number
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # US SSN-like
)

_SENSITIVE_ACTION_MESSAGE = (
    "this target is a payment, destructive, account, security-control, CAPTCHA"
    " or other consequential action that Jarvis does not perform."
)
_SENSITIVE_TYPE_MESSAGE = (
    "this field or text contains credentials, payment details, or other"
    " sensitive information. Jarvis does not enter passwords, payment details,"
    " or one-time codes."
)


def _looks_like_secret_text(text: Any) -> bool:
    value = str(text or "")
    if not value:
        return False
    return any(pattern.search(value) for pattern in _SECRET_TEXT_PATTERNS)


def check_desktop_click_target(
    target: Any,
    descriptor: Any = None,
) -> Optional[str]:
    """Return a refusal reason for a desktop click target, or ``None``."""
    text = str(target or "")
    if text:
        reason = check_click_target_static(text)
        if reason:
            return reason
        for reason, pattern in _FORBIDDEN_DESKTOP_CLICK_PATTERNS:
            if pattern.search(text):
                return reason
    descriptor_map = descriptor if isinstance(descriptor, dict) else {}
    label = (
        descriptor_map.get("name")
        or descriptor_map.get("label")
        or descriptor_map.get("text")
        or ""
    )
    if label:
        reason = check_click_target(label, descriptor_map)
        if reason:
            return reason
        for reason, pattern in _FORBIDDEN_DESKTOP_CLICK_PATTERNS:
            if pattern.search(str(label)):
                return reason
    for key in ("automation_id", "role", "id"):
        value = descriptor_map.get(key)
        if not value:
            continue
        reason = check_click_target_static(value)
        if reason:
            return reason
        for reason, pattern in _FORBIDDEN_DESKTOP_CLICK_PATTERNS:
            if pattern.search(str(value)):
                return reason
    return None


def check_desktop_type_target(
    target: Any,
    descriptor: Any = None,
    text: Any = None,
) -> Optional[str]:
    """Return a refusal reason for desktop text entry, or ``None``."""
    if _looks_like_secret_text(text):
        return _SENSITIVE_TYPE_MESSAGE
    if target and check_fill_target_static(target):
        return _SENSITIVE_TYPE_MESSAGE
    if isinstance(descriptor, dict):
        if descriptor.get("is_password"):
            return _SENSITIVE_TYPE_MESSAGE
        descriptor_for_check = dict(descriptor)
        descriptor_for_check.setdefault("label", descriptor.get("name", ""))
        if is_sensitive_field_descriptor(descriptor_for_check, target or ""):
            return _SENSITIVE_TYPE_MESSAGE
        if check_fill_target(target, descriptor_for_check):
            return _SENSITIVE_TYPE_MESSAGE
        role = str(descriptor.get("role") or "").lower()
        if role in {"passwordbox", "password"}:
            return _SENSITIVE_TYPE_MESSAGE
    return None


def check_activate_target(target: Any) -> Optional[str]:
    text = str(target or "")
    if not text:
        return None
    for reason, pattern in _FORBIDDEN_ACTIVATE_PATTERNS:
        if pattern.search(text):
            return reason
    return None


# ---------------------------------------------------------------------------
# Audit-safe metadata
# ---------------------------------------------------------------------------


def desktop_audit_preview(
    tool_name: str,
    agent: str,
    params: Any,
    metadata: Any = None,
    *,
    blocked: bool = False,
    refusal: str = "",
    failure_category: str = "",
) -> str:
    """Deterministic metadata-only audit description for a desktop call.

    Contains tool/agent/action/target/outcome. Never OCR text, window
    contents, typed values or screenshot bytes.
    """
    fields: list[str] = [f"tool={tool_name}", f"agent={agent}"]
    param_map = params if isinstance(params, dict) else {}
    meta_map = metadata if isinstance(metadata, dict) else {}
    evidence = meta_map.get("desktop_evidence")
    evidence = evidence if isinstance(evidence, dict) else {}

    action = (
        evidence.get("action")
        or param_map.get("action")
        or str(tool_name or "").removeprefix("desktop_")
    )
    if isinstance(action, str) and action:
        fields.append(f"desktop_action={action[:40]}")

    target = (
        param_map.get("target")
        or param_map.get("element_id")
        or param_map.get("window_id")
        or param_map.get("selector")
        or meta_map.get("target")
        or meta_map.get("element_id")
        or evidence.get("target")
        or evidence.get("window_id")
        or ""
    )
    if not target and ("x" in param_map or "y" in param_map):
        target = f"{param_map.get('x', '?')},{param_map.get('y', '?')}"
    safe_target = sanitize_target_for_audit(target)
    if safe_target:
        fields.append(f"target={safe_target}")

    window_id = evidence.get("window_id") or param_map.get("window_id") or ""
    if isinstance(window_id, (str, int)) and str(window_id):
        fields.append(f"window={str(window_id)[:60]}")

    app = evidence.get("app") or meta_map.get("foreground_app") or ""
    if isinstance(app, str) and app and not _looks_sensitive(app):
        fields.append(f"app={app[:60]}")

    if "text" in param_map:
        text_value = param_map.get("text")
        if isinstance(text_value, str):
            fields.append(f"text_length={len(text_value)}")
    elif isinstance(evidence.get("text_length"), int):
        fields.append(f"text_length={max(0, int(evidence['text_length']))}")

    if blocked:
        fields.append("blocked=true")
    if refusal:
        fields.append(f"refusal={str(refusal)[:60]}")
    category = failure_category or meta_map.get("failure_category") or ""
    if isinstance(category, str) and category:
        fields.append(f"failure_category={category[:60]}")
    return " ".join(fields)


# Re-export the shared rules so callers can import desktop safety from one
# module without knowing that browser_safety owns the common vocabulary.
__all__ = [
    "DEFAULT_CAPTURE_TIMEOUT",
    "DEFAULT_MAX_HEIGHT",
    "DEFAULT_MAX_WIDTH",
    "DESKTOP_TOOL_NAMES",
    "MAX_CAPTURE_HEIGHT",
    "MAX_CAPTURE_TIMEOUT",
    "MAX_CAPTURE_WIDTH",
    "MIN_CAPTURE_DIMENSION",
    "MIN_CAPTURE_TIMEOUT",
    "bounds_center",
    "check_activate_target",
    "check_desktop_click_target",
    "check_desktop_type_target",
    "clamp_capture_dimensions",
    "clamp_timeout",
    "desktop_audit_preview",
    "desktop_setting",
    "desktop_tool_kwargs",
    "desktop_tools_enabled",
    "display_bounds",
    "is_desktop_tool_name",
    "normalize_bounds",
    "point_in_bounds",
    "sanitize_target_for_audit",
    "validate_point",
]
