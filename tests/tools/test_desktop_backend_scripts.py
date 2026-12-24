"""Regression tests for desktop backend script/error handling hardening.

Found during real-hardware validation on Windows:

* ``_PS_READ_VALUE`` cast the native window handle to Int64, but UIA's
  ``NativeWindowHandleProperty`` requires Int32, so window-scoped value reads
  crashed inside PowerShell.
* Non-interactive Windows PowerShell serializes errors as CLIXML on stderr;
  ``_extract_ps_error`` returned a bare ``#`` instead of the actual error.
"""

from __future__ import annotations

import importlib
import os
import subprocess

import pytest

from openjarvis.tools.desktop import (
    _NATIVE_INPUT_CSHARP,
    _PS_CAPTURE,
    _PS_MANAGE_WINDOW,
    _PS_OBSERVE,
    _PS_PROLOGUE,
    _PS_READ_VALUE,
    _extract_ps_error,
)


def test_extract_ps_error_decodes_clixml_error_fragments():
    raw = (
        "#< CLIXML\r\n"
        '<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">'
        '<S S="Error">New-Object : Exception calling ".ctor" with "2" argument(s): '
        "&quot;must be Int32&quot;_x000D__x000A_</S>"
        '<S S="Error">At line:23 char:13_x000D__x000A_</S>'
        "</Objs>"
    )
    message = _extract_ps_error(raw)
    assert "New-Object" in message
    assert '"must be Int32"' in message
    assert not message.startswith("#")


def test_extract_ps_error_keeps_marker_messages():
    raw = "noise\nCAPTURE_FAILED: display gone\nmore"
    assert _extract_ps_error(raw) == "CAPTURE_FAILED: display gone"


def test_read_value_script_uses_int32_window_handle():
    assert "[int64]$wid.Substring(5)" not in _PS_READ_VALUE
    assert "[int32]::TryParse($wid.Substring(5), [ref]$handle)" in _PS_READ_VALUE
    assert "[int32]0" in _PS_READ_VALUE


def test_desktop_prologue_enables_per_monitor_dpi_awareness():
    # Without this, a DPI-unaware PowerShell process reports logical Win32
    # bounds while UIA reports physical bounds (e.g. 125% display scaling),
    # so verified move/resize and element clicks miss by the scale factor.
    assert "OpenJarvisDpi" in _PS_PROLOGUE
    assert "SetProcessDpiAwarenessContext(new IntPtr(-4))" in _PS_PROLOGUE
    assert "SetProcessDPIAware()" in _PS_PROLOGUE
    for script in (_PS_OBSERVE, _PS_CAPTURE, _PS_MANAGE_WINDOW):
        head = script[: script.index("Add-Type -AssemblyName")]
        assert "[OpenJarvisDpi]::Enable()" in head


def test_observe_script_keeps_minimized_windows_observable():
    # A minimized window has no usable UIA bounding rectangle. Dropping it
    # made minimize verification report UNVERIFIED and left the window
    # impossible to restore through a later manage_window step.
    script = _PS_OBSERVE
    assert "IsIconic" in script
    minimized_detect = script.index("$minimized = $false")
    bounds_guard = script.index("if ($b -eq $null -and -not $minimized)")
    assert minimized_detect < bounds_guard
    assert "if ($b -eq $null) { continue }" not in script
    assert "if (-not $minimized) {" in script


def test_native_activation_handles_windows_foreground_lock():
    # A background PowerShell process calling only SetForegroundWindow is
    # rejected by Windows' foreground-lock rules. Activation must attach to
    # the foreground/target input threads and hold Alt as an interactive
    # fallback, then verify the real foreground handle before reporting success.
    code = _NATIVE_INPUT_CSHARP
    assert "AttachThreadInput" in code
    assert "GetWindowThreadProcessId" in code
    assert "keybd_event" in code
    assert "SwitchToThisWindow" in code
    activate = code[code.index("public static bool Activate(long handle)") :]
    assert "FocusWithAttach(h)" in activate
    assert "keybd_event(0x12, 0, 0, UIntPtr.Zero)" in activate
    assert "GetForegroundWindow() == h" in activate


def test_observe_script_maps_winui_pane_controls_to_real_roles():
    # Windows 11 Notepad's Save As sheet exposes its filename edit, Save and
    # Cancel buttons and encoding dropdown as UIA Pane with class Edit, Button
    # or ComboBox. Without these they are invisible to observation/grounding.
    script = _PS_OBSERVE
    assert "ControlType]::Pane" in script
    assert "ClassNameProperty" in script
    assert "$paneClasses = @('Edit','Button','ComboBox')" in script
    assert "$paneClasses -contains $ecls" in script
    assert "$paneClasses -contains $fcls" in script
    assert "$focused = @{ role = $frole;" in script
    # read_value must also find the same controls when the descriptor carries
    # the normalized role instead of the raw Pane control type.
    assert (
        "if (-not ($role -eq 'Pane' -and $cls -eq $wantRole)) { continue }"
        in _PS_READ_VALUE
    )


def test_native_type_text_paces_unicode_key_events():
    # Windows 11 Notepad drops/mangles characters when Unicode key events are
    # injected in a tight loop with no delay; a small per-character pause keeps
    # real text entry reliable without changing what is typed.
    code = _NATIVE_INPUT_CSHARP
    type_method = code[code.index("public static uint TypeText(string text)") :]
    assert "System.Threading.Thread.Sleep(40);" in type_method
    assert "inputs[1].u.ki.dwFlags = 0x0004 | 0x0002;" in type_method


def test_backend_open_and_reveal_path_do_not_hit_name_error(tmp_path, monkeypatch):
    # Regression: open_path/reveal_path used Path(...) without importing it,
    # so every real open_file/reveal_path primitive failed with NameError even
    # though the file was actually opened by the OS.
    # Resolve the module at call time: other tests reload
    # openjarvis.tools.desktop, which replaces its classes in the module dict.
    desktop_module = importlib.import_module("openjarvis.tools.desktop")
    backend = desktop_module.WindowsDesktopBackend()
    note = tmp_path / "note.txt"
    note.write_text("hello", encoding="utf-8")
    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)

    result = backend.open_path(str(note), timeout=5.0)
    assert result["opened"] is True
    assert result["kind"] == "file"
    assert opened == [str(note)]

    spawned: list[list[str]] = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda args, **kwargs: spawned.append(list(args))
    )
    revealed = backend.reveal_path(str(note), timeout=5.0)
    assert revealed["revealed"] is True
    assert spawned and spawned[0][0].lower().startswith("explorer")

    evil = tmp_path / "evil.exe"
    evil.write_bytes(b"MZ")
    with pytest.raises(desktop_module.DesktopBackendError) as excinfo:
        backend.open_path(str(evil), timeout=5.0)
    assert excinfo.value.code == "permission_denied"
