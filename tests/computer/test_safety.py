"""Mission 15 safety classification tests (levels 0..3)."""

from __future__ import annotations

import pytest

from openjarvis.computer.models import SafetyLevel
from openjarvis.computer.safety import (
    ALLOWED_APPS,
    classify_step,
    normalize_open_app,
    normalize_shortcut,
)


@pytest.mark.parametrize(
    "kind,target,params",
    [
        ("observe", None, {}),
        ("windows", None, {}),
        ("inspect", "Calculator", {}),
        ("wait_for_change", None, {"seconds": 1}),
    ],
)
def test_observation_actions_are_level_zero(kind, target, params):
    decision = classify_step(kind, target, params)
    assert decision.level == int(SafetyLevel.OBSERVE)
    assert not decision.requires_approval
    assert not decision.blocked
    assert decision.to_dict()["level_name"] == "observation"


@pytest.mark.parametrize(
    "kind,target,params",
    [
        ("focus_app", "Calculator", {}),
        ("click", "Cancel", {"count": 1}),
        ("click", "File", {"count": 1}),
        ("click", "New", {"count": 1}),
        ("click", "100,200", {"x": 100, "y": 200}),
        ("double_click", "Cancel", {"count": 2}),
        ("scroll", None, {"direction": "up", "notches": 3}),
        ("type_text", "Name", {"text": "hello world"}),
        ("keyboard_shortcut", "ctrl+c", {}),
        ("keyboard_shortcut", "f5", {}),
        ("navigate_menu", ["File", "New"], {"items": ["File", "New"]}),
        ("open_app", "notepad", {}),
        ("open_app", "Notepad", {}),
        ("open_app", "notepad.exe", {}),
        ("open_app", "calculator", {}),
    ],
)
def test_ordinary_actions_are_low_risk(kind, target, params):
    decision = classify_step(kind, target, params)
    assert decision.level == int(SafetyLevel.LOW_RISK)
    assert not decision.requires_approval
    assert not decision.blocked


@pytest.mark.parametrize(
    "kind,target,params",
    [
        ("click", "Save", {}),
        ("click", "Submit", {}),
        ("click", "Send", {}),
        ("click", "Confirm", {}),
        ("click", "OK", {}),
        ("click", "Apply", {}),
        ("click", "Close", {}),
        ("double_click", "Save", {}),
        ("navigate_menu", ["File", "Save"], {"items": ["File", "Save"]}),
        ("keyboard_shortcut", "ctrl+s", {}),
        ("keyboard_shortcut", "ctrl+w", {}),
        ("keyboard_shortcut", "ctrl+q", {}),
        ("keyboard_shortcut", "ctrl+p", {}),
        ("keyboard_shortcut", "alt+f4", {}),
        ("keyboard_shortcut", "enter", {}),
    ],
)
def test_consequential_actions_require_approval(kind, target, params):
    decision = classify_step(kind, target, params)
    assert decision.level == int(SafetyLevel.CONFIRMATION_REQUIRED)
    assert decision.requires_approval
    assert not decision.blocked
    assert decision.to_dict()["level_name"] == "confirmation_required"


@pytest.mark.parametrize(
    "kind,target,params",
    [
        ("click", "Pay now", {}),
        ("click", "Delete", {}),
        ("click", "Reveal password", {}),
        ("click", "Change password", {}),
        ("click", "Run as administrator", {}),
        ("click", "Format", {}),
        ("navigate_menu", ["File", "Delete"], {"items": ["File", "Delete"]}),
        ("focus_app", "Windows Security", {}),
        ("type_text", "Password", {"text": "ordinary"}),
        ("type_text", "Name", {"text": "password=hunter2"}),
        ("keyboard_shortcut", "win+r", {}),
        ("keyboard_shortcut", "ctrl+alt+delete", {}),
        ("keyboard_shortcut", "ctrl+shift+escape", {}),
        ("keyboard_shortcut", "delete", {}),
        ("keyboard_shortcut", "printscreen", {}),
        ("open_app", "cmd", {}),
        ("open_app", "powershell", {}),
        ("open_app", "regedit", {}),
        ("open_app", "wscript", {}),
        ("open_app", "mshta", {}),
        ("open_app", r"C:\Windows\System32\cmd.exe", {}),
        ("open_app", "spotify", {}),
        ("open_app", "%TEMP%\\notepad.exe", {}),
        ("delete_file", None, {}),
        ("unknown_primitive", None, {}),
    ],
)
def test_dangerous_actions_are_blocked(kind, target, params):
    decision = classify_step(kind, target, params)
    assert decision.level == int(SafetyLevel.BLOCKED)
    assert decision.blocked
    assert not decision.requires_approval
    assert decision.refusal


def test_allowed_apps_are_the_harmless_allowlist():
    assert set(ALLOWED_APPS) == {
        "notepad",
        "calc",
        "mspaint",
        "explorer",
        "charmap",
        "write",
    }
    for app_id, entry in ALLOWED_APPS.items():
        normalized = normalize_open_app(app_id)
        assert normalized is not None
        assert normalized["app_id"] == app_id
        assert normalized["executable"] == entry["executable"]
        assert normalized["arguments"] == []


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "cmd",
        "cmd.exe",
        "powershell",
        "regedit",
        "notepad.exe /c calc",
        "notepad;calc",
        "notepad && calc",
        r"C:\Windows\System32\notepad.exe",
        "spotify",
    ],
)
def test_normalize_open_app_rejects_non_allowlisted_and_shell_forms(raw):
    assert normalize_open_app(raw) is None


def test_normalize_shortcut_canonicalizes_and_orders_modifiers():
    assert normalize_shortcut("ctrl+c")["shortcut"] == "ctrl+c"
    assert normalize_shortcut("Shift + Ctrl + S")["shortcut"] == "ctrl+shift+s"
    assert normalize_shortcut("ctrl s")["shortcut"] == "ctrl+s"
    assert normalize_shortcut("esc")["shortcut"] == "escape"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "win+r",
        "meta+l",
        "cmd+space",
        "delete",
        "insert",
        "printscreen",
        "ctrl+alt+delete",
        "ctrl+shift+escape",
        "ctrl+shift+f13",
        "hyper+a",
    ],
)
def test_normalize_shortcut_rejects_forbidden_keys_and_modifiers(raw):
    parsed = normalize_shortcut(raw)
    assert parsed["ok"] is False
    assert parsed["reason"]
