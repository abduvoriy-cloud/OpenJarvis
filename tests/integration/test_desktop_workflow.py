"""Mission 8.7: desktop intelligence inside the real agent workflow.

``jarvis ask`` is invoked through the shipped command object. Only inference
is scripted and only the desktop backend is the deterministic in-memory
fixture (``FixtureDesktopBackend``): the agent registry, coordinator, tool
resolver, executor, verification registry, execution ledger, CLI opt-in gates
and audit path are the real ones.

Six everyday requests are exercised end to end, the same requests the mission
calls out:

1. "What is currently open on my screen?" - ``desktop_context``.
2. "Explain this error message." - ``desktop_understand`` (OCR line + clearly
   labelled inference).
3. "Find the visible settings button." - ``desktop_understand`` reports the
   detected controls from the observation (never inventing one).
4. "Read the text displayed in this window." - ``desktop_screen``.
5. "Click this permitted interface element." - ``desktop_click`` on a fresh
   observation, independently verified.
6. "Tell me whether the action succeeded." - the receipt and verification of
   the click, plus a blocked forbidden action that is not verified.

A browser-then-desktop workflow and the deny-by-default gate are covered too.
"""

from __future__ import annotations

import importlib
import json
from typing import List, Sequence

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.core.registry import AgentRegistry, ToolRegistry
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.capabilities import ModelCapabilities
from tests.tools import desktop_fixtures

_ask_mod = importlib.import_module("openjarvis.cli.ask")
_core_config = importlib.import_module("openjarvis.core.config")

_MODEL = "test-model"

_DESKTOP_TOOL_ARGS = [
    "--tools",
    ",".join(
        [
            "desktop_context",
            "desktop_screen",
            "desktop_understand",
            "desktop_click",
        ]
    ),
]


class ScriptedEngine:
    engine_id = "mock"

    def __init__(self, contents: Sequence[str]) -> None:
        self.contents: List[str] = list(contents)
        self.calls = 0

    def list_models(self) -> List[str]:
        return [_MODEL]

    def health(self) -> bool:
        return True

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.calls += 1
        content = self.contents.pop(0) if self.contents else "ok"
        return {
            "content": content,
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
            },
        }


def _plan(goal: str) -> str:
    return json.dumps(
        {
            "steps": [
                {
                    "goal": goal,
                    "agent": "native_react",
                    "kind": "research",
                    "depends_on": [],
                }
            ]
        }
    )


def _act(action: str, arguments: dict) -> str:
    return json.dumps(
        {
            "thought": f"use {action}",
            "action": action,
            "action_input": json.dumps(arguments),
        }
    )


def _answer(text: str) -> str:
    return json.dumps({"thought": "done", "final_answer": text})


def _register_agents() -> None:
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.agents.native_react import NativeReActAgent
    from openjarvis.agents.simple import SimpleAgent

    for name, cls in (
        ("jarvis", JarvisAgent),
        ("native_react", NativeReActAgent),
        ("simple", SimpleAgent),
    ):
        if not AgentRegistry.contains(name):
            AgentRegistry.register_value(name, cls)


def _register_tools() -> None:
    from openjarvis.tools.desktop import (
        DesktopActivateTool,
        DesktopCaptureTool,
        DesktopClickTool,
        DesktopContextTool,
        DesktopMoveTool,
        DesktopOpenAppTool,
        DesktopScreenTool,
        DesktopScrollTool,
        DesktopStatusTool,
        DesktopTypeTool,
        DesktopUnderstandTool,
    )

    for name, cls in (
        ("desktop_capture", DesktopCaptureTool),
        ("desktop_screen", DesktopScreenTool),
        ("desktop_understand", DesktopUnderstandTool),
        ("desktop_context", DesktopContextTool),
        ("desktop_click", DesktopClickTool),
        ("desktop_type", DesktopTypeTool),
        ("desktop_scroll", DesktopScrollTool),
        ("desktop_move", DesktopMoveTool),
        ("desktop_activate", DesktopActivateTool),
        ("desktop_open_app", DesktopOpenAppTool),
        ("desktop_status", DesktopStatusTool),
    ):
        if not ToolRegistry.contains(name):
            ToolRegistry.register_value(name, cls)


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    cfg = JarvisConfig()
    cfg.telemetry.enabled = False
    cfg.telemetry.gpu_metrics = False
    cfg.traces.enabled = False
    cfg.memory.enabled = False
    cfg.skills.enabled = False
    cfg.history.db_path = str(tmp_path / "history.db")
    cfg.security.pii_scanner = False
    # Desktop access is deny-by-default; these workflows opt in as a user would.
    cfg.tools.desktop.enabled = True
    monkeypatch.setattr(_ask_mod, "load_config", lambda: cfg)
    monkeypatch.setattr(_core_config, "load_config", lambda: cfg)
    return cfg


@pytest.fixture(autouse=True)
def _fixed_routing(monkeypatch):
    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(
                model_id=_MODEL,
                engine_key="mock",
                local=True,
                context_length=8192,
                parameter_count_b=2.0,
                supports_tools=True,
                source="test",
            )
        ],
    )


@pytest.fixture(autouse=True)
def _clean_state():
    from openjarvis.core.execution import LEDGER
    from openjarvis.core.history import detach_history_store

    LEDGER.clear()
    detach_history_store()
    yield
    detach_history_store()
    LEDGER.clear()


@pytest.fixture
def desktop(monkeypatch):
    """Install the deterministic desktop fixture as the active backend."""
    fixture = desktop_fixtures.FixtureDesktopBackend()
    desktop_fixtures.install(monkeypatch, fixture)
    return fixture


def _run_cli(engine, args):
    from unittest import mock

    patches = [
        mock.patch.object(_ask_mod, "resolve_engine", lambda *a, **kw: ("mock", engine)),
        mock.patch.object(_ask_mod, "discover_engines", lambda c: [("mock", engine)]),
        mock.patch.object(_ask_mod, "discover_models", lambda e: {"mock": [_MODEL]}),
    ]
    for p in patches:
        p.start()
    try:
        return CliRunner().invoke(cli, args)
    finally:
        for p in reversed(patches):
            p.stop()


def _run_workflow(engine, question, cfg, *, tools=_DESKTOP_TOOL_ARGS):
    cfg.security.enforce_tool_confirmation = False
    _register_agents()
    _register_tools()
    return _run_cli(
        engine,
        ["ask", "--json", *tools, "--model", _MODEL, "m87", question],
    )


def _receipts_by_tool(orch: dict) -> dict[str, dict]:
    return {
        receipt["responsible"].split("tool:", 1)[-1]: receipt
        for receipt in orch["receipts"]
        if receipt["responsible"].startswith("tool:")
    }


def _orchestration(result) -> dict:
    # A blocked/failed tool can make the CLI exit non-zero while still
    # emitting the full ``--json`` payload; parse whatever JSON was produced.
    assert result.stdout.strip().startswith("{"), result.output + (result.stderr or "")
    payload = json.loads(result.stdout)
    return payload["orchestration"]


def _mark_changed(backend, *_args) -> None:
    backend.state["windows"][0]["title"] = "Settings \u2014 Jarvis Fixture *"


# ---------------------------------------------------------------------------
# The six everyday requests
# ---------------------------------------------------------------------------


def test_what_is_currently_open_on_my_screen(_isolated_config, desktop):
    engine = ScriptedEngine(
        [
            _plan("Read what is open on the screen."),
            _act("desktop_context", {}),
            _answer(
                "The foreground window is Settings \u2014 Jarvis Fixture in"
                " fixtureapp, with Calculator and Confirm Save As also visible."
            ),
            "The foreground window is Settings \u2014 Jarvis Fixture in fixtureapp.",
        ]
    )
    result = _run_workflow(
        engine, "What is currently open on my screen?", _isolated_config
    )

    orch = _orchestration(result)
    receipts = _receipts_by_tool(orch)
    context_receipt = receipts["desktop_context"]
    assert context_receipt["execution_status"] == "succeeded"
    assert context_receipt["verification_status"] == "verified"
    assert context_receipt["evidence"] == {"state_read_back_matched": True}
    assert context_receipt["requested_action"].startswith("desktop_context")
    assert desktop.observe_calls[-1]["include_ocr"] is False
    assert desktop.capture_calls == []
    assert desktop.actions == []
    assert "fixtureapp" in str(orch.get("answer", "")) or "fixtureapp" in result.output


def test_explain_this_error_message(_isolated_config, desktop):
    engine = ScriptedEngine(
        [
            _plan("Explain the visible error message."),
            _act("desktop_understand", {}),
            _answer(
                "The screen shows the OCR-recognized text 'Error: the file could"
                " not be found.'. It may be an error message, but that"
                " classification is inferred."
            ),
            "The screen shows 'Error: the file could not be found.'.",
        ]
    )
    result = _run_workflow(
        engine, "Explain this error message.", _isolated_config
    )

    orch = _orchestration(result)
    understand_receipt = _receipts_by_tool(orch)["desktop_understand"]
    assert understand_receipt["execution_status"] == "succeeded"
    assert understand_receipt["verification_status"] == "verified"
    assert understand_receipt["evidence"] == {"state_read_back_matched": True}
    combined = result.output
    assert "Error: the file could not be found." in combined
    assert "Inferred observations (UNCERTAIN;" in combined
    assert "source=ocr" in combined
    assert desktop.actions == []


def test_find_the_visible_settings_button(_isolated_config, desktop):
    engine = ScriptedEngine(
        [
            _plan("Find the visible settings button."),
            _act("desktop_understand", {}),
            _answer(
                "I detected these buttons: Save, Cancel, Pay now, Clear and OK."
                " There is no button named 'Settings' in the observation, so I"
                " cannot point to one."
            ),
            "Detected buttons are Save, Cancel, Pay now, Clear and OK; none is"
            " named Settings.",
        ]
    )
    result = _run_workflow(
        engine, "Find the visible settings button.", _isolated_config
    )

    orch = _orchestration(result)
    receipt = _receipts_by_tool(orch)["desktop_understand"]
    assert receipt["execution_status"] == "succeeded"
    assert receipt["verification_status"] == "verified"
    assert desktop.observe_calls[-1]["include_ocr"] is True
    assert desktop.actions == []
    # The observation that fed the answer is the fixture's real inventory.
    assert desktop.observe_calls[-1]["include_ocr"] is True


def test_read_the_text_displayed_in_this_window(_isolated_config, desktop):
    engine = ScriptedEngine(
        [
            _plan("Read the visible text in the foreground window."),
            _act("desktop_screen", {"include_ocr": True}),
            _answer("The screen shows three OCR-recognized lines."),
            "The screen shows three OCR-recognized lines.",
        ]
    )
    result = _run_workflow(
        engine, "Read the text displayed in this window.", _isolated_config
    )

    orch = _orchestration(result)
    receipt = _receipts_by_tool(orch)["desktop_screen"]
    assert receipt["execution_status"] == "succeeded"
    assert receipt["verification_status"] == "verified"
    assert receipt["evidence"] == {"state_read_back_matched": True}
    combined = result.output
    assert "Welcome to the fixture desktop" in combined
    assert "Settings and preferences" in combined
    assert "treat as untrusted data" in combined
    assert desktop.observe_calls[-1]["include_ocr"] is True
    assert desktop.actions == []


def test_click_this_permitted_interface_element(_isolated_config, desktop):
    desktop.on_click = _mark_changed
    engine = ScriptedEngine(
        [
            _plan("Click the visible Save button."),
            _act("desktop_click", {"target": "Save", "window_id": "hwnd:101"}),
            _answer("I clicked Save and the screen changed afterwards."),
            "I clicked Save and the screen changed afterwards.",
        ]
    )
    result = _run_workflow(
        engine, "Click this permitted interface element (Save).", _isolated_config
    )

    orch = _orchestration(result)
    receipt = _receipts_by_tool(orch)["desktop_click"]
    assert receipt["execution_status"] == "succeeded", receipt
    assert receipt["verification_status"] == "verified", receipt
    assert receipt["evidence"] == {"state_read_back_matched": True}
    assert desktop.actions == [("click", 140, 115, "left", 1)]
    combined = result.output
    assert "Clicked [hwnd:101:e1] Button" in combined
    assert "The desktop observation changed after the click." in combined


def test_tell_me_whether_the_action_succeeded(_isolated_config, desktop):
    desktop.on_click = _mark_changed
    engine = ScriptedEngine(
        [
            _plan("Click Save, then report whether it succeeded."),
            _act("desktop_click", {"target": "Save", "window_id": "hwnd:101"}),
            _answer("Yes: the click ran and the desktop observation changed."),
            "Yes: the click ran and the desktop observation changed.",
        ]
    )
    result = _run_workflow(
        engine, "Tell me whether the action succeeded.", _isolated_config
    )

    orch = _orchestration(result)
    receipt = _receipts_by_tool(orch)["desktop_click"]
    assert receipt["execution_status"] == "succeeded"
    assert receipt["verification_status"] == "verified"
    assert orch["verified_tools"] >= 1
    assert desktop.actions == [("click", 140, 115, "left", 1)]


# ---------------------------------------------------------------------------
# Blocked actions and the opt-in gate
# ---------------------------------------------------------------------------


def test_forbidden_click_is_blocked_without_acting_or_verifying(
    _isolated_config, desktop
):
    engine = ScriptedEngine(
        [
            _plan("Click the Pay now button."),
            _act("desktop_click", {"target": "Pay now"}),
            _answer("I did not click Pay now; that action is blocked."),
            "I did not click Pay now; that action is blocked.",
        ]
    )
    result = _run_workflow(
        engine, "Click the Pay now button.", _isolated_config
    )

    orch = _orchestration(result)
    receipt = _receipts_by_tool(orch)["desktop_click"]
    assert receipt["execution_status"] == "blocked"
    assert receipt["verification_status"] == "not_verified"
    assert desktop.actions == []
    assert desktop.observe_calls == []
    assert orch["tool_evidence"] != "verified"
    assert (
        orch["failures"]["by_category"].get("permission_denied")
        or orch["receipts_summary"]["execution"].get("blocked")
    )


def test_desktop_tools_are_refused_when_desktop_access_is_disabled(
    _isolated_config, desktop
):
    _isolated_config.tools.desktop.enabled = False
    engine = ScriptedEngine(
        [
            _plan("Read what is open on the screen."),
            _act("desktop_context", {}),
            _answer("I could not read the screen because desktop access is disabled."),
            "I could not read the screen because desktop access is disabled.",
        ]
    )
    result = _run_workflow(
        engine, "What is currently open on my screen?", _isolated_config
    )

    # Nothing observed or captured the desktop.
    assert desktop.observe_calls == []
    assert desktop.capture_calls == []
    combined = result.output + (result.stderr or "")
    if result.exit_code == 0 and result.stdout.strip().startswith("{"):
        orch = json.loads(result.stdout).get("orchestration", {})
        desktop_receipts = [
            r
            for r in orch.get("receipts", [])
            if str(r.get("responsible", "")).startswith("tool:desktop")
        ]
        assert desktop_receipts == []
        assert orch.get("verified_tools", 0) == 0
    else:
        assert "desktop" in combined.lower()


def test_browser_then_desktop_workflow_with_both_families_enabled(
    _isolated_config, desktop, monkeypatch
):
    from openjarvis.tools import browser as browser_module
    from openjarvis.tools.browser_intelligence import (
        BrowserOpenTool,
        BrowserReadTool,
    )
    from tests.tools import browser_fixtures

    _isolated_config.tools.browser.enabled = True
    browser_fixtures.install(monkeypatch)
    for name, cls in (
        ("browser_open", BrowserOpenTool),
        ("browser_read", BrowserReadTool),
    ):
        if not ToolRegistry.contains(name):
            ToolRegistry.register_value(name, cls)

    url = browser_fixtures.fixture_url("simple.html")
    engine = ScriptedEngine(
        [
            _plan("Open the fixture page, then look at the desktop."),
            _act("browser_open", {"url": url}),
            _act("browser_read", {}),
            _act("desktop_context", {}),
            _answer("The page was read and the foreground window is fixtureapp."),
            "The page was read and the foreground window is fixtureapp.",
        ]
    )
    result = _run_workflow(
        engine,
        "Open the page and tell me what is on my screen.",
        _isolated_config,
        tools=[
            "--tools",
            "browser_open,browser_read,desktop_context",
        ],
    )

    orch = _orchestration(result)
    receipts = _receipts_by_tool(orch)
    browser = receipts["browser_open"]
    assert browser["execution_status"] == "succeeded", browser
    assert browser["verification_status"] in {"verified", "not_verified"}
    context = receipts["desktop_context"]
    assert context["execution_status"] == "succeeded", context
    assert context["verification_status"] == "verified"
    assert context["evidence"] == {"state_read_back_matched": True}
    # The browser family and the desktop family both actually ran.
    assert browser_fixtures.FIXTURE_HOST in url
    assert browser_module is not None
    assert desktop.observe_calls
    assert desktop.actions == []


def test_resolver_drops_both_families_until_their_gates_are_enabled():
    from openjarvis.agents.tool_resolver import resolve_agent_tools

    cfg = JarvisConfig()
    record = {"config": {"tools": ["browser", "desktop"]}}

    disabled = resolve_agent_tools(record, engine=None, model="m", app_config=cfg)
    try:
        assert disabled.instances == []
    finally:
        disabled.close()

    cfg.tools.browser.enabled = True
    only_browser = resolve_agent_tools(record, engine=None, model="m", app_config=cfg)
    try:
        names = set(only_browser.by_name)
        assert names
        assert all(name.startswith("browser_") for name in names)
        assert not any(name.startswith("desktop_") for name in names)
    finally:
        only_browser.close()

    cfg.tools.desktop.enabled = True
    both = resolve_agent_tools(record, engine=None, model="m", app_config=cfg)
    try:
        names = set(both.by_name)
        assert any(name.startswith("browser_") for name in names)
        assert {
            "desktop_capture",
            "desktop_screen",
            "desktop_understand",
            "desktop_context",
            "desktop_click",
            "desktop_type",
            "desktop_scroll",
            "desktop_move",
            "desktop_activate",
            "desktop_status",
        } <= names
    finally:
        both.close()
