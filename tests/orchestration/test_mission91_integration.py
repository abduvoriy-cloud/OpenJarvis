"""Mission 9.1 — canonical computer intelligence integration contract tests.

These tests pin the single ownership and public-interface contract documented
in ``docs/architecture/MISSION_9_1_CANONICAL_COMPUTER_INTELLIGENCE_INTEGRATION.md``:

* Mission 8.7 owns raw screen/desktop observation and all ``desktop_*`` tools.
* Mission 8.8 owns derived application context (``AppIntelEngine``) over the
  Mission 8.7 normalized observation schema; it registers no tool.
* Mission 9.0 owns semantic capability routing and computer task orchestration,
  consuming the existing 8.5/8.6/8.7 tools and the Mission 8.8 engine.

All tests are deterministic and offline: desktop observation runs against the
in-memory ``FixtureDesktopBackend``.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess
import sys

import openjarvis.orchestration as orchestration
from openjarvis.orchestration import (
    ALL_FAMILIES,
    CAPABILITY_ROUTES,
    TERMINAL_TASK_STATES,
    VALID_TRANSITIONS,
    CapabilityRouter,
    ComputerTaskOrchestrator,
    ComputerTaskState,
)
from openjarvis.orchestration.computer_routing import (
    CAP_APP_CONTEXT,
    FAMILY_APPLICATION,
)
from openjarvis.security.capabilities import (
    DEFAULT_TOOL_CAPABILITIES,
    Capability,
)
from openjarvis.tools import app_intel, desktop
from openjarvis.tools.app_intel import AppContext, AppIntelEngine
from openjarvis.tools.desktop import DesktopContextTool
from tests.tools import desktop_fixtures

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src" / "openjarvis"
TOOLS_DIR = SRC / "tools"

DESKTOP_TOOLS = {
    "desktop_activate",
    "desktop_capture",
    "desktop_click",
    "desktop_context",
    "desktop_move",
    "desktop_screen",
    "desktop_scroll",
    "desktop_status",
    "desktop_type",
    "desktop_understand",
}
BROWSER_TOOLS = {
    "browser_axtree",
    "browser_click",
    "browser_extract",
    "browser_fill",
    "browser_navigate",
    "browser_open",
    "browser_read",
    "browser_screenshot",
    "browser_search",
    "browser_status",
    "browser_type",
}
WORKSPACE_TOOLS = {
    "workspace_analyze",
    "workspace_list",
    "workspace_read",
    "workspace_search",
}


def _registered_tools() -> dict[str, list[str]]:
    """Map each @ToolRegistry.register("name") to its defining module filename."""
    owners: dict[str, list[str]] = {}
    for path in sorted(TOOLS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call):
                    continue
                func = decorator.func
                if not (
                    isinstance(func, ast.Attribute)
                    and func.attr == "register"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "ToolRegistry"
                ):
                    continue
                if (
                    decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[0].value, str)
                ):
                    owners.setdefault(decorator.args[0].value, []).append(path.name)
    return owners


# ---------------------------------------------------------------------------
# Public API contract
# ---------------------------------------------------------------------------


def test_mission90_public_surface_is_complete() -> None:
    for name in (
        "ALL_FAMILIES",
        "CAPABILITY_ROUTES",
        "TERMINAL_TASK_STATES",
        "VALID_TRANSITIONS",
        "CapabilityRouter",
        "ComputerTaskOrchestrator",
        "ComputerTaskState",
    ):
        assert name in orchestration.__all__, name
        assert hasattr(orchestration, name), name

    assert ALL_FAMILIES == (
        "workspace",
        "browser",
        "screen",
        "application",
        "desktop",
    )
    assert len(CAPABILITY_ROUTES) == 17
    assert len(TERMINAL_TASK_STATES) == 4
    assert set(VALID_TRANSITIONS) == set(ComputerTaskState)
    for terminal in TERMINAL_TASK_STATES:
        assert VALID_TRANSITIONS[terminal] == frozenset()


# ---------------------------------------------------------------------------
# Ownership
# ---------------------------------------------------------------------------


def test_registered_computer_tools_have_one_owner() -> None:
    owners = _registered_tools()
    duplicates = {name: files for name, files in owners.items() if len(files) > 1}
    assert not duplicates, f"duplicate tool registrations: {duplicates}"

    assert set(owners) >= DESKTOP_TOOLS
    assert set(owners) >= BROWSER_TOOLS
    assert set(owners) >= WORKSPACE_TOOLS
    for name in DESKTOP_TOOLS:
        assert owners[name] == ["desktop.py"]
    for name in BROWSER_TOOLS:
        assert owners[name][0] in {
            "browser.py",
            "browser_axtree.py",
            "browser_intelligence.py",
        }
    for name in WORKSPACE_TOOLS:
        assert owners[name] == [f"{name}.py"]

    # App intelligence is an engine, not a duplicate tool registration.
    assert "app_intel" not in owners
    assert "app_context" not in owners


def test_app_intel_is_the_only_application_context_implementation() -> None:
    found: dict[str, list[str]] = {}
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name in {
                "AppContext",
                "AppIntelEngine",
                "AppMetadata",
                "AppInference",
            }:
                found.setdefault(node.name, []).append(
                    path.relative_to(SRC).as_posix()
                )
    assert found == {
        "AppContext": ["tools/app_intel.py"],
        "AppIntelEngine": ["tools/app_intel.py"],
        "AppMetadata": ["tools/app_intel.py"],
        "AppInference": ["tools/app_intel.py"],
    }


def test_desktop_tools_require_system_admin() -> None:
    canonical = str(Capability.SYSTEM_ADMIN.value)
    for name in sorted(DESKTOP_TOOLS):
        assert list(DEFAULT_TOOL_CAPABILITIES[name]) == [Capability.SYSTEM_ADMIN]
    for cls_name in (
        "DesktopActivateTool",
        "DesktopCaptureTool",
        "DesktopClickTool",
        "DesktopContextTool",
        "DesktopMoveTool",
        "DesktopScreenTool",
        "DesktopScrollTool",
        "DesktopStatusTool",
        "DesktopTypeTool",
        "DesktopUnderstandTool",
    ):
        tool = getattr(desktop, cls_name)()
        spec = tool.spec
        assert spec.name in DESKTOP_TOOLS
        assert spec.category == "desktop"
        assert canonical in list(spec.required_capabilities)


def test_routes_reuse_existing_tools_and_canonical_capabilities() -> None:
    owners = _registered_tools()
    router = CapabilityRouter()
    capabilities = [route.capability for route in CAPABILITY_ROUTES]
    assert len(capabilities) == len(set(capabilities))

    for route in CAPABILITY_ROUTES:
        assert route.tool in owners, route.tool
        assert route.family in ALL_FAMILIES
        assert router.route(route.capability) is route
        required = {
            str(getattr(cap, "value", cap))
            for cap in DEFAULT_TOOL_CAPABILITIES[route.tool]
        }
        assert set(route.requires) == required, route.capability

    app_route = router.route(CAP_APP_CONTEXT)
    assert app_route is not None
    assert app_route.tool == "desktop_context"
    assert app_route.family == FAMILY_APPLICATION


def test_tools_package_loads_app_intel_without_registering_it() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import openjarvis.tools; "
                "assert 'openjarvis.tools.app_intel' in sys.modules; "
                "from openjarvis.core.registry import ToolRegistry; "
                "registered = set(ToolRegistry.keys()); "
                "assert 'app_intel' not in registered; "
                "assert 'app_context' not in registered"
            ),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


# ---------------------------------------------------------------------------
# Interface: Mission 8.7 observation -> Mission 8.8 application context
# ---------------------------------------------------------------------------


def test_desktop_observation_is_the_app_intel_input_schema(monkeypatch) -> None:
    backend = desktop_fixtures.install(monkeypatch)
    tool = DesktopContextTool()
    observation = tool._observe(include_ocr=False)

    assert {"displays", "windows", "focused", "ocr"} <= set(observation)
    window = observation["windows"][0]
    assert {
        "window_id",
        "title",
        "app",
        "pid",
        "class_name",
        "bounds",
        "foreground",
        "minimized",
        "elements",
    } <= set(window)
    assert "elements" in observation["windows"][0]

    engine = AppIntelEngine(tool._observe)
    ctx = engine.observe(force_refresh=True)
    assert isinstance(ctx, AppContext)
    assert ctx.is_stale is False
    assert ctx.active_app is not None
    assert ctx.active_app.app_name == "fixtureapp"
    assert ctx.active_window is not None
    assert ctx.active_window.window_title == "Settings \u2014 Jarvis Fixture"
    assert len(ctx.visible_windows) == len(backend.state["windows"])
    assert ctx.detected_controls
    assert len(ctx.observation_sha256) == 64
    assert ctx.source_evidence["source"] == "desktop_intelligence_8.7"
    assert ctx.app_category == app_intel.APP_CATEGORY_SETTINGS
    assert ctx.classification_confidence >= app_intel.CONFIDENCE_MEDIUM

    # One changed observation is reported stale; re-observing the unchanged
    # changed state is fresh again (the orchestrator refresh-once contract).
    backend.state["windows"][0]["title"] = "Settings \u2014 Jarvis Fixture *"
    changed = engine.observe(force_refresh=True)
    assert changed.is_stale is True
    refreshed = engine.observe(force_refresh=True)
    assert refreshed.is_stale is False


def test_orchestrator_defaults_to_app_intel_engine(monkeypatch) -> None:
    desktop_fixtures.install(monkeypatch)
    tool = DesktopContextTool()
    orchestrator = ComputerTaskOrchestrator([tool])

    assert orchestrator._observe_fn is not None
    assert isinstance(orchestrator._app_intel, AppIntelEngine)

    empty = ComputerTaskOrchestrator([])
    assert empty._observe_fn is None
    assert empty._app_intel is None


def test_orchestrator_accepts_injected_app_intel(monkeypatch) -> None:
    desktop_fixtures.install(monkeypatch)
    sentinel = object()
    orchestrator = ComputerTaskOrchestrator(
        [DesktopContextTool()], app_intel=sentinel
    )
    assert orchestrator._app_intel is sentinel
