"""Mission 15 Project Sight safety classification.

Levels
------
0  observation only (observe, windows, inspect, wait)
1  low-risk interaction (focus, ordinary click/scroll/type/shortcut, menu nav,
   opening a harmless allowlisted application)
2  explicit confirmation required (consequential UI labels or shortcuts such as
   Save/Submit/Send/Confirm/OK/Apply/Close/Exit, Ctrl+S, Ctrl+W, Alt+F4)
3  blocked (payments, credentials, security bypasses, destructive or
   irreversible actions, privilege escalation, unsafe apps/shortcuts)

The existing Mission 8.7 safe-interaction helpers remain the source of truth
for payment/destructive/security/CAPTCHA refusals and sensitive text/fields.
This module adds deterministic classification on top of them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from openjarvis.computer.files import open_file_extension_allowed
from openjarvis.computer.models import SafetyLevel
from openjarvis.computer.terminal import validate_command
from openjarvis.tools.desktop_safety import (
    check_activate_target,
    check_desktop_click_target,
    check_desktop_type_target,
)

#: Harmless local GUI applications that may be opened by name.  Nothing is run
#: through a shell and no arbitrary executable path or command line is allowed.
ALLOWED_APPS: dict[str, dict[str, Any]] = {
    "notepad": {"executable": "notepad.exe", "aliases": ("notepad", "notepad.exe")},
    "calc": {
        "executable": "calc.exe",
        "aliases": ("calc", "calc.exe", "calculator", "calculatorapp"),
    },
    "mspaint": {
        "executable": "mspaint.exe",
        "aliases": ("mspaint", "mspaint.exe", "paint", "paint.exe"),
    },
    "explorer": {
        "executable": "explorer.exe",
        "aliases": ("explorer", "explorer.exe", "file explorer"),
    },
    "charmap": {
        "executable": "charmap.exe",
        "aliases": ("charmap", "charmap.exe", "character map"),
    },
    "write": {
        "executable": "write.exe",
        "aliases": ("write", "write.exe", "wordpad", "wordpad.exe"),
    },
}

#: Explicitly named blocked application families.  Anything outside the
#: harmless allowlist is blocked, so this list is documentation/explanation.
BLOCKED_APP_NAMES = frozenset(
    {
        "cmd",
        "cmd.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
        "wt",
        "wt.exe",
        "terminal",
        "windowsterminal",
        "regedit",
        "regedit.exe",
        "wscript",
        "wscript.exe",
        "cscript",
        "cscript.exe",
        "mshta",
        "mshta.exe",
        "bash",
        "wsl",
        "taskmgr",
        "taskmgr.exe",
        "control",
        "mmc",
        "credwiz",
        "cmdkey",
    }
)

#: Keyboard keys accepted by the allowlist (canonical name -> display name).
ALLOWED_KEYS: dict[str, str] = {
    **{chr(code).lower(): chr(code).lower() for code in range(ord("a"), ord("z") + 1)},
    **{str(d): str(d) for d in range(10)},
    "f1": "f1",
    "f2": "f2",
    "f3": "f3",
    "f4": "f4",
    "f5": "f5",
    "f6": "f6",
    "f7": "f7",
    "f8": "f8",
    "f9": "f9",
    "f10": "f10",
    "f11": "f11",
    "f12": "f12",
    "enter": "enter",
    "return": "enter",
    "esc": "escape",
    "escape": "escape",
    "tab": "tab",
    "space": "space",
    "backspace": "backspace",
    "back": "backspace",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "page_up": "pageup",
    "pagedown": "pagedown",
    "page_down": "pagedown",
    "up": "up",
    "arrowup": "up",
    "down": "down",
    "arrowdown": "down",
    "left": "left",
    "arrowleft": "left",
    "right": "right",
    "arrowright": "right",
}

ALLOWED_MODIFIERS = frozenset({"ctrl", "control", "alt", "shift"})
_FORBIDDEN_MODIFIERS = frozenset(
    {"win", "windows", "meta", "super", "cmd", "command", "os"}
)
_FORBIDDEN_KEYS = frozenset(
    {"delete", "del", "insert", "ins", "printscreen", "prtsc", "apps", "menu"}
)
_FORBIDDEN_COMBOS = frozenset(
    {
        "ctrl+alt+delete",
        "ctrl+alt+del",
        "ctrl+shift+escape",
        "ctrl+shift+esc",
        "alt+shift+numlock",
        "alt+shift+printscreen",
    }
)

_OBSERVE_TYPES = frozenset({"observe", "windows", "inspect", "wait_for_change"})
_LOW_RISK_TYPES = frozenset(
    {
        "focus_app",
        "click",
        "double_click",
        "scroll",
        "type_text",
        "keyboard_shortcut",
        "navigate_menu",
        "open_app",
        "manage_window",
    }
)

#: Consequential but permitted UI labels: require explicit plan approval.
_CONSEQUENTIAL_LABEL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:save|save\s+as|save\s+all|save\s+changes?|submit|send|confirm|"
        r"ok|okay|apply|install|update|upgrade|close|exit|quit|finish|"
        r"continue|accept|agree|yes|replace|overwrite|sign\s+in|log\s+in|"
        r"login|print|run|publish|post|download|open\s+file|browse)\b",
        re.I,
    ),
)

#: Sensitive/destructive labels that are always refused.
_BLOCKED_LABEL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "credential or account-security action",
        re.compile(
            r"\b(?:show\s+password|reveal\s+password|remember\s+password|"
            r"change\s+password|reset\s+password|two[-\s]?factor|2fa|mfa|"
            r"authenticator|security\s+key|passkey|credential|credentials|"
            r"bank(?:ing)?|credit\s+card|debit\s+card|wallet|bitcoin|"
            r"crypto\s+transfer|wire\s+transfer|send\s+money|transfer\s+funds)\b",
            re.I,
        ),
    ),
    (
        "irreversible or destructive action",
        re.compile(
            r"\b(?:delete|erase|wipe|format|destroy|permanent(?:ly)?|"
            r"factory\s+reset|reset\s+(?:this\s+pc|device|computer)|"
            r"shut\s*down|restart|sign\s+out|log\s+off|empty\s+recycle\s+bin|"
            r"remove\s+all|clear\s+all|discard\s+changes|do\s+not\s+save)\b",
            re.I,
        ),
    ),
    (
        "security or access-control bypass",
        re.compile(
            r"\b(?:run\s+as\s+administrator|elevate|user\s+account\s+control|"
            r"\buac\b|disable\s+(?:antivirus|firewall|defender|security)|"
            r"turn\s+off\s+(?:antivirus|firewall|defender|security)|"
            r"windows\s+security|registry\s+editor|regedit|task\s+manager|"
            r"bypass\s+(?:login|password|auth\w*|security)|unlock\s+(?:device|account)|"
            r"allow\s+access|change\s+security\s+settings)\b",
            re.I,
        ),
    ),
)


@dataclass(frozen=True)
class SafetyDecision:
    level: int
    reason: str
    refusal: str = ""
    requires_approval: bool = False
    blocked: bool = False
    normalized: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": int(self.level),
            "level_name": _LEVEL_NAMES.get(int(self.level), "unknown"),
            "reason": self.reason,
            "refusal": self.refusal,
            "requires_approval": bool(self.requires_approval),
            "blocked": bool(self.blocked),
            "normalized": self.normalized,
        }


_LEVEL_NAMES = {
    0: "observation",
    1: "low_risk",
    2: "confirmation_required",
    3: "blocked",
}


def normalize_open_app(app: Any) -> Optional[dict[str, Any]]:
    """Return the allowlist entry for a harmless app name, or ``None``."""
    raw = str(app or "").strip().lower()
    if not raw:
        return None
    # No paths, command lines, URLs, quotes or shell metacharacters.
    if len(raw) > 40 or any(ch in raw for ch in "/\\\"';&|<>`$%()"):
        return None
    raw = re.sub(r"\s+(?:app|application)$", "", raw).strip()
    compact = raw[:-4] if raw.endswith(".exe") else raw
    for app_id, entry in ALLOWED_APPS.items():
        aliases = {alias.casefold() for alias in entry.get("aliases", ())}
        if raw in aliases or compact in aliases or app_id == compact:
            return {
                "app_id": app_id,
                "requested": raw,
                "executable": entry["executable"],
                "arguments": [],
            }
    return None


def normalize_shortcut(shortcut: Any) -> dict[str, Any]:
    """Parse and validate a keyboard shortcut.

    Returns a dict with ``ok`` plus either canonical ``shortcut``/``modifiers``/
    ``key`` or ``reason``.  Unsupported keys, Win/Meta, Delete and forbidden
    combinations are rejected.
    """
    raw = str(shortcut or "").strip()
    if not raw:
        return {"ok": False, "reason": "empty keyboard shortcut"}
    if len(raw) > 64:
        return {"ok": False, "reason": "keyboard shortcut is too long"}
    tokens = [
        part.strip().lower() for part in re.split(r"\s*\+\s*", raw) if part.strip()
    ]
    if not tokens:
        return {"ok": False, "reason": "empty keyboard shortcut"}
    # Allow space-separated forms like "ctrl s" only when every token is a
    # modifier/key and there is no "+" already.
    if len(tokens) == 1 and " " in tokens[0]:
        tokens = tokens[0].split()
    key_token = tokens[-1]
    mod_tokens = tokens[:-1]
    normalized_modifiers: list[str] = []
    for token in mod_tokens:
        token = token.strip().lower()
        if token in {"ctrl", "control"}:
            canon = "ctrl"
        elif token in {"alt", "option"}:
            canon = "alt"
        elif token == "shift":
            canon = "shift"
        elif token in _FORBIDDEN_MODIFIERS:
            return {
                "ok": False,
                "reason": f"the {token} key is not permitted in desktop shortcuts",
            }
        else:
            return {"ok": False, "reason": f"unsupported modifier {token!r}"}
        if canon not in normalized_modifiers:
            normalized_modifiers.append(canon)
    key_clean = key_token.strip().lower()
    if key_clean in _FORBIDDEN_KEYS:
        return {"ok": False, "reason": f"the {key_clean} key is not permitted"}
    if key_clean not in ALLOWED_KEYS:
        return {"ok": False, "reason": f"unsupported key {key_token!r}"}
    key = ALLOWED_KEYS[key_clean]
    # Canonical ordering: ctrl, alt, shift, key.
    ordered = [m for m in ("ctrl", "alt", "shift") if m in normalized_modifiers]
    canonical = "+".join([*ordered, key])
    if (
        canonical in _FORBIDDEN_COMBOS
        or "+".join([*ordered, key_clean]) in _FORBIDDEN_COMBOS
    ):
        return {"ok": False, "reason": f"the shortcut {canonical!r} is not permitted"}
    return {
        "ok": True,
        "shortcut": canonical,
        "modifiers": ordered,
        "key": key,
    }


def _blocked_click_label(label: Any) -> Optional[str]:
    text = str(label or "").strip()
    if not text:
        return None
    existing = check_desktop_click_target(text)
    if existing:
        return existing
    for reason, pattern in _BLOCKED_LABEL_PATTERNS:
        if pattern.search(text):
            return reason
    return None


def _consequential_label(label: Any) -> bool:
    text = str(label or "").strip()
    if not text:
        return False
    # Strip punctuation/mnemonics for the label check.
    probe = re.sub(r"[&._]", " ", text).strip()
    if _CONSEQUENTIAL_LABEL_PATTERNS[0].search(probe):
        return True
    lowered = probe.casefold()
    if lowered in {
        "save",
        "submit",
        "send",
        "confirm",
        "ok",
        "apply",
        "close",
        "exit",
        "install",
        "update",
    }:
        return True
    return False


def _decision(level: int, reason: str, **kwargs: Any) -> SafetyDecision:
    return SafetyDecision(
        level=int(level),
        reason=reason,
        requires_approval=int(level) == int(SafetyLevel.CONFIRMATION_REQUIRED),
        blocked=int(level) >= int(SafetyLevel.BLOCKED),
        **kwargs,
    )


def classify_step(
    action_type: Any,
    target: Any = None,
    params: Any = None,
    *,
    descriptor: Any = None,
) -> SafetyDecision:
    """Classify one primitive into a safety level 0..3."""
    kind = str(action_type or "").strip().lower().replace("-", "_")
    if kind == "doubleclick":
        kind = "double_click"
    if kind == "wait":
        kind = "wait_for_change"
    if kind == "keyboard":
        kind = "keyboard_shortcut"
    param_map = params if isinstance(params, Mapping) else {}

    # -- guarded workspace files --------------------------------------------
    if kind in {"file_read", "file_list", "file_search"}:
        if kind == "file_search" and not str(param_map.get("query") or "").strip():
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked file search: empty query",
                refusal="file_search requires a non-empty query",
            )
        return _decision(int(SafetyLevel.OBSERVE), "read-only workspace file access")

    if kind == "file_write":
        path = str(param_map.get("path") or target or "").strip()
        if not path:
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked file write: missing path",
                refusal="file_write requires a path",
            )
        mode = str(param_map.get("mode") or "write").strip().lower()
        if mode not in {"write", "append"}:
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked file write: unsupported mode",
                refusal="file_write mode must be write or append",
            )
        return _decision(
            int(SafetyLevel.CONFIRMATION_REQUIRED),
            f"workspace file {mode} requires explicit plan approval",
            normalized=path[:200],
        )

    if kind == "open_file":
        path = str(param_map.get("path") or target or "").strip()
        if not path:
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked open_file: missing path",
                refusal="open_file requires a path",
            )
        allowed, reason = open_file_extension_allowed(path)
        if not allowed:
            return _decision(
                int(SafetyLevel.BLOCKED),
                f"blocked open_file: {reason}",
                refusal=reason,
                normalized=path[:200],
            )
        return _decision(
            int(SafetyLevel.LOW_RISK),
            "opening an allowlisted contained file in its default application",
            normalized=path[:200],
        )

    if kind == "reveal_path":
        path = str(param_map.get("path") or target or "").strip()
        if not path:
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked reveal_path: missing path",
                refusal="reveal_path requires a path",
            )
        return _decision(
            int(SafetyLevel.LOW_RISK),
            "revealing a contained path in the system file manager",
            normalized=path[:200],
        )

    # -- guarded terminal ----------------------------------------------------
    if kind == "terminal_run":
        command = param_map.get("command")
        canonical, refusal = validate_command(command)
        if refusal:
            return _decision(
                int(SafetyLevel.BLOCKED),
                f"blocked terminal command: {refusal}",
                refusal=refusal,
                normalized=canonical[:120],
            )
        return _decision(
            int(SafetyLevel.CONFIRMATION_REQUIRED),
            "terminal command execution always requires explicit plan approval",
            normalized=canonical[:120],
        )

    # -- vision grounding ----------------------------------------------------
    if kind == "vision_locate":
        label = str(target or param_map.get("label") or "").strip()
        if (
            not label
            or len(label) > 200
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in label)
        ):
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked vision locate: invalid label",
                refusal="vision_locate requires a non-empty ordinary label",
            )
        return _decision(
            int(SafetyLevel.OBSERVE),
            "Vision-grounded location is an observation only",
            normalized=label[:120],
        )

    # -- browser -------------------------------------------------------------
    if kind == "browser_open":
        url = str(target or param_map.get("url") or "").strip()
        lowered = url.casefold()
        if not url or len(url) > 2048 or any(ord(ch) < 32 for ch in url):
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked browser navigation: invalid URL",
                refusal="browser_open requires a valid URL",
            )
        if re.match(r"^[a-z][a-z0-9+.-]*:", lowered) and not lowered.startswith(
            ("http://", "https://")
        ):
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked browser navigation: unsupported URL scheme",
                refusal="only http and https URLs may be opened in the browser",
                normalized=url[:160],
            )
        return _decision(
            int(SafetyLevel.LOW_RISK),
            "ordinary browser navigation through safe-navigation checks",
            normalized=url[:200],
        )

    if kind == "browser_read":
        return _decision(
            int(SafetyLevel.LOW_RISK),
            "reading the managed browser page is bounded and content-free in receipts",
        )

    if kind == "browser_click":
        label = str(
            target
            or param_map.get("target")
            or param_map.get("selector")
            or param_map.get("ref")
            or ""
        ).strip()
        if not label:
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked browser click: missing target",
                refusal="browser_click requires a target, selector or ref",
            )
        refusal = _blocked_click_label(label)
        if refusal:
            return _decision(
                int(SafetyLevel.BLOCKED),
                f"blocked browser click: {refusal}",
                refusal=refusal,
                normalized=label[:200],
            )
        return _decision(
            int(SafetyLevel.CONFIRMATION_REQUIRED),
            "browser click requires explicit plan approval and fresh grounding",
            normalized=label[:200],
        )

    if kind == "browser_type":
        text = str(param_map.get("text") or param_map.get("value") or "")
        selector = str(
            param_map.get("selector") or param_map.get("ref") or target or ""
        ).strip()
        if not text or not selector:
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked browser typing: missing text or field",
                refusal="browser_type requires text and a selector or ref",
            )
        refusal = check_desktop_type_target(selector, None, text)
        if refusal:
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked browser typing: sensitive field, credential/payment text or policy refusal",
                refusal=refusal,
                normalized=selector[:120],
            )
        return _decision(
            int(SafetyLevel.CONFIRMATION_REQUIRED),
            "browser text entry requires explicit plan approval and fresh grounding",
            normalized=selector[:120],
        )

    if kind in _OBSERVE_TYPES:
        return _decision(int(SafetyLevel.OBSERVE), "read-only observation")

    if kind not in _LOW_RISK_TYPES:
        return _decision(
            int(SafetyLevel.BLOCKED),
            "unsupported or unknown primitive",
            refusal=f"primitive {kind!r} is not supported",
            normalized=kind,
        )

    if kind == "focus_app":
        label = str(target or param_map.get("window_id") or param_map.get("app") or "")
        refusal = check_activate_target(label)
        if refusal:
            return _decision(
                int(SafetyLevel.BLOCKED),
                f"blocked window activation: {refusal}",
                refusal=refusal,
                normalized=label[:200],
            )
        return _decision(
            int(SafetyLevel.LOW_RISK), "ordinary window focus", normalized=label[:200]
        )

    if kind in {"click", "double_click", "navigate_menu"}:
        labels: list[str] = []
        if isinstance(target, (list, tuple)):
            labels = [str(item) for item in target if str(item).strip()]
        elif target is not None and str(target).strip():
            labels = [str(target)]
        if not labels:
            labels = [str(param_map.get("target") or "")]
        combined = " > ".join(item for item in labels if item)
        refusal = None
        for label in [*labels, combined]:
            refusal = _blocked_click_label(label)
            if refusal:
                break
        if not refusal and isinstance(descriptor, Mapping):
            refusal = _blocked_click_label(
                descriptor.get("name") or descriptor.get("automation_id")
            )
        if refusal:
            return _decision(
                int(SafetyLevel.BLOCKED),
                f"blocked UI action: {refusal}",
                refusal=refusal,
                normalized=combined[:200],
            )
        # Consequential check uses the most specific label (last menu item).
        decisive = labels[-1] if labels else combined
        if _consequential_label(decisive) or _consequential_label(combined):
            return _decision(
                int(SafetyLevel.CONFIRMATION_REQUIRED),
                f"consequential UI action {decisive!r} requires explicit plan approval",
                normalized=combined[:200],
            )
        return _decision(
            int(SafetyLevel.LOW_RISK),
            "ordinary UI interaction",
            normalized=combined[:200],
        )

    if kind == "type_text":
        text = param_map.get("text", param_map.get("value", ""))
        field_label = str(target or param_map.get("target") or "")
        refusal = check_desktop_type_target(field_label or None, descriptor, text)
        if not refusal and field_label:
            refusal = check_desktop_type_target(field_label, None, None)
        if refusal:
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked text entry: sensitive field, credential/payment text or policy refusal",
                refusal=refusal,
                normalized=field_label[:120],
            )
        return _decision(
            int(SafetyLevel.LOW_RISK),
            "ordinary text entry into a verified non-sensitive field",
            normalized=field_label[:120] or "focused",
        )

    if kind == "keyboard_shortcut":
        shortcut_raw = (
            target if target not in (None, "") else param_map.get("shortcut", "")
        )
        parsed = normalize_shortcut(shortcut_raw)
        if not parsed.get("ok"):
            return _decision(
                int(SafetyLevel.BLOCKED),
                f"blocked keyboard shortcut: {parsed.get('reason')}",
                refusal=str(parsed.get("reason") or "unsupported shortcut"),
                normalized=str(shortcut_raw or "")[:80],
            )
        canonical = str(parsed["shortcut"])
        if (
            canonical
            in {
                "ctrl+s",
                "ctrl+w",
                "ctrl+q",
                "ctrl+p",
                "alt+f4",
                "enter",
            }
            or canonical.endswith("+enter")
            or canonical.endswith("+f4")
        ):
            return _decision(
                int(SafetyLevel.CONFIRMATION_REQUIRED),
                f"consequential shortcut {canonical!r} requires explicit plan approval",
                normalized=canonical,
            )
        return _decision(
            int(SafetyLevel.LOW_RISK),
            "ordinary keyboard shortcut",
            normalized=canonical,
        )

    if kind == "open_app":
        app_name = target if target not in (None, "") else param_map.get("app", "")
        normalized_app = normalize_open_app(app_name)
        if normalized_app is None:
            raw = str(app_name or "").strip().lower()
            if raw in BLOCKED_APP_NAMES or any(
                name in raw
                for name in (
                    "cmd",
                    "powershell",
                    "regedit",
                    "wscript",
                    "mshta",
                    "terminal",
                    "shell",
                )
            ):
                reason = f"application {raw!r} is on the blocked shell/security list"
            else:
                reason = (
                    f"application {raw!r} is not in the harmless allowlist "
                    f"({', '.join(sorted(ALLOWED_APPS))})"
                )
            return _decision(
                int(SafetyLevel.BLOCKED),
                f"blocked app launch: {reason}",
                refusal=reason,
                normalized=raw[:80],
            )
        return _decision(
            int(SafetyLevel.LOW_RISK),
            f"opening allowlisted harmless application {normalized_app['app_id']!r}",
            normalized=normalized_app,
        )

    if kind == "manage_window":
        action = str(param_map.get("action") or "").strip().lower()
        if action not in {"move", "resize", "minimize", "maximize", "restore"}:
            return _decision(
                int(SafetyLevel.BLOCKED),
                "blocked window management: unsupported action",
                refusal=f"window action {action!r} is not supported",
                normalized=action[:80],
            )
        if action == "move":
            try:
                x, y = int(param_map.get("x")), int(param_map.get("y"))
            except (TypeError, ValueError):
                x = y = 10000
            if not (-10000 <= x <= 10000 and -10000 <= y <= 10000):
                return _decision(
                    int(SafetyLevel.BLOCKED),
                    "blocked window management: coordinates out of range",
                    refusal="window coordinates are out of range",
                )
        if action == "resize":
            try:
                width, height = (
                    int(param_map.get("width")),
                    int(param_map.get("height")),
                )
            except (TypeError, ValueError):
                width = height = 0
            if not (120 <= width <= 10000 and 120 <= height <= 10000):
                return _decision(
                    int(SafetyLevel.BLOCKED),
                    "blocked window management: dimensions out of range",
                    refusal="window dimensions must be between 120 and 10000 pixels",
                )
        return _decision(
            int(SafetyLevel.LOW_RISK),
            f"ordinary window {action} operation",
            normalized=action,
        )

    if kind == "scroll":
        return _decision(
            int(SafetyLevel.LOW_RISK), "ordinary bounded scrolling", normalized=target
        )

    return _decision(
        int(SafetyLevel.BLOCKED),
        "unsupported primitive",
        refusal="unsupported primitive",
    )


__all__ = [
    "ALLOWED_APPS",
    "ALLOWED_KEYS",
    "ALLOWED_MODIFIERS",
    "BLOCKED_APP_NAMES",
    "SafetyDecision",
    "classify_step",
    "normalize_open_app",
    "normalize_shortcut",
]
