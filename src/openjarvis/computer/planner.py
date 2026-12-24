"""Mission 15 deterministic planner for grounded computer control.

Plans can be built from a small deterministic natural-language grammar or from
an explicit structured plan (JSON / Python mapping).  Planning never touches
the desktop, never executes an action and never invents an approval: each step
is normalised, classified by :mod:`openjarvis.computer.safety` and bound to a
stable digest.  Plans with a level-3 step are ``BLOCKED``; plans with a level-2
step are ``AWAITING_APPROVAL``; everything else is ``PLANNED``.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping

from openjarvis.computer.models import (
    ComputerPlan,
    ComputerPlanError,
    PlanStatus,
    PlanStep,
    SafetyLevel,
    new_id,
)
from openjarvis.computer.safety import (
    classify_step,
    normalize_open_app,
    normalize_shortcut,
)
from openjarvis.tasks.planner import context_evidence_for_plan

MAX_PLAN_STEPS = 32

_TYPE_ALIASES = {
    "doubleclick": "double_click",
    "double-click": "double click",
    "double click": "double_click",
    "wait": "wait_for_change",
    "wait_for_change": "wait_for_change",
    "keyboard": "keyboard_shortcut",
    "shortcut": "keyboard_shortcut",
    "press": "keyboard_shortcut",
    "open": "open_app",
    "launch": "open_app",
    "focus": "focus_app",
    "activate": "focus_app",
    "switch": "focus_app",
    "type": "type_text",
    "enter": "type_text",
    "write": "type_text",
    "menu": "navigate_menu",
    "navigate": "navigate_menu",
    "list_windows": "windows",
    "list-windows": "windows",
}

_COMMAND_VERBS = (
    r"observe|look|read\s+(?:the\s+)?screen|what(?:'s|\s+is)\s+on\s+(?:the\s+)?screen|"
    r"windows|list\s+windows|inspect|open|launch|start|focus|switch|activate|"
    r"double[-\s]?click|click|tap|scroll|type|enter|write|press|send|shortcut|"
    r"navigate|menu|wait|minimize|maximize|restore|move\s+(?:the\s+)?window|"
    r"resize\s+(?:the\s+)?window|write\s+file|append\s+(?:to\s+)?file|"
    r"read\s+file|list\s+files|search\s+files|run\s+command|run\s+terminal|"
    r"locate|find\s+on\s+screen|browser|browse|open\s+file|reveal|"
    r"execute\s+command|terminal"
)
_CLAUSE_SPLIT = re.compile(
    rf"(?:\r?\n|;|,\s*then\b|\s+then\s+|,\s*(?=(?:{_COMMAND_VERBS})\b))",
    re.I,
)
_QUOTED = re.compile(r"[\"'\u201c\u2018]([^\"'\u201d\u2019]+)[\"'\u201d\u2019]")


def _strip_quotes(value: Any) -> str:
    text = str(value if value is not None else "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def _clean_label(value: str) -> str:
    text = str(value or "").strip()
    text = re.sub(r"^(?:the|a|an)\s+", "", text, flags=re.I)
    text = re.sub(
        r"\s+(?:button|link|tab|menu\s*item|checkbox|control|icon)$",
        "",
        text,
        flags=re.I,
    )
    return text.strip()


def _extract_quoted(text: str) -> str:
    match = _QUOTED.search(text)
    return match.group(1).strip() if match else ""


def _truthy(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _parse_seconds(text: str, default: float = 5.0) -> float:
    match = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds)?", text)
    if not match:
        return default
    try:
        return max(0.1, min(float(match.group(1)), 60.0))
    except ValueError:
        return default


def _parse_scroll(clause: str) -> dict[str, Any] | None:
    match = re.match(
        r"^(?:scroll|page)\s+(?:(?P<dir>up|down|left|right)\b)?(?P<rest>.*)$",
        clause,
        re.I,
    )
    if not match:
        return None
    direction = (match.group("dir") or "down").lower()
    rest = match.group("rest") or ""
    notches = 3
    amount = re.search(
        r"(?:by\s+)?(\d+)\s*(?:notch(?:es)?|clicks?|steps?)?", rest, re.I
    )
    if amount:
        notches = max(1, min(int(amount.group(1)), 25))
    params: dict[str, Any] = {"direction": direction, "notches": notches}
    point = re.search(r"at\s*\(?\s*(-?\d+)\s*,\s*(-?\d+)\s*\)?", rest)
    if point:
        params["x"] = int(point.group(1))
        params["y"] = int(point.group(2))
    return {"type": "scroll", "target": None, "params": params}


def _parse_clause(clause: str) -> dict[str, Any]:
    text = " ".join(str(clause or "").strip().split())
    text = re.sub(r"^(?:jarvis[,:\s]+)", "", text, flags=re.I)
    text = re.sub(r"^please\s+", "", text, flags=re.I)
    if not text:
        raise ComputerPlanError("empty planning clause")
    lower = text.casefold()

    if lower in {"observe", "observe screen", "observe desktop", "screen"} or re.match(
        r"^(?:observe|look\s+at|read)\s+(?:the\s+)?(?:screen|desktop)\b", text, re.I
    ):
        return {
            "type": "observe",
            "target": None,
            "params": {"include_ocr": bool(re.search(r"\bocr\b|\btext\b", text, re.I))},
        }
    if lower in {"windows", "list windows", "show windows", "window list"}:
        return {"type": "windows", "target": None, "params": {}}

    match = re.match(r"^(?:inspect|describe|examine)\s*(?P<target>.*)$", text, re.I)
    if match:
        target = match.group("target").strip()
        target = re.sub(
            r"^(?:the\s+)?(?:window|app|application)\s+", "", target, flags=re.I
        )
        return {
            "type": "inspect",
            "target": _strip_quotes(target) or None,
            "params": {"include_ocr": bool(re.search(r"\bocr\b", text, re.I))},
        }

    # -- browser primitives (before generic open/read/click/type) -----------
    match = re.match(
        r"^(?:browser\s+open|open\s+(?:the\s+)?(?:url|page|website)|browse\s+to)\s+(?P<url>.+)$",
        text,
        re.I,
    )
    if match:
        url = _strip_quotes(match.group("url").strip())
        return {"type": "browser_open", "target": url, "params": {"url": url}}

    if re.match(
        r"^(?:browser\s+(?:read|page|text)(?:\s+.*)?|read\s+(?:the\s+)?(?:browser\s+)?page)$",
        text,
        re.I,
    ):
        return {"type": "browser_read", "target": None, "params": {}}

    match = re.match(r"^browser\s+click\s+(?P<target>.+)$", text, re.I)
    if match:
        raw_target = match.group("target").strip()
        target = _extract_quoted(raw_target) or _strip_quotes(raw_target)
        params: dict[str, Any] = {}
        if raw_target.casefold().startswith("selector "):
            params["selector"] = _strip_quotes(raw_target[9:].strip())
        elif raw_target.casefold().startswith("text "):
            params["text"] = _extract_quoted(raw_target[5:]) or _strip_quotes(
                raw_target[5:].strip()
            )
        else:
            params["selector"] = target
        return {"type": "browser_click", "target": target, "params": params}

    match = re.match(
        r"^browser\s+type\s+(?P<body>.+?)\s+into\s+(?P<selector>.+)$",
        text,
        re.I,
    )
    if match:
        body = match.group("body").strip()
        text_value = _extract_quoted(body) or _strip_quotes(body)
        selector = _strip_quotes(match.group("selector").strip())
        return {
            "type": "browser_type",
            "target": selector,
            "params": {"text": text_value, "selector": selector},
        }

    # -- vision-grounded locating -------------------------------------------
    match = re.match(
        r"^(?:vision\s+)?(?:locate|find)\s+(?P<body>.+?)\s+on\s+(?:the\s+)?screen$",
        text,
        re.I,
    )
    if not match:
        match = re.match(
            r"^(?:vision\s+locate|locate\s+with\s+vision)\s+(?P<body>.+)$",
            text,
            re.I,
        )
    if match:
        body = match.group("body").strip()
        label = _extract_quoted(body) or _strip_quotes(
            re.sub(r"^(?:the\s+)?(?:label|text|button)\s+", "", body, flags=re.I)
        )
        return {
            "type": "vision_locate",
            "target": label,
            "params": {"label": label},
        }

    # -- guarded workspace files --------------------------------------------
    match = re.match(
        r"^append\s+(?:to\s+)?file\s+(?P<path>\"[^\"]+\"|'[^']+'|\S+)\s+"
        r"(?:with\s+)?(?:content\s+)?(?P<content>.+)$",
        text,
        re.I,
    )
    if match:
        content = match.group("content").strip()
        content_value = _strip_quotes(content)
        return {
            "type": "file_write",
            "target": _strip_quotes(match.group("path").strip()),
            "params": {
                "path": _strip_quotes(match.group("path").strip()),
                "content": content_value,
                "mode": "append",
            },
        }

    match = re.match(
        r"^(?:write|create)\s+(?:to\s+)?file\s+(?P<path>\"[^\"]+\"|'[^']+'|\S+)\s+"
        r"(?:with\s+)?(?:content\s+)?(?P<content>.+)$",
        text,
        re.I,
    )
    if match:
        content = match.group("content").strip()
        # A fully quoted content value keeps its inner punctuation/spaces.
        content_value = _strip_quotes(content)
        return {
            "type": "file_write",
            "target": _strip_quotes(match.group("path").strip()),
            "params": {
                "path": _strip_quotes(match.group("path").strip()),
                "content": content_value,
                "mode": "write",
            },
        }

    match = re.match(
        r"^write\s+(?P<content>.+?)\s+to\s+file\s+(?P<path>.+)$",
        text,
        re.I,
    )
    if match:
        content_value = _strip_quotes(match.group("content").strip())
        path_value = _strip_quotes(match.group("path").strip())
        return {
            "type": "file_write",
            "target": path_value,
            "params": {
                "path": path_value,
                "content": content_value,
                "mode": "write",
            },
        }

    match = re.match(
        r"^(?:read|show)\s+(?:the\s+)?(?:file|contents\s+of(?:\s+file)?)\s+(?P<path>.+)$",
        text,
        re.I,
    )
    if match:
        path_value = _strip_quotes(match.group("path").strip())
        return {
            "type": "file_read",
            "target": path_value,
            "params": {"path": path_value},
        }

    match = re.match(
        r"^(?:list|show)\s+files(?:\s+(?:in|under)\s+(?P<path>.+?))?"
        r"(?P<rec>\s+recursively)?$",
        text,
        re.I,
    )
    if match:
        raw_path = (match.group("path") or "").strip()
        if raw_path.casefold().startswith("recursively"):
            raw_path = raw_path[11:].strip()
        path_value = _strip_quotes(raw_path) if raw_path else "."
        return {
            "type": "file_list",
            "target": path_value,
            "params": {
                "path": path_value,
                "recursive": bool(match.group("rec"))
                or raw_path.casefold().startswith("recursively"),
            },
        }

    match = re.match(
        r"^search\s+files(?:\s+(?:in|under)\s+(?P<path>.+?))?\s+for\s+(?P<query>.+)$",
        text,
        re.I,
    )
    if match:
        raw_path = (match.group("path") or "").strip()
        path_value = _strip_quotes(raw_path) if raw_path else "."
        query_raw = match.group("query").strip()
        query_value = _extract_quoted(query_raw) or _strip_quotes(query_raw)
        return {
            "type": "file_search",
            "target": path_value,
            "params": {"path": path_value, "query": query_value},
        }

    match = re.match(
        r"^open\s+file\s+(?P<path>.+)$",
        text,
        re.I,
    )
    if match:
        path_value = _strip_quotes(match.group("path").strip())
        return {
            "type": "open_file",
            "target": path_value,
            "params": {"path": path_value},
        }

    match = re.match(
        r"^(?:reveal|show)\s+(?:file\s+|path\s+)?(?P<path>.+?)\s+in\s+"
        r"(?:file\s+)?explorer$",
        text,
        re.I,
    )
    if not match:
        match = re.match(r"^reveal\s+(?:file\s+|path\s+)?(?P<path>.+)$", text, re.I)
    if match:
        path_value = _strip_quotes(match.group("path").strip())
        return {
            "type": "reveal_path",
            "target": path_value,
            "params": {"path": path_value},
        }

    # -- guarded terminal ----------------------------------------------------
    match = re.match(
        r"^(?:run|execute)\s+(?:the\s+)?(?:terminal\s+|shell\s+)?command\s+(?P<cmd>.+)$",
        text,
        re.I,
    )
    if not match:
        match = re.match(
            r"^(?:run|execute)\s+in\s+(?:the\s+)?(?:terminal|shell)[:\s]+(?P<cmd>.+)$",
            text,
            re.I,
        )
    if not match:
        match = re.match(
            r"^terminal\s+(?:run\s+|execute\s+)?(?P<cmd>.+)$",
            text,
            re.I,
        )
    if match:
        raw_cmd = match.group("cmd").strip()
        command_value = _strip_quotes(raw_cmd)
        return {
            "type": "terminal_run",
            "target": None,
            "params": {"command": command_value},
        }

    match = re.match(
        r"^(?:open|launch|start)\s+(?:the\s+)?(?P<app>.+?)(?:\s+app(?:lication)?)?$",
        text,
        re.I,
    )
    if match and not re.search(r"\bmenu\b", match.group("app"), re.I):
        app = _strip_quotes(match.group("app").strip())
        return {"type": "open_app", "target": app, "params": {}}

    match = re.match(
        r"^(?:focus|switch\s+to|activate|bring\s+to\s+front)\s+(?:the\s+)?(?:window\s+|app\s+)?(?P<target>.+)$",
        text,
        re.I,
    )
    if match:
        target = _strip_quotes(match.group("target").strip())
        return {"type": "focus_app", "target": target, "params": {}}

    match = re.match(
        r"^(?P<action>minimize|maximize|restore)\s+(?:the\s+)?"
        r"(?:window\s+|app(?:lication)?\s+)?(?P<target>.+)$",
        text,
        re.I,
    )
    if match:
        target = _strip_quotes(match.group("target").strip())
        return {
            "type": "manage_window",
            "target": target,
            "params": {"action": match.group("action").lower()},
        }

    match = re.match(
        r"^move\s+(?:the\s+)?(?:window\s+)?(?P<target>.+?)\s+to\s+"
        r"\(?\s*(?P<x>-?\d+)\s*,\s*(?P<y>-?\d+)\s*\)?$",
        text,
        re.I,
    )
    if match:
        return {
            "type": "manage_window",
            "target": _strip_quotes(match.group("target").strip()),
            "params": {
                "action": "move",
                "x": int(match.group("x")),
                "y": int(match.group("y")),
            },
        }

    match = re.match(
        r"^resize\s+(?:the\s+)?(?:window\s+)?(?P<target>.+?)\s+to\s+"
        r"(?P<width>\d+)\s*(?:x|\u00d7)\s*(?P<height>\d+)$",
        text,
        re.I,
    )
    if match:
        return {
            "type": "manage_window",
            "target": _strip_quotes(match.group("target").strip()),
            "params": {
                "action": "resize",
                "width": int(match.group("width")),
                "height": int(match.group("height")),
            },
        }

    if re.match(r"^double[-\s]?click\b", text, re.I):
        rest = re.sub(r"^double[-\s]?click(?:\s+on)?\s*", "", text, flags=re.I).strip()
        quoted = _extract_quoted(rest)
        target = quoted or _clean_label(rest)
        return {
            "type": "double_click",
            "target": target,
            "params": {"count": 2},
        }

    if re.match(r"^(?:click|tap)\b", text, re.I):
        rest = re.sub(r"^(?:click|tap)(?:\s+on)?\s*", "", text, flags=re.I).strip()
        quoted = _extract_quoted(rest)
        target = quoted or _clean_label(rest)
        return {"type": "click", "target": target, "params": {"count": 1}}

    scroll = _parse_scroll(text)
    if scroll is not None:
        return scroll

    match = re.match(
        r"^(?:type|enter|write)\s+(?:the\s+)?(?:text\s+)?(?P<body>.+)$",
        text,
        re.I,
    )
    if match:
        body = match.group("body").strip()
        into = re.match(
            r"^(?P<text>.+?)\s+(?:into|in|to)\s+(?:the\s+)?(?:field\s+|box\s+)?(?P<target>.+)$",
            body,
            re.I,
        )
        if into:
            raw_text = into.group("text").strip()
            target = into.group("target").strip()
            text_value = _extract_quoted(raw_text) or _strip_quotes(raw_text)
            field = _extract_quoted(target) or _clean_label(target)
            if field.casefold() in {
                "focused field",
                "focused control",
                "current field",
            }:
                field = ""
            params: dict[str, Any] = {"text": text_value}
            return {
                "type": "type_text",
                "target": field or "focused",
                "params": params,
            }
        quoted = _extract_quoted(body)
        text_value = quoted or _strip_quotes(body)
        return {
            "type": "type_text",
            "target": "focused",
            "params": {"text": text_value},
        }

    match = re.match(
        r"^(?:press|send|shortcut)\s+(?:the\s+)?(?:key(?:s)?\s+|shortcut\s+)?(?P<key>.+?)(?:\s+key(?:s)?)?$",
        text,
        re.I,
    )
    if match:
        shortcut = _strip_quotes(match.group("key").strip())
        return {
            "type": "keyboard_shortcut",
            "target": shortcut,
            "params": {"shortcut": shortcut},
        }

    match = re.match(
        r"^(?:(?:navigate|go)\s+(?:to\s+)?(?:the\s+)?(?:menu\s+)?|menu\s+)(?P<path>.+)$",
        text,
        re.I,
    )
    if match:
        path = match.group("path").strip()
        labels = _split_menu(path)
        return {"type": "navigate_menu", "target": labels, "params": {"items": labels}}

    match = re.match(
        r"^wait(?:\s+for)?(?:\s+(?:a|the))?(?:\s+ui)?(?:\s+change)?(?P<rest>.*)$",
        text,
        re.I,
    )
    if match and re.match(r"^wait(?:\s|$)", lower):
        seconds = _parse_seconds(match.group("rest") or "", 5.0)
        return {
            "type": "wait_for_change",
            "target": None,
            "params": {"seconds": seconds, "timeout_seconds": seconds},
        }

    raise ComputerPlanError(
        f"Could not deterministically parse clause {text[:180]!r}. Use a "
        "supported primitive sentence or supply a structured plan with --plan-file."
    )


def _split_menu(path: str) -> list[str]:
    raw = str(path or "").strip()
    raw = re.sub(r"^(?:the\s+)?(?:menu\s+)?", "", raw, flags=re.I)
    parts = re.split(r"\s*(?:->|>|\u2192|\|)\s*", raw)
    if len(parts) == 1:
        parts = re.split(r"\s*,\s*", raw)
    return [_clean_label(_strip_quotes(part.strip())) for part in parts if part.strip()]


def parse_goal(goal: str) -> list[dict[str, Any]]:
    """Parse a deterministic natural-language goal into raw step dicts."""
    raw = str(goal or "").strip()
    if not raw:
        raise ComputerPlanError("goal must not be empty")
    raw = re.sub(r"^(?:jarvis[,:\s]+)", "", raw, flags=re.I)
    raw = re.sub(r"^please\s+", "", raw, flags=re.I)
    clauses = [part.strip() for part in _CLAUSE_SPLIT.split(raw) if part.strip()]
    if not clauses:
        raise ComputerPlanError("goal must contain at least one action clause")
    return [_parse_clause(clause) for clause in clauses]


def _derive_steps(plan_data: Any) -> list[dict[str, Any]]:
    if plan_data is None:
        return []
    if isinstance(plan_data, str):
        text = plan_data.strip()
        if not text:
            return []
        try:
            plan_data = json.loads(text)
        except ValueError as exc:
            raise ComputerPlanError(
                f"structured plan is not valid JSON: {exc}"
            ) from exc
    if isinstance(plan_data, (list, tuple)):
        return [dict(item) for item in plan_data if isinstance(item, Mapping)]
    if not isinstance(plan_data, Mapping):
        raise ComputerPlanError("structured plan must be an object or a list of steps")
    mapping = (
        plan_data.get("plan")
        if isinstance(plan_data.get("plan"), Mapping)
        else plan_data
    )
    for key in ("steps", "actions"):
        if isinstance(mapping.get(key), (list, tuple)):
            return [dict(item) for item in mapping[key] if isinstance(item, Mapping)]
    if any(k in mapping for k in ("type", "action", "primitive", "kind", "tool")):
        return [dict(mapping)]
    raise ComputerPlanError("structured plan has no steps/actions list")


def _step_kind(raw: Mapping[str, Any]) -> str:
    value = (
        raw.get("type")
        or raw.get("action")
        or raw.get("primitive")
        or raw.get("kind")
        or raw.get("tool")
        or ""
    )
    kind = str(value).strip().lower().replace("-", "_") if value else ""
    if kind == "double-click":
        kind = "double_click"
    if kind == "double click":
        kind = "double_click"
    if kind.startswith("desktop_"):
        if kind == "desktop_click":
            count = raw.get("count")
            if count is None and isinstance(raw.get("params"), Mapping):
                count = raw["params"].get("count")
            kind = "double_click" if int(count or 1) == 2 else "click"
        elif kind == "desktop_type":
            kind = "type_text"
        elif kind == "desktop_scroll":
            kind = "scroll"
        elif kind == "desktop_activate":
            kind = "focus_app"
        elif kind in {"desktop_screen", "desktop_context", "desktop_understand"}:
            kind = "observe"
        elif kind == "desktop_move":
            kind = "unsupported_desktop_move"
    return _TYPE_ALIASES.get(kind, kind)


def _preconditions(kind: str) -> list[str]:
    return {
        "observe": ["desktop access enabled", "backend capability available"],
        "windows": ["desktop access enabled", "backend capability available"],
        "inspect": ["desktop access enabled", "target window uniquely identified"],
        "focus_app": [
            "target window uniquely resolves in a fresh observation",
            "safe-interaction activation policy permits the window",
        ],
        "click": [
            "target element or coordinates uniquely grounded in a fresh observation",
            "safe-interaction click policy permits the target",
        ],
        "double_click": [
            "target element or coordinates uniquely grounded in a fresh observation",
            "safe-interaction click policy permits the target",
        ],
        "navigate_menu": [
            "each menu label uniquely grounded in a fresh observation",
            "safe-interaction click policy permits every label",
        ],
        "scroll": [
            "bounded direction and notch count",
            "coordinates valid when supplied",
        ],
        "type_text": [
            "target is a uniquely grounded, enabled, typeable, non-sensitive field",
            "ordinary text passes safe-interaction checks",
        ],
        "keyboard_shortcut": [
            "shortcut is on the explicit allowlist",
            "consequential shortcut has explicit plan approval",
        ],
        "open_app": [
            "application is on the harmless local allowlist",
            "launched without a shell and without arguments",
        ],
        "manage_window": [
            "target window uniquely resolves in a fresh observation",
            "window action and geometry are bounded and supported",
        ],
        "file_write": [
            "target path resolves inside [security].allowed_dirs",
            "explicit approval for the workspace file write",
        ],
        "file_read": ["target path resolves inside [security].allowed_dirs"],
        "file_list": ["target directory resolves inside [security].allowed_dirs"],
        "file_search": ["search root resolves inside [security].allowed_dirs"],
        "open_file": [
            "target file resolves inside [security].allowed_dirs",
            "file extension is on the safe open allowlist",
            "desktop access enabled for launching the default application",
        ],
        "reveal_path": [
            "target path resolves inside [security].allowed_dirs",
            "desktop access enabled for the file manager",
        ],
        "terminal_run": [
            "command passes the dangerous-command refusal list",
            "working directory resolves inside [security].allowed_dirs",
            "explicit approval for command execution",
        ],
        "vision_locate": [
            "desktop access enabled and screen capture available",
            "local Vision model configured and reachable",
        ],
        "browser_open": [
            "browser tools enabled",
            "URL passes safe navigation and SSRF checks",
        ],
        "browser_read": [
            "browser tools enabled",
            "page is open in the managed session",
        ],
        "browser_click": [
            "browser tools enabled",
            "target element uniquely grounded in the current page",
            "safe-interaction click policy permits the target",
        ],
        "browser_type": [
            "browser tools enabled",
            "target is a uniquely grounded, non-sensitive field",
            "browser text input policy permits the text",
        ],
        "wait_for_change": [
            "desktop access enabled",
            "baseline observation digest available",
        ],
    }.get(kind, ["primitive is supported"])


def _postconditions(kind: str) -> list[str]:
    return {
        "observe": [
            "fresh observation hashed and returned",
            "re-read observation digest matches",
        ],
        "windows": [
            "fresh window inventory hashed",
            "re-read observation digest matches",
        ],
        "inspect": [
            "window and controls observed",
            "re-read observation digest matches",
        ],
        "focus_app": ["target window is foreground in a fresh observation"],
        "click": [
            "fresh post-action observation re-read",
            "observable state change verified",
        ],
        "double_click": [
            "fresh post-action observation re-read",
            "observable state change verified",
        ],
        "navigate_menu": [
            "fresh observation after each menu click verified",
            "final desktop state change verified",
        ],
        "scroll": [
            "fresh post-action observation re-read",
            "observable state change verified",
        ],
        "type_text": [
            "field value read back matches the intended text or observable state changed"
        ],
        "keyboard_shortcut": [
            "fresh post-action observation re-read",
            "observable state change verified",
        ],
        "open_app": ["new desktop state observed after launch"],
        "manage_window": [
            "fresh observation confirms the requested window state or bounds"
        ],
        "file_write": ["written content is reopened and read back consistently"],
        "file_read": ["fresh validated-handle read reproduces digest and bounds"],
        "file_list": ["fresh bounded listing reproduces the listing digest"],
        "file_search": ["fresh bounded search reproduces the same matches"],
        "open_file": ["fresh desktop state observed after opening the contained file"],
        "reveal_path": [
            "fresh desktop state observed after revealing the contained path"
        ],
        "terminal_run": [
            "read-only command re-run matched or explicit verification file read back"
        ],
        "vision_locate": ["coordinates are within the captured display bounds"],
        "browser_open": ["fresh page read confirms the target URL"],
        "browser_read": ["fresh body read reproduces the reported digest"],
        "browser_click": ["post-click page state change observed"],
        "browser_type": ["field value read back matches the typed text"],
        "wait_for_change": ["desktop observation digest changed within the timeout"],
    }.get(kind, [])


def normalize_step(raw: Mapping[str, Any], index: int) -> PlanStep:
    """Normalise one raw step, then attach its safety classification."""
    kind = _step_kind(raw)
    params: dict[str, Any] = {}
    nested = raw.get("params")
    if isinstance(nested, Mapping):
        params.update(dict(nested))
    if isinstance(raw.get("arguments"), Mapping):
        params.update(dict(raw["arguments"]))
    for key in (
        "element_id",
        "window_id",
        "x",
        "y",
        "count",
        "button",
        "role",
        "direction",
        "notches",
        "amount",
        "seconds",
        "timeout_seconds",
        "poll_interval_seconds",
        "wait_seconds",
        "include_ocr",
        "max_lines",
        "text",
        "value",
        "input_text",
        "typed_text",
        "content",
        "command",
        "cwd",
        "mode",
        "path",
        "query",
        "url",
        "selector",
        "ref",
        "action",
        "width",
        "height",
        "label",
        "recursive",
        "max_depth",
        "max_entries",
        "max_bytes",
        "max_results",
        "max_files",
        "workspace_id",
        "verify_path",
        "verify_sha256",
        "shortcut",
        "key",
        "app",
        "application",
        "menu",
        "items",
        "project",
    ):
        if key in raw and key not in params:
            params[key] = raw[key]
    target: Any = raw.get("target")
    if target is None and isinstance(raw.get("params"), Mapping):
        target = raw["params"].get("target")
    if isinstance(target, str):
        target = target.strip()

    if kind == "double_click":
        params["count"] = 2
    if kind == "click":
        params["count"] = 1

    if kind == "navigate_menu":
        if isinstance(target, (list, tuple)):
            labels = [str(item).strip() for item in target if str(item).strip()]
        elif str(target or "").strip():
            labels = _split_menu(str(target))
        else:
            items = (
                params.get("items")
                if isinstance(params.get("items"), (list, tuple))
                else params.get("menu")
            )
            labels = (
                [str(item).strip() for item in items if str(item).strip()]
                if isinstance(items, (list, tuple))
                else _split_menu(str(items or ""))
            )
        if not labels:
            raise ComputerPlanError(
                f"step {index}: navigate_menu requires at least one menu label"
            )
        target = labels
        params["items"] = list(labels)
        params.pop("menu", None)
    elif kind in {"click", "double_click"}:
        target = str(target or params.get("target") or "").strip()
        if isinstance(target, str) and target.casefold() in {"focused", "none", "null"}:
            target = ""
        if not target and not params.get("element_id"):
            if params.get("x") is None or params.get("y") is None:
                raise ComputerPlanError(
                    f"step {index}: {kind} requires target, element_id or both x and y"
                )
            target = f"{params.get('x')},{params.get('y')}"
        if target:
            target = _strip_quotes(target)
    elif kind == "type_text":
        text_value = None
        for key in ("text", "value", "input_text", "typed_text"):
            if key in params and params[key] is not None:
                text_value = params[key]
                break
        if text_value is None:
            for key in ("text", "value", "input_text", "typed_text"):
                if key in raw and raw[key] is not None:
                    text_value = raw[key]
                    break
        if not isinstance(text_value, str):
            text_value = "" if text_value is None else str(text_value)
        for key in ("value", "input_text", "typed_text"):
            params.pop(key, None)
        params["text"] = text_value
        if not text_value:
            raise ComputerPlanError(f"step {index}: type_text requires non-empty text")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in text_value):
            raise ComputerPlanError(
                f"step {index}: type_text supports single-line ordinary text only"
            )
        target = str(target or params.get("target") or "").strip()
        if isinstance(target, str) and target.casefold() in {"", "none", "null"}:
            target = "focused"
    elif kind == "keyboard_shortcut":
        shortcut = (
            target
            if target not in (None, "")
            else params.get("shortcut", params.get("key", ""))
        )
        params.pop("key", None)
        parsed = normalize_shortcut(shortcut)
        shortcut_text = str(shortcut or "").strip()
        if parsed.get("ok"):
            shortcut_text = str(parsed["shortcut"])
            params["shortcut"] = shortcut_text
        else:
            params["shortcut"] = shortcut_text
        target = shortcut_text
    elif kind == "open_app":
        app = (
            target
            if target not in (None, "")
            else params.get("app", params.get("application", ""))
        )
        app_text = str(app or "").strip()
        params.pop("application", None)
        normalized_app = normalize_open_app(app_text)
        params["app"] = normalized_app if normalized_app is not None else app_text
        if normalized_app is not None:
            params["app_id"] = normalized_app["app_id"]
        target = app_text
    elif kind == "focus_app":
        window_id = str(params.get("window_id") or "").strip()
        target_text = str(target or "").strip()
        if not target_text:
            target_text = window_id
        if not target_text:
            raise ComputerPlanError(
                f"step {index}: focus_app requires a window title, app name or window_id"
            )
        # A window handle supplied as the target is grounded by exact id, not
        # by title/app matching.
        if not window_id and target_text.casefold().startswith("hwnd:"):
            params["window_id"] = target_text
        target = target_text
    elif kind == "manage_window":
        action = str(params.get("action") or "").strip().lower()
        if action not in {"move", "resize", "minimize", "maximize", "restore"}:
            raise ComputerPlanError(
                f"step {index}: manage_window action must be move, resize, "
                "minimize, maximize or restore"
            )
        if action == "move":
            try:
                params["x"] = int(params.get("x"))
                params["y"] = int(params.get("y"))
            except (TypeError, ValueError) as exc:
                raise ComputerPlanError(
                    f"step {index}: manage_window move requires integer x and y"
                ) from exc
        elif action == "resize":
            try:
                params["width"] = int(params.get("width"))
                params["height"] = int(params.get("height"))
            except (TypeError, ValueError) as exc:
                raise ComputerPlanError(
                    f"step {index}: manage_window resize requires integer width and height"
                ) from exc
        params["action"] = action
        target_text = str(target or params.get("window_id") or "").strip()
        if not target_text:
            raise ComputerPlanError(
                f"step {index}: manage_window requires a window title, app name or window_id"
            )
        if not params.get("window_id") and target_text.casefold().startswith("hwnd:"):
            params["window_id"] = target_text
        target = target_text
    elif kind == "file_write":
        path_value = str(target or params.get("path") or "").strip()
        if not path_value:
            raise ComputerPlanError(f"step {index}: file_write requires a path")
        if "content" not in params or params.get("content") is None:
            raise ComputerPlanError(f"step {index}: file_write requires content")
        mode = str(params.get("mode") or "write").strip().lower()
        if mode not in {"write", "append"}:
            raise ComputerPlanError(
                f"step {index}: file_write mode must be write or append"
            )
        params["path"] = path_value
        params["content"] = str(params.get("content"))
        params["mode"] = mode
        target = path_value
    elif kind in {"file_read", "open_file", "reveal_path"}:
        path_value = str(target or params.get("path") or "").strip()
        if not path_value:
            raise ComputerPlanError(f"step {index}: {kind} requires a path")
        params["path"] = path_value
        target = path_value
    elif kind == "file_list":
        path_value = str(target or params.get("path") or "").strip() or "."
        params["path"] = path_value
        params["recursive"] = _truthy(params.get("recursive"), False)
        try:
            depth = int(params.get("max_depth", 3))
        except (TypeError, ValueError):
            depth = 3
        params["max_depth"] = max(1, min(depth, 10))
        try:
            entries = int(params.get("max_entries", 200))
        except (TypeError, ValueError):
            entries = 200
        params["max_entries"] = max(1, min(entries, 1000))
        target = path_value
    elif kind == "file_search":
        query_value = str(params.get("query") or "").strip()
        if not query_value:
            raise ComputerPlanError(f"step {index}: file_search requires a query")
        path_value = str(target or params.get("path") or "").strip() or "."
        params["query"] = query_value
        params["path"] = path_value
        params["recursive"] = _truthy(params.get("recursive"), True)
        try:
            results = int(params.get("max_results", 100))
        except (TypeError, ValueError):
            results = 100
        params["max_results"] = max(1, min(results, 500))
        target = path_value
    elif kind == "terminal_run":
        command_value = str(params.get("command") or "").strip()
        if not command_value:
            raise ComputerPlanError(f"step {index}: terminal_run requires a command")
        if any(ord(ch) < 9 or ord(ch) == 127 for ch in command_value):
            raise ComputerPlanError(
                f"step {index}: terminal_run command contains control characters"
            )
        params["command"] = command_value
        try:
            timeout = float(params.get("timeout_seconds", 15.0))
        except (TypeError, ValueError):
            timeout = 15.0
        params["timeout_seconds"] = max(1.0, min(timeout, 120.0))
        target = None
    elif kind == "vision_locate":
        label_value = str(
            target or params.get("label") or params.get("query") or ""
        ).strip()
        if not label_value:
            raise ComputerPlanError(f"step {index}: vision_locate requires a label")
        params["label"] = label_value
        target = label_value
    elif kind == "browser_open":
        url_value = str(target or params.get("url") or "").strip()
        if not url_value:
            raise ComputerPlanError(f"step {index}: browser_open requires a URL")
        params["url"] = url_value
        target = url_value
    elif kind == "browser_read":
        target = None
    elif kind == "browser_click":
        params["target"] = str(target or params.get("target") or "").strip()
        if not (
            params["target"]
            or str(params.get("selector") or "").strip()
            or str(params.get("ref") or "").strip()
        ):
            raise ComputerPlanError(
                f"step {index}: browser_click requires target, selector or ref"
            )
        target = params["target"] or str(
            params.get("selector") or params.get("ref") or ""
        )
    elif kind == "browser_type":
        text_value = params.get("text", params.get("value"))
        if not isinstance(text_value, str) or not text_value:
            raise ComputerPlanError(
                f"step {index}: browser_type requires non-empty text"
            )
        selector = str(
            params.get("selector") or params.get("ref") or target or ""
        ).strip()
        if not selector:
            raise ComputerPlanError(
                f"step {index}: browser_type requires a selector or ref"
            )
        params["text"] = text_value
        params["selector"] = selector
        target = selector
    elif kind == "scroll":
        direction = str(params.get("direction") or "").strip().lower()
        if (
            not direction
            and isinstance(target, str)
            and target.lower()
            in {
                "up",
                "down",
                "left",
                "right",
            }
        ):
            direction = target.lower()
        if direction not in {"up", "down", "left", "right"}:
            raise ComputerPlanError(
                f"step {index}: scroll direction must be up, down, left or right"
            )
        raw_notches = params.get("notches", params.get("amount", 3))
        try:
            notches = int(raw_notches)
        except (TypeError, ValueError):
            notches = 0
        if notches < 1:
            raise ComputerPlanError(
                f"step {index}: scroll notches must be a positive integer"
            )
        params["direction"] = direction
        params["notches"] = min(notches, 25)
        params.pop("amount", None)
        target = None
    elif kind == "wait_for_change":
        raw_seconds = params.get("seconds", params.get("timeout_seconds", 5.0))
        try:
            seconds = max(0.1, min(float(raw_seconds), 60.0))
        except (TypeError, ValueError):
            raise ComputerPlanError(f"step {index}: wait seconds must be a number")
        params["seconds"] = seconds
        params["timeout_seconds"] = seconds
        target = None
    elif kind == "observe":
        params["include_ocr"] = _truthy(params.get("include_ocr"), False)
        target = None
    elif kind == "windows":
        target = None
    elif kind == "inspect":
        target_text = str(target or params.get("window_id") or "").strip()
        if target_text:
            target = _strip_quotes(target_text)
        elif target is None:
            target = None
    # Preserve unknown primitives so safety marks them BLOCKED instead of
    # silently dropping them from the plan.
    decision = classify_step(kind, target, params)
    step = PlanStep(
        index=index,
        action_id=str(raw.get("action_id") or raw.get("id") or f"a{index}"),
        type=kind,
        target=target,
        params=params,
        description=str(
            raw.get("description") or _default_description(kind, target, params, index)
        ),
        safety_level=int(decision.level),
        requires_approval=bool(decision.requires_approval),
        blocked_reason=str(decision.refusal if decision.blocked else ""),
        safety_reason=str(decision.reason),
        grounding={
            "status": "not_grounded_yet",
            "policy": "grounded freshly at execution time from observed UI elements",
        },
        preconditions=_preconditions(kind),
        postconditions=_postconditions(kind),
    )
    step.ensure_binding()
    return step


def _default_description(
    kind: str, target: Any, params: Mapping[str, Any], index: int
) -> str:
    if kind == "type_text":
        return f"Enter {len(str(params.get('text') or ''))} characters into {target or 'the focused field'}"
    if kind == "keyboard_shortcut":
        return f"Send keyboard shortcut {target}"
    if kind == "open_app":
        return f"Open allowlisted application {target}"
    if kind == "manage_window":
        action = str(params.get("action") or "manage")
        if action == "move":
            return f"Move window {target} to ({params.get('x')}, {params.get('y')})"
        if action == "resize":
            return f"Resize window {target} to {params.get('width')}x{params.get('height')}"
        return f"{action.capitalize()} window {target}"
    if kind == "navigate_menu":
        return "Navigate menu " + " > ".join(str(item) for item in target or [])
    if kind == "scroll":
        return f"Scroll {params.get('direction')} by {params.get('notches')} notches"
    if kind == "file_write":
        return (
            f"{str(params.get('mode') or 'write').capitalize()} workspace file {target} "
            f"({len(str(params.get('content') or ''))} chars)"
        )
    if kind == "file_read":
        return f"Read workspace file {target}"
    if kind == "file_list":
        return f"List workspace files in {target}"
    if kind == "file_search":
        return f"Search workspace files in {target} ({len(str(params.get('query') or ''))} char query)"
    if kind == "open_file":
        return f"Open contained file {target} in its default application"
    if kind == "reveal_path":
        return f"Reveal contained path {target} in the file manager"
    if kind == "terminal_run":
        return (
            "Run a guarded terminal command "
            f"({len(str(params.get('command') or ''))} chars)"
        )
    if kind == "vision_locate":
        return f"Locate {target} on screen using Vision grounding"
    if kind == "browser_open":
        return f"Open {target} in the browser"
    if kind == "browser_read":
        return "Read the current browser page"
    if kind == "browser_click":
        return f"Click browser target {target}"
    if kind == "browser_type":
        return f"Type {len(str(params.get('text') or ''))} characters into browser field {target}"
    if kind == "wait_for_change":
        return f"Wait up to {params.get('seconds')}s for an observable UI change"
    if kind in {"observe", "windows", "inspect", "focus_app", "click", "double_click"}:
        return f"{kind.replace('_', ' ').capitalize()}" + (
            f" {target}" if target not in (None, "") else ""
        )
    return f"Primitive {kind or 'unknown'}"


def assign_plan_status(plan: ComputerPlan) -> str:
    """Derive the proposal status from the classified steps."""
    if any(int(step.safety_level) >= int(SafetyLevel.BLOCKED) for step in plan.steps):
        plan.status = PlanStatus.BLOCKED.value
    elif any(bool(step.requires_approval) for step in plan.steps):
        plan.status = PlanStatus.AWAITING_APPROVAL.value
    else:
        plan.status = PlanStatus.PLANNED.value
    return plan.status


class ComputerPlanner:
    """Deterministic, proposal-only planner for Project Sight."""

    def plan(
        self,
        goal: str = "",
        *,
        plan_data: Any = None,
        project: str = "",
        context: Any = None,
        plan_id: str | None = None,
        source: str | None = None,
        notes: list[str] | None = None,
    ) -> ComputerPlan:
        mapping = plan_data if isinstance(plan_data, Mapping) else {}
        if isinstance(mapping.get("plan"), Mapping):
            mapping = mapping["plan"]
        goal_text = str(goal or "").strip()
        if not goal_text and isinstance(mapping, Mapping):
            goal_text = str(mapping.get("goal") or "").strip()
        if not goal_text:
            raise ComputerPlanError("a non-empty goal is required")

        raw_steps = _derive_steps(plan_data)
        if raw_steps:
            effective_source = source or "structured_plan"
        else:
            raw_steps = parse_goal(goal_text)
            effective_source = source or "natural_language"
        if not raw_steps:
            raise ComputerPlanError("plan contains no steps")
        if len(raw_steps) > MAX_PLAN_STEPS:
            raise ComputerPlanError(
                f"plan has {len(raw_steps)} steps; the bounded maximum is {MAX_PLAN_STEPS}"
            )
        steps = [normalize_step(raw, i + 1) for i, raw in enumerate(raw_steps)]
        seen_ids: set[str] = set()
        for step in steps:
            if step.action_id in seen_ids:
                raise ComputerPlanError(f"duplicate action id: {step.action_id}")
            seen_ids.add(step.action_id)

        context_refs, context_summary = context_evidence_for_plan(
            context, goal_text, project=project
        )
        plan = ComputerPlan(
            plan_id=plan_id or new_id("plan"),
            goal=goal_text,
            steps=steps,
            source=effective_source,
            planner=str(mapping.get("planner") or "mission15_deterministic"),
            project=str(project or mapping.get("project") or ""),
            notes=[*(notes or []), *(str(n) for n in mapping.get("notes") or [])],
            context_refs=[dict(ref) for ref in context_refs],
            context_summary=[str(item) for item in context_summary],
            task_id=str(mapping.get("task_id") or ""),
            source_task_id=str(mapping.get("source_task_id") or ""),
        )
        assign_plan_status(plan)
        for note in context_summary:
            if note not in plan.notes:
                plan.notes.append(note)
        plan.ensure_hash()
        return plan

    def from_steps(
        self,
        goal: str,
        steps: list[dict[str, Any]],
        *,
        project: str = "",
        context: Any = None,
        plan_id: str | None = None,
        source: str = "structured_plan",
        notes: list[str] | None = None,
        task_id: str = "",
        source_task_id: str = "",
    ) -> ComputerPlan:
        return self.plan(
            goal,
            plan_data={
                "goal": goal,
                "steps": steps,
                "task_id": task_id,
                "source_task_id": source_task_id,
            },
            project=project,
            context=context,
            plan_id=plan_id,
            source=source,
            notes=notes,
        )


__all__ = [
    "ComputerPlanner",
    "MAX_PLAN_STEPS",
    "assign_plan_status",
    "normalize_step",
    "parse_goal",
]
