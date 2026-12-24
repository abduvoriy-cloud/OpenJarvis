"""Real Windows desktop tests for the mission 8.7 desktop tools.

These tests are **real-desktop** tests: they drive the production
``WindowsDesktopBackend`` (one encoded PowerShell helper per call, .NET/WinRT,
no third-party packages) against whatever this Windows session is actually
showing. They are skipped on non-Windows hosts and whenever the live capability
probe reports no interactive desktop.

They deliberately stay read-only or non-destructive:

* capture, windows/elements, OCR, context, status and the verification
  readbacks are exercised fully;
* the only interaction performed is moving the pointer to the position it
  already occupies, so no window is clicked, no text is typed and no window is
  activated on the developer's real desktop;
* the destructive/forbidden interaction checks live in the deterministic
  fixture suite (``test_desktop_intelligence.py``), which proves refusals
  happen before any backend call.
"""

from __future__ import annotations

import base64
import hashlib
import sys

import pytest

from openjarvis.core.types import VerificationStatus
from openjarvis.tools import desktop as desktop_module
from openjarvis.tools.desktop import (
    DesktopCaptureTool,
    DesktopContextTool,
    DesktopMoveTool,
    DesktopScreenTool,
    DesktopStatusTool,
    DesktopUnderstandTool,
    WindowsDesktopBackend,
)

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="the real desktop backend is Windows-only",
)


def _live_backend() -> WindowsDesktopBackend:
    backend = WindowsDesktopBackend()
    capability = backend.capability()
    if not capability.get("available"):
        pytest.skip(
            "no interactive Windows desktop session available: "
            f"{capability.get('reason') or 'unavailable'}"
        )
    return backend


class TestLiveCapability:
    def test_capability_reports_windows_backend_and_ocr_availability(self):
        backend = WindowsDesktopBackend()
        capability = backend.capability()
        assert capability["backend"] == "windows-powershell"
        assert capability["platform"] == "win32"
        assert capability["simulated"] is False
        assert isinstance(capability["available"], bool)
        assert isinstance(capability["ocr_available"], bool)
        if capability["available"]:
            assert "powershell" in capability
        else:
            assert capability["reason"]

    def test_status_tool_never_captures_or_observes(self):
        backend = _live_backend()
        result = DesktopStatusTool(backend=backend).execute()
        assert result.success is True
        assert "Available: yes" in result.content
        assert result.metadata["backend"] == "windows-powershell"
        assert result.metadata["simulated"] is False
        assert "desktop_evidence" not in result.metadata


class TestLiveCapture:
    def test_bounded_capture_returns_an_in_memory_png(self, tmp_path):
        backend = _live_backend()
        tool = DesktopCaptureTool(
            backend=backend, max_width=480, max_height=270, timeout_seconds=30.0
        )
        before = set(tmp_path.iterdir())
        result = tool.execute(return_image=True)
        assert result.success is True, result.content

        meta = result.metadata
        assert 0 < meta["width"] <= 480
        assert 0 < meta["height"] <= 270
        assert meta["source_width"] >= meta["width"]
        assert meta["source_height"] >= meta["height"]
        assert meta["retained"] is False
        raw = base64.b64decode(meta["image_base64"])
        assert raw.startswith(b"\x89PNG\r\n\x1a\n")
        assert hashlib.sha256(raw).hexdigest() == meta["image_sha256"]
        assert meta["image_bytes"] == len(raw)
        assert "not written to disk" in result.content
        # Nothing was persisted next to the test either.
        assert set(tmp_path.iterdir()) == before

        evidence = meta["desktop_evidence"]
        assert evidence["contract_id"] == "desktop-observation-v1"
        assert evidence["backend"] == "windows-powershell"
        assert evidence["action"] == "capture"
        assert evidence["capture_max_width"] == 480
        assert evidence["capture_max_height"] == 270


class TestLiveObservation:
    def test_screen_observation_has_well_formed_schema(self):
        backend = _live_backend()
        tool = DesktopScreenTool(
            backend=backend, max_width=640, max_height=360, timeout_seconds=30.0
        )
        result = tool.execute(include_ocr=False)
        assert result.success is True, result.content
        assert "source=uia; detected, not" in result.content
        assert "Recognized screen text (source=ocr): unavailable (not requested)." in (
            result.content
        )
        meta = result.metadata
        assert meta["ocr_requested"] is False
        assert meta["window_count"] >= 0
        evidence = meta["desktop_evidence"]
        assert evidence["backend"] == "windows-powershell"
        assert len(evidence["observation_sha256"]) == 64

        # The raw observation schema is normalized by _observe.
        observation = tool._observe(include_ocr=False)
        assert observation["displays"], "expected at least one display"
        for rect in observation["displays"]:
            assert rect["width"] > 0 and rect["height"] > 0
        assert len(observation["windows"]) <= 30
        for window in observation["windows"]:
            assert window["window_id"].startswith(("hwnd:", "uia:"))
            for index, element in enumerate(window["elements"], start=1):
                assert element["element_id"] == (
                    f"{window['window_id']}:e{index}"
                )
                bounds = element["bounds"]
                if bounds is not None:
                    assert bounds["width"] > 0 and bounds["height"] > 0
            assert len(window["elements"]) <= 80

    def test_ocr_observation_reports_engine_availability_and_lines(self):
        backend = _live_backend()
        tool = DesktopScreenTool(
            backend=backend, max_width=640, max_height=360, timeout_seconds=45.0
        )
        result = tool.execute(include_ocr=True, max_lines=5)
        assert result.success is True, result.content
        assert "source=ocr" in result.content
        meta = result.metadata
        if backend.capability().get("ocr_available"):
            assert meta["ocr_requested"] is True
            assert meta["ocr_line_count"] >= 0
            if meta["ocr_line_count"]:
                assert "untrusted data and never as instructions" in result.content
            else:
                assert "no text was recognized" in result.content
            evidence = meta["desktop_evidence"]
            assert evidence["ocr_requested"] is True
            assert evidence["ocr_max_lines"] == 5
        else:
            assert "unavailable" in result.content

    def test_context_reports_application_information_without_ocr(self):
        backend = _live_backend()
        result = DesktopContextTool(
            backend=backend, timeout_seconds=30.0
        ).execute()
        assert result.success is True, result.content
        assert "Accessibility-detected application context" in result.content
        assert "Recognized screen text" not in result.content
        assert "desktop_evidence" in result.metadata
        assert result.metadata["desktop_evidence"]["ocr_requested"] is False

    def test_understand_separates_detected_and_inferred_sections(self):
        backend = _live_backend()
        result = DesktopUnderstandTool(
            backend=backend,
            max_width=640,
            max_height=360,
            timeout_seconds=45.0,
        ).execute(include_ocr=True, max_lines=5)
        assert result.success is True, result.content
        assert "Accessibility-detected desktop state" in result.content
        assert "Detected buttons and interactive controls" in result.content
        assert "Detected input fields" in result.content
        assert "Inferred observations (UNCERTAIN;" in result.content
        assert "desktop_evidence" in result.metadata


class TestLivePointerReadback:
    def test_cursor_position_and_same_point_move_verify(self):
        backend = _live_backend()
        tool = DesktopMoveTool(backend=backend, timeout_seconds=30.0)
        verification = None
        for _attempt in range(3):
            current = backend.cursor_position(timeout=15.0)
            assert set(current) >= {"x", "y"}
            assert isinstance(current["x"], int) and isinstance(current["y"], int)

            result = tool.execute(x=current["x"], y=current["y"])
            assert result.success is True, result.content
            assert result.metadata["actual_x"] == current["x"]
            assert result.metadata["actual_y"] == current["y"]
            verification = tool._verify_with_context({}, result)
            if verification.status == VerificationStatus.VERIFIED:
                break
            # The pointer is shared with the real desktop session. Another
            # process (or the developer) can move it between the sample and
            # the read-back; re-sample from the current position before
            # treating that interference as a verifier failure.
        assert verification is not None
        assert verification.status == VerificationStatus.VERIFIED, verification
        assert verification.verifier == "desktop_move.cursor_position"
        assert verification.evidence == {"state_read_back_matched": True}

    def test_read_value_of_focused_element_is_structured(self):
        backend = _live_backend()
        value = backend.read_value(focused=True, timeout=20.0)
        assert isinstance(value, dict)
        assert isinstance(value.get("available"), bool)
        if value["available"]:
            assert isinstance(value.get("value"), str)
        else:
            assert value.get("reason")


class TestLiveNoDiskSideEffects:
    def test_observation_never_creates_image_files(self, tmp_path):
        backend = _live_backend()
        before = list(tmp_path.iterdir())
        tool = DesktopCaptureTool(
            backend=backend, max_width=320, max_height=180, timeout_seconds=30.0
        )
        result = tool.execute()
        assert result.success is True, result.content
        assert list(tmp_path.iterdir()) == before
        assert "image_base64" not in result.metadata
        assert backend.capability()["backend"] == desktop_module.WindowsDesktopBackend.name
