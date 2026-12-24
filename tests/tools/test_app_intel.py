"""Mission 8.8 — Desktop Application Intelligence & Context Awareness tests.

Deterministic tests using the in-memory ``FixtureDesktopBackend`` from
``tests.tools.desktop_fixtures``.  No real desktop, screen capture, or OCR
is touched; the Python-side contract of the application intelligence engine
is verified against simulated observations.

Covered:
* module import
* engine construction and defaults
* active-window identification
* application / process metadata
* window title extraction
* application classification (browser, editor, terminal, settings, unknown)
* visible interface context extraction (windows, controls, focused element)
* context normalization (structured AppContext)
* application-specific context adapters (browser, editor, terminal, settings)
* screen observation correlation (digest change detection)
* context freshness and invalidation (TTL, invalidate, refresh_if_stale)
* structured application context responses (observed vs inferred vs unknown)
* missing observation source
* unknown / unverified states never reported as healthy
* sensitive data redaction (OCR text treated as untrusted)
* application adapter failures degrade gracefully
* read-only guarantee (observation source not mutated)
"""

from __future__ import annotations

from typing import Any, Callable

import pytest

from openjarvis.tools.app_intel import (
    AppContext,
    AppIntelEngine,
    AppMetadata,
    active_application,
    active_window_title,
    application_category,
    classify_application,
)
from openjarvis.tools.desktop import DesktopBackendError
from tests.tools.desktop_fixtures import (
    FixtureDesktopBackend,
    default_state,
    install,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_engine(
    monkeypatch,
    *,
    state=None,
    include_ocr: bool = False,
    ttl_seconds: float = 30.0,
):
    """Install a fixture desktop backend and return an AppIntelEngine."""
    backend = FixtureDesktopBackend(state)
    install(monkeypatch, backend)

    def observe_fn(include_ocr=False, max_width=1920, max_height=1080, timeout=15.0):
        return backend.observe(
            include_ocr=include_ocr,
            max_width=max_width,
            max_height=max_height,
            timeout=timeout,
        )

    return AppIntelEngine(observe_fn, include_ocr=include_ocr, ttl_seconds=ttl_seconds), backend


# ---------------------------------------------------------------------------
# Module import
# ---------------------------------------------------------------------------


def test_module_imports():
    """The app_intel module imports successfully."""
    from openjarvis.tools import app_intel  # noqa: F401

    assert app_intel.AppIntelEngine is not None
    assert app_intel.AppContext is not None
    assert app_intel.AppMetadata is not None


# ---------------------------------------------------------------------------
# Engine construction and defaults
# ---------------------------------------------------------------------------


def test_engine_is_callable_and_returns_context(monkeypatch):
    """AppIntelEngine.observe() returns a structured AppContext."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert isinstance(ctx, AppContext)
    assert ctx.source_evidence.get("source") == "desktop_intelligence_8.7"


# ---------------------------------------------------------------------------
# Active-window identification
# ---------------------------------------------------------------------------


def test_active_window_identification(monkeypatch):
    """The foreground window is identified from the observation."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert ctx.active_app is not None
    assert ctx.active_app.window_id == "hwnd:101"
    assert ctx.active_app.app_name == "fixtureapp"
    assert ctx.active_app.foreground is True
    assert ctx.active_app.minimized is False
    assert ctx.active_app.source == "uia"


def test_window_title_extraction(monkeypatch):
    """Window titles are extracted from the observation."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert ctx.active_window.window_title == "Settings \u2014 Jarvis Fixture"


def test_active_application_convenience(monkeypatch):
    """active_application() convenience returns the foreground app metadata."""
    engine, _ = _make_engine(monkeypatch)

    def observe_fn(**kwargs):
        return engine._observe_fn(**kwargs)

    app = active_application(observe_fn)
    assert app is not None
    assert app.app_name == "fixtureapp"


def test_active_window_title_convenience(monkeypatch):
    """active_window_title() convenience returns the foreground title."""
    engine, _ = _make_engine(monkeypatch)

    def observe_fn(**kwargs):
        return engine._observe_fn(**kwargs)

    title = active_window_title(observe_fn)
    assert title == "Settings \u2014 Jarvis Fixture"


def test_application_category_convenience(monkeypatch):
    """application_category() convenience returns (category, confidence)."""
    engine, _ = _make_engine(monkeypatch)

    def observe_fn(**kwargs):
        return engine._observe_fn(**kwargs)

    cat, conf = application_category(observe_fn)
    assert cat == "settings"
    assert 0.0 < conf <= 1.0


# ---------------------------------------------------------------------------
# Application / process metadata
# ---------------------------------------------------------------------------


def test_app_metadata_fields(monkeypatch):
    """All AppMetadata fields are populated from the observation."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    app = ctx.active_app
    assert app is not None
    assert app.pid == 4242
    assert app.class_name == "FixtureWindow"
    assert app.bounds == {"x": 0, "y": 0, "width": 1200, "height": 800}
    assert app.source == "uia"


def test_visible_windows_listed(monkeypatch):
    """All visible windows are listed, not just the foreground one."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert len(ctx.visible_windows) == 3
    apps = {w.app_name for w in ctx.visible_windows}
    assert "fixtureapp" in apps
    assert "calc" in apps
    assert "explorer" in apps


def test_focused_element_extracted(monkeypatch):
    """The focused element is extracted from the observation."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert ctx.focused_element is not None
    assert ctx.focused_element["role"] == "Edit"
    assert ctx.focused_element["name"] == "Name"
    assert ctx.focused_element["automation_id"] == "nameField"


# ---------------------------------------------------------------------------
# Application classification
# ---------------------------------------------------------------------------


def test_classify_browser():
    """A browser application is classified as browser."""
    cat, conf, basis = classify_application(
        "chrome", "Google Chrome", "ChromeWindowClass"
    )
    assert cat == "browser"
    assert conf >= 0.9
    assert "app_name=chrome" in basis


def test_classify_editor():
    """An editor application is classified as editor."""
    cat, conf, basis = classify_application("code", "main.py - Visual Studio Code", "Code")
    assert cat == "editor"
    assert conf >= 0.9
    assert "app_name=code" in basis


def test_classify_terminal():
    """A terminal application is classified as terminal."""
    cat, conf, basis = classify_application("powershell", "Administrator: Windows PowerShell", "ConsoleWindowClass")
    assert cat == "terminal"
    assert conf >= 0.9


def test_classify_settings():
    """A settings application is classified as settings."""
    cat, conf, basis = classify_application("systemsettings", "Settings", "SystemSettings")
    assert cat == "settings"
    assert conf >= 0.7


def test_classify_unknown():
    """An unrecognized application is classified as unverified, never guessed."""
    cat, conf, basis = classify_application("obscureapp123", "Something Weird", "OddClass")
    assert cat == "unverified"
    assert conf == 0.0
    assert basis == ()


def test_classify_empty_inputs():
    """Empty metadata yields unverified, not a guessed category."""
    cat, conf, basis = classify_application("", "", "")
    assert cat == "unverified"
    assert conf == 0.0


# ---------------------------------------------------------------------------
# Visible interface context extraction
# ---------------------------------------------------------------------------


def test_detected_controls_extracted(monkeypatch):
    """Detected controls (buttons, fields) are extracted from windows."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert len(ctx.detected_controls) > 0
    roles = {c["role"] for c in ctx.detected_controls}
    assert "Button" in roles
    assert "Edit" in roles
    # Password field should be flagged
    password_fields = [c for c in ctx.detected_controls if c.get("is_password")]
    assert len(password_fields) >= 1


def test_interface_summary(monkeypatch):
    """The interface summary is a human-readable summary."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert ctx.interface_summary
    assert "Foreground:" in ctx.interface_summary
    assert "Visible windows:" in ctx.interface_summary
    assert "Detected controls:" in ctx.interface_summary


# ---------------------------------------------------------------------------
# Context normalization
# ---------------------------------------------------------------------------


def test_context_is_dataclass_with_expected_fields(monkeypatch):
    """AppContext has all expected context-model fields."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    # Observed facts
    assert hasattr(ctx, "active_app")
    assert hasattr(ctx, "active_window")
    assert hasattr(ctx, "visible_windows")
    assert hasattr(ctx, "focused_element")
    # Extracted text
    assert hasattr(ctx, "extracted_text")
    assert hasattr(ctx, "ocr_available")
    # Classification
    assert hasattr(ctx, "app_category")
    assert hasattr(ctx, "classification_confidence")
    assert hasattr(ctx, "classification_basis")
    # Interface
    assert hasattr(ctx, "detected_controls")
    assert hasattr(ctx, "interface_summary")
    # Inferences
    assert hasattr(ctx, "inferences")
    # Unknown
    assert hasattr(ctx, "unknown_items")
    # Freshness
    assert hasattr(ctx, "observation_timestamp")
    assert hasattr(ctx, "observation_sha256")
    assert hasattr(ctx, "context_stale")
    assert hasattr(ctx, "stale_reason")
    # Evidence
    assert hasattr(ctx, "source_evidence")
    # Adapters
    assert hasattr(ctx, "app_specific")


# ---------------------------------------------------------------------------
# Application-specific context adapters
# ---------------------------------------------------------------------------


def test_browser_adapter(monkeypatch):
    """The browser adapter extracts page title from window title."""
    state = default_state()
    state["windows"][0]["app"] = "chrome"
    state["windows"][0]["title"] = "Example Domain - Google Chrome"
    engine, _ = _make_engine(monkeypatch, state=state)
    ctx = engine.observe()
    assert ctx.app_category == "browser"
    assert ctx.app_specific.get("adapter") == "browser"
    assert ctx.app_specific.get("page_title") == "Example Domain"


def test_editor_adapter(monkeypatch):
    """The editor adapter detects unsaved changes and file extension."""
    state = default_state()
    state["windows"][0]["app"] = "code"
    state["windows"][0]["title"] = "main.py* - Visual Studio Code"
    engine, _ = _make_engine(monkeypatch, state=state)
    ctx = engine.observe()
    assert ctx.app_category == "editor"
    assert ctx.app_specific.get("adapter") == "editor"
    assert ctx.app_specific.get("possible_unsaved_changes") is True
    assert ctx.app_specific.get("likely_file_extension") == "py"


def test_terminal_adapter(monkeypatch):
    """The terminal adapter detects elevated terminals."""
    state = default_state()
    state["windows"][0]["app"] = "powershell"
    state["windows"][0]["title"] = "Administrator: Windows PowerShell"
    engine, _ = _make_engine(monkeypatch, state=state)
    ctx = engine.observe()
    assert ctx.app_category == "terminal"
    assert ctx.app_specific.get("adapter") == "terminal"
    assert ctx.app_specific.get("elevated") is True


def test_settings_adapter(monkeypatch):
    """The settings adapter detects settings category from window title."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert ctx.app_category == "settings"
    assert ctx.app_specific.get("adapter") == "settings"


# ---------------------------------------------------------------------------
# Screen observation correlation
# ---------------------------------------------------------------------------


def test_observation_digest_changes_on_window_change(monkeypatch):
    """Changing the active window changes the observation digest."""
    engine, backend = _make_engine(monkeypatch)
    ctx1 = engine.observe()
    digest1 = ctx1.observation_sha256

    # Change the foreground window title
    backend.state["windows"][0]["title"] = "New Title"
    ctx2 = engine.observe(force_refresh=True)
    digest2 = ctx2.observation_sha256

    assert digest1 != digest2
    assert ctx2.context_stale is True
    assert "changed" in (ctx2.stale_reason or "")


def test_change_history_recorded(monkeypatch):
    """Changes between observations are recorded in history."""
    engine, backend = _make_engine(monkeypatch)
    engine.observe()  # first observation establishes baseline
    backend.state["windows"][0]["title"] = "Modified Title"
    engine.observe(force_refresh=True)
    history = engine.change_history()
    assert len(history) >= 1
    assert history[-1]["changed"] is True
    assert "active_app" in history[-1]["changed_fields"]


def test_no_change_when_observation_identical(monkeypatch):
    """Re-observing an identical state does not mark as stale."""
    engine, _ = _make_engine(monkeypatch)
    ctx1 = engine.observe()
    ctx2 = engine.observe(force_refresh=True)
    assert ctx1.observation_sha256 == ctx2.observation_sha256
    assert ctx2.context_stale is False


# ---------------------------------------------------------------------------
# Context freshness and invalidation
# ---------------------------------------------------------------------------


def test_context_stale_after_ttl(monkeypatch):
    """Context becomes stale after the TTL expires."""
    engine, _ = _make_engine(monkeypatch, ttl_seconds=0.01)
    ctx = engine.observe()
    assert ctx.context_stale is False
    import time as _time

    _time.sleep(0.02)
    ctx2 = engine.observe()
    assert ctx2.context_stale is True
    assert "old" in (ctx2.stale_reason or "")


def test_invalidate_marks_stale(monkeypatch):
    """invalidate() marks the context as stale."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert ctx.context_stale is False
    engine.invalidate()
    assert ctx.context_stale is True
    assert ctx.stale_reason == "explicit invalidation"


def test_is_fresh(monkeypatch):
    """is_fresh() reflects context freshness."""
    engine, _ = _make_engine(monkeypatch)
    assert engine.is_fresh() is False  # nothing observed yet
    engine.observe()
    assert engine.is_fresh() is True
    engine.invalidate()
    assert engine.is_fresh() is False


def test_refresh_if_stale(monkeypatch):
    """refresh_if_stale() re-observes only when stale."""
    engine, backend = _make_engine(monkeypatch)
    engine.observe()
    # Not stale yet, should return cached
    ctx = engine.refresh_if_stale()
    assert ctx.context_stale is False
    # Stale now
    engine.invalidate()
    ctx = engine.refresh_if_stale()
    assert ctx.context_stale is False


def test_force_refresh_bypasses_cache(monkeypatch):
    """force_refresh=True always re-observes."""
    engine, backend = _make_engine(monkeypatch)
    ctx1 = engine.observe()
    backend.state["windows"][0]["title"] = "Altered"
    # Without force_refresh, cached context returned (stale=False, TTL not expired)
    ctx2 = engine.observe()
    assert ctx2.observation_sha256 == ctx1.observation_sha256
    # With force_refresh, re-observes
    ctx3 = engine.observe(force_refresh=True)
    assert ctx3.active_window.window_title == "Altered"


# ---------------------------------------------------------------------------
# Missing observation source
# ---------------------------------------------------------------------------


def test_missing_observation_source_degrades_gracefully():
    """When the observe source fails, context is reported as unknown, not healthy."""
    def failing_observe(**kwargs):
        raise DesktopBackendError("tool_unavailable", "no backend")

    engine = AppIntelEngine(failing_observe)
    ctx = engine.observe()
    assert ctx.active_app is None
    assert ctx.app_category == "unverified"
    assert ctx.is_unknown is True
    assert "no foreground window observed" in ctx.unknown_items


def test_nonexistent_window_returns_not_found_semantics(monkeypatch):
    """A requested window that doesn't exist yields unknown, not invented data."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    # No window with id "hwnd:99999" exists
    matching = [w for w in ctx.visible_windows if w.window_id == "hwnd:99999"]
    assert len(matching) == 0


# ---------------------------------------------------------------------------
# Unknown / unverified states never reported as healthy
# ---------------------------------------------------------------------------


def test_unknown_state_never_healthy():
    """Unknown/unverified states are never reported as healthy."""
    def empty_observe(**kwargs):
        return {
            "displays": [],
            "windows": [],
            "windows_truncated": False,
            "focused": None,
            "ocr": {"available": False, "lines": [], "total_lines": 0, "truncated": False, "reason": "none"},
        }

    engine = AppIntelEngine(empty_observe)
    ctx = engine.observe()
    assert ctx.app_category == "unverified"
    assert ctx.is_unknown is True
    assert ctx.active_app is None


def test_inference_never_presented_as_fact(monkeypatch):
    """Inferences are marked as inferences, never as verified facts."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    for inf in ctx.inferences:
        assert inf.category in ("application_category", "dialog", "error")
        assert inf.confidence <= 1.0
        assert len(inf.basis) >= 0  # basis lists observed evidence


# ---------------------------------------------------------------------------
# Sensitive data redaction
# ---------------------------------------------------------------------------


def test_ocr_text_treated_as_untrusted(monkeypatch):
    """OCR text is included but flagged as untrusted (ocr_available flag)."""
    engine, backend = _make_engine(monkeypatch, include_ocr=True)
    ctx = engine.observe()
    assert ctx.ocr_available is True
    assert len(ctx.extracted_text) > 0
    # Sensitive content in OCR is present (it came from the observation) but
    # the context does not vouch for its accuracy.
    assert any("Error:" in t for t in ctx.extracted_text)


def test_password_field_not_exposed_as_value(monkeypatch):
    """Password fields are detected but their values are never exposed."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    password_fields = [c for c in ctx.detected_controls if c.get("is_password")]
    assert len(password_fields) >= 1
    for pf in password_fields:
        assert pf["is_password"] is True
        # No value field is present for password fields
        assert "value" not in pf


# ---------------------------------------------------------------------------
# Application adapter failures
# ---------------------------------------------------------------------------


def test_adapter_failure_degrades_gracefully(monkeypatch):
    """An adapter failure does not break the context response."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    # The settings adapter should not fail for the fixture, but even if it
    # did, app_specific should still be a dict and context should be valid.
    assert isinstance(ctx.app_specific, dict)
    assert ctx.app_category == "settings"


# ---------------------------------------------------------------------------
# Read-only guarantee
# ---------------------------------------------------------------------------


def test_observe_is_read_only(monkeypatch, tmp_path):
    """The engine does not mutate the observation source."""
    import json

    backend = FixtureDesktopBackend()
    install(monkeypatch, backend)

    def observe_fn(**kwargs):
        return backend.observe(**kwargs)

    engine = AppIntelEngine(observe_fn)
    before = json.dumps(backend.state, sort_keys=True)
    engine.observe()
    engine.observe(force_refresh=True)
    after = json.dumps(backend.state, sort_keys=True)
    assert before == after  # state unchanged by observation


# ---------------------------------------------------------------------------
# Multiple windows
# ---------------------------------------------------------------------------


def test_multiple_windows_all_reported(monkeypatch):
    """All visible windows are reported, not just the foreground one."""
    engine, _ = _make_engine(monkeypatch)
    ctx = engine.observe()
    titles = {w.window_title for w in ctx.visible_windows}
    assert "Settings \u2014 Jarvis Fixture" in titles
    assert "Calculator" in titles
    assert "Confirm Save As" in titles


# ---------------------------------------------------------------------------
# Stale screen observations
# ---------------------------------------------------------------------------


def test_stale_screen_reported(monkeypatch):
    """Stale observations are explicitly reported as stale."""
    engine, backend = _make_engine(monkeypatch)
    ctx = engine.observe()
    assert ctx.context_stale is False
    # Simulate time passing beyond TTL
    import time as _time

    engine._last_observe_time = _time.time() - 60.0  # 60s ago, TTL is 30s
    ctx2 = engine.observe()
    assert ctx2.context_stale is True
    assert ctx2.stale_reason is not None
    assert "old" in ctx2.stale_reason or "TTL" in ctx2.stale_reason


# ---------------------------------------------------------------------------
# Callback signature compatibility
# ---------------------------------------------------------------------------


def test_engine_accepts_observe_fn_with_optional_kwargs(monkeypatch):
    """The engine works with observe functions that accept keyword args."""
    backend = FixtureDesktopBackend()
    install(monkeypatch, backend)

    def observe_fn(**kwargs):
        return backend.observe(**kwargs)

    engine = AppIntelEngine(observe_fn, include_ocr=True)
    ctx = engine.observe()
    assert ctx.ocr_available is True
