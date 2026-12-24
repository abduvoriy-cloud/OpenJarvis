"""Deterministic in-memory stand-in for the Windows desktop backend.

These tests are **mocked-interface** tests: ``FixtureDesktopBackend`` is not a
real desktop and nothing here proves a real screen was captured. It lets the
Python-side contract of the desktop tools (bounds validation, element
resolution, safe-interaction refusals, receipts, verification and audit) be
checked without touching the developer's actual desktop. Real-backend coverage
lives separately in ``test_desktop_live.py``.

``install(monkeypatch, backend)`` swaps the active backend for the duration of
one test through ``monkeypatch.setattr`` so the real backend selection is
restored automatically afterwards.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Optional

from openjarvis.tools import desktop as desktop_module
from openjarvis.tools.desktop import DesktopBackend


def make_element(
    role: str,
    name: str,
    bounds: Optional[dict[str, int]],
    *,
    automation_id: str = "",
    enabled: bool = True,
    is_password: bool = False,
    localized_role: str = "",
) -> dict[str, Any]:
    return {
        "role": role,
        "name": name,
        "automation_id": automation_id,
        "bounds": bounds,
        "enabled": enabled,
        "is_password": is_password,
        "localized_role": localized_role or role.lower(),
    }


def default_state() -> dict[str, Any]:
    """Three fixture windows, one focused edit field and three OCR lines."""
    return {
        "displays": [
            {"x": 0, "y": 0, "width": 1920, "height": 1080, "primary": True}
        ],
        "windows": [
            {
                "window_id": "hwnd:101",
                "title": "Settings \u2014 Jarvis Fixture",
                "app": "fixtureapp",
                "pid": 4242,
                "class_name": "FixtureWindow",
                "bounds": {"x": 0, "y": 0, "width": 1200, "height": 800},
                "foreground": True,
                "minimized": False,
                "elements": [
                    make_element(
                        "Button",
                        "Save",
                        {"x": 100, "y": 100, "width": 80, "height": 30},
                        automation_id="saveButton",
                    ),
                    make_element(
                        "Button",
                        "Cancel",
                        {"x": 200, "y": 100, "width": 80, "height": 30},
                        automation_id="cancelButton",
                    ),
                    make_element(
                        "Edit",
                        "Name",
                        {"x": 100, "y": 160, "width": 240, "height": 28},
                        automation_id="nameField",
                    ),
                    make_element(
                        "Edit",
                        "Password",
                        {"x": 100, "y": 200, "width": 240, "height": 28},
                        automation_id="passwordField",
                        is_password=True,
                    ),
                    make_element(
                        "Button",
                        "Pay now",
                        {"x": 100, "y": 250, "width": 120, "height": 30},
                        automation_id="payButton",
                    ),
                ],
                "elements_truncated": False,
            },
            {
                "window_id": "hwnd:202",
                "title": "Calculator",
                "app": "calc",
                "pid": 4343,
                "class_name": "CalcWindow",
                "bounds": {"x": 1200, "y": 0, "width": 400, "height": 600},
                "foreground": False,
                "minimized": False,
                "elements": [
                    make_element(
                        "Button",
                        "Clear",
                        {"x": 1220, "y": 20, "width": 60, "height": 30},
                        automation_id="clearButton",
                    ),
                    make_element(
                        "Edit",
                        "Display",
                        {"x": 1220, "y": 60, "width": 300, "height": 30},
                        automation_id="displayField",
                    ),
                ],
                "elements_truncated": False,
            },
            {
                "window_id": "hwnd:303",
                "title": "Confirm Save As",
                "app": "explorer",
                "pid": 4545,
                "class_name": "#32770",
                "bounds": {"x": 400, "y": 300, "width": 400, "height": 200},
                "foreground": False,
                "minimized": False,
                "elements": [
                    make_element(
                        "Button",
                        "OK",
                        {"x": 420, "y": 440, "width": 80, "height": 30},
                        automation_id="okButton",
                    ),
                    make_element(
                        "Button",
                        "Cancel",
                        {"x": 520, "y": 440, "width": 80, "height": 30},
                        automation_id="cancelDialogButton",
                    ),
                ],
                "elements_truncated": False,
            },
        ],
        "windows_truncated": False,
        "focused": {
            "role": "Edit",
            "name": "Name",
            "automation_id": "nameField",
            "bounds": {"x": 100, "y": 160, "width": 240, "height": 28},
            "is_password": False,
            "window_id": "hwnd:101",
        },
        "ocr": {
            "available": True,
            "lines": [
                {
                    "text": "Error: the file could not be found.",
                    "bounds": {"x": 420, "y": 320, "width": 300, "height": 18},
                },
                {
                    "text": "Welcome to the fixture desktop",
                    "bounds": {"x": 100, "y": 40, "width": 280, "height": 18},
                },
                {
                    "text": "Settings and preferences",
                    "bounds": {"x": 100, "y": 70, "width": 220, "height": 18},
                },
            ],
            "total_lines": 3,
            "truncated": False,
            "language": "en-US",
            "reason": "",
        },
    }


class FixtureDesktopBackend(DesktopBackend):
    """In-memory desktop state machine driven by explicit calls only."""

    name = "fixture"

    def __init__(
        self,
        state: Optional[dict[str, Any]] = None,
        *,
        unavailable_reason: str = "",
    ) -> None:
        self.state: dict[str, Any] = copy.deepcopy(state or default_state())
        self.actions: list[tuple[Any, ...]] = []
        self.observe_calls: list[dict[str, Any]] = []
        self.capture_calls: list[dict[str, Any]] = []
        self.typed: list[str] = []
        self.read_calls: list[dict[str, Any]] = []
        self.pointer: dict[str, int] = {"x": 10, "y": 10}
        self.failures: dict[str, str] = {}
        self.unavailable_reason = unavailable_reason
        # Verification readback hooks.
        self.values: dict[str, str] = {}
        self.focused_value = ""
        self.active_field: Optional[str] = None
        self.readable = True
        self.read_value_override: Optional[dict[str, Any]] = None
        # Behaviour overrides.
        self.move_result: Optional[dict[str, int]] = None
        self.activate_result: Optional[dict[str, Any]] = None
        self.activate_effect = True
        self.on_click: Optional[Callable[["FixtureDesktopBackend", int, int], None]] = None
        self.on_scroll: Optional[Callable[["FixtureDesktopBackend"], None]] = None
        self.on_type: Optional[Callable[["FixtureDesktopBackend", str], None]] = None
        self.on_shortcut: Optional[Callable[["FixtureDesktopBackend", str], Any]] = None
        self.on_open_app: Optional[Callable[["FixtureDesktopBackend", str], Any]] = None
        self.shortcuts: list[str] = []
        self.opened_apps: list[str] = []
        self.managed_windows: list[dict[str, Any]] = []
        self.opened_paths: list[str] = []
        self.revealed_paths: list[str] = []
        self._restore_bounds: dict[str, dict[str, int]] = {}
        self.window_manage_effect = True
        self._next_window_handle = 500
        self.captures = 0
        self.observations = 0

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _error(code: str, message: str) -> Exception:
        # Resolve the exception class at call time: a test that reloads
        # ``openjarvis.tools.desktop`` replaces the class object, and tools
        # recognise failures by ``isinstance(exc, DesktopBackendError)``.
        return desktop_module.DesktopBackendError(code, message)

    def _maybe_fail(self, kind: str) -> None:
        code = self.failures.get(kind)
        if code:
            raise self._error(code, f"fixture {kind} failure: {code}")

    def _find_window(self, window_id: str) -> Optional[dict[str, Any]]:
        for window in self.state.get("windows", []):
            if window.get("window_id") == window_id:
                return window
        return None

    def _desktop_digest(self) -> str:
        """Stable digest of fixture state used to fabricate PNG bytes."""

        blob = json.dumps(self.state, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def _make_png(self) -> bytes:
        return b"\x89PNG\r\n\x1a\n" + self._desktop_digest().encode("ascii")

    # -- DesktopBackend ----------------------------------------------------

    def capability(self) -> dict[str, Any]:
        if self.unavailable_reason:
            return {
                "backend": self.name,
                "platform": "fixture",
                "available": False,
                "simulated": True,
                "ocr_available": False,
                "reason": self.unavailable_reason,
            }
        return {
            "backend": self.name,
            "platform": "fixture",
            "available": True,
            "simulated": True,
            "ocr_available": True,
            "reason": "",
        }

    def observe(
        self,
        *,
        include_ocr: bool,
        max_width: int,
        max_height: int,
        timeout: float,
    ) -> dict[str, Any]:
        self.observations += 1
        self.observe_calls.append(
            {
                "include_ocr": bool(include_ocr),
                "max_width": max_width,
                "max_height": max_height,
                "timeout": timeout,
            }
        )
        self._maybe_fail("observe")
        data = copy.deepcopy(self.state)
        if include_ocr:
            ocr = data.get("ocr")
            data["ocr"] = (
                copy.deepcopy(ocr)
                if isinstance(ocr, dict)
                else {
                    "available": False,
                    "lines": [],
                    "total_lines": 0,
                    "truncated": False,
                    "reason": "fixture OCR disabled",
                }
            )
        else:
            data["ocr"] = {
                "available": False,
                "lines": [],
                "total_lines": 0,
                "truncated": False,
                "language": "",
                "reason": "not requested",
            }
        return data

    def capture(
        self,
        *,
        max_width: int,
        max_height: int,
        include_ocr: bool,
        timeout: float,
    ) -> dict[str, Any]:
        self.captures += 1
        self.capture_calls.append(
            {
                "max_width": max_width,
                "max_height": max_height,
                "include_ocr": bool(include_ocr),
                "timeout": timeout,
            }
        )
        self._maybe_fail("capture")
        displays = [
            rect
            for rect in self.state.get("displays", [])
            if isinstance(rect, dict) and rect.get("width", 0) > 0
        ]
        source_width = max((d["x"] + d["width"] for d in displays), default=0)
        source_height = max((d["y"] + d["height"] for d in displays), default=0)
        if source_width <= 0 or source_height <= 0:
            raise self._error(
                "tool_unavailable", "no display bounds were observed"
            )
        scale = min(
            1.0,
            min(max_width / source_width, max_height / source_height),
        )
        out_width = max(1, int(round(source_width * scale)))
        out_height = max(1, int(round(source_height * scale)))
        png = self._make_png()
        if include_ocr:
            ocr = copy.deepcopy(
                self.state.get("ocr")
                or {
                    "available": False,
                    "lines": [],
                    "total_lines": 0,
                    "truncated": False,
                    "reason": "fixture OCR disabled",
                }
            )
        else:
            ocr = {
                "available": False,
                "lines": [],
                "total_lines": 0,
                "truncated": False,
                "reason": "not requested",
            }
        return {
            "png": png,
            "width": out_width,
            "height": out_height,
            "source_width": source_width,
            "source_height": source_height,
            "scaled": (out_width, out_height) != (source_width, source_height),
            "sha256": hashlib.sha256(png).hexdigest(),
            "byte_length": len(png),
            "virtual_x": 0,
            "virtual_y": 0,
            "displays": copy.deepcopy(displays),
            "ocr": ocr,
            "simulated": True,
        }

    def move(self, x: int, y: int, *, timeout: float) -> dict[str, Any]:
        self.actions.append(("move", x, y))
        self._maybe_fail("move")
        if self.move_result is not None:
            return dict(self.move_result)
        self.pointer = {"x": x, "y": y}
        return dict(self.pointer)

    def click(
        self,
        x: int,
        y: int,
        *,
        button: str,
        count: int,
        timeout: float,
    ) -> dict[str, Any]:
        self.actions.append(("click", x, y, button, count))
        self.pointer = {"x": x, "y": y}
        self._maybe_fail("click")
        if self.on_click is not None:
            self.on_click(self, x, y)
        return {"x": x, "y": y}

    def scroll(
        self,
        *,
        x: Optional[int],
        y: Optional[int],
        direction: str,
        notches: int,
        timeout: float,
    ) -> dict[str, Any]:
        self.actions.append(("scroll", x, y, direction, notches))
        self._maybe_fail("scroll")
        if x is not None and y is not None:
            self.pointer = {"x": x, "y": y}
        if self.on_scroll is not None:
            self.on_scroll(self)
        return {
            "x": self.pointer["x"],
            "y": self.pointer["y"],
            "delta": notches if direction in ("up", "right") else -notches,
        }

    def type_text(self, text: str, *, timeout: float) -> dict[str, Any]:
        self.actions.append(("type", len(text)))
        self._maybe_fail("type")
        self.typed.append(text)
        if self.active_field == "focused":
            self.focused_value = text
        elif self.active_field:
            self.values[self.active_field] = text
        if self.on_type is not None:
            self.on_type(self, text)
        return {"characters": len(text)}

    def activate_window(self, window_id: str, *, timeout: float) -> dict[str, Any]:
        self.actions.append(("activate", window_id))
        self._maybe_fail("activate")
        if not str(window_id).startswith("hwnd:"):
            raise self._error(
                "tool_error",
                "this window has no native window handle and cannot be activated",
            )
        if self.activate_result is not None:
            return dict(self.activate_result)
        if not self.activate_effect:
            return {"window_id": window_id, "activated": False, "foreground": 0}
        target = self._find_window(window_id)
        for window in self.state.get("windows", []):
            window["foreground"] = window is target
        return {
            "window_id": window_id,
            "activated": target is not None,
            "foreground": int(window_id[5:]) if target is not None else 0,
        }

    def keyboard_shortcut(self, shortcut: str, *, timeout: float) -> dict[str, Any]:
        self.actions.append(("shortcut", shortcut))
        self._maybe_fail("shortcut")
        if not str(shortcut or "").strip():
            raise self._error("tool_error", "invalid keyboard shortcut")
        self.shortcuts.append(shortcut)
        if self.on_shortcut is not None:
            result = self.on_shortcut(self, shortcut)
            if isinstance(result, dict):
                return dict(result)
        return {"ok": True, "shortcut": shortcut}

    def _default_open_app_window(self, app_id: str) -> dict[str, Any]:
        titles = {
            "notepad": "Untitled - Notepad",
            "calc": "Calculator",
            "mspaint": "Untitled - Paint",
            "explorer": "File Explorer",
            "charmap": "Character Map",
            "write": "Document - WordPad",
        }
        apps = {
            "notepad": "notepad",
            "calc": "calc",
            "mspaint": "mspaint",
            "explorer": "explorer",
            "charmap": "charmap",
            "write": "write",
        }
        if app_id == "notepad":
            elements = [
                make_element(
                    "MenuItem",
                    "File",
                    {"x": 320, "y": 130, "width": 48, "height": 24},
                    automation_id="fileMenu",
                ),
                make_element(
                    "Document",
                    "Text editor",
                    {"x": 340, "y": 180, "width": 620, "height": 380},
                    automation_id="textEditor",
                ),
            ]
        elif app_id == "calc":
            elements = [
                make_element(
                    "Edit",
                    "Display",
                    {"x": 340, "y": 180, "width": 300, "height": 32},
                    automation_id="displayField",
                ),
                make_element(
                    "Button",
                    "Clear",
                    {"x": 340, "y": 230, "width": 70, "height": 30},
                    automation_id="clearButton",
                ),
            ]
        else:
            elements = [
                make_element(
                    "Edit",
                    "Input",
                    {"x": 340, "y": 180, "width": 300, "height": 28},
                    automation_id="inputField",
                )
            ]
        self._next_window_handle += 1
        window_id = f"hwnd:{self._next_window_handle}"
        window = {
            "window_id": window_id,
            "title": titles.get(app_id, app_id.title()),
            "app": apps.get(app_id, app_id),
            "pid": 5000 + self._next_window_handle,
            "class_name": f"{app_id.title()}Window",
            "bounds": {"x": 300, "y": 120, "width": 700, "height": 500},
            "foreground": True,
            "minimized": False,
            "elements": elements,
            "elements_truncated": False,
        }
        for existing in self.state.get("windows", []):
            existing["foreground"] = False
        self.state.setdefault("windows", []).append(window)
        return window

    def open_app(self, app_id: str, *, timeout: float) -> dict[str, Any]:
        self.actions.append(("open_app", app_id))
        self._maybe_fail("open_app")
        canonical = str(app_id or "").strip().lower()
        if canonical not in {
            "notepad",
            "calc",
            "mspaint",
            "explorer",
            "charmap",
            "write",
        }:
            raise self._error(
                "permission_denied",
                f"fixture app {canonical[:40]!r} is not allowlisted",
            )
        self.opened_apps.append(canonical)
        if self.on_open_app is not None:
            result = self.on_open_app(self, canonical)
            if isinstance(result, dict):
                return dict(result)
        window = self._default_open_app_window(canonical)
        return {
            "launched": True,
            "app_id": canonical,
            "window_id": window["window_id"],
            "pid": window["pid"],
        }

    def manage_window(
        self,
        window_id: str,
        action: str,
        *,
        x: Optional[int] = None,
        y: Optional[int] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
        timeout: float,
    ) -> dict[str, Any]:
        self.actions.append(
            ("manage_window", window_id, action, x, y, width, height)
        )
        self._maybe_fail("manage_window")
        if not str(window_id).startswith("hwnd:"):
            raise self._error(
                "tool_error",
                "this window has no native window handle and cannot be managed",
            )
        canonical = str(action or "").strip().lower()
        if canonical not in {"move", "resize", "minimize", "maximize", "restore"}:
            raise self._error(
                "tool_error",
                "window action must be move, resize, minimize, maximize or restore",
            )
        if canonical == "move" and (x is None or y is None):
            raise self._error("tool_error", "move requires x and y")
        if canonical == "resize" and (width is None or height is None):
            raise self._error("tool_error", "resize requires width and height")
        target = self._find_window(window_id)
        if target is None:
            raise self._error("tool_error", "window handle was not found")
        if self.window_manage_effect:
            bounds = dict(target.get("bounds") or {"x": 0, "y": 0, "width": 0, "height": 0})
            if canonical in {"minimize", "maximize"} and not target.get("minimized"):
                self._restore_bounds[window_id] = dict(bounds)
            if canonical == "minimize":
                target["minimized"] = True
            elif canonical == "maximize":
                displays = self.state.get("displays") or []
                display = displays[0] if displays else {"x": 0, "y": 0, "width": 1920, "height": 1080}
                target["minimized"] = False
                target["bounds"] = {
                    "x": int(display.get("x", 0)),
                    "y": int(display.get("y", 0)),
                    "width": int(display.get("width", 1920)),
                    "height": int(display.get("height", 1080)),
                }
            elif canonical == "restore":
                target["minimized"] = False
                restored = self._restore_bounds.pop(window_id, None)
                if restored:
                    target["bounds"] = restored
                else:
                    target["bounds"] = {"x": 300, "y": 120, "width": 700, "height": 500}
            elif canonical == "move":
                target["minimized"] = False
                target["bounds"] = {
                    **bounds,
                    "x": int(x),
                    "y": int(y),
                }
            elif canonical == "resize":
                target["minimized"] = False
                target["bounds"] = {
                    **bounds,
                    "width": int(width),
                    "height": int(height),
                }
        record = {
            "window_id": window_id,
            "action": canonical,
            "bounds": dict(target.get("bounds") or {}),
            "minimized": bool(target.get("minimized")),
            "maximized": canonical == "maximize" and bool(self.window_manage_effect),
        }
        self.managed_windows.append(dict(record))
        return record

    def open_path(self, path: str, *, timeout: float) -> dict[str, Any]:
        self.actions.append(("open_path", path))
        self._maybe_fail("open_path")
        target = Path(str(path or ""))
        if not target.exists():
            raise self._error("tool_error", "path does not exist")
        kind = "directory" if target.is_dir() else "file"
        self.opened_paths.append(str(target))
        self._mark_path_activity(f"Fixture opened {kind}")
        return {"opened": True, "kind": kind, "path": str(target)}

    def reveal_path(self, path: str, *, timeout: float) -> dict[str, Any]:
        self.actions.append(("reveal_path", path))
        self._maybe_fail("reveal_path")
        target = Path(str(path or ""))
        if not target.exists():
            raise self._error("tool_error", "path does not exist")
        kind = "directory" if target.is_dir() else "file"
        self.revealed_paths.append(str(target))
        self._mark_path_activity(f"Fixture revealed {kind}")
        return {"revealed": True, "kind": kind, "path": str(target)}

    def _mark_path_activity(self, title: str) -> None:
        windows = self.state.get("windows") or []
        if windows:
            windows[0]["title"] = title
            return
        self.state["windows"] = [
            {
                "window_id": f"hwnd:{self._next_window_handle}",
                "title": title,
                "app": "explorer",
                "pid": 4242,
                "class_name": "CabinetWClass",
                "bounds": {"x": 100, "y": 100, "width": 800, "height": 600},
                "foreground": True,
                "minimized": False,
                "elements": [],
                "elements_truncated": False,
            }
        ]

    def cursor_position(self, *, timeout: float) -> dict[str, Any]:
        self._maybe_fail("cursor")
        return dict(self.pointer)

    def read_value(
        self,
        *,
        window_id: str = "",
        element_id: str = "",
        descriptor: Any = None,
        focused: bool = False,
        timeout: float,
    ) -> dict[str, Any]:
        self.read_calls.append(
            {
                "window_id": window_id,
                "element_id": element_id,
                "descriptor": copy.deepcopy(descriptor)
                if isinstance(descriptor, dict)
                else descriptor,
                "focused": bool(focused),
            }
        )
        self._maybe_fail("read")
        if self.read_value_override is not None:
            return dict(self.read_value_override)
        if not self.readable:
            return {"available": False, "reason": "no value pattern"}
        if focused:
            return {"available": True, "value": self.focused_value}
        info = descriptor if isinstance(descriptor, dict) else {}
        if window_id and self._find_window(window_id) is None:
            return {"available": False, "reason": "window not found"}
        name = str(info.get("name") or "")
        aid = str(info.get("automation_id") or "")
        if name in self.values:
            return {"available": True, "value": self.values[name]}
        if aid and aid in self.values:
            return {"available": True, "value": self.values[aid]}
        return {"available": True, "value": ""}


def install(
    monkeypatch: Any,
    backend: Optional[FixtureDesktopBackend] = None,
) -> FixtureDesktopBackend:
    """Install *backend* as the active desktop backend for one test."""
    fixture = backend if backend is not None else FixtureDesktopBackend()
    monkeypatch.setattr(desktop_module, "_ACTIVE_BACKEND", fixture)
    return fixture
